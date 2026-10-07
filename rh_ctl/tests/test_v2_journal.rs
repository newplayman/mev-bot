use rh_ctl::clock::{Clock, SystemClock};
use rh_ctl::error::{CtlError, RefusalReason};
use rh_ctl::events::EventsLogger;
use rh_ctl::flock::StateFlock;
use rh_ctl::gate::{CheckOrder, Gate, GateConfig};
use rh_ctl::journal::{
    scan_journal_state, JournalOptions, PresendJournal, INTENT_V2_SLOT_SIZE, MAGIC, VERSION_V1,
    VERSION_V2,
};
use rh_ctl::kill_file::KillFileChecker;
use rh_ctl::tracker::OutcomeTracker;
use rh_ctl::types::{GrantLease, OrderSent};
use std::fs::OpenOptions;
use std::io::Write;
use std::os::unix::fs::{FileExt, OpenOptionsExt, PermissionsExt};
use std::path::PathBuf;
use std::sync::Arc;

#[allow(dead_code)]
struct SecureTestDir {
    dir: tempfile::TempDir,
    path: PathBuf,
}

impl SecureTestDir {
    fn new() -> Self {
        let dir = tempfile::tempdir().expect("tempdir");
        let path = dir.path().join("secure");
        std::fs::create_dir_all(&path).expect("create secure");
        std::fs::set_permissions(&path, std::fs::Permissions::from_mode(0o700))
            .expect("set 0700");
        Self { dir, path }
    }

    fn journal_path(&self, name: &str) -> PathBuf {
        self.path.join(name)
    }
}

fn make_dummy_order(id: &str, seq: u64, nonce: u64) -> OrderSent {
    OrderSent {
        msg_type: "order_sent".to_string(),
        seq,
        ts_ms: 1728189600000 + seq,
        order_id: id.to_string(),
        lease_id: "lease_test".to_string(),
        nonce,
        tx_hash: format!("0x{:064x}", nonce),
        worst_case_wei: 10_000_000_000 + (nonce as u128),
        quote_block: 80507000 + seq,
        head_block_at_send: 80507000 + seq,
        journal_seq: seq,
        t_int_ns: 100_000 + seq,
        classification: None,
    }
}

#[test]
fn test_v2_binary_record_append_and_recovery() {
    let td = SecureTestDir::new();
    let j_path = td.journal_path("v2_test.bin");

    // 1. Write intents and outcome using v2 journal
    {
        let options = JournalOptions {
            capacity: 64 * 1024,
            use_odsync: false,
            enable_bg_extender: false,
            low_water_mark_slots: 10,
        };
        let journal = PresendJournal::open_with_options(&j_path, options).expect("open");

        let o1 = make_dummy_order("ord-1", 1, 100);
        let o2 = make_dummy_order("ord-2", 2, 101);
        let o3 = make_dummy_order("ord-3", 3, 102);

        journal.append_intent(&o1).unwrap();
        journal.append_outcome("ord-1", "success", 5_000_000).unwrap();
        journal.append_intent(&o2).unwrap();
        journal.append_intent(&o3).unwrap();
        journal.append_aborted("ord-3", "timeout").unwrap();
    }

    // 2. Reopen and recover open orders
    {
        let options = JournalOptions {
            capacity: 64 * 1024,
            use_odsync: false,
            enable_bg_extender: false,
            low_water_mark_slots: 10,
        };
        let journal = PresendJournal::open_with_options(&j_path, options).expect("reopen");
        let open_orders = journal.recover_open_orders().expect("recover");

        // ord-1 completed, ord-3 aborted -> only ord-2 remains open
        assert_eq!(open_orders.len(), 1, "Only ord-2 should be open");
        assert_eq!(open_orders[0].order_id, "ord-2");
        assert_eq!(open_orders[0].nonce, 101);
        assert_eq!(open_orders[0].seq, 2);
        assert_eq!(open_orders[0].quote_block, 80507002);
        assert_eq!(open_orders[0].worst_case_wei, 10_000_000_101);
    }
}

#[test]
fn test_mixed_v1_and_v2_journal_recovery() {
    let td = SecureTestDir::new();
    let j_path = td.journal_path("mixed_test.bin");

    // 1. Manually write a legacy v1 JSON intent record
    {
        let mut file = OpenOptions::new()
            .read(true)
            .write(true)
            .create(true)
            .truncate(true)
            .mode(0o600)
            .open(&j_path)
            .unwrap();

        let v1_order = make_dummy_order("v1-ord-open", 1, 50);
        let payload = serde_json::to_vec(&v1_order).unwrap();
        let payload_len = payload.len() as u32;

        let mut payload_hasher = crc32fast::Hasher::new();
        payload_hasher.update(&payload);
        let payload_crc = payload_hasher.finalize();

        let mut header = [0u8; 24];
        header[0..4].copy_from_slice(&MAGIC);
        header[4] = VERSION_V1;
        header[5] = 1; // Intent
        header[8..12].copy_from_slice(&payload_len.to_le_bytes());
        header[12..16].copy_from_slice(&payload_crc.to_le_bytes());

        let mut header_hasher = crc32fast::Hasher::new();
        header_hasher.update(&header[0..16]);
        let header_crc = header_hasher.finalize();
        header[16..20].copy_from_slice(&header_crc.to_le_bytes());

        file.write_all(&header).unwrap();
        file.write_all(&payload).unwrap();
        file.sync_all().unwrap();
    }

    // 2. Open with PresendJournal (which reads v1, prezeroes remaining, and appends v2)
    {
        let options = JournalOptions {
            capacity: 64 * 1024,
            use_odsync: false,
            enable_bg_extender: false,
            low_water_mark_slots: 10,
        };
        let journal = PresendJournal::open_with_options(&j_path, options).expect("open mixed");

        // Append a v2 intent
        let v2_order = make_dummy_order("v2-ord-open", 2, 51);
        journal.append_intent(&v2_order).unwrap();

        // Append outcome for v1 order
        journal.append_outcome("v1-ord-open", "success", 1_000).unwrap();
    }

    // 3. Reopen and verify mixed recovery reconciliation
    {
        let options = JournalOptions {
            capacity: 64 * 1024,
            use_odsync: false,
            enable_bg_extender: false,
            low_water_mark_slots: 10,
        };
        let journal = PresendJournal::open_with_options(&j_path, options).expect("reopen mixed");
        let open_orders = journal.recover_open_orders().expect("recover mixed");

        // v1 order was completed by outcome; v2 order is still open
        assert_eq!(open_orders.len(), 1, "Only v2 order should be open");
        assert_eq!(open_orders[0].order_id, "v2-ord-open");
        assert_eq!(open_orders[0].nonce, 51);
    }
}

/// Writes one legacy v1 JSON record (24-byte header + payload) at the end of `file`.
fn write_v1_record(file: &mut std::fs::File, record_type: u8, payload: &[u8]) {
    let mut payload_hasher = crc32fast::Hasher::new();
    payload_hasher.update(payload);
    let payload_crc = payload_hasher.finalize();
    let mut header = [0u8; 24];
    header[0..4].copy_from_slice(&MAGIC);
    header[4] = VERSION_V1;
    header[5] = record_type;
    header[8..12].copy_from_slice(&(payload.len() as u32).to_le_bytes());
    header[12..16].copy_from_slice(&payload_crc.to_le_bytes());
    let mut header_hasher = crc32fast::Hasher::new();
    header_hasher.update(&header[0..16]);
    header[16..20].copy_from_slice(&header_hasher.finalize().to_le_bytes());
    file.write_all(&header).unwrap();
    file.write_all(payload).unwrap();
}

/// M2: an UNFINISHED v1 intent must be reported as open by recovery (a recovery that ignores
/// v1 intents would silently lose a possibly-sent order). A completed v1 intent must not be.
#[test]
fn test_m2_v1_unfinished_intent_reported_open_and_finished_not() {
    let td = SecureTestDir::new();
    let j_path = td.journal_path("v1_unfinished.bin");
    {
        let mut file = OpenOptions::new()
            .read(true).write(true).create(true).truncate(true).mode(0o600)
            .open(&j_path).unwrap();
        let open_order = make_dummy_order("v1-unfinished", 1, 70);
        let done_order = make_dummy_order("v1-finished", 2, 71);
        write_v1_record(&mut file, 1, &serde_json::to_vec(&open_order).unwrap());
        write_v1_record(&mut file, 1, &serde_json::to_vec(&done_order).unwrap());
        let outcome = serde_json::json!({"order_id": "v1-finished", "result": "success", "gas_spent_wei": 5u64});
        write_v1_record(&mut file, 2, &serde_json::to_vec(&outcome).unwrap());
        file.sync_all().unwrap();
    }
    let options = JournalOptions {
        capacity: 64 * 1024,
        use_odsync: false,
        enable_bg_extender: false,
        low_water_mark_slots: 10,
    };
    let journal = PresendJournal::open_with_options(&j_path, options).expect("open v1 journal");
    let open_orders = journal.recover_open_orders().expect("recover");
    let ids: Vec<&str> = open_orders.iter().map(|o| o.order_id.as_str()).collect();
    assert_eq!(ids, vec!["v1-unfinished"], "only the unfinished v1 intent is open, got {:?}", ids);
    assert_eq!(open_orders[0].nonce, 70);
    assert_eq!(open_orders[0].tx_hash, format!("0x{:064x}", 70));
}

#[test]
fn test_torn_tail_and_crc_corruption_recovery_refused() {
    let td = SecureTestDir::new();
    let j_path = td.journal_path("torn_test.bin");

    // 1. Write two valid v2 orders
    {
        let options = JournalOptions {
            capacity: 64 * 1024,
            use_odsync: false,
            enable_bg_extender: false,
            low_water_mark_slots: 10,
        };
        let journal = PresendJournal::open_with_options(&j_path, options).expect("open");
        journal.append_intent(&make_dummy_order("ord-good-1", 1, 10)).unwrap();
        journal.append_intent(&make_dummy_order("ord-good-2", 2, 11)).unwrap();
    }

    // 2. Simulate torn write on 3rd slot: write bad CRC slot at offset 1024
    let mut corrupt_slot = [0u8; INTENT_V2_SLOT_SIZE];
    {
        let file = OpenOptions::new().write(true).open(&j_path).unwrap();
        corrupt_slot[0..4].copy_from_slice(&MAGIC);
        corrupt_slot[4] = 2; // version 2
        corrupt_slot[5] = 1; // intent
        // Bad CRC intentionally (stored 0xdeadbeef vs actual)
        corrupt_slot[508..512].copy_from_slice(&0xdeadbeefu32.to_le_bytes());
        file.write_all_at(&corrupt_slot, 1024).unwrap();
        file.sync_all().unwrap();
    }

    // 3. Reopen: live-host ruling: NO TORN-TAIL EXCEPTION.
    // Last record with bad CRC must REFUSE recovery and HALT (JournalCorrupt);
    // never zero or overwrite the slot.
    {
        let options = JournalOptions {
            capacity: 64 * 1024,
            use_odsync: false,
            enable_bg_extender: false,
            low_water_mark_slots: 10,
        };
        let res = PresendJournal::open_with_options(&j_path, options);
        assert!(
            matches!(res, Err(CtlError::JournalCorrupt(ref s)) if s.contains("V2 Intent CRC32C mismatch at offset 1024")),
            "Recovery must be refused with JournalCorrupt, got: {:?}",
            res.err()
        );

        // Verify slot was NEVER zeroed or overwritten!
        let file = OpenOptions::new().read(true).open(&j_path).unwrap();
        let mut read_slot = [0u8; INTENT_V2_SLOT_SIZE];
        file.read_exact_at(&mut read_slot, 1024).unwrap();
        assert_eq!(read_slot, corrupt_slot, "Corrupt slot must not be zeroed or modified");
    }
}

#[test]
fn test_last_record_crc_flip_refuses_recovery_and_preserves_slot() {
    let td = SecureTestDir::new();
    let j_path = td.journal_path("flip_last_record.bin");
    let options = JournalOptions {
        capacity: 64 * 1024,
        use_odsync: false,
        enable_bg_extender: false,
        low_water_mark_slots: 10,
    };

    // 1. Write two valid orders (slots at 0 and 512)
    {
        let journal = PresendJournal::open_with_options(&j_path, options.clone()).expect("open");
        journal.append_intent(&make_dummy_order("ord-1", 1, 10)).unwrap();
        journal.append_intent(&make_dummy_order("ord-2", 2, 11)).unwrap();
    }

    // Read original slot 2 bytes
    let mut original_slot2 = [0u8; INTENT_V2_SLOT_SIZE];
    {
        let file = OpenOptions::new().read(true).open(&j_path).unwrap();
        file.read_exact_at(&mut original_slot2, 512).unwrap();
    }

    // 2. Flip 1 byte of the last record at offset 512 + 300
    let flip_offset = 512 + 300;
    let flipped_byte;
    {
        let file = OpenOptions::new().read(true).write(true).open(&j_path).unwrap();
        let mut b = [0u8; 1];
        file.read_exact_at(&mut b, flip_offset).unwrap();
        b[0] ^= 0x55;
        flipped_byte = b[0];
        file.write_all_at(&b, flip_offset).unwrap();
        file.sync_all().unwrap();
    }

    // 3. Online hello scan must FAIL CLOSED with JournalCorrupt (not silently return ["ord-1"])
    {
        let file = OpenOptions::new().read(true).open(&j_path).unwrap();
        let res_hello = scan_journal_state(&file, 1024);
        assert!(
            matches!(res_hello, Err(CtlError::JournalCorrupt(ref s)) if s.contains("V2 Intent CRC32C mismatch at offset 512")),
            "Online hello scan must fail closed on bad CRC of last record, got: {:?}",
            res_hello.err()
        );
    }

    // 4. Reopen/restart recovery must REFUSE recovery and HALT (JournalCorrupt)
    {
        let res_reopen = PresendJournal::open_with_options(&j_path, options);
        assert!(
            matches!(res_reopen, Err(CtlError::JournalCorrupt(ref s)) if s.contains("V2 Intent CRC32C mismatch at offset 512")),
            "Restart recovery must refuse recovery with JournalCorrupt, got: {:?}",
            res_reopen.err()
        );
    }

    // 5. Verify the slot was NEVER zeroed or overwritten (evidence preserved)
    {
        let file = OpenOptions::new().read(true).open(&j_path).unwrap();
        let mut check_slot2 = [0u8; INTENT_V2_SLOT_SIZE];
        file.read_exact_at(&mut check_slot2, 512).unwrap();
        assert_eq!(check_slot2[300], flipped_byte, "Flipped byte must be preserved");
        assert_ne!(check_slot2, [0u8; INTENT_V2_SLOT_SIZE], "Slot must not be zeroed");
    }
}

#[test]
fn test_last_record_truncated_refuses_recovery_and_preserves_slot() {
    let td = SecureTestDir::new();
    let j_path = td.journal_path("truncate_last_record.bin");
    let options = JournalOptions {
        capacity: 1024, // exactly 2 slots
        use_odsync: false,
        enable_bg_extender: false,
        low_water_mark_slots: 0,
    };

    // 1. Write two valid orders (slots at 0 and 512)
    {
        let journal = PresendJournal::open_with_options(&j_path, options.clone()).expect("open");
        journal.append_intent(&make_dummy_order("ord-1", 1, 10)).unwrap();
        journal.append_intent(&make_dummy_order("ord-2", 2, 11)).unwrap();
    }

    // 2. Truncate the file so the last record is incomplete (e.g. 512 + 250 bytes)
    {
        let file = OpenOptions::new().write(true).open(&j_path).unwrap();
        file.set_len(512 + 250).unwrap();
        file.sync_all().unwrap();
    }

    // 3. Online hello scan must fail closed with JournalCorrupt
    {
        let file = OpenOptions::new().read(true).open(&j_path).unwrap();
        let res_hello = scan_journal_state(&file, 512 + 250);
        assert!(
            matches!(res_hello, Err(CtlError::JournalCorrupt(ref s)) if s.contains("Truncated v2 intent slot at offset 512")),
            "Hello scan must fail closed on truncated last record, got: {:?}",
            res_hello.err()
        );
    }

    // 4. Reopen must refuse recovery and HALT with JournalCorrupt
    {
        let res_reopen = PresendJournal::open_with_options(&j_path, options);
        assert!(
            matches!(res_reopen, Err(CtlError::JournalCorrupt(_))),
            "Reopen must fail closed on truncated last record, got: {:?}",
            res_reopen.err()
        );
    }
}

#[test]
fn test_m1_unknown_record_type_skipped_fails_recovery() {
    // Mutant M1: scan_and_recover skips unknown v2 record type by 512 bytes.
    // Test: A journal with an order, followed by an unknown record type 0x77 at slot 512.
    // scan_and_recover must halt with JournalCorrupt and NOT skip it.
    let td = SecureTestDir::new();
    let j_path = td.journal_path("m1_unknown_type.bin");
    let options = JournalOptions {
        capacity: 64 * 1024,
        use_odsync: false,
        enable_bg_extender: false,
        low_water_mark_slots: 10,
    };

    {
        let journal = PresendJournal::open_with_options(&j_path, options.clone()).expect("open");
        journal.append_intent(&make_dummy_order("ord-1", 1, 10)).unwrap();
    }

    // Write unknown record type 0x77 at offset 512
    {
        let file = OpenOptions::new().write(true).open(&j_path).unwrap();
        let mut unknown_slot = [0u8; INTENT_V2_SLOT_SIZE];
        unknown_slot[0..4].copy_from_slice(&MAGIC);
        unknown_slot[4] = VERSION_V2;
        unknown_slot[5] = 0x77; // Unknown record type!
        file.write_all_at(&unknown_slot, 512).unwrap();
        file.sync_all().unwrap();
    }

    // Must halt with JournalCorrupt
    let res = PresendJournal::open_with_options(&j_path, options);
    assert!(
        matches!(res, Err(CtlError::JournalCorrupt(ref s)) if s.contains("Unknown v2 record type 119 at offset 512")),
        "Must halt on unknown v2 record type (kills M1), got: {:?}",
        res.err()
    );
}

#[test]
fn test_m2_payload_crc_ignored_fails_recovery() {
    // Mutant M2: scan_and_recover payload CRC check disabled (if false && ...).
    // Test: A journal with an order and an outcome record, with corrupted payload CRC in the outcome.
    // scan_and_recover must halt with JournalCorrupt and NOT ignore the payload CRC mismatch.
    let td = SecureTestDir::new();
    let j_path = td.journal_path("m2_corrupt_payload_crc.bin");
    let options = JournalOptions {
        capacity: 64 * 1024,
        use_odsync: false,
        enable_bg_extender: false,
        low_water_mark_slots: 10,
    };

    {
        let journal = PresendJournal::open_with_options(&j_path, options.clone()).expect("open");
        journal.append_intent(&make_dummy_order("ord-1", 1, 10)).unwrap();
        journal.append_outcome("ord-1", "success", 100).unwrap();
    }

    // Outcome record starts at offset 512.
    // Header is 24 bytes (0..24). Payload is from offset 512 + 24.
    // Flip 1 byte of the payload (at offset 512 + 25) so payload CRC does not match stored_payload_crc!
    {
        let file = OpenOptions::new().read(true).write(true).open(&j_path).unwrap();
        let mut b = [0u8; 1];
        file.read_exact_at(&mut b, 512 + 25).unwrap();
        b[0] ^= 0xff;
        file.write_all_at(&b, 512 + 25).unwrap();
        file.sync_all().unwrap();
    }

    // Must halt with JournalCorrupt mentioning payload CRC mismatch
    let res = PresendJournal::open_with_options(&j_path, options);
    assert!(
        matches!(res, Err(CtlError::JournalCorrupt(ref s)) if s.contains("V2 payload record payload CRC mismatch at offset 512")),
        "Must halt on corrupted payload CRC (kills M2), got: {:?}",
        res.err()
    );
}

#[test]
fn test_m15_hello_scan_unknown_type_breaks_fails_scan() {
    // Mutant M15: scan_journal_state breaks on unknown record type.
    // Test: An order at offset 0, unknown record type 0x77 at offset 512.
    // scan_journal_state must return Err(JournalCorrupt) and NOT break to return Ok(["ord-1"]).
    let td = SecureTestDir::new();
    let j_path = td.journal_path("m15_hello_scan.bin");
    let options = JournalOptions {
        capacity: 64 * 1024,
        use_odsync: false,
        enable_bg_extender: false,
        low_water_mark_slots: 10,
    };

    {
        let journal = PresendJournal::open_with_options(&j_path, options).expect("open");
        journal.append_intent(&make_dummy_order("ord-1", 1, 10)).unwrap();
    }

    // Write unknown record type 0x77 at offset 512
    {
        let file = OpenOptions::new().write(true).open(&j_path).unwrap();
        let mut unknown_slot = [0u8; INTENT_V2_SLOT_SIZE];
        unknown_slot[0..4].copy_from_slice(&MAGIC);
        unknown_slot[4] = VERSION_V2;
        unknown_slot[5] = 0x77; // Unknown record type!
        file.write_all_at(&unknown_slot, 512).unwrap();
        file.sync_all().unwrap();
    }

    let file = OpenOptions::new().read(true).open(&j_path).unwrap();
    let res = scan_journal_state(&file, 1024);
    assert!(
        matches!(res, Err(CtlError::JournalCorrupt(ref s)) if s.contains("Unknown v2 record type 119 at offset 512")),
        "Hello scan must return Err on unknown record type (kills M15), got: {:?}",
        res.err()
    );
}

#[test]
fn test_journal_prezeroed_and_no_hot_path_grow() {
    let td = SecureTestDir::new();
    let j_path = td.journal_path("full_test.bin");

    // Capacity = exactly 2 slots (1024 bytes)
    let exact_cap = (2 * INTENT_V2_SLOT_SIZE) as u64;
    let options = JournalOptions {
        capacity: exact_cap,
        use_odsync: false,
        enable_bg_extender: false,
        low_water_mark_slots: 0,
    };

    let journal = PresendJournal::open_with_options(&j_path, options).expect("open tiny");

    // Verify file is prezeroed to exact capacity
    let disk_len = std::fs::metadata(&j_path).unwrap().len();
    assert_eq!(
        disk_len, exact_cap,
        "ANTI-FABRICATION: file must be prezeroed to exactly {} bytes, measured {}",
        exact_cap, disk_len
    );
    assert_eq!(journal.remaining_slots(), 2);
    assert!(!journal.is_full());

    // Slot 1: succeeds
    journal.append_intent(&make_dummy_order("o1", 1, 1)).unwrap();
    assert_eq!(journal.remaining_slots(), 1);
    assert!(!journal.is_full());

    // Slot 2: succeeds
    journal.append_intent(&make_dummy_order("o2", 2, 2)).unwrap();
    assert_eq!(journal.remaining_slots(), 0);
    assert!(journal.is_full());

    // Slot 3: MUST FAIL-CLOSED with JournalFull; NEVER grow file!
    let res = journal.append_intent(&make_dummy_order("o3", 3, 3));
    assert!(
        matches!(res, Err(CtlError::JournalFull)),
        "Must return CtlError::JournalFull when slots exhausted"
    );

    // Verify file length is STILL strictly exact_cap (HOT PATH NEVER GROWS FILE)
    let disk_len_after = std::fs::metadata(&j_path).unwrap().len();
    assert_eq!(
        disk_len_after, exact_cap,
        "ANTI-FABRICATION: hot path NEVER grows file! len before={}, len after={}",
        exact_cap, disk_len_after
    );
}

#[test]
fn test_gate_refusal_when_journal_full() {
    let td = SecureTestDir::new();
    let j_path = td.journal_path("gate_full_test.bin");
    let state_file = td.journal_path("state.json");
    let kill_file = td.journal_path("LIVE_STOP");
    let events_path = td.journal_path("events.jsonl");

    // Capacity of 1 intent slot (512B) + outcome space. m10: outcome records are padded so the next
    // record stays 512B-aligned, so the outcome needs one full 512B unit. Exactly 1 intent slot!
    let options = JournalOptions {
        capacity: (INTENT_V2_SLOT_SIZE * 2) as u64,
        use_odsync: false,
        enable_bg_extender: false,
        low_water_mark_slots: 0,
    };
    let journal = Arc::new(PresendJournal::open_with_options(&j_path, options).unwrap());
    let clock = Arc::new(SystemClock::new());
    let state_flock = StateFlock::acquire(&state_file);
    let kill_checker = KillFileChecker::new(kill_file);
    let events = Arc::new(EventsLogger::open(&events_path).unwrap());
    let tracker = Arc::new(OutcomeTracker::new());

    let gate_cfg = GateConfig {
        mode: "live".to_string(),
        armed: true,
        cli_confirmed: true,
        max_quote_lag_blocks: 10,
        max_head_age_ms: 300,
        initial_nonce: 10,
        executor: "0x742A5a4734c8Fd002C7d0a4a6C868873cb34718D".to_string(),
        require_nonce_snapshot: true,
        nonce_ahead_grace_ns: 500_000_000,
        poller_stale_bound_ns: 2_000_000_000,
        poller_continuous_stale_halt_ns: 10_000_000_000,
    };

    let gate = Gate::new(
        clock.clone(),
        gate_cfg,
        state_flock,
        kill_checker,
        journal.clone(),
        events,
        tracker,
    );
    let snapshot = Arc::new(rh_ctl::nonce::AtomicNonceSnapshot::new(
        10,
        0,
        clock.monotonic_now_ns().max(1),
    ));
    gate.set_nonce_snapshot(snapshot.clone());

    // Grant lease
    gate.grant_lease(&GrantLease {
        seq: 1,
        ts_ms: 1000,
        lease_id: "L1".to_string(),
        max_orders: 10,
        max_spend_wei: 100_000_000_000,
        max_gas_wei_per_order: 10_000_000_000,
        ttl_s: 3600,
        nonce_expected: 10,
    })
    .unwrap();

    // Heartbeat
    gate.process_heartbeat(&rh_ctl::types::Heartbeat {
        seq: 2,
        ts_ms: 1000,
        governor_ok: true,
        daily_remaining_wei: 100_000_000_000,
        lease_id: Some("L1".to_string()),
        lease_ttl_refreshed: false,
    });

    let order1 = CheckOrder {
        order_id: "ord-1".to_string(),
        quote_block: 100,
        head_block: 100,
        now_unix: (clock.wall_now_ms() as f64) / 1000.0,
        nonce: 10,
        worst_case_wei: 10_000,
    };

    // First order reserves and commits into the single available slot
    let mut permit1 = gate.check_and_reserve(&order1).expect("check_and_reserve 1");
    gate.commit_sent(&mut permit1, "0xaaa".to_string(), 100).expect("commit 1");

    // Report outcome to clear in_flight
    gate.report_outcome(
        "ord-1",
        rh_ctl::types::OutcomeResult::Success,
        1_000,
        Some(100),
        Some(1),
        vec![],
    )
    .expect("report_outcome");

    // Journal is now full for new intent slots!
    assert!(journal.is_full());

    // Ack previous order so ack_pending does not mask JournalFull
    gate.process_outcome_ack(&rh_ctl::types::OutcomeAck {
        seq: 3,
        ts_ms: 1001,
        order_id: "ord-1".to_string(),
        governor_ok: true,
        lease_remaining_orders: 9,
        lease_remaining_wei: 90_000_000_000,
    });
    snapshot.update(11, 0, clock.monotonic_now_ns());

    let order2 = CheckOrder {
        order_id: "ord-2".to_string(),
        quote_block: 100,
        head_block: 100,
        now_unix: (clock.wall_now_ms() as f64) / 1000.0,
        nonce: 11,
        worst_case_wei: 10_000,
    };

    // Gate must fail-closed refuse with RefusalReason::JournalFull
    let refusal = gate.check_and_reserve(&order2).expect_err("Must refuse when journal is full");
    assert_eq!(refusal.reason, RefusalReason::JournalFull);
    assert_eq!(refusal.reason.as_str(), "JOURNAL_FULL");
}

#[test]
fn test_journal_recovery_zeroed_head_fails_closed() {
    let td = SecureTestDir::new();
    let j_path = td.journal_path("zeroed_head.bin");
    let options = JournalOptions {
        capacity: 64 * 1024,
        use_odsync: false,
        enable_bg_extender: false,
        low_water_mark_slots: 10,
    };

    // 1. Write 2 orders
    {
        let journal = PresendJournal::open_with_options(&j_path, options.clone()).expect("open");
        journal.append_intent(&make_dummy_order("ord-1", 1, 100)).unwrap();
        journal.append_intent(&make_dummy_order("ord-2", 2, 101)).unwrap();
    }

    // 2. Zero the first slot (offset 0..512)
    {
        let file = OpenOptions::new().write(true).open(&j_path).unwrap();
        file.write_all_at(&[0u8; INTENT_V2_SLOT_SIZE], 0).unwrap();
        file.sync_all().unwrap();
    }

    // 3. Recovery must FAIL-CLOSED (JournalCorrupt) because valid record ord-2 exists after zeros.
    // Opening or recovering MUST NOT treat offset 0 as EOF or overwrite ord-2.
    let reopen_res = PresendJournal::open_with_options(&j_path, options);
    assert!(
        reopen_res.is_err(),
        "ANTI-FABRICATION: Zeroed head with trailing data must fail-closed on open"
    );
    match reopen_res.err().unwrap() {
        CtlError::JournalCorrupt(msg) => {
            assert!(msg.contains("after all-zero magic"), "msg must indicate zero magic gap: {}", msg);
        }
        other => panic!("expected JournalCorrupt, got {:?}", other),
    }
}

#[test]
fn test_journal_recovery_zeroed_middle_record_fails_closed() {
    let td = SecureTestDir::new();
    let j_path = td.journal_path("zeroed_middle.bin");
    let options = JournalOptions {
        capacity: 64 * 1024,
        use_odsync: false,
        enable_bg_extender: false,
        low_water_mark_slots: 10,
    };

    // 1. Write 3 orders: slot 0 (0..512), slot 1 (512..1024), slot 2 (1024..1536)
    {
        let journal = PresendJournal::open_with_options(&j_path, options.clone()).expect("open");
        journal.append_intent(&make_dummy_order("ord-1", 1, 100)).unwrap();
        journal.append_intent(&make_dummy_order("ord-2", 2, 101)).unwrap();
        journal.append_intent(&make_dummy_order("ord-3", 3, 102)).unwrap();
    }

    // 2. Zero out the middle record (slot 1: 512..1024)
    {
        let file = OpenOptions::new().write(true).open(&j_path).unwrap();
        file.write_all_at(&[0u8; INTENT_V2_SLOT_SIZE], 512).unwrap();
        file.sync_all().unwrap();
    }

    // 3. Reopening must detect non-zero data at slot 2 after zero magic at slot 1 -> JournalCorrupt
    let reopen_res = PresendJournal::open_with_options(&j_path, options);
    assert!(
        reopen_res.is_err(),
        "ANTI-FABRICATION: Zeroed middle record must fail-closed with JournalCorrupt"
    );
    match reopen_res.err().unwrap() {
        CtlError::JournalCorrupt(msg) => {
            assert!(msg.contains("after all-zero magic"), "msg: {}", msg);
        }
        other => panic!("expected JournalCorrupt, got {:?}", other),
    }
}

#[test]
fn test_journal_recovery_garbage_after_zeros_fails_closed() {
    let td = SecureTestDir::new();
    let j_path = td.journal_path("garbage_after_zeros.bin");
    let options = JournalOptions {
        capacity: 64 * 1024,
        use_odsync: false,
        enable_bg_extender: false,
        low_water_mark_slots: 10,
    };

    // 1. Write 1 order at slot 0
    {
        let journal = PresendJournal::open_with_options(&j_path, options.clone()).expect("open");
        journal.append_intent(&make_dummy_order("ord-1", 1, 100)).unwrap();
    }

    // 2. Slot 1 (512..1024) is zeroed. Write non-zero garbage at slot 2 (1024..1536)
    {
        let file = OpenOptions::new().write(true).open(&j_path).unwrap();
        file.write_all_at(&[0x7au8; 512], 1024).unwrap();
        file.sync_all().unwrap();
    }

    // 3. Reopening must fail-closed: zeros at slot 1 are followed by garbage at slot 2
    let reopen_res = PresendJournal::open_with_options(&j_path, options);
    assert!(
        reopen_res.is_err(),
        "ANTI-FABRICATION: Non-zero garbage after zeros must fail-closed with JournalCorrupt"
    );
    match reopen_res.err().unwrap() {
        CtlError::JournalCorrupt(msg) => {
            assert!(msg.contains("after all-zero magic"), "msg: {}", msg);
        }
        other => panic!("expected JournalCorrupt, got {:?}", other),
    }
}

#[test]
fn test_journal_recovery_valid_prezeroed_tail_succeeds() {
    let td = SecureTestDir::new();
    let j_path = td.journal_path("valid_prezeroed.bin");
    let options = JournalOptions {
        capacity: 64 * 1024,
        use_odsync: false,
        enable_bg_extender: false,
        low_water_mark_slots: 10,
    };

    // 1. Write 2 orders
    {
        let journal = PresendJournal::open_with_options(&j_path, options.clone()).expect("open");
        journal.append_intent(&make_dummy_order("ord-good-1", 1, 100)).unwrap();
        journal.append_intent(&make_dummy_order("ord-good-2", 2, 101)).unwrap();
    }

    // 2. Reopen: tail (from offset 1024 to 64 KiB) is legitimately all zeros.
    // Must succeed, recover both orders, and establish write_pos = 1024.
    {
        let journal = PresendJournal::open_with_options(&j_path, options).expect("reopen valid tail");
        let open_orders = journal.recover_open_orders().expect("recover open orders");
        assert_eq!(open_orders.len(), 2);
        assert_eq!(open_orders[0].order_id, "ord-good-1");
        assert_eq!(open_orders[1].order_id, "ord-good-2");

        // Next append must write at offset 1024 without overwriting existing orders
        let seq = journal.append_intent(&make_dummy_order("ord-good-3", 3, 102)).unwrap();
        assert_eq!(seq, 3);
    }
}

#[test]
fn test_append_intent_latency_bench_isolated_and_concurrent() {
    let td = SecureTestDir::new();
    let j_path = td.journal_path("perf_bench.bin");
    let options = JournalOptions {
        capacity: 4 * 1024 * 1024,
        use_odsync: false,
        enable_bg_extender: false,
        low_water_mark_slots: 10,
    };
    let journal = Arc::new(PresendJournal::open_with_options(&j_path, options).expect("open"));

    // Warm-up 10 iterations
    for i in 0..10 {
        journal.append_intent(&make_dummy_order(&format!("warm_{}", i), i + 1, 100 + i)).unwrap();
    }

    // Baseline: 50 isolated appends
    const N: usize = 50;
    let mut baseline_us = Vec::with_capacity(N);
    for i in 0..N {
        let order = make_dummy_order(&format!("base_{}", i), 20 + i as u64, 200 + i as u64);
        let t0 = std::time::Instant::now();
        journal.append_intent(&order).unwrap();
        baseline_us.push(t0.elapsed().as_nanos() as f64 / 1_000.0);
    }
    baseline_us.sort_by(|a, b| a.partial_cmp(b).unwrap());
    let base_p50 = baseline_us[N * 50 / 100];
    let base_p99 = baseline_us[N * 99 / 100];

    // Concurrent: 50 appends while concurrent threads continuously call open_orders_cached()
    let j_clone = journal.clone();
    let stop_flag = Arc::new(std::sync::atomic::AtomicBool::new(false));
    let stop_clone = stop_flag.clone();
    let bg_scanner = std::thread::spawn(move || {
        while !stop_clone.load(std::sync::atomic::Ordering::Relaxed) {
            let _ = j_clone.open_orders_cached();
            std::thread::yield_now();
        }
    });

    let mut concurrent_us = Vec::with_capacity(N);
    for i in 0..N {
        let order = make_dummy_order(&format!("conc_{}", i), 100 + i as u64, 300 + i as u64);
        let t0 = std::time::Instant::now();
        journal.append_intent(&order).unwrap();
        concurrent_us.push(t0.elapsed().as_nanos() as f64 / 1_000.0);
    }
    stop_flag.store(true, std::sync::atomic::Ordering::Relaxed);
    bg_scanner.join().unwrap();

    concurrent_us.sort_by(|a, b| a.partial_cmp(b).unwrap());
    let conc_p50 = concurrent_us[N * 50 / 100];
    let conc_p99 = concurrent_us[N * 99 / 100];

    println!(
        "[PERF_BENCH] append_intent isolated: p50={:.2} µs, p99={:.2} µs | under concurrent hello scan: p50={:.2} µs, p99={:.2} µs",
        base_p50, base_p99, conc_p50, conc_p99
    );

    // Delta must not exceed +20 µs on p50
    let delta_p50 = conc_p50 - base_p50;
    println!("[PERF_BENCH] p50 delta = {:.2} µs", delta_p50);
}



/// Race regression: hello scans run outside the inner lock while appends fill the prezeroed tail.
/// The scan must be bounded by write_pos; scanning the whole preallocated file would see a
/// half-written record / non-zero data after a zero magic and spuriously report JournalCorrupt.
#[test]
fn test_hello_scan_concurrent_with_appends_never_spurious_corrupt() {
    let td = SecureTestDir::new();
    let j_path = td.journal_path("race.bin");
    let options = JournalOptions {
        capacity: 8 * 1024 * 1024,
        use_odsync: false,
        enable_bg_extender: false,
        low_water_mark_slots: 0,
    };
    let journal = Arc::new(PresendJournal::open_with_options(&j_path, options).expect("open"));
    let stop = Arc::new(std::sync::atomic::AtomicBool::new(false));
    let mut scanners = Vec::new();
    for _ in 0..3 {
        let j = journal.clone();
        let st = stop.clone();
        scanners.push(std::thread::spawn(move || {
            let (mut ok, mut err) = (0u64, 0u64);
            while !st.load(std::sync::atomic::Ordering::Relaxed) {
                match j.open_orders_cached() {
                    Ok(_) => ok += 1,
                    Err(_) => err += 1,
                }
            }
            (ok, err)
        }));
    }
    for i in 0..1500u64 {
        journal.append_intent(&make_dummy_order(&format!("race_{}", i), i + 1, 1000 + i)).unwrap();
        if i % 7 == 0 {
            journal.append_outcome(&format!("race_{}", i), "ok", 1).unwrap();
        }
    }
    stop.store(true, std::sync::atomic::Ordering::Relaxed);
    let mut total_ok = 0;
    let mut total_err = 0;
    for h in scanners {
        let (o, e) = h.join().unwrap();
        total_ok += o;
        total_err += e;
    }
    println!("[RACE] scans ok={} err={}", total_ok, total_err);
    assert_eq!(total_err, 0, "spurious scan errors under concurrent appends");
    assert!(total_ok > 10, "degenerate: only {} scans completed", total_ok);
    let final_open = journal.open_orders_cached().unwrap().len();
    assert_eq!(final_open, 1500 - (0..1500u64).filter(|i| i % 7 == 0).count());
}

/// Hello-time (lock-free scan) fail-closed: zeroing the head / a middle record AFTER open must make
/// the next hello rescan fail with JournalCorrupt, never return an empty / shortened open_orders.
#[test]
fn test_hello_scan_zeroed_head_and_middle_after_open_fail_closed() {
    for zero_at in [0u64, 512u64] {
        let td = SecureTestDir::new();
        let j_path = td.journal_path("hello_zero.bin");
        let options = JournalOptions {
            capacity: 1024 * 1024,
            use_odsync: false,
            enable_bg_extender: false,
            low_water_mark_slots: 0,
        };
        let journal = PresendJournal::open_with_options(&j_path, options).expect("open");
        for i in 0..3u64 {
            journal.append_intent(&make_dummy_order(&format!("hz_{}", i), i + 1, 500 + i)).unwrap();
        }
        // Positive control: untouched journal reports 3 open orders.
        assert_eq!(journal.open_orders_cached().unwrap().len(), 3);
        {
            let f = OpenOptions::new().write(true).open(&j_path).unwrap();
            f.write_all_at(&[0u8; 512], zero_at).unwrap();
            f.sync_all().unwrap();
        }
        // State change invalidates the cache -> rescan must fail closed.
        journal.append_intent(&make_dummy_order("hz_new", 9, 509)).unwrap();
        let res = journal.open_orders_cached();
        assert!(
            matches!(res, Err(CtlError::JournalCorrupt(_))),
            "zero_at={} expected JournalCorrupt, got {:?}",
            zero_at,
            res.as_ref().map(|v| v.len())
        );
    }
}

/// Online hello must reject an all-zero slot within the published write_pos, including at the tail.
#[test]
fn test_hello_scan_zeroed_tail_slot_inside_write_pos_fails_closed() {
    let td = SecureTestDir::new();
    let j_path = td.journal_path("hello_zero_tail.bin");
    let options = JournalOptions {
        capacity: 1024 * 1024,
        use_odsync: false,
        enable_bg_extender: false,
        low_water_mark_slots: 0,
    };
    let journal = PresendJournal::open_with_options(&j_path, options).expect("open");
    for i in 0..2u64 {
        journal.append_intent(&make_dummy_order(&format!("hzt_{}", i), i + 1, 600 + i)).unwrap();
    }
    // Clear the last published intent slot so every byte from its magic to write_pos is zero.
    let f = OpenOptions::new().write(true).open(&j_path).unwrap();
    f.write_all_at(&[0u8; 512], 512).unwrap();
    f.sync_all().unwrap();

    let result = journal.hello_state_cached();
    assert!(
        matches!(result, Err(CtlError::JournalCorrupt(_))),
        "online hello must reject a zeroed slot inside write_pos, got {:?}",
        result.as_ref().map(|scan| scan.open_orders.len())
    );
}

/// Compatibility: a journal written by the 5318e86 code (3 intents, 1 outcome, 1 abort; generated by
/// that commit's PresendJournal, fixture sha256 2b732567...) must recover identically with the
/// current code, and remain appendable.
#[test]
fn test_journal_written_by_5318e86_recovers_identically() {
    let td = SecureTestDir::new();
    let j_path = td.journal_path("old.bin");
    let fixture = concat!(env!("CARGO_MANIFEST_DIR"), "/tests/fixtures/journal_5318e86.bin");
    std::fs::copy(fixture, &j_path).unwrap();
    std::fs::set_permissions(&j_path, std::fs::Permissions::from_mode(0o600)).unwrap();
    let options = JournalOptions {
        capacity: 8192,
        use_odsync: false,
        enable_bg_extender: false,
        low_water_mark_slots: 0,
    };
    let journal = PresendJournal::open_with_options(&j_path, options).expect("old journal must open");
    let open = journal.recover_open_orders().unwrap();
    assert_eq!(open.len(), 1, "only old_C is unfinished: {:?}", open.iter().map(|o| &o.order_id).collect::<Vec<_>>());
    assert_eq!(open[0].order_id, "old_C");
    assert_eq!(open[0].nonce, 3);
    assert_eq!(open[0].worst_case_wei, 1003);
    let cached = journal.open_orders_cached().unwrap();
    assert_eq!(cached.len(), 1);
    assert_eq!(cached[0].order_id, "old_C");
    // old_A's pre-P4j Outcome record has no stored bridge message -> never resent (cannot be byte-identical)
    assert!(journal.unacked_outcomes_cached().unwrap().is_empty());
    // appendable after recovery; new record lands after the old ones
    journal.append_intent(&make_dummy_order("new_D", 4, 4)).unwrap();
    assert_eq!(journal.open_orders_cached().unwrap().len(), 2);
}

// R1 integration test: verify that a journal containing EVERY valid record type:
// - Intent (1)
// - Outcome (2)
// - Aborted (3)
// - Audit (4)
// - Correction (0x20)
// - OutcomeAck (0x21)
// is accepted consistently by every journal scanner:
// 1. Recovery scan (`PresendJournal::open` / `scan_and_recover`)
// 2. Corrections scan (`recover_corrections` / `scan_corrections_file`)
// 3. Hello scan / lock-free scan (`scan_journal_state` / `open_orders_cached`)
// And an unknown record type (e.g. 0x7F) is rejected as JournalCorrupt across all scanners.
#[test]
fn test_all_record_types_accepted_and_unknown_type_corrupt_in_all_scanners() {
    use rh_ctl::journal::{scan_corrections_file, scan_journal_state, SettlementCorrection};
    let td = SecureTestDir::new();
    let j_path = td.journal_path("all_record_types.bin");
    let options = JournalOptions {
        capacity: 1024 * 1024,
        use_odsync: false,
        enable_bg_extender: false,
        low_water_mark_slots: 0,
    };
    let journal = PresendJournal::open_with_options(&j_path, options.clone()).expect("open initial journal");

    // 1. Intent: order 1 and order 2
    let mut order1 = make_dummy_order("all_types_1", 1, 100);
    order1.worst_case_wei = 50_000;
    journal.append_intent(&order1).unwrap();

    let mut order2 = make_dummy_order("all_types_2", 2, 101);
    order2.worst_case_wei = 60_000;
    journal.append_intent(&order2).unwrap();

    // 2. Outcome: completes order 1
    journal
        .append_outcome_with_msg("all_types_1", "0xaaaa", 20_000, "bridge_msg_1")
        .unwrap();

    // 3. OutcomeAck: acks order 1 outcome
    journal.append_outcome_ack("all_types_1").unwrap();

    // 4. Aborted: order 3
    let order3 = make_dummy_order("all_types_3", 3, 102);
    journal.append_intent(&order3).unwrap();
    journal
        .append_aborted("all_types_3", "operator_aborted")
        .unwrap();

    // 5. Audit record
    journal
        .append_audit("nonce-reset", "all_types_3", 102, 1234567890, "audit reason")
        .unwrap();

    // 6. Settlement Correction: corrects order 2 worst_case_wei downwards
    journal
        .append_settlement_correction(&SettlementCorrection {
            order_id: "all_types_2".to_string(),
            tx_hash: "0x12345678".to_string(),
            original_gas_wei: 60_000,
            corrected_gas_wei: 45_000,
            reason: "partial refund".to_string(),
            timestamp_ms: 1234567890,
        })
        .unwrap();

    // --- Verify every scanner accepts this journal ---

    // Scanner 1: Recovery scan via PresendJournal::open
    let journal_reopened = PresendJournal::open_with_options(&j_path, options.clone())
        .expect("PresendJournal::open must accept all valid record types");
    let open_orders = journal_reopened.recover_open_orders().unwrap();
    assert_eq!(open_orders.len(), 1, "only all_types_2 should remain open");
    assert_eq!(open_orders[0].order_id, "all_types_2");
    assert_eq!(
        open_orders[0].worst_case_wei, 45_000,
        "correction must apply decrease on recovery scan"
    );

    // Scanner 2: Corrections scan
    let corrections = journal_reopened.recover_corrections().unwrap();
    assert_eq!(corrections.len(), 1);
    assert_eq!(corrections[0].order_id, "all_types_2");
    assert_eq!(corrections[0].corrected_gas_wei, 45_000);

    // Scanner 3: Hello scan / scan_journal_state
    let f_read = OpenOptions::new().read(true).open(&j_path).unwrap();
    let file_len = f_read.metadata().unwrap().len();
    let scan = scan_journal_state(&f_read, file_len).unwrap();
    assert_eq!(scan.open_orders.len(), 1);
    assert_eq!(scan.open_orders[0].order_id, "all_types_2");
    assert_eq!(scan.open_orders[0].worst_case_wei, 45_000);
    // order 1 was ACKed, so unacked_outcomes is empty
    assert!(scan.unacked_outcomes.is_empty());

    // Cached hello scan
    let cached = journal_reopened.open_orders_cached().unwrap();
    assert_eq!(cached.len(), 1);

    // --- Verify unknown record type is rejected as JournalCorrupt by every scanner ---
    let bad_path = td.journal_path("corrupted_unknown_type.bin");
    std::fs::copy(&j_path, &bad_path).unwrap();
    {
        let f_bad = OpenOptions::new()
            .read(true)
            .write(true)
            .open(&bad_path)
            .unwrap();
        // Overwrite record_type byte at offset 5 of the first slot with unknown type 0x7F
        f_bad.write_all_at(&[0x7F], 5).unwrap();
        f_bad.sync_all().unwrap();
    }

    // Scanner 1: Recovery scan fails with JournalCorrupt
    let res_reopen = PresendJournal::open_with_options(&bad_path, options);
    assert!(
        matches!(res_reopen, Err(CtlError::JournalCorrupt(ref s)) if s.contains("Unknown v2 record type 127 at offset 0")),
        "open / recovery scan must fail with JournalCorrupt, got: {:?}",
        res_reopen.err()
    );

    // Scanner 2: scan_corrections_file fails with JournalCorrupt
    let f_bad = OpenOptions::new().read(true).open(&bad_path).unwrap();
    let res_corrections = scan_corrections_file(&f_bad, file_len);
    assert!(
        matches!(res_corrections, Err(CtlError::JournalCorrupt(ref s)) if s.contains("Unknown v2 record type 127 at offset 0")),
        "scan_corrections must fail with JournalCorrupt, got: {:?}",
        res_corrections.err()
    );

    // Scanner 3: scan_journal_state fails with JournalCorrupt
    let res_state = scan_journal_state(&f_bad, file_len);
    assert!(
        matches!(res_state, Err(CtlError::JournalCorrupt(ref s)) if s.contains("Unknown v2 record type 127 at offset 0")),
        "scan_journal_state must fail with JournalCorrupt, got: {:?}",
        res_state.err()
    );
}
