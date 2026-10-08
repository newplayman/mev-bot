use alloy_primitives::{B256, U256};
use feed_sequential_shadow::{
    arbos::START_BLOCK_SELECTOR,
    pricing::{evaluate_update, single_constraint_state_delta, PricingInput, SingleGasConstraint},
    pricing_layout::arbos_nested_storage_slot,
};
use serde_json::{json, Value};
use std::{env, fs, time::Instant};

const CHAIN_ID: u64 = 4663;
const OWNER: &str = "0xa4b05fffffffffffffffffffffffffffffffffff";
const PARENT_HASH: &str = "0x8f07a957600d96ef03f53a9726bf537131d91549483a811f809a547de67be747";
const CHILD_HASH: &str = "0x296bcfedfb63c86b377f07a0f8b6c6fb7d258a82c19835bf5d2afad83b03e66b";
const TRACE_TX: &str = "0x3aac1baf90f4c5437c4a37d7c5569e22620683b4dce725b1013ccc36a48bcef6";
const EXPECTED_CODE_HASH: &str =
    "0xc5d2460186f7233c927e7db2dcc703c0e500b653ca82273b7bfad8045d85a470";

fn hex_u64(value: &Value, label: &str) -> Result<u64, String> {
    let s = value
        .as_str()
        .ok_or_else(|| format!("{label} must be a hex string"))?;
    let n = U256::from_str_radix(s.trim_start_matches("0x"), 16)
        .map_err(|e| format!("invalid {label}: {e}"))?;
    if n > U256::from(u64::MAX) {
        return Err(format!("{label} exceeds uint64"));
    }
    Ok(n.to::<u64>())
}

fn hex_u256(value: &Value, label: &str) -> Result<U256, String> {
    let s = value
        .as_str()
        .ok_or_else(|| format!("{label} must be a hex string"))?;
    U256::from_str_radix(s.trim_start_matches("0x"), 16)
        .map_err(|e| format!("invalid {label}: {e}"))
}

fn transaction_input_word(input: &[u8], index: usize) -> Result<&[u8], String> {
    let begin = 4 + index * 32;
    input
        .get(begin..begin + 32)
        .ok_or_else(|| format!("startBlock ABI word {index} is missing"))
}

fn abi_u64(input: &[u8], index: usize, label: &str) -> Result<u64, String> {
    let word = transaction_input_word(input, index)?;
    if word[..24].iter().any(|b| *b != 0) {
        return Err(format!("startBlock {label} overflows uint64"));
    }
    Ok(u64::from_be_bytes(
        word[24..].try_into().expect("8-byte suffix"),
    ))
}

fn response_result<'a>(responses: &'a Value, method: &str) -> Result<&'a Value, String> {
    responses
        .as_array()
        .ok_or_else(|| "responses must be an array".to_string())?
        .iter()
        .find(|r| r["method"] == method && !r["rpc"]["result"].is_null())
        .map(|r| &r["rpc"]["result"])
        .ok_or_else(|| format!("missing non-null {method} response"))
}

fn block_result<'a>(responses: &'a Value, method: &str, number: &str) -> Result<&'a Value, String> {
    responses
        .as_array()
        .ok_or_else(|| "responses must be an array".to_string())?
        .iter()
        .find(|r| {
            r["method"] == method && r["params"][0] == number && !r["rpc"]["result"].is_null()
        })
        .map(|r| &r["rpc"]["result"])
        .ok_or_else(|| format!("missing non-null {method} for block {number}"))
}

fn expected_slot(field: &str) -> Result<B256, String> {
    match field {
        "arbos_version" => Ok(arbos_nested_storage_slot(&[], 0)),
        "multiGasConstraints.length" => Ok(arbos_nested_storage_slot(&[&[1u8][..], &[1u8][..]], 0)),
        "gasConstraints.length" => Ok(arbos_nested_storage_slot(&[&[1u8][..], &[0u8][..]], 0)),
        "minimum_base_fee_wei" => Ok(arbos_nested_storage_slot(&[&[1u8][..]], 3)),
        "speed_limit_per_second" => Ok(arbos_nested_storage_slot(&[&[1u8][..]], 0)),
        "gas_backlog" => Ok(arbos_nested_storage_slot(&[&[1u8][..]], 4)),
        "pricing_inertia" => Ok(arbos_nested_storage_slot(&[&[1u8][..]], 5)),
        "backlog_tolerance" => Ok(arbos_nested_storage_slot(&[&[1u8][..]], 6)),
        "base_fee_wei_before_step" => Ok(arbos_nested_storage_slot(&[&[1u8][..]], 2)),
        _ => {
            let (index, name) = field
                .strip_prefix("gasConstraints[")
                .and_then(|s| s.split_once("]."))
                .ok_or_else(|| format!("unknown proof field {field}"))?;
            let index: u64 = index
                .parse()
                .map_err(|_| format!("invalid constraint index in {field}"))?;
            let offset = match name {
                "target" => 0,
                "adjustmentWindow" => 1,
                "backlog" => 2,
                _ => return Err(format!("unknown constraint field {name}")),
            };
            let index_bytes = index.to_be_bytes();
            Ok(arbos_nested_storage_slot(
                &[&[1u8][..], &[0u8][..], &index_bytes],
                offset,
            ))
        }
    }
}

fn audit(doc: &Value) -> Result<Value, String> {
    if doc["kind"] != "pricing_single_parent_to_child" || doc["canonical_parent_hash_same"] != true
    {
        return Err("wrong evidence kind or parent canonical recheck failed".into());
    }
    let parent_hash = doc["parent_hash"]
        .as_str()
        .ok_or_else(|| "parent_hash missing".to_string())?;
    let child_hash = doc["child_hash"]
        .as_str()
        .ok_or_else(|| "child_hash missing".to_string())?;
    if parent_hash != PARENT_HASH || child_hash != CHILD_HASH {
        return Err("parent or child hash does not match this pinned fixture".into());
    }
    let template = &doc["template"];
    let chain_id = response_result(&doc["responses"], "eth_chainId")?;
    if template["chain_id"] != CHAIN_ID
        || hex_u64(chain_id, "eth_chainId")? != CHAIN_ID
        || template["owner"] != OWNER
        || template["method"] != "eth_getProof"
    {
        return Err("proof chain, owner, method, or parent anchor mismatch".into());
    }
    let proof_response = doc["responses"]
        .as_array()
        .and_then(|rs| {
            rs.iter()
                .find(|r| r["method"] == "eth_getProof" && !r["rpc"]["result"].is_null())
        })
        .ok_or_else(|| "missing non-null eth_getProof response".to_string())?;
    if proof_response["params"][0] != OWNER
        || proof_response["params"][2]["blockHash"] != parent_hash
        || proof_response["params"][2]["requireCanonical"] != true
    {
        return Err("eth_getProof request did not use the canonical parent hash anchor".into());
    }
    let proof = response_result(&doc["responses"], "eth_getProof")?;
    if proof["address"] != OWNER || proof["codeHash"] != EXPECTED_CODE_HASH {
        return Err("eth_getProof owner/codeHash mismatch".into());
    }
    if doc["mpt_proof_verified"] != false {
        return Err(
            "fixture trust marker changed; expected RPC-reported, unverified MPT proof".into(),
        );
    }
    let storage_proof = proof["storageProof"]
        .as_array()
        .ok_or_else(|| "storageProof array missing".to_string())?;
    let requested = template["slots"]
        .as_array()
        .ok_or_else(|| "template slots missing".to_string())?;
    let requested_keys = template["storage_keys"]
        .as_array()
        .ok_or_else(|| "template storage_keys missing".to_string())?;
    if requested.len() != 15
        || storage_proof.len() != requested.len()
        || requested_keys.len() != requested.len()
    {
        return Err("expected exactly 15 requested and returned storage slots".into());
    }
    let mut values = serde_json::Map::new();
    for (index, (slot_req, proof_slot)) in requested.iter().zip(storage_proof).enumerate() {
        let field = slot_req["field"]
            .as_str()
            .ok_or_else(|| "slot field missing".to_string())?;
        let slot = slot_req["slot"]
            .as_str()
            .ok_or_else(|| format!("slot missing for {field}"))?;
        let expected = expected_slot(field)?;
        if requested_keys[index] != slot
            || slot.parse::<B256>().map_err(|e| e.to_string())? != expected
            || proof_slot["key"] != slot
        {
            return Err(format!("slot key/field binding mismatch for {field}"));
        }
        if values
            .insert(field.to_string(), proof_slot["value"].clone())
            .is_some()
        {
            return Err(format!("duplicate proof field {field}"));
        }
    }
    let u64_field = |field: &str| -> Result<u64, String> {
        hex_u64(
            values
                .get(field)
                .ok_or_else(|| format!("missing proof value {field}"))?,
            field,
        )
    };
    let u256_field = |field: &str| -> Result<U256, String> {
        hex_u256(
            values
                .get(field)
                .ok_or_else(|| format!("missing proof value {field}"))?,
            field,
        )
    };
    let arbos_version = u64_field("arbos_version")?;
    let multi_len = u64_field("multiGasConstraints.length")?;
    let single_len = u64_field("gasConstraints.length")?;
    if arbos_version != 61 || multi_len != 0 || single_len != 2 {
        return Err("parent metadata no longer selects the expected ArbOS-61 single branch".into());
    }

    let parent_number = u64::from_str_radix(
        doc["parent_number"]
            .as_str()
            .ok_or_else(|| "parent_number missing".to_string())?
            .trim_start_matches("0x"),
        16,
    )
    .map_err(|e| format!("invalid parent_number: {e}"))?;
    let parent = block_result(
        &doc["responses"],
        "eth_getBlockByNumber",
        &format!("0x{parent_number:x}"),
    )?;
    let child = block_result(
        &doc["responses"],
        "eth_getBlockByNumber",
        &format!("0x{:x}", parent_number + 1),
    )?;
    if parent["hash"] != parent_hash
        || child["hash"] != child_hash
        || child["parentHash"] != parent_hash
        || hex_u64(&parent["number"], "parent number")? != parent_number
        || hex_u64(&child["number"], "child number")? != parent_number + 1
    {
        return Err("parent/child header identity or adjacency mismatch".into());
    }
    let parent_timestamp = hex_u64(&parent["timestamp"], "parent timestamp")?;
    let child_timestamp = hex_u64(&child["timestamp"], "child timestamp")?;
    let time_passed = child_timestamp
        .checked_sub(parent_timestamp)
        .ok_or_else(|| "child timestamp precedes parent".to_string())?;

    let tx0 = child["transactions"][0]
        .as_object()
        .ok_or_else(|| "child transaction zero is missing or not decoded".to_string())?;
    if tx0["transactionIndex"] != "0x0"
        || tx0["hash"] != TRACE_TX
        || tx0["blockHash"] != child_hash
        || tx0["type"] != "0x6a"
        || tx0["chainId"] != "0x1237"
        || tx0["from"] != "0x00000000000000000000000000000000000a4b05"
        || tx0["to"] != "0x00000000000000000000000000000000000a4b05"
    {
        return Err("child tx0 chain/type/from/to/hash identity mismatch".into());
    }
    let input = alloy_primitives::hex::decode(
        tx0["input"]
            .as_str()
            .ok_or_else(|| "tx0 input missing".to_string())?
            .trim_start_matches("0x"),
    )
    .map_err(|e| format!("invalid tx0 input hex: {e}"))?;
    if input.len() != 132 || input[..4] != START_BLOCK_SELECTOR {
        return Err("tx0 input is not canonical startBlock selector plus four ABI words".into());
    }
    let encoded_l2_block = abi_u64(&input, 2, "l2BlockNumber")?;
    let encoded_time_passed = abi_u64(&input, 3, "timePassed")?;
    if encoded_l2_block != parent_number + 1 || encoded_time_passed != time_passed {
        return Err("startBlock ABI block/time fields disagree with verified header pair".into());
    }
    let trace_response = doc["responses"]
        .as_array()
        .and_then(|rs| {
            rs.iter().find(|r| {
                r["method"] == "debug_traceTransaction"
                    && r["params"][0] == TRACE_TX
                    && r["params"][1]["tracer"] == "prestateTracer"
                    && r["params"][1]["tracerConfig"]["diffMode"] == true
            })
        })
        .ok_or_else(|| "matching tx0 prestate diff trace missing".to_string())?;
    let trace = &trace_response["rpc"]["result"];
    let trace_pre_fee = hex_u256(
        &trace["pre"][OWNER]["storage"]
            ["0xe54de2a4cdacc0a0059d2b6e16348103df8c4aff409c31e40ec73d11926c8202"],
        "trace pre base fee",
    )?;
    let trace_post_fee = hex_u256(
        &trace["post"][OWNER]["storage"]
            ["0xe54de2a4cdacc0a0059d2b6e16348103df8c4aff409c31e40ec73d11926c8202"],
        "trace post base fee",
    )?;
    if trace_pre_fee != u256_field("base_fee_wei_before_step")? {
        return Err("trace pre base fee differs from parent proof".into());
    }
    let child_header_base_fee = hex_u256(&child["baseFeePerGas"], "child header base fee")?;
    if child_header_base_fee != trace_pre_fee {
        return Err("child header base fee context differs from tx0 trace pre base fee".into());
    }

    let constraints = (0..2)
        .map(|index| {
            Ok(SingleGasConstraint {
                target: u64_field(&format!("gasConstraints[{index}].target"))?,
                adjustment_window: u64_field(&format!("gasConstraints[{index}].adjustmentWindow"))?,
                backlog: u64_field(&format!("gasConstraints[{index}].backlog"))?,
            })
        })
        .collect::<Result<Vec<_>, String>>()?;
    let pricing_input = PricingInput {
        schema: "feed_arbos_pricing_input.v1".into(),
        arbos_version: Some(arbos_version),
        parent_state_anchor_hash: Some(parent_hash.parse::<B256>().map_err(|e| e.to_string())?),
        time_passed: Some(time_passed),
        minimum_base_fee_wei: Some(u256_field("minimum_base_fee_wei")?),
        multi_constraints_len: Some(multi_len),
        single_constraints_len: Some(single_len),
        single_constraints: Some(constraints),
        legacy_state: None,
    };
    let started = Instant::now();
    let prediction = evaluate_update(&pricing_input);
    let state_delta = single_constraint_state_delta(
        &pricing_input,
        Some(u256_field("base_fee_wei_before_step")?),
    );
    if state_delta.status != "COMPUTED_SINGLE_BRANCH_DIAGNOSTIC_DELTA" {
        return Err(format!(
            "pricing write-set blocked: {:?}",
            state_delta.blockers
        ));
    }
    let evaluate_elapsed_ns = started.elapsed().as_nanos();
    let predicted = prediction.updated_base_fee_wei.ok_or_else(|| {
        format!(
            "pure model blocked: {} {:?}",
            prediction.status, prediction.blockers
        )
    })?;
    let delta = if trace_post_fee >= predicted {
        trace_post_fee - predicted
    } else {
        predicted - trace_post_fee
    };
    let matches = predicted == trace_post_fee;
    Ok(json!({
        "schema": "feed_arbos_single_fee_posthoc_audit.v1",
        "evidence": {
            "path": "ops/t2/feed/T007-live-logs/pricing/actual-single-parent-to-child.json",
            "chain_id": CHAIN_ID,
            "parent_number": parent_number,
            "parent_hash": parent_hash,
            "child_number": parent_number + 1,
            "child_hash": child_hash,
            "parent_canonical_recheck": doc["canonical_parent_hash_same"],
            "mpt_proof_verified": false,
            "rpc_reported_values_only": true,
            "tx0_hash": TRACE_TX,
            "trace_tx_hash": trace_response["params"][0]
        },
        "inputs_from_parent_proof": {
            "arbos_version": arbos_version,
            "multi_constraints_len": multi_len,
            "single_constraints_len": single_len,
            "minimum_base_fee_wei": u256_field("minimum_base_fee_wei")?.to_string(),
            "base_fee_wei_before_step": u256_field("base_fee_wei_before_step")?.to_string(),
        "single_constraints": [
            {"target": pricing_input.single_constraints.as_ref().unwrap()[0].target,
             "adjustment_window": pricing_input.single_constraints.as_ref().unwrap()[0].adjustment_window,
             "backlog": pricing_input.single_constraints.as_ref().unwrap()[0].backlog},
            {"target": pricing_input.single_constraints.as_ref().unwrap()[1].target,
             "adjustment_window": pricing_input.single_constraints.as_ref().unwrap()[1].adjustment_window,
             "backlog": pricing_input.single_constraints.as_ref().unwrap()[1].backlog}
        ],
            "parent_timestamp": parent_timestamp,
            "child_timestamp": child_timestamp,
            "time_passed_seconds": time_passed,
            "start_block_encoded_time_passed": encoded_time_passed
        },
        "prediction": {
            "status": prediction.status,
            "model": prediction.model,
            "exponent_bips": prediction.exponent_bips,
            "predicted_base_fee_wei": predicted.to_string(),
            "predicted_single_constraint_backlogs": prediction.updated_single_constraint_backlogs,
            "trace_post_base_fee_wei": trace_post_fee.to_string(),
            "absolute_difference_wei": delta.to_string(),
            "exact_match": matches,
            "pure_evaluate_elapsed_ns_local_only": evaluate_elapsed_ns
        },
        "pricing_state_delta": state_delta,
        "sample": {"n": 1, "status": "DEGENERATE", "net_or_operational_claim": false},
        "limits": [
            "RPC eth_getProof response was not MPT-verified; values are reported RPC data.",
            "This is a posthoc arithmetic correctness check against a tx0 trace diff, not forward NET evidence.",
            "Only baseFeeWei was compared to the trace post-state; this does not qualify complete ArbOS execution."
        ]
    }))
}

fn main() -> Result<(), String> {
    let path = env::args().nth(1).unwrap_or_else(|| {
        "../mev-bot-artifacts/ops/t2/feed/T007-live-logs/pricing/actual-single-parent-to-child.json".into()
    });
    let data = fs::read_to_string(path).map_err(|e| e.to_string())?;
    let doc: Value = serde_json::from_str(&data).map_err(|e| e.to_string())?;
    let output = audit(&doc)?;
    println!(
        "{}",
        serde_json::to_string_pretty(&output).map_err(|e| e.to_string())?
    );
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn fixture() -> Value {
        serde_json::from_str(include_str!(
            "../../../../mev-bot-artifacts/ops/t2/feed/T007-live-logs/pricing/actual-single-parent-to-child.json"
        ))
        .unwrap()
    }

    #[test]
    fn actual_parent_proof_and_tx0_trace_reproduce_post_fee() {
        let output = audit(&fixture()).unwrap();
        assert_eq!(output["prediction"]["exact_match"], true);
        assert_eq!(output["prediction"]["absolute_difference_wei"], "0");
        assert_eq!(output["sample"]["status"], "DEGENERATE");
        assert_eq!(output["inputs_from_parent_proof"]["time_passed_seconds"], 0);
    }

    #[test]
    fn bad_chain_anchor_slot_metadata_and_trace_identity_are_rejected() {
        let mut d = fixture();
        d["template"]["chain_id"] = json!(42161);
        assert!(audit(&d).unwrap_err().contains("chain"));
        let mut d = fixture();
        d["responses"][2]["params"][2]["blockHash"] = json!(CHILD_HASH);
        assert!(audit(&d).unwrap_err().contains("anchor"));
        let mut d = fixture();
        d["template"]["slots"][9]["slot"] = json!("0x00");
        assert!(audit(&d).is_err());
        let mut d = fixture();
        d["responses"][2]["rpc"]["result"]["storageProof"][2]["value"] = json!("0x1");
        assert!(audit(&d).unwrap_err().contains("metadata"));
        let mut d = fixture();
        d["responses"][4]["rpc"]["result"]["transactions"][0]["hash"] = json!("0xdead");
        assert!(audit(&d).unwrap_err().contains("tx0"));
    }
}
