//! Order path: Pipeline order -> adapter -> Submitter (Gate -> sign -> journal -> send), with T_int stamps.
//!
//! Everything here runs on the hot thread EXCEPT `spawn_gas_price_refresher` (aux thread, the only place that
//! performs RPC for gas). The hot thread never writes files (diag goes through the MPMC ring) and never does RPC.

use crate::diag_writer::{AuxDiagWriter, EngineDiagRecord};
use crate::live_rpc::{LiveRpc, LiveRpcConfig};
use crate::order_adapter::{order_to_submit_input, AdapterInput, AdapterRefusal, OrderAdapterConfig, PlanRefusalObservation};
use crate::pool_whitelist::PoolWhitelist;
use hdrhistogram::Histogram;
use rh_ctl::gate::Gate;
use rh_ctl::types::{OutcomeResult, TokenDelta};
use rh_plan::LivePlanConfig;
use rh_replay::rpc::RpcClient;
use rh_submit::{SubmitError, Submitter};
use serde_json::{json, Value};
use std::collections::{BTreeMap, HashMap, HashSet, VecDeque};
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::mpsc::Sender as StdSender;
use std::sync::Arc;
use std::thread::JoinHandle;
use std::time::{Duration, SystemTime};

pub struct AuxOutcomeJob {
    pub order_id: String,
    pub tx_hash: String,
    pub cur_head: u64,
    pub receipt_status: u64,
    pub outcome_result: OutcomeResult,
    pub gas_spent: u128,
    pub token_deltas: Vec<TokenDelta>,
    pub outcome_delay: Duration,
    pub needs_polling: bool,
    pub worst_case_wei: u128,
}

impl AuxOutcomeJob {
    #[allow(clippy::too_many_arguments)]
    pub fn direct(
        order_id: String,
        tx_hash: String,
        cur_head: u64,
        receipt_status: u64,
        outcome_result: OutcomeResult,
        gas_spent: u128,
        token_deltas: Vec<TokenDelta>,
        outcome_delay: Duration,
    ) -> Self {
        Self {
            order_id,
            tx_hash,
            cur_head,
            receipt_status,
            outcome_result,
            gas_spent,
            token_deltas,
            outcome_delay,
            needs_polling: false,
            worst_case_wei: gas_spent,
        }
    }

    pub fn poll(
        order_id: String,
        tx_hash: String,
        cur_head: u64,
        worst_case_wei: u128,
    ) -> Self {
        Self {
            order_id,
            tx_hash,
            cur_head,
            receipt_status: 0,
            outcome_result: OutcomeResult::Success,
            gas_spent: 0,
            token_deltas: Vec::new(),
            outcome_delay: Duration::ZERO,
            needs_polling: true,
            worst_case_wei,
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum AckWait {
    /// The outcome_ack arrived (no longer pending).
    Acked,
    /// The gate halted while waiting.
    Halted,
    /// The engine is stopping.
    Stopped,
    /// No ack within `timeout`.
    TimedOut,
}

/// Waits for the Python bridge's `outcome_ack` (the next order is gated on it). Pure function of its conditions so
/// the loop logic is testable without a Gate; the aux outcome worker calls it with the Gate's real predicates.
pub fn wait_outcome_ack(
    pending: impl Fn() -> bool,
    halted: impl Fn() -> bool,
    stop: &AtomicBool,
    timeout: Duration,
    poll: Duration,
) -> AckWait {
    let start = std::time::Instant::now();
    loop {
        if stop.load(Ordering::Relaxed) {
            return AckWait::Stopped;
        }
        if halted() {
            return AckWait::Halted;
        }
        if !pending() {
            return AckWait::Acked;
        }
        if start.elapsed() >= timeout {
            return AckWait::TimedOut;
        }
        std::thread::sleep(poll);
    }
}

/// Python `GAS_PRICE_TTL_S = 2.0` (live_runner.py): a cached `eth_gasPrice` older than this is not used.
pub const GAS_PRICE_TTL_MS: u64 = 2000;

/// Lock-free cache of the latest `eth_gasPrice`, refreshed by the aux thread. The hot thread only loads atomics.
#[derive(Default)]
pub struct GasPriceCache {
    price_wei: AtomicU64,
    updated_mono_ns: AtomicU64,
}

impl GasPriceCache {
    pub fn set(&self, price_wei: u64) {
        self.price_wei.store(price_wei, Ordering::Release);
        self.updated_mono_ns
            .store(rh_hotpath::clock::mono_ns().max(1), Ordering::Release);
    }
    /// `None` when never set, zero, or older than `max_age_ms` (fail closed: the hot thread never does a sync RPC).
    pub fn get_fresh(&self, max_age_ms: u64) -> Option<u128> {
        let upd = self.updated_mono_ns.load(Ordering::Acquire);
        if upd == 0 {
            return None;
        }
        let age_ns = rh_hotpath::clock::mono_ns().saturating_sub(upd);
        let p = self.price_wei.load(Ordering::Acquire);
        if p == 0 || age_ns > max_age_ms.saturating_mul(1_000_000) {
            return None;
        }
        Some(p as u128)
    }
}

/// Aux thread: refreshes the gas price cache through RPC every `period`.
pub fn spawn_gas_price_refresher(
    cfg: LiveRpcConfig,
    cache: Arc<GasPriceCache>,
    stop: Arc<AtomicBool>,
    period: Duration,
) -> std::io::Result<JoinHandle<()>> {
    std::thread::Builder::new()
        .name("gas-price-refresher".to_string())
        .spawn(move || {
            let mut rpc = match LiveRpc::new(cfg) {
                Ok(r) => r,
                Err(_) => return,
            };
            while !stop.load(Ordering::Relaxed) {
                if let Ok((Some(hex), _)) = rpc.call_raw("eth_gasPrice", &[]) {
                    let clean = hex.strip_prefix("0x").unwrap_or(&hex);
                    if let Ok(v) = u64::from_str_radix(clean, 16) {
                        cache.set(v);
                    }
                }
                let t0 = std::time::Instant::now();
                while t0.elapsed() < period && !stop.load(Ordering::Relaxed) {
                    std::thread::sleep(Duration::from_millis(20));
                }
            }
        })
}

/// Lock-free cache of the latest on-chain nonce, refreshed by the aux nonce poller thread.
/// The hot thread only loads atomics.
pub struct NonceCache {
    nonce: AtomicU64,
    updated_mono_ns: AtomicU64,
}

impl Default for NonceCache {
    fn default() -> Self {
        Self {
            nonce: AtomicU64::new(0),
            updated_mono_ns: AtomicU64::new(0),
        }
    }
}

impl NonceCache {
    pub fn new() -> Self {
        Self::default()
    }

    pub fn set(&self, nonce: u64) {
        self.nonce.store(nonce, Ordering::Release);
        self.updated_mono_ns
            .store(rh_hotpath::clock::mono_ns().max(1), Ordering::Release);
    }

    pub fn last_updated_mono_ns(&self) -> u64 {
        self.updated_mono_ns.load(Ordering::Acquire)
    }

    /// `None` when never set or older than `max_age_ms` (e.g. 10s = 10_000ms).
    pub fn get_fresh(&self, max_age_ms: u64) -> Option<u64> {
        let upd = self.updated_mono_ns.load(Ordering::Acquire);
        if upd == 0 {
            return None;
        }
        let age_ns = rh_hotpath::clock::mono_ns().saturating_sub(upd);
        if age_ns > max_age_ms.saturating_mul(1_000_000) {
            return None;
        }
        Some(self.nonce.load(Ordering::Acquire))
    }
}

/// Aux thread: continuously polls `eth_getTransactionCount` for the signer address through RPC every `period`.
pub fn spawn_nonce_poller(
    cfg: LiveRpcConfig,
    address: String,
    cache: Arc<NonceCache>,
    stop: Arc<AtomicBool>,
    period: Duration,
) -> std::io::Result<JoinHandle<()>> {
    std::thread::Builder::new()
        .name("nonce-poller".to_string())
        .spawn(move || {
            let mut rpc = match LiveRpc::new(cfg) {
                Ok(r) => r,
                Err(_) => return,
            };
            while !stop.load(Ordering::Relaxed) {
                if let Ok((Some(hex), _)) = rpc.call_raw(
                    "eth_getTransactionCount",
                    &[serde_json::json!(address), serde_json::json!("pending")],
                ) {
                    let clean = hex.strip_prefix("0x").unwrap_or(&hex);
                    if let Ok(v) = u64::from_str_radix(clean, 16) {
                        cache.set(v);
                    }
                }
                let t0 = std::time::Instant::now();
                while t0.elapsed() < period && !stop.load(Ordering::Relaxed) {
                    std::thread::sleep(Duration::from_millis(20));
                }
            }
        })
}

/// Bounded `tx_hash -> feed arrival (mono ns)` map for the feed-arrival -> order-built segment.
pub struct FeedArrivals {
    map: HashMap<[u8; 32], u64>,
    fifo: VecDeque<[u8; 32]>,
    cap: usize,
}

impl FeedArrivals {
    pub fn new(cap: usize) -> Self {
        Self {
            map: HashMap::with_capacity(cap),
            fifo: VecDeque::with_capacity(cap),
            cap: cap.max(1),
        }
    }
    pub fn note(&mut self, tx_hash: [u8; 32], recv_ns: u64) {
        if self.map.insert(tx_hash, recv_ns).is_none() {
            self.fifo.push_back(tx_hash);
            if self.fifo.len() > self.cap {
                if let Some(old) = self.fifo.pop_front() {
                    self.map.remove(&old);
                }
            }
        }
    }
    pub fn get(&self, tx_hash: &[u8; 32]) -> Option<u64> {
        self.map.get(tx_hash).copied()
    }
    pub fn len(&self) -> usize {
        self.map.len()
    }
    pub fn is_empty(&self) -> bool {
        self.map.is_empty()
    }
}

fn hist() -> Histogram<u64> {
    Histogram::<u64>::new(3).expect("hist")
}

/// DEGENERATE (n < 30) distributions are labelled and must not be used for a verdict.
pub fn summarize_hist(h: &Histogram<u64>) -> Value {
    let n = h.len();
    if n < 30 {
        json!({
            "n": n,
            "status": "DEGENERATE",
            "p50_ns": if n > 0 { Some(h.value_at_quantile(0.50)) } else { None },
            "p90_ns": if n > 0 { Some(h.value_at_quantile(0.90)) } else { None },
            "p99_ns": if n > 0 { Some(h.value_at_quantile(0.99)) } else { None },
            "max_ns": if n > 0 { Some(h.max()) } else { None },
        })
    } else {
        json!({
            "n": n,
            "status": "OK",
            "p50_ns": h.value_at_quantile(0.50),
            "p90_ns": h.value_at_quantile(0.90),
            "p99_ns": h.value_at_quantile(0.99),
            "max_ns": h.max(),
        })
    }
}

/// T_int segment histograms (ns). Stamps: log recv, pipeline done, plan built, signed, journal durable,
/// send_raw returned. `signed` / `journal_durable` are reconstructed from `SubmitTiming` (rh_submit exposes
/// durations, not absolute stamps); the reconstruction error against the measured end is tracked in `residual`.
pub struct Metrics {
    pub t_int: Histogram<u64>,
    pub recv_to_pipeline: Histogram<u64>,
    pub pipeline_to_plan: Histogram<u64>,
    pub plan_to_signed: Histogram<u64>,
    pub signed_to_journal: Histogram<u64>,
    pub journal_to_send: Histogram<u64>,
    pub feed_to_order_built: Histogram<u64>,
    pub order_built_to_send: Histogram<u64>,
    pub residual_abs_max_ns: u64,
    pub residual_n: u64,
    pub residual_sum_abs_ns: u128,
    pub orders_seen: u64,
    pub orders_sent: u64,
    pub orders_refused_by_mode: u64,
    pub orders_refused: u64,
    pub refused_in_flight: u64,
    pub refusal_counts: BTreeMap<String, u64>,
    pub orders_with_feed_stamp: u64,
}

impl Default for Metrics {
    fn default() -> Self {
        Self {
            t_int: hist(),
            recv_to_pipeline: hist(),
            pipeline_to_plan: hist(),
            plan_to_signed: hist(),
            signed_to_journal: hist(),
            journal_to_send: hist(),
            feed_to_order_built: hist(),
            order_built_to_send: hist(),
            residual_abs_max_ns: 0,
            residual_n: 0,
            residual_sum_abs_ns: 0,
            orders_seen: 0,
            orders_sent: 0,
            orders_refused_by_mode: 0,
            orders_refused: 0,
            refused_in_flight: 0,
            refusal_counts: BTreeMap::new(),
            orders_with_feed_stamp: 0,
        }
    }
}

impl Metrics {
    fn rec(h: &mut Histogram<u64>, v: u64) {
        let _ = h.record(v.max(1));
    }

    pub fn segments_json(&self) -> Value {
        let mean_abs = if self.residual_n > 0 {
            Some((self.residual_sum_abs_ns / self.residual_n as u128) as u64)
        } else {
            None
        };
        json!({
            "recv_to_pipeline_done": summarize_hist(&self.recv_to_pipeline),
            "pipeline_done_to_plan_built": summarize_hist(&self.pipeline_to_plan),
            "plan_built_to_signed": summarize_hist(&self.plan_to_signed),
            "signed_to_journal_durable": summarize_hist(&self.signed_to_journal),
            "journal_durable_to_send_returned": summarize_hist(&self.journal_to_send),
            "order_built_to_send_returned": summarize_hist(&self.order_built_to_send),
            "feed_arrival_to_order_built": summarize_hist(&self.feed_to_order_built),
            "stamp_reconstruction_residual": {
                "n": self.residual_n,
                "mean_abs_ns": mean_abs,
                "max_abs_ns": self.residual_abs_max_ns,
                "note": "signed/journal_durable stamps are reconstructed from rh_submit SubmitTiming durations; residual = measured send_raw-returned stamp minus reconstructed one"
            },
        })
    }
}

#[derive(Debug, Clone, PartialEq)]
pub enum OrderResult {
    Sent { order_id: String, tx_hash: String },
    RefusedByMode { order_id: String },
    /// Refused by the adapter (before the chain) or by the chain (Gate / signer / plan).
    Refused { code: String, detail: String },
    Error(String),
}

pub struct OrderStamps {
    pub t_log_recv: u64,
    pub t_pipeline_done: u64,
    /// `ReplaySignal.order_built_ns` (mono) if available.
    pub t_order_built: u64,
    pub t_feed_arrival: Option<u64>,
    /// Wall time (unix s) when the triggering log was received.
    pub detected_at_utc: f64,
    /// Exact canonical owner identity carried to the source commit fence for split-scan dispatch.
    pub owner_source_epoch: Option<u64>,
    pub owner_source_hash: Option<[u8; 32]>,
}

pub struct OrderPath {
    pub gate: Arc<Gate>,
    pub submitter: Submitter,
    pub whitelist: Option<PoolWhitelist>,
    pub adapter_cfg: OrderAdapterConfig,
    pub plan_cfg: Arc<LivePlanConfig>,
    pub plan_cfg_json: Value,
    pub diag: Arc<AuxDiagWriter>,
    pub gas: Arc<GasPriceCache>,
    pub gas_max_age_ms: u64,
    pub aux_tx: StdSender<AuxOutcomeJob>,
    pub synthetic_outcome_delay: Duration,
    pub nonce_cache: Option<Arc<NonceCache>>,
    pub is_live_mode: bool,
    pub source_fence_required: bool,
    pub metrics: Metrics,
    seen_ids: HashSet<String>,
    /// TEST-MOCK ONLY: what was signed and handed to the sender, for comparison with the mock sequencer's receipt.
    #[cfg(feature = "test-mock")]
    pub sent_records: Vec<Value>,
}

impl OrderPath {
    #[allow(clippy::too_many_arguments)]
    pub fn new(
        gate: Arc<Gate>,
        submitter: Submitter,
        whitelist: Option<PoolWhitelist>,
        adapter_cfg: OrderAdapterConfig,
        plan_cfg: Arc<LivePlanConfig>,
        plan_cfg_json: Value,
        diag: Arc<AuxDiagWriter>,
        gas: Arc<GasPriceCache>,
        gas_max_age_ms: u64,
        aux_tx: StdSender<AuxOutcomeJob>,
        synthetic_outcome_delay: Duration,
    ) -> Self {
        Self {
            gate,
            submitter,
            whitelist,
            adapter_cfg,
            plan_cfg,
            plan_cfg_json,
            diag,
            gas,
            gas_max_age_ms,
            aux_tx,
            synthetic_outcome_delay,
            nonce_cache: None,
            is_live_mode: false,
            source_fence_required: false,
            metrics: Metrics::default(),
            seen_ids: HashSet::new(),
            #[cfg(feature = "test-mock")]
            sent_records: Vec::new(),
        }
    }

    /// Attaches the shared NonceCache and declares whether live mode guards apply.
    pub fn with_nonce_cache(mut self, cache: Option<Arc<NonceCache>>, is_live_mode: bool) -> Self {
        self.nonce_cache = cache;
        self.is_live_mode = is_live_mode;
        self
    }

    pub fn with_source_fence_required(mut self, required: bool) -> Self {
        self.source_fence_required = required;
        self
    }

    /// TEST-MOCK ONLY (compile-time absent otherwise): delivers a SYNTHETIC `Success` receipt (status 1, gas 100000)
    /// to the aux outcome worker so mock-live e2e can exercise the outcome / ack path. Live builds use the real
    /// receipt poller and never fabricate outcomes.
    #[cfg(feature = "test-mock")]
    fn send_synthetic_mock_success_receipt(&self, order_id: &str, tx_hash: &str, head: u64) {
        let _ = self.aux_tx.send(AuxOutcomeJob::direct(
            order_id.to_string(),
            tx_hash.to_string(),
            head,
            1,
            OutcomeResult::Success,
            100_000,
            Vec::new(),
            self.synthetic_outcome_delay,
        ));
    }

    fn refuse(&mut self, order_id: &str, code: &str, detail: String) -> OrderResult {
        self.metrics.orders_refused += 1;
        *self.metrics.refusal_counts.entry(code.to_string()).or_insert(0) += 1;
        self.diag
            .emit(EngineDiagRecord::new_signal(code, order_id, 1));
        OrderResult::Refused {
            code: code.to_string(),
            detail,
        }
    }

    fn refuse_with_plan_obs(&mut self, order_id: &str, code: &str, detail: String, obs: PlanRefusalObservation) -> OrderResult {
        self.metrics.orders_refused += 1;
        *self.metrics.refusal_counts.entry(code.to_string()).or_insert(0) += 1;
        self.diag.emit(EngineDiagRecord::new_plan_refusal(
            code, order_id, obs.reject_code_id, obs.expected_net_usd, obs.min_profit_raw,
            obs.gas_cost_usd, obs.excess_bps, obs.missing_reason_id,
        ));
        OrderResult::Refused { code: code.to_string(), detail }
    }

    /// Processes one Pipeline order. Never blocks on IO other than the journal `fdatasync` + sequencer write
    /// inside `Submitter::submit_order` (D1 whitelist).
    pub fn handle_order(&mut self, order: &Value, st: &OrderStamps, head: u64) -> OrderResult {
        self.metrics.orders_seen += 1;
        let now_wall = SystemTime::now()
            .duration_since(SystemTime::UNIX_EPOCH)
            .map(|d| d.as_secs_f64())
            .unwrap_or(0.0);
        let tmp_id = order
            .get("order_id")
            .and_then(|v| v.as_str())
            .unwrap_or("pre-adapter")
            .to_string();

        if self.is_live_mode {
            let Some(ref nc) = self.nonce_cache else {
                return self.refuse(
                    &tmp_id,
                    "nonce_poller_missing",
                    "live mode requires active nonce poller attached".to_string(),
                );
            };
            if nc.get_fresh(10_000).is_none() {
                return self.refuse(
                    &tmp_id,
                    "nonce_poller_stale",
                    "nonce poller data is uninitialized or stale (> 10s)".to_string(),
                );
            }
        }

        let Some(gas_price) = self.gas.get_fresh(self.gas_max_age_ms) else {
            return self.refuse(
                &tmp_id,
                "gas_price_unavail",
                "no fresh eth_gasPrice in cache (hot thread never does a sync RPC)".to_string(),
            );
        };

        if !self.gate.head_is_fresh() {
            return self.refuse(&tmp_id, "head_stale", "node head is stale or websocket is down".to_string());
        }

        let source_fence = if self.is_live_mode && self.source_fence_required {
            let (Some(owner_epoch), Some(owner_hash)) = (st.owner_source_epoch, st.owner_source_hash) else {
                return self.refuse(&tmp_id, "source_fence_missing", "split-scan dispatch lacks owner epoch/hash".to_string());
            };
            match rh_hotpath::node::node_source_fence(head, owner_epoch, owner_hash) {
                Ok(fence) => Some(fence),
                Err(reason) => return self.refuse(&tmp_id, "source_advanced", reason.to_string()),
            }
        } else {
            None
        };
        if self.is_live_mode && !self.source_fence_required
            && (rh_hotpath::node::node_source_invalid() || rh_hotpath::node::latest_node_head() > head)
        {
            return self.refuse(&tmp_id, "source_advanced", "node source advanced past candidate".to_string());
        }

        let nonce = self.gate.local_nonce();
        let inp = AdapterInput {
            order,
            detected_at_utc: st.detected_at_utc,
            now_wall,
            head,
            gas_price_wei: gas_price,
            nonce,
        };
        let sub_input = match order_to_submit_input(&inp, self.whitelist.as_ref(), &self.adapter_cfg, &self.plan_cfg, &self.plan_cfg_json)
        {
            Ok(s) => s,

            Err(AdapterRefusal { code, detail, plan_obs: Some(obs) }) => return self.refuse_with_plan_obs(&tmp_id, code, detail, *obs),

            Err(AdapterRefusal { code, detail, plan_obs: None }) => return self.refuse(&tmp_id, code, detail),
        };
        let order_id = sub_input.order_id();
        if !self.seen_ids.insert(order_id.clone()) {
            return self.refuse(&order_id, "duplicate", "order id already processed".to_string());
        }
        if self.seen_ids.len() > 100_000 {
            self.seen_ids.clear();
            self.seen_ids.insert(order_id.clone());
        }
        let t_plan_built = rh_hotpath::clock::mono_ns();

        let res = match source_fence {
            Some(fence) => self.submitter.submit_order_with_source_fence(&sub_input, fence),
            None => self.submitter.submit_order(&sub_input),
        };
        let t_end = rh_hotpath::clock::mono_ns();

        match res {
            Ok(outcome) => {
                let tm = &outcome.timing;
                let t_gate_done = t_plan_built + tm.plan_ns + tm.gate_reserve_ns;
                // feed arrival -> order built is independent of what the chain did with the order
                if let Some(fa) = st.t_feed_arrival {
                    if st.t_order_built >= fa {
                        self.metrics.orders_with_feed_stamp += 1;
                        Metrics::rec(&mut self.metrics.feed_to_order_built, st.t_order_built - fa);
                    }
                }
                let rec_status;
                if outcome.refused_by_mode {
                    self.metrics.orders_refused_by_mode += 1;
                    rec_status = 2u8;
                    self.diag.emit(EngineDiagRecord::new_order_timing(
                        &order_id,
                        rec_status,
                        st.t_log_recv,
                        st.t_pipeline_done,
                        t_plan_built,
                        0,
                        0,
                        t_end,
                        st.t_feed_arrival.unwrap_or(0),
                    ));
                    let m = &mut self.metrics;
                    Metrics::rec(&mut m.recv_to_pipeline, st.t_pipeline_done.saturating_sub(st.t_log_recv));
                    Metrics::rec(&mut m.pipeline_to_plan, t_plan_built.saturating_sub(st.t_pipeline_done));
                    let _ = t_gate_done;
                    return OrderResult::RefusedByMode { order_id };
                }

                let t_signed = t_gate_done + tm.sign_ns;
                let t_journal_durable = t_signed + tm.commit_fdatasync_ns;
                let t_send_recon = t_journal_durable + tm.send_raw_ns;
                let t_send_returned = t_end;
                rec_status = 1;
                self.diag.emit(EngineDiagRecord::new_order_timing(
                    &order_id,
                    rec_status,
                    st.t_log_recv,
                    st.t_pipeline_done,
                    t_plan_built,
                    t_signed,
                    t_journal_durable,
                    t_send_returned,
                    st.t_feed_arrival.unwrap_or(0),
                ));
                {
                    let m = &mut self.metrics;
                    m.orders_sent += 1;
                    Metrics::rec(&mut m.recv_to_pipeline, st.t_pipeline_done.saturating_sub(st.t_log_recv));
                    Metrics::rec(&mut m.pipeline_to_plan, t_plan_built.saturating_sub(st.t_pipeline_done));
                    Metrics::rec(&mut m.plan_to_signed, t_signed.saturating_sub(t_plan_built));
                    Metrics::rec(&mut m.signed_to_journal, t_journal_durable.saturating_sub(t_signed));
                    Metrics::rec(&mut m.journal_to_send, t_send_returned.saturating_sub(t_journal_durable));
                    Metrics::rec(&mut m.t_int, t_send_returned.saturating_sub(st.t_log_recv));
                    if st.t_order_built > 0 {
                        Metrics::rec(&mut m.order_built_to_send, t_send_returned.saturating_sub(st.t_order_built));
                    }
                    let resid = (t_send_returned as i128 - t_send_recon as i128).unsigned_abs() as u64;
                    m.residual_n += 1;
                    m.residual_sum_abs_ns += resid as u128;
                    m.residual_abs_max_ns = m.residual_abs_max_ns.max(resid);
                }
                #[cfg(feature = "test-mock")]
                self.sent_records.push(json!({
                    "order_id": outcome.order_id,
                    "tx_hash": outcome.tx_hash,
                    "raw_tx_hex": hex::encode(&outcome.raw_tx_bytes),
                    "request_hex": hex::encode(&outcome.request_bytes),
                }));
                #[cfg(feature = "test-mock")]
                self.send_synthetic_mock_success_receipt(&outcome.order_id, &outcome.tx_hash, head);
                #[cfg(not(feature = "test-mock"))]
                {
                    let _ = self.aux_tx.send(AuxOutcomeJob::poll(
                        outcome.order_id.clone(),
                        outcome.tx_hash.clone(),
                        head,
                        sub_input.worst_case_wei(),
                    ));
                }
                OrderResult::Sent {
                    order_id: outcome.order_id,
                    tx_hash: outcome.tx_hash,
                }
            }
            Err(SubmitError::GateRefused(r)) => {
                self.metrics.orders_refused += 1;
                if r.reason == rh_ctl::error::RefusalReason::InFlightFull
                    || r.reason == rh_ctl::error::RefusalReason::PreviousOutcomeAckPending
                {
                    self.metrics.refused_in_flight += 1;
                }
                let code = format!("gate_{:?}", r.reason);
                *self.metrics.refusal_counts.entry(code.clone()).or_insert(0) += 1;
                self.diag
                    .emit(EngineDiagRecord::new_signal("refused_gate", &order_id, r.reason as u64));
                OrderResult::Refused {
                    code,
                    detail: format!("{:?}", r),
                }
            }
            Err(e @ SubmitError::PreSendWindowExpired { .. }) => {
                // N5: refused strictly before commit; nothing journaled, nothing sent.
                self.refuse(&order_id, "pre_send_window_expired", format!("{e}"))
            }
            Err(e) => {
                self.metrics.orders_refused += 1;
                let code = match &e {
                    SubmitError::PlanError { code, .. } => format!("submit_plan_{code}"),
                    SubmitError::GateRefused(r) => format!("gate_{:?}", r.reason),
                    SubmitError::SignRefused(r) => format!("sign_{:?}", r.0),
                    SubmitError::GateCommitError(c) => format!("submit_gate_commit_{:?}", c),
                    SubmitError::SendError(s) => format!("submit_send_{:?}", s),
                    SubmitError::Halted(h) => format!("submit_halted_{h}"),
                    SubmitError::TestBypassesCompiled => "submit_test_bypasses_compiled".to_string(),
                    SubmitError::BackdoorBuildNotOffline(_) => "submit_backdoor".to_string(),
                    SubmitError::TxHashMismatch { .. } => "submit_tx_hash_mismatch".to_string(),
                    SubmitError::InvalidInput(i) => format!("submit_invalid_input_{i}"),
                    SubmitError::Ctl(c) => format!("submit_ctl_{:?}", c),
                    SubmitError::PreSendWindowExpired { .. } => "pre_send_window_expired".to_string(),
                    SubmitError::NoSignerInMode { mode } => format!("submit_no_signer_{mode:?}"),
                };
                *self.metrics.refusal_counts.entry(code.clone()).or_insert(0) += 1;
                self.diag.emit(EngineDiagRecord::new_signal(&code, &order_id, 1));
                OrderResult::Error(format!("{:?}", e))
            }
        }
    }
}

#[cfg(test)]
mod head_prebuild_tests {
    use super::{GasPriceCache, OrderPath, OrderResult, OrderStamps};
    use rh_ctl::clock::{MockBlockClock, MockClock};
    use rh_ctl::events::EventsLogger;
    use rh_ctl::flock::StateFlock;
    use rh_ctl::gate::{Gate, GateConfig};
    use rh_ctl::journal::PresendJournal;
    use rh_ctl::kill_file::KillFileChecker;
    use rh_ctl::tracker::OutcomeTracker;
    use rh_plan::LivePlanConfig;
    use rh_submit::{SubmitMode, Submitter};
    use serde_json::json;
    use std::sync::Arc;
    use std::os::unix::fs::PermissionsExt;
    use std::time::Duration;

    #[test]
    fn orderflow_prebuild_head_matrix_counts_head_stale_reason() {
        let tmp = tempfile::tempdir().unwrap();
        std::fs::set_permissions(tmp.path(), std::fs::Permissions::from_mode(0o700)).unwrap();
        let clock = Arc::new(MockClock::new(1_700_000_000_000));
        let block_clock = Arc::new(MockBlockClock::new(1000));
        let state_file = tmp.path().join("state.json");
        let journal = Arc::new(PresendJournal::open(&tmp.path().join("journal.bin")).unwrap());
        let events = Arc::new(EventsLogger::open(&tmp.path().join("events.jsonl")).unwrap());
        let gate = Arc::new(Gate::new(
            clock,
            GateConfig {
                mode: "refuse".into(), armed: false, cli_confirmed: false,
                max_quote_lag_blocks: 10, max_head_age_ms: 300, initial_nonce: 0,
                executor: "0x0000000000000000000000000000000000000001".into(),
                require_nonce_snapshot: false, nonce_ahead_grace_ns: 0,
                poller_stale_bound_ns: 0, poller_continuous_stale_halt_ns: 0,
            },
            StateFlock::acquire(&state_file),
            KillFileChecker::new(tmp.path().join("LIVE_STOP")),
            journal,
            events,
            Arc::new(OutcomeTracker::new()),
        ).with_block_clock(block_clock.clone()));
        let submitter = Submitter::new_unsigned(gate.clone(), None, block_clock.clone(), SubmitMode::Refuse).unwrap();
        let diag_dir = tmp.path().join("diag");
        let diag = Arc::new(crate::diag_writer::AuxDiagWriter::spawn(&diag_dir, &tmp.path().join("journal-dir"), 1, 64).unwrap());
        let gas = Arc::new(GasPriceCache::default());
        gas.set(1_000_000_000);
        let (aux_tx, _aux_rx) = std::sync::mpsc::channel();
        let mut path = OrderPath::new(gate, submitter, None, Default::default(), Arc::new(LivePlanConfig::default()), json!({}), diag, gas, 2_000, aux_tx, Duration::ZERO);
        let stamps = OrderStamps { t_log_recv: 1, t_pipeline_done: 1, t_order_built: 1, t_feed_arrival: None, detected_at_utc: 1_700_000_000.0, owner_source_epoch: None, owner_source_hash: None };

        for (id, age_ms, ws_up) in [("down", Some(0), false), ("never", None, true), ("old", Some(301), true)] {
            block_clock.set_head_status(age_ms, ws_up);
            assert!(matches!(path.handle_order(&json!({"order_id": id}), &stamps, 1000), OrderResult::Refused { code, .. } if code == "head_stale"));
        }
        block_clock.set_head_status(Some(300), true);
        assert!(!matches!(path.handle_order(&json!({"order_id": "boundary"}), &stamps, 1000), OrderResult::Refused { code, .. } if code == "head_stale"));
        block_clock.set_head_status(Some(0), false);
        assert!(matches!(path.handle_order(&json!({"order_id": "reconnecting"}), &stamps, 1000), OrderResult::Refused { code, .. } if code == "head_stale"));
        assert_eq!(path.metrics.refusal_counts.get("head_stale"), Some(&4));
        block_clock.set_head_status(Some(0), true);
        assert!(!matches!(path.handle_order(&json!({"order_id": "first-frame"}), &stamps, 1000), OrderResult::Refused { code, .. } if code == "head_stale"));

        // Adapter plan refusals keep aggregate behavior and counter while emitting the structured diag.
        let before = path.metrics.orders_refused;
        let rejected_before = path.metrics.refusal_counts.get("rejected_plan").copied().unwrap_or(0);
        let result = path.handle_order(&json!({"order_id": "adapter-no-arb"}), &stamps, 1000);
        assert!(matches!(result, OrderResult::Refused { code, ref detail } if code == "rejected_plan" && detail.contains("no arb_plan")));
        assert_eq!(path.metrics.orders_refused, before + 1);
        assert_eq!(path.metrics.refusal_counts.get("rejected_plan"), Some(&(rejected_before + 1)));
        assert_eq!(path.diag.stats().dropped, 0);
        drop(path); // Drop joins the aux writer and flushes its queue before the file assertion.
        let lines = std::fs::read_to_string(diag_dir.join("engine_diag.jsonl")).unwrap();
        assert!(lines.lines().filter_map(|line| serde_json::from_str::<serde_json::Value>(line).ok()).any(|v|
            v["order_id"] == "adapter-no-arb" && v["tag"] == "rejected_plan" && v["plan_reject_code"] == "PLAN_NO_ARB_PLAN"));
    }

    #[test]
    fn test_gap3_orderflow_source_advanced_refusal() {
        let tmp = tempfile::tempdir().unwrap();
        std::fs::set_permissions(tmp.path(), std::fs::Permissions::from_mode(0o700)).unwrap();
        let clock = Arc::new(MockClock::new(1_700_000_000_000));
        let block_clock = Arc::new(MockBlockClock::new(1000));
        let state_file = tmp.path().join("state.json");
        let journal = Arc::new(PresendJournal::open(&tmp.path().join("journal.bin")).unwrap());
        let events = Arc::new(EventsLogger::open(&tmp.path().join("events.jsonl")).unwrap());
        let gate = Arc::new(Gate::new(
            clock,
            GateConfig {
                mode: "refuse".into(), armed: false, cli_confirmed: false,
                max_quote_lag_blocks: 10, max_head_age_ms: 300, initial_nonce: 0,
                executor: "0x0000000000000000000000000000000000000001".into(),
                require_nonce_snapshot: false, nonce_ahead_grace_ns: 0,
                poller_stale_bound_ns: 0, poller_continuous_stale_halt_ns: 0,
            },
            StateFlock::acquire(&state_file),
            KillFileChecker::new(tmp.path().join("LIVE_STOP")),
            journal,
            events,
            Arc::new(OutcomeTracker::new()),
        ).with_block_clock(block_clock.clone()));
        let submitter = Submitter::new_unsigned(gate.clone(), None, block_clock.clone(), SubmitMode::Refuse).unwrap();
        let diag_dir = tmp.path().join("diag");
        let diag = Arc::new(crate::diag_writer::AuxDiagWriter::spawn(&diag_dir, &tmp.path().join("journal-dir"), 1, 64).unwrap());
        let gas = Arc::new(GasPriceCache::default());
        gas.set(1_000_000_000);
        let (aux_tx, _aux_rx) = std::sync::mpsc::channel();
        let nonce_cache = Arc::new(super::NonceCache::new());
        nonce_cache.set(0);
        let mut path = OrderPath::new(gate, submitter, None, Default::default(), Arc::new(LivePlanConfig::default()), json!({}), diag, gas, 2_000, aux_tx, Duration::ZERO)
            .with_nonce_cache(Some(nonce_cache), true);
        let stamps = OrderStamps { t_log_recv: 1, t_pipeline_done: 1, t_order_built: 1, t_feed_arrival: None, detected_at_utc: 1_700_000_000.0, owner_source_epoch: None, owner_source_hash: None };

        block_clock.set_head_status(Some(0), true);
        rh_hotpath::node::reset_latest_node_head(1005);
        let r = path.handle_order(&json!({"order_id": "stale-candidate"}), &stamps, 1000);
        assert!(matches!(r, OrderResult::Refused { ref code, .. } if code == "source_advanced"));

        rh_hotpath::node::reset_latest_node_head(0);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// Item 3: the synthetic Success receipt (status 1, gas 100000) must exist ONLY in test-mock builds. In a
    /// non-mock build the Sent path is unreachable (Live is compile-time absent, mock-live needs test-mock), so
    /// the guarantee is compile-time: every definition and call site of the synthetic helper is cfg-gated.
    #[test]
    fn test_synthetic_receipt_is_cfg_gated_at_definition_and_call_site() {
        let src = include_str!("order_flow.rs");
        let lines: Vec<&str> = src.lines().collect();
        let mut sites = 0;
        for (i, l) in lines.iter().enumerate() {
            let t = l.trim_start();
            let is_def = t.starts_with("fn send_synthetic_mock_success_receipt");
            let is_call = t.starts_with("self.send_synthetic_mock_success_receipt(");
            if is_def || is_call {
                sites += 1;
                let prev = lines[i - 1].trim();
                assert_eq!(
                    prev, "#[cfg(feature = \"test-mock\")]",
                    "line {}: synthetic receipt helper must be directly preceded by the test-mock cfg gate",
                    i + 1
                );
            }
        }
        assert_eq!(sites, 2, "expected exactly one definition and one call site, found {sites}");
        // The literal synthetic gas payload exists only inside that helper.
        assert_eq!(src.matches(concat!("100_", "000,")).count(), 1);
    }

    #[test]
    fn test_nonce_cache_rejects_snapshot_older_than_ten_seconds() {
        let cache = NonceCache::new();
        cache.set(7);
        let now_ns = rh_hotpath::clock::mono_ns();
        const TEN_SECONDS_NS: u64 = 10_000_000_000;
        assert!(now_ns > TEN_SECONDS_NS + 1);
        let stale_ns = now_ns - TEN_SECONDS_NS - 1;
        cache.updated_mono_ns.store(stale_ns, Ordering::Release);
        assert!(
            rh_hotpath::clock::mono_ns().saturating_sub(stale_ns) > TEN_SECONDS_NS,
            "fixture must be strictly older than ten seconds"
        );
        assert_eq!(cache.get_fresh(10_000), None);
    }

    #[test]
    fn test_wait_outcome_ack_semantics() {
        use std::sync::atomic::AtomicU32;
        let stop = AtomicBool::new(false);
        let poll = Duration::from_millis(2);
        // pending for exactly 3 polls, then acked: must NOT return before the ack
        let n = AtomicU32::new(0);
        let t0 = std::time::Instant::now();
        let r = wait_outcome_ack(|| n.fetch_add(1, Ordering::SeqCst) < 3, || false, &stop, Duration::from_secs(5), poll);
        assert_eq!(r, AckWait::Acked);
        assert_eq!(n.load(Ordering::SeqCst), 4, "pending() must be consulted until it turns false");
        assert!(t0.elapsed() >= Duration::from_millis(6), "must have actually waited 3 polls");
        // never acked -> TimedOut after >= timeout
        let t0 = std::time::Instant::now();
        let r = wait_outcome_ack(|| true, || false, &stop, Duration::from_millis(30), poll);
        assert_eq!(r, AckWait::TimedOut);
        assert!(t0.elapsed() >= Duration::from_millis(30));
        // halted wins over pending
        assert_eq!(wait_outcome_ack(|| true, || true, &stop, Duration::from_secs(5), poll), AckWait::Halted);
        // stop flag
        stop.store(true, Ordering::SeqCst);
        assert_eq!(wait_outcome_ack(|| true, || false, &stop, Duration::from_secs(5), poll), AckWait::Stopped);
    }

    #[test]
    fn test_feed_arrivals_bounded_fifo() {
        let mut f = FeedArrivals::new(3);
        for i in 0u8..5 {
            let mut h = [0u8; 32];
            h[0] = i;
            f.note(h, 100 + i as u64);
        }
        assert_eq!(f.len(), 3);
        let mut h0 = [0u8; 32];
        h0[0] = 0;
        assert_eq!(f.get(&h0), None);
        let mut h4 = [0u8; 32];
        h4[0] = 4;
        assert_eq!(f.get(&h4), Some(104));
    }

    #[test]
    fn test_gas_cache_freshness() {
        let c = GasPriceCache::default();
        assert_eq!(c.get_fresh(2000), None);
        c.set(20_000_000);
        assert_eq!(c.get_fresh(2000), Some(20_000_000));
        std::thread::sleep(Duration::from_millis(30));
        assert_eq!(c.get_fresh(10), None);
    }

    #[test]
    fn test_summarize_flags_degenerate() {
        let mut h = hist();
        for i in 1..=10 {
            let _ = h.record(i);
        }
        assert_eq!(summarize_hist(&h)["status"], "DEGENERATE");
        for i in 1..=40 {
            let _ = h.record(i);
        }
        assert_eq!(summarize_hist(&h)["status"], "OK");
    }
}
