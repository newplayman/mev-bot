use alloy_primitives::U256;
use serde::{Deserialize, Serialize};
use std::collections::{HashMap, HashSet};

pub const L2_BLOCK_SANITY_MIN: u64 = 50_000_000;
pub const DEFAULT_GAS_LIMIT_EST: u64 = 700_000;
pub const DEFAULT_GAS_BUFFER: f64 = 1.5;
pub const DEFAULT_TARGET_NET_USD: f64 = 0.03;
pub const DEFAULT_SLACK_BLOCKS: u64 = 25;
pub const DEFAULT_SLACK_SECONDS: u64 = 3;

pub const POOL_MANAGER: &str = "0x8366a39cc670b4001a1121b8f6a443a643e40951";
pub const WETH_ADDR: &str = "0x0bd7d308f8e1639fab988df18a8011f41eacad73";
pub const ZERO_ADDRESS: &str = "0x0000000000000000000000000000000000000000";

/// Stable reject codes from tools/live/live_plan.py
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, Serialize, Deserialize)]
pub enum PlanRejectCode {
    PlanNoArbPlan,
    PlanBadInput,
    PlanL2BlockImplausible,
    PlanNotTwoLegLoop,
    PlanTokenNotWhitelisted,
    PlanBadAmount,
    PlanAmountExceedsCap,
    PlanPoolTypeHookedV4,
    PlanPoolTypeHookedV4DynamicFee,
    PlanPoolHookDenied,
    PlanPoolTypeAlgebra,
    PlanPoolTypeUnknown,
    PlanMinProfitUnreachable,
    PlanBuildError,
    PlanSelfCheckFailed,
    V2GuardUnavailable,
    GuardResidualNonpositive,
    MinEffectiveExcess,
    PlanTaxUnknown,
    PlanTaxNonzero,
    PlanTaxStale,
}

impl PlanRejectCode {
    pub fn as_str(&self) -> &'static str {
        match self {
            Self::PlanNoArbPlan => "PLAN_NO_ARB_PLAN",
            Self::PlanBadInput => "PLAN_BAD_INPUT",
            Self::PlanL2BlockImplausible => "PLAN_L2_BLOCK_IMPLAUSIBLE",
            Self::PlanNotTwoLegLoop => "PLAN_NOT_TWO_LEG_LOOP",
            Self::PlanTokenNotWhitelisted => "PLAN_TOKEN_NOT_WHITELISTED",
            Self::PlanBadAmount => "PLAN_BAD_AMOUNT",
            Self::PlanAmountExceedsCap => "PLAN_AMOUNT_EXCEEDS_CAP",
            Self::PlanPoolTypeHookedV4 => "PLAN_POOL_TYPE_HOOKED_V4",
            Self::PlanPoolTypeHookedV4DynamicFee => "PLAN_POOL_TYPE_HOOKED_V4_DYNAMIC_FEE",
            Self::PlanPoolHookDenied => "PLAN_POOL_HOOK_DENIED",
            Self::PlanPoolTypeAlgebra => "PLAN_POOL_TYPE_ALGEBRA",
            Self::PlanPoolTypeUnknown => "PLAN_POOL_TYPE_UNKNOWN",
            Self::PlanMinProfitUnreachable => "PLAN_MIN_PROFIT_UNREACHABLE",
            Self::PlanBuildError => "PLAN_BUILD_ERROR",
            Self::PlanSelfCheckFailed => "PLAN_SELF_CHECK_FAILED",
            Self::V2GuardUnavailable => "V2_GUARD_UNAVAILABLE",
            Self::GuardResidualNonpositive => "GUARD_RESIDUAL_NONPOSITIVE",
            Self::MinEffectiveExcess => "MIN_EFFECTIVE_EXCESS",
            Self::PlanTaxUnknown => "PLAN_TAX_UNKNOWN",
            Self::PlanTaxNonzero => "PLAN_TAX_NONZERO",
            Self::PlanTaxStale => "PLAN_TAX_STALE",
        }
    }
}

impl std::fmt::Display for PlanRejectCode {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        write!(f, "{}", self.as_str())
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct PlanRefusal {
    pub code: PlanRejectCode,
    pub detail: String,
}

impl std::fmt::Display for PlanRefusal {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        write!(f, "{}: {}", self.code.as_str(), self.detail)
    }
}

impl std::error::Error for PlanRefusal {}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct PlanDto {
    #[serde(rename = "legA")]
    pub leg_a: String,
    #[serde(rename = "legB")]
    pub leg_b: String,
    #[serde(rename = "tokenQuote")]
    pub token_quote: String,
    #[serde(rename = "tokenBase")]
    pub token_base: String,
    pub direction: u8,
    #[serde(rename = "amountIn")]
    pub amount_in: U256,
    #[serde(rename = "minProfit")]
    pub min_profit: U256,
    pub deadline: U256,
    #[serde(rename = "maxBlockNumber")]
    pub max_block_number: U256,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct GuardDto {
    pub kind: u8,
    pub target: String,
    #[serde(rename = "poolId")]
    pub pool_id: String,
    pub lo: U256,
    pub hi: U256,
    pub which: u8,
}

#[derive(Debug, Clone)]
pub struct HookGate {
    pub extra_gas: u64,
    pub gate: bool,
}

#[derive(Debug, Clone)]
pub struct LivePlanConfig {
    pub max_amount_in_by_asset: HashMap<String, u128>,
    pub quote_tokens: HashMap<String, u8>,
    pub require_base_tax_clear: bool,
    pub gas_limit_est: u64,
    pub gas_buffer: f64,
    pub target_net_usd: f64,
    pub slack_blocks: u64,
    pub slack_seconds: u64,
    pub algebra_pools: HashSet<String>,
    pub allow_hooked_v4: bool,
    pub allow_algebra: bool,
    pub executor_version: String,
    pub v2_guard_band: String,
    pub v2_guard_adverse_frac: f64,
    pub v2_guard_favorable_bps: f64,
    pub v2_guard_band_max_excess_bps: f64,
    pub v2_guard_residual_cap: String,
    pub v2_guard_residual_gas: String,
    pub min_effective_excess_bps: f64,
    pub effective_fee_hurdle: String,
    pub allowed_v4_hooks: HashMap<String, HookGate>,
    pub deny_pools: HashSet<String>,
}

impl Default for LivePlanConfig {
    fn default() -> Self {
        let mut quote_tokens = HashMap::new();
        quote_tokens.insert(WETH_ADDR.to_lowercase(), 18);
        quote_tokens.insert("0x5fc5360d0400a0fd4f2af552add042d716f1d168".to_string(), 6); // USDC
        quote_tokens.insert("0x38b2d137f8646b2b48981442c5b967d8f4bc9243".to_string(), 6); // USDT

        let mut max_amount_in_by_asset = HashMap::new();
        max_amount_in_by_asset.insert("0x5fc5360d0400a0fd4f2af552add042d716f1d168".to_string(), 500_000_000);
        max_amount_in_by_asset.insert("0x38b2d137f8646b2b48981442c5b967d8f4bc9243".to_string(), 500_000_000);
        max_amount_in_by_asset.insert(WETH_ADDR.to_lowercase(), 10 * 1_000_000_000_000_000_000u128);

        Self {
            max_amount_in_by_asset,
            quote_tokens,
            require_base_tax_clear: true,
            gas_limit_est: DEFAULT_GAS_LIMIT_EST,
            gas_buffer: DEFAULT_GAS_BUFFER,
            target_net_usd: DEFAULT_TARGET_NET_USD,
            slack_blocks: DEFAULT_SLACK_BLOCKS,
            slack_seconds: DEFAULT_SLACK_SECONDS,
            algebra_pools: HashSet::new(),
            allow_hooked_v4: false,
            allow_algebra: false,
            executor_version: "v2".to_string(),
            v2_guard_band: "profit_band".to_string(),
            v2_guard_adverse_frac: 0.5,
            v2_guard_favorable_bps: 500.0,
            v2_guard_band_max_excess_bps: 1000.0,
            v2_guard_residual_cap: "on".to_string(),
            v2_guard_residual_gas: "once".to_string(),
            min_effective_excess_bps: 0.0,
            effective_fee_hurdle: "off".to_string(),
            allowed_v4_hooks: HashMap::new(),
            deny_pools: HashSet::new(),
        }
    }
}

impl LivePlanConfig {
    pub fn from_json(v: &serde_json::Value) -> Self {
        let mut cfg = Self::default();
        if let Some(obj) = v.as_object() {
            if let Some(ev) = obj.get("executor_version").and_then(|x| x.as_str()) {
                cfg.executor_version = ev.to_string();
            }
            if let Some(vb) = obj.get("v2_guard_band").and_then(|x| x.as_str()) {
                cfg.v2_guard_band = vb.to_string();
            }
            if let Some(rc) = obj.get("v2_guard_residual_cap").and_then(|x| x.as_str()) {
                cfg.v2_guard_residual_cap = rc.to_string();
            }
            if let Some(rg) = obj.get("v2_guard_residual_gas").and_then(|x| x.as_str()) {
                cfg.v2_guard_residual_gas = rg.to_string();
            }
            if let Some(me) = obj.get("min_effective_excess_bps").and_then(|x| x.as_f64()) {
                cfg.min_effective_excess_bps = me;
            }
            if let Some(aa) = obj.get("allow_algebra").and_then(|x| x.as_bool()) {
                cfg.allow_algebra = aa;
            }
            if let Some(hv4) = obj.get("allow_hooked_v4").and_then(|x| x.as_bool()) {
                cfg.allow_hooked_v4 = hv4;
            }
            if let Some(ap) = obj.get("algebra_pools").and_then(|x| x.as_array()) {
                for p in ap {
                    if let Some(ps) = p.as_str() {
                        cfg.algebra_pools.insert(ps.to_lowercase());
                    }
                }
            }
            if let Some(dp) = obj.get("deny_pools").and_then(|x| x.as_array()) {
                for p in dp {
                    if let Some(ps) = p.as_str() {
                        cfg.deny_pools.insert(ps.to_lowercase());
                    }
                }
            }
            if let Some(caps) = obj.get("max_amount_in_by_asset").and_then(|x| x.as_object()) {
                for (k, val) in caps {
                    if let Some(u) = val.as_u64() {
                        cfg.max_amount_in_by_asset.insert(k.to_lowercase(), u as u128);
                    }
                }
            }
            if let Some(qt) = obj.get("quote_tokens").and_then(|x| x.as_object()) {
                for (k, val) in qt {
                    if let Some(d) = val.as_u64() {
                        cfg.quote_tokens.insert(k.to_lowercase(), d as u8);
                    }
                }
            }
            if let Some(af) = obj.get("v2_guard_adverse_frac").and_then(|x| x.as_f64()) {
                cfg.v2_guard_adverse_frac = af;
            }
            if let Some(fb) = obj.get("v2_guard_favorable_bps").and_then(|x| x.as_f64()) {
                cfg.v2_guard_favorable_bps = fb;
            }
            if let Some(me) = obj.get("v2_guard_band_max_excess_bps").and_then(|x| x.as_f64()) {
                cfg.v2_guard_band_max_excess_bps = me;
            }
            if let Some(rbtc) = obj.get("require_base_tax_clear").and_then(|x| x.as_bool()) {
                cfg.require_base_tax_clear = rbtc;
            }
        }
        cfg
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct LegInfo {
    pub kind: String, // "v2", "v3", "v4", "unknown"
    pub pool: String,
    pub pool_id: String,
    pub hooks: String,
    pub tokens: Vec<String>,
    pub fee: u32,
    pub detail: String,
}

#[derive(Debug, Clone, PartialEq)]
pub struct LivePlanOutput {
    pub plan_dto: PlanDto,
    pub guards_dto: Vec<GuardDto>,
    pub calldata_hex: String,
    pub sim_calldata_hex: String,
    pub min_profit_raw: u128,
    pub residual_bps: f64,
    pub v2_guard_band_fallback_exact: bool,
    pub v2_guard_band_fallback_large_excess: bool,
}
