mod common;

use common::{get_golden_path, TestEnv};
use rh_ctl::gate::CheckOrder;
use rh_submit::SubmitInput;
use serde_json::Value;
use std::fs::File;
use std::io::{BufRead, BufReader};

fn load_first_golden_input() -> SubmitInput {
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
            return SubmitInput::from_json(&common::golden_inputs(&record["inputs"])).expect("parse SubmitInput");
        }
    }
    panic!("no golden ok case found");
}

#[test]
fn test_crash_recovery_between_journal_and_send() {
    let test_env = TestEnv::new(0);
    let journal_path = test_env.journal_path.clone();

    let input = load_first_golden_input();
    test_env.align_with_input(&input);

    // 1. Simulate process running: check_and_reserve and commit_sent (journal fdatasync done)
    let order_id = input.order_id();
    let check_order = CheckOrder {
        order_id: order_id.clone(),
        quote_block: input.quote_block(),
        head_block: input.l2_head_block,
        now_unix: input.now_unix,
        nonce: input.nonce,
        worst_case_wei: input.worst_case_wei(),
    };

    let mut permit = test_env.gate.check_and_reserve(&check_order).expect("reserve");
    let expected_tx_hash =
        "0xdeadbeef1234567890abcdef1234567890abcdef1234567890abcdef12345678".to_string();
    let order_sent = test_env
        .gate
        .commit_sent(&mut permit, expected_tx_hash.clone(), 123456)
        .expect("commit sent");

    assert_eq!(order_sent.order_id, order_id);

    // 2. SIMULATE SUDDEN CRASH BEFORE SEND / RECEIPT OUTCOME
    // Notice: Keep test_env._temp_dir alive to preserve the disk state!
    drop(permit);

    // 3. System restart: instantiate brand new Gate / Submitter pointing to the same journal file
    let reopened_journal =
        rh_ctl::journal::PresendJournal::open(&journal_path).expect("reopen journal");
    let recovered_orders = reopened_journal
        .recover_open_orders()
        .expect("recover open orders");

    assert_eq!(
        recovered_orders.len(),
        1,
        "ANTI-FABRICATION: expected exactly 1 open order recovered from journal, found {}",
        recovered_orders.len()
    );

    let recovered = &recovered_orders[0];
    assert_eq!(recovered.order_id, order_id, "recovered order_id matches");
    assert_eq!(recovered.tx_hash, expected_tx_hash, "recovered tx_hash matches");
    assert_eq!(recovered.nonce, input.nonce, "recovered nonce matches");
    assert_eq!(
        recovered.worst_case_wei,
        input.worst_case_wei(),
        "recovered worst_case_wei matches"
    );

    println!(
        "CRASH RECOVERY VERIFIED: successfully recovered open order '{}' with tx_hash '{}' from durable journal",
        recovered.order_id, recovered.tx_hash
    );

    // 4. Once settled with outcome, subsequent recovery reports 0 open orders
    reopened_journal
        .append_outcome(&order_id, "success", 500)
        .expect("append outcome");

    let after_settlement = reopened_journal
        .recover_open_orders()
        .expect("recover after settlement");
    assert_eq!(
        after_settlement.len(),
        0,
        "all orders settled, open orders must be empty"
    );
}
