//! P4e-3 minor 8a: permanent differential test `gas_model::settle_spend` (SpendCapMode::On, the
//! only production mode) vs `rh_ctl::gas_settle::settle_order_gas` (what the Gate/journal books).
//! Randomized (fixed seed, xorshift64*) + explicit edge cases. Both models must agree on
//! Ok/Err and, when Ok, on actual cost, refund and the resulting spent_upper.

use rh_ctl::gas_settle::settle_order_gas;
use rh_ctl::types::OutcomeResult;
use rh_submit::gas_model::{settle_spend, SpendCapMode};

struct Rng(u64);
impl Rng {
    fn next(&mut self) -> u64 {
        let mut x = self.0;
        x ^= x >> 12;
        x ^= x << 25;
        x ^= x >> 27;
        self.0 = x;
        x.wrapping_mul(0x2545_F491_4F6C_DD1D)
    }
    fn below(&mut self, n: u64) -> u64 {
        self.next() % n
    }
}

#[derive(Default, Debug)]
struct Tally {
    cases: u64,
    both_ok: u64,
    both_err: u64,
    mismatches: Vec<String>,
}

fn compare(t: &mut Tally, spent_upper: u128, worst: u128, gas_used: u64, price: u128) {
    t.cases += 1;
    let a = settle_spend(spent_upper, worst, gas_used, price, SpendCapMode::On);
    let actual = (gas_used as u128).saturating_mul(price);
    let b = settle_order_gas(&OutcomeResult::Success, worst, actual);
    match (&a, &b) {
        (Ok(x), Ok(y)) => {
            t.both_ok += 1;
            let ok = x.actual_cost_wei == y.gas_spent_wei
                && x.refund_diff == y.refund_wei
                && x.spent_upper_after == spent_upper - y.refund_wei;
            if !ok {
                t.mismatches.push(format!(
                    "OK/OK differ: su={spent_upper} worst={worst} gu={gas_used} p={price} a={x:?} b={y:?}"
                ));
            }
        }
        (Err(_), Err(_)) => t.both_err += 1,
        _ => t.mismatches.push(format!(
            "Ok/Err differ: su={spent_upper} worst={worst} gu={gas_used} p={price} a={a:?} b={b:?}"
        )),
    }
}

#[test]
fn differential_gas_model_vs_settle_order_gas_randomized_and_edges() {
    let mut t = Tally::default();
    let mut rng = Rng(0x9E37_79B9_7F4A_7C15);

    for _ in 0..20_000 {
        let gas_used = 1 + rng.below(3_000_000);
        let price = 1 + rng.below(5_000_000_000) as u128;
        let actual = gas_used as u128 * price;
        // worst spans below / at / above actual so all three branches are hit
        let worst = match rng.below(4) {
            0 => actual.saturating_sub(1 + rng.below(1000) as u128),
            1 => actual,
            2 => actual + rng.below(1_000_000_000_000) as u128,
            _ => actual * 13 / 10 + 1,
        };
        // in production spent_upper >= the in-flight worst (it was charged pre-send)
        let spent_upper = worst + rng.below(10_u64.pow(15)) as u128;
        compare(&mut t, spent_upper, worst, gas_used, price);
    }

    // explicit edges
    for &(su, worst, gu, p) in &[
        (100u128, 100u128, 0u64, 1u128),  // zero gas used
        (100, 100, 1, 0),                 // zero price
        (100, 100, 100, 1),               // actual == worst
        (100, 100, 101, 1),               // actual == worst + 1
        (100, 100, 99, 1),                // actual == worst - 1
        (100, 1, 1, 1),                   // minimum positive
        (u128::MAX / 2, 1u128 << 100, 1, 1),
        (1u128 << 100, 1u128 << 100, u32::MAX as u64, 1),
    ] {
        compare(&mut t, su, worst, gu, p);
    }

    println!("differential: {:?}", t);
    // DEGENERACY guard: both branches must actually have been exercised.
    assert!(t.both_ok >= 1000, "DEGENERATE: only {} Ok/Ok cases", t.both_ok);
    assert!(t.both_err >= 1000, "DEGENERATE: only {} Err/Err cases", t.both_err);
    assert!(t.mismatches.is_empty(), "{} mismatches, first: {:?}", t.mismatches.len(), t.mismatches.first());
}
