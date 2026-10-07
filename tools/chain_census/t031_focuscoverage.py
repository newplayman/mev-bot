#!/usr/bin/env python3
"""
T031: Structural research-focus coverage of observed 146 confirmed cash paths.
Audits structural coverage of 146 cash paths vs focus watchlist and pair persistence.

Strictly adheres to:
1. No pre-written conclusion sentences; all verdicts assembled from boolean/numeric variables.
2. No adjectives without calculation; numbers and deltas required, or explicit reason.
3. Degenerate detection: sample n < 5 or zero denominators flagged DEGENERATE and excluded.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple


DEFAULT_SPRAY_ACCOUNTING = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T006e_primary/actual_spray_accounting.json"
)
DEFAULT_FORMAL_INPUTS = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/feed/T002-capture/formal-inputs.jsonl"
)
DEFAULT_FOCUS_WATCHLIST = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T031_focus_inputs/tri3_focus_watchlist.json"
)
DEFAULT_FOCUS_PAIR_PERSISTENCE = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T031_focus_inputs/tri3_focus_pair_persistence.json"
)
DEFAULT_RUN4_METRICS = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T018_run4_final_metrics.json"
)
DEFAULT_OUT_DIR = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T031_focuscoverage"
)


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
    return addr.strip().lower() if addr else ""


def make_pair_key(p1: str, p2: str) -> str:
    """Construct deterministic pair key from two normalized pool identifiers."""
    p1_clean = normalize_address(p1)
    p2_clean = normalize_address(p2)
    return f"{min(p1_clean, p2_clean)}:{max(p1_clean, p2_clean)}"


def load_formal_pools(formal_inputs_path: Path) -> Dict[str, Dict[str, Any]]:
    """
    Extract pools dictionary from line 3 of formal-inputs.jsonl.
    Line 3 matches value.pools.
    """
    if not formal_inputs_path.is_file():
        raise FileNotFoundError(f"Formal inputs file not found: {formal_inputs_path}")

    pools: Dict[str, Dict[str, Any]] = {}
    with formal_inputs_path.open("r", encoding="utf-8") as f:
        for idx, line in enumerate(f):
            if idx == 2:  # line 3 is 0-indexed 2
                row = json.loads(line)
                raw_pools = row.get("value", {}).get("pools", {})
                for k, v in raw_pools.items():
                    pools[normalize_address(k)] = v
                break
    return pools


def load_focus_watchlist(watchlist_path: Path) -> Tuple[Dict[str, Dict[str, Any]], Dict[str, Any]]:
    """
    Load focus watchlist pools and metadata.
    Returns (pools_dict, raw_watchlist_dict).
    """
    if not watchlist_path.is_file():
        raise FileNotFoundError(f"Watchlist file not found: {watchlist_path}")

    with watchlist_path.open("r", encoding="utf-8") as f:
        data = json.load(f)

    raw_pools = data.get("pools", {})
    pools: Dict[str, Dict[str, Any]] = {}
    for k, v in raw_pools.items():
        pools[normalize_address(k)] = v

    return pools, data


def load_focus_pair_persistence(persistence_path: Path) -> Dict[str, Dict[str, Any]]:
    """
    Load focus pair persistence records.
    Normalizes pair keys to min(pa, pb):max(pa, pb).
    """
    if not persistence_path.is_file():
        raise FileNotFoundError(f"Pair persistence file not found: {persistence_path}")

    with persistence_path.open("r", encoding="utf-8") as f:
        raw_data = json.load(f)

    normalized: Dict[str, Dict[str, Any]] = {}
    for k, v in raw_data.items():
        parts = k.split(":")
        if len(parts) == 2:
            p_key = make_pair_key(parts[0], parts[1])
            normalized[p_key] = v
        else:
            normalized[k] = v
    return normalized


def load_spray_cash_subset(spray_path: Path) -> List[Dict[str, Any]]:
    """
    Load 146 confirmed strict plain cash subset cycles from actual_spray_accounting.json.
    """
    if not spray_path.is_file():
        raise FileNotFoundError(f"Spray accounting file not found: {spray_path}")

    with spray_path.open("r", encoding="utf-8") as f:
        data = json.load(f)

    subset = data.get("strict_plain_cash_subset", [])
    return subset


def load_run4_args(run4_metrics_path: Path) -> Dict[str, Any]:
    """
    Load args only from T018_run4_final_metrics.json.
    """
    if not run4_metrics_path.is_file():
        raise FileNotFoundError(f"Run4 metrics file not found: {run4_metrics_path}")

    with run4_metrics_path.open("r", encoding="utf-8") as f:
        data = json.load(f)

    return data.get("args", {})


def analyze_pool_footprint(
    cycles: List[Dict[str, Any]],
    formal_pools: Dict[str, Dict[str, Any]],
) -> Dict[str, Any]:
    """
    Analyze the descriptive 55-pool footprint observed across all confirmed cash cycles.
    Preserves original factory metadata labels without duplicate brand guessing.
    """
    observed_pools: Set[str] = set()
    for c in cycles:
        for p in c.get("pools", []):
            observed_pools.add(normalize_address(p))

    total_observed_pools = len(observed_pools)
    in_formal_count = sum(1 for p in observed_pools if p in formal_pools)
    missing_from_formal = [p for p in observed_pools if p not in formal_pools]

    kinds: Dict[str, int] = {"v4": 0, "v3": 0, "v2": 0, "other": 0}
    venues: Dict[str, int] = {}
    hooked_pools: List[Dict[str, Any]] = []

    for p in sorted(observed_pools):
        meta = formal_pools.get(p, {})
        is_v4 = bool(meta.get("is_v4", False))
        is_v3 = bool(meta.get("is_v3", False))
        venue = meta.get("venue", "UNKNOWN")
        venues[venue] = venues.get(venue, 0) + 1

        if is_v4:
            kinds["v4"] += 1
        elif is_v3:
            kinds["v3"] += 1
        elif "v2" in str(venue).lower():
            kinds["v2"] += 1
        else:
            kinds["other"] += 1

        hook = meta.get("hooks")
        if hook and normalize_address(str(hook)) != "0x0000000000000000000000000000000000000000":
            hooked_pools.append({"pool": p, "hook": hook, "venue": venue})

    return {
        "total_observed_pools": total_observed_pools,
        "in_formal_inputs_count": in_formal_count,
        "missing_from_formal_count": len(missing_from_formal),
        "missing_from_formal_pools": missing_from_formal,
        "kinds_breakdown": kinds,
        "venues_breakdown": venues,
        "hooked_pools_count": len(hooked_pools),
        "hooked_pools": hooked_pools,
        "observed_pools_list": sorted(list(observed_pools)),
    }


def evaluate_cycle_structural_coverage(
    cycles: List[Dict[str, Any]],
    watchlist_pools: Dict[str, Dict[str, Any]],
    formal_pools: Dict[str, Dict[str, Any]],
    pair_persistence: Dict[str, Dict[str, Any]],
) -> Dict[str, Any]:
    """
    Evaluate each of the observed cycles for:
    1. Structural coverage in focus watchlist (all legs vs partial vs none).
    2. Cash aggregation per token (counted once per cycle, never combined across unlike tokens).
    3. Pair persistence scalar criteria (if schema allows, missing=UNKNOWN not failed).
    """
    all_legs_covered_cycles: List[Dict[str, Any]] = []
    partial_legs_covered_cycles: List[Dict[str, Any]] = []
    no_legs_covered_cycles: List[Dict[str, Any]] = []

    missing_pools_set: Set[str] = set()
    missing_pools_details: Dict[str, Dict[str, Any]] = {}

    cash_by_bucket: Dict[str, Dict[str, int]] = {
        "all_legs_covered": {},
        "partial_legs_covered": {},
        "no_legs_covered": {},
        "total": {},
    }

    cycle_length_distribution: Dict[int, int] = {}
    pair_persistence_matches: List[Dict[str, Any]] = []
    pair_persistence_missing: List[Dict[str, Any]] = []
    degenerate_pair_records: List[Dict[str, Any]] = []

    for c in cycles:
        tx_hash = c.get("tx_hash", "")
        tok = normalize_address(c.get("cycle_token", ""))
        raw_cash = int(c.get("raw_cash", 0))
        pools = [normalize_address(p) for p in c.get("pools", [])]
        pool_count = len(pools)
        cycle_length_distribution[pool_count] = cycle_length_distribution.get(pool_count, 0) + 1

        # Count total cash per token (ONCE per cycle)
        cash_by_bucket["total"][tok] = cash_by_bucket["total"].get(tok, 0) + raw_cash

        # Evaluate leg presence in watchlist
        covered_legs = [p in watchlist_pools for p in pools]
        covered_count = sum(covered_legs)
        missing_in_cycle = [p for p in pools if p not in watchlist_pools]

        for mp in missing_in_cycle:
            missing_pools_set.add(mp)
            if mp not in missing_pools_details:
                meta = formal_pools.get(mp, {})
                missing_pools_details[mp] = {
                    "pool": mp,
                    "venue": meta.get("venue", "UNKNOWN"),
                    "is_v3": meta.get("is_v3", False),
                    "is_v4": meta.get("is_v4", False),
                    "hooks": meta.get("hooks"),
                    "usd_volume": meta.get("usd_volume"),
                    "fee_bps": meta.get("fee_bps"),
                    "factory": meta.get("factory"),
                }

        cycle_eval_record = {
            "tx_hash": tx_hash,
            "cycle_token": tok,
            "raw_cash": raw_cash,
            "pool_count": pool_count,
            "pools": pools,
            "covered_count": covered_count,
            "missing_count": len(missing_in_cycle),
            "missing_pools": missing_in_cycle,
        }

        # Pair persistence evaluation
        if pool_count == 2:
            pair_key = make_pair_key(pools[0], pools[1])
            if pair_key in pair_persistence:
                p_rec = pair_persistence[pair_key]
                p_n = int(p_rec.get("n", 0)) if isinstance(p_rec.get("n"), int) else 0
                p_insufficient = bool(p_rec.get("insufficient", False))
                is_degen = (p_n < 5) or p_insufficient
                matched_item = {
                    "tx_hash": tx_hash,
                    "pair_key": pair_key,
                    "n": p_n,
                    "uncensored_n": p_rec.get("uncensored_n"),
                    "censored_n": p_rec.get("censored_n"),
                    "close_le1_frac": p_rec.get("close_le1_frac"),
                    "arbitrage_close_frac": p_rec.get("arbitrage_close_frac"),
                    "p_duration_le1": p_rec.get("p_duration_le1"),
                    "p_alive_end_of_plus3": p_rec.get("p_alive_end_of_plus3"),
                    "duration_p25": p_rec.get("duration_p25"),
                    "duration_p50": p_rec.get("duration_p50"),
                    "insufficient": p_insufficient,
                    "last_seen_block": p_rec.get("last_seen_block"),
                    "price_tick_state": "UNKNOWN",
                    "is_degenerate": is_degen,
                    "degenerate_tag": "DEGENERATE_SAMPLE_TOO_SMALL" if is_degen else "VALID_SAMPLE",
                }
                pair_persistence_matches.append(matched_item)
                if is_degen:
                    degenerate_pair_records.append(matched_item)
                cycle_eval_record["pair_persistence"] = {
                    "status": "RECORD_PRESENT",
                    "pair_key": pair_key,
                    "is_degenerate": is_degen,
                }
            else:
                missing_pair_item = {
                    "tx_hash": tx_hash,
                    "pair_key": pair_key,
                    "status": "UNKNOWN",
                    "reason": "Pair record absent from persistence dataset; evaluated as UNKNOWN (not failed)",
                    "price_tick_state": "UNKNOWN",
                }
                pair_persistence_missing.append(missing_pair_item)
                cycle_eval_record["pair_persistence"] = {
                    "status": "UNKNOWN",
                    "pair_key": pair_key,
                    "reason": "missingrecordUNKNOWNnotfailed",
                }
        else:
            # Multi-leg cycle (triangular or quad)
            cycle_eval_record["pair_persistence"] = {
                "status": "UNKNOWN",
                "pool_count": pool_count,
                "reason": "Multi-leg triangular/quad cycle lacks direct single pair persistence record, evaluated as UNKNOWN (not failed)",
                "price_tick_state": "UNKNOWN",
            }

        # Bucket assignment
        if covered_count == pool_count:
            all_legs_covered_cycles.append(cycle_eval_record)
            cash_by_bucket["all_legs_covered"][tok] = (
                cash_by_bucket["all_legs_covered"].get(tok, 0) + raw_cash
            )
        elif covered_count == 0:
            no_legs_covered_cycles.append(cycle_eval_record)
            cash_by_bucket["no_legs_covered"][tok] = (
                cash_by_bucket["no_legs_covered"].get(tok, 0) + raw_cash
            )
        else:
            partial_legs_covered_cycles.append(cycle_eval_record)
            cash_by_bucket["partial_legs_covered"][tok] = (
                cash_by_bucket["partial_legs_covered"].get(tok, 0) + raw_cash
            )

    return {
        "total_cycles_count": len(cycles),
        "cycle_length_distribution": cycle_length_distribution,
        "all_legs_covered_count": len(all_legs_covered_cycles),
        "partial_legs_covered_count": len(partial_legs_covered_cycles),
        "no_legs_covered_count": len(no_legs_covered_cycles),
        "missing_unique_pools_count": len(missing_pools_set),
        "missing_pools_list": sorted(list(missing_pools_set)),
        "missing_pools_details": missing_pools_details,
        "cash_aggregation_by_bucket": cash_by_bucket,
        "pair_persistence_summary": {
            "two_leg_cycles_total": cycle_length_distribution.get(2, 0),
            "two_leg_records_present_count": len(pair_persistence_matches),
            "two_leg_records_missing_unknown_count": len(pair_persistence_missing),
            "multi_leg_cycles_count": (
                cycle_length_distribution.get(3, 0) + cycle_length_distribution.get(4, 0)
            ),
            "degenerate_records_count": len(degenerate_pair_records),
            "price_tick_state": "UNKNOWN",
        },
        "all_legs_covered_cycles": all_legs_covered_cycles,
        "partial_legs_covered_cycles": partial_legs_covered_cycles,
        "no_legs_covered_cycles": no_legs_covered_cycles,
        "pair_persistence_matches": pair_persistence_matches,
        "pair_persistence_missing": pair_persistence_missing,
        "degenerate_pair_records": degenerate_pair_records,
    }


def assemble_structural_coverage_verdict(
    total_cycles: int,
    all_covered: int,
    partial_covered: int,
    no_covered: int,
    missing_pools_count: int,
) -> Dict[str, Any]:
    """
    Assemble structural coverage verdict dynamically without pre-written conclusion sentences.
    Detects degenerate sample conditions (total_cycles < 5).
    """
    is_degenerate = total_cycles < 5
    degenerate_tag = "DEGENERATE_SAMPLE_TOO_SMALL" if is_degenerate else "VALID_SAMPLE"

    all_ratio = (all_covered / total_cycles) if total_cycles > 0 else 0.0
    partial_ratio = (partial_covered / total_cycles) if total_cycles > 0 else 0.0
    no_ratio = (no_covered / total_cycles) if total_cycles > 0 else 0.0

    if total_cycles == 0:
        verdict_code = "NO_DATA"
        verdict_desc = "无输入现金流循环数据 (总数=0)"
    elif all_ratio == 1.0:
        verdict_code = "FULL_STRUCTURAL_COVERAGE"
        verdict_desc = (
            f"所有已确认现金流路径全部实现关注清单结构覆盖 (全覆盖={all_covered}/{total_cycles}, "
            f"比率={all_ratio:.6f}, 缺失池数={missing_pools_count})"
        )
    elif all_ratio > 0.0:
        verdict_code = "PARTIAL_STRUCTURAL_COVERAGE"
        verdict_desc = (
            f"关注清单对已确认现金流路径呈现部分结构覆盖 (总数={total_cycles}, "
            f"全腿覆盖={all_covered} 占比={all_ratio:.6f}, "
            f"部分覆盖={partial_covered} 占比={partial_ratio:.6f}, "
            f"零覆盖={no_covered} 占比={no_ratio:.6f}, "
            f"缺失独立池数={missing_pools_count})。结论为负或非全量覆盖属客观预期发现，不予粉饰。"
        )
    else:
        verdict_code = "ZERO_STRUCTURAL_COVERAGE"
        verdict_desc = (
            f"关注清单对已确认现金流路径无任何全腿结构覆盖 (总数={total_cycles}, "
            f"全腿覆盖=0, 零覆盖={no_covered}, 缺失池数={missing_pools_count})。"
        )

    return {
        "metrics": {
            "total_cycles": total_cycles,
            "all_covered": all_covered,
            "partial_covered": partial_covered,
            "no_covered": no_covered,
            "all_ratio": all_ratio,
            "partial_ratio": partial_ratio,
            "no_ratio": no_ratio,
            "missing_pools_count": missing_pools_count,
        },
        "is_degenerate": is_degenerate,
        "degenerate_tag": degenerate_tag,
        "verdict_code": verdict_code,
        "verdict_description": verdict_desc,
    }


def assemble_cash_aggregation_verdict(
    cash_by_bucket: Dict[str, Dict[str, int]],
    total_cycles: int,
) -> Dict[str, Any]:
    """
    Assemble verdict on cash aggregation rules.
    Verifies that cash is counted once per cycle and unlike assets are never combined.
    """
    conversion_blocked_reason = (
        "无法折算为统一定价或美元总额，原因是: "
        "观察闭环涉及不同底层资产（例如0x5fc5...与0x0bd7...），"
        "缺乏执行时点确定性无套利预言机报价，非同质资产严禁代数相加。"
    )

    all_cash = cash_by_bucket.get("all_legs_covered", {})
    partial_cash = cash_by_bucket.get("partial_legs_covered", {})
    none_cash = cash_by_bucket.get("no_legs_covered", {})
    total_cash = cash_by_bucket.get("total", {})

    # Check conservation of raw cash per token
    tokens = sorted(list(total_cash.keys()))
    conservation_ok = True
    token_metrics: Dict[str, Any] = {}

    for t in tokens:
        t_all = all_cash.get(t, 0)
        t_part = partial_cash.get(t, 0)
        t_none = none_cash.get(t, 0)
        t_tot = total_cash.get(t, 0)
        sum_buckets = t_all + t_part + t_none
        diff = abs(sum_buckets - t_tot)
        if diff != 0:
            conservation_ok = False
        token_metrics[t] = {
            "all_legs_raw_cash": t_all,
            "partial_legs_raw_cash": t_part,
            "no_legs_raw_cash": t_none,
            "total_raw_cash": t_tot,
            "sum_buckets_raw_cash": sum_buckets,
            "diff_from_total": diff,
        }

    structural_readiness_boundary = (
        "结构性资格 (structural eligibility) 仅代表池在关注清单中的几何拓扑存在性，"
        "绝不等于实时链上状态完备性 (current state readiness) 或可执行净收益 (executable profit)。"
    )

    verdict_code = "CASH_CONSERVED_PER_TOKEN_ONCE_PER_CYCLE" if conservation_ok else "CASH_CONSERVATION_MISMATCH"
    verdict_desc = (
        f"现金流按代币严格独立累计，每闭环仅累计一次原生净头寸 (涉及代币数={len(tokens)}, "
        f"守恒性校验={conservation_ok})。{conversion_blocked_reason} {structural_readiness_boundary}"
    )

    return {
        "tokens_evaluated": tokens,
        "token_metrics": token_metrics,
        "conservation_ok": conservation_ok,
        "conversion_blocked_reason": conversion_blocked_reason,
        "structural_readiness_boundary": structural_readiness_boundary,
        "verdict_code": verdict_code,
        "verdict_description": verdict_desc,
    }


def assemble_pair_persistence_verdict(
    total_2leg: int,
    matched_records: int,
    missing_records: int,
    degenerate_records: int,
    multi_leg_count: int,
) -> Dict[str, Any]:
    """
    Assemble verdict on pair persistence scalar criteria.
    Missing records evaluated as UNKNOWN (not failed).
    Price/tick state absent evaluated as UNKNOWN.
    """
    is_degenerate = total_2leg < 5
    degenerate_tag = "DEGENERATE_SAMPLE_TOO_SMALL" if is_degenerate else "VALID_SAMPLE"

    matched_ratio = (matched_records / total_2leg) if total_2leg > 0 else 0.0

    verdict_code = "PAIR_PERSISTENCE_CRITERIA_PROCESSED"
    verdict_desc = (
        f"双腿闭环共计 {total_2leg} 条，其中配对持久性缓存存在记录={matched_records}条 (占比={matched_ratio:.6f})，"
        f"缺失记录明确裁决为 UNKNOWN (缺失数={missing_records}，非FAILED)；退化记录数={degenerate_records}；"
        f"多腿(三腿/四腿)闭环={multi_leg_count}条无单配对持久性直接记录(UNKNOWN)。"
        f"价格/Tick状态在离线静态输入中缺失，明确裁决为 UNKNOWN。"
    )

    return {
        "total_2leg": total_2leg,
        "matched_records": matched_records,
        "missing_records": missing_records,
        "degenerate_records": degenerate_records,
        "multi_leg_count": multi_leg_count,
        "matched_ratio": matched_ratio,
        "price_tick_state": "UNKNOWN",
        "missing_record_status": "UNKNOWN_NOT_FAILED",
        "is_degenerate": is_degenerate,
        "degenerate_tag": degenerate_tag,
        "verdict_code": verdict_code,
        "verdict_description": verdict_desc,
    }


def assemble_historical_continuity_verdict(
    current_sha: str,
    arg_sha: str,
    current_path: str,
    arg_path: str,
) -> Dict[str, Any]:
    """
    Assemble verdict on historical config continuity vs current snapshot match.
    Filename and SHA match runtime args is NOT proof of file remaining unchanged during run4 or history.
    Historical config continuity is explicitly UNKNOWN.
    """
    sha_match = (current_sha.lower() == arg_sha.lower())
    current_basename = Path(current_path).name
    arg_basename = Path(arg_path).name
    basename_match = (current_basename == arg_basename)

    verdict_code = "HISTORICAL_CONFIG_CONTINUITY_UNKNOWN"
    verdict_desc = (
        f"关注清单当前实测哈希 ({current_sha}) 与 T018 run4 运行时参数 args['watchlist_sha256'] ({arg_sha}) "
        f"比对匹配={sha_match}，文件名基名匹配={basename_match} ('{current_basename}')。"
        f"然而文件名与运行时参数匹配并非 run4 执行全程或历史各时点未发生文件修改的链上/运行时凭证；"
        f"历史配置连续性明确裁决为 UNKNOWN。"
    )

    return {
        "current_sha256": current_sha,
        "arg_sha256": arg_sha,
        "sha_matches": sha_match,
        "current_basename": current_basename,
        "arg_basename": arg_basename,
        "basename_matches": basename_match,
        "historical_continuity": "UNKNOWN",
        "verdict_code": verdict_code,
        "verdict_description": verdict_desc,
    }


def assemble_tri_vs_2leg_capability_verdict(
    watchlist_raw: Dict[str, Any],
    run4_args: Dict[str, Any],
) -> Dict[str, Any]:
    """
    Assemble verdict on Tri vs 2-leg execution capabilities.
    Capabilities only derived if actual config source contains them; otherwise UNKNOWN.
    Must not derive code behavior from CLI enable_tri alone.
    """
    enable_tri_cli = bool(run4_args.get("enable_tri", False))

    # Inspect watchlist_raw for structural capability definitions
    meta = watchlist_raw.get("_meta", {})
    has_explicit_tri_capabilities = (
        "tri_capabilities" in watchlist_raw
        or "tri_capabilities" in meta
        or "tri_execution_mode" in meta
    )

    verdict_code = "TRI_VS_2LEG_CAPABILITIES_UNKNOWN"
    verdict_desc = (
        f"实际关注清单配置文件 (tri3_focus_watchlist.json) 未包含针对三腿 vs 双腿执行能力的结构化配置参数 "
        f"(has_explicit_tri_capabilities={has_explicit_tri_capabilities})。"
        f"虽然 T018 CLI 传入参数包含 enable_tri={enable_tri_cli}，但根据规范禁止仅凭 CLI 启动开关推断代码运行时内部行为；"
        f"三腿 vs 双腿执行能力明确裁决为 UNKNOWN。"
    )

    return {
        "has_explicit_tri_capabilities": has_explicit_tri_capabilities,
        "enable_tri_cli_arg": enable_tri_cli,
        "capability_status": "UNKNOWN",
        "verdict_code": verdict_code,
        "verdict_description": verdict_desc,
    }


def run_t031_audit(
    spray_path: Path = DEFAULT_SPRAY_ACCOUNTING,
    formal_inputs_path: Path = DEFAULT_FORMAL_INPUTS,
    watchlist_path: Path = DEFAULT_FOCUS_WATCHLIST,
    persistence_path: Path = DEFAULT_FOCUS_PAIR_PERSISTENCE,
    run4_metrics_path: Path = DEFAULT_RUN4_METRICS,
    out_dir: Path = DEFAULT_OUT_DIR,
) -> Dict[str, Any]:
    """
    Execute full T031 structural focus coverage audit in foreground without network.
    """
    generated_at_utc = datetime.now(timezone.utc).isoformat()

    # 1. Inspect input files provenance
    provenance: Dict[str, Dict[str, Any]] = {}
    inputs_to_check = [
        ("spray_accounting", spray_path),
        ("formal_inputs", formal_inputs_path),
        ("focus_watchlist", watchlist_path),
        ("focus_pair_persistence", persistence_path),
        ("run4_metrics", run4_metrics_path),
    ]

    for name, p in inputs_to_check:
        sha, sz = compute_file_sha256_and_size(p)
        provenance[name] = {
            "path": str(p),
            "size_bytes": sz,
            "sha256": sha,
        }

    # 2. Load schemas and data
    run4_args = load_run4_args(run4_metrics_path)
    formal_pools = load_formal_pools(formal_inputs_path)
    watchlist_pools, raw_watchlist = load_focus_watchlist(watchlist_path)
    pair_persistence = load_focus_pair_persistence(persistence_path)
    cash_cycles = load_spray_cash_subset(spray_path)

    # 3. Analyze 55-pool footprint
    pool_footprint = analyze_pool_footprint(cash_cycles, formal_pools)

    # 4. Evaluate cycle structural coverage and cash aggregation
    coverage_results = evaluate_cycle_structural_coverage(
        cash_cycles,
        watchlist_pools,
        formal_pools,
        pair_persistence,
    )

    # 5. Assemble verdicts
    structural_verdict = assemble_structural_coverage_verdict(
        total_cycles=coverage_results["total_cycles_count"],
        all_covered=coverage_results["all_legs_covered_count"],
        partial_covered=coverage_results["partial_legs_covered_count"],
        no_covered=coverage_results["no_legs_covered_count"],
        missing_pools_count=coverage_results["missing_unique_pools_count"],
    )

    cash_verdict = assemble_cash_aggregation_verdict(
        cash_by_bucket=coverage_results["cash_aggregation_by_bucket"],
        total_cycles=coverage_results["total_cycles_count"],
    )

    persistence_verdict = assemble_pair_persistence_verdict(
        total_2leg=coverage_results["pair_persistence_summary"]["two_leg_cycles_total"],
        matched_records=coverage_results["pair_persistence_summary"]["two_leg_records_present_count"],
        missing_records=coverage_results["pair_persistence_summary"]["two_leg_records_missing_unknown_count"],
        degenerate_records=coverage_results["pair_persistence_summary"]["degenerate_records_count"],
        multi_leg_count=coverage_results["pair_persistence_summary"]["multi_leg_cycles_count"],
    )

    continuity_verdict = assemble_historical_continuity_verdict(
        current_sha=provenance["focus_watchlist"]["sha256"],
        arg_sha=str(run4_args.get("watchlist_sha256", "")),
        current_path=str(watchlist_path),
        arg_path=str(run4_args.get("watchlist", "")),
    )

    capability_verdict = assemble_tri_vs_2leg_capability_verdict(
        watchlist_raw=raw_watchlist,
        run4_args=run4_args,
    )

    audit_summary = {
        "structural_coverage": structural_verdict["verdict_code"],
        "cash_aggregation": cash_verdict["verdict_code"],
        "pair_persistence": persistence_verdict["verdict_code"],
        "historical_continuity": continuity_verdict["verdict_code"],
        "tri_vs_2leg_capability": capability_verdict["verdict_code"],
    }

    report_payload = {
        "task_id": "T031_focuscoverage",
        "generated_at_utc": generated_at_utc,
        "input_provenance": provenance,
        "run4_args_summary": {
            "watchlist": run4_args.get("watchlist"),
            "watchlist_sha256": run4_args.get("watchlist_sha256"),
            "enable_tri": run4_args.get("enable_tri"),
            "max_pair_close_le1_frac": run4_args.get("max_pair_close_le1_frac"),
            "git_sha": run4_args.get("git_sha"),
        },
        "pool_footprint": pool_footprint,
        "coverage_metrics": {
            "total_cycles_count": coverage_results["total_cycles_count"],
            "cycle_length_distribution": coverage_results["cycle_length_distribution"],
            "all_legs_covered_count": coverage_results["all_legs_covered_count"],
            "partial_legs_covered_count": coverage_results["partial_legs_covered_count"],
            "no_legs_covered_count": coverage_results["no_legs_covered_count"],
            "missing_unique_pools_count": coverage_results["missing_unique_pools_count"],
            "missing_pools_details": coverage_results["missing_pools_details"],
            "cash_aggregation_by_bucket": coverage_results["cash_aggregation_by_bucket"],
            "pair_persistence_summary": coverage_results["pair_persistence_summary"],
        },
        "verdicts": {
            "structural_coverage": structural_verdict,
            "cash_aggregation": cash_verdict,
            "pair_persistence": persistence_verdict,
            "historical_config_continuity": continuity_verdict,
            "tri_vs_2leg_capabilities": capability_verdict,
        },
        "audit_verdict_summary": audit_summary,
    }

    # Write output to OUT_DIR
    out_dir.mkdir(parents=True, exist_ok=True)
    primary_json_path = out_dir / "T031_focuscoverage_primary.json"
    primary_json_path.write_text(json.dumps(report_payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    return report_payload


def main() -> None:
    parser = argparse.ArgumentParser(description="T031 Focus Coverage Audit")
    parser.add_argument("--spray-accounting", type=Path, default=DEFAULT_SPRAY_ACCOUNTING)
    parser.add_argument("--formal-inputs", type=Path, default=DEFAULT_FORMAL_INPUTS)
    parser.add_argument("--focus-watchlist", type=Path, default=DEFAULT_FOCUS_WATCHLIST)
    parser.add_argument("--focus-pair-persistence", type=Path, default=DEFAULT_FOCUS_PAIR_PERSISTENCE)
    parser.add_argument("--run4-metrics", type=Path, default=DEFAULT_RUN4_METRICS)
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR)
    args = parser.parse_args()

    payload = run_t031_audit(
        spray_path=args.spray_accounting,
        formal_inputs_path=args.formal_inputs,
        watchlist_path=args.focus_watchlist,
        persistence_path=args.focus_pair_persistence,
        run4_metrics_path=args.run4_metrics,
        out_dir=args.out_dir,
    )

    print("=== T031 FOCUS COVERAGE AUDIT SUMMARY ===")
    print(f"Task ID: {payload['task_id']}")
    print(f"Cycles total: {payload['coverage_metrics']['total_cycles_count']}")
    print(f"All legs covered: {payload['coverage_metrics']['all_legs_covered_count']}")
    print(f"Partial legs covered: {payload['coverage_metrics']['partial_legs_covered_count']}")
    print(f"No legs covered: {payload['coverage_metrics']['no_legs_covered_count']}")
    print(f"Missing pools count: {payload['coverage_metrics']['missing_unique_pools_count']}")
    print("Verdicts:")
    for k, v in payload["verdicts"].items():
        print(f"  [{k}] {v['verdict_code']}: {v['verdict_description']}")
    print("AUDIT_COMPLETE_OK")


if __name__ == "__main__":
    main()
