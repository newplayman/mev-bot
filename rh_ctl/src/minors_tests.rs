//! Unit tests for the v0.4 review minors m1-m10 (cfg(test) only: they use the fault-injection /
//! pause hooks that are compiled out of every non-test build).

use crate::clock::Clock;
use crate::error::{CtlError, RefusalReason};
use crate::events::{DiagEvent, EventsLogger, FundsEvent};
use crate::gate::CheckOrder;
use crate::journal::{JournalOptions, PresendJournal, INTENT_V2_SLOT_SIZE};
use crate::test_helpers::TestGateEnv;
use crate::types::{OrderSent, OutcomeResult};
use std::os::unix::fs::{MetadataExt, OpenOptionsExt, PermissionsExt};
use std::path::PathBuf;
use std::sync::atomic::Ordering;
use std::sync::Arc;
use std::time::Duration;

fn order(env: &TestGateEnv, id: &str, nonce: u64) -> CheckOrder {
    CheckOrder {
        order_id: id.to_string(),
        quote_block: 100,
        head_block: 100,
        now_unix: env.clock.wall_now_ms() as f64 / 1000.0,
        nonce,
        worst_case_wei: 1_000,
    }
}

fn sent(id: &str, nonce: u64) -> OrderSent {
    OrderSent {
        msg_type: "order_sent".to_string(),
        seq: nonce,
        ts_ms: 1,
        order_id: id.to_string(),
        lease_id: "lease-x".to_string(),
        nonce,
        tx_hash: format!("0x{:064x}", nonce),
        worst_case_wei: 5,
        quote_block: 1,
        head_block_at_send: 1,
        journal_seq: 0,
        t_int_ns: 0,
        classification: None,
    }
}

struct SecureDir {
    _d: tempfile::TempDir,
    p: PathBuf,
}
fn secure_dir() -> SecureDir {
    let d = tempfile::tempdir().unwrap();
    let p = d.path().join("s");
    std::fs::create_dir_all(&p).unwrap();
    std::fs::set_permissions(&p, std::fs::Permissions::from_mode(0o700)).unwrap();
    SecureDir { _d: d, p }
}
fn opts(cap: u64) -> JournalOptions {
    JournalOptions { capacity: cap, use_odsync: false, enable_bg_extender: false, low_water_mark_slots: 0 }
}

// ---------------------------------------------------------------- m1
#[test]
fn m1_order_id_over_64_bytes_refused_at_check_and_not_journaled() {
    let env = TestGateEnv::new(100);
    let long_id = "x".repeat(65);
    let long_order = order(&env, &long_id, 100);
    let r = env.gate.check_and_reserve(&long_order);
    match r {
        Err(refusal) => assert_eq!(refusal.reason, RefusalReason::OrderIdTooLong),
        Ok(_) => panic!("65-byte order_id must be refused"),
    }
    // Nothing was reserved: a valid order right after is accepted (in-flight slot untouched).
    let ok_id = "y".repeat(64);
    let ok_order = order(&env, &ok_id, 100);
    let permit = env.gate.check_and_reserve(&ok_order);
    assert!(permit.is_ok(), "64-byte id must pass: {:?}", permit.err());
    drop(permit);

    // Defense in depth at the journal: direct append of an over-long id is an Err, never a truncation.
    let sd = secure_dir();
    let j = PresendJournal::open_with_options(&sd.p.join("j.bin"), opts(64 * 1024)).unwrap();
    let e = j.append_intent(&sent(&long_id, 1)).unwrap_err();
    assert!(matches!(e, CtlError::ProtocolViolation(_)), "got {:?}", e);
    assert_eq!(j.current_seq(), 0, "nothing journaled");
    // Exactly-64 ids round-trip and are completable (no silent truncation).
    j.append_intent(&sent(&ok_id, 2)).unwrap();
    assert_eq!(j.recover_open_orders().unwrap()[0].order_id, ok_id);
    j.append_outcome(&ok_id, "success", 1).unwrap();
    assert!(j.recover_open_orders().unwrap().is_empty(), "64-byte id is completed by its outcome");
}

// ---------------------------------------------------------------- m2
#[test]
fn m2_poll_timeouts_keeps_in_flight_and_halts_when_outcome_not_durable() {
    let env = TestGateEnv::new(100);
    let o = order(&env, "m2-ord", 100);
    let mut permit = env.gate.check_and_reserve(&o).unwrap();
    env.gate.commit_sent(&mut permit, "0xtx".to_string(), 1).unwrap();
    std::mem::forget(permit); // committed permit: slot stays held until an outcome is journaled

    env.clock.advance_ms(30_001);
    env.gate.journal_for_test().sync_fault_hook().fail_sync.store(true, Ordering::SeqCst);
    let r = env.gate.poll_timeouts();
    assert!(r.is_err(), "outcome journal failure must surface: {:?}", r);
    assert!(env.gate.is_halted());
    assert!(env.gate.halt_reason().unwrap().starts_with("JOURNAL_WRITE_FAILED"));
    // The in-flight slot must STILL be held (old code released it before the journal write).
    env.gate.journal_for_test().sync_fault_hook().fail_sync.store(false, Ordering::SeqCst);
    assert!(
        env.gate.in_flight_for_test(),
        "in-flight slot must stay held when the timeout outcome could not be journaled"
    );
}

// ---------------------------------------------------------------- m4
#[cfg(debug_assertions)]
#[test]
#[should_panic(expected = "hot-path thread")]
fn m4_hot_path_assertion_fires_on_a_marked_hot_thread() {
    let sd = secure_dir();
    let logger = EventsLogger::open(&sd.p.join("e.jsonl")).unwrap();
    crate::events::set_hot_path_thread(true);
    // must panic (debug assertion): cold-path log on the hot thread
    logger.log(1, "x", &"y");
}

#[test]
fn m4_hot_path_flag_is_thread_local_and_defaults_false() {
    assert!(!crate::events::is_hot_path_thread());
    crate::events::set_hot_path_thread(true);
    assert!(crate::events::is_hot_path_thread());
    let other = std::thread::spawn(crate::events::is_hot_path_thread).join().unwrap();
    assert!(!other, "flag must not leak to other threads");
    crate::events::set_hot_path_thread(false);
    assert!(!crate::events::is_hot_path_thread());
}

// ---------------------------------------------------------------- m5
#[test]
fn m5_funds_write_failure_is_counted_and_halts_gate_diag_failure_only_counted() {
    let env = TestGateEnv::new(100);
    let ev = env.gate.events_for_test().clone();
    // diag failure: counted, gate NOT halted
    ev.test_hooks().fail_writes.store(true, Ordering::SeqCst);
    ev.emit_diag(DiagEvent::new(1, "T", "m", 0));
    let t0 = std::time::Instant::now();
    while ev.diag_write_errors() == 0 && t0.elapsed() < Duration::from_secs(5) {
        std::thread::sleep(Duration::from_millis(5));
    }
    let diag_errs = ev.diag_write_errors();
    assert!(diag_errs >= 1, "diag failures counted: {}", diag_errs);
    assert_eq!(ev.funds_write_errors(), 0);
    assert!(!env.gate.is_halted(), "diag write failure must not halt");

    // funds failure: counted AND gate halts (is_halted and check_and_reserve both observe it)
    ev.emit_funds(FundsEvent::new_halted(1, 1, "X")).unwrap();
    let t0 = std::time::Instant::now();
    while ev.funds_write_errors() == 0 && t0.elapsed() < Duration::from_secs(5) {
        std::thread::sleep(Duration::from_millis(5));
    }
    assert!(ev.funds_write_errors() >= 1);
    assert!(ev.funds_write_failed());
    let m5_order = order(&env, "m5-ord", 100);
    let r = env.gate.check_and_reserve(&m5_order);
    assert_eq!(r.err().map(|r| r.reason), Some(RefusalReason::Halted));
    assert!(env.gate.is_halted());
    assert_eq!(env.gate.halt_reason().as_deref(), Some("FUNDS_EVENT_WRITE_FAILED"));
}

// ---------------------------------------------------------------- m6
#[test]
fn m6_flush_queue_waits_until_events_are_written_not_just_popped() {
    let sd = secure_dir();
    let path = sd.p.join("e.jsonl");
    let ev = EventsLogger::open_with_capacities(&path, 64, 64).unwrap();
    ev.test_hooks().write_delay_ms.store(10, Ordering::SeqCst); // slow writer (10 ms): pop != written
    const N: usize = 5; // 5 × 10 ms = 50 ms total, well within the 2 s flush_queue timeout
    for i in 0..N {
        ev.emit_funds(FundsEvent::new_halted(i as u64, i as u64, "F")).unwrap();
    }
    assert!(ev.flush_queue(), "flush must complete");
    let lines = std::fs::read_to_string(&path).unwrap().lines().count();
    assert_eq!(lines, N, "all {} events must be on disk when flush_queue returns (found {})", N, lines);
}

// ---------------------------------------------------------------- m7
#[test]
fn m7_funds_ring_full_is_deterministic_with_paused_writer() {
    let env_dir = secure_dir();
    let ev = Arc::new(EventsLogger::open_with_capacities(&env_dir.p.join("e.jsonl"), 2, 8).unwrap());
    ev.test_hooks().pause_writer.store(true, Ordering::SeqCst);
    std::thread::sleep(Duration::from_millis(20)); // writer observed the pause
    ev.emit_funds(FundsEvent::new_halted(1, 1, "A")).unwrap();
    ev.emit_funds(FundsEvent::new_halted(2, 2, "B")).unwrap();
    assert!(ev.emit_funds(FundsEvent::new_halted(3, 3, "C")).is_err(), "3rd must fail: ring cap 2, writer paused");
    ev.test_hooks().pause_writer.store(false, Ordering::SeqCst);
    assert!(ev.flush_queue());
}

#[test]
fn m7_gate_halts_funds_ring_full_deterministically() {
    let env = TestGateEnv::new(100);
    let sd = secure_dir();
    // Build a gate over a tiny, paused events logger.
    let ev = Arc::new(EventsLogger::open_with_capacities(&sd.p.join("e.jsonl"), 2, 8).unwrap());
    ev.test_hooks().pause_writer.store(true, Ordering::SeqCst);
    std::thread::sleep(Duration::from_millis(20));
    let gate = crate::gate::Gate::new(
        env.clock.clone(),
        crate::gate::GateConfig {
            mode: "live".to_string(),
            armed: true,
            cli_confirmed: true,
            max_quote_lag_blocks: 100,
            max_head_age_ms: 300,
            initial_nonce: 100,
            executor: "0x742A5a4734c8Fd002C7d0a4a6C868873cb34718D".to_string(),
            require_nonce_snapshot: false,
            nonce_ahead_grace_ns: 0,
            poller_stale_bound_ns: 0,
            poller_continuous_stale_halt_ns: 0,
        },
        crate::flock::StateFlock::acquire(&sd.p.join("st.json")),
        crate::kill_file::KillFileChecker::new(sd.p.join("LIVE_STOP")),
        Arc::new(PresendJournal::open_with_options(&sd.p.join("j.bin"), opts(64 * 1024)).unwrap()),
        ev.clone(),
        Arc::new(crate::tracker::OutcomeTracker::new()),
    );
    ev.emit_funds(FundsEvent::new_halted(1, 1, "A")).unwrap();
    ev.emit_funds(FundsEvent::new_halted(2, 2, "B")).unwrap();
    let _ = gate.check_and_reserve(&CheckOrder {
        order_id: "o".into(),
        quote_block: 1,
        head_block: 1,
        now_unix: 1.0,
        nonce: 100,
        worst_case_wei: 1,
    });
    assert!(gate.is_halted());
    assert_eq!(gate.halt_reason().as_deref(), Some("FUNDS_RING_FULL"));
    ev.test_hooks().pause_writer.store(false, Ordering::SeqCst);
}

#[test]
fn m7_diag_ring_drop_is_deterministic_with_paused_writer() {
    let sd = secure_dir();
    let ev = EventsLogger::open_with_capacities(&sd.p.join("e.jsonl"), 8, 4).unwrap();
    ev.test_hooks().pause_writer.store(true, Ordering::SeqCst);
    std::thread::sleep(Duration::from_millis(20));
    for i in 0..30u64 {
        ev.emit_diag(DiagEvent::new(i, "B", "m", i));
    }
    assert_eq!(ev.diag_dropped(), 26, "exactly 30 - capacity(4) drops expected");
    ev.test_hooks().pause_writer.store(false, Ordering::SeqCst);
}

// ---------------------------------------------------------------- m8
#[test]
fn m8_intent_persists_raw_tx_len_and_keccak() {
    let sd = secure_dir();
    let path = sd.p.join("j.bin");
    let j = PresendJournal::open_with_options(&path, opts(64 * 1024)).unwrap();
    let hash = [0xABu8; 32];
    j.append_intent_with_raw(&sent("raw-1", 1), 1234, hash).unwrap();
    j.append_intent(&sent("raw-2", 2)).unwrap(); // legacy caller: zeros
    let bytes = std::fs::read(&path).unwrap();
    let slot1 = &bytes[0..INTENT_V2_SLOT_SIZE];
    assert_eq!(u32::from_le_bytes(slot1[344..348].try_into().unwrap()), 1234);
    assert_eq!(&slot1[348..380], &hash);
    let slot2 = &bytes[INTENT_V2_SLOT_SIZE..2 * INTENT_V2_SLOT_SIZE];
    assert_eq!(u32::from_le_bytes(slot2[344..348].try_into().unwrap()), 0);
    assert_eq!(&slot2[348..380], &[0u8; 32]);
    // CRC still valid -> both recover
    assert_eq!(j.recover_open_orders().unwrap().len(), 2);
}

// ---------------------------------------------------------------- m9
#[test]
fn m9_sparse_journal_file_is_physically_zero_filled_on_open() {
    let sd = secure_dir();
    let path = sd.p.join("sparse.bin");
    const LEN: u64 = 1024 * 1024;
    {
        let f = std::fs::OpenOptions::new().read(true).write(true).create(true).truncate(true).mode(0o600).open(&path).unwrap();
        f.set_len(LEN).unwrap(); // hole, not allocated
        f.sync_all().unwrap();
    }
    let before = std::fs::metadata(&path).unwrap();
    let before_alloc = before.blocks() * 512;
    if before_alloc >= before.len() {
        // DEGENERATE: this filesystem does not create holes for set_len; cannot demonstrate the fix here.
        eprintln!("m9 DEGENERATE: fs not sparse (allocated={} >= len={}); assertion skipped", before_alloc, before.len());
        return;
    }
    // capacity <= existing length: the old code never touched such a file.
    let j = PresendJournal::open_with_options(&path, opts(64 * 1024)).unwrap();
    drop(j);
    let after = std::fs::metadata(&path).unwrap();
    assert_eq!(after.len(), LEN, "length unchanged");
    assert!(
        after.blocks() * 512 >= after.len(),
        "file must be fully allocated after open: allocated={} len={} (before: allocated={})",
        after.blocks() * 512,
        after.len(),
        before_alloc
    );
}

// ---------------------------------------------------------------- m10
#[test]
fn m10_records_stay_sector_aligned_after_odd_sized_outcomes() {
    let sd = secure_dir();
    let path = sd.p.join("j.bin");
    let j = PresendJournal::open_with_options(&path, opts(256 * 1024)).unwrap();
    let ids = ["a", "bb-odd-length-order-id", "c"];
    for (i, id) in ids.iter().enumerate() {
        j.append_intent(&sent(id, i as u64 + 1)).unwrap();
        // odd payload sizes (reason strings of differing length)
        j.append_aborted(id, &"r".repeat(7 + i * 13)).unwrap();
    }
    j.append_intent(&sent("final", 99)).unwrap();
    drop(j);

    let bytes = std::fs::read(&path).unwrap();
    // every v2 intent record header (MAGIC, ver 2, type 1) must start on a 512-byte boundary
    let mut n_intents = 0;
    for off in 0..bytes.len().saturating_sub(6) {
        if &bytes[off..off + 4] == b"RHPJ" && bytes[off + 4] == 2 && bytes[off + 5] == 1 {
            n_intents += 1;
            assert_eq!(off % 512, 0, "intent at offset {} is not 512-aligned", off);
        }
    }
    assert_eq!(n_intents, 4, "expected 4 intents");
    // recovery across pads is still exact: only "final" is open (the first three were aborted)
    let j2 = PresendJournal::open_with_options(&path, opts(256 * 1024)).unwrap();
    let open = j2.recover_open_orders().unwrap();
    assert_eq!(open.len(), 1);
    assert_eq!(open[0].order_id, "final");
    // and the journal remains appendable afterwards
    j2.append_outcome("final", OutcomeResult::Success.as_str(), 1).unwrap();
    assert!(j2.recover_open_orders().unwrap().is_empty());
}
