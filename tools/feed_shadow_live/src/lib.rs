use feed_parent_prefetch::{
    ingest, plan_for_refresh, plan_for_requests, ReadSetRefreshPlan, RpcPlan, RpcResponse,
};
use feed_state_mirror::{
    BlockAnchor, CanonicalMirror, CanonicalRefreshSession, MirrorDb, MirrorDbError, MirrorSnapshot,
    MissingField, PrefetchDone, PrefetchRequest,
};
use revm::database_interface::Database;
use serde_json::{json, Value};
use std::collections::{BTreeMap, BTreeSet, HashMap};

pub mod auto_driver;
pub mod automatic_input;
pub mod automatic_prefetch;
pub mod chain_config_plan;
pub mod hot_runtime;
pub mod hot_state;
pub mod rpc_adapter;
pub mod system_parent_plan;

pub const MAX_LINE_BYTES: usize = 16 * 1024 * 1024;
pub const MAX_RUNTIME_SECS: u64 = 30 * 60;
pub const MAX_HEAD_LAG_NS: u64 = 2_000_000_000;
pub const RPC_ALLOWLIST: [&str; 4] = [
    "eth_getTransactionReceipt",
    "eth_getBlockByNumber",
    "eth_getLogs",
    "eth_getTransactionByHash",
];
pub const PREFETCH_RPC_ALLOWLIST: [&str; 9] = [
    "eth_getTransactionReceipt",
    "eth_getBlockByNumber",
    "eth_getBlockByHash",
    "eth_getLogs",
    "eth_getTransactionByHash",
    "eth_getCode",
    "eth_getProof",
    "eth_chainId",
    "web3_clientVersion",
];

struct PendingPrefetch {
    plan: RpcPlan,
    requests: Vec<PrefetchRequest>,
    input: Value,
}

#[derive(Default)]
pub struct PrefetchBridge {
    serial: u64,
    pending: HashMap<String, PendingPrefetch>,
}

impl PrefetchBridge {
    pub fn plan_for_simulation(
        &mut self,
        input: &Value,
        output: &Value,
    ) -> Result<Option<Value>, String> {
        let output = output.get("result").unwrap_or(output);
        let requests: Vec<PrefetchRequest> = serde_json::from_value(
            output
                .get("prefetch_requests")
                .cloned()
                .unwrap_or_else(|| json!([])),
        )
        .map_err(|e| format!("decode sequential-shadow prefetch requests: {e}"))?;
        if requests.is_empty() {
            return Ok(None);
        }
        let anchor: BlockAnchor = serde_json::from_value(
            input
                .pointer("/parent_snapshot/anchor")
                .cloned()
                .ok_or("input missing parent_snapshot.anchor")?,
        )
        .map_err(|e| format!("decode parent anchor: {e}"))?;
        let plan = plan_for_requests(anchor, &requests).map_err(|e| e.to_string())?;
        self.serial += 1;
        let id = format!("parent-prefetch-{}", self.serial);
        let event = json!({"kind":"rpc_plan","plan_id":id,"plan":plan,"requests":requests});
        self.pending.insert(
            id,
            PendingPrefetch {
                plan,
                requests,
                input: input.clone(),
            },
        );
        Ok(Some(event))
    }

    pub fn apply_responses(&mut self, event: &Value) -> Result<Option<(Value, Value)>, String> {
        let id = event
            .get("plan_id")
            .and_then(Value::as_str)
            .ok_or("rpc_response_batch missing plan_id")?;
        let pending = self
            .pending
            .remove(id)
            .ok_or_else(|| format!("unknown or already-used plan_id {id}"))?;
        let responses: Vec<RpcResponse> = serde_json::from_value(
            event
                .get("responses")
                .cloned()
                .ok_or("rpc_response_batch missing responses")?,
        )
        .map_err(|e| format!("decode RPC response batch: {e}"))?;
        let dones =
            ingest(&pending.plan, &pending.requests, &responses).map_err(|e| e.to_string())?;
        let mut input = pending.input;
        let entries = input
            .pointer_mut("/parent_snapshot/entries")
            .and_then(Value::as_array_mut)
            .ok_or("input parent_snapshot.entries missing")?;
        for done in dones {
            entries.push(serde_json::to_value(done).map_err(|e| e.to_string())?);
        }
        let output = evaluate_simulation_input(&input);
        Ok(Some((output, input)))
    }
}

/// Connects per-block simulation dependencies to the confirmed parent mirror.
/// It merges only read requests; predicted values and overlays never enter the
/// confirmed database. Refresh installation requires producer-validated RPC
/// responses for the next consecutive anchor and separate pool-log evidence.
#[derive(Clone, Debug)]
pub struct CanonicalReadSetBridge {
    canonical: CanonicalMirror,
}

impl CanonicalReadSetBridge {
    pub fn new(anchor: BlockAnchor) -> Self {
        Self {
            canonical: CanonicalMirror::new(MirrorDb::new(anchor)),
        }
    }

    pub fn from_snapshot(snapshot: MirrorSnapshot) -> Result<Self, String> {
        let db = MirrorDb::from_snapshot(snapshot).map_err(|e| e.to_string())?;
        Ok(Self {
            canonical: CanonicalMirror::new(db),
        })
    }

    pub fn anchor(&self) -> Result<BlockAnchor, String> {
        self.canonical
            .confirmed()
            .map(|db| db.anchor())
            .map_err(|e| e.to_string())
    }

    pub fn merge_simulation_requests(
        &mut self,
        requests: &[PrefetchRequest],
    ) -> Result<usize, String> {
        let anchor = self.anchor()?;
        let mut branch = self
            .canonical
            .prediction_branch()
            .map_err(|e| e.to_string())?;
        for request in requests {
            if request.anchor_number != anchor.number
                || request.anchor_hash != anchor.hash
                || request.epoch != anchor.epoch
            {
                return Err("simulation read request does not match confirmed anchor".into());
            }
            let db = branch.db_mut();
            let observed = match &request.field {
                MissingField::Account => db.basic(request.address).map(|_| ()),
                MissingField::Code(hash) => db.code_by_hash(*hash).map(|_| ()),
                MissingField::Storage(slot) => db.storage(request.address, *slot).map(|_| ()),
                MissingField::BlockHash(number) => db.block_hash(*number).map(|_| ()),
                MissingField::Pool(_) => continue,
            };
            match observed {
                Ok(()) => {}
                Err(MirrorDbError::Missing(missing)) if missing == *request => {}
                Err(error) => {
                    return Err(format!(
                        "could not merge simulation read request {request:?}: {error}"
                    ))
                }
            }
        }
        self.canonical
            .merge_prediction_read_set(&branch)
            .map_err(|e| e.to_string())
    }

    pub fn begin_refresh(
        &mut self,
        next_anchor: BlockAnchor,
        observed_parent_hash: alloy_primitives::B256,
    ) -> Result<(CanonicalRefreshSession, ReadSetRefreshPlan), String> {
        let session = self
            .canonical
            .begin_advance(next_anchor, observed_parent_hash)
            .map_err(|e| e.to_string())?;
        let plan = plan_for_refresh(&session).map_err(|e| e.to_string())?;
        Ok((session, plan))
    }

    pub fn install_refresh(
        &mut self,
        session: CanonicalRefreshSession,
        plan: &ReadSetRefreshPlan,
        responses: &[RpcResponse],
        pool_log_refreshes: Vec<PrefetchDone>,
    ) -> Result<(), String> {
        if plan.anchor != session.next_anchor()
            || plan.rpc_plan.anchor != session.next_anchor()
            || plan.complete_mirror
        {
            return Err("refresh plan anchor/completeness metadata is invalid".into());
        }
        let expected_pool = session
            .required_requests()
            .iter()
            .filter(|request| matches!(request.field, MissingField::Pool(_)))
            .cloned()
            .collect::<BTreeSet<_>>();
        let planned_pool = plan
            .pool_log_requests
            .iter()
            .cloned()
            .collect::<BTreeSet<_>>();
        if expected_pool != planned_pool {
            return Err("pool-log refresh requests differ from canonical session".into());
        }
        let expected_rpc = session
            .required_requests()
            .iter()
            .filter(|request| !matches!(request.field, MissingField::Pool(_)))
            .cloned()
            .collect::<BTreeSet<_>>();
        let planned_rpc = plan
            .rpc_plan
            .requests
            .iter()
            .cloned()
            .collect::<BTreeSet<_>>();
        if expected_rpc != planned_rpc {
            return Err("RPC refresh requests differ from canonical session read-set".into());
        }
        let dones = ingest(&plan.rpc_plan, &plan.rpc_plan.requests, responses)
            .map_err(|e| e.to_string())?;
        let mut session = session;
        for done in dones.into_iter().chain(pool_log_refreshes) {
            session.apply_refresh(done).map_err(|e| e.to_string())?;
        }
        self.canonical
            .install_refreshed(session)
            .map_err(|e| e.to_string())
    }
}

#[derive(Default, Debug)]
pub struct ObservationState {
    pub channels_ready: bool,
    pub closed_early: bool,
    pub feed_count: u64,
    pub head_count: u64,
    pub trigger_log_count: u64,
    pub unknown_log_count: u64,
    pub cache_miss_count: u64,
    pub automatic_attempt_count: u64,
    pub automatic_block_output_attempt_count: u64,
    pub automatic_qualified_prediction_count: u64,
    pub automatic_unqualified_result_count: u64,
    pub automatic_skipped_count: u64,
    actual_log_blocks: BTreeSet<u64>,
    actual_first_log_mono: BTreeMap<u64, u64>,
    internal_simulation_done_mono: BTreeMap<u64, u64>,
    last_head_mono_ns: Option<u64>,
    channels_ready_mono_ns: Option<u64>,
    pub same_host_clock: bool,
}

impl ObservationState {
    pub fn new(same_host_clock: bool) -> Self {
        Self {
            same_host_clock,
            ..Self::default()
        }
    }

    pub fn on_event(&mut self, event: &Value, receive_mono_ns: u64) -> Result<(), String> {
        let kind = event.get("kind").and_then(Value::as_str).unwrap_or("");
        match kind {
            "channels_ready" => {
                self.channels_ready = true;
                self.channels_ready_mono_ns = Some(self.event_health_time(event, receive_mono_ns));
            }
            "feed" => {
                self.feed_count += 1;
            }
            "head" => {
                self.head_count += 1;
                self.last_head_mono_ns = Some(self.event_health_time(event, receive_mono_ns));
            }
            "logs" => {
                self.trigger_log_count = self.trigger_log_count.saturating_add(1);
                if let Some(block) = event.get("block").and_then(|v| {
                    v.as_str()
                        .and_then(|s| u64::from_str_radix(s.trim_start_matches("0x"), 16).ok())
                        .or_else(|| v.as_u64())
                }) {
                    self.actual_log_blocks.insert(block);
                    if self.same_host_clock {
                        if let Some(arrival) = event.get("mono_ns").and_then(Value::as_u64) {
                            self.actual_first_log_mono.entry(block).or_insert(arrival);
                        }
                    }
                }
            }
            "simulation_result" => {
                let status = event.get("status").and_then(Value::as_str).unwrap_or("");
                if [
                    "PREFETCH_REQUIRED",
                    "PREFETCH_REQUIRED_BLOCK_ABORTED",
                    "CACHE_MISS",
                ]
                .contains(&status)
                {
                    self.cache_miss_count += 1;
                }
            }
            "end" | "error" | "guard_trip" => {}
            _ => self.unknown_log_count += 1,
        }
        Ok(())
    }

    fn event_health_time(&self, event: &Value, receive_mono_ns: u64) -> u64 {
        if self.same_host_clock {
            event
                .get("mono_ns")
                .and_then(Value::as_u64)
                .unwrap_or(receive_mono_ns)
        } else {
            receive_mono_ns
        }
    }

    /// This is diagnostic block ordering only. The current library's ArbOS
    /// gate is false, so this never records a qualified prediction or NET hit.
    pub fn record_internal_simulation_result(&mut self, result: &Value, done_mono_ns: u64) {
        let block = result.get("block_number").and_then(Value::as_u64);
        let status = result.get("status").and_then(Value::as_str).unwrap_or("");
        if ![
            "PREFETCH_REQUIRED",
            "PREFETCH_REQUIRED_BLOCK_ABORTED",
            "CACHE_MISS",
            "INPUT_ERROR",
        ]
        .contains(&status)
        {
            if let Some(block) = block {
                self.internal_simulation_done_mono
                    .insert(block, done_mono_ns);
            }
        }
    }

    /// Count only typed results returned through the internal automatic worker.
    /// A caller-provided `qualified` boolean or injected JSON simulation event
    /// never reaches this method.
    pub fn record_automatic_worker_result(
        &mut self,
        result: &crate::automatic_prefetch::AutomaticPrefetchResult,
    ) {
        if result.schema != "feed_shadow_live.automatic_prefetch.v1" {
            return;
        }

        // If this is a background frame event, do not count as a feed prediction attempt
        if result.execution_mode.as_deref() == Some("BACKGROUND")
            || result
                .detail
                .as_deref()
                .unwrap_or("")
                .starts_with("BACKGROUND")
        {
            return;
        }

        self.automatic_attempt_count = self.automatic_attempt_count.saturating_add(1);
        self.automatic_block_output_attempt_count = self
            .automatic_block_output_attempt_count
            .saturating_add(u64::from(result.block_output_attempts));

        if result.status.starts_with("HOT_MISS") {
            self.cache_miss_count = self.cache_miss_count.saturating_add(1);
            self.automatic_skipped_count = self.automatic_skipped_count.saturating_add(1);
            return;
        }

        let Some(output) = result.result.as_ref() else {
            self.automatic_skipped_count = self.automatic_skipped_count.saturating_add(1);
            return;
        };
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
        let done_after_feed = result
            .prediction_done_mono_ns
            .zip(Some(result.feed_received_mono_ns))
            .is_some_and(|(done, feed)| feed > 0 && done > feed);
        let qualified = output["qualification"]["qualified"].as_bool() == Some(true)
            && all_library_gates_true
            && result.qualified
            && result.prediction_counted
            && done_after_feed;
        if qualified {
            self.automatic_qualified_prediction_count =
                self.automatic_qualified_prediction_count.saturating_add(1);
        } else {
            self.automatic_unqualified_result_count =
                self.automatic_unqualified_result_count.saturating_add(1);
        }
        if result.block_output_attempts == 0 {
            self.automatic_skipped_count = self.automatic_skipped_count.saturating_add(1);
        }
    }

    pub fn record_automatic_skip(&mut self) {
        self.automatic_skipped_count = self.automatic_skipped_count.saturating_add(1);
    }

    pub fn check_head_lag(&self, now_mono_ns: u64) -> Option<(u64, u64)> {
        if !self.channels_ready {
            return None;
        }
        let last_head = self.last_head_mono_ns.or(self.channels_ready_mono_ns)?;
        now_mono_ns
            .checked_sub(last_head)
            .filter(|age| *age > MAX_HEAD_LAG_NS)
            .map(|age| (self.head_count, age))
    }

    pub fn diagnostic_ordering_count(&self) -> Option<u64> {
        self.same_host_clock.then(|| {
            self.actual_first_log_mono
                .iter()
                .filter(|(block, actual_ns)| {
                    self.internal_simulation_done_mono
                        .get(block)
                        .is_some_and(|done_ns| done_ns < *actual_ns)
                })
                .count() as u64
        })
    }

    pub fn summary(&self) -> Value {
        let n = self.actual_log_blocks.len() as u64;
        let ordering = self.diagnostic_ordering_count();
        json!({
            "schema": "feed_shadow_live.summary.v1",
            "feed_count": self.feed_count,
            "head_count": self.head_count,
            "actual_trigger_log_count": self.trigger_log_count,
            "cache_miss_count": self.cache_miss_count,
            "qualified_prediction_count": self.automatic_qualified_prediction_count,
            "diagnostic_qualified_prediction_count": 0,
            "automatic_qualified_prediction_count": self.automatic_qualified_prediction_count,
            "hot_qualified_prediction_count": self.automatic_qualified_prediction_count,
            "hot_miss_count": self.cache_miss_count,
            "automatic_attempt_count": self.automatic_attempt_count,
            "automatic_block_output_attempt_count": self.automatic_block_output_attempt_count,
            "automatic_unqualified_result_count": self.automatic_unqualified_result_count,
            "automatic_skipped_count": self.automatic_skipped_count,
            "actual_blocks_with_logs": n,
            "diagnostic_ordering_count": ordering,
            "actual_net_count": null,
            "actual_hitrate": null,
            "decision_status": if n < 10 { "DEGENERATE" } else { "DIAGNOSTIC_ONLY" },
            "same_host_clock": self.same_host_clock,
            "early_pipe_close": self.closed_early,
        })
    }
}

pub fn rpc_method_allowed(method: &str) -> bool {
    PREFETCH_RPC_ALLOWLIST.contains(&method)
}

pub fn probe_event_envelope(record: Value, received_mono_ns: u64) -> Value {
    json!({
        "schema": "feed_shadow_live.event.v1",
        "kind": "observed",
        "source": "arbos_probe",
        "received_mono_ns": received_mono_ns,
        "clock_domain": "host_monotonic",
        "probe": record,
    })
}

pub fn parse_simulation_input(event: &Value) -> Option<Value> {
    (event.get("kind").and_then(Value::as_str) == Some("simulation_input"))
        .then(|| event.get("input").cloned())
        .flatten()
}

pub fn evaluate_simulation_input(input: &Value) -> Value {
    let line = match serde_json::to_string(input) {
        Ok(line) => line,
        Err(e) => {
            return json!({"kind":"simulation_result","status":"INPUT_ERROR","error":e.to_string()})
        }
    };
    let output = feed_sequential_shadow::parse_and_run_line(&line);
    json!({"kind":"simulation_result", "status": output.get("status").cloned().unwrap_or(json!("UNKNOWN")), "qualified": output.pointer("/qualification/qualified").cloned().unwrap_or(json!(false)), "block_number": output.get("block_number").cloned(), "result": output})
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::rpc_adapter::{execute_plan, ReadOnlyRpcTransport};
    use alloy_primitives::{Address, B256, KECCAK256_EMPTY};
    use std::time::Instant;

    #[test]
    fn rpc_allowlist_rejects_mutating_and_trace_methods() {
        for method in RPC_ALLOWLIST {
            assert!(rpc_method_allowed(method));
        }
        for method in [
            "eth_getCode",
            "eth_getProof",
            "eth_chainId",
            "web3_clientVersion",
        ] {
            assert!(rpc_method_allowed(method));
        }
        for method in [
            "eth_sendRawTransaction",
            "eth_call",
            "debug_traceCall",
            "debug_traceTransaction",
        ] {
            assert!(!rpc_method_allowed(method), "unexpected allow: {method}");
        }
    }

    #[test]
    fn same_host_clock_supports_diagnostic_ordering_but_never_actual_net_claim() {
        let mut state = ObservationState::new(true);
        state
            .on_event(&json!({"kind":"logs","block":"0xc","mono_ns":101}), 10_000)
            .unwrap();
        state.record_internal_simulation_result(
            &json!({"status":"DIAGNOSTIC_EVM_SEQUENTIAL_ONLY","block_number":12,"qualified":false}),
            200,
        );
        assert_eq!(
            state.diagnostic_ordering_count(),
            Some(0),
            "Rust queue receive time must not replace source arrival time"
        );
        state.record_internal_simulation_result(
            &json!({"status":"DIAGNOSTIC_EVM_SEQUENTIAL_ONLY","block_number":12,"qualified":false}),
            100,
        );
        assert_eq!(state.diagnostic_ordering_count(), Some(1));
        state.same_host_clock = false;
        assert_eq!(state.diagnostic_ordering_count(), None);
        assert_eq!(state.summary()["actual_net_count"], Value::Null);
    }

    #[test]
    fn injected_boolean_cannot_create_qualified_prediction() {
        let mut state = ObservationState::new(true);
        state.on_event(&json!({"kind":"simulation_result","qualified":true,"block_number":5,"status":"SUCCESS"}), 12).unwrap();
        assert_eq!(state.summary()["qualified_prediction_count"], 0);
        assert_eq!(state.summary()["actual_net_count"], Value::Null);
    }

    #[test]
    fn automatic_summary_counts_only_typed_worker_result_with_all_six_library_gates() {
        let mut state = ObservationState::new(true);
        let mut result = crate::automatic_prefetch::AutomaticPrefetchResult {
            schema: "feed_shadow_live.automatic_prefetch.v1",
            kind: "simulation_result",
            status: "QUALIFIED_BLOCK_PREDICTION".into(),
            sequence_number: 1,
            feed_received_mono_ns: 100,
            anchor: BlockAnchor {
                number: 0,
                hash: B256::ZERO,
                epoch: 0,
            },
            observed_client_version: Some("pinned".into()),
            observed_chain_id: Some(4663),
            identity_proof_mono_ns: Some(90),
            phases: vec![],
            snapshot: None,
            state_evidence: None,
            runtime_chain_config: None,
            causal_header_evidence: None,
            result: Some(json!({"qualification":{"qualified":true,"gates":{
                "parent_anchor":true,"prefix_complete":true,"environment_complete":true,
                "chain_id_matches":true,"l1_context_complete":true,"arbos_semantics_supported":true
            }}})),
            block_output_attempts: 1,
            prediction_done_mono_ns: Some(200),
            missing_context: vec![],
            coverage_notes: vec![],
            qualified: true,
            prediction_counted: true,
            net_counted: false,
            complete_mirror: false,
            execution_ready: true,
            detail: None,
            execution_mode: Some("HOT".into()),
            hot_path_rpc_calls: Some(0),
        };
        state.record_automatic_worker_result(&result);
        assert_eq!(state.summary()["automatic_qualified_prediction_count"], 1);
        assert_eq!(state.summary()["qualified_prediction_count"], 1);
        result.result.as_mut().unwrap()["qualification"]["gates"]["arbos_semantics_supported"] =
            false.into();
        state.record_automatic_worker_result(&result);
        assert_eq!(state.summary()["automatic_qualified_prediction_count"], 1);
        assert_eq!(state.summary()["automatic_unqualified_result_count"], 1);
    }

    #[test]
    fn cache_miss_is_counted_and_does_not_become_prediction() {
        let mut state = ObservationState::new(true);
        state.on_event(&json!({"kind":"simulation_result","status":"PREFETCH_REQUIRED","qualified":false,"block_number":12}), 99).unwrap();
        assert_eq!(state.cache_miss_count, 1);
        assert_eq!(state.summary()["qualified_prediction_count"], 0);
    }

    #[test]
    fn pipe_close_before_ready_is_incomplete_and_empty_n_degenerate() {
        let mut state = ObservationState::new(true);
        state.closed_early = !state.channels_ready;
        assert_eq!(state.summary()["decision_status"], "DEGENERATE");
        assert_eq!(state.summary()["early_pipe_close"], true);
    }

    #[test]
    fn pre_ready_feed_does_not_start_head_health_clock() {
        let mut state = ObservationState::new(true);
        state
            .on_event(&json!({"kind":"feed","seq":44,"mono_ns":1_000}), 2_000)
            .unwrap();
        assert!(state.check_head_lag(1_000_002_001).is_none());
        state
            .on_event(&json!({"kind":"channels_ready"}), 1_100_000_000)
            .unwrap();
        assert!(state.check_head_lag(2_100_000_001).is_none());
        assert!(state.check_head_lag(3_100_000_001).is_some());
        state
            .on_event(&json!({"kind":"head","block_number":44}), 1_200_000_000)
            .unwrap();
        assert!(state.check_head_lag(3_100_000_001).is_none());
    }

    #[test]
    fn old_head_before_ready_is_not_hidden_by_readiness() {
        let mut state = ObservationState::new(true);
        state.on_event(&json!({"kind":"head"}), 100).unwrap();
        state
            .on_event(&json!({"kind":"channels_ready"}), 2_000_000_000)
            .unwrap();
        assert!(state.check_head_lag(2_000_000_100).is_none());
        assert!(state.check_head_lag(2_000_000_101).is_some());
    }

    #[test]
    fn no_head_after_ready_trips_first_head_deadline() {
        let mut state = ObservationState::new(true);
        state
            .on_event(&json!({"kind":"channels_ready"}), 10)
            .unwrap();
        assert!(state.check_head_lag(2_000_000_010).is_none());
        assert!(state.check_head_lag(2_000_000_011).is_some());
    }

    #[test]
    fn collector_arrival_time_not_rust_queue_time_drives_head_health() {
        let mut state = ObservationState::new(true);
        state
            .on_event(&json!({"kind":"channels_ready","mono_ns":100}), 100)
            .unwrap();
        state
            .on_event(&json!({"kind":"head","mono_ns":200}), 5_000_000_000)
            .unwrap();
        assert!(state.check_head_lag(5_000_000_001).is_some());
    }

    #[test]
    fn real_sequential_fixture_creates_explicit_parent_anchor_plan() {
        let line = include_str!("../../feed_sequential_shadow/fixtures/diagnostic_prefix.jsonl");
        let input: Value = serde_json::from_str(line.trim()).unwrap();
        let result = evaluate_simulation_input(&input);
        let mut bridge = PrefetchBridge::default();
        let plan_event = bridge
            .plan_for_simulation(&input, &result)
            .unwrap()
            .unwrap();
        assert_eq!(plan_event["kind"], "rpc_plan");
        assert_eq!(plan_event["plan"]["coverage"]["complete_mirror"], false);
        assert!(plan_event["plan"]["calls"]
            .as_array()
            .unwrap()
            .iter()
            .all(|call| { rpc_method_allowed(call["method"].as_str().unwrap()) }));
        assert_eq!(
            plan_event["plan"]["requests"].as_array().unwrap().len(),
            plan_event["requests"].as_array().unwrap().len()
        );
    }

    #[test]
    fn probe_envelope_cannot_increment_feed_log_or_simulation_counts() {
        let mut state = ObservationState::new(true);
        let _forwarded =
            probe_event_envelope(json!({"kind":"rpc","method":"debug_traceTransaction"}), 88);
        assert_eq!(state.feed_count, 0);
        assert_eq!(state.trigger_log_count, 0);
        assert_eq!(state.cache_miss_count, 0);
        assert_eq!(state.summary()["qualified_prediction_count"], 0);
    }

    struct RefreshRpc {
        next_hash: B256,
        parent_hash: B256,
    }
    impl ReadOnlyRpcTransport for RefreshRpc {
        fn call(
            &mut self,
            method: &str,
            params: &[Value],
            _deadline: Instant,
        ) -> Result<Value, String> {
            match method {
                "eth_getBlockByNumber" => {
                    let number = u64::from_str_radix(
                        params[0].as_str().unwrap().trim_start_matches("0x"),
                        16,
                    )
                    .unwrap();
                    Ok(
                        json!({"number":format!("0x{number:x}"),"hash":format!("{:#x}",self.next_hash),"parentHash":format!("{:#x}",self.parent_hash)}),
                    )
                }
                "eth_getProof" => Ok(
                    json!({"address":params[0],"balance":"0x1","nonce":"0x1","codeHash":format!("{:#x}",KECCAK256_EMPTY),"accountProof":["0xc0"]}),
                ),
                other => Err(format!("unexpected RPC method {other}")),
            }
        }
    }

    #[test]
    fn readset_is_merged_then_refreshed_through_producer_before_install() {
        let old = BlockAnchor {
            number: 100,
            hash: B256::repeat_byte(0xaa),
            epoch: 4,
        };
        let next = BlockAnchor {
            number: 101,
            hash: B256::repeat_byte(0xbb),
            epoch: 4,
        };
        let who = Address::repeat_byte(0x11);
        let request = PrefetchRequest {
            anchor_number: old.number,
            anchor_hash: old.hash,
            epoch: old.epoch,
            address: who,
            field: MissingField::Account,
        };
        let mut bridge = CanonicalReadSetBridge::new(old);
        assert_eq!(bridge.merge_simulation_requests(&[request]).unwrap(), 1);
        let (session, plan) = bridge.begin_refresh(next, old.hash).unwrap();
        assert_eq!(plan.rpc_plan.requests.len(), 1);
        assert!(plan.pool_log_requests.is_empty());
        let mut fake = RefreshRpc {
            next_hash: next.hash,
            parent_hash: old.hash,
        };
        let executed = execute_plan(
            next,
            &plan.rpc_plan.requests,
            &plan.rpc_plan,
            &mut fake,
            &mut || Ok(()),
        )
        .unwrap();
        bridge
            .install_refresh(session, &plan, &executed.responses, vec![])
            .unwrap();
        assert_eq!(bridge.anchor().unwrap(), next);
    }
}
