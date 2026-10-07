//! ConstBps hook model with evidence analysis from T1 dossier.
//!
//! Case Analysis for #7 `0xfbf47e5de83e0cc2896d7e80165a59c61d90dddc` (T1 Dossier & MODELING_FEASIBILITY_CN.md §2.3):
//!   - Permission: `0x1ddc` (BSRD + ASRD present).
//!   - Source Code: UNVERIFIED.
//!   - Mechanism: Constant 200 bps deduction on currency0 only.
//!     * zero_for_one (token0 is input): BSRD cuts 200 bps on input: take = floor(A * 200 / 10000), effective_in = A - take.
//!     * one_for_zero (token0 is output): pure swap first, then ASRD cuts 200 bps on output: cut = floor(out * 200 / 10000).
//!   - Evidence: Verified on 4 probe points in d_verify.json with 0 wei residual; selector 0xc473413a returns 200.
//!   - Risks: Multi-tick crossing unverified; competitors win 98.3% of opportunities at Delta=1 block; nominal opportunity only.
//!
//! This module provides `ConstBpsModel` implementing this exact currency0-targeted constant cut rule.

use crate::hooks::types::{
    HookDeductions, HookError, HookModel, HookQuote, HOOK_FBF4_ADDR,
};
use rh_core::amm_state::PoolState;
use rh_core::types::PoolId;
use rh_quote::leg_quote::{quote_leg_v3_v4, v4_effective_fee_pips};
use rh_quote::tick_window::LocalTickWindow;
use rh_quote::types::PoolQuoteMeta;
use ruint::aliases::U256;

#[derive(Clone, Debug)]
pub struct ConstBpsModel {
    pub hook_address: [u8; 20],
    pub bps: u32,
    pub currency0_only: bool,
}

impl ConstBpsModel {
    pub fn new(hook_address: [u8; 20], bps: u32, currency0_only: bool) -> Self {
        Self {
            hook_address,
            bps,
            currency0_only,
        }
    }

    /// Preconfigured model for 0xfbf4 (200 bps constant cut on currency0).
    pub fn fbf4() -> Self {
        Self::new(HOOK_FBF4_ADDR, 200, true)
    }
}

impl HookModel for ConstBpsModel {
    fn hook_address(&self) -> [u8; 20] {
        self.hook_address
    }

    fn is_trusted(&self, _pool_id: &PoolId) -> bool {
        true
    }

    fn effective_fee_bps(
        &self,
        pool_meta: &PoolQuoteMeta,
        state: &PoolState,
        window: Option<&LocalTickWindow>,
        zero_for_one: bool,
    ) -> Result<f64, HookError> {
        let (fee_opt, _src) = v4_effective_fee_pips(pool_meta, state, window, zero_for_one);
        let pool_fee = fee_opt.unwrap_or(0);
        let mut total_bps = pool_fee as f64 / 100.0;
        if !self.currency0_only || zero_for_one {
            total_bps += self.bps as f64;
        } else {
            total_bps += self.bps as f64;
        }
        Ok(total_bps)
    }

    fn quote_exact_in(
        &self,
        pool_meta: &PoolQuoteMeta,
        state: &PoolState,
        window: Option<&LocalTickWindow>,
        zero_for_one: bool,
        amount_in: U256,
    ) -> Result<HookQuote, HookError> {
        if amount_in == U256::ZERO {
            return Err(HookError::ZeroAmountIn);
        }

        let win = window.ok_or(HookError::MissingTickWindow)?;
        if !win.initialized {
            return Err(HookError::MissingTickWindow);
        }

        let (fee_opt, _src) = v4_effective_fee_pips(pool_meta, state, Some(win), zero_for_one);
        let pool_fee = match fee_opt {
            Some(f) => f,
            None => {
                return Err(HookError::MathError(
                    "V4_DYNAMIC_FEE_UNRESOLVED".to_string(),
                ))
            }
        };

        let window_ts = win.tick_spacing;
        let meta_ts = pool_meta.tick_spacing.unwrap_or(0);
        let mut tick_spacing = if window_ts > 0 {
            window_ts
        } else if meta_ts > 0 {
            meta_ts
        } else {
            1
        };
        if tick_spacing <= 0 {
            tick_spacing = 1;
        }

        let denom = U256::from(10000);
        let bps_u256 = U256::from(self.bps);

        if self.currency0_only {
            if zero_for_one {
                // Currency0 is token_in: BSRD cuts on input side
                let take = (amount_in * bps_u256) / denom;
                let effective_in = amount_in.saturating_sub(take);
                if effective_in == U256::ZERO {
                    return Err(HookError::ZeroEffectiveInput);
                }

                let res = quote_leg_v3_v4(
                    state.sqrt_price_x96,
                    state.tick,
                    state.liquidity,
                    pool_fee,
                    Some(tick_spacing),
                    win,
                    zero_for_one,
                    effective_in,
                    false,
                );

                if !res.ok {
                    return Err(HookError::MathError(res.reason));
                }

                Ok(HookQuote {
                    actual_out: res.amount_out,
                    effective_in,
                    effective_fee_bps: (pool_fee as f64 / 100.0) + (self.bps as f64),
                    deductions: HookDeductions {
                        input_cut: take,
                        creator_cut: U256::ZERO,
                        hook_fee_cut: U256::ZERO,
                        const_cut: U256::ZERO,
                    },
                    ticks_crossed: res.ticks_crossed,
                    fee_pips: pool_fee,
                })
            } else {
                // Currency0 is token_out: ASRD cuts on output side
                let res = quote_leg_v3_v4(
                    state.sqrt_price_x96,
                    state.tick,
                    state.liquidity,
                    pool_fee,
                    Some(tick_spacing),
                    win,
                    zero_for_one,
                    amount_in,
                    false,
                );

                if !res.ok {
                    return Err(HookError::MathError(res.reason));
                }

                let pure_out = res.amount_out;
                let cut = (pure_out * bps_u256) / denom;
                let actual_out = pure_out.saturating_sub(cut);

                Ok(HookQuote {
                    actual_out,
                    effective_in: amount_in,
                    effective_fee_bps: (pool_fee as f64 / 100.0) + (self.bps as f64),
                    deductions: HookDeductions {
                        input_cut: U256::ZERO,
                        creator_cut: U256::ZERO,
                        hook_fee_cut: U256::ZERO,
                        const_cut: cut,
                    },
                    ticks_crossed: res.ticks_crossed,
                    fee_pips: pool_fee,
                })
            }
        } else {
            // General dual-side or output-side cut
            let res = quote_leg_v3_v4(
                state.sqrt_price_x96,
                state.tick,
                state.liquidity,
                pool_fee,
                Some(tick_spacing),
                win,
                zero_for_one,
                amount_in,
                false,
            );

            if !res.ok {
                return Err(HookError::MathError(res.reason));
            }

            let pure_out = res.amount_out;
            let cut = (pure_out * bps_u256) / denom;
            let actual_out = pure_out.saturating_sub(cut);

            Ok(HookQuote {
                actual_out,
                effective_in: amount_in,
                effective_fee_bps: (pool_fee as f64 / 100.0) + (self.bps as f64),
                deductions: HookDeductions {
                    input_cut: U256::ZERO,
                    creator_cut: U256::ZERO,
                    hook_fee_cut: U256::ZERO,
                    const_cut: cut,
                },
                ticks_crossed: res.ticks_crossed,
                fee_pips: pool_fee,
            })
        }
    }
}
