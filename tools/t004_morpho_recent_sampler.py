#!/usr/bin/env python3
"""Bounded, read-only recent Morpho Blue liquidation sampler for Base."""
from __future__ import annotations

import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from research.base.rpc_pool import RpcCallError, RpcPool  # noqa: E402

DATA = Path("/Volumes/My Passport/Local-Migrations/base-research-data/T-004")
LEDGER = Path("/Volumes/My Passport/Local-Migrations/base-research-data/shared/base_rpc_requests_20261008T1820.json")
MORPHO = "0xbbbbbbbbbb9cc5e90e3b3af64bdaf62c37eeffcb"
LIQUIDATE = "0xa4946ede45d0c6f06a0f5ce92c9ad3b4751452d2fe0e25010783bcab57a67e41"
INTERVAL = 300
MAX_ROUNDS = 60
MAX_REQUESTS = 500
PRIOR_REQUESTS_UPPER_BOUND = 64
REQUEST_RESERVE = 10
ROUND_REQUEST_ENVELOPE = 4
MAX_DATA_BYTES = 100 * 1024 * 1024
DEADLINE = datetime.fromisoformat("2026-10-09T01:00:00+00:00")


def utc() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def append(path: Path, row: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(row, sort_keys=True) + "\n")


def existing_keys() -> set[str]:
    keys: set[str] = set()
    old = DATA / "raw/recent_1000_logs.json"
    if old.exists():
        for row in json.loads(old.read_text(encoding="utf-8")):
            keys.add(f"{row.get('transactionHash')}:{row.get('logIndex')}")
    path = DATA / "raw/morpho_liquidations.jsonl"
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                row = json.loads(line)
                keys.add(f"{row.get('transactionHash')}:{row.get('logIndex')}")
    return keys


def count_bytes(path: Path) -> int:
    return sum(p.stat().st_size for p in path.rglob("*") if p.is_file()) if path.exists() else 0


def encoded_rows_size(rows: list[dict]) -> int:
    return sum(len((json.dumps(row, sort_keys=True) + "\n").encode("utf-8")) for row in rows)


def data_fits(directory_bytes: int, rows: list[dict], limit: int = MAX_DATA_BYTES) -> bool:
    return directory_bytes + encoded_rows_size(rows) <= limit


def count_begin_ids(rows: list[dict], started_utc: str) -> int:
    found: set[str] = set()
    started = datetime.fromisoformat(started_utc.replace("Z", "+00:00"))
    for row in rows:
        if row.get("outcome") != "begin" or row.get("provider") != "base_publicnode":
            continue
        stamp = row.get("utc")
        request_id = row.get("request_id")
        if not stamp or not request_id:
            continue
        when = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
        if when >= started:
            found.add(request_id)
    return len(found)


def ledger_begin_ids_since(started_utc: str) -> int:
    events = LEDGER.with_suffix(".jsonl")
    if not events.exists():
        raise FileNotFoundError("shared_request_event_ledger_missing")
    rows = []
    with events.open(encoding="utf-8") as stream:
        for line in stream:
            if line.strip():
                rows.append(json.loads(line))
    return count_begin_ids(rows, started_utc)


def original_start_utc() -> str:
    path = DATA / "meta/morpho_recent_runs.jsonl"
    starts = []
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                row = json.loads(line)
                if row.get("started_utc"):
                    starts.append(row["started_utc"])
    if not starts:
        raise RuntimeError("original_sampler_start_missing")
    return starts[0]


def prior_round_count() -> int:
    paths = [DATA / "meta/morpho_recent_polls.jsonl", DATA / "gaps/morpho_recent_gaps.jsonl"]
    rounds = []
    for path in paths:
        if path.exists():
            for line in path.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    row = json.loads(line)
                    if isinstance(row.get("round"), int):
                        rounds.append(row["round"])
    return max(rounds, default=0)


def finish(pool: RpcPool, reason: str, rounds: int, txs: set[str], failures: int,
           last_head: int | None) -> None:
    state = {"updated_utc": utc(), "pid": os.getpid(), "reason": reason,
             "rounds": rounds, "unique_tx_count_including_seed": len(txs),
             "consecutive_failures": failures, "last_head": last_head,
             "deadline_utc": DEADLINE.isoformat()}
    path = DATA / "checkpoint/morpho_recent_checkpoint.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)
    append(DATA / "meta/morpho_recent_runs.jsonl", {**state, "finished": True})
    pool.close()
    print(json.dumps(state, sort_keys=True), flush=True)


def main() -> None:
    DATA.mkdir(parents=True, exist_ok=True)
    pool = RpcPool.from_env(ledger_path=LEDGER, start_rps=0.5)
    keys = existing_keys()
    txs = {key.split(":", 1)[0] for key in keys if key and not key.startswith("None")}
    failures = 0
    last_head = None
    started = utc()
    cumulative_rounds = prior_round_count()
    origin = original_start_utc()
    base_requests = ledger_begin_ids_since(origin)
    append(DATA / "meta/morpho_recent_runs.jsonl", {
        "started_utc": started, "pid": os.getpid(), "deadline_utc": DEADLINE.isoformat(),
        "interval_seconds": INTERVAL, "max_rounds": MAX_ROUNDS,
        "max_requests": MAX_REQUESTS, "seed_unique_tx_count": len(txs),
        "original_start_utc": origin, "prior_rounds": cumulative_rounds,
        "observed_base_publicnode_begin_ids_since_origin": base_requests,
        "prior_requests_upper_bound": PRIOR_REQUESTS_UPPER_BOUND,
        "provider": "base_publicnode", "span_blocks": 1000,
    })
    print(json.dumps({"started_utc": started, "pid": os.getpid(), "seed_unique_tx_count": len(txs),
                      "original_start_utc": origin, "prior_rounds": cumulative_rounds,
                      "observed_base_publicnode_begin_ids_since_origin": base_requests,
                      "prior_requests_upper_bound": PRIOR_REQUESTS_UPPER_BOUND}, sort_keys=True), flush=True)
    active = {"updated_utc": utc(), "pid": os.getpid(), "running": True,
              "rounds": cumulative_rounds, "unique_tx_count_including_seed": len(txs),
              "consecutive_failures": 0, "last_head": None,
              "deadline_utc": DEADLINE.isoformat(), "reason": "sampling_active",
              "original_start_utc": origin,
              "observed_base_publicnode_begin_ids_since_origin": base_requests,
              "prior_requests_upper_bound": PRIOR_REQUESTS_UPPER_BOUND}
    checkpoint = DATA / "checkpoint/morpho_recent_checkpoint.json"
    checkpoint.parent.mkdir(parents=True, exist_ok=True)
    checkpoint.write_text(json.dumps(active, indent=2) + "\n", encoding="utf-8")

    for round_no in range(cumulative_rounds + 1, MAX_ROUNDS + 1):
        cycle_started = time.monotonic()
        observed = utc()
        if datetime.now(timezone.utc) >= DEADLINE:
            finish(pool, "deadline", round_no - 1, txs, failures, last_head)
            return
        try:
            base_requests = ledger_begin_ids_since(origin)
        except Exception:
            finish(pool, "request_ledger_unavailable", round_no - 1, txs, failures, last_head)
            return
        budget_used = base_requests + PRIOR_REQUESTS_UPPER_BOUND
        if MAX_REQUESTS - budget_used < REQUEST_RESERVE + ROUND_REQUEST_ENVELOPE:
            finish(pool, "request_budget", round_no - 1, txs, failures, last_head)
            return
        try:
            head = pool.call("base", "eth_blockNumber", [], timeout=8, retries=0,
                             endpoint_alias="base_publicnode", return_meta=True)
            last_head = int(head["result"], 16)
            lo = max(0, last_head - 999)
            result = pool.call("base", "eth_getLogs", [{"address": MORPHO,
                "topics": [LIQUIDATE], "fromBlock": hex(lo), "toBlock": hex(last_head)}],
                timeout=12, retries=0, endpoint_alias="base_publicnode", return_meta=True)
            logs = result["result"]
            if not isinstance(logs, list):
                raise ValueError("unexpected_logs_result")
            new_logs = []
            for log in logs:
                key = f"{log.get('transactionHash')}:{log.get('logIndex')}"
                if key not in keys:
                    new_logs.append(log)
            if not data_fits(count_bytes(DATA), new_logs):
                finish(pool, "data_budget", round_no - 1, txs, failures, last_head)
                return
            raw_path = DATA / "raw/morpho_liquidations.jsonl"
            for log in new_logs:
                append(raw_path, log)
                keys.add(f"{log.get('transactionHash')}:{log.get('logIndex')}")
                if log.get("transactionHash"):
                    txs.add(log["transactionHash"])
            poll = {"observed_utc": observed, "round": round_no, "provider_head": head.get("provider"),
                    "head_request_id": head.get("request_id"), "head_attempt_id": head.get("attempt_id"),
                    "head": last_head, "from_block": lo, "to_block": last_head,
                    "span": last_head - lo + 1, "logs_provider": result.get("provider"),
                    "logs_request_id": result.get("request_id"), "logs_attempt_id": result.get("attempt_id"),
                    "result_logs": len(logs), "new_unique_logs": len(new_logs),
                    "new_tx_count": len({x.get("transactionHash") for x in new_logs}),
                    "unique_tx_count_including_seed": len(txs), "status": "ok"}
            append(DATA / "meta/morpho_recent_polls.jsonl", poll)
            failures = 0
            print(json.dumps({"round": round_no, "head": last_head, "from": lo,
                              "logs": len(logs), "new_logs": len(new_logs),
                              "unique_tx": len(txs), "request_ids": [head.get("request_id"), result.get("request_id")]}, sort_keys=True), flush=True)
            if len(txs) >= 20:
                finish(pool, "20_unique_transactions", round_no, txs, failures, last_head)
                return
        except RpcCallError as exc:
            failures += 1
            reason = str(exc).split("(", 1)[-1].split(")", 1)[0]
            append(DATA / "gaps/morpho_recent_gaps.jsonl", {
                "observed_utc": observed, "round": round_no,
                "last_head": last_head, "failure_count": failures,
                "error_class": "RpcCallError", "reason_code": reason,
            })
            print(json.dumps({"round": round_no, "status": "failed", "failure_count": failures,
                              "reason_code": reason}, sort_keys=True), flush=True)
            if failures >= 3:
                finish(pool, "three_consecutive_failures", round_no, txs, failures, last_head)
                return
        except Exception as exc:
            failures += 1
            append(DATA / "gaps/morpho_recent_gaps.jsonl", {
                "observed_utc": observed, "round": round_no, "last_head": last_head,
                "failure_count": failures, "error_class": type(exc).__name__,
            })
            print(json.dumps({"round": round_no, "status": "failed",
                              "failure_count": failures, "error_class": type(exc).__name__}, sort_keys=True), flush=True)
            if failures >= 3:
                finish(pool, "three_consecutive_failures", round_no, txs, failures, last_head)
                return
        delay = max(0, INTERVAL - (time.monotonic() - cycle_started))
        if datetime.now(timezone.utc).timestamp() + delay >= DEADLINE.timestamp():
            finish(pool, "deadline_before_next_poll", round_no, txs, failures, last_head)
            return
        time.sleep(delay)
    finish(pool, "max_rounds", MAX_ROUNDS, txs, failures, last_head)


if __name__ == "__main__":
    main()
