use crate::compare::CompareStats;
use crate::types::MismatchEntry;
use serde::Serialize;
use std::collections::BTreeMap;
use std::fs::{create_dir_all, File};
use std::io::{BufWriter, Write};
use std::path::Path;

#[derive(Debug, Serialize)]
pub struct SummaryReport {
    pub logs_total: u64,
    pub logs_compared: u64,
    pub applied_matches: u64,
    pub applied_mismatches: u64,
    pub skip_reason_matches: u64,
    pub skip_reason_mismatches: u64,
    pub fee_or_liquidity_events: u64,
    pub signal_exact_matches: u64,
    pub signal_mismatches: u64,
    pub signals_detected: u64,
    pub signals_skipped_onchain_fee_untrusted: u64,
    pub signals_skipped_fee_unresolved: u64,
    pub v4_effective_fee_swap_log_applied: u64,
    pub total_signals_evaluated: u64,
    pub oracle_signals_total: u64,
    pub rust_signals_total: u64,
    pub rust_only_signals: u64,
    pub gate_outcome_matches: u64,
    pub gate_outcome_mismatches: u64,
    pub confusion_matrix: std::collections::BTreeMap<String, std::collections::BTreeMap<String, u64>>,
    pub estimate_field_matches: BTreeMap<String, u64>,
    pub estimate_field_totals: BTreeMap<String, u64>,
    pub order_exact_matches: u64,
    pub order_mismatches: u64,
    pub order_field_matches: BTreeMap<String, u64>,
    pub order_field_totals: BTreeMap<String, u64>,
    pub tape_miss_count: u64,
    pub mismatch_categories: BTreeMap<String, u64>,
    pub state_field_matches: BTreeMap<String, u64>,
    pub state_field_totals: BTreeMap<String, u64>,
}

impl From<&CompareStats> for SummaryReport {
    fn from(s: &CompareStats) -> Self {
        Self {
            logs_total: s.logs_total,
            logs_compared: s.logs_compared,
            applied_matches: s.applied_matches,
            applied_mismatches: s.applied_mismatches,
            skip_reason_matches: s.skip_reason_matches,
            skip_reason_mismatches: s.skip_reason_mismatches,
            fee_or_liquidity_events: s.fee_or_liquidity_events,
            signal_exact_matches: s.signal_exact_matches,
            signal_mismatches: s.signal_mismatches,
            signals_detected: s.signals_detected,
            signals_skipped_onchain_fee_untrusted: s.signals_skipped_onchain_fee_untrusted,
            signals_skipped_fee_unresolved: s.signals_skipped_fee_unresolved,
            v4_effective_fee_swap_log_applied: s.v4_effective_fee_swap_log_applied,
            total_signals_evaluated: s.total_signals_evaluated,
            oracle_signals_total: s.oracle_signals_total,
            rust_signals_total: s.rust_signals_total,
            rust_only_signals: s.rust_only_signals,
            gate_outcome_matches: s.gate_outcome_matches,
            gate_outcome_mismatches: s.gate_outcome_mismatches,
            confusion_matrix: s.confusion_matrix.clone(),
            estimate_field_matches: s.estimate_field_matches.iter().map(|(k, v)| (k.clone(), *v)).collect(),
            estimate_field_totals: s.estimate_field_totals.iter().map(|(k, v)| (k.clone(), *v)).collect(),
            order_exact_matches: s.order_exact_matches,
            order_mismatches: s.order_mismatches,
            order_field_matches: s.order_field_matches.iter().map(|(k, v)| (k.clone(), *v)).collect(),
            order_field_totals: s.order_field_totals.iter().map(|(k, v)| (k.clone(), *v)).collect(),
            tape_miss_count: s.tape_miss_count,
            mismatch_categories: s.mismatch_categories.iter().map(|(k, v)| (k.clone(), *v)).collect(),
            state_field_matches: s.state_field_matches.iter().map(|(k, v)| (k.clone(), *v)).collect(),
            state_field_totals: s.state_field_totals.iter().map(|(k, v)| (k.clone(), *v)).collect(),
        }
    }
}

pub fn write_reports(
    out_dir: &Path,
    stats: &CompareStats,
    mismatches: &[MismatchEntry],
) -> Result<(), String> {
    create_dir_all(out_dir).map_err(|e| format!("Failed to create output dir {}: {}", out_dir.display(), e))?;

    // 1. summary.json
    let summary_path = out_dir.join("summary.json");
    let summary_file = File::create(&summary_path)
        .map_err(|e| format!("Failed to create summary.json: {}", e))?;
    let summary_report = SummaryReport::from(stats);
    serde_json::to_writer_pretty(BufWriter::new(summary_file), &summary_report)
        .map_err(|e| format!("Failed to write summary.json: {}", e))?;

    // 2. mismatches.jsonl
    let mismatches_path = out_dir.join("mismatches.jsonl");
    let mismatches_file = File::create(&mismatches_path)
        .map_err(|e| format!("Failed to create mismatches.jsonl: {}", e))?;
    let mut writer = BufWriter::new(mismatches_file);
    for m in mismatches {
        let line = serde_json::to_string(m)
            .map_err(|e| format!("Failed to serialize mismatch: {}", e))?;
        writeln!(writer, "{}", line)
            .map_err(|e| format!("Failed to write to mismatches.jsonl: {}", e))?;
    }
    writer.flush().map_err(|e| format!("Failed to flush mismatches.jsonl: {}", e))?;

    Ok(())
}
