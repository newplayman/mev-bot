//! Tests for Post-halt Settlement Correction Records (P4j Item 4 / P4c-2 Item 5).
//!
//! Verifies:
//! - receipt-success: settles by receipt actual gas
//! - receipt-revert: settles by receipt actual gas on revert
//! - proven-not-included: corrects booked gas to 0 (nonce slot consumed or deadline expired)
//! - unproven: stays at worst-case (no correction record)
//! - increase is impossible: attempts to increase booked gas return Err
//! - replay on recovery: open order worst_case_wei is updated, recover_corrections returns records
//! - 512-byte sector alignment (m10) & CRC protection

use rh_ctl::journal::{JournalOptions, PresendJournal, SettlementCorrection};
use rh_ctl::types::OrderSent;
use rh_ctl::settlement::{
    apply_settlement_correction, reconcile_order_settlement, SettlementRpcClient, TxReceipt,
};
use rh_ctl::events::EventsLogger;
use rh_ctl::error::CtlError;
use std::collections::HashMap;
use std::sync::Mutex;
use std::os::unix::fs::PermissionsExt;

fn tempdir() -> std::io::Result<tempfile::TempDir> {
    let d = tempfile::tempdir()?;
    std::fs::set_permissions(d.path(), std::fs::Permissions::from_mode(0o700))?;
    Ok(d)
}

#[derive(Default)]
struct MockSettlementRpc {
    receipts: Mutex<HashMap<String, Option<TxReceipt>>>,
    pending_nonces: Mutex<HashMap<String, u64>>,
    nonce_slots: Mutex<HashMap<(String, u64), Option<String>>>,
    latest_block: Mutex<u64>,
}

impl SettlementRpcClient for MockSettlementRpc {
    fn get_transaction_receipt(&self, tx_hash: &str) -> Result<Option<TxReceipt>, String> {
        let lock = self.receipts.lock().unwrap();
        Ok(lock.get(tx_hash).cloned().flatten())
    }

    fn get_pending_transaction_count(&self, address: &str) -> Result<u64, String> {
        let lock = self.pending_nonces.lock().unwrap();
        Ok(*lock.get(address).unwrap_or(&0))
    }

    fn get_nonce_slot_tx_hash(&self, address: &str, nonce: u64) -> Result<Option<String>, String> {
        let lock = self.nonce_slots.lock().unwrap();
        Ok(lock.get(&(address.to_string(), nonce)).cloned().flatten())
    }

    fn get_latest_block_number(&self) -> Result<u64, String> {
        let lock = self.latest_block.lock().unwrap();
        Ok(*lock)
    }
}

fn sample_order(order_id: &str, nonce: u64, worst_wei: u128, tx_hash: &str, quote_block: u64) -> OrderSent {
    OrderSent {
        msg_type: "order_sent".to_string(),
        seq: 1,
        ts_ms: 1700000000000,
        order_id: order_id.to_string(),
        lease_id: "lease-test".to_string(),
        nonce,
        tx_hash: tx_hash.to_string(),
        worst_case_wei: worst_wei,
        quote_block,
        head_block_at_send: quote_block,
        journal_seq: 1,
        t_int_ns: 1000,
        classification: None,
    }
}

#[test]
fn test_settlement_correction_receipt_success() {
    let tmp = tempdir().unwrap();
    let journal_path = tmp.path().join("presend_intent.bin");
    let events_path = tmp.path().join("events.jsonl");

    let journal = PresendJournal::open_with_options(
        &journal_path,
        JournalOptions {
            capacity: 1024 * 1024,
            use_odsync: false,
            enable_bg_extender: false,
            low_water_mark_slots: 0,
        },
    ).unwrap();
    let events = EventsLogger::open(&events_path).unwrap();

    let order = sample_order("ord_succ", 0, 1_000_000_000_000_000, "0x1111111111111111111111111111111111111111111111111111111111111111", 100);
    journal.append_intent(&order).unwrap();

    let rpc = MockSettlementRpc::default();
    rpc.receipts.lock().unwrap().insert(
        order.tx_hash.clone(),
        Some(TxReceipt::new(1, 21_000, 30_000_000_000)), // actual = 630_000_000_000_000 wei
    );

    let res = reconcile_order_settlement(
        &order.order_id,
        &order.tx_hash,
        order.nonce,
        order.quote_block,
        order.worst_case_wei,
        "0x0000000000000000000000000000000000000001",
        20,
        &rpc,
        1700000001000,
    ).unwrap();

    assert!(res.is_some());
    let correction = res.unwrap();
    assert_eq!(correction.reason, "receipt_success");
    assert_eq!(correction.original_gas_wei, 1_000_000_000_000_000);
    assert_eq!(correction.corrected_gas_wei, 630_000_000_000_000);

    // Apply correction durably
    let seq = apply_settlement_correction(&journal, &events, &correction).unwrap();
    assert!(seq > 1);
    assert!(events.flush_queue());
    drop(events);
    let ev_text = std::fs::read_to_string(&events_path).unwrap_or_default();
    assert!(
        ev_text.contains("settlement_correction") && ev_text.contains("ord_succ"),
        "FUNDS event for correction missing; events file: {}",
        ev_text
    );

    // Reopen journal and assert replay on recovery
    drop(journal);
    let reopened = PresendJournal::open(&journal_path).unwrap();
    let recovered_orders = reopened.recover_open_orders().unwrap();
    assert_eq!(recovered_orders.len(), 1);
    assert_eq!(recovered_orders[0].order_id, "ord_succ");
    assert_eq!(recovered_orders[0].worst_case_wei, 630_000_000_000_000);

    let corrections = reopened.recover_corrections().unwrap();
    assert_eq!(corrections.len(), 1);
    assert_eq!(corrections[0].order_id, "ord_succ");
    assert_eq!(corrections[0].corrected_gas_wei, 630_000_000_000_000);
}

#[test]
fn test_settlement_correction_receipt_revert() {
    let rpc = MockSettlementRpc::default();
    let tx_hash = "0x2222222222222222222222222222222222222222222222222222222222222222";
    rpc.receipts.lock().unwrap().insert(
        tx_hash.to_string(),
        Some(TxReceipt::new(0, 15_000, 20_000_000_000)), // actual = 300_000_000_000_000 wei
    );

    let res = reconcile_order_settlement(
        "ord_revert",
        tx_hash,
        1,
        200,
        1_000_000_000_000_000,
        "0x0000000000000000000000000000000000000001",
        20,
        &rpc,
        1700000002000,
    ).unwrap();

    assert!(res.is_some());
    let correction = res.unwrap();
    assert_eq!(correction.reason, "receipt_revert");
    assert_eq!(correction.corrected_gas_wei, 300_000_000_000_000);
}

#[test]
fn test_settlement_correction_proven_not_included_nonce_slot() {
    let rpc = MockSettlementRpc::default();
    let sender = "0x0000000000000000000000000000000000000001";
    let my_tx = "0x3333333333333333333333333333333333333333333333333333333333333333";
    let other_tx = "0x9999999999999999999999999999999999999999999999999999999999999999";

    // Slot 5 was consumed by another transaction
    rpc.nonce_slots.lock().unwrap().insert((sender.to_string(), 5), Some(other_tx.to_string()));

    let res = reconcile_order_settlement(
        "ord_slot_consumed",
        my_tx,
        5,
        300,
        500_000_000_000_000,
        sender,
        20,
        &rpc,
        1700000003000,
    ).unwrap();

    assert!(res.is_some());
    let correction = res.unwrap();
    assert_eq!(correction.reason, "proven_not_included_nonce_slot_consumed");
    assert_eq!(correction.corrected_gas_wei, 0);
}

#[test]
fn test_settlement_correction_proven_not_included_deadline_expired() {
    let rpc = MockSettlementRpc::default();
    let sender = "0x0000000000000000000000000000000000000001";
    let my_tx = "0x4444444444444444444444444444444444444444444444444444444444444444";

    // Quote block was 100, margin is 20 -> deadline 120. Latest block is 250.
    *rpc.latest_block.lock().unwrap() = 250;
    // Pending count is 5 <= order nonce 5.
    rpc.pending_nonces.lock().unwrap().insert(sender.to_string(), 5);

    let res = reconcile_order_settlement(
        "ord_expired",
        my_tx,
        5,
        100,
        800_000_000_000_000,
        sender,
        20,
        &rpc,
        1700000004000,
    ).unwrap();

    assert!(res.is_some());
    let correction = res.unwrap();
    assert_eq!(correction.reason, "proven_not_included_deadline_expired");
    assert_eq!(correction.corrected_gas_wei, 0);
}

#[test]
fn test_settlement_correction_unproven_stays_at_worst() {
    let rpc = MockSettlementRpc::default();
    let sender = "0x0000000000000000000000000000000000000001";
    let my_tx = "0x5555555555555555555555555555555555555555555555555555555555555555";

    // Latest block is 105 (deadline 100 + 20 = 120 not yet passed)
    *rpc.latest_block.lock().unwrap() = 105;
    rpc.pending_nonces.lock().unwrap().insert(sender.to_string(), 5);

    let res = reconcile_order_settlement(
        "ord_unproven",
        my_tx,
        5,
        100,
        800_000_000_000_000,
        sender,
        20,
        &rpc,
        1700000005000,
    ).unwrap();

    // Must stay at worst: no correction generated!
    assert!(res.is_none());
}

#[test]
fn test_pending_transaction_is_not_corrected_when_confirmed_count_lags() {
    let rpc = MockSettlementRpc::default();
    let sender = "0x0000000000000000000000000000000000000001";
    let my_tx = "0x6666666666666666666666666666666666666666666666666666666666666666";

    // The confirmed count is 5, but pending count is 6: nonce 5 remains in the mempool.
    // Evidence must use pending count, so it cannot conclude non-inclusion.
    *rpc.latest_block.lock().unwrap() = 250;
    rpc.pending_nonces.lock().unwrap().insert(sender.to_string(), 6);

    let res = reconcile_order_settlement(
        "ord_still_pending", my_tx, 5, 100, 800_000_000_000_000,
        sender, 20, &rpc, 1700000006000,
    ).unwrap();
    assert!(res.is_none(), "pending tx must remain booked at worst case");
}

#[test]
fn test_settlement_correction_increase_impossible() {
    let tmp = tempdir().unwrap();
    let journal_path = tmp.path().join("presend_intent.bin");
    let journal = PresendJournal::open_with_options(
        &journal_path,
        JournalOptions {
            capacity: 1024 * 1024,
            use_odsync: false,
            enable_bg_extender: false,
            low_water_mark_slots: 0,
        },
    ).unwrap();

    let invalid_correction = SettlementCorrection {
        order_id: "ord_bad".to_string(),
        tx_hash: "0x6666".to_string(),
        original_gas_wei: 100,
        corrected_gas_wei: 200, // INCREASE!
        reason: "illegal_increase".to_string(),
        timestamp_ms: 1700000006000,
    };

    let err = journal.append_settlement_correction(&invalid_correction).unwrap_err();
    assert!(matches!(err, CtlError::ProtocolViolation(_)));

    // Reconcile path also detects attempt to increase if receipt gas > original booked
    let rpc = MockSettlementRpc::default();
    let tx_hash = "0x7777777777777777777777777777777777777777777777777777777777777777";
    rpc.receipts.lock().unwrap().insert(
        tx_hash.to_string(),
        Some(TxReceipt::new(1, 50_000, 100_000_000_000)), // 5_000_000_000_000_000 wei
    );

    let reconcile_err = reconcile_order_settlement(
        "ord_attempt_increase",
        tx_hash,
        10,
        100,
        1_000_000_000_000_000, // booked 1_000_000_000_000_000 < receipt 5_000_000_000_000_000
        "0x0000000000000000000000000000000000000001",
        20,
        &rpc,
        1700000007000,
    ).unwrap_err();

    assert!(matches!(reconcile_err, CtlError::ProtocolViolation(_)));
}

#[test]
fn test_settlement_correction_sector_alignment_and_crc() {
    let tmp = tempdir().unwrap();
    let journal_path = tmp.path().join("presend_intent.bin");
    let journal = PresendJournal::open_with_options(
        &journal_path,
        JournalOptions {
            capacity: 1024 * 1024,
            use_odsync: false,
            enable_bg_extender: false,
            low_water_mark_slots: 0,
        },
    ).unwrap();

    let correction = SettlementCorrection {
        order_id: "ord_align".to_string(),
        tx_hash: "0x8888".to_string(),
        original_gas_wei: 500_000,
        corrected_gas_wei: 200_000,
        reason: "receipt_success".to_string(),
        timestamp_ms: 1700000008000,
    };

    journal.append_settlement_correction(&correction).unwrap();

    // Verify next slot offset is 512-byte aligned
    assert_eq!(journal.remaining_slots(), (1024 * 1024 - 512) / 512);

    // A second, valid record follows so that corrupting the first is NOT a torn tail.
    let mut second = correction.clone();
    second.order_id = "ord_align2".to_string();
    journal.append_settlement_correction(&second).unwrap();
    assert_eq!(journal.remaining_slots(), (1024 * 1024 - 1024) / 512);

    drop(journal);
    let pristine = std::fs::read(&journal_path).unwrap();

    // Positive control: untouched journal reopens and replays both records.
    let ok = PresendJournal::open(&journal_path).unwrap();
    assert_eq!(ok.recover_corrections().unwrap().len(), 2);
    drop(ok);

    // Corrupt one payload byte of the FIRST record (header is 24 bytes) -> mid-journal corruption fails closed.
    let mut bytes = pristine.clone();
    bytes[26] ^= 0xff;
    std::fs::write(&journal_path, &bytes).unwrap();
    let res = PresendJournal::open(&journal_path);
    assert!(matches!(res.err(), Some(CtlError::JournalCorrupt(_))));

    // Corrupt the LAST record only -> fail closed and preserve the evidence.
    let mut bytes = pristine;
    bytes[512 + 26] ^= 0xff;
    std::fs::write(&journal_path, &bytes).unwrap();
    assert!(matches!(PresendJournal::open(&journal_path), Err(CtlError::JournalCorrupt(_))));
}

#[test]
fn test_settlement_correction_replay_is_decrease_only() {
    // A hostile/duplicated correction record with a higher value must never raise the replayed amount.
    let tmp = tempdir().unwrap();
    let journal_path = tmp.path().join("presend_intent.bin");
    let opts = || JournalOptions {
        capacity: 1024 * 1024,
        use_odsync: false,
        enable_bg_extender: false,
        low_water_mark_slots: 0,
    };
    let journal = PresendJournal::open_with_options(&journal_path, opts()).unwrap();
    let order = sample_order("ord_dec", 3, 1_000, "0xaa", 10);
    journal.append_intent(&order).unwrap();
    let mk = |orig, corr| SettlementCorrection {
        order_id: "ord_dec".to_string(),
        tx_hash: "0xaa".to_string(),
        original_gas_wei: orig,
        corrected_gas_wei: corr,
        reason: "t".to_string(),
        timestamp_ms: 1,
    };
    journal.append_settlement_correction(&mk(1_000, 400)).unwrap();
    // second record is individually legal (corr <= its own orig) but higher than the first.
    journal.append_settlement_correction(&mk(5_000, 900)).unwrap();
    drop(journal);
    let reopened = PresendJournal::open_with_options(&journal_path, opts()).unwrap();
    let open = reopened.recover_open_orders().unwrap();
    assert_eq!(open[0].worst_case_wei, 400);
}
