use rh_ats::feed::{
    RETENTION_48_HOURS_MS, compute_frame_hash, is_within_retention, merge_http_headers,
};
use rh_ats::models::{Amount, TokenId};
use rh_ats::radar::{
    DislocationEpisode, OpportunityRadarTracker, PoolCategory, PoolMetadata, PoolSwapState,
};
use ruint::aliases::U256;

fn make_pool_meta(addr: &str, fee_bps: u32, cat: PoolCategory) -> PoolMetadata {
    PoolMetadata::new(
        addr,
        TokenId::new(4663, "0x4200000000000000000000000000000000000006").unwrap(),
        TokenId::new(4663, "0x2c03d64e101735a703bc7d7f7fa083ee91e5d326").unwrap(),
        fee_bps,
        10,
        None,
        Some(18),
        Some(18),
        cat,
    )
}

#[test]
fn audit10_phase2_reproducibility_test() {
    let p_a = "0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca";
    let p_b = "0x7e51b5caa723dbfbec8c849933d88c27d536809c8fd7ac417512415ef179f7e4";

    let run_tracker = || -> Vec<DislocationEpisode> {
        let mut tracker = OpportunityRadarTracker::new();
        tracker.register_pool(make_pool_meta(p_a, 5, PoolCategory::Mainstream));
        tracker.register_pool(make_pool_meta(p_b, 10, PoolCategory::Mainstream));

        let base_sqrt = U256::from(4148643009262750100468692u128);
        let dislocated_sqrt = U256::from(4190000000000000000000000u128);

        // Block 100: open episode
        tracker.observe_swap(PoolSwapState {
            pool_address: p_a.to_string(),
            block_number: 100,
            tx_hash: "0xtx1".to_string(),
            sender: "0xuser1".to_string(),
            recipient: "0xuser1".to_string(),
            sqrt_price_x96: Amount::new(base_sqrt).unwrap(),
            liquidity: 10_000_000_000_000_000_000,
            tick: -78000,
            timestamp_ms: 1000,
        });
        tracker.observe_swap(PoolSwapState {
            pool_address: p_b.to_string(),
            block_number: 100,
            tx_hash: "0xtx2".to_string(),
            sender: "0xuser2".to_string(),
            recipient: "0xuser2".to_string(),
            sqrt_price_x96: Amount::new(dislocated_sqrt).unwrap(),
            liquidity: 10_000_000_000_000_000_000,
            tick: -77800,
            timestamp_ms: 1000,
        });
        tracker.finalize_block(100, 1000).unwrap();

        // Block 101: continue episode
        tracker.observe_swap(PoolSwapState {
            pool_address: p_a.to_string(),
            block_number: 101,
            tx_hash: "0xtx3".to_string(),
            sender: "0xuser1".to_string(),
            recipient: "0xuser1".to_string(),
            sqrt_price_x96: Amount::new(base_sqrt).unwrap(),
            liquidity: 10_000_000_000_000_000_000,
            tick: -78000,
            timestamp_ms: 1020,
        });
        tracker.observe_swap(PoolSwapState {
            pool_address: p_b.to_string(),
            block_number: 101,
            tx_hash: "0xtx4".to_string(),
            sender: "0xuser2".to_string(),
            recipient: "0xuser2".to_string(),
            sqrt_price_x96: Amount::new(dislocated_sqrt).unwrap(),
            liquidity: 10_000_000_000_000_000_000,
            tick: -77800,
            timestamp_ms: 1020,
        });
        tracker.finalize_block(101, 1020).unwrap();

        // Block 102: close episode (aligned price)
        tracker.observe_swap(PoolSwapState {
            pool_address: p_a.to_string(),
            block_number: 102,
            tx_hash: "0xtx5".to_string(),
            sender: "0xcloser".to_string(),
            recipient: "0xcloser".to_string(),
            sqrt_price_x96: Amount::new(base_sqrt).unwrap(),
            liquidity: 10_000_000_000_000_000_000,
            tick: -78000,
            timestamp_ms: 1040,
        });
        tracker.observe_swap(PoolSwapState {
            pool_address: p_b.to_string(),
            block_number: 102,
            tx_hash: "0xtx6".to_string(),
            sender: "0xcloser".to_string(),
            recipient: "0xcloser".to_string(),
            sqrt_price_x96: Amount::new(base_sqrt).unwrap(),
            liquidity: 10_000_000_000_000_000_000,
            tick: -78000,
            timestamp_ms: 1040,
        });
        tracker.finalize_block(102, 1040).unwrap();

        tracker.completed_episodes().to_vec()
    };

    let run1 = run_tracker();
    let run2 = run_tracker();

    assert_eq!(run1.len(), 1, "Must produce exactly 1 episode");
    assert_eq!(run2.len(), 1);
    assert_eq!(
        serde_json::to_string(&run1).unwrap(),
        serde_json::to_string(&run2).unwrap(),
        "Recalculating from raw logs must produce identical output"
    );
    assert_eq!(run1[0].open_block, 100);
    assert_eq!(run1[0].close_block, Some(102));
    assert_eq!(run1[0].duration_blocks, 2);
    assert_eq!(run1[0].closer_address.as_deref(), Some("0xcloser"));
}

#[test]
fn audit10_phase2_mutation_test_subsequent_episodes_only() {
    let p_a = "0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca";
    let p_b = "0x7e51b5caa723dbfbec8c849933d88c27d536809c8fd7ac417512415ef179f7e4";

    let run_tracker_with_future_price = |future_price_sqrt: U256| -> Vec<DislocationEpisode> {
        let mut tracker = OpportunityRadarTracker::new();
        tracker.register_pool(make_pool_meta(p_a, 5, PoolCategory::Mainstream));
        tracker.register_pool(make_pool_meta(p_b, 10, PoolCategory::Mainstream));

        let base_sqrt = U256::from(4148643009262750100468692u128);
        let ep1_dislocated = U256::from(4190000000000000000000000u128);

        // Episode 1 (blocks 50 - 52): constant across both runs
        tracker.observe_swap(PoolSwapState {
            pool_address: p_a.to_string(),
            block_number: 50,
            tx_hash: "0xtx50_a".to_string(),
            sender: "0xuser".to_string(),
            recipient: "0xuser".to_string(),
            sqrt_price_x96: Amount::new(base_sqrt).unwrap(),
            liquidity: 10_000_000_000_000_000_000,
            tick: -78000,
            timestamp_ms: 500,
        });
        tracker.observe_swap(PoolSwapState {
            pool_address: p_b.to_string(),
            block_number: 50,
            tx_hash: "0xtx50_b".to_string(),
            sender: "0xuser".to_string(),
            recipient: "0xuser".to_string(),
            sqrt_price_x96: Amount::new(ep1_dislocated).unwrap(),
            liquidity: 10_000_000_000_000_000_000,
            tick: -77800,
            timestamp_ms: 500,
        });
        tracker.finalize_block(50, 500).unwrap();

        // Close Episode 1 at block 52
        tracker.observe_swap(PoolSwapState {
            pool_address: p_a.to_string(),
            block_number: 52,
            tx_hash: "0xtx52_a".to_string(),
            sender: "0xcloser1".to_string(),
            recipient: "0xcloser1".to_string(),
            sqrt_price_x96: Amount::new(base_sqrt).unwrap(),
            liquidity: 10_000_000_000_000_000_000,
            tick: -78000,
            timestamp_ms: 520,
        });
        tracker.observe_swap(PoolSwapState {
            pool_address: p_b.to_string(),
            block_number: 52,
            tx_hash: "0xtx52_b".to_string(),
            sender: "0xcloser1".to_string(),
            recipient: "0xcloser1".to_string(),
            sqrt_price_x96: Amount::new(base_sqrt).unwrap(),
            liquidity: 10_000_000_000_000_000_000,
            tick: -78000,
            timestamp_ms: 520,
        });
        tracker.finalize_block(52, 520).unwrap();

        // Episode 2 in future block 80: uses mutated future_price_sqrt
        tracker.observe_swap(PoolSwapState {
            pool_address: p_a.to_string(),
            block_number: 80,
            tx_hash: "0xtx80_a".to_string(),
            sender: "0xuser".to_string(),
            recipient: "0xuser".to_string(),
            sqrt_price_x96: Amount::new(base_sqrt).unwrap(),
            liquidity: 10_000_000_000_000_000_000,
            tick: -78000,
            timestamp_ms: 800,
        });
        tracker.observe_swap(PoolSwapState {
            pool_address: p_b.to_string(),
            block_number: 80,
            tx_hash: "0xtx80_b".to_string(),
            sender: "0xuser".to_string(),
            recipient: "0xuser".to_string(),
            sqrt_price_x96: Amount::new(future_price_sqrt).unwrap(),
            liquidity: 10_000_000_000_000_000_000,
            tick: -77700,
            timestamp_ms: 800,
        });
        tracker.finalize_block(80, 800).unwrap();

        // Close Episode 2 at block 85
        tracker.observe_swap(PoolSwapState {
            pool_address: p_a.to_string(),
            block_number: 85,
            tx_hash: "0xtx85_a".to_string(),
            sender: "0xcloser2".to_string(),
            recipient: "0xcloser2".to_string(),
            sqrt_price_x96: Amount::new(base_sqrt).unwrap(),
            liquidity: 10_000_000_000_000_000_000,
            tick: -78000,
            timestamp_ms: 850,
        });
        tracker.observe_swap(PoolSwapState {
            pool_address: p_b.to_string(),
            block_number: 85,
            tx_hash: "0xtx85_b".to_string(),
            sender: "0xcloser2".to_string(),
            recipient: "0xcloser2".to_string(),
            sqrt_price_x96: Amount::new(base_sqrt).unwrap(),
            liquidity: 10_000_000_000_000_000_000,
            tick: -78000,
            timestamp_ms: 850,
        });
        tracker.finalize_block(85, 850).unwrap();

        tracker.completed_episodes().to_vec()
    };

    let p1 = U256::from(4250000000000000000000000u128);
    let p2 = U256::from(4300000000000000000000000u128);

    let ep_set1 = run_tracker_with_future_price(p1);
    let ep_set2 = run_tracker_with_future_price(p2);

    assert_eq!(ep_set1.len(), 2);
    assert_eq!(ep_set2.len(), 2);

    // Episode 1 (prior episode) must be completely identical between both runs!
    assert_eq!(
        serde_json::to_string(&ep_set1[0]).unwrap(),
        serde_json::to_string(&ep_set2[0]).unwrap(),
        "Mutating a future block price must not affect prior episodes"
    );

    // Episode 2 (subsequent episode) must reflect the mutation!
    assert_ne!(
        ep_set1[1].peak_excess_bps, ep_set2[1].peak_excess_bps,
        "Mutating a future block price must affect the subsequent episode"
    );
}

#[test]
fn audit10_phase2_duplicate_header_rfc7230_handling() {
    let raw_headers = vec![
        ("Server", "cloudflare"),
        ("Server-Timing", "cfL4;desc=\"?proto=TCP&rtt=123\""),
        ("Arbitrum-Feed-Client-Version", "2"),
        ("Server-Timing", "cfEdge;desc=\"origin\""),
        ("Content-Type", "application/octet-stream"),
    ];

    let merged = merge_http_headers(raw_headers);
    assert_eq!(merged.get("server").unwrap(), "cloudflare");
    assert_eq!(merged.get("arbitrum-feed-client-version").unwrap(), "2");
    // Duplicate server-timing headers must be merged with ", "
    let timing = merged.get("server-timing").unwrap();
    assert!(
        timing.contains("cfL4") && timing.contains("cfEdge"),
        "Duplicate headers must be concatenated: {timing}"
    );
    assert_eq!(
        timing,
        "cfL4;desc=\"?proto=TCP&rtt=123\", cfEdge;desc=\"origin\""
    );
}

#[test]
fn audit10_phase2_rolling_retention_check() {
    let now_ms = 1_700_000_000_000u64;
    // Exactly 48 hours ago
    let exactly_48h_ms = now_ms - RETENTION_48_HOURS_MS;
    assert!(is_within_retention(exactly_48h_ms, now_ms));

    // 1 hour ago
    let recent_ms = now_ms - (3600 * 1000);
    assert!(is_within_retention(recent_ms, now_ms));

    // 49 hours ago (expired)
    let expired_ms = now_ms - (49 * 3600 * 1000);
    assert!(!is_within_retention(expired_ms, now_ms));
}

#[test]
fn audit10_phase2_frame_hash_computation() {
    let frame_a = b"Arbitrum Nitro Feed Frame 12345";
    let hash_a = compute_frame_hash(frame_a);
    assert_eq!(hash_a.len(), 64);

    let frame_b = b"Arbitrum Nitro Feed Frame 12346";
    let hash_b = compute_frame_hash(frame_b);
    assert_ne!(hash_a, hash_b);
}
