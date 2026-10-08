#!/usr/bin/env python3
"""Run the bounded T-003c reads through the shared T-005 RpcPool only."""
from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from research.base.rpc_pool import RpcCallError, RpcPool
from tools.t003c_source_audit import SourceSnapshot, compare_snapshots

DATA = Path("/Volumes/My Passport/Local-Migrations/base-research-data/T-003c")
LEDGER = Path("/Volumes/My Passport/Local-Migrations/base-research-data/shared/base_rpc_requests.json")
PAIR = "0xf5ff76acf3a54fb8ffe75b31a4aff85e25ce48d9"
FACTORY = "0x8557a9a33b573dc4403708c5a8746a52648374ea"
SWAP_TOPIC = "0x6abc2d6699315cdd965afdaa01e9bfd32b512397f6ed431a17b64af87b2c3555"
PAIR_CREATED_TOPIC = "0x57c71cbcfa37f75c7ca5e8ceac93556a3d5f068376e5257a50127214ea2ed966"
CUTOFF = 52344937


def block_hex(value: int) -> str:
    return hex(value)


def _write(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _new_ledger_rows(ledger_jsonl: Path, since_utc: str, *, provider: str,
                     method: str) -> list[dict[str, Any]]:
    if not ledger_jsonl.exists():
        return []
    rows = []
    for line in ledger_jsonl.read_text(encoding="utf-8").splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if (row.get("provider") == provider and row.get("method") == method
                and row.get("utc", "") >= since_utc):
            rows.append(row)
    return rows


def blockscout_window(pool: RpcPool, *, name: str, address: str, topic: str,
                      start: int, end: int) -> dict[str, Any]:
    params_base = {"module": "logs", "action": "getLogs", "address": address,
                   "fromBlock": start, "toBlock": end, "topic0": topic,
                   "page": 1, "offset": 1000, "sort": "asc"}
    started = datetime.now(timezone.utc).isoformat()
    response_meta: dict[str, Any] | None = None
    error = None
    try:
        response_meta = pool.get_blockscout_logs("base", address, params_base,
                                                 api="etherscan", return_meta=True)
        body = response_meta["body"]
        result = body.get("result") if isinstance(body, dict) else None
        if isinstance(result, str) and "no records" in result.lower():
            logs: list[dict[str, Any]] = []
            complete = True
        elif isinstance(result, list):
            logs = result
            complete = len(logs) < params_base["offset"]
        else:
            logs = []
            complete = False
            error = "unexpected_blockscout_response_shape"
    except RpcCallError as exc:
        logs, complete, error = [], False, type(exc).__name__
        body = None
    rows = _new_ledger_rows(LEDGER.with_suffix(".jsonl"), started,
                            provider="blockscout_base", method="blockscout_get")
    meta = response_meta or {}
    request_ids = sorted({r["request_id"] for r in rows if r.get("outcome") == "begin"})
    attempts = [{k: row.get(k) for k in ("request_id", "attempt_id", "utc", "outcome", "reason")}
                for row in rows]
    record = {"source": "blockscout", "window": name, "address": address,
              "topic0": topic, "from_block": start, "to_block": end,
              "cutoff_block": CUTOFF, "cutoff_hash": "0xc8bc5220ca9fa49be2e367dbdee3cb621aefe9d8e631873bb4da53c5ee2d91aa",
              "index_head": None, "complete": complete, "page_count": 1,
              "request_ids": request_ids, "attempts": attempts,
              "provider": meta.get("provider", "blockscout_base"),
              "attempt_id": meta.get("attempt_id"), "error": error,
              "raw_body": body, "logs": logs,
              "index_head_note": "Blockscout endpoint response does not expose index head in this filtered query."}
    _write(DATA / "raw-pages" / name / "blockscout_page_001.json", record)
    return record


def rpc_window(pool: RpcPool, *, alias: str, name: str, address: str, topic: str,
               start: int, end: int) -> dict[str, Any]:
    started = datetime.now(timezone.utc).isoformat()
    head_meta = None
    try:
        head_meta = pool.call_with_meta("base", "eth_blockNumber", [], endpoint_alias=alias,
                                        retries=0, _skip_health=True)
        index_head = int(head_meta["result"], 16)
        params = [{"address": address, "topics": [topic],
                   "fromBlock": block_hex(start), "toBlock": block_hex(end)}]
        log_meta = pool.call_with_meta("base", "eth_getLogs", params, endpoint_alias=alias,
                                       retries=0, _skip_health=True)
        record = {"source": alias, "window": name, "address": address,
                  "topic0": topic, "from_block": start, "to_block": end,
                  "cutoff_block": CUTOFF, "cutoff_hash": "0xc8bc5220ca9fa49be2e367dbdee3cb621aefe9d8e631873bb4da53c5ee2d91aa",
                  "index_head": index_head, "cutoff_covered": index_head >= CUTOFF,
                  "complete": True, "page_count": 1,
                  "request_ids": [head_meta["request_id"], log_meta["request_id"]],
                  "attempt_ids": [head_meta["attempt_id"], log_meta["attempt_id"]],
                  "logs": log_meta["result"]}
    except Exception as exc:
        rows = _new_ledger_rows(LEDGER.with_suffix(".jsonl"), started,
                                provider=alias, method="eth_getLogs")
        begin = [row for row in rows if row.get("outcome") == "begin"]
        outcomes = [{k: row.get(k) for k in ("request_id", "attempt_id", "utc", "outcome", "reason")}
                    for row in rows]
        record = {"source": alias, "window": name, "address": address,
                  "topic0": topic, "from_block": start, "to_block": end,
                  "cutoff_block": CUTOFF, "complete": False, "index_head": None,
                  "head_request_id": head_meta.get("request_id") if head_meta else None,
                  "request_ids": [row["request_id"] for row in begin],
                  "attempt_ids": [row["attempt_id"] for row in begin],
                  "attempts": outcomes, "logs": [], "error": type(exc).__name__}
    _write(DATA / "raw-pages" / name / f"{alias}.json", record)
    return record


def as_snapshot(record: dict[str, Any]) -> SourceSnapshot:
    return SourceSnapshot(
        source=record["source"], logs=record["logs"], complete=record["complete"],
        cutoff_block=record["cutoff_block"], queried_from=record["from_block"],
        queried_to=record["to_block"], page_count=record["page_count"],
        request_ids=record["request_ids"], filter_address=record["address"],
        filter_topics=(record["topic0"],), index_head=record["index_head"],
    )


def main() -> int:
    pool = RpcPool.from_env(ledger_path=LEDGER, public_endpoints=True, start_rps=0.5)
    windows = [
        ("pair_swap_1000", PAIR, SWAP_TOPIC, 51666424, 51667423),
        ("current_factory_pair_created", FACTORY, PAIR_CREATED_TOPIC, 18474757, 18474767),
    ]
    summary: dict[str, Any] = {"cutoff_block": CUTOFF,
        "cutoff_hash": "0xc8bc5220ca9fa49be2e367dbdee3cb621aefe9d8e631873bb4da53c5ee2d91aa",
        "windows": {}}
    for name, address, topic, start, end in windows:
        summary["windows"][name] = {}
        summary["windows"][name]["blockscout"] = blockscout_window(
            pool, name=name, address=address, topic=topic, start=start, end=end)
        for alias in ("base_publicnode", "base_tenderly"):
            try:
                summary["windows"][name][alias] = rpc_window(
                    pool, alias=alias, name=name, address=address, topic=topic,
                    start=start, end=end)
            except Exception as exc:
                summary["windows"][name][alias] = {"source": alias, "error": type(exc).__name__}
        rows = summary["windows"][name]
        # Prefer independent Blockscout comparison only if its index cutoff can be proven.
        bs = rows["blockscout"]
        rpc_sources = [rows.get("base_publicnode"), rows.get("base_tenderly")]
        compared = None
        if bs.get("complete") and bs.get("index_head") is not None and bs["index_head"] >= CUTOFF:
            for rpc in rpc_sources:
                if rpc and rpc.get("complete") and rpc.get("cutoff_covered"):
                    compared = compare_snapshots(as_snapshot(bs), as_snapshot(rpc), from_block=start, to_block=end)
                    break
        if compared is None:
            eligible = [r for r in rpc_sources if r and r.get("complete") and r.get("cutoff_covered")]
            if len(eligible) == 2:
                compared = compare_snapshots(as_snapshot(eligible[0]), as_snapshot(eligible[1]),
                                             from_block=start, to_block=end)
                compared["source_independence"] = "two public RPC providers; not an independent indexer"
        rows["comparison"] = compared or {"status": "INSUFFICIENT_EVIDENCE",
                                           "reason": "no two complete sources with proven index coverage"}
        if name == "pair_swap_1000":
            subset_from, subset_to = 51666919, 51666928
            # Project the exact known window from any returned same-filter raw response;
            # never issue a duplicate request or imply a cross-source match.
            candidate_sources = rows["comparison"].get("sources", [])
            if not candidate_sources:
                candidate_sources = [r["source"] for r in rpc_sources
                                     if r and r.get("complete") and r.get("logs")]
            for source_name in candidate_sources:
                raw = next((r for r in (bs, *rpc_sources) if r and r["source"] == source_name), None)
                if raw is None:
                    continue
                subset = [log for log in raw["logs"]
                          if subset_from <= int(log["blockNumber"], 16) <= subset_to]
                projected = {"from_block": subset_from, "to_block": subset_to,
                             "count": len(subset), "logs": subset}
                if rows["comparison"]["status"] != "MATCH":
                    projected["status"] = "single_source_only"
                rows.setdefault("known_swap_subwindow", {})[source_name] = projected
    _write(DATA / "comparison" / "live_source_audit.json", summary)
    print(json.dumps({name: {"blockscout_error": row["blockscout"].get("error"),
                             "publicnode_count": len(row.get("base_publicnode", {}).get("logs", [])),
                             "tenderly_count": len(row.get("base_tenderly", {}).get("logs", [])),
                             "comparison": row["comparison"].get("status")}
                      for name, row in summary["windows"].items()}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
