use rh_quote::LocalTickWindow;
use rh_replay::rpc::{canonical_json, FixtureRpc, TapeRpc};
use rh_replay::window::{
    canonical_pool_key, BootstrapMode, LocalStateStore, LocalWindow,
};
use ruint::aliases::U256;
use std::collections::BTreeMap;
use std::fs::File;
use std::io::BufReader;
use std::path::PathBuf;

const FIXED_TIME: u64 = 10_000_000_000_000;

fn parse_window_from_json(val: &serde_json::Value) -> LocalTickWindow {
    let mut ticks = BTreeMap::new();
    if let Some(ticks_arr) = val.get("ticks").and_then(|v| v.as_array()) {
        for item in ticks_arr {
            if let Some(pair) = item.as_array() {
                if pair.len() == 2 {
                    let tick = pair[0].as_i64().unwrap() as i32;
                    let net = pair[1].as_str().unwrap().parse::<i128>().unwrap();
                    ticks.insert(tick, net);
                }
            }
        }
    }
    let sqrt_price_x96 = val.get("sqrt_price_x96").and_then(|v| v.as_str()).map(|s| {
        U256::from_str_radix(s, 10).unwrap()
    });
    let liquidity = val.get("liquidity").and_then(|v| v.as_str()).map(|s| {
        U256::from_str_radix(s, 10).unwrap()
    });
    LocalTickWindow {
        ticks: ticks.into(),
        min_observed_tick: val["min_observed_tick"].as_i64().unwrap_or(0) as i32,
        max_observed_tick: val["max_observed_tick"].as_i64().unwrap_or(0) as i32,
        tick_spacing: val["tick_spacing"].as_i64().unwrap_or(1) as i32,
        fee_pips: val["fee_pips"].as_u64().unwrap_or(0) as u32,
        initialized: val["initialized"].as_bool().unwrap_or(false),
        last_refresh_block: val.get("last_refresh_block").and_then(|v| v.as_u64()),
        last_refresh_monotonic_ns: val.get("last_refresh_monotonic_ns").and_then(|v| v.as_u64()),
        init_reason: val["init_reason"].as_str().unwrap_or("").to_string(),
        sqrt_price_x96,
        tick: val.get("tick").and_then(|v| v.as_i64()).map(|t| t as i32),
        liquidity,
        bootstrap_calls: val["bootstrap_calls"].as_u64().unwrap_or(0),
        pinned_block: val.get("pinned_block").and_then(|v| v.as_u64()),
        applied_event_max_block: val["applied_event_max_block"].as_u64().unwrap_or(0),
        v4_protocol_fee: val.get("v4_protocol_fee").and_then(|v| v.as_u64()).map(|f| f as u32),
        v4_lp_fee: val.get("v4_lp_fee").and_then(|v| v.as_u64()).map(|f| f as u32),
        onchain_fee_pips: val.get("onchain_fee_pips").and_then(|v| v.as_u64()).map(|f| f as u32),
        onchain_fee_margin_pips: 0,
        onchain_fee_attempted: false,
        onchain_fee_required: false,
        fee_last_confirmed_monotonic_ns: None,
        fee_source: "oracle".to_string(),
        revision: val["revision"].as_u64().unwrap_or(0),
    }
}

fn assert_window_matches(actual: &LocalTickWindow, expected: &serde_json::Value, case_id: &str) {
    let exp_init = expected["initialized"].as_bool().unwrap();
    assert_eq!(
        actual.initialized, exp_init,
        "[{case_id}] initialized mismatch: actual={} expected={}",
        actual.initialized, exp_init
    );

    let exp_reason = expected["init_reason"].as_str().unwrap();
    assert_eq!(
        actual.init_reason, exp_reason,
        "[{case_id}] init_reason mismatch: actual='{}' expected='{}'",
        actual.init_reason, exp_reason
    );

    let exp_tick = expected.get("tick").and_then(|v| v.as_i64()).map(|t| t as i32);
    assert_eq!(
        actual.tick, exp_tick,
        "[{case_id}] tick mismatch: actual={:?} expected={:?}",
        actual.tick, exp_tick
    );

    let exp_ts = expected["tick_spacing"].as_i64().unwrap() as i32;
    assert_eq!(
        actual.tick_spacing, exp_ts,
        "[{case_id}] tick_spacing mismatch: actual={} expected={}",
        actual.tick_spacing, exp_ts
    );

    let exp_min_obs = expected["min_observed_tick"].as_i64().unwrap() as i32;
    assert_eq!(
        actual.min_observed_tick, exp_min_obs,
        "[{case_id}] min_observed_tick mismatch: actual={} expected={}",
        actual.min_observed_tick, exp_min_obs
    );

    let exp_max_obs = expected["max_observed_tick"].as_i64().unwrap() as i32;
    assert_eq!(
        actual.max_observed_tick, exp_max_obs,
        "[{case_id}] max_observed_tick mismatch: actual={} expected={}",
        actual.max_observed_tick, exp_max_obs
    );

    let exp_fee = expected["fee_pips"].as_u64().unwrap() as u32;
    assert_eq!(
        actual.fee_pips, exp_fee,
        "[{case_id}] fee_pips mismatch: actual={} expected={}",
        actual.fee_pips, exp_fee
    );

    let exp_sqrt = expected.get("sqrt_price_x96").and_then(|v| v.as_str()).map(|s| {
        U256::from_str_radix(s, 10).unwrap()
    });
    assert_eq!(
        actual.sqrt_price_x96, exp_sqrt,
        "[{case_id}] sqrt_price_x96 mismatch: actual={:?} expected={:?}",
        actual.sqrt_price_x96, exp_sqrt
    );

    let exp_liq = expected.get("liquidity").and_then(|v| v.as_str()).map(|s| {
        U256::from_str_radix(s, 10).unwrap()
    });
    assert_eq!(
        actual.liquidity, exp_liq,
        "[{case_id}] liquidity mismatch: actual={:?} expected={:?}",
        actual.liquidity, exp_liq
    );

    let exp_v4_proto = expected.get("v4_protocol_fee").and_then(|v| v.as_u64()).map(|f| f as u32);
    assert_eq!(
        actual.v4_protocol_fee, exp_v4_proto,
        "[{case_id}] v4_protocol_fee mismatch: actual={:?} expected={:?}",
        actual.v4_protocol_fee, exp_v4_proto
    );

    let exp_v4_lp = expected.get("v4_lp_fee").and_then(|v| v.as_u64()).map(|f| f as u32);
    assert_eq!(
        actual.v4_lp_fee, exp_v4_lp,
        "[{case_id}] v4_lp_fee mismatch: actual={:?} expected={:?}",
        actual.v4_lp_fee, exp_v4_lp
    );

    let exp_onchain_fee = expected.get("onchain_fee_pips").and_then(|v| v.as_u64()).map(|f| f as u32);
    assert_eq!(
        actual.onchain_fee_pips, exp_onchain_fee,
        "[{case_id}] onchain_fee_pips mismatch: actual={:?} expected={:?}",
        actual.onchain_fee_pips, exp_onchain_fee
    );

    // Ticks comparison
    let mut exp_ticks_map = BTreeMap::new();
    if let Some(arr) = expected.get("ticks").and_then(|v| v.as_array()) {
        for item in arr {
            let p = item.as_array().unwrap();
            let t = p[0].as_i64().unwrap() as i32;
            let net = p[1].as_str().unwrap().parse::<i128>().unwrap();
            exp_ticks_map.insert(t, net);
        }
    }
    assert_eq!(
        actual.ticks.len(), exp_ticks_map.len(),
        "[{case_id}] ticks count mismatch: actual={} expected={}",
        actual.ticks.len(), exp_ticks_map.len()
    );
    for (t, net) in &exp_ticks_map {
        let act_net = actual.ticks.get(t);
        assert_eq!(
            act_net, Some(net),
            "[{case_id}] tick {t} net mismatch: actual={:?} expected={net}",
            act_net
        );
    }

    let exp_boot = expected["bootstrap_calls"].as_u64().unwrap();
    assert_eq!(
        actual.bootstrap_calls, exp_boot,
        "[{case_id}] bootstrap_calls mismatch: actual={} expected={}",
        actual.bootstrap_calls, exp_boot
    );

    let exp_pinned = expected.get("pinned_block").and_then(|v| v.as_u64());
    assert_eq!(
        actual.pinned_block, exp_pinned,
        "[{case_id}] pinned_block mismatch: actual={:?} expected={:?}",
        actual.pinned_block, exp_pinned
    );

    let exp_rev = expected["revision"].as_u64().unwrap();
    assert_eq!(
        actual.revision, exp_rev,
        "[{case_id}] revision mismatch: actual={} expected={}",
        actual.revision, exp_rev
    );
}

fn load_all_vectors() -> Vec<serde_json::Value> {
    let manifest_dir = PathBuf::from(env!("CARGO_MANIFEST_DIR"));
    let vec_file = manifest_dir.join("tests").join("vectors").join("window_vectors.json");
    let f = File::open(&vec_file).unwrap_or_else(|e| panic!("Failed to open {}: {}", vec_file.display(), e));
    let reader = BufReader::new(f);
    serde_json::from_reader(reader).expect("Failed to deserialize window_vectors.json")
}

#[test]
fn test_differential_v3_inits() {
    let all_vecs = load_all_vectors();
    let v3_cases: Vec<&serde_json::Value> = all_vecs
        .iter()
        .filter(|v| v["kind"].as_str() == Some("v3_init"))
        .collect();

    let total = v3_cases.len();
    let degenerate = total < 300;
    let mut passed = 0;

    for (idx, case) in v3_cases.iter().enumerate() {
        let pool_addr = case["pool_addr"].as_str().unwrap();
        let tick_spacing = case["tick_spacing"].as_i64().map(|ts| ts as i32);
        let fee_pips = case["fee_pips"].as_u64().unwrap() as u32;
        let block_ref = case["block_ref"].as_str().unwrap();
        let current_block = case["current_block"].as_u64();
        let reqs = case["requests"].as_array().unwrap();
        let resps = case["responses"].as_array().unwrap();

        let mut rpc = FixtureRpc::new();
        for (req, resp) in reqs.iter().zip(resps.iter()) {
            let m = req["method"].as_str().unwrap();
            let p = req["params"].as_array().unwrap();
            rpc.push_ok(m, p, resp.as_str().unwrap());
        }

        let mut store = LocalStateStore::new(300.0, 16, BootstrapMode::Batch, 256, true);
        let win = store
            .init_v3_window(
                &mut rpc,
                pool_addr,
                tick_spacing,
                fee_pips,
                block_ref,
                current_block,
                Some(true),
                FIXED_TIME,
            )
            .expect("v3 init should succeed");

        // Verify request sequence
        assert_eq!(
            rpc.calls.len(),
            reqs.len(),
            "[v3_init #{idx}] requests count mismatch"
        );
        for (i, (act_call, exp_req)) in rpc.calls.iter().zip(reqs.iter()).enumerate() {
            assert_eq!(
                act_call.0,
                exp_req["method"].as_str().unwrap(),
                "[v3_init #{idx}] call #{i} method mismatch"
            );
            let act_canon = canonical_json(&serde_json::Value::Array(act_call.1.clone()));
            let exp_canon = canonical_json(&exp_req["params"]);
            assert_eq!(
                act_canon, exp_canon,
                "[v3_init #{idx}] call #{i} params mismatch"
            );
        }

        // Verify resulting window state
        assert_window_matches(&win, &case["expected_window"], &format!("v3_init #{idx}"));

        // Verify quote window representation
        let local_win = store.windows.get(&canonical_pool_key(pool_addr)).unwrap();
        assert_eq!(local_win.to_quote_window(), win);

        passed += 1;
    }

    println!("v3_init {passed}/{total} (degenerate={degenerate}, diff=0)");
    assert_eq!(passed, total);
    assert!(!degenerate);
}

#[test]
fn test_differential_v4_inits() {
    let all_vecs = load_all_vectors();
    let v4_cases: Vec<&serde_json::Value> = all_vecs
        .iter()
        .filter(|v| v["kind"].as_str() == Some("v4_init"))
        .collect();

    let total = v4_cases.len();
    let degenerate = total < 300;
    let mut passed = 0;

    for (idx, case) in v4_cases.iter().enumerate() {
        let pool_id = case["pool_id"].as_str().unwrap();
        let pool_manager = case["pool_manager_addr"].as_str().unwrap();
        let tick_spacing = case["tick_spacing"].as_i64().unwrap() as i32;
        let fee_pips = case["fee_pips"].as_u64().unwrap() as u32;
        let block_ref = case["block_ref"].as_str().unwrap();
        let current_block = case["current_block"].as_u64();
        let reqs = case["requests"].as_array().unwrap();
        let resps = case["responses"].as_array().unwrap();

        let mut rpc = FixtureRpc::new();
        for (req, resp) in reqs.iter().zip(resps.iter()) {
            let m = req["method"].as_str().unwrap();
            let p = req["params"].as_array().unwrap();
            rpc.push_ok(m, p, resp.as_str().unwrap());
        }

        let mut store = LocalStateStore::new(300.0, 16, BootstrapMode::Batch, 256, true);
        let win = store
            .init_v4_window(
                &mut rpc,
                pool_id,
                pool_manager,
                tick_spacing,
                fee_pips,
                block_ref,
                current_block,
                FIXED_TIME,
            )
            .expect("v4 init should succeed");

        // Verify request sequence
        assert_eq!(
            rpc.calls.len(),
            reqs.len(),
            "[v4_init #{idx}] requests count mismatch"
        );
        for (i, (act_call, exp_req)) in rpc.calls.iter().zip(reqs.iter()).enumerate() {
            assert_eq!(
                act_call.0,
                exp_req["method"].as_str().unwrap(),
                "[v4_init #{idx}] call #{i} method mismatch"
            );
            let act_canon = canonical_json(&serde_json::Value::Array(act_call.1.clone()));
            let exp_canon = canonical_json(&exp_req["params"]);
            assert_eq!(
                act_canon, exp_canon,
                "[v4_init #{idx}] call #{i} params mismatch"
            );
        }

        // Verify resulting window state
        assert_window_matches(&win, &case["expected_window"], &format!("v4_init #{idx}"));

        // Verify quote window representation
        let local_win = store.windows.get(&canonical_pool_key(pool_id)).unwrap();
        assert_eq!(local_win.to_quote_window(), win);

        passed += 1;
    }

    println!("v4_init {passed}/{total} (degenerate={degenerate}, diff=0)");
    assert_eq!(passed, total);
    assert!(!degenerate);
}

#[test]
fn test_differential_liquidity_events() {
    let all_vecs = load_all_vectors();
    let event_cases: Vec<&serde_json::Value> = all_vecs
        .iter()
        .filter(|v| v["kind"].as_str() == Some("liquidity_event"))
        .collect();

    let total = event_cases.len();
    let degenerate = total < 2000;
    let mut passed = 0;

    // Pre-populate store with the initialized windows (matching Python generate_liquidity_events)
    let mut store = LocalStateStore::new(300.0, 16, BootstrapMode::Batch, 256, true);
    for case in &all_vecs {
        if case["kind"].as_str() == Some("v3_init") {
            let pool_addr = case["pool_addr"].as_str().unwrap();
            let win = parse_window_from_json(&case["expected_window"]);
            store
                .windows
                .insert(canonical_pool_key(pool_addr), LocalWindow::new(win));
        } else if case["kind"].as_str() == Some("v4_init") {
            let pool_id = case["pool_id"].as_str().unwrap();
            let win = parse_window_from_json(&case["expected_window"]);
            store
                .windows
                .insert(canonical_pool_key(pool_id), LocalWindow::new(win));
        }
    }

    for (idx, case) in event_cases.iter().enumerate() {
        let pool_key = case["pool_key"].as_str().unwrap();
        let current_tick = case.get("current_tick").and_then(|v| v.as_i64()).map(|t| t as i32);
        let raw_log = &case["raw_log"];
        let topics: Vec<String> = raw_log["topics"]
            .as_array()
            .unwrap()
            .iter()
            .map(|t| t.as_str().unwrap().to_string())
            .collect();
        let data_hex = raw_log["data"].as_str().unwrap();
        let address = raw_log["address"].as_str().unwrap();
        let block_number = if let Some(s) = raw_log["blockNumber"].as_str() {
            u64::from_str_radix(s.trim_start_matches("0x"), 16).ok()
        } else {
            raw_log["blockNumber"].as_u64()
        };
        let log_index = if let Some(s) = raw_log["logIndex"].as_str() {
            i64::from_str_radix(s.trim_start_matches("0x"), 16).ok()
        } else {
            raw_log["logIndex"].as_i64()
        };

        let was_applied = store.try_apply_liquidity_event(
            &topics,
            data_hex,
            address,
            block_number,
            log_index,
            current_tick,
            None,
        );

        let exp_applied = case["expected_applied"].as_bool().unwrap();
        assert_eq!(
            was_applied, exp_applied,
            "[event #{idx}] was_applied mismatch: actual={was_applied} expected={exp_applied}"
        );

        let after_win = &store.windows.get(&canonical_pool_key(pool_key)).unwrap().window;
        assert_window_matches(after_win, &case["expected_window"], &format!("event #{idx}"));

        passed += 1;
    }

    println!("events {passed}/{total} (degenerate={degenerate}, diff=0)");
    assert_eq!(passed, total);
    assert!(!degenerate);
}

#[test]
fn test_differential_real_tape() {
    let manifest_dir = PathBuf::from(env!("CARGO_MANIFEST_DIR"));
    let tape_path = manifest_dir
        .join("tests")
        .join("fixtures")
        .join("real_100_inits.tape.jsonl.gz");
    assert!(
        tape_path.exists(),
        "Fixture tape not found: {}",
        tape_path.display()
    );

    let all_vecs = load_all_vectors();
    let real_cases: Vec<&serde_json::Value> = all_vecs
        .iter()
        .filter(|v| v["kind"].as_str() == Some("real_tape"))
        .collect();

    let total = real_cases.len();
    let degenerate = total < 100;
    let mut passed = 0;

    let mut tape_rpc = TapeRpc::from_file(&tape_path).expect("Failed to load TapeRpc from fixture");
    let mut store = LocalStateStore::new(300.0, 16, BootstrapMode::Batch, 256, true);

    const V4_POOL_MANAGER_ADDR: &str = "0x8366a39cc670b4001a1121b8f6a443a643e40951";

    for (idx, case) in real_cases.iter().enumerate() {
        let pool_type = case["pool_type"].as_str().unwrap();
        let pool_key = case["pool_key"].as_str().unwrap();
        let tick_spacing = case["tick_spacing"].as_i64().map(|ts| ts as i32);
        let fee_pips = case["fee_pips"].as_u64().unwrap() as u32;
        let block_ref = case["block_ref"].as_str().unwrap();
        let current_block = case["current_block"].as_u64();
        let calls_before = tape_rpc.calls.len();

        let win = if pool_type == "v4" {
            store
                .init_v4_window(
                    &mut tape_rpc,
                    pool_key,
                    V4_POOL_MANAGER_ADDR,
                    tick_spacing.expect("v4 must have tick_spacing"),
                    fee_pips,
                    block_ref,
                    current_block,
                    FIXED_TIME,
                )
                .expect("v4 real tape init should succeed")
        } else {
            store
                .init_v3_window(
                    &mut tape_rpc,
                    pool_key,
                    tick_spacing,
                    fee_pips,
                    block_ref,
                    current_block,
                    Some(true),
                    FIXED_TIME,
                )
                .expect("v3 real tape init should succeed")
        };

        // Check requests issued
        let issued_calls = &tape_rpc.calls[calls_before..];
        let exp_reqs = case["requests"].as_array().unwrap();
        assert_eq!(
            issued_calls.len(),
            exp_reqs.len(),
            "[real_tape #{idx}] requests count mismatch"
        );
        for (i, (act_call, exp_req)) in issued_calls.iter().zip(exp_reqs.iter()).enumerate() {
            assert_eq!(
                act_call.0,
                exp_req["method"].as_str().unwrap(),
                "[real_tape #{idx}] call #{i} method mismatch"
            );
            let act_canon = canonical_json(&serde_json::Value::Array(act_call.1.clone()));
            let exp_canon = canonical_json(&exp_req["params"]);
            assert_eq!(
                act_canon, exp_canon,
                "[real_tape #{idx}] call #{i} params mismatch"
            );
        }

        // Check resulting window
        assert_window_matches(&win, &case["expected_window"], &format!("real_tape #{idx}"));

        passed += 1;
    }

    println!("real_tape {passed}/{total} (degenerate={degenerate}, diff=0)");
    assert_eq!(passed, total);
    assert!(!degenerate);
}
