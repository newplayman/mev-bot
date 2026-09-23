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
        resume_from_manifest: false,
        start_block: None,
        topics_path: None,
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
        resume_from_manifest: false,
        start_block: None,
        topics_path: None,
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
        resume_from_manifest: false,
        start_block: None,
        topics_path: None,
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
    let mut mgr = SegmentManager::new(raw_capture_dir, false).unwrap();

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

fn create_test_config(
    temp_dir: &std::path::Path,
    endpoint_url: &str,
    max_logs_blocks: u64,
) -> PathBuf {
    let obs_path = get_observation_config_path();
    let content = std::fs::read_to_string(&obs_path).unwrap();
    let db_path = temp_dir.join("test_isolated.sqlite");
    let modified = content
        .replace("data/observation/ats.sqlite", db_path.to_str().unwrap())
        .replace(
            "allowed_host = \"rpc.mainnet.chain.robinhood.com\"",
            "allowed_host = \"127.0.0.1\"",
        )
        .replace(
            "endpoint_env = \"ATS_ROBINHOOD_RPC_HTTP\"",
            &format!("endpoint_env = \"{}\"", endpoint_url),
        )
        .replace("minimum_interval_ms = 1000", "minimum_interval_ms = 0")
        .replace("network_authorized = false", "network_authorized = true")
        .replace(
            "max_logs_blocks = 10",
            &format!("max_logs_blocks = {}", max_logs_blocks),
        );
    let cfg_path = temp_dir.join("test-config.toml");
    std::fs::write(&cfg_path, modified).unwrap();
    cfg_path
}

#[tokio::test]
async fn audit7_non_array_logs_response_rejected_and_cursor_not_advanced() {
    use axum::{Router, extract::Json, routing::post};

    let app = Router::new().route(
        "/",
        post(|Json(body): Json<serde_json::Value>| async move {
            let method = body.get("method").and_then(|m| m.as_str()).unwrap_or("");
            let id = body.get("id").cloned().unwrap_or(serde_json::json!(1));
            match method {
                "eth_chainId" => Json(serde_json::json!({
                    "jsonrpc": "2.0",
                    "id": id,
                    "result": "0x1237"
                })),
                "eth_blockNumber" => Json(serde_json::json!({
                    "jsonrpc": "2.0",
                    "id": id,
                    "result": "0x3e8" // 1000
                })),
                "eth_getLogs" => Json(serde_json::json!({
                    "jsonrpc": "2.0",
                    "id": id,
                    "result": "NOT_AN_ARRAY" // non-array result!
                })),
                _ => Json(serde_json::json!({
                    "jsonrpc": "2.0",
                    "id": id,
                    "error": { "code": -32601, "message": "Method not found" }
                })),
            }
        }),
    );

    let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
    let addr = listener.local_addr().unwrap();
    tokio::spawn(async move {
        axum::serve(listener, app).await.unwrap();
    });

    let temp_dir = tempfile::tempdir().unwrap();
    let endpoint_url = format!("http://127.0.0.1:{}", addr.port());
    let cfg_path = create_test_config(temp_dir.path(), &endpoint_url, 1);
    let run_id = "test-audit7-non-array".to_string();
    let _ = std::fs::remove_dir_all(std::path::PathBuf::from("data/raw_capture").join(&run_id));

    let options = CaptureOptions {
        config_path: cfg_path,
        duration_secs: 5,
        max_raw_bytes: 1024 * 1024,
        max_rpc_requests: 3, // 1: eth_chainId, 2: eth_blockNumber, 3: eth_getLogs
        allow_network: true,
        out_dir: temp_dir.path().to_path_buf(),
        run_id: run_id.clone(),
        resume_from_manifest: false,
        start_block: None,
        topics_path: None,
    };

    let _report = rh_ats::capture::run_capture(options).await.unwrap();

    let report_dir = temp_dir.path().join(&run_id);
    let summary_raw = std::fs::read_to_string(report_dir.join("CAPTURE_SUMMARY.json")).unwrap();
    let summary: serde_json::Value = serde_json::from_str(&summary_raw).unwrap();

    let manifest_raw = std::fs::read_to_string(report_dir.join("RUN_MANIFEST.json")).unwrap();
    let manifest: serde_json::Value = serde_json::from_str(&manifest_raw).unwrap();

    // Check segment records
    let seg_path = PathBuf::from("data/raw_capture")
        .join(&run_id)
        .join("segment_000000.jsonl");
    let seg_content = std::fs::read_to_string(&seg_path).unwrap();
    let records: Vec<serde_json::Value> = seg_content
        .lines()
        .filter(|l| !l.trim().is_empty())
        .map(|l| serde_json::from_str(l).unwrap())
        .collect();

    // Find the eth_getLogs record
    let logs_rec = records
        .iter()
        .find(|r| r["payload_type"] == "eth_getLogs")
        .expect("eth_getLogs record must exist");
    assert_eq!(logs_rec["parse_status"], "INVALID_PAYLOAD_STRUCTURE");
    assert_eq!(logs_rec["error_code"], "NON_ARRAY_LOGS_RESULT");

    // Cursor must NOT have advanced
    // start was 1000, next_block should remain 1000 (not 1001)
    assert_eq!(summary["next_block"], 1000);
    assert_eq!(summary["last_durable_block"], serde_json::Value::Null);
    assert_eq!(manifest["next_block"], 1000);
    assert_eq!(manifest["last_durable_block"], serde_json::Value::Null);

    let _ = std::fs::remove_dir_all(PathBuf::from("data/raw_capture").join(&run_id));
}

#[tokio::test]
async fn audit7_valid_empty_logs_array_advances_cursor() {
    use axum::{Router, extract::Json, routing::post};

    let app = Router::new().route(
        "/",
        post(|Json(body): Json<serde_json::Value>| async move {
            let method = body.get("method").and_then(|m| m.as_str()).unwrap_or("");
            let id = body.get("id").cloned().unwrap_or(serde_json::json!(1));
            match method {
                "eth_chainId" => Json(serde_json::json!({
                    "jsonrpc": "2.0",
                    "id": id,
                    "result": "0x1237"
                })),
                "eth_blockNumber" => Json(serde_json::json!({
                    "jsonrpc": "2.0",
                    "id": id,
                    "result": "0x3e8" // 1000
                })),
                "eth_getLogs" => Json(serde_json::json!({
                    "jsonrpc": "2.0",
                    "id": id,
                    "result": [] // Valid empty array!
                })),
                _ => Json(serde_json::json!({
                    "jsonrpc": "2.0",
                    "id": id,
                    "error": { "code": -32601, "message": "Method not found" }
                })),
            }
        }),
    );

    let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
    let addr = listener.local_addr().unwrap();
    tokio::spawn(async move {
        axum::serve(listener, app).await.unwrap();
    });

    let temp_dir = tempfile::tempdir().unwrap();
    let endpoint_url = format!("http://127.0.0.1:{}", addr.port());
    let cfg_path = create_test_config(temp_dir.path(), &endpoint_url, 1);
    let run_id = "test-audit7-empty-array".to_string();
    let _ = std::fs::remove_dir_all(std::path::PathBuf::from("data/raw_capture").join(&run_id));

    let options = CaptureOptions {
        config_path: cfg_path,
        duration_secs: 5,
        max_raw_bytes: 1024 * 1024,
        max_rpc_requests: 3, // 1: eth_chainId, 2: eth_blockNumber, 3: eth_getLogs
        allow_network: true,
        out_dir: temp_dir.path().to_path_buf(),
        run_id: run_id.clone(),
        resume_from_manifest: false,
        start_block: None,
        topics_path: None,
    };

    let _report = rh_ats::capture::run_capture(options).await.unwrap();

    let report_dir = temp_dir.path().join(&run_id);
    let summary_raw = std::fs::read_to_string(report_dir.join("CAPTURE_SUMMARY.json")).unwrap();
    let summary: serde_json::Value = serde_json::from_str(&summary_raw).unwrap();

    let manifest_raw = std::fs::read_to_string(report_dir.join("RUN_MANIFEST.json")).unwrap();
    let manifest: serde_json::Value = serde_json::from_str(&manifest_raw).unwrap();

    let seg_path = PathBuf::from("data/raw_capture")
        .join(&run_id)
        .join("segment_000000.jsonl");
    let seg_content = std::fs::read_to_string(&seg_path).unwrap();
    let records: Vec<serde_json::Value> = seg_content
        .lines()
        .filter(|l| !l.trim().is_empty())
        .map(|l| serde_json::from_str(l).unwrap())
        .collect();

    let logs_rec = records
        .iter()
        .find(|r| r["payload_type"] == "eth_getLogs")
        .expect("eth_getLogs record must exist");
    assert_eq!(logs_rec["parse_status"], "SUCCESS");
    assert_eq!(logs_rec["error_code"], serde_json::Value::Null);

    // Cursor MUST have advanced to 1001, and last_durable_block is 1000
    assert_eq!(summary["last_durable_block"], 1000);
    assert_eq!(summary["next_block"], 1001);
    assert_eq!(manifest["last_durable_block"], 1000);
    assert_eq!(manifest["next_block"], 1001);

    let _ = std::fs::remove_dir_all(PathBuf::from("data/raw_capture").join(&run_id));
}

#[tokio::test]
async fn audit7_rate_limit_cooldown_stops_when_exceeding_duration() {
    use axum::{Router, extract::Json, http::StatusCode, response::IntoResponse, routing::post};

    let app = Router::new().route(
        "/",
        post(|Json(body): Json<serde_json::Value>| async move {
            let method = body.get("method").and_then(|m| m.as_str()).unwrap_or("");
            let id = body.get("id").cloned().unwrap_or(serde_json::json!(1));
            match method {
                "eth_chainId" => Json(serde_json::json!({
                    "jsonrpc": "2.0",
                    "id": id,
                    "result": "0x1237"
                }))
                .into_response(),
                "eth_blockNumber" => {
                    // Return HTTP 429 with Retry-After: 10
                    (
                        StatusCode::TOO_MANY_REQUESTS,
                        [("Retry-After", "10")],
                        Json(serde_json::json!({
                            "jsonrpc": "2.0",
                            "id": id,
                            "error": { "code": 429, "message": "Too many requests" }
                        })),
                    )
                        .into_response()
                }
                _ => Json(serde_json::json!({
                    "jsonrpc": "2.0",
                    "id": id,
                    "error": { "code": -32601, "message": "Method not found" }
                }))
                .into_response(),
            }
        }),
    );

    let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
    let addr = listener.local_addr().unwrap();
    tokio::spawn(async move {
        axum::serve(listener, app).await.unwrap();
    });

    let temp_dir = tempfile::tempdir().unwrap();
    let endpoint_url = format!("http://127.0.0.1:{}", addr.port());
    let cfg_path = create_test_config(temp_dir.path(), &endpoint_url, 1);
    let run_id = "test-audit7-cooldown-stop".to_string();
    let _ = std::fs::remove_dir_all(std::path::PathBuf::from("data/raw_capture").join(&run_id));

    let options = CaptureOptions {
        config_path: cfg_path,
        duration_secs: 2, // Duration is 2s, but cooldown is 10s -> exceeds duration!
        max_raw_bytes: 1024 * 1024,
        max_rpc_requests: 10,
        allow_network: true,
        out_dir: temp_dir.path().to_path_buf(),
        run_id: run_id.clone(),
        resume_from_manifest: false,
        start_block: None,
        topics_path: None,
    };

    let report = rh_ats::capture::run_capture(options).await.unwrap();
    let _ = std::fs::remove_dir_all(std::path::PathBuf::from("data/raw_capture").join(&run_id));
    assert_eq!(
        report.stop_reason,
        "STOP_REASON_RATE_LIMIT_COOLDOWN_EXCEEDS_DURATION"
    );

    let report_dir = temp_dir.path().join(&run_id);
    let manifest_raw = std::fs::read_to_string(report_dir.join("RUN_MANIFEST.json")).unwrap();
    let manifest: serde_json::Value = serde_json::from_str(&manifest_raw).unwrap();
    assert_eq!(
        manifest["stop_reason"],
        "STOP_REASON_RATE_LIMIT_COOLDOWN_EXCEEDS_DURATION"
    );

    let _ = std::fs::remove_dir_all(PathBuf::from("data/raw_capture").join(&run_id));
}

#[tokio::test]
async fn audit7_backlog_blocks_yields_partial_capture() {
    use axum::{Router, extract::Json, routing::post};
    use std::sync::Arc;
    use std::sync::atomic::{AtomicU64, Ordering};

    let req_counter = Arc::new(AtomicU64::new(0));
    let counter_clone = req_counter.clone();

    let app = Router::new().route(
        "/",
        post(move |Json(body): Json<serde_json::Value>| {
            let counter = counter_clone.clone();
            async move {
                let count = counter.fetch_add(1, Ordering::SeqCst);
                let method = body.get("method").and_then(|m| m.as_str()).unwrap_or("");
                let id = body.get("id").cloned().unwrap_or(serde_json::json!(1));
                match method {
                    "eth_chainId" => Json(serde_json::json!({
                        "jsonrpc": "2.0",
                        "id": id,
                        "result": "0x1237"
                    })),
                    "eth_blockNumber" => {
                        // First blockNumber call returns 1000 (0x3e8)
                        // Second blockNumber call returns 1005 (0x3ed)
                        let block_hex = if count <= 1 { "0x3e8" } else { "0x3ed" };
                        Json(serde_json::json!({
                            "jsonrpc": "2.0",
                            "id": id,
                            "result": block_hex
                        }))
                    }
                    "eth_getLogs" => Json(serde_json::json!({
                        "jsonrpc": "2.0",
                        "id": id,
                        "result": [] // empty array logs up to 1000
                    })),
                    _ => Json(serde_json::json!({
                        "jsonrpc": "2.0",
                        "id": id,
                        "error": { "code": -32601, "message": "Method not found" }
                    })),
                }
            }
        }),
    );

    let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
    let addr = listener.local_addr().unwrap();
    tokio::spawn(async move {
        axum::serve(listener, app).await.unwrap();
    });

    let temp_dir = tempfile::tempdir().unwrap();
    let endpoint_url = format!("http://127.0.0.1:{}", addr.port());
    let cfg_path = create_test_config(temp_dir.path(), &endpoint_url, 1);
    let run_id = "test-audit7-backlog-partial".to_string();
    let _ = std::fs::remove_dir_all(std::path::PathBuf::from("data/raw_capture").join(&run_id));

    // 4 requests total:
    // 1: eth_chainId
    // 2: eth_blockNumber (1000)
    // 3: eth_getLogs (1000) -> last_durable_block = 1000
    // 4: eth_blockNumber (1005) -> last_observed_head = 1005
    // Stop due to max_rpc_requests = 4
    let options = CaptureOptions {
        config_path: cfg_path,
        duration_secs: 5,
        max_raw_bytes: 1024 * 1024,
        max_rpc_requests: 4,
        allow_network: true,
        out_dir: temp_dir.path().to_path_buf(),
        run_id: run_id.clone(),
        resume_from_manifest: false,
        start_block: None,
        topics_path: None,
    };

    let report = rh_ats::capture::run_capture(options).await.unwrap();
    assert_eq!(report.status, "PARTIAL_CAPTURE");

    let report_dir = temp_dir.path().join(&run_id);
    let summary_raw = std::fs::read_to_string(report_dir.join("CAPTURE_SUMMARY.json")).unwrap();
    let summary: serde_json::Value = serde_json::from_str(&summary_raw).unwrap();

    let manifest_raw = std::fs::read_to_string(report_dir.join("RUN_MANIFEST.json")).unwrap();
    let manifest: serde_json::Value = serde_json::from_str(&manifest_raw).unwrap();

    assert_eq!(summary["status"], "PARTIAL_CAPTURE");
    assert_eq!(summary["coverage_status"], "PARTIAL_COVERAGE");
    assert_eq!(summary["last_observed_head"], 1005);
    assert_eq!(summary["last_durable_block"], 1000);
    assert_eq!(summary["pending_backlog_blocks"], 5);

    assert_eq!(manifest["status"], "PARTIAL_CAPTURE");
    assert_eq!(manifest["coverage_status"], "PARTIAL_COVERAGE");
    assert_eq!(manifest["last_observed_head"], 1005);
    assert_eq!(manifest["last_durable_block"], 1000);
    assert_eq!(manifest["pending_backlog_blocks"], 5);

    let _ = std::fs::remove_dir_all(PathBuf::from("data/raw_capture").join(&run_id));
}
