//! P4e-3 minor 8b: SubmitInput::from_json must reject negative numbers (never wrap via `as u64`).
use rh_submit::{SubmitError, SubmitInput};
use serde_json::{json, Value};

fn base() -> Value {
    json!({
        "order": {
            "order_id": "o1",
            "tax_status": "KNOWN",
            "tax_cost_usd": 0.0,
            "tax_deficit_bps_cheap": 0.0,
            "tax_deficit_bps_expensive": 0.0
        },
        "l2_head_block": 100u64,
        "now_unix": 1_700_000_000.0,
        "gas_price_wei": 1_000_000_000u64,
        "eth_usd": 2500.0,
        "quote_token_usd": 1.0,
        "nonce": 7u64,
        "gas_limit": 1_000_000u64,
    })
}

fn rejects(field: &str, v: Value) {
    let mut j = base();
    j[field] = v.clone();
    if field == "gas_limit_est" {
        j.as_object_mut().unwrap().remove("gas_limit");
    }
    match SubmitInput::from_json(&j) {
        Err(SubmitError::InvalidInput(_)) => {}
        other => panic!("field {field}={v} must be rejected, got {:?}", other.map(|i| i.gas_limit)),
    }
}

#[test]
fn baseline_is_accepted_so_rejections_are_attributable() {
    let i = SubmitInput::from_json(&base()).expect("baseline must parse");
    assert_eq!(i.gas_limit, 1_000_000);
}

#[test]
fn negative_numbers_are_rejected_in_every_integer_field() {
    rejects("gas_limit", json!(-1));
    rejects("gas_limit", json!(-9_000_000_000i64));
    rejects("gas_limit", json!("-5"));
    rejects("gas_limit_est", json!(-1));
    rejects("l2_head_block", json!(-1));
    rejects("gas_price_wei", json!(-1));
    // max_fee / priority fee: negative must not silently become a huge u128 or be ignored
    let mut j = base();
    j["max_fee_per_gas"] = json!(-1);
    let i = SubmitInput::from_json(&j).expect("negative max_fee falls back to the model default");
    assert_ne!(i.max_fee_per_gas, u128::MAX, "negative must never wrap to a huge value");
    assert!(i.max_fee_per_gas < 1u128 << 64);
    let mut j = base();
    j["max_priority_fee_per_gas"] = json!(-1);
    let i = SubmitInput::from_json(&j).unwrap();
    assert_eq!(i.max_priority_fee_per_gas, 0);
}
