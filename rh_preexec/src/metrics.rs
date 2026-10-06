use crate::engine::{BlockSimReport, PredictedLog, TxSimOutcome, TxSimReport};
use alloy_primitives::hex;
use serde::{Deserialize, Serialize};
use std::collections::{HashMap, HashSet};

#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct ActualNodeLog {
    pub recv_ns: u64,
    pub block: u64,
    pub tx_hash: [u8; 32],
    pub log_index: u64,
    pub address: [u8; 20],
    pub topic0: [u8; 32],
    pub topics: Vec<[u8; 32]>,
    pub data: Vec<u8>,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct TopicStats {
    pub total: u64,
    pub matched: u64,
    pub mismatched: u64,
    pub match_rate_pct: f64,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct LatencyDistribution {
    pub count: usize,
    pub min_us: f64,
    pub max_us: f64,
    pub p50_us: f64,
    pub p90_us: f64,
    pub p99_us: f64,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct LeadDistribution {
    pub count: usize,
    pub min_ms: f64,
    pub max_ms: f64,
    pub p10_ms: f64,
    pub p50_ms: f64,
    pub p90_ms: f64,
    pub p99_ms: f64,
    pub positive_count: usize,
    pub positive_ratio_pct: f64,
}

#[derive(Clone, Debug, Default, Serialize, Deserialize)]
pub struct MissingBreakdown {
    pub missing_tx_reverted: usize,
    pub missing_tx_succeeded_no_logs: usize,
    pub missing_tx_succeeded_diff_logs: usize,
    pub missing_tx_halted: usize,
    pub missing_tx_not_in_feed: usize,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct MetricsSummary {
    pub total_simulated_blocks: usize,
    pub total_simulated_txs: usize,
    pub total_predicted_watchlist_logs: usize,
    pub total_node_watchlist_logs: usize,
    pub matched_logs: usize,
    pub mismatched_logs: usize,
    pub mismatch_classification: HashMap<String, usize>,
    pub match_rate_pct: f64,
    pub by_topic: HashMap<String, TopicStats>,
    pub sim_latency_all: LatencyDistribution,
    pub sim_latency_warm: LatencyDistribution,
    pub sim_latency_cold: LatencyDistribution,
    pub rpc_miss_count_total: u64,
    pub lead_after_sim_ms: LeadDistribution,
    pub unsupported_precompile_calls: HashMap<String, u64>,
    pub unsupported_opcode_counts: HashMap<String, u64>,
    pub stale_cache_incidents: u64,
    pub txs_with_stale_slot_reads_count: usize,
    pub missing_breakdown: MissingBreakdown,
    pub revert_reasons_missing_in_sim: HashMap<String, usize>,
    pub state_source_effective: String,
    pub trace_failures_count: u64,
    pub skipped_parent_not_ready: usize,
    pub skipped_backlog_blocks: usize,
    pub parent_ready_lag_ms: LeadDistribution,
    pub verdict: String,
    pub verdict_detail: String,
}

#[derive(Default)]
pub struct MetricsAggregator {
    pub simulated_blocks: Vec<BlockSimReport>,
    pub predicted_logs_by_tx: HashMap<[u8; 32], Vec<PredictedLog>>,
    pub tx_reports_by_hash: HashMap<[u8; 32], TxSimReport>,
    pub node_logs_by_tx: HashMap<[u8; 32], Vec<ActualNodeLog>>,
    pub all_sim_latencies_us: Vec<f64>,
    pub warm_sim_latencies_us: Vec<f64>,
    pub cold_sim_latencies_us: Vec<f64>,
    pub lead_after_sim_samples_ms: Vec<f64>,
    pub total_rpc_misses: u64,
    pub unsupported_precompiles: HashMap<String, u64>,
    pub unsupported_opcodes: HashMap<String, u64>,
    pub stale_cache_incidents: u64,
    pub txs_with_stale_slot_reads: usize,
    pub state_source_effective: String,
    pub trace_failures_count: u64,
    pub skipped_parent_not_ready: usize,
    pub skipped_backlog_blocks: usize,
    pub parent_ready_lags_ms: Vec<f64>,
}

impl MetricsAggregator {
    pub fn new() -> Self {
        Self {
            state_source_effective: "rpc".to_string(),
            ..Default::default()
        }
    }

    pub fn record_skipped_parent_not_ready(&mut self) {
        self.skipped_parent_not_ready += 1;
    }

    pub fn record_skipped_backlog_block(&mut self) {
        self.skipped_backlog_blocks += 1;
    }


    pub fn record_block_report(&mut self, report: BlockSimReport) {
        self.total_rpc_misses += report.rpc_misses;

        for tx_rep in &report.tx_reports {
            let lat_us = (tx_rep.sim_latency_ns as f64) / 1000.0;
            self.all_sim_latencies_us.push(lat_us);

            if tx_rep.read_stale_slot {
                self.txs_with_stale_slot_reads += 1;
            }

            self.tx_reports_by_hash.insert(tx_rep.tx_hash, tx_rep.clone());

            if tx_rep.is_warm {
                self.warm_sim_latencies_us.push(lat_us);
            } else {
                self.cold_sim_latencies_us.push(lat_us);
            }

            if tx_rep.has_unsupported_precompile {
                for (addr, sel) in &tx_rep.unsupported_precompiles {
                    let key = format!("addr_0x{}_sel_0x{}", hex::encode(addr), hex::encode(sel));
                    *self.unsupported_precompiles.entry(key).or_insert(0) += 1;
                }
            }

            if !tx_rep.predicted_watchlist_logs.is_empty() {
                self.predicted_logs_by_tx
                    .entry(tx_rep.tx_hash)
                    .or_default()
                    .extend(tx_rep.predicted_watchlist_logs.clone());
            }
        }

        if let Some(lag_ns) = report.parent_ready_lag_ns {
            self.parent_ready_lags_ms.push((lag_ns as f64) / 1_000_000.0);
        }

        self.simulated_blocks.push(report);
    }


    pub fn record_node_log(&mut self, log: ActualNodeLog) {
        self.node_logs_by_tx
            .entry(log.tx_hash)
            .or_default()
            .push(log);
    }

    pub fn generate_summary(&self, stale_cache_incidents: u64) -> MetricsSummary {
        let mut matched = 0usize;
        let mut mismatched = 0usize;
        let mut mismatch_classes: HashMap<String, usize> = HashMap::new();
        let mut by_topic_counts: HashMap<String, (u64, u64)> = HashMap::new(); // (matched, mismatched)
        let mut lead_samples = self.lead_after_sim_samples_ms.clone();

        let mut missing_breakdown = MissingBreakdown::default();
        let mut revert_reasons_missing_in_sim: HashMap<String, usize> = HashMap::new();

        // Process all tx hashes that produced actual node logs
        let mut all_tx_hashes: HashSet<[u8; 32]> = self.node_logs_by_tx.keys().copied().collect();
        for tx in self.predicted_logs_by_tx.keys() {
            all_tx_hashes.insert(*tx);
        }

        let mut total_pred_count = 0usize;
        let mut total_node_count = 0usize;

        for tx_hash in all_tx_hashes {
            let node_logs = self.node_logs_by_tx.get(&tx_hash).cloned().unwrap_or_default();
            let sim_logs = self.predicted_logs_by_tx.get(&tx_hash).cloned().unwrap_or_default();

            total_node_count += node_logs.len();
            total_pred_count += sim_logs.len();

            let mut matched_sim_indices = HashSet::new();

            for node_log in &node_logs {
                let topic_hex = format!("0x{}", hex::encode(node_log.topic0));
                let mut found_match = false;

                for (s_idx, sim_log) in sim_logs.iter().enumerate() {
                    if matched_sim_indices.contains(&s_idx) {
                        continue;
                    }

                    if sim_log.address == node_log.address
                        && sim_log.topics == node_log.topics
                        && sim_log.data == node_log.data
                    {
                        found_match = true;
                        matched_sim_indices.insert(s_idx);

                        matched += 1;
                        let entry = by_topic_counts.entry(topic_hex.clone()).or_insert((0, 0));
                        entry.0 += 1;

                        let lead_ms =
                            (node_log.recv_ns as f64 - sim_log.sim_log_ready_ns as f64) / 1_000_000.0;
                        lead_samples.push(lead_ms);
                        break;
                    }
                }

                if !found_match {
                    mismatched += 1;
                    let entry = by_topic_counts.entry(topic_hex.clone()).or_insert((0, 0));
                    entry.1 += 1;

                    // Classify mismatch
                    let same_addr_sim = sim_logs.iter().find(|s| s.address == node_log.address);
                    if let Some(s) = same_addr_sim {
                        if s.topic0 == node_log.topic0 && s.data != node_log.data {
                            *mismatch_classes.entry("data_differs".to_string()).or_insert(0) += 1;
                        } else {
                            *mismatch_classes.entry("topics_differ".to_string()).or_insert(0) += 1;
                        }
                    } else if sim_logs.is_empty() {
                        *mismatch_classes.entry("missing_in_sim".to_string()).or_insert(0) += 1;
                    } else {
                        *mismatch_classes.entry("pool_mismatch".to_string()).or_insert(0) += 1;
                    }

                    // Diagnose missing_in_sim outcome for this watchlist log
                    if let Some(tx_rep) = self.tx_reports_by_hash.get(&node_log.tx_hash) {
                        match &tx_rep.outcome {
                            TxSimOutcome::Revert { reason } => {
                                missing_breakdown.missing_tx_reverted += 1;
                                *revert_reasons_missing_in_sim.entry(reason.clone()).or_insert(0) += 1;
                            }
                            TxSimOutcome::Halt { reason, is_out_of_gas } => {
                                missing_breakdown.missing_tx_halted += 1;
                                let tag = if *is_out_of_gas {
                                    "Halt(OutOfGas)".to_string()
                                } else {
                                    format!("Halt({})", reason)
                                };
                                *revert_reasons_missing_in_sim.entry(tag).or_insert(0) += 1;
                            }
                            TxSimOutcome::FailedToExecute { error } => {
                                missing_breakdown.missing_tx_reverted += 1;
                                *revert_reasons_missing_in_sim
                                    .entry(format!("FailedToExecute({})", error))
                                    .or_insert(0) += 1;
                            }
                            TxSimOutcome::Success => {
                                if tx_rep.predicted_watchlist_logs.is_empty() {
                                    missing_breakdown.missing_tx_succeeded_no_logs += 1;
                                } else {
                                    missing_breakdown.missing_tx_succeeded_diff_logs += 1;
                                }
                            }
                        }
                    } else {
                        missing_breakdown.missing_tx_not_in_feed += 1;
                    }
                }
            }

            // Any extra sim logs not matched with node logs
            for (s_idx, sim_log) in sim_logs.iter().enumerate() {
                if !matched_sim_indices.contains(&s_idx) {
                    mismatched += 1;
                    let topic_hex = format!("0x{}", hex::encode(sim_log.topic0));
                    let entry = by_topic_counts.entry(topic_hex).or_insert((0, 0));
                    entry.1 += 1;
                    *mismatch_classes.entry("extra_in_sim".to_string()).or_insert(0) += 1;
                }
            }
        }

        let total_compared = matched + mismatched;
        let match_rate_pct = if total_compared > 0 {
            (matched as f64 / total_compared as f64) * 100.0
        } else {
            0.0
        };

        let mut by_topic = HashMap::new();
        for (topic, (m, mm)) in by_topic_counts {
            let tot = m + mm;
            let rate = if tot > 0 {
                (m as f64 / tot as f64) * 100.0
            } else {
                0.0
            };
            by_topic.insert(
                topic,
                TopicStats {
                    total: tot,
                    matched: m,
                    mismatched: mm,
                    match_rate_pct: rate,
                },
            );
        }

        let lead_dist = compute_lead_distribution(&lead_samples);
        let parent_ready_lag_dist = compute_lead_distribution(&self.parent_ready_lags_ms);
        let sim_latency_all = compute_latency_distribution(&self.all_sim_latencies_us);
        let sim_latency_warm = compute_latency_distribution(&self.warm_sim_latencies_us);
        let sim_latency_cold = compute_latency_distribution(&self.cold_sim_latencies_us);

        let total_txs: usize = self
            .simulated_blocks
            .iter()
            .map(|b| b.tx_reports.len())
            .sum();

        // Anti-Fabrication verdict construction:
        // No hardcoded conclusion sentences. Every string is dynamically assembled from metrics.
        let (verdict, verdict_detail) = if total_compared < 30 {
            (
                "DEGENERATE".to_string(),
                format!(
                    "DEGENERATE: 样本量过小 (n = {} < 30 门限)，判据退化，不构成有效判定",
                    total_compared
                ),
            )
        } else {
            let p50 = lead_dist.p50_ms;
            let feasible = match_rate_pct >= 90.0 && p50 > 0.0;
            let status = if feasible {
                "FEASIBLE_POSITIVE"
            } else if match_rate_pct >= 70.0 {
                "MARGINAL"
            } else {
                "NOT_FEASIBLE_NEGATIVE"
            };

            let detail = format!(
                "状态: {}; 样本 n = {}; 匹配率: {:.2}% ({} / {}); 前置时间 lead_ms p50 = {:.2} ms (p10 = {:.2} ms, p90 = {:.2} ms); 父块就绪延迟 p50 = {:.2} ms; 跳过未就绪父块数: {}; 跳过积压块数: {}; 阈值差值: 匹配率 - 90% = {:+.2}%, p50 - 0ms = {:+.2} ms; 冷命中 RPC misses: {}; 读过时槽的交易数: {}; 缺失分解: 回滚={}, 成功无日志={}, 成功异日志={}, 未入feed={}",
                status,
                total_compared,
                match_rate_pct,
                matched,
                total_compared,
                p50,
                lead_dist.p10_ms,
                lead_dist.p90_ms,
                parent_ready_lag_dist.p50_ms,
                self.skipped_parent_not_ready,
                self.skipped_backlog_blocks,
                match_rate_pct - 90.0,
                p50,
                self.total_rpc_misses,
                self.txs_with_stale_slot_reads,
                missing_breakdown.missing_tx_reverted,
                missing_breakdown.missing_tx_succeeded_no_logs,
                missing_breakdown.missing_tx_succeeded_diff_logs,
                missing_breakdown.missing_tx_not_in_feed,
            );

            (status.to_string(), detail)
        };

        MetricsSummary {
            total_simulated_blocks: self.simulated_blocks.len(),
            total_simulated_txs: total_txs,
            total_predicted_watchlist_logs: total_pred_count,
            total_node_watchlist_logs: total_node_count,
            matched_logs: matched,
            mismatched_logs: mismatched,
            mismatch_classification: mismatch_classes,
            match_rate_pct,
            by_topic,
            sim_latency_all,
            sim_latency_warm,
            sim_latency_cold,
            rpc_miss_count_total: self.total_rpc_misses,
            lead_after_sim_ms: lead_dist,
            unsupported_precompile_calls: self.unsupported_precompiles.clone(),
            unsupported_opcode_counts: self.unsupported_opcodes.clone(),
            stale_cache_incidents,
            txs_with_stale_slot_reads_count: self.txs_with_stale_slot_reads,
            missing_breakdown,
            revert_reasons_missing_in_sim,
            state_source_effective: self.state_source_effective.clone(),
            trace_failures_count: self.trace_failures_count,
            skipped_parent_not_ready: self.skipped_parent_not_ready,
            skipped_backlog_blocks: self.skipped_backlog_blocks,
            parent_ready_lag_ms: parent_ready_lag_dist,
            verdict,
            verdict_detail,
        }
    }
}


fn compute_latency_distribution(samples: &[f64]) -> LatencyDistribution {
    if samples.is_empty() {
        return LatencyDistribution {
            count: 0,
            min_us: 0.0,
            max_us: 0.0,
            p50_us: 0.0,
            p90_us: 0.0,
            p99_us: 0.0,
        };
    }

    let mut sorted = samples.to_vec();
    sorted.sort_by(|a, b| a.partial_cmp(b).unwrap_or(std::cmp::Ordering::Equal));

    let count = sorted.len();
    let min_us = sorted[0];
    let max_us = sorted[count - 1];
    let p50_us = quantile(&sorted, 0.50);
    let p90_us = quantile(&sorted, 0.90);
    let p99_us = quantile(&sorted, 0.99);

    LatencyDistribution {
        count,
        min_us,
        max_us,
        p50_us,
        p90_us,
        p99_us,
    }
}

fn compute_lead_distribution(samples: &[f64]) -> LeadDistribution {
    if samples.is_empty() {
        return LeadDistribution {
            count: 0,
            min_ms: 0.0,
            max_ms: 0.0,
            p10_ms: 0.0,
            p50_ms: 0.0,
            p90_ms: 0.0,
            p99_ms: 0.0,
            positive_count: 0,
            positive_ratio_pct: 0.0,
        };
    }

    let mut sorted = samples.to_vec();
    sorted.sort_by(|a, b| a.partial_cmp(b).unwrap_or(std::cmp::Ordering::Equal));

    let count = sorted.len();
    let min_ms = sorted[0];
    let max_ms = sorted[count - 1];
    let p10_ms = quantile(&sorted, 0.10);
    let p50_ms = quantile(&sorted, 0.50);
    let p90_ms = quantile(&sorted, 0.90);
    let p99_ms = quantile(&sorted, 0.99);

    let positive_count = sorted.iter().filter(|&&x| x > 0.0).count();
    let positive_ratio_pct = (positive_count as f64 / count as f64) * 100.0;

    LeadDistribution {
        count,
        min_ms,
        max_ms,
        p10_ms,
        p50_ms,
        p90_ms,
        p99_ms,
        positive_count,
        positive_ratio_pct,
    }
}

fn quantile(sorted: &[f64], q: f64) -> f64 {
    if sorted.is_empty() {
        return 0.0;
    }
    let idx = ((sorted.len() as f64) * q).floor() as usize;
    sorted[idx.min(sorted.len() - 1)]
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_degenerate_when_n_less_than_30() {
        let agg = MetricsAggregator::new();
        let summary = agg.generate_summary(0);
        assert_eq!(summary.verdict, "DEGENERATE");
        assert!(summary.verdict_detail.contains("DEGENERATE"));
    }

    #[test]
    fn test_metrics_matching_and_lead() {
        let mut agg = MetricsAggregator::new();
        let tx_hash = [0x11; 32];
        let addr = [0x22; 20];
        let topic0 = [0x33; 32];
        let data = vec![1, 2, 3, 4];

        let pred = PredictedLog {
            tx_hash,
            log_index: 0,
            address: addr,
            topic0,
            topics: vec![topic0],
            data: data.clone(),
            sim_log_ready_ns: 10_000_000, // 10ms
        };

        // 35 matching pairs to exceed threshold of 30
        for i in 0..35 {
            let mut cur_hash = tx_hash;
            cur_hash[31] = i as u8;
            let mut cur_pred = pred.clone();
            cur_pred.tx_hash = cur_hash;

            let report = BlockSimReport {
                sequence_number: 100 + i as u64,
                l1_block_number: 26000000,
                timestamp: 1700000000,
                t_feed_recv_ns: 0,
                t_sim_done_ns: 10_000_000,
                total_sim_latency_ns: 10_000_000,
                parent_ready_lag_ns: Some(5_000_000),
                tx_reports: vec![crate::engine::TxSimReport {
                    tx_hash: cur_hash,
                    tx_index: 0,
                    caller: [0; 20],
                    to: Some(addr),
                    outcome: TxSimOutcome::Success,
                    success: true,
                    reverted: false,
                    halted: false,
                    is_out_of_gas: false,
                    gas_used: 50000,
                    sim_latency_ns: 1_000_000,
                    rpc_misses: 0,
                    is_warm: true,
                    read_stale_slot: false,
                    has_unsupported_precompile: false,
                    unsupported_precompiles: Vec::new(),
                    predicted_watchlist_logs: vec![cur_pred],
                }],
                rpc_misses: 0,
                touched_slots_invalidated: 0,
                touched_accounts: Vec::new(),
                touched_slots: Vec::new(),
            };

            agg.record_block_report(report);

            let node_log = ActualNodeLog {
                recv_ns: 25_000_000, // 25ms, lead = 15ms
                block: 100 + i as u64,
                tx_hash: cur_hash,
                log_index: 0,
                address: addr,
                topic0,
                topics: vec![topic0],
                data: data.clone(),
            };
            agg.record_node_log(node_log);
        }

        let summary = agg.generate_summary(0);
        assert_eq!(summary.matched_logs, 35);
        assert_eq!(summary.mismatched_logs, 0);
        assert_eq!(summary.match_rate_pct, 100.0);
        assert_eq!(summary.lead_after_sim_ms.p50_ms, 15.0);
        assert_eq!(summary.verdict, "FEASIBLE_POSITIVE");
    }

    #[test]
    fn test_diagnostics_missing_breakdown_and_revert_reasons() {
        let mut agg = MetricsAggregator::new();
        let addr = [0xaa; 20];
        let topic0 = [0xbb; 32];

        // 1. tx that reverted with reason "TRANSFER_FAILED"
        let hash_rev = [0x01; 32];
        let rep_rev = BlockSimReport {
            sequence_number: 200,
            l1_block_number: 26000000,
            timestamp: 1700000000,
            t_feed_recv_ns: 0,
            t_sim_done_ns: 1000,
            total_sim_latency_ns: 1000,
            parent_ready_lag_ns: None,
            tx_reports: vec![TxSimReport {
                tx_hash: hash_rev,
                tx_index: 0,
                caller: [0; 20],
                to: Some(addr),
                outcome: TxSimOutcome::Revert {
                    reason: "Error(\"TRANSFER_FAILED\")".to_string(),
                },
                success: false,
                reverted: true,
                halted: false,
                is_out_of_gas: false,
                gas_used: 21000,
                sim_latency_ns: 1000,
                rpc_misses: 0,
                is_warm: true,
                read_stale_slot: true, // test staleness tracking
                has_unsupported_precompile: false,
                unsupported_precompiles: Vec::new(),
                predicted_watchlist_logs: Vec::new(),
            }],
            rpc_misses: 0,
            touched_slots_invalidated: 0,
            touched_accounts: Vec::new(),
            touched_slots: Vec::new(),
        };

        agg.record_block_report(rep_rev);
        agg.record_node_log(ActualNodeLog {
            recv_ns: 2000,
            block: 200,
            tx_hash: hash_rev,
            log_index: 0,
            address: addr,
            topic0,
            topics: vec![topic0],
            data: vec![0x12],
        });

        // 2. tx not in feed at all
        let hash_not_in_feed = [0x02; 32];
        agg.record_node_log(ActualNodeLog {
            recv_ns: 2000,
            block: 200,
            tx_hash: hash_not_in_feed,
            log_index: 0,
            address: addr,
            topic0,
            topics: vec![topic0],
            data: vec![0x34],
        });

        let summary = agg.generate_summary(0);
        assert_eq!(summary.txs_with_stale_slot_reads_count, 1);
        assert_eq!(summary.missing_breakdown.missing_tx_reverted, 1);
        assert_eq!(summary.missing_breakdown.missing_tx_not_in_feed, 1);
        assert_eq!(
            summary.revert_reasons_missing_in_sim.get("Error(\"TRANSFER_FAILED\")"),
            Some(&1)
        );
    }
}
