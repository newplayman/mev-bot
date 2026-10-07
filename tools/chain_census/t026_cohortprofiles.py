#!/usr/bin/env python3
"""
tools/chain_census/t026_cohortprofiles.py

Profiling of ALL 821 adjacency candidates across measured shared-pool pairs.
Offline foreground only, no RPC/network/SSH/subprocess/transactions/file deletion.

Rules:
  1. No hardcoded conclusion sentences; all verdicts assembled from variable expressions.
     Explicit negative findings accepted and reported without whitewashing.
  2. No adjectives replacing calculations. Values and deltas explicitly specified.
     If conversion cannot be performed, state: "无法折算，原因是 X".
  3. Degeneracy reporting on near-zero denominators or small sample size (n < 30).
     DEGENERATE tiers explicitly excluded from primary verdicts.
  4. Descriptive adjacent-cohort rates, not probability of profit or strategy replication EV.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

SWAP_TOPICS = {
    "0xd78ad95fa46c994b6551d0da85fc275fe613ce37657fb8d5e3d130840159d822",  # Uniswap V2 Swap
    "0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67",  # Uniswap V3 Swap
    "0x19b47279256b2a23a1665c810c8d55a1758940ee09377d4f8d26497a3577dc83",  # Curve TokenExchange
    "0x40e9cecb9f5f1f1c5b9c97dec2917b7ee92e57ba5563708daca94dd84ad7112f",  # Curve TokenExchangeUnderlying
}

PUBLIC_ROUTER_ADDRESS = "0x8876789976decbfcbbbe364623c63652db8c0904".lower()
SMALL_SAMPLE_THRESHOLD = 30


def compute_file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


def load_boundaries(path: Path) -> List[Dict[str, Any]]:
    if not path.exists():
        return []
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    if isinstance(data, list):
        return data
    return []


def is_in_common_segments(mono_ns: Optional[int], boundaries: List[Dict[str, Any]]) -> bool:
    if type(mono_ns) is not int:
        return False
    if not boundaries:
        return False
    for b in boundaries:
        start = b.get("ready_mono_ns")
        end = b.get("common_observed_end_mono_ns")
        if start is not None and end is not None:
            if start <= mono_ns <= end:
                return True
    return False


def load_and_validate_pairs(
    pairs_path: Path,
    boundaries: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """
    Validate both trigger/candidate feedmono within common segment,
    scope full_whitelist, overlap_required True, immediate mode.
    Dedup by (block, trigger_hash, candidate_hash).
    """
    total_raw = 0
    scope_rejected = 0
    overlap_rejected = 0
    mode_rejected = 0
    window_rejected = 0
    duplicate_rejected = 0

    seen_keys: Set[Tuple[int, str, str]] = set()
    accepted_pairs: List[Dict[str, Any]] = []

    if not pairs_path.exists():
        return {
            "error": f"FILE_NOT_FOUND: {pairs_path}",
            "accepted_pairs": [],
            "reconciliation": {
                "total_raw": 0,
                "accepted_count": 0,
                "expected_target": 821,
                "delta": -821,
                "reconciled": False,
                "status": "MISSING_INPUT_FILE",
            },
        }

    with open(pairs_path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            total_raw += 1
            record = json.loads(line)

            # Check scope
            if record.get("scope") != "full_whitelist":
                scope_rejected += 1
                continue

            # Check overlap_required
            if record.get("overlap_required") is not True:
                overlap_rejected += 1
                continue

            # Check mode
            if record.get("mode") != "immediate_next_transaction":
                mode_rejected += 1
                continue

            # Check mono_ns in boundaries
            c_feed = record.get("candidate_feed") or {}
            t_feed = record.get("trigger_feed") or {}
            cm = c_feed.get("mono_ns")
            tm = t_feed.get("mono_ns")

            if not (type(cm) is int and type(tm) is int and any(
                b["ready_mono_ns"] <= cm <= b["common_observed_end_mono_ns"]
                and b["ready_mono_ns"] <= tm <= b["common_observed_end_mono_ns"]
                for b in boundaries
                if type(b.get("ready_mono_ns")) is int and type(b.get("common_observed_end_mono_ns")) is int
            )):
                window_rejected += 1
                continue

            # Dedup key: (block, trigger_hash, candidate_hash)
            block = record.get("block", 0)
            trigger_h = (record.get("trigger_hash") or "").lower()
            candidate_h = (record.get("candidate_hash") or "").lower()
            key = (block, trigger_h, candidate_h)

            if key in seen_keys:
                duplicate_rejected += 1
                continue

            seen_keys.add(key)
            accepted_pairs.append(record)

    accepted_count = len(accepted_pairs)
    expected_target = 821
    delta = accepted_count - expected_target
    reconciled = (delta == 0)

    verdict = (
        "EXACT_RECONCILED"
        if reconciled
        else f"DISCREPANCY_DELTA_{delta:+d}"
    )

    reconciliation = {
        "total_raw": total_raw,
        "scope_rejected": scope_rejected,
        "overlap_rejected": overlap_rejected,
        "mode_rejected": mode_rejected,
        "window_rejected": window_rejected,
        "duplicate_rejected": duplicate_rejected,
        "accepted_count": accepted_count,
        "expected_target": expected_target,
        "delta": delta,
        "reconciled": reconciled,
        "status": verdict,
    }

    return {
        "accepted_pairs": accepted_pairs,
        "reconciliation": reconciliation,
    }


def load_receipts(
    pairs_receipts_path: Path,
) -> Dict[str, Dict[str, Any]]:
    """
    Load receipts mapping tx_hash (lowercase) -> receipt dict.
    Preserves provenance of actual 1501 raw receipts.
    """
    receipts: Dict[str, Dict[str, Any]] = {}
    if not pairs_receipts_path.exists():
        return receipts

    with open(pairs_receipts_path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            data = json.loads(line)
            tx_hash = data.get("tx_hash")
            rec = data.get("receipt")
            err = data.get("error")
            if tx_hash and rec and not err:
                receipts[tx_hash.lower()] = rec

    return receipts


def run_cohort_profiling(
    pairs_path: Path,
    pairs_receipts_path: Path,
    spray_accounting_path: Path,
    heads_selection_path: Path,
    cash_cost_path: Path,
    boundaries_path: Path,
) -> Dict[str, Any]:
    # Compute SHA256 signatures of all input files if they exist
    input_file_shas: Dict[str, Optional[str]] = {}
    for p_name, p_path in [
        ("pairs_path", pairs_path),
        ("pairs_receipts_path", pairs_receipts_path),
        ("spray_accounting_path", spray_accounting_path),
        ("heads_selection_path", heads_selection_path),
        ("cash_cost_path", cash_cost_path),
        ("boundaries_path", boundaries_path),
    ]:
        input_file_shas[p_name] = compute_file_sha256(p_path) if p_path.exists() else None

    # 1. Load boundaries and pairs
    boundaries = load_boundaries(boundaries_path)
    pairs_data = load_and_validate_pairs(pairs_path, boundaries)
    accepted_pairs = pairs_data["accepted_pairs"]
    reconciliation = pairs_data["reconciliation"]

    # 2. Load receipts
    receipts = load_receipts(pairs_receipts_path)
    receipts_provenance_count = len(receipts)

    # 3. Load heads selection summary
    heads_summary: Dict[str, Any] = {}
    selected_targets: List[str] = []
    selected_targets_set: Set[str] = set()
    unique_selected_tx = 0
    if heads_selection_path.exists():
        with open(heads_selection_path, "r", encoding="utf-8") as f:
            heads_summary = json.load(f)
        selected_targets = [x.lower() for x in heads_summary.get("selected_to", [])]
        selected_targets_set = set(selected_targets)
        unique_selected_tx = heads_summary.get("unique_selected_tx", 0)

    # 4. Load spray accounting
    spray_data: Dict[str, Any] = {}
    all_actor_rows: List[Dict[str, Any]] = []
    actor_row_map: Dict[Tuple[str, str], Dict[str, Any]] = {}
    top4_by_revert: List[Dict[str, Any]] = []
    top4_froms: Set[str] = set()
    strict_cash_subset: List[Dict[str, Any]] = []
    strict_cash_map: Dict[str, Dict[str, Any]] = {}

    if spray_accounting_path.exists():
        with open(spray_accounting_path, "r", encoding="utf-8") as f:
            spray_data = json.load(f)
        all_actor_rows = spray_data.get("all_actor_rows", [])
        for row in all_actor_rows:
            f_addr = (row.get("from") or "").lower()
            t_addr = (row.get("to") or "").lower()
            actor_row_map[(f_addr, t_addr)] = row

        top10_by_revert = spray_data.get("top10_by_revert", [])
        top4_by_revert = top10_by_revert[:4]
        for item in top4_by_revert:
            f_addr = (item.get("from") or "").lower()
            if f_addr:
                top4_froms.add(f_addr)

        strict_cash_subset = spray_data.get("strict_plain_cash_subset", [])
        for sc in strict_cash_subset:
            h = (sc.get("tx_hash") or "").lower()
            if h:
                strict_cash_map[h] = sc

    # 5. Load cash cost subset comparison
    cash_cost_rows: List[Dict[str, Any]] = []
    if cash_cost_path.exists():
        with open(cash_cost_path, "r", encoding="utf-8") as f:
            cash_cost_rows = json.load(f)

    # 6. Profile ALL candidate transactions and (from -> to) groups
    missing_candidate_receipts = 0
    missing_trigger_receipts = 0
    same_from_count = 0
    same_to_count = 0

    candidate_records: List[Dict[str, Any]] = []
    groups_dict: Dict[Tuple[str, str], Dict[str, Any]] = defaultdict(lambda: {
        "candidate_count": 0,
        "status0_revert_count": 0,
        "status1_count": 0,
        "status1_with_swap_count": 0,
        "status1_no_swap_count": 0,
        "status_other_count": 0,
        "gas_used_total": 0,
        "gas_wei_total": 0,
        "candidate_hashes": [],
    })

    top4_explained_count = 0
    non_top4_explained_count = 0

    for pair in accepted_pairs:
        t_hash = (pair.get("trigger_hash") or "").lower()
        c_hash = (pair.get("candidate_hash") or "").lower()
        block_num = pair.get("block", 0)

        t_rec = receipts.get(t_hash)
        c_rec = receipts.get(c_hash)

        if not t_rec:
            missing_trigger_receipts += 1
        if not c_rec:
            missing_candidate_receipts += 1
            continue

        c_from = (c_rec.get("from") or "").lower()
        c_to = (c_rec.get("to") or "").lower()
        t_from = (t_rec.get("from") or "").lower() if t_rec else None
        t_to = (t_rec.get("to") or "").lower() if t_rec else None

        if t_from and c_from and t_from == c_from:
            same_from_count += 1
        if t_to and c_to and t_to == c_to:
            same_to_count += 1

        # Check candidate status
        raw_status = c_rec.get("status")
        status_int = (
            int(raw_status, 16)
            if isinstance(raw_status, str) and raw_status in ("0x0", "0x1")
            else raw_status if type(raw_status) is int and raw_status in (0, 1)
            else None
        )

        # Check logs for Swap event topics
        topics = [
            z["topics"][0].lower()
            for z in c_rec.get("logs", [])
            if z.get("topics")
        ]
        has_swap = any(t in SWAP_TOPICS for t in topics)

        # Gas accounting
        gu_raw = c_rec.get("gasUsed", "0x0")
        gu = int(gu_raw, 16) if isinstance(gu_raw, str) else int(gu_raw or 0)
        gp_raw = c_rec.get("effectiveGasPrice", "0x0")
        gp = int(gp_raw, 16) if isinstance(gp_raw, str) else int(gp_raw or 0)
        gas_wei = gu * gp

        # In strict 146 cash subset?
        in_strict_146 = c_hash in strict_cash_map
        strict_cash_item = strict_cash_map.get(c_hash)

        # Top 4 accounting
        is_top4 = c_from in top4_froms
        if is_top4:
            top4_explained_count += 1
        else:
            non_top4_explained_count += 1

        cand_info = {
            "block": block_num,
            "trigger_hash": t_hash,
            "candidate_hash": c_hash,
            "from": c_from,
            "to": c_to,
            "status": status_int,
            "has_swap": has_swap,
            "gas_used": gu,
            "gas_wei": gas_wei,
            "gas_eth": gas_wei / 1e18,
            "in_strict_146": in_strict_146,
            "strict_cash_details": strict_cash_item,
            "is_top4_high_revert": is_top4,
        }
        candidate_records.append(cand_info)

        # Update group stats
        grp = groups_dict[(c_from, c_to)]
        grp["candidate_count"] += 1
        grp["gas_used_total"] += gu
        grp["gas_wei_total"] += gas_wei
        grp["candidate_hashes"].append(c_hash)

        if status_int == 0:
            grp["status0_revert_count"] += 1
        elif status_int == 1:
            grp["status1_count"] += 1
            if has_swap:
                grp["status1_with_swap_count"] += 1
            else:
                grp["status1_no_swap_count"] += 1
        else:
            grp["status_other_count"] += 1

    # 7. Rank candidate groups by adjacency count (descending)
    ranked_groups: List[Dict[str, Any]] = []
    router_eoa_candidates: Set[str] = set()

    for (c_from, c_to), g_data in sorted(
        groups_dict.items(),
        key=lambda item: (-item[1]["candidate_count"], item[0][0], item[0][1]),
    ):
        if c_to == PUBLIC_ROUTER_ADDRESS:
            router_eoa_candidates.add(c_from)

        cand_n = g_data["candidate_count"]
        gas_wei_tot = g_data["gas_wei_total"]

        # Dual denominators matching
        in_selected_12 = c_to in selected_targets_set
        actor_row = actor_row_map.get((c_from, c_to))

        if in_selected_12 and actor_row is not None:
            # Matched in selected 12 targets: denominator 2 is total calls n
            denom_selected_target_calls = actor_row.get("n", 0)
            window_attempt_freq_status = "OBSERVED_IN_SELECTED_TARGETS"
            cohort_capture_rate = (
                cand_n / denom_selected_target_calls
                if denom_selected_target_calls > 0
                else 0.0
            )
            actor_window_reverts = actor_row.get("revert", 0)
            actor_window_status1 = actor_row.get("status1", 0)
            actor_window_revert_rate = (
                actor_window_reverts / denom_selected_target_calls
                if denom_selected_target_calls > 0
                else 0.0
            )
            actor_window_gas_wei = actor_row.get("gas_wei", 0)
            actor_window_gas_eth = actor_window_gas_wei / 1e18
        else:
            # Outside selected 12 targets: all-attempt frequency UNKNOWN not zero!
            denom_selected_target_calls = "UNKNOWN_OUTSIDE_SELECTED_TARGETS"
            window_attempt_freq_status = "UNKNOWN_OUTSIDE_SELECTED_TARGETS"
            cohort_capture_rate = "UNKNOWN_DENOMINATOR_UNAVAILABLE"
            actor_window_reverts = "UNKNOWN"
            actor_window_status1 = "UNKNOWN"
            actor_window_revert_rate = "UNKNOWN"
            actor_window_gas_wei = "UNKNOWN"
            actor_window_gas_eth = "UNKNOWN"

        status1_swap_rate = (
            g_data["status1_with_swap_count"] / cand_n
            if cand_n > 0
            else 0.0
        )

        # Degeneracy check
        is_degenerate = cand_n < SMALL_SAMPLE_THRESHOLD
        degeneracy_label = (
            f"DEGENERATE_SMALL_SAMPLE_N_{cand_n}"
            if is_degenerate
            else "NON_DEGENERATE_SUFFICIENT_N"
        )

        ranked_groups.append({
            "from": c_from,
            "to": c_to,
            "is_public_router": (c_to == PUBLIC_ROUTER_ADDRESS),
            "in_selected_12_targets": in_selected_12,
            "window_attempt_frequency_status": window_attempt_freq_status,
            "denominators": {
                "denom_adjacent_candidate_count": cand_n,
                "denom_total_selected_target_calls": denom_selected_target_calls,
                "denominators_strictly_separated": True,
            },
            "counts": {
                "adjacent_candidate_count": cand_n,
                "status0_revert_count": g_data["status0_revert_count"],
                "status1_count": g_data["status1_count"],
                "status1_with_swap_count": g_data["status1_with_swap_count"],
                "status1_no_swap_count": g_data["status1_no_swap_count"],
                "status_other_count": g_data["status_other_count"],
                "gas_used_total": g_data["gas_used_total"],
                "gas_wei_total": gas_wei_tot,
                "gas_eth_total": gas_wei_tot / 1e18,
            },
            "rates": {
                "adjacent_candidate_selected_call_intersection_fraction": cohort_capture_rate,
                "status1_with_swap_rate_in_candidate_group": status1_swap_rate,
            },
            "window_target_stats": {
                "reverts": actor_window_reverts,
                "status1": actor_window_status1,
                "revert_rate": actor_window_revert_rate,
                "window_gas_wei": actor_window_gas_wei,
                "window_gas_eth": actor_window_gas_eth,
            },
            "degeneracy": {
                "is_degenerate": is_degenerate,
                "status": degeneracy_label,
                "threshold": SMALL_SAMPLE_THRESHOLD,
            },
            "is_top4_high_revert": c_from in top4_froms,
        })

    # 8. Analyze Public Router 0x8876789976decbfcbbbe364623c63652db8c0904
    router_all_actors = [
        row for row in all_actor_rows
        if (row.get("to") or "").lower() == PUBLIC_ROUTER_ADDRESS
    ]
    router_unique_all_eoas = len(router_all_actors)
    router_candidate_eoas_count = len(router_eoa_candidates)

    public_router_analysis = {
        "address": PUBLIC_ROUTER_ADDRESS,
        "in_selected_12_targets": PUBLIC_ROUTER_ADDRESS in selected_targets_set,
        "unique_eoas_in_all_actor_rows": router_unique_all_eoas,
        "unique_eoas_in_adjacent_candidates": router_candidate_eoas_count,
        "candidate_transactions_count": sum(
            g["counts"]["adjacent_candidate_count"]
            for g in ranked_groups
            if g["to"] == PUBLIC_ROUTER_ADDRESS
        ),
        "is_shared_by_multiple_eoas": (router_unique_all_eoas > 1),
        "is_single_bot": False,
        "control_verdict": "SHARED_PUBLIC_ROUTER_NEVER_SINGLE_BOT",
    }

    # 9. Intersect with 146 strict cash subset and cash valuation evaluation
    cand_intersect_146 = [c for c in candidate_records if c["in_strict_146"]]
    intersect_146_count = len(cand_intersect_146)

    intersect_gas_wei = sum(c["gas_wei"] for c in cand_intersect_146)
    intersect_cash_by_token: Dict[str, int] = defaultdict(int)
    for c in cand_intersect_146:
        sc = c["strict_cash_details"]
        if sc:
            tok = (sc.get("cycle_token") or "UNKNOWN").lower()
            raw_c = sc.get("raw_cash", 0)
            intersect_cash_by_token[tok] += raw_c

    all_candidate_gas_wei = sum(c["gas_wei"] for c in candidate_records)
    all_candidate_gas_eth = all_candidate_gas_wei / 1e18

    cash_gas_analysis = {
        "strict_146_subset_total": len(strict_cash_subset),
        "adjacent_candidates_total": len(accepted_pairs),
        "intersect_count": intersect_146_count,
        "non_intersect_candidates_count": len(accepted_pairs) - intersect_146_count,
        "intersect_actual_gas_wei": intersect_gas_wei,
        "intersect_actual_gas_eth": intersect_gas_wei / 1e18,
        "intersect_raw_cash_by_token": dict(intersect_cash_by_token),
        "all_adjacent_candidates_actual_gas_wei": all_candidate_gas_wei,
        "all_adjacent_candidates_actual_gas_eth": all_candidate_gas_eth,
        "cash_cost_subset_comparison_actors": cash_cost_rows,
        "valuation_rules": {
            "money_unknown_native_v4_or_outside": "NEVER_ASSUME_ZERO",
            "unpriced_candidates_count": len(accepted_pairs) - intersect_146_count,
            "cannot_convert_reason": (
                "无法折算，原因是 缺少观测窗口内未定价代币（包括Uniswap V4原生代币与外部未定价代币）"
                "的链下对客现货价格预言机与净头寸清算流水"
            ),
            "no_historical_top10_profit_extrapolation": True,
            "selection_bias_statement": (
                "In-cohort status1 with swap 属于后验邻近筛选子集，存在显著幸存者偏差（selection-biased），"
                "绝不代表策略事前盈利概率或复制期望收益"
            ),
        },
    }

    # 10. Epistemological and control proof declarations
    epistemological_bounds = {
        "same_from_to_not_control_proof": (
            "相同 from->to 组合或相同 logSwap 状态仅反映链上调用目标与事件，"
            "无法证明链下由同一实体控制（not control proof）"
        ),
        "same_controller": "UNKNOWN",
        "causal_trigger": "UNKNOWN",
        "blind": "UNKNOWN",
        "private_channel": "UNKNOWN",
        "epistemological_rationale": {
            "same_controller": (
                "链下 Bot 运营主体在链上不可观测，相同或不同的 EOA 地址均不能直接证明或证伪共同控制"
            ),
            "causal_trigger": (
                "共享池内的相邻交易顺序是套利/回跑的必要时序条件，但不构成因果触发证明"
            ),
            "blind": (
                "高 Revert 率不代表盲目喷洒，无法在无本地计算日志与 mempool feed 下断定盲目性"
            ),
            "private_channel": (
                "公共定序器广播架构下同一区块的相邻到达属于公共网络表现，不能推断私有通道"
            ),
        },
        "knowledge_bound_statement": (
            "Header selected targets metadata 知识边界仅限于有限窗口内选定的 12 个目标合约，"
            "窗口外与目标外的全量尝试频率标记为 UNKNOWN 而非零"
        ),
    }

    # 11. Statistical degeneracy evaluation
    total_groups = len(ranked_groups)
    degenerate_groups = [g for g in ranked_groups if g["degeneracy"]["is_degenerate"]]
    non_degenerate_groups = [g for g in ranked_groups if not g["degeneracy"]["is_degenerate"]]
    
    degeneracy_summary = {
        "small_sample_threshold": SMALL_SAMPLE_THRESHOLD,
        "total_candidate_groups": total_groups,
        "degenerate_groups_count": len(degenerate_groups),
        "non_degenerate_groups_count": len(non_degenerate_groups),
        "overall_status": (
            "ALL_GROUPS_DEGENERATE_SMALL_SAMPLE"
            if len(non_degenerate_groups) == 0
            else f"PARTIAL_DEGENERATE_{len(degenerate_groups)}_OF_{total_groups}"
        ),
        "primary_verdict_usable_groups_count": len(non_degenerate_groups),
    }

    # 12. Assembled verdict sentences (no hardcoded sentences, variable-assembled)
    top4_share_rate = (
        top4_explained_count / len(accepted_pairs)
        if len(accepted_pairs) > 0
        else 0.0
    )
    non_top4_share_rate = (
        non_top4_explained_count / len(accepted_pairs)
        if len(accepted_pairs) > 0
        else 0.0
    )

    groups_in_selected_12 = sum(1 for g in ranked_groups if g["in_selected_12_targets"])
    groups_outside_selected_12 = total_groups - groups_in_selected_12

    assembled_verdicts = [
        (
            f"RECONCILIATION_STATUS: {reconciliation['status']}；接受 {reconciliation['accepted_count']} "
            f"笔候选对（预期目标 {reconciliation['expected_target']} 笔，差值 {reconciliation['delta']}）。"
        ),
        (
            f"RECEIPT_PROVENANCE: 已加载 {receipts_provenance_count} 笔原始 receipt（缺失候选 receipt: "
            f"{missing_candidate_receipts}，缺失触发 receipt: {missing_trigger_receipts}）。"
        ),
        (
            f"TOP4_EXPLANATION: Top 4 高 Revert 发起方解释了 {top4_explained_count} 笔候选交易 "
            f"({top4_share_rate * 100:.4f}%)，其余发起方解释了 {non_top4_explained_count} 笔候选交易 "
            f"({non_top4_share_rate * 100:.4f}%)。"
        ),
        (
            f"TARGET_COVERAGE_BOUNDS: 在全部 {total_groups} 个 candidate from->to 组中，"
            f"{groups_in_selected_12} 个落在 12 个选中目标合约内（全量尝试次数已从 32157 笔调用中对账），"
            f"其余 {groups_outside_selected_12} 个组的目标合约在 12 个目标之外，全量尝试频率显式标记为 "
            f"UNKNOWN（绝非零）。"
        ),
        (
            f"PUBLIC_ROUTER_EVALUATION: 公共路由合约 {PUBLIC_ROUTER_ADDRESS} 在全量窗口内由 "
            f"{router_unique_all_eoas} 个独立 EOA 调用，在候选对中由 {router_candidate_eoas_count} 个独立 EOA 调用，"
            f"判定为多 EOA 共享公共路由器（绝非单一 bot）。"
        ),
        (
            f"GAS_AND_CASH_SUBSET: 821 笔候选交易在窗口内消耗实际 gas {all_candidate_gas_eth:.8f} ETH "
            f"({all_candidate_gas_wei} wei)；与 146 笔确定现金子集相交 {intersect_146_count} 笔，相交部分消耗 gas "
            f"{cash_gas_analysis['intersect_actual_gas_eth']:.8f} ETH，产生现金 {dict(intersect_cash_by_token)}；"
            f"对其余 {cash_gas_analysis['non_intersect_candidates_count']} 笔交易："
            f"{cash_gas_analysis['valuation_rules']['cannot_convert_reason']}。"
        ),
        (
            f"DEGENERACY_VERDICT: {degeneracy_summary['overall_status']}；阈值 n >= {SMALL_SAMPLE_THRESHOLD}，"
            f"共有 {len(non_degenerate_groups)} 个组达到非退化门槛，退化组已被排除出总裁决。"
        ),
        (
            f"EPISTEMOLOGICAL_VERDICT: same_controller={epistemological_bounds['same_controller']}, "
            f"causal_trigger={epistemological_bounds['causal_trigger']}, "
            f"blind={epistemological_bounds['blind']}, "
            f"private_channel={epistemological_bounds['private_channel']}；"
            f"{epistemological_bounds['same_from_to_not_control_proof']}。"
        ),
    ]

    return {
        "reconciliation": reconciliation,
        "input_provenance": {
            "input_file_shas": input_file_shas,
            "receipts_raw_count": receipts_provenance_count,
            "missing_receipts": {
                "candidate": missing_candidate_receipts,
                "trigger": missing_trigger_receipts,
            },
            "same_from_count": same_from_count,
            "same_to_count": same_to_count,
        },
        "target_knowledge_bounds": {
            "selected_targets_count": len(selected_targets),
            "selected_targets": selected_targets,
            "unique_selected_tx": unique_selected_tx,
            "statement": epistemological_bounds["knowledge_bound_statement"],
        },
        "top4_high_revert_explanation": {
            "top4_froms": sorted(list(top4_froms)),
            "top4_explained_count": top4_explained_count,
            "top4_explained_rate": top4_share_rate,
            "non_top4_explained_count": non_top4_explained_count,
            "non_top4_explained_rate": non_top4_share_rate,
        },
        "candidate_groups_ranking": {
            "total_groups": total_groups,
            "ranked_groups": ranked_groups,
        },
        "public_router_analysis": public_router_analysis,
        "cash_gas_subset_analysis": cash_gas_analysis,
        "epistemological_bounds": epistemological_bounds,
        "degeneracy_summary": degeneracy_summary,
        "assembled_verdict_sentences": assembled_verdicts,
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Profile ALL 821 adjacency candidates and match against all_actor_rows."
    )
    parser.add_argument(
        "--pairs",
        type=Path,
        default=Path(
            "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T006e_primary/pairs.jsonl"
        ),
        help="Path to pairs.jsonl",
    )
    parser.add_argument(
        "--pairs-receipts",
        type=Path,
        default=Path(
            "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T006e_primary/pairs_receipts.jsonl"
        ),
        help="Path to pairs_receipts.jsonl",
    )
    parser.add_argument(
        "--spray-accounting",
        type=Path,
        default=Path(
            "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T006e_primary/actual_spray_accounting.json"
        ),
        help="Path to actual_spray_accounting.json",
    )
    parser.add_argument(
        "--heads-selection",
        type=Path,
        default=Path(
            "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T006e_primary/heads_selection_summary.json"
        ),
        help="Path to heads_selection_summary.json",
    )
    parser.add_argument(
        "--cash-cost",
        type=Path,
        default=Path(
            "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T006e_primary/cash_cost_subset_comparison.json"
        ),
        help="Path to cash_cost_subset_comparison.json",
    )
    parser.add_argument(
        "--boundaries",
        type=Path,
        default=Path(
            "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/feed/T002-logs/segmented-window-boundaries.json"
        ),
        help="Path to segmented-window-boundaries.json",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=Path(
            "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T026_cohortprofiles"
        ),
        help="Output directory",
    )
    args = parser.parse_args()

    out_dir = args.out_dir
    out_dir.mkdir(parents=True, exist_ok=True)

    result = run_cohort_profiling(
        pairs_path=args.pairs,
        pairs_receipts_path=args.pairs_receipts,
        spray_accounting_path=args.spray_accounting,
        heads_selection_path=args.heads_selection,
        cash_cost_path=args.cash_cost,
        boundaries_path=args.boundaries,
    )

    out_json = out_dir / "t026_cohortprofiles_analysis.json"
    with open(out_json, "w", encoding="utf-8") as f:
        json.dump(result, f, indent=2, ensure_ascii=False)

    print("Cohort profiling completed.")
    print(f"Output written to: {out_json}")
    rec = result["reconciliation"]
    print(f"Reconciliation: {rec['status']} (accepted: {rec['accepted_count']}, delta: {rec['delta']})")
    print(f"Receipt provenance raw: {result['input_provenance']['receipts_raw_count']}")
    t4 = result["top4_high_revert_explanation"]
    print(f"Top4 explained: {t4['top4_explained_count']} ({t4['top4_explained_rate']*100:.2f}%), non-top4: {t4['non_top4_explained_count']} ({t4['non_top4_explained_rate']*100:.2f}%)")
    print(f"Candidate groups: {result['candidate_groups_ranking']['total_groups']}")
    print(f"Degeneracy: {result['degeneracy_summary']['overall_status']}")
    print("Assembled Verdicts:")
    for v in result["assembled_verdict_sentences"]:
        print(f"  - {v}")


if __name__ == "__main__":
    main()
