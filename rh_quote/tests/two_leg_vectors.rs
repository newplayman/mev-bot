use rh_core::amm_state::PoolState;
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

    PoolQuoteMeta {
        pool: PoolId::Address(parse_address(pool_str).unwrap()),
        token0: parse_address(token0_str).unwrap(),
        token1: parse_address(token1_str).unwrap(),
        fee,
        is_v2: !is_v3 && !is_v4,
        is_v3,
        is_v4,
        tick_spacing,
        hooks: None,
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

    let v4_swap_fee_zfo = item["v4_swap_fee_zfo"].as_u64().map(|v| v as u32);
    let v4_swap_fee_ofz = item["v4_swap_fee_ofz"].as_u64().map(|v| v as u32);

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
        v4_swap_fee_zfo,
        v4_swap_fee_ofz,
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
        ticks: ticks.into(),
        min_observed_tick: item["min"].as_i64().unwrap() as i32,
        max_observed_tick: item["max"].as_i64().unwrap() as i32,
        tick_spacing: item["ts"].as_i64().unwrap() as i32,
        fee_pips: item["fee"].as_u64().unwrap() as u32,
        initialized: item["init"].as_bool().unwrap(),
        v4_protocol_fee: item["v4_proto"].as_u64().map(|v| v as u32),
        v4_lp_fee: item["v4_lp"].as_u64().map(|v| v as u32),
        ..Default::default()
    }
}

#[test]
fn test_two_leg_vectors() {
    let file = File::open("tests/vectors/two_leg_vectors.json")
        .expect("Failed to open two_leg_vectors.json");
    let reader = BufReader::new(file);
    let val: serde_json::Value = serde_json::from_reader(reader).unwrap();
    let arr = val.as_array().expect("Expected JSON array");

    let total = arr.len();
    let mut passed = 0;
    let clock = MockClock::new(10_000_000_000_000, 10_000_000_000_000);

    for item in arr {
        let item_type = item["type"].as_str().unwrap();

        if item_type == "two_leg" {
            let tok_quote = parse_address(item["tok_q"].as_str().unwrap()).unwrap();
            let tok_base = parse_address(item["tok_b"].as_str().unwrap()).unwrap();
            let amount_in = U256::from_str_radix(item["ain"].as_str().unwrap(), 10).unwrap();
            let direction = item["dir"].as_u64().unwrap() as u8;
            let word_boundary = item["wb"].as_bool().unwrap();
            let decimals = item["dec"].as_u64().unwrap() as u8;

            let meta_c = make_pool_meta(&item["mc"]);
            let meta_e = make_pool_meta(&item["me"]);
            let state_c = make_pool_state(&meta_c, &item["sc"]);
            let state_e = make_pool_state(&meta_e, &item["se"]);

            let mut windows = HashMap::new();
            for (k, v) in item["wins"].as_object().unwrap() {
                windows.insert(k.clone(), make_window(v));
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

            let mut leg_info = Some(GridLegInfo::default());
            let (res, _elapsed) = local_quote_two_leg(
                tok_quote,
                tok_base,
                amount_in,
                &meta_c,
                &meta_e,
                &state_c,
                &state_e,
                &windows,
                Some(&fee_table),
                decimals,
                direction,
                &mut leg_info,
                word_boundary,
                &clock,
            );

            let exp_res = &item["res"];
            assert_eq!(res.ok, exp_res["ok"].as_bool().unwrap(), "ok mismatch");
            assert_eq!(res.reason, exp_res["reason"].as_str().unwrap(), "reason mismatch");
            assert_eq!(
                res.size_quote_units,
                U256::from_str_radix(exp_res["sz"].as_str().unwrap(), 10).unwrap(),
                "size mismatch"
            );
            assert_eq!(res.direction, exp_res["dir"].as_u64().unwrap() as u8, "direction mismatch");
            assert_eq!(
                res.leg1_out,
                U256::from_str_radix(exp_res["l1"].as_str().unwrap(), 10).unwrap(),
                "leg1_out mismatch"
            );
            assert_eq!(
                res.leg2_out,
                U256::from_str_radix(exp_res["l2"].as_str().unwrap(), 10).unwrap(),
                "leg2_out mismatch"
            );

            let exp_gross_str = exp_res["gross"].as_str().unwrap();
            let exp_gross = SignedU256::from_dec_str(exp_gross_str).unwrap();
            assert_eq!(res.gross_profit_quote_units, exp_gross, "gross profit mismatch");

            assert_eq!(res.model_cheap, exp_res["mc"].as_u64().unwrap() as u8, "model_cheap mismatch");
            assert_eq!(res.model_expensive, exp_res["me"].as_u64().unwrap() as u8, "model_expensive mismatch");

            let exp_f1 = exp_res["fee1"].as_u64().map(|v| v as u32);
            let exp_f2 = exp_res["fee2"].as_u64().map(|v| v as u32);
            assert_eq!(res.fee_pips_leg1, exp_f1, "fee1 mismatch");
            assert_eq!(res.fee_pips_leg2, exp_f2, "fee2 mismatch");
        } else {
            // search_size
            let lo = U256::from_str_radix(item["lo"].as_str().unwrap(), 10).unwrap();
            let hi = U256::from_str_radix(item["hi"].as_str().unwrap(), 10).unwrap();
            let step = U256::from_str_radix(item["step"].as_str().unwrap(), 10).unwrap();
            let max_evals = item["max_evals"].as_u64().unwrap() as usize;

            let ctype = item["ctype"].as_str().unwrap();
            let cparams = &item["cparams"];

            let (bx, bp, evals) = match ctype {
                "unimodal" => {
                    let peak_x = cparams["peak_x"].as_i64().unwrap();
                    search_optimal_size(
                        |x: U256| {
                            let xi = x.as_limbs()[0] as i64;
                            let diff = xi - peak_x;
                            let profit = -(diff * diff) + 1_000_000_000_000i64;
                            Some(SignedU256::from_i128(profit as i128))
                        },
                        lo,
                        hi,
                        step,
                        max_evals,
                    )
                }
                "increasing" => {
                    search_optimal_size(
                        |x: U256| {
                            let xi = x.as_limbs()[0] as i64;
                            let profit = 2 * xi + 100;
                            Some(SignedU256::from_i128(profit as i128))
                        },
                        lo,
                        hi,
                        step,
                        max_evals,
                    )
                }
                "decreasing" => {
                    search_optimal_size(
                        |x: U256| {
                            let xi = x.as_limbs()[0] as i64;
                            let profit = -3 * xi + 100_000_000i64;
                            Some(SignedU256::from_i128(profit as i128))
                        },
                        lo,
                        hi,
                        step,
                        max_evals,
                    )
                }
                "infeasible_all" => {
                    search_optimal_size(|_: U256| None, lo, hi, step, max_evals)
                }
                "infeasible_upper" => {
                    let feas_hi = cparams["feas_hi"].as_i64().unwrap();
                    let peak_x = cparams["peak_x"].as_i64().unwrap();
                    search_optimal_size(
                        |x: U256| {
                            let xi = x.as_limbs()[0] as i64;
                            if xi > feas_hi {
                                return None;
                            }
                            let diff = xi - peak_x;
                            let profit = -(diff * diff) + 10_000_000_000i64;
                            Some(SignedU256::from_i128(profit as i128))
                        },
                        lo,
                        hi,
                        step,
                        max_evals,
                    )
                }
                _ => panic!("unknown ctype: {ctype}"),
            };

            let exp_bx = U256::from_str_radix(item["bx"].as_str().unwrap(), 10).unwrap();
            let exp_bp = item["bp"]
                .as_str()
                .map(|s| SignedU256::from_dec_str(s).unwrap())
                .unwrap_or(SignedU256 {
                    is_neg: true,
                    mag: U256::from(1),
                });
            let exp_evals = item["evals"].as_u64().unwrap() as usize;

            assert_eq!(bx, exp_bx, "search best_x mismatch for {ctype}");
            assert_eq!(bp, exp_bp, "search best_profit mismatch for {ctype}");
            assert_eq!(evals, exp_evals, "search evals mismatch for {ctype}");
        }

        passed += 1;
    }

    println!("two_leg {}/{} passed", passed, total);
    assert_eq!(passed, total);
}
