use alloy_primitives::{hex, Address, Bytes, U256};
use reqwest::blocking::Client;
use serde::{Deserialize, Serialize};
use serde_json::Value;
use std::collections::{BTreeMap, HashSet};
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::Arc;
use std::thread::sleep;
use std::time::{Duration, Instant};
use thiserror::Error;

pub const ALLOWED_RPC_METHODS: [&str; 7] = [
    "eth_getBalance",
    "eth_getTransactionCount",
    "eth_getCode",
    "eth_getStorageAt",
    "eth_blockNumber",
    "eth_subscribe",
    "debug_traceBlockByNumber",
];

#[derive(Default)]
struct HeadTrackerInner {
    latest_head: u64,
    head_timestamps: BTreeMap<u64, u64>,
}

/// Tracks the latest block reported by the local node via `newHeads`.
/// Ensures we never query non-archive Nitro node for state of blocks it has not yet processed.
pub struct NodeHeadTracker {
    inner: parking_lot::Mutex<HeadTrackerInner>,
    condvar: parking_lot::Condvar,
}

impl Default for NodeHeadTracker {
    fn default() -> Self {
        Self::new()
    }
}

impl NodeHeadTracker {
    pub fn new() -> Self {
        Self {
            inner: parking_lot::Mutex::new(HeadTrackerInner::default()),
            condvar: parking_lot::Condvar::new(),
        }
    }

    /// Record a new head observed from node newHeads subscription
    pub fn update_head(&self, block_number: u64, recv_ns: u64) {
        let mut inner = self.inner.lock();
        if block_number > inner.latest_head {
            inner.latest_head = block_number;
        }
        inner.head_timestamps.entry(block_number).or_insert(recv_ns);

        // Keep last 2048 head timestamps to prevent unbounded memory growth
        while inner.head_timestamps.len() > 2048 {
            let oldest = *inner.head_timestamps.keys().next().unwrap();
            inner.head_timestamps.remove(&oldest);
        }

        self.condvar.notify_all();
    }

    pub fn latest_head(&self) -> u64 {
        self.inner.lock().latest_head
    }

    pub fn get_head_timestamp(&self, block_number: u64) -> Option<u64> {
        self.inner.lock().head_timestamps.get(&block_number).copied()
    }

    /// Wait up to `timeout` for node to reach or exceed `target_block`.
    /// Returns (ready, Option<head_timestamp_ns>).
    pub fn wait_for_head(&self, target_block: u64, timeout: Duration) -> (bool, Option<u64>) {
        let start = Instant::now();
        let mut inner = self.inner.lock();

        while inner.latest_head < target_block {
            let elapsed = start.elapsed();
            if elapsed >= timeout {
                return (false, None);
            }
            let remaining = timeout - elapsed;
            let wait_res = self.condvar.wait_for(&mut inner, remaining);
            if wait_res.timed_out() && inner.latest_head < target_block {
                return (false, None);
            }
        }

        let ts = inner.head_timestamps.get(&target_block).copied();
        (true, ts)
    }
}

#[derive(Error, Debug)]
pub enum RpcError {
    #[error("HTTP error: {0}")]
    Http(#[from] reqwest::Error),
    #[error("JSON error: {0}")]
    Json(#[from] serde_json::Error),
    #[error("Node returned RPC error: {0}")]
    Node(String),
    #[error("Method not found: {0}")]
    MethodNotFound(String),
    #[error("Parse error: {0}")]
    Parse(String),
    #[error("Forbidden RPC method attempted: {0}")]
    ForbiddenMethod(String),
    #[error("Batch size mismatch: requested {expected}, received {got}")]
    BatchMismatch { expected: usize, got: usize },
}

#[derive(Serialize)]
struct JsonRpcRequest<'a, T> {
    jsonrpc: &'static str,
    id: u64,
    method: &'a str,
    params: T,
}

#[derive(Deserialize)]
struct JsonRpcResponse<T> {
    #[allow(dead_code)]
    jsonrpc: String,
    #[allow(dead_code)]
    id: u64,
    result: Option<T>,
    error: Option<Value>,
}

#[derive(Serialize)]
struct JsonRpcBatchReqItem<T> {
    jsonrpc: &'static str,
    id: u64,
    method: &'static str,
    params: T,
}

#[derive(Deserialize)]
struct JsonRpcBatchRespItem {
    id: u64,
    result: Option<Value>,
    error: Option<Value>,
}

#[derive(Clone)]
pub struct NodeRpcClient {
    endpoint: String,
    client: Client,
    req_id: Arc<AtomicU64>,
    max_rps: u64,
    last_second: Arc<AtomicU64>,
    requests_this_second: Arc<AtomicU64>,
    total_calls: Arc<AtomicU64>,
}


impl NodeRpcClient {
    pub fn new(endpoint: String, max_rps: u64) -> Self {
        let client = Client::builder()
            .timeout(Duration::from_secs(5))
            .tcp_nodelay(true)
            .build()
            .expect("failed to build reqwest client");

        let now_s = Instant::now().elapsed().as_secs();

        Self {
            endpoint,
            client,
            req_id: Arc::new(AtomicU64::new(1)),
            max_rps: if max_rps == 0 { 2000 } else { max_rps },
            last_second: Arc::new(AtomicU64::new(now_s)),
            requests_this_second: Arc::new(AtomicU64::new(0)),
            total_calls: Arc::new(AtomicU64::new(0)),
        }
    }

    fn check_rate_limit(&self) {
        let now_s = Instant::now().elapsed().as_secs();
        let prev_s = self.last_second.load(Ordering::Relaxed);
        if now_s != prev_s {
            self.last_second.store(now_s, Ordering::Relaxed);
            self.requests_this_second.store(0, Ordering::Relaxed);
        }

        let cur = self.requests_this_second.fetch_add(1, Ordering::Relaxed);
        if cur >= self.max_rps {
            sleep(Duration::from_millis(5));
        }
    }

    fn call_rpc_with_timeout<P: Serialize, R: for<'de> Deserialize<'de>>(
        &self,
        method: &'static str,
        params: P,
        timeout: Option<Duration>,
    ) -> Result<R, RpcError> {
        // Enforce shadow-only allowed methods
        if !ALLOWED_RPC_METHODS.contains(&method) {
            return Err(RpcError::ForbiddenMethod(method.to_string()));
        }

        self.check_rate_limit();
        self.total_calls.fetch_add(1, Ordering::Relaxed);

        let id = self.req_id.fetch_add(1, Ordering::Relaxed);
        let req = JsonRpcRequest {
            jsonrpc: "2.0",
            id,
            method,
            params,
        };

        let mut req_builder = self.client.post(&self.endpoint).json(&req);
        if let Some(t) = timeout {
            req_builder = req_builder.timeout(t);
        }

        let resp = req_builder.send()?;
        let json_resp: JsonRpcResponse<R> = resp.json()?;

        if let Some(err) = json_resp.error {
            let err_str = err.to_string();
            let code = err.get("code").and_then(|c| c.as_i64());
            if code == Some(-32601)
                || err_str.to_lowercase().contains("method not found")
                || err_str.to_lowercase().contains("does not exist/is not available")
            {
                return Err(RpcError::MethodNotFound(err_str));
            }
            return Err(RpcError::Node(err_str));
        }

        json_resp
            .result
            .ok_or_else(|| RpcError::Node("missing result in RPC response".to_string()))
    }

    pub fn call_rpc_batch(
        &self,
        requests: Vec<(&'static str, Value)>,
        timeout: Option<Duration>,
    ) -> Result<Vec<Result<Value, RpcError>>, RpcError> {
        if requests.is_empty() {
            return Ok(Vec::new());
        }

        for (m, _) in &requests {
            if !ALLOWED_RPC_METHODS.contains(m) {
                return Err(RpcError::ForbiddenMethod(m.to_string()));
            }
        }

        self.check_rate_limit();
        self.total_calls.fetch_add(requests.len() as u64, Ordering::Relaxed);

        let start_id = self.req_id.fetch_add(requests.len() as u64, Ordering::Relaxed);
        let batch_req: Vec<JsonRpcBatchReqItem<Value>> = requests
            .into_iter()
            .enumerate()
            .map(|(idx, (method, params))| JsonRpcBatchReqItem {
                jsonrpc: "2.0",
                id: start_id + idx as u64,
                method,
                params,
            })
            .collect();

        let mut req_builder = self.client.post(&self.endpoint).json(&batch_req);
        if let Some(t) = timeout {
            req_builder = req_builder.timeout(t);
        }

        let resp = req_builder.send()?;
        let json_items: Vec<JsonRpcBatchRespItem> = resp.json()?;

        let mut resp_map = std::collections::HashMap::with_capacity(json_items.len());
        for item in json_items {
            let res = if let Some(err) = item.error {
                let err_str = err.to_string();
                let code = err.get("code").and_then(|c| c.as_i64());
                if code == Some(-32601)
                    || err_str.to_lowercase().contains("method not found")
                    || err_str.to_lowercase().contains("does not exist/is not available")
                {
                    Err(RpcError::MethodNotFound(err_str))
                } else {
                    Err(RpcError::Node(err_str))
                }
            } else if let Some(val) = item.result {
                Ok(val)
            } else {
                Err(RpcError::Node("missing result in RPC batch item".to_string()))
            };
            resp_map.insert(item.id, res);
        }

        let mut results = Vec::with_capacity(batch_req.len());
        for req in &batch_req {
            if let Some(res) = resp_map.remove(&req.id) {
                results.push(res);
            } else {
                results.push(Err(RpcError::Node(format!(
                    "missing response for request id {}",
                    req.id
                ))));
            }
        }

        Ok(results)
    }

    fn call_rpc<P: Serialize, R: for<'de> Deserialize<'de>>(
        &self,
        method: &'static str,
        params: P,
    ) -> Result<R, RpcError> {
        self.call_rpc_with_timeout(method, params, None)
    }

    /// Fetches balance, nonce, and code for an account in a single batched JSON-RPC HTTP request
    pub fn eth_get_account_bundle(
        &self,
        address: Address,
        block_number: u64,
    ) -> Result<(U256, u64, Bytes), RpcError> {
        let addr_hex = format!("{:#x}", address);
        let block_hex = format!("{:#x}", block_number);

        let reqs = vec![
            ("eth_getBalance", serde_json::json!([addr_hex, block_hex])),
            (
                "eth_getTransactionCount",
                serde_json::json!([addr_hex, block_hex]),
            ),
            ("eth_getCode", serde_json::json!([addr_hex, block_hex])),
        ];

        let mut resps = self.call_rpc_batch(reqs, None)?;
        if resps.len() != 3 {
            return Err(RpcError::BatchMismatch {
                expected: 3,
                got: resps.len(),
            });
        }

        let code_res = resps.pop().unwrap()?;
        let nonce_res = resps.pop().unwrap()?;
        let bal_res = resps.pop().unwrap()?;

        let bal_str: String = serde_json::from_value(bal_res)?;
        let balance = U256::from_str_radix(bal_str.trim_start_matches("0x"), 16)
            .map_err(|e| RpcError::Parse(e.to_string()))?;

        let nonce_str: String = serde_json::from_value(nonce_res)?;
        let stripped_nonce = nonce_str.trim_start_matches("0x");
        let nonce = if stripped_nonce.is_empty() {
            0
        } else {
            u64::from_str_radix(stripped_nonce, 16).map_err(|e| RpcError::Parse(e.to_string()))?
        };

        let code_str: String = serde_json::from_value(code_res)?;
        let stripped_code = code_str.trim_start_matches("0x");
        let code_bytes = hex::decode(stripped_code)
            .map_err(|e: hex::FromHexError| RpcError::Parse(e.to_string()))?;

        Ok((balance, nonce, Bytes::from(code_bytes)))
    }

    /// Fetches multiple storage slots in a single batched JSON-RPC HTTP request
    pub fn eth_get_storage_at_batch(
        &self,
        items: &[(Address, U256)],
        block_number: u64,
    ) -> Result<Vec<U256>, RpcError> {
        if items.is_empty() {
            return Ok(Vec::new());
        }

        let block_hex = format!("{:#x}", block_number);
        let reqs: Vec<(&'static str, Value)> = items
            .iter()
            .map(|(addr, slot)| {
                let addr_hex = format!("{:#x}", addr);
                let slot_hex = format!("{:#x}", slot);
                (
                    "eth_getStorageAt",
                    serde_json::json!([addr_hex, slot_hex, block_hex]),
                )
            })
            .collect();

        let resps = self.call_rpc_batch(reqs, None)?;
        let mut out = Vec::with_capacity(resps.len());
        for res in resps {
            let val_json = res?;
            let hex_val: String = serde_json::from_value(val_json)?;
            let stripped = hex_val.trim_start_matches("0x");
            let u = if stripped.is_empty() {
                U256::ZERO
            } else {
                U256::from_str_radix(stripped, 16).map_err(|e| RpcError::Parse(e.to_string()))?
            };
            out.push(u);
        }
        Ok(out)
    }

    pub fn warm_accounts_and_slots(
        &self,
        cache: &crate::cache::PersistentStateCache,
        accounts: &[Address],
        slots: &[(Address, U256)],
        block_number: u64,
    ) -> Result<(usize, usize), RpcError> {
        let mut accounts_warmed = 0;
        let mut slots_warmed = 0;

        for &addr in accounts {
            if let Ok((balance, nonce, code_bytes)) = self.eth_get_account_bundle(addr, block_number) {
                let code_hash = crate::cache::compute_code_hash(&code_bytes);
                let bytecode = if code_bytes.is_empty() {
                    revm::state::Bytecode::default()
                } else {
                    revm::state::Bytecode::new_raw(code_bytes)
                };
                let info = revm::state::AccountInfo {
                    balance,
                    nonce,
                    code_hash,
                    code: Some(bytecode),
                    account_id: None,
                };
                cache.insert_account(addr, info, block_number);
                accounts_warmed += 1;
            }
        }

        for chunk in slots.chunks(50) {
            if let Ok(vals) = self.eth_get_storage_at_batch(chunk, block_number) {
                for (i, &(addr, slot)) in chunk.iter().enumerate() {
                    if let Some(&val) = vals.get(i) {
                        cache.insert_storage(addr, slot, val, block_number);
                        slots_warmed += 1;
                    }
                }
            }
        }

        Ok((accounts_warmed, slots_warmed))
    }


    pub fn eth_get_balance(&self, address: Address, block_number: u64) -> Result<U256, RpcError> {
        let addr_hex = format!("{:#x}", address);
        let block_hex = format!("{:#x}", block_number);
        let hex_val: String = self.call_rpc("eth_getBalance", (addr_hex, block_hex))?;
        U256::from_str_radix(hex_val.trim_start_matches("0x"), 16)
            .map_err(|e| RpcError::Parse(e.to_string()))
    }

    pub fn eth_get_transaction_count(
        &self,
        address: Address,
        block_number: u64,
    ) -> Result<u64, RpcError> {
        let addr_hex = format!("{:#x}", address);
        let block_hex = format!("{:#x}", block_number);
        let hex_val: String = self.call_rpc("eth_getTransactionCount", (addr_hex, block_hex))?;
        let stripped = hex_val.trim_start_matches("0x");
        if stripped.is_empty() {
            Ok(0)
        } else {
            u64::from_str_radix(stripped, 16).map_err(|e| RpcError::Parse(e.to_string()))
        }
    }

    pub fn eth_get_code(&self, address: Address, block_number: u64) -> Result<Bytes, RpcError> {
        let addr_hex = format!("{:#x}", address);
        let block_hex = format!("{:#x}", block_number);
        let hex_val: String = self.call_rpc("eth_getCode", (addr_hex, block_hex))?;
        let stripped = hex_val.trim_start_matches("0x");
        let bytes = hex::decode(stripped)
            .map_err(|e: hex::FromHexError| RpcError::Parse(e.to_string()))?;
        Ok(Bytes::from(bytes))
    }

    pub fn eth_get_storage_at(
        &self,
        address: Address,
        slot: U256,
        block_number: u64,
    ) -> Result<U256, RpcError> {
        let addr_hex = format!("{:#x}", address);
        let slot_hex = format!("{:#x}", slot);
        let block_hex = format!("{:#x}", block_number);
        let hex_val: String =
            self.call_rpc("eth_getStorageAt", (addr_hex, slot_hex, block_hex))?;
        let stripped = hex_val.trim_start_matches("0x");
        if stripped.is_empty() {
            Ok(U256::ZERO)
        } else {
            U256::from_str_radix(stripped, 16).map_err(|e| RpcError::Parse(e.to_string()))
        }
    }

    pub fn eth_block_number(&self) -> Result<u64, RpcError> {
        let hex_val: String = self.call_rpc("eth_blockNumber", [(); 0])?;
        let stripped = hex_val.trim_start_matches("0x");
        if stripped.is_empty() {
            Ok(0)
        } else {
            u64::from_str_radix(stripped, 16).map_err(|e| RpcError::Parse(e.to_string()))
        }
    }

    pub fn debug_trace_block_prestate_diff(
        &self,
        block_number: u64,
        timeout: Duration,
    ) -> Result<serde_json::Value, RpcError> {
        let block_hex = format!("{:#x}", block_number);
        let config = serde_json::json!({
            "tracer": "prestateTracer",
            "tracerConfig": {
                "diffMode": true
            }
        });
        self.call_rpc_with_timeout("debug_traceBlockByNumber", (block_hex, config), Some(timeout))
    }

    pub fn warm_pool_contracts(
        &self,
        cache: &crate::cache::PersistentStateCache,
        watchlist: &HashSet<Address>,
        block_number: u64,
    ) -> Result<usize, RpcError> {
        let mut warmed_count = 0;
        for &addr in watchlist {
            // 1. Fetch code
            let code_res = self.eth_get_code(addr, block_number);
            let code_bytes = match code_res {
                Ok(c) => c,
                Err(_) => continue,
            };
            if code_bytes.is_empty() {
                continue;
            }

            // 2. Fetch balance and nonce
            let balance = self.eth_get_balance(addr, block_number).unwrap_or(U256::ZERO);
            let nonce = self.eth_get_transaction_count(addr, block_number).unwrap_or(0);
            let code_hash = crate::cache::compute_code_hash(&code_bytes);
            let info = revm::state::AccountInfo {
                balance,
                nonce,
                code_hash,
                code: Some(revm::state::Bytecode::new_raw(code_bytes)),
                account_id: None,
            };
            cache.insert_account(addr, info, block_number);
            warmed_count += 1;

            // 3. Known pool slots:
            // V2: slot 8 (reserves), slot 6 (token0), slot 7 (token1)
            // V3: slot 0 (slot0: sqrtPriceX96, tick), slot 4 (liquidity)
            let known_slots = [
                U256::from(0), // V3 slot0
                U256::from(1), // V3 feeGrowthGlobal0X128
                U256::from(2), // V3 feeGrowthGlobal1X128
                U256::from(4), // V3 liquidity
                U256::from(6), // V2 token0
                U256::from(7), // V2 token1
                U256::from(8), // V2 reserves
            ];

            let mut discovered_tokens = Vec::new();
            for slot in known_slots {
                if let Ok(val) = self.eth_get_storage_at(addr, slot, block_number) {
                    cache.insert_storage(addr, slot, val, block_number);
                    if (slot == U256::from(6) || slot == U256::from(7)) && !val.is_zero() {
                        let bytes: [u8; 32] = val.to_be_bytes();
                        let token_addr = Address::from_slice(&bytes[12..32]);
                        discovered_tokens.push(token_addr);
                    }
                }
            }

            // Warm discovered token contracts
            for token in discovered_tokens {
                if let Ok(token_code) = self.eth_get_code(token, block_number) {
                    if !token_code.is_empty() {
                        let token_hash = crate::cache::compute_code_hash(&token_code);
                        let token_bal = self.eth_get_balance(token, block_number).unwrap_or(U256::ZERO);
                        let token_nonce = self.eth_get_transaction_count(token, block_number).unwrap_or(0);
                        cache.insert_account(
                            token,
                            revm::state::AccountInfo {
                                balance: token_bal,
                                nonce: token_nonce,
                                code_hash: token_hash,
                                code: Some(revm::state::Bytecode::new_raw(token_code)),
                                account_id: None,
                            },
                            block_number,
                        );
                        warmed_count += 1;
                    }
                }
            }
        }
        Ok(warmed_count)
    }

    pub fn total_calls(&self) -> u64 {
        self.total_calls.load(Ordering::Relaxed)
    }
}
