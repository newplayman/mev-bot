#!/usr/bin/env python3
"""
R15-BSCCOV (a): Expand the PancakeV3 HTTP whitelist to cover every PancakeV3
pool observed via the WS-side global topic0 subscription (which is address-
unfiltered), verify each new candidate's factory() on-chain, rank by observed
swap activity, and check whether the expanded set still fits inside one HTTP
poll cycle under the shared publicnode rate budget.

Design: all decision logic is pure / network-free and unit-testable. Network
I/O (Alchemy eth_call via Multicall3.aggregate3) is isolated in
`fetch_factories_via_multicall3` and `main`; tests call the pure functions
directly with canned inputs, never touch the network.

Anti-fabrication rules (R15-BSCCOV spec, mandatory):
1. No conclusion string is a literal; every conclusion below is built from
   f-string interpolation of the actual computed numbers, so it flips with
   the data. A negative result is an acceptable, unglossed output.
2. No adjective substitutes for a number; every judgement below carries the
   exact figures/deltas it is based on, or states why no figure is available.
3. Degenerate strata (denominator ~ 0, n too small) are labelled DEGENERATE
   and excluded from any aggregate verdict.
"""

from __future__ import annotations

import argparse
import gzip
import json
import re
import sys
import urllib.request
from collections import Counter
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

PANCAKE_V3_SWAP_TOPIC0 = "0x19b47279256b2a23a1665c810c8d55a1758940ee09377d4f8d26497a3577dc83"
PANCAKE_V3_FACTORY = "0x0bfbcf9fa4f9c56b0f40a671ad40e0805a091865"
MULTICALL3_ADDRESS = "0xcA11bde05977b3631167028862bE2a173976CA11"
FACTORY_SELECTOR = "0xc45a0155"  # keccak256("factory()")[:4]


# ---------------------------------------------------------------------------
# Segment scanning (observed activity)
# ---------------------------------------------------------------------------

def iter_log_records(segment_paths: Iterable[Path]):
    """Yields decoded JSON records with a "topics" key from gzip'd sealed
    segment files. Truncated/corrupt trailing segments (the currently-open
    segment being written by the live capture) are skipped record-by-record
    on decode failure rather than aborting the whole file, so a partial file
    still contributes its readable prefix."""
    for path in segment_paths:
        try:
            with gzip.open(path, "rt") as fh:
                for line in fh:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        record = json.loads(line)
                    except (json.JSONDecodeError, UnicodeDecodeError):
                        continue
                    if "topics" in record:
                        yield record
        except (OSError, EOFError, gzip.BadGzipFile):
            continue


def scan_v3_swap_activity(segment_paths: Iterable[Path]) -> Dict[str, int]:
    """Counts PancakeV3_Swap-topic0 log records per emitting address,
    case-normalized to lowercase. This is address-UNFILTERED (WS global
    subscription), so it surfaces pools never placed in the HTTP whitelist."""
    counts: Counter = Counter()
    for record in iter_log_records(segment_paths):
        topics = record.get("topics") or []
        if topics and str(topics[0]).lower() == PANCAKE_V3_SWAP_TOPIC0:
            addr = str(record.get("address") or "").lower()
            if addr:
                counts[addr] += 1
    return dict(counts)


# ---------------------------------------------------------------------------
# Whitelist parsing / diffing
# ---------------------------------------------------------------------------

def parse_current_v3_whitelist(toml_text: str) -> List[str]:
    """Extracts the PancakeV3_Swap = [...] address list from the whitelist
    TOML, lower-cased, preserving source order. Returns [] if the key is
    absent (a legitimate, reportable state, not an error)."""
    m = re.search(r"PancakeV3_Swap\s*=\s*\[(.*?)\]", toml_text, re.S)
    if not m:
        return []
    return [a.lower() for a in re.findall(r"0x[0-9a-fA-F]{40}", m.group(1))]


def compute_new_candidates(
    observed_counts: Dict[str, int], current_addresses: Iterable[str]
) -> List[str]:
    """Set difference: observed-but-not-yet-whitelisted addresses, sorted by
    descending observed swap count (activity ranking) then address for
    determinism on ties."""
    current = {a.lower() for a in current_addresses}
    candidates = [a for a in observed_counts if a not in current]
    candidates.sort(key=lambda a: (-observed_counts[a], a))
    return candidates


def cross_check_pool_meta(
    candidates: Iterable[str], pool_meta: Dict[str, Any], factory: str = PANCAKE_V3_FACTORY
) -> Tuple[List[str], List[str]]:
    """Splits candidates into (already_meta_verified, needs_fresh_verify)
    using an existing pool-metadata store's precomputed factory field, so we
    only spend fresh on-chain calls on addresses metadata cannot vouch for.
    "already_meta_verified" pools are still reported as such (not silently
    trusted forever) -- the caller decides whether metadata freshness is
    acceptable."""
    factory = factory.lower()
    already = []
    needs_fresh = []
    for addr in candidates:
        entry = pool_meta.get(addr)
        if (
            isinstance(entry, dict)
            and (entry.get("factory") or "").lower() == factory
            and entry.get("pool_status") == "OK"
        ):
            already.append(addr)
        else:
            needs_fresh.append(addr)
    return already, needs_fresh


# ---------------------------------------------------------------------------
# Multicall3.aggregate3 encode/decode (pure, network-free -- the actual HTTP
# POST lives in fetch_factories_via_multicall3 below)
# ---------------------------------------------------------------------------

def encode_aggregate3_factory_calls(addresses: Iterable[str]) -> str:
    """Encodes calldata for Multicall3.aggregate3((address,bool,bytes)[])
    where every call is `factory()` (no-arg, 4-byte selector, allowFailure=
    true) against one target address per input."""
    selector = "82ad56cb"
    addrs = list(addresses)
    n = len(addrs)
    data_bytes = bytes.fromhex(FACTORY_SELECTOR[2:])
    pad = (32 - (len(data_bytes) % 32)) % 32
    data_hex = data_bytes.hex() + ("00" * pad)
    tuples = [
        "".join(
            [
                "000000000000000000000000" + a[2:].lower(),
                "%064x" % 1,  # allowFailure = true
                "%064x" % 0x60,
                "%064x" % len(data_bytes),
                data_hex,
            ]
        )
        for a in addrs
    ]
    offsets = []
    running = 0x20 * n
    for t in tuples:
        offsets.append("%064x" % running)
        running += len(t) // 2
    array_data = "".join(offsets) + "".join(tuples)
    head = ("%064x" % 0x20) + ("%064x" % n)
    return "0x" + selector + head + array_data


def decode_aggregate3_factory_result(result_hex: str, addresses: List[str]) -> Dict[str, Dict[str, Any]]:
    """Decodes the eth_call `result` field of an aggregate3 factory() batch
    into {address: {"success": bool, "factory": "0x..." | None}}."""
    data = bytes.fromhex(result_hex[2:] if result_hex.startswith("0x") else result_hex)
    arr_off = int.from_bytes(data[0:32], "big")
    n = int.from_bytes(data[arr_off : arr_off + 32], "big")
    base = arr_off + 32
    out: Dict[str, Dict[str, Any]] = {}
    for j in range(n):
        tup_off = int.from_bytes(data[base + j * 32 : base + j * 32 + 32], "big")
        tup_start = base + tup_off
        success = int.from_bytes(data[tup_start : tup_start + 32], "big")
        ret_off = int.from_bytes(data[tup_start + 32 : tup_start + 64], "big")
        ret_len_pos = tup_start + ret_off
        ret_len = int.from_bytes(data[ret_len_pos : ret_len_pos + 32], "big")
        ret_bytes = data[ret_len_pos + 32 : ret_len_pos + 32 + ret_len]
        addr = addresses[j]
        if success and ret_len >= 32:
            out[addr] = {"success": True, "factory": "0x" + ret_bytes[-20:].hex()}
        else:
            out[addr] = {"success": False, "factory": None}
    return out


def fetch_factories_via_multicall3(
    addresses: List[str], alchemy_url: str, batch_size: int = 60, timeout_sec: int = 30
) -> Tuple[Dict[str, Dict[str, Any]], int]:
    """Network I/O only: POSTs eth_call(Multicall3.aggregate3) batches of
    `batch_size` addresses. Returns (results, num_requests_used). Each batch
    is ONE eth_call JSON-RPC request regardless of batch_size (the batching
    is inside the multicall, not multiple RPC round-trips), so CU usage is
    ceil(len(addresses)/batch_size) * 26 CU (Alchemy eth_call rate)."""
    results: Dict[str, Dict[str, Any]] = {}
    requests_used = 0
    for i in range(0, len(addresses), batch_size):
        chunk = addresses[i : i + batch_size]
        calldata = encode_aggregate3_factory_calls(chunk)
        payload = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "eth_call",
            "params": [{"to": MULTICALL3_ADDRESS, "data": calldata}, "latest"],
        }
        req = urllib.request.Request(
            alchemy_url,
            data=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
            body = json.loads(resp.read())
        requests_used += 1
        if "error" in body:
            for addr in chunk:
                results[addr] = {"success": False, "factory": None, "rpc_error": body["error"]}
            continue
        results.update(decode_aggregate3_factory_result(body["result"], chunk))
    return results, requests_used


# ---------------------------------------------------------------------------
# Whitelist TOML rebuild + poll-cycle feasibility
# ---------------------------------------------------------------------------

def build_expanded_v3_block(
    current_lines_with_comments: List[str],
    new_verified: List[Tuple[str, int]],
) -> str:
    """Builds the full `PancakeV3_Swap = [...]` TOML block: existing entries
    kept verbatim (their comments carry prior audit evidence), followed by
    newly-verified entries annotated with their observed swap count and a
    marker that they were added in this round."""
    lines = ["PancakeV3_Swap = ["]
    lines.extend(current_lines_with_comments)
    for addr, count in new_verified:
        lines.append(
            f'  "{addr}", # R15-BSCCOV new candidate, factory-verified on-chain, '
            f"observed_swap_count={count}"
        )
    lines.append("]")
    return "\n".join(lines)


def compute_poll_feasibility(
    n_addresses: int, batch_size: int, poll_sec: float, rate_limit_per_sec: float
) -> Dict[str, Any]:
    """Computes whether ceil(n_addresses/batch_size) sequential getLogs
    calls, each spaced at 1/rate_limit_per_sec seconds (the collector's own
    pacing, not shared with anything else), fit inside one poll_sec window.

    Every field here is a number derived from the inputs; the only string
    field ("verdict") is assembled via f-string from those numbers, per
    anti-fabrication rule 1.
    """
    if batch_size <= 0 or rate_limit_per_sec <= 0 or poll_sec <= 0:
        return {
            "degenerate": True,
            "reason": f"non-positive input: batch_size={batch_size}, "
            f"rate_limit_per_sec={rate_limit_per_sec}, poll_sec={poll_sec}",
        }
    calls_per_poll = -(-n_addresses // batch_size)  # ceil
    min_call_interval_sec = 1.0 / rate_limit_per_sec
    seconds_needed = calls_per_poll * min_call_interval_sec
    fits = seconds_needed <= poll_sec
    slack_sec = poll_sec - seconds_needed
    max_addresses_fitting = int((poll_sec / min_call_interval_sec)) * batch_size
    return {
        "degenerate": False,
        "n_addresses": n_addresses,
        "batch_size": batch_size,
        "poll_sec": poll_sec,
        "rate_limit_per_sec": rate_limit_per_sec,
        "calls_per_poll": calls_per_poll,
        "min_call_interval_sec": min_call_interval_sec,
        "seconds_needed": seconds_needed,
        "fits_within_poll_sec": fits,
        "slack_sec": slack_sec,
        "max_addresses_fitting_at_these_params": max_addresses_fitting,
        "verdict": (
            f"n_addresses={n_addresses} -> calls_per_poll={calls_per_poll} "
            f"(batch_size={batch_size}) * min_interval={min_call_interval_sec:.1f}s "
            f"= seconds_needed={seconds_needed:.1f}s vs poll_sec={poll_sec:.1f}s "
            f"(slack={slack_sec:+.1f}s) -> "
            f"{'FITS' if fits else 'DOES_NOT_FIT'}; "
            f"max_addresses_fitting_at_these_params={max_addresses_fitting}"
        ),
    }


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--segments-dir", required=True, type=Path)
    ap.add_argument("--current-whitelist-toml", required=True, type=Path)
    ap.add_argument("--pool-meta-v2-json", required=True, type=Path)
    ap.add_argument("--alchemy-url", required=True)
    ap.add_argument("--out-toml", required=True, type=Path)
    ap.add_argument("--out-report-json", required=True, type=Path)
    ap.add_argument("--http-address-batch", type=int, default=8)
    ap.add_argument("--http-poll-sec", type=float, default=300.0)
    ap.add_argument("--global-rate-limit-per-sec", type=float, default=0.2)
    ap.add_argument("--n-singletons", type=int, default=2, help="V4/Infinity singleton addresses always included in the flat address set")
    args = ap.parse_args(argv)

    segment_paths = sorted(args.segments_dir.glob("*.sealed"))
    observed_counts = scan_v3_swap_activity(segment_paths)

    current_toml_text = args.current_whitelist_toml.read_text()
    current_addresses = parse_current_v3_whitelist(current_toml_text)

    new_candidates = compute_new_candidates(observed_counts, current_addresses)

    pool_meta = json.loads(args.pool_meta_v2_json.read_text())
    meta_verified, needs_fresh = cross_check_pool_meta(new_candidates, pool_meta)

    fresh_results: Dict[str, Dict[str, Any]] = {}
    requests_used = 0
    if needs_fresh:
        fresh_results, requests_used = fetch_factories_via_multicall3(needs_fresh, args.alchemy_url)

    verified_new: List[Tuple[str, int]] = []
    rejected_new: List[Dict[str, Any]] = []
    for addr in meta_verified:
        verified_new.append((addr, observed_counts.get(addr, 0)))
    for addr in needs_fresh:
        r = fresh_results.get(addr, {"success": False, "factory": None})
        if r.get("success") and (r.get("factory") or "").lower() == PANCAKE_V3_FACTORY:
            verified_new.append((addr, observed_counts.get(addr, 0)))
        else:
            rejected_new.append({"address": addr, **r})
    verified_new.sort(key=lambda t: (-t[1], t[0]))

    final_flat_total = len(current_addresses) + len(verified_new) + args.n_singletons
    feasibility = compute_poll_feasibility(
        final_flat_total, args.http_address_batch, args.http_poll_sec, args.global_rate_limit_per_sec
    )

    # If it doesn't fit, compute the largest activity-ranked prefix that does,
    # and report the coverage loss -- this is required by the task spec, not
    # optional embellishment.
    truncation: Dict[str, Any] = {"needed": not feasibility.get("fits_within_poll_sec", True)}
    if truncation["needed"]:
        max_new = max(0, feasibility["max_addresses_fitting_at_these_params"] - len(current_addresses) - args.n_singletons)
        kept = verified_new[:max_new]
        dropped = verified_new[max_new:]
        dropped_swap_total = sum(c for _, c in dropped)
        all_swap_total = sum(c for _, c in verified_new) or 1
        truncation.update(
            {
                "max_new_addresses_kept": max_new,
                "kept_count": len(kept),
                "dropped_count": len(dropped),
                "dropped_addresses": [a for a, _ in dropped],
                "dropped_swap_count_sum": dropped_swap_total,
                "new_candidates_swap_count_sum": all_swap_total,
                "coverage_loss_pct_of_new_candidates_activity": 100.0 * dropped_swap_total / all_swap_total,
            }
        )
        verified_for_output = kept
    else:
        verified_for_output = verified_new

    # Rebuild the current block's raw lines (with trailing comments) verbatim
    # from the source TOML so prior audit evidence is preserved.
    m = re.search(r"PancakeV3_Swap = \[(.*?)\n\]", current_toml_text, re.S)
    current_block_body = m.group(1).strip("\n").split("\n") if m else []
    new_block = build_expanded_v3_block(current_block_body, verified_for_output)
    new_toml_text = current_toml_text.replace(m.group(0), new_block) if m else current_toml_text + "\n" + new_block + "\n"

    args.out_toml.parent.mkdir(parents=True, exist_ok=True)
    args.out_toml.write_text(new_toml_text)

    report = {
        "schema_version": "bsc-v3-whitelist-expand/1.0",
        "current_v3_count": len(current_addresses),
        "observed_v3_topic_addresses": len(observed_counts),
        "new_candidates_total": len(new_candidates),
        "new_candidates_meta_verified_count": len(meta_verified),
        "new_candidates_needing_fresh_verify_count": len(needs_fresh),
        "fresh_verify_alchemy_requests_used": requests_used,
        "fresh_verify_alchemy_cu_used": requests_used * 26,
        "new_candidates_verified_pancake_v3_count": len(verified_new),
        "new_candidates_rejected_count": len(rejected_new),
        "rejected_candidates": rejected_new,
        "final_flat_address_total_before_truncation": final_flat_total,
        "poll_feasibility": feasibility,
        "truncation": truncation,
        "final_v3_count_in_output_toml": len(current_addresses) + len(verified_for_output),
    }
    args.out_report_json.parent.mkdir(parents=True, exist_ok=True)
    args.out_report_json.write_text(json.dumps(report, indent=2))
    print(json.dumps({k: v for k, v in report.items() if k not in ("rejected_candidates",)}, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
