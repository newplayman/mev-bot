"""R046 triggered-mode deterministic allocation and evidence coverage rules."""
from __future__ import annotations

import random
import re
from collections import Counter

ROUTES = ("rh_official", "blockrazor_us")
HASH_RE = re.compile(r"0x[0-9a-fA-F]{64}")
MIN_SEND_INTERVAL_SECONDS = 6.0


def validate_mode_config(doc: dict) -> dict:
    if (not isinstance(doc, dict) or doc.get("schema") != "r046-triggered-mode-v1"
            or doc.get("mode") != "triggered" or doc.get("max_triggers") != 50
            or doc.get("seed_required") is not True
            or doc.get("route_allocation") != {"rh_official": 25, "blockrazor_us": 25,
                "single_route_per_nonce": True, "seeded_shuffle": True}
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
    return {"trigger_count": len(rows), "route_counts": dict(route_counts),
            "selector_evidence_n": len(evidence_rows), "indexed_n": n_indexed,
            "canonical_receipt_n": sum(valid for valid, _ in validated_proofs),
            "canonical_swap_blocks": len(swap_blocks), "required_swap_blocks": 25,
            "coverage_status": coverage, "included_in_total": included}
