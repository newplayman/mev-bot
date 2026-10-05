use alloy_primitives::{Address, B256};
use clap::{Args, Parser, Subcommand};
use crossbeam_channel::{bounded, select};
use rh_hotpath::clock::mono_ns;
use rh_hotpath::feed::{build_tls_client_config, connect_feed_ws, extract_signed_tx_slices};
use rh_hotpath::writer::init_out_dir;
use rh_hotpath::ws::{WebSocket, WsError, WsMessage};
use rh_preexec::cache::PersistentStateCache;
use rh_preexec::decoder::{decode_and_recover_tx, DecodedTx};
use rh_preexec::engine::{simulate_block, BlockSimReport, SimulationConfig, COMPILED_TOPICS};
use rh_preexec::metrics::{ActualNodeLog, MetricsAggregator};
use rh_preexec::rpc::NodeRpcClient;
use serde::{Deserialize, Serialize};
use std::collections::HashSet;
use std::fs;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use std::time::{Duration, Instant};

#[derive(Parser, Debug)]
#[command(
    name = "rh-preexec",
    version,
    about = "P5 spike: revm pre-execution of feed txs vs node logs (shadow only)"
)]
pub struct Cli {
    #[command(subcommand)]
    pub command: Commands,
}

#[derive(Subcommand, Debug)]
pub enum Commands {
    /// Run pre-execution spike
    Run(RunArgs),
}

#[derive(Args, Debug, Clone)]
pub struct RunArgs {
    /// Duration in minutes to run
    #[arg(long, default_value_t = 20.0)]
    pub minutes: f64,

    /// Path to JSON array of 0x-prefixed 20-byte hex addresses (or pool watchlist JSON)
    #[arg(long)]
    pub addresses_file: PathBuf,

    /// Output directory for summary.json
    #[arg(long)]
    pub out: PathBuf,

    /// Nitro node WebSocket JSON-RPC endpoint (for logs)
    #[arg(long, default_value = "ws://127.0.0.1:8548")]
    pub node_ws: String,

    /// Nitro node HTTP JSON-RPC endpoint (for state reads: getBalance, getCode, getStorageAt)
    #[arg(long, default_value = "http://127.0.0.1:8547")]
    pub node_http: String,

    /// Arbitrum sequencer feed WebSocket URL
    #[arg(long, default_value = "wss://feed.mainnet.chain.robinhood.com")]
    pub feed_url: String,

    /// Maximum RPC requests per second to local node
    #[arg(long, default_value_t = 2000)]
    pub max_rps_node: u64,

    /// Interval in seconds between live status output to stdout
    #[arg(long, default_value_t = 10)]
    pub stats_every_s: u64,

    /// Uniswap V4 PoolManager address (optional)
    #[arg(long)]
    pub v4_pool_manager: Option<String>,

    /// Chain ID (default 4663)
    #[arg(long, default_value_t = 4663)]
    pub chain_id: u64,
}

pub fn load_watchlist_addresses(path: &Path) -> anyhow::Result<HashSet<Address>> {
    let content = fs::read_to_string(path)
        .map_err(|e| anyhow::anyhow!("failed to read addresses file {}: {}", path.display(), e))?;
    let val: serde_json::Value = serde_json::from_str(&content)
        .map_err(|e| anyhow::anyhow!("invalid JSON in {}: {}", path.display(), e))?;

    let mut addrs = HashSet::new();

    if let Some(arr) = val.as_array() {
        for s in arr {
            if let Some(str_val) = s.as_str() {
                let parsed = str_val
                    .parse::<Address>()
                    .map_err(|e| anyhow::anyhow!("invalid address {}: {}", str_val, e))?;
                addrs.insert(parsed);
            }
        }
    } else if let Some(obj) = val.as_object() {
        if let Some(pools) = obj.get("pools").and_then(|p| p.as_object()) {
            for key in pools.keys() {
                if let Ok(parsed) = key.parse::<Address>() {
                    addrs.insert(parsed);
                }
            }
        } else if let Some(arr) = obj.get("addresses").and_then(|a| a.as_array()) {
            for s in arr {
                if let Some(str_val) = s.as_str() {
                    if let Ok(parsed) = str_val.parse::<Address>() {
                        addrs.insert(parsed);
                    }
                }
            }
        }
    }

    if addrs.is_empty() {
        anyhow::bail!(
            "No valid addresses found in addresses file {}",
            path.display()
        );
    }

    Ok(addrs)
}

#[derive(Serialize)]
struct NodeLogsFilter {
    address: Vec<String>,
    topics: [&'static [B256; 5]; 1],
}

#[derive(Serialize)]
struct NodeSubscribeRequest<'a> {
    jsonrpc: &'static str,
    id: u64,
    method: &'static str,
    params: (&'static str, &'a NodeLogsFilter),
}

#[derive(Deserialize)]
struct NodeFrameRaw {
    #[serde(default)]
    method: Option<String>,
    #[serde(default)]
    params: Option<NodeParamsRaw>,
}

#[derive(Deserialize)]
struct NodeParamsRaw {
    #[serde(default)]
    result: Option<NodeLogRaw>,
}

#[derive(Deserialize)]
struct NodeLogRaw {
    address: String,
    #[serde(rename = "blockNumber")]
    block_number: String,
    data: String,
    #[serde(rename = "logIndex")]
    log_index: String,
    #[serde(default)]
    removed: bool,
    topics: Vec<String>,
    #[serde(rename = "transactionHash")]
    transaction_hash: String,
}

fn parse_hex_u64(mut s: &str) -> Option<u64> {
    if let Some(stripped) = s.strip_prefix("0x").or_else(|| s.strip_prefix("0X")) {
        s = stripped;
    }
    if s.is_empty() {
        return Some(0);
    }
    u64::from_str_radix(s, 16).ok()
}

fn decode_hex_exact<const N: usize>(mut s: &str) -> Option<[u8; N]> {
    if let Some(stripped) = s.strip_prefix("0x").or_else(|| s.strip_prefix("0X")) {
        s = stripped;
    }
    if s.len() != N * 2 {
        return None;
    }
    let mut out = [0u8; N];
    let bytes = s.as_bytes();
    for i in 0..N {
        let hi = hex_nibble(bytes[i * 2])?;
        let lo = hex_nibble(bytes[i * 2 + 1])?;
        out[i] = (hi << 4) | lo;
    }
    Some(out)
}

fn hex_nibble(b: u8) -> Option<u8> {
    match b {
        b'0'..=b'9' => Some(b - b'0'),
        b'a'..=b'f' => Some(b - b'a' + 10),
        b'A'..=b'F' => Some(b - b'A' + 10),
        _ => None,
    }
}

fn parse_node_log_event(raw: &str, recv_ns: u64) -> Option<ActualNodeLog> {
    let frame: NodeFrameRaw = serde_json::from_str(raw).ok()?;
    if frame.method.as_deref() != Some("eth_subscription") {
        return None;
    }
    let result = frame.params?.result?;
    if result.removed {
        return None;
    }

    let block = parse_hex_u64(&result.block_number)?;
    let log_index = parse_hex_u64(&result.log_index)?;
    let tx_hash = decode_hex_exact::<32>(&result.transaction_hash)?;
    let address = decode_hex_exact::<20>(&result.address)?;

    let mut topics = Vec::with_capacity(result.topics.len());
    for t_str in &result.topics {
        let t_bytes = decode_hex_exact::<32>(t_str)?;
        topics.push(t_bytes);
    }
    let topic0 = *topics.first()?;

    let data_hex = result.data.trim_start_matches("0x").trim_start_matches("0X");
    let data = alloy_primitives::hex::decode(data_hex).ok()?;

    Some(ActualNodeLog {
        recv_ns,
        block,
        tx_hash,
        log_index,
        address,
        topic0,
        topics,
        data,
    })
}

#[derive(Deserialize)]
struct FeedFrameBorrowed<'a> {
    #[serde(default, borrow)]
    messages: Option<Vec<FeedMessageBorrowed<'a>>>,
}

#[derive(Deserialize)]
struct FeedMessageBorrowed<'a> {
    #[serde(rename = "sequenceNumber")]
    sequence_number: u64,
    #[serde(default, borrow)]
    message: Option<FeedInnerMessage<'a>>,
}

#[derive(Deserialize)]
struct FeedInnerMessage<'a> {
    #[serde(default, borrow)]
    message: Option<FeedPayload<'a>>,
}

#[derive(Deserialize)]
struct FeedPayload<'a> {
    #[serde(default)]
    header: Option<FeedHeader>,
    #[serde(rename = "l2Msg", default)]
    l2_msg: Option<&'a str>,
}

#[derive(Deserialize)]
struct FeedHeader {
    #[serde(rename = "blockNumber", default)]
    block_number: Option<u64>,
    #[serde(default)]
    timestamp: Option<u64>,
    #[serde(rename = "baseFeeL1", default)]
    base_fee_l1: Option<u64>,
}

struct BlockSimTask {
    sequence_number: u64,
    l1_block_number: u64,
    timestamp: u64,
    basefee: u64,
    t_feed_recv_ns: u64,
    txs: Vec<DecodedTx>,
}

fn main() -> anyhow::Result<()> {
    let _ = rustls::crypto::ring::default_provider().install_default();

    let cli = Cli::parse();
    match cli.command {
        Commands::Run(args) => run_spike(args),
    }
}

fn run_spike(args: RunArgs) -> anyhow::Result<()> {
    // Constraint: Never write outside --out; 0700 dir, refuse if non-empty
    init_out_dir(&args.out)?;

    let watchlist = load_watchlist_addresses(&args.addresses_file)?;
    println!(
        "[rh-preexec] Loaded {} watchlist addresses from {}",
        watchlist.len(),
        args.addresses_file.display()
    );

    let v4_pool_manager = args
        .v4_pool_manager
        .as_deref()
        .and_then(|s| s.parse::<Address>().ok());

    let stop_flag = Arc::new(AtomicBool::new(false));

    // Register Ctrl-C handler
    {
        let stop_clone = stop_flag.clone();
        let _ = ctrlc::set_handler(move || {
            eprintln!("\n[rh-preexec] Received interrupt signal, stopping gracefully...");
            stop_clone.store(true, Ordering::Relaxed);
        });
    }

    let (sim_task_tx, sim_task_rx) = bounded::<BlockSimTask>(1024);
    let (sim_report_tx, sim_report_rx) = bounded::<BlockSimReport>(1024);
    let (node_log_tx, node_log_rx) = bounded::<ActualNodeLog>(8192);

    let cache = Arc::new(PersistentStateCache::new());
    let rpc_client = NodeRpcClient::new(args.node_http.clone(), args.max_rps_node);

    // 1. Spawn Simulation Worker Thread
    let sim_handle = {
        let stop_flag = stop_flag.clone();
        let cache = cache.clone();
        let rpc = rpc_client.clone();
        let watchlist = watchlist.clone();
        let chain_id = args.chain_id;

        std::thread::Builder::new()
            .name("sim_worker".to_string())
            .spawn(move || {
                while !stop_flag.load(Ordering::Relaxed) {
                    match sim_task_rx.recv_timeout(Duration::from_millis(100)) {
                        Ok(task) => {
                            let cfg = SimulationConfig {
                                sequence_number: task.sequence_number,
                                l1_block_number: task.l1_block_number,
                                timestamp: task.timestamp,
                                basefee: task.basefee,
                                t_feed_recv_ns: task.t_feed_recv_ns,
                                watchlist: &watchlist,
                                v4_pool_manager,
                                chain_id,
                            };
                            let report =
                                simulate_block(cfg, &task.txs, cache.clone(), Some(rpc.clone()));
                            let _ = sim_report_tx.send(report);
                        }
                        Err(crossbeam_channel::RecvTimeoutError::Timeout) => continue,
                        Err(crossbeam_channel::RecvTimeoutError::Disconnected) => break,
                    }
                }
            })?
    };

    // 2. Spawn Feed Ingest Thread
    let feed_handle = {
        let stop_flag = stop_flag.clone();
        let feed_url = args.feed_url.clone();
        let sim_task_tx = sim_task_tx;

        std::thread::Builder::new()
            .name("feed_ingest".to_string())
            .spawn(move || {
                let tls_config = match build_tls_client_config(&[]) {
                    Ok(c) => c,
                    Err(e) => {
                        eprintln!("[feed FATAL] Failed to build TLS config: {}", e);
                        return;
                    }
                };

                while !stop_flag.load(Ordering::Relaxed) {
                    match connect_feed_ws(&feed_url, tls_config.clone()) {
                        Ok(mut ws) => {
                            let _ = ws.set_nodelay(true);
                            let _ = ws.set_read_timeout(Some(Duration::from_millis(500)));

                            while !stop_flag.load(Ordering::Relaxed) {
                                let msg = match ws.read_message() {
                                    Ok(m) => m,
                                    Err(WsError::Io(ref e))
                                        if e.kind() == std::io::ErrorKind::WouldBlock
                                            || e.kind() == std::io::ErrorKind::TimedOut =>
                                    {
                                        continue;
                                    }
                                    Err(_) => break,
                                };

                                let t_recv = mono_ns();
                                if let WsMessage::Text(text, _) = msg {
                                    if let Ok(frame) =
                                        serde_json::from_str::<FeedFrameBorrowed>(&text)
                                    {
                                        if let Some(messages) = frame.messages {
                                            for msg in messages {
                                                let seq = msg.sequence_number;
                                                if let Some(payload) =
                                                    msg.message.and_then(|m| m.message)
                                                {
                                                    let l1_block = payload
                                                        .header
                                                        .as_ref()
                                                        .and_then(|h| h.block_number)
                                                        .unwrap_or(0);
                                                    let ts = payload
                                                        .header
                                                        .as_ref()
                                                        .and_then(|h| h.timestamp)
                                                        .unwrap_or(0);
                                                    let basefee = payload
                                                        .header
                                                        .as_ref()
                                                        .and_then(|h| h.base_fee_l1)
                                                        .unwrap_or(100_000_000);

                                                    if let Some(l2_msg_b64) = payload.l2_msg {
                                                        if let Ok(raw_bytes) =
                                                            base64::Engine::decode(
                                                                &base64::engine::general_purpose::STANDARD,
                                                                l2_msg_b64,
                                                            )
                                                        {
                                                            let mut tx_slices = Vec::new();
                                                            extract_signed_tx_slices(
                                                                &raw_bytes,
                                                                0,
                                                                &mut tx_slices,
                                                            );

                                                            let mut decoded_txs = Vec::new();
                                                            for raw_tx in tx_slices {
                                                                if let Ok(dtx) =
                                                                    decode_and_recover_tx(raw_tx)
                                                                {
                                                                    decoded_txs.push(dtx);
                                                                }
                                                            }

                                                            let task = BlockSimTask {
                                                                sequence_number: seq,
                                                                l1_block_number: l1_block,
                                                                timestamp: ts,
                                                                basefee,
                                                                t_feed_recv_ns: t_recv,
                                                                txs: decoded_txs,
                                                            };
                                                            let _ = sim_task_tx.try_send(task);
                                                        }
                                                    }
                                                }
                                            }
                                        }
                                    }
                                }
                            }
                        }
                        Err(_) => {
                            std::thread::sleep(Duration::from_millis(500));
                        }
                    }
                }
            })?
    };

    // 3. Spawn Node Log Ingest Thread
    let node_handle = {
        let stop_flag = stop_flag.clone();
        let node_ws = args.node_ws.clone();
        let watchlist_strs: Vec<String> = watchlist.iter().map(|a| format!("{:#x}", a)).collect();
        let node_log_tx = node_log_tx;

        std::thread::Builder::new()
            .name("node_ingest".to_string())
            .spawn(move || {
                while !stop_flag.load(Ordering::Relaxed) {
                    match WebSocket::connect(&node_ws, &[], None, false) {
                        Ok(mut ws) => {
                            let _ = ws.set_nodelay(true);
                            let _ = ws.set_read_timeout(Some(Duration::from_millis(500)));

                            let sub_req = NodeSubscribeRequest {
                                jsonrpc: "2.0",
                                id: 1,
                                method: "eth_subscribe",
                                params: (
                                    "logs",
                                    &NodeLogsFilter {
                                        address: watchlist_strs.clone(),
                                        topics: [&COMPILED_TOPICS],
                                    },
                                ),
                            };

                            if let Ok(json) = serde_json::to_string(&sub_req) {
                                let _ = ws.write_text(&json);
                            }

                            while !stop_flag.load(Ordering::Relaxed) {
                                let msg = match ws.read_message() {
                                    Ok(m) => m,
                                    Err(WsError::Io(ref e))
                                        if e.kind() == std::io::ErrorKind::WouldBlock
                                            || e.kind() == std::io::ErrorKind::TimedOut =>
                                    {
                                        continue;
                                    }
                                    Err(_) => break,
                                };

                                let t_recv = mono_ns();
                                if let WsMessage::Text(text, _) = msg {
                                    if let Some(log) = parse_node_log_event(&text, t_recv) {
                                        let _ = node_log_tx.try_send(log);
                                    }
                                }
                            }
                        }
                        Err(_) => {
                            std::thread::sleep(Duration::from_millis(500));
                        }
                    }
                }
            })?
    };

    // 4. Coordinator / Aggregator Main Loop
    let mut aggregator = MetricsAggregator::new();
    let duration = Duration::from_secs_f64(args.minutes * 60.0);
    let start_time = Instant::now();
    let mut last_stats_print = Instant::now();
    let stats_interval = Duration::from_secs(args.stats_every_s.max(1));

    println!(
        "[rh-preexec] Started pre-execution spike for {:.1} minutes. Node HTTP: {}, Feed: {}",
        args.minutes, args.node_http, args.feed_url
    );

    while !stop_flag.load(Ordering::Relaxed) && start_time.elapsed() < duration {
        select! {
            recv(sim_report_rx) -> msg => {
                if let Ok(report) = msg {
                    aggregator.record_block_report(report);
                }
            }
            recv(node_log_rx) -> msg => {
                if let Ok(log) = msg {
                    aggregator.record_node_log(log);
                }
            }
            default(Duration::from_millis(50)) => {}
        }

        if last_stats_print.elapsed() >= stats_interval {
            last_stats_print = Instant::now();
            let elapsed_s = start_time.elapsed().as_secs();
            let total_blocks = aggregator.simulated_blocks.len();
            let total_sim_txs = aggregator.all_sim_latencies_us.len();
            let pred_logs: usize = aggregator.predicted_logs_by_tx.values().map(|v| v.len()).sum();
            let node_logs: usize = aggregator.node_logs_by_tx.values().map(|v| v.len()).sum();
            let rpc_misses = aggregator.total_rpc_misses;

            println!(
                "[rh-preexec] Elapsed: {}s | Blks: {} | SimTxs: {} | PredLogs: {} | NodeLogs: {} | RPC Misses: {}",
                elapsed_s, total_blocks, total_sim_txs, pred_logs, node_logs, rpc_misses
            );
        }
    }

    // Graceful shutdown
    stop_flag.store(true, Ordering::Relaxed);
    println!("[rh-preexec] Shutting down worker threads...");

    let _ = feed_handle.join();
    let _ = node_handle.join();
    let _ = sim_handle.join();

    // Drain remaining messages in channels
    while let Ok(report) = sim_report_rx.try_recv() {
        aggregator.record_block_report(report);
    }
    while let Ok(log) = node_log_rx.try_recv() {
        aggregator.record_node_log(log);
    }

    // Generate summary
    let summary = aggregator.generate_summary(cache.stale_cache_incidents());
    let summary_path = args.out.join("summary.json");
    let summary_json = serde_json::to_string_pretty(&summary)?;
    fs::write(&summary_path, summary_json)?;

    println!("\n========================================================");
    println!("       P5 SPIKE SUMMARY REPORT (SHADOW ONLY)             ");
    println!("========================================================");
    println!("Summary file written to: {}", summary_path.display());
    println!("Total Simulated Blocks:  {}", summary.total_simulated_blocks);
    println!("Total Simulated Txs:     {}", summary.total_simulated_txs);
    println!("Predicted Watchlist Logs: {}", summary.total_predicted_watchlist_logs);
    println!("Node Watchlist Logs:     {}", summary.total_node_watchlist_logs);
    println!("Matched Logs:            {}", summary.matched_logs);
    println!("Mismatched Logs:         {}", summary.mismatched_logs);
    println!("Match Rate:              {:.2}%", summary.match_rate_pct);
    println!("Total RPC Misses:        {}", summary.rpc_miss_count_total);
    println!(
        "Lead After Sim (ms):     p10={:.2}, p50={:.2}, p90={:.2}, p99={:.2}",
        summary.lead_after_sim_ms.p10_ms,
        summary.lead_after_sim_ms.p50_ms,
        summary.lead_after_sim_ms.p90_ms,
        summary.lead_after_sim_ms.p99_ms
    );
    println!(
        "Sim Latency (us):        warm_p50={:.1}, warm_p90={:.1} | cold_p50={:.1}, cold_p90={:.1}",
        summary.sim_latency_warm.p50_us,
        summary.sim_latency_warm.p90_us,
        summary.sim_latency_cold.p50_us,
        summary.sim_latency_cold.p90_us
    );
    println!("Stale Cache Incidents:   {}", summary.stale_cache_incidents);
    println!("Verdict:                 {}", summary.verdict);
    println!("Verdict Detail:          {}", summary.verdict_detail);
    println!("========================================================\n");

    Ok(())
}
