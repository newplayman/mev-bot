use crate::rpc::NodeRpcClient;
use alloy_primitives::{Address, B256, U256};
use parking_lot::RwLock;
use revm::{
    database_interface::{DBErrorMarker, DatabaseRef},
    primitives::{StorageKey, StorageValue},
    state::{AccountInfo, Bytecode},
};
use std::collections::{HashMap, HashSet};
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::Arc;
use thiserror::Error;
use tiny_keccak::{Hasher, Keccak};

#[derive(Error, Debug)]
pub enum CacheDbError {
    #[error("RPC error during DB fetch: {0}")]
    Rpc(String),
}

impl DBErrorMarker for CacheDbError {}

#[derive(Default)]
pub struct PersistentStateCache {
    pub accounts: RwLock<HashMap<Address, AccountInfo>>,
    pub contracts: RwLock<HashMap<B256, Bytecode>>,
    pub storage: RwLock<HashMap<(Address, U256), U256>>,
    pub stale_cache_incidents: AtomicU64,
    pub cold_misses: AtomicU64,
}

impl PersistentStateCache {
    pub fn new() -> Self {
        Self::default()
    }

    pub fn insert_account(&self, address: Address, info: AccountInfo) {
        if let Some(code) = &info.code {
            self.contracts.write().insert(info.code_hash, code.clone());
        }
        self.accounts.write().insert(address, info);
    }

    pub fn insert_storage(&self, address: Address, slot: U256, val: U256) {
        self.storage.write().insert((address, slot), val);
    }

    /// Invalidate slots touched during simulated block execution.
    /// Next access will miss cache and re-fetch from local node.
    pub fn invalidate_touched_slots(&self, slots: &HashSet<(Address, U256)>) {
        let mut storage = self.storage.write();
        for key in slots {
            storage.remove(key);
        }
    }

    pub fn cold_misses(&self) -> u64 {
        self.cold_misses.load(Ordering::Relaxed)
    }

    pub fn stale_cache_incidents(&self) -> u64 {
        self.stale_cache_incidents.load(Ordering::Relaxed)
    }

    pub fn record_staleness_incident(&self) {
        self.stale_cache_incidents.fetch_add(1, Ordering::Relaxed);
    }
}

pub struct BlockStateBackend {
    pub cache: Arc<PersistentStateCache>,
    pub rpc: Option<NodeRpcClient>,
    pub parent_block: u64,
    pub block_misses: AtomicU64,
}

impl BlockStateBackend {
    pub fn new(
        cache: Arc<PersistentStateCache>,
        rpc: Option<NodeRpcClient>,
        parent_block: u64,
    ) -> Self {
        Self {
            cache,
            rpc,
            parent_block,
            block_misses: AtomicU64::new(0),
        }
    }

    pub fn block_misses(&self) -> u64 {
        self.block_misses.load(Ordering::Relaxed)
    }
}

#[inline]
fn compute_code_hash(code_bytes: &[u8]) -> B256 {
    let mut keccak = Keccak::v256();
    let mut out = [0u8; 32];
    keccak.update(code_bytes);
    keccak.finalize(&mut out);
    B256::from(out)
}

impl DatabaseRef for BlockStateBackend {
    type Error = CacheDbError;

    fn basic_ref(&self, address: Address) -> Result<Option<AccountInfo>, Self::Error> {
        // 1. Check in-memory persistent cache
        if let Some(acc) = self.cache.accounts.read().get(&address).cloned() {
            return Ok(Some(acc));
        }

        // 2. Cold miss: query local node via JSON-RPC pinned to parent_block
        let rpc = match &self.rpc {
            Some(r) => r,
            None => {
                // In offline / unit test mode without RPC, return default empty account
                let empty_info = AccountInfo::default();
                self.cache.insert_account(address, empty_info.clone());
                return Ok(Some(empty_info));
            }
        };

        self.cache.cold_misses.fetch_add(1, Ordering::Relaxed);
        self.block_misses.fetch_add(1, Ordering::Relaxed);

        let balance = rpc
            .eth_get_balance(address, self.parent_block)
            .map_err(|e| CacheDbError::Rpc(e.to_string()))?;
        let nonce = rpc
            .eth_get_transaction_count(address, self.parent_block)
            .map_err(|e| CacheDbError::Rpc(e.to_string()))?;
        let code_bytes = rpc
            .eth_get_code(address, self.parent_block)
            .map_err(|e| CacheDbError::Rpc(e.to_string()))?;

        let code_hash = compute_code_hash(&code_bytes);
        let bytecode = if code_bytes.is_empty() {
            Bytecode::default()
        } else {
            Bytecode::new_raw(code_bytes)
        };

        let info = AccountInfo {
            balance,
            nonce,
            code_hash,
            code: Some(bytecode),
            account_id: None,
        };

        self.cache.insert_account(address, info.clone());
        Ok(Some(info))
    }

    fn code_by_hash_ref(&self, code_hash: B256) -> Result<Bytecode, Self::Error> {
        if let Some(code) = self.cache.contracts.read().get(&code_hash).cloned() {
            Ok(code)
        } else {
            Ok(Bytecode::default())
        }
    }

    fn storage_ref(&self, address: Address, index: StorageKey) -> Result<StorageValue, Self::Error> {
        let slot = index;
        // 1. Check in-memory persistent cache
        if let Some(&val) = self.cache.storage.read().get(&(address, slot)) {
            return Ok(val);
        }

        // 2. Cold miss: query local node via JSON-RPC pinned to parent_block
        let rpc = match &self.rpc {
            Some(r) => r,
            None => {
                return Ok(U256::ZERO);
            }
        };

        self.cache.cold_misses.fetch_add(1, Ordering::Relaxed);
        self.block_misses.fetch_add(1, Ordering::Relaxed);

        let val = rpc
            .eth_get_storage_at(address, slot, self.parent_block)
            .map_err(|e| CacheDbError::Rpc(e.to_string()))?;

        self.cache.insert_storage(address, slot, val);
        Ok(val)
    }

    fn block_hash_ref(&self, _number: u64) -> Result<B256, Self::Error> {
        Ok(B256::ZERO)
    }
}
