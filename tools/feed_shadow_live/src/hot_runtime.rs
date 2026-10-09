//! T009 Hot Runtime: resident hot state cache and zero-RPC prediction worker.
//!
//! Hot path execution enforces:
//! 1. Zero synchronous RPCs on feed arrival.
//! 2. Causal validity: frame.ready_mono_ns <= feed_received_mono_ns.
//! 3. Single sequential EVM execution; missing state immediately terminates with HOT_MISS.
//! 4. Background canonical updates driven by newHeads and prestateTracer diffs.

use crate::{
    automatic_input,
    automatic_prefetch::{
        compress_state_evidence, raw_monotonic_ns, AutomaticPrefetchJob, AutomaticPrefetchResult,
        PhaseRecord,
    },
    hot_state::{
        apply_canonical_diff, parse_diff_evidence_from_probe_json, HotStateCache,
    },
    rpc_adapter::ReadOnlyRpcTransport,
};
use alloy_primitives::{B256, U256};
use feed_state_mirror::{BlockAnchor, PrefetchDone, PrefetchRequest};
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::sync::{
    mpsc::{self, Receiver, SyncSender, TrySendError},
    Arc, RwLock,
};
use std::thread::{self, JoinHandle};
use std::time::{Duration, Instant};

pub const HOT_PREFETCH_QUEUE_CAPACITY: usize = 16;
pub const BACKGROUND_DIFF_QUEUE_CAPACITY: usize = 8;

/// Diagnostic or operational execution mode
#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub enum ExecutionMode {
    Hot,
    Background,
    ColdDiagnostic,
}

impl ExecutionMode {
    pub fn as_str(&self) -> &'static str {
        match self {
            ExecutionMode::Hot => "HOT",
            ExecutionMode::Background => "BACKGROUND",
            ExecutionMode::ColdDiagnostic => "COLD_DIAGNOSTIC",
        }
    }
}

/// Request sent to background worker when a hot miss detects missing readsets
#[derive(Clone, Debug)]
pub struct MissingReadsetRequest {
    pub anchor: BlockAnchor,
    pub missing_requests: Vec<PrefetchRequest>,
    pub reported_at_mono_ns: u64,
}

/// Background command to refresh or bootstrap hot frames
pub enum BackgroundCommand {
    NewHeadDiff {
        number: u64,
        hash: B256,
        parent_hash: B256,
        timestamp: u64,
        received_mono_ns: u64,
    },
    ApplyRawDiffProbe {
        diff_json: Value,
        received_mono_ns: u64,
    },
    MissingReadset(MissingReadsetRequest),
    Shutdown,
}

/// Hot Prediction Worker: handles feed-driven predictions with zero synchronous RPCs
pub struct HotPredictionWorker {
    tx: SyncSender<AutomaticPrefetchJob>,
    rx_result: Receiver<AutomaticPrefetchResult>,
    handle: Option<JoinHandle<()>>,
}

impl HotPredictionWorker {
    pub fn spawn(
        cache: Arc<RwLock<HotStateCache>>,
        client_version: String,
        chain_id: u64,
        missing_tx: Option<SyncSender<MissingReadsetRequest>>,
    ) -> Self {
        let (tx_job, rx_job) = mpsc::sync_channel::<AutomaticPrefetchJob>(HOT_PREFETCH_QUEUE_CAPACITY);
        let (tx_res, rx_res) = mpsc::sync_channel::<AutomaticPrefetchResult>(HOT_PREFETCH_QUEUE_CAPACITY * 2);

        let handle = thread::Builder::new()
            .name("hot-prediction-worker".into())
            .spawn(move || {
                while let Ok(job) = rx_job.recv() {
                    let result = execute_hot_prediction(&job, &cache, &client_version, chain_id, missing_tx.as_ref());
                    if tx_res.send(result).is_err() {
                        break;
                    }
                }
            })
            .expect("spawn hot prediction worker thread");

        Self {
            tx: tx_job,
            rx_result: rx_res,
            handle: Some(handle),
        }
    }

    pub fn try_submit(&self, job: AutomaticPrefetchJob) -> Result<(), &'static str> {
        match self.tx.try_send(job) {
            Ok(()) => Ok(()),
            Err(TrySendError::Full(_)) => Err("HOT_PREFETCH_QUEUE_FULL"),
            Err(TrySendError::Disconnected(_)) => Err("HOT_PREFETCH_WORKER_DISCONNECTED"),
        }
    }

    pub fn try_result(&self) -> Result<AutomaticPrefetchResult, mpsc::TryRecvError> {
        self.rx_result.try_recv()
    }

    pub fn shutdown_and_drain(mut self) -> Vec<AutomaticPrefetchResult> {
        drop(self.tx);
        if let Some(handle) = self.handle.take() {
            let _ = handle.join();
        }
        let mut results = Vec::new();
        while let Ok(res) = self.rx_result.try_recv() {
            results.push(res);
        }
        results
    }
}

/// Execute a single hot-path prediction
pub fn execute_hot_prediction(
    job: &AutomaticPrefetchJob,
    cache: &Arc<RwLock<HotStateCache>>,
    client_version: &str,
    chain_id: u64,
    missing_tx: Option<&SyncSender<MissingReadsetRequest>>,
) -> AutomaticPrefetchResult {
    let now_mono = raw_monotonic_ns().unwrap_or(0);
    let mut missing = Vec::new();

    // 1. Look up hot cache (read lock only, microsecond memory access)
    let hot_frame = {
        let cache_guard = match cache.read() {
            Ok(guard) => guard,
            Err(poisoned) => poisoned.into_inner(),
        };
        cache_guard.get(&job.anchor, job.feed_received_mono_ns)
    };

    let frame = match hot_frame {
        Ok(frame) => frame,
        Err(err) => {
            missing.push(format!("hot_cache_miss:{err}"));
            return make_hot_miss_result(job, client_version, chain_id, missing, "HOT_CACHE_LOOKUP_FAILED");
        }
    };

    // 2. Validate causal monotonicity: ready_mono_ns <= feed_received_mono_ns
    if frame.ready_mono_ns > job.feed_received_mono_ns {
        missing.push(format!(
            "causal_violation:frame_ready_mono_ns_{}>feed_arrival_{}",
            frame.ready_mono_ns, job.feed_received_mono_ns
        ));
        return make_hot_miss_result(job, client_version, chain_id, missing, "CAUSAL_VIOLATION_FUTURE_STATE");
    }

    // 3. Build diagnostic block input using frame snapshot and chain config
    let mut input_value = match automatic_input::build_diagnostic_block_input(
        job,
        &frame.snapshot,
        &frame.runtime_chain_config,
        &frame.dones,
        client_version,
    ) {
        Ok(input) => input,
        Err(err) => {
            missing.push(format!("hot_block_input_build_failed:{err}"));
            return make_hot_miss_result(job, client_version, chain_id, missing, "BLOCK_INPUT_BUILD_FAILED");
        }
    };

    // 4. Sequential EVM execution: exactly ONE single run, ZERO RPC retry loops
    let output = automatic_input::execute_block_input(&mut input_value);

    // 5. Check if output demanded additional prefetch requests
    let missing_requests: Vec<PrefetchRequest> = output
        .get("prefetch_requests")
        .and_then(Value::as_array)
        .map(|arr| serde_json::from_value(Value::Array(arr.clone())).unwrap_or_default())
        .unwrap_or_default();

    if !missing_requests.is_empty() {
        // Missing state in hot mode: immediately reject without calling RPC
        missing.push(format!(
            "hot_state_incomplete:{} requests missing from hot frame",
            missing_requests.len()
        ));
        // Send missing readset to background queue to learn for subsequent future blocks
        if let Some(tx) = missing_tx {
            let _ = tx.try_send(MissingReadsetRequest {
                anchor: job.anchor,
                missing_requests,
                reported_at_mono_ns: now_mono,
            });
        }
        return make_hot_miss_result(job, client_version, chain_id, missing, "HOT_MISS_READSET_INCOMPLETE");
    }

    // 6. Record prediction done mono ns BEFORE large JSON evidence compression
    let prediction_done_mono_ns = raw_monotonic_ns();

    // 7. Verify qualification gates
    let gates = &output["qualification"]["gates"];
    let gate_names = [
        "parent_anchor",
        "prefix_complete",
        "environment_complete",
        "chain_id_matches",
        "l1_context_complete",
        "arbos_semantics_supported",
    ];
    let all_library_gates_true = gate_names.iter().all(|name| gates[*name].as_bool() == Some(true));

    let library_qualified = output["qualification"]["qualified"].as_bool() == Some(true) && all_library_gates_true;

    let monotonic_ordering_valid = job.feed_received_mono_ns > 0
        && frame.ready_mono_ns <= job.feed_received_mono_ns
        && prediction_done_mono_ns.is_some_and(|done| done > job.feed_received_mono_ns);

    let prediction_counted = library_qualified && monotonic_ordering_valid;
    let qualified = library_qualified && prediction_counted;

    if library_qualified && !prediction_counted {
        missing.push("library_qualified_result_missing_valid_same_host_monotonic_clock".into());
    }

    // 8. Lossless state evidence compression
    let final_overlay = output
        .get("final_overlay")
        .filter(|overlay| !overlay.is_null())
        .cloned();

    let state_evidence = match compress_state_evidence(Some(&frame.snapshot), final_overlay.as_ref()) {
        Ok(ev) => ev,
        Err(e) => {
            missing.push(format!("state_evidence_compression_failed:{e}"));
            None
        }
    };

    let causal_header_evidence = Some(crate::automatic_prefetch::causal_header(job, &frame.snapshot.entries));

    let phase = PhaseRecord {
        phase: "hot_state_sequential_execution".into(),
        request_count: 0,
        response_count: 0,
        elapsed_ns: prediction_done_mono_ns
            .and_then(|done: u64| done.checked_sub(frame.ready_mono_ns))
            .unwrap_or(0) as u128,
        response_bytes: 0,
        calls: Vec::new(), // Zero RPC calls!
    };

    AutomaticPrefetchResult {
        schema: "feed_shadow_live.automatic_prefetch.v1",
        kind: "simulation_result",
        status: if qualified {
            "QUALIFIED_BLOCK_PREDICTION"
        } else {
            "UNQUALIFIED_BLOCK_EXECUTION"
        }
        .into(),
        sequence_number: job.sequence_number,
        feed_received_mono_ns: job.feed_received_mono_ns,
        anchor: job.anchor,
        observed_client_version: Some(client_version.to_string()),
        observed_chain_id: Some(chain_id),
        identity_proof_mono_ns: Some(frame.ready_mono_ns),
        phases: vec![phase],
        snapshot: None,
        state_evidence,
        runtime_chain_config: Some(frame.runtime_chain_config.clone()),
        causal_header_evidence,
        result: Some(output),
        block_output_attempts: 1,
        prediction_done_mono_ns,
        missing_context: missing,
        coverage_notes: vec![
            "hot_runtime: executed from memory hot frame with zero network RPC calls".into(),
            format!("frame generation: {}, ready_mono_ns: {}", frame.generation, frame.ready_mono_ns),
        ],
        qualified,
        prediction_counted,
        net_counted: false,
        complete_mirror: frame.snapshot.complete,
        execution_ready: qualified,
        detail: Some(format!(
            "HOT_PATH: frame generation {}, ready_ns {}, feed_ns {}, done_ns {:?}",
            frame.generation, frame.ready_mono_ns, job.feed_received_mono_ns, prediction_done_mono_ns
        )),
    }
}

fn make_hot_miss_result(
    job: &AutomaticPrefetchJob,
    client_version: &str,
    chain_id: u64,
    missing: Vec<String>,
    status_reason: &'static str,
) -> AutomaticPrefetchResult {
    AutomaticPrefetchResult {
        schema: "feed_shadow_live.automatic_prefetch.v1",
        kind: "automatic_prefetch_result",
        status: format!("HOT_MISS_{status_reason}"),
        sequence_number: job.sequence_number,
        feed_received_mono_ns: job.feed_received_mono_ns,
        anchor: job.anchor,
        observed_client_version: Some(client_version.to_string()),
        observed_chain_id: Some(chain_id),
        identity_proof_mono_ns: None,
        phases: Vec::new(), // Zero RPC calls
        snapshot: None,
        state_evidence: None,
        runtime_chain_config: None,
        causal_header_evidence: None,
        result: None,
        block_output_attempts: 0,
        prediction_done_mono_ns: None,
        missing_context: missing,
        coverage_notes: vec!["hot_runtime: skipped due to hot miss with zero RPC".into()],
        qualified: false,
        prediction_counted: false,
        net_counted: false,
        complete_mirror: false,
        execution_ready: false,
        detail: Some(format!("HOT_MISS: {status_reason}")),
    }
}

#[derive(Clone, Debug)]
pub struct Background8548Rpc {
    pub endpoint: String,
    pub next_id: u64,
}

impl Default for Background8548Rpc {
    fn default() -> Self {
        Self {
            endpoint: "127.0.0.1:8548".to_string(),
            next_id: 1,
        }
    }
}

impl ReadOnlyRpcTransport for Background8548Rpc {
    fn call(&mut self, method: &str, params: &[Value], deadline: Instant) -> Result<Value, String> {
        let body = serde_json::to_vec(&json!({
            "jsonrpc": "2.0",
            "id": self.next_id,
            "method": method,
            "params": params,
        }))
        .map_err(|e| e.to_string())?;
        self.next_id = self.next_id.saturating_add(1);

        let addr: std::net::SocketAddr = self.endpoint.parse().map_err(|e| format!("parse addr: {e}"))?;
        let remaining = deadline.saturating_duration_since(Instant::now()).min(Duration::from_secs(2));
        if remaining.is_zero() {
            return Err("RPC absolute deadline expired before connect".into());
        }

        let mut stream = std::net::TcpStream::connect_timeout(&addr, remaining)
            .map_err(|e| format!("loopback 8548 RPC connect failed: {e}"))?;
        stream.set_read_timeout(Some(remaining)).map_err(|e| e.to_string())?;
        stream.set_write_timeout(Some(remaining)).map_err(|e| e.to_string())?;

        use std::io::Write;
        write!(
            stream,
            "POST / HTTP/1.1\r\nHost: {}\r\nConnection: close\r\nContent-Type: application/json\r\nContent-Length: {}\r\n\r\n",
            self.endpoint,
            body.len()
        )
        .and_then(|_| stream.write_all(&body))
        .map_err(|e| format!("RPC request write failed: {e}"))?;

        use std::io::Read;
        let mut resp_bytes = Vec::new();
        stream.read_to_end(&mut resp_bytes).map_err(|e| format!("RPC response read failed: {e}"))?;

        let header_end = resp_bytes
            .windows(4)
            .position(|w| w == b"\r\n\r\n")
            .ok_or_else(|| "RPC response missing header separator".to_string())?;
        let json_bytes = &resp_bytes[header_end + 4..];

        let val: Value = serde_json::from_slice(json_bytes).map_err(|e| format!("decode RPC JSON: {e}"))?;
        if let Some(err) = val.get("error") {
            return Err(format!("RPC returned error: {err}"));
        }
        val.get("result").cloned().ok_or_else(|| "missing result field in RPC response".to_string())
    }
}

/// Single background worker for canonical updates, newHeads tracing, and bounded refresh
pub struct BackgroundCanonicalWorker {
    cmd_tx: SyncSender<BackgroundCommand>,
    handle: Option<JoinHandle<()>>,
}

impl BackgroundCanonicalWorker {
    pub fn spawn<F>(
        cache: Arc<RwLock<HotStateCache>>,
        guard: Arc<F>,
        mut transport: Background8548Rpc,
    ) -> Self
    where
        F: Fn() -> Result<(), String> + Send + Sync + 'static,
    {
        let (cmd_tx, cmd_rx) = mpsc::sync_channel::<BackgroundCommand>(BACKGROUND_DIFF_QUEUE_CAPACITY);

        let handle = thread::Builder::new()
            .name("background-canonical-worker".into())
            .spawn(move || {
                let mut generation = 1_u64;
                while let Ok(cmd) = cmd_rx.recv() {
                    match cmd {
                        BackgroundCommand::Shutdown => break,
                        BackgroundCommand::ApplyRawDiffProbe { diff_json, received_mono_ns } => {
                            if let Err(_e) = guard() {
                                continue;
                            }
                            if let Ok(diff) = parse_diff_evidence_from_probe_json(&diff_json) {
                                let mut cache_guard = cache.write().unwrap();
                                let parent_frame = cache_guard.latest_frame().cloned();
                                if let Some(parent) = parent_frame {
                                    if let Ok(mut new_frame) = apply_canonical_diff(&parent, &diff, None, received_mono_ns) {
                                        generation += 1;
                                        new_frame.generation = generation;
                                        new_frame.ready_mono_ns = received_mono_ns;
                                        let _ = cache_guard.publish(new_frame);
                                    }
                                }
                            }
                        }
                        BackgroundCommand::NewHeadDiff {
                            number,
                            hash,
                            parent_hash,
                            timestamp,
                            received_mono_ns,
                        } => {
                            if guard().is_err() {
                                continue;
                            }
                            // Process head diff by requesting debug_traceBlockByHash with prestateTracer diffMode
                            process_background_head_diff(
                                number,
                                hash,
                                parent_hash,
                                timestamp,
                                received_mono_ns,
                                &cache,
                                &mut transport,
                                &mut generation,
                            );
                        }
                        BackgroundCommand::MissingReadset(req) => {
                            if guard().is_err() {
                                continue;
                            }
                            // Learn requested readset for future blocks by querying RPC
                            process_background_readset_learn(&req, &cache, &mut transport);
                        }
                    }
                }
            })
            .expect("spawn background canonical worker thread");

        Self {
            cmd_tx,
            handle: Some(handle),
        }
    }

    pub fn submit_command(&self, cmd: BackgroundCommand) -> Result<(), &'static str> {
        match self.cmd_tx.try_send(cmd) {
            Ok(()) => Ok(()),
            Err(TrySendError::Full(_)) => Err("BACKGROUND_QUEUE_FULL"),
            Err(TrySendError::Disconnected(_)) => Err("BACKGROUND_WORKER_DISCONNECTED"),
        }
    }

    pub fn shutdown(mut self) {
        let _ = self.cmd_tx.try_send(BackgroundCommand::Shutdown);
        if let Some(handle) = self.handle.take() {
            let _ = handle.join();
        }
    }
}

fn process_background_head_diff(
    number: u64,
    hash: B256,
    parent_hash: B256,
    timestamp: u64,
    received_mono_ns: u64,
    cache: &Arc<RwLock<HotStateCache>>,
    transport: &mut Background8548Rpc,
    generation: &mut u64,
) {
    let parent_frame = {
        let cache_guard = cache.read().unwrap();
        cache_guard.latest_frame().cloned()
    };

    let Some(parent) = parent_frame else {
        return;
    };

    // Continuity verification: head.parent_hash == parent.anchor.hash
    if parent_hash != parent.anchor.hash || number != parent.anchor.number + 1 {
        return;
    }

    let deadline = Instant::now() + Duration::from_secs(2);
    let trace_params = json!([
        format!("{:#x}", hash),
        {
            "tracer": "prestateTracer",
            "tracerConfig": { "diffMode": true }
        }
    ]);

    let trace_val = match transport.call("debug_traceBlockByHash", &[trace_params], deadline) {
        Ok(val) => val,
        Err(_) => return,
    };

    let probe_json = json!({
        "head": {
            "number": format!("{:#x}", number),
            "hash": format!("{:#x}", hash),
            "parentHash": format!("{:#x}", parent_hash),
            "timestamp": format!("{:#x}", timestamp),
        },
        "tx_count": trace_val.as_array().map(|a| a.len()).unwrap_or(0),
        "trace": { "result": trace_val },
    });

    if let Ok(diff) = parse_diff_evidence_from_probe_json(&probe_json) {
        let ready_mono = raw_monotonic_ns().unwrap_or(received_mono_ns);
        if let Ok(mut new_frame) = apply_canonical_diff(&parent, &diff, None, ready_mono) {
            *generation += 1;
            new_frame.generation = *generation;
            new_frame.ready_mono_ns = ready_mono;
            let mut cache_guard = cache.write().unwrap();
            let _ = cache_guard.publish(new_frame);
        }
    }
}

fn process_background_readset_learn(
    req: &MissingReadsetRequest,
    cache: &Arc<RwLock<HotStateCache>>,
    transport: &mut Background8548Rpc,
) {
    // Background worker reads state for missing requests under anchor,
    // and updates future frames without replaying or predicting old blocks.
    let deadline = Instant::now() + Duration::from_secs(2);
    let mut fetched_dones = Vec::new();

    for r in &req.missing_requests {
        if Instant::now() >= deadline {
            break;
        }
        match r.field {
            feed_state_mirror::MissingField::Account => {
                let addr_hex = format!("{:#x}", r.address);
                let block_hex = format!("{:#x}", req.anchor.number);
                if let (Ok(bal_val), Ok(nonce_val), Ok(code_val)) = (
                    transport.call("eth_getBalance", &[json!(addr_hex), json!(block_hex)], deadline),
                    transport.call("eth_getTransactionCount", &[json!(addr_hex), json!(block_hex)], deadline),
                    transport.call("eth_getCode", &[json!(addr_hex), json!(block_hex)], deadline),
                ) {
                    let bal_str = bal_val.as_str().unwrap_or("0x0");
                    let balance = U256::from_str_radix(bal_str.trim_start_matches("0x"), 16).unwrap_or(U256::ZERO);
                    let nonce = nonce_val.as_str().and_then(|s| u64::from_str_radix(s.trim_start_matches("0x"), 16).ok()).unwrap_or(0);
                    let code_str = code_val.as_str().unwrap_or("0x");
                    let code = alloy_primitives::hex::decode(code_str.trim_start_matches("0x")).unwrap_or_default();
                    let code_hash = alloy_primitives::keccak256(&code);
                    fetched_dones.push(PrefetchDone {
                        request: r.clone(),
                        value: feed_state_mirror::PrefetchValue::AccountPresent {
                            balance,
                            nonce,
                            code_hash,
                            code: Some(code),
                        },
                        provenance: feed_state_mirror::ParentState::at(req.anchor),
                    });
                }
            }
            feed_state_mirror::MissingField::Storage(slot) => {
                let addr_hex = format!("{:#x}", r.address);
                let slot_hex = format!("{:#x}", slot);
                let block_hex = format!("{:#x}", req.anchor.number);
                if let Ok(val) = transport.call("eth_getStorageAt", &[json!(addr_hex), json!(slot_hex), json!(block_hex)], deadline) {
                    let val_str = val.as_str().unwrap_or("0x0");
                    let value = U256::from_str_radix(val_str.trim_start_matches("0x"), 16).unwrap_or(U256::ZERO);
                    fetched_dones.push(PrefetchDone {
                        request: r.clone(),
                        value: feed_state_mirror::PrefetchValue::Storage { value },
                        provenance: feed_state_mirror::ParentState::at(req.anchor),
                    });
                }
            }
            _ => {}
        }
    }

    if !fetched_dones.is_empty() {
        let mut cache_guard = cache.write().unwrap();
        if let Some(latest) = cache_guard.latest_frame().cloned() {
            if latest.anchor == req.anchor {
                let mut updated = latest;
                updated.dones.extend(fetched_dones);
                updated.snapshot.entries.extend(updated.dones.clone());
                let _ = cache_guard.publish(updated);
            }
        }
    }
}
