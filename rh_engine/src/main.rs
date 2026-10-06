use clap::{Args, Parser, Subcommand};
use hdrhistogram::Histogram;
use rh_engine::converter::node_full_log_to_raw_log_with_wall;
use rh_engine::corpus_writer::CorpusWriter;
use rh_engine::live_rpc::{LiveRpc, LiveRpcConfig};
use rh_engine::recording_rpc::{RecordingRpc, RotatingTapeRecorder, SharedTapeRecorder};
use rh_engine::worker_pool::RpcWorkerPool;
use rh_hotpath::event::HotpathEvent;
use rh_hotpath::feed::{run_feed_ingest, FeedIngestConfig};
use rh_hotpath::node::{run_node_ingest, NodeIngestConfig};
use rh_hotpath::stats::LiveCounters;
use rh_replay::clock::ClockMode;
use rh_replay::loader::load_watchlist;
use rh_replay::pipeline::{LogOutcome, Pipeline};
use rh_replay::replay::V4_POOL_MANAGER_ADDRESS;
use rh_replay::rpc::RpcClient;
use rh_replay::types::{format_address, PairPersistenceTable, PoolId, TaxCache};
use serde::Serialize;
use serde_json::json;
use std::collections::{HashMap, HashSet};
use std::fs::{self, File};
use std::io::Write;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant, SystemTime};

#[derive(Parser, Debug)]
#[command(
    name = "rh-engine",
    version,
    about = "Rust engine capture and live RPC ingest (P3-C3a/P3-C3b)"
)]
pub struct Cli {
    #[command(subcommand)]
    pub command: Commands,
}

#[derive(Subcommand, Debug)]
pub enum Commands {
    /// Capture full logs from Nitro node and optionally record RPC probe calls
    Capture(CaptureArgs),
    /// Run live replay pipeline in shadow mode (P3-C3b)
    Shadow(ShadowArgs),
    /// Replay corpus and tape against decisions.jsonl to verify determinism
    CheckDeterminism(CheckDeterminismArgs),
}

#[derive(Args, Debug, Clone)]
pub struct CaptureArgs {
    /// Nitro node WebSocket endpoint
    #[arg(long, default_value = "ws://127.0.0.1:8548")]
    pub node_ws: String,

    /// Path to file containing addresses (JSON array of hex strings or newline-separated)
    #[arg(long)]
    pub addresses: PathBuf,

    /// Output directory for corpus.jsonl.gz, tape.jsonl.gz, and metrics.json
    #[arg(long)]
    pub out_dir: PathBuf,

    /// Duration in seconds to run capture
    #[arg(long)]
    pub duration_s: u64,

    /// Nitro node RPC HTTP URL
    #[arg(long, default_value = "http://127.0.0.1:8547")]
    pub rpc_url: String,

    /// Allow non-loopback RPC URL
    #[arg(long, default_value_t = false)]
    pub allow_remote_rpc: bool,

    /// Per-call RPC timeout in milliseconds
    #[arg(long, default_value_t = 800)]
    pub rpc_timeout_ms: u64,

    /// Enable RPC probing on each new block (eth_blockNumber + eth_call slot0)
    #[arg(long, default_value_t = false)]
    pub probe_rpc: bool,

    /// Pool address for eth_call slot0 probe (default: first address in addresses file)
    #[arg(long)]
    pub slot0_pool: Option<String>,
}

#[derive(Args, Debug, Clone)]
pub struct ShadowArgs {
    /// Nitro node WebSocket endpoint
    #[arg(long, default_value = "ws://127.0.0.1:8548")]
    pub node_ws: String,

    /// Nitro node RPC HTTP URL
    #[arg(long, default_value = "http://127.0.0.1:8547")]
    pub rpc_url: String,

    /// Path to exported watchlist JSON
    #[arg(long)]
    pub watchlist: PathBuf,

    /// Path to tax probe cache JSON
    #[arg(long)]
    pub tax_cache: PathBuf,

    /// Path to pair persistence table JSON
    #[arg(long)]
    pub pair_persistence: PathBuf,

    /// Output directory for decisions.jsonl, corpus.jsonl.gz, tape.jsonl.gz, and metrics.json
    #[arg(long)]
    pub out_dir: PathBuf,

    /// Duration in seconds to run shadow (optional: if omitted, runs until Ctrl-C)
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

    // Config flags identical to rh-replay's Config
    #[arg(long, default_value_t = 1000.0, help = "Minimum pool USD volume for judge_pair")]
    pub min_pool_usd_volume: f64,

    #[arg(long, default_value_t = 0.10, help = "Maximum pair close LE1 fraction")]
    pub max_pair_close_le1_frac: f64,

    #[arg(long, default_value = "allow", help = "Pair persistence unknown policy: allow or drop")]
    pub pair_persist_unknown: String,

    #[arg(long, default_value_t = 0.0, help = "Minimum pair persistence duration p50 blocks")]
    pub min_pair_persist_p50_blocks: f64,

    #[arg(long, default_value_t = 0.03, help = "Minimum net profit in USD")]
    pub min_net_profit_usd: f64,

    #[arg(long, default_value_t = 3.0, help = "Minimum effective excess in bps")]
    pub min_effective_excess_bps: f64,

    #[arg(long, default_value = "on", help = "Effective fee hurdle mode: on or off")]
    pub effective_fee_hurdle: String,

    #[arg(long, default_value_t = true, help = "Skip signals involving hooked V4 pools")]
    pub skip_hooked_signals: bool,

    #[arg(long, default_value_t = 2, help = "Maximum quote lag in blocks")]
    pub max_quote_lag_blocks: u64,

    #[arg(long, default_value_t = 60.0, help = "Market refs refresh interval in seconds")]
    pub market_refs_interval: f64,

    #[arg(long, default_value_t = 16, help = "Bootstrap concurrency")]
    pub bootstrap_concurrency: usize,

    #[arg(long, help = "Explicit initial ETH/USD seed")]
    pub eth_price_usd: Option<f64>,

    #[arg(long, default_value_t = 0.1, help = "Initial base fee in gwei")]
    pub base_fee_gwei: f64,

    /// Feed WebSocket URL for feed-triggered timing (e.g. ws://127.0.0.1:9642)
    /// When set, a separate feed-ingest thread is started; feed frame arrival times
    /// are correlated with order decisions in orders_timing.jsonl.
    #[arg(long)]
    pub feed_url: Option<String>,

    /// Rotate tape into parts of at most this size in MB (0 = no rotation, single file).
    /// Parts are written as tape.0.jsonl.gz, tape.1.jsonl.gz, … in order.
    #[arg(long, default_value_t = 0)]
    pub tape_max_mb: u64,
}

#[derive(Args, Debug, Clone)]
pub struct CheckDeterminismArgs {
    /// Path to corpus.jsonl or corpus.jsonl.gz
    #[arg(long)]
    pub corpus: PathBuf,

    /// Path to tape.jsonl or tape.jsonl.gz
    #[arg(long)]
    pub tape: Option<PathBuf>,

    /// Path to decisions.jsonl or decisions.jsonl.gz
    #[arg(long)]
    pub decisions: PathBuf,

    /// Path to exported watchlist JSON
    #[arg(long)]
    pub watchlist: PathBuf,

    /// Path to tax probe cache JSON
    #[arg(long)]
    pub tax_cache: Option<PathBuf>,

    /// Path to pair persistence JSON
    #[arg(long)]
    pub pair_persistence: Option<PathBuf>,

    /// Clock mode (default: recorded)
    #[arg(long, default_value = "recorded")]
    pub clock: ClockMode,

    /// Output directory
    #[arg(long, default_value = "/tmp/rh_determinism_check")]
    pub out: PathBuf,

    /// Market refs refresh interval in seconds
    #[arg(long, default_value_t = 60.0)]
    pub market_refs_interval: f64,

    /// Minimum pool USD volume
    #[arg(long, default_value_t = 0.0)]
    pub min_pool_usd_volume: f64,

    /// Max pair close fraction
    #[arg(long, default_value_t = 0.95)]
    pub max_pair_close_le1_frac: f64,

    /// Pair persist unknown
    #[arg(long, default_value = "pass")]
    pub pair_persist_unknown: String,

    /// Min pair persist p50 blocks
    #[arg(long, default_value_t = 0.0)]
    pub min_pair_persist_p50_blocks: f64,

    /// Min net profit USD
    #[arg(long, default_value_t = 0.0)]
    pub min_net_profit_usd: f64,

    /// Min effective excess bps
    #[arg(long, default_value_t = 0.0)]
    pub min_effective_excess_bps: f64,

    /// Effective fee hurdle
    #[arg(long, default_value = "off")]
    pub effective_fee_hurdle: String,

    /// Skip hooked signals
    #[arg(long, default_value_t = false)]
    pub skip_hooked_signals: bool,

    /// Max quote lag blocks
    #[arg(long, default_value_t = 100)]
    pub max_quote_lag_blocks: u64,

    /// Bootstrap concurrency
    #[arg(long, default_value_t = 16)]
    pub bootstrap_concurrency: usize,

    /// Base fee Gwei override
    #[arg(long, default_value_t = 0.1)]
    pub base_fee_gwei: f64,

    /// ETH price USD override
    #[arg(long)]
    pub eth_price_usd: Option<f64>,
}

pub fn load_addresses(path: &Path) -> anyhow::Result<Vec<String>> {
    let content = fs::read_to_string(path)
        .map_err(|e| anyhow::anyhow!("Failed to read addresses file {}: {}", path.display(), e))?;
    let trimmed = content.trim();

    if trimmed.starts_with('[') {
        let list: Vec<String> = serde_json::from_str(trimmed).map_err(|e| {
            anyhow::anyhow!("Failed to parse JSON array in {}: {}", path.display(), e)
        })?;
        return Ok(list);
    }

    let list: Vec<String> = trimmed
        .lines()
        .map(|l: &str| l.trim().to_string())
        .filter(|s: &String| !s.is_empty())
        .collect();
    Ok(list)
}

fn main() -> anyhow::Result<()> {
    let cli = Cli::parse();
    match cli.command {
        Commands::Capture(args) => run_capture(args),
        Commands::Shadow(args) => run_shadow(args),
        Commands::CheckDeterminism(args) => run_check_determinism(args),
    }
}

fn run_capture(args: CaptureArgs) -> anyhow::Result<()> {
    let addresses = load_addresses(&args.addresses)?;
    if addresses.is_empty() {
        anyhow::bail!("Addresses list cannot be empty");
    }

    let slot0_pool = args
        .slot0_pool
        .clone()
        .unwrap_or_else(|| addresses[0].clone());

    fs::create_dir_all(&args.out_dir)?;

    let stop_flag = Arc::new(AtomicBool::new(false));
    let stop_flag_clone = stop_flag.clone();
    ctrlc::set_handler(move || {
        stop_flag_clone.store(true, Ordering::SeqCst);
        eprintln!("\n[rh-engine] Shutdown signal received, flushing output...");
    })
    .expect("Error setting signal handler");

    let (tx, rx) = crossbeam_channel::bounded::<HotpathEvent>(65536);
    let counters = LiveCounters::default();

    let node_config = NodeIngestConfig {
        node_ws: args.node_ws.clone(),
        addresses: addresses.clone(),
        node_core: None,
        tx,
        stop_flag: stop_flag.clone(),
        counters: counters.clone(),
        health: None,
        full_logs: true,
    };

    println!(
        "[rh-engine] Starting node ingest from {} (full_logs=true, {} addresses)...",
        args.node_ws,
        addresses.len()
    );

    let node_handle = std::thread::Builder::new()
        .name("node_ingest".to_string())
        .spawn(move || run_node_ingest(node_config))?;

    let corpus_path = args.out_dir.join("corpus.jsonl.gz");
    let mut corpus_writer = CorpusWriter::from_path(&corpus_path, Some(&args.rpc_url))?;

    let mut recording_rpc: Option<
        RecordingRpc<LiveRpc, flate2::write::GzEncoder<std::io::BufWriter<File>>>,
    > = if args.probe_rpc {
        let live_rpc = LiveRpc::new(LiveRpcConfig {
            url: args.rpc_url.clone(),
            timeout: Duration::from_millis(args.rpc_timeout_ms),
            allow_remote_rpc: args.allow_remote_rpc,
        })
        .map_err(|e| anyhow::anyhow!("Failed to initialize LiveRpc: {}", e))?;

        let tape_path = args.out_dir.join("tape.jsonl.gz");
        Some(RecordingRpc::from_path(
            live_rpc,
            &tape_path,
            50,
            Duration::from_secs(1),
        )?)
    } else {
        None
    };

    let mut ingest_hist = Histogram::<u64>::new_with_bounds(1, 60_000_000, 3)
        .unwrap_or_else(|_| Histogram::<u64>::new(3).unwrap());

    let mut last_seen_block: u64 = 0;
    let start_time = Instant::now();
    let target_duration = Duration::from_secs(args.duration_s);

    println!(
        "[rh-engine] Capture loop running for {} s (probe_rpc={})...",
        args.duration_s, args.probe_rpc
    );

    while !stop_flag.load(Ordering::Relaxed) {
        if start_time.elapsed() >= target_duration {
            println!("[rh-engine] Duration reached ({} s), stopping...", args.duration_s);
            break;
        }

        match rx.recv_timeout(Duration::from_millis(50)) {
            Ok(event) => match event {
                HotpathEvent::NodeFullLog(log) => {
                    let latency_ns = log.parsed_ns.saturating_sub(log.recv_ns).max(1);
                    let _ = ingest_hist.record(latency_ns);
                    corpus_writer.write_log(&log)?;

                    if let Some(ref mut rpc) = recording_rpc {
                        if log.block > last_seen_block {
                            last_seen_block = log.block;
                            probe_rpc_calls(rpc, &slot0_pool);
                        }
                    }
                }
                HotpathEvent::NodeHead0(head) => {
                    if let Some(ref mut rpc) = recording_rpc {
                        if head.block > last_seen_block {
                            last_seen_block = head.block;
                            probe_rpc_calls(rpc, &slot0_pool);
                        }
                    }
                }
                _ => {}
            },
            Err(crossbeam_channel::RecvTimeoutError::Timeout) => {}
            Err(crossbeam_channel::RecvTimeoutError::Disconnected) => break,
        }
    }

    // Stop node ingest thread and drain remaining events
    stop_flag.store(true, Ordering::SeqCst);
    let _ = node_handle.join();

    while let Ok(event) = rx.try_recv() {
        if let HotpathEvent::NodeFullLog(log) = event {
            let latency_ns = log.parsed_ns.saturating_sub(log.recv_ns).max(1);
            let _ = ingest_hist.record(latency_ns);
            corpus_writer.write_log(&log)?;
        }
    }

    let total_logs = corpus_writer.finish()?;
    println!(
        "[rh-engine] Wrote {} logs to {}",
        total_logs,
        corpus_path.display()
    );

    let (rpc_metrics, tape_records_written) = if let Some(rpc) = recording_rpc {
        let seq = rpc.seq;
        let (live_rpc, tape_encoder) = rpc.into_inner();
        let _ = tape_encoder.finish()?;
        (Some(live_rpc.metrics), seq)
    } else {
        (None, 0)
    };

    // Build metrics.json
    let metrics_path = args.out_dir.join("metrics.json");
    let mut metrics_file = File::create(&metrics_path)?;

    let ingest_metrics = json!({
        "count": ingest_hist.len(),
        "p50_ns": ingest_hist.value_at_quantile(0.50),
        "p90_ns": ingest_hist.value_at_quantile(0.90),
        "p99_ns": ingest_hist.value_at_quantile(0.99),
        "max_ns": ingest_hist.max(),
    });

    let rpc_json = if let Some(rm) = rpc_metrics {
        let mut methods_json = json!({});
        for (m, metric) in &rm.method_metrics {
            methods_json[m] = json!({
                "count": metric.calls,
                "errors": metric.errors,
                "p50_us": metric.latency_hist.value_at_quantile(0.50),
                "p90_us": metric.latency_hist.value_at_quantile(0.90),
                "p99_us": metric.latency_hist.value_at_quantile(0.99),
                "max_us": metric.latency_hist.max(),
            });
        }

        json!({
            "total_calls": rm.total_calls,
            "total_errors": rm.total_errors,
            "bytes_sent": rm.bytes_sent,
            "bytes_recv": rm.bytes_recv,
            "reconnects": rm.reconnects,
            "methods": methods_json,
        })
    } else {
        json!(null)
    };

    let summary = json!({
        "duration_s": start_time.elapsed().as_secs_f64(),
        "total_logs_captured": total_logs,
        "tape_records_written": tape_records_written,
        "node_reconnects": counters.reconnects_node.load(Ordering::Relaxed),
        "node_dropped": counters.dropped.load(Ordering::Relaxed),
        "node_frames": counters.node_frames.load(Ordering::Relaxed),
        "ingest_latency": ingest_metrics,
        "rpc": rpc_json,
    });

    serde_json::to_writer_pretty(&mut metrics_file, &summary)?;
    metrics_file.write_all(b"\n")?;
    println!("[rh-engine] Metrics written to {}", metrics_path.display());

    Ok(())
}

fn probe_rpc_calls<R: RpcClient, W: Write>(rpc: &mut RecordingRpc<R, W>, pool_addr: &str) {
    // 1. eth_blockNumber
    let _ = rpc.call_raw("eth_blockNumber", &[]);

    // 2. eth_call slot0()
    // selector: keccak256("slot0()")[..4] = 0x3850c7bd
    let call_obj = json!({
        "to": pool_addr,
        "data": "0x3850c7bd",
    });
    let _ = rpc.call_raw("eth_call", &[call_obj, json!("latest")]);
}

#[derive(Serialize)]
pub struct DecisionSignalJson {
    pub pool_cheap: String,
    pub pool_expensive: String,
    pub gate_outcome: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub estimate: Option<serde_json::Value>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub order: Option<serde_json::Value>,
}

#[derive(Serialize)]
pub struct DecisionLogJson {
    pub block: u64,
    #[serde(rename = "logIndex")]
    pub log_index: u64,
    pub recv_ns: u64,
    pub applied: bool,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub skip_reason: Option<String>,
    pub signals: Vec<DecisionSignalJson>,
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub applied_jobs: Vec<rh_replay::pipeline::AppliedJob>,
}

fn summarize_distribution(hist: &Histogram<u64>) -> serde_json::Value {
    let n = hist.len();
    if n < 30 {
        json!({
            "n": n,
            "status": "DEGENERATE",
            "p50_us": if n > 0 { Some(hist.value_at_quantile(0.50)) } else { None },
            "p90_us": if n > 0 { Some(hist.value_at_quantile(0.90)) } else { None },
            "p99_us": if n > 0 { Some(hist.value_at_quantile(0.99)) } else { None },
            "max_us": if n > 0 { Some(hist.max()) } else { None },
        })
    } else {
        json!({
            "n": n,
            "status": "OK",
            "p50_us": hist.value_at_quantile(0.50),
            "p90_us": hist.value_at_quantile(0.90),
            "p99_us": hist.value_at_quantile(0.99),
            "max_us": hist.max(),
        })
    }
}

pub fn run_shadow(args: ShadowArgs) -> anyhow::Result<()> {
    fs::create_dir_all(&args.out_dir)?;

    println!(
        "[rh-engine shadow] Loading watchlist from {}...",
        args.watchlist.display()
    );
    let watchlist = load_watchlist(&args.watchlist)
        .map_err(|e| anyhow::anyhow!("Failed to load watchlist: {e}"))?;

    println!(
        "[rh-engine shadow] Loading tax cache from {}...",
        args.tax_cache.display()
    );
    let tax_cache = TaxCache::load_from_file(&args.tax_cache)
        .map_err(|e| anyhow::anyhow!("Failed to load tax cache: {e}"))?;

    println!(
        "[rh-engine shadow] Loading pair persistence from {}...",
        args.pair_persistence.display()
    );
    let pair_persistence = PairPersistenceTable::load_from_file(&args.pair_persistence)
        .map_err(|e| anyhow::anyhow!("Failed to load pair persistence: {e}"))?;

    // Collect addresses to subscribe to (V2/V3 pools + V4 pool manager)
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
    if addresses_vec.is_empty() {
        anyhow::bail!("No pool addresses found in watchlist");
    }

    // Connect initial LiveRpc to get head block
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
    let head_block = u64::from_str_radix(clean_head, 16)?;
    println!("[rh-engine shadow] Initial head block from RPC: {}", head_block);

    // ── Item 5: Setup tape recorder with optional rotation ─────────────────
    let tape_stem = if args.tape_max_mb > 0 { "tape" } else { "tape" };
    let rotating_recorder = Arc::new(RotatingTapeRecorder::new(
        args.out_dir.clone(),
        tape_stem,
        args.tape_max_mb,
    )?);

    // Spawn worker pool (4 background threads) using rotating recorder
    println!(
        "[rh-engine shadow] Spawning {} background worker threads...",
        args.num_workers
    );
    let worker_pool = RpcWorkerPool::spawn_live_rotating(
        args.num_workers,
        rpc_cfg,
        Some(rotating_recorder.clone()),
    )?;

    // Setup pipeline in Live mode
    let replay_cfg = rh_replay::config::Config {
        corpus: PathBuf::new(),
        oracle: None,
        watchlist: args.watchlist.clone(),
        out: args.out_dir.clone(),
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
    pl.startup_eager_bootstrap_live(head_block);

    println!("[rh-engine shadow] Draining initial eager bootstrap across worker pool...");
    while !pl.eager_bootstrap_done && pl.in_flight_count() > 0 {
        pl.pump_bootstrap_results();
        if pl.in_flight_count() > 0 {
            std::thread::sleep(Duration::from_millis(5));
        }
    }
    let initialized = pl.lss.windows.values().filter(|w| w.window.initialized).count();
    println!(
        "[rh-engine shadow] Eager bootstrap complete: initialized {} windows, in_flight={}",
        initialized,
        pl.in_flight_count()
    );
    let _ = pl.take_applied_jobs();

    // Setup corpus writer and decisions writer
    let corpus_path = args.out_dir.join("corpus.jsonl.gz");
    let mut corpus_writer = CorpusWriter::from_path_with_pinned_block(
        &corpus_path,
        Some(&args.rpc_url),
        Some(head_block),
    )?;

    let decisions_path = args.out_dir.join("decisions.jsonl");
    let decisions_file = File::create(&decisions_path)?;
    let mut decisions_writer = std::io::BufWriter::new(decisions_file);

    // orders_timing.jsonl writer (Item 1 + 2 + 3 + 4)
    let orders_timing_path = args.out_dir.join("orders_timing.jsonl");
    let orders_timing_file = File::create(&orders_timing_path)?;
    let mut orders_timing_writer = std::io::BufWriter::new(orders_timing_file);

    // ── Latency histograms ─────────────────────────────────────────────
    // Existing: recv→gate, recv→order
    let mut hist_recv_to_parsed = Histogram::<u64>::new_with_bounds(1, 60_000_000, 3)
        .unwrap_or_else(|_| Histogram::<u64>::new(3).unwrap());
    let mut hist_parsed_to_pipeline = Histogram::<u64>::new_with_bounds(1, 60_000_000, 3)
        .unwrap_or_else(|_| Histogram::<u64>::new(3).unwrap());
    let mut hist_recv_to_gate = Histogram::<u64>::new_with_bounds(1, 60_000_000, 3)
        .unwrap_or_else(|_| Histogram::<u64>::new(3).unwrap());
    let mut hist_recv_to_order = Histogram::<u64>::new_with_bounds(1, 60_000_000, 3)
        .unwrap_or_else(|_| Histogram::<u64>::new(3).unwrap());

    // Item 2: per-phase gate breakdown histograms (all in µs)
    let mut hist_phase_judge_us = Histogram::<u64>::new_with_bounds(1, 60_000_000, 3)
        .unwrap_or_else(|_| Histogram::<u64>::new(3).unwrap());
    let mut hist_phase_window_us = Histogram::<u64>::new_with_bounds(1, 60_000_000, 3)
        .unwrap_or_else(|_| Histogram::<u64>::new(3).unwrap());
    let mut hist_phase_prescreen_us = Histogram::<u64>::new_with_bounds(1, 60_000_000, 3)
        .unwrap_or_else(|_| Histogram::<u64>::new(3).unwrap());
    let mut hist_phase_post_us = Histogram::<u64>::new_with_bounds(1, 60_000_000, 3)
        .unwrap_or_else(|_| Histogram::<u64>::new(3).unwrap());

    // Item 1: feed-triggered timing
    // feed_seq_arrival: seq → recv_ns; populated by feed thread via crossbeam Sender
    // We use a shared Arc<Mutex<HashMap>> for lock-free-ish handoff (lock is on feed side only,
    // hot thread reads with try_lock and skips on contention — never blocks).
    // The feed thread uses try_send to never block itself either.
    let feed_seq_arrival: Arc<Mutex<HashMap<u64, u64>>> =
        Arc::new(Mutex::new(HashMap::with_capacity(4096)));

    // feed→hot: channel for (seq, recv_ns). Bounded so feed never blocks hot thread.
    let (feed_seq_tx, feed_seq_rx) =
        crossbeam_channel::bounded::<(u64, u64)>(8192);

    // Item 1: per-order feed-triggered timing histograms (ms)
    let mut hist_feed_to_order_ms = Histogram::<u64>::new_with_bounds(1, 300_000, 3)
        .unwrap_or_else(|_| Histogram::<u64>::new(3).unwrap());
    let mut hist_node_to_order_ms = Histogram::<u64>::new_with_bounds(1, 300_000, 3)
        .unwrap_or_else(|_| Histogram::<u64>::new(3).unwrap());
    let mut hist_feed_lead_ms = Histogram::<u64>::new_with_bounds(1, 300_000, 3)
        .unwrap_or_else(|_| Histogram::<u64>::new(3).unwrap());

    // Item 2: top-20 slowest signals (by recv→order, or recv→gate for non-order)
    // (block, log_index, recv_ns, gate_ns, order_ns, breakdown, outcome)
    struct SlowSignal {
        block: u64,
        log_index: u64,
        pool_cheap: String,
        pool_expensive: String,
        outcome: String,
        recv_ns: u64,
        total_us: u64,
        phase_judge_us: u64,
        phase_window_us: u64,
        phase_prescreen_us: u64,
        phase_post_us: u64,
    }
    let mut top_slow: Vec<SlowSignal> = Vec::with_capacity(21);

    // Item 3: order accounting counters
    let mut decisions_jsonl_order_count: u64 = 0; // orders in decisions.jsonl (gate_outcome == "order" with order field)
    let mut orders_emitted_count: u64 = 0;        // same as local2_orders_emitted
    let mut orders_that_would_be_emitted: u64 = 0; // orders not suppressed by dedup

    // Setup signal handlers
    let stop_flag = Arc::new(AtomicBool::new(false));
    let stop_flag_clone = stop_flag.clone();
    ctrlc::set_handler(move || {
        stop_flag_clone.store(true, Ordering::SeqCst);
        eprintln!("\n[rh-engine shadow] Shutdown signal received, flushing output...");
    })
    .expect("Error setting signal handler");

    let (tx, rx) = crossbeam_channel::bounded::<HotpathEvent>(65536);
    let counters = LiveCounters::default();

    // ── Item 1: Start feed ingest thread if --feed-url is provided ─────
    let feed_handle = if let Some(ref feed_url) = args.feed_url {
        println!("[rh-engine shadow] Starting feed ingest from {}...", feed_url);
        let feed_counters = counters.clone();
        let feed_stop = stop_flag.clone();
        let feed_tx = tx.clone(); // feed events also go into main channel

        // Adapter: feed thread sends FeedMsg events AND seq→recv_ns pairs
        let feed_url_c = feed_url.clone();
        let feed_seq_tx_c = feed_seq_tx.clone();
        let feed_stop_c = feed_stop.clone();
        let feed_tx_c = feed_tx.clone();
        let feed_counters_c = feed_counters.clone();

        // We spawn a wrapper thread that runs run_feed_ingest internally
        // but also drains FeedMsg events from the shared channel to extract seq timings.
        // To avoid duplication, we use a secondary channel from feed_ingest → this wrapper.
        let (inner_feed_tx, inner_feed_rx) =
            crossbeam_channel::bounded::<HotpathEvent>(65536);

        // Actual feed ingest thread
        let feed_config = FeedIngestConfig {
            feed_url: feed_url_c,
            feed_core: None,
            tx: inner_feed_tx,
            stop_flag: feed_stop_c,
            counters: feed_counters_c,
            health: None,
            extra_root_certs: vec![],
        };
        let inner_handle = std::thread::Builder::new()
            .name("feed_ingest".to_string())
            .spawn(move || run_feed_ingest(feed_config))?;

        // Proxy thread: relay events from feed_ingest to main channel,
        // and extract seq→recv_ns for timing.
        let stop_proxy = stop_flag.clone();
        let proxy_handle = std::thread::Builder::new()
            .name("feed_proxy".to_string())
            .spawn(move || {
                while !stop_proxy.load(Ordering::Relaxed) {
                    match inner_feed_rx.recv_timeout(Duration::from_millis(50)) {
                        Ok(ev) => {
                            // Extract seq timing before forwarding
                            if let HotpathEvent::FeedMsg(ref msg) = ev {
                                // Non-blocking handoff: if full, skip (hot thread never blocks)
                                let _ = feed_seq_tx_c.try_send((msg.seq, msg.recv_ns));
                            }
                            // Forward all events to main channel (for stats etc)
                            let _ = feed_tx_c.try_send(ev);
                        }
                        Err(crossbeam_channel::RecvTimeoutError::Disconnected) => break,
                        Err(crossbeam_channel::RecvTimeoutError::Timeout) => {}
                    }
                }
                // Drain remaining
                while let Ok(ev) = inner_feed_rx.try_recv() {
                    if let HotpathEvent::FeedMsg(ref msg) = ev {
                        let _ = feed_seq_tx_c.try_send((msg.seq, msg.recv_ns));
                    }
                    let _ = feed_tx_c.try_send(ev);
                }
                let _ = inner_handle.join();
            })?;
        Some(proxy_handle)
    } else {
        None
    };

    // ── Node ingest thread ─────────────────────────────────────────────
    let node_config = NodeIngestConfig {
        node_ws: args.node_ws.clone(),
        addresses: addresses_vec,
        node_core: None,
        tx,
        stop_flag: stop_flag.clone(),
        counters: counters.clone(),
        health: None,
        full_logs: true,
    };

    println!(
        "[rh-engine shadow] Starting node ingest from {}...",
        args.node_ws
    );
    let node_handle = std::thread::Builder::new()
        .name("node_ingest".to_string())
        .spawn(move || run_node_ingest(node_config))?;

    let start_time = Instant::now();
    let target_duration = args.duration_s.map(Duration::from_secs);

    // Helper: drain feed_seq_rx into feed_seq_arrival map (lock-free: only hot thread reads)
    let drain_feed_seq = |feed_seq_arrival: &Arc<Mutex<HashMap<u64, u64>>>| {
        // Drain all pending (seq, recv_ns) pairs. The feed proxy uses try_send so
        // this channel never blocks.
        while let Ok((seq, recv_ns)) = feed_seq_rx.try_recv() {
            if let Ok(mut map) = feed_seq_arrival.try_lock() {
                map.entry(seq).or_insert(recv_ns);
                // Prune old entries
                if map.len() > 8192 {
                    let min_keep = seq.saturating_sub(4096);
                    map.retain(|&k, _| k >= min_keep);
                }
            }
        }
    };

    // Main hot-path loop
    'main_loop: while !stop_flag.load(Ordering::Relaxed) {
        if let Some(target) = target_duration {
            if start_time.elapsed() >= target {
                println!(
                    "[rh-engine shadow] Target duration reached ({} s), stopping...",
                    target.as_secs()
                );
                break;
            }
        }

        // Drain feed seq timings each iteration (non-blocking)
        drain_feed_seq(&feed_seq_arrival);

        match rx.recv_timeout(Duration::from_millis(10)) {
            Ok(event) => match event {
                HotpathEvent::NodeFullLog(log) => {
                    let now_wall = SystemTime::now()
                        .duration_since(SystemTime::UNIX_EPOCH)
                        .map(|d| d.as_secs_f64())
                        .unwrap_or(0.0);

                    corpus_writer.write_log_with_wall(&log, Some(now_wall))?;

                    let raw = node_full_log_to_raw_log_with_wall(&log, Some(now_wall));
                    if let Ok(decoded) = raw.decode() {
                        let blk = decoded.block;
                        let idx = decoded.log_index;
                        let t_log_enter = rh_hotpath::clock::mono_ns();
                        let outcome = pl.handle_log(&decoded);
                        let pipeline_done_ns = rh_hotpath::clock::mono_ns();

                        let recv_to_parsed_us = log.parsed_ns.saturating_sub(log.recv_ns) / 1000;
                        let parsed_to_pipeline_us =
                            pipeline_done_ns.saturating_sub(log.parsed_ns) / 1000;
                        let _ = hist_recv_to_parsed.record(recv_to_parsed_us.max(1));
                        let _ = hist_parsed_to_pipeline.record(parsed_to_pipeline_us.max(1));
                        let _ = t_log_enter; // used only for context

                        // Item 1: look up feed frame arrival for this block (seq ≈ block number)
                        // The feed uses sequence numbers that correspond to L2 blocks.
                        let feed_frame_arrival_ns: Option<u64> = {
                            if args.feed_url.is_some() {
                                if let Ok(map) = feed_seq_arrival.try_lock() {
                                    map.get(&blk).copied()
                                } else {
                                    None
                                }
                            } else {
                                None
                            }
                        };

                        let (applied, skip_reason, signals_out) = match outcome {
                            LogOutcome::Applied { signals, .. } => {
                                let mut mapped = Vec::with_capacity(signals.len());
                                for s in signals {
                                    let gate_ns = s.gate_decision_ns.unwrap_or(pipeline_done_ns);
                                    let recv_to_gate_us =
                                        gate_ns.saturating_sub(log.recv_ns) / 1000;
                                    let _ = hist_recv_to_gate.record(recv_to_gate_us.max(1));

                                    // Item 2: per-phase breakdown
                                    let judge_us = s.t_after_judge_gates
                                        .map(|t| t.saturating_sub(log.parsed_ns) / 1000)
                                        .unwrap_or(0);
                                    let window_us = match (s.t_after_judge_gates, s.t_after_window_lookup) {
                                        (Some(a), Some(b)) => b.saturating_sub(a) / 1000,
                                        _ => 0,
                                    };
                                    let prescreen_us = match (s.t_after_window_lookup, s.t_after_prescreen) {
                                        (Some(a), Some(b)) => b.saturating_sub(a) / 1000,
                                        _ => 0,
                                    };
                                    let post_us = match (s.t_after_prescreen, s.t_after_post_gates) {
                                        (Some(a), Some(b)) => b.saturating_sub(a) / 1000,
                                        _ => 0,
                                    };
                                    if judge_us > 0 { let _ = hist_phase_judge_us.record(judge_us.max(1)); }
                                    if window_us > 0 { let _ = hist_phase_window_us.record(window_us.max(1)); }
                                    if prescreen_us > 0 { let _ = hist_phase_prescreen_us.record(prescreen_us.max(1)); }
                                    if post_us > 0 { let _ = hist_phase_post_us.record(post_us.max(1)); }

                                    // Top-20 slowest
                                    let total_us = recv_to_gate_us;
                                    if top_slow.len() < 20
                                        || top_slow.iter().any(|ss| ss.total_us < total_us)
                                    {
                                        if top_slow.len() >= 20 {
                                            if let Some(min_pos) = top_slow.iter().position(|ss| {
                                                ss.total_us == top_slow.iter().map(|x| x.total_us).min().unwrap_or(0)
                                            }) {
                                                top_slow.remove(min_pos);
                                            }
                                        }
                                        top_slow.push(SlowSignal {
                                            block: blk,
                                            log_index: idx,
                                            pool_cheap: s.signal.pool_cheap.to_hex(),
                                            pool_expensive: s.signal.pool_expensive.to_hex(),
                                            outcome: s.gate_outcome.clone(),
                                            recv_ns: log.recv_ns,
                                            total_us,
                                            phase_judge_us: judge_us,
                                            phase_window_us: window_us,
                                            phase_prescreen_us: prescreen_us,
                                            phase_post_us: post_us,
                                        });
                                    }

                                    // Item 3 + 1: order accounting
                                    if s.order.is_some() {
                                        let order_ns = s.order_built_ns.unwrap_or(pipeline_done_ns);
                                        let recv_to_order_us =
                                            order_ns.saturating_sub(log.recv_ns) / 1000;
                                        let _ = hist_recv_to_order.record(recv_to_order_us.max(1));

                                        // Item 3: unified counter (decisions.jsonl order count)
                                        decisions_jsonl_order_count += 1;
                                        // would-be-emitted: order that passes dedup
                                        if !s.would_be_dedup {
                                            orders_that_would_be_emitted += 1;
                                        }

                                        // Item 1: feed-triggered timing per order
                                        if let Some(feed_arr) = feed_frame_arrival_ns {
                                            let feed_to_order_ns = order_ns.saturating_sub(feed_arr);
                                            let node_to_order_ns = order_ns.saturating_sub(log.recv_ns);
                                            let feed_lead_ns = log.recv_ns.saturating_sub(feed_arr);

                                            let feed_to_order_ms_rounded = (feed_to_order_ns / 1_000_000).max(1);
                                            let node_to_order_ms_rounded = (node_to_order_ns / 1_000_000).max(1);
                                            let feed_lead_ms_rounded = (feed_lead_ns / 1_000_000).max(1);

                                            let _ = hist_feed_to_order_ms.record(feed_to_order_ms_rounded);
                                            let _ = hist_node_to_order_ms.record(node_to_order_ms_rounded);
                                            let _ = hist_feed_lead_ms.record(feed_lead_ms_rounded);

                                            // Item 4: sanity flags
                                            let gross_usd = s.estimate.as_ref()
                                                .and_then(|e| e.get("expected_gross_profit_usd"))
                                                .and_then(|v| v.as_f64())
                                                .unwrap_or(0.0);
                                            let notional_usd = s.estimate.as_ref()
                                                .and_then(|e| e.get("amount_in"))
                                                .and_then(|v| v.as_f64())
                                                .map(|a| a / 1e6) // assuming USDC/USDG 6 decimals — rough
                                                .unwrap_or(0.0);
                                            let gross_over_notional = if notional_usd > 0.0 {
                                                gross_usd / notional_usd
                                            } else {
                                                0.0
                                            };
                                            let flag_high_gross = gross_over_notional > 0.05;
                                            let flag_low_swaps = false; // pool swap count not tracked per-run

                                            // Write to orders_timing.jsonl
                                            let row = json!({
                                                "block": blk,
                                                "log_index": idx,
                                                "pool_cheap": s.signal.pool_cheap.to_hex(),
                                                "pool_expensive": s.signal.pool_expensive.to_hex(),
                                                "feed_frame_arrival_ns": feed_arr,
                                                "node_recv_ns": log.recv_ns,
                                                "order_built_ns": order_ns,
                                                "feed_to_order_ms": feed_to_order_ns as f64 / 1_000_000.0,
                                                "node_to_order_ms": node_to_order_ns as f64 / 1_000_000.0,
                                                "feed_lead_ms": feed_lead_ns as i64 as f64 / 1_000_000.0,
                                                "phase_judge_us": judge_us,
                                                "phase_window_lookup_us": window_us,
                                                "phase_prescreen_us": prescreen_us,
                                                "phase_post_gates_us": post_us,
                                                "would_be_dedup": s.would_be_dedup,
                                                "SANITY_high_gross_over_notional": flag_high_gross,
                                                "gross_usd": gross_usd,
                                                "notional_usd": notional_usd,
                                                "gross_over_notional": gross_over_notional,
                                                "SANITY_low_swaps": flag_low_swaps,
                                            });
                                            let row_str = serde_json::to_string(&row)?;
                                            orders_timing_writer.write_all(row_str.as_bytes())?;
                                            orders_timing_writer.write_all(b"\n")?;
                                        } else if args.feed_url.is_none() {
                                            // Write reduced row even without feed timing
                                            let gross_usd = s.estimate.as_ref()
                                                .and_then(|e| e.get("expected_gross_profit_usd"))
                                                .and_then(|v| v.as_f64())
                                                .unwrap_or(0.0);
                                            let notional_usd = s.estimate.as_ref()
                                                .and_then(|e| e.get("amount_in"))
                                                .and_then(|v| v.as_f64())
                                                .map(|a| a / 1e6)
                                                .unwrap_or(0.0);
                                            let gross_over_notional = if notional_usd > 0.0 {
                                                gross_usd / notional_usd
                                            } else {
                                                0.0
                                            };
                                            let row = json!({
                                                "block": blk,
                                                "log_index": idx,
                                                "pool_cheap": s.signal.pool_cheap.to_hex(),
                                                "pool_expensive": s.signal.pool_expensive.to_hex(),
                                                "node_recv_ns": log.recv_ns,
                                                "order_built_ns": order_ns,
                                                "node_to_order_ms": (order_ns.saturating_sub(log.recv_ns)) as f64 / 1_000_000.0,
                                                "phase_judge_us": judge_us,
                                                "phase_window_lookup_us": window_us,
                                                "phase_prescreen_us": prescreen_us,
                                                "phase_post_gates_us": post_us,
                                                "would_be_dedup": s.would_be_dedup,
                                                "SANITY_high_gross_over_notional": gross_over_notional > 0.05,
                                                "gross_usd": gross_usd,
                                                "notional_usd": notional_usd,
                                                "gross_over_notional": gross_over_notional,
                                                "SANITY_low_swaps": false,
                                            });
                                            let row_str = serde_json::to_string(&row)?;
                                            orders_timing_writer.write_all(row_str.as_bytes())?;
                                            orders_timing_writer.write_all(b"\n")?;
                                        }
                                    }

                                    mapped.push(DecisionSignalJson {
                                        pool_cheap: s.signal.pool_cheap.to_hex(),
                                        pool_expensive: s.signal.pool_expensive.to_hex(),
                                        gate_outcome: s.gate_outcome,
                                        estimate: s.estimate,
                                        order: s.order,
                                    });
                                }
                                (true, None, mapped)
                            }
                            LogOutcome::NotApplied { reason } => {
                                (false, Some(reason.to_string()), Vec::new())
                            }
                            LogOutcome::FeeAdjustment => (true, None, Vec::new()),
                            LogOutcome::Liquidity => (true, None, Vec::new()),
                        };

                        let applied_jobs = pl.take_applied_jobs();
                        let dec = DecisionLogJson {
                            block: blk,
                            log_index: idx,
                            recv_ns: log.recv_ns,
                            applied,
                            skip_reason,
                            signals: signals_out,
                            applied_jobs,
                        };
                        let line = serde_json::to_string(&dec)?;
                        decisions_writer.write_all(line.as_bytes())?;
                        decisions_writer.write_all(b"\n")?;
                    }
                }
                HotpathEvent::NodeHead0(head) => {
                    pl.feed_head = Some(head.block);
                    pl.pump_bootstrap_results();
                }
                HotpathEvent::FeedMsg(msg) => {
                    // Already extracted seq→recv_ns via feed_seq_tx above; update feed_head
                    pl.feed_head = Some(msg.seq);
                }
                _ => {}
            },
            Err(crossbeam_channel::RecvTimeoutError::Timeout) => {
                pl.pump_bootstrap_results();
            }
            Err(crossbeam_channel::RecvTimeoutError::Disconnected) => break 'main_loop,
        }
    }

    // Stop threads and drain remaining events
    stop_flag.store(true, Ordering::SeqCst);
    let _ = node_handle.join();
    if let Some(h) = feed_handle {
        let _ = h.join();
    }

    // Drain remaining node events
    while let Ok(event) = rx.try_recv() {
        if let HotpathEvent::NodeFullLog(log) = event {
            let now_wall = SystemTime::now()
                .duration_since(SystemTime::UNIX_EPOCH)
                .map(|d| d.as_secs_f64())
                .unwrap_or(0.0);

            corpus_writer.write_log_with_wall(&log, Some(now_wall))?;

            let raw = node_full_log_to_raw_log_with_wall(&log, Some(now_wall));
            if let Ok(decoded) = raw.decode() {
                let blk = decoded.block;
                let idx = decoded.log_index;
                let outcome = pl.handle_log(&decoded);
                let pipeline_done_ns = rh_hotpath::clock::mono_ns();

                let recv_to_parsed_us = log.parsed_ns.saturating_sub(log.recv_ns) / 1000;
                let parsed_to_pipeline_us = pipeline_done_ns.saturating_sub(log.parsed_ns) / 1000;
                let _ = hist_recv_to_parsed.record(recv_to_parsed_us.max(1));
                let _ = hist_parsed_to_pipeline.record(parsed_to_pipeline_us.max(1));

                let (applied, skip_reason, signals_out) = match outcome {
                    LogOutcome::Applied { signals, .. } => {
                        let mut mapped = Vec::with_capacity(signals.len());
                        for s in signals {
                            let gate_ns = s.gate_decision_ns.unwrap_or(pipeline_done_ns);
                            let recv_to_gate_us = gate_ns.saturating_sub(log.recv_ns) / 1000;
                            let _ = hist_recv_to_gate.record(recv_to_gate_us.max(1));
                            if s.order.is_some() {
                                let order_ns = s.order_built_ns.unwrap_or(pipeline_done_ns);
                                let recv_to_order_us = order_ns.saturating_sub(log.recv_ns) / 1000;
                                let _ = hist_recv_to_order.record(recv_to_order_us.max(1));
                                decisions_jsonl_order_count += 1;
                                if !s.would_be_dedup {
                                    orders_that_would_be_emitted += 1;
                                }
                            }
                            mapped.push(DecisionSignalJson {
                                pool_cheap: s.signal.pool_cheap.to_hex(),
                                pool_expensive: s.signal.pool_expensive.to_hex(),
                                gate_outcome: s.gate_outcome,
                                estimate: s.estimate,
                                order: s.order,
                            });
                        }
                        (true, None, mapped)
                    }
                    LogOutcome::NotApplied { reason } => {
                        (false, Some(reason.to_string()), Vec::new())
                    }
                    LogOutcome::FeeAdjustment => (true, None, Vec::new()),
                    LogOutcome::Liquidity => (true, None, Vec::new()),
                };

                let applied_jobs = pl.take_applied_jobs();
                let dec = DecisionLogJson {
                    block: blk,
                    log_index: idx,
                    recv_ns: log.recv_ns,
                    applied,
                    skip_reason,
                    signals: signals_out,
                    applied_jobs,
                };
                let line = serde_json::to_string(&dec)?;
                decisions_writer.write_all(line.as_bytes())?;
                decisions_writer.write_all(b"\n")?;
            }
        }
    }

    orders_timing_writer.flush()?;
    decisions_writer.flush()?;
    let total_logs = corpus_writer.finish()?;

    // Finish tape recorder and collect part sizes
    let (tape_recs, tape_parts_list) = Arc::try_unwrap(rotating_recorder)
        .map_err(|_| anyhow::anyhow!("RotatingTapeRecorder still has multiple owners"))?
        .finish()?;

    let rpc_metrics = worker_pool.shutdown();

    // Hot thread RPC count must be 0 in live mode
    let hot_thread_rpc_count = pl.hot_thread_rpc_calls;
    assert_eq!(
        hot_thread_rpc_count, 0,
        "CRITICAL: Hot thread issued {} RPC calls in live mode! Expected 0.",
        hot_thread_rpc_count
    );

    // Item 3: sync local2_orders_emitted from scheduler_stats
    orders_emitted_count = pl.scheduler_stats.local2_orders_emitted;

    // Item 3: report discrepancy (never hide it)
    let order_discrepancy = decisions_jsonl_order_count as i64 - orders_emitted_count as i64;
    println!(
        "[rh-engine shadow] Order accounting: decisions.jsonl order signals={}, local2_orders_emitted={}, diff={} ({})",
        decisions_jsonl_order_count,
        orders_emitted_count,
        order_discrepancy,
        if order_discrepancy == 0 { "MATCH" } else { "MISMATCH — see metrics.json order_accounting" }
    );

    // Build metrics.json
    let metrics_path = args.out_dir.join("metrics.json");
    let mut metrics_file = File::create(&metrics_path)?;

    let rpc_json = if let Some(rm) = rpc_metrics {
        let mut methods_json = json!({});
        for (m, metric) in &rm.method_metrics {
            methods_json[m] = json!({
                "calls": metric.calls,
                "errors": metric.errors,
                "p50_us": metric.latency_hist.value_at_quantile(0.50),
                "p90_us": metric.latency_hist.value_at_quantile(0.90),
                "p99_us": metric.latency_hist.value_at_quantile(0.99),
                "max_us": metric.latency_hist.max(),
            });
        }
        json!({
            "total_calls": rm.total_calls,
            "total_errors": rm.total_errors,
            "bytes_sent": rm.bytes_sent,
            "bytes_recv": rm.bytes_recv,
            "reconnects": rm.reconnects,
            "methods": methods_json,
        })
    } else {
        json!(null)
    };

    // Item 5: tape size report
    let tape_size_info: Vec<serde_json::Value> = tape_parts_list
        .iter()
        .map(|p| {
            let size_bytes = std::fs::metadata(p)
                .map(|m| m.len())
                .unwrap_or(0);
            json!({
                "path": p.display().to_string(),
                "size_bytes": size_bytes,
                "size_mb": size_bytes as f64 / (1024.0 * 1024.0),
            })
        })
        .collect();

    let total_tape_bytes: u64 = tape_parts_list
        .iter()
        .map(|p| std::fs::metadata(p).map(|m| m.len()).unwrap_or(0))
        .sum();

    // Item 2: top-20 slowest signals
    top_slow.sort_by(|a, b| b.total_us.cmp(&a.total_us));
    let top_slow_json: Vec<serde_json::Value> = top_slow
        .iter()
        .map(|s| {
            json!({
                "block": s.block,
                "log_index": s.log_index,
                "pool_cheap": s.pool_cheap,
                "pool_expensive": s.pool_expensive,
                "outcome": s.outcome,
                "recv_to_gate_us": s.total_us,
                "phase_judge_us": s.phase_judge_us,
                "phase_window_lookup_us": s.phase_window_us,
                "phase_prescreen_us": s.phase_prescreen_us,
                "phase_post_gates_us": s.phase_post_us,
            })
        })
        .collect();

    // Item 1: feed timing summary
    let feed_timing_json = if args.feed_url.is_some() {
        let n_feed_to_order = hist_feed_to_order_ms.len();
        if n_feed_to_order >= 3 {
            json!({
                "status": if n_feed_to_order < 30 { "DEGENERATE" } else { "OK" },
                "n": n_feed_to_order,
                "feed_frame_to_order_ms": {
                    "p50": hist_feed_to_order_ms.value_at_quantile(0.50),
                    "p90": hist_feed_to_order_ms.value_at_quantile(0.90),
                    "p99": hist_feed_to_order_ms.value_at_quantile(0.99),
                    "max": hist_feed_to_order_ms.max(),
                },
                "node_recv_to_order_ms": {
                    "p50": hist_node_to_order_ms.value_at_quantile(0.50),
                    "p90": hist_node_to_order_ms.value_at_quantile(0.90),
                    "p99": hist_node_to_order_ms.value_at_quantile(0.99),
                    "max": hist_node_to_order_ms.max(),
                },
                "feed_lead_ms": {
                    "p50": hist_feed_lead_ms.value_at_quantile(0.50),
                    "p90": hist_feed_lead_ms.value_at_quantile(0.90),
                    "p99": hist_feed_lead_ms.value_at_quantile(0.99),
                    "max": hist_feed_lead_ms.max(),
                },
            })
        } else {
            json!({ "status": "DEGENERATE", "n": n_feed_to_order, "reason": "fewer than 3 orders with feed timing" })
        }
    } else {
        json!({ "status": "NO_FEED_URL", "note": "pass --feed-url to enable feed-triggered timing" })
    };

    let summary = json!({
        "duration_s": start_time.elapsed().as_secs_f64(),
        "total_logs_captured": total_logs,
        "tape_records_written": tape_recs,
        "tape_rotation": {
            "max_mb_per_part": args.tape_max_mb,
            "parts": tape_size_info,
            "total_bytes": total_tape_bytes,
            "total_mb": total_tape_bytes as f64 / (1024.0 * 1024.0),
        },
        "hot_thread_rpc_count": hot_thread_rpc_count,
        "bootstrap_job_counts": pl.scheduler_stats,
        // Item 3: order accounting
        "order_accounting": {
            "decisions_jsonl_order_signals": decisions_jsonl_order_count,
            "local2_orders_emitted": orders_emitted_count,
            "discrepancy": order_discrepancy,
            "discrepancy_explanation": "decisions.jsonl counts signals with gate_outcome=='order' AND order!=null; local2_orders_emitted counts the pipeline's internal emit gate (both derive from the same event: the moment build_shadow_order returns). Any non-zero discrepancy must be investigated.",
            "orders_that_would_be_emitted": orders_that_would_be_emitted,
            "orders_suppressed_by_dedup": decisions_jsonl_order_count.saturating_sub(orders_that_would_be_emitted),
        },
        // Item 2: gate breakdown histograms
        "gate_breakdown_us": {
            "judge_and_pre_gates": summarize_distribution(&hist_phase_judge_us),
            "window_lookup_local_state": summarize_distribution(&hist_phase_window_us),
            "local_prescreen_estimate": summarize_distribution(&hist_phase_prescreen_us),
            "post_gates_and_order_build": summarize_distribution(&hist_phase_post_us),
            "top_20_slowest_signals": top_slow_json,
        },
        // Item 1: feed-triggered timing
        "feed_timing": feed_timing_json,
        "T_int_distributions": {
            "recv_to_parsed_us": summarize_distribution(&hist_recv_to_parsed),
            "parsed_to_pipeline_done_us": summarize_distribution(&hist_parsed_to_pipeline),
            "recv_to_gate_decision_us": summarize_distribution(&hist_recv_to_gate),
            "recv_to_order_built_us": summarize_distribution(&hist_recv_to_order),
        },
        "rpc": rpc_json,
    });

    serde_json::to_writer_pretty(&mut metrics_file, &summary)?;
    metrics_file.write_all(b"\n")?;
    println!("[rh-engine shadow] Metrics written to {}", metrics_path.display());
    println!(
        "[rh-engine shadow] Completed: logs={}, tape_records={}, hot_rpc={}, tape_parts={}",
        total_logs, tape_recs, hot_thread_rpc_count, tape_parts_list.len()
    );
    println!(
        "[rh-engine shadow] orders_timing.jsonl written to {}",
        orders_timing_path.display()
    );

    Ok(())
}
fn run_check_determinism(args: CheckDeterminismArgs) -> anyhow::Result<()> {
    let cfg = rh_replay::config::Config {
        corpus: args.corpus,
        oracle: None,
        watchlist: args.watchlist,
        out: args.out,
        min_pool_usd_volume: args.min_pool_usd_volume,
        max_mismatches: 200,
        tape: args.tape,
        decisions: Some(args.decisions),
        tax_cache: args.tax_cache,
        pair_persistence: args.pair_persistence,
        max_pair_close_le1_frac: args.max_pair_close_le1_frac,
        pair_persist_unknown: args.pair_persist_unknown,
        min_pair_persist_p50_blocks: args.min_pair_persist_p50_blocks,
        min_net_profit_usd: args.min_net_profit_usd,
        min_effective_excess_bps: args.min_effective_excess_bps,
        effective_fee_hurdle: args.effective_fee_hurdle,
        skip_hooked_signals: args.skip_hooked_signals,
        max_quote_lag_blocks: args.max_quote_lag_blocks,
        market_refs_interval: args.market_refs_interval,
        bootstrap_concurrency: args.bootstrap_concurrency,
        dump_orders: None,
        eth_price_usd: args.eth_price_usd,
        base_fee_gwei: args.base_fee_gwei,
        clock: args.clock,
    };

    let stats = rh_replay::replay::run_check_decisions(&cfg)
        .map_err(|e| anyhow::anyhow!(e))?;

    println!(
        "[CheckDeterminism] Successfully verified exact reproduction: {} logs, {} signals, 0 tape miss",
        stats.logs_matched, stats.signals_matched
    );
    Ok(())
}

