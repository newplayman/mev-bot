use rh_preexec::fixture::run_fixture_check;
use std::path::PathBuf;

#[test]
fn test_fixture_exact_regression_2blocks() {
    let manifest_dir = PathBuf::from(env!("CARGO_MANIFEST_DIR"));
    let fixture_path = manifest_dir.join("tests/fixtures/p5_sample_2blocks.jsonl.gz");
    assert!(
        fixture_path.exists(),
        "Fixture file missing: {}",
        fixture_path.display()
    );

    let summary = run_fixture_check(&fixture_path, None)
        .expect("fixture check execution should succeed");

    assert_eq!(
        summary.total_blocks, 2,
        "Fixture must contain exactly 2 blocks"
    );
    assert!(
        summary.non_internal_txs > 0,
        "Fixture must contain non-internal transactions"
    );
    assert_eq!(
        summary.non_internal_status_match_pct, 100.0,
        "Status match must be 100%"
    );
    assert_eq!(
        summary.non_internal_log_match_pct, 100.0,
        "Log exact match must be 100%"
    );
    for (t, stats) in &summary.by_tx_type {
        assert!(
            stats.top_first_diff_reasons.is_empty(),
            "Type {} had diff reasons: {:?}",
            t,
            stats.top_first_diff_reasons
        );
    }
}
