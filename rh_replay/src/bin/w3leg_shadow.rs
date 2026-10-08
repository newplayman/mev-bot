//! Offline 3-leg shadow replay adapter CLI (`rh-w3leg-shadow`).
//!
//! Consumes real recorded corpus batches, batch offline JSONL requests, or direct touched pool lists,
//! maintains bit-exact state boundaries under immutable anchor states, and evaluates bounded touched-closure triangular arbitrage cycles.
//!
//! Outputs:
//! - `<out>/three_leg_records.jsonl`: Detailed per-route record with identity, anchor, qualification, exact hop outputs, and latency.
//! - `<out>/summary.json`: Aggregated discovery count, effective budgets, and raw-sample latency distribution.
//! - `<out>/batch_timings.jsonl`: One enumeration/evaluation/quote/batch timing row per processed block/request.

use clap::Parser;
use rh_core::types::PoolId;
use rh_replay::block_batch::{BlockBatchBuffer, BufferedLog, OfflineCorpusSeal};
use rh_replay::config::Config;
use rh_replay::loader::{load_watchlist, open_reader, peek_corpus_first_recv, read_corpus_meta, CorpusReader};
use rh_replay::pipeline::Pipeline;
use rh_replay::rpc::TapeRpc;
use rh_replay::types::{format_address, parse_address, parse_b256, PairPersistenceTable, TaxCache};
use ruint::aliases::U256;
use serde::Deserialize;
use sha2::{Digest, Sha256};
use std::collections::HashSet;
use std::io::{BufRead, Write};
use std::path::PathBuf;

#[derive(Parser, Debug)]
#[command(
    name = "rh-w3leg-shadow",
    about = "Offline 3-leg shadow replay adapter consuming real recorded corpus, batch offline JSONL, or direct touched pools"
)]
struct Cli {
    #[arg(long, help = "Path to recorded input corpus (.jsonl or .jsonl.gz)")]
    corpus: Option<PathBuf>,

    #[arg(long, help = "Batch offline touched requests JSONL file (avoids repeated process startups)")]
    batch_touched_jsonl: Option<PathBuf>,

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

    #[arg(long, default_value_t = 64, help = "Max 3-leg candidates output budget per block")]
    budget: usize,

    #[arg(long, default_value_t = 4096, help = "Effective max 3-leg graph traversal work steps per block/request; default preserves the historical 4096-step limit")]
    work_budget: usize,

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

#[derive(Debug, Deserialize)]
struct BatchRequestItem {
    id: Option<serde_json::Value>,
    block: Option<u64>,
    block_hash: Option<String>,
    touched: Vec<String>,
    amount_in: Option<String>,
}

fn write_batch_timing_record<W: Write>(
    writer: &mut W,
    mode: &str,
    index: usize,
    block: u64,
    block_hash: &str,
    touched_pool_count: usize,
    requested_work_budget: usize,
    tri_eval: &rh_replay::three_leg::ThreeLegBatchEvaluation,
) -> Result<(), Box<dyn std::error::Error>> {
    let enumeration = &tri_eval.enumeration;
    let record = serde_json::json!({
        "index": index,
        "mode": mode,
        "block": block,
        "block_hash": block_hash,
        "touched_pool_count": touched_pool_count,
        "candidate_budget": enumeration.candidate_budget,
        "requested_work_budget": requested_work_budget,
        "effective_work_budget": enumeration.work_budget,
        "work_steps_explored": enumeration.work_steps_explored,
        "work_budget_truncated": enumeration.work_budget_exceeded,
        "is_exact_total_count": enumeration.is_exact_total_count,
        "total_enumerated": enumeration.total_enumerated,
        "total_enumerated_interpretation": if enumeration.is_exact_total_count { "exact_count" } else { "certified_lower_bound" },
        "candidate_count_emitted": tri_eval.evaluated_candidates.len(),
        "enum_nanos": enumeration.enum_nanos,
        "quote_call_count": tri_eval.quote_call_count,
        "total_quote_call_nanos": tri_eval.total_quote_call_nanos,
        "total_eval_nanos": tri_eval.total_eval_nanos,
        "batch_total_nanos": tri_eval.batch_total_nanos,
        "timing_scope": "enum and batch are one sample per request; quote_call_nanos sums actual quote_three_leg_exact invocations; eval includes availability/provenance checks"
    });
    serde_json::to_writer(&mut *writer, &record)?;
    writer.write_all(b"\n")?;
    Ok(())
}

fn nearest_rank_percentile(sorted: &[u64], percentile: usize) -> Option<u64> {
    if sorted.is_empty() {
        return None;
    }
    let rank = (percentile * sorted.len() + 99) / 100;
    Some(sorted[rank.max(1).min(sorted.len()) - 1])
}

fn eval_timing_scope(qualification_status: &str, quote_call_nanos: Option<u64>) -> &'static str {
    if quote_call_nanos.is_some() {
        "candidate_evaluation_including_quote_call_attempt"
    } else if qualification_status == "STATE_UNAVAILABLE" {
        "state_availability_check_not_exact_quote"
    } else {
        "pre_quote_checks_no_quote_call"
    }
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

    if cli.corpus.is_none()
        && cli.batch_touched_jsonl.is_none()
        && cli.touched.is_none()
        && cli.touched_file.is_none()
    {
        return Err("Either --corpus, --batch-touched-jsonl, or --touched/--touched-file must be provided".into());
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

    let default_amount_in = U256::from_str_radix(&cli.amount_in, 10)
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
    let mut batch_timings_file = std::io::BufWriter::new(std::fs::File::create(
        cli.out.join("batch_timings.jsonl"),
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
    let mut total_work_steps = 0usize;
    let mut work_truncated_blocks = 0usize;
    let mut all_eval_micros = Vec::new();
    let mut all_eval_nanos = Vec::new();
    let mut all_quote_call_nanos = Vec::new();
    let mut enum_nanos_samples = Vec::new();
    let mut batch_total_nanos_samples = Vec::new();
    let mut effective_work_budgets = Vec::new();
    let mut batch_timing_index = 0usize;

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
            let tri_eval = pl.evaluate_touched_three_leg_with_provenance_and_work_budget(
                &touched_set,
                cli.budget,
                cli.work_budget,
                default_amount_in,
                preferred_base,
                Some((block, block_hash, 1)),
                "CANONICAL_BLOCK_FINAL",
            );

            batch_timing_index += 1;
            enum_nanos_samples.push(tri_eval.enumeration.enum_nanos);
            batch_total_nanos_samples.push(tri_eval.batch_total_nanos);
            effective_work_budgets.push(tri_eval.enumeration.work_budget);
            write_batch_timing_record(
                &mut batch_timings_file,
                "corpus",
                batch_timing_index,
                block,
                &format!("0x{}", hex::encode(block_hash)),
                touched_set.len(),
                cli.work_budget,
                &tri_eval,
            )?;

            total_enumerated_cycles += tri_eval.enumeration.total_enumerated;
            total_work_steps += tri_eval.enumeration.work_steps_explored;
            if tri_eval.enumeration.candidate_budget_exceeded {
                budget_exceeded_blocks += 1;
                total_exceeded_count += tri_eval.enumeration.exceeded_count;
            }
            if tri_eval.enumeration.work_budget_exceeded {
                work_truncated_blocks += 1;
            }

            for cand in tri_eval.evaluated_candidates {
                all_eval_micros.push(cand.eval_micros);
                all_eval_nanos.push(cand.eval_nanos);
                if let Some(quote_nanos) = cand.quote_call_nanos {
                    all_quote_call_nanos.push(quote_nanos);
                }

                if cand.qualification_status == "CONDITIONAL_GROSS_POSITIVE"
                    || cand.qualification_status == "CONDITIONAL_DIRECT_INPUT_CANDIDATE"
                {
                    total_qualified += 1;
                } else if cand.qualification_status == "UNPROFITABLE" {
                    total_unprofitable += 1;
                } else if cand.qualification_status == "STATE_UNAVAILABLE" {
                    total_state_unavailable += 1;
                } else {
                    total_rejected += 1;
                }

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
                    "state_anchor": cand.anchor_provenance,
                    "qualification_status": cand.qualification_status,
                    "is_sendable_net_qualified": cand.is_sendable_net_qualified,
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
                    "eval_duration_us": cand.eval_micros,
                    "eval_duration_ns": cand.eval_nanos,
                    "eval_timing_scope": eval_timing_scope(&cand.qualification_status, cand.quote_call_nanos),
                    "quote_call_duration_ns": cand.quote_call_nanos,
                    "quote_call_result_ok": cand.quote_call_nanos.is_some() && cand.quote.ok,
                    "effective_work_budget": tri_eval.enumeration.work_budget,
                    "work_steps_explored": tri_eval.enumeration.work_steps_explored,
                    "is_exact_total_count": tri_eval.enumeration.is_exact_total_count,
                    "candidate_budget": cli.budget,
                    "work_budget": cli.work_budget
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
    } else if let Some(ref batch_file) = cli.batch_touched_jsonl {
        // High-performance batch offline interface for B (avoids repeated process startups)
        let f = std::fs::File::open(batch_file)?;
        let reader = std::io::BufReader::new(f);
        input_sha = format!("BATCH_TOUCHED_{:?}", batch_file.file_name().unwrap_or_default());

        for line_res in reader.lines() {
            let line = line_res?;
            let trimmed = line.trim();
            if trimmed.is_empty() || trimmed.starts_with('#') {
                continue;
            }

            let item: BatchRequestItem = serde_json::from_str(trimmed)
                .map_err(|e| format!("Failed to parse batch JSON line {trimmed}: {e}"))?;

            let mut touched_set = HashSet::new();
            for p_str in &item.touched {
                if let Ok(pid) = parse_pool_id_str(p_str) {
                    touched_set.insert(pid);
                }
            }

            let item_amt_in = match item.amount_in.as_deref() {
                Some(s) => U256::from_str_radix(s, 10).unwrap_or(default_amount_in),
                None => default_amount_in,
            };

            total_blocks += 1;
            total_touched_pools += touched_set.len();

            let blk_num = item.block.unwrap_or(0);
            let blk_hash_bytes = item
                .block_hash
                .as_deref()
                .and_then(|h| parse_b256(h).ok())
                .unwrap_or([0u8; 32]);

            let tri_eval = pl.evaluate_touched_three_leg_with_provenance_and_work_budget(
                &touched_set,
                cli.budget,
                cli.work_budget,
                item_amt_in,
                preferred_base,
                None,
                "DIRECT_INPUT_UNVERIFIED_ANCHOR",
            );

            batch_timing_index += 1;
            enum_nanos_samples.push(tri_eval.enumeration.enum_nanos);
            batch_total_nanos_samples.push(tri_eval.batch_total_nanos);
            effective_work_budgets.push(tri_eval.enumeration.work_budget);
            write_batch_timing_record(
                &mut batch_timings_file,
                "batch_touched_jsonl",
                batch_timing_index,
                blk_num,
                &format!("0x{}", hex::encode(blk_hash_bytes)),
                touched_set.len(),
                cli.work_budget,
                &tri_eval,
            )?;

            total_enumerated_cycles += tri_eval.enumeration.total_enumerated;
            total_work_steps += tri_eval.enumeration.work_steps_explored;
            if tri_eval.enumeration.candidate_budget_exceeded {
                budget_exceeded_blocks += 1;
                total_exceeded_count += tri_eval.enumeration.exceeded_count;
            }
            if tri_eval.enumeration.work_budget_exceeded {
                work_truncated_blocks += 1;
            }

            for cand in tri_eval.evaluated_candidates {
                all_eval_micros.push(cand.eval_micros);
                all_eval_nanos.push(cand.eval_nanos);
                if let Some(quote_nanos) = cand.quote_call_nanos {
                    all_quote_call_nanos.push(quote_nanos);
                }

                if cand.qualification_status == "CONDITIONAL_GROSS_POSITIVE"
                    || cand.qualification_status == "CONDITIONAL_DIRECT_INPUT_CANDIDATE"
                {
                    total_qualified += 1;
                } else if cand.qualification_status == "UNPROFITABLE" {
                    total_unprofitable += 1;
                } else if cand.qualification_status == "STATE_UNAVAILABLE" {
                    total_state_unavailable += 1;
                } else {
                    total_rejected += 1;
                }

                let rec = serde_json::json!({
                    "id": item.id,
                    "block": blk_num,
                    "block_hash": format!("0x{}", hex::encode(blk_hash_bytes)),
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
                    "state_anchor": cand.anchor_provenance,
                    "qualification_status": cand.qualification_status,
                    "is_sendable_net_qualified": cand.is_sendable_net_qualified,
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
                    "eval_duration_us": cand.eval_micros,
                    "eval_duration_ns": cand.eval_nanos,
                    "eval_timing_scope": eval_timing_scope(&cand.qualification_status, cand.quote_call_nanos),
                    "quote_call_duration_ns": cand.quote_call_nanos,
                    "quote_call_result_ok": cand.quote_call_nanos.is_some() && cand.quote.ok,
                    "effective_work_budget": tri_eval.enumeration.work_budget,
                    "work_steps_explored": tri_eval.enumeration.work_steps_explored,
                    "is_exact_total_count": tri_eval.enumeration.is_exact_total_count,
                    "candidate_budget": cli.budget,
                    "work_budget": cli.work_budget
                });

                writeln!(records_file, "{}", serde_json::to_string(&rec)?)?;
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

        let tri_eval = pl.evaluate_touched_three_leg_with_provenance_and_work_budget(
            &touched_set,
            cli.budget,
            cli.work_budget,
            default_amount_in,
            preferred_base,
            None,
            "DIRECT_INPUT_UNVERIFIED_ANCHOR",
        );

        batch_timing_index += 1;
        enum_nanos_samples.push(tri_eval.enumeration.enum_nanos);
        batch_total_nanos_samples.push(tri_eval.batch_total_nanos);
        effective_work_budgets.push(tri_eval.enumeration.work_budget);
        write_batch_timing_record(
            &mut batch_timings_file,
            "direct_touched",
            batch_timing_index,
            0,
            "0x0000000000000000000000000000000000000000000000000000000000000000",
            touched_set.len(),
            cli.work_budget,
            &tri_eval,
        )?;

        total_enumerated_cycles += tri_eval.enumeration.total_enumerated;
        total_work_steps += tri_eval.enumeration.work_steps_explored;
        if tri_eval.enumeration.candidate_budget_exceeded {
            budget_exceeded_blocks += 1;
            total_exceeded_count += tri_eval.enumeration.exceeded_count;
        }
        if tri_eval.enumeration.work_budget_exceeded {
            work_truncated_blocks += 1;
        }

        for cand in tri_eval.evaluated_candidates {
            all_eval_micros.push(cand.eval_micros);
            all_eval_nanos.push(cand.eval_nanos);
            if let Some(quote_nanos) = cand.quote_call_nanos {
                all_quote_call_nanos.push(quote_nanos);
            }

            if cand.qualification_status == "CONDITIONAL_GROSS_POSITIVE"
                || cand.qualification_status == "CONDITIONAL_DIRECT_INPUT_CANDIDATE"
            {
                total_qualified += 1;
            } else if cand.qualification_status == "UNPROFITABLE" {
                total_unprofitable += 1;
            } else if cand.qualification_status == "STATE_UNAVAILABLE" {
                total_state_unavailable += 1;
            } else {
                total_rejected += 1;
            }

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
                "state_anchor": cand.anchor_provenance,
                "qualification_status": cand.qualification_status,
                "is_sendable_net_qualified": cand.is_sendable_net_qualified,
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
                "eval_duration_us": cand.eval_micros,
                "eval_duration_ns": cand.eval_nanos,
                "eval_timing_scope": eval_timing_scope(&cand.qualification_status, cand.quote_call_nanos),
                "quote_call_duration_ns": cand.quote_call_nanos,
                "quote_call_result_ok": cand.quote_call_nanos.is_some() && cand.quote.ok,
                "effective_work_budget": tri_eval.enumeration.work_budget,
                "work_steps_explored": tri_eval.enumeration.work_steps_explored,
                "is_exact_total_count": tri_eval.enumeration.is_exact_total_count,
                "candidate_budget": cli.budget,
                "work_budget": cli.work_budget
            });

            writeln!(records_file, "{}", serde_json::to_string(&rec)?)?;
        }
    }

    records_file.flush()?;
    batch_timings_file.flush()?;

    all_eval_micros.sort_unstable();
    all_eval_nanos.sort_unstable();
    all_quote_call_nanos.sort_unstable();
    enum_nanos_samples.sort_unstable();
    batch_total_nanos_samples.sort_unstable();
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
        "schema_version": "1.1",
        "corpus_sha256": input_sha,
        "total_blocks": total_blocks,
        "total_touched_pools": total_touched_pools,
        "total_enumerated_cycles": total_enumerated_cycles,
        "total_enumerated_is_exact": work_truncated_blocks == 0,
        "total_enumerated_interpretation": if work_truncated_blocks == 0 { "exact_sum" } else { "sum_of_exact_counts_and_certified_lower_bounds" },
        "total_work_steps_explored": total_work_steps,
        "candidate_budget": cli.budget,
        "work_budget": cli.work_budget,
        "requested_work_budget": cli.work_budget,
        "effective_work_budget": effective_work_budgets.first().copied(),
        "effective_work_budget_varies": effective_work_budgets.iter().any(|budget| Some(*budget) != effective_work_budgets.first().copied()),
        "work_budget_default_steps": 4096,
        "work_budget_applied_to_all_modes": true,
        "candidate_budget_exceeded_blocks": budget_exceeded_blocks,
        "total_candidate_exceeded_cycles": total_exceeded_count,
        "work_budget_truncated_blocks": work_truncated_blocks,
        "conditional_gross_positive_candidates": total_qualified,
        "sendable_net_qualified_candidates": 0,
        "total_unprofitable_candidates": total_unprofitable,
        "total_rejected_candidates": total_rejected,
        "total_state_unavailable_candidates": total_state_unavailable,
        "gas_cost_model": "UNKNOWN_THREE_LEG_GAS",
        "notes": "Gross positive represents conditional pool math only; sendable net profit is not verified and cannot be emitted as executable orders",
        "latency_micros": {
            "p50": p50_us,
            "p99": p99_us,
            "min": min_us,
            "max": max_us,
            "sample_count": all_eval_micros.len()
        },
        "raw_timing_ns": {
            "percentile_method": "nearest_rank_on_raw_samples",
            "candidate_eval": {
                "sample_count": all_eval_nanos.len(),
                "min": all_eval_nanos.first().copied(),
                "p50": nearest_rank_percentile(&all_eval_nanos, 50),
                "p99": nearest_rank_percentile(&all_eval_nanos, 99),
                "max": all_eval_nanos.last().copied()
            },
            "quote_call": {
                "sample_count": all_quote_call_nanos.len(),
                "min": all_quote_call_nanos.first().copied(),
                "p50": nearest_rank_percentile(&all_quote_call_nanos, 50),
                "p99": nearest_rank_percentile(&all_quote_call_nanos, 99),
                "max": all_quote_call_nanos.last().copied(),
                "scope": "only actual quote_three_leg_exact invocations; STATE_UNAVAILABLE candidates are excluded"
            },
            "enumeration_per_block": {
                "sample_count": enum_nanos_samples.len(),
                "min": enum_nanos_samples.first().copied(),
                "p50": nearest_rank_percentile(&enum_nanos_samples, 50),
                "p99": nearest_rank_percentile(&enum_nanos_samples, 99),
                "max": enum_nanos_samples.last().copied(),
                "raw_samples_path": "batch_timings.jsonl"
            },
            "batch_total_per_block": {
                "sample_count": batch_total_nanos_samples.len(),
                "min": batch_total_nanos_samples.first().copied(),
                "p50": nearest_rank_percentile(&batch_total_nanos_samples, 50),
                "p99": nearest_rank_percentile(&batch_total_nanos_samples, 99),
                "max": batch_total_nanos_samples.last().copied(),
                "raw_samples_path": "batch_timings.jsonl"
            }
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
    println!("Conditional Gross Positive: {} | Sendable Net: 0 | Unprofitable: {} | Rejected: {} | State Unavailable: {}",
        total_qualified, total_unprofitable, total_rejected, total_state_unavailable);
    println!("Latency: P50 = {} us, P99 = {} us, min = {} us, max = {} us (samples: {})",
        p50_us, p99_us, min_us, max_us, all_eval_micros.len());

    Ok(())
}
