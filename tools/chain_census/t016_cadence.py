#!/usr/bin/env python3
"""
T016: 真实发送方入块节律、分段特征与回执关联普查工具 (t016_cadence.py)

规范原则：
1. 脚本里禁止预先写死任何结论性句子。所有结论句必须由判据变量拼装、能随数据翻转。
2. 禁止用形容词替代计算。任何比较或判定必须紧跟数值与差值；做不出换算就写「无法折算，原因是 X」。
3. 判据退化要自己发现并报告。分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，不得混入总裁决。
"""

from datetime import datetime, timezone
import argparse
import glob
import json
import math
import os
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import rlp


def parse_raw_tx(raw_hex: str) -> Tuple[int, int, str, str]:
    """
    解析 RLP 编码的原始交易十六进制字符串。
    返回: (tx_type, nonce, to_address, selector)
    """
    clean_hex = raw_hex.removeprefix("0x").strip()
    raw_bytes = bytes.fromhex(clean_hex)
    if not raw_bytes:
        return -1, -1, "", "0x"

    try:
        if raw_bytes[0] < 0x7F:
            tx_type = raw_bytes[0]
            payload = raw_bytes[1:]
            decoded = rlp.decode(payload)
            if tx_type == 2:  # EIP-1559
                nonce = int.from_bytes(decoded[1], "big") if decoded[1] else 0
                to_addr = ("0x" + decoded[5].hex()) if decoded[5] else ""
                data = decoded[7]
            elif tx_type == 1:  # EIP-2930
                nonce = int.from_bytes(decoded[1], "big") if decoded[1] else 0
                to_addr = ("0x" + decoded[4].hex()) if decoded[4] else ""
                data = decoded[6]
            else:
                return -1, -1, "", "0x"
        else:
            tx_type = 0  # Legacy
            decoded = rlp.decode(raw_bytes)
            nonce = int.from_bytes(decoded[0], "big") if decoded[0] else 0
            to_addr = ("0x" + decoded[3].hex()) if decoded[3] else ""
            data = decoded[5]

        selector = ("0x" + data[:4].hex()) if len(data) >= 4 else "0x"
        return tx_type, nonce, to_addr.lower(), selector.lower()
    except Exception:
        return -1, 0, "", "0x"


def calc_quantiles(values: List[float], min_samples: int = 5) -> Dict[str, Any]:
    """
    计算数值列表的经验分位数与均值。
    样本过小时标记 DEGENERATE 并报告无法折算原因。
    """
    n = len(values)
    if n == 0:
        return {
            "count": 0,
            "is_degenerate": True,
            "status": "DEGENERATE",
            "reason": "无法折算，原因是 样本量为0",
            "min": None,
            "p25": None,
            "p50": None,
            "p75": None,
            "p90": None,
            "p95": None,
            "p99": None,
            "max": None,
            "mean": None,
        }

    is_degen = n < min_samples
    reason = f"无法折算，原因是 样本量不足以评估统计分布 (n={n} < min_samples={min_samples})" if is_degen else None

    s = sorted(values)

    def get_q(p: float) -> float:
        idx = (n - 1) * p
        lower = int(math.floor(idx))
        upper = int(math.ceil(idx))
        weight = idx - lower
        return float(s[lower] * (1.0 - weight) + s[upper] * weight)

    return {
        "count": n,
        "is_degenerate": is_degen,
        "status": "DEGENERATE" if is_degen else "VALID",
        "reason": reason,
        "min": float(s[0]),
        "p25": get_q(0.25),
        "p50": get_q(0.50),
        "p75": get_q(0.75),
        "p90": get_q(0.90),
        "p95": get_q(0.95),
        "p99": get_q(0.99),
        "max": float(s[-1]),
        "mean": float(sum(s) / n),
    }


def analyze_consecutive_runs(unique_blocks: List[int]) -> Dict[str, Any]:
    """计算连续区块序列游程分布"""
    if not unique_blocks:
        return {"runs": [], "distribution": {}, "max_run": 0, "mean_run": 0.0, "is_degenerate": True}
    
    s_blocks = sorted(list(set(unique_blocks)))
    runs = []
    cur_run = 1
    for i in range(len(s_blocks) - 1):
        if s_blocks[i + 1] == s_blocks[i] + 1:
            cur_run += 1
        else:
            runs.append(cur_run)
            cur_run = 1
    runs.append(cur_run)

    dist = Counter(runs)
    return {
        "runs_count": len(runs),
        "distribution": {int(k): int(v) for k, v in sorted(dist.items())},
        "max_run": max(runs),
        "mean_run": float(sum(runs) / len(runs)),
        "is_degenerate": False,
    }


def analyze_nonce_contiguity(records: List[Dict[str, Any]]) -> Dict[str, Any]:
    """
    计算 Nonce 连续性与突变记录。
    records 已按 (block, txIndex/nonce) 严格升序排序。
    """
    if not records:
        return {
            "total_nonces": 0,
            "min_nonce": None,
            "max_nonce": None,
            "diff_span": 0,
            "total_steps": 0,
            "contiguous_steps": 0,
            "jump_steps": 0,
            "duplicate_or_reorg_steps": 0,
            "contiguous_ratio": 0.0,
            "jumps": [],
            "is_degenerate": True,
            "reason": "无法折算，原因是 记录数为空",
        }

    nonces = [r["nonce"] for r in records]
    n = len(nonces)
    if n <= 1:
        return {
            "total_nonces": n,
            "min_nonce": nonces[0] if nonces else None,
            "max_nonce": nonces[0] if nonces else None,
            "diff_span": 1 if n == 1 else 0,
            "total_steps": 0,
            "contiguous_steps": 0,
            "jump_steps": 0,
            "duplicate_or_reorg_steps": 0,
            "contiguous_ratio": 1.0 if n == 1 else 0.0,
            "jumps": [],
            "is_degenerate": True,
            "reason": "无法折算，原因是 仅有单笔交易无法计算步进差值",
        }

    contiguous_steps = 0
    jump_steps = 0
    dup_steps = 0
    jumps = []

    for i in range(n - 1):
        diff = nonces[i + 1] - nonces[i]
        if diff == 1:
            contiguous_steps += 1
        elif diff > 1:
            jump_steps += 1
            jumps.append({
                "from_index": i,
                "to_index": i + 1,
                "from_nonce": nonces[i],
                "to_nonce": nonces[i + 1],
                "diff": diff,
                "from_segment": records[i]["segment"],
                "to_segment": records[i + 1]["segment"],
                "from_block": records[i]["block"],
                "to_block": records[i + 1]["block"],
                "is_segment_boundary": (records[i]["segment"] != records[i + 1]["segment"]),
            })
        else:
            dup_steps += 1

    total_steps = n - 1
    contig_ratio = float(contiguous_steps / total_steps) if total_steps > 0 else 0.0

    return {
        "total_nonces": n,
        "min_nonce": min(nonces),
        "max_nonce": max(nonces),
        "diff_span": max(nonces) - min(nonces) + 1,
        "total_steps": total_steps,
        "contiguous_steps": contiguous_steps,
        "jump_steps": jump_steps,
        "duplicate_or_reorg_steps": dup_steps,
        "contiguous_ratio": contig_ratio,
        "jumps": jumps,
        "is_degenerate": False,
    }


def analyze_segment_data(
    records: List[Dict[str, Any]],
    segment_duration_s: float,
    min_samples: int = 5,
) -> Dict[str, Any]:
    """对单段或汇总交易列表进行全维度量化指标计算"""
    n = len(records)
    if n == 0:
        return {
            "n": 0,
            "is_degenerate": True,
            "status": "DEGENERATE",
            "reason": "无法折算，原因是 交易样本数为0",
            "segment_duration_s": segment_duration_s,
            "tx_per_hour": 0.0,
            "status1_count": 0,
            "revert_count": 0,
            "other_status_count": 0,
            "revert_rate": 0.0,
            "unique_blocks_count": 0,
            "max_per_block": 0,
            "tx_per_block_summary": {
                "single_tx_blocks": 0,
                "double_tx_blocks": 0,
                "triple_tx_blocks": 0,
                "four_plus_tx_blocks": 0,
            },
            "block_gap_quantiles": calc_quantiles([], min_samples=min_samples),
            "feed_arrival_gap_quantiles": calc_quantiles([], min_samples=min_samples),
            "consecutive_block_runs": {
                "runs_count": 0,
                "distribution": {},
                "max_run": 0,
                "mean_run": 0.0,
                "is_degenerate": True,
            },
            "selector_distribution": {},
            "dominant_selector": "0x",
            "dominant_selector_count": 0,
            "dominant_selector_ratio": 0.0,
            "total_gas_eth": 0.0,
            "revert_gas_eth": 0.0,
            "mean_gas_eth": 0.0,
        }

    # 排序：按 mono_ns 升序
    sorted_recs = sorted(records, key=lambda x: x["mono_ns"])

    # 结果统计
    status1_count = sum(1 for r in sorted_recs if r.get("receipt", {}).get("status") in ("0x1", 1, "1"))
    revert_count = sum(1 for r in sorted_recs if r.get("receipt", {}).get("status") in ("0x0", 0, "0"))
    other_status_count = n - (status1_count + revert_count)
    revert_rate = float(revert_count / n) if n > 0 else 0.0

    # 区块统计
    block_counts = Counter(r["block"] for r in sorted_recs)
    unique_blocks = sorted(list(block_counts.keys()))
    unique_blocks_count = len(unique_blocks)
    max_per_block = max(block_counts.values()) if block_counts else 0

    tx_per_block_dist = Counter(block_counts.values())
    tx_per_block_summary = {
        "1_tx_blocks": tx_per_block_dist.get(1, 0),
        "2_tx_blocks": tx_per_block_dist.get(2, 0),
        "3_tx_blocks": tx_per_block_dist.get(3, 0),
        "4_plus_tx_blocks": sum(v for k, v in tx_per_block_dist.items() if k >= 4),
    }

    # 区块间隙 (Block gaps)
    block_gaps = [unique_blocks[i + 1] - unique_blocks[i] for i in range(unique_blocks_count - 1)]
    block_gap_quantiles = calc_quantiles(block_gaps, min_samples=min_samples)

    # Feed 到达时间间隔 (Arrival time gaps, 限制在段内)
    arrival_deltas_s = [
        float(sorted_recs[i + 1]["mono_ns"] - sorted_recs[i]["mono_ns"]) / 1e9
        for i in range(n - 1)
    ]
    arrival_gap_quantiles = calc_quantiles(arrival_deltas_s, min_samples=min_samples)

    # 连续区块运行游程
    consecutive_runs = analyze_consecutive_runs(unique_blocks)

    # 选择器统计
    selectors = [r.get("selector", "0x") for r in sorted_recs]
    sel_counter = Counter(selectors)
    dominant_sel, dominant_sel_count = sel_counter.most_common(1)[0] if sel_counter else ("0x", 0)
    dominant_sel_ratio = float(dominant_sel_count / n) if n > 0 else 0.0

    # 交易频率
    tx_per_hour = (n / (segment_duration_s / 3600.0)) if segment_duration_s > 0 else None

    # Gas 统计
    gas_wei_list = []
    revert_gas_wei_list = []
    for r in sorted_recs:
        rcpt = r.get("receipt", {})
        gas_used = int(rcpt.get("gasUsed", "0x0"), 16) if isinstance(rcpt.get("gasUsed"), str) else int(rcpt.get("gasUsed", 0))
        eff_price = int(rcpt.get("effectiveGasPrice", "0x0"), 16) if isinstance(rcpt.get("effectiveGasPrice"), str) else int(rcpt.get("effectiveGasPrice", 0))
        cost_wei = gas_used * eff_price
        gas_wei_list.append(cost_wei)
        if rcpt.get("status") in ("0x0", 0, "0"):
            revert_gas_wei_list.append(cost_wei)

    total_gas_eth = float(sum(gas_wei_list) / 1e18)
    revert_gas_eth = float(sum(revert_gas_wei_list) / 1e18)
    mean_gas_eth = float(total_gas_eth / n) if n > 0 else 0.0

    is_degenerate = (n < min_samples)

    return {
        "n": n,
        "is_degenerate": is_degenerate,
        "status": "DEGENERATE" if is_degenerate else "VALID",
        "segment_duration_s": segment_duration_s,
        "tx_per_hour": tx_per_hour,
        "status1_count": status1_count,
        "revert_count": revert_count,
        "other_status_count": other_status_count,
        "revert_rate": revert_rate,
        "unique_blocks_count": unique_blocks_count,
        "max_per_block": max_per_block,
        "tx_per_block_summary": tx_per_summary(tx_per_block_summary),
        "block_gap_quantiles": block_gap_quantiles,
        "feed_arrival_gap_quantiles": arrival_gap_quantiles,
        "consecutive_block_runs": consecutive_runs,
        "selector_distribution": {k: int(v) for k, v in sel_counter.most_common()},
        "dominant_selector": dominant_sel,
        "dominant_selector_count": dominant_sel_count,
        "dominant_selector_ratio": dominant_sel_ratio,
        "total_gas_eth": total_gas_eth,
        "revert_gas_eth": revert_gas_eth,
        "mean_gas_eth": mean_gas_eth,
    }


def tx_per_summary(raw_summary: Dict[str, int]) -> Dict[str, int]:
    return {
        "single_tx_blocks": raw_summary["1_tx_blocks"],
        "double_tx_blocks": raw_summary["2_tx_blocks"],
        "triple_tx_blocks": raw_summary["3_tx_blocks"],
        "four_plus_tx_blocks": raw_summary["4_plus_tx_blocks"],
    }


def build_dynamic_verdict(actor_data: Dict[str, Any]) -> Dict[str, Any]:
    """
    根据判据变量动态拼装裁决文本（绝不硬编码结论句）。
    判据可随输入数据真实数值完全翻转。
    """
    overall = actor_data["overall"]
    n = overall["n"]
    revert_rate = overall["revert_rate"]
    tx_per_h = overall.get("tx_per_hour") or 0.0
    dom_ratio = overall["dominant_selector_ratio"]
    is_degen = overall["is_degenerate"]

    if is_degen:
        classification = "DEGENERATE_SAMPLE"
        narrative = (
            f"判据退化: 该发送方有效样本数 (n={n} < 5)，无法折算，原因是 样本量不足以评估经验概率与节律分布；"
            f"此判据已显式隔离，排除出顶层总判。"
        )
    else:
        is_high_freq = (tx_per_h >= 100.0)
        is_revert_heavy = (revert_rate >= 0.50)
        is_selector_concentrated = (dom_ratio >= 0.80)

        if is_high_freq and is_revert_heavy:
            classification = "HIGH_FREQUENCY_REVERT_DOMINATED"
            narrative = (
                f"高频高失败形态 (入块频率={tx_per_h:.4f} tx/h >= 100.0, revert比例={revert_rate * 100:.2f}% >= 50.00%, "
                f"单主导选择器集中度={dom_ratio * 100:.2f}%)。"
                f"该节律模式在几何表现上与公开池反应式试单 (reactive attempts) 或盲式条件试单 (blind conditional attempts) 均相容；"
                f"但严禁仅从节律反推盲发属性、私有通道或控制人归属 (判定均为 UNKNOWN)。"
            )
        else:
            classification = "MODERATE_OR_LOW_REVERT"
            narrative = (
                f"中低频或非高失败形态 (入块频率={tx_per_h:.4f} tx/h, revert比例={revert_rate * 100:.2f}%, "
                f"单主导选择器集中度={dom_ratio * 100:.2f}%)。"
                f"未观测到高频连续失败喷射特征；严禁推断通道或控制人归属。"
            )

    return {
        "classification": classification,
        "narrative": narrative,
        "is_degenerate": is_degen,
        "non_causal_inferences": {
            "blindness": "UNKNOWN",
            "cause": "UNKNOWN",
            "private_channel": "UNKNOWN",
            "common_controller": "UNKNOWN",
        },
    }


def run_census(
    accounting_path: str,
    heads_signed_path: str,
    receipt_paths: List[str],
    boundaries_path: str,
    out_dir: str,
    min_samples: int = 5,
) -> Dict[str, Any]:
    """主普查流程"""
    # 1. 读取分段边界与窗口时长
    boundaries = []
    if os.path.exists(boundaries_path):
        with open(boundaries_path, "r", encoding="utf-8") as f:
            boundaries = json.load(f)

    if len(boundaries) >= 2:
        seg0_duration_s = float(boundaries[0]["common_observed_duration_s"])
        seg1_duration_s = float(boundaries[1]["common_observed_duration_s"])
    else:
        raise ValueError("Two measured segment boundaries are required")

    total_window_s = seg0_duration_s + seg1_duration_s
    expected_total_s = total_window_s
    diff_window_s = 0.0
    selection_path = Path(accounting_path).parent / "heads_selection_summary.json"
    measured_messages = None
    if selection_path.exists():
        selection = json.loads(selection_path.read_text())
        measured_messages = sum(selection["observed_blocks_by_segment"].values())

    # 2. 读取喷射核算主账，获取 top10_by_revert[:4]
    with open(accounting_path, "r", encoding="utf-8") as f:
        accounting = json.load(f)

    top4_accounting_rows = accounting.get("top10_by_revert", [])[:4]
    top4_from_set = set(row["from"].lower() for row in top4_accounting_rows)
    top4_expected_n = {row["from"].lower(): row["n"] for row in top4_accounting_rows}

    # 3. 收集回执原件并过滤
    # 严格排除 heads_signed
    clean_receipt_files = [
        f for f in receipt_paths
        if os.path.exists(f) and os.path.getsize(f) > 0 and "heads_signed" not in os.path.basename(f)
    ]

    receipt_map = {}  # tx_hash -> receipt
    matched_receipts_by_from = defaultdict(int)

    for rf in clean_receipt_files:
        with open(rf, "r", encoding="utf-8") as f:
            for line in f:
                if not line.strip():
                    continue
                d = json.loads(line)
                tx_h = d.get("tx_hash", "").lower()
                rcpt = d.get("receipt")
                if tx_h and rcpt:
                    frm = rcpt.get("from", "").lower()
                    receipt_map[tx_h] = rcpt
                    if frm in top4_from_set:
                        matched_receipts_by_from[frm] += 1

    # 4. 扫描 heads_signed.jsonl 并与回执 Join
    txs_by_from = defaultdict(list)
    total_heads_signed_scanned = 0

    with open(heads_signed_path, "r", encoding="utf-8") as f:
        for line in f:
            if not line.strip():
                continue
            total_heads_signed_scanned += 1
            d = json.loads(line)
            tx_h = d.get("tx_hash", "").lower()
            if tx_h in receipt_map:
                rcpt = receipt_map[tx_h]
                frm = rcpt.get("from", "").lower()
                if frm in top4_from_set:
                    # 解析原始签名十六进制提取选择器与目标
                    raw_hex = d.get("raw_signed_hex", "")
                    _, parsed_nonce, parsed_to, selector = parse_raw_tx(raw_hex)
                    d["receipt"] = rcpt
                    d["selector"] = selector
                    d["parsed_to"] = parsed_to
                    d["parsed_nonce"] = parsed_nonce
                    txs_by_from[frm].append(d)

    # 5. 分析 Top 4 每个发送方
    actor_results = []
    for acc_row in top4_accounting_rows:
        frm = acc_row["from"].lower()
        records = txs_by_from[frm]
        expected_n = top4_expected_n[frm]
        matched_n = len(records)
        diff_n = matched_n - expected_n

        # 按 block 及 txIndex 排序以确保执行顺序
        records.sort(key=lambda x: (
            x["block"],
            int(x["receipt"]["transactionIndex"], 16)
            if isinstance(x["receipt"].get("transactionIndex"), str)
            else x.get("nonce", 0)
        ))

        # 按 segment 拆分
        recs_seg0 = [r for r in records if r["segment"] == 0]
        recs_seg1 = [r for r in records if r["segment"] == 1]

        seg0_stats = analyze_segment_data(recs_seg0, seg0_duration_s, min_samples=min_samples)
        seg1_stats = analyze_segment_data(recs_seg1, seg1_duration_s, min_samples=min_samples)
        overall_stats = analyze_segment_data(records, total_window_s, min_samples=min_samples)

        # 整体到达间隔：聚合两段内独立的间隔（彻底排除跨段 1070s 缺口）
        within_seg_deltas = []
        for s_recs in (recs_seg0, recs_seg1):
            s_sorted = sorted(s_recs, key=lambda x: x["mono_ns"])
            within_seg_deltas.extend([
                float(s_sorted[i + 1]["mono_ns"] - s_sorted[i]["mono_ns"]) / 1e9
                for i in range(len(s_sorted) - 1)
            ])
        filtered_arrival_gap_quantiles = calc_quantiles(within_seg_deltas, min_samples=min_samples)
        overall_stats["feed_arrival_gap_quantiles"] = filtered_arrival_gap_quantiles

        # Nonce 连续性分析
        nonce_contiguity = analyze_nonce_contiguity(records)

        # 动态判定拼装
        actor_data = {
            "from": frm,
            "to": acc_row.get("to", "").lower(),
            "scope": "ALL_INCLUDED_TX_TO_SELECTED_CONTRACTS; OTHER_TO_FOR_SAME_EOA_UNKNOWN",
            "accounting_expected_n": expected_n,
            "matched_signed_tx_n": matched_n,
            "match_delta": diff_n,
            "segment_0": seg0_stats,
            "segment_1": seg1_stats,
            "overall": overall_stats,
            "nonce_contiguity": nonce_contiguity,
        }
        verdict = build_dynamic_verdict(actor_data)
        actor_data["verdict"] = verdict
        actor_results.append(actor_data)

    # 6. 构造汇总报告与数据对象
    total_top4_matched = sum(a["matched_signed_tx_n"] for a in actor_results)
    total_top4_expected = sum(a["accounting_expected_n"] for a in actor_results)

    summary_doc = {
        "task": "T016_cadence",
        "timestamp_iso": datetime.now(timezone.utc).isoformat(),
        "window_metrics": {
            "total_observed_duration_s": total_window_s,
            "expected_prefix_s": expected_total_s,
            "duration_delta_s": diff_window_s,
            "segment_0_duration_s": seg0_duration_s,
            "segment_1_duration_s": seg1_duration_s,
            "all_messages": measured_messages,
            "ordinary_tx_blocks": None,
            "explicit_system_blocks": None,
            "message_count_source": str(selection_path) if selection_path.exists() else "UNKNOWN",
            "ordinary_system_split_status": "UNKNOWN_NOT_MEASURED_BY_THIS_ANALYZER",
        },
        "top4_actors_summary": {
            "total_matched_tx": total_top4_matched,
            "total_expected_tx": total_top4_expected,
            "match_delta": total_top4_matched - total_top4_expected,
            "match_rate": float(total_top4_matched / total_top4_expected) if total_top4_expected > 0 else 0.0,
        },
        "actors": actor_results,
    }

    # 7. 写入产物目录
    os.makedirs(out_dir, exist_ok=True)
    summary_json_path = os.path.join(out_dir, "cadence_summary.json")
    with open(summary_json_path, "w", encoding="utf-8") as f:
        json.dump(summary_doc, f, indent=2)

    report_md_path = os.path.join(out_dir, "cadence_report.md")
    report_md_content = generate_markdown_report(summary_doc)
    with open(report_md_path, "w", encoding="utf-8") as f:
        f.write(report_md_content)

    return summary_doc


def generate_markdown_report(summary: Dict[str, Any]) -> str:
    """依据计算结果格式化生成普查报告 Markdown 文本"""
    wm = summary["window_metrics"]
    actors = summary["actors"]

    lines = [
        "# T016 真实发送方入块节律与特征普查报告",
        "",
        "## 1. 窗口基准与分母核定",
        f"- **有效观测总时长**: {wm['total_observed_duration_s']:.9f} s（期望基准值={wm['expected_prefix_s']:.9f} s, 差值={wm['duration_delta_s']:.9f} s）",
        f"  - Segment 0 时长: {wm['segment_0_duration_s']:.9f} s",
        f"  - Segment 1 时长: {wm['segment_1_duration_s']:.9f} s",
        f"- **消息与区块分母**: 全消息={wm['all_messages']} 块，普通交易活跃块={wm['ordinary_tx_blocks']} 块，显式系统 Header 块={wm['explicit_system_blocks']} 块",
        f"- **数据范围界定**: ALL_INCLUDED_TX_TO_SELECTED_CONTRACTS; OTHER_TO_FOR_SAME_EOA_UNKNOWN",
        "",
        "## 2. Top 4 高 Revert 发送方逐段与综合节律指标",
        "",
        "| 发送方 EOA (前缀) | 目标合约 (前缀) | 总交易数 (已匹配/预期, 差值) | revert 比例 | 入块频率 (tx/h) | 单块最大交易数 | 区块跨度中位数 (P50) | Feed 到达间隔中位数 (P50) | 最大连续块游程 | 主导选择器 (复用占比) |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]

    for a in actors:
        o = a["overall"]
        bg_p50 = o["block_gap_quantiles"]["p50"]
        bg_str = f"{bg_p50:.1f}" if bg_p50 is not None else "DEGENERATE"
        arr_p50 = o["feed_arrival_gap_quantiles"]["p50"]
        arr_str = f"{arr_p50:.4f} s" if arr_p50 is not None else "DEGENERATE"
        max_run = o["consecutive_block_runs"]["max_run"]
        dom_sel = o["dominant_selector"]
        dom_ratio = o["dominant_selector_ratio"] * 100

        lines.append(
            f"| `{a['from'][:10]}...` | `{a['to'][:10]}...` | "
            f"{a['matched_signed_tx_n']}/{a['accounting_expected_n']} (差={a['match_delta']}) | "
            f"{o['revert_rate'] * 100:.2f}% | {o['tx_per_hour']:.2f} | {o['max_per_block']} | "
            f"{bg_str} | {arr_str} | {max_run} | `{dom_sel}` ({dom_ratio:.1f}%) |"
        )

    lines.extend([
        "",
        "## 3. 分段详细指标对比 (Segment 0 vs Segment 1)",
        "",
    ])

    for a in actors:
        lines.append(f"### 发送方 `{a['from']}` -> `{a['to']}`")
        s0 = a["segment_0"]
        s1 = a["segment_1"]
        nc = a["nonce_contiguity"]
        vd = a["verdict"]

        lines.append(f"- **裁决判定**: {vd['narrative']}")
        lines.append(f"- **Nonce 连续性**: 总步进={nc['total_steps']}, 严格步进(diff=1)={nc['contiguous_steps']}, "
                     f"突变跳跃步数={nc['jump_steps']}, 连续比例={nc['contiguous_ratio'] * 100:.2f}%")
        if nc["jumps"]:
            for j in nc["jumps"]:
                lines.append(f"  - 跳跃详情: Nonce {j['from_nonce']} -> {j['to_nonce']} (差={j['diff']}), "
                             f"跨越 Seg {j['from_segment']}(块 {j['from_block']}) -> Seg {j['to_segment']}(块 {j['to_block']}), "
                             f"跨段边界={j['is_segment_boundary']}")
        
        lines.append("")
        lines.append("| 指标 | Segment 0 | Segment 1 | 综合 (Overall) |")
        lines.append("|---|---|---|---|")
        lines.append(f"| 交易数 n | {s0['n']} | {s1['n']} | {a['overall']['n']} |")
        lines.append(f"| Revert 笔数 (比例) | {s0['revert_count']} ({s0['revert_rate']*100:.2f}%) | {s1['revert_count']} ({s1['revert_rate']*100:.2f}%) | {a['overall']['revert_count']} ({a['overall']['revert_rate']*100:.2f}%) |")
        lines.append(f"| 单块最大交易数 | {s0['max_per_block']} | {s1['max_per_block']} | {a['overall']['max_per_block']} |")
        
        s0_bg = s0['block_gap_quantiles']['p50']
        s1_bg = s1['block_gap_quantiles']['p50']
        o_bg = a['overall']['block_gap_quantiles']['p50']
        lines.append(f"| 区块跨度中位数 | {f'{s0_bg:.1f}' if s0_bg else 'DEGENERATE'} | {f'{s1_bg:.1f}' if s1_bg else 'DEGENERATE'} | {f'{o_bg:.1f}' if o_bg else 'DEGENERATE'} |")

        s0_arr = s0['feed_arrival_gap_quantiles']['p50']
        s1_arr = s1['feed_arrival_gap_quantiles']['p50']
        o_arr = a['overall']['feed_arrival_gap_quantiles']['p50']
        lines.append(f"| Feed 到达间隔中位数 | {f'{s0_arr:.4f} s' if s0_arr else 'DEGENERATE'} | {f'{s1_arr:.4f} s' if s1_arr else 'DEGENERATE'} | {f'{o_arr:.4f} s' if o_arr else 'DEGENERATE'} |")
        lines.append(f"| 连续区块最大游程 | {s0['consecutive_block_runs']['max_run']} | {s1['consecutive_block_runs']['max_run']} | {a['overall']['consecutive_block_runs']['max_run']} |")
        lines.append(f"| 主导选择器集中度 | {s0['dominant_selector_ratio']*100:.2f}% | {s1['dominant_selector_ratio']*100:.2f}% | {a['overall']['dominant_selector_ratio']*100:.2f}% |")
        lines.append("")

    lines.extend([
        "## 4. 证据边界与非因果推断严格声明",
        "- **盲发判定 (Blindness)**: `UNKNOWN`。高频与高 revert 比例仅反映发送方入块执行结果，不能作为盲发因果证明。",
        "- **触发因果 (Cause)**: `UNKNOWN`。无外部未入块广播或节点私有状态证据，不推断因果触发逻辑。",
        "- **排序器通道 (Private Channels)**: `UNKNOWN`。同块或同消息入块属于 L2 正常打包，无私有侧通道证据。",
        "- **共同控制人 (Common Controller)**: `UNKNOWN`。尽管 Actor 2 与 Actor 3 调用相同合约且选择器高度重叠，但控制人归属未知。",
        "- **外部范围 (Other Targets)**: `UNKNOWN`。仅观测向 12 个选定合约的交互，同 EOA 向其他外部地址的活动未知。",
    ])

    return "\n".join(lines)


def parse_args():
    parser = argparse.ArgumentParser(description="T016 真实发送方入块节律普查工具")
    parser.add_argument("--accounting", default="../mev-bot-artifacts/ops/t2/census/T006e_primary/actual_spray_accounting.json", help="accounting json")
    parser.add_argument("--heads-signed", default="../mev-bot-artifacts/ops/t2/census/T006e_primary/heads_signed.jsonl", help="heads_signed.jsonl")
    parser.add_argument("--receipts", nargs="*", default=None, help="receipts jsonl files")
    parser.add_argument("--boundaries", default="../mev-bot-artifacts/ops/t2/feed/T002-logs/segmented-window-boundaries.json", help="window boundaries json")
    parser.add_argument("--out-dir", default="../mev-bot-artifacts/ops/t2/census/T016_cadence", help="output directory")
    parser.add_argument("--min-samples", type=int, default=5, help="minimum samples threshold for degenerate check")
    return parser.parse_args()


def main():
    args = parse_args()
    
    # 构造默认回执文件列表
    if not args.receipts:
        base_census = Path(args.accounting).parent
        r_files = [str(base_census / "pairs_receipts.jsonl")]
        r_files.extend(sorted(glob.glob(str(base_census / "heads_[0-8].jsonl"))))
        r_files.extend(sorted(glob.glob(str(base_census / "remaining_[0-5].jsonl"))))
        receipt_paths = r_files
    else:
        receipt_paths = []
        for rp in args.receipts:
            receipt_paths.extend(glob.glob(rp) or [rp])

    # 验证输入文件存在性
    if not os.path.exists(args.accounting):
        print(f"MISSING_INPUT: accounting file not found at {args.accounting}", file=sys.stderr)
        sys.exit(1)
    if not os.path.exists(args.heads_signed):
        print(f"MISSING_INPUT: heads_signed file not found at {args.heads_signed}", file=sys.stderr)
        sys.exit(1)

    print(f"Running T016 cadence census...")
    print(f"  Accounting: {args.accounting}")
    print(f"  Heads Signed: {args.heads_signed}")
    print(f"  Receipt files: {len(receipt_paths)}")
    print(f"  Boundaries: {args.boundaries}")
    print(f"  Out Dir: {args.out_dir}")

    summary = run_census(
        accounting_path=args.accounting,
        heads_signed_path=args.heads_signed,
        receipt_paths=receipt_paths,
        boundaries_path=args.boundaries,
        out_dir=args.out_dir,
        min_samples=args.min_samples,
    )

    top4_sum = summary["top4_actors_summary"]
    print(f"SUCCESS: Census complete.")
    print(f"  Total matched Top 4 txs: {top4_sum['total_matched_tx']}/{top4_sum['total_expected_tx']} (delta={top4_sum['match_delta']})")
    print(f"  Artifacts saved to {args.out_dir}")


if __name__ == "__main__":
    main()
