from __future__ import annotations

import os
import threading
from pathlib import Path
from typing import Any, Dict, Optional, Set

MODE_STRICT = "strict"
MODE_DEFERRED_AUX = "deferred_aux"
DURABILITY_MODES = (MODE_STRICT, MODE_DEFERRED_AUX)


class DurabilityCoordinator:
    """Coordinates disk durability for live trading runs.

    In `strict` mode (default, baseline):
      Every auxiliary file append (audit log, simulate log, journal, events) executes
      os.fsync immediately, maintaining byte-for-byte fidelity with 30fed25.

    In `deferred_aux` mode:
      Writes and flushes to auxiliary files (which recovery never reads) remain immediate,
      preserving byte order in OS page cache. However, fsync on auxiliary files is deferred
      until after _send_raw returns or order processing ends. Critical state files
      (Governor state, receipt ledger, submitter state) are NEVER deferred.
    """

    def __init__(self, mode: str = MODE_STRICT) -> None:
        if mode not in DURABILITY_MODES:
            raise ValueError(f"Unknown durability mode {mode!r}; allowed: {DURABILITY_MODES}")
        self.mode = mode
        self.deferred_fsyncs: int = 0
        self.deferred_flush_batches: int = 0
        self._pending_paths: Set[Path] = set()
        self._lock = threading.Lock()

    def defer_or_fsync(self, fd: int, path: Path | str) -> None:
        """Called immediately after write + flush on an auxiliary log file.
        In strict mode: calls os.fsync(fd) immediately.
        In deferred_aux mode: registers path to pending set and skips fsync.
        """
        with self._lock:
            if self.mode == MODE_STRICT:
                os.fsync(fd)
            else:
                self._pending_paths.add(Path(path).resolve())
                self.deferred_fsyncs += 1

    def flush(self) -> int:
        """Flush all pending deferred fsyncs to physical disk in a single batch.
        Returns the number of files synced.
        """
        with self._lock:
            if not self._pending_paths:
                return 0
            paths = list(self._pending_paths)
            self._pending_paths.clear()
            self.deferred_flush_batches += 1

        synced = 0
        for p in paths:
            if p.exists():
                try:
                    fd = os.open(str(p), os.O_WRONLY | getattr(os, "O_NOFOLLOW", 0))
                    try:
                        os.fsync(fd)
                        synced += 1
                    finally:
                        os.close(fd)
                except OSError:
                    pass
        return synced

    @property
    def pending_count(self) -> int:
        with self._lock:
            return len(self._pending_paths)

    def stats(self) -> Dict[str, Any]:
        with self._lock:
            return {
                "mode": self.mode,
                "deferred_fsyncs": self.deferred_fsyncs,
                "deferred_flush_batches": self.deferred_flush_batches,
            }
