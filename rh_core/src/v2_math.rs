//! V2 constant-product AMM math and fee resolution.
//! Bit-exact port of `tools/shadow/amm_math/v2_math.py` and `tools/v2_quote_adapter.py`.

use crate::types::{format_address, PoolMeta};
use ruint::aliases::U256;
use ruint::Uint;
use serde::{Deserialize, Serialize};
use std::collections::HashMap;
use std::path::Path;

/// Intermediate integer precision (1024 bits) to guarantee zero-overflow
/// in Uniswap V2 getAmountOut formula when computing with U256::MAX amounts.
type U1024 = Uint<1024, 16>;

#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct V2FeeResolution {
    pub ok: bool,
    pub reason: String,
    pub fee_numerator: u32,
    pub fee_denominator: u32,
    pub source: String,
    pub verified: bool,
}

impl Default for V2FeeResolution {
    fn default() -> Self {
        Self {
            ok: false,
            reason: String::new(),
            fee_numerator: 0,
            fee_denominator: 1_000_000,
            source: String::new(),
            verified: false,
        }
    }
}

#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct V2FeeTableEntry {
    pub fee_numerator: u32,
    pub fee_denominator: u32,
    pub source: String,
    pub verified: bool,
}

#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct V2FeeTable {
    pub factories: HashMap<[u8; 20], V2FeeTableEntry>,
}

#[derive(Deserialize)]
struct TomlEntry {
    fee_numerator: Option<i64>,
    fee_denominator: Option<i64>,
    source: Option<String>,
    #[serde(default)]
    verified: bool,
}

#[derive(Deserialize)]
struct TomlFile {
    #[serde(default)]
    factories: HashMap<String, TomlEntry>,
}

impl V2FeeTable {
    pub fn new() -> Self {
        Self {
            factories: HashMap::new(),
        }
    }

    /// Loads and validates a TOML string matching `config/v2_fee_table.toml`.
    pub fn load_from_str(s: &str) -> Result<Self, String> {
        let parsed: TomlFile = toml::from_str(s).map_err(|e| format!("TOML parse error: {}", e))?;
        let mut factories = HashMap::new();
        for (raw_addr, entry) in parsed.factories {
            let norm_addr = raw_addr.trim().to_lowercase();
            if !norm_addr.starts_with("0x") || norm_addr.len() != 42 {
                continue;
            }
            let addr_bytes = match hex::decode(&norm_addr[2..]) {
                Ok(b) if b.len() == 20 => {
                    let mut a = [0u8; 20];
                    a.copy_from_slice(&b);
                    a
                }
                _ => continue,
            };

            let num = match entry.fee_numerator {
                Some(n) if n >= 0 => n as u32,
                _ => continue,
            };
            let den = match entry.fee_denominator {
                Some(d) if d > 0 => d as u32,
                _ => continue,
            };
            if num >= den {
                continue;
            }
            let source = match entry.source {
                Some(s) if !s.trim().is_empty() => s.trim().to_string(),
                _ => continue,
            };

            factories.insert(
                addr_bytes,
                V2FeeTableEntry {
                    fee_numerator: num,
                    fee_denominator: den,
                    source,
                    verified: entry.verified,
                },
            );
        }
        Ok(Self { factories })
    }

    /// Loads fee table from file.
    pub fn load_from_file(path: impl AsRef<Path>) -> Result<Self, String> {
        let content = std::fs::read_to_string(path).map_err(|e| format!("File read error: {}", e))?;
        Self::load_from_str(&content)
    }

    /// Default bundled fee table from `config/v2_fee_table.toml`.
    pub fn default_table() -> Self {
        const DEFAULT_TOML: &str = include_str!("../../config/v2_fee_table.toml");
        Self::load_from_str(DEFAULT_TOML).unwrap_or_default()
    }
}

/// Resolves V2 fee parameters for a pool given its metadata and an optional fee table.
/// Replicates Python's `resolve_v2_fee` verbatim.
pub fn resolve_v2_fee(
    pool_meta: &PoolMeta,
    fee_table: Option<&V2FeeTable>,
) -> V2FeeResolution {
    let factory_addr = pool_meta.factory;
    let factory_str = factory_addr
        .map(|a| format_address(&a))
        .unwrap_or_else(|| "UNKNOWN".to_string());

    if let (Some(factory), Some(table)) = (factory_addr, fee_table) {
        if let Some(entry) = table.factories.get(&factory) {
            return V2FeeResolution {
                ok: true,
                reason: "OK".to_string(),
                fee_numerator: entry.fee_numerator,
                fee_denominator: entry.fee_denominator,
                source: format!(
                    "v2_fee_table.toml:{}(verified={})",
                    factory_str,
                    if entry.verified { "True" } else { "False" }
                ),
                verified: entry.verified,
            };
        }
    }

    if let Some(registry_fee_bps) = pool_meta.fee {
        if registry_fee_bps < 10_000 {
            return V2FeeResolution {
                ok: true,
                reason: "OK".to_string(),
                fee_numerator: registry_fee_bps,
                fee_denominator: 10_000,
                source: format!(
                    "pool_registry.json.fee={}bps (factory {} not in v2_fee_table.toml)",
                    registry_fee_bps, factory_str
                ),
                verified: false,
            };
        }
    }

    V2FeeResolution {
        ok: false,
        reason: format!(
            "UNSUPPORTED_V2_FEE_UNKNOWN: factory={} not in v2_fee_table.toml and pool_registry.json has no usable fee field",
            factory_str
        ),
        fee_numerator: 0,
        fee_denominator: 1_000_000,
        source: String::new(),
        verified: false,
    }
}

/// Computes exact UniswapV2Library.getAmountOut integer formula:
///   amountInWithFee = amountIn * (fee_denominator - fee_numerator)
///   out = (amountInWithFee * reserveOut) // (reserveIn * fee_denominator + amountInWithFee)
///
/// Preconditions:
///   amount_in > 0, reserve_in > 0, reserve_out > 0
///   fee_denominator > 0, 0 <= fee_numerator < fee_denominator
pub fn compute_v2_amount_out(
    amount_in: U256,
    reserve_in: U256,
    reserve_out: U256,
    fee_numerator: u32,
    fee_denominator: u32,
) -> Result<U256, &'static str> {
    if amount_in.is_zero() || reserve_in.is_zero() || reserve_out.is_zero() {
        return Ok(U256::ZERO);
    }
    if fee_denominator == 0 || fee_numerator >= fee_denominator {
        return Err("Invalid fee parameters");
    }

    let a_in = U1024::from(amount_in);
    let r_in = U1024::from(reserve_in);
    let r_out = U1024::from(reserve_out);
    let f_num = U1024::from(fee_numerator);
    let f_den = U1024::from(fee_denominator);

    let fee_factor = f_den - f_num;
    let amount_in_with_fee = a_in * fee_factor;
    let numerator = amount_in_with_fee * r_out;
    let denominator = (r_in * f_den) + amount_in_with_fee;

    if denominator.is_zero() {
        return Ok(U256::ZERO);
    }

    let out = numerator / denominator;
    // out <= reserve_out always holds, so out fits in U256
    Ok(U256::from_limbs([
        out.as_limbs()[0],
        out.as_limbs()[1],
        out.as_limbs()[2],
        out.as_limbs()[3],
    ]))
}

/// High-level V2 amount out using a resolved fee.
pub fn get_v2_amount_out(
    amount_in: U256,
    reserve_in: U256,
    reserve_out: U256,
    fee: &V2FeeResolution,
) -> Result<U256, String> {
    if !fee.ok {
        return Err(fee.reason.clone());
    }
    compute_v2_amount_out(
        amount_in,
        reserve_in,
        reserve_out,
        fee.fee_numerator,
        fee.fee_denominator,
    )
    .map_err(|e| e.to_string())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_compute_v2_amount_out_basic() {
        // 1 ETH in (1e18), reserves 1000 ETH (1000e18) / 4000 DAI (4000e18), 30 bps fee (30/10000)
        let amount_in = U256::from(10).pow(U256::from(18));
        let reserve_in = U256::from(1000) * amount_in;
        let reserve_out = U256::from(4000) * amount_in;
        let out = compute_v2_amount_out(amount_in, reserve_in, reserve_out, 30, 10000).unwrap();
        // 1 * 9970 * 4000 / (1000 * 10000 + 1 * 9970) = 39880000 / 10009970 = 3.9840279...
        let expected = (U1024::from(amount_in) * U1024::from(9970) * U1024::from(reserve_out))
            / (U1024::from(reserve_in) * U1024::from(10000) + U1024::from(amount_in) * U1024::from(9970));
        assert_eq!(out, U256::from_limbs([expected.as_limbs()[0], expected.as_limbs()[1], expected.as_limbs()[2], expected.as_limbs()[3]]));
    }

    #[test]
    fn test_compute_v2_amount_out_zero() {
        assert_eq!(
            compute_v2_amount_out(U256::ZERO, U256::from(100), U256::from(100), 30, 10000).unwrap(),
            U256::ZERO
        );
        assert_eq!(
            compute_v2_amount_out(U256::from(10), U256::ZERO, U256::from(100), 30, 10000).unwrap(),
            U256::ZERO
        );
        assert_eq!(
            compute_v2_amount_out(U256::from(10), U256::from(100), U256::ZERO, 30, 10000).unwrap(),
            U256::ZERO
        );
    }
}
