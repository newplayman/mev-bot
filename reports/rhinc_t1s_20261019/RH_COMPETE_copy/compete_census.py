#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
SPEC RH_COMPETE: RH Morpho Boundary Window Competitor Census
All offline read-only analysis using local RPC http://127.0.0.1:8547
"""

import os
import sys
import json
import gzip
import time
import math
import argparse
from collections import defaultdict, Counter
import concurrent.futures
import requests
from Crypto.Hash import keccak

# ----------------- Configuration & Constants -----------------
BASE_DIR = "/data2/rh_compete_20261019"
CACHE_DIR = os.path.join(BASE_DIR, "cache")
BOUNDARY_ROWS_PATH = "/data2/rh_boundary_20261019/boundary_rows.jsonl"
ENRICHED_EVENTS_PATH = "/data2/rhinc_b_lead/enriched_events_322.json"
RPC_URL = "http://127.0.0.1:8547"

MORPHO_ADDR = "0x9d53d5e3bd5e8d4cbfa6db1ca238aea02e651010".lower()
LIQUIDATE_SELECTOR = "d8eabcb8"
LIQUIDATE_TOPIC0 = "0xa4946ede45d0c6f06a0f5ce92c9ad3b4751452d2fe0e25010783bcab57a67e41".lower()
ETH_PRICE_USD = 2490.0

def k256(b):
    k = keccak.new(digest_bits=256)
    k.update(b)
    return "0x" + k.hexdigest()

def log(msg):
    ts = time.strftime("%Y-%m-%d %H:%M:%S")
    line = f"[{ts}] {msg}"
    print(line, flush=True)
    with open(os.path.join(BASE_DIR, "run.log"), "a", encoding="utf-8") as f:
        f.write(line + "\n")

# ----------------- Data Structures -----------------
class EventMeta:
    def __init__(self, raw_row, enriched=None):
        self.raw = raw_row
        self.enriched = enriched or {}
        self.event_index = raw_row.get("event_index")
        self.tx_hash = raw_row.get("tx_hash", "").lower()
        self.log_index = int(raw_row.get("log_index", 0))
        self.event_key = f"{self.tx_hash}:{self.log_index}"
        self.category = raw_row.get("category", "")
        self.status = raw_row.get("status", "")
        self.market_id = raw_row.get("market_id", "").lower()
        self.borrower = raw_row.get("borrower", "").lower()
        self.event_block_N = raw_row.get("event_block_N")
        self.event_ts_N = raw_row.get("event_ts_N")
        self.B_star = raw_row.get("B_star")
        self.T_star = raw_row.get("T_star")
        self.B_star_ts = raw_row.get("B_star_ts")
        self.delta_B = raw_row.get("delta_B", 0)
        self.winner_tx_index = raw_row.get("winner_tx_index")
        self.winner_eoa = raw_row.get("winner_eoa", "").lower()
        self.winner_to = raw_row.get("winner_to", "").lower()
        
        # Gross incentive USD
        self.loan_symbol = self.enriched.get("loan_symbol", "")
        self.gross_incentive_raw = self.enriched.get("gross_incentive", 0)
        if self.loan_symbol in ("USDG", "USDC"):
            self.gross_incentive_usd = self.gross_incentive_raw / 1e6
        else:
            self.gross_incentive_usd = None # UNKNOWN for SPCX without public price

        # Window calculation
        self.is_valid = (self.status == "OK" and not ("CATEGORY_3" in self.category))
        if self.is_valid:
            N = self.event_block_N
            B = self.B_star
            if self.category == "CATEGORY_1_AT_N_MINUS_1" and self.delta_B > 20:
                self.win_lo = N - 20
                self.win_hi = N + 10
            else:
                self.win_lo = min(B, N) - 20
                self.win_hi = max(B, N) + 10
        else:
            self.win_lo = None
            self.win_hi = None

# ----------------- RPC Helpers -----------------
def check_node_sync():
    """Verify node head is not lagging wall clock > 50 blocks (approx 5s)"""
    try:
        r = requests.post(RPC_URL, json={"jsonrpc":"2.0","method":"eth_getBlockByNumber","params":["latest", False],"id":1}, timeout=5).json()
        blk = r["result"]
        ts = int(blk["timestamp"], 16)
        now = time.time()
        diff = now - ts
        # If wall clock diff > 5 seconds (50 blocks at 10 blk/s)
        if diff > 5.0:
            log(f"WARNING: Node head timestamp {ts} is lagging wall clock {now:.0f} by {diff:.1f}s (>50 blocks). Pausing 10s...")
            time.sleep(10)
    except Exception as exc:
        log(f"WARNING: check_node_sync failed: {exc}")

def fetch_single_block(block_num):
    """Fetch trace, block, receipts for a single block and write compressed cache."""
    cache_path = os.path.join(CACHE_DIR, f"{block_num}.json.gz")
    if os.path.exists(cache_path) and os.path.getsize(cache_path) > 50:
        return block_num, True

    s = requests.Session()
    hex_b = hex(block_num)
    retries = 5
    for attempt in range(retries):
        try:
            # 1. eth_getBlockByNumber
            r_blk = s.post(RPC_URL, json={"jsonrpc":"2.0","method":"eth_getBlockByNumber","params":[hex_b, True],"id":1}, timeout=30).json()
            if "error" in r_blk or not r_blk.get("result"):
                raise RuntimeError(f"eth_getBlockByNumber error: {r_blk.get('error')}")
            blk_data = r_blk["result"]

            # 2. eth_getBlockReceipts
            r_rcpt = s.post(RPC_URL, json={"jsonrpc":"2.0","method":"eth_getBlockReceipts","params":[hex_b],"id":2}, timeout=30).json()
            receipts_data = r_rcpt.get("result")
            if receipts_data is None:
                # Fallback to individual receipts if batch receipts returned null
                receipts_data = []
                for tx in blk_data.get("transactions", []):
                    r_single = s.post(RPC_URL, json={"jsonrpc":"2.0","method":"eth_getTransactionReceipt","params":[tx["hash"]],"id":20}, timeout=15).json()
                    receipts_data.append(r_single.get("result", {}))

            # 3. debug_traceBlockByNumber
            r_tr = s.post(RPC_URL, json={"jsonrpc":"2.0","method":"debug_traceBlockByNumber","params":[hex_b, {"tracer":"callTracer"}],"id":3}, timeout=60).json()
            if "error" in r_tr:
                raise RuntimeError(f"debug_traceBlockByNumber error: {r_tr.get('error')}")
            traces_data = r_tr.get("result", [])

            # Package data compactly
            cleaned_txs = []
            for tx in blk_data.get("transactions", []):
                cleaned_txs.append({
                    "hash": tx.get("hash", "").lower(),
                    "from": tx.get("from", "").lower(),
                    "to": tx.get("to", "").lower() if tx.get("to") else "",
                    "input": tx.get("input", ""),
                    "transactionIndex": int(tx.get("transactionIndex", "0x0"), 16),
                })

            cleaned_rcpts = []
            for rc in (receipts_data or []):
                cleaned_rcpts.append({
                    "transactionHash": rc.get("transactionHash", "").lower(),
                    "transactionIndex": int(rc.get("transactionIndex", "0x0"), 16),
                    "status": int(rc.get("status", "0x0"), 16),
                    "gasUsed": int(rc.get("gasUsed", "0x0"), 16),
                    "effectiveGasPrice": int(rc.get("effectiveGasPrice", "0x0"), 16),
                    "logs": rc.get("logs", []),
                })

            block_record = {
                "number": block_num,
                "timestamp": int(blk_data.get("timestamp", "0x0"), 16),
                "transactions": cleaned_txs,
                "receipts": cleaned_rcpts,
                "traces": traces_data,
            }

            tmp_path = cache_path + f".tmp.{os.getpid()}"
            with gzip.open(tmp_path, "wt", encoding="utf-8") as f_out:
                json.dump(block_record, f_out)
            os.replace(tmp_path, cache_path)
            return block_num, True

        except Exception as exc:
            if attempt == retries - 1:
                log(f"ERROR: Failed block {block_num} after {retries} retries: {exc}")
                return block_num, False
            time.sleep(0.5 * (2 ** attempt))

def fetch_all_blocks(unique_blocks, max_blocks=None):
    """Fetch blocks concurrently with 4 workers and nice -n 10."""
    os.nice(10)
    to_fetch = [b for b in unique_blocks if not (os.path.exists(os.path.join(CACHE_DIR, f"{b}.json.gz")) and os.path.getsize(os.path.join(CACHE_DIR, f"{b}.json.gz")) > 50)]
    log(f"Total required blocks: {len(unique_blocks)}, already cached: {len(unique_blocks) - len(to_fetch)}, remaining to fetch: {len(to_fetch)}")
    
    if max_blocks and max_blocks < len(to_fetch):
        to_fetch = to_fetch[:max_blocks]
        log(f"Limiting fetch batch to {len(to_fetch)} blocks")

    if not to_fetch:
        log("All blocks are already cached!")
        return

    check_node_sync()

    batch_size = 20
    workers = 4
    t0 = time.time()
    completed = 0
    failed = 0

    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as executor:
        for i in range(0, len(to_fetch), batch_size):
            chunk = to_fetch[i : i + batch_size]
            futures = [executor.submit(fetch_single_block, b) for b in chunk]
            for fut in concurrent.futures.as_completed(futures):
                b_num, success = fut.result()
                if success:
                    completed += 1
                else:
                    failed += 1
            if completed % 200 == 0 or completed == len(to_fetch):
                elapsed = time.time() - t0
                rate = completed / elapsed if elapsed > 0 else 0
                pct = (completed / len(to_fetch)) * 100
                log(f"Fetch progress: {completed}/{len(to_fetch)} ({pct:.1f}%) | Speed: {rate:.1f} blk/s | Failed: {failed}")
                check_node_sync()

    elapsed = time.time() - t0
    log(f"Fetch phase completed in {elapsed:.1f}s. Total fetched: {completed}, Failed: {failed}")

# ----------------- Attribution & Parsing -----------------
def extract_revert_reason(call_res):
    """Extract revert reason from call frame result or output."""
    if not call_res:
        return None
    if call_res.get("revertReason"):
        return call_res["revertReason"]
    out = call_res.get("output", "")
    if out and isinstance(out, str) and out.startswith("0x"):
        out_hex = out[2:]
        # Error(string) selector 0x08c379a0
        if out_hex.startswith("08c379a0") and len(out_hex) >= 8 + 64:
            try:
                str_len = int(out_hex[72:136], 16)
                str_data = bytes.fromhex(out_hex[136 : 136 + str_len * 2]).decode("utf-8", errors="replace")
                return str_data
            except Exception:
                pass
        # Panic(uint256) selector 0x4e487b71
        elif out_hex.startswith("4e487b71") and len(out_hex) >= 8 + 64:
            code = int(out_hex[8:72], 16)
            return f"Panic({code})"
    return call_res.get("error")

def walk_call_frames(node):
    """Recursively yield all frames in callTracer tree."""
    if not isinstance(node, dict):
        return
    yield node
    for child in node.get("calls", []):
        yield from walk_call_frames(child)

def analyze_block_attempts(block_data, events_for_block):
    """
    Given a block data and the list of EventMeta listening to this block,
    attribute txs to events according to STRONG, WEAK, WINNER.
    """
    block_num = block_data["number"]
    block_ts = block_data["timestamp"]
    txs = block_data.get("transactions", [])
    rcpts = block_data.get("receipts", [])
    traces = block_data.get("traces", [])

    rcpt_map = {r["transactionHash"].lower(): r for r in rcpts}
    trace_map = {}
    for tr in traces:
        if isinstance(tr, dict) and "txHash" in tr:
            trace_map[tr["txHash"].lower()] = tr.get("result", {})

    attempts_found = []

    for tx in txs:
        tx_hash = tx["hash"].lower()
        tx_from = tx["from"].lower()
        tx_to = tx["to"].lower() if tx.get("to") else ""
        tx_input = tx.get("input", "").lower()
        tx_idx = tx["transactionIndex"]

        rcpt = rcpt_map.get(tx_hash, {})
        rcpt_status = rcpt.get("status", 0)
        gas_used = rcpt.get("gasUsed", 0)
        gas_price = rcpt.get("effectiveGasPrice", 0)
        logs = rcpt.get("logs", [])

        call_tree = trace_map.get(tx_hash, {})
        frames = list(walk_call_frames(call_tree)) if call_tree else []

        revert_reason = None
        if rcpt_status == 0:
            revert_reason = extract_revert_reason(call_tree)

        morpho_frames = [f for f in frames if f.get("to", "").lower() == MORPHO_ADDR]

        for ev in events_for_block:
            tier = None
            is_liquidated = False
            matched_frame = None

            # 1. Check WINNER
            if tx_hash == ev.tx_hash:
                borrower_padded = "0x" + "0" * 24 + ev.borrower[2:]
                for lg in logs:
                    t = [x.lower() for x in lg.get("topics", [])]
                    if len(t) >= 4 and t[0] == LIQUIDATE_TOPIC0:
                        if t[1] == ev.market_id and t[3] == borrower_padded:
                            tier = "WINNER"
                            is_liquidated = True
                            matched_frame = {"type": "WINNER_LOG", "logIndex": int(lg.get("logIndex", "0x0"), 16)}
                            break

            # 2. Check STRONG
            if tier != "WINNER":
                for f in morpho_frames:
                    inp = f.get("input", "")
                    inp_hex = inp[2:] if inp.startswith("0x") else inp
                    if len(inp_hex) >= 8 + 392 and inp_hex[:8].lower() == LIQUIDATE_SELECTOR:
                        market_params_hex = inp_hex[8 : 8 + 320]
                        borrower_word_hex = inp_hex[8 + 320 : 8 + 384]
                        calc_id = k256(bytes.fromhex(market_params_hex)).lower()
                        calc_borrower = ("0x" + borrower_word_hex[-40:]).lower()

                        if calc_id == ev.market_id and calc_borrower == ev.borrower:
                            tier = "STRONG"
                            matched_frame = {
                                "to": f.get("to", "").lower(),
                                "selector": LIQUIDATE_SELECTOR,
                                "decoded_market_id": calc_id,
                                "decoded_borrower": calc_borrower,
                                "call_type": f.get("type", "CALL"),
                            }
                            break

            # 3. Check WEAK
            if tier is None:
                borrower_hex_clean = ev.borrower[2:].lower()
                borrower_word_clean = "000000000000000000000000" + borrower_hex_clean

                for f in morpho_frames:
                    f_inp = f.get("input", "").lower()
                    if borrower_word_clean in f_inp:
                        tier = "WEAK"
                        matched_frame = {
                            "to": f.get("to", "").lower(),
                            "matched_by": "morpho_frame_32byte_borrower",
                            "call_type": f.get("type", "CALL"),
                            "input_snippet": f_inp[:66],
                        }
                        break

                if tier is None and borrower_hex_clean in tx_input:
                    tier = "WEAK"
                    matched_frame = {
                        "to": tx_to,
                        "matched_by": "toplevel_tx_input_borrower",
                        "input_snippet": tx_input[:66],
                    }

            if tier is not None:
                attempts_found.append({
                    "event_key": ev.event_key,
                    "tier": tier,
                    "tx_hash": tx_hash,
                    "from": tx_from,
                    "to": tx_to,
                    "block": block_num,
                    "block_offset_vs_Bstar": block_num - ev.B_star,
                    "ts_offset_vs_Tstar": block_ts - ev.T_star,
                    "tx_index": tx_idx,
                    "block_tx_count": len(txs),
                    "status": rcpt_status,
                    "liquidated": is_liquidated,
                    "gas_used": gas_used,
                    "gas_cost_wei": gas_used * gas_price,
                    "revert_reason": revert_reason,
                    "matched_frame": matched_frame,
                })

    return attempts_found

# ----------------- Union-Find Entity Clustering -----------------
class UnionFind:
    def __init__(self):
        self.parent = {}

    def find(self, x):
        self.parent.setdefault(x, x)
        if self.parent[x] != x:
            self.parent[x] = self.find(self.parent[x])
        return self.parent[x]

    def union(self, x, y):
        rx, ry = self.find(x), self.find(y)
        if rx != ry:
            self.parent[rx] = ry

def cluster_entities(attempts):
    uf = UnionFind()
    edges = []
    pure_eoas = set()

    for att in attempts:
        eoa = att["from"].lower()
        to_addr = att["to"].lower()
        if to_addr and to_addr != MORPHO_ADDR:
            edges.append((eoa, to_addr))
        else:
            pure_eoas.add(eoa)

    for e, c in edges:
        uf.union(e, c)

    comp_eoas = defaultdict(set)
    comp_contracts = defaultdict(set)
    call_counts = defaultdict(Counter)

    for att in attempts:
        eoa = att["from"].lower()
        to_addr = att["to"].lower()
        if to_addr and to_addr != MORPHO_ADDR:
            root = uf.find(to_addr)
            comp_eoas[root].add(eoa)
            comp_contracts[root].add(to_addr)
            call_counts[root][to_addr] += 1
        else:
            root = uf.find(eoa)
            comp_eoas[root].add(eoa)

    entity_map = {}
    entity_details = {}

    for root in list(comp_eoas.keys()) + list(comp_contracts.keys()):
        contracts = sorted(list(comp_contracts[root]))
        eoas = sorted(list(comp_eoas[root]))
        if contracts:
            primary_id = call_counts[root].most_common(1)[0][0]
        else:
            primary_id = eoas[0]

        ent_obj = {
            "entity_id": primary_id,
            "root": root,
            "contracts": contracts,
            "eoas": eoas,
            "n_contracts": len(contracts),
            "n_eoas": len(eoas),
        }
        entity_details[primary_id] = ent_obj
        for c in contracts:
            entity_map[c] = primary_id
        for e in eoas:
            entity_map[e] = primary_id

    def get_entity_id(eoa, to_addr):
        if to_addr and to_addr != MORPHO_ADDR:
            return entity_map.get(to_addr, to_addr)
        return entity_map.get(eoa, eoa)

    return get_entity_id, entity_details

# ----------------- Main Execution -----------------
def main():
    parser = argparse.ArgumentParser(description="SPEC RH_COMPETE Census Engine")
    parser.add_argument("--fetch", action="store_true", help="Run block fetching phase")
    parser.add_argument("--fetch-batch", type=int, default=None, help="Max blocks to fetch in this run")
    parser.add_argument("--analyze", action="store_true", help="Run analyze and attribution phase")
    parser.add_argument("--all", action="store_true", help="Run entire pipeline (fetch + analyze + summary)")
    args = parser.parse_args()

    if not (args.fetch or args.analyze or args.all):
        parser.print_help()
        sys.exit(0)

    log("="*60)
    log("SPEC RH_COMPETE Census Starting...")

    raw_boundary_rows = [json.loads(l) for l in open(BOUNDARY_ROWS_PATH, "r", encoding="utf-8")]
    raw_enriched = json.load(open(ENRICHED_EVENTS_PATH, "r", encoding="utf-8"))
    enriched_map = {(e["tx"].lower(), e["log_index"]): e for e in raw_enriched}

    all_events = [EventMeta(r, enriched_map.get((r["tx_hash"].lower(), r["log_index"]))) for r in raw_boundary_rows]
    valid_events = [ev for ev in all_events if ev.is_valid]
    log(f"Loaded {len(all_events)} events total. Valid events for trace: {len(valid_events)} (Cat 2: {sum(1 for e in valid_events if e.category == 'CATEGORY_2_TIME_PUSH')}, Cat 1: {sum(1 for e in valid_events if e.category == 'CATEGORY_1_AT_N_MINUS_1')})")

    block_to_events = defaultdict(list)
    unique_blocks_set = set()
    for ev in valid_events:
        for b in range(ev.win_lo, ev.win_hi + 1):
            unique_blocks_set.add(b)
            block_to_events[b].append(ev)

    sorted_unique_blocks = sorted(list(unique_blocks_set))
    log(f"Total unique blocks across all valid windows: {len(sorted_unique_blocks)}")

    # Fetch phase
    if args.fetch or args.all:
        log("--- Starting Fetch Phase ---")
        fetch_all_blocks(sorted_unique_blocks, max_blocks=args.fetch_batch)
        if args.fetch and not args.all:
            log("Fetch phase finished. Exiting.")
            sys.exit(0)

    # Analyze phase
    if args.analyze or args.all:
        log("--- Starting Trace Analysis Phase ---")
        all_attempts = []
        t0 = time.time()
        blocks_processed = 0

        for b in sorted_unique_blocks:
            cache_file = os.path.join(CACHE_DIR, f"{b}.json.gz")
            if not os.path.exists(cache_file):
                log(f"ERROR: Missing cache file for block {b}!")
                continue

            with gzip.open(cache_file, "rt", encoding="utf-8") as f_in:
                blk_data = json.load(f_in)

            evs_for_b = block_to_events[b]
            attempts = analyze_block_attempts(blk_data, evs_for_b)
            if attempts:
                all_attempts.extend(attempts)

            blocks_processed += 1
            if blocks_processed % 500 == 0 or blocks_processed == len(sorted_unique_blocks):
                elapsed = time.time() - t0
                log(f"Analyzed {blocks_processed}/{len(sorted_unique_blocks)} blocks ({(blocks_processed/len(sorted_unique_blocks))*100:.1f}%) | Found {len(all_attempts)} attempts so far")

        log(f"Trace analysis completed in {time.time()-t0:.1f}s. Total attempts found: {len(all_attempts)}")

        attempts_path = os.path.join(BASE_DIR, "attempts.jsonl")
        with open(attempts_path, "w", encoding="utf-8") as f_out:
            for att in all_attempts:
                f_out.write(json.dumps(att) + "\n")
        log(f"Saved {len(all_attempts)} attempts to {attempts_path}")

        log("--- Starting Entity Clustering & Metric Aggregation ---")
        get_entity_id, entity_details = cluster_entities(all_attempts)

        for att in all_attempts:
            att["entity_id"] = get_entity_id(att["from"], att["to"])

        attempts_by_event = defaultdict(list)
        for att in all_attempts:
            attempts_by_event[att["event_key"]].append(att)

        attempts_by_entity = defaultdict(list)
        for att in all_attempts:
            attempts_by_entity[att["entity_id"]].append(att)

        # 1. Event-level aggregation
        events_compete_list = []
        for ev in all_events:
            if not ev.is_valid:
                events_compete_list.append({
                    "event_key": ev.event_key,
                    "event_index": ev.event_index,
                    "category": ev.category,
                    "status": ev.status,
                    "note": "UNKNOWN_OR_CATEGORY_3_EXCLUDED",
                    "n_entities_attempting": None,
                    "winner_entity": None,
                    "winner_probe_type": None,
                    "loser_entities": [],
                    "attempts_count": 0,
                })
                continue

            ev_attempts = attempts_by_event.get(ev.event_key, [])
            entities_in_ev = set(a["entity_id"] for a in ev_attempts)
            n_entities = len(entities_in_ev)

            winner_att = next((a for a in ev_attempts if a["tier"] == "WINNER"), None)
            winner_entity = winner_att["entity_id"] if winner_att else None

            winner_probe_type = "single"
            if winner_att:
                win_blk = winner_att["block"]
                winner_pre_attempts = [a for a in ev_attempts if a["entity_id"] == winner_entity and a["block"] < win_blk]
                if winner_pre_attempts:
                    winner_probe_type = "probe"

            loser_records = []
            for ent in entities_in_ev:
                if ent == winner_entity:
                    continue
                ent_attempts = [a for a in ev_attempts if a["entity_id"] == ent]
                positions = []
                for a in ent_attempts:
                    if winner_att and a["block"] == winner_att["block"]:
                        if a["tx_index"] > winner_att["tx_index"]:
                            pos = "SAME_BLOCK_AFTER_WINNER"
                        else:
                            pos = "SAME_BLOCK_BEFORE_WINNER"
                    elif winner_att and a["block"] < winner_att["block"]:
                        pos = "EARLIER_BLOCK"
                    else:
                        pos = "LATER_BLOCK"
                    positions.append(pos)
                loser_records.append({
                    "entity_id": ent,
                    "attempts_count": len(ent_attempts),
                    "positions": list(set(positions)),
                })

            events_compete_list.append({
                "event_key": ev.event_key,
                "event_index": ev.event_index,
                "category": ev.category,
                "status": ev.status,
                "n_entities_attempting": n_entities,
                "winner_entity": winner_entity,
                "winner_probe_type": winner_probe_type,
                "loser_entities": loser_records,
                "attempts_count": len(ev_attempts),
            })

        events_compete_path = os.path.join(BASE_DIR, "events_compete.jsonl")
        with open(events_compete_path, "w", encoding="utf-8") as f_out:
            for ev_c in events_compete_list:
                f_out.write(json.dumps(ev_c) + "\n")
        log(f"Saved {len(events_compete_list)} rows to {events_compete_path}")

        # 2. Entity-level aggregation
        entities_list = []
        for ent_id, ent_info in entity_details.items():
            ent_atts = attempts_by_entity.get(ent_id, [])
            if not ent_atts:
                continue

            events_attempted_keys = set(a["event_key"] for a in ent_atts)
            events_attempted_count = len(events_attempted_keys)

            won_keys = set(a["event_key"] for a in ent_atts if a["tier"] == "WINNER")
            events_won_count = len(won_keys)
            hit_rate = events_won_count / events_attempted_count if events_attempted_count > 0 else 0.0

            attempts_per_ev = [len([a for a in ent_atts if a["event_key"] == k]) for k in events_attempted_keys]
            median_attempts = sorted(attempts_per_ev)[len(attempts_per_ev) // 2] if attempts_per_ev else 0

            pre_bstar_per_ev = []
            events_with_pre_bstar = 0
            first_offsets = []

            for k in events_attempted_keys:
                k_atts = [a for a in ent_atts if a["event_key"] == k]
                pre_bstar = [a for a in k_atts if a["block_offset_vs_Bstar"] < 0]
                pre_bstar_per_ev.append(len(pre_bstar))
                if len(pre_bstar) > 0:
                    events_with_pre_bstar += 1
                min_offset = min(a["block_offset_vs_Bstar"] for a in k_atts)
                first_offsets.append(min_offset)

            median_pre_bstar = sorted(pre_bstar_per_ev)[len(pre_bstar_per_ev) // 2] if pre_bstar_per_ev else 0
            style = "PROBER" if (events_with_pre_bstar / events_attempted_count >= 0.5) else "SINGLE"
            offset_dist = Counter(first_offsets)

            status1_noop = sum(1 for a in ent_atts if a["status"] == 1 and not a["liquidated"])
            status0_revert = sum(1 for a in ent_atts if a["status"] == 0)
            total_gas_wei = sum(a["gas_cost_wei"] for a in ent_atts)
            total_gas_eth = total_gas_wei / 1e18
            total_gas_usd = total_gas_eth * ETH_PRICE_USD

            entities_list.append({
                "entity_id": ent_id,
                "n_contracts": ent_info["n_contracts"],
                "n_eoas": ent_info["n_eoas"],
                "contracts": ent_info["contracts"],
                "eoas": ent_info["eoas"],
                "style": style,
                "events_attempted": events_attempted_count,
                "events_won": events_won_count,
                "hit_rate": hit_rate,
                "median_attempts_per_event": median_attempts,
                "median_pre_bstar_attempts_per_event": median_pre_bstar,
                "pct_events_with_pre_bstar": events_with_pre_bstar / events_attempted_count,
                "first_attempt_offset_dist": dict(sorted(offset_dist.items())),
                "status1_noop_count": status1_noop,
                "status0_revert_count": status0_revert,
                "total_attempts": len(ent_atts),
                "total_gas_cost_wei": total_gas_wei,
                "total_gas_cost_eth": total_gas_eth,
                "total_gas_cost_usd": total_gas_usd,
            })

        entities_path = os.path.join(BASE_DIR, "entities.json")
        with open(entities_path, "w", encoding="utf-8") as f_out:
            json.dump(entities_list, f_out, indent=2)
        log(f"Saved {len(entities_list)} entities to {entities_path}")

        log("--- Computing Summary and Answering Q1 - Q5 ---")
        ev_meta_by_key = {ev.event_key: ev for ev in all_events}
        ev_comp_by_key = {e["event_key"]: e for e in events_compete_list}
        ent_by_id = {ent["entity_id"]: ent for ent in entities_list}

        cat2_valid = [ev for ev in all_events if ev.category == "CATEGORY_2_TIME_PUSH" and ev.status == "OK"]
        log(f"Category 2 valid events count: {len(cat2_valid)}")

        # Q1: Top 3 winning entities in Category 2
        cat2_wins_by_ent = Counter()
        for ev in cat2_valid:
            comp = ev_comp_by_key.get(ev.event_key)
            if comp and comp.get("winner_entity"):
                cat2_wins_by_ent[comp["winner_entity"]] += 1

        top3_entities = [ent for ent, _ in cat2_wins_by_ent.most_common(3)]
        q1_table = []
        for rank, ent_id in enumerate(top3_entities, 1):
            ent_stat = ent_by_id.get(ent_id, {})
            ent_cat2_attempts = [a for a in attempts_by_entity.get(ent_id, []) if ev_meta_by_key.get(a["event_key"], {}).category == "CATEGORY_2_TIME_PUSH"]
            cat2_ev_attempted = set(a["event_key"] for a in ent_cat2_attempts)
            cat2_won = cat2_wins_by_ent[ent_id]
            cat2_lost = len(cat2_ev_attempted) - cat2_won

            pre_bstar_att = [a for a in ent_cat2_attempts if a["block_offset_vs_Bstar"] < 0]
            pre_bstar_s1 = sum(1 for a in pre_bstar_att if a["status"] == 1 and not a["liquidated"])
            pre_bstar_s0 = sum(1 for a in pre_bstar_att if a["status"] == 0)

            q1_table.append({
                "rank": rank,
                "entity_id": ent_id,
                "n_contracts": ent_stat.get("n_contracts", 0),
                "n_eoas": ent_stat.get("n_eoas", 0),
                "cat2_wins": cat2_won,
                "cat2_events_attempted": len(cat2_ev_attempted),
                "cat2_events_lost": cat2_lost,
                "has_pre_bstar_attempts": len(pre_bstar_att) > 0,
                "pre_bstar_attempts_total": len(pre_bstar_att),
                "pre_bstar_status1_noop": pre_bstar_s1,
                "pre_bstar_status0_revert": pre_bstar_s0,
                "style": ent_stat.get("style", "UNKNOWN"),
            })

        # Q2: PROBER hit rate
        prober_entities = set(ent["entity_id"] for ent in entities_list if ent["style"] == "PROBER")
        single_entities = set(ent["entity_id"] for ent in entities_list if ent["style"] == "SINGLE")

        q2_with_single_won = 0
        q2_with_single_att = 0
        q2_no_single_won = 0
        q2_no_single_att = 0

        for ev in cat2_valid:
            comp = ev_comp_by_key.get(ev.event_key, {})
            ev_atts = attempts_by_event.get(ev.event_key, [])
            ents_in_ev = set(a["entity_id"] for a in ev_atts)
            has_single_in_ev = any(ent in single_entities for ent in ents_in_ev)

            probers_in_ev = [ent for ent in ents_in_ev if ent in prober_entities]
            for p_ent in probers_in_ev:
                is_win = (comp.get("winner_entity") == p_ent)
                if has_single_in_ev:
                    q2_with_single_att += 1
                    if is_win:
                        q2_with_single_won += 1
                else:
                    q2_no_single_att += 1
                    if is_win:
                        q2_no_single_won += 1

        total_prober_att = q2_with_single_att + q2_no_single_att
        total_prober_won = q2_with_single_won + q2_no_single_won

        q2_summary = {
            "total_prober_entities": len(prober_entities),
            "overall": {
                "won": total_prober_won,
                "attempted": total_prober_att,
                "hit_rate": total_prober_won / total_prober_att if total_prober_att > 0 else 0.0,
            },
            "when_single_entity_attempting": {
                "won": q2_with_single_won,
                "attempted": q2_with_single_att,
                "hit_rate": q2_with_single_won / q2_with_single_att if q2_with_single_att > 0 else 0.0,
            },
            "when_no_single_entity_attempting": {
                "won": q2_no_single_won,
                "attempted": q2_no_single_att,
                "hit_rate": q2_no_single_won / q2_no_single_att if q2_no_single_att > 0 else 0.0,
            }
        }

        # Q3: No-top3 slice
        top3_set = set(top3_entities)
        q3_no_top3_events = []
        for ev in cat2_valid:
            ev_atts = attempts_by_event.get(ev.event_key, [])
            ents_in_ev = set(a["entity_id"] for a in ev_atts)
            if not any(t in ents_in_ev for t in top3_set):
                q3_no_top3_events.append(ev)

        q3_count = len(q3_no_top3_events)
        q3_usdg_total = sum(e.gross_incentive_usd for e in q3_no_top3_events if e.gross_incentive_usd is not None)
        q3_unknown_count = sum(1 for e in q3_no_top3_events if e.gross_incentive_usd is None)

        q3_market_breakdown = defaultdict(lambda: {"count": 0, "gross_incentive_usd": 0.0, "unknown_count": 0})
        for e in q3_no_top3_events:
            m = e.market_id
            q3_market_breakdown[m]["count"] += 1
            if e.gross_incentive_usd is not None:
                q3_market_breakdown[m]["gross_incentive_usd"] += e.gross_incentive_usd
            else:
                q3_market_breakdown[m]["unknown_count"] += 1

        q3_summary = {
            "no_top3_events_count": q3_count,
            "pct_of_cat2": q3_count / len(cat2_valid),
            "gross_incentive_usd_total": q3_usdg_total,
            "unknown_price_events_count": q3_unknown_count,
            "market_breakdown": dict(q3_market_breakdown),
        }

        # Q4: Competition depth
        depth_counts = Counter()
        for ev in cat2_valid:
            comp = ev_comp_by_key.get(ev.event_key, {})
            n = comp.get("n_entities_attempting", 0)
            if n == 1:
                depth_counts["1"] += 1
            elif n == 2:
                depth_counts["2"] += 1
            elif n == 3:
                depth_counts["3"] += 1
            elif n >= 4:
                depth_counts[">=4"] += 1
            else:
                depth_counts["0"] += 1

        q4_summary = {
            "distribution": {
                "1_entity": depth_counts["1"],
                "2_entities": depth_counts["2"],
                "3_entities": depth_counts["3"],
                "ge_4_entities": depth_counts[">=4"],
                "0_entities": depth_counts["0"],
            },
            "percentages": {
                "1_entity": depth_counts["1"] / len(cat2_valid),
                "2_entities": depth_counts["2"] / len(cat2_valid),
                "3_entities": depth_counts["3"] / len(cat2_valid),
                "ge_4_entities": depth_counts[">=4"] / len(cat2_valid),
                "0_entities": depth_counts["0"] / len(cat2_valid),
            }
        }

        # Q5: New entrant rough estimate
        sigma_p = 0.0
        sigma_p_gross_usd = 0.0
        unknown_val_count_in_q5 = 0

        sigma_p_ent_style = 0.0
        sigma_p_gross_usd_ent_style = 0.0

        for ev in cat2_valid:
            comp = ev_comp_by_key.get(ev.event_key, {})
            ev_atts = attempts_by_event.get(ev.event_key, [])
            ents_in_ev = set(a["entity_id"] for a in ev_atts)
            n_probers = sum(1 for ent in ents_in_ev if ent in prober_entities)

            # Variant A: by event winner_probe_type
            if comp.get("winner_probe_type") == "single":
                p_A = 0.0
            else:
                p_A = 1.0 / (n_probers + 1)

            # Variant B: by winner entity global style
            w_ent = comp.get("winner_entity")
            if w_ent and ent_by_id.get(w_ent, {}).get("style") == "SINGLE":
                p_B = 0.0
            else:
                p_B = 1.0 / (n_probers + 1)

            sigma_p += p_A
            sigma_p_ent_style += p_B

            if ev.gross_incentive_usd is not None:
                sigma_p_gross_usd += p_A * ev.gross_incentive_usd
                sigma_p_gross_usd_ent_style += p_B * ev.gross_incentive_usd
            else:
                unknown_val_count_in_q5 += 1

        q5_summary = {
            "disclaimer": "Rough estimate based on simulated lottery among probers; competitor on-chain profit is not our profit.",
            "primary_model_event_winner_type": {
                "expected_wins_30d": sigma_p,
                "expected_wins_per_day": sigma_p / 30.0,
                "expected_gross_usd_30d": sigma_p_gross_usd,
                "expected_gross_usd_per_day": sigma_p_gross_usd / 30.0,
                "half_p_sensitivity": {
                    "expected_wins_30d": sigma_p * 0.5,
                    "expected_wins_per_day": (sigma_p * 0.5) / 30.0,
                    "expected_gross_usd_30d": sigma_p_gross_usd * 0.5,
                    "expected_gross_usd_per_day": (sigma_p_gross_usd * 0.5) / 30.0,
                }
            },
            "variant_by_winner_entity_style": {
                "expected_wins_30d": sigma_p_ent_style,
                "expected_wins_per_day": sigma_p_ent_style / 30.0,
                "expected_gross_usd_30d": sigma_p_gross_usd_ent_style,
                "expected_gross_usd_per_day": sigma_p_gross_usd_ent_style / 30.0,
            },
            "unknown_price_events_count": unknown_val_count_in_q5
        }

        clean_321 = [e for e in raw_enriched if e["tx"].lower() != "0x16a54ec77a0cabba45edb28f64e711edc34bfc59fe8cde0b8e2ef39e22a6d483".lower() and e.get("loan_symbol") in ("USDG", "USDC")]
        clean_219 = [ev for ev in all_events if ev.tx_hash != "0x16a54ec77a0cabba45edb28f64e711edc34bfc59fe8cde0b8e2ef39e22a6d483".lower() and ev.gross_incentive_usd is not None]
        sum_321_usd = sum(e["gross_incentive"] for e in clean_321) / 1e6
        sum_219_usd = sum(e.gross_incentive_usd for e in clean_219)

        sample_coverage = {
            "total_322_events_count": len(raw_enriched),
            "sampled_220_events_count": len(all_events),
            "clean_321_total_gross_usd": sum_321_usd,
            "sampled_219_clean_gross_usd": sum_219_usd,
            "sample_gross_usd_coverage_ratio": sum_219_usd / sum_321_usd if sum_321_usd > 0 else 0.0,
            "outlier_excluded_tx": "0x16a54ec77a0cabba45edb28f64e711edc34bfc59fe8cde0b8e2ef39e22a6d483",
        }

        full_summary = {
            "meta": {
                "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                "chain_id": 4663,
                "eth_price_usd": ETH_PRICE_USD,
            },
            "sample_coverage": sample_coverage,
            "q1_top3_entities": q1_table,
            "q2_prober_hit_rate": q2_summary,
            "q3_no_top3_slice": q3_summary,
            "q4_competition_depth": q4_summary,
            "q5_new_entrant_estimate": q5_summary,
            "totals": {
                "events_total": len(all_events),
                "events_valid_traced": len(valid_events),
                "unique_blocks_traced": len(sorted_unique_blocks),
                "total_attempts_recorded": len(all_attempts),
                "unique_entities_identified": len(entities_list),
            }
        }

        summary_path = os.path.join(BASE_DIR, "summary.json")
        with open(summary_path, "w", encoding="utf-8") as f_out:
            json.dump(full_summary, f_out, indent=2)
        log(f"Saved summary.json to {summary_path}")

        log("="*60)
        log("CENSUS EXECUTION FINISHED SUCCESSFULLY")

if __name__ == "__main__":
    main()
