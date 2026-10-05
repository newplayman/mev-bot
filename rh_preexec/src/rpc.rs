use alloy_primitives::{hex, Address, Bytes, U256};
use reqwest::blocking::Client;
use serde::{Deserialize, Serialize};
use serde_json::Value;
use std::collections::HashSet;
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

    fn call_rpc<P: Serialize, R: for<'de> Deserialize<'de>>(
        &self,
        method: &'static str,
        params: P,
    ) -> Result<R, RpcError> {
        self.call_rpc_with_timeout(method, params, None)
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
