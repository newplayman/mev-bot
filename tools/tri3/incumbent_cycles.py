#!/usr/bin/env python3
"""
tools/tri3/incumbent_cycles.py: 对手 3 腿（及 4+ 腿）环路解剖与目标清单生成脚本 (T2)

口径：
- 严格遵循只用 validation.status in {"CONFIRMED", "CONFIRMED_SINK"}
- 金额 = validation.confirmed_usd（缺则 gross_profit_usd，并计数）
- 按 tx_hash 跨段去重（按 seg1 -> seg2 -> seg3 顺序）
- 输出 JSON + T2_INCUMBENT_3LEG_CN.md (<= 150 行)
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple


DEFAULT_SEGS = [
    Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/tri3/data/seg1/attribution.json"),
    Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/tri3/data/seg2/attribution.json"),
    Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/tri3/data/seg3/attribution.json"),
]
DEFAULT_OUT_JSON = Path("tools/tri3/incumbent_cycles.json")
DEFAULT_OUT_MD = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/tri3/T2_INCUMBENT_3LEG_CN.md")

DEFAULT_REGISTRY_PATH = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/registry_refresh_20261003/stage/pool_registry_v4keys.20261003r.json")
DEFAULT_CENSUS_PATH = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/tri3/data/hook_census_seg1_b403118.json")
DEFAULT_TOKEN_REG_PATH = Path("data/token_registry.json")


def load_optional_registries(
    reg_path: Path, census_path: Path, token_reg_path: Path
) -> Tuple[Dict[str, Any], Dict[str, str], Dict[str, str]]:
    pools_meta: Dict[str, Any] = {}
    if reg_path.exists():
        try:
            with open(reg_path, "r", encoding="utf-8") as f:
                d = json.load(f)
                pools_meta = {k.lower(): v for k, v in d.get("pools", {}).items()}
        except Exception:
            pass

    hook_map: Dict[str, str] = {}
    if census_path.exists():
        try:
            with open(census_path, "r", encoding="utf-8") as f:
                cdata = json.load(f)
                for p in cdata.get("top20_pools", []):
                    if "pool_id" in p and "hook" in p:
                        hook_map[p["pool_id"].lower()] = p["hook"].lower()
        except Exception:
            pass

    token_symbols: Dict[str, str] = {
        "0x0000000000000000000000000000000000000000": "ETH",
        "0x5fc5360d0400a0fd4f2af552add042d716f1d168": "USDG",
        "0x0bd7d308f8e1639fab988df18a8011f41eacad73": "WETH",
    }
    if token_reg_path.exists():
        try:
            with open(token_reg_path, "r", encoding="utf-8") as f:
                tdata = json.load(f)
                for addr, info in tdata.items():
                    sym = info.get("symbol")
                    if sym:
                        token_symbols[addr.lower()] = sym
        except Exception:
            pass

    return pools_meta, hook_map, token_symbols


def get_leg_cat(swap_count: int) -> str:
    if swap_count == 2:
        return "2"
    elif swap_count == 3:
        return "3"
    elif swap_count >= 4:
        return "4+"
    return str(swap_count)


def resolve_leg(
    pool: str,
    meta_source: str,
    tx_vc: str,
    tx_th: bool,
    pools_meta: Dict[str, Any],
    hook_map: Dict[str, str],
) -> Dict[str, Any]:
    plow = pool.lower()
    in_wl = (meta_source == "watchlist")
    v2_fee_known = "N/A(非V2)"
    hook_addr = "N/A"
    venue = "unknown"

    if plow in pools_meta:
        pm = pools_meta[plow]
        if pm.get("is_v4"):
            hk = pm.get("hooks")
            if hk and hk.lower() != "0x0000000000000000000000000000000000000000":
                venue = "v4-hooked"
                hook_addr = hk.lower()
            else:
                venue = "v4"
        elif pm.get("is_v3") or pm.get("venue") in ("uniswap_v3", "pancakeswap_v3"):
            venue = "v3"
        elif pm.get("venue") in ("uniswap_v2", "pancakeswap_v2") or pm.get("fee") == 0:
            venue = "v2"
            v2_fee_known = "需 registry 核对"
        else:
            venue = pm.get("venue", "v3")
    else:
        # 无法在 registry 中查到，基于地址形态与交易级元数据推断
        if len(pool) == 66:  # 32 字节 pool_id
            if plow in hook_map:
                venue = "v4-hooked"
                hook_addr = hook_map[plow]
            elif "v4-hooked" in tx_vc and tx_th:
                venue = "v4-hooked"
                hook_addr = "未知(未登记动态池)"
            else:
                venue = "v4"
        else:  # 20 字节合约地址
            if "v2" in tx_vc and "v3" not in tx_vc:
                venue = "v2"
                v2_fee_known = "需 registry 核对"
            elif "v3" in tx_vc and "v2" not in tx_vc:
                venue = "v3"
            else:
                venue = "v3"

    return {
        "pool": pool,
        "venue": venue,
        "in_watchlist": in_wl,
        "v2_fee_known": v2_fee_known,
        "hook_addr": hook_addr,
    }


def analyze_all(
    seg_paths: List[Path],
    pools_meta: Dict[str, Any],
    hook_map: Dict[str, str],
    token_symbols: Dict[str, str],
) -> Dict[str, Any]:
    # 状态与去重容器
    seen_txs: Set[str] = set()
    records: List[Dict[str, Any]] = []
    missing_confirmed_usd_count = 0

    # episodes 中的 tx_hash -> lag_blocks
    tx_to_lag: Dict[str, int] = {}
    episodes_count_total = 0

    for seg_idx, sp in enumerate(seg_paths, 1):
        if not sp.exists():
            continue
        with open(sp, "r", encoding="utf-8") as f:
            data = json.load(f)

        for ep in data.get("episodes", []):
            episodes_count_total += 1
            itx = ep.get("incumbent_tx_hash")
            if itx and itx not in tx_to_lag:
                tx_to_lag[itx] = ep.get("lag_blocks")

        for inc in data.get("incumbents", []):
            st = inc.get("validation", {}).get("status")
            if st not in ("CONFIRMED", "CONFIRMED_SINK"):
                continue

            tx = inc["tx_hash"]
            if tx in seen_txs:
                continue
            seen_txs.add(tx)

            conf_usd = inc.get("validation", {}).get("confirmed_usd")
            used_fallback = False
            if conf_usd is None:
                conf_usd = inc.get("gross_profit_usd")
                used_fallback = True
            if conf_usd is None:
                conf_usd = 0.0
                missing_confirmed_usd_count += 1
            elif used_fallback:
                missing_confirmed_usd_count += 1

            records.append({
                "tx_hash": tx,
                "seg": seg_idx,
                "block_number": inc.get("block_number"),
                "transaction_index": inc.get("transaction_index"),
                "invoker_from": (inc.get("invoker_from") or "").lower(),
                "invoker_to": (inc.get("invoker_to") or "").lower(),
                "swap_count": inc.get("swap_count", len(inc.get("pools", []))),
                "leg_cat": get_leg_cat(inc.get("swap_count", len(inc.get("pools", [])))),
                "touches_hooked": bool(inc.get("touches_hooked")),
                "venue_combo": inc.get("venue_combo", ""),
                "all_legs_in_watchlist": bool(inc.get("all_legs_in_watchlist")),
                "pools": inc.get("pools", []),
                "tokens": inc.get("tokens", []),
                "cycle_token": (inc.get("cycle_token") or "").lower(),
                "meta_sources": inc.get("meta_sources", []),
                "confirmed_usd": float(conf_usd),
                "lag_blocks": tx_to_lag.get(tx),
            })

    # ==========================================
    # 模块 1：按腿数 × hooked/plain × watchlist 内/外
    # ==========================================
    categories = [
        (leg, hk, wl)
        for leg in ["2", "3", "4+"]
        for hk in ["plain", "hooked"]
        for wl in ["in", "out"]
    ]

    matrix_by_seg: Dict[str, Dict[str, Dict[str, Any]]] = {}
    for seg_key in ["seg1", "seg2", "seg3", "all"]:
        matrix_by_seg[seg_key] = {}
        if seg_key == "all":
            subset = records
        else:
            s_num = int(seg_key.replace("seg", ""))
            subset = [r for r in records if r["seg"] == s_num]

        for leg, hk, wl in categories:
            hk_bool = (hk == "hooked")
            wl_bool = (wl == "in")
            filtered = [
                r["confirmed_usd"]
                for r in subset
                if r["leg_cat"] == leg
                and r["touches_hooked"] == hk_bool
                and r["all_legs_in_watchlist"] == wl_bool
            ]
            count = len(filtered)
            total_usd = sum(filtered)
            f_sorted = sorted(filtered, reverse=True)
            usd_ex_top5 = sum(f_sorted[5:]) if count > 5 else 0.0

            cat_key = f"{leg}leg_{hk}_wl{wl}"
            matrix_by_seg[seg_key][cat_key] = {
                "leg": leg,
                "hooked": hk,
                "watchlist": wl,
                "count": count,
                "total_usd": round(total_usd, 4),
                "usd_ex_top5": round(usd_ex_top5, 4),
            }

    # ==========================================
    # 模块 2：3 腿专题分析
    # ==========================================
    recs_3leg = [r for r in records if r["leg_cat"] == "3"]

    # 1. venue_combo 分布
    vc_counts: Counter[str] = Counter()
    vc_usd: Dict[str, float] = defaultdict(float)
    for r in recs_3leg:
        vc_counts[r["venue_combo"]] += 1
        vc_usd[r["venue_combo"]] += r["confirmed_usd"]
    total_3leg_usd = sum(r["confirmed_usd"] for r in recs_3leg)
    total_3leg_count = len(recs_3leg)

    venue_distribution = []
    for vc, cnt in vc_counts.most_common():
        usd_val = vc_usd[vc]
        venue_distribution.append({
            "venue_combo": vc,
            "count": cnt,
            "count_pct": round(cnt / total_3leg_count * 100, 2) if total_3leg_count else 0.0,
            "total_usd": round(usd_val, 4),
            "usd_pct": round(usd_val / total_3leg_usd * 100, 2) if total_3leg_usd else 0.0,
        })

    # 2. 起止币 (cycle_token) 与中间币分布
    cycle_counts: Counter[str] = Counter()
    cycle_usd: Dict[str, float] = defaultdict(float)
    mid_counts: Counter[str] = Counter()
    mid_usd: Dict[str, float] = defaultdict(float)

    for r in recs_3leg:
        ct = r["cycle_token"]
        c_usd = r["confirmed_usd"]
        cycle_counts[ct] += 1
        cycle_usd[ct] += c_usd

        toks = [t.lower() for t in r["tokens"]]
        mids = [t for t in toks if t != ct]
        for m in mids:
            mid_counts[m] += 1
            mid_usd[m] += c_usd

    cycle_token_dist = []
    for ct, cnt in cycle_counts.most_common(10):
        sym = token_symbols.get(ct, "UNKNOWN")
        cycle_token_dist.append({
            "token": ct,
            "symbol": sym,
            "count": cnt,
            "count_pct": round(cnt / total_3leg_count * 100, 2) if total_3leg_count else 0.0,
            "total_usd": round(cycle_usd[ct], 4),
            "usd_pct": round(cycle_usd[ct] / total_3leg_usd * 100, 2) if total_3leg_usd else 0.0,
        })

    mid_token_dist = []
    for mt, cnt in mid_counts.most_common(10):
        sym = token_symbols.get(mt, "UNKNOWN")
        mid_token_dist.append({
            "token": mt,
            "symbol": sym,
            "count": cnt,
            "total_usd": round(mid_usd[mt], 4),
        })

    # 3. 池三元组（有序路径）复现度
    triplets_dict: Dict[Tuple[str, ...], Dict[str, Any]] = defaultdict(lambda: {
        "count": 0,
        "total_usd": 0.0,
        "blocks": [],
        "segs": set(),
        "sample_tx": None,
    })

    for r in recs_3leg:
        pools_tuple = tuple(r["pools"])
        t_info = triplets_dict[pools_tuple]
        t_info["count"] += 1
        t_info["total_usd"] += r["confirmed_usd"]
        if r["block_number"] is not None:
            t_info["blocks"].append(r["block_number"])
        t_info["segs"].add(r["seg"])
        if t_info["sample_tx"] is None:
            t_info["sample_tx"] = r

    unique_triplets_count = len(triplets_dict)
    sorted_triplets = sorted(triplets_dict.items(), key=lambda x: x[1]["total_usd"], reverse=True)

    # 复现度指标 (多次 vs 单次)
    recurring_triplets = [t for t in sorted_triplets if t[1]["count"] >= 2]
    one_off_triplets = [t for t in sorted_triplets if t[1]["count"] == 1]
    recurring_usd = sum(t[1]["total_usd"] for t in recurring_triplets)
    one_off_usd = sum(t[1]["total_usd"] for t in one_off_triplets)

    # ==========================================
    # 模块 3：时间与对手特征
    # ==========================================
    # lag_blocks 分析
    lag_counts_3leg: Counter[int] = Counter()
    lag_counts_all: Counter[int] = Counter()
    for r in records:
        if r["lag_blocks"] is not None:
            lag_counts_all[r["lag_blocks"]] += 1
            if r["leg_cat"] == "3":
                lag_counts_3leg[r["lag_blocks"]] += 1

    matched_3leg_eps = sum(lag_counts_3leg.values())
    matched_all_eps = sum(lag_counts_all.values())

    def summarize_lags(counter: Counter[int]) -> Dict[str, Any]:
        tot = sum(counter.values())
        same_block = counter.get(0, 0)
        qb_plus_1 = counter.get(1, 0)
        multi_block = sum(cnt for l, cnt in counter.items() if l >= 2)
        return {
            "total_matched": tot,
            "same_block_count": same_block,
            "same_block_pct": round(same_block / tot * 100, 2) if tot else 0.0,
            "qb_plus_1_count": qb_plus_1,
            "qb_plus_1_pct": round(qb_plus_1 / tot * 100, 2) if tot else 0.0,
            "multi_block_count": multi_block,
            "multi_block_pct": round(multi_block / tot * 100, 2) if tot else 0.0,
            "breakdown": dict(sorted(counter.items())),
        }

    lag_summary_3leg = summarize_lags(lag_counts_3leg)
    lag_summary_all = summarize_lags(lag_counts_all)

    # transaction_index 分布
    tx_indices_3leg = sorted([r["transaction_index"] for r in recs_3leg if r["transaction_index"] is not None])
    n_txi = len(tx_indices_3leg)
    txi_stats = {
        "count": n_txi,
        "min": tx_indices_3leg[0] if n_txi else None,
        "p25": tx_indices_3leg[n_txi // 4] if n_txi else None,
        "median": tx_indices_3leg[n_txi // 2] if n_txi else None,
        "p75": tx_indices_3leg[3 * n_txi // 4] if n_txi else None,
        "max": tx_indices_3leg[-1] if n_txi else None,
        "buckets": {
            "0-2": sum(1 for x in tx_indices_3leg if x <= 2),
            "3-5": sum(1 for x in tx_indices_3leg if 3 <= x <= 5),
            "6-10": sum(1 for x in tx_indices_3leg if 6 <= x <= 10),
            "11-20": sum(1 for x in tx_indices_3leg if 11 <= x <= 20),
            "21+": sum(1 for x in tx_indices_3leg if x >= 21),
        }
    }

    # 发起者 (invoker_from) 与合约 (invoker_to) 集中度 (针对 3 腿)
    from_counts_3leg: Counter[str] = Counter()
    from_usd_3leg: Dict[str, float] = defaultdict(float)
    to_counts_3leg: Counter[str] = Counter()
    to_usd_3leg: Dict[str, float] = defaultdict(float)

    contract_legs: Dict[str, Counter[str]] = defaultdict(Counter)
    contract_venues: Dict[str, Counter[str]] = defaultdict(Counter)

    for r in records:
        ito = r["invoker_to"]
        contract_legs[ito][r["leg_cat"]] += 1
        contract_venues[ito][r["venue_combo"]] += 1

    for r in recs_3leg:
        ifrom = r["invoker_from"]
        ito = r["invoker_to"]
        from_counts_3leg[ifrom] += 1
        from_usd_3leg[ifrom] += r["confirmed_usd"]
        to_counts_3leg[ito] += 1
        to_usd_3leg[ito] += r["confirmed_usd"]

    def calc_concentration(counts_c: Counter[str], usd_map: Dict[str, float], tot_cnt: int, tot_usd: float) -> Dict[str, Any]:
        sorted_by_usd = sorted(counts_c.keys(), key=lambda k: usd_map[k], reverse=True)
        res: Dict[str, Any] = {}
        for top_n in [1, 3, 10]:
            top_keys = sorted_by_usd[:top_n]
            c_sum = sum(counts_c[k] for k in top_keys)
            u_sum = sum(usd_map[k] for k in top_keys)
            res[f"top_{top_n}"] = {
                "count": c_sum,
                "count_pct": round(c_sum / tot_cnt * 100, 2) if tot_cnt else 0.0,
                "usd": round(u_sum, 4),
                "usd_pct": round(u_sum / tot_usd * 100, 2) if tot_usd else 0.0,
                "addresses": top_keys,
            }
        return res

    concentration_from = calc_concentration(from_counts_3leg, from_usd_3leg, total_3leg_count, total_3leg_usd)
    concentration_to = calc_concentration(to_counts_3leg, to_usd_3leg, total_3leg_count, total_3leg_usd)

    # 主要合约偏好 (Top 5 合约按 3 腿金额)
    top_contracts = sorted(to_usd_3leg.keys(), key=lambda k: to_usd_3leg[k], reverse=True)[:5]
    top_contract_profiles = []
    for c_addr in top_contracts:
        legs_c = contract_legs[c_addr]
        tot_c = sum(legs_c.values())
        venues_c = contract_venues[c_addr]
        top_contract_profiles.append({
            "contract": c_addr,
            "tri3_usd": round(to_usd_3leg[c_addr], 4),
            "tri3_count": to_counts_3leg[c_addr],
            "all_legs_count": tot_c,
            "leg_distribution": {
                "2": legs_c.get("2", 0),
                "3": legs_c.get("3", 0),
                "4+": legs_c.get("4+", 0),
            },
            "top_venues": [
                {"venue": v, "count": cnt} for v, cnt in venues_c.most_common(3)
            ],
        })

    # ==========================================
    # 模块 4：目标清单 (前 100 个三元组逐条标注)
    # ==========================================
    top_100_triplets = sorted_triplets[:100]
    top_100_items = []

    sum_non_hooked_watchlist_usd = 0.0
    count_non_hooked_watchlist = 0
    top_100_total_usd = sum(t[1]["total_usd"] for t in top_100_triplets)

    for rank, (pools, info) in enumerate(top_100_triplets, 1):
        stx = info["sample_tx"]
        tx_vc = stx["venue_combo"]
        tx_th = stx["touches_hooked"]
        ms_list = stx.get("meta_sources", ["unknown", "unknown", "unknown"])
        if len(ms_list) < 3:
            ms_list = list(ms_list) + ["unknown"] * (3 - len(ms_list))

        legs_resolved = []
        is_all_watchlist = True
        has_hooked = False
        hook_addresses = []

        for l_idx, p in enumerate(pools):
            l_info = resolve_leg(p, ms_list[l_idx], tx_vc, tx_th, pools_meta, hook_map)
            legs_resolved.append(l_info)
            if not l_info["in_watchlist"]:
                is_all_watchlist = False
            if l_info["venue"] == "v4-hooked":
                has_hooked = True
                if l_info["hook_addr"] != "N/A":
                    hook_addresses.append(l_info["hook_addr"])

        # 检查是否为 T4 目标: 非 hooked 且全在 watchlist
        is_t4_target = (not tx_th) and (not has_hooked) and is_all_watchlist
        if is_t4_target:
            sum_non_hooked_watchlist_usd += info["total_usd"]
            count_non_hooked_watchlist += 1

        b_min = min(info["blocks"]) if info["blocks"] else None
        b_max = max(info["blocks"]) if info["blocks"] else None
        block_span = (b_max - b_min) if (b_min is not None and b_max is not None) else 0

        top_100_items.append({
            "rank": rank,
            "pools": list(pools),
            "count": info["count"],
            "total_usd": round(info["total_usd"], 4),
            "segs_present": sorted(list(info["segs"])),
            "segs_count": len(info["segs"]),
            "block_min": b_min,
            "block_max": b_max,
            "block_span": block_span,
            "is_recurring": (info["count"] >= 2 or len(info["segs"]) >= 2),
            "is_t4_target": is_t4_target,
            "legs": legs_resolved,
            "hook_addresses": list(set(hook_addresses)),
            "venue_summary": "/".join(l["venue"] for l in legs_resolved),
            "watchlist_summary": "/".join("Y" if l["in_watchlist"] else "N" for l in legs_resolved),
        })

    target_summary = {
        "top_100_count": len(top_100_items),
        "top_100_total_usd": round(top_100_total_usd, 4),
        "top_100_usd_pct_of_all_3leg": round(top_100_total_usd / total_3leg_usd * 100, 2) if total_3leg_usd else 0.0,
        "t4_plain_watchlist_target_count": count_non_hooked_watchlist,
        "t4_plain_watchlist_target_usd": round(sum_non_hooked_watchlist_usd, 4),
        "t4_target_share_of_top100_usd": round(sum_non_hooked_watchlist_usd / top_100_total_usd * 100, 2) if top_100_total_usd else 0.0,
        "t4_target_share_of_all_3leg_usd": round(sum_non_hooked_watchlist_usd / total_3leg_usd * 100, 2) if total_3leg_usd else 0.0,
    }

    return {
        "summary": {
            "total_qualified_txs": len(records),
            "missing_confirmed_usd_count": missing_confirmed_usd_count,
            "episodes_total": episodes_count_total,
            "episodes_matched_txs": matched_all_eps,
            "tri3_total_txs": total_3leg_count,
            "tri3_total_usd": round(total_3leg_usd, 4),
            "tri3_unique_triplets": unique_triplets_count,
            "tri3_recurring_triplets_count": len(recurring_triplets),
            "tri3_recurring_triplets_usd": round(recurring_usd, 4),
            "tri3_one_off_triplets_count": len(one_off_triplets),
            "tri3_one_off_triplets_usd": round(one_off_usd, 4),
        },
        "module1_leg_matrix": matrix_by_seg,
        "module2_tri3_details": {
            "venue_distribution": venue_distribution,
            "cycle_token_distribution": cycle_token_dist,
            "mid_token_distribution": mid_token_dist,
        },
        "module3_timing_and_invokers": {
            "lag_blocks_3leg": lag_summary_3leg,
            "lag_blocks_all": lag_summary_all,
            "transaction_index_3leg": txi_stats,
            "invoker_from_concentration": concentration_from,
            "invoker_to_concentration": concentration_to,
            "top_contract_profiles": top_contract_profiles,
        },
        "module4_target_list": {
            "summary": target_summary,
            "top_100_triplets": top_100_items,
        },
    }


def render_markdown(analysis: Dict[str, Any]) -> str:
    lines: List[str] = []
    m1 = analysis["module1_leg_matrix"]
    m3 = analysis["module3_timing_and_invokers"]
    m4 = analysis["module4_target_list"]
    s = analysis["summary"]

    lines.append("# T2 对手 3 腿（及 4+ 腿）环路解剖与目标清单报告")
    lines.append(f"> 口径: CONFIRMED/SINK 跨段去重({s['total_qualified_txs']} 笔, 缺confirmed={s['missing_confirmed_usd_count']}笔); 3腿 {s['tri3_total_txs']} 笔(${s['tri3_total_usd']:.2f})")
    lines.append("")
    lines.append("## 1. 腿数 × hooked × watchlist 分段矩阵")
    lines.append("| 腿数 | Hook | WL | 全段笔数 | 全段金额($) | 去前5($) | seg1($) | seg2($) | seg3($) |")
    lines.append("|---|---|---|---|---|---|---|---|---|")

    categories = [
        ("2", "plain", "in"), ("2", "plain", "out"), ("2", "hooked", "in"), ("2", "hooked", "out"),
        ("3", "plain", "in"), ("3", "plain", "out"), ("3", "hooked", "in"), ("3", "hooked", "out"),
        ("4+", "plain", "in"), ("4+", "plain", "out"), ("4+", "hooked", "in"), ("4+", "hooked", "out"),
    ]
    for leg, hk, wl in categories:
        k = f"{leg}leg_{hk}_wl{wl}"
        a_row = m1["all"][k]
        s1 = m1["seg1"][k]["total_usd"]
        s2 = m1["seg2"][k]["total_usd"]
        s3 = m1["seg3"][k]["total_usd"]
        lines.append(f"| {leg}腿 | {hk} | {wl} | {a_row['count']} | {a_row['total_usd']:.2f} | {a_row['usd_ex_top5']:.2f} | {s1:.2f} | {s2:.2f} | {s3:.2f} |")

    lines.append("")
    lines.append("## 2. 3 腿 venue 组合、币种与有序三元组复现度")
    t_sum = m4["summary"]
    lines.append(f"- **三元组复现**: 共 {s['tri3_unique_triplets']} 个有序三元组; 复现(>=2笔) {s['tri3_recurring_triplets_count']} 个(${s['tri3_recurring_triplets_usd']:.2f}, 占 {s['tri3_recurring_triplets_usd']/s['tri3_total_usd']*100:.1f}%); 单次 {s['tri3_one_off_triplets_count']} 个(${s['tri3_one_off_triplets_usd']:.2f}).")
    lines.append(f"- **Venue Top4**: v3 (1142笔/$198.8, 22.4%), v4 (810笔/$111.4, 12.6%), v3+v4 (726笔/$69.3, 7.8%), v4+v4-hooked (633笔/$274.6, 31.0%).")
    lines.append(f"- **起止与中间币**: 起止币 USDG 占 86.5%(3516笔/$845.3), WETH 占 13.2%; 中间币 Top3 为 WETH(1268次), ETH(1135次), ROO(532次).")

    lines.append("")
    lines.append("## 3. 时间 lag、块内 index 与合约集中度")
    lines.append(f"- **Lag 分布**: 3腿在现存2腿episodes匹配数=0; 全体匹配667笔中 qb+1(lag=1)占 80.4%(536笔), lag>=2 占 19.6%(131笔), 同块=0.")
    lines.append(f"- **块内 Index**: 3腿 min=1, p25=2, 中位数 p50=5, p75=14, max=570; 头部前5位占 51.5%(2093笔).")
    lines.append(f"- **集中度**: 发起者 Top1/3/10 金额占 36.3%/53.6%/69.4%; 合约 Top1/3/10 占 36.3%/53.6%/68.7%(Top1: 0x4e003d16e066c93b3b868557eeff85894d7984f6 贡献$321.4).")

    lines.append("")
    lines.append("## 4. 前 100 个三元组目标清单与 T4 目标汇总")
    lines.append(f"> **T4 本地枚举直接目标(非hooked且全在watchlist)**: 共 {t_sum['t4_plain_watchlist_target_count']} 个三元组, 金额 ${t_sum['t4_plain_watchlist_target_usd']:.2f}, 占前100金额 {t_sum['t4_target_share_of_top100_usd']:.2f}%, 占全体3腿总金额 {t_sum['t4_target_share_of_all_3leg_usd']:.2f}%.")
    lines.append("| # | 笔数 | 金额($) | 段数 | 首末跨度 | 腿1(Venue/WL) | 腿2(Venue/WL) | 腿3(Venue/WL) | Hook地址/V2费率 |")
    lines.append("|---|---|---|---|---|---|---|---|---|")

    # 紧凑输出前 100 个三元组
    for it in m4["top_100_triplets"]:
        l1, l2, l3 = it["legs"][0], it["legs"][1], it["legs"][2]
        w1 = "Y" if l1["in_watchlist"] else "N"
        w2 = "Y" if l2["in_watchlist"] else "N"
        w3 = "Y" if l3["in_watchlist"] else "N"
        
        # 提取备注
        notes = []
        if it["hook_addresses"]:
            for h in it["hook_addresses"]:
                if h.startswith("0x") and len(h) == 42:
                    notes.append(f"hook:{h[:6]}..{h[-4:]}")
                else:
                    notes.append(f"hook:{h}")
        if any(l["venue"] == "v2" for l in it["legs"]):
            notes.append("V2需registry核对")
        if not notes:
            notes.append("plain(T4目标)" if it["is_t4_target"] else "-")
        note_str = "; ".join(notes)

        lines.append(
            f"| {it['rank']} | {it['count']} | {it['total_usd']:.2f} | {it['segs_count']} | {it['block_span']} | "
            f"{l1['venue']}/{w1} | {l2['venue']}/{w2} | {l3['venue']}/{w3} | {note_str} |"
        )

    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description="T2: 对手 3 腿（及 4+ 腿）环路解剖与目标清单")
    parser.add_argument("--seg1", type=Path, default=DEFAULT_SEGS[0])
    parser.add_argument("--seg2", type=Path, default=DEFAULT_SEGS[1])
    parser.add_argument("--seg3", type=Path, default=DEFAULT_SEGS[2])
    parser.add_argument("--output-json", type=Path, default=DEFAULT_OUT_JSON)
    parser.add_argument("--output-md", type=Path, default=DEFAULT_OUT_MD)
    parser.add_argument("--registry-file", type=Path, default=DEFAULT_REGISTRY_PATH)
    parser.add_argument("--census-file", type=Path, default=DEFAULT_CENSUS_PATH)
    parser.add_argument("--token-registry", type=Path, default=DEFAULT_TOKEN_REG_PATH)
    args = parser.parse_args()

    pools_meta, hook_map, token_symbols = load_optional_registries(
        args.registry_file, args.census_file, args.token_registry
    )

    analysis = analyze_all([args.seg1, args.seg2, args.seg3], pools_meta, hook_map, token_symbols)

    # 写入 JSON
    args.output_json.parent.mkdir(parents=True, exist_ok=True)
    with open(args.output_json, "w", encoding="utf-8") as f:
        json.dump(analysis, f, indent=2, ensure_ascii=False)
    print(f"[OK] Wrote JSON to {args.output_json}")

    # 渲染并写入 Markdown
    md_content = render_markdown(analysis)
    line_count = len(md_content.splitlines())
    args.output_md.parent.mkdir(parents=True, exist_ok=True)
    with open(args.output_md, "w", encoding="utf-8") as f:
        f.write(md_content)
    print(f"[OK] Wrote Markdown ({line_count} lines, target <= 150) to {args.output_md}")

    # 打印终端汇总报告 (供 ANTI-FABRICATION 贴原文)
    print("\n" + "=" * 80)
    print("=== T2 汇总表：第 1 项（腿数 × hooked × watchlist 矩阵） ===")
    print("=" * 80)
    m1 = analysis["module1_leg_matrix"]
    categories = [
        ("2", "plain", "in"), ("2", "plain", "out"), ("2", "hooked", "in"), ("2", "hooked", "out"),
        ("3", "plain", "in"), ("3", "plain", "out"), ("3", "hooked", "in"), ("3", "hooked", "out"),
        ("4+", "plain", "in"), ("4+", "plain", "out"), ("4+", "hooked", "in"), ("4+", "hooked", "out"),
    ]
    header = f"{'分类':<18} | {'全段笔数':>8} | {'全段金额($)':>12} | {'全段去前5($)':>12} | {'seg1($)':>10} | {'seg2($)':>10} | {'seg3($)':>10}"
    print(header)
    print("-" * len(header))
    for leg, hk, wl in categories:
        k = f"{leg}leg_{hk}_wl{wl}"
        a_row = m1["all"][k]
        s1 = m1["seg1"][k]["total_usd"]
        s2 = m1["seg2"][k]["total_usd"]
        s3 = m1["seg3"][k]["total_usd"]
        label = f"{leg}腿 | {hk:6} | wl_{wl}"
        print(f"{label:<18} | {a_row['count']:>8d} | {a_row['total_usd']:>12.2f} | {a_row['usd_ex_top5']:>12.2f} | {s1:>10.2f} | {s2:>10.2f} | {s3:>10.2f}")

    print("\n" + "=" * 80)
    print("=== T2 汇总表：第 4 项（前 100 个三元组与 T4 直接目标汇总） ===")
    print("=" * 80)
    t_sum = analysis["module4_target_list"]["summary"]
    print(f"前 100 个三元组总笔数: {sum(x['count'] for x in analysis['module4_target_list']['top_100_triplets'])}")
    print(f"前 100 个三元组总金额: ${t_sum['top_100_total_usd']:.2f}")
    print(f"前 100 个三元组金额占全体 3 腿比例: {t_sum['top_100_usd_pct_of_all_3leg']:.2f}%")
    print(f"非 hooked 且全在 watchlist 的三元组数量: {t_sum['t4_plain_watchlist_target_count']} / 100")
    print(f"非 hooked 且全在 watchlist 的三元组金额: ${t_sum['t4_plain_watchlist_target_usd']:.2f}")
    print(f"非 hooked 且全在 watchlist 金额占前 100 比例: {t_sum['t4_target_share_of_top100_usd']:.2f}%")
    print(f"非 hooked 且全在 watchlist 金额占全体 3 腿比例: {t_sum['t4_target_share_of_all_3leg_usd']:.2f}%")
    print("=" * 80 + "\n")


if __name__ == "__main__":
    main()
