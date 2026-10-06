//! Startup reconciliation for cold-start and crash-recovery.
//!
//! Reconciles durable presend journal open intents against EVM read RPC:
//! - Queries eth_getTransactionCount(latest, pending)
//! - Queries eth_getTransactionReceipt for each open transaction
//! - Classifies each open intent: mined-success, mined-revert, pending-in-mempool, dropped, unknown
//! - Derives local_nonce
//! - Flags inconsistencies (chain nonce < journal max nonce + 1 with no receipt, chain nonce jumps beyond journal = external sender)
//! - Never resends anything.

use rh_ctl::types::{IntentClassification, OrderSent};
use serde::{Deserialize, Serialize};

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum BlockTag {
    Latest,
    Pending,
}

impl BlockTag {
    pub fn as_str(&self) -> &'static str {
        match self {
            BlockTag::Latest => "latest",
            BlockTag::Pending => "pending",
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct RpcReceipt {
    pub status: u64, // 1 for success, 0 for revert
    #[serde(default)]
    pub block_number: Option<u64>,
    #[serde(default)]
    pub gas_used: Option<u64>,
}

pub trait ReadRpcClient: Send + Sync {
    fn get_transaction_count(&self, address: &str, tag: BlockTag) -> Result<u64, String>;
    fn get_transaction_receipt(&self, tx_hash: &str) -> Result<Option<RpcReceipt>, String>;
}

pub struct HttpReadRpcClient {
    url: String,
    client: reqwest::blocking::Client,
}

impl HttpReadRpcClient {
    pub fn new(url: &str) -> Self {
        let client = reqwest::blocking::Client::builder()
            .no_proxy()
            .timeout(std::time::Duration::from_secs(3))
            .build()
            .expect("build http client");
        Self {
            url: url.to_string(),
            client,
        }
    }

    fn rpc_call(&self, method: &str, params: serde_json::Value) -> Result<serde_json::Value, String> {
        let body = serde_json::json!({
            "jsonrpc": "2.0",
            "id": 1,
            "method": method,
            "params": params
        });
        let mut last_err = String::new();
        for attempt in 0..5 {
            if attempt > 0 {
                std::thread::sleep(std::time::Duration::from_millis(25 * attempt));
            }
            let resp = match self
                .client
                .post(&self.url)
                .header("Connection", "close")
                .json(&body)
                .send()
            {
                Ok(r) => r,
                Err(e) => {
                    last_err = format!("HTTP request failed to {}: {}", self.url, e);
                    continue;
                }
            };
            if !resp.status().is_success() {
                return Err(format!("HTTP error {}: {}", resp.status(), self.url));
            }
            let json_val: serde_json::Value = resp
                .json()
                .map_err(|e| format!("failed to parse JSON response: {}", e))?;
            if let Some(err) = json_val.get("error") {
                return Err(format!("RPC error response: {}", err));
            }
            return Ok(json_val.get("result").cloned().unwrap_or(serde_json::Value::Null));
        }
        Err(last_err)
    }
}

impl ReadRpcClient for HttpReadRpcClient {
    fn get_transaction_count(&self, address: &str, tag: BlockTag) -> Result<u64, String> {
        let res = self.rpc_call(
            "eth_getTransactionCount",
            serde_json::json!([address, tag.as_str()]),
        )?;
        parse_u64_hex_or_int(&res)
    }

    fn get_transaction_receipt(&self, tx_hash: &str) -> Result<Option<RpcReceipt>, String> {
        let res = self.rpc_call("eth_getTransactionReceipt", serde_json::json!([tx_hash]))?;
        if res.is_null() {
            return Ok(None);
        }
        let status = res
            .get("status")
            .ok_or_else(|| "missing status in receipt".to_string())
            .and_then(parse_u64_hex_or_int)?;
        let block_number = res.get("blockNumber").and_then(|v| parse_u64_hex_or_int(v).ok());
        let gas_used = res.get("gasUsed").and_then(|v| parse_u64_hex_or_int(v).ok());
        Ok(Some(RpcReceipt {
            status,
            block_number,
            gas_used,
        }))
    }
}

fn parse_u64_hex_or_int(val: &serde_json::Value) -> Result<u64, String> {
    if let Some(n) = val.as_u64() {
        return Ok(n);
    }
    if let Some(s) = val.as_str() {
        let clean = s.strip_prefix("0x").unwrap_or(s);
        return u64::from_str_radix(clean, 16)
            .map_err(|e| format!("failed to parse hex '{}' as u64: {}", s, e));
    }
    Err(format!("expected integer or hex string, got: {:?}", val))
}

#[derive(Debug, Clone)]
pub struct StartupReconciliation {
    pub local_nonce: u64,
    pub open_orders: Vec<OrderSent>,
    pub inconsistency: Option<String>,
}

/// Core reconciliation algorithm matching live Python semantics.
pub fn reconcile_startup<R: ReadRpcClient>(
    mut open_orders: Vec<OrderSent>,
    signer_address: &str,
    rpc: &R,
) -> Result<StartupReconciliation, String> {
    let latest_nonce = rpc.get_transaction_count(signer_address, BlockTag::Latest)?;
    let pending_nonce = rpc.get_transaction_count(signer_address, BlockTag::Pending)?;

    open_orders.sort_by_key(|o| o.nonce);

    let mut any_unmined = false;
    let mut min_unmined_nonce: Option<u64> = None;

    for order in &mut open_orders {
        let receipt_opt = rpc.get_transaction_receipt(&order.tx_hash);
        match receipt_opt {
            Ok(Some(receipt)) => {
                if receipt.status == 1 {
                    order.classification =
                        Some(IntentClassification::MinedSuccess.as_str().to_string());
                } else {
                    order.classification =
                        Some(IntentClassification::MinedRevert.as_str().to_string());
                }
            }
            Ok(None) => {
                any_unmined = true;
                if min_unmined_nonce.is_none() {
                    min_unmined_nonce = Some(order.nonce);
                }
                if pending_nonce > latest_nonce
                    && order.nonce >= latest_nonce
                    && order.nonce < pending_nonce
                {
                    order.classification =
                        Some(IntentClassification::PendingInMempool.as_str().to_string());
                } else {
                    order.classification =
                        Some(IntentClassification::Dropped.as_str().to_string());
                }
            }
            Err(e) => {
                order.classification = Some(IntentClassification::Unknown.as_str().to_string());
                return Err(format!(
                    "RPC error fetching receipt for tx {}: {}",
                    order.tx_hash, e
                ));
            }
        }
    }

    let mut inconsistency: Option<String> = None;
    let derived_local_nonce: u64;

    if open_orders.is_empty() {
        if pending_nonce < latest_nonce {
            inconsistency = Some(format!(
                "chain pending nonce {} < latest nonce {}",
                pending_nonce, latest_nonce
            ));
            derived_local_nonce = latest_nonce;
        } else if pending_nonce > latest_nonce {
            inconsistency = Some(format!(
                "chain pending nonce {} > latest nonce {} with zero journal open intents = external sender",
                pending_nonce, latest_nonce
            ));
            derived_local_nonce = latest_nonce;
        } else {
            derived_local_nonce = latest_nonce;
        }
    } else {
        let max_journal_nonce = open_orders.iter().map(|o| o.nonce).max().unwrap();
        let expected_next_nonce = max_journal_nonce.saturating_add(1);

        // Check 1: Chain nonce jumps beyond journal (external sender)
        if latest_nonce > expected_next_nonce || pending_nonce > expected_next_nonce {
            inconsistency = Some(format!(
                "chain nonce (latest={}, pending={}) jumps beyond journal max nonce + 1 ({}) = external sender",
                latest_nonce, pending_nonce, expected_next_nonce
            ));
        }

        // Check 2: An open intent's nonce was passed on chain without its receipt (external sender consumed nonce)
        if inconsistency.is_none() {
            for order in &open_orders {
                let is_mined = order.classification.as_deref() == Some("mined-success")
                    || order.classification.as_deref() == Some("mined-revert");
                if !is_mined && order.nonce < latest_nonce {
                    inconsistency = Some(format!(
                        "chain latest nonce {} passed intent nonce {} for order '{}' (tx_hash {}) with no receipt = external sender consumed nonce",
                        latest_nonce, order.nonce, order.order_id, order.tx_hash
                    ));
                    break;
                }
            }
        }

        // Check 3: chain nonce < journal max nonce + 1 with no receipt.
        // R2: when local next-nonce is strictly above the chain pending count the cause is
        // NONCE_AHEAD_OF_CHAIN (intent committed but never broadcast / any other anomaly).
        if inconsistency.is_none() && any_unmined {
            let unmined_order = open_orders
                .iter()
                .find(|o| {
                    o.classification.as_deref() != Some("mined-success")
                        && o.classification.as_deref() != Some("mined-revert")
                })
                .unwrap();
            let prefix = if expected_next_nonce > pending_nonce {
                "NONCE_AHEAD_OF_CHAIN: "
            } else {
                ""
            };
            inconsistency = Some(format!(
                "{}chain nonce (latest={}, pending={}) < journal max nonce + 1 ({}) with no receipt for order '{}' (tx_hash={})",
                prefix, latest_nonce, pending_nonce, expected_next_nonce, unmined_order.order_id, unmined_order.tx_hash
            ));
        }

        // Check 4: R2 local nonce AHEAD of chain pending count
        if inconsistency.is_none() && expected_next_nonce > pending_nonce {
            inconsistency = Some(format!(
                "NONCE_AHEAD_OF_CHAIN: local next-nonce {} > on-chain pending count {}",
                expected_next_nonce, pending_nonce
            ));
        }

        // Derive local_nonce
        let any_in_mempool = open_orders
            .iter()
            .any(|o| o.classification.as_deref() == Some("pending-in-mempool"));
        if any_in_mempool {
            derived_local_nonce = pending_nonce;
        } else {
            derived_local_nonce = latest_nonce;
        }
    }

    Ok(StartupReconciliation {
        local_nonce: derived_local_nonce,
        open_orders,
        inconsistency,
    })
}

pub const NONCE_CHECK_WINDOW_S: f64 = 3.0;
pub const NONCE_CHECK_POLL_S: f64 = 0.3;

/// Post-receipt nonce verification equivalent to live_runner.py:3617 `_verify_local_nonce`.
/// Executed off the hot path (aux thread):
/// - on-chain count == local_nonce -> Ok
/// - on-chain count > local_nonce -> halt AT ONCE (somebody else used nonce of this EOA)
/// - on-chain count < local_nonce or RPC error -> re-read every 0.3s up to 3.0s window:
///   equal at any point -> Ok
///   still behind or failing after 3.0s -> halt.
pub fn verify_local_nonce(
    address: &str,
    local_nonce: u64,
    order_id: &str,
    rpc: &dyn ReadRpcClient,
    clock: &dyn rh_ctl::Clock,
) -> Result<(), String> {
    verify_local_nonce_ext(
        address,
        local_nonce,
        order_id,
        rpc,
        clock,
        std::time::Duration::from_secs_f64(NONCE_CHECK_WINDOW_S),
        std::time::Duration::from_secs_f64(NONCE_CHECK_POLL_S),
    )
}

/// Parameterized version of verify_local_nonce allowing test-configured poll and window timeouts.
pub fn verify_local_nonce_ext(
    address: &str,
    local_nonce: u64,
    order_id: &str,
    rpc: &dyn ReadRpcClient,
    clock: &dyn rh_ctl::Clock,
    window: std::time::Duration,
    poll_interval: std::time::Duration,
) -> Result<(), String> {
    let deadline_ns = clock.monotonic_now_ns().saturating_add(window.as_nanos() as u64);
    let mut last_reason;

    loop {
        match rpc.get_transaction_count(address, BlockTag::Latest) {
            Ok(onchain) => {
                if onchain == local_nonce {
                    return Ok(());
                }
                if onchain > local_nonce {
                    return Err(format!(
                        "nonce_mismatch: on-chain {} > local {} (a tx of this EOA we did not send) for order {}",
                        onchain, local_nonce, order_id
                    ));
                }
                last_reason = format!(
                    "nonce_mismatch: on-chain {} < local {} (still behind after {:.1} s) for order {}",
                    onchain, local_nonce, window.as_secs_f64(), order_id
                );
            }
            Err(e) => {
                last_reason = format!(
                    "nonce_check_failed: RPC error: {} (still failing after {:.1} s) for order {}",
                    e, window.as_secs_f64(), order_id
                );
            }
        }

        let now_ns = clock.monotonic_now_ns();
        if now_ns >= deadline_ns {
            return Err(last_reason);
        }

        let remaining_ns = deadline_ns - now_ns;
        let sleep_duration = poll_interval.min(std::time::Duration::from_nanos(remaining_ns));
        std::thread::sleep(sleep_duration);
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::collections::HashMap;
    use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
    use std::sync::{Arc, Mutex};

    #[derive(Default, Clone)]
    pub struct InMemoryRpcClient {
        pub latest_nonce: Arc<AtomicU64>,
        pub pending_nonce: Arc<AtomicU64>,
        pub receipts: Arc<Mutex<HashMap<String, RpcReceipt>>>,
        pub fail_calls: Arc<AtomicBool>,
    }

    impl InMemoryRpcClient {
        pub fn new(latest: u64, pending: u64) -> Self {
            Self {
                latest_nonce: Arc::new(AtomicU64::new(latest)),
                pending_nonce: Arc::new(AtomicU64::new(pending)),
                receipts: Arc::new(Mutex::new(HashMap::new())),
                fail_calls: Arc::new(AtomicBool::new(false)),
            }
        }

        pub fn add_receipt(&self, tx_hash: &str, status: u64) {
            self.receipts.lock().unwrap().insert(
                tx_hash.to_lowercase(),
                RpcReceipt {
                    status,
                    block_number: Some(100),
                    gas_used: Some(100_000),
                },
            );
        }
    }

    impl ReadRpcClient for InMemoryRpcClient {
        fn get_transaction_count(&self, _address: &str, tag: BlockTag) -> Result<u64, String> {
            if self.fail_calls.load(Ordering::Relaxed) {
                return Err("injected rpc failure".to_string());
            }
            match tag {
                BlockTag::Latest => Ok(self.latest_nonce.load(Ordering::Relaxed)),
                BlockTag::Pending => Ok(self.pending_nonce.load(Ordering::Relaxed)),
            }
        }

        fn get_transaction_receipt(&self, tx_hash: &str) -> Result<Option<RpcReceipt>, String> {
            if self.fail_calls.load(Ordering::Relaxed) {
                return Err("injected rpc failure".to_string());
            }
            let key = tx_hash.to_lowercase();
            Ok(self.receipts.lock().unwrap().get(&key).cloned())
        }
    }

    fn make_test_order(id: &str, nonce: u64, tx_hash: &str) -> OrderSent {
        OrderSent {
            msg_type: "order_sent".to_string(),
            seq: 1,
            ts_ms: 1000,
            order_id: id.to_string(),
            lease_id: "L1".to_string(),
            nonce,
            tx_hash: tx_hash.to_string(),
            worst_case_wei: 1000,
            quote_block: 100,
            head_block_at_send: 100,
            journal_seq: 1,
            t_int_ns: 100,
            classification: None,
        }
    }

    #[test]
    fn test_cold_start_clean_chain() {
        let rpc = InMemoryRpcClient::new(42, 42);
        let recon = reconcile_startup(vec![], "0xabcd", &rpc).unwrap();
        assert_eq!(recon.local_nonce, 42);
        assert!(recon.open_orders.is_empty());
        assert!(recon.inconsistency.is_none());
    }

    #[test]
    fn test_cold_start_dirty_mempool_inconsistency() {
        let rpc = InMemoryRpcClient::new(42, 43);
        let recon = reconcile_startup(vec![], "0xabcd", &rpc).unwrap();
        assert_eq!(recon.local_nonce, 42);
        assert!(recon.inconsistency.is_some());
        assert!(recon.inconsistency.unwrap().contains("pending nonce 43 > latest nonce 42"));
    }

    #[test]
    fn test_scenario_a_crashed_before_send() {
        let rpc = InMemoryRpcClient::new(10, 10);
        let orders = vec![make_test_order("o1", 10, "0x111")];
        let recon = reconcile_startup(orders, "0xabcd", &rpc).unwrap();
        assert_eq!(recon.local_nonce, 10);
        assert_eq!(recon.open_orders[0].classification.as_deref(), Some("dropped"));
        assert!(recon.inconsistency.is_some());
        assert!(recon.inconsistency.unwrap().contains("chain nonce (latest=10, pending=10) < journal max nonce + 1 (11) with no receipt"));
    }

    #[test]
    fn test_scenario_b_sent_pending_in_mempool() {
        let rpc = InMemoryRpcClient::new(10, 11);
        let orders = vec![make_test_order("o1", 10, "0x111")];
        let recon = reconcile_startup(orders, "0xabcd", &rpc).unwrap();
        assert_eq!(recon.local_nonce, 11);
        assert_eq!(recon.open_orders[0].classification.as_deref(), Some("pending-in-mempool"));
        assert!(recon.inconsistency.is_some());
        assert!(recon.inconsistency.unwrap().contains("chain nonce (latest=10, pending=11) < journal max nonce + 1 (11) with no receipt"));
    }

    #[test]
    fn test_scenario_c_mined_while_process_down() {
        let rpc = InMemoryRpcClient::new(11, 11);
        rpc.add_receipt("0x111", 1);
        let orders = vec![make_test_order("o1", 10, "0x111")];
        let recon = reconcile_startup(orders, "0xabcd", &rpc).unwrap();
        assert_eq!(recon.local_nonce, 11);
        assert_eq!(recon.open_orders[0].classification.as_deref(), Some("mined-success"));
        assert!(recon.inconsistency.is_none());
    }

    #[test]
    fn test_scenario_c_mined_revert_while_process_down() {
        let rpc = InMemoryRpcClient::new(11, 11);
        rpc.add_receipt("0x111", 0);
        let orders = vec![make_test_order("o1", 10, "0x111")];
        let recon = reconcile_startup(orders, "0xabcd", &rpc).unwrap();
        assert_eq!(recon.local_nonce, 11);
        assert_eq!(recon.open_orders[0].classification.as_deref(), Some("mined-revert"));
        assert!(recon.inconsistency.is_none());
    }

    #[test]
    fn test_scenario_d_dropped_nonce_not_consumed() {
        let rpc = InMemoryRpcClient::new(10, 10);
        let orders = vec![make_test_order("o1", 10, "0x111")];
        let recon = reconcile_startup(orders, "0xabcd", &rpc).unwrap();
        assert_eq!(recon.local_nonce, 10);
        assert_eq!(recon.open_orders[0].classification.as_deref(), Some("dropped"));
        assert!(recon.inconsistency.is_some());
    }

    #[test]
    fn test_scenario_e_external_tx_jumped_ahead() {
        let rpc = InMemoryRpcClient::new(15, 15);
        let orders = vec![make_test_order("o1", 10, "0x111")];
        let recon = reconcile_startup(orders, "0xabcd", &rpc).unwrap();
        assert_eq!(recon.local_nonce, 15);
        assert!(recon.inconsistency.is_some());
        assert!(recon.inconsistency.unwrap().contains("jumps beyond journal max nonce + 1"));
    }

    #[test]
    fn test_scenario_e_external_tx_consumed_nonce_without_receipt() {
        let rpc = InMemoryRpcClient::new(11, 11);
        // Note: latest is 11 (nonce 10 was consumed), but receipt for 0x111 is missing!
        let orders = vec![make_test_order("o1", 10, "0x111")];
        let recon = reconcile_startup(orders, "0xabcd", &rpc).unwrap();
        assert_eq!(recon.local_nonce, 11);
        assert!(recon.inconsistency.is_some());
        assert!(recon.inconsistency.unwrap().contains("passed intent nonce 10 for order 'o1' (tx_hash 0x111) with no receipt = external sender consumed nonce"));
    }

    #[test]
    fn test_verify_local_nonce_equal_ok() {
        let clock = rh_ctl::clock::SystemClock::new();
        let rpc = InMemoryRpcClient::new(5, 5);
        let res = verify_local_nonce("0xabcd", 5, "o1", &rpc, &clock);
        assert!(res.is_ok(), "onchain == local_nonce must be Ok");
    }

    #[test]
    fn test_verify_local_nonce_onchain_greater_halts_at_once() {
        let clock = rh_ctl::clock::SystemClock::new();
        let rpc = InMemoryRpcClient::new(6, 6);
        let t0 = std::time::Instant::now();
        let res = verify_local_nonce("0xabcd", 5, "o1", &rpc, &clock);
        assert!(res.is_err(), "onchain > local must fail immediately");
        let err = res.unwrap_err();
        assert!(err.contains("on-chain 6 > local 5"), "err must describe mismatch: {}", err);
        assert!(t0.elapsed().as_millis() < 100, "must halt AT ONCE without waiting for window timeout");
    }

    #[test]
    fn test_verify_local_nonce_onchain_lower_recovers_within_window() {
        let clock = rh_ctl::clock::SystemClock::new();
        let rpc = Arc::new(InMemoryRpcClient::new(4, 5));
        let rpc_clone = rpc.clone();

        // Background thread simulates the block/receipt becoming visible after 40ms
        std::thread::spawn(move || {
            std::thread::sleep(std::time::Duration::from_millis(40));
            rpc_clone.latest_nonce.store(5, Ordering::Relaxed);
        });

        let res = verify_local_nonce_ext(
            "0xabcd",
            5,
            "o1",
            rpc.as_ref(),
            &clock,
            std::time::Duration::from_millis(300),
            std::time::Duration::from_millis(20),
        );
        assert!(res.is_ok(), "recovering within window must succeed: {:?}", res);
    }

    #[test]
    fn test_verify_local_nonce_onchain_lower_times_out_halts() {
        let clock = rh_ctl::clock::SystemClock::new();
        let rpc = InMemoryRpcClient::new(4, 4);

        let res = verify_local_nonce_ext(
            "0xabcd",
            5,
            "o1",
            &rpc,
            &clock,
            std::time::Duration::from_millis(60),
            std::time::Duration::from_millis(15),
        );
        assert!(res.is_err(), "still behind after window must fail");
        let err = res.unwrap_err();
        assert!(err.contains("still behind"), "err: {}", err);
    }

    #[test]
    fn test_verify_local_nonce_rpc_error_recovers_within_window() {
        let clock = rh_ctl::clock::SystemClock::new();
        let rpc = Arc::new(InMemoryRpcClient::new(5, 5));
        rpc.fail_calls.store(true, Ordering::Relaxed);
        let rpc_clone = rpc.clone();

        // Background thread clears the failure after 40ms
        std::thread::spawn(move || {
            std::thread::sleep(std::time::Duration::from_millis(40));
            rpc_clone.fail_calls.store(false, Ordering::Relaxed);
        });

        let res = verify_local_nonce_ext(
            "0xabcd",
            5,
            "o1",
            rpc.as_ref(),
            &clock,
            std::time::Duration::from_millis(300),
            std::time::Duration::from_millis(20),
        );
        assert!(res.is_ok(), "transient RPC error inside window must recover: {:?}", res);
    }

    #[test]
    fn test_verify_local_nonce_rpc_error_times_out_halts() {
        let clock = rh_ctl::clock::SystemClock::new();
        let rpc = InMemoryRpcClient::new(5, 5);
        rpc.fail_calls.store(true, Ordering::Relaxed);

        let res = verify_local_nonce_ext(
            "0xabcd",
            5,
            "o1",
            &rpc,
            &clock,
            std::time::Duration::from_millis(60),
            std::time::Duration::from_millis(15),
        );
        assert!(res.is_err(), "continuous RPC error after window must fail");
        let err = res.unwrap_err();
        assert!(err.contains("RPC error"), "err: {}", err);
    }
}
