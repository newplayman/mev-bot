use clap::{Args, Parser, Subcommand};
use hdrhistogram::Histogram;
use rh_engine::converter::node_full_log_to_raw_log_with_wall;
use rh_engine::final_state::{
    build_final_state, now_wall_ns, open_tape, write_final_state, BlockProgress, StopReason,
};
use rh_engine::corpus_writer::CorpusWriter;
use rh_engine::live_rpc::{LiveRpc, LiveRpcConfig};
use rh_engine::recording_rpc::{RecordingRpc, SharedTapeRecorder};
use rh_engine::worker_pool::RpcWorkerPool;
use rh_hotpath::event::HotpathEvent;
use rh_hotpath::node::{run_node_ingest, NodeIngestConfig};
use rh_hotpath::stats::LiveCounters;
use rh_replay::clock::ClockMode;
use rh_replay::loader::load_watchlist;
use rh_replay::pipeline::{pid_key, LogOutcome, Pipeline};
use rh_replay::replay::V4_POOL_MANAGER_ADDRESS;
use rh_replay::rpc::RpcClient;
use rh_replay::types::{format_address, PairPersistenceTable, PoolId, TaxCache};
use serde::Serialize;
use serde_json::json;
use std::collections::HashSet;
use std::fs::{self, File};
use std::io::Write;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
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

    /// CENSUS ONLY: keep evaluating signals after the first blocking gate and record every gate
    /// that would block (`would_block`) plus a read-only estimate. Gate decisions are unchanged.
    /// Exists only on `shadow` (clap); never combine with any sending/signing mode.
    #[arg(long, default_value_t = false)]
    pub record_all: bool,

    /// CENSUS ONLY: per-second cap on the extra (post-first-block) estimates under --record-all
    #[arg(long, default_value_t = 500, requires = "record_all")]
    pub record_all_max_extra_estimates_per_sec: u64,

    /// CENSUS ONLY (requires --record-all): also eagerly bootstrap hooked V4 pools, appended AFTER
    /// the normal eager set (normal bootstrap order is unchanged).
    #[arg(long, default_value_t = false, requires = "record_all")]
    pub census_eager_hooked: bool,

    /// Do not write tape.jsonl.gz (metrics.json gets "tape": "disabled")
    #[arg(long, default_value_t = false)]
    pub no_tape: bool,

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
    /// record-all only (empty => omitted)
    #[serde(skip_serializing_if = "Vec::is_empty")]
    pub would_block: Vec<String>,
    #[serde(skip_serializing_if = "std::ops::Not::not")]
    pub hook_unmodeled: bool,
    #[serde(skip_serializing_if = "std::ops::Not::not")]
    pub record_all_capped: bool,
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
    /// record-all only: canonical pool key of the log's pool (V4: poolId)
    #[serde(skip_serializing_if = "Option::is_none")]
    pub pool: Option<String>,
    /// record-all only
    #[serde(skip_serializing_if = "Option::is_none")]
    pub tx_index: Option<u64>,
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

const BOUNDARY_WAIT_S: u64 = 5;

/// Wire the census-only switches into the pipeline (no-op unless --record-all).
fn apply_census_flags(pl: &mut Pipeline<'_>, args: &ShadowArgs) {
    if args.record_all {
        pl.set_record_all(args.record_all_max_extra_estimates_per_sec);
        pl.set_census_eager_hooked(args.census_eager_hooked);
    }
}

/// Effective shadow settings + binary provenance, written to metrics.json under "args".
pub fn build_args_json(args: &ShadowArgs, watchlist_sha256: &str) -> serde_json::Value {
    json!({
        "record_all": args.record_all,
        "record_all_max_extra_estimates_per_sec": args.record_all_max_extra_estimates_per_sec,
        "census_eager_hooked": args.census_eager_hooked,
        "no_tape": args.no_tape,
        "watchlist": args.watchlist.display().to_string(),
        "watchlist_sha256": watchlist_sha256,
        "bootstrap_concurrency": args.bootstrap_concurrency,
        "num_workers": args.num_workers,
        "min_net_profit_usd": args.min_net_profit_usd,
        "min_effective_excess_bps": args.min_effective_excess_bps,
        "max_pair_close_le1_frac": args.max_pair_close_le1_frac,
        "skip_hooked_signals": args.skip_hooked_signals,
        "duration_s": args.duration_s,
        "min_pool_usd_volume": args.min_pool_usd_volume,
        "effective_fee_hurdle": args.effective_fee_hurdle,
        "max_quote_lag_blocks": args.max_quote_lag_blocks,
        "enable_tri": args.enable_tri,
        "git_sha": option_env!("RH_ENGINE_GIT_SHA").unwrap_or("unknown"),
    })
}

struct ProcState {
    corpus_writer: CorpusWriter<flate2::write::GzEncoder<std::io::BufWriter<File>>>,
    decisions_writer: std::io::BufWriter<File>,
    hist_recv_to_parsed: Histogram<u64>,
    hist_parsed_to_pipeline: Histogram<u64>,
    hist_recv_to_gate: Histogram<u64>,
    hist_recv_to_order: Histogram<u64>,
    record_all: bool,
    progress: BlockProgress,
    /// pools with any log applied in the block currently in progress
    touched_block: u64,
    #[cfg(feature = "tri3")]
    touched_block_ts: f64,
    touched_pools: std::collections::BTreeSet<String>,
    #[cfg(feature = "tri3")]
    tri_ctx: Option<rh_engine::tri_runner::TriContext>,
}

fn process_log(
    pl: &mut Pipeline<'_>,
    st: &mut ProcState,
    log: &rh_hotpath::event::NodeFullLog,
) -> anyhow::Result<()> {
    let now_wall = SystemTime::now()
        .duration_since(SystemTime::UNIX_EPOCH)
        .map(|d| d.as_secs_f64())
        .unwrap_or(0.0);

    st.corpus_writer.write_log_with_wall(log, Some(now_wall))?;

    let raw = node_full_log_to_raw_log_with_wall(log, Some(now_wall));
    if let Ok(decoded) = raw.decode() {
        let blk = decoded.block;
        let idx = decoded.log_index;
        st.progress.last_block = Some(st.progress.last_block.map_or(blk, |b| b.max(blk)));
        st.progress.boundary_seen = false;
        if st.touched_block != blk {
            if st.touched_block != 0 {
                #[cfg(feature = "tri3")]
                if let Some(tri) = &mut st.tri_ctx {
                    tri.on_block_end(st.touched_block, st.touched_block_ts, &st.touched_pools, pl)?;
                }
            }
            st.touched_block = blk;
            #[cfg(feature = "tri3")]
            {
                st.touched_block_ts = now_wall;
            }
            st.touched_pools.clear();
        }
        let outcome = pl.handle_log(&decoded);
        if !matches!(outcome, LogOutcome::NotApplied { .. }) {
            st.touched_pools.insert(pid_key(&Pipeline::log_pool_id(&decoded)));
        }
        let pipeline_done_ns = rh_hotpath::clock::mono_ns();

        let recv_to_parsed_us = log.parsed_ns.saturating_sub(log.recv_ns) / 1000;
        let parsed_to_pipeline_us = pipeline_done_ns.saturating_sub(log.parsed_ns) / 1000;
        let _ = st.hist_recv_to_parsed.record(recv_to_parsed_us.max(1));
        let _ = st.hist_parsed_to_pipeline.record(parsed_to_pipeline_us.max(1));

        let (applied, skip_reason, signals_out) = match outcome {
            LogOutcome::Applied { signals, .. } => {
                for s in &signals {
                    let gate_ns = s.gate_decision_ns.unwrap_or(pipeline_done_ns);
                    let recv_to_gate_us = gate_ns.saturating_sub(log.recv_ns) / 1000;
                    let _ = st.hist_recv_to_gate.record(recv_to_gate_us.max(1));

                    if s.order.is_some() {
                        let order_ns = s.order_built_ns.unwrap_or(pipeline_done_ns);
                        let recv_to_order_us = order_ns.saturating_sub(log.recv_ns) / 1000;
                        let _ = st.hist_recv_to_order.record(recv_to_order_us.max(1));
                    }
                }
                let mapped_signals = signals
                    .into_iter()
                    .map(|s| DecisionSignalJson {
                        pool_cheap: s.signal.pool_cheap.to_hex(),
                        pool_expensive: s.signal.pool_expensive.to_hex(),
                        gate_outcome: s.gate_outcome,
                        would_block: s.would_block,
                        hook_unmodeled: s.hook_unmodeled,
                        record_all_capped: s.record_all_capped,
                        estimate: s.estimate,
                        order: s.order,
                    })
                    .collect();
                (true, None, mapped_signals)
            }
            LogOutcome::NotApplied { reason } => (false, Some(reason.to_string()), Vec::new()),
            LogOutcome::FeeAdjustment => (true, None, Vec::new()),
            LogOutcome::Liquidity => (true, None, Vec::new()),
        };

        let applied_jobs = pl.take_applied_jobs();
        let dec = DecisionLogJson {
            block: blk,
            log_index: idx,
            pool: if st.record_all {
                Some(pid_key(&Pipeline::log_pool_id(&decoded)))
            } else {
                None
            },
            tx_index: if st.record_all { Some(decoded.tx_index) } else { None },
            recv_ns: log.recv_ns,
            applied,
            skip_reason,
            signals: signals_out,
            applied_jobs,
        };
        let line = serde_json::to_string(&dec)?;
        st.decisions_writer.write_all(line.as_bytes())?;
        st.decisions_writer.write_all(b"\n")?;
    }
    Ok(())
}

/// One event delivered by the ingest source.
pub enum IngestEvent {
    Log(rh_hotpath::event::NodeFullLog),
    Head(u64),
    Other,
    Timeout,
    Disconnected,
}

/// Injection point for the shadow loop (real impl: channel + wall clock + Ctrl-C flag).
pub trait IngestIo {
    fn recv(&mut self, timeout: Duration) -> IngestEvent;
    fn try_recv(&mut self) -> Option<IngestEvent>;
    fn elapsed(&self) -> Duration;
    fn stop_requested(&self) -> bool;
    /// Stop the ingest thread (after this only `try_recv` drains what is already queued).
    fn stop_ingest(&mut self);
}

struct RealIo {
    rx: crossbeam_channel::Receiver<HotpathEvent>,
    start: Instant,
    ctrlc_flag: Arc<AtomicBool>,
    stop_flag: Arc<AtomicBool>,
    node_handle: Option<std::thread::JoinHandle<()>>,
}

fn map_event(e: HotpathEvent) -> IngestEvent {
    match e {
        HotpathEvent::NodeFullLog(l) => IngestEvent::Log(l),
        HotpathEvent::NodeHead0(h) => IngestEvent::Head(h.block),
        _ => IngestEvent::Other,
    }
}

impl IngestIo for RealIo {
    fn recv(&mut self, timeout: Duration) -> IngestEvent {
        match self.rx.recv_timeout(timeout) {
            Ok(e) => map_event(e),
            Err(crossbeam_channel::RecvTimeoutError::Timeout) => IngestEvent::Timeout,
            Err(crossbeam_channel::RecvTimeoutError::Disconnected) => IngestEvent::Disconnected,
        }
    }
    fn try_recv(&mut self) -> Option<IngestEvent> {
        self.rx.try_recv().ok().map(map_event)
    }
    fn elapsed(&self) -> Duration {
        self.start.elapsed()
    }
    fn stop_requested(&self) -> bool {
        self.ctrlc_flag.load(Ordering::Relaxed)
    }
    fn stop_ingest(&mut self) {
        self.stop_flag.store(true, Ordering::SeqCst);
        if let Some(h) = self.node_handle.take() {
            let _ = h.join();
        }
    }
}

/// Main shadow loop + block-boundary stop + drain. Returns (stop_reason, error).
fn drive_ingest(
    pl: &mut Pipeline<'_>,
    st: &mut ProcState,
    io: &mut dyn IngestIo,
    target_duration: Option<Duration>,
) -> (StopReason, Option<anyhow::Error>) {
    let mut stop_reason = StopReason::Duration;
    let mut loop_err: Option<anyhow::Error> = None;

    loop {
        if io.stop_requested() {
            stop_reason = StopReason::CtrlC;
            break;
        }
        if let Some(target) = target_duration {
            if io.elapsed() >= target {
                println!(
                    "[rh-engine shadow] Target duration reached ({} s), stopping...",
                    target.as_secs()
                );
                break;
            }
        }

        match io.recv(Duration::from_millis(10)) {
            IngestEvent::Log(log) => {
                if let Err(e) = process_log(pl, st, &log) {
                    stop_reason = StopReason::Error;
                    loop_err = Some(e);
                    break;
                }
            }
            IngestEvent::Head(b) => {
                pl.feed_head = Some(b);
                pl.pump_bootstrap_results();
            }
            IngestEvent::Other => {}
            IngestEvent::Timeout => {
                pl.pump_bootstrap_results();
            }
            IngestEvent::Disconnected => {
                stop_reason = StopReason::Error;
                break;
            }
        }
    }

    // Finish the block in progress (stop on a block boundary): keep consuming logs of the last
    // processed block until a later block's first log shows up (that log is dropped, not applied).
    if loop_err.is_none() && st.progress.last_block.is_some() {
        let deadline = io.elapsed() + Duration::from_secs(BOUNDARY_WAIT_S);
        while io.elapsed() < deadline && !st.progress.boundary_seen {
            match io.recv(Duration::from_millis(10)) {
                IngestEvent::Log(log) => {
                    if st.progress.last_block.is_some_and(|lb| log.block > lb) {
                        st.progress.boundary_seen = true;
                        break;
                    }
                    if let Err(e) = process_log(pl, st, &log) {
                        stop_reason = StopReason::Error;
                        loop_err = Some(e);
                        break;
                    }
                }
                IngestEvent::Head(b) => {
                    pl.feed_head = Some(b);
                    pl.pump_bootstrap_results();
                }
                IngestEvent::Other => {}
                IngestEvent::Timeout => {
                    pl.pump_bootstrap_results();
                }
                IngestEvent::Disconnected => break,
            }
        }
    }

    // Stop node ingest and drain remaining events (same-block logs only; later blocks are dropped)
    io.stop_ingest();

    if loop_err.is_none() {
        while let Some(event) = io.try_recv() {
            if let IngestEvent::Log(log) = event {
                if st.progress.last_block.is_some_and(|lb| log.block > lb) {
                    st.progress.boundary_seen = true;
                    continue;
                }
                if let Err(e) = process_log(pl, st, &log) {
                    stop_reason = StopReason::Error;
                    loop_err = Some(e);
                    break;
                }
            }
        }
    }
    (stop_reason, loop_err)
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
    let watchlist_sha256 = {
        use sha2::{Digest, Sha256};
        let bytes = fs::read(&args.watchlist)
            .map_err(|e| anyhow::anyhow!("Failed to read watchlist for sha256: {e}"))?;
        format!("{:x}", Sha256::digest(&bytes))
    };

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

    // Setup tape recorder
    let tape_recorder: Option<SharedTapeRecorder> = open_tape(&args.out_dir, args.no_tape)?;

    // Spawn worker pool (4 background threads)
    println!(
        "[rh-engine shadow] Spawning {} background worker threads...",
        args.num_workers
    );
    let worker_pool = RpcWorkerPool::spawn_live(
        args.num_workers,
        rpc_cfg,
        tape_recorder.clone(),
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
    apply_census_flags(&mut pl, &args);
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
    let corpus_writer = CorpusWriter::from_path_with_pinned_block(
        &corpus_path,
        Some(&args.rpc_url),
        Some(head_block),
    )?;

    let decisions_path = args.out_dir.join("decisions.jsonl");
    let decisions_file = File::create(&decisions_path)?;
    let decisions_writer = std::io::BufWriter::new(decisions_file);

    #[cfg(feature = "tri3")]
    let tri_ctx = if args.enable_tri {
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

    // Latency histograms
    let mut st = ProcState {
        corpus_writer,
        decisions_writer,
        hist_recv_to_parsed: Histogram::<u64>::new_with_bounds(1, 60_000_000, 3)
            .unwrap_or_else(|_| Histogram::<u64>::new(3).unwrap()),
        hist_parsed_to_pipeline: Histogram::<u64>::new_with_bounds(1, 60_000_000, 3)
            .unwrap_or_else(|_| Histogram::<u64>::new(3).unwrap()),
        hist_recv_to_gate: Histogram::<u64>::new_with_bounds(1, 60_000_000, 3)
            .unwrap_or_else(|_| Histogram::<u64>::new(3).unwrap()),
        hist_recv_to_order: Histogram::<u64>::new_with_bounds(1, 60_000_000, 3)
            .unwrap_or_else(|_| Histogram::<u64>::new(3).unwrap()),
        record_all: args.record_all,
        progress: BlockProgress::default(),
        touched_block: 0,
        #[cfg(feature = "tri3")]
        touched_block_ts: 0.0,
        touched_pools: Default::default(),
        #[cfg(feature = "tri3")]
        tri_ctx,
    };

    // Setup node ingest thread. `stop_flag` stops the ingest thread; Ctrl-C only sets
    // `ctrlc_flag` so the main loop can stop on a block boundary before ingest is stopped.
    let stop_flag = Arc::new(AtomicBool::new(false));
    let ctrlc_flag = Arc::new(AtomicBool::new(false));
    let ctrlc_flag_clone = ctrlc_flag.clone();
    ctrlc::set_handler(move || {
        ctrlc_flag_clone.store(true, Ordering::SeqCst);
        eprintln!("\n[rh-engine shadow] Shutdown signal received, flushing output...");
    })
    .expect("Error setting signal handler");

    let (tx, rx) = crossbeam_channel::bounded::<HotpathEvent>(65536);
    let counters = LiveCounters::default();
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
    let mut io = RealIo {
        rx,
        start: start_time,
        ctrlc_flag,
        stop_flag,
        node_handle: Some(node_handle),
    };
    let (stop_reason, loop_err) = drive_ingest(&mut pl, &mut st, &mut io, target_duration);

    #[cfg(feature = "tri3")]
    if let Some(tri) = &mut st.tri_ctx {
        if st.touched_block != 0 && !st.touched_pools.is_empty() {
            tri.on_block_end(st.touched_block, st.touched_block_ts, &st.touched_pools, &pl)?;
        }
    }

    // Final state dump: ingest is stopped, nothing else mutates the pipeline.
    let flush_res = st.decisions_writer.flush();
    let touched: Vec<String> = st.touched_pools.iter().cloned().collect();
    let final_state_doc = build_final_state(
        &pl,
        &watchlist,
        st.progress,
        &touched,
        stop_reason,
        now_wall_ns(),
    );
    write_final_state(&args.out_dir.join("final_state.json.gz"), &final_state_doc)?;
    println!(
        "[rh-engine shadow] final_state.json.gz written (stop_reason={}, last_applied_block={})",
        stop_reason.as_str(),
        final_state_doc["last_applied_block"]
    );
    if let Some(e) = loop_err {
        return Err(e);
    }
    flush_res?;
    let ProcState {
        corpus_writer,
        hist_recv_to_parsed,
        hist_parsed_to_pipeline,
        hist_recv_to_gate,
        hist_recv_to_order,
        #[cfg(feature = "tri3")]
        tri_ctx,
        ..
    } = st;
    let total_logs = corpus_writer.finish()?;
    let tape_records_written = match tape_recorder {
        Some(t) => t.finish()?,
        None => 0,
    };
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

    let mut summary = json!({
        "duration_s": start_time.elapsed().as_secs_f64(),
        "total_logs_captured": total_logs,
        "tape_records_written": tape_records_written,
        "hot_thread_rpc_count": hot_thread_rpc_count,
        "bootstrap_job_counts": pl.scheduler_stats,
        "T_int_distributions": {
            "recv_to_parsed_us": summarize_distribution(&hist_recv_to_parsed),
            "parsed_to_pipeline_done_us": summarize_distribution(&hist_parsed_to_pipeline),
            "recv_to_gate_decision_us": summarize_distribution(&hist_recv_to_gate),
            "recv_to_order_built_us": summarize_distribution(&hist_recv_to_order),
        },
        "rpc": rpc_json,
    });

    summary["args"] = build_args_json(&args, &watchlist_sha256);
    if args.no_tape {
        summary["tape"] = json!("disabled");
    }
    if args.record_all {
        summary["record_all"] = json!({
            "enabled": true,
            "max_extra_estimates_per_sec": args.record_all_max_extra_estimates_per_sec,
            "extra_estimates": pl.record_all_stats.extra_estimates,
            "capped": pl.record_all_stats.capped,
        });
    }
    #[cfg(feature = "tri3")]
    if let Some(tri) = &tri_ctx {
        summary["tri"] = tri.to_metrics_json();
    }
    serde_json::to_writer_pretty(&mut metrics_file, &summary)?;
    metrics_file.write_all(b"\n")?;
    println!("[rh-engine shadow] Metrics written to {}", metrics_path.display());
    println!(
        "[rh-engine shadow] Completed: logs={}, tape_records={}, hot_rpc={}",
        total_logs, tape_records_written, hot_thread_rpc_count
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


#[cfg(test)]
mod tests {
    use super::*;
    use rh_hotpath::event::NodeFullLog;
    use rh_replay::config::Config;
    use rh_replay::pipeline::Pipeline;
    use tempfile::tempdir;

    fn parse(args: &[&str]) -> Result<Cli, clap::Error> {
        let mut v = vec!["rh-engine"];
        v.extend_from_slice(args);
        Cli::try_parse_from(v)
    }

    const SHADOW_BASE: &[&str] = &[
        "shadow", "--watchlist", "w.json", "--tax-cache", "t.json", "--pair-persistence", "p.json",
        "--out-dir", "out",
    ];

    #[test]
    fn record_all_parses_only_on_shadow() {
        let mut ok = SHADOW_BASE.to_vec();
        ok.push("--record-all");
        let cli = parse(&ok).expect("shadow --record-all must parse");
        match cli.command {
            Commands::Shadow(a) => {
                assert!(a.record_all);
                assert_eq!(a.record_all_max_extra_estimates_per_sec, 500);
                assert!(!a.no_tape);
            }
            _ => panic!("expected shadow"),
        }
        // default: switch off
        match parse(SHADOW_BASE).unwrap().command {
            Commands::Shadow(a) => assert!(!a.record_all),
            _ => panic!(),
        }
        // capture / check-determinism must reject it at parse time
        assert!(parse(&[
            "capture", "--addresses", "a.json", "--out-dir", "o", "--duration-s", "1", "--record-all"
        ])
        .is_err());
        assert!(parse(&[
            "check-determinism", "--corpus", "c", "--decisions", "d", "--watchlist", "w",
            "--record-all"
        ])
        .is_err());
        // and the cap/no-tape flags are shadow-only too
        assert!(parse(&[
            "capture", "--addresses", "a.json", "--out-dir", "o", "--duration-s", "1", "--no-tape"
        ])
        .is_err());
        assert!(parse(&[
            "check-determinism", "--corpus", "c", "--decisions", "d", "--watchlist", "w",
            "--record-all-max-extra-estimates-per-sec", "5"
        ])
        .is_err());
    }

    fn sync_log(blk: u64, idx: u64, tx_index: u64, addr: [u8; 20]) -> NodeFullLog {
        let topic0 = hex_topic("1c411e9a96e071241c2f21f7726b17ae89e3cab4c78be50e062b03a9fffbbad1");
        let mut data = vec![0u8; 64];
        data[15] = 1; // reserve0 low bytes
        data[63] = 5;
        NodeFullLog {
            recv_ns: 1_000,
            parsed_ns: 2_000,
            block: blk,
            tx_hash: [0x11; 32],
            tx_index,
            log_index: idx,
            address: addr,
            topic0,
            removed: false,
            data_len: 64,
            topics: vec![topic0],
            data,
            block_hash: None,
        }
    }

    fn hex_topic(h: &str) -> [u8; 32] {
        let mut out = [0u8; 32];
        for i in 0..32 {
            out[i] = u8::from_str_radix(&h[2 * i..2 * i + 2], 16).unwrap();
        }
        out
    }

    fn proc_state(dir: &std::path::Path, record_all: bool) -> ProcState {
        ProcState {
            corpus_writer: CorpusWriter::from_path(dir.join("c.jsonl.gz"), None).unwrap(),
            decisions_writer: std::io::BufWriter::new(File::create(dir.join("d.jsonl")).unwrap()),
            hist_recv_to_parsed: Histogram::<u64>::new(3).unwrap(),
            hist_parsed_to_pipeline: Histogram::<u64>::new(3).unwrap(),
            hist_recv_to_gate: Histogram::<u64>::new(3).unwrap(),
            hist_recv_to_order: Histogram::<u64>::new(3).unwrap(),
            record_all,
            progress: BlockProgress::default(),
            touched_block: 0,
            #[cfg(feature = "tri3")]
            touched_block_ts: 0.0,
            touched_pools: Default::default(),
            #[cfg(feature = "tri3")]
            tri_ctx: None,
        }
    }

    fn tiny_watchlist(dir: &std::path::Path) -> rh_replay::types::RuntimeWatchlist {
        let a = format!("0x{}", "aa".repeat(20));
        let wl = serde_json::json!({
            "_meta": {}, "v3_onchain_fee_venues": [],
            "pools": { a.clone(): {
                "pool": a, "token0": format!("0x{:040x}", 1), "token1": format!("0x{:040x}", 2),
                "fee": null, "is_v3": false, "is_v4": false, "tick_spacing": null, "hooks": null,
                "usd_volume": 50000.0, "factory": null, "fee_bps": 30.0, "fee_ok": true,
                "venue": "uniswap_v2" },
              format!("0x{}", "cc".repeat(20)): {
                "pool": format!("0x{}", "cc".repeat(20)), "token0": format!("0x{:040x}", 5), "token1": format!("0x{:040x}", 6),
                "fee": 500, "is_v3": true, "is_v4": false, "tick_spacing": 60, "hooks": null,
                "usd_volume": 50000.0, "factory": null, "fee_bps": 5.0, "fee_ok": true,
                "venue": "uniswap_v3" },
              format!("0x{}", "bb".repeat(20)): {
                "pool": format!("0x{}", "bb".repeat(20)), "token0": format!("0x{:040x}", 3), "token1": format!("0x{:040x}", 4),
                "fee": null, "is_v3": false, "is_v4": false, "tick_spacing": null, "hooks": null,
                "usd_volume": 50000.0, "factory": null, "fee_bps": 30.0, "fee_ok": true,
                "venue": "uniswap_v2" }},
            "pair_index": []
        });
        let p = dir.join("wl.json");
        std::fs::write(&p, wl.to_string()).unwrap();
        load_watchlist(&p).unwrap()
    }

    fn run_one(record_all: bool) -> (String, serde_json::Value) {
        let dir = tempdir().unwrap();
        let wl = tiny_watchlist(dir.path());
        let cfg = Config::default();
        let mut pl = Pipeline::new(&cfg, &wl, None, TaxCache::default(), PairPersistenceTable::default(), Some(2000.0));
        let mut st = proc_state(dir.path(), record_all);
        process_log(&mut pl, &mut st, &sync_log(100, 4, 9, [0xaa; 20])).unwrap();
        st.decisions_writer.flush().unwrap();
        let line = std::fs::read_to_string(dir.path().join("d.jsonl")).unwrap();
        let doc = build_final_state(&pl, &wl, st.progress, &[], StopReason::Duration, 42);
        (line, doc)
    }

    #[test]
    fn decisions_line_has_pool_and_tx_index_only_with_record_all() {
        let (off, _) = run_one(false);
        let v: serde_json::Value = serde_json::from_str(off.trim()).unwrap();
        assert!(v.get("pool").is_none() && v.get("tx_index").is_none(), "{off}");
        let (on, _) = run_one(true);
        let v: serde_json::Value = serde_json::from_str(on.trim()).unwrap();
        assert_eq!(v["pool"], format!("0x{}", "aa".repeat(20)));
        assert_eq!(v["tx_index"], 9);
        assert_eq!(v["block"], 100);
        assert_eq!(v["logIndex"], 4);
    }

    #[test]
    fn final_state_has_all_fields_and_block_progress() {
        let (_, doc) = run_one(false);
        // block 100 was only partially processed (no later block seen): L = 99, flagged
        assert_eq!(doc["last_applied_block"], 99);
        assert_eq!(doc["last_block_complete"], false);
        assert_eq!(doc["partial_block"], 100);
        assert_eq!(doc["stop_reason"], "duration");
        assert_eq!(doc["final_state_written_at_ns"], 42);
        let p = &doc["pools"][format!("0x{}", "aa".repeat(20))];
        assert_eq!(p["venue"], "v2");
        assert_eq!(p["is_v4"], false);
        assert!(p["hooks"].is_null() && p["factory"].is_null());
        assert_eq!(p["last_applied_block"], 100);
        assert_eq!(p["log_index"], 4);
        assert_eq!(p["update_count"], 1);
        assert_eq!(p["reserve_source_block"], 100);
        assert!(p.get("reserve_from_snapshot").is_none());
        assert_eq!(p["reserve0"], "340282366920938463463374607431768211456"); // 1 << 128 (byte 15 of a 32-byte word)
        assert_eq!(p["reserve1"], "5");
    }

    #[test]
    fn block_progress_boundary_semantics() {
        let none = BlockProgress::default();
        assert_eq!(none.resolve(), (None, true, None));
        let done = BlockProgress { last_block: Some(10), boundary_seen: true };
        assert_eq!(done.resolve(), (Some(10), true, None));
        let part = BlockProgress { last_block: Some(10), boundary_seen: false };
        assert_eq!(part.resolve(), (Some(9), false, Some(10)));
    }

    #[test]
    fn no_tape_creates_no_file_and_default_does() {
        let d1 = tempdir().unwrap();
        assert!(open_tape(d1.path(), true).unwrap().is_none());
        assert!(!d1.path().join("tape.jsonl.gz").exists());
        let d2 = tempdir().unwrap();
        let t = open_tape(d2.path(), false).unwrap();
        assert!(t.is_some());
        assert!(d2.path().join("tape.jsonl.gz").exists());
        t.unwrap().finish().unwrap();
    }

    #[test]
    fn final_state_file_round_trips_gz() {
        use std::io::Read;
        let (_, doc) = run_one(false);
        let dir = tempdir().unwrap();
        let path = dir.path().join("final_state.json.gz");
        write_final_state(&path, &doc).unwrap();
        let mut s = String::new();
        flate2::read::GzDecoder::new(File::open(&path).unwrap())
            .read_to_string(&mut s)
            .unwrap();
        let back: serde_json::Value = serde_json::from_str(s.trim()).unwrap();
        assert_eq!(back, doc);
    }

    struct FakeIo {
        q: std::collections::VecDeque<(NodeFullLog, bool)>,
        now: Duration,
        stop: bool,
        ingest_stopped: bool,
    }
    impl IngestIo for FakeIo {
        fn recv(&mut self, timeout: Duration) -> IngestEvent {
            match self.q.pop_front() {
                Some((l, raise)) => {
                    if raise {
                        self.stop = true;
                    }
                    IngestEvent::Log(l)
                }
                None => {
                    self.now += timeout; // injected clock: no real sleeping
                    IngestEvent::Timeout
                }
            }
        }
        fn try_recv(&mut self) -> Option<IngestEvent> {
            self.q.pop_front().map(|(l, _)| IngestEvent::Log(l))
        }
        fn elapsed(&self) -> Duration {
            self.now
        }
        fn stop_requested(&self) -> bool {
            self.stop
        }
        fn stop_ingest(&mut self) {
            self.ingest_stopped = true;
        }
    }

    const A: [u8; 20] = [0xaa; 20];
    const B: [u8; 20] = [0xbb; 20];

    /// script entries: (block, logIndex, pool, raise_stop_after_delivery)
    fn run_script(script: &[(u64, u64, [u8; 20], bool)]) -> (serde_json::Value, FakeIo) {
        let dir = tempdir().unwrap();
        let wl = tiny_watchlist(dir.path());
        let cfg = Config::default();
        let mut pl = Pipeline::new(&cfg, &wl, None, TaxCache::default(), PairPersistenceTable::default(), Some(2000.0));
        let mut st = proc_state(dir.path(), false);
        let mut io = FakeIo {
            q: script.iter().map(|&(b, i, a, r)| (sync_log(b, i, 0, a), r)).collect(),
            now: Duration::ZERO,
            stop: false,
            ingest_stopped: false,
        };
        let (reason, err) = drive_ingest(&mut pl, &mut st, &mut io, None);
        assert!(err.is_none());
        assert_eq!(reason, StopReason::CtrlC);
        assert!(io.ingest_stopped);
        let touched: Vec<String> = st.touched_pools.iter().cloned().collect();
        let doc = build_final_state(&pl, &wl, st.progress, &touched, reason, 1);
        (doc, io)
    }

    fn pool(doc: &serde_json::Value, c: &str) -> serde_json::Value {
        doc["pools"][format!("0x{}", c.repeat(20))].clone()
    }

    #[test]
    fn loop_stop_mid_block_finishes_block_and_drops_boundary_log() {
        // (a) b10 x2, b11 x3 (stop raised after b11's 1st), then b12's 1st
        let (doc, io) = run_script(&[
            (10, 1, A, false), (10, 2, A, false),
            (11, 1, A, true), (11, 2, A, false), (11, 3, A, false),
            (12, 1, A, false), (12, 2, A, false), (13, 1, A, false),
        ]);
        assert_eq!(doc["last_applied_block"], 11);
        assert_eq!(doc["last_block_complete"], true);
        assert!(doc.get("partial_block").is_none());
        assert!(doc.get("partial_block_touched_pools").is_none());
        let p = pool(&doc, "aa");
        assert_eq!(p["update_count"], 5, "all 5 logs of b10/b11 applied, b12 not");
        assert_eq!(p["last_applied_block"], 11);
        assert_eq!(p["log_index"], 3);
        assert!(p.get("touched_in_partial_block").is_none());
        assert!(io.q.is_empty(), "boundary log and everything queued after it consumed (drain drops later blocks)");
        assert!(io.now < Duration::from_secs(1), "no waiting needed");
    }

    #[test]
    fn loop_stop_mid_block_without_boundary_is_partial() {
        // (b) b11's 3rd log and b12 never arrive: wait runs out on the injected clock
        let (doc, io) = run_script(&[
            (10, 1, A, false), (10, 2, B, false),
            (11, 1, A, true), (11, 2, A, false),
        ]);
        assert!(io.now >= Duration::from_secs(BOUNDARY_WAIT_S), "must wait the full boundary window");
        assert_eq!(doc["last_applied_block"], 10);
        assert_eq!(doc["last_block_complete"], false);
        assert_eq!(doc["partial_block"], 11);
        assert_eq!(doc["partial_block_touched_pools"], serde_json::json!([format!("0x{}", "aa".repeat(20))]));
        assert_eq!(pool(&doc, "aa")["touched_in_partial_block"], true);
        assert!(pool(&doc, "bb").get("touched_in_partial_block").is_none(), "bb untouched in b11");
        assert_eq!(pool(&doc, "aa")["update_count"], 3);
    }

    #[test]
    fn loop_stop_exactly_between_blocks() {
        // (c) stop raised after the last b11 log, before b12
        let (doc, io) = run_script(&[
            (10, 1, A, false),
            (11, 1, A, false), (11, 2, A, false), (11, 3, A, true),
            (12, 1, A, false),
        ]);
        assert_eq!(doc["last_applied_block"], 11);
        assert_eq!(doc["last_block_complete"], true);
        assert_eq!(pool(&doc, "aa")["update_count"], 4);
        assert_eq!(pool(&doc, "aa")["last_applied_block"], 11);
        assert!(io.q.is_empty());
    }

    #[test]
    fn census_flags_require_record_all() {
        let mut v = SHADOW_BASE.to_vec();
        v.extend_from_slice(&["--record-all-max-extra-estimates-per-sec", "7"]);
        assert!(parse(&v).is_err(), "cap without --record-all must be rejected");
        let mut v = SHADOW_BASE.to_vec();
        v.push("--census-eager-hooked");
        assert!(parse(&v).is_err(), "--census-eager-hooked without --record-all must be rejected");
        let mut v = SHADOW_BASE.to_vec();
        v.extend_from_slice(&["--record-all", "--census-eager-hooked", "--record-all-max-extra-estimates-per-sec", "7"]);
        match parse(&v).unwrap().command {
            Commands::Shadow(a) => {
                assert!(a.census_eager_hooked);
                assert_eq!(a.record_all_max_extra_estimates_per_sec, 7);
            }
            _ => panic!(),
        }
        // capture / check-determinism never see it
        assert!(parse(&["capture", "--addresses", "a", "--out-dir", "o", "--duration-s", "1", "--census-eager-hooked"]).is_err());
    }

    #[test]
    fn metrics_args_object_has_effective_settings() {
        let mut v = SHADOW_BASE.to_vec();
        v.extend_from_slice(&["--record-all", "--census-eager-hooked", "--no-tape", "--duration-s", "90", "--num-workers", "6", "--bootstrap-concurrency", "9"]);
        let a = match parse(&v).unwrap().command { Commands::Shadow(a) => a, _ => panic!() };
        let j = build_args_json(&a, "abc123");
        assert_eq!(j["record_all"], true);
        assert_eq!(j["census_eager_hooked"], true);
        assert_eq!(j["no_tape"], true);
        assert_eq!(j["duration_s"], 90);
        assert_eq!(j["num_workers"], 6);
        assert_eq!(j["bootstrap_concurrency"], 9);
        assert_eq!(j["watchlist"], "w.json");
        assert_eq!(j["watchlist_sha256"], "abc123");
        assert_eq!(j["record_all_max_extra_estimates_per_sec"], 500);
        assert_eq!(j["min_net_profit_usd"], 0.03);
        assert_eq!(j["min_effective_excess_bps"], 3.0);
        assert_eq!(j["max_pair_close_le1_frac"], 0.1);
        assert_eq!(j["skip_hooked_signals"], true);
        let sha = j["git_sha"].as_str().unwrap();
        assert!(sha == "unknown" || sha.len() == 40, "{sha}");
    }

    #[test]
    fn watchlist_sha256_matches_known_vector() {
        use sha2::{Digest, Sha256};
        // SHA-256("abc") from FIPS 180-2
        assert_eq!(
            format!("{:x}", Sha256::digest(b"abc")),
            "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
        );
    }

    #[test]
    fn census_flags_are_forwarded_to_pipeline() {
        let dir = tempdir().unwrap();
        let hooked = format!("0x{}", "d4".repeat(32));
        let t0 = format!("0x{:040x}", 1);
        let w = format!("0x{:040x}", 2);
        let v3 = format!("0x{}", "33".repeat(20));
        let wl_json = serde_json::json!({"_meta": {}, "v3_onchain_fee_venues": [], "pools": {
            v3.clone(): {"pool": v3, "token0": t0, "token1": w, "fee": 500, "is_v3": true, "is_v4": false,
                "tick_spacing": 10, "hooks": null, "usd_volume": 1.0e5, "factory": null, "fee_bps": 5.0, "fee_ok": true, "venue": "uniswap_v3"},
            hooked.clone(): {"pool": hooked, "token0": t0, "token1": w, "fee": 3000, "is_v3": false, "is_v4": true,
                "tick_spacing": 60, "hooks": "0x000000000000000000000000000000000000dead", "usd_volume": 1.0e5,
                "factory": null, "fee_bps": 30.0, "fee_ok": true, "venue": "uniswap_v4"}},
            "pair_index": [{"pair": [t0, w], "pools": [v3, hooked]}]});
        let p = dir.path().join("wl.json");
        std::fs::write(&p, wl_json.to_string()).unwrap();
        let wl = load_watchlist(&p).unwrap();
        let cfg = Config::default();
        let order = |extra: &[&str]| {
            let mut v = SHADOW_BASE.to_vec();
            v.extend_from_slice(extra);
            let a = match parse(&v).unwrap().command { Commands::Shadow(a) => a, _ => panic!() };
            let mut pl = Pipeline::new(&cfg, &wl, None, TaxCache::default(), PairPersistenceTable::default(), Some(2000.0));
            apply_census_flags(&mut pl, &a);
            (pl.live_eager_order(), pl.record_all.is_some())
        };
        let (off, ra_off) = order(&[]);
        let (on, ra_on) = order(&["--record-all", "--census-eager-hooked"]);
        let (only_ra, _) = order(&["--record-all"]);
        assert!(!ra_off && ra_on);
        assert_eq!(off.len(), 1);
        assert_eq!(only_ra, off);
        assert_eq!(on.len(), 2);
        assert_eq!(on[1], hooked);
    }

    #[test]
    fn final_state_contains_tick_verification_data_for_initialized_windows() {
        use rh_quote::LocalTickWindow;
        use rh_replay::window::LocalWindow;
        let dir = tempdir().unwrap();
        let wl = tiny_watchlist(dir.path());
        let cfg = Config::default();
        let mut pl = Pipeline::new(&cfg, &wl, None, TaxCache::default(), PairPersistenceTable::default(), Some(2000.0));
        let mut st = proc_state(dir.path(), false);
        // V3 Swap on pool cc: amount0, amount1, sqrtPriceX96 (= 1<<96), liquidity, tick = -30, ...
        let topic0 = hex_topic("c42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67");
        let mut data = vec![0u8; 160];
        data[64 + 31 - 12] = 1; // sqrtPriceX96 = 1 << 96
        data[96 + 31] = 5;      // liquidity 5
        for b in &mut data[128..160] { *b = 0xff; }
        data[159] = 0xe2;       // tick = -30 (int24 sign-extended)
        let log = NodeFullLog {
            recv_ns: 1, parsed_ns: 2, block: 7, tx_hash: [1; 32], tx_index: 0, log_index: 1,
            address: [0xcc; 20], topic0, removed: false, data_len: 160,
            topics: vec![topic0, [0u8; 32], [0u8; 32]], data, block_hash: None,
        };
        process_log(&mut pl, &mut st, &log).unwrap();
        let key = format!("0x{}", "cc".repeat(20));
        assert_eq!(pl.store.states.values().filter_map(|s| s.tick).collect::<Vec<_>>(), vec![-30]);
        let ticks: std::collections::BTreeMap<i32, i128> =
            [(-60, 11i128), (60, -22), (-15360, 33), (0, 44)].into_iter().collect();
        let win = LocalTickWindow { initialized: true, tick_spacing: 60, ticks, min_observed_tick: -20000, max_observed_tick: 20000, ..Default::default() };
        pl.lss.windows.insert(key.clone(), LocalWindow::new(win));
        let doc = build_final_state(&pl, &wl, st.progress, &[], StopReason::Duration, 1);
        let p = &doc["pools"][&key];
        assert_eq!(p["tick_spacing"], 60);
        let ts: Vec<i64> = p["tick_sample"].as_array().unwrap().iter().map(|v| v["tick"].as_i64().unwrap()).collect();
        assert_eq!(ts, vec![-60, -15360, 0, 60]); // below -30: -60,-15360 ; at-or-above: 0,60
        assert_eq!(p["tick_sample"][0]["liquidity_net"], "11");
        assert_eq!(p["bitmap_derived"], true);
        // floor(-30/60) = -1 -> center word -1; words -2,-1,0
        let bm = p["bitmap_sample"].as_object().unwrap();
        assert_eq!(bm.keys().cloned().collect::<std::collections::BTreeSet<_>>(),
                   ["-2", "-1", "0"].iter().map(|s| s.to_string()).collect());
        // word -1: compressed -1 (tick -60) -> bit 255 ; compressed -256 (tick -15360) -> bit 0
        let w: ruint::aliases::U256 = bm["-1"].as_str().unwrap().parse().unwrap();
        assert_eq!(w, (ruint::aliases::U256::from(1u8) << 255usize) | ruint::aliases::U256::from(1u8));
        // pool without a window gets none of these
        assert!(doc["pools"][format!("0x{}", "aa".repeat(20))].get("tick_sample").is_none());
    }
}
