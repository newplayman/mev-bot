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
    /// Optional read-only Gate probe. Called once at each estimate entry.
    gate_in_flight_reader: Option<Arc<dyn Fn() -> bool + Send + Sync>>,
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
            gate_in_flight_reader: None,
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
        let pid = self.key_to_pid.get(&key).copied();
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
                            if st.block_number <= pinned {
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
                self.lss.windows.insert(key, lw);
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
    pub fn handle_log(&mut self, dl: &DecodedLog) -> LogOutcome {
        let blk = dl.block;
        let idx = dl.log_index;
        self.clock.set_from_log(blk, idx, dl.recv_ns, dl.recv_wall);
        self.now_ns = self.clock.now_ns();
        self.now_wall = self.clock.now_wall();
        self.feed_head = Some(blk);
        self.log_clock = Some(blk);

        // Instrumentation only: time spent applying worker results at the start of a log.
        let t_pump0 = rh_hotpath::clock::mono_ns();
        self.pump_bootstrap_results();
        self.last_pump_ns = rh_hotpath::clock::mono_ns().saturating_sub(t_pump0);

        if self.try_apply_fee_adjustment_event(dl) {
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
                let pool_state = self.store.states.get_mut(&pool_id);
                self.lss.try_apply_liquidity_event(
                    &topics_hex,
                    &data_hex,
                    &addr_hex,
                    Some(blk),
                    Some(idx as i64),
                    None,
                    pool_state,
                );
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

        self.maybe_refresh_market_refs();
        LogOutcome::Applied { pool, signals }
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
        let now_s = self.now_mono() as i64;
        if now_s != self.audit_bucket_sec {
            self.audit_bucket_sec = now_s;
            self.audit_bucket_count = 0;
        }
        if self.audit_bucket_count >= LOCAL_AUDIT_MAX_PER_SEC {
            *self
                .scheduler_stats
                .no_estimate_by_reason
                .entry("SKIPPED_BUDGET_OR_RATE_LIMIT".to_string())
                .or_insert(0) += 1;
            let mut rs =
                ReplaySignal::new(sig, "SKIPPED_BUDGET_OR_RATE_LIMIT".to_string(), None, None);
            rs.t_after_judge_gates = Some(t_after_judge_gates);
            return Some(SignalOutcome::Evaluated(rs));
        }
        self.audit_bucket_count += 1;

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
