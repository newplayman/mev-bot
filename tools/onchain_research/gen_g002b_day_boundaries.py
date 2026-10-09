#!/usr/bin/env python3
"""Cache exact RH block headers at UTC midnight boundaries for daily flow reports."""
from __future__ import annotations
import argparse
import datetime as dt
import gzip
import json
from pathlib import Path
from typing import Any, Callable, Dict
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tools.onchain_research.gen_g002b_collect import POOL_DB, RunLock, _make_client, _metadata_rpc, utc_now


def first_block_at_or_after(target_ts: int, lo: int, hi: int, get_timestamp: Callable[[int], int]) -> int:
    """Binary search a monotonic chain timestamp function using real header results."""
    while lo < hi:
        mid = (lo + hi) // 2
        if get_timestamp(mid) < target_ts:
            lo = mid + 1
        else:
            hi = mid
    if get_timestamp(lo) < target_ts:
        raise ValueError("no block in search range reaches target timestamp")
    return lo


def utc_midnights(start_ts: int, end_ts: int) -> list[dt.datetime]:
    start = dt.datetime.fromtimestamp(start_ts, dt.timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    if int(start.timestamp()) < start_ts:
        start += dt.timedelta(days=1)
    end = dt.datetime.fromtimestamp(end_ts, dt.timezone.utc)
    points = []
    while start <= end:
        points.append(start)
        start += dt.timedelta(days=1)
    return points


class BoundaryCache:
    def __init__(self, source_dir: Path, out_dir: Path, resume: bool):
        self.source_dir, self.out_dir = source_dir, out_dir
        frozen = json.loads((source_dir / "window.json").read_text())
        self.window = frozen
        if resume:
            if not (out_dir / "window.json").exists() or json.loads((out_dir / "window.json").read_text()) != frozen:
                raise ValueError("resume requires matching frozen window")
        else:
            out_dir.mkdir(parents=True, exist_ok=False)
            (out_dir / "window.json").write_text(json.dumps(frozen, indent=2) + "\n")
        self.raw_dir = out_dir / "raw"
        self.raw_dir.mkdir(parents=True, exist_ok=True)
        self.manifest = out_dir / "headers.jsonl"
        self.cache: Dict[int, Dict[str, Any]] = {}
        if self.manifest.exists():
            for line in self.manifest.read_text().splitlines():
                if line.strip():
                    row = json.loads(line)
                    if row.get("ok"):
                        self.cache[int(row["block_number"])] = row
        # The official endpoint is tried first for header metadata; Pocket is
        # the fallback. Both use the shared limiter and retain endpoint identity.
        self.clients = {alias: _make_client(alias, POOL_DB) for alias in ("rh_official", "rh_pocket")}

    def header(self, number: int) -> Dict[str, Any]:
        if number in self.cache:
            return self.cache[number]
        params = [hex(number), False]
        attempts = []
        row = None
        for alias in ("rh_official", "rh_pocket"):
            before = set(self.raw_dir.rglob("*.json.gz"))
            request_utc = utc_now()
            try:
                result = _metadata_rpc(self.clients[alias], self.raw_dir, "eth_getBlockByNumber", params)
                block = result.get("result")
                if not isinstance(block, dict) or int(block.get("number", "0x0"), 16) != number:
                    raise ValueError("RPC returned absent or wrong-number block header")
                created = set(self.raw_dir.rglob("*.json.gz")) - before
                raw_file = next(x for x in created if x.parent == self.raw_dir)
                raw_payload = json.loads(gzip.open(raw_file, "rt", encoding="utf-8").read())
                row = {"ok": True, "block_number": number, "timestamp": int(block["timestamp"], 16),
                       "timestamp_utc": dt.datetime.fromtimestamp(int(block["timestamp"], 16), dt.timezone.utc).isoformat(),
                       "endpoint_alias": alias, "method": "eth_getBlockByNumber", "params": params,
                       "request_utc": raw_payload["request_utc"], "response_utc": raw_payload["response_utc"],
                       "raw_path": str(raw_file), "attempts": attempts, "response": result}
                break
            except Exception as exc:
                created = set(self.raw_dir.rglob("*.json.gz")) - before
                attempts.append({"alias": alias, "request_utc": request_utc,
                                 "error": type(exc).__name__ + ":" + str(exc),
                                 "raw_paths": [str(x) for x in created]})
        if row is None:
            row = {"ok": False, "block_number": number, "endpoint_alias": None,
                   "endpoint_aliases_attempted": [x["alias"] for x in attempts],
                   "method": "eth_getBlockByNumber", "params": params, "attempts": attempts,
                   "error": "all configured endpoints failed"}
            with self.manifest.open("a", encoding="utf-8") as stream:
                stream.write(json.dumps(row, separators=(",", ":")) + "\n")
            raise
        with self.manifest.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(row, separators=(",", ":")) + "\n")
        self.cache[number] = row
        return row

    def build(self) -> Dict[str, Any]:
        w = self.window
        lo, hi = int(w["start_block"]), int(w["head_block"])
        targets = utc_midnights(int(w["start_timestamp"]), int(w["head_timestamp"]))
        edges = []
        left = lo
        for point in targets:
            ts = int(point.timestamp())
            block = first_block_at_or_after(ts, left, hi, lambda n: int(self.header(n)["timestamp"]))
            at = self.header(block)
            before = self.header(block - 1) if block > lo else None
            if int(at["timestamp"]) < ts or (before and int(before["timestamp"]) >= ts):
                raise ValueError("boundary header verification failed")
            edges.append({"utc_midnight": point.isoformat(), "target_timestamp": ts,
                          "first_block_at_or_after": block, "header_timestamp": at["timestamp"],
                          "header_timestamp_utc": at["timestamp_utc"],
                          "previous_header": {"block_number": block - 1, "timestamp": before["timestamp"],
                                              "timestamp_utc": before["timestamp_utc"]} if before else None})
            left = block
        ranges = []
        cursor = lo
        day = dt.datetime.fromtimestamp(int(w["start_timestamp"]), dt.timezone.utc).date()
        for edge in edges:
            end_block = edge["first_block_at_or_after"] - 1
            if end_block >= cursor:
                ranges.append({"utc_date": str(day), "from_block": cursor, "to_block": end_block})
            cursor = edge["first_block_at_or_after"]
            day = dt.date.fromisoformat(edge["utc_midnight"][:10])
        if cursor <= hi:
            ranges.append({"utc_date": str(day), "from_block": cursor, "to_block": hi})
        result = {"source_window": w, "basis": "block numbers are partitioned by actual eth_getBlockByNumber timestamps at each UTC midnight; no constant block-time estimate",
                  "boundaries": edges, "daily_block_ranges": ranges,
                  "cached_header_count": len(self.cache)}
        (self.out_dir / "daily_boundaries.json").write_text(json.dumps(result, indent=2) + "\n")
        return result


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--source-run-dir", required=True)
    p.add_argument("--out-dir", required=True)
    p.add_argument("--resume", action="store_true")
    args = p.parse_args()
    out = Path(args.out_dir)
    source = Path(args.source_run_dir)
    if not args.resume:
        out.mkdir(parents=True, exist_ok=False)
        (out / "window.json").write_text((source / "window.json").read_text())
    with RunLock(out):
        result = BoundaryCache(source, out, True).build()
    print(json.dumps({"boundaries": len(result["boundaries"]), "daily_ranges": result["daily_block_ranges"],
                      "cached_headers": result["cached_header_count"]}, sort_keys=True))


if __name__ == "__main__":
    main()
