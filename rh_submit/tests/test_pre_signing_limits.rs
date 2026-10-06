//! Integration test for L3 pre-signing Gate enforcement of SignerLimits.
mod common;

use common::{get_golden_path, TestEnv};
use rh_ctl::error::RefusalReason;
use rh_ctl::types::{GrantLease, Heartbeat};
use rh_submit::{SubmitError, SubmitInput, SubmitMode, Submitter};
use serde_json::Value;
use std::io::{BufRead, BufReader};

fn golden_input() -> SubmitInput {
    let f = std::fs::File::open(get_golden_path()).expect("golden");
    for l in BufReader::new(f).lines() {
        let l = l.unwrap();
        if l.trim().is_empty() {
            continue;
        }
        let r: Value = serde_json::from_str(&l).unwrap();
        if r["expected"] == "ok" {
            let mut inputs = r["inputs"].clone();
            inputs["config"]["require_base_tax_clear"] = serde_json::json!(false);
            return SubmitInput::from_json(&inputs).unwrap();
        }
    }
    panic!("no ok golden");
}

#[test]
fn test_pre_signing_signer_limits_gas_limit_refused_before_sign() {
    let env = TestEnv::new(0);
    // Wire Gate with strict SignerLimits: max_gas_limit = 200_000, max_fee_per_gas = 2_000_000_000
    // Note: golden input gas_limit is ~300_000+, which will exceed 200_000
    env.gate.set_signer_limits(200_000, 2_000_000_000);

    // Grant lease
    env.gate
        .grant_lease(&GrantLease {
            seq: 1,
            ts_ms: 1000,
            lease_id: "lease-test".to_string(),
            max_orders: 5,
            max_spend_wei: 10_000_000_000_000_000,
            max_gas_wei_per_order: 10_000_000_000_000_000,
            ttl_s: 60,
            nonce_expected: 0,
        })
        .unwrap();
    env.gate.process_heartbeat(&Heartbeat {
        seq: 1,
        ts_ms: 1000,
        governor_ok: true,
        daily_remaining_wei: 10_000_000_000_000_000,
        lease_id: Some("lease-test".to_string()),
        lease_ttl_refreshed: true,
    });

    let mut submitter = Submitter::new_unsigned(
        env.gate.clone(),
        None,
        env.block_clock.clone(),
        SubmitMode::Refuse,
    )
    .expect("unsigned submitter");

    let mut input = golden_input();
    input.gas_limit = 250_000; // exceeds gate limit of 200_000
    env.align_with_input(&input);

    let res = submitter.submit_order(&input);
    match res {
        Err(SubmitError::GateRefused(refusal)) => {
            assert_eq!(refusal.reason, RefusalReason::SignerLimitExceeded);
        }
        other => panic!("expected GateRefused(SignerLimitExceeded), got {:?}", other),
    }

    assert_eq!(env.journal.current_seq(), 0, "Journal must not commit");
    assert!(!env.gate.has_in_flight(), "In-flight must be released");
}

#[test]
fn test_pre_signing_signer_limits_max_fee_refused_before_sign() {
    let env = TestEnv::new(0);
    // Wire Gate with strict SignerLimits: max_gas_limit = 10_000_000, max_fee_per_gas = 100_000
    env.gate.set_signer_limits(10_000_000, 100_000);

    // Grant lease
    env.gate
        .grant_lease(&GrantLease {
            seq: 1,
            ts_ms: 1000,
            lease_id: "lease-test".to_string(),
            max_orders: 5,
            max_spend_wei: 10_000_000_000_000_000,
            max_gas_wei_per_order: 10_000_000_000_000_000,
            ttl_s: 60,
            nonce_expected: 0,
        })
        .unwrap();
    env.gate.process_heartbeat(&Heartbeat {
        seq: 1,
        ts_ms: 1000,
        governor_ok: true,
        daily_remaining_wei: 10_000_000_000_000_000,
        lease_id: Some("lease-test".to_string()),
        lease_ttl_refreshed: true,
    });
    let mut submitter = Submitter::new_unsigned(
        env.gate.clone(),
        None,
        env.block_clock.clone(),
        SubmitMode::Refuse,
    )
    .expect("unsigned submitter");

    let mut input = golden_input();
    input.max_fee_per_gas = 200_000; // exceeds gate limit of 100_000
    env.align_with_input(&input);

    let res = submitter.submit_order(&input);
    match res {
        Err(SubmitError::GateRefused(refusal)) => {
            assert_eq!(refusal.reason, RefusalReason::SignerLimitExceeded);
        }
        other => panic!("expected GateRefused(SignerLimitExceeded), got {:?}", other),
    }

    assert_eq!(env.journal.current_seq(), 0, "Journal must not commit");
    assert!(!env.gate.has_in_flight(), "In-flight must be released");
}
