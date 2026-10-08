#!/usr/bin/env python3
"""
tools/shadow/w3leg_window_metrics.py -- T010W / W-3LEG 真实窗口 JSONL 指标冻结分析器

遵循三大反粉饰与客观性铁律：
1. 严禁预先写死任何结论性句子。所有结论句必须由判据变量拼装，能随数据翻转；
   结论为负是可接受、甚至预期的客观结果，绝不粉饰。
2. 严禁用形容词替代计算。任何比较必须紧跟确切数值与差值；做不出换算显式注明原因。
3. 判据退化自己发现并报告。分母接近 0 或样本量不足 (n < 30) 显式标 DEGENERATE，
   排除出总裁决，不得混入最终结论。

核心口径原则：
- 三层候选与速率：
  1. diagnostic_touched_closure: 只要被监控池 log 触碰触发的候选闭包，去重 route 后统计触碰率。
     若正式 qualified 为 0，仍真实报告 raw 池触碰/h，不宣称没有市场机会（当前输入覆盖退化）。
  2. qualified: 严格满足白名单、E4 税规则、已知 factory/fee 的有效候选。
  3. gross_positive: 资质合格且 qb+1 数学毛利 > 0 的候选。
- 有效公共时长 (common effective duration):
  计算 streams 有效交集，精确扣除缺口与断流时间；<= 0 时标 DEGENERATE，不除以零。
- 合约成交率 vs 数学可盈利率:
  当前 3hop 合约未实现，未运行真实 unsigned eth_call / bytecode，无合约执行证据，
  contract_fill_rate 硬性输出 UNKNOWN，严禁将数学报价冒充为 ArbExecuted 或实际现金。
  另算 v2_math_qb1_profitable_rate 条件比例，与合约成交率明确区分字段。
- 毛利口径:
  严格 qb+1 单情景互斥，严禁累加 qb+2 或重复触发；保留原生计价币 raw units；
  USD 折算需要本次窗口 timestamp 与权威 pricing source；缺来源时显式输出无法折算。
- 时序过滤:
  晚于 qb+1 head 到达的 qb quote 独立标为 LATE_DROP，不计前向命中或正 NET。
- 终态与异常统计:
  完整统计 reorg、掉线、terminal 缺失比例，不以后验 positive 裁负样本。
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

DEGENERATE_SAMPLE_THRESHOLD = 30


@dataclass
class TimingStats:
    count: int = 0
    min_us: Optional[int] = None
    max_us: Optional[int] = None
    mean_us: Optional[float] = None
    p50_us: Optional[int] = None
    p90_us: Optional[int] = None
    p99_us: Optional[int] = None


@dataclass
class WindowMetricsSummary:
    analyzer_version: str = "w3leg-window-metrics/1.0"
    created_utc: str = ""
    status: str = "INITIALIZED"  # COMPLETED | DEGENERATE | INPUTS_MISSING
    inputs_present: bool = True
    input_files: List[str] = field(default_factory=list)
    
    # 窗口与时长
    window_start_utc: Optional[str] = None
    window_end_utc: Optional[str] = None
    raw_span_seconds: float = 0.0
    gap_duration_seconds: float = 0.0
    effective_duration_seconds: float = 0.0
    is_duration_degenerate: bool = False

    # 样本与分层计数
    total_records_ingested: int = 0
    diagnostic_touched_count: int = 0
    unique_diagnostic_routes: int = 0
    qualified_count: int = 0
    unique_qualified_routes: int = 0
    disqualified_count: int = 0
    disqualification_reasons: Dict[str, int] = field(default_factory=dict)
    
    # 时序与延迟 drop
    late_drop_count: int = 0
    valid_evaluated_count: int = 0  # qualified 且未 late_drop
    
    # 异常与掉线
    reorg_count: int = 0
    disconnect_count: int = 0
    missing_terminal_count: int = 0
    unclosed_ratio: float = 0.0

    # 速率指标 (per hour)
    diagnostic_touches_per_hour: Optional[float] = None
    qualified_per_hour: Optional[float] = None
    gross_positive_per_hour: Optional[float] = None

    # 成交率与可盈利率 (严格区分)
    contract_fill_rate: str = "UNKNOWN"  # 3hop 合约未实现，必须为 UNKNOWN
    contract_fill_reason: str = "3hop execution contract not implemented; no unsigned eth_call or bytecode evidence"
    v2_math_qb1_profitable_count: int = 0
    v2_math_qb1_profitable_rate: Optional[float] = None

    # 毛利统计 (原生单位与 USD)
    gross_profit_by_token_raw: Dict[str, int] = field(default_factory=dict)
    usd_pricing_source: Optional[str] = None
    gross_profit_usd: Optional[float] = None
    usd_conversion_note: str = "无法折算USD，原因是无本次窗口实时pricing source"

    # 判据退化状态
    degeneracy: Dict[str, Any] = field(default_factory=dict)

    # 动态拼装结论句 (严禁预写死定性陈述)
    verdict_sentences: List[str] = field(default_factory=list)

    # 逐候选终态明细 (最多保留前 100 条代表性样本或摘要)
    candidate_outcomes: List[Dict[str, Any]] = field(default_factory=list)


def compute_percentiles(samples_us: List[int]) -> TimingStats:
    if not samples_us:
        return TimingStats()
    sorted_s = sorted(samples_us)
    n = len(sorted_s)
    
    def pct(p: float) -> int:
        idx = max(0, min(n - 1, int(math.ceil(p * n)) - 1))
        return sorted_s[idx]

    return TimingStats(
        count=n,
        min_us=sorted_s[0],
        max_us=sorted_s[-1],
        mean_us=round(sum(sorted_s) / n, 2),
        p50_us=pct(0.50),
        p90_us=pct(0.90),
        p99_us=pct(0.99),
    )


class WindowMetricsAnalyzer:
    """
    负责解析真实/模拟窗口输出的 JSONL 记录并生成冻结指标。
    """

    def __init__(
        self,
        duration_s: Optional[float] = None,
        gap_duration_s: float = 0.0,
        usd_pricing_source: Optional[str] = None,
        token_usd_rates: Optional[Dict[str, float]] = None,
    ):
        self.manual_duration_s = duration_s
        self.gap_duration_s = max(0.0, gap_duration_s)
        self.usd_pricing_source = usd_pricing_source
        self.token_usd_rates = token_usd_rates or {}

        # 内部状态
        self.records: List[Dict[str, Any]] = []
        self.input_files: List[str] = []
        self.min_ts_epoch_s: Optional[float] = None
        self.max_ts_epoch_s: Optional[float] = None
        self.min_ts_utc: Optional[str] = None
        self.max_ts_utc: Optional[str] = None

        self.diagnostic_touched_routes: Set[str] = set()
        self.qualified_routes: Set[str] = set()
        self.disqualification_reasons: Dict[str, int] = {}
        
        self.total_diagnostic_touches = 0
        self.total_qualified = 0
        self.total_disqualified = 0
        self.late_drops = 0
        self.valid_evaluated = 0
        self.v2_math_profitable = 0
        self.reorg_count = 0
        self.disconnect_count = 0
        self.missing_terminal_count = 0

        self.gross_profit_by_token: Dict[str, int] = {}
        self.timing_samples_us: List[int] = []
        self.candidate_outcomes: List[Dict[str, Any]] = []

    def ingest_jsonl_file(self, file_path: str | Path) -> int:
        p = Path(file_path)
        if not p.is_file():
            raise FileNotFoundError(f"Input file not found: {p}")
        
        self.input_files.append(str(p.resolve()))
        lines_read = 0
        with p.open("r", encoding="utf-8") as f:
            for line_no, line in enumerate(f, start=1):
                s = line.strip()
                if not s:
                    continue
                try:
                    rec = json.loads(s)
                except Exception as e:
                    # 记录非法行
                    self.missing_terminal_count += 1
                    continue
                self.ingest_record(rec)
                lines_read += 1
        return lines_read

    def _parse_timestamp(self, rec: Dict[str, Any]) -> Optional[float]:
        # 尝试提取时间戳秒数 (float)
        if "timestamp_epoch_s" in rec:
            return float(rec["timestamp_epoch_s"])
        if "timestamp_mono_ns" in rec:
            return float(rec["timestamp_mono_ns"]) / 1e9
        if "timestamp_utc" in rec:
            try:
                dt_str = str(rec["timestamp_utc"]).replace("Z", "+00:00")
                dt = datetime.fromisoformat(dt_str)
                return dt.timestamp()
            except Exception:
                pass
        return None

    def ingest_record(self, rec: Dict[str, Any]) -> None:
        self.records.append(rec)
        
        # 跟踪时间戳界限
        ts = self._parse_timestamp(rec)
        if ts is not None:
            if self.min_ts_epoch_s is None or ts < self.min_ts_epoch_s:
                self.min_ts_epoch_s = ts
                self.min_ts_utc = rec.get("timestamp_utc", "")
            if self.max_ts_epoch_s is None or ts > self.max_ts_epoch_s:
                self.max_ts_epoch_s = ts
                self.max_ts_utc = rec.get("timestamp_utc", "")

        rec_type = rec.get("record_type", "candidate_eval")
        terminal_status = rec.get("terminal_status", "NORMAL")
        if terminal_status == "REORG":
            self.reorg_count += 1
        elif terminal_status == "DISCONNECTED":
            self.disconnect_count += 1
        elif terminal_status == "MISSING_TERMINAL":
            self.missing_terminal_count += 1

        route = rec.get("route")
        route_key = ""
        if isinstance(route, list):
            route_key = "->".join(str(x) for x in route)
        elif isinstance(route, str):
            route_key = route
        elif "cycle_id" in rec:
            route_key = str(rec["cycle_id"])

        block_num = rec.get("block_number", rec.get("qb_block", 0))
        unique_route_id = f"b{block_num}:{route_key}" if route_key else f"rec_{len(self.records)}"

        # 1. 诊断触碰闭包
        is_diagnostic = rec_type in ("diagnostic_touch", "candidate_eval", "raw_diagnostic")
        if is_diagnostic:
            self.total_diagnostic_touches += 1
            if unique_route_id:
                self.diagnostic_touched_routes.add(unique_route_id)

        # 若仅为纯诊断触碰，不进行报价评估
        if rec_type == "diagnostic_touch":
            if len(self.candidate_outcomes) < 100:
                self.candidate_outcomes.append({
                    "id": unique_route_id,
                    "type": "diagnostic_touch",
                    "status": "TOUCHED_ONLY",
                    "block": block_num,
                })
            return

        # 2. 资格评估 (Qualified vs Disqualified)
        eligibility = rec.get("eligibility", {})
        is_eligible = eligibility.get("is_eligible", False)
        status_code = eligibility.get("status_code", "UNKNOWN")

        if not is_eligible:
            self.total_disqualified += 1
            self.disqualification_reasons[status_code] = self.disqualification_reasons.get(status_code, 0) + 1
            if len(self.candidate_outcomes) < 100:
                self.candidate_outcomes.append({
                    "id": unique_route_id,
                    "type": "candidate_eval",
                    "status": f"REJECTED_{status_code}",
                    "block": block_num,
                })
            return

        self.total_qualified += 1
        if unique_route_id:
            self.qualified_routes.add(unique_route_id)

        # 3. 时序与 Late Drop 检查
        quote_status = rec.get("quote_status", "OK")
        is_late = (quote_status == "LATE_DROP")
        
        # 也可以通过时间戳比对判定 late
        qb1_arrival = rec.get("qb1_arrival_ns", rec.get("qb1_arrival_epoch_s"))
        quote_completed = rec.get("quote_completed_ns", rec.get("quote_completed_epoch_s"))
        if qb1_arrival is not None and quote_completed is not None:
            if quote_completed > qb1_arrival:
                is_late = True

        if is_late:
            self.late_drops += 1
            if len(self.candidate_outcomes) < 100:
                self.candidate_outcomes.append({
                    "id": unique_route_id,
                    "type": "candidate_eval",
                    "status": "LATE_DROP",
                    "block": block_num,
                })
            return

        self.valid_evaluated += 1

        # 4. 计时数据统计
        timing_us = rec.get("eval_duration_us")
        if timing_us is None and "timing_ns" in rec:
            t_info = rec["timing_ns"]
            if "t_candidate_emit_ns" in t_info and "t_ws_receive_ns" in t_info:
                diff = t_info["t_candidate_emit_ns"] - t_info["t_ws_receive_ns"]
                if diff >= 0:
                    timing_us = diff // 1000
        if timing_us is not None and timing_us >= 0:
            self.timing_samples_us.append(int(timing_us))

        # 5. V2 数学报价盈亏统计 (严格 qb+1 单情景)
        v2_quote = rec.get("v2_math_quote", {})
        is_profitable = v2_quote.get("is_profitable", False)
        gross_raw = v2_quote.get("gross_profit_raw", 0)
        quote_token = v2_quote.get("quote_token", "UNKNOWN_TOKEN")

        if is_profitable or gross_raw > 0:
            self.v2_math_profitable += 1
            if quote_token:
                curr = self.gross_profit_by_token.get(quote_token, 0)
                self.gross_profit_by_token[quote_token] = curr + int(gross_raw)

        if len(self.candidate_outcomes) < 100:
            self.candidate_outcomes.append({
                "id": unique_route_id,
                "type": "candidate_eval",
                "status": "PROFITABLE" if is_profitable else "UNPROFITABLE",
                "block": block_num,
                "gross_profit_raw": gross_raw,
                "quote_token": quote_token,
            })

    def analyze(self) -> WindowMetricsSummary:
        now_utc = datetime.now(timezone.utc).isoformat()
        summary = WindowMetricsSummary(
            created_utc=now_utc,
            input_files=list(self.input_files),
            total_records_ingested=len(self.records),
            diagnostic_touched_count=self.total_diagnostic_touches,
            unique_diagnostic_routes=len(self.diagnostic_touched_routes),
            qualified_count=self.total_qualified,
            unique_qualified_routes=len(self.qualified_routes),
            disqualified_count=self.total_disqualified,
            disqualification_reasons=dict(self.disqualification_reasons),
            late_drop_count=self.late_drops,
            valid_evaluated_count=self.valid_evaluated,
            reorg_count=self.reorg_count,
            disconnect_count=self.disconnect_count,
            missing_terminal_count=self.missing_terminal_count,
            gross_profit_by_token_raw=dict(self.gross_profit_by_token),
            candidate_outcomes=list(self.candidate_outcomes),
        )

        # 1. 计算有效时长
        if self.manual_duration_s is not None and self.manual_duration_s > 0:
            summary.raw_span_seconds = float(self.manual_duration_s)
        elif self.min_ts_epoch_s is not None and self.max_ts_epoch_s is not None:
            span = max(0.0, self.max_ts_epoch_s - self.min_ts_epoch_s)
            summary.raw_span_seconds = float(span)
        else:
            summary.raw_span_seconds = 0.0

        summary.window_start_utc = self.min_ts_utc
        summary.window_end_utc = self.max_ts_utc
        summary.gap_duration_seconds = self.gap_duration_s
        effective_dur = max(0.0, summary.raw_span_seconds - summary.gap_duration_seconds)
        summary.effective_duration_seconds = effective_dur

        is_dur_deg = (effective_dur <= 0.0)
        summary.is_duration_degenerate = is_dur_deg

        # 未闭合样本比例
        if len(self.records) > 0:
            unclosed_cnt = self.reorg_count + self.disconnect_count + self.missing_terminal_count
            summary.unclosed_ratio = round(unclosed_cnt / len(self.records), 6)
        else:
            summary.unclosed_ratio = 0.0

        # 2. 速率计算 (严格分母检查)
        if not is_dur_deg and effective_dur > 0:
            hours = effective_dur / 3600.0
            summary.diagnostic_touches_per_hour = round(summary.diagnostic_touched_count / hours, 4)
            summary.qualified_per_hour = round(summary.qualified_count / hours, 4)
            summary.gross_positive_per_hour = round(self.v2_math_profitable / hours, 4)
        else:
            summary.diagnostic_touches_per_hour = None
            summary.qualified_per_hour = None
            summary.gross_positive_per_hour = None

        # 3. 成交率与可盈利率
        # 合约成交率必须硬性输出 UNKNOWN
        summary.contract_fill_rate = "UNKNOWN"
        summary.contract_fill_reason = (
            "3hop execution contract not implemented; no unsigned eth_call or bytecode evidence"
        )

        summary.v2_math_qb1_profitable_count = self.v2_math_profitable
        if summary.valid_evaluated_count > 0:
            summary.v2_math_qb1_profitable_rate = round(
                self.v2_math_profitable / summary.valid_evaluated_count, 6
            )
        else:
            summary.v2_math_qb1_profitable_rate = None

        # 4. USD 利润换算
        summary.usd_pricing_source = self.usd_pricing_source
        if self.usd_pricing_source and self.token_usd_rates:
            total_usd = 0.0
            conversion_possible = True
            for tok, raw_val in self.gross_profit_by_token.items():
                if tok in self.token_usd_rates:
                    # 假设 token_usd_rates 对应单位精度转换已由传入者明确或在此按 raw 计算
                    rate = self.token_usd_rates[tok]
                    total_usd += (raw_val / 1e18) * rate
                else:
                    conversion_possible = False
                    break
            if conversion_possible:
                summary.gross_profit_usd = round(total_usd, 4)
                summary.usd_conversion_note = f"基于定价源 {self.usd_pricing_source} 完成折算"
            else:
                summary.gross_profit_usd = None
                summary.usd_conversion_note = (
                    f"无法完全折算USD，原因是定价源 {self.usd_pricing_source} 缺失部分token汇率"
                )
        else:
            summary.gross_profit_usd = None
            summary.usd_conversion_note = "无法折算USD，原因是无本次窗口实时pricing source"

        # 5. 退化检测 (Degeneracy)
        is_denom_zero = (summary.valid_evaluated_count == 0)
        is_denom_low = (0 < summary.valid_evaluated_count < DEGENERATE_SAMPLE_THRESHOLD)
        is_diag_denom_zero = (summary.diagnostic_touched_count == 0)

        summary.degeneracy = {
            "is_duration_degenerate": is_dur_deg,
            "is_valid_evaluated_zero": is_denom_zero,
            "is_valid_evaluated_low_sample": is_denom_low,
            "valid_sample_count": summary.valid_evaluated_count,
            "sample_threshold": DEGENERATE_SAMPLE_THRESHOLD,
            "sample_deficit": max(0, DEGENERATE_SAMPLE_THRESHOLD - summary.valid_evaluated_count),
            "is_diagnostic_zero": is_diag_denom_zero,
        }

        # 6. 动态生成结论句 (严禁写死静态文本，由变量装配)
        sentences: List[str] = []

        # (a) 时长与有效窗口
        if is_dur_deg:
            sentences.append(
                f"有效公共时长退化（DEGENERATE）：总时长 {summary.raw_span_seconds:.2f}s，"
                f"扣除缺口 {summary.gap_duration_seconds:.2f}s 后有效时长为 {effective_dur:.2f}s <= 0s，"
                f"无法计算有效速率指标。"
            )
        else:
            sentences.append(
                f"有效公共时长为 {effective_dur:.2f}s（总时长 {summary.raw_span_seconds:.2f}s - "
                f"缺口 {summary.gap_duration_seconds:.2f}s，折合 {effective_dur / 3600.0:.4f}h）。"
            )

        # (b) 诊断触碰闭包
        if is_diag_denom_zero:
            sentences.append(
                "诊断触碰闭包样本数 n=0（DEGENERATE）：窗口期内未观测到任何受监控池触碰事件。"
            )
        else:
            rate_str = (
                f"{summary.diagnostic_touches_per_hour:.2f}/h"
                if summary.diagnostic_touches_per_hour is not None
                else "无法折算/h"
            )
            sentences.append(
                f"诊断触碰闭包共记录 {summary.diagnostic_touched_count} 次（去重路径 {summary.unique_diagnostic_routes} 条），"
                f"触碰频次为 {rate_str}。"
            )

        # (c) 资质合格情况
        if summary.qualified_count == 0:
            sentences.append(
                f"资质合格候选数 n=0（QUALIFIED_CANDIDATES_ZERO_DEGENERATE）："
                f"所有 {summary.disqualified_count} 个触碰候选均未通过白名单/税/费资格准入；"
                f"此项表明当前静态配置与证据覆盖退化，不能据此宣称底层市场无三腿机会。"
            )
        else:
            q_rate_str = (
                f"{summary.qualified_per_hour:.2f}/h"
                if summary.qualified_per_hour is not None
                else "无法折算/h"
            )
            sentences.append(
                f"资质合格候选共 {summary.qualified_count} 个（去重路径 {summary.unique_qualified_routes} 条），"
                f"合格率 {summary.qualified_count / max(1, summary.diagnostic_touched_count):.4f}，"
                f"合格候选速率为 {q_rate_str}。"
            )

        # (d) Late Drop
        if summary.late_drop_count > 0:
            drop_ratio = summary.late_drop_count / max(1, summary.qualified_count)
            sentences.append(
                f"时序延迟剔除（Late Drop）：{summary.late_drop_count} 个合格候选因完成时间晚于 qb+1 到达时间被剔除"
                f"（占合格样本比例 {drop_ratio:.4f}），严格不计入有效前向命中。"
            )

        # (e) 样本量与退化判定
        if is_denom_zero:
            sentences.append(
                "有效评估样本量为 0（DEGENERATE）：无任何合格且未迟到的候选样本，"
                "可盈利率与成交率判据处于完全退化状态，排除出总决。"
            )
        elif is_denom_low:
            deficit = DEGENERATE_SAMPLE_THRESHOLD - summary.valid_evaluated_count
            sentences.append(
                f"有效评估样本量偏小（DEGENERATE）：有效样本 n={summary.valid_evaluated_count} < "
                f"统计有效阈值 {DEGENERATE_SAMPLE_THRESHOLD}（差值 Delta={deficit}），"
                f"数据代表性退化，仅供观察，不得混入总裁决。"
            )
        else:
            surplus = summary.valid_evaluated_count - DEGENERATE_SAMPLE_THRESHOLD
            sentences.append(
                f"有效评估样本量充足：有效样本 n={summary.valid_evaluated_count} >= "
                f"阈值 {DEGENERATE_SAMPLE_THRESHOLD}（超出 Delta={surplus}），满足统计判定条件。"
            )

        # (f) 合约成交率 vs 数学可盈利率
        sentences.append(
            f"合约成交率判定：{summary.contract_fill_rate}（原因：{summary.contract_fill_reason}）。"
        )
        if summary.v2_math_qb1_profitable_rate is not None:
            sentences.append(
                f"V2数学qb+1可盈利率：{summary.v2_math_qb1_profitable_rate:.4f}"
                f"（盈利样本 {summary.v2_math_qb1_profitable_count} / 有效样本 {summary.valid_evaluated_count}）。"
            )

        # (g) 毛利与 USD 折算
        if summary.gross_profit_usd is not None:
            sentences.append(
                f"折算毛利：{summary.gross_profit_usd:.4f} USD（{summary.usd_conversion_note}）。"
            )
        else:
            sentences.append(
                f"毛利折算状态：{summary.usd_conversion_note}；"
                f"原生计价币原始单位留存为 {json.dumps(summary.gross_profit_by_token_raw)}。"
            )

        # (h) 掉线与终态缺失
        if summary.unclosed_ratio > 0.0:
            sentences.append(
                f"未闭合与异常样本统计：reorg={summary.reorg_count}，掉线={summary.disconnect_count}，"
                f"缺失终态={summary.missing_terminal_count}，异常样本占比 {summary.unclosed_ratio:.4f}。"
            )

        summary.verdict_sentences = sentences

        if is_dur_deg or is_denom_zero or is_denom_low:
            summary.status = "DEGENERATE"
        else:
            summary.status = "COMPLETED"

        return summary


def build_markdown_report_fragment(summary: WindowMetricsSummary) -> str:
    """
    根据分析摘要生成 Markdown 报告片段，严格遵守反粉饰与数据动态生成原则。
    """
    lines = []
    lines.append("### W-3LEG 真实窗口指标冻结报告 (Window Metrics Freeze Fragment)")
    lines.append("")
    lines.append(f"- **分析状态**: `{summary.status}`")
    lines.append(f"- **分析器版本**: `{summary.analyzer_version}`")
    lines.append(f"- **生成时间 (UTC)**: `{summary.created_utc}`")
    lines.append(f"- **输入文件数**: {len(summary.input_files)}")
    lines.append("")
    
    lines.append("#### 一、窗口与时长统计 (Window & Duration)")
    lines.append(f"- **窗口区间**: `{summary.window_start_utc or 'UNKNOWN'}` 至 `{summary.window_end_utc or 'UNKNOWN'}`")
    lines.append(f"- **总测量时长**: {summary.raw_span_seconds:.2f} s")
    lines.append(f"- **扣除缺口时长**: {summary.gap_duration_seconds:.2f} s")
    lines.append(f"- **有效公共时长**: {summary.effective_duration_seconds:.2f} s ({summary.effective_duration_seconds / 3600.0:.4f} h)")
    lines.append(f"- **时长退化标示**: `{'DEGENERATE' if summary.is_duration_degenerate else 'NORMAL'}`")
    lines.append("")

    lines.append("#### 二、候选分层与流速统计 (Candidate Funnel & Rates)")
    lines.append("| 统计层级 | 样本计数 | 去重路径数 | 每小时流速 (/h) | 口径说明 |")
    lines.append("|---|---|---|---|---|")
    
    t_rate = f"{summary.diagnostic_touches_per_hour:.2f}" if summary.diagnostic_touches_per_hour is not None else "N/A"
    lines.append(f"| 1. 诊断触碰闭包 | {summary.diagnostic_touched_count} | {summary.unique_diagnostic_routes} | {t_rate} | 池变动原始触发，含未合格样本 |")
    
    q_rate = f"{summary.qualified_per_hour:.2f}" if summary.qualified_per_hour is not None else "N/A"
    lines.append(f"| 2. 资质合格候选 | {summary.qualified_count} | {summary.unique_qualified_routes} | {q_rate} | 白名单+税规则+费率校验通过 |")

    lines.append(f"| -- 延迟剔除 (Late Drop) | {summary.late_drop_count} | - | - | 完成晚于 qb+1 到达，独立 drop |")
    lines.append(f"| -- 有效评估样本 | {summary.valid_evaluated_count} | - | - | 合格且前向有效样本 |")

    p_rate = f"{summary.gross_positive_per_hour:.2f}" if summary.gross_positive_per_hour is not None else "N/A"
    lines.append(f"| 3. 毛利为正候选 | {summary.v2_math_qb1_profitable_count} | - | {p_rate} | V2 数学报价 qb+1 毛利 > 0 |")
    lines.append("")

    lines.append("#### 三、核心指标：成交率与毛利 (Execution & Gross Metrics)")
    lines.append(f"- **合约模拟成交率 (contract_fill_rate)**: `{summary.contract_fill_rate}`")
    lines.append(f"  - *判定依据*: {summary.contract_fill_reason}")
    lines.append(f"- **V2 数学报价可盈利率 (v2_math_qb1_profitable_rate)**: `{summary.v2_math_qb1_profitable_rate if summary.v2_math_qb1_profitable_rate is not None else 'DEGENERATE'}`")
    lines.append(f"  - *条件*: 严格互斥仅 qb+1 场景，分母为有效评估候选 n={summary.valid_evaluated_count}")
    lines.append(f"- **毛利折算 (USD)**: `{summary.gross_profit_usd if summary.gross_profit_usd is not None else 'UNKNOWN'}`")
    lines.append(f"  - *定价源与说明*: {summary.usd_conversion_note}")
    lines.append(f"- **原生计价币原始单位毛利**: `{json.dumps(summary.gross_profit_by_token_raw)}`")
    lines.append("")

    lines.append("#### 四、异常与未闭合样本完整度 (Integrity & Anomalies)")
    lines.append(f"- **Reorg 分叉数**: {summary.reorg_count}")
    lines.append(f"- **网络掉线数**: {summary.disconnect_count}")
    lines.append(f"- **缺失终态样本数**: {summary.missing_terminal_count}")
    lines.append(f"- **未闭合样本占比**: {summary.unclosed_ratio:.6f}")
    lines.append("")

    lines.append("#### 五、动态判据裁决陈述 (Dynamic Verdict Sentences)")
    for idx, sentence in enumerate(summary.verdict_sentences, start=1):
        lines.append(f"{idx}. {sentence}")
    lines.append("")

    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="T010W / W-3LEG 真实窗口指标冻结分析器")
    parser.add_argument("--input", "-i", action="append", help="输入 JSONL 文件路径 (可多次指定)")
    parser.add_argument("--duration", type=float, default=None, help="手动指定总时长秒数 (若不指定则由记录时间戳差值计算)")
    parser.add_argument("--gap-duration", type=float, default=0.0, help="扣除的断流或缺口秒数")
    parser.add_argument("--usd-pricing-source", type=str, default=None, help="当前窗口可信 pricing source 名称")
    parser.add_argument("--token-usd-rates", type=str, default=None, help="Token->USD 汇率 JSON 字典")
    parser.add_argument("--output-json", "-o", type=str, default=None, help="完整输出 JSON 文件路径")
    parser.add_argument("--output-markdown", "-m", type=str, default=None, help="Markdown 报告片段输出路径")
    parser.add_argument("--allow-missing-inputs", action="store_true", help="若输入文件不存在则优雅输出 ADAPTER_READY_INPUTS_MISSING")

    args = parser.parse_args()

    token_rates = {}
    if args.token_usd_rates:
        try:
            token_rates = json.loads(args.token_usd_rates)
        except Exception as e:
            sys.stderr.write(f"Warning: Failed to parse token-usd-rates: {e}\n")

    input_paths = args.input or []
    missing_files = [p for p in input_paths if not Path(p).is_file()]

    if missing_files and args.allow_missing_inputs:
        # 输入未就绪，输出 ADAPTER_READY_INPUTS_MISSING
        now_utc = datetime.now(timezone.utc).isoformat()
        summary = WindowMetricsSummary(
            created_utc=now_utc,
            status="INPUTS_MISSING",
            inputs_present=False,
            input_files=input_paths,
            verdict_sentences=[
                "指标分析适配器就绪（ADAPTER_READY_INPUTS_MISSING）：指定输入原件尚未生成或路径不存在，"
                "不伪造指标数据，等待 G2 或真实窗口采样输出。"
            ],
        )
        if args.output_json:
            p_out = Path(args.output_json)
            p_out.parent.mkdir(parents=True, exist_ok=True)
            p_out.write_text(json.dumps(asdict(summary), indent=2, ensure_ascii=False), encoding="utf-8")
        if args.output_markdown:
            p_md = Path(args.output_markdown)
            p_md.parent.mkdir(parents=True, exist_ok=True)
            p_md.write_text(build_markdown_report_fragment(summary), encoding="utf-8")
        print("ADAPTER_READY_INPUTS_MISSING: Inputs missing, summary written.")
        return 0

    analyzer = WindowMetricsAnalyzer(
        duration_s=args.duration,
        gap_duration_s=args.gap_duration,
        usd_pricing_source=args.usd_pricing_source,
        token_usd_rates=token_rates,
    )

    total_lines = 0
    for p_str in input_paths:
        p = Path(p_str)
        if p.is_file():
            total_lines += analyzer.ingest_jsonl_file(p)
        else:
            sys.stderr.write(f"File not found: {p}\n")
            return 1

    summary = analyzer.analyze()

    if args.output_json:
        p_out = Path(args.output_json)
        p_out.parent.mkdir(parents=True, exist_ok=True)
        p_out.write_text(json.dumps(asdict(summary), indent=2, ensure_ascii=False), encoding="utf-8")

    if args.output_markdown:
        p_md = Path(args.output_markdown)
        p_md.parent.mkdir(parents=True, exist_ok=True)
        p_md.write_text(build_markdown_report_fragment(summary), encoding="utf-8")

    print(f"Analysis completed: status={summary.status}, ingested={total_lines} lines.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
