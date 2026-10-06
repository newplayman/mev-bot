//! Receipt classification and tracker integration tests with canned receipts.

use rh_sender::classify::classify_receipt;
use rh_sender::tracker::ReceiptTracker;
use rh_sender::types::ReceiptOutcome;
use serde_json::json;
use std::sync::{Arc, Mutex};
use std::time::Duration;

#[test]
fn test_canned_receipt_classification_suite() {
    // 1. Success receipt
    let rcpt_success = json!({
        "transactionHash": "0x1111111111111111111111111111111111111111111111111111111111111111",
        "blockNumber": "0x100",
        "gasUsed": "0x186a0", // 100,000 gas
        "status": "0x1",
        "logs": [
            {
                "topics": ["0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef"],
                "data": "0x00"
            }
        ]
    });
    let outcome = classify_receipt(&rcpt_success).expect("classification should succeed");
    assert_eq!(
        outcome,
        ReceiptOutcome::Success {
            tx_hash: "0x1111111111111111111111111111111111111111111111111111111111111111".to_string(),
            block_number: 256,
            gas_used: 100_000,
        }
    );

    // 2. Revert receipt
    let rcpt_revert = json!({
        "transactionHash": "0x2222222222222222222222222222222222222222222222222222222222222222",
        "blockNumber": "0x101",
        "gasUsed": "0x5208", // 21,000 gas
        "status": "0x0",
        "revertReason": "INSUFFICIENT_PROFIT"
    });
    let outcome = classify_receipt(&rcpt_revert).expect("classification should succeed");
    assert_eq!(
        outcome,
        ReceiptOutcome::Revert {
            tx_hash: "0x2222222222222222222222222222222222222222222222222222222222222222".to_string(),
            block_number: 257,
            gas_used: 21_000,
            reason: Some("INSUFFICIENT_PROFIT".to_string()),
        }
    );

    // 3. Skipped on-chain receipt (ArbExecutorV2 ArbSkipped event)
    // ArbSkipped(uint8 guardIndex, uint256 observed)
    // guardIndex: 2
    // observed: 123456789
    let data_hex = format!("{:0>64x}{:0>64x}", 2u64, 123456789u64);
    let rcpt_skipped = json!({
        "transactionHash": "0x3333333333333333333333333333333333333333333333333333333333333333",
        "blockNumber": "0x102",
        "gasUsed": "0x7530", // 30,000 gas
        "status": "0x1",
        "logs": [
            {
                "topics": ["0xdabaccfdb5df33669c16964896b9676ba15a3c2c032512c61294124894b835ad"],
                "data": format!("0x{data_hex}")
            }
        ]
    });
    let outcome = classify_receipt(&rcpt_skipped).expect("classification should succeed");
    assert_eq!(
        outcome,
        ReceiptOutcome::SkippedOnchain {
            tx_hash: "0x3333333333333333333333333333333333333333333333333333333333333333".to_string(),
            block_number: 258,
            guard_index: Some(2),
            observed: Some(format!("0x{:0>64x}", 123456789u64)),
        }
    );
}

#[test]
fn test_receipt_tracker_timeout_callback() {
    let captured = Arc::new(Mutex::new(Vec::new()));
    let captured_clone = captured.clone();

    let callback = Arc::new(move |outcome: ReceiptOutcome| {
        captured_clone.lock().unwrap().push(outcome);
    });

    // Point to non-existent endpoint to simulate unmined / timed-out tx
    let tracker = ReceiptTracker::new("http://127.0.0.1:65534", callback);

    // Track with a short 250ms timeout for test speed
    let test_hash = "0xtimeout1234567890abcdef1234567890abcdef1234567890abcdef1234567890";
    tracker.track_with_timeout(test_hash, Duration::from_millis(250));

    // Wait 400ms for tracker loop to trigger timeout
    std::thread::sleep(Duration::from_millis(400));

    let results = captured.lock().unwrap().clone();
    assert_eq!(
        results.len(),
        1,
        "Expected exactly 1 timeout callback invocation, got {}",
        results.len()
    );

    match &results[0] {
        ReceiptOutcome::ExpiredUnknown {
            tx_hash,
            timeout_seconds,
        } => {
            assert_eq!(tx_hash, test_hash);
            assert_eq!(*timeout_seconds, 0); // 250ms rounds to 0s in as_secs()
        }
        other => panic!("Expected ExpiredUnknown, got {:?}", other),
    }

    // In-flight map should now be empty
    assert!(!tracker.is_tracking(test_hash));
}
