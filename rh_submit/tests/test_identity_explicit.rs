//! MINOR: no silent fallbacks for order id / quote block (previously `syn_N` and `unwrap_or(l2_head)`).
mod common;

use common::{get_golden_path, TestEnv};
use rh_submit::{SubmitError, SubmitInput, SubmitMode, Submitter};
use serde_json::Value;
use std::io::{BufRead, BufReader};

fn golden_input() -> SubmitInput {
    let f = std::fs::File::open(get_golden_path()).unwrap();
    for l in BufReader::new(f).lines() {
        let l = l.unwrap();
        if l.trim().is_empty() {
            continue;
        }
        let r: Value = serde_json::from_str(&l).unwrap();
        if r["expected"] == "ok" {
            return SubmitInput::from_json(&common::golden_inputs(&r["inputs"])).unwrap();
        }
    }
    panic!("no ok golden");
}

#[test]
fn golden_inputs_are_lenient_only_when_explicit_identity_is_off() {
    let i = golden_input();
    // golden inputs carry neither id nor quote block: only the legacy lenient path accepts them
    assert!(i.validate_identity().is_err());
    let env = TestEnv::new(i.nonce);
    env.align_with_input(&i);
    let mut lenient = Submitter::new_unsigned(env.gate.clone(), None, env.block_clock.clone(), SubmitMode::Refuse).unwrap();
    assert!(lenient.submit_order(&i).is_ok());
}

#[test]
fn missing_order_id_is_an_error_not_a_synthetic_id() {
    let mut i = golden_input();
    let o = i.order.as_object_mut().unwrap();
    o.remove("order_id");
    o.remove("id");
    assert!(matches!(i.try_order_id(), Err(SubmitError::InvalidInput(_))));
    assert!(i.order_id().starts_with("syn_"), "legacy lenient accessor still synthesises (golden inputs)");
    let env = TestEnv::new(i.nonce);
    env.align_with_input(&i);
    let mut s = Submitter::new_unsigned(env.gate.clone(), None, env.block_clock.clone(), SubmitMode::Refuse).unwrap();
    s.set_require_explicit_identity(true);
    assert!(matches!(s.submit_order(&i), Err(SubmitError::InvalidInput(_))));
    assert_eq!(env.journal.recover_open_orders().unwrap().len(), 0);
}

#[test]
fn missing_quote_block_is_an_error_not_the_head_block() {
    let mut i = golden_input();
    let o = i.order.as_object_mut().unwrap();
    for k in ["quote_block", "quote_block_number_used", "detected_at_block", "block"] {
        o.remove(k);
    }
    assert!(matches!(i.try_quote_block(), Err(SubmitError::InvalidInput(_))));
    let env = TestEnv::new(i.nonce);
    env.align_with_input(&i);
    let mut s = Submitter::new_unsigned(env.gate.clone(), None, env.block_clock.clone(), SubmitMode::Refuse).unwrap();
    s.set_require_explicit_identity(true);
    assert!(matches!(s.submit_order(&i), Err(SubmitError::InvalidInput(_))));
}
