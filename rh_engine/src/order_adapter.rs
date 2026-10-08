//! Adapts a Pipeline `ShadowOrder` JSON (oracle-comparison form: hex-float strings) into the `SubmitInput`
//! of the send chain, following the live Python at 8eef5af (`tools/live/live_runner.py` `_process_order` /
//! `_fast_tail` / `_submit`, `tools/live/engine.py`). Every divergence is listed in the R5 mapping table of
//! the final report and marked `DIVERGENCE(Dn)` below.
//!
//! Python order of operations (fast path, which is what the Rust hot path replaces):
//!  1. dedupe by order id, freshness (`detected_at_utc`), eth_usd present / drift, quote block known,
//!  2. plan from `max(N, head)` at `int(now)`, gas price from the 2 s cache,
//!  3. `max_fee = max(1, ceil(gas_price * max_fee_multiplier))`,
//!     `gas_limit = max(1, ceil((gas_limit_est + extra_gas) * gas_limit_multiplier))` (fixed, nothing estimated),
//!  4. window margins `maxBlockNumber - head >= 15` and `deadline - now >= 1.5 s`,
//!  5. submit with `min_profit_floor = plan.min_profit_raw`, `max_priority_fee_per_gas = 0`.

use crate::pool_whitelist::PoolWhitelist;
use rh_plan::{build_live_plan, LivePlanConfig, PlanRejectCode};
use rh_submit::SubmitInput;
use serde_json::{json, Map, Value};
use sha2::{Digest, Sha256};

/// Python `tools/live/governor.py:105`: `WETH_ADDR = "0x0bd7d308f8e1639fab988df18a8011f41eacad73"`.
pub const WETH_ADDRESS: &str = "0x0bd7d308f8e1639fab988df18a8011f41eacad73";
/// Python `live_runner.py` `STABLE_USD = 1.0`.
pub const STABLE_USD: f64 = 1.0;

#[derive(Debug, Clone)]
pub struct OrderAdapterConfig {
    /// `DEFAULT_MAX_FEE_MULTIPLIER = 2.0`
    pub max_fee_multiplier: f64,
    /// `DEFAULT_GAS_LIMIT_MULTIPLIER = 1.3`
    pub gas_limit_multiplier: f64,
    /// `MIN_BLOCK_MARGIN = 15`
    pub min_block_margin: u64,
    /// `MIN_DEADLINE_MARGIN_S = 1.5`
    pub min_deadline_margin_s: f64,
    /// `DEFAULT_MAX_ORDER_AGE_MS = 1500`
    pub max_order_age_ms: f64,
    /// Startup ETH/USD for the drift guard (`eth_usd_start`); `None` disables the guard (DIVERGENCE D7).
    pub eth_usd_start: Option<f64>,
    /// `DEFAULT_ETH_USD_DRIFT_MAX = 0.2`
    pub eth_usd_drift_max: f64,
    /// Session id used in the order id (Python: `order["run_id"]`).
    pub run_id: String,
}

impl Default for OrderAdapterConfig {
    fn default() -> Self {
        Self {
            max_fee_multiplier: 2.0,
            gas_limit_multiplier: 1.3,
            min_block_margin: 15,
            min_deadline_margin_s: 1.5,
            max_order_age_ms: 1500.0,
            eth_usd_start: None,
            eth_usd_drift_max: 0.2,
            run_id: "rhengine".to_string(),
        }
    }
}

/// A refusal before the submit chain. `code` mirrors the Python journal outcome names where one exists.
#[derive(Debug, Clone, PartialEq)]
pub struct AdapterRefusal {
    pub code: &'static str,
    pub detail: String,

    pub plan_obs: Option<Box<PlanRefusalObservation>>,

}

#[derive(Debug, Clone, Copy, PartialEq)]
pub struct PlanRefusalObservation {
    pub reject_code_id: u8,
    pub expected_net_usd: Option<f64>,
    pub min_profit_raw: Option<u128>,
    pub gas_cost_usd: Option<f64>,
    pub excess_bps: Option<f64>,
    pub missing_reason_id: u8,
}

impl std::fmt::Display for AdapterRefusal {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        write!(f, "{}: {}", self.code, self.detail)
    }
}

fn refuse<T>(code: &'static str, detail: impl Into<String>) -> Result<T, AdapterRefusal> {
    Err(AdapterRefusal {
        code,
        detail: detail.into(),
        plan_obs: None,
    })
}

fn refusal_with_observation(code: &'static str, detail: impl Into<String>, plan_obs: PlanRefusalObservation) -> AdapterRefusal {

    AdapterRefusal { code, detail: detail.into(), plan_obs: Some(Box::new(plan_obs)) }

}

fn plan_code_id(code: &PlanRejectCode) -> u8 {
    crate::diag_writer::plan_reject_code_to_id(code)
}

fn plan_observation(order: &Value, inp: &AdapterInput<'_>, cfg: &LivePlanConfig, code: PlanRejectCode) -> PlanRefusalObservation {
    // Callers pass the already normalized order; reuse it to avoid a second clone on refusal paths.
    let normalized = order;
    let expected_net_usd = normalized.get("est_net_profit_usd")
        .or_else(|| normalized.get("expected_net_profit_usd"))
        .and_then(Value::as_f64).filter(|v| v.is_finite());
    let excess_bps = normalized.get("excess_bps").and_then(Value::as_f64).filter(|v| v.is_finite());
    let quote = normalized.get("arb_plan").and_then(|v| v.get("tokenQuote")).and_then(Value::as_str)
        .map(str::to_ascii_lowercase);
    let decimals = quote.as_ref().and_then(|q| cfg.quote_tokens.get(q)).copied();
    let eth_usd = normalized.get("eth_price_usd_used").and_then(Value::as_f64).filter(|v| v.is_finite() && *v > 0.0);
    let quote_usd = quote.as_deref().map(|q| if q == WETH_ADDRESS { eth_usd.unwrap_or(0.0) } else { STABLE_USD });
    // Include only configured hook extra gas. The planner uses the unmultiplied estimate.
    let mut extra_gas = 0u64;
    if let Some(plan) = normalized.get("arb_plan") {
        for key in ["legA", "legB"] {
            if let Some(leg) = plan.get(key).and_then(Value::as_str).and_then(|s| hex::decode(s.strip_prefix("0x").unwrap_or(s)).ok()) {
                let info = rh_plan::leg::classify_leg(&leg);
                if info.kind == "v4" && info.hooks != "0x0000000000000000000000000000000000000000" && !cfg.allow_hooked_v4 {
                    if let Some(g) = cfg.allowed_v4_hooks.get(&info.hooks.to_ascii_lowercase()) {
                        extra_gas = extra_gas.saturating_add(g.extra_gas);
                    }
                }
            }
        }
    }
    let gas_limit = cfg.gas_limit_est.checked_add(extra_gas);
    let computed = match (decimals, eth_usd, quote_usd, gas_limit, i64::try_from(inp.gas_price_wei).ok()) {
        (Some(d), Some(eth), Some(q), Some(gl), Some(gp)) if q > 0.0 && gp > 0 && gl > 0 => {
            let tax_cost = normalized.get("tax_cost_usd").and_then(Value::as_f64).unwrap_or(0.0);
            rh_plan::math::compute_gross_min_profit(gl, gp as u128, eth, cfg.gas_buffer, tax_cost, cfg.target_net_usd, q, d).ok()
        }
        _ => None,
    };
    let (min_profit_raw, gas_cost_usd) = computed.map(|(m, g)| (Some(m), Some(g))).unwrap_or((None, None));
    let missing_reason_id = if min_profit_raw.is_none() || gas_cost_usd.is_none() { 3 } else if expected_net_usd.is_none() || excess_bps.is_none() { 4 } else { 0 };
    PlanRefusalObservation { reject_code_id: plan_code_id(&code), expected_net_usd, min_profit_raw, gas_cost_usd, excess_bps, missing_reason_id }
}

pub struct AdapterInput<'a> {
    /// The Pipeline order (`ReplaySignal.order`).
    pub order: &'a Value,
    /// Wall time (unix seconds) at which the triggering log was received = Python `detected_at_utc`.
    pub detected_at_utc: f64,
    /// Wall time now (unix seconds).
    pub now_wall: f64,
    /// Highest head seen (node log blocks / heads). Python `_max_head`.
    pub head: u64,
    /// Cached `eth_gasPrice` (wei), already checked for freshness by the caller.
    pub gas_price_wei: u128,
    /// Local nonce.
    pub nonce: u64,
    pub canonical_epoch: Option<u64>,
    pub canonical_block_hash: Option<String>,
    pub lane: Option<String>,
}

fn looks_like_hex_float(s: &str) -> bool {
    let t = s.strip_prefix('-').unwrap_or(s);
    t.starts_with("0x") && t.contains(['p', 'P'])
}

/// Converts the Pipeline's oracle-form order (floats as Python `float.hex()` strings, big ints as
/// "js-safe" strings) into the numeric form Python orders carry (`json.dumps` floats / ints) that
/// `rh_plan::build_live_plan` reads with `as_f64()` / `as_u64()`.
pub fn normalize_pipeline_order(order: &Value) -> Value {
    let Some(obj) = order.as_object() else {
        return order.clone();
    };
    let mut out = Map::with_capacity(obj.len());
    for (k, v) in obj {
        let nv = match v {
            Value::String(s) if looks_like_hex_float(s) => match rh_core::types::parse_hex_float(s) {
                Ok(f) if f.is_finite() => serde_json::Number::from_f64(f)
                    .map(Value::Number)
                    .unwrap_or_else(|| v.clone()),
                _ => v.clone(),
            },
            Value::String(s)
                if matches!(
                    k.as_str(),
                    "quote_raw_gross_profit_quote_units" | "flashloan_amount_wei" | "size_in_wei"
                ) && !s.is_empty()
                    && s.bytes().all(|b| b.is_ascii_digit()) =>
            {
                s.parse::<u64>().map(|n| json!(n)).unwrap_or_else(|_| v.clone())
            }
            _ => v.clone(),
        };
        out.insert(k.clone(), nv);
    }
    // arb_plan.amountIn may also arrive as a js-safe string.
    if let Some(Value::Object(plan)) = out.get_mut("arb_plan") {
        if let Some(Value::String(s)) = plan.get("amountIn").cloned() {
            if let Ok(n) = s.parse::<u64>() {
                plan.insert("amountIn".to_string(), json!(n));
            }
        }
    }
    Value::Object(out)
}

/// Python `quote_block_of`: `quote_block_number_used`, else `detected_at_block`, positive ints only.
pub fn extract_quote_block(order: &Value) -> Option<u64> {
    for key in ["quote_block_number_used", "detected_at_block"] {
        if let Some(n) = order.get(key).and_then(|v| v.as_u64()) {
            if n > 0 {
                return Some(n);
            }
        }
    }
    None
}

/// Python `order_id_for` (`tools/live/late_log_hook.py:47`): `lr-<run>-<idx>-<sha256(json.dumps([...]))[:10]>`.
pub fn order_id_for(order: &Value, run_id: &str, detected_at_utc: f64) -> String {
    let run: String = run_id
        .chars()
        .filter(|c| c.is_ascii_alphanumeric() || matches!(c, '_' | '.' | '-'))
        .take(30)
        .collect();
    let run = if run.is_empty() { "run".to_string() } else { run };
    let idx = order.get("signal_log_index").and_then(|v| v.as_u64());
    let js = |v: Option<&Value>| match v {
        Some(x) => serde_json::to_string(x).unwrap_or_else(|_| "null".into()),
        None => "null".into(),
    };
    let amount_in = order.get("arb_plan").and_then(|p| p.get("amountIn"));
    // json.dumps([run_id, idx, detected_at_utc, pool_cheap, pool_expensive, amountIn], sort_keys=True)
    let ident = format!(
        "[{}, {}, {}, {}, {}, {}]",
        serde_json::to_string(run_id).unwrap_or_default(),
        idx.map(|i| i.to_string()).unwrap_or_else(|| "null".into()),
        serde_json::to_string(&detected_at_utc).unwrap_or_else(|_| "null".into()),
        js(order.get("pool_cheap")),
        js(order.get("pool_expensive")),
        js(amount_in),
    );
    let digest = hex::encode(Sha256::digest(ident.as_bytes()));
    format!(
        "lr-{}-{}-{}",
        run,
        idx.map(|i| i.to_string()).unwrap_or_else(|| "x".into()),
        &digest[..10]
    )
}

/// Checks if an ArbExecutor leg hex string represents a Uniswap V4 leg with non-zero hooks.
fn has_hooked_v4_leg(leg_hex: &str) -> Option<String> {
    let clean = leg_hex.strip_prefix("0x").or_else(|| leg_hex.strip_prefix("0X")).unwrap_or(leg_hex);
    if let Ok(bytes) = hex::decode(clean) {
        let info = rh_plan::leg::classify_leg(&bytes);
        if info.kind == "v4" && !info.hooks.is_empty() {
            let h = info.hooks.to_ascii_lowercase();
            if h != "0x0000000000000000000000000000000000000000" {
                return Some(info.hooks);
            }
        }
    }
    None
}

/// Builds `guard_observed` exactly like the Python Pipeline v2 block, from the order's own local-state snapshot.
/// Meta-driven (venue_cheap / venue_expensive = the pool meta), NOT data-driven:
///   v2 -> kind 1 {reserve0, reserve1} (both required), v3 -> kind 2 {value=sqrt_price_x96}, v4 -> kind 3.
/// Any missing leg / missing field / unknown venue => `None` (fail closed, no partial observation).
pub fn derive_guard_observation(order: &Value) -> Option<Vec<Value>> {
    let mut collected = Vec::with_capacity(2);
    for (pool_key, state_key, venue_key) in [
        ("pool_cheap", "pool_state_cheap_pre_quote", "venue_cheap"),
        ("pool_expensive", "pool_state_expensive_pre_quote", "venue_expensive"),
    ] {
        let pool_addr = order.get(pool_key).and_then(|v| v.as_str())?;
        let st = order.get(state_key).and_then(|v| v.as_object())?;
        let venue = order.get(venue_key).and_then(|v| v.as_str())?;
        let non_null = |k: &str| st.get(k).filter(|v| !v.is_null()).cloned();
        let mut obs = serde_json::Map::new();
        obs.insert("pool".to_string(), json!(pool_addr));
        match venue {
            "v2" => {
                obs.insert("kind".to_string(), json!(1));
                obs.insert("reserve0".to_string(), non_null("reserve0")?);
                obs.insert("reserve1".to_string(), non_null("reserve1")?);
            }
            "v3" | "v4" => {
                obs.insert("kind".to_string(), json!(if venue == "v4" { 3 } else { 2 }));
                obs.insert("value".to_string(), non_null("sqrt_price_x96")?);
            }
            _ => return None,
        }
        obs.insert("block".to_string(), non_null("block_number")?);
        obs.insert("log_index".to_string(), non_null("log_index")?);
        collected.push(Value::Object(obs));
    }
    Some(collected)
}

/// Adapts a Pipeline shadow order to a `SubmitInput`. Never signs, never sends.
pub fn order_to_submit_input(
    inp: &AdapterInput<'_>,
    whitelist: Option<&PoolWhitelist>,
    cfg: &OrderAdapterConfig,
    plan_cfg: &LivePlanConfig,
    plan_cfg_json: &Value,
) -> Result<SubmitInput, AdapterRefusal> {
    let mut order = normalize_pipeline_order(inp.order);
    let Some(arb_plan) = order.get("arb_plan").cloned().filter(|p| p.is_object()) else {
        return Err(AdapterRefusal {
            code: "rejected_plan",
            detail: "order has no arb_plan".to_string(),

            plan_obs: Some(Box::new(plan_observation(&order, inp, plan_cfg, PlanRejectCode::PlanNoArbPlan))),

        });
    };

    // 1. freshness (live_runner.py `_process_order` step 1): fail closed on a missing/garbled timestamp.
    if !inp.detected_at_utc.is_finite() || inp.detected_at_utc <= 0.0 {
        return refuse("dropped_age_unknown", "detected_at_utc missing");
    }
    let age_ms = (inp.now_wall - inp.detected_at_utc) * 1000.0;
    if age_ms > cfg.max_order_age_ms {
        return refuse(
            "dropped_stale",
            format!("age_ms={:.1} > max_order_age_ms={}", age_ms, cfg.max_order_age_ms),
        );
    }

    // 2. eth_usd: must be a positive number on the order (Python `eth_price_missing`) and within drift of the start price.
    let eth_usd = match order.get("eth_price_usd_used").and_then(|v| v.as_f64()) {
        Some(e) if e.is_finite() && e > 0.0 => e,
        _ => return refuse("eth_price_missing", "eth_price_usd_used missing or not > 0"),
    };
    if let Some(start) = cfg.eth_usd_start {
        let drift = (eth_usd / start - 1.0).abs();
        if drift > cfg.eth_usd_drift_max {
            return refuse(
                "eth_price_drift",
                format!(
                    "drift={:.4} > {} (eth_usd={}, start={})",
                    drift, cfg.eth_usd_drift_max, eth_usd, start
                ),
            );
        }
    }

    // 3. quote block must be known (Python live mode: `quote_block_unknown`); head must have reached it.
    let Some(quote_block) = extract_quote_block(&order) else {
        return refuse("quote_block_unknown", "no quote_block_number_used / detected_at_block");
    };
    if inp.head < quote_block {
        // DIVERGENCE(D5): Python waits up to max_head_wait_ms (1500) for the head; the Rust hot path never waits.
        return refuse(
            "skipped_head_lag",
            format!("head {} < quote block {}", inp.head, quote_block),
        );
    }

    // 4. quote token usd (Python: WETH -> eth_usd else STABLE_USD)
    let token_quote = arb_plan
        .get("tokenQuote")
        .and_then(|v| v.as_str())
        .unwrap_or("")
        .to_lowercase();
    let quote_token_usd = if token_quote == WETH_ADDRESS { eth_usd } else { STABLE_USD };

    // 5. DIVERGENCE(D3): any order touching a hooked V4 pool is refused in the adapter (fail-closed).
    let leg_a = arb_plan.get("legA").and_then(|v| v.as_str()).unwrap_or("");
    let leg_b = arb_plan.get("legB").and_then(|v| v.as_str()).unwrap_or("");
    if let Some(hooks) = has_hooked_v4_leg(leg_a) {
        return refuse(
            "hooked_v4_pool",
            format!("order legA touches hooked V4 pool (hooks: {})", hooks),
        );
    }
    if let Some(hooks) = has_hooked_v4_leg(leg_b) {
        return refuse(
            "hooked_v4_pool",
            format!("order legB touches hooked V4 pool (hooks: {})", hooks),
        );
    }
    for pool_key in ["pool_cheap_hooks", "pool_expensive_hooks"] {
        if let Some(h) = order.get(pool_key).and_then(|v| v.as_str()) {
            let h_clean = h.to_ascii_lowercase();
            if !h_clean.is_empty() && h_clean != "0x0000000000000000000000000000000000000000" {
                return refuse(
                    "hooked_v4_pool",
                    format!("order {} indicates hooked V4 pool: {}", pool_key, h),
                );
            }
        }
    }

    // 6. pool whitelist (Python applies it in ExecutorSigner._assert_plan -> SignRefused with these exact strings)
    if let Some(wl) = whitelist {
        if let Err(reason) = wl.check_legs(leg_a, leg_b) {
            return refuse("sign_refused", reason);
        }
    }

    // 6. fees. Python: max_fee = max(1, ceil(gas_price * mult)); gas_limit = max(1, ceil(gas_limit_est * mult)); priority = 0
    if inp.gas_price_wei == 0 {
        return refuse("gas_price_unavailable", "gas price is 0");
    }

    // 6b. tokenBase transfer-tax gate (Python: require_base_tax_clear=True)
    if plan_cfg.require_base_tax_clear {
        let tax_status = order
            .get("tax_status")
            .and_then(|v| v.as_str())
            .unwrap_or("UNKNOWN")
            .to_uppercase();

        match tax_status.as_str() {
            "KNOWN" => match rh_plan::tax::classify_base_tax(Some(&tax_status), &order) {
                rh_plan::tax::BaseTaxVerdict::Clear => {}
                rh_plan::tax::BaseTaxVerdict::Unknown => return Err(refusal_with_observation("PLAN_TAX_UNKNOWN", "tokenBase transfer tax is unknown (missing or invalid leg deficit)", plan_observation(&order, inp, plan_cfg, PlanRejectCode::PlanTaxUnknown))),
                rh_plan::tax::BaseTaxVerdict::Stale => return Err(refusal_with_observation("PLAN_TAX_STALE", "tokenBase transfer tax entry is stale", plan_observation(&order, inp, plan_cfg, PlanRejectCode::PlanTaxStale))),
                rh_plan::tax::BaseTaxVerdict::Nonzero => return Err(refusal_with_observation("PLAN_TAX_NONZERO", "tokenBase transfer tax is non-zero", plan_observation(&order, inp, plan_cfg, PlanRejectCode::PlanTaxNonzero))),
            },
            "STALE" => {
                return Err(refusal_with_observation("PLAN_TAX_STALE", "tokenBase transfer tax entry is stale", plan_observation(&order, inp, plan_cfg, PlanRejectCode::PlanTaxStale)));
            }
            "NONZERO" => {
                return Err(refusal_with_observation("PLAN_TAX_NONZERO", "tokenBase transfer tax is non-zero", plan_observation(&order, inp, plan_cfg, PlanRejectCode::PlanTaxNonzero)));
            }
            _ => {
                return Err(refusal_with_observation("PLAN_TAX_UNKNOWN", format!("tokenBase transfer tax is unknown (tax_status={})", tax_status), plan_observation(&order, inp, plan_cfg, PlanRejectCode::PlanTaxUnknown)));
            }
        }
    }

    let max_fee_per_gas = std::cmp::max(
        1u128,
        ((inp.gas_price_wei as f64) * cfg.max_fee_multiplier).ceil() as u128,
    );
    let gas_limit = std::cmp::max(
        1u64,
        ((plan_cfg.gas_limit_est as f64) * cfg.gas_limit_multiplier).ceil() as u64,
    );

    // 7. identity: Python derives the id from the order; Pipeline orders carry none.
    let order_id = order_id_for(&order, &cfg.run_id, inp.detected_at_utc);
    if let Some(obj) = order.as_object_mut() {
        obj.insert("order_id".to_string(), json!(order_id));
        obj.insert("detected_at_utc".to_string(), json!(inp.detected_at_utc));
        // `SubmitInput::quote_block()` and the Gate read `quote_block`.
        obj.insert("quote_block".to_string(), json!(quote_block));
    }

    // 7b. N2 guard observation (Python `Pipeline` v2 block, tools/shadow/pipeline.py:6624-6707 @8eef5af):
    // observed from the LOCAL window state (`self.store.states[pool]`), zero RPC. In the Rust Pipeline the same
    // state is serialized into `pool_state_{cheap,expensive}_pre_quote` (rh_replay replay.rs `serialize_pool_state(st_c)`).
    if order.get("guard_observed").and_then(|v| v.as_array()).is_none_or(|a| a.is_empty()) {
        if let Some(collected) = derive_guard_observation(&order) {
            if let Some(obj) = order.as_object_mut() {
                obj.insert("guard_observed".to_string(), Value::Array(collected));
                if obj.get("guard_status").is_none() {
                    obj.insert("guard_status".to_string(), json!("OK"));
                }
            }
        }
        // else: fail closed. No observation => rh_plan refuses V2_GUARD_UNAVAILABLE (Python: obs_ok False).
    }

    // 8. plan from max(N, head) at int(now) -> window margins + min_profit_floor (Python `_build_plan` + `_fast_tail`)
    let l2_head_block = std::cmp::max(quote_block, inp.head);
    let now_int = inp.now_wall as i64;
    let plan_out = build_live_plan(
        &order,
        l2_head_block as i64,
        now_int,
        inp.gas_price_wei as i64,
        eth_usd,
        quote_token_usd,
        plan_cfg,
        // D2: plan prices minProfit with the UN-multiplied estimate (plan_cfg.gas_limit_est, matching Python live_plan.py:358);
        // the x1.3 signed gas_limit is only used in the signed tx, not in rh_plan.
        Some(plan_cfg.gas_limit_est),
    )
    .map_err(|e| AdapterRefusal {
        code: match e.code {
            rh_plan::PlanRejectCode::PlanTaxUnknown => "PLAN_TAX_UNKNOWN",
            rh_plan::PlanRejectCode::PlanTaxStale => "PLAN_TAX_STALE",
            rh_plan::PlanRejectCode::PlanTaxNonzero => "PLAN_TAX_NONZERO",
            _ => "rejected_plan",
        },
        detail: format!("{} {}", e.code, e.detail),

        plan_obs: Some(Box::new(plan_observation(&order, inp, plan_cfg, e.code))),

    })?;
    let max_block = plan_out.plan_dto.max_block_number.to::<u64>();
    let deadline = plan_out.plan_dto.deadline.to::<u64>();
    let block_margin = max_block as i64 - l2_head_block as i64;
    let deadline_margin = deadline as f64 - inp.now_wall;
    if block_margin < cfg.min_block_margin as i64 || deadline_margin < cfg.min_deadline_margin_s {
        return refuse(
            "skipped_window_margin",
            format!(
                "block_margin={} (min {}) deadline_margin_s={:.3} (min {})",
                block_margin, cfg.min_block_margin, deadline_margin, cfg.min_deadline_margin_s
            ),
        );
    }

    Ok(SubmitInput {
        order,
        l2_head_block,
        now_unix: inp.now_wall,
        gas_price_wei: inp.gas_price_wei,
        eth_usd,
        quote_token_usd,
        gas_limit,
        // D2: plan prices minProfit with the UN-multiplied estimate (plan_cfg.gas_limit_est);
        // the x1.3 signed gas_limit is only used in the signed tx, not in rh_plan.
        plan_gas_limit_est: plan_cfg.gas_limit_est,
        nonce: inp.nonce,
        max_fee_per_gas,
        max_priority_fee_per_gas: 0,
        config: plan_cfg_json.clone(),
        // Python: `min_profit_floor=pr.min_profit_raw` (live_runner.py `_submit`).
        min_profit_floor: Some(plan_out.min_profit_raw),
        canonical_epoch: inp.canonical_epoch,
        canonical_block_hash: inp.canonical_block_hash.clone(),
        candidate_lane: inp.lane.clone(),
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    fn hexf(f: f64) -> String {
        rh_replay::types::format_hex_float(f)
    }

    /// The golden (Python-form) order, re-shaped like the Pipeline emits it: floats as `float.hex()` strings,
    /// big ints as decimal strings, plus the Pipeline-only fields (`eth_price_usd_used`, `quote_block_number_used`...).
    fn pipeline_order() -> Value {
        let path = std::path::Path::new(env!("CARGO_MANIFEST_DIR"))
            .parent()
            .unwrap()
            .join("tools/live/golden/p2_golden_15dbb6e.jsonl");
        let text = std::fs::read_to_string(path).expect("golden file");
        let rec: Value = text
            .lines()
            .filter(|l| !l.trim().is_empty())
            .map(|l| serde_json::from_str::<Value>(l).unwrap())
            .find(|r| r["expected"] == "ok")
            .expect("ok record");
        let mut o = rec["inputs"]["order"].clone();
        let m = o.as_object_mut().unwrap();
        if let Some(Value::Number(n)) = m.get("excess_bps").cloned() {
            m.insert("excess_bps".into(), json!(hexf(n.as_f64().unwrap())));
        }
        if let Some(Value::Number(n)) = m.get("quote_raw_gross_profit_quote_units").cloned() {
            m.insert("quote_raw_gross_profit_quote_units".into(), json!(n.to_string()));
        }
        m.insert("eth_price_usd_used".into(), json!(hexf(2705.0)));
        m.insert("quote_block_number_used".into(), json!(80_507_000u64));
        m.insert("detected_at_block".into(), json!(80_507_000u64));
        m.insert("pool_cheap".into(), json!("0x1111111111111111111111111111111111111111"));
        m.insert("pool_expensive".into(), json!("0x2222222222222222222222222222222222222222"));
        m.insert("signal_log_index".into(), json!(7));
        m.insert("tax_status".into(), json!("KNOWN"));
        m.insert("tax_cost_usd".into(), json!(hexf(0.0)));
        m.insert("tax_deficit_bps_cheap".into(), json!(0.0));
        m.insert("tax_deficit_bps_expensive".into(), json!(0.0));
        o
    }

    #[test]
    fn test_normalize_converts_hex_floats_and_js_safe_ints() {
        let n = normalize_pipeline_order(&pipeline_order());
        assert_eq!(n["eth_price_usd_used"].as_f64(), Some(2705.0));
        assert!(n["excess_bps"].is_number(), "hex-float excess_bps must become a JSON number");
        assert!(n["quote_raw_gross_profit_quote_units"].is_u64());
    }

    #[test]
    fn test_order_id_is_ledger_safe_and_deterministic() {
        let o = pipeline_order();
        let a = order_id_for(&o, "sess-1", 1791174746.25);
        let b = order_id_for(&o, "sess-1", 1791174746.25);
        let c = order_id_for(&o, "sess-1", 1791174746.5);
        assert_eq!(a, b);
        assert_ne!(a, c);
        assert!(a.starts_with("lr-sess-1-7-"), "{a}");
        assert!(a.len() <= 80 && a.chars().all(|ch| ch.is_ascii_alphanumeric() || "_.:-".contains(ch)));
    }

    fn base_input(order: &Value) -> AdapterInput<'_> {
        AdapterInput {
            order,
            detected_at_utc: 1_791_174_746.0,
            now_wall: 1_791_174_746.2,
            head: 80_507_010,
            gas_price_wei: 20_126_000,
            nonce: 3,
            canonical_epoch: None,
            canonical_block_hash: None,
            lane: None,
        }
    }

    fn plan_cfg_json() -> Value {
        json!({
            "executor_version": "v2",
            "min_effective_excess_bps": 3.0,
            "v2_guard_band": "profit_band",
            "v2_guard_residual_cap": "on",
            "v2_guard_residual_gas": "once",
            "max_amount_in_by_asset": {
                "0x0bd7d308f8e1639fab988df18a8011f41eacad73": "10000000000000000000",
                "0x38b2d137f8646b2b48981442c5b967d8f4bc9243": "500000000",
                "0x5fc5360d0400a0fd4f2af552add042d716f1d168": "500000000"
            },
            "quote_tokens": {
                "0x0bd7d308f8e1639fab988df18a8011f41eacad73": 18,
                "0x38b2d137f8646b2b48981442c5b967d8f4bc9243": 6,
                "0x5fc5360d0400a0fd4f2af552add042d716f1d168": 6
            }
        })
    }

    fn plan_cfg() -> LivePlanConfig {
        LivePlanConfig::from_json_strict(&plan_cfg_json()).unwrap()
    }

    #[test]
    fn test_mapping_fields() {
        let o = pipeline_order();
        let inp = base_input(&o);
        let s = order_to_submit_input(&inp, None, &OrderAdapterConfig::default(), &plan_cfg(), &plan_cfg_json())
            .unwrap_or_else(|e| panic!("golden-derived pipeline order must map: {e}"));
        assert_eq!(s.l2_head_block, 80_507_010);
        assert_eq!(s.quote_token_usd, 1.0); // tokenQuote is the stable, not WETH
        assert_eq!(s.eth_usd, 2705.0);
        assert_eq!(s.max_fee_per_gas, 40_252_000); // ceil(20_126_000 * 2.0)
        assert_eq!(s.gas_limit, 910_000); // ceil(700_000 * 1.3)
        assert_eq!(s.max_priority_fee_per_gas, 0);
        assert_eq!(s.nonce, 3);
        assert_eq!(s.order["quote_block"].as_u64(), Some(80_507_000));
        assert!(s.order["order_id"].as_str().unwrap().starts_with("lr-rhengine-7-"));
        assert!(s.min_profit_floor.unwrap() > 0);
    }

    #[test]
    fn min_profit_uses_unmultiplied_estimate_while_submit_gas_is_multiplied() {
        let o = pipeline_order();
        let input = base_input(&o);
        let plan_config = plan_cfg();
        let config = OrderAdapterConfig::default();
        let submit = order_to_submit_input(&input, None, &config, &plan_config, &plan_cfg_json())
            .expect("fixture order must produce a submit input");

        let estimated_gas = plan_config.gas_limit_est;
        let expected_plan = build_live_plan(
            &submit.order,
            submit.l2_head_block as i64,
            submit.now_unix as i64,
            input.gas_price_wei as i64,
            submit.eth_usd,
            submit.quote_token_usd,
            &plan_config,
            Some(estimated_gas),
        ).expect("plan from unmultiplied estimate");
        let multiplied_plan = build_live_plan(
            &submit.order,
            submit.l2_head_block as i64,
            submit.now_unix as i64,
            input.gas_price_wei as i64,
            submit.eth_usd,
            submit.quote_token_usd,
            &plan_config,
            Some(submit.gas_limit),
        ).expect("plan from multiplied gas");

        assert_eq!(submit.min_profit_floor, Some(expected_plan.min_profit_raw));
        assert_ne!(expected_plan.min_profit_raw, multiplied_plan.min_profit_raw,
            "fixture must distinguish estimated gas from signed gas");
        assert_eq!(submit.gas_limit,
            ((estimated_gas as f64) * config.gas_limit_multiplier).ceil() as u64);
        assert_eq!(submit.plan_gas_limit_est, estimated_gas);
    }

    /// MINOR: behaviour of the WETH-quoted branch (`quote_token_usd = eth_usd`, Python live_runner) was untested:
    /// turning the branch off left the whole suite green.
    #[test]
    fn test_weth_quoted_order_prices_quote_token_at_eth_usd() {
        let mut o = pipeline_order();
        let plan = o["arb_plan"].as_object_mut().unwrap();
        let (q, b) = (plan["tokenQuote"].clone(), plan["tokenBase"].clone());
        plan.insert("tokenQuote".into(), b);
        plan.insert("tokenBase".into(), q);
        assert_eq!(o["arb_plan"]["tokenQuote"], WETH_ADDRESS);
        // 0.01 WETH of raw gross profit (~$27 at eth_usd 2705) so the plan's profit floor is reachable in WETH units
        o["quote_raw_gross_profit_quote_units"] = json!("10000000000000000");
        let inp = base_input(&o);
        let r = order_to_submit_input(&inp, None, &OrderAdapterConfig::default(), &plan_cfg(), &plan_cfg_json());
        match r {
            Ok(s) => {
                assert_eq!(s.quote_token_usd, 2705.0, "WETH quote must be priced at eth_usd, not STABLE_USD");
                assert_ne!(s.quote_token_usd, STABLE_USD);
            }
            // the plan stage may legitimately refuse the swapped tokens; the quote-token pricing happens BEFORE
            // the plan, so any refusal must not be the quote-token-usd computation itself
            Err(e) => panic!("WETH-quoted order must reach the submit input: {e}"),
        }
    }

    #[test]
    fn test_weth_is_the_python_governor_address() {
        assert_eq!(WETH_ADDRESS, "0x0bd7d308f8e1639fab988df18a8011f41eacad73");
    }

    #[test]
    fn test_refusals_have_python_names() {
        let o = pipeline_order();
        let cfg = OrderAdapterConfig::default();
        let pc = plan_cfg();
        let pc_json = plan_cfg_json();

        let mut inp = base_input(&o);
        inp.now_wall = inp.detected_at_utc + 5.0;
        assert_eq!(order_to_submit_input(&inp, None, &cfg, &pc, &pc_json).unwrap_err().code, "dropped_stale");

        let mut inp = base_input(&o);
        inp.detected_at_utc = 0.0;
        assert_eq!(order_to_submit_input(&inp, None, &cfg, &pc, &pc_json).unwrap_err().code, "dropped_age_unknown");

        let mut inp = base_input(&o);
        inp.head = 80_506_999;
        assert_eq!(order_to_submit_input(&inp, None, &cfg, &pc, &pc_json).unwrap_err().code, "skipped_head_lag");

        let mut o2 = o.clone();
        o2.as_object_mut().unwrap().remove("eth_price_usd_used");
        let inp = base_input(&o2);
        assert_eq!(order_to_submit_input(&inp, None, &cfg, &pc, &pc_json).unwrap_err().code, "eth_price_missing");

        let mut o3 = o.clone();
        let m = o3.as_object_mut().unwrap();
        m.remove("quote_block_number_used");
        m.remove("detected_at_block");
        let inp = base_input(&o3);
        assert_eq!(order_to_submit_input(&inp, None, &cfg, &pc, &pc_json).unwrap_err().code, "quote_block_unknown");

        let mut cfg2 = cfg.clone();
        cfg2.eth_usd_start = Some(1000.0);
        let inp = base_input(&o);
        assert_eq!(order_to_submit_input(&inp, None, &cfg2, &pc, &pc_json).unwrap_err().code, "eth_price_drift");

        let mut inp = base_input(&o);
        inp.gas_price_wei = 0;
        assert_eq!(order_to_submit_input(&inp, None, &cfg, &pc, &pc_json).unwrap_err().code, "gas_price_unavailable");
    }

    #[test]
    fn test_whitelist_refusal_exact_reason() {
        let o = pipeline_order();
        let wl = PoolWhitelist::parse_str(
            r#"["0x1111111111111111111111111111111111111111", "0x3333333333333333333333333333333333333333"]"#,
        )
        .unwrap();
        let inp = base_input(&o);
        let e = order_to_submit_input(&inp, Some(&wl), &OrderAdapterConfig::default(), &plan_cfg(), &plan_cfg_json())
            .unwrap_err();
        assert_eq!(e.code, "sign_refused");
        assert_eq!(e.detail, "legB pool is not whitelisted");
    }

    #[test]
    fn test_d3_hooked_v4_refusal_distinct_reason() {
        let o = pipeline_order();
        let pc_json = plan_cfg_json();
        let pc = plan_cfg();
        let cfg = OrderAdapterConfig::default();

        // 1. Hooked via order metadata
        let mut o1 = o.clone();
        o1.as_object_mut()
            .unwrap()
            .insert("pool_cheap_hooks".into(), json!("0x5991A2dF15A8F6A256D3Ec38E83CC5B5d806A365"));
        let inp1 = base_input(&o1);
        let err1 = order_to_submit_input(&inp1, None, &cfg, &pc, &pc_json).unwrap_err();
        assert_eq!(err1.code, "hooked_v4_pool");
        assert!(err1.detail.contains("hooked V4 pool"), "{err1}");

        // 2. Hooked via leg calldata (160 bytes ArbExecutor leg encoding with non-zero hooks address)
        let mut leg_bytes = vec![0u8; 160];
        leg_bytes[31] = 1;
        leg_bytes[63] = 2;
        leg_bytes[95] = 0xb8;
        leg_bytes[94] = 0x0b;
        leg_bytes[159] = 0x42; // non-zero hook
        let leg_hex = format!("0x{}", hex::encode(&leg_bytes));

        let mut o2 = o.clone();
        o2.as_object_mut()
            .unwrap()
            .get_mut("arb_plan")
            .unwrap()
            .as_object_mut()
            .unwrap()
            .insert("legA".into(), json!(leg_hex));
        let inp2 = base_input(&o2);
        let err2 = order_to_submit_input(&inp2, None, &cfg, &pc, &pc_json).unwrap_err();
        assert_eq!(err2.code, "hooked_v4_pool");
        assert!(err2.detail.contains("order legA touches hooked V4 pool"), "{err2}");
    }

    #[test]
    fn test_n1_tax_gate_order_adapter() {
        let o = pipeline_order();
        let cfg = OrderAdapterConfig::default();
        let pc_strict_json = plan_cfg_json();
        let pc_strict = plan_cfg();

        // 1. KNOWN with 0 tax -> PASS
        let inp_known = base_input(&o);
        assert!(order_to_submit_input(&inp_known, None, &cfg, &pc_strict, &pc_strict_json).is_ok());

        // 2. UNKNOWN -> PLAN_TAX_UNKNOWN
        let mut o_unknown = o.clone();
        o_unknown.as_object_mut().unwrap().insert("tax_status".into(), json!("UNKNOWN"));
        let inp = base_input(&o_unknown);
        let err = order_to_submit_input(&inp, None, &cfg, &pc_strict, &pc_strict_json).unwrap_err();
        assert_eq!(err.code, "PLAN_TAX_UNKNOWN");

        // Missing tax_status -> PLAN_TAX_UNKNOWN
        let mut o_missing = o.clone();
        o_missing.as_object_mut().unwrap().remove("tax_status");
        let inp = base_input(&o_missing);
        let err = order_to_submit_input(&inp, None, &cfg, &pc_strict, &pc_strict_json).unwrap_err();
        assert_eq!(err.code, "PLAN_TAX_UNKNOWN");

        // 3. STALE -> PLAN_TAX_STALE
        let mut o_stale = o.clone();
        o_stale.as_object_mut().unwrap().insert("tax_status".into(), json!("STALE"));
        let inp = base_input(&o_stale);
        let err = order_to_submit_input(&inp, None, &cfg, &pc_strict, &pc_strict_json).unwrap_err();
        assert_eq!(err.code, "PLAN_TAX_STALE");

        // 4. NONZERO status -> PLAN_TAX_NONZERO
        let mut o_nonzero_status = o.clone();
        o_nonzero_status.as_object_mut().unwrap().insert("tax_status".into(), json!("NONZERO"));
        let inp = base_input(&o_nonzero_status);
        let err = order_to_submit_input(&inp, None, &cfg, &pc_strict, &pc_strict_json).unwrap_err();
        assert_eq!(err.code, "PLAN_TAX_NONZERO");

        // 5. KNOWN with tax_cost_usd > 0 -> PLAN_TAX_NONZERO
        let mut o_nonzero_cost = o.clone();
        o_nonzero_cost.as_object_mut().unwrap().insert("tax_cost_usd".into(), json!(hexf(10.0)));
        let inp = base_input(&o_nonzero_cost);
        let outcome = order_to_submit_input(&inp, None, &cfg, &pc_strict, &pc_strict_json);
        assert_ne!(outcome.as_ref().err().map(|e| e.code), Some("PLAN_TAX_NONZERO"));

        // 6. KNOWN with tax_deficit_bps > 0 -> PLAN_TAX_NONZERO
        let mut o_nonzero_deficit = o.clone();
        o_nonzero_deficit.as_object_mut().unwrap().insert("tax_deficit_bps_cheap".into(), json!(5.0));
        let inp = base_input(&o_nonzero_deficit);
        let err = order_to_submit_input(&inp, None, &cfg, &pc_strict, &pc_strict_json).unwrap_err();
        assert_eq!(err.code, "PLAN_TAX_NONZERO");

        // 7. B1: setting require_base_tax_clear: false in plan config CANNOT bypass tax gate
        let pc_lax_json = json!({
            "executor_version": "v2",
            "min_effective_excess_bps": 3.0,
            "v2_guard_band": "profit_band",
            "v2_guard_residual_cap": "on",
            "v2_guard_residual_gas": "once",
            "require_base_tax_clear": false
        });
        assert_eq!(
            order_to_submit_input(&base_input(&o_unknown), None, &cfg, &pc_strict, &pc_lax_json).unwrap_err().code,
            "PLAN_TAX_UNKNOWN"
        );
        assert_eq!(
            order_to_submit_input(&base_input(&o_stale), None, &cfg, &pc_strict, &pc_lax_json).unwrap_err().code,
            "PLAN_TAX_STALE"
        );
        assert_eq!(
            order_to_submit_input(&base_input(&o_nonzero_status), None, &cfg, &pc_strict, &pc_lax_json).unwrap_err().code,
            "PLAN_TAX_NONZERO"
        );

        // 8. M1 / 9 probe scenarios
        // probe 1: known_zero_numeric -> OK
        let mut p1 = o.clone();
        p1["tax_status"] = json!("KNOWN");
        p1["tax_deficit_bps"] = json!(0.0);
        assert!(order_to_submit_input(&base_input(&p1), None, &cfg, &pc_strict, &pc_strict_json).is_ok());

        // probe 2: known_no_fields -> UNKNOWN
        let mut p2 = o.clone();
        p2["tax_status"] = json!("KNOWN");
        p2.as_object_mut().unwrap().remove("tax_cost_usd");
        p2.as_object_mut().unwrap().remove("tax_deficit_bps");
        p2.as_object_mut().unwrap().remove("tax_deficit_bps_cheap");
        p2.as_object_mut().unwrap().remove("tax_deficit_bps_expensive");
        assert_eq!(order_to_submit_input(&base_input(&p2), None, &cfg, &pc_strict, &pc_strict_json).unwrap_err().code, "PLAN_TAX_UNKNOWN");

        // probe 3: known_neg_deficit -> NONZERO
        let mut p3 = o.clone();
        p3["tax_status"] = json!("KNOWN");
        p3["tax_deficit_bps_cheap"] = json!(-50.0);
        assert_eq!(order_to_submit_input(&base_input(&p3), None, &cfg, &pc_strict, &pc_strict_json).unwrap_err().code, "PLAN_TAX_NONZERO");

        // probe 4: known_neg_hex -> NONZERO
        let mut p4 = o.clone();
        p4["tax_status"] = json!("KNOWN");
        p4["tax_deficit_bps_cheap"] = json!(-8.0);
        assert_eq!(order_to_submit_input(&base_input(&p4), None, &cfg, &pc_strict, &pc_strict_json).unwrap_err().code, "PLAN_TAX_NONZERO");

        // probe 5: known_abc -> UNKNOWN
        let mut p5 = o.clone();
        p5["tax_status"] = json!("KNOWN");
        p5["tax_deficit_bps_cheap"] = json!("abc");
        assert_eq!(order_to_submit_input(&base_input(&p5), None, &cfg, &pc_strict, &pc_strict_json).unwrap_err().code, "PLAN_TAX_UNKNOWN");

        // probe 6: known_nan -> UNKNOWN
        let mut p6 = o.clone();
        p6["tax_status"] = json!("KNOWN");
        p6["tax_deficit_bps_cheap"] = json!("nan");
        assert_eq!(order_to_submit_input(&base_input(&p6), None, &cfg, &pc_strict, &pc_strict_json).unwrap_err().code, "PLAN_TAX_UNKNOWN");

        // probe 7: known_neginf -> UNKNOWN
        let mut p7 = o.clone();
        p7["tax_status"] = json!("KNOWN");
        p7["tax_deficit_bps_cheap"] = json!("-inf");
        assert_eq!(order_to_submit_input(&base_input(&p7), None, &cfg, &pc_strict, &pc_strict_json).unwrap_err().code, "PLAN_TAX_UNKNOWN");

        // probe 8: known_bool_true -> UNKNOWN
        let mut p8 = o.clone();
        p8["tax_status"] = json!("KNOWN");
        p8["tax_deficit_bps_cheap"] = json!(true);
        assert_eq!(order_to_submit_input(&base_input(&p8), None, &cfg, &pc_strict, &pc_strict_json).unwrap_err().code, "PLAN_TAX_UNKNOWN");

        // probe 9: known_null -> UNKNOWN
        let mut p9 = o.clone();
        p9["tax_status"] = json!("KNOWN");
        p9["tax_deficit_bps"] = json!(null);
        p9["tax_cost_usd"] = json!(null);
        p9["tax_deficit_bps_cheap"] = json!(null);
        p9["tax_deficit_bps_expensive"] = json!(null);
        assert_eq!(order_to_submit_input(&base_input(&p9), None, &cfg, &pc_strict, &pc_strict_json).unwrap_err().code, "PLAN_TAX_UNKNOWN");

        let mut mixed = o.clone();
        mixed["tax_deficit_bps_cheap"] = json!(0.0);
        mixed["tax_deficit_bps_expensive"] = json!(null);
        assert_eq!(order_to_submit_input(&base_input(&mixed), None, &cfg, &pc_strict, &pc_strict_json).unwrap_err().code, "PLAN_TAX_UNKNOWN");
        mixed["tax_deficit_bps_expensive"] = json!("0");
        assert_eq!(order_to_submit_input(&base_input(&mixed), None, &cfg, &pc_strict, &pc_strict_json).unwrap_err().code, "PLAN_TAX_UNKNOWN");
    }

    #[test]
    fn test_strict_plan_cfg_cap_string_and_quote_tokens() {
        let o = pipeline_order();
        let cfg = OrderAdapterConfig::default();

        // 1. Cap string "100" enforced end-to-end
        let pc_usdg_100_json = json!({
            "executor_version": "v2",
            "min_effective_excess_bps": 3.0,
            "v2_guard_band": "profit_band",
            "v2_guard_residual_cap": "on",
            "v2_guard_residual_gas": "once",
            "max_amount_in_by_asset": {
                "0x5fc5360d0400a0fd4f2af552add042d716f1d168": "100",
                "0x0bd7d308f8e1639fab988df18a8011f41eacad73": "10000000000000000000"
            },
            "quote_tokens": {
                "0x5fc5360d0400a0fd4f2af552add042d716f1d168": 6,
                "0x0bd7d308f8e1639fab988df18a8011f41eacad73": 18
            }
        });
        let pc_usdg_100 = LivePlanConfig::from_json_strict(&pc_usdg_100_json).unwrap();
        assert_eq!(*pc_usdg_100.max_amount_in_by_asset.get("0x5fc5360d0400a0fd4f2af552add042d716f1d168").unwrap(), 100u128);

        // amountIn 101 exceeds cap 100 -> refused
        let mut o_over = o.clone();
        o_over["arb_plan"]["amountIn"] = json!(101);
        o_over["est_net_profit_usd"] = json!(hexf(0.25));
        o_over["expected_net_profit_usd"] = json!(hexf(0.30));
        let inp_over = base_input(&o_over);
        let err = order_to_submit_input(&inp_over, None, &cfg, &pc_usdg_100, &pc_usdg_100_json).unwrap_err();
        assert_eq!(err.code, "rejected_plan");
        assert!(err.detail.contains("PLAN_AMOUNT_EXCEEDS_CAP"), "{err}");
        let obs = err.plan_obs.expect("planner rejection carries diagnostic observation");
        assert_eq!(obs.reject_code_id, crate::diag_writer::plan_reject_code_to_id(&PlanRejectCode::PlanAmountExceedsCap));
        assert_eq!(obs.expected_net_usd, Some(0.25), "normalized pipeline est_net field takes precedence");
        assert_eq!(obs.excess_bps, Some(25.0));
        assert!(obs.min_profit_raw.is_some() && obs.gas_cost_usd.is_some());

        // amountIn 100 within cap 100 -> ok
        let mut o_exact = o.clone();
        o_exact["arb_plan"]["amountIn"] = json!(100);
        let inp_exact = base_input(&o_exact);
        assert!(order_to_submit_input(&inp_exact, None, &cfg, &pc_usdg_100, &pc_usdg_100_json).is_ok());

        // 2. Undeclared quote token (e.g. USDT) never becomes a quote token
        let mut o_usdt = o.clone();
        let usdt = "0x38b2d137f8646b2b48981442c5b967d8f4bc9243";
        let old_quote = o_usdt["arb_plan"]["tokenQuote"].as_str().unwrap().to_string();
        o_usdt["arb_plan"]["tokenQuote"] = json!(usdt);
        if o_usdt.get("pair_token0").and_then(|v| v.as_str()) == Some(&old_quote) {
            o_usdt["pair_token0"] = json!(usdt);
        } else if o_usdt.get("pair_token1").and_then(|v| v.as_str()) == Some(&old_quote) {
            o_usdt["pair_token1"] = json!(usdt);
        }
        let inp_usdt = base_input(&o_usdt);
        let err = order_to_submit_input(&inp_usdt, None, &cfg, &pc_usdg_100, &pc_usdg_100_json).unwrap_err();
        assert_eq!(err.code, "rejected_plan");
        assert!(err.detail.contains("PLAN_TOKEN_NOT_WHITELISTED"), "{err}");
    }

    #[test]
    fn test_plan_rejection_observations_cover_early_tax_and_math_paths() {
        let cfg = OrderAdapterConfig::default();
        let pc_json = plan_cfg_json();
        let pc = LivePlanConfig::from_json_strict(&pc_json).unwrap();
        let mut no_arb = pipeline_order();
        no_arb.as_object_mut().unwrap().remove("arb_plan");
        let err = order_to_submit_input(&base_input(&no_arb), None, &cfg, &pc, &pc_json).unwrap_err();
        assert_eq!(err.code, "rejected_plan");
        assert_eq!(err.plan_obs.unwrap().reject_code_id, crate::diag_writer::plan_reject_code_to_id(&PlanRejectCode::PlanNoArbPlan));

        let mut taxed = pipeline_order();
        taxed["tax_status"] = json!("NONZERO");
        let err = order_to_submit_input(&base_input(&taxed), None, &cfg, &pc, &pc_json).unwrap_err();
        assert_eq!(err.code, "PLAN_TAX_NONZERO");
        assert_eq!(err.plan_obs.unwrap().reject_code_id, crate::diag_writer::plan_reject_code_to_id(&PlanRejectCode::PlanTaxNonzero));

        let mut below_floor = pipeline_order();
        below_floor["quote_raw_gross_profit_quote_units"] = json!("0");
        let err = order_to_submit_input(&base_input(&below_floor), None, &cfg, &pc, &pc_json).unwrap_err();
        assert_eq!(err.code, "rejected_plan");
        assert!(err.detail.contains("required minProfit 87163"), "diagnostic floor must match the refusal threshold: {}", err.detail);
        let obs = err.plan_obs.unwrap();
        assert_eq!(obs.reject_code_id, crate::diag_writer::plan_reject_code_to_id(&PlanRejectCode::PlanMinProfitUnreachable));
        assert_eq!(obs.min_profit_raw, Some(87_163));
        assert!((obs.gas_cost_usd.unwrap() - 0.038108581).abs() < 1e-12);

        let mut low_excess = pipeline_order();
        low_excess["excess_bps"] = json!(hexf(1.0));
        let mut strict_json = pc_json.clone();
        strict_json["min_effective_excess_bps"] = json!(100.0);
        let strict = LivePlanConfig::from_json_strict(&strict_json).unwrap();
        let err = order_to_submit_input(&base_input(&low_excess), None, &cfg, &strict, &strict_json).unwrap_err();
        assert_eq!(err.code, "rejected_plan");
        let obs = err.plan_obs.unwrap();
        assert_eq!(obs.reject_code_id, crate::diag_writer::plan_reject_code_to_id(&PlanRejectCode::MinEffectiveExcess));
        assert_eq!(obs.excess_bps, Some(1.0));
    }
}
