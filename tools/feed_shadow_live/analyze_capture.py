#!/usr/bin/env python3
"""Offline, fail-closed timing/coverage analysis for feed_shadow_live captures."""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import math
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Iterable, Iterator

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools.feed_stage0_t002_analysis import fast_extract_feed_txs

MAX_LINE_BYTES = 16 * 1024 * 1024
MAX_SOURCE_BYTES = 512 * 1024 * 1024
TOPIC_TO_POOL_TYPE = {
    "0x1c411e9a96e071241c2f21f7726b17ae89e3cab4c78be50e062b03a9fffbbad1": "V2",
    "0xd78ad95fa46c994b6551d0da85fc275fe613ce37657fb8d5e3d130840159d822": "V2",
    "0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67": "V3",
    "0x19b47279256b2a23a1665c810c8d55a1758940ee09377d4f8d26497a3577dc83": "ALGEBRA",
    "0x40e9cecb9f5f1f1c5b9c97dec2917b7ee92e57ba5563708daca94dd84ad7112f": "V4",
}
V4_POOL_MANAGER = "0x8366a39cc670b4001a1121b8f6a443a643e40951"


class CaptureError(ValueError):
    pass


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _rows(path: Path, mode: str) -> Iterator[tuple[int, dict[str, Any]]]:
    opener = gzip.open if mode == "gzip-complete" else open
    try:
        with opener(path, "rb") as stream:
            yield from _iter_stream(stream)
    except (EOFError, OSError) as exc:
        raise CaptureError(f"input stream did not validate to EOF: {type(exc).__name__}: {exc}") from exc


def _iter_stream(stream: Any) -> Iterator[tuple[int, dict[str, Any]]]:
    line_index = 0
    total = 0
    try:
        while True:
            raw_line = stream.readline(MAX_LINE_BYTES + 1)
            if not raw_line:
                break
            line_index += 1
            total += len(raw_line)
            if len(raw_line) > MAX_LINE_BYTES:
                raise CaptureError(f"line {line_index} exceeds {MAX_LINE_BYTES} bytes")
            if total > MAX_SOURCE_BYTES:
                raise CaptureError(f"decompressed/read source exceeds {MAX_SOURCE_BYTES} bytes")
            try:
                doc = json.loads(raw_line)
            except Exception as exc:
                raise CaptureError(f"invalid JSON at line {line_index}: {exc}") from exc
            if not isinstance(doc, dict):
                raise CaptureError(f"line {line_index} is not a JSON object")
            yield line_index, doc
    except (EOFError, OSError) as exc:
        raise CaptureError(f"input stream did not validate to EOF: {type(exc).__name__}: {exc}") from exc


def _collector_record(doc: dict[str, Any]) -> dict[str, Any]:
    if doc.get("kind") == "observed" and isinstance(doc.get("collector"), dict):
        return doc["collector"]
    return doc


def _json_obj(value: Any, context: str) -> dict[str, Any]:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except Exception as exc:
            raise ValueError(f"{context} is invalid JSON: {exc}") from exc
    if not isinstance(value, dict):
        raise ValueError(f"{context} is not an object")
    return value


def _int_time(doc: dict[str, Any]) -> int | None:
    value = doc.get("mono_ns")
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def _topic_pool_type(log: dict[str, Any]) -> tuple[str, str | None, str | None, str | None]:
    address = log.get("address")
    address = address.lower() if isinstance(address, str) else None
    topics = log.get("topics")
    if not isinstance(topics, list) or not topics or not isinstance(topics[0], str):
        return "UNCLASSIFIED", None, None, None
    topic0 = topics[0].lower()
    pool_type = TOPIC_TO_POOL_TYPE.get(topic0)
    if pool_type is None:
        return "UNCLASSIFIED", address, topic0, None
    event_type = "SYNC" if topic0 == "0x1c411e9a96e071241c2f21f7726b17ae89e3cab4c78be50e062b03a9fffbbad1" else "SWAP"
    if pool_type == "V4":
        if address != V4_POOL_MANAGER or len(topics) < 2 or not isinstance(topics[1], str):
            return "UNCLASSIFIED_V4_IDENTITY", None, topic0, event_type
        return "V4", topics[1].lower(), topic0, event_type
    return pool_type, address, topic0, event_type


def _stat(values: list[float]) -> dict[str, Any]:
    n = len(values)
    if n == 0:
        return {"n": 0, "status": "DEGENERATE", "reason": "n=0", "min_ms": None,
                "p50_ms": None, "p95_ms": None, "max_ms": None, "negative_n": 0,
                "zero_n": 0, "positive_n": 0}
    ordered = sorted(values)

    def percentile(p: float) -> float:
        pos = (n - 1) * p
        lo = math.floor(pos)
        hi = math.ceil(pos)
        return ordered[lo] + (ordered[hi] - ordered[lo]) * (pos - lo)

    return {
        "n": n,
        "status": "DEGENERATE" if n < 30 else "DESCRIPTIVE",
        "reason": f"n={n} < 30" if n < 30 else None,
        "min_ms": ordered[0],
        "p50_ms": percentile(0.50),
        "p95_ms": percentile(0.95),
        "max_ms": ordered[-1],
        "negative_n": sum(x < 0 for x in values),
        "zero_n": sum(x == 0 for x in values),
        "positive_n": sum(x > 0 for x in values),
    }


class CaptureAnalyzer:
    def __init__(self) -> None:
        self.feed_tx: dict[str, dict[str, Any]] = {}
        self.logs: dict[tuple[str, str, str], dict[str, Any]] = {}
        self.log_rows_seen = 0
        self.decode_errors: list[dict[str, Any]] = []
        self.unsupported: Counter[str] = Counter()
        self.ready_mono_ns: int | None = None
        self.end_mono_ns: int | None = None
        self.end_status: str | None = None
        self.summary_seen = False
        self.summary_clean = False
        self.collector_exit_successful = False
        self.rows_seen = 0
        self.feed_frames = 0
        self.feed_tx_hash_candidates = 0
        self.untrusted_qualification_claims = 0
        self.capture_clock_verified = False
        self.feed_host: str | None = None
        self.max_source_mono_ns: int | None = None
        self.duplicate_log_observations = 0

    def consume(self, line_index: int, doc: dict[str, Any]) -> None:
        self.rows_seen += 1
        kind_top = doc.get("kind")
        if kind_top == "summary":
            self.summary_seen = True
            summary_result = doc.get("result")
            self.summary_clean = (
                doc.get("input_closed") is True
                and isinstance(summary_result, dict)
                and summary_result.get("early_pipe_close") is False
            )
        elif kind_top == "collector_exit":
            self.collector_exit_successful = doc.get("successful") is True
        if kind_top in ("simulation_result", "prediction", "prediction_result") and doc.get("qualified") is True:
            self.untrusted_qualification_claims += 1

        record = _collector_record(doc)
        kind = record.get("kind")
        mono = _int_time(record)
        if mono is not None and kind in ("start", "channels_ready", "feed", "logs", "head", "end"):
            self.max_source_mono_ns = max(self.max_source_mono_ns or mono, mono)
        if kind == "start":
            self.feed_host = record.get("feed_host") if isinstance(record.get("feed_host"), str) else self.feed_host
            self.capture_clock_verified = (
                record.get("clock_implementation") == "clock_gettime(CLOCK_MONOTONIC)"
            )
        elif kind == "channels_ready":
            self.ready_mono_ns = mono
        elif kind == "end":
            self.end_mono_ns = mono
            self.end_status = record.get("status") if isinstance(record.get("status"), str) else None
        elif kind == "feed":
            self._feed(line_index, record, mono)
        elif kind == "logs":
            self._log(line_index, record, mono)

    def _feed(self, line_index: int, record: dict[str, Any], mono: int | None) -> None:
        self.feed_frames += 1
        try:
            raw = _json_obj(record.get("raw"), f"feed line {line_index} raw")
            messages = raw.get("messages")
            if not isinstance(messages, list):
                return  # confirmation/control frames are not signed transaction messages
            for msg in messages:
                if not isinstance(msg, dict):
                    continue
                seq = msg.get("sequenceNumber")
                inner = msg.get("message", {}).get("message", {})
                header = inner.get("header", {}) if isinstance(inner, dict) else {}
                if not isinstance(header, dict) or header.get("kind") != 3:
                    continue
                l2_msg = inner.get("l2Msg")
                if not isinstance(l2_msg, str) or not isinstance(seq, int) or isinstance(seq, bool):
                    self.decode_errors.append({"line": line_index, "sequence": seq, "error": "missing L2 payload or sequence"})
                    continue
                txs, unsupported, _kinds = fast_extract_feed_txs(l2_msg, seq)
                for item in unsupported:
                    self.unsupported[item["reason"]] += 1
                for tx_hash, ordinal, raw_tx, tx_type in txs:
                    self.feed_tx_hash_candidates += 1
                    previous = self.feed_tx.get(tx_hash)
                    candidate = {"mono_ns": mono, "sequence": seq, "ordinal": ordinal, "type": tx_type,
                                 "raw_tx_bytes": len(raw_tx)}
                    if previous is None or (mono is not None and (previous["mono_ns"] is None or mono < previous["mono_ns"])):
                        self.feed_tx[tx_hash] = candidate
        except Exception as exc:
            self.decode_errors.append({"line": line_index, "error": str(exc)})

    def _log(self, line_index: int, record: dict[str, Any], mono: int | None) -> None:
        self.log_rows_seen += 1
        try:
            raw = _json_obj(record.get("raw"), f"logs line {line_index} raw")
            log = raw.get("params", {}).get("result")
            if not isinstance(log, dict):
                # Accept the older T002 direct-log schema.
                log = raw if isinstance(raw.get("topics"), list) else None
            if not isinstance(log, dict):
                raise ValueError("missing params.result log object")
            block_hash = log.get("blockHash")
            tx_hash = log.get("transactionHash")
            log_index = log.get("logIndex")
            if not all(isinstance(x, str) and x for x in (block_hash, tx_hash, log_index)):
                raise ValueError("log identity lacks blockHash/transactionHash/logIndex")
            key = (block_hash.lower(), tx_hash.lower(), log_index.lower())
            pool_type, pool_key, topic0, event_type = _topic_pool_type(log)
            removed = bool(log.get("removed"))
            item = {
                "block_number": log.get("blockNumber", record.get("block")),
                "block_hash": block_hash.lower(),
                "tx_hash": tx_hash.lower(),
                "log_index": log_index.lower(),
                "pool_type": pool_type,
                "pool_key": pool_key,
                "address": log.get("address"),
                "topic0": topic0,
                "event_type": event_type,
                "removed": removed,
                "mono_ns": mono,
            }
            previous = self.logs.get(key)
            if previous is None:
                self.logs[key] = item
            else:
                self.duplicate_log_observations += 1
                if removed:
                    previous["removed"] = True
                    previous["removed_mono_ns"] = mono
        except Exception as exc:
            self.decode_errors.append({"line": line_index, "error": str(exc)})

    def result(self, *, source_sha256: str, source_size: int, mode: str, immutable: bool) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        start = self.ready_mono_ns
        end = self.end_mono_ns
        active = []
        excluded = Counter()
        for log in self.logs.values():
            if log["removed"]:
                excluded["removed"] += 1
                continue
            if start is None:
                excluded["channels_ready_missing"] += 1
                continue
            mono = log["mono_ns"]
            if mono is not None and mono < start:
                excluded["before_channels_ready"] += 1
                continue
            if end is not None and mono is not None and mono > end:
                excluded["after_capture_end"] += 1
                continue
            active.append(log)

        by_type: dict[str, dict[str, Any]] = {}
        event_deltas: dict[str, list[float]] = defaultdict(list)
        event_rows = []
        for log in active:
            feed = self.feed_tx.get(log["tx_hash"])
            feed_mono = feed.get("mono_ns") if feed else None
            delta_ms = None
            if self.capture_clock_verified and feed_mono is not None and log["mono_ns"] is not None:
                delta_ms = (log["mono_ns"] - feed_mono) / 1_000_000
                event_deltas[log["pool_type"]].append(delta_ms)
                event_deltas["ALL"].append(delta_ms)
            row = {
                **log,
                "feed_matched_by_tx_hash": feed is not None,
                "feed_sequence": feed.get("sequence") if feed else None,
                "feed_mono_ns": feed_mono,
                "feed_to_log_delta_ms": delta_ms,
                "timing_source": "collector_source_mono_ns" if delta_ms is not None else None,
                "is_prediction_net": False,
            }
            event_rows.append(row)

        type_names = sorted({log["pool_type"] for log in active})
        for type_name in type_names:
            rows = [x for x in active if x["pool_type"] == type_name]
            txs = {x["tx_hash"] for x in rows}
            matched_txs = txs & self.feed_tx.keys()
            by_type[type_name] = {
                "trigger_log_denominator": len(rows),
                "unique_trigger_tx_denominator": len(txs),
                "feed_hash_matched_logs": sum(x["tx_hash"] in self.feed_tx for x in rows),
                "feed_hash_matched_unique_txs": len(matched_txs),
                "feed_hash_gap_unique_txs": len(txs - self.feed_tx.keys()),
                "feed_to_log_delta_ms": _stat(event_deltas[type_name]),
                "qualified_prediction_count": 0,
                "actual_pool_hit_rate": None,
                "actual_net_ms": None,
                "prediction_status": "UNKNOWN",
                "prediction_reason": "no library-authenticated qualified prediction records in capture",
            }

        all_txs = {x["tx_hash"] for x in active}
        matched_unique = all_txs & self.feed_tx.keys()
        all_nonremoved = [x for x in self.logs.values() if not x["removed"]]
        eligible_complete = (
            mode == "gzip-complete"
            and self.end_status == "COMPLETED"
            and self.summary_seen
            and self.summary_clean
            and self.collector_exit_successful
            and start is not None
            and end is not None
        )
        completeness = "COMPLETE" if eligible_complete else "PARTIAL"
        window_seconds = (end - start) / 1e9 if start is not None and end is not None and end >= start else None
        if start is None:
            observed_window = "NO_CHANNELS_READY_MARKER"
        elif end is not None:
            observed_window = "READY_TO_END_MARKER"
        else:
            observed_window = "READY_TO_OBSERVED_TAIL_PREFIX"
        observed_duration = (
            (self.max_source_mono_ns - start) / 1e9
            if start is not None and self.max_source_mono_ns is not None and self.max_source_mono_ns >= start
            else None
        )
        result = {
            "schema": "feed_shadow_live.capture_timing.v1",
            "source_mode": mode,
            "source_immutable_asserted": immutable,
            "source_sha256": source_sha256,
            "source_size_bytes": source_size,
            "rows_seen": self.rows_seen,
            "completeness": completeness,
            "completion_reason": "gzip EOF+COMPLETED end+clean summary+successful collector exit+ready/end timestamps" if eligible_complete else "prefix/partial or missing required completion markers",
            "capture_end_status": self.end_status,
            "channels_ready_mono_ns": start,
            "capture_end_mono_ns": end,
            "observed_window": observed_window,
            "observed_window_seconds": window_seconds,
            "observed_ready_to_tail_seconds": observed_duration,
            "observed_tail_mono_ns": self.max_source_mono_ns,
            "feed_host": self.feed_host,
            "clock_verified": self.capture_clock_verified,
            "feed_frames": self.feed_frames,
            "feed_tx_hash_candidates_encountered": self.feed_tx_hash_candidates,
            "feed_unique_tx_hash_candidates": len(self.feed_tx),
            "log_callback_rows_seen": self.log_rows_seen,
            "unique_log_identities_seen": len(self.logs),
            "unique_nonremoved_log_identities_seen": len(all_nonremoved),
            "unique_nonremoved_trigger_tx_hashes_seen": len({x["tx_hash"] for x in all_nonremoved}),
            "trigger_log_denominator": len(active),
            "unique_trigger_tx_denominator": len(all_txs),
            "feed_hash_matched_trigger_logs": sum(x["tx_hash"] in self.feed_tx for x in active),
            "feed_hash_matched_unique_trigger_txs": len(matched_unique),
            "feed_hash_gap_unique_trigger_txs": len(all_txs - self.feed_tx.keys()),
            "removed_unique_logs_excluded": excluded.get("removed", 0),
            "duplicate_log_observations": self.duplicate_log_observations,
            "excluded_events": dict(excluded),
            "pool_type_denominators": by_type,
            "feed_to_log_delta_ms": _stat(event_deltas["ALL"]),
            "feed_to_log_delta_interpretation": "log collector arrival mono_ns minus earliest matching feed transaction collector arrival mono_ns; gross observer interval, not prediction lead or NET",
            "timing_delta_status": "AVAILABLE" if self.capture_clock_verified else "UNKNOWN_CLOCK_PROVENANCE",
            "decode_errors": self.decode_errors,
            "unsupported_feed_leaves": dict(self.unsupported),
            "qualified_prediction_count": 0,
            "untrusted_qualified_claims_ignored": self.untrusted_qualification_claims,
            "qualified_hitrate": None,
            "qualified_net_ms": None,
            "qualified_prediction_metrics_status": "UNKNOWN",
            "qualified_prediction_metrics_reason": "capture contains no library-authenticated qualification provenance; observer feed/log timing cannot be treated as a prediction or NET",
        }
        return result, event_rows


def analyze_capture(path: Path, out_dir: Path, *, mode: str, immutable_prefix: bool = False) -> dict[str, Any]:
    if mode not in ("gzip-complete", "immutable-prefix"):
        raise CaptureError("mode must be gzip-complete or immutable-prefix")
    if mode == "immutable-prefix" and not immutable_prefix:
        raise CaptureError("JSONL input requires explicit --immutable-prefix acknowledgment")
    if mode == "gzip-complete" and path.suffix != ".gz":
        raise CaptureError("gzip-complete mode requires a .gz source")
    if mode == "immutable-prefix" and path.suffix == ".gz":
        raise CaptureError("gzip input cannot be declared immutable-prefix; use a frozen JSONL snapshot")
    initial_sha = sha256_file(path)
    initial_size = path.stat().st_size
    analyzer = CaptureAnalyzer()
    for line_no, doc in _rows(path, mode):
        analyzer.consume(line_no, doc)
    final_sha = sha256_file(path)
    if initial_sha != final_sha or initial_size != path.stat().st_size:
        raise CaptureError("source changed during analysis; output not written")
    result, event_rows = analyzer.result(
        source_sha256=initial_sha,
        source_size=initial_size,
        mode=mode,
        immutable=immutable_prefix,
    )
    result["source_path"] = str(path.resolve())
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "result.json").write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    with (out_dir / "trigger_events.jsonl").open("w", encoding="utf-8") as stream:
        for row in event_rows:
            stream.write(json.dumps(row, sort_keys=True) + "\n")
    print(json.dumps(result, sort_keys=True))
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True, type=Path)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--gzip-complete", action="store_true", help="Require fully validated gzip EOF; COMPLETE additionally requires COMPLETED/end/summary markers")
    group.add_argument("--immutable-prefix", action="store_true", help="Caller asserts this frozen JSONL is an immutable partial prefix")
    parser.add_argument("--out-dir", type=Path, default=Path(__file__).resolve().parents[2].parent / "mev-bot-artifacts/ops/t2/feed/T007-live-logs/timing")
    args = parser.parse_args(argv)
    mode = "gzip-complete" if args.gzip_complete else "immutable-prefix"
    try:
        analyze_capture(args.input, args.out_dir, mode=mode, immutable_prefix=args.immutable_prefix)
    except CaptureError as exc:
        print(json.dumps({"status": "INPUT_REJECTED", "reason": str(exc)}), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
