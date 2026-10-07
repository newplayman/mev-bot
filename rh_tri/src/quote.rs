//! Triangular cycle local quoting engine chaining three legs.

use crate::cycle::Cycle;
use rh_core::amm_state::PoolState;
use rh_core::types::PoolId;
use rh_core::v2_math::V2FeeTable;
use rh_quote::leg_quote::quote_one_leg;
use rh_quote::tick_window::LocalTickWindow;
use rh_quote::types::{PoolQuoteMeta, SignedU256};
use ruint::aliases::U256;
use std::collections::HashMap;
use std::fmt;

/// Error returned when cycle quoting fails on any leg.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct QuoteError {
    pub leg: usize,
    pub pool: PoolId,
    pub reason: String,
}

impl fmt::Display for QuoteError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(
            f,
            "Quote failed on leg {} (pool {}): {}",
            self.leg,
            self.pool.to_hex(),
            self.reason
        )
    }
}

impl std::error::Error for QuoteError {}

/// Result of quoting an entire triangular arbitrage cycle.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct CycleQuoteResult {
    /// Token outputs of leg 0, leg 1, leg 2 respectively
    pub leg_outs: [U256; 3],
    /// Final token out (leg 2 output in base token)
    pub total_out: U256,
    /// Gross profit = total_out - amount_in (signed)
    pub gross_profit: SignedU256,
    /// Effective fee pips recorded per leg
    pub fees_pips: [Option<u32>; 3],
    /// Crossed ticks count per leg
    pub ticks_crossed: [Option<usize>; 3],
}

/// Quotes a 3-leg cycle by consecutively calling `quote_one_leg`.
///
/// Returns `Err(QuoteError)` if any leg is unsupported, fails, or produces zero output.
pub fn quote_cycle(
    cycle: &Cycle,
    pool_metas: &HashMap<PoolId, PoolQuoteMeta>,
    states: &HashMap<PoolId, PoolState>,
    local_windows: &HashMap<String, LocalTickWindow>,
    v2_fee_table: Option<&V2FeeTable>,
    amount_in: U256,
) -> Result<CycleQuoteResult, QuoteError> {
    if amount_in == U256::ZERO {
        return Err(QuoteError {
            leg: 0,
            pool: cycle.pools[0],
            reason: "ZERO_AMOUNT_IN".to_string(),
        });
    }

    let mut current_in = amount_in;
    let mut leg_outs = [U256::ZERO; 3];
    let mut fees_pips = [None; 3];
    let mut ticks_crossed = [None; 3];

    for i in 0..3 {
        let pool_id = cycle.pools[i];
        let meta = pool_metas.get(&pool_id).ok_or_else(|| QuoteError {
            leg: i,
            pool: pool_id,
            reason: "MISSING_POOL_META".to_string(),
        })?;
        let state = states.get(&pool_id).ok_or_else(|| QuoteError {
            leg: i,
            pool: pool_id,
            reason: "MISSING_POOL_STATE".to_string(),
        })?;

        let token_in = cycle.tokens[i];
        let mut out_fee = None;
        let mut out_ticks = None;

        let leg_res = quote_one_leg(
            meta,
            state,
            local_windows,
            token_in,
            current_in,
            v2_fee_table,
            &mut out_fee,
            &mut out_ticks,
            false,
        );

        if !leg_res.ok || leg_res.amount_out == U256::ZERO {
            return Err(QuoteError {
                leg: i,
                pool: pool_id,
                reason: if !leg_res.ok {
                    leg_res.reason
                } else {
                    "ZERO_AMOUNT_OUT".to_string()
                },
            });
        }

        current_in = leg_res.amount_out;
        leg_outs[i] = current_in;
        fees_pips[i] = out_fee;
        ticks_crossed[i] = out_ticks;
    }

    let gross_profit = SignedU256::sub(current_in, amount_in);

    Ok(CycleQuoteResult {
        leg_outs,
        total_out: current_in,
        gross_profit,
        fees_pips,
        ticks_crossed,
    })
}
