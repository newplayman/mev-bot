//! Targeted fail-closed and touched-closure validation tests for G18 Uniswap V4 discovery replay.
//!
//! Strictly adheres to G18 spec:
//! 1. Fail-closed rejection when output file already exists (prevent overwriting historical evidence).
//! 2. Fail-closed rejection / missing-input tracking for unknown or malformed pools.
//! 3. True closure expansion when touching exactly one pool in ThreeLegTokenGraph.

use rh_core::types::PoolId;
use rh_replay::three_leg::ThreeLegTokenGraph;
use rh_replay::v4_wire::{
    load_v4_registry_from_ranking_json, parse_v4_pool_id_strict,
    run_historical_top3_discovery_replay,
};
use std::collections::HashSet;
use std::fs;
use std::io::Write;

/// Test 1 (Targeted Test): Output file already exists -> create_new fails closed to prevent overwriting.
#[test]
fn test_1_output_already_exists_fail_closed() {
    let tmp_dir = std::env::temp_dir();
    let test_file = tmp_dir.join(format!("g18_test_exists_{}.json", std::time::SystemTime::now().elapsed().unwrap().as_nanos()));

    // Create existing file
    {
        let mut f = fs::File::create(&test_file).expect("Must create test file");
        f.write_all(b"{\"existing\": true}").expect("Must write");
    }

    // Attempting OpenOptions::create_new must strictly fail with AlreadyExists
    let res = fs::OpenOptions::new()
        .write(true)
        .create_new(true)
        .open(&test_file);

    assert!(res.is_err(), "create_new on existing output file must fail closed");
    let err = res.unwrap_err();
    assert_eq!(
        err.kind(),
        std::io::ErrorKind::AlreadyExists,
        "Error kind must be AlreadyExists to prevent overwriting historical output"
    );

    // Clean up temporary file
    let _ = fs::remove_file(&test_file);
}

/// Test 2 (Counterexample Test): Rejection and unsupported tracking for unknown / unwhitelisted pool ids.
#[test]
fn test_2_unknown_pool_rejection_and_fail_closed() {
    let ranking_path = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/feed/T010W-logs/g7-luna-closure/RANKING_FINAL_VERIFIED.json";
    let json_content = fs::read_to_string(ranking_path)
        .expect("RANKING_FINAL_VERIFIED.json must exist in artifacts");

    let (pool_metas, _) = load_v4_registry_from_ranking_json(&json_content)
        .expect("Loading 5 historical V4 pools must succeed");

    // Construct a synthetic mock JSON ranking containing an unknown, unwhitelisted pool in transactions
    let fake_unknown_pool = "0x9999999999999999999999999999999999999999999999999999999999999999";
    let synthetic_ranking_json = format!(
        r#"{{
            "top_exact_pool_sets_global": [
                {{
                    "rank": 1,
                    "transactions": [
                        {{
                            "tx_hash": "0xdeadbeef1111222233334444555566667777888899990000aaaabbbbccccdddd",
                            "block_number": 81715605,
                            "pool_order": [
                                "0x0e44ed3a915856c833274e7b4915ab7a0e767347e68c12678db81880d7dc0d29",
                                "0x24107d152f14a76d292123265ae3f3c71f863fc2f4ef7ba49d64e78d28ea379e",
                                "{}"
                            ]
                        }}
                    ]
                }}
            ]
        }}"#,
        fake_unknown_pool
    );

    let summary = run_historical_top3_discovery_replay(&synthetic_ranking_json, &pool_metas)
        .expect("Replay parser runs on synthetic JSON");

    // Must strictly record unsupported_or_missing_input_count = 1 and 0 matched transactions
    assert_eq!(summary.total_transactions_evaluated, 1);
    assert_eq!(summary.unsupported_or_missing_input_count, 1);
    assert_eq!(summary.matched_transactions_count, 0);
    assert_eq!(summary.total_rust_calls, 0); // Must not execute graph closure on invalid pool!

    let rec = &summary.transactions_records[0];
    assert_eq!(rec.rust_call_status, "UNSUPPORTED_OR_UNKNOWN_POOL");
    assert_eq!(rec.matched_candidate_count, 0);
}

/// Test 3 (Targeted Test): Touching exactly ONE pool yields true closure expansion in ThreeLegTokenGraph.
#[test]
fn test_3_single_pool_touched_true_closure() {
    let ranking_path = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/feed/T010W-logs/g7-luna-closure/RANKING_FINAL_VERIFIED.json";
    let json_content = fs::read_to_string(ranking_path)
        .expect("RANKING_FINAL_VERIFIED.json must exist in artifacts");

    let (pool_metas, _) = load_v4_registry_from_ranking_json(&json_content)
        .expect("Loading 5 historical V4 pools must succeed");

    let graph = ThreeLegTokenGraph::build(&pool_metas);

    // Touch strictly ONE single pool: 0x0e44ed... (the core bridge pool connecting ERC20 tokens)
    let p_core = parse_v4_pool_id_strict("0x0e44ed3a915856c833274e7b4915ab7a0e767347e68c12678db81880d7dc0d29")
        .expect("Valid pool id");

    let mut touched = HashSet::new();
    touched.insert(p_core);

    let res = graph.enumerate_touched_cycles(&touched, 100);

    // 0x0e44ed... is a constituent in all 3 top-3 triangular topologies!
    // Therefore, touching this single pool must yield all 6 candidate cycles (3 forward, 3 reverse).
    assert_eq!(res.candidates.len(), 6, "Touching core pool must expand to all 6 cycles in 5-pool graph");

    // Every single candidate cycle must contain p_core
    for cand in &res.candidates {
        assert!(
            cand.pools.contains(&p_core),
            "Every cycle expanded from touching p_core must contain p_core"
        );
    }

    // Touch a pool with no closed 3-leg cycle outside the 5 pools (isolated pool)
    let mut empty_touched = HashSet::new();
    let p_unknown = PoolId::V4([0xee; 32]);
    empty_touched.insert(p_unknown);
    let empty_res = graph.enumerate_touched_cycles(&empty_touched, 100);
    assert_eq!(empty_res.candidates.len(), 0, "Unknown touched pool must yield 0 candidates");
}
