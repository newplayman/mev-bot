mod common;

use common::TestEnv;
use rh_ctl::error::RefusalReason;
use rh_ctl::Clock;
use rh_submit::{SubmitMode, Submitter};

#[cfg(feature = "test-mock")]
#[test]
fn test_submitter_send_capable_mode_without_poller_refuses_to_start() {
    use common::{create_test_mock_sender, create_test_signer};
    use rh_sender::mock_server::MockTlsServer;
    use rh_sender::types::Mode as SenderMode;
    use std::sync::Arc;

    let env = TestEnv::new_unpolled(100);

    let dummy_server = MockTlsServer::start();
    let (sender, _live_keys) = create_test_mock_sender(&dummy_server, SenderMode::Live);
    let signer = Arc::new(create_test_signer());

    // In MockLive (can SEND), Submitter::new must fail because Gate has no poller snapshot
    let res = Submitter::new(
        env.gate.clone(),
        signer,
        Some(sender),
        env.block_clock.clone(),
        None,
        true,
        SubmitMode::MockLive,
    );
    assert!(res.is_err(), "Submitter in MockLive mode without poller must fail to construct");
    let err = res.err().unwrap();
    let msg = format!("{:?}", err);
    assert!(
        msg.contains("send-capable mode requires Gate with attached nonce poller snapshot"),
        "Unexpected error: {}",
        msg
    );
}

#[test]
fn test_submitter_refuse_and_shadow_modes_without_poller_can_start() {
    let env = TestEnv::new_unpolled(100);

    let sub_refuse = Submitter::new_unsigned(
        env.gate.clone(),
        None,
        env.block_clock.clone(),
        SubmitMode::Refuse,
    );
    assert!(sub_refuse.is_ok(), "Refuse mode without poller must start cleanly: {:?}", sub_refuse.err());

    let sub_shadow = Submitter::new_unsigned(
        env.gate.clone(),
        None,
        env.block_clock.clone(),
        SubmitMode::Shadow,
    );
    assert!(sub_shadow.is_ok(), "Shadow mode without poller must start cleanly: {:?}", sub_shadow.err());
}

#[test]
fn test_initial_snapshot_timestamp_zero_treated_as_stale_immediately() {
    use rh_ctl::gate::CheckOrder;
    use std::sync::Arc;

    let env = TestEnv::new_unpolled(100);
    // Mimic the harness initial snapshot with timestamp = 0
    let initial_snapshot = Arc::new(rh_ctl::nonce::AtomicNonceSnapshot::new(100, 0, 0));
    env.gate.set_nonce_snapshot(initial_snapshot);

    let head = env.block_clock.head_block();
    let order = CheckOrder {
        order_id: "m1-initial-zero-timestamp".to_string(),
        quote_block: head,
        head_block: head,
        now_unix: (env.clock.wall_now_ms() as f64) / 1000.0,
        nonce: 100,
        worst_case_wei: 1_000,
    };

    let res = env.gate.check_and_reserve(&order);
    assert!(res.is_err(), "Snapshot with timestamp 0 must be treated as stale immediately");
    assert_eq!(
        res.unwrap_err().reason,
        RefusalReason::NoncePollerStale,
        "ANTI-FABRICATION: timestamp 0 must cause NoncePollerStale"
    );
}
