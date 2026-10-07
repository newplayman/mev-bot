//! Optimal size determination for triangular arbitrage.
//! Combines grid evaluation with golden-section refinement and gas deduction.

use crate::cycle::Cycle;
use crate::quote::{quote_cycle, CycleQuoteResult};
use rh_core::amm_state::PoolState;
use rh_core::types::PoolId;
use rh_core::v2_math::V2FeeTable;
use rh_quote::tick_window::LocalTickWindow;
use rh_quote::two_leg::search_optimal_size;
use rh_quote::types::{PoolQuoteMeta, SignedU256};
use ruint::aliases::U256;
use std::collections::HashMap;
use std::time::Instant;

/// Result of size optimization.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct BestSizeResult {
    pub optimal_amount_in: U256,
    pub gross_profit: SignedU256,
    pub net_profit: SignedU256,
    pub evals: usize,
    pub quote: Option<CycleQuoteResult>,
}

/// Helper to subtract an unsigned gas cost from a `SignedU256`.
pub fn sub_gas(gross: SignedU256, gas_cost: U256) -> SignedU256 {
    if gas_cost == U256::ZERO {
        return gross;
    }
    if gross.is_neg {
        SignedU256 {
            is_neg: true,
            mag: gross.mag + gas_cost,
        }
    } else if gross.mag >= gas_cost {
        SignedU256 {
            is_neg: false,
            mag: gross.mag - gas_cost,
        }
    } else {
        SignedU256 {
            is_neg: true,
            mag: gas_cost - gross.mag,
        }
    }
}

/// Finds the optimal input size using grid probing followed by golden-section refinement.
///
/// Parameters:
/// - `cycle`: Triangular cycle to quote.
/// - `pool_metas`: Map of pool metadata.
/// - `states`: Map of pool states.
/// - `local_windows`: Map of tick windows.
/// - `v2_fee_table`: Optional V2 fee table.
/// - `grid_sizes`: Discrete grid of candidate input sizes (e.g. 5 tiers).
/// - `gas_cost_in_base`: Estimated gas cost converted into base token units.
/// - `max_evals`: Maximum number of evaluations during golden section refinement.
pub fn best_size(
    cycle: &Cycle,
    pool_metas: &HashMap<PoolId, PoolQuoteMeta>,
    states: &HashMap<PoolId, PoolState>,
    local_windows: &HashMap<String, LocalTickWindow>,
    v2_fee_table: Option<&V2FeeTable>,
    grid_sizes: &[U256],
    gas_cost_in_base: U256,
    max_evals: usize,
) -> BestSizeResult {
    best_size_with_deadline(
        cycle,
        pool_metas,
        states,
        local_windows,
        v2_fee_table,
        grid_sizes,
        gas_cost_in_base,
        max_evals,
        None,
    )
}

/// Deadline-aware variant used by the live engine's per-block budget.
pub fn best_size_with_deadline(
    cycle: &Cycle,
    pool_metas: &HashMap<PoolId, PoolQuoteMeta>,
    states: &HashMap<PoolId, PoolState>,
    local_windows: &HashMap<String, LocalTickWindow>,
    v2_fee_table: Option<&V2FeeTable>,
    grid_sizes: &[U256],
    gas_cost_in_base: U256,
    max_evals: usize,
    deadline: Option<Instant>,
) -> BestSizeResult {
    let mut total_evals = 0usize;
    let sentinel_neg = SignedU256 {
        is_neg: true,
        mag: U256::from(1),
    };

    if grid_sizes.is_empty() {
        return BestSizeResult {
            optimal_amount_in: U256::ZERO,
            gross_profit: sentinel_neg,
            net_profit: sub_gas(sentinel_neg, gas_cost_in_base),
            evals: 0,
            quote: None,
        };
    }

    // Step 1: Probe on the grid
    let mut best_grid_size = grid_sizes[0];
    let mut best_grid_profit = sentinel_neg;
    let mut best_grid_idx = 0usize;
    let mut best_grid_quote: Option<CycleQuoteResult> = None;

    for (i, &sz) in grid_sizes.iter().enumerate() {
        if deadline.is_some_and(|d| Instant::now() >= d) {
            break;
        }
        total_evals += 1;
        if let Ok(q) = quote_cycle(cycle, pool_metas, states, local_windows, v2_fee_table, sz) {
            if q.gross_profit > best_grid_profit || best_grid_quote.is_none() {
                best_grid_profit = q.gross_profit;
                best_grid_size = sz;
                best_grid_idx = i;
                best_grid_quote = Some(q);
            }
        }
    }

    // Step 2: Determine refinement bounds around best grid point
    let lo = if best_grid_idx > 0 {
        grid_sizes[best_grid_idx - 1]
    } else {
        grid_sizes[0] / U256::from(2)
    };
    let hi = if best_grid_idx + 1 < grid_sizes.len() {
        grid_sizes[best_grid_idx + 1]
    } else {
        grid_sizes[best_grid_idx] * U256::from(2)
    };

    let min_step = if lo > U256::from(100) {
        lo / U256::from(100)
    } else {
        U256::from(1)
    };

    // Step 3: Refine with golden-section search
    let (refined_x, refined_gross, refine_evals) = {
        let probe = |x: U256| -> Option<SignedU256> {
            if deadline.is_some_and(|d| Instant::now() >= d) {
                return None;
            }
            quote_cycle(cycle, pool_metas, states, local_windows, v2_fee_table, x)
                .ok()
                .map(|q| q.gross_profit)
        };
        search_optimal_size(probe, lo, hi, min_step, max_evals)
    };
    total_evals += refine_evals;

    // Pick best between refined and grid
    let (final_x, final_gross) = if refined_gross >= best_grid_profit {
        (refined_x, refined_gross)
    } else {
        (best_grid_size, best_grid_profit)
    };

    // Re-quote at optimal point if different from cached grid quote
    let final_quote = if deadline.is_some_and(|d| Instant::now() >= d) {
        best_grid_quote
    } else if let Some(ref bq) = best_grid_quote {
        if final_x == best_grid_size {
            Some(bq.clone())
        } else {
            quote_cycle(cycle, pool_metas, states, local_windows, v2_fee_table, final_x).ok()
        }
    } else {
        quote_cycle(cycle, pool_metas, states, local_windows, v2_fee_table, final_x).ok()
    };

    let net_profit = sub_gas(final_gross, gas_cost_in_base);

    BestSizeResult {
        optimal_amount_in: final_x,
        gross_profit: final_gross,
        net_profit,
        evals: total_evals,
        quote: final_quote,
    }
}
