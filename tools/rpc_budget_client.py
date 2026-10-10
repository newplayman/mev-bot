#!/usr/bin/env python3
"""
tools/rpc_budget_client.py

Budgeted, rate-limited, atomized, and audited RPC client for G-022.
Enforces:
- Hard CU limit: 2,500,000 CU (or configured max_budget_cu <= 2,500,000)
- Shared inter-process rate limit: <= 8.0 rps (single requests and batch sub-calls count)
- Fixed CU costs: eth_call = 26, eth_getStorageAt = 20, eth_getLogs = 75
- Pre-deducts CU to persistent journal BEFORE sending request (failures/retries count)
- Lock wraps read tally + cap check + shared pacing + append atomically
- Corrupted journal lines cause fail-closed (CorruptedJournalError)
- 429 halts persistently across instances and restarts via journal marker & halt file
- Raw response bodies saved without URL or sensitive headers
- NEVER prints/logs endpoint URL or sensitive headers; masks errors to category/HTTP status.
"""
from __future__ import annotations

import contextlib
import fcntl
import hashlib
import json
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union

CU_TABLE = {
    "eth_call": 26,
    "eth_getStorageAt": 20,
    "eth_getLogs": 75,
}

MAX_BUDGET_CU = 2_500_000
MAX_RPS = 8.0
MIN_INTERVAL_SEC = 1.0 / MAX_RPS  # 0.125s


class BudgetExceededError(Exception):
    pass


class RateLimit429Error(Exception):
    pass


class CorruptedJournalError(Exception):
    pass


class SanitizedRPCError(Exception):
    def __init__(self, category: str, status_code: Optional[int] = None):
        super().__init__(f"RPC_ERROR: {category} (HTTP {status_code})")
        self.category = category
        self.status_code = status_code


class RPCBudgetClient:
    def __init__(
        self,
        journal_path: Union[str, Path],
        raw_storage_dir: Union[str, Path],
        max_budget_cu: int = MAX_BUDGET_CU,
        max_rps: float = MAX_RPS,
    ):
        self.journal_path = Path(journal_path)
        self.raw_storage_dir = Path(raw_storage_dir)
        # Never allow higher maxcap than hard cap 2,500,000
        self.max_budget_cu = min(max_budget_cu, MAX_BUDGET_CU)
        if max_rps <= 0:
            raise ValueError("max_rps must be positive")
        self.max_rps = min(max_rps, MAX_RPS)
        self.min_interval = 1.0 / self.max_rps

        self.journal_path.parent.mkdir(parents=True, exist_ok=True)
        self.raw_storage_dir.mkdir(parents=True, exist_ok=True)

        self.lock_file_path = self.journal_path.parent / (self.journal_path.name + ".flock")
        self.pacing_file_path = self.journal_path.parent / (self.journal_path.name + ".pacing")
        self.halt_file_path = self.journal_path.parent / (self.journal_path.name + ".halt_429")
        self.mapping_path = self.journal_path.parent / "rpc_request_response_map.jsonl"

        self._endpoint_env_var = "STATE_RPC_URL"
        self._url: Optional[str] = os.environ.get(self._endpoint_env_var)

        # Sync initial tally under atomic lock
        self.total_cu_consumed, self.method_counts = self._sync_ledger_under_lock()

    @contextlib.contextmanager
    def _file_lock(self):
        lock_fd = os.open(str(self.lock_file_path), os.O_CREAT | os.O_RDWR, 0o666)
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(lock_fd, fcntl.LOCK_UN)
        finally:
            os.close(lock_fd)

    def _sync_ledger_under_lock(self) -> Tuple[int, Dict[str, int]]:
        with self._file_lock():
            return self._scan_journal_unlocked()

    def _scan_journal_unlocked(self) -> Tuple[int, Dict[str, int]]:
        """
        Scans journal under lock.
        Validates integrity: fails closed on corrupted unparseable lines.
        Checks for persisted 429 halt marker.
        """
        if self.halt_file_path.exists():
            raise RateLimit429Error("Persisted 429 halt marker active! Client cannot proceed.")

        if not self.journal_path.exists():
            return 0, {}

        total_cu = 0
        counts: Dict[str, int] = {}
        with open(self.journal_path, "r", encoding="utf-8") as f:
            for line_no, line in enumerate(f, 1):
                clean = line.strip()
                if not clean:
                    continue
                try:
                    entry = json.loads(clean)
                except Exception as e:
                    raise CorruptedJournalError(
                        f"Unrecoverable corrupted journal line #{line_no}: {clean[:60]} ({type(e).__name__})"
                    )

                if not isinstance(entry, dict):
                    raise CorruptedJournalError(f"Journal line #{line_no} is not a valid JSON object")

                if entry.get("halt") == "429" or entry.get("type") == "HALT_429":
                    raise RateLimit429Error(f"Journal contains persisted 429 halt at line #{line_no}!")

                if not isinstance(entry.get("cu_cost"), int) or entry.get("cu_cost", 0) < 0:
                    raise CorruptedJournalError(f"Journal line #{line_no} has invalid CU cost")
                cu = entry.get("cu_cost", 0)
                if entry.get("type") != "HALT_429" and entry.get("method") in CU_TABLE and cu != CU_TABLE[entry["method"]]:
                    raise CorruptedJournalError(f"Journal line #{line_no} has mismatched CU cost")
                if entry.get("type") != "HALT_429" and entry.get("method") not in CU_TABLE:
                    raise CorruptedJournalError(f"Journal line #{line_no} has unknown method")
                total_cu += cu
                m = entry.get("method", "unknown")
                counts[m] = counts.get(m, 0) + 1

        return total_cu, counts

    def _pre_deduct_and_pace_cu(self, method: str, cu_cost: int, req_digest: str) -> None:
        """
        Atomically wraps:
        1. Acquire flock
        2. Scan journal for 429 halt & corruption
        3. Accumulate total CU & check cap
        4. Cross-process pacing (<= max_rps)
        5. Persist deduction entry to journal with fsync
        6. Release lock
        """
        with self._file_lock():
            total_cu, counts = self._scan_journal_unlocked()
            if total_cu + cu_cost > self.max_budget_cu:
                raise BudgetExceededError(
                    f"Budget exceeded: current={total_cu}, cost={cu_cost}, cap={self.max_budget_cu}"
                )

            # Cross-process pacing: read & update shared pacing file
            if self.min_interval > 0:
                last_call_time = 0.0
                if self.pacing_file_path.exists():
                    try:
                        content = self.pacing_file_path.read_text(encoding="utf-8").strip()
                        if content:
                            last_call_time = float(content)
                    except Exception as e:
                        raise CorruptedJournalError("Shared pacing state is unreadable") from e

                now = time.monotonic()
                elapsed = now - last_call_time
                if elapsed < self.min_interval:
                    sleep_dur = self.min_interval - elapsed
                    time.sleep(sleep_dur)
                    now = time.monotonic()

                try:
                    with open(self.pacing_file_path, "w", encoding="utf-8") as pacing_file:
                        pacing_file.write(f"{now:.9f}\n")
                        pacing_file.flush()
                        os.fsync(pacing_file.fileno())
                except Exception as e:
                    raise CorruptedJournalError("Shared pacing state cannot be persisted") from e

            # Write journal entry
            entry = {
                "ts": datetime.now(timezone.utc).isoformat(),
                "method": method,
                "cu_cost": cu_cost,
                "req_digest": req_digest,
                "pre_deducted": True,
            }
            line = json.dumps(entry) + "\n"
            with open(self.journal_path, "a", encoding="utf-8") as f:
                f.write(line)
                f.flush()
                os.fsync(f.fileno())

            self.total_cu_consumed = total_cu + cu_cost
            counts[method] = counts.get(method, 0) + 1
            self.method_counts = counts

    def _record_persisted_429(self, method: str, req_digest: str) -> None:
        """Records persistent 429 halt entry in journal and creates halt file under lock."""
        with self._file_lock():
            entry = {
                "ts": datetime.now(timezone.utc).isoformat(),
                "type": "HALT_429",
                "halt": "429",
                "method": method,
                "cu_cost": 0,
                "req_digest": req_digest,
                "pre_deducted": False,
            }
            line = json.dumps(entry) + "\n"
            with open(self.journal_path, "a", encoding="utf-8") as f:
                f.write(line)
                f.flush()
                os.fsync(f.fileno())

            try:
                self.halt_file_path.write_text(f"HALT_429 at {datetime.now(timezone.utc).isoformat()}\n", encoding="utf-8")
            except Exception:
                pass

    def _record_mapping(self, method: str, params: List[Any], req_digest: str, response_sha: Optional[str], outcome: str) -> None:
        row = {"method": method, "params": params, "request_sha256": req_digest, "response_sha256": response_sha, "outcome": outcome}
        with open(self.mapping_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(row, separators=(",", ":")) + "\n")
            f.flush()
            os.fsync(f.fileno())

    def execute_rpc(
        self,
        method: str,
        params: List[Any],
        req_id: int = 1,
    ) -> Tuple[Any, str]:
        """
        Executes a single RPC call with pre-deduction, rate limiting, and raw response persistence.
        Returns: (result_or_error_dict, response_body_sha256)
        """
        if method not in CU_TABLE:
            raise ValueError(f"Method {method} not in fixed CU table and is disabled!")

        if not self._url:
            raise ValueError(f"Environment variable {self._endpoint_env_var} is not set!")

        cu_cost = CU_TABLE[method]
        body = json.dumps({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params}).encode("utf-8")
        req_digest = hashlib.sha256(body).hexdigest()

        # Check budget & Pre-deduct atomically BEFORE sending (inter-process locked + paced)
        self._pre_deduct_and_pace_cu(method, cu_cost, req_digest)

        req = urllib.request.Request(
            self._url,
            data=body,
            headers={"Content-Type": "application/json", "Accept": "application/json"},
        )

        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                resp_bytes = resp.read()
        except urllib.error.HTTPError as e:
            if e.code == 429:
                self._record_persisted_429(method, req_digest)
                self._record_mapping(method, params, req_digest, None, "HALT_429")
                raise RateLimit429Error("HTTP 429 received! Halting collection permanently.")
            self._record_mapping(method, params, req_digest, None, f"HTTP_{e.code}")
            raise SanitizedRPCError("HTTPError", e.code)
        except urllib.error.URLError:
            self._record_mapping(method, params, req_digest, None, "URL_ERROR")
            raise SanitizedRPCError("URLError", None)
        except Exception:
            self._record_mapping(method, params, req_digest, None, "NETWORK_EXCEPTION")
            raise SanitizedRPCError("NetworkException", None)

        resp_sha = hashlib.sha256(resp_bytes).hexdigest()

        # Save raw response without URL or sensitive headers
        raw_file = self.raw_storage_dir / f"{resp_sha}.json"
        if not raw_file.exists():
            with open(raw_file, "wb") as f:
                f.write(resp_bytes)
                f.flush()
                os.fsync(f.fileno())
        self._record_mapping(method, params, req_digest, resp_sha, "RESPONSE")

        try:
            resp_doc = json.loads(resp_bytes.decode("utf-8"))
        except Exception:
            raise SanitizedRPCError("InvalidJSONResponse", None)
        return resp_doc, resp_sha

    def execute_batch_get_storage_at(
        self,
        calls: List[Tuple[str, str, str]],  # (address, slot_hex, block_hex)
    ) -> List[Tuple[Any, str]]:
        """
        Executes batch or sequential eth_getStorageAt calls while strictly obeying rate limit & CU.
        Sub-calls in batch each count towards CU and rate limit.
        """
        results = []
        for addr, slot, blk in calls:
            res, sha = self.execute_rpc("eth_getStorageAt", [addr, slot, blk])
            results.append((res, sha))
        return results


if __name__ == "__main__":
    print("RPCBudgetClient loaded successfully.")
