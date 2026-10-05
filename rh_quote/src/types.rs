use rh_core::types::{parse_address, u256_to_f64, PoolId, ETH_ZERO_ADDR, WETH_ADDR};
use ruint::aliases::{U256, U512};
use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;
use std::fmt;
use std::time::{Instant, SystemTime, UNIX_EPOCH};

pub const DIRECTION_QUOTE_ON_CHEAP_FIRST: u8 = 1;
pub const MODEL_UNSUPPORTED: u8 = 0;
pub const MODEL_V3_EXACT: u8 = 1;
pub const MODEL_V2_ADAPTER_VERIFIED_FEE: u8 = 2;
pub const MODEL_V4_EXACT: u8 = 3;

pub const PIPS_DENOMINATOR: u64 = 1_000_000;
pub const V4_DYNAMIC_FEE_FLAG: u32 = 0x800000;
pub const PRUNE_MARGIN: f64 = 0.005;
pub const AMOUNT_GRID_USDG: [u64; 6] = [25, 100, 300, 1000, 3000, 10000];
pub const DEFAULT_MEDIAN_GAS_USED: u64 = 474834;
pub const GOLDEN_RATIO: f64 = 0.6180339887498949; // (5**0.5 - 1) / 2

pub const USDC_ADDR_BYTES: [u8; 20] = [
    0x2c, 0x03, 0xd6, 0x4e, 0x10, 0x17, 0x35, 0xa7, 0x03, 0xbc, 0x7d, 0x7f, 0x7f, 0xa0, 0x83,
    0xee, 0x91, 0xe5, 0xd3, 0x26,
];
pub const USDG_ADDR_BYTES: [u8; 20] = [
    0x5f, 0xc5, 0x36, 0x0d, 0x04, 0x00, 0xa0, 0xfd, 0x4f, 0x2a, 0xf5, 0x52, 0xad, 0xd0, 0x42,
    0xd7, 0x16, 0xf1, 0xd1, 0x68,
];
pub const V4_POOL_MANAGER_BYTES: [u8; 20] = [
    0x83, 0x66, 0xa3, 0x9c, 0xc6, 0x70, 0xb4, 0x00, 0x1a, 0x11, 0x21, 0xb8, 0xf6, 0xa4, 0x43,
    0xa6, 0x43, 0xe4, 0x09, 0x51,
];

pub const TAXV34_PROBE_RULE_VERSION: u32 = 1;
pub const V2_TAX_PROBE_RULE_VERSION: u32 = 1;
pub const REAL_INFEASIBLE_REASON_MARKERS: [&str; 1] = ["NO_PROGRESS_INSUFFICIENT_LIQUIDITY"];

pub const FEE_SRC_SWAP_LOG: &str = "SWAP_LOG";
pub const FEE_SRC_SLOT0: &str = "SLOT0";
pub const FEE_SRC_REGISTRY: &str = "REGISTRY";

/// Signed 256-bit integer for gross profit calculations matching Python arbitary-precision int subtraction.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash, Serialize, Deserialize)]
pub struct SignedU256 {
    pub is_neg: bool,
    pub mag: U256,
}

impl SignedU256 {
    pub const ZERO: Self = Self {
        is_neg: false,
        mag: U256::ZERO,
    };

    pub fn from_u256(v: U256) -> Self {
        Self {
            is_neg: false,
            mag: v,
        }
    }

    pub fn from_i128(v: i128) -> Self {
        if v >= 0 {
            Self {
                is_neg: false,
                mag: U256::from(v as u128),
            }
        } else {
            Self {
                is_neg: true,
                mag: U256::from((-v) as u128),
            }
        }
    }

    pub fn sub(a: U256, b: U256) -> Self {
        if a >= b {
            Self {
                is_neg: false,
                mag: a - b,
            }
        } else {
            Self {
                is_neg: true,
                mag: b - a,
            }
        }
    }

    pub fn is_zero(&self) -> bool {
        self.mag == U256::ZERO
    }

    pub fn to_f64(&self) -> f64 {
        let f = u256_to_f64(self.mag);
        if self.is_neg {
            -f
        } else {
            f
        }
    }

    pub fn to_dec_string(&self) -> String {
        if self.is_neg && self.mag > U256::ZERO {
            format!("-{}", self.mag)
        } else {
            format!("{}", self.mag)
        }
    }

    pub fn from_dec_str(s: &str) -> Result<Self, String> {
        let s = s.trim();
        if let Some(rest) = s.strip_prefix('-') {
            let mag = U256::from_str_radix(rest, 10).map_err(|e| format!("{e:?}"))?;
            Ok(Self {
                is_neg: mag > U256::ZERO,
                mag,
            })
        } else {
            let clean = s.strip_prefix('+').unwrap_or(s);
            let mag = U256::from_str_radix(clean, 10).map_err(|e| format!("{e:?}"))?;
            Ok(Self { is_neg: false, mag })
        }
    }
}

impl PartialOrd for SignedU256 {
    fn partial_cmp(&self, other: &Self) -> Option<std::cmp::Ordering> {
        Some(self.cmp(other))
    }
}

impl Ord for SignedU256 {
    fn cmp(&self, other: &Self) -> std::cmp::Ordering {
        if self.mag.is_zero() && other.mag.is_zero() {
            return std::cmp::Ordering::Equal;
        }
        if self.is_neg == other.is_neg {
            if self.is_neg {
                other.mag.cmp(&self.mag)
            } else {
                self.mag.cmp(&other.mag)
            }
        } else if self.is_neg {
            std::cmp::Ordering::Less
        } else {
            std::cmp::Ordering::Greater
        }
    }
}

impl fmt::Display for SignedU256 {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "{}", self.to_dec_string())
    }
}

/// Bit-exact conversion from IEEE 754 f64 to U256 matching Python's `int(float_val)`
/// for non-negative finite floats.
pub fn f64_to_u256_floor(f: f64) -> U256 {
    if f < 1.0 || f.is_nan() || f.is_infinite() {
        return U256::ZERO;
    }
    let bits = f.to_bits();
    let biased_exp = ((bits >> 52) & 0x7FF) as i32;
    let exp = biased_exp - 1023;
    let mantissa = (1u64 << 52) | (bits & ((1u64 << 52) - 1));
    if exp >= 52 {
        U256::from(mantissa) << (exp - 52) as usize
    } else {
        U256::from(mantissa >> (52 - exp) as usize)
    }
}

/// Parses IEEE 754 float in hexadecimal format matching Python's `float.hex()` and `float.fromhex()`.
pub fn parse_hex_float(s: &str) -> Result<f64, String> {
    let s = s.trim();
    if s.eq_ignore_ascii_case("nan") {
        return Ok(f64::NAN);
    }
    if s.eq_ignore_ascii_case("inf") || s.eq_ignore_ascii_case("+inf") {
        return Ok(f64::INFINITY);
    }
    if s.eq_ignore_ascii_case("-inf") {
        return Ok(f64::NEG_INFINITY);
    }
    let (is_neg, rest) = if let Some(stripped) = s.strip_prefix('-') {
        (true, stripped)
    } else if let Some(stripped) = s.strip_prefix('+') {
        (false, stripped)
    } else {
        (false, s)
    };
    let rest = if let Some(stripped) = rest.strip_prefix("0x").or_else(|| rest.strip_prefix("0X")) {
        stripped
    } else {
        rest
    };
    let mut parts = rest.split(['p', 'P']);
    let mant_str = parts
        .next()
        .ok_or_else(|| format!("Invalid hex float: {s}"))?;
    let exp_str = parts
        .next()
        .ok_or_else(|| format!("Invalid hex float (no exp): {s}"))?;
    let exp: i32 = exp_str
        .parse()
        .map_err(|e| format!("Invalid exponent: {e}"))?;

    let (int_str, frac_str) = if let Some(dot_idx) = mant_str.find('.') {
        (&mant_str[..dot_idx], &mant_str[dot_idx + 1..])
    } else {
        (mant_str, "")
    };

    let int_val = if int_str.is_empty() {
        0.0
    } else {
        u64::from_str_radix(int_str, 16).map_err(|e| format!("{e:?}"))? as f64
    };

    let frac_val = if frac_str.is_empty() {
        0.0
    } else {
        let frac_int = u64::from_str_radix(frac_str, 16).map_err(|e| format!("{e:?}"))? as f64;
        let denom = (16.0f64).powi(frac_str.len() as i32);
        frac_int / denom
    };

    let mut val = (int_val + frac_val) * (2.0f64).powi(exp);
    if is_neg {
        val = -val;
    }
    Ok(val)
}

/// Formats IEEE 754 f64 as hex float matching Python's `float.hex()`.
pub fn float_to_hex(f: f64) -> String {
    if f.is_nan() {
        return "nan".to_string();
    }
    if f.is_infinite() {
        return if f.is_sign_negative() {
            "-inf".to_string()
        } else {
            "inf".to_string()
        };
    }
    if f == 0.0 {
        return if f.is_sign_negative() {
            "-0x0.0p+0".to_string()
        } else {
            "0x0.0p+0".to_string()
        };
    }
    let bits = f.to_bits();
    let is_neg = (bits >> 63) != 0;
    let biased_exp = ((bits >> 52) & 0x7FF) as i32;
    let mantissa = bits & 0xFFFFFFFFFFFFF;

    let sign_str = if is_neg { "-" } else { "" };
    if biased_exp == 0 {
        // Subnormal
        format!("{sign_str}0x0.{:013x}p-1022", mantissa)
    } else {
        let exp = biased_exp - 1023;
        let sign_exp = if exp >= 0 { format!("+{exp}") } else { format!("{exp}") };
        format!("{sign_str}0x1.{:013x}p{sign_exp}", mantissa)
    }
}

/// Bit-exact CPython `long_true_divide(a, b)` for signed U256 divided by u64 denominator.
/// Computes integer quotient directly with 53-bit round-half-to-even banker's rounding,
/// avoiding intermediate float conversion and double-rounding errors.
pub fn cpython_int_div_signed(units: SignedU256, denom: u64) -> f64 {
    if units.mag == U256::ZERO {
        return 0.0;
    }
    let a = units.mag;
    let b = U512::from(denom);
    let a_bits = a.bit_len() as i32;
    let b_bits = b.bit_len() as i32;
    let diff = a_bits - b_bits;
    let shift = 55 - diff;

    let (q, rem) = if shift >= 0 {
        let num = U512::from(a) << (shift as usize);
        num.div_rem(b)
    } else {
        let den = b << ((-shift) as usize);
        U512::from(a).div_rem(den)
    };

    let mut q_len = q.bit_len() as i32;
    if q_len < 53 {
        // Very small quotient
        let val = (q.as_limbs()[0] as f64) * (2.0f64).powi(-shift);
        return if units.is_neg { -val } else { val };
    }

    let drop = (q_len - 53) as usize;
    let mut mantissa = (q >> drop).as_limbs()[0];
    let round_bit = if drop > 0 {
        ((q >> (drop - 1)).as_limbs()[0] & 1) != 0
    } else {
        false
    };
    let sticky_mask = if drop > 1 {
        (U512::from(1) << (drop - 1)) - U512::from(1)
    } else {
        U512::ZERO
    };
    let sticky = (q & sticky_mask) != U512::ZERO || rem != U512::ZERO;

    if round_bit && (sticky || (mantissa & 1) != 0) {
        mantissa += 1;
        if mantissa >= (1u64 << 53) {
            mantissa >>= 1;
            q_len += 1;
        }
    }

    let exp = q_len - shift - 53;
    let val = (mantissa as f64) * (2.0f64).powi(exp);
    if units.is_neg {
        -val
    } else {
        val
    }
}

/// Clock abstraction for deterministic time injection.
pub trait Clock: Send + Sync {
    fn perf_counter_ns(&self) -> u64;
    fn monotonic_ns(&self) -> u64;
}

#[derive(Clone, Debug, Default)]
pub struct MockClock {
    pub perf_counter_ns: u64,
    pub monotonic_ns: u64,
}

impl MockClock {
    pub fn new(perf_counter_ns: u64, monotonic_ns: u64) -> Self {
        Self {
            perf_counter_ns,
            monotonic_ns,
        }
    }
}

impl Clock for MockClock {
    fn perf_counter_ns(&self) -> u64 {
        self.perf_counter_ns
    }

    fn monotonic_ns(&self) -> u64 {
        self.monotonic_ns
    }
}

#[derive(Clone, Copy, Debug, Default)]
pub struct SystemClock;

impl Clock for SystemClock {
    fn perf_counter_ns(&self) -> u64 {
        static START: std::sync::OnceLock<Instant> = std::sync::OnceLock::new();
        let start = START.get_or_init(Instant::now);
        start.elapsed().as_nanos() as u64
    }

    fn monotonic_ns(&self) -> u64 {
        SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap_or_default()
            .as_nanos() as u64
    }
}

#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct LocalLegResult {
    pub ok: bool,
    pub reason: String,
    pub amount_out: U256,
    pub ticks_crossed: usize,
    pub sqrt_price_after: Option<U256>,
}

impl Default for LocalLegResult {
    fn default() -> Self {
        Self {
            ok: false,
            reason: String::new(),
            amount_out: U256::ZERO,
            ticks_crossed: 0,
            sqrt_price_after: None,
        }
    }
}

#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct QuoteResult {
    pub ok: bool,
    pub reason: String,
    pub size_quote_units: U256,
    pub direction: u8,
    pub leg1_out: U256,
    pub leg2_out: U256,
    pub gross_profit_quote_units: SignedU256,
    pub model_cheap: u8,
    pub model_expensive: u8,
    pub quote_calldata: String,
    pub tok_quote: [u8; 20],
    pub tok_base: [u8; 20],
    pub tok_quote_decimals: u8,
    pub fee_pips_leg1: Option<u32>,
    pub fee_pips_leg2: Option<u32>,
}

impl Default for QuoteResult {
    fn default() -> Self {
        Self {
            ok: false,
            reason: String::new(),
            size_quote_units: U256::ZERO,
            direction: 0,
            leg1_out: U256::ZERO,
            leg2_out: U256::ZERO,
            gross_profit_quote_units: SignedU256::ZERO,
            model_cheap: 1,
            model_expensive: 1,
            quote_calldata: String::new(),
            tok_quote: [0u8; 20],
            tok_base: [0u8; 20],
            tok_quote_decimals: 18,
            fee_pips_leg1: None,
            fee_pips_leg2: None,
        }
    }
}

#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct GridEval {
    pub gross: Option<SignedU256>,
    pub leg1_out: Option<U256>,
    pub leg2_out: Option<U256>,
    pub reason: String,
}

#[derive(Clone, Debug, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct GridLegInfo {
    pub ticks_crossed_leg1: Option<usize>,
    pub ticks_crossed_leg2: Option<usize>,
    pub fee_pips_leg1: Option<u32>,
    pub fee_pips_leg2: Option<u32>,
}

#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct LocalPrescreenResult {
    pub ok: bool,
    pub reason: String,
    pub latency_ms: f64,
    pub dir1_ok: bool,
    pub dir1_size: Option<U256>,
    pub dir1_size_usd: Option<f64>,
    pub dir1_amount_out: Option<U256>,
    pub dir1_gross: Option<SignedU256>,
    pub dir1_gross_usd: Option<f64>,
    pub dir1_net_usd: Option<f64>,
    pub dir2_ok: bool,
    pub dir2_size: Option<U256>,
    pub dir2_size_usd: Option<f64>,
    pub dir2_amount_out: Option<U256>,
    pub dir2_gross: Option<SignedU256>,
    pub dir2_gross_usd: Option<f64>,
    pub dir2_net_usd: Option<f64>,
    pub best_dir: Option<u8>,
    pub best_size: Option<U256>,
    pub best_size_usd: Option<f64>,
    pub best_gross: Option<SignedU256>,
    pub best_gross_usd: Option<f64>,
    pub best_net_usd: Option<f64>,
    pub grid_evals: BTreeMap<(u8, U256), GridEval>,
    pub grid_net_usd: BTreeMap<(u8, U256), Option<f64>>,
    pub tax_status: String,
    pub tax_cost_usd: f64,
    pub block_cheap: Option<u64>,
    pub block_expensive: Option<u64>,
    pub window_last_refresh_block_cheap: Option<u64>,
    pub window_last_refresh_block_expensive: Option<u64>,
    pub window_age_s_cheap: Option<f64>,
    pub window_age_s_expensive: Option<f64>,
    pub window_pinned_cheap: Option<bool>,
    pub window_pinned_expensive: Option<bool>,
    pub grid_leg_info: BTreeMap<(u8, U256), GridLegInfo>,
    pub window_n_ticks_cheap: Option<usize>,
    pub window_n_ticks_expensive: Option<usize>,
    pub partial_grid_reason: Option<String>,
    pub best_quote: Option<QuoteResult>,
}

#[derive(Clone, Debug, PartialEq)]
pub struct PoolQuoteMeta {
    pub pool: PoolId,
    pub token0: [u8; 20],
    pub token1: [u8; 20],
    pub fee: Option<u32>,
    pub is_v2: bool,
    pub is_v3: bool,
    pub is_v4: bool,
    pub tick_spacing: Option<i32>,
    pub hooks: Option<[u8; 20]>,
    pub factory: Option<[u8; 20]>,
    pub usd_volume: Option<f64>,
    pub hook_tier: Option<String>,
    pub hook_model: Option<String>,
}

impl PoolQuoteMeta {
    pub fn new(
        pool: PoolId,
        token0: [u8; 20],
        token1: [u8; 20],
        fee: Option<u32>,
        is_v3: bool,
        is_v4: bool,
    ) -> Self {
        Self {
            pool,
            token0,
            token1,
            fee,
            is_v2: !is_v3 && !is_v4,
            is_v3,
            is_v4,
            tick_spacing: None,
            hooks: None,
            factory: None,
            usd_volume: None,
            hook_tier: None,
            hook_model: None,
        }
    }
}

#[derive(Clone, Debug, PartialEq)]
pub struct CachedTaxStatus {
    pub status: String,
    pub deficit_bps_cheap: Option<f64>,
    pub deficit_bps_expensive: Option<f64>,
    pub recipient_kind_cheap: String,
    pub recipient_kind_expensive: String,
}

impl CachedTaxStatus {
    pub fn unknown() -> Self {
        Self {
            status: "UNKNOWN".to_string(),
            deficit_bps_cheap: None,
            deficit_bps_expensive: None,
            recipient_kind_cheap: String::new(),
            recipient_kind_expensive: String::new(),
        }
    }

    pub fn total_deficit_bps(&self) -> f64 {
        self.deficit_bps_cheap.unwrap_or(0.0) + self.deficit_bps_expensive.unwrap_or(0.0)
    }
}

#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct FlashloanCaps {
    pub usdg: Option<U256>,
    pub usdc: Option<U256>,
    pub weth: Option<U256>,
}

impl FlashloanCaps {
    pub fn get(&self, asset: &str) -> Option<U256> {
        match asset {
            "USDG" => self.usdg,
            "USDC" => self.usdc,
            "WETH" => self.weth,
            _ => None,
        }
    }
}

/// Normalizes token address: replaces ETH_ZERO_ADDR with WETH_ADDR.
pub fn norm_token(addr: [u8; 20]) -> [u8; 20] {
    if addr == ETH_ZERO_ADDR {
        WETH_ADDR
    } else {
        addr
    }
}

pub fn parse_norm_token(s: &str) -> [u8; 20] {
    let addr = parse_address(s).unwrap_or(ETH_ZERO_ADDR);
    norm_token(addr)
}
