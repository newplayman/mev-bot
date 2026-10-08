pub use rh_core::types::{
    format_address, format_b256, parse_address, parse_b256, PoolId, PoolMeta,
};
use serde::{Deserialize, Serialize};
use smallvec::SmallVec;
use std::collections::{HashMap, HashSet};

/// Helper to parse u64 from JSON number or string (decimal or 0x-hex).
pub fn parse_u64_flexible(val: Option<&serde_json::Value>) -> u64 {
    match val {
        Some(serde_json::Value::Number(n)) => n.as_u64().unwrap_or(0),
        Some(serde_json::Value::String(s)) => {
            if let Some(clean) = s.strip_prefix("0x") {
                u64::from_str_radix(clean, 16).unwrap_or(0)
            } else if let Ok(n) = s.parse::<u64>() {
                n
            } else {
                u64::from_str_radix(s, 16).unwrap_or(0)
            }
        }
        _ => 0,
    }
}

/// Raw log line parsed from corpus JSONL.
#[derive(Debug, Clone, Deserialize)]
pub struct RawLog {
    pub address: Option<String>,
    #[serde(default)]
    pub topics: Vec<String>,
    #[serde(default)]
    pub data: Option<String>,
    #[serde(rename = "blockNumber")]
    pub block_number: Option<serde_json::Value>,
    #[serde(rename = "blockHash", default)]
    pub block_hash: Option<String>,
    #[serde(rename = "logIndex")]
    pub log_index: Option<serde_json::Value>,
    #[serde(rename = "transactionIndex")]
    pub transaction_index: Option<serde_json::Value>,
    #[serde(rename = "transactionHash")]
    pub transaction_hash: Option<String>,
    #[serde(default)]
    pub removed: Option<bool>,
    #[serde(rename = "_recv_ns", default)]
    pub recv_ns: Option<u64>,
    #[serde(rename = "_recv_wall", default)]
    pub recv_wall: Option<f64>,
    /// Exact IEEE-754 bit pattern of _recv_wall; preferred over _recv_wall when present.
    #[serde(rename = "_recv_wall_bits", default)]
    pub recv_wall_bits: Option<u64>,
}

/// Parsed log owned data ready to be borrowed into LogRef.
#[derive(Debug, Clone)]
pub struct DecodedLog {
    pub address: [u8; 20],
    pub topics: SmallVec<[[u8; 32]; 4]>,
    pub data: Vec<u8>,
    pub block: u64,
    pub log_index: u64,
    pub tx_index: u64,
    pub removed: bool,
    pub tx_hash: [u8; 32],
    pub recv_ns: Option<u64>,
    /// Wall clock as f64 seconds since UNIX epoch: either reconstructed from recv_wall_bits
    /// (bit-exact) or parsed from recv_wall (JSON f64, may lose 1 ULP on old corpora).
    pub recv_wall: Option<f64>,
}

impl RawLog {
    pub fn decode(&self) -> Result<DecodedLog, String> {
        let addr_str = self.address.as_deref().unwrap_or("");
        let address = parse_address(addr_str).map_err(|e| format!("Bad log address: {e}"))?;

        let mut topics = SmallVec::new();
        for t in &self.topics {
            let h = parse_b256(t).map_err(|e| format!("Bad topic: {e}"))?;
            topics.push(h);
        }

        let data = match &self.data {
            Some(d) => {
                let clean = d.strip_prefix("0x").unwrap_or(d);
                hex::decode(clean).map_err(|e| format!("Bad data hex: {e}"))?
            }
            None => Vec::new(),
        };

        let block = parse_u64_flexible(self.block_number.as_ref());
        let log_index = parse_u64_flexible(self.log_index.as_ref());
        let tx_index = parse_u64_flexible(self.transaction_index.as_ref());

        let tx_hash = match &self.transaction_hash {
            Some(h) => parse_b256(h).unwrap_or([0u8; 32]),
            None => [0u8; 32],
        };

        let removed = self.removed.unwrap_or(false);

        // Prefer bit-exact reconstruction; fall back to JSON f64 for old corpora.
        let recv_wall = self.recv_wall_bits.map(f64::from_bits).or(self.recv_wall);

        Ok(DecodedLog {
            address,
            topics,
            data,
            block,
            log_index,
            tx_index,
            removed,
            tx_hash,
            recv_ns: self.recv_ns,
            recv_wall,
        })
    }
}

/// Exported pool item in watchlist JSON.
#[derive(Debug, Clone, Deserialize)]
pub struct ExportedPool {
    pub pool: String,
    pub token0: Option<String>,
    pub token1: Option<String>,
    pub fee: Option<u32>,
    pub is_v3: bool,
    pub is_v4: bool,
    pub tick_spacing: Option<i32>,
    pub hooks: Option<String>,
    pub usd_volume: Option<f64>,
    #[serde(default)]
    pub usd_volume_hex: Option<String>,
    pub factory: Option<String>,
    pub fee_bps: f64,
    #[serde(default)]
    pub fee_bps_hex: Option<String>,
    pub fee_ok: bool,
    #[serde(default)]
    pub fee_status: Option<String>,
    pub venue: Option<String>,
}

impl ExportedPool {
    pub fn resolved_usd_volume(&self) -> Option<f64> {
        if let Some(h) = &self.usd_volume_hex {
            if let Ok(v) = rh_core::types::parse_hex_float(h) {
                return Some(v);
            }
        }
        self.usd_volume
    }

    pub fn resolved_fee_bps(&self) -> f64 {
        if let Some(h) = &self.fee_bps_hex {
            if let Ok(v) = rh_core::types::parse_hex_float(h) {
                return v;
            }
        }
        self.fee_bps
    }

    pub fn to_pool_meta(&self) -> Result<(PoolId, PoolMeta), String> {
        let pool_id: PoolId = self
            .pool
            .parse()
            .map_err(|e| format!("Failed to parse pool id {}: {}", self.pool, e))?;

        let token0 = parse_address(self.token0.as_deref().unwrap_or(""))
            .map_err(|e| format!("Bad token0 for {}: {}", self.pool, e))?;
        let token1 = parse_address(self.token1.as_deref().unwrap_or(""))
            .map_err(|e| format!("Bad token1 for {}: {}", self.pool, e))?;

        let hooks = match &self.hooks {
            Some(h) if h != "0x0000000000000000000000000000000000000000" => {
                parse_address(h).ok()
            }
            _ => None,
        };

        let factory = match &self.factory {
            Some(f) if f != "0x0000000000000000000000000000000000000000" => {
                parse_address(f).ok()
            }
            _ => None,
        };

        let usd_volume = self.resolved_usd_volume();

        let meta = PoolMeta {
            token0,
            token1,
            fee: self.fee,
            is_v3: self.is_v3,
            is_v4: self.is_v4,
            tick_spacing: self.tick_spacing,
            hooks,
            usd_volume,
            factory,
        };

        Ok((pool_id, meta))
    }
}

/// Pair index item in watchlist JSON.
#[derive(Debug, Clone, Deserialize)]
pub struct ExportedPairItem {
    pub pair: (String, String),
    pub pools: Vec<String>,
}

/// Overall watchlist export schema.
#[derive(Debug, Clone, Deserialize)]
pub struct ExportedWatchlist {
    #[serde(default)]
    pub v3_onchain_fee_venues: Vec<String>,
    pub pools: HashMap<String, ExportedPool>,
    pub pair_index: Vec<ExportedPairItem>,
}

pub type PairEntry = (([u8; 20], [u8; 20]), Vec<PoolId>);

/// In-memory runtime watchlist representation for rh_replay.
#[derive(Clone)]
pub struct RuntimeWatchlist {
    pub pool_meta: HashMap<PoolId, PoolMeta>,
    pub pool_props: HashMap<PoolId, ExportedPool>,
    pub pair_index: Vec<PairEntry>,
    pub pair_to_pools: HashMap<([u8; 20], [u8; 20]), Vec<PoolId>>,
    pub v3_onchain_venues: HashSet<String>,
}

impl RuntimeWatchlist {
    pub fn from_exported(exported: ExportedWatchlist) -> Result<Self, String> {
        let mut pool_meta = HashMap::new();
        let mut pool_props = HashMap::new();

        for exp in exported.pools.values() {
            let (pid, meta) = exp.to_pool_meta()?;
            pool_meta.insert(pid, meta);
            let mut prop = exp.clone();
            prop.usd_volume = prop.resolved_usd_volume();
            prop.fee_bps = prop.resolved_fee_bps();
            pool_props.insert(pid, prop);
        }

        let mut pair_index = Vec::new();
        let mut pair_to_pools = HashMap::new();

        for item in &exported.pair_index {
            let t0 = parse_address(&item.pair.0)
                .map_err(|e| format!("Bad pair token0 {}: {}", item.pair.0, e))?;
            let t1 = parse_address(&item.pair.1)
                .map_err(|e| format!("Bad pair token1 {}: {}", item.pair.1, e))?;
            let pair_key = (t0, t1);

            let mut pools = Vec::new();
            for p_str in &item.pools {
                let pid: PoolId = p_str
                    .parse()
                    .map_err(|e| format!("Bad pool id {} in pair_index: {}", p_str, e))?;
                pools.push(pid);
            }

            pair_index.push((pair_key, pools.clone()));
            pair_to_pools.insert(pair_key, pools);
        }

        let v3_onchain_venues: HashSet<String> = exported
            .v3_onchain_fee_venues
            .into_iter()
            .map(|v| v.to_lowercase())
            .collect();

        Ok(Self {
            pool_meta,
            pool_props,
            pair_index,
            pair_to_pools,
            v3_onchain_venues,
        })
    }
}

/// Oracle signal representation.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct OracleSignal {
    pub pool_cheap: String,
    pub pool_expensive: String,
    pub pair: (String, String),
    pub gap_bps: String,
    pub hurdle_bps: String,
    pub excess_bps: String,
    pub price_cheap: String,
    pub price_expensive: String,
    pub fee_cheap_bps: String,
    pub fee_expensive_bps: String,
    pub usd_volume_cheap: String,
    pub usd_volume_expensive: String,
    pub block_number: u64,
    pub gate_outcome: Option<String>,
    pub estimate: Option<serde_json::Value>,
    pub order: Option<serde_json::Value>,
}

/// Oracle dump record for a single log.
#[derive(Debug, Clone, Deserialize)]
pub struct OracleRecord {
    pub i: u64,
    pub block: u64,
    pub log_index: u64,
    pub address: String,
    pub applied: bool,
    pub pool_state_after: Option<serde_json::Value>,
    #[serde(default)]
    pub signals: Vec<OracleSignal>,
    pub skip_reason: Option<String>,
}

/// Classification category for mismatches.
#[allow(non_camel_case_types)]
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, Serialize, Deserialize)]
pub enum MismatchCategory {
    APPLIED_MISMATCH,
    SKIP_REASON_MISMATCH,
    STATE_FIELD_MISMATCH,
    STATE_PRESENCE_MISMATCH,
    SIGNAL_COUNT_MISMATCH,
    SIGNAL_FIELD_MISMATCH,
    SIGNALS_SKIPPED_ONCHAIN_FEE_UNTRUSTED,
    SIGNALS_SKIPPED_FEE_UNRESOLVED,
    GATE_OUTCOME_MISMATCH,
    ESTIMATE_FIELD_MISMATCH,
    ORDER_FIELD_MISMATCH,
    TAPE_MISS,
    UNEXPLAINED,
}

impl MismatchCategory {
    pub fn as_str(&self) -> &'static str {
        match self {
            Self::APPLIED_MISMATCH => "APPLIED_MISMATCH",
            Self::SKIP_REASON_MISMATCH => "SKIP_REASON_MISMATCH",
            Self::STATE_FIELD_MISMATCH => "STATE_FIELD_MISMATCH",
            Self::STATE_PRESENCE_MISMATCH => "STATE_PRESENCE_MISMATCH",
            Self::SIGNAL_COUNT_MISMATCH => "SIGNAL_COUNT_MISMATCH",
            Self::SIGNAL_FIELD_MISMATCH => "SIGNAL_FIELD_MISMATCH",
            Self::SIGNALS_SKIPPED_ONCHAIN_FEE_UNTRUSTED => "SIGNALS_SKIPPED_ONCHAIN_FEE_UNTRUSTED",
            Self::SIGNALS_SKIPPED_FEE_UNRESOLVED => "SIGNALS_SKIPPED_FEE_UNRESOLVED",
            Self::GATE_OUTCOME_MISMATCH => "GATE_OUTCOME_MISMATCH",
            Self::ESTIMATE_FIELD_MISMATCH => "ESTIMATE_FIELD_MISMATCH",
            Self::ORDER_FIELD_MISMATCH => "ORDER_FIELD_MISMATCH",
            Self::TAPE_MISS => "TAPE_MISS",
            Self::UNEXPLAINED => "UNEXPLAINED",
        }
    }
}

/// Recorded mismatch entry for mismatches.jsonl.
#[derive(Debug, Clone, Serialize)]
pub struct MismatchEntry {
    pub i: u64,
    pub block: u64,
    pub log_index: u64,
    pub category: String,
    pub message: String,
    pub rust_side: serde_json::Value,
    pub oracle_side: serde_json::Value,
}

/// Format f64 as exact Python float.hex() representation.
pub fn format_hex_float(val: f64) -> String {
    let bits = val.to_bits();
    let is_neg = (bits >> 63) != 0;
    let exp_bits = ((bits >> 52) & 0x7FF) as i32;
    let mant_bits = bits & 0x000F_FFFF_FFFF_FFFF;

    let sign_str = if is_neg { "-" } else { "" };

    if exp_bits == 0x7FF {
        if mant_bits == 0 {
            return format!("{}inf", sign_str);
        } else {
            return "nan".to_string();
        }
    }

    if exp_bits == 0 && mant_bits == 0 {
        return format!("{}0x0.0p+0", sign_str);
    }

    let (lead_digit, raw_exp, mant) = if exp_bits == 0 {
        (0, -1022, mant_bits)
    } else {
        (1, exp_bits - 1023, mant_bits)
    };

    let hex_mant = format!("{:013x}", mant);
    let exp_sign = if raw_exp >= 0 { "+" } else { "" };
    format!("{}0x{}.{}p{}{}", sign_str, lead_digit, hex_mant, exp_sign, raw_exp)
}

pub fn serialize_int_or_str(val: u64) -> serde_json::Value {
    if val >= 9_007_199_254_740_991 {
        serde_json::Value::String(val.to_string())
    } else {
        serde_json::Value::Number(serde_json::Number::from(val))
    }
}

pub fn serialize_u256_or_str(val: ruint::aliases::U256) -> serde_json::Value {
    if val >= ruint::aliases::U256::from(9_007_199_254_740_991u64) {
        serde_json::Value::String(val.to_string())
    } else {
        serde_json::Value::Number(serde_json::Number::from(val.to::<u64>()))
    }
}

pub const WALL_CLOCK_FIELDS: &[&str] = &[
    "detected_at_utc",
    "quote_completed_at_utc",
    "planned_submit_at_utc",
    "quote_started_at_utc",
    "signal_log_arrival_logs_utc",
    "signal_log_arrival_feed_utc",
    "market_refs_refreshed_at_utc",
    "local_quote_latency_ms",
    "local_estimate_cpu_ms",
    "rate_limit_wait_ms",
    "quote_queue_wait_ms",
];

pub const WETH_ADDRESS: [u8; 20] = [
    0x0b, 0xd7, 0xd3, 0x08, 0xf8, 0xe1, 0x63, 0x9f, 0xab, 0x98, 0x8d, 0xf1, 0x8a, 0x80, 0x11,
    0xf4, 0x1e, 0xac, 0xad, 0x73,
];
pub const USDG_ADDRESS: [u8; 20] = [
    0x5f, 0xc5, 0x36, 0x0d, 0x04, 0x00, 0xa0, 0xfd, 0x4f, 0x2a, 0xf5, 0x52, 0xad, 0xd0, 0x42,
    0xd7, 0x16, 0xf1, 0xd1, 0x68,
];
pub const USDC_ADDRESS: [u8; 20] = [
    0x2c, 0x03, 0xd6, 0x4e, 0x10, 0x17, 0x35, 0xa7, 0x03, 0xbc, 0x7d, 0x7f, 0x7f, 0xa0, 0x83,
    0xee, 0x91, 0xe5, 0xd3, 0x26,
];

#[derive(Debug, Clone, Deserialize)]
pub struct PairPersistenceEntry {
    pub close_le1_frac: Option<f64>,
    pub p_duration_le1: Option<f64>,
    pub duration_p50: Option<f64>,
    #[serde(default)]
    pub insufficient: bool,
}

#[derive(Debug, Clone, Default)]
pub struct PairPersistenceTable {
    pub entries: HashMap<String, PairPersistenceEntry>,
}

impl PairPersistenceTable {
    pub fn load_from_file<P: AsRef<std::path::Path>>(path: P) -> Result<Self, String> {
        let file = std::fs::File::open(path).map_err(|e| format!("Failed to open pair persistence file: {e}"))?;
        let reader = std::io::BufReader::new(file);
        let entries: HashMap<String, PairPersistenceEntry> = serde_json::from_reader(reader)
            .map_err(|e| format!("Failed to parse pair persistence table: {e}"))?;
        Ok(Self { entries })
    }

    pub fn make_pair_key(c_p: &str, e_p: &str) -> String {
        let p_a = c_p.to_lowercase();
        let p_b = e_p.to_lowercase();
        if p_a < p_b {
            format!("{}:{}", p_a, p_b)
        } else {
            format!("{}:{}", p_b, p_a)
        }
    }

    pub fn check_persistence(
        &self,
        cheap: &str,
        expensive: &str,
        max_close_le1: f64,
        unknown_policy: &str,
        min_p50: f64,
    ) -> Option<&'static str> {
        let key = Self::make_pair_key(cheap, expensive);
        let entry = self.entries.get(&key);

        let is_insufficient = entry.map(|e| e.insufficient).unwrap_or(false);
        let is_unknown = entry.is_none()
            || is_insufficient
            || (min_p50 > 0.0 && entry.and_then(|e| e.duration_p50).is_none())
            || (max_close_le1 < 1.0 && entry.and_then(|e| e.close_le1_frac).is_none() && entry.and_then(|e| e.p_duration_le1).is_none());

        if is_unknown {
            if unknown_policy == "drop" {
                return Some("PAIR_PERSISTENCE_UNKNOWN");
            }
            return None;
        }

        if let Some(e) = entry {
            if min_p50 > 0.0 {
                if let Some(p50) = e.duration_p50 {
                    if p50 < min_p50 {
                        return Some("PAIR_PERSISTENCE_LOW");
                    }
                }
            }

            if max_close_le1 < 1.0 {
                let le1 = e.close_le1_frac.or(e.p_duration_le1);
                if let Some(frac) = le1 {
                    if frac > max_close_le1 {
                        return Some("PAIR_PERSISTENCE_LOW");
                    }
                }
            }
        }

        None
    }
}

pub const DEFAULT_MAX_TAX_CACHE_AGE_SECONDS: u64 = 86400; // 24 hours

pub fn parse_timestamp_value(v: &serde_json::Value) -> Option<u64> {
    if let Some(n) = v.as_u64() {
        if n > 1_000_000_000_000 {
            return Some(n / 1000);
        }
        return Some(n);
    }
    if let Some(f) = v.as_f64() {
        if !f.is_finite() || f < 0.0 {
            return None;
        }
        if f > 1_000_000_000_000.0 {
            return Some((f / 1000.0) as u64);
        }
        return Some(f as u64);
    }
    if let Some(s) = v.as_str() {
        let s = s.trim();
        if let Ok(n) = s.parse::<u64>() {
            if n > 1_000_000_000_000 {
                return Some(n / 1000);
            }
            return Some(n);
        }
        return rh_hotpath::clock::parse_rfc3339_timestamp(s);
    }
    None
}

pub fn current_utc_timestamp_seconds() -> u64 {
    std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .unwrap_or_default()
        .as_secs()
}

/// Strictly validates and extracts deficit_bps for a single tax cache entry.
/// Returns Some(deficit_bps) if and only if:
/// 1. status is strictly "OK"
/// 2. rule_version matches expected_rule_version
/// 3. probed_at_utc / probed_at exists and parses to a valid timestamp
/// 4. probed timestamp is not in the future (future timestamp strictly refused)
/// 5. entry is not expired: (now_s - ts) <= max_age_s (now - age == TTL is the boundary)
/// 6. deficit_bps is present and is a finite number
pub fn validate_tax_entry(
    entry: &serde_json::Value,
    expected_rule_version: u64,
    now_s: u64,
    max_age_s: u64,
) -> Option<f64> {
    // 1. Status strictly "OK"
    let status = entry.get("status").and_then(|s| s.as_str())?;
    if status != "OK" {
        return None;
    }

    // 2. Rule version match
    let rule_version = entry.get("rule_version").and_then(|r| r.as_u64())?;
    if rule_version != expected_rule_version {
        return None;
    }

    // 3. Probed timestamp: probed_at_utc or probed_at (never file meta / mtime)
    let ts = entry
        .get("probed_at_utc")
        .or_else(|| entry.get("probed_at"))
        .and_then(parse_timestamp_value)?;

    // 4. Future timestamp check: prevent immortal / bypass abuse
    if ts > now_s {
        return None;
    }

    // 5. Age check: TTL boundary (now - age == TTL is valid, age > max_age_s is expired)
    let age_s = now_s - ts;
    if age_s > max_age_s {
        return None;
    }

    // 6. Deficit valid finite float
    let deficit = entry.get("deficit_bps").and_then(|d| d.as_f64())?;
    if !deficit.is_finite() {
        return None;
    }

    Some(deficit)
}

#[derive(Debug, Clone, Default)]
pub struct TaxCache {
    pub tax_results: HashMap<String, serde_json::Value>,
    /// Injected mock/replay clock timestamp in seconds.
    /// Used ONLY for deterministic unit tests and historical replay harnesses.
    /// Strictly prohibited in live execution.
    pub deterministic_clock_s: Option<u64>,
}

impl TaxCache {
    pub fn load_from_file<P: AsRef<std::path::Path>>(path: P) -> Result<Self, String> {
        let file = std::fs::File::open(path).map_err(|e| format!("Failed to open tax cache file: {e}"))?;
        let reader = std::io::BufReader::new(file);
        let val: serde_json::Value = serde_json::from_reader(reader)
            .map_err(|e| format!("Failed to parse tax cache JSON: {e}"))?;
        let tax_results = val.get("tax_results")
            .and_then(|v| serde_json::from_value(v.clone()).ok())
            .unwrap_or_default();
        Ok(Self {
            tax_results,
            deterministic_clock_s: None,
        })
    }

    /// Sets an injected deterministic clock for replay/test harnesses.
    pub fn with_deterministic_clock(mut self, now_s: u64) -> Self {
        self.deterministic_clock_s = Some(now_s);
        self
    }

    /// Default lookup: checks against clock (deterministic mock if present, otherwise live SystemTime).
    pub fn lookup(
        &self,
        tok_base: &[u8; 20],
        pool_meta_cheap: &PoolMeta,
        pool_meta_expensive: &PoolMeta,
        pool_addr_cheap: &str,
        pool_addr_expensive: &str,
    ) -> rh_quote::types::CachedTaxStatus {
        let now_s = self.deterministic_clock_s.unwrap_or_else(current_utc_timestamp_seconds);
        self.lookup_at(
            tok_base,
            pool_meta_cheap,
            pool_meta_expensive,
            pool_addr_cheap,
            pool_addr_expensive,
            now_s,
            DEFAULT_MAX_TAX_CACHE_AGE_SECONDS,
        )
    }

    /// Live lookup: strictly enforces true current system UTC time.
    /// Ignores any mock/deterministic clocks.
    pub fn lookup_live(
        &self,
        tok_base: &[u8; 20],
        pool_meta_cheap: &PoolMeta,
        pool_meta_expensive: &PoolMeta,
        pool_addr_cheap: &str,
        pool_addr_expensive: &str,
    ) -> rh_quote::types::CachedTaxStatus {
        let now_s = current_utc_timestamp_seconds();
        self.lookup_at(
            tok_base,
            pool_meta_cheap,
            pool_meta_expensive,
            pool_addr_cheap,
            pool_addr_expensive,
            now_s,
            DEFAULT_MAX_TAX_CACHE_AGE_SECONDS,
        )
    }

    /// Deterministic lookup at explicit now_s and custom TTL.
    pub fn lookup_at(
        &self,
        tok_base: &[u8; 20],
        pool_meta_cheap: &PoolMeta,
        pool_meta_expensive: &PoolMeta,
        pool_addr_cheap: &str,
        pool_addr_expensive: &str,
        now_s: u64,
        max_age_s: u64,
    ) -> rh_quote::types::CachedTaxStatus {
        let v4_pm = "0x8366a39cc670b4001a1121b8f6a443a643e40951";

        let (kind_c, rc, rule_c) = if pool_meta_cheap.is_v4 {
            ("V4_POOLMANAGER", v4_pm.to_string(), 1)
        } else if pool_meta_cheap.is_v3 {
            ("V3_POOL", pool_addr_cheap.to_lowercase(), 1)
        } else {
            ("V2_PAIR", pool_addr_cheap.to_lowercase(), 1)
        };

        let (kind_e, re, rule_e) = if pool_meta_expensive.is_v4 {
            ("V4_POOLMANAGER", v4_pm.to_string(), 1)
        } else if pool_meta_expensive.is_v3 {
            ("V3_POOL", pool_addr_expensive.to_lowercase(), 1)
        } else {
            ("V2_PAIR", pool_addr_expensive.to_lowercase(), 1)
        };

        let base_hex = format_address(tok_base).to_lowercase();
        let key_c = format!("{}|{}|{}", base_hex, kind_c, rc);
        let key_e = format!("{}|{}|{}", base_hex, kind_e, re);

        let ent_c = self.tax_results.get(&key_c);
        let ent_e = self.tax_results.get(&key_e);

        let def_c = ent_c.and_then(|e| validate_tax_entry(e, rule_c, now_s, max_age_s));
        let def_e = ent_e.and_then(|e| validate_tax_entry(e, rule_e, now_s, max_age_s));

        if let (Some(dc), Some(de)) = (def_c, def_e) {
            rh_quote::types::CachedTaxStatus {
                status: "KNOWN".to_string(),
                deficit_bps_cheap: Some(dc),
                deficit_bps_expensive: Some(de),
                recipient_kind_cheap: kind_c.to_string(),
                recipient_kind_expensive: kind_e.to_string(),
            }
        } else {
            rh_quote::types::CachedTaxStatus {
                status: "UNKNOWN".to_string(),
                deficit_bps_cheap: def_c,
                deficit_bps_expensive: def_e,
                recipient_kind_cheap: kind_c.to_string(),
                recipient_kind_expensive: kind_e.to_string(),
            }
        }
    }
}

#[derive(Debug, Clone, Default)]
pub struct MarketRefs {
    pub weth_stable_pools: Vec<PoolId>,
    pub eth_price_usd: Option<f64>,
    pub base_fee_wei: Option<u64>,
    pub last_refresh_mono: Option<f64>,
    pub last_refreshed_at_utc: Option<f64>,
    pub eth_price_source_pool: Option<String>,
    pub base_fee_source: Option<String>,
}

impl MarketRefs {
    pub fn new(watchlist: &RuntimeWatchlist, exclude_hooked: bool) -> Self {
        let mut weth_stable_pools = Vec::new();
        for (pid, meta) in &watchlist.pool_meta {
            let t0 = rh_core::normalize_token_addr(meta.token0);
            let t1 = rh_core::normalize_token_addr(meta.token1);
            let has_weth = t0 == WETH_ADDRESS || t1 == WETH_ADDRESS;
            let has_stable = t0 == USDG_ADDRESS
                || t1 == USDG_ADDRESS
                || t0 == USDC_ADDRESS
                || t1 == USDC_ADDRESS;
            if has_weth && has_stable {
                if exclude_hooked && meta.is_v4 && meta.hooks.is_some() {
                    continue;
                }
                weth_stable_pools.push(*pid);
            }
        }
        Self {
            weth_stable_pools,
            eth_price_usd: None,
            base_fee_wei: None,
            last_refresh_mono: None,
            last_refreshed_at_utc: None,
            eth_price_source_pool: None,
            base_fee_source: None,
        }
    }

    pub fn eth_price_usd_from_pool_state(state: &rh_core::amm_state::PoolState) -> Option<f64> {
        let pair0 = state.pair.0;
        let pair1 = state.pair.1;
        let dec0 = if pair0 == WETH_ADDRESS {
            18
        } else if pair0 == USDG_ADDRESS || pair0 == USDC_ADDRESS {
            6
        } else {
            return None;
        };
        let dec1 = if pair1 == WETH_ADDRESS {
            18
        } else if pair1 == USDG_ADDRESS || pair1 == USDC_ADDRESS {
            6
        } else {
            return None;
        };
        if state.price <= 0.0 {
            return None;
        }
        let diff = dec0 - dec1;
        let human_price = state.price * 10f64.powi(diff);
        if pair0 == WETH_ADDRESS {
            Some(human_price)
        } else if pair1 == WETH_ADDRESS {
            if human_price > 0.0 {
                Some(1.0 / human_price)
            } else {
                None
            }
        } else {
            None
        }
    }
}

pub const JS_MAX_SAFE_INT: u128 = 9_007_199_254_740_991;

pub fn serialize_u256_js_safe(val: ruint::aliases::U256) -> serde_json::Value {
    if val <= ruint::aliases::U256::from(JS_MAX_SAFE_INT) {
        serde_json::Value::Number(serde_json::Number::from(val.to::<u64>()))
    } else {
        serde_json::Value::String(val.to_string())
    }
}

pub fn serialize_signed_u256_js_safe(val: rh_quote::SignedU256) -> serde_json::Value {
    let mag = val.mag;
    if mag <= ruint::aliases::U256::from(JS_MAX_SAFE_INT) {
        let v = mag.to::<i64>();
        let num = if val.is_neg { -v } else { v };
        serde_json::Value::Number(serde_json::Number::from(num))
    } else {
        let s = if val.is_neg {
            format!("-{}", mag)
        } else {
            mag.to_string()
        };
        serde_json::Value::String(s)
    }
}

pub fn serialize_pool_state(state: &rh_core::amm_state::PoolState) -> serde_json::Value {
    let mut map = serde_json::Map::new();
    map.insert("block_number".to_string(), serde_json::json!(state.block_number));
    map.insert("liquidity".to_string(), match state.liquidity {
        Some(l) => serialize_u256_js_safe(l),
        None => serde_json::Value::Null,
    });
    map.insert("log_index".to_string(), serde_json::json!(state.log_index));
    map.insert("logs_in_block".to_string(), serde_json::json!(state.logs_in_block));
    map.insert("pool".to_string(), serde_json::json!(state.pool.to_hex()));
    map.insert("price".to_string(), serde_json::json!(format_hex_float(state.price)));
    map.insert("reserve0".to_string(), match state.reserve0 {
        Some(r) => serde_json::json!(r.to_string()),
        None => serde_json::Value::Null,
    });
    map.insert("reserve1".to_string(), match state.reserve1 {
        Some(r) => serde_json::json!(r.to_string()),
        None => serde_json::Value::Null,
    });
    map.insert("sqrt_price_x96".to_string(), match state.sqrt_price_x96 {
        Some(s) => serde_json::json!(s.to_string()),
        None => serde_json::Value::Null,
    });
    map.insert("tick".to_string(), serde_json::json!(state.tick));
    map.insert("tx_hash".to_string(), match state.tx_hash {
        Some(h) => serde_json::json!(format_b256(&h)),
        None => serde_json::Value::Null,
    });
    map.insert("updated_wall_utc".to_string(), serde_json::json!(format_hex_float(state.updated_wall_utc)));
    map.insert("venue".to_string(), serde_json::json!(state.venue.to_string()));
    serde_json::Value::Object(map)
}

pub fn pad32_len(len: usize) -> usize {
    len.div_ceil(32) * 32
}

pub fn u256_word(val: ruint::aliases::U256) -> [u8; 32] {
    val.to_be_bytes()
}

pub fn u64_word(val: u64) -> [u8; 32] {
    let mut w = [0u8; 32];
    w[24..32].copy_from_slice(&val.to_be_bytes());
    w
}

pub fn addr_word(addr: &[u8; 20]) -> [u8; 32] {
    let mut w = [0u8; 32];
    w[12..32].copy_from_slice(addr);
    w
}

pub fn encode_v2_leg(pair: &[u8; 20], fee_bps: u32) -> Vec<u8> {
    let mut out = Vec::with_capacity(96);
    out.extend_from_slice(&u64_word(2)); // LEG_KIND_V2 = 2
    out.extend_from_slice(&addr_word(pair));
    out.extend_from_slice(&u64_word(fee_bps as u64));
    out
}

pub fn encode_v4_pool_key_bytes(meta: &PoolMeta) -> Vec<u8> {
    let mut out = Vec::with_capacity(160);
    out.extend_from_slice(&addr_word(&meta.token0));
    out.extend_from_slice(&addr_word(&meta.token1));
    out.extend_from_slice(&u64_word(meta.fee.unwrap_or(0) as u64));
    let tick = meta.tick_spacing.unwrap_or(0);
    let mut tick_w = if tick < 0 { [0xffu8; 32] } else { [0u8; 32] };
    tick_w[28..32].copy_from_slice(&tick.to_be_bytes());
    out.extend_from_slice(&tick_w);
    let hooks = meta.hooks.unwrap_or([0u8; 20]);
    out.extend_from_slice(&addr_word(&hooks));
    out
}

pub fn leg_bytes_for_pool(pool_id: &PoolId, meta: &PoolMeta, fee_bps: u32) -> Vec<u8> {
    if meta.is_v4 {
        encode_v4_pool_key_bytes(meta)
    } else if meta.is_v3 {
        let mut w = [0u8; 32];
        match pool_id {
            PoolId::Address(addr) => {
                w[12..32].copy_from_slice(addr);
            }
            PoolId::V4(b256) => {
                w.copy_from_slice(b256);
            }
        }
        w.to_vec()
    } else {
        match pool_id {
            PoolId::Address(addr) => encode_v2_leg(addr, fee_bps),
            PoolId::V4(_) => Vec::new(),
        }
    }
}

pub const EXECUTE_ARB_MIXED_SELECTOR: &str = "0xe0a9b40a";
pub const EXECUTE_ARB_SELECTOR: &str = "0x5e24f239";

pub fn encode_execute_arb_mixed(
    leg_a_bytes: &[u8],
    leg_b_bytes: &[u8],
    tok_quote: &[u8; 20],
    tok_base: &[u8; 20],
    direction: u8,
    amount_in: ruint::aliases::U256,
) -> String {
    let head_offset = 6 * 32;

    let pad_len_a = pad32_len(leg_a_bytes.len());
    let mut leg_a_encoded = Vec::with_capacity(32 + pad_len_a);
    leg_a_encoded.extend_from_slice(&u64_word(leg_a_bytes.len() as u64));
    leg_a_encoded.extend_from_slice(leg_a_bytes);
    leg_a_encoded.resize(32 + pad_len_a, 0);

    let offset_a = head_offset;
    let offset_b = head_offset + leg_a_encoded.len();

    let pad_len_b = pad32_len(leg_b_bytes.len());
    let mut leg_b_encoded = Vec::with_capacity(32 + pad_len_b);
    leg_b_encoded.extend_from_slice(&u64_word(leg_b_bytes.len() as u64));
    leg_b_encoded.extend_from_slice(leg_b_bytes);
    leg_b_encoded.resize(32 + pad_len_b, 0);

    let mut payload = Vec::new();
    payload.extend_from_slice(&u64_word(offset_a as u64));
    payload.extend_from_slice(&u64_word(offset_b as u64));
    payload.extend_from_slice(&addr_word(tok_quote));
    payload.extend_from_slice(&addr_word(tok_base));
    payload.extend_from_slice(&u64_word(direction as u64));
    payload.extend_from_slice(&u256_word(amount_in));
    payload.extend_from_slice(&leg_a_encoded);
    payload.extend_from_slice(&leg_b_encoded);

    format!("{}{}", EXECUTE_ARB_MIXED_SELECTOR, hex::encode(payload))
}

pub fn encode_execute_arb(
    leg_a_bytes: &[u8],
    leg_b_bytes: &[u8],
    token_quote: &[u8; 20],
    token_base: &[u8; 20],
    direction: u8,
    amount_in: ruint::aliases::U256,
    min_profit: u64,
    deadline: u64,
    max_block_number: u64,
) -> String {
    let tuple_head_size = 9 * 32;

    let pad_len_a = pad32_len(leg_a_bytes.len());
    let mut leg_a_encoded = Vec::with_capacity(32 + pad_len_a);
    leg_a_encoded.extend_from_slice(&u64_word(leg_a_bytes.len() as u64));
    leg_a_encoded.extend_from_slice(leg_a_bytes);
    leg_a_encoded.resize(32 + pad_len_a, 0);

    let pad_len_b = pad32_len(leg_b_bytes.len());
    let mut leg_b_encoded = Vec::with_capacity(32 + pad_len_b);
    leg_b_encoded.extend_from_slice(&u64_word(leg_b_bytes.len() as u64));
    leg_b_encoded.extend_from_slice(leg_b_bytes);
    leg_b_encoded.resize(32 + pad_len_b, 0);

    let offset_leg_a = tuple_head_size;
    let offset_leg_b = tuple_head_size + leg_a_encoded.len();

    let mut tuple_head = Vec::with_capacity(tuple_head_size);
    tuple_head.extend_from_slice(&u64_word(offset_leg_a as u64));
    tuple_head.extend_from_slice(&u64_word(offset_leg_b as u64));
    tuple_head.extend_from_slice(&addr_word(token_quote));
    tuple_head.extend_from_slice(&addr_word(token_base));
    tuple_head.extend_from_slice(&u64_word(direction as u64));
    tuple_head.extend_from_slice(&u256_word(amount_in));
    tuple_head.extend_from_slice(&u64_word(min_profit));
    tuple_head.extend_from_slice(&u64_word(deadline));
    tuple_head.extend_from_slice(&u64_word(max_block_number));

    let mut top_level = Vec::new();
    top_level.extend_from_slice(&u64_word(0x20));
    top_level.extend_from_slice(&tuple_head);
    top_level.extend_from_slice(&leg_a_encoded);
    top_level.extend_from_slice(&leg_b_encoded);

    format!("{}{}", EXECUTE_ARB_SELECTOR, hex::encode(top_level))
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ShadowOrder {
    pub arb_executor_v1_calldata: String,
    pub arb_plan: serde_json::Value,
    pub arbplan_error: String,
    pub base_fee_wei_source: Option<String>,
    pub coalesced_count: u64,
    pub detected_at_block: u64,
    pub direction: u8,
    pub est_net_profit_usd: String,
    pub eth_price_usd_source: Option<String>,
    pub eth_price_usd_used: String,
    pub excess_bps: String,
    pub exec_sim_arb_v4_calldata: String,
    pub exec_sim_arb_v4_target: String,
    pub fee_source_cheap: String,
    pub fee_source_expensive: String,
    pub fee_status: String,
    pub fee_status_cheap: String,
    pub fee_status_expensive: String,
    pub flashloan_amount_wei: serde_json::Value,
    pub flashloan_asset: String,
    pub flashloan_cap_wei: serde_json::Value,
    pub gap_bps: String,
    pub gas_cost_usd: String,
    pub gas_estimate_units: u64,
    pub gas_price_wei: u64,
    pub gas_source: String,
    pub gross_profit_usd: String,
    pub hurdle_bps: String,
    pub is_hooked_cheap: bool,
    pub is_hooked_expensive: bool,
    pub l1_fee_modeled: bool,
    pub l1_fee_usd: String,
    pub lag_at_quote_raw: i64,
    pub lag_at_signal_raw: i64,
    pub lag_blocks_at_quote: u64,
    pub lag_blocks_at_signal: u64,
    #[serde(skip_serializing_if = "std::ops::Not::not")]
    pub local2_partial_grid_interior: bool,
    pub local_window_age_blocks: u64,
    pub notes: String,
    pub pair_token0: String,
    pub pair_token1: String,
    pub pool_cheap: String,
    pub pool_expensive: String,
    pub pool_state_cheap_pre_quote: serde_json::Value,
    pub pool_state_expensive_pre_quote: serde_json::Value,
    pub quote_block_number_used: u64,
    pub quote_block_ref_mode: String,
    pub quote_calldata: String,
    pub quote_mode: String,
    pub quote_model_cheap: u8,
    pub quote_model_expensive: u8,
    pub quote_raw_gross_profit_quote_units: serde_json::Value,
    pub quote_raw_leg1_out: serde_json::Value,
    pub quote_raw_leg2_out: serde_json::Value,
    pub quote_scheduler: String,
    pub quote_source: String,
    pub ru_degrade_level_at_detection: u64,
    pub run_id: String,
    pub run_mode: String,
    pub schema_version: String,
    pub signal_log_index: u64,
    pub size_asset: String,
    pub size_in_wei: serde_json::Value,
    pub state_block_cheap: u64,
    pub state_block_expensive: u64,
    pub submit_latency_ms_assumed: String,
    pub target_block: u64,
    pub tax_cost_usd: String,
    pub tax_deficit_bps_cheap: String,
    pub tax_deficit_bps_expensive: String,
    pub tax_model: String,
    pub tax_status: String,
    pub trigger_block: u64,
    pub venue_cheap: String,
    pub venue_expensive: String,
    pub verify_attempted: bool,
    pub verify_gross_abs_diff: Option<serde_json::Value>,
    pub verify_gross_rel_diff: Option<serde_json::Value>,
    pub verify_leg1_abs_diff: Option<serde_json::Value>,
    pub verify_leg1_rel_diff: Option<serde_json::Value>,
    pub verify_leg2_abs_diff: Option<serde_json::Value>,
    pub verify_leg2_rel_diff: Option<serde_json::Value>,
    pub verify_match: Option<serde_json::Value>,
    pub verify_ok: Option<serde_json::Value>,
    pub verify_reason: String,
    pub verify_state_basis_mismatch_possible: bool,
    pub warmup: bool,
}

impl ShadowOrder {
    pub fn to_json_value(&self) -> serde_json::Value {
        serde_json::to_value(self).unwrap_or(serde_json::Value::Null)
    }
}

pub fn serialize_estimate_result(
    res: Option<&rh_quote::types::LocalPrescreenResult>,
    order: Option<&ShadowOrder>,
) -> serde_json::Value {
    let mut map = serde_json::Map::new();
    if let Some(r) = res {
        if let Some(size) = r.best_size {
            map.insert("amount_in".to_string(), serde_json::json!(size.to_string()));
        }
        if let Some(dir) = r.best_dir {
            map.insert("direction".to_string(), serde_json::json!(dir));
        }
        if let Some(gross) = &r.best_gross {
            map.insert("expected_gross_profit".to_string(), serde_json::json!(gross.to_dec_string()));
        }
        if let Some(gross_usd) = r.best_gross_usd {
            map.insert("expected_gross_profit_usd".to_string(), serde_json::json!(format_hex_float(gross_usd)));
        }
        if let Some(net_usd) = r.best_net_usd {
            map.insert("expected_net_profit_usd".to_string(), serde_json::json!(format_hex_float(net_usd)));
        }
        map.insert("ok".to_string(), serde_json::json!(r.ok));
        if let Some(pgr) = &r.partial_grid_reason {
            map.insert("partial_grid_reason".to_string(), serde_json::json!(pgr));
        }
        map.insert("reason".to_string(), serde_json::json!(r.reason));
        map.insert("tax_cost_usd".to_string(), serde_json::json!(format_hex_float(r.tax_cost_usd)));
        map.insert("tax_status".to_string(), serde_json::json!(r.tax_status));
    }
    if let Some(o) = order {
        if !map.contains_key("amount_in") {
            map.insert("amount_in".to_string(), serde_json::json!(o.flashloan_amount_wei));
        }
        if !map.contains_key("direction") {
            map.insert("direction".to_string(), serde_json::json!(o.direction));
        }
        if !map.contains_key("expected_net_profit_usd") {
            map.insert("expected_net_profit_usd".to_string(), serde_json::json!(o.est_net_profit_usd));
        }
        if !map.contains_key("expected_gross_profit_usd") {
            map.insert("expected_gross_profit_usd".to_string(), serde_json::json!(o.gross_profit_usd));
        }
        map.insert("effective_excess".to_string(), serde_json::json!(o.excess_bps));
        map.insert("residual_guard_status".to_string(), serde_json::json!(""));
    }
    serde_json::Value::Object(map)
}

pub fn serialize_estimate_result_suppressed(
    res: Option<&rh_quote::types::LocalPrescreenResult>,
    eff_excess: f64,
) -> serde_json::Value {
    let mut val = serialize_estimate_result(res, None);
    if let serde_json::Value::Object(ref mut map) = val {
        map.insert(
            "effective_excess".to_string(),
            serde_json::json!(format_hex_float(eff_excess)),
        );
        map.insert("residual_guard_status".to_string(), serde_json::json!(""));
    }
    val
}
