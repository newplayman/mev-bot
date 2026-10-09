//! Offline V4 Registry wiring and candidate diagnostic module (`rh_replay::v4_wire`).
//!
//! Provides strict, fail-closed offline wiring from historical verified Uniswap V4 PoolKey
//! registries into the existing `ThreeLegTokenGraph` and candidate route enumerator.
//!
//! Hard constraints:
//! - Pool identifiers are strictly `PoolId::V4([u8; 32])`.
//! - Native ETH address (`0x0000000000000000000000000000000000000000`) is valid.
//! - Non-zero hooks are rejected in this initial bounded subset.
//! - Missing hooks cannot be defaulted to zero hooks; missing hooks field is rejected.
//! - Conflicting tickSpacing fields or invalid tick spacing range are rejected.
//! - Static fee exceeding 1,000,000 (100%) is rejected.
//! - Map key and internal pool field mismatch is rejected.
//! - Token sorting (token0 < token1) is strictly enforced.
//! - Static fee is treated purely as metadata; liquidity, ticks, and slot0 are NOT fabricated.
//! - Historical PoolKey binding provenance is explicitly tracked.
//! - Offline diagnostics strictly yield `qualified_quotes = 0`, `send = false`, `NOT_READY`.

use std::collections::{HashMap, HashSet};
use std::fmt;

use rh_core::types::{PoolId, PoolMeta};
use crate::three_leg::ThreeLegTokenGraph;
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
    KeyPoolMismatch { key: String, pool: String },
    TickSpacingConflict { snake: i32, camel: i32, pool_id: String },
    InvalidTickSpacingRange { tick_spacing: i32, pool_id: String },
    InvalidFeeRange { fee: u32, pool_id: String },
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
            Self::KeyPoolMismatch { key, pool } => {
                write!(f, "KEY_POOL_MISMATCH: key {} != pool field {}", key, pool)
            }
            Self::TickSpacingConflict { snake, camel, pool_id } => {
                write!(f, "TICK_SPACING_CONFLICT: tick_spacing {} != tickSpacing {} in pool {}", snake, camel, pool_id)
            }
            Self::InvalidTickSpacingRange { tick_spacing, pool_id } => {
                write!(f, "INVALID_TICK_SPACING_RANGE: tick_spacing {} outside valid range (1..=32767) in pool {}", tick_spacing, pool_id)
            }
            Self::InvalidFeeRange { fee, pool_id } => {
                write!(f, "INVALID_FEE_RANGE: fee {} exceeds max static fee 1000000 (100%) in pool {}", fee, pool_id)
            }
            Self::JsonParseError(e) => write!(f, "JSON_PARSE_ERROR: {}", e),
        }
    }
}

impl std::error::Error for V4WireError {}

/// Raw schema of a V4 PoolKey entry from JSON metadata.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct V4PoolKeyRaw {
    #[serde(default)]
    pub pool: Option<String>,
    #[serde(default)]
    pub token0: Option<String>,
    #[serde(default)]
    pub token1: Option<String>,
    #[serde(default)]
    pub fee: Option<u32>,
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
    #[serde(default)]
    pub resolved_via_method: Option<String>,
    #[serde(default)]
    pub block_source: Option<u64>,
    #[serde(default)]
    pub swap_events_count: Option<u64>,
}

/// Helper to format a 20-byte address as 0x-prefixed hex string.
pub fn format_address_hex(addr: &[u8; 20]) -> String {
    format!("0x{}", hex::encode(addr))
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

/// Explicit metadata record for an individual V4 pool with provenance tracking.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct V4PoolMetadataRecord {
    pub pool_id: String,
    pub token0: String,
    pub token1: String,
    pub fee: u32,
    pub tick_spacing: i32,
    pub hooks: String,
    pub is_v4: bool,
    pub venue: String,
    pub provenance: String,
    pub binding_status: String,
    pub keccak_binding_verified_external: bool,
    pub state_qualification: String,
}

/// Validates raw V4 pool key metadata and converts into `(PoolId, PoolMeta, V4PoolMetadataRecord)`.
pub fn validate_and_convert_v4_pool(
    raw: &V4PoolKeyRaw,
) -> Result<(PoolId, PoolMeta, V4PoolMetadataRecord), V4WireError> {
    let pool_str = raw
        .pool
        .as_deref()
        .ok_or_else(|| V4WireError::MissingField("pool".to_string()))?;
    let pool_id = parse_v4_pool_id_strict(pool_str)?;

    let t0_str = raw
        .token0
        .as_deref()
        .ok_or_else(|| V4WireError::MissingField("token0".to_string()))?;
    let t0 = parse_address_strict(t0_str)?;

    let t1_str = raw
        .token1
        .as_deref()
        .ok_or_else(|| V4WireError::MissingField("token1".to_string()))?;
    let t1 = parse_address_strict(t1_str)?;

    if t0 == t1 {
        return Err(V4WireError::DuplicateTokens {
            pool_id: pool_str.to_string(),
        });
    }

    // Uniswap v4 specification requires currency0 < currency1
    if t0 >= t1 {
        return Err(V4WireError::TokenOrderInvalid {
            token0: t0_str.to_string(),
            token1: t1_str.to_string(),
            pool_id: pool_str.to_string(),
        });
    }

    // Strict hooks validation: missing hooks cannot be defaulted to zero hook!
    let hook_str = raw
        .hooks
        .as_deref()
        .ok_or_else(|| V4WireError::MissingField("hooks".to_string()))?;
    let hook_bytes = parse_address_strict(hook_str)?;
    if hook_bytes != [0u8; 20] {
        return Err(V4WireError::NonZeroHookNotSupported {
            hook: hook_str.to_string(),
            pool_id: pool_str.to_string(),
        });
    }

    // Strict fee validation
    let fee = raw
        .fee
        .ok_or_else(|| V4WireError::MissingField("fee".to_string()))?;
    if fee > 1_000_000 {
        return Err(V4WireError::InvalidFeeRange {
            fee,
            pool_id: pool_str.to_string(),
        });
    }

    // Strict tick_spacing / tickSpacing validation
    let tick_sp = match (raw.tick_spacing, raw.tick_spacing_camel) {
        (Some(s), Some(c)) if s != c => {
            return Err(V4WireError::TickSpacingConflict {
                snake: s,
                camel: c,
                pool_id: pool_str.to_string(),
            });
        }
        (Some(s), _) => s,
        (None, Some(c)) => c,
        (None, None) => return Err(V4WireError::MissingField("tick_spacing".to_string())),
    };

    if tick_sp <= 0 || tick_sp > 32767 {
        return Err(V4WireError::InvalidTickSpacingRange {
            tick_spacing: tick_sp,
            pool_id: pool_str.to_string(),
        });
    }

    match raw.venue.as_deref() {
        Some("uniswap_v4") => {}
        _ => return Err(V4WireError::NotV4Venue(pool_str.to_string())),
    }
    match raw.is_v4 {
        Some(true) => {}
        _ => return Err(V4WireError::NotV4Venue(pool_str.to_string())),
    }
    match raw.status.as_deref() {
        Some("RESOLVED") => {}
        _ => return Err(V4WireError::PoolNotResolved(pool_str.to_string())),
    }

    let meta = PoolMeta {
        token0: t0,
        token1: t1,
        fee: Some(fee),
        is_v3: false,
        is_v4: true,
        tick_spacing: Some(tick_sp),
        hooks: Some(hook_bytes),
        usd_volume: None,
        factory: None,
    };

    let record = V4PoolMetadataRecord {
        pool_id: pool_id.to_hex(),
        token0: format_address_hex(&t0),
        token1: format_address_hex(&t1),
        fee,
        tick_spacing: tick_sp,
        hooks: format_address_hex(&hook_bytes),
        is_v4: true,
        venue: "uniswap_v4".to_string(),
        provenance: "HISTORICAL_VERIFIED_G7_EXTERNAL".to_string(),
        binding_status: "HISTORICAL_EVIDENCE_ONLY_NOT_CURRENT_ELIGIBILITY".to_string(),
        keccak_binding_verified_external: true,
        state_qualification: "NOT_QUALIFIED_CURRENT_STATE".to_string(),
    };

    Ok((pool_id, meta, record))
}

/// Loads a map of `PoolId -> PoolMeta` and corresponding metadata records from the
/// `v4_pool_key_static_metadata_from_upstream_basis` section of `RANKING_FINAL_VERIFIED.json`.
pub fn load_v4_registry_from_ranking_json(
    json_str: &str,
) -> Result<(HashMap<PoolId, PoolMeta>, Vec<V4PoolMetadataRecord>), V4WireError> {
    let root: serde_json::Value = serde_json::from_str(json_str)
        .map_err(|e| V4WireError::JsonParseError(e.to_string()))?;

    let v4_section = root
        .get("v4_pool_key_static_metadata_from_upstream_basis")
        .ok_or_else(|| V4WireError::MissingField("v4_pool_key_static_metadata_from_upstream_basis".to_string()))?;

    let map_obj = v4_section
        .as_object()
        .ok_or_else(|| V4WireError::JsonParseError("v4 metadata section must be an object".to_string()))?;

    let mut metas = HashMap::new();
    let mut records = Vec::new();
    let mut seen_ids = HashSet::new();

    // Deterministic sorted iteration by key
    let mut keys: Vec<&String> = map_obj.keys().collect();
    keys.sort();

    for k in keys {
        let v = &map_obj[k];
        let raw_entry: V4PoolKeyRaw = serde_json::from_value(v.clone())
            .map_err(|e| V4WireError::JsonParseError(format!("{}: {}", k, e)))?;

        // Fail-closed check: pool field must exist and strictly match the map key
        let pool_field = raw_entry
            .pool
            .as_deref()
            .ok_or_else(|| V4WireError::MissingField("pool".to_string()))?;

        let norm_k = k.strip_prefix("0x").unwrap_or(k).to_ascii_lowercase();
        let norm_pool = pool_field.strip_prefix("0x").unwrap_or(pool_field).to_ascii_lowercase();

        if norm_k != norm_pool {
            return Err(V4WireError::KeyPoolMismatch {
                key: k.clone(),
                pool: pool_field.to_string(),
            });
        }

        let (pid, meta, record) = validate_and_convert_v4_pool(&raw_entry)?;
        if !seen_ids.insert(pid) {
            return Err(V4WireError::DuplicatePoolId(pid.to_hex()));
        }
        metas.insert(pid, meta);
        records.push(record);
    }

    Ok((metas, records))
}

/// Explicit candidate cycle record detailing pools, tokens, fees, and direction.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct V4CandidateCycleRecord {
    pub cycle_index: usize,
    pub direction: String,
    pub is_reverse: bool,
    pub pools: Vec<String>,
    pub tokens: Vec<String>,
    pub fees: Vec<Option<u32>>,
}

/// Data boundary and absence declaration to ensure zero fabrication.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct V4DataBoundaryDeclaration {
    pub slot0: String,
    pub liquidity: String,
    pub tick_state: String,
    pub runtime_hash: String,
    pub historical_static_topology_source: String,
    pub candidate_topology_exists_not_equal_to_qualified_quote: bool,
}

/// Summary report of the offline V4 candidate wiring diagnostic.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct V4DiagnosticSummary {
    pub total_pools_loaded: usize,
    pub total_unique_tokens: usize,
    pub total_candidate_cycles: usize,
    pub total_unique_pool_sets: usize,
    pub pools_metadata: Vec<V4PoolMetadataRecord>,
    pub candidate_cycles: Vec<V4CandidateCycleRecord>,
    pub qualified_quotes_count: usize,
    pub send_allowed: bool,
    pub state_readiness: String,
    pub data_boundary_declaration: V4DataBoundaryDeclaration,
    pub limitation_note: String,
}

/// Runs offline graph construction and 3-leg cycle enumeration on loaded V4 pool metadata.
pub fn run_v4_offline_diagnostics(
    pool_metas: &HashMap<PoolId, PoolMeta>,
    pools_metadata: Vec<V4PoolMetadataRecord>,
) -> V4DiagnosticSummary {
    let graph = ThreeLegTokenGraph::build(pool_metas);
    let cycles = graph.enumerate_oracle_all_cycles();

    let mut unique_tokens = HashSet::new();
    for meta in pool_metas.values() {
        unique_tokens.insert(meta.token0);
        unique_tokens.insert(meta.token1);
    }

    let mut unique_pool_sets = HashSet::new();
    let mut candidate_cycles = Vec::new();

    for (i, c) in cycles.iter().enumerate() {
        let mut sorted_pools = c.pools;
        sorted_pools.sort();
        unique_pool_sets.insert(sorted_pools);

        let direction = if c.is_reverse { "REVERSE" } else { "FORWARD" };
        let pools_hex: Vec<String> = c.pools.iter().map(|p| p.to_hex()).collect();
        let tokens_hex: Vec<String> = c.tokens.iter().map(format_address_hex).collect();
        let fees: Vec<Option<u32>> = c
            .pools
            .iter()
            .map(|p| pool_metas.get(p).and_then(|m| m.fee))
            .collect();

        candidate_cycles.push(V4CandidateCycleRecord {
            cycle_index: i,
            direction: direction.to_string(),
            is_reverse: c.is_reverse,
            pools: pools_hex,
            tokens: tokens_hex,
            fees,
        });
    }

    V4DiagnosticSummary {
        total_pools_loaded: pool_metas.len(),
        total_unique_tokens: unique_tokens.len(),
        total_candidate_cycles: cycles.len(),
        total_unique_pool_sets: unique_pool_sets.len(),
        pools_metadata,
        candidate_cycles,
        qualified_quotes_count: 0,
        send_allowed: false,
        state_readiness: "NOT_READY".to_string(),
        data_boundary_declaration: V4DataBoundaryDeclaration {
            slot0: "ABSENT_NOT_FABRICATED".to_string(),
            liquidity: "ABSENT_NOT_FABRICATED".to_string(),
            tick_state: "ABSENT_NOT_FABRICATED".to_string(),
            runtime_hash: "ABSENT_NOT_FABRICATED".to_string(),
            historical_static_topology_source: "HISTORICAL_STATIC_TOPOLOGY_G7_BASIS_NOT_FEED_SAMPLE".to_string(),
            candidate_topology_exists_not_equal_to_qualified_quote: true,
        },
        limitation_note: "Historical fee is metadata only; runtime slot0/ticks/liquidity absent; candidate topology exists != qualified quote or same-block discovery".to_string(),
    }
}

/// Single replay match record for one historical transaction.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct HistoricalReplayTxRecord {
    pub tx_hash: String,
    pub block_number: u64,
    pub rank: usize,
    pub touched_pools: Vec<String>,
    pub rust_call_status: String,
    pub matched_route_canonical_keys: Vec<String>,
    pub matched_candidate_count: usize,
    pub latency_nanos: u64,
}

/// Non-percentile-of-percentile latency statistics computed directly across all raw samples.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct ReplayLatencyStats {
    pub total_samples: usize,
    pub p50_nanos: u64,
    pub p99_nanos: u64,
    pub min_nanos: u64,
    pub max_nanos: u64,
    pub mean_nanos: f64,
}

/// Full summary of historical touched-pool discovery replay on top-3 pool sets.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct HistoricalDiscoveryReplaySummary {
    pub replay_nature: String,
    pub canonical_discovery_rate: String,
    pub top_sets_evaluated: usize,
    pub total_transactions_evaluated: usize,
    pub total_rust_calls: usize,
    pub matched_transactions_count: usize,
    pub unmatched_transactions_count: usize,
    pub unsupported_or_missing_input_count: usize,
    pub latency_stats: ReplayLatencyStats,
    pub latency_samples_nanos: Vec<u64>,
    pub transactions_records: Vec<HistoricalReplayTxRecord>,
    pub limitation_note: String,
}

/// Combined execution output for CLI serialization.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct V4CliExecutionOutput {
    pub v4_static_diagnostic: V4DiagnosticSummary,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub historical_discovery_replay: Option<HistoricalDiscoveryReplaySummary>,
}

/// Runs historical touched-pool discovery replay over the top-3 pool sets in RANKING_FINAL_VERIFIED.json.
///
/// Constraints strictly maintained:
/// - Receipts-conditioned historical topology reachability, NOT forward same-block discovery.
/// - Canonical discovery rate explicitly reported as "UNKNOWN".
/// - Bounded strictly to <= 3 top pool sets, no full corpus re-scan.
/// - Latency percentiles computed directly from flat raw samples (no percentile-of-percentile).
pub fn run_historical_top3_discovery_replay(
    ranking_json_str: &str,
    pool_metas: &HashMap<PoolId, PoolMeta>,
) -> Result<HistoricalDiscoveryReplaySummary, V4WireError> {
    let graph = ThreeLegTokenGraph::build(pool_metas);

    let root: serde_json::Value = serde_json::from_str(ranking_json_str)
        .map_err(|e| V4WireError::JsonParseError(e.to_string()))?;

    let top_sets = root
        .get("top_exact_pool_sets_global")
        .and_then(|v| v.as_array())
        .ok_or_else(|| V4WireError::MissingField("top_exact_pool_sets_global".to_string()))?;

    let mut tx_records = Vec::new();
    let mut latency_samples = Vec::new();
    let mut total_rust_calls = 0usize;
    let mut matched_count = 0usize;
    let mut unmatched_count = 0usize;
    let mut unsupported_count = 0usize;

    // Strictly bounded to <= 3 top sets
    let sets_to_eval = top_sets.iter().take(3);
    let mut sets_evaluated_count = 0usize;

    for (set_idx, set_val) in sets_to_eval.enumerate() {
        sets_evaluated_count += 1;
        let rank = set_val.get("rank").and_then(|r| r.as_u64()).unwrap_or((set_idx + 1) as u64) as usize;

        let txs = match set_val.get("transactions").and_then(|t| t.as_array()) {
            Some(arr) => arr,
            None => continue,
        };

        for tx_val in txs {
            let tx_hash = tx_val
                .get("tx_hash")
                .and_then(|h| h.as_str())
                .unwrap_or("")
                .to_string();

            let block_number = tx_val
                .get("block_number")
                .and_then(|b| {
                    if let Some(n) = b.as_u64() {
                        Some(n)
                    } else if let Some(s) = b.as_str() {
                        s.parse::<u64>().ok()
                    } else {
                        None
                    }
                })
                .unwrap_or(0);

            // Extract touched pool identifiers
            let mut touched_pool_ids = HashSet::new();
            let mut touched_pool_strings = Vec::new();
            let mut has_unsupported = false;

            if let Some(pool_order) = tx_val.get("pool_order").and_then(|p| p.as_array()) {
                for p in pool_order {
                    if let Some(p_str) = p.as_str() {
                        touched_pool_strings.push(p_str.to_string());
                        match parse_v4_pool_id_strict(p_str) {
                            Ok(pid) => {
                                if !pool_metas.contains_key(&pid) {
                                    has_unsupported = true;
                                }
                                touched_pool_ids.insert(pid);
                            }
                            Err(_) => {
                                has_unsupported = true;
                            }
                        }
                    }
                }
            }

            if has_unsupported || touched_pool_ids.is_empty() {
                unsupported_count += 1;
                tx_records.push(HistoricalReplayTxRecord {
                    tx_hash,
                    block_number,
                    rank,
                    touched_pools: touched_pool_strings,
                    rust_call_status: "UNSUPPORTED_OR_UNKNOWN_POOL".to_string(),
                    matched_route_canonical_keys: Vec::new(),
                    matched_candidate_count: 0,
                    latency_nanos: 0,
                });
                continue;
            }

            // Real single-call invocation into Rust graph touched-closure enumerator
            let start = std::time::Instant::now();
            let enum_res = graph.enumerate_touched_cycles(&touched_pool_ids, 100);
            let elapsed_nanos = start.elapsed().as_nanos() as u64;

            total_rust_calls += 1;
            latency_samples.push(elapsed_nanos);

            // Match candidate routes: routes whose set of pools equals the touched pool set
            let mut matched_canonical_keys = Vec::new();
            for cand in &enum_res.candidates {
                let cand_set: HashSet<PoolId> = cand.pools.iter().copied().collect();
                if cand_set == touched_pool_ids {
                    matched_canonical_keys.push(cand.canonical_key.clone());
                }
            }
            matched_canonical_keys.sort();
            matched_canonical_keys.dedup();

            let matched = !matched_canonical_keys.is_empty();
            if matched {
                matched_count += 1;
            } else {
                unmatched_count += 1;
            }

            tx_records.push(HistoricalReplayTxRecord {
                tx_hash,
                block_number,
                rank,
                touched_pools: touched_pool_strings,
                rust_call_status: "SUCCESS".to_string(),
                matched_route_canonical_keys: matched_canonical_keys.clone(),
                matched_candidate_count: matched_canonical_keys.len(),
                latency_nanos: elapsed_nanos,
            });
        }
    }

    // Compute non-percentile-of-percentile latency stats directly from raw samples
    let (p50_nanos, p99_nanos, min_nanos, max_nanos, mean_nanos) = if latency_samples.is_empty() {
        (0, 0, 0, 0, 0.0)
    } else {
        let mut sorted = latency_samples.clone();
        sorted.sort_unstable();
        let n = sorted.len();
        let p50 = sorted[n * 50 / 100];
        let p99_idx = ((n as f64 * 0.99).ceil() as usize).min(n) - 1;
        let p99 = sorted[p99_idx];
        let min_val = sorted[0];
        let max_val = sorted[n - 1];
        let sum: u64 = sorted.iter().sum();
        let mean = sum as f64 / n as f64;
        (p50, p99, min_val, max_val, mean)
    };

    let latency_stats = ReplayLatencyStats {
        total_samples: latency_samples.len(),
        p50_nanos,
        p99_nanos,
        min_nanos,
        max_nanos,
        mean_nanos,
    };

    Ok(HistoricalDiscoveryReplaySummary {
        replay_nature: "RECEIPT_CONDITIONED_HISTORICAL_TOPOLOGY_REACHABILITY".to_string(),
        canonical_discovery_rate: "UNKNOWN".to_string(),
        top_sets_evaluated: sets_evaluated_count,
        total_transactions_evaluated: tx_records.len(),
        total_rust_calls,
        matched_transactions_count: matched_count,
        unmatched_transactions_count: unmatched_count,
        unsupported_or_missing_input_count: unsupported_count,
        latency_stats,
        latency_samples_nanos: latency_samples,
        transactions_records: tx_records,
        limitation_note: "Receipt-conditioned offline reachability only. Proves that touched pool closure yields valid candidate routes in Rust graph. Does NOT prove forward same-block or qb1 discovery. Canonical discovery rate remains UNKNOWN.".to_string(),
    })
}

