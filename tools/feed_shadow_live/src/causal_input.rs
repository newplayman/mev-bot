//! Feed-arrival causal metadata that can be reconstructed without the future child header.
//! This deliberately emits a partial candidate, never a runnable simulation input.

use serde_json::{json, Value};

pub const NITRO_BLOCK_PROCESSOR_SOURCE_SHA256: &str =
    "1a847ed646a64f8df933d44dcce75f7dd062890363927739395f077cd906ac34";
pub const NITRO_L2_PRICING_SOURCE_SHA256: &str =
    "3b59b6f6d5b2ada784819f0cc5b765c8d2cd805d73e0aeb0d571969a97cb1c12";
pub const NITRO_GETH_BLOCK_GAS_LIMIT: u64 = 1_u64 << 50;

#[derive(Clone, Debug)]
pub struct CachedHeader {
    pub raw: Value,
    pub received_mono_ns: u64,
    pub source_mono_ns: u64,
}

pub fn assemble_candidate(
    event: &Value,
    received_mono_ns: u64,
    mapped_height: Option<u64>,
    mapping_offset: Option<i64>,
    mapping_samples: usize,
    mapping_locked_before_feed: bool,
    parent: Option<&CachedHeader>,
    previous: Option<&CachedHeader>,
) -> Value {
    let source_mono_ns = event.get("mono_ns").and_then(Value::as_u64);
    let raw = match parse_embedded(event, "raw") {
        Ok(value) => value,
        Err(reason) => return blocked(event, received_mono_ns, &reason),
    };
    let messages = match raw.get("messages").and_then(Value::as_array) {
        Some(messages) if messages.len() == 1 => messages,
        Some(_) => {
            return blocked(
                event,
                received_mono_ns,
                "feed frame does not contain exactly one L1 message",
            )
        }
        None => return blocked(event, received_mono_ns, "feed frame has no messages array"),
    };
    let message = &messages[0];
    let sequence = message
        .get("sequenceNumber")
        .and_then(Value::as_u64)
        .or_else(|| event.get("seq").and_then(Value::as_u64));
    let source_reported_block_hash = [
        "/blockHash",
        "/block_hash",
        "/header/blockHash",
        "/header/block_hash",
    ]
    .iter()
    .find_map(|path| raw.pointer(path).and_then(Value::as_str))
    .filter(|value| valid_hash(value))
    .map(str::to_ascii_lowercase);
    let header = match message.pointer("/message/message/header") {
        Some(header) => header,
        None => {
            return blocked(
                event,
                received_mono_ns,
                "L1 incoming-message header missing",
            )
        }
    };
    if header.get("kind").and_then(Value::as_u64) != Some(3) {
        return blocked(
            event,
            received_mono_ns,
            "L1 incoming-message kind is not L2Message(3)",
        );
    }
    let l1_number = parse_u64(header.get("blockNumber"));
    let l1_timestamp = parse_u64(header.get("timestamp"));
    let poster = header
        .get("sender")
        .and_then(Value::as_str)
        .filter(|s| valid_address(s));
    let base_fee_l1 = header.get("baseFeeL1").filter(|v| valid_quantity(v));
    let l1_complete =
        l1_number.is_some() && l1_timestamp.is_some() && poster.is_some() && base_fee_l1.is_some();

    let mut missing = Vec::new();
    let mut child = json!({
        "number":if mapping_locked_before_feed { mapped_height } else { None },
        "hash":null,
        "source_reported_block_hash":source_reported_block_hash,
        "source_reported_block_hash_verified":false,
        "parent_hash":null,
        "timestamp":null,
        "gas_limit":null,
        "base_fee_per_gas":null,
        "coinbase":null,
        "difficulty":null,
        "mix_digest":null,
        "extra_data":null,
        "source":"target_nitro_v3.12.1_createNewHeader",
        "source_sha256":NITRO_BLOCK_PROCESSOR_SOURCE_SHA256
    });

    if sequence.is_none() {
        missing.push("feed.sequence_number".to_string());
    }
    if source_mono_ns.is_none() {
        missing.push("feed.source_mono_ns".to_string());
    }
    if !mapping_locked_before_feed {
        missing.push("runtime_mapping_locked_before_this_feed".to_string());
    }
    if mapped_height.is_none() {
        missing.push("mapped_l2_height".to_string());
    }
    if !l1_complete {
        if l1_number.is_none() {
            missing.push("l1_context.l1_block_number".to_string());
        }
        if l1_timestamp.is_none() {
            missing.push("l1_context.l1_timestamp".to_string());
        }
        if poster.is_none() {
            missing.push("l1_context.poster_sender".to_string());
        }
        if base_fee_l1.is_none() {
            missing.push("l1_context.base_fee_l1".to_string());
        }
    }

    let mut parent_anchor = Value::Null;
    if mapping_locked_before_feed {
        if let (Some(height), Some(parent), Some(previous), Some(feed_source)) =
            (mapped_height, parent, previous, source_mono_ns)
        {
            let parent_header = rpc_header(&parent.raw);
            let previous_header = rpc_header(&previous.raw);
            let parent_number = parent_header.and_then(|h| parse_u64(h.get("number")));
            let parent_hash = parent_header.and_then(|h| h.get("hash").and_then(Value::as_str));
            let parent_parent_hash =
                parent_header.and_then(|h| h.get("parentHash").and_then(Value::as_str));
            let previous_number = previous_header.and_then(|h| parse_u64(h.get("number")));
            let previous_hash = previous_header
                .and_then(|h| h.get("hash").and_then(Value::as_str))
                .filter(|s| valid_hash(s));
            let parent_timestamp = parent_header.and_then(|h| parse_u64(h.get("timestamp")));
            let linked = parent_number == height.checked_sub(1)
                && previous_number == parent_number.and_then(|n| n.checked_sub(1))
                && parent_parent_hash
                    .zip(previous_hash)
                    .is_some_and(|(a, b)| a.eq_ignore_ascii_case(b))
                && parent_hash.is_some_and(valid_hash)
                && parent.received_mono_ns < received_mono_ns
                && previous.received_mono_ns < received_mono_ns
                && parent.source_mono_ns < feed_source
                && previous.source_mono_ns < feed_source;
            if linked {
                let parent_header = parent_header.unwrap();
                let number = parent_number.unwrap() + 1;
                let timestamp = l1_timestamp.zip(parent_timestamp).map(|(l1, p)| l1.max(p));
                child["number"] = json!(number);
                child["parent_hash"] = json!(parent_hash.unwrap());
                child["timestamp"] = timestamp.map_or(Value::Null, |v| json!(v));
                child["gas_limit"] = json!(NITRO_GETH_BLOCK_GAS_LIMIT);
                child["coinbase"] = poster.map_or(Value::Null, |v| json!(v));
                child["difficulty"] = json!(1);
                child["mix_digest"] = parent_header.get("mixHash").cloned().unwrap_or(Value::Null);
                child["extra_data"] = parent_header
                    .get("extraData")
                    .cloned()
                    .unwrap_or(Value::Null);
                parent_anchor = json!({
                    "number":parent_number,
                    "hash":parent_hash,
                    "parent_hash":parent_parent_hash,
                    "timestamp":parent_timestamp,
                    "received_mono_ns":parent.received_mono_ns,
                    "source_mono_ns":parent.source_mono_ns,
                    "source":"8548_newHeads_cached_before_feed"
                });
                if timestamp.is_none() {
                    missing.push("parent_header.timestamp".to_string());
                }
                if parent_header.get("mixHash").is_none() {
                    missing.push("child_header.mix_digest_parent_source".to_string());
                }
                if parent_header.get("extraData").is_none() {
                    missing.push("child_header.extra_data_parent_source".to_string());
                }
            } else {
                missing.push(
                    "causal_parent_header_not_cached_before_feed_with_linked_predecessor"
                        .to_string(),
                );
            }
        } else {
            missing.push("causal_parent_header_cache".to_string());
        }
    }

    // These fields depend on parent ArbOS state or a runtime chain configuration that
    // this observer does not possess. A post-feed child header cannot fill them.
    missing.extend([
        "child_header.base_fee_per_gas_requires_parent_arbos_pricing_state".to_string(),
        "child_header.hash_not_independently_recomputed_from_final_state_root".to_string(),
        "environment.chain_id_and_active_spec_id_runtime_binding".to_string(),
        "parent_snapshot.full_evm_state".to_string(),
        "feed_prefix_completeness_and_full_transaction_order".to_string(),
        "canonical_arbos_startBlock_and_full_transition".to_string(),
    ]);
    let missing_count = missing.len();
    json!({
        "schema":"feed_shadow_live.causal_input_candidate.v1",
        "kind":"causal_input_candidate",
        "status":if parent_anchor.is_null() { "BLOCKED_CAUSAL_PARENT_UNAVAILABLE" } else { "PARTIAL_CAUSAL_HEADER_RECONSTRUCTED" },
        "qualified":false,
        "prediction_counted":false,
        "net_counted":false,
        "feed_sequence_number":sequence,
        "feed_source_reported_block_hash":source_reported_block_hash,
        "feed_received_mono_ns":received_mono_ns,
        "feed_source_mono_ns":source_mono_ns,
        "mapping":{"offset":mapping_offset,"matching_pairs":mapping_samples,"locked_before_feed":mapping_locked_before_feed,"source":"feed_outer_blockHash_to_canonical_newHeads_hash"},
        "parent_anchor":parent_anchor,
        "child_header_known_fields":child,
        "l1_context":{"complete":l1_complete,"l1_block_number":l1_number,"l1_timestamp":l1_timestamp,"base_fee_l1":base_fee_l1,"l1_origin":poster,"source":"feed.L1IncomingMessageHeader"},
        "prefix_complete":false,
        "parent_snapshot_complete":false,
        "arbos_transition_applied":false,
        "missing_context":missing,
        "missing_context_count":missing_count,
        "simulation_input":null,
        "provenance":{
            "header_builder":"Nitro v3.12.1 arbos.createNewHeader",
            "header_builder_sha256":NITRO_BLOCK_PROCESSOR_SOURCE_SHA256,
            "gas_limit_source":"Nitro v3.12.1 arbos/l2pricing.go GethBlockGasLimit=1<<50",
            "gas_limit_source_sha256":NITRO_L2_PRICING_SOURCE_SHA256,
            "future_child_header_used":false,
            "post_feed_state_used":false
        }
    })
}

fn blocked(event: &Value, received_mono_ns: u64, reason: &str) -> Value {
    json!({"schema":"feed_shadow_live.causal_input_candidate.v1","kind":"causal_input_candidate","status":"BLOCKED_FEED_CONTEXT_INVALID","qualified":false,"prediction_counted":false,"net_counted":false,"feed_sequence_number":event.get("seq"),"feed_received_mono_ns":received_mono_ns,"child_header_known_fields":null,"l1_context":null,"missing_context":[reason],"simulation_input":null,"provenance":{"future_child_header_used":false,"post_feed_state_used":false}})
}

fn parse_embedded(event: &Value, key: &str) -> Result<Value, String> {
    let value = event
        .get(key)
        .and_then(Value::as_str)
        .ok_or_else(|| format!("{key} missing/not string"))?;
    serde_json::from_str(value).map_err(|e| format!("{key} JSON invalid: {e}"))
}

fn rpc_header(event_raw: &Value) -> Option<&Value> {
    event_raw
        .pointer("/params/result")
        .or_else(|| event_raw.pointer("/result"))
}

fn parse_u64(value: Option<&Value>) -> Option<u64> {
    let value = value?;
    value
        .as_u64()
        .or_else(|| u64::from_str_radix(value.as_str()?.strip_prefix("0x")?, 16).ok())
}

fn valid_hash(value: &str) -> bool {
    value.len() == 66
        && value.starts_with("0x")
        && value[2..].bytes().all(|b| b.is_ascii_hexdigit())
}

fn valid_address(value: &str) -> bool {
    value.len() == 42
        && value.starts_with("0x")
        && value[2..].bytes().all(|b| b.is_ascii_hexdigit())
}

fn valid_quantity(value: &Value) -> bool {
    if value.as_u64().is_some() {
        return true;
    }
    let Some(text) = value.as_str() else {
        return false;
    };
    if let Some(hex) = text.strip_prefix("0x") {
        return !hex.is_empty() && hex.bytes().all(|b| b.is_ascii_hexdigit());
    }
    !text.is_empty() && text.bytes().all(|b| b.is_ascii_digit())
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn header(number: u64, hash: u8, parent_hash: u8, timestamp: u64) -> CachedHeader {
        CachedHeader {
            raw: json!({"params":{"result":{
                "number":format!("0x{number:x}"),
                "hash":format!("0x{:0>64x}",hash),
                "parentHash":format!("0x{:0>64x}",parent_hash),
                "timestamp":format!("0x{timestamp:x}"),
                "mixHash":format!("0x{:0>64x}",hash + 10),
                "extraData":"0x1234"
            }}}),
            received_mono_ns: 900,
            source_mono_ns: 800,
        }
    }

    fn feed() -> Value {
        let raw = json!({"blockHash":"0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","messages":[{"sequenceNumber":44,"message":{"message":{"header":{
            "kind":3,"sender":"0x1111111111111111111111111111111111111111",
            "blockNumber":99,"timestamp":12,"baseFeeL1":"0x0","requestId":null
        },"l2Msg":"AQ=="}}}]});
        json!({"kind":"feed","seq":44,"mono_ns":1000,"raw":raw.to_string()})
    }

    #[test]
    fn only_source_proven_header_fields_are_reconstructed_from_prior_parent_and_feed_l1_header() {
        let parent = header(101, 2, 1, 10);
        let previous = header(100, 1, 0, 9);
        let candidate = assemble_candidate(
            &feed(),
            1100,
            Some(102),
            Some(58),
            3,
            true,
            Some(&parent),
            Some(&previous),
        );
        assert_eq!(candidate["status"], "PARTIAL_CAUSAL_HEADER_RECONSTRUCTED");
        assert_eq!(candidate["child_header_known_fields"]["number"], 102);
        assert_eq!(
            candidate["child_header_known_fields"]["parent_hash"],
            format!("0x{:0>64x}", 2)
        );
        assert_eq!(candidate["child_header_known_fields"]["timestamp"], 12);
        assert_eq!(
            candidate["child_header_known_fields"]["gas_limit"],
            NITRO_GETH_BLOCK_GAS_LIMIT
        );
        assert_eq!(
            candidate["child_header_known_fields"]["coinbase"],
            "0x1111111111111111111111111111111111111111"
        );
        assert_eq!(candidate["child_header_known_fields"]["difficulty"], 1);
        assert_eq!(
            candidate["child_header_known_fields"]["base_fee_per_gas"],
            Value::Null
        );
        assert_eq!(candidate["child_header_known_fields"]["hash"], Value::Null);
        assert_eq!(
            candidate["child_header_known_fields"]["source_reported_block_hash"],
            "0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
        );
        assert_eq!(
            candidate["child_header_known_fields"]["source_reported_block_hash_verified"],
            false
        );
        assert_eq!(candidate["l1_context"]["complete"], true);
        assert_eq!(candidate["simulation_input"], Value::Null);
        assert_eq!(candidate["qualified"], false);
        assert!(candidate["missing_context"]
            .as_array()
            .unwrap()
            .iter()
            .any(|v| v == "child_header.base_fee_per_gas_requires_parent_arbos_pricing_state"));
    }

    #[test]
    fn mapping_or_parent_not_strictly_pre_feed_cannot_fill_candidate_header() {
        let mut parent = header(101, 2, 1, 10);
        parent.received_mono_ns = 1200;
        let previous = header(100, 1, 0, 9);
        let candidate = assemble_candidate(
            &feed(),
            1100,
            Some(102),
            Some(58),
            3,
            false,
            Some(&parent),
            Some(&previous),
        );
        assert_eq!(
            candidate["child_header_known_fields"]["number"],
            Value::Null
        );
        assert_eq!(candidate["parent_anchor"], Value::Null);
        assert_eq!(candidate["simulation_input"], Value::Null);
        assert_eq!(candidate["qualified"], false);
    }

    #[test]
    fn cached_future_parent_is_rejected_even_with_prelocked_mapping() {
        let mut parent = header(101, 2, 1, 10);
        parent.received_mono_ns = 1200;
        let previous = header(100, 1, 0, 9);
        let candidate = assemble_candidate(
            &feed(),
            1100,
            Some(102),
            Some(58),
            3,
            true,
            Some(&parent),
            Some(&previous),
        );
        assert_eq!(candidate["status"], "BLOCKED_CAUSAL_PARENT_UNAVAILABLE");
        assert_eq!(candidate["child_header_known_fields"]["number"], 102);
        assert_eq!(
            candidate["child_header_known_fields"]["parent_hash"],
            Value::Null
        );
        assert_eq!(candidate["parent_anchor"], Value::Null);
        assert!(candidate["missing_context"]
            .as_array()
            .unwrap()
            .iter()
            .any(|v| v == "causal_parent_header_not_cached_before_feed_with_linked_predecessor"));
    }
}
