use crate::leg::{addr_word, currency_token, extract_leg_target_info};
use crate::math::{f64_to_rational, iceil_sqrt, isqrt};
use alloy_primitives::{Address, U256};
use num_bigint::{BigInt, BigUint, Sign};
use num_rational::BigRational;
use num_traits::{One, Zero};
use std::str::FromStr;

pub const MAX_UINT112: &str = "5192296858534827628530496329220095"; // (1 << 112) - 1
pub const MAX_UINT160: &str = "1461501637330902918203684832716283019655932542975"; // (1 << 160) - 1

pub fn is_valid_excess_bps(excess_bps: Option<f64>) -> bool {
    match excess_bps {
        Some(val) => val.is_finite() && val > 0.0,
        None => false,
    }
}

pub fn resolve_plan_leg_direction(
    direction: u8,
    token_quote: &str,
    token_base: &str,
    leg_a: &[u8],
    leg_b: &[u8],
    leg_index: usize,
) -> (String, bool, Option<u32>) {
    assert!(leg_index <= 1, "invalid leg_index");

    let (token_in, _token_out) = if direction == 1 {
        if leg_index == 0 {
            (token_quote, token_base)
        } else {
            (token_base, token_quote)
        }
    } else if leg_index == 0 {
        (token_base, token_quote)
    } else {
        (token_quote, token_base)
    };

    let leg_bytes = if leg_index == 0 { leg_a } else { leg_b };
    let (venue_kind, _target, _pid) = extract_leg_target_info(leg_bytes);

    if venue_kind == "v4" {
        if leg_bytes.len() < 160 {
            return ("unknown".to_string(), false, None);
        }
        let currency0 = addr_word(&leg_bytes[0..32]);
        let zero_for_one = currency_token(token_in) == currency_token(&currency0);
        return ("v4".to_string(), zero_for_one, None);
    }

    if venue_kind == "v2" {
        let fee_bps = U256::from_be_slice(&leg_bytes[64..96]).to::<u32>();
        let norm_quote = currency_token(token_quote);
        let norm_base = currency_token(token_base);
        let q_addr = Address::from_str(&norm_quote).unwrap_or(Address::ZERO);
        let b_addr = Address::from_str(&norm_base).unwrap_or(Address::ZERO);
        let t0 = if q_addr < b_addr { norm_quote } else { norm_base };
        let zero_for_one = currency_token(token_in) == t0;
        return ("v2".to_string(), zero_for_one, Some(fee_bps));
    }

    if venue_kind == "v3" {
        let norm_quote = currency_token(token_quote);
        let norm_base = currency_token(token_base);
        let q_addr = Address::from_str(&norm_quote).unwrap_or(Address::ZERO);
        let b_addr = Address::from_str(&norm_base).unwrap_or(Address::ZERO);
        let t0 = if q_addr < b_addr { norm_quote } else { norm_base };
        let zero_for_one = currency_token(token_in) == t0;
        return ("v3".to_string(), zero_for_one, None);
    }

    ("unknown".to_string(), false, None)
}

fn u256_to_bigint(u: U256) -> BigInt {
    BigInt::from_biguint(Sign::Plus, BigUint::from_bytes_be(&u.to_be_bytes::<32>()))
}

fn biguint_to_u256(bu: &BigUint) -> U256 {
    let bytes = bu.to_bytes_be();
    if bytes.is_empty() {
        U256::ZERO
    } else {
        U256::from_be_slice(&bytes)
    }
}

pub fn compute_v3_v4_bounds(
    s0: U256,
    zero_for_one: bool,
    excess_bps: f64,
    adverse_frac: f64,
    favorable_bps: f64,
    residual_cap_bps: Option<f64>,
) -> Result<(U256, U256), String> {
    let d_f = f64_to_rational(adverse_frac)?;
    let d_excess = f64_to_rational(excess_bps)?;
    let d_fav = f64_to_rational(favorable_bps)?;
    let d_10k = BigRational::from_integer(BigInt::from(10000));

    let mut d_a = (&d_f * &d_excess) / &d_10k;
    if let Some(rc) = residual_cap_bps {
        let d_rc = f64_to_rational(rc)? / &d_10k;
        if d_rc < d_a {
            d_a = d_rc;
        }
    }
    let cap_0_10 = BigRational::new(BigInt::from(1), BigInt::from(10));
    if d_a > cap_0_10 {
        d_a = cap_0_10;
    }
    let d_b = &d_fav / &d_10k;

    let one = BigRational::one();
    let term_lo_a = if d_a < one { &one - &d_a } else { BigRational::zero() };
    let term_hi_b = &one + &d_b;
    let term_lo_b = if d_b < one { &one - &d_b } else { BigRational::zero() };
    let term_hi_a = &one + &d_a;

    let s0_bi = u256_to_bigint(s0);
    let s0_sq = &s0_bi * &s0_bi;

    let (lo_bu, hi_bu) = if zero_for_one {
        // lo = floor(s0 * sqrt(1 - a))
        let val_lo = (&s0_sq * term_lo_a.numer()) / term_lo_a.denom();
        let lo = isqrt(&val_lo.to_biguint().unwrap());

        // hi = ceil(s0 * sqrt(1 + b))
        let val_hi = (&s0_sq * term_hi_b.numer() + term_hi_b.denom() - BigInt::one()) / term_hi_b.denom();
        let hi = iceil_sqrt(&val_hi.to_biguint().unwrap());

        (lo, hi)
    } else {
        // lo = floor(s0 * sqrt(1 - b))
        let val_lo = (&s0_sq * term_lo_b.numer()) / term_lo_b.denom();
        let lo = isqrt(&val_lo.to_biguint().unwrap());

        // hi = ceil(s0 * sqrt(1 + a))
        let val_hi = (&s0_sq * term_hi_a.numer() + term_hi_a.denom() - BigInt::one()) / term_hi_a.denom();
        let hi = iceil_sqrt(&val_hi.to_biguint().unwrap());

        (lo, hi)
    };

    let max_u160 = BigUint::from_str(MAX_UINT160).unwrap();
    let hi_clamped = if hi_bu > max_u160 { max_u160 } else { hi_bu };

    Ok((biguint_to_u256(&lo_bu), biguint_to_u256(&hi_clamped)))
}

pub type ReservesBox = ((U256, U256), (U256, U256));

pub fn compute_v2_reserves_box(
    r0: U256,
    r1: U256,
    zero_for_one: bool,
    excess_bps: f64,
    adverse_frac: f64,
    favorable_bps: f64,
    residual_cap_bps: Option<f64>,
) -> Result<ReservesBox, String> {
    let d_f = f64_to_rational(adverse_frac)?;
    let d_excess = f64_to_rational(excess_bps)?;
    let d_fav = f64_to_rational(favorable_bps)?;
    let d_10k = BigRational::from_integer(BigInt::from(10000));

    let mut d_a = (&d_f * &d_excess) / &d_10k;
    if let Some(rc) = residual_cap_bps {
        let d_rc = f64_to_rational(rc)? / &d_10k;
        if d_rc < d_a {
            d_a = d_rc;
        }
    }
    let cap_0_10 = BigRational::new(BigInt::from(1), BigInt::from(10));
    if d_a > cap_0_10 {
        d_a = cap_0_10;
    }
    let d_b = &d_fav / &d_10k;

    let one = BigRational::one();
    let term_a = if d_a < one { &one - &d_a } else { BigRational::zero() };
    let term_b = &one + &d_b;

    let p_a = term_a.numer();
    let q_a = term_a.denom();
    let p_b = term_b.numer();
    let q_b = term_b.denom();

    let r0_bi = u256_to_bigint(r0);
    let r1_bi = u256_to_bigint(r1);
    let r0_sq = &r0_bi * &r0_bi;
    let r1_sq = &r1_bi * &r1_bi;

    let (r0_lo_bu, r0_hi_bu, r1_lo_bu, r1_hi_bu) = if zero_for_one {
        // r0_hi = floor(r0 / r_a) = floor(sqrt(r0^2 * q_a / p_a))
        let r0_hi = isqrt(&((&r0_sq * q_a) / p_a).to_biguint().unwrap());
        // r1_lo = ceil(r1 * r_a) = ceil(sqrt(r1^2 * p_a / q_a))
        let r1_lo = iceil_sqrt(&((&r1_sq * p_a + q_a - BigInt::one()) / q_a).to_biguint().unwrap());
        // r0_lo = floor(r0 / r_b) = floor(sqrt(r0^2 * q_b / p_b))
        let r0_lo = isqrt(&((&r0_sq * q_b) / p_b).to_biguint().unwrap());
        // r1_hi = ceil(r1 * r_b) = ceil(sqrt(r1^2 * p_b / q_b))
        let r1_hi = iceil_sqrt(&((&r1_sq * p_b + q_b - BigInt::one()) / q_b).to_biguint().unwrap());

        (r0_lo, r0_hi, r1_lo, r1_hi)
    } else {
        // r1_hi = floor(r1 / r_a)
        let r1_hi = isqrt(&((&r1_sq * q_a) / p_a).to_biguint().unwrap());
        // r0_lo = ceil(r0 * r_a)
        let r0_lo = iceil_sqrt(&((&r0_sq * p_a + q_a - BigInt::one()) / q_a).to_biguint().unwrap());
        // r1_lo = floor(r1 / r_b)
        let r1_lo = isqrt(&((&r1_sq * q_b) / p_b).to_biguint().unwrap());
        // r0_hi = ceil(r0 * r_b)
        let r0_hi = iceil_sqrt(&((&r0_sq * p_b + q_b - BigInt::one()) / q_b).to_biguint().unwrap());

        (r0_lo, r0_hi, r1_lo, r1_hi)
    };

    let r0_bu = r0_bi.to_biguint().unwrap();
    let r1_bu = r1_bi.to_biguint().unwrap();
    let max_u112 = BigUint::from_str(MAX_UINT112).unwrap();
    let one_bu = BigUint::one();

    // r0_lo = max(1, min(r0_lo, r0))
    let r0_lo_final = std::cmp::max(&one_bu, std::cmp::min(&r0_lo_bu, &r0_bu));
    // r0_hi = min(MAX_UINT112, max(r0_hi, r0))
    let r0_hi_final = std::cmp::min(&max_u112, std::cmp::max(&r0_hi_bu, &r0_bu));
    // r1_lo = max(1, min(r1_lo, r1))
    let r1_lo_final = std::cmp::max(&one_bu, std::cmp::min(&r1_lo_bu, &r1_bu));
    // r1_hi = min(MAX_UINT112, max(r1_hi, r1))
    let r1_hi_final = std::cmp::min(&max_u112, std::cmp::max(&r1_hi_bu, &r1_bu));

    Ok((
        (biguint_to_u256(r0_lo_final), biguint_to_u256(r0_hi_final)),
        (biguint_to_u256(r1_lo_final), biguint_to_u256(r1_hi_final)),
    ))
}
