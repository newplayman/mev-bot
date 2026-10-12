"""Bounded, metadata-only R046 recorder core for a single feed reader."""
from __future__ import annotations

import gzip
import json
import os
import queue
import re
import shutil
import time
from datetime import datetime, timezone
from pathlib import Path

HASH = re.compile(r"0x[0-9a-fA-F]{64}")
ADDR = re.compile(r"0x[0-9a-fA-F]{40}")
SEL = re.compile(r"0x(?:[0-9a-fA-F]{8})?")


class RecorderStop(RuntimeError):
    pass


class R046Recorder:
    def __init__(self, out: Path, *, max_bytes=2_000_000_000, min_free_bytes=3_000_000_000,
                 queue_size=4096, roll_bytes=64_000_000, clock_ns=time.time_ns,
                 mono_ns=time.monotonic_ns, disk_usage=shutil.disk_usage):
        self.out = Path(out)
        self.out.mkdir(parents=True, exist_ok=True)
        self.max_bytes, self.min_free_bytes = max_bytes, min_free_bytes
        self.roll_bytes, self.clock_ns, self.mono_ns, self.disk_usage = roll_bytes, clock_ns, mono_ns, disk_usage
        self.events: queue.Queue = queue.Queue(maxsize=queue_size)
        self.seq = None
        self.ordinal = -1
        self.last_frame_seq = None
        self.feed_message_count = 0
        self.transaction_count = 0
        self.transaction_seen_count = 0
        self.unknown_count = 0
        self.gap_count = 0
        self.total_bytes = sum(p.stat().st_size for p in self.out.rglob("*") if p.is_file())
        self.estimated_uncompressed_bytes = self.total_bytes + 65_536  # summaries, journal, socket-side logs
        self.hour = None
        self.part = 0
        self.raw = None
        self.closed = False
        self.dropped_messages = 0  # trigger-copy events dropped because the consumer was slow (raw rows are already on disk)

    def _stop(self, reason):
        self.close()
        raise RecorderStop(reason)

    def heartbeat(self, seq: int):
        """Validate every sequencer message, including empty messages."""
        if type(seq) is not int or seq < 0:
            self._stop("UNKNOWN: invalid feed heartbeat sequence")
        if self.last_frame_seq is not None and seq != self.last_frame_seq + 1:
            self.record_gap("sequence_gap_or_duplicate", previous_seq=self.last_frame_seq, observed_seq=seq)
        if self.disk_usage(Path("/")).free < self.min_free_bytes:
            self._stop("UNKNOWN: root filesystem free below 3GB threshold")
        self.total_bytes = sum(p.stat().st_size for p in self.out.rglob("*") if p.is_file())
        if self.estimated_uncompressed_bytes + 65_536 > self.max_bytes:
            self._stop("UNKNOWN: all-output 2GB run cap reached during heartbeat")
        self.last_frame_seq = seq
        self.feed_message_count += 1
        self.seq, self.ordinal = seq, -1

    def _rotate(self, hour):
        if self.raw:
            self.raw.close()
            self.total_bytes = sum(p.stat().st_size for p in self.out.rglob("*") if p.is_file())
        if self.hour != hour:
            self.hour, self.part = hour, 0
        else:
            self.part += 1
        path = self.out / f"feed-{hour}-{self.part:04d}.jsonl.gz"
        self.raw = gzip.open(path, "ab", compresslevel=3)
        os.chmod(path, 0o600)

    def record_unknown(self, item: dict):
        """Persist UNKNOWN transaction metadata; never infer identity fields."""
        required = ("seq", "ordinal", "recv_wall_ns", "recv_monotonic_ns", "tx_hash",
                    "tx_type_evidence", "raw_type_byte", "tx_length", "error_class")
        if any(k not in item for k in required):
            self._stop("UNKNOWN: unsupported transaction metadata incomplete")
        if (type(item["seq"]) is not int or type(item["ordinal"]) is not int or
                any(type(item[k]) is not int or item[k] < 0 for k in ("recv_wall_ns", "recv_monotonic_ns", "tx_length")) or
                (item["raw_type_byte"] is not None and (type(item["raw_type_byte"]) is not int or not 0 <= item["raw_type_byte"] <= 255)) or
                not HASH.fullmatch(str(item["tx_hash"]))):
            self._stop("UNKNOWN: unsupported transaction metadata malformed")
        row = {k: item[k] for k in required}
        row["decode_status"] = "UNKNOWN"
        if self.last_frame_seq is not None and item["seq"] != self.last_frame_seq:
            self._stop("UNKNOWN: unsupported transaction lacks matching heartbeat")
        if item["ordinal"] != self.ordinal + 1:
            self._stop("UNKNOWN: unsupported transaction ordinal gap")
        path = self.out / "r046-unknown-transactions.jsonl"
        encoded = (json.dumps(row, separators=(",", ":"), sort_keys=True) + "\n").encode()
        if self.disk_usage(Path("/")).free < self.min_free_bytes:
            self._stop("UNKNOWN: root filesystem free below 3GB threshold")
        actual = sum(p.stat().st_size for p in self.out.rglob("*") if p.is_file())
        if actual + len(encoded) + 65_536 > self.max_bytes:
            self._stop("UNKNOWN: all-output 2GB run cap reached before UNKNOWN metadata")
        with path.open("ab") as f:
            f.write(encoded)
            f.flush()
        self.ordinal = item["ordinal"]
        self.transaction_seen_count += 1
        self.unknown_count += 1
        self.estimated_uncompressed_bytes += len(encoded) + 128
        self.total_bytes = sum(p.stat().st_size for p in self.out.rglob("*") if p.is_file())
        self.check_limits()

    def record_gap(self, reason: str, *, previous_seq=None, observed_seq=None,
                   gap_start_wall_ns=None, gap_start_monotonic_ns=None,
                   gap_end_wall_ns=None, gap_end_monotonic_ns=None, sidecar_exit_code=None,
                   raw_error=None):
        row = {"reason": reason, "previous_seq": previous_seq, "observed_seq": observed_seq,
               "gap_start_wall_ns": gap_start_wall_ns if gap_start_wall_ns is not None else self.clock_ns(),
               "gap_start_monotonic_ns": gap_start_monotonic_ns if gap_start_monotonic_ns is not None else self.mono_ns(),
               "gap_end_wall_ns": gap_end_wall_ns if gap_end_wall_ns is not None else self.clock_ns(),
               "gap_end_monotonic_ns": gap_end_monotonic_ns if gap_end_monotonic_ns is not None else self.mono_ns(),
               "sidecar_exit_code": sidecar_exit_code, "raw_error": raw_error}
        path = self.out / "r046-gap-journal.jsonl"
        encoded = (json.dumps(row, separators=(",", ":"), sort_keys=True) + "\n").encode()
        actual = sum(p.stat().st_size for p in self.out.rglob("*") if p.is_file())
        if self.disk_usage(Path("/")).free < self.min_free_bytes or actual + len(encoded) + 65_536 > self.max_bytes:
            self._stop("UNKNOWN: root-free or output cap prevents gap journal write")
        with path.open("ab") as f:
            f.write(encoded)
            f.flush()
        self.gap_count += 1
        self.estimated_uncompressed_bytes += len(encoded) + 128
        self.check_limits()

    def check_limits(self):
        if self.disk_usage(Path("/")).free < self.min_free_bytes:
            self._stop("UNKNOWN: root filesystem free below 3GB threshold")
        self.total_bytes = sum(p.stat().st_size for p in self.out.rglob("*") if p.is_file())
        if self.total_bytes > self.max_bytes or self.estimated_uncompressed_bytes + 65_536 > self.max_bytes:
            self._stop("UNKNOWN: all-output 2GB run cap reached")

    def accept(self, event: dict):
        """Persist only metadata. Timestamps must originate before upstream parsing."""
        if self.closed:
            raise RecorderStop("recorder closed")
        required = ("seq", "ordinal", "recv_wall_ns", "recv_monotonic_ns", "tx_hash", "from", "to", "selector", "calldata_length")
        if any(k not in event for k in required):
            self._stop("UNKNOWN: missing transaction/timing field")
        if any(type(event[k]) is not int or event[k] < 0 for k in ("seq", "ordinal", "recv_wall_ns", "recv_monotonic_ns", "calldata_length")):
            self._stop("UNKNOWN: invalid numeric field")
        if not HASH.fullmatch(str(event["tx_hash"])) or not ADDR.fullmatch(str(event["from"])) or not SEL.fullmatch(str(event["selector"])):
            self._stop("UNKNOWN: invalid transaction identity")
        if event["to"] is not None and not ADDR.fullmatch(str(event["to"])):
            self._stop("UNKNOWN: invalid destination")
        if event["to"] is None and event.get("tx_type_evidence") != "contract_creation_signed_tx":
            self._stop("UNKNOWN: null destination lacks contract-creation evidence")
        if self.last_frame_seq is not None and event["seq"] != self.last_frame_seq:
            self._stop("UNKNOWN: transaction has no matching feed heartbeat")
        if self.seq is not None and event["seq"] != self.seq:
            self._stop("UNKNOWN: transaction sequence is not current heartbeat")
        if event["ordinal"] != self.ordinal + 1:
            self._stop("UNKNOWN: same-sequence ordinal regression or gap")
        row = {k: event[k] for k in required}
        for timing_field in ("receiver_record_ready_monotonic_ns", "python_json_parse_done_monotonic_ns"):
            if timing_field in event:
                if type(event[timing_field]) is not int or event[timing_field] < event["recv_monotonic_ns"]:
                    self._stop("UNKNOWN: invalid receiver/parser timing")
                row[timing_field] = event[timing_field]
        if event["to"] is None:
            row["tx_type_evidence"] = "contract_creation_signed_tx"
        hour = datetime.fromtimestamp(event["recv_wall_ns"] / 1e9, timezone.utc).strftime("%Y%m%dT%H")
        if self.raw is None or hour != self.hour or self.raw.tell() >= self.roll_bytes:
            self._rotate(hour)
        encoded = (json.dumps(row, separators=(",", ":"), sort_keys=True) + "\n").encode()
        if self.disk_usage(Path("/")).free < self.min_free_bytes:
            self._stop("UNKNOWN: root filesystem free below 3GB threshold")
        # Reserve the larger uncompressed footprint plus gzip framing before writes.
        reserve = self.estimated_uncompressed_bytes + len(encoded) + 128
        if reserve > self.max_bytes:
            self._stop("UNKNOWN: conservative all-output 2GB run cap reached")
        self.raw.write(encoded)
        self.ordinal = event["ordinal"]
        self.transaction_count += 1
        self.transaction_seen_count += 1
        self.estimated_uncompressed_bytes = reserve
        self.total_bytes = sum(p.stat().st_size for p in self.out.rglob("*") if p.is_file())
        if self.total_bytes > self.max_bytes:
            self._stop("UNKNOWN: actual output exceeded 2GB run cap")
        try:
            self.events.put_nowait(row)
        except queue.Full:
            # The durable record was already written above.  A slow trigger consumer must not stop the run
            # (a stop used to bubble up as a sidecar failure and force a feed reconnect): drop newest, count it.
            self.dropped_messages += 1
        return row

    def close(self):
        if self.raw:
            self.raw.close()
            self.raw = None
            self.total_bytes = sum(p.stat().st_size for p in self.out.rglob("*") if p.is_file())
        self.closed = True
