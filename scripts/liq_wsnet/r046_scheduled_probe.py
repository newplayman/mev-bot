#!/usr/bin/env python3
"""Offline schedule and same-source echo assessment for the R046 review package.

This module deliberately has no transport, signer, feed, or environment access.
"""
from __future__ import annotations

import argparse
import json
import math
import random
import re
import statistics
from decimal import Decimal, InvalidOperation
from pathlib import Path

ROUTES = ("rh_official", "blockrazor_us")
OFFSET_MS = 1.06
HASH_RE = re.compile(r"0x[0-9a-fA-F]{64}")


def build_schedule(seed: int, start_mono_ns: int, start_nonce: int, count: int = 50) -> list[dict]:
    if (type(seed) is not int or seed < 0 or type(start_mono_ns) is not int or start_mono_ns < 0
            or type(start_nonce) is not int or start_nonce < 0 or count != 50):
        raise ValueError("R046 schedule count must be 50")
    routes = [ROUTES[0]] * 25 + [ROUTES[1]] * 25
    rng = random.Random(seed)
    rng.shuffle(routes)
    rows = []
    elapsed_s = 0
    for index, route in enumerate(routes):
        if index:
            elapsed_s += rng.randint(30, 36)
        rows.append({"index": index, "route": route,
                     "nonce": start_nonce + index,
                     "t_send_offset_ns": elapsed_s * 1_000_000_000,
                     "minimum_spacing_s": 30})
    return rows


def pair_echoes(sends: list[dict], echoes: list[dict], *, recording_gap: bool = False) -> dict:
    by_hash: dict[str, list[dict]] = {}
    for echo in echoes:
        tx_hash = echo.get("tx_hash")
        if isinstance(tx_hash, str) and HASH_RE.fullmatch(tx_hash):
            by_hash.setdefault(tx_hash.lower(), []).append(echo)
    paired = []
    unknown = 0
    for send in sends:
        tx_hash = send.get("tx_hash")
        matches = by_hash.get(tx_hash.lower(), []) if isinstance(tx_hash, str) and HASH_RE.fullmatch(tx_hash) else []
        echo = matches[0] if len(matches) == 1 else {}
        identity_fields = ("source_id", "machine_id", "clock_run_id")
        identity_valid = all(isinstance(send.get(field), str) and bool(send[field].strip())
                             and isinstance(echo.get(field), str) and bool(echo[field].strip())
                             and send[field] == echo[field] for field in identity_fields)
        source_hash = send.get("source_sha256")
        identity_valid = (identity_valid and isinstance(source_hash, str)
                          and re.fullmatch(r"[0-9a-fA-F]{64}", source_hash) is not None
                          and echo.get("source_sha256") == source_hash)
        times_valid = (type(send.get("t_send_mono_ns")) is int and send["t_send_mono_ns"] >= 0
                       and type(echo.get("t_echo_mono_ns")) is int and echo["t_echo_mono_ns"] >= 0
                       and echo.get("t_echo_mono_ns", -1) >= send.get("t_send_mono_ns", 0))
        valid = type(recording_gap) is bool and not recording_gap and len(matches) == 1 and identity_valid and times_valid
        if not valid:
            paired.append({"tx_hash": send.get("tx_hash"), "status": "UNKNOWN",
                           "reason": "recording_gap" if recording_gap else "invalid_pair_identity_or_timing"})
            unknown += 1
            continue
        delta = (matches[0]["t_echo_mono_ns"] - send["t_send_mono_ns"]) / 1_000_000 + OFFSET_MS
        paired.append({"tx_hash": send["tx_hash"], "status": "PAIRED", "delta_ours_ms": delta})
    values = [row["delta_ours_ms"] for row in paired if row["status"] == "PAIRED"]
    denominator = len(sends)
    degenerate = denominator == 0 or len(values) < 5
    return {"paired": paired, "n_sent": denominator, "n_paired": len(values), "n_unknown": unknown,
            "coverage": None if denominator == 0 else len(values) / denominator,
            "p50_delta_ours_ms": statistics.median(values) if values and not degenerate else None,
            "p90_delta_ours_ms": sorted(values)[min(len(values) - 1, int(.9 * len(values)))]
            if values and not degenerate else None,
            "status": "DEGENERATE" if degenerate else ("UNKNOWN" if unknown else "PASS"),
            "included_in_total": not degenerate}


def _valid_nonnegative_decimal(value) -> bool:
    if isinstance(value, bool):
        return False
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return False
    return number.is_finite() and number >= 0


def assess_gates(*, preflight: str, daily_upper_usd, cumulative_upper_usd,
                 carryover_known: bool, recording_seconds: float, recording_health: str,
                 nonce_interval_seconds: list[float], routes: list[str]) -> dict:
    routes_valid = isinstance(routes, list) and all(route in ROUTES for route in routes)
    route_counts = {name: routes.count(name) for name in ROUTES} if routes_valid else {name: -1 for name in ROUTES}
    intervals_valid = (isinstance(nonce_interval_seconds, list) and bool(nonce_interval_seconds)
                       and all(_valid_nonnegative_decimal(value) for value in nonce_interval_seconds))
    intervals_ok = intervals_valid and all(Decimal(str(value)) >= 30 for value in nonce_interval_seconds)
    checks = {
        "preflight": preflight == "PASS",
        "daily_budget": _valid_nonnegative_decimal(daily_upper_usd) and Decimal(str(daily_upper_usd)) <= 1,
        "cumulative_budget": _valid_nonnegative_decimal(cumulative_upper_usd) and Decimal(str(cumulative_upper_usd)) <= 3,
        "carryover": type(carryover_known) is bool and carryover_known,
        "recording_duration": _valid_nonnegative_decimal(recording_seconds) and Decimal(str(recording_seconds)) >= 3600,
        "recording_health": recording_health == "HEALTHY",
        "nonce_spacing": bool(intervals_ok),
        "route_allocation": routes_valid and route_counts == {"rh_official": 25, "blockrazor_us": 25},
    }
    return {"checks": checks, "route_counts": route_counts,
            "verdict": "PASS" if all(checks.values()) else "BLOCKED"}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, required=True)
    parser.add_argument("--start-mono-ns", type=int, required=True)
    parser.add_argument("--start-nonce", type=int, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    schedule = build_schedule(args.seed, args.start_mono_ns, args.start_nonce)
    result = {"schema": "r046-schedule-v1", "sender_state": "UNARMED", "seed": args.seed,
              "start_mono_ns": args.start_mono_ns, "start_nonce": args.start_nonce,
              "schedule": schedule}
    args.output.write_text(json.dumps(result, sort_keys=True, indent=2) + "\n")
    print(json.dumps({"rows": len(result["schedule"]),
                      "route_counts": {route: sum(row["route"] == route for row in result["schedule"])
                                       for route in ROUTES},
                      "sender_state": result["sender_state"]}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
