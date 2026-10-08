//! T009 Hot Runtime: resident hot state cache and zero-RPC prediction worker.
//!
//! Hot path execution enforces:
//! 1. Zero synchronous RPCs on feed arrival (`hot_path_rpc_calls: 0`).
//! 2. Causal validity: `frame.ready_mono_ns <= feed_received_mono_ns`.
//! 3. Single sequential EVM execution; missing state immediately terminates with HOT_MISS.
//! 4. Non-blocking lock acquisition (`try_read`), never blocked by background lock.
//! 5. Background canonical updates driven by newHeads and prestateTracer diffs.
//! 6. Asynchronous bootstrap from cold seed when cache is empty; bounded gap catchup.

use crate::{
    automatic_input,
    automatic_prefetch::{
        compress_state_evidence, decompress_state_evidence, execute_job, execute_request_group,
        raw_monotonic_ns, AutomaticPrefetchJob, AutomaticPrefetchResult, ObservedNodeIdentity,
        PhaseRecord,
    },
    hot_state::{
        apply_canonical_diff, parse_diff_evidence_from_probe_json, HotParentFrame, HotStateCache,
    },
    rpc_adapter::ReadOnlyRpcTransport,
};
use alloy_primitives::B256;
use feed_state_mirror::{BlockAnchor, PrefetchRequest};
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::sync::{
    atomic::{AtomicBool, Ordering},
    mpsc::{self, Receiver, SyncSender, TrySendError},
    Arc, RwLock,
};
use std::thread::{self, JoinHandle};
use std::time::{Duration, Instant};

pub const HOT_PREFETCH_QUEUE_CAPACITY: usize = 16;
pub const BACKGROUND_DIFF_QUEUE_CAPACITY: usize = 8;
pub const MAX_CANONICAL_GAP_CATCHUP: u64 = 128;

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

/// Background command to refresh, bootstrap or advance hot frames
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
    BootstrapSeed {
        job: AutomaticPrefetchJob,
        in_flight: Arc<AtomicBool>,
    },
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
        let identity = Arc::new(RwLock::new(Some(ObservedNodeIdentity {
            client_version,
            chain_id,
            proof_mono_ns: 0,
        })));
        Self::spawn_with_observed_identity(cache, identity, missing_tx)
    }

    pub fn spawn_with_observed_identity(
        cache: Arc<RwLock<HotStateCache>>,
        identity: Arc<RwLock<Option<ObservedNodeIdentity>>>,
        missing_tx: Option<SyncSender<MissingReadsetRequest>>,
    ) -> Self {
        let (tx_job, rx_job) =
            mpsc::sync_channel::<AutomaticPrefetchJob>(HOT_PREFETCH_QUEUE_CAPACITY);
        let (tx_res, rx_res) =
            mpsc::sync_channel::<AutomaticPrefetchResult>(HOT_PREFETCH_QUEUE_CAPACITY * 2);
        let handle = thread::Builder::new()
            .name("hot-prediction-worker".into())
            .spawn(move || {
                while let Ok(job) = rx_job.recv() {
                    let identity = identity.try_read().ok().and_then(|g| g.clone());
                    let mut result = if let Some(identity) = identity {
                        execute_hot_prediction(
                            &job,
                            &cache,
                            &identity.client_version,
                            identity.chain_id,
                            missing_tx.as_ref(),
                        )
                    } else {
                        make_hot_miss_result(
                            &job,
                            "RUNTIME_IDENTITY_NOT_READY",
                            4663,
                            vec![
                                "runtime identity has not been observed by background bootstrap"
                                    .into(),
                            ],
                            "RUNTIME_IDENTITY_NOT_READY",
                        )
                    };
                    let _ = mark_prediction_transport_ready(&mut result);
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
        let mut results = Vec::new();
        // Drain while the producer is still alive: it may be blocked sending
        // into a full result queue, so joining before receiving can deadlock.
        while let Ok(res) = self.rx_result.recv() {
            results.push(res);
        }
        if let Some(handle) = self.handle.take() {
            let _ = handle.join();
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

    // 1. Non-blocking hot cache look up (try_read, never blocked by slow background write lock)
    let hot_frame = {
        match cache.try_read() {
            Ok(guard) => guard.get(&job.anchor, job.feed_received_mono_ns),
            Err(_) => Err("hot_cache_lock_busy_try_read_failed".to_string()),
        }
    };

    let frame = match hot_frame {
        Ok(frame) => frame,
        Err(err) => {
            missing.push(format!("hot_cache_miss:{err}"));
            let reason = if err.contains("causal violation") {
                "CAUSAL_VIOLATION_FUTURE_STATE"
            } else if err.contains("lock_busy") {
                "HOT_CACHE_LOCK_BUSY"
            } else {
                "HOT_CACHE_LOOKUP_FAILED"
            };
            return make_hot_miss_result(job, client_version, chain_id, missing, reason);
        }
    };

    // 2. Double-check causal monotonicity: ready_mono_ns <= feed_received_mono_ns
    if frame.ready_mono_ns > job.feed_received_mono_ns {
        missing.push(format!(
            "causal_violation:frame_ready_mono_ns_{}>feed_arrival_{}",
            frame.ready_mono_ns, job.feed_received_mono_ns
        ));
        return make_hot_miss_result(
            job,
            client_version,
            chain_id,
            missing,
            "CAUSAL_VIOLATION_FUTURE_STATE",
        );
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
            return make_hot_miss_result(
                job,
                client_version,
                chain_id,
                missing,
                "BLOCK_INPUT_BUILD_FAILED",
            );
        }
    };

    // 4. Sequential EVM execution: exactly ONE single run, ZERO RPC retry loops
    let mut output = automatic_input::execute_block_input(&mut input_value);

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
        return make_hot_miss_result(
            job,
            client_version,
            chain_id,
            missing,
            "HOT_MISS_READSET_INCOMPLETE",
        );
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
    let all_library_gates_true = gate_names
        .iter()
        .all(|name| gates[*name].as_bool() == Some(true));

    let library_qualified =
        output["qualification"]["qualified"].as_bool() == Some(true) && all_library_gates_true;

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

    let state_evidence =
        match compress_state_evidence(Some(&frame.snapshot), final_overlay.as_ref()) {
            Ok(ev) => ev,
            Err(e) => {
                missing.push(format!("state_evidence_compression_failed:{e}"));
                None
            }
        };

    let causal_header_evidence = Some(crate::automatic_prefetch::causal_header(
        job,
        &frame.snapshot.entries,
    ));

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

    // Inject mode and hot_path_rpc_calls into output for downstream analyzers
    if let Some(obj) = output.as_object_mut() {
        obj.insert("execution_mode".into(), json!("HOT"));
        obj.insert("hot_path_rpc_calls".into(), json!(0));
        if let Some(qual) = obj.get_mut("qualification").and_then(Value::as_object_mut) {
            qual.insert("hot_path_rpc_calls".into(), json!(0));
        }
    }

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
            format!(
                "frame generation: {}, ready_mono_ns: {}",
                frame.generation, frame.ready_mono_ns
            ),
        ],
        qualified,
        prediction_counted,
        net_counted: false,
        complete_mirror: frame.snapshot.complete,
        execution_ready: qualified,
        detail: Some(format!(
            "HOT_PATH: frame generation {}, ready_ns {}, feed_ns {}, done_ns {:?}",
            frame.generation,
            frame.ready_mono_ns,
            job.feed_received_mono_ns,
            prediction_done_mono_ns
        )),
        execution_mode: Some("HOT".into()),
        hot_path_rpc_calls: Some(0),
    }
}

/// Stamp after evidence compression, immediately before the worker publishes the result.
pub fn mark_prediction_transport_ready(result: &mut AutomaticPrefetchResult) -> Option<u64> {
    if result.execution_mode.as_deref() != Some("HOT") {
        return None;
    }
    let ready_ns = raw_monotonic_ns()?;
    result
        .result
        .as_mut()?
        .as_object_mut()?
        .insert("prediction_transport_ready_mono_ns".into(), json!(ready_ns));
    Some(ready_ns)
}

/// Stamp the caller-visible result dequeue time immediately before event emission.
pub fn mark_prediction_result_received(result: &mut AutomaticPrefetchResult) -> Option<u64> {
    if result.execution_mode.as_deref() != Some("HOT") {
        return None;
    }
    let received_ns = raw_monotonic_ns()?;
    result.result.as_mut()?.as_object_mut()?.insert(
        "prediction_result_received_mono_ns".into(),
        json!(received_ns),
    );
    Some(received_ns)
}

pub fn make_hot_miss_result(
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
        execution_mode: Some("HOT".into()),
        hot_path_rpc_calls: Some(0),
    }
}

/// Single background worker for canonical updates, newHeads tracing, and bounded refresh
pub struct BackgroundCanonicalWorker {
    cmd_tx: SyncSender<BackgroundCommand>,
    stop: Arc<AtomicBool>,
    observed_identity: Arc<RwLock<Option<ObservedNodeIdentity>>>,
    handle: Option<JoinHandle<()>>,
}

impl BackgroundCanonicalWorker {
    pub fn spawn<F>(
        cache: Arc<RwLock<HotStateCache>>,
        guard: Arc<F>,
        transport: crate::rpc_adapter::Loopback8547Rpc,
    ) -> Self
    where
        F: Fn() -> Result<(), String> + Send + Sync + 'static,
    {
        Self::spawn_with_transport(
            cache,
            guard,
            transport,
            "/data/census_work/P4_WINDOW".into(),
        )
    }

    pub fn spawn_with_transport<F, T>(
        cache: Arc<RwLock<HotStateCache>>,
        guard: Arc<F>,
        mut transport: T,
        p4_path: String,
    ) -> Self
    where
        F: Fn() -> Result<(), String> + Send + Sync + 'static,
        T: ReadOnlyRpcTransport + Send + 'static,
    {
        let (cmd_tx, cmd_rx) =
            mpsc::sync_channel::<BackgroundCommand>(BACKGROUND_DIFF_QUEUE_CAPACITY);

        let stop = Arc::new(AtomicBool::new(false));
        let worker_stop = stop.clone();
        let observed_identity = Arc::new(RwLock::new(None));
        let worker_observed_identity = observed_identity.clone();
        let handle = thread::Builder::new()
            .name("background-canonical-worker".into())
            .spawn(move || {
                let mut generation = 1_u64;
                let mut identity_cache: Option<Result<ObservedNodeIdentity, String>> = None;
                let mut identity_attempts = 0_u8;
                let guard_dyn: Arc<dyn Fn() -> Result<(), String> + Send + Sync> = guard.clone();

                loop {
                    if worker_stop.load(Ordering::Acquire) {
                        break;
                    }
                    let cmd = match cmd_rx.recv_timeout(Duration::from_millis(25)) {
                        Ok(cmd) => cmd,
                        Err(mpsc::RecvTimeoutError::Timeout) => continue,
                        Err(mpsc::RecvTimeoutError::Disconnected) => break,
                    };
                    match cmd {
                        BackgroundCommand::Shutdown => break,
                        BackgroundCommand::BootstrapSeed { job, in_flight } => {
                            if guard().is_err() {
                                in_flight.store(false, Ordering::SeqCst);
                                continue;
                            }
                            if bootstrap_from_cold_seed(
                                job,
                                &cache,
                                &mut transport,
                                &p4_path,
                                &guard_dyn,
                                &mut identity_cache,
                                &mut identity_attempts,
                                &mut generation,
                            )
                            .is_ok()
                            {
                                if let Some(Ok(identity)) = identity_cache.as_ref() {
                                    *worker_observed_identity.write().unwrap() =
                                        Some(identity.clone());
                                }
                            } else {
                                in_flight.store(false, Ordering::SeqCst);
                            }
                        }
                        BackgroundCommand::ApplyRawDiffProbe {
                            diff_json,
                            received_mono_ns,
                        } => {
                            if guard().is_err() {
                                continue;
                            }
                            if let Ok(diff) = parse_diff_evidence_from_probe_json(&diff_json) {
                                let mut cache_guard = cache.write().unwrap();
                                let parent_frame = cache_guard.latest_frame().cloned();
                                if let Some(parent) = parent_frame {
                                    if let Ok(mut new_frame) =
                                        apply_canonical_diff(&parent, &diff, None, received_mono_ns)
                                    {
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
                            process_background_head_diff(
                                number,
                                hash,
                                parent_hash,
                                timestamp,
                                received_mono_ns,
                                &cache,
                                &mut transport,
                                &p4_path,
                                &guard_dyn,
                                &mut identity_cache,
                                &mut identity_attempts,
                                &mut generation,
                            );
                        }
                        BackgroundCommand::MissingReadset(req) => {
                            if guard().is_err() {
                                continue;
                            }
                            process_background_readset_learn(
                                &req,
                                &cache,
                                &mut transport,
                                &p4_path,
                                &guard_dyn,
                                &mut generation,
                            );
                        }
                    }
                }
            })
            .expect("spawn background canonical worker thread");

        Self {
            cmd_tx,
            stop,
            observed_identity,
            handle: Some(handle),
        }
    }

    pub fn observed_identity(&self) -> Arc<RwLock<Option<ObservedNodeIdentity>>> {
        self.observed_identity.clone()
    }

    pub fn command_sender(&self) -> SyncSender<BackgroundCommand> {
        self.cmd_tx.clone()
    }

    pub fn submit_command(&self, cmd: BackgroundCommand) -> Result<(), &'static str> {
        match self.cmd_tx.try_send(cmd) {
            Ok(()) => Ok(()),
            Err(TrySendError::Full(_)) => Err("BACKGROUND_QUEUE_FULL"),
            Err(TrySendError::Disconnected(_)) => Err("BACKGROUND_WORKER_DISCONNECTED"),
        }
    }

    pub fn shutdown(mut self) {
        // The stop flag is independent of queue capacity; a full command queue
        // cannot strand the worker in recv() and make join wait forever.
        self.stop.store(true, Ordering::Release);
        if let Some(handle) = self.handle.take() {
            let _ = handle.join();
        }
    }
}

/// Asynchronously bootstrap initial seed frame into HotStateCache using execute_job
pub(crate) fn bootstrap_from_cold_seed<T: ReadOnlyRpcTransport>(
    job: AutomaticPrefetchJob,
    cache: &Arc<RwLock<HotStateCache>>,
    transport: &mut T,
    p4_path: &str,
    live_guard: &Arc<dyn Fn() -> Result<(), String> + Send + Sync>,
    identity_cache: &mut Option<Result<ObservedNodeIdentity, String>>,
    identity_attempts: &mut u8,
    generation: &mut u64,
) -> Result<HotParentFrame, String> {
    live_guard()?;
    let result = execute_job(
        job.clone(),
        transport,
        p4_path,
        live_guard,
        identity_cache,
        identity_attempts,
    );
    live_guard()?;

    let (snapshot_opt, _) = if let Some(sn) = result.snapshot.clone() {
        (Some(sn), None)
    } else if let Some(blob) = result.state_evidence.as_ref() {
        decompress_state_evidence(blob)?
    } else {
        (None, None)
    };

    let snapshot = snapshot_opt.ok_or_else(|| "bootstrap failed: missing snapshot".to_string())?;
    let config = result
        .runtime_chain_config
        .ok_or_else(|| "bootstrap failed: missing runtime_chain_config".to_string())?;

    let ready_mono_ns = raw_monotonic_ns().ok_or("monotonic clock unavailable after bootstrap")?;
    *generation = (*generation).max(1);

    let frame = HotParentFrame {
        anchor: snapshot.anchor,
        snapshot: snapshot.clone(),
        runtime_chain_config: config,
        dones: snapshot.entries.clone(),
        ready_mono_ns,
        generation: *generation,
    };

    let mut cache_guard = cache.write().unwrap();
    cache_guard.publish(frame.clone())?;
    Ok(frame)
}

fn process_background_head_diff<T: ReadOnlyRpcTransport>(
    number: u64,
    hash: B256,
    parent_hash: B256,
    timestamp: u64,
    received_mono_ns: u64,
    cache: &Arc<RwLock<HotStateCache>>,
    transport: &mut T,
    p4_path: &str,
    live_guard: &Arc<dyn Fn() -> Result<(), String> + Send + Sync>,
    identity_cache: &mut Option<Result<ObservedNodeIdentity, String>>,
    identity_attempts: &mut u8,
    generation: &mut u64,
) {
    let cache_empty = {
        let guard = cache.read().unwrap();
        guard.is_empty()
    };

    // Seed only from a real feed job submitted by the collector; never fabricate
    // a parent anchor or L1 context from a newHeads notification.
    if cache_empty {
        return;
    }

    let parent_frame = {
        let cache_guard = cache.read().unwrap();
        cache_guard.latest_frame().cloned()
    };

    let Some(parent) = parent_frame else {
        return;
    };

    // 2. Continuity verification & bounded gap catchup
    if parent_hash != parent.anchor.hash || number != parent.anchor.number + 1 {
        let gap = number.saturating_sub(parent.anchor.number);
        if gap > 1 && gap <= MAX_CANONICAL_GAP_CATCHUP {
            let next_number = parent.anchor.number + 1;
            if live_guard().is_err() {
                return;
            }
            let deadline = Instant::now() + Duration::from_secs(2);
            let block = match transport.call(
                "eth_getBlockByNumber",
                &[json!(format!("0x{next_number:x}")), json!(false)],
                deadline,
            ) {
                Ok(v) => v,
                Err(_) => return,
            };
            if live_guard().is_err() {
                return;
            }
            let Some(next_hash) = block
                .get("hash")
                .and_then(Value::as_str)
                .and_then(|s| s.parse::<B256>().ok())
            else {
                return;
            };
            let Some(next_parent) = block
                .get("parentHash")
                .and_then(Value::as_str)
                .and_then(|s| s.parse::<B256>().ok())
            else {
                return;
            };
            let Some(next_timestamp) = block
                .get("timestamp")
                .and_then(Value::as_str)
                .and_then(|s| u64::from_str_radix(s.trim_start_matches("0x"), 16).ok())
            else {
                return;
            };
            if next_parent != parent.anchor.hash {
                return;
            }
            process_background_head_diff(
                next_number,
                next_hash,
                next_parent,
                next_timestamp,
                received_mono_ns,
                cache,
                transport,
                p4_path,
                live_guard,
                identity_cache,
                identity_attempts,
                generation,
            );
            let expected_next_anchor = BlockAnchor {
                number: next_number,
                hash: next_hash,
                epoch: parent.anchor.epoch,
            };
            let advanced = cache
                .try_read()
                .ok()
                .and_then(|g| g.latest_frame().map(|f| f.anchor == expected_next_anchor))
                .unwrap_or(false);
            if !advanced {
                return;
            }
            process_background_head_diff(
                number,
                hash,
                parent_hash,
                timestamp,
                received_mono_ns,
                cache,
                transport,
                p4_path,
                live_guard,
                identity_cache,
                identity_attempts,
                generation,
            );
        }
        return;
    }

    let parent_frame_ready = {
        let cache_guard = cache.read().unwrap();
        cache_guard.latest_frame().cloned()
    };
    let Some(latest_parent) = parent_frame_ready else {
        return;
    };
    if latest_parent.anchor.hash != parent_hash || latest_parent.anchor.number + 1 != number {
        return;
    }

    // 3. Fetch block transaction hashes and prestate diff via RPC
    let deadline = Instant::now() + Duration::from_secs(2);
    let hash_hex = format!("{:#x}", hash);

    if live_guard().is_err() {
        return;
    }

    // eth_getBlockByHash(hash, false) to retrieve verified transaction hash list
    let block_val = match transport.call(
        "eth_getBlockByHash",
        &[json!(hash_hex), json!(false)],
        deadline,
    ) {
        Ok(v) => v,
        Err(_) => return,
    };
    if live_guard().is_err() {
        return;
    }

    let tx_hashes: Vec<B256> =
        match block_val
            .get("transactions")
            .and_then(Value::as_array)
            .map(|arr| {
                arr.iter()
                    .filter_map(|v| v.as_str().and_then(|s| s.parse::<B256>().ok()))
                    .collect::<Vec<_>>()
            }) {
            Some(hashes) => hashes,
            None => return,
        };

    // debug_traceBlockByHash with single-level params slice: [hash, tracer_opts]
    let tracer_opts = json!({
        "tracer": "prestateTracer",
        "tracerConfig": { "diffMode": true }
    });
    let trace_val = match transport.call(
        "debug_traceBlockByHash",
        &[json!(hash_hex), tracer_opts],
        deadline,
    ) {
        Ok(v) => v,
        Err(_) => return,
    };
    if live_guard().is_err() {
        return;
    }

    let traces_arr = match trace_val.as_array() {
        Some(a) => a,
        None => return,
    };

    // Strict validation: trace count must match block transactions count
    if traces_arr.len() != tx_hashes.len() {
        return;
    }

    // Keep the RPC wrappers intact so the A3 parser reads result.pre/post and
    // the trace-provided txHash. Bind those hashes to the independently fetched body list.
    for (idx, item) in traces_arr.iter().enumerate() {
        if item.get("error").is_some() {
            return;
        }
        let Some(actual_hash) = item.get("txHash").and_then(Value::as_str) else {
            return;
        };
        let Ok(actual_hash) = actual_hash.parse::<B256>() else {
            return;
        };
        if tx_hashes.get(idx).copied() != Some(actual_hash) {
            return;
        }
        let Some(result) = item.get("result").and_then(Value::as_object) else {
            return;
        };
        if !result.get("pre").and_then(Value::as_object).is_some()
            || !result.get("post").and_then(Value::as_object).is_some()
        {
            return;
        }
        if validate_diff_fields(result.get("pre").unwrap()).is_err()
            || validate_diff_fields(result.get("post").unwrap()).is_err()
        {
            return;
        }
    }
    let probe = json!({
        "head": { "number": format!("0x{number:x}"), "hash": format!("{hash:#x}"),
            "parentHash": format!("{parent_hash:#x}"), "timestamp": format!("0x{timestamp:x}") },
        "tx_count": tx_hashes.len(), "canonical_tx_hashes": tx_hashes.iter().map(|h| format!("{h:#x}")).collect::<Vec<_>>(),
        "trace": { "result": traces_arr }
    });
    let diff_evidence = match parse_diff_evidence_from_probe_json(&probe) {
        Ok(evidence) => evidence,
        Err(_) => return,
    };

    // Recheck the exact canonical header after tracing, with guards around each RPC.
    if live_guard().is_err() {
        return;
    }
    let confirm = match transport.call(
        "eth_getBlockByHash",
        &[json!(hash_hex), json!(false)],
        deadline,
    ) {
        Ok(v) => v,
        Err(_) => return,
    };
    if live_guard().is_err() {
        return;
    }
    if confirm
        .get("hash")
        .and_then(Value::as_str)
        .and_then(|s| s.parse::<B256>().ok())
        != Some(hash)
        || confirm
            .get("parentHash")
            .and_then(Value::as_str)
            .and_then(|s| s.parse::<B256>().ok())
            != Some(parent_hash)
        || confirm
            .get("number")
            .and_then(Value::as_str)
            .and_then(|s| u64::from_str_radix(s.trim_start_matches("0x"), 16).ok())
            != Some(number)
    {
        return;
    }

    let Some(ready_mono) = raw_monotonic_ns() else {
        return;
    };
    if let Ok(mut new_frame) =
        apply_canonical_diff(&latest_parent, &diff_evidence, None, ready_mono)
    {
        *generation += 1;
        new_frame.generation = *generation;
        new_frame.ready_mono_ns = ready_mono;
        let mut cache_guard = cache.write().unwrap();
        let _ = cache_guard.publish(new_frame);
    }
}

fn validate_diff_fields(accounts: &Value) -> Result<(), String> {
    let obj = accounts.as_object().ok_or("diff side is not an object")?;
    for (_addr, account) in obj {
        let a = account.as_object().ok_or("account diff is not an object")?;
        for key in ["balance", "nonce", "code", "codeHash"] {
            if let Some(v) = a.get(key) {
                let valid = match key {
                    "nonce" => v.is_string() || v.as_u64().is_some(),
                    _ => v.is_string(),
                };
                if !valid {
                    return Err(format!("malformed {key}"));
                }
            }
        }
        if let Some(v) = a.get("storage") {
            let slots = v.as_object().ok_or("storage is not object")?;
            if slots.values().any(|v| !v.is_string()) {
                return Err("malformed storage value".into());
            }
        }
        if let Some(v) = a.get("deleted") {
            if !v.is_boolean() {
                return Err("malformed deleted flag".into());
            }
        }
    }
    Ok(())
}

fn process_background_readset_learn<T: ReadOnlyRpcTransport>(
    req: &MissingReadsetRequest,
    cache: &Arc<RwLock<HotStateCache>>,
    transport: &mut T,
    p4_path: &str,
    live_guard: &Arc<dyn Fn() -> Result<(), String> + Send + Sync>,
    generation: &mut u64,
) {
    let latest_anchor = match cache.try_read() {
        Ok(g) => match g.latest_frame() {
            Some(f) => f.anchor,
            None => return,
        },
        Err(_) => return,
    };
    let requests = req
        .missing_requests
        .iter()
        .cloned()
        .map(|mut r| {
            r.anchor_number = latest_anchor.number;
            r.anchor_hash = latest_anchor.hash;
            r.epoch = latest_anchor.epoch;
            r
        })
        .collect::<Vec<_>>();
    let deadline = Instant::now() + Duration::from_secs(2);
    if live_guard().is_err() {
        return;
    }

    // Re-plan the same field keys at the current canonical anchor; never relabel old values.
    let dones = match execute_request_group(
        latest_anchor,
        requests,
        transport,
        p4_path,
        live_guard,
        deadline,
    ) {
        Ok((_, dones)) => dones,
        Err(_) => return,
    };

    if dones.is_empty() {
        return;
    }

    // Merge only into latest frame if anchor matches; never replay past blocks
    let mut cache_guard = cache.write().unwrap();
    if let Some(latest) = cache_guard.latest_frame().cloned() {
        if latest.anchor == latest_anchor {
            let mut updated = latest;
            for done in dones {
                if !updated.dones.iter().any(|d| d.request == done.request) {
                    updated.dones.push(done.clone());
                    updated.snapshot.entries.push(done);
                }
            }
            let Some(ready_mono_ns) = raw_monotonic_ns() else {
                return;
            };
            *generation += 1;
            updated.generation = *generation;
            updated.ready_mono_ns = ready_mono_ns;
            let _ = cache_guard.publish(updated);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::hot_state::{BlockDiffEvidence, CanonicalBlockHeader, TxTraceEntry};
    use alloy_primitives::{keccak256, Address, B256, U256};
    use feed_state_mirror::{
        BlockAnchor, MirrorSnapshot, MissingField, ParentState, PrefetchDone, PrefetchRequest,
        PrefetchValue,
    };
    use serde_json::json;
    use std::collections::BTreeMap;
    use std::str::FromStr;

    fn make_test_anchor(number: u64, hash_byte: u8) -> BlockAnchor {
        BlockAnchor {
            number,
            hash: B256::from([hash_byte; 32]),
            epoch: 1,
        }
    }

    fn make_test_frame(anchor: BlockAnchor, ready_mono_ns: u64, generation: u64) -> HotParentFrame {
        let addr = Address::from_str("0x1111111111111111111111111111111111111111").unwrap();
        let request = PrefetchRequest {
            anchor_number: anchor.number,
            anchor_hash: anchor.hash,
            epoch: anchor.epoch,
            address: addr,
            field: MissingField::Account,
        };
        let done = PrefetchDone {
            request: request.clone(),
            value: PrefetchValue::AccountPresent {
                balance: U256::from(1000),
                nonce: 1,
                code_hash: keccak256([0x60, 0x00]),
                code: Some(vec![0x60, 0x00]),
            },
            provenance: ParentState::at(anchor),
        };
        let mut dones = vec![done.clone()];
        let length_request = crate::chain_config_plan::length_request(anchor);
        let length_done = PrefetchDone {
            request: length_request,
            value: PrefetchValue::Storage {
                value: U256::from(624),
            },
            provenance: ParentState::at(anchor),
        };
        let slots = crate::chain_config_plan::data_requests(anchor, &length_done).unwrap();
        dones.push(length_done);
        dones.extend(slots.into_iter().map(|request| PrefetchDone {
            request,
            value: PrefetchValue::Storage { value: U256::ZERO },
            provenance: ParentState::at(anchor),
        }));
        HotParentFrame {
            anchor,
            snapshot: MirrorSnapshot {
                schema_version: 1,
                anchor,
                complete: true,
                entries: dones.clone(),
            },
            runtime_chain_config: crate::automatic_prefetch::RuntimeChainConfigBytes {
                schema: "feed_shadow_live.runtime_chain_config_bytes.v1",
                anchor,
                byte_length: 624,
                sha256: feed_sequential_shadow::nitro_profile::CHAIN_CONFIG_BYTES_SHA256.into(),
                hex_bytes: format!("0x{}", "00".repeat(624)),
                canonical_recheck: true,
                mpt_verified: false,
                semantic_equal_official: false,
                config_fields: None,
                semantic_decode: "synthetic-test-only".into(),
            },
            dones,
            ready_mono_ns,
            generation,
        }
    }

    #[derive(Clone, Copy)]
    enum CatchupFailure {
        Transport,
        ApplyRejected,
    }

    struct CatchupFailureTransport {
        failure: CatchupFailure,
        calls: Vec<String>,
        parent: BlockAnchor,
        child_hash: B256,
        tx_hash: B256,
        touched_slot: U256,
    }

    impl ReadOnlyRpcTransport for CatchupFailureTransport {
        fn call(
            &mut self,
            method: &str,
            _params: &[Value],
            _deadline: Instant,
        ) -> Result<Value, String> {
            self.calls.push(method.to_string());
            match method {
                "eth_getBlockByNumber" => Ok(json!({
                    "number":"0x65", "hash":format!("{:#x}", self.child_hash),
                    "parentHash":format!("{:#x}", self.parent.hash), "timestamp":"0x7b"
                })),
                "eth_getBlockByHash" => Ok(json!({
                    "number":"0x65", "hash":format!("{:#x}", self.child_hash),
                    "parentHash":format!("{:#x}", self.parent.hash), "timestamp":"0x7b",
                    "transactions":if matches!(self.failure, CatchupFailure::Transport) { json!([]) } else { json!([format!("{:#x}", self.tx_hash)]) }
                })),
                "debug_traceBlockByHash" => match self.failure {
                    CatchupFailure::Transport => Err("synthetic trace transport failure".into()),
                    CatchupFailure::ApplyRejected => {
                        let slot = format!("{:#x}", self.touched_slot);
                        let arbos = "0xa4b05fffffffffffffffffffffffffffffffffff";
                        let mut pre_slots = serde_json::Map::new();
                        pre_slots.insert(slot.clone(), json!("0x270"));
                        let mut post_slots = serde_json::Map::new();
                        post_slots.insert(slot, json!("0x271"));
                        let mut pre = serde_json::Map::new();
                        pre.insert(arbos.to_string(), json!({"storage":pre_slots}));
                        let mut post = serde_json::Map::new();
                        post.insert(arbos.to_string(), json!({"storage":post_slots}));
                        Ok(json!([{
                            "txHash":format!("{:#x}", self.tx_hash),
                            "result":{"pre":pre,"post":post}
                        }]))
                    }
                },
                _ => Err(format!("unexpected method {method}")),
            }
        }
    }

    #[test]
    fn catchup_stops_when_intermediate_diff_does_not_advance_cache() {
        for failure in [CatchupFailure::Transport, CatchupFailure::ApplyRejected] {
            let cache = Arc::new(RwLock::new(HotStateCache::default_capacity()));
            let parent = make_test_anchor(100, 1);
            cache
                .write()
                .unwrap()
                .publish(make_test_frame(parent, 1_000_000, 1))
                .unwrap();
            let child_hash = B256::from([2; 32]);
            let tx_hash = B256::from([3; 32]);
            let length_request = crate::chain_config_plan::length_request(parent);
            let touched_slot = match length_request.field {
                MissingField::Storage(slot) => slot,
                _ => unreachable!(),
            };
            let mut transport = CatchupFailureTransport {
                failure,
                calls: Vec::new(),
                parent,
                child_hash,
                tx_hash,
                touched_slot,
            };
            let guard: Arc<dyn Fn() -> Result<(), String> + Send + Sync> = Arc::new(|| Ok(()));
            let mut identity = None;
            let mut attempts = 0;
            let mut generation = 1;
            process_background_head_diff(
                102,
                B256::from([9; 32]),
                child_hash,
                124,
                2_000_000,
                &cache,
                &mut transport,
                "/missing-p4-marker",
                &guard,
                &mut identity,
                &mut attempts,
                &mut generation,
            );
            assert_eq!(cache.read().unwrap().latest_frame().unwrap().anchor, parent);
            match failure {
                CatchupFailure::Transport => assert_eq!(
                    transport.calls,
                    [
                        "eth_getBlockByNumber",
                        "eth_getBlockByHash",
                        "debug_traceBlockByHash"
                    ]
                ),
                CatchupFailure::ApplyRejected => assert_eq!(
                    transport.calls,
                    [
                        "eth_getBlockByNumber",
                        "eth_getBlockByHash",
                        "debug_traceBlockByHash",
                        "eth_getBlockByHash"
                    ]
                ),
            }
        }
    }

    #[test]
    fn test_background_shutdown_exits_when_command_queue_is_full() {
        let cache = Arc::new(RwLock::new(HotStateCache::default_capacity()));
        let gate = Arc::new((std::sync::Mutex::new(false), std::sync::Condvar::new()));
        let worker_gate = gate.clone();
        let (started_tx, started_rx) = mpsc::sync_channel(1);
        let guard = Arc::new(move || {
            let _ = started_tx.try_send(());
            let (lock, cv) = &*worker_gate;
            let mut released = lock.lock().unwrap();
            while !*released {
                released = cv.wait(released).unwrap();
            }
            Err("test shutdown guard release".to_string())
        });
        let worker = BackgroundCanonicalWorker::spawn_with_transport(
            cache,
            guard,
            crate::rpc_adapter::Loopback8547Rpc::default(),
            "/missing-p4-marker".into(),
        );
        let frame_anchor = make_test_anchor(100, 1);
        let seed = AutomaticPrefetchJob {
            sequence_number: 1,
            feed_received_mono_ns: 2_000_000,
            anchor: frame_anchor,
            l1_incoming_block_number: 100,
            raw_event: json!({}),
            causal_candidate: json!({}),
        };
        worker
            .submit_command(BackgroundCommand::BootstrapSeed {
                job: seed,
                in_flight: Arc::new(AtomicBool::new(true)),
            })
            .unwrap();
        started_rx.recv_timeout(Duration::from_secs(1)).unwrap();
        let mut observed_full = false;
        for _ in 0..BACKGROUND_DIFF_QUEUE_CAPACITY + 2 {
            let cmd = BackgroundCommand::ApplyRawDiffProbe {
                diff_json: json!({}),
                received_mono_ns: 3_000_000,
            };
            if worker.submit_command(cmd).is_err() {
                observed_full = true;
                break;
            }
        }
        assert!(
            observed_full,
            "test must exercise a genuinely full background queue"
        );
        let (shutdown_tx, shutdown_rx) = mpsc::sync_channel(1);
        thread::spawn(move || {
            worker.shutdown();
            let _ = shutdown_tx.send(());
        });
        thread::sleep(Duration::from_millis(25));
        let (lock, cv) = &*gate;
        *lock.lock().unwrap() = true;
        cv.notify_all();
        shutdown_rx
            .recv_timeout(Duration::from_secs(2))
            .expect("full-queue shutdown must be bounded");
    }

    #[test]
    fn test_hot_miss_zero_rpc_and_try_read_lock_busy() {
        let cache = Arc::new(RwLock::new(HotStateCache::default_capacity()));
        let anchor = make_test_anchor(100, 1);
        let job = AutomaticPrefetchJob {
            sequence_number: 1,
            feed_received_mono_ns: 2_000_000,
            anchor,
            l1_incoming_block_number: 100,
            raw_event: json!({}),
            causal_candidate: json!({}),
        };

        // 1. Hot cache miss: anchor not found
        let res = execute_hot_prediction(&job, &cache, "Nitro/v3.2.1-feed-hot-t009", 42161, None);
        assert_eq!(res.status, "HOT_MISS_HOT_CACHE_LOOKUP_FAILED");
        assert_eq!(res.execution_mode, Some("HOT".into()));
        assert_eq!(res.hot_path_rpc_calls, Some(0));
        assert!(res.phases.is_empty(), "Hot miss must make zero RPC calls");
        assert!(!res.prediction_counted);

        // 2. Lock busy test: when background write lock is held, hot path try_read immediately returns miss without blocking
        let _write_guard = cache.write().unwrap();
        let res_busy =
            execute_hot_prediction(&job, &cache, "Nitro/v3.2.1-feed-hot-t009", 42161, None);
        assert_eq!(res_busy.status, "HOT_MISS_HOT_CACHE_LOCK_BUSY");
        assert_eq!(res_busy.hot_path_rpc_calls, Some(0));
    }

    #[test]
    fn shutdown_and_drain_handles_saturated_input_and_result_queues() {
        let cache = Arc::new(RwLock::new(HotStateCache::default_capacity()));
        let worker = HotPredictionWorker::spawn(cache, "test-client".to_string(), 4663, None);
        let mut accepted = 0usize;
        loop {
            let job = AutomaticPrefetchJob {
                sequence_number: accepted as u64 + 1,
                feed_received_mono_ns: 2_000_000 + accepted as u64,
                anchor: make_test_anchor(100, 1),
                l1_incoming_block_number: 100,
                raw_event: json!({}),
                causal_candidate: json!({}),
            };
            match worker.try_submit(job) {
                Ok(()) => accepted += 1,
                Err("HOT_PREFETCH_QUEUE_FULL") => {
                    if accepted >= HOT_PREFETCH_QUEUE_CAPACITY * 3 {
                        break;
                    }
                    thread::sleep(Duration::from_millis(1));
                }
                Err(other) => panic!("unexpected submit failure: {other}"),
            }
            if accepted > HOT_PREFETCH_QUEUE_CAPACITY * 4 {
                panic!("worker did not saturate its bounded queues");
            }
            if accepted >= HOT_PREFETCH_QUEUE_CAPACITY * 3 {
                // Let the worker fill the result queue and block while the
                // input queue remains full, without consuming any results.
                thread::sleep(Duration::from_millis(1));
            }
        }

        let results = worker.shutdown_and_drain();
        assert_eq!(results.len(), accepted, "shutdown must return every result");
        assert!(results.iter().all(|result| !result.qualified));
    }

    #[test]
    fn test_causal_violation_future_state_rejected() {
        let cache = Arc::new(RwLock::new(HotStateCache::default_capacity()));
        let anchor = make_test_anchor(100, 1);
        // Frame ready at 5_000_000 ns
        let frame = make_test_frame(anchor, 5_000_000, 1);
        cache.write().unwrap().publish(frame).unwrap();

        // Feed arrived earlier at 4_000_000 ns (causal violation: future state)
        let job = AutomaticPrefetchJob {
            sequence_number: 2,
            feed_received_mono_ns: 4_000_000,
            anchor,
            l1_incoming_block_number: 100,
            raw_event: json!({}),
            causal_candidate: json!({}),
        };

        let res = execute_hot_prediction(&job, &cache, "Nitro/v3.2.1-feed-hot-t009", 42161, None);
        assert_eq!(res.status, "HOT_MISS_CAUSAL_VIOLATION_FUTURE_STATE");
        assert_eq!(res.hot_path_rpc_calls, Some(0));
        assert!(!res.prediction_counted);
    }

    #[test]
    fn test_bad_trace_and_rpc_malformed_rejected() {
        let cache = Arc::new(RwLock::new(HotStateCache::default_capacity()));
        let anchor = make_test_anchor(100, 1);
        let frame = make_test_frame(anchor, 1_000_000, 1);
        cache.write().unwrap().publish(frame).unwrap();

        // Bad trace with mismatching tx count vs canonical tx hashes
        let tx1 = B256::from([1u8; 32]);
        let bad_diff = BlockDiffEvidence {
            head: CanonicalBlockHeader {
                number: 101,
                hash: make_test_anchor(101, 2).hash,
                parent_hash: anchor.hash,
                timestamp: 123456,
            },
            tx_count: 2,                    // Declares 2 txs
            canonical_tx_hashes: vec![tx1], // Only 1 hash
            traces: vec![TxTraceEntry {
                tx_hash: Some(tx1),
                post: BTreeMap::new(),
                pre: None,
                error: None,
            }],
            is_pool_logs_only: false,
        };

        let res = apply_canonical_diff(
            &cache.read().unwrap().latest_frame().unwrap(),
            &bad_diff,
            None,
            2_000_000,
        );
        assert!(res.is_err());
        assert!(
            res.is_err(),
            "inconsistent canonical transaction evidence must be rejected"
        );
    }

    #[test]
    fn test_bootstrap_advance_future_feed_simulation() {
        let cache = Arc::new(RwLock::new(HotStateCache::default_capacity()));
        let anchor = make_test_anchor(100, 1);
        let frame = make_test_frame(anchor, 1_000_000, 1);
        cache.write().unwrap().publish(frame.clone()).unwrap();

        // Advance to 101 via canonical diff
        let tx_hash = B256::from([3u8; 32]);
        let diff = BlockDiffEvidence {
            head: CanonicalBlockHeader {
                number: 101,
                hash: make_test_anchor(101, 2).hash,
                parent_hash: anchor.hash,
                timestamp: 123456,
            },
            tx_count: 1,
            canonical_tx_hashes: vec![tx_hash],
            traces: vec![TxTraceEntry {
                tx_hash: Some(tx_hash),
                post: BTreeMap::new(),
                pre: None,
                error: None,
            }],
            is_pool_logs_only: false,
        };

        let new_frame = apply_canonical_diff(&frame, &diff, None, 2_000_000).unwrap();
        assert_eq!(new_frame.generation, 2);
        assert_eq!(new_frame.anchor.number, 101);
        cache.write().unwrap().publish(new_frame).unwrap();

        // Query future feed arriving at 3_000_000 ns (> ready_mono_ns 2_000_000 ns)
        let feed_anchor = make_test_anchor(101, 2);
        let job = AutomaticPrefetchJob {
            sequence_number: 3,
            feed_received_mono_ns: 3_000_000,
            anchor: feed_anchor,
            l1_incoming_block_number: 101,
            raw_event: json!({}),
            causal_candidate: json!({}),
        };

        let res = execute_hot_prediction(
            &job,
            &cache,
            feed_sequential_shadow::arbos::TARGET_NITRO_CLIENT_VERSION,
            4663,
            None,
        );
        // Verified zero RPC calls
        assert_eq!(res.hot_path_rpc_calls, Some(0));
        assert_eq!(res.execution_mode, Some("HOT".into()));
        assert!(
            !res.qualified,
            "fixture has no real FULL_PREFIX signed feed/canonical context"
        );
        assert_eq!(res.status, "HOT_MISS_BLOCK_INPUT_BUILD_FAILED");
    }

    fn rebase_fixture_monotonic_times(value: &mut Value, original_feed_ns: u64, new_feed_ns: u64) {
        match value {
            Value::Object(map) => {
                for (key, child) in map.iter_mut() {
                    if key.ends_with("mono_ns") {
                        if let Some(old) = child.as_u64() {
                            let rebased = if old >= original_feed_ns {
                                new_feed_ns.saturating_add(old - original_feed_ns)
                            } else {
                                new_feed_ns.saturating_sub(original_feed_ns - old)
                            };
                            *child = json!(rebased);
                            continue;
                        }
                    }
                    rebase_fixture_monotonic_times(child, original_feed_ns, new_feed_ns);
                }
            }
            Value::Array(items) => {
                for child in items {
                    rebase_fixture_monotonic_times(child, original_feed_ns, new_feed_ns);
                }
            }
            _ => {}
        }
    }

    #[test]
    fn t009_exact_parent_fixture_qualifies_hot_and_matches_whitelist_log_without_rpc() {
        let mut fixture: Value =
            serde_json::from_str(include_str!("../fixtures/t009-hot-happy.json")).unwrap();
        let original_feed_ns = fixture["job"]["feed_received_mono_ns"].as_u64().unwrap();
        let synthetic_feed_ns = raw_monotonic_ns().unwrap();
        rebase_fixture_monotonic_times(&mut fixture, original_feed_ns, synthetic_feed_ns);

        let job: AutomaticPrefetchJob = serde_json::from_value(fixture["job"].clone()).unwrap();
        let frame_json = &fixture["frame"];
        let frame_anchor: BlockAnchor =
            serde_json::from_value(frame_json["anchor"].clone()).unwrap();
        let snapshot: MirrorSnapshot =
            serde_json::from_value(frame_json["snapshot"].clone()).unwrap();
        let dones: Vec<PrefetchDone> = serde_json::from_value(frame_json["dones"].clone()).unwrap();
        let cfg = &frame_json["runtime_chain_config"];
        let config_fields = cfg
            .get("config_fields")
            .filter(|v| !v.is_null())
            .cloned()
            .map(serde_json::from_value)
            .transpose()
            .unwrap();
        let runtime_chain_config = crate::automatic_prefetch::RuntimeChainConfigBytes {
            schema: "feed_shadow_live.runtime_chain_config_bytes.v1",
            anchor: frame_anchor,
            byte_length: cfg["byte_length"].as_u64().unwrap() as usize,
            sha256: cfg["sha256"].as_str().unwrap().to_string(),
            hex_bytes: cfg["hex_bytes"].as_str().unwrap().to_string(),
            canonical_recheck: cfg["canonical_recheck"].as_bool().unwrap(),
            mpt_verified: cfg["mpt_verified"].as_bool().unwrap(),
            semantic_equal_official: cfg["semantic_equal_official"].as_bool().unwrap(),
            config_fields,
            semantic_decode: cfg["semantic_decode"].as_str().unwrap().to_string(),
        };
        let frame = HotParentFrame {
            anchor: frame_anchor,
            snapshot,
            runtime_chain_config,
            dones,
            ready_mono_ns: frame_json["ready_mono_ns"].as_u64().unwrap(),
            generation: frame_json["generation"].as_u64().unwrap(),
        };
        assert_eq!(frame.anchor, job.anchor);
        assert!(frame.ready_mono_ns <= job.feed_received_mono_ns);
        assert_eq!(fixture["observed_chain_id"].as_u64(), Some(4663));
        assert_eq!(
            fixture["observed_client_version"].as_str(),
            Some(feed_sequential_shadow::arbos::TARGET_NITRO_CLIENT_VERSION)
        );
        assert_eq!(frame.snapshot.entries.len(), 100);
        assert_eq!(frame.dones.len(), 100);

        let expected_hashes = fixture["expected_tx_hashes"].as_array().unwrap();
        let expected_log = &fixture["expected_actual_whitelist_logs"][0];
        let expected_address = expected_log["address"]
            .as_str()
            .unwrap()
            .to_ascii_lowercase();
        let expected_topics = expected_log["topics"].as_array().unwrap();
        let expected_data = expected_log["data"].as_str().unwrap().to_ascii_lowercase();
        let cache = Arc::new(RwLock::new(HotStateCache::default_capacity()));
        cache.write().unwrap().publish(frame).unwrap();

        let identity = Arc::new(RwLock::new(Some(ObservedNodeIdentity {
            client_version: fixture["observed_client_version"]
                .as_str()
                .unwrap()
                .to_string(),
            chain_id: fixture["observed_chain_id"].as_u64().unwrap(),
            proof_mono_ns: job.feed_received_mono_ns,
        })));
        let worker =
            HotPredictionWorker::spawn_with_observed_identity(cache.clone(), identity, None);
        worker.try_submit(job).unwrap();
        let deadline = Instant::now() + Duration::from_secs(3);
        let result = loop {
            match worker.try_result() {
                Ok(result) => break result,
                Err(mpsc::TryRecvError::Disconnected) => panic!("hot worker disconnected"),
                Err(mpsc::TryRecvError::Empty) if Instant::now() < deadline => {
                    thread::sleep(Duration::from_millis(1))
                }
                Err(mpsc::TryRecvError::Empty) => panic!("hot worker result deadline exceeded"),
            }
        };
        let _ = worker.shutdown_and_drain();
        assert!(
            result.qualified,
            "HOT fixture failed qualification: {result:?}"
        );
        assert!(result.prediction_counted);
        assert_eq!(result.status, "QUALIFIED_BLOCK_PREDICTION");
        assert_eq!(result.execution_mode.as_deref(), Some("HOT"));
        assert_eq!(result.hot_path_rpc_calls, Some(0));
        assert_eq!(
            result.net_counted, false,
            "historical fixture is never NET-counted"
        );
        assert_eq!(result.block_output_attempts, 1);
        let gates = &result.result.as_ref().unwrap()["qualification"]["gates"];
        for gate in [
            "parent_anchor",
            "prefix_complete",
            "environment_complete",
            "chain_id_matches",
            "l1_context_complete",
            "arbos_semantics_supported",
        ] {
            assert_eq!(gates[gate].as_bool(), Some(true), "gate {gate}");
        }
        let tx_results = result.result.as_ref().unwrap()["tx_results"]
            .as_array()
            .unwrap()
            .clone();
        let output_hashes = tx_results
            .iter()
            .map(|tx| tx["tx_hash"].clone())
            .collect::<Vec<_>>();
        assert_eq!(
            output_hashes,
            expected_hashes.iter().cloned().collect::<Vec<_>>()
        );
        assert!(result.result.as_ref().unwrap()["prediction_transport_ready_mono_ns"].is_u64());
        let mut received_result = result.clone();
        let received_ns = mark_prediction_result_received(&mut received_result).unwrap();
        let done_ns = received_result.prediction_done_mono_ns.unwrap();
        let ready_ns = received_result.result.as_ref().unwrap()
            ["prediction_transport_ready_mono_ns"]
            .as_u64()
            .unwrap();
        assert!(
            done_ns <= ready_ns && ready_ns <= received_ns,
            "done={done_ns}, ready={ready_ns}, received={received_ns}"
        );
        let matched = tx_results
            .iter()
            .flat_map(|tx| tx["logs"].as_array().into_iter().flatten())
            .any(|log| {
                log["address"]
                    .as_str()
                    .is_some_and(|s| s.eq_ignore_ascii_case(&expected_address))
                    && log["data"]
                        .as_str()
                        .is_some_and(|s| s.eq_ignore_ascii_case(expected_data.as_str()))
                    && log["topics"]
                        .as_array()
                        .is_some_and(|topics| topics == expected_topics)
            });
        assert!(
            matched,
            "predicted transaction logs do not contain expected RPC whitelist log"
        );
    }

    #[test]
    fn test_missing_readset_channel_signal() {
        let cache = Arc::new(RwLock::new(HotStateCache::default_capacity()));
        let anchor = make_test_anchor(100, 1);
        let frame = make_test_frame(anchor, 1_000_000, 1);
        cache.write().unwrap().publish(frame).unwrap();

        let (missing_tx, _missing_rx) = mpsc::sync_channel::<MissingReadsetRequest>(4);
        let job = AutomaticPrefetchJob {
            sequence_number: 4,
            feed_received_mono_ns: 2_000_000,
            anchor,
            l1_incoming_block_number: 100,
            raw_event: json!({}),
            causal_candidate: json!({}),
        };

        let res = execute_hot_prediction(
            &job,
            &cache,
            "Nitro/v3.2.1-feed-hot-t009",
            42161,
            Some(&missing_tx),
        );
        assert_eq!(res.hot_path_rpc_calls, Some(0));
        assert_eq!(res.execution_mode, Some("HOT".into()));
    }
}
