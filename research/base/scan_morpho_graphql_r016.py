#!/usr/bin/env python3
"""Bounded raw-first Morpho Blue Base liquidation census via RpcPool."""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from research.base.rpc_pool import RpcCallError, RpcPool

DATA_ROOT = Path("/Volumes/My Passport/Local-Migrations/base-research-data/T-004/R016")
DEFAULT_OUT = DATA_ROOT / "official_90d"
LEDGER_EVENTS = Path("/Volumes/My Passport/Local-Migrations/base-research-data/shared/base_rpc_requests_20261008T1820.jsonl")
MAX_API_BEGINS = 400
MAX_RAW_BYTES = 200 * 1024 * 1024
STOP_UTC = datetime(2026, 10, 9, 6, 0, tzinfo=timezone.utc)

QUERY = """query R016BaseLiquidations($first: Int!, $skip: Int!, $where: MarketTransactionFilters!) {
  marketTransactions(first: $first, skip: $skip, orderBy: Timestamp, orderDirection: Desc, where: $where) {
    items {
      chain { id }
      txHash timestamp blockNumber txIndex logIndex type
      user { address }
      market {
        marketId lltv listed
        loanAsset { address name symbol decimals isListed }
        collateralAsset { address name symbol decimals isListed }
      }
      data { ... on MarketTransactionLiquidationData {
        liquidator repaidAssets repaidShares seizedAssets badDebtAssets badDebtShares
      } }
    }
    pageInfo { countTotal count limit skip }
  }
}"""


def utc_iso(epoch: int) -> str:
    return datetime.fromtimestamp(epoch, timezone.utc).isoformat().replace("+00:00", "Z")


def parse_response(body: dict[str, Any], expected_skip: int) -> tuple[list[dict[str, Any]], dict[str, int]]:
    try:
        node = body["data"]["marketTransactions"]
        rows = node["items"]
        info = node["pageInfo"]
    except (KeyError, TypeError) as exc:
        raise ValueError("missing marketTransactions/items/pageInfo") from exc
    if not isinstance(rows, list) or not isinstance(info, dict):
        raise ValueError("invalid page shape")
    values = {key: int(info[key]) for key in ("countTotal", "count", "limit", "skip")}
    if values["skip"] != expected_skip or values["count"] != len(rows):
        raise ValueError("pageInfo does not match requested skip or returned rows")
    if values["countTotal"] < 0 or values["limit"] <= 0 or values["skip"] < 0:
        raise ValueError("invalid pageInfo range")
    return rows, values


def event_key(row: dict[str, Any]) -> tuple[str, str]:
    return (str(row.get("txHash", "")).lower(), str(row.get("logIndex", "")))


def ledger_begin_count() -> int:
    count = 0
    if LEDGER_EVENTS.exists():
        for line in LEDGER_EVENTS.open(encoding="utf-8"):
            try:
                item = json.loads(line)
            except json.JSONDecodeError:
                continue
            if item.get("method") == "morpho_graphql_query" and item.get("outcome") == "begin":
                count += 1
    return count


def json_write(path: Path, obj: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, sort_keys=True, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def state_path(out: Path) -> Path:
    return out / "scan_state.json"


def load_or_freeze(out: Path, now: datetime | None = None) -> dict[str, Any]:
    p = state_path(out)
    if p.exists():
        return json.loads(p.read_text(encoding="utf-8"))
    frozen = (now or datetime.now(timezone.utc)).astimezone(timezone.utc).replace(microsecond=0)
    state = {
        "schema": 1,
        "source": "Morpho official public GraphQL API via RpcPool",
        "chain_id": 8453,
        "type": "Liquidation",
        "frozen_at_utc": frozen.isoformat().replace("+00:00", "Z"),
        "timestamp_lte": int(frozen.timestamp()),
        "timestamp_gte_90d": int((frozen - timedelta(days=90)).timestamp()),
        "timestamp_gte_30d": int((frozen - timedelta(days=30)).timestamp()),
        "next_skip": 0,
        "next_first": 100,
        "count_total": None,
        "rows_returned": 0,
        "unique_event_keys": 0,
        "duplicate_rows": 0,
        "conflicting_keys": 0,
        "missing_timestamp": 0,
        "pages": [],
        "count_total_changes": [],
        "consecutive_failures": 0,
        "stop_reason": None,
        "raw_bytes": 0,
    }
    json_write(p, state)
    return state


def page_paths(out: Path, skip: int, first: int) -> tuple[Path, Path]:
    stem = f"page_skip_{skip:06d}_first_{first:04d}"
    return out / "raw" / f"{stem}.json", out / "meta" / f"{stem}.json"


def persist_page(out: Path, skip: int, first: int, envelope: dict[str, Any]) -> tuple[Path, Path, dict[str, Any]]:
    raw_path, meta_path = page_paths(out, skip, first)
    if raw_path.exists() and meta_path.exists():
        raw_text = raw_path.read_text(encoding="utf-8")
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        if hashlib.sha256(raw_text.encode()).hexdigest() != meta.get("raw_sha256"):
            raise ValueError("existing raw page hash mismatch")
        return raw_path, meta_path, json.loads(raw_text)
    raw_text = envelope["raw_text"]
    raw_bytes = len(raw_text.encode("utf-8"))
    current = sum(p.stat().st_size for p in (out / "raw").glob("*.json")) if (out / "raw").exists() else 0
    if current + raw_bytes > MAX_RAW_BYTES:
        raise RuntimeError("raw_data_cap_reached")
    # Persist raw response before parsing or advancing the cursor.
    raw_path.parent.mkdir(parents=True, exist_ok=True)
    raw_path.write_text(raw_text, encoding="utf-8")
    metadata = {k: envelope.get(k) for k in ("provider", "request_id", "attempt_id", "raw_sha256", "http_status")}
    metadata.update({"requested_first": first, "requested_skip": skip, "raw_bytes": raw_bytes,
                     "stored_at_utc": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")})
    json_write(meta_path, metadata)
    return raw_path, meta_path, json.loads(raw_text)


def run(out: Path = DEFAULT_OUT, *, max_pages: int | None = None) -> int:
    out.mkdir(parents=True, exist_ok=True)
    state = load_or_freeze(out)
    if state.get("stop_reason") and state.get("stop_reason") != "checkpoint_page_limit":
        print(f"stopped={state['stop_reason']} pages={len(state['pages'])}")
        return 0
    if state.get("stop_reason") == "checkpoint_page_limit":
        state["stop_reason"] = None
    seen: dict[tuple[str, str], str] = {}
    # Rebuild the event-key set from persisted pages when resuming.
    for page in state["pages"]:
        raw_path, _ = page_paths(out, int(page["skip"]), int(page["first"]))
        if not raw_path.exists():
            continue
        body = json.loads(raw_path.read_text(encoding="utf-8"))
        rows, _ = parse_response(body, int(page["skip"]))
        for row in rows:
            key = event_key(row)
            canonical = json.dumps(row, sort_keys=True, separators=(",", ":"))
            seen.setdefault(key, canonical)

    pool = RpcPool.from_env(public_endpoints=False, start_rps=0.2)
    pages_this_run = 0
    while True:
        if datetime.now(timezone.utc) >= STOP_UTC:
            state["stop_reason"] = "hard_deadline_2026-10-09T06:00:00Z"
            json_write(state_path(out), state)
            break
        if max_pages is not None and pages_this_run >= max_pages:
            state["stop_reason"] = "checkpoint_page_limit"
            json_write(state_path(out), state)
            break
        if ledger_begin_count() >= MAX_API_BEGINS:
            state["stop_reason"] = "shared_api_begin_budget_400_reached"
            json_write(state_path(out), state)
            break
        skip = int(state["next_skip"])
        first = int(state["next_first"])
        where = {"chainId_in": [8453], "type_in": ["Liquidation"],
                 "timestamp_gte": int(state["timestamp_gte_90d"]),
                 "timestamp_lte": int(state["timestamp_lte"])}
        raw_path, meta_path = page_paths(out, skip, first)
        if raw_path.exists() and meta_path.exists():
            raw_text = raw_path.read_text(encoding="utf-8")
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            if hashlib.sha256(raw_text.encode()).hexdigest() != meta.get("raw_sha256"):
                raise RuntimeError("raw_page_hash_mismatch")
            body = json.loads(raw_text)
        else:
            try:
                envelope = pool.query_morpho_graphql(
                    QUERY, {"first": first, "skip": skip, "where": where}, timeout=30, return_meta=True)
                raw_path, meta_path, body = persist_page(out, skip, first, envelope)
                state["consecutive_failures"] = 0
            except RpcCallError as exc:
                details = getattr(exc, "details", {}) or {}
                error_meta = {k: details.get(k) for k in ("provider", "request_id", "attempt_id", "raw_sha256", "http_status")}
                error_meta.update({"skip": skip, "first": first,
                                  "error_type": type(exc).__name__,
                                  "stored_at_utc": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")})
                if details.get("raw_text"):
                    err_path = out / "raw" / f"error_skip_{skip:06d}_first_{first:04d}_{error_meta.get('request_id','unknown')}.json"
                    err_path.write_text(details["raw_text"], encoding="utf-8")
                    error_meta["raw_path"] = str(err_path)
                json_write(out / "meta" / f"error_{error_meta.get('request_id','unknown')}.json", error_meta)
                state["consecutive_failures"] += 1
                state["last_error"] = error_meta
                if state["consecutive_failures"] >= 3:
                    state["stop_reason"] = "three_consecutive_source_failures"
                json_write(state_path(out), state)
                print(f"error skip={skip} first={first} request_id={error_meta.get('request_id')} attempt_id={error_meta.get('attempt_id')} consecutive={state['consecutive_failures']}")
                if state["stop_reason"]:
                    break
                continue
            except RuntimeError as exc:
                state["stop_reason"] = str(exc)
                json_write(state_path(out), state)
                break
        try:
            rows, info = parse_response(body, skip)
        except ValueError as exc:
            state["last_page_parse_error"] = str(exc)
            state["stop_reason"] = "invalid_page_response"
            json_write(state_path(out), state)
            break
        if state["count_total"] is None:
            state["count_total"] = info["countTotal"]
        elif state["count_total"] != info["countTotal"]:
            state.setdefault("count_total_changes", []).append({"skip": skip, "before": state["count_total"], "after": info["countTotal"]})
            state["stop_reason"] = "count_total_changed_during_scan"
            json_write(state_path(out), state)
            break
        new_keys = 0
        for row in rows:
            key = event_key(row)
            canonical = json.dumps(row, sort_keys=True, separators=(",", ":"))
            if key in seen:
                state["duplicate_rows"] += 1
                if seen[key] != canonical:
                    state["conflicting_keys"] += 1
            else:
                seen[key] = canonical
                new_keys += 1
            if row.get("timestamp") is None:
                state["missing_timestamp"] += 1
            if int(row.get("chain", {}).get("id", -1)) != 8453 or row.get("type") != "Liquidation":
                state["unexpected_rows"] = state.get("unexpected_rows", 0) + 1
        timestamps = [int(r["timestamp"]) for r in rows if r.get("timestamp") is not None]
        page_record = {"skip": skip, "first": first, "count": info["count"],
                       "countTotal": info["countTotal"], "limit": info["limit"],
                       "min_timestamp": min(timestamps) if timestamps else None,
                       "max_timestamp": max(timestamps) if timestamps else None,
                       "request_id": json.loads(meta_path.read_text(encoding="utf-8")).get("request_id"),
                       "attempt_id": json.loads(meta_path.read_text(encoding="utf-8")).get("attempt_id"),
                       "raw_sha256": json.loads(meta_path.read_text(encoding="utf-8")).get("raw_sha256"),
                       "raw_path": str(raw_path)}
        if state["pages"] and timestamps and state["pages"][-1].get("min_timestamp") is not None:
            previous_oldest = int(state["pages"][-1]["min_timestamp"])
            if max(timestamps) > previous_oldest:
                state["non_monotonic_page_boundaries"] = state.get("non_monotonic_page_boundaries", 0) + 1
        state["pages"].append(page_record)
        state["rows_returned"] += len(rows)
        state["unique_event_keys"] = len(seen)
        state["raw_bytes"] = sum(p.stat().st_size for p in (out / "raw").glob("*.json"))
        state["next_skip"] = skip + info["count"]
        state["next_first"] = 200 if skip == 0 else first
        pages_this_run += 1
        state["consecutive_failures"] = 0
        if info["count"] == 0 and state["next_skip"] < info["countTotal"]:
            state["stop_reason"] = "empty_page_before_count_total"
        elif state["next_skip"] >= info["countTotal"]:
            state["stop_reason"] = "pagination_exhausted_count_total"
        json_write(state_path(out), state)
        print(f"page skip={skip} first={first} count={info['count']} total={info['countTotal']} unique={state['unique_event_keys']} request_id={page_record['request_id']} sha256={page_record['raw_sha256']}")
        if state["stop_reason"]:
            break
    pool.close()
    print(f"freeze={state['frozen_at_utc']} window90={utc_iso(state['timestamp_gte_90d'])}..{utc_iso(state['timestamp_lte'])} window30={utc_iso(state['timestamp_gte_30d'])}..{utc_iso(state['timestamp_lte'])}")
    print(f"pages={len(state['pages'])} rows={state['rows_returned']} unique={state['unique_event_keys']} total={state['count_total']} raw_bytes={state['raw_bytes']} stop={state['stop_reason']}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--max-pages", type=int)
    args = parser.parse_args(argv)
    return run(args.out, max_pages=args.max_pages)


if __name__ == "__main__":
    raise SystemExit(main())
