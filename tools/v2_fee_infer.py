#!/usr/bin/env python3
"""
V2 Fee Inference Tool (Audit 14 R14-V2FEE Round 2)

Infers real Uniswap V2 pair swap fee rates (and factory-level rates)
from raw on-chain transaction logs (zero RPC) using Uniswap V2
integer constant-product invariants, interval intersections, and event ordering.
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import sys
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, NamedTuple, Optional, Set, Tuple

try:
    from Crypto.Hash import keccak
except ImportError:
    keccak = None

try:
    from tools.segment_io import normalized_segment_key, open_segment_text
except ImportError:
    from segment_io import normalized_segment_key, open_segment_text


def compute_keccak256_hex(signature_str: str) -> str:
    """Computes keccak-256 hash of an event signature string. Topic hashes must never be hardcoded."""
    if keccak is not None:
        k = keccak.new(digest_bits=256)
        k.update(signature_str.encode("utf-8"))
        return "0x" + k.hexdigest().lower()

    # Fallback pure-python Keccak-256 if Crypto is unavailable
    import hashlib
    raise RuntimeError("Crypto.Hash.keccak is required to compute canonical event topics")


SWAP_EVENT_SIGNATURE = "Swap(address,uint256,uint256,uint256,uint256,address)"
SYNC_EVENT_SIGNATURE = "Sync(uint112,uint112)"

ZERO_ADDR = "0x" + "0" * 40


class FeeEvaluationResult(NamedTuple):
    min_f: int
    max_f: int
    feasible_f: List[int]
    is_tight: bool
    is_non_cp: bool
    excess_bps: float


def parse_v2_pools_from_registry(registry_path: Path) -> Dict[str, Dict[str, Any]]:
    """
    Parses V2 pools from pool_registry.json.
    Identifies pools where is_v3 is False and is_v4 is False (or venue indicates v2).
    """
    if not registry_path.exists():
        raise FileNotFoundError(f"Pool registry not found: {registry_path}")

    with open(registry_path, "r", encoding="utf-8") as f:
        data = json.load(f)

    pools_dict = data.get("pools", {})
    v2_pools: Dict[str, Dict[str, Any]] = {}

    for addr, info in pools_dict.items():
        addr_lower = addr.lower()
        is_v3 = info.get("is_v3", False)
        is_v4 = info.get("is_v4", False)
        venue = str(info.get("venue", "")).lower()

        if ("v2" in venue) or (not is_v3 and not is_v4):
            factory = str(info.get("factory", "")).lower()
            if not factory or factory == "0x0" or factory.replace("0x", "").strip("0") == "":
                factory = ZERO_ADDR
            v2_pools[addr_lower] = {
                "pool": addr_lower,
                "token0": str(info.get("token0", "")).lower(),
                "token1": str(info.get("token1", "")).lower(),
                "factory": factory,
                "venue": venue,
            }

    return v2_pools


def parse_hex_int(val: Any) -> int:
    """Parses hex string or int safely."""
    if isinstance(val, int):
        return val
    if isinstance(val, str):
        if val.startswith("0x") or val.startswith("0X"):
            return int(val, 16)
        return int(val)
    return int(val)


def scan_raw_captures(
    raw_dirs: List[Path],
    v2_pool_addrs: Set[str],
    swap_topic: str,
    sync_topic: str,
) -> Tuple[Dict[str, List[Dict[str, Any]]], Dict[str, int]]:
    """
    Streams raw capture files (.jsonl) across all specified directories without
    retaining unnecessary RPC logs in memory, keeping memory footprint < 1GB.
    """
    events_by_pool: Dict[str, List[Dict[str, Any]]] = {}
    stats = {
        "raw_files_scanned": 0,
        "eth_getlogs_records": 0,
        "raw_swap_logs_seen": 0,
        "raw_sync_logs_seen": 0,
        "v2_swap_logs_matched": 0,
        "v2_sync_logs_matched": 0,
    }

    file_list: List[Path] = []
    seen_keys: Set[str] = set()
    for rdir in raw_dirs:
        if not rdir.exists():
            continue
        if rdir.is_file() and (rdir.name.endswith(".jsonl") or rdir.name.endswith(".jsonl.gz")):
            nk = normalized_segment_key(str(rdir))
            if nk not in seen_keys:
                seen_keys.add(nk)
                file_list.append(rdir)
        elif rdir.is_dir():
            candidates = sorted(list(rdir.rglob("*.jsonl")) + list(rdir.rglob("*.jsonl.gz")))
            for p in candidates:
                nk = normalized_segment_key(str(p))
                if nk not in seen_keys:
                    seen_keys.add(nk)
                    file_list.append(p)

    for file_path in file_list:
        stats["raw_files_scanned"] += 1
        with open_segment_text(file_path, "r", encoding="utf-8") as f:
            for line in f:
                if "eth_getLogs" not in line:
                    continue
                try:
                    row = json.loads(line)
                except Exception:
                    continue

                if row.get("method") != "eth_getLogs":
                    continue
                stats["eth_getlogs_records"] += 1

                payload = row.get("payload_json")
                if not payload and row.get("raw_body_base64"):
                    try:
                        raw_bytes = base64.b64decode(row["raw_body_base64"])
                        payload = json.loads(raw_bytes.decode("utf-8"))
                    except Exception:
                        continue

                if not isinstance(payload, dict):
                    continue

                result = payload.get("result")
                if not isinstance(result, list):
                    continue

                for log in result:
                    topics = log.get("topics")
                    if not topics or not isinstance(topics, list):
                        continue
                    t0 = str(topics[0]).lower()

                    if t0 == swap_topic:
                        stats["raw_swap_logs_seen"] += 1
                    elif t0 == sync_topic:
                        stats["raw_sync_logs_seen"] += 1
                    else:
                        continue

                    addr = str(log.get("address", "")).lower()
                    if addr not in v2_pool_addrs:
                        continue

                    try:
                        blk = parse_hex_int(log.get("blockNumber", 0))
                        tx_idx = parse_hex_int(log.get("transactionIndex", 0))
                        log_idx = parse_hex_int(log.get("logIndex", 0))
                        data_hex = log.get("data", "")
                    except Exception:
                        continue

                    if t0 == swap_topic:
                        stats["v2_swap_logs_matched"] += 1
                        events_by_pool.setdefault(addr, []).append({
                            "type": "swap",
                            "block": blk,
                            "tx_idx": tx_idx,
                            "log_idx": log_idx,
                            "data": data_hex,
                        })
                    elif t0 == sync_topic:
                        stats["v2_sync_logs_matched"] += 1
                        events_by_pool.setdefault(addr, []).append({
                            "type": "sync",
                            "block": blk,
                            "tx_idx": tx_idx,
                            "log_idx": log_idx,
                            "data": data_hex,
                        })

    return events_by_pool, stats


def evaluate_candidate_fees(
    in_amt: int,
    out_amt: int,
    rIn_pre: int,
    rOut_pre: int,
    r0_post: int,
    r1_post: int,
    a0In: int,
    a1In: int,
    grid_denominators: Optional[List[int]] = None,
) -> FeeEvaluationResult:
    """
    Evaluates UniswapV2 integer invariant for candidate fee rates.
    Checks constant product upper bound at f=0. If observed out_amt exceeds CP
    output at f=0 or balanceAdjusted K invariant is violated, flags non-constant-product.
    Otherwise evaluates candidate grid D=10000 with f=0..100 (step 1 bp),
    identifies min_feasible_f, max_feasible_f, and whether the observation is tight
    (out_amt exactly equals formula integer output at max_feasible_f).
    """
    D = 10000

    # CP theoretical maximum output at f=0
    out_calc_0 = (in_amt * rOut_pre) // (rIn_pre + in_amt)
    k_check_0 = (r0_post * r1_post) >= (rIn_pre * rOut_pre)

    if (out_amt > out_calc_0) or (not k_check_0):
        # Observed output strictly exceeds zero-fee constant product upper bound
        excess_bps = (
            round(((out_amt - out_calc_0) * 10000) / out_calc_0, 2)
            if out_calc_0 > 0
            else 10000.0
        )
        return FeeEvaluationResult(
            min_f=-1,
            max_f=-1,
            feasible_f=[],
            is_tight=False,
            is_non_cp=True,
            excess_bps=excess_bps,
        )

    feasible_f: List[int] = []

    for f in range(101):
        fee_mult = D - f
        out_calc = (in_amt * fee_mult * rOut_pre) // (rIn_pre * D + in_amt * fee_mult)

        bal0_adj = r0_post * D - a0In * f
        bal1_adj = r1_post * D - a1In * f
        k_check = (bal0_adj * bal1_adj) >= (rIn_pre * rOut_pre * (D ** 2))

        if (out_amt <= out_calc) and k_check:
            feasible_f.append(f)

    if not feasible_f:
        return FeeEvaluationResult(
            min_f=-1,
            max_f=-1,
            feasible_f=[],
            is_tight=False,
            is_non_cp=True,
            excess_bps=0.0,
        )

    f_min = min(feasible_f)
    f_max = max(feasible_f)

    # Tight sample check: router computed exact amountOut under f_max
    out_calc_max = (in_amt * (D - f_max) * rOut_pre) // (rIn_pre * D + in_amt * (D - f_max))
    is_tight = (out_amt == out_calc_max)

    return FeeEvaluationResult(
        min_f=f_min,
        max_f=f_max,
        feasible_f=feasible_f,
        is_tight=is_tight,
        is_non_cp=False,
        excess_bps=0.0,
    )


def infer_v2_fees_for_pools(
    events_by_pool: Dict[str, List[Dict[str, Any]]],
    v2_registry: Dict[str, Dict[str, Any]],
) -> Dict[str, Any]:
    """
    Executes Step 1 and Step 2 on all registered/observed pools.
    Detects non-constant-product curve violations, parses sync/swap pairs,
    computes feasible interval intersections, and tags tight samples.
    """
    pool_records: Dict[str, Any] = {}
    all_pool_addrs = sorted(set(v2_registry.keys()) | set(events_by_pool.keys()))

    for pool_addr in all_pool_addrs:
        evts = list(events_by_pool.get(pool_addr, []))
        evts.sort(key=lambda x: (x["block"], x["tx_idx"], x["log_idx"]))
        factory = v2_registry.get(pool_addr, {}).get("factory", ZERO_ADDR)

        valid_samples: List[Dict[str, Any]] = []
        non_cp_samples: List[float] = []
        excluded_reasons: Dict[str, int] = {}
        total_swaps = 0

        for i, e in enumerate(evts):
            if e["type"] != "swap":
                continue
            total_swaps += 1

            # 1. Standard V2 pair emits Sync immediately preceding Swap in the same tx
            paired_sync = None
            if (
                i > 0
                and evts[i - 1]["type"] == "sync"
                and evts[i - 1]["block"] == e["block"]
                and evts[i - 1]["tx_idx"] == e["tx_idx"]
            ):
                paired_sync = evts[i - 1]

            if paired_sync is None:
                excluded_reasons["no_paired_sync"] = excluded_reasons.get("no_paired_sync", 0) + 1
                continue

            # Parse sync reserves (swap post reserves)
            try:
                sync_data = paired_sync["data"]
                if sync_data.startswith("0x") or sync_data.startswith("0X"):
                    sync_data = sync_data[2:]
                r0_post = int(sync_data[0:64], 16)
                r1_post = int(sync_data[64:128], 16)
            except Exception:
                excluded_reasons["corrupt_sync_data"] = excluded_reasons.get("corrupt_sync_data", 0) + 1
                continue

            # Parse swap data
            try:
                swap_data = e["data"]
                if swap_data.startswith("0x") or swap_data.startswith("0X"):
                    swap_data = swap_data[2:]
                a0In = int(swap_data[0:64], 16)
                a1In = int(swap_data[64:128], 16)
                a0Out = int(swap_data[128:192], 16)
                a1Out = int(swap_data[192:256], 16)
            except Exception:
                excluded_reasons["corrupt_swap_data"] = excluded_reasons.get("corrupt_swap_data", 0) + 1
                continue

            # Single-sided input and output check
            if (a0In > 0 and a1In > 0) or (a0Out > 0 and a1Out > 0):
                excluded_reasons["two_sided_swap"] = excluded_reasons.get("two_sided_swap", 0) + 1
                continue
            if (a0In == 0 and a1In == 0) or (a0Out == 0 and a1Out == 0):
                excluded_reasons["zero_amount"] = excluded_reasons.get("zero_amount", 0) + 1
                continue

            # Swap pre-reserves
            r0_pre = r0_post - a0In + a0Out
            r1_pre = r1_post - a1In + a1Out

            if r0_pre <= 0 or r1_pre <= 0:
                excluded_reasons["non_positive_reserves"] = excluded_reasons.get("non_positive_reserves", 0) + 1
                continue

            # Cross check with previous Sync before this transaction
            prior_sync = None
            for j in range(i - 2, -1, -1):
                if evts[j]["type"] == "sync":
                    try:
                        p_data = evts[j]["data"]
                        if p_data.startswith("0x") or p_data.startswith("0X"):
                            p_data = p_data[2:]
                        prior_sync = (int(p_data[0:64], 16), int(p_data[64:128], 16))
                    except Exception:
                        pass
                    break

            if prior_sync is not None and prior_sync != (r0_pre, r1_pre):
                excluded_reasons["cross_check_mismatch"] = excluded_reasons.get("cross_check_mismatch", 0) + 1
                continue

            # Determine trade direction
            if a0In > 0:
                in_amt, out_amt = a0In, a1Out
                rIn_pre, rOut_pre = r0_pre, r1_pre
            else:
                in_amt, out_amt = a1In, a0Out
                rIn_pre, rOut_pre = r1_pre, r0_pre

            eval_res = evaluate_candidate_fees(
                in_amt, out_amt, rIn_pre, rOut_pre, r0_post, r1_post, a0In, a1In
            )

            if eval_res.is_non_cp:
                non_cp_samples.append(eval_res.excess_bps)
                continue

            if not eval_res.feasible_f:
                excluded_reasons["no_feasible_fee"] = excluded_reasons.get("no_feasible_fee", 0) + 1
                continue

            valid_samples.append({
                "min_f": eval_res.min_f,
                "max_f": eval_res.max_f,
                "is_tight": eval_res.is_tight,
            })

        # Pool aggregation status logic
        n_valid = len(valid_samples)
        n_non_cp = len(non_cp_samples)

        if n_non_cp > 0:
            pool_status = "NON_CONSTANT_PRODUCT"
            inferred_fee_bps = None
            min_f_max = None
            feasible_interval = None
            is_intersection_empty = True
            tight_samples_count = 0
            tight_mode = None
            tight_share = 0.0
        elif total_swaps < 5:
            pool_status = "INACTIVE"
            inferred_fee_bps = None
            min_f_max = min(s["max_f"] for s in valid_samples) if valid_samples else None
            feasible_interval = [0, min_f_max] if min_f_max is not None else None
            is_intersection_empty = False
            tight_samples_count = sum(1 for s in valid_samples if s["is_tight"])
            tight_mode = None
            tight_share = 0.0
        elif n_valid < 5:
            pool_status = "DEGENERATE"
            inferred_fee_bps = None
            min_f_max = min(s["max_f"] for s in valid_samples) if valid_samples else None
            feasible_interval = [0, min_f_max] if min_f_max is not None else None
            is_intersection_empty = False
            tight_samples_count = sum(1 for s in valid_samples if s["is_tight"])
            tight_mode = None
            tight_share = 0.0
        else:
            # Active pool with >= 5 valid samples and zero non-CP violations
            min_f_max = min(s["max_f"] for s in valid_samples)
            feasible_interval = [0, min_f_max]
            is_intersection_empty = (min_f_max < 0)

            tight_samples = [s for s in valid_samples if s["is_tight"]]
            tight_counter = Counter(s["max_f"] for s in tight_samples)

            if tight_counter:
                max_freq = max(tight_counter.values())
                modes = [k for k, v in tight_counter.items() if v == max_freq]
                tight_mode = min_f_max if min_f_max in modes else modes[0]
                tight_samples_count = tight_counter[tight_mode]
                tight_share = round(tight_samples_count / n_valid, 4)

                if tight_samples_count >= 5 and tight_mode == min_f_max and min_f_max > 0:
                    pool_status = "CONSISTENT_TIGHT"
                    inferred_fee_bps = tight_mode
                else:
                    pool_status = "BOUND_ONLY"
                    inferred_fee_bps = None
            else:
                tight_mode = None
                tight_samples_count = 0
                tight_share = 0.0
                pool_status = "BOUND_ONLY"
                inferred_fee_bps = None

        pool_records[pool_addr] = {
            "pool": pool_addr,
            "factory": factory,
            "total_swaps_observed": total_swaps,
            "n_valid_samples": n_valid,
            "status": pool_status,
            "min_f_max": min_f_max,
            "feasible_interval": feasible_interval,
            "is_intersection_empty": is_intersection_empty,
            "tight_samples_count": tight_samples_count,
            "tight_mode": tight_mode,
            "tight_share": tight_share,
            "inferred_fee_bps": inferred_fee_bps,
            "inferred_fee": (
                {"numerator": inferred_fee_bps, "denominator": 10000, "bps": inferred_fee_bps}
                if inferred_fee_bps is not None
                else None
            ),
            "non_cp_samples_count": n_non_cp,
            "non_cp_excess_bps": non_cp_samples,
            "excluded_count": sum(excluded_reasons.values()),
            "exclusion_breakdown": excluded_reasons,
            "valid_samples": valid_samples,
        }

    return pool_records


def aggregate_by_factory(
    pool_records: Dict[str, Any],
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """
    Executes Step 3 and Step 4:
    Aggregates pool results by factory using interval intersection and tight sample statistics.
    Isolates factory 0x0 pools to pool_overrides section when CONSISTENT_TIGHT.
    """
    factories: Dict[str, Any] = {}
    pool_overrides: Dict[str, Any] = {}

    for pool_addr, pdata in pool_records.items():
        fac = pdata["factory"]
        if fac == ZERO_ADDR:
            if pdata["status"] == "CONSISTENT_TIGHT":
                pool_overrides[pool_addr] = pdata
            continue

        f_entry = factories.setdefault(fac, {
            "factory": fac,
            "pool_addresses": [],
            "pools_by_status": {},
            "total_swaps": 0,
            "n_valid_samples": 0,
            "all_valid_samples": [],
            "non_cp_samples_count": 0,
            "non_cp_excess_bps": [],
        })
        f_entry["pool_addresses"].append(pool_addr)
        f_entry["pools_by_status"][pdata["status"]] = (
            f_entry["pools_by_status"].get(pdata["status"], 0) + 1
        )
        f_entry["total_swaps"] += pdata["total_swaps_observed"]
        f_entry["n_valid_samples"] += pdata["n_valid_samples"]
        f_entry["all_valid_samples"].extend(pdata.get("valid_samples", []))
        f_entry["non_cp_samples_count"] += pdata.get("non_cp_samples_count", 0)
        f_entry["non_cp_excess_bps"].extend(pdata.get("non_cp_excess_bps", []))

    factory_summaries: Dict[str, Any] = {}

    for fac, data in factories.items():
        pool_count = len(data["pool_addresses"])
        total_swaps = data["total_swaps"]
        n_valid = data["n_valid_samples"]
        all_valid = data["all_valid_samples"]
        n_non_cp = data["non_cp_samples_count"]
        non_cp_excess = data["non_cp_excess_bps"]
        status_counts = data["pools_by_status"]

        inactive_pools_count = status_counts.get("INACTIVE", 0)
        degenerate_pools_count = status_counts.get("DEGENERATE", 0)
        non_cp_pools_count = status_counts.get("NON_CONSTANT_PRODUCT", 0)
        bound_only_pools_count = status_counts.get("BOUND_ONLY", 0)
        consistent_tight_pools_count = status_counts.get("CONSISTENT_TIGHT", 0)

        # Excess bps distribution summary
        excess_bps_distribution: Dict[str, int] = {}
        if non_cp_excess:
            for val in non_cp_excess:
                k = f"{round(val, 1)} bps"
                excess_bps_distribution[k] = excess_bps_distribution.get(k, 0) + 1

        if n_non_cp > 0 or non_cp_pools_count > 0:
            status = "NON_CONSTANT_PRODUCT"
            dominant_fee_bps = None
            feasible_interval = None
            min_f_max = None
            is_intersection_empty = True
            tight_samples_count = 0
            tight_mode = None
            tight_share = 0.0
        elif total_swaps < 5:
            status = "INACTIVE"
            dominant_fee_bps = None
            feasible_interval = None
            min_f_max = min(s["max_f"] for s in all_valid) if all_valid else None
            is_intersection_empty = False
            tight_samples_count = sum(1 for s in all_valid if s["is_tight"])
            tight_mode = None
            tight_share = 0.0
        elif n_valid < 5:
            status = "DEGENERATE"
            dominant_fee_bps = None
            feasible_interval = None
            min_f_max = min(s["max_f"] for s in all_valid) if all_valid else None
            is_intersection_empty = False
            tight_samples_count = sum(1 for s in all_valid if s["is_tight"])
            tight_mode = None
            tight_share = 0.0
        else:
            # Active factory with >= 5 valid samples and zero non-CP violations
            min_f_max = min(s["max_f"] for s in all_valid)
            feasible_interval = [0, min_f_max]
            is_intersection_empty = (min_f_max < 0)

            tight_samples = [s for s in all_valid if s["is_tight"]]
            tight_counter = Counter(s["max_f"] for s in tight_samples)

            if tight_counter:
                max_freq = max(tight_counter.values())
                modes = [k for k, v in tight_counter.items() if v == max_freq]
                tight_mode = min_f_max if min_f_max in modes else modes[0]
                tight_samples_count = tight_counter[tight_mode]
                tight_share = round(tight_samples_count / n_valid, 4)

                if tight_samples_count >= 5 and tight_mode == min_f_max and min_f_max > 0:
                    status = "CONSISTENT_TIGHT"
                    dominant_fee_bps = tight_mode
                else:
                    status = "BOUND_ONLY"
                    dominant_fee_bps = None
            else:
                tight_mode = None
                tight_samples_count = 0
                tight_share = 0.0
                status = "BOUND_ONLY"
                dominant_fee_bps = None

        factory_summaries[fac] = {
            "factory": fac,
            "status": status,
            "pool_count": pool_count,
            "inactive_pools_count": inactive_pools_count,
            "degenerate_pools_count": degenerate_pools_count,
            "non_cp_pools_count": non_cp_pools_count,
            "bound_only_pools_count": bound_only_pools_count,
            "consistent_tight_pools_count": consistent_tight_pools_count,
            "total_swaps": total_swaps,
            "n_valid_samples": n_valid,
            "min_f_max": min_f_max,
            "feasible_interval": feasible_interval,
            "is_intersection_empty": is_intersection_empty,
            "tight_samples_count": tight_samples_count,
            "tight_mode": tight_mode,
            "tight_share": tight_share,
            "dominant_fee_bps": dominant_fee_bps,
            "inferred_fee": (
                {"numerator": dominant_fee_bps, "denominator": 10000, "bps": dominant_fee_bps}
                if dominant_fee_bps is not None
                else None
            ),
            "non_cp_samples_count": n_non_cp,
            "non_cp_excess_bps_distribution": excess_bps_distribution,
        }

    return factory_summaries, pool_overrides


def generate_toml_fee_table(
    factory_summaries: Dict[str, Any],
    pool_overrides: Dict[str, Any],
    out_toml_path: Path,
    min_tight_share: float = 0.8,
) -> None:
    """
    Generates config/v2_fee_table.inferred.toml containing only
    factories/pools with status == CONSISTENT_TIGHT and tight_share >= min_tight_share.
    Entries with tight_share < min_tight_share are excluded and logged as comment lines.
    """
    out_toml_path.parent.mkdir(parents=True, exist_ok=True)
    lines: List[str] = [
        "# Uniswap V2 Pair Fee Table (Inferred from On-Chain Raw Capture Logs)",
        "# Generated automatically by tools/v2_fee_infer.py (Audit 14 R14-V2FEE Round 2)",
        "# Only includes factories and pools with status == CONSISTENT_TIGHT.",
        "",
    ]

    lines.append("[factories]")
    for fac, fsummary in sorted(factory_summaries.items()):
        if fsummary["status"] == "CONSISTENT_TIGHT":
            tight_share = fsummary.get("tight_share", 0.0)
            if tight_share < min_tight_share:
                lines.append(
                    f'# Excluded factory "{fac}": status=CONSISTENT_TIGHT, tight_share={tight_share} < min_tight_share={min_tight_share}'
                )
                continue
            bps = fsummary["dominant_fee_bps"]
            n_pools = fsummary["pool_count"]
            n_swaps = fsummary["n_valid_samples"]
            min_f_max = fsummary["min_f_max"]
            tight_mode = fsummary["tight_mode"]
            lines.append(f'[factories."{fac}"]')
            lines.append(f"fee_numerator = {bps}")
            lines.append("fee_denominator = 10000")
            lines.append(f"fee_bps = {bps}")
            lines.append(
                f'source = "inferred_from_logs: n_pools={n_pools}, n_swaps={n_swaps}, min_f_max={min_f_max}, tight_mode={tight_mode}, tight_share={tight_share}"'
            )
            lines.append("verified = false")
            lines.append("")

    lines.append("[pool_overrides]")
    for paddr, prec in sorted(pool_overrides.items()):
        if prec["status"] == "CONSISTENT_TIGHT":
            tight_share = prec.get("tight_share", 0.0)
            if tight_share < min_tight_share:
                lines.append(
                    f'# Excluded pool "{paddr}": status=CONSISTENT_TIGHT, tight_share={tight_share} < min_tight_share={min_tight_share}'
                )
                continue
            bps = prec["inferred_fee_bps"]
            n_swaps = prec["n_valid_samples"]
            min_f_max = prec["min_f_max"]
            tight_mode = prec["tight_mode"]
            lines.append(f'[pool_overrides."{paddr}"]')
            lines.append(f"fee_numerator = {bps}")
            lines.append("fee_denominator = 10000")
            lines.append(f"fee_bps = {bps}")
            lines.append(
                f'source = "inferred_from_logs: n_pools=1, n_swaps={n_swaps}, min_f_max={min_f_max}, tight_mode={tight_mode}, tight_share={tight_share}"'
            )
            lines.append("verified = false")
            lines.append("")

    with open(out_toml_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))


def main() -> int:
    parser = argparse.ArgumentParser(description="Infer V2 pool and factory swap fee rates from raw captures.")
    parser.add_argument(
        "--raw-dir",
        action="append",
        dest="raw_dirs",
        help="Path to raw capture directory (can specify multiple times).",
    )
    parser.add_argument(
        "--registry",
        default="data/pool_registry.json",
        help="Path to pool registry JSON file.",
    )
    parser.add_argument(
        "--out",
        default="reports/V2_FEE_INFERENCE.json",
        help="Path to output inference report JSON.",
    )
    parser.add_argument(
        "--fee-table-out",
        default="config/v2_fee_table.inferred.toml",
        help="Path to output inferred fee table TOML.",
    )
    parser.add_argument(
        "--min-tight-share",
        type=float,
        default=0.8,
        help="Minimum tight_share threshold for CONSISTENT_TIGHT entries (default: 0.8).",
    )

    args = parser.parse_args()

    # Dynamic calculation of canonical topic hashes (never hardcoded hex literals)
    swap_topic = compute_keccak256_hex(SWAP_EVENT_SIGNATURE)
    sync_topic = compute_keccak256_hex(SYNC_EVENT_SIGNATURE)

    registry_path = Path(args.registry).resolve()
    v2_registry = parse_v2_pools_from_registry(registry_path)
    v2_pool_addrs = set(v2_registry.keys())

    raw_dir_paths: List[Path] = []
    if args.raw_dirs:
        for d in args.raw_dirs:
            raw_dir_paths.append(Path(d).resolve())
    else:
        raw_dir_paths.append(Path("data/raw_capture").resolve())

    events_by_pool, scan_stats = scan_raw_captures(
        raw_dir_paths, v2_pool_addrs, swap_topic, sync_topic
    )

    pool_records = infer_v2_fees_for_pools(events_by_pool, v2_registry)
    factory_summaries, pool_overrides = aggregate_by_factory(pool_records)

    out_report_path = Path(args.out).resolve()
    out_report_path.parent.mkdir(parents=True, exist_ok=True)

    out_toml_path = Path(args.fee_table_out).resolve()
    generate_toml_fee_table(
        factory_summaries,
        pool_overrides,
        out_toml_path,
        min_tight_share=args.min_tight_share,
    )

    report_payload = {
        "execution_summary": {
            "v2_pools_in_registry_count": len(v2_registry),
            "v2_pools_observed_count": len(events_by_pool),
            "raw_files_scanned_count": scan_stats["raw_files_scanned"],
            "eth_getlogs_records_count": scan_stats["eth_getlogs_records"],
            "matched_v2_swap_logs_count": scan_stats["v2_swap_logs_matched"],
            "matched_v2_sync_logs_count": scan_stats["v2_sync_logs_matched"],
            "output_fee_table_path": str(out_toml_path.name),
            "min_tight_share": args.min_tight_share,
        },
        "factories": factory_summaries,
        "pools": pool_records,
        "pool_overrides": pool_overrides,
    }

    with open(out_report_path, "w", encoding="utf-8") as f:
        json.dump(report_payload, f, indent=2)

    # Print summary table to stdout conforming to anti-fabrication guidelines
    print("=" * 72)
    print("  V2 Fee Inference Execution Summary (Audit 14 R14-V2FEE Round 2)")
    print("=" * 72)
    print(f"V2 Pools in Registry:       {len(v2_registry)}")
    print(f"V2 Pools Observed in Logs:  {len(events_by_pool)}")
    print(f"Files Scanned:              {scan_stats['raw_files_scanned']}")
    print(f"Swap Logs Matched:          {scan_stats['v2_swap_logs_matched']}")
    print(f"Sync Logs Matched:          {scan_stats['v2_sync_logs_matched']}")
    print("-" * 72)
    print("Factory Breakdown:")
    for fac, fsum in sorted(factory_summaries.items()):
        status = fsum["status"]
        n_p = fsum["pool_count"]
        n_inactive = fsum["inactive_pools_count"]
        n_s = fsum["total_swaps"]
        n_valid = fsum["n_valid_samples"]
        min_f = fsum["min_f_max"]
        iv = fsum["feasible_interval"]
        empty = fsum["is_intersection_empty"]
        t_count = fsum["tight_samples_count"]
        t_mode = fsum["tight_mode"]
        t_share = fsum["tight_share"]
        dom = fsum["dominant_fee_bps"]
        print(f"  Factory: {fac}")
        print(f"    Status: {status} | Pools: {n_p} (Inactive: {n_inactive}) | Swaps: {n_s} (Valid: {n_valid})")
        print(f"    Min f_max: {min_f} | Feasible Interval: {iv} | Intersection Empty: {empty}")
        print(f"    Tight Samples: {t_count} | Tight Mode: {t_mode} | Tight Share: {t_share} | Dominant BPS: {dom}")
        if status == "NON_CONSTANT_PRODUCT":
            n_ncp = fsum["non_cp_samples_count"]
            dist = fsum.get("non_cp_excess_bps_distribution", {})
            print(f"    NON_CONSTANT_PRODUCT: {n_ncp} violations | Excess BPS Dist: {dist}")
    print("-" * 72)
    print(f"Pool Overrides (Factory 0x0 CONSISTENT_TIGHT): {len(pool_overrides)}")
    print(f"Inference Report saved: {out_report_path}")
    print(f"Fee Table saved:        {out_toml_path}")
    print("=" * 72)

    return 0


if __name__ == "__main__":
    sys.exit(main())
