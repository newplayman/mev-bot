//! Strictly identified ArbOS startBlock system-step input and feed extraction.
//!
//! This module decodes evidence; it does not claim to execute ArbOS storage semantics.

use alloy_primitives::{Address, B256, U256};
use alloy_rlp::{Header, PayloadView};
use serde::{Deserialize, Serialize};
use serde_json::Value;

pub const INTERNAL_CHAIN_TYPE: u8 = 0x6a;
pub const START_BLOCK_SELECTOR: [u8; 4] = [0x6b, 0xf6, 0xa4, 0x2d];
pub const START_BLOCK_TARGET: &str = "0x00000000000000000000000000000000000a4b05";
pub const ARBOS_SENDER: &str = START_BLOCK_TARGET;

fn unsupported_start_block_dependencies() -> Vec<String> {
    vec![
        "ArbOS>=40 startBlock path may update EIP-2935 historyStorage with parent block hash".into(),
        "RecordNewL1Block L1-origin state transition is not applied".into(),
        "TryToReapOneRetryable is called twice; retryable state and possible refund/balance changes are not modeled".into(),
        "UpdatePricingModel state transition is not applied".into(),
        "UpgradeArbosVersionIfNecessary is not evaluated; node ArbOS version is unknown".into(),
    ]
}

#[derive(Clone, Debug, Deserialize, Serialize, PartialEq, Eq)]
#[serde(rename_all = "snake_case")]
pub enum Mode {
    FailClosed,
    DiagnosticContinue,
}

impl Default for Mode {
    fn default() -> Self {
        Self::FailClosed
    }
}

#[derive(Clone, Debug, Default, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Input {
    #[serde(default)]
    pub mode: Mode,
    #[serde(default)]
    pub steps: Vec<StepInput>,
}

#[derive(Clone, Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct StepInput {
    pub origin: Origin,
    /// Zero-based position among extracted feed items; absent only for a header-derived step.
    #[serde(default)]
    pub feed_ordinal: Option<usize>,
    pub parent_hash: B256,
    pub block_number: u64,
    pub chain_type: u8,
    pub target: Address,
    /// Hex calldata: selector plus exactly four ABI words.
    pub calldata: String,
    #[serde(default)]
    pub canonical_source: Option<CanonicalSource>,
    /// Reserved for a future verified transition implementation. Non-empty patches fail closed.
    #[serde(default)]
    pub state_patch: Vec<Value>,
}

#[derive(Clone, Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct CanonicalSource {
    pub header_number: u64,
    pub parent_hash: B256,
    pub timestamp: u64,
    #[serde(default)]
    pub header_hash: Option<B256>,
    /// Digest of the implementation that produced the canonical startBlock payload.
    pub implementation_sha256: B256,
}

#[derive(Clone, Debug, Deserialize, Serialize, PartialEq, Eq)]
#[serde(rename_all = "snake_case")]
pub enum Origin {
    #[serde(rename = "feed_internal_0x6a")]
    FeedInternal0x6a,
    #[serde(rename = "canonical_header_generated")]
    CanonicalHeaderGenerated,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum FeedItem {
    Signed(Vec<u8>),
    /// EIP-2718 type-0x6a transaction inside a feed kind=4 wrapper.
    InternalSystem(Vec<u8>),
}

#[derive(Clone, Debug, Serialize)]
pub struct StepOutput {
    pub feed_ordinal: Option<usize>,
    pub origin: Origin,
    pub chain_type: String,
    pub target: String,
    pub selector: String,
    pub argument_words: Vec<String>,
    pub order: String,
    pub state_patch_applied: bool,
    pub source_verified: bool,
    pub status: String,
    pub unsupported_dependencies: Vec<String>,
}

pub fn collect_items(
    raw: &[u8],
    depth: usize,
    out: &mut Vec<FeedItem>,
    unsupported: &mut usize,
) -> Result<(), String> {
    if raw.is_empty() {
        return Ok(());
    }
    if depth > 16 {
        return Err("ArbOS feed batch nesting exceeds 16".into());
    }
    match raw[0] {
        3 => {
            let body = &raw[1..];
            let mut offset = 0usize;
            while offset < body.len() {
                if body.len() - offset < 8 {
                    return Err("ArbOS batch segment length header truncated".into());
                }
                let len = u64::from_be_bytes(body[offset..offset + 8].try_into().unwrap()) as usize;
                offset += 8;
                if len > body.len() - offset {
                    return Err("ArbOS batch segment exceeds container".into());
                }
                collect_items(&body[offset..offset + len], depth + 1, out, unsupported)?;
                offset += len;
            }
            Ok(())
        }
        4 => {
            let tx = &raw[1..];
            if tx.first() == Some(&INTERNAL_CHAIN_TYPE) {
                out.push(FeedItem::InternalSystem(tx.to_vec()));
                Ok(())
            } else if tx.is_empty() {
                Err("feed kind=4 has empty transaction payload".into())
            } else {
                out.push(FeedItem::Signed(tx.to_vec()));
                Ok(())
            }
        }
        INTERNAL_CHAIN_TYPE => Err("feed L2 subtype 0x6a is opaque and is not an EIP-2718 chain typed transaction; refusing to reinterpret it".into()),
        _ => Err(format!("unsupported L2 feed item kind 0x{:02x}; refusing silent skip", raw[0]))
    }
}

/// Decode the official geth `ArbitrumInternalTx`: EIP-2718 type byte 0x6a,
/// followed by RLP [chainId, Data]. `to` and sender are signer-derived ArbOS
/// address 0xa4b05; they are not fields in this wire payload.
fn decode_payload(raw: &[u8]) -> Result<(U256, Vec<u8>), String> {
    if raw.first() != Some(&INTERNAL_CHAIN_TYPE) {
        return Err("internal chain transaction must start with EIP-2718 type 0x6a".into());
    }
    let mut input = &raw[1..];
    let fields = match Header::decode_raw(&mut input)
        .map_err(|e| format!("invalid internal tx RLP: {e}"))?
    {
        PayloadView::List(fields) => fields,
        PayloadView::String(_) => {
            return Err("ArbitrumInternalTx RLP payload must be a list".into())
        }
    };
    if !input.is_empty() {
        return Err("trailing bytes after ArbitrumInternalTx RLP".into());
    }
    if fields.len() != 2 {
        return Err(format!(
            "ArbitrumInternalTx RLP has {} fields; expected [chainId, Data]",
            fields.len()
        ));
    }
    let mut chain_buf = fields[0];
    let chain_bytes = Header::decode_bytes(&mut chain_buf, false)
        .map_err(|e| format!("invalid chainId RLP: {e}"))?;
    if !chain_buf.is_empty() || chain_bytes.len() > 32 {
        return Err("chainId RLP is noncanonical or exceeds U256".into());
    }
    if chain_bytes.first() == Some(&0) {
        return Err("chainId RLP integer has leading zero".into());
    }
    let chain_id = U256::from_be_slice(chain_bytes);
    let mut data_buf = fields[1];
    let data = Header::decode_bytes(&mut data_buf, false)
        .map_err(|e| format!("invalid Data RLP: {e}"))?
        .to_vec();
    if !data_buf.is_empty() {
        return Err("trailing bytes in Data RLP field".into());
    }
    Ok((chain_id, data))
}

fn decode_start_block_data(data: &[u8]) -> Result<Vec<String>, String> {
    if data.len() != 4 + 4 * 32 {
        return Err(format!(
            "startBlock Data has {} bytes; expected selector + four ABI words",
            data.len()
        ));
    }
    if data[..4] != START_BLOCK_SELECTOR {
        return Err("startBlock selector mismatch (expected 0x6bf6a42d)".into());
    }
    let words: Vec<String> = data[4..]
        .chunks_exact(32)
        .map(|w| format!("0x{}", alloy_primitives::hex::encode(w)))
        .collect();
    for (index, name) in [
        (1usize, "l1BlockNumber"),
        (2, "l2BlockNumber"),
        (3, "timePassed"),
    ] {
        if data[4 + index * 32..4 + index * 32 + 24]
            .iter()
            .any(|b| *b != 0)
        {
            return Err(format!(
                "startBlock {name} uint64 ABI word has nonzero high 24 bytes"
            ));
        }
    }
    Ok(words)
}

fn validate_start_block_values(
    data: &[u8],
    l1_base_fee: U256,
    l1_block: u64,
    l2_block: u64,
    time_passed: Option<u64>,
) -> Result<(), String> {
    let word = |n: usize| U256::from_be_slice(&data[4 + n * 32..4 + (n + 1) * 32]);
    if word(0) != l1_base_fee {
        return Err("startBlock l1BaseFee does not match supplied L1 context".into());
    }
    if word(1) != U256::from(l1_block) {
        return Err("startBlock l1BlockNumber does not match supplied L1 context".into());
    }
    if word(2) != U256::from(l2_block) {
        return Err("startBlock l2BlockNumber does not match current header".into());
    }
    let expected = time_passed
        .ok_or("parent header timestamp missing; cannot validate startBlock timePassed")?;
    if word(3) != U256::from(expected) {
        return Err(
            "startBlock timePassed does not match current minus parent header timestamp".into(),
        );
    }
    Ok(())
}

pub fn validate_step(
    step: &StepInput,
    raw_item: Option<&[u8]>,
    expected_parent: B256,
    expected_block: u64,
    expected_timestamp: u64,
    expected_header_hash: Option<B256>,
    expected_chain_id: u64,
    expected_l1_base_fee: U256,
    expected_l1_block_number: u64,
    expected_time_passed: Option<u64>,
    ordinal: Option<usize>,
) -> Result<StepOutput, String> {
    if step.parent_hash != expected_parent {
        return Err("system step parent_hash does not match current block parent anchor".into());
    }
    if step.block_number != expected_block {
        return Err("system step block_number does not match feed/header sequence".into());
    }
    if step.chain_type != INTERNAL_CHAIN_TYPE {
        return Err(format!(
            "system step chain_type must be 0x6a, got 0x{:02x}",
            step.chain_type
        ));
    }
    if step.target.to_string().to_lowercase() != START_BLOCK_TARGET {
        return Err("system step target must be ArbOS startBlock address 0xa4b05".into());
    }
    if !step.state_patch.is_empty() {
        return Err("caller-supplied state_patch is unsupported and cannot be trusted".into());
    }
    let calldata = alloy_primitives::hex::decode(
        step.calldata
            .strip_prefix("0x")
            .ok_or("calldata must have 0x prefix")?,
    )
    .map_err(|e| format!("invalid startBlock calldata: {e}"))?;
    if calldata.len() != 4 + 4 * 32 {
        return Err(format!(
            "startBlock calldata has {} bytes, expected selector + 4 ABI words",
            calldata.len()
        ));
    }
    if calldata[..4] != START_BLOCK_SELECTOR {
        return Err("startBlock selector mismatch (expected 0x6bf6a42d)".into());
    }
    if let Origin::FeedInternal0x6a = &step.origin {
        if step.canonical_source.is_some() {
            return Err("feed_internal_0x6a must not carry canonical_source evidence".into());
        }
        if step.feed_ordinal != ordinal {
            return Err(
                "feed_internal_0x6a feed_ordinal does not identify this payload position".into(),
            );
        }
        let raw = raw_item.ok_or("feed_internal_0x6a step has no matching feed payload")?;
        let (chain_id, data) = decode_payload(raw)?;
        if data != calldata {
            return Err("declared system step calldata does not byte-match RLP Data field".into());
        }
        let words = decode_start_block_data(&data)?;
        validate_start_block_values(
            &data,
            expected_l1_base_fee,
            expected_l1_block_number,
            expected_block,
            expected_time_passed,
        )?;
        if step.target.to_string().to_lowercase() != START_BLOCK_TARGET {
            return Err("derived ArbitrumInternalTx.to() must be ArbOS address 0xa4b05".into());
        }
        if chain_id != U256::from(expected_chain_id) {
            return Err(format!("ArbitrumInternalTx chainId {chain_id} does not match environment chainId {expected_chain_id}"));
        }
        Ok(StepOutput {
            feed_ordinal: step.feed_ordinal,
            origin: step.origin.clone(),
            chain_type: "0x6a".into(),
            target: format!("{:#x}", step.target),
            selector: "0x6bf6a42d".into(),
            argument_words: words,
            order: "at feed item ordinal; state transition not applied".into(),
            state_patch_applied: false,
            source_verified: false,
            status: "TYPED_RLP_IDENTITY_AND_ABI_DECODED_DIAGNOSTIC_ONLY".into(),
            unsupported_dependencies: unsupported_start_block_dependencies(),
        })
    } else {
        if step.feed_ordinal.is_some() {
            return Err("canonical_header_generated step must not claim a feed ordinal".into());
        }
        let source=step.canonical_source.as_ref().ok_or("canonical_header_generated requires header identity and implementation_sha256 evidence")?;
        if source.header_number != expected_block || source.parent_hash != expected_parent {
            return Err(
                "canonical source header number/parent hash does not match the current header"
                    .into(),
            );
        }
        if source.timestamp != expected_timestamp {
            return Err("canonical source timestamp does not match current header".into());
        }
        if source.implementation_sha256 == B256::ZERO {
            return Err("canonical source implementation_sha256 must be nonzero".into());
        }
        if let (Some(claimed), Some(current)) = (source.header_hash, expected_header_hash) {
            if claimed != current {
                return Err("canonical source header_hash does not match current header".into());
            }
        }
        let words = decode_start_block_data(&calldata)?;
        validate_start_block_values(
            &calldata,
            expected_l1_base_fee,
            expected_l1_block_number,
            expected_block,
            expected_time_passed,
        )?;
        let mut dependencies = unsupported_start_block_dependencies();
        dependencies.push("header-derived step provenance is caller-supplied, not verified by an ArbOS implementation".into());
        Ok(StepOutput {feed_ordinal:None,origin:step.origin.clone(),chain_type:"0x6a".into(),target:format!("{:#x}",step.target),selector:"0x6bf6a42d".into(),argument_words:words,order:"canonical system step before signed feed prefix (caller input; not independently verified)".into(),state_patch_applied:false,source_verified:false,status:"HEADER_STEP_INPUT_DECODED_DIAGNOSTIC_ONLY".into(),unsupported_dependencies:dependencies})
    }
}

#[cfg(test)]
mod posthoc_codec_tests {
    use super::*;
    use alloy_primitives::keccak256;
    use serde_json::Value;

    fn rlp_bytes(bytes: &[u8]) -> Vec<u8> {
        if bytes.len() == 1 && bytes[0] < 0x80 {
            return bytes.to_vec();
        }
        let mut out = Vec::new();
        if bytes.len() < 56 {
            out.push(0x80 + bytes.len() as u8);
        } else {
            let n = bytes.len() as u32;
            let b = n.to_be_bytes();
            let i = b.iter().position(|x| *x != 0).unwrap();
            out.push(0xb7 + (4 - i) as u8);
            out.extend_from_slice(&b[i..]);
        }
        out.extend_from_slice(bytes);
        out
    }
    fn rlp_list(items: &[Vec<u8>]) -> Vec<u8> {
        let payload: Vec<u8> = items.iter().flat_map(|x| x.clone()).collect();
        let mut out = Vec::new();
        if payload.len() < 56 {
            out.push(0xc0 + payload.len() as u8);
        } else {
            let n = payload.len() as u32;
            let b = n.to_be_bytes();
            let i = b.iter().position(|x| *x != 0).unwrap();
            out.push(0xf7 + (4 - i) as u8);
            out.extend_from_slice(&b[i..]);
        }
        out.extend(payload);
        out
    }

    #[test]
    fn local_rpc_fullblock_typed_transaction_hash_round_trip_only() {
        let v: Value = serde_json::from_str(include_str!(
            "../fixtures/arbos_typed_internal_posthoc.json"
        ))
        .unwrap();
        let chain = U256::from(v["chain_id"].as_u64().unwrap());
        let data =
            alloy_primitives::hex::decode(v["data"].as_str().unwrap().strip_prefix("0x").unwrap())
                .unwrap();
        let chain_be = chain.to_be_bytes::<32>();
        let first = chain_be.iter().position(|b| *b != 0).unwrap();
        let mut raw = vec![INTERNAL_CHAIN_TYPE];
        raw.extend(rlp_list(&[rlp_bytes(&chain_be[first..]), rlp_bytes(&data)]));
        assert_eq!(keccak256(&raw).to_string(), v["tx_hash"].as_str().unwrap());
        let (decoded_chain, decoded_data) = decode_payload(&raw).unwrap();
        assert_eq!(decoded_chain, chain);
        assert_eq!(decoded_data, data);
        assert_eq!(v["from"].as_str().unwrap(), START_BLOCK_TARGET);
        assert_eq!(v["to"].as_str().unwrap(), START_BLOCK_TARGET);
        assert_eq!(v["selector"], "0x6bf6a42d");
        assert_eq!(
            v["l2_block_number"].as_u64().unwrap(),
            v["block_number"].as_u64().unwrap()
        );
        let elapsed = v["timestamp"].as_u64().unwrap() - v["parent_timestamp"].as_u64().unwrap();
        assert_eq!(v["time_passed"].as_u64().unwrap(), elapsed);
        validate_start_block_values(
            &data,
            U256::from(v["l1_base_fee"].as_u64().unwrap()),
            v["l1_block_number"].as_u64().unwrap(),
            v["block_number"].as_u64().unwrap(),
            Some(elapsed),
        )
        .unwrap();
        // This fixture reconstructs canonical bytes from RPC fields after the block; it is not an execution proof.
    }
}
