#!/usr/bin/env python3
"""
tools/shadow/local_audit.py -- R20-LPAUDIT: background batch writer for local_audit.jsonl.
Maintains a bounded in-memory queue drained by a dedicated background thread to ensure
zero fsync or disk stall on the main asyncio / caller event loop thread.

Failure visibility (review fix): every way a row can be lost is counted and
exposed through stats() -- cap (max_rows), full queue, serialization error,
file/IO error, writer thread death -- and close() flushes whatever is still
queued (inline, if the thread is gone) before returning.
"""
from __future__ import annotations

import json
import logging
import queue
import threading
from pathlib import Path
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)

# R20-LQFIX: local_reason prefixes that mark a signal as a *drop candidate* (known
# un-tradable) rather than merely "untrusted". Kept here (stdlib-only module) so that
# analyze_local_audit.py and local_quote.py share one definition without heavy imports.
#   UNSUPPORTED_V2_FACTORY: V2-style factory not in v2_fee_table.toml with registry fee 0
#     (e.g. 0xc802...: Solidly-style non-constant-product; quoteV2 requires feeBps > 0, so
#     all 1,562 SQ1 rows reverted on-chain).
#   V4_HOOKS_NONZERO: hooked V4 pools; all 972 on-chain-ok SQ1 rows had net < 0.
# Existing reason strings are unchanged; analysis still counts these rows as PASS in the
# G6 pass rate (the judging criterion is unchanged) and reports them as a separate layer.
#   UNSUPPORTED_V3_VARIANT (R20-LQ2): a V3-style pool of a hand-listed factory/pool that has no
#     slot0() (config/unsupported_v3_variants.toml; SQ5: 630/630 bootstrap failures, zero positives).
DROP_CANDIDATE_REASON_PREFIXES = ("UNSUPPORTED_V2_FACTORY", "V4_HOOKS_NONZERO", "UNSUPPORTED_V3_VARIANT")


def is_drop_candidate_reason(reason: object) -> bool:
    return str(reason or "").startswith(DROP_CANDIDATE_REASON_PREFIXES)


class LocalAuditWriter:
    def __init__(self, out_path: Path, max_rows: int = 200000, queue_maxsize: int = 100000) -> None:
        self.out_path = Path(out_path)
        self.max_rows = max_rows
        self.rows_accepted = 0  # enqueued (<= max_rows)
        self.rows_written = 0  # actually written to the file
        self.rows_dropped_cap = 0  # refused: max_rows reached
        self.rows_dropped_queue_full = 0
        self.rows_dropped_writer_failed = 0  # refused/lost because the writer is dead
        self.rows_failed_serialize = 0
        self.write_errors = 0
        self.last_error: Optional[str] = None
        self.thread_alive_at_close: Optional[bool] = None
        self._queue: queue.Queue = queue.Queue(maxsize=queue_maxsize)
        self._shutdown = threading.Event()
        self._failed = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._lock = threading.Lock()  # guards the counters the worker thread bumps

    @property
    def rows_dropped(self) -> int:
        return self.rows_dropped_cap + self.rows_dropped_queue_full + self.rows_dropped_writer_failed

    def start(self) -> None:
        if self._thread is not None:
            return
        try:
            self.out_path.parent.mkdir(parents=True, exist_ok=True)
        except Exception as e:  # noqa: BLE001
            self._mark_failed(f"mkdir:{type(e).__name__}:{e}")
            return
        self._thread = threading.Thread(
            target=self._worker_loop, name="shadow-local-audit-writer", daemon=True,
        )
        self._thread.start()

    def write_row(self, row: Dict[str, Any]) -> bool:
        """Enqueue one row. False (and counted) if dropped: cap, full queue, dead writer."""
        if self._failed.is_set():
            self.rows_dropped_writer_failed += 1
            return False
        if self.rows_accepted >= self.max_rows:
            self.rows_dropped_cap += 1
            return False
        try:
            self._queue.put_nowait(row)
        except queue.Full:
            self.rows_dropped_queue_full += 1
            return False
        self.rows_accepted += 1
        return True

    def _mark_failed(self, msg: str) -> None:
        with self._lock:
            self.write_errors += 1
            self.last_error = msg
        self._failed.set()
        logger.error("LocalAuditWriter failed: %s", msg)

    def _serialize(self, row: Dict[str, Any]) -> Optional[str]:
        try:
            return json.dumps(row, default=str) + "\n"
        except Exception as e:  # noqa: BLE001
            with self._lock:
                self.rows_failed_serialize += 1
                self.write_errors += 1
                self.last_error = f"serialize:{type(e).__name__}:{e}"
            return None

    def _write_batch(self, f, rows) -> None:
        lines = [ln for ln in (self._serialize(r) for r in rows) if ln is not None]
        if not lines:
            return
        f.writelines(lines)
        f.flush()
        with self._lock:
            self.rows_written += len(lines)

    def _drain(self, f, limit: int = 200) -> bool:
        """Pop up to `limit` rows and write them. Returns False when the queue was empty."""
        rows = []
        while len(rows) < limit:
            try:
                item = self._queue.get_nowait()
            except queue.Empty:
                break
            if item is None:
                continue
            rows.append(item)
        if not rows:
            return False
        try:
            self._write_batch(f, rows)
        except Exception as e:  # noqa: BLE001 -- IO error: rows of this batch are lost, counted
            with self._lock:
                self.rows_dropped_writer_failed += len(rows)
            self._mark_failed(f"write:{type(e).__name__}:{e}")
        return True

    def _worker_loop(self) -> None:
        try:
            with open(self.out_path, "a", encoding="utf-8") as f:
                while not self._failed.is_set():
                    if not self._drain(f):
                        if self._shutdown.is_set():
                            break
                        try:
                            item = self._queue.get(timeout=0.2)
                        except queue.Empty:
                            continue
                        if item is None:
                            continue
                        try:
                            self._write_batch(f, [item])
                        except Exception as e:  # noqa: BLE001
                            with self._lock:
                                self.rows_dropped_writer_failed += 1
                            self._mark_failed(f"write:{type(e).__name__}:{e}")
        except Exception as e:  # noqa: BLE001 -- e.g. open() failed
            self._mark_failed(f"worker:{type(e).__name__}:{e}")
        finally:
            # A dead writer must not leave rows silently queued forever: account for them.
            if self._failed.is_set():
                lost = 0
                while True:
                    try:
                        if self._queue.get_nowait() is not None:
                            lost += 1
                    except queue.Empty:
                        break
                if lost:
                    with self._lock:
                        self.rows_dropped_writer_failed += lost

    def close(self, timeout: float = 10.0) -> None:
        """Best-effort flush: signal shutdown, wait for the thread to drain
        the queue, then drain anything left inline."""
        self._shutdown.set()
        t = self._thread
        if t is not None:
            try:
                self._queue.put_nowait(None)
            except Exception:  # noqa: BLE001
                pass
            t.join(timeout=timeout)
            self.thread_alive_at_close = t.is_alive()
            self._thread = None
        if (t is None or not t.is_alive()) and not self._failed.is_set() and not self._queue.empty():
            try:
                with open(self.out_path, "a", encoding="utf-8") as f:
                    while self._drain(f):
                        pass
            except Exception as e:  # noqa: BLE001
                self._mark_failed(f"close-flush:{type(e).__name__}:{e}")

    def stats(self) -> Dict[str, Any]:
        with self._lock:
            return {
                "rows_accepted": self.rows_accepted,
                "rows_written": self.rows_written,
                "rows_dropped": self.rows_dropped,
                "rows_dropped_cap": self.rows_dropped_cap,
                "rows_dropped_queue_full": self.rows_dropped_queue_full,
                "rows_dropped_writer_failed": self.rows_dropped_writer_failed,
                "rows_failed_serialize": self.rows_failed_serialize,
                "write_errors": self.write_errors,
                "last_error": self.last_error,
                "writer_failed": self._failed.is_set(),
                "queue_depth": self._queue.qsize(),
            }
