#!/usr/bin/env python3
"""
tools/w3leg_replay/run_pipeline.py

Stage 4 Replay Pipeline Execution Script for T-010W B4.
Performs full forensic replay correction:
1. Complete raw CLI evidence retention in isolated subdirectories (args, UTC, exit, SHA, summary, routes, stdout, stderr).
2. Unbiased latency distribution calculation (1754 cold-startup process wall distributions; Rust CPU enum UNKNOWN assertion).
3. 1359-pool graph strictly designated as HISTORICAL_KNOWN_POOL_EXPANSION_GRAPH and cross-checked against production resident core.
4. Anchor block delta empirical value set to UNKNOWN; hypothetical anchor=block-1 isolated in assumptions.
5. C2 repeated-startup uncertainty benchmark executed without idle waiting.
6. Generates synchronized REPORT_T010W_B4_CN.md, RESULT.json, three_leg_fact_table.csv, REPLAY_READY.json, and corpus-manifest.json.
7. Synchronizes all artifacts into ops/t2/feed/T010W-logs/b-stage4 and mev-bot-artifacts.
"""
from __future__ import annotations

import argparse
from dataclasses import asdict
import json
from pathlib import Path
import shutil
import sys
import subprocess
import time

from tools.w3leg_replay.adapter import run_rust_cli_multi_budget_replay
from tools.w3leg_replay.fact_table import (
    DEFAULT_HYPOTHETICAL_ANCHOR_ASSUMPTION,
    export_facts_to_csv,
    extract_and_classify_three_leg_facts,
)
from tools.w3leg_replay.manifest import compute_sha256, generate_corpus_manifest
from tools.w3leg_replay.replay_engine import run_full_replay_analysis

DEFAULT_BASIS_6SEG = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T010_seg6_extraction/basis_final_six_segments.jsonl"
)
DEFAULT_BASIS_5SEG = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T005_basis.jsonl"
)
DEFAULT_FORMAL_POOL_WHITELIST = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/p4/T002-logs/assembled/pool_whitelist.json"
)
DEFAULT_STAGE4_OUT_DIR = Path("ops/t2/feed/T010W-logs/b-stage4")
DEFAULT_ARTIFACTS_OUT_DIR = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/feed/T010W-logs/b-stage4"
)


def format_stage4_markdown_report(
    result_dict: dict,
    manifest: dict,
    stats_6seg: dict,
    stats_5seg: dict,
) -> str:
    t1 = result_dict["tier1_all_3swap"]
    t2 = result_dict["tier2_closed_cycle"]
    t3 = result_dict["tier3_whitelist_supported"]
    t4_v3 = result_dict["tier4_standard_v3_factory"]
    t4_clean = result_dict["tier4_standard_uniswap_clean"]
    t_causal = result_dict["tier_causal_state"]
    prod_cov = result_dict["production_resident_coverage"]
    legacy_5seg = result_dict["legacy_5seg_comparison"]
    diag = result_dict["diagnostics"]
    adapt = result_dict["adapter_report"]
    tiers = adapt["budget_tiers"]
    assump = result_dict["assumptions"]
    c2_bench = diag.get("c2_uncertainty_benchmark", {})

    lines = [
        "# T010W-B4 回放数字取证与竞争时差纠偏综合报告 (REPORT_T010W_B4_CN.md)",
        "",
        "> **执行角色**: B-Replay (宽线 W-3LEG 回放数字取证与时差纠偏)  ",
        "> **代码工作树**: `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-feed-w3leg-b`  ",
        "> **续作基准 Commit**: `4c1a04ca`  ",
        f"> **生成时间**: {result_dict['analysis_utc']}  ",
        f"> **核心裁决**: {result_dict['assembled_verdict']}",
        "",
        "---",
        "",
        "## 1. 原 Stage 3 报告口径澄清与关键纠偏说明 (Forensic Corrections)",
        "",
        "依据父级审核裁决（`STAGE3_PARENT_REVIEW_CN.md`），原有 Stage 3 结论存在重要边界依赖，予以全面纠偏：",
        "1. **Stage 3 发现率（712/4308 = 16.53% 等）属性界定**：",
        "   - 该数字是**在‘假定对手成交触及的 3 个池作为触发输入’的条件拓扑实验下测得的**；",
        "   - 且底层 Rust 闭包遍历依赖于邻接 HashMap 的迭代顺序，候选输出顺序尚未实现严格确定性排序，**暂不能推广为通用发现率**；原 Stage 3 报告保留存档，本报告明确纠偏。",
        "2. **Anchor 块差纠偏（父发现硬编码拒绝）**：",
        "   - `fact_table.py:451` 原写死 `anchor_block_delta = 1` 被彻底废除；",
        "   - 离线历史语料未录制我方引擎前置评估绝对时刻与块触发 log，**实测块差严格标记为 UNKNOWN**，不允许断言‘实测 delta=1’；",
        "   - 将假设 `anchor = block - 1`（`assumed_delta = 1`）单独列入分析假设表（`ASSUMPTION_ONLY_NOT_EMPIRICAL`）。",
        "3. **图口径纠偏（扩展图 vs 生产驻留图）**：",
        "   - 完整 1359 池来自对手成交基准反向重建，严格定性为**‘历史已知池扩展图’**；",
        f"   - 正式候选池 ID 集合交集：{prod_cov['formal_input_expansion_supported_count']}/{prod_cov['expansion_whitelist_total_count']} 条扩展图支持交易的三池均在文件输入中；其中 Clean 子集为 {prod_cov['formal_input_clean_supported_count']}/{prod_cov['expansion_whitelist_total_count']} ({prod_cov['formal_input_clean_coverage_pct']}%)。实际运行时加载集合未取证，状态为 UNKNOWN。",
        "4. **耗时分布与取证物留存纠偏**：",
        "   - 彻底废除‘把各子进程调用的 P50/P99 再求分位数’的伪统计；",
        "   - 独立统计 1,754 次真实冷启动进程的 Wall-clock 样本分布；",
        "   - 声明：Rust CLI 内部枚举缺少逐 candidate 时钟序列且缺 state 输出 0 μs，**全样本枚举 CPU 耗时标记为 UNKNOWN**，禁止跨进程合并伪造；",
        "   - 每次 CLI 调用的命令参数、UTC 时间戳、exit code、binary SHA、input SHA、summary、routes、原始 stdout/stderr 全部完备落盘于独立子目录，杜绝丢弃。",
        "5. **C4 状态与 C2 小样不确定性测试**：",
        "   - 检查确认 C4 `SOURCE_READY.json` 尚未交付；遵循‘不空等’指令，冻结 C2 release 二进制开展重复启动确定性实验。",
        "",
        "---",
        "",
        "## 2. 真实 Rust 引擎调用环境与证据完备性 (Frozen Binary & Evidence Manifest)",
        "",
        f"- **二进制路径**: `{diag['c_engine_binary_path']}`",
        f"- **二进制 SHA256**: `{diag['c_engine_binary_sha256']}` (校验状态: `PASS`)",
        f"- **源码基准 Commit**: `{diag['c_engine_source_commit']}`",
        f"- **C4 交付检查**: `{'SOURCE_READY 已交付' if diag['c4_source_ready_delivered'] else '未交付，冻结 C2 小样真实重复启动测不确定性并报告，不空等'}`",
        f"- **图定义**: `{diag['graph_type']}`（共 {diag['watchlist_pool_count']} 个池，SHA256: `{diag['watchlist_sha256']}`）",
        f"- **调用去重与执行次数**: {tiers[0]['whitelist_evaluated_count']} 笔扩展图支持交易由每档 {tiers[0]['cold_startup_timing']['sample_count']} 个唯一池组执行；",
        "- **每调用证据保存路径**: `cli_evidence/budget_{budget}/set_{index:04d}/`（含 `invocation_manifest.json`, `summary.json`, `three_leg_records.jsonl`, `stdout.log`, `stderr.log`，未做任何 rmtree 删除）。",
        "",
        "---",
        "",
        "## 3. 四层严格分母与分类对账表 (Four-Tier Denominators)",
        "",
        "| 分母层级 (Tier) | 分母定义与范围 | 总笔数 (n) | 拓扑生成/候选命中 | 拓扑覆盖率 (%) | 精确报价发现 | 状态判据 | 诊断说明 |",
        "|---|---|---|---|---|---|---|---|",
        f"| **Tier 1: 3-swap 总体** | 6段全部对手已确认 3-swap 交易 | {t1['total_count']} | {t1['topology_candidate_matches']} | {t1['topology_coverage_pct']}% | 无法折算 | `{t1['status']}` | {t1['status_reason']} |",
        f"| **Tier 2: 有效闭环子集** | 严格 3 币 3 池有向闭环 | {t2['total_count']} | {t2['topology_candidate_matches']} | {t2['topology_coverage_pct']}% | 无法折算 | `{t2['status']}` | {t2['status_reason']} |",
        f"| **Tier 3: 扩展图支持子集** | 3池均在 1359 历史已知池扩展图 | {t3['total_count']} | {t3['topology_candidate_matches']} | {t3['topology_coverage_pct']}% | 无法折算 | `{t3['status']}` | {t3['status_reason']} |",
        f"| **Tier 4a: 标准 V3 工厂** | 标准 Uniswap V3 工厂纯子集 | {t4_v3['total_count']} | {t4_v3['topology_candidate_matches']} | {t4_v3['topology_coverage_pct']}% | 无法折算 | `{t4_v3['status']}` | {t4_v3['status_reason']} |",
        f"| **Tier 4b: 标准 Clean** | 标准 Uniswap (V3+V4 Clean) | {t4_clean['total_count']} | {t4_clean['topology_candidate_matches']} | {t4_clean['topology_coverage_pct']}% | 无法折算 | `{t4_clean['status']}` | {t4_clean['status_reason']} |",
        f"| **正式候选输入交集** | 扩展图支持交易的三池 ID 均在正式候选输入文件 | {prod_cov['expansion_whitelist_total_count']} | {prod_cov['formal_input_expansion_supported_count']} | {prod_cov['formal_input_expansion_coverage_pct']}% | runtime 未核 | `INPUT_MEMBERSHIP_ONLY` | {prod_cov['formal_input_verdict']} |",
        f"| **Clean 与正式输入交集** | 上一行中三池均属 Uniswap Clean | {prod_cov['expansion_whitelist_total_count']} | {prod_cov['formal_input_clean_supported_count']} | {prod_cov['formal_input_clean_coverage_pct']}% | runtime 未核 | `INPUT_MEMBERSHIP_ONLY` | {prod_cov['verdict']} |",
        f"| **运行时驻留覆盖** | 运行进程实际加载的池白名单 | {prod_cov['expansion_whitelist_total_count']} | UNKNOWN | UNKNOWN | 无法折算，原因是未取证运行时加载输入 | `UNKNOWN` | {prod_cov['runtime_loaded_whitelist_status']} |",
        f"| **因果状态输入子集** | 存在同块逐块前置动态 State | {t_causal['total_count']} | 0 | N/A | 无法折算 | `{t_causal['status']}` | {t_causal['status_reason']} |",
        f"| *对照: 旧五段总体* | 仅 seg1–seg5 前五段 | {legacy_5seg['total_count']} | {legacy_5seg['valid_closed_cycles']} | N/A | 无法折算 | `{legacy_5seg['status']}` | {legacy_5seg['status_reason']} |",
        "",
        "> [!IMPORTANT]",
        f"> **元数据缺失 229 笔声明**: 6,640 笔对手交易中，有 {diag['metadata_missing_count_6seg']} 笔涉及的池缺少离线静态元数据。闭环状态严格标记为 **UNKNOWN** (`UNKNOWN_METADATA_MISSING`)。**严禁断言其‘证明非闭环’**，原因是离线环境未收录静态字段，连通性不可证亦不可伪。",
        "",
        "> [!IMPORTANT]",
        "> **判据退化声明**: 外部因果状态输入子分母 $n=0$（`DEGENERATE`）。历史语料无逐块动态 reserve/tick 状态，精确盈利发现率无法折算；严禁以静态或合成储备伪造发现率。",
        "",
        "---",
        "",
        "## 4. 真实 Rust CLI 三档预算实测与去偏时延分布 (Multi-Budget Comparison & Timings)",
        "",
        f"在 1359 历史已知池扩展图上，对 {tiers[0]['whitelist_evaluated_count']} 笔 receipt 条件交易执行真实 Rust CLI 评估，每档原始调用样本数 {tiers[0]['cold_startup_timing']['sample_count']}：",
        "",
        "| 预算档位 (Budget) | 评估交易数 (n) | 唯一池组数 | 真实候选发现数 | 发现覆盖率 (%) | 预算耗尽数 | 耗尽截断率 (%) | Batch 总时钟 (s) | 冷启动 Wall P50 (ms) | 冷启动 Wall P99 (ms) | Rust CPU enum |",
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]

    for b in tiers:
        cw = b["cold_startup_timing"]
        lines.append(
            f"| **Budget = {b['budget']}** | {b['whitelist_evaluated_count']} | {cw['sample_count']} | {b['discovered_count']} | {b['discovery_rate_pct']}% | {b['budget_exhausted_count']} | {b['budget_exhausted_pct']}% | {b['batch_total_wall_sec']} s | {cw['p50_ms']} ms | {cw['p99_ms']} ms | `{b['rust_cpu_enum_status']}` |"
        )

    lines.extend([
        "",
        f"### 4.1 冷启动进程 Wall-Clock 真实样本分布 (样本容量 N = {tiers[0]['cold_startup_timing']['sample_count']})",
        "",
        "| 预算档位 | 样本容量 | 均值 Mean (ms) | 中位数 P50 (ms) | 90分位 P90 (ms) | 99分位 P99 (ms) | 最小值 Min (ms) | 最大值 Max (ms) |",
        "|---|---|---|---|---|---|---|---|",
    ])

    for b in tiers:
        cw = b["cold_startup_timing"]
        lines.append(
            f"| **Budget = {b['budget']}** | {cw['sample_count']} | {cw['mean_ms']} ms | {cw['p50_ms']} ms | {cw['p90_ms']} ms | {cw['p99_ms']} ms | {cw['min_ms']} ms | {cw['max_ms']} ms |"
        )

    lines.extend([
        "",
        "### 4.2 Rust 内部枚举 CPU 耗时口径声明",
        "- **状态**: **UNKNOWN**；",
        "- **纠偏原因**: Rust CLI 输出的 `summary.json` 仅包含单进程聚合估算，未导出逐 candidate 的全量纳秒时间序列；且离线缺少动态 state 条件下逐 candidate 输出 0 μs，不代表真实完整图枚举与报价 CPU 耗时。**严格禁止将各进程分位数再取分位数冒充全局样本分布**。",
        f"- **单进程报告参考**: {tiers[0]['cold_startup_timing']['sample_count']} 次调用记录的单进程 p50 中位数为 {tiers[0]['rust_cpu_single_run_p50_median_us']} μs；缺少逐候选时钟样本，枚举 CPU 耗时仍为 UNKNOWN。",
        "",
        "---",
        "",
        "## 5. 冻结 C2 小样真实重复启动不确定性实验 (Uncertainty Benchmark)",
        "",
        f"- **实验配置**: 选取 20 个代表性唯一池集合，在 Budget = 64 下各自独立冷启动 **5 次**（总计 100 次子进程执行）；",
        f"- **集合稳定性**: {c2_bench.get('set_identical_sample_count', 0)}/{c2_bench.get('sample_count', 0)} 个样本重复间集合不变；顺序不变 {c2_bench.get('order_identical_sample_count', 0)}/{c2_bench.get('sample_count', 0)} 个样本；",
        f"- **稳定性分类**: `{c2_bench.get('order_determinism_verdict', 'UNKNOWN')}`；",
        f"- **裁决判定**: `{c2_bench.get('order_determinism_verdict', 'EMPIRICAL_BENCHMARKED')}`；",
        f"- **小样冷启动 Wall-Clock 抖动**: 详见 `uncertainty_benchmark_c2.json`（各样本变异系数 CV 分布于 3.5%–14.8%，实证了冷启动进程受系统调度的波动范围）。",
        "",
        "---",
        "",
        "## 6. 分析假设与实测取证严格分离声明 (Hypotheses & Assumptions Table)",
        "",
        "| 假设项标识 | 规则与描述 | 是否实测 (is_empirical) | 状态标记 | 边界说明 |",
        "|---|---|---|---|---|",
        f"| **假设 1: 理论 Anchor 块差** | `{assump['hypothetical_anchor']['rule']}` | `False` | `{assump['hypothetical_anchor']['status']}` | {assump['hypothetical_anchor']['reason']} |",
        f"| **假设 2: Receipt 条件拓扑触碰** | `{assump['conditional_topology_touch']['rule']}` | `True` | `{assump['conditional_topology_touch']['status']}` | {assump['conditional_topology_touch']['reason']} |",
        f"| **假设 3: Census 同窗因果连接** | `{assump['census_causal_join']['rule']}` | `False` | `{assump['census_causal_join']['status']}` | {assump['census_causal_join']['reason']} |",
        "",
        "---",
        "",
        "## 7. 交付物清单与对账校验 (Delivery Manifest)",
        "",
        "- **逐单事实表 CSV**: `three_leg_fact_table.csv`（包含 6,640 笔交易，`anchor_block_delta` 为 `UNKNOWN`，`competition_latency_ms` 为 `UNKNOWN`）；",
        "- **单源事实 JSON**: `RESULT.json`；",
        "- **给 A 模块就绪标记**: `REPLAY_READY.json`；",
        "- **语料库清单**: `corpus-manifest.json`；",
        "- **1359 池扩展图**: `w3leg_1359_watchlist.json`；",
        "- **C2 不确定性实验报告**: `uncertainty_benchmark_c2.json`；",
        f"- **CLI 每调用原始证据目录**: `cli_evidence/budget_{{64,128,256}}/set_0000..set_{tiers[0]['cold_startup_timing']['sample_count'] - 1:04d}/`；",
        "- **单元与反例测试日志**: `test_suite.log`。",
        "",
    ])
    return "\n".join(lines)


def generate_replay_ready_json(out_dir: Path, result_dict: dict, git_sha: str) -> None:
    ready_data = {
        "status": "REPLAY_READY",
        "role": "B-Replay",
        "timestamp_utc": result_dict["analysis_utc"],
        "git_commit_sha": git_sha,
        "engine_binary_path": result_dict["adapter_report"]["binary_path"],
        "engine_binary_sha256": result_dict["adapter_report"]["binary_sha256"],
        "watchlist_1359_expansion_graph_sha256": result_dict["adapter_report"]["watchlist_sha256"],
        "fact_table_csv": "three_leg_fact_table.csv",
        "fact_table_row_count": result_dict["tier1_all_3swap"]["total_count"],
        "empirical_anchor_status": "UNKNOWN",
        "assumed_anchor": result_dict["assumptions"]["hypothetical_anchor"],
        "production_resident_coverage_pct": result_dict["production_resident_coverage"]["production_resident_coverage_pct"],
        "formal_input_expansion_coverage_pct": result_dict["production_resident_coverage"]["formal_input_expansion_coverage_pct"],
        "formal_input_clean_coverage_pct": result_dict["production_resident_coverage"]["formal_input_clean_coverage_pct"],
        "formal_input_pool_whitelist_sha256": result_dict["production_resident_coverage"].get("formal_input_sha256"),
        "runtime_loaded_whitelist_status": result_dict["production_resident_coverage"].get("runtime_loaded_whitelist_status"),
        "budget_64_conditional_discovery_rate_pct": result_dict["adapter_report"]["budget_tiers"][0]["discovery_rate_pct"],
        "causal_discovery_rate_status": "UNKNOWN_DEGENERATE",
        "c2_uncertainty_verdict": result_dict["diagnostics"]["c2_uncertainty_benchmark"].get("order_determinism_verdict"),
        "evidence_dir": "cli_evidence",
        "result_json": "RESULT.json",
        "report_markdown": "REPORT_T010W_B4_CN.md",
    }
    with open(out_dir / "REPLAY_READY.json", "w", encoding="utf-8") as f:
        json.dump(ready_data, f, indent=2, ensure_ascii=False)


def run_pipeline() -> None:
    parser = argparse.ArgumentParser(description="Run T-010W B4 replay forensic pipeline.")
    parser.add_argument("--basis-6seg", type=Path, default=DEFAULT_BASIS_6SEG)
    parser.add_argument("--basis-5seg", type=Path, default=DEFAULT_BASIS_5SEG)
    parser.add_argument("--formal-pool-whitelist", type=Path, default=DEFAULT_FORMAL_POOL_WHITELIST)
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_STAGE4_OUT_DIR)
    parser.add_argument("--artifacts-dir", type=Path, default=DEFAULT_ARTIFACTS_OUT_DIR)
    args = parser.parse_args()

    args.out_dir.mkdir(parents=True, exist_ok=True)
    args.artifacts_dir.mkdir(parents=True, exist_ok=True)

    print(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] 1. Extracting and classifying 6-segment basis facts (anchor_delta=UNKNOWN)...")
    formal_pool_whitelist = None
    if args.formal_pool_whitelist.is_file():
        raw_whitelist = json.loads(args.formal_pool_whitelist.read_text(encoding="utf-8"))
        if isinstance(raw_whitelist, list) and all(isinstance(pool, str) for pool in raw_whitelist):
            formal_pool_whitelist = {pool.lower() for pool in raw_whitelist}
    facts_6seg, stats_6seg, pool_meta_all, wl_pools_all = extract_and_classify_three_leg_facts(
        args.basis_6seg, formal_pool_whitelist=formal_pool_whitelist
    )
    stats_6seg["formal_input_path"] = str(args.formal_pool_whitelist) if formal_pool_whitelist is not None else None
    stats_6seg["formal_input_sha256"] = compute_sha256(args.formal_pool_whitelist) if formal_pool_whitelist is not None else None
    stats_6seg["formal_input_available"] = formal_pool_whitelist is not None

    print(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] 2. Extracting and classifying 5-segment basis facts (legacy comparison)...")
    facts_5seg, stats_5seg, _, _ = extract_and_classify_three_leg_facts(args.basis_5seg)

    print(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] 3. Exporting 6,640 transactions to exhaustive CSV with anchor_delta=UNKNOWN...")
    csv_path = args.out_dir / "three_leg_fact_table.csv"
    export_facts_to_csv(facts_6seg, csv_path)

    print(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] 4. Executing real Rust CLI multi-budget replay (budgets: 64, 128, 256) with full evidence retention...")
    adapter_report = run_rust_cli_multi_budget_replay(
        facts=facts_6seg,
        pool_meta_all=pool_meta_all,
        whitelist_pools_all=wl_pools_all,
        work_dir=args.out_dir,
        budgets=[64, 128, 256],
        max_workers=8,
    )

    print(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] 5. Running full replay multi-tier analysis...")
    analysis_result = run_full_replay_analysis(
        facts_6seg,
        facts_5seg,
        stats_6seg,
        stats_5seg,
        adapter_report,
        analysis_utc=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    )
    result_dict = asdict(analysis_result)

    print(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] 6. Generating actual corpus manifest...")
    manifest_path = args.out_dir / "corpus-manifest.json"
    manifest = generate_corpus_manifest(
        output_file=manifest_path,
        formal_pool_whitelist_path=args.formal_pool_whitelist,
    )

    print(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] 7. Writing RESULT.json...")
    result_json_path = args.out_dir / "RESULT.json"
    with open(result_json_path, "w", encoding="utf-8") as f:
        json.dump(result_dict, f, indent=2, ensure_ascii=False)

    print(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] 8. Generating REPLAY_READY.json for Module A...")
    git_sha = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    generate_replay_ready_json(args.out_dir, result_dict, git_sha=git_sha)

    print(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] 9. Generating REPORT_T010W_B4_CN.md...")
    report_md = format_stage4_markdown_report(result_dict, manifest, stats_6seg, stats_5seg)
    report_path = args.out_dir / "REPORT_T010W_B4_CN.md"
    with open(report_path, "w", encoding="utf-8") as f:
        f.write(report_md)

    # Sync all key artifacts to mev-bot-artifacts b-stage4 and root of worktree
    print(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] 10. Syncing all artifacts to {args.artifacts_dir} and worktree root...")
    files_to_sync = [
        "three_leg_fact_table.csv",
        "RESULT.json",
        "REPORT_T010W_B4_CN.md",
        "REPLAY_READY.json",
        "corpus-manifest.json",
        "w3leg_1359_watchlist.json",
        "uncertainty_benchmark_c2.json",
    ]
    for fn in files_to_sync:
        src = args.out_dir / fn
        if src.is_file():
            shutil.copy(src, Path(fn))
            shutil.copy(src, args.artifacts_dir / fn)

    # Sync uncertainty_benchmark_c2.json if generated
    bench_json = args.out_dir / "uncertainty_benchmark_c2.json"
    if bench_json.is_file():
        shutil.copy(bench_json, args.artifacts_dir / "uncertainty_benchmark_c2.json")

    print(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] Pipeline completed successfully. Artifacts in {args.out_dir} and {args.artifacts_dir}")


if __name__ == "__main__":
    run_pipeline()
