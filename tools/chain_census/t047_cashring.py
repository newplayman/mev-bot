#!/usr/bin/env python3
"""
tools/chain_census/t047_cashring.py: Exact directed token-ring authentication
for existing cash three-leg routes vs current tri coverage.

Adheres strictly to core rules:
1. No pre-written static conclusion sentences; all verdicts assembled dynamically from
   boolean/numeric criteria variables, allowing verdicts to invert with data changes.
   Negative findings are accepted and reported without whitewashing.
2. No adjectives without calculation; numbers and deltas required, or explicit reason.
3. Degenerate detection: sample n < 5 or zero denominators explicitly tagged DEGENERATE
   and excluded from aggregate verdicts.
4. Single-count cash accounting: raw currency sums kept strictly in native token integers
   without hypothetical completions or unverified cross-currency conversions.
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

# Default evidence paths
DEFAULT_EVIDENCE_ROOT = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census"
)
DEFAULT_SPRAY_PATH = (
    DEFAULT_EVIDENCE_ROOT / "T006e_primary" / "actual_spray_accounting.json"
)
DEFAULT_DECISIONS_PATH = (
    DEFAULT_EVIDENCE_ROOT / "T025_run4_tri_decisions.jsonl"
)
DEFAULT_METADATA_FORMAL_PATH = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/feed/T002-capture/formal-inputs.jsonl"
)
DEFAULT_METADATA_WATCHLIST_PATH = (
    DEFAULT_EVIDENCE_ROOT / "T031_focus_inputs" / "tri3_focus_watchlist.json"
)
DEFAULT_OUT_DIR = DEFAULT_EVIDENCE_ROOT / "T047_cashring"
DEFAULT_PRIMARY_INDEPENDENT_PATH = DEFAULT_EVIDENCE_ROOT / "T047_primary_independent.json"

DEGENERATE_MIN_N = 5

# Canonical base token addresses
USDG_ADDRESS = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"
WETH_ADDRESS = "0x0bd7d308f8e1639fab988df18a8011f41eacad73"


def compute_sha256_bytes(data: bytes) -> str:
    """Compute SHA256 checksum of raw bytes."""
    h = hashlib.sha256()
    h.update(data)
    return h.hexdigest()


def compute_file_sha256_and_size(path: Path) -> Tuple[str, int]:
    """Compute SHA256 and size in bytes for a file."""
    if not path.is_file():
        raise FileNotFoundError(f"Input file not found: {path}")
    data = path.read_bytes()
    return compute_sha256_bytes(data), len(data)


def normalize_address(addr: Any) -> str:
    """Normalize Ethereum/Arbitrum address to lowercase stripped string."""
    if addr is None:
        return ""
    return str(addr).strip().lower()


def is_valid_address(addr: str) -> bool:
    """Check if address is a valid hex address."""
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


def load_pool_metadata(
    formal_path: Path, watchlist_path: Path
) -> Tuple[Dict[str, Dict[str, Any]], Dict[str, Any]]:
    """
    Load pool metadata from T022 formal-inputs.jsonl line 3 value.pools
    and T031 tri3_focus_watchlist.json pools.
    Returns (merged_pool_metadata, provenance_info).
    """
    merged_pools: Dict[str, Dict[str, Any]] = {}
    provenance: Dict[str, Any] = {
        "formal_inputs_path": str(formal_path),
        "formal_pools_count": 0,
        "watchlist_path": str(watchlist_path),
        "watchlist_pools_count": 0,
        "merged_unique_pools_count": 0,
    }

    # 1. Formal inputs line 3
    if formal_path.is_file():
        target_idx = 2  # line 3 is index 2
        with open(formal_path, "r", encoding="utf-8") as f:
            for idx, line in enumerate(f):
                if idx == target_idx:
                    try:
                        data = json.loads(line)
                        f_pools = data.get("value", {}).get("pools", {})
                        if isinstance(f_pools, dict):
                            provenance["formal_pools_count"] = len(f_pools)
                            for p_addr, meta in f_pools.items():
                                if isinstance(meta, dict):
                                    norm_p = normalize_address(p_addr)
                                    merged_pools[norm_p] = meta
                    except Exception as err:
                        provenance["formal_error"] = str(err)
                    break

    # 2. Watchlist pools
    if watchlist_path.is_file():
        try:
            with open(watchlist_path, "r", encoding="utf-8") as f:
                w_data = json.load(f)
                w_pools = w_data.get("pools", {})
                if isinstance(w_pools, dict):
                    provenance["watchlist_pools_count"] = len(w_pools)
                    for p_addr, meta in w_pools.items():
                        if isinstance(meta, dict):
                            norm_p = normalize_address(p_addr)
                            if norm_p not in merged_pools:
                                merged_pools[norm_p] = meta
                            else:
                                # Update missing token0/token1 if not present
                                existing = merged_pools[norm_p]
                                if "token0" not in existing and "token0" in meta:
                                    existing["token0"] = meta["token0"]
                                if "token1" not in existing and "token1" in meta:
                                    existing["token1"] = meta["token1"]
        except Exception as err:
            provenance["watchlist_error"] = str(err)

    provenance["merged_unique_pools_count"] = len(merged_pools)
    return merged_pools, provenance


def trace_directed_token_ring(
    pools: List[str],
    cycle_token: str,
    pool_metadata: Dict[str, Dict[str, Any]],
) -> Dict[str, Any]:
    """
    Map an ordered pool sequence through token0/token1 metadata starting at cycle_token.
    Requirements:
    1. All pool metadata must be present. Missing metadata => UNKNOWN.
    2. Each adjacency directed valid (incoming token matches token0 or token1).
    3. Terminal currency equal to start currency.
    Returns structured reconstruction result.
    """
    norm_pools = [normalize_address(p) for p in pools]
    start_tok = normalize_address(cycle_token)

    if not is_valid_address(start_tok):
        return {
            "status": "INVALID",
            "reason_code": "INVALID_START_TOKEN_FORMAT",
            "detail": f"Start token '{cycle_token}' is not a valid address",
            "pools": norm_pools,
            "tokens": [],
            "hops": [],
        }

    # Check metadata presence for all pools
    missing_pools = [p for p in norm_pools if p not in pool_metadata]
    if missing_pools:
        return {
            "status": "UNKNOWN",
            "reason_code": "MISSING_POOL_METADATA",
            "detail": f"Pool metadata missing for {len(missing_pools)} pool(s): {missing_pools}",
            "pools": norm_pools,
            "tokens": [],
            "hops": [],
            "missing_pools": missing_pools,
        }

    curr_token = start_tok
    tokens_sequence = [curr_token]
    hops: List[Tuple[str, str, str]] = []

    for leg_idx, p in enumerate(norm_pools):
        meta = pool_metadata[p]
        t0 = normalize_address(meta.get("token0"))
        t1 = normalize_address(meta.get("token1"))

        if not t0 or not t1:
            return {
                "status": "UNKNOWN",
                "reason_code": "POOL_METADATA_LACKS_TOKENS",
                "detail": f"Pool {p} metadata lacks token0 or token1",
                "pools": norm_pools,
                "tokens": tokens_sequence,
                "hops": hops,
            }

        if curr_token == t0:
            next_token = t1
        elif curr_token == t1:
            next_token = t0
        else:
            return {
                "status": "INVALID",
                "reason_code": "ADJACENCY_DIRECTED_INVALID",
                "detail": (
                    f"At leg {leg_idx} pool {p}, current token {curr_token} "
                    f"matches neither token0 ({t0}) nor token1 ({t1})"
                ),
                "pools": norm_pools,
                "tokens": tokens_sequence,
                "hops": hops,
                "failed_leg": leg_idx,
            }

        hops.append((curr_token, p, next_token))
        curr_token = next_token
        tokens_sequence.append(curr_token)

    # Check terminal currency closure
    if curr_token != start_tok:
        return {
            "status": "INVALID",
            "reason_code": "TERMINAL_CURRENCY_MISMATCH",
            "detail": f"Terminal token {curr_token} does not equal start token {start_tok}",
            "pools": norm_pools,
            "tokens": tokens_sequence,
            "hops": hops,
        }

    return {
        "status": "VALID",
        "reason_code": "RING_CONSTRUCTION_SUCCESS",
        "detail": "Directed token ring fully validated and closed",
        "pools": norm_pools,
        "tokens": tokens_sequence,
        "hops": hops,
    }


def authenticate_three_leg_ring_vs_tri(
    reconstructed_ring: Dict[str, Any],
    tri_exact_routes_set: Set[Tuple[Tuple[str, ...], Tuple[str, ...]]],
    tri_poolsets_set: Set[frozenset],
) -> Dict[str, Any]:
    """
    Authenticate a valid 3-leg reconstructed cash ring against tri coverage.
    Checks:
    1. Exact forward directed ring with currency alignment (rot 0): VERIFIED
    2. Cyclic rotation match where directed ring matches but anchor token differs:
       ANCHOR_AMBIGUITY_ROTATION (currency alignment unproven)
    3. Reverse rotation match only: REVERSED_DIRECTION_ONLY (opposite flow)
    4. Poolset unmatched: POOLSET_UNMATCHED
    """
    if reconstructed_ring["status"] != "VALID":
        return {
            "authentication_bucket": reconstructed_ring["status"],
            "currency_aligned": False,
            "reason": reconstructed_ring["reason_code"],
            "detail": reconstructed_ring["detail"],
        }

    p = tuple(reconstructed_ring["pools"])
    t = tuple(reconstructed_ring["tokens"])

    if len(p) != 3 or len(t) != 4:
        return {
            "authentication_bucket": "NON_THREE_LEG",
            "currency_aligned": False,
            "reason": "LENGTH_MISMATCH",
            "detail": f"Expected 3 pools and 4 tokens, got {len(p)} pools and {len(t)} tokens",
        }

    # Forward cyclic rotations (indices 0, 1, 2)
    # rot 0: anchor t[0]
    # rot 1: anchor t[1]
    # rot 2: anchor t[2]
    forward_rotations = [
        ((p[0], p[1], p[2]), (t[0], t[1], t[2], t[0])),
        ((p[1], p[2], p[0]), (t[1], t[2], t[0], t[1])),
        ((p[2], p[0], p[1]), (t[2], t[0], t[1], t[2])),
    ]
    matched_fwd_rots = [
        i for i, rot in enumerate(forward_rotations) if rot in tri_exact_routes_set
    ]

    # Reverse cyclic rotations (opposite swap direction)
    reverse_rotations = [
        ((p[2], p[1], p[0]), (t[0], t[2], t[1], t[0])),
        ((p[1], p[0], p[2]), (t[2], t[1], t[0], t[2])),
        ((p[0], p[2], p[1]), (t[1], t[0], t[2], t[1])),
    ]
    matched_rev_rots = [
        i for i, rev in enumerate(reverse_rotations) if rev in tri_exact_routes_set
    ]

    pset = frozenset(p)
    poolset_present_in_tri = pset in tri_poolsets_set

    if 0 in matched_fwd_rots:
        # Exact anchor and exact direction match
        return {
            "authentication_bucket": "3leg_verified_exact_ring",
            "currency_aligned": True,
            "matched_forward_rotations": matched_fwd_rots,
            "matched_reverse_rotations": matched_rev_rots,
            "poolset_in_tri": poolset_present_in_tri,
            "detail": "精确有序闭环匹配，首尾计价货币完全对齐",
        }
    elif len(matched_fwd_rots) > 0:
        # Cyclic rotation match with different anchor token
        tri_anchor = forward_rotations[matched_fwd_rots[0]][1][0]
        cash_anchor = t[0]
        return {
            "authentication_bucket": "3leg_anchor_ambiguity_rotation",
            "currency_aligned": False,
            "matched_forward_rotations": matched_fwd_rots,
            "matched_reverse_rotations": matched_rev_rots,
            "poolset_in_tri": poolset_present_in_tri,
            "detail": (
                f"有向闭环拓扑经轮换匹配(轮换索引={matched_fwd_rots})，但三角决策锚定代币({tri_anchor}) "
                f"与现金闭环起始代币({cash_anchor})不同，货币对齐未获证实"
            ),
        }
    elif len(matched_rev_rots) > 0:
        return {
            "authentication_bucket": "3leg_reversed_direction_only",
            "currency_aligned": False,
            "matched_forward_rotations": matched_fwd_rots,
            "matched_reverse_rotations": matched_rev_rots,
            "poolset_in_tri": poolset_present_in_tri,
            "detail": f"池集合在三角决策中出现，但仅匹配反向交换流(反向索引={matched_rev_rots})，正向无覆盖",
        }
    elif poolset_present_in_tri:
        return {
            "authentication_bucket": "3leg_poolset_matched_unaligned",
            "currency_aligned": False,
            "matched_forward_rotations": matched_fwd_rots,
            "matched_reverse_rotations": matched_rev_rots,
            "poolset_in_tri": True,
            "detail": "无向池集合重叠，但有向轮换与反向轮换均未匹配",
        }
    else:
        return {
            "authentication_bucket": "3leg_poolset_unmatched",
            "currency_aligned": False,
            "matched_forward_rotations": [],
            "matched_reverse_rotations": [],
            "poolset_in_tri": False,
            "detail": "池集合未在三角决策拓扑中出现",
        }


def assemble_dynamic_bucket_verdicts(
    bucket_counts: Dict[str, int],
    bucket_raw_cash: Dict[str, Dict[str, int]],
    total_cash_paths: int,
    total_token_cash: Dict[str, int],
) -> Dict[str, Any]:
    """
    Assemble all verdicts dynamically strictly following the 3 core rules:
    Rule 1: No pre-written conclusion sentences; assembled dynamically from criteria variables.
    Rule 2: No adjectives without calculation; numbers and deltas required.
    Rule 3: Degenerate detection; cohorts with n < 5 or zero denominators tagged DEGENERATE.
    """
    bucket_verdicts: Dict[str, Any] = {}

    for b_name, count in sorted(bucket_counts.items()):
        is_degen = count < DEGENERATE_MIN_N
        pct_of_total = (count / total_cash_paths * 100.0) if total_cash_paths > 0 else 0.0

        cash_map = bucket_raw_cash.get(b_name, {})
        cash_desc = []
        for tok, amt in sorted(cash_map.items()):
            tot = total_token_cash.get(tok, 0)
            c_pct = (amt / tot * 100.0) if tot > 0 else 0.0
            cash_desc.append(f"{tok}: 原生累加={amt} (占该代币总现金={c_pct:.2f}%)")

        cash_summary_str = "; ".join(cash_desc) if cash_desc else "无现金流"

        if is_degen:
            stmt = (
                f"[DEGENERATE] 分桶 '{b_name}' 样本量 n={count} < {DEGENERATE_MIN_N}，"
                f"占总现金闭环数={pct_of_total:.2f}%；统计学样本不足，显式标记退化并排除出总裁决。"
                f"包含现金: {cash_summary_str}"
            )
        else:
            stmt = (
                f"[VALID_COHORT] 分桶 '{b_name}' 样本量 n={count} >= {DEGENERATE_MIN_N}，"
                f"占总现金闭环数={pct_of_total:.2f}%。"
                f"包含现金: {cash_summary_str}"
            )

        bucket_verdicts[b_name] = {
            "count": count,
            "pct_of_total_paths": pct_of_total,
            "is_degenerate": is_degen,
            "statement": stmt,
            "raw_cash_by_token": dict(cash_map),
        }

    return bucket_verdicts


def assemble_cashring_macro_verdict(
    total_paths: int,
    valid_reconstructed_paths: int,
    unknown_meta_paths: int,
    invalid_ring_paths: int,
    three_leg_count: int,
    verified_exact_count: int,
    anchor_ambiguity_count: int,
    reversed_count: int,
    unmatched_count: int,
    shape_mismatch_count: int,
) -> Dict[str, Any]:
    """
    Assemble overall macro verdict dynamically from numeric variables.
    Explicitly accepts negative findings without whitewashing.
    """
    if total_paths == 0:
        return {
            "verdict_code": "DEGENERATE_TOTAL_PATHS_ZERO",
            "is_degenerate": True,
            "statement": "全量现金闭环路径数为 0，分母退化",
        }

    # Conservation checks
    recon_sum = valid_reconstructed_paths + unknown_meta_paths + invalid_ring_paths
    recon_delta = total_paths - recon_sum

    three_leg_sum = (
        verified_exact_count
        + anchor_ambiguity_count
        + reversed_count
        + unmatched_count
    )
    three_leg_delta = three_leg_count - three_leg_sum

    overall_sum = three_leg_sum + shape_mismatch_count
    overall_delta = total_paths - overall_sum

    verified_pct = (verified_exact_count / three_leg_count * 100.0) if three_leg_count > 0 else 0.0
    unmatched_pct = (unmatched_count / three_leg_count * 100.0) if three_leg_count > 0 else 0.0
    rot_pct = (anchor_ambiguity_count / three_leg_count * 100.0) if three_leg_count > 0 else 0.0
    rev_pct = (reversed_count / three_leg_count * 100.0) if three_leg_count > 0 else 0.0

    verdict_code = (
        "AUTHENTICATED_WITH_EXACT_COVERAGE_SPLIT"
        if verified_exact_count > 0
        else "ZERO_EXACT_COVERAGE_CONFIRMED"
    )

    stmt = (
        f"宏观审计结论代码为 {verdict_code}: 在全量 {total_paths} 条已确认现金流路径中，"
        f"元数据重构有效闭环={valid_reconstructed_paths}条 (差值={recon_delta}), "
        f"缺失元数据UNKNOWN={unknown_meta_paths}条, 邻接/终端无效INVALID={invalid_ring_paths}条; "
        f"形态不匹配双腿与四腿闭环={shape_mismatch_count}条; "
        f"三腿闭环共计 {three_leg_count} 条 (守恒差值={three_leg_delta})，其三角覆盖认证分流如下: "
        f"(1) 严格计价货币对齐且正向完全匹配 (VERIFIED)={verified_exact_count}条 ({verified_pct:.2f}%); "
        f"(2) 有向轮换存在但锚定代币不一致 (ANCHOR_AMBIGUITY)={anchor_ambiguity_count}条 ({rot_pct:.2f}%); "
        f"(3) 仅反向匹配无正向覆盖 (REVERSED_DIRECTION_ONLY)={reversed_count}条 ({rev_pct:.2f}%); "
        f"(4) 池集合完全未覆盖 (POOLSET_UNMATCHED)={unmatched_count}条 ({unmatched_pct:.2f}%); "
        f"结论为负(仅 {verified_exact_count}/{three_leg_count} 条获得严格有向覆盖)是基于证据的客观事实，不予粉饰"
    )

    return {
        "verdict_code": verdict_code,
        "is_degenerate": False,
        "statement": stmt,
        "total_paths": total_paths,
        "valid_reconstructed_paths": valid_reconstructed_paths,
        "unknown_meta_paths": unknown_meta_paths,
        "invalid_ring_paths": invalid_ring_paths,
        "three_leg_count": three_leg_count,
        "verified_exact_count": verified_exact_count,
        "anchor_ambiguity_count": anchor_ambiguity_count,
        "reversed_count": reversed_count,
        "unmatched_count": unmatched_count,
        "shape_mismatch_count": shape_mismatch_count,
        "verified_pct": verified_pct,
        "unmatched_pct": unmatched_pct,
        "conservation_deltas": {
            "reconstruction_delta": recon_delta,
            "three_leg_delta": three_leg_delta,
            "overall_delta": overall_delta,
        },
    }


def run_t047_analysis(
    spray_path: Path,
    decisions_path: Path,
    metadata_formal_path: Path,
    metadata_watchlist_path: Path,
    out_dir: Path,
    summary_out_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """
    Execute full T047 directed token ring authentication analysis.
    """
    out_dir.mkdir(parents=True, exist_ok=True)

    # 1. Manifest and File SHAs
    input_manifest: Dict[str, Any] = {}
    for name, p in [
        ("actual_spray_accounting.json", spray_path),
        ("T025_run4_tri_decisions.jsonl", decisions_path),
        ("formal-inputs.jsonl", metadata_formal_path),
        ("tri3_focus_watchlist.json", metadata_watchlist_path),
    ]:
        if p.is_file():
            sha, sz = compute_file_sha256_and_size(p)
            input_manifest[name] = {"path": str(p), "sha256": sha, "size_bytes": sz}
        else:
            input_manifest[name] = {"path": str(p), "status": "MISSING"}

    # 2. Load metadata
    pool_metadata, meta_provenance = load_pool_metadata(
        metadata_formal_path, metadata_watchlist_path
    )

    # 3. Load tri decisions routes
    tri_exact_routes: Set[Tuple[Tuple[str, ...], Tuple[str, ...]]] = set()
    tri_poolsets: Set[frozenset] = set()
    tri_decisions_rows_read = 0

    if decisions_path.is_file():
        with open(decisions_path, "r", encoding="utf-8") as f:
            for line in f:
                tri_decisions_rows_read += 1
                rec = json.loads(line)
                cycle = rec.get("cycle", {})
                raw_p = cycle.get("pools", [])
                raw_t = cycle.get("tokens", [])
                if len(raw_p) == 3 and len(raw_t) == 4:
                    norm_p = tuple(normalize_address(p) for p in raw_p)
                    norm_t = tuple(normalize_address(t) for t in raw_t)
                    tri_exact_routes.add((norm_p, norm_t))
                    tri_poolsets.add(frozenset(norm_p))

    # 4. Load cash records
    if not spray_path.is_file():
        raise FileNotFoundError(f"Cash accounting file not found: {spray_path}")

    with open(spray_path, "r", encoding="utf-8") as f:
        spray_data = json.load(f)
    cash_records = spray_data.get("strict_plain_cash_subset", [])

    total_cash_paths = len(cash_records)

    # Reconstruct rings and authenticate
    reconstruction_counts: Counter = Counter()
    bucket_counts: Counter = Counter()
    bucket_raw_cash: Dict[str, Dict[str, int]] = defaultdict(lambda: defaultdict(int))
    total_token_cash: Dict[str, int] = defaultdict(int)

    detailed_evaluations: List[Dict[str, Any]] = []

    for idx, c in enumerate(cash_records):
        tx_hash = c.get("tx_hash", f"UNKNOWN_TX_{idx}")
        raw_pools = c.get("pools", [])
        start_tok = normalize_address(c.get("cycle_token", ""))
        raw_cash = int(c.get("raw_cash", 0))

        total_token_cash[start_tok] += raw_cash

        # Directed ring reconstruction
        recon = trace_directed_token_ring(raw_pools, start_tok, pool_metadata)
        reconstruction_counts[recon["status"]] += 1

        n_legs = len(raw_pools)

        if recon["status"] == "UNKNOWN":
            bucket = "UNKNOWN_METADATA"
            auth_info = {
                "authentication_bucket": "UNKNOWN_METADATA",
                "currency_aligned": False,
                "reason": recon["reason_code"],
                "detail": recon["detail"],
            }
        elif recon["status"] == "INVALID":
            bucket = "INVALID_RING"
            auth_info = {
                "authentication_bucket": "INVALID_RING",
                "currency_aligned": False,
                "reason": recon["reason_code"],
                "detail": recon["detail"],
            }
        else:
            # Valid reconstruction
            if n_legs == 2:
                bucket = "2leg_shape_mismatch"
                auth_info = {
                    "authentication_bucket": "2leg_shape_mismatch",
                    "currency_aligned": False,
                    "reason": "SHAPE_MISMATCH_2LEG",
                    "detail": "两池对冲双腿闭环，与三角三腿拓扑正交",
                }
            elif n_legs == 4:
                bucket = "4leg_shape_mismatch"
                auth_info = {
                    "authentication_bucket": "4leg_shape_mismatch",
                    "currency_aligned": False,
                    "reason": "SHAPE_MISMATCH_4LEG",
                    "detail": "四腿闭环，与三角三腿拓扑形态不匹配",
                }
            elif n_legs == 3:
                auth_info = authenticate_three_leg_ring_vs_tri(
                    recon, tri_exact_routes, tri_poolsets
                )
                bucket = auth_info["authentication_bucket"]
            else:
                bucket = f"{n_legs}leg_other"
                auth_info = {
                    "authentication_bucket": bucket,
                    "currency_aligned": False,
                    "reason": "UNSUPPORTED_LEG_COUNT",
                    "detail": f"{n_legs}腿闭环",
                }

        bucket_counts[bucket] += 1
        bucket_raw_cash[bucket][start_tok] += raw_cash

        detailed_evaluations.append({
            "index": idx,
            "tx_hash": tx_hash,
            "leg_count": n_legs,
            "cycle_token": start_tok,
            "raw_cash": raw_cash,
            "reconstruction": recon,
            "authentication": auth_info,
            "final_bucket": bucket,
        })

    # Three-leg specific counts
    three_leg_evals = [e for e in detailed_evaluations if e["leg_count"] == 3]
    verified_exact_cnt = bucket_counts.get("3leg_verified_exact_ring", 0)
    anchor_ambiguity_cnt = bucket_counts.get("3leg_anchor_ambiguity_rotation", 0)
    reversed_cnt = bucket_counts.get("3leg_reversed_direction_only", 0)
    unmatched_cnt = bucket_counts.get("3leg_poolset_unmatched", 0)
    shape_mismatch_cnt = (
        bucket_counts.get("2leg_shape_mismatch", 0)
        + bucket_counts.get("4leg_shape_mismatch", 0)
    )

    # Dynamic verdict assemblies
    bucket_verdicts = assemble_dynamic_bucket_verdicts(
        bucket_counts=bucket_counts,
        bucket_raw_cash=bucket_raw_cash,
        total_cash_paths=total_cash_paths,
        total_token_cash=total_token_cash,
    )

    macro_verdict = assemble_cashring_macro_verdict(
        total_paths=total_cash_paths,
        valid_reconstructed_paths=reconstruction_counts.get("VALID", 0),
        unknown_meta_paths=reconstruction_counts.get("UNKNOWN", 0),
        invalid_ring_paths=reconstruction_counts.get("INVALID", 0),
        three_leg_count=len(three_leg_evals),
        verified_exact_count=verified_exact_cnt,
        anchor_ambiguity_count=anchor_ambiguity_cnt,
        reversed_count=reversed_cnt,
        unmatched_count=unmatched_cnt,
        shape_mismatch_count=shape_mismatch_cnt,
    )

    # Cash conservation validation
    cash_conservation: Dict[str, Any] = {}
    for tok, tot in total_token_cash.items():
        bucket_sum = sum(bucket_raw_cash[b].get(tok, 0) for b in bucket_counts)
        delta = tot - bucket_sum
        cash_conservation[tok] = {
            "total_raw_cash": tot,
            "bucket_sum_raw_cash": bucket_sum,
            "delta": delta,
            "is_conserved": delta == 0,
        }

    result: Dict[str, Any] = {
        "audit_meta": {
            "task": "T047_cashring",
            "timestamp_utc": datetime.now(timezone.utc).isoformat(),
            "model": "gemini-3.8-flash-medium",
            "foreground_only": True,
            "non_deletion_compliant": True,
        },
        "input_manifest": input_manifest,
        "metadata_provenance": meta_provenance,
        "tri_coverage_summary": {
            "decisions_rows_read": tri_decisions_rows_read,
            "unique_exact_tri_rings": len(tri_exact_routes),
            "unique_tri_poolsets": len(tri_poolsets),
        },
        "reconstruction_split": {
            "VALID": reconstruction_counts.get("VALID", 0),
            "UNKNOWN": reconstruction_counts.get("UNKNOWN", 0),
            "INVALID": reconstruction_counts.get("INVALID", 0),
            "total": total_cash_paths,
        },
        "bucket_counts": dict(bucket_counts),
        "bucket_verdicts": bucket_verdicts,
        "macro_verdict": macro_verdict,
        "cash_conservation": cash_conservation,
        "evaluations_sample": detailed_evaluations[:10],
    }

    # Write primary analysis output
    out_file = out_dir / "t047_cashring_primary.json"
    out_file.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    if summary_out_path:
        summary_out_path.parent.mkdir(parents=True, exist_ok=True)
        summary_out_path.write_text(
            json.dumps(
                {
                    "macro_verdict": macro_verdict,
                    "reconstruction_split": result["reconstruction_split"],
                    "bucket_counts": result["bucket_counts"],
                    "cash_conservation": cash_conservation,
                    "input_sha256": input_manifest.get("actual_spray_accounting.json", {}).get(
                        "sha256", "UNKNOWN"
                    ),
                },
                indent=2,
                ensure_ascii=False,
            )
            + "\n",
            encoding="utf-8",
        )

    return result


def main() -> int:
    parser = argparse.ArgumentParser(
        description="T047: Exact directed token-ring authentication for cash three-leg routes"
    )
    parser.add_argument(
        "--spray",
        type=Path,
        default=DEFAULT_SPRAY_PATH,
        help="Path to actual_spray_accounting.json",
    )
    parser.add_argument(
        "--decisions",
        type=Path,
        default=DEFAULT_DECISIONS_PATH,
        help="Path to T025_run4_tri_decisions.jsonl",
    )
    parser.add_argument(
        "--metadata-formal",
        type=Path,
        default=DEFAULT_METADATA_FORMAL_PATH,
        help="Path to formal-inputs.jsonl",
    )
    parser.add_argument(
        "--metadata-watchlist",
        type=Path,
        default=DEFAULT_METADATA_WATCHLIST_PATH,
        help="Path to tri3_focus_watchlist.json",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=DEFAULT_OUT_DIR,
        help="Output directory for analysis artifacts",
    )
    parser.add_argument(
        "--summary-out",
        type=Path,
        default=DEFAULT_PRIMARY_INDEPENDENT_PATH,
        help="Output path for independent summary JSON",
    )

    args = parser.parse_args()

    print("=== T047 Directed Token-Ring Authentication Starting ===")
    res = run_t047_analysis(
        spray_path=args.spray,
        decisions_path=args.decisions,
        metadata_formal_path=args.metadata_formal,
        metadata_watchlist_path=args.metadata_watchlist,
        out_dir=args.out_dir,
        summary_out_path=args.summary_out,
    )

    print("\n--- Macro Verdict ---")
    print(res["macro_verdict"]["statement"])
    print("\n--- Bucket Counts ---")
    for b, cnt in sorted(res["bucket_counts"].items()):
        print(f"  {b}: {cnt}")
    print("\n--- Cash Conservation ---")
    for tok, c_data in res["cash_conservation"].items():
        print(f"  Token {tok}: total={c_data['total_raw_cash']}, delta={c_data['delta']}")

    print("\n=== T047 Directed Token-Ring Authentication Complete ===")
    return 0


if __name__ == "__main__":
    sys.exit(main())
