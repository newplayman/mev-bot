//! Off-hot-thread canonical log verification for block-final quotes.
use crossbeam_channel::{bounded, Receiver, Sender, TrySendError};
use rh_hotpath::node::{CanonicalHeadProof, CanonicalHeadProofCache};
use rh_replay::block_batch::{
    BlockBatchBuffer, BufferedLog, CanonicalLogsSeal, VerifiedBlockBatch,
};
use rh_replay::rpc::RpcClient;
use rh_replay::types::RawLog;
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::collections::BTreeMap;
use std::sync::atomic::{AtomicBool, AtomicUsize, Ordering};
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

const MAX_PENDING_BLOCKS: usize = 8;
const MAX_LOGS_PER_BLOCK: usize = 100_000;
const MAX_RESPONSE_BYTES: usize = 64 * 1024 * 1024;
const MAX_WS_OBSERVATION_BYTES: usize = 64 * 1024 * 1024;
const MAX_CATCHUP_BLOCKS: u64 = 32;
const MAX_STARTUP_CATCHUP_BLOCKS: u64 = 1024;
const MAX_STARTUP_CATCHUP_TIME: Duration = Duration::from_secs(120);
const MAX_SEALED_HISTORY_BLOCKS: usize = 8;
const MAX_SEALED_HISTORY_LOGS: usize = 800_000;
// Conservative accounted allocation per map entry (identity key + digest + tree/allocator overhead).
const SEALED_LOG_ACCOUNTED_BYTES: usize = 128;
const MAX_SEALED_HISTORY_BYTES: usize = 128 * 1024 * 1024;

pub(crate) struct WorkerConfig {
    pub(crate) addresses: Vec<String>,
    pub(crate) epoch: u64,
    pub(crate) anchor_block: u64,
    pub(crate) expected_anchor_hash: [u8; 32],
    pub(crate) timeout: Duration,
    pub(crate) stop: Arc<AtomicBool>,
    pub(crate) head_proofs: Arc<CanonicalHeadProofCache>,
    pub(crate) enable_request_coalescing: bool,
}

struct FetchBlockContext<'a> {
    block: u64,
    expected_parent: [u8; 32],
    epoch: u64,
    addresses: &'a [String],
    fingerprint: &'a str,
    timeout: Duration,
    total_deadline: Instant,
    head_proof: Option<CanonicalHeadProof>,
    observations: Arc<Mutex<ObservationState>>,
    observation_bytes: Arc<AtomicUsize>,
}

fn validate_catchup_span(next_block: u64, through: u64, startup: bool) -> Result<(), String> {
    let count = through.saturating_sub(next_block).saturating_add(1);
    if startup {
        if count > MAX_STARTUP_CATCHUP_BLOCKS {
            return Err(format!(
                "startup canonical catch-up exceeds {MAX_STARTUP_CATCHUP_BLOCKS} blocks"
            ));
        }
    } else if through.saturating_sub(next_block) >= MAX_CATCHUP_BLOCKS {
        return Err(format!(
            "canonical catch-up gap exceeds {MAX_CATCHUP_BLOCKS} blocks"
        ));
    }
    Ok(())
}

struct SealedBlockHistory {
    hash: [u8; 32],
    logs: BTreeMap<u64, [u8; 32]>,
}

struct ObservationState {
    pending: BTreeMap<(u64, u64), BufferedLog>,
    sealed_through: u64,
    history: BTreeMap<u64, SealedBlockHistory>,
    history_log_count: usize,
    history_bytes: usize,
}

impl ObservationState {
    fn new(anchor_block: u64) -> Self {
        Self {
            pending: BTreeMap::new(),
            sealed_through: anchor_block,
            history: BTreeMap::new(),
            history_log_count: 0,
            history_bytes: 0,
        }
    }

    fn validate_late(
        &self,
        event: &rh_hotpath::event::NodeFullLogEvent,
        hash: [u8; 32],
    ) -> Result<(), &'static str> {
        let Some(block) = self.history.get(&event.block) else {
            // Startup anchor and blocks older than the retained eight-block proof window fail closed.
            return Err("late WS log is outside retained canonical history");
        };
        if block.hash != hash {
            return Err("late WS log blockHash conflicts with sealed canonical header");
        }
        let Some(digest) = block.logs.get(&event.log_index) else {
            return Err("unexpected late WS log absent from sealed canonical block");
        };
        if *digest != ws_log_digest(event, hash) {
            return Err("late WS log payload conflicts with sealed canonical log");
        }
        Ok(())
    }

    fn record_sealed(
        &mut self,
        block: u64,
        hash: [u8; 32],
        logs: &[BufferedLog],
    ) -> Result<(), String> {
        if block != self.sealed_through.saturating_add(1) {
            return Err(format!(
                "sealed history discontinuity: expected {}, got {block}",
                self.sealed_through.saturating_add(1)
            ));
        }
        if logs.len() > MAX_LOGS_PER_BLOCK {
            return Err("sealed block exceeds history log cap".into());
        }
        let mut digests = BTreeMap::new();
        for entry in logs {
            if entry.block_hash != hash || entry.log.block != block || entry.log.removed {
                return Err("sealed history contains inconsistent canonical log".into());
            }
            digests.insert(entry.log.log_index, decoded_log_digest(&entry.log, hash));
        }
        if digests.len() != logs.len() {
            return Err("sealed canonical block contains duplicate log identity".into());
        }
        self.history_log_count = self.history_log_count.saturating_add(digests.len());
        self.history_bytes = self.history_bytes.saturating_add(
            digests
                .len()
                .saturating_mul(SEALED_LOG_ACCOUNTED_BYTES)
                .saturating_add(64),
        );
        self.history.insert(
            block,
            SealedBlockHistory {
                hash,
                logs: digests,
            },
        );
        self.sealed_through = block;
        while self.history.len() > MAX_SEALED_HISTORY_BLOCKS
            || self.history_log_count > MAX_SEALED_HISTORY_LOGS
            || self.history_bytes > MAX_SEALED_HISTORY_BYTES
        {
            let Some(oldest) = self.history.keys().next().copied() else {
                break;
            };
            if let Some(removed) = self.history.remove(&oldest) {
                self.history_log_count = self.history_log_count.saturating_sub(removed.logs.len());
                self.history_bytes = self.history_bytes.saturating_sub(
                    removed
                        .logs
                        .len()
                        .saturating_mul(SEALED_LOG_ACCOUNTED_BYTES)
                        .saturating_add(64),
                );
            }
        }
        Ok(())
    }
}

fn decoded_log_digest(log: &rh_replay::types::DecodedLog, block_hash: [u8; 32]) -> [u8; 32] {
    let mut digest = Sha256::new();
    digest.update(log.block.to_be_bytes());
    digest.update(block_hash);
    digest.update(log.log_index.to_be_bytes());
    digest.update(log.tx_index.to_be_bytes());
    digest.update(log.tx_hash);
    digest.update(log.address);
    digest.update((log.topics.len() as u64).to_be_bytes());
    for topic in log.topics.iter() {
        digest.update(topic);
    }
    digest.update((log.data.len() as u64).to_be_bytes());
    digest.update(&log.data);
    digest.update([u8::from(log.removed)]);
    digest.finalize().into()
}

fn ws_log_digest(event: &rh_hotpath::event::NodeFullLogEvent, block_hash: [u8; 32]) -> [u8; 32] {
    let mut digest = Sha256::new();
    digest.update(event.block.to_be_bytes());
    digest.update(block_hash);
    digest.update(event.log_index.to_be_bytes());
    digest.update(event.tx_index.to_be_bytes());
    digest.update(event.tx_hash);
    digest.update(event.address);
    digest.update((event.topics.len() as u64).to_be_bytes());
    for topic in &event.topics {
        digest.update(topic);
    }
    digest.update((event.data.len() as u64).to_be_bytes());
    digest.update(&event.data);
    digest.update([u8::from(event.removed)]);
    digest.finalize().into()
}

pub struct CanonicalBatchWorker {
    requests: Sender<CanonicalRequest>,
    results: Receiver<Result<CanonicalBatchResult, String>>,
    result_wake: Receiver<()>,
    filter_fingerprint: String,
    observations: Arc<Mutex<ObservationState>>,
    observation_bytes: Arc<AtomicUsize>,
    coalesced_pending: Option<Arc<Mutex<Option<CanonicalRequest>>>>,
}

impl CanonicalBatchWorker {
    pub fn requests_len(&self) -> usize {
        self.requests.len()
    }

    pub fn results_len(&self) -> usize {
        self.results.len()
    }
}

#[derive(Clone, Debug)]
struct CanonicalRequest {
    through: u64,
    trigger_ns: u64,
    trigger_source: String,
    startup_catchup: bool,
}

pub struct CanonicalBatchResult {
    pub verified: VerifiedBlockBatch,
    pub trigger_ns: u64,
    pub trigger_source: String,
    pub fetch_started_ns: u64,
    pub result_ready_ns: u64,
    pub last_ws_recv_ns: Option<u64>,
    pub startup_catchup: bool,
    pub header_proof_source: &'static str,
    pub header_proof_recv_ns: Option<u64>,
    pub before_header_rpc_ns: u64,
    pub get_logs_rpc_ns: u64,
    pub after_header_rpc_ns: u64,
    pub head_proof_wait_ns: u64,
    pub raw_log_count: usize,
    pub response_bytes: usize,
    pub local_filter_ns: u64,
}

#[derive(Clone, Copy, Debug, Default)]
struct CanonicalRpcTimings {
    header_proof_source: &'static str,
    header_proof_recv_ns: Option<u64>,
    before_header_rpc_ns: u64,
    get_logs_rpc_ns: u64,
    after_header_rpc_ns: u64,
    raw_log_count: usize,
    response_bytes: usize,
    local_filter_ns: u64,
}

impl CanonicalBatchWorker {
    pub(crate) fn spawn(mut rpc: Box<dyn RpcClient + Send>, config: WorkerConfig) -> Self {
        let WorkerConfig {
            addresses,
            epoch,
            anchor_block,
            expected_anchor_hash,
            timeout,
            stop,
            head_proofs,
            enable_request_coalescing,
        } = config;
        let coalesced_pending: Option<Arc<Mutex<Option<CanonicalRequest>>>> =
            if enable_request_coalescing {
                Some(Arc::new(Mutex::new(None)))
            } else {
                None
            };
        let thread_coalesced_pending = coalesced_pending.clone();
        let (request_tx, request_rx) = bounded::<CanonicalRequest>(MAX_PENDING_BLOCKS);
        let (result_tx, result_rx) = bounded(MAX_PENDING_BLOCKS);
        let (wake_tx, wake_rx) = bounded::<()>(1);
        let filter = json!({"address": addresses, "topics": [rh_hotpath::event::CORPUS_TOPICS]});
        let filter_fingerprint = hex::encode(Sha256::digest(
            serde_json::to_vec(&filter).unwrap_or_default(),
        ));
        let fingerprint_for_thread = filter_fingerprint.clone();
        let observations = Arc::new(Mutex::new(ObservationState::new(anchor_block)));
        let thread_observations = observations.clone();
        let observation_bytes = Arc::new(AtomicUsize::new(0));
        let thread_observation_bytes = observation_bytes.clone();
        let thread_head_proofs = head_proofs.clone();
        thread::Builder::new()
            .name("canonical-log-seal".into())
            .spawn(move || {
                let mut next_block = anchor_block.saturating_add(1);
                let mut parent_hash =
                    match header(&mut *rpc, anchor_block, Instant::now() + timeout) {
                        Ok((hash, _, _)) if hash == expected_anchor_hash => hash,
                        Ok(_) => {
                            let _ = result_tx
                                .send(Err("startup anchor hash changed after bootstrap".into()));
                            let _ = wake_tx.try_send(());
                            return;
                        }
                        Err(e) => {
                            let _ = result_tx.send(Err(format!("anchor header: {e}")));
                            let _ = wake_tx.try_send(());
                            return;
                        }
                    };
                let mut startup_deadline: Option<Instant> = None;
                while !stop.load(Ordering::Acquire) {
                    let mut request = match request_rx.recv() {
                        Ok(request) => request,
                        Err(_) => return,
                    };
                    if let Some(pending_lock) = &thread_coalesced_pending {
                        while let Ok(queued) = request_rx.try_recv() {
                            if queued.through > request.through {
                                request.through = queued.through;
                                request.trigger_ns = queued.trigger_ns;
                                request.trigger_source = queued.trigger_source;
                            }
                        }
                        if let Ok(mut slot) = pending_lock.lock() {
                            if let Some(pending) = slot.take() {
                                if pending.through > request.through {
                                    request.through = pending.through;
                                    request.trigger_ns = pending.trigger_ns;
                                    request.trigger_source = pending.trigger_source;
                                }
                            }
                        }
                    }
                    if request.through < next_block {
                        continue;
                    }
                    if request.startup_catchup && startup_deadline.is_none() {
                        startup_deadline = Some(Instant::now() + MAX_STARTUP_CATCHUP_TIME);
                    }
                    if let Err(reason) =
                        validate_catchup_span(next_block, request.through, request.startup_catchup)
                    {
                        let _ = result_tx.send(Err(reason));
                        let _ = wake_tx.try_send(());
                        return;
                    }
                    while next_block <= request.through && !stop.load(Ordering::Acquire) {
                        let block_timeout = if request.startup_catchup {
                            let Some(deadline) = startup_deadline else {
                                unreachable!("startup request establishes deadline")
                            };
                            let remaining = deadline.saturating_duration_since(Instant::now());
                            if remaining.is_zero() {
                                let _ = result_tx.send(Err(
                                    "startup canonical catch-up exceeded 120 seconds".into(),
                                ));
                                let _ = wake_tx.try_send(());
                                return;
                            }
                            timeout.min(remaining)
                        } else {
                            timeout
                        };
                        let block_deadline = Instant::now() + block_timeout;
                        let may_wait_for_head = !request.startup_catchup
                            && request.trigger_source == "ws-log"
                            && next_block == request.through;
                        let proof_wait = if may_wait_for_head {
                            Duration::from_millis(1)
                                .min(block_deadline.saturating_duration_since(Instant::now()))
                        } else {
                            Duration::ZERO
                        };
                        let proof_wait_started = Instant::now();
                        let head_proof = if request.startup_catchup {
                            None
                        } else {
                            match thread_head_proofs.get_or_wait(next_block, proof_wait) {
                                Ok(proof) => proof,
                                Err(reason) => {
                                    let _ = result_tx.send(Err(format!(
                                        "newHeads proof cache invalid: {reason}"
                                    )));
                                    let _ = wake_tx.try_send(());
                                    return;
                                }
                            }
                        };
                        let head_proof_wait_ns = proof_wait_started
                            .elapsed()
                            .as_nanos()
                            .min(u64::MAX as u128)
                            as u64;
                        let batch = fetch_block_with_head_proof_until(
                            &mut *rpc,
                            FetchBlockContext {
                                block: next_block,
                                expected_parent: parent_hash,
                                epoch,
                                addresses: &addresses,
                                fingerprint: &fingerprint_for_thread,
                                timeout: block_timeout,
                                total_deadline: block_deadline,
                                head_proof,
                                observations: thread_observations.clone(),
                                observation_bytes: thread_observation_bytes.clone(),
                            },
                            || {},
                        );
                        match batch {
                            Ok((sealed, hash, last_ws_recv_ns, rpc_timings)) => {
                                let fetch_started_ns = sealed.verification_started_ns();
                                parent_hash = hash;
                                next_block = next_block.saturating_add(1);
                                let result = CanonicalBatchResult {
                                    verified: sealed,
                                    trigger_ns: request.trigger_ns,
                                    trigger_source: request.trigger_source.clone(),
                                    fetch_started_ns,
                                    result_ready_ns: rh_hotpath::clock::mono_ns(),
                                    last_ws_recv_ns,
                                    startup_catchup: request.startup_catchup,
                                    header_proof_source: rpc_timings.header_proof_source,
                                    header_proof_recv_ns: rpc_timings.header_proof_recv_ns,
                                    before_header_rpc_ns: rpc_timings.before_header_rpc_ns,
                                    get_logs_rpc_ns: rpc_timings.get_logs_rpc_ns,
                                    after_header_rpc_ns: rpc_timings.after_header_rpc_ns,
                                    head_proof_wait_ns,
                                    raw_log_count: rpc_timings.raw_log_count,
                                    response_bytes: rpc_timings.response_bytes,
                                    local_filter_ns: rpc_timings.local_filter_ns,
                                };
                                if result_tx.send(Ok(result)).is_err() {
                                    return;
                                }
                                let _ = wake_tx.try_send(());
                                if let Some(pending_lock) = &thread_coalesced_pending {
                                    while let Ok(queued) = request_rx.try_recv() {
                                        if queued.through > request.through {
                                            request.through = queued.through;
                                        }
                                    }
                                    if let Ok(mut slot) = pending_lock.lock() {
                                        if let Some(pending) = slot.take() {
                                            if pending.through > request.through {
                                                request.through = pending.through;
                                            }
                                        }
                                    }
                                }
                            }
                            Err(e) => {
                                let _ = result_tx.send(Err(format!("block {next_block}: {e}")));
                                let _ = wake_tx.try_send(());
                                return;
                            }
                        }
                    }
                }
            })
            .expect("canonical batch worker thread");
        Self {
            requests: request_tx,
            results: result_rx,
            filter_fingerprint,
            observations,
            observation_bytes,
            result_wake: wake_rx,
            coalesced_pending,
        }
    }

    pub fn request_through(
        &self,
        block: u64,
        trigger_ns: u64,
        trigger_source: impl Into<String>,
    ) -> Result<(), &'static str> {
        self.request(block, trigger_ns, trigger_source.into(), false)
    }

    pub fn request_startup_catchup_through(
        &self,
        block: u64,
        trigger_ns: u64,
        trigger_source: impl Into<String>,
    ) -> Result<(), &'static str> {
        self.request(block, trigger_ns, trigger_source.into(), true)
    }

    fn request(
        &self,
        block: u64,
        trigger_ns: u64,
        trigger_source: String,
        startup_catchup: bool,
    ) -> Result<(), &'static str> {
        let req = CanonicalRequest {
            through: block,
            trigger_ns,
            trigger_source,
            startup_catchup,
        };
        match self.requests.try_send(req) {
            Ok(()) => Ok(()),
            Err(TrySendError::Full(overflow_req)) => {
                if let Some(pending_lock) = &self.coalesced_pending {
                    let mut slot = pending_lock
                        .lock()
                        .map_err(|_| "canonical verification coalesce lock poisoned")?;
                    if let Some(existing) = slot.as_mut() {
                        if overflow_req.through > existing.through {
                            existing.through = overflow_req.through;
                            existing.trigger_ns = overflow_req.trigger_ns;
                            existing.trigger_source = overflow_req.trigger_source;
                        }
                    } else {
                        *slot = Some(overflow_req);
                    }
                    Ok(())
                } else {
                    Err("canonical verification queue overflow")
                }
            }
            Err(TrySendError::Disconnected(_)) => Err("canonical verification worker disconnected"),
        }
    }

    pub fn try_result(
        &self,
    ) -> Result<Result<CanonicalBatchResult, String>, crossbeam_channel::TryRecvError> {
        self.results.try_recv()
    }

    pub fn wake_receiver(&self) -> Receiver<()> {
        self.result_wake.clone()
    }

    pub fn filter_fingerprint(&self) -> &str {
        &self.filter_fingerprint
    }

    pub fn observe_ws_log(
        &self,
        event: &rh_hotpath::event::NodeFullLogEvent,
        epoch: u64,
    ) -> Result<(), &'static str> {
        let hash = event.block_hash.ok_or("WS log missing blockHash")?;
        if event.removed {
            return Err("WS log marked removed");
        }
        let wall = event
            .recv_wall_bits
            .map(f64::from_bits)
            .ok_or("WS log missing receive wall timestamp")?;
        let mut observations = self
            .observations
            .lock()
            .map_err(|_| "WS observation lock poisoned")?;
        if event.block <= observations.sealed_through {
            return observations.validate_late(event, hash);
        }
        if observations.pending.len() >= MAX_LOGS_PER_BLOCK.saturating_mul(2) {
            return Err("WS observation buffer capacity exceeded");
        }
        let key = (event.block, event.log_index);
        if let Some(old) = observations.pending.get(&key) {
            let a = &old.log;
            if old.block_hash == hash
                && a.tx_hash == event.tx_hash
                && a.tx_index == event.tx_index
                && a.address == event.address
                && a.topics.as_slice() == event.topics.as_slice()
                && a.data == event.data
            {
                return Ok(());
            }
            return Err("conflicting duplicate WS log observation");
        }
        let bytes = observation_size(event.data.len(), event.topics.len());
        let current = self.observation_bytes.load(Ordering::Relaxed);
        if bytes > MAX_WS_OBSERVATION_BYTES.saturating_sub(current) {
            return Err("WS observation byte capacity exceeded");
        }
        self.observation_bytes.fetch_add(bytes, Ordering::AcqRel);
        let log = rh_replay::types::DecodedLog {
            address: event.address,
            topics: event.topics.clone().into(),
            data: event.data.clone(),
            block: event.block,
            log_index: event.log_index,
            tx_index: event.tx_index,
            removed: false,
            tx_hash: event.tx_hash,
            recv_ns: Some(event.recv_ns),
            recv_wall: Some(wall),
        };
        let entry = BufferedLog {
            log,
            block_hash: hash,
            epoch,
            applied_jobs: Vec::new(),
        };
        observations.pending.insert(key, entry);
        Ok(())
    }
}

fn observation_size(data_bytes: usize, topic_count: usize) -> usize {
    data_bytes
        .saturating_add(topic_count.saturating_mul(32))
        .saturating_add(256)
}

fn rpc_value(
    rpc: &mut dyn RpcClient,
    method: &str,
    params: &[Value],
    deadline: Instant,
) -> Result<Value, String> {
    rpc.set_call_deadline(Some(deadline));
    let (result, error) = rpc.call_raw(method, params).map_err(|e| e.to_string())?;
    let raw =
        result.ok_or_else(|| error.unwrap_or_else(|| format!("{method} returned no result")))?;
    serde_json::from_str(&raw).map_err(|e| format!("{method} JSON parse: {e}"))
}

fn rpc_hex_u64(value: Option<&Value>, name: &str) -> Result<u64, String> {
    let text = value
        .and_then(Value::as_str)
        .ok_or_else(|| format!("{name} missing or not hex string"))?;
    let clean = text
        .strip_prefix("0x")
        .ok_or_else(|| format!("{name} missing 0x prefix"))?;
    u64::from_str_radix(clean, 16).map_err(|e| format!("{name} invalid: {e}"))
}

fn validate_response_limits(
    response_bytes: usize,
    raw_log_count: usize,
) -> Result<(), &'static str> {
    if response_bytes > MAX_RESPONSE_BYTES {
        return Err("canonical log response exceeds fixed max bytes");
    }
    if raw_log_count > MAX_LOGS_PER_BLOCK {
        return Err("canonical log response exceeds fixed max logs");
    }
    Ok(())
}

fn header(
    rpc: &mut dyn RpcClient,
    block: u64,
    deadline: Instant,
) -> Result<([u8; 32], [u8; 32], u64), String> {
    let value = rpc_value(
        rpc,
        "eth_getBlockByNumber",
        &[json!(format!("0x{block:x}")), json!(false)],
        deadline,
    )?;
    if value.is_null() {
        return Err("canonical header missing".into());
    }
    let hash = value
        .get("hash")
        .and_then(Value::as_str)
        .ok_or("header hash missing")?;
    let parent = value
        .get("parentHash")
        .and_then(Value::as_str)
        .ok_or("header parentHash missing")?;
    let number = rpc_hex_u64(value.get("number"), "header number")?;
    if number != block {
        return Err(format!(
            "header number mismatch: requested {block}, received {number}"
        ));
    }
    Ok((
        rh_replay::types::parse_b256(hash).map_err(|e| e.to_string())?,
        rh_replay::types::parse_b256(parent).map_err(|e| e.to_string())?,
        number,
    ))
}

#[cfg(test)]
fn fetch_block(
    rpc: &mut dyn RpcClient,
    context: FetchBlockContext<'_>,
) -> Result<(VerifiedBlockBatch, [u8; 32]), String> {
    fetch_block_with_timing(rpc, context).map(|(batch, hash, _, _)| (batch, hash))
}

#[cfg(test)]
fn fetch_block_with_timing(
    rpc: &mut dyn RpcClient,
    context: FetchBlockContext<'_>,
) -> Result<
    (
        VerifiedBlockBatch,
        [u8; 32],
        Option<u64>,
        CanonicalRpcTimings,
    ),
    String,
> {
    fetch_block_with_head_proof_until(rpc, context, || {})
}

#[cfg(test)]
fn fetch_block_with_after_rpc_hook<F: FnOnce()>(
    rpc: &mut dyn RpcClient,
    context: FetchBlockContext<'_>,
    after_rpc_before_merge: F,
) -> Result<(VerifiedBlockBatch, [u8; 32]), String> {
    fetch_block_with_after_rpc_hook_timed(rpc, context, after_rpc_before_merge)
        .map(|(batch, hash, _)| (batch, hash))
}

#[cfg(test)]
fn fetch_block_with_after_rpc_hook_timed<F: FnOnce()>(
    rpc: &mut dyn RpcClient,
    context: FetchBlockContext<'_>,
    after_rpc_before_merge: F,
) -> Result<(VerifiedBlockBatch, [u8; 32], Option<u64>), String> {
    fetch_block_with_head_proof_until(rpc, context, after_rpc_before_merge)
        .map(|(batch, hash, last_ws_recv_ns, _)| (batch, hash, last_ws_recv_ns))
}

fn fetch_block_with_head_proof_until<F: FnOnce()>(
    rpc: &mut dyn RpcClient,
    context: FetchBlockContext<'_>,
    after_rpc_before_merge: F,
) -> Result<
    (
        VerifiedBlockBatch,
        [u8; 32],
        Option<u64>,
        CanonicalRpcTimings,
    ),
    String,
> {
    let FetchBlockContext {
        block,
        expected_parent,
        epoch,
        addresses,
        fingerprint,
        timeout,
        total_deadline,
        head_proof,
        observations,
        observation_bytes,
    } = context;
    let began = rh_hotpath::clock::mono_ns().max(1);
    let (before, parent, header_proof_source, header_proof_recv_ns, before_header_rpc_ns) =
        if let Some(proof) = head_proof {
            if proof.number != block {
                return Err("newHeads proof height mismatch".into());
            }
            (
                proof.hash,
                proof.parent_hash,
                "newheads",
                Some(proof.recv_ns),
                0,
            )
        } else {
            let rpc_started = Instant::now();
            let (hash, parent, number) = header(rpc, block, total_deadline)?;
            if number != block {
                return Err("canonical before-header height mismatch".into());
            }
            (
                hash,
                parent,
                "rpc",
                None,
                rpc_started.elapsed().as_nanos().min(u64::MAX as u128) as u64,
            )
        };
    if parent != expected_parent {
        return Err("parent hash discontinuity".into());
    }
    let mut filter = json!({"blockHash": rh_replay::types::format_b256(&before),
        "topics": [rh_hotpath::event::CORPUS_TOPICS]});
    let get_logs_started = Instant::now();
    let logs_value = rpc_value(rpc, "eth_getLogs", &[filter.take()], total_deadline)?;
    let get_logs_rpc_ns = get_logs_started.elapsed().as_nanos().min(u64::MAX as u128) as u64;
    let response_bytes = serde_json::to_vec(&logs_value)
        .map_err(|e| e.to_string())?
        .len();
    let logs = logs_value
        .as_array()
        .ok_or("eth_getLogs response is not an array")?;
    validate_response_limits(response_bytes, logs.len()).map_err(str::to_owned)?;
    let raw_log_count = logs.len();
    let local_filter_started = Instant::now();
    let address_set: std::collections::HashSet<[u8; 20]> = addresses
        .iter()
        .map(|address| {
            rh_replay::types::parse_address(address)
                .map_err(|e| format!("invalid configured filter address: {e}"))
        })
        .collect::<Result<_, _>>()?;
    let mut seen_log_indices = std::collections::HashSet::with_capacity(logs.len());
    let mut seen_identities = std::collections::HashSet::with_capacity(logs.len());
    let allowed_topics: std::collections::HashSet<[u8; 32]> = rh_hotpath::event::CORPUS_TOPICS
        .iter()
        .map(|topic| rh_replay::types::parse_b256(topic).expect("static corpus topic is valid"))
        .collect();
    let stamp_ns = rh_hotpath::clock::mono_ns().max(began + 1);
    let stamp_wall = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map_err(|e| e.to_string())?
        .as_secs_f64();
    let mut response = Vec::with_capacity(logs.len());
    for value in logs {
        let tx_hash = rh_replay::types::parse_b256(
            value
                .get("transactionHash")
                .and_then(Value::as_str)
                .ok_or("log transactionHash missing")?,
        )
        .map_err(|e| format!("invalid log transactionHash: {e}"))?;
        let tx_index = rpc_hex_u64(value.get("transactionIndex"), "log transactionIndex")?;
        let log_index = rpc_hex_u64(value.get("logIndex"), "log logIndex")?;
        if rpc_hex_u64(value.get("blockNumber"), "log blockNumber")? != block {
            return Err("log blockNumber mismatch".into());
        }
        let hash_text = value
            .get("blockHash")
            .and_then(Value::as_str)
            .ok_or("log blockHash missing")?;
        let log_hash = rh_replay::types::parse_b256(hash_text).map_err(|e| e.to_string())?;
        if log_hash != before {
            return Err("log blockHash differs from queried header".into());
        }
        if value.get("removed") != Some(&Value::Bool(false)) {
            return Err("RPC log removed missing or not false".into());
        }
        let address_text = value
            .get("address")
            .and_then(Value::as_str)
            .ok_or("log address missing")?;
        let address = rh_replay::types::parse_address(address_text)
            .map_err(|e| format!("invalid log address: {e}"))?;
        let topics = value
            .get("topics")
            .and_then(Value::as_array)
            .ok_or("log topics missing or not array")?;
        if topics.is_empty() {
            return Err("log topics empty".into());
        }
        let mut parsed_topics = Vec::with_capacity(topics.len());
        for topic in topics {
            let text = topic.as_str().ok_or("log topic is not a string")?;
            parsed_topics.push(
                rh_replay::types::parse_b256(text)
                    .map_err(|e| format!("invalid log topic: {e}"))?,
            );
        }
        if !allowed_topics.contains(&parsed_topics[0]) {
            return Err("log topic0 outside exact 9-topic domain".into());
        }
        let data_text = value
            .get("data")
            .and_then(Value::as_str)
            .ok_or("log data missing or not hex string")?;
        let data_hex = data_text
            .strip_prefix("0x")
            .ok_or("log data missing 0x prefix")?;
        if data_hex.len() % 2 != 0 {
            return Err("log data has odd hex width".into());
        }
        hex::decode(data_hex).map_err(|e| format!("invalid log data hex: {e}"))?;
        let identity = (log_hash, tx_hash, log_index);
        if !seen_identities.insert(identity) {
            return Err("duplicate raw log identity".into());
        }
        if !seen_log_indices.insert(log_index) {
            return Err("duplicate raw block-global logIndex".into());
        }
        if !address_set.contains(&address) {
            continue;
        }
        let raw: RawLog =
            serde_json::from_value(value.clone()).map_err(|e| format!("malformed RPC log: {e}"))?;
        let mut log = raw.decode().map_err(|e| format!("RPC log decode: {e}"))?;
        if log.block != block
            || log.removed
            || log.tx_hash != tx_hash
            || log.tx_index != tx_index
            || log.log_index != log_index
        {
            return Err("RPC log decoded identity mismatch or removed=true".into());
        }
        log.recv_ns = Some(stamp_ns);
        log.recv_wall = Some(stamp_wall);
        response.push(BufferedLog {
            log,
            block_hash: before,
            epoch,
            applied_jobs: Vec::new(),
        });
    }
    let local_filter_ns = local_filter_started
        .elapsed()
        .as_nanos()
        .min(u64::MAX as u128) as u64;
    response.sort_by_key(|entry| (entry.log.tx_index, entry.log.log_index));
    let after_header_started = Instant::now();
    let (after, after_parent, after_number) = header(rpc, block, total_deadline)?;
    let after_header_rpc_ns = after_header_started
        .elapsed()
        .as_nanos()
        .min(u64::MAX as u128) as u64;
    if after_number != block || after != before || after_parent != parent {
        return Err("canonical hash changed during getLogs".into());
    }
    // The absolute RPC deadline covers all three proof calls. Batch completion time is sampled
    // later, after WS observations are merged, so a normal late WS recv timestamp is not future.
    if Instant::now() >= total_deadline {
        return Err("canonical verification timeout".into());
    }
    // Test seam for a WS notification arriving after the RPC proof has completed but before
    // the canonical result is merged. Production supplies a no-op; completion is sampled later.
    after_rpc_before_merge();
    let merge_deadline_ns = began.saturating_add(timeout.as_nanos().min(u64::MAX as u128) as u64);
    let mut buffer = BlockBatchBuffer::new(
        block,
        before,
        epoch,
        fingerprint.to_owned(),
        MAX_LOGS_PER_BLOCK,
        merge_deadline_ns,
    );
    // Serialize the final merge and history publication with WS observation. Any notification
    // racing after this seal will see the newly-published digest record and be checked as late.
    let mut state = observations
        .lock()
        .map_err(|_| "WS observation lock poisoned")?;
    if block != state.sealed_through.saturating_add(1) {
        return Err(format!(
            "sealed history discontinuity: expected {}, got {block}",
            state.sealed_through.saturating_add(1)
        ));
    }
    let keys: Vec<_> = state
        .pending
        .range((block, 0)..=(block, u64::MAX))
        .map(|(k, _)| *k)
        .collect();
    let observed: Vec<_> = keys
        .into_iter()
        .filter_map(|k| state.pending.remove(&k))
        .collect();
    let drained_bytes: usize = observed
        .iter()
        .map(|e| observation_size(e.log.data.len(), e.log.topics.len()))
        .sum();
    observation_bytes.fetch_sub(drained_bytes, Ordering::AcqRel);
    let last_ws_recv_ns = observed.iter().filter_map(|entry| entry.log.recv_ns).max();
    let mut max_recv_ns =
        buffer_max_recv_ns(&response).max(header_proof_recv_ns.unwrap_or_default());
    for entry in observed {
        max_recv_ns = max_recv_ns.max(entry.log.recv_ns.unwrap_or_default());
        buffer
            .push(entry)
            .map_err(|e| format!("WS observation rejected: {e:?}"))?;
    }
    // Only real WS observations enter the observer buffer. The authoritative RPC response
    // is validated by seal_canonical; treating it as observed would fabricate WS provenance.
    let finished_ns = rh_hotpath::clock::mono_ns();
    if Instant::now() >= total_deadline
        || finished_ns.saturating_sub(began) >= timeout.as_nanos().min(u64::MAX as u128) as u64
    {
        return Err("canonical verification timeout including observation merge".into());
    }
    if finished_ns <= max_recv_ns {
        return Err("canonical completion precedes merged WS receive timestamp".into());
    }
    let completed_wall = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map_err(|e| e.to_string())?
        .as_secs_f64();
    let seal = CanonicalLogsSeal {
        epoch,
        block,
        canonical_hash_before: before,
        canonical_hash_after: after,
        filter_fingerprint: fingerprint.to_owned(),
        response_complete: true,
        started_ns: began,
        completed_ns: finished_ns,
        completed_wall,
    };
    let batch = buffer
        .seal_canonical(seal, response)
        .map_err(|e| format!("canonical seal rejected: {e:?}"))?;
    state.record_sealed(block, before, batch.logs())?;
    if Instant::now() >= total_deadline
        || rh_hotpath::clock::mono_ns().saturating_sub(began)
            >= timeout.as_nanos().min(u64::MAX as u128) as u64
    {
        return Err("canonical verification timeout while recording sealed history".into());
    }
    Ok((
        batch,
        before,
        last_ws_recv_ns,
        CanonicalRpcTimings {
            header_proof_source,
            header_proof_recv_ns,
            before_header_rpc_ns,
            get_logs_rpc_ns,
            after_header_rpc_ns,
            raw_log_count,
            response_bytes,
            local_filter_ns,
        },
    ))
}

fn buffer_max_recv_ns(logs: &[BufferedLog]) -> u64 {
    logs.iter()
        .filter_map(|entry| entry.log.recv_ns)
        .max()
        .unwrap_or(0)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::collections::VecDeque;
    use std::sync::atomic::AtomicU64;

    #[test]
    fn startup_catchup_is_bounded_separately_from_normal_gap_policy() {
        assert!(validate_catchup_span(100, 1123, true).is_ok()); // exactly 1024 blocks
        assert!(validate_catchup_span(100, 1124, true)
            .unwrap_err()
            .contains("1024"));
        assert!(validate_catchup_span(100, 131, false).is_ok()); // normal cap: 32 blocks
        assert!(validate_catchup_span(100, 132, false)
            .unwrap_err()
            .contains("32"));
    }

    #[test]
    fn broad_response_caps_keep_existing_full_raw_limits() {
        assert!(validate_response_limits(MAX_RESPONSE_BYTES, MAX_LOGS_PER_BLOCK).is_ok());
        assert_eq!(
            validate_response_limits(MAX_RESPONSE_BYTES + 1, 0),
            Err("canonical log response exceeds fixed max bytes")
        );
        assert_eq!(
            validate_response_limits(0, MAX_LOGS_PER_BLOCK + 1),
            Err("canonical log response exceeds fixed max logs")
        );
    }
    struct MockRpc {
        replies: VecDeque<String>,
        methods: Vec<String>,
        params: Vec<Vec<Value>>,
        deadlines: Vec<Option<Instant>>,
    }
    impl RpcClient for MockRpc {
        fn call_raw(
            &mut self,
            method: &str,
            params: &[Value],
        ) -> Result<(Option<String>, Option<String>), rh_replay::rpc::RpcError> {
            self.methods.push(method.to_owned());
            self.params.push(params.to_vec());
            self.replies
                .pop_front()
                .map(|r| (Some(r), None))
                .ok_or_else(|| rh_replay::rpc::RpcError::RpcFailed("unexpected mock call".into()))
        }
        fn set_call_deadline(&mut self, deadline: Option<Instant>) {
            self.deadlines.push(deadline);
        }
    }
    fn hdr(block: u64, hash: u8, parent: u8) -> String {
        json!({"hash":rh_replay::types::format_b256(&[hash;32]),"parentHash":rh_replay::types::format_b256(&[parent;32]),"number":format!("0x{block:x}")}).to_string()
    }
    fn mock(replies: Vec<String>) -> MockRpc {
        MockRpc {
            replies: replies.into(),
            methods: Vec::new(),
            params: Vec::new(),
            deadlines: Vec::new(),
        }
    }
    fn no_obs() -> Arc<Mutex<ObservationState>> {
        Arc::new(Mutex::new(ObservationState::new(9)))
    }
    fn no_count() -> Arc<AtomicUsize> {
        Arc::new(AtomicUsize::new(0))
    }
    fn fetch_context<'a>(
        block: u64,
        expected_parent: [u8; 32],
        epoch: u64,
        addresses: &'a [String],
        timeout: Duration,
        observations: Arc<Mutex<ObservationState>>,
        observation_bytes: Arc<AtomicUsize>,
    ) -> FetchBlockContext<'a> {
        FetchBlockContext {
            block,
            expected_parent,
            epoch,
            addresses,
            fingerprint: "fp",
            timeout,
            total_deadline: Instant::now() + timeout,
            head_proof: None,
            observations,
            observation_bytes,
        }
    }
    fn aa_addresses() -> Vec<String> {
        vec![format!("0x{}", hex::encode([0xaa; 20]))]
    }

    fn rpc_log(block: u64, hash: u8, index: u64, data: &[u8]) -> Value {
        json!({"address":format!("0x{}",hex::encode([0xaa;20])),"topics":[rh_hotpath::event::CORPUS_TOPICS[0]],
            "data":format!("0x{}",hex::encode(data)),"blockNumber":format!("0x{block:x}"),
            "blockHash":rh_replay::types::format_b256(&[hash;32]),"transactionHash":rh_replay::types::format_b256(&[8;32]),
            "transactionIndex":"0x0","logIndex":format!("0x{index:x}"),"removed":false})
    }

    fn ws_event(
        block: u64,
        hash: [u8; 32],
        index: u64,
        data: Vec<u8>,
    ) -> rh_hotpath::event::NodeFullLogEvent {
        rh_hotpath::event::NodeFullLogEvent {
            recv_ns: rh_hotpath::clock::mono_ns(),
            recv_wall_bits: Some(
                SystemTime::now()
                    .duration_since(UNIX_EPOCH)
                    .unwrap()
                    .as_secs_f64()
                    .to_bits(),
            ),
            parsed_ns: rh_hotpath::clock::mono_ns(),
            block,
            tx_hash: [8; 32],
            tx_index: 0,
            log_index: index,
            address: [0xaa; 20],
            topic0: rh_replay::types::parse_b256(rh_hotpath::event::CORPUS_TOPICS[0]).unwrap(),
            removed: false,
            data_len: data.len(),
            topics: vec![
                rh_replay::types::parse_b256(rh_hotpath::event::CORPUS_TOPICS[0]).unwrap(),
            ],
            data,
            block_hash: Some(hash),
        }
    }

    #[test]
    fn canonical_rpc_only_log_retains_acquisition_clock_without_ws_provenance() {
        let log = rpc_log(10, 12, 1, &[1, 2]);
        let mut rpc = mock(vec![
            hdr(10, 12, 9),
            json!([log]).to_string(),
            hdr(10, 12, 9),
        ]);
        let (batch, _) = fetch_block(
            &mut rpc,
            fetch_context(
                10,
                [9; 32],
                1,
                &aa_addresses(),
                Duration::from_secs(2),
                no_obs(),
                no_count(),
            ),
        )
        .unwrap();
        assert_eq!(batch.logs().len(), 1);
        assert!(
            batch.logs()[0].log.recv_ns.is_some(),
            "RPC acquisition clock remains available"
        );
        assert_eq!(
            batch.first_observed_ns(),
            None,
            "RPC data is not a WS observation"
        );
        assert_eq!(batch.first_observed_wall(), None);
    }

    #[test]
    fn canonical_mock_full_empty_response_seals_after_hash_recheck() {
        let mut rpc = mock(vec![hdr(10, 12, 9), "[]".into(), hdr(10, 12, 9)]);
        let (batch, hash) = fetch_block(
            &mut rpc,
            fetch_context(
                10,
                [9; 32],
                1,
                &["0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa".into()],
                Duration::from_secs(2),
                no_obs(),
                no_count(),
            ),
        )
        .unwrap();
        assert_eq!(hash, [12; 32]);
        assert!(batch.logs().is_empty());
        assert_eq!(rpc.deadlines.len(), 3);
        assert!(
            rpc.deadlines.iter().all(|d| *d == rpc.deadlines[0]),
            "all three proof RPC calls share one absolute deadline"
        );
        assert_eq!(
            rpc.methods,
            [
                "eth_getBlockByNumber",
                "eth_getLogs",
                "eth_getBlockByNumber"
            ]
        );
    }

    #[test]
    fn broad_topic_query_validates_raw_then_projects_exact_address_set() {
        let watched = rpc_log(10, 12, 1, &[1, 2]);
        let mut unrelated = rpc_log(10, 12, 0, &[0xde, 0xad]);
        unrelated["address"] = json!(format!("0x{}", hex::encode([0xbb; 20])));
        let mut rpc = mock(vec![
            hdr(10, 12, 9),
            json!([unrelated, watched]).to_string(),
            hdr(10, 12, 9),
        ]);
        let (batch, _, _, timing) = fetch_block_with_timing(
            &mut rpc,
            fetch_context(
                10,
                [9; 32],
                1,
                &aa_addresses(),
                Duration::from_secs(2),
                no_obs(),
                no_count(),
            ),
        )
        .unwrap();
        assert_eq!(batch.logs().len(), 1);
        assert_eq!(batch.logs()[0].log.log_index, 1);
        assert_eq!(timing.raw_log_count, 2);
        assert!(timing.response_bytes > 0);
        assert!(timing.local_filter_ns > 0);
        let filter = &rpc.params[1][0];
        assert!(
            filter.get("address").is_none(),
            "broad query must omit address filter"
        );
        assert_eq!(
            filter["blockHash"],
            rh_replay::types::format_b256(&[12; 32])
        );
        assert_eq!(filter["topics"], json!([rh_hotpath::event::CORPUS_TOPICS]));
    }

    #[test]
    fn broad_filter_keeps_all_v4_manager_logs_regardless_of_topic1_watchlist() {
        let manager = rh_replay::types::format_address(&rh_replay::replay::V4_POOL_MANAGER_ADDRESS);
        let mut v4 = rpc_log(10, 12, 1, &[0x99]);
        v4["address"] = json!(manager.clone());
        v4["topics"] = json!([
            rh_hotpath::event::CORPUS_TOPICS[4],
            rh_replay::types::format_b256(&[0xfe; 32])
        ]);
        let mut rpc = mock(vec![
            hdr(10, 12, 9),
            json!([v4]).to_string(),
            hdr(10, 12, 9),
        ]);
        let (batch, _, _, timing) = fetch_block_with_timing(
            &mut rpc,
            fetch_context(
                10,
                [9; 32],
                1,
                &[manager],
                Duration::from_secs(2),
                no_obs(),
                no_count(),
            ),
        )
        .unwrap();
        assert_eq!(batch.logs().len(), 1, "manager event with an unrelated topic1 remains in the legacy address-filter projection");
        assert_eq!(timing.raw_log_count, 1);
    }

    #[test]
    fn broad_raw_validation_rejects_bad_unrelated_logs_before_projection() {
        let mut wrong_hash = rpc_log(10, 13, 0, &[1]);
        wrong_hash["address"] = json!(format!("0x{}", hex::encode([0xbb; 20])));
        let mut removed = rpc_log(10, 12, 0, &[1]);
        removed["address"] = json!(format!("0x{}", hex::encode([0xbb; 20])));
        removed["removed"] = json!(true);
        let mut malformed_hex = rpc_log(10, 12, 0, &[1]);
        malformed_hex["address"] = json!(format!("0x{}", hex::encode([0xbb; 20])));
        malformed_hex["data"] = json!("0xgg");
        let mut bad_topic = rpc_log(10, 12, 0, &[1]);
        bad_topic["address"] = json!(format!("0x{}", hex::encode([0xbb; 20])));
        bad_topic["topics"] = json!([rh_replay::types::format_b256(&[0x55; 32])]);
        let mut bad_topic_width = rpc_log(10, 12, 0, &[1]);
        bad_topic_width["address"] = json!(format!("0x{}", hex::encode([0xbb; 20])));
        bad_topic_width["topics"] = json!(["0x1234"]);
        let mut bad_tx_hash = rpc_log(10, 12, 0, &[1]);
        bad_tx_hash["address"] = json!(format!("0x{}", hex::encode([0xbb; 20])));
        bad_tx_hash["transactionHash"] = json!("0x12");
        let mut duplicate_other = rpc_log(10, 12, 0, &[2]);
        duplicate_other["address"] = json!(format!("0x{}", hex::encode([0xbb; 20])));
        duplicate_other["transactionHash"] = json!(rh_replay::types::format_b256(&[0x33; 32]));
        let cases = [
            (vec![wrong_hash], "blockHash differs"),
            (vec![removed], "removed missing or not false"),
            (vec![malformed_hex], "invalid log data hex"),
            (vec![bad_topic], "topic0 outside"),
            (vec![bad_topic_width], "invalid log topic"),
            (vec![bad_tx_hash], "invalid log transactionHash"),
            (
                vec![duplicate_other, rpc_log(10, 12, 0, &[1])],
                "duplicate raw block-global logIndex",
            ),
        ];
        for (logs, expected) in cases {
            let mut rpc = mock(vec![hdr(10, 12, 9), json!(logs).to_string()]);
            let error = match fetch_block(
                &mut rpc,
                fetch_context(
                    10,
                    [9; 32],
                    1,
                    &aa_addresses(),
                    Duration::from_secs(2),
                    no_obs(),
                    no_count(),
                ),
            ) {
                Err(error) => error,
                Ok(_) => panic!("invalid broad response was accepted"),
            };
            assert!(error.contains(expected), "expected {expected}, got {error}");
        }
    }

    #[test]
    fn complete_newheads_proof_removes_only_before_header_rpc() {
        let proof = CanonicalHeadProof {
            number: 10,
            hash: [12; 32],
            parent_hash: [9; 32],
            recv_ns: 1234,
        };
        let mut rpc = mock(vec!["[]".into(), hdr(10, 12, 9)]);
        let (batch, hash, last_ws, timing) = fetch_block_with_head_proof_until(
            &mut rpc,
            FetchBlockContext {
                block: 10,
                expected_parent: [9; 32],
                epoch: 1,
                addresses: &[],
                fingerprint: "fp",
                timeout: Duration::from_secs(2),
                total_deadline: Instant::now() + Duration::from_secs(2),
                head_proof: Some(proof),
                observations: no_obs(),
                observation_bytes: no_count(),
            },
            || {},
        )
        .unwrap();
        assert!(batch.logs().is_empty());
        assert_eq!(hash, [12; 32]);
        assert_eq!(last_ws, None);
        assert_eq!(rpc.methods, ["eth_getLogs", "eth_getBlockByNumber"]);
        assert_eq!(
            rpc.params[0][0]["blockHash"],
            rh_replay::types::format_b256(&[12; 32])
        );
        assert_eq!(timing.header_proof_source, "newheads");
        assert_eq!(timing.header_proof_recv_ns, Some(1234));
        assert_eq!(timing.before_header_rpc_ns, 0);
        assert!(timing.after_header_rpc_ns > 0);
    }

    #[test]
    fn newheads_proof_requires_exact_height_parent_and_after_header_identity() {
        let proof = CanonicalHeadProof {
            number: 11,
            hash: [12; 32],
            parent_hash: [9; 32],
            recv_ns: 1234,
        };
        let mut wrong_height = mock(Vec::new());
        let err = fetch_block_with_head_proof_until(
            &mut wrong_height,
            FetchBlockContext {
                block: 10,
                expected_parent: [9; 32],
                epoch: 1,
                addresses: &[],
                fingerprint: "fp",
                timeout: Duration::from_secs(2),
                total_deadline: Instant::now() + Duration::from_secs(1),
                head_proof: Some(proof.clone()),
                observations: no_obs(),
                observation_bytes: no_count(),
            },
            || {},
        )
        .err()
        .unwrap();
        assert!(err.contains("height mismatch"));
        assert!(wrong_height.methods.is_empty());

        let wrong_parent = CanonicalHeadProof {
            parent_hash: [8; 32],
            ..proof.clone()
        };
        let mut parent = mock(Vec::new());
        assert!(fetch_block_with_head_proof_until(
            &mut parent,
            FetchBlockContext {
                block: 11,
                expected_parent: [9; 32],
                epoch: 1,
                addresses: &[],
                fingerprint: "fp",
                timeout: Duration::from_secs(2),
                total_deadline: Instant::now() + Duration::from_secs(1),
                head_proof: Some(wrong_parent),
                observations: no_obs(),
                observation_bytes: no_count()
            },
            || {},
        )
        .err()
        .unwrap()
        .contains("parent hash discontinuity"));
        assert!(parent.methods.is_empty());

        for changed in [hdr(11, 13, 9), hdr(11, 12, 8)] {
            let mut after = mock(vec!["[]".into(), changed]);
            assert!(fetch_block_with_head_proof_until(
                &mut after,
                FetchBlockContext {
                    block: 11,
                    expected_parent: [9; 32],
                    epoch: 1,
                    addresses: &[],
                    fingerprint: "fp",
                    timeout: Duration::from_secs(1),
                    total_deadline: Instant::now() + Duration::from_secs(1),
                    head_proof: Some(proof.clone()),
                    observations: no_obs(),
                    observation_bytes: no_count()
                },
                || {},
            )
            .err()
            .unwrap()
            .contains("canonical hash changed"));
            assert_eq!(after.methods, ["eth_getLogs", "eth_getBlockByNumber"]);
        }
    }

    #[test]
    fn canonical_worker_result_carries_trigger_and_wakes_runner_on_completion() {
        let rpc = mock(vec![
            hdr(9, 9, 8),
            hdr(10, 12, 9),
            "[]".into(),
            hdr(10, 12, 9),
        ]);
        let stop = Arc::new(AtomicBool::new(false));
        let worker = CanonicalBatchWorker::spawn(
            Box::new(rpc),
            WorkerConfig {
                addresses: Vec::new(),
                epoch: 1,
                anchor_block: 9,
                expected_anchor_hash: [9; 32],
                timeout: Duration::from_secs(2),
                stop,
                head_proofs: Arc::new(CanonicalHeadProofCache::default()),
                enable_request_coalescing: false,
            },
        );
        let trigger_ns = rh_hotpath::clock::mono_ns();
        worker.request_through(10, trigger_ns, "newheads").unwrap();
        worker
            .wake_receiver()
            .recv_timeout(Duration::from_secs(1))
            .expect("canonical completion must wake the runner");
        let result = worker.try_result().unwrap().unwrap();
        assert_eq!(result.verified.block(), 10);
        assert_eq!(result.trigger_ns, trigger_ns);
        assert_eq!(result.trigger_source, "newheads");
        assert!(result.fetch_started_ns >= trigger_ns);
        assert!(result.result_ready_ns >= result.fetch_started_ns);
        assert_eq!(result.last_ws_recv_ns, None);
        assert_eq!(result.header_proof_source, "rpc");
    }

    #[test]
    fn canonical_worker_uses_cached_proof_only_for_its_exact_height() {
        let rpc = mock(vec![hdr(9, 9, 8), "[]".into(), hdr(10, 12, 9)]);
        let stop = Arc::new(AtomicBool::new(false));
        let proofs = Arc::new(CanonicalHeadProofCache::default());
        proofs
            .insert(CanonicalHeadProof {
                number: 10,
                hash: [12; 32],
                parent_hash: [9; 32],
                recv_ns: 99,
            })
            .unwrap();
        let worker = CanonicalBatchWorker::spawn(
            Box::new(rpc),
            WorkerConfig {
                addresses: Vec::new(),
                epoch: 1,
                anchor_block: 9,
                expected_anchor_hash: [9; 32],
                timeout: Duration::from_secs(2),
                stop,
                head_proofs: proofs,
                enable_request_coalescing: false,
            },
        );
        worker
            .request_through(10, rh_hotpath::clock::mono_ns(), "newheads")
            .unwrap();
        worker
            .wake_receiver()
            .recv_timeout(Duration::from_secs(1))
            .unwrap();
        let result = worker.try_result().unwrap().unwrap();
        assert_eq!(result.header_proof_source, "newheads");
        assert_eq!(result.header_proof_recv_ns, Some(99));
    }

    #[test]
    fn startup_catchup_ignores_cached_live_heads_and_uses_full_rpc_proof() {
        let rpc = mock(vec![
            hdr(9, 9, 8),
            hdr(10, 12, 9),
            "[]".into(),
            hdr(10, 12, 9),
        ]);
        let stop = Arc::new(AtomicBool::new(false));
        let proofs = Arc::new(CanonicalHeadProofCache::default());
        proofs
            .insert(CanonicalHeadProof {
                number: 10,
                hash: [12; 32],
                parent_hash: [9; 32],
                recv_ns: 99,
            })
            .unwrap();
        let worker = CanonicalBatchWorker::spawn(
            Box::new(rpc),
            WorkerConfig {
                addresses: Vec::new(),
                epoch: 1,
                anchor_block: 9,
                expected_anchor_hash: [9; 32],
                timeout: Duration::from_secs(2),
                stop,
                head_proofs: proofs,
                enable_request_coalescing: false,
            },
        );
        worker
            .request_startup_catchup_through(10, rh_hotpath::clock::mono_ns(), "startup-catchup")
            .unwrap();
        worker
            .wake_receiver()
            .recv_timeout(Duration::from_secs(1))
            .unwrap();
        let result = worker.try_result().unwrap().unwrap();
        assert!(result.startup_catchup);
        assert_eq!(result.header_proof_source, "rpc");
        assert_eq!(result.header_proof_recv_ns, None);
    }

    #[test]
    fn canonical_mock_wrong_parent_changed_hash_bad_shape_timeout_and_overflow_reject() {
        let mut parent = mock(vec![hdr(10, 12, 8)]);
        assert!(fetch_block(
            &mut parent,
            fetch_context(
                10,
                [9; 32],
                1,
                &[],
                Duration::from_secs(2),
                no_obs(),
                no_count()
            )
        )
        .err()
        .unwrap()
        .contains("parent"));
        let mut reorg = mock(vec![hdr(10, 12, 9), "[]".into(), hdr(10, 13, 9)]);
        assert!(fetch_block(
            &mut reorg,
            fetch_context(
                10,
                [9; 32],
                1,
                &[],
                Duration::from_secs(2),
                no_obs(),
                no_count()
            )
        )
        .err()
        .unwrap()
        .contains("changed"));
        let mut malformed = mock(vec![hdr(10, 12, 9), "{}".into()]);
        assert!(fetch_block(
            &mut malformed,
            fetch_context(
                10,
                [9; 32],
                1,
                &[],
                Duration::from_secs(2),
                no_obs(),
                no_count()
            )
        )
        .err()
        .unwrap()
        .contains("array"));
        let mut timeout = mock(vec![hdr(10, 12, 9), "[]".into(), hdr(10, 12, 9)]);
        assert!(fetch_block(
            &mut timeout,
            fetch_context(10, [9; 32], 1, &[], Duration::ZERO, no_obs(), no_count())
        )
        .err()
        .unwrap()
        .contains("timeout"));
        let huge = json!(vec![Value::Null; MAX_LOGS_PER_BLOCK + 1]).to_string();
        let mut overflow = mock(vec![hdr(10, 12, 9), huge]);
        assert!(fetch_block(
            &mut overflow,
            fetch_context(
                10,
                [9; 32],
                1,
                &[],
                Duration::from_secs(2),
                no_obs(),
                no_count()
            )
        )
        .err()
        .unwrap()
        .contains("max logs"));
    }

    #[test]
    fn canonical_ws_observation_bytes_are_rejected_before_clone() {
        let (requests, _) = bounded::<CanonicalRequest>(1);
        let (_result_tx, results) = bounded::<Result<CanonicalBatchResult, String>>(1);
        let result_wake = bounded(1).1;
        let worker = CanonicalBatchWorker {
            requests,
            results,
            filter_fingerprint: "fp".into(),
            observations: Arc::new(Mutex::new(ObservationState::new(0))),
            observation_bytes: Arc::new(AtomicUsize::new(MAX_WS_OBSERVATION_BYTES)),
            result_wake,
            coalesced_pending: None,
        };
        let event = rh_hotpath::event::NodeFullLogEvent {
            recv_ns: 1,
            recv_wall_bits: Some(1.0f64.to_bits()),
            parsed_ns: 2,
            block: 1,
            tx_hash: [1; 32],
            tx_index: 0,
            log_index: 0,
            address: [2; 20],
            topic0: [3; 32],
            removed: false,
            data_len: 1,
            topics: vec![[3; 32]],
            data: vec![4],
            block_hash: Some([5; 32]),
        };
        assert_eq!(
            worker.observe_ws_log(&event, 1),
            Err("WS observation byte capacity exceeded")
        );
        assert!(worker.observations.lock().unwrap().pending.is_empty());
    }

    #[test]
    fn canonical_late_ws_arrival_merges_before_completion_clock_is_sampled() {
        let state = no_obs();
        let (requests, _) = bounded::<CanonicalRequest>(1);
        let (_tx, results) = bounded::<Result<CanonicalBatchResult, String>>(1);
        let result_wake = bounded(1).1;
        let observation_bytes = Arc::new(AtomicUsize::new(0));
        let worker = CanonicalBatchWorker {
            requests,
            results,
            filter_fingerprint: "fp".into(),
            observations: state.clone(),
            observation_bytes: observation_bytes.clone(),
            result_wake,
            coalesced_pending: None,
        };
        let mut rpc = mock(vec![
            hdr(10, 12, 9),
            json!([rpc_log(10, 12, 0, &[1, 2])]).to_string(),
            hdr(10, 12, 9),
        ]);
        let late_recv = AtomicU64::new(0);
        let (batch, _) = fetch_block_with_after_rpc_hook(
            &mut rpc,
            fetch_context(
                10,
                [9; 32],
                1,
                &aa_addresses(),
                Duration::from_secs(2),
                state,
                observation_bytes.clone(),
            ),
            || {
                let event = ws_event(10, [12; 32], 0, vec![1, 2]);
                late_recv.store(event.recv_ns, Ordering::Release);
                worker
                    .observe_ws_log(&event, 1)
                    .expect("matching delayed WS observation should be merged");
            },
        )
        .unwrap();
        assert_eq!(batch.logs().len(), 1);
        assert_eq!(
            observation_bytes.load(Ordering::Acquire),
            0,
            "drained WS bytes return to zero without underflow"
        );
        let recv = late_recv.load(Ordering::Acquire);
        assert!(
            recv > batch.verification_started_ns(),
            "test late log should arrive after RPC verification began"
        );
        assert!(
            batch.completed_ns() > recv,
            "finished_ns must be sampled after the delayed observation is merged"
        );
    }

    #[test]
    fn canonical_late_ws_log_must_match_recent_sealed_hash_and_payload() {
        let state = no_obs();
        let (requests, _) = bounded::<CanonicalRequest>(1);
        let (_tx, results) = bounded::<Result<CanonicalBatchResult, String>>(1);
        let result_wake = bounded(1).1;
        let worker = CanonicalBatchWorker {
            requests,
            results,
            filter_fingerprint: "fp".into(),
            observations: state.clone(),
            observation_bytes: Arc::new(AtomicUsize::new(0)),
            result_wake,
            coalesced_pending: None,
        };
        let mut rpc = mock(vec![
            hdr(10, 12, 9),
            json!([rpc_log(10, 12, 0, &[1, 2])]).to_string(),
            hdr(10, 12, 9),
        ]);
        fetch_block(
            &mut rpc,
            fetch_context(
                10,
                [9; 32],
                1,
                &aa_addresses(),
                Duration::from_secs(2),
                state.clone(),
                no_count(),
            ),
        )
        .unwrap();
        assert!(
            worker
                .observe_ws_log(&ws_event(10, [12; 32], 0, vec![1, 2]), 1)
                .is_ok(),
            "identical late payload is tolerated"
        );
        assert_eq!(
            worker.observe_ws_log(&ws_event(10, [13; 32], 0, vec![1, 2]), 1),
            Err("late WS log blockHash conflicts with sealed canonical header")
        );
        assert_eq!(
            worker.observe_ws_log(&ws_event(10, [12; 32], 0, vec![1, 3]), 1),
            Err("late WS log payload conflicts with sealed canonical log")
        );
        assert_eq!(
            worker.observe_ws_log(&ws_event(10, [12; 32], 1, vec![9]), 1),
            Err("unexpected late WS log absent from sealed canonical block")
        );
    }

    #[test]
    fn canonical_empty_seal_rejects_late_log_and_unretained_anchor_fails_closed() {
        let state = no_obs();
        let (requests, _) = bounded::<CanonicalRequest>(1);
        let (_tx, results) = bounded::<Result<CanonicalBatchResult, String>>(1);
        let result_wake = bounded(1).1;
        let worker = CanonicalBatchWorker {
            requests,
            results,
            filter_fingerprint: "fp".into(),
            observations: state.clone(),
            observation_bytes: Arc::new(AtomicUsize::new(0)),
            result_wake,
            coalesced_pending: None,
        };
        let mut rpc = mock(vec![hdr(10, 12, 9), "[]".into(), hdr(10, 12, 9)]);
        fetch_block(
            &mut rpc,
            fetch_context(
                10,
                [9; 32],
                1,
                &[],
                Duration::from_secs(2),
                state,
                no_count(),
            ),
        )
        .unwrap();
        assert_eq!(
            worker.observe_ws_log(&ws_event(10, [12; 32], 0, vec![1]), 1),
            Err("unexpected late WS log absent from sealed canonical block")
        );
        assert_eq!(
            worker.observe_ws_log(&ws_event(9, [9; 32], 0, vec![1]), 1),
            Err("late WS log is outside retained canonical history")
        );

        let mut history = ObservationState::new(9);
        for block in 10..=18 {
            history
                .record_sealed(block, [block as u8; 32], &[])
                .unwrap();
        }
        assert_eq!(history.history.len(), MAX_SEALED_HISTORY_BLOCKS);
        assert!(
            !history.history.contains_key(&10),
            "proofs older than the 8-block window are evicted"
        );
        assert!(history.history.contains_key(&11) && history.history.contains_key(&18));
    }

    #[test]
    fn canonical_rejects_bad_header_number_and_missing_log_identity() {
        let mut bad_header = mock(vec![hdr(11, 12, 9)]);
        assert!(
            header(&mut bad_header, 10, Instant::now() + Duration::from_secs(1))
                .unwrap_err()
                .contains("number mismatch")
        );
        let log = json!({"address":"0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","topics":[rh_replay::types::format_b256(&[7;32])],"data":"0x",
            "blockNumber":"0xa","blockHash":rh_replay::types::format_b256(&[12;32]),"transactionIndex":"0x0","logIndex":"0x0","removed":false});
        let mut bad_log = mock(vec![hdr(10, 12, 9), json!([log]).to_string()]);
        let error = match fetch_block(
            &mut bad_log,
            fetch_context(
                10,
                [9; 32],
                1,
                &[],
                Duration::from_secs(1),
                no_obs(),
                no_count(),
            ),
        ) {
            Err(e) => e,
            Ok(_) => panic!("malformed identity unexpectedly sealed"),
        };
        assert!(error.contains("transactionHash missing"));
    }

    struct BlockingMockRpc {
        unblock_rx: Receiver<()>,
        fallback_replies: VecDeque<String>,
    }
    impl RpcClient for BlockingMockRpc {
        fn call_raw(
            &mut self,
            method: &str,
            _params: &[Value],
        ) -> Result<(Option<String>, Option<String>), rh_replay::rpc::RpcError> {
            if method == "eth_getLogs" {
                let _ = self.unblock_rx.recv();
            }
            let reply = self.fallback_replies.pop_front().unwrap_or_else(|| "[]".into());
            Ok((Some(reply), None))
        }
        fn set_call_deadline(&mut self, _deadline: Option<Instant>) {}
    }

    #[test]
    fn reproduce_canonical_verification_queue_overflow_slow_rpc() {
        // Reproduce queue overflow caused by slow RPC and uncoalesced single-block requests.
        let (unblock_tx, unblock_rx) = bounded::<()>(0);
        let rpc = BlockingMockRpc {
            unblock_rx,
            fallback_replies: VecDeque::from(vec![
                hdr(9, 9, 8),
                hdr(10, 10, 9),
                "[]".into(),
                hdr(10, 10, 9),
            ]),
        };
        let stop = Arc::new(AtomicBool::new(false));
        let worker = CanonicalBatchWorker::spawn(
            Box::new(rpc),
            WorkerConfig {
                addresses: Vec::new(),
                epoch: 1,
                anchor_block: 9,
                expected_anchor_hash: [9; 32],
                timeout: Duration::from_secs(5),
                stop: stop.clone(),
                head_proofs: Arc::new(CanonicalHeadProofCache::default()),
                enable_request_coalescing: false,
            },
        );

        let t0 = rh_hotpath::clock::mono_ns();
        // Send requests until bounded channel capacity of 8 is saturated.
        let mut admitted_count = 0usize;
        let mut overflow_detected = false;
        let mut overflow_block = 0u64;
        let mut overflow_error = "";

        std::thread::sleep(Duration::from_millis(50));
        for blk in 10..=20 {
            match worker.request_through(blk, t0, "test-slow-rpc") {
                Ok(()) => {
                    admitted_count += 1;
                }
                Err(err) => {
                    overflow_detected = true;
                    overflow_block = blk;
                    overflow_error = err;
                    break;
                }
            }
        }

        assert!(overflow_detected, "Queue overflow must be triggered when capacity is exhausted");
        assert_eq!(overflow_error, "canonical verification queue overflow");
        assert_eq!(worker.requests_len(), MAX_PENDING_BLOCKS);
        assert_eq!(admitted_count, 8); // exactly 8 requests fill the channel while worker is blocked
        assert_eq!(overflow_block, 18);

        // Unblock worker to allow clean shutdown
        drop(unblock_tx);
        stop.store(true, Ordering::Release);
    }

    #[test]
    fn reproduce_canonical_verification_queue_overflow_result_backpressure() {
        // Reproduce queue overflow caused by unconsumed result backpressure blocking the worker.
        let mut replies = vec![hdr(9, 9, 8)];
        for b in 10..=25 {
            replies.push(hdr(b, b as u8, (b - 1) as u8));
            replies.push("[]".into());
            replies.push(hdr(b, b as u8, (b - 1) as u8));
        }
        let rpc = mock(replies);
        let stop = Arc::new(AtomicBool::new(false));
        let worker = CanonicalBatchWorker::spawn(
            Box::new(rpc),
            WorkerConfig {
                addresses: Vec::new(),
                epoch: 1,
                anchor_block: 9,
                expected_anchor_hash: [9; 32],
                timeout: Duration::from_secs(5),
                stop: stop.clone(),
                head_proofs: Arc::new(CanonicalHeadProofCache::default()),
                enable_request_coalescing: false,
            },
        );

        let t0 = rh_hotpath::clock::mono_ns();
        // Send a single batch request for blocks 10..=18 (9 blocks).
        // Since results channel capacity is 8 and runner does NOT call try_result(),
        // the worker will fill results with 8 items and block on the 9th result_tx.send().
        worker.request_through(18, t0, "backpressure-trigger").unwrap();

        // Wait until results queue is completely saturated (8 results).
        let deadline = Instant::now() + Duration::from_secs(2);
        while worker.results_len() < MAX_PENDING_BLOCKS && Instant::now() < deadline {
            std::thread::sleep(Duration::from_millis(10));
        }
        assert_eq!(worker.results_len(), MAX_PENDING_BLOCKS, "Results channel must be full (8)");

        // Now worker is blocked on sending the 9th result and cannot drain request_rx.
        // Send requests into requests channel until it overflows.
        let mut overflow_detected = false;
        let mut overflow_err = "";
        for b in 19..=30 {
            match worker.request_through(b, t0, "backpressure-saturate") {
                Ok(()) => {}
                Err(err) => {
                    overflow_detected = true;
                    overflow_err = err;
                    break;
                }
            }
        }

        assert!(overflow_detected, "Queue overflow must be triggered via result backpressure");
        assert_eq!(overflow_err, "canonical verification queue overflow");
        assert_eq!(worker.requests_len(), MAX_PENDING_BLOCKS);

        // Drain results to unblock worker and cleanly shutdown
        while worker.try_result().is_ok() {}
        stop.store(true, Ordering::Release);
    }

    #[test]
    fn verify_normal_baseline_without_overflow() {
        // Baseline normal run: fast RPC, prompt result consumption, 0 overflow.
        let mut replies = vec![hdr(9, 9, 8)];
        for b in 10..=15 {
            replies.push(hdr(b, b as u8, (b - 1) as u8));
            replies.push("[]".into());
            replies.push(hdr(b, b as u8, (b - 1) as u8));
        }
        let rpc = mock(replies);
        let stop = Arc::new(AtomicBool::new(false));
        let worker = CanonicalBatchWorker::spawn(
            Box::new(rpc),
            WorkerConfig {
                addresses: Vec::new(),
                epoch: 1,
                anchor_block: 9,
                expected_anchor_hash: [9; 32],
                timeout: Duration::from_secs(2),
                stop: stop.clone(),
                head_proofs: Arc::new(CanonicalHeadProofCache::default()),
                enable_request_coalescing: false,
            },
        );

        let mut completed_blocks = Vec::new();
        for b in 10..=15 {
            assert!(worker.request_through(b, rh_hotpath::clock::mono_ns(), "baseline").is_ok());
            worker.wake_receiver().recv_timeout(Duration::from_secs(1)).unwrap();
            let res = worker.try_result().unwrap().unwrap();
            completed_blocks.push(res.verified.block());
        }

        assert_eq!(completed_blocks, vec![10, 11, 12, 13, 14, 15]);
        assert_eq!(worker.requests_len(), 0);
        stop.store(true, Ordering::Release);
    }

    #[test]
    fn verify_coalescing_prototype_resilience_under_slow_rpc() {
        // Coalescing prototype enabled: handles burst requests without expanding channel
        // while preserving 100% of canonical blocks and proofs.
        let mut replies = vec![hdr(9, 9, 8)];
        for b in 10..=25 {
            replies.push(hdr(b, b as u8, (b - 1) as u8));
            replies.push("[]".into());
            replies.push(hdr(b, b as u8, (b - 1) as u8));
        }
        let rpc = mock(replies);
        let stop = Arc::new(AtomicBool::new(false));
        let worker = CanonicalBatchWorker::spawn(
            Box::new(rpc),
            WorkerConfig {
                addresses: Vec::new(),
                epoch: 1,
                anchor_block: 9,
                expected_anchor_hash: [9; 32],
                timeout: Duration::from_secs(5),
                stop: stop.clone(),
                head_proofs: Arc::new(CanonicalHeadProofCache::default()),
                enable_request_coalescing: true,
            },
        );

        let t0 = rh_hotpath::clock::mono_ns();
        // Send 16 consecutive block requests (exceeding queue capacity 8)
        for b in 10..=25 {
            let res = worker.request_through(b, t0, "burst-coalesced");
            assert!(res.is_ok(), "Request for block {b} must not overflow under coalescing");
        }

        // Collect all verified batches: all 16 blocks must be verified in strict sequence
        let mut verified_blocks = Vec::new();
        let deadline = Instant::now() + Duration::from_secs(5);
        while verified_blocks.len() < 16 && Instant::now() < deadline {
            while let Ok(result) = worker.try_result() {
                let batch = result.unwrap();
                verified_blocks.push(batch.verified.block());
            }
            std::thread::sleep(Duration::from_millis(5));
        }

        let expected_blocks: Vec<u64> = (10..=25).collect();
        assert_eq!(verified_blocks, expected_blocks, "Zero dropped canonical blocks!");
        stop.store(true, Ordering::Release);
    }

    #[test]
    fn verify_integrity_anticase_parent_discontinuity() {
        // Integrity anti-case: parent hash mismatch must fail-closed even under coalescing.
        let rpc = mock(vec![
            hdr(9, 9, 8),
            hdr(10, 10, 9),
            "[]".into(),
            hdr(10, 10, 9),
            hdr(11, 11, 0xee), // Corrupted parent: expects 10, got 0xee
        ]);
        let stop = Arc::new(AtomicBool::new(false));
        let worker = CanonicalBatchWorker::spawn(
            Box::new(rpc),
            WorkerConfig {
                addresses: Vec::new(),
                epoch: 1,
                anchor_block: 9,
                expected_anchor_hash: [9; 32],
                timeout: Duration::from_secs(2),
                stop: stop.clone(),
                head_proofs: Arc::new(CanonicalHeadProofCache::default()),
                enable_request_coalescing: true,
            },
        );

        worker.request_through(11, rh_hotpath::clock::mono_ns(), "integrity-test").unwrap();
        // Poll for results
        let mut res10_opt = None;
        let mut res11_err_opt = None;
        let deadline = Instant::now() + Duration::from_secs(2);
        while (res10_opt.is_none() || res11_err_opt.is_none()) && Instant::now() < deadline {
            while let Ok(result) = worker.try_result() {
                match result {
                    Ok(batch) => res10_opt = Some(batch.verified.block()),
                    Err(err) => res11_err_opt = Some(err),
                }
            }
            std::thread::sleep(Duration::from_millis(10));
        }

        assert_eq!(res10_opt, Some(10), "Block 10 should succeed");
        let res11_err = res11_err_opt.expect("Block 11 must fail with error");
        assert!(res11_err.contains("parent hash discontinuity"));
        stop.store(true, Ordering::Release);
    }

    #[test]
    fn verify_integrity_anticase_reorg_hash_mismatch() {
        // Integrity anti-case: reorg during getLogs must fail-closed even under coalescing.
        let rpc = mock(vec![
            hdr(9, 9, 8),
            hdr(10, 10, 9),
            "[]".into(),
            hdr(10, 0x99, 9), // Hash altered from 10 to 0x99 after getLogs
        ]);
        let stop = Arc::new(AtomicBool::new(false));
        let worker = CanonicalBatchWorker::spawn(
            Box::new(rpc),
            WorkerConfig {
                addresses: Vec::new(),
                epoch: 1,
                anchor_block: 9,
                expected_anchor_hash: [9; 32],
                timeout: Duration::from_secs(2),
                stop: stop.clone(),
                head_proofs: Arc::new(CanonicalHeadProofCache::default()),
                enable_request_coalescing: true,
            },
        );

        worker.request_through(10, rh_hotpath::clock::mono_ns(), "reorg-test").unwrap();
        worker.wake_receiver().recv_timeout(Duration::from_secs(1)).unwrap();
        let err = match worker.try_result().unwrap() {
            Err(e) => e,
            Ok(_) => panic!("expected reorg error"),
        };
        assert!(err.contains("canonical hash changed during getLogs"));
        stop.store(true, Ordering::Release);
    }

    #[test]
    fn verify_integrity_anticase_fence_span_exceeded() {
        // Integrity anti-case: catchup span exceeding MAX_CATCHUP_BLOCKS (32) must be rejected.
        let rpc = mock(vec![hdr(9, 9, 8)]);
        let stop = Arc::new(AtomicBool::new(false));
        let worker = CanonicalBatchWorker::spawn(
            Box::new(rpc),
            WorkerConfig {
                addresses: Vec::new(),
                epoch: 1,
                anchor_block: 9,
                expected_anchor_hash: [9; 32],
                timeout: Duration::from_secs(2),
                stop: stop.clone(),
                head_proofs: Arc::new(CanonicalHeadProofCache::default()),
                enable_request_coalescing: true,
            },
        );

        // From 10 to 45 is 36 blocks > 32
        worker.request_through(45, rh_hotpath::clock::mono_ns(), "span-test").unwrap();
        worker.wake_receiver().recv_timeout(Duration::from_secs(1)).unwrap();
        let err = match worker.try_result().unwrap() {
            Err(e) => e,
            Ok(_) => panic!("expected span fence error"),
        };
        assert!(err.contains("canonical catch-up gap exceeds 32 blocks"));
        stop.store(true, Ordering::Release);
    }
}
