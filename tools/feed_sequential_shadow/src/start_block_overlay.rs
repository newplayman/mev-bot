//! Same-anchor composition of the currently implemented ArbOS 61 startBlock
//! components. It verifies feed/header and supplied parent-slot consistency,
//! then applies the complete modeled component set to a cloned throwaway map.
//! The output is never canonical, and ordinary Arbitrum transaction semantics
//! and full-node runtime binding remain outside this overlay.

use alloy_primitives::{Address, B256, U256};
use serde::{Deserialize, Serialize};
use std::collections::{HashMap, HashSet};

use crate::{
    arbos::{
        apply_history_only_diagnostic, canonical_header_startblock_step, history_storage_slot,
        validate_step, HistoryOnlyInput, Origin, StepInput, ARBOS_STATE_ACCOUNT,
        GETH_HISTORY_PARAMS_SHA256, HISTORY_STORAGE_ACCOUNT, HISTORY_STORAGE_CODE_HASH,
        INTERNAL_CHAIN_TYPE, NITRO_V3_12_1_INTERNAL_TX_SHA256, TARGET_NITRO_CLIENT_VERSION,
    },
    l1_block_history::{compute_l1_block_history, L1BlockHistoryInput},
    pricing::{single_constraint_state_delta, PricingInput},
    system_noop_gates::{
        retryable_head_two_reaps_noop_gate, retryable_two_reaps_noop_gate,
        scheduled_upgrade_noop_gate, RetryableHeadReaperInput, RetryableQueueEmptyInput,
        UpgradeNoopInput, ARBOS_VERSION,
    },
};

pub const CHAIN_ID: u64 = 4663;
pub const OVERLAY_SCHEMA: &str = "feed_arbos61_startblock_overlay_input.v1";

#[derive(Clone, Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct HeaderEvidence {
    pub number: u64,
    pub hash: B256,
    pub parent_hash: Option<B256>,
    pub timestamp: u64,
}

#[derive(Clone, Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ChildHeaderEvidence {
    pub number: u64,
    /// Unknown at feed-time; filled only by later canonical header validation.
    pub hash: Option<B256>,
    pub parent_hash: Option<B256>,
    pub timestamp: u64,
}

#[derive(Clone, Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ParentStateWord {
    pub owner: Address,
    pub slot: B256,
    pub value: B256,
    pub anchor_number: u64,
    pub anchor_hash: B256,
}

#[derive(Clone, Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ParentCodeEvidence {
    pub owner: Address,
    pub code_hash: B256,
    pub anchor_number: u64,
    pub anchor_hash: B256,
}

#[derive(Clone, Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct StartBlockOverlayInput {
    pub schema: String,
    pub chain_id: Option<u64>,
    pub parent_header: HeaderEvidence,
    pub child_header: ChildHeaderEvidence,
    pub l1_base_fee_wei: Option<U256>,
    /// The unwrapped EIP-2718 type-0x6a item extracted from the actual feed.
    pub raw_internal_tx: String,
    pub system_step: StepInput,
    pub history: HistoryOnlyInput,
    pub history_code: ParentCodeEvidence,
    pub l1_history: L1BlockHistoryInput,
    pub pricing: PricingInput,
    pub parent_base_fee_wei: Option<U256>,
    pub retryable_empty: RetryableQueueEmptyInput,
    #[serde(default)]
    pub retryable_head: Option<RetryableHeadReaperInput>,
    pub upgrade_noop: UpgradeNoopInput,
    pub parent_state_words: Vec<ParentStateWord>,
}

#[derive(Clone, Debug, Serialize, PartialEq, Eq)]
pub struct ParentReadRequest {
    pub domain: String,
    pub path: String,
    pub owner: Option<Address>,
    pub slot: Option<B256>,
    pub anchor_number: u64,
    pub anchor_hash: B256,
    pub source_refs: Vec<String>,
    pub completeness: String,
}

#[derive(Clone, Debug, Serialize, PartialEq, Eq)]
pub struct AccountProofRequest {
    pub owner: Address,
    pub storage_keys: Vec<B256>,
    pub includes_code_hash: bool,
}

#[derive(Clone, Debug, Serialize, PartialEq, Eq)]
pub struct ParentReadPlan {
    pub schema: &'static str,
    pub chain_id: u64,
    pub method: &'static str,
    pub parent_anchor_number: u64,
    pub parent_anchor_hash: B256,
    pub require_canonical: bool,
    pub account_requests: Vec<AccountProofRequest>,
    pub logical_reads: Vec<ParentReadRequest>,
    pub no_rpc_performed: bool,
    pub source_bindings: Vec<String>,
}

#[derive(Clone, Debug, Serialize, PartialEq, Eq)]
pub struct OverlayWrite {
    pub component: String,
    pub owner: Address,
    pub slot: B256,
    pub before: Option<B256>,
    pub after: B256,
}

#[derive(Clone, Debug, Serialize, PartialEq, Eq)]
pub struct OverlayWord {
    pub owner: Address,
    pub slot: B256,
    pub value: B256,
}

#[derive(Clone, Debug, Serialize, PartialEq, Eq)]
pub struct StartBlockOverlayOutput {
    pub schema: &'static str,
    pub status: String,
    pub system_prefix_gate: SupportedSystemPrefixGate,
    /// True means every currently modeled component passed and was represented
    /// in this isolated overlay; it is not a complete Nitro/EVM execution claim.
    pub component_complete: bool,
    /// True only when this StartBlock internal transaction's supported branch
    /// is fully modeled; it does not qualify ordinary transactions in the block.
    pub supported_start_block_transition: bool,
    /// True when all persistent StartBlock effects are represented for the
    /// selected no-op/restricted branch; receipt/block-gas and user-tx gates
    /// remain separate.
    pub full_system_transition_complete: bool,
    pub ordinary_arbitrum_transaction_semantics_complete: bool,
    pub qualified: bool,
    pub canonical_state_committed: bool,
    pub parent_snapshot_unchanged: bool,
    pub overlay: Option<Vec<OverlayWord>>,
    pub writes: Vec<OverlayWrite>,
    pub blockers: Vec<String>,
}

#[derive(Clone, Debug, Serialize, PartialEq, Eq)]
pub struct SupportedSystemPrefixGate {
    pub schema: &'static str,
    pub status: String,
    /// Derived after validating all same-anchor inputs; never read from caller JSON.
    pub eligible: bool,
    pub checks: Vec<String>,
    pub limitations: Vec<String>,
}

fn addr(s: &str) -> Address {
    s.parse().expect("source-locked address")
}

fn read_u64(
    state: &HashMap<(Address, B256), B256>,
    owner: Address,
    slot: B256,
    label: &str,
) -> Result<u64, String> {
    let word = state
        .get(&(owner, slot))
        .ok_or_else(|| format!("missing parent slot {label} {slot:#x}"))?;
    let n = U256::from_be_slice(word.as_slice());
    if n > U256::from(u64::MAX) {
        return Err(format!("parent slot {label} exceeds uint64"));
    }
    Ok(n.to::<u64>())
}

fn read_u256(
    state: &HashMap<(Address, B256), B256>,
    owner: Address,
    slot: B256,
    label: &str,
) -> Result<U256, String> {
    state
        .get(&(owner, slot))
        .map(|w| U256::from_be_slice(w.as_slice()))
        .ok_or_else(|| format!("missing parent slot {label} {slot:#x}"))
}

fn word_u64(n: u64) -> B256 {
    B256::from(U256::from(n))
}

/// Produce exact parent-state slots needed for the implemented combination.
/// Dynamic single-vector entries are expanded only after the supplied parent
/// length is known; multi-gas remains a blocker with its logical path listed.
pub fn parent_read_plan(
    parent_number: u64,
    parent_hash: B256,
    single_len: Option<u64>,
) -> Vec<ParentReadRequest> {
    let arbos = addr(ARBOS_STATE_ACCOUNT);
    let history = addr(HISTORY_STORAGE_ACCOUNT);
    let mut reads = Vec::new();
    let mut push = |domain: &str,
                    path: String,
                    owner: Option<Address>,
                    slot: Option<B256>,
                    refs: Vec<String>,
                    completeness: &str| {
        reads.push(ParentReadRequest {
            domain: domain.into(),
            path,
            owner,
            slot,
            anchor_number: parent_number,
            anchor_hash: parent_hash,
            source_refs: refs,
            completeness: completeness.into(),
        });
    };
    let storage_ref = format!(
        "Nitro v3.12.1 storage.go SHA256 {}",
        crate::arbos::NITRO_V3_12_1_STORAGE_SHA256
    );
    push(
        "arbos",
        "arbosVersion".into(),
        Some(arbos),
        Some(crate::arbos::arbos_storage_slot(0, 0)),
        vec![storage_ref.clone()],
        "uint64 parent-state word",
    );
    push(
        "arbos",
        "nextL1BlockNumber".into(),
        Some(arbos),
        Some(crate::arbos::arbos_storage_slot(6, 0)),
        vec![
            storage_ref.clone(),
            "Nitro arbosstate.go blockhashesSubspace=6".into(),
        ],
        "uint64 parent-state word",
    );
    for (path, offset) in [("upgradeVersion", 1), ("upgradeTimestamp", 2)] {
        push(
            "arbos",
            path.into(),
            Some(arbos),
            Some(crate::arbos::arbos_storage_slot(0, offset)),
            vec![
                storage_ref.clone(),
                format!("Nitro arbosstate.go {path}Offset={offset}"),
            ],
            "uint64 parent-state word",
        );
    }
    for (path, offset) in [
        ("TimeoutQueue.nextPutOffset", 0),
        ("TimeoutQueue.nextGetOffset", 1),
    ] {
        push(
            "retryables",
            path.into(),
            Some(arbos),
            Some(crate::pricing_layout::arbos_nested_storage_slot(
                &[&[2u8], &[0u8]],
                offset,
            )),
            vec![
                "Nitro retryable.go retryablesSubspace=2, timeoutQueueKey=0".into(),
                format!(
                    "queue.go SHA256 {}",
                    crate::system_noop_gates::QUEUE_SOURCE_SHA256
                ),
            ],
            "uint64 parent-state word; equality proves queue empty",
        );
    }
    let l2 = &[&[1u8][..]][..];
    let multi = &[&[1u8][..], &[1u8][..]][..];
    let single = &[&[1u8][..], &[0u8][..]][..];
    push(
        "pricing",
        "multiGasConstraints.length".into(),
        Some(arbos),
        Some(crate::pricing_layout::arbos_nested_storage_slot(multi, 0)),
        vec![storage_ref.clone()],
        "uint64 parent-state word; must be zero for modeled branch",
    );
    push(
        "pricing",
        "gasConstraints.length".into(),
        Some(arbos),
        Some(crate::pricing_layout::arbos_nested_storage_slot(single, 0)),
        vec![storage_ref.clone()],
        "uint64 parent-state word",
    );
    for (path, offset) in [("baseFeeWei", 2), ("minBaseFeeWei", 3)] {
        push(
            "pricing",
            path.into(),
            Some(arbos),
            Some(crate::pricing_layout::arbos_nested_storage_slot(l2, offset)),
            vec![storage_ref.clone()],
            "uint256 parent-state word",
        );
    }
    for (path, offset) in [
        ("speedLimitPerSecond", 0),
        ("legacyGasBacklog", 4),
        ("pricingInertia", 5),
        ("backlogTolerance", 6),
    ] {
        push("pricing", path.into(), Some(arbos), Some(crate::pricing_layout::arbos_nested_storage_slot(l2, offset)), vec![storage_ref.clone()], "uint64 parent-state word; required for branch audit, not used by single-constraint arithmetic");
    }
    match single_len {
        Some(n) if n <= 256 => {
            for index in 0..n {
                let index_bytes = index.to_be_bytes();
                for (field, offset) in [("target", 0), ("adjustmentWindow", 1), ("backlog", 2)] {
                    push(
                        "pricing",
                        format!("gasConstraints[{index}].{field}"),
                        Some(arbos),
                        Some(crate::pricing_layout::arbos_nested_storage_slot(
                            &[&[1u8], &[0u8], &index_bytes],
                            offset,
                        )),
                        vec![storage_ref.clone()],
                        "uint64 parent-state word",
                    );
                }
            }
        }
        Some(_) => push(
            "pricing",
            "gasConstraints[*]".into(),
            None,
            None,
            vec![storage_ref.clone()],
            "length exceeds local bounded plan cap 256",
        ),
        None => push(
            "pricing",
            "gasConstraints[*]".into(),
            None,
            None,
            vec![storage_ref.clone()],
            "dynamic entries unresolved until parent length is proven",
        ),
    }
    push(
        "history_storage",
        "parent_hash_history_ring_slot".into(),
        Some(history),
        Some(history_storage_slot(parent_number)),
        vec![format!(
            "geth protocol params SHA256 {}",
            crate::arbos::GETH_HISTORY_PARAMS_SHA256
        )],
        "requires anchored account codeHash and storage word",
    );
    push(
        "history_storage",
        "deployed_code_hash".into(),
        Some(history),
        None,
        vec![format!("expected codeHash {}", HISTORY_STORAGE_CODE_HASH)],
        "eth_getProof account codeHash at same parent block hash",
    );
    reads
}

/// Materialize the public RPC read plan from the exact Rust slot calculators.
/// A caller should supply a fresh canonical parent number/hash, then issue the
/// returned per-owner `eth_getProof` requests; this function performs no RPC.
pub fn build_parent_read_plan(
    parent_number: u64,
    parent_hash: B256,
    single_len: Option<u64>,
) -> ParentReadPlan {
    let logical_reads = parent_read_plan(parent_number, parent_hash, single_len);
    let mut owners: HashMap<Address, HashSet<B256>> = HashMap::new();
    let mut code_owners = HashSet::new();
    for request in &logical_reads {
        if let (Some(owner), Some(slot)) = (request.owner, request.slot) {
            owners.entry(owner).or_default().insert(slot);
        }
        if request.domain == "history_storage" && request.path == "deployed_code_hash" {
            if let Some(owner) = request.owner {
                code_owners.insert(owner);
            }
        }
    }
    let mut account_requests: Vec<_> = owners
        .into_iter()
        .map(|(owner, slots)| {
            let mut storage_keys: Vec<_> = slots.into_iter().collect();
            storage_keys.sort();
            AccountProofRequest {
                owner,
                storage_keys,
                includes_code_hash: code_owners.contains(&owner),
            }
        })
        .collect();
    account_requests.sort_by_key(|r| r.owner);
    ParentReadPlan {
        schema: "feed_arbos61_startblock_parent_read_plan.v1",
        chain_id: CHAIN_ID,
        method: "eth_getProof",
        parent_anchor_number: parent_number,
        parent_anchor_hash: parent_hash,
        require_canonical: true,
        account_requests,
        logical_reads,
        no_rpc_performed: true,
        source_bindings: vec![
            format!("Nitro v3.12.1 internal_tx.go SHA256 {NITRO_V3_12_1_INTERNAL_TX_SHA256}"),
            format!(
                "Nitro v3.12.1 storage.go SHA256 {}",
                crate::arbos::NITRO_V3_12_1_STORAGE_SHA256
            ),
            format!("geth protocol params SHA256 {GETH_HISTORY_PARAMS_SHA256}"),
            format!(
                "queue.go SHA256 {}",
                crate::system_noop_gates::QUEUE_SOURCE_SHA256
            ),
        ],
    }
}

/// Append one source-derived timeout-queue head stage to an existing plan.
/// Pass `next_get` after the pointer stage, then the returned ticket ID after
/// the queue-entry stage. Rebuild against a fresh parent before issuing RPC.
pub fn add_retryable_head_read_stage(
    plan: &mut ParentReadPlan,
    next_get: Option<u64>,
    ticket_id: Option<B256>,
) -> Result<(), String> {
    if !plan.require_canonical || plan.method != "eth_getProof" {
        return Err("retryable stage requires canonical eth_getProof plan".into());
    }
    let requests = crate::system_noop_gates::retryable_head_read_plan(
        plan.parent_anchor_hash,
        next_get,
        ticket_id,
    );
    for request in requests {
        let (Some(owner), Some(slot)) = (request.physical_owner, request.physical_slot) else {
            return Err("retryable stage contains an unresolved owner/slot".into());
        };
        plan.logical_reads.push(ParentReadRequest {
            domain: "retryables".into(),
            path: request.logical_path,
            owner: Some(owner),
            slot: Some(slot),
            anchor_number: plan.parent_anchor_number,
            anchor_hash: plan.parent_anchor_hash,
            source_refs: request.source_refs,
            completeness: request.completeness,
        });
        let account = plan
            .account_requests
            .iter_mut()
            .find(|account| account.owner == owner)
            .ok_or_else(|| format!("plan is missing account request for {owner}"))?;
        account.storage_keys.push(slot);
        account.storage_keys.sort();
        account.storage_keys.dedup();
    }
    Ok(())
}

fn validate_parent_words(
    input: &StartBlockOverlayInput,
) -> Result<HashMap<(Address, B256), B256>, String> {
    let anchor = &input.parent_header;
    let mut map = HashMap::new();
    for word in &input.parent_state_words {
        if word.anchor_number != anchor.number || word.anchor_hash != anchor.hash {
            return Err(format!(
                "parent slot {} is from a different block anchor",
                word.slot
            ));
        }
        if let Some(previous) = map.insert((word.owner, word.slot), word.value) {
            if previous != word.value {
                return Err(format!("conflicting duplicate parent slot {}", word.slot));
            }
            return Err(format!("duplicate parent slot {} is ambiguous", word.slot));
        }
    }
    Ok(map)
}

/// Construct the raw, unwrapped typed item used by the local codec fixtures.
/// Production callers pass the bytes extracted from the canonical feed.
#[cfg(test)]
fn rlp_bytes(bytes: &[u8]) -> Vec<u8> {
    if bytes.len() == 1 && bytes[0] < 0x80 {
        return bytes.to_vec();
    }
    let mut out = Vec::new();
    if bytes.len() < 56 {
        out.push(0x80 + bytes.len() as u8);
    } else {
        let len = (bytes.len() as u64).to_be_bytes();
        let first = len.iter().position(|b| *b != 0).unwrap();
        out.push(0xb7 + (8 - first) as u8);
        out.extend_from_slice(&len[first..]);
    }
    out.extend_from_slice(bytes);
    out
}

#[cfg(test)]
fn rlp_list(items: &[Vec<u8>]) -> Vec<u8> {
    let payload: Vec<_> = items.iter().flat_map(|x| x.iter().copied()).collect();
    let mut out = Vec::new();
    if payload.len() < 56 {
        out.push(0xc0 + payload.len() as u8);
    } else {
        let len = (payload.len() as u64).to_be_bytes();
        let first = len.iter().position(|b| *b != 0).unwrap();
        out.push(0xf7 + (8 - first) as u8);
        out.extend_from_slice(&len[first..]);
    }
    out.extend(payload);
    out
}

fn verify_pricing_parent(
    input: &PricingInput,
    parent_fee: U256,
    state: &HashMap<(Address, B256), B256>,
) -> Result<(), String> {
    let owner = addr(ARBOS_STATE_ACCOUNT);
    let version = read_u64(
        state,
        owner,
        crate::arbos::arbos_storage_slot(0, 0),
        "arbosVersion",
    )?;
    if Some(version) != input.arbos_version || version != ARBOS_VERSION {
        return Err(
            "pricing ArbOS version differs from anchored parent word or target profile".into(),
        );
    }
    let multi = read_u64(
        state,
        owner,
        crate::pricing_layout::arbos_nested_storage_slot(&[&[1u8], &[1u8]], 0),
        "multiGasConstraints.length",
    )?;
    let single = read_u64(
        state,
        owner,
        crate::pricing_layout::arbos_nested_storage_slot(&[&[1u8], &[0u8]], 0),
        "gasConstraints.length",
    )?;
    if Some(multi) != input.multi_constraints_len || Some(single) != input.single_constraints_len {
        return Err("pricing branch lengths differ from anchored parent words".into());
    }
    let min_fee = read_u256(
        state,
        owner,
        crate::pricing_layout::arbos_nested_storage_slot(&[&[1u8]], 3),
        "minBaseFeeWei",
    )?;
    if Some(min_fee) != input.minimum_base_fee_wei {
        return Err("minimum base fee differs from anchored parent word".into());
    }
    let fee = read_u256(
        state,
        owner,
        crate::pricing_layout::arbos_nested_storage_slot(&[&[1u8]], 2),
        "baseFeeWei",
    )?;
    if fee != parent_fee {
        return Err("parent base fee differs from anchored parent word".into());
    }
    let constraints = input
        .single_constraints
        .as_ref()
        .ok_or("single constraint values missing")?;
    if single != constraints.len() as u64 {
        return Err("single constraint values do not match parent vector length".into());
    }
    for (index, c) in constraints.iter().enumerate() {
        let index_bytes = (index as u64).to_be_bytes();
        let path = [&[1u8][..], &[0u8][..], &index_bytes];
        for (field, offset, expected) in [
            ("target", 0, c.target),
            ("adjustmentWindow", 1, c.adjustment_window),
            ("backlog", 2, c.backlog),
        ] {
            let observed = read_u64(
                state,
                owner,
                crate::pricing_layout::arbos_nested_storage_slot(&path, offset),
                &format!("gasConstraints[{index}].{field}"),
            )?;
            if observed != expected {
                return Err(format!(
                    "gasConstraints[{index}].{field} differs from anchored parent word"
                ));
            }
        }
    }
    Ok(())
}

fn blocked(status: &str, blockers: Vec<String>) -> StartBlockOverlayOutput {
    StartBlockOverlayOutput {
        schema: "feed_arbos61_startblock_overlay.v1",
        status: status.into(),
        system_prefix_gate: SupportedSystemPrefixGate {
            schema: "feed_arbos61_system_prefix_gate.v1",
            status: status.into(),
            eligible: false,
            checks: Vec::new(),
            limitations: vec![
                "gate failure applies to this block candidate only; it does not stop later blocks".into(),
                "ordinary Nitro transaction semantics and runtime chain-config binding are separate gates".into(),
            ],
        },
        component_complete: false,
        supported_start_block_transition: false,
        full_system_transition_complete: false,
        ordinary_arbitrum_transaction_semantics_complete: false,
        qualified: false,
        canonical_state_committed: false,
        parent_snapshot_unchanged: true,
        overlay: None,
        writes: Vec::new(),
        blockers,
    }
}

/// Compose history, L1 block history, single-gas pricing, proven empty
/// retryable queue, and not-due upgrade into a clone. Every supplied storage
/// word must refer to the exact parent header; no missing word becomes zero.
pub fn build_start_block_overlay(input: &StartBlockOverlayInput) -> StartBlockOverlayOutput {
    if input.schema != OVERLAY_SCHEMA {
        return blocked(
            "REJECTED_SCHEMA",
            vec!["unsupported overlay input schema".into()],
        );
    }
    if input.chain_id != Some(CHAIN_ID) {
        return blocked(
            "REJECTED_CHAIN_ID",
            vec!["typed startBlock transaction must use chainId 4663".into()],
        );
    }
    let parent = &input.parent_header;
    let child = &input.child_header;
    if parent.number == u64::MAX
        || parent.hash == B256::ZERO
        || child.hash == Some(B256::ZERO)
        || child.parent_hash != Some(parent.hash)
        || Some(child.number) != parent.number.checked_add(1)
        || child.timestamp < parent.timestamp
    {
        return blocked("REJECTED_HEADER_CAUSALITY", vec!["child L2 header must directly extend parent with monotone timestamp; an optional post-header hash must be nonzero".into()]);
    }
    let Some(l1_base_fee) = input.l1_base_fee_wei else {
        return blocked(
            "BLOCKED_MISSING_L1_CONTEXT",
            vec!["canonical L1 base fee is missing".into()],
        );
    };
    let Some(expected_l1_number) = input.l1_history.start_block_l1_number else {
        return blocked(
            "BLOCKED_MISSING_L1_CONTEXT",
            vec!["startBlock L1 block number is missing".into()],
        );
    };
    let time_passed = child.timestamp - parent.timestamp;
    let generated_step = if input.system_step.origin == Origin::CanonicalHeaderGenerated {
        if !input.raw_internal_tx.is_empty() || input.system_step.feed_ordinal.is_some() {
            return blocked(
                "REJECTED_CANONICAL_STARTBLOCK_PROVENANCE",
                vec![
                    "header-generated StartBlock must not carry feed raw bytes or a feed ordinal"
                        .into(),
                ],
            );
        }
        match canonical_header_startblock_step(
            parent.number,
            parent.hash,
            parent.timestamp,
            child.number,
            child.hash,
            child.timestamp,
            CHAIN_ID,
            l1_base_fee,
            expected_l1_number,
        ) {
            Ok(step) => Some(step),
            Err(e) => return blocked("REJECTED_CANONICAL_STARTBLOCK_CONTEXT", vec![e]),
        }
    } else {
        None
    };
    let feed_raw = if generated_step.is_none() {
        if input.system_step.origin != Origin::FeedInternal0x6a {
            return blocked(
                "REJECTED_STARTBLOCK_ORIGIN",
                vec!["unsupported startBlock origin".into()],
            );
        }
        if input.system_step.feed_ordinal.is_none() {
            return blocked(
                "REJECTED_FEED_CAUSALITY",
                vec!["feed-origin StartBlock requires its actual feed ordinal".into()],
            );
        }
        match alloy_primitives::hex::decode(input.raw_internal_tx.strip_prefix("0x").unwrap_or(""))
        {
            Ok(v) => Some(v),
            Err(e) => return blocked("REJECTED_FEED_TX_HEX", vec![e.to_string()]),
        }
    } else {
        None
    };
    let step_input = generated_step.as_ref().unwrap_or(&input.system_step);
    let step = match validate_step(
        step_input,
        feed_raw.as_deref(),
        parent.hash,
        child.number,
        child.timestamp,
        child.hash,
        CHAIN_ID,
        l1_base_fee,
        expected_l1_number,
        Some(time_passed),
        None,
        step_input.feed_ordinal,
    ) {
        Ok(v) => v,
        Err(e) => return blocked("REJECTED_FEED_CAUSALITY", vec![e]),
    };
    if step.chain_type != format!("0x{INTERNAL_CHAIN_TYPE:02x}")
        || step.selector != "0x6bf6a42d"
        || step.state_patch_applied
    {
        return blocked(
            "REJECTED_STARTBLOCK_IDENTITY",
            vec!["step is not the expected typed startBlock payload".into()],
        );
    }
    let state = match validate_parent_words(input) {
        Ok(v) => v,
        Err(e) => return blocked("REJECTED_PARENT_STATE_WORDS", vec![e]),
    };
    if input.history.block_number != child.number
        || input.history.block_parent_hash != parent.hash
        || input.history.parent_state_anchor_number != parent.number
        || input.history.parent_state_anchor_hash != parent.hash
        || input.history.client_version != TARGET_NITRO_CLIENT_VERSION
        || input.history.nitro_internal_tx_sha256
            != B256::from_slice(
                &alloy_primitives::hex::decode(NITRO_V3_12_1_INTERNAL_TX_SHA256).unwrap(),
            )
        || input.history.geth_protocol_params_sha256
            != B256::from_slice(&alloy_primitives::hex::decode(GETH_HISTORY_PARAMS_SHA256).unwrap())
        || input.history.arbos_version != ARBOS_VERSION
    {
        return blocked(
            "REJECTED_HISTORY_SOURCE_OR_ANCHOR",
            vec![
                "history component source/profile/child header does not match the overlay context"
                    .into(),
            ],
        );
    }
    let history_owner = addr(HISTORY_STORAGE_ACCOUNT);
    let expected_history_code = B256::from_slice(
        &alloy_primitives::hex::decode(HISTORY_STORAGE_CODE_HASH.trim_start_matches("0x")).unwrap(),
    );
    if input.history_code.owner != history_owner
        || input.history_code.code_hash != expected_history_code
        || input.history_code.anchor_number != parent.number
        || input.history_code.anchor_hash != parent.hash
    {
        return blocked(
            "REJECTED_HISTORY_CODE_EVIDENCE",
            vec![
                "canonical parent EIP-2935 account code hash evidence missing or mismatched".into(),
            ],
        );
    }
    let history_key = (history_owner, history_storage_slot(parent.number));
    if state.get(&history_key) != Some(&input.history.history_pre_value) {
        return blocked(
            "REJECTED_HISTORY_PRESTATE",
            vec!["history ring slot before value differs from same-anchor parent words".into()],
        );
    }
    if input.l1_history.parent_state_anchor_number != Some(parent.number)
        || input.l1_history.parent_state_anchor_hash != Some(parent.hash)
        || input.l1_history.parent_l2_number != Some(parent.number)
        || input.l1_history.parent_l2_hash != Some(parent.hash)
        || input.l1_history.l1_header_number != input.l1_history.start_block_l1_number
    {
        return blocked(
            "REJECTED_L1_HISTORY_CONTEXT",
            vec![
                "L1 history input is not bound to this parent and the decoded L1 header number"
                    .into(),
            ],
        );
    }
    let arbos_owner = addr(ARBOS_STATE_ACCOUNT);
    let stored_next_l1 = match read_u64(
        &state,
        arbos_owner,
        crate::arbos::arbos_storage_slot(6, 0),
        "nextL1BlockNumber",
    ) {
        Ok(v) => v,
        Err(e) => return blocked("BLOCKED_PARENT_STATE", vec![e]),
    };
    if Some(stored_next_l1) != input.l1_history.parent_next_l1_number {
        return blocked(
            "REJECTED_L1_PARENT_STATE",
            vec!["nextL1BlockNumber differs from source-bound L1 history input".into()],
        );
    }
    let l1_delta = compute_l1_block_history(&input.l1_history);
    if !matches!(
        l1_delta.status.as_str(),
        "COMPUTED_L1_BLOCK_HISTORY_DIAGNOSTIC_DELTA" | "COMPUTED_NOOP_L1_NOT_ADVANCED"
    ) {
        return blocked("BLOCKED_L1_HISTORY", l1_delta.blockers);
    }
    if input.pricing.parent_state_anchor_hash != Some(parent.hash)
        || input.pricing.arbos_version != Some(ARBOS_VERSION)
        || input.pricing.time_passed != Some(time_passed)
    {
        return blocked(
            "REJECTED_PRICING_CONTEXT",
            vec![
                "pricing inputs are not bound to the same parent, version, and L2 timestamp delta"
                    .into(),
            ],
        );
    }
    let Some(single_len) = input.pricing.single_constraints_len else {
        return blocked(
            "BLOCKED_PRICING_READSET_BOUND",
            vec!["single gas constraint length is unknown".into()],
        );
    };
    if single_len > 256 {
        return blocked(
            "BLOCKED_PRICING_READSET_BOUND",
            vec![
                "single gas constraint count exceeds bounded overlay/read-plan maximum 256".into(),
            ],
        );
    }
    let Some(parent_fee) = input.parent_base_fee_wei else {
        return blocked(
            "BLOCKED_PRICING_PARENT_STATE",
            vec!["parent base fee is unknown".into()],
        );
    };
    if let Err(e) = verify_pricing_parent(&input.pricing, parent_fee, &state) {
        return blocked("BLOCKED_PRICING_PARENT_STATE", vec![e]);
    }
    let pricing_delta = single_constraint_state_delta(&input.pricing, Some(parent_fee));
    if pricing_delta.status != "COMPUTED_SINGLE_BRANCH_DIAGNOSTIC_DELTA" {
        return blocked("BLOCKED_PRICING_BRANCH", pricing_delta.blockers);
    }
    let stored_put = match read_u64(
        &state,
        arbos_owner,
        crate::pricing_layout::arbos_nested_storage_slot(&[&[2u8], &[0u8]], 0),
        "TimeoutQueue.nextPutOffset",
    ) {
        Ok(v) => v,
        Err(e) => return blocked("BLOCKED_RETRYABLE_QUEUE", vec![e]),
    };
    let stored_get = match read_u64(
        &state,
        arbos_owner,
        crate::pricing_layout::arbos_nested_storage_slot(&[&[2u8], &[0u8]], 1),
        "TimeoutQueue.nextGetOffset",
    ) {
        Ok(v) => v,
        Err(e) => return blocked("BLOCKED_RETRYABLE_QUEUE", vec![e]),
    };
    if input.retryable_empty.parent_state_anchor_number != Some(parent.number)
        || input.retryable_empty.parent_state_anchor_hash != Some(parent.hash)
        || input.retryable_empty.next_put_offset != Some(stored_put)
        || input.retryable_empty.next_get_offset != Some(stored_get)
    {
        return blocked(
            "REJECTED_RETRYABLE_PRESTATE",
            vec!["queue pointers are missing or not the same anchored parent words".into()],
        );
    }
    if stored_put == stored_get {
        let retry_gate = retryable_two_reaps_noop_gate(&input.retryable_empty);
        if !retry_gate.noop_proven {
            return blocked("BLOCKED_RETRYABLE_REAP", retry_gate.blockers);
        }
    } else {
        let Some(head) = input.retryable_head.as_ref() else {
            return blocked("BLOCKED_RETRYABLE_REAP", vec![format!(
                "queue is non-empty ({stored_put}-{stored_get}={} entries); obtain head ticket at get offset and same-anchor timeout/windows before evaluating this block",
                stored_put.saturating_sub(stored_get)
            )]);
        };
        if head.anchor_number != parent.number
            || head.anchor_hash != parent.hash
            || head.l2_header_number != Some(child.number)
            || head.l2_header_hash != child.hash
            || head.l2_header_parent_hash != Some(parent.hash)
            || head.l2_header_timestamp != Some(child.timestamp)
        {
            return blocked(
                "REJECTED_RETRYABLE_HEADER_CONTEXT",
                vec!["retryable head and L2 execution timestamp must share this parent/child header pair".into()],
            );
        }
        let retry_gate = retryable_head_two_reaps_noop_gate(head);
        if !retry_gate.no_op_condition_satisfied {
            return blocked("BLOCKED_RETRYABLE_REAP", retry_gate.blockers);
        }
        let fields = [
            head.arbos_version.as_ref(),
            head.next_put.as_ref(),
            head.next_get.as_ref(),
            head.queue_head_ticket.as_ref(),
            head.ticket_timeout.as_ref(),
            head.timeout_windows_left.as_ref(),
        ];
        for field in fields.into_iter().flatten() {
            if state.get(&(field.owner, field.slot)) != Some(&field.value) {
                return blocked(
                    "REJECTED_RETRYABLE_PARENT_WORD",
                    vec![format!(
                        "retryable proof value does not match same-anchor parent words at {}",
                        field.slot
                    )],
                );
            }
        }
    }
    if input.upgrade_noop.parent_state_anchor_number != Some(parent.number)
        || input.upgrade_noop.parent_state_anchor_hash != Some(parent.hash)
        || input.upgrade_noop.current_l2_header_number != Some(child.number)
        || input.upgrade_noop.current_l2_header_hash != child.hash
        || input.upgrade_noop.current_l2_parent_hash != Some(parent.hash)
        || input.upgrade_noop.current_l2_timestamp != Some(child.timestamp)
    {
        return blocked(
            "REJECTED_UPGRADE_CONTEXT",
            vec!["upgrade schedule context is not bound to these parent/child headers".into()],
        );
    }
    let (Some(upgrade_version), Some(upgrade_timestamp)) = (
        input.upgrade_noop.scheduled_upgrade_version,
        input.upgrade_noop.scheduled_upgrade_timestamp,
    ) else {
        return blocked(
            "BLOCKED_UPGRADE_PARENT_STATE",
            vec!["upgrade schedule values are unknown".into()],
        );
    };
    for (path, offset, expected) in [
        ("arbosVersion", 0, ARBOS_VERSION),
        ("upgradeVersion", 1, upgrade_version),
        ("upgradeTimestamp", 2, upgrade_timestamp),
    ] {
        let observed = match read_u64(
            &state,
            arbos_owner,
            crate::arbos::arbos_storage_slot(0, offset),
            path,
        ) {
            Ok(v) => v,
            Err(e) => return blocked("BLOCKED_UPGRADE_PARENT_STATE", vec![e]),
        };
        if observed != expected {
            return blocked(
                "REJECTED_UPGRADE_PARENT_STATE",
                vec![format!("{path} differs from its parent storage word")],
            );
        }
    }
    let upgrade_gate = scheduled_upgrade_noop_gate(&input.upgrade_noop);
    if !upgrade_gate.noop_proven {
        return blocked("BLOCKED_UPGRADE_GATE", upgrade_gate.blockers);
    }

    let (mut overlay, history_output) = match apply_history_only_diagnostic(&input.history, &state)
    {
        Ok(v) => v,
        Err(e) => return blocked("BLOCKED_HISTORY_COMPONENT", vec![e]),
    };
    let mut writes = vec![OverlayWrite {
        component: "eip2935_parent_hash".into(),
        owner: history_output.owner,
        slot: history_output.slot,
        before: Some(history_output.before),
        after: history_output.after,
    }];
    for w in &l1_delta.writes {
        let key = (w.physical_owner, w.physical_slot);
        if w.before.is_some() && overlay.get(&key) != w.before.as_ref() {
            return blocked(
                "REJECTED_L1_BEFORE_VALUE",
                vec![format!(
                    "{} before value does not match parent overlay",
                    w.field
                )],
            );
        }
        writes.push(OverlayWrite {
            component: "l1_block_history".into(),
            owner: w.physical_owner,
            slot: w.physical_slot,
            before: w.before,
            after: w.after,
        });
    }
    for w in &pricing_delta.writes {
        let owner = addr(&w.physical_owner);
        let before = if w.field == "baseFeeWei" {
            U256::from_str_radix(w.before.trim_start_matches("0x"), 16)
                .ok()
                .map(|n| B256::from(n))
        } else {
            w.before.parse::<u64>().ok().map(word_u64)
        };
        let Some(before) = before else {
            return blocked(
                "REJECTED_PRICING_DELTA",
                vec![format!("cannot decode before value for {}", w.field)],
            );
        };
        if overlay.get(&(owner, w.physical_slot)) != Some(&before) {
            return blocked(
                "REJECTED_PRICING_BEFORE_VALUE",
                vec![format!(
                    "{} before value differs from parent overlay",
                    w.field
                )],
            );
        }
        let after = if w.field == "baseFeeWei" {
            U256::from_str_radix(w.after.trim_start_matches("0x"), 16)
                .map(B256::from)
                .map_err(|e| format!("invalid computed baseFeeWei: {e}"))
        } else {
            w.after
                .parse::<u64>()
                .map(word_u64)
                .map_err(|e| format!("invalid computed backlog: {e}"))
        };
        let after = match after {
            Ok(value) => value,
            Err(error) => return blocked("REJECTED_PRICING_DELTA", vec![error]),
        };
        writes.push(OverlayWrite {
            component: "l2_single_pricing".into(),
            owner,
            slot: w.physical_slot,
            before: Some(before),
            after,
        });
    }
    let mut keys = HashSet::new();
    for w in &writes {
        if !keys.insert((w.owner, w.slot)) {
            return blocked(
                "REJECTED_WRITE_COLLISION",
                vec![format!("multiple components write {}:{}", w.owner, w.slot)],
            );
        }
    }
    for w in &writes {
        overlay.insert((w.owner, w.slot), w.after);
    }
    let mut words: Vec<_> = overlay
        .into_iter()
        .map(|((owner, slot), value)| OverlayWord { owner, slot, value })
        .collect();
    words.sort_by_key(|w| (w.owner, w.slot));
    StartBlockOverlayOutput {
        schema: "feed_arbos61_startblock_overlay.v1",
        status: "COMPONENTS_COMPOSED_ISOLATED_NOT_QUALIFIED".into(),
        system_prefix_gate: SupportedSystemPrefixGate {
            schema: "feed_arbos61_system_prefix_gate.v1",
            status: "SUPPORTED_RESTRICTED_STARTBLOCK_PREFIX".into(),
            eligible: true,
            checks: vec![
                "chainId=4663 and pinned Nitro v3.12.1 source identity".into(),
                "canonical header-generated StartBlock calldata or feed item validated against the same child header and L1 context".into(),
                "ArbOS version 61 and EIP-2935 parent hash write are source/anchor bound".into(),
                "RecordNewL1Block delta is source-derived and parent-state bound".into(),
                "multiGasConstraints.length=0 and single-constraint pricing delta is parent-state bound".into(),
                "both retryable reapers are proven no-op for empty queue or same-anchor live head timeout>=L2 timestamp".into(),
                "scheduled ArbOS upgrade is not due at this L2 timestamp".into(),
            ],
            limitations: vec![
                "input parent-state RPC values are bound by owner/slot/anchor but this overlay does not verify their MPT proofs".into(),
                "does not calculate StartBlock system-call receipt/gas or its block-local compute-budget debit; the live block driver must ensure subsequent tx gas eligibility".into(),
                "does not certify ordinary Nitro tx dataGas, poster fee, filters/postfilters, retryable tx execution, or Nitro precompile behavior".into(),
                "does not bind the loaded resolved chain configuration/fork flags to the live client process".into(),
                "overlay is isolated and never canonical; full block qualification requires the independent EVM/transaction gate".into(),
            ],
        },
        component_complete: true,
        supported_start_block_transition: true,
        full_system_transition_complete: true,
        ordinary_arbitrum_transaction_semantics_complete: false,
        qualified: false,
        canonical_state_committed: false,
        parent_snapshot_unchanged: true,
        overlay: Some(words),
        writes,
        blockers: vec![
            "overlay is a clone for diagnostics; it cannot be installed as confirmed/canonical state".into(),
            "caller-provided node/runtime identity is not independently proven by these local inputs".into(),
            "StartBlock state writes/no-op branches are modeled, but internal system-call receipt/gas accounting and ordinary Arbitrum transaction semantics require separate live-driver gates".into(),
        ],
    }
}

#[cfg(test)]
pub(crate) mod tests {
    use super::*;
    use crate::{
        arbos::{
            history_storage_slot, HistoryEvidenceOrigin, Origin, HISTORY_STORAGE_ACCOUNT,
            HISTORY_STORAGE_CODE_HASH, NITRO_V3_12_1_INTERNAL_TX_SHA256, START_BLOCK_SELECTOR,
            TARGET_NITRO_CLIENT_VERSION,
        },
        pricing::SingleGasConstraint,
    };

    fn u256_word(n: U256) -> B256 {
        B256::from(n)
    }
    fn add_word(
        words: &mut Vec<ParentStateWord>,
        owner: Address,
        slot: B256,
        value: B256,
        number: u64,
        hash: B256,
    ) {
        words.push(ParentStateWord {
            owner,
            slot,
            value,
            anchor_number: number,
            anchor_hash: hash,
        });
    }

    pub(crate) fn complete_input() -> StartBlockOverlayInput {
        let parent_number = 100;
        let parent_hash = B256::repeat_byte(0x11);
        let child_hash = B256::repeat_byte(0x22);
        let parent_timestamp = 1_000;
        let child_timestamp = 1_005;
        let arbos_owner = addr(ARBOS_STATE_ACCOUNT);
        let history_owner = addr(HISTORY_STORAGE_ACCOUNT);
        let mut words = Vec::new();
        let mut add = |slot, value| {
            add_word(
                &mut words,
                arbos_owner,
                slot,
                value,
                parent_number,
                parent_hash,
            )
        };
        add(
            crate::arbos::arbos_storage_slot(0, 0),
            u256_word(U256::from(61)),
        );
        add(crate::arbos::arbos_storage_slot(0, 1), B256::ZERO);
        add(crate::arbos::arbos_storage_slot(0, 2), B256::ZERO);
        add(
            crate::arbos::arbos_storage_slot(6, 0),
            u256_word(U256::from(50)),
        );
        add(
            crate::pricing_layout::arbos_nested_storage_slot(&[&[2u8], &[0u8]], 0),
            u256_word(U256::from(2)),
        );
        add(
            crate::pricing_layout::arbos_nested_storage_slot(&[&[2u8], &[0u8]], 1),
            u256_word(U256::from(2)),
        );
        add(
            crate::pricing_layout::arbos_nested_storage_slot(&[&[1u8], &[1u8]], 0),
            B256::ZERO,
        );
        add(
            crate::pricing_layout::arbos_nested_storage_slot(&[&[1u8], &[0u8]], 0),
            u256_word(U256::from(1)),
        );
        add(
            crate::pricing_layout::arbos_nested_storage_slot(&[&[1u8]], 2),
            u256_word(U256::from(100)),
        );
        add(
            crate::pricing_layout::arbos_nested_storage_slot(&[&[1u8]], 3),
            u256_word(U256::from(100)),
        );
        let index = 0u64.to_be_bytes();
        for (offset, value) in [(0, 1), (1, 1), (2, 0)] {
            add(
                crate::pricing_layout::arbos_nested_storage_slot(&[&[1u8], &[0u8], &index], offset),
                u256_word(U256::from(value)),
            );
        }
        let history_slot = history_storage_slot(parent_number);
        words.push(ParentStateWord {
            owner: history_owner,
            slot: history_slot,
            value: B256::repeat_byte(0x33),
            anchor_number: parent_number,
            anchor_hash: parent_hash,
        });

        let data = {
            let mut d = START_BLOCK_SELECTOR.to_vec();
            for n in [7u64, 51, 101, 5] {
                d.extend_from_slice(&U256::from(n).to_be_bytes::<32>());
            }
            d
        };
        let raw = {
            let chain = [0x12, 0x37];
            let mut tx = vec![crate::arbos::INTERNAL_CHAIN_TYPE];
            tx.extend(rlp_list(&[rlp_bytes(&chain), rlp_bytes(&data)]));
            tx
        };
        let raw_hex = format!("0x{}", alloy_primitives::hex::encode(&raw));
        let calldata = format!("0x{}", alloy_primitives::hex::encode(&data));
        let history_code_hash = B256::from_slice(
            &alloy_primitives::hex::decode(HISTORY_STORAGE_CODE_HASH.trim_start_matches("0x"))
                .unwrap(),
        );
        StartBlockOverlayInput {
            schema: OVERLAY_SCHEMA.into(),
            chain_id: Some(CHAIN_ID),
            parent_header: HeaderEvidence {
                number: parent_number,
                hash: parent_hash,
                parent_hash: Some(B256::repeat_byte(0x10)),
                timestamp: parent_timestamp,
            },
            child_header: ChildHeaderEvidence {
                number: parent_number + 1,
                hash: Some(child_hash),
                parent_hash: Some(parent_hash),
                timestamp: child_timestamp,
            },
            l1_base_fee_wei: Some(U256::from(7)),
            raw_internal_tx: raw_hex,
            system_step: StepInput {
                origin: Origin::FeedInternal0x6a,
                feed_ordinal: Some(0),
                parent_hash,
                block_number: 101,
                chain_type: 0x6a,
                target: crate::arbos::START_BLOCK_TARGET.parse().unwrap(),
                calldata,
                canonical_source: None,
                state_patch: Vec::new(),
            },
            history: HistoryOnlyInput {
                client_version: TARGET_NITRO_CLIENT_VERSION.into(),
                nitro_internal_tx_sha256: B256::from_slice(
                    &alloy_primitives::hex::decode(NITRO_V3_12_1_INTERNAL_TX_SHA256).unwrap(),
                ),
                geth_protocol_params_sha256: B256::from_slice(
                    &alloy_primitives::hex::decode(crate::arbos::GETH_HISTORY_PARAMS_SHA256)
                        .unwrap(),
                ),
                arbos_version: 61,
                block_number: 101,
                block_parent_hash: parent_hash,
                parent_state_anchor_number: parent_number,
                parent_state_anchor_hash: parent_hash,
                history_storage_owner: history_owner,
                history_storage_code_hash: history_code_hash,
                history_slot,
                history_pre_value: B256::repeat_byte(0x33),
                evidence_origin: HistoryEvidenceOrigin::CanonicalParentStateRead,
            },
            history_code: ParentCodeEvidence {
                owner: history_owner,
                code_hash: history_code_hash,
                anchor_number: parent_number,
                anchor_hash: parent_hash,
            },
            l1_history: L1BlockHistoryInput {
                schema: "feed_arbos61_l1_block_history_input.v1".into(),
                arbos_version: Some(61),
                start_block_l1_number: Some(51),
                l1_header_number: Some(51),
                parent_l2_number: Some(parent_number),
                parent_l2_hash: Some(parent_hash),
                parent_state_anchor_number: Some(parent_number),
                parent_state_anchor_hash: Some(parent_hash),
                parent_next_l1_number: Some(50),
                physical_owner: Some(arbos_owner),
            },
            pricing: PricingInput {
                schema: "feed_arbos_pricing_input.v1".into(),
                arbos_version: Some(61),
                parent_state_anchor_hash: Some(parent_hash),
                time_passed: Some(5),
                minimum_base_fee_wei: Some(U256::from(100)),
                multi_constraints_len: Some(0),
                single_constraints_len: Some(1),
                single_constraints: Some(vec![SingleGasConstraint {
                    target: 1,
                    backlog: 0,
                    adjustment_window: 1,
                }]),
                legacy_state: None,
            },
            parent_base_fee_wei: Some(U256::from(100)),
            retryable_empty: RetryableQueueEmptyInput {
                schema: "feed_arbos61_retryable_empty_input.v1".into(),
                arbos_version: Some(61),
                physical_owner: Some(arbos_owner),
                parent_state_anchor_number: Some(parent_number),
                parent_state_anchor_hash: Some(parent_hash),
                next_put_offset: Some(2),
                next_get_offset: Some(2),
            },
            retryable_head: None,
            upgrade_noop: UpgradeNoopInput {
                schema: "feed_arbos61_upgrade_noop_input.v1".into(),
                arbos_version: Some(61),
                physical_owner: Some(arbos_owner),
                parent_state_anchor_number: Some(parent_number),
                parent_state_anchor_hash: Some(parent_hash),
                current_l2_header_number: Some(101),
                current_l2_header_hash: Some(child_hash),
                current_l2_parent_hash: Some(parent_hash),
                current_l2_timestamp: Some(child_timestamp),
                scheduled_upgrade_version: Some(0),
                scheduled_upgrade_timestamp: Some(0),
            },
            parent_state_words: words,
        }
    }

    #[test]
    fn fully_gated_components_apply_only_to_isolated_clone() {
        let input = complete_input();
        let before = input
            .parent_state_words
            .iter()
            .map(|w| (w.owner, w.slot, w.value))
            .collect::<Vec<_>>();
        let out = build_start_block_overlay(&input);
        assert_eq!(
            out.status, "COMPONENTS_COMPOSED_ISOLATED_NOT_QUALIFIED",
            "{:?}",
            out.blockers
        );
        assert!(out.component_complete && out.full_system_transition_complete);
        assert!(out.supported_start_block_transition && out.system_prefix_gate.eligible);
        assert!(!out.ordinary_arbitrum_transaction_semantics_complete && !out.qualified);
        assert!(!out.canonical_state_committed && out.parent_snapshot_unchanged);
        let overlay = out.overlay.unwrap();
        assert!(overlay.iter().any(
            |w| w.owner == addr(HISTORY_STORAGE_ACCOUNT) && w.value == B256::repeat_byte(0x11)
        ));
        assert_eq!(
            input
                .parent_state_words
                .iter()
                .map(|w| (w.owner, w.slot, w.value))
                .collect::<Vec<_>>(),
            before
        );
    }

    #[test]
    fn overlay_accepts_nonempty_queue_only_when_live_head_cannot_reap() {
        let mut input = complete_input();
        let parent_number = input.parent_header.number;
        let parent_hash = input.parent_header.hash;
        let owner = addr(ARBOS_STATE_ACCOUNT);
        let put_slot = crate::pricing_layout::arbos_nested_storage_slot(&[&[2u8], &[0u8]], 0);
        let get_slot = crate::pricing_layout::arbos_nested_storage_slot(&[&[2u8], &[0u8]], 1);
        let head_offset = 2u64;
        let ticket = B256::repeat_byte(0x71);
        let head_slot =
            crate::pricing_layout::arbos_nested_storage_slot(&[&[2u8], &[0u8]], head_offset);
        let timeout_slot =
            crate::pricing_layout::arbos_nested_storage_slot(&[&[2u8], ticket.as_slice()], 5);
        let windows_slot =
            crate::pricing_layout::arbos_nested_storage_slot(&[&[2u8], ticket.as_slice()], 6);
        let set_word = |slot: B256, value: B256, input: &mut StartBlockOverlayInput| {
            input
                .parent_state_words
                .iter_mut()
                .find(|w| w.slot == slot)
                .unwrap()
                .value = value;
        };
        set_word(put_slot, word_u64(3), &mut input);
        set_word(get_slot, word_u64(head_offset), &mut input);
        input.parent_state_words.push(ParentStateWord {
            owner,
            slot: head_slot,
            value: ticket,
            anchor_number: parent_number,
            anchor_hash: parent_hash,
        });
        input.parent_state_words.push(ParentStateWord {
            owner,
            slot: timeout_slot,
            value: word_u64(input.child_header.timestamp),
            anchor_number: parent_number,
            anchor_hash: parent_hash,
        });
        input.parent_state_words.push(ParentStateWord {
            owner,
            slot: windows_slot,
            value: word_u64(2),
            anchor_number: parent_number,
            anchor_hash: parent_hash,
        });
        input.retryable_empty.next_put_offset = Some(3);
        input.retryable_empty.next_get_offset = Some(head_offset);
        input.retryable_head = Some(RetryableHeadReaperInput {
            schema: "feed_arbos61_retryable_head_input.v1".into(),
            chain_id: CHAIN_ID,
            client_version: TARGET_NITRO_CLIENT_VERSION.into(),
            arbos_version: Some(crate::system_noop_gates::AnchoredStorageWord {
                value: word_u64(61),
                owner,
                slot: crate::arbos::arbos_storage_slot(0, 0),
                anchor_number: parent_number,
                anchor_hash: parent_hash,
            }),
            anchor_number: parent_number,
            anchor_hash: parent_hash,
            next_put: Some(crate::system_noop_gates::AnchoredStorageWord {
                value: word_u64(3),
                owner,
                slot: put_slot,
                anchor_number: parent_number,
                anchor_hash: parent_hash,
            }),
            next_get: Some(crate::system_noop_gates::AnchoredStorageWord {
                value: word_u64(head_offset),
                owner,
                slot: get_slot,
                anchor_number: parent_number,
                anchor_hash: parent_hash,
            }),
            queue_head_ticket: Some(crate::system_noop_gates::AnchoredStorageWord {
                value: ticket,
                owner,
                slot: head_slot,
                anchor_number: parent_number,
                anchor_hash: parent_hash,
            }),
            ticket_timeout: Some(crate::system_noop_gates::AnchoredStorageWord {
                value: word_u64(input.child_header.timestamp),
                owner,
                slot: timeout_slot,
                anchor_number: parent_number,
                anchor_hash: parent_hash,
            }),
            timeout_windows_left: Some(crate::system_noop_gates::AnchoredStorageWord {
                value: word_u64(2),
                owner,
                slot: windows_slot,
                anchor_number: parent_number,
                anchor_hash: parent_hash,
            }),
            l2_header_number: Some(input.child_header.number),
            l2_header_hash: input.child_header.hash,
            l2_header_parent_hash: Some(parent_hash),
            l2_header_timestamp: Some(input.child_header.timestamp),
        });

        let out = build_start_block_overlay(&input);
        assert_eq!(
            out.status, "COMPONENTS_COMPOSED_ISOLATED_NOT_QUALIFIED",
            "{:?}",
            out.blockers
        );
        assert!(out.component_complete && !out.qualified);
        assert!(!out.writes.iter().any(|w| w.component == "retryable_reap"));

        let mut expired = input;
        let expired_timeout = word_u64(expired.child_header.timestamp - 1);
        expired
            .parent_state_words
            .iter_mut()
            .find(|w| w.slot == timeout_slot)
            .unwrap()
            .value = expired_timeout;
        expired
            .retryable_head
            .as_mut()
            .unwrap()
            .ticket_timeout
            .as_mut()
            .unwrap()
            .value = expired_timeout;
        let out = build_start_block_overlay(&expired);
        assert_eq!(out.status, "BLOCKED_RETRYABLE_REAP");
        assert!(out.overlay.is_none() && out.writes.is_empty());
    }

    #[test]
    fn canonical_header_generated_tx0_is_derived_and_never_misrepresented_as_feed_item() {
        let mut input = complete_input();
        input.system_step.origin = Origin::CanonicalHeaderGenerated;
        input.system_step.feed_ordinal = None;
        input.system_step.canonical_source = None;
        input.raw_internal_tx.clear();
        let out = build_start_block_overlay(&input);
        assert_eq!(
            out.status, "COMPONENTS_COMPOSED_ISOLATED_NOT_QUALIFIED",
            "{:?}",
            out.blockers
        );
        assert!(out.component_complete && !out.qualified && !out.canonical_state_committed);
        assert!(out.overlay.is_some());
        assert!(out
            .writes
            .iter()
            .any(|w| w.component == "eip2935_parent_hash"));

        input.raw_internal_tx = "0x6a".into();
        let bad_feed_masquerade = build_start_block_overlay(&input);
        assert_eq!(
            bad_feed_masquerade.status,
            "REJECTED_CANONICAL_STARTBLOCK_PROVENANCE"
        );
        assert!(!bad_feed_masquerade.component_complete && bad_feed_masquerade.overlay.is_none());
    }

    #[test]
    fn canonical_header_generated_startblock_accepts_unknown_child_hash() {
        let mut input = complete_input();
        input.system_step.origin = Origin::CanonicalHeaderGenerated;
        input.system_step.feed_ordinal = None;
        input.system_step.canonical_source = None;
        input.raw_internal_tx.clear();
        input.child_header.hash = None;
        input.upgrade_noop.current_l2_header_hash = None;
        let out = build_start_block_overlay(&input);
        assert_eq!(
            out.status, "COMPONENTS_COMPOSED_ISOLATED_NOT_QUALIFIED",
            "{:?}",
            out.blockers
        );
        assert!(out.component_complete && !out.qualified && out.overlay.is_some());
    }

    #[test]
    fn missing_parent_word_due_upgrade_and_bad_feed_leave_snapshot_unmodified() {
        let mut missing = complete_input();
        missing.parent_state_words.retain(|w| {
            w.slot != crate::pricing_layout::arbos_nested_storage_slot(&[&[2u8], &[0u8]], 1)
        });
        let original = missing
            .parent_state_words
            .iter()
            .map(|w| w.value)
            .collect::<Vec<_>>();
        let out = build_start_block_overlay(&missing);
        assert_eq!(out.status, "BLOCKED_RETRYABLE_QUEUE");
        assert!(out.overlay.is_none() && out.writes.is_empty());
        assert_eq!(
            missing
                .parent_state_words
                .iter()
                .map(|w| w.value)
                .collect::<Vec<_>>(),
            original
        );

        let mut due = complete_input();
        due.upgrade_noop.scheduled_upgrade_version = Some(62);
        due.upgrade_noop.scheduled_upgrade_timestamp = Some(1_005);
        due.parent_state_words
            .iter_mut()
            .find(|w| w.slot == crate::arbos::arbos_storage_slot(0, 1))
            .unwrap()
            .value = u256_word(U256::from(62));
        due.parent_state_words
            .iter_mut()
            .find(|w| w.slot == crate::arbos::arbos_storage_slot(0, 2))
            .unwrap()
            .value = u256_word(U256::from(1_005));
        let out = build_start_block_overlay(&due);
        assert_eq!(out.status, "BLOCKED_UPGRADE_GATE");
        assert!(out.overlay.is_none());

        let mut bad_feed = complete_input();
        bad_feed.chain_id = Some(42161);
        assert_eq!(
            build_start_block_overlay(&bad_feed).status,
            "REJECTED_CHAIN_ID"
        );
    }

    #[test]
    fn read_plan_contains_same_anchor_queue_upgrade_pricing_and_history_inputs() {
        let parent_hash = B256::repeat_byte(0x11);
        let plan = parent_read_plan(100, parent_hash, Some(1));
        assert!(plan.iter().any(|r| r.path == "TimeoutQueue.nextPutOffset"));
        assert!(plan.iter().any(|r| r.path == "upgradeTimestamp"));
        assert!(plan.iter().any(|r| r.path == "gasConstraints[0].backlog"));
        assert!(plan
            .iter()
            .any(|r| r.domain == "history_storage" && r.path == "deployed_code_hash"));
        assert!(plan
            .iter()
            .all(|r| r.anchor_number == 100 && r.anchor_hash == parent_hash));
        let executable = build_parent_read_plan(100, parent_hash, Some(2));
        assert_eq!(executable.method, "eth_getProof");
        assert!(executable.require_canonical && executable.no_rpc_performed);
        assert_eq!(executable.account_requests.len(), 2);
        assert!(executable
            .account_requests
            .iter()
            .any(|a| a.owner == addr(HISTORY_STORAGE_ACCOUNT) && a.includes_code_hash));
        let ticket = B256::repeat_byte(0x71);
        let mut staged = executable.clone();
        add_retryable_head_read_stage(&mut staged, Some(0x64f9), None).unwrap();
        assert!(staged
            .logical_reads
            .iter()
            .any(|r| r.path.contains("offset=25849")));
        add_retryable_head_read_stage(&mut staged, Some(0x64f9), Some(ticket)).unwrap();
        assert!(staged
            .logical_reads
            .iter()
            .any(|r| r.path.ends_with(".timeout")));
        assert!(staged
            .logical_reads
            .iter()
            .any(|r| r.path.ends_with(".timeoutWindowsLeft")));
        assert!(staged
            .logical_reads
            .iter()
            .all(|r| r.anchor_hash == parent_hash));
        assert_eq!(
            executable
                .logical_reads
                .iter()
                .filter(|r| r.domain == "pricing")
                .count()
                + 1,
            15
        ); // add ArbOS version slot
    }
}
