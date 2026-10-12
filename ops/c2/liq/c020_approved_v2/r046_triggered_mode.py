"""R046 triggered-mode deterministic allocation and evidence coverage rules."""
from __future__ import annotations

import random
import re
from collections import Counter
from collections import defaultdict

ROUTES = ("rh_official", "blockrazor_us")
HASH_RE = re.compile(r"0x[0-9a-fA-F]{64}")
MIN_SEND_INTERVAL_SECONDS = 6.0
WINDOWS = ("IMMEDIATE", "MARKET")
EVALUATION_DELAY_MS = 8
DELAYED_PER_ROUTE_PER_WINDOW = {"IMMEDIATE": {"rh_official": 12, "blockrazor_us": 13},
                                "MARKET": {"rh_official": 13, "blockrazor_us": 12}}


def validate_mode_config(doc: dict) -> dict:
    if (not isinstance(doc, dict) or doc.get("schema") != "r046-triggered-mode-v1"
            or doc.get("mode") != "triggered" or doc.get("max_triggers") != 50
            or doc.get("seed_required") is not True
            or doc.get("route_allocation") != {"rh_official": 25, "blockrazor_us": 25,
                "single_route_per_nonce": True, "seeded_shuffle": True}
            or doc.get("evaluation_delay") != {"group_a_ms":0,"group_b_ms":EVALUATION_DELAY_MS,
                "delayed_per_route_per_window": DELAYED_PER_ROUTE_PER_WINDOW,
                "balance_basis": "deterministic_seeded_within_route", "requested_ms": EVALUATION_DELAY_MS}
            or doc.get("windows") != {"IMMEDIATE": {"start_policy": "after_root_review_and_preflight_pass",
                    "deadline_utc": "2026-10-12T09:06:33.928397Z", "triggers_per_route": 25},
                "MARKET": {"start_utc": "2026-10-12T14:00:00Z",
                    "end_utc": "2026-10-12T19:00:00Z", "triggers_per_route": 25}}
            or doc.get("cadence_seconds", {}).get("send_start_minimum") != MIN_SEND_INTERVAL_SECONDS
            or doc.get("cadence_seconds", {}).get("scope") != "r046_triggered_mode_only"
            or doc.get("run_timeout_seconds_max") != 600
            or doc.get("outer_timeout_seconds") != 660
            or doc.get("minimum_canonical_swap_blocks") != 25):
        raise ValueError("R046 triggered mode configuration invalid")
    return doc


def seeded_routes(seed: int, count: int = 50) -> list[str]:
    if type(seed) is not int or seed < 0 or count != 50:
        raise ValueError("R046 triggered route schedule requires seed>=0 and count=50")
    routes = [ROUTES[0]] * 25 + [ROUTES[1]] * 25
    random.Random(seed).shuffle(routes)
    return routes


def seeded_trial_plan(seed: int, window: str, count: int = 50) -> list[dict]:
    """Deterministic 25/25 plan with seeded, route-balanced A/0ms and B/8ms groups."""
    if type(seed) is not int or seed < 0 or count != 50 or window not in WINDOWS:
        raise ValueError("R046 two-window plan requires seed>=0, count=50 and a known window")
    rng = random.Random(seed ^ (0x494D4D4544494154 if window == "IMMEDIATE" else 0x4D41524B4554))
    routes = [ROUTES[0]] * 25 + [ROUTES[1]] * 25
    rng.shuffle(routes)
    delayed_indices: set[int] = set()
    for route in ROUTES:
        positions = [index for index, selected in enumerate(routes) if selected == route]
        delayed_indices.update(rng.sample(positions, DELAYED_PER_ROUTE_PER_WINDOW[window][route]))
    return [{"index": index, "window": window, "route": route,
             "evaluation_group":"B" if index in delayed_indices else "A",
             "evaluation_delay_ms": EVALUATION_DELAY_MS if index in delayed_indices else 0}
            for index, route in enumerate(routes)]


def campaign_totals(window_results: dict[str, list[dict]]) -> dict:
    """Derive cumulative coverage; incomplete or malformed batches stay out of total verdict."""
    if not isinstance(window_results, dict) or set(window_results) != set(WINDOWS):
        return {"status": "DEGENERATE", "included_in_total": False, "reason": "both_windows_required"}
    counts = {route: 0 for route in ROUTES}
    delayed = {route: 0 for route in ROUTES}
    identities = set()
    total = 0
    per_window = {}
    for window in WINDOWS:
        rows = window_results[window]
        if not isinstance(rows, list) or len(rows) < 50:
            return {"status": "DEGENERATE", "included_in_total": False,
                    "reason": "window_sample_count_below_50", "window": window,
                    "n": len(rows) if isinstance(rows, list) else None}
        evaluation = evaluate_results(rows)
        if evaluation["coverage_status"] != "PASS":
            return {"status": evaluation["coverage_status"], "included_in_total": False,
                    "reason": "window_canonical_evidence_not_pass", "window": window,
                    "window_evaluation": evaluation}
        window_counts = {route: 0 for route in ROUTES}
        window_delayed = {route: 0 for route in ROUTES}
        for row in rows:
            if row.get("experiment_window") != window:
                return {"status":"UNKNOWN","included_in_total":False,
                        "reason":"window_identity_mismatch","window":window}
            expected_group = "B" if row.get("evaluation_delay_requested_ms") == EVALUATION_DELAY_MS else "A"
            if row.get("evaluation_group") != expected_group:
                return {"status":"UNKNOWN","included_in_total":False,
                        "reason":"evaluation_group_delay_mismatch","window":window}
            route = row.get("route")
            if route not in ROUTES:
                return {"status": "UNKNOWN", "included_in_total": False, "reason": "route_unknown"}
            counts[route] += 1
            window_counts[route] += 1
            total += 1
            if row.get("evaluation_delay_requested_ms") == EVALUATION_DELAY_MS:
                delayed[route] += 1
                window_delayed[route] += 1
            trigger = str(row.get("trigger_hash", "")).lower()
            if not HASH_RE.fullmatch(trigger) or trigger in identities:
                return {"status": "UNKNOWN", "included_in_total": False, "reason": "trigger_identity_missing_or_duplicate"}
            identities.add(trigger)
        if window_counts != {route: 25 for route in ROUTES}:
            return {"status": "UNKNOWN", "included_in_total": False, "reason": "window_route_allocation_mismatch",
                    "window": window, "window_route_counts": window_counts}
        if any(window_delayed[route] != DELAYED_PER_ROUTE_PER_WINDOW[window][route] for route in ROUTES):
            return {"status": "UNKNOWN", "included_in_total": False, "reason": "window_delay_balance_mismatch",
                    "window": window, "window_delayed_route_counts": window_delayed}
        per_window[window] = {"route_counts": window_counts, "delayed_route_counts": window_delayed,
                              "evaluation": evaluation}
    route_ok = counts == {"rh_official": 50, "blockrazor_us": 50}
    delay_ok = delayed == {route: sum(DELAYED_PER_ROUTE_PER_WINDOW[window][route] for window in WINDOWS)
                           for route in ROUTES}
    status = "PASS" if total == 100 and route_ok and delay_ok else "UNKNOWN"
    return {"status": status, "included_in_total": status == "PASS", "total_n": total,
            "route_counts": counts, "delayed_route_counts": delayed,
            "route_allocation_ok": route_ok, "delay_balance_ok": delay_ok,
            "per_window": per_window}


def _canonical_swap_proof(row: dict) -> tuple[bool, int | None]:
    proof = row.get("trigger_swap_receipt_proof", {})
    tx_hash = str(row.get("trigger_hash", "")).lower()
    if (not isinstance(proof, dict) or proof.get("basis") != "canonical_receipt_logs"
            or str(proof.get("transaction_hash", "")).lower() != tx_hash
            or not HASH_RE.fullmatch(str(proof.get("block_hash", "")))
            or type(proof.get("block_number")) is not int or proof["block_number"] < 0
            or type(proof.get("transaction_index")) is not int or proof["transaction_index"] < 0
            or type(proof.get("receipt_status")) is not int or proof.get("receipt_status") not in (0, 1)
            or proof.get("status") not in {"SWAP", "NO_SWAP"}):
        return False, None
    swaps = proof.get("swap_logs")
    if not isinstance(swaps, list):
        return False, None
    expected_topic = {"V2": "0xd78ad95fa46c994b6551d0da85fc275fe613ce37657fb8d5e3d130840159d822",
                      "V3": "0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67",
                      "V4": "0x40e9cecb9f5f1f1c5b9c97dec2917b7ee92e57ba5563708daca94dd84ad7112f"}
    log_indices = set()
    for log in swaps:
        if (not isinstance(log, dict) or log.get("abi_valid") is not True
                or log.get("protocol") not in {"V2", "V3", "V4"}
                or log.get("pool_registry_binding") not in {"target_pool_evidence", "canonical_event_abi"}
                or log.get("pool_registry_protocol") not in (None, log.get("protocol"))
                or str(log.get("topic0", "")).lower() != expected_topic[log["protocol"]]
                or not re.fullmatch(r"0x[0-9a-fA-F]{40}", str(log.get("address", "")))
                or str(log.get("transaction_hash", "")).lower() != tx_hash
                or str(log.get("block_hash", "")).lower() != proof["block_hash"].lower()
                or log.get("block_number") != proof["block_number"]
                or log.get("transaction_index") != proof["transaction_index"]
                or not isinstance(log.get("log_index"), str)
                or not re.fullmatch(r"0x(?:0|[1-9a-fA-F][0-9a-fA-F]*)", log["log_index"])):
            return False, None
        if int(log["log_index"], 16) in log_indices:
            return False, None
        log_indices.add(int(log["log_index"], 16))
    if proof["status"] == "SWAP" and not swaps:
        return False, None
    if proof["status"] == "SWAP" and proof["receipt_status"] != 1:
        return False, None
    if proof["status"] == "NO_SWAP" and swaps:
        return False, None
    return True, proof["block_number"] if proof["status"] == "SWAP" else None


def evaluate_results(rows: list[dict]) -> dict:
    route_counts = Counter(row.get("route") for row in rows)
    evidence_rows = [row for row in rows if row.get("trigger_ref") == "feed_message_seq"
                     and type(row.get("frame_ordinal")) is int and row.get("frame_ordinal", 0) > 0
                     and type(row.get("tx_ordinal")) is int
                     and isinstance(row.get("trigger_hash"), str) and HASH_RE.fullmatch(row["trigger_hash"])
                     and isinstance(row.get("tx_hash"), str) and HASH_RE.fullmatch(row["tx_hash"])
                     and row.get("trigger_selector_proof", {}).get("classification") ==
                     "router_selector_proxy_not_receipt_swap"]
    route_ok = dict(route_counts) == {"rh_official": 25, "blockrazor_us": 25}
    n_indexed = sum(
        type(row.get("k")) is int and row["k"] >= 0
        and type(row.get("trigger_block_n")) is int
        and type(row.get("own_block_n_plus_k")) is int
        and row["own_block_n_plus_k"] == row["trigger_block_n"] + row["k"]
        and type(row.get("own_transaction_index")) is int and row["own_transaction_index"] >= 0
        for row in rows)
    nonce_values = [row.get("nonce") for row in rows]
    nonce_ok = (all(type(value) is int and value >= 0 for value in nonce_values)
                and len(set(nonce_values)) == len(nonce_values)
                and all(b == a + 1 for a, b in zip(nonce_values, nonce_values[1:])))
    frame_ids = [row.get("frame_ordinal") for row in rows]
    trigger_hashes_unique = len({str(row.get("trigger_hash", "")).lower() for row in rows}) == len(rows)
    identity_ok = (len(evidence_rows) == len(rows) and nonce_ok
                   and trigger_hashes_unique and len(set(frame_ids)) == len(frame_ids))
    validated_proofs = [_canonical_swap_proof(row) for row in rows]
    swap_blocks = {block for valid, block in validated_proofs if valid and block is not None}
    if len(rows) < 50 or len(evidence_rows) < 50:
        coverage = "DEGENERATE"
        included = False
    elif (not route_ok or not identity_ok or n_indexed < 50
          or sum(valid for valid, _ in validated_proofs) < 50):
        coverage = "UNKNOWN"
        included = False
    elif len(swap_blocks) < 25:
        coverage = "UNKNOWN"
        included = False
    else:
        coverage = "PASS"
        included = True
    posthoc = evaluate_posthoc_opponent_analysis(rows)
    return {"trigger_count": len(rows), "route_counts": dict(route_counts),
            "selector_evidence_n": len(evidence_rows), "indexed_n": n_indexed,
            "canonical_receipt_n": sum(valid for valid, _ in validated_proofs),
            "canonical_swap_blocks": len(swap_blocks), "required_swap_blocks": 25,
            "coverage_status": coverage, "included_in_total": included,
            "posthoc_opponent_analysis": posthoc}


def evaluate_posthoc_opponent_analysis(rows: list[dict]) -> dict:
    """Summarize paired k=0/profit-tier evidence independently of probe coverage."""
    groups = defaultdict(set)
    eligible = 0
    missing_profit_tier = 0
    for row in rows:
        tier = row.get("profit_tier")
        if not isinstance(tier, str) or not tier:
            missing_profit_tier += 1
            continue
        if (row.get("k") == 0 and isinstance(row.get("trigger_hash"), str)
                and HASH_RE.fullmatch(row["trigger_hash"])
                and isinstance(row.get("trigger_pool"), str)
                and re.fullmatch(r"0x[0-9a-fA-F]{40}", row["trigger_pool"])
                and row.get("route") in ROUTES):
            eligible += 1
            groups[(row["trigger_hash"].lower(), row["trigger_pool"].lower(), tier)].add(row["route"])
    paired = sum(1 for routes in groups.values() if set(ROUTES).issubset(routes))
    status = "PASS" if paired > 0 else "UNKNOWN"
    return {"status": status, "paired_same_trigger_pool_k0_profit_tier_n": paired,
            "eligible_rows_n": eligible, "missing_profit_tier_n": missing_profit_tier,
            "included_in_probe_coverage": False}
