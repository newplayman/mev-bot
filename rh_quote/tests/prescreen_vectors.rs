use rh_core::amm_state::PoolState;
use rh_core::detect::MispriceSignal;
use rh_core::types::{parse_address, PoolId, Venue};
use rh_core::v2_math::{V2FeeTable, V2FeeTableEntry};
use rh_quote::*;
use ruint::aliases::U256;
use std::collections::{BTreeMap, HashMap};
use std::fs::File;
use std::io::BufReader;

fn make_pool_meta(item: &serde_json::Value) -> PoolQuoteMeta {
    let pool_str = item["pool"].as_str().unwrap();
    let token0_str = item["token0"].as_str().unwrap();
    let token1_str = item["token1"].as_str().unwrap();
    let is_v3 = item["is_v3"].as_bool().unwrap();
    let is_v4 = item["is_v4"].as_bool().unwrap();

    let factory = item["factory"]
        .as_str()
        .and_then(|s| parse_address(s).ok());
    let fee = item["fee"].as_u64().map(|v| v as u32);
    let tick_spacing = item["tick_spacing"].as_i64().map(|v| v as i32);
    let hooks = item["hooks"]
        .as_str()
        .and_then(|s| parse_address(s).ok());

    PoolQuoteMeta {
        pool: PoolId::Address(parse_address(pool_str).unwrap()),
        token0: parse_address(token0_str).unwrap(),
        token1: parse_address(token1_str).unwrap(),
        fee,
        is_v2: !is_v3 && !is_v4,
        is_v3,
        is_v4,
        tick_spacing,
        hooks,
        factory,
        usd_volume: None,
        hook_tier: None,
        hook_model: None,
    }
}

fn make_pool_state(meta: &PoolQuoteMeta, item: &serde_json::Value) -> PoolState {
    let venue_str = item["venue"].as_str().unwrap();
    let venue = match venue_str {
        "v3" => Venue::V3,
        "v4" => Venue::V4,
        _ => Venue::V2,
    };

    let reserve0 = item["reserve0"]
        .as_str()
        .map(|s| U256::from_str_radix(s, 10).unwrap());
    let reserve1 = item["reserve1"]
        .as_str()
        .map(|s| U256::from_str_radix(s, 10).unwrap());
    let sqrt_price_x96 = item["sqrt_price_x96"]
        .as_str()
        .map(|s| U256::from_str_radix(s, 10).unwrap());
    let tick = item["tick"].as_i64().map(|v| v as i32);
    let liquidity = item["liquidity"]
        .as_str()
        .map(|s| U256::from_str_radix(s, 10).unwrap());

    PoolState {
        pool: meta.pool,
        venue,
        pair: (meta.token0, meta.token1),
        price: 1.0,
        block_number: 1000,
        tx_hash: None,
        log_index: None,
        updated_local_monotonic_ns: 1000,
        updated_wall_utc: 0.0,
        reserve0,
        reserve1,
        sqrt_price_x96,
        liquidity,
        tick,
        logs_in_block: 1,
        block_to_local_latency_ms: None,
        update_count: 0,
        tx_index: None,
        v4_swap_fee_zfo: None,
        v4_swap_fee_ofz: None,
        reserve_source_tx: None,
        reserve_source_log_index: None,
        reserve_source_block: None,
    }
}

fn make_window(item: &serde_json::Value) -> LocalTickWindow {
    let mut ticks = BTreeMap::new();
    for pair in item["ticks"].as_array().unwrap() {
        let t = pair[0].as_i64().unwrap() as i32;
        let net = pair[1].as_str().unwrap().parse::<i128>().unwrap();
        ticks.insert(t, net);
    }

    LocalTickWindow {
        ticks,
        min_observed_tick: item["min"].as_i64().unwrap() as i32,
        max_observed_tick: item["max"].as_i64().unwrap() as i32,
        tick_spacing: item["ts"].as_i64().unwrap() as i32,
        fee_pips: item["fee"].as_u64().unwrap() as u32,
        initialized: item["init"].as_bool().unwrap(),
        init_reason: item["r"].as_str().unwrap().to_string(),
        last_refresh_block: item["lrb"].as_u64(),
        last_refresh_monotonic_ns: item["mono"].as_u64(),
        pinned_block: item["pin"].as_u64(),
        ..Default::default()
    }
}

fn check_opt_f64_hex(val: Option<f64>, hex_str_opt: Option<&str>, msg: &str, idx: usize) {
    match (val, hex_str_opt) {
        (None, None) => {}
        (Some(v), Some(h)) => {
            let parsed = parse_hex_float(h).unwrap();
            assert_eq!(v.to_bits(), parsed.to_bits(), "{msg} bits mismatch at case {idx}: {v} vs {h}");
        }
        _ => panic!("{msg} presence mismatch at case {idx}: val={val:?}, hex={hex_str_opt:?}"),
    }
}

fn check_f64_hex(val: f64, hex_str: &str, msg: &str, idx: usize) {
    let parsed = parse_hex_float(hex_str).unwrap();
    assert_eq!(val.to_bits(), parsed.to_bits(), "{msg} bits mismatch at case {idx}: {val} vs {hex_str}");
}

#[test]
fn test_prescreen_vectors() {
    let file = File::open("tests/vectors/prescreen_vectors.json")
        .expect("Failed to open prescreen_vectors.json");
    let reader = BufReader::new(file);
    let val: serde_json::Value = serde_json::from_reader(reader).unwrap();
    let arr = val.as_array().expect("Expected JSON array");

    let total = arr.len();
    let mut passed = 0;
    let clock = MockClock::new(10_000_000_000_000, 10_000_000_000_000);

    let mut arithmetic_cache=rh_quote::v2_quote_cache::V2QuoteCache::default();
    for item in arr {
        let sig_obj = &item["sig"];
        let pair_arr = sig_obj["pair"].as_array().unwrap();
        let tok0 = parse_address(pair_arr[0].as_str().unwrap()).unwrap();
        let tok1 = parse_address(pair_arr[1].as_str().unwrap()).unwrap();

        let sig = MispriceSignal {
            pool_cheap: PoolId::Address(parse_address(sig_obj["c"].as_str().unwrap()).unwrap()),
            pool_expensive: PoolId::Address(parse_address(sig_obj["e"].as_str().unwrap()).unwrap()),
            pair: (tok0, tok1),
            price_cheap: 2000.0,
            price_expensive: 2050.0,
            gap_bps: 250.0,
            hurdle_bps: 50.0,
            excess_bps: 200.0,
            fee_cheap_bps: 30.0,
            fee_expensive_bps: 30.0,
            usd_volume_cheap: 100000.0,
            usd_volume_expensive: 100000.0,
            block_number: sig_obj["blk"].as_u64().unwrap(),
            detected_local_monotonic_ns: sig_obj["mono"].as_u64().unwrap(),
            warmup: false,
        };

        let meta_c = make_pool_meta(&item["mc"]);
        let meta_e = make_pool_meta(&item["me"]);

        let mut pool_states = HashMap::new();
        for (k, s) in item["states"].as_object().unwrap() {
            let pid = PoolId::Address(parse_address(k).unwrap());
            let meta_ref = if pid == meta_c.pool { &meta_c } else { &meta_e };
            pool_states.insert(pid, make_pool_state(meta_ref, s));
        }

        let mut windows = HashMap::new();
        for (k, v) in item["wins"].as_object().unwrap() {
            windows.insert(k.clone(), make_window(v));
        }

        let eth_price = item["eth_hex"].as_str().map(|s| parse_hex_float(s).unwrap());

        let mut caps = FlashloanCaps::default();
        if let Some(caps_obj) = item["caps"].as_object() {
            caps.usdg = caps_obj.get("USDG").and_then(|v| v.as_str()).map(|s| U256::from_str_radix(s, 10).unwrap());
            caps.usdc = caps_obj.get("USDC").and_then(|v| v.as_str()).map(|s| U256::from_str_radix(s, 10).unwrap());
            caps.weth = caps_obj.get("WETH").and_then(|v| v.as_str()).map(|s| U256::from_str_radix(s, 10).unwrap());
        }

        let mut fee_table = V2FeeTable::default();
        if let Some(v2_fees_obj) = item["v2_fees"].as_object() {
            for (k, v) in v2_fees_obj {
                if let Ok(addr) = parse_address(k) {
                    fee_table.factories.insert(
                        addr,
                        V2FeeTableEntry {
                            fee_numerator: v["fee_numerator"].as_u64().unwrap() as u32,
                            fee_denominator: v["fee_denominator"].as_u64().unwrap() as u32,
                            source: "test".to_string(),
                            verified: v["verified"].as_bool().unwrap(),
                        },
                    );
                }
            }
        }

        let tax_status = item["tax_probe"].as_object().map(|t| {
            CachedTaxStatus {
                status: t["status"].as_str().unwrap().to_string(),
                deficit_bps_cheap: t["def_c"].as_str().map(|s| parse_hex_float(s).unwrap()),
                deficit_bps_expensive: t["def_e"].as_str().map(|s| parse_hex_float(s).unwrap()),
                recipient_kind_cheap: "V2_PAIR".to_string(),
                recipient_kind_expensive: "V2_PAIR".to_string(),
            }
        });

        let base_fee = item["base_fee"].as_str().map(|s| s.parse::<u64>().unwrap());
        let median_gas = item["gas"].as_u64();
        let min_net_profit = parse_hex_float(item["min_net_hex"].as_str().unwrap()).unwrap();
        let prune_dir = item["prune"].as_bool().unwrap();
        let word_boundary = item["wb"].as_bool().unwrap();

        let is_hooked = item["hooked"].as_bool().unwrap();
        let hook_policy = item["hook_policy"].as_str().unwrap();
        let m_abs_usd = parse_hex_float(item["m_abs_hex"].as_str().unwrap()).unwrap();
        let m_bps = parse_hex_float(item["m_bps_hex"].as_str().unwrap()).unwrap();
        let max_age_s = parse_hex_float(item["max_age_hex"].as_str().unwrap()).unwrap();

        let res = local_prescreen_estimate(
            &sig,
            &meta_c,
            &meta_e,
            &pool_states,
            &windows,
            eth_price,
            Some(&caps),
            Some(&fee_table),
            tax_status.as_ref(),
            base_fee,
            median_gas,
            min_net_profit,
            prune_dir,
            None,
            word_boundary,
            &clock,
        );

        // Exact existing 1000 vectors, warm reuse and fresh market/tax/clock variants.
        for variant in 0..4 {
            let eth=if variant==2 {eth_price.map(|v|v*1.25)} else {eth_price};
            let fee=if variant==1 {base_fee.map(|v|v.saturating_add(10_000_000_000))} else {base_fee};
            let mut tax=tax_status.clone();
            if variant==3 {if let Some(t)=tax.as_mut() {t.deficit_bps_cheap=Some(999.0);}}
            let shifted=MockClock::new(10_000_000_000_000+variant*1_000_000_000,10_000_000_000_000+variant*1_000_000_000);
            let reference=local_prescreen_estimate(&sig,&meta_c,&meta_e,&pool_states,&windows,eth,Some(&caps),Some(&fee_table),tax.as_ref(),fee,median_gas,min_net_profit,prune_dir,None,word_boundary,&shifted);
            for _ in 0..2 {
                let cached=rh_quote::prescreen::local_prescreen_estimate_with_v2_cache(&sig,&meta_c,&meta_e,&pool_states,&windows,eth,Some(&caps),Some(&fee_table),tax.as_ref(),fee,median_gas,min_net_profit,prune_dir,None,word_boundary,&shifted,Some(&mut arithmetic_cache));
                assert_eq!(cached,reference,"complete typed prescreen result variant {variant} at vector {passed}");
                assert_eq!(format!("{cached:?}").as_bytes(),format!("{reference:?}").as_bytes(),"complete ordered Debug bytes including tuple-key grids variant {variant} at vector {passed}");
            }
        }

        let exp_res = &item["res"];
        assert_eq!(res.ok, exp_res["ok"].as_bool().unwrap(), "ok mismatch");
        assert_eq!(res.reason, exp_res["reason"].as_str().unwrap(), "reason mismatch");
        assert_eq!(res.dir1_ok, exp_res["d1_ok"].as_bool().unwrap(), "dir1_ok mismatch");
        assert_eq!(
            res.dir1_size,
            exp_res["d1_sz"].as_str().map(|s| U256::from_str_radix(s, 10).unwrap()),
            "dir1_size mismatch"
        );
        check_opt_f64_hex(res.dir1_size_usd, exp_res["d1_sz_usd"].as_str(), "dir1_size_usd", passed);
        assert_eq!(
            res.dir1_amount_out,
            exp_res["d1_out"].as_str().map(|s| U256::from_str_radix(s, 10).unwrap()),
            "dir1_amount_out mismatch"
        );
        assert_eq!(
            res.dir1_gross,
            exp_res["d1_gross"].as_str().map(|s| SignedU256::from_dec_str(s).unwrap()),
            "dir1_gross mismatch"
        );
        check_opt_f64_hex(res.dir1_gross_usd, exp_res["d1_gross_usd"].as_str(), "dir1_gross_usd", passed);
        check_opt_f64_hex(res.dir1_net_usd, exp_res["d1_net_usd"].as_str(), "dir1_net_usd", passed);

        assert_eq!(res.dir2_ok, exp_res["d2_ok"].as_bool().unwrap(), "dir2_ok mismatch");
        assert_eq!(
            res.dir2_size,
            exp_res["d2_sz"].as_str().map(|s| U256::from_str_radix(s, 10).unwrap()),
            "dir2_size mismatch"
        );
        check_opt_f64_hex(res.dir2_size_usd, exp_res["d2_sz_usd"].as_str(), "dir2_size_usd", passed);
        assert_eq!(
            res.dir2_amount_out,
            exp_res["d2_out"].as_str().map(|s| U256::from_str_radix(s, 10).unwrap()),
            "dir2_amount_out mismatch"
        );
        assert_eq!(
            res.dir2_gross,
            exp_res["d2_gross"].as_str().map(|s| SignedU256::from_dec_str(s).unwrap()),
            "dir2_gross mismatch"
        );
        check_opt_f64_hex(res.dir2_gross_usd, exp_res["d2_gross_usd"].as_str(), "dir2_gross_usd", passed);
        check_opt_f64_hex(res.dir2_net_usd, exp_res["d2_net_usd"].as_str(), "dir2_net_usd", passed);

        assert_eq!(res.best_dir, exp_res["best_dir"].as_u64().map(|v| v as u8), "best_dir mismatch");
        assert_eq!(
            res.best_size,
            exp_res["best_sz"].as_str().map(|s| U256::from_str_radix(s, 10).unwrap()),
            "best_size mismatch"
        );
        check_opt_f64_hex(res.best_size_usd, exp_res["best_sz_usd"].as_str(), "best_size_usd", passed);
        assert_eq!(
            res.best_gross,
            exp_res["best_gross"].as_str().map(|s| SignedU256::from_dec_str(s).unwrap()),
            "best_gross mismatch"
        );
        check_opt_f64_hex(res.best_gross_usd, exp_res["best_gross_usd"].as_str(), "best_gross_usd", passed);
        check_opt_f64_hex(res.best_net_usd, exp_res["best_net_usd"].as_str(), "best_net_usd", passed);

        assert_eq!(res.tax_status, exp_res["tax_status"].as_str().unwrap(), "tax_status mismatch");
        check_f64_hex(res.tax_cost_usd, exp_res["tax_cost_usd"].as_str().unwrap(), "tax_cost_usd", passed);
        assert_eq!(
            res.partial_grid_reason,
            exp_res["pg_reason"].as_str().map(|s| s.to_string()),
            "partial_grid_reason mismatch"
        );

        assert_eq!(res.window_last_refresh_block_cheap, exp_res["lrb_c"].as_u64(), "lrb_c mismatch");
        assert_eq!(res.window_last_refresh_block_expensive, exp_res["lrb_e"].as_u64(), "lrb_e mismatch");
        check_opt_f64_hex(res.window_age_s_cheap, exp_res["age_c"].as_str(), "age_c", passed);
        check_opt_f64_hex(res.window_age_s_expensive, exp_res["age_e"].as_str(), "age_e", passed);
        assert_eq!(res.window_pinned_cheap, exp_res["pin_c"].as_bool(), "pin_c mismatch");
        assert_eq!(res.window_pinned_expensive, exp_res["pin_e"].as_bool(), "pin_e mismatch");
        assert_eq!(res.window_n_ticks_cheap, exp_res["nt_c"].as_u64().map(|v| v as usize), "nt_c mismatch");
        assert_eq!(res.window_n_ticks_expensive, exp_res["nt_e"].as_u64().map(|v| v as usize), "nt_e mismatch");

        let interior = is_partial_grid_interior(&res);
        assert_eq!(interior, item["interior"].as_bool().unwrap(), "is_partial_grid_interior mismatch");

        let dec = prescreen_decide(
            Some(&res),
            is_hooked,
            hook_policy,
            min_net_profit,
            m_abs_usd,
            m_bps,
            0.0,
            None,
            max_age_s,
        );

        let exp_dec = &item["decide"];
        assert_eq!(dec.0, exp_dec["decision"].as_str().unwrap(), "decision mismatch");
        assert_eq!(dec.1, exp_dec["holdout"].as_bool().unwrap(), "holdout mismatch");
        check_opt_f64_hex(dec.2, exp_dec["max_net_hex"].as_str(), "dec max_net", passed);
        check_f64_hex(dec.3, exp_dec["margin_hex"].as_str().unwrap(), "dec margin", passed);
        assert_eq!(dec.4, exp_dec["reason"].as_str().unwrap(), "dec reason mismatch");

        passed += 1;
    }

    println!("prescreen {}/{} passed", passed, total);
    assert_eq!(passed, total);
}
