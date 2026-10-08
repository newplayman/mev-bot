//! Bounded, source-backed ArbOS start-block parent-state read planning.
//!
//! This module only creates anchor-bound `eth_getProof`/`eth_getCode` plans.
//! It does not infer zero for missing data, install values, or qualify replay.

use alloy_primitives::{keccak256, Address, U256};
use feed_parent_prefetch::{ingest, plan_for_requests, RpcPlan, RpcResponse};
use feed_sequential_shadow::arbos::history_storage_slot;
use feed_state_mirror::{
    BlockAnchor, EvidencePhase, EvidenceSource, MissingField, PrefetchDone, PrefetchRequest,
    PrefetchValue,
};
use std::collections::BTreeSet;

pub const ARBOS_STATE_ADDRESS: &str = "0xa4b05fffffffffffffffffffffffffffffffffff";
pub const HISTORY_STORAGE_ADDRESS: &str = "0x0000f90827f1c53a10cb7a02335b175320002935";
/// Local bounded batch budget, not a Nitro semantic limit. Nitro v60+ ignores
/// its historical 20-entry limit, so larger values must stop for another plan.
pub const MAX_SINGLE_CONSTRAINTS_PER_BATCH: u64 = 32;
pub const MAX_SYSTEM_REQUESTS: usize = 128;

#[derive(Clone, Debug)]
pub struct SystemParentPlan {
    pub anchor: BlockAnchor,
    pub requests: Vec<PrefetchRequest>,
    pub rpc_plan: RpcPlan,
    pub phase: &'static str,
    pub deferred: Vec<&'static str>,
    pub qualified: bool,
}

/// Bind actual/fake transport responses to the exact generated calls and decode
/// them through the existing producer checks (IDs, params, methods, anchor).
pub fn ingest_responses(
    plan: &SystemParentPlan,
    responses: &[RpcResponse],
) -> Result<Vec<PrefetchDone>, String> {
    ingest(&plan.rpc_plan, &plan.requests, responses).map_err(|e| e.to_string())
}

fn address(s: &str) -> Address {
    s.parse().expect("constant address")
}

/// Nitro Storage maps logical subspaces with keccak(parent_key || id), then
/// maps a logical 32-byte key to keccak(storage_key || key[0..31])[0..31] || key[31].
/// These functions mirror storage.go and are intentionally kept local/pure.
fn subspace(parent: &[u8], id: &[u8]) -> Vec<u8> {
    let mut data = Vec::with_capacity(parent.len() + id.len());
    data.extend_from_slice(parent);
    data.extend_from_slice(id);
    keccak256(data).as_slice().to_vec()
}

fn logical_u64(v: u64) -> [u8; 32] {
    let mut key = [0u8; 32];
    key[24..].copy_from_slice(&v.to_be_bytes());
    key
}

fn storage_slot(storage_key: &[u8], logical_key: &[u8; 32]) -> U256 {
    let mut data = Vec::with_capacity(storage_key.len() + 31);
    data.extend_from_slice(storage_key);
    data.extend_from_slice(&logical_key[..31]);
    let hash = keccak256(data);
    let mut slot = [0u8; 32];
    slot[..31].copy_from_slice(&hash.as_slice()[..31]);
    slot[31] = logical_key[31];
    U256::from_be_bytes(slot)
}

fn root_slot(offset: u64) -> U256 {
    storage_slot(&[], &logical_u64(offset))
}
fn subspace_slot(path: &[u8], key: &[u8; 32]) -> U256 {
    storage_slot(path, key)
}
fn req(anchor: BlockAnchor, owner: Address, slot: U256) -> PrefetchRequest {
    PrefetchRequest {
        anchor_number: anchor.number,
        anchor_hash: anchor.hash,
        epoch: anchor.epoch,
        address: owner,
        field: MissingField::Storage(slot),
    }
}
fn push_storage(out: &mut BTreeSet<PrefetchRequest>, anchor: BlockAnchor, path: &[u8], key: u64) {
    out.insert(req(
        anchor,
        address(ARBOS_STATE_ADDRESS),
        subspace_slot(path, &logical_u64(key)),
    ));
}

/// Phase 1: fetch version/upgrades, fixed L2 pricing state, vector lengths,
/// retryable timeout queue pointers, L1 block-hash counter/ring slot, and the
/// history contract account. Every request shares one already-confirmed parent anchor.
pub fn phase1(anchor: BlockAnchor, l1_incoming_number: u64) -> Result<SystemParentPlan, String> {
    if anchor.number == 0 || l1_incoming_number == 0 {
        return Err("parent/L1 height must be nonzero for previous-block ring slots".into());
    }
    let mut set = BTreeSet::new();
    // ArbosState root slots: version=0, upgradeVersion=1, upgradeTimestamp=2.
    for offset in [0, 1, 2] {
        set.insert(req(anchor, address(ARBOS_STATE_ADDRESS), root_slot(offset)));
    }

    let l2 = subspace(&[], &[1]);
    // L2PricingState scalar fields 0..=7 and vector lengths at child 0/1, offset 0.
    for offset in 0..=7 {
        push_storage(&mut set, anchor, &l2, offset);
    }
    // Nitro poster-fee settlement inputs: L1Pricing payRewardsTo,
    // unitsSinceUpdate, pricePerUnit, perBatchGasCost and l1FeesAvailable,
    // plus root network/infra fee accounts, Brotli level, native-token and
    // transaction-filter activation times, and collectTips. These reads alone
    // do not prove the full settlement semantics.
    let l1_pricing = subspace(&[], &[0]);
    for offset in [0, 6, 7, 9, 11] {
        push_storage(&mut set, anchor, &l1_pricing, offset);
    }
    for offset in [3, 6, 7, 8, 9, 11] {
        set.insert(req(anchor, address(ARBOS_STATE_ADDRESS), root_slot(offset)));
    }
    // ArbOS Features subspace 9, offset 0: feature activation bits are
    // parent-state evidence (including the EIP-7623 calldata-floor bit).
    let features = subspace(&[], &[9]);
    push_storage(&mut set, anchor, &features, 0);
    let single_vec = subspace(&l2, &[0]);
    let multi_vec = subspace(&l2, &[1]);
    push_storage(&mut set, anchor, &single_vec, 0);
    push_storage(&mut set, anchor, &multi_vec, 0);

    // Retryables subspace 2 -> TimeoutQueue subspace 0 -> put/get offsets 0,1.
    let retryables = subspace(&[], &[2]);
    let timeout_queue = subspace(&retryables, &[0]);
    push_storage(&mut set, anchor, &timeout_queue, 0);
    push_storage(&mut set, anchor, &timeout_queue, 1);

    // Blockhashes subspace 6: L1 counter at 0 and previous L1 block hash ring entry.
    let blockhashes = subspace(&[], &[6]);
    push_storage(&mut set, anchor, &blockhashes, 0);
    push_storage(
        &mut set,
        anchor,
        &blockhashes,
        1 + ((l1_incoming_number - 1) % 256),
    );

    // History contract code hash is learned from anchored account proof in phase 1;
    // its code and child-write slot are planned only after this response is validated.
    set.insert(PrefetchRequest {
        anchor_number: anchor.number,
        anchor_hash: anchor.hash,
        epoch: anchor.epoch,
        address: address(HISTORY_STORAGE_ADDRESS),
        field: MissingField::Account,
    });
    // Use the target geth Arbitrum helper: slot = parentNumber % 0x5ffd0.
    let history_ring_slot = U256::from_be_slice(history_storage_slot(anchor.number).as_slice());
    set.insert(PrefetchRequest {
        anchor_number: anchor.number,
        anchor_hash: anchor.hash,
        epoch: anchor.epoch,
        address: address(HISTORY_STORAGE_ADDRESS),
        field: MissingField::Storage(history_ring_slot),
    });

    finish(
        anchor,
        set,
        "system_parent_phase1",
        vec![
            "single_constraint_entries_until_length_response",
            "history_storage_code_until_anchored_account_codehash",
            "multi_constraint_entries_layout_not_included",
            "retryable_timeout_queue_entries_not_bounded_by_pointer_read",
            "canonical_ArbOS_startBlock_execution_and_resulting_state",
        ],
    )
}

/// Phase 2: after producer `ingest` validation, add the bounded single-gas
/// constraint entries. The vector length is read from the matching confirmed
/// anchor response; zero is an observed value only when explicitly present.
pub fn phase2_single_constraints(
    anchor: BlockAnchor,
    phase1_done: &[PrefetchDone],
) -> Result<SystemParentPlan, String> {
    let l2 = subspace(&[], &[1]);
    let single_vec = subspace(&l2, &[0]);
    let length_slot = subspace_slot(&single_vec, &logical_u64(0));
    let done = phase1_done
        .iter()
        .find(|d| {
            d.request.anchor_number == anchor.number
                && d.request.anchor_hash == anchor.hash
                && d.request.epoch == anchor.epoch
                && d.request.address == address(ARBOS_STATE_ADDRESS)
                && d.request.field == MissingField::Storage(length_slot)
        })
        .ok_or("single constraint vector length absent at requested anchor")?;
    validate_done_anchor(anchor, done)?;
    let length = match done.value {
        PrefetchValue::Storage { value } => value,
        _ => return Err("single constraint vector length response has wrong value kind".into()),
    };
    if length > U256::from(MAX_SINGLE_CONSTRAINTS_PER_BATCH) {
        return Err(format!("single constraint vector length {length} exceeds local batch cap {MAX_SINGLE_CONSTRAINTS_PER_BATCH}"));
    }
    let length = length.to::<u64>();
    let mut set = BTreeSet::new();
    for i in 0..length {
        let element = subspace(&single_vec, &i.to_be_bytes());
        // GasConstraint fields target, adjustmentWindow, backlog are offsets 0,1,2.
        for field in 0..3 {
            push_storage(&mut set, anchor, &element, field);
        }
    }
    finish(
        anchor,
        set,
        "system_parent_phase2_single_constraints",
        vec![
            "multi_constraint_elements_dynamic_layout_not_included",
            "canonical_ArbOS_startBlock_execution_and_resulting_state",
        ],
    )
}

/// Derive the upcoming block's BaseFeeWei only for the source-proven no-op
/// CommitMultiGasFees branch. ArbOS v60+ may mutate multi-gas state before
/// createNewHeader; if the parent vector is nonempty this helper refuses to
/// substitute the parent fee as the child fee.
pub fn child_base_fee_if_multigas_empty(
    anchor: BlockAnchor,
    phase1_done: &[PrefetchDone],
) -> Result<U256, String> {
    let l2 = subspace(&[], &[1]);
    let multi = subspace(&l2, &[1]);
    let length_slot = subspace_slot(&multi, &logical_u64(0));
    let fee_slot = subspace_slot(&l2, &logical_u64(2));
    let read = |slot: U256| -> Result<U256, String> {
        let done = phase1_done
            .iter()
            .find(|d| {
                d.request.anchor_number == anchor.number
                    && d.request.anchor_hash == anchor.hash
                    && d.request.epoch == anchor.epoch
                    && d.request.address == address(ARBOS_STATE_ADDRESS)
                    && d.request.field == MissingField::Storage(slot)
            })
            .ok_or("required L2 pricing word missing at parent anchor")?;
        validate_done_anchor(anchor, done)?;
        match done.value {
            PrefetchValue::Storage { value } => Ok(value),
            _ => Err("L2 pricing word has wrong response kind".into()),
        }
    };
    let multi_len = read(length_slot)?;
    if !multi_len.is_zero() {
        return Err(format!(
            "CommitMultiGasFees branch is nonempty (multiGasConstraints.length={multi_len}); parent BaseFeeWei cannot be reused"
        ));
    }
    read(fee_slot)
}

/// Exact dynamic queue-head reads for the source-defined non-empty
/// Retryable TimeoutQueue branch. The ticket ID is fetched before its timeout
/// words; both stages remain bound to the same parent anchor.
pub fn retryable_head_ticket_request(anchor: BlockAnchor, next_get: u64) -> PrefetchRequest {
    let retryables = subspace(&[], &[2]);
    let queue = subspace(&retryables, &[0]);
    req(
        anchor,
        address(ARBOS_STATE_ADDRESS),
        subspace_slot(&queue, &logical_u64(next_get)),
    )
}

pub fn retryable_head_timeout_requests(
    anchor: BlockAnchor,
    ticket: alloy_primitives::B256,
) -> [PrefetchRequest; 2] {
    [5u64, 6].map(|offset| {
        req(
            anchor,
            address(ARBOS_STATE_ADDRESS),
            feed_sequential_shadow::pricing_layout::arbos_nested_storage_slot(
                &[&[2u8], ticket.as_slice()],
                offset,
            )
            .into(),
        )
    })
}

/// Follow-up plan for history contract code and the target ring slot. Caller must supply the validated account
/// response and an already-cached parent height; no same-block/posthoc lookup.
pub fn history_code_request(
    anchor: BlockAnchor,
    account_done: &PrefetchDone,
) -> Result<PrefetchRequest, String> {
    validate_done_anchor(anchor, account_done)?;
    if account_done.request.address != address(HISTORY_STORAGE_ADDRESS)
        || account_done.request.field != MissingField::Account
    {
        return Err("history code follow-up requires the history account proof".into());
    }
    let hash = match account_done.value {
        PrefetchValue::AccountPresent { code_hash, .. } => code_hash,
        PrefetchValue::AccountAbsent => {
            return Err("history storage account proved absent; do not synthesize code".into())
        }
        _ => return Err("history account response has wrong value kind".into()),
    };
    Ok(PrefetchRequest {
        anchor_number: anchor.number,
        anchor_hash: anchor.hash,
        epoch: anchor.epoch,
        address: address(HISTORY_STORAGE_ADDRESS),
        field: MissingField::Code(hash),
    })
}

fn validate_done_anchor(anchor: BlockAnchor, done: &PrefetchDone) -> Result<(), String> {
    if done.request.anchor_number != anchor.number
        || done.request.anchor_hash != anchor.hash
        || done.request.epoch != anchor.epoch
        || done.provenance.anchor_number != anchor.number
        || done.provenance.anchor_hash != anchor.hash
        || done.provenance.epoch != anchor.epoch
        || done.provenance.phase != EvidencePhase::BlockEnd
        || done.provenance.source != EvidenceSource::RpcParentState
    {
        return Err("prefetch response anchor/provenance mismatch".into());
    }
    Ok(())
}

fn finish(
    anchor: BlockAnchor,
    set: BTreeSet<PrefetchRequest>,
    phase: &'static str,
    deferred: Vec<&'static str>,
) -> Result<SystemParentPlan, String> {
    let requests = set.into_iter().collect::<Vec<_>>();
    if requests.len() > MAX_SYSTEM_REQUESTS {
        return Err(format!(
            "system request count {} exceeds cap {MAX_SYSTEM_REQUESTS}",
            requests.len()
        ));
    }
    let rpc_plan = plan_for_requests(anchor, &requests).map_err(|e| e.to_string())?;
    Ok(SystemParentPlan {
        anchor,
        requests,
        rpc_plan,
        phase,
        deferred,
        qualified: false,
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use alloy_primitives::B256;
    use feed_parent_prefetch::response_from_rpc;
    use feed_state_mirror::{ParentState, PrefetchValue};
    use serde_json::json;

    fn anchor() -> BlockAnchor {
        BlockAnchor {
            number: 100,
            hash: B256::repeat_byte(0x44),
            epoch: 7,
        }
    }

    fn done(anchor: BlockAnchor, request: PrefetchRequest, value: PrefetchValue) -> PrefetchDone {
        PrefetchDone {
            request,
            value,
            provenance: ParentState::at(anchor),
        }
    }

    #[test]
    fn phase1_is_single_anchor_source_bound_and_includes_required_roots() {
        let a = anchor();
        let plan = phase1(a, 42).unwrap();
        assert!(!plan.qualified);
        assert_eq!(plan.anchor, a);
        assert_eq!(plan.requests.len(), 31);
        assert!(plan
            .requests
            .iter()
            .all(|r| r.anchor_number == a.number && r.anchor_hash == a.hash && r.epoch == a.epoch));
        for offset in [3, 6, 7, 8, 9, 11] {
            assert!(plan.requests.iter().any(|r| {
                r.address == address(ARBOS_STATE_ADDRESS)
                    && r.field == MissingField::Storage(root_slot(offset))
            }));
        }
        let features = subspace(&[], &[9]);
        assert!(plan.requests.contains(&req(
            a,
            address(ARBOS_STATE_ADDRESS),
            subspace_slot(&features, &logical_u64(0))
        )));
        let l1_pricing = subspace(&[], &[0]);
        for offset in [0, 6, 7, 9, 11] {
            assert!(plan.requests.iter().any(|r| {
                r.address == address(ARBOS_STATE_ADDRESS)
                    && r.field
                        == MissingField::Storage(subspace_slot(&l1_pricing, &logical_u64(offset)))
            }));
        }
        assert!(plan
            .rpc_plan
            .calls
            .iter()
            .any(|c| c.call_id == "anchor-before"));
        assert!(plan
            .rpc_plan
            .calls
            .iter()
            .any(|c| c.call_id == "anchor-after"));
        assert!(plan
            .rpc_plan
            .calls
            .iter()
            .filter(|c| c.role == feed_parent_prefetch::CallRole::StateRequest)
            .all(|c| c.method == "eth_getProof"));
        let root_version = req(a, address(ARBOS_STATE_ADDRESS), root_slot(0));
        assert!(plan.requests.contains(&root_version));
        for offset in 0..=2 {
            let expected = feed_sequential_shadow::arbos::arbos_storage_slot(0, offset);
            assert!(plan
                .requests
                .iter()
                .any(|r| r.address == address(ARBOS_STATE_ADDRESS)
                    && r.field == MissingField::Storage(U256::from_be_slice(expected.as_slice()))));
        }
        for offset in 0..=7 {
            let expected = feed_sequential_shadow::arbos::arbos_storage_slot(1, offset);
            assert!(plan
                .requests
                .iter()
                .any(|r| r.address == address(ARBOS_STATE_ADDRESS)
                    && r.field == MissingField::Storage(U256::from_be_slice(expected.as_slice()))));
        }
        let l2 = subspace(&[], &[1]);
        assert_eq!(
            format!("{:#066x}", subspace_slot(&l2, &logical_u64(2))),
            "0xe54de2a4cdacc0a0059d2b6e16348103df8c4aff409c31e40ec73d11926c8202"
        );
        let single_vector = subspace(&l2, &[0]);
        assert_eq!(
            format!("{:#066x}", subspace_slot(&single_vector, &logical_u64(0))),
            "0x52232757544c763eb1c1511dc67b97f352c88a089b72a204b89e1c66fc278300"
        );
        let multi_vector = subspace(&l2, &[1]);
        assert_eq!(
            format!("{:#066x}", subspace_slot(&multi_vector, &logical_u64(0))),
            "0x8f7aed2cb8940fe010e349f7f79e53dbe1135ed2431e82b0c90a85943c425700"
        );
        let retry = subspace(&subspace(&[], &[2]), &[0]);
        assert!(plan.requests.contains(&req(
            a,
            address(ARBOS_STATE_ADDRESS),
            subspace_slot(&retry, &logical_u64(0))
        )));
        let queue_hi = address(HISTORY_STORAGE_ADDRESS);
        assert!(plan.requests.contains(&PrefetchRequest {
            anchor_number: a.number,
            anchor_hash: a.hash,
            epoch: a.epoch,
            address: queue_hi,
            field: MissingField::Storage(U256::from_be_slice(
                history_storage_slot(a.number).as_slice()
            )),
        }));
    }

    #[test]
    fn child_base_fee_only_reuses_parent_value_when_multigas_commit_is_noop() {
        let a = anchor();
        let l2 = subspace(&[], &[1]);
        let multi = subspace(&l2, &[1]);
        let len_request = req(
            a,
            address(ARBOS_STATE_ADDRESS),
            subspace_slot(&multi, &logical_u64(0)),
        );
        let fee_request = req(
            a,
            address(ARBOS_STATE_ADDRESS),
            subspace_slot(&l2, &logical_u64(2)),
        );
        let no_multigas = vec![
            done(
                a,
                len_request.clone(),
                PrefetchValue::Storage { value: U256::ZERO },
            ),
            done(
                a,
                fee_request.clone(),
                PrefetchValue::Storage {
                    value: U256::from(42_000_000),
                },
            ),
        ];
        assert_eq!(
            child_base_fee_if_multigas_empty(a, &no_multigas),
            Ok(U256::from(42_000_000))
        );
        let nonempty = vec![
            done(
                a,
                len_request,
                PrefetchValue::Storage {
                    value: U256::from(1),
                },
            ),
            done(
                a,
                fee_request,
                PrefetchValue::Storage {
                    value: U256::from(42_000_000),
                },
            ),
        ];
        assert!(child_base_fee_if_multigas_empty(a, &nonempty)
            .unwrap_err()
            .contains("CommitMultiGasFees branch is nonempty"));
    }

    #[test]
    fn retryable_head_requests_are_two_stages_at_same_anchor() {
        let a = anchor();
        let ticket = alloy_primitives::B256::repeat_byte(0x42);
        let ticket_req = retryable_head_ticket_request(a, 7);
        assert_eq!(ticket_req.anchor_number, a.number);
        assert_eq!(ticket_req.anchor_hash, a.hash);
        assert_eq!(ticket_req.epoch, a.epoch);
        assert_eq!(ticket_req.address, address(ARBOS_STATE_ADDRESS));
        assert_eq!(
            ticket_req.field,
            MissingField::Storage(
                feed_sequential_shadow::pricing_layout::arbos_nested_storage_slot(
                    &[&[2u8], &[0u8]],
                    7,
                )
                .into()
            )
        );
        let fields = retryable_head_timeout_requests(a, ticket);
        let expected = [5u64, 6].map(|offset| {
            MissingField::Storage(
                feed_sequential_shadow::pricing_layout::arbos_nested_storage_slot(
                    &[&[2u8], ticket.as_slice()],
                    offset,
                )
                .into(),
            )
        });
        assert_eq!(fields.clone().map(|r| r.field), expected);
        assert!(fields.iter().all(|r| {
            r.anchor_number == a.number && r.anchor_hash == a.hash && r.epoch == a.epoch
        }));
    }

    #[test]
    fn target_history_ring_uses_parent_number_mod_0x5ffd0_at_boundaries() {
        const RING: u64 = 0x5ffd0;
        assert_eq!(history_storage_slot(0), B256::ZERO);
        assert_eq!(
            history_storage_slot(RING - 1),
            B256::from(U256::from(RING - 1))
        );
        assert_eq!(history_storage_slot(RING), B256::ZERO);
        assert_eq!(history_storage_slot(RING + 1), B256::from(U256::from(1)));

        let mut before_wrap = anchor();
        before_wrap.number = RING - 1;
        let plan = phase1(before_wrap, 42).unwrap();
        assert!(plan
            .requests
            .iter()
            .any(|r| r.address == address(HISTORY_STORAGE_ADDRESS)
                && r.field == MissingField::Storage(U256::from(RING - 1))));
        let mut at_wrap = before_wrap;
        at_wrap.number = RING;
        let plan = phase1(at_wrap, 42).unwrap();
        assert!(plan
            .requests
            .iter()
            .any(|r| r.address == address(HISTORY_STORAGE_ADDRESS)
                && r.field == MissingField::Storage(U256::ZERO)));
    }

    #[test]
    fn fake_transport_response_batch_is_bound_by_existing_ingest_contract() {
        let a = anchor();
        let plan = phase1(a, 42).unwrap();
        let mut responses = Vec::new();
        for call in &plan.rpc_plan.calls {
            let result = if call.call_id == "anchor-before" || call.call_id == "anchor-after" {
                json!({"number":"0x64", "hash":format!("{:#x}", a.hash), "parentHash":format!("{:#x}", B256::repeat_byte(0x33))})
            } else {
                let index = call.request_index.unwrap();
                let request = &plan.requests[index];
                match request.field {
                    MissingField::Storage(slot) => json!({
                        "address":format!("{:#x}", request.address),
                        "accountProof":["0x01"],
                        "storageProof":[{"key":format!("{:#066x}", slot), "value":"0x0", "proof":["0x01"]}]
                    }),
                    MissingField::Account => json!({
                        "address":format!("{:#x}", request.address),
                        "balance":"0x0", "nonce":"0x1",
                        "codeHash":"0xc5d2460186f7233c927e7db2dcc703c0e500b653ca82273b7bfad8045d85a470",
                        "accountProof":["0x01"]
                    }),
                    _ => panic!("unexpected phase1 request kind"),
                }
            };
            responses.push(response_from_rpc(call, a, Some(result), None));
        }
        let dones = ingest_responses(&plan, &responses).unwrap();
        assert_eq!(dones.len(), plan.requests.len());
        assert!(dones
            .iter()
            .all(|d| d.provenance.anchor_hash == a.hash && d.provenance.anchor_number == a.number));

        let mut tampered = responses;
        tampered[1].params.push(json!("changed"));
        assert!(ingest_responses(&plan, &tampered)
            .unwrap_err()
            .contains("method/params differ"));
    }

    #[test]
    fn phase2_requires_ingested_anchor_provenance_and_caps_vector() {
        let a = anchor();
        let l2 = subspace(&[], &[1]);
        let vector = subspace(&l2, &[0]);
        let length_request = req(
            a,
            address(ARBOS_STATE_ADDRESS),
            subspace_slot(&vector, &logical_u64(0)),
        );
        let initial = vec![done(
            a,
            length_request.clone(),
            PrefetchValue::Storage {
                value: U256::from(2),
            },
        )];
        let second = phase2_single_constraints(a, &initial).unwrap();
        assert_eq!(second.requests.len(), 6);
        assert!(!second.qualified);
        for index in 0..2u64 {
            for offset in 0..3u64 {
                let index_bytes = index.to_be_bytes();
                let expected = feed_sequential_shadow::pricing_layout::arbos_nested_storage_slot(
                    &[&[1u8], &[0u8], &index_bytes],
                    offset,
                );
                assert!(second
                    .requests
                    .iter()
                    .any(|r| r.address == address(ARBOS_STATE_ADDRESS)
                        && r.field
                            == MissingField::Storage(U256::from_be_slice(expected.as_slice()))));
            }
        }
        let b_plan = feed_sequential_shadow::start_block_overlay::build_parent_read_plan(
            a.number,
            a.hash,
            Some(2),
        );
        let mut our_requests = phase1(a, 42).unwrap().requests;
        our_requests.extend(second.requests.iter().cloned());
        for account in &b_plan.account_requests {
            for slot in &account.storage_keys {
                let expected = PrefetchRequest {
                    anchor_number: a.number,
                    anchor_hash: a.hash,
                    epoch: a.epoch,
                    address: account.owner,
                    field: MissingField::Storage(U256::from_be_slice(slot.as_slice())),
                };
                assert!(
                    our_requests.contains(&expected),
                    "missing B-required same-anchor slot {slot:#x}"
                );
            }
            if account.includes_code_hash {
                assert!(our_requests
                    .iter()
                    .any(|r| r.address == account.owner && r.field == MissingField::Account));
            }
        }

        let too_many = vec![done(
            a,
            length_request.clone(),
            PrefetchValue::Storage {
                value: U256::from(33),
            },
        )];
        assert!(phase2_single_constraints(a, &too_many)
            .unwrap_err()
            .contains("exceeds local batch cap"));

        let mut wrong_anchor = done(
            a,
            length_request.clone(),
            PrefetchValue::Storage { value: U256::ZERO },
        );
        wrong_anchor.provenance.anchor_hash = B256::repeat_byte(0x99);
        assert!(phase2_single_constraints(a, &[wrong_anchor])
            .unwrap_err()
            .contains("anchor/provenance mismatch"));
    }

    #[test]
    fn history_code_needs_present_account_and_never_fills_absent_as_code() {
        let a = anchor();
        let account_request = PrefetchRequest {
            anchor_number: a.number,
            anchor_hash: a.hash,
            epoch: a.epoch,
            address: address(HISTORY_STORAGE_ADDRESS),
            field: MissingField::Account,
        };
        let hash = B256::repeat_byte(0x55);
        let present = done(
            a,
            account_request.clone(),
            PrefetchValue::AccountPresent {
                balance: U256::ZERO,
                nonce: 1,
                code_hash: hash,
                code: None,
            },
        );
        assert_eq!(
            history_code_request(a, &present).unwrap().field,
            MissingField::Code(hash)
        );
        let absent = done(a, account_request, PrefetchValue::AccountAbsent);
        assert!(history_code_request(a, &absent)
            .unwrap_err()
            .contains("proved absent"));
    }
}
