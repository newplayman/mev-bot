//! Common types, traits, and error definitions for hooked V4 pool models.

use rh_core::amm_state::PoolState;
use rh_core::types::PoolId;
use rh_quote::tick_window::LocalTickWindow;
use rh_quote::types::PoolQuoteMeta;
use ruint::aliases::U256;
use std::fmt;

/// Known hook addresses (normalized 20-byte arrays).
pub const HOOK_64E9_ADDR: [u8; 20] = [
    0x64, 0xe9, 0xae, 0x10, 0x66, 0xc4, 0x7a, 0xc4, 0xa3, 0xcc,
    0x0a, 0x5b, 0xd7, 0xb1, 0x35, 0x90, 0x85, 0x90, 0xe0, 0x88,
];

pub const HOOK_E5E7_ADDR: [u8; 20] = [
    0xe5, 0xe7, 0x02, 0x64, 0x1e, 0xa8, 0x6f, 0x4a, 0xe6, 0xcc,
    0x3c, 0xda, 0xed, 0x2b, 0x88, 0x6f, 0x97, 0x6b, 0xe0, 0x44,
];

pub const HOOK_D405_ADDR: [u8; 20] = [
    0xd4, 0x05, 0xe0, 0xdf, 0xf2, 0xd0, 0xcc, 0x7e, 0xaa, 0x48,
    0xb3, 0xae, 0xc2, 0xe3, 0xf2, 0x45, 0x6c, 0x07, 0x20, 0x00,
];

pub const HOOK_16D1_ADDR: [u8; 20] = [
    0x16, 0xd1, 0x56, 0x06, 0x30, 0xce, 0x74, 0xaf, 0x44, 0x78,
    0xd9, 0xb8, 0xad, 0x46, 0x54, 0x8a, 0x09, 0x2a, 0x20, 0x00,
];

pub const HOOK_FBF4_ADDR: [u8; 20] = [
    0xfb, 0xf4, 0x7e, 0x5d, 0xe8, 0x3e, 0x0c, 0xc2, 0x89, 0x6d,
    0x7e, 0x80, 0x16, 0x5a, 0x59, 0xc6, 0x1d, 0x90, 0xdd, 0xdc,
];

/// Helper to parse a hex string into a 20-byte address.
pub fn parse_address(hex_str: &str) -> Result<[u8; 20], String> {
    let clean = hex_str.trim().strip_prefix("0x").unwrap_or(hex_str.trim());
    if clean.len() != 40 {
        return Err(format!("Invalid address length: {}", hex_str));
    }
    let mut out = [0u8; 20];
    hex::decode_to_slice(clean, &mut out).map_err(|e| format!("Invalid hex: {}", e))?;
    Ok(out)
}

/// Helper to format a 20-byte address as 0x-prefixed hex string.
pub fn format_address(addr: &[u8; 20]) -> String {
    format!("0x{}", hex::encode(addr))
}

/// Itemized cuts taken by hook during a swap.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct HookDeductions {
    /// Input-side cut in token_in (e.g. 64e9 b_bps, or currency0 input cut)
    pub input_cut: U256,
    /// Output-side creator cut in token_out (e.g. e5e7 creatorBps)
    pub creator_cut: U256,
    /// Output-side protocol hook fee cut in token_out (e.g. e5e7 hookFeeBps)
    pub hook_fee_cut: U256,
    /// Output-side constant bps cut in token_out (e.g. fbf4 currency0 output cut)
    pub const_cut: U256,
}

/// Result of local quotation through a hook-enabled pool.
#[derive(Clone, Debug, PartialEq)]
pub struct HookQuote {
    /// Final swapper net output
    pub actual_out: U256,
    /// Effective amount that entered the AMM swap
    pub effective_in: U256,
    /// Effective fee in basis points (for economic hurdle / routing)
    pub effective_fee_bps: f64,
    /// Itemized cuts taken by hook
    pub deductions: HookDeductions,
    /// Ticks crossed during V3/V4 swap
    pub ticks_crossed: usize,
    /// Execution fee pips used in V3/V4 AMM math
    pub fee_pips: u32,
}

/// Fail-closed error types encountered during hook modeling or quoting.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum HookError {
    Untrusted(String),
    Disabled,
    MissingParams(String),
    ZeroEffectiveInput,
    ZeroAmountIn,
    MathError(String),
    MissingTickWindow,
    MissingPoolState,
    OutOfBounds(String),
    DecodingError(String),
}

impl fmt::Display for HookError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            HookError::Untrusted(s) => write!(f, "Hook untrusted: {}", s),
            HookError::Disabled => write!(f, "Hook pool disabled (enabled=false)"),
            HookError::MissingParams(s) => write!(f, "Missing hook params: {}", s),
            HookError::ZeroEffectiveInput => write!(f, "Zero effective input after hook cut"),
            HookError::ZeroAmountIn => write!(f, "Zero amount in"),
            HookError::MathError(s) => write!(f, "Hook AMM math error: {}", s),
            HookError::MissingTickWindow => write!(f, "Missing local tick window for V4 hook quote"),
            HookError::MissingPoolState => write!(f, "Missing pool state for V4 hook quote"),
            HookError::OutOfBounds(s) => write!(f, "Hook view out of bounds: {}", s),
            HookError::DecodingError(s) => write!(f, "Hook param decoding error: {}", s),
        }
    }
}

impl std::error::Error for HookError {}

/// Abstract hook model trait for localized Uniswap V4 swap simulation.
pub trait HookModel: Send + Sync + fmt::Debug {
    /// Normalized 20-byte address of the modeled hook.
    fn hook_address(&self) -> [u8; 20];

    /// Checks if the given pool is initialized and trusted.
    fn is_trusted(&self, pool_id: &PoolId) -> bool;

    /// Returns the effective fee in basis points for hurdle and gap calculations.
    fn effective_fee_bps(
        &self,
        pool_meta: &PoolQuoteMeta,
        state: &PoolState,
        window: Option<&LocalTickWindow>,
        zero_for_one: bool,
    ) -> Result<f64, HookError>;

    /// Quotes the exact-in swap using deterministic closed-form mathematical modeling.
    ///
    /// Fail-closed: missing parameters, disabled state, or math errors return `Err(HookError)`.
    fn quote_exact_in(
        &self,
        pool_meta: &PoolQuoteMeta,
        state: &PoolState,
        window: Option<&LocalTickWindow>,
        zero_for_one: bool,
        amount_in: U256,
    ) -> Result<HookQuote, HookError>;
}
