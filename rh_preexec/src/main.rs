use alloy_primitives::{Address, B256};
use clap::{Args, Parser, Subcommand};
use crossbeam_channel::{bounded, select};
use rh_hotpath::clock::mono_ns;
use rh_hotpath::feed::{build_tls_client_config, connect_feed_ws, extract_signed_tx_slices};
use rh_hotpath::writer::init_out_dir;
use rh_hotpath::ws::{WebSocket, WsError, WsMessage};
use rh_preexec::cache::{
    apply_prestate_diff, prefetch_touched_state, PersistentStateCache, RecentTouchedHistory,
};
use rh_preexec::decoder::{decode_and_recover_tx, DecodedTx};
use rh_preexec::engine::{simulate_block, BlockSimReport, SimulationConfig, COMPILED_TOPICS};
use rh_preexec::guard::{BacklogDecision, BacklogGuard, BacklogGuardConfig};
use rh_preexec::metrics::{ActualNodeLog, MetricsAggregator};
use rh_preexec::rpc::{NodeHeadTracker, NodeRpcClient, RpcError};
use serde::{Deserialize, Serialize};
use std::collections::HashSet;
use std::fs::{self, File};
use std::io::{BufRead, BufReader};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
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
    /// Run pre-execution spike online against sequencer feed and local node
    Run(RunArgs),
    /// Replay pre-execution offline with recorded feed frames, node logs, and prestate diffs
    Replay(ReplayArgs),
    /// Offline correctness check against a recorded P5 fixture
    FixtureCheck(FixtureCheckArgs),
}

#[derive(Args, Debug, Clone)]
pub struct FixtureCheckArgs {
    /// Path to recorded fixture file (.jsonl or .jsonl.gz)
    #[arg(long)]
    pub fixture: PathBuf,

    /// Output directory for summary.json and mismatches.jsonl (optional)
    #[arg(long)]
    pub out: Option<PathBuf>,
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

    /// State cache source: "rpc" (query on miss) or "trace" (maintain via debug_traceBlockByNumber)
    #[arg(long, default_value = "rpc")]
    pub state_source: String,

    /// Maximum simulation backlog blocks (head - next_block) before skipping ahead (default 8)
    #[arg(long, default_value_t = 8)]
    pub max_backlog_blocks: u64,
}

#[derive(Args, Debug, Clone)]
pub struct ReplayArgs {
    /// Path to recorded feed frames file (JSONL)
    #[arg(long)]
    pub feed_frames: PathBuf,

    /// Path to recorded actual node logs file (JSONL)
    #[arg(long)]
    pub node_logs: PathBuf,

    /// Path to prestate diffs file (JSON or JSONL), optional
    #[arg(long)]
    pub prestate_diffs: Option<PathBuf>,

    /// Path to JSON array of watchlist addresses (optional, inferred from node logs if omitted)
    #[arg(long)]
    pub addresses_file: Option<PathBuf>,

    /// Output directory for summary.json
    #[arg(long, default_value = "./replay_out")]
    pub out: PathBuf,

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

#[derive(Serialize)]
struct NodeSubscribeSimpleRequest {
    jsonrpc: &'static str,
    id: u64,
    method: &'static str,
    params: [&'static str; 1],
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
    #[serde(rename = "blockNumber", default)]
    block_number: Option<String>,
    #[serde(default)]
    data: String,
    #[serde(rename = "logIndex", default)]
    log_index: Option<String>,
    #[serde(default)]
    removed: bool,
    #[serde(default)]
    topics: Vec<String>,
    #[serde(rename = "transactionHash", default)]
    transaction_hash: Option<String>,
}

#[derive(Deserialize)]
struct NewHeadRaw {
    #[serde(default)]
    number: Option<String>,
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

pub fn parse_node_log_event(raw: &str, recv_ns: u64) -> Option<ActualNodeLog> {
    // 1. Try ActualNodeLog direct JSON format
    if let Ok(direct) = serde_json::from_str::<ActualNodeLog>(raw) {
        return Some(direct);
    }

    // 2. Try JSON-RPC eth_subscription frame
    if let Ok(frame) = serde_json::from_str::<NodeFrameRaw>(raw) {
        if frame.method.as_deref() == Some("eth_subscription") {
            if let Some(result) = frame.params.and_then(|p| p.result) {
                if !result.removed {
                    let block = result.block_number.as_deref().and_then(parse_hex_u64)?;
                    let log_index = result.log_index.as_deref().and_then(parse_hex_u64)?;
                    let tx_hash = result
                        .transaction_hash
                        .as_deref()
                        .and_then(decode_hex_exact::<32>)?;
                    let address = decode_hex_exact::<20>(&result.address)?;

                    let mut topics = Vec::with_capacity(result.topics.len());
                    for t_str in &result.topics {
                        let t_bytes = decode_hex_exact::<32>(t_str)?;
                        topics.push(t_bytes);
                    }
                    let topic0 = *topics.first()?;

                    let data_hex = result.data.trim_start_matches("0x").trim_start_matches("0X");
                    let data = alloy_primitives::hex::decode(data_hex).ok()?;

                    return Some(ActualNodeLog {
                        recv_ns,
                        block,
                        tx_hash,
                        log_index,
                        address,
                        topic0,
                        topics,
                        data,
                    });
                }
            }
        }
    }

    // 3. Try raw log object
    if let Ok(result) = serde_json::from_str::<NodeLogRaw>(raw) {
        let block = result.block_number.as_deref().and_then(parse_hex_u64).unwrap_or(0);
        let log_index = result.log_index.as_deref().and_then(parse_hex_u64).unwrap_or(0);
        let tx_hash = result
            .transaction_hash
            .as_deref()
            .and_then(decode_hex_exact::<32>)?;
        let address = decode_hex_exact::<20>(&result.address)?;

        let mut topics = Vec::with_capacity(result.topics.len());
        for t_str in &result.topics {
            let t_bytes = decode_hex_exact::<32>(t_str)?;
            topics.push(t_bytes);
        }
        let topic0 = *topics.first()?;

        let data_hex = result.data.trim_start_matches("0x").trim_start_matches("0X");
        let data = alloy_primitives::hex::decode(data_hex).ok()?;

        return Some(ActualNodeLog {
            recv_ns,
            block,
            tx_hash,
            log_index,
            address,
            topic0,
            topics,
            data,
        });
    }

    None
}

fn parse_new_head_event(raw: &str) -> Option<u64> {
    let v: serde_json::Value = serde_json::from_str(raw).ok()?;
    if v.get("method").and_then(|m| m.as_str()) == Some("eth_subscription") {
        let result = v.get("params").and_then(|p| p.get("result"))?;
        let head: NewHeadRaw = serde_json::from_value(result.clone()).ok()?;
        return head.number.as_deref().and_then(parse_hex_u64);
    }
    None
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

pub struct BlockSimTask {
    pub sequence_number: u64,
    pub l1_block_number: u64,
    pub timestamp: u64,
    pub basefee: u64,
    pub t_feed_recv_ns: u64,
    pub txs: Vec<DecodedTx>,
}

fn main() -> anyhow::Result<()> {
    let _ = rustls::crypto::ring::default_provider().install_default();

    let cli = Cli::parse();
    match cli.command {
        Commands::Run(args) => run_spike(args),
        Commands::Replay(args) => run_replay(args),
        Commands::FixtureCheck(args) => {
            rh_preexec::fixture::run_fixture_check(&args.fixture, args.out.as_deref())
                .map(|_| ())
        }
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
    let (new_head_tx, new_head_rx) = bounded::<u64>(128);
    let (skipped_parent_tx, skipped_parent_rx) = bounded::<u64>(1024);
    let (skipped_backlog_tx, skipped_backlog_rx) = bounded::<u64>(1024);

    let backlog_guard = Arc::new(BacklogGuard::new(BacklogGuardConfig {
        max_backlog_blocks: args.max_backlog_blocks,
        max_history_blocks: 100,
    }));

    let cache = Arc::new(PersistentStateCache::new());
    let rpc_client = NodeRpcClient::new(args.node_http.clone(), args.max_rps_node);
    let head_tracker = Arc::new(NodeHeadTracker::new());
    let touched_history = Arc::new(RecentTouchedHistory::new());

    // Warm cache at startup for watchlist pools and tokens
    if let Ok(latest_blk) = rpc_client.eth_block_number() {
        head_tracker.update_head(latest_blk, mono_ns());
        println!(
            "[rh-preexec] Warming cache for {} watchlist contracts at block {}...",
            watchlist.len(),
            latest_blk
        );
        match rpc_client.warm_pool_contracts(&cache, &watchlist, latest_blk) {
            Ok(count) => println!("[rh-preexec] Warmed {} contract entries in cache", count),
            Err(e) => eprintln!("[rh-preexec] Cache warming warning: {}", e),
        }
    }

    // State source tracking
    let state_source_requested = args.state_source.to_lowercase();
    let state_source_effective = Arc::new(parking_lot::RwLock::new(
        if state_source_requested == "trace" {
            "trace".to_string()
        } else {
            "rpc".to_string()
        },
    ));
    let trace_failures_count = Arc::new(AtomicU64::new(0));

    // 1. Spawn Simulation Worker Thread
    let sim_handle = {
        let stop_flag = stop_flag.clone();
        let cache = cache.clone();
        let rpc = rpc_client.clone();
        let watchlist = watchlist.clone();
        let chain_id = args.chain_id;
        let head_tracker = head_tracker.clone();
        let touched_history = touched_history.clone();
        let skipped_parent_tx = skipped_parent_tx;
        let skipped_backlog_tx = skipped_backlog_tx;
        let backlog_guard = backlog_guard.clone();

        std::thread::Builder::new()
            .name("sim_worker".to_string())
            .spawn(move || {
                'worker_loop: while !stop_flag.load(Ordering::Relaxed) {
                    match sim_task_rx.recv_timeout(Duration::from_millis(100)) {
                        Ok(task) => {
                            let mut cur_task = task;
                            'backlog_eval: loop {
                                let current_head = head_tracker.latest_head();
                                match backlog_guard.evaluate(current_head, cur_task.sequence_number) {
                                    BacklogDecision::Simulate => {
                                        break 'backlog_eval;
                                    }
                                    BacklogDecision::SkipBacklog { backlog: _, target_head } => {
                                        let _ = skipped_backlog_tx.send(cur_task.sequence_number);
                                        let mut found_next = false;
                                        while let Ok(buffered_task) = sim_task_rx.try_recv() {
                                            if buffered_task.sequence_number < target_head {
                                                backlog_guard.skipped_backlog_blocks.fetch_add(1, Ordering::Relaxed);
                                                let _ = skipped_backlog_tx.send(buffered_task.sequence_number);
                                            } else {
                                                cur_task = buffered_task;
                                                found_next = true;
                                                break;
                                            }
                                        }
                                        if !found_next {
                                            continue 'worker_loop;
                                        }
                                    }
                                    BacklogDecision::SkipStale { age: _ } => {
                                        let _ = skipped_backlog_tx.send(cur_task.sequence_number);
                                        continue 'worker_loop;
                                    }
                                }
                            }
                            let task = cur_task;

                            let parent_block = if task.sequence_number > 0 {
                                task.sequence_number - 1
                            } else {
                                0
                            };

                            let parent_ready_lag_ns = if parent_block > 0 {
                                // Nitro path-scheme non-archive node rule:
                                // Pin reads ONLY after node has reported parent_block via newHeads
                                let (ready, maybe_ts) = head_tracker
                                    .wait_for_head(parent_block, Duration::from_millis(150));
                                if !ready {
                                    // Node hasn't processed parent_block within 150ms bound.
                                    // Skip block N to prevent "historical state not available" errors.
                                    let _ = skipped_parent_tx.send(task.sequence_number);
                                    continue;
                                }
                                maybe_ts.map(|ts| (ts as i64) - (task.t_feed_recv_ns as i64))
                            } else {
                                None
                            };

                            // Prefetch accounts & slots touched by previous K=20 blocks
                            prefetch_touched_state(&cache, &rpc, &touched_history, parent_block);

                            let cfg = SimulationConfig {
                                sequence_number: task.sequence_number,
                                l1_block_number: task.l1_block_number,
                                timestamp: task.timestamp,
                                basefee: task.basefee,
                                t_feed_recv_ns: task.t_feed_recv_ns,
                                parent_ready_lag_ns,
                                watchlist: &watchlist,
                                v4_pool_manager,
                                chain_id,
                            };
                            let report =
                                simulate_block(cfg, &task.txs, cache.clone(), Some(rpc.clone()));

                            // Record touched keys into K=20 history
                            touched_history.record_block_touched(
                                report.touched_accounts.iter().copied().collect(),
                                report.touched_slots.iter().copied().collect(),
                                20,
                            );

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
        let new_head_tx = new_head_tx.clone();
        let head_tracker = head_tracker.clone();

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

                            let head_sub = NodeSubscribeSimpleRequest {
                                jsonrpc: "2.0",
                                id: 2,
                                method: "eth_subscribe",
                                params: ["newHeads"],
                            };
                            if let Ok(json) = serde_json::to_string(&head_sub) {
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
                                        let blk = log.block;
                                        head_tracker.update_head(blk, t_recv);
                                        let _ = node_log_tx.try_send(log);
                                        let _ = new_head_tx.try_send(blk);
                                    } else if let Some(blk) = parse_new_head_event(&text) {
                                        head_tracker.update_head(blk, t_recv);
                                        let _ = new_head_tx.try_send(blk);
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


    // 4. Trace Maintenance Worker (runs when state_source == trace)
    let trace_handle = {
        let stop_flag = stop_flag.clone();
        let cache = cache.clone();
        let rpc = rpc_client.clone();
        let state_source_eff = state_source_effective.clone();
        let trace_failures = trace_failures_count.clone();

        std::thread::Builder::new()
            .name("trace_worker".to_string())
            .spawn(move || {
                let mut last_traced_block = 0u64;
                let mut method_not_found_logged = false;

                while !stop_flag.load(Ordering::Relaxed) {
                    if state_source_eff.read().as_str() != "trace" {
                        std::thread::sleep(Duration::from_millis(200));
                        continue;
                    }

                    match new_head_rx.recv_timeout(Duration::from_millis(100)) {
                        Ok(blk) => {
                            if blk <= last_traced_block {
                                continue;
                            }
                            last_traced_block = blk;

                            // Call debug_traceBlockByNumber once per block, timeout 500 ms
                            match rpc.debug_trace_block_prestate_diff(blk, Duration::from_millis(500)) {
                                Ok(diff) => {
                                    let _ = apply_prestate_diff(&cache, &diff, blk);
                                }
                                Err(RpcError::MethodNotFound(msg)) => {
                                    if !method_not_found_logged {
                                        method_not_found_logged = true;
                                        eprintln!(
                                            "[rh-preexec] debug_traceBlockByNumber method not found: {}. Marking state_source_effective=rpc and falling back.",
                                            msg
                                        );
                                    }
                                    *state_source_eff.write() = "rpc".to_string();
                                }
                                Err(e) => {
                                    trace_failures.fetch_add(1, Ordering::Relaxed);
                                    eprintln!(
                                        "[rh-preexec] debug_traceBlockByNumber failed for block {}: {}. Falling back to invalidate cache.",
                                        blk, e
                                    );
                                    cache.invalidate_all();
                                }
                            }
                        }
                        Err(crossbeam_channel::RecvTimeoutError::Timeout) => continue,
                        Err(crossbeam_channel::RecvTimeoutError::Disconnected) => break,
                    }
                }
            })?
    };

    // 5. Coordinator / Aggregator Main Loop
    let mut aggregator = MetricsAggregator::new();
    let duration = Duration::from_secs_f64(args.minutes * 60.0);
    let start_time = Instant::now();
    let mut last_stats_print = Instant::now();
    let stats_interval = Duration::from_secs(args.stats_every_s.max(1));

    println!(
        "[rh-preexec] Started pre-execution spike for {:.1} minutes. State source: {} | Node HTTP: {} | Feed: {}",
        args.minutes, args.state_source, args.node_http, args.feed_url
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
            recv(skipped_parent_rx) -> _ => {
                aggregator.record_skipped_parent_not_ready();
            }
            recv(skipped_backlog_rx) -> _ => {
                aggregator.record_skipped_backlog_block();
            }
            default(Duration::from_millis(50)) => {}
        }

        if last_stats_print.elapsed() >= stats_interval {
            last_stats_print = Instant::now();
            let elapsed_s = start_time.elapsed().as_secs();
            let total_blocks = aggregator.simulated_blocks.len();
            let skipped_parent = aggregator.skipped_parent_not_ready;
            let skipped_backlog = aggregator.skipped_backlog_blocks;
            let total_sim_txs = aggregator.all_sim_latencies_us.len();
            let pred_logs: usize = aggregator.predicted_logs_by_tx.values().map(|v| v.len()).sum();
            let node_logs: usize = aggregator.node_logs_by_tx.values().map(|v| v.len()).sum();
            let rpc_misses = aggregator.total_rpc_misses;
            let stale_txs = aggregator.txs_with_stale_slot_reads;

            println!(
                "[rh-preexec] Elapsed: {}s | Blks: {} (SkippedParent: {}, SkippedBacklog: {}) | SimTxs: {} | PredLogs: {} | NodeLogs: {} | StaleReads: {} | RPC Misses: {}",
                elapsed_s, total_blocks, skipped_parent, skipped_backlog, total_sim_txs, pred_logs, node_logs, stale_txs, rpc_misses
            );
        }
    }

    // Graceful shutdown
    stop_flag.store(true, Ordering::Relaxed);
    println!("[rh-preexec] Shutting down worker threads...");

    let _ = feed_handle.join();
    let _ = node_handle.join();
    let _ = sim_handle.join();
    let _ = trace_handle.join();

    // Drain remaining messages in channels
    while let Ok(report) = sim_report_rx.try_recv() {
        aggregator.record_block_report(report);
    }
    while let Ok(log) = node_log_rx.try_recv() {
        aggregator.record_node_log(log);
    }
    while skipped_parent_rx.try_recv().is_ok() {
        aggregator.record_skipped_parent_not_ready();
    }
    while skipped_backlog_rx.try_recv().is_ok() {
        aggregator.record_skipped_backlog_block();
    }

    let guard_skipped = backlog_guard.skipped_backlog_count() as usize;
    if guard_skipped > aggregator.skipped_backlog_blocks {
        aggregator.skipped_backlog_blocks = guard_skipped;
    }



    aggregator.state_source_effective = state_source_effective.read().clone();
    aggregator.trace_failures_count = trace_failures_count.load(Ordering::Relaxed);

    // Generate summary
    let summary = aggregator.generate_summary(cache.stale_cache_incidents());
    let summary_path = args.out.join("summary.json");
    let summary_json = serde_json::to_string_pretty(&summary)?;
    fs::write(&summary_path, summary_json)?;

    print_summary_report(&summary, &summary_path);

    Ok(())
}

pub fn run_replay(args: ReplayArgs) -> anyhow::Result<()> {
    init_out_dir(&args.out)?;

    // 1. Load watchlist addresses
    let watchlist = if let Some(addr_file) = &args.addresses_file {
        load_watchlist_addresses(addr_file)?
    } else {
        // Collect all addresses from node logs
        let mut addrs = HashSet::new();
        if let Ok(file) = File::open(&args.node_logs) {
            let reader = BufReader::new(file);
            for line in reader.lines().map_while(Result::ok) {
                if let Some(log) = parse_node_log_event(&line, 0) {
                    addrs.insert(Address::from(log.address));
                }
            }
        }
        addrs
    };

    println!(
        "[rh-preexec replay] Watchlist has {} addresses. Feed frames: {}",
        watchlist.len(),
        args.feed_frames.display()
    );

    let v4_pool_manager = args
        .v4_pool_manager
        .as_deref()
        .and_then(|s| s.parse::<Address>().ok());

    let cache = Arc::new(PersistentStateCache::new());

    // 2. Load prestate diffs if provided
    let prestate_diffs_json: Option<serde_json::Value> = if let Some(diff_path) = &args.prestate_diffs {
        let content = fs::read_to_string(diff_path)?;
        let val: serde_json::Value = serde_json::from_str(&content)?;
        // Apply initial diff if at root level
        if val.get("post").is_some() || val.get("pre").is_some() {
            let stats = apply_prestate_diff(&cache, &val, 0);
            println!("[rh-preexec replay] Applied initial prestate diff: {:?}", stats);
        }
        Some(val)
    } else {
        None
    };

    // 3. Load feed frames
    let feed_file = File::open(&args.feed_frames)?;
    let feed_reader = BufReader::new(feed_file);
    let mut block_tasks = Vec::new();

    for line in feed_reader.lines().map_while(Result::ok) {
        if let Ok(frame) = serde_json::from_str::<FeedFrameBorrowed>(&line) {
            if let Some(messages) = frame.messages {
                for msg in messages {
                    let seq = msg.sequence_number;
                    if let Some(payload) = msg.message.and_then(|m| m.message) {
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
                            if let Ok(raw_bytes) = base64::Engine::decode(
                                &base64::engine::general_purpose::STANDARD,
                                l2_msg_b64,
                            ) {
                                let mut tx_slices = Vec::new();
                                extract_signed_tx_slices(&raw_bytes, 0, &mut tx_slices);

                                let mut decoded_txs = Vec::new();
                                for raw_tx in tx_slices {
                                    if let Ok(dtx) = decode_and_recover_tx(raw_tx) {
                                        decoded_txs.push(dtx);
                                    }
                                }

                                block_tasks.push(BlockSimTask {
                                    sequence_number: seq,
                                    l1_block_number: l1_block,
                                    timestamp: ts,
                                    basefee,
                                    t_feed_recv_ns: 0,
                                    txs: decoded_txs,
                                });
                            }
                        }
                    }
                }
            }
        }
    }

    println!(
        "[rh-preexec replay] Loaded {} block simulation tasks from feed frames",
        block_tasks.len()
    );

    // 4. Load actual node logs
    let node_file = File::open(&args.node_logs)?;
    let node_reader = BufReader::new(node_file);
    let mut node_logs = Vec::new();

    for line in node_reader.lines().map_while(Result::ok) {
        if let Some(log) = parse_node_log_event(&line, 0) {
            node_logs.push(log);
        }
    }

    println!(
        "[rh-preexec replay] Loaded {} actual node logs",
        node_logs.len()
    );

    // 5. Simulate each block in sequence
    let mut aggregator = MetricsAggregator::new();
    aggregator.state_source_effective = if args.prestate_diffs.is_some() {
        "replay_diff".to_string()
    } else {
        "replay_empty".to_string()
    };

    for task in &block_tasks {
        // If prestate diff has a diff for this sequence or block, apply it before simulation
        if let Some(diff_val) = &prestate_diffs_json {
            let _ = apply_prestate_diff(&cache, diff_val, task.sequence_number);
        }

        let cfg = SimulationConfig {
            sequence_number: task.sequence_number,
            l1_block_number: task.l1_block_number,
            timestamp: task.timestamp,
            basefee: task.basefee,
            t_feed_recv_ns: task.t_feed_recv_ns,
            parent_ready_lag_ns: None,
            watchlist: &watchlist,
            v4_pool_manager,
            chain_id: args.chain_id,
        };

        let report = simulate_block(cfg, &task.txs, cache.clone(), None);
        aggregator.record_block_report(report);
    }

    for log in node_logs {
        aggregator.record_node_log(log);
    }

    let summary = aggregator.generate_summary(cache.stale_cache_incidents());
    let summary_path = args.out.join("summary.json");
    let summary_json = serde_json::to_string_pretty(&summary)?;
    fs::write(&summary_path, summary_json)?;

    print_summary_report(&summary, &summary_path);

    Ok(())
}

fn print_summary_report(summary: &rh_preexec::metrics::MetricsSummary, summary_path: &Path) {
    println!("\n========================================================");
    println!("       P5 SPIKE SUMMARY REPORT (SHADOW ONLY)             ");
    println!("========================================================");
    println!("Summary file written to: {}", summary_path.display());
    println!("Effective State Source:  {}", summary.state_source_effective);
    println!("Trace Failures Count:    {}", summary.trace_failures_count);
    println!("Total Simulated Blocks:  {}", summary.total_simulated_blocks);
    println!("Skipped (Parent Not Ready): {}", summary.skipped_parent_not_ready);
    println!("Skipped (Backlog):        {}", summary.skipped_backlog_blocks);
    println!("Total Simulated Txs:     {}", summary.total_simulated_txs);
    println!("Txs with Stale Reads:    {}", summary.txs_with_stale_slot_reads_count);
    println!("Predicted Watchlist Logs: {}", summary.total_predicted_watchlist_logs);
    println!("Node Watchlist Logs:     {}", summary.total_node_watchlist_logs);
    println!("Matched Logs:            {}", summary.matched_logs);
    println!("Mismatched Logs:         {}", summary.mismatched_logs);
    println!("Match Rate:              {:.2}%", summary.match_rate_pct);
    println!("Missing Breakdown:       Reverted={}, SucceededNoLogs={}, SucceededDiffLogs={}, NotInFeed={}, Halted={}",
        summary.missing_breakdown.missing_tx_reverted,
        summary.missing_breakdown.missing_tx_succeeded_no_logs,
        summary.missing_breakdown.missing_tx_succeeded_diff_logs,
        summary.missing_breakdown.missing_tx_not_in_feed,
        summary.missing_breakdown.missing_tx_halted,
    );
    if !summary.revert_reasons_missing_in_sim.is_empty() {
        println!("Revert Reasons for Missing Txs:");
        for (reason, count) in &summary.revert_reasons_missing_in_sim {
            println!("  - {}: {}", reason, count);
        }
    }
    println!("Total RPC Misses:        {}", summary.rpc_miss_count_total);
    println!(
        "Parent Ready Lag (ms):   p10={:.2}, p50={:.2}, p90={:.2}, p99={:.2}",
        summary.parent_ready_lag_ms.p10_ms,
        summary.parent_ready_lag_ms.p50_ms,
        summary.parent_ready_lag_ms.p90_ms,
        summary.parent_ready_lag_ms.p99_ms
    );
    println!(
        "Lead After Sim (ms):     p10={:.2}, p50={:.2}, p90={:.2}, p99={:.2}",
        summary.lead_after_sim_ms.p10_ms,
        summary.lead_after_sim_ms.p50_ms,
        summary.lead_after_sim_ms.p90_ms,
        summary.lead_after_sim_ms.p99_ms
    );
    println!(
        "Sim Latency (us):        warm_p50={:.1}, warm_p90={:.1} (n={}) | cold_p50={:.1}, cold_p90={:.1} (n={})",
        summary.sim_latency_warm.p50_us,
        summary.sim_latency_warm.p90_us,
        summary.sim_latency_warm.count,
        summary.sim_latency_cold.p50_us,
        summary.sim_latency_cold.p90_us,
        summary.sim_latency_cold.count
    );
    println!("Stale Cache Incidents:   {}", summary.stale_cache_incidents);
    println!("Verdict:                 {}", summary.verdict);
    println!("Verdict Detail:          {}", summary.verdict_detail);
    println!("========================================================\n");
}

