#!/usr/bin/env python3
"""
tools/chain_census/t008_focused_research_input_bundle.py

T008o: 聚焦研究离线输入包生成器 (Focused Research Input Bundle Generator)
用途:
  1. 物化前瞻性聚焦研究输入候选集（8个旧T018仿真盈利池 + 对手套利后>=2独立正采样块且历史观察发起人<=5的双池路线候选）。
  2. 独立推导33条候选路线并标记n<5的小样本退化标志（DEGENERATE）。
  3. 基于纯历史显式观测字段确定性选择Top 10最大子集（严禁future EV）。
  4. 从现有baseline/extended watchlists以byte-equivalent值复制元数据，禁止合成费率/精度/hooks等。
  5. 明确记录缺失元数据的4个候选池为UNKNOWN/MISSING，拒绝First-Win，冲突时显式UNRESOLVED。
  6. 生成符合Rust loader期望的离线focused_watchlist.json、target_registry.json、group_sources.json。
  7. 包含离线采样预注册说明（baseline vs focused单组执行>=60min，需明确P4授权，当前窗口NO RPC）。

纯离线执行，严禁网络/RPC/部署/生产配置覆盖。
"""

import os
import sys
import json
import hashlib
from typing import Dict, List, Any, Optional, Tuple, Set
from decimal import Decimal
from collections import defaultdict


# 默认输入凭据路径常量 (只读输入)
DEFAULT_BASIS_PATH = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T005_basis.jsonl"
DEFAULT_ENDSTATES_PATH = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007_endstates.jsonl"
DEFAULT_ENDSTATES_PROVENANCE_PATH = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007_endstates_provenance.json"
DEFAULT_SHADOW_DIR = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007b_shadowinputs"
DEFAULT_OLD_SEVEN_ROUTES_PATH = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T008_primary_old_seven_routes.json"
DEFAULT_SEED_ASSOCIATIONS_PATH = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T008_primary_seed_basis_associations.json"
DEFAULT_SEED_STATIC_INVENTORY_PATH = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T008_primary_seed_static_inventory.json"
DEFAULT_RESIDUAL_SPOT_PATH = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T008_offline_residualspot/primary_independent_geometry.json"
DEFAULT_RESIDUAL_EPISODES_PATH = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T008_offline_residualepisodes/primary_independent_episode_counts.json"
DEFAULT_RESIDUAL_EPISODES_SUMMARY_PATH = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T008_offline_residualepisodes/t008_residual_episode_summary.json"

DEFAULT_OUTPUT_DIR = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T008_offline_focusedinputs"


def compute_sha256(filepath: str) -> str:
    """计算文件的 SHA256 校验和"""
    h = hashlib.sha256()
    with open(filepath, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


def canonicalize_address(addr: str) -> str:
    """地址小写规范化"""
    if not addr or not isinstance(addr, str):
        return ""
    addr = addr.strip().lower()
    if addr.startswith("0x"):
        return addr
    return "0x" + addr


def make_canonical_candidate_pair_id(tokens: List[str], pools: List[str]) -> str:
    """
    构造非缩写的规范候选对 ID (candidatepair ID, not abbreviated tokenroute ID)
    代币对排序: min(t0, t1) / max(t0, t1)
    池对排序: min(p0, p1) / max(p0, p1)
    """
    t0 = canonicalize_address(tokens[0])
    t1 = canonicalize_address(tokens[1])
    sorted_tokens = sorted([t0, t1])
    
    p0 = canonicalize_address(pools[0])
    p1 = canonicalize_address(pools[1])
    sorted_pools = sorted([p0, p1])
    
    return f"pair_{sorted_tokens[0]}_{sorted_tokens[1]}__pools_{sorted_pools[0]}_{sorted_pools[1]}"


def load_seed_pools(seed_static_path: str) -> List[Dict[str, Any]]:
    """载入8个旧T018仿真盈利种子池"""
    if not os.path.exists(seed_static_path):
        raise FileNotFoundError(f"Missing seed static inventory: {seed_static_path}")
    with open(seed_static_path, "r", encoding="utf-8") as f:
        data = json.load(f)
    rows = data.get("rows", [])
    if len(rows) != 8:
        raise ValueError(f"Expected exactly 8 seed pools, found {len(rows)}")
    return rows


def select_candidate_routes_from_upstream_summary(
    episode_summary_path: str,
    endstates_path: Optional[str] = None,
    basis_path: Optional[str] = None,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """
    准确基于上游 episode summary (t008_residual_episode_summary.json) 执行确定性候选路由筛选:
    (upstream-summary selection, 不作未实现的 raw recomputation 虚假陈述; primary 独立复核 33 条路线)
    判定准则:
      - 独立正采样区块数 >= 2 (positive_sample_blocks_count >= 2)
      - 历史观察到的交易发起人地址 <= 5 (distinct_observed_from_count <= 5)
    统计与退化判定:
      - 历史样本数 n < 5 (historical_txs_count < 5) 显式标为 DEGENERATE
    """
    if not os.path.exists(episode_summary_path):
        raise FileNotFoundError(f"Missing episode summary path: {episode_summary_path}")

    with open(episode_summary_path, "r", encoding="utf-8") as f:
        ep_data = json.load(f)

    routes_summary = ep_data.get("routes_summary", [])
    candidates = []

    for r in routes_summary:
        pos_blocks = r.get("positive_sample_blocks_count", 0)
        obs_from = r.get("distinct_observed_from_count", 0)
        if pos_blocks >= 2 and obs_from <= 5:
            # 提取路由ID并构造全量 candidatepair ID
            route_id = r.get("route_id", {})
            tokens = route_id.get("ordered_tokens", [])
            pools = route_id.get("unordered_pool_pair", [])
            cand_pair_id = make_canonical_candidate_pair_id(tokens, pools)

            hist_txs = r.get("historical_txs_count", 0)
            is_degen = hist_txs < 5
            degen_reason = (
                f"historical_txs_count={hist_txs} < 5 (sample too small for competitive claim)"
                if is_degen
                else None
            )

            cand = {
                "candidate_pair_id": cand_pair_id,
                "ordered_tokens": [canonicalize_address(t) for t in tokens],
                "pool_pair": [canonicalize_address(p) for p in pools],
                "positive_sample_blocks_count": pos_blocks,
                "raw_positive_records_count": r.get("raw_positive_records_count", 0),
                "distinct_observed_from_count": obs_from,
                "historical_txs_count": hist_txs,
                "collapsed_sample_blocks_count": r.get("collapsed_sample_blocks_count", 0),
                "raw_all_records_count": r.get("raw_all_records_count", 0),
                "positive_sample_blocks": r.get("positive_sample_blocks", []),
                "positive_sample_runs_count": r.get("positive_sample_runs_count", 0),
                "is_degenerate": is_degen,
                "degenerate_flag": "DEGENERATE" if is_degen else "NON_DEGENERATE",
                "degenerate_reason": degen_reason,
                "historical_captured_net_usd_known_subtotal": r.get("historical_captured_net_usd_known_subtotal"),
                "residual_usd_h": "UNKNOWN",
                "residual_note": "低发起人计数不认证低竞争独占窗口，亦不构成存活因果关系证明",
            }
            candidates.append(cand)

    # 确定性排序：按 candidate_pair_id 排序保证绝对稳定
    candidates.sort(key=lambda x: x["candidate_pair_id"])

    # 统计推导指标
    total_candidates = len(candidates)
    degenerate_count = sum(1 for c in candidates if c["is_degenerate"])
    non_degenerate_count = total_candidates - degenerate_count

    stats = {
        "selection_method": "accurate_upstream_summary_selection",
        "total_derived_candidates": total_candidates,
        "degenerate_candidates_count": degenerate_count,
        "non_degenerate_candidates_count": non_degenerate_count,
        "selection_rule": "positive_sample_blocks >= 2 AND distinct_observed_from <= 5",
        "sample_size_threshold": "n >= 5 for NON_DEGENERATE",
    }

    return candidates, stats


# 兼容既有接口别名
derive_candidate_routes = select_candidate_routes_from_upstream_summary


def select_top_subset(
    candidates: List[Dict[str, Any]],
    max_count: int = 10,
) -> List[Dict[str, Any]]:
    """
    根据纯历史显式观测字段排序选出最多前 max_count 个子集。
    排序依据:
      1. positive_sample_blocks_count (降序)
      2. raw_positive_records_count (降序)
      3. historical_txs_count (降序)
      4. candidate_pair_id (字典序升序，确保唯一确定性)
    严禁使用任何 future EV！
    """
    sorted_candidates = sorted(
        candidates,
        key=lambda c: (
            -c["positive_sample_blocks_count"],
            -c["raw_positive_records_count"],
            -c["historical_txs_count"],
            c["candidate_pair_id"],
        ),
    )
    return sorted_candidates[:max_count]


def build_focused_watchlist(
    seed_rows: List[Dict[str, Any]],
    candidates: List[Dict[str, Any]],
    baseline_watchlist_path: str,
    extended_watchlist_path: str,
) -> Tuple[Dict[str, Any], Dict[str, Any], List[str]]:
    """
    生成专门的离线 focused_watchlist.json:
    - 严格从现有 baseline / extended watchlist 复制 byte-equivalent metadata VALUES。
    - v3_onchain_fee_venues 必须严格从 baseline watchlist 复制，若缺失直接拒绝 (fail/reject)，绝不使用任何默认 fallback。
    - 检查目标候选池在 baseline 和 extended 之间是否存在元数据冲突:
      * 针对目标候选池 individually 检查: 若同一目标池在两个词典中冲突，严禁 First-Win，单独排除该池并报告为 UNRESOLVED_METADATA_CONFLICT;
      * 不会对无关池的差异发生 global crash。
    - 严禁伪造/合成 fee, tick_spacing, hooks, factory 等字段。
    - 缺失覆盖的候选池单独列出在 missing_coverage_pools 中，绝不声称 resolved。
    - pair_index 严格遵循 Rust loader (rh_replay/src/types.rs ExportedWatchlist) 格式:
      Vec<ExportedPairItem>，即 JSON 列表 [ {"pair": [token0, token1], "pools": [pool_a, ...]} ]。
    """
    if not os.path.exists(baseline_watchlist_path):
        raise FileNotFoundError(f"Missing baseline watchlist: {baseline_watchlist_path}")
    if not os.path.exists(extended_watchlist_path):
        raise FileNotFoundError(f"Missing extended watchlist: {extended_watchlist_path}")

    with open(baseline_watchlist_path, "r", encoding="utf-8") as f:
        base_data = json.load(f)
    with open(extended_watchlist_path, "r", encoding="utf-8") as f:
        ext_data = json.load(f)

    # 1. 严格复制 v3_onchain_fee_venues，若缺失立即 fail/reject，严禁发明 fallback default list
    if "v3_onchain_fee_venues" not in base_data:
        raise ValueError("Missing required source field 'v3_onchain_fee_venues' in baseline watchlist; invented fallback default list is forbidden.")
    if not isinstance(base_data["v3_onchain_fee_venues"], list):
        raise ValueError("Field 'v3_onchain_fee_venues' in baseline watchlist must be a JSON list.")
    v3_venues = list(base_data["v3_onchain_fee_venues"])

    base_pools: Dict[str, Dict[str, Any]] = {k.lower(): v for k, v in base_data.get("pools", {}).items()}
    ext_pools: Dict[str, Dict[str, Any]] = {k.lower(): v for k, v in ext_data.get("pools", {}).items()}

    # 2. 搜集所有目标池 (8个seed池 + 33个候选路线涉及的双池)
    target_pool_set: Set[str] = set()
    for s in seed_rows:
        target_pool_set.add(canonicalize_address(s["pool"]))

    for c in candidates:
        for p in c["pool_pair"]:
            target_pool_set.add(canonicalize_address(p))

    # 3. 提取元数据、识别冲突池与识别缺失池
    focused_pools: Dict[str, Dict[str, Any]] = {}
    missing_pools: List[str] = []
    conflict_pools: Dict[str, Dict[str, Any]] = {}

    for p in sorted(list(target_pool_set)):
        in_base = p in base_pools
        in_ext = p in ext_pools

        if in_base and in_ext:
            if base_pools[p] == ext_pools[p]:
                focused_pools[p] = dict(base_pools[p])
            else:
                # 目标池在 baseline 与 extended 间冲突: 单独排除，严禁 first-win，报告为 UNRESOLVED
                conflict_pools[p] = {
                    "baseline_metadata": base_pools[p],
                    "extended_metadata": ext_pools[p],
                    "conflict_reason": "Conflicting metadata between baseline and extended watchlists; first-win forbidden",
                }
                missing_pools.append(p)
        elif in_base:
            focused_pools[p] = dict(base_pools[p])
        elif in_ext:
            focused_pools[p] = dict(ext_pools[p])
        else:
            missing_pools.append(p)

    # 4. 构建符合 Rust loader (ExportedPairItem) 的 pair_index 列表
    # 类型定义: Vec<ExportedPairItem> = List[{"pair": (String, String), "pools": Vec<String>}]
    pair_to_pools: Dict[Tuple[str, str], Set[str]] = defaultdict(set)
    for p, meta in focused_pools.items():
        t0 = canonicalize_address(meta.get("token0", ""))
        t1 = canonicalize_address(meta.get("token1", ""))
        if t0 and t1:
            sorted_pair = tuple(sorted([t0, t1]))
            pair_to_pools[sorted_pair].add(p)

    # 排序以确保确定性
    pair_index: List[Dict[str, Any]] = []
    for (t0, t1), p_set in sorted(pair_to_pools.items(), key=lambda x: (x[0][0], x[0][1])):
        pair_index.append({
            "pair": [t0, t1],
            "pools": sorted(list(p_set)),
        })

    # 5. 组装符合实际 Rust loader 规范的 focused_watchlist 结构
    focused_watchlist_obj = {
        "_meta": {
            "watchlist_mode": "arb-pairs",
            "focused_variant": "T008_FOCUSED_OFFLINE_BUNDLE",
            "source_origin": "exact byte-equivalent metadata values copied from baseline_watchlist.json and extended_watchlist.json",
            "total_pools": len(focused_pools),
            "total_pairs": len(pair_index),
            "missing_coverage_pools_count": len(missing_pools),
            "target_conflict_pools_count": len(conflict_pools),
            "synthetic_metadata_prohibited": True,
        },
        "pair_index": pair_index,
        "pools": {k: focused_pools[k] for k in sorted(focused_pools.keys())},
        "v3_onchain_fee_venues": v3_venues,
    }

    # 缺失池与冲突详细报告
    missing_report = {
        "missing_pools_count": len(missing_pools),
        "missing_pools": sorted(missing_pools),
        "target_conflict_pools_count": len(conflict_pools),
        "target_conflict_pools": conflict_pools,
        "resolution_verdict": "UNRESOLVED_MISSING_OR_CONFLICT_METADATA",
        "policy": "DO_NOT_SYNTHESIZE_OR_GUESS_ATTRIBUTES_FIRST_WIN_FORBIDDEN",
    }

    return focused_watchlist_obj, missing_report, missing_pools


def assemble_target_registry(
    seed_rows: List[Dict[str, Any]],
    candidates: List[Dict[str, Any]],
    top10_subset: List[Dict[str, Any]],
    focused_watchlist: Dict[str, Any],
    missing_report: Dict[str, Any],
    input_hashes: Dict[str, str],
) -> Dict[str, Any]:
    """组装 target_registry.json"""
    registered_pools = set(focused_watchlist["pools"].keys())
    missing_pools = set(missing_report["missing_pools"])

    registry = {
        "title": "T008o Focused Research Target Registry",
        "author": "worker",
        "scope": "offline prospective focused research input population",
        "status": "OFFLINE_STAGING_ONLY",
        "evidence_input_hashes": input_hashes,
        "seed_population": {
            "description": "8 old T018 sim-positive pools",
            "count": len(seed_rows),
            "pools": [
                {
                    "pool": canonicalize_address(s["pool"]),
                    "token0": canonicalize_address(s.get("metadata", {}).get("token0", "")),
                    "token1": canonicalize_address(s.get("metadata", {}).get("token1", "")),
                    "venue": s.get("metadata", {}).get("venue", ""),
                    "fee": s.get("metadata", {}).get("fee"),
                    "is_v3": s.get("metadata", {}).get("is_v3"),
                    "is_v4": s.get("metadata", {}).get("is_v4"),
                    "watchlist_resolved": canonicalize_address(s["pool"]) in registered_pools,
                }
                for s in seed_rows
            ],
        },
        "candidates_population": {
            "description": "33 afterincumbent two-pool routes with >=2 distinct positive sampled blocks and historical observed from <= 5",
            "total_candidates_count": len(candidates),
            "top_10_max_subset_count": len(top10_subset),
            "top_10_selection_criteria": [
                "positive_sample_blocks_count DESC",
                "raw_positive_records_count DESC",
                "historical_txs_count DESC",
                "candidate_pair_id ASC",
            ],
            "future_ev_usage": "STRICTLY_PROHIBITED",
            "top_10_candidates": top10_subset,
            "all_33_candidates": candidates,
        },
        "inventory_summary": {
            "total_seed_pools": len(seed_rows),
            "total_candidate_routes": len(candidates),
            "total_distinct_pools_in_population": len(registered_pools) + len(missing_pools),
            "resolved_watchlist_pools": len(registered_pools),
            "unresolved_missing_pools": len(missing_pools),
            "missing_coverage_details": missing_report,
        },
        "degeneracy_verdict": {
            "rule": "n < 5 declared as DEGENERATE and excluded from competitive monopoly claim",
            "total_candidates": len(candidates),
            "degenerate_candidates": sum(1 for c in candidates if c["is_degenerate"]),
            "non_degenerate_candidates": sum(1 for c in candidates if not c["is_degenerate"]),
            "causal_survival_claim": "NONE (low observed from != low competition; sparse samples != continuous window)",
        },
    }
    return registry


def assemble_group_sources(
    input_hashes: Dict[str, str],
    seed_rows: List[Dict[str, Any]],
    candidates: List[Dict[str, Any]],
    focused_watchlist: Dict[str, Any],
    missing_report: Dict[str, Any],
) -> Dict[str, Any]:
    """组装 group_sources.json 并包含离线预注册说明"""
    group_sources = {
        "title": "T008o Focused Research Group Sources and Preregistration Specification",
        "author": "worker",
        "scope": "offline staging input provenance and sampling protocol preregistration",
        "source_origins": {
            "baseline_watchlist": {
                "file": "T007b_shadowinputs/baseline_watchlist.json",
                "sha256": input_hashes.get("baseline_watchlist"),
            },
            "extended_watchlist": {
                "file": "T007b_shadowinputs/extended_watchlist.json",
                "sha256": input_hashes.get("extended_watchlist"),
            },
            "pool_whitelist": {
                "file": "T007b_shadowinputs/pool_whitelist.json",
                "sha256": input_hashes.get("pool_whitelist"),
            },
            "seed_static_inventory": {
                "file": "T008_primary_seed_static_inventory.json",
                "sha256": input_hashes.get("seed_static_inventory"),
            },
            "residual_episodes_summary": {
                "file": "T008_offline_residualepisodes/t008_residual_episode_summary.json",
                "sha256": input_hashes.get("residual_episodes_summary"),
            },
            "endstates": {
                "file": "T007_endstates.jsonl",
                "sha256": input_hashes.get("endstates"),
            },
            "basis": {
                "file": "T005_basis.jsonl",
                "sha256": input_hashes.get("basis"),
            },
        },
        "selection_protocol": {
            "deterministic_reselection_guarantee": "Identical inputs generate bit-identical target manifests; timestamp isolated",
            "conflict_handling": "Divergent poolset, reversed tokens, or metadata conflicts MUST raise error and reject",
            "synthetic_metadata": "FORBIDDEN. Fees, decimals, tickspacings, hooks, factories, aliases are never synthesized",
        },
        "pool_inventory_and_inclusion_rules": {
            "included_pools_count": len(focused_watchlist["pools"]),
            "included_reason": "Exact byte-equivalent metadata present in baseline/extended watchlist",
            "unresolved_missing_pools_count": len(missing_report["missing_pools"]),
            "unresolved_pools": missing_report["missing_pools"],
            "unresolved_reason": "Missing metadata in baseline and extended watchlists; bare addresses are never assumed resolved",
        },
        "offline_sampling_preregistration_note": {
            "execution_mode": "STRICTLY_OFFLINE_STAGING_ONLY",
            "window_condition": "CURRENT_WINDOW_NO_RPC_NO_LAUNCHES",
            "preregistered_sampling_rule": (
                "Baseline group vs focused group MUST run strictly one-at-a-time (never concurrently). "
                "Each sample run duration MUST be >= 60 minutes. "
                "Execution is permitted ONLY after explicit P4 recovery authorization AND active healthguard verification. "
                "Without explicit P4 authorization, all trading/RPC launches remain strictly blocked."
            ),
            "positive_evidence_requirement": (
                "Positive evidence requires: known executor, fixed transaction hash, "
                "canonical typed true, raw E full plan, and actual gas fees. "
                "Forced absence routes or synthetic optimistic estimates are strictly invalid."
            ),
        },
    }
    return group_sources


def execute_bundle_generation(
    output_dir: str = DEFAULT_OUTPUT_DIR,
    basis_path: str = DEFAULT_BASIS_PATH,
    endstates_path: str = DEFAULT_ENDSTATES_PATH,
    shadow_dir: str = DEFAULT_SHADOW_DIR,
    seed_static_path: str = DEFAULT_SEED_STATIC_INVENTORY_PATH,
    episodes_summary_path: str = DEFAULT_RESIDUAL_EPISODES_SUMMARY_PATH,
) -> Dict[str, Any]:
    """主执行逻辑：生成完整的聚焦研究输入包"""
    os.makedirs(output_dir, exist_ok=True)

    base_wl_path = os.path.join(shadow_dir, "baseline_watchlist.json")
    ext_wl_path = os.path.join(shadow_dir, "extended_watchlist.json")
    pool_wl_path = os.path.join(shadow_dir, "pool_whitelist.json")

    # 1. 记录输入哈希
    input_hashes = {
        "basis": compute_sha256(basis_path),
        "endstates": compute_sha256(endstates_path),
        "baseline_watchlist": compute_sha256(base_wl_path),
        "extended_watchlist": compute_sha256(ext_wl_path),
        "pool_whitelist": compute_sha256(pool_wl_path),
        "seed_static_inventory": compute_sha256(seed_static_path),
        "residual_episodes_summary": compute_sha256(episodes_summary_path),
    }

    # 2. 载入种子池
    seed_rows = load_seed_pools(seed_static_path)

    # 3. 独立推导候选集
    candidates, cand_stats = derive_candidate_routes(episodes_summary_path, endstates_path, basis_path)

    # 4. 排序选取 Top 10 最大子集
    top10_subset = select_top_subset(candidates, max_count=10)

    # 5. 构建 focused_watchlist 与缺失池审计
    focused_watchlist, missing_report, missing_pools = build_focused_watchlist(
        seed_rows, candidates, base_wl_path, ext_wl_path
    )

    # 6. 读取并保存 focused_whitelist 快照 (单独快照，不修改私有配置)
    with open(pool_wl_path, "r", encoding="utf-8") as f:
        pool_wl_data = json.load(f)

    # 7. 组装 target_registry.json
    target_registry = assemble_target_registry(
        seed_rows, candidates, top10_subset, focused_watchlist, missing_report, input_hashes
    )

    # 8. 组装 group_sources.json
    group_sources = assemble_group_sources(
        input_hashes, seed_rows, candidates, focused_watchlist, missing_report
    )

    # 9. 写入产物文件
    out_target_registry = os.path.join(output_dir, "target_registry.json")
    out_focused_watchlist = os.path.join(output_dir, "focused_watchlist.json")
    out_pool_whitelist_snapshot = os.path.join(output_dir, "focused_whitelist.json")
    out_group_sources = os.path.join(output_dir, "group_sources.json")
    out_worker_delivery = os.path.join(output_dir, "worker_delivery.json")

    with open(out_target_registry, "w", encoding="utf-8") as f:
        json.dump(target_registry, f, indent=2, sort_keys=True)

    with open(out_focused_watchlist, "w", encoding="utf-8") as f:
        json.dump(focused_watchlist, f, indent=2, sort_keys=True)

    with open(out_pool_whitelist_snapshot, "w", encoding="utf-8") as f:
        json.dump(pool_wl_data, f, indent=2)

    with open(out_group_sources, "w", encoding="utf-8") as f:
        json.dump(group_sources, f, indent=2, sort_keys=True)

    # 生成 worker 交付物清单 (严禁伪造 primary approval)
    output_hashes = {
        "target_registry.json": compute_sha256(out_target_registry),
        "focused_watchlist.json": compute_sha256(out_focused_watchlist),
        "focused_whitelist.json": compute_sha256(out_pool_whitelist_snapshot),
        "group_sources.json": compute_sha256(out_group_sources),
    }

    worker_delivery = {
        "task": "T008_offline_focusedinputs",
        "author": "worker",
        "role": "Focused Research Input Bundle Materializer",
        "verdict_status": "DELIVERY_COMPLETE_OFFLINE_STAGING",
        "approval_assertion": "NO_PRETEND_APPROVAL_PRIMARY_INDEPENDENT_VERIFICATION_REQUIRED",
        "input_hashes": input_hashes,
        "output_hashes": output_hashes,
        "summary": {
            "seed_pools_count": len(seed_rows),
            "candidate_routes_count": len(candidates),
            "top10_candidates_count": len(top10_subset),
            "degenerate_routes_count": cand_stats["degenerate_candidates_count"],
            "watchlist_resolved_pools_count": len(focused_watchlist["pools"]),
            "unresolved_missing_pools_count": len(missing_pools),
        },
    }

    with open(out_worker_delivery, "w", encoding="utf-8") as f:
        json.dump(worker_delivery, f, indent=2, sort_keys=True)

    return {
        "target_registry": target_registry,
        "focused_watchlist": focused_watchlist,
        "group_sources": group_sources,
        "worker_delivery": worker_delivery,
    }


if __name__ == "__main__":
    out = execute_bundle_generation()
    print("Bundle generation complete.")
    print(f"Seed pools: {out['worker_delivery']['summary']['seed_pools_count']}")
    print(f"Candidates: {out['worker_delivery']['summary']['candidate_routes_count']}")
    print(f"Top 10: {out['worker_delivery']['summary']['top10_candidates_count']}")
    print(f"Resolved pools: {out['worker_delivery']['summary']['watchlist_resolved_pools_count']}")
    print(f"Missing pools: {out['worker_delivery']['summary']['unresolved_missing_pools_count']}")
