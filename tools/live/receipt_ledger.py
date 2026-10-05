#!/usr/bin/env python3
"""
tools/live/receipt_ledger.py -- R20-LIVE (A7): receipt -> Governor adapter + durable order ledger.

Two jobs, one file (they share one crash-consistency story):

1. A crash-safe map  order_id <-> tx_hash <-> nonce <-> reservation  (JSONL append-only event log, fsync'd
   per event, plus an atomic snapshot). The Governor persists only its own counters; without this map a
   restarted process cannot tell which in-flight reservation belongs to which transaction, so it can never
   chase the receipt.

2. The receipt adapter: turns a transaction receipt into `Governor.record_outcome(...)`:
     gas      = gasUsed x effectiveGasPrice, taken AS REPORTED. On Arbitrum Nitro the L1 data cost is already
                inside gasUsed (the receipt's gasUsedForL1 is a SUBSET of it), so it is NOT added again; the
                field is kept under settlement["l1"] (with a reserved `l1_fee_wei`) for audit only.
     status   = 1 -> "success", 0 -> "revert"
     gross    = realizedProfit from the ArbExecuted event, priced into USD by the caller-supplied token table
                (0 when the receipt carries no such event, e.g. the self-transfer probe)
     pnl_usd  = gross_usd - gas_usd

Settlement is FINAL. A receipt for an order that is already settled (or that the Governor has already
settled/expired on its own) never touches the Governor again and never rewrites the stored outcome: it is
recorded as a `late_receipt` alert only. (Calling record_outcome for an unknown reservation would charge the
gas a second time.)

Crash recovery. Every state change is appended to the JSONL log (fsync) BEFORE the in-memory state changes,
and the same `_apply` function is used live and on replay, so a recovered ledger is byte-for-byte what the
live one would have been. A torn final line (kill -9 mid-write) is truncated; corruption anywhere else raises
LedgerCorrupt (fail-closed: the runner must stop). The snapshot is only an accelerator and is rebuilt from the
log if missing/corrupt.

Nothing in this module signs, sends, or reads a key.
"""
from __future__ import annotations

import json
import logging
import os
import re
import sys
import threading
import time
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from Crypto.Hash import keccak  # noqa: E402

from tools.live.governor import Governor, _atomic_write_json  # noqa: E402

log = logging.getLogger("tools.live.receipt_ledger")

LEDGER_VERSION = 1
LOG_NAME = "receipt_ledger.jsonl"
SNAPSHOT_NAME = "receipt_ledger_snapshot.json"
SNAPSHOT_EVERY_EVENTS = 25

ARB_EXECUTED_SIGNATURE = "ArbExecuted(address,address,uint8,uint256,uint256,uint256)"
_TX_HASH_RE = re.compile(r"^0x[0-9a-f]{64}$")

STATE_RESERVED = "reserved"
STATE_SUBMITTED = "submitted"
STATE_SETTLED = "settled"

OUTCOME_SETTLED = "SETTLED"
OUTCOME_LATE_IGNORED = "LATE_RECEIPT_IGNORED"
OUTCOME_UNKNOWN_TX = "UNKNOWN_TX"


class LedgerError(RuntimeError):
    """A caller broke a ledger invariant (duplicate order_id, nonce clash, bad hash, ...)."""


class LedgerCorrupt(RuntimeError):
    """The on-disk ledger is unreadable beyond the tolerated torn-tail repair. Fail-closed."""


class ReceiptError(ValueError):
    """A receipt is missing a field the accounting needs (gasUsed / effectiveGasPrice / status)."""


def _event_topic0() -> str:
    k = keccak.new(digest_bits=256)
    k.update(ARB_EXECUTED_SIGNATURE.encode("utf-8"))
    return "0x" + k.hexdigest()


ARB_EXECUTED_TOPIC0 = _event_topic0()

ARB_SKIPPED_SIGNATURE = "ArbSkipped(uint8,uint256)"


def _skipped_event_topic0() -> str:
    k = keccak.new(digest_bits=256)
    k.update(ARB_SKIPPED_SIGNATURE.encode("utf-8"))
    return "0x" + k.hexdigest()


ARB_SKIPPED_TOPIC0 = _skipped_event_topic0()


# ---------------------------------------------------------------------------
# Receipt normalisation
# ---------------------------------------------------------------------------
def _to_int(value: Any, what: str) -> int:
    if value is None:
        raise ReceiptError(f"receipt is missing {what}")
    if isinstance(value, bool):
        raise ReceiptError(f"receipt {what} is a bool: {value!r}")
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        try:
            return int(value, 16) if value.lower().startswith("0x") else int(value)
        except ValueError as exc:
            raise ReceiptError(f"receipt {what} not an integer: {value!r}") from exc
    raise ReceiptError(f"receipt {what} has unsupported type {type(value).__name__}")


@dataclass(frozen=True)
class NormalizedReceipt:
    tx_hash: str
    status: int
    gas_used: int
    effective_gas_price: int
    gas_used_for_l1: Optional[int] = None
    block_number: Optional[int] = None
    logs: Tuple[Mapping[str, Any], ...] = ()

    @property
    def gas_wei(self) -> int:
        return self.gas_used * self.effective_gas_price


def normalize_receipt(raw: Mapping[str, Any]) -> NormalizedReceipt:
    """Accepts a raw JSON-RPC receipt (transactionHash / status / gasUsed / effectiveGasPrice / gasUsedForL1 /
    logs, hex strings) OR the probe's normalised `final` record (tx_hash / receipt_status / gas_used /
    effective_gas_price / l1_fields). Missing accounting fields raise ReceiptError -- never guessed."""
    tx_hash = raw.get("transactionHash") or raw.get("tx_hash")
    if not isinstance(tx_hash, str):
        raise ReceiptError("receipt is missing its transaction hash")
    status_raw = raw["status"] if "status" in raw else raw.get("receipt_status")
    status = _to_int(status_raw, "status")
    if status not in (0, 1):
        raise ReceiptError(f"receipt status must be 0 or 1, got {status}")
    gas_used = _to_int(raw.get("gasUsed", raw.get("gas_used")), "gasUsed")
    egp = _to_int(raw.get("effectiveGasPrice", raw.get("effective_gas_price")), "effectiveGasPrice")
    if gas_used < 0 or egp < 0:
        raise ReceiptError("negative gasUsed / effectiveGasPrice")
    l1_raw = raw.get("gasUsedForL1")
    if l1_raw is None:
        l1_raw = (raw.get("l1_fields") or {}).get("gasUsedForL1")
    block = raw.get("blockNumber", raw.get("block_number"))
    return NormalizedReceipt(
        tx_hash=tx_hash.lower(),
        status=status,
        gas_used=gas_used,
        effective_gas_price=egp,
        gas_used_for_l1=_to_int(l1_raw, "gasUsedForL1") if l1_raw is not None else None,
        block_number=_to_int(block, "blockNumber") if block is not None else None,
        logs=tuple(raw.get("logs") or ()),
    )


def parse_arb_executed(
    logs: Tuple[Mapping[str, Any], ...], executor_address: Optional[str] = None
) -> List[Dict[str, Any]]:
    """Decodes every ArbExecuted(tokenQuote indexed, tokenBase indexed, direction, amountIn, minProfit,
    realizedProfit) log (optionally only those emitted by `executor_address`)."""
    out: List[Dict[str, Any]] = []
    for lg in logs:
        topics = [str(t).lower() for t in (lg.get("topics") or [])]
        if len(topics) != 3 or topics[0] != ARB_EXECUTED_TOPIC0:
            continue
        if executor_address is not None and str(lg.get("address", "")).lower() != executor_address.lower():
            continue
        data = bytes.fromhex(str(lg.get("data", "0x"))[2:])
        if len(data) != 4 * 32:
            raise ReceiptError(f"ArbExecuted data must be 128 bytes, got {len(data)}")
        words = [int.from_bytes(data[i * 32:(i + 1) * 32], "big") for i in range(4)]
        out.append({
            "tokenQuote": "0x" + topics[1][-40:],
            "tokenBase": "0x" + topics[2][-40:],
            "direction": words[0],
            "amountIn": words[1],
            "minProfit": words[2],
            "realizedProfit": words[3],
        })
    return out


UINT256_MAX = (1 << 256) - 1


def parse_arb_skipped(
    logs: Tuple[Mapping[str, Any], ...], executor_address: Optional[str] = None
) -> List[Dict[str, Any]]:
    """Decodes every ArbSkipped(uint8 guardIndex, uint256 observed) log (optionally only those emitted by `executor_address`)."""
    out: List[Dict[str, Any]] = []
    for lg in logs:
        topics = [str(t).lower() for t in (lg.get("topics") or [])]
        if len(topics) != 1 or topics[0] != ARB_SKIPPED_TOPIC0:
            continue
        if executor_address is not None and str(lg.get("address", "")).lower() != executor_address.lower():
            continue
        data_str = str(lg.get("data", "0x"))
        data = bytes.fromhex(data_str[2:] if data_str.startswith("0x") else data_str)
        if len(data) != 2 * 32:
            raise ReceiptError(f"ArbSkipped data must be 64 bytes, got {len(data)}")
        guard_index = int.from_bytes(data[0:32], "big")
        observed = int.from_bytes(data[32:64], "big")
        read_failed = (observed == UINT256_MAX)
        out.append({
            "guardIndex": guard_index,
            "observed": observed,
            "observed_read_failed": read_failed,
        })
    return out


# ---------------------------------------------------------------------------
# The ledger
# ---------------------------------------------------------------------------
@dataclass
class SettleResult:
    outcome: str
    order_id: Optional[str] = None
    result: Optional[str] = None  # governor result string when SETTLED
    gas_wei: int = 0
    gross_usd: float = 0.0
    gas_usd: float = 0.0
    pnl_usd: float = 0.0
    alert: Optional[str] = None
    observed_read_failed: bool = False


@dataclass
class _Entry:
    order_id: str
    state: str
    reservation: Dict[str, Any]
    tx_hash: Optional[str] = None
    tx_hashes: List[str] = field(default_factory=list)
    nonce: Optional[int] = None
    settlement: Optional[Dict[str, Any]] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "order_id": self.order_id, "state": self.state, "reservation": dict(self.reservation),
            "tx_hash": self.tx_hash, "tx_hashes": list(self.tx_hashes), "nonce": self.nonce,
            "settlement": dict(self.settlement) if self.settlement is not None else None,
        }

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> "_Entry":
        return cls(
            order_id=str(d["order_id"]), state=str(d["state"]), reservation=dict(d["reservation"]),
            tx_hash=d.get("tx_hash"), tx_hashes=list(d.get("tx_hashes") or []),
            nonce=(int(d["nonce"]) if d.get("nonce") is not None else None),
            settlement=(dict(d["settlement"]) if d.get("settlement") is not None else None),
        )


def _norm_tx_hash(tx_hash: str) -> str:
    h = str(tx_hash).lower()
    if not _TX_HASH_RE.match(h):
        raise LedgerError(f"not a 32-byte tx hash: {tx_hash!r}")
    return h


class ReceiptLedger:
    def __init__(
        self,
        ledger_dir: Path,
        governor: Governor,
        *,
        executor_address: Optional[str] = None,
        clock: Callable[[], float] = time.time,
        snapshot_every: int = SNAPSHOT_EVERY_EVENTS,
        executor_version: str = "v1",
        presend_journal: Optional[Any] = None,
        submitter: Optional[Any] = None,
    ) -> None:
        self.dir = Path(ledger_dir)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.log_path = self.dir / LOG_NAME
        self.snapshot_path = self.dir / SNAPSHOT_NAME
        self.governor = governor
        self.executor_address = executor_address
        self.executor_version = executor_version
        self._clock = clock
        self._snapshot_every = max(1, int(snapshot_every))
        self._lock = threading.RLock()
        self._entries: Dict[str, _Entry] = {}
        self._by_tx: Dict[str, str] = {}
        self._by_nonce: Dict[int, str] = {}
        self.alerts: List[Dict[str, Any]] = []
        self._seq = 0
        self._events_since_snapshot = 0
        self._unpersisted_registers: Dict[str, Dict[str, Any]] = {}
        self.presend_journal = presend_journal
        self.submitter = submitter
        self._load()
        if self.presend_journal is None:
            candidate = self.dir.parent / "presend_intent.jsonl"
            if candidate.is_file():
                try:
                    from tools.live.presend_journal import PresendJournal
                    self.presend_journal = PresendJournal(self.dir.parent, clock=self._clock)
                except Exception:
                    pass
        if self.presend_journal is not None:
            self.presend_journal.recover(self.governor, self.submitter, self)
        self.sync_with_governor()

    # -- durable log ---------------------------------------------------------------------------------
    def _append_line(self, record: Dict[str, Any]) -> None:
        line = json.dumps(record, separators=(",", ":"), sort_keys=True, default=str) + "\n"
        with open(self.log_path, "a", encoding="utf-8") as f:
            f.write(line)
            f.flush()
            os.fsync(f.fileno())

    def _commit(self, event: str, **payload: Any) -> Dict[str, Any]:
        """Persist first, then apply: a crash can lose at most an event whose caller never got a return."""
        with self._lock:
            record = {"seq": self._seq + 1, "ts": self._clock(), "event": event, **payload}
            self._append_line(record)
            self._apply(record)
            self._events_since_snapshot += 1
            if event == "settle" or self._events_since_snapshot >= self._snapshot_every:
                self._write_snapshot()
            return record

    def _apply(self, rec: Mapping[str, Any]) -> None:
        """The ONLY place state mutates (live and replay both come through here)."""
        event = rec["event"]
        self._seq = int(rec["seq"])
        if event == "register":
            oid = rec["order_id"]
            self._entries[oid] = _Entry(order_id=oid, state=STATE_RESERVED, reservation=dict(rec["reservation"]))
        elif event == "bind_tx":
            e = self._entries[rec["order_id"]]
            h = rec["tx_hash"]
            e.tx_hash = h
            if h not in e.tx_hashes:
                e.tx_hashes.append(h)
            e.nonce = int(rec["nonce"])
            if e.state == STATE_RESERVED:
                e.state = STATE_SUBMITTED
            self._by_tx[h] = e.order_id
            self._by_nonce[e.nonce] = e.order_id
        elif event == "settle":
            e = self._entries[rec["order_id"]]
            e.state = STATE_SETTLED
            e.settlement = dict(rec["settlement"])
        elif event in ("late_receipt", "alert"):
            self.alerts.append({k: v for k, v in rec.items()})
        else:
            raise LedgerCorrupt(f"unknown ledger event {event!r} at seq {rec.get('seq')}")

    def _write_snapshot(self) -> None:
        payload = {
            "version": LEDGER_VERSION,
            "seq": self._seq,
            "entries": {oid: e.to_dict() for oid, e in self._entries.items()},
            "alerts": list(self.alerts),
        }
        _atomic_write_json(self.snapshot_path, payload)
        self._events_since_snapshot = 0

    def _load(self) -> None:
        snap = self._read_snapshot()
        if snap is not None:
            self._entries = {oid: _Entry.from_dict(d) for oid, d in snap["entries"].items()}
            self.alerts = list(snap.get("alerts") or [])
            self._seq = int(snap["seq"])
            for e in self._entries.values():
                for h in e.tx_hashes:
                    self._by_tx[h] = e.order_id
                if e.nonce is not None:
                    self._by_nonce[e.nonce] = e.order_id
        if not self.log_path.exists():
            return
        raw = self.log_path.read_bytes()
        pos = 0
        good_end = 0
        expect_next: Optional[int] = None
        while pos < len(raw):
            nl = raw.find(b"\n", pos)
            segment = raw[pos:] if nl < 0 else raw[pos:nl]
            is_last = nl < 0 or nl + 1 >= len(raw)
            if segment.strip() == b"":
                pos = len(raw) if nl < 0 else nl + 1
                good_end = pos
                continue
            try:
                rec = json.loads(segment.decode("utf-8"))
                if not isinstance(rec, dict) or "seq" not in rec or "event" not in rec:
                    raise ValueError("not a ledger event")
            except (ValueError, UnicodeDecodeError) as exc:
                if is_last:
                    # torn tail from a crash mid-append: drop it, keep everything before
                    self._truncate_log(good_end)
                    log.warning("receipt ledger: truncated torn final line at byte %d (%s)", good_end, exc)
                    return
                raise LedgerCorrupt(f"ledger log {self.log_path} corrupt at byte {pos}: {exc}") from exc
            seq = int(rec["seq"])
            if seq > self._seq:
                if seq != self._seq + 1:
                    raise LedgerCorrupt(f"ledger log gap: expected seq {self._seq + 1}, found {seq}")
                try:
                    self._apply(rec)
                except KeyError as exc:
                    raise LedgerCorrupt(f"ledger event seq {seq} references unknown order {exc}") from exc
            elif expect_next is not None and seq != expect_next:
                raise LedgerCorrupt(f"ledger log out of order at seq {seq}")
            expect_next = seq + 1
            pos = len(raw) if nl < 0 else nl + 1
            good_end = pos
            if nl < 0:
                # complete JSON but no trailing newline: restore it so the next append starts a fresh line
                with open(self.log_path, "ab") as f:
                    f.write(b"\n")
                    f.flush()
                    os.fsync(f.fileno())

    def _truncate_log(self, size: int) -> None:
        with open(self.log_path, "r+b") as f:
            f.truncate(size)
            f.flush()
            os.fsync(f.fileno())

    def _read_snapshot(self) -> Optional[Dict[str, Any]]:
        if not self.snapshot_path.exists():
            return None
        try:
            with open(self.snapshot_path, "r", encoding="utf-8") as f:
                snap = json.load(f)
            if snap.get("version") != LEDGER_VERSION or not isinstance(snap.get("entries"), dict) or "seq" not in snap:
                raise ValueError("bad snapshot shape")
            for d in snap["entries"].values():
                _Entry.from_dict(d)
            return snap
        except (OSError, ValueError, KeyError, TypeError) as exc:
            # The log is the source of truth; set the bad snapshot aside and rebuild from it.
            aside = self.snapshot_path.with_name(self.snapshot_path.name + f".corrupt-{int(self._clock())}")
            try:
                os.replace(self.snapshot_path, aside)
            except OSError:
                pass
            log.warning("receipt ledger: snapshot unusable (%s); rebuilding from the event log", exc)
            return None

    # -- queries -------------------------------------------------------------------------------------
    def get(self, order_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            e = self._entries.get(order_id)
            return e.to_dict() if e is not None else None

    def order_for_tx(self, tx_hash: str) -> Optional[str]:
        with self._lock:
            return self._by_tx.get(_norm_tx_hash(tx_hash))

    def order_for_nonce(self, nonce: int) -> Optional[str]:
        with self._lock:
            return self._by_nonce.get(int(nonce))

    def in_flight(self) -> List[Dict[str, Any]]:
        with self._lock:
            return [e.to_dict() for e in self._entries.values() if e.state != STATE_SETTLED]

    # -- lifecycle -----------------------------------------------------------------------------------
    def register_order(
        self,
        order_id: str,
        *,
        gas_wei_estimate: int,
        worst_loss_usd: float,
        target_block: Optional[int] = None,
        persist: bool = True,
    ) -> None:
        """Records the reservation in the ledger (durably), THEN reserves it in the Governor. The caller must
        have already obtained an allowed Governor.evaluate() decision."""
        with self._lock:
            if order_id in self._entries:
                raise LedgerError(f"order_id {order_id!r} already registered (state={self._entries[order_id].state})")
            if gas_wei_estimate <= 0:
                raise LedgerError("gas_wei_estimate must be > 0")
            reservation = {
                "gas_wei_estimate": int(gas_wei_estimate), "worst_loss_usd": float(worst_loss_usd),
                "target_block": target_block, "created_at_utc": self._clock(),
            }
            if persist:
                self._commit("register", order_id=order_id, reservation=reservation)
                self.governor.reserve(order_id, int(gas_wei_estimate), target_block, worst_loss_usd=float(worst_loss_usd))
            else:
                self._entries[order_id] = _Entry(order_id=order_id, state=STATE_RESERVED, reservation=dict(reservation))
                self._unpersisted_registers[order_id] = reservation
                kw_force = {"force_no_persist": True} if hasattr(self.governor, "reserve") else {}
                self.governor.reserve(order_id, int(gas_wei_estimate), target_block, worst_loss_usd=float(worst_loss_usd), persist=False, **kw_force)

    def bind_tx(self, order_id: str, tx_hash: str, nonce: int) -> None:
        """Binds order_id to the transaction that carries it. Re-binding the same order to a REPLACEMENT tx
        (same nonce) is allowed while unsettled; a hash or nonce owned by another order is refused."""
        with self._lock:
            e = self._entries.get(order_id)
            if e is None:
                raise LedgerError(f"unknown order_id {order_id!r}")
            if e.state == STATE_SETTLED:
                raise LedgerError(f"order {order_id!r} already settled; cannot bind a new tx")
            h = _norm_tx_hash(tx_hash)
            owner = self._by_tx.get(h)
            if owner is not None and owner != order_id:
                raise LedgerError(f"tx {h} already bound to order {owner!r}")
            n_owner = self._by_nonce.get(int(nonce))
            if n_owner is not None and n_owner != order_id and self._entries[n_owner].state != STATE_SETTLED:
                raise LedgerError(f"nonce {nonce} already used by in-flight order {n_owner!r}")
            if e.tx_hash == h and e.nonce == int(nonce):
                return  # idempotent
            if order_id in self._unpersisted_registers:
                res = self._unpersisted_registers.pop(order_id)
                self._commit("register", order_id=order_id, reservation=res)
            self._commit("bind_tx", order_id=order_id, tx_hash=h, nonce=int(nonce))

    def sync_with_governor(self) -> Dict[str, List[str]]:
        """Reconciles ledger and Governor after a restart (and before every settlement). The Governor is
        authoritative for what it has already booked: an unsettled ledger entry whose reservation is gone from
        Governor.pending_orders was settled/expired there (TTL expiry or a crash between record_outcome and the
        ledger commit) -- mark it settled-by-governor so a later receipt is a late_receipt, never a second
        booking. A Governor reservation unknown to the ledger is reported (alert), not touched."""
        report: Dict[str, List[str]] = {"governor_settled": [], "governor_pending_unknown_to_ledger": []}
        with self._lock:
            pending = set(self.governor.state.pending_orders)
            uncompleted_journal_oids: Set[str] = set()
            if self.presend_journal is not None:
                try:
                    uncompleted_journal_oids = {r["order_id"] for r in self.presend_journal.load_uncompleted_intents()}
                except Exception:
                    pass
            for oid, e in list(self._entries.items()):
                if e.state != STATE_SETTLED and oid not in pending:
                    if oid in uncompleted_journal_oids:
                        # R20-PRESEND-JOURNAL: DO NOT prematurely settle uncompleted journal intents!
                        continue
                    self._unpersisted_registers.pop(oid, None)
                    self._commit("settle", order_id=oid, settlement={
                        "source": "governor_settled", "result": "unknown", "settled_at_utc": self._clock(),
                        "note": "reservation no longer pending in Governor (TTL expiry or crash between "
                                "record_outcome and ledger commit); real outcome not recorded here",
                    })
                    report["governor_settled"].append(oid)
            for oid in sorted(pending - set(self._entries)):
                report["governor_pending_unknown_to_ledger"].append(oid)
                self._commit("alert", order_id=oid, kind="GOVERNOR_PENDING_NOT_IN_LEDGER")
        return report

    def settle_from_receipt(
        self,
        raw_receipt: Mapping[str, Any],
        *,
        eth_usd: float,
        token_usd: Optional[Mapping[str, Tuple[int, float]]] = None,
    ) -> SettleResult:
        """Books one receipt. `token_usd` maps lowercase token address -> (decimals, usd price) and is only
        needed to price an ArbExecuted realizedProfit. Idempotent: a repeat or late delivery is a no-op alert."""
        rcpt = normalize_receipt(raw_receipt)
        with self._lock:
            oid = self._by_tx.get(rcpt.tx_hash)
            if oid is None:
                self._commit("alert", kind="UNKNOWN_TX_RECEIPT", tx_hash=rcpt.tx_hash)
                log.warning("receipt ledger: receipt for unknown tx %s", rcpt.tx_hash)
                return SettleResult(outcome=OUTCOME_UNKNOWN_TX, alert="UNKNOWN_TX_RECEIPT")
            self.sync_with_governor()
            entry = self._entries[oid]
            if entry.state == STATE_SETTLED:
                return self._late(entry, rcpt)

            gas_wei = rcpt.gas_wei
            gas_usd = float(Decimal(gas_wei) / Decimal(10**18) * Decimal(str(eth_usd)))
            skipped_events: List[Dict[str, Any]] = []

            if rcpt.status != 1:
                gross_raw = 0
                gross_usd = 0.0
                alerts = []
                pnl_usd = -gas_usd
                result = "revert"
            else:
                executed_events = parse_arb_executed(rcpt.logs, self.executor_address)
                skipped_events = parse_arb_skipped(rcpt.logs, self.executor_address)
                alerts = []

                if len(skipped_events) > 0 and len(executed_events) > 0:
                    alerts.append("CONFLICTING_SKIPPED_AND_EXECUTED_LOGS")
                    gross_raw = 0
                    gross_usd = 0.0
                    pnl_usd = -gas_usd
                    result = "revert"
                elif self.executor_version == "v2" and len(executed_events) > 1:
                    alerts.append("MULTIPLE_ARB_EXECUTED_LOGS")
                    gross_raw = 0
                    gross_usd = 0.0
                    pnl_usd = -gas_usd
                    result = "revert"
                elif len(skipped_events) > 0:
                    result = "skipped_onchain"
                    gross_raw = 0
                    gross_usd = 0.0
                    pnl_usd = -gas_usd
                else:
                    gross_raw, gross_usd, pricing_alerts = self._price_gross(rcpt, token_usd or {})
                    alerts.extend(pricing_alerts)
                    pnl_usd = gross_usd - gas_usd
                    result = "success"

            # Governor first (it persists its own state), then the ledger commit; see sync_with_governor for
            # the crash window between the two.
            self.governor.record_outcome(oid, result, pnl_usd, gas_wei)
            observed_read_failed = (
                any(ev.get("observed_read_failed", False) for ev in skipped_events) if skipped_events else False
            )
            settlement_dict = {
                "source": "receipt", "result": result, "status": rcpt.status,
                "gas_used": rcpt.gas_used, "effective_gas_price": rcpt.effective_gas_price, "gas_wei": gas_wei,
                "l1": {"gas_used_for_l1": rcpt.gas_used_for_l1, "l1_fee_wei": None, "included_in_gas_used": True},
                "gross_realized_raw": gross_raw, "gross_usd": gross_usd, "gas_usd": gas_usd, "pnl_usd": pnl_usd,
                "receipt_tx_hash": rcpt.tx_hash, "block_number": rcpt.block_number,
                "alerts": alerts, "settled_at_utc": self._clock(),
            }
            if len(skipped_events) > 0:
                settlement_dict["observed_read_failed"] = observed_read_failed
            self._commit("settle", order_id=oid, settlement=settlement_dict)
            res_alert = alerts[0] if (alerts and self.executor_version != "v1") else None
            return SettleResult(
                outcome=OUTCOME_SETTLED, order_id=oid, result=result, gas_wei=gas_wei,
                gross_usd=gross_usd, gas_usd=gas_usd, pnl_usd=pnl_usd,
                alert=res_alert,
                observed_read_failed=observed_read_failed,
            )

    def _price_gross(
        self, rcpt: NormalizedReceipt, token_usd: Mapping[str, Tuple[int, float]]
    ) -> Tuple[int, float, List[str]]:
        alerts: List[str] = []
        if rcpt.status != 1:
            return 0, 0.0, alerts
        events = parse_arb_executed(rcpt.logs, self.executor_address)
        gross_raw_total = 0
        gross_usd = Decimal(0)
        for ev in events:
            realized = int(ev["realizedProfit"])
            gross_raw_total += realized
            meta = token_usd.get(ev["tokenQuote"].lower())
            if meta is None:
                if realized:
                    alerts.append(f"UNPRICED_PROFIT:{ev['tokenQuote']}")  # conservative: counted as 0 USD
                continue
            decimals, usd = meta
            gross_usd += Decimal(realized) / (Decimal(10) ** int(decimals)) * Decimal(str(usd))
        return gross_raw_total, float(gross_usd), alerts

    def _late(self, entry: _Entry, rcpt: NormalizedReceipt) -> SettleResult:
        self._commit(
            "late_receipt", order_id=entry.order_id, tx_hash=rcpt.tx_hash,
            kind="LATE_RECEIPT", settled_source=(entry.settlement or {}).get("source"),
            receipt_status=rcpt.status, receipt_gas_wei=rcpt.gas_wei,
        )
        log.warning(
            "receipt ledger: late receipt for already-settled order %s (tx %s) -- ignored", entry.order_id, rcpt.tx_hash
        )
        return SettleResult(outcome=OUTCOME_LATE_IGNORED, order_id=entry.order_id, alert="LATE_RECEIPT")

    def settle_expired_unknown(self, order_id: str) -> SettleResult:
        """No receipt will be obtained: charge the reserved gas as the worst case (Governor 'expired_unknown')."""
        with self._lock:
            self.sync_with_governor()
            entry = self._entries.get(order_id)
            if entry is None:
                raise LedgerError(f"unknown order_id {order_id!r}")
            if entry.state == STATE_SETTLED:
                raise LedgerError(f"order {order_id!r} already settled")
            self.governor.record_outcome(order_id, "expired_unknown", 0.0, 0)
            self._commit("settle", order_id=order_id, settlement={
                "source": "expired_unknown", "result": "expired_unknown", "settled_at_utc": self._clock(),
            })
            return SettleResult(outcome=OUTCOME_SETTLED, order_id=order_id, result="expired_unknown")

    def settle_not_included(self, order_id: str) -> SettleResult:
        """The transaction is known never to have been mined (replaced / dropped): a failure with no gas spent."""
        with self._lock:
            self.sync_with_governor()
            entry = self._entries.get(order_id)
            if entry is None:
                raise LedgerError(f"unknown order_id {order_id!r}")
            if entry.state == STATE_SETTLED:
                raise LedgerError(f"order {order_id!r} already settled")
            self.governor.record_outcome(order_id, "not_included", 0.0, 0)
            self._commit("settle", order_id=order_id, settlement={
                "source": "not_included", "result": "not_included", "settled_at_utc": self._clock(),
            })
            return SettleResult(outcome=OUTCOME_SETTLED, order_id=order_id, result="not_included")
