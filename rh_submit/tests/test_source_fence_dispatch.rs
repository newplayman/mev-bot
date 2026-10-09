mod common;

use common::{TestEnv, create_test_mock_sender, create_test_signer, get_golden_path};
use rh_hotpath::node;
use rh_sender::mock_server::MockTlsServer;
use rh_sender::types::Mode as SenderMode;
use rh_submit::{SubmitError, SubmitInput, SubmitMode, Submitter};
use serde_json::Value;
use std::fs::File;
use std::io::{BufRead, BufReader};
use std::sync::Arc;

fn golden_input() -> SubmitInput {
    for line in BufReader::new(File::open(get_golden_path()).expect("golden file")).lines() {
        let record: Value = serde_json::from_str(&line.expect("golden line")).expect("golden json");
        if record["expected"] == "ok" {
            return SubmitInput::from_json_golden(&common::golden_inputs(&record["inputs"]))
                .expect("golden submit input");
        }
    }
    panic!("golden file lacks an accepted input");
}

#[test]
fn source_advance_after_durable_intent_before_dispatch_sends_zero_and_halts() {
    let server = MockTlsServer::start();
    let (sender, keys) = create_test_mock_sender(&server, SenderMode::Live);
    let input = golden_input();
    let env = TestEnv::new(input.nonce);
    env.align_with_input(&input);
    node::reset_latest_node_head(input.l2_head_block);
    let owner_hash = [0x42; 32];
    node::report_latest_node_head_with_hash(input.l2_head_block, Some(owner_hash));
    node::publish_owner_canonical_frame(7, input.l2_head_block, owner_hash);
    let fence = node::node_source_fence(input.l2_head_block, 7, owner_hash).expect("initial source fence");
    let mut submitter = Submitter::new_test_mock(
        env.gate.clone(),
        Arc::new(create_test_signer()),
        sender,
        env.block_clock.clone(),
        Some(keys),
        true,
        SubmitMode::Live,
    );

    // Test-only hook advances the same process-global source publisher after durable Gate intent,
    // exactly before the production dispatch-grant check.
    unsafe { std::env::set_var("RH_TEST_ADVANCE_SOURCE_AFTER_COMMIT_BEFORE_SEND", "1") };
    let result = submitter.submit_order_with_source_fence(&input, fence);
    unsafe { std::env::remove_var("RH_TEST_ADVANCE_SOURCE_AFTER_COMMIT_BEFORE_SEND") };

    assert!(matches!(result, Err(SubmitError::Halted(ref reason)) if reason.contains("SOURCE_ADVANCED_AFTER_DURABLE_INTENT_BEFORE_DISPATCH")));
    assert_eq!(server.request_count(), 0, "source advanced before dispatch grant; mock sender must see zero requests");
    assert_eq!(env.journal.recover_open_orders().expect("journal recovery").len(), 1,
        "committed nonce remains an unresolved open intent and must not be reused");
    assert!(env.gate.is_halted(), "Gate must halt after intent commit if source invalidates before dispatch");
}

#[test]
fn source_advance_after_owner_check_before_intent_aborts_without_send() {
    let server = MockTlsServer::start();
    let (sender, keys) = create_test_mock_sender(&server, SenderMode::Live);
    let input = golden_input();
    let env = TestEnv::new(input.nonce);
    env.align_with_input(&input);
    node::reset_latest_node_head(input.l2_head_block);
    let owner_hash = [0x24; 32];
    node::report_latest_node_head_with_hash(input.l2_head_block, Some(owner_hash));
    node::publish_owner_canonical_frame(11, input.l2_head_block, owner_hash);
    let fence = node::node_source_fence(input.l2_head_block, 11, owner_hash).expect("initial source fence");
    let mut submitter = Submitter::new_test_mock(
        env.gate.clone(),
        Arc::new(create_test_signer()),
        sender,
        env.block_clock.clone(),
        Some(keys),
        true,
        SubmitMode::Live,
    );

    unsafe { std::env::set_var("RH_TEST_ADVANCE_SOURCE_BEFORE_COMMIT", "1") };
    let result = submitter.submit_order_with_source_fence(&input, fence);
    unsafe { std::env::remove_var("RH_TEST_ADVANCE_SOURCE_BEFORE_COMMIT") };

    assert!(matches!(result, Err(SubmitError::Halted(reason)) if reason.contains("source fence changed before durable intent")));
    assert_eq!(server.request_count(), 0, "source advance before intent linearization must send zero requests");
    assert_eq!(env.journal.recover_open_orders().expect("journal recovery").len(), 0,
        "source advance before intent commit must leave no durable Gate intent");
}
