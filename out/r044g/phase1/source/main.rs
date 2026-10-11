use clap::{Args, Parser, Subcommand};
use hdrhistogram::Histogram;
use rh_engine::corpus_writer::CorpusWriter;
use rh_engine::live_rpc::{LiveRpc, LiveRpcConfig};
use rh_engine::recording_rpc::{RecordingRpc, SharedTapeRecorder};
use rh_engine::shadow_instr::{
    disk_report, handle_node_log, recount_decisions, spawn_feed_arrivals, LatHists, ShadowInstr,
};
use rh_engine::timing::SanityParams;
use rh_engine::worker_pool::RpcWorkerPool;
use rh_hotpath::event::HotpathEvent;
use rh_hotpath::node::{run_node_ingest, NodeIngestConfig};
use rh_hotpath::stats::LiveCounters;
use rh_replay::clock::ClockMode;
use rh_replay::loader::load_watchlist;
use rh_replay::pipeline::Pipeline;
use rh_replay::replay::V4_POOL_MANAGER_ADDRESS;
use rh_replay::rpc::RpcClient;
use rh_replay::types::{format_address, PairPersistenceTable, PoolId, TaxCache};
use serde_json::json;
use std::collections::HashSet;
use std::fs::{self, File};
use std::io::Write;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use std::time::{Duration, Instant, SystemTime};

use rh_engine::runner::{run_engine, RunArgs};

#[derive(Parser, Debug)]
#[command(
    name = "rh-engine",
    version,
    about = "Rust engine capture and live RPC ingest (P3-C3a/P3-C3b/P3-C3c)"
)]
pub struct Cli {
    #[command(subcommand)]
    pub command: Commands,
}

#[derive(Subcommand, Debug)]
pub enum Commands {
    /// Run live replay pipeline and connect to send chain (P3-C3c)
    Run(Box<RunArgs>),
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

    /// Orders built per log: best1 or all (rh-engine shadow/run default: best1)
    #[arg(long, value_enum, default_value = "best1", help = "Orders built per log: best1 or all (rh-engine shadow/run default: best1)")]
    pub orders_per_log: rh_replay::config::OrdersPerLog,

    /// Feed WebSocket URL (e.g. ws://127.0.0.1:9642). Starts feed ingest in its own thread
    /// and records per-block feed-frame arrival times for orders_timing.jsonl.
    #[arg(long)]
    pub feed_url: Option<String>,

    /// block = feed sequence number + this offset (feed seq is assumed equal to the L2 block).
    #[arg(long, default_value_t = 0, allow_hyphen_values = true)]
    pub feed_seq_offset: i64,

    /// Rotate the tape into parts of at most this many MiB of uncompressed JSONL
    /// (tape.0.jsonl.gz, tape.1.jsonl.gz, ...). 0 = single tape.jsonl.gz.
    #[arg(long, default_value_t = 0)]
    pub tape_max_mb: u64,

    /// Report-only sanity flag: expected gross profit / flash-loan notional above this.
    #[arg(long, default_value_t = 0.05)]
    pub sanity_max_gross_frac: f64,

    /// Report-only sanity flag: either pool of an order has fewer applied logs than this in the run.
    #[arg(long, default_value_t = 5)]
    pub sanity_min_swaps: u32,

    /// Enable 3-leg triangular arbitrage evaluation
    #[arg(long, default_value_t = false)]
    pub enable_tri: bool,

    /// Maximum cycles per touched pool (default 12)
    #[arg(long, default_value_t = 12)]
    pub tri_max_cycles: usize,

    /// Maximum tri decisions per block (default 50)
    #[arg(long, default_value_t = 50)]
    pub tri_max_records_per_block: usize,

    /// Time budget per block in microseconds (default 2000 = 2ms)
    #[arg(long, default_value_t = 2000)]
    pub tri_budget_us: u64,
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
    #[arg(long, default_value_t = 1000.0)]
    pub min_pool_usd_volume: f64,

    /// Max pair close fraction
    #[arg(long, default_value_t = 0.10)]
    pub max_pair_close_le1_frac: f64,

    /// Pair persist unknown
    #[arg(long, default_value = "allow")]
    pub pair_persist_unknown: String,

    /// Min pair persist p50 blocks
    #[arg(long, default_value_t = 0.0)]
    pub min_pair_persist_p50_blocks: f64,

    /// Min net profit USD
    #[arg(long, default_value_t = 0.03)]
    pub min_net_profit_usd: f64,

    /// Min effective excess bps
    #[arg(long, default_value_t = 3.0)]
    pub min_effective_excess_bps: f64,

    /// Effective fee hurdle
    #[arg(long, default_value = "on")]
    pub effective_fee_hurdle: String,

    /// Skip hooked signals
    #[arg(long, default_value_t = true)]
    pub skip_hooked_signals: bool,

    /// Max quote lag blocks
    #[arg(long, default_value_t = 2)]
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

    /// Explicit path to run_config.json (default: look in corpus parent dir, then --out)
    #[arg(long)]
    pub run_config: Option<PathBuf>,

    /// Stop replaying after this many logs (0 = no limit); useful for bisecting divergences
    #[arg(long, default_value_t = 0)]
    pub stop_after_log: u64,

    /// Dump full pipeline state snapshot to <out>/state_at_log_N.json at this log index
    #[arg(long, default_value_t = u64::MAX)]
    pub dump_state_at_log: u64,

    /// Maximum allowed tape lookup fallback rate before determinism check fails (default 0.0)
    #[arg(long, default_value_t = 0.0)]
    pub max_tape_fallback_rate: f64,
    /// Orders built per log: best1 or all (default: whatever recording used in run_config.json, else best1)
    #[arg(long, value_enum, help = "Orders built per log: best1 or all (default: whatever recording used in run_config.json, else best1)")]
    pub orders_per_log: Option<rh_replay::config::OrdersPerLog>,

    /// Evaluation timing mode. Legacy is the default; block-final runs the offline subset driver.
    #[arg(long, value_enum)]
    pub quote_mode: Option<rh_replay::config::QuoteMode>,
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
    rh_ctl::build_info::handle_build_info_flag(
        "rh-engine",
        env!("CARGO_PKG_VERSION"),
        env!("RH_BUILD_PROFILE"),
        env!("RH_BUILD_OPT_LEVEL"),
        rh_submit::TEST_BYPASSES_COMPILED,
        &[
            #[cfg(feature = "test-mock")]
            "test-mock",
            #[cfg(feature = "live")]
            "live",
        ],
    );

    let cli = Cli::parse();
    match cli.command {
        Commands::Run(args) => {
            let stop_flag = Arc::new(AtomicBool::new(false));
            let stop_flag_clone = stop_flag.clone();
            ctrlc::set_handler(move || {
                stop_flag_clone.store(true, Ordering::SeqCst);
                eprintln!("\n[rh-engine run] Shutdown signal received, exiting gracefully...");
            })
            .expect("Error setting signal handler");
            let summary = match run_engine(*args, stop_flag) {
                Ok(summary) => summary,
                Err(err) if err.to_string() == "ENGINE_STOP_SIGTERM" => {
                    eprintln!("[rh-engine run] SIGTERM shutdown completed after journal/outcome drain");
                    std::process::exit(143);
                }
                Err(err) => return Err(err),
            };
            println!(
                "[rh-engine run] Run completed successfully:\n{}",
                serde_json::to_string_pretty(&summary)?
            );
            Ok(())
        }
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
        canonical_head_subscription: false,
        canonical_head_proofs: None,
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
        "refused_in_flight": 0,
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
    #[cfg(not(feature = "tri3"))]
    if args.enable_tri {
        anyhow::bail!("--enable-tri requires cargo feature 'tri3'");
    }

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

    // Setup tape recorder (single file, or rotating parts when --tape-max-mb > 0)
    let tape_recorder = if args.tape_max_mb > 0 {
        SharedTapeRecorder::rotating(&args.out_dir, "tape", args.tape_max_mb)?
    } else {
        SharedTapeRecorder::from_path(args.out_dir.join("tape.jsonl.gz"))?
    };

    // Spawn worker pool (4 background threads)
    println!(
        "[rh-engine shadow] Spawning {} background worker threads...",
        args.num_workers
    );
    let worker_pool = RpcWorkerPool::spawn_live(
        args.num_workers,
        rpc_cfg,
        Some(tape_recorder.clone()),
    )?;

    // Setup pipeline in Live mode
    let replay_cfg = rh_replay::config::Config {
        quote_mode: rh_replay::config::QuoteMode::Legacy,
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
        stop_after_log: None,
        dump_state_at_log: None,
        max_tape_fallback_rate: 0.0,
        orders_per_log: args.orders_per_log,
        check_subset_all: None,
        check_subset_best1: None,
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
    let mut corpus_writer = CorpusWriter::from_path_with_startup(
        &corpus_path,
        Some(&args.rpc_url),
        Some(head_block),
        Some(pl.now_ns),
    )?;

    let decisions_path = args.out_dir.join("decisions.jsonl");
    let decisions_file = File::create(&decisions_path)?;
    let mut decisions_writer = std::io::BufWriter::new(decisions_file);

    #[cfg(feature = "tri3")]
    let mut tri_ctx = if args.enable_tri {
        let tri_cfg = rh_engine::tri_runner::TriConfig {
            enable_tri: true,
            max_cycles_per_pool: args.tri_max_cycles,
            max_records_per_block: args.tri_max_records_per_block,
            time_budget_us: args.tri_budget_us,
        };
        Some(rh_engine::tri_runner::TriContext::new(
            &watchlist,
            Some(&pl.v2_fee_table),
            &args.out_dir,
            tri_cfg,
        )?)
    } else {
        None
    };

    // Write gate-param snapshot so check-determinism can detect config drift.
    rh_replay::config::RunConfig::from_config(&replay_cfg)
        .write_to_dir(&args.out_dir)
        .map_err(|e| anyhow::anyhow!("Failed to write run_config.json: {e}"))?;
    eprintln!("[rh-engine shadow] run_config.json written to {}", args.out_dir.join("run_config.json").display());

    let orders_timing_path = args.out_dir.join("orders_timing.jsonl");
    let mut instr = ShadowInstr::new(
        std::io::BufWriter::new(File::create(&orders_timing_path)?),
        args.feed_url.is_some(),
        args.feed_seq_offset,
        SanityParams {
            max_gross_over_notional: args.sanity_max_gross_frac,
            min_swaps_per_pool: args.sanity_min_swaps,
        },
    );

    // Latency histograms
    let mut lat = LatHists::new();

    // Setup node ingest thread
    let stop_flag = Arc::new(AtomicBool::new(false));
    let stop_flag_clone = stop_flag.clone();
    ctrlc::set_handler(move || {
        stop_flag_clone.store(true, Ordering::SeqCst);
        eprintln!("\n[rh-engine shadow] Shutdown signal received, flushing output...");
    })
    .expect("Error setting signal handler");

    let (tx, rx) = crossbeam_channel::bounded::<HotpathEvent>(65536);
    let counters = LiveCounters::default();

    // Feed thread (optional); see `spawn_feed_arrivals` for the non-blocking handoff.
    let (arr_rx, feed_handles) = match args.feed_url.clone() {
        Some(feed_url) => {
            println!("[rh-engine shadow] Starting feed ingest from {}...", feed_url);
            spawn_feed_arrivals(feed_url, stop_flag.clone(), counters.clone())?
        }
        None => (crossbeam_channel::bounded::<(u64, u64)>(1).1, Vec::new()),
    };

    let node_config = NodeIngestConfig {
        node_ws: args.node_ws.clone(),
        addresses: addresses_vec,
        node_core: None,
        tx,
        stop_flag: stop_flag.clone(),
        counters: counters.clone(),
        health: None,
        full_logs: true,
        canonical_head_subscription: false,
        canonical_head_proofs: None,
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

    let mut touched_block: u64 = 0;
    let mut touched_block_ts: f64 = 0.0;
    let mut touched_block_first_arrival_ns: Option<u64> = None;
    let mut touched_pools: std::collections::BTreeSet<String> = Default::default();

    while !stop_flag.load(Ordering::Relaxed) {
        if let Some(target) = target_duration {
            if start_time.elapsed() >= target {
                println!(
                    "[rh-engine shadow] Target duration reached ({} s), stopping...",
                    target.as_secs()
                );
                break;
            }
        }

        match rx.recv_timeout(Duration::from_millis(10)) {
            Ok(event) => match event {
                HotpathEvent::NodeFullLog(log) => {
                    let dequeued_ns = rh_hotpath::clock::mono_ns();
                    while let Ok((seq, recv_ns)) = arr_rx.try_recv() {
                        instr.feed.insert(seq, recv_ns);
                    }
                    let blk = log.block;
                    let pool_addr = format_address(&log.address);
                    if blk != touched_block {
                        if touched_block != 0 && !touched_pools.is_empty() {
                            #[cfg(feature = "tri3")]
                            if let Some(tri) = &mut tri_ctx {
                                tri.on_block_end_with_arrival(touched_block, touched_block_ts, touched_block_first_arrival_ns, &touched_pools, &pl)?;
                            }
                        }
                        touched_block = blk;
                        touched_block_ts = SystemTime::now()
                            .duration_since(SystemTime::UNIX_EPOCH)
                            .map(|d: Duration| d.as_secs_f64())
                            .unwrap_or(0.0);
                        touched_block_first_arrival_ns = Some(log.recv_ns);
                        touched_pools.clear();
                    }
                    touched_pools.insert(pool_addr);

                    handle_node_log(
                        &mut pl,
                        &mut corpus_writer,
                        &mut decisions_writer,
                        &mut instr,
                        &mut lat,
                        &log,
                        dequeued_ns,
                    )?;
                }
                HotpathEvent::NodeHead0(head) => {
                    pl.feed_head = Some(head.block);
                    let t0 = rh_hotpath::clock::mono_ns();
                    pl.pump_bootstrap_results();
                    instr.note_idle_pump(rh_hotpath::clock::mono_ns().saturating_sub(t0));
                }
                _ => {}
            },
            Err(crossbeam_channel::RecvTimeoutError::Timeout) => {
                let t0 = rh_hotpath::clock::mono_ns();
                pl.pump_bootstrap_results();
                instr.note_idle_pump(rh_hotpath::clock::mono_ns().saturating_sub(t0));
            }
            Err(crossbeam_channel::RecvTimeoutError::Disconnected) => break,
        }
    }

    // Stop node ingest and drain remaining events
    stop_flag.store(true, Ordering::SeqCst);
    let _ = node_handle.join();
    for h in feed_handles {
        let _ = h.join();
    }
    while let Ok((seq, recv_ns)) = arr_rx.try_recv() {
        instr.feed.insert(seq, recv_ns);
    }

    while let Ok(event) = rx.try_recv() {
        if let HotpathEvent::NodeFullLog(log) = event {
            let dequeued_ns = rh_hotpath::clock::mono_ns();
            let blk = log.block;
            let pool_addr = format_address(&log.address);
            if blk != touched_block {
                if touched_block != 0 && !touched_pools.is_empty() {
                    #[cfg(feature = "tri3")]
                    if let Some(tri) = &mut tri_ctx {
                        tri.on_block_end_with_arrival(touched_block, touched_block_ts, touched_block_first_arrival_ns, &touched_pools, &pl)?;
                    }
                }
                touched_block = blk;
                touched_block_ts = SystemTime::now()
                    .duration_since(SystemTime::UNIX_EPOCH)
                    .map(|d: Duration| d.as_secs_f64())
                    .unwrap_or(0.0);
                touched_block_first_arrival_ns = Some(log.recv_ns);
                touched_pools.clear();
            }
            touched_pools.insert(pool_addr);

            handle_node_log(
                &mut pl,
                &mut corpus_writer,
                &mut decisions_writer,
                &mut instr,
                &mut lat,
                &log,
                dequeued_ns,
            )?;
        }
    }

    #[cfg(feature = "tri3")]
    if let Some(tri) = &mut tri_ctx {
        if touched_block != 0 && !touched_pools.is_empty() {
            tri.on_block_end_with_arrival(touched_block, touched_block_ts, touched_block_first_arrival_ns, &touched_pools, &pl)?;
        }
    }

    instr.flush()?;
    decisions_writer.flush()?;
    let total_logs = corpus_writer.finish()?;
    let (tape_records_written, tape_parts) = tape_recorder.finish_with_parts()?;
    let rpc_metrics = worker_pool.shutdown();

    // Hot thread RPC count must be 0 in live mode
    let hot_thread_rpc_count = pl.hot_thread_rpc_calls;
    assert_eq!(
        hot_thread_rpc_count, 0,
        "CRITICAL: Hot thread issued {} RPC calls in live mode! Expected 0.",
        hot_thread_rpc_count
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

    let duration_s = start_time.elapsed().as_secs_f64();
    let recount = recount_decisions(&decisions_path);
    let instr_json = instr.to_json(pl.scheduler_stats.local2_orders_emitted, recount);
    let disk_json = disk_report(&args.out_dir, &tape_parts, duration_s, args.tape_max_mb);
    let mut summary = json!({
        "duration_s": duration_s,
        "total_logs_captured": total_logs,
        "tape_records_written": tape_records_written,
        "hot_thread_rpc_count": hot_thread_rpc_count,
        "refused_in_flight": 0,
        "bootstrap_job_counts": pl.scheduler_stats,
        "orders_suppressed_best1": pl.scheduler_stats.orders_suppressed_best1,
        "best1_max_candidates_per_log": pl.scheduler_stats.best1_max_candidates_per_log,
        "T_int_distributions": {
            "recv_to_parsed_us": summarize_distribution(&lat.recv_to_parsed),
            "parsed_to_pipeline_done_us": summarize_distribution(&lat.parsed_to_pipeline),
            "recv_to_gate_decision_us": summarize_distribution(&lat.recv_to_gate),
            "recv_to_order_built_us": summarize_distribution(&lat.recv_to_order),
        },
        "rpc": rpc_json,
        "disk": disk_json,
        "feed_counters": {
            "feed_frames": counters.feed_frames.load(Ordering::Relaxed),
            "feed_msgs": counters.feed_msgs.load(Ordering::Relaxed),
            "feed_decode_errors": counters.feed_decode_errors.load(Ordering::Relaxed),
            "parse_errors_feed": counters.parse_errors_feed.load(Ordering::Relaxed),
            "reconnects_feed": counters.reconnects_feed.load(Ordering::Relaxed),
            "dropped": counters.dropped.load(Ordering::Relaxed),
        },
    });
    if let (Some(dst), Some(src)) = (summary.as_object_mut(), instr_json.as_object()) {
        for (k, v) in src {
            dst.insert(k.clone(), v.clone());
        }
    }
    #[cfg(feature = "tri3")]
    if let Some(tri) = &tri_ctx {
        summary["tri"] = tri.to_metrics_json();
    }

    serde_json::to_writer_pretty(&mut metrics_file, &summary)?;
    metrics_file.write_all(b"\n")?;
    println!("[rh-engine shadow] Metrics written to {}", metrics_path.display());
    println!(
        "[rh-engine shadow] Completed: logs={}, tape_records={}, hot_rpc={}, tape_parts={}",
        total_logs,
        tape_records_written,
        hot_thread_rpc_count,
        tape_parts.len()
    );
    println!(
        "[rh-engine shadow] orders_timing.jsonl: {}",
        orders_timing_path.display()
    );

    Ok(())
}

/// check-determinism `orders_per_log` resolution. Default = whatever the RECORDING used
/// (run_config.json). An explicit CLI value wins (and is reported if it differs from the
/// recording). If there is no recording config at all, fall back to `best1` (the rh-engine
/// default) -- never silently to `all`.
pub fn resolve_check_orders_per_log(
    cli: Option<rh_replay::config::OrdersPerLog>,
    recorded: Option<rh_replay::config::OrdersPerLog>,
) -> (rh_replay::config::OrdersPerLog, &'static str) {
    use rh_replay::config::OrdersPerLog;
    match (cli, recorded) {
        (Some(c), Some(r)) if c != r => (c, "CLI override differs from recording"),
        (Some(c), _) => (c, "from CLI"),
        (None, Some(r)) => (r, "inherited from recording run_config.json"),
        (None, None) => (OrdersPerLog::Best1, "no run_config.json found; engine default best1"),
    }
}

fn read_explicit_run_config(path: &Path) -> std::io::Result<Option<rh_replay::config::RunConfig>> {
    if path.is_dir() {
        return rh_replay::config::RunConfig::read_from_dir(path);
    }
    let bytes = std::fs::read(path)?;
    serde_json::from_slice(&bytes).map(Some).map_err(std::io::Error::other)
}

pub fn build_check_determinism_config(
    args: CheckDeterminismArgs,
) -> anyhow::Result<(rh_replay::config::Config, Option<rh_replay::config::RunConfig>)> {
    let corpus_path = args.corpus.clone();
    let decisions_path = args.decisions.clone();

    // Preserve explicit and corpus-directory lookup priority, while also supporting
    // recordings whose decisions and corpus are stored in different directories.
    let mut run_cfg_opt = None;
    let mut run_cfg_dir = args.out.clone();
    let explicit_file = args.run_config.as_ref().is_some_and(|path| !path.is_dir());
    if let Some(path) = args.run_config.as_ref() {
        if path.is_dir() {
            run_cfg_opt = read_explicit_run_config(path)
                .map_err(|e| anyhow::anyhow!("Failed to read run_config.json from {}: {e}", path.display()))?;
            run_cfg_dir = path.clone();
        } else {
            run_cfg_opt = read_explicit_run_config(path)
                .map_err(|e| anyhow::anyhow!("Failed to read or parse explicit run config {}: {e}", path.display()))?;
            run_cfg_dir = path.parent().unwrap_or_else(|| Path::new(".")).to_path_buf();
        }
    }
    if !explicit_file && run_cfg_opt.is_none() {
        let candidate_dirs = [
            args.run_config.as_ref().filter(|path| path.is_dir()).cloned(),
            corpus_path.parent().map(Path::to_path_buf),
            decisions_path.parent().map(Path::to_path_buf),
            Some(args.out.clone()),
        ];
        for dir in candidate_dirs.into_iter().flatten() {
            if let Some(run_cfg) = rh_replay::config::RunConfig::read_from_dir(&dir)
                .map_err(|e| anyhow::anyhow!("Failed to read run_config.json from {}: {e}", dir.display()))?
            {
                run_cfg_opt = Some(run_cfg);
                run_cfg_dir = dir;
                break;
            }
        }
    }

    let (effective_orders_per_log, opl_note) = resolve_check_orders_per_log(
        args.orders_per_log,
        run_cfg_opt.as_ref().map(|c| c.orders_per_log),
    );
    eprintln!("[CheckDeterminism] orders_per_log={:?} ({})", effective_orders_per_log, opl_note);
    let effective_quote_mode = args.quote_mode.or_else(|| run_cfg_opt.as_ref().map(|c| c.quote_mode))
        .unwrap_or(rh_replay::config::QuoteMode::Legacy);
    eprintln!("[CheckDeterminism] quote_mode={:?}", effective_quote_mode);

    let mut cfg = rh_replay::config::Config {
        quote_mode: effective_quote_mode,
        corpus: args.corpus,
        oracle: None,
        watchlist: args.watchlist,
        out: args.out.clone(),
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
        stop_after_log: if args.stop_after_log == 0 { None } else { Some(args.stop_after_log) },
        dump_state_at_log: if args.dump_state_at_log == u64::MAX { None } else { Some(args.dump_state_at_log) },
        max_tape_fallback_rate: args.max_tape_fallback_rate,
        orders_per_log: effective_orders_per_log,
        check_subset_all: None,
        check_subset_best1: None,
    };

    if let Some(ref run_cfg) = run_cfg_opt {
        let mismatches = rh_replay::config::RunConfig::apply_to_config(run_cfg, &mut cfg);
        cfg.orders_per_log = effective_orders_per_log;
        cfg.quote_mode = effective_quote_mode;
        if mismatches.is_empty() {
            eprintln!("[CheckDeterminism] run_config.json loaded from {}; all gate params applied.", run_cfg_dir.display());
        } else {
            eprintln!("[CheckDeterminism] run_config.json loaded from {}; CLI overrides for {} field(s):", run_cfg_dir.display(), mismatches.len());
            for mismatch in &mismatches {
                eprintln!("{}", mismatch);
            }
        }
    } else {
        eprintln!("[CheckDeterminism] run_config.json not found in corpus/decisions/out directories; using CLI/default params.");
        eprintln!("[CheckDeterminism]   corpus dir checked: {}", corpus_path.parent().map(|p| p.display().to_string()).unwrap_or_default());
        eprintln!("[CheckDeterminism]   decisions dir checked: {}", decisions_path.parent().map(|p| p.display().to_string()).unwrap_or_default());
        eprintln!("[CheckDeterminism]   out dir checked: {}", args.out.display());
        eprintln!("[CheckDeterminism]   Use --run-config <path> to specify explicitly.");
    }

    Ok((cfg, run_cfg_opt))
}

fn run_check_determinism(args: CheckDeterminismArgs) -> anyhow::Result<()> {
    let (cfg, _) = build_check_determinism_config(args)?;
    if cfg.quote_mode == rh_replay::config::QuoteMode::BlockFinal {
        rh_replay::replay::run_block_final_offline(&cfg)
            .map_err(|e| anyhow::anyhow!(e))?;
        println!("[CheckDeterminism] Offline block-final replay completed; inspect summary.json and raw_diff.jsonl.");
    } else {
        let stats = rh_replay::replay::run_check_decisions(&cfg)
            .map_err(|e| anyhow::anyhow!(e))?;
        println!(
            "[CheckDeterminism] Successfully verified exact reproduction: {} logs, {} signals, 0 tape miss",
            stats.logs_matched, stats.signals_matched
        );
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use clap::Parser;

    #[test]
    fn test_shadow_cli_default_orders_per_log_is_best1() {
        let dummy_args = [
            "rh-engine",
            "shadow",
            "--watchlist", "watchlist.json",
            "--tax-cache", "tax.json",
            "--pair-persistence", "pair.json",
            "--out-dir", "/tmp/shadow_out",
        ];
        let cli = Cli::try_parse_from(dummy_args).expect("Failed to parse dummy shadow args");
        let shadow_args = match cli.command {
            Commands::Shadow(args) => args,
            _ => panic!("Expected Shadow command"),
        };
        assert_eq!(
            shadow_args.orders_per_log,
            rh_replay::config::OrdersPerLog::Best1,
            "rh-engine shadow CLI default must be OrdersPerLog::Best1"
        );
    }

    #[test]
    fn test_check_determinism_cli_defaults_match_shadow_and_replay() {
        let dummy_args = [
            "rh-engine",
            "check-determinism",
            "--corpus", "corpus.jsonl",
            "--decisions", "decisions.jsonl",
            "--watchlist", "watchlist.json",
        ];
        let cli = Cli::try_parse_from(dummy_args).expect("Failed to parse dummy check-determinism args");
        let check_args = match cli.command {
            Commands::CheckDeterminism(args) => args,
            _ => panic!("Expected CheckDeterminism command"),
        };

        let replay_cfg = rh_replay::config::Config::default();

        assert_eq!(check_args.min_pool_usd_volume, replay_cfg.min_pool_usd_volume);
        assert_eq!(check_args.max_pair_close_le1_frac, replay_cfg.max_pair_close_le1_frac);
        assert_eq!(check_args.pair_persist_unknown, replay_cfg.pair_persist_unknown);
        assert_eq!(check_args.min_pair_persist_p50_blocks, replay_cfg.min_pair_persist_p50_blocks);
        assert_eq!(check_args.min_net_profit_usd, replay_cfg.min_net_profit_usd);
        assert_eq!(check_args.min_effective_excess_bps, replay_cfg.min_effective_excess_bps);
        assert_eq!(check_args.effective_fee_hurdle, replay_cfg.effective_fee_hurdle);
        assert_eq!(check_args.skip_hooked_signals, replay_cfg.skip_hooked_signals);
        assert_eq!(check_args.max_quote_lag_blocks, replay_cfg.max_quote_lag_blocks);
        assert_eq!(check_args.max_tape_fallback_rate, replay_cfg.max_tape_fallback_rate);
        assert!(
            check_args.orders_per_log.is_none(),
            "check-determinism CLI default should be None so it inherits from recording"
        );
    }

    #[test]
    fn check_determinism_main_flow_rejects_missing_explicit_run_config() {
        let temp = tempfile::tempdir().unwrap();
        let explicit = temp.path().join("explicit.json");
        let parsed = Cli::try_parse_from([
            "rh-engine", "check-determinism",
            "--corpus", "missing-corpus.jsonl",
            "--decisions", "missing-decisions.jsonl",
            "--watchlist", "missing-watchlist.json",
            "--run-config", explicit.to_str().unwrap(),
            "--out", temp.path().to_str().unwrap(),
        ]).unwrap();
        let args = match parsed.command {
            Commands::CheckDeterminism(args) => args,
            _ => unreachable!(),
        };
        let error = run_check_determinism(args).expect_err("explicit missing config must fail before replay");
        assert!(
            format!("{error:#}").contains("Failed to read or parse explicit run config"),
            "main flow returned an unrelated error: {error:#}"
        );
    }

    #[test]
    fn test_check_determinism_orders_per_log_resolution() {
        use rh_replay::config::OrdersPerLog::{All, Best1};
        // inherits from recording, both values
        assert_eq!(resolve_check_orders_per_log(None, Some(All)).0, All);
        assert_eq!(resolve_check_orders_per_log(None, Some(Best1)).0, Best1);
        // CLI wins
        assert_eq!(resolve_check_orders_per_log(Some(All), Some(Best1)).0, All);
        assert_eq!(resolve_check_orders_per_log(Some(Best1), None).0, Best1);
        // no recording, no CLI: best1, never all
        assert_eq!(resolve_check_orders_per_log(None, None).0, Best1);
    }

    fn sample_run_config() -> rh_replay::config::RunConfig {
        rh_replay::config::RunConfig {
            quote_mode: rh_replay::config::QuoteMode::Legacy,
            min_pool_usd_volume: 1234.0,
            max_pair_close_le1_frac: 0.1,
            pair_persist_unknown: "allow".into(),
            min_pair_persist_p50_blocks: 0.0,
            min_net_profit_usd: 0.03,
            min_effective_excess_bps: 3.0,
            effective_fee_hurdle: "on".into(),
            skip_hooked_signals: true,
            max_quote_lag_blocks: 7,
            market_refs_interval: 60.0,
            bootstrap_concurrency: 16,
            base_fee_gwei: 0.1,
            orders_per_log: rh_replay::config::OrdersPerLog::Best1,
        }
    }

    #[test]
    fn explicit_run_config_file_wins_over_recording_directory_config() {
        let root = tempfile::tempdir().unwrap();
        let file = root.path().join("chosen.json");
        let mut explicit = sample_run_config();
        explicit.orders_per_log = rh_replay::config::OrdersPerLog::All;
        std::fs::write(&file, serde_json::to_vec(&explicit).unwrap()).unwrap();

        let dir = root.path().join("recording");
        std::fs::create_dir(&dir).unwrap();
        sample_run_config().write_to_dir(&dir).unwrap();

        let loaded_explicit = read_explicit_run_config(&file).unwrap().unwrap();
        let loaded_recording = read_explicit_run_config(&dir).unwrap().unwrap();
        assert_eq!(loaded_explicit.orders_per_log, rh_replay::config::OrdersPerLog::All);
        assert_eq!(loaded_recording.orders_per_log, rh_replay::config::OrdersPerLog::Best1);
        assert_eq!(
            resolve_check_orders_per_log(None, Some(loaded_explicit.orders_per_log)).0,
            rh_replay::config::OrdersPerLog::All,
            "the explicit file's setting must drive check-determinism"
        );
    }

    #[test]
    fn check_determinism_main_flow_applies_explicit_run_config_file() {
        let temp = tempfile::tempdir().unwrap();
        let explicit_file = temp.path().join("my_run_config.json");
        let mut custom = sample_run_config();
        custom.min_pool_usd_volume = 99999.0;
        custom.orders_per_log = rh_replay::config::OrdersPerLog::All;
        std::fs::write(&explicit_file, serde_json::to_vec(&custom).unwrap()).unwrap();

        let parsed = Cli::try_parse_from([
            "rh-engine", "check-determinism",
            "--corpus", "corpus.jsonl",
            "--decisions", "decisions.jsonl",
            "--watchlist", "watchlist.json",
            "--run-config", explicit_file.to_str().unwrap(),
            "--out", temp.path().to_str().unwrap(),
        ]).unwrap();
        let args = match parsed.command {
            Commands::CheckDeterminism(args) => args,
            _ => unreachable!(),
        };

        let (cfg, run_cfg_opt) = build_check_determinism_config(args).expect("must parse and load explicit file");
        assert!(run_cfg_opt.is_some(), "explicit run config must not be discarded in main flow");
        assert_eq!(cfg.min_pool_usd_volume, 99999.0);
        assert_eq!(cfg.orders_per_log, rh_replay::config::OrdersPerLog::All);
    }

    #[test]
    fn explicit_missing_or_unparseable_run_config_is_an_error() {
        let root = tempfile::tempdir().unwrap();
        let missing = root.path().join("missing.json");
        assert!(read_explicit_run_config(&missing).is_err());
        let malformed = root.path().join("bad.json");
        std::fs::write(&malformed, b"{").unwrap();
        assert!(read_explicit_run_config(&malformed).is_err());
    }

    #[test]
    fn t018_9c_shadow_launch_argv_still_parses_without_starting_engine() {
        let argv = [
            "rh-engine", "run", "--mode", "shadow",
            "--watchlist", "/fixture/watchlist.json",
            "--tax-cache", "/fixture/tax_cache.json",
            "--pair-persistence", "/fixture/pair_persistence.json",
            "--pool-whitelist", "/fixture/pool_whitelist.json",
            "--plan-config", "/fixture/plan_config.json",
            "--node-ws", "ws://127.0.0.1:8548", "--rpc-url", "http://127.0.0.1:8547",
            "--max-head-age-ms", "300", "--head-stale-halt-ms", "600000",
            "--nonce-ahead-grace-ns", "500000000", "--poller-stale-bound-ns", "2000000000",
            "--poller-continuous-stale-halt-ns", "10000000000",
            "--min-block-margin", "15", "--min-deadline-margin-s", "1.5",
            "--eth-usd-start", "2577.5", "--eth-price-usd", "2577.5",
            "--max-quote-lag-blocks", "100", "--duration-s", "3900",
            "--shadow-owner-address", "0x25fdb76eb2208a6f03231ef3fc8076cabd316726",
            "--ctl-sock", "/fixture/ctl.sock", "--state-dir", "/fixture/state",
            "--diag-dir", "/fixture/diag", "--shadow-candidates-out", "/fixture/shadow_candidates.jsonl",
            "--quote-mode", "block-final",
        ];
        let cli = Cli::try_parse_from(argv).expect("T018 9c shadow argv must remain accepted");
        let args = match cli.command {
            Commands::Run(args) => args,
            _ => panic!("expected run command"),
        };
        assert_eq!(args.mode, "shadow");
        assert_eq!(args.quote_mode, rh_replay::config::QuoteMode::BlockFinal);
        assert_eq!(args.max_head_age_ms, Some(300));
        assert_eq!(args.head_stale_halt_ms, Some(600_000));
        assert_eq!(args.nonce_ahead_grace_ns, Some(500_000_000));
        assert_eq!(args.poller_stale_bound_ns, Some(2_000_000_000));
        assert_eq!(args.poller_continuous_stale_halt_ns, Some(10_000_000_000));
        assert_eq!(args.eth_usd_start, Some(2577.5));
        assert_eq!(args.eth_price_usd, Some(2577.5));
        assert_eq!(args.max_quote_lag_blocks, 100);
        assert_eq!(args.duration_s, Some(3900));
        assert_eq!(args.shadow_owner_address.as_deref(), Some("0x25fdb76eb2208a6f03231ef3fc8076cabd316726"));
        assert_eq!(args.shadow_candidates_out.as_deref(), Some(std::path::Path::new("/fixture/shadow_candidates.jsonl")));
        assert_eq!(args.ctl_sock, std::path::Path::new("/fixture/ctl.sock"));
        assert_eq!(args.state_dir, std::path::Path::new("/fixture/state"));
        assert_eq!(args.diag_dir.as_deref(), Some(std::path::Path::new("/fixture/diag")));
        let mut unknown = argv.to_vec();
        unknown.push("--unsupported-9c-option");
        assert!(Cli::try_parse_from(unknown).is_err(), "unknown flags must be rejected");
    }

}
