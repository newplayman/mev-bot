use crate::{AtsError, Result};
use serde::{Deserialize, Serialize};

#[derive(Clone, Debug, Default, Serialize, Deserialize)]
pub struct SequenceTracker {
    pub last: Option<u64>,
    pub last_hash: Option<String>,
    pub gap: bool,
}

impl SequenceTracker {
    pub fn observe(&mut self, sequence: u64) -> Result<()> {
        self.observe_with_hash(sequence, "")
    }

    pub fn observe_with_hash(&mut self, sequence: u64, frame_hash: &str) -> Result<()> {
        if let Some(last) = self.last {
            if sequence == last {
                if let Some(ref prev) = self.last_hash {
                    if !prev.is_empty() && !frame_hash.is_empty() && prev != frame_hash {
                        return Err(AtsError::StateMismatch);
                    }
                }
                return Ok(());
            }
            if last.checked_add(1) != Some(sequence) {
                self.gap = true;
                return Err(AtsError::StateMismatch);
            }
        }
        self.last = Some(sequence);
        self.last_hash = if frame_hash.is_empty() {
            None
        } else {
            Some(frame_hash.to_string())
        };
        Ok(())
    }

    pub fn reset_gap(&mut self) {
        self.gap = false;
    }
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct DecodedFeed {
    pub sequence: u64,
    pub l2_block_hash: String,
}

pub trait FeedDecoder: Send + Sync {
    fn decode(&self, raw_frame: &[u8]) -> Result<DecodedFeed>;
}

// Keep UnverifiedNitroDecoder to preserve contract tests
pub struct UnverifiedNitroDecoder;
impl FeedDecoder for UnverifiedNitroDecoder {
    fn decode(&self, raw_frame: &[u8]) -> Result<DecodedFeed> {
        if raw_frame.len() > 8 * 1024 * 1024 {
            return Err(AtsError::Safety("FEED_FRAME_LIMIT"));
        }
        Err(AtsError::Unsupported("RH_NITRO_SCHEMA_NOT_YET_VERIFIED"))
    }
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct FeedHeader {
    pub sequence: u64,
    pub l1_block_number: u64,
    pub l2_block_number: u64,
    pub l2_block_hash: String,
    pub timestamp_ms: u64,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct FeedTransaction {
    pub tx_hash: String,
    pub from: String,
    pub to: String,
    pub data: String,
    pub success: bool,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct FeedBatch {
    pub header: FeedHeader,
    pub transactions: Vec<FeedTransaction>,
    pub coalesced: bool,
    pub received_at_ms: u64,
}

pub struct NitroFeedDecoder;

fn is_hex_bytes(s: &str, byte_len: usize) -> bool {
    s.starts_with("0x")
        && s.len() == 2 + byte_len * 2
        && s[2..].bytes().all(|x| x.is_ascii_hexdigit())
}

fn is_hex_data(s: &str) -> bool {
    s.starts_with("0x") && s.len() % 2 == 0 && s[2..].bytes().all(|x| x.is_ascii_hexdigit())
}

impl NitroFeedDecoder {
    pub fn new() -> Self {
        Self
    }

    pub fn decode_batch(&self, raw_frame: &[u8], received_at_ms: u64) -> Result<FeedBatch> {
        if raw_frame.len() > 8 * 1024 * 1024 {
            return Err(AtsError::Safety("FEED_FRAME_LIMIT"));
        }
        let v: serde_json::Value = serde_json::from_slice(raw_frame)
            .map_err(|_| AtsError::Config("INVALID_FEED_FRAME_JSON"))?;

        // PRE-05: L1 header block number misuse protection
        if v.get("use_l1_as_l2").and_then(|b| b.as_bool()) == Some(true) {
            return Err(AtsError::Safety("L1_L2_BLOCK_NUMBER_CONFUSION"));
        }

        let seq = v
            .get("sequence")
            .and_then(|s| s.as_u64())
            .ok_or(AtsError::Config("FEED_SEQUENCE_MISSING"))?;
        let l1_num = v
            .get("l1_block_number")
            .and_then(|s| s.as_u64())
            .unwrap_or(0);
        let l2_num = v
            .get("l2_block_number")
            .and_then(|s| s.as_u64())
            .ok_or(AtsError::Config("L2_BLOCK_NUMBER_MISSING"))?;
        let l2_hash = v
            .get("l2_block_hash")
            .and_then(|s| s.as_str())
            .ok_or(AtsError::Config("INVALID_L2_BLOCK_HASH"))?;

        if !is_hex_bytes(l2_hash, 32) {
            return Err(AtsError::Config("INVALID_L2_BLOCK_HASH"));
        }

        let ts = v
            .get("timestamp_ms")
            .and_then(|s| s.as_u64())
            .ok_or(AtsError::Config("FEED_TIMESTAMP_MISSING"))?;

        let mut txs = Vec::new();
        if let Some(arr) = v.get("transactions").and_then(|a| a.as_array()) {
            for item in arr {
                let tx_hash = item
                    .get("tx_hash")
                    .and_then(|h| h.as_str())
                    .ok_or(AtsError::Config("TX_HASH_MISSING"))?;
                if !is_hex_bytes(tx_hash, 32) {
                    return Err(AtsError::Config("INVALID_TX_HASH"));
                }
                let from = item
                    .get("from")
                    .and_then(|h| h.as_str())
                    .ok_or(AtsError::Config("TX_FROM_MISSING"))?;
                if !is_hex_bytes(from, 20) {
                    return Err(AtsError::Config("INVALID_TX_FROM"));
                }
                let to = item
                    .get("to")
                    .and_then(|h| h.as_str())
                    .ok_or(AtsError::Config("TX_TO_MISSING"))?;
                if !is_hex_bytes(to, 20) {
                    return Err(AtsError::Config("INVALID_TX_TO"));
                }
                let data = item
                    .get("data")
                    .and_then(|h| h.as_str())
                    .ok_or(AtsError::Config("TX_DATA_MISSING"))?;
                if !is_hex_data(data) {
                    return Err(AtsError::Config("INVALID_TX_DATA"));
                }
                let success = item
                    .get("success")
                    .and_then(|s| s.as_bool())
                    .ok_or(AtsError::Config("TX_SUCCESS_REQUIRED"))?;
                txs.push(FeedTransaction {
                    tx_hash: tx_hash.to_string(),
                    from: from.to_string(),
                    to: to.to_string(),
                    data: data.to_string(),
                    success,
                });
            }
        }

        let coalesced = txs.len() > 1;

        Ok(FeedBatch {
            header: FeedHeader {
                sequence: seq,
                l1_block_number: l1_num,
                l2_block_number: l2_num,
                l2_block_hash: l2_hash.to_string(),
                timestamp_ms: ts,
            },
            transactions: txs,
            coalesced,
            received_at_ms,
        })
    }
}

impl Default for NitroFeedDecoder {
    fn default() -> Self {
        Self::new()
    }
}

impl FeedDecoder for NitroFeedDecoder {
    fn decode(&self, raw_frame: &[u8]) -> Result<DecodedFeed> {
        let batch = self.decode_batch(raw_frame, crate::wall_ms())?;
        Ok(DecodedFeed {
            sequence: batch.header.sequence,
            l2_block_hash: batch.header.l2_block_hash,
        })
    }
}

use sha2::{Digest, Sha256};
use std::collections::HashMap;

#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct TxSummary {
    pub tx_hash: String,
    pub to: String,
    pub selector: String,
    pub tx_type: String,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct FeedSummaryRecord {
    pub sequence: u64,
    pub first_arrival_wall_ms: u64,
    pub first_arrival_monotonic_ns: u128,
    pub frame_sha256: String,
    pub tx_count: usize,
    pub transactions: Vec<TxSummary>,
    pub decode_status: String,
    pub failure_reason: Option<String>,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct FeedBlockMappingSample {
    pub sequence_number: u64,
    pub l2_block_number: u64,
    pub offset: i64,
    pub tx_hash: String,
    pub verification_status: String,
}

/// Compute SHA256 of raw frame
pub fn compute_frame_hash(raw_frame: &[u8]) -> String {
    let mut hasher = Sha256::new();
    hasher.update(raw_frame);
    hex::encode(hasher.finalize())
}

/// RFC 7230 compliant HTTP header parser: merges duplicate headers by joining with ", "
pub fn merge_http_headers<'a, I>(headers: I) -> HashMap<String, String>
where
    I: IntoIterator<Item = (&'a str, &'a str)>,
{
    let mut merged: HashMap<String, String> = HashMap::new();
    for (key, val) in headers {
        let k = key.trim().to_ascii_lowercase();
        let v = val.trim();
        merged
            .entry(k)
            .and_modify(|existing| {
                existing.push_str(", ");
                existing.push_str(v);
            })
            .or_insert_with(|| v.to_string());
    }
    merged
}

/// Retention check: rolling 48-hour retention in milliseconds
pub const RETENTION_48_HOURS_MS: u64 = 48 * 3600 * 1000;

pub fn is_within_retention(file_time_ms: u64, current_wall_ms: u64) -> bool {
    current_wall_ms.saturating_sub(file_time_ms) <= RETENTION_48_HOURS_MS
}
