//! Feed-arrival-first block-input assembly. This module never waits for a future
//! child header and never invents missing EVM/L1 fields.
use alloy_primitives::B256;
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::collections::{BTreeMap, BTreeSet};

const MAX_SEEN_FEED_SEQUENCES: usize = 4096;

#[derive(Clone, Debug, Eq, PartialEq, Serialize, Deserialize)]
pub struct SequenceHeightSample {
    pub sequence_number: u64,
    pub block_number: u64,
    pub block_hash: B256,
    pub parent_hash: B256,
}

#[derive(Clone, Debug, Eq, PartialEq)]
pub struct SequenceHeightMap {
    offset: i64,
    evidence: Vec<SequenceHeightSample>,
}
impl SequenceHeightMap {
    /// Lock sequence→height only from three adjacent, hash-linked observed pairs.
    pub fn from_evidence(mut evidence: Vec<SequenceHeightSample>) -> Result<Self, String> {
        evidence.sort_by_key(|s| s.sequence_number);
        if evidence.len() < 3 {
            return Err("sequence-height mapping needs at least 3 observed pairs".into());
        }
        let offset = i64::try_from(evidence[0].block_number)
            .map_err(|_| "block number exceeds signed mapping range")?
            .checked_sub(
                i64::try_from(evidence[0].sequence_number)
                    .map_err(|_| "sequence number exceeds signed mapping range")?,
            )
            .ok_or("sequence-height offset overflow")?;
        for (i, sample) in evidence.iter().enumerate() {
            let actual = i64::try_from(sample.block_number)
                .map_err(|_| "block number exceeds signed mapping range")?
                .checked_sub(
                    i64::try_from(sample.sequence_number)
                        .map_err(|_| "sequence number exceeds signed mapping range")?,
                )
                .ok_or("sequence-height offset overflow")?;
            if actual != offset {
                return Err("sequence-height offsets differ across evidence pairs".into());
            }
            if i > 0 {
                let prev = &evidence[i - 1];
                if Some(sample.sequence_number) != prev.sequence_number.checked_add(1)
                    || Some(sample.block_number) != prev.block_number.checked_add(1)
                    || sample.parent_hash != prev.block_hash
                {
                    return Err("mapping evidence is not adjacent and hash-linked".into());
                }
            }
        }
        Ok(Self { offset, evidence })
    }
    pub fn height(&self, sequence_number: u64) -> Option<u64> {
        let n = i64::try_from(sequence_number)
            .ok()?
            .checked_add(self.offset)?;
        u64::try_from(n).ok()
    }

    pub fn from_json(bytes: &[u8]) -> Result<Self, String> {
        #[derive(Deserialize)]
        #[serde(untagged)]
        enum EvidenceFile {
            List(Vec<SequenceHeightSample>),
            Wrapped { samples: Vec<SequenceHeightSample> },
        }
        let file: EvidenceFile = serde_json::from_slice(bytes)
            .map_err(|e| format!("sequence-height evidence JSON invalid: {e}"))?;
        let samples = match file {
            EvidenceFile::List(samples) | EvidenceFile::Wrapped { samples } => samples,
        };
        Self::from_evidence(samples)
    }
}

#[derive(Clone, Debug)]
struct SeenHead {
    number: u64,
    hash: B256,
    parent_hash: B256,
    raw: Value,
    timestamp: Option<u64>,
    canonical_linked: bool,
}

#[derive(Clone, Debug)]
pub struct AutoFeedDriver {
    mapping: Option<SequenceHeightMap>,
    heads: BTreeMap<u64, SeenHead>,
    seen_feed: BTreeSet<u64>,
    epoch: u64,
}
impl AutoFeedDriver {
    pub fn new(mapping: Option<SequenceHeightMap>) -> Self {
        Self {
            mapping,
            heads: BTreeMap::new(),
            seen_feed: BTreeSet::new(),
            epoch: 0,
        }
    }

    /// Observe a head only for later mapping/canonical-link evidence. It cannot
    /// amend any earlier feed-arrival input.
    pub fn observe_head(&mut self, event: &Value) -> Result<Option<Value>, String> {
        let raw = parse_json_field(event, "raw")?;
        let header = raw
            .pointer("/params/result")
            .or_else(|| raw.pointer("/result"))
            .ok_or("newHeads raw payload has no result header")?;
        let number = event
            .get("block_number")
            .and_then(Value::as_u64)
            .or_else(|| quantity_field(header.get("number")))
            .ok_or("newHeads number missing")?;
        let hash = hash_field(header.get("hash")).ok_or("newHeads hash missing/invalid")?;
        let parent_hash =
            hash_field(header.get("parentHash")).ok_or("newHeads parentHash missing/invalid")?;
        let timestamp = quantity_field(header.get("timestamp"));

        if let Some(previous) = self.heads.get(&number) {
            if previous.hash != hash {
                self.epoch = self.epoch.saturating_add(1);
                self.heads.clear();
            }
        }
        let canonical_linked = if number > 0 {
            if let Some(previous) = self.heads.get(&(number - 1)) {
                if parent_hash != previous.hash {
                    self.epoch = self.epoch.saturating_add(1);
                    self.heads.clear();
                    false
                } else {
                    true
                }
            } else {
                false
            }
        } else {
            false
        };
        self.heads.insert(
            number,
            SeenHead {
                number,
                hash,
                parent_hash,
                raw: header.clone(),
                timestamp,
                canonical_linked,
            },
        );
        while self.heads.len() > 256 {
            if let Some(first) = self.heads.keys().next().copied() {
                self.heads.remove(&first);
            }
        }

        let mapped = self.mapping.as_ref().and_then(|m| {
            self.seen_feed
                .iter()
                .find(|seq| m.height(**seq) == Some(number))
                .copied()
        });
        Ok(mapped.map(|seq| {
            json!({
                "kind":"posthoc_head_join",
                "sequence_number":seq,
                "block_number":number,
                "block_hash":format!("{:#x}",hash),
                "source":"newHeads_after_feed",
                "not_used_for_input":true,
                "not_prediction_or_net_evidence":true,
            })
        }))
    }

    /// Emit a diagnostic input envelope at feed arrival. It records the exact
    /// known fields and explicit missing context; it does not wait for the
    /// current block's later newHeads event.
    pub fn on_feed(&mut self, event: &Value, received_mono_ns: u64) -> Value {
        let feed_raw = match parse_json_field(event, "raw") {
            Ok(v) => v,
            Err(e) => return blocked_feed(event, received_mono_ns, &e),
        };
        let messages = match feed_raw.get("messages").and_then(Value::as_array) {
            Some(v) => v,
            None => return blocked_feed(event, received_mono_ns, "feed raw has no messages array"),
        };
        if messages.len() != 1 {
            return blocked_feed(
                event,
                received_mono_ns,
                "frame is not exactly one L2 message; split/batch mapping is unknown",
            );
        }
        let message = &messages[0];
        let seq = match message.get("sequenceNumber").and_then(Value::as_u64) {
            Some(n) => n,
            None => return blocked_feed(event, received_mono_ns, "sequenceNumber missing"),
        };
        if !message
            .pointer("/message/message/header/kind")
            .and_then(Value::as_u64)
            .is_some_and(|k| k == 3 || k == 4)
        {
            return blocked_feed(
                event,
                received_mono_ns,
                "feed message is not a supported L2 message kind",
            );
        }
        if !self.seen_feed.insert(seq) {
            return blocked_feed(event, received_mono_ns, "duplicate feed sequence number");
        }
        while self.seen_feed.len() > MAX_SEEN_FEED_SEQUENCES {
            if let Some(first) = self.seen_feed.iter().next().copied() {
                self.seen_feed.remove(&first);
            }
        }
        let l1_header = message
            .pointer("/message/message/header")
            .cloned()
            .unwrap_or(Value::Null);
        let mapped_height = self.mapping.as_ref().and_then(|m| m.height(seq));
        let parent = mapped_height
            .and_then(|n| n.checked_sub(1))
            .and_then(|n| self.heads.get(&n))
            .filter(|h| h.canonical_linked);
        let mut missing = vec![
            "l2_header.timestamp".to_string(),
            "l2_header.gasLimit".to_string(),
            "l2_header.baseFeePerGas".to_string(),
            "l2_header.coinbase".to_string(),
            "evm.spec_id".to_string(),
            "environment.chain_id".to_string(),
            "l1_context".to_string(),
            "canonical_arbos_startBlock_transition".to_string(),
            "full_feed_prefix_completeness".to_string(),
        ];
        if self.mapping.is_none() {
            missing.push("verified_sequence_to_l2_height_mapping".into());
        }
        if parent.is_none() {
            missing.push("pre_feed_parent_header".into());
        }
        let status = if self.mapping.is_none() {
            "BLOCKED_SEQUENCE_HEIGHT_MAP_UNKNOWN"
        } else if parent.is_none() {
            "BLOCKED_PRE_FEED_PARENT_HEADER_UNKNOWN"
        } else {
            "DIAGNOSTIC_INPUT_INCOMPLETE_CONTEXT"
        };
        let parent_anchor = parent.map(|p| {
            json!({
                "number":p.number,
                "hash":format!("{:#x}",p.hash),
                "epoch":self.epoch,
                "source":"pre_feed_newHeads_cache",
                "parent_hash":format!("{:#x}",p.parent_hash),
                "timestamp":p.timestamp,
                "raw_header":p.raw,
            })
        });
        let input_candidate = parent.map(|p| {
            json!({
                "schema":"feed_shadow_live.partial_simulation_input.v1",
                "feed_sequence_number":seq,
                "mapped_l2_height":mapped_height,
                "feed_received_mono_ns":received_mono_ns,
                "raw_feed_event_key":{"seq":seq,"source_mono_ns":event.get("mono_ns")},
                "raw_feed_frame_available_in_observed_event":true,
                "parent_snapshot":{
                    "schema_version":1,
                    "anchor":{"number":p.number,"hash":format!("{:#x}",p.hash),"epoch":self.epoch},
                    "complete":false,
                    "entries":[]
                },
                "block":{
                    "number":mapped_height,
                    "hash":null,
                    "parent_hash":format!("{:#x}",p.hash),
                    "timestamp":null,
                    "parent_timestamp":p.timestamp,
                    "gas_limit":null,
                    "base_fee":null,
                    "coinbase":null,
                    "difficulty":null,
                    "prevrandao":null,
                    "parent_epoch":self.epoch
                },
                "environment":null,
                "l1_context":null,
                "prefix_complete":false,
                "arbos_system":null,
                "executable_as_feed_sequential_shadow":false
            })
        });
        json!({
            "schema":"feed_shadow_live.auto_input.v1",
            "kind":"automatic_input_status",
            "status":status,
            "qualified":false,
            "prediction_counted":false,
            "net_counted":false,
            "feed_sequence_number":seq,
            "feed_received_mono_ns":received_mono_ns,
            "feed_source_mono_ns":event.get("mono_ns").and_then(Value::as_u64),
            "input_emitted_at_feed_arrival":true,
            "current_child_header_used":false,
            "current_child_header_source":"not_observed_at_feed_arrival",
            "mapped_l2_height":mapped_height,
            "mapping_offset":self.mapping.as_ref().map(|m| m.offset),
            "mapping_evidence_samples":self.mapping.as_ref().map(|m| m.evidence.len()),
            "mapping_evidence_provenance":if self.mapping.is_some() { "explicit_local_config_not_independently_authenticated" } else { "none" },
            "parent_anchor":parent_anchor,
            "parent_header_used_only_if_cached_before_feed":true,
            "raw_feed_frame_available_in_observed_event":true,
            "feed_l1_incoming_header":l1_header,
            "feed_l1_header_is_not_l2_header":true,
            "missing_context":missing,
            "simulation_input_candidate":input_candidate,
            "simulation_input":Value::Null,
            "reason":"sequential input requires exact L2 header, fork/environment, L1 context and canonical ArbOS step; unknown values are not populated with defaults",
        })
    }

    pub fn has_feed(&self, sequence: u64) -> bool {
        self.seen_feed.contains(&sequence)
    }
    pub fn mapping_configured(&self) -> bool {
        self.mapping.is_some()
    }
}

fn parse_json_field(event: &Value, key: &str) -> Result<Value, String> {
    let raw = event
        .get(key)
        .and_then(Value::as_str)
        .ok_or_else(|| format!("{key} missing/not string"))?;
    serde_json::from_str(raw).map_err(|e| format!("{key} JSON invalid: {e}"))
}
fn quantity_field(v: Option<&Value>) -> Option<u64> {
    let v = v?;
    v.as_u64().or_else(|| {
        let s = v.as_str()?;
        u64::from_str_radix(s.strip_prefix("0x")?, 16).ok()
    })
}
fn hash_field(v: Option<&Value>) -> Option<B256> {
    v?.as_str()?.parse().ok()
}
fn blocked_feed(event: &Value, received_mono_ns: u64, reason: &str) -> Value {
    json!({
        "schema":"feed_shadow_live.auto_input.v1",
        "kind":"automatic_input_status",
        "status":"BLOCKED_FEED_FRAME_INVALID",
        "qualified":false,
        "prediction_counted":false,
        "net_counted":false,
        "feed_received_mono_ns":received_mono_ns,
        "feed_source_mono_ns":event.get("mono_ns").and_then(Value::as_u64),
        "input_emitted_at_feed_arrival":true,
        "simulation_input":null,
        "reason":reason,
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    fn feed(seq: u64, mono_ns: u64) -> Value {
        json!({"kind":"feed","seq":seq,"mono_ns":mono_ns,"raw":json!({"messages":[{"sequenceNumber":seq,"message":{"message":{"header":{"kind":3,"timestamp":1234,"blockNumber":88},"l2Msg":"Aw=="}}}]}).to_string()})
    }
    fn head(n: u64, hash: u8, parent: u8) -> Value {
        json!({"kind":"head","block_number":n,"block_hash":format!("0x{:0>64x}",hash),"raw":json!({"params":{"result":{"number":format!("0x{:x}",n),"hash":format!("0x{:0>64x}",hash),"parentHash":format!("0x{:0>64x}",parent),"timestamp":"0x10"}}}).to_string()})
    }
    fn mapping() -> SequenceHeightMap {
        SequenceHeightMap::from_evidence(vec![
            SequenceHeightSample {
                sequence_number: 10,
                block_number: 100,
                block_hash: B256::repeat_byte(1),
                parent_hash: B256::repeat_byte(0),
            },
            SequenceHeightSample {
                sequence_number: 11,
                block_number: 101,
                block_hash: B256::repeat_byte(2),
                parent_hash: B256::repeat_byte(1),
            },
            SequenceHeightSample {
                sequence_number: 12,
                block_number: 102,
                block_hash: B256::repeat_byte(3),
                parent_hash: B256::repeat_byte(2),
            },
        ])
        .unwrap()
    }
    #[test]
    fn no_mapping_emits_immediate_blocker_without_waiting_for_head() {
        let mut driver = AutoFeedDriver::new(None);
        let record = driver.on_feed(&feed(13, 777), 888);
        assert_eq!(record["status"], "BLOCKED_SEQUENCE_HEIGHT_MAP_UNKNOWN");
        assert_eq!(record["feed_received_mono_ns"], 888);
        assert_eq!(record["simulation_input"], Value::Null);
        assert_eq!(record["current_child_header_used"], false);
    }
    #[test]
    fn verified_mapping_uses_only_pre_feed_parent_and_never_future_child() {
        let mut driver = AutoFeedDriver::new(Some(mapping()));
        driver.observe_head(&head(101, 2, 1)).unwrap();
        driver.observe_head(&head(102, 3, 2)).unwrap();
        let record = driver.on_feed(&feed(13, 777), 888);
        assert_eq!(record["status"], "DIAGNOSTIC_INPUT_INCOMPLETE_CONTEXT");
        assert_eq!(record["mapped_l2_height"], 103);
        assert_eq!(record.pointer("/parent_anchor/number"), Some(&json!(102)));
        assert_eq!(
            record.pointer("/parent_anchor/hash"),
            Some(&json!(format!("0x{:0>64x}", 3)))
        );
        assert_eq!(record["current_child_header_used"], false);
        let post = driver.observe_head(&head(103, 4, 3)).unwrap().unwrap();
        assert_eq!(post["kind"], "posthoc_head_join");
        assert_eq!(post["not_used_for_input"], true);
    }
    #[test]
    fn mapping_requires_three_adjacent_hash_linked_pairs() {
        let mut evidence = mapping().evidence;
        evidence[2].parent_hash = B256::repeat_byte(0xff);
        assert!(SequenceHeightMap::from_evidence(evidence).is_err());
    }

    #[test]
    fn captured_t006_l1_header_is_not_misused_as_l2_height() {
        // Header-only capture excerpt; no transaction payload is fabricated.
        let captured = json!({
            "kind":"feed",
            "seq":83006740,
            "mono_ns":456,
            "raw":json!({"messages":[{"sequenceNumber":83006740,"message":{"message":{"header":{
                "kind":3,
                "sender":"0xa4b00000000000000000000073657175656e636572",
                "blockNumber":26145054,
                "timestamp":1791430855,
                "requestId":null,
                "baseFeeL1":"0x0"
            }}}}]}).to_string()
        });
        let mut driver = AutoFeedDriver::new(None);
        let record = driver.on_feed(&captured, 789);
        assert_eq!(record["status"], "BLOCKED_SEQUENCE_HEIGHT_MAP_UNKNOWN");
        assert_eq!(record["mapped_l2_height"], Value::Null);
        assert_eq!(
            record.pointer("/feed_l1_incoming_header/blockNumber"),
            Some(&json!(26145054))
        );
        assert_eq!(record["feed_l1_header_is_not_l2_header"], true);
        assert_eq!(record["feed_received_mono_ns"], 789);
    }
}
