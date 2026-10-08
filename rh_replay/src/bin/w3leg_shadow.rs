//! Offline 3-leg shadow replay adapter CLI (`rh-w3leg-shadow`).
//!
//! Consumes real recorded corpus batches or direct touched pool lists, maintains bit-exact state
//! boundaries under immutable anchor states, and evaluates bounded touched-closure triangular arbitrage cycles.
//!
//! Outputs:
//! - `<out>/three_leg_records.jsonl`: Detailed per-route record with identity, anchor, qualification, exact hop outputs, and latency.
//! - `<out>/summary.json`: Aggregated discovery count, budget overflow tally, qualification metrics, and latency distribution.

use clap::Parser;
use rh_core::types::PoolId;
use rh_replay::block_batch::{BlockBatchBuffer, BufferedLog, OfflineCorpusSeal};
use rh_replay::config::Config;
use rh_replay::loader::{load_watchlist, open_reader, peek_corpus_first_recv, read_corpus_meta, CorpusReader};
use rh_replay::pipeline::Pipeline;
use rh_replay::rpc::TapeRpc;
use rh_replay::types::{format_address, parse_address, parse_b256, PairPersistenceTable, TaxCache};
use ruint::aliases::U256;
use sha2::{Digest, Sha256};
use std::collections::HashSet;
use std::io::Write;
use std::path::PathBuf;

#[derive(Parser, Debug)]
#[command(
    name = "rh-w3leg-shadow",
    about = "Offline 3-leg shadow replay adapter consuming real recorded corpus or direct touched pools"
)]
struct Cli {
    #[arg(long, help = "Path to recorded input corpus (.jsonl or .jsonl.gz)")]
    corpus: Option<PathBuf>,

    #[arg(long, help = "Direct comma-separated touched pool addresses/IDs")]
    touched: Option<String>,

    #[arg(long, help = "Path to file containing touched pool addresses/IDs")]
    touched_file: Option<PathBuf>,

    #[arg(long, help = "Path to exported watchlist JSON")]
    watchlist: PathBuf,

    #[arg(long, help = "Path to tax probe cache JSON")]
    tax_cache: Option<PathBuf>,

    #[arg(long, help = "Path to pair persistence table JSON")]
    pair_persistence: Option<PathBuf>,

    #[arg(long, help = "Path to recorded RPC tape (.jsonl or .jsonl.gz)")]
    tape: Option<PathBuf>,

    #[arg(long, help = "Output directory for shadow records")]
    out: PathBuf,

    #[arg(long, default_value_t = 64, help = "Max 3-leg candidates budget per block")]
    budget: usize,

    #[arg(
        long,
        default_value = "1000000000000000000",
        help = "Amount in (wei or raw units) for 3-leg exact quote"
    )]
    amount_in: String,

    #[arg(long, help = "Preferred base token hex (e.g. WETH or USDG)")]
    base_token: Option<String>,

    #[arg(long, help = "Max blocks to process (optional)")]
    max_blocks: Option<usize>,
}

fn parse_pool_id_str(s: &str) -> Result<PoolId, String> {
    let clean = s.trim();
    let unhex = clean.strip_prefix("0x").unwrap_or(clean);
    if unhex.len() == 40 {
        let addr = parse_address(clean).map_err(|e| format!("parse address {clean}: {e}"))?;
        Ok(PoolId::Address(addr))
    } else if unhex.len() == 64 {
        let hash = parse_b256(clean).map_err(|e| format!("parse b256 {clean}: {e}"))?;
        Ok(PoolId::V4(hash))
    } else {
        Err(format!("Invalid pool ID string: {clean}"))
    }
}

fn main() -> Result<(), Box<dyn std::error::Error>> {
    let cli = Cli::parse();

    if cli.corpus.is_none() && cli.touched.is_none() && cli.touched_file.is_none() {
        return Err("Either --corpus or --touched/--touched-file must be provided".into());
    }

    std::fs::create_dir_all(&cli.out)?;

    let watchlist = load_watchlist(&cli.watchlist)?;
    let tape_rpc = cli
        .tape
        .as_ref()
        .map(TapeRpc::from_file)
        .transpose()?
        .map(|t| Box::new(t) as Box<dyn rh_replay::rpc::RpcClient + Send>);

    let pair_persistence = cli
        .pair_persistence
        .as_ref()
        .map(PairPersistenceTable::load_from_file)
        .transpose()?
        .unwrap_or_default();

    let tax_cache = cli
        .tax_cache
        .as_ref()
        .map(TaxCache::load_from_file)
        .transpose()?
        .unwrap_or_default();

    let mut cfg = Config::default();
    if let Some(ref c) = cli.corpus {
        cfg.corpus = c.clone();
    }
    cfg.watchlist = cli.watchlist.clone();
    cfg.out = cli.out.clone();

    let mut pl = Pipeline::new(
        &cfg,
        &watchlist,
        tape_rpc,
        tax_cache,
        pair_persistence,
        None,
    );
    pl.scheduled_apply_mode = true;

    let parsed_amount_in = U256::from_str_radix(&cli.amount_in, 10)
        .map_err(|e| format!("Invalid amount_in {}: {e}", cli.amount_in))?;

    let preferred_base = cli
        .base_token
        .as_ref()
        .map(|s| parse_address(s))
        .transpose()
        .map_err(|e| format!("Invalid base_token: {e}"))?;

    let mut records_file = std::io::BufWriter::new(std::fs::File::create(
        cli.out.join("three_leg_records.jsonl"),
    )?);

    let mut total_blocks = 0usize;
    let mut total_touched_pools = 0usize;
    let mut total_enumerated_cycles = 0usize;
    let mut total_qualified = 0usize;
    let mut total_unprofitable = 0usize;
    let mut total_rejected = 0usize;
    let mut total_state_unavailable = 0usize;
    let mut budget_exceeded_blocks = 0usize;
    let mut total_exceeded_count = 0usize;
    let mut all_eval_micros = Vec::new();

    let input_sha: String;

    if let Some(ref corpus_path) = cli.corpus {
        let corpus_meta = read_corpus_meta(corpus_path)?;
        let first_recv = peek_corpus_first_recv(corpus_path)?;
        let startup_mono_ns = corpus_meta
            .as_ref()
            .and_then(|m| m.startup_mono_ns)
            .or_else(|| first_recv.map(|(ns, _)| ns))
            .unwrap_or(0);
        pl.startup_mono_ns = Some(startup_mono_ns);

        let input_bytes = std::fs::read(corpus_path)?;
        input_sha = hex::encode(Sha256::digest(&input_bytes));

        let mut corpus_reader = CorpusReader::new(open_reader(corpus_path)?);
        let mut pending: Vec<BufferedLog> = Vec::new();
        let mut current_block: Option<u64> = None;
        let mut current_hash: Option<[u8; 32]> = None;
        let mut last_completed_ns = 0u64;
        let mut last_completed_wall = 0.0f64;

        let mut process_block = |pending: &mut Vec<BufferedLog>,
                                 block: u64,
                                 block_hash: [u8; 32],
                                 last_ns: &mut u64,
                                 last_wall: &mut f64|
         -> Result<bool, Box<dyn std::error::Error>> {
            if pending.is_empty() {
                return Ok(false);
            }

            let max_recv_ns = pending
                .iter()
                .filter_map(|x| x.log.recv_ns)
                .max()
                .unwrap_or_else(|| last_ns.saturating_add(1000));
            let max_recv_wall = pending
                .iter()
                .filter_map(|x| x.log.recv_wall)
                .filter(|x| x.is_finite())
                .fold(0.0f64, f64::max);
            let completed_ns = max_recv_ns.saturating_add(1).max(last_ns.saturating_add(1));
            let completed_wall = (max_recv_wall + 0.000_001).max(*last_wall);

            let mut buffer = BlockBatchBuffer::new(
                block,
                block_hash,
                1,
                "offline-subset".into(),
                pending.len().max(1),
                u64::MAX,
            );
            for entry in pending.drain(..) {
                buffer.push(entry).map_err(|e| format!("buffer push: {e:?}"))?;
            }

            let batch = buffer
                .seal_offline(OfflineCorpusSeal {
                    epoch: 1,
                    input_fingerprint: input_sha.clone(),
                    completed_ns,
                    completed_wall,
                })
                .map_err(|e| format!("seal error: {e:?}"))?;

            let ev = pl
                .evaluate_verified_batch(batch)
                .map_err(|e| format!("Batch eval err: {e}"))?;

            *last_ns = completed_ns;
            *last_wall = completed_wall;

            total_touched_pools += ev.touched_pools.len();

            let touched_set: HashSet<PoolId> = ev.touched_pools.iter().copied().collect();
            let tri_eval = pl.evaluate_touched_three_leg(
                &touched_set,
                cli.budget,
                parsed_amount_in,
                preferred_base,
            );

            total_enumerated_cycles += tri_eval.enumeration.total_enumerated;
            if tri_eval.enumeration.budget_exceeded {
                budget_exceeded_blocks += 1;
                total_exceeded_count += tri_eval.enumeration.exceeded_count;
            }

            for cand in tri_eval.evaluated_candidates {
                all_eval_micros.push(cand.eval_micros);

                let qual_status = if cand.quote.ok {
                    if !cand.quote.gross_profit.is_neg && cand.quote.gross_profit.mag > U256::ZERO {
                        total_qualified += 1;
                        "QUALIFIED"
                    } else {
                        total_unprofitable += 1;
                        "UNPROFITABLE"
                    }
                } else if cand.quote.reject_reason.as_deref() == Some("STATE_UNAVAILABLE") {
                    total_state_unavailable += 1;
                    "STATE_UNAVAILABLE"
                } else {
                    total_rejected += 1;
                    "REJECTED"
                };

                let rec = serde_json::json!({
                    "block": block,
                    "block_hash": format!("0x{}", hex::encode(block_hash)),
                    "route_id": format!("{}_{}_{}", cand.route.pools[0].to_hex(), cand.route.pools[1].to_hex(), cand.route.pools[2].to_hex()),
                    "canonical_key": cand.route.canonical_key,
                    "pools": [cand.route.pools[0].to_hex(), cand.route.pools[1].to_hex(), cand.route.pools[2].to_hex()],
                    "tokens": [
                        format_address(&cand.route.tokens[0]),
                        format_address(&cand.route.tokens[1]),
                        format_address(&cand.route.tokens[2]),
                    ],
                    "zero_for_one": cand.route.zero_for_one,
                    "is_reverse": cand.route.is_reverse,
                    "state_anchor": "BLOCK_FINAL",
                    "qualification_status": qual_status,
                    "reject_reason": cand.quote.reject_reason,
                    "amount_in": cand.quote.amount_in.to_string(),
                    "total_out": cand.quote.total_out.to_string(),
                    "gross_profit": cand.quote.gross_profit.to_dec_string(),
                    "gas_cost_status": cand.quote.gas_status,
                    "hops": cand.quote.hops.iter().map(|h| serde_json::json!({
                        "leg": h.leg,
                        "pool": h.pool.to_hex(),
                        "token_in": format_address(&h.token_in),
                        "token_out": format_address(&h.token_out),
                        "amount_in": h.amount_in.to_string(),
                        "amount_out": h.amount_out.to_string(),
                        "fee_pips": h.fee_pips,
                        "ticks_crossed": h.ticks_crossed,
                    })).collect::<Vec<_>>(),
                    "eval_duration_us": cand.eval_micros
                });

                writeln!(records_file, "{}", serde_json::to_string(&rec)?)?;
            }

            Ok(true)
        };

        while let Some(raw_log) = corpus_reader.next_log()? {
            let mut decoded = raw_log.decode().map_err(|e| format!("decode error: {e}"))?;
            if decoded.recv_ns.is_none() {
                decoded.recv_ns = Some(1_000_000_000 + pending.len() as u64 * 1000);
            }
            if decoded.recv_wall.is_none() {
                decoded.recv_wall = Some(1700000000.0 + pending.len() as f64 * 0.001);
            }
            let block = decoded.block;
            let block_hash = raw_log
                .block_hash
                .as_deref()
                .and_then(|s| parse_b256(s).ok())
                .unwrap_or([0u8; 32]);

            if let Some(curr) = current_block {
                if curr != block {
                    if process_block(
                        &mut pending,
                        curr,
                        current_hash.unwrap_or([0u8; 32]),
                        &mut last_completed_ns,
                        &mut last_completed_wall,
                    )? {
                        total_blocks += 1;
                    }
                    if let Some(max_b) = cli.max_blocks {
                        if total_blocks >= max_b {
                            break;
                        }
                    }
                }
            }

            current_block = Some(block);
            current_hash = Some(block_hash);
            pending.push(BufferedLog {
                log: decoded,
                block_hash,
                epoch: 1,
                applied_jobs: Vec::new(),
            });
        }

        if let Some(curr) = current_block {
            if cli.max_blocks.map_or(true, |m| total_blocks < m) {
                if process_block(
                    &mut pending,
                    curr,
                    current_hash.unwrap_or([0u8; 32]),
                    &mut last_completed_ns,
                    &mut last_completed_wall,
                )? {
                    total_blocks += 1;
                }
            }
        }
    } else {
        // Direct touched mode (either --touched or --touched-file)
        let mut touched_set = HashSet::new();
        if let Some(ref t_str) = cli.touched {
            for part in t_str.split(',') {
                let part = part.trim();
                if !part.is_empty() {
                    touched_set.insert(parse_pool_id_str(part)?);
                }
            }
        }
        if let Some(ref t_file) = cli.touched_file {
            let content = std::fs::read_to_string(t_file)?;
            if content.trim_start().starts_with('[') {
                let list: Vec<String> = serde_json::from_str(&content)?;
                for item in list {
                    touched_set.insert(parse_pool_id_str(&item)?);
                }
            } else {
                for line in content.lines() {
                    let line = line.trim();
                    if !line.is_empty() && !line.starts_with('#') {
                        touched_set.insert(parse_pool_id_str(line)?);
                    }
                }
            }
        }

        input_sha = format!("DIRECT_TOUCHED_{}", touched_set.len());
        total_blocks = 1;
        total_touched_pools = touched_set.len();

        let tri_eval = pl.evaluate_touched_three_leg(
            &touched_set,
            cli.budget,
            parsed_amount_in,
            preferred_base,
        );

        total_enumerated_cycles += tri_eval.enumeration.total_enumerated;
        if tri_eval.enumeration.budget_exceeded {
            budget_exceeded_blocks += 1;
            total_exceeded_count += tri_eval.enumeration.exceeded_count;
        }

        for cand in tri_eval.evaluated_candidates {
            all_eval_micros.push(cand.eval_micros);

            let qual_status = if cand.quote.ok {
                if !cand.quote.gross_profit.is_neg && cand.quote.gross_profit.mag > U256::ZERO {
                    total_qualified += 1;
                    "QUALIFIED"
                } else {
                    total_unprofitable += 1;
                    "UNPROFITABLE"
                }
            } else if cand.quote.reject_reason.as_deref() == Some("STATE_UNAVAILABLE") {
                total_state_unavailable += 1;
                "STATE_UNAVAILABLE"
            } else {
                total_rejected += 1;
                "REJECTED"
            };

            let rec = serde_json::json!({
                "block": 0,
                "block_hash": "0x0000000000000000000000000000000000000000000000000000000000000000",
                "route_id": format!("{}_{}_{}", cand.route.pools[0].to_hex(), cand.route.pools[1].to_hex(), cand.route.pools[2].to_hex()),
                "canonical_key": cand.route.canonical_key,
                "pools": [cand.route.pools[0].to_hex(), cand.route.pools[1].to_hex(), cand.route.pools[2].to_hex()],
                "tokens": [
                    format_address(&cand.route.tokens[0]),
                    format_address(&cand.route.tokens[1]),
                    format_address(&cand.route.tokens[2]),
                ],
                "zero_for_one": cand.route.zero_for_one,
                "is_reverse": cand.route.is_reverse,
                "state_anchor": "DIRECT_INPUT",
                "qualification_status": qual_status,
                "reject_reason": cand.quote.reject_reason,
                "amount_in": cand.quote.amount_in.to_string(),
                "total_out": cand.quote.total_out.to_string(),
                "gross_profit": cand.quote.gross_profit.to_dec_string(),
                "gas_cost_status": cand.quote.gas_status,
                "hops": cand.quote.hops.iter().map(|h| serde_json::json!({
                    "leg": h.leg,
                    "pool": h.pool.to_hex(),
                    "token_in": format_address(&h.token_in),
                    "token_out": format_address(&h.token_out),
                    "amount_in": h.amount_in.to_string(),
                    "amount_out": h.amount_out.to_string(),
                    "fee_pips": h.fee_pips,
                    "ticks_crossed": h.ticks_crossed,
                })).collect::<Vec<_>>(),
                "eval_duration_us": cand.eval_micros
            });

            writeln!(records_file, "{}", serde_json::to_string(&rec)?)?;
        }
    }

    records_file.flush()?;

    all_eval_micros.sort_unstable();
    let p50_us = if !all_eval_micros.is_empty() {
        all_eval_micros[all_eval_micros.len() / 2]
    } else {
        0
    };
    let p99_us = if !all_eval_micros.is_empty() {
        let idx = ((all_eval_micros.len() as f64) * 0.99) as usize;
        all_eval_micros[idx.min(all_eval_micros.len() - 1)]
    } else {
        0
    };
    let min_us = all_eval_micros.first().copied().unwrap_or(0);
    let max_us = all_eval_micros.last().copied().unwrap_or(0);

    let summary = serde_json::json!({
        "schema_version": "1.0",
        "corpus_sha256": input_sha,
        "total_blocks": total_blocks,
        "total_touched_pools": total_touched_pools,
        "total_enumerated_cycles": total_enumerated_cycles,
        "total_qualified_candidates": total_qualified,
        "total_unprofitable_candidates": total_unprofitable,
        "total_rejected_candidates": total_rejected,
        "total_state_unavailable_candidates": total_state_unavailable,
        "budget_per_block": cli.budget,
        "budget_exceeded_blocks": budget_exceeded_blocks,
        "total_exceeded_cycles": total_exceeded_count,
        "latency_micros": {
            "p50": p50_us,
            "p99": p99_us,
            "min": min_us,
            "max": max_us,
            "sample_count": all_eval_micros.len()
        },
        "quote_contract": "ArbExecutorV2_UNSUPPORTED_3LEG_PRESERVED_SHADOW_ONLY",
        "status": "COMPLETED"
    });

    std::fs::write(
        cli.out.join("summary.json"),
        serde_json::to_string_pretty(&summary)?,
    )?;

    println!("3-leg shadow replay finished successfully.");
    println!("Processed blocks: {}", total_blocks);
    println!("Touched pools: {}", total_touched_pools);
    println!("Enumerated cycles: {}", total_enumerated_cycles);
    println!("Qualified: {} | Unprofitable: {} | Rejected: {} | State Unavailable: {}",
        total_qualified, total_unprofitable, total_rejected, total_state_unavailable);
    println!("Latency: P50 = {} us, P99 = {} us, min = {} us, max = {} us (samples: {})",
        p50_us, p99_us, min_us, max_us, all_eval_micros.len());

    Ok(())
}
