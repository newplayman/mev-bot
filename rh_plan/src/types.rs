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
            if let Some(v) = obj.get("gas_limit_est").and_then(|x| x.as_u64()) {
                cfg.gas_limit_est = v;
            }
            if let Some(v) = obj.get("gas_buffer").and_then(|x| x.as_f64()) {
                cfg.gas_buffer = v;
            }
            if let Some(v) = obj.get("target_net_usd").and_then(|x| x.as_f64()) {
                cfg.target_net_usd = v;
            }
            if let Some(v) = obj.get("slack_blocks").and_then(|x| x.as_u64()) {
                cfg.slack_blocks = v;
            }
            if let Some(v) = obj.get("slack_seconds").and_then(|x| x.as_u64()) {
                cfg.slack_seconds = v;
            }
        }
        cfg
    }

    /// Keys `from_json` / `from_json_strict` actually apply.
    pub const IMPLEMENTED_KEYS: &'static [&'static str] = &[
        "executor_version",
        "v2_guard_band",
        "v2_guard_residual_cap",
        "v2_guard_residual_gas",
        "min_effective_excess_bps",
        "allow_algebra",
        "allow_hooked_v4",
        "algebra_pools",
        "deny_pools",
        "max_amount_in_by_asset",
        "quote_tokens",
        "v2_guard_adverse_frac",
        "v2_guard_favorable_bps",
        "v2_guard_band_max_excess_bps",
        "require_base_tax_clear",
        "gas_limit_est",
        "gas_buffer",
        "target_net_usd",
        "slack_blocks",
        "slack_seconds",
    ];

    /// Python `LivePlanConfig` fields that exist in 8eef5af but are NOT implemented by this crate. Supplying one
    /// is an error: silently ignoring it would run with different behaviour than the operator configured.
    pub const UNIMPLEMENTED_KEYS: &'static [&'static str] = &[
        "allowed_v4_hooks",
        "effective_fee_hurdle",
        "tax_cache",
        "tax_ttl_seconds",
        "tax_tolerance_bps",
        "allow_modeled_hook_dynfee",
        "v4_hook_models",
        "v4_hook_model_registry",
    ];

    /// Keys with NO default: the operator must state them (Python defaults `v1` / `exact` / `off` / `double`
    /// differ from the values a Rust default would silently pick, and a missing cap refuses in Python).
    pub const REQUIRED_KEYS: &'static [&'static str] = &[
        "executor_version",
        "v2_guard_band",
        "v2_guard_residual_cap",
        "v2_guard_residual_gas",
        "max_amount_in_by_asset",
    ];

    /// Strict production loader (N3 / N4). Differences from the lenient `from_json`:
    ///  * the JSON must be an object; unknown keys and unimplemented keys are errors;
    ///  * REQUIRED_KEYS must be present; `max_amount_in_by_asset` must be a non-empty map of POSITIVE caps
    ///    (JSON integer or decimal string; a value that does not fit is an error, never dropped);
    ///  * `quote_tokens` defaults to Python's `{WETH:18, USDG:6}` (no USDT) and may only be overridden with integers;
    ///  * every typed value is type-checked (no silent fallback) and range-checked like Python `__post_init__`.
    pub fn from_json_strict(v: &serde_json::Value) -> Result<Self, String> {
        let obj = v.as_object().ok_or_else(|| "plan config must be a JSON object".to_string())?;
        for k in obj.keys() {
            if Self::UNIMPLEMENTED_KEYS.contains(&k.as_str()) {
                return Err(format!("plan config key '{}' is not implemented by rh_plan (refusing to ignore it silently)", k));
            }
            if !Self::IMPLEMENTED_KEYS.contains(&k.as_str()) {
                return Err(format!("plan config: unknown key '{}'", k));
            }
        }
        for k in Self::REQUIRED_KEYS {
            if !obj.contains_key(*k) {
                return Err(format!("plan config: required key '{}' is missing (no default)", k));
            }
        }
        let get_str = |k: &str| -> Result<Option<String>, String> {
            match obj.get(k) {
                None => Ok(None),
                Some(x) => x.as_str().map(|s| Some(s.to_string())).ok_or_else(|| format!("plan config '{}' must be a string", k)),
            }
        };
        let get_f64 = |k: &str| -> Result<Option<f64>, String> {
            match obj.get(k) {
                None => Ok(None),
                Some(x) => match x.as_f64() {
                    Some(f) if f.is_finite() && !x.is_boolean() => Ok(Some(f)),
                    _ => Err(format!("plan config '{}' must be a finite number", k)),
                },
            }
        };
        let get_u64 = |k: &str| -> Result<Option<u64>, String> {
            match obj.get(k) {
                None => Ok(None),
                Some(x) => x.as_u64().map(Some).ok_or_else(|| format!("plan config '{}' must be a non-negative integer", k)),
            }
        };
        let get_bool = |k: &str| -> Result<Option<bool>, String> {
            match obj.get(k) {
                None => Ok(None),
                Some(x) => x.as_bool().map(Some).ok_or_else(|| format!("plan config '{}' must be a boolean", k)),
            }
        };
        let get_addr_list = |k: &str| -> Result<Option<HashSet<String>>, String> {
            match obj.get(k) {
                None => Ok(None),
                Some(x) => {
                    let arr = x.as_array().ok_or_else(|| format!("plan config '{}' must be an array of strings", k))?;
                    let mut out = HashSet::new();
                    for e in arr {
                        out.insert(
                            e.as_str()
                                .ok_or_else(|| format!("plan config '{}' must be an array of strings", k))?
                                .to_lowercase(),
                        );
                    }
                    Ok(Some(out))
                }
            }
        };

        let mut cfg = Self::default();
        // Python defaults (live_plan.py default_token_decimals): WETH and USDG only; NO caps.
        cfg.quote_tokens.clear();
        cfg.quote_tokens.insert(WETH_ADDR.to_lowercase(), 18);
        cfg.quote_tokens.insert("0x5fc5360d0400a0fd4f2af552add042d716f1d168".to_string(), 6);
        cfg.max_amount_in_by_asset.clear();
        cfg.min_effective_excess_bps = 0.0;
        cfg.require_base_tax_clear = true;

        cfg.executor_version = get_str("executor_version")?.unwrap_or_default();
        cfg.v2_guard_band = get_str("v2_guard_band")?.unwrap_or_default();
        cfg.v2_guard_residual_cap = get_str("v2_guard_residual_cap")?.unwrap_or_default();
        cfg.v2_guard_residual_gas = get_str("v2_guard_residual_gas")?.unwrap_or_default();
        if !matches!(cfg.executor_version.as_str(), "v1" | "v2") {
            return Err(format!("executor_version must be 'v1' or 'v2', got '{}'", cfg.executor_version));
        }
        if !matches!(cfg.v2_guard_band.as_str(), "exact" | "profit_band") {
            return Err(format!("v2_guard_band must be 'exact' or 'profit_band', got '{}'", cfg.v2_guard_band));
        }
        if !matches!(cfg.v2_guard_residual_cap.as_str(), "off" | "on") {
            return Err(format!("v2_guard_residual_cap must be 'off' or 'on', got '{}'", cfg.v2_guard_residual_cap));
        }
        if !matches!(cfg.v2_guard_residual_gas.as_str(), "double" | "once") {
            return Err(format!("v2_guard_residual_gas must be 'double' or 'once', got '{}'", cfg.v2_guard_residual_gas));
        }

        if let Some(f) = get_f64("min_effective_excess_bps")? {
            if f < 0.0 {
                return Err(format!("min_effective_excess_bps must be >= 0.0, got {}", f));
            }
            cfg.min_effective_excess_bps = f;
        }
        if let Some(f) = get_f64("v2_guard_adverse_frac")? {
            if !(f > 0.0 && f <= 0.5) {
                return Err(format!("v2_guard_adverse_frac must be in (0, 0.5], got {}", f));
            }
            cfg.v2_guard_adverse_frac = f;
        }
        if let Some(f) = get_f64("v2_guard_favorable_bps")? {
            if !(f > 0.0 && f <= 2000.0) {
                return Err(format!("v2_guard_favorable_bps must be in (0, 2000], got {}", f));
            }
            cfg.v2_guard_favorable_bps = f;
        }
        if let Some(f) = get_f64("v2_guard_band_max_excess_bps")? {
            if !(f > 0.0 && f <= 2000.0) {
                return Err(format!("v2_guard_band_max_excess_bps must be in (0, 2000], got {}", f));
            }
            cfg.v2_guard_band_max_excess_bps = f;
        }
        if let Some(b) = get_bool("allow_algebra")? {
            cfg.allow_algebra = b;
        }
        if let Some(b) = get_bool("allow_hooked_v4")? {
            cfg.allow_hooked_v4 = b;
        }
        if let Some(b) = get_bool("require_base_tax_clear")? {
            // Python: "Analysis-only escape hatch ... NEVER set it in a live config."
            if !b {
                return Err("require_base_tax_clear=false is an analysis-only escape hatch and is refused in a production config".to_string());
            }
        }
        if let Some(set) = get_addr_list("algebra_pools")? {
            cfg.algebra_pools = set;
        }
        if let Some(set) = get_addr_list("deny_pools")? {
            cfg.deny_pools = set;
        }
        if let Some(n) = get_u64("gas_limit_est")? {
            if n == 0 {
                return Err("gas_limit_est must be > 0".to_string());
            }
            cfg.gas_limit_est = n;
        }
        if let Some(f) = get_f64("gas_buffer")? {
            if f < 1.0 {
                return Err(format!("gas_buffer must be >= 1.0, got {}", f));
            }
            cfg.gas_buffer = f;
        }
        if let Some(f) = get_f64("target_net_usd")? {
            if f < 0.0 {
                return Err(format!("target_net_usd must be >= 0, got {}", f));
            }
            cfg.target_net_usd = f;
        }
        if let Some(n) = get_u64("slack_blocks")? {
            cfg.slack_blocks = n;
        }
        if let Some(n) = get_u64("slack_seconds")? {
            cfg.slack_seconds = n;
        }

        if let Some(qt) = obj.get("quote_tokens") {
            let m = qt.as_object().ok_or_else(|| "quote_tokens must be an object {address: decimals}".to_string())?;
            if m.is_empty() {
                return Err("quote_tokens must not be empty".to_string());
            }
            cfg.quote_tokens.clear();
            for (k, val) in m {
                let d = val
                    .as_u64()
                    .filter(|d| *d <= 36)
                    .ok_or_else(|| format!("quote_tokens['{}'] must be an integer decimals in 0..=36", k))?;
                cfg.quote_tokens.insert(k.to_lowercase(), d as u8);
            }
        }
        let caps = obj
            .get("max_amount_in_by_asset")
            .and_then(|x| x.as_object())
            .ok_or_else(|| "max_amount_in_by_asset must be an object {address: cap}".to_string())?;
        if caps.is_empty() {
            return Err("max_amount_in_by_asset must not be empty (a quote token without a cap is refused)".to_string());
        }
        for (k, val) in caps {
            let cap: u128 = match val {
                serde_json::Value::Number(n) => n
                    .as_u64()
                    .map(|u| u as u128)
                    .ok_or_else(|| format!("max_amount_in_by_asset['{}'] is not a non-negative integer that fits u64 (use a decimal string)", k))?,
                serde_json::Value::String(st) => st
                    .parse::<u128>()
                    .map_err(|_| format!("max_amount_in_by_asset['{}'] is not a decimal u128 string", k))?,
                _ => return Err(format!("max_amount_in_by_asset['{}'] must be an integer or decimal string", k)),
            };
            if cap == 0 {
                return Err(format!("max_amount_in_by_asset['{}'] must be > 0", k));
            }
            cfg.max_amount_in_by_asset.insert(k.to_lowercase(), cap);
        }
        Ok(cfg)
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
