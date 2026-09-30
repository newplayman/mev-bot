#!/usr/bin/env python3
"""
tools/shadow/local_audit.py -- R20-LPAUDIT: background batch writer for local_audit.jsonl.
Maintains a bounded in-memory queue drained by a dedicated background thread to ensure
zero fsync or disk stall on the main asyncio / caller event loop thread.
"""
from __future__ import annotations

import json
import logging
import queue
import threading
from pathlib import Path
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)


class LocalAuditWriter:
    def __init__(self, out_path: Path, max_rows: int = 200000) -> None:
        self.out_path = Path(out_path)
        self.max_rows = max_rows
        self.rows_written = 0
        self.rows_dropped_cap = 0
        self._queue: queue.Queue = queue.Queue(maxsize=100000)
        self._shutdown = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def start(self) -> None:
        if self._thread is not None:
            return
        self.out_path.parent.mkdir(parents=True, exist_ok=True)
        self._thread = threading.Thread(
            target=self._worker_loop,
            name="shadow-local-audit-writer",
            daemon=True,
        )
        self._thread.start()

    def write_row(self, row: Dict[str, Any]) -> bool:
        """Enqueues one row for background batch writing.
        Returns True if enqueued, False if dropped due to max_rows cap or full queue."""
        if self.rows_written + self._queue.qsize() >= self.max_rows:
            self.rows_dropped_cap += 1
            return False
        try:
            self._queue.put_nowait(row)
            return True
        except queue.Full:
            self.rows_dropped_cap += 1
            return False

    def _worker_loop(self) -> None:
        try:
            with open(self.out_path, "a", encoding="utf-8") as f:
                while not self._shutdown.is_set() or not self._queue.empty():
                    try:
                        item = self._queue.get(timeout=0.2)
                    except queue.Empty:
                        continue
                    if item is None:
                        break
                    lines = [json.dumps(item, default=str) + "\n"]
                    self.rows_written += 1
                    # Batch drain remaining items up to 200 lines
                    while not self._queue.empty() and len(lines) < 200:
                        try:
                            next_item = self._queue.get_nowait()
                            if next_item is None:
                                break
                            lines.append(json.dumps(next_item, default=str) + "\n")
                            self.rows_written += 1
                        except queue.Empty:
                            break
                    f.writelines(lines)
                    f.flush()
        except Exception as e:
            logger.error("LocalAuditWriter worker loop failed: %s", e)

    def close(self) -> None:
        self._shutdown.set()
        if self._thread is not None and self._thread.is_alive():
            try:
                self._queue.put_nowait(None)
            except Exception:
                pass
            self._thread.join(timeout=3.0)
            self._thread = None
