//! Off-hot-thread canonical log verification for block-final quotes.
use crossbeam_channel::{bounded, Receiver, Sender, TrySendError};
use rh_replay::block_batch::{BlockBatchBuffer, BufferedLog, CanonicalLogsSeal, VerifiedBlockBatch};
use rh_replay::rpc::RpcClient;
use rh_replay::types::RawLog;
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use std::thread;
use std::time::{Duration, SystemTime, UNIX_EPOCH};

const MAX_PENDING_BLOCKS: usize = 8;
const MAX_LOGS_PER_BLOCK: usize = 100_000;
const MAX_RESPONSE_BYTES: usize = 64 * 1024 * 1024;
const MAX_CATCHUP_BLOCKS: u64 = 32;

pub struct CanonicalBatchWorker {
    requests: Sender<u64>,
    results: Receiver<Result<VerifiedBlockBatch, String>>,
    filter_fingerprint: String,
}

impl CanonicalBatchWorker {
    pub fn spawn(
        mut rpc: Box<dyn RpcClient + Send>,
        addresses: Vec<String>,
        epoch: u64,
        anchor_block: u64,
        expected_anchor_hash: [u8; 32],
        timeout: Duration,
        stop: Arc<AtomicBool>,
    ) -> Self {
        let (request_tx, request_rx) = bounded::<u64>(MAX_PENDING_BLOCKS);
        let (result_tx, result_rx) = bounded(MAX_PENDING_BLOCKS);
        let filter = json!({"address": addresses, "topics": [rh_hotpath::event::CORPUS_TOPICS]});
        let filter_fingerprint = hex::encode(Sha256::digest(serde_json::to_vec(&filter).unwrap_or_default()));
        let fingerprint_for_thread = filter_fingerprint.clone();
        thread::Builder::new().name("canonical-log-seal".into()).spawn(move || {
            let mut next_block = anchor_block.saturating_add(1);
            let mut parent_hash = match header(&mut *rpc, anchor_block) {
                Ok((hash, _)) if hash == expected_anchor_hash => hash,
                Ok(_) => { let _ = result_tx.send(Err("startup anchor hash changed after bootstrap".into())); return; }
                Err(e) => { let _ = result_tx.send(Err(format!("anchor header: {e}"))); return; }
            };
            while !stop.load(Ordering::Acquire) {
                let target = match request_rx.recv_timeout(Duration::from_millis(20)) {
                    Ok(target) => target,
                    Err(crossbeam_channel::RecvTimeoutError::Timeout) => continue,
                    Err(_) => return,
                };
                if target < next_block { continue; }
                if target.saturating_sub(next_block) >= MAX_CATCHUP_BLOCKS {
                    if result_tx.send(Err(format!("canonical catch-up gap exceeds {MAX_CATCHUP_BLOCKS} blocks"))).is_err() { return; }
                    return;
                }
                while next_block <= target && !stop.load(Ordering::Acquire) {
                    let batch = fetch_block(
                        &mut *rpc, next_block, parent_hash, epoch, &addresses,
                        &fingerprint_for_thread, timeout,
                    );
                    match batch {
                        Ok((sealed, hash)) => {
                            parent_hash = hash;
                            next_block = next_block.saturating_add(1);
                            if result_tx.send(Ok(sealed)).is_err() { return; }
                        }
                        Err(e) => { let _ = result_tx.send(Err(format!("block {next_block}: {e}"))); return; }
                    }
                }
            }
        }).expect("canonical batch worker thread");
        Self { requests: request_tx, results: result_rx, filter_fingerprint }
    }

    pub fn request_through(&self, block: u64) -> Result<(), &'static str> {
        match self.requests.try_send(block) {
            Ok(()) => Ok(()),
            Err(TrySendError::Full(_)) => Err("canonical verification queue overflow"),
            Err(TrySendError::Disconnected(_)) => Err("canonical verification worker disconnected"),
        }
    }

    pub fn try_result(&self) -> Result<Result<VerifiedBlockBatch, String>, crossbeam_channel::TryRecvError> {
        self.results.try_recv()
    }

    pub fn filter_fingerprint(&self) -> &str { &self.filter_fingerprint }
}

fn rpc_value(rpc: &mut dyn RpcClient, method: &str, params: &[Value]) -> Result<Value, String> {
    let (result, error) = rpc.call_raw(method, params).map_err(|e| e.to_string())?;
    let raw = result.ok_or_else(|| error.unwrap_or_else(|| format!("{method} returned no result")))?;
    serde_json::from_str(&raw).map_err(|e| format!("{method} JSON parse: {e}"))
}

fn header(rpc: &mut dyn RpcClient, block: u64) -> Result<([u8; 32], [u8; 32]), String> {
    let value = rpc_value(rpc, "eth_getBlockByNumber", &[json!(format!("0x{block:x}")), json!(false)])?;
    if value.is_null() { return Err("canonical header missing".into()); }
    let hash = value.get("hash").and_then(Value::as_str).ok_or("header hash missing")?;
    let parent = value.get("parentHash").and_then(Value::as_str).ok_or("header parentHash missing")?;
    Ok((rh_replay::types::parse_b256(hash).map_err(|e| e.to_string())?, rh_replay::types::parse_b256(parent).map_err(|e| e.to_string())?))
}

fn fetch_block(
    rpc: &mut dyn RpcClient,
    block: u64,
    expected_parent: [u8; 32],
    epoch: u64,
    addresses: &[String],
    fingerprint: &str,
    timeout: Duration,
) -> Result<(VerifiedBlockBatch, [u8; 32]), String> {
    let began = rh_hotpath::clock::mono_ns().max(1);
    let began_wall = SystemTime::now().duration_since(UNIX_EPOCH).map_err(|e| e.to_string())?.as_secs_f64();
    let (before, parent) = header(rpc, block)?;
    if parent != expected_parent { return Err("parent hash discontinuity".into()); }
    let mut filter = json!({"blockHash": rh_replay::types::format_b256(&before), "address": addresses,
        "topics": [rh_hotpath::event::CORPUS_TOPICS]});
    let logs_value = rpc_value(rpc, "eth_getLogs", &[filter.take()])?;
    let response_bytes = serde_json::to_vec(&logs_value).map_err(|e| e.to_string())?.len();
    if response_bytes > MAX_RESPONSE_BYTES { return Err("canonical log response exceeds fixed max bytes".into()); }
    let logs = logs_value.as_array().ok_or("eth_getLogs response is not an array")?;
    if logs.len() > MAX_LOGS_PER_BLOCK { return Err("canonical log response exceeds fixed max logs".into()); }
    let stamp_ns = rh_hotpath::clock::mono_ns().max(began + 1);
    let stamp_wall = SystemTime::now().duration_since(UNIX_EPOCH).map_err(|e| e.to_string())?.as_secs_f64();
    let mut response = Vec::with_capacity(logs.len());
    for value in logs {
        let hash_text = value.get("blockHash").and_then(Value::as_str).ok_or("log blockHash missing")?;
        let log_hash = rh_replay::types::parse_b256(hash_text).map_err(|e| e.to_string())?;
        if log_hash != before { return Err("log blockHash differs from queried header".into()); }
        let raw: RawLog = serde_json::from_value(value.clone()).map_err(|e| format!("malformed RPC log: {e}"))?;
        let mut log = raw.decode().map_err(|e| format!("RPC log decode: {e}"))?;
        if log.block != block || log.removed { return Err("RPC log block mismatch or removed=true".into()); }
        log.recv_ns = Some(stamp_ns);
        log.recv_wall = Some(stamp_wall);
        response.push(BufferedLog { log, block_hash: before, epoch, applied_jobs: Vec::new() });
    }
    response.sort_by_key(|entry| (entry.log.tx_index, entry.log.log_index));
    let (after, _) = header(rpc, block)?;
    if after != before { return Err("canonical hash changed during getLogs".into()); }
    let finished_ns = rh_hotpath::clock::mono_ns().max(stamp_ns + 1);
    if finished_ns.saturating_sub(began) > timeout.as_nanos().min(u64::MAX as u128) as u64 { return Err("canonical verification timeout".into()); }
    let completed_wall = SystemTime::now().duration_since(UNIX_EPOCH).map_err(|e| e.to_string())?.as_secs_f64();
    let deadline = finished_ns.saturating_add(timeout.as_nanos().min(u64::MAX as u128) as u64);
    let mut buffer = BlockBatchBuffer::new(block, before, epoch, fingerprint.to_owned(), MAX_LOGS_PER_BLOCK, deadline);
    for entry in response.iter().cloned() { buffer.push(entry).map_err(|e| format!("buffer rejected RPC response: {e:?}"))?; }
    let seal = CanonicalLogsSeal {
        epoch, block, canonical_hash_before: before, canonical_hash_after: after,
        filter_fingerprint: fingerprint.to_owned(), response_complete: true,
        started_ns: began,
        completed_ns: finished_ns, completed_wall,
    };
    let batch = buffer.seal_canonical(seal, response).map_err(|e| format!("canonical seal rejected: {e:?}"))?;
    let _ = began_wall;
    Ok((batch, before))
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::collections::VecDeque;
    struct MockRpc { replies: VecDeque<String>, methods: Vec<String> }
    impl RpcClient for MockRpc {
        fn call_raw(&mut self, method:&str, _params:&[Value]) -> Result<(Option<String>,Option<String>),rh_replay::rpc::RpcError> {
            self.methods.push(method.to_owned());
            self.replies.pop_front().map(|r|(Some(r),None)).ok_or_else(||rh_replay::rpc::RpcError::RpcFailed("unexpected mock call".into()))
        }
    }
    fn hdr(hash:u8,parent:u8)->String { json!({"hash":rh_replay::types::format_b256(&[hash;32]),"parentHash":rh_replay::types::format_b256(&[parent;32])}).to_string() }
    fn mock(replies:Vec<String>)->MockRpc { MockRpc{replies:replies.into(),methods:Vec::new()} }

    #[test]
    fn canonical_mock_full_empty_response_seals_after_hash_recheck() {
        let mut rpc=mock(vec![hdr(12,9),"[]".into(),hdr(12,9)]);
        let (batch,hash)=fetch_block(&mut rpc,10,[9;32],1,&["0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa".into()],"fp",Duration::from_secs(2)).unwrap();
        assert_eq!(hash,[12;32]); assert!(batch.logs().is_empty());
        assert_eq!(rpc.methods,["eth_getBlockByNumber","eth_getLogs","eth_getBlockByNumber"]);
    }

    #[test]
    fn canonical_mock_wrong_parent_changed_hash_bad_shape_timeout_and_overflow_reject() {
        let mut parent=mock(vec![hdr(12,8)]);
        assert!(fetch_block(&mut parent,10,[9;32],1,&[],"fp",Duration::from_secs(2)).err().unwrap().contains("parent"));
        let mut reorg=mock(vec![hdr(12,9),"[]".into(),hdr(13,9)]);
        assert!(fetch_block(&mut reorg,10,[9;32],1,&[],"fp",Duration::from_secs(2)).err().unwrap().contains("changed"));
        let mut malformed=mock(vec![hdr(12,9),"{}".into()]);
        assert!(fetch_block(&mut malformed,10,[9;32],1,&[],"fp",Duration::from_secs(2)).err().unwrap().contains("array"));
        let mut timeout=mock(vec![hdr(12,9),"[]".into(),hdr(12,9)]);
        assert!(fetch_block(&mut timeout,10,[9;32],1,&[],"fp",Duration::ZERO).err().unwrap().contains("timeout"));
        let huge=json!(vec![Value::Null;MAX_LOGS_PER_BLOCK+1]).to_string();
        let mut overflow=mock(vec![hdr(12,9),huge]);
        assert!(fetch_block(&mut overflow,10,[9;32],1,&[],"fp",Duration::from_secs(2)).err().unwrap().contains("max logs"));
    }
}
