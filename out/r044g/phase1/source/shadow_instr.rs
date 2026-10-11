//! Per-run instrumentation state for `rh-engine shadow` (report-only).

use crate::timing::{
    new_hist, phases_for, sanity_row, summarize_hist, summarize_signed, FeedArrivals,
    OrderAccounting, SanityParams, SlowSignal, TopSlow,
};
use hdrhistogram::Histogram;
use rh_replay::compare::ReplaySignal;
use rh_replay::types::PoolId;
use serde_json::{json, Value};
use crate::converter::node_full_log_to_raw_log_with_wall;
use crate::corpus_writer::CorpusWriter;
use rh_replay::pipeline::{LogOutcome, Pipeline};
use serde::Serialize;
use std::fs::{self, File};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use std::thread::JoinHandle;
use std::time::{Duration, SystemTime};

use std::collections::HashMap;
use std::io::Write;

/// Timestamps of one node log through the hot thread (all `mono_ns`).
pub struct LogStamps {
    pub recv_ns: u64,
    pub parsed_ns: u64,
    pub dequeued_ns: u64,
    pub handle_start_ns: u64,
    pub pump_ns: u64,
    pub pipeline_done_ns: u64,
}

pub struct ShadowInstr<W: Write> {
    pub feed_enabled: bool,
    pub feed: FeedArrivals,
    pub acct: OrderAccounting,
    pub sanity: SanityParams,
    top_slow: TopSlow,
    swaps: HashMap<PoolId, u32>,
    orders_timing: W,
    // phase histograms (us) - only signals that reached the phase are recorded
    h_wait: Histogram<u64>,
    h_convert: Histogram<u64>,
    h_pump: Histogram<u64>,
    h_judge: Histogram<u64>,
    h_window: Histogram<u64>,
    h_prescreen: Histogram<u64>,
    h_post: Histogram<u64>,
    // per-order signed values (us)
    feed_to_order: Vec<i64>,
    node_to_order: Vec<i64>,
    feed_lead: Vec<i64>,
    pub logs_total: u64,
    pub logs_with_feed_arrival: u64,
    pub orders_with_feed_arrival: u64,
    pub orders_total: u64,
    pub orders_sanity_flagged: u64,
    /// pump_bootstrap_results calls made outside handle_log (idle / head events)
    pub idle_pump_calls: u64,
    pub idle_pump_ns: u64,
    pub block_arrivals: HashMap<u64, u64>,
}

impl<W: Write> ShadowInstr<W> {
    pub fn new(orders_timing: W, feed_enabled: bool, feed_offset: i64, sanity: SanityParams) -> Self {
        Self {
            feed_enabled,
            feed: FeedArrivals::new(feed_offset),
            acct: OrderAccounting::default(),
            sanity,
            top_slow: TopSlow::new(20),
            swaps: HashMap::new(),
            orders_timing,
            h_wait: new_hist(60_000_000),
            h_convert: new_hist(60_000_000),
            h_pump: new_hist(60_000_000),
            h_judge: new_hist(60_000_000),
            h_window: new_hist(60_000_000),
            h_prescreen: new_hist(60_000_000),
            h_post: new_hist(60_000_000),
            feed_to_order: Vec::new(),
            node_to_order: Vec::new(),
            feed_lead: Vec::new(),
            logs_total: 0,
            logs_with_feed_arrival: 0,
            orders_with_feed_arrival: 0,
            orders_total: 0,
            orders_sanity_flagged: 0,
            idle_pump_calls: 0,
            idle_pump_ns: 0,
            block_arrivals: HashMap::new(),
        }
    }

    pub fn note_applied_pool(&mut self, pool: PoolId) {
        *self.swaps.entry(pool).or_insert(0) += 1;
    }

    pub fn note_idle_pump(&mut self, ns: u64) {
        self.idle_pump_calls += 1;
        self.idle_pump_ns += ns;
    }

    /// Record timing/accounting for the signals of one applied log. Returns
    /// (recv->gate us, recv->order us) pairs through the supplied callbacks so the caller
    /// keeps the existing latency histograms.
    pub fn observe_signals(
        &mut self,
        blk: u64,
        idx: u64,
        st: &LogStamps,
        signals: &[ReplaySignal],
        mut on_gate: impl FnMut(u64),
        mut on_order: impl FnMut(u64),
    ) -> std::io::Result<()> {
        self.logs_total += 1;
        let feed_arrival = if self.feed_enabled { self.feed.get(blk) } else { None };
        if feed_arrival.is_some() {
            self.logs_with_feed_arrival += 1;
        }
        let ingest_wait_us = st.dequeued_ns.saturating_sub(st.parsed_ns) / 1000;
        let convert_us = st.handle_start_ns.saturating_sub(st.dequeued_ns) / 1000;
        let pump_us = st.pump_ns / 1000;
        let mut prev_end = st.handle_start_ns.saturating_add(st.pump_ns);

        for s in signals {
            let gate_ns = s.gate_decision_ns.unwrap_or(st.pipeline_done_ns);
            let recv_to_gate_us = gate_ns.saturating_sub(st.recv_ns) / 1000;
            on_gate(recv_to_gate_us);

            let ph = phases_for(s, prev_end, ingest_wait_us, convert_us, pump_us);
            prev_end = gate_ns;
            let _ = self.h_wait.record(ph.ingest_wait_us.max(1));
            let _ = self.h_convert.record(ph.convert_decode_us.max(1));
            let _ = self.h_pump.record(ph.pump_us.max(1));
            if let Some(v) = ph.judge_pre_gates_us {
                let _ = self.h_judge.record(v.max(1));
            }
            if let Some(v) = ph.window_lookup_us {
                let _ = self.h_window.record(v.max(1));
            }
            if let Some(v) = ph.prescreen_us {
                let _ = self.h_prescreen.record(v.max(1));
            }
            if let Some(v) = ph.post_gates_build_us {
                let _ = self.h_post.record(v.max(1));
            }
            self.top_slow.offer(recv_to_gate_us, || SlowSignal {
                block: blk,
                log_index: idx,
                pool_cheap: s.signal.pool_cheap.to_hex(),
                pool_expensive: s.signal.pool_expensive.to_hex(),
                outcome: s.gate_outcome.clone(),
                recv_to_gate_us,
                phases: ph.clone(),
            });

            let quote_dup = self.acct.observe(&s.gate_outcome, s.order.as_ref());
            if let Some(o) = s.order.as_ref() {
                let order_ns = s.order_built_ns.unwrap_or(st.pipeline_done_ns);
                let recv_to_order_us = order_ns.saturating_sub(st.recv_ns) / 1000;
                on_order(recv_to_order_us);
                self.orders_total += 1;

                let node_to_order = order_ns as i64 - st.recv_ns as i64;
                let node_to_order_us = node_to_order / 1000;
                self.node_to_order.push(node_to_order_us);
                let (f2o, lead) = match feed_arrival {
                    Some(fa) => {
                        self.orders_with_feed_arrival += 1;
                        let f2o = (order_ns as i64 - fa as i64) / 1000;
                        let lead = (st.recv_ns as i64 - fa as i64) / 1000;
                        self.feed_to_order.push(f2o);
                        self.feed_lead.push(lead);
                        (Some(f2o), Some(lead))
                    }
                    None => (None, None),
                };

                let sw = |p: &PoolId| self.swaps.get(p).copied().unwrap_or(0);
                let sanity = sanity_row(o, sw(&s.signal.pool_cheap), sw(&s.signal.pool_expensive), &self.sanity);
                if sanity["SANITY_any"] == json!(true) {
                    self.orders_sanity_flagged += 1;
                }
                let row = json!({
                    "block": blk,
                    "log_index": idx,
                    "pool_cheap": s.signal.pool_cheap.to_hex(),
                    "pool_expensive": s.signal.pool_expensive.to_hex(),
                    "gate_outcome": s.gate_outcome,
                    "feed_frame_arrival_ns": feed_arrival,
                    "node_recv_ns": st.recv_ns,
                    "order_built_ns": order_ns,
                    "feed_arrival_to_order_us": f2o,
                    "node_recv_to_order_us": node_to_order_us,
                    "feed_lead_us": lead,
                    "feed_matched": feed_arrival.is_some(),
                    "quote_key_duplicate": quote_dup,
                    "phases": ph.to_json(),
                    "sanity": sanity,
                });
                self.orders_timing.write_all(serde_json::to_string(&row)?.as_bytes())?;
                self.orders_timing.write_all(b"\n")?;
            }
        }
        Ok(())
    }

    pub fn flush(&mut self) -> std::io::Result<()> {
        self.orders_timing.flush()
    }

    pub fn to_json(&self, emitted_counter: u64, recount: Option<(u64, u64)>) -> Value {
        let feed = if !self.feed_enabled {
            json!({"status": "NO_FEED_URL"})
        } else {
            let match_frac_orders = if self.orders_total > 0 {
                Some(self.orders_with_feed_arrival as f64 / self.orders_total as f64)
            } else {
                None
            };
            let match_frac_logs = if self.logs_total > 0 {
                Some(self.logs_with_feed_arrival as f64 / self.logs_total as f64)
            } else {
                None
            };
            json!({
                "logs_observed": self.logs_total,
                "logs_with_feed_arrival": self.logs_with_feed_arrival,
                "log_match_fraction": match_frac_logs,
                "orders_observed": self.orders_total,
                "orders_with_feed_arrival": self.orders_with_feed_arrival,
                "order_match_fraction": match_frac_orders,
                "feed_seq_to_block_offset": self.feed.offset,
                "feed_arrival_to_order_built": summarize_signed(&self.feed_to_order),
                "node_recv_to_order_built": summarize_signed(&self.node_to_order),
                "feed_arrival_to_node_recv_lead": summarize_signed(&self.feed_lead),
                "lead_sign_convention": "lead_us = node_recv - feed_arrival; positive means the feed frame arrived first",
            })
        };
        // node->order is defined with or without a feed
        let node_only = summarize_signed(&self.node_to_order);
        json!({
            "feed_timing": feed,
            "node_recv_to_order_built_per_order": node_only,
            "gate_breakdown_us": {
                "ingest_channel_wait": summarize_hist(&self.h_wait),
                "corpus_write_convert_decode": summarize_hist(&self.h_convert),
                "pump_bootstrap_results_in_handle_log": summarize_hist(&self.h_pump),
                "judge_and_pre_gates": summarize_hist(&self.h_judge),
                "window_lookup_state_snapshot_dedup_fp": summarize_hist(&self.h_window),
                "local_prescreen_estimate": summarize_hist(&self.h_prescreen),
                "post_gates_and_order_build": summarize_hist(&self.h_post),
                "idle_pump_bootstrap_results": {
                    "calls": self.idle_pump_calls,
                    "total_us": self.idle_pump_ns / 1000,
                },
                "note": "phases are recorded only for signals that reached them; n differs per phase",
                "top_20_slowest_signals_by_recv_to_gate": self.top_slow.sorted_json(),
            },
            "order_accounting": self.acct.to_json(emitted_counter, recount),
            "sanity": {
                "orders_total": self.orders_total,
                "orders_flagged": self.orders_sanity_flagged,
                "max_gross_over_notional": self.sanity.max_gross_over_notional,
                "min_swaps_per_pool": self.sanity.min_swaps_per_pool,
                "pools_with_swaps": self.swaps.len(),
            },
        })
    }
}

#[derive(Serialize)]
pub struct DecisionSignalJson {
    pub pool_cheap: String,
    pub pool_expensive: String,
    pub gate_outcome: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub estimate: Option<serde_json::Value>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub order: Option<serde_json::Value>,
}

#[derive(Serialize)]
pub struct DecisionLogJson {
    pub block: u64,
    #[serde(rename = "logIndex")]
    pub log_index: u64,
    pub recv_ns: u64,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub block_arrival_mono_ns: Option<u64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub decision_ready_mono_ns: Option<u64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub block_arrival_to_decision_ms: Option<f64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub arrival_source: Option<String>,
    pub applied: bool,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub skip_reason: Option<String>,
    pub signals: Vec<DecisionSignalJson>,
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub applied_jobs: Vec<rh_replay::pipeline::AppliedJob>,
}


pub struct LatHists {
    pub recv_to_parsed: Histogram<u64>,
    pub parsed_to_pipeline: Histogram<u64>,
    pub recv_to_gate: Histogram<u64>,
    pub recv_to_order: Histogram<u64>,
}

impl Default for LatHists {
    fn default() -> Self {
        Self::new()
    }
}

impl LatHists {
    pub fn new() -> Self {
        Self {
            recv_to_parsed: new_hist(60_000_000),
            parsed_to_pipeline: new_hist(60_000_000),
            recv_to_gate: new_hist(60_000_000),
            recv_to_order: new_hist(60_000_000),
        }
    }
}

/// One node log through the hot thread (shared by the live loop and the shutdown drain).
pub fn handle_node_log<W: Write, CW: Write>(
    pl: &mut Pipeline<'_>,
    corpus_writer: &mut CorpusWriter<CW>,
    decisions_writer: &mut std::io::BufWriter<File>,
    instr: &mut ShadowInstr<W>,
    lat: &mut LatHists,
    log: &rh_hotpath::event::NodeFullLog,
    dequeued_ns: u64,
) -> anyhow::Result<()> {
    let now_wall = SystemTime::now()
        .duration_since(SystemTime::UNIX_EPOCH)
        .map(|d| d.as_secs_f64())
        .unwrap_or(0.0);

    corpus_writer.write_log_with_wall(log, Some(now_wall))?;

    let raw = node_full_log_to_raw_log_with_wall(log, Some(now_wall));
    if let Ok(decoded) = raw.decode() {
        let blk = decoded.block;
        let idx = decoded.log_index;
        let handle_start_ns = rh_hotpath::clock::mono_ns();
        let outcome = pl.handle_log(&decoded);
        let pipeline_done_ns = rh_hotpath::clock::mono_ns();
        let stamps = LogStamps {
            recv_ns: log.recv_ns,
            parsed_ns: log.parsed_ns,
            dequeued_ns,
            handle_start_ns,
            pump_ns: pl.last_pump_ns,
            pipeline_done_ns,
        };

        let recv_to_parsed_us = log.parsed_ns.saturating_sub(log.recv_ns) / 1000;
        let parsed_to_pipeline_us = pipeline_done_ns.saturating_sub(log.parsed_ns) / 1000;
        let _ = lat.recv_to_parsed.record(recv_to_parsed_us.max(1));
        let _ = lat.parsed_to_pipeline.record(parsed_to_pipeline_us.max(1));

        let (applied, skip_reason, signals_out) = match outcome {
            LogOutcome::Applied { pool, signals } => {
                instr.note_applied_pool(pool);
                let mut gate_us: Vec<u64> = Vec::new();
                let mut order_us: Vec<u64> = Vec::new();
                instr.observe_signals(
                    blk,
                    idx,
                    &stamps,
                    &signals,
                    |g| gate_us.push(g),
                    |o| order_us.push(o),
                )?;
                for g in gate_us {
                    let _ = lat.recv_to_gate.record(g.max(1));
                }
                for o in order_us {
                    let _ = lat.recv_to_order.record(o.max(1));
                }
                let mapped_signals = signals
                    .into_iter()
                    .map(|s| DecisionSignalJson {
                        pool_cheap: s.signal.pool_cheap.to_hex(),
                        pool_expensive: s.signal.pool_expensive.to_hex(),
                        gate_outcome: s.gate_outcome,
                        estimate: s.estimate,
                        order: s.order,
                    })
                    .collect();
                (true, None, mapped_signals)
            }
            LogOutcome::NotApplied { reason } => (false, Some(reason.to_string()), Vec::new()),
            LogOutcome::FeeAdjustment => (true, None, Vec::new()),
            LogOutcome::Liquidity => (true, None, Vec::new()),
        };

        let applied_jobs = pl.take_applied_jobs();
        // recv_ns is stamped in the node ingest thread at websocket frame receipt; do not
        // substitute dequeue/flush time, which would hide queueing latency.
        let block_arrival_mono = *instr.block_arrivals.entry(blk).or_insert(log.recv_ns);
        let block_arrival_to_decision_ms = pipeline_done_ns.saturating_sub(block_arrival_mono) as f64 / 1_000_000.0;
        let dec = DecisionLogJson {
            block: blk,
            log_index: idx,
            recv_ns: log.recv_ns,
            block_arrival_mono_ns: Some(block_arrival_mono),
            decision_ready_mono_ns: Some(pipeline_done_ns),
            block_arrival_to_decision_ms: Some(block_arrival_to_decision_ms),
            arrival_source: Some("ws_event".to_string()),
            applied,
            skip_reason,
            signals: signals_out,
            applied_jobs,
        };
        let line = serde_json::to_string(&dec)?;
        decisions_writer.write_all(line.as_bytes())?;
        decisions_writer.write_all(b"\n")?;
    }
    Ok(())
}

/// Independent recount from the decisions.jsonl written on disk: (gate_outcome=="order" signals,
/// signals carrying an order payload). `None` if the file cannot be read.
pub fn recount_decisions(path: &Path) -> Option<(u64, u64)> {
    use std::io::BufRead;
    let f = File::open(path).ok()?;
    let (mut outcome_order, mut payload) = (0u64, 0u64);
    for line in std::io::BufReader::new(f).lines() {
        let line = line.ok()?;
        let v: serde_json::Value = serde_json::from_str(&line).ok()?;
        if let Some(sigs) = v.get("signals").and_then(|x| x.as_array()) {
            for s in sigs {
                if s.get("gate_outcome").and_then(|x| x.as_str()) == Some("order") {
                    outcome_order += 1;
                }
                if s.get("order").is_some_and(|o| !o.is_null()) {
                    payload += 1;
                }
            }
        }
    }
    Some((outcome_order, payload))
}

/// Run-dir size report plus a linear projection to 60 minutes. The verdict string is built from the
/// computed numbers.
pub fn disk_report(dir: &Path, tape_parts: &[PathBuf], duration_s: f64, tape_max_mb: u64) -> serde_json::Value {
    let mut files = Vec::new();
    let mut total: u64 = 0;
    if let Ok(rd) = fs::read_dir(dir) {
        for e in rd.flatten() {
            if let Ok(m) = e.metadata() {
                if m.is_file() {
                    total += m.len();
                    files.push((e.file_name().to_string_lossy().to_string(), m.len()));
                }
            }
        }
    }
    files.sort();
    let tape_bytes: u64 = tape_parts
        .iter()
        .map(|p| fs::metadata(p).map(|m| m.len()).unwrap_or(0))
        .sum();
    const LIMIT: u64 = 2 * 1024 * 1024 * 1024;
    let (projected, verdict) = if duration_s >= 60.0 {
        let p = (total as f64 * 3600.0 / duration_s) as u64;
        (
            json!(p),
            format!(
                "run dir {total} B over {duration_s:.0} s; linear 60-min projection {p} B vs limit {LIMIT} B: {}",
                if p < LIMIT { "UNDER limit" } else { "OVER limit" }
            ),
        )
    } else {
        (
            json!(null),
            format!("DEGENERATE: run lasted {duration_s:.1} s (< 60 s), no projection"),
        )
    };
    json!({
        "run_dir_total_bytes": total,
        "files": files.iter().map(|(n, b)| json!({"name": n, "bytes": b})).collect::<Vec<_>>(),
        "tape_max_mb_per_part": tape_max_mb,
        "tape_parts": tape_parts.iter().map(|p| json!({
            "path": p.display().to_string(),
            "bytes": fs::metadata(p).map(|m| m.len()).unwrap_or(0),
        })).collect::<Vec<_>>(),
        "tape_total_bytes": tape_bytes,
        "projected_60min_bytes": projected,
        "projection_verdict": verdict,
    })
}


/// (receiver of `(seq, recv_ns)`, thread handles to join after `stop`).
pub type FeedArrivalsChain = (crossbeam_channel::Receiver<(u64, u64)>, Vec<JoinHandle<()>>);

/// Feed thread chain: `run_feed_ingest` -> proxy (keeps only `(seq, recv_ns)`) -> bounded channel
/// returned to the caller. Every send is `try_send`, so neither the feed side nor the proxy can
/// ever block on (or be blocked by) the hot thread; if the hot thread falls behind, arrivals are
/// dropped, never queued without bound.
pub fn spawn_feed_arrivals(
    feed_url: String,
    stop: Arc<AtomicBool>,
    counters: rh_hotpath::stats::LiveCounters,
) -> std::io::Result<FeedArrivalsChain> {
    use rh_hotpath::event::HotpathEvent;
    use rh_hotpath::feed::{run_feed_ingest, FeedIngestConfig};
    let (arr_tx, arr_rx) = crossbeam_channel::bounded::<(u64, u64)>(65536);
    let (ev_tx, ev_rx) = crossbeam_channel::bounded::<HotpathEvent>(65536);
    let cfg = FeedIngestConfig {
        feed_url,
        feed_core: None,
        tx: ev_tx,
        stop_flag: stop.clone(),
        counters,
        health: None,
        extra_root_certs: vec![],
    };
    let mut handles = Vec::new();
    handles.push(
        std::thread::Builder::new()
            .name("feed_ingest".to_string())
            .spawn(move || run_feed_ingest(cfg))?,
    );
    handles.push(
        std::thread::Builder::new()
            .name("feed_proxy".to_string())
            .spawn(move || loop {
                match ev_rx.recv_timeout(Duration::from_millis(20)) {
                    Ok(HotpathEvent::FeedMsg(m)) => {
                        let _ = arr_tx.try_send((m.seq, m.recv_ns));
                    }
                    Ok(_) => {}
                    Err(crossbeam_channel::RecvTimeoutError::Timeout) => {
                        if stop.load(Ordering::Relaxed) {
                            break;
                        }
                    }
                    Err(crossbeam_channel::RecvTimeoutError::Disconnected) => break,
                }
            })?,
    );
    Ok((arr_rx, handles))
}
