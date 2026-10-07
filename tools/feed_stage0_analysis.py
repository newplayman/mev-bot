#!/usr/bin/env python3
"""
tools/feed_stage0_analysis.py
Offline Stage 0 Feed & Competitor Analysis Script.

Conforms strictly to Anti-Falsification Rules:
1. No pre-written conclusion sentences. All statements are dynamically assembled from metric variables.
   Negative conclusions are acceptable and expected where data warrants.
2. No adjectives without computations. All comparisons strictly provide values and differences.
3. Explicit DEGENERATE handling when denominators are near zero or sample size n is too small.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Feed Stage 0 Offline Analysis")
    parser.add_argument(
        "--artifacts",
        type=str,
        default="/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts",
        help="Path to mev-bot-artifacts data root",
    )
    parser.add_argument(
        "--outdir",
        type=str,
        default="",
        help="Output directory (defaults to <artifacts>/ops/t2/feed/T001-logs)",
    )
    return parser.parse_args()


def calc_stats(values: List[float]) -> Dict[str, Any]:
    """Calculates statistics preserving negative values and reporting DEGENERATE / LOW_N."""
    n = len(values)
    if n == 0:
        return {
            "n": 0,
            "min": None,
            "p50": None,
            "p90": None,
            "p95": None,
            "max": None,
            "mean": None,
            "std": None,
            "status": "DEGENERATE",
            "reason": "n = 0",
        }

    vals = sorted(values)

    def percentile(p: float) -> float:
        if n == 1:
            return float(vals[0])
        k = (n - 1) * (p / 100.0)
        f = int(k)
        c = min(f + 1, n - 1)
        d = k - f
        return float(vals[f] + d * (vals[c] - vals[f]))

    mean_val = float(sum(vals) / n)
    if n > 1:
        var_val = float(sum((x - mean_val) ** 2 for x in vals) / (n - 1))
        std_val = float(math.sqrt(max(0.0, var_val)))
    else:
        var_val = 0.0
        std_val = 0.0

    if n < 30:
        status = "DEGENERATE"
        reason = f"n = {n} (< 30), sample too small for robust percentile inference"
    elif var_val == 0.0:
        status = "DEGENERATE"
        reason = "variance is zero"
    else:
        status = "DESCRIPTIVE"
        reason = None

    res: Dict[str, Any] = {
        "n": n,
        "min": float(vals[0]),
        "p50": percentile(50.0),
        "p90": percentile(90.0),
        "p95": percentile(95.0),
        "max": float(vals[-1]),
        "negative_n": sum(v < 0 for v in values),
        "mean": mean_val,
        "std": std_val,
        "status": status,
    }
    if reason:
        res["reason"] = reason
    return res


def run_analysis(artifacts_root: Path, out_dir: Path) -> Dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)

    # ---------------------------------------------------------
    # Batch 1: Audit input files
    # ---------------------------------------------------------
    audit_specs = [
        ("t007_feed_pmd", artifacts_root / "ops/t2/p4/T007-logs/feed-subscription-pmd.jsonl"),
        ("t007_subscription_15min", artifacts_root / "ops/t2/p4/T007-logs/subscription-15min.jsonl"),
        ("t007_rpc_blocks", artifacts_root / "ops/t2/p4/T007-logs/rpc-blocks.jsonl"),
        ("t008_observation_15min", artifacts_root / "ops/t2/p4/T008-logs/observation-15min.jsonl"),
        ("t009_per_order", artifacts_root / "ops/t2/p4/T009-logs/per_order.jsonl"),
        ("t009_rpc_round1", artifacts_root / "ops/t2/p4/T009-logs/rpc-round1.jsonl"),
        ("t009_rpc_pool_swaps", artifacts_root / "ops/t2/p4/T009-logs/rpc-pool-swaps.jsonl"),
        ("t009_guard_competitor", artifacts_root / "ops/t2/p4/T009-logs/guard_and_competitor_analysis.json"),
    ]

    audit_summary: Dict[str, Any] = {}
    for key, path in audit_specs:
        exists = path.exists()
        size_bytes = path.stat().st_size if exists else 0
        line_count = 0
        if exists:
            with open(path, "rb") as f:
                line_count = sum(1 for _ in f)
        audit_summary[key] = {
            "path": str(path),
            "exists": exists,
            "size_bytes": size_bytes,
            "line_count": line_count,
        }

    # Audit engine diags
    diag_paths = [
        artifacts_root / "ops/t2/p4/T009-logs/node-snapshot/run/canary/diag/engine_diag.jsonl",
        artifacts_root / "ops/t2/p4/T009-logs/node-snapshot/run/window/diag/engine_diag.000000.jsonl",
        artifacts_root / "ops/t2/p4/T009-logs/node-snapshot/run/window/diag/engine_diag.jsonl",
    ]
    diag_audit: List[Dict[str, Any]] = []
    for dp in diag_paths:
        exists = dp.exists()
        diag_audit.append({
            "path": str(dp),
            "exists": exists,
            "size_bytes": dp.stat().st_size if exists else 0,
            "line_count": sum(1 for _ in open(dp, "rb")) if exists else 0,
        })
    audit_summary["t009_engine_diags"] = diag_audit

    # ---------------------------------------------------------
    # Batch 2: Recompute 26 orders quote block feed -> t_log_recv
    # ---------------------------------------------------------
    # Load orders
    orders_path = artifacts_root / "ops/t2/p4/T009-logs/per_order.jsonl"
    orders_raw: List[Dict[str, Any]] = []
    with open(orders_path, "r", encoding="utf-8") as f:
        for line in f:
            if line.strip():
                orders_raw.append(json.loads(line))

    # Load T007 feed map
    t007_feed_map: Dict[int, Dict[str, Any]] = {}
    t007_feed_path = artifacts_root / "ops/t2/p4/T007-logs/feed-subscription-pmd.jsonl"
    t007_min_mono: Optional[int] = None
    with open(t007_feed_path, "r", encoding="utf-8") as f:
        for line in f:
            d = json.loads(line)
            if d.get("kind") == "feed":
                seq = int(d["seq"])
                mono = int(d["mono_ns"])
                if t007_min_mono is None or mono < t007_min_mono:
                    t007_min_mono = mono
                if seq not in t007_feed_map:
                    t007_feed_map[seq] = d

    t007_warmup_cut = (t007_min_mono + 5_000_000_000) if t007_min_mono is not None else 0
    t007_block_min = min(t007_feed_map.keys()) if t007_feed_map else None
    t007_block_max = max(t007_feed_map.keys()) if t007_feed_map else None

    # Load T008 feed map
    t008_feed_map: Dict[int, Dict[str, Any]] = {}
    t008_feed_path = artifacts_root / "ops/t2/p4/T008-logs/observation-15min.jsonl"
    t008_min_mono: Optional[int] = None
    with open(t008_feed_path, "r", encoding="utf-8") as f:
        for line in f:
            d = json.loads(line)
            if d.get("kind") == "feed":
                seq = int(d["seq"])
                mono = int(d["mono_ns"])
                if t008_min_mono is None or mono < t008_min_mono:
                    t008_min_mono = mono
                if seq not in t008_feed_map:
                    t008_feed_map[seq] = d

    t008_warmup_cut = (t008_min_mono + 5_000_000_000) if t008_min_mono is not None else 0
    t008_block_min = min(t008_feed_map.keys()) if t008_feed_map else None
    t008_block_max = max(t008_feed_map.keys()) if t008_feed_map else None

    analysis_orders: List[Dict[str, Any]] = []
    t007_leads_post_warmup: List[float] = []
    t008_leads_post_warmup: List[float] = []
    t007_all_matched_leads: List[float] = []
    t008_all_matched_leads: List[float] = []

    for o in orders_raw:
        oid = o["order_id"]
        nonce = o["nonce"]
        stage = o.get("stage", "window")
        qb = o["quote_block"]
        lb = o.get("landed_block")
        k = o.get("k", (lb - qb) if lb is not None else None)
        t_log_recv = o["t_log_recv_mono_ns"]
        trig_tx = o.get("trigger_tx_hash")  # Expected null

        # Match T007
        t007_match: Dict[str, Any] = {
            "source": "T007-feed-pmd",
            "matched": False,
            "feed_mono_ns": None,
            "lead_ms": None,
            "in_warmup_5s": None,
            "missing_reason": None,
        }
        if qb in t007_feed_map:
            frec = t007_feed_map[qb]
            f_mono = int(frec["mono_ns"])
            diff_ms = (t_log_recv - f_mono) / 1e6
            in_warm = f_mono < t007_warmup_cut
            t007_match.update({
                "matched": True,
                "feed_mono_ns": f_mono,
                "lead_ms": diff_ms,
                "in_warmup_5s": in_warm,
            })
            t007_all_matched_leads.append(diff_ms)
            if not in_warm:
                t007_leads_post_warmup.append(diff_ms)
            else:
                t007_match["missing_reason"] = "EXCLUDED_BY_WARMUP_5S"
        else:
            if t007_block_min is not None and qb < t007_block_min:
                t007_match["missing_reason"] = f"OUT_OF_WINDOW_BEFORE (qb={qb} < min={t007_block_min}, diff={t007_block_min - qb})"
            elif t007_block_max is not None and qb > t007_block_max:
                t007_match["missing_reason"] = f"OUT_OF_WINDOW_AFTER (qb={qb} > max={t007_block_max}, diff={qb - t007_block_max})"
            else:
                t007_match["missing_reason"] = "MISSING_IN_WINDOW"

        # Match T008
        t008_match: Dict[str, Any] = {
            "source": "T008-observation-feed",
            "matched": False,
            "feed_mono_ns": None,
            "lead_ms": None,
            "in_warmup_5s": None,
            "missing_reason": None,
        }
        if qb in t008_feed_map:
            frec = t008_feed_map[qb]
            f_mono = int(frec["mono_ns"])
            diff_ms = (t_log_recv - f_mono) / 1e6
            in_warm = f_mono < t008_warmup_cut
            t008_match.update({
                "matched": True,
                "feed_mono_ns": f_mono,
                "lead_ms": diff_ms,
                "in_warmup_5s": in_warm,
            })
            t008_all_matched_leads.append(diff_ms)
            if not in_warm:
                t008_leads_post_warmup.append(diff_ms)
            else:
                t008_match["missing_reason"] = "EXCLUDED_BY_WARMUP_5S"
        else:
            if t008_block_min is not None and qb < t008_block_min:
                t008_match["missing_reason"] = f"OUT_OF_WINDOW_BEFORE (qb={qb} < min={t008_block_min}, diff={t008_block_min - qb})"
            elif t008_block_max is not None and qb > t008_block_max:
                t008_match["missing_reason"] = f"OUT_OF_WINDOW_AFTER (qb={qb} > max={t008_block_max}, diff={qb - t008_block_max})"
            else:
                t008_match["missing_reason"] = "MISSING_IN_WINDOW"

        order_entry = {
            "order_id": oid,
            "stage": stage,
            "nonce": nonce,
            "quote_block": qb,
            "landed_block": lb,
            "k": k,
            "trigger_tx_hash": trig_tx,
            "trigger_attribution_status": "AVAILABLE_HASH" if trig_tx else "UNATTRIBUTABLE_NULL_HASH",
            "t_log_recv_mono_ns": t_log_recv,
            "t007_match": t007_match,
            "t008_match": t008_match,
            "timing_interpretation_boundary": (
                "Same-node CLOCK_MONOTONIC block-level seq proxy only. "
                "Because original feed lacks l2Msg payload and engine trigger_tx_hash is null, "
                "this must NOT be claimed as authentic per-transaction lead time."
            ),
        }
        analysis_orders.append(order_entry)

    # Write analysis-orders.jsonl
    orders_out_path = out_dir / "analysis-orders.jsonl"
    with open(orders_out_path, "w", encoding="utf-8") as f:
        for row in analysis_orders:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")

    # Coverage gap check for T008:
    # Check all trigger blocks vs diag records
    # Total feed blocks in T008: len(t008_feed_map)
    # Check how many distinct blocks are covered by engine diag order_timing vs rejected_plan etc.
    diag_blocks_seen = set()
    diag_order_timing_blocks = set()
    for dp in diag_paths:
        if not dp.exists():
            continue
        with open(dp, "r", encoding="utf-8") as f:
            for line in f:
                try:
                    dj = json.loads(line)
                    tag = dj.get("tag")
                    oid = dj.get("order_id")
                    # If it's an order_timing event, find matching order quote_block
                    if tag == "order_timing":
                        for o in orders_raw:
                            if o["order_id"] == oid:
                                diag_order_timing_blocks.add(o["quote_block"])
                except Exception:
                    pass

    t008_total_blocks = len(t008_feed_map)
    t008_timing_covered_blocks = len([b for b in diag_order_timing_blocks if b in t008_feed_map])
    t008_coverage_gap_ratio = (
        (t008_total_blocks - t008_timing_covered_blocks) / t008_total_blocks
        if t008_total_blocks > 0
        else 1.0
    )

    t007_stats_post_warmup = calc_stats(t007_leads_post_warmup)
    t008_stats_post_warmup = calc_stats(t008_leads_post_warmup)
    t007_stats_all = calc_stats(t007_all_matched_leads)
    t008_stats_all = calc_stats(t008_all_matched_leads)

    # ---------------------------------------------------------
    # Batch 3: Trigger morphology & Swap Candidate Classification
    # ---------------------------------------------------------
    # Load rpc-round1 full txs and rpc-blocks
    full_txs: Dict[str, Dict[str, Any]] = {}
    r1_path = artifacts_root / "ops/t2/p4/T009-logs/rpc-round1.jsonl"
    if r1_path.exists():
        with open(r1_path, "r", encoding="utf-8") as f:
            for line in f:
                d = json.loads(line)
                m = d.get("method")
                res = d.get("response", {}).get("result")
                if m == "eth_getTransactionByHash" and isinstance(res, dict):
                    full_txs[res["hash"].lower()] = res
                elif m == "eth_getBlockByNumber" and isinstance(res, dict):
                    for tx in res.get("transactions", []):
                        if isinstance(tx, dict) and "hash" in tx:
                            full_txs[tx["hash"].lower()] = tx

    blocks_path = artifacts_root / "ops/t2/p4/T007-logs/rpc-blocks.jsonl"
    if blocks_path.exists():
        with open(blocks_path, "r", encoding="utf-8") as f:
            for line in f:
                d = json.loads(line)
                m = d.get("method")
                res = d.get("response", {}).get("result")
                if m == "eth_getBlockByNumber" and isinstance(res, dict):
                    for tx in res.get("transactions", []):
                        if isinstance(tx, dict) and "hash" in tx:
                            full_txs[tx["hash"].lower()] = tx

    # Load order pools
    order_pools_path = artifacts_root / "ops/t2/p4/T009-logs/order-pools.json"
    pools_by_order: Dict[str, List[str]] = {}
    all_order_pools: set[str] = set()
    if order_pools_path.exists():
        for r in json.load(open(order_pools_path, "r", encoding="utf-8")):
            p_list = [p.lower() for p in r.get("pools", [])]
            pools_by_order[r["order_id"]] = p_list
            all_order_pools.update(p_list)

    # Load swap candidates from rpc-pool-swaps.jsonl
    swaps_path = artifacts_root / "ops/t2/p4/T009-logs/rpc-pool-swaps.jsonl"
    cur_oid: Optional[str] = None
    all_swap_candidates: Dict[Tuple[int, str], Dict[str, Any]] = {}
    with open(swaps_path, "r", encoding="utf-8") as f:
        for line in f:
            d = json.loads(line)
            if d.get("kind") == "query_order":
                cur_oid = d["order_id"]
            elif d.get("method") == "eth_getLogs":
                for log_item in d.get("response", {}).get("result", []):
                    b_num = int(log_item["blockNumber"], 16)
                    tx_h = log_item["transactionHash"].lower()
                    key = (b_num, tx_h)
                    if key not in all_swap_candidates:
                        all_swap_candidates[key] = {
                            "block": b_num,
                            "tx_hash": tx_h,
                            "orders": set(),
                            "logs": [],
                        }
                    if cur_oid:
                        all_swap_candidates[key]["orders"].add(cur_oid)
                    all_swap_candidates[key]["logs"].append(log_item)

    # Load guard & competitor analysis for quote-block specific candidates
    gca_path = artifacts_root / "ops/t2/p4/T009-logs/guard_and_competitor_analysis.json"
    gca_data: Dict[str, Any] = json.load(open(gca_path, "r", encoding="utf-8")) if gca_path.exists() else {}

    quote_block_candidates: Dict[Tuple[int, str], Dict[str, Any]] = {}
    two_pool_same_quote_candidates: Dict[Tuple[int, str], Dict[str, Any]] = {}

    for o_data in gca_data.get("orders", []):
        qb = o_data["quote_block"]
        for sp in o_data.get("swap_positions", []):
            if sp["block"] == qb:
                key = (qb, sp["tx_hash"].lower())
                if key not in quote_block_candidates:
                    quote_block_candidates[key] = {
                        "block": qb,
                        "tx_hash": sp["tx_hash"].lower(),
                        "orders": set(),
                        "swap_info": sp,
                    }
                quote_block_candidates[key]["orders"].add(o_data["order_id"])

        for tp in o_data.get("same_quote_two_pool_transactions", []):
            key = (tp["block"], tp["tx_hash"].lower())
            two_pool_same_quote_candidates[key] = tp

    # Classification rules:
    # Standard router verified addresses:
    # 0xcaf681a66d020601342297493863e78c959e5cb2: Uniswap V3 SwapRouter02 (in config/contracts.toml)
    # 0x8876789976decbfcbbbe364623c63652db8c0904: Uniswap Universal Router (in tools/pool_registry.py & chain deployment)
    # Aggregator / Multicall verified addresses:
    # 0x4337084d9e255ff0702461cf8895ce9e3b5ff108: ERC-4337 EntryPoint v0.6 (handleOps selector 0x765e827f)
    # 0x0000000071727de22e5e9d8baf0edac6f37da032: ERC-4337 EntryPoint v0.7 (handleOps selector 0x765e827f)
    # V4 PoolManager: 0x8366a39cc670b4001a1121b8f6a443a643e40951
    # V4 PositionManager: 0x58daec3116aae6d93017baaea7749052e8a04fa7

    VERIFIED_STANDARD_ROUTERS = {
        "0xcaf681a66d020601342297493863e78c959e5cb2": "Uniswap V3 SwapRouter02 (contracts.toml verified)",
        "0x8876789976decbfcbbbe364623c63652db8c0904": "Uniswap Universal Router (pool_registry.py verified)",
    }
    VERIFIED_AGGREGATOR_OR_MULTICALL = {
        
        
    }
    VERIFIED_V4_MANAGERS = {
        "0x8366a39cc670b4001a1121b8f6a443a643e40951": "Uniswap V4 PoolManager",
        "0x58daec3116aae6d93017baaea7749052e8a04fa7": "Uniswap V4 PositionManager",
    }

    DIRECT_POOL_SELECTORS = {
        "0x022c0d9f": "V2_swap",
        "0x128acb08": "V3_swap",
    }

    def classify_candidate(
        block: int, tx_hash: str, candidate_data: Dict[str, Any]
    ) -> Dict[str, Any]:
        tx_info = full_txs.get(tx_hash)
        if not tx_info:
            return {
                "block": block,
                "tx_hash": tx_hash,
                "category": "missing",
                "missing_reason": "tx_not_found_in_rpc_snapshots",
                "evidence": "RPC snapshot contains no receipt/tx row for this hash",
            }

        to_addr = tx_info.get("to")
        inp = tx_info.get("input", "")
        if to_addr is None:
            return {
                "block": block,
                "tx_hash": tx_hash,
                "category": "missing",
                "missing_reason": "contract_creation_null_to",
                "evidence": "tx.to is null (contract deployment transaction)",
            }

        to_l = to_addr.lower()
        sel = inp[:10].lower() if len(inp) >= 10 else ("short_input" if inp else "empty_input")

        # 1. Direct pool swap
        if to_l in all_order_pools:
            if sel in DIRECT_POOL_SELECTORS:
                return {
                    "block": block,
                    "tx_hash": tx_hash,
                    "category": "direct_pool_swap",
                    "to": to_l,
                    "selector": sel,
                    "evidence": f"to is order pool ({to_l}) and selector matches {DIRECT_POOL_SELECTORS[sel]}",
                }
            else:
                return {
                    "block": block,
                    "tx_hash": tx_hash,
                    "category": "other_or_unknown",
                    "to": to_l,
                    "selector": sel,
                    "evidence": f"to is order pool ({to_l}) but selector {sel} is not a recognized swap",
                }

        # 2. Standard router
        if to_l in VERIFIED_STANDARD_ROUTERS:
            return {
                "block": block,
                "tx_hash": tx_hash,
                "category": "configured_router",
                "to": to_l,
                "selector": sel,
                "evidence": f"repository-configured target {VERIFIED_STANDARD_ROUTERS[to_l]}, selector={sel}; deployed bytecode not independently verified",
            }

        # 3. Aggregator / multicall
        if to_l in VERIFIED_AGGREGATOR_OR_MULTICALL:
            return {
                "block": block,
                "tx_hash": tx_hash,
                "category": "bundle_or_multicall_hint",
                "to": to_l,
                "selector": sel,
                "evidence": f"to matches verified aggregator/multicall {VERIFIED_AGGREGATOR_OR_MULTICALL[to_l]}, selector={sel}",
            }

        # Check multicall selector on unidentified targets
        if sel in ("0xac9650d8", "0x5ae401dc", "0x765e827f"):
            return {
                "block": block,
                "tx_hash": tx_hash,
                "category": "bundle_or_multicall_hint",
                "to": to_l,
                "selector": sel,
                "evidence": f"selector {sel} indicates multicall/bundle, but target contract {to_l} lacks verified official router identity",
            }

        # 4. V4 / hooked
        if to_l in VERIFIED_V4_MANAGERS:
            return {
                "block": block,
                "tx_hash": tx_hash,
                "category": "v4_manager_target_hook_unknown",
                "to": to_l,
                "selector": sel,
                "evidence": f"to matches configured {VERIFIED_V4_MANAGERS[to_l]}; hook status not established",
            }

        # 5. Other / unknown
        return {
            "block": block,
            "tx_hash": tx_hash,
            "category": "other_or_unknown",
            "to": to_l,
            "selector": sel,
            "evidence": (
                f"to={to_l} is not in verified official router registry; selector={sel}; "
                "no deployed bytecode / ABI evidence available in offline snapshots to classify as standard router; "
                "selector alone does NOT suffice to assert protocol identity."
            ),
        }

    # Classify all 219 pool swap candidates
    classified_all_swaps: List[Dict[str, Any]] = []
    for (b, h), cdata in all_swap_candidates.items():
        classified_all_swaps.append(classify_candidate(b, h, cdata))

    # Classify the 45 quote-block specific candidates
    classified_quote_swaps: List[Dict[str, Any]] = []
    for (b, h), cdata in quote_block_candidates.items():
        classified_quote_swaps.append(classify_candidate(b, h, cdata))

    # Classify the 18 same-quote two-pool candidate txs
    classified_two_pool_txs: List[Dict[str, Any]] = []
    for (b, h), tp in two_pool_same_quote_candidates.items():
        classified_two_pool_txs.append(classify_candidate(b, h, tp))

    # Parent review: pool execution and outer routing are separate evidence axes.
    topics_by_key = defaultdict(set)
    pool_ids_by_key = defaultdict(set)
    for order in gca_data.get("orders", []):
        for sp in order.get("swap_positions", []):
            if sp["block"] == order["quote_block"]:
                key = (sp["block"], sp["tx_hash"].lower())
                topics_by_key[key].add(sp.get("topic"))
                if len(sp.get("pool", "")) == 66:
                    pool_ids_by_key[key].add(sp["pool"])
    v4_topic = "0x40e9cecb9f5f1f1c5b9c97dec2917b7ee92e57ba5563708daca94dd84ad7112f"
    for items in [classified_quote_swaps, classified_two_pool_txs]:
        for item in items:
            key = (item["block"], item["tx_hash"])
            item["related_pool_v4_touched"] = v4_topic in topics_by_key[key]
            item["related_v4_pool_ids"] = sorted(pool_ids_by_key[key])
            item["hook_status"] = "UNKNOWN" if item["related_pool_v4_touched"] else "NOT_APPLICABLE"
    candidate_v4_n = sum(x["related_pool_v4_touched"] for x in classified_quote_swaps)
    attributed_n = sum(bool(o.get("trigger_tx_hash")) for o in orders_raw)

    def summarize_categories(items: List[Dict[str, Any]]) -> Dict[str, Any]:
        counts = Counter(x["category"] for x in items)
        total = len(items)
        shares = {cat: (counts[cat] / total if total > 0 else 0.0) for cat in counts}
        return {
            "denominator_total_candidates": total,
            "counts": dict(counts),
            "shares": shares,
            "rule_advisory": "Candidate classification proportions must NOT be claimed as authentic engine trigger coverage.",
        }

    morphology_summary = {
        "engine_trigger_attribution": {
            "total_orders": len(orders_raw),
            "orders_with_valid_trigger_tx_hash": attributed_n,
            "orders_with_null_trigger_tx_hash": len(orders_raw)-attributed_n,
            "attribution_ratio": attributed_n / len(orders_raw) if orders_raw else None,
            "status": "UNATTRIBUTABLE" if not attributed_n else "PARTIAL_ATTRIBUTION",
            "reason": f"Available trigger hashes: {attributed_n}/{len(orders_raw)}; no inferred hash is filled.",
        },
        "quote_block_guard_pool_swap_candidates": summarize_categories(classified_quote_swaps),
        "pool_execution_axis": {"candidate_n": len(classified_quote_swaps), "v4_touched_n": candidate_v4_n, "v4_share": candidate_v4_n / len(classified_quote_swaps) if classified_quote_swaps else None, "hook_status": "UNKNOWN"},
        "same_quote_two_pool_candidates": summarize_categories(classified_two_pool_txs),
        "unfiltered_query_transactions_diagnostic": summarize_categories(classified_all_swaps),
    }

    # ---------------------------------------------------------
    # Batch 4: T007 & T009 Competitor Comparison & Analysis
    # ---------------------------------------------------------
    # Build per-block competitor and trigger structure
    competitor_blocks: List[Dict[str, Any]] = []

    # Map order details by quote_block
    orders_by_qb: Dict[int, List[Dict[str, Any]]] = defaultdict(list)
    for o_data in gca_data.get("orders", []):
        orders_by_qb[o_data["quote_block"]].append(o_data)

    for qb in sorted(orders_by_qb.keys()):
        block_orders = orders_by_qb[qb]
        # Find two pool tx for this block if any
        two_pool_items = []
        for o_data in block_orders:
            for tp in o_data.get("same_quote_two_pool_transactions", []):
                two_pool_items.append(tp)

        # De-duplicate two pool txs
        unique_two_pool = {}
        for tp in two_pool_items:
            unique_two_pool[tp["tx_hash"]] = tp

        # Trigger candidates in this quote block
        block_candidates = [c for c in classified_quote_swaps if c["block"] == qb]

        # Swap positions in this quote block
        quote_swap_positions = []
        for o_data in block_orders:
            for sp in o_data.get("swap_positions", []):
                if sp["block"] == qb:
                    quote_swap_positions.append(sp)

        # Sort pool logs sequence by transactionIndex and logIndex
        quote_swap_positions.sort(key=lambda x: (x.get("index", 0), x.get("log_index", 0)))

        # Our orders landed status
        our_orders_info = []
        for o_data in block_orders:
            our_orders_info.append({
                "order_id": o_data["order_id"],
                "nonce": o_data["nonce"],
                "k": o_data["k"],
                "skip_guard_index": o_data.get("skip_guard_index"),
                "skip_observed": str(o_data.get("skip_observed")),
                "quote_guard_outside_by_last_swap": o_data.get("quote_guard_outside_by_last_swap"),
            })

        block_record = {
            "quote_block": qb,
            "orders": our_orders_info,
            "two_pool_competitor_txs": list(unique_two_pool.values()),
            "trigger_candidates": block_candidates,
            "pool_swap_events_sequence": [
                {
                    "tx_hash": sp["tx_hash"],
                    "tx_index": sp["index"],
                    "log_index": sp["log_index"],
                    "pool": sp["pool"],
                    "topic": sp.get("topic"),
                    "from": sp.get("from"),
                    "to": sp.get("to"),
                }
                for sp in quote_swap_positions
            ],
            "mechanistic_interpretation": {
                "block_level_causality": (
                    "A complete feed message already contains an ordered transaction sequence. "
                    "When our engine observes complete block transactions from feed, that block "
                    "has already been ordered; subsequent simulation cannot retroactively insert into that observed sequence."
                ),
                "order_positioning_caveat": (
                    "A competitor transaction appearing earlier in the same block does NOT prove feed or "
                    "sequencer privilege. Alternative unexcluded explanations include: pre-quote user intents, "
                    "unrelated prior transactions in block, earlier private peering connections, or concurrent RPC bursts."
                ),
                "profitability_caveat": (
                    "Observation of pool Swap events alone proves only state transition occurred; "
                    "it does NOT prove closed-loop cyclic arbitrage, nor does it prove net profitability "
                    "without multi-leg balance flow accounting and gas cost deduction."
                ),
            },
        }
        competitor_blocks.append(block_record)

    competitor_output = {
        "summary": {
            "total_blocks_with_orders": len(competitor_blocks),
            "blocks_with_same_quote_two_pool_tx": sum(
                bool(b["two_pool_competitor_txs"]) for b in competitor_blocks
            ),
            "total_same_quote_two_pool_tx_count": len(two_pool_same_quote_candidates),
            "total_quote_swap_candidate_tx_count": len(quote_block_candidates),
        },
        "advisory_rules": [
            "Proximity of competitor tx within quote block does NOT prove sequencer or feed insider status.",
            "Post-block broadcast delivery precludes same-block inclusion for reactive orders.",
            "Pool logs alone do NOT constitute proof of realized arbitrage profit.",
        ],
        "blocks": competitor_blocks,
    }

    # Write analysis-competitors.json
    comp_out_path = out_dir / "analysis-competitors.json"
    with open(comp_out_path, "w", encoding="utf-8") as f:
        json.dump(competitor_output, f, indent=2, ensure_ascii=False)

    # ---------------------------------------------------------
    # Batch 2/3 Aggregate result output: analysis-result.json
    # ---------------------------------------------------------
    result_output = {
        "audit_metadata": {
            "artifacts_root": str(artifacts_root),
            "outdir": str(out_dir),
            "input_file_audit": audit_summary,
        },
        "order_lead_time_distribution": {
            "total_orders": len(orders_raw),
            "t007_source": {
                "source_file": "feed-subscription-pmd.jsonl",
                "matched_count": len(t007_all_matched_leads),
                "warmup_excluded_count": len(t007_all_matched_leads) - len(t007_leads_post_warmup),
                "post_warmup_effective_count": len(t007_leads_post_warmup),
                "distribution_post_warmup_ms": t007_stats_post_warmup,
                "distribution_all_matched_ms": t007_stats_all,
            },
            "t008_source": {
                "source_file": "observation-15min.jsonl",
                "matched_count": len(t008_all_matched_leads),
                "warmup_excluded_count": len(t008_all_matched_leads) - len(t008_leads_post_warmup),
                "post_warmup_effective_count": len(t008_leads_post_warmup),
                "distribution_post_warmup_ms": t008_stats_post_warmup,
                "distribution_all_matched_ms": t008_stats_all,
            },
            "dual_source_overlap_count": sum(x["t007_match"]["matched"] and x["t008_match"]["matched"] for x in analysis_orders),
            "dual_source_independent_retained": True,
            "timing_basis": "CLOCK_MONOTONIC_SAME_NODE_PROXY_ONLY",
        },
        "t008_coverage_gap": {
            "total_feed_blocks_in_t008": t008_total_blocks,
            "engine_diag_order_timing_blocks_in_t008": t008_timing_covered_blocks,
            "order_timing_absent_share_of_all_feed_blocks": t008_coverage_gap_ratio,
            "trigger_blocks_total": None,
            "true_trigger_coverage_ratio": None,
            "denominator_note": "All feed blocks are not all our-pool trigger blocks; no trigger missing rate can be derived.",
            
            "diag_non_timing_records_warning": (
                "Other diag tags (rejected_plan, PLAN_TAX_UNKNOWN, refused_gate) record order_id='pre-adapter' "
                "without blockNumber or t_log_recv; they CANNOT provide log arrival timestamps."
            ),
            "head_feed_distinction_rule": (
                "Strictly prohibited to substitute head_arrival_minus_feed for log_recv_lead_time. "
                "Head event represents block header receipt, not internal state log arrival."
            ),
        },
        "trigger_morphology": morphology_summary,
    }

    result_out_path = out_dir / "analysis-result.json"
    with open(result_out_path, "w", encoding="utf-8") as f:
        json.dump(result_output, f, indent=2, ensure_ascii=False)

    # ---------------------------------------------------------
    # Batch 5: Generate Delivery Markdown
    # ---------------------------------------------------------
    md_content = generate_delivery_markdown(result_output, competitor_output)
    md_out_path = out_dir / "analysis-DELIVERY_CN.md"
    with open(md_out_path, "w", encoding="utf-8") as f:
        f.write(md_content)

    return result_output


def generate_delivery_markdown(res: Dict[str, Any], comp: Dict[str, Any]) -> str:
    """Parent correction: derive every sample/count statement from current results."""
    timing = res["order_lead_time_distribution"]
    morph = res["trigger_morphology"]
    attr = morph["engine_trigger_attribution"]
    pools = morph["pool_execution_axis"]
    lines = [
        "# Stage 0 离线分析交付（父级复核修正版）",
        f"TASK_STATUS: PARTIAL；订单数={timing['total_orders']}，可归因触发hash={attr['orders_with_valid_trigger_tx_hash']}",
        "时间差仅为报价块序号代理，不是逐交易 feed 提前量。",
        "| 来源 | 匹配 | warmup排除 | n | P50 ms | P90 ms | P95 ms | max ms | 状态 |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---|",
    ]
    for label in ["t007_source", "t008_source"]:
        source = timing[label]
        d = source["distribution_post_warmup_ms"]
        lines.append(f"| {label} | {source['matched_count']} | {source['warmup_excluded_count']} | {d['n']} | {d['p50']} | {d['p90']} | {d['p95']} | {d['max']} | {d['status']} |")
    lines += [
        "",
        f"T008 feed块总数={res['t008_coverage_gap']['total_feed_blocks_in_t008']}；有订单计时块={res['t008_coverage_gap']['engine_diag_order_timing_blocks_in_t008']}。",
        "我方触发块总数未知，真实触发覆盖率=null；不能把全部feed块作触发分母。",
        f"候选分母={pools['candidate_n']}；涉及相关V4池={pools['v4_touched_n']}；hook是否启用={pools['hook_status']}。",
        "分类为顶层调用诊断；配置地址不等于本轮已验证部署，selector提示不等于协议身份。",
        "| 候选类别 | 数量 | 占比 |",
        "|---|---:|---:|",
    ]
    group = morph["quote_block_guard_pool_swap_candidates"]
    for cat,n in sorted(group["counts"].items()):
        lines.append(f"| {cat} | {n} | {group['shares'][cat]:.4%} |")
    lines += [
        "",
        "候选、我方触发和获利套利分开统计；同块位置不证明feed/排序器身份。",
        f"对手观察统计：{json.dumps(comp.get('summary', {}), ensure_ascii=False)}",
        "复跑：python3 tools/feed_stage0_analysis.py --artifacts <ART> --outdir <OUT>",
        "产物：analysis-orders.jsonl、analysis-result.json、analysis-competitors.json。",
    ]
    return "\n".join(lines) + "\n"


def main() -> None:
    args = parse_args()
    artifacts_root = Path(args.artifacts).resolve()
    if not artifacts_root.exists():
        print(f"Error: Artifacts directory not found: {artifacts_root}", file=sys.stderr)
        sys.exit(1)

    out_dir = (
        Path(args.outdir).resolve()
        if args.outdir
        else artifacts_root / "ops/t2/feed/T001-logs"
    )

    print(f"Running feed stage 0 analysis...")
    print(f"Artifacts: {artifacts_root}")
    print(f"Output dir: {out_dir}")

    res = run_analysis(artifacts_root, out_dir)
    print("Analysis finished successfully.")
    print("Files written to:", out_dir)


if __name__ == "__main__":
    main()
