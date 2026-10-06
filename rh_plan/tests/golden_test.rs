use alloy_primitives::U256;
use rh_plan::{build_live_plan, LivePlanConfig};
use serde_json::Value;
use std::fs::File;
use std::io::{BufRead, BufReader};
use std::path::PathBuf;
use std::str::FromStr;

fn parse_json_u256(v: &Value) -> U256 {
    if let Some(n) = v.as_u64() {
        U256::from(n)
    } else if let Some(s) = v.as_str() {
        U256::from_str(s).unwrap_or_else(|_| panic!("failed to parse U256 from str {}", s))
    } else {
        let s = v.to_string();
        U256::from_str(s.trim_matches('"'))
            .unwrap_or_else(|_| panic!("cannot parse U256 from JSON value {:?}", v))
    }
}

#[test]
fn test_p2_golden() {
    let manifest_dir = PathBuf::from(env!("CARGO_MANIFEST_DIR"));
    let golden_path = manifest_dir.join("../tools/live/golden/p2_golden_15dbb6e.jsonl");

    let file = File::open(&golden_path).unwrap_or_else(|e| {
        panic!(
            "Failed to open golden file at {}: {}",
            golden_path.display(),
            e
        )
    });
    let reader = BufReader::new(file);

    let mut ok_cases_passed = 0usize;
    let mut ok_cases_total = 0usize;
    let mut plan_refuse_passed = 0usize;
    let mut plan_refuse_total = 0usize;

    for (line_idx, line_res) in reader.lines().enumerate() {
        let line = line_res.expect("failed to read line from golden jsonl");
        let line_trimmed = line.trim();
        if line_trimmed.is_empty() {
            continue;
        }

        let case: Value = serde_json::from_str(line_trimmed).unwrap_or_else(|e| {
            panic!("failed to parse JSON at line {}: {}", line_idx + 1, e);
        });

        let expected_type = case.get("expected").and_then(|v| v.as_str()).unwrap_or("");
        let case_id = case.get("case_id").and_then(|v| v.as_str()).unwrap_or("");

        if expected_type == "ok" {
            ok_cases_total += 1;
            let inputs = case.get("inputs").expect("ok case missing inputs");
            let order = inputs.get("order").expect("missing order");
            let l2_head_block = inputs
                .get("l2_head_block")
                .and_then(|v| v.as_i64())
                .expect("missing l2_head_block");
            let now_unix = inputs
                .get("now_unix")
                .and_then(|v| v.as_i64())
                .expect("missing now_unix");
            let gas_price_wei = inputs
                .get("gas_price_wei")
                .and_then(|v| v.as_i64())
                .expect("missing gas_price_wei");
            let eth_usd = inputs
                .get("eth_usd")
                .and_then(|v| v.as_f64())
                .expect("missing eth_usd");
            let quote_token_usd = inputs
                .get("quote_token_usd")
                .and_then(|v| v.as_f64())
                .expect("missing quote_token_usd");
            let gas_limit = inputs
                .get("gas_limit")
                .or_else(|| inputs.get("gas_limit_est"))
                .and_then(|v| v.as_u64())
                .expect("missing gas_limit");
            let cfg_val = inputs.get("config").unwrap_or(&Value::Null);
            let mut cfg = LivePlanConfig::from_json(cfg_val);
            if cfg_val.get("require_base_tax_clear").is_none() {
                // gen_p2_golden.py:306 generated golden samples with require_base_tax_clear=False
                cfg.require_base_tax_clear = false;
            }

            let res = build_live_plan(
                order,
                l2_head_block,
                now_unix,
                gas_price_wei,
                eth_usd,
                quote_token_usd,
                &cfg,
                Some(gas_limit),
            );

            let output = match res {
                Ok(out) => out,
                Err(err) => {
                    panic!("Case {} expected ok, but got Err({}): {}", case_id, err.code, err.detail);
                }
            };

            // Assert plan fields
            let expected_plan = case.get("plan").expect("missing expected plan");
            let exp_leg_a = expected_plan.get("legA").and_then(|v| v.as_str()).unwrap();
            let exp_leg_b = expected_plan.get("legB").and_then(|v| v.as_str()).unwrap();
            let exp_token_quote = expected_plan.get("tokenQuote").and_then(|v| v.as_str()).unwrap();
            let exp_token_base = expected_plan.get("tokenBase").and_then(|v| v.as_str()).unwrap();
            let exp_direction = expected_plan.get("direction").and_then(|v| v.as_u64()).unwrap() as u8;
            let exp_amount_in = parse_json_u256(expected_plan.get("amountIn").unwrap());
            let exp_min_profit = parse_json_u256(expected_plan.get("minProfit").unwrap());
            let exp_deadline = parse_json_u256(expected_plan.get("deadline").unwrap());
            let exp_max_block = parse_json_u256(expected_plan.get("maxBlockNumber").unwrap());

            assert_eq!(output.plan_dto.leg_a.to_lowercase(), exp_leg_a.to_lowercase(), "case {} legA mismatch", case_id);
            assert_eq!(output.plan_dto.leg_b.to_lowercase(), exp_leg_b.to_lowercase(), "case {} legB mismatch", case_id);
            assert_eq!(output.plan_dto.token_quote.to_lowercase(), exp_token_quote.to_lowercase(), "case {} tokenQuote mismatch", case_id);
            assert_eq!(output.plan_dto.token_base.to_lowercase(), exp_token_base.to_lowercase(), "case {} tokenBase mismatch", case_id);
            assert_eq!(output.plan_dto.direction, exp_direction, "case {} direction mismatch", case_id);
            assert_eq!(output.plan_dto.amount_in, exp_amount_in, "case {} amountIn mismatch", case_id);
            assert_eq!(output.plan_dto.min_profit, exp_min_profit, "case {} minProfit mismatch", case_id);
            assert_eq!(output.plan_dto.deadline, exp_deadline, "case {} deadline mismatch", case_id);
            assert_eq!(output.plan_dto.max_block_number, exp_max_block, "case {} maxBlockNumber mismatch", case_id);

            // Assert guards
            let expected_guards = case.get("guards").and_then(|v| v.as_array()).expect("missing expected guards");
            assert_eq!(output.guards_dto.len(), expected_guards.len(), "case {} guards count mismatch", case_id);

            for (g_idx, exp_g) in expected_guards.iter().enumerate() {
                let actual_g = &output.guards_dto[g_idx];
                let exp_kind = exp_g.get("kind").and_then(|v| v.as_u64()).unwrap() as u8;
                let exp_target = exp_g.get("target").and_then(|v| v.as_str()).unwrap();
                let exp_pool_id = exp_g.get("poolId").and_then(|v| v.as_str()).unwrap();
                let exp_lo = parse_json_u256(exp_g.get("lo").unwrap());
                let exp_hi = parse_json_u256(exp_g.get("hi").unwrap());
                let exp_which = exp_g.get("which").and_then(|v| v.as_u64()).unwrap() as u8;

                assert_eq!(actual_g.kind, exp_kind, "case {} guard {} kind mismatch", case_id, g_idx);
                assert_eq!(actual_g.target.to_lowercase(), exp_target.to_lowercase(), "case {} guard {} target mismatch", case_id, g_idx);
                assert_eq!(actual_g.pool_id.to_lowercase(), exp_pool_id.to_lowercase(), "case {} guard {} poolId mismatch", case_id, g_idx);
                assert_eq!(actual_g.lo, exp_lo, "case {} guard {} lo mismatch", case_id, g_idx);
                assert_eq!(actual_g.hi, exp_hi, "case {} guard {} hi mismatch", case_id, g_idx);
                assert_eq!(actual_g.which, exp_which, "case {} guard {} which mismatch", case_id, g_idx);
            }

            // Assert calldata_hex
            let exp_calldata_hex = case.get("calldata_hex").and_then(|v| v.as_str()).unwrap();
            assert_eq!(output.calldata_hex.to_lowercase(), exp_calldata_hex.to_lowercase(), "case {} calldata_hex mismatch", case_id);

            // Assert sim_calldata_hex starts with EXECUTE_ARB_SELECTOR (0x5e24f239)
            assert!(
                output.sim_calldata_hex.to_lowercase().starts_with("0x5e24f239"),
                "case {} sim_calldata_hex must start with 0x5e24f239",
                case_id
            );

            ok_cases_passed += 1;
        } else if expected_type == "refuse" {
            let stage = case.get("stage").and_then(|v| v.as_str()).unwrap_or("");
            if stage == "plan" {
                plan_refuse_total += 1;
                let inputs = case.get("inputs").expect("refuse case missing inputs");
                let order = inputs.get("order").expect("missing order");
                let l2_head_block = inputs
                    .get("l2_head_block")
                    .and_then(|v| v.as_i64())
                    .expect("missing l2_head_block");
                let now_unix = inputs
                    .get("now_unix")
                    .and_then(|v| v.as_i64())
                    .expect("missing now_unix");
                let gas_price_wei = inputs
                    .get("gas_price_wei")
                    .and_then(|v| v.as_i64())
                    .expect("missing gas_price_wei");
                let eth_usd = inputs
                    .get("eth_usd")
                    .and_then(|v| v.as_f64())
                    .expect("missing eth_usd");
                let quote_token_usd = inputs
                    .get("quote_token_usd")
                    .and_then(|v| v.as_f64())
                    .expect("missing quote_token_usd");
                let gas_limit = inputs
                    .get("gas_limit")
                    .or_else(|| inputs.get("gas_limit_est"))
                    .and_then(|v| v.as_u64());
                let cfg_val = inputs.get("config").unwrap_or(&Value::Null);
                let mut cfg = LivePlanConfig::from_json(cfg_val);
                if cfg_val.get("require_base_tax_clear") == Some(&Value::Bool(false)) || cfg_val.get("require_base_tax_clear").is_none() {
                    cfg.require_base_tax_clear = false;
                }

                let res = build_live_plan(
                    order,
                    l2_head_block,
                    now_unix,
                    gas_price_wei,
                    eth_usd,
                    quote_token_usd,
                    &cfg,
                    gas_limit,
                );

                let exp_reject_code = case.get("reject_code").and_then(|v| v.as_str()).unwrap();
                match res {
                    Ok(_) => {
                        panic!("Case {} expected refuse with {}, but got Ok", case_id, exp_reject_code);
                    }
                    Err(err) => {
                        assert_eq!(
                            err.code.as_str(),
                            exp_reject_code,
                            "Case {} reject_code mismatch: got {}, want {}",
                            case_id,
                            err.code.as_str(),
                            exp_reject_code
                        );
                    }
                }

                plan_refuse_passed += 1;
            }
        }
    }

    println!("ok_cases {}/{}", ok_cases_passed, ok_cases_total);
    println!("plan_refuse {}/{}", plan_refuse_passed, plan_refuse_total);

    assert_eq!(ok_cases_total, 370, "expected 370 ok cases in golden");
    assert_eq!(ok_cases_passed, 370, "all 370 ok cases must pass");
    assert_eq!(plan_refuse_total, 13, "expected 13 plan refuse cases in golden");
    assert_eq!(plan_refuse_passed, 13, "all 13 plan refuse cases must pass");
}
