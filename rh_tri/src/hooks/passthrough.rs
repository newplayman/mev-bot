//! PassThrough hook model for hooks that do not intercept swap execution.
//!
//! Example hooks from T1 Dossier:
//!   - #5 `0xd405e0dff2d0cc7eaa48b3aec2e3f2456c072000` (permission 0x2000: BEFORE_INITIALIZE only)
//!   - #11 `0x16d1560630ce74af4478d9b8ad46548a092a2000` (permission 0x2000: BEFORE_INITIALIZE only)
//!
//! These hooks execute pure standard Uniswap V4 AMM mathematics with 0 cuts.

use crate::hooks::types::{
    HookDeductions, HookError, HookModel, HookQuote, HOOK_16D1_ADDR, HOOK_D405_ADDR,
};
use rh_core::amm_state::PoolState;
use rh_core::types::PoolId;
use rh_quote::leg_quote::{quote_leg_v3_v4, v4_effective_fee_pips};
use rh_quote::tick_window::LocalTickWindow;
use rh_quote::types::PoolQuoteMeta;
use ruint::aliases::U256;

#[derive(Clone, Debug)]
pub struct PassThroughModel {
    pub hook_address: [u8; 20],
}

impl PassThroughModel {
    pub fn new(hook_address: [u8; 20]) -> Self {
        Self { hook_address }
    }

    pub fn d405() -> Self {
        Self::new(HOOK_D405_ADDR)
    }

    pub fn d16d1() -> Self {
        Self::new(HOOK_16D1_ADDR)
    }
}

impl HookModel for PassThroughModel {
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
        Ok(pool_fee as f64 / 100.0)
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

        Ok(HookQuote {
            actual_out: res.amount_out,
            effective_in: amount_in,
            effective_fee_bps: pool_fee as f64 / 100.0,
            deductions: HookDeductions::default(),
            ticks_crossed: res.ticks_crossed,
            fee_pips: pool_fee,
        })
    }
}
