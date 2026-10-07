//! Implementation of Hook64e9Model (`0x64e9ae1066c47ac4a3cc0a5bd7b135908590e088`).
//!
//! Closed-form math:
//!   take = floor(A * b / 10000)
//!   effective_in = A - take
//!   out = pure_v3v4(effective_in, fee = F)
//!   effective_fee_bps = F / 100.0 + b

use crate::hooks::types::{
    HookDeductions, HookError, HookModel, HookQuote, HOOK_64E9_ADDR,
};
use rh_core::amm_state::PoolState;
use rh_core::types::PoolId;
use rh_quote::leg_quote::quote_leg_v3_v4;
use rh_quote::tick_window::LocalTickWindow;
use rh_quote::types::PoolQuoteMeta;
use ruint::aliases::U256;
use std::collections::HashMap;
use std::sync::RwLock;

/// Pool configuration for Hook64e9.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct PoolConfig64e9 {
    pub pool_id: PoolId,
    pub fee_pips: u32,
    pub b_bps: u32,
    pub enabled: bool,
    pub trusted: bool,
    pub untrusted_reason: Option<String>,
}

/// Model for 0x64e9ae10... hook.
#[derive(Debug, Default)]
pub struct Hook64e9Model {
    pub pools: RwLock<HashMap<PoolId, PoolConfig64e9>>,
}

impl Hook64e9Model {
    pub fn new() -> Self {
        Self {
            pools: RwLock::new(HashMap::new()),
        }
    }

    /// Initializes pool configuration.
    pub fn init_pool(&self, pool_id: PoolId, fee_pips: u32, b_bps: u32, enabled: bool) {
        let mut pools = self.pools.write().expect("lock poisoned");
        if b_bps > 10000 || fee_pips >= 1_000_000 {
            pools.insert(
                pool_id,
                PoolConfig64e9 {
                    pool_id,
                    fee_pips,
                    b_bps,
                    enabled,
                    trusted: false,
                    untrusted_reason: Some("HOOK_VIEW_OUT_OF_BOUNDS".to_string()),
                },
            );
            return;
        }

        let trusted = enabled;
        let reason = if trusted {
            None
        } else {
            Some("HOOK_DISABLED".to_string())
        };

        pools.insert(
            pool_id,
            PoolConfig64e9 {
                pool_id,
                fee_pips,
                b_bps,
                enabled,
                trusted,
                untrusted_reason: reason,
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
                PoolConfig64e9 {
                    pool_id,
                    fee_pips: 0,
                    b_bps: 0,
                    enabled: false,
                    trusted: false,
                    untrusted_reason: Some(reason.to_string()),
                },
            );
        }
    }

    /// Dynamically updates LP fee override F from Swap event.
    pub fn update_fee(&self, pool_id: PoolId, fee_pips: u32) {
        let mut pools = self.pools.write().expect("lock poisoned");
        if let Some(cfg) = pools.get_mut(&pool_id) {
            if cfg.trusted && fee_pips < 1_000_000 {
                cfg.fee_pips = fee_pips;
            }
        }
    }

    pub fn get_config(&self, pool_id: &PoolId) -> Option<PoolConfig64e9> {
        self.pools.read().expect("lock poisoned").get(pool_id).cloned()
    }
}

impl HookModel for Hook64e9Model {
    fn hook_address(&self) -> [u8; 20] {
        HOOK_64E9_ADDR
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
        _state: &PoolState,
        _window: Option<&LocalTickWindow>,
        _zero_for_one: bool,
    ) -> Result<f64, HookError> {
        let pools = self.pools.read().expect("lock poisoned");
        let cfg = pools.get(&pool_meta.pool).ok_or_else(|| {
            HookError::MissingParams("Pool not initialized in 64e9 model".to_string())
        })?;

        if !cfg.trusted {
            if !cfg.enabled {
                return Err(HookError::Disabled);
            }
            return Err(HookError::Untrusted(
                cfg.untrusted_reason.clone().unwrap_or_default(),
            ));
        }

        Ok((cfg.fee_pips as f64 / 100.0) + (cfg.b_bps as f64))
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
            HookError::MissingParams("Pool not initialized in 64e9 model".to_string())
        })?;

        if !cfg.trusted {
            if !cfg.enabled {
                return Err(HookError::Disabled);
            }
            return Err(HookError::Untrusted(
                cfg.untrusted_reason.clone().unwrap_or_default(),
            ));
        }

        let win = window.ok_or(HookError::MissingTickWindow)?;
        if !win.initialized {
            return Err(HookError::MissingTickWindow);
        }

        // 1. Input-side cut: take = floor(A * b / 10000)
        let b_u256 = U256::from(cfg.b_bps);
        let denom = U256::from(10000);
        let take = (amount_in * b_u256) / denom;
        let effective_in = amount_in.saturating_sub(take);

        if effective_in == U256::ZERO {
            return Err(HookError::ZeroEffectiveInput);
        }

        // 2. Pure V3/V4 swap with fee = cfg.fee_pips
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
            cfg.fee_pips,
            Some(tick_spacing),
            win,
            zero_for_one,
            effective_in,
            false,
        );

        if !res.ok {
            return Err(HookError::MathError(res.reason));
        }

        let effective_fee_bps = (cfg.fee_pips as f64 / 100.0) + (cfg.b_bps as f64);

        Ok(HookQuote {
            actual_out: res.amount_out,
            effective_in,
            effective_fee_bps,
            deductions: HookDeductions {
                input_cut: take,
                creator_cut: U256::ZERO,
                hook_fee_cut: U256::ZERO,
                const_cut: U256::ZERO,
            },
            ticks_crossed: res.ticks_crossed,
            fee_pips: cfg.fee_pips,
        })
    }
}
