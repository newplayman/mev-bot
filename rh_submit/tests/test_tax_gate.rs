use rh_submit::{SubmitError, SubmitInput};
use serde_json::{json, Value};
use std::fs::File;
use std::io::{BufRead, BufReader};
use std::path::{Path, PathBuf};

fn get_golden_path() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR"))
        .parent()
        .expect("parent of rh_submit")
        .join("tools/live/golden/p2_golden_15dbb6e.jsonl")
}

fn load_first_ok_inputs() -> Value {
    let file = File::open(get_golden_path()).expect("open golden");
    for line in BufReader::new(file).lines() {
        let line = line.unwrap();
        if line.trim().is_empty() {
            continue;
        }
        let rec: Value = serde_json::from_str(&line).unwrap();
        if rec.get("expected").and_then(|v| v.as_str()) == Some("ok") {
            return rec["inputs"].clone();
        }
    }
    panic!("no golden ok case");
}

#[test]
fn test_submit_input_tax_gate_states_and_mutation() {
    let base_inputs = load_first_ok_inputs();

    // Golden cases have "require_base_tax_clear": false in "config".
    // First verify that when config.require_base_tax_clear is set to true (default):
    let mut inputs_strict = base_inputs.clone();
    inputs_strict["order"]["tax_deficit_bps_cheap"] = json!(0.0);
    inputs_strict["order"]["tax_deficit_bps_expensive"] = json!(0.0);
    inputs_strict["config"]["require_base_tax_clear"] = json!(true);

    // A: UNKNOWN (missing tax_status)
    let mut inputs_unknown_missing = inputs_strict.clone();
    inputs_unknown_missing["order"].as_object_mut().unwrap().remove("tax_status");
    match SubmitInput::from_json(&inputs_unknown_missing) {
        Err(SubmitError::PlanError { code, .. }) => assert_eq!(code, "PLAN_TAX_UNKNOWN"),
        other => panic!("expected PLAN_TAX_UNKNOWN, got {:?}", other),
    }

    // B: UNKNOWN (explicit "UNKNOWN")
    let mut inputs_unknown_explicit = inputs_strict.clone();
    inputs_unknown_explicit["order"]["tax_status"] = json!("UNKNOWN");
    match SubmitInput::from_json(&inputs_unknown_explicit) {
        Err(SubmitError::PlanError { code, .. }) => assert_eq!(code, "PLAN_TAX_UNKNOWN"),
        other => panic!("expected PLAN_TAX_UNKNOWN, got {:?}", other),
    }

    // C: STALE
    let mut inputs_stale = inputs_strict.clone();
    inputs_stale["order"]["tax_status"] = json!("STALE");
    match SubmitInput::from_json(&inputs_stale) {
        Err(SubmitError::PlanError { code, .. }) => assert_eq!(code, "PLAN_TAX_STALE"),
        other => panic!("expected PLAN_TAX_STALE, got {:?}", other),
    }

    // D: NONZERO (status="NONZERO")
    let mut inputs_nonzero = inputs_strict.clone();
    inputs_nonzero["order"]["tax_status"] = json!("NONZERO");
    match SubmitInput::from_json(&inputs_nonzero) {
        Err(SubmitError::PlanError { code, .. }) => assert_eq!(code, "PLAN_TAX_NONZERO"),
        other => panic!("expected PLAN_TAX_NONZERO, got {:?}", other),
    }

    // E: NONZERO tax_cost_usd
    let mut inputs_nonzero_cost = inputs_strict.clone();
    inputs_nonzero_cost["order"]["tax_status"] = json!("KNOWN");
    inputs_nonzero_cost["order"]["tax_cost_usd"] = json!(10.0);
    assert!(SubmitInput::from_json(&inputs_nonzero_cost).is_ok(), "tax_cost_usd alone does not decide the base-tax gate");

    // F: NONZERO tax_deficit_bps
    let mut inputs_nonzero_deficit = inputs_strict.clone();
    inputs_nonzero_deficit["order"]["tax_status"] = json!("KNOWN");
    inputs_nonzero_deficit["order"]["tax_cost_usd"] = json!("0x0p+0");
    inputs_nonzero_deficit["order"]["tax_deficit_bps_cheap"] = json!(2.5);
    match SubmitInput::from_json(&inputs_nonzero_deficit) {
        Err(SubmitError::PlanError { code, .. }) => assert_eq!(code, "PLAN_TAX_NONZERO"),
        other => panic!("expected PLAN_TAX_NONZERO, got {:?}", other),
    }

    // G: KNOWN & ZERO -> passes tax gate
    let mut inputs_known_zero = inputs_strict.clone();
    inputs_known_zero["order"]["tax_status"] = json!("KNOWN");
    inputs_known_zero["order"]["tax_cost_usd"] = json!("0x0p+0");
    inputs_known_zero["order"]["tax_deficit_bps_cheap"] = json!(0.0);
    inputs_known_zero["order"]["tax_deficit_bps_expensive"] = json!(0.0);
    assert!(SubmitInput::from_json(&inputs_known_zero).is_ok());

    // every zero spelling of a hex float passes; a non-zero hex float is refused
    for z in ["0x0.0p+0", "-0x0.0p+0", "0x0.0000p+0"] {
        let mut i = inputs_known_zero.clone();
        i["order"]["tax_cost_usd"] = json!(z);
        assert!(SubmitInput::from_json(&i).is_ok(), "zero spelling {z} must pass");
    }
    let mut nz = inputs_known_zero.clone();
    nz["order"]["tax_deficit_bps_cheap"] = json!(0.125);
    assert!(SubmitInput::from_json(&nz).is_err(), "non-zero hex float must be refused");

    // B1: require_base_tax_clear: false in input JSON CANNOT bypass the tax gate in from_json
    let mut inputs_lax = base_inputs.clone();
    inputs_lax["config"]["require_base_tax_clear"] = json!(false);
    inputs_lax["order"]["tax_status"] = json!("UNKNOWN");
    match SubmitInput::from_json(&inputs_lax) {
        Err(SubmitError::PlanError { code, .. }) => assert_eq!(code, "PLAN_TAX_UNKNOWN"),
        other => panic!("expected PLAN_TAX_UNKNOWN, got {:?}", other),
    }

    inputs_lax["order"]["tax_status"] = json!("STALE");
    match SubmitInput::from_json(&inputs_lax) {
        Err(SubmitError::PlanError { code, .. }) => assert_eq!(code, "PLAN_TAX_STALE"),
        other => panic!("expected PLAN_TAX_STALE, got {:?}", other),
    }

    inputs_lax["order"]["tax_status"] = json!("NONZERO");
    match SubmitInput::from_json(&inputs_lax) {
        Err(SubmitError::PlanError { code, .. }) => assert_eq!(code, "PLAN_TAX_NONZERO"),
        other => panic!("expected PLAN_TAX_NONZERO, got {:?}", other),
    }

    // Explicit golden helper permits bypass in test-mock builds
    #[cfg(feature = "test-mock")]
    {
        assert!(SubmitInput::from_json_golden(&inputs_lax).is_ok());

        // Legacy golden rows missing tax fields are normalized only by the explicit test-mock parser.
        let mut legacy = base_inputs.clone();
        for field in [
            "tax_status",
            "tax_deficit_bps_cheap",
            "tax_deficit_bps_expensive",
        ] {
            legacy["order"].as_object_mut().unwrap().remove(field);
        }
        let normalized = SubmitInput::from_json_golden(&legacy).unwrap();
        assert_eq!(normalized.order["tax_status"], json!("KNOWN"));
        assert_eq!(normalized.order["tax_deficit_bps_cheap"], json!(0.0));
        assert_eq!(normalized.order["tax_deficit_bps_expensive"], json!(0.0));
    }

    // M1 / review probe scenarios:
    // 1. known_zero_numeric -> passes
    let mut probe_zero = inputs_strict.clone();
    probe_zero["order"]["tax_status"] = json!("KNOWN");
    probe_zero["order"]["tax_deficit_bps_cheap"] = json!(0.0);
    probe_zero["order"]["tax_deficit_bps_expensive"] = json!(0.0);
    assert!(SubmitInput::from_json(&probe_zero).is_ok());

    // 2. known_no_fields -> PLAN_TAX_UNKNOWN
    let mut probe_no_fields = inputs_strict.clone();
    probe_no_fields["order"]["tax_status"] = json!("KNOWN");
    probe_no_fields["order"].as_object_mut().unwrap().remove("tax_cost_usd");
    probe_no_fields["order"].as_object_mut().unwrap().remove("tax_deficit_bps");
    probe_no_fields["order"].as_object_mut().unwrap().remove("tax_deficit_bps_cheap");
    probe_no_fields["order"].as_object_mut().unwrap().remove("tax_deficit_bps_expensive");
    match SubmitInput::from_json(&probe_no_fields) {
        Err(SubmitError::PlanError { code, .. }) => assert_eq!(code, "PLAN_TAX_UNKNOWN"),
        other => panic!("expected PLAN_TAX_UNKNOWN for known_no_fields, got {:?}", other),
    }

    // 3. known_neg_deficit -> PLAN_TAX_NONZERO (abs(-50.0) > 0)
    let mut probe_neg_deficit = inputs_strict.clone();
    probe_neg_deficit["order"]["tax_status"] = json!("KNOWN");
    probe_neg_deficit["order"]["tax_deficit_bps_cheap"] = json!(-50.0);
    match SubmitInput::from_json(&probe_neg_deficit) {
        Err(SubmitError::PlanError { code, .. }) => assert_eq!(code, "PLAN_TAX_NONZERO"),
        other => panic!("expected PLAN_TAX_NONZERO for known_neg_deficit, got {:?}", other),
    }

    // 4. known_neg_hex -> PLAN_TAX_NONZERO
    let mut probe_neg_hex = inputs_strict.clone();
    probe_neg_hex["order"]["tax_status"] = json!("KNOWN");
    probe_neg_hex["order"]["tax_deficit_bps_cheap"] = json!(-8.0);
    match SubmitInput::from_json(&probe_neg_hex) {
        Err(SubmitError::PlanError { code, .. }) => assert_eq!(code, "PLAN_TAX_NONZERO"),
        other => panic!("expected PLAN_TAX_NONZERO for known_neg_hex, got {:?}", other),
    }

    // 5. known_abc -> PLAN_TAX_UNKNOWN
    let mut probe_abc = inputs_strict.clone();
    probe_abc["order"]["tax_status"] = json!("KNOWN");
    probe_abc["order"]["tax_deficit_bps_cheap"] = json!("abc");
    match SubmitInput::from_json(&probe_abc) {
        Err(SubmitError::PlanError { code, .. }) => assert_eq!(code, "PLAN_TAX_UNKNOWN"),
        other => panic!("expected PLAN_TAX_UNKNOWN for known_abc, got {:?}", other),
    }

    // 6. known_nan -> PLAN_TAX_UNKNOWN
    let mut probe_nan = inputs_strict.clone();
    probe_nan["order"]["tax_status"] = json!("KNOWN");
    probe_nan["order"]["tax_deficit_bps_cheap"] = json!("nan");
    match SubmitInput::from_json(&probe_nan) {
        Err(SubmitError::PlanError { code, .. }) => assert_eq!(code, "PLAN_TAX_UNKNOWN"),
        other => panic!("expected PLAN_TAX_UNKNOWN for known_nan, got {:?}", other),
    }

    // 7. known_neginf -> PLAN_TAX_UNKNOWN
    let mut probe_neginf = inputs_strict.clone();
    probe_neginf["order"]["tax_status"] = json!("KNOWN");
    probe_neginf["order"]["tax_deficit_bps_cheap"] = json!("-inf");
    match SubmitInput::from_json(&probe_neginf) {
        Err(SubmitError::PlanError { code, .. }) => assert_eq!(code, "PLAN_TAX_UNKNOWN"),
        other => panic!("expected PLAN_TAX_UNKNOWN for known_neginf, got {:?}", other),
    }

    // 8. known_bool_true -> PLAN_TAX_UNKNOWN
    let mut probe_bool = inputs_strict.clone();
    probe_bool["order"]["tax_status"] = json!("KNOWN");
    probe_bool["order"]["tax_deficit_bps_cheap"] = json!(true);
    match SubmitInput::from_json(&probe_bool) {
        Err(SubmitError::PlanError { code, .. }) => assert_eq!(code, "PLAN_TAX_UNKNOWN"),
        other => panic!("expected PLAN_TAX_UNKNOWN for known_bool_true, got {:?}", other),
    }

    // 9. known_null -> PLAN_TAX_UNKNOWN
    let mut probe_null = inputs_strict.clone();
    probe_null["order"]["tax_status"] = json!("KNOWN");
    probe_null["order"]["tax_deficit_bps"] = json!(null);
    probe_null["order"]["tax_cost_usd"] = json!(null);
    probe_null["order"]["tax_deficit_bps_cheap"] = json!(null);
    probe_null["order"]["tax_deficit_bps_expensive"] = json!(null);
    match SubmitInput::from_json(&probe_null) {
        Err(SubmitError::PlanError { code, .. }) => assert_eq!(code, "PLAN_TAX_UNKNOWN"),
        other => panic!("expected PLAN_TAX_UNKNOWN for known_null, got {:?}", other),
    }
}

#[test]
fn mixed_leg_tax_cases_fail_closed() {
    let mut inputs = load_first_ok_inputs();
    inputs["config"]["require_base_tax_clear"] = json!(true);
    inputs["order"]["tax_status"] = json!("KNOWN");
    for (cheap, expensive) in [(json!(0.0), json!(null)), (json!(null), json!(null)), (json!(true), json!(0.0)), (json!("0"), json!(0.0))] {
        inputs["order"]["tax_deficit_bps_cheap"] = cheap;
        inputs["order"]["tax_deficit_bps_expensive"] = expensive;
        assert!(matches!(SubmitInput::from_json(&inputs), Err(SubmitError::PlanError { code, .. }) if code == "PLAN_TAX_UNKNOWN"));
    }
    inputs["order"]["tax_deficit_bps_cheap"] = json!(0.0);
    inputs["order"]["tax_deficit_bps_expensive"] = json!(0.0);
    inputs["order"]["tax_cost_usd"] = json!(0.0);
    assert!(SubmitInput::from_json(&inputs).is_ok());
}
