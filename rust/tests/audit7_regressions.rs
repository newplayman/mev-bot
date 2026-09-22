use rh_ats::capture::{
    CaptureOptions, RawRecord, SegmentManager, base64_encode, validate_raw_segments,
};
use rh_ats::error::AtsError;
use sha2::{Digest, Sha256};
use std::path::PathBuf;

fn get_observation_config_path() -> PathBuf {
    let manifest_dir = PathBuf::from(env!("CARGO_MANIFEST_DIR"));
    let p = manifest_dir.join("../config/rh-observation.toml");
    if p.exists() {
        return p;
    }
    let p2 = manifest_dir.join("config/rh-observation.toml");
    if p2.exists() {
        return p2;
    }
    PathBuf::from("config/rh-observation.toml")
}

#[tokio::test]
async fn audit7_mock_capture_rejected() {
    let obs_cfg_path = get_observation_config_path();
    let temp_dir = tempfile::tempdir().unwrap();
    let temp_cfg = temp_dir.path().join("rh-mock-capture.toml");

    let content = std::fs::read_to_string(&obs_cfg_path).unwrap();
    // Set kind = "mock" for the primary provider
    let modified = content.replace("kind = \"https\"", "kind = \"mock\"");
    std::fs::write(&temp_cfg, modified).unwrap();

    let options = CaptureOptions {
        config_path: temp_cfg,
        duration_secs: 10,
        max_raw_bytes: 1024 * 1024,
        max_rpc_requests: 10,
        allow_network: true,
        out_dir: temp_dir.path().to_path_buf(),
        run_id: "test-mock-capture".to_string(),
    };

    let res = rh_ats::capture::run_capture(options).await;
    match res {
        Err(AtsError::Unsupported("MOCK_CAPTURE_NOT_ALLOWED")) => (),
        other => panic!(
            "Expected AtsError::Unsupported(\"MOCK_CAPTURE_NOT_ALLOWED\"), got: {:?}",
            other
        ),
    }
}

#[tokio::test]
async fn audit7_wrong_profile_rejected() {
    let obs_cfg_path = get_observation_config_path();
    let temp_dir = tempfile::tempdir().unwrap();
    let temp_cfg = temp_dir.path().join("rh-wrong-profile.toml");

    let content = std::fs::read_to_string(&obs_cfg_path).unwrap();
    // Change profile to READONLY_PREFLIGHT
    let modified = content.replace(
        "profile = \"READONLY_CAPTURE\"",
        "profile = \"READONLY_PREFLIGHT\"",
    );
    std::fs::write(&temp_cfg, modified).unwrap();

    let options = CaptureOptions {
        config_path: temp_cfg,
        duration_secs: 10,
        max_raw_bytes: 1024 * 1024,
        max_rpc_requests: 10,
        allow_network: true,
        out_dir: temp_dir.path().to_path_buf(),
        run_id: "test-wrong-profile".to_string(),
    };

    let res = rh_ats::capture::run_capture(options).await;
    match res {
        Err(AtsError::Unsupported("PROFILE_NOT_READONLY_CAPTURE")) => (),
        other => panic!(
            "Expected AtsError::Unsupported(\"PROFILE_NOT_READONLY_CAPTURE\"), got: {:?}",
            other
        ),
    }
}

#[tokio::test]
async fn audit7_collision_prevention() {
    let obs_cfg_path = get_observation_config_path();
    let temp_dir = tempfile::tempdir().unwrap();
    let run_id = "test-collision-run".to_string();
    let run_report_dir = temp_dir.path().join(&run_id);
    tokio::fs::create_dir_all(&run_report_dir).await.unwrap();
    tokio::fs::write(run_report_dir.join("RUN_MANIFEST.json"), b"{}")
        .await
        .unwrap();

    let temp_cfg = temp_dir.path().join("rh-readonly.toml");
    let content = std::fs::read_to_string(&obs_cfg_path).unwrap();
    let modified = content.replace(
        "profile = \"OBSERVATION\"",
        "profile = \"READONLY_CAPTURE\"",
    );
    std::fs::write(&temp_cfg, modified).unwrap();

    let options = CaptureOptions {
        config_path: temp_cfg,
        duration_secs: 10,
        max_raw_bytes: 1024 * 1024,
        max_rpc_requests: 10,
        allow_network: true,
        out_dir: temp_dir.path().to_path_buf(),
        run_id,
    };

    let res = rh_ats::capture::run_capture(options).await;
    match res {
        Err(AtsError::Safety("COLLISION_PREVENTED")) => (),
        other => panic!(
            "Expected AtsError::Safety(\"COLLISION_PREVENTED\"), got: {:?}",
            other
        ),
    }
}

#[test]
fn audit7_segment_manager_security_and_sealed_reopen() {
    let temp_dir = tempfile::tempdir().unwrap();
    let raw_capture_dir = temp_dir.path().join("raw_mgr_test");
    let mut mgr = SegmentManager::new(raw_capture_dir).unwrap();

    let payload = br#"{"jsonrpc":"2.0","id":1,"result":"0x1237"}"#;
    let rec = RawRecord {
        run_id: "test-run".to_string(),
        source_id: "test-provider".to_string(),
        connection_id: "conn-1".to_string(),
        boot_id: "boot-1".to_string(),
        local_record_seq: 1,
        received_utc: "2026-09-22T00:00:00.000Z".to_string(),
        received_monotonic_ns: 100_000,
        payload_type: "eth_chainId".to_string(),
        byte_length: payload.len(),
        payload_hash: format!("0x{}", hex::encode(Sha256::digest(payload))),
        segment_id: "".to_string(),
        offset: 0,
        parse_status: "SUCCESS".to_string(),
        payload_json: serde_json::from_slice(payload).ok(),
        raw_body_base64: Some(base64_encode(payload)),
        request_id: 1,
        method: "eth_chainId".to_string(),
        params_summary: "[]".to_string(),
        http_status: 200,
        error_code: None,
    };

    let saved = mgr.append_record(rec).unwrap();
    assert_eq!(saved.offset, 0);

    // Seal current segment
    mgr.seal_current().unwrap();
    let seg_info = &mgr.segments()[0];
    assert!(seg_info.sealed);
    assert_eq!(seg_info.record_count, 1);
    assert!(seg_info.sha256.starts_with("0x"));

    // Attempting to reopen sealed segment must fail with CANNOT_REOPEN_SEALED_SEGMENT
    let reopen_res = mgr.open_segment("segment_000000");
    match reopen_res {
        Err(AtsError::Safety("CANNOT_REOPEN_SEALED_SEGMENT")) => (),
        other => panic!(
            "Expected AtsError::Safety(\"CANNOT_REOPEN_SEALED_SEGMENT\"), got: {:?}",
            other
        ),
    }
}

#[test]
fn audit7_validate_raw_segments_monotonic_and_offsets() {
    let temp_dir = tempfile::tempdir().unwrap();
    let segment_path = temp_dir.path().join("segment_000000.jsonl");

    let payload1 = br#"{"jsonrpc":"2.0","id":1,"result":"0x1237"}"#;
    let hash1 = format!("0x{}", hex::encode(Sha256::digest(payload1)));
    let rec1 = RawRecord {
        run_id: "test-run".to_string(),
        source_id: "test-prov".to_string(),
        connection_id: "conn-1".to_string(),
        boot_id: "boot-1".to_string(),
        local_record_seq: 1,
        received_utc: "2026-09-22T00:00:00.000Z".to_string(),
        received_monotonic_ns: 500_000,
        payload_type: "eth_chainId".to_string(),
        byte_length: payload1.len(),
        payload_hash: hash1,
        segment_id: "segment_000000".to_string(),
        offset: 0,
        parse_status: "SUCCESS".to_string(),
        payload_json: serde_json::from_slice(payload1).ok(),
        raw_body_base64: Some(base64_encode(payload1)),
        request_id: 1,
        method: "eth_chainId".to_string(),
        params_summary: "[]".to_string(),
        http_status: 200,
        error_code: None,
    };

    let line1 = serde_json::to_string(&rec1).unwrap();
    let offset2 = (line1.len() + 1) as u64;

    // Second record from a DIFFERENT boot_id, monotonic clock is allowed to reset
    let payload2 = br#"{"jsonrpc":"2.0","id":2,"result":"0x100"}"#;
    let hash2 = format!("0x{}", hex::encode(Sha256::digest(payload2)));
    let rec2 = RawRecord {
        run_id: "test-run".to_string(),
        source_id: "test-prov".to_string(),
        connection_id: "conn-1".to_string(),
        boot_id: "boot-2".to_string(),
        local_record_seq: 2,
        received_utc: "2026-09-22T00:00:05.000Z".to_string(),
        received_monotonic_ns: 10_000, // lower monotonic ns due to reboot
        payload_type: "eth_blockNumber".to_string(),
        byte_length: payload2.len(),
        payload_hash: hash2,
        segment_id: "segment_000000".to_string(),
        offset: offset2,
        parse_status: "SUCCESS".to_string(),
        payload_json: serde_json::from_slice(payload2).ok(),
        raw_body_base64: Some(base64_encode(payload2)),
        request_id: 2,
        method: "eth_blockNumber".to_string(),
        params_summary: "[]".to_string(),
        http_status: 200,
        error_code: None,
    };

    let line2 = serde_json::to_string(&rec2).unwrap();
    std::fs::write(&segment_path, format!("{line1}\n{line2}\n")).unwrap();

    let val = validate_raw_segments(std::slice::from_ref(&segment_path)).unwrap();
    assert_eq!(val["validation_status"], "PASSED");

    // Third record from SAME boot-2 with NON-monotonic time (clock going backwards) -> FAILED
    let offset3 = offset2 + (line2.len() + 1) as u64;
    let mut rec3 = rec2.clone();
    rec3.local_record_seq = 3;
    rec3.received_monotonic_ns = 5_000; // backwards
    rec3.offset = offset3;
    let line3 = serde_json::to_string(&rec3).unwrap();

    std::fs::write(&segment_path, format!("{line1}\n{line2}\n{line3}\n")).unwrap();
    let val_non_mono = validate_raw_segments(std::slice::from_ref(&segment_path)).unwrap();
    assert_eq!(val_non_mono["validation_status"], "FAILED");
}
