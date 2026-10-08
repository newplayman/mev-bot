//! Isolated Nitro v3.12.1 / ArbOS 61 `RecordNewL1Block` state transition.
//!
//! This computes only the ArbOS L1 blockhash ring writes from the exact
//! `startBlock` L1 number, parent L2 hash and proven parent `nextL1BlockNumber`.
//! It does not apply state or qualify the encompassing startBlock transition.

use alloy_primitives::{keccak256, Address, B256, U256};
use serde::{Deserialize, Serialize};

pub const ARBOS_VERSION: u64 = 61;
pub const BLOCKHASHES_SUBSPACE: u8 = 6;
pub const BLOCKHASH_RING: u64 = 256;
pub const STORAGE_SOURCE_SHA256: &str =
    "215365ed7a172c6d5057d4affe8c76f48515452b4e81c96aa80036e1a9865b85";
pub const BLOCKHASH_SOURCE_SHA256: &str =
    "3c70cec4d47a9cd744152ad6c4dfc43536b698cd0170cf0bde66570e14432ec8";
pub const INTERNAL_TX_SOURCE_SHA256: &str =
    "c48800495c1d4fa564c10948ea753b66be9ef47baf2c592064eb2ae01b96110a";
pub const BLOCK_PROCESSOR_SOURCE_SHA256: &str =
    "1a847ed646a64f8df933d44dcce75f7dd062890363927739395f077cd906ac34";
pub const ARBOS_STATE_OWNER: &str = "0xa4b05fffffffffffffffffffffffffffffffffff";

#[derive(Clone, Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct L1BlockHistoryInput {
    pub schema: String,
    pub arbos_version: Option<u64>,
    /// L1 number encoded in the canonical typed `startBlock` transaction.
    pub start_block_l1_number: Option<u64>,
    /// L1Info block number from the canonical block-building context. This is
    /// an L1 height, never the L1 timestamp or L2 header number.
    pub l1_header_number: Option<u64>,
    /// Parent L2 header number/hash used by StartBlock's EVM GetHash(n-1).
    pub parent_l2_number: Option<u64>,
    pub parent_l2_hash: Option<B256>,
    /// Exact same parent-L2-hash anchor as the parent state snapshot.
    pub parent_state_anchor_number: Option<u64>,
    pub parent_state_anchor_hash: Option<B256>,
    /// `Blockhashes().L1BlockNumber()`: next L1 number not yet recorded.
    pub parent_next_l1_number: Option<u64>,
    pub physical_owner: Option<Address>,
}

#[derive(Clone, Debug, Serialize, PartialEq, Eq)]
pub struct L1HistoryWrite {
    pub field: String,
    pub physical_owner: Address,
    pub physical_slot: B256,
    pub before: Option<B256>,
    pub after: B256,
    pub source_refs: Vec<String>,
}

#[derive(Clone, Debug, Serialize, PartialEq, Eq)]
pub struct L1BlockHistoryOutput {
    pub schema: &'static str,
    pub status: String,
    pub parent_anchor_number: Option<u64>,
    pub parent_anchor_hash: Option<B256>,
    pub old_next_l1_number: Option<u64>,
    pub new_next_l1_number: Option<u64>,
    pub writes: Vec<L1HistoryWrite>,
    pub source_bindings: Vec<String>,
    pub blockers: Vec<String>,
    pub applied: bool,
    pub qualified: bool,
}

fn blockhashes_slot(offset: u64) -> B256 {
    crate::arbos::arbos_storage_slot(BLOCKHASHES_SUBSPACE, offset)
}

fn write(
    field: String,
    owner: Address,
    offset: u64,
    before: Option<B256>,
    after: B256,
) -> L1HistoryWrite {
    L1HistoryWrite {
        field,
        physical_owner: owner,
        physical_slot: blockhashes_slot(offset),
        before,
        after,
        source_refs: vec![
            format!("Nitro v3.12.1 arbos/blockhash/blockhash.go SHA256 {BLOCKHASH_SOURCE_SHA256}"),
            format!("Nitro v3.12.1 arbos/storage/storage.go SHA256 {STORAGE_SOURCE_SHA256}"),
            format!("Nitro v3.12.1 arbos/internal_tx.go SHA256 {INTERNAL_TX_SOURCE_SHA256}"),
        ],
    }
}

/// Compute the bounded v61 `RecordNewL1Block` writes without mutating a
/// canonical mirror. Each skipped L1 block hash is the source-defined Keccak
/// of `(parentL2Hash || littleEndianU64(skippedL1Number))`.
pub fn compute_l1_block_history(input: &L1BlockHistoryInput) -> L1BlockHistoryOutput {
    let mut out = L1BlockHistoryOutput {
        schema: "feed_arbos61_l1_block_history_delta.v1",
        status: "BLOCKED_MISSING_INPUTS".into(),
        parent_anchor_number: input.parent_state_anchor_number,
        parent_anchor_hash: input.parent_state_anchor_hash,
        old_next_l1_number: input.parent_next_l1_number,
        new_next_l1_number: None,
        writes: Vec::new(),
        source_bindings: vec![
            format!("Nitro v3.12.1 blockhash.go SHA256 {BLOCKHASH_SOURCE_SHA256}"),
            format!("Nitro v3.12.1 internal_tx.go SHA256 {INTERNAL_TX_SOURCE_SHA256}"),
            format!("Nitro v3.12.1 block_processor.go SHA256 {BLOCK_PROCESSOR_SOURCE_SHA256}"),
            format!("Nitro v3.12.1 storage.go SHA256 {STORAGE_SOURCE_SHA256}"),
        ],
        blockers: Vec::new(),
        applied: false,
        qualified: false,
    };
    if input.schema != "feed_arbos61_l1_block_history_input.v1" {
        out.status = "REJECTED_SCHEMA".into();
        out.blockers.push("unsupported input schema".into());
        return out;
    }
    if input.arbos_version != Some(ARBOS_VERSION) {
        out.status = "BLOCKED_ARBOS_VERSION_UNKNOWN_OR_UNSUPPORTED".into();
        out.blockers
            .push("requires parent-state ArbOS version 61; other versions are not modeled".into());
        return out;
    }
    let (
        Some(l1_number),
        Some(l1_header_number),
        Some(parent_l2_number),
        Some(parent_l2_hash),
        Some(anchor_number),
        Some(anchor_hash),
        Some(old_next),
        Some(owner),
    ) = (
        input.start_block_l1_number,
        input.l1_header_number,
        input.parent_l2_number,
        input.parent_l2_hash,
        input.parent_state_anchor_number,
        input.parent_state_anchor_hash,
        input.parent_next_l1_number,
        input.physical_owner,
    )
    else {
        out.blockers.push("requires canonical startBlock L1 number, L1Info header number, parent L2 header hash/number, same-anchor parent nextL1Number and physical owner".into());
        return out;
    };
    if owner
        != ARBOS_STATE_OWNER
            .parse::<Address>()
            .expect("static address")
    {
        out.status = "REJECTED_OWNER".into();
        out.blockers.push("ArbOS storage owner mismatch".into());
        return out;
    }
    if anchor_hash != parent_l2_hash || anchor_number != parent_l2_number {
        out.status = "REJECTED_PARENT_ANCHOR".into();
        out.blockers
            .push("parent state anchor must equal the L2 parent header number and hash".into());
        return out;
    }
    if l1_number != l1_header_number {
        out.status = "REJECTED_L1_CONTEXT".into();
        out.blockers
            .push("startBlock L1 number differs from the L1Info header number".into());
        return out;
    }
    // internal_tx.go calls RecordNewL1Block only when the startBlock L1
    // number is strictly greater than the stored next number.
    if l1_number <= old_next {
        out.status = "COMPUTED_NOOP_L1_NOT_ADVANCED".into();
        out.new_next_l1_number = Some(old_next);
        return out;
    }
    // v61 records l1BlockNumber-1, then stores number+1. Reject the uint64
    // wrap edge rather than relying on Go wraparound in malformed context.
    let Some(record_number) = l1_number.checked_sub(1) else {
        out.status = "REJECTED_L1_NUMBER_UNDERFLOW".into();
        out.blockers
            .push("cannot subtract one from startBlock L1 number".into());
        return out;
    };
    let Some(next_after) = record_number.checked_add(1) else {
        out.status = "REJECTED_L1_NUMBER_OVERFLOW".into();
        out.blockers
            .push("recorded L1 number plus one overflows uint64".into());
        return out;
    };
    if old_next > u64::MAX - BLOCKHASH_RING {
        out.status = "REJECTED_UINT64_WRAP_REGION".into();
        out.blockers.push("Go's source expression nextNumber+256 wraps in this uint64 region; this diagnostic refuses ambiguous wrap behavior".into());
        return out;
    }

    let owner = owner;
    let mut next = old_next;
    if next.saturating_add(BLOCKHASH_RING) < record_number {
        next = record_number - BLOCKHASH_RING;
    }
    // Source loop has at most 255 filler writes after its ring-window clamp.
    let mut filler_count = 0u64;
    while next.checked_add(1).is_some_and(|n| n < record_number) {
        next += 1;
        filler_count += 1;
        if filler_count > BLOCKHASH_RING - 1 {
            out.status = "REJECTED_UNBOUNDED_GAP".into();
            out.blockers
                .push("L1 history gap exceeded source-derived 255 filler-write bound".into());
            out.writes.clear();
            return out;
        }
        let mut preimage = Vec::with_capacity(40);
        preimage.extend_from_slice(parent_l2_hash.as_slice());
        preimage.extend_from_slice(&next.to_le_bytes());
        let synthetic_hash = keccak256(preimage);
        out.writes.push(write(
            format!("l1_block_hashes[{next}]_synthetic_gap_fill"),
            owner,
            1 + next % BLOCKHASH_RING,
            None,
            synthetic_hash,
        ));
    }
    out.writes.push(write(
        format!("l1_block_hashes[{record_number}]"),
        owner,
        1 + record_number % BLOCKHASH_RING,
        None,
        parent_l2_hash,
    ));
    out.writes.push(write(
        "next_l1_block_number".into(),
        owner,
        0,
        Some(B256::from(U256::from(old_next))),
        B256::from(U256::from(next_after)),
    ));
    out.status = "COMPUTED_L1_BLOCK_HISTORY_DIAGNOSTIC_DELTA".into();
    out.new_next_l1_number = Some(next_after);
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    fn input(l1: u64, old_next: u64) -> L1BlockHistoryInput {
        let parent_hash = B256::repeat_byte(0x42);
        L1BlockHistoryInput {
            schema: "feed_arbos61_l1_block_history_input.v1".into(),
            arbos_version: Some(61),
            start_block_l1_number: Some(l1),
            l1_header_number: Some(l1),
            parent_l2_number: Some(100),
            parent_l2_hash: Some(parent_hash),
            parent_state_anchor_number: Some(100),
            parent_state_anchor_hash: Some(parent_hash),
            parent_next_l1_number: Some(old_next),
            physical_owner: Some(ARBOS_STATE_OWNER.parse().unwrap()),
        }
    }

    #[test]
    fn records_new_l1_height_and_updates_counter() {
        let out = compute_l1_block_history(&input(51, 50));
        assert_eq!(out.status, "COMPUTED_L1_BLOCK_HISTORY_DIAGNOSTIC_DELTA");
        assert_eq!(out.new_next_l1_number, Some(51));
        assert_eq!(out.writes.len(), 2);
        assert_eq!(out.writes[0].field, "l1_block_hashes[50]");
        assert_eq!(
            out.writes[0].physical_slot,
            crate::arbos::arbos_storage_slot(6, 51)
        );
        assert_eq!(out.writes[0].after, B256::repeat_byte(0x42));
        assert_eq!(out.writes[1].field, "next_l1_block_number");
        assert_eq!(
            out.writes[1].after,
            B256::left_padding_from(&51u64.to_be_bytes())
        );
        assert!(!out.applied && !out.qualified);
    }

    #[test]
    fn equal_or_older_l1_height_is_a_source_defined_noop() {
        for l1 in [50, 49] {
            let out = compute_l1_block_history(&input(l1, 50));
            assert_eq!(out.status, "COMPUTED_NOOP_L1_NOT_ADVANCED");
            assert_eq!(out.new_next_l1_number, Some(50));
            assert!(out.writes.is_empty());
        }
    }

    #[test]
    fn skipped_heights_fill_at_most_the_ring_window() {
        let parent_hash = B256::repeat_byte(0x42);
        let out = compute_l1_block_history(&input(54, 50));
        assert_eq!(out.writes.len(), 4); // fillers 51,52 plus record 53 and counter
        let mut preimage = parent_hash.as_slice().to_vec();
        preimage.extend_from_slice(&51u64.to_le_bytes());
        assert_eq!(out.writes[0].after, keccak256(preimage));
        assert_eq!(
            out.writes[0].after,
            "0x6652484e75a6bd34da62bf2b7a038365f8ae9de3ccd01047fdbbae962a986581"
                .parse::<B256>()
                .unwrap()
        );
        assert_eq!(
            out.writes[0].physical_slot,
            crate::arbos::arbos_storage_slot(6, 52)
        );
        let bounded = compute_l1_block_history(&input(10_000, 1));
        assert!(bounded.writes.len() <= 257);
        assert_eq!(bounded.new_next_l1_number, Some(10_000));
    }

    #[test]
    fn mismatched_l1_context_parent_anchor_or_version_is_rejected() {
        let mut bad = input(51, 50);
        bad.l1_header_number = Some(52);
        assert_eq!(compute_l1_block_history(&bad).status, "REJECTED_L1_CONTEXT");
        let mut bad = input(51, 50);
        bad.parent_state_anchor_number = Some(99);
        assert_eq!(
            compute_l1_block_history(&bad).status,
            "REJECTED_PARENT_ANCHOR"
        );
        let mut bad = input(51, 50);
        bad.arbos_version = None;
        assert_eq!(
            compute_l1_block_history(&bad).status,
            "BLOCKED_ARBOS_VERSION_UNKNOWN_OR_UNSUPPORTED"
        );
        let mut missing = input(51, 50);
        missing.parent_next_l1_number = None;
        assert_eq!(
            compute_l1_block_history(&missing).status,
            "BLOCKED_MISSING_INPUTS"
        );
    }

    #[test]
    fn source_uint64_wrap_boundary_fails_closed() {
        let edge = u64::MAX - BLOCKHASH_RING + 1;
        let out = compute_l1_block_history(&input(edge + 1, edge));
        assert_eq!(out.status, "REJECTED_UINT64_WRAP_REGION");
        assert!(out.writes.is_empty());
    }
}
