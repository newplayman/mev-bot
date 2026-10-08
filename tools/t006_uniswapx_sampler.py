#!/usr/bin/env python3
"""Bounded passive sampler for UniswapX's public Base Dutch V3 order feed.

Network access is intentionally delegated to the shared RpcPool adapter; this
module only persists and summarizes responses returned by that adapter.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from research.base.rpc_pool import RpcCallError, RpcPool  # noqa: E402

DATA_ROOT = Path("/Volumes/My Passport/Local-Migrations/base-research-data/T-006")
LEDGER_SNAPSHOT = Path("/Volumes/My Passport/Local-Migrations/base-research-data/shared/base_rpc_requests_20261008T1820.json")
ORDER_QUERY = {"orderStatus": "open", "chainId": 8453, "orderType": "Dutch_V3", "limit": 50}
INTERVAL_SECONDS = 30
MAX_GETS = 800
MAX_BYTES = 100 * 1024 * 1024
MAX_CONSECUTIVE_FAILURES = 3
DEADLINE_UTC = "2026-10-09T01:00:00+00:00"


def _canonical(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def _sha(value: Any) -> str:
    return hashlib.sha256(_canonical(value)).hexdigest()


def _append_jsonl(path: Path, obj: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(obj, sort_keys=True, ensure_ascii=False) + "\n")


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _order_observation(order: dict[str, Any]) -> dict[str, Any]:
    cosigner = order.get("cosignerData") if isinstance(order.get("cosignerData"), dict) else {}
    return {
        "order_hash": order.get("orderHash"),
        "status": order.get("orderStatus"),
        "created_at": order.get("createdAt"),
        "exclusive_filler": cosigner.get("exclusiveFiller"),
        "decay_start_block": cosigner.get("decayStartBlock"),
        "decay_start_time": cosigner.get("decayStartTime"),
        "decay_end_time": cosigner.get("decayEndTime"),
        "input": order.get("input"),
        "outputs": order.get("outputs"),
        "tx_hash": order.get("txHash"),
        "fill_block": order.get("fillBlock"),
        "fill_timestamp": order.get("fillTimestamp"),
        "settled_amounts": order.get("settledAmounts"),
    }


def persist_poll(data_root: Path, response: dict[str, Any], *, observed_at: str | None = None) -> dict[str, Any]:
    """Persist one RpcPool return_meta response; identical cached bodies are deduped."""
    observed_at = observed_at or _utc_now()
    body = response.get("body")
    if not isinstance(body, dict) or not isinstance(body.get("orders"), list):
        raise ValueError("unexpected UniswapX orders response schema")
    request_id, attempt_id = response.get("request_id"), response.get("attempt_id")
    if not request_id or not attempt_id:
        raise ValueError("RpcPool request and attempt IDs are required")

    raw_bytes = _canonical(body)
    digest = hashlib.sha256(raw_bytes).hexdigest()
    raw_dir = data_root / "raw"
    raw_dir.mkdir(parents=True, exist_ok=True)
    raw_path = raw_dir / f"{digest}.json"
    if not raw_path.exists():
        raw_path.write_bytes(raw_bytes + b"\n")
    poll_path = data_root / "meta" / "polls.jsonl"
    previous_polls = _read_jsonl(poll_path)
    previous = previous_polls[-1] if previous_polls else {}
    previous_digest = previous.get("response_sha256")
    duplicate = digest == previous_digest

    order_records = []
    if not duplicate:
        for order in body["orders"]:
            if not isinstance(order, dict):
                continue
            obs = _order_observation(order)
            obs_hash = _sha(obs)
            order_records.append({"observation": obs, "observation_sha256": obs_hash})
            _append_jsonl(data_root / "meta" / "orders.jsonl", {
                "observed_at": observed_at, "response_sha256": digest,
                "observation": obs, "observation_sha256": obs_hash,
            })

    current_hashes = (list(previous.get("order_hashes", [])) if duplicate else
                      sorted({r["observation"].get("order_hash") for r in order_records if r["observation"].get("order_hash")}))
    previous_hashes = set(previous.get("order_hashes", []))
    missing = sorted(previous_hashes - set(current_hashes)) if previous and not duplicate else []
    new_hashes = sorted(set(current_hashes) - previous_hashes) if previous and not duplicate else (current_hashes if not previous else [])
    poll = {
        "observed_at": observed_at,
        "provider": response.get("provider"),
        "request_id": request_id,
        "attempt_id": attempt_id,
        "query": ORDER_QUERY,
        "response_sha256": digest,
        "raw_path": str(raw_path),
        "orders_count": len(body["orders"]),
        "response_bytes": len(raw_bytes),
        "same_as_previous_response": duplicate,
        "order_hashes": current_hashes,
        "new_order_hashes": new_hashes,
        "missing_from_open_page_unknown": missing,
        "distinct_order_hashes": len({r["observation"].get("order_hash") for r in order_records if r["observation"].get("order_hash")}),
    }
    _append_jsonl(poll_path, poll)
    if duplicate:
        _append_jsonl(data_root / "gaps" / "observations.jsonl", {
            "observed_at": observed_at, "kind": "identical_cached_response",
            "request_id": request_id, "attempt_id": attempt_id,
            "response_sha256": digest,
        })
    elif missing:
        _append_jsonl(data_root / "gaps" / "observations.jsonl", {
            "observed_at": observed_at, "kind": "previously_open_order_missing_or_terminal_unknown",
            "order_hashes": missing, "request_id": request_id, "attempt_id": attempt_id,
        })
    return poll


def _latest_failed_request(data_root: Path) -> dict[str, str]:
    ledger = LEDGER_SNAPSHOT.with_suffix(".jsonl")
    if not ledger.exists():
        return {}
    with ledger.open("rb") as f:
        f.seek(max(0, ledger.stat().st_size - 256_000))
        lines = f.read().decode("utf-8", errors="ignore").splitlines()
    events = []
    for line in reversed(lines):
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        if row.get("method") == "uniswapx_orders" and row.get("provider") == "uniswapx_base_orders":
            events.append(row)
            if len(events) >= 2:
                break
    if events and events[0].get("outcome") == "error":
        return {key: events[0][key] for key in ("request_id", "attempt_id") if events[0].get(key)}
    return {}


def record_failure(data_root: Path, *, observed_at: str, error: str, consecutive_failures: int,
                   request_meta: dict[str, str] | None = None, reason_code: str | None = None) -> None:
    _append_jsonl(data_root / "gaps" / "observations.jsonl", {
        "observed_at": observed_at, "kind": "request_failure",
        "error_class": error, "consecutive_failures": consecutive_failures,
        "reason_code": reason_code, **(request_meta or {}),
    })


def current_raw_bytes(data_root: Path) -> int:
    return sum(p.stat().st_size for p in (data_root / "raw").glob("*.json")) if (data_root / "raw").exists() else 0


def current_data_bytes(data_root: Path) -> int:
    return sum(p.stat().st_size for p in data_root.rglob("*") if p.is_file()) if data_root.exists() else 0


def existing_get_count(data_root: Path) -> int:
    successes = len(_read_jsonl(data_root / "meta" / "polls.jsonl"))
    failures = sum(row.get("kind") == "request_failure" for row in _read_jsonl(data_root / "gaps" / "observations.jsonl"))
    return successes + failures


def run_sampler(*, fetch: Callable[[], dict[str, Any]], data_root: Path = DATA_ROOT,
                 deadline_utc: str = DEADLINE_UTC, max_gets: int = MAX_GETS,
                 max_bytes: int = MAX_BYTES, interval_seconds: int = INTERVAL_SECONDS,
                 sleep: Callable[[float], None] = time.sleep) -> dict[str, Any]:
    """Bounded polling loop, with injectable fetch/sleep for offline tests."""
    deadline = datetime.fromisoformat(deadline_utc.replace("Z", "+00:00"))
    gets = existing_get_count(data_root)
    failures = 0
    if gets >= max_gets:
        return {"gets": gets, "consecutive_failures": failures, "data_bytes": current_data_bytes(data_root)}
    started = _utc_now()
    _append_jsonl(data_root / "meta" / "runs.jsonl", {
        "started_at": started, "pid": os.getpid(), "deadline_utc": deadline_utc,
        "max_gets": max_gets, "interval_seconds": interval_seconds, "max_bytes": max_bytes,
        "initial_get_count": gets,
    })
    while gets < max_gets and datetime.now(timezone.utc) < deadline:
        if current_data_bytes(data_root) >= max_bytes:
            break
        observed = _utc_now()
        try:
            response = fetch()
            persist_poll(data_root, response, observed_at=observed)
            gets += 1
            failures = 0
        except Exception as exc:  # errors are summarized without URLs/body/keys
            gets += 1
            failures += 1
            message = str(exc)
            match = re.search(r"HTTPError_(403|429)", message)
            reason = f"HTTPError_{match.group(1)}" if match else None
            pause = 300 if reason == "HTTPError_429" else (120 if reason == "HTTPError_403" else interval_seconds)
            record_failure(data_root, observed_at=observed, error=type(exc).__name__,
                           consecutive_failures=failures, request_meta=_latest_failed_request(data_root),
                           reason_code=reason)
            if failures >= MAX_CONSECUTIVE_FAILURES:
                break
            if reason:
                sleep(pause)
        _append_jsonl(data_root / "meta" / "progress.jsonl", {
            "observed_at": _utc_now(), "started_at": started, "gets": gets,
            "consecutive_failures": failures, "data_bytes": current_data_bytes(data_root),
            "max_gets": max_gets, "max_bytes": max_bytes, "deadline_utc": deadline_utc,
        })
        if gets < max_gets and datetime.now(timezone.utc) < deadline:
            sleep(interval_seconds)
    return {"gets": gets, "consecutive_failures": failures, "data_bytes": current_data_bytes(data_root)}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--once", action="store_true", help="one GET only; use after explicit authorization")
    parser.add_argument("--resume", action="store_true", help="continue bounded polling after explicit authorization")
    parser.add_argument("--data-root", type=Path, default=DATA_ROOT)
    parser.add_argument("--ledger-snapshot", type=Path, default=LEDGER_SNAPSHOT)
    args = parser.parse_args()
    if not args.once and not args.resume:
        parser.error("select --once or --resume after root authorization")
    pool = RpcPool.from_env(ledger_path=args.ledger_snapshot)
    # Implemented by the T-005 shared client; no direct HTTP path exists here.
    fetch = lambda: pool.get_uniswapx_orders(return_meta=True)
    if args.once:
        result = persist_poll(args.data_root, fetch())
        print(json.dumps({k: result[k] for k in ("observed_at", "request_id", "attempt_id", "orders_count", "response_bytes", "same_as_previous_response")}))
        return 0
    print(json.dumps({"pid": os.getpid(), "status": "started", "deadline_utc": DEADLINE_UTC,
                      "max_gets": MAX_GETS, "interval_seconds": INTERVAL_SECONDS}), flush=True)
    print(json.dumps(run_sampler(fetch=fetch, data_root=args.data_root)), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
