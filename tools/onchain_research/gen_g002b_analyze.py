#!/usr/bin/env python3
"""Streaming, disk-backed analyzer for a completed G-002b candidate-token scan."""
from __future__ import annotations
import argparse
import datetime as dt
import gzip
import json
import sqlite3
from decimal import Decimal
from pathlib import Path
from typing import Any, Dict, Iterable, List, Tuple

ZERO = "0x" + "0" * 40


def as_int(value: Any) -> int:
    return int(value, 16) if isinstance(value, str) and value.startswith("0x") else int(value)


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


def analyze(run_dir: Path, out_dir: Path) -> Dict[str, Any]:
    window = json.loads((run_dir / "window.json").read_text())
    token_meta = json.loads((run_dir / "tokens.json").read_text())
    manifest = [json.loads(line) for line in (run_dir / "manifest.jsonl").read_text().splitlines() if line.strip()]
    selected = owned_pieces(manifest)
    out_dir.mkdir(parents=True, exist_ok=False)
    db = sqlite3.connect(out_dir / "balances.sqlite3")
    db.execute("CREATE TABLE asset_net(token TEXT,address TEXT,delta TEXT,gross_in TEXT,gross_out TEXT,sample_amount TEXT,sample_tx TEXT,PRIMARY KEY(token,address))")
    db.execute("CREATE TABLE log_keys(block_hash TEXT NOT NULL,log_index INTEGER NOT NULL,PRIMARY KEY(block_hash,log_index)) WITHOUT ROWID")
    db.execute("CREATE TEMP TABLE stage(block_hash TEXT,log_index INTEGER,token TEXT,src TEXT,dst TEXT,amount TEXT,tx_hash TEXT,PRIMARY KEY(block_hash,log_index)) WITHOUT ROWID")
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
            if len(topics) != 3 or topics[0].lower() != payload["params"][0]["topics"][0].lower():
                continue
            if log.get("removed") is True or any(t[2:26].lower() != "0" * 24 for t in topics[1:3]):
                continue
            token = log["address"].lower()
            src, dst = "0x" + topics[1][-40:].lower(), "0x" + topics[2][-40:].lower()
            amount = as_int(log["data"])
            tx_hash = log["transactionHash"].lower()
            staged.append((str(log["blockHash"]).lower(), as_int(log["logIndex"]), token, src, dst, str(amount), tx_hash))
        cur = db.cursor()
        cur.execute("DELETE FROM stage")
        cur.executemany("INSERT OR IGNORE INTO stage VALUES(?,?,?,?,?,?,?)", staged)
        fresh = cur.execute("SELECT s.block_hash,s.log_index,s.token,s.src,s.dst,s.amount,s.tx_hash FROM stage s LEFT JOIN log_keys k ON k.block_hash=s.block_hash AND k.log_index=s.log_index WHERE k.block_hash IS NULL").fetchall()
        cur.execute("INSERT OR IGNORE INTO log_keys SELECT block_hash,log_index FROM stage")
        local: Dict[Tuple[str, str], Dict[str, Any]] = {}
        for _block_hash, _log_index, token, src, dst, amount_raw, tx_hash in fresh:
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
        _apply_chunk(db, local)
    token_events = json.loads(Path("/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g002/last7d_morpho_liq_events.json").read_text())
    symbols, decimals = {}, {}
    for event in token_events:
        for item in (event["market"]["loanAsset"], event["market"]["collateralAsset"]):
            address = item["address"].lower()
            symbols[address], decimals[address] = item.get("symbol", "UNKNOWN"), int(item.get("decimals", 18))
    symbols.update({"0x2c03d64e101735a703bc7d7f7fa083ee91e5d326": "USDC", "0x0bd7d308f8e1639fab988df18a8011f41eacad73": "WETH"})
    decimals.update({"0x2c03d64e101735a703bc7d7f7fa083ee91e5d326": 6, "0x0bd7d308f8e1639fab988df18a8011f41eacad73": 18})
    rows = db.execute("SELECT token,address,delta,gross_in,gross_out,sample_amount,sample_tx FROM asset_net").fetchall()
    by_address: Dict[str, Dict[str, Any]] = {}
    participants: Dict[str, int] = {}
    for token, address, delta, gross_in, gross_out, sample_amount, sample_tx in rows:
        participants[token] = participants.get(token, 0) + (int(delta) != 0)
        if int(delta) != 0:
            item = by_address.setdefault(address, {"address": address, "assets": {}, "nominal_stable_net": 0, "sample_tx": sample_tx})
            item["assets"][symbols.get(token, "UNKNOWN")] = {"token": token, "net_raw": delta, "net_units": str(Decimal(delta) / Decimal(10 ** decimals.get(token, 18))),
                                                             "gross_in_raw": gross_in, "gross_out_raw": gross_out,
                                                             "largest_inflow_tx": sample_tx}
            if token in {"0x5fc5360d0400a0fd4f2af552add042d716f1d168", "0x2c03d64e101735a703bc7d7f7fa083ee91e5d326"}:
                item["nominal_stable_net"] += Decimal(delta) / Decimal(10**6)
            if not item["sample_tx"]: item["sample_tx"] = sample_tx
    ranked = sorted((r for r in by_address.values() if r["nominal_stable_net"] > 0), key=lambda r: r["nominal_stable_net"], reverse=True)[:20]
    for item in ranked:
        item["nominal_stable_net"] = str(item["nominal_stable_net"])
    summary = {"window": window, "token_scope": token_meta, "coverage_records": len(manifest),
               "successful_leaf_files": len(selected), "deduplicated_by_nonoverlap_block_ranges": True,
               "transfer_logs_analyzed": logs_count, "distinct_nonzero_delta_addresses_per_token": participants,
               "ranking_basis": "USDG+USDC net token units divided by decimals, at conditional 1 USD/token nominal peg; not independently priced USD or profit",
               "priceable_usd": None, "ranked_addresses": ranked,
               "unknown_mechanisms": ["reward/bounty", "rebate", "airdrop", "market-making", "bridge/custody/treasury"]}
    (out_dir / "analysis.json").write_text(json.dumps(summary, indent=2) + "\n")
    db.close()
    return summary


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--run-dir", required=True)
    ap.add_argument("--out-dir", required=True)
    args = ap.parse_args()
    result = analyze(Path(args.run_dir), Path(args.out_dir))
    print(json.dumps({"analyzed_logs": result["transfer_logs_analyzed"], "address_rows": len(result["ranked_addresses"]),
                      "successful_leaf_files": result["successful_leaf_files"], "output": str(Path(args.out_dir) / "analysis.json")}, sort_keys=True))

if __name__ == "__main__":
    main()
