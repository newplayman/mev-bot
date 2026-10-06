//! Census-only helpers (record-all). Nothing here is reachable when record-all is off.

use rh_core::amm_state::PoolState;
use rh_core::V2FeeTable;
use rh_quote::types::{norm_token, PoolQuoteMeta, QuoteResult};
use rh_quote::{quote_one_leg, LocalTickWindow};
use ruint::aliases::U256;
use serde_json::{json, Value};
use std::collections::HashMap;

use crate::pipeline::pid_key;
use crate::types::PoolId;

/// `floor(tick / spacing) >> 8` (arithmetic shift): tickBitmap word index of a tick.
pub fn word_of_tick(tick: i32, spacing: i32) -> i32 {
    tick.div_euclid(spacing.max(1)).div_euclid(256)
}

/// One V3/V4 leg's swap path at the chosen size: `tick_start` is the pool state's tick the quoter
/// starts from; `tick_end` is `tickmath::get_tick_at_sqrt_ratio` of the `sqrt_price_after` returned by
/// the quoter's own leg function (`rh_quote::quote_one_leg` -> `quote_leg_v3_v4_step_loop`).
fn span(
    meta: &PoolQuoteMeta,
    state: &PoolState,
    windows: &HashMap<String, LocalTickWindow>,
    token_in: [u8; 20],
    amount_in: U256,
    v2_fee_table: Option<&V2FeeTable>,
    word_boundary_steps: bool,
) -> (Option<Value>, U256) {
    let mut fee = None;
    let mut crossed = None;
    let res = quote_one_leg(
        meta,
        state,
        windows,
        token_in,
        amount_in,
        v2_fee_table,
        &mut fee,
        &mut crossed,
        word_boundary_steps,
    );
    if !res.ok {
        return (None, U256::ZERO);
    }
    if meta.is_v2 || (!meta.is_v3 && !meta.is_v4) {
        return (None, res.amount_out); // V2 legs are omitted
    }
    let key = pid_key(&meta.pool);
    let (Some(start), Some(sqrt_after)) = (state.tick, res.sqrt_price_after) else {
        return (None, res.amount_out);
    };
    let Ok(end) = rh_fastpath::tickmath::get_tick_at_sqrt_ratio(sqrt_after) else {
        return (None, res.amount_out);
    };
    let ts = windows
        .get(&key)
        .map(|w| w.tick_spacing)
        .filter(|t| *t > 0)
        .or(meta.tick_spacing.filter(|t| *t > 0))
        .unwrap_or(1);
    (
        Some(json!({
            "pool": key,
            "tick_start": start,
            "tick_end": end,
            "tick_spacing": ts,
            "word_start": word_of_tick(start, ts),
            "word_end": word_of_tick(end, ts),
        })),
        res.amount_out,
    )
}

/// Spans of the V3/V4 legs of `q` (leg 1 at `q.size_quote_units`, leg 2 at leg 1's output), obtained by
/// re-running the quoter's own leg function with the same windows/states (read-only).
pub fn leg_tick_spans(
    q: &QuoteResult,
    meta_cheap: &PoolQuoteMeta,
    meta_exp: &PoolQuoteMeta,
    states: &HashMap<PoolId, PoolState>,
    windows: &HashMap<String, LocalTickWindow>,
    v2_fee_table: Option<&V2FeeTable>,
    word_boundary_steps: bool,
) -> Vec<Value> {
    let (m1, m2) = if q.direction == 1 {
        (meta_cheap, meta_exp)
    } else {
        (meta_exp, meta_cheap)
    };
    let (Some(s1), Some(s2)) = (states.get(&m1.pool), states.get(&m2.pool)) else {
        return Vec::new();
    };
    let mut out = Vec::new();
    let (sp1, out1) = span(m1, s1, windows, norm_token(q.tok_quote), q.size_quote_units, v2_fee_table, word_boundary_steps);
    out.extend(sp1);
    let (sp2, _) = span(m2, s2, windows, norm_token(q.tok_base), out1, v2_fee_table, word_boundary_steps);
    out.extend(sp2);
    out
}
