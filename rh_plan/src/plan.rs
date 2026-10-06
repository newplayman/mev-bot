use crate::abi::{
    encode_execute_arb_guarded_hex, encode_execute_arb_hex, ArbPlan, PoolGuard,
};
use crate::leg::{classify_leg, currency_token, extract_leg_target_info};
use crate::math::{compute_gross_min_profit, compute_residual_bps};
use crate::range_guard::{
    compute_v2_reserves_box, compute_v3_v4_bounds, is_valid_excess_bps, resolve_plan_leg_direction,
};
use crate::types::{
    GuardDto, LivePlanConfig, LivePlanOutput, PlanDto, PlanRefusal, PlanRejectCode,
    L2_BLOCK_SANITY_MIN, POOL_MANAGER, ZERO_ADDRESS,
};
use alloy_primitives::{Address, Bytes, FixedBytes, U256};
use serde_json::Value;
use std::collections::{HashMap, HashSet};
use std::str::FromStr;

fn hex_to_bytes(s: &str) -> Result<Vec<u8>, String> {
    let clean = s.trim();
    let hex_part = if let Some(stripped) = clean.strip_prefix("0x") {
        stripped
    } else if let Some(stripped) = clean.strip_prefix("0X") {
        stripped
    } else {
        return Err(format!("expected 0x-prefixed hex string, got {}", s));
    };
    hex::decode(hex_part).map_err(|e| e.to_string())
}

fn parse_u256(v: &Value) -> Option<U256> {
    if let Some(n) = v.as_u64() {
        Some(U256::from(n))
    } else if let Some(s) = v.as_str() {
        U256::from_str(s).ok()
    } else {
        let s = v.to_string();
        U256::from_str(s.trim_matches('"')).ok()
    }
}

/// Returns true if the string represents zero in standard or hex-float notation (e.g. "0", "0.0", "0x0p+0", "-0x0.0p+0").
fn tax_spelling_is_zero(s: &str) -> bool {
    let t = s.trim();
    let t_nosign = t.strip_prefix('-').or_else(|| t.strip_prefix('+')).unwrap_or(t).trim();
    if t_nosign.is_empty() {
        return false;
    }
    if let Some(rest) = t_nosign.strip_prefix("0x").or_else(|| t_nosign.strip_prefix("0X")) {
        let mant = rest.split(['p', 'P']).next().unwrap_or("");
        !mant.is_empty() && mant.chars().all(|c| c == '0' || c == '.')
    } else {
        if let Ok(f) = t.parse::<f64>() {
            f == 0.0
        } else {
            false
        }
    }
}

/// Parses a tax field value according to Python 8eef5af:
/// - bool, null, or missing -> Err
/// - NaN or infinite float -> Err
/// - numeric f64 or parseable hex-float/decimal -> Ok(abs(f))
fn parse_tax_numeric(v: &Value) -> Result<f64, ()> {
    if v.is_boolean() || v.is_null() {
        return Err(());
    }
    if let Some(f) = v.as_f64() {
        if f.is_nan() || f.is_infinite() {
            return Err(());
        }
        return Ok(f.abs());
    }
    if let Some(s) = v.as_str() {
        let trimmed = s.trim();
        if trimmed.eq_ignore_ascii_case("nan")
            || trimmed.eq_ignore_ascii_case("inf")
            || trimmed.eq_ignore_ascii_case("+inf")
            || trimmed.eq_ignore_ascii_case("-inf")
            || trimmed.eq_ignore_ascii_case("infinity")
            || trimmed.eq_ignore_ascii_case("+infinity")
            || trimmed.eq_ignore_ascii_case("-infinity")
        {
            return Err(());
        }
        if tax_spelling_is_zero(trimmed) {
            return Ok(0.0);
        }
        let t_nosign = trimmed.strip_prefix('-').or_else(|| trimmed.strip_prefix('+')).unwrap_or(trimmed).trim();
        if t_nosign.starts_with("0x") || t_nosign.starts_with("0X") {
            // Non-zero hex float: non-zero deficit
            return Ok(1.0);
        }
        if let Ok(f) = trimmed.parse::<f64>() {
            if f.is_nan() || f.is_infinite() {
                return Err(());
            }
            return Ok(f.abs());
        }
        return Err(());
    }
    Err(())
}

#[allow(clippy::too_many_arguments)]
pub fn build_live_plan(
    order: &Value,
    l2_head_block: i64,
    now_unix: i64,
    gas_price_wei: i64,
    eth_usd: f64,
    quote_token_usd: f64,
    cfg: &LivePlanConfig,
    gas_limit_est: Option<u64>,
) -> Result<LivePlanOutput, PlanRefusal> {
    // 1. Numeric inputs check
    if l2_head_block <= L2_BLOCK_SANITY_MIN as i64 {
        return Err(PlanRefusal {
            code: PlanRejectCode::PlanL2BlockImplausible,
            detail: format!(
                "l2_head_block={} <= {}: looks like an L1-derived block.number",
                l2_head_block, L2_BLOCK_SANITY_MIN
            ),
        });
    }

    if now_unix <= 0
        || gas_price_wei <= 0
        || eth_usd <= 0.0
        || !eth_usd.is_finite()
        || quote_token_usd <= 0.0
        || !quote_token_usd.is_finite()
    {
        return Err(PlanRefusal {
            code: PlanRejectCode::PlanBadInput,
            detail: format!(
                "now_unix={} gas_price_wei={} eth_usd={} quote_token_usd={} must all be > 0",
                now_unix, gas_price_wei, eth_usd, quote_token_usd
            ),
        });
    }

    let mut gas_limit = match gas_limit_est {
        Some(gl) => gl,
        None => cfg.gas_limit_est,
    };
    if gas_limit == 0 {
        return Err(PlanRefusal {
            code: PlanRejectCode::PlanBadInput,
            detail: "gas_limit_est must be > 0".to_string(),
        });
    }

    // 2. Plan skeleton from order
    let shadow_plan = match order.get("arb_plan") {
        Some(Value::Object(map)) if !map.is_empty() => map,
        _ => {
            return Err(PlanRefusal {
                code: PlanRejectCode::PlanNoArbPlan,
                detail: "order has no arb_plan".to_string(),
            })
        }
    };

    let leg_a_hex = shadow_plan.get("legA").and_then(|v| v.as_str()).unwrap_or("");
    let leg_b_hex = shadow_plan.get("legB").and_then(|v| v.as_str()).unwrap_or("");
    let leg_a = match hex_to_bytes(leg_a_hex) {
        Ok(b) => b,
        Err(e) => {
            return Err(PlanRefusal {
                code: PlanRejectCode::PlanBadInput,
                detail: format!("arb_plan malformed legA: {}", e),
            })
        }
    };
    let leg_b = match hex_to_bytes(leg_b_hex) {
        Ok(b) => b,
        Err(e) => {
            return Err(PlanRefusal {
                code: PlanRejectCode::PlanBadInput,
                detail: format!("arb_plan malformed legB: {}", e),
            })
        }
    };

    let token_quote = match shadow_plan.get("tokenQuote").and_then(|v| v.as_str()) {
        Some(s) if !s.is_empty() => s.to_lowercase(),
        _ => {
            return Err(PlanRefusal {
                code: PlanRejectCode::PlanBadInput,
                detail: "arb_plan malformed tokenQuote".to_string(),
            })
        }
    };

    let token_base = match shadow_plan.get("tokenBase").and_then(|v| v.as_str()) {
        Some(s) if !s.is_empty() => s.to_lowercase(),
        _ => {
            return Err(PlanRefusal {
                code: PlanRejectCode::PlanBadInput,
                detail: "arb_plan malformed tokenBase".to_string(),
            })
        }
    };

    let direction = match shadow_plan.get("direction").and_then(|v| v.as_u64()) {
        Some(d) if d == 1 || d == 2 => d as u8,
        Some(d) => {
            return Err(PlanRefusal {
                code: PlanRejectCode::PlanNotTwoLegLoop,
                detail: format!("direction={} must be 1 or 2", d),
            })
        }
        None => {
            return Err(PlanRefusal {
                code: PlanRejectCode::PlanBadInput,
                detail: "arb_plan malformed direction".to_string(),
            })
        }
    };

    let amount_in_u64 = match shadow_plan.get("amountIn").and_then(|v| v.as_u64()) {
        Some(a) => a,
        None => {
            return Err(PlanRefusal {
                code: PlanRejectCode::PlanBadInput,
                detail: "arb_plan malformed amountIn".to_string(),
            })
        }
    };
    let amount_in = amount_in_u64 as u128;

    // 3. Two-leg loop validation
    if leg_a.is_empty() || leg_b.is_empty() {
        return Err(PlanRefusal {
            code: PlanRejectCode::PlanNotTwoLegLoop,
            detail: "both legA and legB must be non-empty (exactly two legs)".to_string(),
        });
    }
    if token_quote == token_base {
        return Err(PlanRefusal {
            code: PlanRejectCode::PlanNotTwoLegLoop,
            detail: "tokenQuote == tokenBase: not a loop between two assets".to_string(),
        });
    }

    let mut pair = HashSet::new();
    pair.insert(token_quote.clone());
    pair.insert(token_base.clone());

    let mut pair_tokens = HashSet::new();
    if let Some(t0) = order.get("pair_token0").and_then(|v| v.as_str()) {
        if !t0.is_empty() {
            pair_tokens.insert(currency_token(t0));
        }
    }
    if let Some(t1) = order.get("pair_token1").and_then(|v| v.as_str()) {
        if !t1.is_empty() {
            pair_tokens.insert(currency_token(t1));
        }
    }
    if !pair_tokens.is_empty() && pair_tokens != pair {
        return Err(PlanRefusal {
            code: PlanRejectCode::PlanNotTwoLegLoop,
            detail: "plan tokens do not match the order's pair".to_string(),
        });
    }

    // 4. tokenQuote whitelist
    let decimals = match cfg.quote_tokens.get(&token_quote) {
        Some(&d) => d,
        None => {
            return Err(PlanRefusal {
                code: PlanRejectCode::PlanTokenNotWhitelisted,
                detail: format!("tokenQuote {} is not whitelisted", token_quote),
            })
        }
    };

    // 5. Amount check
    if amount_in == 0 {
        return Err(PlanRefusal {
            code: PlanRejectCode::PlanBadAmount,
            detail: format!("amountIn={} must be > 0", amount_in),
        });
    }

    let cap = match cfg.max_amount_in_by_asset.get(&token_quote) {
        Some(&c) if c > 0 => c,
        _ => {
            return Err(PlanRefusal {
                code: PlanRejectCode::PlanAmountExceedsCap,
                detail: format!("no positive amount cap configured for {}", token_quote),
            })
        }
    };
    if amount_in > cap {
        return Err(PlanRefusal {
            code: PlanRejectCode::PlanAmountExceedsCap,
            detail: format!("amountIn={} exceeds cap {} for {}", amount_in, cap, token_quote),
        });
    }

    // 6. Pool types check
    let mut extra_gas_total = 0u64;
    for (label, leg) in [("legA", &leg_a), ("legB", &leg_b)] {
        let info = classify_leg(leg);
        if info.kind == "unknown" {
            return Err(PlanRefusal {
                code: PlanRejectCode::PlanPoolTypeUnknown,
                detail: format!("{}: {}", label, info.detail),
            });
        }
        if info.kind == "v4" {
            let hook_lower = info.hooks.to_lowercase();
            if info.hooks != ZERO_ADDRESS && !cfg.allow_hooked_v4 {
                let gate_entry = match cfg.allowed_v4_hooks.get(&hook_lower) {
                    Some(g) => g,
                    None => {
                        return Err(PlanRefusal {
                            code: PlanRejectCode::PlanPoolTypeHookedV4,
                            detail: format!("{}: V4 pool has hooks {}", label, info.hooks),
                        })
                    }
                };
                if info.fee == 0x800000 && !cfg.allow_hooked_v4 {
                    return Err(PlanRefusal {
                        code: PlanRejectCode::PlanPoolTypeHookedV4DynamicFee,
                        detail: format!(
                            "{}: V4 pool has hooks {} with dynamic fee (0x800000)",
                            label, info.hooks
                        ),
                    });
                }
                if cfg.deny_pools.contains(&info.pool_id.to_lowercase()) {
                    return Err(PlanRefusal {
                        code: PlanRejectCode::PlanPoolHookDenied,
                        detail: format!("{}: V4 pool {} is in deny_pools", label, info.pool_id),
                    });
                }
                extra_gas_total += gate_entry.extra_gas;
            }
            let mut leg_tokens = HashSet::new();
            for t in &info.tokens {
                leg_tokens.insert(currency_token(t));
            }
            if leg_tokens != pair {
                return Err(PlanRefusal {
                    code: PlanRejectCode::PlanNotTwoLegLoop,
                    detail: format!("{}: V4 currencies != plan tokens", label),
                });
            }
        } else if info.kind == "v3"
            && cfg.algebra_pools.contains(&info.pool.to_lowercase())
            && !cfg.allow_algebra
        {
            return Err(PlanRefusal {
                code: PlanRejectCode::PlanPoolTypeAlgebra,
                detail: format!("{}: pool {} is Algebra-style", label, info.pool),
            });
        }
    }

    gas_limit += extra_gas_total;

    // tokenBase transfer-tax gate (Python: require_base_tax_clear=True)
    if cfg.require_base_tax_clear {
        let tax_status = order
            .get("tax_status")
            .and_then(|v| v.as_str())
            .unwrap_or("UNKNOWN")
            .to_uppercase();

        match tax_status.as_str() {
            "KNOWN" => {
                let mut has_any_valid_field = false;
                let mut has_nonzero = false;
                let mut has_invalid = false;

                for key in &[
                    "tax_cost_usd",
                    "tax_deficit_bps",
                    "tax_deficit_bps_cheap",
                    "tax_deficit_bps_expensive",
                ] {
                    if let Some(v) = order.get(key) {
                        if v.is_null() {
                            continue;
                        }
                        match parse_tax_numeric(v) {
                            Ok(abs_val) => {
                                has_any_valid_field = true;
                                if abs_val > 0.0 {
                                    has_nonzero = true;
                                    break;
                                }
                            }
                            Err(()) => {
                                has_invalid = true;
                            }
                        }
                    }
                }
                if has_nonzero {
                    return Err(PlanRefusal {
                        code: PlanRejectCode::PlanTaxNonzero,
                        detail: "tokenBase transfer tax is non-zero".to_string(),
                    });
                }
                if has_invalid || !has_any_valid_field {
                    return Err(PlanRefusal {
                        code: PlanRejectCode::PlanTaxUnknown,
                        detail: "tokenBase transfer tax is unknown (invalid or missing fields)".to_string(),
                    });
                }
            }
            "STALE" => {
                return Err(PlanRefusal {
                    code: PlanRejectCode::PlanTaxStale,
                    detail: "tokenBase transfer tax entry is stale".to_string(),
                });
            }
            "NONZERO" => {
                return Err(PlanRefusal {
                    code: PlanRejectCode::PlanTaxNonzero,
                    detail: "tokenBase transfer tax is non-zero".to_string(),
                });
            }
            _ => {
                return Err(PlanRefusal {
                    code: PlanRejectCode::PlanTaxUnknown,
                    detail: format!("tokenBase transfer tax is unknown (tax_status={})", tax_status),
                });
            }
        }
    }

    // 7. minProfit computation
    let tax_cost_usd = order.get("tax_cost_usd").and_then(|v| v.as_f64()).unwrap_or(0.0);
    let (min_profit_raw, gas_cost_usd_est_f64) = compute_gross_min_profit(
        gas_limit,
        gas_price_wei as u128,
        eth_usd,
        cfg.gas_buffer,
        tax_cost_usd,
        cfg.target_net_usd,
        quote_token_usd,
        decimals,
    )
    .map_err(|e| PlanRefusal {
        code: PlanRejectCode::PlanBadInput,
        detail: e,
    })?;

    if min_profit_raw == 0 {
        return Err(PlanRefusal {
            code: PlanRejectCode::PlanBadInput,
            detail: "computed minProfit <= 0".to_string(),
        });
    }

    let est_gross_raw = if let Some(gross_raw) = order
        .get("quote_raw_gross_profit_quote_units")
        .and_then(|v| v.as_u64())
    {
        gross_raw as u128
    } else if let Some(gross_usd) = order.get("gross_profit_usd").and_then(|v| v.as_f64()) {
        let ten_pow = 10u128.pow(decimals as u32);
        ((gross_usd / quote_token_usd) * (ten_pow as f64)) as u128
    } else {
        0u128
    };

    if est_gross_raw < min_profit_raw {
        return Err(PlanRefusal {
            code: PlanRejectCode::PlanMinProfitUnreachable,
            detail: format!(
                "estimated gross {} < required minProfit {}",
                est_gross_raw, min_profit_raw
            ),
        });
    }

    // 8. min effective excess check
    let excess_bps = order.get("excess_bps").and_then(|v| v.as_f64());
    if cfg.min_effective_excess_bps > 0.0 {
        match excess_bps {
            Some(ex) if ex >= cfg.min_effective_excess_bps => {}
            _ => {
                return Err(PlanRefusal {
                    code: PlanRejectCode::MinEffectiveExcess,
                    detail: format!(
                        "excess_bps {:?} < min_effective_excess_bps {}",
                        excess_bps, cfg.min_effective_excess_bps
                    ),
                });
            }
        }
    }

    // 9. residual margin calculation
    let residual_bps = compute_residual_bps(
        est_gross_raw,
        min_profit_raw,
        gas_cost_usd_est_f64,
        quote_token_usd,
        decimals,
        amount_in,
        &cfg.v2_guard_residual_gas,
    )
    .map_err(|e| PlanRefusal {
        code: PlanRejectCode::PlanBadInput,
        detail: e,
    })?;

    let mut residual_cap_bps = None;
    if cfg.v2_guard_residual_cap == "on" && cfg.v2_guard_band == "profit_band" {
        if residual_bps <= 0.0 {
            return Err(PlanRefusal {
                code: PlanRejectCode::GuardResidualNonpositive,
                detail: format!("residual margin {:.4} bps <= 0", residual_bps),
            });
        }
        residual_cap_bps = Some(residual_bps / 2.0);
    }

    // 10. Build ArbPlan
    let deadline = now_unix + cfg.slack_seconds as i64;
    let max_block_number = l2_head_block + cfg.slack_blocks as i64;

    let plan_dto = PlanDto {
        leg_a: format!("0x{}", hex::encode(&leg_a)),
        leg_b: format!("0x{}", hex::encode(&leg_b)),
        token_quote: token_quote.clone(),
        token_base: token_base.clone(),
        direction,
        amount_in: U256::from(amount_in),
        min_profit: U256::from(min_profit_raw),
        deadline: U256::from(deadline),
        max_block_number: U256::from(max_block_number),
    };

    let arb_plan = ArbPlan {
        legA: Bytes::from(leg_a.clone()),
        legB: Bytes::from(leg_b.clone()),
        tokenQuote: Address::from_str(&token_quote).map_err(|e| PlanRefusal {
            code: PlanRejectCode::PlanBadInput,
            detail: e.to_string(),
        })?,
        tokenBase: Address::from_str(&token_base).map_err(|e| PlanRefusal {
            code: PlanRejectCode::PlanBadInput,
            detail: e.to_string(),
        })?,
        direction,
        amountIn: U256::from(amount_in),
        minProfit: U256::from(min_profit_raw),
        deadline: U256::from(deadline),
        maxBlockNumber: U256::from(max_block_number),
    };

    let mut v2_fallback_exact = false;
    let mut v2_fallback_large_excess = false;
    let mut guards_dto = Vec::new();

    let (calldata_hex, sim_calldata_hex) = if cfg.executor_version == "v2" {
        if let Some(guard_status) = order.get("guard_status").and_then(|v| v.as_str()) {
            if !guard_status.trim().is_empty() && guard_status.trim().to_uppercase() != "OK" {
                return Err(PlanRefusal {
                    code: PlanRejectCode::V2GuardUnavailable,
                    detail: format!("order guard_status is '{}'", guard_status),
                });
            }
        }

        let guard_observed = match order.get("guard_observed") {
            Some(Value::Array(arr)) if !arr.is_empty() => arr,
            _ => {
                return Err(PlanRefusal {
                    code: PlanRejectCode::V2GuardUnavailable,
                    detail: "order has no guard_observed for v2 plan".to_string(),
                })
            }
        };

        let mut use_band = false;
        if cfg.v2_guard_band == "profit_band" {
            if !is_valid_excess_bps(excess_bps) {
                v2_fallback_exact = true;
            } else {
                let ex_val = excess_bps.unwrap();
                let mut eff_a = cfg.v2_guard_adverse_frac * ex_val;
                if let Some(rc) = residual_cap_bps {
                    if rc < eff_a {
                        eff_a = rc;
                    }
                }
                if ex_val > cfg.v2_guard_band_max_excess_bps || (eff_a / 10000.0) > 0.10 {
                    v2_fallback_large_excess = true;
                } else {
                    use_band = true;
                }
            }
        }

        // Build guards
        let mut obs_map: HashMap<String, &Value> = HashMap::new();
        for item in guard_observed {
            if let Some(p) = item.get("pool").and_then(|v| v.as_str()) {
                obs_map.insert(p.to_lowercase(), item);
            }
            if let Some(pid) = item
                .get("poolId")
                .or_else(|| item.get("pool_id"))
                .and_then(|v| v.as_str())
            {
                obs_map.insert(pid.to_lowercase(), item);
            }
        }

        let mut pool_guards = Vec::new();
        for (leg_idx, leg) in [(0usize, &leg_a), (1usize, &leg_b)] {
            let (v_kind, target, pid_bytes) = extract_leg_target_info(leg);
            if v_kind == "unknown" {
                return Err(PlanRefusal {
                    code: PlanRejectCode::V2GuardUnavailable,
                    detail: "unknown leg target".to_string(),
                });
            }

            let (_, zero_for_one, fee_bps_v2) = resolve_plan_leg_direction(
                direction,
                &token_quote,
                &token_base,
                &leg_a,
                &leg_b,
                leg_idx,
            );

            if v_kind == "v2" {
                let obs = match obs_map.get(&target.to_lowercase()) {
                    Some(o) => o,
                    None => {
                        return Err(PlanRefusal {
                            code: PlanRejectCode::V2GuardUnavailable,
                            detail: format!("missing observed for V2 target {}", target),
                        })
                    }
                };
                let r0 = match obs.get("reserve0").and_then(parse_u256) {
                    Some(r) => r,
                    None => {
                        return Err(PlanRefusal {
                            code: PlanRejectCode::V2GuardUnavailable,
                            detail: "missing reserve0".to_string(),
                        })
                    }
                };
                let r1 = match obs.get("reserve1").and_then(parse_u256) {
                    Some(r) => r,
                    None => {
                        return Err(PlanRefusal {
                            code: PlanRejectCode::V2GuardUnavailable,
                            detail: "missing reserve1".to_string(),
                        })
                    }
                };

                let ((r0_lo, r0_hi), (r1_lo, r1_hi)) = if use_band && fee_bps_v2.is_some() {
                    compute_v2_reserves_box(
                        r0,
                        r1,
                        zero_for_one,
                        excess_bps.unwrap(),
                        cfg.v2_guard_adverse_frac,
                        cfg.v2_guard_favorable_bps,
                        residual_cap_bps,
                    )
                    .map_err(|e| PlanRefusal {
                        code: PlanRejectCode::V2GuardUnavailable,
                        detail: e,
                    })?
                } else {
                    ((r0, r0), (r1, r1))
                };

                let target_addr = Address::from_str(&target).map_err(|e| PlanRefusal {
                    code: PlanRejectCode::PlanBadInput,
                    detail: e.to_string(),
                })?;

                pool_guards.push(PoolGuard {
                    kind: 1,
                    target: target_addr,
                    poolId: FixedBytes::ZERO,
                    lo: r0_lo,
                    hi: r0_hi,
                    which: 0,
                });
                guards_dto.push(GuardDto {
                    kind: 1,
                    target: target.to_lowercase(),
                    pool_id: format!("0x{}", hex::encode([0u8; 32])),
                    lo: r0_lo,
                    hi: r0_hi,
                    which: 0,
                });

                pool_guards.push(PoolGuard {
                    kind: 1,
                    target: target_addr,
                    poolId: FixedBytes::ZERO,
                    lo: r1_lo,
                    hi: r1_hi,
                    which: 1,
                });
                guards_dto.push(GuardDto {
                    kind: 1,
                    target: target.to_lowercase(),
                    pool_id: format!("0x{}", hex::encode([0u8; 32])),
                    lo: r1_lo,
                    hi: r1_hi,
                    which: 1,
                });
            } else if v_kind == "v3" {
                if cfg.algebra_pools.contains(&target.to_lowercase()) {
                    return Err(PlanRefusal {
                        code: PlanRejectCode::V2GuardUnavailable,
                        detail: "Algebra pool not supported".to_string(),
                    });
                }
                let obs = match obs_map.get(&target.to_lowercase()) {
                    Some(o) => o,
                    None => {
                        return Err(PlanRefusal {
                            code: PlanRejectCode::V2GuardUnavailable,
                            detail: format!("missing observed for V3 target {}", target),
                        })
                    }
                };
                let val = match obs
                    .get("value")
                    .or_else(|| obs.get("sqrt_price_x96"))
                    .and_then(parse_u256)
                {
                    Some(v) => v,
                    None => {
                        return Err(PlanRefusal {
                            code: PlanRejectCode::V2GuardUnavailable,
                            detail: "missing sqrt_price_x96 value".to_string(),
                        })
                    }
                };

                let (lo, hi) = if use_band {
                    compute_v3_v4_bounds(
                        val,
                        zero_for_one,
                        excess_bps.unwrap(),
                        cfg.v2_guard_adverse_frac,
                        cfg.v2_guard_favorable_bps,
                        residual_cap_bps,
                    )
                    .map_err(|e| PlanRefusal {
                        code: PlanRejectCode::V2GuardUnavailable,
                        detail: e,
                    })?
                } else {
                    (val, val)
                };

                let target_addr = Address::from_str(&target).map_err(|e| PlanRefusal {
                    code: PlanRejectCode::PlanBadInput,
                    detail: e.to_string(),
                })?;

                pool_guards.push(PoolGuard {
                    kind: 2,
                    target: target_addr,
                    poolId: FixedBytes::ZERO,
                    lo,
                    hi,
                    which: 0,
                });
                guards_dto.push(GuardDto {
                    kind: 2,
                    target: target.to_lowercase(),
                    pool_id: format!("0x{}", hex::encode([0u8; 32])),
                    lo,
                    hi,
                    which: 0,
                });
            } else if v_kind == "v4" {
                let pid_hex = format!("0x{}", hex::encode(pid_bytes));
                let obs = match obs_map.get(&pid_hex.to_lowercase()) {
                    Some(o) => o,
                    None => {
                        return Err(PlanRefusal {
                            code: PlanRejectCode::V2GuardUnavailable,
                            detail: format!("missing observed for V4 poolId {}", pid_hex),
                        })
                    }
                };
                let val = match obs
                    .get("value")
                    .or_else(|| obs.get("sqrt_price_x96"))
                    .and_then(parse_u256)
                {
                    Some(v) => v,
                    None => {
                        return Err(PlanRefusal {
                            code: PlanRejectCode::V2GuardUnavailable,
                            detail: "missing sqrt_price_x96 value".to_string(),
                        })
                    }
                };

                let (lo, hi) = if use_band {
                    compute_v3_v4_bounds(
                        val,
                        zero_for_one,
                        excess_bps.unwrap(),
                        cfg.v2_guard_adverse_frac,
                        cfg.v2_guard_favorable_bps,
                        residual_cap_bps,
                    )
                    .map_err(|e| PlanRefusal {
                        code: PlanRejectCode::V2GuardUnavailable,
                        detail: e,
                    })?
                } else {
                    (val, val)
                };

                let target_addr = Address::from_str(POOL_MANAGER).map_err(|e| PlanRefusal {
                    code: PlanRejectCode::PlanBadInput,
                    detail: e.to_string(),
                })?;

                pool_guards.push(PoolGuard {
                    kind: 3,
                    target: target_addr,
                    poolId: FixedBytes::from_slice(&pid_bytes),
                    lo,
                    hi,
                    which: 0,
                });
                guards_dto.push(GuardDto {
                    kind: 3,
                    target: POOL_MANAGER.to_lowercase(),
                    pool_id: pid_hex.to_lowercase(),
                    lo,
                    hi,
                    which: 0,
                });
            }
        }

        if pool_guards.len() > 4 {
            return Err(PlanRefusal {
                code: PlanRejectCode::V2GuardUnavailable,
                detail: format!("MAX_GUARDS exceeded: {}", pool_guards.len()),
            });
        }

        let cd = encode_execute_arb_guarded_hex(&arb_plan, &pool_guards);
        let sim_cd = encode_execute_arb_hex(&arb_plan);
        (cd, sim_cd)
    } else {
        let cd = encode_execute_arb_hex(&arb_plan);
        let sim_cd = cd.clone();
        (cd, sim_cd)
    };

    Ok(LivePlanOutput {
        plan_dto,
        guards_dto,
        calldata_hex,
        sim_calldata_hex,
        min_profit_raw,
        residual_bps,
        v2_guard_band_fallback_exact: v2_fallback_exact,
        v2_guard_band_fallback_large_excess: v2_fallback_large_excess,
    })
}
