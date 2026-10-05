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
    #[serde(rename = "logIndex")]
    pub log_index: Option<serde_json::Value>,
    #[serde(rename = "transactionIndex")]
    pub transaction_index: Option<serde_json::Value>,
    #[serde(rename = "transactionHash")]
    pub transaction_hash: Option<String>,
    #[serde(default)]
    pub removed: Option<bool>,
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

        Ok(DecodedLog {
            address,
            topics,
            data,
            block,
            log_index,
            tx_index,
            removed,
            tx_hash,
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
