mod common;

use common::TestEnv;
use rh_ctl::error::RefusalReason;
use rh_ctl::flock::StateFlock;
use rh_ctl::journal::PresendJournal;
use rh_ctl::nonce::AtomicNonceSnapshot;
use rh_ctl::types::{OrderSent, OutcomeAck};
use rh_ctl::{CheckOrder, Clock};
use rh_submit::reconcile::{reconcile_startup, BlockTag, ReadRpcClient, RpcReceipt};
use std::os::unix::fs::PermissionsExt;
use std::path::PathBuf;
use std::process::Command;
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::Arc;

fn get_admin_bin() -> PathBuf {
    PathBuf::from(env!("CARGO_BIN_EXE_rh-ctl-admin"))
}

#[derive(Default, Clone)]
struct MockRpc {
    latest: Arc<AtomicU64>,
    pending: Arc<AtomicU64>,
}

impl ReadRpcClient for MockRpc {
    fn get_transaction_count(&self, _addr: &str, tag: BlockTag) -> Result<u64, String> {
        match tag {
            BlockTag::Latest => Ok(self.latest.load(Ordering::Relaxed)),
            BlockTag::Pending => Ok(self.pending.load(Ordering::Relaxed)),
        }
    }

    fn get_transaction_receipt(&self, _tx_hash: &str) -> Result<Option<RpcReceipt>, String> {
        Ok(None)
    }
}

/// Branch 1: Startup local nonce ahead of chain pending count halts gate with NONCE_AHEAD_OF_CHAIN.
#[test]
fn test_startup_local_nonce_ahead_of_chain_halts() {
    let rpc = MockRpc {
        latest: Arc::new(AtomicU64::new(0)),
        pending: Arc::new(AtomicU64::new(0)),
    };

    // An unbroadcast intent with nonce 0 was committed in the journal, so next-nonce is 1, but chain pending is 0
    let orders = vec![OrderSent {
        msg_type: "order_sent".to_string(),
        seq: 1,
        ts_ms: 1000,
        order_id: "unbroadcast_1".to_string(),
        lease_id: "L1".to_string(),
        nonce: 0,
        tx_hash: "0x123".to_string(),
        worst_case_wei: 1000,
        quote_block: 100,
        head_block_at_send: 100,
        journal_seq: 1,
        t_int_ns: 100,
        classification: None,
    }];

    let recon = reconcile_startup(orders, "0xabcd", &rpc).unwrap();
    assert!(recon.inconsistency.is_some(), "must detect inconsistency");
    let reason = recon.inconsistency.unwrap();
    assert!(
        reason.contains("NONCE_AHEAD_OF_CHAIN"),
        "ANTI-FABRICATION: inconsistency must specify NONCE_AHEAD_OF_CHAIN, got: {}",
        reason
    );
}

/// Branch 2: a single ahead snapshot is transient; two consecutive ahead snapshots halt the gate.
#[test]
fn test_presend_local_nonce_ahead_of_chain_halts() {
    let test_env = TestEnv::new(1);
    let now_ns = test_env.clock.monotonic_now_ns();

    // Snapshot indicates chain pending count is 1, but order tries to send with nonce 2
    let snapshot = Arc::new(AtomicNonceSnapshot::new(
        1,
        80507010,
        now_ns,
    ));
    test_env.gate.set_nonce_snapshot(snapshot.clone());

    let first_order = CheckOrder {
        order_id: "seed-commit".to_string(),
        quote_block: 80507010,
        head_block: 80507010,
        now_unix: (test_env.clock.wall_now_ms() as f64) / 1000.0,
        nonce: 1,
        worst_case_wei: 1000,
    };
    let mut permit = test_env.gate.check_and_reserve(&first_order).expect("seed nonce passes");
    test_env.gate.commit_sent(&mut permit, "0xseed".into(), 1).expect("seed commit");
    test_env.gate.report_outcome(
        &first_order.order_id,
        rh_ctl::OutcomeResult::Success,
        1,
        Some(80507011),
        Some(1),
        Vec::new(),
    ).expect("seed outcome");
    test_env.gate.process_outcome_ack(&OutcomeAck {
        seq: 3,
        ts_ms: test_env.clock.wall_now_ms(),
        order_id: first_order.order_id.clone(),
        governor_ok: true,
        lease_remaining_orders: 10,
        lease_remaining_wei: 9_000_000_000_000_000,
    });

    let check_order = CheckOrder {
        order_id: "ahead-order".to_string(),
        quote_block: 80507010,
        head_block: 80507010,
        now_unix: (test_env.clock.wall_now_ms() as f64) / 1000.0,
        nonce: 2, // 2 > 1
        worst_case_wei: 1000,
    };

    let res = test_env.gate.check_and_reserve(&check_order);
    assert!(res.is_err(), "must refuse when order nonce > pending count");
    let refusal = res.unwrap_err();
    assert_eq!(
        refusal.reason,
        RefusalReason::NonceAheadWithinGrace,
        "one post-commit ahead observation only refuses, got {:?}",
        refusal.reason
    );
    assert!(!test_env.gate.is_halted(), "one ahead snapshot must not halt");

    test_env.clock.advance_ms(10);
    snapshot.update(1, 80507010, test_env.clock.monotonic_now_ns());
    let refusal = test_env.gate.check_and_reserve(&check_order).unwrap_err();
    assert_eq!(
        refusal.reason, RefusalReason::NonceAheadWithinGrace,
        "two snapshots inside grace must still refuse without halting, got {:?}", refusal.reason
    );
    assert!(!test_env.gate.is_halted());

    test_env.clock.advance_ms(500);
    snapshot.update(1, 80507010, test_env.clock.monotonic_now_ns());
    let refusal = test_env.gate.check_and_reserve(&check_order).unwrap_err();
    assert_eq!(refusal.reason, RefusalReason::NonceAheadOfChain);
    assert!(
        test_env.gate.is_halted(),
        "ANTI-FABRICATION: gate must halt on NONCE_AHEAD_OF_CHAIN"
    );
}

/// Branch 3: Offline operator tool refuses when harness is running (state flock held).
#[test]
fn test_admin_nonce_reset_refuses_when_harness_running() {
    let tmp = tempfile::tempdir().unwrap();
    std::fs::set_permissions(tmp.path(), std::fs::Permissions::from_mode(0o700)).unwrap();
    let state_dir = tmp.path().to_path_buf();
    let state_file = state_dir.join("submitter_state.json");
    let journal_path = state_dir.join("presend_intent.bin");

    // Create journal and hold flock (simulating active harness)
    let journal = PresendJournal::open(&journal_path).unwrap();
    let _active_flock = StateFlock::acquire(&state_file);
    assert!(_active_flock.is_held());

    // Write one unbroadcast order
    let order = OrderSent {
        msg_type: "order_sent".to_string(),
        seq: 1,
        ts_ms: 1000,
        order_id: "order_held".to_string(),
        lease_id: "L1".to_string(),
        nonce: 0,
        tx_hash: "0x123".to_string(),
        worst_case_wei: 1000,
        quote_block: 100,
        head_block_at_send: 100,
        journal_seq: 1,
        t_int_ns: 100,
        classification: None,
    };
    journal.append_intent(&order).unwrap();

    let admin_bin = get_admin_bin();
    let output = Command::new(&admin_bin)
        .arg("nonce-reset")
        .arg("--state-dir")
        .arg(&state_dir)
        .arg("--to")
        .arg("0")
        .arg("--confirm-not-broadcast")
        .arg("order_held")
        .output()
        .expect("run rh-ctl-admin");

    assert!(
        !output.status.success(),
        "ANTI-FABRICATION: rh-ctl-admin must fail while state flock is held"
    );
    let stderr = String::from_utf8_lossy(&output.stderr);
    assert!(
        stderr.contains("running") || stderr.contains("flock held"),
        "stderr must explain flock refusal: {}",
        stderr
    );
}

/// Branch 4: Offline operator tool refuses if order_id is not among uncompleted open intents.
#[test]
fn test_admin_nonce_reset_refuses_wrong_order_id() {
    let tmp = tempfile::tempdir().unwrap();
    std::fs::set_permissions(tmp.path(), std::fs::Permissions::from_mode(0o700)).unwrap();
    let state_dir = tmp.path().to_path_buf();
    let journal_path = state_dir.join("presend_intent.bin");

    let _journal = PresendJournal::open(&journal_path).unwrap();

    let admin_bin = get_admin_bin();
    let output = Command::new(&admin_bin)
        .arg("nonce-reset")
        .arg("--state-dir")
        .arg(&state_dir)
        .arg("--to")
        .arg("0")
        .arg("--confirm-not-broadcast")
        .arg("non_existent_order")
        .output()
        .expect("run rh-ctl-admin");

    assert!(
        !output.status.success(),
        "ANTI-FABRICATION: rh-ctl-admin must fail for non-existent order"
    );
    let stderr = String::from_utf8_lossy(&output.stderr);
    assert!(
        stderr.contains("not found"),
        "stderr must explain order not found: {}",
        stderr
    );
}

/// Branch 5: Offline operator tool successfully resets unbroadcast order and writes audit record.
#[test]
fn test_admin_nonce_reset_succeeds_and_writes_audit_record() {
    let tmp = tempfile::tempdir().unwrap();
    std::fs::set_permissions(tmp.path(), std::fs::Permissions::from_mode(0o700)).unwrap();
    let state_dir = tmp.path().to_path_buf();
    let journal_path = state_dir.join("presend_intent.bin");

    let journal = PresendJournal::open(&journal_path).unwrap();
    let order = OrderSent {
        msg_type: "order_sent".to_string(),
        seq: 1,
        ts_ms: 1000,
        order_id: "unbroadcast_to_reset".to_string(),
        lease_id: "L1".to_string(),
        nonce: 0,
        tx_hash: "0x456".to_string(),
        worst_case_wei: 1000,
        quote_block: 100,
        head_block_at_send: 100,
        journal_seq: 1,
        t_int_ns: 100,
        classification: None,
    };
    journal.append_intent(&order).unwrap();
    drop(journal);

    // Run admin command to reset
    let admin_bin = get_admin_bin();
    let output = Command::new(&admin_bin)
        .arg("nonce-reset")
        .arg("--state-dir")
        .arg(&state_dir)
        .arg("--to")
        .arg("0")
        .arg("--confirm-not-broadcast")
        .arg("unbroadcast_to_reset")
        .output()
        .expect("run rh-ctl-admin");

    assert!(
        output.status.success(),
        "rh-ctl-admin must succeed: stderr={}",
        String::from_utf8_lossy(&output.stderr)
    );

    // Reopen journal and assert open orders is now empty (the unbroadcast order is aborted)
    let journal2 = PresendJournal::open(&journal_path).unwrap();
    let open_orders = journal2.recover_open_orders().unwrap();
    assert!(
        open_orders.is_empty(),
        "ANTI-FABRICATION: open orders must be empty after operator reset"
    );

    // The audit record must be durably present in the journal file (CRC + 512-byte aligned payload).
    let raw = std::fs::read(&journal_path).unwrap();
    let needle = b"nonce-reset";
    let pos = raw
        .windows(needle.len())
        .position(|w| w == needle)
        .expect("audit record with action nonce-reset must be in the journal file");
    // v2 payload record header (V1_HEADER_LEN) starts on a 512-byte boundary; payload is within the same slot.
    assert!(pos % 512 < 512 - needle.len(), "audit payload must not straddle a 512 slot (pos={})", pos);

    // Run startup reconciliation: now clean, local_nonce=0, no inconsistency!
    let rpc = MockRpc {
        latest: Arc::new(AtomicU64::new(0)),
        pending: Arc::new(AtomicU64::new(0)),
    };
    let recon = reconcile_startup(open_orders, "0xabcd", &rpc).unwrap();
    assert_eq!(recon.local_nonce, 0);
    assert!(
        recon.inconsistency.is_none(),
        "ANTI-FABRICATION: reconciliation must be clean after operator reset"
    );
}

/// Branch 6: --to that differs from the confirmed order's nonce is refused and the journal is untouched.
#[test]
fn test_admin_nonce_reset_refuses_wrong_target_nonce() {
    let tmp = tempfile::tempdir().unwrap();
    std::fs::set_permissions(tmp.path(), std::fs::Permissions::from_mode(0o700)).unwrap();
    let state_dir = tmp.path().to_path_buf();
    let journal_path = state_dir.join("presend_intent.bin");

    let journal = PresendJournal::open(&journal_path).unwrap();
    let order = OrderSent {
        msg_type: "order_sent".to_string(),
        seq: 1,
        ts_ms: 1000,
        order_id: "o_nonce5".to_string(),
        lease_id: "L1".to_string(),
        nonce: 5,
        tx_hash: "0x789".to_string(),
        worst_case_wei: 1000,
        quote_block: 100,
        head_block_at_send: 100,
        journal_seq: 1,
        t_int_ns: 100,
        classification: None,
    };
    journal.append_intent(&order).unwrap();
    drop(journal);

    let output = Command::new(get_admin_bin())
        .args(["nonce-reset", "--state-dir"])
        .arg(&state_dir)
        .args(["--to", "3", "--confirm-not-broadcast", "o_nonce5"])
        .output()
        .expect("run rh-ctl-admin");
    assert!(!output.status.success(), "wrong --to must be refused");
    let stderr = String::from_utf8_lossy(&output.stderr);
    assert!(stderr.contains("--to 3 != nonce 5"), "stderr: {}", stderr);

    let j2 = PresendJournal::open(&journal_path).unwrap();
    assert_eq!(j2.recover_open_orders().unwrap().len(), 1, "order must stay open");
}
