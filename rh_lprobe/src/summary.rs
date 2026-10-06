use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ProbeRecord {
    pub sequence_number: u64,
    pub sequence_offset: i64,
    pub trigger_block: u64,
    pub feed_arrival_ns: u64,
    pub feed_arrival_utc: String,
    pub target_delay_ms: u64,
    pub actual_delay_ns: i64,
    pub send_start_mono_ns: u64,
    pub bytes_written_ns: u64,
    pub http_response_ns: u64,
    pub http_status: u16,
    pub response_classification: String,
    pub tx_hash: String,
    pub nonce: u64,
    pub gas_limit: u64,
    pub max_fee_per_gas: u128,
    pub max_priority_fee_per_gas: u128,
    pub dry_run: bool,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub raw_tx_hex: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub sequencer_response_body: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub landed_block: Option<u64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub k: Option<i64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub transaction_index: Option<u64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub block_tx_count: Option<u64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub gas_used: Option<u64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub effective_gas_price: Option<u128>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub actual_fee_wei: Option<u128>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub next_block_feed_arrival_ns: Option<u64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub next_next_block_feed_arrival_ns: Option<u64>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct DelayBucketStats {
    pub delay_ms: u64,
    pub n: usize,
    pub k_distribution: BTreeMap<i64, usize>,
    pub tx_index_min: Option<u64>,
    pub tx_index_max: Option<u64>,
    pub tx_index_p50: Option<f64>,
    pub actual_delay_ns_min: Option<i64>,
    pub actual_delay_ns_max: Option<i64>,
    pub actual_delay_ns_p50: Option<f64>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct RunSummary {
    pub total_probes_sent: usize,
    pub total_probes_landed: usize,
    pub total_fee_wei: u128,
    pub total_fee_eth: f64,
    pub delay_buckets: Vec<DelayBucketStats>,
    pub conclusion: String,
}

pub fn generate_summary(records: &[ProbeRecord]) -> RunSummary {
    let mut buckets_map: BTreeMap<u64, Vec<&ProbeRecord>> = BTreeMap::new();
    let mut total_fee_wei = 0u128;
    let mut total_landed = 0usize;

    for r in records {
        buckets_map.entry(r.target_delay_ms).or_default().push(r);
        if let Some(fee) = r.actual_fee_wei {
            total_fee_wei += fee;
        }
        if r.landed_block.is_some() {
            total_landed += 1;
        }
    }

    let mut delay_buckets = Vec::new();

    for (delay_ms, recs) in buckets_map {
        let n = recs.len();
        let mut k_dist = BTreeMap::new();
        let mut tx_indices = Vec::new();
        let mut actual_delays = Vec::new();

        for r in recs {
            if let Some(k_val) = r.k {
                *k_dist.entry(k_val).or_insert(0usize) += 1;
            }
            if let Some(idx) = r.transaction_index {
                tx_indices.push(idx);
            }
            actual_delays.push(r.actual_delay_ns);
        }

        tx_indices.sort_unstable();
        actual_delays.sort_unstable();

        let tx_index_min = tx_indices.first().copied();
        let tx_index_max = tx_indices.last().copied();
        let tx_index_p50 = percentile_u64(&tx_indices, 0.5);

        let actual_delay_ns_min = actual_delays.first().copied();
        let actual_delay_ns_max = actual_delays.last().copied();
        let actual_delay_ns_p50 = percentile_i64(&actual_delays, 0.5);

        delay_buckets.push(DelayBucketStats {
            delay_ms,
            n,
            k_distribution: k_dist,
            tx_index_min,
            tx_index_max,
            tx_index_p50,
            actual_delay_ns_min,
            actual_delay_ns_max,
            actual_delay_ns_p50,
        });
    }

    let total_fee_eth = (total_fee_wei as f64) / 1e18;

    // Assembled dynamic conclusion strictly constructed from numerical observations
    let mut conclusion_lines = Vec::new();
    conclusion_lines.push(format!(
        "Sent {} probes, landed {} with total fee {} wei ({:.6} ETH).",
        records.len(),
        total_landed,
        total_fee_wei,
        total_fee_eth
    ));
    for b in &delay_buckets {
        let k_str: Vec<String> = b
            .k_distribution
            .iter()
            .map(|(k, count)| format!("k={}: {}/{}", k, count, b.n))
            .collect();
        let idx_str = match (b.tx_index_min, b.tx_index_p50, b.tx_index_max) {
            (Some(min), Some(p50), Some(max)) => format!("tx_idx min={}/p50={:.1}/max={}", min, p50, max),
            _ => "tx_idx N/A".to_string(),
        };
        conclusion_lines.push(format!(
            "delay {} ms (n={}): [{}] {}",
            b.delay_ms,
            b.n,
            k_str.join(", "),
            idx_str
        ));
    }

    RunSummary {
        total_probes_sent: records.len(),
        total_probes_landed: total_landed,
        total_fee_wei,
        total_fee_eth,
        delay_buckets,
        conclusion: conclusion_lines.join(" | "),
    }
}

fn percentile_u64(sorted: &[u64], p: f64) -> Option<f64> {
    if sorted.is_empty() {
        return None;
    }
    if sorted.len() == 1 {
        return Some(sorted[0] as f64);
    }
    if (p - 0.5).abs() < 1e-6 {
        let mid = sorted.len() / 2;
        if sorted.len() % 2 == 1 {
            return Some(sorted[mid] as f64);
        } else {
            return Some((sorted[mid - 1] as f64 + sorted[mid] as f64) / 2.0);
        }
    }
    let idx = ((sorted.len() - 1) as f64 * p).round() as usize;
    Some(sorted[idx] as f64)
}

fn percentile_i64(sorted: &[i64], p: f64) -> Option<f64> {
    if sorted.is_empty() {
        return None;
    }
    if sorted.len() == 1 {
        return Some(sorted[0] as f64);
    }
    if (p - 0.5).abs() < 1e-6 {
        let mid = sorted.len() / 2;
        if sorted.len() % 2 == 1 {
            return Some(sorted[mid] as f64);
        } else {
            return Some((sorted[mid - 1] as f64 + sorted[mid] as f64) / 2.0);
        }
    }
    let idx = ((sorted.len() - 1) as f64 * p).round() as usize;
    Some(sorted[idx] as f64)
}
