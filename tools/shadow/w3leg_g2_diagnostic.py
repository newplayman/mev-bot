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
    pending_capacity: int = 64
    max_pending_age_ms: float = 250.0
    seen_keys: Set[str] = field(default_factory=set)
    active: Optional[Dict[str, Any]] = None
    drop_events: List[Dict[str, Any]] = field(default_factory=list)
    drop_counts: Dict[str, int] = field(default_factory=lambda: {
        "unmatched_pool": 0, "removed_log": 0, "duplicate_touch": 0,
        "busy": 0, "invalid_identity": 0, "late_case": 0,
        "health_unhealthy": 0,
        "overflow": 0, "expiry": 0, "mismatch": 0,
        "removed": 0, "duplicate": 0, "hash_mismatch": 0,
    })
    pending_logs: Dict[int, Dict[str, Any]] = field(default_factory=dict)

    def _drop(self, reason: str, log: Dict[str, Any], extra: Optional[Dict[str, Any]] = None) -> None:
        canonical_reason = reason
        if reason in ("removed", "removed_log"):
            canonical_reason = "removed"
        elif reason in ("duplicate", "duplicate_touch"):
            canonical_reason = "duplicate"
        elif reason in ("mismatch", "hash_mismatch"):
            canonical_reason = "mismatch"

        self.drop_counts[canonical_reason] = self.drop_counts.get(canonical_reason, 0) + 1
        if canonical_reason == "removed":
            self.drop_counts["removed_log"] = self.drop_counts.get("removed_log", 0) + 1
        elif canonical_reason == "duplicate":
            self.drop_counts["duplicate_touch"] = self.drop_counts.get("duplicate_touch", 0) + 1
        elif canonical_reason == "mismatch":
            self.drop_counts["hash_mismatch"] = self.drop_counts.get("hash_mismatch", 0) + 1
            self.drop_counts["invalid_identity"] = self.drop_counts.get("invalid_identity", 0) + 1

        event = {
            "reason": canonical_reason,
            "address": log.get("address"),
            "block_number": log.get("block_number", log.get("blockNumber")),
            "block_hash": log.get("block_hash", log.get("blockHash")),
            "mono_ns": log.get("mono_ns"),
        }
        if extra:
            event.update(extra)
        self.drop_events.append(event)

    def _prune_expired_pending(self, now_mono_ns: int) -> None:
        if now_mono_ns <= 0:
            return
        max_age_ns = int(self.max_pending_age_ms * 1_000_000)
        expired_blocks = [
            b for b, entry in self.pending_logs.items()
            if (now_mono_ns - entry["log_receive_mono_ns"]) > max_age_ns
        ]
        for b in expired_blocks:
            entry = self.pending_logs.pop(b)
            self._drop("expiry", entry["raw_log"], {
                "age_ms": (now_mono_ns - entry["log_receive_mono_ns"]) / 1_000_000.0
            })

    def on_touch(self, log: Dict[str, Any], canonical_heads: Dict[int, str], segment_id: str,
                 *, health_healthy: bool = True, health_epoch: int = 0) -> Optional[Dict[str, Any]]:
        address = str(log.get("address", "")).lower()
        if address not in TARGET_POOLS:
            self._drop("unmatched_pool", log)
            return None
        if log.get("removed") is True:
            self._drop("removed", log)
            return None
        if not health_healthy:
            self._drop("health_unhealthy", log)
            return None
        try:
            raw_b = log.get("block_number", log.get("blockNumber"))
            if isinstance(raw_b, str) and raw_b.startswith("0x"):
                block = int(raw_b, 16)
            else:
                block = int(raw_b)
            raw_hash = log.get("block_hash", log.get("blockHash", ""))
            block_hash = str(raw_hash).lower()
            int(block_hash, 16)
            if len(block_hash) != 66:
                raise ValueError("block_hash must be 32-byte hex")
        except (KeyError, TypeError, ValueError):
            self._drop("invalid_identity", log)
            return None

        now_mono_ns = int(log.get("mono_ns", 0))
        if now_mono_ns > 0:
            self._prune_expired_pending(now_mono_ns)

        key = f"{block}:{block_hash}"
        if key in self.seen_keys:
            self._drop("duplicate", log)
            return None

        # 1. 既有逻辑：若 matching head 先到
        if block in canonical_heads:
            if canonical_heads[block] != block_hash:
                self._drop("mismatch", log, {"canonical_head_hash": canonical_heads[block]})
                return None
            if self.active is not None:
                self._drop("busy", log)
                return None
            self.seen_keys.add(key)
            self.active = {
                "block_number": block,
                "block_hash": block_hash,
                "segment_id": segment_id,
                "touch_mono_ns": now_mono_ns,
                "log_receive_mono_ns": now_mono_ns,
                "laterhead_mono_ns": None,
                "address": address,
                "tx_hash": str(log.get("tx_hash", log.get("transactionHash", ""))),
                "log_index": int(log.get("log_index", log.get("logIndex", 0))),
                "next_head_terminal": None,
                "cases": [],
                "late": False,
            }
            return build_window_cases(block, block_hash, segment_id=segment_id)

        # 2. head 暂未到：放入有限 pending 缓存
        if block in self.pending_logs:
            self._drop("duplicate", log)
            return None

        if len(self.pending_logs) >= self.pending_capacity:
            self._drop("overflow", log, {"pending_count": len(self.pending_logs)})
            return None

        self.pending_logs[block] = {
            "address": address,
            "block_number": block,
            "block_hash": block_hash,
            "log_receive_mono_ns": now_mono_ns,
            "tx_hash": str(log.get("tx_hash", log.get("transactionHash", ""))),
            "log_index": int(log.get("log_index", log.get("logIndex", 0))),
            "raw_log": log,
            "segment_id": segment_id,
            "health_epoch": health_epoch,
        }
        return None

    def match_pending_head(self, number: int, block_hash: str, mono_ns: int,
                           segment_id: Optional[str] = None, *, health_healthy: bool = True,
                           health_epoch: int = 0) -> Optional[Dict[str, Any]]:
        """Dispatch a single queued job when its matching canonical head arrives on the same WS."""
        if mono_ns > 0:
            self._prune_expired_pending(mono_ns)

        if number not in self.pending_logs:
            return None

        entry = self.pending_logs.pop(number)
        seg_id = segment_id or entry.get("segment_id", "")
        clean_block_hash = block_hash.lower()

        if not health_healthy or entry.get("health_epoch", health_epoch) != health_epoch:
            self._drop("health_unhealthy", entry["raw_log"], {
                "queued_health_epoch": entry.get("health_epoch"),
                "head_health_epoch": health_epoch,
            })
            return None

        if entry["block_hash"] != clean_block_hash:
            self._drop("mismatch", entry["raw_log"], {"head_hash": clean_block_hash})
            return None

        key = f"{number}:{clean_block_hash}"
        if key in self.seen_keys:
            self._drop("duplicate", entry["raw_log"])
            return None

        if self.active is not None:
            self._drop("busy", entry["raw_log"])
            return None

        self.seen_keys.add(key)
        self.active = {
            "block_number": number,
            "block_hash": clean_block_hash,
            "segment_id": seg_id,
            "touch_mono_ns": entry["log_receive_mono_ns"],
            "log_receive_mono_ns": entry["log_receive_mono_ns"],
            "laterhead_mono_ns": mono_ns,
            "address": entry["address"],
            "tx_hash": entry["tx_hash"],
            "log_index": entry["log_index"],
            "next_head_terminal": None,
            "cases": [],
            "late": False,
        }
        return build_window_cases(number, clean_block_hash, segment_id=seg_id)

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
