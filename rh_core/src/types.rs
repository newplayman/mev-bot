//! Core types, address manipulation, float conversions, and log definitions.

use ruint::aliases::U256;
use serde::{Deserialize, Deserializer, Serialize, Serializer};
use smallvec::SmallVec;
use std::fmt;
use std::str::FromStr;

pub const ETH_ZERO_ADDR: [u8; 20] = [0u8; 20];
pub const WETH_ADDR: [u8; 20] = [
    0x0b, 0xd7, 0xd3, 0x08, 0xf8, 0xe1, 0x63, 0x9f, 0xab, 0x98, 0x8d, 0xf1, 0x8a, 0x80, 0x11,
    0xf4, 0x1e, 0xac, 0xad, 0x73,
];

/// Converts token address to normalized form (ETH_ZERO_ADDR -> WETH_ADDR).
#[inline]
pub fn normalize_token_addr(addr: [u8; 20]) -> [u8; 20] {
    if addr == ETH_ZERO_ADDR {
        WETH_ADDR
    } else {
        addr
    }
}

/// Formats a 20-byte address as a 0x-prefixed 40-char lowercase hex string.
pub fn format_address(addr: &[u8; 20]) -> String {
    format!("0x{}", hex::encode(addr))
}

/// Formats a 32-byte hash as a 0x-prefixed 64-char lowercase hex string.
pub fn format_b256(hash: &[u8; 32]) -> String {
    format!("0x{}", hex::encode(hash))
}

/// Parses a 20-byte address from a 0x-prefixed hex string.
pub fn parse_address(s: &str) -> Result<[u8; 20], String> {
    let clean = s.strip_prefix("0x").unwrap_or(s);
    if clean.len() != 40 {
        return Err(format!("Invalid address length: expected 40 hex chars, got {}", clean.len()));
    }
    let mut out = [0u8; 20];
    hex::decode_to_slice(clean, &mut out).map_err(|e| format!("Invalid hex: {}", e))?;
    Ok(out)
}

/// Parses a 32-byte hash from a 0x-prefixed hex string.
pub fn parse_b256(s: &str) -> Result<[u8; 32], String> {
    let clean = s.strip_prefix("0x").unwrap_or(s);
    if clean.len() != 64 {
        return Err(format!("Invalid hash length: expected 64 hex chars, got {}", clean.len()));
    }
    let mut out = [0u8; 32];
    hex::decode_to_slice(clean, &mut out).map_err(|e| format!("Invalid hex: {}", e))?;
    Ok(out)
}

/// Identifier for an AMM pool.
/// V2 and V3 pools are identified by their 20-byte contract address.
/// V4 pools are identified by the 32-byte pool ID (PoolId) from topics[1].
#[derive(Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Debug)]
pub enum PoolId {
    Address([u8; 20]),
    V4([u8; 32]),
}

impl PoolId {
    pub fn to_hex(&self) -> String {
        match self {
            PoolId::Address(addr) => format_address(addr),
            PoolId::V4(id) => format_b256(id),
        }
    }
}

impl fmt::Display for PoolId {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "{}", self.to_hex())
    }
}

impl FromStr for PoolId {
    type Err = String;

    fn from_str(s: &str) -> Result<Self, Self::Err> {
        let clean = s.strip_prefix("0x").unwrap_or(s);
        if clean.len() == 40 {
            parse_address(s).map(PoolId::Address)
        } else if clean.len() == 64 {
            parse_b256(s).map(PoolId::V4)
        } else {
            Err(format!("Invalid PoolId hex string length: {}", clean.len()))
        }
    }
}

impl Serialize for PoolId {
    fn serialize<S: Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        serializer.serialize_str(&self.to_hex())
    }
}

impl<'de> Deserialize<'de> for PoolId {
    fn deserialize<D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        let s = String::deserialize(deserializer)?;
        PoolId::from_str(&s).map_err(serde::de::Error::custom)
    }
}

/// AMM venue designation.
#[derive(Clone, Copy, PartialEq, Eq, Hash, Debug, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum Venue {
    #[serde(rename = "v2")]
    V2,
    #[serde(rename = "v3")]
    V3,
    #[serde(rename = "v4")]
    V4,
}

impl fmt::Display for Venue {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Venue::V2 => write!(f, "v2"),
            Venue::V3 => write!(f, "v3"),
            Venue::V4 => write!(f, "v4"),
        }
    }
}

/// Venue classification returned by `classify_log_venue`.
#[derive(Clone, Copy, PartialEq, Eq, Hash, Debug)]
pub enum VenueKind {
    V2Sync,
    V2Swap,
    V3,
    V4,
}

/// Borrowed raw EVM log view passed to `PoolStateStore::update_from_log`.
#[derive(Clone, Debug)]
pub struct LogRef<'a> {
    pub address: [u8; 20],
    pub topics: SmallVec<[[u8; 32]; 4]>,
    pub data: &'a [u8],
    pub block: u64,
    pub log_index: u64,
    pub tx_index: u64,
    pub removed: bool,
    pub tx_hash: [u8; 32],
}

/// Metadata configuration for a single pool, as produced by the pool watchlist.
#[derive(Clone, Debug, PartialEq)]
pub struct PoolMeta {
    pub token0: [u8; 20],
    pub token1: [u8; 20],
    pub fee: Option<u32>,
    pub is_v3: bool,
    pub is_v4: bool,
    pub tick_spacing: Option<i32>,
    pub hooks: Option<[u8; 20]>,
    pub usd_volume: Option<f64>,
    pub factory: Option<[u8; 20]>,
}

/// Bit-exact conversion from U256 to IEEE 754 f64 matching Python's `float(int)`
/// round-to-nearest-even semantics.
pub fn u256_to_f64(n: U256) -> f64 {
    if n.is_zero() {
        return 0.0;
    }
    let n_bits = n.bit_len();
    if n_bits <= 53 {
        let shift = 53 - n_bits;
        let mantissa = (n << shift).as_limbs()[0];
        let biased_exp = ((n_bits - 1) + 1023) as u64;
        let fraction = mantissa & ((1u64 << 52) - 1);
        let bits = (biased_exp << 52) | fraction;
        f64::from_bits(bits)
    } else {
        let shift = n_bits - 53;
        let mantissa_u = n >> shift;
        let mut mantissa = mantissa_u.as_limbs()[0];
        let round_bit = !((n >> (shift - 1)) & U256::from(1)).is_zero();
        let mask = if shift > 1 {
            (U256::from(1) << (shift - 1)) - U256::from(1)
        } else {
            U256::ZERO
        };
        let sticky_bit = !(n & mask).is_zero();
        if round_bit && (sticky_bit || (mantissa & 1) != 0) {
            mantissa += 1;
        }
        let mut final_n_bits = n_bits;
        if mantissa == (1u64 << 53) {
            mantissa >>= 1;
            final_n_bits += 1;
        }
        let biased_exp = ((final_n_bits - 1) + 1023) as u64;
        let fraction = mantissa & ((1u64 << 52) - 1);
        let bits = (biased_exp << 52) | fraction;
        f64::from_bits(bits)
    }
}

type U1024 = ruint::Uint<1024, 16>;

/// Correctly-rounded U256 / U256 -> f64 division matching Python's int true division
/// (`num / den` with IEEE 754 round-to-nearest-even semantics).
pub fn u256_div_to_f64(num: U256, den: U256) -> f64 {
    if num.is_zero() {
        return 0.0;
    }
    if den.is_zero() {
        return f64::INFINITY;
    }

    let n_bits = num.bit_len() as i32;
    let d_bits = den.bit_len() as i32;
    let k = n_bits - d_bits;

    let ge = if k >= 0 {
        if k >= 256 {
            false
        } else {
            num >= (den << (k as usize))
        }
    } else {
        let neg_k = -k;
        if neg_k >= 256 {
            true
        } else {
            (num << (neg_k as usize)) >= den
        }
    };

    let mut e = if ge { k } else { k - 1 };

    let shift = 52 - e;
    let num_1024 = U1024::from(num);
    let den_1024 = U1024::from(den);

    let (dividend, divisor) = if shift >= 0 {
        (num_1024 << (shift as usize), den_1024)
    } else {
        (num_1024, den_1024 << ((-shift) as usize))
    };

    let q_1024 = dividend / divisor;
    let rem_1024 = dividend % divisor;

    let mut q = q_1024.as_limbs()[0];

    // Round half to even
    let rem2 = rem_1024 << 1;
    if rem2 > divisor {
        q += 1;
    } else if rem2 == divisor && (q & 1) != 0 {
        q += 1;
    }

    // Overflow check for 53-bit mantissa
    if q == (1u64 << 53) {
        q >>= 1;
        e += 1;
    }

    let biased_exp = ((e + 1023) as u64) << 52;
    let mantissa = q & ((1u64 << 52) - 1);
    f64::from_bits(biased_exp | mantissa)
}

/// Calls libm pow with y hidden behind std::hint::black_box so LLVM cannot rewrite it to x * x.
#[inline]
pub fn c_pow(x: f64, y: f64) -> f64 {
    extern "C" {
        fn pow(x: f64, y: f64) -> f64;
    }
    #[allow(unsafe_code)]
    unsafe {
        pow(x, std::hint::black_box(y))
    }
}

/// Signed decoding of a 32-byte big-endian slice into `i32`, matching Python's
/// `int.from_bytes(b, "big", signed=True)`.
pub fn decode_i256_to_i32(b: &[u8]) -> i32 {
    assert!(b.len() >= 32, "slice must be at least 32 bytes");
    let is_neg = (b[0] & 0x80) != 0;
    let u = U256::from_be_slice(&b[0..32]);
    if is_neg {
        let abs = (!u).wrapping_add(U256::from(1));
        let abs_val = abs.as_limbs()[0] as i64;
        (-abs_val) as i32
    } else {
        u.as_limbs()[0] as i32
    }
}

/// Parses a Python-style `float.hex()` string into bit-exact `f64`.
pub fn parse_hex_float(s: &str) -> Result<f64, String> {
    let mut sign = 0u64;
    let mut s = s.trim();
    if let Some(rest) = s.strip_prefix('-') {
        sign = 1;
        s = rest;
    } else if let Some(rest) = s.strip_prefix('+') {
        s = rest;
    }

    if s == "0.0p+0" || s == "0x0.0p+0" || s == "0.0" || s == "0x0" {
        return Ok(if sign == 1 { -0.0 } else { 0.0 });
    }
    if s == "inf" || s == "0xinf" || s == "Infinity" {
        return Ok(if sign == 1 { f64::NEG_INFINITY } else { f64::INFINITY });
    }
    if s == "nan" || s == "0xnan" || s == "NaN" {
        return Ok(f64::NAN);
    }

    let clean = s.strip_prefix("0x").unwrap_or(s);
    let p_idx = clean.find(['p', 'P']).ok_or_else(|| format!("Missing 'p' exponent in hex float: {}", s))?;
    let exp_str = &clean[p_idx + 1..];
    let exp_val: i32 = exp_str.parse().map_err(|e| format!("Invalid exponent '{}': {}", exp_str, e))?;

    let mant_part = &clean[..p_idx];
    let dot_idx = mant_part.find('.').ok_or_else(|| format!("Missing '.' in hex float: {}", s))?;
    let lead_str = &mant_part[..dot_idx];
    let lead_digit = u32::from_str_radix(lead_str, 16)
        .map_err(|e| format!("Invalid leading digit '{}': {}", lead_str, e))?;
    let frac_str = &mant_part[dot_idx + 1..];

    let mut frac_bits = if frac_str.is_empty() {
        0u64
    } else {
        u64::from_str_radix(frac_str, 16)
            .map_err(|e| format!("Invalid fraction '{}': {}", frac_str, e))?
    };

    if frac_str.len() < 13 {
        frac_bits <<= 4 * (13 - frac_str.len());
    }

    let biased_exp = if lead_digit == 0 {
        0u64
    } else {
        (exp_val + 1023) as u64
    };

    let bits = (sign << 63) | (biased_exp << 52) | (frac_bits & ((1u64 << 52) - 1));
    Ok(f64::from_bits(bits))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_parse_hex_float_basic() {
        assert_eq!(parse_hex_float("0x0.0p+0").unwrap().to_bits(), 0.0f64.to_bits());
        assert_eq!(parse_hex_float("-0x0.0p+0").unwrap().to_bits(), (-0.0f64).to_bits());
        assert_eq!(parse_hex_float("0x1.0000000000000p+0").unwrap().to_bits(), 1.0f64.to_bits());
        assert_eq!(parse_hex_float("0x1.8000000000000p+1").unwrap().to_bits(), 3.0f64.to_bits());
        assert_eq!(parse_hex_float("0x1.4000000000000p-1").unwrap().to_bits(), 0.625f64.to_bits());
    }

    #[test]
    fn test_u256_to_f64_edge_cases() {
        assert_eq!(u256_to_f64(U256::ZERO).to_bits(), 0.0f64.to_bits());
        assert_eq!(u256_to_f64(U256::from(1)).to_bits(), 1.0f64.to_bits());
        assert_eq!(u256_to_f64(U256::from(2)).to_bits(), 2.0f64.to_bits());
        assert_eq!(u256_to_f64(U256::from((1u64 << 53) - 1)).to_bits(), (((1u64 << 53) - 1) as f64).to_bits());
    }

    #[test]
    fn test_decode_i256_to_i32() {
        let mut b = [0u8; 32];
        b[31] = 42;
        assert_eq!(decode_i256_to_i32(&b), 42);

        // -58370: 0xffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff1bfe
        let mut neg = [0xffu8; 32];
        neg[30] = 0x1b;
        neg[31] = 0xfe;
        assert_eq!(decode_i256_to_i32(&neg), -58370);
    }

    #[test]
    fn test_u256_div_to_f64_cases() {
        // Case 282 (V2 Sync):
        // r0 = 2932052195257437304
        // r1 = 20673642187031895135622
        // Oracle expected: 0x1.b8ae97cd4752cp+12
        let r0 = U256::from_str("2932052195257437304").unwrap();
        let r1 = U256::from_str("20673642187031895135622").unwrap();
        let price_282 = u256_div_to_f64(r1, r0);
        let exp_282 = parse_hex_float("0x1.b8ae97cd4752cp+12").unwrap();
        assert_eq!(price_282.to_bits(), exp_282.to_bits(), "Case 282 V2 Sync price mismatch");

        // Case 474 (V2 Swap):
        // a0 = 581468180923060
        // a1 = 287058330368196622450
        // Oracle expected: 0x1.e21b9f02c18c4p+18
        let a0 = U256::from_str("581468180923060").unwrap();
        let a1 = U256::from_str("287058330368196622450").unwrap();
        let price_474 = u256_div_to_f64(a1, a0);
        let exp_474 = parse_hex_float("0x1.e21b9f02c18c4p+18").unwrap();
        assert_eq!(price_474.to_bits(), exp_474.to_bits(), "Case 474 V2 Swap price mismatch");
    }

    #[test]
    fn test_v3_pow_case() {
        // Case 973 (V3 Swap):
        // sqrt_p = 4125910755812219305734759
        // Oracle expected: 0x1.74b9ff50727b2p-29
        let sqrt_p = U256::from_str("4125910755812219305734759").unwrap();
        let two_96 = 79228162514264337593543950336.0f64;
        let ratio = u256_to_f64(sqrt_p) / two_96;
        let price_973 = c_pow(ratio, 2.0);
        let exp_973 = parse_hex_float("0x1.74b9ff50727b2p-29").unwrap();
        assert_eq!(price_973.to_bits(), exp_973.to_bits(), "Case 973 V3 Swap price mismatch");
    }
}
