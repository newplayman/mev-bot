use crate::rpc::NodeRpcClient;
use alloy_primitives::{Address, B256, U256};
use parking_lot::RwLock;
use revm::{
    database_interface::{DBErrorMarker, DatabaseRef},
    primitives::{StorageKey, StorageValue},
    state::{AccountInfo, Bytecode},
};
use std::collections::{HashMap, HashSet};
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::Arc;
use thiserror::Error;
use tiny_keccak::{Hasher, Keccak};

#[derive(Error, Debug)]
pub enum CacheDbError {
    #[error("RPC error during DB fetch: {0}")]
    Rpc(String),
}

impl DBErrorMarker for CacheDbError {}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct CachedSlot {
    pub value: U256,
    pub block_number: u64,
}

#[derive(Default)]
pub struct PersistentStateCache {
    pub accounts: RwLock<HashMap<Address, AccountInfo>>,
    pub account_blocks: RwLock<HashMap<Address, u64>>,
    pub contracts: RwLock<HashMap<B256, Bytecode>>,
    pub storage: RwLock<HashMap<(Address, U256), CachedSlot>>,
    pub stale_cache_incidents: AtomicU64,
    pub cold_misses: AtomicU64,
}

impl PersistentStateCache {
    pub fn new() -> Self {
        Self::default()
    }

    pub fn insert_account(&self, address: Address, info: AccountInfo, block_number: u64) {
        if let Some(code) = &info.code {
            self.contracts.write().insert(info.code_hash, code.clone());
        }
        self.accounts.write().insert(address, info);
        self.account_blocks.write().insert(address, block_number);
    }

    pub fn insert_storage(&self, address: Address, slot: U256, val: U256, block_number: u64) {
        self.storage
            .write()
            .insert((address, slot), CachedSlot { value: val, block_number });
    }

    /// Invalidate slots touched during simulated block execution.
    /// Next access will miss cache and re-fetch from local node.
    pub fn invalidate_touched_slots(&self, slots: &HashSet<(Address, U256)>) {
        let mut storage = self.storage.write();
        for key in slots {
            storage.remove(key);
        }
    }

    /// Invalidate entire cache on trace failure fallback
    pub fn invalidate_all(&self) {
        self.storage.write().clear();
        self.accounts.write().clear();
        self.account_blocks.write().clear();
        self.contracts.write().clear();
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
    pub tx_had_stale_read: AtomicBool,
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
            tx_had_stale_read: AtomicBool::new(false),
        }
    }

    pub fn block_misses(&self) -> u64 {
        self.block_misses.load(Ordering::Relaxed)
    }

    pub fn take_stale_flag(&self) -> bool {
        self.tx_had_stale_read.swap(false, Ordering::Relaxed)
    }
}

#[inline]
pub fn compute_code_hash(code_bytes: &[u8]) -> B256 {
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
            let acc_block = self.cache.account_blocks.read().get(&address).copied().unwrap_or(0);
            if acc_block < self.parent_block {
                self.tx_had_stale_read.store(true, Ordering::Relaxed);
                self.cache.record_staleness_incident();
            }
            return Ok(Some(acc));
        }

        // 2. Cold miss: query local node via JSON-RPC pinned to parent_block
        let rpc = match &self.rpc {
            Some(r) => r,
            None => {
                // In offline / unit test mode without RPC, return default empty account
                let empty_info = AccountInfo::default();
                self.cache.insert_account(address, empty_info.clone(), self.parent_block);
                return Ok(Some(empty_info));
            }
        };

        self.cache.cold_misses.fetch_add(1, Ordering::Relaxed);
        self.block_misses.fetch_add(1, Ordering::Relaxed);

        let (balance, nonce, code_bytes) = rpc
            .eth_get_account_bundle(address, self.parent_block)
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

        self.cache.insert_account(address, info.clone(), self.parent_block);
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
        if let Some(cached) = self.cache.storage.read().get(&(address, slot)).copied() {
            if cached.block_number < self.parent_block {
                self.tx_had_stale_read.store(true, Ordering::Relaxed);
                self.cache.record_staleness_incident();
            }
            return Ok(cached.value);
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

        self.cache.insert_storage(address, slot, val, self.parent_block);
        Ok(val)
    }

    fn block_hash_ref(&self, _number: u64) -> Result<B256, Self::Error> {
        Ok(B256::ZERO)
    }
}

#[derive(Debug, Default, Clone, PartialEq, Eq)]
pub struct DiffApplyStats {
    pub accounts_updated: usize,
    pub storage_slots_updated: usize,
    pub storage_slots_deleted: usize,
    pub contracts_created: usize,
}

fn parse_u256_hex_or_dec(val: &serde_json::Value) -> Option<U256> {
    if let Some(s) = val.as_str() {
        let clean = s.trim();
        if let Some(hex_part) = clean.strip_prefix("0x").or_else(|| clean.strip_prefix("0X")) {
            if hex_part.is_empty() {
                Some(U256::ZERO)
            } else {
                U256::from_str_radix(hex_part, 16).ok()
            }
        } else {
            U256::from_str_radix(clean, 10).ok()
        }
    } else {
        val.as_u64().map(U256::from)
    }
}

fn parse_u64_hex_or_dec(val: &serde_json::Value) -> Option<u64> {
    if let Some(s) = val.as_str() {
        let clean = s.trim();
        if let Some(hex_part) = clean.strip_prefix("0x").or_else(|| clean.strip_prefix("0X")) {
            if hex_part.is_empty() {
                Some(0)
            } else {
                u64::from_str_radix(hex_part, 16).ok()
            }
        } else {
            clean.parse::<u64>().ok()
        }
    } else {
        val.as_u64()
    }
}

fn apply_post_map(
    cache: &PersistentStateCache,
    post_map: &serde_json::Map<String, serde_json::Value>,
    block_number: u64,
    stats: &mut DiffApplyStats,
) -> Result<(), String> {
    for (addr_str, acc_val) in post_map {
        let addr = addr_str
            .parse::<Address>()
            .map_err(|e| format!("invalid address {}: {}", addr_str, e))?;

        if acc_val.is_null() {
            // Selfdestructed / deleted account
            cache.accounts.write().remove(&addr);
            cache.account_blocks.write().remove(&addr);
            continue;
        }

        let acc_obj = match acc_val.as_object() {
            Some(o) => o,
            None => continue,
        };

        let mut existing_info = cache
            .accounts
            .read()
            .get(&addr)
            .cloned()
            .unwrap_or_default();

        if let Some(bal_v) = acc_obj.get("balance") {
            if let Some(b) = parse_u256_hex_or_dec(bal_v) {
                existing_info.balance = b;
            }
        }

        if let Some(nonce_v) = acc_obj.get("nonce") {
            if let Some(n) = parse_u64_hex_or_dec(nonce_v) {
                existing_info.nonce = n;
            }
        }

        if let Some(code_v) = acc_obj.get("code").and_then(|v| v.as_str()) {
            let stripped = code_v.trim_start_matches("0x").trim_start_matches("0X");
            if !stripped.is_empty() {
                if let Ok(code_bytes) = alloy_primitives::hex::decode(stripped) {
                    let bytecode = Bytecode::new_raw(code_bytes.into());
                    existing_info.code_hash = bytecode.hash_slow();
                    existing_info.code = Some(bytecode);
                    stats.contracts_created += 1;
                }
            }
        }

        if let Some(storage_obj) = acc_obj.get("storage").and_then(|v| v.as_object()) {
            for (slot_str, slot_v) in storage_obj {
                let slot = match parse_u256_hex_or_dec(&serde_json::Value::String(slot_str.clone())) {
                    Some(s) => s,
                    None => continue,
                };
                let val = parse_u256_hex_or_dec(slot_v).unwrap_or(U256::ZERO);
                if val.is_zero() {
                    cache.insert_storage(addr, slot, U256::ZERO, block_number);
                    stats.storage_slots_deleted += 1;
                } else {
                    cache.insert_storage(addr, slot, val, block_number);
                    stats.storage_slots_updated += 1;
                }
            }
        }

        cache.insert_account(addr, existing_info, block_number);
        stats.accounts_updated += 1;
    }
    Ok(())
}

/// Apply a Geth prestateTracer diffMode JSON diff to CacheDB.
/// Supports both block-level diff ({ "post": ... }) and array of tx diffs ([ { "result": { "post": ... } } ]).
pub fn apply_prestate_diff(
    cache: &PersistentStateCache,
    val: &serde_json::Value,
    block_number: u64,
) -> Result<DiffApplyStats, String> {
    let mut stats = DiffApplyStats::default();

    if let Some(arr) = val.as_array() {
        for item in arr {
            let post = item
                .get("result")
                .and_then(|r| r.get("post"))
                .or_else(|| item.get("post"));
            if let Some(p) = post.and_then(|p| p.as_object()) {
                apply_post_map(cache, p, block_number, &mut stats)?;
            }
        }
    } else if let Some(obj) = val.as_object() {
        if let Some(post) = obj
            .get("post")
            .or_else(|| obj.get("result").and_then(|r| r.get("post")))
        {
            if let Some(p) = post.as_object() {
                apply_post_map(cache, p, block_number, &mut stats)?;
            }
        } else if let Some(blk_val) = obj
            .get(&block_number.to_string())
            .or_else(|| obj.get(&format!("{:#x}", block_number)))
        {
            return apply_prestate_diff(cache, blk_val, block_number);
        } else {
            // The object itself might be the post map
            apply_post_map(cache, obj, block_number, &mut stats)?;
        }
    }

    Ok(stats)
}

pub type TouchedBlockState = (HashSet<Address>, HashSet<(Address, U256)>);

#[derive(Default)]
pub struct RecentTouchedHistory {
    history: parking_lot::Mutex<std::collections::VecDeque<TouchedBlockState>>,
}

impl RecentTouchedHistory {
    pub fn new() -> Self {
        Self::default()
    }

    pub fn record_block_touched(
        &self,
        accounts: HashSet<Address>,
        slots: HashSet<(Address, U256)>,
        max_blocks: usize,
    ) {
        let mut h = self.history.lock();
        h.push_back((accounts, slots));
        while h.len() > max_blocks {
            h.pop_front();
        }
    }

    pub fn get_combined_touched(&self) -> (HashSet<Address>, HashSet<(Address, U256)>) {
        let h = self.history.lock();
        let mut all_accs = HashSet::new();
        let mut all_slots = HashSet::new();
        for (accs, slots) in h.iter() {
            all_accs.extend(accs.iter().copied());
            all_slots.extend(slots.iter().copied());
        }
        (all_accs, all_slots)
    }
}

/// Prefetch accounts and storage slots touched by the previous K blocks that are missing or stale in cache.
pub fn prefetch_touched_state(
    cache: &PersistentStateCache,
    rpc: &NodeRpcClient,
    history: &RecentTouchedHistory,
    parent_block: u64,
) -> (usize, usize) {
    let (accs, slots) = history.get_combined_touched();
    let missing_accs: Vec<Address> = {
        let blks = cache.account_blocks.read();
        accs.into_iter()
            .filter(|a| blks.get(a).copied().unwrap_or(0) < parent_block)
            .collect()
    };
    let missing_slots: Vec<(Address, U256)> = {
        let storage = cache.storage.read();
        slots
            .into_iter()
            .filter(|k| {
                storage
                    .get(k)
                    .map(|c| c.block_number)
                    .unwrap_or(0)
                    < parent_block
            })
            .collect()
    };

    if missing_accs.is_empty() && missing_slots.is_empty() {
        return (0, 0);
    }

    rpc.warm_accounts_and_slots(cache, &missing_accs, &missing_slots, parent_block)
        .unwrap_or((0, 0))
}

#[cfg(test)]
mod tests {

    use super::*;
    use alloy_primitives::address;
    use serde_json::json;

    #[test]
    fn test_diff_application_creates_contract_and_updates_storage() {
        let cache = PersistentStateCache::new();
        let target_addr = address!("1111111111111111111111111111111111111111");
        let slot1 = U256::from(1);
        let slot2 = U256::from(2);

        // Pre-populate slot2 with a non-zero value at block 90
        cache.insert_storage(target_addr, slot2, U256::from(999), 90);

        let diff_json = json!({
            "post": {
                format!("{:#x}", target_addr): {
                    "balance": "0xde0b6b3a7640000",
                    "nonce": "0x5",
                    "code": "0x6001600201",
                    "storage": {
                        format!("{:#x}", slot1): "0x2a",
                        format!("{:#x}", slot2): "0x0" // deleted -> zero
                    }
                }
            }
        });

        let stats = apply_prestate_diff(&cache, &diff_json, 100).expect("apply diff should succeed");

        assert_eq!(stats.accounts_updated, 1);
        assert_eq!(stats.contracts_created, 1);
        assert_eq!(stats.storage_slots_updated, 1);
        assert_eq!(stats.storage_slots_deleted, 1);

        // Verify account updates in cache
        let acc = cache.accounts.read().get(&target_addr).cloned().expect("account must exist");
        assert_eq!(acc.nonce, 5);
        assert_eq!(acc.balance, U256::from(1_000_000_000_000_000_000u128));
        assert!(acc.code.is_some());

        // Verify storage updates in cache
        let s1 = cache.storage.read().get(&(target_addr, slot1)).copied().expect("slot1 must exist");
        assert_eq!(s1.value, U256::from(42));
        assert_eq!(s1.block_number, 100);

        let s2 = cache.storage.read().get(&(target_addr, slot2)).copied().expect("slot2 must exist");
        assert_eq!(s2.value, U256::ZERO, "Deleted storage slot must be zero");
        assert_eq!(s2.block_number, 100);

        // Verify that backend reading at parent_block = 100 does not flag staleness
        let backend = BlockStateBackend::new(Arc::new(cache), None, 100);
        let v1 = backend.storage_ref(target_addr, slot1).unwrap();
        assert_eq!(v1, U256::from(42));
        assert!(!backend.take_stale_flag(), "Slot at block 100 should not be stale for parent_block 100");
    }

    #[test]
    fn test_staleness_detection_when_slot_older_than_parent() {
        let cache = Arc::new(PersistentStateCache::new());
        let addr = address!("2222222222222222222222222222222222222222");
        let slot = U256::from(8);

        // Cached at block 95
        cache.insert_storage(addr, slot, U256::from(500), 95);

        // Backend simulating at parent_block 100
        let backend = BlockStateBackend::new(cache.clone(), None, 100);
        let v = backend.storage_ref(addr, slot).unwrap();
        assert_eq!(v, U256::from(500));
        assert!(backend.take_stale_flag(), "Slot fetched at block 95 should be flagged stale for parent_block 100");
        assert_eq!(cache.stale_cache_incidents(), 1);
    }
}
