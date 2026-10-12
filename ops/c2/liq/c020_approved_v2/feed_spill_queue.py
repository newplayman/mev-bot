"""Reader->writer queue that never makes the feed reader disconnect.

A plain bounded ``queue.Queue`` raises ``queue.Full`` when the writer is slow, and the old
recorder paths turned that into "close the connection and reconnect" (which is what got an IP
banned).  ``SpillQueue`` keeps FIFO order: when the in-memory part (``maxsize`` items) is full,
further items are appended to an on-disk spool and fed back, in order, as the consumer catches up.
Only when the spool itself exceeds ``max_spool_bytes`` (or the disk write fails) is the *newest*
item dropped, and every drop is counted in ``dropped_messages``.  ``put``/``put_nowait`` never raise.
"""
from __future__ import annotations

import os
import struct
import threading
import time
from collections import deque
from pathlib import Path
from typing import Any, Callable, Optional
import queue as _queue


class SpillQueue:
    def __init__(self, maxsize: int, spool_path, *, encode: Callable[[Any], bytes], decode: Callable[[bytes], Any],
                 max_spool_bytes: int = 1 << 30):
        if maxsize < 1:
            raise ValueError("maxsize must be >= 1")
        self.maxsize, self.spool_path = maxsize, Path(spool_path)
        self._encode, self._decode, self.max_spool_bytes = encode, decode, max_spool_bytes
        self._mem: deque = deque()
        self._cond = threading.Condition()
        self._w = None  # spool write handle
        self._r = None  # spool read handle
        self._spool_pending = 0  # records still on disk
        self._spool_pending_bytes = 0
        self.spilled_messages = 0
        self.dropped_messages = 0
        self.unfinished_tasks = 0

    # ---- producer -------------------------------------------------------------------------------------
    def put_nowait(self, item) -> bool:
        """Enqueue ``item``; never raises ``queue.Full``.  Returns False only if the item was dropped."""
        with self._cond:
            if self._spool_pending == 0 and len(self._mem) < self.maxsize:
                self._mem.append(item)
                self.unfinished_tasks += 1
                self._cond.notify()
                return True
            try:
                payload = self._encode(item)
                rec = struct.pack(">I", len(payload)) + payload
                if self._spool_pending_bytes + len(rec) > self.max_spool_bytes:
                    raise OSError("spool byte cap reached")
                if self._w is None:
                    self.spool_path.parent.mkdir(parents=True, exist_ok=True)
                    self._w = open(self.spool_path, "wb")
                    self._r = open(self.spool_path, "rb")
                self._w.write(rec)
                self._w.flush()
            except Exception:
                self.dropped_messages += 1  # drop newest, keep the connection open
                return False
            self._spool_pending += 1
            self._spool_pending_bytes += len(rec)
            self.spilled_messages += 1
            self.unfinished_tasks += 1
            self._cond.notify()
            return True

    put = put_nowait

    # ---- consumer -------------------------------------------------------------------------------------
    def _refill_locked(self):
        while self._spool_pending and len(self._mem) < self.maxsize:
            head = self._r.read(4)
            (n,) = struct.unpack(">I", head)
            payload = self._r.read(n)
            self._mem.append(self._decode(payload))
            self._spool_pending -= 1
            self._spool_pending_bytes -= 4 + n
        if self._spool_pending == 0 and self._w is not None:
            self._w.close(); self._r.close()
            self._w = self._r = None
            try:
                os.unlink(self.spool_path)  # our own scratch spool, fully drained
            except OSError:
                pass

    def get(self, block: bool = True, timeout: Optional[float] = None):
        end = None if timeout is None else time.monotonic() + timeout
        with self._cond:
            while True:
                self._refill_locked()
                if self._mem:
                    item = self._mem.popleft()
                    self._refill_locked()
                    return item
                if not block:
                    raise _queue.Empty
                remaining = None if end is None else end - time.monotonic()
                if remaining is not None and remaining <= 0:
                    raise _queue.Empty
                self._cond.wait(remaining)

    def get_nowait(self):
        return self.get(block=False)

    def task_done(self):
        with self._cond:
            if self.unfinished_tasks > 0:
                self.unfinished_tasks -= 1
                if self.unfinished_tasks == 0:
                    self._cond.notify_all()

    def qsize(self) -> int:
        with self._cond:
            return len(self._mem) + self._spool_pending

    def empty(self) -> bool:
        return self.qsize() == 0

    def close(self):
        with self._cond:
            for h in (self._w, self._r):
                if h is not None:
                    try:
                        h.close()
                    except OSError:
                        pass
            self._w = self._r = None
            if self._spool_pending:
                self._spool_pending = 0
                self._spool_pending_bytes = 0
            try:
                os.unlink(self.spool_path)
            except OSError:
                pass

    def metrics(self) -> dict:
        with self._cond:
            return {"spilled_messages": self.spilled_messages, "dropped_messages": self.dropped_messages,
                    "queued_messages": len(self._mem) + self._spool_pending, "spool_pending_bytes": self._spool_pending_bytes}
