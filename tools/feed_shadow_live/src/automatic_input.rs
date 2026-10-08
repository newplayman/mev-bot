//! Source-bound construction of the restricted Nitro diagnostic BlockInput.
//! This builder never upgrades qualification; missing parent words stop the
//! candidate instead of being filled with zero.

use crate::automatic_prefetch::{AutomaticPrefetchJob, RuntimeChainConfigBytes};
use alloy_primitives::{Address, B256, U256};
use feed_state_mirror::{
    BlockAnchor, EvidencePhase, EvidenceSource, MirrorSnapshot, MissingField, PrefetchDone,
    PrefetchValue,
};
use serde_json::{json, Value};

fn addr(s: &str) -> Result<Address, String> {
    s.parse().map_err(|e| format!("invalid address: {e}"))
}
fn hash(v: Option<&Value>, name: &str) -> Result<B256, String> {
    v.and_then(Value::as_str)
        .ok_or_else(|| format!("{name} missing"))?
        .parse()
        .map_err(|e| format!("{name} invalid: {e}"))
}
fn u64v(v: Option<&Value>, name: &str) -> Result<u64, String> {
    let v = v.ok_or_else(|| format!("{name} missing"))?;
    v.as_u64()
        .or_else(|| {
            v.as_str()
                .and_then(|s| u64::from_str_radix(s.strip_prefix("0x").unwrap_or(s), 16).ok())
        })
        .ok_or_else(|| format!("{name} invalid uint64"))
}
fn u256v(v: Option<&Value>, name: &str) -> Result<U256, String> {
    let v = v.ok_or_else(|| format!("{name} missing"))?;
    if let Some(value) = v.as_u64() {
        return Ok(U256::from(value));
    }
    let s = v
        .as_str()
        .ok_or_else(|| format!("{name} must be a JSON integer or hex string"))?;
    U256::from_str_radix(s.strip_prefix("0x").unwrap_or(s), 16)
        .map_err(|e| format!("{name} invalid uint256: {e}"))
}
fn word(value: U256) -> String {
    format!("{:#x}", B256::from(value.to_be_bytes::<32>()))
}

fn slot_value(
    anchor: BlockAnchor,
    dones: &[PrefetchDone],
    owner: Address,
    slot: B256,
) -> Result<U256, String> {
    dones
        .iter()
        .find_map(|d| {
            if d.request.anchor_number != anchor.number
                || d.request.anchor_hash != anchor.hash
                || d.request.epoch != anchor.epoch
                || d.request.address != owner
                || d.request.field != MissingField::Storage(U256::from_be_slice(slot.as_slice()))
                || d.provenance.anchor_number != anchor.number
                || d.provenance.anchor_hash != anchor.hash
                || d.provenance.epoch != anchor.epoch
                || d.provenance.phase != EvidencePhase::BlockEnd
                || d.provenance.source != EvidenceSource::RpcParentState
            {
                return None;
            }
            match d.value {
                PrefetchValue::Storage { value } => Some(value),
                _ => None,
            }
        })
        .ok_or_else(|| format!("missing parent storage word owner={owner} slot={slot:#x}"))
}
fn u64_slot(
    anchor: BlockAnchor,
    dones: &[PrefetchDone],
    owner: Address,
    slot: B256,
    field: &str,
) -> Result<u64, String> {
    let v = slot_value(anchor, dones, owner, slot)?;
    if v > U256::from(u64::MAX) {
        return Err(format!("{field} does not fit uint64"));
    }
    Ok(v.to::<u64>())
}
fn raw_frame(event: &Value) -> Result<Value, String> {
    let raw = event.get("raw").ok_or("feed raw frame missing")?;
    match raw {
        Value::String(s) => serde_json::from_str(s).map_err(|e| format!("feed raw JSON: {e}")),
        v => Ok(v.clone()),
    }
}

pub fn build_diagnostic_block_input(
    job: &AutomaticPrefetchJob,
    snapshot: &MirrorSnapshot,
    config: &RuntimeChainConfigBytes,
    dones: &[PrefetchDone],
    observed_client_version: &str,
) -> Result<Value, String> {
    if observed_client_version != feed_sequential_shadow::arbos::TARGET_NITRO_CLIENT_VERSION {
        return Err(format!("observed runtime client version is not the locked Nitro build: {observed_client_version}"));
    }
    let candidate = &job.causal_candidate;
    let parent = candidate
        .get("parent_anchor")
        .ok_or("causal parent anchor missing")?;
    let child = candidate
        .get("child_header_known_fields")
        .ok_or("causal child fields missing")?;
    let parent_number = u64v(parent.get("number"), "parent number")?;
    let parent_hash = hash(parent.get("hash"), "parent hash")?;
    let parent_timestamp = u64v(parent.get("timestamp"), "parent timestamp")?;
    if parent_number != job.anchor.number || parent_hash != job.anchor.hash {
        return Err("candidate parent differs from prefetch anchor".into());
    }
    if config.anchor != job.anchor || !config.canonical_recheck || !config.semantic_equal_official {
        return Err(
            "runtime ChainConfig is not semantically verified at the exact parent anchor".into(),
        );
    }
    let child_number = u64v(child.get("number"), "child number")?;
    let timestamp = u64v(child.get("timestamp"), "child timestamp")?;
    let child_parent_hash = hash(child.get("parent_hash"), "child parent hash")?;
    if child_number != parent_number + 1 || child_parent_hash != parent_hash {
        return Err("candidate child is not direct parent successor".into());
    }
    let raw = raw_frame(&job.raw_event)?;
    let messages = raw
        .get("messages")
        .and_then(Value::as_array)
        .ok_or("feed messages missing")?;
    if messages.len() != 1
        || messages[0]
            .pointer("/message/message/header/kind")
            .and_then(Value::as_u64)
            != Some(3)
    {
        return Err("only one kind=3 feed message is accepted".into());
    }
    let l1_header = messages[0]
        .pointer("/message/message/header")
        .ok_or("L1 incoming header missing")?;
    let l1_number = u64v(l1_header.get("blockNumber"), "L1 header blockNumber")?;
    let l1_timestamp = u64v(l1_header.get("timestamp"), "L1 header timestamp")?;
    let l1_origin = addr(
        l1_header
            .get("sender")
            .and_then(Value::as_str)
            .ok_or("L1 poster missing")?,
    )?;
    let l1_base_fee = u256v(l1_header.get("baseFeeL1"), "L1 baseFeeL1")?;
    let owner = addr(crate::system_parent_plan::ARBOS_STATE_ADDRESS)?;
    let root = |offset| feed_sequential_shadow::arbos::arbos_storage_slot(0, offset);
    let l2 = |offset| {
        feed_sequential_shadow::pricing_layout::arbos_nested_storage_slot(&[&[1u8]], offset)
    };
    let arbos_version = u64_slot(job.anchor, dones, owner, root(0), "arbosVersion")?;
    if arbos_version != 61 {
        return Err(format!("unsupported parent ArbOS version {arbos_version}"));
    }
    let history_owner = addr(crate::system_parent_plan::HISTORY_STORAGE_ADDRESS)?;
    let history_slot = feed_sequential_shadow::arbos::history_storage_slot(parent_number);
    let history_pre = slot_value(job.anchor, dones, history_owner, history_slot)?;
    let history_code_hash = dones
        .iter()
        .find_map(|d| {
            if d.request.anchor_number != job.anchor.number
                || d.request.anchor_hash != job.anchor.hash
                || d.request.epoch != job.anchor.epoch
                || d.request.address != history_owner
                || !matches!(d.request.field, MissingField::Account)
            {
                return None;
            }
            match d.value {
                PrefetchValue::AccountPresent { code_hash, .. } => Some(code_hash),
                _ => None,
            }
        })
        .ok_or("history storage account absent or unproven")?;
    if history_code_hash.to_string().to_ascii_lowercase()
        != feed_sequential_shadow::arbos::HISTORY_STORAGE_CODE_HASH
    {
        return Err("history contract code hash mismatch".into());
    }

    let multi_len = u64_slot(
        job.anchor,
        dones,
        owner,
        feed_sequential_shadow::pricing_layout::arbos_nested_storage_slot(&[&[1u8], &[1u8]], 0),
        "multiGasConstraints.length",
    )?;
    if multi_len != 0 {
        return Err(format!(
            "unsupported nonempty multiGasConstraints.length={multi_len}"
        ));
    }
    let single_len = u64_slot(
        job.anchor,
        dones,
        owner,
        feed_sequential_shadow::pricing_layout::arbos_nested_storage_slot(&[&[1u8], &[0u8]], 0),
        "gasConstraints.length",
    )?;
    if single_len > 32 {
        return Err(format!(
            "single constraints exceed bounded cap: {single_len}"
        ));
    }
    let mut single = Vec::new();
    for i in 0..single_len {
        let idx = i.to_be_bytes();
        let path = [&[1u8][..], &[0u8][..], &idx[..]];
        single.push(json!({
            "target":u64_slot(job.anchor,dones,owner,feed_sequential_shadow::pricing_layout::arbos_nested_storage_slot(&path,0),"gasConstraint.target")?,
            "adjustment_window":u64_slot(job.anchor,dones,owner,feed_sequential_shadow::pricing_layout::arbos_nested_storage_slot(&path,1),"gasConstraint.adjustmentWindow")?,
            "backlog":u64_slot(job.anchor,dones,owner,feed_sequential_shadow::pricing_layout::arbos_nested_storage_slot(&path,2),"gasConstraint.backlog")?
        }));
    }
    let base_fee = slot_value(job.anchor, dones, owner, l2(2))?;
    let minimum_fee = slot_value(job.anchor, dones, owner, l2(3))?;
    if base_fee > U256::from(u64::MAX) {
        return Err("child base fee exceeds BlockInput u64".into());
    }
    let put_slot =
        feed_sequential_shadow::pricing_layout::arbos_nested_storage_slot(&[&[2u8], &[0u8]], 0);
    let get_slot =
        feed_sequential_shadow::pricing_layout::arbos_nested_storage_slot(&[&[2u8], &[0u8]], 1);
    let put = u64_slot(job.anchor, dones, owner, put_slot, "retryable.nextPut")?;
    let get = u64_slot(job.anchor, dones, owner, get_slot, "retryable.nextGet")?;
    let retry_empty = put == get;
    let retry_head = if retry_empty {
        Value::Null
    } else {
        if put < get {
            return Err("retryable queue put pointer below get pointer".into());
        }
        let ticket = slot_value(
            job.anchor,
            dones,
            owner,
            feed_sequential_shadow::pricing_layout::arbos_nested_storage_slot(
                &[&[2u8], &[0u8]],
                get,
            ),
        )?;
        let ticket_b = B256::from(ticket.to_be_bytes::<32>());
        let timeout_slot = feed_sequential_shadow::pricing_layout::arbos_nested_storage_slot(
            &[&[2u8], ticket_b.as_slice()],
            5,
        );
        let windows_slot = feed_sequential_shadow::pricing_layout::arbos_nested_storage_slot(
            &[&[2u8], ticket_b.as_slice()],
            6,
        );
        let timeout = slot_value(job.anchor, dones, owner, timeout_slot)?;
        let windows = slot_value(job.anchor, dones, owner, windows_slot)?;
        let aw = |slot: B256, value: U256| json!({"owner":owner,"slot":slot,"value":word(value),"anchor_number":job.anchor.number,"anchor_hash":job.anchor.hash});
        json!({"schema":"feed_arbos61_retryable_head_input.v1","chain_id":4663,"client_version":observed_client_version,"arbos_version":aw(root(0),U256::from(arbos_version)),"anchor_number":parent_number,"anchor_hash":parent_hash,"next_put":aw(put_slot,U256::from(put)),"next_get":aw(get_slot,U256::from(get)),"queue_head_ticket":aw(feed_sequential_shadow::pricing_layout::arbos_nested_storage_slot(&[&[2u8], &[0u8]],get),ticket),"ticket_timeout":aw(timeout_slot,timeout),"timeout_windows_left":aw(windows_slot,windows),"l2_header_number":child_number,"l2_header_hash":null,"l2_header_parent_hash":parent_hash,"l2_header_timestamp":timestamp})
    };
    let parent_words: Vec<Value> = dones.iter().filter_map(|d| {
        if d.request.anchor_number!=job.anchor.number || d.request.anchor_hash!=job.anchor.hash || d.request.epoch!=job.anchor.epoch || d.provenance.source!=EvidenceSource::RpcParentState || d.provenance.phase!=EvidencePhase::BlockEnd { return None; }
        let MissingField::Storage(slot)=d.request.field else { return None; };
        let PrefetchValue::Storage{value}=d.value else { return None; };
        Some(json!({"owner":d.request.address,"slot":B256::from(slot.to_be_bytes::<32>()),"value":word(value),"anchor_number":job.anchor.number,"anchor_hash":job.anchor.hash}))
    }).collect();
    let history_code = json!({"owner":history_owner,"code_hash":history_code_hash,"anchor_number":parent_number,"anchor_hash":parent_hash});
    let step = feed_sequential_shadow::arbos::canonical_header_startblock_step(
        parent_number,
        parent_hash,
        parent_timestamp,
        child_number,
        None,
        timestamp,
        4663,
        l1_base_fee,
        l1_number,
    )?;
    let step_json = json!({"origin":"canonical_header_generated","feed_ordinal":null,"parent_hash":step.parent_hash,"block_number":step.block_number,"chain_type":step.chain_type,"target":step.target,"calldata":step.calldata,"canonical_source":step.canonical_source.as_ref().map(|s|json!({"header_number":s.header_number,"parent_hash":s.parent_hash,"timestamp":s.timestamp,"header_hash":s.header_hash,"implementation_sha256":s.implementation_sha256})),"state_patch":[]});
    let next_l1 = u64_slot(
        job.anchor,
        dones,
        owner,
        feed_sequential_shadow::arbos::arbos_storage_slot(6, 0),
        "Blockhashes.nextL1BlockNumber",
    )?;
    let time_passed = timestamp.saturating_sub(parent_timestamp);
    let overlay = json!({
        "schema":"feed_arbos61_startblock_overlay_input.v1","chain_id":4663,
      "parent_header":{"number":parent_number,"hash":parent_hash,"parent_hash":parent.get("parent_hash"),"timestamp":parent_timestamp},
      "child_header":{"number":child_number,"hash":null,"parent_hash":parent_hash,"timestamp":timestamp},
      "l1_base_fee_wei":l1_base_fee,"raw_internal_tx":"","system_step":step_json,
      "history":{"client_version":observed_client_version,"nitro_internal_tx_sha256":feed_sequential_shadow::arbos::NITRO_V3_12_1_INTERNAL_TX_SHA256,"geth_protocol_params_sha256":feed_sequential_shadow::arbos::GETH_HISTORY_PARAMS_SHA256,"arbos_version":61,"block_number":child_number,"block_parent_hash":parent_hash,"parent_state_anchor_number":parent_number,"parent_state_anchor_hash":parent_hash,"history_storage_owner":history_owner,"history_storage_code_hash":history_code_hash,"history_slot":history_slot,"history_pre_value":word(history_pre),"evidence_origin":"canonical_parent_state_read"},
      "history_code":history_code,
      "l1_history":{"schema":"feed_arbos61_l1_block_history_input.v1","arbos_version":61,"start_block_l1_number":l1_number,"l1_header_number":l1_number,"parent_l2_number":parent_number,"parent_l2_hash":parent_hash,"parent_state_anchor_number":parent_number,"parent_state_anchor_hash":parent_hash,"parent_next_l1_number":next_l1,"physical_owner":owner},
      "pricing":{"schema":"feed_arbos_pricing_input.v1","arbos_version":61,"parent_state_anchor_hash":parent_hash,"time_passed":time_passed,"minimum_base_fee_wei":minimum_fee,"multi_constraints_len":multi_len,"single_constraints_len":single_len,"single_constraints":single,"legacy_state":null},
      "parent_base_fee_wei":base_fee,
      "retryable_empty":{"schema":"feed_arbos61_retryable_empty_input.v1","arbos_version":61,"physical_owner":owner,"parent_state_anchor_number":parent_number,"parent_state_anchor_hash":parent_hash,"next_put_offset":put,"next_get_offset":get},
      "retryable_head":retry_head,
      "upgrade_noop":{"schema":"feed_arbos61_upgrade_noop_input.v1","arbos_version":61,"physical_owner":owner,"parent_state_anchor_number":parent_number,"parent_state_anchor_hash":parent_hash,"current_l2_header_number":child_number,"current_l2_header_hash":null,"current_l2_parent_hash":parent_hash,"current_l2_timestamp":timestamp,"scheduled_upgrade_version":u64_slot(job.anchor,dones,owner,root(1),"upgradeVersion")?,"scheduled_upgrade_timestamp":u64_slot(job.anchor,dones,owner,root(2),"upgradeTimestamp")?},
      "parent_state_words":parent_words
    });
    let frame_json = serde_json::to_string(&raw).map_err(|e| e.to_string())?;
    let decoded = feed_rust_decode_bench::decode_raw_feed_frame(&frame_json)
        .map_err(|e| format!("feed decode: {e}"))?;
    if decoded.seq != child_number {
        return Err(format!(
            "feed sequence {} does not equal mapped L2 height {child_number}",
            decoded.seq
        ));
    }
    let expected: Vec<String> = decoded
        .signed_txs
        .iter()
        .map(|tx| format!("{:#x}", tx.tx_hash))
        .collect();
    if expected.is_empty() {
        return Err("feed has no signed ordinary transactions".into());
    }
    let difficulty = U256::from(1u64);
    let profile = json!({
        "client_version":observed_client_version,
        "nitro_commit":feed_sequential_shadow::nitro_profile::NITRO_COMMIT,
        "geth_commit":feed_sequential_shadow::nitro_profile::GETH_COMMIT,
        "internal_tx_source_sha256":feed_sequential_shadow::arbos::NITRO_V3_12_1_INTERNAL_TX_SHA256,
        "block_processor_sha256":feed_sequential_shadow::nitro_profile::BLOCK_PROCESSOR_SHA256,
        "rules_config_sha256":feed_sequential_shadow::nitro_profile::RULES_CONFIG_SHA256,
        "state_transition_sha256":feed_sequential_shadow::nitro_profile::STATE_TRANSITION_SHA256,
        "chain_id":4663,"arbos_version":arbos_version,"parent_anchor":job.anchor,"arbos_version_anchor":job.anchor,
        "runtime_chain_config":{"serialized_bytes_sha256":config.sha256,"parent_anchor":config.anchor,"canonical_recheck":config.canonical_recheck,"mpt_verified":config.mpt_verified,"semantic_equal_official":config.semantic_equal_official,"config_chain_id":config.config_fields.as_ref().ok_or("ChainConfig fields unavailable")?.config_chain_id,"enable_ar_bos":config.config_fields.as_ref().unwrap().enable_ar_bos,"allow_debug_precompiles":config.config_fields.as_ref().unwrap().allow_debug_precompiles,"data_availability_committee":config.config_fields.as_ref().unwrap().data_availability_committee,"initial_arbos_version":config.config_fields.as_ref().unwrap().initial_arbos_version,"max_code_size":config.config_fields.as_ref().unwrap().max_code_size,"max_init_code_size":config.config_fields.as_ref().unwrap().max_init_code_size},
        "transactions":[]
    });
    Ok(json!({
      "schema":"feed_sequential_shadow.input.v1","prefix_complete":true,"expected_tx_hashes":expected,"raw_feed_frame":raw,"parent_snapshot":snapshot,
      "block":{"number":child_number,"hash":null,"parent_hash":parent_hash,"timestamp":timestamp,"parent_timestamp":parent_timestamp,"gas_limit":1u64<<50,"base_fee":base_fee.to::<u64>(),"coinbase":l1_origin,"difficulty":difficulty,"prevrandao":B256::from(difficulty.to_be_bytes::<32>()),"parent_epoch":job.anchor.epoch,"blob_excess_gas":null,"blob_base_fee_update_fraction":null,"slot_number":null},
      "environment":{"chain_id":4663,"execution_family":"arbitrum_nitro","spec_id":"OSAKA","complete":true,"nitro_profile":profile},
      "l1_context":{"complete":true,"l1_block_number":l1_number,"l1_timestamp":l1_timestamp,"base_fee_l1":l1_base_fee,"l1_origin":l1_origin},
      "arbos_system":{"mode":"fail_closed","steps":[step_json],"transition_binding":null},
      "start_block_overlay":overlay
    }))
}

pub fn execute_block_input(input: &Value) -> Value {
    match serde_json::to_string(input) {
        Ok(line) => feed_sequential_shadow::parse_and_run_line(&line),
        Err(error) => {
            json!({"schema":"feed_sequential_shadow.output.v1","status":"INPUT_SERIALIZE_REJECTED","error":error.to_string()})
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use feed_state_mirror::{ParentState, PrefetchRequest};
    #[test]
    fn u64_quantity_parser_rejects_missing_and_bad_values() {
        assert_eq!(u64v(Some(&json!("0x2a")), "n").unwrap(), 42);
        assert!(u64v(None, "n").is_err());
        assert!(u64v(Some(&json!("0xzz")), "n").is_err());
    }

    #[test]
    fn captured_t008_kind3_header_accepts_numeric_base_fee_l1() {
        // Header fragment copied from feed seq 83262695 in the locally captured
        // T008 JSONL. The signed L2 payload is intentionally omitted.
        let event = json!({"raw":include_str!("../fixtures/t008-kind3-header.json")});
        let raw = raw_frame(&event).unwrap();
        let header = raw["messages"][0]
            .pointer("/message/message/header")
            .expect("captured inner L1IncomingMessage header");
        assert_eq!(header["kind"], 3);
        assert_eq!(header["blockNumber"], 26147244u64);
        assert_eq!(header["baseFeeL1"], 0);
        assert_eq!(
            u256v(header.get("baseFeeL1"), "L1 baseFeeL1").unwrap(),
            U256::ZERO
        );
        assert_eq!(u256v(Some(&json!(42)), "numeric").unwrap(), U256::from(42));
        assert_eq!(u256v(Some(&json!("0x2a")), "hex").unwrap(), U256::from(42));
    }

    #[test]
    fn parent_storage_word_requires_exact_anchor_and_rpc_provenance() {
        let anchor = BlockAnchor {
            number: 100,
            hash: B256::repeat_byte(0x44),
            epoch: 3,
        };
        let owner = Address::repeat_byte(0x11);
        let slot = B256::repeat_byte(0x22);
        let request = PrefetchRequest {
            anchor_number: anchor.number,
            anchor_hash: anchor.hash,
            epoch: anchor.epoch,
            address: owner,
            field: MissingField::Storage(U256::from_be_slice(slot.as_slice())),
        };
        let done = PrefetchDone {
            request,
            value: PrefetchValue::Storage {
                value: U256::from(7),
            },
            provenance: ParentState::at(anchor),
        };
        assert_eq!(
            slot_value(anchor, &[done.clone()], owner, slot).unwrap(),
            U256::from(7)
        );
        let wrong = BlockAnchor {
            number: 101,
            ..anchor
        };
        assert!(slot_value(wrong, &[done], owner, slot).is_err());
    }

    #[test]
    fn executable_adapter_invokes_sequential_runner_and_preserves_block_output() {
        let input: Value = serde_json::from_str(include_str!(
            "../../feed_sequential_shadow/fixtures/diagnostic_success.jsonl"
        ))
        .unwrap();
        let output = execute_block_input(&input);
        assert_eq!(output["schema"], "feed_sequential_shadow.output.v1");
        assert_eq!(output["status"], "DIAGNOSTIC_EVM_SEQUENTIAL_ONLY");
        assert_eq!(output["qualification"]["qualified"], false);
        assert!(output["tx_results"]
            .as_array()
            .is_some_and(|rows| !rows.is_empty()));
    }
}
