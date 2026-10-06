//! `rh-engine run` coordinator connecting Pipeline to the send chain (P3-C3c).
//!
//! SAFETY GUARANTEES:
//! 1. NEVER broadcasts real transactions: only refuse | shadow | mock-live modes are accepted.
//!    Live mode is compile-time absent.
//! 2. H1 path safety: strictly rejects ANY path under /home/ubuntu/rh.
//! 3. H2 loopback network safety: verifies loopback endpoint when TEST_BYPASSES_COMPILED.
//! 4. T2b + D8: Hot thread NEVER performs file IO (`hot_thread_file_writes == 0`) or blocking RPC (`hot_thread_rpc == 0`).
//!    Diagnostics go through lock-free SPSC ring to AuxDiagWriter.
//! 5. Rate limits AuxDiagWriter to `--diag-max-mbps` when diag-dir and state-dir reside on the same device.
//! 6. Full control plane v0.3 protocol support over UDS (`ctl.sock`).

use crate::converter::node_full_log_to_raw_log_with_wall;
use crate::diag_writer::{
    assert_funds_paths_outside_diag, AuxDiagWriter, DiagWriterConfig,
};
use crate::live_rpc::{LiveRpc, LiveRpcConfig};
use crate::order_adapter::OrderAdapterConfig;
use crate::order_flow::{
    spawn_gas_price_refresher, spawn_nonce_poller, AuxOutcomeJob, FeedArrivals, GasPriceCache,
    NonceCache, OrderPath, OrderStamps, GAS_PRICE_TTL_MS,
};
use crate::pool_whitelist::PoolWhitelist;
use crate::safety::assert_backdoor_build_is_offline;
use crate::worker_pool::RpcWorkerPool;

use clap::Args;
use hdrhistogram::Histogram;
use rh_ctl::clock::{MockBlockClock, SystemClock};
use rh_ctl::events::EventsLogger;
use rh_ctl::flock::StateFlock;
use rh_ctl::gate::{Gate, GateConfig};
use rh_ctl::journal::PresendJournal;
use rh_ctl::kill_file::KillFileChecker;
use rh_ctl::server::{verify_parent_dir, ControlPlaneServer, ServerConfig};
use rh_ctl::tracker::OutcomeTracker;

#[cfg(feature = "test-mock")]
use rh_sender::mock_server::MockTlsServer;
#[cfg(feature = "test-mock")]
use rh_sender::{LiveKeys, SenderConfig};
use rh_sender::Sender;
#[cfg(feature = "test-mock")]
use rh_signer::key::load_key_file_with_expected_address;
use rh_signer::signer::ExecutorSigner;
use rh_submit::path_safety::verify_paths_safe;
use rh_submit::{SubmitMode, Submitter};

use rh_hotpath::event::HotpathEvent;
use rh_hotpath::node::{run_node_ingest, NodeIngestConfig};
use rh_hotpath::stats::LiveCounters;
use rh_replay::clock::ClockMode;
use rh_replay::loader::load_watchlist;
use rh_replay::pipeline::{LogOutcome, Pipeline};
use rh_replay::replay::V4_POOL_MANAGER_ADDRESS;
use rh_replay::rpc::RpcClient;
use rh_replay::types::{format_address, PairPersistenceTable, PoolId, TaxCache};

use serde_json::json;
#[cfg(feature = "test-mock")]
use sha2::{Digest, Sha256};
use std::collections::HashSet;
#[cfg(feature = "test-mock")]
use std::collections::HashMap;
use std::fs::File;
use std::io::Write;
use std::os::unix::fs::PermissionsExt;
use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::mpsc::{channel, Receiver, Sender as StdSender};
use std::sync::Arc;
use std::time::{Duration, Instant, SystemTime};

#[cfg(feature = "test-mock")]
const TEST_SEED: &[u8] = b"p2_golden_deterministic_test_seed_15dbb6e_offline_only";
const EXECUTOR_ADDRESS: &str = "0x742A5a4734c8Fd002C7d0a4a6C868873cb34718D";

#[derive(Args, Debug, Clone)]
pub struct RunArgs {
    /// Operational mode: refuse | shadow | mock-live (Live is compile-time absent)
    #[arg(long)]
    pub mode: String,

    /// Control plane UDS socket path (parent directory must be 0700)
    #[arg(long)]
    pub ctl_sock: PathBuf,

    /// State directory for presend journal, state flock, events, trace
    #[arg(long)]
    pub state_dir: PathBuf,

    /// Path to pool whitelist file
    #[arg(long)]
    pub pool_whitelist: Option<PathBuf>,

    /// Diagnostic directory for engine_diag.jsonl and metrics.json
    #[arg(long)]
    pub diag_dir: Option<PathBuf>,

    /// Maximum disk throughput for diag writer in MB/s when on same device as state_dir
    #[arg(long, default_value_t = 2)]
    pub diag_max_mbps: u64,

    /// Archive directory (EBS side) receiving closed diag segments, copied by the aux thread under --diag-max-mbps
    #[arg(long)]
    pub diag_archive_dir: Option<PathBuf>,

    /// Rotate the active diag file after this many MiB
    #[arg(long, default_value_t = 64)]
    pub diag_rotate_mb: u64,

    /// Rotate the active diag file after this many seconds
    #[arg(long, default_value_t = 3600)]
    pub diag_rotate_secs: u64,

    /// Optional path to kill file (default: <state-dir>/LIVE_STOP)
    #[arg(long)]
    pub kill_file: Option<PathBuf>,

    /// Nitro node WebSocket endpoint
    #[arg(long, default_value = "ws://127.0.0.1:8548")]
    pub node_ws: String,

    /// Nitro node RPC HTTP URL
    #[arg(long, default_value = "http://127.0.0.1:8547")]
    pub rpc_url: String,

    /// Optional feed WebSocket or HTTP URL
    #[arg(long)]
    pub feed_url: Option<String>,

    /// Path to exported watchlist JSON
    #[arg(long)]
    pub watchlist: PathBuf,

    /// Path to tax cache JSON
    #[arg(long)]
    pub tax_cache: PathBuf,

    /// Path to pair persistence table JSON
    #[arg(long)]
    pub pair_persistence: PathBuf,

    /// Run duration in seconds (optional)
    #[arg(long)]
    pub duration_s: Option<u64>,

    /// Number of worker threads for background RPC (default 4)
    #[arg(long, default_value_t = 4)]
    pub num_workers: usize,

    /// Per-call RPC timeout in milliseconds
    #[arg(long, default_value_t = 800)]
    pub rpc_timeout_ms: u64,

    /// Allow non-loopback RPC URL
    #[arg(long, default_value_t = false)]
    pub allow_remote_rpc: bool,

    /// Maximum quote lag in blocks
    #[arg(long, default_value_t = 100)]
    pub max_quote_lag_blocks: u64,

    // Pipeline tuning flags
    #[arg(long, default_value_t = 1000.0)]
    pub min_pool_usd_volume: f64,

    #[arg(long, default_value_t = 0.10)]
    pub max_pair_close_le1_frac: f64,

    #[arg(long, default_value = "allow")]
    pub pair_persist_unknown: String,

    #[arg(long, default_value_t = 0.0)]
    pub min_pair_persist_p50_blocks: f64,

    #[arg(long, default_value_t = 0.03)]
    pub min_net_profit_usd: f64,

    #[arg(long, default_value_t = 3.0)]
    pub min_effective_excess_bps: f64,

    #[arg(long, default_value = "on")]
    pub effective_fee_hurdle: String,

    #[arg(long, default_value_t = true)]
    pub skip_hooked_signals: bool,

    #[arg(long, default_value_t = 60.0)]
    pub market_refs_interval: f64,

    #[arg(long, default_value_t = 16)]
    pub bootstrap_concurrency: usize,

    #[arg(long)]
    pub eth_price_usd: Option<f64>,

    #[arg(long, default_value_t = 0.1)]
    pub base_fee_gwei: f64,

    /// Optional mock sequencer port for test-mock mode
    #[arg(long)]
    pub mock_sequencer_port: Option<u16>,

    /// TEST-MOCK ONLY: JSONL of Pipeline-shaped orders injected into the order path once a lease is granted and
    /// the governor is OK (stands in for orders the Pipeline would emit; the corpus that yields orders is not
    /// available offline). Compiled out of release binaries.
    #[cfg(feature = "test-mock")]
    #[arg(long, hide = true)]
    pub test_inject_orders: Option<PathBuf>,

    /// Session id used in order ids (default rhengine<unix time>)
    #[arg(long)]
    pub run_id: Option<String>,

    /// JSON file in `rh_plan::LivePlanConfig::from_json` form (executor_version, guard band, caps, ...)
    #[arg(long)]
    pub plan_config: Option<PathBuf>,

    /// Startup ETH/USD for the order drift guard (omit = guard off)
    #[arg(long)]
    pub eth_usd_start: Option<f64>,

    /// Max order age in ms (Python DEFAULT_MAX_ORDER_AGE_MS)
    #[arg(long, default_value_t = 1500.0)]
    pub max_order_age_ms: f64,

    /// Python DEFAULT_MAX_FEE_MULTIPLIER
    #[arg(long, default_value_t = 2.0)]
    pub max_fee_multiplier: f64,

    /// Python DEFAULT_GAS_LIMIT_MULTIPLIER
    #[arg(long, default_value_t = 1.3)]
    pub gas_limit_multiplier: f64,

    /// Python MIN_BLOCK_MARGIN
    #[arg(long, default_value_t = 15)]
    pub min_block_margin: u64,

    /// Python MIN_DEADLINE_MARGIN_S
    #[arg(long, default_value_t = 1.5)]
    pub min_deadline_margin_s: f64,

    /// eth_gasPrice refresh period of the aux thread (ms)
    #[arg(long, default_value_t = 1000)]
    pub gas_price_refresh_ms: u64,

    /// Expected signer address (informational for the ctl hello in refuse/shadow; mandatory in live).
    #[arg(long, alias = "expected-address")]
    pub signer_expected_address: Option<String>,

    /// Explicit confirmation flag required for --mode live
    #[arg(long, default_value_t = false)]
    pub i_understand_this_sends_real_transactions: bool,

    /// Path to signer private key file (required for --mode live, 0600 or 0400 permissions)
    #[arg(long)]
    pub key_file: Option<PathBuf>,

    /// Path to SignerLimits JSON file (required for --mode live)
    #[arg(long)]
    pub limits_file: Option<PathBuf>,

    /// Maximum allowed orders in the current session (P4 default 20 in live mode; exceeding this halts the engine)
    #[arg(long)]
    pub max_orders_session: Option<u64>,

    /// Maximum cumulative worst-case gas in wei for the current session (exceeding this halts the engine)
    #[arg(long)]
    pub max_worst_gas_wei_session: Option<String>,

    /// Synthetic outcome delay in milliseconds for mock-live receipt polling
    #[arg(long, default_value_t = 50)]
    pub synthetic_outcome_delay_ms: u64,

    /// Interval in milliseconds for the aux thread to poll eth_getTransactionCount (default 250)
    #[arg(long, default_value_t = 250)]
    pub nonce_poll_interval_ms: u64,

    /// Explicitly disable nonce poller (testing/offline control; forbidden in live mode)
    #[arg(long, default_value_t = false)]
    pub no_nonce_poller: bool,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum EngineMode {
    Refuse,
    Shadow,
    MockLive,
    #[cfg(feature = "live")]
    Live,
}

impl EngineMode {
    pub fn parse(s: &str) -> Result<Self, String> {
        match s.to_ascii_lowercase().as_str() {
            "refuse" => Ok(Self::Refuse),
            "shadow" => Ok(Self::Shadow),
            "mock-live" | "mock_live" => {
                #[cfg(not(feature = "test-mock"))]
                {
                    Err("mock-live mode is compile-time absent in this build (requires feature test-mock)".to_string())
                }
                #[cfg(feature = "test-mock")]
                {
                    Ok(Self::MockLive)
                }
            }
            #[cfg(feature = "live")]
            "live" => Ok(Self::Live),
            #[cfg(not(feature = "live"))]
            "live" => Err("Live mode is compile-time absent in this binary (requires feature 'live')".to_string()),
            other => Err(format!(
                "invalid mode '{}': must be refuse | shadow | mock-live{}",
                other,
                if cfg!(feature = "live") { " | live" } else { "" }
            )),
        }
    }
}

#[cfg(feature = "test-mock")]
const TEST_SIGNER_ADDRESS: &str = "0xeBbd172E9608706716E174b32C7DEeCa5aa6cD2C";

#[cfg(feature = "test-mock")]
fn derive_test_key_bytes() -> [u8; 32] {
    let mut hasher = Sha256::new();
    hasher.update(TEST_SEED);
    hasher.finalize().into()
}

#[cfg(feature = "test-mock")]
fn create_test_golden_signer(whitelist_pools: Option<&[String]>) -> Result<ExecutorSigner, String> {
    let key_bytes = derive_test_key_bytes();
    let key_hex = hex::encode(key_bytes);

    let tmp = tempfile::tempdir().map_err(|e| format!("create key tempdir: {}", e))?;
    let dir = tmp.path();
    let _ = std::fs::set_permissions(dir, std::fs::Permissions::from_mode(0o700));
    let key_file = dir.join("test_golden_key.txt");
    {
        let mut f = File::create(&key_file).map_err(|e| format!("create key file: {}", e))?;
        f.write_all(format!("0x{}\n", key_hex).as_bytes())
            .map_err(|e| format!("write key file: {}", e))?;
    }
    let _ = std::fs::set_permissions(&key_file, std::fs::Permissions::from_mode(0o600));

    let redacted_key =
        load_key_file_with_expected_address(&key_file, TEST_SIGNER_ADDRESS)
            .map_err(|e| format!("load test key file: {}", e))?;

    let allowed_tokens = vec![
        "0x0bd7d308f8e1639fab988df18a8011f41eacad73".to_string(), // WETH
        "0x5fc5360d0400a0fd4f2af552add042d716f1d168".to_string(), // USDC
        "0x38b2d137f8646b2b48981442c5b967d8f4bc9243".to_string(), // USDT
    ];

    let mut max_amount_in = HashMap::new();
    max_amount_in.insert(
        "0x5fc5360d0400a0fd4f2af552add042d716f1d168".to_string(),
        500_000_000u128,
    );
    max_amount_in.insert(
        "0x38b2d137f8646b2b48981442c5b967d8f4bc9243".to_string(),
        500_000_000u128,
    );
    max_amount_in.insert(
        "0x0bd7d308f8e1639fab988df18a8011f41eacad73".to_string(),
        200_000_000_000_000_000u128,
    );

    let mut allowed_pools = vec![
        "0xc31e54c7a869b9fcbecc14363cf510d1c41fa443".to_string(),
        "0x17c14d2c404d167802b16c450d3c99f88f2c4f4d".to_string(),
        "0x1111111111111111111111111111111111111111".to_string(),
        "0x2222222222222222222222222222222222222222".to_string(),
        "0x3333333333333333333333333333333333333333".to_string(),
        "0x4444444444444444444444444444444444444444".to_string(),
        "0x5555555555555555555555555555555555555555".to_string(),
    ];

    if let Some(wp) = whitelist_pools {
        for p in wp {
            let p_norm = p.to_lowercase();
            if !allowed_pools.iter().any(|x| x.eq_ignore_ascii_case(&p_norm)) {
                allowed_pools.push(p_norm);
            }
        }
    }

    ExecutorSigner::new(
        redacted_key,
        TEST_SIGNER_ADDRESS,
        EXECUTOR_ADDRESS,
        &allowed_tokens,
        &allowed_pools,
        &max_amount_in,
        3_000_000,
        1_000_000_000,
        120,
        600,
    )
    .map_err(|e| format!("create ExecutorSigner: {:?}", e))
}

pub fn run_engine(args: RunArgs, stop_flag: Arc<AtomicBool>) -> anyhow::Result<serde_json::Value> {
    let mode = EngineMode::parse(&args.mode).map_err(|e| anyhow::anyhow!(e))?;

    // D7: modes that reach signing (mock-live now, live later) require --eth-usd-start
    #[cfg(feature = "live")]
    let reaches_signing = matches!(mode, EngineMode::MockLive | EngineMode::Live);
    #[cfg(not(feature = "live"))]
    let reaches_signing = matches!(mode, EngineMode::MockLive);
    if reaches_signing {
        match args.eth_usd_start {
            Some(v) if v.is_finite() && v > 0.0 => {}
            _ => {
                anyhow::bail!(
                    "D7 startup error: mode '{}' reaches signing and strictly requires positive --eth-usd-start",
                    args.mode
                );
            }
        }
    }

    // N3 / N4: the plan config is mandatory and strictly validated BEFORE anything is opened. A missing file, an
    // unknown / unimplemented key, a missing executor_version / band / residual or a missing cap refuses to start.
    let plan_cfg_json: serde_json::Value = {
        let p = args.plan_config.as_ref().ok_or_else(|| {
            anyhow::anyhow!("N4 startup error: --plan-config is required (no implicit defaults: executor_version / guard band / residual / caps must be explicit)")
        })?;
        let v: serde_json::Value = serde_json::from_str(&std::fs::read_to_string(p)?)
            .map_err(|e| anyhow::anyhow!("plan config {:?}: {}", p, e))?;
        rh_plan::LivePlanConfig::from_json_strict(&v)
            .map_err(|e| anyhow::anyhow!("N3/N4 plan config {:?} rejected: {}", p, e))?;
        v
    };
    // D9: a missing --pool-whitelist refuses to start (Python: an empty whitelist is fail-closed).
    if args.pool_whitelist.is_none() {
        anyhow::bail!("D9 startup error: --pool-whitelist is required in every mode (missing => refuse to start)");
    }

    let kill_file = args
        .kill_file
        .clone()
        .unwrap_or_else(|| args.state_dir.join("LIVE_STOP"));

    // L2: Live mode armed guards (all must be satisfied to enter live mode)
    #[cfg(feature = "live")]
    if mode == EngineMode::Live {
        if !args.i_understand_this_sends_real_transactions {
            anyhow::bail!(
                "L2 armed check failed: --mode live requires explicit flag --i-understand-this-sends-real-transactions"
            );
        }
        if std::env::var("RH_LIVE_ARMED").as_deref() != Ok("1") {
            anyhow::bail!(
                "L2 armed check failed: --mode live requires environment variable RH_LIVE_ARMED=1"
            );
        }
        if args.key_file.is_none() {
            anyhow::bail!("L2 armed check failed: --mode live requires --key-file");
        }
        if args
            .signer_expected_address
            .as_ref()
            .map(|s| s.trim())
            .unwrap_or("")
            .is_empty()
        {
            anyhow::bail!(
                "L2 armed check failed: --mode live requires --expected-address (or --signer-expected-address)"
            );
        }
        if args.limits_file.is_none() {
            anyhow::bail!("L2 armed check failed: --mode live requires --limits-file");
        }
        if kill_file.exists() {
            anyhow::bail!(
                "L2 armed check failed: LIVE_STOP kill file exists at {:?}, refusing to start in live mode",
                kill_file
            );
        }
        if args.no_nonce_poller {
            anyhow::bail!(
                "L2 armed check failed: --mode live forbids --no-nonce-poller (active nonce poller is mandatory)"
            );
        }
    }

    let diag_dir = args
        .diag_dir
        .clone()
        .unwrap_or_else(|| args.state_dir.join("diag"));

    let state_file = args.state_dir.join("submitter_state.json");
    let journal_path = args.state_dir.join("presend_intent.bin");
    let events_path = args.state_dir.join("events.jsonl");

    // D8 addendum: FUNDS events / journal / state must never be derived from (or live under) --diag-dir.
    assert_funds_paths_outside_diag(
        &diag_dir,
        &[
            &journal_path,
            &events_path,
            &state_file,
            &kill_file,
            &args.ctl_sock,
        ],
    )
    .map_err(|e| anyhow::anyhow!("D8 placement violation: {}", e))?;


    // 1. H1 Path Safety: strictly reject ANY path under /home/ubuntu/rh
    verify_paths_safe(
        &args.ctl_sock,
        &args.state_dir,
        &kill_file,
        args.pool_whitelist.as_deref(),
    )
    .map_err(|e| anyhow::anyhow!("H1 path safety violation: {}", e))?;

    verify_paths_safe(&diag_dir, &args.watchlist, &args.tax_cache, Some(&args.pair_persistence))
        .map_err(|e| anyhow::anyhow!("H1 path safety violation: {}", e))?;

    if let Some(ref a) = args.diag_archive_dir {
        verify_paths_safe(a, &diag_dir, &args.state_dir, None)
            .map_err(|e| anyhow::anyhow!("H1 path safety violation: {}", e))?;
    }

    if let Some(ref k) = args.key_file {
        verify_paths_safe(k, &args.state_dir, &kill_file, None)
            .map_err(|e| anyhow::anyhow!("H1 path safety violation for key_file: {}", e))?;
    }
    if let Some(ref l) = args.limits_file {
        verify_paths_safe(l, &args.state_dir, &kill_file, None)
            .map_err(|e| anyhow::anyhow!("H1 path safety violation for limits_file: {}", e))?;
    }

    // 2. H2 Loopback Endpoint Safety (shared helper from rh_submit)
    {
        let mut endpoints: Vec<&str> = vec![args.node_ws.as_str(), args.rpc_url.as_str()];
        if let Some(ref feed) = args.feed_url {
            endpoints.push(feed.as_str());
        }
        let submit_mode = match mode {
            EngineMode::Refuse => SubmitMode::Refuse,
            EngineMode::Shadow => SubmitMode::Shadow,
            EngineMode::MockLive => SubmitMode::MockLive,
            #[cfg(feature = "live")]
            EngineMode::Live => SubmitMode::Live,
        };
        assert_backdoor_build_is_offline(submit_mode, &endpoints)
            .map_err(|e| anyhow::anyhow!("H2 network safety violation: {}", e))?;
    }

    // 3. Pool whitelist loading
    let whitelist = match args.pool_whitelist {
        Some(ref wl_path) => Some(PoolWhitelist::load_from_file(wl_path).map_err(|e| anyhow::anyhow!(e))?),
        None => anyhow::bail!("D9 startup error: --pool-whitelist is required in every mode"),
    };

    // 4. Verify ctl_sock parent dir permissions (0700 & current uid)
    verify_parent_dir(&args.ctl_sock)
        .map_err(|e| anyhow::anyhow!("ctl_sock parent directory permission error: {:?}", e))?;

    // 5. State directory initialization (0700)
    std::fs::create_dir_all(&args.state_dir)?;
    let _ = std::fs::set_permissions(&args.state_dir, std::fs::Permissions::from_mode(0o700));

    // 6. Non-blocking state flock
    let state_flock = StateFlock::acquire(&state_file);
    if !state_flock.is_held() {
        anyhow::bail!(
            "unable to acquire exclusive state flock on {:?}.lock",
            state_file
        );
    }

    // 7. Presend journal & events logger

    let journal = Arc::new(PresendJournal::open(&journal_path)?);
    let events = Arc::new(EventsLogger::open(&events_path)?);
    let kill_checker = KillFileChecker::new(kill_file.clone());
    let tracker = Arc::new(OutcomeTracker::new());
    let clock = Arc::new(SystemClock::new());

    // 8. Aux Diag Writer (T2b + D8)
    let diag_writer = Arc::new(AuxDiagWriter::spawn_with(
        DiagWriterConfig::new(&diag_dir, &args.state_dir, args.diag_max_mbps, 8192)
            .archive_dir(args.diag_archive_dir.clone())
            .rotation(args.diag_rotate_mb.saturating_mul(1024 * 1024), args.diag_rotate_secs),
    )?);
    eprintln!("{}", diag_writer.placement().log_line());

    // Initial head block via RPC
    let rpc_cfg = LiveRpcConfig {
        url: args.rpc_url.clone(),
        timeout: Duration::from_millis(args.rpc_timeout_ms),
        allow_remote_rpc: args.allow_remote_rpc,
    };
    let mut bootstrap_rpc = LiveRpc::new(rpc_cfg.clone())
        .map_err(|e| anyhow::anyhow!("Failed to connect LiveRpc at {}: {}", args.rpc_url, e))?;
    let (head_res, _) = bootstrap_rpc
        .call_raw("eth_blockNumber", &[])
        .map_err(|e| anyhow::anyhow!("Initial eth_blockNumber failed: {}", e))?;
    let head_str = head_res.ok_or_else(|| anyhow::anyhow!("eth_blockNumber returned empty"))?;
    let clean_head = head_str.strip_prefix("0x").unwrap_or(&head_str);
    let initial_head = u64::from_str_radix(clean_head, 16)?;
    let block_clock = Arc::new(MockBlockClock::new(initial_head));

    // 9. Gate setup
    let (gate_mode_str, submit_mode, armed, cli_confirmed) = match mode {
        EngineMode::Refuse => ("refuse".to_string(), SubmitMode::Refuse, false, false),
        EngineMode::Shadow => ("shadow".to_string(), SubmitMode::Shadow, false, false),
        EngineMode::MockLive => ("mock-live".to_string(), SubmitMode::MockLive, true, true),
        #[cfg(feature = "live")]
        EngineMode::Live => ("live".to_string(), SubmitMode::Live, true, true),
    };

    let gate_config = GateConfig {
        mode: gate_mode_str.clone(),
        armed,
        cli_confirmed,
        max_quote_lag_blocks: args.max_quote_lag_blocks,
        initial_nonce: 0,
        executor: EXECUTOR_ADDRESS.to_string(),
    };

    // Session limits determination (P4 / L3)
    #[cfg(feature = "live")]
    let default_max_orders = if mode == EngineMode::Live { Some(20) } else { None };
    #[cfg(not(feature = "live"))]
    let default_max_orders = None;

    let effective_max_orders = args.max_orders_session.or(default_max_orders);
    let effective_max_worst_wei = args
        .max_worst_gas_wei_session
        .as_deref()
        .map(|s| {
            s.trim()
                .parse::<u128>()
                .map_err(|e| anyhow::anyhow!("invalid --max-worst-gas-wei-session decimal u128: {}", e))
        })
        .transpose()?;

    #[allow(unused_mut)]
    let mut gate = Gate::new(
        clock.clone(),
        gate_config,
        state_flock,
        kill_checker,
        journal,
        events,
        tracker,
    )
    .with_block_clock(block_clock.clone())
    .with_session_limits(effective_max_orders, effective_max_worst_wei);

    #[cfg(feature = "live")]
    if mode == EngineMode::Live {
        let limits_file = args.limits_file.as_ref().unwrap();
        let limits_txt = std::fs::read_to_string(limits_file)
            .map_err(|e| anyhow::anyhow!("read limits file {:?}: {}", limits_file, e))?;
        let parsed_limits = rh_submit::signer_load::SignerLimits::from_json_str(&limits_txt)
            .map_err(|e| anyhow::anyhow!("parse limits file {:?}: {}", limits_file, e))?;
        let max_fee: u128 = parsed_limits
            .max_fee_per_gas
            .parse()
            .map_err(|e| anyhow::anyhow!("limits max_fee_per_gas parse error: {}", e))?;
        gate = gate.with_signer_limits(parsed_limits.max_gas_limit, max_fee);
    }

    let gate = Arc::new(gate);

    // 10. Signer setup. refuse/shadow construct NO signer (no key material in the process). Only the test-mock
    //     mock-live mode derives the public golden test signer; there is no other signer constructor in the
    //     engine (the live loader `rh_submit::signer_load::load_signer_from_files` is not wired to any mode yet).
    #[cfg(feature = "test-mock")]
    let wl_pools_ref = whitelist.as_ref().map(|w| w.allowed_pools());
    #[cfg(feature = "test-mock")]
    let signer: Option<Arc<ExecutorSigner>> = if mode == EngineMode::MockLive {
        Some(Arc::new(create_test_golden_signer(wl_pools_ref).map_err(|e| anyhow::anyhow!(e))?))
    } else {
        None
    };
    #[cfg(feature = "live")]
    let signer: Option<Arc<ExecutorSigner>> = if mode == EngineMode::Live {
        let key_file = args.key_file.as_ref().unwrap();
        let expected_address = args.signer_expected_address.as_ref().unwrap();
        let limits_file = args.limits_file.as_ref().unwrap();
        let s = rh_submit::signer_load::load_signer_from_files(key_file, expected_address, limits_file)
            .map_err(|e| anyhow::anyhow!("L2 signer load failed: {}", e))?;
        Some(Arc::new(s))
    } else {
        None
    };
    #[cfg(all(not(feature = "test-mock"), not(feature = "live")))]
    let signer: Option<Arc<ExecutorSigner>> = None;
    let signer_address: String = match (&signer, &args.signer_expected_address) {
        (Some(s), _) => s.address().to_string(),
        (None, Some(a)) => a.clone(),
        (None, None) => String::new(),
    };

    // 11. ControlPlaneServer setup
    let server_cfg = ServerConfig {
        socket_path: args.ctl_sock.clone(),
        instance_id: "rh_engine".to_string(),
        version: "0.3".to_string(),
        mode: gate_mode_str.clone(),
        address: signer_address.clone(),
        executor: EXECUTOR_ADDRESS.to_string(),
        armed,
        trace_path: Some(args.state_dir.join("ctl_trace.jsonl")),
    };
    let _ctl_server = ControlPlaneServer::start(server_cfg, gate.clone(), clock.clone())
        .map_err(|e| anyhow::anyhow!("Failed to start ControlPlaneServer: {:?}", e))?;

    // 12. Sender & Mock Sequencer setup
    #[cfg(feature = "test-mock")]
    let (_mock_seq, sender) = if mode == EngineMode::MockLive {
        // Always start an internal MockTlsServer so the client TLS trusts the self-signed cert.
        // The mock_sequencer_port arg is reserved for future external-server integration; for now
        // we always start fresh.
        let mock_server = MockTlsServer::start_with_san(vec![
            "127.0.0.1".to_string(),
            "localhost".to_string(),
        ]);
        let port = mock_server.addr().port();
        let client_tls = mock_server.client_config();
        let addr: std::net::SocketAddr = format!("127.0.0.1:{}", port)
            .parse()
            .map_err(|e| anyhow::anyhow!("Failed to parse mock sequencer addr: {}", e))?;

        let sender_cfg = SenderConfig {
            mode: rh_sender::Mode::Live,
            host: "127.0.0.1".to_string(),
            port,
            enable_keep_alive_pinger: false,
        };

        let live_keys = LiveKeys::new_test_token();
        let s = Sender::new_test_mock(sender_cfg, addr, client_tls, Some(live_keys))
            .map_err(|e| anyhow::anyhow!("Failed to create Sender (test-mock): {:?}", e))?;
        (Some(mock_server), Some(s))
    } else {
        (None, None)
    };

    #[cfg(feature = "live")]
    let sender: Option<Sender> = if mode == EngineMode::Live {
        if let Some(port) = args.mock_sequencer_port {
            let sender_cfg = rh_sender::SenderConfig {
                mode: rh_sender::Mode::Live,
                host: "127.0.0.1".to_string(),
                port,
                enable_keep_alive_pinger: false,
            };
            let addr: std::net::SocketAddr = format!("127.0.0.1:{}", port).parse()?;
            let client_tls = rh_sender::build_production_tls_config()
                .map_err(|e| anyhow::anyhow!("TLS config error: {}", e))?;
            Some(Sender::init_with_addr_loopback(sender_cfg, addr, client_tls, None)
                .map_err(|e| anyhow::anyhow!("Failed to create loopback Sender: {:?}", e))?)
        } else {
            let sender_cfg = rh_sender::SenderConfig {
                mode: rh_sender::Mode::Live,
                host: rh_sender::ALLOWED_HOST.to_string(),
                port: rh_sender::ALLOWED_PORT,
                enable_keep_alive_pinger: true,
            };
            Some(Sender::new(sender_cfg, None)
                .map_err(|e| anyhow::anyhow!("Failed to create live Sender: {:?}", e))?)
        }
    } else {
        None
    };

    #[cfg(all(not(feature = "test-mock"), not(feature = "live")))]
    let sender: Option<Sender> = None;

    #[cfg(feature = "live")]
    let live_keys = if mode == EngineMode::Live {
        Some(rh_sender::LiveKeys::load().map_err(|e| anyhow::anyhow!("L2 armed check: {}", e))?)
    } else {
        None
    };
    #[cfg(not(feature = "live"))]
    let live_keys = None;

    // 13. Submitter setup
    let mut submitter = match signer {
        Some(sg) => Submitter::new(gate.clone(), sg, sender, block_clock.clone(), live_keys, cli_confirmed, submit_mode),
        None => Submitter::new_unsigned(gate.clone(), sender, block_clock.clone(), submit_mode),
    }
    .map_err(|e| anyhow::anyhow!("Failed to create Submitter: {:?}", e))?;
    // N5: Python `_PreChargeGuard` re-check right before the charge, same thresholds as the adapter's window check.
    submitter.set_pre_send_margins(args.min_block_margin, args.min_deadline_margin_s);
    submitter.set_require_explicit_identity(true);

    // 13b. Gas price cache: filled synchronously here (cold path), then refreshed on an aux thread.
    let gas_cache = Arc::new(GasPriceCache::default());
    if let Ok((Some(gp), _)) = bootstrap_rpc.call_raw("eth_gasPrice", &[]) {
        if let Ok(v) = u64::from_str_radix(gp.strip_prefix("0x").unwrap_or(&gp), 16) {
            gas_cache.set(v);
        }
    }
    let _gas_refresher = spawn_gas_price_refresher(
        rpc_cfg.clone(),
        gas_cache.clone(),
        stop_flag.clone(),
        Duration::from_millis(args.gas_price_refresh_ms),
    )?;

    // 13c. Nonce cache: populated synchronously at startup, then refreshed by aux thread.
    let nonce_cache = Arc::new(NonceCache::default());
    let mut nonce_poller_attached = false;
    if !args.no_nonce_poller {
        if let Ok((Some(hex), _)) = bootstrap_rpc.call_raw(
            "eth_getTransactionCount",
            &[
                serde_json::json!(&signer_address),
                serde_json::json!("pending"),
            ],
        ) {
            let clean = hex.strip_prefix("0x").unwrap_or(&hex);
            if let Ok(v) = u64::from_str_radix(clean, 16) {
                nonce_cache.set(v);
            }
        }
        match spawn_nonce_poller(
            rpc_cfg.clone(),
            signer_address.clone(),
            nonce_cache.clone(),
            stop_flag.clone(),
            Duration::from_millis(args.nonce_poll_interval_ms),
        ) {
            Ok(_h) => {
                nonce_poller_attached = true;
            }
            Err(_e) => {
                #[cfg(feature = "live")]
                if mode == EngineMode::Live {
                    anyhow::bail!("Failed to spawn nonce poller in live mode: {:?}", _e);
                }
            }
        }
    }

    #[cfg(feature = "live")]
    if mode == EngineMode::Live {
        if !nonce_poller_attached {
            anyhow::bail!("L2 armed check failed: live mode requires active nonce poller attached");
        }
        if nonce_cache.get_fresh(10_000).is_none() {
            anyhow::bail!("L2 armed check failed: live mode nonce poller uninitialized or stale (> 10s)");
        }
    }

    // 14. Aux Outcome Worker
    let (aux_tx, aux_rx): (StdSender<AuxOutcomeJob>, Receiver<AuxOutcomeJob>) = channel();
    let gate_aux = gate.clone();
    let stop_aux = stop_flag.clone();
    let poll_rpc_cfg = rpc_cfg.clone();
    let poll_exec_addr = signer_address.clone();
    let _aux_worker_handle = std::thread::Builder::new()
        .name("aux-outcome-worker".to_string())
        .spawn(move || {
            let mut poll_rpc = LiveRpc::new(poll_rpc_cfg.clone()).ok();
            let poll_cfg = crate::receipt_poll::ReceiptPollConfig::new(poll_rpc_cfg, poll_exec_addr);
            while let Ok(job) = aux_rx.recv() {
                // `stop_flag` is the STOP request: true = shutting down.
                if stop_aux.load(Ordering::Relaxed) {
                    break;
                }

                let (res_result, res_gas_spent, res_block, res_status, res_deltas) = if job.needs_polling {
                    let rpc_instance = match poll_rpc.as_mut() {
                        Some(r) => r,
                        None => match LiveRpc::new(poll_cfg.rpc_cfg.clone()) {
                            Ok(r) => {
                                poll_rpc = Some(r);
                                poll_rpc.as_mut().unwrap()
                            }
                            Err(e) => {
                                eprintln!("[aux-outcome] failed to init LiveRpc for receipt polling: {:?}", e);
                                gate_aux.halt(&format!("failed to init LiveRpc for receipt polling: {:?}", e));
                                continue;
                            }
                        },
                    };
                    let outcome = crate::receipt_poll::poll_receipt_loop(
                        rpc_instance,
                        &job.tx_hash,
                        job.cur_head,
                        job.worst_case_wei,
                        &poll_cfg,
                        &stop_aux,
                    );
                    (
                        outcome.result,
                        outcome.gas_spent_wei,
                        outcome.block,
                        outcome.receipt_status,
                        outcome.token_deltas,
                    )
                } else {
                    if job.outcome_delay.as_nanos() > 0 {
                        std::thread::sleep(job.outcome_delay);
                    }
                    (
                        job.outcome_result,
                        job.gas_spent,
                        Some(job.cur_head),
                        Some(job.receipt_status),
                        job.token_deltas,
                    )
                };

                // D5: Presend journal durable outcome fdatasync & Python order_outcome on aux thread!
                if let Err(e) = gate_aux.report_outcome(
                    &job.order_id,
                    res_result,
                    res_gas_spent,
                    res_block,
                    res_status,
                    res_deltas,
                ) {
                    // Fail closed: an outcome that cannot be recorded leaves an unresolved in-flight order.
                    eprintln!("[aux-outcome] report_outcome({}) failed: {:?}", job.order_id, e);
                    gate_aux.halt(&format!("report_outcome failed for {}: {:?}", job.order_id, e));
                    continue;
                }

                // Wait for outcome_ack from Python bridge
                let _ = crate::order_flow::wait_outcome_ack(
                    || gate_aux.is_outcome_ack_pending(),
                    || gate_aux.is_halted(),
                    &stop_aux,
                    Duration::from_secs(10),
                    Duration::from_millis(5),
                );
            }
        })?;

    // 15. Pipeline & Ingest setup
    let watchlist = load_watchlist(&args.watchlist).map_err(|e| anyhow::anyhow!(e))?;
    let tax_cache = TaxCache::load_from_file(&args.tax_cache).map_err(|e| anyhow::anyhow!(e))?;
    let pair_persistence =
        PairPersistenceTable::load_from_file(&args.pair_persistence).map_err(|e| anyhow::anyhow!(e))?;

    let mut addresses: HashSet<String> = HashSet::new();
    for pid in watchlist.pool_meta.keys() {
        match pid {
            PoolId::Address(addr) => {
                addresses.insert(format_address(addr));
            }
            PoolId::V4(_) => {
                addresses.insert(format_address(&V4_POOL_MANAGER_ADDRESS));
            }
        }
    }
    let addresses_vec: Vec<String> = addresses.into_iter().collect();

    let worker_pool = RpcWorkerPool::spawn_live(args.num_workers, rpc_cfg, None)?;

    let replay_cfg = rh_replay::config::Config {
        corpus: PathBuf::new(),
        oracle: None,
        watchlist: args.watchlist.clone(),
        out: diag_dir.clone(),
        min_pool_usd_volume: args.min_pool_usd_volume,
        max_mismatches: 200,
        tape: None,
        decisions: None,
        tax_cache: Some(args.tax_cache.clone()),
        pair_persistence: Some(args.pair_persistence.clone()),
        max_pair_close_le1_frac: args.max_pair_close_le1_frac,
        pair_persist_unknown: args.pair_persist_unknown.clone(),
        min_pair_persist_p50_blocks: args.min_pair_persist_p50_blocks,
        min_net_profit_usd: args.min_net_profit_usd,
        min_effective_excess_bps: args.min_effective_excess_bps,
        effective_fee_hurdle: args.effective_fee_hurdle.clone(),
        skip_hooked_signals: args.skip_hooked_signals,
        max_quote_lag_blocks: args.max_quote_lag_blocks,
        market_refs_interval: args.market_refs_interval,
        bootstrap_concurrency: args.bootstrap_concurrency,
        dump_orders: None,
        eth_price_usd: args.eth_price_usd,
        base_fee_gwei: args.base_fee_gwei,
        clock: ClockMode::Live,
    };

    let mut pl = Pipeline::new(
        &replay_cfg,
        &watchlist,
        None,
        tax_cache,
        pair_persistence,
        args.eth_price_usd,
    );
    pl.set_worker_channels(worker_pool.job_sender(), worker_pool.result_receiver());
    pl.startup_eager_bootstrap_live(initial_head);

    while !pl.eager_bootstrap_done && pl.in_flight_count() > 0 {
        pl.pump_bootstrap_results();
        if pl.in_flight_count() > 0 {
            std::thread::sleep(Duration::from_millis(5));
        }
    }

    // Node Ingest
    let (tx, rx) = crossbeam_channel::bounded::<HotpathEvent>(65536);
    let counters = LiveCounters::default();
    let node_config = NodeIngestConfig {
        node_ws: args.node_ws.clone(),
        addresses: addresses_vec,
        node_core: None,
        tx: tx.clone(),
        stop_flag: stop_flag.clone(),
        counters: counters.clone(),
        health: None,
        full_logs: true,
    };

    let node_handle = std::thread::Builder::new()
        .name("node_ingest".to_string())
        .spawn(move || run_node_ingest(node_config))?;

    // Order path (adapter -> Submitter) + T_int metrics
    let adapter_cfg = OrderAdapterConfig {
        max_fee_multiplier: args.max_fee_multiplier,
        gas_limit_multiplier: args.gas_limit_multiplier,
        min_block_margin: args.min_block_margin,
        min_deadline_margin_s: args.min_deadline_margin_s,
        max_order_age_ms: args.max_order_age_ms,
        eth_usd_start: args.eth_usd_start,
        eth_usd_drift_max: 0.2,
        run_id: args
            .run_id
            .clone()
            .unwrap_or_else(|| format!("rhengine{}", chrono::Utc::now().timestamp())),
    };
    let is_live_mode = {
        #[cfg(feature = "live")]
        {
            mode == EngineMode::Live
        }
        #[cfg(not(feature = "live"))]
        {
            false
        }
    };
    let mut order_path = OrderPath::new(
        gate.clone(),
        submitter,
        whitelist,
        adapter_cfg,
        plan_cfg_json,
        diag_writer.clone(),
        gas_cache.clone(),
        GAS_PRICE_TTL_MS,
        aux_tx,
        Duration::from_millis(args.synthetic_outcome_delay_ms),
    )
    .with_nonce_cache(
        if nonce_poller_attached {
            Some(nonce_cache.clone())
        } else {
            None
        },
        is_live_mode,
    );
    let mut hist_pipeline_all = Histogram::<u64>::new(3).unwrap();
    let mut feed_arrivals = FeedArrivals::new(8192);
    let mut feed_events = 0u64;

    // Optional feed ingest (T_int feed-arrival stamps only; see D-notes: FeedTx has no L2 block number).
    let feed_handle = if let Some(ref url) = args.feed_url {
        let feed_cfg = rh_hotpath::feed::FeedIngestConfig {
            feed_url: url.clone(),
            feed_core: None,
            tx: tx.clone(),
            stop_flag: stop_flag.clone(),
            counters: counters.clone(),
            health: None,
            extra_root_certs: Vec::new(),
        };
        Some(
            std::thread::Builder::new()
                .name("feed_ingest".to_string())
                .spawn(move || rh_hotpath::feed::run_feed_ingest(feed_cfg))?,
        )
    } else {
        None
    };

    let mut current_head = initial_head;

    #[cfg(feature = "test-mock")]
    let mut injected: Vec<serde_json::Value> = match &args.test_inject_orders {
        Some(p) => std::fs::read_to_string(p)?
            .lines()
            .filter(|l| !l.trim().is_empty())
            .map(serde_json::from_str)
            .collect::<Result<Vec<_>, _>>()?,
        None => Vec::new(),
    };
    #[cfg(feature = "test-mock")]
    injected.reverse();

    let start_instant = Instant::now();
    let target_duration = args.duration_s.map(Duration::from_secs);

    // Main Engine Hot Path Loop
    rh_ctl::events::set_hot_path_thread(true);

    while !stop_flag.load(Ordering::Relaxed) {
        if let Some(target) = target_duration {
            if start_instant.elapsed() >= target {
                break;
            }
        }

        #[cfg(feature = "test-mock")]
        if !injected.is_empty()
            && gate.is_governor_ok()
            && !gate.current_lease_id().is_empty()
            // an order that names a feed tx waits until the feed delivered something
            && (feed_events > 0 || injected.last().is_some_and(|o| o.get("_test_tx_hash").is_none()))
        {
            let o = injected.pop().unwrap();
            let now_wall = SystemTime::now()
                .duration_since(SystemTime::UNIX_EPOCH)
                .map(|d| d.as_secs_f64())
                .unwrap_or(0.0);
            let feed_ns = o
                .get("_test_tx_hash")
                .and_then(|v| v.as_str())
                .and_then(|h| hex::decode(h.trim_start_matches("0x")).ok())
                .and_then(|b| <[u8; 32]>::try_from(b.as_slice()).ok())
                .and_then(|h| feed_arrivals.get(&h));
            let t = rh_hotpath::clock::mono_ns();
            let st = OrderStamps {
                t_log_recv: t,
                t_pipeline_done: t,
                t_order_built: t,
                t_feed_arrival: feed_ns,
                detected_at_utc: now_wall,
            };
            let _ = order_path.handle_order(&o, &st, current_head);
        }

        match rx.recv_timeout(Duration::from_millis(10)) {
            Ok(event) => match event {
                HotpathEvent::NodeFullLog(log) => {
                    let t_log_recv = log.recv_ns;
                    if log.block > current_head {
                        current_head = log.block;
                        block_clock.set_head(current_head);
                    }

                    let now_wall = SystemTime::now()
                        .duration_since(SystemTime::UNIX_EPOCH)
                        .map(|d| d.as_secs_f64())
                        .unwrap_or(0.0);
                    // Wall time of the log's arrival = now minus the monotonic time spent since recv.
                    let since_recv_s =
                        rh_hotpath::clock::mono_ns().saturating_sub(t_log_recv) as f64 / 1e9;
                    let detected_at_utc = now_wall - since_recv_s;

                    let raw = node_full_log_to_raw_log_with_wall(&log, Some(now_wall));
                    if let Ok(decoded) = raw.decode() {
                        let outcome = pl.handle_log(&decoded);
                        let t_pipeline_done = rh_hotpath::clock::mono_ns();
                        let _ = hist_pipeline_all.record(t_pipeline_done.saturating_sub(t_log_recv).max(1));

                        if let LogOutcome::Applied { signals, .. } = outcome {
                            for s in signals {
                                if let Some(order_val) = s.order {
                                    let st = OrderStamps {
                                        t_log_recv,
                                        t_pipeline_done,
                                        t_order_built: s.order_built_ns.unwrap_or(t_pipeline_done),
                                        t_feed_arrival: feed_arrivals.get(&log.tx_hash),
                                        detected_at_utc,
                                    };
                                    let _ = order_path.handle_order(&order_val, &st, current_head);
                                }
                            }
                        }
                    }
                }
                HotpathEvent::FeedTx(ev) => {
                    feed_events += 1;
                    feed_arrivals.note(ev.tx_hash, ev.recv_ns);
                }
                HotpathEvent::NodeHead0(head) => {
                    if head.block > current_head {
                        current_head = head.block;
                        block_clock.set_head(current_head);
                    }
                }
                _ => {}
            },
            Err(crossbeam_channel::RecvTimeoutError::Timeout) => {}
            Err(crossbeam_channel::RecvTimeoutError::Disconnected) => break,
        }
    }

    rh_ctl::events::set_hot_path_thread(false);

    // Stop node ingest thread and worker pool
    stop_flag.store(true, Ordering::SeqCst);
    let _ = node_handle.join();
    if let Some(h) = feed_handle {
        let _ = h.join();
    }

    // Invariant audit: hot thread zero file writes, zero RPC (both are real instruments, see live_rpc / diag_writer)
    let hot_file_writes = diag_writer.hot_thread_file_writes.load(Ordering::SeqCst);
    let hot_rpc = pl.hot_thread_rpc_calls + crate::live_rpc::hot_thread_rpc_calls();
    assert_eq!(
        hot_file_writes, 0,
        "CRITICAL INVARIANT VIOLATION: hot thread performed file writes!"
    );
    assert_eq!(
        hot_rpc, 0,
        "CRITICAL INVARIANT VIOLATION: hot thread performed blocking RPC!"
    );

    // Generate metrics.json
    let metrics_path = diag_dir.join("metrics.json");
    let m = &order_path.metrics;
    let ds = diag_writer.stats();
    let summary = json!({
        "mode": args.mode,
        "test_bypasses_compiled": rh_submit::TEST_BYPASSES_COMPILED,
        "orders_processed": m.orders_seen,
        "orders_sent": m.orders_sent,
        "orders_refused_by_mode": m.orders_refused_by_mode,
        "orders_refused": m.orders_refused,
        "refused_in_flight": m.refused_in_flight,
        "refusal_counts": m.refusal_counts,
        "orders_with_feed_stamp": m.orders_with_feed_stamp,
        "feed_events": feed_events,
        "diag_dropped": diag_writer.dropped_count(),
        "diag_delivered": ds.delivered,
        "diag_rotations": ds.rotations,
        "diag_archived_segments": ds.archived_segments,
        "diag_placement": diag_writer.placement().log_line(),
        "hot_thread_file_writes": hot_file_writes,
        "hot_thread_rpc": hot_rpc,
        "t_int": crate::order_flow::summarize_hist(&m.t_int),
        "pipeline_all_logs": crate::order_flow::summarize_hist(&hist_pipeline_all),
        "segments": m.segments_json(),
    });

    #[cfg(feature = "test-mock")]
    let summary = {
        let mut v = summary;
        let recv: Vec<String> = _mock_seq
            .as_ref()
            .map(|m| m.received_requests().iter().map(hex::encode).collect())
            .unwrap_or_default();
        v["mock_sequencer_received_hex"] = json!(recv);
        v["sent_records"] = json!(order_path.sent_records);
        v
    };

    let mut metrics_file = File::create(&metrics_path)?;
    serde_json::to_writer_pretty(&mut metrics_file, &summary)?;
    metrics_file.write_all(b"\n")?;

    Ok(summary)
}
