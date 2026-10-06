use crate::event::HotpathEvent;
use hdrhistogram::Histogram;
use serde::{Deserialize, Serialize};
use std::collections::HashMap;
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::Arc;

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct SourceCount {
    pub node: u64,
    pub feed: u64,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct CountsReport {
    pub node_logs: u64,
    pub node_frames: u64,
    pub feed_frames: u64,
    pub feed_msgs: u64,
    pub feed_other: u64,
    pub parse_errors: SourceCount,
    pub dropped: u64,
    pub reconnects: SourceCount,
    #[serde(default)]
    pub feed_txs: u64,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct ParseNsDistribution {
    pub n: u64,
    pub degenerate: bool,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub p50: Option<u64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub p90: Option<u64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub p99: Option<u64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub p999: Option<u64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub max: Option<u64>,
}

pub fn compute_parse_ns_distribution(hist: &Histogram<u64>) -> ParseNsDistribution {
    let n = hist.len();
    if n < 30 {
        ParseNsDistribution {
            n,
            degenerate: true,
            p50: None,
            p90: None,
            p99: None,
            p999: None,
            max: None,
        }
    } else {
        ParseNsDistribution {
            n,
            degenerate: false,
            p50: Some(hist.value_at_quantile(0.50)),
            p90: Some(hist.value_at_quantile(0.90)),
            p99: Some(hist.value_at_quantile(0.99)),
            p999: Some(hist.value_at_quantile(0.999)),
            max: Some(hist.max()),
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct ParseNsReport {
    pub node: ParseNsDistribution,
    pub feed: ParseNsDistribution,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct PerBlockJoinReport {
    pub n: usize,
    pub degenerate: bool,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub p50: Option<f64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub p90: Option<f64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub p99: Option<f64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub min: Option<f64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub max: Option<f64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub fraction_negative: Option<f64>,
}

pub fn compute_per_block_join(
    feed_arrivals: &HashMap<u64, u64>,
    node_first_log: &HashMap<u64, u64>,
) -> PerBlockJoinReport {
    let mut diffs = Vec::new();
    for (block, &node_recv) in node_first_log {
        if let Some(&feed_recv) = feed_arrivals.get(block) {
            let diff_ms = (node_recv as i64 - feed_recv as i64) as f64 / 1_000_000.0;
            diffs.push(diff_ms);
        }
    }

    let n = diffs.len();
    if n < 30 {
        return PerBlockJoinReport {
            n,
            degenerate: true,
            p50: None,
            p90: None,
            p99: None,
            min: None,
            max: None,
            fraction_negative: None,
        };
    }

    diffs.sort_by(|a, b| a.partial_cmp(b).unwrap_or(std::cmp::Ordering::Equal));
    let neg_count = diffs.iter().filter(|&&v| v < 0.0).count();
    let fraction_negative = neg_count as f64 / n as f64;

    let quantile = |q: f64| -> f64 {
        let idx = ((n - 1) as f64 * q).round() as usize;
        diffs[idx.min(n - 1)]
    };

    PerBlockJoinReport {
        n,
        degenerate: false,
        p50: Some(quantile(0.50)),
        p90: Some(quantile(0.90)),
        p99: Some(quantile(0.99)),
        min: Some(diffs[0]),
        max: Some(diffs[n - 1]),
        fraction_negative: Some(fraction_negative),
    }
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct TxsPerBlockReport {
    pub n: usize,
    pub degenerate: bool,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub p10: Option<f64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub p50: Option<f64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub p90: Option<f64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub p99: Option<f64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub min: Option<usize>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub max: Option<usize>,
}

pub fn compute_txs_per_block(counts: &[usize]) -> TxsPerBlockReport {
    let n = counts.len();
    if n < 30 {
        return TxsPerBlockReport {
            n,
            degenerate: true,
            p10: None,
            p50: None,
            p90: None,
            p99: None,
            min: None,
            max: None,
        };
    }

    let mut sorted = counts.to_vec();
    sorted.sort_unstable();
    let quantile = |q: f64| -> f64 {
        let idx = ((n - 1) as f64 * q).round() as usize;
        sorted[idx.min(n - 1)] as f64
    };

    TxsPerBlockReport {
        n,
        degenerate: false,
        p10: Some(quantile(0.10)),
        p50: Some(quantile(0.50)),
        p90: Some(quantile(0.90)),
        p99: Some(quantile(0.99)),
        min: Some(sorted[0]),
        max: Some(sorted[n - 1]),
    }
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct LeadReport {
    pub n: usize,
    pub degenerate: bool,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub p10: Option<f64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub p50: Option<f64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub p90: Option<f64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub p99: Option<f64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub min: Option<f64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub max: Option<f64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub coverage: Option<f64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub fraction_negative: Option<f64>,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct LeadByTopicReport {
    pub v2_sync: LeadReport,
    pub v2_swap: LeadReport,
    pub v3_swap: LeadReport,
    pub v4_swap: LeadReport,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct NodeLogRecord {
    pub tx_hash: [u8; 32],
    pub recv_ns: u64,
    pub topic0: [u8; 32],
}

pub fn compute_lead_report_from_diffs(diffs: &[f64], total_logs: usize) -> LeadReport {
    let n = diffs.len();
    let coverage = if total_logs == 0 {
        None
    } else {
        Some(n as f64 / total_logs as f64)
    };

    if n < 30 {
        return LeadReport {
            n,
            degenerate: true,
            p10: None,
            p50: None,
            p90: None,
            p99: None,
            min: None,
            max: None,
            coverage,
            fraction_negative: None,
        };
    }

    let mut sorted = diffs.to_vec();
    sorted.sort_by(|a, b| a.partial_cmp(b).unwrap_or(std::cmp::Ordering::Equal));
    let neg_count = sorted.iter().filter(|&&v| v < 0.0).count();
    let fraction_negative = neg_count as f64 / n as f64;

    let quantile = |q: f64| -> f64 {
        let idx = ((n - 1) as f64 * q).round() as usize;
        sorted[idx.min(n - 1)]
    };

    LeadReport {
        n,
        degenerate: false,
        p10: Some(quantile(0.10)),
        p50: Some(quantile(0.50)),
        p90: Some(quantile(0.90)),
        p99: Some(quantile(0.99)),
        min: Some(sorted[0]),
        max: Some(sorted[n - 1]),
        coverage,
        fraction_negative: Some(fraction_negative),
    }
}

pub fn compute_lead_join(
    node_logs: &[NodeLogRecord],
    feed_tx_arrivals: &HashMap<[u8; 32], u64>,
) -> (LeadReport, LeadByTopicReport) {
    let topic_v2_sync = crate::event::decode_hex_exact::<32>(crate::event::TOPIC_V2_SYNC).unwrap();
    let topic_v2_swap = crate::event::decode_hex_exact::<32>(crate::event::TOPIC_V2_SWAP).unwrap();
    let topic_v3_swap = crate::event::decode_hex_exact::<32>(crate::event::TOPIC_V3_SWAP).unwrap();
    let topic_v3_swap_var =
        crate::event::decode_hex_exact::<32>(crate::event::TOPIC_V3_SWAP_VARIANT).unwrap();
    let topic_v4_swap = crate::event::decode_hex_exact::<32>(crate::event::TOPIC_V4_SWAP).unwrap();

    let mut overall_diffs = Vec::new();
    let mut v2_sync_diffs = Vec::new();
    let mut v2_swap_diffs = Vec::new();
    let mut v3_swap_diffs = Vec::new();
    let mut v4_swap_diffs = Vec::new();

    let mut v2_sync_total = 0usize;
    let mut v2_swap_total = 0usize;
    let mut v3_swap_total = 0usize;
    let mut v4_swap_total = 0usize;

    for log in node_logs {
        let is_v2_sync = log.topic0 == topic_v2_sync;
        let is_v2_swap = log.topic0 == topic_v2_swap;
        let is_v3_swap = log.topic0 == topic_v3_swap || log.topic0 == topic_v3_swap_var;
        let is_v4_swap = log.topic0 == topic_v4_swap;

        if is_v2_sync {
            v2_sync_total += 1;
        } else if is_v2_swap {
            v2_swap_total += 1;
        } else if is_v3_swap {
            v3_swap_total += 1;
        } else if is_v4_swap {
            v4_swap_total += 1;
        }

        if let Some(&feed_recv) = feed_tx_arrivals.get(&log.tx_hash) {
            let diff_ms = (log.recv_ns as i64 - feed_recv as i64) as f64 / 1_000_000.0;
            overall_diffs.push(diff_ms);

            if is_v2_sync {
                v2_sync_diffs.push(diff_ms);
            } else if is_v2_swap {
                v2_swap_diffs.push(diff_ms);
            } else if is_v3_swap {
                v3_swap_diffs.push(diff_ms);
            } else if is_v4_swap {
                v4_swap_diffs.push(diff_ms);
            }
        }
    }

    let overall = compute_lead_report_from_diffs(&overall_diffs, node_logs.len());
    let by_topic = LeadByTopicReport {
        v2_sync: compute_lead_report_from_diffs(&v2_sync_diffs, v2_sync_total),
        v2_swap: compute_lead_report_from_diffs(&v2_swap_diffs, v2_swap_total),
        v3_swap: compute_lead_report_from_diffs(&v3_swap_diffs, v3_swap_total),
        v4_swap: compute_lead_report_from_diffs(&v4_swap_diffs, v4_swap_total),
    };

    (overall, by_topic)
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct FeedGap {
    pub from_seq: u64,
    pub to_seq: u64,
    pub missing: u64,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq, Default)]
pub struct BlockContinuityReport {
    pub min_seq: Option<u64>,
    pub max_seq: Option<u64>,
    pub gap_count: u64,
    pub missing_blocks: u64,
    pub out_of_order_count: u64,
    pub gaps: Vec<FeedGap>,
}

#[derive(Debug)]
pub struct FeedGapTracker {
    pub min_seq: Option<u64>,
    pub max_seq: Option<u64>,
    pub prev_seq: Option<u64>,
    pub gap_count: u64,
    pub missing_blocks: u64,
    pub out_of_order_count: u64,
    pub gaps: Vec<FeedGap>,
}

impl Default for FeedGapTracker {
    fn default() -> Self {
        Self::new()
    }
}

impl FeedGapTracker {
    pub fn new() -> Self {
        Self {
            min_seq: None,
            max_seq: None,
            prev_seq: None,
            gap_count: 0,
            missing_blocks: 0,
            out_of_order_count: 0,
            gaps: Vec::new(),
        }
    }

    pub fn record_seq(&mut self, seq: u64) {
        if self.min_seq.is_none() {
            self.min_seq = Some(seq);
            self.max_seq = Some(seq);
            self.prev_seq = Some(seq);
            return;
        }

        let prev = self.prev_seq.unwrap();
        if seq == prev + 1 {
            self.prev_seq = Some(seq);
            self.max_seq = Some(self.max_seq.unwrap().max(seq));
        } else if seq > prev + 1 {
            let missing = seq - prev - 1;
            self.gap_count += 1;
            self.missing_blocks += missing;
            if self.gaps.len() < 100 {
                self.gaps.push(FeedGap {
                    from_seq: prev,
                    to_seq: seq,
                    missing,
                });
            }
            self.prev_seq = Some(seq);
            self.max_seq = Some(self.max_seq.unwrap().max(seq));
        } else {
            self.out_of_order_count += 1;
        }
    }

    pub fn to_report(&self) -> BlockContinuityReport {
        BlockContinuityReport {
            min_seq: self.min_seq,
            max_seq: self.max_seq,
            gap_count: self.gap_count,
            missing_blocks: self.missing_blocks,
            out_of_order_count: self.out_of_order_count,
            gaps: self.gaps.clone(),
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct CorePinInfo {
    pub requested: Option<usize>,
    pub applied: Option<usize>,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct CoresPinnedReport {
    pub node: CorePinInfo,
    pub feed: CorePinInfo,
    pub writer: CorePinInfo,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct RunMetadataReport {
    pub start_utc: String,
    pub end_utc: String,
    pub duration_s: f64,
    pub node_start_block: Option<u64>,
    pub cores_pinned: CoresPinnedReport,
    pub crate_version: String,
    pub git_commit: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct SummaryReport {
    pub counts: CountsReport,
    pub parse_ns: ParseNsReport,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub feed_frame_compressed_bytes: Option<ParseNsDistribution>,
    pub node_first_log_minus_feed_ms: PerBlockJoinReport,
    pub block_continuity: BlockContinuityReport,
    pub run_metadata: RunMetadataReport,
    pub feed_decode_ns: ParseNsDistribution,
    pub txs_per_block: TxsPerBlockReport,
    pub decode_errors: u64,
    pub unsupported_kinds: HashMap<u8, u64>,
    pub lead_ms: LeadReport,
    pub lead_ms_by_topic: LeadByTopicReport,
}

#[derive(Clone)]
pub struct LiveCounters {
    pub node_logs: Arc<AtomicU64>,
    pub node_frames: Arc<AtomicU64>,
    pub feed_frames: Arc<AtomicU64>,
    pub feed_msgs: Arc<AtomicU64>,
    pub feed_other: Arc<AtomicU64>,
    pub parse_errors_node: Arc<AtomicU64>,
    pub parse_errors_feed: Arc<AtomicU64>,
    pub dropped: Arc<AtomicU64>,
    pub reconnects_node: Arc<AtomicU64>,
    pub reconnects_feed: Arc<AtomicU64>,
    pub node_start_block: Arc<AtomicU64>,
    pub node_sub_acked: Arc<AtomicBool>,
    pub feed_txs: Arc<AtomicU64>,
    pub feed_decode_errors: Arc<AtomicU64>,
    pub feed_unsupported_kinds: Arc<[AtomicU64; 256]>,
}

impl Default for LiveCounters {
    fn default() -> Self {
        Self {
            node_logs: Arc::new(AtomicU64::new(0)),
            node_frames: Arc::new(AtomicU64::new(0)),
            feed_frames: Arc::new(AtomicU64::new(0)),
            feed_msgs: Arc::new(AtomicU64::new(0)),
            feed_other: Arc::new(AtomicU64::new(0)),
            parse_errors_node: Arc::new(AtomicU64::new(0)),
            parse_errors_feed: Arc::new(AtomicU64::new(0)),
            dropped: Arc::new(AtomicU64::new(0)),
            reconnects_node: Arc::new(AtomicU64::new(0)),
            reconnects_feed: Arc::new(AtomicU64::new(0)),
            node_start_block: Arc::new(AtomicU64::new(0)),
            node_sub_acked: Arc::new(AtomicBool::new(false)),
            feed_txs: Arc::new(AtomicU64::new(0)),
            feed_decode_errors: Arc::new(AtomicU64::new(0)),
            feed_unsupported_kinds: Arc::new(std::array::from_fn(|_| AtomicU64::new(0))),
        }
    }
}

pub struct StatsCollector {
    pub node_hist: Histogram<u64>,
    pub feed_hist: Histogram<u64>,
    pub feed_decode_hist: Histogram<u64>,
    pub feed_compressed_bytes_hist: Histogram<u64>,
    pub feed_arrivals: HashMap<u64, u64>,
    pub node_first_log: HashMap<u64, u64>,
    pub feed_gap_tracker: FeedGapTracker,
    pub node_head0_block: Option<u64>,
    pub feed_tx_arrivals: HashMap<[u8; 32], u64>,
    pub node_logs: Vec<NodeLogRecord>,
    pub block_tx_counts: HashMap<u64, usize>,
    pub feed_blocks: Vec<u64>,
}

impl Default for StatsCollector {
    fn default() -> Self {
        Self::new()
    }
}

impl StatsCollector {
    pub fn new() -> Self {
        Self {
            node_hist: Histogram::new_with_bounds(1, 10_000_000_000, 3)
                .expect("valid histogram bounds"),
            feed_hist: Histogram::new_with_bounds(1, 10_000_000_000, 3)
                .expect("valid histogram bounds"),
            feed_decode_hist: Histogram::new_with_bounds(1, 10_000_000_000, 3)
                .expect("valid histogram bounds"),
            feed_compressed_bytes_hist: Histogram::new_with_bounds(1, 100_000_000, 3)
                .expect("valid histogram bounds"),
            feed_arrivals: HashMap::new(),
            node_first_log: HashMap::new(),
            feed_gap_tracker: FeedGapTracker::new(),
            node_head0_block: None,
            feed_tx_arrivals: HashMap::new(),
            node_logs: Vec::new(),
            block_tx_counts: HashMap::new(),
            feed_blocks: Vec::new(),
        }
    }

    pub fn record_event(&mut self, event: &HotpathEvent) {
        match event {
            HotpathEvent::NodeLog(log) => {
                let parse_ns = log.parsed_ns.saturating_sub(log.recv_ns).max(1);
                let _ = self.node_hist.record(parse_ns);
                self.node_first_log
                    .entry(log.block)
                    .and_modify(|first| *first = (*first).min(log.recv_ns))
                    .or_insert(log.recv_ns);
                self.node_logs.push(NodeLogRecord {
                    tx_hash: log.tx_hash,
                    recv_ns: log.recv_ns,
                    topic0: log.topic0,
                });
            }
            HotpathEvent::NodeFullLog(log) => {
                let parse_ns = log.parsed_ns.saturating_sub(log.recv_ns).max(1);
                let _ = self.node_hist.record(parse_ns);
                self.node_first_log
                    .entry(log.block)
                    .and_modify(|first| *first = (*first).min(log.recv_ns))
                    .or_insert(log.recv_ns);
                self.node_logs.push(NodeLogRecord {
                    tx_hash: log.tx_hash,
                    recv_ns: log.recv_ns,
                    topic0: log.topic0,
                });
            }
            HotpathEvent::FeedMsg(msg) => {
                let parse_ns = msg.parsed_ns.saturating_sub(msg.recv_ns).max(1);
                let _ = self.feed_hist.record(parse_ns);
                let _ = self.feed_decode_hist.record(parse_ns);
                if let Some(bytes) = msg.frame_compressed_bytes {
                    let _ = self.feed_compressed_bytes_hist.record(bytes.max(1));
                }
                self.feed_arrivals.entry(msg.seq).or_insert(msg.recv_ns);
                self.feed_gap_tracker.record_seq(msg.seq);
                self.feed_blocks.push(msg.seq);
            }
            HotpathEvent::FeedTx(tx) => {
                self.feed_tx_arrivals.entry(tx.tx_hash).or_insert(tx.recv_ns);
                *self.block_tx_counts.entry(tx.seq).or_insert(0) += 1;
            }
            HotpathEvent::NodeHead0(head) => {
                if self.node_head0_block.is_none() {
                    self.node_head0_block = Some(head.block);
                }
            }
            HotpathEvent::Reconnect { .. } => {}
            HotpathEvent::ParseError { .. } => {}
        }
    }

    pub fn build_summary(
        &self,
        counters: &LiveCounters,
        start_utc: String,
        end_utc: String,
        duration_s: f64,
        cores_pinned: CoresPinnedReport,
    ) -> SummaryReport {
        let counts = CountsReport {
            node_logs: counters.node_logs.load(Ordering::Relaxed),
            node_frames: counters.node_frames.load(Ordering::Relaxed),
            feed_frames: counters.feed_frames.load(Ordering::Relaxed),
            feed_msgs: counters.feed_msgs.load(Ordering::Relaxed),
            feed_other: counters.feed_other.load(Ordering::Relaxed),
            parse_errors: SourceCount {
                node: counters.parse_errors_node.load(Ordering::Relaxed),
                feed: counters.parse_errors_feed.load(Ordering::Relaxed),
            },
            dropped: counters.dropped.load(Ordering::Relaxed),
            reconnects: SourceCount {
                node: counters.reconnects_node.load(Ordering::Relaxed),
                feed: counters.reconnects_feed.load(Ordering::Relaxed),
            },
            feed_txs: counters.feed_txs.load(Ordering::Relaxed),
        };

        let parse_ns = ParseNsReport {
            node: compute_parse_ns_distribution(&self.node_hist),
            feed: compute_parse_ns_distribution(&self.feed_hist),
        };

        let feed_decode_ns = compute_parse_ns_distribution(&self.feed_decode_hist);

        let mut seen_blocks = std::collections::HashSet::new();
        let mut block_counts = Vec::new();
        for &b in &self.feed_blocks {
            if seen_blocks.insert(b) {
                let count = self.block_tx_counts.get(&b).copied().unwrap_or(0);
                block_counts.push(count);
            }
        }
        let txs_per_block = compute_txs_per_block(&block_counts);

        let decode_errors = counters.feed_decode_errors.load(Ordering::Relaxed);
        let mut unsupported_kinds = HashMap::new();
        for (k, c) in counters.feed_unsupported_kinds.iter().enumerate() {
            let val = c.load(Ordering::Relaxed);
            if val > 0 {
                unsupported_kinds.insert(k as u8, val);
            }
        }

        let (lead_ms, lead_ms_by_topic) =
            compute_lead_join(&self.node_logs, &self.feed_tx_arrivals);

        let join = compute_per_block_join(&self.feed_arrivals, &self.node_first_log);
        let continuity = self.feed_gap_tracker.to_report();

        let recorded_head = counters.node_start_block.load(Ordering::Relaxed);
        let start_blk = if recorded_head > 0 {
            Some(recorded_head)
        } else {
            self.node_head0_block
        };

        let git_commit = option_env!("GIT_COMMIT").map(|s| s.to_string());

        let metadata = RunMetadataReport {
            start_utc,
            end_utc,
            duration_s,
            node_start_block: start_blk,
            cores_pinned,
            crate_version: env!("CARGO_PKG_VERSION").to_string(),
            git_commit,
        };

        let feed_frame_compressed_bytes = if !self.feed_compressed_bytes_hist.is_empty() {
            Some(compute_parse_ns_distribution(&self.feed_compressed_bytes_hist))
        } else {
            None
        };

        SummaryReport {
            counts,
            parse_ns,
            feed_frame_compressed_bytes,
            node_first_log_minus_feed_ms: join,
            block_continuity: continuity,
            run_metadata: metadata,
            feed_decode_ns,
            txs_per_block,
            decode_errors,
            unsupported_kinds,
            lead_ms,
            lead_ms_by_topic,
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_parse_ns_distribution_degenerate() {
        let mut hist = Histogram::<u64>::new_with_bounds(1, 10_000_000_000, 3).unwrap();
        for _ in 0..29 {
            hist.record(1000).unwrap();
        }
        let dist = compute_parse_ns_distribution(&hist);
        assert!(dist.degenerate);
        assert_eq!(dist.n, 29);
        assert!(dist.p50.is_none());
    }

    #[test]
    fn test_parse_ns_distribution_non_degenerate() {
        let mut hist = Histogram::<u64>::new_with_bounds(1, 10_000_000_000, 3).unwrap();
        for i in 1..=100 {
            hist.record(i * 10).unwrap();
        }
        let dist = compute_parse_ns_distribution(&hist);
        assert!(!dist.degenerate);
        assert_eq!(dist.n, 100);
        assert!(dist.p50.is_some());
        assert!(dist.p90.is_some());
        assert!(dist.p99.is_some());
        assert!(dist.p999.is_some());
        assert_eq!(dist.max, Some(1000));
    }

    #[test]
    fn test_per_block_join_degenerate() {
        let mut feed = HashMap::new();
        let mut node = HashMap::new();
        for i in 0..15 {
            feed.insert(i, 1000);
            node.insert(i, 2000);
        }
        let join = compute_per_block_join(&feed, &node);
        assert!(join.degenerate);
        assert_eq!(join.n, 15);
        assert!(join.p50.is_none());
    }

    #[test]
    fn test_per_block_join_calculation() {
        let mut feed = HashMap::new();
        let mut node = HashMap::new();
        for i in 0..50 {
            feed.insert(i, 1_000_000_000);
            // node arrives 10ms later
            node.insert(i, 1_010_000_000);
        }
        let join = compute_per_block_join(&feed, &node);
        assert!(!join.degenerate);
        assert_eq!(join.n, 50);
        assert_eq!(join.fraction_negative, Some(0.0));
        let p50 = join.p50.unwrap();
        assert!((p50 - 10.0).abs() < 1e-4);
    }

    #[test]
    fn test_feed_gap_tracker() {
        let mut tracker = FeedGapTracker::new();
        tracker.record_seq(100);
        tracker.record_seq(101);
        tracker.record_seq(104); // missing 102, 103 (missing 2)
        tracker.record_seq(105);

        let report = tracker.to_report();
        assert_eq!(report.min_seq, Some(100));
        assert_eq!(report.max_seq, Some(105));
        assert_eq!(report.gap_count, 1);
        assert_eq!(report.missing_blocks, 2);
        assert_eq!(report.gaps.len(), 1);
        assert_eq!(report.gaps[0].from_seq, 101);
        assert_eq!(report.gaps[0].to_seq, 104);
        assert_eq!(report.gaps[0].missing, 2);
    }

    #[test]
    fn test_txs_per_block_degenerate() {
        let counts: Vec<usize> = vec![1, 2, 3];
        let rep = compute_txs_per_block(&counts);
        assert!(rep.degenerate);
        assert_eq!(rep.n, 3);
        assert!(rep.p50.is_none());
    }

    #[test]
    fn test_txs_per_block_calculation() {
        let counts: Vec<usize> = (1..=100).collect();
        let rep = compute_txs_per_block(&counts);
        assert!(!rep.degenerate);
        assert_eq!(rep.n, 100);
        assert_eq!(rep.min, Some(1));
        assert_eq!(rep.max, Some(100));
        assert_eq!(rep.p50, Some(51.0));
        assert_eq!(rep.p10, Some(11.0));
        assert_eq!(rep.p90, Some(90.0));
        assert_eq!(rep.p99, Some(99.0));
    }

    #[test]
    fn test_lead_join_degenerate() {
        let mut arrivals = HashMap::new();
        let mut node_logs = Vec::new();
        for i in 0..10u8 {
            let mut hash = [0u8; 32];
            hash[0] = i;
            arrivals.insert(hash, 1_000_000_000);
            node_logs.push(NodeLogRecord {
                tx_hash: hash,
                recv_ns: 1_020_000_000,
                topic0: [0u8; 32],
            });
        }
        let (overall, _) = compute_lead_join(&node_logs, &arrivals);
        assert!(overall.degenerate);
        assert_eq!(overall.n, 10);
        assert_eq!(overall.coverage, Some(1.0));
        assert!(overall.p50.is_none());
    }

    #[test]
    fn test_lead_join_with_missing_and_negative() {
        let mut arrivals = HashMap::new();
        let mut node_logs = Vec::new();

        // 40 matching logs: 30 positive (+15ms), 10 negative (-5ms)
        for i in 0..40u8 {
            let mut hash = [0u8; 32];
            hash[0] = i;
            arrivals.insert(hash, 1_000_000_000);

            let node_recv = if i < 10 {
                // Negative lead: node arrived 5ms BEFORE feed
                995_000_000
            } else {
                // Positive lead: node arrived 15ms AFTER feed
                1_015_000_000
            };

            node_logs.push(NodeLogRecord {
                tx_hash: hash,
                recv_ns: node_recv,
                topic0: [0u8; 32],
            });
        }

        // 10 missing logs: tx_hash not in feed
        for i in 40..50u8 {
            let mut hash = [0u8; 32];
            hash[0] = i;
            node_logs.push(NodeLogRecord {
                tx_hash: hash,
                recv_ns: 1_015_000_000,
                topic0: [0u8; 32],
            });
        }

        let (overall, _) = compute_lead_join(&node_logs, &arrivals);
        assert!(!overall.degenerate);
        assert_eq!(overall.n, 40); // 40 matched
        assert_eq!(overall.coverage, Some(40.0 / 50.0)); // 0.8 coverage
        assert_eq!(overall.fraction_negative, Some(10.0 / 40.0)); // 0.25 negative
        assert_eq!(overall.min, Some(-5.0));
        assert_eq!(overall.max, Some(15.0));
        assert_eq!(overall.p50, Some(15.0));
    }

    #[test]
    fn test_lead_join_by_topic() {
        let topic_v2_sync = crate::event::decode_hex_exact::<32>(crate::event::TOPIC_V2_SYNC).unwrap();
        let topic_v3_swap = crate::event::decode_hex_exact::<32>(crate::event::TOPIC_V3_SWAP).unwrap();

        let mut arrivals = HashMap::new();
        let mut node_logs = Vec::new();

        // 35 V2 Sync logs
        for i in 0..35u8 {
            let mut hash = [0u8; 32];
            hash[0] = i;
            arrivals.insert(hash, 1_000_000_000);
            node_logs.push(NodeLogRecord {
                tx_hash: hash,
                recv_ns: 1_010_000_000, // +10ms
                topic0: topic_v2_sync,
            });
        }

        // 10 V3 Swap logs (n < 30 -> degenerate)
        for i in 35..45u8 {
            let mut hash = [0u8; 32];
            hash[0] = i;
            arrivals.insert(hash, 1_000_000_000);
            node_logs.push(NodeLogRecord {
                tx_hash: hash,
                recv_ns: 1_020_000_000, // +20ms
                topic0: topic_v3_swap,
            });
        }

        let (overall, by_topic) = compute_lead_join(&node_logs, &arrivals);
        assert!(!overall.degenerate);
        assert_eq!(overall.n, 45);

        assert!(!by_topic.v2_sync.degenerate);
        assert_eq!(by_topic.v2_sync.n, 35);
        assert_eq!(by_topic.v2_sync.p50, Some(10.0));

        assert!(by_topic.v3_swap.degenerate, "V3 Swap with 10 logs must be degenerate");
        assert_eq!(by_topic.v3_swap.n, 10);
        assert!(by_topic.v3_swap.p50.is_none());

        assert!(by_topic.v2_swap.degenerate);
        assert_eq!(by_topic.v2_swap.n, 0);

        assert!(by_topic.v4_swap.degenerate);
        assert_eq!(by_topic.v4_swap.n, 0);
    }
}
