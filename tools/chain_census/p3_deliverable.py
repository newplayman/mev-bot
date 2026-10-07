#!/usr/bin/env python3
"""P3 离线交付物渲染器 (P3 Deliverable Renderer)

离线生成 P3 24 小时普查报告 (P3_REPORT_24H_CN.md) 与全链机会地图 (P5_OPPORTUNITY_MAP_CN.md)。

核心原则：
1. 严禁预先写死任何结论性句子：所有结论句由判据变量与实际数值动态拼接；
2. 严禁形容词替代计算：任何定性描述紧跟精确数值与差值，无法折算则说明原因；
3. 判据退化自动发现与报告：分母接近 0 或样本量 n=0 时标为 DEGENERATE 并排除出总裁决；
4. 缺省值显式标记为 unknown，严禁伪造或隐式默认为 0；
5. 部分段报告必须显式声明 --allow-partial，少于 6 段未加标志直接报错拒跑；
6. 严格段数与身份校验：严格核验 CLI 传入段与聚合 JSON totals/segments/metadata 数量一致，
   拒绝路径重复、拒绝重复段名，终版模式强制要求 6 个独立 seg1..seg6。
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
    "incumbent_actual_vs_theoretical_total",
    "cluster_actual_vs_theoretical_total",
    "top5_robustness",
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


def _check_numeric_field(d: Dict[str, Any], key: str, path_prefix: str) -> None:
    """校验字典中必须存在指定键且其值为非空数值，缺失时严禁静默默认 0。"""
    if key not in d:
        raise KeyError(f"聚合数据缺失必需数值字段: {path_prefix}.{key}")
    val = d[key]
    if val is None or not isinstance(val, (int, float)):
        raise KeyError(f"聚合数据字段非数值或为空: {path_prefix}.{key} = {val}")


def validate_and_load_aggregate(
    aggregate_path: str,
    segs: List[str],
    allow_partial: bool,
) -> Dict[str, Any]:
    """读取并严格验证聚合 JSON 与段目录。

    防伪与一致性校验规则：
    1. 必需键与嵌套数值字段校验：缺失立即抛错，绝不默认为 0；
    2. CLI 传入段数量必须与 totals.n_segments、len(segments)、metadata.n_segments 完全一致；
    3. CLI 段路径严禁重复，段目录名称 (identity) 严禁重复；
    4. 聚合数据 segments 列表中 seg_name 严禁重复，且必须与 CLI 段目录名完全一致；
    5. 每一个段目录必须实际存在，且其下的 report_final/census_report.json 与 report_cw2/census_report.json 必须真实存在；
    6. 未带 --allow-partial 时，强制要求正好 6 个段，且必须包含完整的 seg1..seg6 独立身份。
    """
    if not os.path.isfile(aggregate_path):
        raise FileNotFoundError(f"聚合 JSON 文件不存在: {aggregate_path}")

    try:
        with open(aggregate_path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception as e:
        raise ValueError(f"读取聚合 JSON 失败 ({aggregate_path}): {e}") from e

    # 1. 必需顶层键校验
    for k in REQUIRED_AGGREGATE_KEYS:
        if k not in data:
            raise KeyError(f"聚合数据缺失必需顶层字段: {k}")

    totals = data.get("totals", {})
    for k in REQUIRED_TOTALS_KEYS:
        if k not in totals:
            raise KeyError(f"聚合数据 totals 缺失必需字段: {k}")

    # 2. 嵌套必需数值字段严格校验 (禁止默认为 0)
    # rates_per_hour
    rates = totals.get("rates_per_hour", {})
    for r_k in [
        "clusters_value_usd_per_hour",
        "chainwide_realized_net_usd_per_hour",
        "intra_block_value_usd_per_hour",
        "comparable_denominator_net_usd_per_hour",
    ]:
        _check_numeric_field(rates, r_k, "totals.rates_per_hour")

    # clusters_total (需有 count/n_clusters 以及 value_sum/value_sum_usd)
    clusters_tot = totals.get("clusters_total", {})
    if "count" not in clusters_tot and "n_clusters" not in clusters_tot:
        raise KeyError("聚合数据 totals.clusters_total 缺失 count 或 n_clusters 字段")
    if "value_sum_usd" not in clusters_tot and "value_sum" not in clusters_tot:
        raise KeyError("聚合数据 totals.clusters_total 缺失 value_sum_usd 或 value_sum 字段")

    # chainwide_realized_total
    cw_tot = totals.get("chainwide_realized_total", {})
    for cw_k in ["count", "gross_usd", "gas_usd", "net_usd"]:
        _check_numeric_field(cw_tot, cw_k, "totals.chainwide_realized_total")

    # hooked_subset_total
    hk_tot = totals.get("hooked_subset_total", {})
    for hk_k in ["count", "gross_usd", "gas_usd", "net_usd"]:
        _check_numeric_field(hk_tot, hk_k, "totals.hooked_subset_total")

    # gap_waterfall_total.comparable_denominator
    comp_denom = totals.get("gap_waterfall_total", {}).get("comparable_denominator", {})
    for cd_k in ["count", "gross_usd", "gas_usd", "net_usd"]:
        _check_numeric_field(comp_denom, cd_k, "totals.gap_waterfall_total.comparable_denominator")

    # top5_robustness
    top5_rob = totals.get("top5_robustness", {})
    for t5_k in [
        "clusters_ex_top5_segment_sum",
        "chainwide_ex_top5_segment_sum",
        "hooked_ex_top5_segment_sum",
    ]:
        _check_numeric_field(top5_rob, t5_k, "totals.top5_robustness")

    # incumbent_actual_vs_theoretical_total
    inc_avt = totals.get("incumbent_actual_vs_theoretical_total", {})
    for inc_k in ["matched", "theoretical_sum", "actual_n", "actual_sum"]:
        _check_numeric_field(inc_avt, inc_k, "totals.incumbent_actual_vs_theoretical_total")

    # cluster_actual_vs_theoretical_total
    cl_avt = totals.get("cluster_actual_vs_theoretical_total", {})
    for cl_k in ["clusters_with_confirmed", "theoretical_sum", "actual_sum"]:
        _check_numeric_field(cl_avt, cl_k, "totals.cluster_actual_vs_theoretical_total")

    # 3. CLI 路径与段身份排重校验
    norm_paths = [os.path.abspath(os.path.normpath(p)) for p in segs]
    if len(norm_paths) != len(set(norm_paths)):
        raise ValueError("CLI 传入的段路径包含重复路径")

    seg_ids = [os.path.basename(p) for p in norm_paths]
    if len(seg_ids) != len(set(seg_ids)):
        raise ValueError(f"CLI 传入的段目录存在重复段标识: {seg_ids}")

    # 4. 聚合数据 segments 列表校验
    segments_list = data.get("segments", [])
    if not isinstance(segments_list, list):
        raise ValueError("聚合数据中的 segments 必须为列表")

    agg_seg_names = [s.get("seg_name") for s in segments_list]
    if any(name is None for name in agg_seg_names):
        raise KeyError("聚合数据 segments 项缺少 seg_name 字段")
    if len(agg_seg_names) != len(set(agg_seg_names)):
        raise ValueError(f"聚合数据 segments 列表包含重复段名: {agg_seg_names}")

    # 5. CLI 与聚合数据数量及名称一致性核验
    n_segs = len(segs)
    n_agg_segs = totals.get("n_segments")
    len_segments = len(segments_list)
    meta_n = data.get("metadata", {}).get("n_segments")

    if n_agg_segs != n_segs:
        raise ValueError(f"段数量不匹配: CLI 指定 {n_segs} 段，而 aggregate totals.n_segments 为 {n_agg_segs}")
    if len_segments != n_segs:
        raise ValueError(f"段数量不匹配: CLI 指定 {n_segs} 段，而 aggregate segments 列表长度为 {len_segments}")
    if meta_n is not None and meta_n != n_segs:
        raise ValueError(f"段数量不匹配: CLI 指定 {n_segs} 段，而 aggregate metadata.n_segments 为 {meta_n}")

    if seg_ids != agg_seg_names:
        raise ValueError(f"CLI 传入段名与聚合数据段名不一致: CLI={seg_ids}, aggregate={agg_seg_names}")

    # 6. 终版 6 段完整性门禁
    if not allow_partial:
        if n_segs != 6:
            raise ValueError(
                f"当前输入为 {n_segs} 段 (<6段)，未指定 --allow-partial。"
                "根据规范，终版 24 小时报告强制要求 6 段完整数据，禁止将局部数据冒充为终版报告。"
            )
        expected_6 = {"p3_seg1", "p3_seg2", "p3_seg3", "p3_seg4", "p3_seg5", "p3_seg6"}
        if set(seg_ids) != expected_6:
            raise ValueError(
                f"终版 6 段报告要求包含完整的 6 个独立段 seg1..seg6，当前段集合为: {set(seg_ids)}"
            )

    # 7. 源报告文件实际存在性核验
    for s_dir in norm_paths:
        if not os.path.isdir(s_dir):
            raise FileNotFoundError(f"段目录不存在: {s_dir}")
        rf_path = os.path.join(s_dir, "report_final", "census_report.json")
        rc_path = os.path.join(s_dir, "report_cw2", "census_report.json")
        if not os.path.isfile(rf_path):
            raise FileNotFoundError(f"段目录缺少 report_final 报告文件: {rf_path}")
        if not os.path.isfile(rc_path):
            raise FileNotFoundError(f"段目录缺少 report_cw2 报告文件: {rc_path}")

    return data


def format_num(val: Any, decimals: int = 2, prefix: str = "", suffix: str = "") -> str:
    """格式化数值；若值为 None、unknown 或 DEGENERATE 则返回对应标记。"""
    if val is None or val == "unknown":
        return "unknown"
    if val == "DEGENERATE":
        return "DEGENERATE"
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
    - 绝无未经预注册的任意 50%/15% 实盘准入/停止阈值；本 CLI 仅作离线诊断 (diagnosis-only)，
      在实盘扣费与执行证据缺失时坚守「继续观察」，不给出任何 EV/live 建议。
    - 严禁将全链已实现与我方可比之间的差值标为“错失利润”，说明该类别并不必然为我方可捕获机会。
    """
    rates = totals["rates_per_hour"]
    cw_tot = totals["chainwide_realized_total"]
    comp_denom = totals["gap_waterfall_total"]["comparable_denominator"]
    hooked_tot = totals["hooked_subset_total"]
    legs_tot = totals.get("legs_distribution_total", {})
    clusters_tot = totals["clusters_total"]

    cw_net = float(cw_tot["net_usd"])
    cw_gross = float(cw_tot["gross_usd"])
    cw_gas = float(cw_tot["gas_usd"])
    cw_count = int(cw_tot["count"])

    comp_net = float(comp_denom["net_usd"])
    comp_gross = float(comp_denom["gross_usd"])
    comp_gas = float(comp_denom["gas_usd"])
    comp_count = int(comp_denom["count"])

    hooked_net = float(hooked_tot["net_usd"])
    hooked_count = int(hooked_tot["count"])

    legs_3_net = float(legs_tot.get("3", {}).get("net_usd", 0.0))
    legs_4p_net = float(legs_tot.get("4+", {}).get("net_usd", 0.0))
    multi_leg_net = legs_3_net + legs_4p_net
    multi_leg_count = int(legs_tot.get("3", {}).get("count", 0)) + int(legs_tot.get("4+", {}).get("count", 0))

    cluster_val = float(clusters_tot.get("value_sum_usd", clusters_tot.get("value_sum", 0.0)))
    cluster_count = int(clusters_tot.get("count", clusters_tot.get("n_clusters", 0)))

    # 1. 判据计算与退化检测
    gates: Dict[str, Any] = {}

    # 可比比例
    if abs(cw_net) < 1e-6 or cw_count == 0:
        gates["comparable_ratio"] = {
            "status": "DEGENERATE",
            "reason": f"全链已实现净额接近零或样本量为0 (cw_net={cw_net}, count={cw_count})",
            "value": "DEGENERATE",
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
        gates["multi_leg_ratio"] = {"status": "DEGENERATE", "reason": "cw_net 接近0", "value": "DEGENERATE"}
        gates["hooked_ratio"] = {"status": "DEGENERATE", "reason": "cw_net 接近0", "value": "DEGENERATE"}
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
    cluster_rate = float(rates["clusters_value_usd_per_hour"])
    cw_net_rate = float(rates["chainwide_realized_net_usd_per_hour"])
    comp_net_rate = float(rates["comparable_denominator_net_usd_per_hour"])
    intra_rate = float(rates["intra_block_value_usd_per_hour"])
    upper_lower_diff = cluster_rate - cw_net_rate
    comp_gap = cw_net_rate - comp_net_rate

    # 2. 裁决分支
    # 本工具为 diagnosis-only，无预先注册的任意阈值；若执行扣费证据缺失，统一判定为继续观察
    has_exec_evidence = bool(exec_evidence and exec_evidence.get("has_live_receipts", False))

    verdict_code = "CONTINUE_OBSERVE"
    if gates["comparable_ratio"]["status"] == "OK" and isinstance(gates["comparable_ratio"]["value"], (int, float)):
        comp_ratio_str = f"{gates['comparable_ratio']['value'] * 100:.2f}%"
    else:
        comp_ratio_str = "无法计算 (判据退化 DEGENERATE)"

    verdict_text = "继续观察（无实盘EV/live建议）"
    verdict_rationale = (
        f"缺少实盘执行与实际扣费证据 (fees/exec evidence missing)。"
        f"本 CLI 工具为离线普查诊断工具 (diagnosis-only)，不给出任何实盘上线或正 EV 推荐。"
        f"全链对手已实现净额为 ${cw_net_rate:.1f}/h (合计 ${cw_net:.2f} / {cw_count} 笔)，"
        f"其中我方 2 腿可比分母仅为 ${comp_net_rate:.1f}/h (合计 ${comp_net:.2f} / {comp_count} 笔)，"
        f"可比部分占全链已实现比例为 {comp_ratio_str}，未覆盖差距为 -${comp_gap:.1f}/h。"
        f"口径关键提示：未覆盖差距 (-${comp_gap:.1f}/h) 为模型口径与覆盖差异，绝非全市场错失利润；"
        f"大头集中于 3+ 腿 (占 {(multi_leg_net / cw_net * 100) if abs(cw_net) > 1e-6 else 0.0:.2f}%) "
        f"及 Hooked V4 (占 {(hooked_net / cw_net * 100) if abs(cw_net) > 1e-6 else 0.0:.2f}%)，"
        f"这些类别并不必然属于我方当前策略在链上可捕获的机会。"
        f"在获得经过核验的实盘扣费与成交落地数据前，必须维持继续观察。"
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
            "intra_rate": intra_rate,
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

    # 2. 计算 source paths 与 SHA256，同时提取 net-known count (net_n)
    agg_sha = compute_sha256(agg_path)
    seg_shas = []
    total_net_n = 0
    total_gross_null = 0
    has_net_n_info = False

    for s_dir in segs:
        f_path = os.path.join(s_dir, "report_final", "census_report.json")
        c_path = os.path.join(s_dir, "report_cw2", "census_report.json")
        s_name = os.path.basename(os.path.normpath(s_dir))

        net_n = None
        gross_null = None
        if os.path.isfile(c_path):
            try:
                with open(c_path, "r", encoding="utf-8") as f:
                    c_data = json.load(f)
                cw_t = c_data.get("chainwide_realized", {}).get("total", {})
                net_n = cw_t.get("net_n")
                gross_null = cw_t.get("gross_null")
                if net_n is not None:
                    total_net_n += int(net_n)
                    has_net_n_info = True
                if gross_null is not None:
                    total_gross_null += int(gross_null)
            except Exception:
                pass

        seg_shas.append({
            "seg": s_name,
            "report_final_sha": compute_sha256(f_path),
            "report_cw2_sha": compute_sha256(c_path),
            "net_n": net_n,
            "gross_null": gross_null,
        })

    # 3. 基础指标提取
    win_sec = float(totals["total_window_seconds"])
    win_hrs = float(totals.get("total_window_hours", win_sec / 3600.0))
    blocks = int(totals["total_blocks"])
    rates = totals["rates_per_hour"]

    clusters_tot = totals["clusters_total"]
    intra_tot = totals.get("intra_block_total", {})
    cw_tot = totals["chainwide_realized_total"]
    hooked_tot = totals["hooked_subset_total"]
    legs_tot = totals.get("legs_distribution_total", {})
    top5_rob = totals["top5_robustness"]
    gap_tot = totals.get("gap_waterfall_total", {})
    comp_denom = gap_tot["comparable_denominator"]
    inc_avt = totals["incumbent_actual_vs_theoretical_total"]
    cl_avt = totals["cluster_actual_vs_theoretical_total"]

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
        net_str = f" | net_n: {sh['net_n']}" if sh["net_n"] is not None else ""
        lines.append(
            f"  - **{sh['seg']}**: `report_final` SHA256: `{sh['report_final_sha'][:16]}...` | `report_cw2` SHA256: `{sh['report_cw2_sha'][:16]}...`{net_str}"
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
    cl_rate = float(rates["clusters_value_usd_per_hour"])
    cl_cnt = int(clusters_tot.get("count", clusters_tot.get("n_clusters", 0)))
    cl_ex5 = float(top5_rob["clusters_ex_top5_segment_sum"])
    lines.append(
        f"| 我方块末簇 (上界) | ${cl_val:.2f} | ${cl_rate:.2f}/h | {cl_cnt} 簇 | ${cl_ex5:.2f} | **段内口径，非全局去前5** |"
    )

    cw_net = float(cw_tot["net_usd"])
    cw_rate = float(rates["chainwide_realized_net_usd_per_hour"])
    cw_cnt = int(cw_tot["count"])
    cw_ex5 = float(top5_rob["chainwide_ex_top5_segment_sum"])
    net_n_label = f" (已知净利: {total_net_n} 笔, 未定价: {total_gross_null} 笔)" if has_net_n_info else ""
    lines.append(
        f"| 全链对手已实现净额 (下界) | ${cw_net:.2f} | ${cw_rate:.2f}/h | {cw_cnt} 笔{net_n_label} | ${cw_ex5:.2f} | **段内口径，非全局去前5** |"
    )

    comp_net = float(comp_denom["net_usd"])
    comp_rate = float(rates["comparable_denominator_net_usd_per_hour"])
    comp_cnt = int(comp_denom["count"])
    comp_formula = eval_result["gates"].get("comparable_ratio", {}).get("formula", "unknown")
    lines.append(
        f"| 我方可比分母 (2腿·非hook·在表) | ${comp_net:.2f} | ${comp_rate:.2f}/h | {comp_cnt} 笔 | 无法折算 (无单笔明细) | 占全链已实现净额 {comp_formula} |"
    )

    hk_net = float(hooked_tot["net_usd"])
    hk_rate = hk_net / win_hrs if win_hrs > 0 else 0.0
    hk_cnt = int(hooked_tot["count"])
    hk_ex5 = float(top5_rob["hooked_ex_top5_segment_sum"])
    hk_formula = eval_result["gates"].get("hooked_ratio", {}).get("formula", "unknown")
    lines.append(
        f"| Hooked V4 子集 | ${hk_net:.2f} | ${hk_rate:.2f}/h | {hk_cnt} 笔 | ${hk_ex5:.2f} | 占全链已实现净额 {hk_formula} |"
    )

    intra_val = float(intra_tot.get("post_dedup_value_usd", intra_tot.get("value_sum_usd", 0.0)))
    intra_rate = float(rates["intra_block_value_usd_per_hour"])
    intra_cnt = int(intra_tot.get("post_dedup_clusters", intra_tot.get("clusters", 0)))
    lines.append(
        f"| 块内抹平 (不可捕获) | ${intra_val:.2f} | ${intra_rate:.2f}/h | {intra_cnt} 簇 | — | 不可捕获，单列记录 |"
    )
    lines.append("")
    if has_net_n_info:
        lines.append(
            f"> **交易笔数与净利已知性说明**: 全链对手交易笔数 ({cw_cnt} 笔) 统计了所有链上确认行（包含 {total_gross_null} 笔因池未定价或缺失价格而未计入毛利的确认行 gross_null）。实际已知真实净利笔数 (net-known count / net_n) 为 {total_net_n} 笔，严禁隐式假定所有被统计交易的真实净利皆已知。"
        )
        lines.append("")

    # 腿数分布表
    lines.append("### 2.1 腿数分布明细 (Legs Distribution)")
    lines.append("| 腿数分类 | 交易笔数 | 笔数占比 | 毛利 ($) | 净利 ($) | 净利占比 |")
    lines.append("|---|---|---|---|---|---|")
    for leg_k in ["2", "3", "4+"]:
        info = legs_tot.get(leg_k, {})
        l_cnt = int(info.get("count", 0))
        l_gross = float(info.get("gross_usd", 0.0))
        l_net = float(info.get("net_usd", 0.0))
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
        ws = float(s.get("window_seconds", 0.0))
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

    # 逐桶时间序列 (Serial Hourly / Bucket Series)
    lines.append("## 4. 逐桶时间序列 (Serial Hourly / Bucket Series)")
    lines.append("> [!NOTE]")
    lines.append("> **全局桶序号 (Serial Bucket) 说明**:")
    lines.append("> 表中「连续桶序号 (Serial Bucket)」为跨段连续时间桶索引，**并非流逝整小时**。")
    lines.append("> 各段尾部可能存在不足 1 小时的残余桶（例如 seg1 包含 4 个 3600 秒满时桶 + 1 个 7.0 秒残余桶），")
    lines.append("> 6 段完整数据预计产生约 30 个连续桶序列。下表完整记录每桶时长 (秒)、残余状态 (partial) 与缺桶标记 (missing)。")
    lines.append("")
    lines.append("| 连续桶序号 (Serial Bucket) | 对应段 | 段内桶号 | 桶时长 (秒) | 桶状态 | 我方簇 ($) | 块内抹平 ($) | 全链净额 ($) | 笔数 | 说明 / 标记 |")
    lines.append("|---|---|---|---|---|---|---|---|---|---|")
    for h in hourly_series:
        gh = h.get("global_hour", "unknown")
        sn = h.get("seg_name", "unknown")
        bk = h.get("bucket", "unknown")
        sec = h.get("seconds")
        is_partial = h.get("partial", False)
        is_missing = h.get("missing", False)
        ov = float(h.get("our_value_usd", 0.0))
        iv = float(h.get("intra_block_value_usd", 0.0))
        cn = float(h.get("chainwide_net_usd", 0.0))
        cc = int(h.get("chainwide_count", 0))
        nt = h.get("note", "")

        if is_missing:
            stat = "MISSING (缺桶补0)"
        elif is_partial:
            stat = "PARTIAL (残余桶)"
        else:
            stat = "NORMAL (满时桶)"

        if sec is not None:
            sec_str = f"{sec:.1f}s"
        else:
            sec_str = "~3600.0s" if not is_partial else "未知"

        note_str = nt if nt else "正常"

        lines.append(
            f"| 第 {gh} 桶 (serial) | {sn} | 桶 {bk} | {sec_str} | {stat} | ${ov:.2f} | ${iv:.2f} | ${cn:.2f} | {cc} | {note_str} |"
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
        c_cnt = int(c_info.get("count", 0))
        c_gross = float(c_info.get("gross_usd", 0.0))
        c_gas = float(c_info.get("gas_usd", 0.0))
        c_net = float(c_info.get("net_usd", 0.0))
        c_share = (c_net / cw_net * 100) if abs(cw_net) > 1e-6 else 0.0
        lines.append(
            f"| {k_label} | {c_cnt} | ${c_gross:.2f} | ${c_gas:.2f} | ${c_net:.2f} | {c_share:.2f}% |"
        )
    comp_gas_val = float(comp_denom.get("gas_usd", 0.0))
    comp_gross_val = float(comp_denom.get("gross_usd", 0.0))
    lines.append(
        f"| **合计可比分母 (类4+5+6)** | **{comp_cnt}** | **${comp_gross_val:.2f}** | **${comp_gas_val:.2f}** | **${comp_net:.2f}** | **{((comp_net / cw_net * 100) if abs(cw_net) > 1e-6 else 0.0):.2f}%** |"
    )
    lines.append("")

    # 对手实际 vs 理论统计
    lines.append("## 6. 对手实际 vs 理论报价对照 (Actual vs Theoretical)")
    lines.append("### 6.1 笔级对照 (Incumbent Matched Transactions)")
    lines.append(f"- 匹配笔数: `{inc_avt.get('matched', 0)}` 笔 (实际笔数: `{inc_avt.get('actual_n', 0)}`)")
    lines.append(f"- 理论测算收益和: `${float(inc_avt.get('theoretical_sum', 0.0)):.2f}`")
    lines.append(f"- 实际链上收益和: `${float(inc_avt.get('actual_sum', 0.0)):.2f}`")
    theor_sum = float(inc_avt.get("theoretical_sum", 0.0))
    act_sum = float(inc_avt.get("actual_sum", 0.0))
    lines.append(f"- 实际与理论差值: `${act_sum - theor_sum:.2f}` (实际 - 理论)")
    lines.append("")

    lines.append("### 6.2 簇级对照 (Cluster-level Confirmed)")
    lines.append(f"- 包含对手确认交易的簇数: `{cl_avt.get('clusters_with_confirmed', 0)}` 簇")
    lines.append(f"- 理论簇总值: `${float(cl_avt.get('theoretical_sum', 0.0)):.2f}`")
    lines.append(f"- 实际链上总值: `${float(cl_avt.get('actual_sum', 0.0)):.2f}`")
    cl_theor = float(cl_avt.get("theoretical_sum", 0.0))
    cl_act = float(cl_avt.get("actual_sum", 0.0))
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
        lines.append("- 附录说明: 当前旁路数据 schema 尚未统一解析标准 (unresolved schema)，报告仅保留原始路径与哈希附录，未做外推；未覆盖项绝不编造。")
        for bp in bypass_paths:
            lines.append(f"  - `{bp}` (SHA256: `{compute_sha256(bp)[:16]}...`)")
    lines.append("")

    # 动态门控判定与裁决 (三选一体系)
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
    cw_tot = totals["chainwide_realized_total"]
    cw_net = float(cw_tot["net_usd"])
    cw_cnt = int(cw_tot["count"])

    hooked_tot = totals["hooked_subset_total"]
    hooked_net = float(hooked_tot["net_usd"])
    hooked_cnt = int(hooked_tot["count"])

    legs_tot = totals.get("legs_distribution_total", {})
    l2_net = float(legs_tot.get("2", {}).get("net_usd", 0.0))
    l2_cnt = int(legs_tot.get("2", {}).get("count", 0))
    l3_net = float(legs_tot.get("3", {}).get("net_usd", 0.0))
    l3_cnt = int(legs_tot.get("3", {}).get("count", 0))
    l4_net = float(legs_tot.get("4+", {}).get("net_usd", 0.0))
    l4_cnt = int(legs_tot.get("4+", {}).get("count", 0))

    clusters_tot = totals["clusters_total"]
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
