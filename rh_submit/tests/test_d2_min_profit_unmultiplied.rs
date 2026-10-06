//! D2 (live-host ruling): rh_plan minProfit is priced with the UN-multiplied gas_limit_est
//! (Python 8eef5af tools/live/live_plan.py:358 `gas_limit = int(gas_limit_est) if gas_limit_est is not None else int(cfg.gas_limit_est)`),
//! while the SIGNED tx gas_limit carries the x1.3 multiplier (live_runner.py:2711).
//! Reference value = the Python-generated golden `calldata_hex` (it embeds plan.minProfit).
mod common;

use common::get_golden_path;
use rh_plan::{build_live_plan, LivePlanConfig};
use rh_submit::SubmitInput;
use serde_json::Value;
use std::fs::File;
use std::io::{BufRead, BufReader};

fn first_ok_golden() -> Value {
    for line in BufReader::new(File::open(get_golden_path()).unwrap()).lines() {
        let line = line.unwrap();
        if line.trim().is_empty() {
            continue;
        }
        let r: Value = serde_json::from_str(&line).unwrap();
        if r.get("expected").and_then(|v| v.as_str()) == Some("ok") {
            return r;
        }
    }
    panic!("no ok golden");
}

fn plan_calldata(input: &SubmitInput, est: u64) -> (String, u128) {
    let cfg = LivePlanConfig::from_json(&input.config);
    let out = build_live_plan(
        &input.order,
        input.l2_head_block as i64,
        input.now_unix as i64,
        input.gas_price_wei as i64,
        input.eth_usd,
        input.quote_token_usd,
        &cfg,
        Some(est),
    )
    .expect("plan ok");
    (out.calldata_hex.to_lowercase(), out.min_profit_raw)
}

#[test]
fn plan_estimate_is_unmultiplied_and_pins_min_profit_to_python_golden() {
    let rec = first_ok_golden();
    let mut inputs = rec["inputs"].clone();
    let g = inputs["gas_limit"].as_u64().unwrap();
    // Python golden: plan priced with est == g. Re-express the same order as an ESTIMATE input.
    inputs.as_object_mut().unwrap().remove("gas_limit");
    inputs["gas_limit_est"] = serde_json::json!(g);
    // Golden fixtures pre-date the tax gate: inject KNOWN so parsing reaches the logic under test.
    if let Some(order) = inputs.get_mut("order").and_then(|o| o.as_object_mut()) {
        order.entry("tax_status").or_insert(serde_json::json!("KNOWN"));
        order.entry("tax_cost_usd").or_insert(serde_json::json!(0.0));
        order.entry("tax_deficit_bps_cheap").or_insert(serde_json::json!(0.0));
        order.entry("tax_deficit_bps_expensive").or_insert(serde_json::json!(0.0));
    }
    let input = SubmitInput::from_json(&inputs).unwrap();

    let expected_signed = (g as f64 * 1.3).ceil() as u64;
    assert_eq!(input.gas_limit, expected_signed, "signed gas limit keeps the x1.3 factor");
    assert_eq!(input.plan_gas_limit_est, g, "plan estimate must be the un-multiplied value");
    assert_ne!(input.plan_gas_limit_est, input.gas_limit);

    let golden_cd = rec["calldata_hex"].as_str().unwrap().to_lowercase();
    let (cd_unmult, mp_unmult) = plan_calldata(&input, input.plan_gas_limit_est);
    let (cd_mult, mp_mult) = plan_calldata(&input, input.gas_limit);

    // DEGENERACY guard: the 1.3 factor must actually move minProfit for this case, else the pin proves nothing.
    assert!(
        mp_mult > mp_unmult,
        "DEGENERATE: x1.3 does not change minProfit (unmult={mp_unmult}, mult={mp_mult})"
    );
    assert_eq!(cd_unmult, golden_cd, "plan(est) calldata must equal the Python golden (minProfit={mp_unmult})");
    assert_ne!(cd_mult, golden_cd, "plan(est x1.3) calldata must NOT equal golden (minProfit={mp_mult})");
}

/// End-to-end through Submitter: the signed tx's calldata must be the Python-priced one.
#[test]
fn submitter_uses_unmultiplied_estimate_for_plan_but_multiplied_for_signature() {
    use common::{create_test_mock_sender, create_test_signer, TestEnv};
    use rh_sender::mock_server::MockTlsServer;
    use rh_sender::types::Mode as SenderMode;
    use rh_submit::{SubmitMode, Submitter};
    use std::sync::Arc;

    let rec = first_ok_golden();
    let mut inputs = rec["inputs"].clone();
    let g = inputs["gas_limit"].as_u64().unwrap();
    inputs.as_object_mut().unwrap().remove("gas_limit");
    inputs["gas_limit_est"] = serde_json::json!(g);
    // Golden fixtures pre-date the tax gate: inject KNOWN so parsing reaches the logic under test.
    if let Some(order) = inputs.get_mut("order").and_then(|o| o.as_object_mut()) {
        order.entry("tax_status").or_insert(serde_json::json!("KNOWN"));
        order.entry("tax_cost_usd").or_insert(serde_json::json!(0.0));
        order.entry("tax_deficit_bps_cheap").or_insert(serde_json::json!(0.0));
        order.entry("tax_deficit_bps_expensive").or_insert(serde_json::json!(0.0));
    }
    let input = SubmitInput::from_json(&inputs).unwrap();

    let mock = MockTlsServer::start();
    mock.register_wildcard_tx_hash("0x1111111111111111111111111111111111111111111111111111111111111111");
    let (sender, keys) = create_test_mock_sender(&mock, SenderMode::Live);
    let env = TestEnv::new(0);
    let mut sub = Submitter::new_test_mock(
        env.gate.clone(),
        Arc::new(create_test_signer()),
        sender,
        env.block_clock.clone(),
        Some(keys),
        true,
        SubmitMode::Live,
    );
    env.align_with_input(&input);
    let outcome = sub.submit_order(&input);
    let raw = match outcome {
        Ok(o) => o.raw_tx_hex.to_lowercase(),
        Err(e) => panic!("submit failed: {e:?}"),
    };
    let golden_cd = rec["calldata_hex"].as_str().unwrap().to_lowercase();
    let cd = golden_cd.trim_start_matches("0x");
    assert!(raw.contains(cd), "signed tx must embed the Python-priced calldata (minProfit un-multiplied)");
    // golden signed tx used gas_limit g; ours uses ceil(1.3 g): so the whole raw tx differs from golden
    let golden_raw = rec["raw_tx_hex"].as_str().unwrap().to_lowercase();
    assert_ne!(raw, golden_raw, "signed gas limit differs (x1.3) so raw tx must differ from golden");
}
