//! Bounded asynchronous, anchor-bound Nitro system-state prefetch.
//!
//! This is preparation for automatic block simulation, not a complete ArbOS
//! transition or a prediction. Every RPC call is producer-planned and checked
//! by the caller's live guard immediately before and after transport.

use crate::{
    chain_config_plan,
    rpc_adapter::{execute_plan_until, Loopback8547Rpc, ReadOnlyRpcTransport},
    system_parent_plan::{self, SystemParentPlan},
};
use base64::engine::general_purpose::STANDARD as BASE64;
use base64::Engine as _;
use feed_parent_prefetch::{ingest, plan_for_requests};
use feed_state_mirror::{BlockAnchor, MirrorSnapshot, PrefetchDone, PrefetchRequest};
use flate2::write::GzEncoder;
use flate2::Compression;
use serde::{Deserialize, Serialize};
use serde_json::json;
use serde_json::Value;
use sha2::{Digest, Sha256};
use std::sync::{
    mpsc::{self, Receiver, SyncSender, TrySendError},
    Arc,
};
use std::thread::{self, JoinHandle};

pub const AUTOMATIC_PREFETCH_QUEUE_CAPACITY: usize = 2;
const NODE_IDENTITY_BOOTSTRAP_MAX_ATTEMPTS: u8 = 3;
const AUTOMATIC_JOB_DEADLINE: std::time::Duration = std::time::Duration::from_secs(5);
const MAX_FEED_TO_PREDICTION_NS: u64 = 5_000_000_000;
const AUTOMATIC_JOB_CALL_CAP: usize = 512;
const AUTOMATIC_JOB_READ_FIELD_CAP: usize = 256;
const AUTOMATIC_JOB_RETRY_ROUND_CAP: usize = 128;
const AUTOMATIC_JOB_RESPONSE_BYTES_CAP: usize = 256 * 1024 * 1024;

struct JobBudgetTransport<'a, T> {
    inner: &'a mut T,
    calls: usize,
    response_bytes: usize,
    deadline: std::time::Instant,
}

impl<T: ReadOnlyRpcTransport> ReadOnlyRpcTransport for JobBudgetTransport<'_, T> {
    fn call(
        &mut self,
        method: &str,
        params: &[Value],
        deadline: std::time::Instant,
    ) -> Result<Value, String> {
        if std::time::Instant::now() >= self.deadline || deadline > self.deadline {
            return Err("automatic prefetch job absolute deadline expired".into());
        }
        if self.calls >= AUTOMATIC_JOB_CALL_CAP {
            return Err("automatic prefetch job RPC call cap 512 reached".into());
        }
        self.calls += 1;
        let value = self
            .inner
            .call(method, params, deadline.min(self.deadline))?;
        let bytes = serde_json::to_vec(&value).map_err(|e| e.to_string())?.len();
        if self.response_bytes.saturating_add(bytes) > AUTOMATIC_JOB_RESPONSE_BYTES_CAP {
            return Err("automatic prefetch job response byte cap 256 MiB reached".into());
        }
        self.response_bytes += bytes;
        Ok(value)
    }
}

fn hex_encode(bytes: &[u8]) -> String {
    const DIGITS: &[u8; 16] = b"0123456789abcdef";
    let mut out = String::with_capacity(bytes.len() * 2);
    for byte in bytes {
        out.push(DIGITS[(byte >> 4) as usize] as char);
        out.push(DIGITS[(byte & 0x0f) as usize] as char);
    }
    out
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct AutomaticPrefetchJob {
    pub sequence_number: u64,
    pub feed_received_mono_ns: u64,
    pub anchor: BlockAnchor,
    pub l1_incoming_block_number: u64,
    /// Original collector event and arrival-time candidate are carried to the
    /// worker unchanged; later heads are never substituted for this feed.
    pub raw_event: Value,
    pub causal_candidate: Value,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct PhaseRecord {
    pub phase: String,
    pub request_count: usize,
    pub response_count: usize,
    pub elapsed_ns: u128,
    pub response_bytes: usize,
    pub calls: Vec<crate::rpc_adapter::RpcCallTiming>,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct StateEvidenceBlob {
    pub schema: &'static str,
    pub encoding: &'static str,
    pub payload_schema: &'static str,
    /// SHA-256 of the exact uncompressed JSON payload bytes.
    pub source_sha256: String,
    pub uncompressed_bytes: usize,
    pub compressed_bytes: usize,
    pub payload_base64: String,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct AutomaticPrefetchResult {
    pub schema: &'static str,
    pub kind: &'static str,
    pub status: String,
    pub sequence_number: u64,
    pub feed_received_mono_ns: u64,
    pub anchor: BlockAnchor,
    pub observed_client_version: Option<String>,
    pub observed_chain_id: Option<u64>,
    pub identity_proof_mono_ns: Option<u64>,
    pub phases: Vec<PhaseRecord>,
    pub snapshot: Option<MirrorSnapshot>,
    pub state_evidence: Option<StateEvidenceBlob>,
    pub runtime_chain_config: Option<RuntimeChainConfigBytes>,
    pub causal_header_evidence: Option<CausalHeaderEvidence>,
    /// A local sequential-EVM diagnostic result, if the restricted input was
    /// constructible. It is never converted to a qualified prediction here.
    pub result: Option<Value>,
    pub block_output_attempts: u32,
    pub prediction_done_mono_ns: Option<u64>,
    pub missing_context: Vec<String>,
    pub coverage_notes: Vec<String>,
    pub qualified: bool,
    pub prediction_counted: bool,
    pub net_counted: bool,
    pub complete_mirror: bool,
    pub execution_ready: bool,
    pub detail: Option<String>,
    #[serde(default)]
    pub execution_mode: Option<String>,
    #[serde(default)]
    pub hot_path_rpc_calls: Option<u32>,
}

pub fn compress_state_evidence(
    snapshot: Option<&MirrorSnapshot>,
    final_overlay: Option<&Value>,
) -> Result<Option<StateEvidenceBlob>, String> {
    if snapshot.is_none() && final_overlay.is_none() {
        return Ok(None);
    }
    let payload = serde_json::to_vec(&json!({
        "schema":"feed_shadow_live.state_evidence.v1",
        "snapshot":snapshot,
        "final_overlay":final_overlay,
    }))
    .map_err(|error| format!("state evidence JSON serialization failed: {error}"))?;
    let source_sha256 = format!("{:x}", Sha256::digest(&payload));
    let mut encoder = GzEncoder::new(Vec::new(), Compression::new(1));
    std::io::Write::write_all(&mut encoder, &payload)
        .map_err(|error| format!("state evidence gzip write failed: {error}"))?;
    let compressed = encoder
        .finish()
        .map_err(|error| format!("state evidence gzip finish failed: {error}"))?;
    Ok(Some(StateEvidenceBlob {
        schema: "feed_shadow_live.state_evidence_transport.v1",
        encoding: "gzip+base64; decompress JSON schema feed_shadow_live.state_evidence.v1",
        payload_schema: "feed_shadow_live.state_evidence.v1",
        source_sha256,
        uncompressed_bytes: payload.len(),
        compressed_bytes: compressed.len(),
        payload_base64: BASE64.encode(&compressed),
    }))
}

pub fn decompress_state_evidence(
    blob: &StateEvidenceBlob,
) -> Result<(Option<MirrorSnapshot>, Option<Value>), String> {
    use base64::Engine;
    let gz_bytes = base64::engine::general_purpose::STANDARD
        .decode(&blob.payload_base64)
        .map_err(|e| format!("base64 decode error: {e}"))?;
    let mut decoder = flate2::read::GzDecoder::new(&gz_bytes[..]);
    let mut json_bytes = Vec::new();
    std::io::Read::read_to_end(&mut decoder, &mut json_bytes)
        .map_err(|e| format!("gzip decode error: {e}"))?;
    let val: Value =
        serde_json::from_slice(&json_bytes).map_err(|e| format!("json decode error: {e}"))?;
    let snapshot = val.get("snapshot").and_then(|s| {
        if s.is_null() {
            None
        } else {
            serde_json::from_value(s.clone()).ok()
        }
    });
    let final_overlay =
        val.get("final_overlay")
            .and_then(|o| if o.is_null() { None } else { Some(o.clone()) });
    Ok((snapshot, final_overlay))
}

#[derive(Clone, Debug)]
pub struct ObservedNodeIdentity {
    pub client_version: String,
    pub chain_id: u64,
    pub proof_mono_ns: u64,
}

pub fn raw_monotonic_ns() -> Option<u64> {
    #[repr(C)]
    struct Timespec {
        tv_sec: i64,
        tv_nsec: i64,
    }
    unsafe extern "C" {
        fn clock_gettime(clock_id: i32, tp: *mut Timespec) -> i32;
    }
    let mut ts = Timespec {
        tv_sec: 0,
        tv_nsec: 0,
    };
    #[cfg(target_os = "linux")]
    let clock_id = 1;
    #[cfg(target_os = "macos")]
    let clock_id = 6;
    #[cfg(not(any(target_os = "linux", target_os = "macos")))]
    let clock_id = return None;
    let ok = unsafe { clock_gettime(clock_id, &mut ts) } == 0;
    (ok && ts.tv_sec >= 0 && ts.tv_nsec >= 0).then(|| {
        (ts.tv_sec as u64)
            .saturating_mul(1_000_000_000)
            .saturating_add(ts.tv_nsec as u64)
    })
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct CausalHeaderEvidence {
    pub block_number: Option<u64>,
    pub source_reported_hash: Option<String>,
    pub source_reported_hash_independently_verified: bool,
    pub parent_hash: Option<String>,
    pub parent_timestamp: Option<u64>,
    pub timestamp: Option<u64>,
    pub gas_limit: Option<u64>,
    pub base_fee_per_gas: Option<alloy_primitives::U256>,
    pub coinbase: Option<String>,
    pub difficulty: Option<alloy_primitives::U256>,
    pub prevrandao: Option<alloy_primitives::B256>,
    pub mix_digest: Option<String>,
    pub extra_data: Option<String>,
    pub blob_excess_gas: Option<u64>,
    pub blob_base_fee_update_fraction: Option<u64>,
    pub slot_number: Option<u64>,
    pub missing: Vec<String>,
    pub source: &'static str,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct RuntimeChainConfigBytes {
    pub schema: &'static str,
    pub anchor: BlockAnchor,
    pub byte_length: usize,
    pub sha256: String,
    pub hex_bytes: String,
    /// Each producer plan surrounds requested bytes with hash-checked header
    /// calls at this block number; the proof remains RPC-trusted, not MPT-checked.
    pub canonical_recheck: bool,
    pub mpt_verified: bool,
    pub semantic_equal_official: bool,
    pub config_fields: Option<RuntimeChainConfigFields>,
    pub semantic_decode: String,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct RuntimeChainConfigFields {
    pub config_chain_id: u64,
    pub enable_ar_bos: bool,
    pub allow_debug_precompiles: bool,
    pub data_availability_committee: bool,
    pub initial_arbos_version: u64,
    pub max_code_size: u64,
    pub max_init_code_size: u64,
}

fn decode_chain_config_fields(bytes: &[u8]) -> Option<RuntimeChainConfigFields> {
    let value: Value = serde_json::from_slice(bytes).ok()?;
    let arbitrum = value.get("arbitrum")?;
    Some(RuntimeChainConfigFields {
        config_chain_id: value.get("chainId")?.as_u64()?,
        enable_ar_bos: arbitrum.get("EnableArbOS")?.as_bool()?,
        allow_debug_precompiles: arbitrum.get("AllowDebugPrecompiles")?.as_bool()?,
        data_availability_committee: arbitrum.get("DataAvailabilityCommittee")?.as_bool()?,
        initial_arbos_version: arbitrum.get("InitialArbOSVersion")?.as_u64()?,
        max_code_size: arbitrum.get("MaxCodeSize")?.as_u64()?,
        max_init_code_size: arbitrum.get("MaxInitCodeSize")?.as_u64()?,
    })
}

fn matches_pinned_chain_config(fields: &RuntimeChainConfigFields) -> bool {
    fields.config_chain_id == 4663
        && fields.enable_ar_bos
        && !fields.allow_debug_precompiles
        && !fields.data_availability_committee
        && fields.initial_arbos_version == 51
        && fields.max_code_size == 98_304
        && fields.max_init_code_size == 196_608
}

fn quantity(value: Option<&Value>) -> Option<u64> {
    let value = value?;
    value.as_u64().or_else(|| {
        let text = value.as_str()?;
        u64::from_str_radix(text.strip_prefix("0x").unwrap_or(text), 16).ok()
    })
}

pub fn causal_header(job: &AutomaticPrefetchJob, dones: &[PrefetchDone]) -> CausalHeaderEvidence {
    let candidate = &job.causal_candidate;
    let child = candidate.get("child_header_known_fields");
    let parent = candidate.get("parent_anchor");
    let parent_timestamp = quantity(parent.and_then(|p| p.get("timestamp")));
    let timestamp = quantity(child.and_then(|h| h.get("timestamp")));
    let number = quantity(child.and_then(|h| h.get("number")));
    let mut missing = Vec::new();
    for (name, present) in [
        ("mapped_child_number", number.is_some()),
        (
            "causal_parent_hash",
            child
                .and_then(|h| h.get("parent_hash"))
                .and_then(Value::as_str)
                .is_some(),
        ),
        ("parent_timestamp", parent_timestamp.is_some()),
        ("child_timestamp", timestamp.is_some()),
        (
            "gas_limit",
            quantity(child.and_then(|h| h.get("gas_limit"))).is_some(),
        ),
        (
            "coinbase",
            child
                .and_then(|h| h.get("coinbase"))
                .and_then(Value::as_str)
                .is_some(),
        ),
    ] {
        if !present {
            missing.push(name.into());
        }
    }
    let base_fee =
        match crate::system_parent_plan::child_base_fee_if_multigas_empty(job.anchor, dones) {
            Ok(value) => Some(value),
            Err(error) => {
                missing.push(format!("child_base_fee:{error}"));
                None
            }
        };
    let version_slot = alloy_primitives::U256::from_be_slice(
        feed_sequential_shadow::arbos::arbos_storage_slot(0, 0).as_slice(),
    );
    let arbos_owner: alloy_primitives::Address = system_parent_plan::ARBOS_STATE_ADDRESS
        .parse()
        .expect("pinned address");
    let arbos_version = dones.iter().find_map(|done| {
        if done.request.anchor_number != job.anchor.number
            || done.request.anchor_hash != job.anchor.hash
            || done.request.epoch != job.anchor.epoch
            || done.request.address != arbos_owner
            || done.request.field != feed_state_mirror::MissingField::Storage(version_slot)
        {
            return None;
        }
        match done.value {
            feed_state_mirror::PrefetchValue::Storage { value }
                if value <= alloy_primitives::U256::from(u64::MAX) =>
            {
                Some(value.to::<u64>())
            }
            _ => None,
        }
    });
    let prevrandao = if arbos_version.is_some_and(|version| version > 0) {
        Some(alloy_primitives::B256::from(alloy_primitives::U256::from(
            1,
        )))
    } else {
        missing.push("prevrandao_requires_anchored_nonzero_arbos_version".into());
        None
    };
    CausalHeaderEvidence {
        block_number: number,
        source_reported_hash: candidate
            .get("feed_source_reported_block_hash")
            .and_then(Value::as_str)
            .map(str::to_string),
        source_reported_hash_independently_verified: false,
        parent_hash: child
            .and_then(|h| h.get("parent_hash"))
            .and_then(Value::as_str)
            .map(str::to_string),
        parent_timestamp,
        timestamp,
        gas_limit: quantity(child.and_then(|h| h.get("gas_limit"))),
        base_fee_per_gas: base_fee,
        coinbase: child
            .and_then(|h| h.get("coinbase"))
            .and_then(Value::as_str)
            .map(str::to_string),
        difficulty: quantity(child.and_then(|h| h.get("difficulty")))
            .map(alloy_primitives::U256::from),
        prevrandao,
        mix_digest: child
            .and_then(|h| h.get("mix_digest"))
            .and_then(Value::as_str)
            .map(str::to_string),
        extra_data: child
            .and_then(|h| h.get("extra_data"))
            .and_then(Value::as_str)
            .map(str::to_string),
        blob_excess_gas: None,
        blob_base_fee_update_fraction: None,
        slot_number: None,
        missing,
        source: "feed_arrival_plus_same_parent_prefetch; child_hash_not_recomputed",
    }
}

pub struct AutomaticPrefetchWorker {
    jobs: Option<SyncSender<AutomaticPrefetchJob>>,
    results: Receiver<AutomaticPrefetchResult>,
    thread: Option<JoinHandle<()>>,
}

impl AutomaticPrefetchWorker {
    /// Start exactly one bounded worker. `guard` is called by `execute_plan`
    /// before and after every HTTP request. It must include current observer
    /// health, P4 and root-disk checks; a false result stops this batch.
    pub fn spawn(
        p4_path: String,
        live_guard: Arc<dyn Fn() -> Result<(), String> + Send + Sync>,
    ) -> Self {
        Self::spawn_with_transport(p4_path, live_guard, Loopback8547Rpc::default())
    }

    fn spawn_with_transport<T>(
        p4_path: String,
        live_guard: Arc<dyn Fn() -> Result<(), String> + Send + Sync>,
        mut transport: T,
    ) -> Self
    where
        T: ReadOnlyRpcTransport + Send + 'static,
    {
        let (job_tx, job_rx) = mpsc::sync_channel(AUTOMATIC_PREFETCH_QUEUE_CAPACITY);
        let (result_tx, result_rx) = mpsc::channel();
        let worker = thread::spawn(move || {
            let mut identity: Option<Result<ObservedNodeIdentity, String>> = None;
            let mut identity_attempts = 0u8;
            while let Ok(job) = job_rx.recv() {
                let result = execute_job(
                    job,
                    &mut transport,
                    &p4_path,
                    &live_guard,
                    &mut identity,
                    &mut identity_attempts,
                );
                if result_tx.send(result).is_err() {
                    break;
                }
            }
        });
        Self {
            jobs: Some(job_tx),
            results: result_rx,
            thread: Some(worker),
        }
    }

    pub fn try_submit(&self, job: AutomaticPrefetchJob) -> Result<(), String> {
        match self
            .jobs
            .as_ref()
            .ok_or("AUTOMATIC_PREFETCH_WORKER_STOPPED")?
            .try_send(job)
        {
            Ok(()) => Ok(()),
            Err(TrySendError::Full(_)) => Err("AUTOMATIC_PREFETCH_QUEUE_FULL".into()),
            Err(TrySendError::Disconnected(_)) => Err("AUTOMATIC_PREFETCH_WORKER_STOPPED".into()),
        }
    }

    pub fn try_result(&self) -> Result<AutomaticPrefetchResult, mpsc::TryRecvError> {
        self.results.try_recv()
    }

    pub fn shutdown_and_drain(&mut self) -> Vec<AutomaticPrefetchResult> {
        drop(self.jobs.take());
        let mut completed = Vec::new();
        if let Some(worker) = self.thread.take() {
            let deadline = std::time::Instant::now() + std::time::Duration::from_secs(5);
            while !worker.is_finished() && std::time::Instant::now() < deadline {
                match self
                    .results
                    .recv_timeout(std::time::Duration::from_millis(25))
                {
                    Ok(result) => completed.push(result),
                    Err(mpsc::RecvTimeoutError::Timeout) => {}
                    Err(mpsc::RecvTimeoutError::Disconnected) => break,
                }
            }
            // Each HTTP call has a 2 s hard deadline. After the caller turns
            // its shared guard off, queued work refuses before connecting.
            let _ = worker.join();
        }
        while let Ok(result) = self.results.try_recv() {
            completed.push(result);
        }
        completed
    }
}

impl Drop for AutomaticPrefetchWorker {
    fn drop(&mut self) {
        // Closing the final sender lets the worker exit after its bounded
        // current RPC deadline; never detach a child worker silently.
        drop(self.jobs.take());
        if let Some(worker) = self.thread.take() {
            let _ = worker.join();
        }
    }
}

pub(crate) fn execute_job<T: ReadOnlyRpcTransport>(
    job: AutomaticPrefetchJob,
    transport: &mut T,
    p4_path: &str,
    live_guard: &Arc<dyn Fn() -> Result<(), String> + Send + Sync>,
    identity_cache: &mut Option<Result<ObservedNodeIdentity, String>>,
    identity_attempts: &mut u8,
) -> AutomaticPrefetchResult {
    let Some(start_mono_ns) = raw_monotonic_ns() else {
        return blocked(
            job,
            Vec::new(),
            Vec::new(),
            "CLOCK_MONOTONIC unavailable before automatic job; fail closed".into(),
        );
    };
    if job.feed_received_mono_ns == 0 || start_mono_ns < job.feed_received_mono_ns {
        return blocked(
            job,
            Vec::new(),
            Vec::new(),
            "collector feed monotonic timestamp missing or from a different clock domain".into(),
        );
    }
    let feed_age_ns = start_mono_ns - job.feed_received_mono_ns;
    if feed_age_ns >= MAX_FEED_TO_PREDICTION_NS {
        return blocked(
            job,
            Vec::new(),
            vec![format!("feed_arrival_to_worker_start_ns={feed_age_ns}")],
            "queued feed became stale before automatic prefetch; prediction skipped".into(),
        );
    }
    let remaining =
        AUTOMATIC_JOB_DEADLINE.saturating_sub(std::time::Duration::from_nanos(feed_age_ns));
    let job_deadline = std::time::Instant::now() + remaining;
    let mut budgeted_transport = JobBudgetTransport {
        inner: transport,
        calls: 0,
        response_bytes: 0,
        deadline: job_deadline,
    };
    let transport = &mut budgeted_transport;
    if identity_cache.is_none() {
        *identity_attempts = identity_attempts.saturating_add(1);
        match observe_node_identity(transport, p4_path, live_guard, job_deadline) {
            Ok(identity) => *identity_cache = Some(Ok(identity)),
            Err(error) => {
                let fatal = error.contains("chain id mismatch")
                    || error.contains("client version mismatch");
                if fatal || *identity_attempts >= NODE_IDENTITY_BOOTSTRAP_MAX_ATTEMPTS {
                    *identity_cache = Some(Err(if fatal {
                        error.clone()
                    } else {
                        format!("runtime identity bootstrap retry cap reached: {error}")
                    }));
                }
                return blocked(job, Vec::new(), Vec::new(), error);
            }
        }
    }
    let identity = match identity_cache.as_ref() {
        Some(Ok(identity)) => identity.clone(),
        Some(Err(error)) => return blocked(job, Vec::new(), Vec::new(), error.clone()),
        None => {
            return blocked(
                job,
                Vec::new(),
                Vec::new(),
                "runtime identity bootstrap unavailable".into(),
            )
        }
    };
    if identity.chain_id != 4663
        || identity.client_version != feed_sequential_shadow::arbos::TARGET_NITRO_CLIENT_VERSION
    {
        return blocked(
            job,
            Vec::new(),
            Vec::new(),
            format!(
                "runtime identity mismatch: observed chain_id={} client_version={}",
                identity.chain_id, identity.client_version
            ),
        );
    }
    let mut dones = Vec::<PrefetchDone>::new();
    let mut phases = Vec::<PhaseRecord>::new();
    let mut missing = Vec::new();

    let phase1 = match system_parent_plan::phase1(job.anchor, job.l1_incoming_block_number) {
        Ok(plan) => plan,
        Err(error) => return blocked(job, phases, missing, format!("phase1 plan: {error}")),
    };
    let first = match execute_and_ingest(&phase1, transport, p4_path, live_guard, job_deadline) {
        Ok((phase, values)) => {
            phases.push(phase);
            values
        }
        Err(error) => return blocked(job, phases, missing, format!("phase1 RPC/ingest: {error}")),
    };
    dones.extend(first);

    // Resolve a non-empty timeout queue in source order: pointer -> ticket ->
    // timeout/windows. A missing or malformed word blocks only this candidate.
    if let Err(error) = prefetch_retryable_head(
        job.anchor,
        &mut dones,
        transport,
        p4_path,
        live_guard,
        &mut phases,
        job_deadline,
    ) {
        missing.push(format!("retryable_head_parent_reads_unavailable:{error}"));
    }

    // Nitro's ChainConfig is StorageBackedBytes in subspace 7. Read the
    // length first and only then request its exact slots at this same parent.
    let mut config_bytes = None;
    let config_length_request = chain_config_plan::length_request(job.anchor);
    match execute_request_group(
        job.anchor,
        vec![config_length_request.clone()],
        transport,
        p4_path,
        live_guard,
        job_deadline,
    ) {
        Ok((phase, mut length_values)) => {
            phases.push(phase);
            if let Some(length_done) = length_values.pop() {
                let exact_length = matches!(
                    length_done.value,
                    feed_state_mirror::PrefetchValue::Storage { value }
                        if value == alloy_primitives::U256::from(624u64)
                );
                if !exact_length {
                    missing.push(
                        "runtime_chain_config_length_not_exactly_624; no_data_slots_requested"
                            .into(),
                    );
                } else {
                    match chain_config_plan::data_requests(job.anchor, &length_done) {
                        Ok(requests) => match execute_request_group(
                            job.anchor,
                            requests,
                            transport,
                            p4_path,
                            live_guard,
                            job_deadline,
                        ) {
                            Ok((phase, values)) => {
                                phases.push(phase);
                                match chain_config_plan::assemble_bytes(
                                    job.anchor,
                                    &length_done,
                                    &values,
                                ) {
                                    Ok(bytes) => {
                                        // Keep the exact, ingested parent-state proofs in the
                                        // mirror. The canonical diff verifier needs these 21
                                        // requests to prove this config was unchanged.
                                        dones.push(length_done.clone());
                                        dones.extend(values.iter().cloned());
                                        let sha = Sha256::digest(&bytes);
                                        let sha256 = format!("{:x}", sha);
                                        let config_fields = decode_chain_config_fields(&bytes);
                                        let semantic_equal_official = config_fields
                                            .as_ref()
                                            .is_some_and(matches_pinned_chain_config);
                                        let config_matches = bytes.len() == 624
                                        && sha256 == feed_sequential_shadow::nitro_profile::CHAIN_CONFIG_BYTES_SHA256;
                                        if !config_matches || !semantic_equal_official {
                                            missing.push(format!(
                                            "runtime_chain_config_not_pinned_or_semantically_mismatched:length={},sha256={sha256},semantic_equal_official={semantic_equal_official}",
                                            bytes.len()
                                        ));
                                        }
                                        config_bytes = Some(RuntimeChainConfigBytes {
                                            schema:
                                                "feed_shadow_live.runtime_chain_config_bytes.v1",
                                            anchor: job.anchor,
                                            byte_length: bytes.len(),
                                            sha256,
                                            hex_bytes: format!("0x{}", hex_encode(&bytes)),
                                            canonical_recheck: true,
                                            mpt_verified: false,
                                            semantic_equal_official,
                                            config_fields,
                                            semantic_decode: if config_matches
                                                && semantic_equal_official
                                            {
                                                "PINNED_624_BYTE_HASH_AND_SEMANTIC_FIELDS_MATCH"
                                                    .into()
                                            } else {
                                                "HASH_OR_LENGTH_OR_SEMANTIC_MISMATCH; NOT_A_RUNTIME_PROFILE".into()
                                            },
                                        });
                                    }
                                    Err(error) => missing.push(format!(
                                        "runtime_chain_config_bytes_invalid:{error}"
                                    )),
                                }
                            }
                            Err(error) => missing
                                .push(format!("runtime_chain_config_data_prefetch_failed:{error}")),
                        },
                        Err(error) => {
                            missing.push(format!("runtime_chain_config_length_invalid:{error}"))
                        }
                    }
                }
            } else {
                missing.push("runtime_chain_config_length_response_missing".into());
            }
        }
        Err(error) => missing.push(format!(
            "runtime_chain_config_length_prefetch_failed:{error}"
        )),
    }
    if config_bytes.is_none() {
        missing.push("same_parent_runtime_ChainConfig_bytes_not_available".into());
    }

    match system_parent_plan::phase2_single_constraints(job.anchor, &dones) {
        Ok(plan) if plan.requests.is_empty() => phases.push(PhaseRecord {
            phase: plan.phase.into(),
            request_count: 0,
            response_count: 0,
            elapsed_ns: 0,
            response_bytes: 0,
            calls: Vec::new(),
        }),
        Ok(plan) => match execute_and_ingest(&plan, transport, p4_path, live_guard, job_deadline) {
            Ok((phase, values)) => {
                phases.push(phase);
                dones.extend(values);
            }
            Err(error) => missing.push(format!("single_constraint_vector_prefetch_failed:{error}")),
        },
        Err(error) => missing.push(format!(
            "single_constraint_vector_phase2_unavailable:{error}"
        )),
    }

    if let Some(account) = dones
        .iter()
        .find(|d| {
            d.request
                .address
                .to_string()
                .eq_ignore_ascii_case(system_parent_plan::HISTORY_STORAGE_ADDRESS)
                && matches!(d.request.field, feed_state_mirror::MissingField::Account)
        })
        .cloned()
    {
        match system_parent_plan::history_code_request(job.anchor, &account) {
            Ok(request) => match execute_request_group(
                job.anchor,
                vec![request],
                transport,
                p4_path,
                live_guard,
                job_deadline,
            ) {
                Ok((phase, values)) => {
                    phases.push(phase);
                    dones.extend(values);
                }
                Err(error) => missing.push(format!("history_storage_code_prefetch_failed:{error}")),
            },
            Err(error) => missing.push(format!("history_storage_code_unavailable:{error}")),
        }
    }

    let mut snapshot = MirrorSnapshot {
        schema_version: 1,
        anchor: job.anchor,
        complete: false,
        entries: dones,
    };
    let causal_header_evidence = Some(causal_header(&job, &snapshot.entries));
    let mut block_output = None;
    let mut block_output_attempts = 0u32;
    let mut input_value = match config_bytes
        .as_ref()
        .ok_or("same-anchor runtime ChainConfig missing")
        .map_err(str::to_string)
        .and_then(|config| {
            crate::automatic_input::build_diagnostic_block_input(
                &job,
                &snapshot,
                config,
                &snapshot.entries,
                &identity.client_version,
            )
        }) {
        Ok(input) => Some(input),
        Err(error) => {
            missing.push(format!("diagnostic_block_input_not_constructible:{error}"));
            None
        }
    };
    let mut read_requests = phases
        .iter()
        .map(|phase| phase.request_count)
        .sum::<usize>();
    for attempt in 0..AUTOMATIC_JOB_RETRY_ROUND_CAP {
        if std::time::Instant::now() >= job_deadline {
            missing.push("automatic_job_5s_absolute_deadline_reached".into());
            break;
        }
        let Some(input) = input_value.as_mut() else {
            break;
        };
        if let Err(error) = live_guard() {
            missing.push(format!(
                "automatic_job_guard_refused_before_run_block:{error}"
            ));
            break;
        }
        let output = crate::automatic_input::execute_block_input(input);
        block_output_attempts = block_output_attempts.saturating_add(1);
        if let Err(error) = live_guard() {
            missing.push(format!(
                "automatic_job_guard_refused_after_run_block:{error}"
            ));
            block_output = Some(output);
            break;
        }
        let requests: Vec<PrefetchRequest> =
            match output.get("prefetch_requests").and_then(Value::as_array) {
                Some(values) if !values.is_empty() => {
                    match serde_json::from_value(Value::Array(values.clone())) {
                        Ok(requests) => requests,
                        Err(error) => {
                            missing.push(format!("diagnostic_readset_decode:{error}"));
                            block_output = Some(output);
                            break;
                        }
                    }
                }
                _ => {
                    block_output = Some(output);
                    break;
                }
            };
        if requests.len() > 128
            || read_requests.saturating_add(requests.len()) > AUTOMATIC_JOB_READ_FIELD_CAP
        {
            missing.push("diagnostic_parent_readset_exceeded_256_request_cap".into());
            block_output = Some(output);
            break;
        }
        read_requests += requests.len();
        match execute_request_group(
            job.anchor,
            requests,
            transport,
            p4_path,
            live_guard,
            job_deadline,
        ) {
            Ok((phase, values)) => {
                phases.push(PhaseRecord {
                    phase: format!("diagnostic_readset_retry_{}", attempt + 1),
                    ..phase
                });
                snapshot.entries.extend(values);
                input["parent_snapshot"] = json!(snapshot.clone());
            }
            Err(error) => {
                missing.push(format!("diagnostic_readset_prefetch_failed:{error}"));
                block_output = Some(output);
                break;
            }
        }
        block_output = Some(output);
    }
    if block_output_attempts as usize >= AUTOMATIC_JOB_RETRY_ROUND_CAP
        && block_output.as_ref().is_some_and(|o| {
            o.get("prefetch_requests")
                .and_then(Value::as_array)
                .is_some_and(|v| !v.is_empty())
        })
    {
        missing.push("diagnostic_readset_retry_round_cap_128_reached".into());
    }
    let library_qualified = block_output.as_ref().is_some_and(|o| {
        o.pointer("/qualification/qualified")
            .and_then(Value::as_bool)
            == Some(true)
    });
    let prediction_done_mono_ns = block_output.as_ref().and_then(|_| raw_monotonic_ns());
    let within_job_deadline = std::time::Instant::now() <= job_deadline;
    if !within_job_deadline {
        missing.push("automatic_job_5s_absolute_deadline_exceeded".into());
    }
    let prediction_counted = library_qualified
        && job.feed_received_mono_ns > 0
        && within_job_deadline
        && prediction_done_mono_ns.is_some_and(|mono| mono > job.feed_received_mono_ns);
    let qualified = library_qualified && prediction_counted;
    if library_qualified && !prediction_counted {
        missing.push(
            "library_qualified_result_missing_valid_same_host_prediction_clock_or_feed_clock"
                .into(),
        );
    }
    let final_overlay = block_output
        .as_ref()
        .and_then(|output| output.get("final_overlay"))
        .filter(|overlay| !overlay.is_null())
        .cloned();
    let state_evidence = match compress_state_evidence(Some(&snapshot), final_overlay.as_ref()) {
        Ok(evidence) => evidence,
        Err(error) => {
            missing.push(format!("state_evidence_compression_failed:{error}"));
            None
        }
    };
    let emitted_snapshot = if state_evidence.is_some() {
        if let (Some(output), Some(_)) = (block_output.as_mut(), final_overlay.as_ref()) {
            if let Some(object) = output.as_object_mut() {
                object.insert("final_overlay".into(), Value::Null);
            }
        }
        None
    } else {
        Some(snapshot)
    };
    let calls_count: u32 = phases.iter().map(|p| p.calls.len() as u32).sum();
    AutomaticPrefetchResult {
        schema: "feed_shadow_live.automatic_prefetch.v1",
        kind: if block_output.is_some() { "simulation_result" } else { "automatic_prefetch_result" },
        status: if qualified { "QUALIFIED_BLOCK_PREDICTION" } else if block_output_attempts > 0 { "UNQUALIFIED_BLOCK_EXECUTION" } else { "SYSTEM_PREFETCHED_BLOCK_EXECUTION_NOT_READY" }.into(),
        sequence_number: job.sequence_number,
        feed_received_mono_ns: job.feed_received_mono_ns,
        anchor: job.anchor,
        observed_client_version: Some(identity.client_version),
        observed_chain_id: Some(identity.chain_id),
        identity_proof_mono_ns: Some(identity.proof_mono_ns),
        phases,
        snapshot: emitted_snapshot,
        state_evidence,
        runtime_chain_config: config_bytes,
        causal_header_evidence,
        result: block_output,
        block_output_attempts,
        prediction_done_mono_ns,
        missing_context: missing,
        coverage_notes: vec![
            "snapshot.complete=false: only this candidate's requested parent read-set was prefetched; arbitrary unobserved state is not mirrored".into(),
            "RPC eth_getProof responses are anchor-bound and canonical-rechecked but are not locally MPT-verified".into(),
        ],
        qualified,
        prediction_counted,
        net_counted: false,
        complete_mirror: false,
        execution_ready: qualified,
        detail: Some(if block_output_attempts > 0 { "BlockInput was built from feed-time candidate and same-parent prefetch; run_block output remains governed by library qualification gates." } else { "No run_block output was produced because source-bound parent context could not be assembled." }.into()),
        execution_mode: Some("COLD".into()),
        hot_path_rpc_calls: Some(calls_count),
    }
}

pub(crate) fn observe_node_identity<T: ReadOnlyRpcTransport>(
    transport: &mut T,
    p4_path: &str,
    live_guard: &Arc<dyn Fn() -> Result<(), String> + Send + Sync>,
    deadline: std::time::Instant,
) -> Result<ObservedNodeIdentity, String> {
    let mut call = |method: &str| -> Result<Value, String> {
        if std::time::Instant::now() >= deadline {
            return Err("runtime identity bootstrap exceeded feed-job deadline".into());
        }
        live_guard().map_err(|e| format!("identity preflight guard refused: {e}"))?;
        if std::path::Path::new(p4_path).exists() {
            return Err("P4_WINDOW_PRESENT during runtime identity bootstrap".into());
        }
        let call_deadline =
            (std::time::Instant::now() + crate::rpc_adapter::RPC_TIMEOUT).min(deadline);
        let response = transport.call(method, &[], call_deadline);
        let after_guard = live_guard();
        if std::path::Path::new(p4_path).exists() {
            return Err("P4_WINDOW_PRESENT after runtime identity bootstrap".into());
        }
        after_guard.map_err(|e| format!("identity postflight guard refused: {e}"))?;
        if std::time::Instant::now() > call_deadline {
            return Err(format!(
                "runtime identity {method} exceeded absolute RPC deadline"
            ));
        }
        response
    };
    let chain_value = call("eth_chainId")?;
    let chain_text = chain_value
        .as_str()
        .ok_or("eth_chainId returned non-string result")?;
    let chain_id = u64::from_str_radix(chain_text.strip_prefix("0x").unwrap_or(chain_text), 16)
        .map_err(|e| format!("eth_chainId malformed: {e}"))?;
    if chain_id != 4663 {
        return Err(format!(
            "runtime chain id mismatch: observed {chain_id}, expected 4663"
        ));
    }
    let version_value = call("web3_clientVersion")?;
    let client_version = version_value
        .as_str()
        .ok_or("web3_clientVersion returned non-string result")?
        .to_owned();
    if client_version != feed_sequential_shadow::arbos::TARGET_NITRO_CLIENT_VERSION {
        return Err(format!(
            "runtime client version mismatch: observed {client_version}"
        ));
    }
    let proof_mono_ns = raw_monotonic_ns().ok_or("CLOCK_MONOTONIC failed after identity RPC")?;
    Ok(ObservedNodeIdentity {
        client_version,
        chain_id,
        proof_mono_ns,
    })
}

fn storage_value(
    anchor: BlockAnchor,
    dones: &[PrefetchDone],
    slot: alloy_primitives::B256,
) -> Option<alloy_primitives::U256> {
    dones.iter().find_map(|done| {
        if done.request.anchor_number != anchor.number
            || done.request.anchor_hash != anchor.hash
            || done.request.epoch != anchor.epoch
            || done.request.address.to_string().to_ascii_lowercase()
                != system_parent_plan::ARBOS_STATE_ADDRESS
            || done.request.field
                != feed_state_mirror::MissingField::Storage(alloy_primitives::U256::from_be_slice(
                    slot.as_slice(),
                ))
            || done.provenance.anchor_number != anchor.number
            || done.provenance.anchor_hash != anchor.hash
            || done.provenance.epoch != anchor.epoch
            || done.provenance.source != feed_state_mirror::EvidenceSource::RpcParentState
            || done.provenance.phase != feed_state_mirror::EvidencePhase::BlockEnd
        {
            return None;
        }
        match done.value {
            feed_state_mirror::PrefetchValue::Storage { value } => Some(value),
            _ => None,
        }
    })
}

fn prefetch_retryable_head<T: ReadOnlyRpcTransport>(
    anchor: BlockAnchor,
    dones: &mut Vec<PrefetchDone>,
    transport: &mut T,
    p4_path: &str,
    live_guard: &Arc<dyn Fn() -> Result<(), String> + Send + Sync>,
    phases: &mut Vec<PhaseRecord>,
    job_deadline: std::time::Instant,
) -> Result<(), String> {
    let pointer = |offset| {
        feed_sequential_shadow::pricing_layout::arbos_nested_storage_slot(&[&[2u8], &[0u8]], offset)
    };
    let (Some(put), Some(get)) = (
        storage_value(anchor, dones, pointer(0)),
        storage_value(anchor, dones, pointer(1)),
    ) else {
        return Err("queue put/get pointer absent or not source-bound to parent anchor".into());
    };
    if put > alloy_primitives::U256::from(u64::MAX) || get > alloy_primitives::U256::from(u64::MAX)
    {
        return Err("queue pointer is not canonical uint64".into());
    }
    let put = put.to::<u64>();
    let get = get.to::<u64>();
    if put == get {
        return Ok(());
    }
    if put < get {
        return Err(format!(
            "queue pointer invariant failed: put={put} < get={get}"
        ));
    }
    let ticket_request = system_parent_plan::retryable_head_ticket_request(anchor, get);
    let (phase, mut ticket_values) = execute_request_group(
        anchor,
        vec![ticket_request],
        transport,
        p4_path,
        live_guard,
        job_deadline,
    )?;
    phases.push(PhaseRecord {
        phase: "retryable_head_ticket".into(),
        ..phase
    });
    let ticket_done = ticket_values
        .pop()
        .ok_or("retryable queue head ticket response missing")?;
    let ticket = match ticket_done.value {
        feed_state_mirror::PrefetchValue::Storage { value } => {
            alloy_primitives::B256::from(value.to_be_bytes::<32>())
        }
        _ => return Err("retryable queue head ticket is not a storage word".into()),
    };
    dones.push(ticket_done);
    let (phase, fields) = execute_request_group(
        anchor,
        system_parent_plan::retryable_head_timeout_requests(anchor, ticket).to_vec(),
        transport,
        p4_path,
        live_guard,
        job_deadline,
    )?;
    phases.push(PhaseRecord {
        phase: "retryable_head_timeout_windows".into(),
        ..phase
    });
    dones.extend(fields);
    Ok(())
}

fn execute_and_ingest<T: ReadOnlyRpcTransport>(
    plan: &SystemParentPlan,
    transport: &mut T,
    p4_path: &str,
    live_guard: &Arc<dyn Fn() -> Result<(), String> + Send + Sync>,
    job_deadline: std::time::Instant,
) -> Result<(PhaseRecord, Vec<PrefetchDone>), String> {
    let before = std::time::Instant::now();
    let execution = execute_plan_until(
        plan.anchor,
        &plan.requests,
        &plan.rpc_plan,
        transport,
        job_deadline,
        &mut || {
            if std::path::Path::new(p4_path).exists() {
                return Err("P4_WINDOW_PRESENT".into());
            }
            live_guard()
        },
    )?;
    let dones = system_parent_plan::ingest_responses(plan, &execution.responses)?;
    Ok((
        PhaseRecord {
            phase: plan.phase.into(),
            request_count: plan.requests.len(),
            response_count: dones.len(),
            elapsed_ns: before.elapsed().as_nanos(),
            response_bytes: execution.total_response_bytes,
            calls: execution.call_timing,
        },
        dones,
    ))
}

pub(crate) fn execute_request_group<T: ReadOnlyRpcTransport>(
    anchor: BlockAnchor,
    requests: Vec<PrefetchRequest>,
    transport: &mut T,
    p4_path: &str,
    live_guard: &Arc<dyn Fn() -> Result<(), String> + Send + Sync>,
    job_deadline: std::time::Instant,
) -> Result<(PhaseRecord, Vec<PrefetchDone>), String> {
    let plan = plan_for_requests(anchor, &requests).map_err(|e| e.to_string())?;
    let before = std::time::Instant::now();
    let execution = execute_plan_until(
        anchor,
        &requests,
        &plan,
        transport,
        job_deadline,
        &mut || {
            if std::path::Path::new(p4_path).exists() {
                return Err("P4_WINDOW_PRESENT".into());
            }
            live_guard()
        },
    )?;
    let dones = ingest(&plan, &requests, &execution.responses).map_err(|e| e.to_string())?;
    Ok((
        PhaseRecord {
            phase: "history_storage_code".into(),
            request_count: requests.len(),
            response_count: dones.len(),
            elapsed_ns: before.elapsed().as_nanos(),
            response_bytes: execution.total_response_bytes,
            calls: execution.call_timing,
        },
        dones,
    ))
}

fn blocked(
    job: AutomaticPrefetchJob,
    phases: Vec<PhaseRecord>,
    missing_context: Vec<String>,
    detail: String,
) -> AutomaticPrefetchResult {
    let calls_count = phases.iter().map(|p| p.calls.len() as u32).sum();
    AutomaticPrefetchResult {
        schema: "feed_shadow_live.automatic_prefetch.v1",
        kind: "automatic_prefetch_result",
        status: if detail.contains("P4_WINDOW") {
            "STOPPED_P4_GUARD"
        } else {
            "PREFETCH_FAILED_NO_SIMULATION"
        }
        .into(),
        sequence_number: job.sequence_number,
        feed_received_mono_ns: job.feed_received_mono_ns,
        anchor: job.anchor,
        observed_client_version: None,
        observed_chain_id: None,
        identity_proof_mono_ns: None,
        phases,
        snapshot: None,
        state_evidence: None,
        runtime_chain_config: None,
        causal_header_evidence: None,
        result: None,
        block_output_attempts: 0,
        prediction_done_mono_ns: None,
        missing_context,
        coverage_notes: vec!["no complete parent mirror is claimed".into()],
        qualified: false,
        prediction_counted: false,
        net_counted: false,
        complete_mirror: false,
        execution_ready: false,
        detail: Some(detail),
        execution_mode: Some("COLD".into()),
        hot_path_rpc_calls: Some(calls_count),
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use alloy_primitives::{B256, KECCAK256_EMPTY};
    use serde_json::{json, Value};
    use std::io::Read;
    use std::sync::atomic::{AtomicUsize, Ordering};
    use std::time::Instant;

    struct FakeRpc {
        anchor: BlockAnchor,
        calls: usize,
        chain_config_bytes: Option<Vec<u8>>,
    }
    struct FakeIdentityRpc {
        chain_id: Value,
        client_version: Value,
        methods: Vec<String>,
    }
    impl ReadOnlyRpcTransport for FakeIdentityRpc {
        fn call(
            &mut self,
            method: &str,
            _params: &[Value],
            _deadline: Instant,
        ) -> Result<Value, String> {
            self.methods.push(method.to_owned());
            match method {
                "eth_chainId" => Ok(self.chain_id.clone()),
                "web3_clientVersion" => Ok(self.client_version.clone()),
                _ => Err(format!("unexpected method {method}")),
            }
        }
    }
    impl ReadOnlyRpcTransport for FakeRpc {
        fn call(
            &mut self,
            method: &str,
            params: &[Value],
            _deadline: Instant,
        ) -> Result<Value, String> {
            self.calls += 1;
            match method {
                "eth_chainId" => Ok(json!("0x1237")),
                "web3_clientVersion" => Ok(json!(
                    feed_sequential_shadow::arbos::TARGET_NITRO_CLIENT_VERSION
                )),
                "eth_getBlockByNumber" => {
                    let number = params.first().and_then(Value::as_str).unwrap_or("");
                    if number == "latest" || number == format!("0x{:x}", self.anchor.number) {
                        Ok(
                            json!({"number":format!("0x{:x}",self.anchor.number),"hash":format!("{:#x}",self.anchor.hash),"parentHash":format!("{:#x}",B256::repeat_byte(0x33))}),
                        )
                    } else {
                        Err("unexpected anchor number".into())
                    }
                }
                "eth_getProof" => {
                    let address = params.first().cloned().unwrap_or(Value::Null);
                    let slots = params
                        .get(1)
                        .and_then(Value::as_array)
                        .cloned()
                        .unwrap_or_default();
                    let config_values = self.chain_config_bytes.as_ref().map(|bytes| {
                        let length_done = PrefetchDone {
                            request: chain_config_plan::length_request(self.anchor),
                            value: feed_state_mirror::PrefetchValue::Storage {
                                value: alloy_primitives::U256::from(624),
                            },
                            provenance: feed_state_mirror::ParentState::at(self.anchor),
                        };
                        let requests =
                            chain_config_plan::data_requests(self.anchor, &length_done).unwrap();
                        let mut values = std::collections::HashMap::new();
                        values.insert(
                            format!(
                                "{:#x}",
                                match length_done.request.field {
                                    feed_state_mirror::MissingField::Storage(slot) => slot,
                                    _ => unreachable!(),
                                }
                            ),
                            alloy_primitives::U256::from(624),
                        );
                        for (index, request) in requests.iter().enumerate() {
                            let begin = index * 32;
                            let end = (begin + 32).min(bytes.len());
                            let chunk = &bytes[begin..end];
                            let mut word = [0u8; 32];
                            word[32 - chunk.len()..].copy_from_slice(chunk);
                            if let feed_state_mirror::MissingField::Storage(slot) = request.field {
                                values.insert(
                                    format!("{slot:#x}"),
                                    alloy_primitives::U256::from_be_bytes(word),
                                );
                            }
                        }
                        values
                    });
                    let storage_proof = slots
                        .into_iter()
                        .map(|key| {
                            let value = config_values
                                .as_ref()
                                .and_then(|values| key.as_str().and_then(|key| values.get(key)))
                                .copied()
                                .unwrap_or(alloy_primitives::U256::ZERO);
                            json!({"key":key,"value":format!("{value:#x}"),"proof":["0xc0"]})
                        })
                        .collect::<Vec<_>>();
                    Ok(
                        json!({"address":address,"balance":"0x1","nonce":"0x1","codeHash":format!("{:#x}",KECCAK256_EMPTY),"accountProof":["0xc0"],"storageProof":storage_proof}),
                    )
                }
                "eth_getCode" => Ok(json!("0x")),
                other => Err(format!("unexpected method {other}")),
            }
        }
    }

    fn anchor() -> BlockAnchor {
        BlockAnchor {
            number: 100,
            hash: B256::repeat_byte(0x44),
            epoch: 7,
        }
    }

    #[test]
    fn state_evidence_transport_gzip_roundtrips_snapshot_and_overlay_with_digest() {
        let snapshot = MirrorSnapshot {
            schema_version: 1,
            anchor: anchor(),
            complete: false,
            entries: vec![],
        };
        let overlay = json!({
            "changed_accounts":2,
            "storage":vec!["0xdeadbeef"; 256],
            "code_hash":"0x1234"
        });
        let blob = compress_state_evidence(Some(&snapshot), Some(&overlay))
            .unwrap()
            .unwrap();
        assert_eq!(blob.schema, "feed_shadow_live.state_evidence_transport.v1");
        assert_eq!(blob.payload_schema, "feed_shadow_live.state_evidence.v1");
        let compressed = BASE64.decode(&blob.payload_base64).unwrap();
        assert_eq!(compressed.len(), blob.compressed_bytes);
        let mut decoded = Vec::new();
        flate2::read::GzDecoder::new(compressed.as_slice())
            .read_to_end(&mut decoded)
            .unwrap();
        assert_eq!(decoded.len(), blob.uncompressed_bytes);
        assert_eq!(
            format!("{:x}", Sha256::digest(&decoded)),
            blob.source_sha256
        );
        let payload: Value = serde_json::from_slice(&decoded).unwrap();
        assert_eq!(payload["schema"], "feed_shadow_live.state_evidence.v1");
        assert_eq!(payload["snapshot"]["anchor"]["number"], 100);
        assert_eq!(payload["final_overlay"]["changed_accounts"], 2);
        assert!(blob.compressed_bytes < blob.uncompressed_bytes);
    }

    #[test]
    fn runtime_identity_is_loopback_allowlisted_and_bound_to_chain_and_client_build() {
        let guard: Arc<dyn Fn() -> Result<(), String> + Send + Sync> = Arc::new(|| Ok(()));
        let mut rpc = FakeIdentityRpc {
            chain_id: json!("0x1237"),
            client_version: json!(feed_sequential_shadow::arbos::TARGET_NITRO_CLIENT_VERSION),
            methods: Vec::new(),
        };
        let observed = observe_node_identity(
            &mut rpc,
            "/definitely-absent",
            &guard,
            Instant::now() + std::time::Duration::from_secs(3),
        )
        .unwrap();
        assert_eq!(observed.chain_id, 4663);
        assert_eq!(
            observed.client_version,
            feed_sequential_shadow::arbos::TARGET_NITRO_CLIENT_VERSION
        );
        assert!(observed.proof_mono_ns > 0);
        assert_eq!(rpc.methods, ["eth_chainId", "web3_clientVersion"]);

        let mut wrong = FakeIdentityRpc {
            chain_id: json!("0x1237"),
            client_version: json!("nitro/v3.12.1-wrong/linux-amd64"),
            methods: Vec::new(),
        };
        assert!(observe_node_identity(
            &mut wrong,
            "/definitely-absent",
            &guard,
            Instant::now() + std::time::Duration::from_secs(3),
        )
        .unwrap_err()
        .contains("client version mismatch"));
    }

    #[test]
    fn chain_config_profile_fields_are_parsed_from_bytes_not_caller_flags() {
        let raw = br#"{"chainId":4663,"arbitrum":{"EnableArbOS":true,"AllowDebugPrecompiles":false,"DataAvailabilityCommittee":false,"InitialArbOSVersion":51,"MaxCodeSize":98304,"MaxInitCodeSize":196608}}"#;
        let parsed = decode_chain_config_fields(raw).unwrap();
        assert!(matches_pinned_chain_config(&parsed));
        let mut altered = parsed;
        altered.allow_debug_precompiles = true;
        assert!(!matches_pinned_chain_config(&altered));
    }

    #[test]
    fn causal_header_uses_only_feed_parent_facts_and_noop_multigas_fee() {
        let a = anchor();
        let owner: alloy_primitives::Address =
            system_parent_plan::ARBOS_STATE_ADDRESS.parse().unwrap();
        let request = |slot: alloy_primitives::B256| PrefetchRequest {
            anchor_number: a.number,
            anchor_hash: a.hash,
            epoch: a.epoch,
            address: owner,
            field: feed_state_mirror::MissingField::Storage(alloy_primitives::U256::from_be_slice(
                slot.as_slice(),
            )),
        };
        let done = |request: PrefetchRequest, value: alloy_primitives::U256| PrefetchDone {
            request,
            value: feed_state_mirror::PrefetchValue::Storage { value },
            provenance: feed_state_mirror::ParentState::at(a),
        };
        let entries = vec![
            done(
                request(feed_sequential_shadow::arbos::arbos_storage_slot(0, 0)),
                alloy_primitives::U256::from(61),
            ),
            done(
                request(
                    feed_sequential_shadow::pricing_layout::arbos_nested_storage_slot(
                        &[&[1u8], &[1u8]],
                        0,
                    ),
                ),
                alloy_primitives::U256::ZERO,
            ),
            done(
                request(
                    feed_sequential_shadow::pricing_layout::arbos_nested_storage_slot(&[&[1u8]], 2),
                ),
                alloy_primitives::U256::from(1234),
            ),
        ];
        let job = AutomaticPrefetchJob {
            sequence_number: 101,
            feed_received_mono_ns: 1000,
            anchor: a,
            l1_incoming_block_number: 42,
            raw_event: serde_json::json!({"kind":"feed"}),
            causal_candidate: serde_json::json!({
                "feed_source_reported_block_hash":format!("{:#x}", B256::repeat_byte(0x55)),
                "parent_anchor":{"timestamp":99},
                "child_header_known_fields":{"number":101,"parent_hash":format!("{:#x}",a.hash),"timestamp":100,"gas_limit":1u64<<50,"coinbase":"0x0000000000000000000000000000000000000001","difficulty":1,"mix_digest":format!("{:#x}", B256::repeat_byte(0x66)),"extra_data":"0x"}
            }),
        };
        let header = causal_header(&job, &entries);
        assert_eq!(header.block_number, Some(101));
        assert_eq!(
            header.base_fee_per_gas,
            Some(alloy_primitives::U256::from(1234))
        );
        assert_eq!(
            header.prevrandao,
            Some(B256::from(alloy_primitives::U256::from(1)))
        );
        assert_eq!(header.source_reported_hash_independently_verified, false);
        assert_eq!(header.blob_excess_gas, None);
        assert_eq!(header.slot_number, None);
        assert!(header.missing.is_empty());
    }

    #[test]
    fn phase1_worker_ingests_anchor_bound_data_but_does_not_claim_execution_ready() {
        let a = anchor();
        let guard_calls = Arc::new(AtomicUsize::new(0));
        let count = guard_calls.clone();
        let guard: Arc<dyn Fn() -> Result<(), String> + Send + Sync> = Arc::new(move || {
            count.fetch_add(1, Ordering::SeqCst);
            Ok(())
        });
        let worker = AutomaticPrefetchWorker::spawn_with_transport(
            "/definitely-absent".into(),
            guard,
            FakeRpc {
                anchor: a,
                calls: 0,
                chain_config_bytes: None,
            },
        );
        worker
            .try_submit(AutomaticPrefetchJob {
                sequence_number: 101,
                feed_received_mono_ns: raw_monotonic_ns().unwrap(),
                anchor: a,
                l1_incoming_block_number: 42,
                raw_event: serde_json::json!({"kind":"feed"}),
                causal_candidate: serde_json::json!({"kind":"causal_input_candidate"}),
            })
            .unwrap();
        let result = worker
            .results
            .recv_timeout(std::time::Duration::from_secs(2))
            .unwrap();
        assert_eq!(result.status, "SYSTEM_PREFETCHED_BLOCK_EXECUTION_NOT_READY");
        assert!(result.snapshot.is_none());
        let evidence = result.state_evidence.as_ref().unwrap();
        let compressed = BASE64.decode(&evidence.payload_base64).unwrap();
        let mut decoded = Vec::new();
        flate2::read::GzDecoder::new(compressed.as_slice())
            .read_to_end(&mut decoded)
            .unwrap();
        assert_eq!(decoded.len(), evidence.uncompressed_bytes);
        assert_eq!(
            format!("{:x}", Sha256::digest(&decoded)),
            evidence.source_sha256
        );
        let state_payload: Value = serde_json::from_slice(&decoded).unwrap();
        let snapshot: MirrorSnapshot =
            serde_json::from_value(state_payload["snapshot"].clone()).unwrap();
        assert_eq!(snapshot.anchor, a);
        assert!(!snapshot.complete);
        assert_eq!(snapshot.entries.len(), 32); // 31 phase-1 results + history code
        assert_eq!(result.execution_ready, false);
        assert_eq!(result.prediction_counted, false);
        let planned_calls = result
            .phases
            .iter()
            .map(|phase| phase.calls.len())
            .sum::<usize>();
        assert_eq!(guard_calls.load(Ordering::SeqCst), 2 * (planned_calls + 2));
        assert!(result
            .coverage_notes
            .iter()
            .any(|x| x.contains("snapshot.complete=false")));
    }

    #[test]
    fn execute_job_retains_real_chain_config_dones_for_canonical_inheritance() {
        let fixture: Value =
            serde_json::from_str(include_str!("../fixtures/t009-hot-happy.json")).unwrap();
        let hex = fixture["frame"]["runtime_chain_config"]["hex_bytes"]
            .as_str()
            .unwrap()
            .trim_start_matches("0x");
        let config_bytes = (0..hex.len())
            .step_by(2)
            .map(|index| u8::from_str_radix(&hex[index..index + 2], 16).unwrap())
            .collect::<Vec<_>>();
        let a = anchor();
        let feed_mono = raw_monotonic_ns().unwrap();
        let job = AutomaticPrefetchJob {
            sequence_number: 102,
            feed_received_mono_ns: feed_mono,
            anchor: a,
            l1_incoming_block_number: 42,
            raw_event: json!({"kind":"feed"}),
            causal_candidate: json!({"kind":"causal_input_candidate"}),
        };
        let guard: Arc<dyn Fn() -> Result<(), String> + Send + Sync> = Arc::new(|| Ok(()));
        let mut rpc = FakeRpc {
            anchor: a,
            calls: 0,
            chain_config_bytes: Some(config_bytes),
        };
        let mut identity = Some(Ok(ObservedNodeIdentity {
            client_version: feed_sequential_shadow::arbos::TARGET_NITRO_CLIENT_VERSION.into(),
            chain_id: 4663,
            proof_mono_ns: feed_mono,
        }));
        let mut attempts = 1;
        let result = execute_job(
            job,
            &mut rpc,
            "/definitely-absent",
            &guard,
            &mut identity,
            &mut attempts,
        );
        let blob = result
            .state_evidence
            .as_ref()
            .expect("production job should emit snapshot evidence");
        let compressed = BASE64.decode(&blob.payload_base64).unwrap();
        let mut payload_bytes = Vec::new();
        flate2::read::GzDecoder::new(compressed.as_slice())
            .read_to_end(&mut payload_bytes)
            .unwrap();
        let payload: Value = serde_json::from_slice(&payload_bytes).unwrap();
        let snapshot: MirrorSnapshot = serde_json::from_value(payload["snapshot"].clone()).unwrap();
        let length_request = chain_config_plan::length_request(a);
        let length_done = snapshot
            .entries
            .iter()
            .find(|done| done.request == length_request)
            .unwrap();
        let data_requests = chain_config_plan::data_requests(a, length_done).unwrap();
        assert_eq!(data_requests.len(), 20);
        for request in &data_requests {
            assert!(
                snapshot.entries.iter().any(|done| done.request == *request),
                "missing production ChainConfig proof for {request:?}"
            );
        }
        assert_eq!(
            result.runtime_chain_config.as_ref().unwrap().sha256,
            fixture["frame"]["runtime_chain_config"]["sha256"]
        );

        let frame = crate::hot_state::HotParentFrame {
            anchor: a,
            snapshot: snapshot.clone(),
            runtime_chain_config: result.runtime_chain_config.unwrap(),
            dones: snapshot.entries,
            ready_mono_ns: feed_mono,
            generation: 1,
        };
        let next_hash = B256::repeat_byte(0x77);
        let diff = crate::hot_state::BlockDiffEvidence {
            head: crate::hot_state::CanonicalBlockHeader {
                number: a.number + 1,
                hash: next_hash,
                parent_hash: a.hash,
                timestamp: 101,
            },
            tx_count: 0,
            canonical_tx_hashes: Vec::new(),
            traces: Vec::new(),
            is_pool_logs_only: false,
        };
        let next = crate::hot_state::apply_canonical_diff(
            &frame,
            &diff,
            None,
            raw_monotonic_ns().unwrap() + 1,
        )
        .expect("real production-read set must support canonical inheritance");
        assert_eq!(next.runtime_chain_config.anchor.number, a.number + 1);
    }

    #[test]
    fn guard_refusal_stops_before_or_after_call_and_never_emits_snapshot() {
        let a = anchor();
        let calls = Arc::new(AtomicUsize::new(0));
        let count = calls.clone();
        let guard: Arc<dyn Fn() -> Result<(), String> + Send + Sync> = Arc::new(move || {
            let n = count.fetch_add(1, Ordering::SeqCst);
            if n >= 1 {
                Err("observer health expired".into())
            } else {
                Ok(())
            }
        });
        let worker = AutomaticPrefetchWorker::spawn_with_transport(
            "/definitely-absent".into(),
            guard,
            FakeRpc {
                anchor: a,
                calls: 0,
                chain_config_bytes: None,
            },
        );
        worker
            .try_submit(AutomaticPrefetchJob {
                sequence_number: 101,
                feed_received_mono_ns: raw_monotonic_ns().unwrap(),
                anchor: a,
                l1_incoming_block_number: 42,
                raw_event: serde_json::json!({"kind":"feed"}),
                causal_candidate: serde_json::json!({"kind":"causal_input_candidate"}),
            })
            .unwrap();
        let result = worker
            .results
            .recv_timeout(std::time::Duration::from_secs(2))
            .unwrap();
        assert_eq!(result.status, "PREFETCH_FAILED_NO_SIMULATION");
        assert!(result.detail.unwrap().contains("observer health expired"));
        assert!(result.snapshot.is_none());
        assert_eq!(calls.load(Ordering::SeqCst), 2);
    }

    #[test]
    fn stale_queued_feed_is_skipped_before_any_rpc_guard_or_call() {
        let a = anchor();
        let guard_calls = Arc::new(AtomicUsize::new(0));
        let count = guard_calls.clone();
        let guard: Arc<dyn Fn() -> Result<(), String> + Send + Sync> = Arc::new(move || {
            count.fetch_add(1, Ordering::SeqCst);
            Ok(())
        });
        let worker = AutomaticPrefetchWorker::spawn_with_transport(
            "/definitely-absent".into(),
            guard,
            FakeRpc {
                anchor: a,
                calls: 0,
                chain_config_bytes: None,
            },
        );
        worker
            .try_submit(AutomaticPrefetchJob {
                sequence_number: 101,
                feed_received_mono_ns: 1,
                anchor: a,
                l1_incoming_block_number: 42,
                raw_event: serde_json::json!({"kind":"feed"}),
                causal_candidate: serde_json::json!({"kind":"causal_input_candidate"}),
            })
            .unwrap();
        let result = worker
            .results
            .recv_timeout(std::time::Duration::from_secs(2))
            .unwrap();
        assert!(result.detail.unwrap().contains("queued feed became stale"));
        assert!(result.phases.is_empty());
        assert_eq!(guard_calls.load(Ordering::SeqCst), 0);
        assert!(!result.prediction_counted && !result.net_counted);
    }
}
