//! Anchor-bound, fail-closed state mirror for offline EVM replay.
//!
//! Unknown account/code/storage/block-hash reads return a serializable
//! [`MirrorDbError::Missing`] request. They are never silently converted to
//! empty code, zero storage, or an absent account. Responses are accepted only
//! when their block-end provenance exactly matches the mirror anchor.

use std::collections::{BTreeMap, BTreeSet};

use alloy_primitives::{keccak256, Address, B256, KECCAK256_EMPTY as KECCAK_EMPTY, U256};
use revm::{
    bytecode::Bytecode,
    database_interface::{DBErrorMarker, Database, DatabaseCommit},
    primitives::{AddressMap, HashMap},
    state::{Account, AccountInfo},
};
use serde::{Deserialize, Serialize};
use thiserror::Error;
use tiny_keccak::{Hasher, Keccak};

#[derive(Clone, Copy, Debug, Eq, PartialEq, Serialize, Deserialize)]
pub struct BlockAnchor {
    pub number: u64,
    pub hash: B256,
    pub epoch: u64,
}

#[derive(Clone, Copy, Debug, Eq, PartialEq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum EvidencePhase {
    BlockEnd,
    PostStateDiagnostic,
    Simulation,
}

#[derive(Clone, Copy, Debug, Eq, PartialEq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum EvidenceSource {
    RpcParentState,
    BlockEndLogs,
    PostStateDiagnostic,
    Simulation,
}

#[derive(Clone, Copy, Debug, Eq, PartialEq, Serialize, Deserialize)]
pub struct ParentState {
    pub anchor_number: u64,
    pub anchor_hash: B256,
    pub epoch: u64,
    pub phase: EvidencePhase,
    pub source: EvidenceSource,
}

impl ParentState {
    pub fn at(anchor: BlockAnchor) -> Self {
        Self {
            anchor_number: anchor.number,
            anchor_hash: anchor.hash,
            epoch: anchor.epoch,
            phase: EvidencePhase::BlockEnd,
            source: EvidenceSource::RpcParentState,
        }
    }
}

#[derive(Clone, Debug, Eq, PartialEq, Ord, PartialOrd, Serialize, Deserialize)]
#[serde(tag = "kind", content = "key", rename_all = "snake_case")]
pub enum PoolKey {
    V2(Address),
    V3(Address),
    V4 { manager: Address, pool_id: B256 },
}

/// Decoded pool fields are an auxiliary, anchor-proven view. They do not make
/// dynamic tick storage complete and are not an execution eligibility gate.
#[derive(Clone, Debug, Eq, PartialEq, Serialize, Deserialize)]
#[serde(tag = "version", rename_all = "snake_case")]
pub enum PoolState {
    V2 {
        reserve0: U256,
        reserve1: U256,
    },
    V3 {
        sqrt_price_x96: U256,
        liquidity: U256,
        tick: i32,
    },
    V4 {
        sqrt_price_x96: U256,
        liquidity: U256,
        tick: i32,
    },
}

#[derive(Clone, Debug, Eq, PartialEq, Ord, PartialOrd, Serialize, Deserialize)]
#[serde(tag = "kind", content = "data", rename_all = "snake_case")]
pub enum MissingField {
    Account,
    Code(B256),
    Storage(U256),
    BlockHash(u64),
    Pool(PoolKey),
}

#[derive(Clone, Debug, Eq, PartialEq, Ord, PartialOrd, Serialize, Deserialize)]
pub struct PrefetchRequest {
    pub anchor_number: u64,
    pub anchor_hash: B256,
    pub epoch: u64,
    pub address: Address,
    pub field: MissingField,
}

#[derive(Clone, Debug, Eq, PartialEq, Serialize, Deserialize)]
#[serde(tag = "kind", content = "data", rename_all = "snake_case")]
pub enum PrefetchValue {
    AccountPresent {
        balance: U256,
        nonce: u64,
        code_hash: B256,
        code: Option<Vec<u8>>,
    },
    AccountAbsent,
    Code {
        code_hash: B256,
        bytes: Vec<u8>,
    },
    Storage {
        value: U256,
    },
    BlockHash {
        number: u64,
        hash: B256,
    },
    PoolState {
        key: PoolKey,
        state: PoolState,
    },
}

#[derive(Clone, Debug, Eq, PartialEq, Serialize, Deserialize)]
pub struct PrefetchDone {
    pub request: PrefetchRequest,
    pub value: PrefetchValue,
    pub provenance: ParentState,
}

#[derive(Clone, Debug, Eq, PartialEq, Serialize, Deserialize)]
pub struct MirrorSnapshot {
    pub schema_version: u32,
    pub anchor: BlockAnchor,
    /// Producer completeness assertion only; it does not imply the address
    /// space or any unlisted storage slot is complete.
    pub complete: bool,
    pub entries: Vec<PrefetchDone>,
}

#[derive(Clone, Debug, Eq, PartialEq, Error, Serialize, Deserialize)]
pub enum MirrorDbError {
    #[error("missing prefetched state: {0:?}")]
    Missing(PrefetchRequest),
    #[error("state mirror integrity failure: {0}")]
    Integrity(String),
}

impl DBErrorMarker for MirrorDbError {}

#[derive(Clone, Debug)]
enum AccountEntry {
    Present(AccountInfo),
    Absent,
}

#[derive(Clone, Debug)]
pub struct MirrorDb {
    anchor: BlockAnchor,
    accounts: BTreeMap<Address, AccountEntry>,
    code: BTreeMap<B256, Vec<u8>>,
    storage: BTreeMap<(Address, U256), U256>,
    block_hashes: BTreeMap<u64, B256>,
    pools: BTreeMap<PoolKey, (PoolState, ParentState)>,
    read_set: BTreeSet<PrefetchRequest>,
    requests: BTreeSet<PrefetchRequest>,
    /// Simulation writes live only in this database value/clone.
    simulated_accounts: HashMap<Address, Account>,
    simulated_storage: BTreeMap<(Address, U256), U256>,
    created_accounts: BTreeSet<Address>,
    integrity_failure: Option<String>,
}

impl MirrorDb {
    pub fn new(anchor: BlockAnchor) -> Self {
        Self {
            anchor,
            accounts: BTreeMap::new(),
            code: BTreeMap::new(),
            storage: BTreeMap::new(),
            block_hashes: BTreeMap::new(),
            pools: BTreeMap::new(),
            read_set: BTreeSet::new(),
            requests: BTreeSet::new(),
            simulated_accounts: HashMap::default(),
            simulated_storage: BTreeMap::new(),
            created_accounts: BTreeSet::new(),
            integrity_failure: None,
        }
    }

    pub fn from_snapshot(snapshot: MirrorSnapshot) -> Result<Self, MirrorDbError> {
        if snapshot.schema_version != 1 {
            return Err(MirrorDbError::Integrity(format!(
                "unsupported schema_version {}",
                snapshot.schema_version
            )));
        }
        // The producer's completeness flag is retained as metadata only. It is
        // not proof that unlisted accounts or slots exist or are absent.
        let mut db = Self::new(snapshot.anchor);
        for entry in snapshot.entries {
            db.apply_prefetch(entry)?;
        }
        Ok(db)
    }

    pub fn anchor(&self) -> BlockAnchor {
        self.anchor
    }
    pub fn read_set(&self) -> &BTreeSet<PrefetchRequest> {
        &self.read_set
    }
    pub fn requests(&self) -> &BTreeSet<PrefetchRequest> {
        &self.requests
    }

    pub fn integrity_failure(&self) -> Option<&str> {
        self.integrity_failure.as_deref()
    }

    pub fn pool_state(&self, key: &PoolKey) -> Result<Option<&PoolState>, MirrorDbError> {
        self.ensure_integrity()?;
        Ok(self.pools.get(key).map(|entry| &entry.0))
    }

    pub fn pool_state_provenance(&self, key: &PoolKey) -> Option<ParentState> {
        self.pools.get(key).map(|entry| entry.1)
    }

    /// Pool metadata has an explicit miss request, but remains optional for
    /// callers that execute ordinary EVM code without decoded pool fields.
    pub fn pool_state_or_request(&mut self, key: &PoolKey) -> Result<&PoolState, MirrorDbError> {
        self.ensure_integrity()?;
        if self.pools.contains_key(key) {
            let address = match key {
                PoolKey::V2(address) | PoolKey::V3(address) => *address,
                PoolKey::V4 { manager, .. } => *manager,
            };
            let request = self.request(address, MissingField::Pool(key.clone()));
            self.read_set.insert(request);
            return Ok(&self.pools.get(key).expect("checked above").0);
        }
        let address = match key {
            PoolKey::V2(address) | PoolKey::V3(address) => *address,
            PoolKey::V4 { manager, .. } => *manager,
        };
        Err(self.missing(address, MissingField::Pool(key.clone())))
    }

    /// Return this execution branch's writes without changing the anchored baseline.
    pub fn export_overlay(&self) -> OverlayDelta {
        let accounts = self
            .simulated_accounts
            .iter()
            .map(|(a, account)| (*a, account.info.clone()))
            .collect();
        let storage = self
            .simulated_storage
            .iter()
            .map(|((a, slot), value)| (*a, *slot, *value))
            .collect();
        OverlayDelta { accounts, storage }
    }

    /// Apply one response after an EVM miss, then retry the uncommitted
    /// transaction against this DB/clone. Stale or post-state data is rejected.
    pub fn apply_prefetch(&mut self, done: PrefetchDone) -> Result<(), MirrorDbError> {
        self.ensure_integrity()?;
        let expected = self.request(done.request.address, done.request.field.clone());
        if done.request != expected {
            return Err(MirrorDbError::Integrity(
                "request anchor/address/field mismatch".into(),
            ));
        }
        if done.provenance.anchor_number != self.anchor.number
            || done.provenance.anchor_hash != self.anchor.hash
            || done.provenance.epoch != self.anchor.epoch
            || done.provenance.phase != EvidencePhase::BlockEnd
            || !matches!(
                done.provenance.source,
                EvidenceSource::RpcParentState | EvidenceSource::BlockEndLogs
            )
        {
            return Err(MirrorDbError::Integrity(
                "response is not block-end evidence at the exact anchor".into(),
            ));
        }
        // Pool logs prove decoded pool fields, not arbitrary EVM account/code/storage.
        if done.provenance.source == EvidenceSource::BlockEndLogs
            && !matches!(&done.request.field, MissingField::Pool(_))
        {
            return Err(MirrorDbError::Integrity(
                "pool logs cannot establish complete EVM read state".into(),
            ));
        }
        match (&done.request.field, done.value) {
            (
                MissingField::Account,
                PrefetchValue::AccountPresent {
                    balance,
                    nonce,
                    code_hash,
                    code,
                },
            ) => {
                let account_code = match code {
                    Some(bytes) => {
                        verify_code(code_hash, &bytes)?;
                        self.code.insert(code_hash, bytes.clone());
                        Some(Bytecode::new_raw(bytes.into()))
                    }
                    None if code_hash == KECCAK_EMPTY => Some(Bytecode::default()),
                    None => None,
                };
                let info = AccountInfo {
                    balance,
                    nonce,
                    code_hash,
                    account_id: None,
                    code: account_code,
                };
                self.accounts
                    .insert(done.request.address, AccountEntry::Present(info));
            }
            (MissingField::Account, PrefetchValue::AccountAbsent) => {
                self.accounts
                    .insert(done.request.address, AccountEntry::Absent);
            }
            (MissingField::Code(expected_hash), PrefetchValue::Code { code_hash, bytes })
                if *expected_hash == code_hash =>
            {
                verify_code(code_hash, &bytes)?;
                self.code.insert(code_hash, bytes);
            }
            (MissingField::Storage(slot), PrefetchValue::Storage { value }) => {
                self.storage.insert((done.request.address, *slot), value);
            }
            (
                MissingField::BlockHash(number),
                PrefetchValue::BlockHash {
                    number: response_number,
                    hash,
                },
            ) if *number == response_number => {
                if done.request.address != Address::ZERO {
                    return Err(MirrorDbError::Integrity(
                        "blockhash request must use the zero address sentinel".into(),
                    ));
                }
                // The mirror holds the parent (anchor) block while simulating
                // its child: BLOCKHASH(anchor.number) is therefore valid.
                if response_number > self.anchor.number
                    || self.anchor.number - response_number >= 256
                {
                    return Err(MirrorDbError::Integrity(
                        "blockhash is outside the EVM historical range".into(),
                    ));
                }
                if response_number == self.anchor.number && hash != self.anchor.hash {
                    return Err(MirrorDbError::Integrity(
                        "anchor block hash response differs from the verified anchor".into(),
                    ));
                }
                self.block_hashes.insert(response_number, hash);
            }
            (MissingField::Pool(expected), PrefetchValue::PoolState { key, state })
                if *expected == key
                    && done.request.address
                        == match &key {
                            PoolKey::V2(address) | PoolKey::V3(address) => *address,
                            PoolKey::V4 { manager, .. } => *manager,
                        } =>
            {
                self.pools.insert(key, (state, done.provenance));
            }
            _ => {
                return Err(MirrorDbError::Integrity(
                    "prefetch response type does not match requested field".into(),
                ))
            }
        }
        self.requests.remove(&done.request);
        Ok(())
    }

    /// Reanchor clears all state on any anchor change. Callers that need
    /// continuity should use [`CanonicalMirror::begin_advance`] so the parent
    /// link and read-set refresh are explicit.
    pub fn reanchor(&mut self, anchor: BlockAnchor) {
        if anchor != self.anchor {
            *self = Self::new(anchor);
        }
    }

    fn request(&mut self, address: Address, field: MissingField) -> PrefetchRequest {
        PrefetchRequest {
            anchor_number: self.anchor.number,
            anchor_hash: self.anchor.hash,
            epoch: self.anchor.epoch,
            address,
            field,
        }
    }

    fn missing(&mut self, address: Address, field: MissingField) -> MirrorDbError {
        let request = self.request(address, field);
        self.read_set.insert(request.clone());
        self.requests.insert(request.clone());
        MirrorDbError::Missing(request)
    }
}

/// A read-set refresh at a newly observed canonical parent. The new DB starts
/// empty; old values are never copied across anchors. `complete()` means only
/// that every previously observed read has a refreshed value. It is not a
/// claim that the EVM address space, Nitro system state, or unobserved slots
/// are complete, and must not be used as an execution qualification by itself.
#[derive(Clone, Debug)]
pub struct CanonicalRefreshSession {
    previous_anchor: BlockAnchor,
    next_anchor: BlockAnchor,
    required: BTreeSet<PrefetchRequest>,
    refreshed: BTreeSet<PrefetchRequest>,
    db: MirrorDb,
}

impl CanonicalRefreshSession {
    pub fn previous_anchor(&self) -> BlockAnchor {
        self.previous_anchor
    }
    pub fn next_anchor(&self) -> BlockAnchor {
        self.next_anchor
    }
    pub fn required_requests(&self) -> &BTreeSet<PrefetchRequest> {
        &self.required
    }
    pub fn refreshed_requests(&self) -> &BTreeSet<PrefetchRequest> {
        &self.refreshed
    }
    pub fn missing_requests(&self) -> BTreeSet<PrefetchRequest> {
        self.required.difference(&self.refreshed).cloned().collect()
    }
    pub fn complete(&self) -> bool {
        self.required == self.refreshed
    }
    /// Deliberately remains false: this API refreshes only the prior EVM
    /// read-set and has no evidence that all system-contract state is known.
    pub fn system_state_known(&self) -> bool {
        false
    }
    pub fn execution_ready(&self) -> bool {
        false
    }
    pub fn apply_refresh(&mut self, done: PrefetchDone) -> Result<(), MirrorDbError> {
        if !self.required.contains(&done.request) {
            return Err(MirrorDbError::Integrity(
                "refresh response was not requested by the prior read-set".into(),
            ));
        }
        if self.refreshed.contains(&done.request) {
            return Err(MirrorDbError::Integrity(
                "duplicate read-set refresh response".into(),
            ));
        }
        let refreshed_request = done.request.clone();
        self.db.apply_prefetch(done)?;
        self.refreshed.insert(refreshed_request.clone());
        // Preserve the dependency set across repeated canonical advances even
        // if a consumer does not re-read a field in every block.
        self.db.read_set.insert(refreshed_request);
        Ok(())
    }
    /// Exposes the newly anchored partial DB for diagnostics/replay orchestration.
    /// Callers must still gate execution on all other environment/system-state
    /// requirements; this is not a qualified mirror.
    pub fn refreshed_db(&self) -> &MirrorDb {
        &self.db
    }
    pub fn into_refreshed_db(self) -> Result<MirrorDb, MirrorDbError> {
        if !self.complete() {
            return Err(MirrorDbError::Integrity(format!(
                "read-set refresh incomplete: {}/{} fields",
                self.refreshed.len(),
                self.required.len()
            )));
        }
        Ok(self.db)
    }
}

/// Owns the confirmed parent-state mirror. Prediction branches are clones and
/// cannot mutate this state; a canonical transition is accepted only for an
/// exact consecutive parent link in the same epoch.
#[derive(Clone, Debug)]
pub struct CanonicalMirror {
    confirmed: MirrorDb,
    invalid_reason: Option<String>,
}

impl CanonicalMirror {
    pub fn new(confirmed: MirrorDb) -> Self {
        Self {
            confirmed,
            invalid_reason: None,
        }
    }
    pub fn confirmed(&self) -> Result<&MirrorDb, MirrorDbError> {
        self.ensure_valid()?;
        Ok(&self.confirmed)
    }
    pub fn invalid_reason(&self) -> Option<&str> {
        self.invalid_reason.as_deref()
    }
    pub fn prediction_branch(&self) -> Result<PredictionBranch, MirrorDbError> {
        self.ensure_valid()?;
        Ok(PredictionBranch {
            parent_anchor: self.confirmed.anchor(),
            db: self.confirmed.clone(),
        })
    }
    pub fn begin_advance(
        &mut self,
        next_anchor: BlockAnchor,
        observed_parent_hash: B256,
    ) -> Result<CanonicalRefreshSession, MirrorDbError> {
        self.ensure_valid()?;
        let previous = self.confirmed.anchor();
        if next_anchor.number != previous.number.saturating_add(1) {
            return self.invalidate(MirrorDbError::Integrity(format!(
                "canonical advance must be consecutive: previous={}, next={}",
                previous.number, next_anchor.number
            )));
        }
        if observed_parent_hash != previous.hash {
            return self.invalidate(MirrorDbError::Integrity(
                "canonical parent hash mismatch; invalidate mirror on reorg".into(),
            ));
        }
        if next_anchor.epoch != previous.epoch {
            return self.invalidate(MirrorDbError::Integrity(
                "canonical epoch changed; invalidate mirror".into(),
            ));
        }
        let required = self
            .confirmed
            .read_set()
            .iter()
            .map(|r| PrefetchRequest {
                anchor_number: next_anchor.number,
                anchor_hash: next_anchor.hash,
                epoch: next_anchor.epoch,
                address: r.address,
                field: r.field.clone(),
            })
            .collect();
        Ok(CanonicalRefreshSession {
            previous_anchor: previous,
            next_anchor,
            required,
            refreshed: BTreeSet::new(),
            db: MirrorDb::new(next_anchor),
        })
    }
    /// Replaces confirmed state only after every prior read has been refreshed.
    /// System-state support remains a separate required qualification gate.
    pub fn install_refreshed(
        &mut self,
        session: CanonicalRefreshSession,
    ) -> Result<(), MirrorDbError> {
        self.ensure_valid()?;
        if session.previous_anchor != self.confirmed.anchor() {
            return self.invalidate(MirrorDbError::Integrity(
                "refresh session parent is no longer the confirmed anchor".into(),
            ));
        }
        self.confirmed = session.into_refreshed_db()?;
        Ok(())
    }
    /// Merge only the read dependencies observed by a prediction branch.
    /// Predicted values and EVM writes are never copied into confirmed state.
    pub fn merge_prediction_read_set(
        &mut self,
        branch: &PredictionBranch,
    ) -> Result<usize, MirrorDbError> {
        self.ensure_valid()?;
        let anchor = self.confirmed.anchor();
        if branch.parent_anchor != anchor || branch.db.anchor() != anchor {
            return Err(MirrorDbError::Integrity(
                "prediction branch is not rooted at the confirmed anchor".into(),
            ));
        }
        let mut added = 0;
        for request in branch.db.read_set() {
            if request.anchor_number != anchor.number
                || request.anchor_hash != anchor.hash
                || request.epoch != anchor.epoch
            {
                return Err(MirrorDbError::Integrity(
                    "prediction read-set contains a different anchor".into(),
                ));
            }
            added += usize::from(self.confirmed.read_set.insert(request.clone()));
        }
        Ok(added)
    }
    fn ensure_valid(&self) -> Result<(), MirrorDbError> {
        match &self.invalid_reason {
            Some(reason) => Err(MirrorDbError::Integrity(format!(
                "canonical mirror invalidated: {reason}"
            ))),
            None => Ok(()),
        }
    }
    fn invalidate<T>(&mut self, error: MirrorDbError) -> Result<T, MirrorDbError> {
        let reason = error.to_string();
        self.invalid_reason = Some(reason);
        Err(error)
    }
}

#[derive(Clone, Debug)]
pub struct PredictionBranch {
    parent_anchor: BlockAnchor,
    db: MirrorDb,
}

impl PredictionBranch {
    pub fn parent_anchor(&self) -> BlockAnchor {
        self.parent_anchor
    }
    pub fn db(&self) -> &MirrorDb {
        &self.db
    }
    pub fn db_mut(&mut self) -> &mut MirrorDb {
        &mut self.db
    }
}

fn verify_code(expected: B256, bytes: &[u8]) -> Result<(), MirrorDbError> {
    let actual = keccak256(bytes);
    if actual != expected {
        return Err(MirrorDbError::Integrity(format!(
            "code hash mismatch: expected {expected}, got {actual}"
        )));
    }
    Ok(())
}

impl Database for MirrorDb {
    type Error = MirrorDbError;

    fn basic(&mut self, address: Address) -> Result<Option<AccountInfo>, Self::Error> {
        self.ensure_integrity()?;
        if let Some(account) = self.simulated_accounts.get(&address) {
            return Ok(Some(account.info.clone()));
        }
        let request = self.request(address, MissingField::Account);
        self.read_set.insert(request);
        match self.accounts.get(&address) {
            Some(AccountEntry::Present(info)) => Ok(Some(info.clone())),
            Some(AccountEntry::Absent) => Ok(None),
            None => Err(self.missing(address, MissingField::Account)),
        }
    }

    fn code_by_hash(&mut self, code_hash: B256) -> Result<Bytecode, Self::Error> {
        self.ensure_integrity()?;
        if code_hash == KECCAK_EMPTY {
            return Ok(Bytecode::default());
        }
        if let Some(account) = self
            .simulated_accounts
            .values()
            .find(|a| a.info.code_hash == code_hash)
        {
            if let Some(code) = &account.info.code {
                return Ok(code.clone());
            }
        }
        if let Some(bytes) = self.code.get(&code_hash) {
            return Ok(Bytecode::new_raw(bytes.clone().into()));
        }
        let address = self
            .accounts
            .iter()
            .find_map(|(a, e)| match e {
                AccountEntry::Present(i) if i.code_hash == code_hash => Some(*a),
                _ => None,
            })
            .unwrap_or(Address::ZERO);
        Err(self.missing(address, MissingField::Code(code_hash)))
    }

    fn storage(&mut self, address: Address, index: U256) -> Result<U256, Self::Error> {
        self.ensure_integrity()?;
        let key = (address, index);
        let request = self.request(address, MissingField::Storage(index));
        self.read_set.insert(request);
        if let Some(value) = self.simulated_storage.get(&key) {
            return Ok(*value);
        }
        if self.created_accounts.contains(&address)
            || matches!(self.accounts.get(&address), Some(AccountEntry::Absent))
        {
            return Ok(U256::ZERO);
        }
        self.storage
            .get(&key)
            .copied()
            .ok_or_else(|| self.missing(address, MissingField::Storage(index)))
    }

    fn block_hash(&mut self, number: u64) -> Result<B256, Self::Error> {
        self.ensure_integrity()?;
        let request = self.request(Address::ZERO, MissingField::BlockHash(number));
        self.read_set.insert(request);
        self.block_hashes
            .get(&number)
            .copied()
            .ok_or_else(|| self.missing(Address::ZERO, MissingField::BlockHash(number)))
    }
}

impl DatabaseCommit for MirrorDb {
    fn commit(&mut self, changes: AddressMap<Account>) {
        for (address, account) in changes {
            if !account.is_touched() {
                continue;
            }
            if account.is_selfdestructed() {
                self.clear_account_overlay(address);
                self.accounts.insert(address, AccountEntry::Absent);
                continue;
            }
            if account.is_created() {
                // EVM-created storage starts at zero even when a stale parent
                // snapshot has values for the same address/slots.
                self.clear_account_storage(address);
                self.created_accounts.insert(address);
            }
            if let Some(code) = &account.info.code {
                let bytes = code.original_bytes().to_vec();
                if account.info.code_hash != KECCAK_EMPTY {
                    if let Err(err) = verify_code(account.info.code_hash, &bytes) {
                        self.integrity_failure = Some(err.to_string());
                        continue;
                    }
                    self.code.insert(account.info.code_hash, bytes);
                }
            }
            for (slot, value) in &account.storage {
                self.simulated_storage
                    .insert((address, *slot), value.present_value());
            }
            self.accounts
                .insert(address, AccountEntry::Present(account.info.clone()));
            self.simulated_accounts.insert(address, account);
        }
    }
}

impl MirrorDb {
    fn ensure_integrity(&self) -> Result<(), MirrorDbError> {
        match &self.integrity_failure {
            Some(reason) => Err(MirrorDbError::Integrity(reason.clone())),
            None => Ok(()),
        }
    }

    fn clear_account_storage(&mut self, address: Address) {
        self.storage.retain(|(owner, _), _| *owner != address);
        self.simulated_storage
            .retain(|(owner, _), _| *owner != address);
    }

    fn clear_account_overlay(&mut self, address: Address) {
        self.clear_account_storage(address);
        self.created_accounts.remove(&address);
        self.simulated_accounts.remove(&address);
    }
}

#[derive(Clone, Debug, Default, Eq, PartialEq, Serialize, Deserialize)]
pub struct OverlayDelta {
    pub accounts: Vec<(Address, AccountInfo)>,
    pub storage: Vec<(Address, U256, U256)>,
}

/// Keccak helper useful to snapshot producers without adding another crate.
pub fn code_hash(bytes: &[u8]) -> B256 {
    let mut out = [0u8; 32];
    let mut hasher = Keccak::v256();
    hasher.update(bytes);
    hasher.finalize(&mut out);
    B256::from(out)
}

#[cfg(test)]
mod tests {
    use super::*;
    use revm::database_interface::Database;

    fn anchor(n: u64, b: u8) -> BlockAnchor {
        BlockAnchor {
            number: n,
            hash: B256::repeat_byte(b),
            epoch: 1,
        }
    }
    fn done(
        anchor: BlockAnchor,
        address: Address,
        field: MissingField,
        value: PrefetchValue,
    ) -> PrefetchDone {
        PrefetchDone {
            request: PrefetchRequest {
                anchor_number: anchor.number,
                anchor_hash: anchor.hash,
                epoch: anchor.epoch,
                address,
                field,
            },
            value,
            provenance: ParentState::at(anchor),
        }
    }

    #[test]
    fn unknown_is_request_and_explicit_absent_is_none() {
        let a = anchor(10, 1);
        let who = Address::repeat_byte(2);
        let mut db = MirrorDb::new(a);
        let err = db.basic(who).unwrap_err();
        let req = match err {
            MirrorDbError::Missing(r) => r,
            e => panic!("{e}"),
        };
        assert_eq!(req.field, MissingField::Account);
        db.apply_prefetch(done(
            a,
            who,
            MissingField::Account,
            PrefetchValue::AccountAbsent,
        ))
        .unwrap();
        assert_eq!(db.basic(who).unwrap(), None);
    }

    #[test]
    fn pool_log_evidence_cannot_fill_unknown_account_or_storage() {
        let a = anchor(11, 3);
        let who = Address::repeat_byte(4);
        let mut db = MirrorDb::new(a);
        let mut entry = done(a, who, MissingField::Account, PrefetchValue::AccountAbsent);
        entry.provenance.source = EvidenceSource::BlockEndLogs;
        assert!(db.apply_prefetch(entry).is_err());
        let mut entry = done(
            a,
            who,
            MissingField::Storage(U256::ZERO),
            PrefetchValue::Storage { value: U256::ZERO },
        );
        entry.provenance.source = EvidenceSource::BlockEndLogs;
        assert!(db.apply_prefetch(entry).is_err());
        assert!(matches!(db.basic(who), Err(MirrorDbError::Missing(_))));
    }

    #[test]
    fn storage_zero_requires_explicit_prefetch_and_snapshot_roundtrips() {
        let a = anchor(11, 3);
        let who = Address::repeat_byte(4);
        let slot = U256::from(7);
        let mut db = MirrorDb::new(a);
        assert!(matches!(
            db.storage(who, slot),
            Err(MirrorDbError::Missing(_))
        ));
        let entry = done(
            a,
            who,
            MissingField::Storage(slot),
            PrefetchValue::Storage { value: U256::ZERO },
        );
        db.apply_prefetch(entry.clone()).unwrap();
        assert_eq!(db.storage(who, slot).unwrap(), U256::ZERO);
        let snapshot = MirrorSnapshot {
            schema_version: 1,
            anchor: a,
            complete: true,
            entries: vec![entry],
        };
        let wire = serde_json::to_string(&snapshot).unwrap();
        let decoded: MirrorSnapshot = serde_json::from_str(&wire).unwrap();
        assert_eq!(
            MirrorDb::from_snapshot(decoded)
                .unwrap()
                .storage(who, slot)
                .unwrap(),
            U256::ZERO
        );
    }

    #[test]
    fn stale_and_post_state_provenance_rejected_and_reanchor_clears() {
        let a = anchor(1, 8);
        let who = Address::repeat_byte(9);
        let mut db = MirrorDb::new(a);
        let mut stale = done(a, who, MissingField::Account, PrefetchValue::AccountAbsent);
        stale.provenance.anchor_hash = B256::repeat_byte(10);
        assert!(matches!(
            db.apply_prefetch(stale),
            Err(MirrorDbError::Integrity(_))
        ));
        let mut post = done(a, who, MissingField::Account, PrefetchValue::AccountAbsent);
        post.provenance.phase = EvidencePhase::PostStateDiagnostic;
        assert!(matches!(
            db.apply_prefetch(post),
            Err(MirrorDbError::Integrity(_))
        ));
        db.apply_prefetch(done(
            a,
            who,
            MissingField::Account,
            PrefetchValue::AccountAbsent,
        ))
        .unwrap();
        db.reanchor(anchor(1, 11));
        assert!(matches!(db.basic(who), Err(MirrorDbError::Missing(_))));
    }

    #[test]
    fn supplied_code_is_hash_checked() {
        let a = anchor(4, 2);
        let who = Address::repeat_byte(5);
        let mut db = MirrorDb::new(a);
        let err = db
            .apply_prefetch(done(
                a,
                who,
                MissingField::Account,
                PrefetchValue::AccountPresent {
                    balance: U256::ZERO,
                    nonce: 0,
                    code_hash: B256::repeat_byte(1),
                    code: Some(vec![0x60, 0x00]),
                },
            ))
            .unwrap_err();
        assert!(matches!(err, MirrorDbError::Integrity(_)));
    }

    #[test]
    fn clone_commit_isolated_and_exported_as_delta() {
        let baseline = MirrorDb::new(anchor(9, 12));
        let mut branch = baseline.clone();
        let who = Address::repeat_byte(13);
        let mut changes = AddressMap::default();
        let mut account = Account::default();
        account.mark_touch();
        account.info.balance = U256::from(99);
        changes.insert(who, account);
        branch.commit(changes);
        assert_eq!(branch.export_overlay().accounts.len(), 1);
        assert_eq!(baseline.export_overlay(), OverlayDelta::default());
        assert_eq!(branch.basic(who).unwrap().unwrap().balance, U256::from(99));
    }

    #[test]
    fn pool_state_carries_anchor_provenance() {
        let a = anchor(20, 22);
        let manager = Address::repeat_byte(23);
        let key = PoolKey::V3(manager);
        let state = PoolState::V3 {
            sqrt_price_x96: U256::from(24),
            liquidity: U256::from(25),
            tick: 26,
        };
        let mut db = MirrorDb::new(a);
        assert!(matches!(
            db.pool_state_or_request(&key),
            Err(MirrorDbError::Missing(_))
        ));
        db.apply_prefetch(done(
            a,
            manager,
            MissingField::Pool(key.clone()),
            PrefetchValue::PoolState {
                key: key.clone(),
                state: state.clone(),
            },
        ))
        .unwrap();
        assert_eq!(db.pool_state(&key).unwrap(), Some(&state));
        assert_eq!(db.pool_state_provenance(&key), Some(ParentState::at(a)));
    }

    #[test]
    fn canonical_refresh_requires_exact_continuity_and_refetches_read_set() {
        let a = anchor(70, 71);
        let who = Address::repeat_byte(72);
        let slot = U256::from(3);
        let mut db = MirrorDb::new(a);
        db.apply_prefetch(done(
            a,
            who,
            MissingField::Account,
            PrefetchValue::AccountPresent {
                balance: U256::from(9),
                nonce: 2,
                code_hash: KECCAK_EMPTY,
                code: None,
            },
        ))
        .unwrap();
        db.apply_prefetch(done(
            a,
            who,
            MissingField::Storage(slot),
            PrefetchValue::Storage {
                value: U256::from(4),
            },
        ))
        .unwrap();
        assert_eq!(db.storage(who, slot).unwrap(), U256::from(4));
        db.basic(who).unwrap();

        let mut canonical = CanonicalMirror::new(db);
        let mut branch = canonical.prediction_branch().unwrap();
        let mut changes = AddressMap::default();
        let mut changed = Account::default();
        changed.mark_touch();
        changed.info.balance = U256::from(1000);
        changes.insert(who, changed);
        branch.db_mut().commit(changes);
        let mut confirmed_probe = canonical.confirmed().unwrap().clone();
        assert_eq!(
            confirmed_probe.basic(who).unwrap().unwrap().balance,
            U256::from(9)
        );

        let next = anchor(71, 73);
        let mut refresh = canonical.begin_advance(next, a.hash).unwrap();
        assert_eq!(refresh.required_requests().len(), 2);
        assert!(!refresh.complete());
        assert!(!refresh.system_state_known());
        let required = refresh.required_requests().clone();
        let account_request = required
            .iter()
            .find(|r| r.field == MissingField::Account)
            .unwrap()
            .clone();
        refresh
            .apply_refresh(PrefetchDone {
                request: account_request,
                value: PrefetchValue::AccountPresent {
                    balance: U256::from(10),
                    nonce: 2,
                    code_hash: KECCAK_EMPTY,
                    code: None,
                },
                provenance: ParentState::at(next),
            })
            .unwrap();
        assert!(!refresh.complete());
        assert!(refresh.into_refreshed_db().is_err());

        let mut refresh = canonical.begin_advance(next, a.hash).unwrap();
        for request in refresh.required_requests().clone() {
            let value = match request.field {
                MissingField::Account => PrefetchValue::AccountPresent {
                    balance: U256::from(10),
                    nonce: 2,
                    code_hash: KECCAK_EMPTY,
                    code: None,
                },
                MissingField::Storage(_) => PrefetchValue::Storage {
                    value: U256::from(5),
                },
                other => panic!("unexpected refresh field: {other:?}"),
            };
            refresh
                .apply_refresh(PrefetchDone {
                    request,
                    value,
                    provenance: ParentState::at(next),
                })
                .unwrap();
        }
        assert!(refresh.complete());
        let mut refreshed = refresh.into_refreshed_db().unwrap();
        assert_eq!(refreshed.anchor(), next);
        assert_eq!(
            refreshed.basic(who).unwrap().unwrap().balance,
            U256::from(10)
        );
        assert_eq!(refreshed.storage(who, slot).unwrap(), U256::from(5));
        assert_eq!(refreshed.read_set().len(), 2);
        let mut next_canonical = CanonicalMirror::new(refreshed);
        let next2 = anchor(72, 74);
        let refresh2 = next_canonical.begin_advance(next2, next.hash).unwrap();
        assert_eq!(refresh2.required_requests().len(), 2);
        assert!(!refresh2.system_state_known());

        let mut installed = CanonicalMirror::new(canonical.confirmed().unwrap().clone());
        let mut install_session = installed.begin_advance(next, a.hash).unwrap();
        for request in install_session.required_requests().clone() {
            let value = match request.field {
                MissingField::Account => PrefetchValue::AccountPresent {
                    balance: U256::from(10),
                    nonce: 2,
                    code_hash: KECCAK_EMPTY,
                    code: None,
                },
                MissingField::Storage(_) => PrefetchValue::Storage {
                    value: U256::from(5),
                },
                other => panic!("unexpected refresh field: {other:?}"),
            };
            install_session
                .apply_refresh(PrefetchDone {
                    request,
                    value,
                    provenance: ParentState::at(next),
                })
                .unwrap();
        }
        installed.install_refreshed(install_session).unwrap();
        assert_eq!(installed.confirmed().unwrap().anchor(), next);
        let next2_session = installed.begin_advance(next2, next.hash).unwrap();
        assert_eq!(next2_session.required_requests().len(), 2);

        assert!(canonical.begin_advance(anchor(72, 74), next.hash).is_err());
        assert!(canonical.invalid_reason().is_some());
        assert!(canonical.prediction_branch().is_err());
        assert!(canonical.confirmed().is_err());
        assert!(canonical
            .begin_advance(next, B256::repeat_byte(99))
            .is_err());
        assert!(canonical
            .begin_advance(BlockAnchor { epoch: 2, ..next }, a.hash,)
            .is_err());
    }

    #[test]
    fn pool_log_refresh_cannot_fill_evm_readset() {
        let a = anchor(80, 81);
        let who = Address::repeat_byte(82);
        let mut db = MirrorDb::new(a);
        db.apply_prefetch(done(
            a,
            who,
            MissingField::Account,
            PrefetchValue::AccountAbsent,
        ))
        .unwrap();
        db.basic(who).unwrap();
        let mut canonical = CanonicalMirror::new(db);
        let next = anchor(81, 83);
        let mut refresh = canonical.begin_advance(next, a.hash).unwrap();
        let request = refresh.required_requests().iter().next().unwrap().clone();
        let mut entry = PrefetchDone {
            request,
            value: PrefetchValue::AccountAbsent,
            provenance: ParentState::at(next),
        };
        entry.provenance.source = EvidenceSource::BlockEndLogs;
        assert!(refresh.apply_refresh(entry).is_err());
        assert!(!refresh.complete());
    }

    #[test]
    fn prefetched_but_unread_fields_are_not_added_to_refresh_readset() {
        let a = anchor(90, 91);
        let who = Address::repeat_byte(92);
        let mut db = MirrorDb::new(a);
        db.apply_prefetch(done(
            a,
            who,
            MissingField::Account,
            PrefetchValue::AccountAbsent,
        ))
        .unwrap();
        assert!(db.read_set().is_empty());
        let mut canonical = CanonicalMirror::new(db);
        let next = anchor(91, 93);
        let session = canonical.begin_advance(next, a.hash).unwrap();
        assert!(session.required_requests().is_empty());
        assert!(session.complete());
        assert!(!session.system_state_known());
    }

    #[test]
    fn branch_readset_can_merge_without_promoting_predicted_values() {
        let a = anchor(100, 101);
        let who = Address::repeat_byte(102);
        let mut baseline = MirrorDb::new(a);
        baseline
            .apply_prefetch(done(
                a,
                who,
                MissingField::Account,
                PrefetchValue::AccountPresent {
                    balance: U256::from(1),
                    nonce: 0,
                    code_hash: KECCAK_EMPTY,
                    code: None,
                },
            ))
            .unwrap();
        baseline.basic(who).unwrap();
        let mut canonical = CanonicalMirror::new(baseline);
        let mut branch = canonical.prediction_branch().unwrap();
        let missing_slot = U256::from(777);
        assert!(matches!(
            branch.db_mut().storage(who, missing_slot),
            Err(MirrorDbError::Missing(_))
        ));
        let before = canonical.confirmed().unwrap().read_set().len();
        assert_eq!(canonical.merge_prediction_read_set(&branch).unwrap(), 1);
        assert_eq!(canonical.confirmed().unwrap().read_set().len(), before + 1);
        let mut confirmed_probe = canonical.confirmed().unwrap().clone();
        assert!(matches!(
            confirmed_probe.storage(who, missing_slot),
            Err(MirrorDbError::Missing(_))
        ));
        let next = anchor(101, 103);
        let session = canonical.begin_advance(next, a.hash).unwrap();
        assert!(session.required_requests().iter().any(|request| {
            request.field == MissingField::Storage(missing_slot) && request.anchor_hash == next.hash
        }));
    }

    #[test]
    fn epoch_mismatch_and_future_blockhash_are_rejected() {
        let a = anchor(30, 31);
        let mut db = MirrorDb::new(a);
        let mut wrong_epoch = done(
            a,
            Address::ZERO,
            MissingField::Account,
            PrefetchValue::AccountAbsent,
        );
        wrong_epoch.provenance.epoch += 1;
        assert!(matches!(
            db.apply_prefetch(wrong_epoch),
            Err(MirrorDbError::Integrity(_))
        ));
        let parent = done(
            a,
            Address::ZERO,
            MissingField::BlockHash(30),
            PrefetchValue::BlockHash {
                number: 30,
                hash: a.hash,
            },
        );
        db.apply_prefetch(parent).unwrap();
        assert_eq!(db.block_hash(30).unwrap(), a.hash);
        let future = done(
            a,
            Address::ZERO,
            MissingField::BlockHash(31),
            PrefetchValue::BlockHash {
                number: 31,
                hash: B256::repeat_byte(32),
            },
        );
        assert!(matches!(
            db.apply_prefetch(future),
            Err(MirrorDbError::Integrity(_))
        ));
    }

    fn touched_account_with_slot(address: Address, slot: U256, value: U256) -> (Address, Account) {
        let mut account = Account::default();
        account.mark_touch();
        let mut slot_value = revm::state::EvmStorageSlot::default();
        slot_value.present_value = value;
        account.storage.insert(slot, slot_value);
        (address, account)
    }

    #[test]
    fn created_account_resets_parent_storage_and_unlisted_slots_are_zero() {
        let a = anchor(50, 51);
        let address = Address::repeat_byte(52);
        let old_slot = U256::from(1);
        let new_slot = U256::from(2);
        let mut db = MirrorDb::new(a);
        db.apply_prefetch(done(
            a,
            address,
            MissingField::Account,
            PrefetchValue::AccountPresent {
                balance: U256::ZERO,
                nonce: 1,
                code_hash: KECCAK_EMPTY,
                code: None,
            },
        ))
        .unwrap();
        db.apply_prefetch(done(
            a,
            address,
            MissingField::Storage(old_slot),
            PrefetchValue::Storage {
                value: U256::from(777),
            },
        ))
        .unwrap();
        let (same_address, mut created) =
            touched_account_with_slot(address, new_slot, U256::from(5));
        created.mark_created();
        let deployed_code = vec![0x60, 0x00];
        let deployed_hash = code_hash(&deployed_code);
        created.info.code_hash = deployed_hash;
        created.info.code = Some(Bytecode::new_raw(deployed_code.clone().into()));
        let mut changes = AddressMap::default();
        changes.insert(same_address, created);
        db.commit(changes);
        assert_eq!(db.storage(address, old_slot).unwrap(), U256::ZERO);
        assert_eq!(db.storage(address, new_slot).unwrap(), U256::from(5));
        assert_eq!(db.storage(address, U256::from(3)).unwrap(), U256::ZERO);
        assert_eq!(
            db.code_by_hash(deployed_hash)
                .unwrap()
                .original_bytes()
                .to_vec(),
            deployed_code
        );
    }

    #[test]
    fn selfdestruct_deletes_account_and_storage_overlay() {
        let a = anchor(60, 61);
        let address = Address::repeat_byte(62);
        let slot = U256::from(1);
        let mut db = MirrorDb::new(a);
        db.apply_prefetch(done(
            a,
            address,
            MissingField::Account,
            PrefetchValue::AccountPresent {
                balance: U256::from(10),
                nonce: 1,
                code_hash: KECCAK_EMPTY,
                code: None,
            },
        ))
        .unwrap();
        db.apply_prefetch(done(
            a,
            address,
            MissingField::Storage(slot),
            PrefetchValue::Storage {
                value: U256::from(8),
            },
        ))
        .unwrap();
        let mut destroyed = Account::default();
        destroyed.mark_touch();
        destroyed.mark_selfdestruct();
        let mut changes = AddressMap::default();
        changes.insert(address, destroyed);
        db.commit(changes);
        assert_eq!(db.basic(address).unwrap(), None);
        assert_eq!(db.storage(address, slot).unwrap(), U256::ZERO);
    }

    #[test]
    fn committed_storage_survives_consecutive_transactions() {
        let a = anchor(70, 71);
        let address = Address::repeat_byte(72);
        let slot = U256::from(1);
        let mut db = MirrorDb::new(a);
        db.apply_prefetch(done(
            a,
            address,
            MissingField::Account,
            PrefetchValue::AccountPresent {
                balance: U256::ZERO,
                nonce: 1,
                code_hash: KECCAK_EMPTY,
                code: None,
            },
        ))
        .unwrap();
        db.apply_prefetch(done(
            a,
            address,
            MissingField::Storage(slot),
            PrefetchValue::Storage {
                value: U256::from(3),
            },
        ))
        .unwrap();
        let (address, first) = touched_account_with_slot(address, slot, U256::from(4));
        let mut first_changes = AddressMap::default();
        first_changes.insert(address, first);
        db.commit(first_changes);
        assert_eq!(db.storage(address, slot).unwrap(), U256::from(4));
        let (address, second) = touched_account_with_slot(address, slot, U256::from(9));
        let mut second_changes = AddressMap::default();
        second_changes.insert(address, second);
        db.commit(second_changes);
        assert_eq!(db.storage(address, slot).unwrap(), U256::from(9));
    }
}
