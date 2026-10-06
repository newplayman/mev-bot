//! N3 / N4: strict plan-config loader. Defaults aligned with Python (live_plan.py @8eef5af), unknown /
//! unimplemented keys are errors, missing required keys are errors, caps are never silently dropped.
use rh_plan::LivePlanConfig;
use serde_json::{json, Value};

const WETH: &str = "0x0bd7d308f8e1639fab988df18a8011f41eacad73";
const USDG: &str = "0x5fc5360d0400a0fd4f2af552add042d716f1d168";
const USDT: &str = "0x38b2d137f8646b2b48981442c5b967d8f4bc9243";

fn good() -> Value {
    json!({
        "executor_version": "v2",
        "v2_guard_band": "profit_band",
        "v2_guard_residual_cap": "on",
        "v2_guard_residual_gas": "once",
        "max_amount_in_by_asset": {USDG: 500000000u64}
    })
}

fn err_of(v: &Value) -> String {
    LivePlanConfig::from_json_strict(v).expect_err("must be refused")
}

#[test]
fn good_config_loads_with_python_aligned_defaults() {
    let c = LivePlanConfig::from_json_strict(&good()).unwrap();
    // quote_tokens default = {WETH, USDG}, NO USDT (Python default_token_decimals)
    assert_eq!(c.quote_tokens.len(), 2);
    assert_eq!(c.quote_tokens.get(WETH), Some(&18));
    assert_eq!(c.quote_tokens.get(USDG), Some(&6));
    assert!(!c.quote_tokens.contains_key(USDT));
    // caps: ONLY what the operator configured (no WETH 10 ETH / USDT 500 USDC default caps)
    assert_eq!(c.max_amount_in_by_asset.len(), 1);
    assert_eq!(c.max_amount_in_by_asset.get(USDG), Some(&500_000_000u128));
    assert!(c.require_base_tax_clear);
    assert_eq!(c.min_effective_excess_bps, 0.0);
}

#[test]
fn each_required_key_missing_is_an_error_naming_the_key() {
    for k in LivePlanConfig::REQUIRED_KEYS {
        let mut v = good();
        v.as_object_mut().unwrap().remove(*k);
        let e = err_of(&v);
        assert!(e.contains(k) && e.contains("required key"), "error for missing {k} must name it as a missing required key: {e}");
    }
}

#[test]
fn unknown_and_unimplemented_keys_are_errors() {
    let mut v = good();
    v["no_such_key"] = json!(1);
    assert!(err_of(&v).contains("unknown key 'no_such_key'"));
    for k in LivePlanConfig::UNIMPLEMENTED_KEYS {
        let mut v = good();
        v[*k] = json!("x");
        let e = err_of(&v);
        assert!(e.contains("not implemented") && e.contains(k), "{k}: {e}");
    }
    // the keys the review named as silently ignored in 8eef5af-era Rust: now either applied or rejected
    for k in ["allowed_v4_hooks", "effective_fee_hurdle"] {
        let mut v = good();
        v[k] = json!("on");
        assert!(LivePlanConfig::from_json_strict(&v).is_err(), "{k}");
    }
}

#[test]
fn formerly_ignored_numeric_keys_are_now_applied() {
    let mut v = good();
    v["gas_limit_est"] = json!(650000);
    v["gas_buffer"] = json!(1.25);
    v["target_net_usd"] = json!(0.5);
    v["slack_blocks"] = json!(30);
    v["slack_seconds"] = json!(4);
    let c = LivePlanConfig::from_json_strict(&v).unwrap();
    assert_eq!(c.gas_limit_est, 650000);
    assert_eq!(c.gas_buffer, 1.25);
    assert_eq!(c.target_net_usd, 0.5);
    assert_eq!(c.slack_blocks, 30);
    assert_eq!(c.slack_seconds, 4);
    // lenient loader (used per order by the submitter) applies them too
    let l = LivePlanConfig::from_json(&v);
    assert_eq!(l.gas_limit_est, 650000);
    assert_eq!(l.slack_blocks, 30);
}

#[test]
fn caps_are_never_silently_dropped_or_defaulted() {
    // empty / zero / negative / float / over-u64 number / non-numeric string / bool
    for bad in [json!({}), json!({USDG: 0}), json!({USDG: -5}), json!({USDG: 1.5}), json!({USDG: "abc"}), json!({USDG: true})] {
        let mut v = good();
        v["max_amount_in_by_asset"] = bad.clone();
        assert!(LivePlanConfig::from_json_strict(&v).is_err(), "cap {bad} must be refused");
    }
    // a raw JSON number above u64 (serde_json parses it as f64 => not an integer) is refused, NOT fallen back to 10 ETH
    let raw: Value = serde_json::from_str(&format!(
        "{{\"executor_version\":\"v2\",\"v2_guard_band\":\"exact\",\"v2_guard_residual_cap\":\"off\",\"v2_guard_residual_gas\":\"double\",\"max_amount_in_by_asset\":{{\"{WETH}\":100000000000000000000}}}}"
    ))
    .unwrap();
    assert!(LivePlanConfig::from_json_strict(&raw).is_err());
    // the same cap as a decimal string works and is exact
    let mut v = good();
    v["max_amount_in_by_asset"] = json!({WETH: "100000000000000000000"});
    let c = LivePlanConfig::from_json_strict(&v).unwrap();
    assert_eq!(c.max_amount_in_by_asset.get(WETH), Some(&100_000_000_000_000_000_000u128));
    // lenient loader keeps the old (lossy) behaviour: documented reason the strict loader exists
}

#[test]
fn enum_and_range_validation_matches_python_post_init() {
    let cases: Vec<(&str, Value)> = vec![
        ("executor_version", json!("v3")),
        ("v2_guard_band", json!("wide")),
        ("v2_guard_residual_cap", json!("maybe")),
        ("v2_guard_residual_gas", json!("thrice")),
        ("v2_guard_adverse_frac", json!(0.6)),
        ("v2_guard_adverse_frac", json!(0.0)),
        ("v2_guard_favorable_bps", json!(2001.0)),
        ("v2_guard_band_max_excess_bps", json!(0.0)),
        ("min_effective_excess_bps", json!(-1.0)),
        ("gas_limit_est", json!(0)),
        ("gas_buffer", json!(0.9)),
        ("target_net_usd", json!(-0.1)),
        ("quote_tokens", json!({})),
        ("quote_tokens", json!({USDG: "six"})),
        ("allow_algebra", json!("yes")),
        ("algebra_pools", json!([1, 2])),
        ("require_base_tax_clear", json!(false)),
    ];
    for (k, bad) in cases {
        let mut v = good();
        v[k] = bad.clone();
        assert!(LivePlanConfig::from_json_strict(&v).is_err(), "{k}={bad} must be refused");
    }
    assert!(LivePlanConfig::from_json_strict(&json!([1, 2])).is_err());
}
