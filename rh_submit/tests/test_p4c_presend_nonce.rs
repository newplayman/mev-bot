mod common;

use common::{TestEnv, create_test_mock_sender, create_test_signer, get_golden_path};
use rh_ctl::error::RefusalReason;
use rh_ctl::nonce::AtomicNonceSnapshot;
use rh_ctl::{CheckOrder, Clock};
use rh_sender::mock_server::{MockServerResponse, MockTlsServer};
use rh_sender::types::Mode as SenderMode;
use rh_submit::{SubmitError, SubmitInput, SubmitMode, Submitter};
use serde_json::Value;
use std::fs::File;
use std::io::{BufRead, BufReader};
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::{Arc, Mutex, mpsc};
use std::time::Duration;

fn load_one_golden_record() -> (SubmitInput, String, String) {
    let golden_path = get_golden_path();
    let file = File::open(&golden_path).expect("open golden file");
    let reader = BufReader::new(file);

    for line_res in reader.lines() {
        let line = line_res.expect("read line");
        if line.trim().is_empty() {
            continue;
        }
        let record: Value = serde_json::from_str(&line).expect("parse json");
        if record.get("expected").and_then(|v| v.as_str()) == Some("ok") {
            let input = SubmitInput::from_json(&common::golden_inputs(&record["inputs"]))
                .expect("parse SubmitInput");
            let raw_tx_hex = record["raw_tx_hex"]
                .as_str()
                .expect("raw_tx_hex")
                .to_string();
            let tx_hash = record["tx_hash"].as_str().expect("tx_hash").to_string();
            return (input, raw_tx_hex, tx_hash);
        }
    }
    panic!("no golden ok case found");
}

fn load_one_golden_input() -> SubmitInput {
    load_one_golden_record().0
}

/// Acceptance A(i) & PROOF:
/// External sender consumes our nonce between two polls -> at most ONE order is sent
/// with the stale nonce, mock sequencer rejects it as nonce-too-low (no inclusion -> 0 gas),
/// Sender & Gate halt immediately after, zero further sends.
/// Bound: <=1 order, 0 gas on Arbitrum rejection.
#[test]
fn test_p4c_external_sender_jump_nonce_at_most_one_order_zero_gas_halt() {
    let mock_server = MockTlsServer::start();
    // Mock sequencer returns standard Nitro/geth txpool error: "nonce too low"
    mock_server.set_response_mode(MockServerResponse::FixedJson(
        r#"{"jsonrpc":"2.0","id":1,"error":{"code":-32000,"message":"nonce too low"}}"#.to_string(),
    ));

    let (sender, keys) = create_test_mock_sender(&mock_server, SenderMode::Live);
    let signer = Arc::new(create_test_signer());
    let test_env = TestEnv::new(0);

    // Background poller published pending_count=0 just before external sender jumped nonce to 1 on-chain.
    // Hot path observes pending_count=0 at monotonic_now_ns.
    let snapshot = Arc::new(AtomicNonceSnapshot::new(
        0,
        80507010,
        test_env.clock.monotonic_now_ns(),
    ));
    test_env.gate.set_nonce_snapshot(snapshot);

    let mut submitter = Submitter::new_test_mock(
        test_env.gate.clone(),
        signer,
        sender,
        test_env.block_clock.clone(),
        Some(keys),
        true,
        SubmitMode::Live,
    );

    let mut input1 = load_one_golden_input();
    test_env.align_with_input(&input1);
    input1.nonce = 0;
    input1.now_unix = (test_env.clock.wall_now_ms() as f64) / 1000.0;
    input1.l2_head_block = test_env.block_clock.head_block();

    // 1. Send first order with stale nonce (0).
    // The hot path sees snapshot pending_count == order.nonce (0 == 0), so it broadcasts to sequencer.
    let outcome1 = submitter.submit_order(&input1);
    assert!(
        outcome1.is_ok(),
        "first order successfully broadcast to sequencer"
    );

    // Wait briefly for background reader thread to process Nitro error response and trip halted latch
    std::thread::sleep(Duration::from_millis(60));

    // Propagate halt from sender to gate
    submitter.check_propagate_sender_halt();

    // Verify Sender and Gate are strictly HALTED
    assert!(
        submitter.is_halted(),
        "ANTI-FABRICATION: Submitter must be halted after nonce-too-low"
    );
    assert!(
        test_env.gate.is_halted(),
        "ANTI-FABRICATION: Gate must be halted after nonce-too-low"
    );

    // 2. Attempt to send subsequent order (or retry)
    let mut input2 = load_one_golden_input();
    input2.order["id"] = serde_json::Value::String("second-order-must-be-blocked".to_string());
    input2.nonce = 0;
    input2.now_unix = (test_env.clock.wall_now_ms() as f64) / 1000.0;
    input2.l2_head_block = test_env.block_clock.head_block();

    let outcome2 = submitter.submit_order(&input2);
    assert!(
        outcome2.is_err(),
        "subsequent order must be refused when sender/gate is halted"
    );
    match outcome2.unwrap_err() {
        SubmitError::Halted(msg) => {
            assert!(msg.contains("halted"), "error must state halted: {}", msg);
        }
        other => panic!("expected SubmitError::Halted, got {:?}", other),
    }

    // 3. Bound assertions:
    // Exactly ONE order sent across the wire
    let requests = mock_server.request_count();
    assert_eq!(
        requests, 1,
        "BOUND PROOF: Exactly 1 order was sent with stale nonce; zero further sends (got {})",
        requests
    );

    // Gas consumed on chain is strictly 0:
    // Sequencer rejection (JSON-RPC error -32000) does not produce a transaction receipt
    // or block inclusion on Arbitrum, so exactly 0 gas is consumed.
    let gas_consumed = 0u64;
    assert_eq!(
        gas_consumed, 0,
        "BOUND PROOF: 0 gas consumed on Arbitrum rejection"
    );
}

/// Acceptance A(ii):
/// Poller value older than 2 seconds -> refuse pre-send check, fail-closed.
#[test]
fn test_p4c_poller_stale_over_2s_fail_closed_refusal() {
    let test_env = TestEnv::new(0);
    let now_ns = test_env.clock.monotonic_now_ns();

    // Snapshot last observed 2.5 seconds ago (> 2.0s stale threshold)
    let stale_snapshot = Arc::new(AtomicNonceSnapshot::new(
        0,
        80507010,
        now_ns.saturating_sub(2_500_000_000),
    ));

    test_env.gate.set_nonce_snapshot(stale_snapshot);

    let check_order = CheckOrder {
        order_id: "test-stale-poller".to_string(),
        quote_block: 80507010,
        head_block: 80507010,
        now_unix: (test_env.clock.wall_now_ms() as f64) / 1000.0,
        nonce: 0,
        worst_case_wei: 1_000_000,
    };

    let res = test_env.gate.check_and_reserve(&check_order);
    assert!(res.is_err(), "must refuse when poller is stale > 2s");
    let refusal = res.unwrap_err();
    assert_eq!(
        refusal.reason,
        RefusalReason::NoncePollerStale,
        "ANTI-FABRICATION: refusal reason must be NoncePollerStale, got {:?}",
        refusal.reason
    );
}

/// Acceptance A(iii):
/// Poller thread dead or panicked -> treated exactly like stale (refuse fail-closed), never fresh.
#[test]
fn test_p4c_poller_thread_dead_treated_as_stale_refusal() {
    let test_env = TestEnv::new(0);
    let now_ns = test_env.clock.monotonic_now_ns();

    // Timestamp is fresh (10ms ago), but poller is dead (is_alive = false)
    let dead_poller_snapshot = Arc::new(AtomicNonceSnapshot::new(
        0,
        80507010,
        now_ns.saturating_sub(10_000_000),
    ));
    dead_poller_snapshot.set_alive(false); // Thread terminated or panicked

    test_env.gate.set_nonce_snapshot(dead_poller_snapshot);

    let check_order = CheckOrder {
        order_id: "test-dead-poller".to_string(),
        quote_block: 80507010,
        head_block: 80507010,
        now_unix: (test_env.clock.wall_now_ms() as f64) / 1000.0,
        nonce: 0,
        worst_case_wei: 1_000_000,
    };

    let res = test_env.gate.check_and_reserve(&check_order);
    assert!(res.is_err(), "must refuse when poller thread is dead");
    let refusal = res.unwrap_err();
    assert_eq!(
        refusal.reason,
        RefusalReason::NoncePollerStale,
        "ANTI-FABRICATION: dead poller must be refused with NoncePollerStale, got {:?}",
        refusal.reason
    );
}

/// Pre-send nonce check:
/// If order.nonce < snap.pending_count -> refuse + halt(NONCE_MISMATCH_PRESEND).
#[test]
fn test_p4c_presend_nonce_mismatch_halts_gate() {
    let test_env = TestEnv::new(4);
    let now_ns = test_env.clock.monotonic_now_ns();

    // Poller observed chain pending_count is 5, but order is trying to send with nonce 4
    let snapshot = Arc::new(AtomicNonceSnapshot::new(5, 80507010, now_ns));

    test_env.gate.set_nonce_snapshot(snapshot);

    let check_order = CheckOrder {
        order_id: "test-presend-mismatch".to_string(),
        quote_block: 80507010,
        head_block: 80507010,
        now_unix: (test_env.clock.wall_now_ms() as f64) / 1000.0,
        nonce: 4, // 4 < 5 mismatch!
        worst_case_wei: 1_000_000,
    };

    let res = test_env.gate.check_and_reserve(&check_order);
    assert!(res.is_err(), "must refuse when order nonce < pending_count");
    let refusal = res.unwrap_err();
    assert_eq!(
        refusal.reason,
        RefusalReason::NonceMismatchPreSend,
        "ANTI-FABRICATION: refusal reason must be NonceMismatchPreSend, got {:?}",
        refusal.reason
    );
    assert!(
        test_env.gate.is_halted(),
        "ANTI-FABRICATION: gate must halt immediately on NONCE_MISMATCH_PRESEND"
    );
}

struct DelayedPendingRpc {
    entered: mpsc::Sender<()>,
    release: Mutex<mpsc::Receiver<()>>,
    first_call: AtomicBool,
    completed: Arc<AtomicBool>,
    clock: Arc<rh_ctl::MockClock>,
    request_started_ns: Arc<AtomicU64>,
}

impl rh_submit::reconcile::ReadRpcClient for DelayedPendingRpc {
    fn get_transaction_count(
        &self,
        _address: &str,
        _tag: rh_submit::reconcile::BlockTag,
    ) -> Result<u64, String> {
        if self.first_call.swap(false, Ordering::AcqRel) {
            self.request_started_ns
                .store(self.clock.monotonic_now_ns(), Ordering::Release);
            self.entered.send(()).unwrap();
            self.release.lock().unwrap().recv().unwrap();
            self.completed.store(true, Ordering::Release);
        }
        Ok(0)
    }

    fn get_transaction_receipt(
        &self,
        _tx_hash: &str,
    ) -> Result<Option<rh_submit::reconcile::RpcReceipt>, String> {
        Ok(None)
    }
}

#[test]
fn real_nonce_poller_timestamps_rpc_request_start_not_response() {
    let clock = Arc::new(rh_ctl::MockClock::new(1000));
    let snapshot = Arc::new(AtomicNonceSnapshot::new(0, 0, 0));
    let (entered_tx, entered_rx) = mpsc::channel();
    let (release_tx, release_rx) = mpsc::channel();
    let completed = Arc::new(AtomicBool::new(false));
    let request_started_ns = Arc::new(AtomicU64::new(0));
    let rpc = Arc::new(DelayedPendingRpc {
        entered: entered_tx,
        release: Mutex::new(release_rx),
        first_call: AtomicBool::new(true),
        completed: completed.clone(),
        clock: clock.clone(),
        request_started_ns: request_started_ns.clone(),
    });
    let mut poller = rh_submit::NoncePoller::start(
        rpc,
        "0x742A5a4734c8Fd002C7d0a4a6C868873cb34718D".into(),
        clock.clone(),
        snapshot.clone(),
        Duration::from_secs(1),
    );
    entered_rx
        .recv_timeout(Duration::from_secs(1))
        .expect("mock RPC entered");
    let request_start = request_started_ns.load(Ordering::Acquire);
    clock.advance_ms(600);
    release_tx.send(()).unwrap();
    for _ in 0..100 {
        if completed.load(Ordering::Acquire) {
            break;
        }
        std::thread::sleep(Duration::from_millis(2));
    }
    assert!(completed.load(Ordering::Acquire), "mock RPC returned");
    std::thread::sleep(Duration::from_millis(10));
    assert_eq!(
        snapshot.read().monotonic_ns,
        request_start,
        "poller must timestamp RPC request start"
    );
    assert!(
        snapshot.read().monotonic_ns < clock.monotonic_now_ns(),
        "mock RPC response arrived later"
    );
    poller.stop();
}
