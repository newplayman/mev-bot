use hdrhistogram::Histogram;
use rh_hotpath::stats::{
    compute_parse_ns_distribution, compute_per_block_join, CorePinInfo, CoresPinnedReport,
    FeedGapTracker, StatsCollector,
};
use std::collections::HashMap;

#[test]
fn test_parse_ns_distribution_boundary_at_30() {
    let mut hist = Histogram::<u64>::new_with_bounds(1, 10_000_000_000, 3).unwrap();

    // n = 0
    let dist0 = compute_parse_ns_distribution(&hist);
    assert_eq!(dist0.n, 0);
    assert!(dist0.degenerate);
    assert!(dist0.p50.is_none());

    // n = 29
    for _ in 0..29 {
        hist.record(500).unwrap();
    }
    let dist29 = compute_parse_ns_distribution(&hist);
    assert_eq!(dist29.n, 29);
    assert!(dist29.degenerate);
    assert!(dist29.p50.is_none());

    // n = 30 (exact threshold)
    hist.record(500).unwrap();
    let dist30 = compute_parse_ns_distribution(&hist);
    assert_eq!(dist30.n, 30);
    assert!(!dist30.degenerate);
    assert!(dist30.p50.is_some());
    assert!(dist30.max.is_some());
}

#[test]
fn test_per_block_join_threshold_and_negative_fraction() {
    let mut feed = HashMap::new();
    let mut node = HashMap::new();

    // n = 29 -> degenerate
    for b in 0..29 {
        feed.insert(b, 1_000_000);
        node.insert(b, 2_000_000);
    }
    let join29 = compute_per_block_join(&feed, &node);
    assert!(join29.degenerate);
    assert_eq!(join29.n, 29);
    assert!(join29.p50.is_none());

    // Add block 29 -> n = 30
    // Half negative (node arrives BEFORE feed), half positive (node arrives AFTER feed)
    for b in 0..15 {
        feed.insert(b, 2_000_000_000); // 2.0s
        node.insert(b, 1_990_000_000); // 1.99s -> diff = -10ms
    }
    for b in 15..30 {
        feed.insert(b, 2_000_000_000); // 2.0s
        node.insert(b, 2_010_000_000); // 2.01s -> diff = +10ms
    }

    let join30 = compute_per_block_join(&feed, &node);
    assert!(!join30.degenerate);
    assert_eq!(join30.n, 30);
    assert_eq!(join30.min, Some(-10.0));
    assert_eq!(join30.max, Some(10.0));
    assert_eq!(join30.fraction_negative, Some(0.5));
}

#[test]
fn test_feed_gap_tracker_continuity() {
    let mut tracker = FeedGapTracker::new();
    // Continuous sequence 1000..1050
    for seq in 1000..=1050 {
        tracker.record_seq(seq);
    }
    let rep = tracker.to_report();
    assert_eq!(rep.min_seq, Some(1000));
    assert_eq!(rep.max_seq, Some(1050));
    assert_eq!(rep.gap_count, 0);
    assert_eq!(rep.missing_blocks, 0);
    assert_eq!(rep.out_of_order_count, 0);

    // Gap: jump to 1060 (missing 1051..1059 = 9 blocks)
    tracker.record_seq(1060);
    let rep2 = tracker.to_report();
    assert_eq!(rep2.gap_count, 1);
    assert_eq!(rep2.missing_blocks, 9);
    assert_eq!(rep2.gaps[0].from_seq, 1050);
    assert_eq!(rep2.gaps[0].to_seq, 1060);
    assert_eq!(rep2.gaps[0].missing, 9);

    // Duplicate / out-of-order: seq 1040
    tracker.record_seq(1040);
    let rep3 = tracker.to_report();
    assert_eq!(rep3.out_of_order_count, 1);
}

#[test]
fn test_summary_no_prose_verdicts() {
    let collector = StatsCollector::new();
    let cores = CoresPinnedReport {
        node: CorePinInfo {
            requested: Some(7),
            applied: None,
        },
        feed: CorePinInfo {
            requested: Some(6),
            applied: None,
        },
        writer: CorePinInfo {
            requested: None,
            applied: None,
        },
    };

    let counters = rh_hotpath::stats::LiveCounters::default();
    counters.node_logs.store(10, std::sync::atomic::Ordering::Relaxed);
    counters.node_frames.store(10, std::sync::atomic::Ordering::Relaxed);
    counters.feed_frames.store(20, std::sync::atomic::Ordering::Relaxed);
    counters.feed_msgs.store(20, std::sync::atomic::Ordering::Relaxed);
    counters.feed_other.store(1, std::sync::atomic::Ordering::Relaxed);
    counters.node_start_block.store(26000000, std::sync::atomic::Ordering::Relaxed);

    let summary = collector.build_summary(
        &counters,
        "2026-10-05T00:00:00Z".to_string(),
        "2026-10-05T00:01:00Z".to_string(),
        60.0,
        cores,
    );

    let json = serde_json::to_string_pretty(&summary).unwrap();

    // Verify Anti-fabrication constraint: no prose verdicts
    assert!(!json.contains("一致"));
    assert!(!json.contains("印证"));
    assert!(!json.contains("接近"));
    assert!(!json.contains("优于"));
    assert!(!json.contains("充裕"));
    assert!(!json.contains("稳健"));
    assert!(!json.contains("PASS"));
    assert!(!json.contains("FAIL"));
}

#[test]
fn test_summary_p0b_fields_serialized() {
    let mut collector = StatsCollector::new();
    let cores = CoresPinnedReport {
        node: CorePinInfo {
            requested: None,
            applied: None,
        },
        feed: CorePinInfo {
            requested: None,
            applied: None,
        },
        writer: CorePinInfo {
            requested: None,
            applied: None,
        },
    };

    let counters = rh_hotpath::stats::LiveCounters::default();
    counters.feed_txs.store(5, std::sync::atomic::Ordering::Relaxed);
    counters.feed_decode_errors.store(0, std::sync::atomic::Ordering::Relaxed);

    // Simulate 35 feed_tx and 35 node_log matching events
    let topic_v2_sync = rh_hotpath::event::decode_hex_exact::<32>(rh_hotpath::event::TOPIC_V2_SYNC).unwrap();
    for i in 0..35u8 {
        let mut tx_hash = [0u8; 32];
        tx_hash[0] = i;

        // feed_tx arrival at 1_000_000_000 + i
        collector.record_event(&rh_hotpath::event::HotpathEvent::FeedTx(
            rh_hotpath::event::FeedTxEvent {
                seq: 1000 + i as u64,
                recv_ns: 1_000_000_000 + i as u64 * 10_000,
                decoded_ns: 1_000_000_500 + i as u64 * 10_000,
                tx_hash,
                tx_type: 2,
                to: Some([0x22; 20]),
                selector: Some([0x12, 0x34, 0x56, 0x78]),
                idx_in_block: 0,
                nonce: Some(1),
            },
        ));

        // feed_msg arrival
        collector.record_event(&rh_hotpath::event::HotpathEvent::FeedMsg(
            rh_hotpath::event::FeedMsgEvent {
                recv_ns: 1_000_000_000 + i as u64 * 10_000,
                parsed_ns: 1_000_000_500 + i as u64 * 10_000,
                seq: 1000 + i as u64,
                n_msgs_in_frame: 1,
                frame_compressed_bytes: None,
            },
        ));

        // node_log arrival 10ms later
        collector.record_event(&rh_hotpath::event::HotpathEvent::NodeLog(
            rh_hotpath::event::NodeLogEvent {
                recv_ns: 1_010_000_000 + i as u64 * 10_000,
                parsed_ns: 1_010_000_200 + i as u64 * 10_000,
                block: 1000 + i as u64,
                tx_index: 0,
                log_index: 0,
                address: [0x11; 20],
                topic0: topic_v2_sync,
                tx_hash,
                data_len: 64,
                removed: false,
            },
        ));
    }

    let summary = collector.build_summary(
        &counters,
        "2026-10-05T00:00:00Z".to_string(),
        "2026-10-05T00:01:00Z".to_string(),
        60.0,
        cores,
    );

    let json = serde_json::to_string_pretty(&summary).unwrap();
    assert!(json.contains(r#""feed_decode_ns""#));
    assert!(json.contains(r#""txs_per_block""#));
    assert!(json.contains(r#""decode_errors""#));
    assert!(json.contains(r#""unsupported_kinds""#));
    assert!(json.contains(r#""lead_ms""#));
    assert!(json.contains(r#""lead_ms_by_topic""#));
    assert!(json.contains(r#""v2_sync""#));
    assert!(json.contains(r#""v2_swap""#));
    assert!(json.contains(r#""v3_swap""#));
    assert!(json.contains(r#""v4_swap""#));

    assert!(!summary.feed_decode_ns.degenerate);
    assert_eq!(summary.feed_decode_ns.n, 35);
    assert!(!summary.txs_per_block.degenerate);
    assert_eq!(summary.txs_per_block.n, 35);
    assert!(!summary.lead_ms.degenerate);
    assert_eq!(summary.lead_ms.n, 35);
    assert_eq!(summary.lead_ms.p50, Some(10.0));
    assert!(!summary.lead_ms_by_topic.v2_sync.degenerate);
    assert_eq!(summary.lead_ms_by_topic.v2_sync.n, 35);
    assert!(summary.lead_ms_by_topic.v3_swap.degenerate);
}

