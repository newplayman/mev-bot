//! Off-hot-thread canonical log verification for block-final quotes.
use crossbeam_channel::{bounded, Receiver, Sender, TrySendError};
use rh_replay::block_batch::{
    BlockBatchBuffer, BufferedLog, CanonicalLogsSeal, VerifiedBlockBatch,
};
use rh_replay::rpc::RpcClient;
use rh_replay::types::RawLog;
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::collections::BTreeMap;
use std::sync::atomic::{AtomicBool, AtomicUsize, Ordering};
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

const MAX_PENDING_BLOCKS: usize = 8;
const MAX_LOGS_PER_BLOCK: usize = 100_000;
const MAX_RESPONSE_BYTES: usize = 64 * 1024 * 1024;
const MAX_WS_OBSERVATION_BYTES: usize = 64 * 1024 * 1024;
const MAX_CATCHUP_BLOCKS: u64 = 32;

pub struct CanonicalBatchWorker {
    requests: Sender<u64>,
    results: Receiver<Result<VerifiedBlockBatch, String>>,
    filter_fingerprint: String,
    observations: Arc<Mutex<BTreeMap<(u64, u64), BufferedLog>>>,
    sealed_through: Arc<std::sync::atomic::AtomicU64>,
    observation_bytes: Arc<AtomicUsize>,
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
        let filter_fingerprint = hex::encode(Sha256::digest(
            serde_json::to_vec(&filter).unwrap_or_default(),
        ));
        let fingerprint_for_thread = filter_fingerprint.clone();
        let observations: Arc<Mutex<BTreeMap<(u64, u64), BufferedLog>>> =
            Arc::new(Mutex::new(BTreeMap::new()));
        let thread_observations = observations.clone();
        let observation_bytes=Arc::new(AtomicUsize::new(0));
        let thread_observation_bytes=observation_bytes.clone();
        let sealed_through = Arc::new(std::sync::atomic::AtomicU64::new(anchor_block));
        let thread_sealed_through = sealed_through.clone();
        thread::Builder::new()
            .name("canonical-log-seal".into())
            .spawn(move || {
                let mut next_block = anchor_block.saturating_add(1);
                let mut parent_hash = match header(&mut *rpc, anchor_block, Instant::now()+timeout) {
                    Ok((hash, _, _)) if hash == expected_anchor_hash => hash,
                    Ok(_) => {
                        let _ = result_tx
                            .send(Err("startup anchor hash changed after bootstrap".into()));
                        return;
                    }
                    Err(e) => {
                        let _ = result_tx.send(Err(format!("anchor header: {e}")));
                        return;
                    }
                };
                while !stop.load(Ordering::Acquire) {
                    let target = match request_rx.recv_timeout(Duration::from_millis(20)) {
                        Ok(target) => target,
                        Err(crossbeam_channel::RecvTimeoutError::Timeout) => continue,
                        Err(_) => return,
                    };
                    if target < next_block {
                        continue;
                    }
                    if target.saturating_sub(next_block) >= MAX_CATCHUP_BLOCKS {
                        if result_tx
                            .send(Err(format!(
                                "canonical catch-up gap exceeds {MAX_CATCHUP_BLOCKS} blocks"
                            )))
                            .is_err()
                        {
                            return;
                        }
                        return;
                    }
                    while next_block <= target && !stop.load(Ordering::Acquire) {
                        let batch = fetch_block(
                            &mut *rpc,
                            next_block,
                            parent_hash,
                            epoch,
                            &addresses,
                            &fingerprint_for_thread,
                        timeout,
                        thread_observations.clone(),
                        thread_observation_bytes.clone(),
                        );
                        match batch {
                            Ok((sealed, hash)) => {
                                parent_hash = hash;
                                thread_sealed_through.store(next_block, Ordering::Release);
                            if let Ok(mut map) = thread_observations.lock() {
                                let bytes:usize=map.iter().filter(|((b,_),_)|*b<=next_block)
                                    .map(|(_,e)|observation_size(e.log.data.len(),e.log.topics.len())).sum();
                                map.retain(|(b, _), _| *b > next_block);
                                thread_observation_bytes.fetch_sub(bytes,Ordering::AcqRel);
                                }
                                next_block = next_block.saturating_add(1);
                                if result_tx.send(Ok(sealed)).is_err() {
                                    return;
                                }
                            }
                            Err(e) => {
                                let _ = result_tx.send(Err(format!("block {next_block}: {e}")));
                                return;
                            }
                        }
                    }
                }
            })
            .expect("canonical batch worker thread");
        Self {
            requests: request_tx,
            results: result_rx,
            filter_fingerprint,
            observations,
            sealed_through,
            observation_bytes,
        }
    }

    pub fn request_through(&self, block: u64) -> Result<(), &'static str> {
        match self.requests.try_send(block) {
            Ok(()) => Ok(()),
            Err(TrySendError::Full(_)) => Err("canonical verification queue overflow"),
            Err(TrySendError::Disconnected(_)) => Err("canonical verification worker disconnected"),
        }
    }

    pub fn try_result(
        &self,
    ) -> Result<Result<VerifiedBlockBatch, String>, crossbeam_channel::TryRecvError> {
        self.results.try_recv()
    }

    pub fn filter_fingerprint(&self) -> &str {
        &self.filter_fingerprint
    }

    pub fn observe_ws_log(
        &self,
        event: &rh_hotpath::event::NodeFullLogEvent,
        epoch: u64,
    ) -> Result<(), &'static str> {
        if event.block <= self.sealed_through.load(Ordering::Acquire) {
            return Ok(());
        }
        let hash = event.block_hash.ok_or("WS log missing blockHash")?;
        if event.removed {
            return Err("WS log marked removed");
        }
        let wall = event
            .recv_wall_bits
            .map(f64::from_bits)
            .ok_or("WS log missing receive wall timestamp")?;
        let mut observations = self
            .observations
            .lock()
            .map_err(|_| "WS observation lock poisoned")?;
        if observations.len() >= MAX_LOGS_PER_BLOCK.saturating_mul(2) {
            return Err("WS observation buffer capacity exceeded");
        }
        let key = (event.block, event.log_index);
        if let Some(old)=observations.get(&key) {
            let a=&old.log;
            if old.block_hash==hash && a.tx_hash==event.tx_hash && a.tx_index==event.tx_index
                && a.address==event.address && a.topics.as_slice()==event.topics.as_slice() && a.data==event.data { return Ok(()); }
            return Err("conflicting duplicate WS log observation");
        }
        let bytes=observation_size(event.data.len(),event.topics.len());
        let current=self.observation_bytes.load(Ordering::Relaxed);
        if bytes > MAX_WS_OBSERVATION_BYTES.saturating_sub(current) { return Err("WS observation byte capacity exceeded"); }
        self.observation_bytes.fetch_add(bytes,Ordering::AcqRel);
        let log = rh_replay::types::DecodedLog {
            address: event.address, topics: event.topics.clone().into(), data: event.data.clone(), block: event.block,
            log_index: event.log_index, tx_index: event.tx_index, removed: false, tx_hash: event.tx_hash,
            recv_ns: Some(event.recv_ns), recv_wall: Some(wall),
        };
        let entry = BufferedLog {
            log,
            block_hash: hash,
            epoch,
            applied_jobs: Vec::new(),
        };
        observations.insert(key, entry);
        Ok(())
    }
}

fn observation_size(data_bytes:usize,topic_count:usize)->usize {
    data_bytes.saturating_add(topic_count.saturating_mul(32)).saturating_add(256)
}

fn rpc_value(rpc: &mut dyn RpcClient, method: &str, params: &[Value], deadline: Instant) -> Result<Value, String> {
    rpc.set_call_deadline(Some(deadline));
    let (result, error) = rpc.call_raw(method, params).map_err(|e| e.to_string())?;
    let raw =
        result.ok_or_else(|| error.unwrap_or_else(|| format!("{method} returned no result")))?;
    serde_json::from_str(&raw).map_err(|e| format!("{method} JSON parse: {e}"))
}

fn rpc_hex_u64(value: Option<&Value>, name: &str) -> Result<u64, String> {
    let text = value.and_then(Value::as_str).ok_or_else(|| format!("{name} missing or not hex string"))?;
    let clean = text.strip_prefix("0x").ok_or_else(|| format!("{name} missing 0x prefix"))?;
    u64::from_str_radix(clean, 16).map_err(|e| format!("{name} invalid: {e}"))
}

fn header(rpc: &mut dyn RpcClient, block: u64, deadline: Instant) -> Result<([u8; 32], [u8; 32], u64), String> {
    let value = rpc_value(
        rpc,
        "eth_getBlockByNumber",
        &[json!(format!("0x{block:x}")), json!(false)],
        deadline,
    )?;
    if value.is_null() {
        return Err("canonical header missing".into());
    }
    let hash = value
        .get("hash")
        .and_then(Value::as_str)
        .ok_or("header hash missing")?;
    let parent = value
        .get("parentHash")
        .and_then(Value::as_str)
        .ok_or("header parentHash missing")?;
    let number = rpc_hex_u64(value.get("number"), "header number")?;
    if number != block { return Err(format!("header number mismatch: requested {block}, received {number}")); }
    Ok((
        rh_replay::types::parse_b256(hash).map_err(|e| e.to_string())?,
        rh_replay::types::parse_b256(parent).map_err(|e| e.to_string())?,
        number,
    ))
}

fn fetch_block(
    rpc: &mut dyn RpcClient,
    block: u64,
    expected_parent: [u8; 32],
    epoch: u64,
    addresses: &[String],
    fingerprint: &str,
    timeout: Duration,
    observations: Arc<Mutex<BTreeMap<(u64, u64), BufferedLog>>>,
    observation_bytes: Arc<AtomicUsize>,
) -> Result<(VerifiedBlockBatch, [u8; 32]), String> {
    let total_deadline=Instant::now()+timeout;
    let began = rh_hotpath::clock::mono_ns().max(1);
    let began_wall = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map_err(|e| e.to_string())?
        .as_secs_f64();
    let (before, parent, _) = header(rpc, block,total_deadline)?;
    if parent != expected_parent {
        return Err("parent hash discontinuity".into());
    }
    let mut filter = json!({"blockHash": rh_replay::types::format_b256(&before), "address": addresses,
        "topics": [rh_hotpath::event::CORPUS_TOPICS]});
    let logs_value = rpc_value(rpc, "eth_getLogs", &[filter.take()],total_deadline)?;
    let response_bytes = serde_json::to_vec(&logs_value)
        .map_err(|e| e.to_string())?
        .len();
    if response_bytes > MAX_RESPONSE_BYTES {
        return Err("canonical log response exceeds fixed max bytes".into());
    }
    let logs = logs_value
        .as_array()
        .ok_or("eth_getLogs response is not an array")?;
    if logs.len() > MAX_LOGS_PER_BLOCK {
        return Err("canonical log response exceeds fixed max logs".into());
    }
    let stamp_ns = rh_hotpath::clock::mono_ns().max(began + 1);
    let stamp_wall = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map_err(|e| e.to_string())?
        .as_secs_f64();
    let mut response = Vec::with_capacity(logs.len());
    for value in logs {
        rh_replay::types::parse_b256(value.get("transactionHash").and_then(Value::as_str).ok_or("log transactionHash missing")?)
            .map_err(|e| format!("invalid log transactionHash: {e}"))?;
        rpc_hex_u64(value.get("transactionIndex"), "log transactionIndex")?;
        rpc_hex_u64(value.get("logIndex"), "log logIndex")?;
        if rpc_hex_u64(value.get("blockNumber"), "log blockNumber")? != block { return Err("log blockNumber mismatch".into()); }
        let hash_text = value
            .get("blockHash")
            .and_then(Value::as_str)
            .ok_or("log blockHash missing")?;
        let log_hash = rh_replay::types::parse_b256(hash_text).map_err(|e| e.to_string())?;
        if log_hash != before {
            return Err("log blockHash differs from queried header".into());
        }
        let raw: RawLog =
            serde_json::from_value(value.clone()).map_err(|e| format!("malformed RPC log: {e}"))?;
        let mut log = raw.decode().map_err(|e| format!("RPC log decode: {e}"))?;
        if log.block != block || log.removed {
            return Err("RPC log block mismatch or removed=true".into());
        }
        log.recv_ns = Some(stamp_ns);
        log.recv_wall = Some(stamp_wall);
        response.push(BufferedLog {
            log,
            block_hash: before,
            epoch,
            applied_jobs: Vec::new(),
        });
    }
    response.sort_by_key(|entry| (entry.log.tx_index, entry.log.log_index));
    let (after, _, _) = header(rpc, block,total_deadline)?;
    if after != before {
        return Err("canonical hash changed during getLogs".into());
    }
    let finished_ns = rh_hotpath::clock::mono_ns().max(stamp_ns + 1);
    if finished_ns.saturating_sub(began) > timeout.as_nanos().min(u64::MAX as u128) as u64 {
        return Err("canonical verification timeout".into());
    }
    let completed_wall = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map_err(|e| e.to_string())?
        .as_secs_f64();
    let deadline = finished_ns.saturating_add(timeout.as_nanos().min(u64::MAX as u128) as u64);
    let mut buffer = BlockBatchBuffer::new(
        block,
        before,
        epoch,
        fingerprint.to_owned(),
        MAX_LOGS_PER_BLOCK,
        deadline,
    );
    let observed: Vec<_> = observations
        .lock()
        .map(|mut m| {
            let keys: Vec<_> = m
                .range((block, 0)..=(block, u64::MAX))
                .map(|(k, _)| *k)
                .collect();
            keys.into_iter().filter_map(|k| m.remove(&k)).collect()
        })
        .unwrap_or_default();
    let drained_bytes:usize=observed.iter().map(|e|observation_size(e.log.data.len(),e.log.topics.len())).sum();
    observation_bytes.fetch_sub(drained_bytes,Ordering::AcqRel);
    for entry in observed {
        buffer
            .push(entry)
            .map_err(|e| format!("WS observation rejected: {e:?}"))?;
    }
    for entry in response.iter().cloned() {
        buffer
            .push(entry)
            .map_err(|e| format!("buffer rejected RPC response: {e:?}"))?;
    }
    let seal = CanonicalLogsSeal {
        epoch,
        block,
        canonical_hash_before: before,
        canonical_hash_after: after,
        filter_fingerprint: fingerprint.to_owned(),
        response_complete: true,
        started_ns: began,
        completed_ns: finished_ns,
        completed_wall,
    };
    let batch = buffer
        .seal_canonical(seal, response)
        .map_err(|e| format!("canonical seal rejected: {e:?}"))?;
    let _ = began_wall;
    Ok((batch, before))
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::collections::VecDeque;
    struct MockRpc {
        replies: VecDeque<String>,
        methods: Vec<String>,
        deadlines: Vec<Option<Instant>>,
    }
    impl RpcClient for MockRpc {
        fn call_raw(
            &mut self,
            method: &str,
            _params: &[Value],
        ) -> Result<(Option<String>, Option<String>), rh_replay::rpc::RpcError> {
            self.methods.push(method.to_owned());
            self.replies
                .pop_front()
                .map(|r| (Some(r), None))
                .ok_or_else(|| rh_replay::rpc::RpcError::RpcFailed("unexpected mock call".into()))
        }
        fn set_call_deadline(&mut self,deadline:Option<Instant>){self.deadlines.push(deadline);}
    }
    fn hdr(block: u64, hash: u8, parent: u8) -> String {
        json!({"hash":rh_replay::types::format_b256(&[hash;32]),"parentHash":rh_replay::types::format_b256(&[parent;32]),"number":format!("0x{block:x}")}).to_string()
    }
    fn mock(replies: Vec<String>) -> MockRpc {
        MockRpc {
            replies: replies.into(),
            methods: Vec::new(),
            deadlines: Vec::new(),
        }
    }
    fn no_obs() -> Arc<Mutex<BTreeMap<(u64,u64), BufferedLog>>> { Arc::new(Mutex::new(BTreeMap::new())) }
    fn no_count() -> Arc<AtomicUsize> { Arc::new(AtomicUsize::new(0)) }

    #[test]
    fn canonical_mock_full_empty_response_seals_after_hash_recheck() {
        let mut rpc = mock(vec![hdr(10, 12, 9), "[]".into(), hdr(10, 12, 9)]);
        let (batch, hash) = fetch_block(
            &mut rpc,
            10,
            [9; 32],
            1,
            &["0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa".into()],
            "fp",
            Duration::from_secs(2),
            Arc::new(Mutex::new(BTreeMap::new())),
            no_count(),
        )
        .unwrap();
        assert_eq!(hash, [12; 32]);
        assert!(batch.logs().is_empty());
        assert_eq!(rpc.deadlines.len(),3);
        assert!(rpc.deadlines.iter().all(|d|*d==rpc.deadlines[0]),"all three proof RPC calls share one absolute deadline");
        assert_eq!(
            rpc.methods,
            [
                "eth_getBlockByNumber",
                "eth_getLogs",
                "eth_getBlockByNumber"
            ]
        );
    }

    #[test]
    fn canonical_mock_wrong_parent_changed_hash_bad_shape_timeout_and_overflow_reject() {
        let mut parent = mock(vec![hdr(10, 12, 8)]);
        assert!(fetch_block(
            &mut parent,
            10,
            [9; 32],
            1,
            &[],
            "fp",
            Duration::from_secs(2), no_obs(), no_count()
        )
        .err()
        .unwrap()
        .contains("parent"));
        let mut reorg = mock(vec![hdr(10, 12, 9), "[]".into(), hdr(10, 13, 9)]);
        assert!(fetch_block(
            &mut reorg,
            10,
            [9; 32],
            1,
            &[],
            "fp",
            Duration::from_secs(2), no_obs(), no_count()
        )
        .err()
        .unwrap()
        .contains("changed"));
        let mut malformed = mock(vec![hdr(10, 12, 9), "{}".into()]);
        assert!(fetch_block(
            &mut malformed,
            10,
            [9; 32],
            1,
            &[],
            "fp",
            Duration::from_secs(2), no_obs(), no_count()
        )
        .err()
        .unwrap()
        .contains("array"));
        let mut timeout = mock(vec![hdr(10, 12, 9), "[]".into(), hdr(10, 12, 9)]);
        assert!(
            fetch_block(&mut timeout, 10, [9; 32], 1, &[], "fp", Duration::ZERO, no_obs(), no_count())
                .err()
                .unwrap()
                .contains("timeout")
        );
        let huge = json!(vec![Value::Null; MAX_LOGS_PER_BLOCK + 1]).to_string();
        let mut overflow = mock(vec![hdr(10, 12, 9), huge]);
        assert!(fetch_block(
            &mut overflow,
            10,
            [9; 32],
            1,
            &[],
            "fp",
            Duration::from_secs(2), no_obs(), no_count()
        )
        .err()
        .unwrap()
        .contains("max logs"));
    }

    #[test]
    fn canonical_ws_observation_bytes_are_rejected_before_clone() {
        let (requests, _)=bounded(1);let (_result_tx,results)=bounded(1);
        let worker=CanonicalBatchWorker{requests,results,filter_fingerprint:"fp".into(),observations:Arc::new(Mutex::new(BTreeMap::new())),
            sealed_through:Arc::new(std::sync::atomic::AtomicU64::new(0)),observation_bytes:Arc::new(AtomicUsize::new(MAX_WS_OBSERVATION_BYTES))};
        let event=rh_hotpath::event::NodeFullLogEvent{recv_ns:1,recv_wall_bits:Some(1.0f64.to_bits()),parsed_ns:2,block:1,tx_hash:[1;32],tx_index:0,
            log_index:0,address:[2;20],topic0:[3;32],removed:false,data_len:1,topics:vec![[3;32]],data:vec![4],block_hash:Some([5;32])};
        assert_eq!(worker.observe_ws_log(&event,1),Err("WS observation byte capacity exceeded"));
        assert!(worker.observations.lock().unwrap().is_empty());
    }

    #[test]
    fn canonical_rejects_bad_header_number_and_missing_log_identity() {
        let mut bad_header=mock(vec![hdr(11,12,9)]);
        assert!(header(&mut bad_header,10,Instant::now()+Duration::from_secs(1)).unwrap_err().contains("number mismatch"));
        let log=json!({"address":"0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","topics":[rh_replay::types::format_b256(&[7;32])],"data":"0x",
            "blockNumber":"0xa","blockHash":rh_replay::types::format_b256(&[12;32]),"transactionIndex":"0x0","logIndex":"0x0","removed":false});
        let mut bad_log=mock(vec![hdr(10,12,9),json!([log]).to_string()]);
        let error=match fetch_block(&mut bad_log,10,[9;32],1,&[],"fp",Duration::from_secs(1),no_obs(),no_count()){Err(e)=>e,Ok(_)=>panic!("malformed identity unexpectedly sealed")};
        assert!(error.contains("transactionHash missing"));
    }
}
