//! Adapts a Pipeline ShadowOrder JSON into SubmitInput for rh_submit.
//!
//! Follows Python `tools/live/live_runner.py` and `tools/live/live_submit_adapter.py` at 8eef5af:
//! - Pool whitelist check on legA and legB.
//! - Extracts size, flashloan, minProfit, gas_limit, max_fee, deadlines.
//! - Resolves quote_block, l2_head_block, wall clock now_unix, gas price, eth_usd, quote_token_usd.

use crate::pool_whitelist::PoolWhitelist;
use rh_submit::SubmitInput;
use serde_json::Value;

pub const WETH_ADDRESS: &str = "0x82af49447d8a07e3bd95bd0d56f35241523fbab1";

#[derive(Debug, Clone)]
pub struct OrderAdapterConfig {
    pub max_fee_multiplier: f64,
    pub default_gas_limit: u64,
    pub max_quote_lag_blocks: u64,
}

impl Default for OrderAdapterConfig {
    fn default() -> Self {
        Self {
            max_fee_multiplier: 2.0,
            default_gas_limit: 500_000,
            max_quote_lag_blocks: 100,
        }
    }
}

/// Extracts quote block from order Value.
pub fn extract_quote_block(order: &Value) -> Option<u64> {
    if let Some(qb) = order.get("quote_block").and_then(|v| v.as_u64()) {
        return Some(qb);
    }
    if let Some(sb) = order.get("signal_block_number").and_then(|v| v.as_u64()) {
        return Some(sb);
    }
    if let Some(tb) = order
        .get("arb_plan")
        .and_then(|p| p.get("target_block"))
        .and_then(|v| v.as_u64())
    {
        return Some(tb);
    }
    None
}

/// Adapts a Pipeline shadow order JSON to a SubmitInput.
/// Enforces pool whitelist before creating the input.
pub fn order_to_submit_input(
    order: &Value,
    current_head: u64,
    now_unix: f64,
    current_gas_price: u128,
    whitelist: Option<&PoolWhitelist>,
    adapter_cfg: &OrderAdapterConfig,
    plan_cfg_json: &Value,
    nonce: u64,
) -> Result<SubmitInput, String> {
    // 1. Verify pool whitelist if present
    let arb_plan = order
        .get("arb_plan")
        .ok_or_else(|| "missing 'arb_plan' in order".to_string())?;

    let leg_a = arb_plan
        .get("legA")
        .and_then(|v| v.as_str())
        .ok_or_else(|| "missing legA in arb_plan".to_string())?;
    let leg_b = arb_plan
        .get("legB")
        .and_then(|v| v.as_str())
        .ok_or_else(|| "missing legB in arb_plan".to_string())?;

    if let Some(wl) = whitelist {
        wl.check_legs(leg_a, leg_b)?;
    }

    // 2. Extract quote block
    let quote_block = extract_quote_block(order).unwrap_or(current_head);

    // Fail closed if quote_block is too far behind current head
    if current_head > quote_block && (current_head - quote_block) > adapter_cfg.max_quote_lag_blocks {
        return Err(format!(
            "quote block {} is too far behind head {} (lag {} > max {})",
            quote_block,
            current_head,
            current_head - quote_block,
            adapter_cfg.max_quote_lag_blocks
        ));
    }

    let l2_head_block = current_head.max(quote_block);

    // 3. Extract prices
    let eth_usd = order
        .get("eth_price_usd_used")
        .and_then(|v| v.as_f64())
        .or_else(|| order.get("eth_usd").and_then(|v| v.as_f64()))
        .unwrap_or(3000.0);

    let token_quote = arb_plan
        .get("tokenQuote")
        .and_then(|v| v.as_str())
        .unwrap_or("");

    let quote_token_usd = if token_quote.eq_ignore_ascii_case(WETH_ADDRESS) {
        eth_usd
    } else {
        1.0
    };

    // 4. Gas and fees
    let gas_price_wei = order
        .get("gas_price_wei_used")
        .and_then(|v| v.as_u64().map(|n| n as u128))
        .or_else(|| order.get("gas_price_wei").and_then(|v| v.as_u64().map(|n| n as u128)))
        .unwrap_or(current_gas_price);

    let gas_limit = order
        .get("gas_limit_est")
        .and_then(|v| v.as_u64())
        .or_else(|| order.get("gas_limit").and_then(|v| v.as_u64()))
        .unwrap_or(adapter_cfg.default_gas_limit);

    let max_fee_per_gas = ((gas_price_wei as f64) * adapter_cfg.max_fee_multiplier).ceil() as u128;
    let max_priority_fee_per_gas = 0u128;

    let min_profit_floor = order
        .get("min_profit_floor")
        .and_then(|v| v.as_u64().map(|n| n as u128));

    Ok(SubmitInput {
        order: order.clone(),
        l2_head_block,
        now_unix,
        gas_price_wei,
        eth_usd,
        quote_token_usd,
        gas_limit,
        nonce,
        max_fee_per_gas,
        max_priority_fee_per_gas,
        config: plan_cfg_json.clone(),
        min_profit_floor,
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn test_order_to_submit_input_whitelist_pass() {
        let order = json!({
            "quote_block": 1000,
            "eth_price_usd_used": 3200.0,
            "arb_plan": {
                "tokenQuote": WETH_ADDRESS,
                "tokenBase": "0x0bd7d308f8e1639fab988df18a8011f41eacad73",
                "legA": "0x00000000000000000000000000000000000000000000000000000000000000020000000000000000000000001111111111111111111111111111111111111111000000000000000000000000000000000000000000000000000000000000001e",
                "legB": "0x000000000000000000000000000000000000000000000000000000000000000200000000000000000000000022222222222222222222222222222222222222220000000000000000000000000000000000000000000000000000000000000019"
            }
        });

        let wl_content = json!(["0x1111111111111111111111111111111111111111", "0x2222222222222222222222222222222222222222"]).to_string();
        let wl = PoolWhitelist::parse_str(&wl_content).unwrap();

        let cfg = OrderAdapterConfig::default();
        let plan_cfg = json!({});
        let input = order_to_submit_input(
            &order,
            1005,
            1700000000.0,
            100_000_000,
            Some(&wl),
            &cfg,
            &plan_cfg,
            1,
        )
        .unwrap();

        assert_eq!(input.l2_head_block, 1005);
        assert_eq!(input.eth_usd, 3200.0);
        assert_eq!(input.quote_token_usd, 3200.0);
        assert_eq!(input.nonce, 1);
        assert_eq!(input.max_fee_per_gas, 200_000_000);
    }

    #[test]
    fn test_order_to_submit_input_whitelist_refusal() {
        let order = json!({
            "quote_block": 1000,
            "arb_plan": {
                "tokenQuote": WETH_ADDRESS,
                "tokenBase": "0x0bd7d308f8e1639fab988df18a8011f41eacad73",
                "legA": "0x00000000000000000000000000000000000000000000000000000000000000020000000000000000000000003333333333333333333333333333333333333333000000000000000000000000000000000000000000000000000000000000001e",
                "legB": "0x000000000000000000000000000000000000000000000000000000000000000200000000000000000000000022222222222222222222222222222222222222220000000000000000000000000000000000000000000000000000000000000019"
            }
        });

        let wl_content = json!(["0x1111111111111111111111111111111111111111", "0x2222222222222222222222222222222222222222"]).to_string();
        let wl = PoolWhitelist::parse_str(&wl_content).unwrap();

        let cfg = OrderAdapterConfig::default();
        let plan_cfg = json!({});
        let err = order_to_submit_input(
            &order,
            1005,
            1700000000.0,
            100_000_000,
            Some(&wl),
            &cfg,
            &plan_cfg,
            1,
        )
        .unwrap_err();

        assert_eq!(err, "legA pool is not whitelisted");
    }
}
