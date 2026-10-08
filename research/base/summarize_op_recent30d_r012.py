#!/usr/bin/env python3
"""Offline event-key, UTC-day, and pair-state summary for the T-007 OP scan."""
from __future__ import annotations

import hashlib
import json
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

DATA = Path("/Volumes/My Passport/Local-Migrations/base-research-data/T-007/OP-r012")
INVENTORY = Path("/Volumes/My Passport/Local-Migrations/base-research-data/T-003b/OP-r008-history/factory_paircreated_coverage.json")
R009 = Path("/Volumes/My Passport/Local-Migrations/base-research-data/T-003b/OP-r009")
TOPIC0 = "0x6abc2d6699315cdd965afdaa01e9bfd32b512397f6ed431a17b64af87b2c3555"


def parse_ts(value: Any) -> int | None:
    if not isinstance(value, str):
        return None
    try:
        text = value[:-1] + "+00:00" if value.endswith("Z") else value
        dt = datetime.fromisoformat(text)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return int(dt.timestamp())
    except (TypeError, ValueError):
        return None


def normalize_log_index(value: Any) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        try:
            return int(value, 16) if value.lower().startswith("0x") else int(value, 10)
        except ValueError:
            return None
    return None


def event_key(row: dict[str, Any]) -> tuple[str, str, int] | None:
    tx = row.get("tx_hash") or row.get("transaction_hash")
    index = normalize_log_index(row.get("log_index", row.get("index")))
    pair = row.get("pair") or row.get("address")
    if not pair or not tx or index is None:
        return None
    return str(pair).lower(), str(tx).lower(), index


def canonical_payload(row: dict[str, Any]) -> str:
    payload = {
        "block_hash": str(row.get("block_hash") or "").lower(),
        "topics": [str(x).lower() if x is not None else None for x in (row.get("topics") or [])],
        "data": str(row.get("data") or "").lower(),
    }
    return json.dumps(payload, sort_keys=True, separators=(",", ":"))


def load_scan_rows(state: dict[str, Any]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    rows: list[dict[str, Any]] = []
    page_sources: list[dict[str, Any]] = []
    for pair, pair_state in state.get("pairs", {}).items():
        for page in pair_state.get("pages", []):
            raw_path = Path(page["raw_path"])
            raw = json.loads(raw_path.read_text(encoding="utf-8"))
            body_items = raw.get("body", {}).get("items", [])
            page_sources.append({"pair": pair, "page": page["page"], "request_id": page.get("request_id"),
                                 "raw_path": str(raw_path), "item_count": len(body_items),
                                 "body_sha256": raw.get("raw_body_sha256")})
            for item in body_items:
                if not isinstance(item, dict) or not (item.get("topics") or []) or str(item["topics"][0]).lower() != TOPIC0:
                    continue
                rows.append({"pair": pair.lower(), "block_number": int(item["block_number"]) if item.get("block_number") is not None else None,
                             "block_timestamp": item.get("block_timestamp"),
                             "timestamp": parse_ts(item.get("block_timestamp")),
                             "block_hash": item.get("block_hash"),
                             "tx_hash": item.get("transaction_hash") or item.get("tx_hash"),
                             "log_index": item.get("index"), "topics": item.get("topics"), "data": item.get("data"),
                             "decoded": item.get("decoded"), "raw_path": str(raw_path)})
    return rows, page_sources


def load_r009_weth_rows() -> list[dict[str, Any]]:
    files = [R009 / "pair_weth_weth_148870810_logs_page1.json"]
    files += sorted(R009.glob("pair_weth_weth_page_*.json"))
    rows = []
    for path in files:
        raw = json.loads(path.read_text(encoding="utf-8"))
        for item in raw.get("body", {}).get("items", []):
            if not isinstance(item, dict) or not (item.get("topics") or []) or str(item["topics"][0]).lower() != TOPIC0:
                continue
            rows.append({"pair": str(raw.get("address") or "0xe288c8a0cebaca52e68b1414b03fe0625af0698c").lower(),
                         "block_number": int(item["block_number"]) if item.get("block_number") is not None else None,
                         "block_timestamp": item.get("block_timestamp"), "timestamp": parse_ts(item.get("block_timestamp")),
                         "block_hash": item.get("block_hash"), "tx_hash": item.get("transaction_hash") or item.get("tx_hash"),
                         "log_index": item.get("index"), "topics": item.get("topics"), "data": item.get("data"),
                         "decoded": item.get("decoded"), "raw_path": str(path)})
    return rows


def summarize(rows: list[dict[str, Any]], lower: int, upper: int) -> dict[str, Any]:
    in_window = [r for r in rows if r.get("timestamp") is not None and lower <= r["timestamp"] <= upper]
    unknown_time = sum(r.get("timestamp") is None for r in rows)
    unique: dict[tuple[str, str, int], dict[str, Any]] = {}
    missing_identity = 0
    duplicate_keys = 0
    payload_conflicts = []
    duplicate_sources = Counter()
    for row in in_window:
        key = event_key(row)
        if key is None:
            missing_identity += 1
            continue
        if key in unique:
            duplicate_keys += 1
            duplicate_sources[str(row.get("raw_path"))] += 1
            if canonical_payload(unique[key]) != canonical_payload(row):
                payload_conflicts.append({"event_key": key, "first_payload": canonical_payload(unique[key]),
                                          "duplicate_payload": canonical_payload(row),
                                          "first_raw": unique[key].get("raw_path"), "duplicate_raw": row.get("raw_path")})
        else:
            unique[key] = row
    daily: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in unique.values():
        day = datetime.fromtimestamp(row["timestamp"], timezone.utc).date().isoformat()
        daily[day].append(row)
    daily_counts = {}
    for day, day_rows in sorted(daily.items()):
        by_tx: dict[str, set[str]] = defaultdict(set)
        for row in day_rows:
            tx = row.get("tx_hash") or row.get("transaction_hash")
            pair = row.get("pair") or row.get("address")
            by_tx[str(tx).lower()].add(str(pair).lower())
        batch_txs = {tx: pairs for tx, pairs in by_tx.items() if len(pairs) > 1}
        daily_counts[day] = {"unique_swap_events": len(day_rows), "unique_transactions": len(by_tx),
                             "multi_pair_transactions": len(batch_txs),
                             "multi_pair_transaction_share": len(batch_txs) / len(by_tx) if by_tx else None}
    by_tx: dict[str, set[str]] = defaultdict(set)
    for row in unique.values():
        tx = row.get("tx_hash") or row.get("transaction_hash")
        pair = row.get("pair") or row.get("address")
        by_tx[str(tx).lower()].add(str(pair).lower())
    batch = {tx: sorted(pairs) for tx, pairs in by_tx.items() if len(pairs) > 1}
    batch_event_rows = sum(1 for row in unique.values()
                           if str(row.get("tx_hash") or row.get("transaction_hash")).lower() in batch)
    unique_events_by_pair = Counter(row["pair"].lower() for row in unique.values())
    unique_txs_by_pair: dict[str, set[str]] = defaultdict(set)
    for row in unique.values():
        unique_txs_by_pair[row["pair"].lower()].add(str(row.get("tx_hash") or row.get("transaction_hash")).lower())
    return {
        "raw_swap_rows": len(rows), "rows_with_unknown_timestamp": unknown_time,
        "window_swap_rows_before_dedup": len(in_window), "unique_event_keys_in_window": len(unique),
        "duplicate_event_keys_in_window": duplicate_keys, "missing_event_identity_in_window": missing_identity,
        "canonical_payload_conflict_count": len(payload_conflicts), "canonical_payload_conflicts": payload_conflicts,
        "unique_transactions_in_window": len(by_tx), "multi_pair_transactions_in_window": len(batch),
        "multi_pair_transaction_share_in_window": len(batch) / len(by_tx) if by_tx else None,
        "events_in_multi_pair_transactions": batch_event_rows,
        "multi_pair_event_share_in_window": batch_event_rows / len(unique) if unique else None,
        "multi_pair_transaction_pairs": batch, "daily_utc": daily_counts,
        "unique_events_by_pair": dict(unique_events_by_pair),
        "unique_transactions_by_pair": {pair: len(txs) for pair, txs in unique_txs_by_pair.items()},
        "duplicate_source_counts": dict(duplicate_sources),
    }


def main() -> int:
    state = json.loads((DATA / "scan_state.json").read_text(encoding="utf-8"))
    inventory = json.loads(INVENTORY.read_text(encoding="utf-8"))
    rows, page_sources = load_scan_rows(state)
    old_weth = load_r009_weth_rows()
    rows.extend(old_weth)
    summary = summarize(rows, int(state["start_timestamp"]), int(state["cutoff_timestamp"]))
    pair_rows = []
    for pair, pair_state in state["pairs"].items():
        pair_pages = pair_state.get("pages", [])
        newest_seen = max((int(p.get("newest_item_timestamp") or 0) for p in pair_pages), default=0) or None
        if newest_seen is None:
            freshness = "empty_no_index_head_evidence"
        elif newest_seen > int(state["cutoff_timestamp"]):
            freshness = "visible_log_after_cutoff"
        elif newest_seen >= int(state["start_timestamp"]):
            freshness = "visible_log_inside_window"
        else:
            freshness = "visible_log_before_window"
        pair_rows.append({"pair": pair, "factory_index": pair_state.get("factory_index"),
                          "token_in": pair_state.get("token_in"), "token_out": pair_state.get("token_out"),
                          "same_asset_pair": bool(pair_state.get("token_in") and pair_state.get("token_in", "").lower() == (pair_state.get("token_out") or "").lower()),
                          "window_status": pair_state.get("window_status"), "page_count": len(pair_pages),
                          "newest_visible_item_timestamp": newest_seen, "freshness_evidence": freshness,
                          "swap_logs_raw": sum(p.get("swap_log_count", 0) for p in pair_pages),
                          "window_swap_logs_raw": sum(p.get("in_window_swap_count", 0) for p in pair_pages),
                          "window_unique_event_keys_combined_sources": summary["unique_events_by_pair"].get(pair.lower(), 0),
                          "window_unique_transactions_combined_sources": summary["unique_transactions_by_pair"].get(pair.lower(), 0),
                          "request_ids": [p.get("request_id") for p in pair_pages]})
    same_asset = [p for p in pair_rows if p["same_asset_pair"]]
    active_cursors = [p["pair"] for p in pair_rows if p["window_status"] in {"needs_more_pages", "needs_more_pages_missing_timestamp"}]
    freshness_counts = {key: sum(p["freshness_evidence"] == key for p in pair_rows)
                        for key in ("visible_log_after_cutoff", "visible_log_inside_window", "visible_log_before_window", "empty_no_index_head_evidence")}
    out = {
        "task": "T-007 OP 74-pair recent-30d coverage snapshot",
        "generated_utc": datetime.now(timezone.utc).isoformat(),
        "fixed_window": {"start_timestamp": state["start_timestamp"], "start_utc": state["start_utc"],
                         "end_timestamp_inclusive": state["cutoff_timestamp"], "end_utc": state["cutoff_utc"],
                         "frozen_head": state["cutoff_head"], "frozen_head_hash": state["cutoff_hash"]},
        "scope": {"factory_pairs": len(inventory["pairs"]), "unique_addresses": len({p["pair"].lower() for p in inventory["pairs"]}),
                  "factory": inventory["factory"], "weth_weth_801_reused_offline": len(old_weth),
                  "weth_r009_history_joined_by_overlap": state["pairs"].get("0xe288c8a0cebaca52e68b1414b03fe0625af0698c", {}).get("window_status") == "r009_overlap_reached",
                  "weth_index_reaches_frozen_cutoff_proven": False,
                  "shared_cutoff_only; empty_pages_not_zero_activity": True},
        "collection_state": {"page_attempts_including_lost_and_recovery": state.get("page_attempts"),
                             "successful_raw_pages": len(page_sources), "raw_bytes": state.get("raw_data_bytes"),
                             "consecutive_failures": state.get("consecutive_failures"), "stop_reason": state.get("stop_reason"),
                             "active_cursor_pairs_at_snapshot": active_cursors,
                             "source_ledger": state.get("source_ledger")},
        "same_asset_pairs": same_asset, "pair_states": pair_rows,
        "freshness_evidence_counts": freshness_counts,
        "page_sources": page_sources, "window_summary": summary,
        "coverage_caveat": "boundary_reached means descending pages reached the 30-day lower timestamp boundary, not that each address has an independently verified Blockscout indexed head at the frozen cutoff. Pair freshness_evidence records whether a latest visible log was after cutoff, inside window, before window, or absent. Empty pages remain unproven. The old WETH/WETH sample joins by exact event key, but its newest visible log is still earlier than cutoff.",
    }
    out_path = DATA / "coverage_summary_r012.json"
    out_path.write_text(json.dumps(out, ensure_ascii=False, sort_keys=True, indent=2), encoding="utf-8")
    daily_path = DATA / "daily_swap_counts_utc_r012.csv"
    lines = ["utc_day,unique_swap_events,unique_transactions,multi_pair_transactions,multi_pair_transaction_share"]
    for day, info in summary["daily_utc"].items():
        share = "" if info["multi_pair_transaction_share"] is None else f"{info['multi_pair_transaction_share']:.8f}"
        lines.append(f"{day},{info['unique_swap_events']},{info['unique_transactions']},{info['multi_pair_transactions']},{share}")
    daily_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(json.dumps({"summary_path": str(out_path), "daily_path": str(daily_path),
                      "page_count": out["collection_state"]["successful_raw_pages"],
                      "window_unique_events": summary["unique_event_keys_in_window"],
                      "window_unique_tx": summary["unique_transactions_in_window"],
                      "multi_pair_tx": summary["multi_pair_transactions_in_window"],
                      "duplicates": summary["duplicate_event_keys_in_window"],
                      "conflicts": summary["canonical_payload_conflict_count"]}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
