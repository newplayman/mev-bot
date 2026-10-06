use crate::cache::{BlockStateBackend, PersistentStateCache};
use crate::decoder::DecodedTx;
use crate::precompile::ArbPrecompileInspector;
use crate::rpc::NodeRpcClient;
use alloy_primitives::{b256, Address, B256, U256};
use revm::{
    context::{BlockEnv, Context},
    database::{AccountState, CacheDB},
    handler::{MainBuilder, MainContext},
    inspector::InspectCommitEvm,
    primitives::hardfork::SpecId,
};
use serde::{Deserialize, Serialize};
use std::collections::HashSet;
use std::sync::Arc;
use std::time::Instant;

pub const TOPIC_V2_SYNC: B256 =
    b256!("1c411e9a96e071241c2f21f7726b17ae89e3cab4c78be50e062b03a9fffbbad1");
pub const TOPIC_V2_SWAP: B256 =
    b256!("d78ad95fa46c994b6551d0da85fc275fe613ce37657fb8d5e3d130840159d822");
pub const TOPIC_V3_SWAP: B256 =
    b256!("c42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67");
pub const TOPIC_V3_SWAP_VARIANT: B256 =
    b256!("19b47279256b2a23a1665c810c8d55a1758940ee09377d4f8d26497a3577dc83");
pub const TOPIC_V4_SWAP: B256 =
    b256!("40e9cecb9f5f1f1c5b9c97dec2917b7ee92e57ba5563708daca94dd84ad7112f");

pub const COMPILED_TOPICS: [B256; 5] = [
    TOPIC_V2_SYNC,
    TOPIC_V2_SWAP,
    TOPIC_V3_SWAP,
    TOPIC_V3_SWAP_VARIANT,
    TOPIC_V4_SWAP,
];

#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct PredictedLog {
    pub tx_hash: [u8; 32],
    pub log_index: usize,
    pub address: [u8; 20],
    pub topic0: [u8; 32],
    pub topics: Vec<[u8; 32]>,
    pub data: Vec<u8>,
    pub sim_log_ready_ns: u64,
}

#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(tag = "type")]
pub enum TxSimOutcome {
    Success,
    Revert {
        reason: String,
    },
    Halt {
        reason: String,
        is_out_of_gas: bool,
    },
    FailedToExecute {
        error: String,
    },
}

pub fn decode_revert_output(output: &[u8]) -> String {
    if output.is_empty() {
        return "empty".to_string();
    }
    if output.len() >= 4 {
        let sel = &output[..4];
        // 0x08c379a0: Error(string)
        if sel == [0x08, 0xc3, 0x79, 0xa0] && output.len() >= 68 {
            let len_bytes = &output[36..68];
            let len = U256::from_be_slice(len_bytes).to::<usize>();
            let start = 68;
            let end = (start + len).min(output.len());
            if let Ok(s) = std::str::from_utf8(&output[start..end]) {
                return format!("Error(\"{}\")", s.trim_matches(char::from(0)));
            }
        }
        // 0x4e487b71: Panic(uint256)
        if sel == [0x4e, 0x48, 0x7b, 0x71] && output.len() >= 36 {
            let code = U256::from_be_slice(&output[4..36]);
            return format!("Panic({:#x})", code);
        }
        return format!("custom_0x{}", alloy_primitives::hex::encode(sel));
    }
    format!("raw_0x{}", alloy_primitives::hex::encode(output))
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct TxSimReport {
    pub tx_hash: [u8; 32],
    pub tx_index: usize,
    pub caller: [u8; 20],
    pub to: Option<[u8; 20]>,
    pub outcome: TxSimOutcome,
    pub success: bool,
    pub reverted: bool,
    pub halted: bool,
    pub is_out_of_gas: bool,
    pub gas_used: u64,
    pub sim_latency_ns: u64,
    pub rpc_misses: u64,
    pub is_warm: bool,
    pub read_stale_slot: bool,
    pub has_unsupported_precompile: bool,
    pub unsupported_precompiles: Vec<([u8; 20], [u8; 4])>,
    pub predicted_watchlist_logs: Vec<PredictedLog>,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct BlockSimReport {
    pub sequence_number: u64,
    pub l1_block_number: u64,
    pub timestamp: u64,
    pub t_feed_recv_ns: u64,
    pub t_sim_done_ns: u64,
    pub total_sim_latency_ns: u64,
    #[serde(default)]
    pub parent_ready_lag_ns: Option<i64>,
    pub tx_reports: Vec<TxSimReport>,
    pub rpc_misses: u64,
    pub touched_slots_invalidated: usize,
    #[serde(default)]
    pub touched_accounts: Vec<Address>,
    #[serde(default)]
    pub touched_slots: Vec<(Address, U256)>,
}

pub struct SimulationConfig<'a> {
    pub sequence_number: u64,
    pub l1_block_number: u64,
    pub timestamp: u64,
    pub basefee: u64,
    pub t_feed_recv_ns: u64,
    pub parent_ready_lag_ns: Option<i64>,
    pub watchlist: &'a HashSet<Address>,
    pub v4_pool_manager: Option<Address>,
    pub chain_id: u64,
}

pub fn simulate_block(
    cfg: SimulationConfig,
    txs: &[DecodedTx],
    cache: Arc<PersistentStateCache>,
    rpc: Option<NodeRpcClient>,
) -> BlockSimReport {
    let block_sim_start = Instant::now();
    let parent_block = if cfg.sequence_number > 0 {
        cfg.sequence_number - 1
    } else {
        0
    };

    let backend = BlockStateBackend::new(cache.clone(), rpc.clone(), parent_block);
    let mut cache_db = CacheDB::new(backend);

    // Arbitrum EVM NUMBER opcode returns the L1 block number estimate!
    let block_env = BlockEnv {
        number: U256::from(cfg.l1_block_number),
        timestamp: U256::from(cfg.timestamp),
        basefee: cfg.basefee,
        gas_limit: 32_000_000,
        beneficiary: Address::ZERO,
        ..Default::default()
    };

    let mut tx_reports = Vec::with_capacity(txs.len());

    for (tx_idx, tx) in txs.iter().enumerate() {
        let t_sim_start = Instant::now();
        let misses_before = cache_db.db.block_misses();

        // 1. Tx-level cold-read batching:
        // Prefetch caller, to, and access_list in a single batched JSON-RPC request if missing
        if let Some(ref rpc_client) = rpc {
            let mut need_accounts = Vec::new();
            let mut need_slots = Vec::new();

            {
                let accs = cache.accounts.read();
                if !accs.contains_key(&tx.caller) {
                    need_accounts.push(tx.caller);
                }
                if let Some(to_addr) = tx.to {
                    if !accs.contains_key(&to_addr) {
                        need_accounts.push(to_addr);
                    }
                }
            }

            {
                let storage = cache.storage.read();
                for item in &tx.access_list.0 {
                    for &slot_b256 in &item.storage_keys {
                        let slot_u256 = U256::from_be_bytes(slot_b256.0);
                        let key = (item.address, slot_u256);
                        if !storage.contains_key(&key) {
                            need_slots.push(key);
                        }
                    }
                }
            }

            if !need_accounts.is_empty() || !need_slots.is_empty() {
                let _ = rpc_client.warm_accounts_and_slots(
                    &cache,
                    &need_accounts,
                    &need_slots,
                    parent_block,
                );
            }
        }

        // 2. Prediction design choice for OutOfFunds handling:
        // Arbitrum sequencer feed transactions may transfer ETH (tx.value > 0).
        // In shadow prediction without an archive state of all wallet balances,
        // caller balance < tx.value causes EVM's top-level call transfer to fail with HaltReason::OutOfFunds.
        // Because prediction focuses on DEX pool swaps and contract state transitions,
        // we ensure caller has at least tx.value to prevent artificial Halt(OutOfFunds).
        if tx.value > U256::ZERO {
            use revm::database_interface::Database;
            let mut info = cache_db
                .basic(tx.caller)
                .ok()
                .flatten()
                .unwrap_or_default();
            if info.balance < tx.value {
                info.balance = tx.value;
                cache_db.insert_account_info(tx.caller, info);
            }
        }

        let tx_env = tx.to_revm_tx_env();

        let inspector =
            ArbPrecompileInspector::new(cfg.sequence_number, cfg.chain_id, cfg.basefee);

        let mut ctx = Context::mainnet();
        // Matching Nitro ArbOS spec (OSAKA-equivalent incl. EIP-7702 set-code txs and CLZ opcode)
        ctx.cfg.spec = SpecId::OSAKA;
        ctx.cfg.chain_id = cfg.chain_id;
        ctx.cfg.tx_gas_limit_cap = Some(u64::MAX);
        ctx.cfg.disable_nonce_check = true;
        ctx.cfg.disable_balance_check = true;
        ctx.cfg.disable_base_fee = true;
        ctx.cfg.disable_block_gas_limit = true;
        ctx.cfg.disable_priority_fee_check = true;
        ctx.cfg.disable_fee_charge = true;

        let (exec_res, has_unsupported, unsupported_calls) = {
            let mut evm = ctx
                .with_block(block_env.clone())
                .with_db(&mut cache_db)
                .build_mainnet_with_inspector(inspector);

            let res: Result<revm::context::result::ExecutionResult, _> =
                evm.inspect_tx_commit(tx_env);
            let has_unsupported = evm.inspector.has_unsupported_precompile;
            let calls: Vec<([u8; 20], [u8; 4])> = evm
                .inspector
                .unsupported_calls
                .iter()
                .map(|(a, s)| (a.0 .0, *s))
                .collect();
            (res, has_unsupported, calls)
        };

        let t_sim_done = Instant::now();

        let sim_latency_ns = t_sim_done.duration_since(t_sim_start).as_nanos() as u64;
        let sim_log_ready_ns = cfg.t_feed_recv_ns + sim_latency_ns;

        let misses_after = cache_db.db.block_misses();
        let rpc_misses_tx = misses_after.saturating_sub(misses_before);
        let is_warm = rpc_misses_tx == 0;
        let read_stale_slot = cache_db.db.take_stale_flag();

        let mut success = false;
        let mut reverted = false;
        let mut halted = false;
        let mut is_out_of_gas = false;
        let mut gas_used = 0;
        let outcome;
        let mut predicted_watchlist_logs = Vec::new();

        match exec_res {
            Ok(res) => {
                gas_used = res.tx_gas_used();
                match res {
                    revm::context::result::ExecutionResult::Success { logs, .. } => {
                        success = true;
                        outcome = TxSimOutcome::Success;
                        for (l_idx, log) in logs.into_iter().enumerate() {
                            let addr = log.address;
                            let is_watchlist = cfg.watchlist.contains(&addr)
                                || (cfg.v4_pool_manager == Some(addr));

                            if is_watchlist {
                                if let Some(&topic0) = log.topics().first() {
                                    if COMPILED_TOPICS.contains(&topic0) {
                                        let topics_vec: Vec<[u8; 32]> =
                                            log.topics().iter().map(|t| t.0).collect();

                                        predicted_watchlist_logs.push(PredictedLog {
                                            tx_hash: tx.tx_hash.0,
                                            log_index: l_idx,
                                            address: addr.0 .0,
                                            topic0: topic0.0,
                                            topics: topics_vec,
                                            data: log.data.data.to_vec(),
                                            sim_log_ready_ns,
                                        });
                                    }
                                }
                            }
                        }
                    }
                    revm::context::result::ExecutionResult::Revert { output, .. } => {
                        reverted = true;
                        let reason = decode_revert_output(&output);
                        outcome = TxSimOutcome::Revert { reason };
                    }
                    revm::context::result::ExecutionResult::Halt { reason, .. } => {
                        halted = true;
                        is_out_of_gas = matches!(reason, revm::context::result::HaltReason::OutOfGas(_));
                        let r_str = format!("{:?}", reason);
                        outcome = TxSimOutcome::Halt {
                            reason: r_str,
                            is_out_of_gas,
                        };
                    }
                }
            }
            Err(e) => {
                reverted = true;
                outcome = TxSimOutcome::FailedToExecute {
                    error: format!("{:?}", e),
                };
            }
        }

        tx_reports.push(TxSimReport {
            tx_hash: tx.tx_hash.0,
            tx_index: tx_idx,
            caller: tx.caller.0 .0,
            to: tx.to.map(|a| a.0 .0),
            outcome,
            success,
            reverted,
            halted,
            is_out_of_gas,
            gas_used,
            sim_latency_ns,
            rpc_misses: rpc_misses_tx,
            is_warm,
            read_stale_slot,
            has_unsupported_precompile: has_unsupported,
            unsupported_precompiles: unsupported_calls,
            predicted_watchlist_logs,
        });
    }

    // Invalidate touched storage slots in persistent cache and track touched keys
    let mut touched_slots = HashSet::new();
    let mut touched_accounts = HashSet::new();
    for (addr, acc) in &cache_db.cache.accounts {
        if acc.account_state != AccountState::None {
            touched_accounts.insert(*addr);
            for slot in acc.storage.keys() {
                touched_slots.insert((*addr, *slot));
            }
        }
    }
    let invalidated_count = touched_slots.len();
    cache.invalidate_touched_slots(&touched_slots);

    let total_sim_latency_ns = block_sim_start.elapsed().as_nanos() as u64;
    let t_sim_done_ns = cfg.t_feed_recv_ns + total_sim_latency_ns;
    let total_rpc_misses = cache_db.db.block_misses();

    BlockSimReport {
        sequence_number: cfg.sequence_number,
        l1_block_number: cfg.l1_block_number,
        timestamp: cfg.timestamp,
        t_feed_recv_ns: cfg.t_feed_recv_ns,
        t_sim_done_ns,
        total_sim_latency_ns,
        parent_ready_lag_ns: cfg.parent_ready_lag_ns,
        tx_reports,
        rpc_misses: total_rpc_misses,
        touched_slots_invalidated: invalidated_count,
        touched_accounts: touched_accounts.into_iter().collect(),
        touched_slots: touched_slots.into_iter().collect(),
    }
}


#[cfg(test)]
mod tests {
    use super::*;
    use alloy_primitives::{address, b256, Bytes};
    use revm::state::{AccountInfo, Bytecode};

    #[test]
    fn test_synthetic_v2_swap_execution() {
        let pair_address = address!("2222222222222222222222222222222222222222");
        let caller_address = address!("1111111111111111111111111111111111111111");

        // Construct tiny EVM bytecode for synthetic V2 pair contract:
        // 1. Stores reserve0 = 1000, reserve1 = 2000 in memory 0x00..0x40
        // 2. Emits LOG1(offset=0, size=64, topic0=TOPIC_V2_SYNC)
        // 3. Stores amount0In = 10, amount1In = 0, amount0Out = 0, amount1Out = 20 in memory 0x00..0x80
        // 4. Emits LOG3(offset=0, size=128, topic0=TOPIC_V2_SWAP, topic1=caller, topic2=caller)
        // 5. STOP
        let mut code = Vec::new();

        // PUSH32 1000
        code.push(0x7f);
        let mut r0 = [0u8; 32];
        r0[30] = 0x03;
        r0[31] = 0xe8;
        code.extend_from_slice(&r0);
        // PUSH1 0x00
        code.extend_from_slice(&[0x60, 0x00]);
        // MSTORE
        code.push(0x52);

        // PUSH32 2000
        code.push(0x7f);
        let mut r1 = [0u8; 32];
        r1[30] = 0x07;
        r1[31] = 0xd0;
        code.extend_from_slice(&r1);
        // PUSH1 0x20
        code.extend_from_slice(&[0x60, 0x20]);
        // MSTORE
        code.push(0x52);

        // PUSH32 TOPIC_V2_SYNC
        code.push(0x7f);
        code.extend_from_slice(TOPIC_V2_SYNC.as_slice());
        // PUSH1 0x40 (size 64)
        code.extend_from_slice(&[0x60, 0x40]);
        // PUSH1 0x00 (offset 0)
        code.extend_from_slice(&[0x60, 0x00]);
        // LOG1
        code.push(0xa1);

        // PUSH32 amount1Out = 20
        code.push(0x7f);
        let mut a1 = [0u8; 32];
        a1[31] = 20;
        code.extend_from_slice(&a1);
        // PUSH1 0x60
        code.extend_from_slice(&[0x60, 0x60]);
        // MSTORE
        code.push(0x52);

        // PUSH32 caller (topic2)
        code.push(0x7f);
        let mut c_addr_32 = [0u8; 32];
        c_addr_32[12..32].copy_from_slice(caller_address.as_slice());
        code.extend_from_slice(&c_addr_32);

        // PUSH32 caller (topic1)
        code.push(0x7f);
        code.extend_from_slice(&c_addr_32);

        // PUSH32 TOPIC_V2_SWAP
        code.push(0x7f);
        code.extend_from_slice(TOPIC_V2_SWAP.as_slice());

        // PUSH1 0x80 (size 128)
        code.extend_from_slice(&[0x60, 0x80]);
        // PUSH1 0x00 (offset 0)
        code.extend_from_slice(&[0x60, 0x00]);
        // LOG3
        code.push(0xa3);

        // STOP
        code.push(0x00);

        let bytecode = Bytecode::new_raw(Bytes::from(code));

        let cache = Arc::new(PersistentStateCache::new());
        // Insert pair contract into cache
        cache.insert_account(
            pair_address,
            AccountInfo {
                balance: U256::ZERO,
                nonce: 1,
                code_hash: bytecode.hash_slow(),
                code: Some(bytecode),
                account_id: None,
            },
            1000,
        );
        // Insert caller account with some ETH
        cache.insert_account(
            caller_address,
            AccountInfo {
                balance: U256::from(10_000_000_000_000_000_000u128),
                nonce: 0,
                code_hash: B256::ZERO,
                code: None,
                account_id: None,
            },
            1000,
        );

        let mut watchlist = HashSet::new();
        watchlist.insert(pair_address);

        let tx = DecodedTx {
            tx_hash: b256!("aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"),
            tx_type: 2,
            caller: caller_address,
            to: Some(pair_address),
            value: U256::ZERO,
            gas_limit: 200_000,
            gas_price: 1_000_000_000,
            nonce: 0,
            input: Bytes::new(),
            chain_id: Some(4663),
            access_list: Default::default(),
            authorization_list: Vec::new(),
        };

        let cfg = SimulationConfig {
            sequence_number: 1000,
            l1_block_number: 26000000,
            timestamp: 1700000000,
            basefee: 100_000_000,
            t_feed_recv_ns: 1_000_000_000,
            parent_ready_lag_ns: None,
            watchlist: &watchlist,
            v4_pool_manager: None,
            chain_id: 4663,
        };


        let report = simulate_block(cfg, &[tx], cache, None);

        assert_eq!(report.tx_reports.len(), 1);
        let tx_rep = &report.tx_reports[0];
        assert!(tx_rep.success, "Simulation should succeed");
        assert_eq!(tx_rep.outcome, TxSimOutcome::Success);
        assert!(!tx_rep.read_stale_slot);
        assert_eq!(
            tx_rep.predicted_watchlist_logs.len(),
            2,
            "Should emit both Sync and Swap logs"
        );

        let sync_log = &tx_rep.predicted_watchlist_logs[0];
        assert_eq!(sync_log.address, pair_address.0 .0);
        assert_eq!(sync_log.topic0, TOPIC_V2_SYNC.0);
        assert_eq!(sync_log.data.len(), 64);

        let swap_log = &tx_rep.predicted_watchlist_logs[1];
        assert_eq!(swap_log.address, pair_address.0 .0);
        assert_eq!(swap_log.topic0, TOPIC_V2_SWAP.0);
        assert_eq!(swap_log.topics.len(), 3);
        assert_eq!(swap_log.data.len(), 128);
    }

    #[test]
    fn test_decode_revert_strings_and_selectors() {
        // Empty
        assert_eq!(decode_revert_output(&[]), "empty");

        // Custom selector 0x12345678
        assert_eq!(decode_revert_output(&[0x12, 0x34, 0x56, 0x78]), "custom_0x12345678");

        // Error("INSUFFICIENT_OUTPUT_AMOUNT")
        // 08c379a0 + offset(32) + len(26) + "INSUFFICIENT_OUTPUT_AMOUNT"
        let mut err_data = Vec::new();
        err_data.extend_from_slice(&[0x08, 0xc3, 0x79, 0xa0]);
        let mut offset = [0u8; 32];
        offset[31] = 0x20;
        err_data.extend_from_slice(&offset);
        let msg = b"INSUFFICIENT_OUTPUT_AMOUNT";
        let mut len = [0u8; 32];
        len[31] = msg.len() as u8;
        err_data.extend_from_slice(&len);
        err_data.extend_from_slice(msg);
        while err_data.len() % 32 != 4 {
            err_data.push(0);
        }
        let decoded = decode_revert_output(&err_data);
        assert_eq!(decoded, "Error(\"INSUFFICIENT_OUTPUT_AMOUNT\")");

        // Panic(0x11) - arithmetic overflow/underflow
        let mut panic_data = Vec::new();
        panic_data.extend_from_slice(&[0x4e, 0x48, 0x7b, 0x71]);
        let mut pcode = [0u8; 32];
        pcode[31] = 0x11;
        panic_data.extend_from_slice(&pcode);
        let decoded_panic = decode_revert_output(&panic_data);
        assert_eq!(decoded_panic, "Panic(0x11)");
    }
}
