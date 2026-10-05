use rh_preexec::metrics::MetricsSummary;
use std::fs;
use std::path::PathBuf;
use std::process::Command;
use tempfile::tempdir;

#[test]
fn test_replay_with_synthetic_fixtures() {
    let out_dir = tempdir().expect("tempdir failed");
    let out_path = out_dir.path().to_path_buf();

    let manifest_dir = PathBuf::from(env!("CARGO_MANIFEST_DIR"));
    let fixtures_dir = manifest_dir.join("tests").join("fixtures");
    let feed_frames = fixtures_dir.join("synthetic_feed_frames.jsonl");
    let node_logs = fixtures_dir.join("synthetic_node_logs.jsonl");
    let prestate_diffs = fixtures_dir.join("synthetic_prestate_diff.json");
    let addresses_file = fixtures_dir.join("synthetic_watchlist.json");

    assert!(feed_frames.exists(), "feed_frames must exist");
    assert!(node_logs.exists(), "node_logs must exist");
    assert!(prestate_diffs.exists(), "prestate_diffs must exist");
    assert!(addresses_file.exists(), "addresses_file must exist");

    // Run replay via cargo run or by calling the bin directly
    let bin_path = env!("CARGO_BIN_EXE_rh-preexec");
    let status = Command::new(bin_path)
        .arg("replay")
        .arg("--feed-frames")
        .arg(&feed_frames)
        .arg("--node-logs")
        .arg(&node_logs)
        .arg("--prestate-diffs")
        .arg(&prestate_diffs)
        .arg("--addresses-file")
        .arg(&addresses_file)
        .arg("--out")
        .arg(&out_path)
        .arg("--chain-id")
        .arg("4663")
        .status()
        .expect("failed to execute rh-preexec replay");

    assert!(status.success(), "rh-preexec replay should exit with 0");

    let summary_path = out_path.join("summary.json");
    assert!(summary_path.exists(), "summary.json must be generated");

    let summary_content = fs::read_to_string(&summary_path).expect("failed to read summary.json");
    let summary: MetricsSummary =
        serde_json::from_str(&summary_content).expect("invalid summary.json JSON");
    assert!(summary.total_simulated_blocks > 0, "must simulate blocks");
    assert_eq!(summary.matched_logs, 4, "all 4 synthetic node logs should match");
    assert_eq!(summary.mismatched_logs, 0, "mismatches should be 0");
    assert_eq!(summary.match_rate_pct, 100.0, "match rate should be 100%");
    assert_eq!(summary.state_source_effective, "replay_diff");
}
