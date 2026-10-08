//! Port of the Python live pipeline's pre-send signal path (`tools/shadow/pipeline.py::SignalPipeline`
//! as driven by `tools/hotpath_oracle/oracle_dump.py`).
//!
//! Design rules (see `P1E2_PROGRESS.md`, r6):
//! * Every decision (which pools to bootstrap/retry/refresh, and WHEN) comes from replayed pipeline
//!   state plus the deterministic synthetic clock `ns = block * 1e9 + logIndex * 1e3`. There are no
//!   fixture-specific constants and the RPC tape is never inspected to decide anything: it is only
//!   an answer source for calls this code issues on its own (see `rpc::TapeRpc`).
//! * The scheduler (`request_window_async`, `pump_bootstrap_results`, `pump_eager_bootstrap_queue`,
//!   `drain_and_execute_bootstrap_sync`) mirrors the Python control flow including its re-entrancy:
//!   the oracle's `_sync_request_window_async` wrapper drains the bootstrap queue synchronously and
//!   nested requests (while a drain is running) stay queued until the outer drain loop reaches them.
//! * Jitter comes from a bit-exact `random.Random(42)` (`pyrandom::PyRandom`), consumed in the same
//!   order as Python (`uniform(-j, j)` per installed window, `uniform(0, cj)` per failed bootstrap).

use crate::compare::{
    CompareStats, Local2DedupTicket, ReplaySignal, RAMSES_V3_FEE_ADJUSTMENT_TOPIC, V3_BURN_TOPIC, V3_MINT_TOPIC,
    V4_MODIFY_LIQUIDITY_TOPIC,
};
use crate::clock::PipelineClock;
use crate::config::{Config, OrdersPerLog};
use crate::pyrandom::PyRandom;
use crate::replay::{
    build_shadow_order, to_quote_meta, OrderBuildInputs,
    V4_POOL_MANAGER_ADDRESS,
};
use crate::rpc::{RpcClient, RpcError};
use crate::types::{
    format_address, serialize_estimate_result, serialize_estimate_result_suppressed,
    DecodedLog, MarketRefs, PairPersistenceTable, PoolId, PoolMeta, RuntimeWatchlist,
    TaxCache, USDC_ADDRESS, USDG_ADDRESS, WETH_ADDRESS,
};
use crate::window::{canonical_pool_key, BootstrapMode, LocalStateStore, LocalWindow};
use rh_core::amm_state::{PoolState, PoolStateStore};
use rh_core::detect::{judge_pair, MispriceSignal, MAX_EXCESS_BPS_DEFAULT};
use rh_core::types::LogRef;
use rh_core::V2FeeTable;
use rh_quote::types::FlashloanCaps;
use rh_quote::LocalTickWindow;
use ruint::aliases::U256;
use std::collections::{HashMap, HashSet, VecDeque};
use std::sync::Arc;

// ---- Python `PipelineConfig` defaults used by the oracle run (not fixture-specific) ----
/// `local_state_refresh_seconds`: age-based window refresh interval for ordinary pools.
pub const LOCAL_STATE_REFRESH_S: f64 = 1800.0;
/// `v3_onchain_fee_refresh_s`: refresh interval for on-chain-fee (Ramses-like) V3 pools.
pub const V3_ONCHAIN_FEE_REFRESH_S: f64 = 300.0;
/// `v3_onchain_fee_max_age_s`: a fee confirmation older than this makes the pool untrusted.
pub const V3_ONCHAIN_FEE_MAX_AGE_S: f64 = 600.0;
pub const V3_ONCHAIN_FEE_MARGIN_PIPS: u32 = 0;
pub const LOCAL_BOOTSTRAP_COOLDOWN_S: f64 = 60.0;
pub const LOCAL_BOOTSTRAP_COOLDOWN_JITTER: f64 = 0.2;
pub const LOCAL_STATE_REFRESH_JITTER: f64 = 0.2;
pub const LOCAL_BOOTSTRAP_QUEUE_MAX: usize = 64;
pub const LOCAL_BOOTSTRAP_REQUEST_CAP: u64 = 60_000;
pub const LOCAL_BOOTSTRAP_MAX_PIN_AGE_BLOCKS: u64 = 200;
pub const LOCAL_STATE_HALF_WIDTH_WORDS: i32 = 16;
pub const LOCAL_BOOTSTRAP_MULTICALL_MAX_SUBCALLS: usize = 256;
/// `local_audit_max_per_sec` after the local2 budget default (200 -> 2000) is applied.
pub const LOCAL_AUDIT_MAX_PER_SEC: u64 = 2000;
/// `PipelineConfig.local_prescreen_prune_directions` (default False: both directions evaluated).
pub const LOCAL_PRESCREEN_PRUNE_DIRECTIONS: bool = false;
/// `PipelineConfig.local2_word_boundary_steps` (default "off").
pub const LOCAL2_WORD_BOUNDARY_STEPS: bool = false;
pub const HOT_POOL_WINDOW_SECONDS: f64 = 60.0;
pub const EAGER_RETRY_MAX: u32 = 3;
/// Median gas used by the oracle run (`reports/audit8/INCUMBENT_REALIZED.json`).
pub const MEDIAN_GAS_USED: u64 = 474_834;
/// Fixed seed of the oracle's `_jitter_rng` (`random.Random(42)`).
pub const JITTER_SEED: u32 = 42;
/// First market-refs failure back-off (seconds), doubled up to the refresh interval.
pub const MARKET_REFS_BACKOFF_START_S: f64 = 2.0;

pub fn pid_key(pid: &PoolId) -> String {
    canonical_pool_key(&pid.to_hex())
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum ReqStatus {
    Disabled,
    NotTickPool,
    HookedV4,
    NoKey,
    InFlight,
    Fresh,
    NoFeeOrTickSpacing,
    Cooldown,
    Cap,
    QueueFull,
    NoPinnedBlock,
    HeadBehindAppliedEvents,
    Queued,
}

struct QueueItem {
    seq: u64,
    key: String,
    pid: PoolId,
    pinned_hint: u64,
}

#[derive(Clone, Debug)]
pub struct BootstrapResult {
    pub key: String,
    pub win: Option<LocalTickWindow>,
    pub calls: u64,
    pub pinned: u64,
    pub err: Option<String>,
}

#[derive(Clone, Debug)]
#[allow(clippy::large_enum_variant)]
pub enum WorkerJob {
    Bootstrap {
        id: Option<u64>,
        key: String,
        pid: PoolId,
        meta: PoolMeta,
        pinned: u64,
        proxied: bool,
        head: Option<u64>,
        cap_remaining: Option<u64>,
    },
    MarketRefs {
        id: Option<u64>,
    },
    Shutdown,
}

#[derive(Debug)]
#[allow(clippy::large_enum_variant)]
pub enum WorkerResult {
    Bootstrap {
        id: Option<u64>,
        res: BootstrapResult,
    },
    MarketRefs {
        id: Option<u64>,
        base_fee_wei: Result<u64, String>,
        wall: f64,
    },
}

/// Per-job RPC proxy: counts calls, enforces the request cap and the pin-expiry check
/// (Python `_BootstrapClient`; the eager path's `_BootstrapWorkerProxy` has neither).
pub struct JobRpc<'a, R: RpcClient + ?Sized> {
    pub rpc: &'a mut R,
    pub calls: u64,
    pub cap_remaining: Option<u64>,
    pub pin: Option<(u64, Option<u64>)>,
}

impl<'a, R: RpcClient + ?Sized> RpcClient for JobRpc<'a, R> {
    fn call_raw(
        &mut self,
        method: &str,
        params: &[serde_json::Value],
    ) -> Result<(Option<String>, Option<String>), RpcError> {
        if let Some((pinned, Some(head))) = self.pin {
            if head > pinned && head - pinned > LOCAL_BOOTSTRAP_MAX_PIN_AGE_BLOCKS {
                return Err(RpcError::RpcFailed("PIN_EXPIRED".to_string()));
            }
        }
        if let Some(rem) = self.cap_remaining {
            if self.calls >= rem {
                return Err(RpcError::RpcFailed("REQUEST_CAP_REACHED".to_string()));
            }
        }
        self.calls += 1;
        self.rpc.call_raw(method, params)
    }

    fn set_call_id(&mut self, id: Option<u64>) {
        self.rpc.set_call_id(id);
    }

    fn miss_count(&self) -> u64 {
        self.rpc.miss_count()
    }

    fn tape_fallback_stats(&self) -> (u64, u64) {
        self.rpc.tape_fallback_stats()
    }

    fn tape_has_ids(&self) -> bool {
        self.rpc.tape_has_ids()
    }
}

pub fn execute_bootstrap_job_with_rpc<R: RpcClient + ?Sized>(
    rpc: &mut R,
    key: &str,
    meta: &PoolMeta,
    pinned: u64,
    proxied: bool,
    head: Option<u64>,
    now_ns: u64,
    cap_remaining: Option<u64>,
) -> (BootstrapResult, u64) {
    let mut job = JobRpc {
        rpc,
        calls: 0,
        cap_remaining,
        pin: if proxied { Some((pinned, head)) } else { None },
    };
    let mut scratch = LocalStateStore::new(
        LOCAL_STATE_REFRESH_S,
        LOCAL_STATE_HALF_WIDTH_WORDS,
        BootstrapMode::Batch,
        LOCAL_BOOTSTRAP_MULTICALL_MAX_SUBCALLS,
        true,
    );
    let block_ref = format!("0x{:x}", pinned);
    let res: Result<LocalTickWindow, RpcError> = if meta.is_v4 {
        match (meta.fee, meta.tick_spacing) {
            (Some(fee), Some(ts)) => scratch.init_v4_window(
                &mut job,
                key,
                &format_address(&V4_POOL_MANAGER_ADDRESS),
                ts,
                fee,
                &block_ref,
                Some(pinned),
                now_ns,
            ),
            _ => Err(RpcError::RpcFailed("TypeError".to_string())),
        }
    } else {
        match meta.fee {
            Some(fee) => scratch.init_v3_window(
                &mut job,
                key,
                None,
                fee,
                &block_ref,
                Some(pinned),
                Some(true),
                now_ns,
            ),
            None => Err(RpcError::RpcFailed("TypeError".to_string())),
        }
    };
    let calls = job.calls;
    let b_res = match res {
        Ok(win) => BootstrapResult {
            key: key.to_string(),
            win: Some(win),
            calls,
            pinned,
            err: None,
        },
        Err(e) => BootstrapResult {
            key: key.to_string(),
            win: None,
            calls,
            pinned,
            err: Some(e.to_string()),
        },
    };
    (b_res, calls)
}

/// A job whose result was applied by `pump_bootstrap_results`.
#[derive(Clone, Debug, serde::Serialize, PartialEq)]
#[serde(tag = "kind")]
pub enum AppliedJob {
    #[serde(rename = "bootstrap")]
    Bootstrap {
        #[serde(default, skip_serializing_if = "Option::is_none")]
        id: Option<u64>,
        key: String,
        pinned: u64,
        #[serde(default)]
        proxied: bool,
    },
    #[serde(rename = "market_refs")]
    MarketRefs {
        #[serde(default, skip_serializing_if = "Option::is_none")]
        id: Option<u64>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        base_fee_wei: Option<u64>,
        #[serde(default)]
        wall: f64,
    },
}

// serde's internally tagged enum buffers its payload before deserializing the variant.
// With serde_json/arbitrary_precision enabled elsewhere in the engine dependency graph,
// that buffer represents JSON numbers using serde_json's private number-map form. Decode
// through Value first, then deserialize the tagged representation from Value so legacy
// on-disk JSON (including `wall` as an ordinary JSON number) remains unchanged.
#[derive(serde::Deserialize)]
#[serde(tag = "kind")]
enum AppliedJobRepr {
    #[serde(rename = "bootstrap")]
    Bootstrap {
        #[serde(default, skip_serializing_if = "Option::is_none")]
        id: Option<u64>,
        key: String,
        pinned: u64,
        #[serde(default)]
        proxied: bool,
    },
    #[serde(rename = "market_refs")]
    MarketRefs {
        #[serde(default, skip_serializing_if = "Option::is_none")]
        id: Option<u64>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        base_fee_wei: Option<u64>,
        #[serde(default)]
        wall: f64,
    },
}

impl<'de> serde::Deserialize<'de> for AppliedJob {
    fn deserialize<D>(deserializer: D) -> Result<Self, D::Error>
    where
        D: serde::Deserializer<'de>,
    {
        let value = <serde_json::Value as serde::Deserialize>::deserialize(deserializer)?;
        let repr: AppliedJobRepr = serde_json::from_value(value).map_err(serde::de::Error::custom)?;
        Ok(match repr {
            AppliedJobRepr::Bootstrap { id, key, pinned, proxied } => {
                Self::Bootstrap { id, key, pinned, proxied }
            }
            AppliedJobRepr::MarketRefs { id, base_fee_wei, wall } => {
                Self::MarketRefs { id, base_fee_wei, wall }
            }
        })
    }
}

/// Outcome of feeding one log through the pipeline.
pub enum LogOutcome {
    /// Ramses `FeeAdjustment` log (absorbed by the fee path).
    FeeAdjustment,
    /// V3 Mint/Burn or V4 ModifyLiquidity log (absorbed by the liquidity path).
    Liquidity,
    /// Not applied to the pool store.
    NotApplied { reason: &'static str },
    /// Applied; `pool` is the updated pool and `signals` the signals evaluated for it.
    Applied { pool: PoolId, signals: Vec<ReplaySignal> },
}

/// A closed-batch evaluation result. Its anchor is the last actual filtered log in the batch;
/// completion scope explicitly distinguishes offline subset seals from canonical RPC proof.
pub struct BlockEvaluation {
    pub block: u64,
    pub block_hash: [u8; 32],
    pub scope: crate::block_batch::CompletionScope,
    pub completed_ns: u64,
    pub applied_logs: usize,
    pub touched_pools: Vec<PoolId>,
    pub evaluated_pairs: Vec<(PoolId, PoolId)>,
    pub signals: Vec<ReplaySignal>,
    pub candidate_count: usize,
    pub suppressed_best1: usize,
    pub pair_traces: Vec<PairEvaluationTrace>,
    pub three_leg_eval: Option<crate::three_leg::ThreeLegBatchEvaluation>,
}

#[derive(Clone, Debug, serde::Serialize, serde::Deserialize, PartialEq, Eq)]
#[serde(rename_all = "snake_case")]
pub enum PairEvaluationOutcome { Unknown, EvaluatedSignal, Candidate, Best1Suppressed }

#[derive(Clone, Debug, serde::Serialize, serde::Deserialize, PartialEq, Eq)]
pub struct PairEvaluationTrace {
    pub pair: (String, String),
    pub outcome: PairEvaluationOutcome,
    pub final_state_fingerprint: String,
    pub gate_summary: Option<String>,
    pub gate_reason: Option<String>,
}

/// Immutable, batch-local cache of each pool's mutable final state/window quote inputs. It freezes
/// only inputs/provenance affecting this batch's pair evaluation; pure scheduling knobs/counters
/// are outside its contract.
/// Immutable watchlist/config identity is bound separately by the run-level config SHA.
/// Pair fingerprints are composed from these snapshots so each shared pool is serialized once.
/// The cache is constructed after state/window application and dropped with this batch evaluation.
struct BatchPairFingerprintCache {
    pool_fingerprints: HashMap<PoolId, [u8; 32]>,
    pool_text: HashMap<PoolId, (String, String)>,
}

impl BatchPairFingerprintCache {
    fn new(pipeline: &Pipeline, pairs: &[(PoolId, PoolId)]) -> Self {
        let mut pool_fingerprints = HashMap::new();
        let mut pool_text = HashMap::new();
        let mut bytes = Vec::new();
        for (a, b) in pairs {
            for pool in [*a, *b] {
                if pool_fingerprints.contains_key(&pool) { continue; }
                let input = pool_final_quote_input_with_ticks(pipeline, pool, false);
                bytes.clear();
                bytes.extend_from_slice(b"rh-pool-quote-input-v3\0");
                let ticks = pipeline.lss.windows.get(&pid_key(&pool)).map(|local| &local.window.ticks);
                serde_json::to_writer(&mut bytes, &PoolQuoteInputView { value: &input, ticks, depth: 0 })
                    .expect("quote-input snapshot uses JSON-safe explicit fields");
                pool_text.insert(pool, (pool.to_hex(), format!("{pool:?}")));
                pool_fingerprints.insert(pool, crate::window::keccak256(&bytes));
            }
        }
        Self { pool_fingerprints, pool_text }
    }

    fn pair_fingerprint(&self, a: &PoolId, b: &PoolId) -> String {
        let (first, second) = if self.pool_text[a].0 <= self.pool_text[b].0 { (a,b) } else { (b,a) };
        let first_id = self.pool_text[first].0.as_bytes();
        let second_id = self.pool_text[second].0.as_bytes();
        // Preserve the complete v4 domain and lexical hex ordering, including mixed IDs.
        let mut bytes = [0u8; 227];
        let mut used = 0;
        for part in [b"rh-block-final-pair-v4\0".as_slice(), &(first_id.len() as u32).to_be_bytes(),
            first_id, &self.pool_fingerprints[first], &(second_id.len() as u32).to_be_bytes(),
            second_id, &self.pool_fingerprints[second]] {
            bytes[used..used+part.len()].copy_from_slice(part); used += part.len();
        }
        format!("bfp4:{}", hex::encode(crate::window::keccak256(&bytes[..used])))
    }
    fn trace_pair(&self, a: &PoolId, b: &PoolId) -> (String, String) {
        (self.pool_text[a].1.clone(), self.pool_text[b].1.clone())
    }
}

/// Build a lossless JSON snapshot of final state/window quote inputs and proof gates. It excludes
/// pure scheduling metadata such as refresh jitter/bootstrap counts, retaining refresh provenance
/// that affects estimates or evaluation diagnostics. Wide amounts are decimal strings.
#[cfg(test)]
fn pool_final_quote_input(pipeline: &Pipeline, pool: PoolId) -> serde_json::Value {
    pool_final_quote_input_with_ticks(pipeline, pool, true)
}

/// Preserve the original Value map's key ordering and bytes, replacing only the ticks leaf with
/// a streaming serializer. Each net retains its original lossless decimal-string representation.
/// This borrows an immutable current-frame tick map; no quote, state or cache lifetime changes.
struct PoolQuoteInputView<'a> {
    value: &'a serde_json::Value,
    ticks: Option<&'a rh_quote::tick_window::SharedTicks>,
    depth: u8,
}
struct QuoteTicksView<'a>(&'a rh_quote::tick_window::SharedTicks);
impl serde::Serialize for QuoteTicksView<'_> {
    fn serialize<S: serde::Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        use serde::ser::SerializeSeq;
        let mut seq = serializer.serialize_seq(Some(self.0.len()))?;
        for (tick, net) in self.0.iter() {
            seq.serialize_element(&(*tick, net.to_string()))?;
        }
        seq.end()
    }
}
impl serde::Serialize for PoolQuoteInputView<'_> {
    fn serialize<S: serde::Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        use serde::ser::SerializeMap;
        let Some(object) = self.value.as_object() else { return serde::Serialize::serialize(self.value, serializer); };
        let mut map = serializer.serialize_map(Some(object.len()))?;
        for (key, value) in object {
            if let (2, "ticks", Some(ticks)) = (self.depth, key.as_str(), self.ticks) {
                map.serialize_entry(key, &QuoteTicksView(ticks))?
            } else if (self.depth == 0 && key == "window") || (self.depth == 1 && key == "quote_window") {
                map.serialize_entry(key, &PoolQuoteInputView { value, ticks: self.ticks, depth: self.depth + 1 })?;
            } else {
                map.serialize_entry(key, value)?;
            }
        }
        map.end()
    }
}

fn pool_final_quote_input_with_ticks(pipeline: &Pipeline, pool: PoolId, include_ticks: bool) -> serde_json::Value {
    let state = pipeline.store.states.get(&pool).map(|state| serde_json::json!({
        "state_projection":crate::types::serialize_pool_state(state),
        "pair":[crate::types::format_address(&state.pair.0),crate::types::format_address(&state.pair.1)],
        "updated_local_monotonic_ns":state.updated_local_monotonic_ns,
        "v4_swap_fee_zfo":state.v4_swap_fee_zfo,
        "v4_swap_fee_ofz":state.v4_swap_fee_ofz
    }));
    let window = pipeline.lss.windows.get(&pid_key(&pool)).map(|local| {
        let win = &local.window;
        serde_json::json!({
            "quote_window": {
                "ticks": if include_ticks { Some(win.ticks.iter().map(|(tick, liquidity_net)| (*tick, liquidity_net.to_string())).collect::<Vec<_>>()) } else { None },
                "min_observed_tick": win.min_observed_tick,
                "max_observed_tick": win.max_observed_tick,
                "tick_spacing": win.tick_spacing,
                "fee_pips": win.fee_pips,
                "initialized": win.initialized,
                "last_refresh_block": win.last_refresh_block,
                "last_refresh_monotonic_ns": win.last_refresh_monotonic_ns,
                "init_reason": win.init_reason,
                "sqrt_price_x96": win.sqrt_price_x96.map(|value| value.to_string()),
                "tick": win.tick,
                "liquidity": win.liquidity.map(|value| value.to_string()),
                "pinned_block": win.pinned_block,
                "applied_event_max_block": win.applied_event_max_block,
                "v4_protocol_fee": win.v4_protocol_fee,
                "v4_lp_fee": win.v4_lp_fee,
                "onchain_fee_pips": win.onchain_fee_pips,
                "onchain_fee_margin_pips": win.onchain_fee_margin_pips,
                "onchain_fee_attempted": win.onchain_fee_attempted,
                "onchain_fee_required": win.onchain_fee_required,
                "fee_last_confirmed_monotonic_ns": win.fee_last_confirmed_monotonic_ns,
                "fee_source": win.fee_source,
                "revision": win.revision
            },
            "coverage_valid": local.coverage_valid,
            "covered_through_block": local.covered_through_block,
            "last_fee_event_id": local.last_fee_event_id.map(|(block,log_index)|serde_json::json!([block,log_index]))
        })
    });
    serde_json::json!({"pool":pool.to_hex(),"state":state,"window":window})
}

/// Owned input for one complete cold exporter token group. No mutable owner, RPC or submission channel is shared.
struct BackgroundDependencies {
    states: Vec<(PoolId, PoolState)>,
    windows: Vec<(String, LocalWindow)>,
    market: MarketRefs,
    tax: TaxCache,
    persistence: PairPersistenceTable,
    fees: V2FeeTable,
    flash: FlashloanCaps,
    tax_keys: Vec<String>,
    persistence_keys: Vec<String>,
    factories: Vec<[u8;20]>,
    now_ns: u64,
    now_wall: f64,
    feed_head: Option<u64>,
    clock_ns: u64,
    clock_wall: f64,
    quote_clock_ns: u64,
    cfg_identity: usize,
    wl_identity: usize,
    dedup_entries: HashMap<(String,String,u64),String>,
    dedup_keys: Vec<(String,String,u64)>,
    clock_mode: crate::clock::ClockMode,
}
pub struct BackgroundPairSnapshot {
    pub group_id: usize,
    pub job_id: u64,
    fence: crate::background_scan::WorkerFence,
    pairs: Vec<(PoolId, PoolId)>,
    anchor: DecodedLog,
    dependencies: Arc<BackgroundDependencies>,
    captured_real_ns: u64,
    audit_bucket: (i64,u64),
}
pub struct BackgroundPairResult {
    pub group_id: usize,
    pub job_id: u64,
    pub fence: crate::background_scan::WorkerFence,
    pub pairs: Vec<(PoolId, PoolId)>,
    pub source_ready_ns: u64,
    dependencies: Arc<BackgroundDependencies>,
    signals: Vec<ReplaySignal>,
    suppressed: Vec<Local2DedupTicket>,
    captured_real_ns: u64,
    audit_charge: u64,
}

fn float_bits_eq(a:Option<f64>,b:Option<f64>)->bool {a.map(f64::to_bits)==b.map(f64::to_bits)}
fn json_bits_eq(a:&serde_json::Value,b:&serde_json::Value)->bool {
    use serde_json::Value;
    match(a,b){
        (Value::Number(a),Value::Number(b)) if a.is_f64()||b.is_f64()=>a.is_f64()==b.is_f64()&&float_bits_eq(a.as_f64(),b.as_f64()),
        (Value::Array(a),Value::Array(b))=>a.len()==b.len()&&a.iter().zip(b).all(|(a,b)|json_bits_eq(a,b)),
        (Value::Object(a),Value::Object(b))=>a.len()==b.len()&&a.iter().all(|(k,a)|b.get(k).is_some_and(|b|json_bits_eq(a,b))),
        _=>a==b,
    }
}
fn market_bits_eq(a:&MarketRefs,b:&MarketRefs)->bool {
    a.weth_stable_pools==b.weth_stable_pools&&float_bits_eq(a.eth_price_usd,b.eth_price_usd)
    &&a.base_fee_wei==b.base_fee_wei&&float_bits_eq(a.last_refresh_mono,b.last_refresh_mono)
    &&float_bits_eq(a.last_refreshed_at_utc,b.last_refreshed_at_utc)
    &&a.eth_price_source_pool==b.eth_price_source_pool&&a.base_fee_source==b.base_fee_source
}
fn persistence_bits_eq(a:Option<&crate::types::PairPersistenceEntry>,b:Option<&crate::types::PairPersistenceEntry>)->bool {
    match(a,b){(None,None)=>true,(Some(a),Some(b))=>a.insufficient==b.insufficient&&float_bits_eq(a.close_le1_frac,b.close_le1_frac)
        &&float_bits_eq(a.p_duration_le1,b.p_duration_le1)&&float_bits_eq(a.duration_p50,b.duration_p50),_=>false}
}
impl BackgroundPairResult {
    pub fn signals(&self) -> &[ReplaySignal] { &self.signals }
}

impl BackgroundPairSnapshot {
    pub fn fence(&self) -> crate::background_scan::WorkerFence { self.fence }

    /// Runs only on the detached low-priority worker. Plans are built against this owned
    /// frame; its private dedup map is not authority and cannot commit production winners.
    pub fn evaluate(self, cfg: &Config, wl: &RuntimeWatchlist) -> BackgroundPairResult {
        let deps=&self.dependencies;
        // Only the worker makes mutable private containers. Owner capture shares immutable
        // tick/event ledgers; all scalar shells remain a complete value snapshot.
        let mut p=Pipeline::new(cfg,wl,None,deps.tax.clone(),deps.persistence.clone(),deps.market.eth_price_usd);
        p.store.states=deps.states.iter().cloned().collect();
        p.lss.windows=deps.windows.iter().cloned().collect();
        p.market=deps.market.clone(); p.v2_fee_table=deps.fees.clone(); p.flashloan_caps=deps.flash.clone();
        p.now_ns=deps.now_ns; p.now_wall=deps.now_wall; p.feed_head=deps.feed_head;
        p.clock.now_ns=deps.clock_ns; p.clock.now_wall=deps.clock_wall;p.clock.mode=deps.clock_mode;
        p.clock.quote_clock.ns.store(deps.quote_clock_ns,std::sync::atomic::Ordering::Relaxed);
        p.live_mode=true; p.rpc_mode=true; // Refresh requests can only queue, never RPC.
        p.set_winner_dedup_on_sent(true);
        p.local2_last_quoted=deps.dedup_entries.clone();
        p.audit_bucket_sec=self.audit_bucket.0;p.audit_bucket_count=self.audit_bucket.1;
        let initial_count=if p.audit_bucket_sec==p.now_mono() as i64{p.audit_bucket_count}else{0};
        let mut outcomes=Vec::new(); let mut candidates=Vec::new();
        for (a,b) in &self.pairs {
            if let Some(outcome)=p.try_signal_candidate(a,b,&self.anchor) {
                if matches!(outcome,SignalOutcome::Candidate(_)){candidates.push(outcomes.len());}
                outcomes.push(outcome);
            }
        }
        let winner=if cfg.orders_per_log==OrdersPerLog::Best1 {
            candidates.iter().copied().reduce(|best,next|match (&outcomes[next],&outcomes[best]) {
                (SignalOutcome::Candidate(a),SignalOutcome::Candidate(b)) if a.is_preferred(b)=>next,_=>best,
            })
        }else{None};
        let mut signals=Vec::new();let mut suppressed=Vec::new();
        for (index,outcome) in outcomes.into_iter().enumerate() {
            match outcome {
                SignalOutcome::Evaluated(sig)=>signals.push(sig),
                SignalOutcome::Candidate(cand) if cfg.orders_per_log==OrdersPerLog::Best1 && Some(index)!=winner=> {
                    suppressed.push(Local2DedupTicket{dk:cand.dk.clone(),fingerprint:cand.fp.clone(),block:cand.sig.block_number});
                    signals.push(p.build_suppressed_candidate_signal(*cand));
                }
                SignalOutcome::Candidate(cand)=>signals.push(p.build_candidate_order(*cand,self.anchor.block,self.anchor.log_index)),
            }
        }
        BackgroundPairResult {group_id:self.group_id,job_id:self.job_id,fence:self.fence,pairs:self.pairs,source_ready_ns:deps.now_ns,
            dependencies:self.dependencies,signals,suppressed,captured_real_ns:self.captured_real_ns,audit_charge:p.audit_bucket_count.saturating_sub(initial_count)}
    }
}

/// Diagnostics of the scheduler (not used for decisions).
#[derive(Default, Debug, Clone, serde::Serialize, serde::Deserialize)]
pub struct SchedulerStats {
    pub jobs_ok: u64,
    pub jobs_failed: u64,
    pub skipped_cooldown: u64,
    pub requests_by_status: HashMap<String, u64>,
    pub eager_attempted: u64,
    pub eager_completed_after_round1: u64,
    pub window_state_overrides: u64,
    pub v3_fee_events_applied: u64,
    pub untrusted_by_reason: HashMap<String, u64>,
    pub no_estimate_by_reason: HashMap<String, u64>,
    pub local2_below_min_net_profit: u64,
    pub local2_orders_emitted: u64,
    /// best1 only: order-eligible signals that lost to the per-log winner (decision record
    /// `order_suppressed_best1`, no order built). Always 0 in `all` mode.
    #[serde(default)]
    pub orders_suppressed_best1: u64,
    /// best1 only: largest number of order-eligible candidates seen in one log
    /// (1 = no burst; 0 = no log had a candidate). Always 0 in `all` mode.
    #[serde(default)]
    pub best1_max_candidates_per_log: u64,
}

type ExportedTokenPair = ([u8;20],[u8;20]);

pub struct Pipeline<'w> {
    pub cfg: &'w Config,
    pub wl: &'w RuntimeWatchlist,
    pub store: PoolStateStore,
    pub lss: LocalStateStore,
    pub rpc: Option<Box<dyn RpcClient + Send>>,
    pub stats: CompareStats,
    pub market: MarketRefs,
    pub tax_cache: TaxCache,
    pub pair_persistence: PairPersistenceTable,
    pub flashloan_caps: FlashloanCaps,
    pub v2_fee_table: V2FeeTable,
    pub clock: PipelineClock,
    #[cfg(test)]
    reference_membership_scan: bool,
    #[cfg(test)]
    candidate_probe: Vec<serde_json::Value>,

    // clock mirrors
    pub now_ns: u64,
    pub now_wall: f64,
    pub feed_head: Option<u64>,
    /// Instrumentation only (never read by decision code): ns spent in the
    /// `pump_bootstrap_results` call at the start of the last `handle_log`.
    pub last_pump_ns: u64,
    pub log_clock: Option<u64>,

    // scheduler
    rng: PyRandom,
    key_to_pid: HashMap<String, PoolId>,
    // Immutable exporter membership; ready-state filtering stays batch-local.
    pool_to_token_pairs: HashMap<PoolId,Vec<ExportedTokenPair>>,
    membership_watchlist: &'w RuntimeWatchlist,
    eager_pools: HashSet<String>,
    eager_todo: Vec<String>,
    eager_retry: Vec<String>,
    eager_retries: HashMap<String, u32>,
    eager_retry_next_at: f64,
    eager_completed: HashSet<String>,
    pub eager_bootstrap_done: bool,
    in_flight: HashSet<String>,
    queue: Vec<QueueItem>,
    queue_seq: u64,
    results: VecDeque<BootstrapResult>,
    fail_until: HashMap<String, f64>,
    pool_hits: HashMap<String, VecDeque<f64>>,
    pool_signal_counts: HashMap<String, u64>,
    pool_last_signal_time: HashMap<String, f64>,
    issued_hour_key: i64,
    issued_current_hour: u64,
    latest_fee_adj: HashMap<String, (u32, (u64, u64), u64)>,
    in_sync_req: bool,
    rpc_mode: bool,
    local2_last_quoted: HashMap<(String, String, u64), String>,
    audit_bucket_sec: i64,
    audit_bucket_count: u64,

    // market refs scheduling
    market_next_interval_s: Option<f64>,
    market_backoff_s: f64,

    pub scheduler_stats: SchedulerStats,
    pub live_mode: bool,
    pub hot_thread_rpc_calls: u64,
    pub worker_tx: Option<crossbeam_channel::Sender<WorkerJob>>,
    pub worker_rx: Option<crossbeam_channel::Receiver<WorkerResult>>,
    pub scheduled_apply_mode: bool,
    pub pending_apply_jobs: Vec<AppliedJob>,
    /// Live-shadow replay only: monotonic ns at which the live engine installed its startup eager
    /// windows. Live workers build windows with `now_ns = 0` and the install stamps the fee
    /// confirmation with this clock; the synthetic `block * 1e9` replay clock would otherwise put
    /// those timestamps far in the future (never stale). `None` keeps oracle behaviour.
    pub startup_mono_ns: Option<u64>,
    pub applied_since_last_log: Vec<AppliedJob>,
    pub next_job_id: u64,

    batch_touched_pools: Option<HashSet<PoolId>>,
    last_verified_batch: Option<(u64, u64, [u8;32], u64, f64)>,
    batch_market_changed: bool,
    worker_dirty_pools: HashSet<PoolId>,
    worker_market_dirty: bool,
    block_final_runtime_enabled: bool,
    split_scan_enabled: bool,
    background_cursor: usize,
    background_groups: Vec<Vec<PoolId>>,
    observation_group_memberships: HashMap<PoolId,Vec<usize>>,
    observation_job_id: u64,
    background_revoked: bool,
    last_hot_candidate_frame: Option<(u64,u64,[u8;32])>,
    liquidity_event_ledger: VecDeque<DecodedLog>,
    liquidity_event_ledger_bytes: usize,
    liquidity_ledger_overflowed: bool,
    liquidity_ledger_start_block: Option<u64>,
    last_completed_canonical_block: Option<u64>,

    /// Optional read-only Gate probe. Called once at each estimate entry.
    gate_in_flight_reader: Option<Arc<dyn Fn() -> bool + Send + Sync>>,
    background_admission_reader: Option<Arc<dyn Fn() -> bool + Send + Sync>>,
    /// Live engine delays a winner's local2 write until OrderPath confirms Sent.
    /// Replay and shadow retain their deterministic simulated-order behavior.
    dedup_winner_on_sent: bool,
    dedup_rule: DedupRule,

}

/// Context required to finalize and build a shadow order for a candidate signal.
pub struct OrderCandidateInputs {
    pub sig: MispriceSignal,
    pub res: rh_quote::types::LocalPrescreenResult,
    pub quote: rh_quote::types::QuoteResult,
    pub cached_tax: rh_quote::types::CachedTaxStatus,
    pub eff_hurdle: f64,
    pub eff_excess: f64,
    pub snap_c: PoolState,
    pub snap_e: PoolState,
    pub st_c_block: u64,
    pub st_e_block: u64,
    pub fee_bps_cheap_int: u32,
    pub fee_bps_expensive_int: u32,
    pub warmup: bool,
    pub dk: (String, String, u64),
    pub fp: String,
    pub t_after_judge_gates: u64,
    pub t_after_window_lookup: u64,
    pub t_after_prescreen: u64,
    pub t_after_post_gates: u64,
    /// Gate state captured immediately before this candidate's estimate.
    pub gate_in_flight_at_estimate: bool,
}

impl OrderCandidateInputs {
    #[inline]
    pub fn expected_net_usd(&self) -> f64 {
        self.res.best_net_usd.unwrap_or(0.0)
    }

    #[inline]
    pub fn direction(&self) -> u8 {
        self.res.best_dir.unwrap_or(0)
    }

    /// Deterministic preference rule for top-1 order selection per log:
    /// Among the signals of ONE log that would produce an order under the old code,
    /// build ONLY the one with the largest expected_net_usd; ties broken deterministically
    /// by (expected_net desc, pool_cheap asc, pool_expensive asc, direction asc).
    pub fn is_preferred(&self, other: &Self) -> bool {
        // 1. expected_net desc
        match other.expected_net_usd().total_cmp(&self.expected_net_usd()) {
            std::cmp::Ordering::Less => return true,
            std::cmp::Ordering::Greater => return false,
            std::cmp::Ordering::Equal => {}
        }
        // 2. pool_cheap asc
        let cheap_self = self.sig.pool_cheap.to_hex();
        let cheap_other = other.sig.pool_cheap.to_hex();
        match cheap_self.cmp(&cheap_other) {
            std::cmp::Ordering::Less => return true,
            std::cmp::Ordering::Greater => return false,
            std::cmp::Ordering::Equal => {}
        }
        // 3. pool_expensive asc
        let exp_self = self.sig.pool_expensive.to_hex();
        let exp_other = other.sig.pool_expensive.to_hex();
        match exp_self.cmp(&exp_other) {
            std::cmp::Ordering::Less => return true,
            std::cmp::Ordering::Greater => return false,
            std::cmp::Ordering::Equal => {}
        }
        // 4. direction asc
        matches!(self.direction().cmp(&other.direction()), std::cmp::Ordering::Less)
    }
}

/// Outcome of attempting to evaluate a signal candidate.
#[allow(clippy::large_enum_variant)]
pub enum SignalOutcome {
    Evaluated(ReplaySignal),
    Candidate(Box<OrderCandidateInputs>),
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum DedupRule {
    #[cfg(test)]
    Old,
    BPrime,
}

#[derive(Clone, Debug)]
#[cfg(test)]
pub struct DedupAbEvent {
    pub block: u64,
    pub log_index: u64,
    pub pair: (String, String),
    pub fingerprint: String,
    pub gate_in_flight: bool,
}

#[derive(Clone, Debug, PartialEq, Eq)]
#[cfg(test)]
pub struct DedupAbDifference {
    pub block: u64,
    pub log_index: u64,
    pub pair: (String, String),
}

/// Replay one deterministic estimate-entry schedule through old and B′ dedup rules.
#[cfg(test)]
pub fn compare_dedup_schedule(events: &[DedupAbEvent]) -> Vec<DedupAbDifference> {
    fn run(events: &[DedupAbEvent], rule: DedupRule) -> Vec<bool> {
        let mut entries = HashMap::new();
        let mut blocked = Vec::with_capacity(events.len());
        for event in events {
            let key = (event.pair.0.clone(), event.pair.1.clone(), event.block);
            let was_blocked = entries.get(&key) == Some(&event.fingerprint);
            blocked.push(was_blocked);
            if !was_blocked {
                mark_local2_dedup(&mut entries, &key, &event.fingerprint, event.block,
                    event.gate_in_flight, rule);
            }
        }
        blocked
    }
    let old = run(events, DedupRule::Old);
    let bprime = run(events, DedupRule::BPrime);
    events.iter().zip(old.iter().zip(&bprime))
        .filter(|(_, (old_blocked, new_blocked))| **old_blocked && !**new_blocked)
        .map(|(event, _)| DedupAbDifference {
            block: event.block, log_index: event.log_index, pair: event.pair.clone(),
        })
        .collect()
}

fn mark_local2_dedup(entries: &mut HashMap<(String, String, u64), String>,
    key: &(String, String, u64), fingerprint: &str, block: u64,
    gate_in_flight_at_estimate: bool, rule: DedupRule) {
    let is_bprime = match rule {
        #[cfg(test)]
        DedupRule::Old => false,
        DedupRule::BPrime => true,
    };
    if is_bprime && gate_in_flight_at_estimate { return; }
    entries.insert(key.clone(), fingerprint.to_owned());
    if entries.len() > 4096 {
        let cutoff = block.saturating_sub(8);
        entries.retain(|k, _| k.2 >= cutoff);
    }
}

impl<'w> Pipeline<'w> {
    pub fn new(
        cfg: &'w Config,
        wl: &'w RuntimeWatchlist,
        rpc: Option<Box<dyn RpcClient + Send>>,
        tax_cache: TaxCache,
        pair_persistence: PairPersistenceTable,
        eth_price_seed: Option<f64>,
    ) -> Self {
        let mut store = PoolStateStore::new(wl.pool_meta.clone());
        store.inherit_v2_swap_reserves = true;
        let mut market = MarketRefs::new(wl, false);
        market.eth_price_usd = eth_price_seed;
        // `base_fee_wei = int(args.base_fee_gwei * 1e9)` (oracle config).
        market.base_fee_wei = Some((cfg.base_fee_gwei * 1e9) as u64);
        let mut lss = LocalStateStore::new(
            LOCAL_STATE_REFRESH_S,
            LOCAL_STATE_HALF_WIDTH_WORDS,
            BootstrapMode::Batch,
            LOCAL_BOOTSTRAP_MULTICALL_MAX_SUBCALLS,
            false,
        );
        lss.strict_pinned = true;
        let rpc_mode = rpc.is_some();
        let clock = PipelineClock::new(cfg.clock);

        let mut pool_to_token_pairs:HashMap<PoolId,Vec<ExportedTokenPair>>=HashMap::new();
        for (pair,pools) in &wl.pair_to_pools {
            for pid in pools {pool_to_token_pairs.entry(*pid).or_default().push(*pair);}
        }
        let mut key_to_pid = HashMap::new();
        for pid in wl.pool_meta.keys() {
            key_to_pid.insert(pid_key(pid), *pid);
        }
        // Eager bootstrap pools: every V3/V4 pool in the pair index (Python `__init__`, local2 mode).
        let mut eager_pools: HashSet<String> = HashSet::new();
        for (_, pools) in &wl.pair_index {
            for pid in pools {
                if let Some(m) = wl.pool_meta.get(pid) {
                    // Hooked V4 pools (hooks != 0) are never bootstrapped: Python's
                    // `_request_window_async` answers "hooked_v4" for them, and the recorded oracle
                    // tapes contain no bootstrap calls for them (see P1E2_PROGRESS.md r6, note 2).
                    let hooked_v4 = m.is_v4 && m.hooks.is_some();
                    if (m.is_v3 || m.is_v4) && !hooked_v4 {
                        eager_pools.insert(pid_key(pid));
                    }
                }
            }
        }
        let mut eager_todo: Vec<String> = eager_pools.iter().cloned().collect();
        eager_todo.sort();

        Self {
            cfg,
            wl,
            store,
            lss,
            rpc,
            stats: CompareStats::default(),
            market,
            tax_cache,
            pair_persistence,
            flashloan_caps: FlashloanCaps {
                usdg: Some(U256::from(48_000_000_000_000u64)),
                usdc: Some(U256::from(48_000_000_000_000u64)),
                weth: Some(U256::from(19_000_000_000_000_000_000u128)),
            },
            v2_fee_table: V2FeeTable::default_table(),
            clock,
            now_ns: 0,
            now_wall: 1_700_000_000.0,
            feed_head: None,
            last_pump_ns: 0,
            log_clock: None,
            rng: PyRandom::new(JITTER_SEED),
            key_to_pid,
            pool_to_token_pairs,
            membership_watchlist:wl,
            #[cfg(test)]
            reference_membership_scan:false,
            #[cfg(test)]
            candidate_probe:Vec::new(),
            eager_pools,
            eager_todo,
            eager_retry: Vec::new(),
            eager_retries: HashMap::new(),
            eager_retry_next_at: 0.0,
            eager_completed: HashSet::new(),
            eager_bootstrap_done: false,
            in_flight: HashSet::new(),
            queue: Vec::new(),
            queue_seq: 0,
            results: VecDeque::new(),
            fail_until: HashMap::new(),
            pool_hits: HashMap::new(),
            pool_signal_counts: HashMap::new(),
            pool_last_signal_time: HashMap::new(),
            issued_hour_key: i64::MIN,
            issued_current_hour: 0,
            latest_fee_adj: HashMap::new(),
            in_sync_req: false,
            rpc_mode,
            local2_last_quoted: HashMap::new(),
            audit_bucket_sec: -1,
            audit_bucket_count: 0,
            market_next_interval_s: None,
            market_backoff_s: MARKET_REFS_BACKOFF_START_S,
            scheduler_stats: SchedulerStats::default(),
            live_mode: false,
            hot_thread_rpc_calls: 0,
            worker_tx: None,
            worker_rx: None,
            scheduled_apply_mode: false,
            pending_apply_jobs: Vec::new(),
            startup_mono_ns: None,
            applied_since_last_log: Vec::new(),
            next_job_id: 1,

            batch_touched_pools: None,
            last_verified_batch: None,
            batch_market_changed: false,
            worker_dirty_pools: HashSet::new(),
            worker_market_dirty: false,
            block_final_runtime_enabled: false,
            split_scan_enabled: false,
            background_cursor: 0,
            background_groups: Vec::new(),
            observation_group_memberships: HashMap::new(),
            observation_job_id: 0,
            background_revoked: true,
            last_hot_candidate_frame: None,
            liquidity_event_ledger: VecDeque::new(),
            liquidity_event_ledger_bytes: 0,
            liquidity_ledger_overflowed: false,
            liquidity_ledger_start_block: None,
            last_completed_canonical_block: None,

            gate_in_flight_reader: None,
            background_admission_reader: None,
            dedup_winner_on_sent: false,
            dedup_rule: DedupRule::BPrime,

        }
    }

    pub fn set_worker_channels(
        &mut self,
        tx: crossbeam_channel::Sender<WorkerJob>,
        rx: crossbeam_channel::Receiver<WorkerResult>,
    ) {
        self.worker_tx = Some(tx);
        self.worker_rx = Some(rx);
        self.live_mode = true;
        self.rpc_mode = true;
    }

    /// Explicit opt-in for the runtime adapter after it has established canonical batch seals.
    /// The default stays false so live mode cannot accidentally switch from per-log decisions.
    pub fn enable_block_final_runtime(&mut self, trusted_start_block: u64) {
        self.block_final_runtime_enabled = true;
        self.liquidity_ledger_start_block = Some(trusted_start_block);
    }

    /// Opt in to canonical-log-only hot evaluation. Background admission is separate;
    /// enabling this alone intentionally does not claim complete cold-pair coverage.
    pub fn set_split_scan_enabled(&mut self, enabled: bool) {
        self.split_scan_enabled = enabled;
        if enabled && self.background_groups.is_empty() {
            let groups:std::collections::BTreeSet<_>=self.wl.pair_to_pools.values().map(|pools|{
                let mut pools=pools.clone();pools.sort();pools.dedup();pools
            }).filter(|pools|pools.len()>1).collect();
            self.background_groups=groups.into_iter().collect();
            for (index,group) in self.background_groups.iter().enumerate(){
                for pool in group { self.observation_group_memberships.entry(*pool).or_default().push(index); }
            }
        }
    }

    /// Stable ordinal identities are bound to this immutable startup universe.
    pub fn background_group_universe(&self) -> serde_json::Value {
        serde_json::json!({"record":"t023c_group_universe","schema_version":2,"groups":self.background_groups.iter().enumerate()
            .map(|(id,pools)|serde_json::json!({"group_id":id,"pools":pools.iter().map(pid_key).collect::<Vec<_>>()})).collect::<Vec<_>>()})
    }

    /// Read-only denominator: state-ready with original coverage proof; excludes neither
    /// fees nor profitability. No tick contents are traversed and no solver is invoked.
    pub fn background_group_observation(&self, hot:&BlockEvaluation) -> serde_json::Value {
        let mut hot_groups=HashSet::new();
        for (a,b) in &hot.evaluated_pairs {
            if let (Some(left),Some(right))=(self.observation_group_memberships.get(a),self.observation_group_memberships.get(b)) {
                for id in left { if right.binary_search(id).is_ok(){hot_groups.insert(*id);} }
            }
        }
        let mut ready=Vec::new(); let mut cold=Vec::new();
        for (id,group) in self.background_groups.iter().enumerate() {
            let mut state_count=0usize;let mut coverage_valid=true;
            for pool in group {
                if self.store.states.contains_key(pool) {
                    state_count+=1;
                    coverage_valid &= self.pair_window_coverage_error(hot.block,pool,pool).is_none();
                }
            }
            if state_count>=2 && coverage_valid {
                ready.push(id);if !hot_groups.contains(&id){cold.push(id);}
            }
        }
        serde_json::json!({"coverage_ready_group_count":ready.len(),"coverage_ready_group_ids":ready,
            "cold_eligible_group_count":cold.len(),"cold_eligible_group_ids":cold,
            "denominator":"store-ready-and-original-coverage-only"})
    }

    pub fn canonical_touched_observation(&self, pools:&[PoolId]) -> serde_json::Value {
        let windows:Vec<_>=pools.iter().filter_map(|pool|self.lss.windows.get(&pid_key(pool))
            .map(|window|serde_json::json!({"pool":pid_key(pool),"tick_len":window.window.ticks.len()}))).collect();
        serde_json::json!({"touched_pool_count":pools.len(),"touched_window_count":windows.len(),"touched_windows":windows})
    }

    /// Independent reference classification from decoded canonical logs and current Store.
    pub fn canonical_pair_closure_for_logs(&self, logs:&[DecodedLog]) -> Vec<(PoolId,PoolId)> {
        let touched=logs.iter().map(Self::log_pool_id).filter(|pid|self.wl.pool_meta.contains_key(pid)).collect();
        self.touched_pair_closure(&touched)
    }

    /// Initialize once outside the measured hot loop. This copies only immutable configuration;
    /// subsequent jobs carry bounded pair inputs and never clone the full mutable Store.
    pub fn spawn_background_pair_worker(&self) -> std::io::Result<crate::background_scan::BackgroundScan<BackgroundPairSnapshot,BackgroundPairResult>> {
        let cfg=self.cfg.clone(); let wl=self.wl.clone();
        crate::background_scan::BackgroundScan::spawn(move |snapshot:BackgroundPairSnapshot| snapshot.evaluate(&cfg,&wl))
    }

    pub fn revoke_background_frame(&mut self) { self.background_revoked=true; }

    #[allow(clippy::type_complexity)]
    fn background_group_resources(&self,pairs:&[(PoolId,PoolId)])
        -> (TaxCache,PairPersistenceTable,V2FeeTable,Vec<String>,Vec<String>,Vec<[u8;20]>) {
        let mut tax=TaxCache::default();let mut persistence=PairPersistenceTable::default();let mut fees=V2FeeTable::default();
        let pid_keys:std::collections::BTreeMap<_,_>=pairs.iter().flat_map(|(a,b)|[*a,*b]).collect::<std::collections::BTreeSet<_>>().into_iter().map(|pid|(pid,pid_key(&pid))).collect();
        let mut persistence_keys=Vec::with_capacity(pairs.len());
        for (a,b) in pairs {
            let key=PairPersistenceTable::make_pair_key(&pid_keys[a],&pid_keys[b]);
            if let Some(entry)=self.pair_persistence.entries.get(&key){persistence.entries.insert(key.clone(),entry.clone());}
            persistence_keys.push(key);
        }
        let mut tax_keys=std::collections::BTreeSet::new();let mut factories=std::collections::BTreeSet::new();
        // Collect each pool exactly once; never repeat its token cache work for every pair.
        for pid in pairs.iter().flat_map(|(a,b)|[*a,*b]).collect::<std::collections::BTreeSet<_>>() {
            let meta=&self.wl.pool_meta[&pid];
            if let Some(factory)=meta.factory {
                factories.insert(factory);
                if let Some(entry)=self.v2_fee_table.factories.get(&factory){fees.factories.insert(factory,entry.clone());}
            }
            let (kind,recipient)=if meta.is_v4 {("V4_POOLMANAGER","0x8366a39cc670b4001a1121b8f6a443a643e40951".into())}
                else if meta.is_v3 {("V3_POOL",pid_key(&pid))}else{("V2_PAIR",pid_key(&pid))};
            let state=&self.store.states[&pid];
            for token in [state.pair.0,state.pair.1] {
                let key=format!("{}|{}|{}",format_address(&token).to_lowercase(),kind,recipient);
                if let Some(entry)=self.tax_cache.tax_results.get(&key){tax.tax_results.insert(key.clone(),entry.clone());}
                tax_keys.insert(key);
            }
        }
        (tax,persistence,fees,tax_keys.into_iter().collect(),persistence_keys,factories.into_iter().collect())
    }

    fn background_group_dedup_keys(&self,pairs:&[(PoolId,PoolId)]) -> Vec<(String,String,u64)> {
        let names:std::collections::BTreeMap<_,_>=pairs.iter().flat_map(|(a,b)|[*a,*b])
            .collect::<std::collections::BTreeSet<_>>().into_iter().map(|pid|(pid,pid_key(&pid))).collect();
        pairs.iter().filter_map(|(a,b)|{
            let block=self.store.states.get(a)?.block_number.max(self.store.states.get(b)?.block_number);
            let (a,b)=(&names[a],&names[b]);Some(if a<=b{(a.clone(),b.clone(),block)}else{(b.clone(),a.clone(),block)})
        }).collect()
    }

    #[cfg(test)]
    fn background_group_dedup(&self,pairs:&[(PoolId,PoolId)]) -> HashMap<(String,String,u64),String> {
        self.background_group_dedup_keys(pairs).into_iter().filter_map(|key|
            self.local2_last_quoted.get(&key).map(|value|(key,value.clone()))).collect()
    }

    fn charge_local_audit_budget(&mut self,charge:u64) -> bool {
        let bucket=self.now_mono() as i64;
        if self.audit_bucket_sec!=bucket{self.audit_bucket_sec=bucket;self.audit_bucket_count=0;}
        if self.audit_bucket_count.saturating_add(charge)>LOCAL_AUDIT_MAX_PER_SEC{return false;}
        self.audit_bucket_count+=charge; true
    }

    fn background_dependencies_match(&self,deps:&BackgroundDependencies,_pairs:&[(PoolId,PoolId)])->bool {
        if deps.cfg_identity!=self.cfg as *const Config as usize||deps.wl_identity!=self.wl as *const RuntimeWatchlist as usize
            ||deps.now_ns!=self.now_ns||deps.now_wall.to_bits()!=self.now_wall.to_bits()
            ||deps.clock_mode!=self.clock.mode||deps.clock_ns!=self.clock.now_ns||deps.clock_wall.to_bits()!=self.clock.now_wall.to_bits()
            ||deps.quote_clock_ns!=self.clock.quote_clock.ns.load(std::sync::atomic::Ordering::Relaxed)
            ||deps.feed_head!=self.current_feed_head()||!market_bits_eq(&deps.market,&self.market)
            ||deps.flash!=self.flashloan_caps||deps.dedup_keys.iter().any(|key|deps.dedup_entries.get(key)!=self.local2_last_quoted.get(key)){return false;}
        for (pid,old) in &deps.states {
            let Some(now)=self.store.states.get(pid)else{return false};
            if old!=now||old.price.to_bits()!=now.price.to_bits()||old.updated_wall_utc.to_bits()!=now.updated_wall_utc.to_bits()
                ||!float_bits_eq(old.block_to_local_latency_ms,now.block_to_local_latency_ms){return false;}
        }
        // Include absent windows, not just present ones: installation is a dependency change.
        for (pid,_) in &deps.states {
            let key=pid_key(pid);let old=deps.windows.iter().find(|(k,_)|k==&key).map(|(_,w)|w);
            match(old,self.lss.windows.get(&key)){
                (None,None)=>{},(Some(a),Some(b)) if a==b&&a.refresh_jitter.to_bits()==b.refresh_jitter.to_bits()=>{},_=>return false,
            }
        }
        for key in &deps.tax_keys {
            match(deps.tax.tax_results.get(key),self.tax_cache.tax_results.get(key)){
                (None,None)=>{},(Some(a),Some(b)) if json_bits_eq(a,b)=>{},_=>return false,
            }
        }
        for key in &deps.persistence_keys {
            if !persistence_bits_eq(deps.persistence.entries.get(key),self.pair_persistence.entries.get(key)){return false;}
        }
        deps.factories.iter().all(|factory|deps.fees.factories.get(factory)==self.v2_fee_table.factories.get(factory))
    }

    /// Rotate one complete cold exporter token group per call. Capture contains only
    /// that group's ready states/windows and exact resources. Group size and capture
    /// cost must be measured as part of hot latency; no all-store deep clone is taken.
    pub fn prepare_background_pair(&mut self, anchor:&DecodedLog, hot:&BlockEvaluation)
        -> Option<BackgroundPairSnapshot> {
        if !self.split_scan_enabled || self.background_revoked
            || self.gate_in_flight_reader.as_ref().is_some_and(|gate|gate())
            || self.background_admission_reader.as_ref().is_some_and(|ready|!ready()) { return None; }
        let (epoch,block,hash,_,_)=self.last_verified_batch?;
        if block!=hot.block || hash!=hot.block_hash || anchor.block!=block{return None;}
        if hot.candidate_count>0 { self.last_hot_candidate_frame=Some((epoch,block,hash)); }
        if self.background_groups.is_empty(){return None;}
        for _ in 0..self.background_groups.len() {
            let group_id=self.background_cursor%self.background_groups.len();
            let group=&self.background_groups[group_id];
            self.background_cursor=self.background_cursor.wrapping_add(1);
            let pools:Vec<_>=group.iter().copied().filter(|pid|self.store.states.contains_key(pid)).collect();
            let mut pairs=Vec::new();
            for i in 0..pools.len(){for j in i+1..pools.len(){pairs.push((pools[i],pools[j]));}}
            if pairs.is_empty() || pairs.iter().any(|pair|hot.evaluated_pairs.contains(pair)){continue;}
            // An incomplete member invalidates this complete group; never silently select Best1
            // from a proof-incomplete subset of the same exporter token group.
            if pairs.iter().any(|(a,b)|self.pair_window_coverage_error(block,a,b).is_some()){continue;}
            let states=pools.iter().map(|pid|(*pid,self.store.states[pid].clone())).collect();
            let windows=pools.iter().filter_map(|pid|self.lss.windows.get(&pid_key(pid)).map(|win|(pid_key(pid),win.clone()))).collect();
            let (tax,persistence,fees,tax_keys,persistence_keys,factories)=self.background_group_resources(&pairs);
            let dedup_keys=self.background_group_dedup_keys(&pairs);
            let dedup_entries=dedup_keys.iter().filter_map(|key|self.local2_last_quoted.get(key).map(|value|(key.clone(),value.clone()))).collect();
            self.observation_job_id=self.observation_job_id.wrapping_add(1);
            return Some(BackgroundPairSnapshot {group_id,job_id:self.observation_job_id,
                fence:crate::background_scan::WorkerFence{epoch,block,block_hash:hash},pairs,anchor:anchor.clone(),
                dependencies:Arc::new(BackgroundDependencies {
                    states,windows,market:self.market.clone(),tax,persistence,fees,flash:self.flashloan_caps.clone(),
                    tax_keys,persistence_keys,factories,now_ns:self.now_ns,now_wall:self.now_wall,
                    feed_head:self.current_feed_head(),clock_ns:self.clock.now_ns,clock_wall:self.clock.now_wall,
                    quote_clock_ns:self.clock.quote_clock.ns.load(std::sync::atomic::Ordering::Relaxed),
                    cfg_identity:self.cfg as *const Config as usize,wl_identity:self.wl as *const RuntimeWatchlist as usize,dedup_entries,dedup_keys,clock_mode:self.clock.mode,
                }),captured_real_ns:rh_hotpath::clock::mono_ns(),audit_bucket:(self.audit_bucket_sec,self.audit_bucket_count),
            });
        }
        None
    }

    pub fn set_background_admission_reader(&mut self,ready:Arc<dyn Fn()->bool+Send+Sync>) {
        self.background_admission_reader=Some(ready);
    }

    fn background_tail_guard(&self,fence:&crate::background_scan::WorkerFence,captured_real_ns:u64)
        -> Result<(), &'static str> {
        let current=self.last_verified_batch.map(|(epoch,block,block_hash,_,_)|
            crate::background_scan::WorkerFence{epoch,block,block_hash});
        if self.background_revoked || current.as_ref().is_none_or(|current|!fence.matches(current)){return Err("background frame revoked after verification");}
        if self.live_mode && (rh_hotpath::node::node_source_invalid()||rh_hotpath::node::latest_node_head()>fence.block){return Err("background source advanced after verification");}
        if rh_hotpath::clock::mono_ns().saturating_sub(captured_real_ns)>50_000_000{return Err("background result TTL exceeded");}
        if self.gate_in_flight_reader.as_ref().is_some_and(|gate|gate()){return Err("background Gate in flight");}
        if self.background_admission_reader.as_ref().is_some_and(|ready|!ready()){return Err("background owner source/Gate unavailable");}
        Ok(())
    }

    /// Sole owner admission; the worker never signs, sends or mutates shared dedup.
    /// Current-frame-only is intentionally conservative: old-block results are dropped.
    pub fn admit_background_pair(&mut self, result:BackgroundPairResult) -> Result<Vec<ReplaySignal>, &'static str> {
        if !self.split_scan_enabled || self.background_revoked{return Err("background source revoked");}
        let Some((epoch,block,hash,_,_))=self.last_verified_batch else{return Err("no canonical frame");};
        if !result.fence.matches(&crate::background_scan::WorkerFence{epoch,block,block_hash:hash}){return Err("stale background frame");}
        if self.live_mode && (rh_hotpath::node::node_source_invalid() || rh_hotpath::node::latest_node_head()>block){return Err("background source/head advanced");}
        if rh_hotpath::clock::mono_ns().saturating_sub(result.captured_real_ns)>50_000_000{return Err("background result TTL exceeded");}
        if self.last_hot_candidate_frame==Some((epoch,block,hash)){return Err("hot candidate has priority");}
        if self.gate_in_flight_reader.as_ref().is_some_and(|gate|gate()){return Err("background Gate in flight");}
        if !self.background_dependencies_match(&result.dependencies,&result.pairs){return Err("background dependency changed");}
        let age=rh_hotpath::clock::mono_ns().saturating_sub(result.captured_real_ns);
        let receipt_ns=if self.live_mode{rh_hotpath::clock::mono_ns()}else{self.now_ns.saturating_add(age)};
        if self.current_feed_head().unwrap_or(block).saturating_sub(block)>self.cfg.max_quote_lag_blocks{return Err("background quote lag stale");}
        for pid in result.pairs.iter().flat_map(|(a,b)|[*a,*b]).collect::<std::collections::BTreeSet<_>>() {
            if self.is_v3_onchain_fee_pool(&pid) {
                let fresh=self.lss.windows.get(&pid_key(&pid)).is_some_and(|w|w.window.initialized
                    && w.window.onchain_fee_pips.is_some()
                    && w.window.fee_last_confirmed_monotonic_ns.is_some_and(|stamp|
                        (receipt_ns as i128-stamp as i128)<= (V3_ONCHAIN_FEE_MAX_AGE_S*1e9) as i128));
                if !fresh{return Err("background fee freshness expired");}
            }
        }
        if result.pairs.iter().any(|(a,b)|self.pair_window_coverage_error(block,a,b).is_some()){return Err("background coverage invalid");}
        let mut signals=result.signals;
        if !self.charge_local_audit_budget(result.audit_charge){return Err("background owner audit budget exhausted");}
        for ticket in signals.iter().filter_map(|signal|signal.local2_dedup_ticket.as_ref()).chain(result.suppressed.iter()) {
            if self.local2_dedup_blocks(&ticket.dk,&ticket.fingerprint){return Err("background dedup unchanged");}
        }
        // Dependency/coverage/dedup work can be expensive; never commit on only the earlier
        // entry probe. Recheck the authoritative owner and live clock immediately before writes.
        self.background_tail_guard(&result.fence,result.captured_real_ns)?;
        let final_receipt_ns=if self.live_mode{rh_hotpath::clock::mono_ns()}else{
            self.now_ns.saturating_add(rh_hotpath::clock::mono_ns().saturating_sub(result.captured_real_ns))};
        for pid in result.pairs.iter().flat_map(|(a,b)|[*a,*b]).collect::<std::collections::BTreeSet<_>>() {
            if self.is_v3_onchain_fee_pool(&pid) && self.lss.windows.get(&pid_key(&pid))
                .is_none_or(|w|w.window.fee_last_confirmed_monotonic_ns.is_none_or(|stamp|
                    (final_receipt_ns as i128-stamp as i128)>(V3_ONCHAIN_FEE_MAX_AGE_S*1e9) as i128)) {
                return Err("background fee freshness expired");
            }
        }
        self.background_tail_guard(&result.fence,result.captured_real_ns)?;
        for signal in &mut signals {
            if !self.dedup_winner_on_sent {
                if let Some(ticket)=signal.local2_dedup_ticket.take(){self.record_local2_order_sent(ticket);}
            }
        }
        for ticket in result.suppressed {self.record_local2_order_sent(ticket);}
        Ok(signals)
    }

    // ------------------------------------------------------------------ clock

    /// Python `DeterministicClock.set_block_and_index`.
    pub fn set_clock(&mut self, block: u64, log_index: u64) {
        self.clock.set_clock(block, log_index);
        self.now_ns = self.clock.now_ns();
        self.now_wall = self.clock.now_wall();
    }

    /// Install the read-only Gate probe used at each estimate entry.
    pub fn set_gate_in_flight_reader(&mut self, reader: Arc<dyn Fn() -> bool + Send + Sync>) {
        self.gate_in_flight_reader = Some(reader);
    }

    /// Configure live winner dedup to be committed only after a successful OrderPath send.
    pub fn set_winner_dedup_on_sent(&mut self, enabled: bool) {
        self.dedup_winner_on_sent = enabled;
    }

    /// Record the exact opportunity carried from estimate entry after OrderPath returned Sent.
    pub fn record_local2_order_sent(&mut self, ticket: Local2DedupTicket) {
        mark_local2_dedup(
            &mut self.local2_last_quoted,
            &ticket.dk,
            &ticket.fingerprint,
            ticket.block,
            false,
            self.dedup_rule,
        );
    }

    #[cfg(test)]
    fn set_dedup_rule(&mut self, rule: DedupRule) {
        self.dedup_rule = rule;
    }

    fn local2_dedup_blocks(&self, key: &(String, String, u64), fingerprint: &str) -> bool {
        self.local2_last_quoted.get(key).is_some_and(|entry| entry == fingerprint)
    }

    /// Test-mock observation for proving the exact estimate ticket was committed after OrderPath::Sent.
    #[cfg(all(feature = "test-mock", debug_assertions))]
    pub fn local2_ticket_is_committed(&self, ticket: &Local2DedupTicket) -> bool {
        self.local2_last_quoted.get(&ticket.dk) == Some(&ticket.fingerprint)
    }

    /// `time.monotonic()` under the clock.
    #[inline]
    pub fn now_mono(&self) -> f64 {
        self.clock.now_mono()
    }

    #[inline]
    pub fn in_flight_count(&self) -> usize {
        self.in_flight.len()
    }

    #[inline]
    fn utc_hour_key(&self) -> i64 {
        (self.now_wall / 3600.0).floor() as i64
    }

    #[inline]
    fn current_feed_head(&self) -> Option<u64> {
        self.feed_head.or(self.log_clock)
    }

    pub fn tape_miss_count(&self) -> u64 {
        self.rpc.as_ref().map(|r| r.miss_count()).unwrap_or(0)
    }

    pub fn tape_fallback_stats(&self) -> (u64, u64) {
        self.rpc.as_ref().map(|r| r.tape_fallback_stats()).unwrap_or((0, 0))
    }

    pub fn tape_has_ids(&self) -> bool {
        self.rpc.as_ref().map(|r| r.tape_has_ids()).unwrap_or(false)
    }

    // --------------------------------------------------------------- helpers

    fn is_v3_onchain_fee_pool(&self, pid: &PoolId) -> bool {
        match (self.wl.pool_meta.get(pid), self.wl.pool_props.get(pid)) {
            (Some(m), Some(p)) if m.is_v3 => p
                .venue
                .as_ref()
                .map(|v| {
                    let v = v.trim().to_lowercase();
                    !v.is_empty() && self.wl.v3_onchain_venues.contains(&v)
                })
                .unwrap_or(false),
            _ => false,
        }
    }

    fn v3_onchain_fee_enabled(&self) -> bool {
        !self.wl.v3_onchain_venues.is_empty()
    }

    // ------------------------------------------------------ scheduler (hits)

    fn record_pool_signal_hit(&mut self, key: &str) {
        let now = self.now_mono();
        let dq = self.pool_hits.entry(key.to_string()).or_default();
        dq.push_back(now);
        let cut = now - HOT_POOL_WINDOW_SECONDS;
        while dq.front().is_some_and(|&t| t < cut) {
            dq.pop_front();
        }
    }

    fn pool_hot_score(&mut self, key: &str) -> usize {
        let now = self.now_mono();
        match self.pool_hits.get_mut(key) {
            None => 0,
            Some(dq) => {
                let cut = now - HOT_POOL_WINDOW_SECONDS;
                while dq.front().is_some_and(|&t| t < cut) {
                    dq.pop_front();
                }
                dq.len()
            }
        }
    }

    /// Python `_HotPoolQueue.get`: hottest pool first, FIFO among equals.
    fn queue_get(&mut self) -> Option<QueueItem> {
        if self.queue.is_empty() {
            return None;
        }
        let keys: Vec<String> = self.queue.iter().map(|q| q.key.clone()).collect();
        let mut best_i = 0usize;
        let mut best: Option<(usize, std::cmp::Reverse<u64>)> = None;
        for (i, k) in keys.iter().enumerate() {
            let sc = self.pool_hot_score(k);
            let cand = (sc, std::cmp::Reverse(self.queue[i].seq));
            if best.as_ref().is_none_or(|b| cand > *b) {
                best = Some(cand);
                best_i = i;
            }
        }
        Some(self.queue.remove(best_i))
    }

    // ------------------------------------------------- scheduler (request)

    /// Python `SignalPipeline._request_window_async` (the original: never blocks, never issues RPC).
    fn request_window_async_inner(
        &mut self,
        pid: &PoolId,
        current_block: Option<u64>,
        force: bool,
    ) -> ReqStatus {
        if !self.rpc_mode && !self.live_mode {
            return ReqStatus::Disabled;
        }
        let wl = self.wl;
        let meta: &PoolMeta = match wl.pool_meta.get(pid) {
            Some(m) => m,
            None => return ReqStatus::NoKey,
        };
        let (is_v3, is_v4) = (meta.is_v3, meta.is_v4);
        if !is_v3 && !is_v4 {
            return ReqStatus::NotTickPool;
        }
        if is_v4 && meta.hooks.is_some() {
            return ReqStatus::HookedV4;
        }
        let key = pid_key(pid);
        if key.is_empty() {
            return ReqStatus::NoKey;
        }
        self.record_pool_signal_hit(&key);
        if self.in_flight.contains(&key) {
            return ReqStatus::InFlight;
        }
        let refresh_s = if self.is_v3_onchain_fee_pool(pid) {
            Some(V3_ONCHAIN_FEE_REFRESH_S)
        } else {
            None
        };
        if !force && !self.lss.needs_refresh(&key, None, refresh_s, self.now_ns) {
            return ReqStatus::Fresh;
        }
        if meta.fee.is_none() || (is_v4 && meta.tick_spacing.is_none()) {
            return ReqStatus::NoFeeOrTickSpacing;
        }
        if self.fail_until.get(&key).copied().unwrap_or(0.0) > self.now_mono() {
            self.scheduler_stats.skipped_cooldown += 1;
            return ReqStatus::Cooldown;
        }
        let cur_hr = self.utc_hour_key();
        if self.issued_hour_key != cur_hr {
            self.issued_hour_key = cur_hr;
            self.issued_current_hour = 0;
        }
        if self.issued_current_hour >= LOCAL_BOOTSTRAP_REQUEST_CAP {
            return ReqStatus::Cap;
        }
        if self.queue.len() >= LOCAL_BOOTSTRAP_QUEUE_MAX {
            return ReqStatus::QueueFull;
        }
        let head = self.current_feed_head();
        let pinned = match head {
            Some(h) if h > 0 => h,
            _ => match current_block {
                Some(b) if b > 0 => b,
                _ => return ReqStatus::NoPinnedBlock,
            },
        };
        if let Some(old) = self.lss.windows.get(&key) {
            if old.window.applied_event_max_block >= pinned {
                return ReqStatus::HeadBehindAppliedEvents;
            }
        }
        self.in_flight.insert(key.clone());
        self.queue_seq += 1;
        self.queue.push(QueueItem {
            seq: self.queue_seq,
            key,
            pid: *pid,
            pinned_hint: pinned,
        });
        ReqStatus::Queued
    }

    /// The oracle's `_sync_request_window_async` wrapper: request, and (when not already inside a
    /// synchronous drain) drain the queue inline.
    pub fn request_window_async(
        &mut self,
        pid: &PoolId,
        current_block: Option<u64>,
        force: bool,
    ) -> ReqStatus {
        let res = self.request_window_async_inner(pid, current_block, force);
        *self
            .scheduler_stats
            .requests_by_status
            .entry(format!("{res:?}"))
            .or_insert(0) += 1;
        if res == ReqStatus::Queued && !self.in_sync_req {
            if self.live_mode {
                if let Some(tx) = &self.worker_tx {
                    while let Some(item) = self.queue.pop() {
                        if let Some(meta) = self.wl.pool_meta.get(&item.pid) {
                            let job_id = self.next_job_id;
                            self.next_job_id += 1;
                            let _ = tx.try_send(WorkerJob::Bootstrap {
                                id: Some(job_id),
                                key: item.key,
                                pid: item.pid,
                                meta: meta.clone(),
                                pinned: item.pinned_hint,
                                proxied: true,
                                head: self.current_feed_head(),
                                cap_remaining: None,
                            });
                        }
                    }
                }
            } else if self.scheduled_apply_mode {
                self.queue.clear();
            } else {
                self.in_sync_req = true;
                self.drain_and_execute_bootstrap_sync(current_block);
                self.in_sync_req = false;
            }
        }
        res
    }

    // --------------------------------------------------- scheduler (execute)

    fn exec_bootstrap_job(
        &mut self,
        key: &str,
        pid: &PoolId,
        pinned: u64,
        proxied: bool,
    ) -> BootstrapResult {
        if self.live_mode {
            self.hot_thread_rpc_calls += 1;
            panic!("zero RPC calls issued from the hot thread in live mode: attempted call for {}", key);
        }
        self.hot_thread_rpc_calls += 1;
        let meta = match self.wl.pool_meta.get(pid) {
            Some(m) => m.clone(),
            None => {
                return BootstrapResult {
                    key: key.to_string(),
                    win: None,
                    calls: 0,
                    pinned,
                    err: Some("KeyError".to_string()),
                }
            }
        };
        let head = self.current_feed_head();
        let cap_remaining = if proxied {
            let cur_hr = self.utc_hour_key();
            if self.issued_hour_key != cur_hr {
                self.issued_hour_key = cur_hr;
                self.issued_current_hour = 0;
            }
            Some(LOCAL_BOOTSTRAP_REQUEST_CAP.saturating_sub(self.issued_current_hour))
        } else {
            None
        };
        // Live workers always build windows with `now_ns = 0` (see rh_engine worker_pool).
        let now_ns = if self.startup_mono_ns.is_some() { 0 } else { self.now_ns };
        let rpc = match self.rpc.as_mut() {
            Some(r) => &mut **r,
            None => {
                return BootstrapResult {
                    key: key.to_string(),
                    win: None,
                    calls: 0,
                    pinned,
                    err: Some("OracleNoNetwork".to_string()),
                }
            }
        };
        let job_id = self.next_job_id;
        self.next_job_id += 1;
        rpc.set_call_id(Some(job_id));
        let (res, calls) = execute_bootstrap_job_with_rpc(
            rpc,
            key,
            &meta,
            pinned,
            proxied,
            head,
            now_ns,
            cap_remaining,
        );
        rpc.set_call_id(None);
        if proxied {
            self.issued_current_hour += calls;
        }
        res
    }

    /// Python `_drain_and_execute_bootstrap_sync`.
    fn drain_and_execute_bootstrap_sync(&mut self, current_block: Option<u64>) {
        while let Some(item) = self.queue_get() {
            let head_now = self.current_feed_head();
            let mut pinned = match head_now {
                Some(h) if h > 0 => h,
                _ => item.pinned_hint,
            };
            if pinned == 0 {
                if let Some(b) = current_block {
                    pinned = b;
                }
            }
            let cur_hr = self.utc_hour_key();
            if self.issued_hour_key != cur_hr {
                self.issued_hour_key = cur_hr;
                self.issued_current_hour = 0;
            }
            let result = if self.issued_current_hour >= LOCAL_BOOTSTRAP_REQUEST_CAP {
                BootstrapResult {
                    key: item.key.clone(),
                    win: None,
                    calls: 0,
                    pinned,
                    err: Some("REQUEST_CAP_REACHED".to_string()),
                }
            } else {
                self.exec_bootstrap_job(&item.key, &item.pid, pinned, true)
            };
            self.results.push_back(result);
            self.pump_bootstrap_results();
        }
    }

    pub fn take_applied_jobs(&mut self) -> Vec<AppliedJob> {
        std::mem::take(&mut self.applied_since_last_log)
    }

    pub fn apply_recorded_jobs(&mut self, jobs: &[AppliedJob]) {
        if jobs.is_empty() {
            return;
        }
        let mut rpc_opt = self.rpc.take();
        for job in jobs {
            self.applied_since_last_log.push(job.clone());
            match job {
                AppliedJob::Bootstrap { id, key, pinned, proxied } => {
                    if let Some(rpc) = rpc_opt.as_mut() {
                        let pid = self.key_to_pid.get(key).copied();
                        if let Some(pid) = pid {
                            if let Some(meta) = self.wl.pool_meta.get(&pid).cloned() {
                                rpc.set_call_id(*id);
                                let (res, _) = execute_bootstrap_job_with_rpc(
                                    &mut **rpc,
                                    key,
                                    &meta,
                                    *pinned,
                                    *proxied,
                                    self.current_feed_head(),
                                    0,
                                    None,
                                );
                                rpc.set_call_id(None);
                                self.install_result(res);
                            }
                        }
                    }
                }
                AppliedJob::MarketRefs { id, base_fee_wei, wall } => {
                    if self.batch_touched_pools.is_some() && rpc_opt.is_some() { self.batch_market_changed = true; }
                    else if rpc_opt.is_some() { self.worker_market_dirty = true; }
                    if let Some(rpc) = rpc_opt.as_mut() {
                        rpc.set_call_id(*id);
                        let call_res = rpc.call_raw("eth_gasPrice", &[]);
                        rpc.set_call_id(None);
                        let fee = match call_res {
                            Ok((Some(hex_s), _)) => {
                                let clean = hex_s.strip_prefix("0x").unwrap_or(&hex_s);
                                u64::from_str_radix(clean, 16).ok()
                            }
                            _ => None,
                        };
                        let resolved_fee = fee.or(*base_fee_wei);
                        match resolved_fee {
                            Some(wei) => {
                                self.market.base_fee_wei = Some(wei);
                                self.market.base_fee_source = Some("eth_gasPrice".to_string());
                                self.market_next_interval_s = None;
                                self.market_backoff_s = MARKET_REFS_BACKOFF_START_S;
                            }
                            None => {
                                let now = self.now_mono();
                                self.market.last_refresh_mono = Some(now);
                                let backoff = self.market_backoff_s;
                                self.market_next_interval_s = Some(backoff);
                                self.market_backoff_s = self.cfg.market_refs_interval.min(backoff * 2.0);
                            }
                        }
                        self.market.last_refreshed_at_utc = Some(*wall);
                    }
                }
            }
        }
        self.rpc = rpc_opt;
    }

    /// Python `pump_bootstrap_results`.
    pub fn pump_bootstrap_results(&mut self) {
        if self.scheduled_apply_mode {
            let jobs = std::mem::take(&mut self.pending_apply_jobs);
            self.apply_recorded_jobs(&jobs);
        }
        if !self.rpc_mode && !self.live_mode {
            return;
        }
        if self.live_mode {
            if let Some(rx) = &self.worker_rx {
                while let Ok(res) = rx.try_recv() {
                    match res {
                        WorkerResult::Bootstrap { id, res: r } => {
                            self.applied_since_last_log.push(AppliedJob::Bootstrap {
                                id,
                                key: r.key.clone(),
                                pinned: r.pinned,
                                proxied: true,
                            });
                            self.results.push_back(r);
                        }
                        WorkerResult::MarketRefs { id, base_fee_wei, wall } => {
                            if self.batch_touched_pools.is_some() { self.batch_market_changed = true; }
                            else { self.worker_market_dirty = true; }
                            self.applied_since_last_log.push(AppliedJob::MarketRefs {
                                id,
                                base_fee_wei: base_fee_wei.as_ref().ok().copied(),
                                wall,
                            });
                            match base_fee_wei {
                                Ok(wei) => {
                                    self.market.base_fee_wei = Some(wei);
                                    self.market.base_fee_source = Some("eth_gasPrice".to_string());
                                    self.market_next_interval_s = None;
                                    self.market_backoff_s = MARKET_REFS_BACKOFF_START_S;
                                }
                                Err(_) => {
                                    let now = self.now_mono();
                                    self.market.last_refresh_mono = Some(now);
                                    let backoff = self.market_backoff_s;
                                    self.market_next_interval_s = Some(backoff);
                                    self.market_backoff_s = self.cfg.market_refs_interval.min(backoff * 2.0);
                                }
                            }
                            self.market.last_refreshed_at_utc = Some(wall);
                        }
                    }
                }
            }
        }
        while let Some(r) = self.results.pop_front() {
            self.install_result(r);
        }
        self.pump_eager_bootstrap_queue();
        if !self.eager_pools.is_empty() && !self.eager_bootstrap_done {
            let completed = self.eager_completed.len();
            let total = self.eager_pools.len();
            let queue_empty = self.queue.is_empty();
            if completed >= total
                || (self.eager_todo.is_empty() && self.in_flight.is_empty() && queue_empty)
            {
                self.eager_bootstrap_done = true;
            }
        }
    }

    fn install_result(&mut self, r: BootstrapResult) {
        let key = r.key.clone();
        self.in_flight.remove(&key);
        let old_initialized = self.lss.windows.get(&key).map(|w| w.window.initialized);
        let applying_batch = self.batch_touched_pools.is_some();
        let pid = self.key_to_pid.get(&key).copied();
        if let Some(pid) = pid { self.worker_dirty_pools.insert(pid); }
        if let (Some(touched), Some(pid)) = (self.batch_touched_pools.as_mut(), pid) {
            touched.insert(pid); // Installed result, never a pending request/queue entry.
        }
        match r.win {
            Some(mut win) if win.initialized => {
                if self.eager_pools.contains(&key) {
                    self.eager_completed.insert(key.clone());
                }
                let jit = LOCAL_STATE_REFRESH_JITTER.max(0.0);
                let refresh_jitter = if jit > 0.0 {
                    1.0 + self.rng.uniform(-jit, jit)
                } else {
                    1.0
                };
                self.scheduler_stats.jobs_ok += 1;
                self.fail_until.remove(&key);
                let mut fee_event_id: Option<(u64, u64)> = None;
                if let Some(pid) = pid {
                    if self.is_v3_onchain_fee_pool(&pid) {
                        win.onchain_fee_margin_pips = V3_ONCHAIN_FEE_MARGIN_PIPS as i32;
                        if win.onchain_fee_pips.is_some() {
                            win.fee_last_confirmed_monotonic_ns = Some(self.now_ns);
                            win.fee_source = "onchain_fee()".to_string();
                        }
                        if let Some(&(adj_fee, adj_evt, adj_time)) = self.latest_fee_adj.get(&key) {
                            if win.pinned_block.is_none_or(|p| adj_evt.0 >= p) {
                                win.onchain_fee_pips = Some(adj_fee);
                                win.fee_source = "fee_event".to_string();
                                win.fee_last_confirmed_monotonic_ns = Some(adj_time);
                                fee_event_id = Some(adj_evt);
                            }
                        }
                    }
                    // Window snapshot -> pool state override (Python: `st.block_number <= pinned`).
                    if let Some(st) = self.store.states.get_mut(&pid) {
                        if let Some(pinned) = win.pinned_block.filter(|&p| p > 0) {
                            // In batch mode an installed snapshot cannot overwrite state
                            // already derived from an actual log; legacy override is unchanged.
                            if st.block_number <= pinned && (!applying_batch || st.log_index.is_none()) {
                                if win.sqrt_price_x96.is_some() && win.tick.is_some() {
                                    st.sqrt_price_x96 = win.sqrt_price_x96;
                                    st.tick = win.tick;
                                    if win.liquidity.is_some() {
                                        st.liquidity = win.liquidity;
                                    }
                                    st.block_number = pinned;
                                    st.log_index = None;
                                    self.scheduler_stats.window_state_overrides += 1;
                                } else if win.liquidity.is_some() {
                                    st.liquidity = win.liquidity;
                                }
                            }
                        }
                    }
                }
                let mut lw = LocalWindow::new(win);
                lw.refresh_jitter = refresh_jitter;
                lw.last_fee_event_id = fee_event_id;
                lw.covered_through_block = lw.window.pinned_block;
                lw.coverage_valid = !self.block_final_runtime_enabled;
                self.lss.windows.insert(key.clone(), lw);
                if let Some(pinned) = self.lss.windows.get(&key).and_then(|w| w.window.pinned_block) {
                    let mut replay_complete = !self.liquidity_ledger_overflowed;
                    if self.liquidity_ledger_overflowed {
                        self.lss.windows.get_mut(&key).unwrap().covered_through_block = None;
                    } else {
                        let replay: Vec<_> = self.liquidity_event_ledger.iter()
                            .filter(|event| event.block > pinned && Self::liquidity_event_pool_key(event).as_deref() == Some(key.as_str()))
                            .cloned().collect();
                        for event in replay {
                            let topics: Vec<String> = event.topics.iter().map(|t| format!("0x{}", hex::encode(t))).collect();
                            let data = format!("0x{}", hex::encode(&event.data));
                            let address = format_address(&event.address);
                            let applied = self.lss.try_apply_liquidity_event(&topics, &data, &address,
                                Some(event.block), Some(event.log_index as i64), None, None);
                            replay_complete &= applied;
                        }
                        let window = self.lss.windows.get_mut(&key).unwrap();
                        window.coverage_valid = replay_complete && self.liquidity_ledger_start_block.is_some_and(|start| pinned >= start);
                        if !window.coverage_valid { window.covered_through_block = None; }
                    }
                    if !applying_batch
                        && !self.liquidity_ledger_overflowed
                        && replay_complete
                        && self.lss.windows.get(&key).is_some_and(|w| w.coverage_valid)
                    {
                        if let Some(completed) = self.last_completed_canonical_block.filter(|b| *b >= pinned) {
                            self.lss.windows.get_mut(&key).unwrap().covered_through_block = Some(completed);
                        }
                    }
                }
            }
            other => {
                self.scheduler_stats.jobs_failed += 1;
                if self.eager_pools.contains(&key) && self.key_to_pid.contains_key(&key) {
                    let n = self.eager_retries.get(&key).copied().unwrap_or(0);
                    if n < EAGER_RETRY_MAX && !self.eager_retry.contains(&key) {
                        self.eager_retries.insert(key.clone(), n + 1);
                        self.eager_retry.push(key.clone());
                        self.eager_retry_next_at = 0.0;
                    }
                }
                let cd_jit = LOCAL_BOOTSTRAP_COOLDOWN_JITTER.max(0.0);
                let u = self.rng.uniform(0.0, cd_jit);
                self.fail_until.insert(
                    key.clone(),
                    self.now_mono() + LOCAL_BOOTSTRAP_COOLDOWN_S * (1.0 + u),
                );
                // A failed REFRESH keeps the old good window; a failed first bootstrap records the
                // uninitialized window (its init_reason shows up in estimate reasons).
                if let Some(win) = other {
                    if old_initialized != Some(true) {
                        self.lss.windows.insert(key, LocalWindow::new(win));
                    }
                }
            }
        }
    }

    /// Python `_pump_eager_bootstrap_queue`.
    fn pump_eager_bootstrap_queue(&mut self) {
        if (self.eager_todo.is_empty() && self.eager_retry.is_empty())
            || (!self.rpc_mode && !self.live_mode)
        {
            return;
        }
        let head = match self.current_feed_head() {
            Some(h) => h,
            None => return,
        };
        let batch_limit = (LOCAL_BOOTSTRAP_QUEUE_MAX / 2).max(1);
        if !self.eager_todo.is_empty() && self.queue.len() < batch_limit {
            let counts = self.pool_signal_counts.clone();
            let times = self.pool_last_signal_time.clone();
            self.eager_todo.sort_by(|a, b| {
                let ka = (
                    counts.get(a).copied().unwrap_or(0),
                    times.get(a).copied().unwrap_or(0.0),
                );
                let kb = (
                    counts.get(b).copied().unwrap_or(0),
                    times.get(b).copied().unwrap_or(0.0),
                );
                kb.0.cmp(&ka.0)
                    .then(kb.1.partial_cmp(&ka.1).unwrap_or(std::cmp::Ordering::Equal))
            });
            while !self.eager_todo.is_empty() && self.queue.len() < batch_limit {
                let key = self.eager_todo.remove(0);
                if let Some(pid) = self.key_to_pid.get(&key).copied() {
                    self.request_window_async(&pid, Some(head), false);
                }
            }
        }
        let now = self.now_mono();
        if self.eager_retry.is_empty() || now < self.eager_retry_next_at {
            return;
        }
        let mut budget = self.eager_retry.len();
        while budget > 0 && !self.eager_retry.is_empty() && self.queue.len() < batch_limit {
            budget -= 1;
            let key = self.eager_retry.remove(0);
            if let Some(pid) = self.key_to_pid.get(&key).copied() {
                if self.request_window_async(&pid, Some(head), false) == ReqStatus::Cooldown {
                    self.eager_retry.push(key);
                }
            }
        }
        let due: Vec<f64> = self
            .eager_retry
            .iter()
            .map(|k| self.fail_until.get(k).copied().unwrap_or(0.0))
            .collect();
        self.eager_retry_next_at = due.into_iter().fold(f64::INFINITY, f64::min);
        if !self.eager_retry_next_at.is_finite() {
            self.eager_retry_next_at = 0.0;
        }
    }

    /// Python `run_eager_bootstrap` (oracle): bootstrap every eager pool pinned to `first_block`,
    /// results committed in sorted pool-key order.
    pub fn run_eager_bootstrap(&mut self, first_block: u64) {
        self.set_clock(first_block, 0);
        if let Some(t) = self.startup_mono_ns {
            // Installs below stamp fee confirmations with the live engine's startup clock.
            self.clock.now_ns = t;
            self.now_ns = t;
        }
        self.feed_head = Some(first_block);
        self.log_clock = Some(first_block);
        if !self.rpc_mode || self.eager_pools.is_empty() {
            return;
        }
        while (!self.eager_todo.is_empty() || !self.eager_retry.is_empty())
            && !self.eager_bootstrap_done
        {
            let mut batch: Vec<String> = Vec::new();
            batch.append(&mut self.eager_todo);
            batch.append(&mut self.eager_retry);
            let mut uniq: Vec<String> = Vec::new();
            let mut seen: HashSet<String> = HashSet::new();
            for k in batch {
                if seen.insert(k.clone()) {
                    uniq.push(k);
                }
            }
            uniq.sort();
            if uniq.is_empty() {
                break;
            }
            let mut results: Vec<BootstrapResult> = Vec::new();
            for key in &uniq {
                let pid = match self.key_to_pid.get(key).copied() {
                    Some(p) => p,
                    None => continue,
                };
                results.push(self.exec_bootstrap_job(key, &pid, first_block, false));
            }
            self.scheduler_stats.eager_attempted += results.len() as u64;
            results.sort_by_key(|r| r.key.to_lowercase());
            for r in results {
                self.results.push_back(r);
            }
            self.pump_bootstrap_results();
            if self.eager_todo.is_empty() && self.eager_retry.is_empty() {
                break;
            }
        }
        if !self.eager_bootstrap_done {
            self.eager_bootstrap_done = true;
        }
        self.scheduler_stats.eager_completed_after_round1 = self.eager_completed.len() as u64;
    }

    /// Startup eager bootstrap for live mode: pins all eager pools to `head_block`
    /// and enqueues them to the worker pool off the hot path.
    pub fn startup_eager_bootstrap_live(&mut self, head_block: u64) {
        if self.block_final_runtime_enabled {
            self.liquidity_ledger_start_block = Some(head_block);
        }
        self.set_clock(head_block, 0);
        self.feed_head = Some(head_block);
        self.log_clock = Some(head_block);
        if !self.rpc_mode || self.eager_pools.is_empty() {
            return;
        }
        if let Some(tx) = &self.worker_tx {
            let mut todo = self.eager_todo.clone();
            todo.sort();
            self.scheduler_stats.eager_attempted += todo.len() as u64;
            for key in todo {
                if let Some(pid) = self.key_to_pid.get(&key).copied() {
                    if let Some(meta) = self.wl.pool_meta.get(&pid) {
                        let job_id = self.next_job_id;
                        self.next_job_id += 1;
                        self.in_flight.insert(key.clone());
                        let _ = tx.send(WorkerJob::Bootstrap {
                            id: Some(job_id),
                            key,
                            pid,
                            meta: meta.clone(),
                            pinned: head_block,
                            proxied: false,
                            head: Some(head_block),
                            cap_remaining: None,
                        });
                    }
                }
            }
            self.eager_todo.clear();
        }
    }

    // ------------------------------------------------- fee adjustment events

    /// Python `_try_apply_fee_adjustment_event` (Ramses V3 `FeeAdjustment(uint24,uint24)`).
    /// Returns true when the log was a decodable FeeAdjustment (absorbed, price path skipped).
    fn try_apply_fee_adjustment_event(&mut self, dl: &DecodedLog) -> bool {
        if !self.v3_onchain_fee_enabled() {
            return false;
        }
        // decode_v3_fee_adjustment_log
        if dl.topics.first() != Some(&RAMSES_V3_FEE_ADJUSTMENT_TOPIC) {
            return false;
        }
        if dl.data.len() < 64 {
            return false;
        }
        let new_fee_u = U256::from_be_slice(&dl.data[32..64]);
        if new_fee_u.is_zero() || new_fee_u >= U256::from(1_000_000u64) {
            return false;
        }
        let new_fee = new_fee_u.as_limbs()[0] as u32;
        let pid = PoolId::Address(dl.address);
        let key = pid_key(&pid);
        if !self.wl.pool_meta.contains_key(&pid) || !self.is_v3_onchain_fee_pool(&pid) {
            return true;
        }
        let evt_id = (dl.block, dl.log_index);
        let now_ns = self.now_ns;
        if let Some(w) = self.lss.windows.get(&key) {
            if w.window.initialized {
                if let Some(p) = w.window.pinned_block {
                    if evt_id.0 <= p {
                        return true;
                    }
                }
                if let Some(last) = w.last_fee_event_id {
                    if evt_id <= last {
                        return true;
                    }
                }
            }
        }
        if let Some(prev) = self.latest_fee_adj.get(&key) {
            if evt_id <= prev.1 {
                return true;
            }
        }
        self.latest_fee_adj.insert(key.clone(), (new_fee, evt_id, now_ns));
        if let Some(w) = self.lss.windows.get_mut(&key) {
            if w.window.initialized {
                w.window.onchain_fee_pips = Some(new_fee);
                w.window.fee_source = "fee_event".to_string();
                w.window.fee_last_confirmed_monotonic_ns = Some(now_ns);
                w.last_fee_event_id = Some(evt_id);
            }
        }
        self.scheduler_stats.v3_fee_events_applied += 1;
        true
    }

    // ------------------------------------------------------------ handle_log

    pub fn log_pool_id(dl: &DecodedLog) -> PoolId {
        if dl.address == V4_POOL_MANAGER_ADDRESS && dl.topics.len() > 1 {
            PoolId::V4(dl.topics[1])
        } else {
            PoolId::Address(dl.address)
        }
    }

    /// Python `handle_log` (as driven by `process_single_log`).
    pub fn apply_log_state(&mut self, dl: &DecodedLog) -> LogOutcome {
        self.apply_log_state_at(dl, None)
    }

    fn apply_log_state_at(&mut self, dl: &DecodedLog, application_clock: Option<(u64, f64)>) -> LogOutcome {
        let blk = dl.block;
        let idx = dl.log_index;
        if let Some((ns, wall)) = application_clock {
            self.clock.now_ns = ns; self.clock.now_wall = wall;
            self.clock.quote_clock.ns.store(ns, std::sync::atomic::Ordering::Relaxed);
        } else {
            self.clock.set_from_log(blk, idx, dl.recv_ns, dl.recv_wall);
        }
        self.now_ns = self.clock.now_ns();
        self.now_wall = self.clock.now_wall();
        self.feed_head = Some(blk);
        self.log_clock = Some(blk);

        // Instrumentation only: time spent applying worker results at the start of a log.
        let t_pump0 = rh_hotpath::clock::mono_ns();
        self.pump_bootstrap_results();
        self.last_pump_ns = rh_hotpath::clock::mono_ns().saturating_sub(t_pump0);

        let fee_applied_before = self.scheduler_stats.v3_fee_events_applied;
        if self.try_apply_fee_adjustment_event(dl) {
            if self.scheduler_stats.v3_fee_events_applied > fee_applied_before {
                if let Some(touched) = self.batch_touched_pools.as_mut() { touched.insert(Self::log_pool_id(dl)); }
            }
            return LogOutcome::FeeAdjustment;
        }

        // Mint / Burn / ModifyLiquidity
        if dl
            .topics
            .first()
            .is_some_and(|t| t == &V3_MINT_TOPIC || t == &V3_BURN_TOPIC || t == &V4_MODIFY_LIQUIDITY_TOPIC)
        {
            let topics_hex: Vec<String> = dl
                .topics
                .iter()
                .map(|t| format!("0x{}", hex::encode(t)))
                .collect();
            let data_hex = format!("0x{}", hex::encode(&dl.data));
            let addr_hex = format_address(&dl.address);
            let decodable =
                LocalStateStore::decode_v3_mint_or_burn_log(&topics_hex, &data_hex, &addr_hex)
                    .is_some()
                    || LocalStateStore::decode_v4_modify_liquidity_log(&topics_hex, &data_hex)
                        .is_some();
            if decodable {
                let pool_id = Self::log_pool_id(dl);
                if self.block_final_runtime_enabled {
                    const LEDGER_MAX_EVENTS: usize = 100_000;
                    const LEDGER_MAX_BYTES: usize = 64 * 1024 * 1024;
                    let event_bytes = dl.data.len().saturating_add(dl.topics.len().saturating_mul(32)).saturating_add(128);
                    if self.liquidity_event_ledger.len() >= LEDGER_MAX_EVENTS
                        || self.liquidity_event_ledger_bytes.saturating_add(event_bytes) > LEDGER_MAX_BYTES {
                        self.liquidity_ledger_overflowed = true;
                        self.liquidity_event_ledger.clear();
                        self.liquidity_event_ledger_bytes = 0;
                    } else if !self.liquidity_ledger_overflowed {
                        self.liquidity_event_ledger.push_back(dl.clone());
                        self.liquidity_event_ledger_bytes += event_bytes;
                    }
                }
                let pool_state = self.store.states.get_mut(&pool_id);
                let applied = self.lss.try_apply_liquidity_event(
                    &topics_hex,
                    &data_hex,
                    &addr_hex,
                    Some(blk),
                    Some(idx as i64),
                    None,
                    pool_state,
                );
                if applied {
                    if let Some(touched) = self.batch_touched_pools.as_mut() { touched.insert(pool_id); }
                }
                return LogOutcome::Liquidity;
            }
        }

        let log_ref = LogRef {
            address: dl.address,
            topics: dl.topics.clone(),
            data: &dl.data,
            block: blk,
            log_index: idx,
            tx_index: dl.tx_index,
            removed: dl.removed,
            tx_hash: dl.tx_hash,
        };
        let stale_before = self.store.skipped_stale_out_of_order;
        let updated_pool = self
            .store
            .update_from_log_with_wall(&log_ref, self.now_ns, self.now_wall)
            .map(|s| s.pool);
        let pool = match updated_pool {
            Some(p) => p,
            None => {
                let reason = if self.store.skipped_stale_out_of_order > stale_before {
                    "stale_out_of_order"
                } else if self.wl.pool_meta.contains_key(&PoolId::Address(dl.address)) {
                    // Python: `(log.get("address") or "").lower() in pipeline.watchlist` -- for V4
                    // logs the address is the PoolManager, which is never a watchlist key.
                    "undecodable"
                } else {
                    "unknown_pool"
                };
                return LogOutcome::NotApplied { reason };
            }
        };

        // _note_block
        if self.log_clock.is_none_or(|c| blk > c) {
            self.log_clock = Some(blk);
        }

        LogOutcome::Applied { pool, signals: Vec::new() }
    }

    /// Legacy per-log entry point: state, evaluation, then market refresh in the original order.
    pub fn handle_log(&mut self, dl: &DecodedLog) -> LogOutcome {
        let outcome = self.apply_log_state(dl);
        let LogOutcome::Applied { pool, .. } = outcome else { return outcome; };
        let signals = self.evaluate_updated_pool(pool, dl);
        self.maybe_refresh_market_refs();
        LogOutcome::Applied { pool, signals }
    }

    fn evaluate_updated_pool(&mut self, pool: PoolId, dl: &DecodedLog) -> Vec<ReplaySignal> {
        let blk = dl.block;
        let idx = dl.log_index;
        let updated_pair = self.store.states.get(&pool).map(|s| s.pair);
        let mut signals: Vec<ReplaySignal> = Vec::new();
        if let Some(pair) = updated_pair {
            if let Some(others) = self.wl.pair_to_pools.get(&pair) {
                match self.cfg.orders_per_log {
                    OrdersPerLog::All => {
                        for other in others.iter() {
                            if *other == pool {
                                continue;
                            }
                            if !self.store.states.contains_key(other) {
                                continue;
                            }
                            if let Some(sig) = self.try_signal(&pool, other, dl) {
                                signals.push(sig);
                            }
                        }
                    }
                    OrdersPerLog::Best1 => {
                        let mut outcomes: Vec<SignalOutcome> = Vec::new();
                        let mut cand_indices: Vec<usize> = Vec::new();

                        for other in others.iter() {
                            if *other == pool {
                                continue;
                            }
                            if !self.store.states.contains_key(other) {
                                continue;
                            }
                            if let Some(res) = self.try_signal_candidate(&pool, other, dl) {
                                match res {
                                    SignalOutcome::Evaluated(sig) => {
                                        outcomes.push(SignalOutcome::Evaluated(sig));
                                    }
                                    SignalOutcome::Candidate(cand) => {
                                        let out_idx = outcomes.len();
                                        outcomes.push(SignalOutcome::Candidate(cand));
                                        cand_indices.push(out_idx);
                                    }
                                }
                            }
                        }

                        let n_cand = cand_indices.len() as u64;
                        if n_cand > self.scheduler_stats.best1_max_candidates_per_log {
                            self.scheduler_stats.best1_max_candidates_per_log = n_cand;
                        }
                        if n_cand > 1 {
                            self.scheduler_stats.orders_suppressed_best1 += n_cand - 1;
                        }
                        if cand_indices.is_empty() {
                            for out in outcomes {
                                if let SignalOutcome::Evaluated(s) = out {
                                    signals.push(s);
                                }
                            }
                        } else if cand_indices.len() == 1 {
                            let single_idx = cand_indices[0];
                            for (i, out) in outcomes.into_iter().enumerate() {
                                match out {
                                    SignalOutcome::Evaluated(s) => signals.push(s),
                                    SignalOutcome::Candidate(c) => {
                                        debug_assert_eq!(i, single_idx);
                                        signals.push(self.build_candidate_order(*c, blk, idx));
                                    }
                                }
                            }
                        } else {
                            // Multiple candidates: pick the single best candidate deterministically
                            let mut best_cand_pos = 0; // index into cand_indices
                            for (pos, &idx_in_outcomes) in cand_indices.iter().enumerate().skip(1) {
                                if let SignalOutcome::Candidate(cand) = &outcomes[idx_in_outcomes] {
                                    let best_idx_in_outcomes = cand_indices[best_cand_pos];
                                    if let SignalOutcome::Candidate(best_cand) = &outcomes[best_idx_in_outcomes] {
                                        if cand.is_preferred(best_cand) {
                                            best_cand_pos = pos;
                                        }
                                    }
                                }
                            }
                            let winner_outcome_idx = cand_indices[best_cand_pos];

                            for (i, out) in outcomes.into_iter().enumerate() {
                                match out {
                                    SignalOutcome::Evaluated(s) => signals.push(s),
                                    SignalOutcome::Candidate(c) => {
                                        if i == winner_outcome_idx {
                                            signals.push(self.build_candidate_order(*c, blk, idx));
                                        } else {
                                            signals.push(self.build_suppressed_candidate_signal(*c));
                                        }
                                    }
                                }
                            }
                        }
                    }
                }
            }
        }

        signals
    }

    /// Explicit opt-in batch API. It cannot be reached by the legacy runner or a head event.
    /// Best1 here chooses one winner across this closed batch, unlike legacy per-log Best1.
    pub fn evaluate_verified_batch(
        &mut self,
        batch: crate::block_batch::VerifiedBlockBatch,
    ) -> Result<BlockEvaluation, &'static str> {
        self.apply_verified_batch_mode(batch, true)
    }

    /// Apply a fully verified canonical batch during startup catch-up without exposing any
    /// candidate evaluation. State, window jobs, market refs and dirty closure still advance.
    pub fn apply_verified_batch_state_only(
        &mut self,
        batch: crate::block_batch::VerifiedBlockBatch,
    ) -> Result<BlockEvaluation, &'static str> {
        self.apply_verified_batch_mode(batch, false)
    }

    fn apply_verified_batch_mode(
        &mut self,
        batch: crate::block_batch::VerifiedBlockBatch,
        evaluate_candidates: bool,
    ) -> Result<BlockEvaluation, &'static str> {
        self.background_revoked=true;
        if self.batch_touched_pools.is_some() { return Err("nested block evaluation"); }
        // Runtime integration must first own cross-batch worker dirty sets and epoch revocation.
        if self.live_mode && !self.block_final_runtime_enabled { return Err("live block-final adapter not enabled"); }
        if self.live_mode && !matches!(batch.scope(), crate::block_batch::CompletionScope::CanonicalFilteredLogs { .. }) {
            return Err("live block-final requires canonical filtered-log proof");
        }
        if !self.pending_apply_jobs.is_empty() { return Err("unassigned pending recorded jobs"); }
        if self.rpc_mode && !self.scheduled_apply_mode && !self.live_mode {
            return Err("block-final evaluation requires recorded or asynchronous worker scheduling");
        }
        if !self.scheduled_apply_mode && batch.logs().iter().any(|entry| !entry.applied_jobs.is_empty()) {
            return Err("recorded jobs require scheduled apply mode");
        }
        if let Some((epoch, block, _hash, ns, wall)) = self.last_verified_batch {
            if batch.epoch() != epoch { return Err("epoch change requires explicit runtime resync"); }
            if batch.block() <= block { return Err("duplicate or descending block batch"); }
            if matches!(batch.scope(), crate::block_batch::CompletionScope::CanonicalFilteredLogs { .. })
                && batch.block() != block.saturating_add(1) {
                return Err("canonical block batch gap requires explicit resync");
            }
            if batch.completed_ns() <= ns || batch.completed_wall() < wall { return Err("batch completion clock regression"); }
        }
        let (mut application_ns, mut application_wall) = self.last_verified_batch
            .map(|(_,_,_,ns,wall)| (ns,wall)).unwrap_or((0,0.0));
        self.last_verified_batch = Some((batch.epoch(),batch.block(),batch.block_hash(),batch.completed_ns(),batch.completed_wall()));
        let mut result = BlockEvaluation {
            block: batch.block(), block_hash: batch.block_hash(), scope: batch.scope().clone(),
            completed_ns: batch.completed_ns(), applied_logs: 0, touched_pools: Vec::new(),
            evaluated_pairs: Vec::new(), signals: Vec::new(), candidate_count: 0, suppressed_best1: 0,
            pair_traces: Vec::new(),
            three_leg_eval: None,
        };
        self.batch_touched_pools = Some(HashSet::new());
        self.batch_market_changed = false;
        // Worker completions are part of this batch's state boundary, even for a complete empty
        // canonical response. Legacy still pumps only at its original per-log points.
        self.pump_bootstrap_results();
        // Empty canonical responses are valid, but do not fabricate an anchor log/tx identity.
        let Some(anchor) = batch.logs().last().map(|entry| entry.log.clone()) else {
            let touched = self.batch_touched_pools.take().unwrap();
            self.worker_dirty_pools.extend(touched.iter().copied());
            if self.batch_market_changed { self.worker_market_dirty = true; }
            // Empty blocks have no quote anchor. Keep worker changes pending until a later real
            // log provides candidate context; do not consume dirty bits without evaluating pairs.
            self.batch_market_changed = false;
            result.touched_pools = touched.into_iter().collect();
            result.touched_pools.sort();
            if self.block_final_runtime_enabled {
                self.advance_window_coverage(batch.block())?;
                self.last_completed_canonical_block = Some(batch.block());
            }
            return Ok(result);
        };
        // Capture canonical decoded identities independently of worker completion dirtiness.
        // FeeAdjustment and liquidity events return early without LogOutcome::Applied but
        // still touch a real pool. V4 identities are topic-derived PoolIds, not raw addresses.
        let canonical_touched: HashSet<_> = batch.logs().iter()
            .map(|entry| Self::log_pool_id(&entry.log))
            .filter(|pool| self.wl.pool_meta.contains_key(pool))
            .collect();
        for entry in batch.logs() {
            if self.scheduled_apply_mode { self.pending_apply_jobs = entry.applied_jobs.clone(); }
            // Preserve raw acquisition stamps while using a separate monotonic application
            // clock: the next block may arrive during the previous block's RPC verification.
            application_ns = application_ns.max(entry.log.recv_ns.unwrap());
            application_wall = application_wall.max(entry.log.recv_wall.unwrap());
            if let LogOutcome::Applied { pool, .. } = self.apply_log_state_at(&entry.log, Some((application_ns, application_wall))) {
                self.batch_touched_pools.as_mut().unwrap().insert(pool);
                result.applied_logs += 1;
                // Explicit batch mode advances market scheduling after state application. Legacy
                // still refreshes only after the original per-log evaluation/early-return rules.
                self.maybe_refresh_market_refs();
            }
        }
        let mut touched = self.batch_touched_pools.take().unwrap();
        touched.extend(std::mem::take(&mut self.worker_dirty_pools));
        if self.worker_market_dirty { self.batch_market_changed = true; self.worker_market_dirty = false; }
        if self.split_scan_enabled && evaluate_candidates {
            // Worker and global market updates still update the store, but do not create
            // latency-sensitive work unrelated to the actual canonical log identities.
            touched = canonical_touched;
        } else if self.batch_market_changed {
            touched.extend(self.store.states.keys().copied());
        }
        self.batch_market_changed = false;
        result.touched_pools = touched.iter().copied().collect();
        result.touched_pools.sort();
        let pairs = self.touched_pair_closure(&touched);
        let mut blocked_pairs = Vec::new();
        if self.block_final_runtime_enabled {
            self.advance_window_coverage(batch.block())?;
            for (a,b) in &pairs {
                if let Some(reason)=self.pair_window_coverage_error(batch.block(),a,b) {
                    blocked_pairs.push(((*a,*b),reason));
                    self.worker_dirty_pools.insert(*a);
                    self.worker_dirty_pools.insert(*b);
                }
            }
            self.last_completed_canonical_block = Some(batch.block());
        }
        self.now_ns = batch.completed_ns(); self.now_wall = batch.completed_wall();
        self.clock.now_ns = self.now_ns; self.clock.now_wall = self.now_wall;
        self.clock.quote_clock.ns.store(self.now_ns, std::sync::atomic::Ordering::Relaxed);
        if !evaluate_candidates {
            // Every applied worker or log change remains dirty until the first post-catch-up
            // candidate-bearing batch can close over it. Preserve a market-wide refresh too.
            self.worker_dirty_pools.extend(touched.iter().copied());
            self.worker_dirty_pools.extend(pairs.iter().flat_map(|(a, b)| [*a, *b]));
            self.worker_market_dirty |= self.batch_market_changed;
            self.batch_market_changed = false;
            return Ok(result);
        }
        result.evaluated_pairs = pairs.clone();
        let fingerprint_cache = BatchPairFingerprintCache::new(self, &pairs);
        for ((a,b),reason) in &blocked_pairs {
            result.pair_traces.push(PairEvaluationTrace { pair:fingerprint_cache.trace_pair(a,b), outcome:PairEvaluationOutcome::Unknown,
                final_state_fingerprint:fingerprint_cache.pair_fingerprint(a,b), gate_summary:Some("block-final pair proof unavailable".into()), gate_reason:Some((*reason).into()) });
        }
        // Only membership accelerates; preserve ordered blocked traces and pair traversal.
        let blocked_membership:HashSet<_>=blocked_pairs.iter().map(|(pair,_)|*pair).collect();
        #[cfg(test)]
        let pairs=if self.reference_membership_scan {
            pairs.into_iter().filter(|(a,b)|!blocked_pairs.iter().any(|((x,y),_)|x==a&&y==b)).collect()
        }else{pairs.into_iter().filter(|pair|!blocked_membership.contains(pair)).collect::<Vec<_>>()};
        #[cfg(not(test))]
        let pairs:Vec<_>=pairs.into_iter().filter(|pair|!blocked_membership.contains(pair)).collect();
        // No synthetic block timestamp or new fake log identity: the anchor is a real batch log,
        // while evaluation time is separately the verified completion time.
        match self.cfg.orders_per_log {
            OrdersPerLog::All => {
                for (a, b) in pairs {
                    let fp = fingerprint_cache.pair_fingerprint(&a, &b);
                    match self.try_signal_candidate(&a, &b, &anchor) {
                        None => result.pair_traces.push(PairEvaluationTrace { pair: fingerprint_cache.trace_pair(&a, &b), outcome: PairEvaluationOutcome::Unknown,
                            final_state_fingerprint: fp, gate_summary: None, gate_reason: Some("not exposed by try_signal_candidate".into()) }),
                        Some(SignalOutcome::Evaluated(signal)) => {
                            result.pair_traces.push(PairEvaluationTrace { pair: fingerprint_cache.trace_pair(&a, &b), outcome: PairEvaluationOutcome::EvaluatedSignal,
                                final_state_fingerprint: fp, gate_summary: Some(signal.gate_outcome.clone()), gate_reason: Some(signal.gate_outcome.clone()) });
                            if signal.order.is_some() { result.candidate_count += 1; }
                            result.signals.push(signal);
                        }
                        Some(SignalOutcome::Candidate(candidate)) => {
                            #[cfg(test)]
                            self.record_candidate_probe(&candidate);
                            let signal = self.build_candidate_order(*candidate, anchor.block, anchor.log_index);
                            result.pair_traces.push(PairEvaluationTrace { pair: fingerprint_cache.trace_pair(&a, &b), outcome: PairEvaluationOutcome::Candidate,
                                final_state_fingerprint: fp, gate_summary: Some(signal.gate_outcome.clone()), gate_reason: None });
                            if signal.order.is_some() { result.candidate_count += 1; }
                            result.signals.push(signal);
                        }
                    }
                }
            }
            OrdersPerLog::Best1 => {
                let mut outcomes = Vec::new(); let mut candidates = Vec::new(); let mut trace_for_outcome = Vec::new();
                for (a, b) in pairs {
                    let fp = fingerprint_cache.pair_fingerprint(&a, &b);
                    let pair = fingerprint_cache.trace_pair(&a, &b);
                    if let Some(outcome) = self.try_signal_candidate(&a, &b, &anchor) {
                        #[cfg(test)]
                        if let SignalOutcome::Candidate(c)=&outcome {self.record_candidate_probe(c);}
                        if matches!(outcome, SignalOutcome::Candidate(_)) { candidates.push(outcomes.len()); }
                        let initial = match &outcome { SignalOutcome::Candidate(_) => PairEvaluationOutcome::Candidate,
                            SignalOutcome::Evaluated(_) => PairEvaluationOutcome::EvaluatedSignal };
                        result.pair_traces.push(PairEvaluationTrace { pair, outcome: initial, final_state_fingerprint: fp,
                            gate_summary: match &outcome { SignalOutcome::Evaluated(s) => Some(s.gate_outcome.clone()), _ => None }, gate_reason: None });
                        trace_for_outcome.push(result.pair_traces.len()-1);
                        outcomes.push(outcome);
                    } else {
                        result.pair_traces.push(PairEvaluationTrace { pair, outcome: PairEvaluationOutcome::Unknown, final_state_fingerprint: fp,
                            gate_summary: None, gate_reason: Some("not exposed by try_signal_candidate".into()) });
                    }
                }
                result.candidate_count = candidates.len();
                result.suppressed_best1 = candidates.len().saturating_sub(1);
                let winner = candidates.iter().copied().reduce(|best, next| {
                    match (&outcomes[next], &outcomes[best]) {
                        (SignalOutcome::Candidate(a), SignalOutcome::Candidate(b)) if a.is_preferred(b) => next,
                        _ => best,
                    }
                });
                for (index, outcome) in outcomes.into_iter().enumerate() {
                    match outcome {
                        SignalOutcome::Evaluated(signal) => result.signals.push(signal),
                        SignalOutcome::Candidate(candidate) if Some(index) == winner =>
                            {
                                result.pair_traces[trace_for_outcome[index]].outcome = PairEvaluationOutcome::Candidate;
                                let signal = self.build_candidate_order(*candidate, anchor.block, anchor.log_index);
                                result.pair_traces[trace_for_outcome[index]].gate_summary = Some(signal.gate_outcome.clone());
                                result.signals.push(signal)
                            },
                        SignalOutcome::Candidate(candidate) => {
                            result.pair_traces[trace_for_outcome[index]].outcome = PairEvaluationOutcome::Best1Suppressed;
                            let signal = self.build_suppressed_candidate_signal(*candidate);
                            result.pair_traces[trace_for_outcome[index]].gate_summary = Some(signal.gate_outcome.clone());
                            result.signals.push(signal)
                        },
                    }
                }
            }
        }
        if self.cfg.enable_three_leg {
            let tri_eval = self.evaluate_touched_three_leg_with_provenance(
                &touched,
                self.cfg.max_three_leg_budget,
                ruint::aliases::U256::from(10u128.pow(18)),
                None,
                Some((batch.block(), batch.block_hash(), batch.epoch())),
                "CANONICAL_BLOCK_FINAL",
            );
            result.three_leg_eval = Some(tri_eval);
        }
        if self.split_scan_enabled && result.candidate_count>0 {
            self.last_hot_candidate_frame=Some((batch.epoch(),batch.block(),batch.block_hash()));
        }
        self.background_revoked=false;
        Ok(result)
    }


    fn advance_window_coverage(&mut self, block: u64) -> Result<(), &'static str> {
        if self.liquidity_ledger_overflowed { return Err("liquidity event ledger capacity exceeded; canonical resync required"); }
        let start = self.liquidity_ledger_start_block.ok_or("missing trusted window coverage start")?;
        for window in self.lss.windows.values_mut() {
            if let Some(pinned) = window.window.pinned_block.filter(|p| *p > 0) {
                if pinned >= start && pinned <= block && window.window.initialized && window.coverage_valid {
                    window.covered_through_block = Some(block);
                } else if pinned < start || pinned > block || !window.coverage_valid {
                    window.covered_through_block = None;
                }
            }
        }
        Ok(())
    }

    fn pair_window_coverage_error(&self, block: u64, a: &PoolId, b: &PoolId) -> Option<&'static str> {
        for pid in [a,b] {
            if self.store.states.get(pid).is_some_and(|state| state.block_number > block) {
                return Some("pair closure Store state is pinned after quote block");
            }
            let Some(meta) = self.wl.pool_meta.get(pid) else { return Some("pair closure pool metadata missing"); };
            // Existing hooked-pool skip runs before all quote/window gates; don't turn an
            // unsupported venue into a block-wide halt or bypass its existing skip behavior.
            if self.cfg.skip_hooked_signals && meta.is_v4 && meta.hooks.is_some() { continue; }
            if !meta.is_v3 && !meta.is_v4 { continue; }
            let Some(window) = self.lss.windows.get(&pid_key(pid)) else { return Some("pair closure window missing"); };
            if !window.window.initialized { return Some("pair closure window is not initialized"); }
            if !window.coverage_valid { return Some("pair closure tickmap replay coverage is invalid"); }
            let Some(pinned) = window.window.pinned_block.filter(|p| *p > 0) else { return Some("pair closure window has no trusted pin"); };
            if pinned > block { return Some("pair closure window snapshot is pinned after quote block"); }
            let Some(start) = self.liquidity_ledger_start_block else { return Some("missing trusted window coverage start"); };
            if pinned < start { return Some("pair closure window pin predates trusted ledger coverage"); }
            if window.covered_through_block.is_none_or(|covered| covered < block) {
                return Some("pair closure tickmap does not cover quote block");
            }
        }
        None
    }

    fn liquidity_event_pool_key(event: &DecodedLog) -> Option<String> {
        let topics: Vec<String> = event.topics.iter().map(|t| format!("0x{}", hex::encode(t))).collect();
        let data = format!("0x{}", hex::encode(&event.data));
        let address = format_address(&event.address);
        LocalStateStore::decode_v3_mint_or_burn_log(&topics, &data, &address)
            .map(|decoded| decoded.pool)
            .or_else(|| LocalStateStore::decode_v4_modify_liquidity_log(&topics, &data).map(|decoded| decoded.pool_id))
            .map(|key| crate::window::canonical_pool_key(&key))
    }

    #[cfg(test)]
    fn record_candidate_probe(&mut self, c: &OrderCandidateInputs) {
        // Complete semantic candidate inputs, before Best1 selection. Real Instant
        // instrumentation is not part of the existing deterministic replay schema.
        self.candidate_probe.push(serde_json::json!({
            "sig":c.sig,"res_debug":format!("{:?}",c.res),"quote":c.quote,"cached_tax_debug":format!("{:?}",c.cached_tax),
            "eff_hurdle":c.eff_hurdle,"eff_excess":c.eff_excess,
            "snap_c":c.snap_c,"snap_e":c.snap_e,"st_c_block":c.st_c_block,"st_e_block":c.st_e_block,
            "fee_bps_cheap_int":c.fee_bps_cheap_int,"fee_bps_expensive_int":c.fee_bps_expensive_int,
            "warmup":c.warmup,"dk":c.dk,"fp":c.fp,"gate_in_flight_at_estimate":c.gate_in_flight_at_estimate
        }));
    }

    fn touched_pair_closure(&self, touched: &HashSet<PoolId>) -> Vec<(PoolId, PoolId)> {
        // Follow the exported pair index by membership: metadata token normalization/sorting
        // need not equal the exporter's pair-key convention (notably native ETH aliases).
        // Public wl may be replaced by a caller. Keep legacy semantics on that safe API
        // rather than using an index whose immutable membership belongs to another object.
        let token_pairs:std::collections::BTreeSet<_>=if !std::ptr::eq(self.membership_watchlist,self.wl) {
            self.wl.pair_to_pools.iter().filter(|(_,pools)|pools.iter().any(|pid|touched.contains(pid))).map(|(pair,_)|*pair).collect()
        }else{touched.iter().filter_map(|pid|self.pool_to_token_pairs.get(pid)).flat_map(|pairs|pairs.iter().copied()).collect()};
        #[cfg(test)]
        let token_pairs = if self.reference_membership_scan {
            self.wl.pair_to_pools.iter().filter(|(_, pools)| pools.iter().any(|pid| touched.contains(pid)))
                .map(|(pair, _)| *pair).collect()
        } else { token_pairs };
        let mut result = std::collections::BTreeSet::new();
        for pair in token_pairs {
            if let Some(pools) = self.wl.pair_to_pools.get(&pair) {
                let mut ready: Vec<_> = pools.iter().copied().filter(|pid| self.store.states.contains_key(pid)).collect();
                ready.sort(); ready.dedup();
                for i in 0..ready.len() { for j in i+1..ready.len() { result.insert((ready[i], ready[j])); } }
            }
        }
        result.into_iter().collect()
    }

    /// Bounded touched-pool 3-leg closure enumeration and exact shadow quoting.
    /// Bounded touched-pool 3-leg closure enumeration and exact shadow quoting with default direct anchor.
    pub fn evaluate_touched_three_leg(
        &self,
        touched: &HashSet<PoolId>,
        budget: usize,
        amount_in: ruint::aliases::U256,
        preferred_base_token: Option<[u8; 20]>,
    ) -> crate::three_leg::ThreeLegBatchEvaluation {
        self.evaluate_touched_three_leg_with_provenance(
            touched,
            budget,
            amount_in,
            preferred_base_token,
            None,
            "DIRECT_INPUT_UNVERIFIED_ANCHOR",
        )
    }

    /// Evaluates 3-leg candidates with explicit block context and provenance validation.
    /// Strictly rejects missing, future, stale Ramses fee, unverified V2 fee, or unknown tax states.
    pub fn evaluate_touched_three_leg_with_provenance(
        &self,
        touched: &HashSet<PoolId>,
        budget: usize,
        amount_in: ruint::aliases::U256,
        preferred_base_token: Option<[u8; 20]>,
        block_ctx: Option<(u64, [u8; 32], u64)>,
        anchor_label: &str,
    ) -> crate::three_leg::ThreeLegBatchEvaluation {
        self.evaluate_touched_three_leg_with_provenance_and_work_budget(
            touched, budget, 4096, amount_in, preferred_base_token, block_ctx, anchor_label,
        )
    }

    /// Evaluates three-leg candidates with an explicit, effective graph-work limit.
    /// Existing callers retain the historical 4096-step default through the wrapper above.
    pub fn evaluate_touched_three_leg_with_provenance_and_work_budget(
        &self,
        touched: &HashSet<PoolId>,
        budget: usize,
        work_budget: usize,
        amount_in: ruint::aliases::U256,
        preferred_base_token: Option<[u8; 20]>,
        block_ctx: Option<(u64, [u8; 32], u64)>,
        anchor_label: &str,
    ) -> crate::three_leg::ThreeLegBatchEvaluation {
        let start = std::time::Instant::now();
        let token_graph = crate::three_leg::ThreeLegTokenGraph::build(&self.wl.pool_meta);
        let enum_res = token_graph.enumerate_touched_cycles_with_work_budget(touched, budget, work_budget);

        let mut evaluated = Vec::with_capacity(enum_res.candidates.len());
        let mut qualified = 0;
        let mut state_unavailable = 0;
        let mut total_eval_nanos = 0u64;
        let mut total_quote_call_nanos = 0u64;
        let mut quote_call_count = 0usize;

        for cand in &enum_res.candidates {
            let eval_start = std::time::Instant::now();
            let mut route = cand.clone();
            if let Some(base) = preferred_base_token {
                route = route.rotate_to_base_token(base);
            }

            let p0 = &self.wl.pool_meta[&route.pools[0]];
            let p1 = &self.wl.pool_meta[&route.pools[1]];
            let p2 = &self.wl.pool_meta[&route.pools[2]];

            let s0_opt = self.store.states.get(&route.pools[0]);
            let s1_opt = self.store.states.get(&route.pools[1]);
            let s2_opt = self.store.states.get(&route.pools[2]);

            if s0_opt.is_none() || s1_opt.is_none() || s2_opt.is_none() {
                let eval_nanos = eval_start.elapsed().as_nanos().max(1) as u64;
                let eval_micros = (eval_nanos + 999) / 1000;
                total_eval_nanos += eval_nanos;
                state_unavailable += 1;
                evaluated.push(crate::three_leg::ThreeLegEvaluatedCandidate {
                    route,
                    quote: rh_quote::ThreeLegQuoteResult {
                        ok: false,
                        reject_reason: Some("STATE_UNAVAILABLE".to_string()),
                        amount_in,
                        gas_status: "UNKNOWN_THREE_LEG_GAS".to_string(),
                        ..Default::default()
                    },
                    eval_micros,
                    eval_nanos,
                    quote_call_nanos: None,
                    anchor_provenance: anchor_label.to_string(),
                    qualification_status: "STATE_UNAVAILABLE".to_string(),
                    is_sendable_net_qualified: false,
                });
                continue;
            }

            let s0 = s0_opt.unwrap();
            let s1 = s1_opt.unwrap();
            let s2 = s2_opt.unwrap();

            // Anchor Provenance Fence:
            // 1. If canonical block context is provided, enforce hash integrity and reject future blocks.
            // 2. Distinguish CANONICAL_BLOCK_FINAL (all updated at curr_block) from INHERITED_CANONICAL (valid prior blocks <= curr_block).
            let candidate_provenance = if let Some((curr_block, block_hash, _epoch)) = block_ctx {
                if anchor_label != "DIRECT_INPUT_UNVERIFIED_ANCHOR" && block_hash == [0u8; 32] {
                    let eval_nanos = eval_start.elapsed().as_nanos().max(1) as u64;
                    let eval_micros = (eval_nanos + 999) / 1000;
                    total_eval_nanos += eval_nanos;
                    evaluated.push(crate::three_leg::ThreeLegEvaluatedCandidate {
                        route,
                        quote: rh_quote::ThreeLegQuoteResult {
                            ok: false,
                            reject_reason: Some("CANONICAL_HASH_MISMATCH".to_string()),
                            amount_in,
                            gas_status: "UNKNOWN_THREE_LEG_GAS".to_string(),
                            ..Default::default()
                        },
                        eval_micros,
                        eval_nanos,
                        quote_call_nanos: None,
                        anchor_provenance: anchor_label.to_string(),
                        qualification_status: "REJECTED".to_string(),
                        is_sendable_net_qualified: false,
                    });
                    continue;
                }

                if s0.block_number > curr_block || s1.block_number > curr_block || s2.block_number > curr_block {
                    let eval_nanos = eval_start.elapsed().as_nanos().max(1) as u64;
                    let eval_micros = (eval_nanos + 999) / 1000;
                    total_eval_nanos += eval_nanos;
                    state_unavailable += 1;
                    evaluated.push(crate::three_leg::ThreeLegEvaluatedCandidate {
                        route,
                        quote: rh_quote::ThreeLegQuoteResult {
                            ok: false,
                            reject_reason: Some("STATE_FUTURE_BLOCK_VIOLATION".to_string()),
                            amount_in,
                            gas_status: "UNKNOWN_THREE_LEG_GAS".to_string(),
                            ..Default::default()
                        },
                        eval_micros,
                        eval_nanos,
                        quote_call_nanos: None,
                        anchor_provenance: anchor_label.to_string(),
                        qualification_status: "REJECTED".to_string(),
                        is_sendable_net_qualified: false,
                    });
                    continue;
                }

                if anchor_label == "DIRECT_INPUT_UNVERIFIED_ANCHOR" {
                    "DIRECT_INPUT_UNVERIFIED_ANCHOR".to_string()
                } else if s0.block_number == curr_block && s1.block_number == curr_block && s2.block_number == curr_block {
                    "CANONICAL_BLOCK_FINAL".to_string()
                } else {
                    "INHERITED_CANONICAL".to_string()
                }
            } else {
                "DIRECT_INPUT_UNVERIFIED_ANCHOR".to_string()
            };

            // Check Ramses / On-chain dynamic fee freshness
            let mut onchain_fee_reject = None;
            for (idx, pid) in route.pools.iter().enumerate() {
                let meta = &self.wl.pool_meta[pid];
                let is_v3_onchain = meta.is_v3 && self.wl.pool_props.get(pid)
                    .and_then(|p| p.venue.as_ref())
                    .is_some_and(|v| self.wl.v3_onchain_venues.contains(&v.to_lowercase()));
                if is_v3_onchain {
                    let key = pid_key(pid);
                    let win_opt = self.lss.windows.get(&key);
                    match win_opt {
                        Some(w) => {
                            if w.window.onchain_fee_pips.is_none() {
                                onchain_fee_reject = Some(format!("LEG{}_RAMSES_ONCHAIN_FEE_MISSING", idx));
                                break;
                            }
                            let max_age_ns = (V3_ONCHAIN_FEE_MAX_AGE_S * 1e9) as i128;
                            match w.window.fee_last_confirmed_monotonic_ns {
                                Some(last) if (self.now_ns as i128 - last as i128) <= max_age_ns => {}
                                _ => {
                                    onchain_fee_reject = Some(format!("LEG{}_RAMSES_ONCHAIN_FEE_STALE", idx));
                                    break;
                                }
                            }
                        }
                        None => {
                            onchain_fee_reject = Some(format!("LEG{}_RAMSES_NO_WINDOW", idx));
                            break;
                        }
                    }
                }
            }

            if let Some(reason) = onchain_fee_reject {
                let eval_nanos = eval_start.elapsed().as_nanos().max(1) as u64;
                let eval_micros = (eval_nanos + 999) / 1000;
                total_eval_nanos += eval_nanos;
                evaluated.push(crate::three_leg::ThreeLegEvaluatedCandidate {
                    route,
                    quote: rh_quote::ThreeLegQuoteResult {
                        ok: false,
                        reject_reason: Some(reason),
                        amount_in,
                        gas_status: "UNKNOWN_THREE_LEG_GAS".to_string(),
                        ..Default::default()
                    },
                    eval_micros,
                    eval_nanos,
                    quote_call_nanos: None,
                    anchor_provenance: candidate_provenance,
                    qualification_status: "REJECTED".to_string(),
                    is_sendable_net_qualified: false,
                });
                continue;
            }

            let qm0 = crate::replay::to_quote_meta(route.pools[0], p0);
            let qm1 = crate::replay::to_quote_meta(route.pools[1], p1);
            let qm2 = crate::replay::to_quote_meta(route.pools[2], p2);

            let mut quote_windows = HashMap::new();
            for pid in &route.pools {
                let key = pid_key(pid);
                if let Some(w) = self.lss.windows.get(&key) {
                    quote_windows.insert(key, w.to_quote_window());
                }
            }

            // Strict 3-hop input & output tax check across all traversed pools
            let p_addrs = [
                qm0.pool.to_hex(),
                qm1.pool.to_hex(),
                qm2.pool.to_hex(),
            ];
            if let Err(reason) = self.tax_cache.check_three_leg_tax_safety(
                route.tokens,
                [p0, p1, p2],
                [&p_addrs[0], &p_addrs[1], &p_addrs[2]],
            ) {
                let eval_nanos = eval_start.elapsed().as_nanos().max(1) as u64;
                let eval_micros = (eval_nanos + 999) / 1000;
                total_eval_nanos += eval_nanos;
                evaluated.push(crate::three_leg::ThreeLegEvaluatedCandidate {
                    route,
                    quote: rh_quote::ThreeLegQuoteResult {
                        ok: false,
                        reject_reason: Some(reason),
                        amount_in,
                        gas_status: "UNKNOWN_THREE_LEG_GAS".to_string(),
                        ..Default::default()
                    },
                    eval_micros,
                    eval_nanos,
                    quote_call_nanos: None,
                    anchor_provenance: candidate_provenance,
                    qualification_status: "REJECTED".to_string(),
                    is_sendable_net_qualified: false,
                });
                continue;
            }

            let tax_check = |tok: [u8; 20], meta: &rh_quote::types::PoolQuoteMeta| -> bool {
                let v4_pm = "0x8366a39cc670b4001a1121b8f6a443a643e40951";
                let (kind, addr, rule) = if meta.is_v4 {
                    ("V4_POOLMANAGER", v4_pm.to_string(), 1u64)
                } else if meta.is_v3 {
                    ("V3_POOL", meta.pool.to_hex().to_lowercase(), 1u64)
                } else {
                    ("V2_PAIR", meta.pool.to_hex().to_lowercase(), 1u64)
                };
                let key = format!("{}|{}|{}", crate::types::format_address(&tok).to_lowercase(), kind, addr);
                if let Some(ent) = self.tax_cache.tax_results.get(&key) {
                    let status = ent.get("status").and_then(|v| v.as_str()).unwrap_or("");
                    if status != "OK" && status != "KNOWN" {
                        return false;
                    }
                    if let Some(rv) = ent.get("rule_version").and_then(|v: &serde_json::Value| v.as_u64()) {
                        if rv == rule {
                            return ent.get("deficit_bps").and_then(|v: &serde_json::Value| v.as_f64()) == Some(0.0);
                        }
                    }
                }
                false
            };

            let quote_start = std::time::Instant::now();
            let quote_res = rh_quote::quote_three_leg_exact(
                [&qm0, &qm1, &qm2],
                route.tokens,
                [s0, s1, s2],
                &quote_windows,
                Some(&self.v2_fee_table),
                amount_in,
                false,
                tax_check,
            );
            let quote_call_nanos = quote_start.elapsed().as_nanos().max(1) as u64;
            total_quote_call_nanos = total_quote_call_nanos.saturating_add(quote_call_nanos);
            quote_call_count += 1;

            let qual_status = if quote_res.ok {
                if !quote_res.gross_profit.is_neg && quote_res.gross_profit.mag > ruint::aliases::U256::ZERO {
                    qualified += 1;
                    if candidate_provenance == "CANONICAL_BLOCK_FINAL" || candidate_provenance == "INHERITED_CANONICAL" {
                        "CONDITIONAL_GROSS_POSITIVE".to_string()
                    } else {
                        "CONDITIONAL_DIRECT_INPUT_CANDIDATE".to_string()
                    }
                } else {
                    "UNPROFITABLE".to_string()
                }
            } else if quote_res.reject_reason.as_deref() == Some("STATE_UNAVAILABLE") {
                state_unavailable += 1;
                "STATE_UNAVAILABLE".to_string()
            } else {
                "REJECTED".to_string()
            };

            let eval_nanos = eval_start.elapsed().as_nanos().max(1) as u64;
            let eval_micros = (eval_nanos + 999) / 1000;
            total_eval_nanos += eval_nanos;
            evaluated.push(crate::three_leg::ThreeLegEvaluatedCandidate {
                route,
                quote: quote_res,
                eval_micros,
                eval_nanos,
                quote_call_nanos: Some(quote_call_nanos),
                anchor_provenance: candidate_provenance,
                qualification_status: qual_status,
                is_sendable_net_qualified: false,
            });
        }

        let batch_total_nanos = start.elapsed().as_nanos().max(1) as u64;
        let batch_total_micros = (batch_total_nanos + 999) / 1000;
        let total_eval_micros = (total_eval_nanos + 999) / 1000;
        crate::three_leg::ThreeLegBatchEvaluation {
            enumeration: enum_res,
            evaluated_candidates: evaluated,
            qualified_count: qualified,
            state_unavailable_count: state_unavailable,
            total_eval_micros,
            total_eval_nanos,
            total_quote_call_nanos,
            quote_call_count,
            batch_total_micros,
            batch_total_nanos,
            anchor_provenance: anchor_label.to_string(),
        }
    }

    // ---------------------------------------------------------- market refs

    /// Python `_maybe_refresh_market_refs` (+ `_apply_gas_price_response` / failure back-off).
    fn maybe_refresh_market_refs(&mut self) {
        let interval_cfg = self.cfg.market_refs_interval;
        if interval_cfg <= 0.0 {
            return;
        }
        let now = self.now_mono();
        let interval = self.market_next_interval_s.unwrap_or(interval_cfg);
        if let Some(last) = self.market.last_refresh_mono {
            if now - last < interval {
                return;
            }
        }
        self.market.last_refresh_mono = Some(now);

        let mut best_pool: Option<PoolId> = None;
        let mut best_ts = -1.0f64;
        for pid in &self.market.weth_stable_pools {
            if let Some(state) = self.store.states.get(pid) {
                if state.price > 0.0 && state.updated_wall_utc > best_ts {
                    best_pool = Some(*pid);
                    best_ts = state.updated_wall_utc;
                }
            }
        }
        if let Some(pid) = best_pool {
            if let Some(state) = self.store.states.get(&pid) {
                if let Some(p) = MarketRefs::eth_price_usd_from_pool_state(state) {
                    if p > 0.0 {
                        self.market.eth_price_usd = Some(p);
                        self.market.eth_price_source_pool = Some(pid.to_hex());
                    }
                }
            }
        }

        if self.live_mode {
            if let Some(tx) = &self.worker_tx {
                let job_id = self.next_job_id;
                self.next_job_id += 1;
                let _ = tx.try_send(WorkerJob::MarketRefs { id: Some(job_id) });
                self.market.last_refresh_mono = Some(now);
            }
            return;
        }

        if self.scheduled_apply_mode {
            self.market.last_refresh_mono = Some(now);
            return;
        }

        self.hot_thread_rpc_calls += 1;
        let job_id = self.next_job_id;
        self.next_job_id += 1;
        if let Some(rpc) = self.rpc.as_mut() {
            rpc.set_call_id(Some(job_id));
        }
        // eth_gasPrice via the RPC answer source (no RPC => failure path, like an RPC error).
        let mut ok = false;
        if let Some(rpc) = self.rpc.as_mut() {
            if let Ok((Some(hex_s), _)) = rpc.call_raw("eth_gasPrice", &[]) {
                let clean = hex_s.strip_prefix("0x").unwrap_or(&hex_s);
                if let Ok(wei) = u64::from_str_radix(clean, 16) {
                    if wei > 0 {
                        self.market.base_fee_wei = Some(wei);
                        self.market.base_fee_source = Some("eth_gasPrice".to_string());
                        self.market_next_interval_s = None;
                        self.market_backoff_s = MARKET_REFS_BACKOFF_START_S;
                        ok = true;
                    }
                }
            }
        }
        if let Some(rpc) = self.rpc.as_mut() {
            rpc.set_call_id(None);
        }
        if !ok {
            // _on_market_refs_refresh_failed (local2): short back-off, doubling up to the interval.
            self.market.last_refresh_mono = Some(now);
            let backoff = self.market_backoff_s;
            self.market_next_interval_s = Some(backoff);
            self.market_backoff_s = interval_cfg.min(backoff * 2.0);
        }
        self.market.last_refreshed_at_utc = Some(self.now_wall);
    }

    // ------------------------------------------------------------ try_signal

    fn build_candidate_order(
        &mut self,
        cand: OrderCandidateInputs,
        blk: u64,
        idx: u64,
    ) -> ReplaySignal {
        let meta_c = &self.wl.pool_meta[&cand.sig.pool_cheap];
        let meta_e = &self.wl.pool_meta[&cand.sig.pool_expensive];
        let shadow_order = build_shadow_order(
            &cand.sig,
            meta_c,
            meta_e,
            &cand.res,
            &cand.quote,
            &self.market,
            &cand.cached_tax,
            self.now_wall,
            blk,
            idx,
            cand.eff_hurdle,
            cand.eff_excess,
            &self.lss,
            &cand.snap_c,
            &cand.snap_e,
            self.wl,
            &self.v2_fee_table,
            OrderBuildInputs {
                state_block_cheap: cand.st_c_block,
                state_block_expensive: cand.st_e_block,
                fee_bps_cheap_int: cand.fee_bps_cheap_int,
                fee_bps_expensive_int: cand.fee_bps_expensive_int,
                warmup: cand.warmup,
            },
        );
        let est_val = serialize_estimate_result(Some(&cand.res), Some(&shadow_order));
        let order_val = shadow_order.to_json_value();

        let t_after_post_gates = rh_hotpath::clock::mono_ns();

        let block = cand.sig.block_number;
        let gate_in_flight_at_estimate = cand.gate_in_flight_at_estimate;
        let mut rs = ReplaySignal::new(cand.sig, "order".to_string(), Some(est_val), Some(order_val));
        #[cfg(all(feature = "test-mock", debug_assertions))]
        {
            rs.local2_gate_in_flight_at_estimate = Some(gate_in_flight_at_estimate);
        }
        if self.dedup_winner_on_sent && self.dedup_rule == DedupRule::BPrime {
            rs.local2_dedup_ticket = Some(Local2DedupTicket {
                dk: cand.dk,
                fingerprint: cand.fp,
                block,
            });
        } else {
            mark_local2_dedup(&mut self.local2_last_quoted, &cand.dk, &cand.fp,
                block, gate_in_flight_at_estimate, self.dedup_rule);
        }
        self.scheduler_stats.local2_orders_emitted += 1;
        rs.t_after_judge_gates = Some(cand.t_after_judge_gates);
        rs.t_after_window_lookup = Some(cand.t_after_window_lookup);
        rs.t_after_prescreen = Some(cand.t_after_prescreen);
        rs.t_after_post_gates = Some(t_after_post_gates);
        rs
    }

    /// Builds the decision record for a best1 NON-winner. No order is built.
    ///
    /// Dedup-state semantics (`local2_last_quoted`), DEFINED here and pinned by
    /// `test_best1_suppressed_signal_marks_dedup_like_all_mode`:
    /// a suppressed signal marks its (pair, block) -> state-fingerprint entry like an
    /// emitted order unless its estimate-entry Gate snapshot reported an order in flight.
    /// Outside that B′ exception, the signal was fully evaluated against precisely this
    /// state; a later log in the same block that leaves both pools' state unchanged would
    /// re-derive the identical estimate. In `all` mode that repeat is answered with
    /// `DEDUP_UNCHANGED_STATE`, so best1 answers it the same way. In live mode the winner's
    /// own ticket is committed by the runner only after OrderPath returns Sent; deterministic
    /// replay/shadow keeps its simulated-order write in `build_candidate_order`. If suppressed
    /// signals did NOT mark, a repeat log would re-evaluate them, pick a new winner among
    /// them and emit a second order on state the engine already evaluated.
    fn build_suppressed_candidate_signal(
        &mut self,
        cand: OrderCandidateInputs,
    ) -> ReplaySignal {
        let est_val = serialize_estimate_result_suppressed(Some(&cand.res), cand.eff_excess);

        mark_local2_dedup(&mut self.local2_last_quoted, &cand.dk, &cand.fp,
            cand.sig.block_number, cand.gate_in_flight_at_estimate, self.dedup_rule);

        let mut rs = ReplaySignal::new(
            cand.sig,
            "order_suppressed_best1".to_string(),
            Some(est_val),
            None,
        );
        #[cfg(all(feature = "test-mock", debug_assertions))]
        {
            rs.local2_gate_in_flight_at_estimate = Some(cand.gate_in_flight_at_estimate);
        }
        rs.t_after_judge_gates = Some(cand.t_after_judge_gates);
        rs.t_after_window_lookup = Some(cand.t_after_window_lookup);
        rs.t_after_prescreen = Some(cand.t_after_prescreen);
        rs.t_after_post_gates = Some(cand.t_after_post_gates);
        rs
    }

    /// Python `_try_signal` (+ the microbatch immediate flush and `_execute_local2_estimate_and_order`).
    pub fn try_signal(
        &mut self,
        pool_a: &PoolId,
        pool_b: &PoolId,
        dl: &DecodedLog,
    ) -> Option<ReplaySignal> {
        let blk = dl.block;
        let idx = dl.log_index;
        match self.try_signal_candidate(pool_a, pool_b, dl)? {
            SignalOutcome::Evaluated(sig) => Some(sig),
            SignalOutcome::Candidate(cand) => Some(self.build_candidate_order(*cand, blk, idx)),
        }
    }

    fn try_signal_candidate(
        &mut self,
        pool_a: &PoolId,
        pool_b: &PoolId,
        dl: &DecodedLog,
    ) -> Option<SignalOutcome> {
        let wl = self.wl;
        let blk = dl.block;
        let _idx = dl.log_index;
        let prop_a = &wl.pool_props[pool_a];
        let prop_b = &wl.pool_props[pool_b];
        let meta_a = &wl.pool_meta[pool_a];
        let meta_b = &wl.pool_meta[pool_b];

        if !prop_a.fee_ok || !prop_b.fee_ok {
            self.stats.signals_skipped_fee_unresolved += 1;
            return None;
        }
        let mut fee_a_bps = prop_a.fee_bps;
        let mut fee_b_bps = prop_b.fee_bps;

        // ---- on-chain-fee venues: untrusted/stale windows request a refresh and drop the signal
        if self.v3_onchain_fee_enabled() {
            for (pid, is_a) in [(*pool_a, true), (*pool_b, false)] {
                if !self.is_v3_onchain_fee_pool(&pid) {
                    continue;
                }
                let mut untrusted = false;
                let mut is_stale = false;
                let mut reason: Option<&'static str> = None;
                let mut fee_pips: Option<u32> = None;
                match self.lss.windows.get(&pid_key(&pid)) {
                    None => untrusted = true,
                    Some(w) if !w.window.initialized => untrusted = true,
                    Some(w) => match w.window.onchain_fee_pips {
                        None => {
                            untrusted = true;
                            reason = Some("V3_ONCHAIN_FEE_READ_FAILED");
                        }
                        Some(f) => {
                            let max_age_ns = (V3_ONCHAIN_FEE_MAX_AGE_S * 1e9) as i128;
                            match w.window.fee_last_confirmed_monotonic_ns {
                                Some(last) if (self.now_ns as i128 - last as i128) <= max_age_ns => {
                                    fee_pips = Some(f);
                                }
                                _ => {
                                    untrusted = true;
                                    is_stale = true;
                                    reason = Some("V3_ONCHAIN_FEE_STALE");
                                }
                            }
                        }
                    },
                }
                if untrusted {
                    self.stats.signals_skipped_onchain_fee_untrusted += 1;
                    if let Some(r) = reason {
                        *self
                            .scheduler_stats
                            .untrusted_by_reason
                            .entry(r.to_string())
                            .or_insert(0) += 1;
                    }
                    self.request_window_async(&pid, Some(blk), is_stale);
                    return None;
                }
                let f = fee_pips.unwrap() as f64 / 100.0;
                if is_a {
                    fee_a_bps = f;
                } else {
                    fee_b_bps = f;
                }
                if V3_ONCHAIN_FEE_MARGIN_PIPS != 0 {
                    let m = V3_ONCHAIN_FEE_MARGIN_PIPS as f64 / 100.0;
                    if is_a {
                        fee_a_bps += m;
                    } else {
                        fee_b_bps += m;
                    }
                }
            }
        }

        // ---- effective-fee hurdle (R20-EFFECTIVE-FEE)
        let state_a = self.store.states.get(pool_a)?.clone();
        let state_b = self.store.states.get(pool_b)?.clone();
        if self.cfg.effective_fee_hurdle == "on" {
            let items = [
                (*pool_a, &state_a, meta_a, true),
                (*pool_b, &state_b, meta_b, false),
            ];
            for (pid, st, meta, is_a) in items {
                let onchain = self.is_v3_onchain_fee_pool(&pid);
                let win = self.lss.windows.get(&pid_key(&pid)).map(|w| &w.window);
                let mut new_fee: Option<f64> = None;
                if meta.is_v4 {
                    let qmeta = to_quote_meta(pid, meta);
                    let (eff, _) = rh_quote::v4_effective_fee_pips(&qmeta, st, win, true);
                    if let Some(f) = eff {
                        new_fee = Some(f as f64 / 100.0);
                        self.stats.v4_effective_fee_swap_log_applied += 1;
                    }
                } else if meta.is_v3 && !onchain {
                    if let Some(p) = win.and_then(|w| w.onchain_fee_pips) {
                        new_fee = Some((p + V3_ONCHAIN_FEE_MARGIN_PIPS) as f64 / 100.0);
                    }
                }
                if let Some(v) = new_fee {
                    if is_a {
                        fee_a_bps = v;
                    } else {
                        fee_b_bps = v;
                    }
                }
            }
        }

        let vol_a = prop_a.usd_volume.unwrap_or(0.0);
        let vol_b = prop_b.usd_volume.unwrap_or(0.0);
        let sig = judge_pair(
            &state_a,
            &state_b,
            fee_a_bps,
            fee_b_bps,
            vol_a,
            vol_b,
            MAX_EXCESS_BPS_DEFAULT,
            self.cfg.min_pool_usd_volume,
        )?;

        let meta_c = &wl.pool_meta[&sig.pool_cheap];
        let meta_e = &wl.pool_meta[&sig.pool_expensive];

        // skip-hooked-signals: the oracle tags the judged signal and stops.
        let has_v4h = (meta_c.is_v4 && meta_c.hooks.is_some())
            || (meta_e.is_v4 && meta_e.hooks.is_some());
        if self.cfg.skip_hooked_signals && has_v4h {
            return Some(SignalOutcome::Evaluated(ReplaySignal::new(
                sig,
                "signals_skipped_hooked".to_string(),
                None,
                None,
            )));
        }
        self.stats.signals_detected += 1;

        // _pool_signal_counts / _pool_last_signal_time (local2)
        let now_mono = self.now_mono();
        for p in [&sig.pool_cheap, &sig.pool_expensive] {
            let k = pid_key(p);
            *self.pool_signal_counts.entry(k.clone()).or_insert(0) += 1;
            self.pool_last_signal_time.insert(k, now_mono);
        }

        // Timing phase 1: after judge/pre-gates (judge_pair + hooked/priceable/persistence checks)
        let t_after_judge_gates = rh_hotpath::clock::mono_ns();

        // `signal.warmup`: market refs still unknown at detection time.
        let warmup = self.market.eth_price_usd.is_none() || self.market.base_fee_wei.is_none();

        // pair_is_priceable
        let has_priceable = sig.pair.0 == USDG_ADDRESS
            || sig.pair.0 == USDC_ADDRESS
            || sig.pair.0 == WETH_ADDRESS
            || sig.pair.1 == USDG_ADDRESS
            || sig.pair.1 == USDC_ADDRESS
            || sig.pair.1 == WETH_ADDRESS;
        if !has_priceable {
            let mut rs = ReplaySignal::new(sig, "signals_skipped_unpriced".to_string(), None, None);
            rs.t_after_judge_gates = Some(t_after_judge_gates);
            return Some(SignalOutcome::Evaluated(rs));
        }

        // pair persistence
        let cheap_canon = pid_key(&sig.pool_cheap);
        let exp_canon = pid_key(&sig.pool_expensive);
        if let Some(drop_reason) = self.pair_persistence.check_persistence(
            &cheap_canon,
            &exp_canon,
            self.cfg.max_pair_close_le1_frac,
            &self.cfg.pair_persist_unknown,
            self.cfg.min_pair_persist_p50_blocks,
        ) {
            let mut rs = ReplaySignal::new(sig, drop_reason.to_string(), None, None);
            rs.t_after_judge_gates = Some(t_after_judge_gates);
            return Some(SignalOutcome::Evaluated(rs));
        }

        // fee ints resolved once (Python `fee_bps_for` -> `int(fee_res.fee_bps)`)
        let mut fee_bps_cheap_int = wl.pool_props[&sig.pool_cheap].fee_bps as u32;
        let mut fee_bps_expensive_int = wl.pool_props[&sig.pool_expensive].fee_bps as u32;

        let snap_c = self.store.states.get(&sig.pool_cheap)?.clone();
        let snap_e = self.store.states.get(&sig.pool_expensive)?.clone();

        // ---------------- _execute_local2_estimate_and_order ----------------
        // stale-lag gate: lag = max(0, feed_head - block)
        let lag = self
            .current_feed_head()
            .map(|h| h.saturating_sub(sig.block_number));
        if lag.is_some_and(|l| l > self.cfg.max_quote_lag_blocks) {
            let mut rs = ReplaySignal::new(sig, "stale_lag".to_string(), None, None);
            rs.t_after_judge_gates = Some(t_after_judge_gates);
            return Some(SignalOutcome::Evaluated(rs));
        }
        // per-second rate limit (audit clock = monotonic seconds)
        if !self.charge_local_audit_budget(1) {
            *self.scheduler_stats.no_estimate_by_reason.entry("SKIPPED_BUDGET_OR_RATE_LIMIT".to_string()).or_insert(0)+=1;
            let mut rs =
                ReplaySignal::new(sig, "SKIPPED_BUDGET_OR_RATE_LIMIT".to_string(), None, None);
            rs.t_after_judge_gates = Some(t_after_judge_gates);
            return Some(SignalOutcome::Evaluated(rs));
        }
        // dedup on unchanged state
        let st_c = self.store.states.get(&sig.pool_cheap).cloned();
        let st_e = self.store.states.get(&sig.pool_expensive).cloned();
        let fp = {
            let rev = |pid: &PoolId| -> i64 {
                self.lss
                    .windows
                    .get(&pid_key(pid))
                    .map(|w| w.window.revision as i64)
                    .unwrap_or(-1)
            };
            let sfp = |s: &Option<PoolState>| -> String {
                match s {
                    None => "None".to_string(),
                    Some(s) => format!(
                        "{:?}|{:?}|{:?}|{:?}|{:?}|{}",
                        s.reserve0, s.reserve1, s.sqrt_price_x96, s.liquidity, s.tick, s.block_number
                    ),
                }
            };
            format!(
                "{}#{}#{},{}",
                sfp(&st_c),
                sfp(&st_e),
                rev(&sig.pool_cheap),
                rev(&sig.pool_expensive)
            )
        };
        let dk = {
            let (a, b) = (cheap_canon.clone(), exp_canon.clone());
            if a <= b {
                (a, b, sig.block_number)
            } else {
                (b, a, sig.block_number)
            }
        };
        // Timing phase 2: after window/LocalStateStore lookup
        let t_after_window_lookup = rh_hotpath::clock::mono_ns();

        if self.local2_dedup_blocks(&dk, &fp) {
            *self
                .scheduler_stats
                .no_estimate_by_reason
                .entry("DEDUP_UNCHANGED_STATE".to_string())
                .or_insert(0) += 1;
            let mut rs = ReplaySignal::new(sig, "DEDUP_UNCHANGED_STATE".to_string(), None, None);
            rs.t_after_judge_gates = Some(t_after_judge_gates);
            rs.t_after_window_lookup = Some(t_after_window_lookup);
            return Some(SignalOutcome::Evaluated(rs));
        }

        // on-chain-fee trust re-check inside the estimate path
        for (side_is_cheap, pid) in [(true, sig.pool_cheap), (false, sig.pool_expensive)] {
            if !self.is_v3_onchain_fee_pool(&pid) {
                continue;
            }
            let (init, fee, last_conf) = match self.lss.windows.get(&pid_key(&pid)) {
                Some(w) => (
                    w.window.initialized,
                    w.window.onchain_fee_pips,
                    w.window.fee_last_confirmed_monotonic_ns,
                ),
                None => (false, None, None),
            };
            if !init {
                continue;
            }
            if fee.is_none() {
                *self
                    .scheduler_stats
                    .untrusted_by_reason
                    .entry("V3_ONCHAIN_FEE_READ_FAILED".to_string())
                    .or_insert(0) += 1;
                self.request_window_async(&sig.pool_cheap, Some(sig.block_number), false);
                self.request_window_async(&sig.pool_expensive, Some(sig.block_number), false);
                return Some(SignalOutcome::Evaluated(ReplaySignal::new(
                    sig,
                    "V3_ONCHAIN_FEE_READ_FAILED".to_string(),
                    None,
                    None,
                )));
            }
            let max_age_ns = (V3_ONCHAIN_FEE_MAX_AGE_S * 1e9) as i128;
            let stale = match last_conf {
                None => true,
                Some(l) => (self.now_ns as i128 - l as i128) > max_age_ns,
            };
            if stale {
                *self
                    .scheduler_stats
                    .untrusted_by_reason
                    .entry("V3_ONCHAIN_FEE_STALE".to_string())
                    .or_insert(0) += 1;
                // Python: force=(meta_cheap == meta): only the stale side is forced.
                self.request_window_async(&sig.pool_cheap, Some(sig.block_number), side_is_cheap);
                self.request_window_async(
                    &sig.pool_expensive,
                    Some(sig.block_number),
                    !side_is_cheap,
                );
                return Some(SignalOutcome::Evaluated(ReplaySignal::new(
                    sig,
                    "V3_ONCHAIN_FEE_STALE".to_string(),
                    None,
                    None,
                )));
            }
        }

        let tok_quote = if sig.pair.0 == USDG_ADDRESS || sig.pair.1 == USDG_ADDRESS {
            USDG_ADDRESS
        } else if sig.pair.0 == USDC_ADDRESS || sig.pair.1 == USDC_ADDRESS {
            USDC_ADDRESS
        } else {
            WETH_ADDRESS
        };
        let tok_base = if sig.pair.0 == tok_quote { sig.pair.1 } else { sig.pair.0 };
        let cached_tax = self
            .tax_cache
            .lookup(&tok_base, meta_c, meta_e, &cheap_canon, &exp_canon);

        let mut quote_windows = HashMap::new();
        if let Some(we) = self.lss.windows.get(&cheap_canon) {
            quote_windows.insert(cheap_canon.clone(), we.to_quote_window());
        }
        if let Some(we) = self.lss.windows.get(&exp_canon) {
            quote_windows.insert(exp_canon.clone(), we.to_quote_window());
        }
        let q_meta_c = to_quote_meta(sig.pool_cheap, meta_c);
        let q_meta_e = to_quote_meta(sig.pool_expensive, meta_e);

        // Read Gate immediately before the real estimate call; carry this exact state into
        // best1 winner/suppressed candidate construction below.
        let gate_in_flight_at_estimate = self.gate_in_flight_reader.as_ref()
            .is_some_and(|reader| reader());
        let res = rh_quote::prescreen::local_prescreen_estimate(
            &sig,
            &q_meta_c,
            &q_meta_e,
            &self.store.states,
            &quote_windows,
            self.market.eth_price_usd,
            Some(&self.flashloan_caps),
            Some(&self.v2_fee_table),
            Some(&cached_tax),
            self.market.base_fee_wei,
            Some(MEDIAN_GAS_USED),
            self.cfg.min_net_profit_usd,
            LOCAL_PRESCREEN_PRUNE_DIRECTIONS,
            None,
            LOCAL2_WORD_BOUNDARY_STEPS,
            &self.clock,
        );

        // Timing phase 3: after local_prescreen_estimate (rh_quote grid)
        let t_after_prescreen = rh_hotpath::clock::mono_ns();

        // window refresh requests (Python: force refresh on STATE_RANGE_INCOMPLETE, then plain requests)
        if !res.ok && res.reason.contains("STATE_RANGE_INCOMPLETE") {
            self.force_window_refresh(&sig.pool_cheap);
            self.force_window_refresh(&sig.pool_expensive);
        }
        self.request_window_async(&sig.pool_cheap, Some(sig.block_number), false);
        self.request_window_async(&sig.pool_expensive, Some(sig.block_number), false);

        if !res.ok {
            let reason = res.reason.clone();
            let is_uninit =
                reason.contains("NOT_INITIALIZED") || reason.contains("NO_LOCAL_TICK_WINDOW");
            let outcome = if is_uninit {
                if !self.eager_bootstrap_done && self.rpc_mode {
                    "not_bootstrapped".to_string()
                } else {
                    "window_missing".to_string()
                }
            } else {
                reason.clone()
            };
            *self
                .scheduler_stats
                .no_estimate_by_reason
                .entry(reason)
                .or_insert(0) += 1;
            let est_val = serialize_estimate_result(Some(&res), None);
            let mut rs = ReplaySignal::new(sig, outcome, Some(est_val), None);
            rs.t_after_judge_gates = Some(t_after_judge_gates);
            rs.t_after_window_lookup = Some(t_after_window_lookup);
            rs.t_after_prescreen = Some(t_after_prescreen);
            return Some(SignalOutcome::Evaluated(rs));
        }

        // trust checks (post-estimate windows)
        for pid in [sig.pool_cheap, sig.pool_expensive] {
            if self.is_v3_onchain_fee_pool(&pid) {
                let ok = self
                    .lss
                    .windows
                    .get(&pid_key(&pid))
                    .is_some_and(|w| w.window.initialized && w.window.onchain_fee_pips.is_some());
                if !ok {
                    *self
                        .scheduler_stats
                        .untrusted_by_reason
                        .entry("V3_ONCHAIN_FEE_READ_FAILED".to_string())
                        .or_insert(0) += 1;
                    let est_val = serialize_estimate_result(Some(&res), None);
                    let mut rs = ReplaySignal::new(
                        sig,
                        "V3_ONCHAIN_FEE_READ_FAILED".to_string(),
                        Some(est_val),
                        None,
                    );
                    rs.t_after_judge_gates = Some(t_after_judge_gates);
                    rs.t_after_window_lookup = Some(t_after_window_lookup);
                    rs.t_after_prescreen = Some(t_after_prescreen);
                    return Some(SignalOutcome::Evaluated(rs));
                }
            }
        }

        if res.partial_grid_reason.is_some() && !rh_quote::prescreen::is_partial_grid_interior(&res) {
            *self
                .scheduler_stats
                .untrusted_by_reason
                .entry("PARTIAL_GRID".to_string())
                .or_insert(0) += 1;
            let est_val = serialize_estimate_result(Some(&res), None);
            let mut rs = ReplaySignal::new(sig, "PARTIAL_GRID".to_string(), Some(est_val), None);
            rs.t_after_judge_gates = Some(t_after_judge_gates);
            rs.t_after_window_lookup = Some(t_after_window_lookup);
            rs.t_after_prescreen = Some(t_after_prescreen);
            return Some(SignalOutcome::Evaluated(rs));
        }
        let net_usd = match res.best_net_usd {
            Some(v) if v.is_finite() => v,
            _ => {
                let est_val = serialize_estimate_result(Some(&res), None);
                let mut rs = ReplaySignal::new(sig, "NONFINITE_NET".to_string(), Some(est_val), None);
                rs.t_after_judge_gates = Some(t_after_judge_gates);
                rs.t_after_window_lookup = Some(t_after_window_lookup);
                rs.t_after_prescreen = Some(t_after_prescreen);
                return Some(SignalOutcome::Evaluated(rs));
            }
        };
        if net_usd < self.cfg.min_net_profit_usd {
            self.scheduler_stats.local2_below_min_net_profit += 1;
            let est_val = serialize_estimate_result(Some(&res), None);
            let mut rs = ReplaySignal::new(sig, "below_min_net_profit".to_string(), Some(est_val), None);
            rs.t_after_judge_gates = Some(t_after_judge_gates);
            rs.t_after_window_lookup = Some(t_after_window_lookup);
            rs.t_after_prescreen = Some(t_after_prescreen);
            return Some(SignalOutcome::Evaluated(rs));
        }

        let quote = res.best_quote.clone()?;
        // fee ints: on-chain venue pools use int(onchain_fee_pips / 100.0) (Python rec_extra override)
        if self.is_v3_onchain_fee_pool(&sig.pool_cheap) {
            if let Some(p) = self
                .lss
                .windows
                .get(&cheap_canon)
                .and_then(|w| w.window.onchain_fee_pips)
            {
                fee_bps_cheap_int = (p as f64 / 100.0) as u32;
            }
        }
        if self.is_v3_onchain_fee_pool(&sig.pool_expensive) {
            if let Some(p) = self
                .lss
                .windows
                .get(&exp_canon)
                .and_then(|w| w.window.onchain_fee_pips)
            {
                fee_bps_expensive_int = (p as f64 / 100.0) as u32;
            }
        }

        // _finalize_quote_result: effective-fee hurdle and min-effective-excess drop. The oracle's
        // finalize interceptor tags the signal "order" even when finalize returns None.
        let eff_hurdle = if let (Some(f1), Some(f2)) = (quote.fee_pips_leg1, quote.fee_pips_leg2) {
            (f1 as f64 + f2 as f64) / 100.0
        } else {
            sig.hurdle_bps
        };
        let eff_excess = sig.gap_bps - eff_hurdle;
        if self.cfg.min_effective_excess_bps > 0.0 && eff_excess < self.cfg.min_effective_excess_bps {
            let est_val = serialize_estimate_result(Some(&res), None);
            let mut rs = ReplaySignal::new(sig, "order".to_string(), Some(est_val), None);
            rs.t_after_judge_gates = Some(t_after_judge_gates);
            rs.t_after_window_lookup = Some(t_after_window_lookup);
            rs.t_after_prescreen = Some(t_after_prescreen);
            rs.t_after_post_gates = Some(rh_hotpath::clock::mono_ns());
            return Some(SignalOutcome::Evaluated(rs));
        }

        // Timing phase 4: after post-gates
        let t_after_post_gates = rh_hotpath::clock::mono_ns();
        let sig_blk = sig.block_number;

        Some(SignalOutcome::Candidate(Box::new(OrderCandidateInputs {
            sig,
            res,
            quote,
            cached_tax,
            eff_hurdle,
            eff_excess,
            snap_c,
            snap_e,
            st_c_block: st_c.as_ref().map(|s| s.block_number).unwrap_or(sig_blk),
            st_e_block: st_e.as_ref().map(|s| s.block_number).unwrap_or(sig_blk),
            fee_bps_cheap_int,
            fee_bps_expensive_int,
            warmup,
            dk,
            fp,
            t_after_judge_gates,
            t_after_window_lookup,
            t_after_prescreen,
            t_after_post_gates,
            gate_in_flight_at_estimate,
        })))
    }

    /// Python `_force_window_refresh`.
    fn force_window_refresh(&mut self, pid: &PoolId) {
        let key = pid_key(pid);
        if let Some(w) = self.lss.windows.get_mut(&key) {
            if w.window.initialized {
                w.refresh_jitter = 0.0;
            }
        }
        let head = self.feed_head;
        self.request_window_async(pid, head, false);
    }

    /// Copy end-of-run counters into the comparison stats.
    pub fn finalize_stats(&mut self) {
        let misses = self.tape_miss_count();
        self.stats.tape_miss_count = misses;
        if misses > 0 {
            *self
                .stats
                .mismatch_categories
                .entry("TAPE_MISS".to_string())
                .or_insert(0) += misses;
        }
    }
}



#[cfg(test)]
mod block_final_tests {
    use super::*;
    use crate::block_batch::{BlockBatchBuffer, BufferedLog, OfflineCorpusSeal};
    fn watchlist() -> RuntimeWatchlist {
        let mut json: serde_json::Value = serde_json::from_str(include_str!("../tests/fixtures/test_watchlist.json")).unwrap();
        let b = &mut json["pools"]["0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"];
        b["is_v3"] = false.into(); b["venue"] = "uniswap_v2".into(); b["fee_bps"] = 30.0.into();
        RuntimeWatchlist::from_exported(serde_json::from_value(json).unwrap()).unwrap()
    }
    fn block_final_v3_watchlist() -> RuntimeWatchlist {
        let mut json:serde_json::Value=serde_json::from_str(include_str!("../tests/fixtures/test_watchlist.json")).unwrap();
        let weth="0x0bd7d308f8e1639fab988df18a8011f41eacad73";let usdg="0x5fc5360d0400a0fd4f2af552add042d716f1d168";
        let v2_factory="0x8bceaa40b9acdfaedf85adf4ff01f5ad6517937f";
        for address in ["0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"] {
            json["pools"][address]["token0"]=weth.into();json["pools"][address]["token1"]=usdg.into();json["pools"][address]["usd_volume"]=500000.0.into();
        }
        json["pools"]["0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"]["factory"]=v2_factory.into();
        json["pools"]["0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"]["venue"]="uniswap_v2".into();
        json["pools"]["0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"]["venue"]="uniswap_v3".into();
        json["pair_index"][0]["pair"]=serde_json::json!([weth,usdg]);
        RuntimeWatchlist::from_exported(serde_json::from_value(json).unwrap()).unwrap()
    }
    fn sync(address: u8, index: u64, reserve1: u64) -> DecodedLog {
        let topic: [u8;32] = hex::decode("1c411e9a96e071241c2f21f7726b17ae89e3cab4c78be50e062b03a9fffbbad1").unwrap().try_into().unwrap();
        let mut data=vec![0;64]; data[24..32].copy_from_slice(&1000u64.to_be_bytes()); data[56..64].copy_from_slice(&reserve1.to_be_bytes());
        DecodedLog {address:[address;20],topics:vec![topic].into(),data,block:100,log_index:index,tx_index:0,
            removed:false,tx_hash:[1;32],recv_ns:Some(1000+index),recv_wall:Some(100.0)}
    }
    fn sync_wide(address: u8, index: u64, reserve0: u128, reserve1: u128) -> DecodedLog {
        let topic: [u8;32] = hex::decode("1c411e9a96e071241c2f21f7726b17ae89e3cab4c78be50e062b03a9fffbbad1").unwrap().try_into().unwrap();
        let mut data=vec![0;64]; data[16..32].copy_from_slice(&reserve0.to_be_bytes()); data[48..64].copy_from_slice(&reserve1.to_be_bytes());
        DecodedLog {address:[address;20],topics:vec![topic].into(),data,block:100,log_index:index,tx_index:0,
            removed:false,tx_hash:[1;32],recv_ns:Some(1000+index),recv_wall:Some(100.0)}
    }
    fn v3_swap(address:u8,block:u64,index:u64,sqrt_price_x96:u128,liquidity:u128,tick:i32)->DecodedLog {
        let mut data=vec![0u8;160];
        data[64..96].copy_from_slice(&word_u128(sqrt_price_x96));
        data[96..128].copy_from_slice(&word_u128(liquidity));
        data[128..160].copy_from_slice(&word_i32(tick));
        DecodedLog{address:[address;20],topics:vec![rh_core::V3_SWAP_TOPICS[0]].into(),data,block,log_index:index,tx_index:index,
            removed:false,tx_hash:[index as u8;32],recv_ns:Some(1000+index),recv_wall:Some(100.0)}
    }
    fn word_u128(value:u128)->[u8;32] { let mut out=[0u8;32];out[16..].copy_from_slice(&value.to_be_bytes());out }
    fn word_i32(value:i32)->[u8;32] { let mut out=[if value<0{0xff}else{0};32];out[28..].copy_from_slice(&value.to_be_bytes());out }
    fn liquidity_event(address:u8,block:u64,index:u64,mint:bool,amount:u128)->DecodedLog {
        let topic_hex=if mint{crate::window::V3_MINT_TOPIC}else{crate::window::V3_BURN_TOPIC};
        let topic:[u8;32]=hex::decode(topic_hex.trim_start_matches("0x")).unwrap().try_into().unwrap();
        let mut lower=[0u8;32];if -196120i32<0{lower.fill(0xff);}lower[28..].copy_from_slice(&(-196120i32).to_be_bytes());
        let mut upper=[0u8;32];upper[28..].copy_from_slice(&(-196100i32).to_be_bytes());
        let mut data=vec![0u8;if mint{96}else{32}];let word=if mint{1}else{0};data[word*32+16..word*32+32].copy_from_slice(&amount.to_be_bytes());
        DecodedLog{address:[address;20],topics:vec![topic,[8;32],lower,upper].into(),data,block,log_index:index,tx_index:index,
            removed:false,tx_hash:[index as u8;32],recv_ns:Some(1000+index),recv_wall:Some(100.0)}
    }
    fn batch(logs: Vec<DecodedLog>) -> crate::block_batch::VerifiedBlockBatch {
        let block = logs.first().map(|l| l.block).unwrap_or(100);
        let mut b=BlockBatchBuffer::new(block,[9;32],1,"fixture-filter".into(),10,10000);
        for log in logs { b.push(BufferedLog{log,block_hash:[9;32],epoch:1,applied_jobs:vec![]}).unwrap(); }
        b.seal_offline(OfflineCorpusSeal{epoch:1,input_fingerprint:"synthetic-test-subset".into(),completed_ns:2000,completed_wall:101.0}).unwrap()
    }
    fn batch_at(logs:Vec<DecodedLog>,completed_ns:u64)->crate::block_batch::VerifiedBlockBatch {
        let block=logs.first().map(|l|l.block).unwrap_or(100);let mut b=BlockBatchBuffer::new(block,[9;32],1,"fixture-filter".into(),10,completed_ns+1);
        for log in logs{b.push(BufferedLog{log,block_hash:[9;32],epoch:1,applied_jobs:vec![]}).unwrap();}
        b.seal_offline(OfflineCorpusSeal{epoch:1,input_fingerprint:"synthetic-test-subset".into(),completed_ns,completed_wall:102.0}).unwrap()
    }

    #[test]
    fn fingerprint_text_stack_and_writer_preserve_1024_pairs() {
        let cfg=Config::default(); let wl=watchlist();
        let mut p=Pipeline::new(&cfg,&wl,None,TaxCache::default(),PairPersistenceTable::default(),None);
        p.apply_log_state(&sync(0xaa,1,2000));
        let pool=PoolId::Address([0xaa;20]);
        let mut win=LocalTickWindow{initialized:true,pinned_block:Some(99),..Default::default()};
        win.ticks.insert(-60,i128::MIN);win.ticks.insert(60,i128::MAX);
        p.lss.windows.insert(pid_key(&pool),LocalWindow::new(win));
        let ids:Vec<_>=(0..16).flat_map(|i|[PoolId::Address([i;20]),PoolId::V4([i;32])]).collect();
        let pairs:Vec<_>=ids.iter().flat_map(|a|ids.iter().map(move|b|(*a,*b))).collect();
        let mut cache_pairs=pairs.clone();cache_pairs.push((pool,pool));
        let cache=BatchPairFingerprintCache::new(&p,&cache_pairs);
        for id in ids.iter().chain(std::iter::once(&pool)) {
            let input=pool_final_quote_input(&p,*id);
            let mut old=b"rh-pool-quote-input-v3\0".to_vec();old.extend(serde_json::to_vec(&input).unwrap());
            let mut new=b"rh-pool-quote-input-v3\0".to_vec();serde_json::to_writer(&mut new,&input).unwrap();
            assert_eq!(old,new);if let Some(digest)=cache.pool_fingerprints.get(id){assert_eq!(*digest,crate::window::keccak256(&old));}
        }
        for (a,b) in pairs {
            let (x,y)=if a.to_hex()<=b.to_hex(){(a,b)}else{(b,a)};
            let mut old=b"rh-block-final-pair-v4\0".to_vec();
            for id in [x,y] {let text=id.to_hex();old.extend((text.len() as u32).to_be_bytes());old.extend(text.as_bytes());old.extend(cache.pool_fingerprints[&id]);}
            assert_eq!(cache.pair_fingerprint(&a,&b),format!("bfp4:{}",hex::encode(crate::window::keccak256(&old))));
            assert_eq!(cache.trace_pair(&a,&b),(format!("{a:?}"),format!("{b:?}")));
        }
    }

    #[test]
    fn streamed_quote_input_matches_old_bytes_all_tick_shapes() {
        let cfg=Config::default();let wl=watchlist();
        let mut p=Pipeline::new(&cfg,&wl,None,TaxCache::default(),PairPersistenceTable::default(),None);
        let pool=PoolId::Address([0xbb;20]);
        for shape in 0..128 {
            p.apply_log_state(&sync(0xbb,shape,2000+shape));
            p.lss.windows.remove(&pid_key(&pool));
            if shape>0 {
                let mut win=LocalTickWindow {initialized:shape%2==0, pinned_block:Some(99+shape),
                    revision:shape,last_refresh_monotonic_ns:Some(shape), ..Default::default()};
                let n=if shape==127 {2000} else if shape==1 {-1} else {shape as i32};
                for tick in -n..=n {
                    let net=match tick%5 {0=>i128::MAX,1=>i128::MIN,2=>0,_=>i128::from(tick)*1000000000000000000};
                    win.ticks.insert(tick*60,net);
                }
                p.lss.windows.insert(pid_key(&pool),LocalWindow::new(win));
            }
            let old=serde_json::to_vec(&pool_final_quote_input(&p,pool)).unwrap();
            let base=pool_final_quote_input_with_ticks(&p,pool,false);
            let ticks=p.lss.windows.get(&pid_key(&pool)).map(|w|&w.window.ticks);
            let new=serde_json::to_vec(&PoolQuoteInputView{value:&base,ticks,depth:0}).unwrap();
            assert_eq!(old,new,"shape={shape}, including absent vs empty window and decimal extremes");
            let cache=BatchPairFingerprintCache::new(&p,&[(pool,pool)]);
            let mut prefixed=b"rh-pool-quote-input-v3\0".to_vec();prefixed.extend(&old);
            assert_eq!(cache.pool_fingerprints[&pool],crate::window::keccak256(&prefixed));
        }
    }

    #[test]
    #[ignore = "release-only pure FP serialization microbenchmark; synthetic ticks, not live CPU"]
    fn streamed_quote_input_release_microbenchmark() {
        let cfg=Config::default();let wl=watchlist();
        let mut p=Pipeline::new(&cfg,&wl,None,TaxCache::default(),PairPersistenceTable::default(),None);
        let pool=PoolId::Address([0xbb;20]);p.apply_log_state(&sync(0xbb,1,2000));
        let mut win=LocalTickWindow {initialized:true,pinned_block:Some(99),..Default::default()};
        for tick in -1000..1000 {win.ticks.insert(tick*60,i128::from(tick)*1000000000000000000);}
        p.lss.windows.insert(pid_key(&pool),LocalWindow::new(win));
        for trial in 0..8 {
            let start=std::time::Instant::now();let mut old=Vec::new();
            for _ in 0..42 {old=serde_json::to_vec(&pool_final_quote_input(&p,pool)).unwrap();std::hint::black_box(&old);}
            let old_ns=start.elapsed().as_nanos();let start=std::time::Instant::now();let mut new=Vec::new();
            for _ in 0..42 {
                let base=pool_final_quote_input_with_ticks(&p,pool,false);
                new=serde_json::to_vec(&PoolQuoteInputView{value:&base,ticks:Some(&p.lss.windows[&pid_key(&pool)].window.ticks),depth:0}).unwrap();
                std::hint::black_box(&new);
            }
            let new_ns=start.elapsed().as_nanos();assert_eq!(old,new);
            eprintln!("STREAM_FP_BENCH trial={trial} ticks=2000 repeated_pool_inputs=42 old_ns={old_ns} new_ns={new_ns} bytes={}",old.len());
        }
    }

    #[test]
    fn batch_fingerprint_cache_changes_after_mint_tickmap_update() {
        let cfg=Config::default(); let wl=watchlist();
        let mut p=Pipeline::new(&cfg,&wl,None,TaxCache::default(),PairPersistenceTable::default(),None);
        p.apply_log_state(&sync(0xaa,1,2000));
        p.apply_log_state(&sync(0xbb,2,2000));
        let pool=PoolId::Address([0xbb;20]); let other=PoolId::Address([0xaa;20]);
        let win=LocalTickWindow{initialized:true,pinned_block:Some(99),..Default::default()};
        p.lss.windows.insert(pid_key(&pool),LocalWindow::new(win));
        let pairs=vec![(other,pool)];
        let before=BatchPairFingerprintCache::new(&p,&pairs).pair_fingerprint(&other,&pool);
        let mut state=p.store.states.get(&pool).cloned();
        let delta=i128::from(u64::MAX)+1;
        assert!(p.lss.apply_liquidity_delta(&pool.to_hex(),-60,60,delta,Some(100),Some(0),state.as_mut(),Some(3)));
        assert_eq!(p.lss.windows[&pid_key(&pool)].window.ticks.get(&-60),Some(&delta));
        let snapshot=pool_final_quote_input(&p,pool);
        let expected=delta.to_string();
        assert_eq!(snapshot["window"]["quote_window"]["ticks"][0][1].as_str(),Some(expected.as_str()),
            "large V3 Mint net liquidity is preserved losslessly as decimal text");
        let after=BatchPairFingerprintCache::new(&p,&pairs).pair_fingerprint(&other,&pool);
        assert_ne!(before,after,"a V3 Mint tickmap change must change the pair final-input fingerprint");
        assert!(after.starts_with("bfp4:"));
    }

    #[test]
    fn batch_fingerprint_cache_reuses_shared_pool_but_keeps_pair_identity() {
        let cfg=Config::default(); let wl=watchlist();
        let mut p=Pipeline::new(&cfg,&wl,None,TaxCache::default(),PairPersistenceTable::default(),None);
        p.apply_log_state(&sync(0xaa,1,2000));
        p.apply_log_state(&sync(0xbb,2,2000));
        let a=PoolId::Address([0xaa;20]); let b=PoolId::Address([0xbb;20]); let c=PoolId::Address([0xcc;20]);
        p.lss.windows.insert(pid_key(&a),LocalWindow::new(LocalTickWindow::default()));
        p.lss.windows.get_mut(&pid_key(&a)).unwrap().refresh_jitter=0.75;
        let pairs=vec![(a,b),(a,c)];
        let cache=BatchPairFingerprintCache::new(&p,&pairs);
        assert_eq!(cache.pool_fingerprints.len(),3,"shared pool A is snapshotted once for this batch");
        assert_ne!(cache.pair_fingerprint(&a,&b),cache.pair_fingerprint(&a,&c),"pair identity is part of v3 composition");
        let before_jitter_change=cache.pair_fingerprint(&a,&b);
        p.lss.windows.get_mut(&pid_key(&a)).unwrap().refresh_jitter=0.0;
        let after_jitter_change=BatchPairFingerprintCache::new(&p,&pairs).pair_fingerprint(&a,&b);
        assert_eq!(before_jitter_change,after_jitter_change,"scheduler-only refresh jitter is outside the quote-input snapshot");
    }

    #[test]
    fn batch_fingerprint_includes_v4_logged_fee_and_age_clock() {
        let cfg=Config::default(); let wl=watchlist();
        let mut p=Pipeline::new(&cfg,&wl,None,TaxCache::default(),PairPersistenceTable::default(),None);
        p.apply_log_state(&sync(0xaa,1,2000));
        p.apply_log_state(&sync(0xbb,2,2000));
        let a=PoolId::Address([0xaa;20]); let b=PoolId::Address([0xbb;20]);
        p.lss.windows.insert(pid_key(&b),LocalWindow::new(LocalTickWindow::default()));
        let pairs=vec![(a,b)];
        let initial=BatchPairFingerprintCache::new(&p,&pairs).pair_fingerprint(&a,&b);
        p.lss.windows.get_mut(&pid_key(&b)).unwrap().window.revision+=1;
        let revision_changed=BatchPairFingerprintCache::new(&p,&pairs).pair_fingerprint(&a,&b);
        assert_ne!(initial,revision_changed,"window revision participates in the runtime dedup fingerprint");
        let state=p.store.states.get_mut(&b).unwrap();
        state.updated_local_monotonic_ns+=1;
        let age_changed=BatchPairFingerprintCache::new(&p,&pairs).pair_fingerprint(&a,&b);
        assert_ne!(revision_changed,age_changed,"detect_pair's age clock is a final evaluation input");
        p.store.states.get_mut(&b).unwrap().v4_swap_fee_zfo=Some(1234);
        let fee_changed=BatchPairFingerprintCache::new(&p,&pairs).pair_fingerprint(&a,&b);
        assert_ne!(age_changed,fee_changed,"logged V4 direction fee is used by leg quoting");
    }

    fn canonical_empty(block:u64,completed_ns:u64)->crate::block_batch::VerifiedBlockBatch {
        let mut b=BlockBatchBuffer::new(block,[9;32],1,"fixture-filter".into(),10,completed_ns+1);
        b.seal_canonical(crate::block_batch::CanonicalLogsSeal{epoch:1,block,canonical_hash_before:[9;32],canonical_hash_after:[9;32],
            filter_fingerprint:"fixture-filter".into(),response_complete:true,started_ns:completed_ns-10,completed_ns,completed_wall:101.0},vec![]).unwrap()
    }
    fn canonical_with_logs(logs:Vec<DecodedLog>,block:u64,completed_ns:u64)->crate::block_batch::VerifiedBlockBatch {
        let mut b=BlockBatchBuffer::new(block,[9;32],1,"fixture-filter".into(),10,completed_ns+1);
        let entries:Vec<_>=logs.into_iter().map(|log|BufferedLog{log,block_hash:[9;32],epoch:1,applied_jobs:vec![]}).collect();
        for entry in entries.iter().cloned(){b.push(entry).unwrap();}
        b.seal_canonical(crate::block_batch::CanonicalLogsSeal{epoch:1,block,canonical_hash_before:[9;32],canonical_hash_after:[9;32],
            filter_fingerprint:"fixture-filter".into(),response_complete:true,started_ns:completed_ns-10,completed_ns,completed_wall:102.0},entries).unwrap()
    }
    #[test]
    fn block_final_state_apply_has_no_evaluation_and_same_tx_final_state() {
        let cfg=Config::default(); let wl=watchlist();
        let mut p=Pipeline::new(&cfg,&wl,None,TaxCache::default(),PairPersistenceTable::default(),None);
        assert!(matches!(p.apply_log_state(&sync(0xaa,1,2000)),LogOutcome::Applied{signals,..} if signals.is_empty()));
        assert_eq!(p.audit_bucket_count,0); assert!(p.local2_last_quoted.is_empty()); assert_eq!(p.scheduler_stats.local2_orders_emitted,0);
        let mut p=Pipeline::new(&cfg,&wl,None,TaxCache::default(),PairPersistenceTable::default(),None);
        let result=p.evaluate_verified_batch(batch(vec![sync(0xbb,2,2000),sync(0xaa,1,2000)])).unwrap();
        assert_eq!(result.applied_logs,2); assert_eq!(result.evaluated_pairs.len(),1);
        assert_eq!(p.store.states[&PoolId::Address([0xaa;20])].price,p.store.states[&PoolId::Address([0xbb;20])].price);
        assert!(result.signals.is_empty()); assert_eq!(p.now_ns,2000);
    }
    #[test]
    fn block_final_closure_includes_untouched_ready_counterparts() {
        let cfg=Config::default(); let mut wl=watchlist();
        let a=PoolId::Address([0xaa;20]); let c=PoolId::Address([0xcc;20]);
        let meta=wl.pool_meta[&a].clone(); wl.pool_meta.insert(c,meta);
        wl.pair_to_pools.values_mut().next().unwrap().push(c);
        let mut p=Pipeline::new(&cfg,&wl,None,TaxCache::default(),PairPersistenceTable::default(),None);
        for (addr,index) in [(0xaa,1),(0xbb,2),(0xcc,3)] { p.apply_log_state(&sync(addr,index,2000)); }
        let pairs=p.touched_pair_closure(&HashSet::from([a]));
        assert_eq!(pairs.len(),3); assert!(pairs.windows(2).all(|w|w[0]<w[1]));
        // An installed/fee-only pool need not have a ready state: its exported group still
        // closes over all OTHER ready pools; no synthesized token-pair lookup is needed.
        p.store.states.remove(&c);
        assert_eq!(p.touched_pair_closure(&HashSet::from([c])).len(),1);
        p.batch_touched_pools=Some(HashSet::new());
        p.install_result(BootstrapResult{key:pid_key(&c),win:None,calls:0,pinned:100,err:Some("test completed failure".into())});
        assert!(p.batch_touched_pools.as_ref().unwrap().contains(&c));
    }
    #[test]
    fn block_final_blocked_membership_preserves_order_and_orientation() {
        let a=PoolId::Address([1;20]); let b=PoolId::Address([2;20]); let c=PoolId::Address([3;20]);
        let input=[(b,a),(a,b),(b,c),(c,b),(a,b),(a,c)];
        for mask in 0..64 {
            let mut blocked: Vec<_>=input.iter().enumerate().filter(|(i,_)| mask & (1<<i) !=0)
                .map(|(_,pair)| (*pair,"coverage unavailable")).collect();
            if let Some(first)=blocked.first().copied() { blocked.push((first.0,"different reason")); }
            let original_traces=blocked.clone();
            let membership: HashSet<_>=blocked.iter().map(|(pair,_)| *pair).collect();
            let old: Vec<_>=input.iter().copied().filter(|(a,b)| !blocked.iter().any(|((x,y),_)| x==a && y==b)).collect();
            let new: Vec<_>=input.iter().copied().filter(|pair| !membership.contains(pair)).collect();
            assert_eq!(old,new,"mask={mask}");
            assert_eq!(blocked,original_traces,"membership construction leaves reason/trace Vec unchanged");
        }
    }

    #[test]
    fn block_final_reverse_membership_matches_scan_for_all_touched_and_ready_subsets() {
        let cfg = Config::default();
        let mut wl = watchlist();
        let pools: Vec<_> = (0xaa..=0xad).map(|a| PoolId::Address([a; 20])).collect();
        let base_meta = wl.pool_meta[&pools[0]].clone();
        for pid in &pools { wl.pool_meta.insert(*pid, base_meta.clone()); }
        // Multiple exporter keys, repeated membership, alias-like reversed keys and empty group.
        wl.pair_to_pools.clear();
        wl.pair_to_pools.insert(([0; 20], [1; 20]), vec![pools[0], pools[1], pools[1], pools[2]]);
        wl.pair_to_pools.insert(([1; 20], [0; 20]), vec![pools[1], pools[3]]);
        wl.pair_to_pools.insert(([2; 20], [3; 20]), vec![]);
        let mut p = Pipeline::new(&cfg, &wl, None, TaxCache::default(), PairPersistenceTable::default(), None);
        for (i, addr) in (0xaa..=0xad).enumerate() { p.apply_log_state(&sync(addr, i as u64 + 1, 2000)); }
        let states = p.store.states.clone();
        for ready_mask in 0..16 {
            p.store.states = states.iter().filter(|(pid, _)| pools.iter().position(|x| x == *pid)
                .is_some_and(|i| ready_mask & (1 << i) != 0)).map(|(k,v)| (*k,v.clone())).collect();
            for touched_mask in 0..32 {
                let mut touched: HashSet<_> = pools.iter().enumerate().filter(|(i,_)| touched_mask & (1 << i) != 0)
                    .map(|(_,pid)| *pid).collect();
                if touched_mask & 16 != 0 { touched.insert(PoolId::Address([0xff;20])); }
                let keys: std::collections::BTreeSet<_> = wl.pair_to_pools.iter()
                    .filter(|(_, members)| members.iter().any(|pid| touched.contains(pid)))
                    .map(|(key,_)| *key).collect();
                let mut expected = std::collections::BTreeSet::new();
                for key in keys {
                    let mut ready: Vec<_> = wl.pair_to_pools[&key].iter().copied()
                        .filter(|pid| p.store.states.contains_key(pid)).collect();
                    ready.sort(); ready.dedup();
                    for i in 0..ready.len() { for j in i+1..ready.len() { expected.insert((ready[i],ready[j])); } }
                }
                assert_eq!(p.touched_pair_closure(&touched), expected.into_iter().collect::<Vec<_>>(),
                    "ready={ready_mask} touched={touched_mask}");
            }
        }
    }

    #[test]
    fn block_final_reverse_membership_falls_back_when_public_watchlist_is_replaced() {
        let cfg=Config::default();let wl=watchlist();let mut replacement=wl.clone();
        let a=PoolId::Address([0xaa;20]);let b=PoolId::Address([0xbb;20]);let c=PoolId::Address([0xcc;20]);
        let meta=wl.pool_meta[&a].clone();replacement.pool_meta.insert(c,meta);
        replacement.pair_to_pools.clear();replacement.pair_to_pools.insert(([7;20],[8;20]),vec![c,a]);
        let mut p=Pipeline::new(&cfg,&wl,None,TaxCache::default(),PairPersistenceTable::default(),None);
        p.apply_log_state(&sync(0xaa,1,2000));p.apply_log_state(&sync(0xbb,2,2000));
        let mut state=p.store.states[&a].clone();state.pool=c;p.store.states.insert(c,state);
        p.wl=&replacement;
        assert_eq!(p.touched_pair_closure(&HashSet::from([c])),vec![(a,c)]);
        assert!(p.touched_pair_closure(&HashSet::from([b])).is_empty());
        p.wl=&wl;assert_eq!(p.touched_pair_closure(&HashSet::from([a])),vec![(a,b)]);
    }

    #[test]
    fn block_final_checkpoint_rejects_replay_epoch_and_clock_regression() {
        fn empty(block:u64,epoch:u64,ns:u64) -> crate::block_batch::VerifiedBlockBatch {
            let mut b=BlockBatchBuffer::new(block,[9;32],epoch,"fixture".into(),10,10000);
            b.seal_offline(OfflineCorpusSeal{epoch,input_fingerprint:"test".into(),completed_ns:ns,completed_wall:101.0}).unwrap()
        }
        let cfg=Config::default();let wl=watchlist();
        let mut p=Pipeline::new(&cfg,&wl,None,TaxCache::default(),PairPersistenceTable::default(),None);
        p.evaluate_verified_batch(empty(100,1,2000)).unwrap();
        assert_eq!(p.evaluate_verified_batch(empty(100,1,2001)).err(),Some("duplicate or descending block batch"));
        assert_eq!(p.evaluate_verified_batch(empty(99,1,2001)).err(),Some("duplicate or descending block batch"));
        assert_eq!(p.evaluate_verified_batch(empty(101,2,2001)).err(),Some("epoch change requires explicit runtime resync"));
        assert_eq!(p.evaluate_verified_batch(empty(101,1,1999)).err(),Some("batch completion clock regression"));
        assert!(p.store.states.is_empty());
    }

    #[test]
    fn block_final_canonical_api_rejects_height_gap_before_advancing_coverage() {
        let cfg=Config::default();let wl=watchlist();
        let mut p=Pipeline::new(&cfg,&wl,None,TaxCache::default(),PairPersistenceTable::default(),None);
        p.enable_block_final_runtime(100);
        p.evaluate_verified_batch(canonical_empty(100,2000)).unwrap();
        assert_eq!(p.evaluate_verified_batch(canonical_empty(102,3000)).err(),Some("canonical block batch gap requires explicit resync"));
    }

    #[test]
    fn startup_state_only_catchup_applies_state_and_retains_dirty_pairs_for_next_quote() {
        let cfg=Config::default();let wl=watchlist();
        let mut p=Pipeline::new(&cfg,&wl,None,TaxCache::default(),PairPersistenceTable::default(),None);
        p.enable_block_final_runtime(99);
        let caught=p.apply_verified_batch_state_only(canonical_with_logs(
            vec![sync(0xaa,1,2000),sync(0xbb,2,2000)],100,2000)).unwrap();
        assert_eq!(caught.applied_logs,2);
        assert!(caught.evaluated_pairs.is_empty());
        assert!(caught.signals.is_empty());
        assert!(p.worker_dirty_pools.contains(&PoolId::Address([0xaa;20])));
        assert!(p.worker_dirty_pools.contains(&PoolId::Address([0xbb;20])));
        let mut next=sync(0xaa,3,2100);next.block=101;
        let evaluated=p.evaluate_verified_batch(canonical_with_logs(vec![next],101,3000)).unwrap();
        assert_eq!(evaluated.evaluated_pairs.len(),1,"dirty startup closure reaches the first candidate-bearing block");
        assert!(evaluated.touched_pools.contains(&PoolId::Address([0xbb;20])));
    }
    #[test]
    fn block_final_installed_snapshot_cannot_overwrite_already_logged_state() {
        let cfg=Config::default();let wl=watchlist();let pid=PoolId::Address([0xaa;20]);
        let mut p=Pipeline::new(&cfg,&wl,None,TaxCache::default(),PairPersistenceTable::default(),None);
        p.apply_log_state(&sync(0xaa,1,2000));
        p.batch_touched_pools=Some(HashSet::new());
        let win=LocalTickWindow{initialized:true,pinned_block:Some(100),sqrt_price_x96:Some(ruint::aliases::U256::from(1u64)),tick:Some(7),..Default::default()};
        p.install_result(BootstrapResult{key:pid_key(&pid),win:Some(win.clone()),calls:0,pinned:100,err:None});
        assert_eq!(p.store.states[&pid].log_index,Some(1));
        assert_eq!(p.store.states[&pid].sqrt_price_x96,None);
        assert_eq!(p.scheduler_stats.window_state_overrides,0);
        // The old entry point retains its existing same-pinned-block snapshot override rule.
        p.batch_touched_pools=None;
        p.install_result(BootstrapResult{key:pid_key(&pid),win:Some(win),calls:0,pinned:100,err:None});
        assert_eq!(p.store.states[&pid].log_index,None);
        assert_eq!(p.scheduler_stats.window_state_overrides,1);
    }
    #[test]
    fn block_final_next_batch_prearrival_keeps_raw_trace_and_monotonic_apply_clock() {
        let cfg=Config::default();let wl=watchlist();
        let mut p=Pipeline::new(&cfg,&wl,None,TaxCache::default(),PairPersistenceTable::default(),None);
        p.evaluate_verified_batch(batch(vec![sync(0xaa,1,2000)])).unwrap();
        let mut log=sync(0xaa,2,2500); log.block=101;
        let original_recv=log.recv_ns;
        let mut b=BlockBatchBuffer::new(101,[9;32],1,"fixture".into(),10,10000);
        b.push(BufferedLog{log,block_hash:[9;32],epoch:1,applied_jobs:vec![]}).unwrap();
        let next=b.seal_offline(OfflineCorpusSeal{epoch:1,input_fingerprint:"fixture".into(),completed_ns:3000,completed_wall:102.0}).unwrap();
        assert_eq!(next.logs()[0].log.recv_ns,original_recv);
        let result=p.evaluate_verified_batch(next).unwrap();
        assert_eq!(result.applied_logs,1);
        assert_eq!(p.store.states[&PoolId::Address([0xaa;20])].updated_local_monotonic_ns,2000);
        assert_eq!(p.now_ns,3000);
    }
    #[test]
    fn block_final_empty_has_no_fake_anchor_and_live_adapter_is_closed() {
        let cfg=Config::default();let wl=watchlist();
        let mut p=Pipeline::new(&cfg,&wl,None,TaxCache::default(),PairPersistenceTable::default(),None);
        assert!(p.evaluate_verified_batch(batch(vec![])).unwrap().signals.is_empty());
        p.live_mode=true;
        assert_eq!(p.evaluate_verified_batch(batch(vec![])).err(),Some("live block-final adapter not enabled"));
    }

    #[test]
    fn block_final_empty_batch_preserves_worker_dirty_until_real_anchor() {
        let cfg=Config::default();let wl=watchlist();
        let mut p=Pipeline::new(&cfg,&wl,None,TaxCache::default(),PairPersistenceTable::default(),None);
        p.enable_block_final_runtime(99);
        let dirty=PoolId::Address([0xaa;20]);
        p.apply_log_state(&sync(0xaa,1,2000));p.apply_log_state(&sync(0xbb,2,2000));
        p.worker_dirty_pools.insert(dirty);
        let (job_tx,_job_rx)=crossbeam_channel::unbounded();
        let (result_tx,result_rx)=crossbeam_channel::unbounded();
        p.set_worker_channels(job_tx,result_rx);
        result_tx.send(WorkerResult::MarketRefs{id:Some(4),base_fee_wei:Ok(42),wall:101.0}).unwrap();
        let empty=p.evaluate_verified_batch(canonical_empty(100,2000)).unwrap();
        assert!(empty.evaluated_pairs.is_empty());
        assert!(p.worker_dirty_pools.contains(&dirty), "empty block cannot consume an unevaluated worker change");
        assert!(p.worker_market_dirty,"empty block must retain MarketRefs worker updates");
        let mut next_log=sync(0xaa,3,2100);next_log.block=101;
        let sealed=canonical_with_logs(vec![next_log],101,3000);
        let later=p.evaluate_verified_batch(sealed).unwrap();
        assert!(later.touched_pools.contains(&PoolId::Address([0xbb;20])));
        assert_eq!(later.evaluated_pairs.len(),1,"pending worker and market changes close over the real next anchor");
        assert!(!p.worker_market_dirty);
    }

    #[test]
    fn block_final_failed_window_replay_stays_invalid_when_coverage_advances() {
        let cfg=Config::default();let wl=watchlist();
        let mut p=Pipeline::new(&cfg,&wl,None,TaxCache::default(),PairPersistenceTable::default(),None);
        p.enable_block_final_runtime(100);
        let key=pid_key(&PoolId::Address([0xbb;20]));
        let win=crate::window::LocalTickWindow{initialized:true,pinned_block:Some(100),..Default::default()};
        let mut window=LocalWindow::new(win); window.covered_through_block=None; window.coverage_valid=false;
        p.lss.windows.insert(key.clone(),window);
        assert!(p.advance_window_coverage(105).is_ok());
        assert!(!p.lss.windows[&key].coverage_valid);
        assert_eq!(p.lss.windows[&key].covered_through_block,None);
    }

    #[test]
    fn block_final_v3_snapshot_refresh_replays_mint_burn_once_and_reaches_quote_path() {
        // Exact TickMath interval for the shared fixture sqrt price.
        let fixture_sqrt=4_371_930_327_012_593_503_305_728u128;
        assert!((4371810997721226305160785u128..4372029582806621840435676u128).contains(&fixture_sqrt));
        let cfg=Config::default();let wl=block_final_v3_watchlist();
        let mut tax=TaxCache::default();let weth="0x0bd7d308f8e1639fab988df18a8011f41eacad73";
        for (kind,pool) in [("V2_PAIR","0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"),("V3_POOL","0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb")] {
            tax.tax_results.insert(format!("{weth}|{kind}|{pool}"),serde_json::json!({"rule_version":1,"deficit_bps":0.0}));
        }
        let mut p=Pipeline::new(&cfg,&wl,None,tax,PairPersistenceTable::default(),Some(3000.0));
        p.enable_block_final_runtime(100);
        let v2=PoolId::Address([0xaa;20]);let v3=PoolId::Address([0xbb;20]);let key=pid_key(&v3);
        p.apply_log_state(&sync_wide(0xaa,1,10_000_000_000_000_000_000,30_000_000_000));
        p.apply_log_state(&v3_swap(0xbb,100,2,4_371_930_327_012_593_503_305_728,1_000_000_000_000_000_000,-196108));
        let mut mint=liquidity_event(0xbb,101,1,true,10_000_000_000_000_000);let mut burn=liquidity_event(0xbb,101,2,false,4_000_000_000_000_000);
        mint.recv_ns=Some(1500);burn.recv_ns=Some(1501);
        p.evaluate_verified_batch(batch_at(vec![mint,burn],2000)).unwrap();
        assert_eq!(p.liquidity_event_ledger.len(),2,"both complete canonical Mint/Burn events enter the refresh ledger");
        let lower=-196120;let upper=-196100;
        let mut ticks=std::collections::BTreeMap::new();ticks.insert(lower,1_000_000_000_000_000_000i128);ticks.insert(upper,-1_000_000_000_000_000_000i128);
        let snapshot=||LocalTickWindow{initialized:true,pinned_block:Some(100),sqrt_price_x96:Some(ruint::aliases::U256::from(4_371_930_327_012_593_503_305_728u128)),
            tick:Some(-196108),tick_spacing:10,fee_pips:500,liquidity:Some(ruint::aliases::U256::from(1_000_000_000_000_000_000u128)),ticks:ticks.clone().into(),..Default::default()};
        for _ in 0..2 {p.batch_touched_pools=None;p.install_result(BootstrapResult{key:key.clone(),win:Some(snapshot()),calls:1,pinned:100,err:None});
            let window=&p.lss.windows[&key];assert_eq!(window.window.ticks.get(&lower),Some(&1_006_000_000_000_000_000));assert_eq!(window.window.ticks.get(&upper),Some(&-1_006_000_000_000_000_000));
            assert_eq!(window.applied_event_ids.len(),2,"fresh snapshot replays each canonical event exactly once");assert!(window.coverage_valid);
            assert_eq!(window.window.liquidity,Some(ruint::aliases::U256::from(1_006_000_000_000_000_000u128)),"Mint/Burn active liquidity delta must not be lost or doubled on refresh");
        }
        let mut a=sync_wide(0xaa,3,10_000_000_000_000_000_000,30_000_000_000);a.block=102;a.recv_ns=Some(2500);
        let b=v3_swap(0xbb,102,4,4_371_930_327_012_593_503_305_728,1_006_000_000_000_000_000,-196108);
        let result=p.evaluate_verified_batch(batch_at(vec![a,b],3000)).unwrap();
        assert_eq!(result.evaluated_pairs,vec![(v2,v3)]);
        assert_eq!(p.lss.windows[&key].covered_through_block,Some(102));
        assert!(p.pair_window_coverage_error(102,&v2,&v3).is_none(),"trusted replayed V3 ticks must satisfy the original pair quote gate");
        assert!(result.pair_traces.iter().any(|t|t.outcome!=PairEvaluationOutcome::Unknown),"candidate should enter an observable existing signal/estimate gate: {:?}",result.pair_traces);
    }

    #[test]
    fn block_final_v3_duplicate_ledger_replay_failure_stays_sticky() {
        let cfg=Config::default();let wl=block_final_v3_watchlist();
        let mut p=Pipeline::new(&cfg,&wl,None,TaxCache::default(),PairPersistenceTable::default(),Some(3000.0));
        p.enable_block_final_runtime(100);
        let pid=PoolId::Address([0xbb;20]);let key=pid_key(&pid);let event=liquidity_event(0xbb,101,7,true,10_000_000_000_000_000);
        // This malformed ledger fixture duplicates one canonical event identity. The first replay
        // changes the tickmap; the second is rejected by LocalStateStore's event-id guard.
        p.liquidity_event_ledger.push_back(event.clone());p.liquidity_event_ledger.push_back(event);
        p.liquidity_ledger_start_block=Some(100);
        let mut ticks=std::collections::BTreeMap::new();ticks.insert(-196120,1_000_000_000_000_000_000i128);ticks.insert(-196100,-1_000_000_000_000_000_000i128);
        let win=LocalTickWindow{initialized:true,pinned_block:Some(100),sqrt_price_x96:Some(ruint::aliases::U256::from(4_371_930_327_012_593_503_305_728u128)),tick:Some(-196108),tick_spacing:10,
            liquidity:Some(ruint::aliases::U256::from(1_000_000_000_000_000_000u128)),ticks:ticks.into(),..Default::default()};
        p.install_result(BootstrapResult{key:key.clone(),win:Some(win),calls:1,pinned:100,err:None});
        assert_eq!(p.lss.windows[&key].window.ticks.get(&-196120),Some(&1_010_000_000_000_000_000));
        assert_eq!(p.lss.windows[&key].window.ticks.get(&-196100),Some(&-1_010_000_000_000_000_000));
        assert_eq!(p.lss.windows[&key].window.liquidity,Some(ruint::aliases::U256::from(1_010_000_000_000_000_000u128)));
        assert!(!p.lss.windows[&key].coverage_valid,"one failed replay must invalidate the whole snapshot proof");
        assert_eq!(p.lss.windows[&key].covered_through_block,None);
        p.advance_window_coverage(105).unwrap();
        assert!(!p.lss.windows[&key].coverage_valid);
        assert_eq!(p.lss.windows[&key].covered_through_block,None,"later canonical advancement cannot heal a failed replay");
    }

    #[test]
    fn block_final_future_store_pin_fails_closed_for_touched_pair() {
        let cfg=Config::default();let wl=watchlist();
        let mut p=Pipeline::new(&cfg,&wl,None,TaxCache::default(),PairPersistenceTable::default(),None);
        p.enable_block_final_runtime(99);
        let mut log=sync(0xaa,1,2000);log.block=101;
        let mut other=sync(0xbb,2,1000);other.block=101;
        p.apply_log_state(&sync(0xaa,1,2000)); p.apply_log_state(&sync(0xbb,2,1000));
        p.store.states.get_mut(&PoolId::Address([0xbb;20])).unwrap().block_number=102;
        let mut b=BlockBatchBuffer::new(101,[9;32],1,"fixture-filter".into(),10,10000);
        b.push(BufferedLog{log,block_hash:[9;32],epoch:1,applied_jobs:vec![]}).unwrap();
        let sealed=b.seal_offline(OfflineCorpusSeal{epoch:1,input_fingerprint:"synthetic-test-subset".into(),completed_ns:2000,completed_wall:101.0}).unwrap();
        let result=p.evaluate_verified_batch(sealed).unwrap();
        assert_eq!(result.candidate_count,0);
        assert!(result.pair_traces.iter().any(|t|t.gate_reason.as_deref()==Some("pair closure Store state is pinned after quote block")));
    }

    #[test]
    fn block_final_future_window_pin_fails_closed_for_touched_pair() {
        let cfg=Config::default();
        let raw: serde_json::Value=serde_json::from_str(include_str!("../tests/fixtures/test_watchlist.json")).unwrap();
        let wl=RuntimeWatchlist::from_exported(serde_json::from_value(raw).unwrap()).unwrap();
        let mut p=Pipeline::new(&cfg,&wl,None,TaxCache::default(),PairPersistenceTable::default(),Some(3000.0));
        p.enable_block_final_runtime(100);
        let v3=PoolId::Address([0xbb;20]);
        let win=crate::window::LocalTickWindow { initialized:true, pinned_block:Some(101), tick:Some(0), ..Default::default() };
        let mut local=LocalWindow::new(win);local.coverage_valid=true;
        p.lss.windows.insert(pid_key(&v3),local);
        let e=p.evaluate_verified_batch(batch(vec![sync(0xaa,1,2000),sync(0xbb,2,1000)])).unwrap();
        assert_eq!(e.candidate_count,0);
        assert!(e.pair_traces.iter().any(|t|t.gate_reason.as_deref().is_some_and(|r|r.contains("pinned after quote block"))));
    }

    #[test]
    fn background_complete_cold_group_best1_matches_old_plan_and_commits_suppressed_owner_tickets() {
        let mut raw: serde_json::Value=serde_json::from_str(include_str!("../tests/fixtures/test_watchlist.json")).unwrap();
        let weth="0x0bd7d308f8e1639fab988df18a8011f41eacad73";
        let usdg="0x5fc5360d0400a0fd4f2af552add042d716f1d168";
        let factory="0x8bceaa40b9acdfaedf85adf4ff01f5ad6517937f";
        let a="0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
        let b="0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb";
        let c="0xcccccccccccccccccccccccccccccccccccccccc";
        for address in [a,b,c] {
            raw["pools"][address]["token0"]=weth.into(); raw["pools"][address]["token1"]=usdg.into();
            raw["pools"][address]["factory"]=factory.into(); raw["pools"][address]["usd_volume"]=500000.0.into();
            raw["pools"][address]["fee_bps"]=30.0.into(); raw["pools"][address]["fee_ok"]=true.into();
            raw["pools"][address]["is_v3"]=false.into(); raw["pools"][address]["venue"]="uniswap_v2".into();
        }
        raw["pools"][c]=raw["pools"][a].clone();
        raw["pools"][c]["pool"]=c.into();
        raw["pair_index"][0]["pair"]=serde_json::json!([weth,usdg]);
        raw["pair_index"][0]["pools"].as_array_mut().unwrap().push(serde_json::json!(c));
        let outside="0xdddddddddddddddddddddddddddddddddddddddd";
        raw["pools"][outside]=raw["pools"][a].clone();raw["pools"][outside]["pool"]=outside.into();
        let wl=RuntimeWatchlist::from_exported(serde_json::from_value(raw).unwrap()).unwrap();
        let mut tax=TaxCache::default();
        for pool in [a,b,c] { tax.tax_results.insert(format!("{weth}|V2_PAIR|{pool}"),serde_json::json!({"rule_version":1,"deficit_bps":0.0})); }
        let cfg=Config{orders_per_log:crate::config::OrdersPerLog::Best1,..Config::default()};
        let make=|| {
            let mut p=Pipeline::new(&cfg,&wl,None,tax.clone(),PairPersistenceTable::default(),Some(3000.0));
            p.enable_block_final_runtime(99);p.set_split_scan_enabled(true);p.set_winner_dedup_on_sent(true);
            for (address,index,reserve) in [(0xaa,1,30_000_000_000),(0xbb,2,30_500_000_000),(0xcc,3,30_000_000_000)] {
                let mut log=sync_wide(address,index,10_000_000_000_000_000_000,reserve);log.block=99;p.apply_log_state(&log);
            }
            p
        };
        let anchor=sync_wide(0xdd,4,10_000_000_000_000_000_000,30_000_000_000);
        let mut old=make();old.set_split_scan_enabled(false);old.worker_market_dirty=true;
        let old_result=old.evaluate_verified_batch(canonical_with_logs(vec![anchor.clone()],100,2000)).unwrap();
        let old_order=old_result.signals.iter().find_map(|s|s.order.as_ref()).unwrap();
        assert!(old_result.suppressed_best1>0,"must be genuine competing candidates");
        let mut owner=make();let hot=owner.evaluate_verified_batch(canonical_with_logs(vec![anchor.clone()],100,2000)).unwrap();
        assert!(hot.signals.is_empty());
        let snapshot=owner.prepare_background_pair(&anchor,&hot).unwrap();assert_eq!(snapshot.pairs.len(),3);
        let computed=snapshot.evaluate(&cfg,&wl);
        assert_eq!(computed.signals.iter().filter(|s|s.order.is_some()).count(),1);
        assert_eq!(computed.suppressed.len(),old_result.suppressed_best1);
        assert_eq!(serde_json::to_vec(old_order).unwrap(),serde_json::to_vec(computed.signals.iter().find_map(|s|s.order.as_ref()).unwrap()).unwrap());
        let suppressed=computed.suppressed.clone();let accepted=owner.admit_background_pair(computed).unwrap();
        for ticket in suppressed {assert!(owner.local2_dedup_blocks(&ticket.dk,&ticket.fingerprint),"suppressed uses central owner map");}
        // Refused/Error leaves winner uncommitted; a fresh task snapshots central dedup and
        // excludes already-suppressed competitors without suppressing the retryable winner.
        let retry_snapshot=owner.prepare_background_pair(&anchor,&hot).unwrap();
        let retry=retry_snapshot.evaluate(&cfg,&wl);
        assert_eq!(retry.signals.iter().filter(|s|s.order.is_some()).count(),1);
        let retried=owner.admit_background_pair(retry).unwrap();
        assert!(retried.iter().any(|s|s.order.is_some()));
        let winner=accepted.iter().find(|s|s.order.is_some()).unwrap().local2_dedup_ticket.as_ref().unwrap();
        assert!(!owner.local2_dedup_blocks(&winner.dk,&winner.fingerprint),"winner only commits on exact Sent");
        owner.record_local2_order_sent(winner.clone());assert!(owner.local2_dedup_blocks(&winner.dk,&winner.fingerprint));
    }

    #[test]
    fn background_pair_owned_plan_admission_rechecks_fence_gate_dependencies_and_bprime() {
        let cfg=Config::default();
        let mut raw: serde_json::Value=serde_json::from_str(include_str!("../tests/fixtures/test_watchlist.json")).unwrap();
        let weth="0x0bd7d308f8e1639fab988df18a8011f41eacad73";
        let usdg="0x5fc5360d0400a0fd4f2af552add042d716f1d168";
        let factory="0x8bceaa40b9acdfaedf85adf4ff01f5ad6517937f";
        for address in ["0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"] {
            raw["pools"][address]["token0"]=weth.into();
            raw["pools"][address]["token1"]=usdg.into();
            raw["pools"][address]["factory"]=factory.into();
            raw["pools"][address]["usd_volume"]=500000.0.into();
            raw["pools"][address]["fee_bps"]=30.0.into();
            raw["pools"][address]["fee_ok"]=true.into();
        }
        raw["pools"]["0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"]["is_v3"]=false.into();
        raw["pools"]["0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"]["venue"]="uniswap_v2".into();
        raw["pools"]["0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"]["venue"]="uniswap_v2".into();
        raw["pair_index"][0]["pair"]=serde_json::json!([weth,usdg]);
        let extra="0xcccccccccccccccccccccccccccccccccccccccc";
        raw["pools"][extra]=raw["pools"]["0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"].clone();
        raw["pools"][extra]["pool"]=extra.into();
        let wl=RuntimeWatchlist::from_exported(serde_json::from_value(raw).unwrap()).unwrap();
        let mut tax=TaxCache::default();
        for pool in ["0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"] {
            tax.tax_results.insert(format!("{weth}|V2_PAIR|{pool}"),serde_json::json!({"rule_version":1,"deficit_bps":0.0}));
        }
        let make=|| {
            let mut p=Pipeline::new(&cfg,&wl,None,tax.clone(),PairPersistenceTable::default(),Some(3000.0));
            p.enable_block_final_runtime(99); p.set_split_scan_enabled(true);
            p.apply_log_state(&sync_wide(0xaa,1,10_000_000_000_000_000_000,30_000_000_000));
            p.apply_log_state(&sync_wide(0xbb,2,10_000_000_000_000_000_000,30_450_000_000));
            p
        };
        let anchor=sync_wide(0xcc,3,10_000_000_000_000_000_000,30_000_000_000);
        let capture=|p:&mut Pipeline| {
            let hot=p.evaluate_verified_batch(canonical_with_logs(vec![anchor.clone()],100,2000)).unwrap();
            assert!(hot.evaluated_pairs.is_empty());
            p.prepare_background_pair(&anchor,&hot).expect("real cold pair snapshot")
        };
        let mut p=make(); let snapshot=capture(&mut p);
        let worker=p.spawn_background_pair_worker().unwrap();
        let fence=snapshot.fence();
        assert!(worker.try_submit(fence,snapshot).is_ok());
        let start=std::time::Instant::now();
        let computed=loop {
            if let Some(result)=worker.try_take().unwrap(){break result.value;}
            assert!(start.elapsed()<std::time::Duration::from_secs(2),"actual detached worker must finish");
            std::thread::sleep(std::time::Duration::from_millis(1));
        };
        let order=computed.signals.iter().find_map(|s|s.order.as_ref()).expect("nonzero production cold plan");
        let bytes=serde_json::to_vec(order).unwrap();
        let reference=p.try_signal(&PoolId::Address([0xaa;20]),&PoolId::Address([0xbb;20]),&anchor).unwrap();
        assert_eq!(bytes,serde_json::to_vec(reference.order.as_ref().unwrap()).unwrap());
        assert_eq!(p.admit_background_pair(computed).err(),Some("background dependency changed"),"same authoritative owner map, not worker-private map");
        let mut p=make();let snapshot=capture(&mut p);let computed=snapshot.evaluate(&cfg,&wl);
        let sig=p.admit_background_pair(computed).unwrap().into_iter().find(|s|s.order.is_some()).unwrap(); assert!(sig.order.is_some());
        let mut p=make();let snapshot=capture(&mut p);let computed=snapshot.evaluate(&cfg,&wl);
        p.market.base_fee_wei=Some(999999);
        assert_eq!(p.admit_background_pair(computed).err(),Some("background dependency changed"));
        let mut p=make();let snapshot=capture(&mut p);let computed=snapshot.evaluate(&cfg,&wl);
        p.set_gate_in_flight_reader(Arc::new(||true));
        assert_eq!(p.admit_background_pair(computed).err(),Some("background Gate in flight"));
        let mut p=make();let snapshot=capture(&mut p);let mut computed=snapshot.evaluate(&cfg,&wl);computed.fence.block_hash=[7;32];
        assert_eq!(p.admit_background_pair(computed).err(),Some("stale background frame"));
        let mut p=make();let snapshot=capture(&mut p);let computed=snapshot.evaluate(&cfg,&wl);
        p.audit_bucket_sec=p.now_mono() as i64; p.audit_bucket_count=LOCAL_AUDIT_MAX_PER_SEC;
        assert_eq!(p.admit_background_pair(computed).err(),Some("background owner audit budget exhausted"));
        let mut p=make();
        for i in 0..100_000 {
            p.tax_cache.tax_results.insert(format!("unrelated-{i}"),serde_json::json!({"payload":"x".repeat(512)}));
            p.pair_persistence.entries.insert(format!("unrelated-{i}"),crate::types::PairPersistenceEntry{close_le1_frac:Some(0.5),p_duration_le1:None,duration_p50:Some(10.0),insufficient:false});
        }
        let started=std::time::Instant::now();let snapshot=capture(&mut p);let capture_us=started.elapsed().as_micros();
        assert!(snapshot.dependencies.tax.tax_results.len()<=4);assert!(snapshot.dependencies.persistence.entries.len()<=1);assert!(snapshot.dependencies.fees.factories.len()<=2);
        let computed=snapshot.evaluate(&cfg,&wl);let started=std::time::Instant::now();assert!(p.admit_background_pair(computed).unwrap().into_iter().find(|s|s.order.is_some()).unwrap().order.is_some());
        eprintln!("LARGE_UNRELATED_TABLES tax_entries=100000 payload_bytes=51200000 persistence_entries=100000 capture_us={capture_us} admit_us={}",started.elapsed().as_micros());
        let mut p=make();let snapshot=capture(&mut p);let computed=snapshot.evaluate(&cfg,&wl);
        p.set_background_admission_reader(Arc::new(||false));
        assert_eq!(p.admit_background_pair(computed).err(),Some("background owner source/Gate unavailable"));
        let mut p=make();let snapshot=capture(&mut p);let mut computed=snapshot.evaluate(&cfg,&wl);
        computed.captured_real_ns=rh_hotpath::clock::mono_ns().saturating_sub(60_000_000);
        assert_eq!(p.admit_background_pair(computed).err(),Some("background result TTL exceeded"));
        let mut p=make();let snapshot=capture(&mut p);let computed=snapshot.evaluate(&cfg,&wl);p.revoke_background_frame();
        assert_eq!(p.admit_background_pair(computed).err(),Some("background source revoked"));
    }

    #[test]
    fn shared_audit_budget_uses_mono_seconds_across_wall_clock_jumps() {
        let cfg=Config::default();let wl=watchlist();
        let mut p=Pipeline::new(&cfg,&wl,None,TaxCache::default(),PairPersistenceTable::default(),None);
        p.clock.now_ns=30_500_000_000;p.clock.now_wall=1_800_000_000.0;
        p.audit_bucket_sec=30;p.audit_bucket_count=LOCAL_AUDIT_MAX_PER_SEC;
        assert!(!p.charge_local_audit_budget(1));
        p.clock.now_wall+=1000.0;assert!(!p.charge_local_audit_budget(1),"wall forward cannot reset mono budget");
        p.clock.now_wall-=2000.0;assert!(!p.charge_local_audit_budget(1),"wall backward cannot reset mono budget");
        p.clock.now_ns=31_000_000_000;assert!(p.charge_local_audit_budget(1));
        assert_eq!((p.audit_bucket_sec,p.audit_bucket_count),(31,1));
        assert!(p.charge_local_audit_budget(LOCAL_AUDIT_MAX_PER_SEC-1));
        assert!(!p.charge_local_audit_budget(1));
    }

    #[test]
    fn review_background_rejects_plan_after_owner_mono_audit_budget_exhausted() {
        let cfg=Config::default();
        let mut raw: serde_json::Value=serde_json::from_str(include_str!("../tests/fixtures/test_watchlist.json")).unwrap();
        let weth="0x0bd7d308f8e1639fab988df18a8011f41eacad73";
        let usdg="0x5fc5360d0400a0fd4f2af552add042d716f1d168";
        let factory="0x8bceaa40b9acdfaedf85adf4ff01f5ad6517937f";
        for address in ["0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"] {
            raw["pools"][address]["token0"]=weth.into();
            raw["pools"][address]["token1"]=usdg.into();
            raw["pools"][address]["factory"]=factory.into();
            raw["pools"][address]["usd_volume"]=500000.0.into();
            raw["pools"][address]["fee_bps"]=30.0.into();
            raw["pools"][address]["fee_ok"]=true.into();
        }
        raw["pools"]["0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"]["is_v3"]=false.into();
        raw["pools"]["0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"]["venue"]="uniswap_v2".into();
        raw["pools"]["0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"]["venue"]="uniswap_v2".into();
        raw["pair_index"][0]["pair"]=serde_json::json!([weth,usdg]);
        let extra="0xcccccccccccccccccccccccccccccccccccccccc";
        raw["pools"][extra]=raw["pools"]["0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"].clone();
        raw["pools"][extra]["pool"]=extra.into();
        let wl=RuntimeWatchlist::from_exported(serde_json::from_value(raw).unwrap()).unwrap();
        let mut tax=TaxCache::default();
        for pool in ["0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"] {
            tax.tax_results.insert(format!("{weth}|V2_PAIR|{pool}"),serde_json::json!({"rule_version":1,"deficit_bps":0.0}));
        }
        let make=|| {
            let mut p=Pipeline::new(&cfg,&wl,None,tax.clone(),PairPersistenceTable::default(),Some(3000.0));
            p.enable_block_final_runtime(99); p.set_split_scan_enabled(true);
            p.apply_log_state(&sync_wide(0xaa,1,10_000_000_000_000_000_000,30_000_000_000));
            p.apply_log_state(&sync_wide(0xbb,2,10_000_000_000_000_000_000,30_450_000_000));
            p
        };
        let anchor=sync_wide(0xcc,3,10_000_000_000_000_000_000,30_000_000_000);
        let capture=|p:&mut Pipeline| {
            let hot=p.evaluate_verified_batch(canonical_with_logs(vec![anchor.clone()],100,2000)).unwrap();
            assert!(hot.evaluated_pairs.is_empty());
            p.prepare_background_pair(&anchor,&hot).expect("real cold pair snapshot")
        };
        let mut p=make(); let snapshot=capture(&mut p);
        let computed=snapshot.evaluate(&cfg,&wl);
        assert!(computed.signals.iter().any(|signal|signal.order.is_some()));
        p.audit_bucket_sec=p.now_mono() as i64;
        p.audit_bucket_count=LOCAL_AUDIT_MAX_PER_SEC;
        let baseline=p.try_signal(&PoolId::Address([0xaa;20]),&PoolId::Address([0xbb;20]),&anchor).unwrap();
        assert_eq!(baseline.gate_outcome,"SKIPPED_BUDGET_OR_RATE_LIMIT");
        assert!(baseline.order.is_none());
        assert_eq!(p.admit_background_pair(computed).err(),Some("background owner audit budget exhausted"));
    }

    #[test]
    fn background_typed_frame_tracks_absence_provenance_clock_and_float_bits() {
        let cfg=Config::default();let wl=watchlist();
        let mut p=Pipeline::new(&cfg,&wl,None,TaxCache::default(),PairPersistenceTable::default(),Some(0.0));
        p.enable_block_final_runtime(99);p.set_split_scan_enabled(true);
        p.apply_log_state(&sync(0xaa,1,2000));p.apply_log_state(&sync(0xbb,2,2000));
        let pool=PoolId::Address([0xbb;20]);
        let mut local=LocalWindow::new(LocalTickWindow{initialized:true,pinned_block:Some(99),..Default::default()});
        local.coverage_valid=true;local.covered_through_block=Some(100);p.lss.windows.insert(pid_key(&pool),local);
        let pairs=vec![(PoolId::Address([0xaa;20]),pool)];
        let (tax,persistence,fees,tax_keys,persistence_keys,factories)=p.background_group_resources(&pairs);
        let deps=BackgroundDependencies{states:p.store.states.iter().map(|(pid,state)|(*pid,state.clone())).collect(),
            windows:p.lss.windows.iter().map(|(k,w)|(k.clone(),w.clone())).collect(),market:p.market.clone(),tax,persistence,fees,
            flash:p.flashloan_caps.clone(),tax_keys,persistence_keys,factories,now_ns:p.now_ns,now_wall:p.now_wall,
            feed_head:p.current_feed_head(),clock_ns:p.clock.now_ns,clock_wall:p.clock.now_wall,
            quote_clock_ns:p.clock.quote_clock.ns.load(std::sync::atomic::Ordering::Relaxed),
            cfg_identity:p.cfg as *const Config as usize,wl_identity:p.wl as *const RuntimeWatchlist as usize,
            dedup_entries:p.background_group_dedup(&pairs),dedup_keys:p.background_group_dedup_keys(&pairs),clock_mode:p.clock.mode};
        assert!(p.background_dependencies_match(&deps,&pairs));
        p.market.eth_price_usd=Some(-0.0);assert!(!p.background_dependencies_match(&deps,&pairs));p.market=deps.market.clone();
        let taxkey=deps.tax_keys[0].clone();p.tax_cache.tax_results.insert(taxkey.clone(),serde_json::json!({"deficit_bps":0.0}));
        assert!(!p.background_dependencies_match(&deps,&pairs));p.tax_cache.tax_results.remove(&taxkey);
        let key=deps.persistence_keys[0].clone();p.pair_persistence.entries.insert(key.clone(),crate::types::PairPersistenceEntry{close_le1_frac:None,p_duration_le1:None,duration_p50:None,insufficient:true});
        assert!(!p.background_dependencies_match(&deps,&pairs));p.pair_persistence.entries.remove(&key);
        let window=p.lss.windows.get_mut(&pid_key(&pool)).unwrap();window.coverage_valid=false;
        assert!(!p.background_dependencies_match(&deps,&pairs));p.lss.windows.insert(pid_key(&pool),deps.windows[0].1.clone());
        p.lss.windows.get_mut(&pid_key(&pool)).unwrap().refresh_jitter= -0.0;
        assert!(!p.background_dependencies_match(&deps,&pairs));p.lss.windows.insert(pid_key(&pool),deps.windows[0].1.clone());
        p.lss.windows.get_mut(&pid_key(&pool)).unwrap().window.onchain_fee_pips=Some(777);
        assert!(!p.background_dependencies_match(&deps,&pairs));p.lss.windows.insert(pid_key(&pool),deps.windows[0].1.clone());
        p.store.states.get_mut(&pool).unwrap().reserve_source_log_index=Some(999);
        assert!(!p.background_dependencies_match(&deps,&pairs));
        p.store.states=deps.states.iter().cloned().collect();
        p.store.states.get_mut(&pool).unwrap().price=f64::from_bits(0x7ff8_0000_0000_0001);
        assert!(!p.background_dependencies_match(&deps,&pairs),"nonfinite changed state fails closed");
        p.store.states=deps.states.iter().cloned().collect();
        p.lss.windows.get_mut(&pid_key(&pool)).unwrap().applied_event_ids.insert((100,999));
        assert!(!p.background_dependencies_match(&deps,&pairs));p.lss.windows.insert(pid_key(&pool),deps.windows[0].1.clone());
        p.lss.windows.get_mut(&pid_key(&pool)).unwrap().window.ticks.insert(42,99);
        assert!(!p.background_dependencies_match(&deps,&pairs));p.lss.windows.insert(pid_key(&pool),deps.windows[0].1.clone());
        p.market.last_refresh_mono=Some(12.0);assert!(!p.background_dependencies_match(&deps,&pairs));p.market=deps.market.clone();
        p.market.base_fee_source=Some("failed_refresh".into());assert!(!p.background_dependencies_match(&deps,&pairs));p.market=deps.market.clone();
        p.flashloan_caps.weth=Some(ruint::aliases::U256::from(1));assert!(!p.background_dependencies_match(&deps,&pairs));p.flashloan_caps=deps.flash.clone();
        if let Some(factory)=deps.factories.first() {
            p.v2_fee_table.factories.insert(*factory,rh_core::v2_math::V2FeeTableEntry{fee_numerator:3,fee_denominator:1000,source:"mutation".into(),verified:true});
            assert!(!p.background_dependencies_match(&deps,&pairs));p.v2_fee_table=deps.fees.clone();
        }
        p.feed_head=Some(999);assert!(!p.background_dependencies_match(&deps,&pairs));p.feed_head=deps.feed_head;
        let other_cfg=cfg.clone();p.cfg=&other_cfg;assert!(!p.background_dependencies_match(&deps,&pairs));p.cfg=&cfg;
        let other_wl=wl.clone();p.wl=&other_wl;assert!(!p.background_dependencies_match(&deps,&pairs));p.wl=&wl;
        let entry=crate::types::PairPersistenceEntry{close_le1_frac:Some(0.0),p_duration_le1:None,duration_p50:None,insufficient:false};
        let mut changed=entry.clone();changed.close_le1_frac=Some(-0.0);assert!(!persistence_bits_eq(Some(&entry),Some(&changed)));
        p.clock.quote_clock.ns.fetch_add(1,std::sync::atomic::Ordering::Relaxed);
        assert!(!p.background_dependencies_match(&deps,&pairs));
        let mut deps=deps;p.store.states=deps.states.iter().cloned().collect();
        p.clock.quote_clock.ns.store(deps.quote_clock_ns,std::sync::atomic::Ordering::Relaxed);
        let nan=f64::from_bits(0x7ff8_0000_0000_0001);p.store.states.get_mut(&pool).unwrap().price=nan;
        deps.states.iter_mut().find(|(pid,_)|*pid==pool).unwrap().1.price=nan;
        assert!(!p.background_dependencies_match(&deps,&pairs),"identical NaN state bits deliberately fail closed");
        assert!(!json_bits_eq(&serde_json::json!(0.0),&serde_json::json!(-0.0)));
    }

    #[test]
    fn background_observation_denominator_is_read_only_and_empty_batch_visible() {
        let cfg=Config::default();let mut wl=watchlist();
        for meta in wl.pool_meta.values_mut(){meta.is_v3=false;meta.is_v4=false;}
        let mut p=Pipeline::new(&cfg,&wl,None,TaxCache::default(),PairPersistenceTable::default(),None);
        p.set_split_scan_enabled(true);
        p.apply_log_state(&sync(0xaa,1,2000));p.apply_log_state(&sync(0xbb,2,2000));
        let mut hot=p.apply_verified_batch_state_only(batch(vec![])).unwrap();
        let before=(p.background_cursor,p.audit_bucket_sec,p.audit_bucket_count,p.local2_last_quoted.clone());
        let obs=p.background_group_observation(&hot);
        assert_eq!(obs["coverage_ready_group_count"],1);assert_eq!(obs["cold_eligible_group_count"],1);
        let a=PoolId::Address([0xaa;20]);let b=PoolId::Address([0xbb;20]);
        hot.evaluated_pairs=vec![(a,b)];
        let touched=p.background_group_observation(&hot);
        assert_eq!(touched["coverage_ready_group_count"],1);assert_eq!(touched["cold_eligible_group_count"],0);
        assert_eq!(before,(p.background_cursor,p.audit_bucket_sec,p.audit_bucket_count,p.local2_last_quoted.clone()));
        assert_eq!(p.background_group_universe()["groups"][0]["group_id"],0);
        p.store.states.get_mut(&b).unwrap().block_number=101;
        assert_eq!(p.background_group_observation(&hot)["coverage_ready_group_count"],0);
        let mut window=LocalTickWindow::default();window.ticks.insert(60,1);window.ticks.insert(-60,-1);
        p.lss.windows.insert(pid_key(&a),LocalWindow::new(window));
        let shape=p.canonical_touched_observation(&[a,b]);
        assert_eq!(shape["touched_pool_count"],2);assert_eq!(shape["touched_window_count"],1);
        assert_eq!(shape["touched_windows"][0]["tick_len"],2);
    }

    #[test]
    fn background_cow_liquidity_preserves_snapshot_and_old_serialization() {
        let cfg=Config::default();let wl=watchlist();
        let mut p=Pipeline::new(&cfg,&wl,None,TaxCache::default(),PairPersistenceTable::default(),None);
        p.apply_log_state(&sync(0xbb,2,2000));let pool=PoolId::Address([0xbb;20]);let key=pid_key(&pool);
        let mut window=LocalTickWindow{initialized:true,pinned_block:Some(99),..Default::default()};
        window.ticks.insert(-60,10);window.ticks.insert(60,-10);
        let mut local=LocalWindow::new(window);local.applied_event_ids.insert((99,9));
        let frozen=local.clone();let bytes=serde_json::to_vec(&frozen.window).unwrap();
        assert_eq!(serde_json::to_vec(&frozen.window.ticks).unwrap(),serde_json::to_vec(&std::collections::BTreeMap::from([(-60,10i128),(60,-10)])).unwrap());
        p.lss.windows.insert(key.clone(),local);
        let mut state=p.store.states.get(&pool).cloned();
        assert!(p.lss.apply_liquidity_delta(&key,-60,60,7,Some(100),Some(0),state.as_mut(),Some(3)));
        let first=&p.lss.windows[&key];let pointer=first.window.ticks.as_ptr_identity();
        assert_eq!(first.window.ticks[&-60],17);assert!(first.applied_event_ids.contains(&(100,3)));
        assert!(p.lss.apply_liquidity_delta(&key,-60,60,2,Some(100),Some(0),state.as_mut(),Some(4)));
        assert_eq!(pointer,p.lss.windows[&key].window.ticks.as_ptr_identity(),"same owner's second write must not detach again");
        assert_eq!(bytes,serde_json::to_vec(&frozen.window).unwrap());
        assert_eq!(frozen.applied_event_ids.len(),1);assert!(!frozen.applied_event_ids.contains(&(100,3)));
        assert_ne!(frozen,p.lss.windows[&key]);
    }

    #[test]
    #[ignore = "explicit independent real-watchlist/synthetic-window load benchmark"]
    fn review_real_max_group_capture_admit_drop_load() {
        let root=std::path::PathBuf::from(std::env::var("T023C_REVIEW_INPUTS").expect("external input root"));
        let wl=crate::loader::load_watchlist(&root.join("live_watchlist.json")).unwrap();
        let group=wl.pair_to_pools.values().max_by_key(|pools|pools.len()).unwrap().clone();
        assert_eq!(group.len(),65,"real run5 largest exported group");
        let cfg=Config::default();
        let tax=TaxCache::load_from_file(root.join("rh_tax_probe_cache.engine.20261006a.json")).unwrap();
        let persistence=PairPersistenceTable::load_from_file(root.join("pair_persistence_all3_f7976d5.json")).unwrap();
        // Seed a complete state shape from a real production state updater, then mark
        // every group identity synthetic. No historical quote or fill claim is made.
        let fixture_wl=watchlist();
        let mut seed=Pipeline::new(&cfg,&fixture_wl,None,TaxCache::default(),PairPersistenceTable::default(),None);
        seed.apply_log_state(&sync_wide(0xaa,1,10_000_000_000_000_000_000,30_000_000_000));
        let state=seed.store.states.values().next().unwrap().clone();
        let mut p=Pipeline::new(&cfg,&wl,None,tax,persistence,Some(3000.0));
        p.enable_block_final_runtime(99);p.set_split_scan_enabled(true);
        p.background_groups=vec![{let mut g=group.clone();g.sort();g.dedup();g}];
        p.last_verified_batch=Some((1,100,[9;32],2000,102.0));p.background_revoked=false;
        p.now_ns=2000;p.now_wall=102.0;p.clock.now_ns=2000;p.clock.now_wall=102.0;p.feed_head=Some(100);
        let mut rich_pools=0;
        let tick_count:usize=std::env::var("T023C_REVIEW_TICKS").unwrap_or_else(|_|"0".into()).parse().unwrap();
        for pid in &group {
            let mut st=state.clone();st.pool= *pid;st.block_number=99;
            let meta=&wl.pool_meta[pid];st.pair=(rh_core::normalize_token_addr(meta.token0),rh_core::normalize_token_addr(meta.token1));
            p.store.states.insert(*pid,st);
            if meta.is_v3 || meta.is_v4 {
                rich_pools+=1;
                let mut window=LocalTickWindow{initialized:true,pinned_block:Some(99),onchain_fee_pips:Some(3000),fee_last_confirmed_monotonic_ns:Some(2000),..Default::default()};
                for i in 0..tick_count {window.ticks.insert(i as i32-((tick_count/2)as i32),i as i128+1);}
                let mut local=LocalWindow::new(window);local.coverage_valid=true;local.covered_through_block=Some(100);
                p.lss.windows.insert(pid_key(pid),local);
            }
        }
        let anchor=sync(0xaa,1,2000);
        let hot=BlockEvaluation{block:100,block_hash:[9;32],scope:crate::block_batch::CompletionScope::OfflineCorpusSubset{input_fingerprint:"load-benchmark".into()},completed_ns:2000,applied_logs:0,touched_pools:vec![],evaluated_pairs:vec![],signals:vec![],candidate_count:0,suppressed_best1:0,pair_traces:vec![],three_leg_eval:None};
        let mut rows=Vec::new();
        for trial in 0..8 {
            let whole_started=std::time::Instant::now();let started=std::time::Instant::now();let snapshot=p.prepare_background_pair(&anchor,&hot).unwrap();let capture_us=started.elapsed().as_micros();
            assert_eq!(snapshot.pairs.len(),2080);
            let dependency_bytes=0; // Typed frame; no owner serialization.
            // Empty result isolates owner fence cost from the arbitrage solver. It is not
            // an execution/coverage test and never becomes an order.
            let result=BackgroundPairResult{group_id:snapshot.group_id,job_id:snapshot.job_id,fence:snapshot.fence,pairs:snapshot.pairs.clone(),source_ready_ns:2000,dependencies:Arc::clone(&snapshot.dependencies),signals:vec![],suppressed:vec![],captured_real_ns:rh_hotpath::clock::mono_ns(),audit_charge:0};
            let drop_start=std::time::Instant::now();drop(snapshot);let drop_us=drop_start.elapsed().as_micros();
            let admit_start=std::time::Instant::now();let status=p.admit_background_pair(result);let admit_us=admit_start.elapsed().as_micros();
            rows.push(serde_json::json!({"trial":trial,"capture_us":capture_us,"drop_us":drop_us,"admit_us":admit_us,"whole_capture_admit_drop_us":whole_started.elapsed().as_micros(),"status":format!("{:?}",status.as_ref().map(|v|v.len())),"dependency_bytes":dependency_bytes}));
        }
        let mut mutation_rows=Vec::new();
        let pool=*group.iter().find(|pid|wl.pool_meta[pid].is_v3||wl.pool_meta[pid].is_v4).unwrap();
        let key=pid_key(&pool);
        // Hold an actual shared quote snapshot through real pinned ledger mutation.
        // This measures where first-write COW copying moves, including final old-map release;
        // it is a load-shape benchmark, not a historical candidate/whole live-frame claim.
        for trial in 0..8 {
            let whole=std::time::Instant::now();let snapshot=p.prepare_background_pair(&anchor,&hot).unwrap();
            let old=snapshot.dependencies.windows.iter().find(|(k,_)|k==&key).unwrap().1.window.ticks.clone();
            let old_value=old.get(&-60).copied();
            let mut state=p.store.states.get(&pool).cloned();
            let started=std::time::Instant::now();
            assert!(p.lss.apply_liquidity_delta(&key,-60,60,1,Some(100),Some(0),state.as_mut(),Some(100+trial*2)));
            let first_write_us=started.elapsed().as_micros();
            let pointer=p.lss.windows[&key].window.ticks.as_ptr_identity();let started=std::time::Instant::now();
            assert!(p.lss.apply_liquidity_delta(&key,-60,60,1,Some(100),Some(0),state.as_mut(),Some(101+trial*2)));
            let second_write_us=started.elapsed().as_micros();
            assert_eq!(pointer,p.lss.windows[&key].window.ticks.as_ptr_identity());
            assert_eq!(old_value,old.get(&-60).copied());
            drop(old);let started=std::time::Instant::now();drop(snapshot);let final_snapshot_drop_us=started.elapsed().as_micros();
            mutation_rows.push(serde_json::json!({"trial":trial,"first_liquidity_write_us":first_write_us,"second_liquidity_write_us":second_write_us,
                "final_snapshot_drop_us":final_snapshot_drop_us,"whole_capture_mutate_drop_us":whole.elapsed().as_micros()}));
        }
        let mut burst_rows=Vec::new();
        for trial in 0..8 {
            let whole=std::time::Instant::now();let snapshot=p.prepare_background_pair(&anchor,&hot).unwrap();
            let mut touched=0;let started=std::time::Instant::now();
            for pid in &group {
                if !(wl.pool_meta[pid].is_v3||wl.pool_meta[pid].is_v4){continue;}
                let key=pid_key(pid);let mut state=p.store.states.get(pid).cloned();
                assert!(p.lss.apply_liquidity_delta(&key,-60,60,1,Some(100),Some(0),state.as_mut(),Some(200+trial)));
                touched+=1;
            }
            let all_liquidity_writes_us=started.elapsed().as_micros();
            let started=std::time::Instant::now();drop(snapshot);let final_snapshot_drop_us=started.elapsed().as_micros();
            burst_rows.push(serde_json::json!({"trial":trial,"touched_rich_pools":touched,"all_liquidity_writes_us":all_liquidity_writes_us,
                "final_snapshot_drop_us":final_snapshot_drop_us,"whole_capture_mutate_drop_us":whole.elapsed().as_micros()}));
        }
        // Expired worker frames can still hold shared maps until their detached task returns.
        // Record active mutation cost separately from the deliberate hold, never count sleep as hot work.
        let snapshot=p.prepare_background_pair(&anchor,&hot).unwrap();
        std::thread::sleep(std::time::Duration::from_millis(55));let started=std::time::Instant::now();
        let mut state=p.store.states.get(&pool).cloned();
        assert!(p.lss.apply_liquidity_delta(&key,-60,60,1,Some(100),Some(0),state.as_mut(),Some(900)));
        drop(snapshot);let expired_snapshot_mutate_drop_us=started.elapsed().as_micros();
        p.set_gate_in_flight_reader(Arc::new(||true));
        let started=std::time::Instant::now();let under_gate=p.prepare_background_pair(&anchor,&hot);let in_flight_capture_us=started.elapsed().as_micros();
        assert!(under_gate.is_none(),"inflight capture must skip before copying group");
        p.set_gate_in_flight_reader(Arc::new(||false));
        assert!(p.prepare_background_pair(&anchor,&hot).is_some(),"false->true eligibility must not poison future snapshot");
        eprintln!("REAL_GROUP_SYNTHETIC_LOAD {}",serde_json::json!({"pool_count":group.len(),"pairs":2080,"rich_pools":rich_pools,"ticks_per_rich_pool":tick_count,"rows":rows,"mutation_rows":mutation_rows,"all_rich_pool_burst_rows":burst_rows,"expired_snapshot_hold_ms":55,"expired_snapshot_mutate_drop_us":expired_snapshot_mutate_drop_us,"hot_inflight_capture_some":under_gate.is_some(),"hot_inflight_capture_us":in_flight_capture_us,"scope":"real run5 group metadata/tax/persistence; synthetic state/window load; no historical opportunity inference"}));
    }

    #[test]
    fn split_scan_hot_uses_canonical_liquidity_identity_not_worker_dirty() {
        let cfg=Config::default(); let wl=watchlist();
        let mut p=Pipeline::new(&cfg,&wl,None,TaxCache::default(),PairPersistenceTable::default(),None);
        p.enable_block_final_runtime(99); p.set_split_scan_enabled(true);
        p.apply_log_state(&sync(0xaa,1,2000)); p.apply_log_state(&sync(0xbb,2,2100));
        p.worker_dirty_pools.insert(PoolId::Address([0xaa;20])); p.worker_market_dirty=true;
        let out=p.evaluate_verified_batch(canonical_with_logs(vec![liquidity_event(0xbb,100,3,true,1)],100,2000)).unwrap();
        assert_eq!(out.applied_logs,0,"liquidity branch is not an Applied outcome");
        assert_eq!(out.touched_pools,vec![PoolId::Address([0xbb;20])]);
        assert_eq!(out.evaluated_pairs.len(),1,"liquidity still triggers its real pair closure");
        let empty=p.evaluate_verified_batch(canonical_with_logs(vec![],101,3000)).unwrap();
        assert!(empty.signals.is_empty()); assert!(empty.evaluated_pairs.is_empty());
    }

    #[test]
    fn block_final_runtime_v2_positive_fixture_reaches_existing_candidate_path() {
        let cfg=Config::default();
        let mut raw: serde_json::Value=serde_json::from_str(include_str!("../tests/fixtures/test_watchlist.json")).unwrap();
        let weth="0x0bd7d308f8e1639fab988df18a8011f41eacad73";
        let usdg="0x5fc5360d0400a0fd4f2af552add042d716f1d168";
        let factory="0x8bceaa40b9acdfaedf85adf4ff01f5ad6517937f";
        for address in ["0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"] {
            raw["pools"][address]["token0"]=weth.into();
            raw["pools"][address]["token1"]=usdg.into();
            raw["pools"][address]["factory"]=factory.into();
            raw["pools"][address]["usd_volume"]=500000.0.into();
            raw["pools"][address]["fee_bps"]=30.0.into();
            raw["pools"][address]["fee_ok"]=true.into();
        }
        raw["pools"]["0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"]["is_v3"]=false.into();
        raw["pools"]["0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"]["venue"]="uniswap_v2".into();
        raw["pools"]["0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"]["venue"]="uniswap_v2".into();
        raw["pair_index"][0]["pair"]=serde_json::json!([weth,usdg]);
        let wl=RuntimeWatchlist::from_exported(serde_json::from_value(raw).unwrap()).unwrap();
        let mut tax=TaxCache::default();
        for pool in ["0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"] {
            tax.tax_results.insert(format!("{weth}|V2_PAIR|{pool}"),serde_json::json!({"rule_version":1,"deficit_bps":0.0}));
        }
        let mut p=Pipeline::new(&cfg,&wl,None,tax.clone(),PairPersistenceTable::default(),Some(3000.0));
        p.enable_block_final_runtime(99);
        // Multiple actual log touches for the same pair in one sealed batch must still produce
        // one All-mode evaluation/order opportunity for that unique pair.
        let logs=vec![
            sync_wide(0xaa,1,10_000_000_000_000_000_000,30_000_000_000),
            sync_wide(0xbb,2,10_000_000_000_000_000_000,30_450_000_000),
            sync_wide(0xaa,3,10_000_000_000_000_000_000,30_000_000_000),
            sync_wide(0xbb,4,10_000_000_000_000_000_000,30_450_000_000),
        ];
        let mut hot=Pipeline::new(&cfg,&wl,None,tax,PairPersistenceTable::default(),Some(3000.0));
        hot.enable_block_final_runtime(99);
        hot.set_split_scan_enabled(true);
        hot.worker_market_dirty=true;
        let hot_result=hot.evaluate_verified_batch(canonical_with_logs(logs.clone(),100,2000)).unwrap();
        let result=p.evaluate_verified_batch(canonical_with_logs(logs,100,2000)).unwrap();
        let plan_bytes=|r:&BlockEvaluation| r.signals.iter().filter_map(|s|s.order.as_ref()).map(|o|serde_json::to_vec(o).unwrap()).collect::<Vec<_>>();
        assert_eq!(plan_bytes(&result),plan_bytes(&hot_result));
        assert!(!plan_bytes(&hot_result).is_empty(),"non-degenerate hot canonical plan proof");
        assert_eq!(result.evaluated_pairs,hot_result.evaluated_pairs);
        let gas_cost=(MEDIAN_GAS_USED as f64*p.market.base_fee_wei.unwrap_or_default() as f64/1e18)*p.market.eth_price_usd.unwrap_or_default();
        eprintln!("block-final positive fixture: min_profit_usd={} median_gas={} base_fee_wei={:?} eth_usd={:?} derived_gas_cost_usd={} estimate={:?}",
            cfg.min_net_profit_usd,MEDIAN_GAS_USED,p.market.base_fee_wei,p.market.eth_price_usd,gas_cost,result.signals.first().and_then(|s|s.estimate.as_ref()));
        assert_eq!(result.evaluated_pairs.len(),1);
        assert!(result.candidate_count>0,"fixture must reach existing candidate path; min_profit={} eth_usd={:?}, traces={:?}, signals={:?}",cfg.min_net_profit_usd,p.market.eth_price_usd,result.pair_traces,result.signals);
        assert!(result.pair_traces.iter().any(|t| t.outcome==PairEvaluationOutcome::Candidate));
        assert!(!result.pair_traces[0].final_state_fingerprint.is_empty());
        assert_eq!(result.applied_logs,4);
        assert_eq!(result.signals.iter().filter(|s|s.order.is_some()).count(),1,"All evaluates the unique pair once despite repeated log touches");
    }

    #[test]
    fn block_final_best1_batch_has_one_real_winner_and_suppresses_other_candidates() {
        let mut raw: serde_json::Value=serde_json::from_str(include_str!("../tests/fixtures/test_watchlist.json")).unwrap();
        let weth="0x0bd7d308f8e1639fab988df18a8011f41eacad73";
        let usdg="0x5fc5360d0400a0fd4f2af552add042d716f1d168";
        let factory="0x8bceaa40b9acdfaedf85adf4ff01f5ad6517937f";
        let a="0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
        let b="0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb";
        let c="0xcccccccccccccccccccccccccccccccccccccccc";
        for address in [a,b,c] {
            raw["pools"][address]["token0"]=weth.into(); raw["pools"][address]["token1"]=usdg.into();
            raw["pools"][address]["factory"]=factory.into(); raw["pools"][address]["usd_volume"]=500000.0.into();
            raw["pools"][address]["fee_bps"]=30.0.into(); raw["pools"][address]["fee_ok"]=true.into();
            raw["pools"][address]["is_v3"]=false.into(); raw["pools"][address]["venue"]="uniswap_v2".into();
        }
        raw["pools"][c]=raw["pools"][a].clone();
        raw["pools"][c]["pool"]=c.into();
        raw["pair_index"][0]["pair"]=serde_json::json!([weth,usdg]);
        raw["pair_index"][0]["pools"].as_array_mut().unwrap().push(serde_json::json!(c));
        let wl=RuntimeWatchlist::from_exported(serde_json::from_value(raw).unwrap()).unwrap();
        let mut tax=TaxCache::default();
        for pool in [a,b,c] { tax.tax_results.insert(format!("{weth}|V2_PAIR|{pool}"),serde_json::json!({"rule_version":1,"deficit_bps":0.0})); }
        for mode in [OrdersPerLog::All, OrdersPerLog::Best1] {
        let cfg=Config{orders_per_log:mode,..Config::default()};
        let mut old=Pipeline::new(&cfg,&wl,None,tax.clone(),PairPersistenceTable::default(),Some(3000.0));
        old.reference_membership_scan=true;old.set_split_scan_enabled(true);
        old.enable_block_final_runtime(99); old.set_winner_dedup_on_sent(true);
        old.set_gate_in_flight_reader(Arc::new(|| false));
        let mut p=Pipeline::new(&cfg,&wl,None,tax.clone(),PairPersistenceTable::default(),Some(3000.0));
        p.set_split_scan_enabled(true);p.enable_block_final_runtime(99); p.set_winner_dedup_on_sent(true);
        p.set_gate_in_flight_reader(Arc::new(|| false));
        let result=p.evaluate_verified_batch(batch(vec![
            sync_wide(0xaa,1,10_000_000_000_000_000_000,30_000_000_000),
            sync_wide(0xbb,2,10_000_000_000_000_000_000,30_500_000_000),
            sync_wide(0xcc,3,10_000_000_000_000_000_000,30_000_000_000),
        ])).unwrap();
        let old_result=old.evaluate_verified_batch(batch(vec![
            sync_wide(0xaa,1,10_000_000_000_000_000_000,30_000_000_000),
            sync_wide(0xbb,2,10_000_000_000_000_000_000,30_500_000_000),
            sync_wide(0xcc,3,10_000_000_000_000_000_000,30_000_000_000),
        ])).unwrap();
        let current_bytes=serde_json::to_vec(&serde_json::json!({"candidates":p.candidate_probe,
            "pairs":result.evaluated_pairs,"traces":result.pair_traces,"signals":result.signals})).unwrap();
        let reference_bytes=serde_json::to_vec(&serde_json::json!({"candidates":old.candidate_probe,
            "pairs":old_result.evaluated_pairs,"traces":old_result.pair_traces,"signals":old_result.signals})).unwrap();
        assert!(p.candidate_probe.len()>=2,"non-degenerate pre-Best1 complete candidate vector");
        assert_eq!(current_bytes,reference_bytes,"complete ordered semantic candidates, all traces and signals");
        if let Ok(dir)=std::env::var("T023_CANDIDATE_PROOF_DIR") {
            let dir=std::path::Path::new(&dir);
            std::fs::write(dir.join(format!("positive-candidate-{mode:?}-current.json")),&current_bytes).unwrap();
            std::fs::write(dir.join(format!("positive-candidate-{mode:?}-reference.json")),&reference_bytes).unwrap();
        }
        assert_eq!(result.evaluated_pairs.len(),3,"all unique pairs in the shared token bucket are evaluated");
        assert!(result.candidate_count>=2,"fixture must create competing real candidates: {:#?}",result.pair_traces);
        assert_eq!(result.suppressed_best1,if mode==OrdersPerLog::Best1 {result.candidate_count-1} else {0});
        assert_eq!(result.signals.iter().filter(|s|s.order.is_some()).count(),if mode==OrdersPerLog::Best1 {1} else {result.candidate_count});
        assert_eq!(result.signals.iter().filter(|s|s.gate_outcome=="order_suppressed_best1").count(),result.suppressed_best1);
        assert_eq!(result.signals.iter().filter(|s|s.local2_dedup_ticket.is_some()).count(),if mode==OrdersPerLog::Best1 {1} else {result.candidate_count},"only built orders carry deferred exact tickets");
        assert!(result.signals.iter().filter(|s|s.gate_outcome=="order_suppressed_best1").all(|s|s.local2_dedup_ticket.is_none()));
        }
    }
    #[test]
    fn review_split_hot_best1_same_plan_and_indirect_pair_closure() {
        let mut raw: serde_json::Value=serde_json::from_str(include_str!("../tests/fixtures/test_watchlist.json")).unwrap();
        let weth="0x0bd7d308f8e1639fab988df18a8011f41eacad73";
        let usdg="0x5fc5360d0400a0fd4f2af552add042d716f1d168";
        let factory="0x8bceaa40b9acdfaedf85adf4ff01f5ad6517937f";
        let a="0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
        let b="0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb";
        let c="0xcccccccccccccccccccccccccccccccccccccccc";
        for address in [a,b,c] {
            raw["pools"][address]["token0"]=weth.into(); raw["pools"][address]["token1"]=usdg.into();
            raw["pools"][address]["factory"]=factory.into(); raw["pools"][address]["usd_volume"]=500000.0.into();
            raw["pools"][address]["fee_bps"]=30.0.into(); raw["pools"][address]["fee_ok"]=true.into();
            raw["pools"][address]["is_v3"]=false.into(); raw["pools"][address]["venue"]="uniswap_v2".into();
        }
        raw["pools"][c]=raw["pools"][a].clone();
        raw["pools"][c]["pool"]=c.into();
        raw["pair_index"][0]["pair"]=serde_json::json!([weth,usdg]);
        raw["pair_index"][0]["pools"].as_array_mut().unwrap().push(serde_json::json!(c));
        let wl=RuntimeWatchlist::from_exported(serde_json::from_value(raw).unwrap()).unwrap();
        let mut tax=TaxCache::default();
        for pool in [a,b,c] { tax.tax_results.insert(format!("{weth}|V2_PAIR|{pool}"),serde_json::json!({"rule_version":1,"deficit_bps":0.0})); }
        let cfg=Config{orders_per_log:crate::config::OrdersPerLog::Best1,..Config::default()};
        let mut p=Pipeline::new(&cfg,&wl,None,tax.clone(),PairPersistenceTable::default(),Some(3000.0));
        p.enable_block_final_runtime(99); p.set_winner_dedup_on_sent(true);
        p.set_gate_in_flight_reader(Arc::new(|| false));
        let mut hot=Pipeline::new(&cfg,&wl,None,tax,PairPersistenceTable::default(),Some(3000.0));
        hot.enable_block_final_runtime(99); hot.set_winner_dedup_on_sent(true);
        hot.set_gate_in_flight_reader(Arc::new(|| false)); hot.set_split_scan_enabled(true);
        for mut prior in [sync_wide(0xbb,2,10_000_000_000_000_000_000,30_500_000_000),
                          sync_wide(0xcc,3,10_000_000_000_000_000_000,30_000_000_000)] {
            prior.block=99; p.apply_log_state(&prior); hot.apply_log_state(&prior);
        }
        p.worker_market_dirty=true; hot.worker_market_dirty=true;
        let logs=vec![sync_wide(0xaa,1,10_000_000_000_000_000_000,30_000_000_000)];
        let result=p.evaluate_verified_batch(canonical_with_logs(logs.clone(),100,2000)).unwrap();
        let hot_result=hot.evaluate_verified_batch(canonical_with_logs(logs,100,2000)).unwrap();
        assert_eq!(hot_result.touched_pools,vec![PoolId::Address([0xaa;20])]);
        assert!(hot_result.evaluated_pairs.contains(&(PoolId::Address([0xbb;20]),PoolId::Address([0xcc;20]))),"indirect B/C pair belongs to touched A exporter group");
        let bytes=|r:&BlockEvaluation|r.signals.iter().filter_map(|s|s.order.as_ref()).map(|o|serde_json::to_vec(o).unwrap()).collect::<Vec<_>>();
        assert_eq!(bytes(&result),bytes(&hot_result)); assert!(!bytes(&hot_result).is_empty());
        let catchup=hot.apply_verified_batch_state_only(canonical_with_logs(vec![],101,3000)).unwrap();
        assert!(catchup.signals.is_empty()); assert!(catchup.evaluated_pairs.is_empty());
        assert_eq!(result.evaluated_pairs.len(),3,"all unique pairs in the shared token bucket are evaluated");
        assert!(result.candidate_count>=2,"fixture must create competing real candidates: {:#?}",result.pair_traces);
        assert_eq!(result.suppressed_best1,result.candidate_count-1);
        assert_eq!(result.signals.iter().filter(|s|s.order.is_some()).count(),1);
        assert_eq!(result.signals.iter().filter(|s|s.gate_outcome=="order_suppressed_best1").count(),result.suppressed_best1);
        assert_eq!(result.signals.iter().filter(|s|s.local2_dedup_ticket.is_some()).count(),1,"only the real winner carries a deferred exact ticket");
        assert!(result.signals.iter().filter(|s|s.gate_outcome=="order_suppressed_best1").all(|s|s.local2_dedup_ticket.is_none()));
    }
}
#[cfg(test)]
mod bprime_dedup_tests {
    use super::{compare_dedup_schedule, mark_local2_dedup, DedupAbEvent, DedupRule, LogOutcome, Pipeline};
    use crate::clock::ClockMode;
    use crate::config::Config;
    use crate::loader::{load_watchlist, open_reader, parse_rfc3339_utc_epoch, peek_corpus_first_recv, read_corpus_meta, CorpusReader};
    use crate::rpc::{RpcClient, TapeRpc};
    use crate::types::{PairPersistenceTable, TaxCache};
    use std::collections::{HashMap, HashSet};
    use std::path::Path;
    use std::sync::atomic::{AtomicBool, Ordering};
    use std::sync::Arc;
    use std::io::BufRead;
    use rh_core::detect::MispriceSignal;
    use rh_core::types::PoolId;
    use rh_quote::types::{LocalPrescreenResult, QuoteResult};
    use super::OrderCandidateInputs;

    type Key = (String, String, u64);

    #[test]
    fn gate_in_flight_suppresses_winner_and_nonwinner_dedup_writes() {
        let mut entries: HashMap<Key, String> = HashMap::new();
        let winner = ("pool-a".to_string(), "pool-b".to_string(), 100);
        let nonwinner = ("pool-c".to_string(), "pool-d".to_string(), 100);
        mark_local2_dedup(&mut entries, &winner, "fp-w", 100, true, DedupRule::BPrime);
        mark_local2_dedup(&mut entries, &nonwinner, "fp-n", 100, true, DedupRule::BPrime);
        assert!(entries.is_empty());
        assert!(!entries.contains_key(&winner));
        mark_local2_dedup(&mut entries, &winner, "fp-w", 100, false, DedupRule::BPrime);
        assert_eq!(entries.get(&winner).map(String::as_str), Some("fp-w"));
        assert_eq!(entries.get(&nonwinner), None);

        let order_key = ("pool-e".to_string(), "pool-f".to_string(), 101);
        mark_local2_dedup(&mut entries, &order_key, "fp-order", 101, false, DedupRule::BPrime);
        mark_local2_dedup(&mut entries, &order_key, "fp-order", 101, true, DedupRule::BPrime);
        assert_eq!(entries.get(&order_key).map(String::as_str), Some("fp-order"));
        let shadow_key = ("pool-g".to_string(), "pool-h".to_string(), 102);
        mark_local2_dedup(&mut entries, &shadow_key, "fp-shadow", 102, false, DedupRule::BPrime);
        assert_eq!(entries.get(&shadow_key).map(String::as_str), Some("fp-shadow"));
    }

    #[test]
    fn deterministic_ab_lists_same_block_recoveries() {
        let event = |block, log_index, a: &str, b: &str, gate_in_flight| DedupAbEvent {
            block, log_index, pair: (a.into(), b.into()), fingerprint: "same-state".into(), gate_in_flight,
        };
        let events = vec![
            event(500, 1, "a", "b", false), event(500, 2, "a", "b", true),
            event(500, 3, "c", "d", true), event(500, 4, "e", "f", true),
            event(500, 5, "c", "d", false), event(500, 6, "e", "f", false),
        ];
        assert_eq!(compare_dedup_schedule(&events), vec![
            super::DedupAbDifference { block: 500, log_index: 5, pair: ("c".into(), "d".into()) },
            super::DedupAbDifference { block: 500, log_index: 6, pair: ("e".into(), "f".into()) },
        ]);
        let differences = compare_dedup_schedule(&events);
        println!("SYNTHETIC_AB_DEDUP_DIFFERENCES={}", differences.len());
        for diff in differences {
            println!("SYNTHETIC_OLD_BLOCKED_BPRIME_ALLOWS\t{}\t{}\t{}:{}", diff.block, diff.log_index, diff.pair.0, diff.pair.1);
        }
    }

    fn mock_state(pool: PoolId) -> rh_core::amm_state::PoolState {
        rh_core::amm_state::PoolState {
            pool, venue: rh_core::types::Venue::V2, pair: ([0; 20], [1; 20]), price: 1.0,
            block_number: 500, tx_hash: None, log_index: None, updated_local_monotonic_ns: 0,
            updated_wall_utc: 0.0, reserve0: None, reserve1: None, sqrt_price_x96: None,
            liquidity: None, tick: None, logs_in_block: 0, block_to_local_latency_ms: None,
            update_count: 0, tx_index: None, v4_swap_fee_zfo: None, v4_swap_fee_ofz: None,
            reserve_source_tx: None, reserve_source_log_index: None, reserve_source_block: None,
        }
    }

    fn mock_candidate(in_flight: bool) -> OrderCandidateInputs {
        let cheap: PoolId = "0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa".parse().unwrap();
        let expensive: PoolId = "0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb".parse().unwrap();
        OrderCandidateInputs {
            sig: MispriceSignal { pool_cheap: cheap, pool_expensive: expensive, pair: ([0; 20], [1; 20]),
                price_cheap: 1.0, price_expensive: 1.1, gap_bps: 1000.0, hurdle_bps: 100.0,
                excess_bps: 900.0, fee_cheap_bps: 30.0, fee_expensive_bps: 30.0,
                usd_volume_cheap: 100_000.0, usd_volume_expensive: 100_000.0, block_number: 500,
                detected_local_monotonic_ns: 1000, warmup: false },
            res: LocalPrescreenResult { ok: true, reason: String::new(), latency_ms: 0.0,
                dir1_ok: false, dir1_size: None, dir1_size_usd: None, dir1_amount_out: None,
                dir1_gross: None, dir1_gross_usd: None, dir1_net_usd: None, dir2_ok: false,
                dir2_size: None, dir2_size_usd: None, dir2_amount_out: None, dir2_gross: None,
                dir2_gross_usd: None, dir2_net_usd: None, best_dir: Some(1), best_size: None,
                best_size_usd: None, best_gross: None, best_gross_usd: None, best_net_usd: Some(10.0),
                grid_evals: Default::default(), grid_net_usd: Default::default(), tax_status: String::new(),
                tax_cost_usd: 0.0, block_cheap: None, block_expensive: None, window_last_refresh_block_cheap: None,
                window_last_refresh_block_expensive: None, window_age_s_cheap: None, window_age_s_expensive: None,
                window_pinned_cheap: None, window_pinned_expensive: None, grid_leg_info: Default::default(),
                window_n_ticks_cheap: None, window_n_ticks_expensive: None, partial_grid_reason: None, best_quote: None },
            quote: QuoteResult::default(), cached_tax: rh_quote::types::CachedTaxStatus::unknown(),
            eff_hurdle: 100.0, eff_excess: 900.0, snap_c: mock_state(cheap), snap_e: mock_state(expensive),
            st_c_block: 500, st_e_block: 500, fee_bps_cheap_int: 30, fee_bps_expensive_int: 30,
            warmup: false, dk: (cheap.to_hex(), expensive.to_hex(), 500), fp: "stable-fp".into(),
            t_after_judge_gates: 1, t_after_window_lookup: 2, t_after_prescreen: 3,
            t_after_post_gates: 4, gate_in_flight_at_estimate: in_flight,
        }
    }

    #[test]
    fn candidate_order_and_best1_suppressed_builders_apply_bprime() {
        let watchlist_path = Path::new(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures/test_watchlist.json");
        let watchlist = load_watchlist(&watchlist_path).unwrap();
        let config = Config::default();
        let mut bprime = Pipeline::new(&config, &watchlist, None, TaxCache::default(), PairPersistenceTable::default(), None);
        let in_flight = mock_candidate(true);
        let key = in_flight.dk.clone();
        let fingerprint = in_flight.fp.clone();
        let emitted = bprime.build_candidate_order(in_flight, 500, 1);
        assert_eq!(emitted.gate_outcome, "order");
        assert!(emitted.order.is_some());
        assert!(!bprime.local2_dedup_blocks(&key, &fingerprint));
        let suppressed = bprime.build_suppressed_candidate_signal(mock_candidate(true));
        assert_eq!(suppressed.gate_outcome, "order_suppressed_best1");
        assert!(!bprime.local2_dedup_blocks(&key, &fingerprint));

        // Once flight ends, the same actual order builder emits and records the opportunity.
        let emitted_after_flight = bprime.build_candidate_order(mock_candidate(false), 500, 2);
        assert_eq!(emitted_after_flight.gate_outcome, "order");
        assert!(emitted_after_flight.order.is_some());
        assert!(bprime.local2_dedup_blocks(&key, &fingerprint));

        // The OLD rule wrote the first in-flight candidate, so the pipeline's real dedup
        // predicate would block the same opportunity at the next estimate entry.
        let mut old = Pipeline::new(&config, &watchlist, None, TaxCache::default(), PairPersistenceTable::default(), None);
        old.set_dedup_rule(DedupRule::Old);
        old.build_candidate_order(mock_candidate(true), 500, 1);
        assert!(old.local2_dedup_blocks(&key, &fingerprint));
    }

    #[test]
    fn live_winner_dedup_is_committed_only_after_sent_ticket() {
        let watchlist_path = Path::new(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures/test_watchlist.json");
        let watchlist = load_watchlist(&watchlist_path).unwrap();
        let config = Config::default();
        let mut pipeline = Pipeline::new(&config, &watchlist, None, TaxCache::default(), PairPersistenceTable::default(), None);
        pipeline.set_winner_dedup_on_sent(true);

        // true→false + Sent: the estimate-entry snapshot is preserved in the ticket, then
        // the successful submit commits exactly its original key/fingerprint.
        let old_flight = Arc::new(AtomicBool::new(true));
        let read_flight = old_flight.clone();
        pipeline.set_gate_in_flight_reader(Arc::new(move || read_flight.load(Ordering::Acquire)));
        let first = mock_candidate(true);
        let key = first.dk.clone();
        let fp = first.fp.clone();
        let signal = pipeline.build_candidate_order(first, 500, 1);
        assert_eq!(signal.local2_dedup_ticket.as_ref().map(|t| t.dk.clone()), Some(key.clone()));
        assert!(!pipeline.local2_dedup_blocks(&key, &fp));
        old_flight.store(false, Ordering::Release);
        pipeline.record_local2_order_sent(signal.local2_dedup_ticket.unwrap());
        assert!(pipeline.local2_dedup_blocks(&key, &fp));
        println!("TICKET_CASE true_to_false result=Sent committed=true duplicate_blocked=true");

        // false→true + Gate refusal (or any other non-Sent result): no early write exists
        // to roll back, so once the external flight clears the opportunity remains eligible.
        let mut rejected = Pipeline::new(&config, &watchlist, None, TaxCache::default(), PairPersistenceTable::default(), None);
        rejected.set_winner_dedup_on_sent(true);
        let reject_key = mock_candidate(false).dk.clone();
        let reject_fp = mock_candidate(false).fp.clone();
        let rejected_signal = rejected.build_candidate_order(mock_candidate(false), 500, 2);
        assert!(rejected_signal.local2_dedup_ticket.is_some());
        assert!(!rejected.local2_dedup_blocks(&reject_key, &reject_fp));
        let later_retry = rejected.build_candidate_order(mock_candidate(false), 500, 3);
        assert!(later_retry.order.is_some(), "Gate rejection leaves same opportunity retryable");
        assert!(!rejected.local2_dedup_blocks(&reject_key, &reject_fp));
        println!("TICKET_CASE false_to_true result=GateRefused committed=false retry_candidate_built=true");

        // A non-Gate submit error follows the same no-commit rule. This represents the
        // caller not invoking record_local2_order_sent for every non-Sent OrderResult.
        let failed = rejected.build_candidate_order(mock_candidate(false), 500, 4);
        assert!(failed.local2_dedup_ticket.is_some());
        assert!(!rejected.local2_dedup_blocks(&reject_key, &reject_fp));
        println!("TICKET_CASE submit_error result=Error committed=false duplicate_blocked=false");

        // Normal false→Sent marks only this candidate's ticket before the next signal.
        let sent = rejected.build_candidate_order(mock_candidate(false), 500, 5);
        let ticket = sent.local2_dedup_ticket.unwrap();
        assert_eq!(ticket.dk, reject_key);
        assert_eq!(ticket.fingerprint, reject_fp);
        rejected.record_local2_order_sent(ticket);
        assert!(rejected.local2_dedup_blocks(&reject_key, &reject_fp));
        println!("TICKET_CASE false_to_false result=Sent exact_ticket_committed=true duplicate_blocked=true");
    }

    #[test]
    fn shadow_and_best1_nonwinner_dedup_semantics_remain_unchanged() {
        let watchlist_path = Path::new(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures/test_watchlist.json");
        let watchlist = load_watchlist(&watchlist_path).unwrap();
        let config = Config::default();
        let mut shadow = Pipeline::new(&config, &watchlist, None, TaxCache::default(), PairPersistenceTable::default(), None);
        let candidate = mock_candidate(false);
        let key = candidate.dk.clone();
        let fp = candidate.fp.clone();
        let signal = shadow.build_candidate_order(candidate, 500, 1);
        assert!(signal.local2_dedup_ticket.is_none(), "default replay/shadow simulates successful construction inline");
        assert!(shadow.local2_dedup_blocks(&key, &fp));

        let mut live = Pipeline::new(&config, &watchlist, None, TaxCache::default(), PairPersistenceTable::default(), None);
        live.set_winner_dedup_on_sent(true);
        let nonwinner = mock_candidate(true);
        let nonwinner_key = nonwinner.dk.clone();
        let nonwinner_fp = nonwinner.fp.clone();
        let suppressed = live.build_suppressed_candidate_signal(nonwinner);
        assert!(suppressed.local2_dedup_ticket.is_none());
        assert!(!live.local2_dedup_blocks(&nonwinner_key, &nonwinner_fp));
        println!("TICKET_CASE shadow=unchanged best1_nonwinner_snapshot_in_flight=not_marked");
    }

    #[derive(Clone, Debug, PartialEq, Eq, Hash)]
    struct SignalId(u64, u64, String, String);

    #[derive(Clone, Debug)]
    struct ObservedSignal { id: SignalId, outcome: String }

    #[derive(Debug)]
    struct ReplayRun { signals: Vec<ObservedSignal>, logs: usize, estimates: usize, orders: usize, tape_misses: u64 }

    fn run_pipeline(corpus: &Path, decisions: &Path, tape: &Path, watchlist_path: &Path, tax_path: &Path, pair_path: &Path,
        schedule: &HashSet<(u64, u64)>, rule: DedupRule) -> ReplayRun {
        let watchlist = load_watchlist(watchlist_path).expect("load watchlist");
        let corpus_meta = read_corpus_meta(corpus).expect("read corpus metadata");
        let config = Config {
            corpus: corpus.to_path_buf(),
            watchlist: watchlist_path.to_path_buf(),
            tape: Some(tape.to_path_buf()),
            tax_cache: Some(tax_path.to_path_buf()),
            pair_persistence: Some(pair_path.to_path_buf()),
            clock: ClockMode::Recorded,
            eth_price_usd: corpus_meta.as_ref().and_then(|meta| meta.eth_price_usd),
            ..Config::default()
        };
        let rpc: Option<Box<dyn RpcClient + Send>> = Some(Box::new(TapeRpc::from_file(tape).expect("load tape")));
        let tax_cache = TaxCache::load_from_file(tax_path).expect("load tax cache");
        let pair_persistence = PairPersistenceTable::load_from_file(pair_path).expect("load pair persistence");
        let mut pipeline = Pipeline::new(&config, &watchlist, rpc, tax_cache, pair_persistence, config.eth_price_usd);
        pipeline.set_dedup_rule(rule);
        if rule == DedupRule::BPrime {
            pipeline.set_winner_dedup_on_sent(true);
        }
        pipeline.scheduled_apply_mode = true;
        let active = Arc::new(AtomicBool::new(false));
        let reader_active = active.clone();
        pipeline.set_gate_in_flight_reader(Arc::new(move || reader_active.load(Ordering::Acquire)));
        let mut corpus_reader = CorpusReader::new(open_reader(corpus).expect("open corpus"));
        let mut logs = Vec::new();
        while let Some(raw) = corpus_reader.next_log().expect("read corpus") {
            logs.push(raw.decode().expect("decode log"));
        }
        if let Some(first) = logs.first() {
            let first_recv = peek_corpus_first_recv(corpus).expect("read first receive time");
            let startup = corpus_meta.as_ref().and_then(|meta| meta.startup_mono_ns).or_else(|| {
                let created = corpus_meta.as_ref().and_then(|meta| meta.created_utc.as_deref())
                    .and_then(parse_rfc3339_utc_epoch);
                match (created, first_recv) {
                    (Some(created), Some((recv_ns, recv_wall))) => {
                        let ns = recv_ns as f64 - (recv_wall - created) * 1e9;
                        (ns.is_finite() && ns > 0.0 && ns <= u64::MAX as f64).then_some(ns as u64)
                    }
                    _ => None,
                }
            }).expect("resolve recorded startup clock");
            pipeline.startup_mono_ns = Some(startup);
            let pinned = corpus_meta.as_ref().and_then(|meta| meta.bootstrap_pinned_block.or(meta.from_block)).unwrap_or(first.block);
            pipeline.run_eager_bootstrap(pinned);
        }
        let mut decision_lines = open_reader(decisions).expect("open decisions").lines();
        let mut observed = Vec::new();
        let mut estimates = 0;
        let mut orders = 0;
        let mut logs_seen = 0;
        for log in logs {
            logs_seen += 1;
            let line = decision_lines.next().expect("matching decision line").expect("read decision line");
            let decision: serde_json::Value = serde_json::from_str(&line).expect("parse decision line");
            pipeline.pending_apply_jobs = decision.get("applied_jobs").cloned()
                .map(serde_json::from_value).transpose().expect("decode applied jobs").unwrap_or_default();
            active.store(schedule.contains(&(log.block, log.log_index)), Ordering::Release);
            if let LogOutcome::Applied { signals, .. } = pipeline.handle_log(&log) {
                for signal in signals {
                    // A deterministic replay treats every constructed order as a successful
                    // submit. This models OrderPath::Sent explicitly while keeping the exact
                    // live commit API exercised; replay has no live Gate side effects.
                    if signal.order.is_some() {
                        if let Some(ticket) = signal.local2_dedup_ticket.clone() {
                            pipeline.record_local2_order_sent(ticket);
                        }
                    }
                    estimates += usize::from(signal.estimate.is_some());
                    orders += usize::from(signal.order.is_some());
                    observed.push(ObservedSignal { id: SignalId(log.block, log.log_index,
                        signal.signal.pool_cheap.to_hex(), signal.signal.pool_expensive.to_hex()),
                        outcome: signal.gate_outcome });
                }
            }
        }
        pipeline.finalize_stats();
        ReplayRun { signals: observed, logs: logs_seen, estimates, orders, tape_misses: pipeline.tape_miss_count() }
    }

    #[test]
    fn run3_pipeline_ab_uses_same_explicit_in_flight_schedule() {
        let root = std::env::var("RH_DET_RUN3_DIR").unwrap_or_else(|_|
            "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/detdata_run3".into());
        let root = Path::new(&root);
        let input_path = |env_name: &str, default: std::path::PathBuf| {
            std::env::var_os(env_name).map(std::path::PathBuf::from).unwrap_or(default)
        };
        let custom_inputs = ["RH_DET_AB_CORPUS", "RH_DET_AB_DECISIONS", "RH_DET_AB_TAPE",
            "RH_DET_AB_WATCHLIST", "RH_DET_AB_TAX_CACHE", "RH_DET_AB_PAIR_PERSISTENCE"]
            .iter().any(|name| std::env::var_os(name).is_some());
        let corpus = input_path("RH_DET_AB_CORPUS", root.join("out/corpus.jsonl.gz"));
        let decisions = input_path("RH_DET_AB_DECISIONS", root.join("out/decisions.jsonl"));
        let tape = input_path("RH_DET_AB_TAPE", root.join("out/tape.0.jsonl.gz"));
        let watchlist = input_path("RH_DET_AB_WATCHLIST", root.join("live_watchlist.json"));
        let tax_cache = input_path("RH_DET_AB_TAX_CACHE", root.join("rh_tax_probe_cache.engine.20261006a.json"));
        let pair_persistence = input_path("RH_DET_AB_PAIR_PERSISTENCE", root.join("pair_persistence_all3_f7976d5.json"));
        if !corpus.exists() || !decisions.exists() || !tape.exists() || !watchlist.exists() || !tax_cache.exists() || !pair_persistence.exists() {
            if std::env::var("RH_DET_REQUIRE").as_deref() == Ok("1") { panic!("Required run3 inputs missing"); }
            eprintln!("[SKIP] run3 inputs missing under {}", root.display());
            return;
        }
        let mut reader = CorpusReader::new(open_reader(&corpus).unwrap());
        let mut schedule = HashSet::new();
        if let Some(schedule_path) = std::env::var_os("RH_DET_AB_SCHEDULE") {
            use std::io::BufRead;
            for line in open_reader(Path::new(&schedule_path)).unwrap().lines() {
                let line = line.unwrap();
                let fields: Vec<_> = line.split_whitespace().collect();
                if fields.is_empty() || fields[0].starts_with('#') { continue; }
                assert_eq!(fields.len(), 2, "schedule rows must be: block logIndex");
                schedule.insert((fields[0].parse().unwrap(), fields[1].parse().unwrap()));
            }
        } else {
            while let Some(raw) = reader.next_log().unwrap() {
                let log = raw.decode().unwrap();
                if log.log_index % 2 == 0 { schedule.insert((log.block, log.log_index)); }
            }
        }
        let old = run_pipeline(&corpus, &decisions, &tape, &watchlist, &tax_cache, &pair_persistence, &schedule, DedupRule::Old);
        let bprime = run_pipeline(&corpus, &decisions, &tape, &watchlist, &tax_cache, &pair_persistence, &schedule, DedupRule::BPrime);
        let old_by_id: HashMap<_, _> = old.signals.iter().map(|s| (s.id.clone(), &s.outcome)).collect();
        let differences: Vec<_> = bprime.signals.iter().filter_map(|s| {
            (old_by_id.get(&s.id).is_some_and(|o| **o == "DEDUP_UNCHANGED_STATE")
                && s.outcome != "DEDUP_UNCHANGED_STATE").then_some(&s.id)
        }).collect();
        println!("AB_INPUT corpus={} decisions={} tape={} watchlist={} tax={} pair={}", corpus.display(), decisions.display(), tape.display(), watchlist.display(), tax_cache.display(), pair_persistence.display());
        println!("AB_SCHEDULE={} points={}", std::env::var("RH_DET_AB_SCHEDULE").unwrap_or_else(|_| "every decoded log with logIndex%2==0".into()), schedule.len());
        println!("RUN3_OLD logs={} signals={} estimates={} orders={} tape_misses={}", old.logs, old.signals.len(), old.estimates, old.orders, old.tape_misses);
        println!("RUN3_BPRIME logs={} signals={} estimates={} orders={} tape_misses={}", bprime.logs, bprime.signals.len(), bprime.estimates, bprime.orders, bprime.tape_misses);
        assert_eq!(old.tape_misses, 0, "OLD replay had tape misses");
        assert_eq!(bprime.tape_misses, 0, "B′ replay had tape misses");
        let expected = std::env::var("RH_DET_AB_BASELINE").ok().map(|value| {
            let parts: Vec<u64> = value.split(',').map(|part| part.parse().expect("baseline is logs,signals,estimates,orders,tape_misses")).collect();
            assert_eq!(parts.len(), 5, "baseline must have five comma-separated counts");
            (parts[0], parts[1], parts[2], parts[3], parts[4])
        }).or_else(|| (!custom_inputs).then_some((6759, 3301, 1802, 0, 0)));
        if let Some(expected) = expected {
            assert_eq!((old.logs as u64, old.signals.len() as u64, old.estimates as u64, old.orders as u64, old.tape_misses), expected, "OLD baseline mismatch");
            assert_eq!((bprime.logs as u64, bprime.signals.len() as u64, bprime.estimates as u64, bprime.orders as u64, bprime.tape_misses), expected, "B′ baseline mismatch");
        }
        println!("RUN3_AB_DEDUP_DIFFERENCES={}", differences.len());
        for id in &differences { println!("OLD_BLOCKED_BPRIME_ALLOWS\t{}\t{}\t{}\t{}", id.0, id.1, id.2, id.3); }
        if differences.is_empty() { println!("RUN3_AB_DEGENERATE=no old-blocked signal was allowed by B′"); }
    }
}
