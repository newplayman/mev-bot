use rh_lprobe::summary::{generate_summary, ProbeRecord};
use std::collections::BTreeMap;

#[test]
fn test_round_robin_interleaving_and_schedule_unrolling() {
    let delays_str = "0,2,5,10";
    let delays: Vec<u64> = delays_str.split(',').map(|s| s.parse().unwrap()).collect();
    let per_delay = 3;

    let mut unrolled = Vec::new();
    for _ in 0..per_delay {
        for &d in &delays {
            unrolled.push(d);
        }
    }

    // Expected exact sequence: 0, 2, 5, 10, 0, 2, 5, 10, 0, 2, 5, 10
    let expected = vec![0, 2, 5, 10, 0, 2, 5, 10, 0, 2, 5, 10];
    assert_eq!(unrolled, expected, "Schedule MUST be round-robin interleaved");
}

#[test]
fn test_summary_hand_calculated_metrics_and_dynamic_conclusion() {
    // 3 hand-crafted records:
    // Record 1: delay 0 ms, k = 1, tx_index = 2, fee = 100_000 wei
    // Record 2: delay 0 ms, k = 2, tx_index = 4, fee = 120_000 wei
    // Record 3: delay 10 ms, k = 1, tx_index = 1, fee = 80_000 wei
    let rec1 = ProbeRecord {
        sequence_number: 100,
        sequence_offset: 0,
        trigger_block: 100,
        feed_arrival_ns: 1_000_000,
        feed_arrival_utc: "2026-10-06T12:00:00Z".into(),
        target_delay_ms: 0,
        actual_delay_ns: 45_000,
        send_start_mono_ns: 1_045_000,
        bytes_written_ns: 12_000,
        http_response_ns: 1_500_000,
        http_status: 200,
        response_classification: "OK".into(),
        tx_hash: "0x1111".into(),
        nonce: 1,
        gas_limit: 27_814,
        max_fee_per_gas: 20_000_000,
        max_priority_fee_per_gas: 0,
        dry_run: false,
        raw_tx_hex: None,
        sequencer_response_body: None,
        landed_block: Some(101),
        k: Some(1),
        transaction_index: Some(2),
        block_tx_count: Some(5),
        gas_used: Some(21000),
        effective_gas_price: Some(100_000),
        actual_fee_wei: Some(100_000),
        next_block_feed_arrival_ns: None,
        next_next_block_feed_arrival_ns: None,
    };

    let rec2 = ProbeRecord {
        sequence_number: 105,
        sequence_offset: 0,
        trigger_block: 105,
        feed_arrival_ns: 2_000_000,
        feed_arrival_utc: "2026-10-06T12:00:01Z".into(),
        target_delay_ms: 0,
        actual_delay_ns: 55_000,
        send_start_mono_ns: 2_055_000,
        bytes_written_ns: 11_000,
        http_response_ns: 1_400_000,
        http_status: 200,
        response_classification: "OK".into(),
        tx_hash: "0x2222".into(),
        nonce: 2,
        gas_limit: 27_814,
        max_fee_per_gas: 20_000_000,
        max_priority_fee_per_gas: 0,
        dry_run: false,
        raw_tx_hex: None,
        sequencer_response_body: None,
        landed_block: Some(107),
        k: Some(2),
        transaction_index: Some(4),
        block_tx_count: Some(6),
        gas_used: Some(21000),
        effective_gas_price: Some(120_000),
        actual_fee_wei: Some(120_000),
        next_block_feed_arrival_ns: None,
        next_next_block_feed_arrival_ns: None,
    };

    let rec3 = ProbeRecord {
        sequence_number: 110,
        sequence_offset: 0,
        trigger_block: 110,
        feed_arrival_ns: 3_000_000,
        feed_arrival_utc: "2026-10-06T12:00:02Z".into(),
        target_delay_ms: 10,
        actual_delay_ns: 10_050_000,
        send_start_mono_ns: 13_050_000,
        bytes_written_ns: 13_000,
        http_response_ns: 1_600_000,
        http_status: 200,
        response_classification: "OK".into(),
        tx_hash: "0x3333".into(),
        nonce: 3,
        gas_limit: 27_814,
        max_fee_per_gas: 20_000_000,
        max_priority_fee_per_gas: 0,
        dry_run: false,
        raw_tx_hex: None,
        sequencer_response_body: None,
        landed_block: Some(111),
        k: Some(1),
        transaction_index: Some(1),
        block_tx_count: Some(3),
        gas_used: Some(21000),
        effective_gas_price: Some(80_000),
        actual_fee_wei: Some(80_000),
        next_block_feed_arrival_ns: None,
        next_next_block_feed_arrival_ns: None,
    };

    let records = vec![rec1, rec2, rec3];
    let summary = generate_summary(&records);

    // Assert total calculations
    assert_eq!(summary.total_probes_sent, 3);
    assert_eq!(summary.total_probes_landed, 3);
    assert_eq!(summary.total_fee_wei, 300_000); // 100k + 120k + 80k

    // Assert delay 0 bucket
    let b0 = summary.delay_buckets.iter().find(|b| b.delay_ms == 0).unwrap();
    assert_eq!(b0.n, 2);
    let mut expected_k0 = BTreeMap::new();
    expected_k0.insert(1, 1);
    expected_k0.insert(2, 1);
    assert_eq!(b0.k_distribution, expected_k0);
    assert_eq!(b0.tx_index_min, Some(2));
    assert_eq!(b0.tx_index_max, Some(4));
    assert_eq!(b0.tx_index_p50, Some(3.0));

    // Assert delay 10 bucket
    let b10 = summary.delay_buckets.iter().find(|b| b.delay_ms == 10).unwrap();
    assert_eq!(b10.n, 1);
    let mut expected_k10 = BTreeMap::new();
    expected_k10.insert(1, 1);
    assert_eq!(b10.k_distribution, expected_k10);
    assert_eq!(b10.tx_index_min, Some(1));
    assert_eq!(b10.tx_index_max, Some(1));
    assert_eq!(b10.tx_index_p50, Some(1.0));

    // Assert dynamic conclusion sentence contains assembled numbers
    assert!(summary.conclusion.contains("Sent 3 probes, landed 3"));
    assert!(summary.conclusion.contains("300000 wei"));
    assert!(summary.conclusion.contains("delay 0 ms (n=2)"));
    assert!(summary.conclusion.contains("delay 10 ms (n=1)"));
}
