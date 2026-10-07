//! Implementation of HookE5e7Model (`0xe5e702641ea86f4ae6cc3cdaed2b886f976be044`).
//!
//! Closed-form math:
//!   pure_out = pure_v3v4(amount_in, fee = pool_fee)
//!   cut_creator = floor(pure_out * creatorBps / 10000)
//!   cut_hook = floor(pure_out * hookFeeBps / 10000)
//!   actual_out = max(0, pure_out - cut_creator - cut_hook)
//!   effective_fee_bps = pool_fee / 100.0 + creatorBps + hookFeeBps

use crate::hooks::types::{
    HookDeductions, HookError, HookModel, HookQuote, HOOK_E5E7_ADDR,
};
use rh_core::amm_state::PoolState;
use rh_core::types::PoolId;
use rh_quote::leg_quote::{quote_leg_v3_v4, v4_effective_fee_pips};
use rh_quote::tick_window::LocalTickWindow;
use rh_quote::types::PoolQuoteMeta;
use ruint::aliases::U256;
use std::collections::HashMap;
use std::sync::RwLock;

/// Pool configuration for HookE5e7.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct PoolConfigE5e7 {
    pub pool_id: PoolId,
    pub creator_bps: u32,
    pub hook_fee_bps: u32,
    pub trusted: bool,
    pub untrusted_reason: Option<String>,
}

/// Model for 0xe5e70264... hook.
#[derive(Debug, Default)]
pub struct HookE5e7Model {
    pub pools: RwLock<HashMap<PoolId, PoolConfigE5e7>>,
}

impl HookE5e7Model {
    pub fn new() -> Self {
        Self {
            pools: RwLock::new(HashMap::new()),
        }
    }

    /// Initializes pool configuration.
    pub fn init_pool(&self, pool_id: PoolId, creator_bps: u32, hook_fee_bps: u32) {
        let mut pools = self.pools.write().expect("lock poisoned");
        if creator_bps > 10000 || hook_fee_bps > 10000 || (creator_bps + hook_fee_bps > 10000) {
            pools.insert(
                pool_id,
                PoolConfigE5e7 {
                    pool_id,
                    creator_bps,
                    hook_fee_bps,
                    trusted: false,
                    untrusted_reason: Some("HOOK_VIEW_OUT_OF_BOUNDS".to_string()),
                },
            );
            return;
        }

        pools.insert(
            pool_id,
            PoolConfigE5e7 {
                pool_id,
                creator_bps,
                hook_fee_bps,
                trusted: true,
                untrusted_reason: None,
            },
        );
    }

    /// Marks a pool as untrusted with the given reason.
    pub fn set_untrusted(&self, pool_id: PoolId, reason: &str) {
        let mut pools = self.pools.write().expect("lock poisoned");
        if let Some(cfg) = pools.get_mut(&pool_id) {
            cfg.trusted = false;
            cfg.untrusted_reason = Some(reason.to_string());
        } else {
            pools.insert(
                pool_id,
                PoolConfigE5e7 {
                    pool_id,
                    creator_bps: 0,
                    hook_fee_bps: 100,
                    trusted: false,
                    untrusted_reason: Some(reason.to_string()),
                },
            );
        }
    }

    pub fn get_config(&self, pool_id: &PoolId) -> Option<PoolConfigE5e7> {
        self.pools.read().expect("lock poisoned").get(pool_id).cloned()
    }
}

impl HookModel for HookE5e7Model {
    fn hook_address(&self) -> [u8; 20] {
        HOOK_E5E7_ADDR
    }

    fn is_trusted(&self, pool_id: &PoolId) -> bool {
        self.pools
            .read()
            .expect("lock poisoned")
            .get(pool_id)
            .map(|c| c.trusted)
            .unwrap_or(false)
    }

    fn effective_fee_bps(
        &self,
        pool_meta: &PoolQuoteMeta,
        state: &PoolState,
        window: Option<&LocalTickWindow>,
        zero_for_one: bool,
    ) -> Result<f64, HookError> {
        let pools = self.pools.read().expect("lock poisoned");
        let cfg = pools.get(&pool_meta.pool).ok_or_else(|| {
            HookError::MissingParams("Pool not initialized in e5e7 model".to_string())
        })?;

        if !cfg.trusted {
            return Err(HookError::Untrusted(
                cfg.untrusted_reason.clone().unwrap_or_default(),
            ));
        }

        let (fee_opt, _src) = v4_effective_fee_pips(pool_meta, state, window, zero_for_one);
        let pool_fee = fee_opt.unwrap_or(0);

        Ok((pool_fee as f64 / 100.0) + (cfg.creator_bps as f64) + (cfg.hook_fee_bps as f64))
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

        let pools = self.pools.read().expect("lock poisoned");
        let cfg = pools.get(&pool_meta.pool).ok_or_else(|| {
            HookError::MissingParams("Pool not initialized in e5e7 model".to_string())
        })?;

        if !cfg.trusted {
            return Err(HookError::Untrusted(
                cfg.untrusted_reason.clone().unwrap_or_default(),
            ));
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

        // 1. Pure V3/V4 swap on input amount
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

        // 2. Output-side double floor cuts
        let denom = U256::from(10000);
        let cut_creator = (pure_out * U256::from(cfg.creator_bps)) / denom;
        let cut_hook = (pure_out * U256::from(cfg.hook_fee_bps)) / denom;

        let actual_out = pure_out
            .saturating_sub(cut_creator)
            .saturating_sub(cut_hook);

        let effective_fee_bps =
            (pool_fee as f64 / 100.0) + (cfg.creator_bps as f64) + (cfg.hook_fee_bps as f64);

        Ok(HookQuote {
            actual_out,
            effective_in: amount_in,
            effective_fee_bps,
            deductions: HookDeductions {
                input_cut: U256::ZERO,
                creator_cut: cut_creator,
                hook_fee_cut: cut_hook,
                const_cut: U256::ZERO,
            },
            ticks_crossed: res.ticks_crossed,
            fee_pips: pool_fee,
        })
    }
}
