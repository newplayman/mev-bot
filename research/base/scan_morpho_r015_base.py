"""Bounded 30-day Base Morpho Blue Liquidate scan through the shared RpcPool."""
from __future__ import annotations

import hashlib
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from rpc_pool import RpcCallError, RpcPool  # noqa: E402


DATA = Path("/Volumes/My Passport/Local-Migrations/base-research-data/T-004/BASE-r015")
ADDRESS = "0xbbbbbbbbbb9cc5e90e3b3af64bdaf62c37eeffcb"
TOPIC0 = "0xa4946ede45d0c6f06a0f5ce92c9ad3b4751452d2fe0e25010783bcab57a67e41"
SPAN = 5000
WINDOW_SECONDS = 30 * 24 * 60 * 60
MAX_BEGIN = 2000
MAX_BYTES = 300 * 1024 * 1024


def iso(ts: int) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).isoformat().replace("+00:00", "Z")


def save_json(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2), encoding="utf-8")


def main() -> int:
    DATA.mkdir(parents=True, exist_ok=True)
    for name in ("raw/segments", "meta", "checkpoint"):
        (DATA / name).mkdir(parents=True, exist_ok=True)
    pool = RpcPool.from_env(start_rps=0.5)
    endpoint = next(e for e in pool.endpoints if e.alias == "base_publicnode" and e.chain == "base")
    health = pool.health_check(endpoint)
    header_endpoint = next(e for e in pool.endpoints if e.alias == "base_public" and e.chain == "base")
    header_health = pool.health_check(header_endpoint)
    result: dict[str, object] = {
        "started_utc": datetime.now(timezone.utc).isoformat(),
        "scope": "Base Morpho Blue Liquidate, one public RPC endpoint, 30-day finalized-head window",
        "provider": endpoint.alias,
        "header_provider": header_endpoint.alias,
        "address": ADDRESS,
        "topic0": TOPIC0,
        "span": SPAN,
        "health": health,
        "header_health": header_health,
        "alchemy_used": False,
        "segments": [],
        "consecutive_failures": 0,
        "raw_bytes": 0,
    }
    if not health.get("ok") or not header_health.get("ok"):
        result["stop_reason"] = "public_pool_health_failed"
        save_json(DATA / "checkpoint/base_30d_scan.json", result)
        print("scan_stop=public_health_failed")
        pool.close()
        return 2

    # Freeze at the lower of two healthy public heads so header-boundary and logs share a common cut.
    head = min(int(health["head"]), int(header_health["head"]))
    head_meta = pool.call_with_meta("base", "eth_getBlockByNumber", [hex(head), False],
                                    endpoint_alias=header_endpoint.alias, retries=0, timeout=15)
    head_block = head_meta["result"]
    head_ts = int(head_block["timestamp"], 16)
    target_ts = head_ts - WINDOW_SECONDS
    start_probe = {"request_id": head_meta["request_id"], "attempt_id": head_meta["attempt_id"],
                   "block": head, "timestamp": head_ts, "utc": iso(head_ts)}
    (DATA / "meta/time_boundary_probes.jsonl").open("a", encoding="utf-8").write(json.dumps(start_probe) + "\n")

    distance = 1_500_000
    low = max(0, head - distance)
    while True:
        low_meta = pool.call_with_meta("base", "eth_getBlockByNumber", [hex(low), False],
                                       endpoint_alias=header_endpoint.alias, retries=0, timeout=15)
        low_block = low_meta["result"]
        low_ts = int(low_block["timestamp"], 16)
        probe = {"request_id": low_meta["request_id"], "attempt_id": low_meta["attempt_id"],
                 "block": low, "timestamp": low_ts, "utc": iso(low_ts)}
        (DATA / "meta/time_boundary_probes.jsonl").open("a", encoding="utf-8").write(json.dumps(probe) + "\n")
        if low_ts <= target_ts:
            break
        distance *= 2
        low = max(0, head - distance)
        if low == 0:
            raise RuntimeError("unable to bracket the 30-day boundary")

    high = head
    while high - low > 1:
        mid = (low + high) // 2
        meta = pool.call_with_meta("base", "eth_getBlockByNumber", [hex(mid), False],
                                   endpoint_alias=header_endpoint.alias, retries=0, timeout=15)
        block = meta["result"]
        ts = int(block["timestamp"], 16)
        probe = {"request_id": meta["request_id"], "attempt_id": meta["attempt_id"],
                 "block": mid, "timestamp": ts, "utc": iso(ts)}
        (DATA / "meta/time_boundary_probes.jsonl").open("a", encoding="utf-8").write(json.dumps(probe) + "\n")
        if ts >= target_ts:
            high = mid
        else:
            low = mid

    start_block = high
    start_meta = pool.call_with_meta("base", "eth_getBlockByNumber", [hex(start_block), False],
                                     endpoint_alias=header_endpoint.alias, retries=0, timeout=15)
    start_ts = int(start_meta["result"]["timestamp"], 16)
    first_before = pool.call_with_meta("base", "eth_getBlockByNumber", [hex(start_block - 1), False],
                                       endpoint_alias=header_endpoint.alias, retries=0, timeout=15)
    before_ts = int(first_before["result"]["timestamp"], 16)
    boundaries = {"head_block": head, "head_timestamp": head_ts, "head_utc": iso(head_ts),
                  "target_timestamp": target_ts, "target_utc": iso(target_ts),
                  "start_block": start_block, "start_timestamp": start_ts, "start_utc": iso(start_ts),
                  "previous_block_timestamp": before_ts, "previous_block_utc": iso(before_ts),
                  "block_lookup_request_id": start_meta["request_id"],
                  "previous_block_request_id": first_before["request_id"],
                  "end_block_request_id": head_meta["request_id"]}
    save_json(DATA / "meta/window_boundaries.json", boundaries)
    result.update({"head_block": head, "head_utc": iso(head_ts), "window_start_block": start_block,
                   "window_start_utc": iso(start_ts), "window_end_block": head,
                   "window_end_utc": iso(head_ts), "window_target_utc": iso(target_ts)})

    total_segments = (head - start_block + SPAN) // SPAN
    result["planned_segments"] = total_segments
    rows: list[dict[str, object]] = []
    log_calls = 0
    total_bytes = 0
    first = start_block
    segment_no = 0
    while first <= head:
        last = min(head, first + SPAN - 1)
        segment_no += 1
        params = [{"address": ADDRESS, "fromBlock": hex(first), "toBlock": hex(last), "topics": [TOPIC0]}]
        row: dict[str, object] = {"segment": segment_no, "from_block": first, "to_block": last,
                                  "span": last - first + 1, "started_utc": datetime.now(timezone.utc).isoformat()}
        log_calls += 1
        try:
            meta = pool.call_with_meta("base", "eth_getLogs", params, retries=0, timeout=20)
            logs = meta.get("result")
            if not isinstance(logs, list):
                raise ValueError("eth_getLogs result is not an array")
            raw_path = DATA / "raw/segments" / f"liquidate_{segment_no:04d}_{first}_{last}.json"
            raw_text = json.dumps(logs, separators=(",", ":"))
            raw_path.write_text(raw_text, encoding="utf-8")
            raw_bytes = raw_path.stat().st_size
            total_bytes += raw_bytes
            row.update({"status": "ok", "provider": meta.get("provider"),
                        "request_id": meta.get("request_id"), "attempt_id": meta.get("attempt_id"),
                        "count": len(logs), "raw_file": str(raw_path), "raw_bytes": raw_bytes,
                        "sha256": hashlib.sha256(raw_text.encode()).hexdigest()})
            result["consecutive_failures"] = 0
        except Exception as exc:
            row.update({"status": "error", "error_type": type(exc).__name__})
            result["consecutive_failures"] = int(result["consecutive_failures"]) + 1
        row["ended_utc"] = datetime.now(timezone.utc).isoformat()
        rows.append(row)
        result["segments"] = rows
        result["raw_bytes"] = total_bytes
        result["completed_segments"] = segment_no
        result["completed_through_block"] = last
        result["next_block"] = last + 1
        result["eth_getlogs_call_invocations"] = log_calls
        result["updated_utc"] = datetime.now(timezone.utc).isoformat()
        save_json(DATA / "checkpoint/base_30d_scan.json", result)
        with (DATA / "meta/segments.jsonl").open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(row, separators=(",", ":")) + "\n")
        first = last + 1
        if segment_no % 10 == 0 or row["status"] != "ok":
            print(json.dumps({"completed": segment_no, "planned": total_segments,
                              "through": last, "logs_in_last": row.get("count"),
                              "status": row["status"], "log_calls": log_calls,
                              "bytes": total_bytes, "consecutive_failures": result["consecutive_failures"]}), flush=True)
        if row["status"] != "ok" and int(result["consecutive_failures"]) >= 3:
            result["stop_reason"] = "three_consecutive_pool_failures"
            break
        if log_calls >= MAX_BEGIN or total_bytes >= MAX_BYTES:
            result["stop_reason"] = "budget_limit"
            break
    if first > head:
        result["complete"] = True
        result["stop_reason"] = "window_complete"
    result["ended_utc"] = datetime.now(timezone.utc).isoformat()
    save_json(DATA / "checkpoint/base_30d_scan.json", result)
    print(json.dumps({"final": True, "complete": result.get("complete", False),
                      "stop_reason": result.get("stop_reason"), "completed_segments": segment_no,
                      "planned_segments": total_segments, "log_calls": log_calls,
                      "raw_bytes": total_bytes, "events": sum(int(x.get("count", 0)) for x in rows),
                      "window_start": start_block, "window_end": head,
                      "window_utc": [iso(start_ts), iso(head_ts)], "ended_utc": result["ended_utc"]}), flush=True)
    pool.close()
    return 0 if result.get("complete") else 1


if __name__ == "__main__":
    raise SystemExit(main())
