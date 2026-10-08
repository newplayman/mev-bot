#!/usr/bin/env python3
"""Bounded, read-only posthoc probe of tx0 writes vs the first ordinary tx's prestate touch set.

No RPC is issued at import time. Live execution additionally requires the observer
supervisor's inherited control pipe; no WebSocket or feed connection is opened here.
"""
from __future__ import annotations
import argparse
from contextlib import contextmanager
import json
import os
import select
import signal
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any, Callable, Protocol

from probe import (
    EXPECTED_CHAIN_ID, EXPECTED_FEED_HOST, MAX_RPC_RESPONSE_BYTES,
    ProbeStop, canonical_json, classify_start_tx0,
    parse_quantity, parse_optional_quantity, sha_json, valid_hash, validate_block,
)

MAX_BLOCKS = 3
MAX_PROOFS_PER_CANDIDATE = 4
MAX_RUNTIME_S = 30.0
RPC_TIMEOUT_S = 2.0
HEAD_PROGRESS_TIMEOUT_S = 8.0
HEAD_POLL_INTERVAL_S = 0.25
OBSERVER_HEARTBEAT_MAX_AGE_S = 3.0
ROOT_DISK_LIMIT_PERCENT = 85.0
P4_WINDOW_PATH = "/data/census_work/P4_WINDOW"
TRACE_PRESTATE = {"tracer": "prestateTracer", "timeout": "1s", "tracerConfig": {"diffMode": False}}
TRACE_DIFF = {"tracer": "prestateTracer", "timeout": "1s", "tracerConfig": {"diffMode": True}}


class _AbsoluteDeadlineExceeded(BaseException):
    pass


@contextmanager
def absolute_deadline(timeout_s: float):
    """Interrupt even a slow-drip urllib response; available only in the main thread."""
    if not hasattr(signal, "setitimer") or threading.current_thread() is not threading.main_thread():
        raise ProbeStop("ABSOLUTE_DEADLINE_UNAVAILABLE")
    if timeout_s <= 0:
        raise ProbeStop("TOTAL_DEADLINE")
    old_handler = signal.getsignal(signal.SIGALRM)
    old_timer = signal.getitimer(signal.ITIMER_REAL)
    started = time.monotonic()

    def expire(_signum: int, _frame: Any) -> None:
        raise _AbsoluteDeadlineExceeded()

    signal.signal(signal.SIGALRM, expire)
    signal.setitimer(signal.ITIMER_REAL, timeout_s)
    try:
        yield
    finally:
        elapsed = time.monotonic() - started
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, old_handler)
        if old_timer[0] > 0:
            remaining = old_timer[0] - elapsed
            signal.setitimer(signal.ITIMER_REAL, max(0.000001, remaining), old_timer[1])


class SuccessorTransport(Protocol):
    def call(self, method: str, params: list[Any], timeout_s: float) -> Any: ...


@dataclass(frozen=True)
class SuccessorConfig:
    rpc_url: str = "http://127.0.0.1:8547"
    p4_window_path: str = P4_WINDOW_PATH
    max_blocks: int = MAX_BLOCKS
    runtime_s: float = MAX_RUNTIME_S
    request_timeout_s: float = RPC_TIMEOUT_S
    disk_limit_percent: float = ROOT_DISK_LIMIT_PERCENT


class ObserverControl:
    """Line-oriented supervisor health pipe. EOF or active=false halts before/after each RPC."""
    def __init__(self, fd: int):
        self.fd = fd
        os.set_blocking(fd, False)
        self.buffer = bytearray()
        self.active = False
        self.sequence = -1
        self.last_heartbeat_mono = 0.0

    def _read_event(self, deadline: float) -> dict[str, Any]:
        while True:
            pos = self.buffer.find(b"\n")
            if pos >= 0:
                line = bytes(self.buffer[:pos]); del self.buffer[:pos + 1]
                try:
                    event = json.loads(line)
                except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                    raise ProbeStop("OBSERVER_CONTROL_JSON_INVALID") from exc
                if not isinstance(event, dict):
                    raise ProbeStop("OBSERVER_CONTROL_EVENT_INVALID")
                return event
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise ProbeStop("OBSERVER_CONTROL_TIMEOUT")
            readable, _, _ = select.select([self.fd], [], [], remaining)
            if not readable:
                raise ProbeStop("OBSERVER_CONTROL_TIMEOUT")
            try:
                chunk = os.read(self.fd, 4096)
            except BlockingIOError:
                continue
            if not chunk:
                raise ProbeStop("OBSERVER_CONTROL_CLOSED")
            self.buffer.extend(chunk)
            if len(self.buffer) > 65536:
                raise ProbeStop("OBSERVER_CONTROL_BUFFER_LIMIT")

    def wait_ready(self, deadline: float) -> dict[str, Any]:
        event = self._read_event(deadline)
        seq = validate_ready_event(event)
        age_ns = time.monotonic_ns() - event["received_mono_ns"]
        if age_ns < 0 or age_ns > 5_000_000_000:
            raise ProbeStop("OBSERVER_READY_EVENT_STALE", str(age_ns))
        self.sequence, self.active = seq, True
        self.last_heartbeat_mono = time.monotonic()
        return event

    def check(self) -> None:
        if not self.active:
            raise ProbeStop("OBSERVER_HEALTH_NOT_ACTIVE")
        while True:
            readable, _, _ = select.select([self.fd], [], [], 0)
            if not readable:
                break
            try:
                chunk = os.read(self.fd, 4096)
            except BlockingIOError:
                break
            if not chunk:
                self.active = False
                raise ProbeStop("OBSERVER_CONTROL_CLOSED")
            self.buffer.extend(chunk)
            if len(self.buffer) > 65536:
                raise ProbeStop("OBSERVER_CONTROL_BUFFER_LIMIT")
            while b"\n" in self.buffer:
                line, _, rest = self.buffer.partition(b"\n")
                self.buffer = bytearray(rest)
                try:
                    event = json.loads(line)
                except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                    raise ProbeStop("OBSERVER_CONTROL_JSON_INVALID") from exc
                if not isinstance(event, dict) or event.get("kind") != "observer_health":
                    raise ProbeStop("OBSERVER_CONTROL_EVENT_INVALID")
                seq = event.get("sequence")
                if not isinstance(seq, int) or seq <= self.sequence:
                    raise ProbeStop("OBSERVER_HEALTH_SEQUENCE_NOT_INCREASING")
                self.sequence = seq
                if event.get("status") != "active":
                    self.active = False
                    raise ProbeStop("OBSERVER_HEALTH_STOPPED", str(event.get("reason", "unspecified")))
                self.last_heartbeat_mono = time.monotonic()
        if time.monotonic() - self.last_heartbeat_mono > OBSERVER_HEARTBEAT_MAX_AGE_S:
            self.active = False
            raise ProbeStop("OBSERVER_HEARTBEAT_STALE")


class SuccessorProbe:
    def __init__(self, transport: SuccessorTransport, config: SuccessorConfig = SuccessorConfig(), *,
                 p4_exists: Callable[[str], bool] | None = None,
                 disk_percent: Callable[[], float] | None = None,
                 observer_check: Callable[[], None] | None = None,
                 mono_ns: Callable[[], int] = time.monotonic_ns,
                 wall_ns: Callable[[], int] = time.time_ns,
                 mono: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], None] = time.sleep,
                 emit: Callable[[dict[str, Any]], None] | None = None):
        if not 1 <= config.max_blocks <= MAX_BLOCKS or not 0 < config.runtime_s <= MAX_RUNTIME_S or not 0 < config.request_timeout_s <= RPC_TIMEOUT_S:
            raise ValueError("configured bounds exceed successor probe limits")
        self.transport, self.config = transport, config
        self.p4_exists = p4_exists or (lambda p: os.path.exists(p))
        self.disk_percent = disk_percent or self._root_disk_percent
        self.observer_check = observer_check or (lambda: None)
        self.mono_ns, self.wall_ns, self.mono, self.sleep = mono_ns, wall_ns, mono, sleep
        self.emit = emit
        self.records: list[dict[str, Any]] = []
        self.deadline = 0.0

    def _root_disk_percent(self) -> float:
        stat = os.statvfs("/")
        used, available = stat.f_blocks - stat.f_bfree, stat.f_bavail
        return 100 * used / (used + available) if used + available else 100.0

    def _record(self, row: dict[str, Any]) -> None:
        self.records.append(row)
        if self.emit:
            self.emit(row)

    def _gate(self, point: str) -> None:
        if self.p4_exists(self.config.p4_window_path):
            raise ProbeStop("P4_WINDOW_PRESENT", point)
        pct = self.disk_percent()
        if pct > self.config.disk_limit_percent:
            raise ProbeStop("ROOT_DISK_LIMIT", f"{pct:.3f}%>{self.config.disk_limit_percent:.3f}% at {point}")
        if self.mono() >= self.deadline:
            raise ProbeStop("TOTAL_DEADLINE")
        self.observer_check()

    def _rpc(self, method: str, params: list[Any]) -> tuple[Any, dict[str, Any]]:
        if method not in SuccessorHttpJsonRpc.ALLOWLIST:
            raise ProbeStop("RPC_METHOD_BLOCKED", method)
        self._gate("before:" + method)
        began_mono, began_wall = self.mono_ns(), self.wall_ns()
        remaining_s = self.deadline - self.mono()
        if remaining_s <= 0:
            raise ProbeStop("TOTAL_DEADLINE")
        timeout = min(self.config.request_timeout_s, remaining_s)
        response_error: ProbeStop | None = None
        try:
            result = self.transport.call(method, params, timeout)
        except Exception as exc:
            transport_error: Exception | None = exc
            result = None
        else:
            transport_error = None
        ended_mono, ended_wall = self.mono_ns(), self.wall_ns()
        if transport_error is None and len(canonical_json(result).encode()) > MAX_RPC_RESPONSE_BYTES:
            response_error = ProbeStop("RPC_RESPONSE_LIMIT", method)
        row = {"method": method, "params": params, "started_mono_ns": began_mono, "ended_mono_ns": ended_mono,
               "elapsed_ns": max(0, ended_mono - began_mono), "started_wall_ns": began_wall, "ended_wall_ns": ended_wall,
               "result_sha256": sha_json(result) if transport_error is None and response_error is None else None,
               "raw_result": result if transport_error is None and response_error is None else None,
               "transport_status": "ERROR_NO_RETRY" if transport_error is not None else ("RESPONSE_LIMIT" if response_error is not None else "OK"),
               "transport_error": None if transport_error is None else f"{type(transport_error).__name__}: {transport_error}"}
        post_gate_error: ProbeStop | None = None
        try:
            self._gate("after:" + method)
        except ProbeStop as exc:
            post_gate_error = exc
        row["post_gate_status"] = "STOP" if post_gate_error is not None else "OK"
        row["post_gate_stop"] = None if post_gate_error is None else post_gate_error.reason
        self._record({"kind": "rpc", **row})
        if post_gate_error is not None:
            raise post_gate_error
        if response_error is not None:
            raise response_error
        if transport_error is not None:
            raise ProbeStop("RPC_ERROR_NO_RETRY", f"{method}: {type(transport_error).__name__}: {transport_error}") from transport_error
        return result, row

    def _head_progress(self) -> tuple[dict[str, Any], dict[str, Any]]:
        first, _ = self._rpc("eth_getBlockByNumber", ["latest", False])
        validate_block(first, require_transactions=False)
        poll_deadline = min(self.deadline, self.mono() + HEAD_PROGRESS_TIMEOUT_S)
        while self.mono() < poll_deadline:
            self.sleep(min(HEAD_POLL_INTERVAL_S, max(0.0, poll_deadline - self.mono())))
            current, _ = self._rpc("eth_getBlockByNumber", ["latest", False])
            validate_block(current, require_transactions=False)
            old_n = parse_quantity(first["number"], "head.number")
            cur_n = parse_quantity(current["number"], "head.number")
            if cur_n > old_n:
                return first, current
            if cur_n < old_n or (cur_n == old_n and str(current.get("hash", "")).lower() != str(first.get("hash", "")).lower()):
                raise ProbeStop("HEAD_REORG_OR_REGRESSION")
            first = current
        raise ProbeStop("HEAD_PROGRESS_NOT_OBSERVED_WITHIN_BOUND")

    @staticmethod
    def _first_ordinary(block: dict[str, Any]) -> dict[str, Any] | None:
        txs = block.get("transactions")
        if not isinstance(txs, list):
            return None
        for index, tx in enumerate(txs):
            if not isinstance(tx, dict):
                continue
            if tx.get("transactionIndex") is not None:
                supplied_index = parse_optional_quantity(tx.get("transactionIndex"))
                if supplied_index is None or supplied_index != index:
                    raise ProbeStop("BLOCK_TX_INDEX_MISMATCH", f"array={index}, tx={supplied_index}")
            if index == 0 and str(tx.get("type", "")).lower() == "0x6a":
                continue
            sender = tx.get("from")
            sender_valid = isinstance(sender, str) and len(sender) == 42 and sender.startswith("0x")
            if sender_valid:
                try: int(sender[2:], 16)
                except ValueError: sender_valid = False
            if str(tx.get("type", "")).lower() != "0x6a":
                if not valid_hash(tx.get("hash")):
                    raise ProbeStop("ORDINARY_TX_HASH_INVALID", str(index))
                if not sender_valid:
                    raise ProbeStop("ORDINARY_TX_SENDER_MISSING_OR_INVALID", str(index))
                tx_copy = dict(tx)
                tx_copy.setdefault("transactionIndex", hex(index))
                tx_copy["block_array_index"] = index
                return tx_copy
        return None

    @staticmethod
    def _diff_write_set(trace: Any) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        if not isinstance(trace, dict) or not isinstance(trace.get("pre"), dict) or not isinstance(trace.get("post"), dict):
            return [], [{"reason": "TRACE_GAP_OR_DIFFMODE_UNSUPPORTED"}]
        pre, post = trace["pre"], trace["post"]
        writes: list[dict[str, Any]] = []
        unknown: list[dict[str, Any]] = []
        for address in sorted(set(pre) | set(post), key=str.lower):
            old, new = pre.get(address), post.get(address)
            if not isinstance(old, dict) or not isinstance(new, dict):
                unknown.append({"address": address, "reason": "ACCOUNT_MISSING_ONE_SIDE"}); continue
            for field in sorted((set(old) | set(new)) - {"storage"}):
                if field not in old or field not in new:
                    unknown.append({"address": address, "field": field, "reason": "FIELD_MISSING_ONE_SIDE"})
                elif canonical_json(old[field]) != canonical_json(new[field]):
                    writes.append({"address": address, "field": field, "old": old[field], "new": new[field]})
            a, b = old.get("storage"), new.get("storage")
            if not isinstance(a, dict) or not isinstance(b, dict):
                if a != b:
                    unknown.append({"address": address, "field": "storage", "reason": "STORAGE_MAP_MISSING_ONE_SIDE"})
                continue
            for slot in sorted(set(a) | set(b), key=str.lower):
                if slot not in a or slot not in b:
                    unknown.append({"address": address, "field": "storage", "slot": slot, "reason": "SLOT_MISSING_ONE_SIDE"})
                elif canonical_json(a[slot]) != canonical_json(b[slot]):
                    writes.append({"address": address, "field": "storage", "slot": slot, "old": a[slot], "new": b[slot]})
        return writes, unknown

    @staticmethod
    def _touch_overlap(writes: list[dict[str, Any]], prestate: Any) -> list[dict[str, Any]]:
        if not isinstance(prestate, dict):
            return []
        pre = prestate.get("pre") if isinstance(prestate.get("pre"), dict) else prestate
        if not isinstance(pre, dict):
            return []
        pre_by_address = {str(key).lower(): value for key, value in pre.items()}
        out = []
        for write in writes:
            acct = pre_by_address.get(write["address"].lower())
            if not isinstance(acct, dict):
                out.append({**write, "touch_status": "NOT_REPORTED", "read_proven": False}); continue
            if write["field"] == "storage":
                slots = acct.get("storage")
                if not isinstance(slots, dict):
                    out.append({**write, "touch_status": "STORAGE_NOT_REPORTED", "read_proven": False}); continue
                found = next((k for k in slots if str(k).lower() == str(write["slot"]).lower()), None)
                if found is None:
                    out.append({**write, "touch_status": "NOT_REPORTED", "read_proven": False})
                else:
                    value = slots[found]
                    out.append({**write, "touch_status": "PRESTATE_TOUCH_OVERLAP", "ordinary_prestate_value": value,
                                "equals_tx0_post_value": canonical_json(value) == canonical_json(write["new"]), "read_proven": False})
            elif write["field"] in acct:
                value = acct[write["field"]]
                out.append({**write, "touch_status": "PRESTATE_TOUCH_OVERLAP", "ordinary_prestate_value": value,
                            "equals_tx0_post_value": canonical_json(value) == canonical_json(write["new"]), "read_proven": False})
            else:
                out.append({**write, "touch_status": "FIELD_NOT_REPORTED", "read_proven": False})
        return out

    @staticmethod
    def _proof_summary(address: str, requested_slots: list[str], result: Any, anchor: str) -> dict[str, Any]:
        if not isinstance(result, dict) or str(result.get("address", "")).lower() != address.lower():
            return {"address": address, "anchor_block_hash": anchor, "status": "PROOF_RESPONSE_MISSING_OR_ADDRESS_MISMATCH",
                    "account_exists": None, "nonce": None, "balance": None, "code_hash": None, "storage_hash": None,
                    "zero_values_are_not_absence_evidence": True}
        needed = ["accountProof", "nonce", "balance", "codeHash", "storageHash"]
        complete = all(k in result for k in needed) and isinstance(result.get("accountProof"), list)
        storage_proof = result.get("storageProof")
        storage_rows = []
        if isinstance(storage_proof, list):
            for row in storage_proof:
                if isinstance(row, dict):
                    storage_rows.append({"key": row.get("key"), "value": row.get("value"),
                                         "proof_nodes": len(row.get("proof", [])) if isinstance(row.get("proof"), list) else None})
        return {"address": address, "anchor_block_hash": anchor,
                "status": "RPC_PROOF_FIELDS_PRESENT_UNVERIFIED" if complete else "RPC_PROOF_FIELDS_INCOMPLETE",
                "account_exists": None, "nonce": result.get("nonce"), "balance": result.get("balance"),
                "code_hash": result.get("codeHash"), "storage_hash": result.get("storageHash"),
                "account_proof_nodes": len(result.get("accountProof", [])) if isinstance(result.get("accountProof"), list) else None,
                "requested_storage_keys": requested_slots, "storage_proof_rows": storage_rows,
                "proof_sha256": sha_json(result), "proof_cryptographic_validation": "NOT_PERFORMED",
                "zero_values_are_not_absence_evidence": True}

    def _sample(self, block_hash: str, expected_parent_hash: str) -> dict[str, Any]:
        block, _ = self._rpc("eth_getBlockByHash", [block_hash, True])
        validate_block(block, require_transactions=True)
        if str(block.get("hash", "")).lower() != block_hash.lower() or str(block.get("parentHash", "")).lower() != expected_parent_hash.lower():
            raise ProbeStop("BLOCK_HASH_OR_PARENT_MISMATCH")
        number = parse_quantity(block["number"], "block.number")
        parent, _ = self._rpc("eth_getBlockByHash", [expected_parent_hash, False])
        validate_block(parent, require_transactions=False)
        if parse_quantity(parent["number"], "parent.number") + 1 != number or not valid_hash(parent.get("stateRoot")):
            raise ProbeStop("PARENT_HEADER_BINDING_INVALID")
        txs = block["transactions"]
        tx0 = classify_start_tx0(txs[0] if txs else None, number)
        if not tx0.get("eligible_start_block_tx0"):
            return {"kind": "successor_candidate", "block_number": number, "block_hash": block_hash,
                    "status": "TX0_NOT_VERIFIED_STARTBLOCK", "tx0": tx0, "parent_header": parent}
        ordinary = self._first_ordinary(block)
        if ordinary is None:
            return {"kind": "successor_candidate", "block_number": number, "block_hash": block_hash,
                    "status": "NO_ORDINARY_SIGNED_TX_AFTER_TX0", "tx0": tx0, "parent_header": parent,
                    "write_readset_overlap": "UNKNOWN"}
        tx0_hash, ordinary_hash = tx0["hash"], ordinary["hash"]
        tx0_receipt, _ = self._rpc("eth_getTransactionReceipt", [tx0_hash])
        receipt_match = isinstance(tx0_receipt, dict) and str(tx0_receipt.get("transactionHash", "")).lower() == tx0_hash.lower() and str(tx0_receipt.get("blockHash", "")).lower() == block_hash.lower() and parse_optional_quantity(tx0_receipt.get("blockNumber")) == number and parse_optional_quantity(tx0_receipt.get("transactionIndex")) == 0
        tx0_diff, _ = self._rpc("debug_traceTransaction", [tx0_hash, TRACE_DIFF])
        ordinary_prestate, _ = self._rpc("debug_traceTransaction", [ordinary_hash, TRACE_PRESTATE])
        writes, unknown_writes = self._diff_write_set(tx0_diff)
        overlaps = self._touch_overlap(writes, ordinary_prestate)
        prestate_map = ordinary_prestate.get("pre", ordinary_prestate) if isinstance(ordinary_prestate, dict) else {}
        prestate_by_address = {str(k).lower(): v for k, v in prestate_map.items()} if isinstance(prestate_map, dict) else {}
        traced_addresses = {str(a).lower() for a in prestate_map} if isinstance(prestate_map, dict) else set()
        priority_addresses = [str(ordinary.get("from", "")).lower(), str(ordinary.get("to", "")).lower()]
        proof_candidates = []
        for address in priority_addresses + sorted(traced_addresses):
            if address not in proof_candidates and address not in {"", "none"}:
                proof_candidates.append(address)
        proof_addresses = proof_candidates[:MAX_PROOFS_PER_CANDIDATE]
        proof_unqueried = proof_candidates[MAX_PROOFS_PER_CANDIDATE:]
        proofs = []
        for address in proof_addresses:
            if len(address) != 42 or not address.startswith("0x"):
                proofs.append({"address": address, "status": "ADDRESS_INVALID", "account_exists": None,
                               "zero_values_are_not_absence_evidence": True})
                continue
            acct = prestate_by_address.get(address.lower(), {})
            storage = acct.get("storage") if isinstance(acct, dict) and isinstance(acct.get("storage"), dict) else {}
            requested_slots = sorted((str(k) for k in storage), key=str.lower)[:16]
            for write in writes:
                if write.get("address", "").lower() == address.lower() and write.get("field") == "storage":
                    if write.get("slot") not in requested_slots and len(requested_slots) < 16:
                        requested_slots.append(write["slot"])
            proof, _ = self._rpc("eth_getProof", [address, requested_slots, {"blockHash": expected_parent_hash, "requireCanonical": True}])
            proofs.append(self._proof_summary(address, requested_slots, proof, expected_parent_hash))
        canonical_after, _ = self._rpc("eth_getBlockByNumber", [hex(number), False])
        validate_block(canonical_after, require_transactions=False)
        canonical = str(canonical_after.get("hash", "")).lower() == block_hash.lower()
        result = {"kind": "successor_candidate", "block_number": number, "block_hash": block_hash,
                  "parent_hash": expected_parent_hash, "parent_header": parent, "parent_header_source": "eth_getBlockByHash",
                  "parent_state_root": parent.get("stateRoot"), "tx0": tx0,
                  "tx0_receipt": {"binding": "MATCHED" if receipt_match else "MISMATCH_OR_UNKNOWN",
                                   "status": tx0_receipt.get("status") if isinstance(tx0_receipt, dict) else None,
                                   "logs_count": len(tx0_receipt.get("logs", [])) if isinstance(tx0_receipt, dict) and isinstance(tx0_receipt.get("logs"), list) else None,
                                   "raw": tx0_receipt, "sha256": sha_json(tx0_receipt)},
                  "tx0_diff": {"raw": tx0_diff, "sha256": sha_json(tx0_diff)},
                  "ordinary_tx": {"hash": ordinary_hash, "type": ordinary.get("type"), "transaction_index": ordinary.get("transactionIndex"),
                                  "block_array_index": ordinary.get("block_array_index"),
                                  "from": ordinary.get("from"), "to": ordinary.get("to"), "input": ordinary.get("input", ordinary.get("data"))},
                  "ordinary_prestate": {"raw": ordinary_prestate, "sha256": sha_json(ordinary_prestate)},
                  "tx0_changed_write_set": writes, "tx0_write_set_unknowns": unknown_writes,
                  "overlap_check": overlaps,
                  "overlap_semantics": "PRESTATE_TOUCHSET_OVERLAP_ONLY; tracer does not distinguish read from write",
                  "sender_target_parent_proofs": proofs,
                  "proof_scope": {"max_proofs_per_candidate": MAX_PROOFS_PER_CANDIDATE,
                                  "prestate_traced_address_count": len(traced_addresses),
                                  "unqueried_addresses": proof_unqueried},
                  "account_absence_semantics": "UNKNOWN; proof values are not converted to zero or treated as cryptographically verified absence",
                  "canonicality": {"check": "eth_getBlockByNumber at candidate height after traces", "hash_matches": canonical,
                                   "observed_hash": canonical_after.get("hash")},
                  "status": "POSTHOC_TRACE_ANALYSIS" if canonical and receipt_match else "BINDING_OR_CANONICALITY_GAP",
                  "net_early_asserted": False, "head_health_asserted": False, "head_progress_observed": True}
        return result

    def run(self, ready_event: dict[str, Any]) -> list[dict[str, Any]]:
        if not self.deadline:
            self.deadline = self.mono() + self.config.runtime_s
        try:
            self._gate("startup")
            validate_ready_event(ready_event)
            # Caller validates channels_ready through supervisor pipe; preserve event as evidence.
            self._record({"kind": "observer_gate", "event": ready_event, "head_health_asserted": False,
                          "mono_ns": self.mono_ns(), "wall_ns": self.wall_ns()})
            _, version_call = self._rpc("web3_clientVersion", [])
            chain_raw, _ = self._rpc("eth_chainId", [])
            chain_id = parse_quantity(chain_raw, "eth_chainId")
            if chain_id != EXPECTED_CHAIN_ID:
                raise ProbeStop("CHAIN_ID_MISMATCH", str(chain_id))
            old_head, new_head = self._head_progress()
            self._record({"kind": "head_health", "progress": True, "method": "latest height increased between polls",
                          "from_number": parse_quantity(old_head["number"], "head.number"), "from_hash": old_head["hash"],
                          "to_number": parse_quantity(new_head["number"], "head.number"), "to_hash": new_head["hash"],
                          "height_delta": parse_quantity(new_head["number"], "head.number") - parse_quantity(old_head["number"], "head.number"),
                          "parent_linked": str(new_head.get("parentHash", "")).lower() == str(old_head.get("hash", "")).lower(),
                          "head_health_asserted": False, "head_progress_observed": True,
                          "timestamp_precision_used": False})
            latest = new_head
            candidates = 0
            previous = old_head
            while candidates < self.config.max_blocks and self.mono() < self.deadline:
                number = parse_quantity(latest["number"], "head.number")
                rec = self._sample(latest["hash"], latest["parentHash"])
                rec["chain_id"] = chain_id
                rec["client_version"] = version_call.get("raw_result")
                previous_number = parse_quantity(previous["number"], "head.number")
                latest_number = parse_quantity(latest["number"], "head.number")
                rec["latest_progress_anchor"] = {"from": previous["hash"], "to": latest["hash"],
                                                  "height_delta": latest_number - previous_number,
                                                  "parent_linked": str(latest.get("parentHash", "")).lower() == str(previous.get("hash", "")).lower()}
                self._record(rec)
                candidates += 1
                if candidates >= self.config.max_blocks:
                    break
                previous = latest
                # Accept any forward head movement; each candidate is independently parent-checked in _sample.
                next_head = None
                stop_at = min(self.deadline, self.mono() + HEAD_PROGRESS_TIMEOUT_S)
                while self.mono() < stop_at:
                    self.sleep(min(HEAD_POLL_INTERVAL_S, max(0.0, stop_at - self.mono())))
                    poll, _ = self._rpc("eth_getBlockByNumber", ["latest", False])
                    validate_block(poll, require_transactions=False)
                    poll_number = parse_quantity(poll["number"], "head.number")
                    previous_number = parse_quantity(previous["number"], "head.number")
                    if poll_number > previous_number:
                        next_head = poll; break
                    if poll_number < previous_number or (poll_number == previous_number and str(poll.get("hash", "")).lower() != str(previous.get("hash", "")).lower()):
                        raise ProbeStop("HEAD_REGRESSION")
                if next_head is None:
                    break
                latest = next_head
            if candidates == 0:
                raise ProbeStop("NO_CANDIDATE_BLOCK")
            self._record({"kind": "run_summary", "schema": "feed_arbos_successor_probe/1", "candidate_count": candidates,
                          "max_blocks": self.config.max_blocks, "head_health_asserted": False,
                          "head_progress_observed": True,
                          "net_early_asserted": False, "trace_methods": ["debug_traceTransaction/prestateTracer diffMode true timeout=1s", "debug_traceTransaction/prestateTracer diffMode false timeout=1s"],
                          "websocket_or_feed_connection_opened": False, "mono_ns": self.mono_ns(), "wall_ns": self.wall_ns()})
        except ProbeStop as exc:
            self._record({"kind": "probe_stop", "reason": exc.reason, "detail": exc.detail, "retry_count": 0,
                          "head_health_asserted": False, "net_early_asserted": False, "mono_ns": self.mono_ns(), "wall_ns": self.wall_ns()})
        return self.records


def make_transport(url: str) -> "SuccessorHttpJsonRpc":
    # A distinct allowlist adds only eth_getProof; no write/debug variants are accepted.
    return SuccessorHttpJsonRpc(url)


class SuccessorHttpJsonRpc:
    ALLOWLIST = frozenset({"web3_clientVersion", "eth_chainId", "eth_getBlockByNumber",
                           "eth_getBlockByHash", "eth_getTransactionReceipt",
                           "debug_traceTransaction", "eth_getProof"})

    def __init__(self, url: str, max_bytes: int = MAX_RPC_RESPONSE_BYTES):
        parts = urllib.parse.urlsplit(url)
        if (parts.scheme != "http" or parts.hostname != "127.0.0.1"
                or parts.port != 8547 or parts.path not in {"", "/"} or parts.username or parts.password):
            raise ValueError("RPC URL must be unauthenticated loopback HTTP on port 8547")
        self.url, self.max_bytes, self.next_id = url, max_bytes, 1

    def call(self, method: str, params: list[Any], timeout_s: float) -> Any:
        if method not in self.ALLOWLIST:
            raise ProbeStop("RPC_METHOD_BLOCKED", method)
        request_id = self.next_id
        self.next_id += 1
        body = json.dumps({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params},
                          separators=(",", ":")).encode()
        req = urllib.request.Request(self.url, data=body, headers={"Content-Type": "application/json"}, method="POST")
        try:
            with absolute_deadline(timeout_s):
                with urllib.request.urlopen(req, timeout=timeout_s) as response:
                    raw = response.read(self.max_bytes + 1)
        except _AbsoluteDeadlineExceeded as exc:
            raise ProbeStop("RPC_ABSOLUTE_DEADLINE", method) from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise ProbeStop("RPC_TRANSPORT_ERROR", f"{method}: {type(exc).__name__}") from exc
        if len(raw) > self.max_bytes:
            raise ProbeStop("RPC_RESPONSE_LIMIT", method)
        try:
            payload = json.loads(raw)
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ProbeStop("RPC_JSON_INVALID", method) from exc
        if not isinstance(payload, dict) or payload.get("id") != request_id:
            raise ProbeStop("RPC_ID_MISMATCH", method)
        if payload.get("error") is not None:
            raise ProbeStop("RPC_ERROR", f"{method}: {payload['error']}")
        if "result" not in payload:
            raise ProbeStop("RPC_RESULT_MISSING", method)
        return payload["result"]


def set_nice_19() -> None:
    if not hasattr(os, "setpriority") or not hasattr(os, "getpriority"):
        raise ProbeStop("NICE_CONTROL_UNAVAILABLE")
    os.setpriority(os.PRIO_PROCESS, 0, max(19, os.getpriority(os.PRIO_PROCESS, 0)))
    if os.getpriority(os.PRIO_PROCESS, 0) < 19:
        raise ProbeStop("NICE_NOT_19")


def validate_ready_event(event: Any) -> int:
    if not isinstance(event, dict):
        raise ProbeStop("OBSERVER_CHANNELS_NOT_READY_OR_HOST_UNKNOWN")
    collector = event.get("collector")
    start = event.get("collector_start")
    host = start.get("feed_host") if isinstance(start, dict) else None
    if (event.get("schema") != "feed_shadow_live.event.v1" or event.get("kind") != "observed"
            or event.get("clock_domain") != "host_monotonic" or not isinstance(event.get("received_mono_ns"), int)
            or not isinstance(collector, dict) or collector.get("kind") != "channels_ready"
            or not isinstance(collector.get("mono_ns"), int) or host != EXPECTED_FEED_HOST):
        raise ProbeStop("OBSERVER_CHANNELS_NOT_READY_OR_HOST_UNKNOWN")
    health = event.get("observer_health")
    channels = health.get("channels") if isinstance(health, dict) else None
    if (not isinstance(health, dict) or health.get("status") != "active" or not isinstance(channels, list)
            or not {"feed", "8548logs"}.issubset(set(channels))):
        raise ProbeStop("OBSERVER_HEALTH_NOT_ACTIVE")
    seq = health.get("sequence")
    if isinstance(seq, bool) or not isinstance(seq, int) or seq < 0:
        raise ProbeStop("OBSERVER_HEALTH_SEQUENCE_INVALID")
    return seq


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rpc-url", default="http://127.0.0.1:8547")
    parser.add_argument("--runtime-s", type=float, default=MAX_RUNTIME_S)
    parser.add_argument("--max-blocks", type=int, default=MAX_BLOCKS)
    parser.add_argument("--p4-window-path", default=P4_WINDOW_PATH)
    parser.add_argument("--observer-control-fd", type=int)
    args = parser.parse_args(argv)
    if args.p4_window_path != P4_WINDOW_PATH or args.observer_control_fd is None:
        print(canonical_json({"kind": "probe_stop", "reason": "FIXED_GUARD_OR_SUPERVISOR_CONTROL_REQUIRED", "retry_count": 0}), flush=True)
        return 2
    try:
        set_nice_19()
        control = ObserverControl(args.observer_control_fd)
        config = SuccessorConfig(rpc_url=args.rpc_url, max_blocks=args.max_blocks, runtime_s=args.runtime_s)
        deadline = time.monotonic() + min(MAX_RUNTIME_S, args.runtime_s)
        event = control.wait_ready(deadline)
        control.check()
        probe = SuccessorProbe(make_transport(args.rpc_url), config, observer_check=control.check,
                               emit=lambda row: print(canonical_json(row), flush=True))
        probe.deadline = deadline
        records = probe.run(event)
        return 0 if not records or records[-1].get("kind") != "probe_stop" else 1
    except (ProbeStop, ValueError) as exc:
        reason = exc.reason if isinstance(exc, ProbeStop) else "CONFIG_INVALID"
        print(canonical_json({"kind": "probe_stop", "reason": reason, "detail": str(exc), "retry_count": 0,
                              "head_health_asserted": False, "net_early_asserted": False}), flush=True)
        return 1

if __name__ == "__main__":
    raise SystemExit(main())
