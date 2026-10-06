use num_bigint::{BigInt, BigUint};
use num_rational::BigRational;
use num_traits::{One, Signed, ToPrimitive, Zero};
use std::str::FromStr;

/// Parse a decimal string into an exact BigRational (e.g. "2705.0", "0.03", "-2.6661")
pub fn parse_decimal_str(s: &str) -> Result<BigRational, String> {
    let s = s.trim();
    if s.is_empty() {
        return Err("empty decimal string".to_string());
    }

    let (is_neg, s) = if let Some(stripped) = s.strip_prefix('-') {
        (true, stripped)
    } else if let Some(stripped) = s.strip_prefix('+') {
        (false, stripped)
    } else {
        (false, s)
    };

    let parts: Vec<&str> = s.split('.').collect();
    let rat = match parts.len() {
        1 => {
            let int_part = BigInt::from_str(parts[0])
                .map_err(|e| format!("invalid integer part {}: {}", parts[0], e))?;
            BigRational::from_integer(int_part)
        }
        2 => {
            let int_str = parts[0];
            let frac_str = parts[1];
            let int_part = if int_str.is_empty() {
                BigInt::zero()
            } else {
                BigInt::from_str(int_str)
                    .map_err(|e| format!("invalid integer part {}: {}", int_str, e))?
            };
            if frac_str.is_empty() {
                BigRational::from_integer(int_part)
            } else {
                let frac_digits = frac_str.len();
                let frac_num = BigInt::from_str(frac_str)
                    .map_err(|e| format!("invalid fraction part {}: {}", frac_str, e))?;
                let mut denom = BigInt::one();
                for _ in 0..frac_digits {
                    denom *= 10;
                }
                BigRational::from_integer(int_part) + BigRational::new(frac_num, denom)
            }
        }
        _ => return Err(format!("too many decimal points in {}", s)),
    };

    if is_neg {
        Ok(-rat)
    } else {
        Ok(rat)
    }
}

pub fn f64_to_rational(f: f64) -> Result<BigRational, String> {
    if !f.is_finite() {
        return Err(format!("non-finite float {}", f));
    }
    let s = format!("{}", f);
    parse_decimal_str(&s)
}

/// Integer square root floor: largest k such that k^2 <= n
pub fn isqrt(n: &BigUint) -> BigUint {
    n.sqrt()
}

/// Integer square root ceil: smallest k such that k^2 >= n
pub fn iceil_sqrt(n: &BigUint) -> BigUint {
    let s = n.sqrt();
    if &s * &s == *n {
        s
    } else {
        s + 1u32
    }
}

/// Computes gross minProfit in raw tokenQuote units (rounded UP / ceiling).
/// Returns (min_profit_raw, gas_cost_usd_est_f64).
#[allow(clippy::too_many_arguments)]
pub fn compute_gross_min_profit(
    gas_limit_est: u64,
    gas_price_wei: u128,
    eth_usd: f64,
    gas_buffer: f64,
    tax_cost_usd: f64,
    target_net_usd: f64,
    quote_token_usd: f64,
    decimals: u8,
) -> Result<(u128, f64), String> {
    let f_gas_limit = BigRational::from_integer(BigInt::from(gas_limit_est));
    let f_gas_price = BigRational::from_integer(BigInt::from(gas_price_wei));
    let f_eth_usd = f64_to_rational(eth_usd)?;
    let f_1e18 = BigRational::from_integer(
        BigInt::from_str("1000000000000000000").map_err(|e| e.to_string())?,
    );

    // gas_cost_usd_est = gas_limit_est * gas_price_wei / 1e18 * eth_usd
    let f_gas_cost_usd_est = (&f_gas_limit * &f_gas_price / &f_1e18) * &f_eth_usd;
    let gas_cost_usd_est_f64 = f_gas_cost_usd_est
        .to_f64()
        .ok_or_else(|| "failed to convert gas_cost_usd_est to f64".to_string())?;

    let f_gas_buffer = f64_to_rational(gas_buffer)?;
    let f_tax_cost = f64_to_rational(tax_cost_usd)?;
    let f_target_net = f64_to_rational(target_net_usd)?;
    let f_quote_usd = f64_to_rational(quote_token_usd)?;

    // required_usd = gas_cost_usd_est * gas_buffer + tax_cost_usd + target_net_usd
    let required_usd = &f_gas_cost_usd_est * &f_gas_buffer + &f_tax_cost + &f_target_net;

    // 10^decimals
    let mut ten_pow = BigInt::one();
    for _ in 0..decimals {
        ten_pow *= 10;
    }
    let f_ten_pow = BigRational::from_integer(ten_pow);

    // raw = required_usd / quote_token_usd * 10^decimals
    let raw_rat = (&required_usd / &f_quote_usd) * &f_ten_pow;

    // ROUND_CEILING
    let num = raw_rat.numer();
    let den = raw_rat.denom();
    if den.is_zero() {
        return Err("division by zero in raw min profit".to_string());
    }

    let ceil_int = if raw_rat.is_positive() {
        (num + den - BigInt::one()) / den
    } else if raw_rat.is_zero() {
        BigInt::zero()
    } else {
        num / den
    };

    let raw_u128 = match ceil_int.to_biguint() {
        Some(bu) => bu
            .to_u128()
            .ok_or_else(|| "computed minProfit exceeds u128".to_string())?,
        None => {
            return Err("computed minProfit is negative".to_string());
        }
    };

    Ok((raw_u128, gas_cost_usd_est_f64))
}

pub fn compute_residual_bps(
    est_gross_raw: u128,
    min_profit_raw: u128,
    gas_cost_usd_est_f64: f64,
    quote_usd: f64,
    decimals: u8,
    amount_in: u128,
    residual_gas_mode: &str,
) -> Result<f64, String> {
    if amount_in == 0 {
        return Err("amount_in is zero".to_string());
    }

    let f_est_gross = BigRational::from_integer(BigInt::from(est_gross_raw));
    let f_min_profit = BigRational::from_integer(BigInt::from(min_profit_raw));

    let residual_raw = if residual_gas_mode == "once" {
        &f_est_gross - &f_min_profit
    } else {
        let f_gas_cost_usd_est = f64_to_rational(gas_cost_usd_est_f64)?;
        let f_quote_usd = f64_to_rational(quote_usd)?;
        let mut ten_pow = BigInt::one();
        for _ in 0..decimals {
            ten_pow *= 10;
        }
        let f_ten_pow = BigRational::from_integer(ten_pow);
        let gas_cost_raw = (&f_gas_cost_usd_est / &f_quote_usd) * &f_ten_pow;
        &f_est_gross - &f_min_profit - gas_cost_raw
    };

    let f_amount_in = BigRational::from_integer(BigInt::from(amount_in));
    let f_10k = BigRational::from_integer(BigInt::from(10000));
    let residual_bps_rat = (&residual_raw / &f_amount_in) * &f_10k;

    residual_bps_rat
        .to_f64()
        .ok_or_else(|| "failed to convert residual_bps to f64".to_string())
}

/// Calculates fixed gas limit for the fast path:
/// max(1, ceil((gas_limit_est + extra_gas) * multiplier)).
/// Matches Python live_runner.py lines 2707-2711.
pub fn fast_gas_limit(gas_limit_est: u64, extra_gas: u64, multiplier: f64) -> u64 {
    let base = (gas_limit_est as f64) + (extra_gas as f64);
    let scaled = (base * multiplier).ceil();
    (scaled as u64).max(1)
}

/// Calculates max_fee_per_gas with multiplier:
/// max(1, ceil(gas_price_wei * multiplier)).
/// Matches Python live_runner.py line 2538.
pub fn compute_max_fee_per_gas(gas_price_wei: u128, multiplier: f64) -> u128 {
    let scaled = ((gas_price_wei as f64) * multiplier).ceil();
    (scaled as u128).max(1)
}

/// Computes worst-case transaction cost in wei: gas_limit * max_fee_per_gas.
/// Matches Python live_submitter.py line 1113.
pub fn worst_case_wei(gas_limit: u64, max_fee_per_gas: u128) -> u128 {
    (gas_limit as u128).saturating_mul(max_fee_per_gas)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_parse_decimal() {
        assert_eq!(
            parse_decimal_str("2705.0").unwrap(),
            BigRational::from_integer(BigInt::from(2705))
        );
        assert_eq!(
            parse_decimal_str("0.03").unwrap(),
            BigRational::new(BigInt::from(3), BigInt::from(100))
        );
        assert_eq!(
            parse_decimal_str("10.26").unwrap(),
            BigRational::new(BigInt::from(1026), BigInt::from(100))
        );
    }

    #[test]
    fn test_gas_formulas() {
        assert_eq!(fast_gas_limit(700_000, 0, 1.0), 700_000);
        assert_eq!(fast_gas_limit(700_000, 25_000, 1.2), 870_000);
        assert_eq!(compute_max_fee_per_gas(20_126_000, 2.0), 40_252_000);
        assert_eq!(compute_max_fee_per_gas(20_126_000, 1.5), 30_189_000);
        assert_eq!(worst_case_wei(700_000, 40_252_000), 28_176_400_000_000);
    }
}
