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
    explicit_requests = 0
    started = utc()
    append(DATA / "meta/morpho_recent_runs.jsonl", {
        "started_utc": started, "pid": os.getpid(), "deadline_utc": DEADLINE.isoformat(),
        "interval_seconds": INTERVAL, "max_rounds": MAX_ROUNDS,
        "max_requests": MAX_REQUESTS, "seed_unique_tx_count": len(txs),
        "provider": "base_publicnode", "span_blocks": 1000,
    })
    print(json.dumps({"started_utc": started, "pid": os.getpid(), "seed_unique_tx_count": len(txs)}, sort_keys=True), flush=True)

    for round_no in range(1, MAX_ROUNDS + 1):
        cycle_started = time.monotonic()
        observed = utc()
        if datetime.now(timezone.utc) >= DEADLINE:
            finish(pool, "deadline", round_no - 1, txs, failures, last_head)
            return
        if explicit_requests + 2 > MAX_REQUESTS:
            finish(pool, "request_budget", round_no - 1, txs, failures, last_head)
            return
        try:
            head = pool.call("base", "eth_blockNumber", [], timeout=8, retries=0,
                             endpoint_alias="base_publicnode", return_meta=True)
            explicit_requests += 1
            last_head = int(head["result"], 16)
            lo = max(0, last_head - 999)
            result = pool.call("base", "eth_getLogs", [{"address": MORPHO,
                "topics": [LIQUIDATE], "fromBlock": hex(lo), "toBlock": hex(last_head)}],
                timeout=12, retries=0, endpoint_alias="base_publicnode", return_meta=True)
            explicit_requests += 1
            logs = result["result"]
            if not isinstance(logs, list):
                raise ValueError("unexpected_logs_result")
            new_logs = []
            for log in logs:
                key = f"{log.get('transactionHash')}:{log.get('logIndex')}"
                if key not in keys:
                    keys.add(key)
                    new_logs.append(log)
                    txs.add(log.get("transactionHash"))
            raw_path = DATA / "raw/morpho_liquidations.jsonl"
            for log in new_logs:
                append(raw_path, log)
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
            explicit_requests += 1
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
