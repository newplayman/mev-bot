//! Item 4b: refuse / shadow hold NO signer at all. The sign stage is unreachable and any attempt to obtain a
//! signer returns the distinct `SubmitError::NoSignerInMode`.
mod common;

use common::{get_golden_path, TestEnv};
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
            // golden orders predate the N1 tax gate (same convention as test_golden_live_against_mock.rs)
            let mut inputs = r["inputs"].clone();
            inputs["config"]["require_base_tax_clear"] = serde_json::json!(false);
            return SubmitInput::from_json(&inputs).unwrap();
        }
    }
    panic!("no ok golden");
}

fn unsigned(mode: SubmitMode) -> (Submitter, TestEnv) {
    let env = TestEnv::new(0);
    let s = Submitter::new_unsigned(env.gate.clone(), None, env.block_clock.clone(), mode).expect("unsigned submitter");
    (s, env)
}

#[test]
fn refuse_and_shadow_have_no_signer_and_distinct_error() {
    for mode in [SubmitMode::Refuse, SubmitMode::Shadow] {
        let (s, _env) = unsigned(mode);
        assert!(!s.has_signer(), "{mode:?} must hold no signer");
        match s.require_signer() {
            Err(SubmitError::NoSignerInMode { mode: m }) => assert_eq!(m, mode),
            other => panic!("expected NoSignerInMode for {mode:?}, got {:?}", other.map(|_| "signer")),
        }
    }
}

#[test]
fn refuse_and_shadow_orders_stop_before_sign_with_no_commit() {
    for mode in [SubmitMode::Refuse, SubmitMode::Shadow] {
        let (mut s, env) = unsigned(mode);
        let input = golden_input();
        env.align_with_input(&input);
        let out = s.submit_order(&input).expect("refuse-mode path must succeed without a signer");
        assert!(out.refused_by_mode, "{mode:?}: order must be refused by mode");
        assert_eq!(out.timing.sign_ns, 0);
        assert!(out.raw_tx_bytes.is_empty());
        assert_eq!(env.journal.current_seq(), 0, "{mode:?}: journal must not commit");
    }
}

#[test]
fn unsigned_constructor_rejects_signing_modes() {
    let env = TestEnv::new(0);
    for mode in [SubmitMode::Live, SubmitMode::MockLive] {
        match Submitter::new_unsigned(env.gate.clone(), None, env.block_clock.clone(), mode) {
            Err(SubmitError::NoSignerInMode { mode: m }) => assert_eq!(m, mode),
            Err(e) => panic!("expected NoSignerInMode for {mode:?}, got {e:?}"),
            Ok(_) => panic!("{mode:?} must not be constructible without a signer"),
        }
    }
}
