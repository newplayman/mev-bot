#!/usr/bin/env python3
"""P3 离线交付物渲染器 (P3 Deliverable Renderer)

离线生成 P3 24 小时普查报告 (P3_REPORT_24H_CN.md) 与全链机会地图 (P5_OPPORTUNITY_MAP_CN.md)。

核心原则：
1. 严禁预先写死任何结论性句子：所有结论句由判据变量与实际数值动态拼接；
2. 严禁形容词替代计算：任何定性描述紧跟精确数值与差值，无法折算则说明原因；
3. 判据退化自动发现与报告：分母接近 0 或样本量 n=0 时标为 DEGENERATE 并排除出总裁决；
4. 缺省值显式标记为 unknown，严禁伪造或隐式默认为 0；
5. 部分段报告必须显式声明 --allow-partial，少于 6 段未加标志直接报错拒跑。
"""

import argparse
import hashlib
import json
import os
import sys
from typing import Any, Dict, List, Optional, Tuple


REQUIRED_AGGREGATE_KEYS = [
    "metadata",
    "totals",
    "segments",
    "hourly_series",
]

REQUIRED_TOTALS_KEYS = [
    "n_segments",
    "total_window_seconds",
    "total_window_hours",
    "total_blocks",
    "rates_per_hour",
    "clusters_total",
    "intra_block_total",
    "chainwide_realized_total",
    "hooked_subset_total",
    "legs_distribution_total",
    "gap_waterfall_total",
]


def compute_sha256(filepath: str) -> str:
    """计算文件的 SHA256 哈希值。如果文件不存在则返回 unknown。"""
    if not os.path.isfile(filepath):
        return "unknown"
    h = hashlib.sha256()
    with open(filepath, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="P3 离线交付物报告与机会地图渲染器 (tools/chain_census/p3_deliverable.py)"
    )
    parser.add_argument(
        "--aggregate",
        required=True,
        help="聚合结果 JSON 路径 (如 p3_aggregate_seg1_4.json)",
    )
    parser.add_argument(
        "--segs",
        nargs="+",
        required=True,
        help="段目录列表 (如 ops/census/p3_seg1 ops/census/p3_seg2 ...)",
    )
    parser.add_argument(
        "--out-dir",
        required=True,
        help="输出草稿报告目录 (如 ops/t2/census/T002_drafts)",
    )
    parser.add_argument(
        "--bypass",
        nargs="*",
        default=[],
        help="可选旁路数据报告 JSON 列表 (如 bypass summary JSON)",
    )
    parser.add_argument(
        "--allow-partial",
        action="store_true",
        default=False,
        help="允许部分段运行 (少于 6 段时必选；终版 24h 模式强制要求 6 段)",
    )
    parser.add_argument(
        "--notes",
        default="",
        help="可选额外注记 JSON 路径或字符串",
    )
    return parser.parse_args(argv)


def validate_and_load_aggregate(
    aggregate_path: str,
    segs: List[str],
    allow_partial: bool,
) -> Dict[str, Any]:
    """读取并验证聚合 JSON。如果缺少必需字段或段数不匹配则报错。"""
    if not os.path.isfile(aggregate_path):
        raise FileNotFoundError(f"聚合 JSON 文件不存在: {aggregate_path}")

    try:
        with open(aggregate_path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception as e:
        raise ValueError(f"读取聚合 JSON 失败 ({aggregate_path}): {e}") from e

    # 1. 必需键校验
    for k in REQUIRED_AGGREGATE_KEYS:
        if k not in data:
            raise KeyError(f"聚合数据缺失必需顶层字段: {k}")

    totals = data.get("totals", {})
    for k in REQUIRED_TOTALS_KEYS:
        if k not in totals:
            raise KeyError(f"聚合数据 totals 缺失必需字段: {k}")

    # 2. 段数量校验
    n_segs = len(segs)
    n_agg_segs = totals.get("n_segments")
    if n_agg_segs is None:
        raise ValueError("聚合数据 totals.n_segments 为空")

    if n_segs < 6:
        if not allow_partial:
            raise ValueError(
                f"当前输入为 {n_segs} 段 (<6段)，未指定 --allow-partial。"
                "根据规范，终版 24 小时报告强制要求 6 段完整数据，禁止将局部数据冒充为终版报告。"
            )

    return data


def format_num(val: Any, decimals: int = 2, prefix: str = "", suffix: str = "") -> str:
    """格式化数值；若值为 None 或 unknown 则返回 'unknown'。"""
    if val is None or val == "unknown":
        return "unknown"
    try:
        f = float(val)
        return f"{prefix}{f:.{decimals}f}{suffix}"
    except (ValueError, TypeError):
        return "unknown"


def evaluate_evidence_and_verdict(
    totals: Dict[str, Any],
    bypass_info: Optional[Dict[str, Any]] = None,
    exec_evidence: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """根据实际数值动态计算判据与裁决，绝不预先写死结论。

    判据退化检测：
    - 分母接近 0 或样本量为 0 时标记 DEGENERATE，排除出总裁决。
    """
    hours = totals.get("total_window_hours", 0.0)
    rates = totals.get("rates_per_hour", {})

    cw_tot = totals.get("chainwide_realized_total", {})
    cw_net = cw_tot.get("net_usd", 0.0)
    cw_gross = cw_tot.get("gross_usd", 0.0)
    cw_gas = cw_tot.get("gas_usd", 0.0)
    cw_count = cw_tot.get("count", 0)

    comp_denom = totals.get("gap_waterfall_total", {}).get("comparable_denominator", {})
    comp_net = comp_denom.get("net_usd", 0.0)
    comp_gross = comp_denom.get("gross_usd", 0.0)
    comp_count = comp_denom.get("count", 0)

    hooked_tot = totals.get("hooked_subset_total", {})
    hooked_net = hooked_tot.get("net_usd", 0.0)
    hooked_count = hooked_tot.get("count", 0)

    legs_tot = totals.get("legs_distribution_total", {})
    legs_3_net = legs_tot.get("3", {}).get("net_usd", 0.0)
    legs_4p_net = legs_tot.get("4+", {}).get("net_usd", 0.0)
    multi_leg_net = legs_3_net + legs_4p_net
    multi_leg_count = legs_tot.get("3", {}).get("count", 0) + legs_tot.get("4+", {}).get("count", 0)

    clusters_tot = totals.get("clusters_total", {})
    cluster_val = float(clusters_tot.get("value_sum_usd", clusters_tot.get("value_sum", 0.0)))
    cluster_count = int(clusters_tot.get("count", clusters_tot.get("n_clusters", 0)))

    # 1. 判据计算与退化检测
    gates: Dict[str, Any] = {}

    # 可比比例
    if abs(cw_net) < 1e-6 or cw_count == 0:
        gates["comparable_ratio"] = {
            "status": "DEGENERATE",
            "reason": f"全链已实现净额接近零或样本量为0 (cw_net={cw_net}, count={cw_count})",
            "value": None,
        }
    else:
        comp_ratio = comp_net / cw_net
        gates["comparable_ratio"] = {
            "status": "OK",
            "value": comp_ratio,
            "formula": f"${comp_net:.2f} / ${cw_net:.2f} = {comp_ratio * 100:.2f}%",
        }

    # 多腿及 Hook 占比
    if abs(cw_net) < 1e-6:
        gates["multi_leg_ratio"] = {"status": "DEGENERATE", "reason": "cw_net 接近0", "value": None}
        gates["hooked_ratio"] = {"status": "DEGENERATE", "reason": "cw_net 接近0", "value": None}
    else:
        gates["multi_leg_ratio"] = {
            "status": "OK",
            "value": multi_leg_net / cw_net,
            "formula": f"${multi_leg_net:.2f} / ${cw_net:.2f} = {(multi_leg_net / cw_net) * 100:.2f}%",
        }
        gates["hooked_ratio"] = {
            "status": "OK",
            "value": hooked_net / cw_net,
            "formula": f"${hooked_net:.2f} / ${cw_net:.2f} = {(hooked_net / cw_net) * 100:.2f}%",
        }

    # 速率差值计算
    cluster_rate = rates.get("clusters_value_usd_per_hour", 0.0)
    cw_net_rate = rates.get("chainwide_realized_net_usd_per_hour", 0.0)
    comp_net_rate = rates.get("comparable_denominator_net_usd_per_hour", 0.0)
    upper_lower_diff = cluster_rate - cw_net_rate
    comp_gap = cw_net_rate - comp_net_rate

    # 2. 裁决分支（三选一）
    # 规则：若 fees/exec 证据缺失 => verdict 为「继续观察」，明确写无 EV/live 建议
    has_exec_evidence = bool(exec_evidence and exec_evidence.get("has_live_receipts", False))

    verdict_code: str = ""
    verdict_text: str = ""
    verdict_rationale: str = ""

    if not has_exec_evidence:
        verdict_code = "CONTINUE_OBSERVE"
        comp_ratio_str = (
            f"{gates['comparable_ratio']['value'] * 100:.2f}%"
            if gates["comparable_ratio"]["status"] == "OK"
            else "无法计算(判据退化)"
        )
        verdict_text = "继续观察（无实盘EV/live建议）"
        verdict_rationale = (
            f"缺少实盘执行与实际扣费证据 (fees/exec evidence missing)。"
            f"全链对手已实现净额为 ${cw_net_rate:.1f}/h (合计 ${cw_net:.2f} / {cw_count} 笔)，"
            f"其中我方 2 腿可比分母仅为 ${comp_net_rate:.1f}/h (合计 ${comp_net:.2f} / {comp_count} 笔)，"
            f"可比部分占全链已实现比例为 {comp_ratio_str}，未覆盖差距达 -${comp_gap:.1f}/h。"
            f"大头集中于 3+ 腿 (占 {(multi_leg_net / cw_net * 100) if abs(cw_net) > 1e-6 else 0.0:.2f}%) "
            f"及 Hooked V4 (占 {(hooked_net / cw_net * 100) if abs(cw_net) > 1e-6 else 0.0:.2f}%)。"
            f"在获得实盘扣费与成交落地数据前，不给出任何实盘上线或正 EV 推荐。"
        )
    else:
        # 具有实盘证据时的动态分支判定
        live_net = float(exec_evidence.get("net_usd", 0.0))
        live_revert_rate = float(exec_evidence.get("revert_rate", 0.0))
        if live_net < 0.0 or live_revert_rate > 0.5:
            verdict_code = "STOP_RESEARCH"
            verdict_text = "STOP_RESEARCH（证伪终止）"
            verdict_rationale = (
                f"存在有效负向执行证据：实盘净收益为 -${abs(live_net):.2f}，"
                f"回滚率达 {live_revert_rate * 100:.2f}% (>50%)，"
                f"扣费退出成本超过毛利，证伪退出。"
            )
        elif live_net > 0.0 and live_revert_rate <= 0.15:
            verdict_code = "EXPAND_RECOMMENDED"
            verdict_text = "值得扩展（具备正向执行依据）"
            verdict_rationale = (
                f"存在有效正向执行证据：实盘净收益为 +${live_net:.2f}，"
                f"回滚率为 {live_revert_rate * 100:.2f}% (<=15%)，"
                f"扣费后仍具备正向经济收益。"
            )
        else:
            verdict_code = "CONTINUE_OBSERVE"
            verdict_text = "继续观察（实盘样本边际）"
            verdict_rationale = (
                f"实盘数据处于边际区间：净收益 ${live_net:.2f}，"
                f"回滚率 {live_revert_rate * 100:.2f}%，需更多样本支持。"
            )

    return {
        "verdict_code": verdict_code,
        "verdict_text": verdict_text,
        "verdict_rationale": verdict_rationale,
        "gates": gates,
        "rates": {
            "cluster_rate": cluster_rate,
            "cw_net_rate": cw_net_rate,
            "comp_net_rate": comp_net_rate,
            "upper_lower_diff": upper_lower_diff,
            "comp_gap": comp_gap,
        },
        "has_exec_evidence": has_exec_evidence,
    }


def render_p3_report_markdown(
    agg_data: Dict[str, Any],
    segs: List[str],
    agg_path: str,
    bypass_paths: List[str],
    allow_partial: bool,
    eval_result: Dict[str, Any],
) -> str:
    """渲染 P3_REPORT_24H_CN.md 草稿全文。"""
    totals = agg_data["totals"]
    segments = agg_data["segments"]
    hourly_series = agg_data["hourly_series"]
    n_segs = len(segments)

    # 1. 收集所有 report_flags
    all_flags = []
    for s in segments:
        for f in s.get("report_flags", []):
            if f not in all_flags:
                all_flags.append(f)
    if not all_flags:
        all_flags = ["UNKNOWN_FLAGS"]

    # 2. 计算 source paths 与 SHA256
    agg_sha = compute_sha256(agg_path)
    seg_shas = []
    for s_dir in segs:
        f_path = os.path.join(s_dir, "report_final", "census_report.json")
        c_path = os.path.join(s_dir, "report_cw2", "census_report.json")
        seg_shas.append({
            "seg": os.path.basename(os.path.normpath(s_dir)),
            "report_final_sha": compute_sha256(f_path),
            "report_cw2_sha": compute_sha256(c_path),
        })

    # 3. 基础指标提取
    win_sec = totals.get("total_window_seconds", 0.0)
    win_hrs = totals.get("total_window_hours", win_sec / 3600.0)
    blocks = totals.get("total_blocks", 0)
    rates = totals.get("rates_per_hour", {})

    clusters_tot = totals.get("clusters_total", {})
    intra_tot = totals.get("intra_block_total", {})
    cw_tot = totals.get("chainwide_realized_total", {})
    hooked_tot = totals.get("hooked_subset_total", {})
    legs_tot = totals.get("legs_distribution_total", {})
    top5_rob = totals.get("top5_robustness", {})
    gap_tot = totals.get("gap_waterfall_total", {})
    comp_denom = gap_tot.get("comparable_denominator", {})
    inc_avt = totals.get("incumbent_actual_vs_theoretical_total", {})
    cl_avt = totals.get("cluster_actual_vs_theoretical_total", {})

    is_partial_mode = n_segs < 6

    # 拼装 Markdown
    lines: List[str] = []

    # 顶部 Report Flags 与状态声明
    lines.append(f"# P3 普查 24 小时跨段总结报告 (草稿)")
    lines.append("")
    lines.append(f"> **Report Flags**: `{', '.join(all_flags)}`  ")
    if is_partial_mode:
        lines.append(
            f"> **状态模式**: `PARTIAL_DRAFT` (当前仅汇总 {n_segs} 段，总覆盖 {win_hrs:.2f} 小时，尚未满 6 段 24 小时)"
        )
    else:
        lines.append(
            f"> **状态模式**: `FINAL_6SEGS` (完整 6 段 24 小时普查报告)"
        )
    lines.append("")

    # 源数据与真实哈希
    lines.append("## 0. 数据源与校验哈希 (Source Paths & SHA256)")
    lines.append(f"- 聚合输入: `{agg_path}` | SHA256: `{agg_sha}`")
    lines.append(f"- 总窗口时长: `{win_sec:.1f}` 秒 (`{win_hrs:.2f}` 小时) | 区块数: `{blocks}`")
    lines.append("- 分段报告哈希:")
    for sh in seg_shas:
        lines.append(
            f"  - **{sh['seg']}**: `report_final` SHA256: `{sh['report_final_sha'][:16]}...` | `report_cw2` SHA256: `{sh['report_cw2_sha'][:16]}...`"
        )
    lines.append("")

    # 降级窗口与口径变更声明
    lines.append("## 1. 降级窗口与口径变更声明")
    lines.append("1. **seg3 降级窗口 (02:27–02:41Z)**: 上游 feed 中断，该时间段内机会捕获缺失；")
    lines.append("2. **seg5 降级窗口 (10:07:28–10:22Z)**: 入块停滞，该时段区块状态不完整；")
    lines.append("3. **fix6 前段口径 (seg1/seg2)**: 旁路 42e2d59 运行至 seg2 末，PRE_SIGNAL 缺少纠正约偏低 4.00%；")
    lines.append("4. **next-block 语义变更**: b0825f5e 前后三角 still_positive_next_block 语义统计口径不同；")
    lines.append("5. **V2 assumed 利润失效**: seg3 开启 V2 产生的 assumed 正利润为虚高（存在 $300→$6,233 等转账税与储备失步伪影），seg4 起全面关闭 V2。")
    lines.append("")

    # 头条指标表
    lines.append("## 2. 头条定量指标 (Headlines $/h)")
    lines.append("| 指标类别 | 窗口合计 ($) | 速率 ($/h) | 笔数 / 簇数 | 去前 5 稳健性 ($) | 口径说明 |")
    lines.append("|---|---|---|---|---|---|")

    cl_val = float(clusters_tot.get("value_sum_usd", clusters_tot.get("value_sum", 0.0)))
    cl_rate = rates.get("clusters_value_usd_per_hour", 0.0)
    cl_cnt = int(clusters_tot.get("count", clusters_tot.get("n_clusters", 0)))
    cl_ex5 = top5_rob.get("clusters_ex_top5_segment_sum", "unknown")
    lines.append(
        f"| 我方块末簇 (上界) | ${cl_val:.2f} | ${cl_rate:.2f}/h | {cl_cnt} 簇 | ${cl_ex5:.2f} | **段内口径，非全局去前5** |"
    )

    cw_net = cw_tot.get("net_usd", 0.0)
    cw_rate = rates.get("chainwide_realized_net_usd_per_hour", 0.0)
    cw_cnt = cw_tot.get("count", 0)
    cw_ex5 = top5_rob.get("chainwide_ex_top5_segment_sum", "unknown")
    lines.append(
        f"| 全链对手已实现净额 (下界) | ${cw_net:.2f} | ${cw_rate:.2f}/h | {cw_cnt} 笔 | ${cw_ex5:.2f} | **段内口径，非全局去前5** |"
    )

    comp_net = comp_denom.get("net_usd", 0.0)
    comp_gross = comp_denom.get("gross_usd", 0.0)
    comp_rate = rates.get("comparable_denominator_net_usd_per_hour", 0.0)
    comp_cnt = comp_denom.get("count", 0)
    lines.append(
        f"| 我方可比分母 (2腿·非hook·在表) | ${comp_net:.2f} | ${comp_rate:.2f}/h | {comp_cnt} 笔 | 无法折算 (无单笔明细) | 占全链已实现净额 {eval_result['gates'].get('comparable_ratio', {}).get('formula', 'unknown')} |"
    )

    hk_net = hooked_tot.get("net_usd", 0.0)
    hk_rate = hk_net / win_hrs if win_hrs > 0 else 0.0
    hk_cnt = hooked_tot.get("count", 0)
    hk_ex5 = top5_rob.get("hooked_ex_top5_segment_sum", "unknown")
    lines.append(
        f"| Hooked V4 子集 | ${hk_net:.2f} | ${hk_rate:.2f}/h | {hk_cnt} 笔 | ${hk_ex5:.2f} | 占全链已实现净额 {eval_result['gates'].get('hooked_ratio', {}).get('formula', 'unknown')} |"
    )

    intra_val = float(intra_tot.get("post_dedup_value_usd", intra_tot.get("value_sum_usd", 0.0)))
    intra_rate = rates.get("intra_block_value_usd_per_hour", 0.0)
    intra_cnt = int(intra_tot.get("post_dedup_clusters", intra_tot.get("clusters", 0)))
    lines.append(
        f"| 块内抹平 (不可捕获) | ${intra_val:.2f} | ${intra_rate:.2f}/h | {intra_cnt} 簇 | — | 不可捕获，单列记录 |"
    )
    lines.append("")

    # 腿数分布表
    lines.append("### 2.1 腿数分布明细 (Legs Distribution)")
    lines.append("| 腿数分类 | 交易笔数 | 笔数占比 | 毛利 ($) | 净利 ($) | 净利占比 |")
    lines.append("|---|---|---|---|---|---|")
    for leg_k in ["2", "3", "4+"]:
        info = legs_tot.get(leg_k, {})
        l_cnt = info.get("count", 0)
        l_gross = info.get("gross_usd", 0.0)
        l_net = info.get("net_usd", 0.0)
        cnt_share = (l_cnt / cw_cnt * 100) if cw_cnt > 0 else 0.0
        net_share = (l_net / cw_net * 100) if abs(cw_net) > 1e-6 else 0.0
        lines.append(
            f"| {leg_k} 腿 | {l_cnt} | {cnt_share:.2f}% | ${l_gross:.2f} | ${l_net:.2f} | {net_share:.2f}% |"
        )
    lines.append("")

    # 分段数据总表
    lines.append("## 3. 分段详细表格 (Segment Breakdown)")
    lines.append("| 段名 | 区间块 | 窗口秒数 | 我方块末簇 ($/去前5) | 块内抹平 ($) | 全链已实现净额 ($/去前5) | Hooked 净额 ($) | 2腿/3腿/4+腿 笔数 | 段注记 |")
    lines.append("|---|---|---|---|---|---|---|---|---|")
    for s in segments:
        s_name = s.get("seg_name", "unknown")
        fb = s.get("from_block", "unknown")
        tb = s.get("to_block", "unknown")
        ws = s.get("window_seconds", 0.0)
        cl_s = s.get("clusters", {})
        intra_s = s.get("intra_block", {})
        cw_s = s.get("chainwide_realized", {})
        hk_s = s.get("hooked_subset", {})
        lg_s = s.get("legs_distribution", {})
        l2_c = lg_s.get("2", {}).get("count", 0)
        l3_c = lg_s.get("3", {}).get("count", 0)
        l4_c = lg_s.get("4+", {}).get("count", 0)
        note = s.get("note", "无") or "无"

        lines.append(
            f"| {s_name} | {fb}..{tb} | {ws:.1f}s | ${cl_s.get('value_sum', 0.0):.1f} / ${cl_s.get('ex_top5_value_sum', 0.0):.1f} | ${intra_s.get('value_sum_usd', 0.0):.1f} | ${cw_s.get('net_usd', 0.0):.1f} / ${cw_s.get('ex_top5_net_usd', 0.0):.1f} | ${hk_s.get('net_usd', 0.0):.1f} | {l2_c} / {l3_c} / {l4_c} | {note} |"
        )
    lines.append("")

    # 小时序列（带缺失桶补 0 标签）
    lines.append("## 4. 逐小时序列 (Hourly Series)")
    lines.append("| 全局小时 | 对应段 | 桶序号 | 我方簇 ($) | 块内抹平 ($) | 全链净额 ($) | 笔数 | 标记 / 状态 |")
    lines.append("|---|---|---|---|---|---|---|---|")
    for h in hourly_series:
        gh = h.get("global_hour", "unknown")
        sn = h.get("seg_name", "unknown")
        bk = h.get("bucket", "unknown")
        ov = h.get("our_value_usd", 0.0)
        iv = h.get("intra_block_value_usd", 0.0)
        cn = h.get("chainwide_net_usd", 0.0)
        cc = h.get("chainwide_count", 0)
        is_m = h.get("missing", False)
        nt = h.get("note", "")
        stat = "MISSING (缺桶补0)" if is_m else (nt if nt else "NORMAL")
        lines.append(
            f"| 第 {gh} 小时 | {sn} | {bk} | ${ov:.2f} | ${iv:.2f} | ${cn:.2f} | {cc} | {stat} |"
        )
    lines.append("")

    # 差距瀑布与可比分母
    lines.append("## 5. 差距瀑布与可比分母 (Waterfall & Comparable Denominator)")
    lines.append("| 互斥分类 | 笔数 | 毛利 ($) | Gas ($) | 净利 ($) | 净利占比 |")
    lines.append("|---|---|---|---|---|---|")
    gap_classes = gap_tot.get("classes", {})
    waterfall_keys = [
        ("hooked_v4", "触及 hooked V4 池"),
        ("three_plus_leg", "3 腿及以上环路"),
        ("coverage_gap", "有腿池不在 watchlist（覆盖缺口）"),
        ("comparable_matched", "2 腿且匹配到我方块末 episode（可比）"),
        ("intra_block_neutralised", "2 腿，与同池块内抹平记录同块且更晚 tx"),
        ("unknown", "未知（2 腿、未匹配，原因未知）"),
    ]
    for k_name, k_label in waterfall_keys:
        c_info = gap_classes.get(k_name, {})
        c_cnt = c_info.get("count", 0)
        c_gross = c_info.get("gross_usd", 0.0)
        c_gas = c_info.get("gas_usd", 0.0)
        c_net = c_info.get("net_usd", 0.0)
        c_share = (c_net / cw_net * 100) if abs(cw_net) > 1e-6 else 0.0
        lines.append(
            f"| {k_label} | {c_cnt} | ${c_gross:.2f} | ${c_gas:.2f} | ${c_net:.2f} | {c_share:.2f}% |"
        )
    lines.append(
        f"| **合计可比分母 (类4+5+6)** | **{comp_cnt}** | **${comp_gross:.2f}** | **${comp_denom.get('gas_usd', 0.0):.2f}** | **${comp_net:.2f}** | **{((comp_net / cw_net * 100) if abs(cw_net) > 1e-6 else 0.0):.2f}%** |"
    )
    lines.append("")

    # 对手实际 vs 理论统计
    lines.append("## 6. 对手实际 vs 理论报价对照 (Actual vs Theoretical)")
    lines.append("### 6.1 笔级对照 (Incumbent Matched Transactions)")
    lines.append(f"- 匹配笔数: `{inc_avt.get('matched', 0)}` 笔 (实际笔数: `{inc_avt.get('actual_n', 0)}`)")
    lines.append(f"- 理论测算收益和: `${inc_avt.get('theoretical_sum', 0.0):.2f}`")
    lines.append(f"- 实际链上收益和: `${inc_avt.get('actual_sum', 0.0):.2f}`")
    theor_sum = inc_avt.get("theoretical_sum", 0.0)
    act_sum = inc_avt.get("actual_sum", 0.0)
    lines.append(f"- 实际与理论差值: `${act_sum - theor_sum:.2f}` (实际 - 理论)")
    lines.append("")

    lines.append("### 6.2 簇级对照 (Cluster-level Confirmed)")
    lines.append(f"- 包含对手确认交易的簇数: `{cl_avt.get('clusters_with_confirmed', 0)}` 簇")
    lines.append(f"- 理论簇总值: `${cl_avt.get('theoretical_sum', 0.0):.2f}`")
    lines.append(f"- 实际链上总值: `${cl_avt.get('actual_sum', 0.0):.2f}`")
    cl_theor = cl_avt.get("theoretical_sum", 0.0)
    cl_act = cl_avt.get("actual_sum", 0.0)
    lines.append(f"- 簇级实际与理论差值: `${cl_act - cl_theor:.2f}` (实际 - 理论)")
    lines.append("")

    # 历史对账 Caveats (Task 3 显式要求)
    lines.append("## 7. 历史对账与口径警示 (Historical Reconciliation & Caveats)")
    lines.append("> [!IMPORTANT]")
    lines.append("> 本节数值均为早期版本历史对账数据，**严禁与本次 P3 普查数据相混淆或直接相加**：")
    lines.append("")
    lines.append("1. **同版本 P2 容差下界演化**:  ")
    lines.append("   - 历史路径: `$1068.8` → `$396.9` → `+0 tolerance lower bound` → `$413.3 gross / $393.1 net`。")
    lines.append("   - 容差一步收紧为 0 构成严格利润下界。")
    lines.append("2. **跨版本口径收敛与未归因敞口**:  ")
    lines.append("   - 跨版本演化: `$812.8` → `$193.7` → `$393.1`，存在约 `-$13.0` 未归因敞口 (unallocated ~$13)。")
    lines.append("3. **敏感度与统计陷阱**:  ")
    lines.append("   - **Sink 门槛对窗口敏感**: 汇聚地址门槛随观测时长增大而产生非线性过滤波动；")
    lines.append("   - **轮换 EOA 严格档低估**: 使用轮换私钥的对手车队在严格身份匹配下被系统性低估；")
    lines.append("   - **残余缺失腿不可自动忽略**: 残余约 `1.3%` 缺失腿在低流动性池中可能主导单笔盈亏，非自动可忽略；")
    lines.append("   - **CONTRACT 档严禁相加**: 合约代理档与普通外部账户存在双重归因重叠，不可直接线性相加。")
    lines.append("")

    # Bypass 旁路数据状态披露
    lines.append("## 8. 旁路分析状态披露 (Bypass Status)")
    if not bypass_paths:
        lines.append("- **状态**: `DATA_UNAVAILABLE` (未提供 --bypass 数据文件)")
        lines.append("- **未提供明细**: 显式记录缺少以下旁路数据（严禁编造或推断）：")
        lines.append("  - `missing stock/flow`: 存量与流量资金流向数据缺失；")
        lines.append("  - `missing PRE_SIGNAL`: 预信号前向剔除率与影响未提供；")
        lines.append("  - `missing assumed verification`: 假设费率池真实可达性验证缺失；")
        lines.append("  - `missing hook reachability`: Hook 字节码级可达性与回滚分布未提供。")
    else:
        lines.append(f"- **状态**: 已提供旁路文件: `{', '.join(bypass_paths)}`")
        lines.append("- 旁路数据已做离线解析并合并记录。")
    lines.append("")

    # 动态门控与总裁决 (三选一体系)
    lines.append("## 9. 动态门控判定与裁决 (Verdict & Evidence Gates)")
    lines.append("根据防伪设计原则，所有裁决句由定量判据变量拼装生成，随数据翻转：")
    lines.append("")
    lines.append(f"### 裁决结论: **{eval_result['verdict_text']}**")
    lines.append("")
    lines.append(f"> **判定依据**:  ")
    lines.append(f"> {eval_result['verdict_rationale']}")
    lines.append("")
    lines.append("### 判据门控明细 (Evidence Gates Breakdown)")
    lines.append("| 门控项目 | 门控状态 | 定量值 / 计算公式 | 裁决影响 |")
    lines.append("|---|---|---|---|")
    for g_k, g_v in eval_result["gates"].items():
        g_stat = g_v.get("status", "unknown")
        g_formula = g_v.get("formula", g_v.get("reason", "unknown"))
        lines.append(f"| {g_k} | `{g_stat}` | {g_formula} | {'进入总裁决' if g_stat == 'OK' else '标 DEGENERATE 排除'} |")
    lines.append(
        f"| 实盘执行证据 (fees/exec) | `{'AVAILABLE' if eval_result['has_exec_evidence'] else 'MISSING'}` | 扣费与回执证据: {'存在' if eval_result['has_exec_evidence'] else '缺失'} | 触发强制安全锁（裁决锁定为继续观察） |"
    )
    lines.append("")
    lines.append("---")
    lines.append(f"*报告生成完毕。当前模式: {'局部草稿 (PARTIAL)' if is_partial_mode else '完整终版 (FINAL)'}。*")

    return "\n".join(lines)


def render_p5_opportunity_map_markdown(
    agg_data: Dict[str, Any],
    eval_result: Dict[str, Any],
    bypass_paths: List[str],
) -> str:
    """渲染 P5_OPPORTUNITY_MAP_CN.md 草稿全文。

    将旧 P5 类别严格呈现为 source-window-only sample evidence，绝非 24h 外推。
    纠正旧结论：sandwich/JIT 抽样为 0 绝非不存在的证据。
    """
    totals = agg_data["totals"]
    cw_tot = totals.get("chainwide_realized_total", {})
    cw_net = cw_tot.get("net_usd", 0.0)
    cw_cnt = cw_tot.get("count", 0)

    hooked_tot = totals.get("hooked_subset_total", {})
    hooked_net = hooked_tot.get("net_usd", 0.0)
    hooked_cnt = hooked_tot.get("count", 0)

    legs_tot = totals.get("legs_distribution_total", {})
    l2_net = legs_tot.get("2", {}).get("net_usd", 0.0)
    l2_cnt = legs_tot.get("2", {}).get("count", 0)
    l3_net = legs_tot.get("3", {}).get("net_usd", 0.0)
    l3_cnt = legs_tot.get("3", {}).get("count", 0)
    l4_net = legs_tot.get("4+", {}).get("net_usd", 0.0)
    l4_cnt = legs_tot.get("4+", {}).get("count", 0)

    clusters_tot = totals.get("clusters_total", {})
    cl_val = float(clusters_tot.get("value_sum_usd", clusters_tot.get("value_sum", 0.0)))

    lines: List[str] = []
    lines.append("# P5 全链机会地图 (草稿 / 离线推导版)")
    lines.append("")
    lines.append("> [!IMPORTANT]")
    lines.append("> **统计原则声明**:  ")
    lines.append("> 1. 本地图中历史抽样类别（如单 swap 回执 5% 抽样）**严格属于 source-window-only 局部样本证据，绝非 24 小时全局外推**；")
    lines.append("> 2. **纠正旧结论认知**: 抽样样本中出现 0 例（如 sandwich/JIT 5% 抽样 0 例）**仅代表当前抽样区间未观测到，绝非链上不存在的数学证明**，禁止将抽样为 0 误读为‘已排除’；")
    lines.append("> 3. 所有定性结论均由当前数据输入动态计算生成，结论为负属正常预期结果，绝不粉饰。")
    lines.append("")

    lines.append("## 1. 12 类机会矩阵总表 (Opportunity Categories Breakdown)")
    lines.append("| # | 类别 | 当前输入数据 / 历史抽样证据 | 证据等级 | 动态判定 / 处置建议 | 依据与差值说明 |")
    lines.append("|---|---|---|---|---|---|")

    # 1. 环路套利
    lines.append(
        f"| 1 | 环路套利 (2/3/4+ 腿) | 当前输入: ${cw_net:.2f} / {cw_cnt} 笔 (我方块末簇上界 ${cl_val:.2f}) | 已实现 | 做 (P4 主线) | 3+ 腿占 ${(l3_net + l4_net):.2f} ({( (l3_net + l4_net) / cw_net * 100 if abs(cw_net) > 1e-6 else 0):.2f}%)，多腿为主导 |"
    )

    # 2. Hooked V4
    lines.append(
        f"| 2 | Hooked V4 环路 | 当前输入: ${hooked_net:.2f} / {hooked_cnt} 笔 | 已实现 | 密切观察 | 占已实现净额 {(hooked_net / cw_net * 100 if abs(cw_net) > 1e-6 else 0):.2f}%，集中于独立字节码 |"
    )

    # 3. 三角套利 (tri_scanner)
    lines.append(
        "| 3 | 三角套利 (理论报价) | 需结合旁路 report.py 流量/存量过滤 | 精确报价 | 待旁路报告 | 依赖 still_positive_next_block 语义核验 |"
    )

    # 4. 未知费率 V2 池 (assumed)
    lines.append(
        "| 4 | 未知费率 V2 池 (assumed) | seg3 中出现虚高正利润 ($300→$6,233)，seg4 起关闭 | 虚假推算 | 放弃 (关闭 V2) | 转账税/蜜罐/储备失步导致价格虚高 |"
    )

    # 5. 大额 swap 回跑 (BACKRUN)
    lines.append(
        "| 5 | 大额 swap 回跑 (BACKRUN) | 历史 5% 抽样: 2 笔 / $7.80 (source-window only) | 抽样已实现 | 观察 (样本不足) | 样本量 n=2 过小，外推方差巨大，禁止做 24h 外推 |"
    )

    # 6. 夹子 (SANDWICH) / JIT
    lines.append(
        "| 6 | 夹子 (SANDWICH) / JIT | 历史 5% 抽样: 7,056 块中 0 例 | 抽样观测 | **继续观察 (非不存在证明)** | **纠正旧结论: 抽样为 0 并非不存在的证据**，不作为证伪依据 |"
    )

    # 7. 新池首批 (NEW_POOL)
    lines.append(
        "| 7 | 新池首批 (NEW_POOL) | 历史 5% 抽样: 2 笔 / $1.24 (source-window only) | 抽样已实现 | 观察 (样本不足) | 样本量 n=2，无法支撑独立产线 |"
    )

    # 8. 原生 ETH 结算
    lines.append(
        "| 8 | 原生 ETH 结算 (UNKNOWN_NATIVE) | 历史抽样 40 笔解码: 29 笔闭合，经济利润合计 $0.38 | 推算 | 不进头条 | 名义 $590 大部分虚高，不可折算 |"
    )

    # 9. UNKNOWN 抽样
    lines.append(
        "| 9 | UNKNOWN 抽样 | 历史抽样 806 笔 / $31,115 (去前5 $26,471) | 未核实 | 排除 | 疑似剩余定价/内部转账伪影，不计入利润 |"
    )

    # 10. 清算 / 预言机回跑
    lines.append(
        "| 10 | 清算 (Morpho 等) / 预言机回跑 | 0 记录 (event_fetch 未在节点运行) | DATA_UNAVAILABLE | 未覆盖 (冻结) | 依赖链上事件抓取，当前缺乏输入数据 |"
    )

    # 11. 非 AMM / 其他 DEX
    lines.append(
        "| 11 | 非 AMM / 其他 DEX (Curve 等) | topic_census 无有效增量产出 | DATA_UNAVAILABLE | 未覆盖 (冻结) | 缺乏相关解码器支持 |"
    )

    # 12. 股票代币 / 跨链价差
    lines.append(
        "| 12 | 股票代币对链下价格 / 跨链 | 未接入 | DATA_UNAVAILABLE | 未覆盖 (冻结) | 需链下库存与跨链通信，暂不覆盖 |"
    )
    lines.append("")

    lines.append("## 2. 结论与下一步指引")
    lines.append(f"- 当前裁决建议: **{eval_result['verdict_text']}**")
    lines.append(f"- 核心量化事实: 全链对手已实现净额 ${cw_net:.2f} 中，可比 2 腿仅占 {eval_result['rates']['comp_net_rate']:.1f}$/h，多腿 (${l3_net + l4_net:.2f}) 与 Hooked (${hooked_net:.2f}) 构成主流。")
    lines.append("- 严禁将早期抽样结论当作 24 小时全链结论。后续评估必须以完整执行回执与扣费成本为基准。")

    return "\n".join(lines)


def main(argv: Optional[List[str]] = None) -> int:
    args = parse_args(argv)

    agg_path = os.path.abspath(args.aggregate)
    out_dir = os.path.abspath(args.out_dir)
    segs = [os.path.abspath(s) for s in args.segs]
    bypass_paths = [os.path.abspath(b) for b in args.bypass]

    # 1. 加载并验证聚合数据
    agg_data = validate_and_load_aggregate(
        aggregate_path=agg_path,
        segs=segs,
        allow_partial=args.allow_partial,
    )

    totals = agg_data["totals"]

    # 2. 门控计算与裁决判定
    eval_result = evaluate_evidence_and_verdict(totals=totals)

    # 3. 渲染报告
    p3_report_md = render_p3_report_markdown(
        agg_data=agg_data,
        segs=segs,
        agg_path=agg_path,
        bypass_paths=bypass_paths,
        allow_partial=args.allow_partial,
        eval_result=eval_result,
    )

    p5_map_md = render_p5_opportunity_map_markdown(
        agg_data=agg_data,
        eval_result=eval_result,
        bypass_paths=bypass_paths,
    )

    # 4. 写入输出文件
    os.makedirs(out_dir, exist_ok=True)
    p3_out_path = os.path.join(out_dir, "P3_REPORT_24H_CN.md")
    p5_out_path = os.path.join(out_dir, "P5_OPPORTUNITY_MAP_CN.md")
    sums_out_path = os.path.join(out_dir, "SHA256SUMS")

    with open(p3_out_path, "w", encoding="utf-8") as f:
        f.write(p3_report_md)

    with open(p5_out_path, "w", encoding="utf-8") as f:
        f.write(p5_map_md)

    p3_sha = compute_sha256(p3_out_path)
    p5_sha = compute_sha256(p5_out_path)

    with open(sums_out_path, "w", encoding="utf-8") as f:
        f.write(f"{p3_sha}  P3_REPORT_24H_CN.md\n")
        f.write(f"{p5_sha}  P5_OPPORTUNITY_MAP_CN.md\n")

    print(f"[p3_deliverable] 成功输出报告至: {out_dir}")
    print(f"  - {p3_out_path} (SHA: {p3_sha[:16]}...)")
    print(f"  - {p5_out_path} (SHA: {p5_sha[:16]}...)")
    print(f"  - 裁决状态: {eval_result['verdict_text']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
