//! L5 differential tests: Rust ReceiptParser vs Python settle_order_receipt
//! Validates 6 canonical scenarios with exact value matching and hand calculations:
//! 1. success (normal swap with ERC20 transfer logs)
//! 2. revert (status 0)
//! 3. skipped_onchain (status 1 with ArbSkipped event)
//! 4. out_of_gas (status 0 with gasUsed == gasLimit)
//! 5. no_transfer (status 1 with fallback to ArbExecuted)
//! 6. multi_transfer (status 1 with multi-token transfers)

use rh_ctl::OutcomeResult;
use rh_engine::receipt_poll::ReceiptParser;
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::collections::HashMap;
use std::process::Command;

#[derive(Debug, Deserialize)]
struct HandExpected {
    result: String,
    gas_wei: u128,
}

#[derive(Debug, Deserialize)]
struct TestVector {
    name: String,
    receipt: Value,
    expected_hand: HandExpected,
}

#[derive(Debug, Serialize)]
struct PySettleInput {
    receipt: Value,
    executor: String,
}

#[derive(Debug, Deserialize)]
struct PySettleOutput {
    result: String,
    gas_wei: u128,
}

fn outcome_to_str(res: &OutcomeResult) -> &'static str {
    match res {
        OutcomeResult::Success => "success",
        OutcomeResult::Revert => "revert",
        OutcomeResult::SkippedOnchain => "skipped_onchain",
        OutcomeResult::ExpiredUnknown => "expired_unknown",
        OutcomeResult::NotIncluded => "not_included",
    }
}

#[test]
fn test_l5_python_differential_across_six_scenarios() {
    let executor = "0xe0e0e0e0e0e0e0e0e0e0e0e0e0e0e0e0e0e0e0e0";
    let manifest_dir = std::path::Path::new(env!("CARGO_MANIFEST_DIR"));
    let script_path = manifest_dir.parent().unwrap().join("scripts/receipt_differential.py");

    // 1. Export canonical test vectors from Python script
    let export_output = Command::new("python3")
        .arg(&script_path)
        .arg("--export-vectors")
        .output()
        .expect("failed to execute python3 export-vectors");

    assert!(
        export_output.status.success(),
        "export-vectors failed: {}",
        String::from_utf8_lossy(&export_output.stderr)
    );

    let vectors: Vec<TestVector> =
        serde_json::from_slice(&export_output.stdout).expect("failed to parse test vectors JSON");

    assert_eq!(vectors.len(), 6, "Must test exactly 6 canonical scenarios");

    for v in &vectors {
        println!(">>> Evaluating Scenario: {}", v.name);

        // A. Rust Parsing
        let parsed_rust = ReceiptParser::parse_receipt(&v.receipt, executor)
            .expect("Rust ReceiptParser failed to parse receipt");

        let rust_result_str = outcome_to_str(&parsed_rust.result);
        let rust_gas_wei = parsed_rust.gas_spent_wei;

        // B. Python Execution via settle_order_receipt
        let py_input = PySettleInput {
            receipt: v.receipt.clone(),
            executor: executor.to_string(),
        };
        let py_input_json = serde_json::to_string(&py_input).unwrap();

        let mut child = Command::new("python3")
            .arg(&script_path)
            .arg("--settle")
            .stdin(std::process::Stdio::piped())
            .stdout(std::process::Stdio::piped())
            .stderr(std::process::Stdio::piped())
            .spawn()
            .expect("failed to spawn python3 --settle");

        use std::io::Write;
        child
            .stdin
            .as_mut()
            .unwrap()
            .write_all(py_input_json.as_bytes())
            .unwrap();

        let settle_output = child.wait_with_output().unwrap();
        assert!(
            settle_output.status.success(),
            "python settle failed: {}",
            String::from_utf8_lossy(&settle_output.stderr)
        );

        let py_res: PySettleOutput = serde_json::from_slice(&settle_output.stdout).unwrap();

        // C. Assertions against hand-calculated expected values
        assert_eq!(
            rust_gas_wei, v.expected_hand.gas_wei,
            "Rust gas_spent_wei must equal hand expectation for scenario {}",
            v.name
        );
        assert_eq!(
            rust_result_str, v.expected_hand.result,
            "Rust result must equal hand expectation for scenario {}",
            v.name
        );

        // D. Assertions against Python settle_order_receipt (Differential check)
        assert_eq!(
            rust_gas_wei, py_res.gas_wei,
            "Rust gas_spent_wei must exactly match Python settle_order_receipt for scenario {}",
            v.name
        );
        assert_eq!(
            rust_result_str, py_res.result,
            "Rust result must exactly match Python settle_order_receipt for scenario {}",
            v.name
        );

        // E. Scenario-specific Token Delta hand check
        match v.name.as_str() {
            "success" => {
                // Hand: Pool -> Exec (+1,000,000), Exec -> Pool (-800,000) => Net +200,000
                assert_eq!(parsed_rust.token_deltas.len(), 1);
                assert_eq!(parsed_rust.token_deltas[0].amount, "200000");
                assert_eq!(parsed_rust.token_deltas[0].holder, executor);
            }
            "revert" | "skipped_onchain" | "out_of_gas" => {
                // Revert/Skipped produces 0 token deltas
                assert!(
                    parsed_rust.token_deltas.is_empty(),
                    "Revert/Skipped should have 0 token deltas"
                );
            }
            "no_transfer" => {
                // Fallback to ArbExecuted profit: 12345
                assert_eq!(parsed_rust.token_deltas.len(), 1);
                assert_eq!(parsed_rust.token_deltas[0].amount, "12345");
            }
            "multi_transfer" => {
                // Token A: +500 - 300 = +200
                // Token B: +1000 - 1500 = -500
                assert_eq!(parsed_rust.token_deltas.len(), 2);
                let delta_map: HashMap<_, _> = parsed_rust
                    .token_deltas
                    .iter()
                    .map(|d| (d.token.clone(), d.amount.clone()))
                    .collect();
                let weth = "0x0bd7d308f8e1639fab988df18a8011f41eacad73";
                let usdc = "0xaf88d065e77c8cc2239327c5edb3a432268e5831";
                assert_eq!(delta_map.get(weth).unwrap(), "200");
                assert_eq!(delta_map.get(usdc).unwrap(), "-500");
            }
            other => panic!("Unexpected scenario {}", other),
        }

        println!(
            "PASS: Scenario {} -> gas_wei={} result={}",
            v.name, rust_gas_wei, rust_result_str
        );
    }

    // Mutation negative control: a one-unit gasUsed change must move the exact gas charge by one
    // effectiveGasPrice in both parsers. This catches implementations that silently ignore receipts.
    let mut mutated_receipt = vectors[0].receipt.clone();
    let gas_used_hex = mutated_receipt["gasUsed"].as_str().unwrap();
    let gas_used = u128::from_str_radix(gas_used_hex.trim_start_matches("0x"), 16).unwrap();
    let effective_price_hex = mutated_receipt["effectiveGasPrice"].as_str().unwrap();
    let effective_price =
        u128::from_str_radix(effective_price_hex.trim_start_matches("0x"), 16).unwrap();
    mutated_receipt["gasUsed"] = json!(format!("0x{:x}", gas_used + 1));

    let mutated_rust = ReceiptParser::parse_receipt(&mutated_receipt, executor).unwrap();
    let expected_mutated_gas = vectors[0].expected_hand.gas_wei + effective_price;
    assert_eq!(mutated_rust.gas_spent_wei, expected_mutated_gas);
    assert_eq!(
        outcome_to_str(&mutated_rust.result),
        vectors[0].expected_hand.result
    );

    let py_input = PySettleInput {
        receipt: mutated_receipt,
        executor: executor.to_string(),
    };
    let mut child = Command::new("python3")
        .arg(&script_path)
        .arg("--settle")
        .stdin(std::process::Stdio::piped())
        .stdout(std::process::Stdio::piped())
        .stderr(std::process::Stdio::piped())
        .spawn()
        .expect("failed to spawn Python mutation control");
    use std::io::Write;
    child
        .stdin
        .as_mut()
        .unwrap()
        .write_all(serde_json::to_string(&py_input).unwrap().as_bytes())
        .unwrap();
    let output = child.wait_with_output().unwrap();
    assert!(
        output.status.success(),
        "Python mutation control failed: {}",
        String::from_utf8_lossy(&output.stderr)
    );
    let py_mutated: PySettleOutput = serde_json::from_slice(&output.stdout).unwrap();
    assert_eq!(py_mutated.gas_wei, expected_mutated_gas);
    assert_eq!(py_mutated.result, vectors[0].expected_hand.result);
    println!(
        "MUTATION PASS: gasUsed + 1 changes Rust and Python gas by effectiveGasPrice={effective_price}"
    );
}
