//! Hook calldata encoding and return decoding functions (offline, 0 RPC).
//!
//! Handled Selectors:
//!   - `0x07ef2190(bytes32 poolId) -> (uint24 F, uint24 b, bool enabled)`
//!   - `0xad091230(bytes32 poolId) -> (13 words; word 7 is creatorBps)`
//!   - `0xea26abcf() -> uint256 hookFeeBps`

use crate::hooks::types::HookError;
use rh_core::types::PoolId;
use ruint::aliases::U256;

pub const SEL_07EF2190: [u8; 4] = [0x07, 0xef, 0x21, 0x90];
pub const SEL_AD091230: [u8; 4] = [0xad, 0x09, 0x12, 0x30];
pub const SEL_EA26ABCF: [u8; 4] = [0xea, 0x26, 0xab, 0xcf];

/// Encapsulated parameters for modeled hooks.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum HookParams {
    Hook64e9 {
        fee_pips: u32,
        b_bps: u32,
        enabled: bool,
    },
    HookE5e7 {
        creator_bps: u32,
        hook_fee_bps: u32,
    },
    PassThrough,
    ConstBps {
        bps: u32,
    },
}

/// Converts PoolId to 32-byte representation.
pub fn pool_id_to_bytes32(pool_id: &PoolId) -> [u8; 32] {
    match pool_id {
        PoolId::V4(id) => *id,
        PoolId::Address(addr) => {
            let mut b = [0u8; 32];
            b[12..32].copy_from_slice(addr);
            b
        }
    }
}

/// Encodes calldata for `0x07ef2190(bytes32 poolId)`.
pub fn encode_07ef2190(pool_id: &PoolId) -> Vec<u8> {
    let mut out = Vec::with_capacity(36);
    out.extend_from_slice(&SEL_07EF2190);
    out.extend_from_slice(&pool_id_to_bytes32(pool_id));
    out
}


/// Decodes return data from `0x07ef2190`: `(uint24 F, uint24 b, bool enabled)`.
pub fn decode_07ef2190(data: &[u8]) -> Result<(u32, u32, bool), HookError> {
    if data.len() < 96 {
        return Err(HookError::DecodingError(format!(
            "Insufficient return data for 0x07ef2190: got {} bytes, expected >= 96",
            data.len()
        )));
    }

    let f_u256 = U256::from_be_slice(&data[0..32]);
    let b_u256 = U256::from_be_slice(&data[32..64]);
    let enabled_u256 = U256::from_be_slice(&data[64..96]);

    let f_pips: u32 = f_u256
        .try_into()
        .map_err(|_| HookError::OutOfBounds("fee_pips overflows u32".to_string()))?;
    let b_bps: u32 = b_u256
        .try_into()
        .map_err(|_| HookError::OutOfBounds("b_bps overflows u32".to_string()))?;
    let enabled = !enabled_u256.is_zero();

    if f_pips >= 1_000_000 {
        return Err(HookError::OutOfBounds(format!(
            "fee_pips {} exceeds max 1_000_000",
            f_pips
        )));
    }
    if b_bps > 10000 {
        return Err(HookError::OutOfBounds(format!(
            "b_bps {} exceeds max 10000",
            b_bps
        )));
    }

    Ok((f_pips, b_bps, enabled))
}

/// Encodes calldata for `0xad091230(bytes32 poolId)`.
pub fn encode_ad091230(pool_id: &PoolId) -> Vec<u8> {
    let mut out = Vec::with_capacity(36);
    out.extend_from_slice(&SEL_AD091230);
    out.extend_from_slice(&pool_id_to_bytes32(pool_id));
    out
}

/// Decodes `creatorBps` from word 7 (0-indexed, bytes 224..256) of `0xad091230`.
pub fn decode_ad091230_creator_bps(data: &[u8]) -> Result<u32, HookError> {
    if data.len() < 256 {
        return Err(HookError::DecodingError(format!(
            "Insufficient return data for 0xad091230: got {} bytes, expected >= 256 (8 words)",
            data.len()
        )));
    }

    // Word 7: 7 * 32 = 224
    let word7 = U256::from_be_slice(&data[224..256]);
    let creator_bps: u32 = word7
        .try_into()
        .map_err(|_| HookError::OutOfBounds("creator_bps overflows u32".to_string()))?;

    if creator_bps > 10000 {
        return Err(HookError::OutOfBounds(format!(
            "creator_bps {} exceeds max 10000",
            creator_bps
        )));
    }

    Ok(creator_bps)
}

/// Encodes calldata for `0xea26abcf()`.
pub fn encode_ea26abcf() -> Vec<u8> {
    SEL_EA26ABCF.to_vec()
}

/// Decodes `hookFeeBps` from `0xea26abcf()`.
pub fn decode_ea26abcf(data: &[u8]) -> Result<u32, HookError> {
    if data.len() < 32 {
        return Err(HookError::DecodingError(format!(
            "Insufficient return data for 0xea26abcf: got {} bytes, expected >= 32",
            data.len()
        )));
    }

    let val = U256::from_be_slice(&data[0..32]);
    let hook_fee_bps: u32 = val
        .try_into()
        .map_err(|_| HookError::OutOfBounds("hook_fee_bps overflows u32".to_string()))?;

    if hook_fee_bps > 10000 {
        return Err(HookError::OutOfBounds(format!(
            "hook_fee_bps {} exceeds max 10000",
            hook_fee_bps
        )));
    }

    Ok(hook_fee_bps)
}
