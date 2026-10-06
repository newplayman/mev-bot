//! N5: pre-send window re-check (Python `_PreChargeGuard`, live_runner.py:1076 / 1134-1141 @8eef5af).
mod common;

use common::{create_test_mock_sender, create_test_signer, get_golden_path, TestEnv};
use rh_ctl::clock::BlockClock;
use rh_sender::mock_server::MockTlsServer;
use rh_sender::types::Mode as SenderMode;
use rh_submit::{pre_send_window_check, SubmitError, SubmitInput, SubmitMode, Submitter};
use serde_json::Value;
use std::io::{BufRead, BufReader};
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::Arc;

fn plan_dto(max_block: u64, deadline: u64) -> rh_plan::PlanDto {
    serde_json::from_value(serde_json::json!({
        "legA": "0x00", "legB": "0x00",
        "tokenQuote": "0x0000000000000000000000000000000000000001",
        "tokenBase": "0x0000000000000000000000000000000000000002",
        "direction": 1, "amountIn": "1", "minProfit": "1",
        "deadline": deadline.to_string(), "maxBlockNumber": max_block.to_string()
    }))
    .expect("PlanDto json")
}

#[test]
fn window_check_boundaries_match_python_comparisons() {
    // Python: refuse when blocks_left < min_block_margin or secs_left < min_deadline_margin_s (strict <)
    let p = plan_dto(1_000, 2_000);
    assert!(pre_send_window_check(&p, 985, 1998.5, 15, 1.5).is_ok(), "exactly at both minima passes");
    assert!(matches!(
        pre_send_window_check(&p, 986, 1998.5, 15, 1.5),
        Err(SubmitError::PreSendWindowExpired { block_margin: 14, .. })
    ));
    match pre_send_window_check(&p, 985, 1998.501, 15, 1.5) {
        Err(SubmitError::PreSendWindowExpired { deadline_margin_s, .. }) => assert!(deadline_margin_s < 1.5),
        other => panic!("expected deadline refusal, got {other:?}"),
    }
    // head beyond max_block => negative margin, still an error (no u64 underflow)
    assert!(matches!(
        pre_send_window_check(&p, 1_500, 0.0, 15, 1.5),
        Err(SubmitError::PreSendWindowExpired { block_margin: -500, .. })
    ));
    // a window that does not fit u64 is refused
    let huge: rh_plan::PlanDto = serde_json::from_value(serde_json::json!({
        "legA": "0x00", "legB": "0x00",
        "tokenQuote": "0x0000000000000000000000000000000000000001",
        "tokenBase": "0x0000000000000000000000000000000000000002",
        "direction": 1, "amountIn": "1", "minProfit": "1",
        "deadline": "100000000000000000000", "maxBlockNumber": "1000"
    }))
    .unwrap();
    assert!(pre_send_window_check(&huge, 1, 1.0, 0, 0.0).is_err());
}

/// Head clock that answers the M2 cross-check with `head`, and every later read with `head + jump`
/// (a new block arrived while the order was being signed).
struct JumpClock {
    head: u64,
    jump: u64,
    calls: AtomicU64,
}
impl BlockClock for JumpClock {
    fn head_block(&self) -> u64 {
        if self.calls.fetch_add(1, Ordering::SeqCst) == 0 {
            self.head
        } else {
            self.head + self.jump
        }
    }

    fn head_status(&self) -> rh_ctl::clock::HeadStatus {
        rh_ctl::clock::HeadStatus { age_ms: Some(0), ws_up: true }
    }
}

fn golden_input() -> SubmitInput {
    let f = std::fs::File::open(get_golden_path()).expect("golden");
    for l in BufReader::new(f).lines() {
        let l = l.unwrap();
        if l.trim().is_empty() {
            continue;
        }
        let r: Value = serde_json::from_str(&l).unwrap();
        if r["expected"] == "ok" {
            let inputs = common::golden_inputs(&r["inputs"]);
            return SubmitInput::from_json_golden(&inputs).unwrap();
        }
    }
    panic!("no ok golden");
}

fn run(jump: u64, min_block: u64, min_deadline: f64) -> (Result<rh_submit::SubmitOutcome, SubmitError>, usize, usize) {
    let mock_server = MockTlsServer::start();
    let (sender, keys) = create_test_mock_sender(&mock_server, SenderMode::Live);
    let input = golden_input();
    let env = TestEnv::new(input.nonce);
    env.align_with_input(&input);
    let clock = Arc::new(JumpClock { head: input.l2_head_block, jump, calls: AtomicU64::new(0) });
    let mut s = Submitter::new_test_mock(
        env.gate.clone(),
        Arc::new(create_test_signer()),
        sender,
        clock,
        Some(keys),
        true,
        SubmitMode::Live,
    );
    s.set_pre_send_margins(min_block, min_deadline);
    let r = s.submit_order(&input);
    (r, env.journal.recover_open_orders().unwrap().len(), mock_server.request_count())
}

#[test]
fn head_advance_during_submit_refuses_before_commit_and_send() {
    // golden plan window = head + 25 blocks (slack): a 10-block advance leaves 15 => still OK; 11 => refused
    let (ok, open_ok, _) = run(10, 15, 1.5);
    let ok = ok.expect("margin == minimum must pass");
    assert!(ok.send_outcome.is_some(), "order must have been sent");
    assert_eq!(open_ok, 1, "committed order is open in the journal");

    let (r, seq, reqs) = run(11, 15, 1.5);
    match r {
        Err(SubmitError::PreSendWindowExpired { block_margin, min_block_margin, .. }) => {
            assert_eq!(block_margin, 14);
            assert_eq!(min_block_margin, 15);
        }
        other => panic!("expected PreSendWindowExpired, got {:?}", other.map(|_| "Ok")),
    }
    assert_eq!(seq, 0, "no open order may exist after a pre-send window refusal");
    assert_eq!(reqs, 0, "no bytes may reach the sequencer");
}

#[test]
fn deadline_margin_refuses_before_commit_and_send() {
    // golden deadline = now + 3 s with the gate clock aligned to now_unix: margin is exactly 3.0
    let (ok, _, _) = run(0, 15, 3.0);
    assert!(ok.is_ok(), "margin == minimum passes: {:?}", ok.err());
    let (r, seq, reqs) = run(0, 15, 3.001);
    assert!(matches!(r, Err(SubmitError::PreSendWindowExpired { .. })), "{:?}", r.map(|_| "Ok"));
    assert_eq!((seq, reqs), (0, 0));
}

#[test]
fn check_is_off_when_not_configured() {
    // same head jump of 11 blocks, no margins configured => no refusal (golden / harness behaviour unchanged)
    let mock_server = MockTlsServer::start();
    let (sender, keys) = create_test_mock_sender(&mock_server, SenderMode::Live);
    let input = golden_input();
    let env = TestEnv::new(input.nonce);
    env.align_with_input(&input);
    let clock = Arc::new(JumpClock { head: input.l2_head_block, jump: 11, calls: AtomicU64::new(0) });
    let mut s = Submitter::new_test_mock(
        env.gate.clone(),
        Arc::new(create_test_signer()),
        sender,
        clock,
        Some(keys),
        true,
        SubmitMode::Live,
    );
    assert!(s.submit_order(&input).is_ok());
}

#[test]
fn n5_recheck_is_strictly_after_signing_killing_mutant_m20() {
    let mock_server = MockTlsServer::start();
    let (sender, keys) = create_test_mock_sender(&mock_server, SenderMode::Live);
    let mut input = golden_input();
    // Exceed signer's max_gas_limit (3_000_000) so signing fails with SignRefused.
    input.gas_limit = 3_000_001;
    let env = TestEnv::new(input.nonce);
    env.align_with_input(&input);
    // JumpClock with jump=11 makes N5 pre-send window expired (14 blocks < min 15).
    let clock = Arc::new(JumpClock { head: input.l2_head_block, jump: 11, calls: AtomicU64::new(0) });
    let mut s = Submitter::new_test_mock(
        env.gate.clone(),
        Arc::new(create_test_signer()),
        sender,
        clock,
        Some(keys),
        true,
        SubmitMode::Live,
    );
    s.set_pre_send_margins(15, 1.5);
    let r = s.submit_order(&input);
    match r {
        Err(SubmitError::SignRefused(reason)) => {
            assert!(
                reason.0.contains("gas out of bounds"),
                "expected gas limit error from signer, got {reason:?}"
            );
        }
        Err(SubmitError::PreSendWindowExpired { .. }) => {
            panic!("MUTATION DETECTED (M20): N5 pre-send check ran BEFORE signing! Sign stage must execute before N5.");
        }
        other => panic!("expected SignRefused, got {other:?}"),
    }
}
