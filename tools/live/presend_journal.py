#!/usr/bin/env python3
"""tools/live/presend_journal.py -- Append-only pre-send intent journal for sub-8ms live path.

In `--presend-durability journal` mode:
- Before _send_raw: exactly ONE fsync is performed by appending an intent record
  to presend_intent.jsonl (mode 0600 under state_dir).
- Order registration in ledger, Governor state persistence, and submitter state
  persistence are deferred until immediately after _send_raw returns in the same thread.
- On startup / crash recovery: any uncompleted intent is replayed to reconstruct
  the Governor reservation, Submitter in_flight / spent_upper, and Ledger reservation
  idempotently before the standard in-flight reconciliation settles or halts.
- A completion record is appended and synced after post-send persistence or recovery.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set

JOURNAL_FILENAME = "presend_intent.jsonl"


class PresendJournalCorrupt(RuntimeError):
    """Raised when presend_intent.jsonl contains unrecoverable corrupt records."""
    pass


class PresendJournal:
    """Manages the append-only pre-send intent journal."""

    def __init__(self, state_dir: Path | str, clock: Optional[Callable[[], float]] = None) -> None:
        self.state_dir = Path(state_dir)
        self.path = self.state_dir / JOURNAL_FILENAME
        self._clock = clock or time.time

    def _ensure_file_exists(self) -> None:
        if not self.path.exists():
            self.state_dir.mkdir(parents=True, exist_ok=True)
            # Create file with 0600 permissions
            fd = os.open(str(self.path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            os.close(fd)
            # Directory fsync to persist file entry
            try:
                dfd = os.open(str(self.state_dir), os.O_RDONLY)
                try:
                    os.fsync(dfd)
                finally:
                    os.close(dfd)
            except OSError:
                pass
        else:
            try:
                mode = os.stat(self.path).st_mode & 0o777
                if mode != 0o600:
                    import logging
                    logging.getLogger("presend_journal").warning(
                        "presend journal %s permissions 0%o != 0600; correcting to 0600", self.path, mode
                    )
                    os.chmod(self.path, 0o600)
            except OSError:
                pass

    def initialize(self) -> None:
        """Eagerly create the journal file with 0600 mode and fsync its parent directory at startup."""
        self._ensure_file_exists()
        self._clean_torn_tail()

    def _clean_torn_tail(self) -> None:
        """If the file ends with a partial line (no trailing newline), truncate that torn tail."""
        if not self.path.exists():
            return
        try:
            size = self.path.stat().st_size
            if size == 0:
                return
            with open(self.path, "rb") as f:
                content = f.read()
            if not content.endswith(b"\n"):
                last_nl = content.rfind(b"\n")
                good_size = last_nl + 1 if last_nl >= 0 else 0
                import logging
                logging.getLogger("presend_journal").warning(
                    "presend journal %s: truncating torn trailing line of %d bytes to %d bytes",
                    self.path, size - good_size, good_size,
                )
                with open(self.path, "r+b") as f:
                    f.truncate(good_size)
                    f.flush()
                    os.fsync(f.fileno())
        except OSError:
            pass

    def _append_record(self, record: Dict[str, Any], fsync: bool = True) -> Dict[str, Any]:
        self._ensure_file_exists()
        self._clean_torn_tail()
        line = json.dumps(record, separators=(",", ":"), default=str) + "\n"
        fd = os.open(str(self.path), os.O_WRONLY | os.O_APPEND)
        try:
            with open(fd, "a", encoding="utf-8", closefd=False) as f:
                f.write(line)
                f.flush()
                if fsync:
                    os.fsync(fd)
        finally:
            os.close(fd)
        return record

    def record_intent(
        self,
        order_id: str,
        nonce: int,
        tx_hash: str,
        raw_tx_keccak: str,
        worst_wei: int,
        governor_reservation: Dict[str, Any],
        plan_summary: Dict[str, Any],
        fsync: bool = True,
    ) -> Dict[str, Any]:
        """Write an intent record and fsync before sending raw transaction."""
        record = {
            "order_id": str(order_id),
            "event": "intent",
            "nonce": int(nonce),
            "tx_hash": str(tx_hash),
            "raw_tx_keccak": str(raw_tx_keccak),
            "worst_wei": int(worst_wei),
            "governor_reservation": dict(governor_reservation),
            "plan_summary": dict(plan_summary),
            "ts": self._clock(),
        }
        return self._append_record(record, fsync=fsync)

    def record_completed(self, order_id: str, tx_hash: Optional[str] = None, fsync: bool = True) -> Dict[str, Any]:
        """Write a completion record indicating that post-send persistence or recovery is done."""
        record = {
            "order_id": str(order_id),
            "event": "completed",
            "tx_hash": str(tx_hash) if tx_hash else None,
            "ts": self._clock(),
        }
        return self._append_record(record, fsync=fsync)

    def record_aborted(self, order_id: str, reason: str = "aborted", fsync: bool = True) -> Dict[str, Any]:
        """Write an aborted record indicating that the intent was safely cancelled and nothing was sent."""
        record = {
            "order_id": str(order_id),
            "event": "aborted",
            "reason": str(reason),
            "ts": self._clock(),
        }
        return self._append_record(record, fsync=fsync)

    def load_uncompleted_intents(self) -> List[Dict[str, Any]]:
        """Return list of intent records that have not been marked completed or aborted."""
        if not self.path.exists():
            return []
        self._clean_torn_tail()
        intents: Dict[str, Dict[str, Any]] = {}
        completed: Set[str] = set()
        with open(self.path, "r", encoding="utf-8") as f:
            for lineno, line in enumerate(f, 1):
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                    if not isinstance(rec, dict):
                        raise ValueError("line is not a JSON object")
                except Exception as exc:
                    # Mid-file corrupted line: fail-closed, extract order_id if possible
                    import re
                    m = re.search(r'["\']?order_id["\']?\s*:\s*["\']([^"\']+)["\']', line)
                    oid = m.group(1) if m else f"corrupt_line_{lineno}"
                    intents[oid] = {
                        "order_id": oid,
                        "event": "intent",
                        "corrupt": True,
                        "error": str(exc),
                        "line": lineno,
                        "nonce": 0,
                        "worst_wei": 0,
                        "tx_hash": "",
                    }
                    continue
                ev = rec.get("event")
                oid = rec.get("order_id")
                if not oid or ev not in ("intent", "completed", "aborted"):
                    intents[f"corrupt_line_{lineno}"] = {
                        "order_id": oid or f"corrupt_line_{lineno}",
                        "event": "intent",
                        "corrupt": True,
                        "error": "missing event or order_id",
                        "line": lineno,
                        "nonce": 0,
                        "worst_wei": 0,
                        "tx_hash": "",
                    }
                    continue
                if ev == "intent":
                    intents[oid] = rec
                elif ev == "completed":
                    completed.add(oid)
                elif ev == "aborted":
                    completed.add(oid)
        return [rec for oid, rec in intents.items() if oid not in completed]

    def recover(
        self,
        governor: Any,
        submitter: Any,
        ledger: Any,
    ) -> List[str]:
        """Reconstruct state for any pending intent records before reconciliation."""
        uncompleted = self.load_uncompleted_intents()
        for rec in uncompleted:
            if rec.get("corrupt"):
                raise PresendJournalCorrupt(
                    f"presend journal {self.path} corrupt: unrecoverable corrupted record for order {rec.get('order_id')}. "
                    "Operator action required (see RUNBOOK 'presend journal corrupt')."
                )
        recovered_ids: List[str] = []
        for rec in uncompleted:
            oid = str(rec["order_id"])
            txh = str(rec["tx_hash"])
            nonce = int(rec["nonce"])
            worst_wei = int(rec["worst_wei"])
            gov_res = dict(rec.get("governor_reservation") or {})
            plan_sum = dict(rec.get("plan_summary") or {})
            raw_keccak = str(rec.get("raw_tx_keccak") or "")

            # 1. Governor reservation reconstruction (idempotent)
            if governor is not None:
                pending = governor.state.pending_orders
                if oid not in pending:
                    gas_est = int(gov_res.get("gas_wei_estimate", worst_wei))
                    target_blk = gov_res.get("target_block")
                    worst_loss = gov_res.get("worst_loss_usd")
                    governor.reserve(
                        oid,
                        gas_est,
                        target_block=target_blk,
                        worst_loss_usd=worst_loss,
                        persist=True,
                    )

            # 2. Submitter in-flight / spend upper reconstruction (idempotent)
            if submitter is not None:
                calldata_hash = plan_sum.get("calldata_hash") or raw_keccak
                if oid not in submitter.seen_order_ids:
                    submitter.spent_upper += worst_wei
                    submitter.n_sent += 1
                    submitter.seen_order_ids.append(oid)
                    if calldata_hash and calldata_hash not in submitter.seen_calldata_hashes:
                        submitter.seen_calldata_hashes.append(calldata_hash)
                    submitter.in_flight = {
                        "order_id": oid,
                        "tx_hash": txh,
                        "nonce": nonce,
                        "worst_wei": worst_wei,
                        "calldata_hash": calldata_hash,
                    }
                    submitter.halted = "in_flight_unresolved_at_start"
                elif submitter.in_flight is None:
                    # Seen but not in flight: check ledger / receipt status before touching
                    pass

            # 3. Ledger registration reconstruction (idempotent)
            if ledger is not None:
                entry = ledger.get(oid)
                gas_est = int(gov_res.get("gas_wei_estimate", worst_wei))
                worst_loss = float(gov_res.get("worst_loss_usd") or 0.0)
                target_blk = gov_res.get("target_block")
                if entry is None:
                    ledger.register_order(
                        oid,
                        gas_wei_estimate=gas_est,
                        worst_loss_usd=worst_loss,
                        target_block=target_blk,
                        persist=True,
                    )
                    ledger.bind_tx(oid, txh, nonce)
                elif entry.get("state") == "reserved":
                    ledger.bind_tx(oid, txh, nonce)

            recovered_ids.append(oid)

        return recovered_ids


def main() -> int:
    import argparse
    import sys

    ap = argparse.ArgumentParser(description="Presend Journal offline inspection and cleanup tool")
    ap.add_argument("--state-dir", default="state", help="Directory containing presend_intent.jsonl")
    ap.add_argument("--inspect", action="store_true", help="Inspect uncompleted intents in the journal")
    ap.add_argument("--mark-aborted", metavar="ORDER_ID", help="Mark an uncompleted intent as aborted")
    ap.add_argument(
        "--confirm-nonce-unused",
        action="store_true",
        help="Manual confirmation that the order nonce was NOT used on-chain",
    )
    args = ap.parse_args()

    pj = PresendJournal(args.state_dir)
    if args.inspect:
        uncompleted = pj.load_uncompleted_intents()
        if not uncompleted:
            print("Presend journal is clean: 0 uncompleted intents.")
            return 0
        print(f"Found {len(uncompleted)} uncompleted intent(s):")
        for rec in uncompleted:
            corrupt = rec.get("corrupt", False)
            oid = rec.get("order_id")
            nonce = rec.get("nonce")
            txh = rec.get("tx_hash")
            worst = rec.get("worst_wei")
            print(f"  order_id={oid} nonce={nonce} tx_hash={txh} worst_wei={worst} corrupt={corrupt}")
        return 0

    if args.mark_aborted:
        oid = args.mark_aborted
        if not args.confirm_nonce_unused:
            sys.stderr.write(
                "ERROR: Refusing to mark aborted without manual confirmation.\n"
                "You MUST verify on-chain that this order's nonce was never mined.\n"
                "Pass --confirm-nonce-unused to proceed.\n"
            )
            return 2
        uncompleted = {r["order_id"]: r for r in pj.load_uncompleted_intents()}
        if oid not in uncompleted:
            sys.stderr.write(f"Order {oid} is not in uncompleted intents.\n")
            return 1
        pj.record_aborted(oid, reason="manual_offline_mark_aborted", fsync=True)
        print(f"Order {oid} successfully marked aborted.")
        return 0

    ap.print_help()
    return 1


if __name__ == "__main__":
    import sys
    sys.exit(main())
