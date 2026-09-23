use rh_ats::capture::{AdaptiveWindow, TopicsConfig, parse_log_identity};
use rh_ats::request::ReadRequest;
use std::path::PathBuf;

#[test]
fn audit10_topics_toml_structure_and_parsing() {
    let manifest_dir = PathBuf::from(env!("CARGO_MANIFEST_DIR"));
    let mut topics_path = manifest_dir.join("../config/topics.toml");
    if !topics_path.exists() {
        topics_path = manifest_dir.join("config/topics.toml");
    }
    if !topics_path.exists() {
        topics_path = PathBuf::from("config/topics.toml");
    }

    assert!(topics_path.exists(), "config/topics.toml must exist");
    let cfg = TopicsConfig::load_from_file(&topics_path)
        .expect("TopicsConfig must parse config/topics.toml");

    // 1. Swaps group
    assert_eq!(cfg.swaps.len(), 7, "Must contain exactly 7 swap topics");
    assert_eq!(
        cfg.swaps.get("univ3_swap").unwrap(),
        "0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67"
    );
    assert_eq!(
        cfg.swaps.get("univ4_swap").unwrap(),
        "0x40e9cecb9f5f1f1c5b9c97dec2917b7ee92e57ba5563708daca94dd84ad7112f"
    );
    assert_eq!(
        cfg.swaps.get("pancake_v3_swap").unwrap(),
        "0x19b47279256b2a23a1665c810c8d55a1758940ee09377d4f8d26497a3577dc83"
    );
    assert_eq!(
        cfg.swaps.get("pancake_infinity_swap").unwrap(),
        "0x37e7f0db430edc9dd31bc66f25f8449353aa0818f503b906747dd8f286cd3802"
    );
    assert_eq!(
        cfg.swaps.get("univ2_swap").unwrap(),
        "0xd78ad95fa46c994b6551d0da85fc275fe613ce37657fb8d5e3d130840159d822"
    );
    assert_eq!(
        cfg.swaps.get("pons_curve_buy").unwrap(),
        "0xafbab204e8271965231d37baed9b1abca8725b7409c70314455f68bc89142b91"
    );
    assert_eq!(
        cfg.swaps.get("pons_curve_sell").unwrap(),
        "0xc532c43b3423e14ef72748f1c8291238829ca0af8ba9b67975ad1483485a4b4d"
    );

    // 2. Liquidity group
    assert_eq!(
        cfg.liquidity.len(),
        3,
        "Must contain exactly 3 liquidity topics"
    );
    assert_eq!(
        cfg.liquidity.get("univ3_mint").unwrap(),
        "0x7a53080ba414158be7ec69b987b5fb7d07dee101fe85488f0853ae16239d0bde"
    );
    assert_eq!(
        cfg.liquidity.get("univ3_burn").unwrap(),
        "0x0c396cd989a39f4459b5fa1aed6a9a8dcdbc45908acfd67e028cd568da98982c"
    );
    assert_eq!(
        cfg.liquidity.get("univ4_modify_liquidity").unwrap(),
        "0x1d9f7b5e406d8c887155e1a78e070d2d41c5d0444dab8b21612f846835c27183"
    );

    // 3. Pools group
    assert_eq!(cfg.pools.len(), 2, "Must contain exactly 2 pool topics");
    assert_eq!(
        cfg.pools.get("univ3_pool_created").unwrap(),
        "0x783cca1c04124a23a8e3ac0325046832276b60e5d59d21c6023682971ff4d076"
    );
    assert_eq!(
        cfg.pools.get("univ4_initialize").unwrap(),
        "0x205442d60b70af1203d43cab62352c3b69b94f091be32fe683198057282b5c92"
    );

    // 4. Reserves group
    assert_eq!(cfg.reserves.len(), 1, "Must contain exactly 1 reserve topic");
    assert_eq!(
        cfg.reserves.get("univ2_sync").unwrap(),
        "0x1c411e9a96e071241c2f21f7726b17ae89e3cab4c78be50e062b03a9fffbbad1"
    );

    // 5. Combined topics
    let all = cfg.all_topics();
    assert_eq!(all.len(), 13);
}

#[test]
fn audit10_topic_capture_unrestricted_address_query() {
    let empty_addresses: Vec<String> = Vec::new();
    let topics = vec![
        "0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67".to_string(),
        "0x40e9cecb9f5f1f1c5b9c97dec2917b7ee92e57ba5563708daca94dd84ad7112f".to_string(),
    ];

    // Adaptive window of 250 blocks with max_blocks = 500
    let req = ReadRequest::logs_range_filtered(1000, 1249, &empty_addresses, &topics, 500, false)
        .expect("Must build log request without addresses");

    assert_eq!(req.method, "eth_getLogs");
    let filter = req.params[0].as_object().unwrap();

    // Must NOT have address filter when capturing by topics full-chain
    assert!(
        !filter.contains_key("address"),
        "Full-chain topic capture must not restrict address in filter"
    );
    assert_eq!(filter["fromBlock"], "0x3e8");
    assert_eq!(filter["toBlock"], "0x4e1");

    // Topics must be nested array of OR topics
    let topics_arr = filter["topics"].as_array().unwrap();
    assert_eq!(topics_arr.len(), 1);
    let or_list = topics_arr[0].as_array().unwrap();
    assert_eq!(or_list.len(), 2);
    assert_eq!(or_list[0], topics[0]);
    assert_eq!(or_list[1], topics[1]);
}

#[test]
fn audit10_adaptive_window_logic() {
    let mut window = AdaptiveWindow::new();
    assert_eq!(
        window.current_window, 200,
        "Initial window must be 200 blocks"
    );
    assert_eq!(window.min_window, 10, "Min window must be 10 blocks");
    assert_eq!(window.max_window, 500, "Max window must be 500 blocks");

    // 1. Success with response < 8 MiB (half of 16 MiB max) expands window up to 500
    window.on_success(1024 * 1024); // 1 MiB < 8 MiB
    assert_eq!(window.current_window, 250);

    window.on_success(2 * 1024 * 1024);
    assert_eq!(window.current_window, 300);

    for _ in 0..10 {
        window.on_success(500_000);
    }
    assert_eq!(window.current_window, 500, "Capped at max 500 blocks");

    // Success with response >= 8 MiB does not expand
    window.current_window = 400;
    window.on_success(9 * 1024 * 1024); // 9 MiB >= 8 MiB
    assert_eq!(window.current_window, 400);

    // 2. Error halves window down to 10 blocks
    window.on_error();
    assert_eq!(window.current_window, 200);

    window.on_error();
    assert_eq!(window.current_window, 100);

    window.on_error();
    assert_eq!(window.current_window, 50);

    window.on_error();
    assert_eq!(window.current_window, 25);

    window.on_error();
    assert_eq!(window.current_window, 12);

    window.on_error();
    assert_eq!(window.current_window, 10, "Bounded by min 10 blocks");

    window.on_error();
    assert_eq!(window.current_window, 10, "Remains at min 10 blocks");
}

#[test]
fn audit10_log_identity_complete_preservation() {
    let sample_log = serde_json::json!({
        "blockNumber": "0x12345",
        "blockHash": "0xabcdef1234567890abcdef1234567890abcdef1234567890abcdef1234567890",
        "transactionHash": "0x9876543210fedcba9876543210fedcba9876543210fedcba9876543210fedcba",
        "transactionIndex": "0x1a",
        "logIndex": "0x3",
        "removed": false,
        "address": "0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca",
        "topics": ["0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67"],
        "data": "0x00"
    });

    let arrival_utc = "2026-09-23T12:00:00.000Z";
    let arrival_ns = 1_700_000_000_123_456_789u128;

    let id = parse_log_identity(&sample_log, arrival_utc, arrival_ns)
        .expect("Must parse complete log identity");

    assert_eq!(id.block_number, 0x12345);
    assert_eq!(
        id.block_hash,
        "0xabcdef1234567890abcdef1234567890abcdef1234567890abcdef1234567890"
    );
    assert_eq!(
        id.tx_hash,
        "0x9876543210fedcba9876543210fedcba9876543210fedcba9876543210fedcba"
    );
    assert_eq!(id.tx_index, 0x1a);
    assert_eq!(id.log_index, 0x3);
    assert!(!id.removed);
    assert_eq!(id.arrival_time, arrival_utc);
    assert_eq!(id.arrival_monotonic_ns, arrival_ns);

    // Missing required identity field must fail
    let incomplete_log = serde_json::json!({
        "blockNumber": "0x12345",
        "blockHash": "0xabcdef",
        // missing transactionHash
        "transactionIndex": "0x1a",
        "logIndex": "0x3",
        "removed": false
    });
    assert!(parse_log_identity(&incomplete_log, arrival_utc, arrival_ns).is_none());
}
