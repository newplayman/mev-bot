//! Pure block-completion contract. Heads, quiet periods and worker results never seal a batch.
//! Network callers must verify a complete filtered getLogs response and canonical hash before
//! using `seal_canonical`. Offline callers explicitly accept corpus-subset completeness.
use crate::pipeline::AppliedJob;
use crate::types::DecodedLog;
use std::collections::BTreeMap;

#[derive(Clone, Debug)]
pub struct BufferedLog {
    pub log: DecodedLog,
    pub block_hash: [u8; 32],
    pub epoch: u64,
    /// Recorded results belonging to this log, not results merely requested or pending.
    pub applied_jobs: Vec<AppliedJob>,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum CompletionScope {
    CanonicalFilteredLogs { filter_fingerprint: String },
    OfflineCorpusSubset { input_fingerprint: String },
}

#[derive(Clone, Debug)]
pub struct CanonicalLogsSeal {
    pub epoch: u64,
    pub block: u64,
    pub canonical_hash_before: [u8; 32],
    pub canonical_hash_after: [u8; 32],
    pub filter_fingerprint: String,
    pub response_complete: bool,
    pub started_ns: u64,
    pub completed_ns: u64,
    pub completed_wall: f64,
}

#[derive(Clone, Debug)]
pub struct OfflineCorpusSeal {
    pub epoch: u64,
    pub input_fingerprint: String,
    pub completed_ns: u64,
    pub completed_wall: f64,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum BatchError {
    Invalidated,
    WrongEpoch,
    WrongBlock,
    HashConflict,
    Removed,
    ConflictingDuplicate,
    Capacity,
    IncompleteResponse,
    FilterMismatch,
    MissingFingerprint,
    InvalidClock,
    InconsistentOrder,
    AlreadySealed,
    LateLog,
    Disconnected,
    Timeout,
}

#[derive(Debug, PartialEq, Eq)]
pub enum PushOutcome { Added, Duplicate }

/// Constructible only through explicit, checked seals. Taking this by value makes applying the
/// same issued value twice impossible. Only this buffer enforces one seal; cross-buffer replay
/// and invalidation after issuance require an epoch/checkpoint owner in the runtime adapter.
/// This type deliberately is not Clone.
pub struct VerifiedBlockBatch {
    epoch: u64,
    block: u64,
    block_hash: [u8; 32],
    logs: Vec<BufferedLog>,
    scope: CompletionScope,
    completed_ns: u64,
    completed_wall: f64,
    verification_started_ns: u64,
    first_observed_ns: Option<u64>,
    first_observed_wall: Option<f64>,
}

impl VerifiedBlockBatch {
    pub fn epoch(&self) -> u64 { self.epoch }
    pub fn block(&self) -> u64 { self.block }
    pub fn block_hash(&self) -> [u8; 32] { self.block_hash }
    pub fn logs(&self) -> &[BufferedLog] { &self.logs }
    pub fn scope(&self) -> &CompletionScope { &self.scope }
    pub fn completed_ns(&self) -> u64 { self.completed_ns }
    pub fn completed_wall(&self) -> f64 { self.completed_wall }
    pub fn verification_started_ns(&self) -> u64 { self.verification_started_ns }
    pub fn first_observed_ns(&self) -> Option<u64> { self.first_observed_ns }
    pub fn first_observed_wall(&self) -> Option<f64> { self.first_observed_wall }
}

pub struct BlockBatchBuffer {
    block: u64,
    hash: [u8; 32],
    epoch: u64,
    filter: String,
    max_logs: usize,
    deadline_ns: u64,
    observed: BTreeMap<u64, BufferedLog>,
    invalid: Option<BatchError>,
    sealed: bool,
}

fn same_payload(a: &BufferedLog, b: &BufferedLog) -> bool {
    let (a, b) = (&a.log, &b.log);
    a.block == b.block && a.log_index == b.log_index && a.tx_index == b.tx_index
        && a.tx_hash == b.tx_hash && a.address == b.address && a.topics == b.topics
        && a.data == b.data && a.removed == b.removed
}

impl BlockBatchBuffer {
    pub fn new(block: u64, hash: [u8; 32], epoch: u64, filter: String, max_logs: usize, deadline_ns: u64) -> Self {
        Self { block, hash, epoch, filter, max_logs, deadline_ns, observed: BTreeMap::new(), invalid: None, sealed: false }
    }
    pub fn invalid_reason(&self) -> Option<&BatchError> { self.invalid.as_ref() }
    pub fn is_sealed(&self) -> bool { self.sealed }
    pub fn observed_len(&self) -> usize { self.observed.len() }
    fn fail<T>(&mut self, reason: BatchError) -> Result<T, BatchError> {
        self.invalid = Some(reason.clone());
        Err(reason)
    }
    fn check_log(&self, entry: &BufferedLog) -> Result<(), BatchError> {
        if entry.epoch != self.epoch { return Err(BatchError::WrongEpoch); }
        if entry.log.block != self.block { return Err(BatchError::WrongBlock); }
        if entry.block_hash != self.hash { return Err(BatchError::HashConflict); }
        if entry.log.removed { return Err(BatchError::Removed); }
        Ok(())
    }
    pub fn push(&mut self, entry: BufferedLog) -> Result<PushOutcome, BatchError> {
        if self.invalid.is_some() { return Err(BatchError::Invalidated); }
        if let Err(e) = self.check_log(&entry) { return self.fail(e); }
        if let Some(old) = self.observed.get(&entry.log.log_index) {
            if same_payload(old, &entry) && old.applied_jobs == entry.applied_jobs { return Ok(PushOutcome::Duplicate); }
            return self.fail(BatchError::ConflictingDuplicate);
        }
        if self.sealed { return self.fail(BatchError::LateLog); }
        if self.observed.len() >= self.max_logs { return self.fail(BatchError::Capacity); }
        self.observed.insert(entry.log.log_index, entry);
        Ok(PushOutcome::Added)
    }
    /// Ordinary cross-stream heads carry no complete-log proof and cannot seal.
    pub fn note_head(&mut self, _head: u64) {}
    pub fn disconnect(&mut self) -> Result<(), BatchError> { self.fail(BatchError::Disconnected) }
    pub fn check_timeout(&mut self, now_ns: u64) -> Result<(), BatchError> {
        if self.invalid.is_some() { return Err(BatchError::Invalidated); }
        if !self.sealed && now_ns >= self.deadline_ns { return self.fail(BatchError::Timeout); }
        Ok(())
    }
    fn finish(&mut self, logs: Vec<BufferedLog>, scope: CompletionScope, started_ns: u64, ns: u64, wall: f64) -> Result<VerifiedBlockBatch, BatchError> {
        if self.invalid.is_some() { return Err(BatchError::Invalidated); }
        if self.sealed { return Err(BatchError::AlreadySealed); }
        if started_ns == 0 || started_ns > ns || !wall.is_finite() || wall <= 0.0 || ns >= self.deadline_ns { return self.fail(BatchError::InvalidClock); }
        let mut previous: Option<&BufferedLog> = None;
        for entry in &logs {
            if let Err(e) = self.check_log(entry) { return self.fail(e); }
            if entry.log.recv_ns.is_none_or(|t| t > ns) || entry.log.recv_wall.is_none_or(|t| !t.is_finite() || t > wall) {
                return self.fail(BatchError::InvalidClock);
            }
            if let Some(prev) = previous {
                if prev.log.log_index >= entry.log.log_index || prev.log.tx_index > entry.log.tx_index
                    || (prev.log.tx_index == entry.log.tx_index && prev.log.tx_hash != entry.log.tx_hash) {
                    return self.fail(BatchError::InconsistentOrder);
                }
            }
            previous = Some(entry);
        }
        self.sealed = true;
        Ok(VerifiedBlockBatch { epoch: self.epoch, block: self.block, block_hash: self.hash, logs, scope, completed_ns: ns, completed_wall: wall, verification_started_ns: started_ns, first_observed_ns: None, first_observed_wall: None })
    }
    pub fn seal_offline(&mut self, proof: OfflineCorpusSeal) -> Result<VerifiedBlockBatch, BatchError> {
        if proof.epoch != self.epoch { return self.fail(BatchError::WrongEpoch); }
        if proof.input_fingerprint.is_empty() { return self.fail(BatchError::MissingFingerprint); }
        let logs = self.observed.values().cloned().collect();
        self.finish(logs, CompletionScope::OfflineCorpusSubset { input_fingerprint: proof.input_fingerprint }, proof.completed_ns, proof.completed_ns, proof.completed_wall)
    }
    /// The authoritative complete response may contain logs missing from the WS observer. Every
    /// observed chain payload must occur unchanged in it; observed clocks/jobs are retained.
    /// Additional RPC logs carry the RPC acquisition clock supplied by the caller, never a
    /// fabricated WS arrival clock. The worker must attest completeness, not paging.
    pub fn seal_canonical(&mut self, proof: CanonicalLogsSeal, mut response: Vec<BufferedLog>) -> Result<VerifiedBlockBatch, BatchError> {
        if proof.epoch != self.epoch { return self.fail(BatchError::WrongEpoch); }
        if proof.block != self.block { return self.fail(BatchError::WrongBlock); }
        if proof.canonical_hash_before != self.hash || proof.canonical_hash_after != self.hash { return self.fail(BatchError::HashConflict); }
        if !proof.response_complete { return self.fail(BatchError::IncompleteResponse); }
        if proof.filter_fingerprint.is_empty() || proof.filter_fingerprint != self.filter { return self.fail(BatchError::FilterMismatch); }
        if response.len() > self.max_logs { return self.fail(BatchError::Capacity); }
        for entry in &response { if let Err(e) = self.check_log(entry) { return self.fail(e); } }
        response.sort_by_key(|entry| entry.log.log_index);
        let mut response_index = BTreeMap::new();
        for (index, entry) in response.iter().enumerate() {
            if response_index.insert(entry.log.log_index, index).is_some() {
                return self.fail(BatchError::ConflictingDuplicate);
            }
        }
        for old in self.observed.values() {
            let Some(index) = response_index.get(&old.log.log_index).copied() else {
                return self.fail(BatchError::IncompleteResponse);
            };
            let r = &mut response[index];
            if !same_payload(old, r) { return self.fail(BatchError::IncompleteResponse); }
            if !r.applied_jobs.is_empty() && r.applied_jobs != old.applied_jobs { return self.fail(BatchError::ConflictingDuplicate); }
            *r = old.clone();
        }
        let first_observed = self.observed.values().filter_map(|e| Some((e.log.recv_ns?, e.log.recv_wall?))).min_by_key(|v| v.0);
        let mut sealed = self.finish(response, CompletionScope::CanonicalFilteredLogs { filter_fingerprint: proof.filter_fingerprint }, proof.started_ns, proof.completed_ns, proof.completed_wall)?;
        if let Some((ns, wall)) = first_observed { sealed.first_observed_ns=Some(ns); sealed.first_observed_wall=Some(wall); }
        Ok(sealed)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    fn log(index: u64) -> BufferedLog {
        BufferedLog { log: DecodedLog { address: [1;20], topics: Default::default(), data: vec![index as u8], block: 10,
            log_index: index, tx_index: index, removed: false, tx_hash: [index as u8;32], recv_ns: Some(10+index), recv_wall: Some(100.0), is_streamed: false },
            block_hash: [9;32], epoch: 1, applied_jobs: vec![] }
    }
    fn buffer() -> BlockBatchBuffer { BlockBatchBuffer::new(10,[9;32],1,"filter".into(),8,1000) }
    fn offline() -> OfflineCorpusSeal { OfflineCorpusSeal { epoch: 1,input_fingerprint:"corpus-sha".into(),completed_ns:100,completed_wall:101.0 } }
    fn canonical() -> CanonicalLogsSeal { CanonicalLogsSeal { epoch:1,block:10,canonical_hash_before:[9;32],canonical_hash_after:[9;32],filter_fingerprint:"filter".into(),response_complete:true,started_ns:50,completed_ns:100,completed_wall:101.0 } }
    #[test] fn block_batch_heads_and_quiet_do_not_seal() {
        let mut b=buffer();b.push(log(1)).unwrap();b.note_head(100);b.check_timeout(999).unwrap();assert!(!b.is_sealed());
        assert_eq!(b.check_timeout(1000),Err(BatchError::Timeout));assert!(b.seal_offline(offline()).is_err());
    }
    #[test] fn block_batch_offline_sort_duplicate_and_one_use() {
        let mut b=buffer();b.push(log(2)).unwrap();b.push(log(1)).unwrap();assert_eq!(b.push(log(1)),Ok(PushOutcome::Duplicate));
        let sealed=b.seal_offline(offline()).unwrap();assert_eq!(sealed.logs().iter().map(|x|x.log.log_index).collect::<Vec<_>>(),vec![1,2]);
        assert!(matches!(sealed.scope(),CompletionScope::OfflineCorpusSubset{..}));assert!(b.seal_offline(offline()).is_err());
        assert_eq!(b.push(log(3)),Err(BatchError::LateLog));
    }
    #[test] fn block_batch_canonical_complete_and_zero_logs() {
        let mut b=buffer();b.push(log(1)).unwrap();let sealed=b.seal_canonical(canonical(),vec![log(2),log(1)]).unwrap();
        assert_eq!(sealed.logs().len(),2);assert!(matches!(sealed.scope(),CompletionScope::CanonicalFilteredLogs{..}));
        assert!(buffer().seal_canonical(canonical(),vec![]).unwrap().logs().is_empty());
    }
    #[test] fn block_batch_incomplete_conflict_removed_disconnect_are_closed() {
        let mut b=buffer();b.push(log(1)).unwrap();assert!(matches!(b.seal_canonical(canonical(),vec![]),Err(BatchError::IncompleteResponse)));
        let mut b=buffer();let duplicate=log(1);
        assert!(matches!(b.seal_canonical(canonical(),vec![log(1),duplicate]),Err(BatchError::ConflictingDuplicate)));
        let mut b=buffer();let mut r=log(1);r.log.removed=true;assert_eq!(b.push(r),Err(BatchError::Removed));
        let mut b=buffer();b.disconnect().unwrap_err();assert!(b.seal_offline(offline()).is_err());
        let mut b=buffer();b.push(log(1)).unwrap();let mut r=log(1);r.log.data=vec![99];assert_eq!(b.push(r),Err(BatchError::ConflictingDuplicate));
    }
    #[test] fn block_batch_jobs_conflict_and_observed_provenance_survive() {
        let mut original=log(1);
        original.applied_jobs.push(AppliedJob::MarketRefs {id:Some(7),base_fee_wei:Some(12),wall:100.0});
        let mut b=buffer(); b.push(original.clone()).unwrap();
        assert_eq!(b.push(log(1)),Err(BatchError::ConflictingDuplicate));
        let mut b=buffer(); b.push(original.clone()).unwrap();
        let mut rpc=log(1); rpc.log.recv_ns=Some(99); rpc.log.recv_wall=Some(100.5);
        let sealed=b.seal_canonical(canonical(),vec![rpc]).unwrap();
        assert_eq!(sealed.logs()[0].log.recv_ns,original.log.recv_ns);
        assert_eq!(sealed.logs()[0].applied_jobs,original.applied_jobs);
    }
    #[test] fn block_batch_proof_epoch_hash_filter_clock_and_order_fail() {
        let mut p=canonical();p.canonical_hash_after=[8;32];assert!(buffer().seal_canonical(p,vec![]).is_err());
        let mut p=canonical();p.epoch=2;assert!(buffer().seal_canonical(p,vec![]).is_err());
        let mut p=canonical();p.filter_fingerprint="other".into();assert!(buffer().seal_canonical(p,vec![]).is_err());
        let mut p=canonical();p.response_complete=false;assert!(buffer().seal_canonical(p,vec![]).is_err());
        let mut p=canonical();p.completed_ns=1;assert!(buffer().seal_canonical(p,vec![log(1)]).is_err());
        let mut second=log(2);second.log.tx_index=0;assert!(buffer().seal_canonical(canonical(),vec![log(1),second]).is_err());
    }
}
