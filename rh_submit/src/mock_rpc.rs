//! Lightweight loopback HTTP JSON-RPC 2.0 server for mock-live joint testing.
//!
//! Provides read-only EVM JSON-RPC endpoints expected by Python hotpath bridge:
//! - eth_chainId ("0x1237" = 4663)
//! - net_version ("4663")
//! - eth_blockNumber
//! - eth_getTransactionCount
//! - eth_getBalance
//! - eth_getTransactionReceipt (consistent with synthetic outcome; null until outcome delay)

use rh_ctl::types::{OutcomeResult, TokenDelta};
use serde_json::{json, Value};
use std::collections::HashMap;
use std::io::{BufRead, BufReader, Read, Write};
use std::net::{SocketAddr, TcpListener, TcpStream};
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::{Arc, Mutex};
use std::thread::{self, JoinHandle};
use std::time::Instant;

pub const ARB_EXECUTED_TOPIC0: &str =
    "0xaad62317a1adea53a1a5b6e3daf935218b8d5af1f8e60be144be4b7c89801be1";
pub const ARB_SKIPPED_TOPIC0: &str =
    "0xdabaccfdb5df33669c16964896b9676ba15a3c2c032512c61294124894b835ad";
pub const ERC20_TRANSFER_TOPIC: &str =
    "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef";

pub const DEFAULT_MOCK_RPC_ADDR: &str = "127.0.0.1:18547";

#[derive(Debug, Clone)]
pub struct MockReceiptRecord {
    pub tx_hash: String,
    pub status: u64,
    pub gas_used: u64,
    pub effective_gas_price: u128,
    pub block_number: u64,
    pub outcome_result: OutcomeResult,
    pub token_deltas: Vec<TokenDelta>,
    pub available_at: Option<Instant>,
}

impl MockReceiptRecord {
    pub fn new_success(tx_hash: &str, block_number: u64) -> Self {
        Self {
            tx_hash: tx_hash.to_string(),
            status: 1,
            gas_used: 150_000,
            effective_gas_price: 1_000_000_000,
            block_number,
            outcome_result: OutcomeResult::Success,
            token_deltas: Vec::new(),
            available_at: Some(Instant::now()),
        }
    }

    pub fn new_revert(tx_hash: &str, block_number: u64) -> Self {
        Self {
            tx_hash: tx_hash.to_string(),
            status: 0,
            gas_used: 50_000,
            effective_gas_price: 1_000_000_000,
            block_number,
            outcome_result: OutcomeResult::Revert,
            token_deltas: Vec::new(),
            available_at: Some(Instant::now()),
        }
    }
}

#[derive(Clone)]
struct ServerState {
    executor: String,
    signer: String,
    head_block: Arc<AtomicU64>,
    nonce: Arc<AtomicU64>,
    pending_nonce: Arc<AtomicU64>,
    receipts: Arc<Mutex<HashMap<String, MockReceiptRecord>>>,
    shutdown: Arc<AtomicBool>,
}

pub struct MockReadRpcServer {
    addr: SocketAddr,
    state: ServerState,
    _handle: Option<JoinHandle<()>>,
}

impl MockReadRpcServer {
    pub fn start(
        addr: SocketAddr,
        executor: String,
        signer: String,
        initial_block: u64,
        initial_nonce: u64,
    ) -> Result<Self, String> {
        // Enforce loopback check: never bind or listen on non-loopback
        if !addr.ip().is_loopback() {
            return Err(format!(
                "MockReadRpcServer security violation: non-loopback address {}",
                addr
            ));
        }

        let listener = TcpListener::bind(addr)
            .map_err(|e| format!("failed to bind mock RPC listener on {}: {}", addr, e))?;
        let local_addr = listener
            .local_addr()
            .map_err(|e| format!("failed to get local addr: {}", e))?;

        let state = ServerState {
            executor,
            signer,
            head_block: Arc::new(AtomicU64::new(initial_block)),
            nonce: Arc::new(AtomicU64::new(initial_nonce)),
            pending_nonce: Arc::new(AtomicU64::new(initial_nonce)),
            receipts: Arc::new(Mutex::new(HashMap::new())),
            shutdown: Arc::new(AtomicBool::new(false)),
        };

        let state_clone = state.clone();
        let handle = thread::Builder::new()
            .name("mock-read-rpc".to_string())
            .spawn(move || {
                let _ = listener.set_nonblocking(true);
                while !state_clone.shutdown.load(Ordering::Relaxed) {
                    match listener.accept() {
                        Ok((stream, _)) => {
                            let s_state = state_clone.clone();
                            thread::spawn(move || {
                                handle_connection(stream, s_state);
                            });
                        }
                        Err(ref e) if e.kind() == std::io::ErrorKind::WouldBlock => {
                            thread::sleep(std::time::Duration::from_millis(5));
                        }
                        Err(_) => break,
                    }
                }
            })
            .map_err(|e| format!("failed to spawn mock RPC thread: {}", e))?;

        Ok(Self {
            addr: local_addr,
            state,
            _handle: Some(handle),
        })
    }

    pub fn addr(&self) -> SocketAddr {
        self.addr
    }

    pub fn url(&self) -> String {
        format!("http://{}", self.addr)
    }

    pub fn update_head_block(&self, block: u64) {
        self.state.head_block.store(block, Ordering::Relaxed);
    }

    pub fn update_nonce(&self, nonce: u64) {
        self.state.nonce.store(nonce, Ordering::Relaxed);
        self.state.pending_nonce.store(nonce, Ordering::Relaxed);
    }

    pub fn update_pending_nonce(&self, nonce: u64) {
        self.state.pending_nonce.store(nonce, Ordering::Relaxed);
    }

    pub fn set_nonces(&self, latest: u64, pending: u64) {
        self.state.nonce.store(latest, Ordering::Relaxed);
        self.state.pending_nonce.store(pending, Ordering::Relaxed);
    }

    pub fn register_receipt(&self, record: MockReceiptRecord) {
        let key = record.tx_hash.to_lowercase();
        self.state.receipts.lock().unwrap().insert(key, record);
    }

    pub fn shutdown(&self) {
        self.state.shutdown.store(true, Ordering::SeqCst);
    }
}

impl Drop for MockReadRpcServer {
    fn drop(&mut self) {
        self.shutdown();
    }
}

fn handle_connection(mut stream: TcpStream, state: ServerState) {
    let _ = stream.set_read_timeout(Some(std::time::Duration::from_secs(5)));
    let _ = stream.set_write_timeout(Some(std::time::Duration::from_secs(5)));

    let mut reader = BufReader::new(stream.try_clone().unwrap_or_else(|_| stream.try_clone().unwrap()));
    let mut line = String::new();
    let mut content_length = 0usize;

    // Read HTTP request headers
    loop {
        line.clear();
        match reader.read_line(&mut line) {
            Ok(0) => return,
            Ok(_) => {
                let trimmed = line.trim();
                if trimmed.is_empty() {
                    break;
                }
                if let Some(colon_pos) = trimmed.find(':') {
                    let name = trimmed[..colon_pos].trim();
                    if name.eq_ignore_ascii_case("content-length") {
                        if let Ok(len) = trimmed[colon_pos + 1..].trim().parse::<usize>() {
                            content_length = len;
                        }
                    }
                }
            }
            Err(_) => return,
        }
    }

    if content_length == 0 {
        return;
    }

    let mut body = vec![0u8; content_length];
    if reader.read_exact(&mut body).is_err() {
        return;
    }

    let req_json: Value = match serde_json::from_slice(&body) {
        Ok(v) => v,
        Err(_) => return,
    };

    let id = req_json.get("id").cloned().unwrap_or(Value::Null);
    let method = req_json.get("method").and_then(|m| m.as_str()).unwrap_or("");
    let params = req_json.get("params").cloned().unwrap_or(Value::Array(Vec::new()));

    let result = process_rpc_call(method, &params, &state);

    let resp_json = json!({
        "jsonrpc": "2.0",
        "id": id,
        "result": result
    });

    let resp_body = resp_json.to_string();
    let resp_http = format!(
        "HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{}",
        resp_body.len(),
        resp_body
    );

    let _ = stream.write_all(resp_http.as_bytes());
    let _ = stream.flush();
    let _ = stream.shutdown(std::net::Shutdown::Both);
}

fn process_rpc_call(method: &str, params: &Value, state: &ServerState) -> Value {
    match method {
        "eth_chainId" => json!("0x1237"), // 4663 in hex
        "net_version" => json!("4663"),
        "eth_blockNumber" => {
            let b = state.head_block.load(Ordering::Relaxed);
            json!(format!("0x{:x}", b))
        }
        "eth_getTransactionCount" => {
            let tag = params.get(1).and_then(|v| v.as_str()).unwrap_or("latest");
            let n = if tag == "pending" {
                state.pending_nonce.load(Ordering::Relaxed)
            } else {
                state.nonce.load(Ordering::Relaxed)
            };
            json!(format!("0x{:x}", n))
        }
        "eth_getBalance" => json!("0x1000000000000000000"), // 1 ETH
        "eth_getTransactionReceipt" => {
            let tx_hash = params
                .get(0)
                .and_then(|v| v.as_str())
                .unwrap_or("")
                .to_lowercase();

            let guard = state.receipts.lock().unwrap();
            let record = match guard.get(&tx_hash) {
                Some(r) => r,
                None => return Value::Null,
            };

            // If not_included / expired, available_at is None -> returns null forever
            let avail = match record.available_at {
                Some(a) => a,
                None => return Value::Null,
            };

            // If synthetic outcome delay has not elapsed yet, return null
            if Instant::now() < avail {
                return Value::Null;
            }

            // Build receipt consistent with Python bridge normalize_receipt
            build_receipt_json(record, &state.executor, &state.signer)
        }
        _ => Value::Null,
    }
}

fn pad_address_32(addr: &str) -> String {
    let clean = addr.strip_prefix("0x").unwrap_or(addr).to_lowercase();
    format!("0x000000000000000000000000{}", clean)
}

fn u256_word_hex(val: u128) -> String {
    format!("{:064x}", val)
}

fn build_receipt_json(record: &MockReceiptRecord, executor: &str, signer: &str) -> Value {
    let mut logs = Vec::new();
    let exec_clean = executor.to_lowercase();

    if record.status == 1 {
        match record.outcome_result {
            OutcomeResult::Success => {
                // ArbExecuted event:
                // ArbExecuted(address indexed tokenQuote, address indexed tokenBase, uint8 direction, uint256 amountIn, uint256 minProfit, uint256 realizedProfit)
                let token_quote = record
                    .token_deltas
                    .first()
                    .map(|d| d.token.as_str())
                    .unwrap_or("0x0bd7d308f8e1639fab988df18a8011f41eacad73");
                let token_base = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"; // USDC

                let topic1 = pad_address_32(token_quote);
                let topic2 = pad_address_32(token_base);

                let direction = 0u128;
                let amount_in = 1000u128;
                let min_profit = 50u128;
                let realized_profit = record
                    .token_deltas
                    .first()
                    .and_then(|d| d.amount.parse::<i128>().ok())
                    .map(|v| v.max(0) as u128)
                    .unwrap_or(100);

                let data = format!(
                    "0x{}{}{}{}",
                    u256_word_hex(direction),
                    u256_word_hex(amount_in),
                    u256_word_hex(min_profit),
                    u256_word_hex(realized_profit)
                );

                logs.push(json!({
                    "address": exec_clean,
                    "topics": [
                        ARB_EXECUTED_TOPIC0,
                        topic1,
                        topic2
                    ],
                    "data": data,
                    "blockNumber": format!("0x{:x}", record.block_number),
                    "transactionHash": record.tx_hash,
                    "logIndex": "0x0"
                }));

                // ERC20 Transfer logs to/from executor whose net amounts match token_deltas
                let pool_addr = "0xc31e54c7a869b9fcbecc14363cf510d1c41fa443";
                for (idx, delta) in record.token_deltas.iter().enumerate() {
                    let amount_val = delta.amount.parse::<i128>().unwrap_or(0);
                    let (from_topic, to_topic, val_u128) = if amount_val >= 0 {
                        (pad_address_32(pool_addr), pad_address_32(&exec_clean), amount_val as u128)
                    } else {
                        (pad_address_32(&exec_clean), pad_address_32(pool_addr), (-amount_val) as u128)
                    };

                    logs.push(json!({
                        "address": delta.token.to_lowercase(),
                        "topics": [
                            ERC20_TRANSFER_TOPIC,
                            from_topic,
                            to_topic
                        ],
                        "data": format!("0x{}", u256_word_hex(val_u128)),
                        "blockNumber": format!("0x{:x}", record.block_number),
                        "transactionHash": record.tx_hash,
                        "logIndex": format!("0x{:x}", idx + 1)
                    }));
                }
            }
            OutcomeResult::SkippedOnchain => {
                // ArbSkipped event:
                // ArbSkipped(uint8 guardIndex, uint256 observed)
                let guard_index = 0u128;
                let observed = 999u128;
                let data = format!("0x{}{}", u256_word_hex(guard_index), u256_word_hex(observed));

                logs.push(json!({
                    "address": exec_clean,
                    "topics": [
                        ARB_SKIPPED_TOPIC0
                    ],
                    "data": data,
                    "blockNumber": format!("0x{:x}", record.block_number),
                    "transactionHash": record.tx_hash,
                    "logIndex": "0x0"
                }));
            }
            _ => {}
        }
    }

    json!({
        "transactionHash": record.tx_hash,
        "transactionIndex": "0x0",
        "blockHash": "0x0000000000000000000000000000000000000000000000000000000000000001",
        "blockNumber": format!("0x{:x}", record.block_number),
        "from": signer.to_lowercase(),
        "to": exec_clean,
        "cumulativeGasUsed": format!("0x{:x}", record.gas_used),
        "gasUsed": format!("0x{:x}", record.gas_used),
        "effectiveGasPrice": format!("0x{:x}", record.effective_gas_price),
        "status": format!("0x{:x}", record.status),
        "logs": logs,
        "logsBloom": "0x0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
        "type": "0x2"
    })
}
