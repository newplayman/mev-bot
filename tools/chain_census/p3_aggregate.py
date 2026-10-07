#!/usr/bin/env python3
"""P3 24 小时跨段汇总脚本 (P3AGG)

读取 P3 普查各个单段的两份报告 JSON：
1. 引擎口径: <seg_dir>/report_final/census_report.json
2. 全链对手口径: <seg_dir>/report_cw2/census_report.json

输出:
1. 段表: 每段 区间块、窗口秒数、report_flags、我方块末簇（个数/合计/去前5）、块内抹平、
   全链已实现（笔数/毛/gas/净/去前5笔）、hooked 子集、腿数分布（2/3/4+）。
2. 24h 合计: 逐段相加的可加量；不可相加量（集中度、中位数）只列各段值，严禁相加平均；$/h 速率。
3. 小时序列: 拼接各段 time_series（缺失桶补 0 并标注），输出逐小时我方簇值与全链已实现净额。
4. 去掉前 5: 检查各段是否有完整簇级/笔级明细；若无则列各段去前 5 并注明“段内口径”。
5. 差距瀑布与可比分母: 逐段列 gap_waterfall 各互斥类别与可比分母，并给 24h 合计。
6. 对手实际 vs 理论: 笔级与簇级逐段与合计。
7. --notes: 段级注记原样附在段表与注记节。
"""

import argparse
import json
import os
import sys
from typing import Any, Dict, List, Optional, Tuple


def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="P3 24 小时跨段汇总脚本 (tools/chain_census/p3_aggregate.py)"
    )
    parser.add_argument(
        "--segs",
        nargs="+",
        required=True,
        help="段目录列表（如 p3_seg1 p3_seg2 ...，或逗号分隔列表）",
    )
    parser.add_argument(
        "--out-json",
        default="",
        help="输出 JSON 路径（可选）",
    )
    parser.add_argument(
        "--out-md",
        default="",
        help="输出 Markdown 报告路径（可选）",
    )
    parser.add_argument(
        "--notes",
        default="",
        help="可选段级注记，支持 JSON 字符串或 JSON 文件路径（例如: '{\"seg3\": \"降级窗口\"}'）",
    )
    return parser.parse_args(argv)


def parse_notes_arg(notes_arg: str) -> Dict[str, str]:
    """解析 --notes 参数，支持 JSON 文件路径或 JSON 字符串。"""
    if not notes_arg or not notes_arg.strip():
        return {}
    raw = notes_arg.strip()
    if os.path.exists(raw):
        try:
            with open(raw, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict):
                    return {str(k): str(v) for k, v in data.items()}
        except Exception as e:
            raise ValueError(f"无法读取 --notes 文件 {raw}: {e}") from e

    try:
        data = json.loads(raw)
        if isinstance(data, dict):
            return {str(k): str(v) for k, v in data.items()}
    except json.JSONDecodeError as e:
        raise ValueError(f"无法将 --notes 解析为有效 JSON: {e}") from e

    return {}


def normalize_seg_key(name: str) -> str:
    """归一化段名称匹配 key，例如 'p3_seg3' -> 'seg3', 'seg3' -> 'seg3'。"""
    cleaned = os.path.basename(os.path.normpath(name)).lower()
    if cleaned.startswith("p3_"):
        cleaned = cleaned[3:]
    return cleaned


def find_seg_note(notes: Dict[str, str], seg_dir: str) -> str:
    """根据段路径查找注记。"""
    if not notes:
        return ""
    base = os.path.basename(os.path.normpath(seg_dir))
    norm = normalize_seg_key(base)
    # 尝试匹配全路径、basename、归一化名
    for k, v in notes.items():
        k_norm = normalize_seg_key(k)
        if k == seg_dir or k == base or k_norm == norm:
            return v
    return ""


def load_single_segment(seg_dir: str) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """加载单段的两份 JSON 报告。如果缺少任何一份，报错。"""
    if not os.path.isdir(seg_dir):
        raise FileNotFoundError(f"段目录不存在: {seg_dir}")

    final_path = os.path.join(seg_dir, "report_final", "census_report.json")
    cw2_path = os.path.join(seg_dir, "report_cw2", "census_report.json")

    if not os.path.isfile(final_path):
        raise FileNotFoundError(f"段缺少引擎口径报告: {final_path}")
    if not os.path.isfile(cw2_path):
        raise FileNotFoundError(f"段缺少全链对手口径报告: {cw2_path}")

    try:
        with open(final_path, "r", encoding="utf-8") as f:
            final_data = json.load(f)
    except Exception as e:
        raise ValueError(f"读取引擎报告 JSON 失败 ({final_path}): {e}") from e

    try:
        with open(cw2_path, "r", encoding="utf-8") as f:
            cw2_data = json.load(f)
    except Exception as e:
        raise ValueError(f"读取全链对手报告 JSON 失败 ({cw2_path}): {e}") from e

    return final_data, cw2_data


def extract_segment_metrics(
    seg_dir: str,
    final_data: Dict[str, Any],
    cw2_data: Dict[str, Any],
    note: str = "",
) -> Dict[str, Any]:
    """从单段两份 JSON 中提取规范字段。"""
    seg_name = os.path.basename(os.path.normpath(seg_dir))

    # 区间块与时间
    from_block = final_data.get("from_block", 0)
    to_block = final_data.get("to_block", 0)
    blocks = final_data.get("blocks", to_block - from_block + 1 if to_block >= from_block else 0)
    window_seconds = float(final_data.get("window_seconds", 0.0))

    # 标记
    flags_final = list(final_data.get("report_flags", []))
    flags_cw2 = list(cw2_data.get("report_flags", []))
    # 合并去重保留顺序
    all_flags = []
    for fl in flags_final + flags_cw2:
        if fl not in all_flags:
            all_flags.append(fl)

    # 1. 我方块末簇
    clusters_f = final_data.get("clusters", {})
    n_clusters = int(clusters_f.get("n_clusters", 0))
    cluster_value_sum = float(clusters_f.get("value_sum", 0.0))
    ex_top5_obj = clusters_f.get("ex_top5", {})
    cluster_ex_top5_sum = float(ex_top5_obj.get("value_sum", 0.0)) if ex_top5_obj else 0.0

    # 不可相加量: 簇中位数
    cluster_value_p50 = clusters_f.get("value_p50")
    cluster_value_p90 = clusters_f.get("value_p90")
    cluster_duration_p50 = clusters_f.get("duration_p50")
    cluster_duration_p90 = clusters_f.get("duration_p90")

    # 2. 块内抹平 (来自 final_data)
    intra_obj = final_data.get("intra_block_only", {})
    intra_post = intra_obj.get("post_dedup", {})
    intra_clusters = int(intra_post.get("clusters", 0))
    intra_value_sum = float(intra_post.get("value_sum_usd", 0.0))
    intra_pre = intra_obj.get("pre_dedup", {})
    intra_pre_count = int(intra_pre.get("count", 0))
    intra_pre_peak_sum = float(intra_pre.get("peak_sum_usd", 0.0))

    # 3. 全链已实现套利 (来自 cw2_data.chainwide_realized)
    cw_obj = cw2_data.get("chainwide_realized", {})
    cw_total = cw_obj.get("total", {})
    cw_count = int(cw_total.get("count", 0))
    cw_gross_usd = float(cw_total.get("gross_usd", 0.0))
    cw_gas_usd = float(cw_total.get("gas_usd", 0.0))
    cw_net_usd = float(cw_total.get("net_usd", 0.0))

    cw_robust = cw_obj.get("tail_robustness", {}).get("all", {})
    cw_ex_top5_usd = float(cw_robust.get("ex_top5_total_usd", 0.0)) if cw_robust else 0.0
    cw_top5_usd = float(cw_robust.get("top5_usd", 0.0)) if cw_robust else 0.0

    # 集中度（不可相加量）
    cw_conc = cw_obj.get("concentration", {})
    cw_top1_share = cw_conc.get("top1_share")
    cw_top3_share = cw_conc.get("top3_share")
    cw_top5_share = cw_conc.get("top5_share")

    # 4. Hooked 子集
    cw_hooked = cw_obj.get("by_hooked", {}).get("touches_hooked_v4", {})
    hooked_count = int(cw_hooked.get("count", 0))
    hooked_gross_usd = float(cw_hooked.get("gross_usd", 0.0))
    hooked_gas_usd = float(cw_hooked.get("gas_usd", 0.0))
    hooked_net_usd = float(cw_hooked.get("net_usd", 0.0))

    hooked_robust = cw_obj.get("tail_robustness", {}).get("hooked", {})
    hooked_ex_top5_usd = float(hooked_robust.get("ex_top5_total_usd", 0.0)) if hooked_robust else 0.0

    # 5. 腿数分布
    cw_legs = cw_obj.get("by_legs", {})
    leg2 = cw_legs.get("2", {})
    leg3 = cw_legs.get("3", {})
    leg4p = cw_legs.get("4+", {})
    legs_dist = {
        "2": {
            "count": int(leg2.get("count", 0)),
            "net_usd": float(leg2.get("net_usd", 0.0)),
            "gross_usd": float(leg2.get("gross_usd", 0.0)),
        },
        "3": {
            "count": int(leg3.get("count", 0)),
            "net_usd": float(leg3.get("net_usd", 0.0)),
            "gross_usd": float(leg3.get("gross_usd", 0.0)),
        },
        "4+": {
            "count": int(leg4p.get("count", 0)),
            "net_usd": float(leg4p.get("net_usd", 0.0)),
            "gross_usd": float(leg4p.get("gross_usd", 0.0)),
        },
    }

    # 6. 差距瀑布与可比分母 (取全链对手 cw2 口径)
    gap_obj = cw2_data.get("gap_waterfall", {})
    gap_classes_raw = gap_obj.get("classes", [])
    gap_classes: Dict[str, Dict[str, Any]] = {}
    for c in gap_classes_raw:
        c_name = c.get("class", "")
        if c_name:
            gap_classes[c_name] = {
                "label": c.get("label", c_name),
                "count": int(c.get("count", 0)),
                "gross_usd": float(c.get("gross_usd", 0.0)),
                "gas_usd": float(c.get("gas_usd", 0.0)),
                "net_usd": float(c.get("net_usd", 0.0)),
                "net_n": int(c.get("net_n", 0)),
            }

    comp_denom_raw = gap_obj.get("comparable_denominator", {})
    comp_denom = {
        "count": int(comp_denom_raw.get("count", 0)),
        "gross_usd": float(comp_denom_raw.get("gross_usd", 0.0)),
        "gas_usd": float(comp_denom_raw.get("gas_usd", 0.0)),
        "net_usd": float(comp_denom_raw.get("net_usd", 0.0)),
        "net_n": int(comp_denom_raw.get("net_n", 0)),
        "label": comp_denom_raw.get("label", "可比分母（类4+5+6）"),
    }

    # 7. 对手实际 vs 理论 (笔级与簇级)
    # 笔级 (incumbent_actual_vs_theoretical.confirmed_only)
    inc_avt = cw2_data.get("incumbent_actual_vs_theoretical", {})
    inc_conf = inc_avt.get("confirmed_only", {})
    incumbent_avt = {
        "matched": int(inc_conf.get("matched", 0)),
        "theoretical_sum": float(inc_conf.get("theoretical_sum", 0.0)),
        "theoretical_median": inc_conf.get("theoretical_median"),
        "actual_n": int(inc_conf.get("actual_n", 0)),
        "actual_sum": float(inc_conf.get("actual_sum", 0.0)),
        "actual_median": inc_conf.get("actual_median"),
    }

    # 簇级 (cluster_actual_vs_theoretical)
    cl_avt = cw2_data.get("cluster_actual_vs_theoretical", {})
    cluster_avt = {
        "clusters_with_confirmed": int(cl_avt.get("clusters_with_confirmed_incumbent", 0)),
        "theoretical_sum": float(cl_avt.get("theoretical_sum", 0.0)),
        "theoretical_median": cl_avt.get("theoretical_median"),
        "actual_sum": float(cl_avt.get("actual_sum", 0.0)),
        "actual_median": cl_avt.get("actual_median"),
    }

    # 8. 时间桶
    time_series_buckets = final_data.get("time_series", {}).get("buckets", [])
    cw_hourly_buckets = cw_obj.get("hourly", {}).get("buckets", [])

    return {
        "seg_dir": seg_dir,
        "seg_name": seg_name,
        "from_block": from_block,
        "to_block": to_block,
        "blocks": blocks,
        "window_seconds": window_seconds,
        "flags_final": flags_final,
        "flags_cw2": flags_cw2,
        "report_flags": all_flags,
        "note": note,
        "clusters": {
            "n_clusters": n_clusters,
            "value_sum": cluster_value_sum,
            "ex_top5_value_sum": cluster_ex_top5_sum,
            "value_p50": cluster_value_p50,
            "value_p90": cluster_value_p90,
            "duration_p50": cluster_duration_p50,
            "duration_p90": cluster_duration_p90,
        },
        "intra_block": {
            "clusters": intra_clusters,
            "value_sum_usd": intra_value_sum,
            "pre_dedup_count": intra_pre_count,
            "pre_dedup_peak_sum_usd": intra_pre_peak_sum,
        },
        "chainwide_realized": {
            "count": cw_count,
            "gross_usd": cw_gross_usd,
            "gas_usd": cw_gas_usd,
            "net_usd": cw_net_usd,
            "ex_top5_net_usd": cw_ex_top5_usd,
            "top5_usd": cw_top5_usd,
            "top1_share": cw_top1_share,
            "top3_share": cw_top3_share,
            "top5_share": cw_top5_share,
        },
        "hooked_subset": {
            "count": hooked_count,
            "gross_usd": hooked_gross_usd,
            "gas_usd": hooked_gas_usd,
            "net_usd": hooked_net_usd,
            "ex_top5_net_usd": hooked_ex_top5_usd,
        },
        "legs_distribution": legs_dist,
        "gap_waterfall": {
            "classes": gap_classes,
            "comparable_denominator": comp_denom,
        },
        "incumbent_actual_vs_theoretical": incumbent_avt,
        "cluster_actual_vs_theoretical": cluster_avt,
        "raw_time_series_buckets": time_series_buckets,
        "raw_cw_hourly_buckets": cw_hourly_buckets,
    }


def stitch_hourly_series(segments: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """拼接各段 time_series（按时间桶），缺失桶补 0 并标注。

    对每个段检查预期桶序列（0..N）：
    如果某个预期桶索引缺失，则补 0 并标记 missing=True。
    同时计算全局连续小时编号。
    """
    stitched: List[Dict[str, Any]] = []
    global_hour_counter = 0

    for seg in segments:
        seg_name = seg["seg_name"]
        ts_buckets = seg.get("raw_time_series_buckets", [])
        cw_buckets = seg.get("raw_cw_hourly_buckets", [])

        # 建立 bucket -> item 映射
        ts_map = {b.get("bucket"): b for b in ts_buckets if b.get("bucket") is not None}
        cw_map = {b.get("bucket"): b for b in cw_buckets if b.get("bucket") is not None}

        # 确定该段所有存在的桶编号
        all_bucket_indices = sorted(set(list(ts_map.keys()) + list(cw_map.keys())))
        if not all_bucket_indices:
            # 该段完全无桶，补一个 0 桶并标记
            global_hour_counter += 1
            stitched.append({
                "global_hour": global_hour_counter,
                "seg_name": seg_name,
                "bucket": 0,
                "our_clusters": 0,
                "our_value_usd": 0.0,
                "intra_block_value_usd": 0.0,
                "chainwide_count": 0,
                "chainwide_net_usd": 0.0,
                "partial": False,
                "seconds": None,
                "missing": True,
                "note": "缺失桶补0（整段无时间桶）",
            })
            continue

        max_b = max(all_bucket_indices)
        # 遍历从 0 到 max_b，如果中间有空缺则补 0
        for b_idx in range(max_b + 1):
            global_hour_counter += 1
            is_missing = (b_idx not in ts_map) and (b_idx not in cw_map)

            ts_item = ts_map.get(b_idx, {})
            cw_item = cw_map.get(b_idx, {})

            our_clusters = int(ts_item.get("clusters", 0))
            our_val = float(ts_item.get("cluster_value_usd", 0.0))
            intra_val = float(ts_item.get("intra_block_value_usd", 0.0))
            cw_count = int(cw_item.get("count", 0))
            cw_net = float(cw_item.get("net_usd", 0.0))
            partial = bool(ts_item.get("partial", False) or cw_item.get("partial", False))
            sec = ts_item.get("seconds") or cw_item.get("seconds")

            note = ""
            if is_missing:
                note = "缺失桶补0"
            elif partial:
                note = f"尾部不足1小时（{sec}s）"

            stitched.append({
                "global_hour": global_hour_counter,
                "seg_name": seg_name,
                "bucket": b_idx,
                "our_clusters": our_clusters,
                "our_value_usd": our_val,
                "intra_block_value_usd": intra_val,
                "chainwide_count": cw_count,
                "chainwide_net_usd": cw_net,
                "partial": partial,
                "seconds": sec,
                "missing": is_missing,
                "note": note,
            })

    return stitched


def aggregate_metrics(segments: List[Dict[str, Any]]) -> Dict[str, Any]:
    """汇总各段指标：可加量逐段累加，不可加量保留各段值。"""
    n_segs = len(segments)
    if n_segs == 0:
        raise ValueError("段列表为空，无法进行汇总")

    # 1. 基础总计
    total_window_seconds = sum(s["window_seconds"] for s in segments)
    total_blocks = sum(s["blocks"] for s in segments)

    # 2. 我方块末簇
    total_clusters_count = sum(s["clusters"]["n_clusters"] for s in segments)
    total_clusters_value_usd = sum(s["clusters"]["value_sum"] for s in segments)
    # 段内口径去前 5 和（注意：仅供参考，明确标注非全局去前5）
    sum_segment_cluster_ex_top5 = sum(s["clusters"]["ex_top5_value_sum"] for s in segments)

    # 3. 块内抹平
    total_intra_clusters = sum(s["intra_block"]["clusters"] for s in segments)
    total_intra_value_usd = sum(s["intra_block"]["value_sum_usd"] for s in segments)
    total_intra_pre_count = sum(s["intra_block"]["pre_dedup_count"] for s in segments)
    total_intra_pre_peak_usd = sum(s["intra_block"]["pre_dedup_peak_sum_usd"] for s in segments)

    # 4. 全链已实现套利
    total_cw_count = sum(s["chainwide_realized"]["count"] for s in segments)
    total_cw_gross_usd = sum(s["chainwide_realized"]["gross_usd"] for s in segments)
    total_cw_gas_usd = sum(s["chainwide_realized"]["gas_usd"] for s in segments)
    total_cw_net_usd = sum(s["chainwide_realized"]["net_usd"] for s in segments)
    sum_segment_cw_ex_top5 = sum(s["chainwide_realized"]["ex_top5_net_usd"] for s in segments)

    # 5. Hooked 子集
    total_hooked_count = sum(s["hooked_subset"]["count"] for s in segments)
    total_hooked_gross_usd = sum(s["hooked_subset"]["gross_usd"] for s in segments)
    total_hooked_gas_usd = sum(s["hooked_subset"]["gas_usd"] for s in segments)
    total_hooked_net_usd = sum(s["hooked_subset"]["net_usd"] for s in segments)
    sum_segment_hooked_ex_top5 = sum(s["hooked_subset"]["ex_top5_net_usd"] for s in segments)

    # 6. 腿数分布累加
    total_legs: Dict[str, Dict[str, Any]] = {"2": {"count": 0, "net_usd": 0.0, "gross_usd": 0.0},
                                             "3": {"count": 0, "net_usd": 0.0, "gross_usd": 0.0},
                                             "4+": {"count": 0, "net_usd": 0.0, "gross_usd": 0.0}}
    for s in segments:
        for leg_k in ["2", "3", "4+"]:
            leg_info = s["legs_distribution"].get(leg_k, {})
            total_legs[leg_k]["count"] += leg_info.get("count", 0)
            total_legs[leg_k]["net_usd"] += leg_info.get("net_usd", 0.0)
            total_legs[leg_k]["gross_usd"] += leg_info.get("gross_usd", 0.0)

    # 7. 差距瀑布各互斥类累加
    # 互斥顺序及类定义
    waterfall_order = [
        ("hooked_v4", "触及 hooked V4 池"),
        ("three_plus_leg", "3 腿及以上环路"),
        ("coverage_gap", "有腿池不在 watchlist（覆盖缺口）"),
        ("comparable_matched", "2 腿且匹配到我方块末 episode（可比）"),
        ("intra_block_neutralised", "2 腿，与同池块内抹平记录同块且更晚 tx"),
        ("unknown", "未知（2 腿、未匹配，原因未知）"),
    ]
    total_gap_classes: Dict[str, Dict[str, Any]] = {}
    for c_key, c_label in waterfall_order:
        total_gap_classes[c_key] = {
            "label": c_label,
            "count": sum(s["gap_waterfall"]["classes"].get(c_key, {}).get("count", 0) for s in segments),
            "gross_usd": sum(s["gap_waterfall"]["classes"].get(c_key, {}).get("gross_usd", 0.0) for s in segments),
            "gas_usd": sum(s["gap_waterfall"]["classes"].get(c_key, {}).get("gas_usd", 0.0) for s in segments),
            "net_usd": sum(s["gap_waterfall"]["classes"].get(c_key, {}).get("net_usd", 0.0) for s in segments),
            "net_n": sum(s["gap_waterfall"]["classes"].get(c_key, {}).get("net_n", 0) for s in segments),
        }

    total_comparable_denom = {
        "count": sum(s["gap_waterfall"]["comparable_denominator"]["count"] for s in segments),
        "gross_usd": sum(s["gap_waterfall"]["comparable_denominator"]["gross_usd"] for s in segments),
        "gas_usd": sum(s["gap_waterfall"]["comparable_denominator"]["gas_usd"] for s in segments),
        "net_usd": sum(s["gap_waterfall"]["comparable_denominator"]["net_usd"] for s in segments),
        "net_n": sum(s["gap_waterfall"]["comparable_denominator"]["net_n"] for s in segments),
    }

    # 8. 对手实际 vs 理论 (笔级与簇级累加)
    total_incumbent_avt = {
        "matched": sum(s["incumbent_actual_vs_theoretical"]["matched"] for s in segments),
        "theoretical_sum": sum(s["incumbent_actual_vs_theoretical"]["theoretical_sum"] for s in segments),
        "actual_n": sum(s["incumbent_actual_vs_theoretical"]["actual_n"] for s in segments),
        "actual_sum": sum(s["incumbent_actual_vs_theoretical"]["actual_sum"] for s in segments),
    }
    total_cluster_avt = {
        "clusters_with_confirmed": sum(s["cluster_actual_vs_theoretical"]["clusters_with_confirmed"] for s in segments),
        "theoretical_sum": sum(s["cluster_actual_vs_theoretical"]["theoretical_sum"] for s in segments),
        "actual_sum": sum(s["cluster_actual_vs_theoretical"]["actual_sum"] for s in segments),
    }

    # 9. 速率 $/h
    hours = total_window_seconds / 3600.0 if total_window_seconds > 0 else 0.0
    clusters_usd_per_hour = total_clusters_value_usd / hours if hours > 0 else 0.0
    cw_net_usd_per_hour = total_cw_net_usd / hours if hours > 0 else 0.0
    intra_block_usd_per_hour = total_intra_value_usd / hours if hours > 0 else 0.0
    comparable_denom_net_usd_per_hour = total_comparable_denom["net_usd"] / hours if hours > 0 else 0.0

    # 10. 去前 5 稳健性说明 (无全局明细时标为段内口径)
    top5_robustness = {
        "method": "segment_level_only",
        "note": "输入 JSON 报告中未提供全量簇/全量交易明细列表，无法计算跨段全局前5；本节数据为段内独立去前 5 之合计，注明'段内口径'，不可视为全局去前5。",
        "clusters_ex_top5_segment_sum": sum_segment_cluster_ex_top5,
        "chainwide_ex_top5_segment_sum": sum_segment_cw_ex_top5,
        "hooked_ex_top5_segment_sum": sum_segment_hooked_ex_top5,
    }

    # 11. 不可相加量清单（明确不相加、不平均）
    non_additive_summary = {
        "declaration": "根据防伪与统计原则，集中度指标（Top1/3/5 share）与分位数（p50/p90 中位数）在不同段之间不可线性相加或简单加权平均；仅在分段表格中列出单段真实值。",
        "per_segment_non_additives": [
            {
                "seg_name": s["seg_name"],
                "clusters_value_p50": s["clusters"]["value_p50"],
                "clusters_value_p90": s["clusters"]["value_p90"],
                "clusters_duration_p50": s["clusters"]["duration_p50"],
                "clusters_duration_p90": s["clusters"]["duration_p90"],
                "chainwide_top1_share": s["chainwide_realized"]["top1_share"],
                "chainwide_top3_share": s["chainwide_realized"]["top3_share"],
                "chainwide_top5_share": s["chainwide_realized"]["top5_share"],
                "incumbent_avt_theor_median": s["incumbent_actual_vs_theoretical"]["theoretical_median"],
                "incumbent_avt_actual_median": s["incumbent_actual_vs_theoretical"]["actual_median"],
                "cluster_avt_theor_median": s["cluster_actual_vs_theoretical"]["theoretical_median"],
                "cluster_avt_actual_median": s["cluster_actual_vs_theoretical"]["actual_median"],
            }
            for s in segments
        ],
    }

    return {
        "n_segments": n_segs,
        "total_window_seconds": total_window_seconds,
        "total_window_hours": hours,
        "total_blocks": total_blocks,
        "rates_per_hour": {
            "clusters_value_usd_per_hour": clusters_usd_per_hour,
            "chainwide_realized_net_usd_per_hour": cw_net_usd_per_hour,
            "intra_block_value_usd_per_hour": intra_block_usd_per_hour,
            "comparable_denominator_net_usd_per_hour": comparable_denom_net_usd_per_hour,
        },
        "clusters_total": {
            "count": total_clusters_count,
            "value_sum_usd": total_clusters_value_usd,
            "segment_ex_top5_sum_usd": sum_segment_cluster_ex_top5,
        },
        "intra_block_total": {
            "post_dedup_clusters": total_intra_clusters,
            "post_dedup_value_usd": total_intra_value_usd,
            "pre_dedup_count": total_intra_pre_count,
            "pre_dedup_peak_sum_usd": total_intra_pre_peak_usd,
        },
        "chainwide_realized_total": {
            "count": total_cw_count,
            "gross_usd": total_cw_gross_usd,
            "gas_usd": total_cw_gas_usd,
            "net_usd": total_cw_net_usd,
            "segment_ex_top5_net_usd": sum_segment_cw_ex_top5,
        },
        "hooked_subset_total": {
            "count": total_hooked_count,
            "gross_usd": total_hooked_gross_usd,
            "gas_usd": total_hooked_gas_usd,
            "net_usd": total_hooked_net_usd,
            "segment_ex_top5_net_usd": sum_segment_hooked_ex_top5,
        },
        "legs_distribution_total": total_legs,
        "gap_waterfall_total": {
            "classes": total_gap_classes,
            "comparable_denominator": total_comparable_denom,
        },
        "incumbent_actual_vs_theoretical_total": total_incumbent_avt,
        "cluster_actual_vs_theoretical_total": total_cluster_avt,
        "top5_robustness": top5_robustness,
        "non_additive_summary": non_additive_summary,
    }


def render_markdown(
    segments: List[Dict[str, Any]],
    totals: Dict[str, Any],
    hourly_series: List[Dict[str, Any]],
) -> str:
    """生成详尽严格的 Markdown 跨段汇总报告。"""
    lines: List[str] = []

    # 标题与总览
    n_segs = totals["n_segments"]
    hrs = totals["total_window_hours"]
    sec = totals["total_window_seconds"]
    blks = totals["total_blocks"]
    rates = totals["rates_per_hour"]

    lines.append(f"# P3 跨段汇总报告（共 {n_segs} 段 / {hrs:.2f} 小时）")
    lines.append("")
    lines.append(f"- **总窗口时长**: {sec:.1f} 秒（约 {hrs:.2f} 小时），覆盖区块数: {blks}")
    lines.append(
        f"- **头条核心速率 ($/h)**: 我方块末簇 ${rates['clusters_value_usd_per_hour']:.2f}/h | "
        f"全链已实现净额 ${rates['chainwide_realized_net_usd_per_hour']:.2f}/h | "
        f"可比分母净额 ${rates['comparable_denominator_net_usd_per_hour']:.2f}/h | "
        f"块内抹平 ${rates['intra_block_value_usd_per_hour']:.2f}/h"
    )
    lines.append("- **口径声明**: 逐段可加量严格求和；不可加量（集中度 Top1/3/5、p50/p90 中位数）严禁相加平均，仅列单段实值；去前 5 因缺少全链明细注明'段内口径'。")
    lines.append("")

    # 1. 段表
    lines.append("## 1. 分段概览表")
    lines.append("")
    lines.append(
        "| 段 | 区间块 | 窗口秒数 | 标记 | 我方块末簇 (个/合/去前5) | 块内抹平 (簇/$) | 全链已实现 (笔/毛/gas/净/去前5) | Hooked 子集 (笔/净) | 腿数分布 2/3/4+ (笔/净$) | 注记 |"
    )
    lines.append(
        "|---|---|---|---|---|---|---|---|---|---|"
    )

    for s in segments:
        seg_n = s["seg_name"]
        blk_r = f"{s['from_block']}..{s['to_block']}"
        w_sec = f"{s['window_seconds']:.1f}"
        fl_str = "<br>".join(s["report_flags"]) if s["report_flags"] else "OK"

        cl = s["clusters"]
        cl_str = f"{cl['n_clusters']} 个<br>${cl['value_sum']:.2f}<br>ex5: ${cl['ex_top5_value_sum']:.2f}"

        ib = s["intra_block"]
        ib_str = f"{ib['clusters']} 簇<br>${ib['value_sum_usd']:.2f}"

        cw = s["chainwide_realized"]
        cw_str = (
            f"{cw['count']} 笔<br>毛: ${cw['gross_usd']:.2f}<br>gas: ${cw['gas_usd']:.2f}<br>"
            f"**净: ${cw['net_usd']:.2f}**<br>ex5: ${cw['ex_top5_net_usd']:.2f}"
        )

        hk = s["hooked_subset"]
        hk_str = f"{hk['count']} 笔<br>${hk['net_usd']:.2f}"

        ld = s["legs_distribution"]
        ld_str = (
            f"2: {ld['2']['count']} (${ld['2']['net_usd']:.1f})<br>"
            f"3: {ld['3']['count']} (${ld['3']['net_usd']:.1f})<br>"
            f"4+: {ld['4+']['count']} (${ld['4+']['net_usd']:.1f})"
        )

        note_str = s["note"] if s["note"] else "-"

        lines.append(
            f"| {seg_n} | {blk_r} | {w_sec} | {fl_str} | {cl_str} | {ib_str} | {cw_str} | {hk_str} | {ld_str} | {note_str} |"
        )

    # 段表合计行
    c_tot = totals["clusters_total"]
    ib_tot = totals["intra_block_total"]
    cw_tot = totals["chainwide_realized_total"]
    hk_tot = totals["hooked_subset_total"]
    ld_tot = totals["legs_distribution_total"]

    tot_cl_str = f"**{c_tot['count']} 个**<br>**${c_tot['value_sum_usd']:.2f}**<br>段内ex5和: ${c_tot['segment_ex_top5_sum_usd']:.2f}"
    tot_ib_str = f"**{ib_tot['post_dedup_clusters']} 簇**<br>**${ib_tot['post_dedup_value_usd']:.2f}**"
    tot_cw_str = (
        f"**{cw_tot['count']} 笔**<br>毛: ${cw_tot['gross_usd']:.2f}<br>gas: ${cw_tot['gas_usd']:.2f}<br>"
        f"**净: ${cw_tot['net_usd']:.2f}**<br>段内ex5和: ${cw_tot['segment_ex_top5_net_usd']:.2f}"
    )
    tot_hk_str = f"**{hk_tot['count']} 笔**<br>**${hk_tot['net_usd']:.2f}**"
    tot_ld_str = (
        f"2: {ld_tot['2']['count']} (${ld_tot['2']['net_usd']:.1f})<br>"
        f"3: {ld_tot['3']['count']} (${ld_tot['3']['net_usd']:.1f})<br>"
        f"4+: {ld_tot['4+']['count']} (${ld_tot['4+']['net_usd']:.1f})"
    )

    lines.append(
        f"| **合计** | {blks} 块 | {sec:.1f} s | - | {tot_cl_str} | {tot_ib_str} | {tot_cw_str} | {tot_hk_str} | {tot_ld_str} | - |"
    )
    lines.append("")

    # 2. 24 小时合计与速率
    lines.append("## 2. 跨段可加量合计与速率 ($/h)")
    lines.append("")
    lines.append(f"总窗口秒数: **{sec:.1f}** 秒（约 **{hrs:.4f}** 小时）。速率计算公式为 `合计 / 总窗口秒数 × 3600`。")
    lines.append("")
    lines.append("| 指标项 | 跨段合计数值 | 换算小时速率 ($/h) | 说明 |")
    lines.append("|---|---|---|---|")
    lines.append(
        f"| 我方块末簇理论净额 | ${c_tot['value_sum_usd']:.2f} ({c_tot['count']} 簇) | **${rates['clusters_value_usd_per_hour']:.2f}/h** | 块末仍开、取簇内最大，未外推 |"
    )
    lines.append(
        f"| 全链已实现净额 (对手) | ${cw_tot['net_usd']:.2f} ({cw_tot['count']} 笔) | **${rates['chainwide_realized_net_usd_per_hour']:.2f}/h** | 回执确认的全链环路净收益 |"
    )
    lines.append(
        f"| 块内抹平价值 | ${ib_tot['post_dedup_value_usd']:.2f} ({ib_tot['post_dedup_clusters']} 簇) | **${rates['intra_block_value_usd_per_hour']:.2f}/h** | 块内被抹平记录（不计入可捕获） |"
    )
    lines.append(
        f"| 可比分母净额 (2腿·非hook·池全在watchlist) | ${totals['gap_waterfall_total']['comparable_denominator']['net_usd']:.2f} ({totals['gap_waterfall_total']['comparable_denominator']['count']} 笔) | **${rates['comparable_denominator_net_usd_per_hour']:.2f}/h** | 对手类 4+5+6 净额 |"
    )
    lines.append(
        f"| Hooked V4 套利净额 (对手) | ${hk_tot['net_usd']:.2f} ({hk_tot['count']} 笔) | ${(hk_tot['net_usd'] / hrs if hrs > 0 else 0.0):.2f}/h | 触及 Hooked V4 的全链套利 |"
    )
    lines.append("")

    # 不可相加量声明
    lines.append("### 不可相加量声明与各段明细")
    lines.append("> [!IMPORTANT]")
    lines.append("> **防伪纪律**: 集中度（Top1/3/5 share）与分位数（p50/p90 中位数）在数理上非线性，严禁逐段相加或平均。下表仅忠实呈现各段原始值。")
    lines.append("")
    lines.append("| 段 | 簇价值 p50 ($) | 簇价值 p90 ($) | 持续块 p50 | 持续块 p90 | 全链 Top1 占比 | 全链 Top3 占比 | 全链 Top5 占比 | 对手实际中位数 ($) | 我方理论中位数 ($) |")
    lines.append("|---|---|---|---|---|---|---|---|---|---|")
    for na in totals["non_additive_summary"]["per_segment_non_additives"]:
        v_p50 = f"{na['clusters_value_p50']:.4f}" if na['clusters_value_p50'] is not None else "-"
        v_p90 = f"{na['clusters_value_p90']:.4f}" if na['clusters_value_p90'] is not None else "-"
        d_p50 = f"{na['clusters_duration_p50']}" if na['clusters_duration_p50'] is not None else "-"
        d_p90 = f"{na['clusters_duration_p90']}" if na['clusters_duration_p90'] is not None else "-"
        t1 = f"{na['chainwide_top1_share'] * 100:.1f}%" if na['chainwide_top1_share'] is not None else "-"
        t3 = f"{na['chainwide_top3_share'] * 100:.1f}%" if na['chainwide_top3_share'] is not None else "-"
        t5 = f"{na['chainwide_top5_share'] * 100:.1f}%" if na['chainwide_top5_share'] is not None else "-"
        act_m = f"{na['incumbent_avt_actual_median']:.4f}" if na['incumbent_avt_actual_median'] is not None else "-"
        th_m = f"{na['incumbent_avt_theor_median']:.4f}" if na['incumbent_avt_theor_median'] is not None else "-"
        lines.append(
            f"| {na['seg_name']} | {v_p50} | {v_p90} | {d_p50} | {d_p90} | {t1} | {t3} | {t5} | {act_m} | {th_m} |"
        )
    lines.append("")

    # 3. 小时序列
    lines.append("## 3. 逐小时时间序列")
    lines.append("")
    lines.append("拼接各段小时序列（按时间桶），缺失桶自动补 0 并明确标注。")
    lines.append("")
    lines.append("| 全局序号 | 所属段 | 段内桶 | 我方簇个数 | 我方簇价值 ($) | 块内抹平 ($) | 全链已实现笔数 | 全链已实现净额 ($) | 状态标注 |")
    lines.append("|---|---|---|---|---|---|---|---|---|")
    for row in hourly_series:
        status = row["note"] if row["note"] else "正常"
        if row["missing"]:
            status = "**[缺失补0]**"
        elif row["partial"]:
            status = f"*不足1小时 ({row['seconds']}s)*"
        lines.append(
            f"| Hour {row['global_hour']} | {row['seg_name']} | {row['bucket']} | "
            f"{row['our_clusters']} | ${row['our_value_usd']:.2f} | ${row['intra_block_value_usd']:.2f} | "
            f"{row['chainwide_count']} | ${row['chainwide_net_usd']:.2f} | {status} |"
        )
    lines.append("")

    # 4. 去掉前 5
    lines.append("## 4. 去掉前 5 稳健性分析")
    lines.append("")
    lines.append("> [!NOTE]")
    lines.append(f"> **口径说明**: {totals['top5_robustness']['note']}")
    lines.append("")
    lines.append("| 段 | 原始簇总额 ($) | 段内去前 5 簇 ($) | 簇去前 5 留存比 | 全链原始净额 ($) | 全链段内去前 5 笔 ($) | 全链去前 5 留存比 |")
    lines.append("|---|---|---|---|---|---|---|")
    for s in segments:
        seg_n = s["seg_name"]
        cl_tot = s["clusters"]["value_sum"]
        cl_ex5 = s["clusters"]["ex_top5_value_sum"]
        cl_ratio = (cl_ex5 / cl_tot * 100.0) if cl_tot > 0 else 0.0

        cw_tot_s = s["chainwide_realized"]["net_usd"]
        cw_ex5_s = s["chainwide_realized"]["ex_top5_net_usd"]
        cw_ratio = (cw_ex5_s / cw_tot_s * 100.0) if cw_tot_s > 0 else 0.0

        lines.append(
            f"| {seg_n} | ${cl_tot:.2f} | ${cl_ex5:.2f} | {cl_ratio:.1f}% | ${cw_tot_s:.2f} | ${cw_ex5_s:.2f} | {cw_ratio:.1f}% |"
        )
    lines.append(
        f"| **段内口径小计和** | **${c_tot['value_sum_usd']:.2f}** | **${totals['top5_robustness']['clusters_ex_top5_segment_sum']:.2f}** | "
        f"{(totals['top5_robustness']['clusters_ex_top5_segment_sum'] / c_tot['value_sum_usd'] * 100 if c_tot['value_sum_usd'] > 0 else 0):.1f}% | "
        f"**${cw_tot['net_usd']:.2f}** | **${totals['top5_robustness']['chainwide_ex_top5_segment_sum']:.2f}** | "
        f"{(totals['top5_robustness']['chainwide_ex_top5_segment_sum'] / cw_tot['net_usd'] * 100 if cw_tot['net_usd'] > 0 else 0):.1f}% |"
    )
    lines.append("")

    # 5. 差距瀑布与可比分母
    lines.append("## 5. 差距瀑布与可比分母")
    lines.append("")
    lines.append("各段全链套利分类基于严格互斥规则（按优先级命中第一个），类别互斥故支持跨段直接求和。")
    lines.append("")
    lines.append("| 类别 (优先级顺序) | 各段笔数分布 | 跨段总笔数 | 跨段总毛利 ($) | 跨段总 Gas ($) | 跨段总净额 ($) | 占对手总净额比 |")
    lines.append("|---|---|---|---|---|---|---|")

    gw_tot = totals["gap_waterfall_total"]
    for c_key, c_info in gw_tot["classes"].items():
        c_label = c_info["label"]
        seg_dist = " / ".join(str(s["gap_waterfall"]["classes"].get(c_key, {}).get("count", 0)) for s in segments)
        c_net = c_info["net_usd"]
        share = (c_net / cw_tot["net_usd"] * 100) if cw_tot["net_usd"] > 0 else 0.0
        lines.append(
            f"| {c_label} | {seg_dist} | {c_info['count']} | ${c_info['gross_usd']:.2f} | ${c_info['gas_usd']:.2f} | **${c_net:.2f}** | {share:.1f}% |"
        )

    # 差距瀑布合计
    lines.append(
        f"| **对手确认合计** | - | **{cw_tot['count']}** | **${cw_tot['gross_usd']:.2f}** | **${cw_tot['gas_usd']:.2f}** | **${cw_tot['net_usd']:.2f}** | 100.0% |"
    )
    lines.append("")

    # 可比分母单独展示
    comp = gw_tot["comparable_denominator"]
    comp_share = (comp["net_usd"] / cw_tot["net_usd"] * 100) if cw_tot["net_usd"] > 0 else 0.0
    lines.append(
        f"- **可比分母 (类4+5+6: 2腿·非hook·watchlist池)**: 跨段合计 **{comp['count']} 笔** / "
        f"毛利 **${comp['gross_usd']:.2f}** / Gas **${comp['gas_usd']:.2f}** / **净额 ${comp['net_usd']:.2f}** "
        f"（占全链对手净额 **{comp_share:.1f}%**，折合 **${rates['comparable_denominator_net_usd_per_hour']:.2f}/h**）"
    )
    lines.append("")

    # 6. 对手实际 vs 理论
    lines.append("## 6. 对手实际 vs 我方理论 (回执 CONFIRMED)")
    lines.append("")
    lines.append("### 6.1 笔级对齐 (Incumbent Actual vs Theoretical)")
    lines.append("")
    lines.append("| 段 | 匹配笔数 | 我方理论峰值和 ($) | 理论中位数 ($) | 对手实际笔数 | 对手实际毛利和 ($) | 实际中位数 ($) | 实际/理论比 |")
    lines.append("|---|---|---|---|---|---|---|---|")
    for s in segments:
        seg_n = s["seg_name"]
        ia = s["incumbent_actual_vs_theoretical"]
        th_sum = ia["theoretical_sum"]
        ac_sum = ia["actual_sum"]
        ratio = (ac_sum / th_sum * 100) if th_sum > 0 else 0.0
        th_med = f"${ia['theoretical_median']:.4f}" if ia["theoretical_median"] is not None else "-"
        ac_med = f"${ia['actual_median']:.4f}" if ia["actual_median"] is not None else "-"
        lines.append(
            f"| {seg_n} | {ia['matched']} | ${th_sum:.2f} | {th_med} | {ia['actual_n']} | ${ac_sum:.2f} | {ac_med} | {ratio:.1f}% |"
        )
    tot_ia = totals["incumbent_actual_vs_theoretical_total"]
    tot_ia_ratio = (tot_ia["actual_sum"] / tot_ia["theoretical_sum"] * 100) if tot_ia["theoretical_sum"] > 0 else 0.0
    lines.append(
        f"| **合计** | **{tot_ia['matched']}** | **${tot_ia['theoretical_sum']:.2f}** | - | **{tot_ia['actual_n']}** | **${tot_ia['actual_sum']:.2f}** | - | **{tot_ia_ratio:.1f}%** |"
    )
    lines.append("")

    lines.append("### 6.2 簇级对齐 (Cluster Actual vs Theoretical)")
    lines.append("")
    lines.append("| 段 | 有确认对手簇数 | 簇理论价值和 ($) | 理论中位数 ($) | 对手实际毛利和 ($) | 实际中位数 ($) | 实际/理论比 |")
    lines.append("|---|---|---|---|---|---|---|")
    for s in segments:
        seg_n = s["seg_name"]
        ca = s["cluster_actual_vs_theoretical"]
        th_sum = ca["theoretical_sum"]
        ac_sum = ca["actual_sum"]
        ratio = (ac_sum / th_sum * 100) if th_sum > 0 else 0.0
        th_med = f"${ca['theoretical_median']:.4f}" if ca["theoretical_median"] is not None else "-"
        ac_med = f"${ca['actual_median']:.4f}" if ca["actual_median"] is not None else "-"
        lines.append(
            f"| {seg_n} | {ca['clusters_with_confirmed']} | ${th_sum:.2f} | {th_med} | ${ac_sum:.2f} | {ac_med} | {ratio:.1f}% |"
        )
    tot_ca = totals["cluster_actual_vs_theoretical_total"]
    tot_ca_ratio = (tot_ca["actual_sum"] / tot_ca["theoretical_sum"] * 100) if tot_ca["theoretical_sum"] > 0 else 0.0
    lines.append(
        f"| **合计** | **{tot_ca['clusters_with_confirmed']}** | **${tot_ca['theoretical_sum']:.2f}** | - | **${tot_ca['actual_sum']:.2f}** | - | **{tot_ca_ratio:.1f}%** |"
    )
    lines.append("")

    # 7. 段级注记汇总
    lines.append("## 7. 段级注记汇总")
    lines.append("")
    has_notes = False
    for s in segments:
        if s["note"]:
            has_notes = True
            lines.append(f"- **{s['seg_name']}**: {s['note']}")
    if not has_notes:
        lines.append("- （无额外段级注记）")
    lines.append("")

    return "\n".join(lines)


def main(argv: Optional[List[str]] = None) -> int:
    args = parse_args(argv)

    # 展开 segs 参数（支持列表或逗号分隔）
    seg_dirs: List[str] = []
    for item in args.segs:
        for p in item.split(","):
            cleaned = p.strip()
            if cleaned:
                seg_dirs.append(cleaned)

    if not seg_dirs:
        sys.stderr.write("错误: --segs 未指定任何段目录\n")
        return 1

    notes = parse_notes_arg(args.notes)

    # 依次加载各段
    segments_data: List[Dict[str, Any]] = []
    for s_dir in seg_dirs:
        try:
            final_data, cw2_data = load_single_segment(s_dir)
        except Exception as e:
            sys.stderr.write(f"段加载失败 ({s_dir}): {e}\n")
            return 2

        note = find_seg_note(notes, s_dir)
        seg_metrics = extract_segment_metrics(s_dir, final_data, cw2_data, note=note)
        segments_data.append(seg_metrics)

    # 计算汇总与拼接小时序列
    try:
        totals = aggregate_metrics(segments_data)
        hourly_series = stitch_hourly_series(segments_data)
    except Exception as e:
        sys.stderr.write(f"汇总计算失败: {e}\n")
        return 3

    # 构建汇总输出数据字典
    result_dict: Dict[str, Any] = {
        "metadata": {
            "n_segments": len(segments_data),
            "segments": [s["seg_name"] for s in segments_data],
        },
        "totals": totals,
        "segments": segments_data,
        "hourly_series": hourly_series,
    }

    # 写入 JSON
    if args.out_json:
        out_dir = os.path.dirname(os.path.abspath(args.out_json))
        os.makedirs(out_dir, exist_ok=True)
        with open(args.out_json, "w", encoding="utf-8") as f:
            json.dump(result_dict, f, indent=2, ensure_ascii=False)
        print(f"已输出 JSON 报告至: {args.out_json}")

    # 渲染并写入 Markdown
    md_content = render_markdown(segments_data, totals, hourly_series)
    if args.out_md:
        out_dir = os.path.dirname(os.path.abspath(args.out_md))
        os.makedirs(out_dir, exist_ok=True)
        with open(args.out_md, "w", encoding="utf-8") as f:
            f.write(md_content)
        print(f"已输出 Markdown 报告至: {args.out_md}")

    # 如果两者都没指定，打印 Markdown 到标准输出
    if not args.out_json and not args.out_md:
        print(md_content)

    return 0


if __name__ == "__main__":
    sys.exit(main())
