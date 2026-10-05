use alloy_primitives::{address, b256, Bytes, U256};
use rh_preexec::cache::{prefetch_touched_state, PersistentStateCache, RecentTouchedHistory};
use rh_preexec::decoder::DecodedTx;
use rh_preexec::engine::{simulate_block, SimulationConfig, TxSimOutcome};
use rh_preexec::rpc::{NodeHeadTracker, NodeRpcClient, RpcError};
use serde_json::Value;
use std::collections::HashSet;
use std::io::{BufRead, BufReader, Write};
use std::net::TcpListener;
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::Arc;
use std::thread;
use std::time::Duration;

/// Helper mock HTTP server that simulates a non-archive Nitro path-scheme node.
/// Rejects state reads for blocks higher than `current_head`.
struct FakeNitroNodeServer {
    pub endpoint: String,
    pub current_head: Arc<AtomicU64>,
    stop: Arc<AtomicBool>,
    handle: Option<thread::JoinHandle<()>>,
}

impl FakeNitroNodeServer {
    pub fn start(initial_head: u64) -> Self {
        let listener = TcpListener::bind("127.0.0.1:0").expect("bind listener");
        let local_addr = listener.local_addr().expect("local addr");
        let endpoint = format!("http://127.0.0.1:{}", local_addr.port());

        let current_head = Arc::new(AtomicU64::new(initial_head));
        let stop = Arc::new(AtomicBool::new(false));

        let current_head_clone = current_head.clone();
        let stop_clone = stop.clone();

        listener
            .set_nonblocking(true)
            .expect("set nonblocking");

        let handle = thread::spawn(move || {
            while !stop_clone.load(Ordering::Relaxed) {
                match listener.accept() {
                    Ok((stream, _)) => {
                        let current_head_clone = current_head_clone.clone();
                        thread::spawn(move || {
                            let _ = stream.set_read_timeout(Some(Duration::from_millis(500)));
                            let mut reader = BufReader::new(stream);
                            loop {
                                let mut content_length = 0;
                                let mut has_req = false;
                                loop {
                                    let mut line = String::new();
                                    match reader.read_line(&mut line) {
                                        Ok(0) => {
                                            if !has_req {
                                                return;
                                            }
                                            break;
                                        }
                                        Ok(_) => {
                                            has_req = true;
                                            if line == "\r\n" || line == "\n" {
                                                break;
                                            }

                                            if line.to_lowercase().starts_with("content-length:") {
                                                if let Some(len_str) = line.split(':').nth(1) {
                                                    content_length =
                                                        len_str.trim().parse::<usize>().unwrap_or(0);
                                                }
                                            }
                                        }
                                        Err(_) => return,
                                    }
                                }
                                if !has_req || content_length == 0 {
                                    return;
                                }

                                let mut body_bytes = vec![0u8; content_length];
                                if std::io::Read::read_exact(&mut reader, &mut body_bytes).is_err()
                                {
                                    return;
                                }
                                let body_str = String::from_utf8_lossy(&body_bytes);
                                let head = current_head_clone.load(Ordering::Relaxed);

                                let resp_body =
                                    if let Ok(val) = serde_json::from_str::<Value>(&body_str) {
                                        if let Some(arr) = val.as_array() {
                                            let mut responses = Vec::new();
                                            for req in arr {
                                                responses.push(handle_rpc_item(req, head));
                                            }
                                            serde_json::to_string(&responses).unwrap_or_default()
                                        } else {
                                            let resp = handle_rpc_item(&val, head);
                                            serde_json::to_string(&resp).unwrap_or_default()
                                        }
                                    } else {
                                        "{}".to_string()
                                    };

                                let response = format!(
                                    "HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: {}\r\n\r\n{}",
                                    resp_body.len(),
                                    resp_body
                                );
                                if reader.get_mut().write_all(response.as_bytes()).is_err() {
                                    return;
                                }
                            }
                        });
                    }
                    Err(ref e) if e.kind() == std::io::ErrorKind::WouldBlock => {
                        thread::sleep(Duration::from_millis(5));
                    }
                    Err(_) => break,
                }
            }
        });


        Self {
            endpoint,
            current_head,
            stop,
            handle: Some(handle),
        }
    }
}

impl Drop for FakeNitroNodeServer {
    fn drop(&mut self) {
        self.stop.store(true, Ordering::Relaxed);
        if let Some(h) = self.handle.take() {
            let _ = h.join();
        }
    }
}

fn parse_hex_u64_from_val(val: &Value) -> Option<u64> {
    if let Some(s) = val.as_str() {
        let stripped = s.trim_start_matches("0x").trim_start_matches("0X");
        if stripped.is_empty() {
            Some(0)
        } else {
            u64::from_str_radix(stripped, 16).ok()
        }
    } else {
        val.as_u64()
    }
}

fn handle_rpc_item(req: &Value, current_head: u64) -> Value {
    let id = req.get("id").unwrap_or(&Value::Null).clone();
    let method = req.get("method").and_then(|m| m.as_str()).unwrap_or("");
    let params = req.get("params").and_then(|p| p.as_array());

    // Check block tag/number in params
    let req_block = match method {
        "eth_getBalance" | "eth_getTransactionCount" | "eth_getCode" => {
            params.and_then(|p| p.get(1)).and_then(parse_hex_u64_from_val)
        }
        "eth_getStorageAt" => params.and_then(|p| p.get(2)).and_then(parse_hex_u64_from_val),
        "eth_blockNumber" => {
            return serde_json::json!({
                "jsonrpc": "2.0",
                "id": id,
                "result": format!("{:#x}", current_head)
            });
        }
        _ => None,
    };

    if let Some(blk) = req_block {
        if blk > current_head {
            // Fake the real Nitro node error for unprocessed block
            return serde_json::json!({
                "jsonrpc": "2.0",
                "id": id,
                "error": {
                    "code": -32000,
                    "message": format!("historical state 0x{:064x} is not available", blk)
                }
            });
        }
    }

    // Return successful dummy state
    let res = match method {
        "eth_getBalance" => Value::String("0xde0b6b3a7640000".to_string()), // 1 ETH
        "eth_getTransactionCount" => Value::String("0x1".to_string()),
        "eth_getCode" => Value::String("0x6001600201".to_string()),
        "eth_getStorageAt" => Value::String("0x2a".to_string()), // 42
        _ => Value::Null,
    };

    serde_json::json!({
        "jsonrpc": "2.0",
        "id": id,
        "result": res
    })
}

#[test]
fn test_fake_node_rejects_unprocessed_block_and_head_tracker_guards_correctly() {
    // Start fake node with current_head = 50
    let server = FakeNitroNodeServer::start(50);
    let rpc = NodeRpcClient::new(server.endpoint.clone(), 1000);
    let addr = address!("1111111111111111111111111111111111111111");

    // 1. Direct query at block 51 (unprocessed by node) MUST return historical state error
    let err = rpc.eth_get_balance(addr, 51);
    assert!(err.is_err(), "Reading block 51 must fail when node head is 50");
    match err.unwrap_err() {
        RpcError::Node(msg) => {
            assert!(
                msg.contains("historical state") && msg.contains("not available"),
                "Error message must indicate historical state not available: {}",
                msg
            );
        }
        other => panic!("Expected RpcError::Node, got: {:?}", other),
    }

    // 2. Query at block 50 (already processed) MUST succeed
    let bal = rpc.eth_get_balance(addr, 50).expect("read block 50 must succeed");
    assert_eq!(bal, U256::from(1_000_000_000_000_000_000u128));

    // 3. Test NodeHeadTracker bounded wait
    let head_tracker = Arc::new(NodeHeadTracker::new());
    head_tracker.update_head(50, 1000);

    // Waiting for block 60 should timeout if not updated
    let (ready, _) = head_tracker.wait_for_head(60, Duration::from_millis(30));
    assert!(!ready, "wait_for_head(60) must time out when head is 50");

    // Background thread updates head to 60 after 15ms
    let tracker_clone = head_tracker.clone();
    let server_head = server.current_head.clone();
    thread::spawn(move || {
        thread::sleep(Duration::from_millis(15));
        server_head.store(60, Ordering::Relaxed);
        tracker_clone.update_head(60, 2000);
    });

    let (ready_after, ts) = head_tracker.wait_for_head(60, Duration::from_millis(150));
    assert!(ready_after, "wait_for_head(60) must succeed after update");
    assert_eq!(ts, Some(2000));

    // Now reading block 60 from node MUST succeed without error
    let bal_60 = rpc.eth_get_balance(addr, 60).expect("read block 60 must succeed");
    assert_eq!(bal_60, U256::from(1_000_000_000_000_000_000u128));
}

#[test]
fn test_batched_json_rpc_bundle_and_storage_queries() {
    let server = FakeNitroNodeServer::start(100);
    let rpc = NodeRpcClient::new(server.endpoint.clone(), 1000);
    let addr = address!("2222222222222222222222222222222222222222");

    // 1. Test account bundle (balance, nonce, code in 1 HTTP batch)
    let (balance, nonce, code) = rpc
        .eth_get_account_bundle(addr, 100)
        .expect("eth_get_account_bundle must succeed");
    assert_eq!(balance, U256::from(1_000_000_000_000_000_000u128));
    assert_eq!(nonce, 1);
    assert_eq!(code, Bytes::from(vec![0x60, 0x01, 0x60, 0x02, 0x01]));

    // 2. Test storage slots batch
    let slots = vec![
        (addr, U256::from(0)),
        (addr, U256::from(1)),
        (addr, U256::from(2)),
    ];
    let vals = rpc
        .eth_get_storage_at_batch(&slots, 100)
        .expect("eth_get_storage_at_batch must succeed");
    assert_eq!(vals.len(), 3);
    assert_eq!(vals[0], U256::from(42));
    assert_eq!(vals[1], U256::from(42));
    assert_eq!(vals[2], U256::from(42));
}

#[test]
fn test_k20_prefetch_warms_cache() {
    let server = FakeNitroNodeServer::start(100);
    let rpc = NodeRpcClient::new(server.endpoint.clone(), 1000);
    let cache = PersistentStateCache::new();
    let history = RecentTouchedHistory::new();

    let addr = address!("3333333333333333333333333333333333333333");
    let slot = U256::from(8);

    let mut accs = HashSet::new();
    accs.insert(addr);
    let mut slots = HashSet::new();
    slots.insert((addr, slot));

    // Record past block touched
    history.record_block_touched(accs, slots, 20);

    // Before prefetch, cache is empty
    assert!(cache.accounts.read().get(&addr).is_none());
    assert!(cache.storage.read().get(&(addr, slot)).is_none());

    // Execute prefetch for parent_block 100
    let (accs_warmed, slots_warmed) = prefetch_touched_state(&cache, &rpc, &history, 100);
    assert_eq!(accs_warmed, 1);
    assert_eq!(slots_warmed, 1);

    // Now cache must be warm
    assert!(cache.accounts.read().get(&addr).is_some());
    assert_eq!(
        cache.storage.read().get(&(addr, slot)).unwrap().value,
        U256::from(42)
    );
}

#[test]
fn test_out_of_funds_handled_and_prague_executes_type4_tx() {
    let cache = Arc::new(PersistentStateCache::new());
    let caller = address!("aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa");
    let to_contract = address!("bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb");

    // Deploy dummy bytecode at to_contract that returns 0
    let dummy_code = revm::state::Bytecode::new_raw(Bytes::from(vec![0x00]));
    cache.insert_account(
        to_contract,
        revm::state::AccountInfo {
            balance: U256::ZERO,
            nonce: 0,
            code_hash: b256!("cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc"),
            code: Some(dummy_code),
            account_id: None,
        },
        100,
    );

    // Caller initially has 0 balance in cache
    cache.insert_account(
        caller,
        revm::state::AccountInfo {
            balance: U256::ZERO,
            nonce: 0,
            code_hash: b256!("0000000000000000000000000000000000000000000000000000000000000000"),
            code: None,
            account_id: None,
        },
        100,
    );

    // 1. Test OutOfFunds handling on regular Type-2 tx:
    // Caller has 0 balance, but sends 1 ETH. In shadow prediction, balance is topped up
    // so EVM top-level transfer succeeds without Halt(OutOfFunds).
    let tx_val = DecodedTx {
        tx_hash: b256!("1111111111111111111111111111111111111111111111111111111111111111"),
        tx_type: 2,
        caller,
        to: Some(to_contract),
        value: U256::from(1_000_000_000_000_000_000u128), // 1 ETH
        gas_limit: 100_000,
        gas_price: 100_000_000,
        nonce: 0,
        input: Bytes::new(),
        chain_id: Some(4663),
        access_list: Default::default(),
        authorization_list: Vec::new(),
    };

    // 2. Test Type-4 EIP-7702 tx with authorization list under PRAGUE spec:
    // Must NOT fail with Eip7702NotSupported
    let auth = alloy_eips::eip7702::Authorization {
        chain_id: U256::from(4663),
        address: to_contract,
        nonce: 0,
    };
    let signed_auth = alloy_eips::eip7702::SignedAuthorization::new_unchecked(
        auth,
        0,
        U256::from(1),
        U256::from(2),
    );

    let tx_7702 = DecodedTx {
        tx_hash: b256!("4444444444444444444444444444444444444444444444444444444444444444"),
        tx_type: 4, // Type 4 = EIP-7702
        caller,
        to: Some(to_contract),
        value: U256::ZERO,
        gas_limit: 100_000,
        gas_price: 100_000_000,
        nonce: 1,
        input: Bytes::new(),
        chain_id: Some(4663),
        access_list: Default::default(),
        authorization_list: vec![signed_auth],
    };

    let watchlist = HashSet::new();
    let cfg = SimulationConfig {
        sequence_number: 101,
        l1_block_number: 26000000,
        timestamp: 1700000000,
        basefee: 100_000_000,
        t_feed_recv_ns: 1_000_000_000,
        parent_ready_lag_ns: Some(10_000_000), // 10ms
        watchlist: &watchlist,
        v4_pool_manager: None,
        chain_id: 4663,
    };

    let report = simulate_block(cfg, &[tx_val, tx_7702], cache, None);
    assert_eq!(report.tx_reports.len(), 2);

    // Verify tx 0 (value transfer with initial 0 balance)
    let rep0 = &report.tx_reports[0];
    assert!(rep0.success, "Tx with value transfer must succeed, got outcome: {:?}", rep0.outcome);
    assert_eq!(rep0.outcome, TxSimOutcome::Success);
    assert!(!rep0.halted, "Must not halt OutOfFunds");

    // Verify tx 1 (EIP-7702 under PRAGUE spec)
    let rep1 = &report.tx_reports[1];
    assert!(!rep1.reverted || rep1.outcome != TxSimOutcome::Revert { reason: "Eip7702NotSupported".to_string() });
    if let TxSimOutcome::FailedToExecute { error } = &rep1.outcome {
        assert!(
            !error.contains("Eip7702NotSupported"),
            "Must not fail with Eip7702NotSupported: {}",
            error
        );
    }

}

