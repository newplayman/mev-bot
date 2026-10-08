#!/usr/bin/env python3
"""Bounded OP PoolTogether 30-day address-log scan through RpcPool only."""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from rpc_pool import RpcCallError, RpcPool  # noqa: E402

DATA = Path("/Volumes/My Passport/Local-Migrations/base-research-data/T-007/OP-r012")
INVENTORY = Path("/Volumes/My Passport/Local-Migrations/base-research-data/T-003b/OP-r008-history/factory_paircreated_coverage.json")
LEDGER = Path("/Volumes/My Passport/Local-Migrations/base-research-data/shared/base_rpc_requests_20261008T1820.json")
TOPIC0 = "0x6abc2d6699315cdd965afdaa01e9bfd32b512397f6ed431a17b64af87b2c3555"
WETH_PAIR = "0xe288c8a0cebaca52e68b1414b03fe0625af0698c"
WETH_R009_PAGE1 = Path("/Volumes/My Passport/Local-Migrations/base-research-data/T-003b/OP-r009/pair_weth_weth_148870810_logs_page1.json")
MAX_GETS = 600
MAX_BYTES = 200 * 1024 * 1024
DEADLINE = datetime(2026, 10, 9, 1, 0, 0, tzinfo=timezone.utc)


def now() -> datetime:
    return datetime.now(timezone.utc)


def dump(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, sort_keys=True, indent=2), encoding="utf-8")


def parse_time(value: Any) -> int | None:
    if not isinstance(value, str):
        return None
    try:
        text = value[:-1] + "+00:00" if value.endswith("Z") else value
        return int(datetime.fromisoformat(text).replace(tzinfo=datetime.fromisoformat(text).tzinfo or timezone.utc).timestamp())
    except (ValueError, TypeError):
        return None


def file_bytes() -> int:
    total = 0
    if DATA.exists():
        for path in DATA.rglob("*"):
            if path.is_file():
                try:
                    total += path.stat().st_size
                except OSError:
                    pass
    return total


def page_attempt_count(state: dict[str, Any]) -> int:
    return int(state.get("page_attempts", 0))


def cursor_identity(cursor: dict[str, Any]) -> str:
    return json.dumps(cursor, sort_keys=True, separators=(",", ":"))


def cursor_repeats(cursor: dict[str, Any] | None, history: list[str]) -> bool:
    return cursor is not None and cursor_identity(cursor) in history


def read_ledger_events() -> list[dict[str, Any]]:
    path = LEDGER.with_suffix(".jsonl")
    rows = []
    try:
        for line in path.open(encoding="utf-8"):
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    except OSError:
        pass
    return rows


def decoded_parameters(item: dict[str, Any]) -> dict[str, Any]:
    decoded = item.get("decoded") or {}
    rows = decoded.get("parameters") or []
    return {str(row.get("name")): row.get("value") for row in rows if isinstance(row, dict) and row.get("name")}


def is_swap(item: dict[str, Any]) -> bool:
    topics = item.get("topics") or []
    return bool(topics and str(topics[0]).lower() == TOPIC0)


def load_state() -> tuple[dict[str, Any], list[dict[str, Any]]]:
    DATA.mkdir(parents=True, exist_ok=True)
    freeze = json.loads((DATA / "frozen_window.json").read_text(encoding="utf-8"))
    inventory = json.loads(INVENTORY.read_text(encoding="utf-8"))
    pairs = inventory["pairs"]
    addresses = [str(row["pair"]).lower() for row in pairs]
    if len(pairs) != 74 or len(set(addresses)) != 74:
        raise ValueError("OP factory inventory must contain 74 unique pairs")
    state_path = DATA / "scan_state.json"
    if state_path.exists():
        state = json.loads(state_path.read_text(encoding="utf-8"))
        if state.get("cutoff_timestamp") != freeze["window_end_timestamp_inclusive"]:
            raise ValueError("refusing to resume with a different frozen cutoff")
        if state.get("inventory_sha256") != hashlib.sha256(INVENTORY.read_bytes()).hexdigest():
            raise ValueError("refusing to resume with a different pair inventory")
    else:
        state = {
            "task": "T-007 OP 74-pair recent-30d logs",
            "created_utc": now().isoformat(),
            "chain": "optimism",
            "chain_id": 10,
            "factory": inventory["factory"].lower(),
            "cutoff_timestamp": freeze["window_end_timestamp_inclusive"],
            "start_timestamp": freeze["window_start_timestamp_inclusive"],
            "cutoff_utc": freeze["head_utc"],
            "start_utc": freeze["start_utc_30d"],
            "cutoff_head": freeze["head_number"],
            "cutoff_hash": freeze["head_hash"],
            "inventory_sha256": hashlib.sha256(INVENTORY.read_bytes()).hexdigest(),
            "existing_weth_weth_pair_reused": WETH_PAIR,
            "page_attempts": 0,
            "consecutive_failures": 0,
            "stop_reason": None,
            "pairs": {},
            "source_ledger": str(LEDGER.with_suffix(".jsonl")),
        }
        dump(state_path, state)
    for pair_index, entry in enumerate(pairs):
        address = str(entry["pair"]).lower()
        state.setdefault("pairs", {}).setdefault(address, {
            "pair": address,
            "factory_index": entry.get("index", pair_index),
            "token_in": entry.get("token_in"),
            "token_out": entry.get("token_out"),
            "target_auction_period": entry.get("target_auction_period_uint64"),
            "source": entry.get("source"),
            "pages": [],
            "next_cursor": None,
            "first_page_attempted": False,
            "window_status": "pending_first_page",
            "cursor_history": [],
        })
        # Older checkpoints may have been initialized before the inventory position
        # was attached. Repair only this derived local index; it is not source data.
        if state["pairs"][address].get("factory_index") is None:
            state["pairs"][address]["factory_index"] = entry.get("index", pair_index)
    dump(state_path, state)
    return state, pairs


def page_filename(index: int, page_no: int) -> Path:
    return DATA / "raw-pages" / f"pair-{index:02d}-page-{page_no:04d}.json"


def analyze_page(body: dict[str, Any], address: str, lower: int, upper: int) -> dict[str, Any]:
    items = body.get("items") or []
    stamps = [parse_time(row.get("block_timestamp")) for row in items if isinstance(row, dict)]
    valid_stamps = [stamp for stamp in stamps if stamp is not None]
    oldest = min(valid_stamps) if valid_stamps else None
    newest = max(valid_stamps) if valid_stamps else None
    swaps = []
    for item in items:
        if not isinstance(item, dict) or not is_swap(item):
            continue
        stamp = parse_time(item.get("block_timestamp"))
        block_number = item.get("block_number")
        # Preserve every matching Swap row for transparent boundary filtering.
        params = decoded_parameters(item)
        swaps.append({
            "pair": address,
            "block_number": block_number,
            "block_timestamp": item.get("block_timestamp"),
            "block_timestamp_unix": stamp,
            "block_hash": item.get("block_hash"),
            "tx_hash": item.get("tx_hash") or item.get("transaction_hash"),
            "log_index": item.get("index"),
            "topic0": (item.get("topics") or [None])[0],
            "sender": params.get("sender"),
            "receiver": params.get("receiver"),
            "amount_out_raw": params.get("amountOut"),
            "amount_in_max_raw": params.get("amountInMax"),
            "amount_in_raw": params.get("amountIn"),
            "within_cutoff": stamp is not None and lower <= stamp <= upper,
            "after_cutoff": stamp is not None and stamp > upper,
            "before_window": stamp is not None and stamp < lower,
        })
    return {
        "item_count": len(items),
        "swap_log_count": len(swaps),
        "in_window_swap_count": sum(row["within_cutoff"] for row in swaps),
        "oldest_item_timestamp": oldest,
        "newest_item_timestamp": newest,
        "items_without_timestamp": sum(not isinstance(row, dict) or parse_time(row.get("block_timestamp")) is None for row in items),
        "swap_rows": swaps,
    }


def refresh_total_usage(state: dict[str, Any]) -> None:
    state["unique_pair_swap_event_keys"] = None  # finalized from raw pages by the analyzer
    state["unique_pair_swap_events"] = None
    state["page_count"] = sum(len(pair.get("pages", [])) for pair in state["pairs"].values())
    state["pair_first_pages_done"] = sum(bool(pair.get("first_page_attempted")) for pair in state["pairs"].values())
    state["pairs_reached_window_boundary"] = sum(pair.get("window_status") == "boundary_reached" for pair in state["pairs"].values())
    state["pairs_cursor_exhausted"] = sum(pair.get("window_status") == "cursor_exhausted" for pair in state["pairs"].values())
    state["pairs_needing_pages"] = sum(pair.get("window_status") == "needs_more_pages" for pair in state["pairs"].values())
    state["raw_data_bytes"] = file_bytes()
    state["last_progress_utc"] = now().isoformat()


def recover_error_ids(start_utc: str) -> dict[str, Any] | None:
    rows = read_ledger_events()
    candidates = [r for r in rows if r.get("provider") == "blockscout_pro"
                  and r.get("method") == "blockscout_pro_address_logs"
                  and r.get("outcome") in {"begin", "error"}
                  and r.get("utc", "") >= start_utc]
    if not candidates:
        return None
    begins = [r for r in candidates if r.get("outcome") == "begin"]
    return begins[-1] if begins else candidates[-1]


def weth_r009_overlap_identity() -> dict[str, Any]:
    old = json.loads(WETH_R009_PAGE1.read_text(encoding="utf-8"))
    rows = old.get("body", {}).get("items", [])
    swaps = [r for r in rows if isinstance(r, dict) and is_swap(r)]
    if not swaps:
        raise ValueError("R009 WETH/WETH seed page has no Swap event")
    newest = max(swaps, key=lambda r: int(r.get("block_number", 0)))
    return {
        "pair": WETH_PAIR,
        "block_number": int(newest["block_number"]),
        "block_hash": str(newest.get("block_hash", "")).lower(),
        "tx_hash": str(newest.get("transaction_hash") or newest.get("tx_hash") or "").lower(),
        "log_index": str(newest.get("index")),
        "r009_request_id": old.get("request_id"),
        "r009_raw_path": str(WETH_R009_PAGE1),
    }


def run(batch_pages: int, first_page_only: bool = False, weth_tail_reconcile: bool = False) -> dict[str, Any]:
    state, inventory = load_state()
    # A prior invocation's checkpoint reason is not the outcome of this invocation.
    state["stop_reason"] = None
    attempts = 0
    pool = RpcPool.from_env(ledger_path=LEDGER, public_endpoints=True, start_rps=0.1)
    lower = int(state["start_timestamp"])
    upper = int(state["cutoff_timestamp"])
    address_by_pair = {str(row["pair"]).lower(): row for row in inventory}
    # Reuse the complete previously captured WETH/WETH history, but keep its earlier capture tail explicitly separate.
    reused = DATA / "reused-weth-weth-r009.json"
    if not reused.exists():
        source = Path("/Volumes/My Passport/Local-Migrations/base-research-data/T-003b/OP-r009/pair_weth_weth_pagination_checkpoint.json")
        reused.write_text(json.dumps({"reused_source": str(source), "pair": WETH_PAIR,
                                      "reason": "avoid duplicate address-page requests; filter existing 801-log raw pages offline",
                                      "capture_cutoff_warning": "the R009 capture predates the T007 frozen head; its latest tail may not extend through this cutoff"}, indent=2), encoding="utf-8")
    first_pages_pending = [a for a in address_by_pair if a != WETH_PAIR and not state["pairs"][a].get("first_page_attempted")]
    more_pages_pending = [a for a in address_by_pair if a != WETH_PAIR and state["pairs"][a].get("window_status") in {"needs_more_pages", "needs_more_pages_missing_timestamp"}]
    overlap_identity = weth_r009_overlap_identity() if weth_tail_reconcile else None
    if weth_tail_reconcile:
        if first_pages_pending:
            raise ValueError("complete all non-WETH first pages before WETH tail reconciliation")
        weth_state = state["pairs"][WETH_PAIR]
        if weth_state.get("window_status") == "r009_overlap_reached":
            queue = []
        elif weth_state.get("first_page_attempted") and weth_state.get("window_status") == "needs_more_pages":
            queue = [WETH_PAIR]
        elif not weth_state.get("first_page_attempted"):
            queue = [WETH_PAIR]
        else:
            queue = []
    else:
        queue = list(first_pages_pending if first_pages_pending else ([] if first_page_only else more_pages_pending))
    if first_pages_pending:
        state["stop_reason"] = None
    while queue:
        address = queue.pop(0)
        pair_state = state["pairs"][address]
        if attempts >= batch_pages or page_attempt_count(state) >= MAX_GETS:
            state["stop_reason"] = "batch_or_600_page_budget"
            break
        if now() >= DEADLINE:
            state["stop_reason"] = "deadline_2026-10-09T01:00Z"
            break
        if file_bytes() >= MAX_BYTES:
            state["stop_reason"] = "200MB_data_cap"
            break
        try:
            provider_rate = json.loads(LEDGER.with_name("provider_rate_state.json").read_text(encoding="utf-8"))
            credits = provider_rate.get("credits:blockscout_pro") or {}
        except (OSError, json.JSONDecodeError):
            credits = {}
        if credits.get("state") == "measured" and int(credits.get("remaining", MAX_GETS)) <= 20_000:
            state["stop_reason"] = "shared_credit_remaining_le_20000"
            break
        cursor = pair_state.get("next_cursor") if pair_state.get("first_page_attempted") else None
        page_no = len(pair_state.get("pages", [])) + 1
        input_cursor = dict(cursor) if isinstance(cursor, dict) else None
        cursor_key = cursor_identity(input_cursor) if input_cursor is not None else None
        if cursor_repeats(input_cursor, pair_state.get("cursor_history", [])):
            pair_state["window_status"] = "cursor_loop"
            pair_state["next_cursor"] = None
            refresh_total_usage(state)
            dump(DATA / "scan_state.json", state)
            continue
        started = now().isoformat()
        try:
            meta = pool.get_blockscout_pro_address_logs("optimism", address, page=input_cursor, return_meta=True, timeout=25)
            received = now().isoformat()
            body = meta.get("body") or {}
            if not isinstance(body, dict) or not isinstance(body.get("items"), list):
                raise ValueError("Blockscout response missing items list")
            # Persist the response envelope before deriving fields, so an analysis
            # exception can never discard the only copy of a successful API page.
            next_cursor = body.get("next_page_params")
            raw = {
                "page": page_no, "address": address, "chain": "optimism", "chain_id": 10,
                "request_started_utc": started, "response_received_utc": received,
                "provider": meta.get("provider"), "request_id": meta.get("request_id"),
                "attempt_id": meta.get("attempt_id"), "credits_remaining": meta.get("credits_remaining"),
                "credits_used": meta.get("credits_used"), "credit_limit": meta.get("credit_limit"),
                "recovery_of_request_id": pair_state.get("recovery_of_request_id"),
                "input_cursor": input_cursor, "next_page_params": next_cursor,
                "raw_body_sha256": hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":")).encode()).hexdigest(),
                "body": body,
            }
            path = page_filename(int(pair_state["factory_index"]), page_no)
            dump(path, raw)
            page_stats = analyze_page(body, address, lower, upper)
            overlap_found = False
            if address == WETH_PAIR and overlap_identity is not None:
                target_key = (overlap_identity["block_hash"], overlap_identity["tx_hash"], overlap_identity["log_index"])
                overlap_found = any((str(row.get("block_hash", "")).lower(), str(row.get("tx_hash", "")).lower(), str(row.get("log_index"))) == target_key for row in page_stats["swap_rows"])
                raw["r009_overlap_identity"] = overlap_identity
                raw["r009_overlap_event_found"] = overlap_found
                dump(path, raw)
            raw["page_stats"] = page_stats
            dump(path, raw)
            pair_state["pages"].append({
                "page": page_no, "request_id": meta.get("request_id"), "attempt_id": meta.get("attempt_id"),
                "provider": meta.get("provider"), "captured_utc": received, "raw_path": str(path),
                "raw_body_sha256": raw["raw_body_sha256"], "item_count": page_stats["item_count"],
                "swap_log_count": page_stats["swap_log_count"], "in_window_swap_count": page_stats["in_window_swap_count"],
                "oldest_item_timestamp": page_stats["oldest_item_timestamp"], "newest_item_timestamp": page_stats["newest_item_timestamp"],
                "input_cursor": input_cursor, "next_page_params": next_cursor,
            })
            if cursor_key is not None:
                pair_state["cursor_history"].append(cursor_key)
            pair_state["first_page_attempted"] = True
            pair_state["next_cursor"] = next_cursor
            pair_state["last_success_utc"] = received
            pair_state["last_error"] = None
            if address == WETH_PAIR and overlap_identity is not None and overlap_found:
                pair_state["window_status"] = "r009_overlap_reached"
                pair_state["next_cursor"] = None
                pair_state["r009_overlap_event"] = overlap_identity
            elif address == WETH_PAIR and overlap_identity is not None:
                pair_state["window_status"] = "needs_more_pages" if next_cursor is not None else "cursor_exhausted_no_r009_overlap"
            elif not body.get("items"):
                pair_state["window_status"] = "empty_page_unproven"
            elif page_stats["items_without_timestamp"]:
                pair_state["window_status"] = "needs_more_pages_missing_timestamp"
            elif page_stats["oldest_item_timestamp"] is not None and page_stats["oldest_item_timestamp"] <= lower:
                pair_state["window_status"] = "boundary_reached"
                pair_state["next_cursor"] = None
            elif next_cursor is None:
                pair_state["window_status"] = "cursor_exhausted_index_head_unverified"
            else:
                pair_state["window_status"] = "needs_more_pages"
            state["page_attempts"] = page_attempt_count(state) + 1
            state["consecutive_failures"] = 0
            attempts += 1
            refresh_total_usage(state)
            dump(DATA / "scan_state.json", state)
            print(json.dumps({"provider": meta.get("provider"), "address": address,
                              "page": page_no, "request_id": meta.get("request_id"),
                              "items": page_stats["item_count"], "swap_logs": page_stats["swap_log_count"],
                              "in_window_swaps": page_stats["in_window_swap_count"],
                              "oldest_utc": datetime.fromtimestamp(page_stats["oldest_item_timestamp"], timezone.utc).isoformat() if page_stats["oldest_item_timestamp"] else None,
                              "next_cursor": next_cursor, "status": pair_state["window_status"],
                              "page_attempts_total": state["page_attempts"], "data_bytes": state["raw_data_bytes"]}, sort_keys=True), flush=True)
            if pair_state["window_status"] in {"needs_more_pages", "needs_more_pages_missing_timestamp"} and not first_page_only:
                queue.append(address)
        except Exception as exc:
            received = now().isoformat()
            err = str(exc)
            # RpcPool deliberately redacts endpoint URLs; retain only safe exception class/message.
            safe_error = err if len(err) < 240 and "http" not in err.lower() and "key" not in err.lower() else type(exc).__name__
            event = recover_error_ids(started)
            failure = {"address": address, "page": page_no, "request_started_utc": started,
                       "response_received_utc": received, "error": safe_error,
                       "request_id": event.get("request_id") if event else None,
                       "attempt_id": event.get("attempt_id") if event else None,
                       "source_ledger": str(LEDGER.with_suffix(".jsonl"))}
            dump(DATA / "failures" / f"pair-{int(pair_state['factory_index']):02d}-page-{page_no:04d}-{started.replace(':','').replace('+','_')}.json", failure)
            pair_state["last_error"] = failure
            pair_state["window_status"] = "request_failed_checkpointed"
            pair_state["next_cursor"] = input_cursor
            state["page_attempts"] = page_attempt_count(state) + 1
            state["consecutive_failures"] = int(state.get("consecutive_failures", 0)) + 1
            attempts += 1
            refresh_total_usage(state)
            dump(DATA / "scan_state.json", state)
            print(json.dumps({"provider": "blockscout_pro", "address": address, "page": page_no,
                              "error": safe_error, "request_id": failure["request_id"],
                              "consecutive_failures": state["consecutive_failures"],
                              "page_attempts_total": state["page_attempts"]}, sort_keys=True), flush=True)
            if state["consecutive_failures"] >= 3:
                state["stop_reason"] = "three_consecutive_failures"
                break
            # Do not retry the failed page; continue to another address for a distinct request.
            pair_state["first_page_attempted"] = True
            pair_state["window_status"] = "failed_no_retry"
            pair_state["next_cursor"] = None
            dump(DATA / "scan_state.json", state)
    if state.get("stop_reason") is None:
        if attempts >= batch_pages:
            state["stop_reason"] = "batch_page_limit"
        elif first_page_only and any(not p.get("first_page_attempted") for p in state["pairs"].values() if p["pair"] != WETH_PAIR):
            state["stop_reason"] = "first_page_batch_checkpoint"
        elif any(p.get("window_status") in {"needs_more_pages", "needs_more_pages_missing_timestamp"} for p in state["pairs"].values()):
            state["stop_reason"] = "needs_pagination_resume"
        else:
            state["stop_reason"] = "all_addresses_at_window_boundary_or_incomplete_status"
    refresh_total_usage(state)
    state["finished_batch_utc"] = now().isoformat()
    dump(DATA / "scan_state.json", state)
    return state


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--batch-pages", type=int, default=74)
    parser.add_argument("--first-page-only", action="store_true")
    parser.add_argument("--weth-tail-reconcile", action="store_true")
    args = parser.parse_args()
    if args.batch_pages < 1:
        parser.error("--batch-pages must be positive")
    result = run(args.batch_pages, args.first_page_only, args.weth_tail_reconcile)
    print(json.dumps({"stop_reason": result.get("stop_reason"), "page_attempts": result.get("page_attempts"),
                      "first_pages_done": result.get("pair_first_pages_done"), "pages": result.get("page_count"),
                      "pairs_needing_more_pages": result.get("pairs_needing_pages"),
                      "raw_data_bytes": result.get("raw_data_bytes"), "consecutive_failures": result.get("consecutive_failures")}, sort_keys=True), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
