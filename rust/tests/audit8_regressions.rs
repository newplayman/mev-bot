use rh_ats::capture::{
    CaptureOptions, PROVISIONAL_TOP_POOLS, RawRecord, SWAP_TOPICS, SegmentManager, base64_encode,
};
use rh_ats::error::AtsError;
use rh_ats::request::ReadRequest;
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

#[test]
fn audit8_segment_manager_refuses_existing_dir_without_resume() {
    let temp_dir = tempfile::tempdir().unwrap();
    let raw_capture_dir = temp_dir.path().join("segment_dir_test");

    // 1. Initial creation with resume_from_manifest = false succeeds on empty dir
    let mut mgr = SegmentManager::new(raw_capture_dir.clone(), false).unwrap();
    let payload = br#"{"jsonrpc":"2.0","id":1,"result":"0x1237"}"#;
    let rec = RawRecord {
        run_id: "test-run".to_string(),
        source_id: "test-provider".to_string(),
        connection_id: "conn-1".to_string(),
        boot_id: "boot-1".to_string(),
        local_record_seq: 1,
        received_utc: "2026-09-23T00:00:00.000Z".to_string(),
        received_monotonic_ns: 100_000,
        payload_type: "eth_chainId".to_string(),
        byte_length: payload.len(),
        payload_hash: format!("0x{}", hex::encode(Sha256::digest(payload))),
        segment_id: "segment_000000".to_string(),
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
    mgr.append_record(rec).unwrap();
    mgr.seal_current().unwrap();
    assert_eq!(mgr.sealed_segments().len(), 1);
    drop(mgr);

    // 2. Reopening existing directory with resume_from_manifest = false must FAIL
    let reopen_fail = SegmentManager::new(raw_capture_dir.clone(), false);
    match reopen_fail {
        Err(AtsError::Safety("EXISTING_SEGMENT_DIRECTORY_REFUSED")) => (),
        _ => panic!("Expected AtsError::Safety(\"EXISTING_SEGMENT_DIRECTORY_REFUSED\")"),
    }

    // 3. Reopening existing directory with resume_from_manifest = true must SUCCEED
    let mgr_resumed = SegmentManager::new(raw_capture_dir, true).unwrap();
    assert_eq!(mgr_resumed.sealed_segments().len(), 1);
    assert_eq!(
        mgr_resumed.sealed_segments()[0].segment_id,
        "segment_000000"
    );
}

#[test]
fn audit8_logs_range_filtered_validation_and_json_structure() {
    let pool_single = vec!["0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca".to_string()];
    let pools_multi: Vec<String> = PROVISIONAL_TOP_POOLS
        .iter()
        .map(|s| s.to_string())
        .collect();
    let topics: Vec<String> = SWAP_TOPICS.iter().map(|s| s.to_string()).collect();

    // 1. Reversed window
    let res_rev = ReadRequest::logs_range_filtered(200, 100, &pool_single, &topics, 50, false);
    match res_rev {
        Err(AtsError::Config("LOG_WINDOW_REVERSED")) => (),
        other => panic!("Expected LOG_WINDOW_REVERSED, got: {:?}", other),
    }

    // 2. Window too large
    let res_large = ReadRequest::logs_range_filtered(100, 200, &pool_single, &topics, 50, false);
    match res_large {
        Err(AtsError::Config("LOG_WINDOW_TOO_LARGE")) => (),
        other => panic!("Expected LOG_WINDOW_TOO_LARGE, got: {:?}", other),
    }

    // 3. Invalid address
    let bad_pools = vec!["0xinvalid".to_string()];
    let res_bad_addr = ReadRequest::logs_range_filtered(100, 110, &bad_pools, &topics, 50, false);
    match res_bad_addr {
        Err(AtsError::Config("INVALID_LOG_ADDRESS")) => (),
        other => panic!("Expected INVALID_LOG_ADDRESS, got: {:?}", other),
    }

    // 4. Invalid topic
    let bad_topics = vec!["0x1234".to_string()];
    let res_bad_topic =
        ReadRequest::logs_range_filtered(100, 110, &pool_single, &bad_topics, 50, false);
    match res_bad_topic {
        Err(AtsError::Config("INVALID_LOG_TOPIC")) => (),
        other => panic!("Expected INVALID_LOG_TOPIC, got: {:?}", other),
    }

    // 5. Valid single address formatting
    let req_single =
        ReadRequest::logs_range_filtered(100, 110, &pool_single, &topics, 50, false).unwrap();
    assert_eq!(req_single.method, "eth_getLogs");
    let filter_single = &req_single.params.as_array().unwrap()[0];
    assert_eq!(filter_single["fromBlock"], "0x64");
    assert_eq!(filter_single["toBlock"], "0x6e");
    assert_eq!(
        filter_single["address"],
        serde_json::Value::String("0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca".to_string())
    );
    // Topics must be nested array [topics_or]
    let topics_arr = filter_single["topics"].as_array().unwrap();
    assert_eq!(topics_arr.len(), 1);
    let topic0_or = topics_arr[0].as_array().unwrap();
    assert_eq!(topic0_or.len(), 4);

    // 6. Valid multi address formatting
    let req_multi =
        ReadRequest::logs_range_filtered(100, 110, &pools_multi, &topics, 50, false).unwrap();
    let filter_multi = &req_multi.params.as_array().unwrap()[0];
    let addr_arr = filter_multi["address"].as_array().unwrap();
    assert_eq!(addr_arr.len(), PROVISIONAL_TOP_POOLS.len());
}

fn create_failover_test_config(
    temp_dir: &std::path::Path,
    primary_url: &str,
    secondary_url: &str,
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
            &format!("endpoint_env = \"{}\"", primary_url),
        )
        .replace("minimum_interval_ms = 1000", "minimum_interval_ms = 0")
        .replace("network_authorized = false", "network_authorized = true")
        .replace(
            "allowed_host = \"robinhood-rpc.publicnode.com\"",
            "allowed_host = \"127.0.0.1\"",
        )
        .replace(
            "endpoint_env = \"ATS_ROBINHOOD_RPC_PUBLICNODE\"",
            &format!("endpoint_env = \"{}\"", secondary_url),
        )
        .replace(
            "id = \"robinhood-rpc-secondary\"\nkind = \"https\"\nenabled = false",
            "id = \"robinhood-rpc-secondary\"\nkind = \"https\"\nenabled = true",
        )
        .replace(
            "max_logs_blocks = 10",
            &format!("max_logs_blocks = {}", max_logs_blocks),
        )
        .replace(
            "max_logs_blocks = 50",
            &format!("max_logs_blocks = {}", max_logs_blocks),
        );
    let cfg_path = temp_dir.join("test-failover-config.toml");
    std::fs::write(&cfg_path, modified).unwrap();
    cfg_path
}

#[tokio::test]
async fn audit8_failover_depth_insufficient_blocks_switch_to_secondary() {
    use axum::{Router, extract::Json, http::StatusCode, response::IntoResponse, routing::post};

    // Primary server: returns block 10,000, but returns 429 for logs
    let primary_app = Router::new().route(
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
                "eth_blockNumber" => Json(serde_json::json!({
                    "jsonrpc": "2.0",
                    "id": id,
                    "result": "0x2710" // 10000
                }))
                .into_response(),
                "eth_getLogs" => (
                    StatusCode::TOO_MANY_REQUESTS,
                    [("Retry-After", "5")],
                    Json(serde_json::json!({
                        "jsonrpc": "2.0",
                        "id": id,
                        "error": { "code": 429, "message": "Rate limited" }
                    })),
                )
                    .into_response(),
                _ => Json(serde_json::json!({
                    "jsonrpc": "2.0",
                    "id": id,
                    "error": { "code": -32601, "message": "Method not found" }
                }))
                .into_response(),
            }
        }),
    );

    let primary_listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
    let primary_addr = primary_listener.local_addr().unwrap();
    tokio::spawn(async move {
        axum::serve(primary_listener, primary_app).await.unwrap();
    });

    let secondary_listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
    let secondary_addr = secondary_listener.local_addr().unwrap();

    let temp_dir = tempfile::tempdir().unwrap();
    let primary_url = format!("http://127.0.0.1:{}", primary_addr.port());
    let secondary_url = format!("http://127.0.0.1:{}", secondary_addr.port());

    // We set max_logs_blocks = 5000 so curr_next is 5001, which is < 10000 - 3600 = 6400
    // Hence curr_next is too old for PublicNode (robinhood-rpc-secondary)
    let cfg_path = create_failover_test_config(temp_dir.path(), &primary_url, &secondary_url, 5000);

    let run_id = format!("test-failover-depth-{}", rh_ats::wall_ms());
    let _ = std::fs::remove_dir_all(PathBuf::from("data/raw_capture").join(&run_id));
    let options = CaptureOptions {
        config_path: cfg_path,
        duration_secs: 2, // short duration so cooldown stops it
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
    let gaps_raw =
        std::fs::read_to_string(report.report_dir.join("GAPS_AND_RECONNECTS.jsonl")).unwrap();
    assert!(
        gaps_raw.contains("FAILOVER_DEPTH_INSUFFICIENT"),
        "Gaps events must record FAILOVER_DEPTH_INSUFFICIENT"
    );

    let _ = std::fs::remove_dir_all(PathBuf::from("data/raw_capture").join(&run_id));
}

#[tokio::test]
#[ignore]
async fn audit8_bounded_live_capture_real_public_endpoint() {
    let manifest_dir = PathBuf::from(env!("CARGO_MANIFEST_DIR"));
    let live_cfg = manifest_dir.join("../config/rh-observation.live.toml");
    if !live_cfg.exists() {
        return;
    }

    let temp_dir = tempfile::tempdir().unwrap();
    let db_path = temp_dir.path().join("test_isolated.sqlite");
    let content = std::fs::read_to_string(&live_cfg).unwrap();
    let modified = content.replace("data/observation/ats.sqlite", db_path.to_str().unwrap());
    let temp_live_cfg = temp_dir.path().join("rh-observation.live.toml");
    std::fs::write(&temp_live_cfg, modified).unwrap();

    let run_id = format!("live-bounded-test-{}", rh_ats::wall_ms());
    let options = CaptureOptions {
        config_path: temp_live_cfg,
        duration_secs: 15,
        max_raw_bytes: 10 * 1024 * 1024,
        max_rpc_requests: 5, // <= 20 requests strictly bounded
        allow_network: true,
        out_dir: temp_dir.path().to_path_buf(),
        run_id: run_id.clone(),
        resume_from_manifest: false,
        start_block: None,
        topics_path: None,
    };

    let report_res = rh_ats::capture::run_capture(options).await;
    match report_res {
        Ok(rep) => {
            println!(
                "Bounded live test finished: status={}, stop_reason={}",
                rep.status, rep.stop_reason
            );
        }
        Err(e) => {
            println!(
                "Bounded live test error (expected if network unavailable): {:?}",
                e
            );
        }
    }
    let _ = std::fs::remove_dir_all(PathBuf::from("data/raw_capture").join(&run_id));
}
