mod bench;
mod inspector;
mod reachability;
mod sample;
mod strict_db;

use bench::run_warm_benchmarks;
use reachability::{evaluate_sample_mode, ReachabilityResult};
use sample::{load_tx0_samples_from_gz, ExtractedSample, SwapCategory};
use serde::{Deserialize, Serialize};
use std::collections::{BTreeMap, HashMap};
use std::fs::File;
use std::io::Write;
use std::path::PathBuf;

#[derive(Debug, Serialize, Deserialize)]
pub struct ManifestSummary {
    pub total_extracted_tx0: usize,
    pub by_category: BTreeMap<String, usize>,
    pub targets_in_prestate_count: usize,
    pub callers_in_prestate_count: usize,
}

#[derive(Debug, Serialize, Deserialize)]
pub struct CategoryReachabilitySummary {
    pub category: String,
    pub sample_count: usize,
    pub targets_in_prestate: usize,
    pub callers_in_prestate: usize,
    pub strict_standard_success_count: usize,
    pub strict_standard_success_rate: f64,
    pub diagnostic_bypass_success_count: usize,
    pub diagnostic_bypass_success_rate: f64,
    pub mean_step_count_diagnostic: f64,
    pub p50_step_count_diagnostic: usize,
    pub p90_step_count_diagnostic: usize,
    pub top_first_missing_reads: Vec<(String, usize)>,
    pub qualified_for_warm_bench: usize,
    pub is_degenerate: bool,
    pub degenerate_note: Option<String>,
}

#[derive(Debug, Serialize, Deserialize)]
pub struct FullReachabilityReport {
    pub timestamp_utc: String,
    pub total_samples: usize,
    pub categories: BTreeMap<String, CategoryReachabilitySummary>,
    pub overall_qualified_count: usize,
    pub verdict_summary: String,
    pub results_detail: Vec<ReachabilityResult>,
}

fn percentile_usize(vals: &mut [usize], pct: usize) -> usize {
    if vals.is_empty() {
        return 0;
    }
    vals.sort_unstable();
    let idx = (vals.len() * pct / 100).min(vals.len() - 1);
    vals[idx]
}

fn main() -> anyhow::Result<()> {
    let capture_path = PathBuf::from(
        std::env::var("CAPTURE_PATH").unwrap_or_else(|_| {
            "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/feed/T004-capture/20261007_213137_115699000.jsonl.gz".to_string()
        }),
    );
    let out_dir = PathBuf::from(
        std::env::var("OUT_DIR").unwrap_or_else(|_| {
            "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/feed/T005-logs/warm".to_string()
        }),
    );

    std::fs::create_dir_all(&out_dir)?;

    println!("============================================================");
    println!("T005-B: Strict Warm-Cache REVM Reachability & Swap Micro-bench");
    println!("Capture Path: {}", capture_path.display());
    println!("Output Dir:   {}", out_dir.display());
    println!("============================================================");

    println!("[1/5] Loading and filtering tx0 (parent prestate without overrides) samples...");
    let samples = load_tx0_samples_from_gz(&capture_path)?;
    println!("Loaded total tx0 samples: {}", samples.len());

    let mut cat_counts: BTreeMap<String, usize> = BTreeMap::new();
    let mut targets_in_pre = 0;
    let mut callers_in_pre = 0;
    for s in &samples {
        *cat_counts.entry(s.category.as_str().to_string()).or_default() += 1;
        if s.target_in_prestate {
            targets_in_pre += 1;
        }
        if s.caller_in_prestate {
            callers_in_pre += 1;
        }
    }

    let manifest_summary = ManifestSummary {
        total_extracted_tx0: samples.len(),
        by_category: cat_counts.clone(),
        targets_in_prestate_count: targets_in_pre,
        callers_in_prestate_count: callers_in_pre,
    };

    let manifest_file = out_dir.join("sample_manifest.json");
    let mut mf = File::create(&manifest_file)?;
    serde_json::to_writer_pretty(&mut mf, &samples)?;
    println!("Wrote sample manifest to {}", manifest_file.display());

    println!("[2/5] Evaluating EVM reachability under Strict Standard and Diagnostic Bypass...");
    let mut all_results = Vec::new();
    let mut by_cat_samples: HashMap<SwapCategory, Vec<&ExtractedSample>> = HashMap::new();
    for s in &samples {
        by_cat_samples.entry(s.category).or_default().push(s);
    }

    let mut qualified_samples: Vec<ExtractedSample> = Vec::new();

    for s in &samples {
        let strict_res = evaluate_sample_mode(s, false);
        let diag_res = evaluate_sample_mode(s, true);

        if strict_res.success && strict_res.calltracer_matched {
            qualified_samples.push(s.clone());
        }

        all_results.push(strict_res);
        all_results.push(diag_res);
    }

    println!("[3/5] Aggregating category reachability and step depth distributions...");
    let mut cat_summaries = BTreeMap::new();

    for (&cat, cat_sample_list) in &by_cat_samples {
        let cat_str = cat.as_str().to_string();
        let total = cat_sample_list.len();
        let t_in_pre = cat_sample_list.iter().filter(|s| s.target_in_prestate).count();
        let c_in_pre = cat_sample_list.iter().filter(|s| s.caller_in_prestate).count();

        let mut strict_succ = 0;
        let mut diag_succ = 0;
        let mut diag_steps = Vec::new();
        let mut missing_read_counts: HashMap<String, usize> = HashMap::new();
        let mut qualified = 0;

        for s in cat_sample_list {
            let strict_r = evaluate_sample_mode(s, false);
            let diag_r = evaluate_sample_mode(s, true);

            if strict_r.success {
                strict_succ += 1;
            }
            if diag_r.success {
                diag_succ += 1;
            }
            diag_steps.push(diag_r.step_count);

            if let Some(miss) = diag_r.first_missing_read {
                let desc = match miss {
                    strict_db::StrictMissingRead::Account(a) => format!("Account({a:?})"),
                    strict_db::StrictMissingRead::Code(c) => format!("Code({c:?})"),
                    strict_db::StrictMissingRead::StorageSlot { address, slot } => {
                        format!("StorageSlot({address:?}, {slot})")
                    }
                    strict_db::StrictMissingRead::BlockHash(b) => format!("BlockHash({b})"),
                };
                *missing_read_counts.entry(desc).or_default() += 1;
            } else if let Some(err) = diag_r.error_detail {
                *missing_read_counts.entry(err).or_default() += 1;
            }

            if strict_r.success && strict_r.calltracer_matched {
                qualified += 1;
            }
        }

        let mean_step = if !diag_steps.is_empty() {
            diag_steps.iter().sum::<usize>() as f64 / diag_steps.len() as f64
        } else {
            0.0
        };
        let p50_step = percentile_usize(&mut diag_steps.clone(), 50);
        let p90_step = percentile_usize(&mut diag_steps.clone(), 90);

        let mut sorted_miss: Vec<(String, usize)> = missing_read_counts.into_iter().collect();
        sorted_miss.sort_by(|a, b| b.1.cmp(&a.1));

        let is_degenerate = total == 0 || qualified == 0;
        let degen_note = if total == 0 {
            Some("DEGENERATE: Zero samples present in category.".to_string())
        } else if qualified == 0 {
            Some(format!(
                "DEGENERATE: All {} samples rejected due to unverified missing state or execution faults.",
                total
            ))
        } else {
            None
        };

        cat_summaries.insert(
            cat_str.clone(),
            CategoryReachabilitySummary {
                category: cat_str,
                sample_count: total,
                targets_in_prestate: t_in_pre,
                callers_in_prestate: c_in_pre,
                strict_standard_success_count: strict_succ,
                strict_standard_success_rate: if total > 0 {
                    strict_succ as f64 / total as f64
                } else {
                    0.0
                },
                diagnostic_bypass_success_count: diag_succ,
                diagnostic_bypass_success_rate: if total > 0 {
                    diag_succ as f64 / total as f64
                } else {
                    0.0
                },
                mean_step_count_diagnostic: mean_step,
                p50_step_count_diagnostic: p50_step,
                p90_step_count_diagnostic: p90_step,
                top_first_missing_reads: sorted_miss,
                qualified_for_warm_bench: qualified,
                is_degenerate,
                degenerate_note: degen_note,
            },
        );
    }

    let verdict_assembled = if qualified_samples.is_empty() {
        format!(
            "VERDICT_NEGATIVE: Qualified samples count = 0 / {}. All candidates encountered unverified missing read under strict DatabaseRef. Zero-tolerance policy enforces benchmark = null.",
            samples.len()
        )
    } else {
        format!(
            "VERDICT_POSITIVE: Qualified samples count = {} / {}. Warm benchmark executed on verified prestate.",
            qualified_samples.len(),
            samples.len()
        )
    };

    let reachability_report = FullReachabilityReport {
        timestamp_utc: chrono::Utc::now().to_rfc3339(),
        total_samples: samples.len(),
        categories: cat_summaries,
        overall_qualified_count: qualified_samples.len(),
        verdict_summary: verdict_assembled.clone(),
        results_detail: all_results,
    };

    let report_file = out_dir.join("reachability_report.json");
    let mut rf = File::create(&report_file)?;
    serde_json::to_writer_pretty(&mut rf, &reachability_report)?;
    println!("Wrote reachability report to {}", report_file.display());

    println!("[4/5] Executing release warm-cache micro-benchmark...");
    let bench_report = run_warm_benchmarks(&qualified_samples);
    let bench_file = out_dir.join("raw_timings.json");
    let mut bf = File::create(&bench_file)?;
    serde_json::to_writer_pretty(&mut bf, &bench_report)?;
    println!("Wrote benchmark report to {}", bench_file.display());

    println!("[5/5] Generating dynamic DELIVERY.md...");
    let delivery_file = out_dir.join("DELIVERY.md");
    let mut df = File::create(&delivery_file)?;

    writeln!(df, "# T005-B: Strict Warm-Cache REVM Reachability & Swap Micro-benchmark Report\n")?;
    writeln!(df, "## 1. 运行环境与审计元数据")?;
    writeln!(df, "- **时间 (UTC)**: {}", chrono::Utc::now().to_rfc3339())?;
    writeln!(df, "- **状态源**: `ROOT/ops/t2/feed/T004-capture/20261007_213137_115699000.jsonl.gz`")?;
    writeln!(df, "- **父块 Prestate 约束**: 仅筛选 `tx_index == 0` 且无 `stateOverrides` 的请求")?;
    writeln!(df, "- **抽取 tx_index==0 样本总数**: {}", manifest_summary.total_extracted_tx0)?;
    writeln!(df, "- **目标合约在 Prestate 样本数**: {} / {} ({:.2}%)",
        manifest_summary.targets_in_prestate_count,
        manifest_summary.total_extracted_tx0,
        if manifest_summary.total_extracted_tx0 > 0 {
            manifest_summary.targets_in_prestate_count as f64 * 100.0 / manifest_summary.total_extracted_tx0 as f64
        } else { 0.0 }
    )?;
    writeln!(df, "- **调用者在 Prestate 样本数**: {} / {} ({:.2}%)\n",
        manifest_summary.callers_in_prestate_count,
        manifest_summary.total_extracted_tx0,
        if manifest_summary.total_extracted_tx0 > 0 {
            manifest_summary.callers_in_prestate_count as f64 * 100.0 / manifest_summary.total_extracted_tx0 as f64
        } else { 0.0 }
    )?;

    writeln!(df, "## 2. 判据与判定结论")?;
    writeln!(df, "- **判定字符串**: `{}`", verdict_assembled)?;
    writeln!(df, "- **合格样本总数 (qualified_count)**: {}", qualified_samples.len())?;
    let bench_status_str = if bench_report.benchmark_executed {
        "EXECUTED"
    } else {
        "NULL (DEGENERATE)"
    };
    writeln!(df, "- **基准测试执行状态**: `{}`", bench_status_str)?;
    if let Some(degen_reason) = &bench_report.degenerate_reason {
        writeln!(df, "- **退化原因**: `{}`", degen_reason)?;
    }
    writeln!(df)?;

    writeln!(df, "## 3. 各分类样本可达性与首次缺失读取统计\n")?;
    writeln!(df, "| 分类 | 样本数 n | 目标在Pre | 调用者在Pre | Strict合格数 | Diag通过数 | Diag步数P50 | 首个缺失读取 (Top 1) | 退化状态 |")?;
    writeln!(df, "|---|---|---|---|---|---|---|---|---|")?;
    for (cat_name, summary) in &reachability_report.categories {
        let top_miss = summary
            .top_first_missing_reads
            .first()
            .map(|(k, v)| format!("{k} (n={v})"))
            .unwrap_or_else(|| "None".to_string());
        writeln!(
            df,
            "| `{}` | {} | {} | {} | {} | {} | {} | `{}` | `{}` |",
            cat_name,
            summary.sample_count,
            summary.targets_in_prestate,
            summary.callers_in_prestate,
            summary.strict_standard_success_count,
            summary.diagnostic_bypass_success_count,
            summary.p50_step_count_diagnostic,
            top_miss,
            if summary.is_degenerate { "DEGENERATE" } else { "NORMAL" }
        )?;
    }
    writeln!(df)?;

    writeln!(df, "## 4. Strict Database 与 diffMode 状态缺失根因分析")?;
    writeln!(df, "1. **Strict Database 契约**: 恪守第一性原则，对未证实账户（`MissingAccount`）、未载入代码（`MissingCode`）、缺失存储槽（`MissingStorageSlot`）、未证实区块哈希（`MissingBlockHash`）严格返回错误中断，不使用默认零值（零填充），也不向 post 或后续块借用状态。")?;
    writeln!(df, "2. **Geth / Nitro prestateTracer diffMode 机制**: diffMode=true 仅导出在交易执行中被 `SSTORE` 发生变更的账户在修改前的槽位。对于仅在交易中被 `SLOAD` 读取但未修改的槽位、被只读静态调用的合约、以及目标 Router 合约自身（若未变更 balance/nonce/storage），均不包含在 prestate 中。")?;
    writeln!(df, "3. **微基准执行条件**: 遵从无偏规范，当且仅当存在完整自洽且通过严格状态证明的样本时方输出微基准数据。因合格数归零，依据判据 `benchmark=null`，不生成伪造的 revert/早退时间数字。\n")?;

    writeln!(df, "## 5. 产物交付清单")?;
    writeln!(df, "- `sample_manifest.json`: {} 条已抽取样本明细", manifest_summary.total_extracted_tx0)?;
    writeln!(df, "- `reachability_report.json`: 各分类指令深度、缺失字段统计与两模式评测完整记录")?;
    writeln!(df, "- `raw_timings.json`: 基准测试结果（含 DEGENERATE 判定与原始数组）")?;
    writeln!(df, "- `DELIVERY.md`: 本交付说明文档")?;

    println!("Wrote delivery summary to {}", delivery_file.display());
    println!("Execution completed successfully.");
    Ok(())
}
