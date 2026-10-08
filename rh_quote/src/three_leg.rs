//! Exact three-leg chained quotation module (`rh_quote::three_leg`).
//!
//! Evaluates cyclical routes: T0 -(P0)-> T1 -(P1)-> T2 -(P2)-> T0.
//! Strictly replicates exact math per hop, records per-leg fees and crossed ticks,
//! and fails closed on missing tick windows, unresolved dynamic fees, non-zero taxes,
//! or untrusted V4 hooks.

use crate::leg_quote::{quote_one_leg, v4_hooks_nonzero};
use crate::tick_window::LocalTickWindow;
use crate::types::{norm_token, PoolQuoteMeta, SignedU256};
use rh_core::amm_state::PoolState;
use rh_core::types::PoolId;
use rh_core::v2_math::V2FeeTable;
use ruint::aliases::U256;
use serde::{Deserialize, Serialize};
use std::collections::HashMap;

/// Individual hop quotation detail for a 3-leg cycle.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct ThreeLegHopQuote {
    pub leg: usize,
    pub pool: PoolId,
    pub token_in: [u8; 20],
    pub token_out: [u8; 20],
    pub amount_in: U256,
    pub amount_out: U256,
    pub fee_pips: Option<u32>,
    pub ticks_crossed: Option<usize>,
}

/// Result of evaluating an exact three-leg quotation.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct ThreeLegQuoteResult {
    pub ok: bool,
    pub reject_reason: Option<String>,
    pub amount_in: U256,
    pub leg_outs: [U256; 3],
    pub total_out: U256,
    pub gross_profit: SignedU256,
    pub hops: Vec<ThreeLegHopQuote>,
    pub gas_status: String,
}

impl Default for ThreeLegQuoteResult {
    fn default() -> Self {
        Self {
            ok: false,
            reject_reason: None,
            amount_in: U256::ZERO,
            leg_outs: [U256::ZERO; 3],
            total_out: U256::ZERO,
            gross_profit: SignedU256::ZERO,
            hops: Vec::new(),
            gas_status: "UNKNOWN_THREE_LEG_GAS".to_string(),
        }
    }
}

/// Executes exact sequential 3-leg quote along tokens[0] -> tokens[1] -> tokens[2] -> tokens[3].
///
/// Pre-requisite: tokens[0] == tokens[3], tokens[0], tokens[1], tokens[2] mutually distinct.
pub fn quote_three_leg_exact<F>(
    pools: [&PoolQuoteMeta; 3],
    tokens: [[u8; 20]; 4],
    states: [&PoolState; 3],
    windows: &HashMap<String, LocalTickWindow>,
    v2_fee_table: Option<&V2FeeTable>,
    amount_in: U256,
    word_boundary_steps: bool,
    is_tax_known_and_zero: F,
) -> ThreeLegQuoteResult
where
    F: Fn([u8; 20], &PoolQuoteMeta) -> bool,
{
    if amount_in == U256::ZERO {
        return ThreeLegQuoteResult {
            reject_reason: Some("ZERO_AMOUNT_IN".to_string()),
            ..Default::default()
        };
    }

    if tokens[0] != tokens[3] {
        return ThreeLegQuoteResult {
            amount_in,
            reject_reason: Some("CYCLE_NOT_CLOSED".to_string()),
            ..Default::default()
        };
    }

    let t0 = norm_token(tokens[0]);
    let t1 = norm_token(tokens[1]);
    let t2 = norm_token(tokens[2]);
    if t0 == t1 || t1 == t2 || t0 == t2 {
        return ThreeLegQuoteResult {
            amount_in,
            reject_reason: Some("DEGENERATE_CYCLE_DUPLICATE_TOKENS".to_string()),
            ..Default::default()
        };
    }

    let p0 = pools[0].pool;
    let p1 = pools[1].pool;
    let p2 = pools[2].pool;
    if p0 == p1 || p1 == p2 || p0 == p2 {
        return ThreeLegQuoteResult {
            amount_in,
            reject_reason: Some("DEGENERATE_CYCLE_REUSED_POOL".to_string()),
            ..Default::default()
        };
    }

    // 1. Strict Hook, Fee and Tax Fences (fail closed)
    for i in 0..3 {
        let meta = pools[i];
        if v4_hooks_nonzero(meta) {
            return ThreeLegQuoteResult {
                amount_in,
                reject_reason: Some(format!("LEG{}_V4_HOOKS_NONZERO_UNTRUSTED", i)),
                ..Default::default()
            };
        }
        let in_tok = tokens[i];
        let out_tok = tokens[i + 1];
        if !is_tax_known_and_zero(in_tok, meta) {
            return ThreeLegQuoteResult {
                amount_in,
                reject_reason: Some(format!("LEG{}_IN_TAX_NOT_KNOWN_OR_NONZERO", i)),
                ..Default::default()
            };
        }
        if !is_tax_known_and_zero(out_tok, meta) {
            return ThreeLegQuoteResult {
                amount_in,
                reject_reason: Some(format!("LEG{}_OUT_TAX_NOT_KNOWN_OR_NONZERO", i)),
                ..Default::default()
            };
        }
        if !meta.is_v3 && !meta.is_v4 {
            let fee = crate::leg_quote::resolve_v2_fee_quote(meta, v2_fee_table);
            if !fee.ok {
                return ThreeLegQuoteResult {
                    amount_in,
                    reject_reason: Some(format!("LEG{}_UNSUPPORTED_V2_FEE_UNKNOWN", i)),
                    ..Default::default()
                };
            }
        }
    }

    let mut current_in = amount_in;
    let mut leg_outs = [U256::ZERO; 3];
    let mut hops = Vec::with_capacity(3);

    for i in 0..3 {
        let meta = pools[i];
        let state = states[i];
        let token_in = tokens[i];
        let token_out = tokens[i + 1];

        let mut out_fee_pips = None;
        let mut out_ticks_crossed = None;

        let leg_res = quote_one_leg(
            meta,
            state,
            windows,
            token_in,
            current_in,
            v2_fee_table,
            &mut out_fee_pips,
            &mut out_ticks_crossed,
            word_boundary_steps,
        );

        if !leg_res.ok {
            return ThreeLegQuoteResult {
                amount_in,
                leg_outs,
                reject_reason: Some(format!("LEG{}_{}", i, leg_res.reason)),
                hops,
                gas_status: "UNKNOWN_THREE_LEG_GAS".to_string(),
                ..Default::default()
            };
        }

        if leg_res.amount_out == U256::ZERO {
            return ThreeLegQuoteResult {
                amount_in,
                leg_outs,
                reject_reason: Some(format!("LEG{}_ZERO_OUTPUT", i)),
                hops,
                gas_status: "UNKNOWN_THREE_LEG_GAS".to_string(),
                ..Default::default()
            };
        }

        leg_outs[i] = leg_res.amount_out;
        hops.push(ThreeLegHopQuote {
            leg: i,
            pool: meta.pool,
            token_in,
            token_out,
            amount_in: current_in,
            amount_out: leg_res.amount_out,
            fee_pips: out_fee_pips,
            ticks_crossed: out_ticks_crossed,
        });

        current_in = leg_res.amount_out;
    }

    let total_out = current_in;
    let gross_profit = SignedU256::sub(total_out, amount_in);

    ThreeLegQuoteResult {
        ok: true,
        reject_reason: None,
        amount_in,
        leg_outs,
        total_out,
        gross_profit,
        hops,
        gas_status: "UNKNOWN_THREE_LEG_GAS".to_string(),
    }
}
