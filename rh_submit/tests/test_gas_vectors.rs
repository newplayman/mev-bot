//! rh_submit/tests/test_gas_vectors.rs
//!
//! Validates Rust Gas & Fee model implementations against the 799 golden vectors
//! generated from Python 8eef5af (`tools/live/golden/gas_vectors_8eef5af.jsonl`).
//!
//! ANTI-FABRICATION COMPLIANCE:
//! 1. No pre-written conclusion strings. Conclusions assembled from predicate booleans.
//! 2. Exact numbers, deltas, and differences reported.
//! 3. Degeneracy condition (total vectors < 200) explicitly checked and reported.

use rh_submit::gas_model::*;
use serde_json::Value;
use std::collections::HashMap;
use std::fs::File;
use std::io::{BufRead, BufReader};
use std::path::{Path, PathBuf};

fn get_golden_vectors_path() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR"))
        .parent()
        .expect("parent dir")
        .join("tools/live/golden/gas_vectors_8eef5af.jsonl")
}

#[test]
fn test_reconcile_gas_vectors() {
    let path = get_golden_vectors_path();
    assert!(path.exists(), "gas_vectors_8eef5af.jsonl must exist at {:?}", path);

    let file = File::open(&path).expect("open gas_vectors_8eef5af.jsonl");
    let reader = BufReader::new(file);

    let mut total_cases = 0usize;
    let mut passed_cases = 0usize;
    let mut counts_by_category: HashMap<String, (usize, usize)> = HashMap::new(); // (passed, total)
    let mut failures: Vec<String> = Vec::new();

    for (line_idx, line_res) in reader.lines().enumerate() {
        let line = line_res.expect("read line");
        let trimmed = line.trim();
        if trimmed.is_empty() {
            continue;
        }

        total_cases += 1;
        let vec_val: Value = serde_json::from_str(trimmed).expect("parse vector json");
        let category = vec_val["category"].as_str().unwrap_or("unknown").to_string();
        let inputs = &vec_val["inputs"];
        let expected = &vec_val["expected"];

        let mut case_ok = true;
        let mut case_err_msg = String::new();

        match category.as_str() {
            "fast_gas_limit" => {
                let gas_limit_est = inputs["gas_limit_est"].as_u64().unwrap();
                let extra_gas = inputs["extra_gas"].as_u64().unwrap();
                let multiplier = inputs["multiplier"].as_f64().unwrap();
                let exp_limit = expected["gas_limit"].as_u64().unwrap();

                let act_limit = fast_gas_limit(gas_limit_est, extra_gas, multiplier);
                if act_limit != exp_limit {
                    case_ok = false;
                    case_err_msg = format!(
                        "fast_gas_limit diff: est={} ex={} mult={} got={} exp={} diff={}",
                        gas_limit_est, extra_gas, multiplier, act_limit, exp_limit,
                        act_limit as i64 - exp_limit as i64
                    );
                }
            }
            "max_fee_per_gas" => {
                let gas_price_wei = inputs["gas_price_wei"].as_u64().unwrap() as u128;
                let multiplier = inputs["multiplier"].as_f64().unwrap();
                let exp_fee = expected["max_fee_per_gas"].as_u64().unwrap() as u128;

                let act_fee = compute_max_fee_per_gas(gas_price_wei, multiplier);
                if act_fee != exp_fee {
                    case_ok = false;
                    case_err_msg = format!(
                        "max_fee diff: base={} mult={} got={} exp={} diff={}",
                        gas_price_wei, multiplier, act_fee, exp_fee,
                        act_fee as i128 - exp_fee as i128
                    );
                }
            }
            "gas_price_cache" => {
                let age_s = inputs["age_s"].as_f64().unwrap();
                let stale_ok_s = inputs["stale_ok_s"].as_f64().unwrap();
                let exp_decision = expected["decision"].as_str().unwrap();

                let act_decision = eval_gas_price_cache(age_s, stale_ok_s);
                let act_str = match act_decision {
                    GasPriceCacheDecision::CacheHit => "cache_hit",
                    GasPriceCacheDecision::StaleServedAsyncRefresh => "stale_served_async_refresh",
                    GasPriceCacheDecision::SyncFallback => "sync_fallback",
                };
                if act_str != exp_decision {
                    case_ok = false;
                    case_err_msg = format!(
                        "gas_price_cache diff: age={} stale_ok={} got={} exp={}",
                        age_s, stale_ok_s, act_str, exp_decision
                    );
                }
            }
            "spend_cap_check" => {
                let spent_upper = inputs["spent_upper"].as_u64().unwrap() as u128;
                let worst_wei = inputs["worst_wei"].as_u64().unwrap() as u128;
                let max_spend_wei = inputs["max_spend_wei"].as_u64().unwrap() as u128;

                let exp_allowed = expected["allowed"].as_bool().unwrap();
                let exp_spent_after = expected["spent_upper_after"].as_u64().unwrap() as u128;

                match check_spend_cap(spent_upper, worst_wei, max_spend_wei) {
                    Ok(new_spent) => {
                        if !exp_allowed {
                            case_ok = false;
                            case_err_msg = format!(
                                "spend_cap allowed mismatch: got allowed=true, exp allowed=false (spent={} w={} cap={})",
                                spent_upper, worst_wei, max_spend_wei
                            );
                        } else if new_spent != exp_spent_after {
                            case_ok = false;
                            case_err_msg = format!(
                                "spend_cap spent_after mismatch: got {} exp {}",
                                new_spent, exp_spent_after
                            );
                        }
                    }
                    Err(SpendCapError::CapExceeded { .. }) => {
                        if exp_allowed {
                            case_ok = false;
                            case_err_msg = format!(
                                "spend_cap allowed mismatch: got CapExceeded, exp allowed=true (spent={} w={} cap={})",
                                spent_upper, worst_wei, max_spend_wei
                            );
                        }
                    }
                    Err(other) => {
                        case_ok = false;
                        case_err_msg = format!("unexpected spend_cap error: {:?}", other);
                    }
                }
            }
            "spend_settlement" | "spend_settlement_parametric" => {
                let spent_upper = inputs["spent_upper"].as_u64().unwrap() as u128;
                let worst_wei = inputs["worst_wei"].as_u64().unwrap() as u128;
                let gas_used = inputs["gas_used"].as_u64().unwrap();
                let effective_gas_price = inputs["effective_gas_price"].as_u64().unwrap() as u128;
                let mode_str = inputs["spend_cap_settle_actual"].as_str().unwrap();
                let mode = SpendCapMode::parse(mode_str).unwrap();

                let exp_halted = expected["halted"].as_bool().unwrap();
                let exp_actual = expected["actual_cost_wei"].as_u64().unwrap() as u128;

                match settle_spend(spent_upper, worst_wei, gas_used, effective_gas_price, mode) {
                    Ok(outcome) => {
                        if exp_halted {
                            case_ok = false;
                            case_err_msg = format!(
                                "spend_settle halt mismatch: expected halt={:?}, got ok outcome={:?}",
                                expected["halt_reason"], outcome
                            );
                        } else {
                            if outcome.actual_cost_wei != exp_actual {
                                case_ok = false;
                                case_err_msg = format!(
                                    "actual_cost_wei mismatch: got {} exp {}",
                                    outcome.actual_cost_wei, exp_actual
                                );
                            }
                            let exp_spent_after = expected["spent_upper_after"].as_u64().unwrap() as u128;
                            if outcome.spent_upper_after != exp_spent_after {
                                case_ok = false;
                                case_err_msg = format!(
                                    "spent_upper_after mismatch: got {} exp {}",
                                    outcome.spent_upper_after, exp_spent_after
                                );
                            }
                            let exp_diff = expected["diff"].as_u64().unwrap() as u128;
                            if outcome.refund_diff != exp_diff {
                                case_ok = false;
                                case_err_msg = format!(
                                    "refund_diff mismatch: got {} exp {}",
                                    outcome.refund_diff, exp_diff
                                );
                            }
                        }
                    }
                    Err(e) => {
                        if !exp_halted {
                            case_ok = false;
                            case_err_msg = format!(
                                "spend_settle expected success, got error: {:?}", e
                            );
                        }
                    }
                }
            }
            "receipt_normalization_real" | "receipt_normalization_synthetic" => {
                match parse_receipt_json(inputs) {
                    Ok(rcpt) => {
                        let exp_hash = expected["tx_hash"].as_str().unwrap();
                        let exp_status = expected["status"].as_u64().unwrap();
                        let exp_gu = expected["gas_used"].as_u64().unwrap();
                        let exp_egp = expected["effective_gas_price"].as_u64().unwrap() as u128;
                        let exp_gas_wei = expected["gas_wei"].as_u64().unwrap() as u128;

                        if rcpt.tx_hash != exp_hash {
                            case_ok = false;
                            case_err_msg = format!("tx_hash mismatch: got {} exp {}", rcpt.tx_hash, exp_hash);
                        } else if rcpt.status != exp_status {
                            case_ok = false;
                            case_err_msg = format!("status mismatch: got {} exp {}", rcpt.status, exp_status);
                        } else if rcpt.gas_used != exp_gu {
                            case_ok = false;
                            case_err_msg = format!("gas_used mismatch: got {} exp {}", rcpt.gas_used, exp_gu);
                        } else if rcpt.effective_gas_price != exp_egp {
                            case_ok = false;
                            case_err_msg = format!("effective_gas_price mismatch: got {} exp {}", rcpt.effective_gas_price, exp_egp);
                        } else if rcpt.gas_spent_wei != exp_gas_wei {
                            case_ok = false;
                            case_err_msg = format!("gas_spent_wei mismatch: got {} exp {}", rcpt.gas_spent_wei, exp_gas_wei);
                        }
                        if let Some(exp_l1) = expected.get("gas_used_for_l1").and_then(|v| v.as_u64()) {
                            if rcpt.gas_used_for_l1 != Some(exp_l1) {
                                case_ok = false;
                                case_err_msg = format!("gas_used_for_l1 mismatch: got {:?} exp {:?}", rcpt.gas_used_for_l1, exp_l1);
                            }
                        }
                    }
                    Err(e) => {
                        case_ok = false;
                        case_err_msg = format!("parse_receipt_json failed: {:?}", e);
                    }
                }
            }
            _ => {
                case_ok = false;
                case_err_msg = format!("unknown category: {}", category);
            }
        }

        let entry = counts_by_category.entry(category.clone()).or_insert((0, 0));
        entry.1 += 1;
        if case_ok {
            passed_cases += 1;
            entry.0 += 1;
        } else {
            failures.push(format!("[line {}][{}] {}", line_idx + 1, category, case_err_msg));
        }
    }

    // Anti-fabrication assertions
    let is_degenerate = total_cases < 200;
    println!("=== TEST GAS VECTORS REPORT ===");
    println!("Total vector cases evaluated: {}", total_cases);
    println!("Passed cases: {}", passed_cases);
    println!("Failed cases: {}", total_cases - passed_cases);
    println!("Degeneracy status (< 200): {}", if is_degenerate { "DEGENERATE" } else { "VALID" });
    println!("Category Breakdown:");
    for (cat, (p, t)) in &counts_by_category {
        println!("  - {}: passed {} / total {} (diff = {})", cat, p, t, t - p);
    }

    if !failures.is_empty() {
        println!("Failures (first 10):");
        for f in failures.iter().take(10) {
            println!("  {}", f);
        }
    }

    assert!(!is_degenerate, "Sample size is degenerate (total {} < 200)", total_cases);
    assert_eq!(
        passed_cases, total_cases,
        "Failed {} / {} vector test cases",
        total_cases - passed_cases,
        total_cases
    );
}
