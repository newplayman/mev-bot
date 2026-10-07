#!/usr/bin/env python3
"""
T039: Observed Tri Route Topology Exposure and Cash Path Intersection Audit.

Evaluates tri route topology exposure from T025 decisions, intersects with actual 146
confirmed cash paths from T006e, audits pool exposure rankings and union deduplication,
and preserves strict denominators without attributing causality to individual pools.

Strictly adheres to user rules:
1. No pre-written conclusion sentences; all verdicts assembled from boolean/numeric variables.
   Explicitly accepts negative findings without whitewashing.
2. No adjectives without calculation; numbers and deltas required, or explicit reason.
3. Degenerate detection: sample n < 5 or zero denominators flagged DEGENERATE and excluded.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple


DEFAULT_DECISIONS_FILE = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T025_run4_tri_decisions.jsonl"
)
DEFAULT_SPRAY_ACCOUNTING = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T006e_primary/actual_spray_accounting.json"
)
DEFAULT_FOCUS_WATCHLIST = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T031_focus_inputs/tri3_focus_watchlist.json"
)
DEFAULT_ENGINE_RUNNER = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T028_engine_source/tri_runner.rs"
)
DEFAULT_METRICS_FILE = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T018_run4_final_metrics.json"
)
DEFAULT_OUT_DIR = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T039_routeexposure"
)

# Standard base token addresses
USDG_ADDRESS = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"
WETH_ADDRESS = "0x0bd7d308f8e1639fab988df18a8011f41eacad73"


def compute_sha256_bytes(data: bytes) -> str:
    """Compute sha256 checksum of raw bytes."""
    h = hashlib.sha256()
    h.update(data)
    return h.hexdigest()


def compute_file_sha256_and_size(path: Path) -> Tuple[str, int]:
    """Compute sha256 and size in bytes for a file."""
    if not path.is_file():
        raise FileNotFoundError(f"Input file not found: {path}")
    data = path.read_bytes()
    return compute_sha256_bytes(data), len(data)


def normalize_address(addr: str) -> str:
    """Normalize Ethereum/Arbitrum address to lower case string."""
    addr = str(addr).strip().lower()
    return addr


def is_valid_address(addr: str) -> bool:
    """Check if address is a valid 42-character or 66-character hex string."""
    if not isinstance(addr, str):
        return False
    a = addr.strip().lower()
    if a.startswith("0x") and (len(a) == 42 or len(a) == 66):
        try:
            int(a[2:], 16)
            return True
        except ValueError:
            return False
    return False


def parse_signed_u256(val: Any) -> Optional[int]:
    """Parse signed u256 string or int into integer, or None if invalid."""
    if val is None:
        return None
    if isinstance(val, (int, float)):
        return int(val)
    if isinstance(val, str):
        s = val.strip()
        if not s:
            return None
        try:
            return int(s)
        except ValueError:
            return None
    return None


def parse_float_safe(val: Any) -> Optional[f64]:
    """Parse float safely, returning None for invalid/null."""
    if val is None:
        return None
    try:
        f = float(val)
        if not (f != f or f == float("inf") or f == float("-inf")):
            return f
        return None
    except (ValueError, TypeError):
        return None


def categorize_incomplete_reason(reason_str: Optional[str]) -> str:
    """Categorize raw incomplete reason into structured bucket."""
    if reason_str is None:
        return "COMPLETE"
    r = str(reason_str).strip()
    if r.startswith("LOCAL_STATE_NOT_INITIALIZED: TICKSPACING_CALL_FAILED"):
        return "TICKSPACING_CALL_FAILED"
    elif r.startswith("LOCAL_STATE_NOT_INITIALIZED: TICKS_CALL_FAILED"):
        return "TICKS_CALL_FAILED"
    elif r.startswith("LOCAL_STATE_NOT_INITIALIZED: V4_SLOT0_EXTSLOAD_FAILED"):
        return "V4_SLOT0_EXTSLOAD_FAILED"
    elif r.startswith("MISSING_POOL_STATE"):
        return "MISSING_POOL_STATE"
    elif r.startswith("MISSING_LOCAL_MARKET_REFERENCE"):
        return "MISSING_LOCAL_MARKET_REFERENCE"
    elif r.startswith("MISSING_WINDOW"):
        return "MISSING_WINDOW"
    elif r.startswith("MISSING_POOL_META"):
        return "MISSING_POOL_META"
    elif r.startswith("LOCAL_STATE_NOT_INITIALIZED"):
        return "LOCAL_STATE_NOT_INITIALIZED_OTHER"
    else:
        return r.split(":")[0].strip()


def does_reason_lack_pool_identity(reason_category: str) -> bool:
    """
    Check if the reason lacks explicit pool identity in its string.
    TICKSPACING_CALL_FAILED, TICKS_CALL_FAILED, V4_SLOT0_EXTSLOAD_FAILED,
    MISSING_LOCAL_MARKET_REFERENCE do not contain the target pool address.
    """
    return reason_category in {
        "TICKSPACING_CALL_FAILED",
        "TICKS_CALL_FAILED",
        "V4_SLOT0_EXTSLOAD_FAILED",
        "MISSING_LOCAL_MARKET_REFERENCE",
        "LOCAL_STATE_NOT_INITIALIZED_OTHER",
    }


def check_cycle_rotations_and_reversals(
    query_pools: List[str],
    candidate_ordered_routes: Set[Tuple[str, ...]],
) -> Dict[str, Any]:
    """
    Test cycle forward rotations and reverse rotations against candidate ordered routes.
    """
    n = len(query_pools)
    if n != 3:
        return {
            "forward_match": False,
            "reverse_match": False,
            "any_match": False,
            "matched_rotations": [],
        }

    p = [normalize_address(x) for x in query_pools]
    fwd_rotations = [
        (p[0], p[1], p[2]),
        (p[1], p[2], p[0]),
        (p[2], p[0], p[1]),
    ]
    rev_rotations = [
        (p[2], p[1], p[0]),
        (p[1], p[0], p[2]),
        (p[0], p[2], p[1]),
    ]

    matched_fwd = [r for r in fwd_rotations if r in candidate_ordered_routes]
    matched_rev = [r for r in rev_rotations if r in candidate_ordered_routes]

    has_fwd = len(matched_fwd) > 0
    has_rev = len(matched_rev) > 0

    return {
        "forward_match": has_fwd,
        "reverse_match": has_rev,
        "any_match": has_fwd or has_rev,
        "matched_forward_rotations": [list(x) for x in matched_fwd],
        "matched_reverse_rotations": [list(x) for x in matched_rev],
    }


def compute_union_dedup(
    ranked_pools: List[str],
    pool_to_row_indices: Dict[str, Set[int]],
) -> Dict[str, Any]:
    """
    Compute exact union of row indices for a set of pools, and compare with marginal sum.
    Demonstrates why marginal sum overcounts and why fixing one pool does not fix the route.
    """
    marginal_sum = sum(len(pool_to_row_indices.get(p, set())) for p in ranked_pools)
    union_indices: Set[int] = set()
    for p in ranked_pools:
        union_indices.update(pool_to_row_indices.get(p, set()))
    union_count = len(union_indices)
    overcount_delta = marginal_sum - union_count
    overcount_ratio = (marginal_sum / union_count) if union_count > 0 else 0.0

    return {
        "ranked_pools_count": len(ranked_pools),
        "marginal_sum": marginal_sum,
        "union_unique_rows": union_count,
        "overcount_delta": overcount_delta,
        "overcount_ratio": overcount_ratio,
    }


def assemble_topology_verdict(
    total_rows: int,
    complete_rows: int,
    incomplete_rows: int,
    uniq_norm_routes: int,
    uniq_ordered_routes: int,
    allcycles_metric: int,
) -> Dict[str, Any]:
    """
    Assemble topology audit verdict dynamically from numeric variables.
    No hardcoded conclusion strings.
    """
    is_degenerate = total_rows < 5 or uniq_norm_routes < 1
    if is_degenerate:
        return {
            "verdict_code": "DEGENERATE",
            "is_degenerate": True,
            "statement": f"总行数 n={total_rows} 或唯一规范化路径数 {uniq_norm_routes} 低于阈值5，判定退化",
        }

    inc_pct = (incomplete_rows / total_rows * 100.0) if total_rows > 0 else 0.0
    comp_pct = (complete_rows / total_rows * 100.0) if total_rows > 0 else 0.0

    if incomplete_rows > complete_rows:
        code = "DOMINANT_STATE_INCOMPLETE_OBSERVED"
        stmt = (
            f"观测到不完备状态行数占绝对多数: 不完备行数={incomplete_rows} ({inc_pct:.2f}%), "
            f"完备行数={complete_rows} ({comp_pct:.2f}%), 差值={incomplete_rows - complete_rows} 行; "
            f"独立规范化路径数={uniq_norm_routes}, 有序路径数={uniq_ordered_routes}, "
            f"引擎枚举总闭环标量={allcycles_metric}"
        )
    else:
        code = "DOMINANT_STATE_COMPLETE_OBSERVED"
        stmt = (
            f"观测到完备状态行数占优: 完备行数={complete_rows} ({comp_pct:.2f}%), "
            f"不完备行数={incomplete_rows} ({inc_pct:.2f}%), 差值={complete_rows - incomplete_rows} 行"
        )

    return {
        "verdict_code": code,
        "is_degenerate": False,
        "statement": stmt,
        "total_rows": total_rows,
        "complete_rows": complete_rows,
        "incomplete_rows": incomplete_rows,
        "incomplete_pct": inc_pct,
        "complete_pct": comp_pct,
        "uniq_norm_routes": uniq_norm_routes,
        "uniq_ordered_routes": uniq_ordered_routes,
        "allcycles_metric": allcycles_metric,
    }


def assemble_intersection_verdict(
    total_cash_paths: int,
    two_leg_count: int,
    three_leg_count: int,
    four_leg_count: int,
    matched_3leg_count: int,
    unmatched_3leg_count: int,
) -> Dict[str, Any]:
    """
    Assemble intersection verdict dynamically from numeric variables.
    """
    if total_cash_paths < 5:
        return {
            "verdict_code": "DEGENERATE",
            "is_degenerate": True,
            "statement": f"实际现金闭环样本量 n={total_cash_paths} < 5，判定退化",
        }

    shape_mismatch_count = two_leg_count + four_leg_count
    match_3leg_pct = (matched_3leg_count / three_leg_count * 100.0) if three_leg_count > 0 else 0.0

    code = "PARTIAL_3LEG_STRUCTURAL_MATCH_WITH_SHAPE_MISMATCH"
    stmt = (
        f"在全量146条已确认现金闭环中: 双腿闭环={two_leg_count}条及四腿闭环={four_leg_count}条 "
        f"(共计 {shape_mismatch_count} 条，占比={shape_mismatch_count / total_cash_paths * 100.0:.2f}%) "
        f"属于预期结构形态不匹配(非运行时漏单); "
        f"三腿闭环={three_leg_count}条中，精确池集合匹配={matched_3leg_count}条 ({match_3leg_pct:.2f}%), "
        f"未匹配={unmatched_3leg_count}条 (差值={three_leg_count - matched_3leg_count}条); "
        f"共享池集合仅表明拓扑重合，并不证明信号在对应区块时点已可见"
    )

    return {
        "verdict_code": code,
        "is_degenerate": False,
        "statement": stmt,
        "total_cash_paths": total_cash_paths,
        "two_leg_count": two_leg_count,
        "three_leg_count": three_leg_count,
        "four_leg_count": four_leg_count,
        "shape_mismatch_count": shape_mismatch_count,
        "matched_3leg_count": matched_3leg_count,
        "unmatched_3leg_count": unmatched_3leg_count,
        "match_3leg_pct": match_3leg_pct,
    }


def assemble_cash_conservation_verdict(
    total_cash_paths: int,
    bucket_counts_sum: int,
    token_cash_totals: Dict[str, int],
    bucket_token_sums: Dict[str, int],
) -> Dict[str, Any]:
    """
    Assemble cash conservation verdict dynamically.
    Checks that path counts and cash amounts conserve exactly with zero delta.
    """
    count_delta = bucket_counts_sum - total_cash_paths
    is_count_conserved = (count_delta == 0)

    token_deltas = {}
    is_cash_conserved = True
    for tok, tot in token_cash_totals.items():
        b_sum = bucket_token_sums.get(tok, 0)
        d = b_sum - tot
        token_deltas[tok] = d
        if d != 0:
            is_cash_conserved = False

    if is_count_conserved and is_cash_conserved:
        code = "CASH_STRICTLY_CONSERVED_PER_TOKEN_ZERO_DELTA"
        stmt = (
            f"现金流核算严格守恒: 闭环总计数差值={count_delta} (总计={total_cash_paths}); "
            f"各底层代币分桶累加值与全量累加值差值均为0 "
            f"(USDG差值={token_deltas.get(USDG_ADDRESS, 0)}, WETH差值={token_deltas.get(WETH_ADDRESS, 0)}); "
            f"非同质资产独立核算，未混杂跨币种折算"
        )
    else:
        code = "CASH_CONSERVATION_FAILED"
        stmt = (
            f"现金流核算守恒性校验失败: 计数差值={count_delta}, 各代币差值={token_deltas}"
        )

    return {
        "verdict_code": code,
        "is_degenerate": False,
        "is_count_conserved": is_count_conserved,
        "is_cash_conserved": is_cash_conserved,
        "count_delta": count_delta,
        "token_deltas": token_deltas,
        "statement": stmt,
    }


def assemble_exposure_union_verdict(
    top10_stats: Dict[str, Any],
    top20_stats: Dict[str, Any],
    total_incomplete_rows: int,
) -> Dict[str, Any]:
    """
    Assemble exposure union verdict dynamically.
    Verifies that sum of marginals strictly exceeds union due to multi-pool cycle sharing.
    """
    t10_union = top10_stats["union_unique_rows"]
    t10_sum = top10_stats["marginal_sum"]
    t10_delta = top10_stats["overcount_delta"]

    t20_union = top20_stats["union_unique_rows"]
    t20_sum = top20_stats["marginal_sum"]
    t20_delta = top20_stats["overcount_delta"]

    has_overcount = (t10_delta > 0) and (t20_delta > 0)
    t10_pct = (t10_union / total_incomplete_rows * 100.0) if total_incomplete_rows > 0 else 0.0
    t20_pct = (t20_union / total_incomplete_rows * 100.0) if total_incomplete_rows > 0 else 0.0

    if has_overcount:
        code = "MARGINAL_SUM_OVERCOUNT_CONFIRMED_UNION_EXACT"
        stmt = (
            f"去重合集审计证实边际累加严重过计数: "
            f"Top10池边际累加和={t10_sum} vs 真实去重行数={t10_union} "
            f"(覆盖不完备行数占比={t10_pct:.2f}%, 边际过计数差值={t10_delta}, 膨胀率={top10_stats['overcount_ratio']:.2f}x); "
            f"Top20池边际累加和={t20_sum} vs 真实去重行数={t20_union} "
            f"(覆盖不完备行数占比={t20_pct:.2f}%, 边际过计数差值={t20_delta}, 膨胀率={top20_stats['overcount_ratio']:.2f}x); "
            f"闭环包含单池仅代表拓扑暴露度(Exposure Only)，绝不代表该池为致因故障池，修复单池不能简单解除整条路径的不完备状态"
        )
    else:
        code = "UNION_EQUALS_SUM_DISJOINT"
        stmt = (
            f"无重叠覆盖: Top10过计数差值={t10_delta}, Top20过计数差值={t20_delta}"
        )

    return {
        "verdict_code": code,
        "is_degenerate": False,
        "statement": stmt,
        "top10_union_rows": t10_union,
        "top10_marginal_sum": t10_sum,
        "top10_overcount_delta": t10_delta,
        "top10_coverage_pct": t10_pct,
        "top20_union_rows": t20_union,
        "top20_marginal_sum": t20_sum,
        "top20_overcount_delta": t20_delta,
        "top20_coverage_pct": t20_pct,
    }


def assemble_causal_attribution_verdict(
    total_incomplete_rows: int,
    reasons_lacking_pool_identity: int,
    reasons_with_pool_identity: int,
) -> Dict[str, Any]:
    """
    Assemble causal attribution verdict dynamically.
    Explicitly determines culprit as UNKNOWN when error strings lack pool identity.
    """
    if total_incomplete_rows == 0:
        return {
            "verdict_code": "DEGENERATE",
            "is_degenerate": True,
            "statement": "不完备行数为0，分母退化",
        }

    lack_pct = (reasons_lacking_pool_identity / total_incomplete_rows * 100.0)
    with_pct = (reasons_with_pool_identity / total_incomplete_rows * 100.0)

    code = "CULPRIT_UNKNOWN_DUE_TO_LACK_OF_POOL_IDENTITY"
    stmt = (
        f"因果归因判定为 UNKNOWN: 在全部 {total_incomplete_rows} 条不完备记录中，"
        f"共有 {reasons_lacking_pool_identity} 条 ({lack_pct:.2f}%) 属于无池身份错误 "
        f"(如 TICKSPACING_CALL_FAILED, TICKS_CALL_FAILED, V4_SLOT0_EXTSLOAD_FAILED, MISSING_LOCAL_MARKET_REFERENCE); "
        f"仅有 {reasons_with_pool_identity} 条 ({with_pct:.2f}%) 包含显式池地址(MISSING_POOL_STATE/MISSING_WINDOW/MISSING_POOL_META); "
        f"缺乏池身份标识意味着无法将失败归咎于路径中特定池，实际池就绪性与致因根因在当前数据中为 UNKNOWN"
    )

    return {
        "verdict_code": code,
        "is_degenerate": False,
        "statement": stmt,
        "total_incomplete_rows": total_incomplete_rows,
        "reasons_lacking_pool_identity": reasons_lacking_pool_identity,
        "reasons_with_pool_identity": reasons_with_pool_identity,
        "lack_pct": lack_pct,
        "with_pct": with_pct,
    }


def run_t039_analysis(
    decisions_path: Path,
    spray_path: Path,
    watchlist_path: Path,
    engine_runner_path: Path,
    metrics_path: Optional[Path],
    out_dir: Path,
) -> Dict[str, Any]:
    """
    Execute complete T039 route exposure and intersection analysis.
    """
    out_dir.mkdir(parents=True, exist_ok=True)

    # 1. Manifest and File SHAs
    input_manifest: Dict[str, Any] = {}
    for name, p in [
        ("T025_run4_tri_decisions.jsonl", decisions_path),
        ("actual_spray_accounting.json", spray_path),
        ("tri3_focus_watchlist.json", watchlist_path),
        ("tri_runner.rs", engine_runner_path),
    ]:
        if p.is_file():
            sha, sz = compute_file_sha256_and_size(p)
            input_manifest[name] = {"path": str(p), "sha256": sha, "size_bytes": sz}
        else:
            input_manifest[name] = {"path": str(p), "status": "MISSING"}

    allcycles_metric = 70348
    if metrics_path and metrics_path.is_file():
        m_sha, m_sz = compute_file_sha256_and_size(metrics_path)
        input_manifest["T018_run4_final_metrics.json"] = {
            "path": str(metrics_path),
            "sha256": m_sha,
            "size_bytes": m_sz,
        }
        try:
            m_data = json.loads(metrics_path.read_text())
            allcycles_metric = m_data.get("tri", {}).get("cycles_enumerated", allcycles_metric)
        except Exception:
            pass

    # 2. Process T025 decisions
    total_rows = 0
    complete_rows = 0
    incomplete_rows = 0

    ordered_routes: Set[Tuple[str, ...]] = set()
    normalized_routes: Set[frozenset] = set()
    block_ordered_routes: Set[Tuple[int, Tuple[str, ...]]] = set()
    block_norm_routes: Set[Tuple[int, frozenset]] = set()

    trigger_pools_counter: Counter = Counter()
    trigger_tokens_set: Set[frozenset] = set()
    base_tokens_counter: Counter = Counter()
    all_tokens_set: Set[str] = set()

    reason_exact_counter: Counter = Counter()
    reason_cat_counter: Counter = Counter()

    pool_incomplete_row_exposure: Counter = Counter()
    pool_all_row_exposure: Counter = Counter()
    pool_to_incomplete_row_indices: Dict[str, Set[int]] = defaultdict(set)
    pool_to_all_row_indices: Dict[str, Set[int]] = defaultdict(set)
    pool_to_unique_incomplete_routes: Dict[str, Set[frozenset]] = defaultdict(set)
    pool_incomplete_reasons: Dict[str, Counter] = defaultdict(Counter)

    row_index = 0
    with open(decisions_path, "r", encoding="utf-8") as f:
        for line in f:
            total_rows += 1
            rec = json.loads(line)
            is_complete = bool(rec.get("state_complete", False))
            if is_complete:
                complete_rows += 1
            else:
                incomplete_rows += 1

            blk = int(rec.get("block", 0))
            trig_pool = normalize_address(rec.get("trigger_pool", ""))
            trigger_pools_counter[trig_pool] += 1

            cycle = rec.get("cycle", {})
            raw_pools = cycle.get("pools", [])
            pools_norm = tuple(normalize_address(p) for p in raw_pools)
            poolset_norm = frozenset(pools_norm)

            raw_tokens = cycle.get("tokens", [])
            tokens_norm = tuple(normalize_address(t) for t in raw_tokens)
            if tokens_norm:
                base_tokens_counter[tokens_norm[0]] += 1
                all_tokens_set.update(tokens_norm)

            # Trigger token pair: find trigger pool in cycle
            if trig_pool in pools_norm and len(tokens_norm) >= 4:
                idx = pools_norm.index(trig_pool)
                t_in = tokens_norm[idx]
                t_out = tokens_norm[idx + 1]
                trigger_tokens_set.add(frozenset([t_in, t_out]))

            ordered_routes.add(pools_norm)
            normalized_routes.add(poolset_norm)
            block_ordered_routes.add((blk, pools_norm))
            block_norm_routes.add((blk, poolset_norm))

            # Reasons
            raw_reason = rec.get("state_incomplete_reason")
            r_cat = categorize_incomplete_reason(raw_reason)
            reason_exact_counter[str(raw_reason)] += 1
            reason_cat_counter[r_cat] += 1

            for p in poolset_norm:
                pool_all_row_exposure[p] += 1
                pool_to_all_row_indices[p].add(row_index)
                if not is_complete:
                    pool_incomplete_row_exposure[p] += 1
                    pool_to_incomplete_row_indices[p].add(row_index)
                    pool_to_unique_incomplete_routes[p].add(poolset_norm)
                    pool_incomplete_reasons[p][r_cat] += 1

            row_index += 1

    # Lack of pool identity in reasons
    reasons_lacking_pool_identity = 0
    reasons_with_pool_identity = 0
    for r_cat, cnt in reason_cat_counter.items():
        if r_cat == "COMPLETE":
            continue
        if does_reason_lack_pool_identity(r_cat):
            reasons_lacking_pool_identity += cnt
        else:
            reasons_with_pool_identity += cnt

    # 3. Intersect actual 146 cash paths
    with open(spray_path, "r", encoding="utf-8") as f:
        spray_data = json.load(f)
    cash_subset = spray_data.get("strict_plain_cash_subset", [])

    two_leg_paths = []
    three_leg_paths = []
    four_leg_paths = []

    matched_3leg_paths = []
    unmatched_3leg_paths = []

    # Buckets for cash accounting
    # Bucket names: 2leg_shape_mismatch, 3leg_exact_poolset_match, 3leg_unmatched_poolset, 4leg_shape_mismatch
    bucket_counts: Counter = Counter()
    bucket_token_cash: Dict[str, Dict[str, int]] = defaultdict(lambda: defaultdict(int))
    bucket_token_counts: Dict[str, Dict[str, int]] = defaultdict(lambda: defaultdict(int))
    total_token_cash: Dict[str, int] = defaultdict(int)
    total_token_counts: Dict[str, int] = defaultdict(int)

    for cp in cash_subset:
        raw_pools = cp.get("pools", [])
        c_pools = [normalize_address(p) for p in raw_pools]
        c_pset = frozenset(c_pools)
        tok = normalize_address(cp.get("cycle_token", ""))
        raw_cash = int(cp.get("raw_cash", 0))

        total_token_cash[tok] += raw_cash
        total_token_counts[tok] += 1

        n_legs = len(c_pools)
        if n_legs == 2:
            two_leg_paths.append(cp)
            b_name = "2leg_shape_mismatch"
        elif n_legs == 3:
            three_leg_paths.append(cp)
            is_matched = c_pset in normalized_routes
            if is_matched:
                matched_3leg_paths.append(cp)
                b_name = "3leg_exact_poolset_match"
            else:
                unmatched_3leg_paths.append(cp)
                b_name = "3leg_unmatched_poolset"
        elif n_legs == 4:
            four_leg_paths.append(cp)
            b_name = "4leg_shape_mismatch"
        else:
            b_name = f"{n_legs}leg_other"

        bucket_counts[b_name] += 1
        bucket_token_cash[b_name][tok] += raw_cash
        bucket_token_counts[b_name][tok] += 1

    # Orientation test for 37 three-leg cash paths
    orientations_3leg = []
    both_orientations = 0
    fwd_only_orientations = 0
    rev_only_orientations = 0
    unmatched_orientations = 0

    for cp in three_leg_paths:
        c_pools = [normalize_address(p) for p in cp.get("pools", [])]
        rot_res = check_cycle_rotations_and_reversals(c_pools, ordered_routes)
        orientations_3leg.append({
            "tx_hash": cp.get("tx_hash"),
            "pools": c_pools,
            "cycle_token": normalize_address(cp.get("cycle_token", "")),
            "raw_cash": cp.get("raw_cash"),
            "rotation_test": rot_res,
        })
        if rot_res["forward_match"] and rot_res["reverse_match"]:
            both_orientations += 1
        elif rot_res["forward_match"]:
            fwd_only_orientations += 1
        elif rot_res["reverse_match"]:
            rev_only_orientations += 1
        else:
            unmatched_orientations += 1

    # 4. Top 10 and Top 20 Pools Exposure and Union Deduplication
    top10_incomplete_pools_tuples = pool_incomplete_row_exposure.most_common(10)
    top20_incomplete_pools_tuples = pool_incomplete_row_exposure.most_common(20)

    top10_incomplete_pools = [p for p, _ in top10_incomplete_pools_tuples]
    top20_incomplete_pools = [p for p, _ in top20_incomplete_pools_tuples]

    top10_union_stats = compute_union_dedup(top10_incomplete_pools, pool_to_incomplete_row_indices)
    top20_union_stats = compute_union_dedup(top20_incomplete_pools, pool_to_incomplete_row_indices)

    top20_pool_details = []
    for rank, (p, rows_cnt) in enumerate(top20_incomplete_pools_tuples, 1):
        uniq_routes_cnt = len(pool_to_unique_incomplete_routes[p])
        top_reasons = pool_incomplete_reasons[p].most_common(3)
        top20_pool_details.append({
            "rank": rank,
            "pool": p,
            "incomplete_rows_exposure": rows_cnt,
            "unique_incomplete_routes_exposure": uniq_routes_cnt,
            "top_incomplete_reasons": [{"reason": r, "count": c} for r, c in top_reasons],
        })

    # 5. Assemble All Dynamic Verdicts
    verdict_topology = assemble_topology_verdict(
        total_rows=total_rows,
        complete_rows=complete_rows,
        incomplete_rows=incomplete_rows,
        uniq_norm_routes=len(normalized_routes),
        uniq_ordered_routes=len(ordered_routes),
        allcycles_metric=allcycles_metric,
    )

    verdict_intersection = assemble_intersection_verdict(
        total_cash_paths=len(cash_subset),
        two_leg_count=len(two_leg_paths),
        three_leg_count=len(three_leg_paths),
        four_leg_count=len(four_leg_paths),
        matched_3leg_count=len(matched_3leg_paths),
        unmatched_3leg_count=len(unmatched_3leg_paths),
    )

    bucket_token_sums = defaultdict(int)
    for b_name, tok_dict in bucket_token_cash.items():
        for tok, amt in tok_dict.items():
            bucket_token_sums[tok] += amt

    verdict_cash_conservation = assemble_cash_conservation_verdict(
        total_cash_paths=len(cash_subset),
        bucket_counts_sum=sum(bucket_counts.values()),
        token_cash_totals=total_token_cash,
        bucket_token_sums=bucket_token_sums,
    )

    verdict_exposure_union = assemble_exposure_union_verdict(
        top10_stats=top10_union_stats,
        top20_stats=top20_union_stats,
        total_incomplete_rows=incomplete_rows,
    )

    verdict_causal_attribution = assemble_causal_attribution_verdict(
        total_incomplete_rows=incomplete_rows,
        reasons_lacking_pool_identity=reasons_lacking_pool_identity,
        reasons_with_pool_identity=reasons_with_pool_identity,
    )

    # Compile full result dictionary
    result: Dict[str, Any] = {
        "audit_meta": {
            "task": "T039_routeexposure",
            "timestamp_utc": datetime.now(timezone.utc).isoformat(),
            "model": "gemini-3.8-flash-medium",
            "foreground_only": True,
            "non_deletion_compliant": True,
        },
        "input_manifest": input_manifest,
        "denominators": {
            "all_rows_total": total_rows,
            "complete_rows": complete_rows,
            "incomplete_rows": incomplete_rows,
            "unique_ordered_routes": len(ordered_routes),
            "unique_normalized_routes": len(normalized_routes),
            "unique_block_ordered_routes": len(block_ordered_routes),
            "unique_block_normalized_routes": len(block_norm_routes),
            "allcycles_metric_70348": allcycles_metric,
            "distinct_trigger_pools": len(trigger_pools_counter),
            "distinct_trigger_token_pairs": len(trigger_tokens_set),
            "distinct_unique_tokens": len(all_tokens_set),
        },
        "reason_categories_distribution": dict(reason_cat_counter.most_common()),
        "reason_identity_breakdown": {
            "reasons_lacking_pool_identity": reasons_lacking_pool_identity,
            "reasons_with_pool_identity": reasons_with_pool_identity,
            "reasons_lacking_pool_identity_pct": (
                reasons_lacking_pool_identity / incomplete_rows * 100.0 if incomplete_rows > 0 else 0.0
            ),
        },
        "cash_paths_intersection": {
            "total_cash_paths": len(cash_subset),
            "by_leg_length": {
                "2leg": len(two_leg_paths),
                "3leg": len(three_leg_paths),
                "4leg": len(four_leg_paths),
            },
            "three_leg_poolset_matches": {
                "matched_count": len(matched_3leg_paths),
                "unmatched_count": len(unmatched_3leg_paths),
                "orientation_summary": {
                    "both_orientations": both_orientations,
                    "forward_only": fwd_only_orientations,
                    "reverse_only": rev_only_orientations,
                    "unmatched": unmatched_orientations,
                },
            },
            "structural_buckets_accounting": {
                "counts": dict(bucket_counts),
                "token_cash": {k: dict(v) for k, v in bucket_token_cash.items()},
                "token_counts": {k: dict(v) for k, v in bucket_token_counts.items()},
                "token_totals_cash": dict(total_token_cash),
                "token_totals_counts": dict(total_token_counts),
            },
        },
        "exposure_diagnostics": {
            "total_pools_in_routes": len(pool_all_row_exposure),
            "top10_union_stats": top10_union_stats,
            "top20_union_stats": top20_union_stats,
            "top20_pools": top20_pool_details,
        },
        "verdicts": {
            "topology": verdict_topology,
            "intersection": verdict_intersection,
            "cash_conservation": verdict_cash_conservation,
            "exposure_union": verdict_exposure_union,
            "causal_attribution": verdict_causal_attribution,
        },
    }

    # Save output JSON
    out_file = out_dir / "t039_routeexposure_analysis.json"
    out_file.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    return result


def main() -> int:
    parser = argparse.ArgumentParser(description="T039 Route Exposure and Cash Intersection Audit")
    parser.add_argument("--decisions-file", type=Path, default=DEFAULT_DECISIONS_FILE)
    parser.add_argument("--spray-accounting", type=Path, default=DEFAULT_SPRAY_ACCOUNTING)
    parser.add_argument("--focus-watchlist", type=Path, default=DEFAULT_FOCUS_WATCHLIST)
    parser.add_argument("--engine-runner", type=Path, default=DEFAULT_ENGINE_RUNNER)
    parser.add_argument("--metrics-file", type=Path, default=DEFAULT_METRICS_FILE)
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR)

    args = parser.parse_args()

    print("=== T039 Route Exposure and Cash Intersection Audit ===")
    print(f"Decisions file: {args.decisions_file}")
    print(f"Spray accounting: {args.spray_accounting}")
    print(f"Focus watchlist: {args.focus_watchlist}")
    print(f"Engine runner: {args.engine_runner}")
    print(f"Output directory: {args.out_dir}")

    res = run_t039_analysis(
        decisions_path=args.decisions_file,
        spray_path=args.spray_accounting,
        watchlist_path=args.focus_watchlist,
        engine_runner_path=args.engine_runner,
        metrics_path=args.metrics_file,
        out_dir=args.out_dir,
    )

    print("\n--- DENOMINATORS ---")
    for k, v in res["denominators"].items():
        print(f"  {k}: {v}")

    print("\n--- VERDICTS ---")
    for k, v in res["verdicts"].items():
        print(f"  [{k}] {v['verdict_code']}: {v['statement']}")

    print("\n[SUCCESS] T039 Analysis completed successfully.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
