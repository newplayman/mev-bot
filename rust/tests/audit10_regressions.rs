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

    // 1. Swaps group (active verified swaps only: unverified pancake_infinity & pons removed)
    assert_eq!(
        cfg.swaps.len(),
        4,
        "Must contain exactly 4 verified active swap topics"
    );
    // Signature: Swap(address,address,int256,int256,uint160,uint128,int24)
    assert_eq!(
        cfg.swaps.get("univ3_swap").unwrap(),
        "0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67"
    );
    // Signature: Swap(bytes32,address,int128,int128,uint160,uint128,int24,uint24)
    assert_eq!(
        cfg.swaps.get("univ4_swap").unwrap(),
        "0x40e9cecb9f5f1f1c5b9c97dec2917b7ee92e57ba5563708daca94dd84ad7112f"
    );
    // Signature: Swap(address,address,int256,int256,uint160,uint128,int24,uint128,uint128)
    assert_eq!(
        cfg.swaps.get("pancake_v3_swap").unwrap(),
        "0x19b47279256b2a23a1665c810c8d55a1758940ee09377d4f8d26497a3577dc83"
    );
    // Signature: Swap(address,uint256,uint256,uint256,uint256,address)
    assert_eq!(
        cfg.swaps.get("univ2_swap").unwrap(),
        "0xd78ad95fa46c994b6551d0da85fc275fe613ce37657fb8d5e3d130840159d822"
    );

    // 2. Liquidity group (includes univ2_sync for deployed Rust binary compatibility)
    assert_eq!(
        cfg.liquidity.len(),
        4,
        "Must contain exactly 4 liquidity topics (including univ2_sync)"
    );
    // Signature: Mint(address,address,int24,int24,uint128,uint256,uint256)
    assert_eq!(
        cfg.liquidity.get("univ3_mint").unwrap(),
        "0x7a53080ba414158be7ec69b987b5fb7d07dee101fe85488f0853ae16239d0bde"
    );
    // Signature: Burn(address,int24,int24,uint128,uint256,uint256)
    assert_eq!(
        cfg.liquidity.get("univ3_burn").unwrap(),
        "0x0c396cd989a39f4459b5fa1aed6a9a8dcdbc45908acfd67e028cd568da98982c"
    );
    // Signature: ModifyLiquidity(bytes32,address,int24,int24,int256,bytes32)
    assert_eq!(
        cfg.liquidity.get("univ4_modify_liquidity").unwrap(),
        "0xf208f4912782fd25c7f114ca3723a2d5dd6f3bcc3ac8db5af63baa85f711d5ec"
    );
    // Signature: Sync(uint112,uint112)
    assert_eq!(
        cfg.liquidity.get("univ2_sync").unwrap(),
        "0x1c411e9a96e071241c2f21f7726b17ae89e3cab4c78be50e062b03a9fffbbad1"
    );

    // 3. Pools group (includes 2 AMM pool initializers + 9 Morpho Blue event topics)
    assert_eq!(
        cfg.pools.len(),
        11,
        "Must contain exactly 11 pool topics (2 AMM + 9 Morpho)"
    );
    // Signature: PoolCreated(address,address,uint24,int24,address)
    assert_eq!(
        cfg.pools.get("univ3_pool_created").unwrap(),
        "0x783cca1c0412dd0d695e784568c96da2e9c22ff989357a2e8b1d9b2b4e6b7118"
    );
    // Signature: Initialize(bytes32,address,address,uint24,int24,address,uint160,int24)
    assert_eq!(
        cfg.pools.get("univ4_initialize").unwrap(),
        "0xdd466e674ea557f56295e2d0218a125ea4b4f0f6f3307b95f85e6110838d6438"
    );
    // Signature: CreateMarket(bytes32,(address,address,address,address,uint256))
    assert_eq!(
        cfg.pools.get("morpho_create_market").unwrap(),
        "0xac4b2400f169220b0c0afdde7a0b32e775ba727ea1cb30b35f935cdaab8683ac"
    );
    // Signature: Borrow(bytes32,address,address,address,uint256,uint256)
    assert_eq!(
        cfg.pools.get("morpho_borrow").unwrap(),
        "0x570954540bed6b1304a87dfe815a5eda4a648f7097a16240dcd85c9b5fd42a43"
    );
    // Signature: Repay(bytes32,address,address,uint256,uint256)
    assert_eq!(
        cfg.pools.get("morpho_repay").unwrap(),
        "0x52acb05cebbd3cd39715469f22afbf5a17496295ef3bc9bb5944056c63ccaa09"
    );
    // Signature: Supply(bytes32,address,address,uint256,uint256)
    assert_eq!(
        cfg.pools.get("morpho_supply").unwrap(),
        "0xedf8870433c83823eb071d3df1caa8d008f12f6440918c20d75a3602cda30fe0"
    );
    // Signature: Withdraw(bytes32,address,address,address,uint256,uint256)
    assert_eq!(
        cfg.pools.get("morpho_withdraw").unwrap(),
        "0xa56fc0ad5702ec05ce63666221f796fb62437c32db1aa1aa075fc6484cf58fbf"
    );
    // Signature: SupplyCollateral(bytes32,address,address,uint256)
    assert_eq!(
        cfg.pools.get("morpho_supply_collateral").unwrap(),
        "0xa3b9472a1399e17e123f3c2e6586c23e504184d504de59cdaa2b375e880c6184"
    );
    // Signature: WithdrawCollateral(bytes32,address,address,address,uint256)
    assert_eq!(
        cfg.pools.get("morpho_withdraw_collateral").unwrap(),
        "0xe80ebd7cc9223d7382aab2e0d1d6155c65651f83d53c8b9b06901d167e321142"
    );
    // Signature: Liquidate(bytes32,address,address,uint256,uint256,uint256,uint256,uint256)
    assert_eq!(
        cfg.pools.get("morpho_liquidate").unwrap(),
        "0xa4946ede45d0c6f06a0f5ce92c9ad3b4751452d2fe0e25010783bcab57a67e41"
    );
    // Signature: FlashLoan(address,address,uint256)
    assert_eq!(
        cfg.pools.get("morpho_flash_loan").unwrap(),
        "0xc76f1b4fe4396ac07a9fa55a415d4ca430e72651d37d3401f3bed7cb13fc4f12"
    );

    // 4. Combined topics
    let all = cfg.all_topics();
    assert_eq!(
        all.len(),
        19,
        "Must contain exactly 19 active topics across swaps, liquidity, pools"
    );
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
