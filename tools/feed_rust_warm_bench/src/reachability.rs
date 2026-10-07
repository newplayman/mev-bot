use crate::inspector::ReachabilityInspector;
use crate::sample::ExtractedSample;
use crate::strict_db::{
    parse_u64_from_hex_or_dec, StrictMissingRead, StrictPrestateDb,
};
use alloy_primitives::{Address, U256};
use revm::{
    context::{BlockEnv, Context},
    database::CacheDB,
    handler::{MainBuilder, MainContext},
    inspector::InspectCommitEvm,
    primitives::hardfork::SpecId,
};
use serde::{Deserialize, Serialize};

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ReachabilityResult {
    pub sample_hash: String,
    pub selector: String,
    pub category: String,
    pub mode: String,
    pub success: bool,
    pub step_count: usize,
    pub sload_count: usize,
    pub sstore_count: usize,
    pub subcalls_count: usize,
    pub arb_precompiles_hit: Vec<String>,
    pub first_missing_read: Option<StrictMissingRead>,
    pub evm_result_status: Option<String>,
    pub evm_gas_used: u64,
    pub error_detail: Option<String>,
    pub calltracer_matched: bool,
}

pub fn evaluate_sample_mode(
    sample: &ExtractedSample,
    diagnostic_fee_bypass: bool,
) -> ReachabilityResult {
    let mode_str = if diagnostic_fee_bypass {
        "diagnostic_fee_bypass"
    } else {
        "diagnostic_assumed_context_checks_enabled"
    };

    let strict_db = match StrictPrestateDb::from_raw_prestate(&sample.raw_prestate) {
        Ok(db) => db,
        Err(e) => {
            return ReachabilityResult {
                sample_hash: sample.tx_hash.clone(),
                selector: sample.selector.clone(),
                category: sample.category.as_str().to_string(),
                mode: mode_str.to_string(),
                success: false,
                step_count: 0,
                sload_count: 0,
                sstore_count: 0,
                subcalls_count: 0,
                arb_precompiles_hit: Vec::new(),
                first_missing_read: None,
                evm_result_status: None,
                evm_gas_used: 0,
                error_detail: Some(format!("Prestate init error: {e}")),
                calltracer_matched: false,
            };
        }
    };

    let mut cache_db = CacheDB::new(strict_db);

    let parent_block_num =
        parse_u64_from_hex_or_dec(&sample.parent_block_hex).unwrap_or(262_000_000);
    let block_env = BlockEnv {
        number: U256::from(parent_block_num),
        beneficiary: Address::ZERO,
        timestamp: U256::from(1728340000),
        gas_limit: 32_000_000,
        basefee: 100_000_000, // 0.1 gwei basefee
        difficulty: U256::from(1),
        prevrandao: None,
        ..Default::default()
    };

    let tx_env = sample.to_tx_env();

    let mut ctx = Context::mainnet();
    ctx.cfg.spec = SpecId::OSAKA;
    ctx.cfg.chain_id = 42161; // Arbitrum One
    ctx.cfg.tx_gas_limit_cap = Some(u64::MAX);

    if diagnostic_fee_bypass {
        ctx.cfg.disable_nonce_check = true;
        ctx.cfg.disable_balance_check = true;
        ctx.cfg.disable_base_fee = true;
        ctx.cfg.disable_block_gas_limit = true;
        ctx.cfg.disable_priority_fee_check = true;
        ctx.cfg.disable_fee_charge = true;
    } else {
        ctx.cfg.disable_nonce_check = false;
        ctx.cfg.disable_balance_check = false;
        ctx.cfg.disable_base_fee = false;
        ctx.cfg.disable_block_gas_limit = false;
        ctx.cfg.disable_priority_fee_check = false;
        ctx.cfg.disable_fee_charge = false;
    }

    let inspector = ReachabilityInspector::new();

    let (exec_res, inspector_out) = {
        let mut evm = ctx
            .with_block(block_env)
            .with_db(&mut cache_db)
            .build_mainnet_with_inspector(inspector);
        let res: Result<revm::context::result::ExecutionResult, _> =
            evm.inspect_tx_commit(tx_env);
        (res, evm.inspector)
    };

    let first_miss = cache_db.db.get_first_missing();

    let (success, evm_status_str, evm_gas_used, error_detail) = match exec_res {
        Ok(revm_res) => {
            let gas = revm_res.tx_gas_used();
            match revm_res {
                revm::context::result::ExecutionResult::Success { .. } => {
                    (true, Some("Success".to_string()), gas, None)
                }
                revm::context::result::ExecutionResult::Revert { output, .. } => {
                    let err = format!("Revert output: 0x{}", alloy_primitives::hex::encode(&output));
                    (false, Some("Revert".to_string()), gas, Some(err))
                }
                revm::context::result::ExecutionResult::Halt { reason, .. } => {
                    let err = format!("Halt reason: {reason:?}");
                    (false, Some(format!("Halt({reason:?})")), gas, Some(err))
                }
            }
        }
        Err(e) => {
            (
                false,
                Some("ExecutionError".to_string()),
                0,
                Some(format!("EVM Execution Error: {e:?}")),
            )
        }
    };

    // Parent: gas proximity is not an exact standard-event oracle; no qualified benchmark.
    let calltracer_matched = false;

    ReachabilityResult {
        sample_hash: sample.tx_hash.clone(),
        selector: sample.selector.clone(),
        category: sample.category.as_str().to_string(),
        mode: mode_str.to_string(),
        success,
        step_count: inspector_out.step_count,
        sload_count: inspector_out.sload_count,
        sstore_count: inspector_out.sstore_count,
        subcalls_count: inspector_out.subcalls.len(),
        arb_precompiles_hit: inspector_out.arb_precompiles_hit,
        first_missing_read: first_miss,
        evm_result_status: evm_status_str,
        evm_gas_used,
        error_detail,
        calltracer_matched,
    }
}
