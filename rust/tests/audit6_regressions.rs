use rh_ats::evidence::{
    BoundaryProof, HorizonStateObservation, HorizonStateSelector, SelectionStrategy,
};
use rh_ats::request::Anchor;

fn initial() -> HorizonStateObservation {
    let anchor = Anchor {
        chain_id: 4663,
        block_number: 100,
        block_hash: format!("0x{}", "ab".repeat(32)),
        complete_prefix: true,
    };
    HorizonStateObservation {
        boundary_proof: Some(BoundaryProof {
            feed_block_number: anchor.block_number,
            feed_block_hash: anchor.block_hash.clone(),
            complete_prefix: true,
            covered_through_ms: 1100,
            source_agreement: "SYNTHETIC_TEST".into(),
        }),
        anchor,
        state_time_ms: 1000,
        received_at_ms: 1000,
        validated_at_ms: 1100,
        computed_at_ms: 1100,
        reconstructed_at_ms: None,
        boot_id: "audit6-boot".into(),
        gap: false,
        net_profit: Some(950_000),
        explicit_reason: None,
        source_provenance: Some("SYNTHETIC_TEST".into()),
        source_resolution: Some("SYNTHETIC_1MS".into()),
        timing_uncertainty_ms: Some(0),
    }
}

#[test]
fn audit6_late_duplicate_must_not_erase_already_known_causal_state() {
    let first = initial();
    let mut selector = HorizonStateSelector::with_observations(vec![first.clone()]);
    let before = selector.select_for_horizon(
        SelectionStrategy::CausalAvailableInformation,
        100,
        1100,
        "audit6-boot",
    );
    assert_eq!(before.status, "OK");
    assert_eq!(before.profit, Some(950_000));

    let mut late = first;
    late.received_at_ms = 5000;
    late.validated_at_ms = 5010;
    late.computed_at_ms = 5010;
    late.reconstructed_at_ms = Some(5010);
    selector.add_observation(late);

    let after = selector.select_for_horizon(
        SelectionStrategy::CausalAvailableInformation,
        100,
        1100,
        "audit6-boot",
    );
    assert_eq!(
        after.status, before.status,
        "A future duplicate must not retroactively erase the original available evidence"
    );
    assert_eq!(after.profit, before.profit);
}

#[test]
fn audit6_fix_must_not_reintroduce_old_profit_after_known_new_gap() {
    let first = initial();
    let mut gap = first.clone();
    gap.anchor.block_number = 101;
    gap.anchor.block_hash = format!("0x{}", "cd".repeat(32));
    gap.state_time_ms = 1050;
    gap.received_at_ms = 1050;
    gap.validated_at_ms = 1060;
    gap.computed_at_ms = 1060;
    gap.gap = true;
    gap.net_profit = None;
    gap.boundary_proof = None;
    gap.explicit_reason = Some("STATE_GAP".into());
    let selector = HorizonStateSelector::with_observations(vec![first, gap]);
    let point = selector.select_for_horizon(
        SelectionStrategy::CausalAvailableInformation,
        100,
        1100,
        "audit6-boot",
    );
    assert_eq!(point.status, "UNKNOWN");
    assert!(point.profit.is_none());
}

fn get_observation_config_path() -> std::path::PathBuf {
    let mut config_path = std::path::PathBuf::from("config/rh-observation.toml");
    if !config_path.exists() && std::path::Path::new("../config/rh-observation.toml").exists() {
        config_path = std::path::PathBuf::from("../config/rh-observation.toml");
    }
    config_path
}

#[tokio::test]
async fn audit6_capture_honors_network_not_authorized() {
    let obs_config_path = get_observation_config_path();
    let out_dir = std::env::temp_dir().join(format!("test-capture-not-run-{}", rh_ats::wall_ms()));
    std::fs::create_dir_all(&out_dir).unwrap();

    let content = std::fs::read_to_string(&obs_config_path).unwrap();
    let db_path = out_dir.join("test_isolated.sqlite");
    let modified = content.replace("data/observation/ats.sqlite", db_path.to_str().unwrap());
    let temp_cfg = out_dir.join("rh-observation.toml");
    std::fs::write(&temp_cfg, modified).unwrap();
    let config_path = temp_cfg;

    let options = rh_ats::capture::CaptureOptions {
        config_path,
        allow_network: false,
        duration_secs: 10,
        max_rpc_requests: 10,
        max_raw_bytes: 1_000_000,
        out_dir,
        run_id: format!("test-capture-not-run-{}", rh_ats::wall_ms()),
        resume_from_manifest: false,
        start_block: None,
        topics_path: None,
    };

    let report = rh_ats::capture::run_capture(options).await.unwrap();
    assert_eq!(report.status, "NOT_RUN");
    assert_eq!(report.stop_reason, "NETWORK_NOT_AUTHORIZED");

    assert!(report.report_dir.join("ACCEPTANCE_CN.md").exists());
    assert!(
        std::fs::read_to_string(report.report_dir.join("ACCEPTANCE_CN.md"))
            .unwrap()
            .starts_with("NOT_RUN: NETWORK_NOT_AUTHORIZED")
    );

    let other_files = [
        "RUN_MANIFEST.json",
        "ENDPOINT_CAPABILITIES.json",
        "CAPTURE_SUMMARY.json",
        "RAW_SEGMENTS.json",
        "GAPS_AND_RECONNECTS.jsonl",
        "BUDGET_USAGE.json",
        "REPLAY_VALIDATION.json",
        "SAMPLE_INDEX.json",
    ];
    for file_name in &other_files {
        let file_path = report.report_dir.join(file_name);
        assert!(
            file_path.exists(),
            "Expected file {} does not exist in {:?}",
            file_name,
            report.report_dir
        );
    }
}

#[tokio::test]
async fn audit6_capture_honors_missing_endpoint_env() {
    let obs_config_path = get_observation_config_path();
    let out_dir =
        std::env::temp_dir().join(format!("test-capture-missing-env-{}", rh_ats::wall_ms()));

    // Ensure ATS_ROBINHOOD_RPC_HTTP is not set (std::env::remove_var("ATS_ROBINHOOD_RPC_HTTP")).
    // In Rust 2024 edition under `#![forbid(unsafe_code)]`, `std::env::remove_var` is an unsafe function.
    // If ATS_ROBINHOOD_RPC_HTTP was set in the environment, fallback to writing a temp config pointing
    // to a definitely-missing environment variable name.
    let content = std::fs::read_to_string(&obs_config_path).unwrap();
    let db_path = out_dir.join("test_isolated.sqlite");
    let mut modified = content.replace("network_authorized = false", "network_authorized = true");
    modified = modified.replace("data/observation/ats.sqlite", db_path.to_str().unwrap());
    if std::env::var("ATS_ROBINHOOD_RPC_HTTP").is_ok() {
        modified = modified.replace(
            "ATS_ROBINHOOD_RPC_HTTP",
            "ATS_ROBINHOOD_RPC_HTTP_DEFINITELY_UNSET_12345",
        );
    }
    let temp_cfg = out_dir.join("rh-observation.toml");
    std::fs::create_dir_all(&out_dir).unwrap();
    std::fs::write(&temp_cfg, modified).unwrap();
    let config_path = temp_cfg;

    let options = rh_ats::capture::CaptureOptions {
        config_path,
        allow_network: true,
        duration_secs: 10,
        max_rpc_requests: 10,
        max_raw_bytes: 1_000_000,
        out_dir,
        run_id: format!("test-capture-missing-env-{}", rh_ats::wall_ms()),
        resume_from_manifest: false,
        start_block: None,
        topics_path: None,
    };

    let report = rh_ats::capture::run_capture(options).await.unwrap();
    assert_eq!(report.status, "BLOCKED_ACCESS");
    assert_eq!(report.stop_reason, "MISSING_ENDPOINT_ENV");

    let all_9_files = [
        "ACCEPTANCE_CN.md",
        "RUN_MANIFEST.json",
        "ENDPOINT_CAPABILITIES.json",
        "CAPTURE_SUMMARY.json",
        "RAW_SEGMENTS.json",
        "GAPS_AND_RECONNECTS.jsonl",
        "BUDGET_USAGE.json",
        "REPLAY_VALIDATION.json",
        "SAMPLE_INDEX.json",
    ];
    for file_name in &all_9_files {
        let file_path = report.report_dir.join(file_name);
        assert!(
            file_path.exists(),
            "Expected file {} does not exist in {:?}",
            file_name,
            report.report_dir
        );
    }

    let acceptance_path = report.report_dir.join("ACCEPTANCE_CN.md");
    let acceptance_content = std::fs::read_to_string(&acceptance_path).unwrap();
    assert!(
        acceptance_content.starts_with("BLOCKED_ACCESS: MISSING_ENDPOINT_ENV"),
        "Expected ACCEPTANCE_CN.md to start with 'BLOCKED_ACCESS: MISSING_ENDPOINT_ENV', got: {}",
        acceptance_content
    );
}

#[test]
fn audit6_capture_offline_segment_replay_validation() {
    use sha2::{Digest, Sha256};
    use std::io::Write;

    let temp_dir = tempfile::tempdir().unwrap();
    let segment_path = temp_dir.path().join("segment_000000.jsonl");

    let payload1 = br#"{"jsonrpc":"2.0","id":1,"result":"0x1237"}"#;
    let hash1 = format!("0x{}", hex::encode(Sha256::digest(payload1)));
    let rec1 = rh_ats::capture::RawRecord {
        run_id: "test-run-replay".to_string(),
        source_id: "test-provider".to_string(),
        connection_id: "conn-1".to_string(),
        boot_id: "boot-test".to_string(),
        local_record_seq: 1,
        received_utc: "2026-09-22T00:00:00.000Z".to_string(),
        received_monotonic_ns: 100_000,
        payload_type: "eth_chainId".to_string(),
        byte_length: payload1.len(),
        payload_hash: hash1,
        segment_id: "segment_000000".to_string(),
        offset: 0,
        parse_status: "SUCCESS".to_string(),
        payload_json: serde_json::from_slice(payload1).ok(),
        raw_body_base64: Some(rh_ats::capture::base64_encode(payload1)),
        request_id: 1,
        method: "eth_chainId".to_string(),
        params_summary: "[]".to_string(),
        http_status: 200,
        error_code: None,
    };

    let line1 = serde_json::to_string(&rec1).unwrap();
    let offset2 = (line1.len() + 1) as u64;

    let payload2 = br#"{"jsonrpc":"2.0","id":2,"result":"0x100"}"#;
    let hash2 = format!("0x{}", hex::encode(Sha256::digest(payload2)));
    let rec2 = rh_ats::capture::RawRecord {
        run_id: "test-run-replay".to_string(),
        source_id: "test-provider".to_string(),
        connection_id: "conn-1".to_string(),
        boot_id: "boot-test".to_string(),
        local_record_seq: 2,
        received_utc: "2026-09-22T00:00:01.000Z".to_string(),
        received_monotonic_ns: 200_000,
        payload_type: "eth_blockNumber".to_string(),
        byte_length: payload2.len(),
        payload_hash: hash2,
        segment_id: "segment_000000".to_string(),
        offset: offset2,
        parse_status: "SUCCESS".to_string(),
        payload_json: serde_json::from_slice(payload2).ok(),
        raw_body_base64: Some(rh_ats::capture::base64_encode(payload2)),
        request_id: 2,
        method: "eth_blockNumber".to_string(),
        params_summary: "[]".to_string(),
        http_status: 200,
        error_code: None,
    };

    let line2 = serde_json::to_string(&rec2).unwrap();
    std::fs::write(&segment_path, format!("{line1}\n{line2}\n")).unwrap();

    let val = rh_ats::capture::validate_raw_segments(std::slice::from_ref(&segment_path)).unwrap();
    assert_eq!(val["validation_status"], "PASSED");

    // Modify with invalid hash or seq, assert val["validation_status"] == "FAILED"
    let mut bad_rec = rec2;
    bad_rec.local_record_seq = 4;
    bad_rec.payload_hash = "0xdeadbeef".to_string();
    let bad_line = serde_json::to_string(&bad_rec).unwrap();

    let mut f = std::fs::OpenOptions::new()
        .append(true)
        .open(&segment_path)
        .unwrap();
    writeln!(f, "{bad_line}").unwrap();
    drop(f);

    let val_failed = rh_ats::capture::validate_raw_segments(&[segment_path]).unwrap();
    assert_eq!(val_failed["validation_status"], "FAILED");
}
