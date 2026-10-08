//! Local prescreen estimation and decision logic matching tools/shadow/local_quote.py.

use crate::leg_quote::*;
use crate::tick_window::LocalTickWindow;
use crate::two_leg::*;
use crate::types::*;
use crate::unsupported::UnsupportedV3Variants;
use rh_core::amm_state::PoolState;
use rh_core::detect::MispriceSignal;
use rh_core::types::{format_address, PoolId, WETH_ADDR};
use rh_core::v2_math::V2FeeTable;
use ruint::aliases::U256;
use std::collections::{BTreeMap, HashMap};

/// Net profit computation result.
#[derive(Clone, Debug, PartialEq)]
pub struct NetProfitResult {
    pub ok: bool,
    pub reason: String,
    pub gross_profit_usd: Option<f64>,
    pub gas_cost_usd: Option<f64>,
    pub tax_cost_usd: Option<f64>,
    pub net_profit_usd: Option<f64>,
    pub size_quote_units: U256,
    pub size_asset: String,
    pub flashloan_cap_wei: U256,
    pub within_flashloan_cap: bool,
}

/// Converts raw quote units to USD value.
pub fn quote_units_to_usd_signed(
    units: SignedU256,
    decimals: u8,
    is_usd_stable: bool,
    eth_price_usd: Option<f64>,
) -> Option<f64> {
    let denom = if decimals == 6 { 1_000_000u64 } else { 1_000_000_000_000_000_000u64 };
    let value = cpython_int_div_signed(units, denom);
    if is_usd_stable {
        Some(value)
    } else if let Some(eth_price) = eth_price_usd {
        if eth_price > 0.0 {
            Some(value * eth_price)
        } else {
            None
        }
    } else {
        None
    }
}

pub fn quote_units_to_usd_unsigned(
    units: U256,
    decimals: u8,
    is_usd_stable: bool,
    eth_price_usd: Option<f64>,
) -> Option<f64> {
    quote_units_to_usd_signed(SignedU256::from_u256(units), decimals, is_usd_stable, eth_price_usd)
}

/// Computes net profit in USD subtracting gas and taxes.
pub fn compute_net_profit_usd(
    quote: &QuoteResult,
    eth_price_usd: Option<f64>,
    base_fee_wei: u64,
    flashloan_caps: Option<&FlashloanCaps>,
    tax_cost_usd: f64,
    median_gas_used: u64,
) -> NetProfitResult {
    if !quote.ok {
        return NetProfitResult {
            ok: false,
            reason: format!("QUOTE_NOT_OK: {}", quote.reason),
            gross_profit_usd: None,
            gas_cost_usd: None,
            tax_cost_usd: None,
            net_profit_usd: None,
            size_quote_units: quote.size_quote_units,
            size_asset: String::new(),
            flashloan_cap_wei: U256::ZERO,
            within_flashloan_cap: false,
        };
    }

    let is_usdg = quote.tok_quote == USDG_ADDR_BYTES;
    let is_usdc = quote.tok_quote == USDC_ADDR_BYTES;
    let is_weth = quote.tok_quote == WETH_ADDR;
    let is_usd_stable = is_usdg || is_usdc;

    let asset_label = if is_usdg {
        "USDG"
    } else if is_usdc {
        "USDC"
    } else if is_weth {
        "WETH"
    } else {
        return NetProfitResult {
            ok: false,
            reason: format!("UNKNOWN_QUOTE_ASSET: {}", format_address(&quote.tok_quote)),
            gross_profit_usd: None,
            gas_cost_usd: None,
            tax_cost_usd: None,
            net_profit_usd: None,
            size_quote_units: quote.size_quote_units,
            size_asset: String::new(),
            flashloan_cap_wei: U256::ZERO,
            within_flashloan_cap: false,
        };
    };

    let cap_wei = flashloan_caps
        .and_then(|c| c.get(asset_label))
        .unwrap_or(U256::ZERO);
    let within_cap = if cap_wei > U256::ZERO {
        quote.size_quote_units <= cap_wei
    } else {
        true
    };

    let gross_usd = match quote_units_to_usd_signed(
        quote.gross_profit_quote_units,
        quote.tok_quote_decimals,
        is_usd_stable,
        eth_price_usd,
    ) {
        Some(g) => g,
        None => {
            return NetProfitResult {
                ok: false,
                reason: "MISSING_ETH_PRICE: cannot convert gross profit to USD".to_string(),
                gross_profit_usd: None,
                gas_cost_usd: None,
                tax_cost_usd: None,
                net_profit_usd: None,
                size_quote_units: quote.size_quote_units,
                size_asset: asset_label.to_string(),
                flashloan_cap_wei: cap_wei,
                within_flashloan_cap: within_cap,
            }
        }
    };

    let eth_price = match eth_price_usd {
        Some(p) if p > 0.0 => p,
        _ => {
            return NetProfitResult {
                ok: false,
                reason: "MISSING_ETH_PRICE: cannot price gas cost in USD".to_string(),
                gross_profit_usd: None,
                gas_cost_usd: None,
                tax_cost_usd: None,
                net_profit_usd: None,
                size_quote_units: quote.size_quote_units,
                size_asset: asset_label.to_string(),
                flashloan_cap_wei: cap_wei,
                within_flashloan_cap: within_cap,
            }
        }
    };

    // (median_gas_used * base_fee_wei / 1e18) * eth_price_usd
    let gas_product = median_gas_used as u128 * base_fee_wei as u128;
    let gas_cost_usd = (gas_product as f64 / 1e18) * eth_price;
    let net_usd = gross_usd - gas_cost_usd - tax_cost_usd;

    NetProfitResult {
        ok: true,
        reason: "OK".to_string(),
        gross_profit_usd: Some(gross_usd),
        gas_cost_usd: Some(gas_cost_usd),
        tax_cost_usd: Some(tax_cost_usd),
        net_profit_usd: Some(net_usd),
        size_quote_units: quote.size_quote_units,
        size_asset: asset_label.to_string(),
        flashloan_cap_wei: cap_wei,
        within_flashloan_cap: within_cap,
    }
}

/// Margin calculation matching `prescreen_margin_usd`.
pub fn prescreen_margin_usd(size_usd: Option<f64>, m_abs_usd: f64, m_bps: f64) -> f64 {
    let sz = match size_usd {
        Some(s) if s > 0.0 => s,
        _ => 0.0,
    };
    m_abs_usd.max((m_bps / 10000.0) * sz)
}

/// Categorizes drop reason into bucket.
pub fn prescreen_drop_bucket(reason: &str) -> &'static str {
    let r = reason.strip_prefix("HOLDOUT:").unwrap_or(reason);
    if r.contains("UNSUPPORTED_V2_FACTORY") {
        "unsupported_factory"
    } else if r.contains("UNSUPPORTED_V3_VARIANT") {
        "unsupported_v3_variant"
    } else if r.contains("HOOKED") || r.contains("V4_HOOKS") {
        "hooked"
    } else {
        "local_net"
    }
}

/// Checks partial grid for non-real infeasibility reasons.
pub fn partial_grid_reason(grid_evals: &BTreeMap<(u8, U256), GridEval>) -> Option<String> {
    if grid_evals.is_empty() {
        return None;
    }
    for (key, ev) in grid_evals {
        if ev.gross.is_some() || ev.reason == "DIRECTION_PRUNED_BY_MID" {
            continue;
        }
        let is_real = REAL_INFEASIBLE_REASON_MARKERS
            .iter()
            .any(|m| ev.reason.contains(m));
        if is_real {
            continue;
        }
        return Some(format!("({}, {}):{}", key.0, key.1, ev.reason));
    }
    None
}

/// Checks if evaluated optimum is strictly interior.
pub fn is_partial_grid_interior(res: &LocalPrescreenResult) -> bool {
    let (best_dir, best_size) = match (res.best_dir, res.best_size) {
        (Some(d), Some(s)) => (d, s),
        _ => return false,
    };
    if res.grid_evals.is_empty() {
        return false;
    }
    let best_pt = match res.grid_evals.get(&(best_dir, best_size)) {
        Some(p) => p,
        None => return false,
    };
    let base_gross = match res.best_gross {
        Some(g) => g,
        None => match best_pt.gross {
            Some(g) => g,
            None => return false,
        },
    };

    for (&(d, sz), ev) in &res.grid_evals {
        if d != best_dir || sz <= best_size {
            continue;
        }
        let ev_gross = match ev.gross {
            Some(g) => g,
            None => continue,
        };
        let sz_net = res.grid_net_usd.get(&(d, sz)).copied().flatten();
        if let (Some(sz_net_val), Some(best_net_val)) = (sz_net, res.best_net_usd) {
            if sz_net_val < best_net_val {
                return true;
            }
        } else if ev_gross < base_gross {
            return true;
        }
    }
    false
}

/// Pure decision function for `--local-prescreen on`.
pub fn prescreen_decide(
    res: Option<&LocalPrescreenResult>,
    is_hooked: bool,
    hooked_policy: &str,
    min_net_profit_usd: f64,
    m_abs_usd: f64,
    m_bps: f64,
    holdout_pct: f64,
    rng_sample: Option<f64>,
    max_window_age_s: f64,
) -> (String, bool, Option<f64>, f64, String) {
    let margin = m_abs_usd;

    let handle_drop = |drop_reason: String,
                       max_net: Option<f64>,
                       margin: f64|
     -> (String, bool, Option<f64>, f64, String) {
        if holdout_pct > 0.0 {
            if let Some(sample) = rng_sample {
                if sample * 100.0 < holdout_pct {
                    return (
                        "holdout".to_string(),
                        true,
                        max_net,
                        margin,
                        format!("HOLDOUT:{}", drop_reason),
                    );
                }
            }
        }
        ("drop".to_string(), false, max_net, margin, drop_reason)
    };

    if is_hooked {
        if hooked_policy == "drop" {
            return handle_drop("HOOKED_V4_POLICY_DROP".to_string(), None, margin);
        } else {
            return (
                "untrusted_pass".to_string(),
                false,
                None,
                margin,
                "HOOKED_V4_POLICY_PASS".to_string(),
            );
        }
    }

    let prescreen_res = match res {
        Some(r) => r,
        None => {
            return (
                "untrusted_pass".to_string(),
                false,
                None,
                margin,
                "UNTRUSTED:SKIPPED_BUDGET_OR_RATE_LIMIT".to_string(),
            );
        }
    };

    if !prescreen_res.ok {
        let r_str = &prescreen_res.reason;
        if r_str.starts_with("UNSUPPORTED_V2_FACTORY")
            || r_str.starts_with("UNSUPPORTED_V3_VARIANT")
        {
            return handle_drop(format!("DROP_CANDIDATE:{}", r_str), None, margin);
        } else if r_str.starts_with("V4_HOOKS_NONZERO") {
            if hooked_policy == "drop" {
                return handle_drop(format!("HOOKED_V4_POLICY_DROP:{}", r_str), None, margin);
            } else {
                return (
                    "untrusted_pass".to_string(),
                    false,
                    None,
                    margin,
                    format!("HOOKED_V4_POLICY_PASS:{}", r_str),
                );
            }
        } else {
            let err = if r_str.is_empty() {
                "NO_ESTIMATE"
            } else {
                r_str.as_str()
            };
            return (
                "untrusted_pass".to_string(),
                false,
                None,
                margin,
                format!("UNTRUSTED:{}", err),
            );
        }
    }

    if max_window_age_s > 0.0 {
        let mut ages = Vec::new();
        if let Some(a) = prescreen_res.window_age_s_cheap {
            ages.push(a);
        }
        if let Some(a) = prescreen_res.window_age_s_expensive {
            ages.push(a);
        }
        if let Some(&max_age) = ages.iter().max_by(|a, b| a.partial_cmp(b).unwrap()) {
            if max_age > max_window_age_s {
                return (
                    "untrusted_pass".to_string(),
                    false,
                    None,
                    margin,
                    "UNTRUSTED:WINDOW_STALE".to_string(),
                );
            }
        }
    }

    let pg = prescreen_res
        .partial_grid_reason
        .clone()
        .or_else(|| partial_grid_reason(&prescreen_res.grid_evals));
    if pg.is_some() {
        return (
            "untrusted_pass".to_string(),
            false,
            None,
            margin,
            "UNTRUSTED:PARTIAL_GRID".to_string(),
        );
    }

    let mut candidates: Vec<(f64, Option<f64>)> = Vec::new();
    if let Some(d1_net) = prescreen_res.dir1_net_usd {
        candidates.push((d1_net, prescreen_res.dir1_size_usd));
    }
    if let Some(d2_net) = prescreen_res.dir2_net_usd {
        candidates.push((d2_net, prescreen_res.dir2_size_usd));
    }

    if candidates.is_empty() {
        return (
            "untrusted_pass".to_string(),
            false,
            None,
            margin,
            "UNTRUSTED:NO_DIRECTION_NET".to_string(),
        );
    }
    if !candidates.iter().all(|(n, _)| n.is_finite()) {
        return (
            "untrusted_pass".to_string(),
            false,
            None,
            margin,
            "UNTRUSTED:NONFINITE_NET".to_string(),
        );
    }

    let thr = min_net_profit_usd;
    let mut best_pass: Option<(f64, f64)> = None;
    let mut best_any: Option<(f64, f64)> = None;

    for &(net_d, sz_d) in &candidates {
        let m_d = prescreen_margin_usd(
            sz_d.or(prescreen_res.best_size_usd),
            m_abs_usd,
            m_bps,
        );
        if best_any.is_none() || net_d > best_any.unwrap().0 {
            best_any = Some((net_d, m_d));
        }
        if net_d >= thr - m_d && (best_pass.is_none() || net_d > best_pass.unwrap().0) {
            best_pass = Some((net_d, m_d));
        }
    }

    if let Some(bp) = best_pass {
        return ("pass".to_string(), false, Some(bp.0), bp.1, "OK".to_string());
    }

    let (any_net, any_m) = best_any.unwrap();
    let max_net = Some(any_net);
    let final_margin = any_m;
    let drop_reason = format!(
        "LOCAL_NET_BELOW_THRESHOLD:net={:.6}<thr={:.6}-margin={:.6}",
        any_net, thr, final_margin
    );

    handle_drop(drop_reason, max_net, final_margin)
}

/// Pure-local two-direction arbitrage estimation matching `local_prescreen_estimate`.
#[allow(clippy::too_many_arguments)]
pub fn local_prescreen_estimate(
    signal: &MispriceSignal,
    pool_meta_cheap: &PoolQuoteMeta,
    pool_meta_expensive: &PoolQuoteMeta,
    pool_states: &HashMap<PoolId, PoolState>,
    local_windows: &HashMap<String, LocalTickWindow>,
    eth_price_usd: Option<f64>,
    flashloan_caps: Option<&FlashloanCaps>,
    v2_fee_table: Option<&V2FeeTable>,
    tax_probe_cache: Option<&CachedTaxStatus>,
    base_fee_wei: Option<u64>,
    median_gas_used: Option<u64>,
    _min_net_profit_usd: f64,
    prune_directions: bool,
    unsupported_v3_variants: Option<&UnsupportedV3Variants>,
    word_boundary_steps: bool,
    clock: &dyn Clock,
) -> LocalPrescreenResult {
    local_prescreen_estimate_with_v2_cache(signal, pool_meta_cheap, pool_meta_expensive, pool_states, local_windows, eth_price_usd, flashloan_caps, v2_fee_table, tax_probe_cache, base_fee_wei, median_gas_used, _min_net_profit_usd, prune_directions, unsupported_v3_variants, word_boundary_steps, clock, None)
}

pub fn local_prescreen_estimate_with_v2_cache(
    signal: &MispriceSignal,
    pool_meta_cheap: &PoolQuoteMeta,
    pool_meta_expensive: &PoolQuoteMeta,
    pool_states: &HashMap<PoolId, PoolState>,
    local_windows: &HashMap<String, LocalTickWindow>,
    eth_price_usd: Option<f64>,
    flashloan_caps: Option<&FlashloanCaps>,
    v2_fee_table: Option<&V2FeeTable>,
    tax_probe_cache: Option<&CachedTaxStatus>,
    base_fee_wei: Option<u64>,
    median_gas_used: Option<u64>,
    _min_net_profit_usd: f64,
    prune_directions: bool,
    unsupported_v3_variants: Option<&UnsupportedV3Variants>,
    word_boundary_steps: bool,
    clock: &dyn Clock,
    mut v2_cache: Option<&mut crate::v2_quote_cache::V2QuoteCache>,
) -> LocalPrescreenResult {
    let t0 = clock.perf_counter_ns();
    let elapsed = |t0: u64| -> f64 { ((clock.perf_counter_ns() - t0) as f64) / 1e6 };

    let pair = signal.pair;
    let (tok_quote, decimals) = if pair.0 == USDG_ADDR_BYTES || pair.1 == USDG_ADDR_BYTES {
        (USDG_ADDR_BYTES, 6u8)
    } else if pair.0 == USDC_ADDR_BYTES || pair.1 == USDC_ADDR_BYTES {
        (USDC_ADDR_BYTES, 6u8)
    } else if pair.0 == WETH_ADDR || pair.1 == WETH_ADDR {
        (WETH_ADDR, 18u8)
    } else {
        return LocalPrescreenResult {
            ok: false,
            reason: "UNPRICED_TOKEN_PAIR".to_string(),
            latency_ms: elapsed(t0),
            dir1_ok: false,
            dir1_size: None,
            dir1_size_usd: None,
            dir1_amount_out: None,
            dir1_gross: None,
            dir1_gross_usd: None,
            dir1_net_usd: None,
            dir2_ok: false,
            dir2_size: None,
            dir2_size_usd: None,
            dir2_amount_out: None,
            dir2_gross: None,
            dir2_gross_usd: None,
            dir2_net_usd: None,
            best_dir: None,
            best_size: None,
            best_size_usd: None,
            best_gross: None,
            best_gross_usd: None,
            best_net_usd: None,
            grid_evals: BTreeMap::new(),
            grid_net_usd: BTreeMap::new(),
            tax_status: "UNKNOWN".to_string(),
            tax_cost_usd: 0.0,
            block_cheap: None,
            block_expensive: None,
            window_last_refresh_block_cheap: None,
            window_last_refresh_block_expensive: None,
            window_age_s_cheap: None,
            window_age_s_expensive: None,
            window_pinned_cheap: None,
            window_pinned_expensive: None,
            grid_leg_info: BTreeMap::new(),
            window_n_ticks_cheap: None,
            window_n_ticks_expensive: None,
            partial_grid_reason: None,
            best_quote: None,
        };
    };

    let tok_base = if pair.1 == tok_quote {
        pair.0
    } else {
        pair.1
    };
    let asset_label = if tok_quote == USDG_ADDR_BYTES {
        "USDG"
    } else if tok_quote == USDC_ADDR_BYTES {
        "USDC"
    } else {
        "WETH"
    };
    let cap = flashloan_caps.and_then(|c| c.get(asset_label));

    let state_cheap = pool_states.get(&signal.pool_cheap);
    let state_expensive = pool_states.get(&signal.pool_expensive);
    let block_c = state_cheap.map(|s| s.block_number);
    let block_e = state_expensive.map(|s| s.block_number);

    let is_v3_c = pool_meta_cheap.is_v3;
    let is_v4_c = pool_meta_cheap.is_v4;
    let is_v3_e = pool_meta_expensive.is_v3;
    let is_v4_e = pool_meta_expensive.is_v4;

    let win_c = if is_v3_c || is_v4_c {
        local_windows.get(&signal.pool_cheap.to_hex().to_lowercase())
    } else {
        None
    };
    let win_e = if is_v3_e || is_v4_e {
        local_windows.get(&signal.pool_expensive.to_hex().to_lowercase())
    } else {
        None
    };

    let (lrb_c, age_c, pin_c) = match win_c {
        Some(w) => w.provenance(clock),
        None => (None, None, None),
    };
    let (lrb_e, age_e, pin_e) = match win_e {
        Some(w) => w.provenance(clock),
        None => (None, None, None),
    };
    let nt_c = win_c.map(|w| w.ticks.len());
    let nt_e = win_e.map(|w| w.ticks.len());

    let fail = |reason: String,
                tax_status: String,
                grid: Option<BTreeMap<(u8, U256), GridEval>>|
     -> LocalPrescreenResult {
        LocalPrescreenResult {
            ok: false,
            reason,
            latency_ms: elapsed(t0),
            dir1_ok: false,
            dir1_size: None,
            dir1_size_usd: None,
            dir1_amount_out: None,
            dir1_gross: None,
            dir1_gross_usd: None,
            dir1_net_usd: None,
            dir2_ok: false,
            dir2_size: None,
            dir2_size_usd: None,
            dir2_amount_out: None,
            dir2_gross: None,
            dir2_gross_usd: None,
            dir2_net_usd: None,
            best_dir: None,
            best_size: None,
            best_size_usd: None,
            best_gross: None,
            best_gross_usd: None,
            best_net_usd: None,
            grid_evals: grid.unwrap_or_default(),
            grid_net_usd: BTreeMap::new(),
            tax_status,
            tax_cost_usd: 0.0,
            block_cheap: block_c,
            block_expensive: block_e,
            window_last_refresh_block_cheap: lrb_c,
            window_last_refresh_block_expensive: lrb_e,
            window_age_s_cheap: age_c,
            window_age_s_expensive: age_e,
            window_pinned_cheap: pin_c,
            window_pinned_expensive: pin_e,
            grid_leg_info: BTreeMap::new(),
            window_n_ticks_cheap: nt_c,
            window_n_ticks_expensive: nt_e,
            partial_grid_reason: None,
            best_quote: None,
        }
    };

    let (state_cheap, state_expensive) = match (state_cheap, state_expensive) {
        (Some(sc), Some(se)) => (sc, se),
        _ => return fail("MISSING_POOL_STATE".to_string(), "UNKNOWN".to_string(), None),
    };

    if is_v4_c && v4_hooks_nonzero(pool_meta_cheap) {
        return fail(
            "V4_HOOKS_NONZERO:cheap".to_string(),
            "UNKNOWN".to_string(),
            None,
        );
    }
    if is_v4_e && v4_hooks_nonzero(pool_meta_expensive) {
        return fail(
            "V4_HOOKS_NONZERO:expensive".to_string(),
            "UNKNOWN".to_string(),
            None,
        );
    }

    // Check unsupported V2 factory
    for (side, meta, v3, v4) in [
        ("cheap", pool_meta_cheap, is_v3_c, is_v4_c),
        ("expensive", pool_meta_expensive, is_v3_e, is_v4_e),
    ] {
        if !v3 && !v4 {
            let fee = resolve_v2_fee_quote(meta, v2_fee_table);
            if fee.ok && fee.fee_numerator == 0 && !fee.source.starts_with("v2_fee_table.toml") {
                let factory = meta
                    .factory
                    .map(|f| format_address(&f))
                    .unwrap_or_else(|| "UNKNOWN".to_string());
                return fail(
                    format!("UNSUPPORTED_V2_FACTORY:{side}:{factory}:FEE0_NOT_IN_V2_FEE_TABLE"),
                    "UNKNOWN".to_string(),
                    None,
                );
            }
        }
    }

    // Check unsupported V3 variants
    if let Some(uv3) = unsupported_v3_variants {
        for (side, meta) in [
            ("cheap", pool_meta_cheap),
            ("expensive", pool_meta_expensive),
        ] {
            if let Some(hit) = uv3.match_meta(meta) {
                return fail(
                    format!("UNSUPPORTED_V3_VARIANT:{side}:{hit}"),
                    "UNKNOWN".to_string(),
                    None,
                );
            }
        }
    }

    // Check unverified V2 fee
    for (side, meta, v3, v4) in [
        ("cheap", pool_meta_cheap, is_v3_c, is_v4_c),
        ("expensive", pool_meta_expensive, is_v3_e, is_v4_e),
    ] {
        if !v3 && !v4 {
            let fee = resolve_v2_fee_quote(meta, v2_fee_table);
            if !fee.ok || !fee.verified {
                let r = if !fee.ok {
                    fee.reason
                } else {
                    format!("UNVERIFIED({})", fee.source)
                };
                return fail(
                    format!("UNVERIFIED_V2_FEE:{side}:{r}"),
                    "UNKNOWN".to_string(),
                    None,
                );
            }
        }
    }

    // Check local tick windows initialized
    for (side, is_tick_pool, win) in [
        ("cheap", is_v3_c || is_v4_c, win_c),
        ("expensive", is_v3_e || is_v4_e, win_e),
    ] {
        if is_tick_pool {
            let initialized = win.map(|w| w.initialized).unwrap_or(false);
            if !initialized {
                let r = win
                    .map(|w| w.init_reason.as_str())
                    .unwrap_or("NO_LOCAL_TICK_WINDOW");
                return fail(
                    format!("LOCAL_STATE_NOT_INITIALIZED:{side}:{r}"),
                    "UNKNOWN".to_string(),
                    None,
                );
            }
        }
    }

    let base_fee_wei = match base_fee_wei {
        Some(b) => b,
        None => return fail("MISSING_BASE_FEE".to_string(), "UNKNOWN".to_string(), None),
    };
    let eth_price_usd = match eth_price_usd {
        Some(p) if p > 0.0 => p,
        _ => return fail("MISSING_ETH_PRICE".to_string(), "UNKNOWN".to_string(), None),
    };
    let gas_units = median_gas_used.unwrap_or(DEFAULT_MEDIAN_GAS_USED);

    let (tax_status, tax_deficit_bps) = match tax_probe_cache {
        Some(tc) if tc.status == "KNOWN" => ("KNOWN".to_string(), tc.total_deficit_bps()),
        Some(tc) => (tc.status.clone(), 0.0),
        None => ("UNKNOWN".to_string(), 0.0),
    };

    let candidate_units: Vec<U256> = if decimals == 6 {
        AMOUNT_GRID_USDG
            .iter()
            .map(|&s| U256::from(s) * U256::from(1_000_000u64))
            .collect()
    } else {
        AMOUNT_GRID_USDG
            .iter()
            .map(|&s| {
                let f = (s as f64 / eth_price_usd) * 1e18;
                f64_to_u256_floor(f)
            })
            .collect()
    };

    let amounts_in: Vec<U256> = candidate_units
        .into_iter()
        .filter(|&a| match cap {
            Some(c) => a <= c,
            None => true,
        })
        .collect();

    if amounts_in.is_empty() {
        return fail("FLASHLOAN_CAP_TOO_LOW".to_string(), tax_status, None);
    }

    let mut grid_evals: BTreeMap<(u8, U256), GridEval> = BTreeMap::new();
    let mut grid_net_usd: BTreeMap<(u8, U256), Option<f64>> = BTreeMap::new();
    let mut grid_leg_info: BTreeMap<(u8, U256), GridLegInfo> = BTreeMap::new();
    let mut fail_reasons: Vec<(String, usize)> = Vec::new();

    let mut two_leg = |amount_in: U256, dir_idx: u8| -> QuoteResult {
        let calculate = || {
        let mut info = Some(GridLegInfo::default());
        let (q, _) = local_quote_two_leg(
            tok_quote,
            tok_base,
            amount_in,
            pool_meta_cheap,
            pool_meta_expensive,
            state_cheap,
            state_expensive,
            local_windows,
            v2_fee_table,
            decimals,
            dir_idx,
            &mut info,
            word_boundary_steps,
            clock,
        );
        (q, info.unwrap_or_default())
        };
        let (q, info) = if let Some(cache) = v2_cache.as_deref_mut() {
            cache.get_or_compute(pool_meta_cheap, pool_meta_expensive, state_cheap, state_expensive, v2_fee_table,
                crate::v2_quote_cache::ArithmeticKey {quote:tok_quote,base:tok_base,amount:amount_in,decimals, direction:dir_idx,word_steps:word_boundary_steps}, calculate)
        } else {calculate()};
        if q.ok {grid_leg_info.insert((dir_idx, amount_in), info);}
        q
    };

    let is_usd_stable = decimals == 6;

    let eval_dir = |dir_idx: u8,
                    amounts_in: &[U256],
                    grid_evals: &mut BTreeMap<(u8, U256), GridEval>,
                    grid_net_usd: &mut BTreeMap<(u8, U256), Option<f64>>,
                    fail_reasons: &mut Vec<(String, usize)>,
                    two_leg: &mut dyn FnMut(U256, u8) -> QuoteResult|
     -> Option<(QuoteResult, Option<f64>, Option<f64>, Option<f64>, f64)> {
        let mut best_q: Option<QuoteResult> = None;
        let mut best_gross: Option<SignedU256> = None;

        for &amt in amounts_in {
            let q = two_leg(amt, dir_idx);
            if q.ok {
                grid_evals.insert(
                    (dir_idx, amt),
                    GridEval {
                        gross: Some(q.gross_profit_quote_units),
                        leg1_out: Some(q.leg1_out),
                        leg2_out: Some(q.leg2_out),
                        reason: "OK".to_string(),
                    },
                );
                let sz_usd = quote_units_to_usd_unsigned(
                    q.size_quote_units,
                    decimals,
                    is_usd_stable,
                    Some(eth_price_usd),
                );
                let tx_cost = sz_usd
                    .map(|s| s * (tax_deficit_bps / 10000.0))
                    .unwrap_or(0.0);
                let nr = compute_net_profit_usd(
                    &q,
                    Some(eth_price_usd),
                    base_fee_wei,
                    flashloan_caps,
                    tx_cost,
                    gas_units,
                );
                if nr.ok {
                    grid_net_usd.insert((dir_idx, amt), nr.net_profit_usd);
                }
                if best_gross.is_none() || q.gross_profit_quote_units > best_gross.unwrap() {
                    best_gross = Some(q.gross_profit_quote_units);
                    best_q = Some(q);
                }
            } else {
                grid_evals.insert(
                    (dir_idx, amt),
                    GridEval {
                        gross: None,
                        leg1_out: None,
                        leg2_out: None,
                        reason: q.reason.clone(),
                    },
                );
                if let Some(pos) = fail_reasons.iter().position(|(r, _)| *r == q.reason) {
                    fail_reasons[pos].1 += 1;
                } else {
                    fail_reasons.push((q.reason.clone(), 1));
                }
            }
        }

        let bq = best_q?;
        let size_usd = quote_units_to_usd_unsigned(
            bq.size_quote_units,
            decimals,
            is_usd_stable,
            Some(eth_price_usd),
        );
        let gross_usd = quote_units_to_usd_signed(
            bq.gross_profit_quote_units,
            decimals,
            is_usd_stable,
            Some(eth_price_usd),
        );
        let tax_cost = size_usd
            .map(|s| s * (tax_deficit_bps / 10000.0))
            .unwrap_or(0.0);
        let net_res = compute_net_profit_usd(
            &bq,
            Some(eth_price_usd),
            base_fee_wei,
            flashloan_caps,
            tax_cost,
            gas_units,
        );
        let net_usd = if net_res.ok {
            net_res.net_profit_usd
        } else {
            None
        };
        Some((bq, size_usd, gross_usd, net_usd, tax_cost))
    };

    let dirs_to_eval = if prune_directions {
        let p_dirs = promising_directions(
            tok_quote,
            tok_base,
            pool_meta_cheap,
            pool_meta_expensive,
            state_cheap,
            state_expensive,
            win_c,
            win_e,
            v2_fee_table,
        );
        for d in [1u8, 2u8] {
            if !p_dirs.contains(&d) {
                for &amt in &amounts_in {
                    grid_evals.insert(
                        (d, amt),
                        GridEval {
                            gross: None,
                            leg1_out: None,
                            leg2_out: None,
                            reason: "DIRECTION_PRUNED_BY_MID".to_string(),
                        },
                    );
                }
            }
        }
        p_dirs
    } else {
        vec![1, 2]
    };

    let r1 = if dirs_to_eval.contains(&1) {
        eval_dir(
            1,
            &amounts_in,
            &mut grid_evals,
            &mut grid_net_usd,
            &mut fail_reasons,
            &mut two_leg,
        )
    } else {
        None
    };

    let r2 = if dirs_to_eval.contains(&2) {
        eval_dir(
            2,
            &amounts_in,
            &mut grid_evals,
            &mut grid_net_usd,
            &mut fail_reasons,
            &mut two_leg,
        )
    } else {
        None
    };

    if r1.is_none() && r2.is_none() {
        let mut top_reason = "NO_POINT".to_string();
        let mut max_count = 0usize;
        for (r, count) in &fail_reasons {
            if *count > max_count {
                max_count = *count;
                top_reason = r.clone();
            }
        }
        return fail(
            format!("NO_FEASIBLE_SIZE_FOUND:{top_reason}"),
            tax_status,
            Some(grid_evals),
        );
    }

    let (best_dir, best) = match (&r1, &r2) {
        (Some(r1_val), Some(r2_val)) => {
            if r2_val.0.gross_profit_quote_units > r1_val.0.gross_profit_quote_units {
                (2u8, r2_val)
            } else {
                (1u8, r1_val)
            }
        }
        (Some(r1_val), None) => (1u8, r1_val),
        (None, Some(r2_val)) => (2u8, r2_val),
        (None, None) => unreachable!(),
    };

    let (bq, b_size_usd, b_gross_usd, b_net_usd, b_tax) = best;

    let pg_reason = partial_grid_reason(&grid_evals);

    LocalPrescreenResult {
        ok: true,
        reason: "OK".to_string(),
        latency_ms: elapsed(t0),
        dir1_ok: r1.is_some(),
        dir1_size: r1.as_ref().map(|r| r.0.size_quote_units),
        dir1_size_usd: r1.as_ref().and_then(|r| r.1),
        dir1_amount_out: r1.as_ref().map(|r| r.0.leg2_out),
        dir1_gross: r1.as_ref().map(|r| r.0.gross_profit_quote_units),
        dir1_gross_usd: r1.as_ref().and_then(|r| r.2),
        dir1_net_usd: r1.as_ref().and_then(|r| r.3),
        dir2_ok: r2.is_some(),
        dir2_size: r2.as_ref().map(|r| r.0.size_quote_units),
        dir2_size_usd: r2.as_ref().and_then(|r| r.1),
        dir2_amount_out: r2.as_ref().map(|r| r.0.leg2_out),
        dir2_gross: r2.as_ref().map(|r| r.0.gross_profit_quote_units),
        dir2_gross_usd: r2.as_ref().and_then(|r| r.2),
        dir2_net_usd: r2.as_ref().and_then(|r| r.3),
        best_dir: Some(best_dir),
        best_size: Some(bq.size_quote_units),
        best_size_usd: *b_size_usd,
        best_gross: Some(bq.gross_profit_quote_units),
        best_gross_usd: *b_gross_usd,
        best_net_usd: *b_net_usd,
        grid_evals,
        grid_net_usd,
        tax_status,
        tax_cost_usd: *b_tax,
        block_cheap: block_c,
        block_expensive: block_e,
        window_last_refresh_block_cheap: lrb_c,
        window_last_refresh_block_expensive: lrb_e,
        window_age_s_cheap: age_c,
        window_age_s_expensive: age_e,
        window_pinned_cheap: pin_c,
        window_pinned_expensive: pin_e,
        grid_leg_info,
        window_n_ticks_cheap: nt_c,
        window_n_ticks_expensive: nt_e,
        partial_grid_reason: pg_reason,
        best_quote: Some(bq.clone()),
    }
}
