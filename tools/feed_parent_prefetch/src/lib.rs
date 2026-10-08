//! Offline planner and strict response decoder for parent-state RPC prefetch.
//! This crate does not open sockets. The caller must execute the returned plan
//! and record local timing around the RPC phase.
use alloy_primitives::{keccak256, Address, B256, KECCAK256_EMPTY, U256};
use feed_state_mirror::{
    BlockAnchor, CanonicalRefreshSession, EvidencePhase, EvidenceSource, MissingField, ParentState,
    PrefetchDone, PrefetchRequest, PrefetchValue,
};
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::collections::{BTreeMap, BTreeSet};
use thiserror::Error;

#[derive(Clone, Debug, Eq, PartialEq, Serialize, Deserialize)]
pub struct RpcPlan {
    pub schema_version: u32,
    pub anchor: BlockAnchor,
    /// Sorted, deduplicated requests; request_index points into this array.
    pub requests: Vec<PrefetchRequest>,
    pub calls: Vec<RpcCall>,
    pub coverage: CoverageStatement,
}

/// Refresh work split by evidence source. EVM account/code/storage/blockhash
/// requests become an RPC plan; decoded pool fields remain explicit requests
/// for the log-based collector and are never folded into an EVM completeness
/// claim.
#[derive(Clone, Debug, Eq, PartialEq, Serialize, Deserialize)]
pub struct ReadSetRefreshPlan {
    pub anchor: BlockAnchor,
    pub rpc_plan: RpcPlan,
    pub pool_log_requests: Vec<PrefetchRequest>,
    pub complete_mirror: bool,
}
#[derive(Clone, Debug, Eq, PartialEq, Serialize, Deserialize)]
pub struct CoverageStatement {
    pub complete_mirror: bool,
    pub requested_field_count: usize,
    pub applied_field_kinds: Vec<String>,
    pub account_existence: String,
    pub proof_validation: String,
    pub timing: String,
}
#[derive(Clone, Debug, Eq, PartialEq, Serialize, Deserialize)]
pub struct RpcCall {
    pub call_id: String,
    pub role: CallRole,
    pub request_index: Option<usize>,
    pub block_number: Option<u64>,
    pub method: String,
    pub params: Vec<Value>,
}
#[derive(Clone, Copy, Debug, Eq, PartialEq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum CallRole {
    AnchorBefore,
    AnchorAfter,
    StateRequest,
    BlockHashHeader,
}
#[derive(Clone, Debug, Eq, PartialEq, Serialize, Deserialize)]
pub struct RpcResponse {
    pub call_id: String,
    pub anchor: BlockAnchor,
    pub method: String,
    pub params: Vec<Value>,
    #[serde(default)]
    pub result: Option<Value>,
    #[serde(default)]
    pub error: Option<Value>,
}
#[derive(Clone, Debug, Error, Eq, PartialEq)]
pub enum PrefetchError {
    #[error("unsupported mirror field: {0:?}")]
    UnsupportedField(MissingField),
    #[error("RPC plan/response integrity failure: {0}")]
    Integrity(String),
    #[error("account existence is ambiguous without verified trie proof: {0}")]
    AmbiguousAccountExistence(String),
    #[error("BLOCKHASH request {requested} outside allowed parent range [{minimum}, {anchor}]")]
    BlockHashRange {
        requested: u64,
        minimum: u64,
        anchor: u64,
    },
}

fn quantity(v: u64) -> String {
    format!("0x{v:x}")
}
fn data32(v: U256) -> String {
    format!("0x{:0>64}", format!("{v:x}"))
}
fn eip1898(anchor: BlockAnchor) -> Value {
    json!({"blockHash": format!("{:#x}", anchor.hash), "requireCanonical": true})
}
fn block_params(number: u64) -> Vec<Value> {
    vec![Value::String(quantity(number)), Value::Bool(false)]
}

/// Creates a deterministic, request-deduplicated plan. Only explicitly requested
/// account/code/storage/blockhash fields are covered; this never means full state.
pub fn plan_for_requests(
    anchor: BlockAnchor,
    requests: &[PrefetchRequest],
) -> Result<RpcPlan, PrefetchError> {
    let mut reqs = requests.to_vec();
    reqs.sort();
    reqs.dedup();
    for r in &reqs {
        if r.anchor_number != anchor.number
            || r.anchor_hash != anchor.hash
            || r.epoch != anchor.epoch
        {
            return Err(PrefetchError::Integrity(
                "request anchor/epoch differs from plan".into(),
            ));
        }
        if matches!(r.field, MissingField::Pool(_)) {
            return Err(PrefetchError::UnsupportedField(r.field.clone()));
        }
    }
    let mut calls = vec![RpcCall {
        call_id: "anchor-before".into(),
        role: CallRole::AnchorBefore,
        request_index: None,
        block_number: Some(anchor.number),
        method: "eth_getBlockByNumber".into(),
        params: block_params(anchor.number),
    }];
    let mut lowest = None;
    for (i, r) in reqs.iter().enumerate() {
        let params = match r.field {
            MissingField::Account => vec![
                json!(format!("{:#x}", r.address)),
                json!([]),
                eip1898(anchor),
            ],
            MissingField::Code(_) => vec![json!(format!("{:#x}", r.address)), eip1898(anchor)],
            MissingField::Storage(slot) => vec![
                json!(format!("{:#x}", r.address)),
                json!([data32(slot)]),
                eip1898(anchor),
            ],
            MissingField::BlockHash(n) => {
                let min = anchor.number.saturating_sub(255);
                if n < min || n > anchor.number {
                    return Err(PrefetchError::BlockHashRange {
                        requested: n,
                        minimum: min,
                        anchor: anchor.number,
                    });
                }
                lowest = Some(lowest.map_or(n, |v: u64| v.min(n)));
                continue;
            }
            MissingField::Pool(_) => unreachable!(),
        };
        let method = match r.field {
            MissingField::Code(_) => "eth_getCode",
            _ => "eth_getProof",
        };
        calls.push(RpcCall {
            call_id: format!("request-{i}"),
            role: CallRole::StateRequest,
            request_index: Some(i),
            block_number: None,
            method: method.into(),
            params,
        });
    }
    if let Some(min) = lowest {
        let mut n = anchor.number;
        while n > min {
            n -= 1;
            calls.push(RpcCall {
                call_id: format!("block-{n}"),
                role: CallRole::BlockHashHeader,
                request_index: None,
                block_number: Some(n),
                method: "eth_getBlockByNumber".into(),
                params: block_params(n),
            });
        }
    }
    calls.push(RpcCall {
        call_id: "anchor-after".into(),
        role: CallRole::AnchorAfter,
        request_index: None,
        block_number: Some(anchor.number),
        method: "eth_getBlockByNumber".into(),
        params: block_params(anchor.number),
    });
    let mut applied = BTreeSet::new();
    for r in &reqs {
        applied.insert(
            match r.field {
                MissingField::Account => "account_present_only",
                MissingField::Code(_) => "code_hash_checked",
                MissingField::Storage(_) => "storage_rpc_trusted",
                MissingField::BlockHash(_) => "blockhash_contiguous_headers",
                MissingField::Pool(_) => unreachable!(),
            }
            .to_string(),
        );
    }
    Ok(RpcPlan{schema_version:1,anchor,requests:reqs.clone(),calls,coverage:CoverageStatement{complete_mirror:false,requested_field_count:reqs.len(),applied_field_kinds:applied.into_iter().collect(),account_existence:"all-zero account response is ambiguous; no AccountAbsent emitted".into(),proof_validation:"eth_getProof payloads are not locally trie-verified; RPC/trust-domain assurance only".into(),timing:"caller records timing; this library fabricates no elapsed time".into()}})
}

pub fn plan_for_refresh(
    session: &CanonicalRefreshSession,
) -> Result<ReadSetRefreshPlan, PrefetchError> {
    let (pool_log_requests, rpc_requests): (Vec<_>, Vec<_>) = session
        .required_requests()
        .iter()
        .cloned()
        .partition(|request| matches!(request.field, MissingField::Pool(_)));
    let anchor = session.next_anchor();
    Ok(ReadSetRefreshPlan {
        anchor,
        rpc_plan: plan_for_requests(anchor, &rpc_requests)?,
        pool_log_requests,
        complete_mirror: false,
    })
}

fn result_map<'a>(
    plan: &RpcPlan,
    responses: &'a [RpcResponse],
) -> Result<BTreeMap<&'a str, &'a Value>, PrefetchError> {
    let mut expected = BTreeMap::new();
    for c in &plan.calls {
        expected.insert(c.call_id.as_str(), c);
    }
    let mut got = BTreeMap::new();
    for r in responses {
        if r.anchor != plan.anchor {
            return Err(PrefetchError::Integrity(format!(
                "response {} carries different anchor/epoch",
                r.call_id
            )));
        }
        let c = expected
            .get(r.call_id.as_str())
            .ok_or_else(|| PrefetchError::Integrity(format!("unexpected call id {}", r.call_id)))?;
        if r.method != c.method || r.params != c.params {
            return Err(PrefetchError::Integrity(format!(
                "response {} method/params differ from plan",
                r.call_id
            )));
        }
        if r.error.as_ref().is_some_and(|e| !e.is_null()) {
            return Err(PrefetchError::Integrity(format!(
                "RPC error for {}: {}",
                r.call_id,
                r.error.as_ref().unwrap()
            )));
        }
        let value =
            r.result.as_ref().filter(|v| !v.is_null()).ok_or_else(|| {
                PrefetchError::Integrity(format!("missing result for {}", r.call_id))
            })?;
        if got.insert(r.call_id.as_str(), value).is_some() {
            return Err(PrefetchError::Integrity(format!(
                "duplicate response {}",
                r.call_id
            )));
        }
    }
    if got.len() != plan.calls.len() {
        let miss = plan
            .calls
            .iter()
            .find(|c| !got.contains_key(c.call_id.as_str()))
            .unwrap();
        return Err(PrefetchError::Integrity(format!(
            "missing response {}",
            miss.call_id
        )));
    }
    Ok(got)
}
fn parse_hex_u256(v: &Value, name: &str) -> Result<U256, PrefetchError> {
    let s = v
        .as_str()
        .ok_or_else(|| PrefetchError::Integrity(format!("{name} not hex string")))?;
    U256::from_str_radix(s.strip_prefix("0x").unwrap_or(s), 16)
        .map_err(|e| PrefetchError::Integrity(format!("bad {name}: {e}")))
}
fn parse_b256(v: &Value, name: &str) -> Result<B256, PrefetchError> {
    v.as_str()
        .ok_or_else(|| PrefetchError::Integrity(format!("{name} not string")))?
        .parse()
        .map_err(|e| PrefetchError::Integrity(format!("bad {name}: {e}")))
}
fn validate_proof_nodes(v: &Value, key: &str, allow_empty: bool) -> Result<(), PrefetchError> {
    let nodes = v
        .get(key)
        .and_then(Value::as_array)
        .ok_or_else(|| PrefetchError::Integrity(format!("{key} missing/array expected")))?;
    if nodes.is_empty() && !allow_empty {
        return Err(PrefetchError::Integrity(format!("{key} empty")));
    }
    for node in nodes {
        let s = node
            .as_str()
            .ok_or_else(|| PrefetchError::Integrity(format!("{key} node not hex string")))?;
        decode_hex(s)?;
    }
    Ok(())
}

fn parse_header(v: &Value) -> Result<(u64, B256, B256), PrefetchError> {
    let n = parse_hex_u256(
        v.get("number")
            .ok_or_else(|| PrefetchError::Integrity("header.number missing".into()))?,
        "header.number",
    )?;
    if n > U256::from(u64::MAX) {
        return Err(PrefetchError::Integrity("header.number overflow".into()));
    }
    Ok((
        n.to::<u64>(),
        parse_b256(
            v.get("hash")
                .ok_or_else(|| PrefetchError::Integrity("header.hash missing".into()))?,
            "header.hash",
        )?,
        parse_b256(
            v.get("parentHash")
                .ok_or_else(|| PrefetchError::Integrity("header.parentHash missing".into()))?,
            "header.parentHash",
        )?,
    ))
}
fn expected_anchor_header(v: &Value, a: BlockAnchor) -> Result<(), PrefetchError> {
    let (n, h, _) = parse_header(v)?;
    if n != a.number || h != a.hash {
        return Err(PrefetchError::Integrity(
            "anchor header changed or mismatched".into(),
        ));
    }
    Ok(())
}
fn check_response_address(v: &Value, expected: Address) -> Result<(), PrefetchError> {
    let raw = v
        .get("address")
        .and_then(Value::as_str)
        .ok_or_else(|| PrefetchError::Integrity("proof.address missing".into()))?;
    let actual = raw
        .parse::<Address>()
        .map_err(|e| PrefetchError::Integrity(format!("bad proof.address: {e}")))?;
    if actual != expected {
        return Err(PrefetchError::Integrity(
            "proof address differs from request".into(),
        ));
    }
    Ok(())
}

/// Validates a complete plan response set and returns only fields whose request
/// and response have been bound to the same caller-supplied anchor+epoch.
pub fn ingest(
    plan: &RpcPlan,
    requests: &[PrefetchRequest],
    responses: &[RpcResponse],
) -> Result<Vec<PrefetchDone>, PrefetchError> {
    let reqs: Vec<_> = {
        let mut x = requests.to_vec();
        x.sort();
        x.dedup();
        x
    };
    if reqs != plan.requests
        || reqs.len() != plan.coverage.requested_field_count
        || plan_for_requests(plan.anchor, &reqs)? != *plan
    {
        return Err(PrefetchError::Integrity(
            "plan does not match supplied requests".into(),
        ));
    }
    let map = result_map(plan, responses)?;
    expected_anchor_header(map["anchor-before"], plan.anchor)?;
    expected_anchor_header(map["anchor-after"], plan.anchor)?;
    if parse_header(map["anchor-before"])? != parse_header(map["anchor-after"])? {
        return Err(PrefetchError::Integrity(
            "anchor header fields differ before/after RPC batch".into(),
        ));
    }
    // Every returned intermediate header must form a contiguous canonical chain anchored at anchor.hash.
    let mut headers = BTreeMap::new();
    headers.insert(
        plan.anchor.number,
        (plan.anchor.hash, parse_header(map["anchor-before"])?.2),
    );
    for c in &plan.calls {
        if c.role == CallRole::BlockHashHeader {
            let v = map[c.call_id.as_str()];
            let (n, h, p) = parse_header(v)?;
            if Some(n) != c.block_number {
                return Err(PrefetchError::Integrity(
                    "header number differs from request".into(),
                ));
            }
            headers.insert(n, (h, p));
        }
    }
    for n in headers
        .keys()
        .copied()
        .filter(|n| *n < plan.anchor.number)
        .collect::<Vec<_>>()
    {
        let next = headers
            .get(&(n + 1))
            .ok_or_else(|| PrefetchError::Integrity(format!("header gap above {n}")))?;
        if next.1 != headers[&n].0 {
            return Err(PrefetchError::Integrity(format!(
                "parentHash link mismatch at {n}"
            )));
        }
    }
    let mut done = Vec::new();
    for (i, r) in reqs.iter().enumerate() {
        let value = match r.field {
            MissingField::Account => {
                let v = map[format!("request-{i}").as_str()];
                check_response_address(v, r.address)?;
                validate_proof_nodes(v, "accountProof", false)?;
                let balance = parse_hex_u256(
                    v.get("balance")
                        .ok_or_else(|| PrefetchError::Integrity("proof.balance missing".into()))?,
                    "balance",
                )?;
                let nonce = parse_hex_u256(
                    v.get("nonce")
                        .ok_or_else(|| PrefetchError::Integrity("proof.nonce missing".into()))?,
                    "nonce",
                )?;
                if nonce > U256::from(u64::MAX) {
                    return Err(PrefetchError::Integrity("nonce overflow".into()));
                }
                let code_hash = parse_b256(
                    v.get("codeHash")
                        .ok_or_else(|| PrefetchError::Integrity("proof.codeHash missing".into()))?,
                    "codeHash",
                )?;
                if balance.is_zero() && nonce.is_zero() && code_hash == KECCAK256_EMPTY {
                    return Err(PrefetchError::AmbiguousAccountExistence(format!(
                        "{}",
                        r.address
                    )));
                }
                PrefetchValue::AccountPresent {
                    balance,
                    nonce: nonce.to::<u64>(),
                    code_hash,
                    code: None,
                }
            }
            MissingField::Code(expected) => {
                let v = map[format!("request-{i}").as_str()];
                let s = v.as_str().ok_or_else(|| {
                    PrefetchError::Integrity("eth_getCode result not hex string".into())
                })?;
                let bytes = decode_hex(s)?;
                let actual = keccak256(&bytes);
                if actual != expected {
                    return Err(PrefetchError::Integrity(format!(
                        "code hash mismatch: expected {expected:#x}, got {actual:#x}"
                    )));
                }
                PrefetchValue::Code {
                    code_hash: actual,
                    bytes,
                }
            }
            MissingField::Storage(slot) => {
                let v = map[format!("request-{i}").as_str()];
                check_response_address(v, r.address)?;
                validate_proof_nodes(v, "accountProof", false)?;
                let list = v
                    .get("storageProof")
                    .and_then(Value::as_array)
                    .ok_or_else(|| PrefetchError::Integrity("storageProof missing".into()))?;
                let mut matched = None;
                for item in list {
                    let key = parse_hex_u256(
                        item.get("key").ok_or_else(|| {
                            PrefetchError::Integrity("storageProof.key missing".into())
                        })?,
                        "storageProof.key",
                    )?;
                    if key == slot {
                        validate_proof_nodes(item, "proof", true)?;
                        if matched.is_some() {
                            return Err(PrefetchError::Integrity(
                                "duplicate storage proof key".into(),
                            ));
                        }
                        matched = Some(parse_hex_u256(
                            item.get("value").ok_or_else(|| {
                                PrefetchError::Integrity("storageProof.value missing".into())
                            })?,
                            "storageProof.value",
                        )?);
                    }
                }
                PrefetchValue::Storage {
                    value: matched.ok_or_else(|| {
                        PrefetchError::Integrity(
                            "requested storage slot absent from proof result".into(),
                        )
                    })?,
                }
            }
            MissingField::BlockHash(n) => {
                let (h, _) = headers.get(&n).ok_or_else(|| {
                    PrefetchError::Integrity(format!("requested block header {n} missing"))
                })?;
                PrefetchValue::BlockHash {
                    number: n,
                    hash: *h,
                }
            }
            MissingField::Pool(_) => return Err(PrefetchError::UnsupportedField(r.field.clone())),
        };
        done.push(PrefetchDone {
            request: r.clone(),
            value,
            provenance: ParentState {
                anchor_number: plan.anchor.number,
                anchor_hash: plan.anchor.hash,
                epoch: plan.anchor.epoch,
                phase: EvidencePhase::BlockEnd,
                source: EvidenceSource::RpcParentState,
            },
        });
    }
    Ok(done)
}
fn decode_hex(s: &str) -> Result<Vec<u8>, PrefetchError> {
    let h = s
        .strip_prefix("0x")
        .ok_or_else(|| PrefetchError::Integrity("hex data lacks 0x prefix".into()))?;
    if h.len() % 2 != 0 {
        return Err(PrefetchError::Integrity("odd-length hex data".into()));
    }
    let mut out = Vec::with_capacity(h.len() / 2);
    for i in (0..h.len()).step_by(2) {
        out.push(
            u8::from_str_radix(&h[i..i + 2], 16)
                .map_err(|e| PrefetchError::Integrity(format!("invalid hex data: {e}")))?,
        );
    }
    Ok(out)
}

/// Helper for a transport adapter. It attaches the planned method/params and local
/// anchor context; the transport must call exactly these params and preserve call_id.
pub fn response_from_rpc(
    call: &RpcCall,
    anchor: BlockAnchor,
    result: Option<Value>,
    error: Option<Value>,
) -> RpcResponse {
    RpcResponse {
        call_id: call.call_id.clone(),
        anchor,
        method: call.method.clone(),
        params: call.params.clone(),
        result,
        error,
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use feed_state_mirror::{CanonicalMirror, EvidenceSource, PoolKey, PoolState};
    fn anchor() -> BlockAnchor {
        BlockAnchor {
            number: 100,
            hash: B256::repeat_byte(0xaa),
            epoch: 7,
        }
    }
    fn addr() -> Address {
        Address::repeat_byte(0x11)
    }
    fn req(field: MissingField) -> PrefetchRequest {
        let a = anchor();
        PrefetchRequest {
            anchor_number: a.number,
            anchor_hash: a.hash,
            epoch: a.epoch,
            address: addr(),
            field,
        }
    }
    fn header(n: u64, hash: B256, parent: B256) -> Value {
        json!({"number":quantity(n),"hash":format!("{hash:#x}"),"parentHash":format!("{parent:#x}")})
    }
    fn replies(plan: &RpcPlan, patch: impl Fn(&RpcCall) -> Value) -> Vec<RpcResponse> {
        plan.calls
            .iter()
            .map(|c| {
                let v = patch(c);
                response_from_rpc(c, plan.anchor, Some(v), None)
            })
            .collect()
    }
    fn headers_default(c: &RpcCall) -> Value {
        if c.role == CallRole::AnchorBefore || c.role == CallRole::AnchorAfter {
            header(100, anchor().hash, B256::repeat_byte(0x99))
        } else if c.role == CallRole::StateRequest {
            json!({})
        } else {
            let n = c.block_number.unwrap();
            header(
                n,
                B256::repeat_byte(n as u8),
                B256::repeat_byte(n.wrapping_sub(1) as u8),
            )
        }
    }
    #[test]
    fn plan_is_exact_anchor_hash_pinned_and_incomplete() {
        let r = req(MissingField::Storage(U256::from(5)));
        let p = plan_for_requests(anchor(), &[r.clone(), r.clone()]).unwrap();
        assert_eq!(p.coverage.requested_field_count, 1);
        assert!(!p.coverage.complete_mirror);
        let c = p
            .calls
            .iter()
            .find(|c| c.role == CallRole::StateRequest)
            .unwrap();
        assert_eq!(c.method, "eth_getProof");
        assert_eq!(c.params[2]["blockHash"], format!("{:#x}", anchor().hash));
        assert_eq!(c.params[2]["requireCanonical"], true);
    }
    #[test]
    fn account_all_zero_never_becomes_absent() {
        let r = req(MissingField::Account);
        let p = plan_for_requests(anchor(), &[r.clone()]).unwrap();
        let rs = replies(&p, |c| {
            if c.role == CallRole::StateRequest {
                json!({"address":format!("{:#x}",addr()),"balance":"0x0","nonce":"0x0","codeHash":format!("{:#x}",KECCAK256_EMPTY),"accountProof":["0xc0"]})
            } else {
                headers_default(c)
            }
        });
        assert!(matches!(
            ingest(&p, &[r], &rs),
            Err(PrefetchError::AmbiguousAccountExistence(_))
        ));
    }
    #[test]
    fn account_nonzero_is_present_rpc_trusted() {
        let r = req(MissingField::Account);
        let p = plan_for_requests(anchor(), &[r.clone()]).unwrap();
        let rs = replies(&p, |c| {
            if c.role == CallRole::StateRequest {
                json!({"address":format!("{:#x}",addr()),"balance":"0x2","nonce":"0x1","codeHash":format!("{:#x}",KECCAK256_EMPTY),"accountProof":["0xc0"]})
            } else {
                headers_default(c)
            }
        });
        let d = ingest(&p, &[r], &rs).unwrap();
        assert!(matches!(
            d[0].value,
            PrefetchValue::AccountPresent { nonce: 1, .. }
        ));
    }
    #[test]
    fn code_hash_is_verified() {
        let bytes = vec![0x60, 0x00, 0x56];
        let h = keccak256(&bytes);
        let r = req(MissingField::Code(h));
        let p = plan_for_requests(anchor(), &[r.clone()]).unwrap();
        let rs = replies(&p, |c| {
            if c.role == CallRole::StateRequest {
                json!(format!(
                    "0x{}",
                    bytes.iter().map(|b| format!("{b:02x}")).collect::<String>()
                ))
            } else {
                headers_default(c)
            }
        });
        assert!(matches!(
            ingest(&p, &[r], &rs).unwrap()[0].value,
            PrefetchValue::Code { .. }
        ));
    }
    #[test]
    fn storage_requires_exact_slot_and_header_anchor() {
        let r = req(MissingField::Storage(U256::from(5)));
        let p = plan_for_requests(anchor(), &[r.clone()]).unwrap();
        let rs = replies(&p, |c| {
            if c.role == CallRole::StateRequest {
                json!({"address":format!("{:#x}",addr()),"accountProof":["0xc0"],"storageProof":[{"key":"0x5","value":"0x9","proof":["0xc0"]}]})
            } else {
                headers_default(c)
            }
        });
        let d = ingest(&p, &[r.clone()], &rs).unwrap();
        assert!(matches!(d[0].value,PrefetchValue::Storage{value} if value==U256::from(9)));
        let mut bad = rs;
        bad.iter_mut()
            .find(|x| x.call_id == "anchor-after")
            .unwrap()
            .result = Some(header(
            100,
            B256::repeat_byte(0xbb),
            B256::repeat_byte(0x99),
        ));
        assert!(ingest(&p, &[r], &bad).is_err());
    }
    #[test]
    fn blockhash_requires_contiguous_parent_chain() {
        let r = req(MissingField::BlockHash(98));
        let p = plan_for_requests(anchor(), &[r.clone()]).unwrap();
        assert!(p.calls.iter().any(|c| c.block_number == Some(99)));
        let rs = replies(&p, |c| {
            if c.role == CallRole::AnchorBefore || c.role == CallRole::AnchorAfter {
                header(100, anchor().hash, B256::repeat_byte(99))
            } else if c.block_number == Some(99) {
                header(99, B256::repeat_byte(99), B256::repeat_byte(98))
            } else {
                header(98, B256::repeat_byte(98), B256::repeat_byte(97))
            }
        });
        let d = ingest(&p, &[r.clone()], &rs).unwrap();
        assert!(
            matches!(d[0].value,PrefetchValue::BlockHash{number:98,hash} if hash==B256::repeat_byte(98))
        );
        let mut bad = rs;
        bad.iter_mut()
            .find(|x| x.call_id == "block-99")
            .unwrap()
            .result = Some(header(99, B256::repeat_byte(0x33), B256::repeat_byte(98)));
        assert!(ingest(&p, &[r], &bad).is_err());
    }
    #[test]
    fn wrong_epoch_and_rpc_error_rejected() {
        let mut r = req(MissingField::Account);
        r.epoch += 1;
        assert!(plan_for_requests(anchor(), &[r]).is_err());
        let r = req(MissingField::Account);
        let p = plan_for_requests(anchor(), &[r.clone()]).unwrap();
        let mut rs = replies(&p, headers_default);
        rs.iter_mut()
            .find(|x| x.call_id.starts_with("request-"))
            .unwrap()
            .error = Some(json!({"code":-32000,"message":"proof unavailable"}));
        assert!(ingest(&p, &[r], &rs).is_err());
    }
    #[test]
    fn wrong_proof_address_code_hash_or_response_binding_rejected() {
        let account_req = req(MissingField::Account);
        let p = plan_for_requests(anchor(), &[account_req.clone()]).unwrap();
        let rs = replies(&p, |c| {
            if c.role == CallRole::StateRequest {
                json!({"address":format!("{:#x}",Address::repeat_byte(0x22)),"balance":"0x1","nonce":"0x0","codeHash":format!("{:#x}",KECCAK256_EMPTY),"accountProof":["0xc0"]})
            } else {
                headers_default(c)
            }
        });
        assert!(ingest(&p, &[account_req], &rs).is_err());

        let expected = B256::repeat_byte(0x55);
        let code_req = req(MissingField::Code(expected));
        let p = plan_for_requests(anchor(), &[code_req.clone()]).unwrap();
        let rs = replies(&p, |c| {
            if c.role == CallRole::StateRequest {
                json!("0x600056")
            } else {
                headers_default(c)
            }
        });
        assert!(ingest(&p, &[code_req], &rs).is_err());

        let account_req = req(MissingField::Account);
        let p = plan_for_requests(anchor(), &[account_req.clone()]).unwrap();
        let mut rs = replies(&p, |c| {
            if c.role == CallRole::StateRequest {
                json!({"address":format!("{:#x}",addr()),"balance":"0x1","nonce":"0x0","codeHash":format!("{:#x}",KECCAK256_EMPTY),"accountProof":["0xc0"]})
            } else {
                headers_default(c)
            }
        });
        let rpc_call = rs
            .iter_mut()
            .find(|r| r.call_id.starts_with("request-"))
            .unwrap();
        rpc_call.params[0] = json!(format!("{:#x}", Address::repeat_byte(0x44)));
        assert!(ingest(&p, &[account_req], &rs).is_err());
    }

    #[test]
    fn out_of_range_blockhash_and_pool_refused() {
        let mut a = anchor();
        a.number = 1000;
        let mut out_of_range = req(MissingField::BlockHash(0));
        out_of_range.anchor_number = a.number;
        out_of_range.anchor_hash = a.hash;
        out_of_range.epoch = a.epoch;
        assert!(plan_for_requests(a, &[out_of_range]).is_err());
        assert!(matches!(
            plan_for_requests(
                anchor(),
                &[req(MissingField::Pool(feed_state_mirror::PoolKey::V2(
                    addr()
                )))]
            ),
            Err(PrefetchError::UnsupportedField(_))
        ));
    }

    #[test]
    fn refresh_plan_separates_pool_log_evidence_from_evm_rpc() {
        let a = anchor();
        let who = addr();
        let key = PoolKey::V3(who);
        let mut db = feed_state_mirror::MirrorDb::new(a);
        let account = PrefetchDone {
            request: req(MissingField::Account),
            value: PrefetchValue::AccountPresent {
                balance: U256::from(1),
                nonce: 0,
                code_hash: KECCAK256_EMPTY,
                code: None,
            },
            provenance: ParentState::at(a),
        };
        use revm::database_interface::Database;
        db.apply_prefetch(account).unwrap();
        db.basic(who).unwrap();
        db.apply_prefetch(PrefetchDone {
            request: PrefetchRequest {
                anchor_number: a.number,
                anchor_hash: a.hash,
                epoch: a.epoch,
                address: who,
                field: MissingField::Pool(key.clone()),
            },
            value: PrefetchValue::PoolState {
                key: key.clone(),
                state: PoolState::V3 {
                    sqrt_price_x96: U256::from(2),
                    liquidity: U256::from(3),
                    tick: 4,
                },
            },
            provenance: ParentState {
                source: EvidenceSource::BlockEndLogs,
                ..ParentState::at(a)
            },
        })
        .unwrap();
        db.pool_state_or_request(&key).unwrap();
        let mut canonical = CanonicalMirror::new(db);
        let next = BlockAnchor {
            number: a.number + 1,
            hash: B256::repeat_byte(0xbb),
            epoch: a.epoch,
        };
        let session = canonical.begin_advance(next, a.hash).unwrap();
        let plan = plan_for_refresh(&session).unwrap();
        assert!(!plan.complete_mirror);
        assert_eq!(plan.rpc_plan.requests.len(), 1);
        assert_eq!(plan.pool_log_requests.len(), 1);
        assert!(matches!(
            plan.pool_log_requests[0].field,
            MissingField::Pool(_)
        ));
        assert!(plan
            .rpc_plan
            .calls
            .iter()
            .any(|c| c.role == CallRole::StateRequest));
    }
}
