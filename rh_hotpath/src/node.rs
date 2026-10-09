use crate::affinity::pin_current_thread;
use crate::clock::mono_ns;
use crate::event::{
    decode_hex_bytes, decode_hex_exact, parse_hex_u64, truncate_snippet, HotpathEvent,
    NodeFullLogEvent, NodeLogEvent, COMPILED_TOPICS, CORPUS_TOPICS,
};
use crate::ws::{WebSocket, WsError, WsMessage};
use crossbeam_channel::Sender;
use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::{Arc, Condvar, Mutex};
use std::time::{Duration, Instant};

static LATEST_NODE_HEAD: AtomicU64 = AtomicU64::new(0);
static LAST_HEAD_UPDATE_MONO_NS: AtomicU64 = AtomicU64::new(0);
static NODE_WS_UP: AtomicBool = AtomicBool::new(false);
static NODE_SOURCE_INVALID: AtomicBool = AtomicBool::new(false);
static NODE_SOURCE_EPOCH: AtomicU64 = AtomicU64::new(0);
static NODE_SOURCE_COMMIT_LOCK: Mutex<()> = Mutex::new(());
static NODE_SOURCE_HEAD_HASH: Mutex<Option<(u64, [u8; 32])>> = Mutex::new(None);
static NODE_OWNER_CANONICAL_FRAME: Mutex<Option<(u64, u64, [u8; 32])>> = Mutex::new(None);

/// Fence captured from the shared node source publisher and checked at the durable intent point.
#[derive(Debug)]
pub struct NodeSourceFence {
    pub epoch: u64,
    pub candidate_head: u64,
    pub owner_epoch: u64,
    pub owner_hash: [u8; 32],
    state: std::sync::atomic::AtomicU8,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum NodeSourceFencePhase {
    Intent,
    Dispatch,
}

/// Held only while validating the source fence and durably committing the order intent.
pub struct NodeSourceCommitGuard {
    _lock: std::sync::MutexGuard<'static, ()>,
}

pub fn node_source_fence(
    candidate_head: u64,
    owner_epoch: u64,
    owner_hash: [u8; 32],
) -> Result<NodeSourceFence, &'static str> {
    let _guard = NODE_SOURCE_COMMIT_LOCK.lock().map_err(|_| "node source lock poisoned")?;
    if NODE_SOURCE_INVALID.load(Ordering::SeqCst) || LATEST_NODE_HEAD.load(Ordering::SeqCst) > candidate_head {
        return Err("node source advanced or invalid");
    }
    if NODE_SOURCE_HEAD_HASH.lock().map_err(|_| "node source hash lock poisoned")?.as_ref()
        != Some(&(candidate_head, owner_hash)) {
        return Err("owner canonical hash does not match published node source hash");
    }
    if NODE_OWNER_CANONICAL_FRAME.lock().map_err(|_| "owner canonical frame lock poisoned")?.as_ref()
        != Some(&(owner_epoch, candidate_head, owner_hash)) {
        return Err("owner canonical epoch/head/hash is no longer current");
    }
    Ok(NodeSourceFence {
        epoch: NODE_SOURCE_EPOCH.load(Ordering::SeqCst),
        candidate_head,
        owner_epoch,
        owner_hash,
        state: std::sync::atomic::AtomicU8::new(0),
    })
}

pub fn acquire_node_source_commit(
    fence: &NodeSourceFence,
    phase: NodeSourceFencePhase,
) -> Result<NodeSourceCommitGuard, &'static str> {
    let guard = NODE_SOURCE_COMMIT_LOCK.lock().map_err(|_| "node source lock poisoned")?;
    let (expected_state, next_state) = match phase {
        NodeSourceFencePhase::Intent => (0, 1),
        NodeSourceFencePhase::Dispatch => (1, 2),
    };
    fence.state.compare_exchange(expected_state, next_state, Ordering::SeqCst, Ordering::SeqCst)
        .map_err(|_| "node source fence token already consumed or used out of order")?;
    let source_hash = NODE_SOURCE_HEAD_HASH.lock().map_err(|_| "node source hash lock poisoned")?;
    let owner_frame = NODE_OWNER_CANONICAL_FRAME.lock().map_err(|_| "owner canonical frame lock poisoned")?;
    if NODE_SOURCE_INVALID.load(Ordering::SeqCst)
        || NODE_SOURCE_EPOCH.load(Ordering::SeqCst) != fence.epoch
        || LATEST_NODE_HEAD.load(Ordering::SeqCst) > fence.candidate_head
        || source_hash.as_ref() != Some(&(fence.candidate_head, fence.owner_hash))
        || owner_frame.as_ref() != Some(&(fence.owner_epoch, fence.candidate_head, fence.owner_hash))
    {
        return Err("node source fence changed before durable intent");
    }
    Ok(NodeSourceCommitGuard { _lock: guard })
}

/// Publish the verified canonical owner frame under the same lock writers use for node head/hash
/// and invalidation. A same-height epoch or hash replacement invalidates all prior fences.
pub fn publish_owner_canonical_frame(epoch: u64, head: u64, hash: [u8; 32]) {
    let _guard = NODE_SOURCE_COMMIT_LOCK.lock().unwrap();
    *NODE_OWNER_CANONICAL_FRAME.lock().unwrap() = Some((epoch, head, hash));
    NODE_SOURCE_EPOCH.fetch_add(1, Ordering::SeqCst);
}

const MAX_CACHED_HEAD_PROOFS: usize = 512;

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct CanonicalHeadProof {
    pub number: u64,
    pub hash: [u8; 32],
    pub parent_hash: [u8; 32],
    pub recv_ns: u64,
}

#[derive(Default)]
struct HeadProofCacheState {
    proofs: BTreeMap<u64, CanonicalHeadProof>,
    highest: Option<u64>,
    anchor: Option<(u64, [u8; 32])>,
    invalid: Option<String>,
}

/// Bounded strict-mode cache of ACK/subscription-validated newHeads proofs.
/// Invalidity is sticky for the lifetime of a run and is never cleared by eviction.
#[derive(Default)]
pub struct CanonicalHeadProofCache {
    state: Mutex<HeadProofCacheState>,
    changed: Condvar,
}

impl CanonicalHeadProofCache {
    pub fn set_anchor(&self, number: u64, hash: [u8; 32]) -> Result<(), String> {
        let mut state = self.state.lock().map_err(|_| "head proof cache poisoned")?;
        if let Some((old_number, old_hash)) = state.anchor {
            if old_number != number || old_hash != hash {
                let reason = "canonical head proof anchor changed".to_owned();
                state.invalid = Some(reason.clone());
                self.changed.notify_all();
                return Err(reason);
            }
        }
        if let Some(proof) = state.proofs.get(&number) {
            if proof.hash != hash {
                let reason = format!("newHeads proof conflicts with anchor at height {number}");
                state.invalid = Some(reason.clone());
                self.changed.notify_all();
                return Err(reason);
            }
        }
        state.anchor = Some((number, hash));
        Ok(())
    }

    pub fn insert(&self, proof: CanonicalHeadProof) -> Result<(), String> {
        let mut state = self.state.lock().map_err(|_| "head proof cache poisoned")?;
        if let Some(reason) = &state.invalid {
            return Err(reason.clone());
        }
        if let Some((anchor_number, anchor_hash)) = state.anchor {
            if proof.number < anchor_number {
                let reason = "newHeads proof precedes canonical startup anchor".to_owned();
                state.invalid = Some(reason.clone());
                self.changed.notify_all();
                return Err(reason);
            }
            if proof.number == anchor_number && proof.hash != anchor_hash {
                let reason = format!("newHeads proof conflicts with anchor at height {anchor_number}");
                state.invalid = Some(reason.clone());
                self.changed.notify_all();
                return Err(reason);
            }
        }
        if let Some(highest) = state.highest {
            if proof.number.saturating_add(MAX_CACHED_HEAD_PROOFS as u64) <= highest {
                let reason = "newHeads proof older than retained cache window".to_owned();
                state.invalid = Some(reason.clone());
                self.changed.notify_all();
                return Err(reason);
            }
        }
        if let Some(previous) = state.proofs.get(&proof.number) {
            if previous.hash != proof.hash || previous.parent_hash != proof.parent_hash {
                let reason = format!("conflicting newHeads proof at height {}", proof.number);
                state.invalid = Some(reason.clone());
                self.changed.notify_all();
                return Err(reason);
            }
        } else {
            state.proofs.insert(proof.number, proof.clone());
        }
        state.highest = Some(state.highest.map_or(proof.number, |n| n.max(proof.number)));
        while state.proofs.len() > MAX_CACHED_HEAD_PROOFS {
            if let Some(oldest) = state.proofs.keys().next().copied() {
                state.proofs.remove(&oldest);
            }
        }
        self.changed.notify_all();
        Ok(())
    }

    pub fn get_or_wait(
        &self,
        number: u64,
        wait: Duration,
    ) -> Result<Option<CanonicalHeadProof>, String> {
        let deadline = Instant::now() + wait;
        let mut state = self.state.lock().map_err(|_| "head proof cache poisoned")?;
        loop {
            if let Some(reason) = &state.invalid {
                return Err(reason.clone());
            }
            if let Some(proof) = state.proofs.get(&number) {
                return Ok(Some(proof.clone()));
            }
            if wait.is_zero() {
                return Ok(None);
            }
            let remaining = deadline.saturating_duration_since(Instant::now());
            if remaining.is_zero() {
                return Ok(None);
            }
            let (next, timed) = self
                .changed
                .wait_timeout(state, remaining)
                .map_err(|_| "head proof cache poisoned")?;
            state = next;
            if timed.timed_out() && !state.proofs.contains_key(&number) {
                return match &state.invalid {
                    Some(reason) => Err(reason.clone()),
                    None => Ok(None),
                };
            }
        }
    }
}

pub fn node_source_invalid() -> bool { NODE_SOURCE_INVALID.load(Ordering::SeqCst) }
fn invalidate_node_source() {
    let _guard = NODE_SOURCE_COMMIT_LOCK.lock().unwrap();
    NODE_SOURCE_INVALID.store(true, Ordering::SeqCst);
    NODE_SOURCE_EPOCH.fetch_add(1, Ordering::SeqCst);
}
fn revoke_on_unstable_full_log(removed: bool, has_block_hash: bool) {
    if removed || !has_block_hash { invalidate_node_source(); }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct HeadStatus { pub age_ms: Option<u64>, pub ws_up: bool }

pub fn latest_node_head_status() -> HeadStatus {
    let updated = LAST_HEAD_UPDATE_MONO_NS.load(Ordering::SeqCst);
    HeadStatus { age_ms: (updated != 0).then(|| mono_ns().saturating_sub(updated) / 1_000_000), ws_up: NODE_WS_UP.load(Ordering::SeqCst) }
}

pub fn report_node_ws_down() { NODE_WS_UP.store(false, Ordering::SeqCst); }

/// Resets the process-local head before an engine run starts ingesting its configured node.
pub fn reset_latest_node_head(head: u64) {
    let _guard = NODE_SOURCE_COMMIT_LOCK.lock().unwrap();
    LATEST_NODE_HEAD.store(head, Ordering::SeqCst);
    LAST_HEAD_UPDATE_MONO_NS.store(0, Ordering::SeqCst);
    NODE_WS_UP.store(false, Ordering::SeqCst);
    NODE_SOURCE_INVALID.store(false, Ordering::SeqCst);
    NODE_SOURCE_EPOCH.fetch_add(1, Ordering::SeqCst);
    *NODE_SOURCE_HEAD_HASH.lock().unwrap() = None;
    *NODE_OWNER_CANONICAL_FRAME.lock().unwrap() = None;
}

/// Returns the latest head published by the node ingest thread.
pub fn latest_node_head() -> u64 {
    LATEST_NODE_HEAD.load(Ordering::SeqCst)
}

pub fn report_latest_node_head(head: u64) {
    report_latest_node_head_with_hash(head, None);
}

pub fn report_latest_node_head_with_hash(head: u64, head_hash: Option<[u8; 32]>) {
    let _guard = NODE_SOURCE_COMMIT_LOCK.lock().unwrap();
    LATEST_NODE_HEAD.fetch_max(head, Ordering::SeqCst);
    LAST_HEAD_UPDATE_MONO_NS.store(mono_ns().max(1), Ordering::SeqCst);
    NODE_WS_UP.store(true, Ordering::SeqCst);
    if let Some(hash) = head_hash {
        *NODE_SOURCE_HEAD_HASH.lock().unwrap() = Some((head, hash));
    }
    NODE_SOURCE_EPOCH.fetch_add(1, Ordering::SeqCst);
}

#[derive(Serialize)]
pub struct LogsFilter<'a> {
    pub address: &'a [String],
    pub topics: [&'a [&'static str]; 1],
}

#[derive(Serialize)]
pub struct SubscribeRequest<'a> {
    pub jsonrpc: &'static str,
    pub id: u64,
    pub method: &'static str,
    pub params: (&'static str, LogsFilter<'a>),
}

#[derive(Serialize)]
struct NewHeadsSubscribeRequest { jsonrpc: &'static str, id: u64, method: &'static str, params: [&'static str; 1] }

fn build_new_heads_subscribe_request() -> NewHeadsSubscribeRequest {
    NewHeadsSubscribeRequest { jsonrpc: "2.0", id: 3, method: "eth_subscribe", params: ["newHeads"] }
}

pub fn build_subscribe_request<'a>(
    addresses: &'a [String],
    full_logs: bool,
) -> SubscribeRequest<'a> {
    let topics_slice: &'static [&'static str] = if full_logs {
        &CORPUS_TOPICS
    } else {
        &COMPILED_TOPICS
    };
    SubscribeRequest {
        jsonrpc: "2.0",
        id: 2,
        method: "eth_subscribe",
        params: (
            "logs",
            LogsFilter {
                address: addresses,
                topics: [topics_slice],
            },
        ),
    }
}

#[derive(Serialize)]
struct BlockNumberRequest {
    jsonrpc: &'static str,
    id: u64,
    method: &'static str,
    params: [(); 0],
}

#[derive(Deserialize)]
struct NodeFrameBorrowed<'a> {
    #[serde(default, borrow)]
    #[allow(dead_code)]
    jsonrpc: Option<&'a str>,
    #[serde(default)]
    id: Option<u64>,
    #[serde(default, borrow)]
    method: Option<&'a str>,
    #[serde(default, borrow)]
    result: Option<&'a str>,
    #[serde(default, borrow)]
    params: Option<NodeParamsBorrowed<'a>>,
}

#[derive(Deserialize)]
struct NodeParamsBorrowed<'a> {
    #[serde(default, borrow)]
    #[allow(dead_code)]
    subscription: Option<&'a str>,
    #[serde(default, borrow)]
    result: Option<NodeLogBorrowed<'a>>,
}

#[derive(Deserialize)]
struct NodeLogBorrowed<'a> {
    address: &'a str,
    #[serde(rename = "blockNumber")]
    block_number: &'a str,
    data: &'a str,
    #[serde(rename = "logIndex")]
    log_index: &'a str,
    #[serde(default)]
    removed: bool,
    topics: Vec<&'a str>,
    #[serde(rename = "transactionHash")]
    transaction_hash: &'a str,
    #[serde(rename = "transactionIndex")]
    transaction_index: &'a str,
}

#[derive(Debug)]
pub enum NodeParsedFrame {
    Log(NodeLogEvent),
    FullLog(NodeFullLogEvent),
    Head(u64),
    HeadAt { block: u64, recv_ns: u64, source: &'static str, subscription_id: Option<String>, head_hash: Option<String>, parent_hash: Option<String> },
    HeadSubscriptionAck { accepted: bool, subscription_id: Option<String> },
    Ack(u64),
    Ignored,
}

fn newheads_ack_expired(strict: bool, ready: bool, reported: bool, deadline: Instant, now: Instant) -> bool {
    strict && !ready && !reported && now >= deadline
}

fn publish_frame_head(frame: &NodeParsedFrame) -> Option<u64> {
    let head = match frame {
        NodeParsedFrame::Log(log) => log.block,
        NodeParsedFrame::FullLog(log) => log.block,
        NodeParsedFrame::Head(block) => *block,
        NodeParsedFrame::HeadAt { block, .. } => *block,
        NodeParsedFrame::Ack(_) | NodeParsedFrame::HeadSubscriptionAck { .. } | NodeParsedFrame::Ignored => return None,
    };
    let head_hash = match frame {
        NodeParsedFrame::HeadAt { head_hash: Some(hash), .. } => decode_hex_exact::<32>(hash).ok(),
        _ => None,
    };
    report_latest_node_head_with_hash(head, head_hash);
    Some(head)
}

pub fn parse_node_frame(
    raw: &str,
    recv_ns: u64,
    parsed_ns: u64,
) -> Result<NodeParsedFrame, String> {
    let frame: NodeFrameBorrowed = serde_json::from_str(raw).map_err(|e| e.to_string())?;

    if let Some(method) = frame.method {
        if method == "eth_subscription" {
            let params = frame
                .params
                .ok_or_else(|| "missing params in eth_subscription".to_string())?;
            let log = params
                .result
                .ok_or_else(|| "missing result in eth_subscription params".to_string())?;

            let block = parse_hex_u64(log.block_number)?;
            let tx_hash = decode_hex_exact::<32>(log.transaction_hash)?;
            let tx_index = parse_hex_u64(log.transaction_index)?;
            let log_index = parse_hex_u64(log.log_index)?;
            let address = decode_hex_exact::<20>(log.address)?;

            if log.topics.is_empty() {
                return Err("empty topics array in log".to_string());
            }
            let topic0 = decode_hex_exact::<32>(log.topics[0])?;

            let data_clean = log
                .data
                .strip_prefix("0x")
                .or_else(|| log.data.strip_prefix("0X"))
                .unwrap_or(log.data);
            let data_len = data_clean.len() / 2;

            return Ok(NodeParsedFrame::Log(NodeLogEvent {
                recv_ns,
                parsed_ns,
                block,
                tx_hash,
                tx_index,
                log_index,
                address,
                topic0,
                removed: log.removed,
                data_len,
            }));
        }
    }

    if let Some(id) = frame.id {
        if id == 1 {
            if let Some(res) = frame.result {
                let block = parse_hex_u64(res)?;
                return Ok(NodeParsedFrame::Head(block));
            }
        }
        return Ok(NodeParsedFrame::Ack(id));
    }

    Ok(NodeParsedFrame::Ignored)
}

#[derive(Deserialize)]
struct NodeFrameFullBorrowed<'a> {
    #[serde(default, borrow)]
    #[allow(dead_code)]
    jsonrpc: Option<&'a str>,
    #[serde(default)]
    id: Option<u64>,
    #[serde(default, borrow)]
    method: Option<&'a str>,
    #[serde(default, borrow)]
    result: Option<&'a str>,
    #[serde(default, borrow)]
    params: Option<NodeParamsFullBorrowed<'a>>,
}

#[derive(Deserialize)]
struct NewHeadsFrame<'a> {
    #[serde(default, borrow)] method: Option<&'a str>,
    #[serde(default, borrow)] params: Option<NewHeadsParams<'a>>,
    #[serde(default)] id: Option<u64>,
    #[serde(default, borrow)] result: Option<&'a str>,
    #[serde(default)] error: Option<serde_json::Value>,
}

#[derive(Deserialize)]
struct NewHeadsParams<'a> {
    #[serde(default, borrow)] subscription: Option<&'a str>,
    #[serde(default, borrow)] result: Option<NewHeadResult<'a>>,
}

#[derive(Deserialize)]
struct NewHeadResult<'a> {
    #[serde(default, borrow)] number: Option<&'a str>,
    #[serde(default, borrow, rename = "blockNumber")] block_number: Option<&'a str>,
    #[serde(default, borrow)] hash: Option<&'a str>,
    #[serde(default, borrow, rename = "parentHash")] parent_hash: Option<&'a str>,
}

fn parse_new_heads_or_ack(raw: &str, recv_ns: u64) -> Result<Option<NodeParsedFrame>, String> {
    let frame: NewHeadsFrame = serde_json::from_str(raw).map_err(|e| e.to_string())?;
    if frame.id == Some(3) {
        let subscription_id = frame.result.filter(|r| !r.is_empty()).map(str::to_owned);
        let accepted = subscription_id.is_some() && frame.error.is_none();
        return Ok(Some(NodeParsedFrame::HeadSubscriptionAck { accepted, subscription_id }));
    }
    if frame.method == Some("eth_subscription") {
        if let Some(params) = frame.params {
            if let Some(result) = params.result {
                if let Some(number) = result.number {
                    let proof = match (result.hash, result.parent_hash) {
                        (None, None) => (None, None),
                        (Some(hash), Some(parent)) => {
                            decode_hex_exact::<32>(hash)?;
                            decode_hex_exact::<32>(parent)?;
                            (Some(hash.to_owned()), Some(parent.to_owned()))
                        }
                        _ => return Err("newHeads header has only one of hash/parentHash".into()),
                    };
                    return Ok(Some(NodeParsedFrame::HeadAt {
                        block: parse_hex_u64(number)?,
                        recv_ns,
                        source: "newheads",
                        subscription_id: params.subscription.map(str::to_owned),
                        head_hash: proof.0,
                        parent_hash: proof.1,
                    }));
                } else if result.block_number.is_none() {
                    return Err("newHeads header missing number".into());
                }
            }
        }
    }
    Ok(None)
}

#[derive(Deserialize)]
struct NodeParamsFullBorrowed<'a> {
    #[serde(default, borrow)]
    #[allow(dead_code)]
    subscription: Option<&'a str>,
    #[serde(default, borrow)]
    result: Option<NodeLogFullBorrowed<'a>>,
}

#[derive(Deserialize)]
struct NodeLogFullBorrowed<'a> {
    address: &'a str,
    #[serde(rename = "blockHash", default, borrow)]
    block_hash: Option<&'a str>,
    #[serde(rename = "blockNumber")]
    block_number: &'a str,
    data: &'a str,
    #[serde(rename = "logIndex")]
    log_index: &'a str,
    #[serde(default)]
    removed: bool,
    topics: Vec<&'a str>,
    #[serde(rename = "transactionHash")]
    transaction_hash: &'a str,
    #[serde(rename = "transactionIndex")]
    transaction_index: &'a str,
}

pub fn parse_node_frame_full(
    raw: &str,
    recv_ns: u64,
    parsed_ns: u64,
) -> Result<NodeParsedFrame, String> {
    if let Some(frame) = parse_new_heads_or_ack(raw, recv_ns)? { return Ok(frame); }
    let frame: NodeFrameFullBorrowed = serde_json::from_str(raw).map_err(|e| e.to_string())?;

    if let Some(method) = frame.method {
        if method == "eth_subscription" {
            let params = frame
                .params
                .ok_or_else(|| "missing params in eth_subscription".to_string())?;
            let log = params
                .result
                .ok_or_else(|| "missing result in eth_subscription params".to_string())?;

            let block = parse_hex_u64(log.block_number)?;
            let tx_hash = decode_hex_exact::<32>(log.transaction_hash)?;
            let tx_index = parse_hex_u64(log.transaction_index)?;
            let log_index = parse_hex_u64(log.log_index)?;
            let address = decode_hex_exact::<20>(log.address)?;

            if log.topics.is_empty() {
                return Err("empty topics array in log".to_string());
            }
            let topic0 = decode_hex_exact::<32>(log.topics[0])?;
            let mut topics = Vec::with_capacity(log.topics.len());
            for t in &log.topics {
                topics.push(decode_hex_exact::<32>(t)?);
            }

            let data_clean = log
                .data
                .strip_prefix("0x")
                .or_else(|| log.data.strip_prefix("0X"))
                .unwrap_or(log.data);
            let data = decode_hex_bytes(data_clean)?;
            let data_len = data.len();

            let block_hash = match log.block_hash {
                Some(h) if !h.is_empty() && h != "0x" => Some(decode_hex_exact::<32>(h)?),
                _ => None,
            };

            return Ok(NodeParsedFrame::FullLog(NodeFullLogEvent {
                recv_ns,
                recv_wall_bits: None,
                parsed_ns,
                block,
                tx_hash,
                tx_index,
                log_index,
                address,
                topic0,
                removed: log.removed,
                data_len,
                topics,
                data,
                block_hash,
            }));
        }
    }

    if let Some(id) = frame.id {
        if id == 1 {
            if let Some(res) = frame.result {
                let block = parse_hex_u64(res)?;
                return Ok(NodeParsedFrame::HeadAt { block, recv_ns, source: "poll-head", subscription_id: None, head_hash: None, parent_hash: None });
            }
        }
        return Ok(NodeParsedFrame::Ack(id));
    }

    Ok(NodeParsedFrame::Ignored)
}

pub struct NodeIngestConfig {
    pub node_ws: String,
    pub addresses: Vec<String>,
    pub node_core: Option<usize>,
    pub tx: Sender<HotpathEvent>,
    pub stop_flag: Arc<AtomicBool>,
    pub counters: crate::stats::LiveCounters,
    pub health: Option<crate::health::HealthTracker>,
    pub full_logs: bool,
    /// Subscribe to newHeads only for canonical block-final runs; legacy callers keep polling.
    pub canonical_head_subscription: bool,
    /// Populated only for strict canonical runs; legacy node ingestion never caches heads.
    pub canonical_head_proofs: Option<Arc<CanonicalHeadProofCache>>,
}

pub fn run_node_ingest(config: NodeIngestConfig) {
    if let Some(ref h) = config.health {
        h.mark_started(crate::health::WorkerId::NodeIngest);
    }
    let _ = pin_current_thread("node_ingest", config.node_core);

    let tls_config = if config.node_ws.starts_with("wss://") {
        crate::feed::build_tls_client_config(&[]).ok()
    } else {
        None
    };

    let mut backoff = Duration::from_millis(500);
    let max_backoff = Duration::from_secs(10);
    let mut ever_connected = false;

    while !config.stop_flag.load(Ordering::Relaxed) {
        report_node_ws_down();
        match WebSocket::connect(&config.node_ws, &[], tls_config.clone(), true) {
            Ok(mut ws) => {
                if ever_connected {
                    invalidate_node_source();
                    config.counters.reconnects_node.fetch_add(1, Ordering::Relaxed);
                    let _ = config.tx.try_send(HotpathEvent::reconnect(
                        "node",
                        "reconnected after disconnect",
                    ));
                }
                ever_connected = true;
                backoff = Duration::from_millis(500);
                report_node_ws_down();
                let _ = ws.set_nodelay(true);
                // Keep the receive cadence below the 300 ms in-flight expiry so a quiet
                // chain is actively confirmed before the head freshness gate can expire.
                let _ = ws.set_read_timeout(Some(Duration::from_millis(100)));

                // Send one eth_blockNumber on connect (id: 1)
                let bn_req = BlockNumberRequest {
                    jsonrpc: "2.0",
                    id: 1,
                    method: "eth_blockNumber",
                    params: [],
                };
                let mut head_poll_in_flight = false;
                if let Ok(json) = serde_json::to_string(&bn_req) {
                    head_poll_in_flight = ws.write_text(&json).is_ok();
                }
                let mut next_head_poll = Instant::now() + Duration::from_millis(100);
                let mut head_subscription_ready = false;
                let mut head_subscription_failure_reported = false;
                let mut new_heads_subscription_id: Option<String> = None;

                // Send eth_subscribe (id: 2)
                let sub_req = build_subscribe_request(&config.addresses, config.full_logs);
                if let Ok(json) = serde_json::to_string(&sub_req) {
                    if let Err(e) = ws.write_text(&json) {
                        invalidate_node_source();
                        eprintln!("[node] failed to send eth_subscribe: {}", e);
                        continue;
                    }
                }
                if config.canonical_head_subscription {
                    let request = build_new_heads_subscribe_request();
                    let sent = serde_json::to_string(&request).map_err(|e| e.to_string())
                        .and_then(|json| ws.write_text(&json).map_err(|e| e.to_string()));
                    if let Err(e) = sent {
                        invalidate_node_source();
                        let _ = config.tx.try_send(HotpathEvent::parse_error("node-newheads", mono_ns(), format!("subscribe send failed: {e}")));
                        continue;
                    }
                }
                let head_subscribe_deadline = Instant::now() + Duration::from_secs(2);

                while !config.stop_flag.load(Ordering::Relaxed) {
                    let msg = match ws.read_message() {
                        Ok(m) => m,
                        Err(WsError::Io(ref e))
                            if e.kind() == std::io::ErrorKind::WouldBlock
                                || e.kind() == std::io::ErrorKind::TimedOut =>
                        {
                            let now = Instant::now();
                            if newheads_ack_expired(config.canonical_head_subscription, head_subscription_ready,
                                head_subscription_failure_reported, head_subscribe_deadline, now) {
                                head_subscription_failure_reported = true;
                                invalidate_node_source();
                                let _ = config.tx.try_send(HotpathEvent::parse_error("node-newheads", mono_ns(), "newHeads subscription acknowledgement timed out"));
                            }
                            if head_poll_in_flight && now >= next_head_poll + Duration::from_millis(300) {
                                head_poll_in_flight = false;
                            }
                            if !head_subscription_ready && !head_poll_in_flight && now >= next_head_poll {
                                if let Ok(json) = serde_json::to_string(&bn_req) {
                                    if ws.write_text(&json).is_err() {
                                        invalidate_node_source();
                                        break;
                                    }
                                    head_poll_in_flight = true;
                                    next_head_poll = now + Duration::from_millis(100);
                                }
                            }
                            continue;
                        }
                        Err(e) => {
                            report_node_ws_down();
                            invalidate_node_source();
                            eprintln!("[node] read error: {}", e);
                            let _ = config.tx.try_send(HotpathEvent::reconnect(
                                "node",
                                format!("read error: {}", e),
                            ));
                            break;
                        }
                    };

                    let t_recv = mono_ns();

                    if newheads_ack_expired(config.canonical_head_subscription, head_subscription_ready,
                        head_subscription_failure_reported, head_subscribe_deadline, Instant::now()) {
                        head_subscription_failure_reported = true;
                        invalidate_node_source();
                        let _ = config.tx.try_send(HotpathEvent::parse_error("node-newheads", t_recv, "newHeads subscription acknowledgement timed out"));
                    }

                    match msg {
                        WsMessage::Text(text, _) => {
                            config.counters.node_frames.fetch_add(1, Ordering::Relaxed);
                            let t_parsed_start = mono_ns();
                            let parsed = if config.full_logs {
                                parse_node_frame_full(&text, t_recv, t_parsed_start)
                            } else {
                                parse_node_frame(&text, t_recv, t_parsed_start)
                            };
                            let t_parsed = mono_ns();

                            if let Ok(frame) = &parsed {
                                publish_frame_head(frame);
                            }

                            match parsed {
                                Ok(NodeParsedFrame::Log(mut log_event)) => {
                                    log_event.parsed_ns = t_parsed;
                                    config.counters.node_logs.fetch_add(1, Ordering::Relaxed);
                                    if config.tx.try_send(HotpathEvent::NodeLog(log_event)).is_err() {
                                        config.counters.dropped.fetch_add(1, Ordering::Relaxed);
                                        invalidate_node_source();
                                    }
                                }
                                Ok(NodeParsedFrame::FullLog(mut full_log)) => {
                                    full_log.parsed_ns = t_parsed;
                                    full_log.recv_wall_bits = Some(std::time::SystemTime::now()
                                        .duration_since(std::time::UNIX_EPOCH).unwrap_or_default().as_secs_f64().to_bits());
                                    revoke_on_unstable_full_log(full_log.removed, full_log.block_hash.is_some());
                                    config.counters.node_logs.fetch_add(1, Ordering::Relaxed);
                                    if config.tx.try_send(HotpathEvent::NodeFullLog(full_log)).is_err() {
                                        config.counters.dropped.fetch_add(1, Ordering::Relaxed);
                                        invalidate_node_source();
                                    }
                                }
                                Ok(NodeParsedFrame::Head(block)) => {
                                    head_poll_in_flight = false;
                                    next_head_poll = Instant::now() + Duration::from_millis(100);
                                    let prev = config.counters.node_start_block.load(Ordering::Relaxed);
                                    if prev == 0 {
                                        config.counters.node_start_block.store(block, Ordering::Relaxed);
                                    }
                                    if config.tx
                                        .try_send(HotpathEvent::node_head0(block))
                                        .is_err()
                                    {
                                        config.counters.dropped.fetch_add(1, Ordering::Relaxed);
                                        invalidate_node_source();
                                    }
                                }
                                Ok(NodeParsedFrame::HeadAt { block, recv_ns, source, subscription_id, head_hash, parent_hash }) => {
                                    if source == "newheads" && (!head_subscription_ready || subscription_id.as_deref() != new_heads_subscription_id.as_deref()) {
                                        invalidate_node_source();
                                        let _ = config.tx.try_send(HotpathEvent::parse_error("node-newheads", recv_ns, "newHeads notification subscription identity mismatch"));
                                        continue;
                                    }
                                    if source == "newheads" {
                                        if let (Some(hash), Some(parent_hash), Some(cache)) =
                                            (head_hash.as_deref(), parent_hash.as_deref(), config.canonical_head_proofs.as_ref())
                                        {
                                            let proof = match (decode_hex_exact::<32>(hash), decode_hex_exact::<32>(parent_hash)) {
                                                (Ok(hash), Ok(parent_hash)) => CanonicalHeadProof {
                                                    number: block,
                                                    hash,
                                                    parent_hash,
                                                    recv_ns,
                                                },
                                                _ => {
                                                    invalidate_node_source();
                                                    let _ = config.tx.try_send(HotpathEvent::parse_error("node-newheads", recv_ns, "newHeads proof changed after parse"));
                                                    continue;
                                                }
                                            };
                                            if let Err(reason) = cache.insert(proof) {
                                                invalidate_node_source();
                                                let _ = config.tx.try_send(HotpathEvent::parse_error("node-newheads", recv_ns, reason));
                                                continue;
                                            }
                                        }
                                    }
                                    head_poll_in_flight = false;
                                    next_head_poll = Instant::now() + Duration::from_millis(100);
                                    let prev = config.counters.node_start_block.load(Ordering::Relaxed);
                                    if prev == 0 { config.counters.node_start_block.store(block, Ordering::Relaxed); }
                                    let event = if config.canonical_head_subscription {
                                        match (head_hash, parent_hash) {
                                            (Some(hash), Some(parent)) => HotpathEvent::node_head0_with_proof(block, recv_ns, source, hash, parent),
                                            _ => HotpathEvent::node_head0_observed(block, recv_ns, source),
                                        }
                                    } else { HotpathEvent::node_head0(block) };
                                    if config.tx.try_send(event).is_err() {
                                        config.counters.dropped.fetch_add(1, Ordering::Relaxed);
                                        invalidate_node_source();
                                    }
                                }
                                Ok(NodeParsedFrame::HeadSubscriptionAck { accepted: true, subscription_id: Some(subscription_id) }) if !head_subscription_failure_reported => {
                                    new_heads_subscription_id = Some(subscription_id);
                                    head_subscription_ready = true;
                                }
                                Ok(NodeParsedFrame::HeadSubscriptionAck { .. }) => {
                                    head_subscription_failure_reported = true;
                                    invalidate_node_source();
                                    let _ = config.tx.try_send(HotpathEvent::parse_error("node-newheads", t_recv, "newHeads subscription rejected"));
                                }
                                Ok(NodeParsedFrame::Ack(_id)) => {
                                    // Ack received
                                    config.counters.node_sub_acked.store(true, Ordering::Relaxed);
                                }
                                Ok(NodeParsedFrame::Ignored) => {
                                    // Non-log frame
                                }
                                Err(err) => {
                                    config.counters.parse_errors_node.fetch_add(1, Ordering::Relaxed);
                                    invalidate_node_source();
                                    let snippet = truncate_snippet(&text, 200);
                                    if config.tx
                                        .try_send(HotpathEvent::parse_error(
                                            "node", t_recv, snippet,
                                        ))
                                        .is_err()
                                    {
                                        config.counters.dropped.fetch_add(1, Ordering::Relaxed);
                                    }
                                    eprintln!("[node] parse error: {}", err);
                                }
                            }
                        }
                        WsMessage::Binary(_, _) => { invalidate_node_source(); }
                        WsMessage::Ping(_) => {}
                        WsMessage::Pong(_) => {}
                        WsMessage::Close(_) => {
                            report_node_ws_down();
                            invalidate_node_source();
                            eprintln!("[node] connection closed by peer");
                            let _ = config.tx.try_send(HotpathEvent::reconnect(
                                "node",
                                "closed by peer",
                            ));
                            break;
                        }
                    }
                }
            }
            Err(e) => {
                eprintln!("[node] connect failed: {}", e);
                if ever_connected {
                    invalidate_node_source();
                    config.counters.reconnects_node.fetch_add(1, Ordering::Relaxed);
                    let _ = config.tx.try_send(HotpathEvent::reconnect(
                        "node",
                        format!("connect failed: {}", e),
                    ));
                }
                std::thread::sleep(backoff);
                backoff = (backoff * 2).min(max_backoff);
            }
        }
    }

    if let Some(ref h) = config.health {
        let stop_requested = config.stop_flag.load(Ordering::Relaxed);
        h.mark_exited(crate::health::WorkerId::NodeIngest, stop_requested);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn newheads_ack_deadline_fails_closed_even_when_reads_keep_succeeding() {
        let deadline = Instant::now();
        let after = deadline + Duration::from_millis(1);
        assert!(newheads_ack_expired(true, false, false, deadline, after));
        assert!(!newheads_ack_expired(true, true, false, deadline, after));
        assert!(!newheads_ack_expired(true, false, true, deadline, after));
        assert!(!newheads_ack_expired(false, false, false, deadline, after));
    }

    #[test]
    fn test_parse_node_block_number_ack() {
        let raw = r#"{"jsonrpc":"2.0","id":1,"result":"0x18e8000"}"#;
        let res = parse_node_frame(raw, 100, 200).unwrap();
        match res {
            NodeParsedFrame::Head(b) => assert_eq!(b, 0x18e8000),
            _ => panic!("expected Head"),
        }
    }

    #[test]
    fn parses_newheads_with_original_receive_stamp_and_poll_source() {
        let raw = r#"{"jsonrpc":"2.0","method":"eth_subscription","params":{"subscription":"0xhead","result":{"number":"0x18e8001","hash":"0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","parentHash":"0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"}}}"#;
        assert!(matches!(parse_node_frame_full(raw, 123_456, 123_999).unwrap(), NodeParsedFrame::HeadAt { block: 0x18e8001, recv_ns: 123_456, source: "newheads", subscription_id: Some(id), head_hash: Some(_), parent_hash: Some(_) } if id == "0xhead"));
        let poll = r#"{"jsonrpc":"2.0","id":1,"result":"0x18e8002"}"#;
        assert!(matches!(parse_node_frame_full(poll, 222, 333).unwrap(), NodeParsedFrame::HeadAt { block: 0x18e8002, recv_ns: 222, source: "poll-head", subscription_id: None, head_hash: None, parent_hash: None }));
        let ack = r#"{"jsonrpc":"2.0","id":3,"result":"0xhead"}"#;
        assert!(matches!(parse_node_frame_full(ack, 1, 2).unwrap(), NodeParsedFrame::HeadSubscriptionAck { accepted: true, subscription_id: Some(id) } if id == "0xhead"));
        let rejected = r#"{"jsonrpc":"2.0","id":3,"error":{"code":-32601,"message":"unsupported"}}"#;
        assert!(matches!(parse_node_frame_full(rejected, 1, 2).unwrap(), NodeParsedFrame::HeadSubscriptionAck { accepted: false, subscription_id: None }));
        let incomplete = r#"{"jsonrpc":"2.0","method":"eth_subscription","params":{"subscription":"0xhead","result":{"number":"0x18e8001","hash":"0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"}}}"#;
        assert!(parse_node_frame_full(incomplete, 1, 2).unwrap_err().contains("only one of hash/parentHash"));
        let malformed_hash = format!("0x{}", "z".repeat(64));
        let malformed = format!(r#"{{"jsonrpc":"2.0","method":"eth_subscription","params":{{"subscription":"0xhead","result":{{"number":"0x18e8001","hash":"{malformed_hash}","parentHash":"0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"}}}}}}"#);
        assert!(parse_node_frame_full(&malformed, 1, 2).unwrap_err().contains("invalid hex character"));
    }

    #[test]
    fn head_proof_cache_conflicts_are_sticky_and_bounded() {
        let cache = CanonicalHeadProofCache::default();
        cache.insert(CanonicalHeadProof { number: 100, hash: [1; 32], parent_hash: [9; 32], recv_ns: 10 }).unwrap();
        assert_eq!(cache.get_or_wait(100, Duration::ZERO).unwrap().unwrap().recv_ns, 10);
        let err = cache.insert(CanonicalHeadProof { number: 100, hash: [2; 32], parent_hash: [9; 32], recv_ns: 11 }).unwrap_err();
        assert!(err.contains("conflicting newHeads proof"));
        assert!(cache.insert(CanonicalHeadProof { number: 101, hash: [3; 32], parent_hash: [1; 32], recv_ns: 12 }).unwrap_err().contains("conflicting"));
        assert!(cache.get_or_wait(101, Duration::ZERO).unwrap_err().contains("conflicting"));
    }

    #[test]
    fn head_proof_cache_conflicts_with_startup_anchor_fail_closed() {
        let cache = CanonicalHeadProofCache::default();
        cache.set_anchor(50, [5; 32]).unwrap();
        assert!(cache.insert(CanonicalHeadProof { number: 49, hash: [4; 32], parent_hash: [3; 32], recv_ns: 10 }).unwrap_err().contains("precedes"));
        assert!(cache.get_or_wait(51, Duration::ZERO).unwrap_err().contains("precedes"));

        let other = CanonicalHeadProofCache::default();
        other.set_anchor(50, [5; 32]).unwrap();
        assert!(other.insert(CanonicalHeadProof { number: 50, hash: [6; 32], parent_hash: [4; 32], recv_ns: 11 }).unwrap_err().contains("conflicts with anchor"));
    }

    #[test]
    fn head_proof_cache_rejects_entries_older_than_retained_range() {
        let cache = CanonicalHeadProofCache::default();
        cache.insert(CanonicalHeadProof { number: 1_000, hash: [1; 32], parent_hash: [9; 32], recv_ns: 10 }).unwrap();
        let err = cache.insert(CanonicalHeadProof { number: 487, hash: [2; 32], parent_hash: [1; 32], recv_ns: 11 }).unwrap_err();
        assert!(err.contains("older than retained"));
        assert!(cache.get_or_wait(1_000, Duration::ZERO).unwrap_err().contains("older than retained"));
    }

    #[test]
    fn head_proof_cache_retains_only_latest_512_heights() {
        let cache = CanonicalHeadProofCache::default();
        for number in 1..=600 {
            cache.insert(CanonicalHeadProof {
                number,
                hash: [number as u8; 32],
                parent_hash: [(number - 1) as u8; 32],
                recv_ns: number,
            }).unwrap();
        }
        let state = cache.state.lock().unwrap();
        assert_eq!(state.proofs.len(), MAX_CACHED_HEAD_PROOFS);
        assert!(!state.proofs.contains_key(&88));
        assert!(state.proofs.contains_key(&89));
        assert!(state.proofs.contains_key(&600));
    }

    #[test]
    fn head_proof_cache_wait_wakes_only_for_requested_height() {
        let cache = Arc::new(CanonicalHeadProofCache::default());
        let producer = cache.clone();
        let thread = std::thread::spawn(move || {
            std::thread::sleep(Duration::from_micros(100));
            producer.insert(CanonicalHeadProof { number: 22, hash: [2; 32], parent_hash: [1; 32], recv_ns: 55 }).unwrap();
        });
        assert_eq!(cache.get_or_wait(22, Duration::from_millis(1)).unwrap().unwrap().recv_ns, 55);
        thread.join().unwrap();
        assert!(cache.get_or_wait(23, Duration::from_micros(100)).unwrap().is_none());
    }

    #[test]
    fn test_parse_node_subscribe_ack() {
        let raw = r#"{"jsonrpc":"2.0","id":2,"result":"0x4a8b1234"}"#;
        let res = parse_node_frame(raw, 100, 200).unwrap();
        match res {
            NodeParsedFrame::Ack(id) => assert_eq!(id, 2),
            _ => panic!("expected Ack"),
        }
    }

    #[test]
    fn test_parse_node_log_frame() {
        let raw = r#"{
            "jsonrpc": "2.0",
            "method": "eth_subscription",
            "params": {
                "subscription": "0x4a8b1234",
                "result": {
                    "address": "0x8366a39cc670b4001a1121b8f6a443a643e40951",
                    "blockNumber": "0x42ac65a",
                    "data": "0x12345678",
                    "logIndex": "0x4",
                    "removed": false,
                    "topics": [
                        "0x1c411e9a96e071241c2f21f7726b17ae89e3cab4c78be50e062b03a9fffbbad1"
                    ],
                    "transactionHash": "0x10493b53edc2627e46e759a9f1350f5ca72337362e5d7d11de901bc009a58541",
                    "transactionIndex": "0x1"
                }
            }
        }"#;

        let res = parse_node_frame(raw, 100, 200).unwrap();
        match res {
            NodeParsedFrame::Log(log) => {
                assert_eq!(log.block, 0x42ac65a);
                assert_eq!(log.log_index, 4);
                assert_eq!(log.tx_index, 1);
                assert_eq!(log.data_len, 4);
                assert!(!log.removed);
                assert_eq!(
                    crate::event::encode_hex_prefixed(&log.address),
                    "0x8366a39cc670b4001a1121b8f6a443a643e40951"
                );
                assert_eq!(
                    crate::event::encode_hex_prefixed(&log.topic0),
                    "0x1c411e9a96e071241c2f21f7726b17ae89e3cab4c78be50e062b03a9fffbbad1"
                );
            }
            _ => panic!("expected Log"),
        }
    }

    #[test]
    fn test_parse_node_frame_full_captured_fixtures() {
        // V3 swap frame with blockHash and 3 topics
        let raw_v3 = r#"{
            "jsonrpc": "2.0",
            "method": "eth_subscription",
            "params": {
                "subscription": "0x4a8b1234567890ab",
                "result": {
                    "address": "0x88e6a0c2ddd26feeb64f039a2c41296fcb3f5640",
                    "blockHash": "0x4386927f04130ab45241c3774dc8a0c7c64a0ff40eaa1a56470d03ea1f23a41b",
                    "blockNumber": "0x18e8002",
                    "data": "0x12345678",
                    "logIndex": "0x1a",
                    "removed": false,
                    "topics": [
                        "0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67",
                        "0x00000000000000000000000068b3465833fb72a70ecdf485e0e4c7bd8665fc45",
                        "0x00000000000000000000000068b3465833fb72a70ecdf485e0e4c7bd8665fc45"
                    ],
                    "transactionHash": "0x7d6a545c929a59b9fd05a140f80bc2555bbd690a7da114d682dd40082987114b",
                    "transactionIndex": "0x7"
                }
            }
        }"#;

        let res = parse_node_frame_full(raw_v3, 100, 200).expect("must parse V3 full log");
        match res {
            NodeParsedFrame::FullLog(log) => {
                assert_eq!(log.recv_ns, 100);
                assert_eq!(log.block, 0x18e8002);
                assert_eq!(log.tx_index, 7);
                assert_eq!(log.log_index, 0x1a);
                assert_eq!(log.data, vec![0x12, 0x34, 0x56, 0x78]);
                assert_eq!(log.data_len, 4);
                assert!(!log.removed);
                assert_eq!(log.topics.len(), 3);
                assert_eq!(
                    crate::event::encode_hex_prefixed(&log.topic0),
                    "0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67"
                );
                assert_eq!(
                    crate::event::encode_hex_prefixed(&log.topics[1]),
                    "0x00000000000000000000000068b3465833fb72a70ecdf485e0e4c7bd8665fc45"
                );
                assert!(log.block_hash.is_some());
                assert_eq!(
                    crate::event::encode_hex_prefixed(&log.block_hash.unwrap()),
                    "0x4386927f04130ab45241c3774dc8a0c7c64a0ff40eaa1a56470d03ea1f23a41b"
                );
            }
            _ => panic!("expected FullLog"),
        }

        // V4 swap removed frame
        let raw_v4 = r#"{
            "jsonrpc": "2.0",
            "method": "eth_subscription",
            "params": {
                "subscription": "0x4a8b1234567890ab",
                "result": {
                    "address": "0x8366a39cc670b4001a1121b8f6a443a643e40951",
                    "blockHash": "0xf0897f3a2e1ab0f5d6b7c653ffaab6d3a22560b250a472c16a6df80341127bd9",
                    "blockNumber": "0x42ac65a",
                    "data": "0xabcd",
                    "logIndex": "0x4",
                    "removed": true,
                    "topics": [
                        "0x40e9cecb9f5f1f1c5b9c97dec2917b7ee92e57ba5563708daca94dd84ad7112f"
                    ],
                    "transactionHash": "0x10493b53edc2627e46e759a9f1350f5ca72337362e5d7d11de901bc009a58541",
                    "transactionIndex": "0x1"
                }
            }
        }"#;

        let res_v4 = parse_node_frame_full(raw_v4, 300, 400).expect("must parse V4 full log");
        match res_v4 {
            NodeParsedFrame::FullLog(log) => {
                assert!(log.removed);
                assert_eq!(log.data, vec![0xab, 0xcd]);
                assert_eq!(log.data_len, 2);
                assert_eq!(log.topics.len(), 1);
                assert_eq!(
                    crate::event::encode_hex_prefixed(&log.block_hash.unwrap()),
                    "0xf0897f3a2e1ab0f5d6b7c653ffaab6d3a22560b250a472c16a6df80341127bd9"
                );
            }
            _ => panic!("expected FullLog"),
        }
    }

    #[test]
    fn test_subscribe_request_serialization_legacy_byte_identical_and_full_logs() {
        let addresses = vec![
            "0x1111111111111111111111111111111111111111".to_string(),
            "0x2222222222222222222222222222222222222222".to_string(),
        ];

        // 1. Legacy exact struct definition
        #[derive(Serialize)]
        struct LegacyLogsFilter<'a> {
            address: &'a [String],
            topics: [&'static [&'static str; 5]; 1],
        }

        #[derive(Serialize)]
        struct LegacySubscribeRequest<'a> {
            jsonrpc: &'static str,
            id: u64,
            method: &'static str,
            params: (&'static str, LegacyLogsFilter<'a>),
        }

        let legacy_req = LegacySubscribeRequest {
            jsonrpc: "2.0",
            id: 2,
            method: "eth_subscribe",
            params: (
                "logs",
                LegacyLogsFilter {
                    address: &addresses,
                    topics: [&COMPILED_TOPICS],
                },
            ),
        };
        let legacy_json = serde_json::to_string(&legacy_req).unwrap();

        // 2. New build_subscribe_request with full_logs = false
        let false_req = build_subscribe_request(&addresses, false);
        let false_json = serde_json::to_string(&false_req).unwrap();

        // Assert byte-identical
        assert_eq!(false_json, legacy_json);
        assert_eq!(false_json.as_bytes(), legacy_json.as_bytes());

        // 3. New build_subscribe_request with full_logs = true
        let true_req = build_subscribe_request(&addresses, true);
        let true_json = serde_json::to_string(&true_req).unwrap();

        // Verify full_logs = true has all 9 topics and correct structure
        let val: serde_json::Value = serde_json::from_str(&true_json).unwrap();
        assert_eq!(val["jsonrpc"], "2.0");
        assert_eq!(val["id"], 2);
        assert_eq!(val["method"], "eth_subscribe");
        assert_eq!(val["params"][0], "logs");

        let filter = &val["params"][1];
        let addrs_arr = filter["address"].as_array().unwrap();
        assert_eq!(addrs_arr.len(), 2);
        assert_eq!(addrs_arr[0], "0x1111111111111111111111111111111111111111");
        assert_eq!(addrs_arr[1], "0x2222222222222222222222222222222222222222");

        let topics_arr = filter["topics"].as_array().unwrap();
        assert_eq!(topics_arr.len(), 1);
        let topic0_list = topics_arr[0].as_array().unwrap();
        assert_eq!(topic0_list.len(), 9);

        for (i, expected_topic) in CORPUS_TOPICS.iter().enumerate() {
            assert_eq!(topic0_list[i].as_str().unwrap(), *expected_topic);
        }
    }
}

#[cfg(test)]
// These tests reset and publish the process-global LATEST_NODE_HEAD; run this
// test binary with `--test-threads=1` to avoid cross-test interference.
mod publish_head_tests {
    use super::{acquire_node_source_commit, node_source_fence, node_source_invalid, publish_frame_head, publish_owner_canonical_frame, report_latest_node_head, report_latest_node_head_with_hash, reset_latest_node_head, run_node_ingest, CanonicalHeadProofCache, NodeIngestConfig, NodeParsedFrame, NodeSourceFencePhase};
    use crate::event::{HotpathEvent, NodeFullLogEvent, NodeLogEvent};
    use std::net::TcpListener;
    use std::sync::atomic::{AtomicBool, Ordering};
    use std::sync::Arc;
    use std::time::{Duration, Instant};

    fn log(block: u64) -> NodeLogEvent {
        NodeLogEvent { recv_ns: 1, parsed_ns: 2, block, tx_hash: [0; 32], tx_index: 0, log_index: 0, address: [0; 20], topic0: [0; 32], removed: false, data_len: 0 }
    }

    fn full_log(block: u64) -> NodeFullLogEvent {
        NodeFullLogEvent { recv_ns: 1, recv_wall_bits: Some(1.0f64.to_bits()), parsed_ns: 2, block, tx_hash: [0; 32], tx_index: 0, log_index: 0, address: [0; 20], topic0: [0; 32], removed: false, data_len: 0, topics: Vec::new(), data: Vec::new(), block_hash: None }
    }

    #[test]
    fn removed_or_unanchored_full_log_revokes_epoch_synchronously() {
        crate::node::reset_latest_node_head(10);
        crate::node::revoke_on_unstable_full_log(true, true);
        assert!(crate::node::node_source_invalid());
        crate::node::reset_latest_node_head(10);
        crate::node::revoke_on_unstable_full_log(false, false);
        assert!(crate::node::node_source_invalid());
        crate::node::reset_latest_node_head(10);
        crate::node::revoke_on_unstable_full_log(false, true);
        assert!(!crate::node::node_source_invalid());
    }

    #[test]
    fn every_head_bearing_ingest_frame_publishes_to_the_shared_head() {
        crate::node::reset_latest_node_head(0);
        let initial = crate::node::latest_node_head_status();
        assert!(!initial.ws_up);
        assert_eq!(initial.age_ms, None);
        for (frame, expected) in [(NodeParsedFrame::Head(51), 51), (NodeParsedFrame::Log(log(52)), 52), (NodeParsedFrame::FullLog(full_log(53)), 53)] {
            assert_eq!(publish_frame_head(&frame), Some(expected));
            assert_eq!(crate::node::latest_node_head(), expected);
            let status = crate::node::latest_node_head_status();
            assert!(status.ws_up);
            assert!(status.age_ms.is_some());
        }
        assert_eq!(publish_frame_head(&NodeParsedFrame::Ack(1)), None);
    }

    #[test]
    fn run_node_ingest_publishes_head_from_live_rpc_response() {
        use tungstenite::Message;

        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        let address = listener.local_addr().unwrap();
        let (poll_tx, poll_rx) = std::sync::mpsc::channel();
        let server = std::thread::spawn(move || {
            let (stream, _) = listener.accept().unwrap();
            let mut ws = tungstenite::accept(stream).unwrap();
            let first = ws.read().unwrap().into_text().unwrap();
            assert!(first.contains("eth_blockNumber"), "unexpected first request: {first}");
            ws.send(Message::Text(r#"{"jsonrpc":"2.0","id":1,"result":"0x1234"}"#.into())).unwrap();
            let second = ws.read().unwrap().into_text().unwrap();
            assert!(second.contains("eth_subscribe"), "unexpected second request: {second}");
            ws.send(Message::Text(r#"{"jsonrpc":"2.0","id":2,"result":"0xsub"}"#.into())).unwrap();
            for _ in 0..3 {
                let poll = ws.read().unwrap().into_text().unwrap();
                assert!(poll.contains("eth_blockNumber"), "unexpected poll: {poll}");
                ws.send(Message::Text(r#"{"jsonrpc":"2.0","id":1,"result":"0x1234"}"#.into())).unwrap();
                poll_tx.send(()).unwrap();
            }
            std::thread::sleep(Duration::from_millis(200));
        });

        crate::node::reset_latest_node_head(0);
        let stop_flag = Arc::new(AtomicBool::new(false));
        let config = NodeIngestConfig {
            node_ws: format!("ws://{address}"),
            addresses: Vec::new(),
            node_core: None,
            tx: crossbeam_channel::bounded(16).0,
            stop_flag: stop_flag.clone(),
            counters: crate::stats::LiveCounters::default(),
            health: None,
            full_logs: false,
            canonical_head_subscription: false,
            canonical_head_proofs: None,
        };
        let ingest = std::thread::spawn(move || run_node_ingest(config));
        for _ in 0..3 {
            poll_rx.recv_timeout(Duration::from_secs(1)).expect("silent-chain head poll did not complete");
        }
        let status = crate::node::latest_node_head_status();
        assert!(status.ws_up, "successful same-height polls must confirm the head as fresh");
        assert!(status.age_ms.unwrap() < 300, "confirmed silent head aged out: {status:?}");
        assert_eq!(crate::node::latest_node_head(), 0x1234);
        stop_flag.store(true, Ordering::Relaxed);
        ingest.join().unwrap();
        server.join().unwrap();
    }

    #[test]
    fn canonical_head_subscription_delivers_push_head_without_waiting_for_poll() {
        use tungstenite::Message;
        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        let address = listener.local_addr().unwrap();
        let server = std::thread::spawn(move || {
            let (stream, _) = listener.accept().unwrap();
            let mut ws = tungstenite::accept(stream).unwrap();
            let first = ws.read().unwrap().into_text().unwrap();
            assert!(first.contains("eth_blockNumber"));
            ws.send(Message::Text(r#"{"jsonrpc":"2.0","id":1,"result":"0x10"}"#.into())).unwrap();
            let logs = ws.read().unwrap().into_text().unwrap();
            assert!(logs.contains("\"id\":2") && logs.contains("\"logs\""));
            ws.send(Message::Text(r#"{"jsonrpc":"2.0","id":2,"result":"0xlogs"}"#.into())).unwrap();
            let heads = ws.read().unwrap().into_text().unwrap();
            assert!(heads.contains("\"id\":3") && heads.contains("\"newHeads\""));
            ws.send(Message::Text(r#"{"jsonrpc":"2.0","id":3,"result":"0xheads"}"#.into())).unwrap();
            ws.send(Message::Text(r#"{"jsonrpc":"2.0","method":"eth_subscription","params":{"subscription":"0xheads","result":{"number":"0x11","hash":"0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","parentHash":"0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"}}}"#.into())).unwrap();
            std::thread::sleep(Duration::from_millis(150));
        });
        let (tx, rx) = crossbeam_channel::bounded(16);
        let stop_flag = Arc::new(AtomicBool::new(false));
        let proofs = Arc::new(CanonicalHeadProofCache::default());
        let config = NodeIngestConfig { node_ws: format!("ws://{address}"), addresses: Vec::new(), node_core: None, tx,
            stop_flag: stop_flag.clone(), counters: crate::stats::LiveCounters::default(), health: None,
            full_logs: true, canonical_head_subscription: true, canonical_head_proofs: Some(proofs.clone()) };
        let ingest = std::thread::spawn(move || run_node_ingest(config));
        let head = loop {
            match rx.recv_timeout(Duration::from_secs(2)) {
                Ok(HotpathEvent::NodeHead0(head)) if head.block == 0x11 => break head,
                Ok(_) => continue,
                Err(e) => panic!("push newHeads event not delivered: {e}"),
            }
        };
        assert_eq!(head.source.as_deref(), Some("newheads"));
        assert!(head.recv_ns.is_some());
        assert_eq!(head.head_hash.as_deref(), Some("0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"));
        assert_eq!(head.parent_hash.as_deref(), Some("0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"));
        let cached = proofs.get_or_wait(0x11, Duration::ZERO).unwrap().unwrap();
        assert_eq!(cached.hash, [0xaa; 32]);
        assert_eq!(cached.parent_hash, [0xbb; 32]);
        stop_flag.store(true, Ordering::Relaxed);
        ingest.join().unwrap();
        server.join().unwrap();
    }

    #[test]
    fn conflicting_same_height_newheads_invalidates_node_epoch() {
        use tungstenite::Message;
        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        let address = listener.local_addr().unwrap();
        let server = std::thread::spawn(move || {
            let (stream, _) = listener.accept().unwrap();
            let mut ws = tungstenite::accept(stream).unwrap();
            let _ = ws.read().unwrap();
            ws.send(Message::Text(r#"{"jsonrpc":"2.0","id":1,"result":"0x10"}"#.into())).unwrap();
            let _ = ws.read().unwrap();
            ws.send(Message::Text(r#"{"jsonrpc":"2.0","id":2,"result":"0xlogs"}"#.into())).unwrap();
            let _ = ws.read().unwrap();
            ws.send(Message::Text(r#"{"jsonrpc":"2.0","id":3,"result":"0xheads"}"#.into())).unwrap();
            let first = r#"{"jsonrpc":"2.0","method":"eth_subscription","params":{"subscription":"0xheads","result":{"number":"0x11","hash":"0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","parentHash":"0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"}}}"#;
            let conflict = r#"{"jsonrpc":"2.0","method":"eth_subscription","params":{"subscription":"0xheads","result":{"number":"0x11","hash":"0xcccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc","parentHash":"0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"}}}"#;
            ws.send(Message::Text(first.into())).unwrap();
            ws.send(Message::Text(conflict.into())).unwrap();
            std::thread::sleep(Duration::from_millis(100));
        });
        reset_latest_node_head(16);
        let stop = Arc::new(AtomicBool::new(false));
        let proofs = Arc::new(CanonicalHeadProofCache::default());
        let config = NodeIngestConfig {
            node_ws: format!("ws://{address}"), addresses: Vec::new(), node_core: None,
            tx: crossbeam_channel::bounded(16).0, stop_flag: stop.clone(),
            counters: crate::stats::LiveCounters::default(), health: None, full_logs: true,
            canonical_head_subscription: true, canonical_head_proofs: Some(proofs.clone()),
        };
        let ingest = std::thread::spawn(move || run_node_ingest(config));
        let deadline = Instant::now() + Duration::from_secs(2);
        while !node_source_invalid() && Instant::now() < deadline {
            std::thread::sleep(Duration::from_millis(1));
        }
        assert!(node_source_invalid(), "same-height conflict must revoke the source epoch");
        assert!(proofs.get_or_wait(0x11, Duration::ZERO).unwrap_err().contains("conflicting"));
        stop.store(true, Ordering::Relaxed);
        ingest.join().unwrap();
        server.join().unwrap();
    }

    #[test]
    fn run_node_ingest_marks_websocket_down_on_peer_close() {
        use tungstenite::Message;

        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        let address = listener.local_addr().unwrap();
        let stop_flag = Arc::new(AtomicBool::new(false));
        let server_stop = stop_flag.clone();
        let server = std::thread::spawn(move || {
            let (stream, _) = listener.accept().unwrap();
            let mut ws = tungstenite::accept(stream).unwrap();
            let _ = ws.read().unwrap();
            ws.send(Message::Text(r#"{"jsonrpc":"2.0","id":1,"result":"0x1234"}"#.into())).unwrap();
            let _ = ws.read().unwrap();
            ws.send(Message::Text(r#"{"jsonrpc":"2.0","id":2,"result":"0xsub"}"#.into())).unwrap();
            std::thread::sleep(Duration::from_millis(50));
            ws.close(None).unwrap();
            server_stop.store(true, Ordering::Relaxed);
        });

        crate::node::reset_latest_node_head(0);
        let config = NodeIngestConfig {
            node_ws: format!("ws://{address}"),
            addresses: Vec::new(),
            node_core: None,
            tx: crossbeam_channel::bounded(16).0,
            stop_flag: stop_flag.clone(),
            counters: crate::stats::LiveCounters::default(),
            health: None,
            full_logs: false,
            canonical_head_subscription: false,
            canonical_head_proofs: None,
        };
        let ingest = std::thread::spawn(move || run_node_ingest(config));
        ingest.join().unwrap();
        server.join().unwrap();
        assert!(!crate::node::latest_node_head_status().ws_up, "peer close must mark head status down");
    }

    #[test]
    fn unanswered_head_poll_retries_after_300ms_and_head_ages_stale() {
        use tungstenite::Message;

        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        let address = listener.local_addr().unwrap();
        let (retry_tx, retry_rx) = std::sync::mpsc::channel();
        let stop_flag = Arc::new(AtomicBool::new(false));
        let stop_flag_server = stop_flag.clone();
        let server = std::thread::spawn(move || {
            let (stream, _) = listener.accept().unwrap();
            let mut ws = tungstenite::accept(stream).unwrap();
            let _ = ws.read().unwrap();
            ws.send(Message::Text(r#"{"jsonrpc":"2.0","id":1,"result":"0x1234"}"#.into())).unwrap();
            let _ = ws.read().unwrap();
            ws.send(Message::Text(r#"{"jsonrpc":"2.0","id":2,"result":"0xsub"}"#.into())).unwrap();
            let first_poll = ws.read().unwrap().into_text().unwrap();
            assert!(first_poll.contains("eth_blockNumber"));
            ws.get_mut().set_read_timeout(Some(Duration::from_millis(800))).unwrap();
            let retried = ws.read().is_ok();
            retry_tx.send(retried).unwrap();
            while !stop_flag_server.load(Ordering::Relaxed) {
                std::thread::sleep(Duration::from_millis(10));
            }
            let _ = ws.close(None);
        });

        crate::node::reset_latest_node_head(0);
        let config = NodeIngestConfig {
            node_ws: format!("ws://{address}"),
            addresses: Vec::new(),
            node_core: None,
            tx: crossbeam_channel::bounded(16).0,
            stop_flag: stop_flag.clone(),
            counters: crate::stats::LiveCounters::default(),
            health: None,
            full_logs: false,
            canonical_head_subscription: false,
            canonical_head_proofs: None,
        };
        let ingest = std::thread::spawn(move || run_node_ingest(config));
        let retried = retry_rx.recv_timeout(Duration::from_millis(750)).unwrap_or(false);
        if !retried {
            stop_flag.store(true, Ordering::Relaxed);
        }
        let wait_deadline = std::time::Instant::now() + Duration::from_millis(400);
        while crate::node::latest_node_head_status().age_ms.unwrap_or(0) <= 300 && std::time::Instant::now() < wait_deadline {
            std::thread::sleep(Duration::from_millis(10));
        }
        let status = crate::node::latest_node_head_status();
        assert!(retried, "300 ms poll timeout did not schedule a retry");
        assert!(status.ws_up);
        assert!(status.age_ms.unwrap() > 300, "failed polls must age into HeadStale: {status:?}");
        stop_flag.store(true, Ordering::Relaxed);
        ingest.join().unwrap();
        server.join().unwrap();
    }

    #[test]
    fn source_update_serializes_after_durable_commit_linearization() {
        reset_latest_node_head(100);
        let hash = [0x55; 32];
        report_latest_node_head_with_hash(100, Some(hash));
        publish_owner_canonical_frame(9, 100, hash);
        let fence = node_source_fence(100, 9, hash).expect("capture source fence");
        let commit_guard = acquire_node_source_commit(&fence, NodeSourceFencePhase::Intent).expect("unchanged source admits intent");
        let (started_tx, started_rx) = std::sync::mpsc::channel();
        let (done_tx, done_rx) = std::sync::mpsc::channel();
        let update = std::thread::spawn(move || {
            started_tx.send(()).unwrap();
            report_latest_node_head(101);
            done_tx.send(()).unwrap();
        });
        started_rx.recv().unwrap();
        assert!(done_rx.recv_timeout(Duration::from_millis(20)).is_err(), "source writer must wait through the durable commit point");
        drop(commit_guard);
        done_rx.recv_timeout(Duration::from_secs(1)).expect("source update proceeds after commit point");
        update.join().unwrap();
        assert!(acquire_node_source_commit(&fence, NodeSourceFencePhase::Dispatch).is_err(), "old source fence cannot grant dispatch after a head update");
        assert!(acquire_node_source_commit(&fence, NodeSourceFencePhase::Intent).is_err(), "the one-shot fence cannot be replayed");
    }

    #[test]
    fn same_height_owner_epoch_or_hash_change_invalidates_dispatch_fence() {
        reset_latest_node_head(100);
        let original_hash = [0x11; 32];
        report_latest_node_head_with_hash(100, Some(original_hash));
        publish_owner_canonical_frame(4, 100, original_hash);
        let epoch_fence = node_source_fence(100, 4, original_hash).unwrap();
        acquire_node_source_commit(&epoch_fence, NodeSourceFencePhase::Intent).unwrap();
        publish_owner_canonical_frame(5, 100, original_hash);
        assert!(acquire_node_source_commit(&epoch_fence, NodeSourceFencePhase::Dispatch).is_err(),
            "same head/hash with a newer canonical owner epoch must invalidate the dispatch grant");

        reset_latest_node_head(100);
        report_latest_node_head_with_hash(100, Some(original_hash));
        publish_owner_canonical_frame(4, 100, original_hash);
        let hash_fence = node_source_fence(100, 4, original_hash).unwrap();
        acquire_node_source_commit(&hash_fence, NodeSourceFencePhase::Intent).unwrap();
        let replacement_hash = [0x22; 32];
        report_latest_node_head_with_hash(100, Some(replacement_hash));
        publish_owner_canonical_frame(5, 100, replacement_hash);
        assert!(acquire_node_source_commit(&hash_fence, NodeSourceFencePhase::Dispatch).is_err(),
            "same-height canonical hash replacement must invalidate the dispatch grant");
    }
}
