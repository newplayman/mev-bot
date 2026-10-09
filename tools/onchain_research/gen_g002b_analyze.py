#!/usr/bin/env python3
"""Streaming, disk-backed analyzer for a completed G-002b candidate-token scan."""
from __future__ import annotations
import argparse
import bisect
import datetime as dt
import gzip
import heapq
import json
import sqlite3
from decimal import Decimal, localcontext
from pathlib import Path
from typing import Any, Dict, Iterable, List, Tuple
import sys

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools.onchain_research.gen_g002b_collect import is_standard_erc20_transfer

ZERO = "0x" + "0" * 40
DECIMAL_PRECISION = 160
MORPHO = "0x9d53d5e3bd5e8d4cbfa6db1ca238aea02e651010"
LIQUIDATE = "0xa4946ede45d0c6f06a0f5ce92c9ad3b4751452d2fe0e25010783bcab57a67e41"


def as_int(value: Any) -> int:
    return int(value, 16) if isinstance(value, str) and value.startswith("0x") else int(value)


def token_units(raw: Any, decimals: int) -> Decimal:
    with localcontext() as ctx:
        ctx.prec = DECIMAL_PRECISION
        return Decimal(int(raw)) / Decimal(10 ** decimals)


def usd_from_raw(raw: Any, decimals: int, price_usd: Any) -> Decimal:
    with localcontext() as ctx:
        ctx.prec = DECIMAL_PRECISION
        return Decimal(int(raw)) / Decimal(10 ** decimals) * Decimal(str(price_usd))


def decimal_add(left: Decimal, right: Decimal) -> Decimal:
    with localcontext() as ctx:
        ctx.prec = DECIMAL_PRECISION
        return left + right


def owned_pieces(records: List[Dict[str, Any]]) -> List[Tuple[Dict[str, Any], List[Tuple[int, int]]]]:
    """Assign overlapping resumed ranges to one file so each block is counted once."""
    owned: List[Tuple[Dict[str, Any], List[Tuple[int, int]]]] = []
    covered: List[Tuple[int, int]] = []
    for record in sorted((r for r in records if r.get("leaf_success")), key=lambda r: (r["from_block"], r["to_block"])):
        lo, hi = int(record["from_block"]), int(record["to_block"])
        pieces = []
        cursor = lo
        for a, b in sorted(covered):
            if b < cursor: continue
            if a > hi: break
            if a > cursor: pieces.append((cursor, min(a - 1, hi)))
            cursor = max(cursor, b + 1)
            if cursor > hi: break
        if cursor <= hi: pieces.append((cursor, hi))
        if pieces:
            owned.append((record, pieces))
            covered.extend(pieces)
    return owned


def contains_block(pieces: List[Tuple[int, int]], block: int) -> bool:
    return any(lo <= block <= hi for lo, hi in pieces)


def summarize_morpho_events(events: Iterable[Dict[str, Any]]) -> Dict[str, Any]:
    seen, callers, txs, samples = set(), set(), set(), []
    caller_counts: Dict[str, int] = {}
    for event in events:
        topics = event.get("topics", [])
        if event.get("address", "").lower() != MORPHO or len(topics) != 4 or topics[0].lower() != LIQUIDATE:
            continue
        if any(not isinstance(t, str) or len(t) != 66 or t[2:26].lower() != "0" * 24 for t in topics[2:4]):
            continue
        key = (event.get("blockHash", "").lower(), as_int(event.get("logIndex", "0x0")))
        if key in seen: continue
        seen.add(key)
        caller = "0x" + topics[2][-40:].lower()
        borrower = "0x" + topics[3][-40:].lower()
        tx = event.get("transactionHash", "").lower()
        callers.add(caller); txs.add(tx); caller_counts[caller] = caller_counts.get(caller, 0) + 1
        if tx and len(samples) < 5: samples.append({"tx_hash": tx, "caller": caller, "borrower": borrower,
                                                        "block_number": as_int(event["blockNumber"])})
    return {"status": "raw_verified", "emitter": MORPHO, "topic0": LIQUIDATE,
            "caller_topic_index": 2, "borrower_topic_index": 3, "liquidation_events": len(seen),
            "transactions": len(txs), "unique_callers_competitors": len(callers),
            "unique_caller_addresses": sorted(callers),
            "caller_event_counts_top20": sorted(caller_counts.items(), key=lambda x: (-x[1], x[0]))[:20],
            "sample_transactions": samples}


def analyze_morpho_events(event_dir: Path | None) -> Dict[str, Any]:
    if event_dir is None:
        return {"status": "not_collected", "unique_callers": None, "events": None, "transactions": None}
    manifest = [json.loads(x) for x in (event_dir / "manifest.jsonl").read_text().splitlines() if x.strip()]
    leaves = [r for r in manifest if r.get("ok") and r.get("leaf_success")]
    events = []
    for row in leaves:
        with gzip.open(row["raw_path"], "rt", encoding="utf-8") as stream:
            payload = json.load(stream)
        events.extend(payload.get("response", {}).get("result", []))
    result = summarize_morpho_events(events)
    window = json.loads((event_dir / "window.json").read_text())
    lo, hi = int(window["start_block"]), int(window["head_block"])
    merged: List[List[int]] = []
    for row in sorted(leaves, key=lambda r: (r["from_block"], r["to_block"])):
        a, b = max(lo, int(row["from_block"])), min(hi, int(row["to_block"]))
        if a > b: continue
        if not merged or a > merged[-1][1] + 1: merged.append([a, b])
        else: merged[-1][1] = max(merged[-1][1], b)
    gaps=[]; cursor=lo
    for a,b in merged:
        if a>cursor:gaps.append([cursor,a-1])
        cursor=max(cursor,b+1)
    if cursor<=hi:gaps.append([cursor,hi])
    result.update({"covered_blocks":sum(b-a+1 for a,b in merged),"total_blocks":hi-lo+1,
                   "full_window_complete":not gaps,"gap_ranges":gaps,"manifest_rows":len(manifest)})
    return result


def price_metadata_from_data(quote_data: Dict[str, Any]) -> Tuple[Dict[str, str], Dict[str, int], Dict[str, Dict[str, Any]]]:
    symbols: Dict[str, str] = {}
    decimals: Dict[str, int] = {}
    prices: Dict[str, Dict[str, Any]] = {}
    for row in quote_data.get("tokens", []):
        address = row["address"].lower()
        if row.get("metadata_consistent_across_returned_markets") and row.get("decimals") is not None:
            symbols[address] = row.get("symbol") or "UNKNOWN"
            decimals[address] = int(row["decimals"])
            if row.get("price_usd") is not None:
                prices[address] = row
    return symbols, decimals, prices


def token_in_scope(token: str, token_scope: set[str], all_transfer_scope: bool) -> bool:
    return all_transfer_scope or token.lower() in token_scope


def validate_daily_ranges(ranges: List[Dict[str, Any]], start: int, end: int) -> bool:
    cursor = start
    for row in sorted(ranges, key=lambda r: int(r["from_block"])):
        if int(row["from_block"]) != cursor or int(row["to_block"]) < cursor:
            return False
        cursor = int(row["to_block"]) + 1
    return cursor == end + 1


def daily_data_coverage(daily_ranges: List[Dict[str, Any]], covered_ranges: List[Tuple[int, int]]) -> Dict[str, Dict[str, Any]]:
    """Count scanned blocks inside each actual UTC day; header partition is not scan coverage."""
    result = {}
    ordered = sorted(covered_ranges)
    for row in daily_ranges:
        lo, hi = int(row["from_block"]), int(row["to_block"])
        cursor = lo
        covered = 0
        for a, b in ordered:
            if b < cursor:
                continue
            if a > hi:
                break
            a, b = max(a, lo), min(b, hi)
            if b >= cursor:
                covered += b - max(a, cursor) + 1
                cursor = max(cursor, b + 1)
            if cursor > hi:
                break
        total = hi - lo + 1
        result[str(row["utc_date"])] = {"covered_blocks": covered, "total_blocks": total,
                                        "day_coverage_complete": covered == total}
    return result


def _apply_chunk(conn: sqlite3.Connection, deltas: Dict[Tuple[str, str], Dict[str, Any]]) -> None:
    cur = conn.cursor()
    def big_add(a, b): return str(int(a or 0) + int(b or 0))
    def big_gt(a, b): return int(a or 0) > int(b or 0)
    conn.create_function("big_add", 2, big_add)
    conn.create_function("big_gt", 2, big_gt)
    for (token, address), row in deltas.items():
        cur.execute("""INSERT INTO asset_net(token,address,delta,gross_in,gross_out,sample_amount,sample_tx)
                      VALUES(?,?,?,?,?,?,?)
                      ON CONFLICT(token,address) DO UPDATE SET
                      delta=big_add(asset_net.delta,excluded.delta),
                      gross_in=big_add(asset_net.gross_in,excluded.gross_in),
                      gross_out=big_add(asset_net.gross_out,excluded.gross_out),
                      sample_tx=CASE WHEN big_gt(excluded.sample_amount,asset_net.sample_amount) THEN excluded.sample_tx ELSE asset_net.sample_tx END,
                      sample_amount=CASE WHEN big_gt(excluded.sample_amount,asset_net.sample_amount) THEN excluded.sample_amount ELSE asset_net.sample_amount END""",
                   (token, address, str(row["delta"]), str(row["gross_in"]), str(row["gross_out"]), str(row["sample_amount"]), row["sample_tx"]))
    conn.commit()


def _apply_day_chunk(conn: sqlite3.Connection, deltas: Dict[Tuple[str, str, str], Dict[str, Any]]) -> None:
    cur = conn.cursor()
    conn.create_function("big_add", 2, lambda a, b: str(int(a or 0) + int(b or 0)))
    for (day, token, address), row in deltas.items():
        cur.execute("""INSERT INTO asset_day_net(day,token,address,delta,gross_in,gross_out) VALUES(?,?,?,?,?,?)
                      ON CONFLICT(day,token,address) DO UPDATE SET
                      delta=big_add(asset_day_net.delta,excluded.delta),
                      gross_in=big_add(asset_day_net.gross_in,excluded.gross_in),
                      gross_out=big_add(asset_day_net.gross_out,excluded.gross_out)""",
                    (day, token, address, str(row["delta"]), str(row["gross_in"]), str(row["gross_out"])))
    conn.commit()


def analyze(run_dir: Path, out_dir: Path, decimals_file: Path | None = None,
            event_dir: Path | None = None, price_file: Path | None = None,
            daily_boundaries_file: Path | None = None) -> Dict[str, Any]:
    window = json.loads((run_dir / "window.json").read_text())
    token_meta = json.loads((run_dir / "tokens.json").read_text())
    all_transfer_scope = token_meta.get("scope_kind") == "all_erc20_transfer_topic_logs"
    token_scope = {str(address).lower() for address in token_meta["addresses"]}
    manifest = [json.loads(line) for line in (run_dir / "manifest.jsonl").read_text().splitlines() if line.strip()]
    selected = owned_pieces(manifest)
    coverage_ranges = [span for _, spans in selected for span in spans]
    start_block, head_block = int(window["start_block"]), int(window["head_block"])
    merged_coverage: List[List[int]] = []
    for lo, hi in sorted(coverage_ranges):
        if not merged_coverage or lo > merged_coverage[-1][1] + 1:
            merged_coverage.append([lo, hi])
        else:
            merged_coverage[-1][1] = max(merged_coverage[-1][1], hi)
    gaps = []
    cursor = start_block
    for lo, hi in merged_coverage:
        lo, hi = max(lo, start_block), min(hi, head_block)
        if lo > cursor:
            gaps.append([cursor, lo - 1])
        cursor = max(cursor, hi + 1)
    if cursor <= head_block:
        gaps.append([cursor, head_block])
    covered_blocks = sum(max(0, min(hi, head_block) - max(lo, start_block) + 1) for lo, hi in merged_coverage)
    total_blocks = head_block - start_block + 1
    full_window_complete = covered_blocks == total_blocks and not gaps
    daily_data = json.loads(daily_boundaries_file.read_text()) if daily_boundaries_file else {}
    if daily_boundaries_file and daily_data.get("source_window") != window:
        raise ValueError("daily boundary source window differs from frozen scan")
    daily_ranges = daily_data.get("daily_block_ranges", [])
    daily_partition_complete = bool(daily_ranges) and validate_daily_ranges(daily_ranges, start_block, head_block)
    if daily_boundaries_file and not daily_partition_complete:
        raise ValueError("daily UTC ranges do not form a complete contiguous frozen-window partition")
    daily_starts = [int(row["from_block"]) for row in daily_ranges]
    daily_coverage = daily_data_coverage(daily_ranges, coverage_ranges) if daily_ranges else {}
    out_dir.mkdir(parents=True, exist_ok=False)
    db = sqlite3.connect(out_dir / "balances.sqlite3")
    db.execute("CREATE TABLE asset_net(token TEXT,address TEXT,delta TEXT,gross_in TEXT,gross_out TEXT,sample_amount TEXT,sample_tx TEXT,PRIMARY KEY(token,address))")
    db.execute("CREATE TABLE asset_day_net(day TEXT,token TEXT,address TEXT,delta TEXT,gross_in TEXT,gross_out TEXT,PRIMARY KEY(day,token,address))")
    db.execute("CREATE TABLE log_keys(block_hash TEXT NOT NULL,log_index INTEGER NOT NULL,PRIMARY KEY(block_hash,log_index)) WITHOUT ROWID")
    db.execute("CREATE TEMP TABLE stage(block_number INTEGER,block_hash TEXT,log_index INTEGER,token TEXT,src TEXT,dst TEXT,amount TEXT,tx_hash TEXT,PRIMARY KEY(block_hash,log_index)) WITHOUT ROWID")
    db.commit()
    logs_count = 0
    for record, pieces in selected:
        raw_path = Path(record["raw_path"])
        with gzip.open(raw_path, "rt", encoding="utf-8") as stream:
            payload = json.load(stream)
        rpc_result = payload["response"]["result"]
        staged = []
        for log in rpc_result:
            block = as_int(log["blockNumber"])
            if not contains_block(pieces, block):
                continue
            topics = log.get("topics", [])
            if not is_standard_erc20_transfer(log):
                continue
            if topics[0].lower() != payload["params"][0]["topics"][0].lower():
                continue
            token = log["address"].lower()
            if not token_in_scope(token, token_scope, all_transfer_scope):
                continue
            src, dst = "0x" + topics[1][-40:].lower(), "0x" + topics[2][-40:].lower()
            amount = as_int(log["data"])
            tx_hash = log["transactionHash"].lower()
            staged.append((block, str(log["blockHash"]).lower(), as_int(log["logIndex"]), token, src, dst, str(amount), tx_hash))
        cur = db.cursor()
        cur.execute("DELETE FROM stage")
        cur.executemany("INSERT OR IGNORE INTO stage VALUES(?,?,?,?,?,?,?,?)", staged)
        fresh = cur.execute("SELECT s.block_number,s.block_hash,s.log_index,s.token,s.src,s.dst,s.amount,s.tx_hash FROM stage s LEFT JOIN log_keys k ON k.block_hash=s.block_hash AND k.log_index=s.log_index WHERE k.block_hash IS NULL").fetchall()
        cur.execute("INSERT OR IGNORE INTO log_keys SELECT block_hash,log_index FROM stage")
        local: Dict[Tuple[str, str], Dict[str, Any]] = {}
        local_days: Dict[Tuple[str, str, str], Dict[str, Any]] = {}
        for block, _block_hash, _log_index, token, src, dst, amount_raw, tx_hash in fresh:
            amount = int(amount_raw)
            logs_count += 1
            if src != ZERO:
                row = local.setdefault((token, src), {"delta": 0, "gross_in": 0, "gross_out": 0, "sample_amount": 0, "sample_tx": ""})
                row["delta"] -= amount
                row["gross_out"] += amount
            if dst != ZERO:
                row = local.setdefault((token, dst), {"delta": 0, "gross_in": 0, "gross_out": 0, "sample_amount": 0, "sample_tx": ""})
                row["delta"] += amount
                row["gross_in"] += amount
                if amount > row["sample_amount"]:
                    row["sample_amount"], row["sample_tx"] = amount, tx_hash
            if daily_starts:
                day_idx = bisect.bisect_right(daily_starts, block) - 1
                if day_idx >= 0 and block <= int(daily_ranges[day_idx]["to_block"]):
                    day = str(daily_ranges[day_idx]["utc_date"])
                    if src != ZERO:
                        drow = local_days.setdefault((day, token, src), {"delta": 0, "gross_in": 0, "gross_out": 0})
                        drow["delta"] -= amount; drow["gross_out"] += amount
                    if dst != ZERO:
                        drow = local_days.setdefault((day, token, dst), {"delta": 0, "gross_in": 0, "gross_out": 0})
                        drow["delta"] += amount; drow["gross_in"] += amount
        _apply_chunk(db, local)
        if local_days: _apply_day_chunk(db, local_days)
    symbols, decimals = {}, {}
    if decimals_file is not None:
        evidence = json.loads(decimals_file.read_text())
        for row in evidence.get("rows", []):
            result = row.get("response", {}).get("result")
            if row.get("error") is None and isinstance(result, str) and result.startswith("0x") and len(result) >= 4:
                decimals[row["address"].lower()] = int(result, 16)
    prices: Dict[str, Dict[str, Any]] = {}
    if price_file is not None:
        quote_data = json.loads(price_file.read_text())
        api_symbols, api_decimals, prices = price_metadata_from_data(quote_data)
        symbols.update(api_symbols)
        decimals.update(api_decimals)
    rows = db.execute("SELECT token,address,delta,gross_in,gross_out,sample_amount,sample_tx FROM asset_net ORDER BY address,token")
    participants: Dict[str, int] = {}
    per_token_heaps: Dict[str, List[Tuple[int, str, Dict[str, Any]]]] = {}
    rank_heap: List[Tuple[Decimal, str, Dict[str, Any]]] = []
    current_address = None
    current_item: Dict[str, Any] | None = None

    def finalize_address(item: Dict[str, Any] | None) -> None:
        if item is None or item["priceable_transfer_delta_usd_snapshot"] <= 0:
            return
        heapq.heappush(rank_heap, (item["priceable_transfer_delta_usd_snapshot"], item["address"], item))
        if len(rank_heap) > 20:
            heapq.heappop(rank_heap)

    for token, address, delta, gross_in, gross_out, sample_amount, sample_tx in rows:
        if current_address != address:
            finalize_address(current_item)
            current_address = address
            current_item = {"address": address, "assets": {},
                            "priceable_transfer_delta_usd_snapshot": Decimal(0),
                            "priced_assets": [], "unpriced_assets": []}
        participants[token] = participants.get(token, 0) + (int(delta) != 0)
        if int(delta) > 0:
            token_decimals = decimals.get(token)
            token_row = {"address": address, "net_raw": delta,
                "net_units": str(token_units(delta, token_decimals)) if token_decimals is not None else None,
                "decimals": token_decimals, "gross_in_raw": gross_in, "gross_out_raw": gross_out,
                "largest_inflow_tx": sample_tx}
            token_heap = per_token_heaps.setdefault(token, [])
            heapq.heappush(token_heap, (int(delta), address, token_row))
            if len(token_heap) > 20:
                heapq.heappop(token_heap)
        if int(delta) != 0:
            item = current_item
            token_decimals = decimals.get(token)
            quote = prices.get(token)
            item["assets"][token] = {"symbol": symbols.get(token, "UNKNOWN"), "decimals": token_decimals,
                                     "net_raw": delta,
                                     "net_units": (str(token_units(delta, token_decimals)) if token_decimals is not None else None),
                                     "gross_in_raw": gross_in, "gross_out_raw": gross_out,
                                     "largest_inflow_tx": sample_tx,
                                     "quote_price_usd": quote.get("price_usd") if quote else None,
                                     "quote_state_utc": quote.get("quote_state_utc") if quote else None}
            if quote:
                value = usd_from_raw(delta, token_decimals, quote["price_usd"])
                item["priceable_transfer_delta_usd_snapshot"] = decimal_add(item["priceable_transfer_delta_usd_snapshot"], value)
                item["priced_assets"].append(token)
            else:
                item["unpriced_assets"].append(token)
    finalize_address(current_item)
    per_token = {token: [entry[2] for entry in sorted(heap, key=lambda x: (-x[0], x[1]))]
                 for token, heap in per_token_heaps.items()}
    morpho_census = analyze_morpho_events(event_dir)
    morpho_callers = set(morpho_census.get("unique_caller_addresses", []))
    usd_rank = [entry[2] for entry in sorted(rank_heap,
                 key=lambda x: (-x[0], x[1]))]
    for item in usd_rank:
        item["address_is_observed_morpho_liquidation_caller"] = item["address"] in morpho_callers
    daily_rows = []
    if daily_ranges and usd_rank:
        ranked_addresses = [r["address"] for r in usd_rank]
        placeholders = ",".join("?" for _ in ranked_addresses)
        query = f"SELECT day,token,address,delta,gross_in,gross_out FROM asset_day_net WHERE address IN ({placeholders}) ORDER BY address,day,token"
        address_days: Dict[str, Dict[str, Any]] = {a: {} for a in ranked_addresses}
        for day, token, address, delta, gross_in, gross_out in db.execute(query, ranked_addresses):
            rec = address_days[address].setdefault(day, {"active": False, "signed_token_deltas": {}, "priceable_usd_delta_snapshot": Decimal(0), "unpriced_assets": []})
            rec["active"] = rec["active"] or int(gross_in) > 0 or int(gross_out) > 0
            token_decimals = decimals.get(token); quote = prices.get(token)
            net_units = token_units(delta, token_decimals) if token_decimals is not None else None
            usd_value = usd_from_raw(delta, token_decimals, quote["price_usd"]) if quote and token_decimals is not None else None
            rec["signed_token_deltas"][token] = {"symbol": symbols.get(token, "UNKNOWN"), "net_raw": delta,
                "net_units": str(net_units) if net_units is not None else None,
                "gross_in_raw": gross_in, "gross_out_raw": gross_out,
                "price_usd_snapshot": quote.get("price_usd") if quote else None,
                "quote_state_utc": quote.get("quote_state_utc") if quote else None,
                "usd_delta_snapshot": str(usd_value) if usd_value is not None else None}
            if usd_value is not None: rec["priceable_usd_delta_snapshot"] = decimal_add(rec["priceable_usd_delta_snapshot"], usd_value)
            else: rec["unpriced_assets"].append(token)
        for rank, row in enumerate(usd_rank, 1):
            days = []
            all_days = [str(r["utc_date"]) for r in daily_ranges]
            for day in all_days:
                entry = address_days[row["address"]].get(day, {"active": False, "signed_token_deltas": {},
                    "priceable_usd_delta_snapshot": Decimal(0), "unpriced_assets": []})
                value = entry["priceable_usd_delta_snapshot"]
                coverage = daily_coverage[day]
                has_coverage = coverage["covered_blocks"] > 0
                observed_active = entry["active"] if has_coverage else None
                day_complete = coverage["day_coverage_complete"]
                days.append({"utc_date": day, **coverage,
                             "active": observed_active if day_complete else None,
                             "observed_activity_in_covered_blocks": observed_active,
                             "signed_token_deltas": entry["signed_token_deltas"],
                             "priceable_usd_delta_snapshot": str(value) if day_complete else None,
                             "observed_partial_priceable_usd_delta_snapshot": str(value) if has_coverage and not day_complete else None,
                             "unpriced_assets": sorted(set(entry["unpriced_assets"]))})
            daily_rows.append({"rank": rank, "address": row["address"], "daily": days,
                               "active_days": (sum(x["active"] is True for x in days)
                                               if all(x["day_coverage_complete"] for x in days) else None),
                               "active_days_lower_bound": sum(x["observed_activity_in_covered_blocks"] is True for x in days),
                               "active_days_unknown": sum(not x["day_coverage_complete"] for x in days),
                               "positive_token_days_complete_only": sum(x["day_coverage_complete"] and any(int(v["net_raw"]) > 0 for v in x["signed_token_deltas"].values()) for x in days),
                               "negative_token_days_complete_only": sum(x["day_coverage_complete"] and any(int(v["net_raw"]) < 0 for v in x["signed_token_deltas"].values()) for x in days),
                               "positive_priceable_days_complete_only": sum(x["day_coverage_complete"] and Decimal(x["priceable_usd_delta_snapshot"]) > 0 for x in days),
                               "negative_priceable_days_complete_only": sum(x["day_coverage_complete"] and Decimal(x["priceable_usd_delta_snapshot"]) < 0 for x in days)})
    for item in usd_rank:
        item["priceable_transfer_delta_usd_snapshot"] = str(item["priceable_transfer_delta_usd_snapshot"])
    quote_times = sorted({str(row["quote_state_utc"]) for row in prices.values() if row.get("quote_state_utc")})
    summary = {"window": window, "token_scope": token_meta, "coverage_records": len(manifest),
               "successful_leaf_files": len(selected), "deduplicated_by_nonoverlap_block_ranges": True,
               "covered_blocks": min(covered_blocks, total_blocks), "total_blocks": total_blocks,
               "coverage_fraction": (covered_blocks / total_blocks if total_blocks else 0),
               "full_window_complete": full_window_complete, "gap_ranges": gaps,
               "scope_kind": token_meta.get("scope_kind", "fixed_token_addresses"),
               "all_erc20_transfer_topic_logs": all_transfer_scope,
               "observed_token_contract_count": db.execute("SELECT COUNT(DISTINCT token) FROM asset_net").fetchone()[0],
               "transfer_logs_analyzed": logs_count, "distinct_nonzero_delta_addresses_per_token": participants,
               "decimals_evidence_file": str(decimals_file) if decimals_file else None,
               "price_evidence_file": str(price_file) if price_file else None,
               "price_quote_time_range_utc": [quote_times[0], quote_times[-1]] if quote_times else None,
               "price_quote_sync_limit": "latest available per-token Morpho state timestamps differ; cross-asset values are not a synchronized historical mark",
               "daily_boundary_evidence_file": str(daily_boundaries_file) if daily_boundaries_file else None,
               "daily_flow_time_basis": "actual UTC midnight block-header boundaries" if daily_boundaries_file else "UNKNOWN; not computed",
               "daily_partition_complete": daily_partition_complete,
               "daily_transfer_coverage_complete": bool(daily_coverage) and all(x["day_coverage_complete"] for x in daily_coverage.values()),
               "daily_top20_signed_flow": daily_rows,
               "ranking_basis": "partial cross-asset Top20 by priceable net Transfer delta at each token's latest Morpho market-state quote; unpriced legs omitted and ranking is incomplete, not profit",
               "price_valuation_semantics": "USD value of seven-day net Transfer delta at latest returned Morpho market state priceUsd per token; not historical per-transfer valuation, omits unpriced token legs and all gas/cost basis/liabilities",
               "cashflow_causality_limit": "address overlap with a Liquidate caller is descriptive only; no tx-level attribution of any net transfer delta to liquidation proceeds is inferred",
               "priceable_usd": "partial; see top20 rows; incomplete token coverage is explicit",
               "top20_addresses_by_priceable_transfer_delta_usd_snapshot": usd_rank,
               "per_token_top20_positive_net_transfer_delta": per_token,
               "mechanisms": {"verified_morpho_liquidations": "see separately captured event corpus; Transfer legs are cashflow corroboration only",
                              "reward_bounty_rebate_airdrop_market_making_bridge_custody_treasury": "UNKNOWN; no event/address proof in this scope"},
               "morpho_liquidation_census": morpho_census}
    (out_dir / "analysis.json").write_text(json.dumps(summary, indent=2) + "\n")
    db.close()
    return summary


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--run-dir", required=True)
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--decimals-file")
    ap.add_argument("--event-dir")
    ap.add_argument("--price-file")
    ap.add_argument("--daily-boundaries-file")
    args = ap.parse_args()
    result = analyze(Path(args.run_dir), Path(args.out_dir), Path(args.decimals_file) if args.decimals_file else None,
                     Path(args.event_dir) if args.event_dir else None,
                     Path(args.price_file) if args.price_file else None,
                     Path(args.daily_boundaries_file) if args.daily_boundaries_file else None)
    print(json.dumps({"analyzed_logs": result["transfer_logs_analyzed"], "tokens_with_positive_net_delta": len(result["per_token_top20_positive_net_transfer_delta"]),
                      "successful_leaf_files": result["successful_leaf_files"], "output": str(Path(args.out_dir) / "analysis.json")}, sort_keys=True))

if __name__ == "__main__":
    main()
