//! Narrow ArbOS 61 system-step no-op gates for startBlock.
//!
//! The upgrade schedule has source-derived fixed slots; retryable emptiness
//! uses source-bound nested queue pointer slots. Both gates decide only their
//! exact no-op condition. Neither applies state or qualifies full startBlock.

use alloy_primitives::{Address, B256};
use serde::{Deserialize, Serialize};

pub const ARBOS_VERSION: u64 = 61;
pub const ARBOS_STATE_OWNER: &str = "0xa4b05fffffffffffffffffffffffffffffffffff";
pub const ARBOS_STATE_SOURCE_SHA256: &str =
    "d784755e8b24c799e374206f613f606f7a184d60df4040885ec2175dfd706faf";
pub const RETRYABLE_SOURCE_SHA256: &str =
    "36beedf7fae0ab6b8d23b09bf6ae4623a962588a3bd4815183b6a39e5ce2b705";
pub const INTERNAL_TX_SOURCE_SHA256: &str =
    "c48800495c1d4fa564c10948ea753b66be9ef47baf2c592064eb2ae01b96110a";
pub const QUEUE_SOURCE_SHA256: &str =
    "d227c510f90302f064c5ab04ac65a39d4094433d6dccbd3f8390bdf4a996d8a4";

#[derive(Clone, Debug, Serialize, PartialEq, Eq)]
pub struct SystemReadRequest {
    pub logical_path: String,
    pub physical_owner: Option<Address>,
    pub physical_slot: Option<B256>,
    pub parent_anchor_hash: Option<B256>,
    pub source_refs: Vec<String>,
    pub completeness: String,
}

#[derive(Clone, Debug, Serialize, PartialEq, Eq)]
pub struct SystemNoopGateOutput {
    pub schema: &'static str,
    pub gate: String,
    pub status: String,
    pub noop_proven: bool,
    pub read_plan: Vec<SystemReadRequest>,
    pub blockers: Vec<String>,
    pub applied: bool,
    pub qualified: bool,
}

#[derive(Clone, Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct RetryableQueueEmptyInput {
    pub schema: String,
    pub arbos_version: Option<u64>,
    pub physical_owner: Option<Address>,
    pub parent_state_anchor_number: Option<u64>,
    pub parent_state_anchor_hash: Option<B256>,
    /// Storage.Queue nextPutOffset, read at the parent anchor.
    pub next_put_offset: Option<u64>,
    /// Storage.Queue nextGetOffset, read at the same parent anchor.
    pub next_get_offset: Option<u64>,
}

/// In v61, an exact parent-state `nextPutOffset == nextGetOffset` proof means
/// `Queue.Peek` returns nil twice: both reaper calls leave the queue untouched
/// and do not open or mutate any retryable. The two pointers are at the nested
/// storage path retryablesSubspace(2) / timeoutQueueKey(0), offsets 0 and 1.
pub fn retryable_two_reaps_noop_gate(input: &RetryableQueueEmptyInput) -> SystemNoopGateOutput {
    let owner = ARBOS_STATE_OWNER
        .parse::<Address>()
        .expect("static address");
    let anchor = input.parent_state_anchor_hash;
    let refs = vec![
        format!("Nitro v3.12.1 arbos/retryables/retryable.go SHA256 {RETRYABLE_SOURCE_SHA256}"),
        format!("Nitro v3.12.1 arbos/storage/queue.go SHA256 {QUEUE_SOURCE_SHA256}"),
        format!(
            "Nitro v3.12.1 arbos/storage/storage.go SHA256 {}",
            crate::arbos::NITRO_V3_12_1_STORAGE_SHA256
        ),
        format!("Nitro v3.12.1 arbos/internal_tx.go SHA256 {INTERNAL_TX_SOURCE_SHA256}"),
    ];
    let read_plan = [
        ("retryables.TimeoutQueue.nextPutOffset", 0u64),
        ("retryables.TimeoutQueue.nextGetOffset", 1u64),
    ]
    .into_iter()
    .map(|(path, offset)| SystemReadRequest {
        logical_path: path.into(),
        physical_owner: Some(owner),
        physical_slot: Some(crate::pricing_layout::arbos_nested_storage_slot(&[&[2u8], &[0u8]], offset)),
        parent_anchor_hash: anchor,
        source_refs: refs.clone(),
        completeness: "uint64 parent-state queue pointer; both values must be fetched at same anchor; queue emptiness is exact equality".into(),
    })
    .collect();
    let mut out = SystemNoopGateOutput {
        schema: "feed_arbos61_system_noop_gate.v1",
        gate: "two_retryable_reaps".into(),
        status: "BLOCKED_MISSING_INPUTS".into(),
        noop_proven: false,
        read_plan,
        blockers: Vec::new(),
        applied: false,
        qualified: false,
    };
    if input.schema != "feed_arbos61_retryable_empty_input.v1" {
        out.status = "REJECTED_SCHEMA".into();
        out.blockers
            .push("unsupported retryable empty gate schema".into());
        return out;
    }
    if input.arbos_version != Some(ARBOS_VERSION) {
        out.status = "BLOCKED_ARBOS_VERSION_UNKNOWN_OR_UNSUPPORTED".into();
        out.blockers
            .push("requires parent-state ArbOS version 61".into());
        return out;
    }
    if input.physical_owner != Some(owner) {
        out.status = "REJECTED_OWNER".into();
        out.blockers
            .push("ArbOS storage owner missing or mismatched".into());
        return out;
    }
    if input.parent_state_anchor_number.is_none() || anchor.is_none() {
        out.blockers
            .push("queue pointers require a numbered, hashed parent-state anchor".into());
        return out;
    }
    let (Some(put), Some(get)) = (input.next_put_offset, input.next_get_offset) else {
        out.blockers
            .push("both TimeoutQueue pointer words must be read at the same parent anchor".into());
        return out;
    };
    if put != get {
        out.status = "BLOCKED_RETRYABLE_QUEUE_NONEMPTY".into();
        out.blockers.push(format!("parent queue pointers differ (put={put}, get={get}); retryable effects cannot be excluded"));
        return out;
    }
    out.status = "PROVEN_TWO_REAPER_CALLS_NOOP_QUEUE_EMPTY".into();
    out.noop_proven = true;
    out
}

/// Storage value together with the RPC request identity it came from. This is
/// a binding check, not an MPT proof verifier.
#[derive(Clone, Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct AnchoredStorageWord {
    pub value: B256,
    pub owner: Address,
    pub slot: B256,
    pub anchor_number: u64,
    pub anchor_hash: B256,
}

#[derive(Clone, Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct RetryableHeadReaperInput {
    pub schema: String,
    pub chain_id: u64,
    pub client_version: String,
    pub arbos_version: Option<AnchoredStorageWord>,
    pub anchor_number: u64,
    pub anchor_hash: B256,
    pub next_put: Option<AnchoredStorageWord>,
    pub next_get: Option<AnchoredStorageWord>,
    pub queue_head_ticket: Option<AnchoredStorageWord>,
    pub ticket_timeout: Option<AnchoredStorageWord>,
    pub timeout_windows_left: Option<AnchoredStorageWord>,
    pub l2_header_number: Option<u64>,
    pub l2_header_hash: Option<B256>,
    pub l2_header_parent_hash: Option<B256>,
    pub l2_header_timestamp: Option<u64>,
}

#[derive(Clone, Debug, Serialize, PartialEq, Eq)]
pub struct RetryableHeadReaperOutput {
    pub schema: &'static str,
    pub status: String,
    pub no_op_condition_satisfied: bool,
    pub evidence_strength: &'static str,
    pub read_plan: Vec<SystemReadRequest>,
    pub blockers: Vec<String>,
    pub component_applied: bool,
    pub qualified: bool,
}

fn retryable_slot_plan(anchor: B256, path: &str, slot: B256, detail: &str) -> SystemReadRequest {
    SystemReadRequest {
        logical_path: path.into(),
        physical_owner: Some(
            ARBOS_STATE_OWNER
                .parse::<Address>()
                .expect("static address"),
        ),
        physical_slot: Some(slot),
        parent_anchor_hash: Some(anchor),
        source_refs: vec![
            format!("Nitro v3.12.1 arbos/retryables/retryable.go SHA256 {RETRYABLE_SOURCE_SHA256}"),
            format!("Nitro v3.12.1 arbos/storage/queue.go SHA256 {QUEUE_SOURCE_SHA256}"),
            format!(
                "Nitro v3.12.1 arbos/storage/storage.go SHA256 {}",
                crate::arbos::NITRO_V3_12_1_STORAGE_SHA256
            ),
        ],
        completeness: detail.into(),
    }
}

/// Return the next minimal parent-state request stage for a non-empty timeout
/// queue. `next_get` is the queue head offset; the ticket and ticket fields
/// are intentionally fetched in separate stages to keep each proof bounded.
pub fn retryable_head_read_plan(
    anchor_hash: B256,
    next_get: Option<u64>,
    ticket_id: Option<B256>,
) -> Vec<SystemReadRequest> {
    let root = &[&[2u8][..], &[0u8][..]];
    let pointer_plan = || {
        [
            ("TimeoutQueue.nextPutOffset", 0),
            ("TimeoutQueue.nextGetOffset", 1),
        ]
        .into_iter()
        .map(|(name, offset)| retryable_slot_plan(
            anchor_hash,
            name,
            crate::pricing_layout::arbos_nested_storage_slot(root, offset),
            "uint64 queue pointer from eth_getProof at the same parent hash; preserve the full 32-byte storage value",
        ))
        .collect()
    };
    let Some(offset) = next_get else {
        return pointer_plan();
    };
    let Some(ticket) = ticket_id else {
        return vec![retryable_slot_plan(
            anchor_hash,
            &format!("TimeoutQueue.entry[offset={offset}].ticketId"),
            crate::pricing_layout::arbos_nested_storage_slot(root, offset),
            "32-byte ticket hash at queue get offset; same parent anchor; do not infer absence from zero without validated state",
        )];
    };
    let ticket_bytes = ticket.as_slice();
    let ticket_subspace = &[&[2u8][..], ticket_bytes];
    [
        ("timeout", 5u64),
        ("timeoutWindowsLeft", 6u64),
    ]
    .into_iter()
    .map(|(field, offset)| retryable_slot_plan(
        anchor_hash,
        &format!("Retryable[{ticket}].{field}"),
        crate::pricing_layout::arbos_nested_storage_slot(ticket_subspace, offset),
        "uint64 ticket field; must be fetched at the same parent hash as queue pointers and head ticket",
    ))
    .collect()
}

fn anchored_word_matches(
    word: &AnchoredStorageWord,
    expected_slot: B256,
    anchor_number: u64,
    anchor_hash: B256,
) -> bool {
    word.owner
        == ARBOS_STATE_OWNER
            .parse::<Address>()
            .expect("static address")
        && word.slot == expected_slot
        && word.anchor_number == anchor_number
        && word.anchor_hash == anchor_hash
}

fn word_u64(word: &AnchoredStorageWord) -> Option<u64> {
    let bytes = word.value.as_slice();
    if bytes[..24].iter().any(|byte| *byte != 0) {
        return None;
    }
    Some(u64::from_be_bytes(bytes[24..].try_into().ok()?))
}

/// Source-bounded no-op check for two consecutive `TryToReapOneRetryable`
/// calls when the non-empty queue head has not yet timed out. The routine
/// validates owner/slot/anchor bindings, but does not cryptographically verify
/// eth_getProof's account/storage MPT paths and never applies or qualifies a
/// full startBlock transition.
pub fn retryable_head_two_reaps_noop_gate(
    input: &RetryableHeadReaperInput,
) -> RetryableHeadReaperOutput {
    let mut out = RetryableHeadReaperOutput {
        schema: "feed_arbos61_retryable_head_noop.v1",
        status: "BLOCKED_MISSING_INPUTS".into(),
        no_op_condition_satisfied: false,
        evidence_strength: "REQUEST_BOUND_RPC_VALUES_MPT_UNVERIFIED",
        read_plan: retryable_head_read_plan(input.anchor_hash, None, None),
        blockers: Vec::new(),
        component_applied: false,
        qualified: false,
    };
    if input.schema != "feed_arbos61_retryable_head_input.v1" {
        out.status = "REJECTED_SCHEMA".into();
        out.blockers
            .push("unsupported retryable head gate schema".into());
        return out;
    }
    if input.chain_id != 4663 || input.client_version != crate::arbos::TARGET_NITRO_CLIENT_VERSION {
        out.status = "REJECTED_RUNTIME_IDENTITY".into();
        out.blockers
            .push("requires chain 4663 and the source-bound Nitro v3.12.1 target build".into());
        return out;
    }
    let version_slot = crate::arbos::arbos_storage_slot(0, 0);
    let Some(version_word) = input.arbos_version.as_ref() else {
        out.read_plan = vec![retryable_slot_plan(
            input.anchor_hash,
            "ArbosState.arbosVersion",
            version_slot,
            "uint64 ArbOS version; same numbered/hash parent anchor",
        )];
        out.blockers
            .push("ArbOS version read is required at the same parent anchor".into());
        return out;
    };
    if !anchored_word_matches(
        version_word,
        version_slot,
        input.anchor_number,
        input.anchor_hash,
    ) || word_u64(version_word) != Some(ARBOS_VERSION)
    {
        out.status = "REJECTED_ARBOS_VERSION_BINDING".into();
        out.blockers
            .push("version word owner/slot/anchor must match and decode to 61".into());
        return out;
    }
    let put_slot = crate::pricing_layout::arbos_nested_storage_slot(&[&[2u8], &[0u8]], 0);
    let get_slot = crate::pricing_layout::arbos_nested_storage_slot(&[&[2u8], &[0u8]], 1);
    let (Some(put_word), Some(get_word)) = (input.next_put.as_ref(), input.next_get.as_ref())
    else {
        out.read_plan = retryable_head_read_plan(input.anchor_hash, None, None);
        out.blockers
            .push("read both timeout queue pointers at the exact parent anchor".into());
        return out;
    };
    if !anchored_word_matches(put_word, put_slot, input.anchor_number, input.anchor_hash)
        || !anchored_word_matches(get_word, get_slot, input.anchor_number, input.anchor_hash)
    {
        out.status = "REJECTED_QUEUE_POINTER_BINDING".into();
        out.blockers
            .push("queue pointer owner/slot/parent anchor mismatch".into());
        return out;
    }
    let (Some(put), Some(get)) = (word_u64(put_word), word_u64(get_word)) else {
        out.status = "REJECTED_QUEUE_POINTER_ENCODING".into();
        out.blockers
            .push("queue pointers must be canonical uint64 words (high 24 bytes zero)".into());
        return out;
    };
    if put == get {
        out.status = "PROVEN_QUEUE_EMPTY_TWO_REAPER_NOOP_RPC_UNVERIFIED".into();
        out.no_op_condition_satisfied = true;
        return out;
    }
    if put < get {
        out.status = "BLOCKED_QUEUE_POINTER_INVARIANT".into();
        out.blockers.push(format!(
            "queue nextPutOffset {put} is below nextGetOffset {get}"
        ));
        return out;
    }
    out.read_plan = retryable_head_read_plan(input.anchor_hash, Some(get), None);
    let Some(ticket_word) = input.queue_head_ticket.as_ref() else {
        out.blockers.push(format!(
            "non-empty queue head at offset {get} must be read before timeout fields"
        ));
        return out;
    };
    let ticket_slot = crate::pricing_layout::arbos_nested_storage_slot(&[&[2u8], &[0u8]], get);
    if !anchored_word_matches(
        ticket_word,
        ticket_slot,
        input.anchor_number,
        input.anchor_hash,
    ) {
        out.status = "REJECTED_QUEUE_HEAD_BINDING".into();
        out.blockers
            .push("queue head ticket owner/slot/parent anchor mismatch".into());
        return out;
    }
    out.read_plan = retryable_head_read_plan(input.anchor_hash, Some(get), Some(ticket_word.value));
    let ticket = ticket_word.value;
    let timeout_slot =
        crate::pricing_layout::arbos_nested_storage_slot(&[&[2u8], ticket.as_slice()], 5);
    let windows_slot =
        crate::pricing_layout::arbos_nested_storage_slot(&[&[2u8], ticket.as_slice()], 6);
    let (Some(timeout_word), Some(windows_word)) = (
        input.ticket_timeout.as_ref(),
        input.timeout_windows_left.as_ref(),
    ) else {
        out.blockers.push("both timeout and timeoutWindowsLeft must be read at the same parent anchor; source executes both Gets before the timeout no-op branch".into());
        return out;
    };
    if !anchored_word_matches(
        timeout_word,
        timeout_slot,
        input.anchor_number,
        input.anchor_hash,
    ) || !anchored_word_matches(
        windows_word,
        windows_slot,
        input.anchor_number,
        input.anchor_hash,
    ) {
        out.status = "REJECTED_RETRYABLE_FIELD_BINDING".into();
        out.blockers
            .push("ticket timeout/windows owner/slot/parent anchor mismatch".into());
        return out;
    }
    let (Some(timeout), Some(_windows_left)) = (word_u64(timeout_word), word_u64(windows_word))
    else {
        out.status = "REJECTED_RETRYABLE_FIELD_ENCODING".into();
        out.blockers
            .push("timeout and timeoutWindowsLeft must be canonical uint64 words".into());
        return out;
    };
    let (Some(header_number), header_hash, Some(header_parent), Some(current_time)) = (
        input.l2_header_number,
        input.l2_header_hash,
        input.l2_header_parent_hash,
        input.l2_header_timestamp,
    ) else {
        out.blockers.push("requires the timestamp of the L2 header executing StartBlock, directly anchored to this parent".into());
        return out;
    };
    if header_number != input.anchor_number.checked_add(1).unwrap_or(u64::MAX)
        || header_parent != input.anchor_hash
        || header_hash == Some(B256::ZERO)
    {
        out.status = "REJECTED_L2_HEADER_ANCHOR".into();
        out.blockers
            .push("L2 header must be the direct child of the state parent; a supplied post-header hash must be nonzero".into());
        return out;
    }
    if timeout == 0 {
        out.status = "BLOCKED_DELETED_QUEUE_HEAD".into();
        out.blockers
            .push("timeout==0 makes TryToReapOneRetryable dequeue the stale entry".into());
        return out;
    }
    if timeout < current_time {
        out.status = "BLOCKED_REAPER_MAY_MUTATE".into();
        out.blockers.push("timeout is below current L2 timestamp; the queue may dequeue, delete/refund, or extend timeout according to windowsLeft".into());
        return out;
    }
    out.status = "CONDITIONAL_TWO_REAPER_NOOP_TIMEOUT_NOT_REACHED_RPC_UNVERIFIED".into();
    out.no_op_condition_satisfied = true;
    out
}

#[derive(Clone, Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct UpgradeNoopInput {
    pub schema: String,
    pub arbos_version: Option<u64>,
    pub physical_owner: Option<Address>,
    pub parent_state_anchor_number: Option<u64>,
    pub parent_state_anchor_hash: Option<B256>,
    pub current_l2_header_number: Option<u64>,
    pub current_l2_header_hash: Option<B256>,
    pub current_l2_parent_hash: Option<B256>,
    /// `evm.Context.Time` for the L2 block that executes StartBlock.
    pub current_l2_timestamp: Option<u64>,
    pub scheduled_upgrade_version: Option<u64>,
    pub scheduled_upgrade_timestamp: Option<u64>,
}

fn upgrade_read_plan(anchor: Option<B256>, owner: Address) -> Vec<SystemReadRequest> {
    [
        ("arbosVersion", 0u64),
        ("upgradeVersion", 1u64),
        ("upgradeTimestamp", 2u64),
    ]
    .into_iter()
    .map(|(field, offset)| SystemReadRequest {
        logical_path: format!("ArbosState.{field} offset={offset}"),
        physical_owner: Some(owner),
        physical_slot: Some(crate::arbos::arbos_storage_slot(0, offset)),
        parent_anchor_hash: anchor,
        source_refs: vec![
            format!(
                "Nitro v3.12.1 arbos/arbosState/arbosstate.go SHA256 {ARBOS_STATE_SOURCE_SHA256}"
            ),
            format!("Nitro v3.12.1 arbos/internal_tx.go SHA256 {INTERNAL_TX_SOURCE_SHA256}"),
        ],
        completeness: "uint64 parent-state value; same parent hash anchor required".into(),
    })
    .collect()
}

/// Decide only whether `UpgradeArbosVersionIfNecessary` takes its no-op
/// branch. A due upgrade is BLOCKED for full version-step modeling; a missing
/// field, invalid identity, or uncertain L2 time cannot pass as no-op.
pub fn scheduled_upgrade_noop_gate(input: &UpgradeNoopInput) -> SystemNoopGateOutput {
    let owner = ARBOS_STATE_OWNER
        .parse::<Address>()
        .expect("static address");
    let mut out = SystemNoopGateOutput {
        schema: "feed_arbos61_system_noop_gate.v1",
        gate: "scheduled_arbos_upgrade".into(),
        status: "BLOCKED_MISSING_INPUTS".into(),
        noop_proven: false,
        read_plan: upgrade_read_plan(input.parent_state_anchor_hash, owner),
        blockers: Vec::new(),
        applied: false,
        qualified: false,
    };
    if input.schema != "feed_arbos61_upgrade_noop_input.v1" {
        out.status = "REJECTED_SCHEMA".into();
        out.blockers.push("unsupported upgrade gate schema".into());
        return out;
    }
    if input.arbos_version != Some(ARBOS_VERSION) {
        out.status = "BLOCKED_ARBOS_VERSION_UNKNOWN_OR_UNSUPPORTED".into();
        out.blockers
            .push("requires parent-state ArbOS version 61".into());
        return out;
    }
    if input.physical_owner != Some(owner) {
        out.status = "REJECTED_OWNER".into();
        out.blockers
            .push("ArbOS storage owner missing or mismatched".into());
        return out;
    }
    let (
        Some(anchor_number),
        Some(anchor_hash),
        Some(current_number),
        current_hash,
        Some(current_parent_hash),
        Some(current_time),
        Some(upgrade_to),
        Some(upgrade_time),
    ) = (
        input.parent_state_anchor_number,
        input.parent_state_anchor_hash,
        input.current_l2_header_number,
        input.current_l2_header_hash,
        input.current_l2_parent_hash,
        input.current_l2_timestamp,
        input.scheduled_upgrade_version,
        input.scheduled_upgrade_timestamp,
    )
    else {
        out.blockers.push("requires parent version/schedule slots and a timestamped current L2 header bound to the parent anchor".into());
        return out;
    };
    if current_number != anchor_number.checked_add(1).unwrap_or(u64::MAX)
        || current_parent_hash != anchor_hash
        || current_hash == Some(B256::ZERO)
    {
        out.status = "REJECTED_L2_HEADER_ANCHOR".into();
        out.blockers.push("current L2 header must be the direct child of the parent state anchor; a supplied post-header hash must be nonzero".into());
        return out;
    }
    // UpgradeArbosVersionIfNecessary reads both schedule values, then upgrades
    // iff current version < target and current L2 timestamp >= flagday.
    if upgrade_to == 0 || ARBOS_VERSION >= upgrade_to || current_time < upgrade_time {
        out.status = "PROVEN_SCHEDULED_UPGRADE_NOOP".into();
        out.noop_proven = true;
        return out;
    }
    out.status = "BLOCKED_UPGRADE_DUE".into();
    out.blockers.push("scheduled upgrade is due; version migration steps and chain-config effects are not modeled by this no-op gate".into());
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    fn valid_upgrade(target: u64, flagday: u64, now: u64) -> UpgradeNoopInput {
        let hash = B256::repeat_byte(0x53);
        UpgradeNoopInput {
            schema: "feed_arbos61_upgrade_noop_input.v1".into(),
            arbos_version: Some(61),
            physical_owner: Some(ARBOS_STATE_OWNER.parse().unwrap()),
            parent_state_anchor_number: Some(100),
            parent_state_anchor_hash: Some(hash),
            current_l2_header_number: Some(101),
            current_l2_header_hash: Some(B256::repeat_byte(0x54)),
            current_l2_parent_hash: Some(hash),
            current_l2_timestamp: Some(now),
            scheduled_upgrade_version: Some(target),
            scheduled_upgrade_timestamp: Some(flagday),
        }
    }

    #[test]
    fn retryable_empty_is_never_assumed_without_queue_source_and_slots() {
        let base = RetryableQueueEmptyInput {
            schema: "feed_arbos61_retryable_empty_input.v1".into(),
            arbos_version: Some(61),
            physical_owner: Some(ARBOS_STATE_OWNER.parse().unwrap()),
            parent_state_anchor_number: Some(100),
            parent_state_anchor_hash: Some(B256::repeat_byte(0x53)),
            next_put_offset: None,
            next_get_offset: None,
        };
        let gate = retryable_two_reaps_noop_gate(&base);
        assert_eq!(gate.status, "BLOCKED_MISSING_INPUTS");
        assert_eq!(gate.read_plan.len(), 2);
        assert!(gate.read_plan.iter().all(|r| r.physical_slot.is_some()));
        assert!(!gate.noop_proven && !gate.qualified);
        let empty = RetryableQueueEmptyInput {
            next_put_offset: Some(2),
            next_get_offset: Some(2),
            ..base.clone()
        };
        let empty_gate = retryable_two_reaps_noop_gate(&empty);
        assert_eq!(
            empty_gate.status,
            "PROVEN_TWO_REAPER_CALLS_NOOP_QUEUE_EMPTY"
        );
        let nonempty = RetryableQueueEmptyInput {
            next_put_offset: Some(3),
            next_get_offset: Some(2),
            ..base
        };
        assert_eq!(
            retryable_two_reaps_noop_gate(&nonempty).status,
            "BLOCKED_RETRYABLE_QUEUE_NONEMPTY"
        );
    }

    #[test]
    fn unscheduled_satisfied_and_future_upgrades_are_proven_noops() {
        for input in [
            valid_upgrade(0, 0, 100),
            valid_upgrade(61, 0, 100),
            valid_upgrade(62, 101, 100),
        ] {
            let gate = scheduled_upgrade_noop_gate(&input);
            assert_eq!(gate.status, "PROVEN_SCHEDULED_UPGRADE_NOOP");
            assert!(gate.noop_proven && !gate.applied && !gate.qualified);
            assert_eq!(gate.read_plan.len(), 3);
            assert!(gate.read_plan.iter().all(|r| r.physical_slot.is_some()));
        }
    }

    #[test]
    fn exact_flagday_is_due_and_unknown_or_bad_identity_fails_closed() {
        assert_eq!(
            scheduled_upgrade_noop_gate(&valid_upgrade(62, 100, 100)).status,
            "BLOCKED_UPGRADE_DUE"
        );
        let mut missing = valid_upgrade(0, 0, 100);
        missing.scheduled_upgrade_timestamp = None;
        assert_eq!(
            scheduled_upgrade_noop_gate(&missing).status,
            "BLOCKED_MISSING_INPUTS"
        );
        let mut wrong_parent = valid_upgrade(0, 0, 100);
        wrong_parent.current_l2_parent_hash = Some(B256::repeat_byte(0x99));
        assert_eq!(
            scheduled_upgrade_noop_gate(&wrong_parent).status,
            "REJECTED_L2_HEADER_ANCHOR"
        );
    }

    fn anchored(value: B256, slot: B256) -> AnchoredStorageWord {
        AnchoredStorageWord {
            value,
            owner: ARBOS_STATE_OWNER.parse().unwrap(),
            slot,
            anchor_number: 0x4f5a0c8,
            anchor_hash: "0x596d72fbf34cac05a982aeab271f7e37897a64ac680e3a301ac335ba7578a298"
                .parse()
                .unwrap(),
        }
    }

    fn u64_word(value: u64, slot: B256) -> AnchoredStorageWord {
        anchored(B256::from(alloy_primitives::U256::from(value)), slot)
    }

    fn valid_nonempty_head(timeout: u64, windows: Option<u64>) -> RetryableHeadReaperInput {
        let anchor_hash: B256 =
            "0x596d72fbf34cac05a982aeab271f7e37897a64ac680e3a301ac335ba7578a298"
                .parse()
                .unwrap();
        let get = 0x64f9u64;
        let ticket = B256::repeat_byte(0x71);
        let ticket_bytes = ticket.as_slice();
        RetryableHeadReaperInput {
            schema: "feed_arbos61_retryable_head_input.v1".into(),
            chain_id: 4663,
            client_version: crate::arbos::TARGET_NITRO_CLIENT_VERSION.into(),
            arbos_version: Some(u64_word(61, crate::arbos::arbos_storage_slot(0, 0))),
            anchor_number: 0x4f5a0c8,
            anchor_hash,
            next_put: Some(u64_word(
                0x66b1,
                crate::pricing_layout::arbos_nested_storage_slot(&[&[2u8], &[0u8]], 0),
            )),
            next_get: Some(u64_word(
                get,
                crate::pricing_layout::arbos_nested_storage_slot(&[&[2u8], &[0u8]], 1),
            )),
            queue_head_ticket: Some(anchored(
                ticket,
                crate::pricing_layout::arbos_nested_storage_slot(&[&[2u8], &[0u8]], get),
            )),
            ticket_timeout: Some(u64_word(
                timeout,
                crate::pricing_layout::arbos_nested_storage_slot(&[&[2u8], ticket_bytes], 5),
            )),
            timeout_windows_left: windows.map(|n| {
                u64_word(
                    n,
                    crate::pricing_layout::arbos_nested_storage_slot(&[&[2u8], ticket_bytes], 6),
                )
            }),
            l2_header_number: Some(0x4f5a0c9),
            l2_header_hash: Some(
                "0xa703bc68830f714b31b25bf55a94d31bf7375cfcee7d6a15b79047bfdcd94ce2"
                    .parse()
                    .unwrap(),
            ),
            l2_header_parent_hash: Some(anchor_hash),
            l2_header_timestamp: Some(0x6ac76150),
        }
    }

    #[test]
    fn proof_plan_advances_queue_pointer_to_ticket_then_timeout_fields() {
        let anchor = B256::repeat_byte(0x53);
        let first = retryable_head_read_plan(anchor, None, None);
        assert_eq!(first.len(), 2);
        assert_eq!(first[0].logical_path, "TimeoutQueue.nextPutOffset");
        assert_eq!(first[1].logical_path, "TimeoutQueue.nextGetOffset");
        let head = retryable_head_read_plan(anchor, Some(0x64f9), None);
        assert_eq!(head.len(), 1);
        assert!(head[0].logical_path.contains("offset=25849"));
        let ticket = B256::repeat_byte(0x71);
        let fields = retryable_head_read_plan(anchor, Some(0x64f9), Some(ticket));
        assert_eq!(fields.len(), 2);
        assert!(fields[0].logical_path.ends_with(".timeout"));
        assert!(fields[1].logical_path.ends_with(".timeoutWindowsLeft"));
        assert!(fields.iter().all(|r| r.parent_anchor_hash == Some(anchor)));
    }

    #[test]
    fn nonempty_head_with_timeout_at_or_after_header_is_conditional_two_call_noop() {
        let mut input = valid_nonempty_head(0x6ac76150, Some(2));
        input.l2_header_hash = None;
        let out = retryable_head_two_reaps_noop_gate(&input);
        assert!(out.no_op_condition_satisfied);
        assert_eq!(
            out.status,
            "CONDITIONAL_TWO_REAPER_NOOP_TIMEOUT_NOT_REACHED_RPC_UNVERIFIED"
        );
        assert!(!out.component_applied && !out.qualified);
        assert_eq!(
            out.evidence_strength,
            "REQUEST_BOUND_RPC_VALUES_MPT_UNVERIFIED"
        );
    }

    #[test]
    fn nonempty_head_requires_windows_and_blocks_deleted_or_expired_tickets() {
        let mut missing = valid_nonempty_head(0x6ac7614f, None);
        assert_eq!(
            retryable_head_two_reaps_noop_gate(&missing).status,
            "BLOCKED_MISSING_INPUTS"
        );
        missing.timeout_windows_left = Some(u64_word(
            0,
            crate::pricing_layout::arbos_nested_storage_slot(
                &[&[2u8], B256::repeat_byte(0x71).as_slice()],
                6,
            ),
        ));
        assert_eq!(
            retryable_head_two_reaps_noop_gate(&missing).status,
            "BLOCKED_REAPER_MAY_MUTATE"
        );
        let deleted = valid_nonempty_head(0, Some(0));
        assert_eq!(
            retryable_head_two_reaps_noop_gate(&deleted).status,
            "BLOCKED_DELETED_QUEUE_HEAD"
        );
    }

    #[test]
    fn mismatched_request_anchor_or_l2_parent_never_passes() {
        let mut wrong_slot = valid_nonempty_head(0x6ac76150, Some(1));
        wrong_slot.next_get.as_mut().unwrap().anchor_hash = B256::repeat_byte(0x99);
        assert_eq!(
            retryable_head_two_reaps_noop_gate(&wrong_slot).status,
            "REJECTED_QUEUE_POINTER_BINDING"
        );
        let mut wrong_child = valid_nonempty_head(0x6ac76150, Some(1));
        wrong_child.l2_header_parent_hash = Some(B256::repeat_byte(0x99));
        assert_eq!(
            retryable_head_two_reaps_noop_gate(&wrong_child).status,
            "REJECTED_L2_HEADER_ANCHOR"
        );
    }
}
