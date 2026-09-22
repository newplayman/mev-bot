use rh_ats::{
    AtsError,
    evidence::{
        BoundaryProof, HORIZONS_MS, HorizonStateObservation, HorizonStateSelector, Knowledge,
        build_dual_curves, independent_agreement,
    },
    feed::NitroFeedDecoder,
    models::{
        Amount, CycleRoute, MAX_TICK, MIN_TICK, PoolKey, RamsesAdapter, SwapHop, TokenId,
        UniswapV3Pool, UniswapV4Pool, get_amount0_delta, get_amount1_delta,
        get_next_sqrt_price_from_input, get_sqrt_ratio_at_tick, get_tick_at_sqrt_ratio,
    },
    request::Anchor,
    store::Store,
};
use ruint::aliases::U256;
use serde_json::json;
use tempfile::tempdir;
use tokio::io::{AsyncReadExt, AsyncWriteExt};

#[test]
fn test_sta01_uniswap_v3_tick_math_exact() {
    let sqrt_0 = get_sqrt_ratio_at_tick(0).unwrap();
    let one_q96 = U256::from(1) << 96;
    assert_eq!(sqrt_0, one_q96);

    let sqrt_min = get_sqrt_ratio_at_tick(MIN_TICK).unwrap();
    assert!(sqrt_min > U256::ZERO);

    let sqrt_max = get_sqrt_ratio_at_tick(MAX_TICK).unwrap();
    assert!(sqrt_max > sqrt_0);

    let tick_reconstructed = get_tick_at_sqrt_ratio(sqrt_0).unwrap();
    assert_eq!(tick_reconstructed, 0);

    let tick_pos = get_tick_at_sqrt_ratio(sqrt_0 + (U256::from(1) << 80)).unwrap();
    assert!(tick_pos >= 0);
}

#[test]
fn test_sta01_swap_math_conservation() {
    let q96 = U256::from(1) << 96;
    let l: u128 = 10_000_000_000;
    let p_a = q96;
    let p_b = q96 + (q96 >> 2); // 1.25 * q96

    let d0_up = get_amount0_delta(p_a, p_b, l, true, q96).unwrap();
    let d0_down = get_amount0_delta(p_a, p_b, l, false, q96).unwrap();
    assert!(d0_up >= d0_down);

    let d1_up = get_amount1_delta(p_a, p_b, l, true, q96).unwrap();
    let d1_down = get_amount1_delta(p_a, p_b, l, false, q96).unwrap();
    assert!(d1_up >= d1_down);

    let next_p =
        get_next_sqrt_price_from_input(p_a, l, U256::from(50_000_000), false, q96).unwrap();
    assert!(next_p > p_a);
}

#[test]
fn test_sta02_token_identity_isolation() {
    let usdc = TokenId::new(4663, "0xaf88d065e77c8cc2239327c5edb3a432268e5831").unwrap();
    let usdg = TokenId::new(4663, "0x5979d7b546e38e414f7e9822514be443a4800529").unwrap();
    assert!(!usdc.is_equivalent_to(&usdg));
    assert_ne!(usdc, usdg);

    let eth = TokenId::new(4663, "native_eth").unwrap();
    let weth = TokenId::new(4663, "0x82af49447d8a07e3bd95bd0d56f35241523fbab1").unwrap();
    assert!(!eth.is_equivalent_to(&weth));
}

#[test]
fn test_sta05_incomplete_range_rejected() {
    let t0 = TokenId::new(4663, "0x1111111111111111111111111111111111111111").unwrap();
    let t1 = TokenId::new(4663, "0x2222222222222222222222222222222222222222").unwrap();
    let pool = UniswapV3Pool::new(
        "0xpool",
        t0.clone(),
        t1,
        500,
        10,
        U256::from(1) << 96,
        0,
        1_000_000_000,
        -100, // min_tick
        100,  // max_tick
    )
    .unwrap();

    // Swapping a massive amount that exceeds loaded range [-100, 100] must return STATE_RANGE_INCOMPLETE
    let huge_input = Amount::parse("1000000000000000000000").unwrap();
    let result = pool.quote(&t0, &huge_input);
    match result {
        Err(AtsError::Unsupported(msg)) => assert_eq!(msg, "STATE_RANGE_INCOMPLETE"),
        other => panic!("Expected STATE_RANGE_INCOMPLETE, got {:?}", other),
    }
}

#[test]
fn test_sta06_uniswap_v4_hook_governance() {
    let t0 = TokenId::new(4663, "0x1111111111111111111111111111111111111111").unwrap();
    let t1 = TokenId::new(4663, "0x2222222222222222222222222222222222222222").unwrap();
    let v3_pool = UniswapV3Pool::new(
        "0xv4pool",
        t0.clone(),
        t1.clone(),
        500,
        10,
        U256::from(1) << 96,
        0,
        10_000_000_000,
        -887270,
        887270,
    )
    .unwrap();

    // Plain pool (hooks == 0x0) is allowed
    let plain_key = PoolKey {
        currency0: t0.clone(),
        currency1: t1.clone(),
        fee: 500,
        tick_spacing: 10,
        hooks: "0x0000000000000000000000000000000000000000".into(),
    };
    let plain_pool = UniswapV4Pool::new("0xmanager", plain_key, v3_pool.clone()).unwrap();
    let quote_res = plain_pool.quote(&t0, &Amount::parse("100000").unwrap());
    assert!(quote_res.is_ok());

    // Nonzero hook pool must always be rejected with HOOK_UNMODELED
    let hook_key = PoolKey {
        currency0: t0.clone(),
        currency1: t1,
        fee: 500,
        tick_spacing: 10,
        hooks: "0x3333333333333333333333333333333333333333".into(),
    };
    let hook_pool = UniswapV4Pool::new("0xmanager", hook_key, v3_pool).unwrap();
    match hook_pool.quote(&t0, &Amount::parse("100000").unwrap()) {
        Err(AtsError::Unsupported(msg)) => assert_eq!(msg, "HOOK_UNMODELED"),
        other => panic!("Expected HOOK_UNMODELED, got {:?}", other),
    }
}

#[test]
fn test_sta07_ramses_fingerprint_check() {
    let adapter = RamsesAdapter::new("0xdeadbeef12345678");
    assert!(adapter.verify("0xdeadbeef12345678").is_ok());
    match adapter.verify("0xbadc0de") {
        Err(AtsError::Unsupported(msg)) => assert_eq!(msg, "RAMSES_UNVERIFIED_FINGERPRINT"),
        other => panic!("Expected RAMSES_UNVERIFIED_FINGERPRINT, got {:?}", other),
    }
}

#[test]
fn test_pre05_l1_header_misuse_prevention() {
    let decoder = NitroFeedDecoder::new();
    let malicious_frame = json!({
        "sequence": 1,
        "l1_block_number": 100,
        "l2_block_number": 200,
        "l2_block_hash": format!("0x{}", "01".repeat(32)),
        "use_l1_as_l2": true,
    });
    let bytes = serde_json::to_vec(&malicious_frame).unwrap();
    match decoder.decode_batch(&bytes, 1000) {
        Err(AtsError::Safety(msg)) => assert_eq!(msg, "L1_L2_BLOCK_NUMBER_CONFUSION"),
        other => panic!("Expected L1_L2_BLOCK_NUMBER_CONFUSION, got {:?}", other),
    }
}

#[test]
fn test_tim_dual_curves_and_survival() {
    let anchor = Anchor {
        chain_id: 4663,
        block_number: 100,
        block_hash: format!("0x{}", "bb".repeat(32)),
        complete_prefix: true,
    };
    let base_knowledge = Knowledge {
        anchor: anchor.clone(),
        received_at_ms: 1000,
        validated_at_ms: 1000,
        computed_at_ms: 1000,
        boot_id: "test-boot".into(),
        gap: false,
    };

    let mut selector = HorizonStateSelector::new();
    let profits = [
        (0u64, 50_000i128, 1030u64), // ready 1030 > target 1000
        (50u64, 45_000i128, 1050u64),
        (100u64, 30_000i128, 1100u64),
        (250u64, 10_000i128, 1250u64),
        (500u64, -5_000i128, 1500u64),
        (1000u64, 2_000i128, 2000u64),
    ];

    for (h, p, ready) in profits {
        let t = 1000 + h;
        let proof = BoundaryProof {
            feed_block_number: 100,
            feed_block_hash: anchor.block_hash.clone(),
            complete_prefix: true,
            covered_through_ms: t,
            source_agreement: "DEMO".into(),
        };
        selector.add_observation(HorizonStateObservation {
            anchor: anchor.clone(),
            state_time_ms: t,
            received_at_ms: t,
            validated_at_ms: ready.min(t),
            computed_at_ms: ready,
            reconstructed_at_ms: Some(ready),
            boot_id: "test-boot".into(),
            gap: false,
            boundary_proof: Some(proof),
            net_profit: Some(p),
            explicit_reason: None,
            source_provenance: Some("DEMO".into()),
            source_resolution: Some("DEMO".into()),
            timing_uncertainty_ms: None,
        });
    }

    let report = build_dual_curves("ep-test-1", &base_knowledge, 1000, &selector);
    assert_eq!(report.r_curve.len(), HORIZONS_MS.len());
    assert_eq!(report.c_curve.len(), HORIZONS_MS.len());

    // Continuous survival broke at 500ms (-5_000), so continuous max is 250ms
    assert_eq!(report.continuous_survival_ms, 250);
    // Pointwise survival at 1000ms was positive (2_000)
    assert_eq!(report.pointwise_survival_ms, 1000);

    // C curve at 0ms must be marked UNKNOWN/FUTURE_KNOWLEDGE because knowledge was computed at 1030 > 1000
    assert_eq!(report.c_curve[0].status, "UNKNOWN");
    assert_eq!(
        report.c_curve[0].reason.as_deref(),
        Some("FUTURE_KNOWLEDGE")
    );
}

#[test]
fn test_mrp15_failure_domain_independence() {
    let unanimous = vec![
        ("domain_a".into(), "0xhash1".into()),
        ("domain_b".into(), "0xhash1".into()),
    ];
    assert!(independent_agreement(&unanimous, 2).unwrap());

    // Disagreement between failure domains must return StateMismatch
    let conflicting = vec![
        ("domain_a".into(), "0xhash1".into()),
        ("domain_b".into(), "0xhash2".into()),
    ];
    assert!(independent_agreement(&conflicting, 2).is_err());
}

#[test]
fn test_cycle_route_validation() {
    let usdc = TokenId::new(4663, "0xaf88d065e77c8cc2239327c5edb3a432268e5831").unwrap();
    let weth = TokenId::new(4663, "0x82af49447d8a07e3bd95bd0d56f35241523fbab1").unwrap();
    let arb = TokenId::new(4663, "0x912ce59144191c1204e64559fe8253a0e49e6548").unwrap();

    let valid_route = CycleRoute {
        hops: vec![
            SwapHop {
                pool_address: "0xpool1".into(),
                venue: "Uniswap V3".into(),
                token_in: usdc.clone(),
                token_out: weth.clone(),
                fee: 500,
                conflict_id: None,
            },
            SwapHop {
                pool_address: "0xpool2".into(),
                venue: "Uniswap V3".into(),
                token_in: weth.clone(),
                token_out: arb.clone(),
                fee: 3000,
                conflict_id: None,
            },
            SwapHop {
                pool_address: "0xpool3".into(),
                venue: "Uniswap V3".into(),
                token_in: arb.clone(),
                token_out: usdc.clone(),
                fee: 500,
                conflict_id: None,
            },
        ],
        base_token: usdc.clone(),
    };
    assert!(valid_route.validate().is_ok());

    // Broken continuity
    let broken_route = CycleRoute {
        hops: vec![
            SwapHop {
                pool_address: "0xpool1".into(),
                venue: "Uniswap V3".into(),
                token_in: usdc.clone(),
                token_out: weth.clone(),
                fee: 500,
                conflict_id: None,
            },
            SwapHop {
                pool_address: "0xpool2".into(),
                venue: "Uniswap V3".into(),
                token_in: arb.clone(),
                token_out: usdc.clone(),
                fee: 3000,
                conflict_id: None,
            },
        ],
        base_token: usdc.clone(),
    };
    assert!(broken_route.validate().is_err());

    // Duplicate pool address
    let dup_route = CycleRoute {
        hops: vec![
            SwapHop {
                pool_address: "0xpool1".into(),
                venue: "Uniswap V3".into(),
                token_in: usdc.clone(),
                token_out: weth.clone(),
                fee: 500,
                conflict_id: None,
            },
            SwapHop {
                pool_address: "0xpool1".into(),
                venue: "Uniswap V3".into(),
                token_in: weth.clone(),
                token_out: usdc.clone(),
                fee: 500,
                conflict_id: None,
            },
        ],
        base_token: usdc,
    };
    assert!(dup_route.validate().is_err());
}

#[tokio::test]
async fn test_full_sqlite_and_rest_api() {
    let dir = tempdir().unwrap();
    let db_file = dir.path().join("test_store.db");
    let db_path = db_file.to_str().unwrap();

    let store = Store::open(db_path, false).await.unwrap();

    // Verify all 11 tables operations
    let run_id = "test-run-1";
    store
        .record_run(run_id, "DEMO_SYNTHETIC", "RUNNING", 1000, "cfg_hash")
        .await
        .unwrap();

    let anchor = Anchor {
        chain_id: 4663,
        block_number: 100,
        block_hash: format!("0x{}", "11".repeat(32)),
        complete_prefix: true,
    };
    store
        .save_state_anchor(&anchor, "TEST_AGREEMENT", 1000, 1000)
        .await
        .unwrap();

    let episode_id = "ep-1";
    store
        .save_episode(
            episode_id,
            run_id,
            "0xroute",
            "0xbase",
            "500000000",
            "Q",
            Some("501000000"),
            None,
        )
        .await
        .unwrap();

    let anchor_id = anchor.anchor_id();
    let proof = rh_ats::evidence::BoundaryProof {
        feed_block_number: 100,
        feed_block_hash: anchor.block_hash.clone(),
        complete_prefix: true,
        covered_through_ms: 1000,
        source_agreement: "TEST_AGREEMENT".into(),
    };
    store
        .save_curve_point_v6(
            episode_id,
            "R",
            0,
            "OK",
            None,
            None,
            "TEST_AGREEMENT",
            Some("1000000"),
            Some("1000000"),
            Some(&anchor_id),
            Some(1000),
            Some(1000),
            Some(1000),
            Some(1000),
            Some(1000),
            Some(0),
            Some("12ms_BLOCK_TICK"),
            Some("test-boot"),
            Some(&proof),
        )
        .await
        .unwrap();
    store
        .save_curve_point_v6(
            episode_id,
            "C",
            0,
            "UNKNOWN",
            Some("BOUNDARY_UNPROVEN"),
            Some("BOUNDARY_UNPROVEN"),
            "TEST_AGREEMENT",
            None,
            None,
            Some(&anchor_id),
            Some(1020),
            Some(1020),
            Some(1020),
            Some(1020),
            Some(1020),
            Some(0),
            Some("12ms_BLOCK_TICK"),
            Some("test-boot"),
            None,
        )
        .await
        .unwrap();

    let sc = rh_ats::scheduler::CapitalScenarioRecord {
        scenario_id: format!("{}:0xbase:500U:1000ms", run_id),
        run_id: run_id.to_string(),
        base_token_address: "0xbase".to_string(),
        initial_capital_raw: "500000000".to_string(),
        lock_model: "FIXED_1000MS".to_string(),
        turnover_total: Some(1.0),
        turnover_per_day: Some(1.0),
        capital_utilization_amount_time: Some(0.5),
        time_idle_no_position_ms: Some(500),
        scheduled_count: 1,
        completed_count: 1,
        unfinished_count: 0,
        right_censored_count: 0,
        unfinished_amount_raw: "0".to_string(),
        completed_input_raw: "500000000".to_string(),
        conflict_count: 0,
        observed_ms: 1000,
        status: "VALID".to_string(),
    };
    store.save_capital_scenario(&sc).await.unwrap();

    let qs_id = "qs-engine-cap-1";
    store
        .save_quote_sample(
            qs_id,
            None,
            run_id,
            "0xroute",
            100,
            "500000000",
            "500000000",
            Some(0),
            Some("0"),
            Some(&anchor_id),
            Some(&anchor.block_hash),
            Some(1000),
            "DEMO_SYNTHETIC",
            1000,
            1000,
            1000,
            "TEST_AGREEMENT",
            "12ms_BLOCK_TICK",
            Some(0),
        )
        .await
        .unwrap();

    store
        .save_capital_event_v6(
            "cap-1",
            run_id,
            episode_id,
            "500000000",
            1000,
            2000,
            "0xbase",
            &sc.scenario_id,
            qs_id,
            Some(1000),
        )
        .await
        .unwrap();

    let router = rh_ats::api::app_router(store.clone());

    let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
    let addr = listener.local_addr().unwrap();
    tokio::spawn(async move {
        axum::serve(listener, router).await.unwrap();
    });

    // Test /healthz
    let mut stream = tokio::net::TcpStream::connect(addr).await.unwrap();
    stream
        .write_all(b"GET /healthz HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n")
        .await
        .unwrap();
    let mut resp = Vec::new();
    stream.read_to_end(&mut resp).await.unwrap();
    let resp_str = String::from_utf8_lossy(&resp);
    assert!(resp_str.contains("200 OK"));
    assert!(resp_str.contains("READONLY_DASHBOARD"));

    // Test /api/episodes
    let mut stream = tokio::net::TcpStream::connect(addr).await.unwrap();
    stream
        .write_all(
            b"GET /api/episodes?limit=10 HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n",
        )
        .await
        .unwrap();
    let mut resp = Vec::new();
    stream.read_to_end(&mut resp).await.unwrap();
    let resp_str = String::from_utf8_lossy(&resp);
    assert!(resp_str.contains("200 OK"));
    assert!(resp_str.contains("ep-1"));

    // Test /api/capital without scope returns UNKNOWN (RUN_SCOPE_REQUIRED)
    let mut stream = tokio::net::TcpStream::connect(addr).await.unwrap();
    stream
        .write_all(b"GET /api/capital HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n")
        .await
        .unwrap();
    let mut resp = Vec::new();
    stream.read_to_end(&mut resp).await.unwrap();
    let resp_str = String::from_utf8_lossy(&resp);
    assert!(resp_str.contains("200 OK"));
    assert!(resp_str.contains("RUN_SCOPE_REQUIRED"));

    // Test /api/capital with explicit run_id scope
    let mut stream = tokio::net::TcpStream::connect(addr).await.unwrap();
    stream
        .write_all(b"GET /api/capital?run_id=test-run-1 HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n")
        .await
        .unwrap();
    let mut resp = Vec::new();
    stream.read_to_end(&mut resp).await.unwrap();
    let resp_str = String::from_utf8_lossy(&resp);
    assert!(resp_str.contains("200 OK"));
    assert!(resp_str.contains("USDC"));

    // Test /api/evidence path traversal
    let mut stream = tokio::net::TcpStream::connect(addr).await.unwrap();
    stream.write_all(b"GET /api/evidence/.._etc_passwd HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n").await.unwrap();
    let mut resp = Vec::new();
    stream.read_to_end(&mut resp).await.unwrap();
    let resp_str = String::from_utf8_lossy(&resp);
    assert!(
        resp_str.contains("400 Bad Request")
            || resp_str.contains("404 Not Found")
            || resp_str.contains("403 Forbidden")
    );

    let _ = tokio::fs::remove_file(db_path).await;
}

#[tokio::test]
async fn test_eip1898_fault_injection_mismatched_logs_circuit_break() {
    use rh_ats::config::Config;
    use rh_ats::request::ReadRequest;
    use rh_ats::router::RpcPool;

    let dir = tempdir().unwrap();
    let db_file = dir.path().join("test_eip1898_fault_demo.db");
    let db_path = db_file.to_str().unwrap();

    let mut cfg = Config::load(std::path::Path::new("../config/demo.toml")).unwrap();
    cfg.database = db_path.to_string();
    cfg.providers[0].capabilities.push("logs".into());
    cfg.providers[0]
        .method_micro_units
        .insert("eth_getLogs".into(), 10_000);

    let store = Store::open(&cfg.database, false).await.unwrap();
    let mut pool = RpcPool::new(cfg, store.clone()).await.unwrap();

    let anchor = Anchor {
        chain_id: 4663,
        block_number: 200,
        block_hash: "0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa".into(),
        complete_prefix: true,
    };
    let req = ReadRequest::logs_at(
        anchor,
        200,
        200,
        Some("0x1111111111111111111111111111111111111111"),
        &[],
        10,
        true,
    )
    .unwrap();

    // Normal case: logs have matching blockHash
    let receipt = pool.read(req, None, false).await;
    assert!(receipt.is_ok());

    // Fault scenario: provider ignores EIP-1898 anchor and returns logs with different blockHash
    let fault_anchor = Anchor {
        chain_id: 4663,
        block_number: 200,
        block_hash: format!("0xfa117{:059x}", 1),
        complete_prefix: true,
    };
    let fault_req = ReadRequest::logs_at(
        fault_anchor,
        200,
        200,
        Some("0x1111111111111111111111111111111111111111"),
        &[],
        10,
        true,
    )
    .unwrap();

    let fault_res = pool.read(fault_req, None, false).await;
    match fault_res {
        Err(AtsError::StateMismatch) => {}
        other => panic!("Expected AtsError::StateMismatch, got: {:?}", other),
    }

    drop(pool);
    drop(store);
    let _ = tokio::fs::remove_file(db_path).await;
    let _ = tokio::fs::remove_file(format!("{}-shm", db_path)).await;
    let _ = tokio::fs::remove_file(format!("{}-wal", db_path)).await;
}

#[tokio::test]
async fn test_sqlite_wal_version_gate_formal_and_demo() {
    let dir = tempdir().unwrap();
    let formal_db = dir.path().join("test_formal_gate.db");
    let formal_db_str = formal_db.to_str().unwrap();

    // With formal = true, linked SQLite 3.46.1 must be rejected
    let formal_res = Store::open(formal_db_str, true).await;
    match formal_res {
        Err(AtsError::Unsupported("PATCHED_SQLITE_WAL_VERSION_REQUIRED")) => {}
        Err(e) => panic!("Expected PATCHED_SQLITE_WAL_VERSION_REQUIRED, got: {:?}", e),
        Ok(_) => panic!("Expected PATCHED_SQLITE_WAL_VERSION_REQUIRED, got Ok(Store)"),
    }

    // With formal = false (DEMO), Store::open succeeds
    let demo_db = dir.path().join("test_demo_gate.db");
    let demo_db_str = demo_db.to_str().unwrap();
    let demo_res = Store::open(demo_db_str, false).await;
    assert!(demo_res.is_ok(), "DEMO mode should open successfully");
}

#[tokio::test]
async fn test_cli_replay_persistence_complete() {
    let manifest_dir = std::path::Path::new(env!("CARGO_MANIFEST_DIR"));
    let root = manifest_dir.parent().expect("workspace root");
    let temp = tempfile::tempdir().unwrap();
    let test_db_path = temp.path().join("test_demo_cli_replay_regression.db");
    let test_cfg_path = temp.path().join("test_demo_cli_replay_regression.toml");

    // Build isolated config pointing to target/test_cli_replay_regression.db
    let demo_cfg_path = root.join("config/demo.toml");
    let cfg_content = tokio::fs::read_to_string(&demo_cfg_path)
        .await
        .expect("read config/demo.toml");
    let customized_cfg = cfg_content.replace(
        "data/demo/ats.sqlite",
        test_db_path.to_str().expect("db path string"),
    );
    tokio::fs::write(&test_cfg_path, customized_cfg)
        .await
        .expect("write test config");

    let unique_run_id = format!("replay-regress-{}", uuid::Uuid::new_v4());

    // Execute the real CLI ats binary: ats replay --config <test_cfg> --run-id <unique_run_id>
    let ats_bin = env!("CARGO_BIN_EXE_ats");
    let output = std::process::Command::new(ats_bin)
        .current_dir(root)
        .arg("replay")
        .arg("--config")
        .arg(&test_cfg_path)
        .arg("--run-id")
        .arg(&unique_run_id)
        .output()
        .expect("execute ats replay binary");

    assert!(
        output.status.success(),
        "CLI replay failed with exit code {:?}, stderr: {}",
        output.status.code(),
        String::from_utf8_lossy(&output.stderr)
    );

    // Verify persistence in SQLite
    let store = Store::open(test_db_path.to_str().unwrap(), false)
        .await
        .expect("open test store");

    // Verify run record ends as COMPLETE
    let run = store
        .get_run(&unique_run_id)
        .await
        .expect("query run")
        .expect("run record must exist");
    assert_eq!(run["status"], "COMPLETE");
    assert_eq!(run["data_kind"], "DEMO_SYNTHETIC");
    assert!(run["live_pnl"].is_null());

    // Verify ATS-08 storage separation in SQLite directly
    let pool = store.pool();
    let windows_count: i64 =
        sqlx::query_scalar("SELECT COUNT(*) FROM opportunity_windows WHERE run_id = ?")
            .bind(&unique_run_id)
            .fetch_one(pool)
            .await
            .expect("count windows");
    assert_eq!(
        windows_count, 2,
        "Replay must persist 2 opportunity windows"
    );

    let quote_samples_count: i64 =
        sqlx::query_scalar("SELECT COUNT(*) FROM opportunity_quote_samples WHERE run_id = ?")
            .bind(&unique_run_id)
            .fetch_one(pool)
            .await
            .expect("count quote samples");
    assert_eq!(
        quote_samples_count, 35,
        "Must have exactly 35 quote samples (5 blocks * 7 sizes)"
    );

    let decisions_count: i64 =
        sqlx::query_scalar("SELECT COUNT(*) FROM capital_decision_ledger WHERE run_id = ?")
            .bind(&unique_run_id)
            .fetch_one(pool)
            .await
            .expect("count capital decisions");
    assert_eq!(
        decisions_count, 140,
        "Must persist 140 decisions (35 quotes * 4 scenarios)"
    );

    let episodes_count: i64 = sqlx::query_scalar("SELECT COUNT(*) FROM episodes WHERE run_id = ?")
        .bind(&unique_run_id)
        .fetch_one(pool)
        .await
        .expect("count episodes");
    assert_eq!(
        episodes_count, 2,
        "Replay must produce 2 representative episodes"
    );

    let curve_points_count: i64 = sqlx::query_scalar("SELECT COUNT(*) FROM curve_points")
        .fetch_one(pool)
        .await
        .expect("count curve points");
    assert_eq!(
        curve_points_count, 24,
        "Replay must produce 24 curve points (12 per window)"
    );

    let capital_scenarios_count: i64 =
        sqlx::query_scalar("SELECT COUNT(*) FROM capital_scenarios WHERE run_id = ?")
            .bind(&unique_run_id)
            .fetch_one(pool)
            .await
            .expect("count capital scenarios");
    assert_eq!(
        capital_scenarios_count, 4,
        "Must persist 4 capital scenarios"
    );

    // Verify each of the 4 scenarios has exactly 35 decisions
    let scenario_counts: Vec<(String, i64)> = sqlx::query_as(
        "SELECT scenario_id, COUNT(*) FROM capital_decision_ledger WHERE run_id = ? GROUP BY scenario_id ORDER BY scenario_id",
    )
    .bind(&unique_run_id)
    .fetch_all(pool)
    .await
    .expect("group decisions by scenario");
    assert_eq!(
        scenario_counts.len(),
        4,
        "Must have decisions for all 4 scenarios"
    );
    for (sc_id, cnt) in &scenario_counts {
        assert_eq!(
            *cnt, 35,
            "Scenario {} must have exactly 35 decisions",
            sc_id
        );
    }

    // Verify observable differences in selected quote/amount across 4 scenarios
    let sc_100_selected: Vec<(String, String)> = sqlx::query_as(
        "SELECT quote_sample_id, amount_in_raw FROM capital_decision_ledger WHERE run_id = ? AND scenario_id LIKE '%:100U:%' AND decision = 'SELECTED' ORDER BY block_number, amount_in_raw",
    )
    .bind(&unique_run_id)
    .fetch_all(pool)
    .await
    .expect("selected for 100u");

    let sc_300_selected: Vec<(String, String)> = sqlx::query_as(
        "SELECT quote_sample_id, amount_in_raw FROM capital_decision_ledger WHERE run_id = ? AND scenario_id LIKE '%:300U:%' AND decision = 'SELECTED' ORDER BY block_number, amount_in_raw",
    )
    .bind(&unique_run_id)
    .fetch_all(pool)
    .await
    .expect("selected for 300u");

    let sc_500_selected: Vec<(String, String)> = sqlx::query_as(
        "SELECT quote_sample_id, amount_in_raw FROM capital_decision_ledger WHERE run_id = ? AND scenario_id LIKE '%:500U:%' AND decision = 'SELECTED' ORDER BY block_number, amount_in_raw",
    )
    .bind(&unique_run_id)
    .fetch_all(pool)
    .await
    .expect("selected for 500u");

    let sc_1000_selected: Vec<(String, String)> = sqlx::query_as(
        "SELECT quote_sample_id, amount_in_raw FROM capital_decision_ledger WHERE run_id = ? AND scenario_id LIKE '%:1000U:%' AND decision = 'SELECTED' ORDER BY block_number, amount_in_raw",
    )
    .bind(&unique_run_id)
    .fetch_all(pool)
    .await
    .expect("selected for 1000u");

    assert!(!sc_100_selected.is_empty(), "100u has selected decisions");
    assert!(!sc_300_selected.is_empty(), "300u has selected decisions");
    assert!(!sc_500_selected.is_empty(), "500u has selected decisions");
    assert!(!sc_1000_selected.is_empty(), "1000u has selected decisions");

    assert_ne!(
        sc_100_selected, sc_300_selected,
        "Observable difference between 100u and 300u"
    );
    assert_ne!(
        sc_300_selected, sc_500_selected,
        "Observable difference between 300u and 500u"
    );
    assert_ne!(
        sc_500_selected, sc_1000_selected,
        "Observable difference between 500u and 1000u"
    );

    let max_amt_100 = sc_100_selected
        .iter()
        .map(|(_, a)| a.parse::<u128>().unwrap())
        .max()
        .unwrap();
    let max_amt_1000 = sc_1000_selected
        .iter()
        .map(|(_, a)| a.parse::<u128>().unwrap())
        .max()
        .unwrap();
    assert!(
        max_amt_1000 > max_amt_100,
        "1000u scenario selects larger amounts than 100u"
    );

    // Verify zero orphan events in capital_events
    let orphan_events_count: i64 = sqlx::query_scalar(
        "SELECT COUNT(*) FROM capital_events ce
         LEFT JOIN capital_decision_ledger cdl
           ON ce.event_id = cdl.event_id
           AND ce.scenario_id = cdl.scenario_id
           AND ce.quote_sample_id = cdl.quote_sample_id
           AND ce.run_id = cdl.run_id
         WHERE cdl.decision_id IS NULL OR cdl.decision != 'SELECTED'",
    )
    .fetch_one(pool)
    .await
    .expect("count orphan events");
    assert_eq!(
        orphan_events_count, 0,
        "No orphan events permitted in capital_events"
    );

    // Verify recovery / repeat CLI replay idempotency
    drop(store);
    let output2 = std::process::Command::new(ats_bin)
        .current_dir(root)
        .arg("replay")
        .arg("--config")
        .arg(&test_cfg_path)
        .arg("--run-id")
        .arg(&unique_run_id)
        .output()
        .expect("execute ats replay repeat recovery");
    assert!(
        output2.status.success(),
        "Repeat CLI replay must succeed: stderr={}",
        String::from_utf8_lossy(&output2.stderr)
    );

    let store2 = Store::open(test_db_path.to_str().unwrap(), false)
        .await
        .expect("reopen store after repeat replay");
    let pool2 = store2.pool();

    let decisions_count2: i64 =
        sqlx::query_scalar("SELECT COUNT(*) FROM capital_decision_ledger WHERE run_id = ?")
            .bind(&unique_run_id)
            .fetch_one(pool2)
            .await
            .expect("count capital decisions after repeat");
    assert_eq!(
        decisions_count2, 140,
        "Repeat replay must preserve 140 decisions"
    );

    let orphan_after: i64 = sqlx::query_scalar(
        "SELECT COUNT(*) FROM capital_events ce
         LEFT JOIN capital_decision_ledger cdl
           ON ce.event_id = cdl.event_id
           AND ce.scenario_id = cdl.scenario_id
           AND ce.quote_sample_id = cdl.quote_sample_id
           AND ce.run_id = cdl.run_id
         WHERE cdl.decision_id IS NULL OR cdl.decision != 'SELECTED'",
    )
    .fetch_one(pool2)
    .await
    .expect("count orphan events after repeat");
    assert_eq!(
        orphan_after, 0,
        "No orphan events after recovery/repeat replay"
    );

    drop(store2);
    let _ = tokio::fs::remove_file(&test_db_path).await;
    let _ = tokio::fs::remove_file(format!("{}-shm", test_db_path.display())).await;
    let _ = tokio::fs::remove_file(format!("{}-wal", test_db_path.display())).await;
    let _ = tokio::fs::remove_file(&test_cfg_path).await;
}
