from __future__ import annotations

import contextlib
import os
import threading
from pathlib import Path
from typing import Any, Dict, Optional, Set, Tuple

MODE_STRICT = "strict"
MODE_DEFERRED_AUX = "deferred_aux"
DURABILITY_MODES = (MODE_STRICT, MODE_DEFERRED_AUX)


AUX_FILENAMES = frozenset({
    "governor_audit.jsonl",
    "simulate.jsonl",
    "runner_orders.jsonl",
    "runner_events.jsonl",
})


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
        self.flush_errors: int = 0
        self.flush_errors_by_category: Dict[str, int] = {}
        self.on_error: Optional[Any] = None
        self._pending_paths: Set[Path] = set()
        self._pending_inodes: Dict[Path, Tuple[int, int]] = {}
        self._pending_rotated: Set[Path] = set()
        self._lock = threading.RLock()
        self._flush_lock = threading.Lock()
        self._flush_owner: Optional[int] = None
        self._resolved_cache: Dict[Any, Path] = {}

    def defer_or_fsync(self, fd: int, path: Path | str) -> None:
        """Called immediately after write + flush on an auxiliary log file.
        In strict mode: calls os.fsync(fd) immediately outside any coordinator lock.
        In deferred_aux mode: registers path to pending set and skips fsync.
        """
        if self.mode == MODE_STRICT:
            os.fsync(fd)
        else:
            resolved = self._resolved_cache.get(path)
            if resolved is None:
                resolved = Path(path).resolve()
                self._resolved_cache[path] = resolved
            dev_ino = None
            try:
                st = os.fstat(fd)
                dev_ino = (st.st_dev, st.st_ino)
            except OSError:
                pass
            with self._lock:
                self._pending_paths.add(resolved)
                if dev_ino is not None:
                    if resolved in self._pending_inodes and self._pending_inodes[resolved] != dev_ino:
                        self._pending_rotated.add(resolved)
                    self._pending_inodes[resolved] = dev_ino
                self.deferred_fsyncs += 1

    @contextlib.contextmanager
    def _flush_barrier(self):
        with self._flush_lock:
            self._flush_owner = threading.get_ident()
            try:
                yield
            finally:
                self._flush_owner = None

    def flush(self) -> int:
        """Flush all pending deferred fsyncs to physical disk in a single batch.
        Acts as a barrier: concurrent flush calls wait for any active fsyncs to complete.
        Returns the number of files synced.
        """
        if self._flush_owner == threading.get_ident():
            return 0
        with self._flush_barrier():
            with self._lock:
                if not self._pending_paths:
                    return 0
                paths = list(self._pending_paths)
                self._pending_paths.clear()
                self.deferred_flush_batches += 1

            synced = 0
            failed_paths: Set[Path] = set()
            for p in paths:
                cat = p.name
                if not p.exists():
                    with self._lock:
                        self.flush_errors += 1
                        self.flush_errors_by_category[cat] = self.flush_errors_by_category.get(cat, 0) + 1
                    failed_paths.add(p)
                    if self.on_error is not None:
                        try:
                            self.on_error("durability_flush_error", FileNotFoundError(f"{p} not found"))
                        except Exception:
                            pass
                    continue
                try:
                    fd = os.open(str(p), os.O_WRONLY | getattr(os, "O_NOFOLLOW", 0))
                    try:
                        st = os.fstat(fd)
                        with self._lock:
                            expected_ino = self._pending_inodes.get(p)
                            was_rotated = p in self._pending_rotated
                        if was_rotated:
                            with self._lock:
                                self.flush_errors += 1
                                self.flush_errors_by_category[cat] = self.flush_errors_by_category.get(cat, 0) + 1
                                self._pending_rotated.discard(p)
                            failed_paths.add(p)
                            if self.on_error is not None:
                                try:
                                    self.on_error("durability_flush_error", OSError(f"inode mismatch for {p}"))
                                except Exception:
                                    pass
                            continue
                        if expected_ino is not None and (st.st_dev, st.st_ino) != expected_ino:
                            with self._lock:
                                self.flush_errors += 1
                                self.flush_errors_by_category[cat] = self.flush_errors_by_category.get(cat, 0) + 1
                            failed_paths.add(p)
                            if self.on_error is not None:
                                try:
                                    self.on_error("durability_flush_error", OSError(f"inode mismatch for {p}"))
                                except Exception:
                                    pass
                            continue
                        os.fsync(fd)
                        synced += 1
                        with self._lock:
                            self._pending_inodes.pop(p, None)
                            self._pending_rotated.discard(p)
                    finally:
                        os.close(fd)
                except OSError as exc:
                    with self._lock:
                        self.flush_errors += 1
                        self.flush_errors_by_category[cat] = self.flush_errors_by_category.get(cat, 0) + 1
                    failed_paths.add(p)
                    if self.on_error is not None:
                        try:
                            self.on_error("durability_flush_error", exc)
                        except Exception:
                            pass

            if failed_paths:
                with self._lock:
                    self._pending_paths.update(failed_paths)
            return synced

    @property
    def pending_count(self) -> int:
        with self._lock:
            return len(self._pending_paths)

    def stats(self) -> Dict[str, Any]:
        with self._lock:
            res: Dict[str, Any] = {
                "mode": self.mode,
                "deferred_fsyncs": self.deferred_fsyncs,
                "deferred_flush_batches": self.deferred_flush_batches,
            }
            if self.flush_errors > 0:
                res["flush_errors"] = self.flush_errors
            if self.flush_errors_by_category:
                res["flush_errors_by_category"] = dict(self.flush_errors_by_category)
            return res
