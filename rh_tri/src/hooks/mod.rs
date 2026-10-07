//! Uniswap V4 precision hook models (`rh_tri::hooks`).
//!
//! Provides deterministic, closed-form mathematical models for verified Class-D hooks:
//!   - `Hook64e9Model`: Dynamic fee override F + BSRD input-side cut b.
//!   - `HookE5e7Model`: ASRD output-side creator + hook fee cuts.
//!   - `PassThroughModel`: 0-swap-intercept hooks (e.g. 0xd405, 0x16d1).
//!   - `ConstBpsModel`: Constant bps deductions (e.g. 0xfbf4).
//!   - `HookRegistry`: Registry mapping hook addresses to models.
//!   - `HookParams`: Parameter structures and offline ABI encoders/decoders.

pub mod const_bps;
pub mod hook_64e9;
pub mod hook_e5e7;
pub mod params;
pub mod passthrough;
pub mod registry;
pub mod types;

pub use const_bps::ConstBpsModel;
pub use hook_64e9::{Hook64e9Model, PoolConfig64e9};
pub use hook_e5e7::{HookE5e7Model, PoolConfigE5e7};
pub use params::{
    decode_07ef2190, decode_ad091230_creator_bps, decode_ea26abcf, encode_07ef2190,
    encode_ad091230, encode_ea26abcf, HookParams,
};
pub use passthrough::PassThroughModel;
pub use registry::HookRegistry;
pub use types::{
    format_address, parse_address, HookDeductions, HookError, HookModel, HookQuote,
    HOOK_16D1_ADDR, HOOK_64E9_ADDR, HOOK_D405_ADDR, HOOK_E5E7_ADDR, HOOK_FBF4_ADDR,
};
