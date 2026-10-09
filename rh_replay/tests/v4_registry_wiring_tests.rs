use rh_core::types::PoolId;
use rh_replay::v4_wire::{
    load_v4_registry_from_ranking_json, parse_v4_pool_id_strict, run_v4_offline_diagnostics,
    validate_and_convert_v4_pool, V4PoolKeyRaw, V4WireError,
};
use std::fs;

/// Test 1: typedV4/bytes32 pool identifier parsing and Native ETH address (0x0) validity.
#[test]
fn test_1_typed_v4_bytes32_and_native0() {
    let raw = V4PoolKeyRaw {
        pool: "0x24107d152f14a76d292123265ae3f3c71f863fc2f4ef7ba49d64e78d28ea379e".to_string(),
        token0: "0x0000000000000000000000000000000000000000".to_string(),
        token1: "0x5fc5360d0400a0fd4f2af552add042d716f1d168".to_string(),
        fee: 100,
        tick_spacing: Some(1),
        tick_spacing_camel: None,
        hooks: Some("0x0000000000000000000000000000000000000000".to_string()),
        venue: Some("uniswap_v4".to_string()),
        is_v4: Some(true),
        status: Some("RESOLVED".to_string()),
    };

    let (pid, meta) = validate_and_convert_v4_pool(&raw).expect("Valid V4 pool with native0 must succeed");

    // 1. PoolId must be strictly PoolId::V4([u8; 32])
    match pid {
        PoolId::V4(bytes) => {
            assert_eq!(bytes.len(), 32);
            assert_eq!(
                pid.to_hex(),
                "0x24107d152f14a76d292123265ae3f3c71f863fc2f4ef7ba49d64e78d28ea379e"
            );
        }
        PoolId::Address(_) => panic!("Expected PoolId::V4, got PoolId::Address"),
    }

    // 2. Token0 must be valid 20-byte native zero address
    assert_eq!(meta.token0, [0u8; 20]);
    assert_ne!(meta.token1, [0u8; 20]);
    assert!(meta.token0 < meta.token1);

    // 3. Static metadata properties strictly preserved
    assert_eq!(meta.fee, Some(100));
    assert_eq!(meta.tick_spacing, Some(1));
    assert_eq!(meta.hooks, Some([0u8; 20]));
    assert!(meta.is_v4);
    assert!(!meta.is_v3);
}

/// Test 2: Top3 topology mapping into ThreeLegTokenGraph, rotational dedup and reverse retention.
#[test]
fn test_2_top3_topology_and_rotational_dedup_reverse_retention() {
    let ranking_path = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/feed/T010W-logs/g7-luna-closure/RANKING_FINAL_VERIFIED.json";
    let json_content = fs::read_to_string(ranking_path)
        .expect("RANKING_FINAL_VERIFIED.json must exist in artifacts");

    let pool_metas = load_v4_registry_from_ranking_json(&json_content)
        .expect("Loading 5 historical V4 pools must succeed");

    // Must load exactly 5 pools
    assert_eq!(pool_metas.len(), 5);

    // Run offline diagnostics which builds ThreeLegTokenGraph and enumerates cycles
    let diag = run_v4_offline_diagnostics(&pool_metas);

    // Tokens involved: native(0), 0x3458e0..., 0x5fc536... -> exactly 3 tokens
    assert_eq!(diag.total_unique_tokens, 3);

    // Must yield strictly 6 directed candidate routes and 3 unique pool sets (Top1, Top2, Top3)
    assert_eq!(diag.total_candidate_cycles, 6);
    assert_eq!(diag.total_unique_pool_sets, 3);

    // Group candidates by their set of pools
    let mut pool_set_to_routes: std::collections::HashMap<Vec<String>, Vec<bool>> = std::collections::HashMap::new();
    for route in &diag.cycles {
        // Must be a closed cycle
        assert_eq!(route.tokens[0], route.tokens[3]);
        // All 3 pools must be distinct
        assert_ne!(route.pools[0], route.pools[1]);
        assert_ne!(route.pools[1], route.pools[2]);
        assert_ne!(route.pools[0], route.pools[2]);

        let mut sorted_pids: Vec<String> = route.pools.iter().map(|p| p.to_hex()).collect();
        sorted_pids.sort();
        pool_set_to_routes.entry(sorted_pids).or_default().push(route.is_reverse);
    }

    assert_eq!(pool_set_to_routes.len(), 3);
    for (pset, is_rev_list) in &pool_set_to_routes {
        assert_eq!(
            is_rev_list.len(),
            2,
            "Pool set {:?} must have exactly 2 routes (one forward, one reverse)",
            pset
        );
        let has_forward = is_rev_list.contains(&false);
        let has_reverse = is_rev_list.contains(&true);
        assert!(has_forward, "Forward direction must be present");
        assert!(has_reverse, "Reverse direction must be retained");
    }

    // Dynamic state is absent -> fail-closed metrics
    assert_eq!(diag.qualified_quotes_count, 0);
    assert!(!diag.send_allowed);
    assert_eq!(diag.state_readiness, "NOT_READY");
}

/// Test 3: Fail-closed rejections for malformed metadata (duplicate pool, non-zero hooks, bad token order).
#[test]
fn test_3_failclosed_rejections_for_malformed_inputs() {
    // Case A: Non-zero hook rejected
    let raw_bad_hook = V4PoolKeyRaw {
        pool: "0x0e44ed3a915856c833274e7b4915ab7a0e767347e68c12678db81880d7dc0d29".to_string(),
        token0: "0x0000000000000000000000000000000000000000".to_string(),
        token1: "0x5fc5360d0400a0fd4f2af552add042d716f1d168".to_string(),
        fee: 500,
        tick_spacing: Some(10),
        tick_spacing_camel: None,
        hooks: Some("0x1111111111111111111111111111111111111111".to_string()),
        venue: Some("uniswap_v4".to_string()),
        is_v4: Some(true),
        status: Some("RESOLVED".to_string()),
    };
    match validate_and_convert_v4_pool(&raw_bad_hook) {
        Err(V4WireError::NonZeroHookNotSupported { hook, .. }) => {
            assert!(hook.contains("11111111"));
        }
        other => panic!("Expected NonZeroHookNotSupported, got {:?}", other),
    }

    // Case B: Token order inverted (token0 >= token1) rejected
    let raw_inverted_tokens = V4PoolKeyRaw {
        pool: "0x0e44ed3a915856c833274e7b4915ab7a0e767347e68c12678db81880d7dc0d29".to_string(),
        token0: "0x5fc5360d0400a0fd4f2af552add042d716f1d168".to_string(),
        token1: "0x0000000000000000000000000000000000000000".to_string(),
        fee: 500,
        tick_spacing: Some(10),
        tick_spacing_camel: None,
        hooks: Some("0x0000000000000000000000000000000000000000".to_string()),
        venue: Some("uniswap_v4".to_string()),
        is_v4: Some(true),
        status: Some("RESOLVED".to_string()),
    };
    match validate_and_convert_v4_pool(&raw_inverted_tokens) {
        Err(V4WireError::TokenOrderInvalid { .. }) => {}
        other => panic!("Expected TokenOrderInvalid, got {:?}", other),
    }

    // Case C: Duplicate tokens in same pool rejected
    let raw_duplicate_tokens = V4PoolKeyRaw {
        pool: "0x0e44ed3a915856c833274e7b4915ab7a0e767347e68c12678db81880d7dc0d29".to_string(),
        token0: "0x5fc5360d0400a0fd4f2af552add042d716f1d168".to_string(),
        token1: "0x5fc5360d0400a0fd4f2af552add042d716f1d168".to_string(),
        fee: 500,
        tick_spacing: Some(10),
        tick_spacing_camel: None,
        hooks: None,
        venue: Some("uniswap_v4".to_string()),
        is_v4: Some(true),
        status: Some("RESOLVED".to_string()),
    };
    match validate_and_convert_v4_pool(&raw_duplicate_tokens) {
        Err(V4WireError::DuplicateTokens { .. }) => {}
        other => panic!("Expected DuplicateTokens, got {:?}", other),
    }

    // Case D: Invalid bytes32 PoolId length rejected
    assert!(parse_v4_pool_id_strict("0x1234").is_err());
}
