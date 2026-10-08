//! Exact parent-state slot locators for the ArbOS 61 L2 pricing branch gate.
//!
//! This module constructs a bounded `eth_getProof` request template only. It
//! performs no RPC and does not validate a proof or infer state values.

use crate::arbos::{
    ARBOS_STATE_ACCOUNT, NITRO_V3_12_1_ARBOSSTATE_SHA256, NITRO_V3_12_1_L2PRICING_SHA256,
    NITRO_V3_12_1_STORAGE_SHA256,
};
use alloy_primitives::{keccak256, B256, U256};
use serde::{Deserialize, Serialize};

pub const VECTOR_SOURCE_SHA256: &str =
    "2924271cee8b3ff5cc71efaad63f3ed1db274d310276b0d7161fd2df499a8784";
pub const MAX_INITIAL_PROOF_SLOTS: usize = 9;

#[derive(Clone, Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct PricingSnapshotAnchor {
    pub block_number: u64,
    pub block_hash: B256,
}

#[derive(Clone, Debug, Serialize, PartialEq, Eq)]
pub struct PricingSlotRequest {
    pub field: String,
    pub slot: B256,
    pub value_type: String,
    pub source_refs: Vec<String>,
}

#[derive(Clone, Debug, Serialize, PartialEq, Eq)]
pub struct HashBlockSelector {
    pub block_hash: B256,
    pub require_canonical: bool,
}

#[derive(Clone, Debug, Serialize, PartialEq, Eq)]
pub struct PricingProofPlan {
    pub schema: &'static str,
    pub chain_id: u64,
    pub owner: String,
    pub parent_anchor_number: u64,
    pub parent_anchor_hash: B256,
    pub method: &'static str,
    pub block_selector: HashBlockSelector,
    pub slots: Vec<PricingSlotRequest>,
    pub storage_keys: Vec<B256>,
    pub no_rpc_performed: bool,
    pub proof_verification_required: bool,
    pub followup_when_multi_len_nonzero: String,
    pub followup_when_multi_len_zero_single_nonzero: String,
    pub source_bindings: Vec<String>,
}

fn storage_key(parent: &[u8], id: &[u8]) -> Vec<u8> {
    let mut input = Vec::with_capacity(parent.len() + id.len());
    input.extend_from_slice(parent);
    input.extend_from_slice(id);
    keccak256(input).as_slice().to_vec()
}

fn map_storage_slot(key_space: &[u8], offset: u64) -> B256 {
    let key = U256::from(offset).to_be_bytes::<32>();
    let mut preimage = Vec::with_capacity(key_space.len() + 31);
    preimage.extend_from_slice(key_space);
    preimage.extend_from_slice(&key[..31]);
    let prefix = keccak256(preimage);
    let mut slot = [0u8; 32];
    slot[..31].copy_from_slice(&prefix.as_slice()[..31]);
    slot[31] = key[31];
    B256::from(slot)
}

/// Resolve a nested ArbOS storage space and its numeric slot using the target
/// `Storage.OpenSubStorage`/`mapAddress` definitions.
pub fn arbos_nested_storage_slot(subspaces: &[&[u8]], offset: u64) -> B256 {
    let mut key_space = Vec::new();
    for id in subspaces {
        key_space = storage_key(&key_space, id);
    }
    map_storage_slot(&key_space, offset)
}

fn refs(paths: &[&str]) -> Vec<String> {
    paths.iter().map(|s| (*s).to_string()).collect()
}

fn make_slot(field: &str, slot: B256, value_type: &str, sources: &[&str]) -> PricingSlotRequest {
    PricingSlotRequest {
        field: field.into(),
        slot,
        value_type: value_type.into(),
        source_refs: refs(sources),
    }
}

/// Construct the first bounded query that selects the actual v61 pricing
/// branch and provides all fixed inputs for legacy pricing. Dynamic constraint
/// entry slots are intentionally deferred until the two lengths are known.
pub fn branch_selection_proof_plan(
    anchor: &PricingSnapshotAnchor,
) -> Result<PricingProofPlan, String> {
    if anchor.block_number == 0 || anchor.block_hash == B256::ZERO {
        return Err(
            "pricing proof plan requires a nonzero canonical parent number and hash".into(),
        );
    }
    let account = ARBOS_STATE_ACCOUNT;
    let arbosstate_ref = format!("Nitro arbosstate.go SHA256 {NITRO_V3_12_1_ARBOSSTATE_SHA256}");
    let pricing_ref = format!("Nitro l2pricing.go SHA256 {NITRO_V3_12_1_L2PRICING_SHA256}");
    let storage_ref = format!("Nitro storage.go SHA256 {NITRO_V3_12_1_STORAGE_SHA256}");
    let vector_ref = format!("Nitro storage/vector.go SHA256 {VECTOR_SOURCE_SHA256}");
    let root = &[][..];
    let l2 = &[&[1u8][..]][..];
    let gas_vector = &[&[1u8][..], &[0u8][..]][..];
    let multi_vector = &[&[1u8][..], &[1u8][..]][..];
    let slots = vec![
        make_slot(
            "arbos_version",
            arbos_nested_storage_slot(root, 0),
            "uint64_storage_word",
            &[arbosstate_ref.as_str(), storage_ref.as_str()],
        ),
        make_slot(
            "multiGasConstraints.length",
            arbos_nested_storage_slot(multi_vector, 0),
            "uint64_storage_word",
            &[
                pricing_ref.as_str(),
                vector_ref.as_str(),
                storage_ref.as_str(),
            ],
        ),
        make_slot(
            "gasConstraints.length",
            arbos_nested_storage_slot(gas_vector, 0),
            "uint64_storage_word",
            &[
                pricing_ref.as_str(),
                vector_ref.as_str(),
                storage_ref.as_str(),
            ],
        ),
        make_slot(
            "minimum_base_fee_wei",
            arbos_nested_storage_slot(l2, 3),
            "uint256_storage_word",
            &[pricing_ref.as_str(), storage_ref.as_str()],
        ),
        make_slot(
            "speed_limit_per_second",
            arbos_nested_storage_slot(l2, 0),
            "uint64_storage_word",
            &[pricing_ref.as_str(), storage_ref.as_str()],
        ),
        make_slot(
            "gas_backlog",
            arbos_nested_storage_slot(l2, 4),
            "uint64_storage_word",
            &[pricing_ref.as_str(), storage_ref.as_str()],
        ),
        make_slot(
            "pricing_inertia",
            arbos_nested_storage_slot(l2, 5),
            "uint64_storage_word",
            &[pricing_ref.as_str(), storage_ref.as_str()],
        ),
        make_slot(
            "backlog_tolerance",
            arbos_nested_storage_slot(l2, 6),
            "uint64_storage_word",
            &[pricing_ref.as_str(), storage_ref.as_str()],
        ),
        make_slot(
            "base_fee_wei_before_step",
            arbos_nested_storage_slot(l2, 2),
            "uint256_storage_word",
            &[pricing_ref.as_str(), storage_ref.as_str()],
        ),
    ];
    if slots.len() > MAX_INITIAL_PROOF_SLOTS {
        return Err("internal proof plan exceeds its slot budget".into());
    }
    let storage_keys = slots.iter().map(|s| s.slot).collect();
    Ok(PricingProofPlan {
        schema: "feed_arbos61_pricing_proof_plan.v1",
        chain_id: 4663,
        owner: account.into(),
        parent_anchor_number: anchor.block_number,
        parent_anchor_hash: anchor.block_hash,
        method: "eth_getProof",
        block_selector: HashBlockSelector {
            block_hash: anchor.block_hash,
            require_canonical: true,
        },
        slots,
        storage_keys,
        no_rpc_performed: true,
        proof_verification_required: true,
        followup_when_multi_len_nonzero: "read every multiGasConstraints[i] target/backlog/adjustmentWindow/maxWeight/usedResources/resourceWeight(kind); keep each dynamic vector locator unresolved until source-derived element layout is implemented".into(),
        followup_when_multi_len_zero_single_nonzero: "read every gasConstraints[i] target/backlog/adjustmentWindow; keep each dynamic vector locator unresolved until source-derived element layout is implemented".into(),
        source_bindings: vec![
            format!("Nitro l2pricing.go SHA256 {NITRO_V3_12_1_L2PRICING_SHA256}"),
            format!("Nitro arbosstate.go SHA256 {NITRO_V3_12_1_ARBOSSTATE_SHA256}"),
            format!("Nitro storage.go SHA256 {NITRO_V3_12_1_STORAGE_SHA256}"),
            format!("Nitro storage/vector.go SHA256 {VECTOR_SOURCE_SHA256}"),
        ],
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn nested_vector_lengths_and_fixed_fields_match_source_derived_slots() {
        let plan = branch_selection_proof_plan(&PricingSnapshotAnchor {
            block_number: 83_166_108,
            block_hash: B256::from([0x42; 32]),
        })
        .unwrap();
        assert_eq!(plan.chain_id, 4663);
        assert_eq!(plan.owner, ARBOS_STATE_ACCOUNT);
        assert_eq!(plan.method, "eth_getProof");
        assert_eq!(plan.slots.len(), 9);
        assert_eq!(plan.storage_keys.len(), 9);
        assert!(plan.no_rpc_performed && plan.proof_verification_required);
        let slot = |name: &str| plan.slots.iter().find(|s| s.field == name).unwrap().slot;
        assert_eq!(
            slot("arbos_version").to_string(),
            "0x15fed0451499512d95f3ec5a41c878b9de55f21878b5b4e190d4667ec709b400"
        );
        assert_eq!(
            slot("multiGasConstraints.length").to_string(),
            "0x8f7aed2cb8940fe010e349f7f79e53dbe1135ed2431e82b0c90a85943c425700"
        );
        assert_eq!(
            slot("gasConstraints.length").to_string(),
            "0x52232757544c763eb1c1511dc67b97f352c88a089b72a204b89e1c66fc278300"
        );
        assert_eq!(
            slot("minimum_base_fee_wei"),
            crate::arbos::arbos_storage_slot(1, 3)
        );
        assert_eq!(
            slot("base_fee_wei_before_step"),
            crate::arbos::arbos_storage_slot(1, 2)
        );
        assert_eq!(plan.block_selector.block_hash, plan.parent_anchor_hash);
        assert!(plan.block_selector.require_canonical);
    }

    #[test]
    fn invalid_parent_anchor_is_rejected_and_dynamic_reads_remain_unresolved() {
        assert!(branch_selection_proof_plan(&PricingSnapshotAnchor {
            block_number: 0,
            block_hash: B256::from([0x42; 32]),
        })
        .is_err());
        assert!(branch_selection_proof_plan(&PricingSnapshotAnchor {
            block_number: 1,
            block_hash: B256::ZERO,
        })
        .is_err());
        let plan = branch_selection_proof_plan(&PricingSnapshotAnchor {
            block_number: 1,
            block_hash: B256::from([1; 32]),
        })
        .unwrap();
        assert!(plan
            .slots
            .iter()
            .all(|r| r.field.ends_with(".length") || !r.field.contains('[')));
        assert!(plan
            .followup_when_multi_len_nonzero
            .contains("locator unresolved"));
    }
}
