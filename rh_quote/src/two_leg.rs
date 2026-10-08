//! Two-leg local quoting, golden-section size search, and promising directions pruning.

use crate::leg_quote::*;
use crate::tick_window::LocalTickWindow;
use crate::types::*;
use rh_core::amm_state::PoolState;
use rh_core::types::u256_to_f64;
use rh_core::v2_math::V2FeeTable;
use ruint::aliases::U256;
use std::collections::HashMap;

/// Integer size search (golden-section) under a flashloan cap.
/// Replicates Python's `search_optimal_size` verbatim.
pub fn search_optimal_size<F>(
    mut profit_fn: F,
    lo: U256,
    hi: U256,
    min_step: U256,
    max_evals: usize,
) -> (U256, SignedU256, usize)
where
    F: FnMut(U256) -> Option<SignedU256>,
{
    let mut evals = 0usize;
    let mut best_x = lo;
    let mut best_p = SignedU256 {
        is_neg: true,
        mag: U256::from(1),
    }; // Sentinel -1

    let mut probe = |x: U256,
                     evals: &mut usize,
                     best_x: &mut U256,
                     best_p: &mut SignedU256|
     -> Option<SignedU256> {
        *evals += 1;
        let p = profit_fn(x);
        if let Some(pv) = p {
            if pv > *best_p {
                *best_x = x;
                *best_p = pv;
            }
        }
        p
    };

    if hi <= lo {
        probe(lo, &mut evals, &mut best_x, &mut best_p);
        return (best_x, best_p, evals);
    }

    let p_lo = probe(lo, &mut evals, &mut best_x, &mut best_p);
    if p_lo.is_none() {
        return (
            lo,
            SignedU256 {
                is_neg: true,
                mag: U256::from(1),
            },
            evals,
        );
    }

    // Phase 1: Bisect for feasibility boundary (largest feasible x).
    let mut feasible_hi = lo;
    let mut a = lo;
    let mut b = hi;
    while b - a > U256::from(1) && evals < max_evals {
        let mid = (a + b) / U256::from(2);
        if probe(mid, &mut evals, &mut best_x, &mut best_p).is_some() {
            a = mid;
            feasible_hi = mid;
        } else {
            b = mid;
        }
    }
    if feasible_hi < lo {
        feasible_hi = lo;
    }

    // Phase 2: Golden-section search for profit peak within [lo, feasible_hi].
    a = lo;
    b = feasible_hi;
    while (b - a) > min_step && evals < max_evals {
        let delta = b - a;
        let delta_f = u256_to_f64(delta);
        let step_f = (delta_f * GOLDEN_RATIO).round_ties_even();
        let step = f64_to_u256_floor(step_f);

        let mut c = b.saturating_sub(step);
        let mut d = a + step;
        if c <= a {
            c = a + U256::from(1);
        }
        if d >= b {
            d = b.saturating_sub(U256::from(1));
        }
        if c >= d {
            probe(c, &mut evals, &mut best_x, &mut best_p);
            break;
        }
        let fc = probe(c, &mut evals, &mut best_x, &mut best_p);
        let fd = probe(d, &mut evals, &mut best_x, &mut best_p);

        let c_wins = match (fc, fd) {
            (Some(c_val), Some(d_val)) => c_val > d_val,
            (Some(_), None) => true,
            (None, Some(_)) => false,
            (None, None) => false,
        };

        if c_wins {
            b = d;
        } else {
            a = c;
        }
    }

    (best_x, best_p, evals)
}

/// Quotes two legs of an arbitrage path.
pub fn local_quote_two_leg(
    tok_quote: [u8; 20],
    tok_base: [u8; 20],
    amount_in: U256,
    pool_meta_cheap: &PoolQuoteMeta,
    pool_meta_expensive: &PoolQuoteMeta,
    state_cheap: &PoolState,
    state_expensive: &PoolState,
    local_windows: &HashMap<String, LocalTickWindow>,
    v2_fee_table: Option<&V2FeeTable>,
    tok_quote_decimals: u8,
    direction: u8,
    out_leg_info: &mut Option<GridLegInfo>,
    word_boundary_steps: bool,
    clock: &dyn Clock,
) -> (QuoteResult, f64) {
    let win_cheap = local_windows.get(&pool_meta_cheap.pool.to_hex().to_lowercase());
    let win_expensive = local_windows.get(&pool_meta_expensive.pool.to_hex().to_lowercase());
    local_quote_two_leg_borrowed(
        tok_quote,
        tok_base,
        amount_in,
        pool_meta_cheap,
        pool_meta_expensive,
        state_cheap,
        state_expensive,
        win_cheap,
        win_expensive,
        v2_fee_table,
        tok_quote_decimals,
        direction,
        out_leg_info,
        word_boundary_steps,
        clock,
    )
}

/// Quotes two legs of an arbitrage path using borrowed tick windows directly.
pub fn local_quote_two_leg_borrowed(
    tok_quote: [u8; 20],
    tok_base: [u8; 20],
    amount_in: U256,
    pool_meta_cheap: &PoolQuoteMeta,
    pool_meta_expensive: &PoolQuoteMeta,
    state_cheap: &PoolState,
    state_expensive: &PoolState,
    win_cheap: Option<&LocalTickWindow>,
    win_expensive: Option<&LocalTickWindow>,
    v2_fee_table: Option<&V2FeeTable>,
    tok_quote_decimals: u8,
    direction: u8,
    out_leg_info: &mut Option<GridLegInfo>,
    word_boundary_steps: bool,
    clock: &dyn Clock,
) -> (QuoteResult, f64) {
    let t0 = clock.perf_counter_ns();

    let fail = |reason: String, t0: u64| -> (QuoteResult, f64) {
        let elapsed = ((clock.perf_counter_ns() - t0) as f64) / 1e6;
        (
            QuoteResult {
                ok: false,
                reason,
                ..Default::default()
            },
            elapsed,
        )
    };

    if pool_meta_cheap.is_v4 && v4_hooks_nonzero(pool_meta_cheap) {
        return fail("V4_HOOKS_NONZERO_UNTRUSTED_LOCAL:cheap".to_string(), t0);
    }
    if pool_meta_expensive.is_v4 && v4_hooks_nonzero(pool_meta_expensive) {
        return fail(
            "V4_HOOKS_NONZERO_UNTRUSTED_LOCAL:expensive".to_string(),
            t0,
        );
    }

    let (meta1, state1, win1, meta2, state2, win2) = if direction == 1 {
        (
            pool_meta_cheap,
            state_cheap,
            win_cheap,
            pool_meta_expensive,
            state_expensive,
            win_expensive,
        )
    } else if direction == 2 {
        (
            pool_meta_expensive,
            state_expensive,
            win_expensive,
            pool_meta_cheap,
            state_cheap,
            win_cheap,
        )
    } else {
        return fail(format!("INVALID_DIRECTION:{direction}"), t0);
    };

    let mut fee1 = None;
    let mut ticks1 = None;
    let leg1 = crate::leg_quote::quote_one_leg_borrowed(
        meta1,
        state1,
        win1,
        tok_quote,
        amount_in,
        v2_fee_table,
        &mut fee1,
        &mut ticks1,
        word_boundary_steps,
    );
    if !leg1.ok {
        return fail(format!("LEG1_{}", leg1.reason), t0);
    }

    let mut fee2 = None;
    let mut ticks2 = None;
    let leg2 = crate::leg_quote::quote_one_leg_borrowed(
        meta2,
        state2,
        win2,
        tok_base,
        leg1.amount_out,
        v2_fee_table,
        &mut fee2,
        &mut ticks2,
        word_boundary_steps,
    );
    if !leg2.ok {
        return fail(format!("LEG2_{}", leg2.reason), t0);
    }

    if let Some(inf) = out_leg_info.as_mut() {
        inf.ticks_crossed_leg1 = ticks1;
        inf.ticks_crossed_leg2 = ticks2;
        inf.fee_pips_leg1 = fee1;
        inf.fee_pips_leg2 = fee2;
    }

    let gross_profit = SignedU256::sub(leg2.amount_out, amount_in);
    let elapsed = ((clock.perf_counter_ns() - t0) as f64) / 1e6;

    let res = QuoteResult {
        ok: true,
        reason: "OK".to_string(),
        size_quote_units: amount_in,
        direction,
        leg1_out: leg1.amount_out,
        leg2_out: leg2.amount_out,
        gross_profit_quote_units: gross_profit,
        model_cheap: model_family(pool_meta_cheap),
        model_expensive: model_family(pool_meta_expensive),
        quote_calldata: String::new(),
        tok_quote,
        tok_base,
        tok_quote_decimals,
        fee_pips_leg1: fee1,
        fee_pips_leg2: fee2,
    };
    (res, elapsed)
}

/// Mid price output units per input unit.
pub fn mid_out_per_in(meta: &PoolQuoteMeta, state: &PoolState, tok_in: [u8; 20]) -> Option<f64> {
    let t0 = norm_token(meta.token0);
    let p = if meta.is_v3 || meta.is_v4 {
        let sp = state.sqrt_price_x96?;
        if sp.is_zero() {
            return None;
        }
        let x = u256_to_f64(sp) / 79228162514264337593543950336.0; // 2^96
        x * x
    } else {
        let r0 = state.reserve0?;
        let r1 = state.reserve1?;
        if r0.is_zero() || r1.is_zero() {
            return None;
        }
        u256_to_f64(r1) / u256_to_f64(r0)
    };
    if p <= 0.0 || p.is_nan() || p.is_infinite() {
        return None;
    }
    if norm_token(tok_in) == t0 {
        Some(p)
    } else {
        Some(1.0 / p)
    }
}

/// Leg fee fraction for mid-price direction pruning.
pub fn leg_fee_fraction(
    meta: &PoolQuoteMeta,
    state: &PoolState,
    win: Option<&LocalTickWindow>,
    tok_in: [u8; 20],
    v2_fee_table: Option<&V2FeeTable>,
) -> Option<f64> {
    if meta.is_v4 {
        let zfo = norm_token(tok_in) == norm_token(meta.token0);
        let (fee_opt, _src) = v4_effective_fee_pips(meta, state, win, zfo);
        fee_opt.map(|f| f as f64 / 1_000_000.0)
    } else if meta.is_v3 {
        if let Some(w) = win {
            if w.onchain_fee_required && w.onchain_fee_pips.is_none() {
                return None;
            }
            let fee = if let Some(onchain_fee) = w.onchain_fee_pips {
                onchain_fee as i64 + w.onchain_fee_margin_pips as i64
            } else {
                meta.fee.unwrap_or(0) as i64
            };
            Some(fee as f64 / 1_000_000.0)
        } else {
            let fee = meta.fee.unwrap_or(0) as f64 / 1_000_000.0;
            Some(fee)
        }
    } else {
        let fee = resolve_v2_fee_quote(meta, v2_fee_table);
        if !fee.ok || fee.fee_denominator == 0 {
            return None;
        }
        Some(fee.fee_numerator as f64 / fee.fee_denominator as f64)
    }
}

/// Directions worth a full evaluation (1 = cheap first, 2 = expensive first).
pub fn promising_directions(
    tok_quote: [u8; 20],
    tok_base: [u8; 20],
    meta_c: &PoolQuoteMeta,
    meta_e: &PoolQuoteMeta,
    state_c: &PoolState,
    state_e: &PoolState,
    win_c: Option<&LocalTickWindow>,
    win_e: Option<&LocalTickWindow>,
    v2_fee_table: Option<&V2FeeTable>,
) -> Vec<u8> {
    let qc = mid_out_per_in(meta_c, state_c, tok_quote);
    let bc = mid_out_per_in(meta_c, state_c, tok_base);
    let qe = mid_out_per_in(meta_e, state_e, tok_quote);
    let be = mid_out_per_in(meta_e, state_e, tok_base);
    let fqc = leg_fee_fraction(meta_c, state_c, win_c, tok_quote, v2_fee_table);
    let fbc = leg_fee_fraction(meta_c, state_c, win_c, tok_base, v2_fee_table);
    let fqe = leg_fee_fraction(meta_e, state_e, win_e, tok_quote, v2_fee_table);
    let fbe = leg_fee_fraction(meta_e, state_e, win_e, tok_base, v2_fee_table);

    let (qc, bc, qe, be, fqc, fbc, fqe, fbe) = match (qc, bc, qe, be, fqc, fbc, fqe, fbe) {
        (
            Some(qc),
            Some(bc),
            Some(qe),
            Some(be),
            Some(fqc),
            Some(fbc),
            Some(fqe),
            Some(fbe),
        ) => (qc, bc, qe, be, fqc, fbc, fqe, fbe),
        _ => return vec![1, 2],
    };

    let f1 = qc * (1.0 - fqc) * be * (1.0 - fbe);
    let f2 = qe * (1.0 - fqe) * bc * (1.0 - fbc);

    let mut keep = Vec::new();
    if f1 >= 1.0 - PRUNE_MARGIN {
        keep.push(1);
    }
    if f2 >= 1.0 - PRUNE_MARGIN {
        keep.push(2);
    }
    if keep.is_empty() {
        if f1 >= f2 {
            vec![1]
        } else {
            vec![2]
        }
    } else {
        keep
    }
}
