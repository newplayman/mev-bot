#!/usr/bin/env python3
"""Finite, unsigned G2 exact-ring diagnostic plans and touch-window accounting.

This module creates request plans only. A caller must execute them on the
existing 8548 websocket and supply actual RPC responses; no network is opened
here. Outputs are DIAGNOSTIC_COMPARE_ONLY and never qualify a formal candidate.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Set

from w3leg_g2_candidate_builder import build_request, ROUTES, HELPER, WETH, POOL_RUNTIME_SHA256

AMOUNTS = (10**15, 10**16)
CALLER = "0x0000000000000000000000000000000000001001"
TARGET_POOLS = frozenset(p for route in ROUTES.values() for p in route["pools"])


def build_window_cases(block_number: int, block_hash: str, *, segment_id: str,
                       caller: str = CALLER) -> Dict[str, Any]:
    """Build exactly 4 pinned unsigned cases for a canonical touched block."""
    if block_number <= 0 or not re.fullmatch(r"0x[0-9a-fA-F]{64}", block_hash):
        raise ValueError("a positive block number and 32-byte canonical hash are required")
    head = {"number": hex(block_number), "hash": block_hash.lower()}
    cases = []
    for amount in AMOUNTS:
        for direction in ("forward", "reverse"):
            route = ROUTES[direction]
            candidate = {
                "schema": "g2-exact-ring-candidate/1",
                "candidate_id": f"{segment_id}:{block_number}:{direction}:{amount}",
                "chain_id": "0x1237",
                "caller": caller,
                "head": head,
                "route_id": direction,
                "pool_path": route["pools"],
                "token_path": route["tokens"],
                "amount_in_weth": str(amount),
                "amount_source": "fixed_diagnostic_grid_0.001_0.01_WETH; not a formal candidate",
            }
            plan = build_request(candidate)
            plan["mode"] = "DIAGNOSTIC_COMPARE_ONLY"
            plan["formal_candidate_qualified"] = False
            plan["next_head_terminal"] = {
                "required_number": hex(block_number + 1),
                "required_parent_hash": block_hash.lower(),
                "source": "same_single_ws_newHeads_subscription",
                "status": "PENDING_OBSERVATION",
            }
            plan["constraints"].append(
                "record next-head terminal from the same WS; late/drop remains explicit; never infer formal qualification"
            )
            cases.append(plan)
    return {
        "schema": "g2-diagnostic-compare-window/1",
        "mode": "DIAGNOSTIC_COMPARE_ONLY",
        "segment_id": segment_id,
        "head": head,
        "case_count": len(cases),
        "cases": cases,
        "qualification": "UNKNOWN",
        "formal_candidate_qualified": False,
        "helper_address": HELPER,
        "pool_runtime_sha256_expected": POOL_RUNTIME_SHA256,
        "rpc_requests_per_case": [len(case["rpc_methods"]) for case in cases],
        "diagnostic_only_reason": "G1 source is not frozen and no forward window is qualified",
    }


@dataclass
class TouchWindowTracker:
    """Bounded, deterministic bookkeeping for one in-flight touched block."""
    max_inflight: int = 1
    seen_keys: Set[str] = field(default_factory=set)
    active: Optional[Dict[str, Any]] = None
    drop_events: List[Dict[str, Any]] = field(default_factory=list)
    drop_counts: Dict[str, int] = field(default_factory=lambda: {
        "unmatched_pool": 0, "removed_log": 0, "duplicate_touch": 0,
        "busy": 0, "invalid_identity": 0, "late_case": 0, "health_unhealthy": 0,
    })

    def _drop(self, reason: str, log: Dict[str, Any]) -> None:
        self.drop_counts[reason] += 1
        self.drop_events.append({
            "reason": reason,
            "address": log.get("address"),
            "block_number": log.get("block_number"),
            "block_hash": log.get("block_hash"),
            "mono_ns": log.get("mono_ns"),
        })

    def on_touch(self, log: Dict[str, Any], canonical_heads: Dict[int, str], segment_id: str,
                 *, health_healthy: bool = True) -> Optional[Dict[str, Any]]:
        address = str(log.get("address", "")).lower()
        if address not in TARGET_POOLS:
            self._drop("unmatched_pool", log)
            return None
        if log.get("removed") is True:
            self._drop("removed_log", log)
            return None
        if not health_healthy:
            self._drop("health_unhealthy", log)
            return None
        try:
            block = int(str(log["block_number"]), 16)
            block_hash = str(log["block_hash"]).lower()
            int(block_hash, 16)
            if len(block_hash) != 66 or canonical_heads.get(block) != block_hash:
                raise ValueError("log block does not match the observed canonical head")
        except (KeyError, TypeError, ValueError):
            self._drop("invalid_identity", log)
            return None
        key = f"{block}:{block_hash}"
        if key in self.seen_keys:
            self._drop("duplicate_touch", log)
            return None
        self.seen_keys.add(key)
        if self.active is not None:
            self._drop("busy", log)
            return None
        self.active = {
            "block_number": block,
            "block_hash": block_hash,
            "segment_id": segment_id,
            "touch_mono_ns": int(log.get("mono_ns", 0)),
            "next_head_terminal": None,
            "cases": [],
            "late": False,
        }
        return build_window_cases(block, block_hash, segment_id=segment_id)

    def on_head(self, number: int, block_hash: str, parent_hash: str, mono_ns: int) -> bool:
        if self.active is None:
            return False
        expected = self.active["block_number"] + 1
        if number == expected and parent_hash.lower() == self.active["block_hash"]:
            self.active["next_head_terminal"] = {
                "number": number, "hash": block_hash.lower(), "parent_hash": parent_hash.lower(),
                "mono_ns": mono_ns,
            }
            return True
        return False

    def record_case(self, *, case_id: str, status: str, gross_delta_wei: Optional[str],
                    completed_mono_ns: int, rpc_count: int, error: Optional[str] = None,
                    phase: str = "qb", phase_block_number: Optional[int] = None,
                    phase_block_hash: Optional[str] = None) -> Dict[str, Any]:
        if self.active is None:
            raise RuntimeError("no active diagnostic touch window")
        terminal = self.active["next_head_terminal"]
        late = phase == "qb" and terminal is not None and completed_mono_ns > terminal["mono_ns"]
        row = {
            "case_id": case_id, "status": status, "gross_delta_wei": gross_delta_wei,
            "phase": phase,
            "phase_block_number": phase_block_number,
            "phase_block_hash": phase_block_hash.lower() if phase_block_hash else None,
            "completed_mono_ns": completed_mono_ns, "rpc_count": rpc_count,
            "late": late, "terminal_observed": terminal is not None,
            "error": error, "formal_candidate_qualified": False,
        }
        self.active["cases"].append(row)
        return row

    def close_window(self, close_mono_ns: int) -> Dict[str, Any]:
        if self.active is None:
            raise RuntimeError("no active diagnostic touch window")
        result = dict(self.active)
        terminal = result["next_head_terminal"]
        for case in result["cases"]:
            case["terminal_observed"] = terminal is not None
            case["late"] = case.get("phase") == "qb" and terminal is not None and case["completed_mono_ns"] > terminal["mono_ns"]
        late_cases = [case for case in result["cases"] if case["late"]]
        self.drop_counts["late_case"] = len(late_cases)
        for case in late_cases:
            self.drop_events.append({
                "reason": "late_case", "case_id": case["case_id"], "phase": case["phase"],
                "completed_mono_ns": case["completed_mono_ns"], "terminal_mono_ns": terminal["mono_ns"],
            })
        result["drop_counts"] = dict(self.drop_counts)
        result["drop_events"] = list(self.drop_events)
        result.update({
            "mode": "DIAGNOSTIC_COMPARE_ONLY",
            "close_mono_ns": close_mono_ns,
            "cases_expected": 8,
            "cases_observed": len(result["cases"]),
            "late_count": sum(1 for case in result["cases"] if case["late"]),
            "drop_counts": dict(self.drop_counts),
            "drop_events": list(self.drop_events),
            "qualification": "UNKNOWN",
            "formal_candidate_qualified": False,
        })
        self.active = None
        return result
