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

    def _append_record(self, record: Dict[str, Any], fsync: bool = True) -> Dict[str, Any]:
        self._ensure_file_exists()
        line = json.dumps(record, separators=(",", ":"), sort_keys=True, default=str) + "\n"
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
            "event": "intent",
            "order_id": str(order_id),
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
            "event": "completed",
            "order_id": str(order_id),
            "tx_hash": str(tx_hash) if tx_hash else None,
            "ts": self._clock(),
        }
        return self._append_record(record, fsync=fsync)

    def load_uncompleted_intents(self) -> List[Dict[str, Any]]:
        """Return list of intent records that have not been marked completed."""
        if not self.path.exists():
            return []
        intents: Dict[str, Dict[str, Any]] = {}
        completed: Set[str] = set()
        with open(self.path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except Exception:
                    continue
                ev = rec.get("event")
                oid = rec.get("order_id")
                if not oid:
                    continue
                if ev == "intent":
                    intents[oid] = rec
                elif ev == "completed":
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
                        persist=False,
                        force_no_persist=True,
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
