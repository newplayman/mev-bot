//! Strictly identified ArbOS startBlock input, source-bounded diagnostics, and feed extraction.
//!
//! The isolated history diagnostic remains partial. The full supported-prefix
//! overlay is composed in `start_block_overlay` and only accepts the reviewed
//! ArbOS 61 restricted branch; it is not a claim of ordinary Nitro execution.

use alloy_primitives::{keccak256, Address, B256, U256};
use alloy_rlp::{Header, PayloadView};
use serde::{Deserialize, Serialize};
use serde_json::Value;

pub const INTERNAL_CHAIN_TYPE: u8 = 0x6a;
pub const TARGET_CHAIN_ID: u64 = 4663;
pub const START_BLOCK_SELECTOR: [u8; 4] = [0x6b, 0xf6, 0xa4, 0x2d];
pub const START_BLOCK_TARGET: &str = "0x00000000000000000000000000000000000a4b05";
pub const ARBOS_SENDER: &str = START_BLOCK_TARGET;
pub const NITRO_V3_12_1: &str = "v3.12.1";
pub const NITRO_V3_12_1_INTERNAL_TX_SHA256: &str =
    "c48800495c1d4fa564c10948ea753b66be9ef47baf2c592064eb2ae01b96110a";
pub const NITRO_V3_12_1_ARBOSSTATE_SHA256: &str =
    "d784755e8b24c799e374206f613f606f7a184d60df4040885ec2175dfd706faf";
pub const NITRO_V3_12_1_STORAGE_SHA256: &str =
    "215365ed7a172c6d5057d4affe8c76f48515452b4e81c96aa80036e1a9865b85";
pub const NITRO_V3_12_1_L2PRICING_SHA256: &str =
    "3b59b6f6d5b2ada784819f0cc5b765c8d2cd805d73e0aeb0d571969a97cb1c12";
pub const GETH_HISTORY_PARAMS_SHA256: &str =
    "f5ec4a8345962f208613329a38ce4b0c9bcf4d0b94c2ec25954a78c513165f80";
pub const ARBOS_STATE_ACCOUNT: &str = "0xa4b05fffffffffffffffffffffffffffffffffff";
pub const HISTORY_STORAGE_ACCOUNT: &str = "0x0000f90827f1c53a10cb7a02335b175320002935";
pub const HISTORY_STORAGE_RING_SIZE: u64 = 0x5ffd0;
pub const HISTORY_STORAGE_CODE_HASH: &str =
    "0xceef1f6ad6c0cb7eb8fb15678abf11da3ce0d3a7c7106aa900c5930e556a43ff";
pub const TARGET_NITRO_CLIENT_VERSION: &str =
    "nitro/v3.12.1+70fa99a-20260929T140226Z/linux-amd64/go1.25.12";
pub const TARGET_ARBOS_VERSION: u64 = 61;

/// Nitro flat storage slot for a key in subspace `id` at numeric offset.
/// This follows storage.Storage.mapAddress and the one-byte subspace IDs.
pub fn arbos_storage_slot(subspace_id: u8, offset: u64) -> B256 {
    let key = B256::from(U256::from(offset));
    let mapped_prefix = if subspace_id == 0 {
        keccak256(&key.as_slice()[..31])
    } else {
        let child = keccak256([subspace_id]);
        let mut input = [0u8; 63];
        input[..32].copy_from_slice(child.as_slice());
        input[32..].copy_from_slice(&key.as_slice()[..31]);
        keccak256(input)
    };
    let mut slot = [0u8; 32];
    slot[..31].copy_from_slice(&mapped_prefix.as_slice()[..31]);
    slot[31] = key.as_slice()[31];
    B256::from(slot)
}

/// EIP-2935 Arbitrum history contract stores the previous block hash at
/// parentNumber modulo 0x5ffd0, as encoded by geth HistoryStorageCodeArbitrum.
pub fn history_storage_slot(parent_number: u64) -> B256 {
    B256::from(U256::from(parent_number % HISTORY_STORAGE_RING_SIZE))
}

#[derive(Clone, Debug, Deserialize, Serialize, PartialEq, Eq)]
#[serde(rename_all = "snake_case")]
pub enum HistoryEvidenceOrigin {
    CanonicalParentStateRead,
    PosthocTraceFixture,
}

#[derive(Clone, Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct HistoryOnlyInput {
    pub client_version: String,
    pub nitro_internal_tx_sha256: B256,
    pub geth_protocol_params_sha256: B256,
    pub arbos_version: u64,
    pub block_number: u64,
    pub block_parent_hash: B256,
    pub parent_state_anchor_number: u64,
    pub parent_state_anchor_hash: B256,
    pub history_storage_owner: Address,
    pub history_storage_code_hash: B256,
    pub history_slot: B256,
    pub history_pre_value: B256,
    pub evidence_origin: HistoryEvidenceOrigin,
}

#[derive(Clone, Debug, Serialize, PartialEq, Eq)]
pub struct HistoryOnlyOutput {
    pub status: String,
    pub history_component_applied: bool,
    pub full_arbos_transition_applied: bool,
    pub canonical_state_committed: bool,
    pub qualified: bool,
    pub owner: Address,
    pub slot: B256,
    pub before: B256,
    pub after: B256,
    pub blockers: Vec<String>,
}

/// Apply only the source-bounded EIP-2935 history write to a throwaway
/// diagnostic overlay. This is not the ArbOS startBlock transition and the
/// returned overlay must never be installed as confirmed/canonical state.
pub fn apply_history_only_diagnostic(
    input: &HistoryOnlyInput,
    parent_storage: &std::collections::HashMap<(Address, B256), B256>,
) -> Result<
    (
        std::collections::HashMap<(Address, B256), B256>,
        HistoryOnlyOutput,
    ),
    String,
> {
    if input.evidence_origin != HistoryEvidenceOrigin::CanonicalParentStateRead {
        return Err("posthoc trace evidence cannot be used as forward parent-state input".into());
    }
    if input.client_version != TARGET_NITRO_CLIENT_VERSION
        || input.nitro_internal_tx_sha256
            != B256::from_slice(
                &alloy_primitives::hex::decode(NITRO_V3_12_1_INTERNAL_TX_SHA256).unwrap(),
            )
        || input.geth_protocol_params_sha256
            != B256::from_slice(&alloy_primitives::hex::decode(GETH_HISTORY_PARAMS_SHA256).unwrap())
        || input.arbos_version != TARGET_ARBOS_VERSION
    {
        return Err(
            "source/runtime context does not match the reviewed Nitro v3.12.1 ArbOS 61 profile"
                .into(),
        );
    }
    if input.block_number == 0
        || input.parent_state_anchor_number != input.block_number - 1
        || input.parent_state_anchor_hash != input.block_parent_hash
    {
        return Err("parent-state evidence anchor does not match the current block parent".into());
    }
    let owner = Address::from_slice(
        &alloy_primitives::hex::decode(HISTORY_STORAGE_ACCOUNT.trim_start_matches("0x")).unwrap(),
    );
    let expected_code_hash = B256::from_slice(
        &alloy_primitives::hex::decode(HISTORY_STORAGE_CODE_HASH.trim_start_matches("0x")).unwrap(),
    );
    if input.history_storage_owner != owner || input.history_storage_code_hash != expected_code_hash
    {
        return Err("history storage owner or deployed bytecode hash does not match the target Arbitrum EIP-2935 contract".into());
    }
    let expected_slot = history_storage_slot(input.parent_state_anchor_number);
    if input.history_slot != expected_slot {
        return Err("history storage slot does not match parentNumber modulo 0x5ffd0".into());
    }
    let key = (owner, expected_slot);
    let observed = parent_storage
        .get(&key)
        .ok_or("parent-state history slot is missing")?;
    if *observed != input.history_pre_value {
        return Err(
            "provided parent-state slot value does not match the anchored parent overlay".into(),
        );
    }
    let mut diagnostic_overlay = parent_storage.clone();
    diagnostic_overlay.insert(key, input.block_parent_hash);
    Ok((
        diagnostic_overlay,
        HistoryOnlyOutput {
            status: "PARTIAL_HISTORY_COMPONENT_DIAGNOSTIC_ONLY".into(),
            history_component_applied: true,
            full_arbos_transition_applied: false,
            canonical_state_committed: false,
            qualified: false,
            owner,
            slot: expected_slot,
            before: *observed,
            after: input.block_parent_hash,
            blockers: vec![
                "RecordNewL1Block branch and L1 blockhash ring are not applied".into(),
                "two retryable reap calls and possible ticket/refund/account effects are not applied".into(),
                "L2 pricing transition and dynamic constraint reads are not applied".into(),
                "ArbOS upgrade schedule/state transition is not applied".into(),
                "runtime/read evidence is caller-supplied to this isolated diagnostic API; no canonical commit or qualification is possible".into(),
            ],
        },
    ))
}

#[derive(Clone, Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct PosthocHistoryObservation {
    pub block_number: u64,
    pub parent_number: u64,
    pub parent_hash: B256,
    pub slot: B256,
    pub before: B256,
    pub after: B256,
}

/// Validate a posthoc trace observation without using it as a transition input.
pub fn validate_posthoc_history_observation(obs: &PosthocHistoryObservation) -> Result<(), String> {
    if obs.block_number == 0 || obs.parent_number + 1 != obs.block_number {
        return Err("posthoc observation block/parent height mismatch".into());
    }
    if obs.slot != history_storage_slot(obs.parent_number) {
        return Err(
            "posthoc observation slot does not match the target history ring formula".into(),
        );
    }
    if obs.after != obs.parent_hash {
        return Err("posthoc history value is not the observed parent hash".into());
    }
    Ok(())
}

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
    /// Explicit partial model binding. Caller claims are checked against a local source allowlist,
    /// but do not bind the actual node implementation or ArbOS state.
    #[serde(default)]
    pub transition_binding: Option<TransitionBinding>,
}

#[derive(Clone, Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct TransitionBinding {
    pub nitro_version: String,
    pub internal_tx_source_sha256: B256,
    #[serde(default)]
    pub arbos_version: Option<u64>,
    #[serde(default)]
    pub old_l1_block_number: Option<u64>,
}

#[derive(Clone, Debug, Serialize, PartialEq, Eq)]
pub struct ReadSetRequest {
    pub domain: String,
    pub field: String,
    pub anchor: String,
    pub locator_known: bool,
    pub purpose: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub physical_owner: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub physical_slot: Option<B256>,
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub source_refs: Vec<String>,
    pub completeness: String,
}

#[derive(Clone, Debug, Serialize, PartialEq, Eq)]
pub struct TransitionPlan {
    pub model: String,
    pub block_number: u64,
    pub parent_hash: B256,
    pub source_lock_matches_allowlist: bool,
    pub node_version_bound: bool,
    pub arbos_version: Option<u64>,
    pub effective_time_passed: Option<u64>,
    pub effective_l1_block_number: Option<u64>,
    pub eip2935_parent_hash_intent: Option<bool>,
    pub record_new_l1_block_intent: Option<bool>,
    pub ordered_calls: Vec<String>,
    pub required_reads: Vec<ReadSetRequest>,
    pub potential_writes: Vec<String>,
    pub blockers: Vec<String>,
    pub unsupported_dependencies: Vec<String>,
    pub applied: bool,
    pub qualified: bool,
    pub status: String,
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

/// Build Nitro v3.12.1's canonical header-generated startBlock payload from
/// causal L1/L2 context. The source digest is the pinned `InternalTxStartBlock`
/// implementation file hash; this constructs calldata only and does not prove
/// that a running node used that binary.
pub fn canonical_header_startblock_step(
    parent_number: u64,
    parent_hash: B256,
    parent_timestamp: u64,
    child_number: u64,
    child_hash: Option<B256>,
    child_timestamp: u64,
    chain_id: u64,
    l1_base_fee: U256,
    l1_block_number: u64,
) -> Result<StepInput, String> {
    if chain_id != TARGET_CHAIN_ID {
        return Err(format!(
            "canonical startBlock source profile requires chainId {TARGET_CHAIN_ID}"
        ));
    }
    if parent_hash == B256::ZERO
        || child_hash == Some(B256::ZERO)
        || parent_number.checked_add(1) != Some(child_number)
        || child_timestamp < parent_timestamp
    {
        return Err(
            "canonical startBlock requires direct child headers and monotone timestamps".into(),
        );
    }
    let time_passed = child_timestamp - parent_timestamp;
    let mut calldata = START_BLOCK_SELECTOR.to_vec();
    for word in [
        l1_base_fee.to_be_bytes::<32>(),
        U256::from(l1_block_number).to_be_bytes::<32>(),
        U256::from(child_number).to_be_bytes::<32>(),
        U256::from(time_passed).to_be_bytes::<32>(),
    ] {
        calldata.extend_from_slice(&word);
    }
    let implementation_sha256 = B256::from_slice(
        &alloy_primitives::hex::decode(NITRO_V3_12_1_INTERNAL_TX_SHA256)
            .expect("source SHA is valid hex"),
    );
    Ok(StepInput {
        origin: Origin::CanonicalHeaderGenerated,
        feed_ordinal: None,
        parent_hash,
        block_number: child_number,
        chain_type: INTERNAL_CHAIN_TYPE,
        target: START_BLOCK_TARGET.parse().expect("static ArbOS target"),
        calldata: format!("0x{}", alloy_primitives::hex::encode(calldata)),
        canonical_source: Some(CanonicalSource {
            header_number: child_number,
            parent_hash,
            timestamp: child_timestamp,
            header_hash: child_hash,
            implementation_sha256,
        }),
        state_patch: Vec::new(),
    })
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
    pub transition_plan: Option<TransitionPlan>,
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

fn plan_start_block(
    data: &[u8],
    binding: Option<&TransitionBinding>,
    block_number: u64,
    parent_hash: B256,
) -> Result<Option<TransitionPlan>, String> {
    let Some(binding) = binding else {
        return Ok(None);
    };
    let (expected_sha, source_refs) = match binding.nitro_version.as_str() {
        NITRO_V3_12_1 => (
            NITRO_V3_12_1_INTERNAL_TX_SHA256,
            vec![
                "Nitro 70fa99a6e711f09eedd96a907290c3df0f3bcf7d arbos/internal_tx.go".to_string(),
                "geth 5eee8f546e7602b7deeef7909f291bbebc77e233".to_string(),
            ],
        ),
        _ => return Err(format!("unsupported Nitro source version {}; exact physical read-set mapping currently supports {} only", binding.nitro_version, NITRO_V3_12_1)),
    };
    let expected_digest = B256::from_slice(&alloy_primitives::hex::decode(expected_sha).unwrap());
    if binding.internal_tx_source_sha256 != expected_digest {
        return Err(
            "internal_tx source digest does not match the selected pinned Nitro artifact".into(),
        );
    }
    let version = binding.arbos_version;
    let raw_l1 = read_u64(data, 1)?;
    let raw_l2 = read_u64(data, 2)?;
    let raw_time = read_u64(data, 3)?;
    let effective_time = version.map(|v| if v < 3 { raw_l2 } else { raw_time });
    let effective_l1 = match version {
        Some(v) if v < 8 => Some(
            raw_l1
                .checked_add(1)
                .ok_or("legacy ArbOS l1BlockNumber adjustment overflow")?,
        ),
        Some(_) => Some(raw_l1),
        None => None,
    };
    let eip2935 = version.map(|v| v >= 40);
    let record_new_l1 = match (effective_l1, binding.old_l1_block_number) {
        (Some(new), Some(old)) => Some(new > old),
        _ => None,
    };
    let ordered_calls = vec![
        "ProcessParentBlockHash when ArbOSVersion>=40".into(),
        "RecordNewL1Block when effectiveL1BlockNumber>oldL1BlockNumber".into(),
        "TryToReapOneRetryable(currentTime) call 1".into(),
        "TryToReapOneRetryable(currentTime) call 2".into(),
        "UpdatePricingModel(effectiveTimePassed)".into(),
        "UpgradeArbosVersionIfNecessary(currentTime, StateDB, ChainConfig)".into(),
    ];
    let mut blockers = Vec::new();
    if version.is_none() || binding.old_l1_block_number.is_none() {
        blockers.push("ArbOS version and/or pre-step L1 block number are not chain-anchored; branch decisions remain UNKNOWN".into());
    }
    blockers.extend([
        "Node Nitro and ArbOS version are not proven by this local input".into(),
        "ArbOS storage key/layout bindings for retryables, pricing, and upgrade state are unknown".into(),
        "No forward-time read set or complete state transition is implemented for the required routines".into(),
        "No posthoc trace or receipt may substitute for canonical parent state".into(),
    ]);
    let mut potential_writes = vec![
        "retryable state and possible ticket redemption/refund/account balance".into(),
        "L2 pricing state".into(),
        "ArbOS version/upgrade state".into(),
    ];
    if eip2935 == Some(true) {
        potential_writes.push("EIP-2935 history storage at parent-block-derived slot".into());
    }
    if record_new_l1 == Some(true) {
        potential_writes.push("ArbOS L1 block hash storage at effectiveL1BlockNumber-1".into());
    }
    let known = |domain: &str,
                 field: &str,
                 anchor: &str,
                 purpose: &str,
                 owner: &str,
                 slot: B256,
                 refs: Vec<String>| ReadSetRequest {
        domain: domain.into(),
        field: field.into(),
        anchor: anchor.into(),
        locator_known: true,
        purpose: purpose.into(),
        physical_owner: Some(owner.into()),
        physical_slot: Some(slot),
        source_refs: refs,
        completeness: "exact_slot_locator; value must be fetched at parent anchor".into(),
    };
    let unknown = |domain: &str, field: &str, anchor: &str, purpose: &str| ReadSetRequest {
        domain: domain.into(),
        field: field.into(),
        anchor: anchor.into(),
        locator_known: false,
        purpose: purpose.into(),
        physical_owner: None,
        physical_slot: None,
        source_refs: source_refs.clone(),
        completeness: "logical dependency known; physical/dynamic read set incomplete".into(),
    };
    let l2_slot = |offset| arbos_storage_slot(1, offset);
    let mut required_reads = vec![
        ReadSetRequest {
            domain: "arbos_global".into(),
            field: "arbos_version".into(),
            anchor: "parent_state".into(),
            purpose: "select version-specific startBlock branch".into(),
            locator_known: true,
            physical_owner: Some(ARBOS_STATE_ACCOUNT.into()),
            physical_slot: Some(arbos_storage_slot(0, 0)),
            source_refs: vec!["Nitro v3.12.1 arbos/arbosState/arbosstate.go versionOffset=0".into(), format!("arbosstate SHA256 {NITRO_V3_12_1_ARBOSSTATE_SHA256}"), format!("storage mapping SHA256 {NITRO_V3_12_1_STORAGE_SHA256}")],
            completeness: "exact_slot_locator; value must be fetched at parent anchor".into(),
        },
        known("arbos_blockhashes", "l1_block_number", "parent_state", "decide whether RecordNewL1Block runs", ARBOS_STATE_ACCOUNT, arbos_storage_slot(6, 0), vec!["Nitro v3.12.1 arbos/arbosState/arbosstate.go blockhashesSubspace=0x06".into(), format!("storage mapping SHA256 {NITRO_V3_12_1_STORAGE_SHA256}")]),
        known("l2_pricing", "per_block_gas_limit", "parent_state", "UpdatePricingModel and block pricing configuration dependency", ARBOS_STATE_ACCOUNT, l2_slot(1), vec!["Nitro v3.12.1 arbos/l2pricing/l2pricing.go perBlockGasLimitOffset=1".into(), format!("l2pricing SHA256 {NITRO_V3_12_1_L2PRICING_SHA256}")]),
        known("l2_pricing", "base_fee_wei", "parent_state", "UpdatePricingModel input and observed baseFee state", ARBOS_STATE_ACCOUNT, l2_slot(2), vec!["Nitro v3.12.1 arbos/arbosState/arbosstate.go l2PricingSubspace=0x01".into(), "Nitro v3.12.1 arbos/l2pricing/l2pricing.go baseFeeWeiOffset=2".into(), format!("l2pricing SHA256 {NITRO_V3_12_1_L2PRICING_SHA256}"), format!("storage mapping SHA256 {NITRO_V3_12_1_STORAGE_SHA256}")]),
        known("l2_pricing", "gas_backlog", "parent_state", "UpdatePricingModel legacy-model dependency", ARBOS_STATE_ACCOUNT, l2_slot(4), vec!["Nitro v3.12.1 arbos/l2pricing/l2pricing.go gasBacklogOffset=4".into(), format!("l2pricing SHA256 {NITRO_V3_12_1_L2PRICING_SHA256}")]),
        known("l2_pricing", "pricing_inertia", "parent_state", "UpdatePricingModel legacy-model dependency", ARBOS_STATE_ACCOUNT, l2_slot(5), vec!["Nitro v3.12.1 arbos/l2pricing/l2pricing.go pricingInertiaOffset=5".into(), format!("l2pricing SHA256 {NITRO_V3_12_1_L2PRICING_SHA256}")]),
        known("l2_pricing", "speed_limit_per_second", "parent_state", "UpdatePricingModel legacy-model dependency", ARBOS_STATE_ACCOUNT, l2_slot(0), vec!["Nitro v3.12.1 arbos/l2pricing/l2pricing.go speedLimitPerSecondOffset=0".into(), format!("l2pricing SHA256 {NITRO_V3_12_1_L2PRICING_SHA256}")]),
        known("l2_pricing", "min_base_fee_wei", "parent_state", "UpdatePricingModel floor dependency", ARBOS_STATE_ACCOUNT, l2_slot(3), vec!["Nitro v3.12.1 arbos/l2pricing/l2pricing.go minBaseFeeWeiOffset=3".into(), format!("l2pricing SHA256 {NITRO_V3_12_1_L2PRICING_SHA256}")]),
        known("l2_pricing", "per_tx_gas_limit", "parent_state", "UpdatePricingModel and block pricing configuration dependency", ARBOS_STATE_ACCOUNT, l2_slot(7), vec!["Nitro v3.12.1 arbos/l2pricing/l2pricing.go perTxGasLimitOffset=7".into(), format!("l2pricing SHA256 {NITRO_V3_12_1_L2PRICING_SHA256}")]),
        ReadSetRequest {
            domain: "evm_context".into(),
            field: "parent_block_hash".into(),
            anchor: "canonical_parent_header".into(),
            locator_known: true,
            purpose: "EIP-2935 and L1 block-hash record input".into(),
            physical_owner: None,
            physical_slot: None,
            source_refs: vec![format!("Nitro internal_tx SHA256 {NITRO_V3_12_1_INTERNAL_TX_SHA256}")],
            completeness: "header input, not a storage slot".into(),
        },
        unknown("retryables", "expiry_queue_and_ticket_accounts", "parent_state", "two ordered TryToReapOneRetryable calls; queue indexes, expiry candidates, ticket storage, and possible refund accounts are dynamic"),
        unknown("l2_pricing", "constraints_and_multigas_state", "parent_state", "UpdatePricingModel may traverse version-dependent constraint vectors and update multiple values"),
        unknown("chain_config", "upgrade_schedule", "canonical_execution_config", "UpgradeArbosVersionIfNecessary"),
    ];
    if eip2935 == Some(true) {
        let slot = history_storage_slot(block_number.saturating_sub(1));
        required_reads.push(known("eip2935_history", "parent_hash_history_ring_slot", "parent_state", "source-located EIP-2935 ring slot touched by ProcessParentBlockHash; observed posthoc only", HISTORY_STORAGE_ACCOUNT, slot, vec!["geth 5eee8f params/protocol_params.go HistoryStorageCodeArbitrum; modulo 0x5ffd0".into(), format!("protocol params SHA256 {GETH_HISTORY_PARAMS_SHA256}")]));
    }
    Ok(Some(TransitionPlan {
        model: format!("nitro_{}_startBlock_partial", binding.nitro_version.replace('.', "_")),
        block_number,
        parent_hash,
        source_lock_matches_allowlist: true,
        node_version_bound: false,
        arbos_version: version,
        effective_time_passed: effective_time,
        effective_l1_block_number: effective_l1,
        eip2935_parent_hash_intent: eip2935,
        record_new_l1_block_intent: record_new_l1,
        ordered_calls,
        required_reads,
        potential_writes,
        blockers,
        unsupported_dependencies: vec![
            "Retryable expiration/reaping order and any redemption/refund/account balance effects are not simulated".into(),
            "Pricing model arithmetic/state and version upgrade logic are not simulated".into(),
        ],
        applied: false,
        qualified: false,
        status: if version.is_some() && binding.old_l1_block_number.is_some() { "PARTIAL_PLAN_ONLY" } else { "UNKNOWN_VERSION_OR_PRESTATE" }.into(),
    }))
}

fn read_u64(data: &[u8], n: usize) -> Result<u64, String> {
    if data.len() < 4 + (n + 1) * 32 {
        return Err("startBlock ABI data truncated while planning".into());
    }
    let b = &data[4 + n * 32..4 + (n + 1) * 32];
    if b[..24].iter().any(|x| *x != 0) {
        return Err(format!("startBlock argument {n} exceeds uint64"));
    }
    Ok(u64::from_be_bytes(b[24..].try_into().unwrap()))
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
    transition_binding: Option<&TransitionBinding>,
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
        let transition_plan =
            plan_start_block(&data, transition_binding, expected_block, expected_parent)?;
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
            transition_plan,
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
        let transition_plan = plan_start_block(
            &calldata,
            transition_binding,
            expected_block,
            expected_parent,
        )?;
        let mut dependencies = unsupported_start_block_dependencies();
        dependencies.push("header-derived step provenance is caller-supplied, not verified by an ArbOS implementation".into());
        Ok(StepOutput {feed_ordinal:None,origin:step.origin.clone(),chain_type:"0x6a".into(),target:format!("{:#x}",step.target),selector:"0x6bf6a42d".into(),argument_words:words,order:"canonical system step before signed feed prefix (caller input; not independently verified)".into(),state_patch_applied:false,source_verified:false,status:"HEADER_STEP_INPUT_DECODED_DIAGNOSTIC_ONLY".into(),unsupported_dependencies:dependencies,transition_plan})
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

    fn locked_binding(version: Option<u64>, old_l1: Option<u64>) -> TransitionBinding {
        TransitionBinding {
            nitro_version: NITRO_V3_12_1.into(),
            internal_tx_source_sha256: B256::from_slice(
                &alloy_primitives::hex::decode(NITRO_V3_12_1_INTERNAL_TX_SHA256).unwrap(),
            ),
            arbos_version: version,
            old_l1_block_number: old_l1,
        }
    }

    #[test]
    fn versioned_startblock_plan_exposes_branches_but_never_applies() {
        let v: Value = serde_json::from_str(include_str!(
            "../fixtures/arbos_typed_internal_posthoc.json"
        ))
        .unwrap();
        let data =
            alloy_primitives::hex::decode(v["data"].as_str().unwrap().strip_prefix("0x").unwrap())
                .unwrap();
        let old = v["l1_block_number"].as_u64().unwrap();
        let legacy = plan_start_block(
            &data,
            Some(&locked_binding(Some(2), Some(old))),
            v["block_number"].as_u64().unwrap(),
            B256::ZERO,
        )
        .unwrap()
        .unwrap();
        assert_eq!(
            legacy.effective_time_passed,
            Some(v["l2_block_number"].as_u64().unwrap())
        );
        assert_eq!(legacy.effective_l1_block_number, Some(old + 1));
        assert_eq!(legacy.eip2935_parent_hash_intent, Some(false));
        assert_eq!(legacy.record_new_l1_block_intent, Some(true));
        assert!(!legacy.applied && !legacy.qualified && !legacy.node_version_bound);
        let modern = plan_start_block(
            &data,
            Some(&locked_binding(Some(40), Some(old))),
            v["block_number"].as_u64().unwrap(),
            B256::ZERO,
        )
        .unwrap()
        .unwrap();
        assert_eq!(modern.effective_time_passed, Some(0));
        assert_eq!(modern.effective_l1_block_number, Some(old));
        assert_eq!(modern.eip2935_parent_hash_intent, Some(true));
        assert_eq!(modern.record_new_l1_block_intent, Some(false));
        assert!(modern
            .required_reads
            .iter()
            .any(|r| r.domain == "retryables" && !r.locator_known));
        assert!(modern
            .blockers
            .iter()
            .any(|b| b.contains("storage key/layout")));
    }

    #[test]
    fn missing_version_or_old_l1_remains_unknown_and_wrong_source_lock_rejects() {
        let v: Value = serde_json::from_str(include_str!(
            "../fixtures/arbos_typed_internal_posthoc.json"
        ))
        .unwrap();
        let data =
            alloy_primitives::hex::decode(v["data"].as_str().unwrap().strip_prefix("0x").unwrap())
                .unwrap();
        let unknown = plan_start_block(
            &data,
            Some(&locked_binding(None, None)),
            v["block_number"].as_u64().unwrap(),
            B256::ZERO,
        )
        .unwrap()
        .unwrap();
        assert_eq!(unknown.status, "UNKNOWN_VERSION_OR_PRESTATE");
        assert_eq!(unknown.effective_l1_block_number, None);
        assert_eq!(unknown.record_new_l1_block_intent, None);
        let mut wrong = locked_binding(Some(40), Some(1));
        wrong.internal_tx_source_sha256 = B256::ZERO;
        assert!(plan_start_block(
            &data,
            Some(&wrong),
            v["block_number"].as_u64().unwrap(),
            B256::ZERO
        )
        .unwrap_err()
        .contains("digest"));
    }

    #[test]
    fn source_bound_parent_readset_maps_observed_startblock_slots() {
        assert_eq!(
            arbos_storage_slot(0, 0).to_string(),
            "0x15fed0451499512d95f3ec5a41c878b9de55f21878b5b4e190d4667ec709b400"
        );
        assert_eq!(
            arbos_storage_slot(1, 2).to_string(),
            "0xe54de2a4cdacc0a0059d2b6e16348103df8c4aff409c31e40ec73d11926c8202"
        );
        assert_eq!(
            arbos_storage_slot(6, 0).to_string(),
            "0x3c79da47f96b0f39664f73c0a1f350580be90742947dddfa21ba64d578dfe600"
        );
        assert_eq!(
            history_storage_slot(83_166_108).to_string(),
            B256::from(U256::from(0x32b2c)).to_string()
        );

        let v: Value = serde_json::from_str(include_str!(
            "../fixtures/arbos_typed_internal_posthoc.json"
        ))
        .unwrap();
        let data =
            alloy_primitives::hex::decode(v["data"].as_str().unwrap().strip_prefix("0x").unwrap())
                .unwrap();
        let plan = plan_start_block(
            &data,
            Some(&locked_binding(Some(61), Some(0x18ef671))),
            v["block_number"].as_u64().unwrap(),
            B256::ZERO,
        )
        .unwrap()
        .unwrap();
        assert!(!plan.applied && !plan.qualified && !plan.node_version_bound);
        let base_fee = plan
            .required_reads
            .iter()
            .find(|r| r.field == "base_fee_wei")
            .unwrap();
        assert_eq!(
            base_fee.physical_owner.as_deref(),
            Some(ARBOS_STATE_ACCOUNT)
        );
        assert_eq!(base_fee.physical_slot.unwrap(), arbos_storage_slot(1, 2));
        let history = plan
            .required_reads
            .iter()
            .find(|r| r.field == "parent_hash_history_ring_slot")
            .unwrap();
        assert_eq!(
            history.physical_owner.as_deref(),
            Some(HISTORY_STORAGE_ACCOUNT)
        );
        assert_eq!(
            history.physical_slot.unwrap(),
            history_storage_slot(v["block_number"].as_u64().unwrap() - 1)
        );
        assert!(plan
            .required_reads
            .iter()
            .any(|r| r.domain == "retryables" && !r.locator_known));
    }

    fn history_input() -> HistoryOnlyInput {
        let owner = Address::from_slice(
            &alloy_primitives::hex::decode(HISTORY_STORAGE_ACCOUNT.trim_start_matches("0x"))
                .unwrap(),
        );
        let parent_hash = B256::from([0x11; 32]);
        let anchor_number = 831_661_108;
        HistoryOnlyInput {
            client_version: TARGET_NITRO_CLIENT_VERSION.into(),
            nitro_internal_tx_sha256: B256::from_slice(
                &alloy_primitives::hex::decode(NITRO_V3_12_1_INTERNAL_TX_SHA256).unwrap(),
            ),
            geth_protocol_params_sha256: B256::from_slice(
                &alloy_primitives::hex::decode(GETH_HISTORY_PARAMS_SHA256).unwrap(),
            ),
            arbos_version: TARGET_ARBOS_VERSION,
            block_number: anchor_number + 1,
            block_parent_hash: parent_hash,
            parent_state_anchor_number: anchor_number,
            parent_state_anchor_hash: parent_hash,
            history_storage_owner: owner,
            history_storage_code_hash: B256::from_slice(
                &alloy_primitives::hex::decode(HISTORY_STORAGE_CODE_HASH.trim_start_matches("0x"))
                    .unwrap(),
            ),
            history_slot: history_storage_slot(anchor_number),
            history_pre_value: B256::from([0x22; 32]),
            evidence_origin: HistoryEvidenceOrigin::CanonicalParentStateRead,
        }
    }

    #[test]
    fn actual_three_posthoc_history_writes_match_ring_slots_and_parent_hashes() {
        let v: Value =
            serde_json::from_str(include_str!("../fixtures/arbos_history_posthoc_trace.json"))
                .unwrap();
        assert_eq!(v["scope_complete"], false);
        assert_eq!(v["readiness_class"], "posthoc_trace_only");
        for observation in
            serde_json::from_value::<Vec<PosthocHistoryObservation>>(v["observations"].clone())
                .unwrap()
        {
            validate_posthoc_history_observation(&observation).unwrap();
            assert_eq!(observation.after, observation.parent_hash);
        }
    }

    #[test]
    fn history_component_writes_only_throwaway_overlay_and_rejects_unanchored_inputs() {
        let input = history_input();
        let owner = input.history_storage_owner;
        let key = (owner, input.history_slot);
        let mut parent_storage = std::collections::HashMap::new();
        parent_storage.insert(key, input.history_pre_value);
        let (overlay, output) = apply_history_only_diagnostic(&input, &parent_storage).unwrap();
        assert_eq!(overlay.get(&key), Some(&input.block_parent_hash));
        assert_eq!(parent_storage.get(&key), Some(&input.history_pre_value));
        assert!(output.history_component_applied);
        assert!(!output.full_arbos_transition_applied);
        assert!(!output.canonical_state_committed);
        assert!(!output.qualified);

        let mut bad = input.clone();
        bad.parent_state_anchor_hash = B256::ZERO;
        assert!(apply_history_only_diagnostic(&bad, &parent_storage)
            .unwrap_err()
            .contains("anchor"));
        let mut bad = input.clone();
        bad.history_storage_code_hash = B256::ZERO;
        assert!(apply_history_only_diagnostic(&bad, &parent_storage)
            .unwrap_err()
            .contains("bytecode hash"));
        let mut bad = input.clone();
        bad.history_slot = B256::ZERO;
        assert!(apply_history_only_diagnostic(&bad, &parent_storage)
            .unwrap_err()
            .contains("slot"));
        let mut bad = input.clone();
        bad.history_storage_owner = Address::ZERO;
        assert!(apply_history_only_diagnostic(&bad, &parent_storage)
            .unwrap_err()
            .contains("owner"));
        let mut bad = input.clone();
        bad.history_pre_value = B256::ZERO;
        assert!(apply_history_only_diagnostic(&bad, &parent_storage)
            .unwrap_err()
            .contains("slot value"));
        let mut bad = input.clone();
        bad.arbos_version = 60;
        assert!(apply_history_only_diagnostic(&bad, &parent_storage)
            .unwrap_err()
            .contains("runtime context"));
        let mut bad = input.clone();
        bad.evidence_origin = HistoryEvidenceOrigin::PosthocTraceFixture;
        assert!(apply_history_only_diagnostic(&bad, &parent_storage)
            .unwrap_err()
            .contains("posthoc"));
        assert!(
            apply_history_only_diagnostic(&input, &std::collections::HashMap::new())
                .unwrap_err()
                .contains("missing")
        );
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

    #[test]
    fn canonical_header_builder_emits_expected_abi_without_feed_ordinal() {
        let parent = B256::repeat_byte(0x11);
        let child = B256::repeat_byte(0x22);
        let step = canonical_header_startblock_step(
            100,
            parent,
            1_000,
            101,
            Some(child),
            1_005,
            4663,
            U256::from(7),
            51,
        )
        .unwrap();
        assert_eq!(step.origin, Origin::CanonicalHeaderGenerated);
        assert_eq!(step.feed_ordinal, None);
        assert_eq!(step.canonical_source.as_ref().unwrap().parent_hash, parent);
        assert_eq!(
            step.canonical_source
                .as_ref()
                .unwrap()
                .implementation_sha256,
            B256::from_slice(
                &alloy_primitives::hex::decode(NITRO_V3_12_1_INTERNAL_TX_SHA256).unwrap()
            )
        );
        let data = alloy_primitives::hex::decode(step.calldata.trim_start_matches("0x")).unwrap();
        assert_eq!(data.len(), 132);
        assert_eq!(data[..4], START_BLOCK_SELECTOR);
        let decoded = decode_start_block_data(&data).unwrap();
        assert_eq!(
            decoded,
            vec![
                format!("0x{:064x}", 7),
                format!("0x{:064x}", 51),
                format!("0x{:064x}", 101),
                format!("0x{:064x}", 5),
            ]
        );
        assert!(canonical_header_startblock_step(
            100,
            parent,
            1_006,
            101,
            Some(child),
            1_005,
            4663,
            U256::from(7),
            51
        )
        .is_err());
    }
}
