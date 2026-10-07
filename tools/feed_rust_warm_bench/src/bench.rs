use crate::sample::ExtractedSample;
use crate::strict_db::{parse_u64_from_hex_or_dec, StrictPrestateDb};
use alloy_primitives::{Address, U256};
use revm::{
    context::{BlockEnv, Context},
    database::CacheDB,
    handler::{ExecuteCommitEvm, MainBuilder, MainContext},
    primitives::hardfork::SpecId,
};
use serde::{Deserialize, Serialize};
use std::time::Instant;

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct BenchmarkReport {
    pub qualified_sample_count: usize,
    pub benchmark_executed: bool,
    pub benchmark_result: Option<WarmBenchmarkSummary>,
    pub degenerate_reason: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct WarmBenchmarkSummary {
    pub sample_hash: String,
    pub category: String,
    pub iterations: usize,
    pub raw_timings_nanos: Vec<u64>,
    pub min_nanos: u64,
    pub max_nanos: u64,
    pub mean_nanos: f64,
    pub p50_nanos: u64,
    pub p90_nanos: u64,
    pub p99_nanos: u64,
    pub p50_micros: f64,
    pub p99_micros: f64,
}

pub fn run_warm_benchmarks(
    qualified_samples: &[ExtractedSample],
) -> BenchmarkReport {
    if qualified_samples.is_empty() {
        return BenchmarkReport {
            qualified_sample_count: 0,
            benchmark_executed: false,
            benchmark_result: None,
            degenerate_reason: Some(
                "DEGENERATE: qualified_sample_count=0; strict database zero-tolerance rejects incomplete prestate. benchmark=null."
                    .to_string(),
            ),
        };
    }

    let target_sample = &qualified_samples[0];
    let iterations = 50;
    let mut timings = Vec::with_capacity(iterations);

    let parent_block_num =
        parse_u64_from_hex_or_dec(&target_sample.parent_block_hex).unwrap_or(262_000_000);
    let block_env = BlockEnv {
        number: U256::from(parent_block_num),
        beneficiary: Address::ZERO,
        timestamp: U256::from(1728340000),
        gas_limit: 32_000_000,
        basefee: 100_000_000,
        difficulty: U256::from(1),
        prevrandao: None,
        ..Default::default()
    };

    let base_strict_db = StrictPrestateDb::from_raw_prestate(&target_sample.raw_prestate)
        .expect("Qualified sample must have valid prestate");

    // Warm-up runs to ensure CPU caches, branch predictors, and code caches are primed
    for _ in 0..5 {
        let mut db = CacheDB::new(base_strict_db.clone());
        let tx_env = target_sample.to_tx_env();
        let mut ctx = Context::mainnet();
        ctx.cfg.spec = SpecId::OSAKA;
        ctx.cfg.chain_id = 42161;
        let mut evm = ctx.with_block(block_env.clone()).with_db(&mut db).build_mainnet();
        let _res: Result<revm::context::result::ExecutionResult, _> = evm.transact_commit(tx_env);
    }

    // Benchmark loop: state reset is strictly OUTSIDE the timing block
    for _ in 0..iterations {
        let mut db = CacheDB::new(base_strict_db.clone());
        let tx_env = target_sample.to_tx_env();
        let mut ctx = Context::mainnet();
        ctx.cfg.spec = SpecId::OSAKA;
        ctx.cfg.chain_id = 42161;
        let mut evm = ctx.with_block(block_env.clone()).with_db(&mut db).build_mainnet();

        // Exact boundary of EVM execution and commit
        let start = Instant::now();
        let res: Result<revm::context::result::ExecutionResult, _> = evm.transact_commit(tx_env);
        let elapsed = start.elapsed();

        if let Ok(exec_res) = res {
            if exec_res.is_success() {
                timings.push(elapsed.as_nanos() as u64);
            }
        }
    }

    if timings.len() < 30 {
        return BenchmarkReport {
            qualified_sample_count: qualified_samples.len(),
            benchmark_executed: false,
            benchmark_result: None,
            degenerate_reason: Some(format!(
                "DEGENERATE: Valid timed iterations {} < 30 threshold.",
                timings.len()
            )),
        };
    }

    let mut sorted = timings.clone();
    sorted.sort_unstable();

    let min_nanos = sorted[0];
    let max_nanos = sorted[sorted.len() - 1];
    let sum: u64 = sorted.iter().sum();
    let mean_nanos = sum as f64 / sorted.len() as f64;

    let p50_idx = sorted.len() * 50 / 100;
    let p90_idx = sorted.len() * 90 / 100;
    let p99_idx = (sorted.len() * 99 / 100).min(sorted.len() - 1);

    let p50_nanos = sorted[p50_idx];
    let p90_nanos = sorted[p90_idx];
    let p99_nanos = sorted[p99_idx];

    BenchmarkReport {
        qualified_sample_count: qualified_samples.len(),
        benchmark_executed: true,
        benchmark_result: Some(WarmBenchmarkSummary {
            sample_hash: target_sample.tx_hash.clone(),
            category: target_sample.category.as_str().to_string(),
            iterations: sorted.len(),
            raw_timings_nanos: timings,
            min_nanos,
            max_nanos,
            mean_nanos,
            p50_nanos,
            p90_nanos,
            p99_nanos,
            p50_micros: p50_nanos as f64 / 1_000.0,
            p99_micros: p99_nanos as f64 / 1_000.0,
        }),
        degenerate_reason: None,
    }
}
