//! P4e-3 items 3 and 5: the gas model is wired into the production input path
//! (`SubmitInput::from_json` / `SubmitInput::worst_case_wei`) and its constants match Python 8eef5af.

use rh_submit::gas_model::{self, validate_multipliers};
use rh_submit::{SubmitError, SubmitInput};
use serde_json::{json, Value};

fn base() -> Value {
    json!({
        "order": {"order_id": "o1", "tax_status": "KNOWN", "tax_cost_usd": 0.0, "tax_deficit_bps_cheap": 0.0, "tax_deficit_bps_expensive": 0.0},
        "l2_head_block": 100u64,
        "now_unix": 1_700_000_000.0,
        "gas_price_wei": 1_000_000_000u64,
        "eth_usd": 2500.0,
        "quote_token_usd": 1.0,
        "nonce": 7u64,
    })
}

#[test]
fn constants_match_python_8eef5af() {
    // live_runner.py:120-121, live_submitter.py:117-118
    assert_eq!(gas_model::DEFAULT_GAS_LIMIT_MULTIPLIER, 1.3);
    assert_eq!(gas_model::DEFAULT_MAX_FEE_MULTIPLIER, 2.0);
    assert_eq!(gas_model::ABSOLUTE_MAX_SPEND_WEI, 10_000_000_000_000_000u128);
    assert_eq!(gas_model::DEFAULT_MAX_SPEND_WEI, 5_000_000_000_000_000u128);
}

#[test]
fn multiplier_validation_matches_python_rules() {
    assert!(validate_multipliers(1.0, 1.0).is_ok());
    assert!(validate_multipliers(1.3, 2.0).is_ok());
    assert!(validate_multipliers(0.999, 2.0).is_err());
    assert!(validate_multipliers(1.3, 0.999).is_err());
    assert!(validate_multipliers(1.3, f64::NAN).is_err());
    assert!(validate_multipliers(f64::NAN, 2.0).is_err());
    assert!(validate_multipliers(1.3, f64::INFINITY).is_err());
    // Python accepts +inf for gas_limit_multiplier at validation time; we are stricter (documented).
    assert!(validate_multipliers(f64::INFINITY, 2.0).is_err());
    assert!(validate_multipliers(-1.0, 2.0).is_err());
}

#[test]
fn from_json_rejects_bad_multipliers() {
    for (k, v) in [("max_fee_multiplier", 0.5), ("gas_limit_multiplier", 0.5), ("max_fee_multiplier", 0.0)] {
        let mut j = base();
        j["gas_limit"] = json!(700_000u64);
        j[k] = json!(v);
        let r = SubmitInput::from_json(&j);
        assert!(matches!(r, Err(SubmitError::InvalidInput(_))), "{k}={v}: {r:?}");
    }
    let mut j = base();
    j["gas_limit"] = json!(700_000u64);
    j["max_fee_multiplier"] = json!("nan");
    assert!(matches!(SubmitInput::from_json(&j), Err(SubmitError::InvalidInput(_))));
}

#[test]
fn absent_max_fee_uses_model_default_multiplier_not_bare_gas_price() {
    let mut j = base();
    j["gas_limit"] = json!(700_000u64);
    let i = SubmitInput::from_json(&j).unwrap();
    // 1_000_000_000 * 2.0 = 2_000_000_000 (literal, not derived from the code under test)
    assert_eq!(i.max_fee_per_gas, 2_000_000_000u128);
    assert_eq!(i.worst_case_wei(), 700_000u128 * 2_000_000_000u128);
}

#[test]
fn explicit_multiplier_and_explicit_max_fee_are_honoured() {
    let mut j = base();
    j["gas_limit"] = json!(700_000u64);
    j["max_fee_multiplier"] = json!(1.5);
    assert_eq!(SubmitInput::from_json(&j).unwrap().max_fee_per_gas, 1_500_000_000u128);
    j["max_fee_per_gas"] = json!(3_000_000_000u64);
    assert_eq!(SubmitInput::from_json(&j).unwrap().max_fee_per_gas, 3_000_000_000u128);
}

#[test]
fn gas_limit_est_is_scaled_by_default_multiplier_but_explicit_gas_limit_is_not() {
    let mut j = base();
    j["gas_limit_est"] = json!(700_000u64);
    // ceil(700000 * 1.3) = 910000 (literal)
    assert_eq!(SubmitInput::from_json(&j).unwrap().gas_limit, 910_000);
    j["gas_limit_multiplier"] = json!(1.0);
    assert_eq!(SubmitInput::from_json(&j).unwrap().gas_limit, 700_000);
    let mut k = base();
    k["gas_limit"] = json!(700_000u64);
    assert_eq!(SubmitInput::from_json(&k).unwrap().gas_limit, 700_000);
}

#[test]
fn gas_model_reexports_the_enforcing_functions() {
    use rh_submit::gas_model::{order_exceeds_gas_cap, settle_order_gas, validate_lease_limits};
    use rh_ctl::types::OutcomeResult;
    assert!(order_exceeds_gas_cap(101, 100));
    assert!(validate_lease_limits(10_000_000_000_000_001, 1).is_err());
    assert_eq!(settle_order_gas(&OutcomeResult::NotIncluded, 9, 0).unwrap().refund_wei, 0);
}
