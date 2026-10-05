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

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct TxSimReport {
    pub tx_hash: [u8; 32],
    pub tx_index: usize,
    pub caller: [u8; 20],
    pub to: Option<[u8; 20]>,
    pub success: bool,
    pub reverted: bool,
    pub halted: bool,
    pub gas_used: u64,
    pub sim_latency_ns: u64,
    pub rpc_misses: u64,
    pub is_warm: bool,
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
    pub tx_reports: Vec<TxSimReport>,
    pub rpc_misses: u64,
    pub touched_slots_invalidated: usize,
}

pub struct SimulationConfig<'a> {
    pub sequence_number: u64,
    pub l1_block_number: u64,
    pub timestamp: u64,
    pub basefee: u64,
    pub t_feed_recv_ns: u64,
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

    let backend = BlockStateBackend::new(cache.clone(), rpc, parent_block);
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

        let tx_env = tx.to_revm_tx_env();

        let inspector =
            ArbPrecompileInspector::new(cfg.sequence_number, cfg.chain_id, cfg.basefee);

        let mut ctx = Context::mainnet();
        ctx.cfg.spec = SpecId::CANCUN;
        ctx.cfg.chain_id = cfg.chain_id;
        ctx.cfg.disable_nonce_check = true;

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

        let mut success = false;
        let mut reverted = false;
        let mut halted = false;
        let mut gas_used = 0;
        let mut predicted_watchlist_logs = Vec::new();

        match exec_res {
            Ok(res) => {
                gas_used = res.tx_gas_used();
                match res {
                    revm::context::result::ExecutionResult::Success { logs, .. } => {
                        success = true;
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
                    revm::context::result::ExecutionResult::Revert { .. } => {
                        reverted = true;
                    }
                    revm::context::result::ExecutionResult::Halt { .. } => {
                        halted = true;
                    }
                }
            }
            Err(_) => {
                reverted = true;
            }
        }

        tx_reports.push(TxSimReport {
            tx_hash: tx.tx_hash.0,
            tx_index: tx_idx,
            caller: tx.caller.0 .0,
            to: tx.to.map(|a| a.0 .0),
            success,
            reverted,
            halted,
            gas_used,
            sim_latency_ns,
            rpc_misses: rpc_misses_tx,
            is_warm,
            has_unsupported_precompile: has_unsupported,
            unsupported_precompiles: unsupported_calls,
            predicted_watchlist_logs,
        });
    }

    // Invalidate touched storage slots in persistent cache
    let mut touched_slots = HashSet::new();
    for (addr, acc) in &cache_db.cache.accounts {
        if acc.account_state != AccountState::None {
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
        tx_reports,
        rpc_misses: total_rpc_misses,
        touched_slots_invalidated: invalidated_count,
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
        };

        let cfg = SimulationConfig {
            sequence_number: 1000,
            l1_block_number: 26000000,
            timestamp: 1700000000,
            basefee: 100_000_000,
            t_feed_recv_ns: 1_000_000_000,
            watchlist: &watchlist,
            v4_pool_manager: None,
            chain_id: 4663,
        };

        let report = simulate_block(cfg, &[tx], cache, None);

        assert_eq!(report.tx_reports.len(), 1);
        let tx_rep = &report.tx_reports[0];
        assert!(tx_rep.success, "Simulation should succeed");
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
}
