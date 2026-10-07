"""Offline fee inference and sensitivity review for assumed-fee triangular quotes.

Inference API: tools/v2_fee_infer.py:301 (infer_v2_fees_for_pools); its event contract
is type/block/tx_idx/log_idx/data, and it requires a same-transaction Sync immediately
before each Swap (see tools/v2_fee_infer.py:321-348).
"""
from __future__ import annotations

import argparse
import gzip
import json
from pathlib import Path
from typing import Any, Dict, Iterable, List

from tools.chain_census.collect import TOPIC_V2_SWAP, TOPIC_V2_SYNC
from tools.chain_census.universe import iter_logs_from_shards
from tools.v2_fee_infer import infer_v2_fees_for_pools


def _hx(v: Any) -> int:
    return int(v, 16) if isinstance(v, str) else int(v or 0)


def infer_pool_table(shards_dir: Path, pools: Iterable[str]) -> Dict[str, Any]:
    wanted = {p.lower() for p in pools}
    events: Dict[str, List[dict]] = {p: [] for p in wanted}
    topics = {TOPIC_V2_SWAP.lower(): "swap", TOPIC_V2_SYNC.lower(): "sync"}
    for raw in iter_logs_from_shards(shards_dir):
        addr = str(raw.get("address", "")).lower()
        ts = raw.get("topics") or []
        kind = topics.get(str(ts[0]).lower()) if ts else None
        if addr not in wanted or kind is None:
            continue
        events[addr].append({"type": kind, "block": _hx(raw.get("blockNumber")),
                             "tx_idx": _hx(raw.get("transactionIndex")),
                             "log_idx": _hx(raw.get("logIndex")), "data": raw.get("data", "0x")})
    records = infer_v2_fees_for_pools(events, {p: {} for p in wanted})
    table = {}
    for pool in sorted(wanted):
        rec = records.get(pool, {})
        fee = rec.get("inferred_fee") or {}
        status = rec.get("status", "UNRESOLVED")
        bps = fee.get("bps") if status == "CONSISTENT_TIGHT" else None
        interval = rec.get("feasible_interval")
        table[pool] = {"fee_bps": bps, "sample_count": rec.get("n_valid_samples", 0),
                       "total_swaps": rec.get("total_swaps_observed", 0),
                       "confidence_interval_bps": [float(x) * 10000 for x in interval] if interval else None,
                       "status": status if bps is not None else "UNRESOLVED"}
    return table


def reestimate(row: dict, fee_table: dict) -> dict:
    pools, venues = row.get("pools") or [], row.get("venues") or []
    assumed = row.get("v2_fee_assumed_legs") or []
    factors = []
    unresolved = []
    for i, (pool, venue) in enumerate(zip(pools, venues)):
        if venue != "v2" or i >= len(assumed) or not assumed[i]:
            continue
        rec = fee_table.get(str(pool).lower(), {})
        bps = rec.get("fee_bps") if rec.get("status") != "UNRESOLVED" else None
        if bps is None:
            unresolved.append(pool)
        else:
            factors.append((1 - bps / 10000) / (1 - 0.003))
    gross = row.get("gross_usd")
    net = row.get("net_usd")
    if unresolved or not factors or not isinstance(gross, (int, float)) or not isinstance(net, (int, float)):
        return {"classification": "无法判定", "unresolved_pools": unresolved, "evidence": "推算"}
    scale = 1.0
    for factor in factors:
        scale *= factor
    gross2 = gross * scale
    # Gross/net differ only by fixed gas; preserve original gas deduction.
    net2 = net + (gross2 - gross)
    return {"classification": "通过" if net2 > 0 else "不通过", "gross_usd": gross2,
            "net_usd": net2, "scale": scale, "unresolved_pools": [], "evidence": "推算"}


def review(rows: list, fee_table: dict) -> dict:
    positive = [r for r in rows if r.get("status") == "QUOTED" and r.get("net_usd", 0) > 0
                and any(r.get("v2_fee_assumed_legs") or [])]
    ranked = sorted(positive, key=lambda r: -r.get("net_usd", 0))[:20]
    def summarize(items):
        out = {k: {"count": 0, "amount_usd": 0.0} for k in ("通过", "不通过", "无法判定")}
        for row in items:
            result = reestimate(row, fee_table)
            bucket = out[result["classification"]]
            bucket["count"] += 1
            bucket["amount_usd"] += float(result.get("net_usd", row.get("net_usd", 0)))
        return out
    return {"assumed_positive_count": len(positive), "top20": summarize(ranked), "all": summarize(positive),
            "rows": [{"pools": r.get("pools"), "net_usd": r.get("net_usd"), **reestimate(r, fee_table)} for r in ranked]}


def read_quotes(path: Path) -> list:
    op = gzip.open if path.suffix == ".gz" else open
    with op(path, "rt", encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def parse_args(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--shards-dir", type=Path, required=True)
    p.add_argument("--tri-quotes", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    return p.parse_args(argv)


def main(argv=None) -> int:
    a = parse_args(argv)
    rows = read_quotes(a.tri_quotes)
    pools = set()
    for r in rows:
        for i, pool in enumerate(r.get("pools", [])):
            venues, flags = r.get("venues", []), r.get("v2_fee_assumed_legs", [])
            if i < len(venues) and venues[i] == "v2" and i < len(flags) and flags[i]:
                pools.add(pool.lower())
    table = infer_pool_table(a.shards_dir, pools)
    payload = {"fee_table": table, "review": review(rows, table),
               "approximation": "out' = out * product((1-f)/(1-0.003)); assumes small trades and unchanged reserves/route; error compounds with price impact and direction depends on pool curvature; unresolved legs are not promoted."}
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
