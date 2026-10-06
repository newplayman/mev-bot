//! P4d review item 5 / 10e (R2): a failed send_raw is NOT proof of non-inclusion; a halted gate (startup
//! reconciliation inconsistency) never grants a lease.
mod common;

use common::{create_test_mock_sender, create_test_signer, get_golden_path, TestEnv};
use rh_ctl::error::CtlError;
use rh_ctl::types::{GrantLease, OutboundMessage, OutcomeResult};
use rh_sender::mock_server::MockTlsServer;
use rh_sender::types::Mode as SenderMode;
use rh_submit::{SubmitError, SubmitInput, SubmitMode, Submitter};
use serde_json::Value;
use std::fs::File;
use std::io::{BufRead, BufReader};
use std::sync::Arc;

fn load_one_golden() -> SubmitInput {
    for line in BufReader::new(File::open(get_golden_path()).unwrap()).lines() {
        let line = line.unwrap();
        if line.trim().is_empty() {
            continue;
        }
        let r: Value = serde_json::from_str(&line).unwrap();
        if r.get("expected").and_then(|v| v.as_str()) == Some("ok") {
            return SubmitInput::from_json(&common::golden_inputs(&r["inputs"])).unwrap();
        }
    }
    panic!("no ok golden");
}

#[test]
fn send_raw_failure_books_expired_unknown_at_worst_case_never_not_included() {
    let mock = MockTlsServer::start();
    let (sender, keys) = create_test_mock_sender(&mock, SenderMode::Live);
    let env = TestEnv::new(0);
    let mut sub = Submitter::new_test_mock(
        env.gate.clone(),
        Arc::new(create_test_signer()),
        sender,
        env.block_clock.clone(),
        Some(keys),
        true,
        SubmitMode::Live,
    );
    let input = load_one_golden();
    env.align_with_input(&input);
    let worst = input.worst_case_wei();
    let (tx, rx) = std::sync::mpsc::channel::<OutboundMessage>();
    env.gate.set_outbound_sender(tx);
    let spend_before = env.gate.create_idle_lease_ack().spend_left_wei;

    sub.sender_mut().unwrap().pause_maintenance_for_test();
    sub.sender_mut().unwrap().mark_all_connections_broken_for_test();
    let res = sub.submit_order(&input);
    assert!(matches!(res, Err(SubmitError::SendError(_))), "got {:?}", res);

    let outcomes: Vec<_> = rx
        .try_iter()
        .filter_map(|m| if let OutboundMessage::OrderOutcome(o) = m { Some(o) } else { None })
        .collect();
    assert_eq!(outcomes.len(), 1, "exactly one outcome expected");
    let o = &outcomes[0];
    assert_ne!(o.result, OutcomeResult::NotIncluded, "send_raw failure must not claim not_included");
    assert_eq!(o.result, OutcomeResult::ExpiredUnknown);
    assert_eq!(o.gas_spent_wei, worst, "worst case stays booked (booked={}, worst={})", o.gas_spent_wei, worst);
    // lease spend: debited by the reservation, nothing refunded
    let spend_after = env.gate.create_idle_lease_ack().spend_left_wei;
    assert_eq!(
        spend_before - spend_after,
        worst,
        "spend delta {} must equal worst case {}",
        spend_before - spend_after,
        worst
    );
    assert!(env.gate.is_halted());
    assert!(env.journal.recover_open_orders().unwrap().is_empty(), "outcome journaled -> order closed");
}

#[test]
fn halted_gate_refuses_grant_lease_and_leaves_lease_unchanged() {
    let env = TestEnv::new(0);
    // TestEnv starts with an active lease; revoke it so a grant would visibly change state
    let before = env.gate.current_lease_id();
    env.gate.halt("NONCE_AHEAD_OF_CHAIN: local next-nonce 1 > on-chain pending count 0");
    let g = GrantLease {
        seq: 9,
        ts_ms: 1,
        lease_id: "new-lease-after-halt".to_string(),
        max_orders: 1,
        max_spend_wei: 1_000_000_000_000,
        max_gas_wei_per_order: 1_000_000_000,
        ttl_s: 60,
        nonce_expected: env.gate.local_nonce(),
    };
    match env.gate.grant_lease(&g) {
        Err(CtlError::AlreadyHalted(r)) => assert!(r.starts_with("NONCE_AHEAD_OF_CHAIN"), "reason {r}"),
        other => panic!("halted gate must refuse the grant, got {:?}", other.map(|a| a.lease_id)),
    }
    assert_eq!(env.gate.current_lease_id(), before, "lease must be unchanged");
}

/// Reconciliation runs BEFORE the control plane accepts a bridge: when it cannot complete (read RPC
/// unreachable) the harness exits non-zero and the control socket is never created, so no lease can ever
/// be granted on an unreconciled state.
#[test]
fn restart_reconciliation_failure_exits_before_control_socket_exists() {
    use std::os::unix::fs::PermissionsExt;
    use std::process::{Command, Stdio};
    use std::time::{Duration, Instant};

    let tmp = tempfile::tempdir().unwrap();
    let run = tmp.path().join("run");
    let state = tmp.path().join("state");
    for d in [&run, &state] {
        std::fs::create_dir_all(d).unwrap();
        std::fs::set_permissions(d, std::fs::Permissions::from_mode(0o700)).unwrap();
    }
    let sock = run.join("ctl.sock");
    let dead_port = {
        let l = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
        l.local_addr().unwrap().port()
    }; // listener dropped: nothing listens on dead_port
    let mut child = Command::new(env!("CARGO_BIN_EXE_rh-ctl-harness"))
        .arg("--ctl-sock").arg(&sock)
        .arg("--state-dir").arg(&state)
        .arg("--mode").arg("mock-live")
        .arg("--read-rpc-url").arg(format!("http://127.0.0.1:{dead_port}"))
        .stdout(Stdio::null())
        .stderr(Stdio::piped())
        .spawn()
        .expect("spawn harness");
    let deadline = Instant::now() + Duration::from_secs(40);
    let mut socket_seen = false;
    let status = loop {
        if sock.exists() {
            socket_seen = true;
        }
        if let Some(st) = child.try_wait().unwrap() {
            break st;
        }
        if Instant::now() > deadline {
            let _ = child.kill();
            panic!("harness neither exited nor failed within 40 s");
        }
        std::thread::sleep(Duration::from_millis(5));
    };
    assert!(!status.success(), "must exit non-zero, got {:?}", status);
    assert!(!socket_seen, "control socket must never be created before reconciliation succeeds");
    let mut err = String::new();
    use std::io::Read;
    child.stderr.take().unwrap().read_to_string(&mut err).unwrap();
    assert!(err.contains("startup reconciliation failed"), "stderr: {}", err);
}
