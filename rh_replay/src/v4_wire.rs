//! Offline V4 Registry wiring and candidate diagnostic module (`rh_replay::v4_wire`).
//!
//! Provides strict, fail-closed offline wiring from historical verified Uniswap V4 PoolKey
//! registries into the existing `ThreeLegTokenGraph` and candidate route enumerator.
//!
//! Hard constraints:
//! - Pool identifiers are strictly `PoolId::V4([u8; 32])`.
//! - Native ETH address (`0x0000000000000000000000000000000000000000`) is valid.
//! - Non-zero hooks are rejected in this initial bounded subset.
//! - Token sorting (token0 < token1) is strictly enforced.
//! - Static fee is treated purely as metadata; liquidity, ticks, and slot0 are NOT fabricated.
//! - Offline diagnostics strictly yield `qualified_quotes = 0`, `send = false`, `NOT_READY`.

use std::collections::{HashMap, HashSet};
use std::fmt;

use rh_core::types::{PoolId, PoolMeta};
use crate::three_leg::{ThreeLegCandidateRoute, ThreeLegTokenGraph};
use serde::{Deserialize, Serialize};

/// Error conditions during V4 registry wiring and validation.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum V4WireError {
    InvalidPoolIdHex(String),
    InvalidPoolIdLength { expected: usize, got: usize },
    InvalidTokenHex(String),
    InvalidTokenLength { expected: usize, got: usize },
    DuplicateTokens { pool_id: String },
    TokenOrderInvalid { token0: String, token1: String, pool_id: String },
    NonZeroHookNotSupported { hook: String, pool_id: String },
    DuplicatePoolId(String),
    NotV4Venue(String),
    PoolNotResolved(String),
    MissingField(String),
    JsonParseError(String),
}

impl fmt::Display for V4WireError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::InvalidPoolIdHex(e) => write!(f, "INVALID_POOL_ID_HEX: {}", e),
            Self::InvalidPoolIdLength { expected, got } => {
                write!(f, "INVALID_POOL_ID_LENGTH: expected {}, got {}", expected, got)
            }
            Self::InvalidTokenHex(e) => write!(f, "INVALID_TOKEN_HEX: {}", e),
            Self::InvalidTokenLength { expected, got } => {
                write!(f, "INVALID_TOKEN_LENGTH: expected {}, got {}", expected, got)
            }
            Self::DuplicateTokens { pool_id } => {
                write!(f, "DUPLICATE_TOKENS_IN_POOL: {}", pool_id)
            }
            Self::TokenOrderInvalid { token0, token1, pool_id } => {
                write!(f, "TOKEN_ORDER_INVALID (token0 >= token1): {} >= {} in pool {}", token0, token1, pool_id)
            }
            Self::NonZeroHookNotSupported { hook, pool_id } => {
                write!(f, "NON_ZERO_HOOK_NOT_SUPPORTED: {} in pool {}", hook, pool_id)
            }
            Self::DuplicatePoolId(p) => write!(f, "DUPLICATE_POOL_ID: {}", p),
            Self::NotV4Venue(p) => write!(f, "NOT_V4_VENUE: {}", p),
            Self::PoolNotResolved(p) => write!(f, "POOL_NOT_RESOLVED: {}", p),
            Self::MissingField(fld) => write!(f, "MISSING_FIELD: {}", fld),
            Self::JsonParseError(e) => write!(f, "JSON_PARSE_ERROR: {}", e),
        }
    }
}

impl std::error::Error for V4WireError {}

/// Raw schema of a V4 PoolKey entry from JSON metadata.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct V4PoolKeyRaw {
    pub pool: String,
    pub token0: String,
    pub token1: String,
    pub fee: u32,
    #[serde(default)]
    pub tick_spacing: Option<i32>,
    #[serde(rename = "tickSpacing", default)]
    pub tick_spacing_camel: Option<i32>,
    #[serde(default)]
    pub hooks: Option<String>,
    #[serde(default)]
    pub venue: Option<String>,
    #[serde(default)]
    pub is_v4: Option<bool>,
    #[serde(default)]
    pub status: Option<String>,
}

/// Parses a 20-byte address hex string, allowing optional 0x prefix.
pub fn parse_address_strict(s: &str) -> Result<[u8; 20], V4WireError> {
    let clean = s.strip_prefix("0x").unwrap_or(s);
    if clean.len() != 40 {
        return Err(V4WireError::InvalidTokenLength {
            expected: 40,
            got: clean.len(),
        });
    }
    let mut out = [0u8; 20];
    hex::decode_to_slice(clean, &mut out).map_err(|e| V4WireError::InvalidTokenHex(e.to_string()))?;
    Ok(out)
}

/// Parses a 32-byte bytes32 hash hex string into `PoolId::V4([u8; 32])`.
pub fn parse_v4_pool_id_strict(s: &str) -> Result<PoolId, V4WireError> {
    let clean = s.strip_prefix("0x").unwrap_or(s);
    if clean.len() != 64 {
        return Err(V4WireError::InvalidPoolIdLength {
            expected: 64,
            got: clean.len(),
        });
    }
    let mut out = [0u8; 32];
    hex::decode_to_slice(clean, &mut out).map_err(|e| V4WireError::InvalidPoolIdHex(e.to_string()))?;
    Ok(PoolId::V4(out))
}

/// Validates raw V4 pool key metadata and converts into `(PoolId, PoolMeta)`.
pub fn validate_and_convert_v4_pool(raw: &V4PoolKeyRaw) -> Result<(PoolId, PoolMeta), V4WireError> {
    let pool_id = parse_v4_pool_id_strict(&raw.pool)?;
    let t0 = parse_address_strict(&raw.token0)?;
    let t1 = parse_address_strict(&raw.token1)?;

    if t0 == t1 {
        return Err(V4WireError::DuplicateTokens {
            pool_id: raw.pool.clone(),
        });
    }

    // Uniswap v4 specification requires currency0 < currency1
    if t0 >= t1 {
        return Err(V4WireError::TokenOrderInvalid {
            token0: raw.token0.clone(),
            token1: raw.token1.clone(),
            pool_id: raw.pool.clone(),
        });
    }

    let hook_bytes = if let Some(h) = &raw.hooks {
        let parsed = parse_address_strict(h)?;
        if parsed != [0u8; 20] {
            return Err(V4WireError::NonZeroHookNotSupported {
                hook: h.clone(),
                pool_id: raw.pool.clone(),
            });
        }
        parsed
    } else {
        [0u8; 20]
    };

    if let Some(is_v4) = raw.is_v4 {
        if !is_v4 {
            return Err(V4WireError::NotV4Venue(raw.pool.clone()));
        }
    }
    if let Some(status) = &raw.status {
        if status != "RESOLVED" {
            return Err(V4WireError::PoolNotResolved(raw.pool.clone()));
        }
    }

    let tick_sp = raw.tick_spacing.or(raw.tick_spacing_camel);

    let meta = PoolMeta {
        token0: t0,
        token1: t1,
        fee: Some(raw.fee),
        is_v3: false,
        is_v4: true,
        tick_spacing: tick_sp,
        hooks: Some(hook_bytes),
        usd_volume: None,
        factory: None,
    };

    Ok((pool_id, meta))
}

/// Loads a map of `PoolId -> PoolMeta` from the `v4_pool_key_static_metadata_from_upstream_basis`
/// section of `RANKING_FINAL_VERIFIED.json`.
pub fn load_v4_registry_from_ranking_json(json_str: &str) -> Result<HashMap<PoolId, PoolMeta>, V4WireError> {
    let root: serde_json::Value = serde_json::from_str(json_str)
        .map_err(|e| V4WireError::JsonParseError(e.to_string()))?;

    let v4_section = root
        .get("v4_pool_key_static_metadata_from_upstream_basis")
        .ok_or_else(|| V4WireError::MissingField("v4_pool_key_static_metadata_from_upstream_basis".to_string()))?;

    let map_obj = v4_section
        .as_object()
        .ok_or_else(|| V4WireError::JsonParseError("v4 metadata section must be an object".to_string()))?;

    let mut result = HashMap::new();
    let mut seen_ids = HashSet::new();

    for (k, v) in map_obj {
        let mut raw_entry: V4PoolKeyRaw = serde_json::from_value(v.clone())
            .map_err(|e| V4WireError::JsonParseError(format!("{}: {}", k, e)))?;
        
        // Ensure pool field matches the key
        if raw_entry.pool.is_empty() {
            raw_entry.pool = k.clone();
        }

        let (pid, meta) = validate_and_convert_v4_pool(&raw_entry)?;
        if !seen_ids.insert(pid) {
            return Err(V4WireError::DuplicatePoolId(pid.to_hex()));
        }
        result.insert(pid, meta);
    }

    Ok(result)
}

/// Summary report of the offline V4 candidate wiring diagnostic.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct V4DiagnosticSummary {
    pub total_pools_loaded: usize,
    pub total_unique_tokens: usize,
    pub total_candidate_cycles: usize,
    pub total_unique_pool_sets: usize,
    pub cycles: Vec<ThreeLegCandidateRoute>,
    pub qualified_quotes_count: usize,
    pub send_allowed: bool,
    pub state_readiness: String,
    pub limitation_note: String,
}

/// Runs offline graph construction and 3-leg cycle enumeration on loaded V4 pool metadata.
pub fn run_v4_offline_diagnostics(
    pool_metas: &HashMap<PoolId, PoolMeta>,
) -> V4DiagnosticSummary {
    let graph = ThreeLegTokenGraph::build(pool_metas);
    let cycles = graph.enumerate_oracle_all_cycles();

    let mut unique_tokens = HashSet::new();
    for meta in pool_metas.values() {
        unique_tokens.insert(meta.token0);
        unique_tokens.insert(meta.token1);
    }

    let mut unique_pool_sets = HashSet::new();
    for c in &cycles {
        let mut sorted_pools = c.pools;
        sorted_pools.sort();
        unique_pool_sets.insert(sorted_pools);
    }

    V4DiagnosticSummary {
        total_pools_loaded: pool_metas.len(),
        total_unique_tokens: unique_tokens.len(),
        total_candidate_cycles: cycles.len(),
        total_unique_pool_sets: unique_pool_sets.len(),
        cycles,
        qualified_quotes_count: 0,
        send_allowed: false,
        state_readiness: "NOT_READY".to_string(),
        limitation_note: "Historical fee is metadata only; runtime slot0/ticks/liquidity absent; candidate topology exists != qualified quote or same-block discovery".to_string(),
    }
}
