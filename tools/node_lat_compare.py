#!/usr/bin/env python3
"""
tools/node_lat_compare.py -- Standalone read-only measurement tool comparing
arrival latency of eth_subscribe("logs") pushes from:
  Endpoint A: Self-hosted Nitro node
  Endpoint B: Chainstack RPC
against the official sequencer feed.

Safety: Read-only. Never signs, broadcasts, or performs state-changing calls.
Never logs or prints Endpoint B (Chainstack) URL.
"""
from __future__ import annotations

import argparse
import asyncio
import datetime
import hashlib
import json
import math
import os
import sys
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.shadow import safety
from tools.shadow.amm_state import (
    V2_SWAP_TOPIC,
    V2_SYNC_TOPIC,
    V3_SWAP_TOPICS,
    V4_SWAP_TOPIC,
)
from tools.shadow.provider import load_provider_config
from tools.shadow.seq_feed import FEED_URL, SeqFeedClient

SUBSCRIBE_TOPICS = [V2_SYNC_TOPIC, V2_SWAP_TOPIC, *V3_SWAP_TOPICS, V4_SWAP_TOPIC]
DEFAULT_MINUTES = 30.0
DEFAULT_MAX_B_PUSHES = 20_000
MIN_BLOCKS_FOR_SIGNIFICANCE = 30
DBA_P50_TARGET_MS = 10.0


def _hex_to_int(val: Any) -> Optional[int]:
    """Converts a hex string or int to int. None on failure."""
    if val is None:
        return None
    if isinstance(val, int):
        return val
    if isinstance(val, str):
        val = val.strip()
        if val.startswith("0x") or val.startswith("0X"):
            try:
                return int(val, 16)
            except ValueError:
                return None
        try:
            return int(val)
        except ValueError:
            return None
    return None


def compute_payload_sha256(log: Dict[str, Any]) -> str:
    """Computes sha256 of lowercase address + concatenated lowercase topics + lowercase data."""
    addr = str(log.get("address") or "").lower()
    topics_list = log.get("topics") or []
    topics = "".join(str(t).lower() for t in topics_list)
    data = str(log.get("data") or "").lower()
    raw = f"{addr}{topics}{data}".encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def percentile(sorted_values: List[float], p: float) -> Optional[float]:
    """Calculates percentile p [0..100] using linear interpolation."""
    if not sorted_values:
        return None
    if len(sorted_values) == 1:
        return sorted_values[0]
    k = (len(sorted_values) - 1) * (p / 100.0)
    f = math.floor(k)
    c = math.ceil(k)
    if f == c:
        return sorted_values[int(k)]
    d0 = sorted_values[f] * (c - k)
    d1 = sorted_values[c] * (k - f)
    return d0 + d1


def compute_stats(values: List[float]) -> Dict[str, Any]:
    """Computes distribution statistics (n, p50, p90, p99, mean, min, max)."""
    if not values:
        return {
            "n": 0,
            "p50": None,
            "p90": None,
            "p99": None,
            "mean": None,
            "min": None,
            "max": None,
        }
    sorted_v = sorted(values)
    n = len(sorted_v)
    mean_val = sum(sorted_v) / n
    p50_val = percentile(sorted_v, 50.0)
    p90_val = percentile(sorted_v, 90.0)
    p99_val = percentile(sorted_v, 99.0)
    return {
        "n": n,
        "p50": round(p50_val, 3) if p50_val is not None else None,
        "p90": round(p90_val, 3) if p90_val is not None else None,
        "p99": round(p99_val, 3) if p99_val is not None else None,
        "mean": round(mean_val, 3),
        "min": round(sorted_v[0], 3),
        "max": round(sorted_v[-1], 3),
    }


def find_block_gaps(block_numbers: List[int]) -> List[Dict[str, int]]:
    """Detects missing block numbers in a sequence of integers."""
    if len(block_numbers) < 2:
        return []
    unique_sorted = sorted(set(block_numbers))
    gaps: List[Dict[str, int]] = []
    for i in range(len(unique_sorted) - 1):
        prev = unique_sorted[i]
        curr = unique_sorted[i + 1]
        if curr > prev + 1:
            gaps.append({
                "from": prev + 1,
                "to": curr - 1,
                "missing": curr - prev - 1,
            })
    return gaps


def analyze_events(
    events: List[Dict[str, Any]],
    run_metadata: Optional[Dict[str, Any]] = None,
    b_cap_hit: Optional[bool] = None,
    lastblockB_or_cap: Optional[int] = None,
) -> Dict[str, Any]:
    """
    Pure analysis function. Computes per-block deltas, per-log matched deltas,
    common window consistency, and pre-registered criterion verdict.
    No I/O.
    """
    meta = dict(run_metadata or {})
    cap_hit = b_cap_hit if b_cap_hit is not None else meta.get("b_cap_hit", False)
    cap_block = lastblockB_or_cap if lastblockB_or_cap is not None else meta.get("b_cap_block")

    push_counts: Dict[str, int] = {"feed": 0, "node": 0, "chainstack": 0, "node_head": 0}
    removed_counts: Dict[str, int] = {"node": 0, "chainstack": 0}
    node_head_blocks: List[int] = []
    feed_blocks: List[int] = []

    blocks_map: Dict[int, Dict[str, List[Dict[str, Any]]]] = {}

    all_node_log_blocks: List[int] = []
    all_chainstack_log_blocks: List[int] = []

    for e in events:
        src = e.get("src")
        if src in push_counts:
            push_counts[src] += 1

        blk = e.get("block")
        if blk is None:
            continue

        if src == "node_head":
            node_head_blocks.append(blk)
            continue
        elif src == "feed":
            feed_blocks.append(blk)
        elif src == "node":
            all_node_log_blocks.append(blk)
            if e.get("removed") is True:
                removed_counts["node"] += 1
        elif src == "chainstack":
            all_chainstack_log_blocks.append(blk)
            if e.get("removed") is True:
                removed_counts["chainstack"] += 1

        if blk not in blocks_map:
            blocks_map[blk] = {"feed": [], "node": [], "chainstack": []}
        if src in blocks_map[blk]:
            blocks_map[blk][src].append(e)

    # Resolve B-cap block if not explicitly provided but cap_hit is True
    if cap_hit and cap_block is None and all_chainstack_log_blocks:
        cap_block = max(all_chainstack_log_blocks)

    # 1. Per-block deltas: for blocks with feed arrival AND >=1 log from A and B
    dA_list: List[float] = []
    dB_list: List[float] = []
    dBA_list: List[float] = []
    a_earlier_count = 0
    evaluated_blocks_count = 0

    sorted_blocks = sorted(blocks_map.keys())
    for blk in sorted_blocks:
        # Exclude blocks strictly after lastblockB_or_cap if B hit cap
        if cap_block is not None and blk > cap_block:
            continue

        feed_events = blocks_map[blk]["feed"]
        node_events = blocks_map[blk]["node"]
        chainstack_events = blocks_map[blk]["chainstack"]

        if feed_events and node_events and chainstack_events:
            feed_first_ns = min(ev["recv_ns"] for ev in feed_events)
            node_first_ns = min(ev["recv_ns"] for ev in node_events)
            chainstack_first_ns = min(ev["recv_ns"] for ev in chainstack_events)

            dA = (node_first_ns - feed_first_ns) / 1_000_000.0
            dB = (chainstack_first_ns - feed_first_ns) / 1_000_000.0
            dBA = (chainstack_first_ns - node_first_ns) / 1_000_000.0

            dA_list.append(dA)
            dB_list.append(dB)
            dBA_list.append(dBA)
            if node_first_ns < chainstack_first_ns:
                a_earlier_count += 1
            evaluated_blocks_count += 1

    stats_dA = compute_stats(dA_list)
    stats_dB = compute_stats(dB_list)
    stats_dBA = compute_stats(dBA_list)
    fraction_a_strictly_earlier = (
        round(a_earlier_count / evaluated_blocks_count, 4) if evaluated_blocks_count > 0 else 0.0
    )

    # 2. Per-log matched deltas (same block, tx_hash, log_index in A and B)
    node_log_map: Dict[Tuple[int, str, int], int] = {}
    chainstack_log_map: Dict[Tuple[int, str, int], int] = {}

    for e in events:
        blk = e.get("block")
        tx = e.get("tx_hash")
        idx = e.get("log_index")
        if blk is None or tx is None or idx is None:
            continue
        if cap_block is not None and blk > cap_block:
            continue

        key = (blk, str(tx).lower(), idx)
        recv_ns = e.get("recv_ns")
        if recv_ns is None:
            continue

        src = e.get("src")
        if src == "node":
            if key not in node_log_map or recv_ns < node_log_map[key]:
                node_log_map[key] = recv_ns
        elif src == "chainstack":
            if key not in chainstack_log_map or recv_ns < chainstack_log_map[key]:
                chainstack_log_map[key] = recv_ns

    matched_log_deltas: List[float] = []
    common_log_keys = set(node_log_map.keys()) & set(chainstack_log_map.keys())
    for k in sorted(common_log_keys):
        delta_ms = (chainstack_log_map[k] - node_log_map[k]) / 1_000_000.0
        matched_log_deltas.append(delta_ms)
    stats_matched_logs = compute_stats(matched_log_deltas)

    # 3. Consistency over common window:
    # [max(firstblockA, firstblockB)+5, min(lastblockA, lastblockB_or_cap)-5]
    common_window: Optional[Dict[str, int]] = None
    only_in_node_examples: List[str] = []
    only_in_chainstack_examples: List[str] = []
    sha_mismatch_examples: List[str] = []
    only_in_node_count = 0
    only_in_chainstack_count = 0
    sha_mismatch_count = 0

    valid_b_blocks = [b for b in all_chainstack_log_blocks if cap_block is None or b <= cap_block]

    if all_node_log_blocks and valid_b_blocks:
        first_a = min(all_node_log_blocks)
        first_b = min(valid_b_blocks)
        last_a = max(all_node_log_blocks)
        last_b = cap_block if cap_block is not None else max(valid_b_blocks)

        window_start = max(first_a, first_b) + 5
        window_end = min(last_a, last_b) - 5

        if window_start <= window_end:
            common_window = {"start": window_start, "end": window_end}

            window_node_logs: Dict[str, str] = {}
            window_chainstack_logs: Dict[str, str] = {}

            for e in events:
                blk = e.get("block")
                tx = e.get("tx_hash")
                idx = e.get("log_index")
                if blk is None or tx is None or idx is None:
                    continue
                if not (window_start <= blk <= window_end):
                    continue

                k_str = f"{blk}:{str(tx).lower()}:{idx}"
                sha = e.get("payload_sha256") or ""
                src = e.get("src")
                if src == "node":
                    window_node_logs.setdefault(k_str, sha)
                elif src == "chainstack":
                    window_chainstack_logs.setdefault(k_str, sha)

            keys_node = set(window_node_logs.keys())
            keys_chainstack = set(window_chainstack_logs.keys())

            only_node = keys_node - keys_chainstack
            only_chainstack = keys_chainstack - keys_node
            common_keys = keys_node & keys_chainstack

            mismatches = [k for k in common_keys if window_node_logs[k] != window_chainstack_logs[k]]

            only_in_node_count = len(only_node)
            only_in_node_examples = sorted(only_node)[:20]

            only_in_chainstack_count = len(only_chainstack)
            only_in_chainstack_examples = sorted(only_chainstack)[:20]

            sha_mismatch_count = len(mismatches)
            sha_mismatch_examples = sorted(mismatches)[:20]

    # Gaps
    node_head_gaps = find_block_gaps(node_head_blocks)
    feed_sequence_gaps = find_block_gaps(feed_blocks)

    # Pre-registered criterion verdict: dBA p50 >= 10 ms
    n_blocks = stats_dBA["n"]
    p50_dBA = stats_dBA["p50"]
    if n_blocks < MIN_BLOCKS_FOR_SIGNIFICANCE:
        verdict = "DEGENERATE"
        verdict_detail = f"Sample size n={n_blocks} < {MIN_BLOCKS_FOR_SIGNIFICANCE}"
    else:
        if p50_dBA is not None and p50_dBA >= DBA_P50_TARGET_MS:
            verdict = "PASS"
            verdict_detail = f"dBA p50={p50_dBA:.3f} ms >= {DBA_P50_TARGET_MS} ms"
        else:
            verdict = "FAIL"
            p50_str = f"{p50_dBA:.3f}" if p50_dBA is not None else "None"
            verdict_detail = f"dBA p50={p50_str} ms < {DBA_P50_TARGET_MS} ms"

    summary: Dict[str, Any] = {
        "run_metadata": {
            "start_utc": meta.get("start_utc"),
            "end_utc": meta.get("end_utc"),
            "duration_seconds": meta.get("duration_seconds"),
            "push_counts": push_counts,
            "b_cap_hit": bool(cap_hit),
            "b_cap_block": cap_block,
            "node_start_block": meta.get("node_start_block"),
        },
        "verdict": {
            "criterion": f"dBA p50 >= {DBA_P50_TARGET_MS:g} ms",
            "result": verdict,
            "detail": verdict_detail,
            "sample_size_blocks": n_blocks,
            "observed_dba_p50_ms": p50_dBA,
        },
        "per_block": {
            "evaluated_blocks_count": evaluated_blocks_count,
            "fraction_a_strictly_earlier": fraction_a_strictly_earlier,
            "dA": stats_dA,
            "dB": stats_dB,
            "dBA": stats_dBA,
        },
        "per_log_matched": {
            "delta_chainstack_minus_node": stats_matched_logs,
        },
        "consistency": {
            "common_window": common_window,
            "only_in_node_count": only_in_node_count,
            "only_in_node_examples": only_in_node_examples,
            "only_in_chainstack_count": only_in_chainstack_count,
            "only_in_chainstack_examples": only_in_chainstack_examples,
            "sha_mismatch_count": sha_mismatch_count,
            "sha_mismatch_examples": sha_mismatch_examples,
            "removed_counts": removed_counts,
            "node_head_gaps": node_head_gaps,
            "feed_sequence_gaps": feed_sequence_gaps,
        },
    }
    return summary


def generate_report_markdown(summary: Dict[str, Any]) -> str:
    """
    Pure function to generate REPORT.md.
    Strictly follows anti-fabrication rules:
    Contains only computed numbers and pre-registered criterion PASS/FAIL/DEGENERATE.
    No adjective or subjective narrative.
    """
    meta = summary["run_metadata"]
    verd = summary["verdict"]
    pb = summary["per_block"]
    pl = summary["per_log_matched"]["delta_chainstack_minus_node"]
    cons = summary["consistency"]

    lines: List[str] = [
        "# Node vs Chainstack Logs Latency Comparison Report",
        "",
        "## Verdict",
        f"- Criterion: {verd['criterion']}",
        f"- Result: {verd['result']}",
        f"- Sample Size (blocks evaluated): {verd['sample_size_blocks']}",
        f"- Observed dBA p50: {verd['observed_dba_p50_ms']} ms",
        f"- Detail: {verd['detail']}",
        "",
        "## Run Metadata",
        f"- Start (UTC): {meta.get('start_utc')}",
        f"- End (UTC): {meta.get('end_utc')}",
        f"- Duration (seconds): {meta.get('duration_seconds')}",
        f"- Push Counts:",
        f"  - feed: {meta['push_counts'].get('feed', 0)}",
        f"  - node: {meta['push_counts'].get('node', 0)}",
        f"  - chainstack: {meta['push_counts'].get('chainstack', 0)}",
        f"  - node_head: {meta['push_counts'].get('node_head', 0)}",
        f"- B Cap Hit: {meta.get('b_cap_hit')}",
        f"- B Cap Block: {meta.get('b_cap_block')}",
        f"- Node Start Block: {meta.get('node_start_block')}",
        "",
        "## Per-Block Latency Comparison",
        f"- Blocks Evaluated: {pb['evaluated_blocks_count']}",
        f"- Fraction Where Node Strictly Earlier Than Chainstack (firstA < firstB): {pb['fraction_a_strictly_earlier']}",
        "",
        "| Metric | n | p50 (ms) | p90 (ms) | p99 (ms) | mean (ms) | min (ms) | max (ms) |",
        "| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |",
    ]

    for name, st in [("dA (firstA - feed)", pb["dA"]), ("dB (firstB - feed)", pb["dB"]), ("dBA (firstB - firstA)", pb["dBA"])]:
        lines.append(
            f"| {name} | {st['n']} | {st['p50']} | {st['p90']} | {st['p99']} | {st['mean']} | {st['min']} | {st['max']} |"
        )

    lines.extend([
        "",
        "## Per-Log Matched Latency (Chainstack - Node)",
        "| Metric | n | p50 (ms) | p90 (ms) | p99 (ms) | mean (ms) | min (ms) | max (ms) |",
        "| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |",
        f"| B_recv - A_recv | {pl['n']} | {pl['p50']} | {pl['p90']} | {pl['p99']} | {pl['mean']} | {pl['min']} | {pl['max']} |",
        "",
        "## Consistency Over Common Window",
        f"- Common Window: {cons.get('common_window')}",
        f"- Only in Node Count: {cons.get('only_in_node_count', 0)}",
        f"- Only in Node Examples: {cons.get('only_in_node_examples', [])}",
        f"- Only in Chainstack Count: {cons.get('only_in_chainstack_count', 0)}",
        f"- Only in Chainstack Examples: {cons.get('only_in_chainstack_examples', [])}",
        f"- Payload SHA256 Mismatch Count: {cons.get('sha_mismatch_count', 0)}",
        f"- Payload SHA256 Mismatch Examples: {cons.get('sha_mismatch_examples', [])}",
        f"- Removed Logs: node={cons['removed_counts'].get('node', 0)}, chainstack={cons['removed_counts'].get('chainstack', 0)}",
        f"- Node newHeads Gaps Count: {len(cons.get('node_head_gaps', []))}",
        f"- Node newHeads Gaps: {cons.get('node_head_gaps', [])}",
        f"- Feed Sequence Gaps Count: {len(cons.get('feed_sequence_gaps', []))}",
        f"- Feed Sequence Gaps: {cons.get('feed_sequence_gaps', [])}",
    ])

    return "\n".join(lines)


def load_addresses_filter(addresses_file: Path) -> List[str]:
    """Loads and validates JSON array of hex addresses from file."""
    if not addresses_file.is_file():
        raise FileNotFoundError(f"Addresses file not found: {addresses_file}")
    with open(addresses_file, "r", encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, list):
        raise ValueError(f"Addresses file must contain a JSON list, got {type(data).__name__}")
    if len(data) > 1000:
        raise ValueError(f"Addresses count ({len(data)}) exceeds limit of 1000")
    validated: List[str] = []
    for addr in data:
        if not isinstance(addr, str) or not addr.startswith("0x"):
            raise ValueError(f"Invalid address format (must be 0x-hex string): {addr}")
        validated.append(addr.lower())
    return validated


# ==================== Async Network Feeds ====================


async def run_node_feed(
    ws_url: str,
    addresses: List[str],
    topics: List[str],
    on_event: Callable[[Dict[str, Any]], None],
    stop_event: asyncio.Event,
    on_start_block: Optional[Callable[[int], None]] = None,
) -> None:
    """
    Subscribes to logs and newHeads on Endpoint A.
    Records time.monotonic_ns() immediately upon frame receipt before json parsing.
    """
    import websockets

    backoff = 1.0
    start_block_fetched = False

    while not stop_event.is_set():
        try:
            async with websockets.connect(
                ws_url,
                ping_interval=20,
                ping_timeout=20,
                open_timeout=15,
                max_size=None,
            ) as ws:
                backoff = 1.0
                req_id = 1

                # One eth_blockNumber call at start if not yet fetched
                if not start_block_fetched and on_start_block is not None:
                    await ws.send(json.dumps({
                        "jsonrpc": "2.0", "id": req_id, "method": "eth_blockNumber", "params": []
                    }))
                    req_id += 1
                    raw_resp = await ws.recv()
                    resp = json.loads(raw_resp)
                    sb = _hex_to_int(resp.get("result"))
                    if sb is not None:
                        on_start_block(sb)
                        start_block_fetched = True

                # Subscribe logs
                logs_filter = {"address": addresses, "topics": [topics]}
                await ws.send(json.dumps({
                    "jsonrpc": "2.0", "id": req_id, "method": "eth_subscribe", "params": ["logs", logs_filter]
                }))
                req_id += 1
                ack_logs = json.loads(await ws.recv())
                logs_sub_id = ack_logs.get("result")

                # Subscribe newHeads
                await ws.send(json.dumps({
                    "jsonrpc": "2.0", "id": req_id, "method": "eth_subscribe", "params": ["newHeads"]
                }))
                req_id += 1
                ack_heads = json.loads(await ws.recv())
                heads_sub_id = ack_heads.get("result")

                while not stop_event.is_set():
                    try:
                        raw = await asyncio.wait_for(ws.recv(), timeout=30.0)
                    except asyncio.TimeoutError:
                        continue
                    recv_ns = time.monotonic_ns()  # IMMEDIATELY ON FRAME RECEIPT
                    recv_wall_ms = int(time.time() * 1000)

                    try:
                        frame = json.loads(raw)
                    except Exception:
                        continue

                    params = frame.get("params") or {}
                    sub_id = params.get("subscription")
                    result = params.get("result")
                    if result is None:
                        continue

                    if heads_sub_id is not None and sub_id == heads_sub_id:
                        head_block = _hex_to_int(result.get("number"))
                        if head_block is not None:
                            on_event({
                                "src": "node_head",
                                "recv_ns": recv_ns,
                                "recv_wall_ms": recv_wall_ms,
                                "block": head_block,
                                "tx_hash": None,
                                "log_index": None,
                                "removed": None,
                                "payload_sha256": None,
                            })
                    else:
                        block_num = _hex_to_int(result.get("blockNumber"))
                        tx_hash = result.get("transactionHash")
                        log_idx = _hex_to_int(result.get("logIndex"))
                        removed = bool(result.get("removed", False))
                        if block_num is not None:
                            on_event({
                                "src": "node",
                                "recv_ns": recv_ns,
                                "recv_wall_ms": recv_wall_ms,
                                "block": block_num,
                                "tx_hash": str(tx_hash) if tx_hash else None,
                                "log_index": log_idx,
                                "removed": removed,
                                "payload_sha256": compute_payload_sha256(result),
                            })
        except asyncio.CancelledError:
            break
        except Exception:
            if stop_event.is_set():
                break
            await asyncio.sleep(backoff)
            backoff = min(30.0, backoff * 2.0)


async def run_chainstack_feed(
    ws_url: str,
    addresses: List[str],
    topics: List[str],
    max_pushes: int,
    on_event: Callable[[Dict[str, Any]], None],
    on_cap_reached: Callable[[int], None],
    stop_event: asyncio.Event,
) -> None:
    """
    Subscribes ONLY to logs on Endpoint B (Chainstack).
    Enforces hard cap on max log pushes; closes cleanly upon reaching cap.
    """
    import websockets

    pushes_received = 0
    last_block_seen: Optional[int] = None
    backoff = 1.0

    while not stop_event.is_set() and pushes_received < max_pushes:
        try:
            async with websockets.connect(
                ws_url,
                ping_interval=20,
                ping_timeout=20,
                open_timeout=15,
                max_size=None,
            ) as ws:
                backoff = 1.0
                req_id = 1
                logs_filter = {"address": addresses, "topics": [topics]}
                await ws.send(json.dumps({
                    "jsonrpc": "2.0", "id": req_id, "method": "eth_subscribe", "params": ["logs", logs_filter]
                }))
                ack = json.loads(await ws.recv())

                while not stop_event.is_set() and pushes_received < max_pushes:
                    try:
                        raw = await asyncio.wait_for(ws.recv(), timeout=30.0)
                    except asyncio.TimeoutError:
                        continue
                    recv_ns = time.monotonic_ns()  # IMMEDIATELY ON FRAME RECEIPT
                    recv_wall_ms = int(time.time() * 1000)

                    try:
                        frame = json.loads(raw)
                    except Exception:
                        continue

                    params = frame.get("params") or {}
                    result = params.get("result")
                    if result is None:
                        continue

                    pushes_received += 1
                    block_num = _hex_to_int(result.get("blockNumber"))
                    tx_hash = result.get("transactionHash")
                    log_idx = _hex_to_int(result.get("logIndex"))
                    removed = bool(result.get("removed", False))

                    if block_num is not None:
                        last_block_seen = block_num
                        on_event({
                            "src": "chainstack",
                            "recv_ns": recv_ns,
                            "recv_wall_ms": recv_wall_ms,
                            "block": block_num,
                            "tx_hash": str(tx_hash) if tx_hash else None,
                            "log_index": log_idx,
                            "removed": removed,
                            "payload_sha256": compute_payload_sha256(result),
                        })

                    if pushes_received >= max_pushes:
                        cap_block = last_block_seen if last_block_seen is not None else 0
                        on_cap_reached(cap_block)
                        await ws.close()
                        return
        except asyncio.CancelledError:
            break
        except Exception:
            if stop_event.is_set() or pushes_received >= max_pushes:
                break
            await asyncio.sleep(backoff)
            backoff = min(30.0, backoff * 2.0)


async def run_comparison(
    node_ws_url: str,
    chainstack_ws_url: str,
    feed_url: str,
    addresses: List[str],
    topics: List[str],
    minutes: float,
    max_b_pushes: int,
    out_dir: Path,
) -> None:
    """Runs feed, node, and chainstack subscriptions concurrently and records events."""
    events_file = out_dir / "events.jsonl"
    events: List[Dict[str, Any]] = []

    start_wall = datetime.datetime.now(datetime.timezone.utc).isoformat()
    start_mono = time.monotonic()
    duration_seconds = minutes * 60.0

    b_cap_hit = False
    lastblockB_or_cap: Optional[int] = None
    node_start_block: Optional[int] = None

    stop_event = asyncio.Event()

    f_out = open(events_file, "a", encoding="utf-8")

    def on_event(ev: Dict[str, Any]) -> None:
        events.append(ev)
        line = json.dumps(ev) + "\n"
        f_out.write(line)
        f_out.flush()

    def on_cap_reached(cap_blk: int) -> None:
        nonlocal b_cap_hit, lastblockB_or_cap
        b_cap_hit = True
        lastblockB_or_cap = cap_blk
        print(f"[*] [chainstack] reached max pushes cap ({max_b_pushes}), closed B at block {cap_blk}")

    def on_node_start_block(sb: int) -> None:
        nonlocal node_start_block
        node_start_block = sb
        print(f"[*] node (A) start blockNumber: {sb}")

    # Initialize official sequencer feed client
    seq_client = SeqFeedClient(
        on_block=lambda block_num, recv_ns: on_event({
            "src": "feed",
            "recv_ns": recv_ns,
            "recv_wall_ms": int(time.time() * 1000),
            "block": block_num,
            "tx_hash": None,
            "log_index": None,
            "removed": None,
            "payload_sha256": None,
        }),
        feed_url=feed_url,
    )

    async def feed_runner():
        try:
            await seq_client.run_forever(max_runtime_seconds=duration_seconds)
        except asyncio.CancelledError:
            pass

    async def timer_runner():
        await asyncio.sleep(duration_seconds)
        stop_event.set()

    node_task = asyncio.create_task(
        run_node_feed(
            ws_url=node_ws_url,
            addresses=addresses,
            topics=topics,
            on_event=on_event,
            stop_event=stop_event,
            on_start_block=on_node_start_block,
        )
    )

    chainstack_task = asyncio.create_task(
        run_chainstack_feed(
            ws_url=chainstack_ws_url,
            addresses=addresses,
            topics=topics,
            max_pushes=max_b_pushes,
            on_event=on_event,
            on_cap_reached=on_cap_reached,
            stop_event=stop_event,
        )
    )

    feed_task = asyncio.create_task(feed_runner())
    timer_task = asyncio.create_task(timer_runner())

    try:
        await stop_event.wait()
    finally:
        stop_event.set()
        timer_task.cancel()
        node_task.cancel()
        chainstack_task.cancel()
        feed_task.cancel()
        await asyncio.gather(timer_task, node_task, chainstack_task, feed_task, return_exceptions=True)
        f_out.close()

    elapsed = time.monotonic() - start_mono
    end_wall = datetime.datetime.now(datetime.timezone.utc).isoformat()

    metadata = {
        "start_utc": start_wall,
        "end_utc": end_wall,
        "duration_seconds": round(elapsed, 3),
        "b_cap_hit": b_cap_hit,
        "b_cap_block": lastblockB_or_cap,
        "node_start_block": node_start_block,
    }

    summary = analyze_events(
        events,
        run_metadata=metadata,
        b_cap_hit=b_cap_hit,
        lastblockB_or_cap=lastblockB_or_cap,
    )
    report_md = generate_report_markdown(summary)

    summary_file = out_dir / "summary.json"
    with open(summary_file, "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=2, sort_keys=True)
        f.write("\n")

    report_file = out_dir / "REPORT.md"
    with open(report_file, "w", encoding="utf-8") as f:
        f.write(report_md)
        f.write("\n")

    print(f"[*] comparison finished, wrote results to {out_dir}")
    print(f"[*] verdict: {summary['verdict']['result']} ({summary['verdict']['detail']})")


def run_analyze_only(events_path: Path, out_dir: Optional[Path]) -> None:
    """Recomputes summary.json and REPORT.md from an existing events.jsonl file."""
    if not events_path.is_file():
        raise FileNotFoundError(f"Events file not found: {events_path}")

    target_dir = out_dir if out_dir is not None else events_path.parent
    target_dir.mkdir(parents=True, exist_ok=True)

    events: List[Dict[str, Any]] = []
    with open(events_path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                events.append(json.loads(line))

    # Read existing summary metadata if present
    existing_meta: Optional[Dict[str, Any]] = None
    existing_summary = target_dir / "summary.json"
    if existing_summary.is_file():
        try:
            with open(existing_summary, "r", encoding="utf-8") as f:
                s_data = json.load(f)
                existing_meta = s_data.get("run_metadata")
        except Exception:
            pass

    summary = analyze_events(events, run_metadata=existing_meta)
    report_md = generate_report_markdown(summary)

    with open(target_dir / "summary.json", "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=2, sort_keys=True)
        f.write("\n")

    with open(target_dir / "REPORT.md", "w", encoding="utf-8") as f:
        f.write(report_md)
        f.write("\n")

    print(f"[*] analyze-only finished: wrote summary.json and REPORT.md to {target_dir}")
    print(f"[*] verdict: {summary['verdict']['result']} ({summary['verdict']['detail']})")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="Node vs Chainstack eth_subscribe('logs') arrival latency comparison tool."
    )
    p.add_argument("--node-ws-url", type=str, default=None, help="Endpoint A WebSocket URL (self-hosted node).")
    p.add_argument("--secrets-file", type=Path, default=None, help="Path to dotenv file with RH_SHADOW_RPC_WS_URL.")
    p.add_argument("--addresses-file", type=Path, default=None, help="JSON file containing address filter list (< 1000).")
    p.add_argument("--feed-url", type=str, default=FEED_URL, help="Sequencer feed URL.")
    p.add_argument("--minutes", type=float, default=DEFAULT_MINUTES, help="Runtime in minutes.")
    p.add_argument("--max-b-pushes", type=int, default=DEFAULT_MAX_B_PUSHES, help="Hard cap on Chainstack pushes.")
    p.add_argument("--out", type=Path, default=None, help="Output directory (refuses if non-empty).")
    p.add_argument("--analyze-only", type=Path, default=None, help="Recompute summary/report from existing events.jsonl.")
    return p


def load_chainstack_ws_url(secrets_file: Optional[Path]) -> str:
    """Loads RH_SHADOW_RPC_WS_URL securely. Never logs or prints the URL."""
    ws_url = os.environ.get("RH_SHADOW_RPC_WS_URL")
    if not ws_url:
        try:
            cfg = load_provider_config(secrets_file=secrets_file)
            ws_url = cfg.ws_url
        except Exception:
            pass
    if not ws_url and secrets_file is not None and secrets_file.is_file():
        for line in secrets_file.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            if k.strip() == "RH_SHADOW_RPC_WS_URL":
                ws_url = v.strip().strip("'\"")
                break
    if not ws_url:
        raise RuntimeError("Missing Endpoint B WebSocket URL (RH_SHADOW_RPC_WS_URL).")
    return ws_url


def main(argv: Optional[List[str]] = None) -> int:
    self_violations = safety.scan_file_for_forbidden_tokens(Path(__file__).resolve())
    if self_violations:
        raise safety.SigningPathDetected(f"Forbidden token found:\n" + "\n".join(self_violations))
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.analyze_only:
        run_analyze_only(args.analyze_only, args.out)
        return 0

    # Normal live measurement mode requires live arguments
    if not args.node_ws_url:
        parser.error("--node-ws-url is required in live measurement mode.")
    if not args.addresses_file:
        parser.error("--addresses-file is required in live measurement mode.")
    if not args.out:
        parser.error("--out is required in live measurement mode.")

    out_dir = args.out
    if out_dir.exists() and any(out_dir.iterdir()):
        raise SystemExit(f"Error: Output directory '{out_dir}' is not empty.")
    out_dir.mkdir(parents=True, exist_ok=True)

    addresses = load_addresses_filter(args.addresses_file)

    # Load Endpoint B URL securely (NEVER print or log it)
    chainstack_ws_url = load_chainstack_ws_url(args.secrets_file)

    print(f"[*] starting node_lat_compare: minutes={args.minutes}, max_b_pushes={args.max_b_pushes}")
    print(f"[*] Node (A) URL: {args.node_ws_url}")
    print(f"[*] Chainstack (B) URL: [REDACTED (chainstack)]")
    print(f"[*] Feed URL: {args.feed_url}")
    print(f"[*] Filter: {len(addresses)} addresses, {len(SUBSCRIBE_TOPICS)} topics")
    print(f"[*] Output directory: {out_dir}")

    asyncio.run(
        run_comparison(
            node_ws_url=args.node_ws_url,
            chainstack_ws_url=chainstack_ws_url,
            feed_url=args.feed_url,
            addresses=addresses,
            topics=SUBSCRIBE_TOPICS,
            minutes=args.minutes,
            max_b_pushes=args.max_b_pushes,
            out_dir=out_dir,
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
