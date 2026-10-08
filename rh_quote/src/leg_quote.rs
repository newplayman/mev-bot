//! Single-leg quoting for Uniswap V2 and concentrated liquidity V3/V4 pools.

use crate::tick_window::LocalTickWindow;
use crate::types::*;
use rh_core::amm_state::PoolState;
use rh_core::types::{PoolMeta, ETH_ZERO_ADDR};
use rh_core::v2_math::{get_v2_amount_out, resolve_v2_fee, V2FeeResolution, V2FeeTable};
use ruint::aliases::U256;

/// Universal opportunity quoter model family identifier.
pub fn model_family(meta: &PoolQuoteMeta) -> u8 {
    if meta.is_v4 {
        MODEL_V4_EXACT
    } else if meta.is_v3 {
        MODEL_V3_EXACT
    } else {
        MODEL_V2_ADAPTER_VERIFIED_FEE
    }
}

/// Checks if V4 hooks address is non-zero and untrusted.
pub fn v4_hooks_nonzero(meta: &PoolQuoteMeta) -> bool {
    if meta.hook_tier.is_some() || meta.hook_model.is_some() {
        return false;
    }
    match meta.hooks {
        Some(h) => h != ETH_ZERO_ADDR,
        None => false,
    }
}

/// Protocol fee extracted for swap direction from 24-bit packed protocolFee.
#[inline]
pub fn v4_protocol_fee_for_direction(protocol_fee_24: u32, zero_for_one: bool) -> u32 {
    if zero_for_one {
        protocol_fee_24 & 0xFFF
    } else {
        (protocol_fee_24 >> 12) & 0xFFF
    }
}

/// Combines protocol fee and LP fee into effective swap fee (in pips) per Uniswap V4 PoolManager.
#[inline]
pub fn v4_calculate_swap_fee(protocol_fee: u32, lp_fee: u32) -> u32 {
    let pf = (protocol_fee & 0xFFF) as u64;
    let lp = (lp_fee & 0xFFFFFF) as u64;
    if pf == 0 {
        return lp as u32;
    }
    let combined = pf + lp - (pf * lp) / PIPS_DENOMINATOR;
    combined as u32
}

/// Resolves effective V4 swap fee in pips.
pub fn v4_effective_fee_pips(
    pool_meta: &PoolQuoteMeta,
    state: &PoolState,
    window: Option<&LocalTickWindow>,
    zero_for_one: bool,
) -> (Option<u32>, &'static str) {
    let logged = if zero_for_one {
        state.v4_swap_fee_zfo
    } else {
        state.v4_swap_fee_ofz
    };
    if let Some(f) = logged {
        if (f as u64) < PIPS_DENOMINATOR {
            return (Some(f), FEE_SRC_SWAP_LOG);
        }
    }
    if let Some(win) = window {
        if let (Some(pf), Some(lp)) = (win.v4_protocol_fee, win.v4_lp_fee) {
            let fee = v4_calculate_swap_fee(v4_protocol_fee_for_direction(pf, zero_for_one), lp);
            if (fee as u64) < PIPS_DENOMINATOR {
                return (Some(fee), FEE_SRC_SLOT0);
            }
        }
    }
    let reg = pool_meta.fee.unwrap_or(0);
    if (reg & V4_DYNAMIC_FEE_FLAG) != 0 || (reg as u64) >= PIPS_DENOMINATOR {
        return (None, FEE_SRC_REGISTRY);
    }
    (Some(reg), FEE_SRC_REGISTRY)
}

/// Single leg V2 quote using exact integer math from rh_core.
pub fn quote_leg_v2(
    reserve_in: Option<U256>,
    reserve_out: Option<U256>,
    amount_in: U256,
    fee: &V2FeeResolution,
) -> LocalLegResult {
    if !fee.ok {
        return LocalLegResult {
            ok: false,
            reason: fee.reason.clone(),
            ..Default::default()
        };
    }
    let (r_in, r_out) = match (reserve_in, reserve_out) {
        (Some(i), Some(o)) if !i.is_zero() && !o.is_zero() => (i, o),
        _ => {
            return LocalLegResult {
                ok: false,
                reason: "MISSING_OR_ZERO_V2_RESERVES".to_string(),
                ..Default::default()
            }
        }
    };
    if amount_in.is_zero() {
        return LocalLegResult {
            ok: false,
            reason: "ZERO_AMOUNT_IN".to_string(),
            ..Default::default()
        };
    }
    match get_v2_amount_out(amount_in, r_in, r_out, fee) {
        Ok(out) => LocalLegResult {
            ok: true,
            reason: "OK".to_string(),
            amount_out: out,
            ticks_crossed: 0,
            sqrt_price_after: None,
        },
        Err(err) => LocalLegResult {
            ok: false,
            reason: err,
            ..Default::default()
        },
    }
}

/// Single leg V3/V4 quote using rh_fastpath's step loop.
pub fn quote_leg_v3_v4(
    sqrt_price_x96: Option<U256>,
    tick: Option<i32>,
    liquidity: Option<U256>,
    fee_pips: u32,
    tick_spacing: Option<i32>,
    window: &LocalTickWindow,
    zero_for_one: bool,
    amount_in: U256,
    word_boundary_steps: bool,
) -> LocalLegResult {
    if amount_in.is_zero() {
        return LocalLegResult {
            ok: false,
            reason: "ZERO_AMOUNT_IN".to_string(),
            ..Default::default()
        };
    }
    if !window.initialized {
        return LocalLegResult {
            ok: false,
            reason: format!("LOCAL_STATE_NOT_INITIALIZED: {}", window.init_reason),
            ..Default::default()
        };
    }
    let (price, t, liq) = match (sqrt_price_x96, tick, liquidity) {
        (Some(p), Some(t), Some(l)) => (p, t, l),
        _ => {
            return LocalLegResult {
                ok: false,
                reason: "MISSING_V3V4_STATE".to_string(),
                ..Default::default()
            }
        }
    };
    let liq_u128 = (liq.as_limbs()[0] as u128) | ((liq.as_limbs()[1] as u128) << 64);
    let sorted_ticks: Vec<i32> = window.ticks.keys().copied().collect();
    let sorted_liq_nets: Vec<i128> = window.ticks.values().copied().collect();

    let res = rh_fastpath::local_quote::quote_leg_v3_v4_step_loop(
        price,
        t,
        liq_u128,
        fee_pips,
        tick_spacing,
        window.min_observed_tick,
        window.max_observed_tick,
        &sorted_ticks,
        &sorted_liq_nets,
        zero_for_one,
        amount_in,
        word_boundary_steps,
    );

    if res.ok {
        LocalLegResult {
            ok: true,
            reason: "OK".to_string(),
            amount_out: res.amount_out,
            ticks_crossed: res.ticks_crossed,
            sqrt_price_after: Some(res.sqrt_price_after),
        }
    } else {
        LocalLegResult {
            ok: false,
            reason: res.reason,
            amount_out: U256::ZERO,
            ticks_crossed: 0,
            sqrt_price_after: None,
        }
    }
}

/// Helper to convert PoolQuoteMeta to rh_core::PoolMeta for V2 fee resolution.
pub fn resolve_v2_fee_quote(
    meta: &PoolQuoteMeta,
    fee_table: Option<&V2FeeTable>,
) -> V2FeeResolution {
    let pm = PoolMeta {
        token0: meta.token0,
        token1: meta.token1,
        fee: meta.fee,
        is_v3: meta.is_v3,
        is_v4: meta.is_v4,
        tick_spacing: meta.tick_spacing,
        hooks: meta.hooks,
        usd_volume: meta.usd_volume,
        factory: meta.factory,
    };
    resolve_v2_fee(&pm, fee_table)
}

/// Quotes one leg, updating fee and ticks_crossed in info.
pub fn quote_one_leg(
    pool_meta: &PoolQuoteMeta,
    state: &PoolState,
    local_windows: &std::collections::HashMap<String, LocalTickWindow>,
    token_in: [u8; 20],
    amount_in: U256,
    v2_fee_table: Option<&V2FeeTable>,
    out_fee_pips: &mut Option<u32>,
    out_ticks_crossed: &mut Option<usize>,
    word_boundary_steps: bool,
) -> LocalLegResult {
    let pool_key = pool_meta.pool.to_hex().to_lowercase();
    let window = local_windows.get(&pool_key);
    quote_one_leg_borrowed(
        pool_meta,
        state,
        window,
        token_in,
        amount_in,
        v2_fee_table,
        out_fee_pips,
        out_ticks_crossed,
        word_boundary_steps,
    )
}

/// Quotes one leg using an optionally borrowed tick window reference directly.
pub fn quote_one_leg_borrowed(
    pool_meta: &PoolQuoteMeta,
    state: &PoolState,
    window: Option<&LocalTickWindow>,
    token_in: [u8; 20],
    amount_in: U256,
    v2_fee_table: Option<&V2FeeTable>,
    out_fee_pips: &mut Option<u32>,
    out_ticks_crossed: &mut Option<usize>,
    word_boundary_steps: bool,
) -> LocalLegResult {
    let is_v3 = pool_meta.is_v3;
    let is_v4 = pool_meta.is_v4;
    let token_in = norm_token(token_in);

    if !is_v3 && !is_v4 {
        let fee = resolve_v2_fee_quote(pool_meta, v2_fee_table);
        let token0 = norm_token(pool_meta.token0);
        let (reserve_in, reserve_out) = if token_in == token0 {
            (state.reserve0, state.reserve1)
        } else {
            (state.reserve1, state.reserve0)
        };
        if fee.ok && fee.fee_denominator > 0 {
            let pips = ((fee.fee_numerator as f64 * PIPS_DENOMINATOR as f64)
                / fee.fee_denominator as f64)
                .round_ties_even() as u32;
            *out_fee_pips = Some(pips);
        }
        return quote_leg_v2(reserve_in, reserve_out, amount_in, &fee);
    }

    let window = match window {
        Some(w) => w,
        None => {
            return LocalLegResult {
                ok: false,
                reason: "NO_LOCAL_TICK_WINDOW".to_string(),
                ..Default::default()
            }
        }
    };

    let token0 = norm_token(pool_meta.token0);
    let zero_for_one = token_in == token0;

    let fee_pips = if is_v4 {
        let (fee_opt, _src) = v4_effective_fee_pips(pool_meta, state, Some(window), zero_for_one);
        match fee_opt {
            Some(f) => f,
            None => {
                return LocalLegResult {
                    ok: false,
                    reason: "V4_DYNAMIC_FEE_UNRESOLVED".to_string(),
                    ..Default::default()
                }
            }
        }
    } else {
        if window.onchain_fee_required && window.onchain_fee_pips.is_none() {
            return LocalLegResult {
                ok: false,
                reason: "ONCHAIN_FEE_READ_FAILED".to_string(),
                ..Default::default()
            };
        }
        let mut fee = pool_meta.fee.unwrap_or(0);
        if let Some(onchain_fee) = window.onchain_fee_pips {
            fee = onchain_fee;
            if window.onchain_fee_margin_pips != 0 {
                fee = (fee as i64 + window.onchain_fee_margin_pips as i64).max(0) as u32;
            }
        }
        fee
    };

    let window_ts = window.tick_spacing;
    let meta_ts = pool_meta.tick_spacing.unwrap_or(0);
    let mut tick_spacing = if window_ts > 0 {
        window_ts
    } else if meta_ts > 0 {
        meta_ts
    } else {
        0
    };
    if word_boundary_steps && tick_spacing <= 0 {
        return LocalLegResult {
            ok: false,
            reason: "INVALID_TICK_SPACING".to_string(),
            ..Default::default()
        };
    }
    if tick_spacing <= 0 {
        tick_spacing = 1;
    }

    let res = quote_leg_v3_v4(
        state.sqrt_price_x96,
        state.tick,
        state.liquidity,
        fee_pips,
        Some(tick_spacing),
        window,
        zero_for_one,
        amount_in,
        word_boundary_steps,
    );

    *out_fee_pips = Some(fee_pips);
    if res.ok {
        *out_ticks_crossed = Some(res.ticks_crossed);
    }
    res
}
