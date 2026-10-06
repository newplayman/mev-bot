use clap::{Args, Parser, Subcommand};
use hdrhistogram::Histogram;
use rh_engine::corpus_writer::CorpusWriter;
use rh_engine::live_rpc::{LiveRpc, LiveRpcConfig};
use rh_engine::recording_rpc::RecordingRpc;
use rh_hotpath::event::HotpathEvent;
use rh_hotpath::node::{run_node_ingest, NodeIngestConfig};
use rh_hotpath::stats::LiveCounters;
use rh_replay::rpc::RpcClient;
use serde_json::json;
use std::fs::{self, File};
use std::io::Write;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use std::time::{Duration, Instant};

#[derive(Parser, Debug)]
#[command(
    name = "rh-engine",
    version,
    about = "Rust engine capture and live RPC ingest (P3-C3a)"
)]
pub struct Cli {
    #[command(subcommand)]
    pub command: Commands,
}

#[derive(Subcommand, Debug)]
pub enum Commands {
    /// Capture full logs from Nitro node and optionally record RPC probe calls
    Capture(CaptureArgs),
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
