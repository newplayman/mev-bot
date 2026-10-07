#!/usr/bin/env python3
"""tools/tri3/forward_summary.py

Stdlib streaming diagnostic analyzer for tri3 decisions & stats JSONL streams.
Strictly offline, bounded-stream read, dynamic formula assembly, no hardcoded conclusions.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import sys
from typing import Any, Dict, Iterator, List, Optional, Tuple


def stream_bounded_lines(
    filepath: Optional[str],
    chunk_size: int = 65536,
) -> Tuple[Optional[Dict[str, Any]], Iterator[Tuple[int, str]]]:
    """Capture initial file size, read bounded bytes up to initial size,

    yield complete lines, exclude trailing partial line, and return provenance.
    """
    if not filepath or not os.path.exists(filepath):
        return None, iter(())

    initial_size = os.path.getsize(filepath)
    if initial_size == 0:
        provenance = {
            "filepath": filepath,
            "initial_size_bytes": 0,
            "bounded_bytes_read": 0,
            "complete_lines_count": 0,
            "trailing_partial_line_dropped": False,
            "trailing_partial_bytes_dropped": 0,
            "sha256_prefix": hashlib.sha256(b"").hexdigest(),
        }
        return provenance, iter(())

    def _line_generator() -> Iterator[Tuple[int, str, Dict[str, Any]]]:
        hasher = hashlib.sha256()
        bytes_remaining = initial_size
        buffer = bytearray()
        line_idx = 0
        complete_lines = 0

        with open(filepath, "rb") as f:
            while bytes_remaining > 0:
                to_read = min(chunk_size, bytes_remaining)
                chunk = f.read(to_read)
                if not chunk:
                    break
                hasher.update(chunk)
                buffer.extend(chunk)
                bytes_remaining -= len(chunk)

                while True:
                    nl_pos = buffer.find(b"\n")
                    if nl_pos == -1:
                        break
                    raw_line = buffer[:nl_pos]
                    del buffer[: nl_pos + 1]
                    line_idx += 1
                    complete_lines += 1
                    try:
                        line_str = raw_line.decode("utf-8", errors="replace")
                    except Exception:
                        line_str = ""
                    yield (line_idx, line_str, {})

        trailing_dropped = False
        trailing_bytes = 0
        if len(buffer) > 0:
            # Trailing partial line within the initial_size boundary (not ending with \n)
            trailing_dropped = True
            trailing_bytes = len(buffer)
            buffer.clear()

        # Meta closure
        provenance = {
            "filepath": filepath,
            "initial_size_bytes": initial_size,
            "bounded_bytes_read": initial_size - bytes_remaining,
            "complete_lines_count": complete_lines,
            "trailing_partial_line_dropped": trailing_dropped,
            "trailing_partial_bytes_dropped": trailing_bytes,
            "sha256_prefix": hasher.hexdigest(),
        }
        yield (-1, "", provenance)

    gen = _line_generator()

    # We need to expose provenance even if not consumed, but since it finishes at end of stream,
    # we can run a wrapper generator that captures the final meta tuple.
    provenance_box: Dict[str, Any] = {}

    def _user_iterator() -> Iterator[Tuple[int, str]]:
        for line_no, line_str, meta in gen:
            if line_no == -1:
                provenance_box.update(meta)
                return
            yield line_no, line_str

    return provenance_box, _user_iterator()


def is_finite_number(val: Any) -> bool:
    if isinstance(val, (int, float)) and not isinstance(val, bool):
        return not (math.isnan(val) or math.isinf(val))
    return False


class DecisionsAnalyzer:
    def __init__(self) -> None:
        self.total_lines_read: int = 0
        self.valid_json_count: int = 0
        self.json_parse_errors: int = 0

        # state_complete counts
        self.state_complete_true_count: int = 0
        self.state_complete_false_count: int = 0
        self.state_complete_unknown_count: int = 0
        self.state_incomplete_reasons: Dict[str, int] = {}

        # net_usd counts for complete == True
        self.complete_net_known_count: int = 0
        self.complete_net_missing_count: int = 0
        self.complete_net_positive_count: int = 0
        self.complete_net_zero_count: int = 0
        self.complete_net_negative_count: int = 0
        self.complete_net_min: Optional[float] = None
        self.complete_net_max: Optional[float] = None
        self.complete_net_sum: float = 0.0

        # Incomplete rows net isolation
        self.incomplete_net_positive_count: int = 0
        self.incomplete_net_zero_count: int = 0
        self.incomplete_net_negative_count: int = 0
        self.incomplete_net_missing_count: int = 0

        # Blocks and timestamps
        self.min_block: Optional[int] = None
        self.max_block: Optional[int] = None
        self.min_block_ts: Optional[float] = None
        self.max_block_ts: Optional[float] = None

        # hooked_skipped (non-additive, range/max only)
        self.hooked_skipped_min: Optional[int] = None
        self.hooked_skipped_max: Optional[int] = None
        self.hooked_skipped_latest: Optional[int] = None

        # Samples: up to 50 positive complete samples
        self.positive_samples: List[Dict[str, Any]] = []

    def feed_line(self, raw_line: str) -> None:
        self.total_lines_read += 1
        line_clean = raw_line.strip()
        if not line_clean:
            return

        try:
            row = json.loads(line_clean)
            if not isinstance(row, dict):
                self.json_parse_errors += 1
                return
        except Exception:
            self.json_parse_errors += 1
            return

        self.valid_json_count += 1

        # Block & ts tracking
        block_val = row.get("block")
        if isinstance(block_val, int):
            if self.min_block is None or block_val < self.min_block:
                self.min_block = block_val
            if self.max_block is None or block_val > self.max_block:
                self.max_block = block_val

        ts_val = row.get("block_ts")
        if is_finite_number(ts_val):
            ts_float = float(ts_val)
            if self.min_block_ts is None or ts_float < self.min_block_ts:
                self.min_block_ts = ts_float
            if self.max_block_ts is None or ts_float > self.max_block_ts:
                self.max_block_ts = ts_float

        # hooked_skipped tracking (strictly non-additive)
        hs_val = row.get("hooked_skipped")
        if isinstance(hs_val, int):
            self.hooked_skipped_latest = hs_val
            if self.hooked_skipped_min is None or hs_val < self.hooked_skipped_min:
                self.hooked_skipped_min = hs_val
            if self.hooked_skipped_max is None or hs_val > self.hooked_skipped_max:
                self.hooked_skipped_max = hs_val

        # state_complete assessment
        state_complete = row.get("state_complete")
        net_usd = row.get("net_usd")
        has_finite_net = is_finite_number(net_usd)

        if state_complete is True:
            self.state_complete_true_count += 1
            if has_finite_net:
                net_val = float(net_usd)
                self.complete_net_known_count += 1
                self.complete_net_sum += net_val
                if self.complete_net_min is None or net_val < self.complete_net_min:
                    self.complete_net_min = net_val
                if self.complete_net_max is None or net_val > self.complete_net_max:
                    self.complete_net_max = net_val

                if net_val > 0:
                    self.complete_net_positive_count += 1
                    if len(self.positive_samples) < 50:
                        self.positive_samples.append(dict(row))
                elif net_val == 0:
                    self.complete_net_zero_count += 1
                else:
                    self.complete_net_negative_count += 1
            else:
                self.complete_net_missing_count += 1
        elif state_complete is False:
            self.state_complete_false_count += 1
            reason = str(row.get("state_incomplete_reason") or "UNSPECIFIED_REASON")
            self.state_incomplete_reasons[reason] = self.state_incomplete_reasons.get(reason, 0) + 1

            if has_finite_net:
                net_val = float(net_usd)
                if net_val > 0:
                    self.incomplete_net_positive_count += 1
                elif net_val == 0:
                    self.incomplete_net_zero_count += 1
                else:
                    self.incomplete_net_negative_count += 1
            else:
                self.incomplete_net_missing_count += 1
        else:
            self.state_complete_unknown_count += 1
            reason = str(row.get("state_incomplete_reason") or "STATE_COMPLETE_NOT_BOOLEAN")
            self.state_incomplete_reasons[reason] = self.state_incomplete_reasons.get(reason, 0) + 1

            if has_finite_net:
                net_val = float(net_usd)
                if net_val > 0:
                    self.incomplete_net_positive_count += 1
                elif net_val == 0:
                    self.incomplete_net_zero_count += 1
                else:
                    self.incomplete_net_negative_count += 1
            else:
                self.incomplete_net_missing_count += 1

    def export_dict(self) -> Dict[str, Any]:
        hooked_range = None
        if self.hooked_skipped_min is not None and self.hooked_skipped_max is not None:
            hooked_range = self.hooked_skipped_max - self.hooked_skipped_min

        block_span = None
        if self.min_block is not None and self.max_block is not None:
            block_span = self.max_block - self.min_block + 1

        time_span_s = None
        if self.min_block_ts is not None and self.max_block_ts is not None:
            time_span_s = self.max_block_ts - self.min_block_ts

        return {
            "total_lines_read": self.total_lines_read,
            "valid_json_count": self.valid_json_count,
            "json_parse_errors": self.json_parse_errors,
            "state_complete_true_count": self.state_complete_true_count,
            "state_complete_false_count": self.state_complete_false_count,
            "state_complete_unknown_count": self.state_complete_unknown_count,
            "state_incomplete_reasons": dict(self.state_incomplete_reasons),
            "complete_net_known_count": self.complete_net_known_count,
            "complete_net_missing_count": self.complete_net_missing_count,
            "complete_net_positive_count": self.complete_net_positive_count,
            "complete_net_zero_count": self.complete_net_zero_count,
            "complete_net_negative_count": self.complete_net_negative_count,
            "complete_net_min": self.complete_net_min,
            "complete_net_max": self.complete_net_max,
            "complete_net_sum_raw_only": self.complete_net_sum,
            "incomplete_net_positive_count": self.incomplete_net_positive_count,
            "incomplete_net_zero_count": self.incomplete_net_zero_count,
            "incomplete_net_negative_count": self.incomplete_net_negative_count,
            "incomplete_net_missing_count": self.incomplete_net_missing_count,
            "min_block": self.min_block,
            "max_block": self.max_block,
            "block_span": block_span,
            "min_block_ts": self.min_block_ts,
            "max_block_ts": self.max_block_ts,
            "time_span_s": time_span_s,
            "hooked_skipped_min": self.hooked_skipped_min,
            "hooked_skipped_max": self.hooked_skipped_max,
            "hooked_skipped_range": hooked_range,
            "hooked_skipped_latest": self.hooked_skipped_latest,
            "positive_sample_count": len(self.positive_samples),
            "positive_samples": self.positive_samples,
        }


class StatsAnalyzer:
    def __init__(self, max_rps_configured: float = 25.0) -> None:
        self.max_rps_configured: float = max_rps_configured
        self.total_lines_read: int = 0
        self.valid_json_count: int = 0
        self.json_parse_errors: int = 0

        self.min_ts: Optional[float] = None
        self.max_ts: Optional[float] = None

        self.latest_fwd_total: Optional[int] = None
        self.min_fwd_total: Optional[int] = None
        self.max_fwd_total: Optional[int] = None

        self.latest_rps_60s: Optional[float] = None
        self.max_rps_60s: Optional[float] = None

        self.latest_rps_avg: Optional[float] = None
        self.max_rps_avg: Optional[float] = None

        self.latest_paused_s_total: Optional[float] = None
        self.latest_paused_now: Optional[bool] = None

        self.latest_errors: Optional[int] = None
        self.max_errors: Optional[int] = None

        self.latest_denied: Optional[int] = None
        self.max_denied: Optional[int] = None

        self.latest_last_lag_s: Optional[float] = None
        self.min_last_lag_s: Optional[float] = None
        self.max_last_lag_s: Optional[float] = None

    def feed_line(self, raw_line: str) -> None:
        self.total_lines_read += 1
        line_clean = raw_line.strip()
        if not line_clean:
            return

        try:
            row = json.loads(line_clean)
            if not isinstance(row, dict):
                self.json_parse_errors += 1
                return
        except Exception:
            self.json_parse_errors += 1
            return

        self.valid_json_count += 1

        ts_val = row.get("ts")
        if is_finite_number(ts_val):
            ts_f = float(ts_val)
            if self.min_ts is None or ts_f < self.min_ts:
                self.min_ts = ts_f
            if self.max_ts is None or ts_f > self.max_ts:
                self.max_ts = ts_f

        fwd_total = row.get("fwd_total")
        if isinstance(fwd_total, int):
            self.latest_fwd_total = fwd_total
            if self.min_fwd_total is None or fwd_total < self.min_fwd_total:
                self.min_fwd_total = fwd_total
            if self.max_fwd_total is None or fwd_total > self.max_fwd_total:
                self.max_fwd_total = fwd_total

        rps_60s = row.get("rps_60s")
        if is_finite_number(rps_60s):
            val = float(rps_60s)
            self.latest_rps_60s = val
            if self.max_rps_60s is None or val > self.max_rps_60s:
                self.max_rps_60s = val

        rps_avg = row.get("rps_avg")
        if is_finite_number(rps_avg):
            val = float(rps_avg)
            self.latest_rps_avg = val
            if self.max_rps_avg is None or val > self.max_rps_avg:
                self.max_rps_avg = val

        paused_s = row.get("paused_s_total")
        if is_finite_number(paused_s):
            self.latest_paused_s_total = float(paused_s)

        paused_now = row.get("paused_now")
        if isinstance(paused_now, bool):
            self.latest_paused_now = paused_now

        errors = row.get("errors")
        if isinstance(errors, int):
            self.latest_errors = errors
            if self.max_errors is None or errors > self.max_errors:
                self.max_errors = errors

        denied = row.get("denied")
        if isinstance(denied, int):
            self.latest_denied = denied
            if self.max_denied is None or denied > self.max_denied:
                self.max_denied = denied

        last_lag = row.get("last_lag_s")
        if is_finite_number(last_lag):
            val = float(last_lag)
            self.latest_last_lag_s = val
            if self.min_last_lag_s is None or val < self.min_last_lag_s:
                self.min_last_lag_s = val
            if self.max_last_lag_s is None or val > self.max_last_lag_s:
                self.max_last_lag_s = val

    def export_dict(self) -> Dict[str, Any]:
        has_stats = self.valid_json_count > 0
        if not has_stats:
            return {
                "status": "MISSING",
                "max_rps_configured": self.max_rps_configured,
                "total_lines_read": self.total_lines_read,
                "valid_json_count": self.valid_json_count,
                "latest_fwd_total": None,
                "latest_rps_60s": None,
                "max_rps_60s": None,
                "diff_latest_rps_to_cap": None,
                "diff_max_rps_to_cap": None,
                "latest_rps_avg": None,
                "latest_paused_s_total": None,
                "latest_paused_now": None,
                "latest_errors": None,
                "latest_denied": None,
                "latest_last_lag_s": None,
            }

        diff_latest = None
        if self.latest_rps_60s is not None:
            diff_latest = round(self.latest_rps_60s - self.max_rps_configured, 4)

        diff_max = None
        if self.max_rps_60s is not None:
            diff_max = round(self.max_rps_60s - self.max_rps_configured, 4)

        return {
            "status": "RECORDED",
            "max_rps_configured": self.max_rps_configured,
            "total_lines_read": self.total_lines_read,
            "valid_json_count": self.valid_json_count,
            "min_ts": self.min_ts,
            "max_ts": self.max_ts,
            "latest_fwd_total": self.latest_fwd_total,
            "min_fwd_total": self.min_fwd_total,
            "max_fwd_total": self.max_fwd_total,
            "latest_rps_60s": self.latest_rps_60s,
            "max_rps_60s": self.max_rps_60s,
            "diff_latest_rps_to_cap": diff_latest,
            "diff_max_rps_to_cap": diff_max,
            "latest_rps_avg": self.latest_rps_avg,
            "max_rps_avg": self.max_rps_avg,
            "latest_paused_s_total": self.latest_paused_s_total,
            "latest_paused_now": self.latest_paused_now,
            "latest_errors": self.latest_errors,
            "max_errors": self.max_errors,
            "latest_denied": self.latest_denied,
            "max_denied": self.max_denied,
            "latest_last_lag_s": self.latest_last_lag_s,
            "min_last_lag_s": self.min_last_lag_s,
            "max_last_lag_s": self.max_last_lag_s,
        }


def assemble_verdicts(
    dec_meta: Optional[Dict[str, Any]],
    dec_data: Dict[str, Any],
    stats_meta: Optional[Dict[str, Any]],
    stats_data: Dict[str, Any],
) -> Dict[str, Any]:
    """Assemble verdicts dynamically from numerical criteria.

    Strict rules:
    - No static conclusion sentence.
    - No adjective without exact delta and value.
    - Explicit DEGENERATE flag when denominator is 0.
    - Negative observation is explicitly valid.
    """
    n_known_net = dec_data["complete_net_known_count"]
    n_pos = dec_data["complete_net_positive_count"]
    n_zero = dec_data["complete_net_zero_count"]
    n_neg = dec_data["complete_net_negative_count"]
    n_complete = dec_data["state_complete_true_count"]
    n_incomplete = dec_data["state_complete_false_count"] + dec_data["state_complete_unknown_count"]

    is_degenerate = False
    degenerate_reason: Optional[str] = None
    net_verdict_key = ""
    net_verdict_text = ""

    if n_known_net == 0:
        is_degenerate = True
        degenerate_reason = (
            f"[DEGENERATE] 有效完备净额样本量分母 n_known_net={n_known_net} (总完备行数 n_complete={n_complete})，"
            f"分母为0导致正负收益率判据退化，已显式排除出总收益裁决"
        )
        net_verdict_key = "DEGENERATE"
        net_verdict_text = (
            f"判据退化 (DEGENERATE)：完备且有限净额样本数={n_known_net}。分母为0，无法计算正负比率。"
            f"结论为负或无数据是可接受、甚至预期的结果，不要粉饰。"
        )
    else:
        pos_ratio = n_pos / n_known_net
        neg_ratio = n_neg / n_known_net
        zero_ratio = n_zero / n_known_net
        pos_diff_from_half = pos_ratio - 0.5

        if n_pos == 0:
            net_verdict_key = "NEGATIVE_OBSERVATION"
            net_verdict_text = (
                f"观测结论为负：完备有限样本数 n={n_known_net}；正净额样本数={n_pos}（占比 0.00%，距基准 50% 差值 -0.5000）；"
                f"负净额样本数={n_neg}（占比 {neg_ratio*100:.2f}%）；零净额样本数={n_zero}（占比 {zero_ratio*100:.2f}%）。"
                f"明确告知：结论为负是可接受、甚至预期的结果，不要粉饰。"
            )
        else:
            net_verdict_key = "POSITIVE_CANDIDATE_OBSERVED"
            net_verdict_text = (
                f"观测到正收益候选：完备有限样本数 n={n_known_net}；正净额样本数={n_pos}（占比 {pos_ratio*100:.2f}%，距基准 50% 差值 {pos_diff_from_half:+.4f}）；"
                f"负净额样本数={n_neg}（占比 {neg_ratio*100:.2f}%）；零净额样本数={n_zero}（占比 {zero_ratio*100:.2f}%）。"
            )

    # 声明与口径约束
    pnl_statement = (
        "统计口径：单事件 net_usd 仅代表瞬时触发候选之理论差额，禁止将逐事件净额简单累加呈现为策略 PnL 或 EV；"
        f"当前数据流中已排除非完备行高估净额（非完备正净额行数={dec_data['incomplete_net_positive_count']}）；"
        "同一区块内可能持续存在重复候选，无法折算去重后机会率，原因是输入仅为逐事件未去重原始候选流。"
    )

    # 执行凭据判定
    execution_evidence_present = False
    action_verdict = (
        "CONTINUE_OBSERVE (继续观察)"
        if not execution_evidence_present
        else "EXECUTION_RECORDED"
    )
    execution_verdict_text = (
        "裁决状态：CONTINUE_OBSERVE；原因：无实际链上执行与 Gas 成本凭据，无法折算实际执行净收益率，"
        "原因是缺少链上执行凭据。"
    )

    # Stats 评价
    stats_status = stats_data.get("status")
    stats_verdict_text = ""
    if stats_status == "MISSING":
        stats_verdict_text = "无法折算转发速率与容量差值，原因是 stats 数据源缺失或无有效记录。"
    else:
        latest_rps = stats_data.get("latest_rps_60s")
        max_rps_val = stats_data.get("max_rps_60s")
        cap = stats_data.get("max_rps_configured")
        diff_latest = stats_data.get("diff_latest_rps_to_cap")
        diff_max = stats_data.get("diff_max_rps_to_cap")
        stats_verdict_text = (
            f"流控观测：配置上限 max_rps={cap}；最新 60s RPS={latest_rps} (差值 {diff_latest:+.4f})；"
            f"观测最大 60s RPS={max_rps_val} (差值 {diff_max:+.4f})；最新错误数 errors={stats_data.get('latest_errors')}；"
            f"最新时延 lag={stats_data.get('latest_last_lag_s')}s；paused_now={stats_data.get('latest_paused_now')}。"
            f"标记说明：健康检查探针与转发共享令牌桶配额，但本统计仅含转发事件，不包含健康检查探针；"
            f"令牌桶机制允许短时突发，以上速率仅作观测标记，不作为确定性违规裁决。"
        )

    return {
        "is_degenerate": is_degenerate,
        "degenerate_reason": degenerate_reason,
        "net_verdict_key": net_verdict_key,
        "net_verdict_text": net_verdict_text,
        "pnl_statement": pnl_statement,
        "action_verdict": action_verdict,
        "execution_verdict_text": execution_verdict_text,
        "stats_verdict_text": stats_verdict_text,
    }


def render_markdown_report(
    dec_meta: Optional[Dict[str, Any]],
    dec_data: Dict[str, Any],
    stats_meta: Optional[Dict[str, Any]],
    stats_data: Dict[str, Any],
    verdicts: Dict[str, Any],
) -> str:
    md_lines: List[str] = []

    md_lines.append("# TRI3 转发诊断分析报告 (Forward Summary)")
    md_lines.append("")
    md_lines.append("> 本报告严格基于离线输入前缀流式计算生成。禁止预先写死结论，所有结论句均随数据动态翻转。明确告知：结论为负是可接受、甚至预期的结果，不要粉饰。")
    md_lines.append("")

    # 1. 数据来源与溯源 (Provenance)
    md_lines.append("## 1. 数据源与边界完整性 (Provenance)")
    md_lines.append("")
    md_lines.append("| 数据源 | 文件路径 | 起始捕获字节 | 读取字节数 | 完整行数 | 截断半行丢弃 | 截断丢弃字节 | SHA-256 前缀哈希 |")
    md_lines.append("|---|---|---|---|---|---|---|---|")

    def _format_prov_row(name: str, meta: Optional[Dict[str, Any]]) -> str:
        if not meta:
            return f"| {name} | 未提供/不存在 | 无法折算 | 无法折算 | 0 | 否 | 0 | 无法折算 (原因: 文件缺失) |"
        return (
            f"| {name} | `{meta.get('filepath')}` | {meta.get('initial_size_bytes')} | "
            f"{meta.get('bounded_bytes_read')} | {meta.get('complete_lines_count')} | "
            f"{'是' if meta.get('trailing_partial_line_dropped') else '否'} | "
            f"{meta.get('trailing_partial_bytes_dropped')} | `{meta.get('sha256_prefix')}` |"
        )

    md_lines.append(_format_prov_row("Decisions", dec_meta))
    md_lines.append(_format_prov_row("Stats", stats_meta))
    md_lines.append("")

    # 2. 状态完备性与原因分布
    md_lines.append("## 2. 状态完备性统计 (State Completeness)")
    md_lines.append("")
    md_lines.append(f"- **总行数**: {dec_data['total_lines_read']}")
    md_lines.append(f"- **有效 JSON 行数**: {dec_data['valid_json_count']}")
    md_lines.append(f"- **JSON 解析异常行数**: {dec_data['json_parse_errors']}")
    md_lines.append(f"- **完备状态 (`state_complete == True`)**: {dec_data['state_complete_true_count']}")
    md_lines.append(f"- **未完备状态 (`state_complete == False`)**: {dec_data['state_complete_false_count']}")
    md_lines.append(f"- **未识别/非布尔状态 (`unknown`)**: {dec_data['state_complete_unknown_count']}")
    md_lines.append("")

    md_lines.append("### 2.1 未完备原因分布")
    if dec_data["state_incomplete_reasons"]:
        md_lines.append("| 未完备原因 (`state_incomplete_reason`) | 频次 | 占比 |")
        md_lines.append("|---|---|---|")
        total_incomp = dec_data["state_complete_false_count"] + dec_data["state_complete_unknown_count"]
        for reason, count in sorted(dec_data["state_incomplete_reasons"].items(), key=lambda x: -x[1]):
            ratio = (count / total_incomp) * 100.0 if total_incomp > 0 else 0.0
            md_lines.append(f"| `{reason}` | {count} | {ratio:.2f}% |")
    else:
        md_lines.append("无未完备原因记录（无未完备行）。")
    md_lines.append("")

    # 3. 净收益与口径约束
    md_lines.append("## 3. 净收益指标与口径约束 (Net USD & Constraints)")
    md_lines.append("")
    md_lines.append(f"> **判据退化检测**: {'【DEGENERATE】' if verdicts['is_degenerate'] else '正常'}")
    if verdicts["is_degenerate"]:
        md_lines.append(f"> 详细说明: {verdicts['degenerate_reason']}")
        md_lines.append("")

    md_lines.append(f"- **完备已知净额样本分母 (`n_known_net`)**: {dec_data['complete_net_known_count']}")
    md_lines.append(f"- **完备但缺失/非有限净额样本数**: {dec_data['complete_net_missing_count']}")
    md_lines.append(f"- **完备正净额样本数 (`net_usd > 0`)**: {dec_data['complete_net_positive_count']}")
    md_lines.append(f"- **完备零净额样本数 (`net_usd == 0`)**: {dec_data['complete_net_zero_count']}")
    md_lines.append(f"- **完备负净额样本数 (`net_usd < 0`)**: {dec_data['complete_net_negative_count']}")
    md_lines.append(f"- **完备样本最小净额**: {dec_data['complete_net_min'] if dec_data['complete_net_min'] is not None else '无法折算，原因是无有效样本'}")
    md_lines.append(f"- **完备样本最大净额**: {dec_data['complete_net_max'] if dec_data['complete_net_max'] is not None else '无法折算，原因是无有效样本'}")
    md_lines.append(f"- **隔离统计 - 未完备行含正净额数**: {dec_data['incomplete_net_positive_count']} (严格隔离，未混入完备正净额)")
    md_lines.append("")
    md_lines.append(f"> **口径警告**: {verdicts['pnl_statement']}")
    md_lines.append("")

    # 4. 区块与时间跨度、hooked_skipped
    md_lines.append("## 4. 区块跨度与非累加指标 (Blocks, Time, Hooked Skipped)")
    md_lines.append("")
    md_lines.append(f"- **区块区间**: [{dec_data['min_block']}, {dec_data['max_block']}] (跨度 {dec_data['block_span']} 区块)")
    md_lines.append(f"- **区块时间戳区间**: [{dec_data['min_block_ts']}, {dec_data['max_block_ts']}] (时长 {dec_data['time_span_s']} 秒)")
    md_lines.append(
        f"- **hooked_skipped (严格非累加指标)**: min={dec_data['hooked_skipped_min']}, "
        f"max={dec_data['hooked_skipped_max']}, range={dec_data['hooked_skipped_range']}, "
        f"latest={dec_data['hooked_skipped_latest']} (说明: 跨行重复出现，非累加计数，严禁求和)"
    )
    md_lines.append("")

    # 5. 转发运行监控 (Stats)
    md_lines.append("## 5. 转发运行监控与流控观测 (Stats & Rate Limits)")
    md_lines.append("")
    if stats_data.get("status") == "MISSING":
        md_lines.append("- **Stats 状态**: MISSING (缺失或无记录，指标保持为缺失，不填0)")
        md_lines.append(f"- **说明**: {verdicts['stats_verdict_text']}")
    else:
        md_lines.append(f"- **配置最大 RPS (`max_rps`)**: {stats_data.get('max_rps_configured')}")
        md_lines.append(f"- **最新 60s RPS**: {stats_data.get('latest_rps_60s')} (距配置差值 {stats_data.get('diff_latest_rps_to_cap'):+.4f})")
        md_lines.append(f"- **峰值 60s RPS**: {stats_data.get('max_rps_60s')} (距配置差值 {stats_data.get('diff_max_rps_to_cap'):+.4f})")
        md_lines.append(f"- **最新累计转发总数 (`fwd_total`)**: {stats_data.get('latest_fwd_total')}")
        md_lines.append(f"- **最新错误数 (`errors`)**: {stats_data.get('latest_errors')} (峰值 {stats_data.get('max_errors')})")
        md_lines.append(f"- **最新拒绝数 (`denied`)**: {stats_data.get('latest_denied')}")
        md_lines.append(f"- **最新时延 (`last_lag_s`)**: {stats_data.get('latest_last_lag_s')}s (min={stats_data.get('min_last_lag_s')}s, max={stats_data.get('max_last_lag_s')}s)")
        md_lines.append(f"- **暂停状态 (`paused_now`)**: {stats_data.get('latest_paused_now')} (累计暂停 {stats_data.get('latest_paused_s_total')}s)")
        md_lines.append("")
        md_lines.append(f"> {verdicts['stats_verdict_text']}")
    md_lines.append("")

    # 6. 正净收益样本采样 (最多 50 个)
    md_lines.append("## 6. 正净收益样本采样 (Positive Samples, Max 50)")
    md_lines.append("")
    sample_count = len(dec_data["positive_samples"])
    md_lines.append(f"- **采样总数**: {sample_count} (上限 50，避免全行内存蓄积)")
    if sample_count > 0:
        md_lines.append("```json")
        md_lines.append(json.dumps(dec_data["positive_samples"][:5], ensure_ascii=False, indent=2))
        if sample_count > 5:
            md_lines.append(f"// ... 余下 {sample_count - 5} 条样本已记录于 summary.json")
        md_lines.append("```")
    else:
        md_lines.append("无完备正净收益样本。")
    md_lines.append("")

    # 7. 裁决与诊断汇总
    md_lines.append("## 7. 动态诊断裁决 (Diagnostic Verdicts)")
    md_lines.append("")
    md_lines.append(f"- **净额判据裁决**: {verdicts['net_verdict_text']}")
    md_lines.append(f"- **执行证据裁决**: {verdicts['execution_verdict_text']}")
    md_lines.append("")

    return "\n".join(md_lines)


def run_pipeline(
    decisions_path: Optional[str],
    stats_path: Optional[str],
    out_dir: str,
    max_rps: float = 25.0,
) -> Tuple[Dict[str, Any], str]:
    dec_meta, dec_lines = stream_bounded_lines(decisions_path)
    dec_analyzer = DecisionsAnalyzer()
    for _, line in dec_lines:
        dec_analyzer.feed_line(line)
    dec_data = dec_analyzer.export_dict()

    stats_meta, stats_lines = stream_bounded_lines(stats_path)
    stats_analyzer = StatsAnalyzer(max_rps_configured=max_rps)
    for _, line in stats_lines:
        stats_analyzer.feed_line(line)
    stats_data = stats_analyzer.export_dict()

    verdicts = assemble_verdicts(dec_meta, dec_data, stats_meta, stats_data)
    md_report = render_markdown_report(dec_meta, dec_data, stats_meta, stats_data, verdicts)

    summary_json_obj = {
        "metadata": {
            "analyzer": "tools/tri3/forward_summary.py",
            "version": "1.0.0",
        },
        "decisions_provenance": dec_meta,
        "decisions_metrics": dec_data,
        "stats_provenance": stats_meta,
        "stats_metrics": stats_data,
        "verdicts": verdicts,
    }

    os.makedirs(out_dir, exist_ok=True)
    json_path = os.path.join(out_dir, "summary.json")
    md_path = os.path.join(out_dir, "summary.md")

    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(summary_json_obj, f, ensure_ascii=False, indent=2)

    with open(md_path, "w", encoding="utf-8") as f:
        f.write(md_report)

    return summary_json_obj, md_report


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Stdlib streaming diagnostic analyzer for tri3 forward decisions & stats JSONL."
    )
    parser.add_argument("--decisions", type=str, default=None, help="Path to decisions JSONL")
    parser.add_argument("--stats", type=str, default=None, help="Path to stats JSONL")
    parser.add_argument("--out-dir", type=str, default="./out", help="Directory for summary outputs")
    parser.add_argument("--max-rps", type=float, default=25.0, help="Configured max RPS cap")

    args = parser.parse_args()
    summary_obj, _ = run_pipeline(
        decisions_path=args.decisions,
        stats_path=args.stats,
        out_dir=args.out_dir,
        max_rps=args.max_rps,
    )
    print(f"[forward_summary] Diagnostics complete. Verdict: {summary_obj['verdicts']['net_verdict_key']}")


if __name__ == "__main__":
    main()
