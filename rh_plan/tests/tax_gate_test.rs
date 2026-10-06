use rh_plan::{build_live_plan, LivePlanConfig, PlanRejectCode};
use serde_json::{json, Value};
use std::fs::File;
use std::io::{BufRead, BufReader};
use std::path::PathBuf;

fn load_first_ok_case() -> (Value, i64, i64, i64, f64, f64, u64) {
    let manifest_dir = PathBuf::from(env!("CARGO_MANIFEST_DIR"));
    let golden_path = manifest_dir.join("../tools/live/golden/p2_golden_15dbb6e.jsonl");
    let file = File::open(&golden_path).expect("open golden");
    let reader = BufReader::new(file);

    for line_res in reader.lines() {
        let line = line_res.expect("read line");
        if line.trim().is_empty() {
            continue;
        }
        let case: Value = serde_json::from_str(&line).expect("parse json");
        if case.get("expected").and_then(|v| v.as_str()) == Some("ok") {
            let inputs = case.get("inputs").expect("inputs");
            let order = inputs.get("order").expect("order").clone();
            let l2_head_block = inputs["l2_head_block"].as_i64().unwrap();
            let now_unix = inputs["now_unix"].as_i64().unwrap();
            let gas_price_wei = inputs["gas_price_wei"].as_i64().unwrap();
            let eth_usd = inputs["eth_usd"].as_f64().unwrap();
            let quote_token_usd = inputs["quote_token_usd"].as_f64().unwrap();
            let gas_limit = inputs.get("gas_limit").or_else(|| inputs.get("gas_limit_est")).unwrap().as_u64().unwrap();
            return (order, l2_head_block, now_unix, gas_price_wei, eth_usd, quote_token_usd, gas_limit);
        }
    }
    panic!("no ok case found");
}

#[test]
fn test_tax_gate_states_and_mutation() {
    let (mut base_order, l2_head_block, now_unix, gas_price_wei, eth_usd, quote_token_usd, gas_limit) = load_first_ok_case();
    base_order["tax_deficit_bps_cheap"] = json!(0.0);
    base_order["tax_deficit_bps_expensive"] = json!(0.0);

    // 1. Default config has require_base_tax_clear = true
    let cfg_strict = LivePlanConfig { require_base_tax_clear: true, ..Default::default() };

    // A: UNKNOWN (missing tax_status)
    let mut o_unknown_missing = base_order.clone();
    o_unknown_missing.as_object_mut().unwrap().remove("tax_status");
    let res = build_live_plan(
        &o_unknown_missing,
        l2_head_block,
        now_unix,
        gas_price_wei,
        eth_usd,
        quote_token_usd,
        &cfg_strict,
        Some(gas_limit),
    );
    match res {
        Err(e) => assert_eq!(e.code, PlanRejectCode::PlanTaxUnknown),
        Ok(_) => panic!("expected PlanTaxUnknown for missing tax_status"),
    }

    // B: UNKNOWN (explicit "UNKNOWN")
    let mut o_unknown_explicit = base_order.clone();
    o_unknown_explicit["tax_status"] = json!("UNKNOWN");
    let res = build_live_plan(
        &o_unknown_explicit,
        l2_head_block,
        now_unix,
        gas_price_wei,
        eth_usd,
        quote_token_usd,
        &cfg_strict,
        Some(gas_limit),
    );
    match res {
        Err(e) => assert_eq!(e.code, PlanRejectCode::PlanTaxUnknown),
        Ok(_) => panic!("expected PlanTaxUnknown for tax_status=UNKNOWN"),
    }

    // C: STALE
    let mut o_stale = base_order.clone();
    o_stale["tax_status"] = json!("STALE");
    let res = build_live_plan(
        &o_stale,
        l2_head_block,
        now_unix,
        gas_price_wei,
        eth_usd,
        quote_token_usd,
        &cfg_strict,
        Some(gas_limit),
    );
    match res {
        Err(e) => assert_eq!(e.code, PlanRejectCode::PlanTaxStale),
        Ok(_) => panic!("expected PlanTaxStale for tax_status=STALE"),
    }

    // D: NONZERO (status="NONZERO")
    let mut o_nonzero_status = base_order.clone();
    o_nonzero_status["tax_status"] = json!("NONZERO");
    let res = build_live_plan(
        &o_nonzero_status,
        l2_head_block,
        now_unix,
        gas_price_wei,
        eth_usd,
        quote_token_usd,
        &cfg_strict,
        Some(gas_limit),
    );
    match res {
        Err(e) => assert_eq!(e.code, PlanRejectCode::PlanTaxNonzero),
        Ok(_) => panic!("expected PlanTaxNonzero for tax_status=NONZERO"),
    }

    // E: KNOWN but nonzero tax_cost_usd
    let mut o_nonzero_cost = base_order.clone();
    o_nonzero_cost["tax_status"] = json!("KNOWN");
    o_nonzero_cost["tax_cost_usd"] = json!(12.5);
    let res = build_live_plan(
        &o_nonzero_cost,
        l2_head_block,
        now_unix,
        gas_price_wei,
        eth_usd,
        quote_token_usd,
        &cfg_strict,
        Some(gas_limit),
    );
    match res {
        Err(e) => assert_ne!(e.code, PlanRejectCode::PlanTaxNonzero, "tax_cost_usd alone is not the base-tax gate"),
        Ok(_) => {}
    }

    // F: KNOWN but nonzero tax_deficit_bps
    let mut o_nonzero_deficit = base_order.clone();
    o_nonzero_deficit["tax_status"] = json!("KNOWN");
    o_nonzero_deficit["tax_cost_usd"] = json!("0x0p+0");
    o_nonzero_deficit["tax_deficit_bps_cheap"] = json!(5.0);
    let res = build_live_plan(
        &o_nonzero_deficit,
        l2_head_block,
        now_unix,
        gas_price_wei,
        eth_usd,
        quote_token_usd,
        &cfg_strict,
        Some(gas_limit),
    );
    match res {
        Err(e) => assert_eq!(e.code, PlanRejectCode::PlanTaxNonzero),
        Ok(_) => panic!("expected PlanTaxNonzero for nonzero tax_deficit_bps"),
    }

    // G: KNOWN & zero -> OK
    let mut o_known_zero = base_order.clone();
    o_known_zero["tax_status"] = json!("KNOWN");
    o_known_zero["tax_cost_usd"] = json!("0x0p+0");
    o_known_zero["tax_deficit_bps_cheap"] = json!(0.0);
    o_known_zero["tax_deficit_bps_expensive"] = json!(0.0);
    let res = build_live_plan(
        &o_known_zero,
        l2_head_block,
        now_unix,
        gas_price_wei,
        eth_usd,
        quote_token_usd,
        &cfg_strict,
        Some(gas_limit),
    );
    assert!(res.is_ok(), "expected OK for KNOWN with zero tax, got: {:?}", res);

    // MUTATION PROOF: With require_base_tax_clear = false, UNKNOWN/STALE/NONZERO are NOT rejected by tax gate
    let cfg_lax = LivePlanConfig { require_base_tax_clear: false, ..Default::default() };

    let res_mut_unknown = build_live_plan(
        &o_unknown_missing,
        l2_head_block,
        now_unix,
        gas_price_wei,
        eth_usd,
        quote_token_usd,
        &cfg_lax,
        Some(gas_limit),
    );
    assert!(res_mut_unknown.is_ok(), "mutation proof failed: unknown should pass when tax clear not required");

    let res_mut_stale = build_live_plan(
        &o_stale,
        l2_head_block,
        now_unix,
        gas_price_wei,
        eth_usd,
        quote_token_usd,
        &cfg_lax,
        Some(gas_limit),
    );
    assert!(res_mut_stale.is_ok(), "mutation proof failed: stale should pass when tax clear not required");

    // B1: require_base_tax_clear: false in input JSON cannot disable tax gate; UNKNOWN still REFUSED
    let cfg_from_json = LivePlanConfig::from_json(&serde_json::json!({"require_base_tax_clear": false}));
    assert!(cfg_from_json.require_base_tax_clear, "require_base_tax_clear cannot be disabled via JSON");
    let res_json_unknown = build_live_plan(
        &o_unknown_missing,
        l2_head_block,
        now_unix,
        gas_price_wei,
        eth_usd,
        quote_token_usd,
        &cfg_from_json,
        Some(gas_limit),
    );
    assert_eq!(res_json_unknown.unwrap_err().code, PlanRejectCode::PlanTaxUnknown);

    // M1 / review probe scenarios in rh_plan:
    // 1. known_zero_numeric -> passes
    let mut probe_zero = base_order.clone();
    probe_zero["tax_status"] = json!("KNOWN");
    probe_zero["tax_deficit_bps_cheap"] = json!(0.0);
    probe_zero["tax_deficit_bps_expensive"] = json!(0.0);
    assert!(build_live_plan(&probe_zero, l2_head_block, now_unix, gas_price_wei, eth_usd, quote_token_usd, &cfg_strict, Some(gas_limit)).is_ok());

    // 2. known_no_fields -> PLAN_TAX_UNKNOWN
    let mut probe_no_fields = base_order.clone();
    probe_no_fields["tax_status"] = json!("KNOWN");
    probe_no_fields.as_object_mut().unwrap().remove("tax_cost_usd");
    probe_no_fields.as_object_mut().unwrap().remove("tax_deficit_bps");
    probe_no_fields.as_object_mut().unwrap().remove("tax_deficit_bps_cheap");
    probe_no_fields.as_object_mut().unwrap().remove("tax_deficit_bps_expensive");
    let res = build_live_plan(&probe_no_fields, l2_head_block, now_unix, gas_price_wei, eth_usd, quote_token_usd, &cfg_strict, Some(gas_limit));
    assert_eq!(res.unwrap_err().code, PlanRejectCode::PlanTaxUnknown);

    // 3. known_neg_deficit -> PLAN_TAX_NONZERO (abs(-50.0) > 0)
    let mut probe_neg_deficit = base_order.clone();
    probe_neg_deficit["tax_status"] = json!("KNOWN");
    probe_neg_deficit["tax_deficit_bps_cheap"] = json!(-50.0);
    let res = build_live_plan(&probe_neg_deficit, l2_head_block, now_unix, gas_price_wei, eth_usd, quote_token_usd, &cfg_strict, Some(gas_limit));
    assert_eq!(res.unwrap_err().code, PlanRejectCode::PlanTaxNonzero);

    // 4. known_neg_hex -> PLAN_TAX_NONZERO
    let mut probe_neg_hex = base_order.clone();
    probe_neg_hex["tax_status"] = json!("KNOWN");
    probe_neg_hex["tax_deficit_bps_cheap"] = json!(-8.0);
    let res = build_live_plan(&probe_neg_hex, l2_head_block, now_unix, gas_price_wei, eth_usd, quote_token_usd, &cfg_strict, Some(gas_limit));
    assert_eq!(res.unwrap_err().code, PlanRejectCode::PlanTaxNonzero);

    // 5. known_abc -> PLAN_TAX_UNKNOWN
    let mut probe_abc = base_order.clone();
    probe_abc["tax_status"] = json!("KNOWN");
    probe_abc["tax_deficit_bps_cheap"] = json!("abc");
    let res = build_live_plan(&probe_abc, l2_head_block, now_unix, gas_price_wei, eth_usd, quote_token_usd, &cfg_strict, Some(gas_limit));
    assert_eq!(res.unwrap_err().code, PlanRejectCode::PlanTaxUnknown);

    // 6. known_nan -> PLAN_TAX_UNKNOWN
    let mut probe_nan = base_order.clone();
    probe_nan["tax_status"] = json!("KNOWN");
    probe_nan["tax_deficit_bps_cheap"] = json!("nan");
    let res = build_live_plan(&probe_nan, l2_head_block, now_unix, gas_price_wei, eth_usd, quote_token_usd, &cfg_strict, Some(gas_limit));
    assert_eq!(res.unwrap_err().code, PlanRejectCode::PlanTaxUnknown);

    // 7. known_neginf -> PLAN_TAX_UNKNOWN
    let mut probe_neginf = base_order.clone();
    probe_neginf["tax_status"] = json!("KNOWN");
    probe_neginf["tax_deficit_bps_cheap"] = json!("-inf");
    let res = build_live_plan(&probe_neginf, l2_head_block, now_unix, gas_price_wei, eth_usd, quote_token_usd, &cfg_strict, Some(gas_limit));
    assert_eq!(res.unwrap_err().code, PlanRejectCode::PlanTaxUnknown);

    // 8. known_bool_true -> PLAN_TAX_UNKNOWN
    let mut probe_bool = base_order.clone();
    probe_bool["tax_status"] = json!("KNOWN");
    probe_bool["tax_deficit_bps_cheap"] = json!(true);
    let res = build_live_plan(&probe_bool, l2_head_block, now_unix, gas_price_wei, eth_usd, quote_token_usd, &cfg_strict, Some(gas_limit));
    assert_eq!(res.unwrap_err().code, PlanRejectCode::PlanTaxUnknown);

    // 9. known_null -> PLAN_TAX_UNKNOWN
    let mut probe_null = base_order.clone();
    probe_null["tax_status"] = json!("KNOWN");
    probe_null["tax_deficit_bps"] = json!(null);
    probe_null["tax_cost_usd"] = json!(null);
    probe_null["tax_deficit_bps_cheap"] = json!(null);
    probe_null["tax_deficit_bps_expensive"] = json!(null);
    let res = build_live_plan(&probe_null, l2_head_block, now_unix, gas_price_wei, eth_usd, quote_token_usd, &cfg_strict, Some(gas_limit));
    assert_eq!(res.unwrap_err().code, PlanRejectCode::PlanTaxUnknown);
}
