use rh_replay::config::Config;
use rh_replay::replay::run_replay;
use std::fs::File;
use std::path::PathBuf;
use tempfile::tempdir;

#[test]
fn test_replay_with_fixture() {
    let manifest_dir = PathBuf::from(env!("CARGO_MANIFEST_DIR"));
    let fixtures_dir = manifest_dir.join("tests").join("fixtures");

    let corpus_path = fixtures_dir.join("test_corpus.jsonl");
    let oracle_path = fixtures_dir.join("test_oracle.jsonl");
    let watchlist_path = fixtures_dir.join("test_watchlist.json");

    let tmp = tempdir().expect("create temp dir");
    let out_dir = tmp.path().join("report");

    let config = Config {
        corpus: corpus_path,
        oracle: Some(oracle_path),
        watchlist: watchlist_path,
        out: out_dir.clone(),
        min_pool_usd_volume: 1000.0,
        max_mismatches: 200,
        ..Default::default()
    };

    let stats = run_replay(&config).expect("replay execution");

    assert_eq!(stats.logs_total, 4);
    assert_eq!(stats.logs_compared, 4);
    assert_eq!(stats.applied_matches, 4);
    assert_eq!(stats.applied_mismatches, 0);
    assert_eq!(stats.fee_or_liquidity_events, 1);
    assert_eq!(stats.skip_reason_matches, 1);
    assert_eq!(stats.signal_exact_matches, 4);
    assert_eq!(stats.signal_mismatches, 0);

    // Verify reports on disk
    let summary_file = out_dir.join("summary.json");
    let mismatches_file = out_dir.join("mismatches.jsonl");

    assert!(summary_file.exists(), "summary.json should exist");
    assert!(mismatches_file.exists(), "mismatches.jsonl should exist");

    let summary_val: serde_json::Value =
        serde_json::from_reader(File::open(summary_file).unwrap()).unwrap();
    assert_eq!(summary_val["logs_compared"], 4);
    assert_eq!(summary_val["applied_matches"], 4);
}
