#!/usr/bin/env python3
"""Offline R016 Morpho census, deterministic sample selection, and verification analysis."""
from __future__ import annotations

import json
from collections import Counter, defaultdict
from pathlib import Path
from statistics import median

BASE = Path("/Volumes/My Passport/Local-Migrations/base-research-data/T-004/R016")
PAGES = BASE / "official_90d/raw"
VERIFY = BASE / "chain_verify"
PRICES = BASE / "raw/current_asset_prices_r016.json"
MARKET_PRICES = BASE / "prices/active_market_prices_page_000.json"
OUT = BASE / "analysis"
SEED_TX = "0x214dee8ea2a7a8da16a8a3ad841f60619e1710a1c515fbbde2ad8d35baddccd1"
FORWARD_TX = "0xcc5953dfdd0ba1e8f6bfa7fa5fd62cce7ff5f8ac5fb8309ac3a6eba2046b9bbe"


def load_rows() -> list[dict]:
    rows = []
    for path in sorted(PAGES.glob("page_skip_*.json")):
        payload = json.loads(path.read_text())
        rows.extend(payload["data"]["marketTransactions"]["items"])
    return rows


def tx_key(row: dict) -> str:
    return row["txHash"].lower()


def select(rows: list[dict]) -> list[str]:
    by_tx: dict[str, list[dict]] = defaultdict(list)
    for row in rows:
        by_tx[tx_key(row)].append(row)
    chosen = [SEED_TX, FORWARD_TX]
    # Four time strata; each selects two distinct transaction hashes at fixed
    # 1/3 and 2/3 positions after stable timestamp/hash sorting.
    months: dict[str, list[str]] = defaultdict(list)
    for h, events in by_tx.items():
        month = min(events, key=lambda e: int(e["timestamp"]))
        months[__import__("datetime").datetime.fromtimestamp(int(month["timestamp"]), __import__("datetime").timezone.utc).strftime("%Y-%m")].append(h)
    month_keys = sorted(months)
    strata = [(m, 1 / 3) for m in month_keys] + [(m, 2 / 3) for m in month_keys]
    for month, q in strata:
        pool = sorted(months[month], key=lambda h: (min(int(e["timestamp"]) for e in by_tx[h]), h))
        idx = min(len(pool) - 1, int((len(pool) - 1) * q))
        candidate = pool[idx]
        if candidate not in chosen:
            chosen.append(candidate)
    # Fill any unavailable/overlapping strata deterministically across the full window.
    all_hashes = sorted(by_tx, key=lambda h: (min(int(e["timestamp"]) for e in by_tx[h]), h))
    while len(chosen) < 10:
        pos = int((len(all_hashes) - 1) * (len(chosen) - 1) / 9)
        candidate = all_hashes[pos]
        if candidate not in chosen:
            chosen.append(candidate)
        else:
            candidate = next(h for h in all_hashes if h not in chosen)
            chosen.append(candidate)
    return chosen[:10]


def parse_receipt(path: Path) -> dict:
    obj = json.loads(path.read_text())
    if isinstance(obj, dict) and "result" in obj:
        return obj["result"]
    return obj


def verify_receipt(receipt: dict, rows: list[dict]) -> list[dict]:
    topic = "0xa4946ede45d0c6f06a0f5ce92c9ad3b4751452d2fe0e25010783bcab57a67e41"
    matches = []
    for log in receipt.get("logs", []):
        topics = [x.lower() for x in log.get("topics", [])]
        if log.get("address", "").lower() != "0xbbbbbbbbbb9cc5e90e3b3af64bdaf62c37eeffcb" or not topics or topics[0] != topic:
            continue
        data = log.get("data", "0x")[2:]
        words = [int(data[i:i + 64], 16) for i in range(0, len(data), 64)]
        decoded = {
            "txHash": log.get("transactionHash", receipt.get("transactionHash", "")).lower(),
            "blockNumber": int(log.get("blockNumber", receipt.get("blockNumber", "0x0")), 16),
            "logIndex": int(log.get("logIndex", "0x0"), 16),
            "marketId": "0x" + topics[1][-64:],
            "liquidator": "0x" + topics[2][-40:],
            "borrower": "0x" + topics[3][-40:],
            "repaidAssets": words[0], "repaidShares": words[1],
            "seizedAssets": words[2], "badDebtAssets": words[3],
            "badDebtShares": words[4],
        }
        api = next((r for r in rows if tx_key(r) == decoded["txHash"] and int(r["logIndex"]) == decoded["logIndex"]), None)
        checks = {}
        if api:
            checks = {
                "block": decoded["blockNumber"] == int(api["blockNumber"]),
                "market": decoded["marketId"] == api["market"]["marketId"].lower(),
                "borrower": decoded["borrower"] == api["user"]["address"].lower(),
                "liquidator": decoded["liquidator"] == api["data"]["liquidator"].lower(),
                "repaidAssets": decoded["repaidAssets"] == int(api["data"]["repaidAssets"]),
                "repaidShares": decoded["repaidShares"] == int(api["data"]["repaidShares"]),
                "seizedAssets": decoded["seizedAssets"] == int(api["data"]["seizedAssets"]),
                "badDebtAssets": decoded["badDebtAssets"] == int(api["data"]["badDebtAssets"]),
                "badDebtShares": decoded["badDebtShares"] == int(api["data"]["badDebtShares"]),
            }
        decoded["api_match"] = bool(api)
        decoded["checks"] = checks
        matches.append(decoded)
    return matches


def load_prices() -> dict:
    if MARKET_PRICES.exists():
        raw = json.loads(MARKET_PRICES.read_text())
        items = raw.get("data", {}).get("markets", {}).get("items", [])
        prices = {}
        for market in items:
            for side in ("loanAsset", "collateralAsset"):
                asset = market.get(side) or {}
                price = asset.get("price")
                if asset.get("address") and price is not None:
                    prices[asset["address"].lower()] = price
        return prices
    if not PRICES.exists():
        return {}
    raw = json.loads(PRICES.read_text())
    # Accept the stored API response or a normalized price map.
    if "data" in raw and "assets" in raw["data"]:
        items = raw["data"]["assets"].get("items", [])
        return {x["address"].lower(): x["price"] for x in items if x.get("price") is not None}
    if "prices" in raw:
        return {k.lower(): v for k, v in raw["prices"].items()}
    return {}


def current_usd(amount: int, decimals: int, asset: dict, prices: dict):
    quote = prices.get(asset["address"].lower())
    if not quote or quote.get("usd") is None:
        return None
    return amount / (10 ** int(decimals)) * float(quote["usd"])


def run() -> dict:
    rows = load_rows()
    by_tx: dict[str, list[dict]] = defaultdict(list)
    keys = set()
    for row in rows:
        by_tx[tx_key(row)].append(row)
        keys.add((int(row["chain"]["id"]), tx_key(row), int(row["logIndex"])))
    coverage = {"rows": len(rows), "events_unique": len(keys), "tx_unique": len(by_tx)}
    selected = select(rows)
    (OUT / "meta").mkdir(parents=True, exist_ok=True)
    plan = {"selection_method": "R015 two historical tx plus two fixed quantiles per calendar month; stable timestamp/hash order", "tx_hashes": selected,
            "events_per_tx": {h: len(by_tx[h]) for h in selected}, "coverage": coverage}
    (OUT / "meta/selected_10_manifest.json").write_text(json.dumps(plan, indent=2))
    prices = load_prices()
    price_lookup = prices
    liquidators = Counter(r["data"]["liquidator"].lower() for r in rows)
    top = liquidators.most_common(10)
    result = {"coverage": coverage, "liquidator_unique": len(liquidators), "liquidator_top10_event_counts": top,
              "selected_tx": [], "price_snapshot_used": bool(price_lookup), "event_rows_verified": 0}
    for h in selected:
        record = {"txHash": h, "events": []}
        vpath = VERIFY / "raw" / f"receipt_{h[2:]}.json"
        if h == SEED_TX:
            vpath = Path("/Volumes/My Passport/Local-Migrations/base-research-data/T-004/raw/receipt_214dee8ea2a7a8da16a8a3ad841f60619e1710a1c515fbbde2ad8d35baddccd1.json")
        elif h == FORWARD_TX:
            vpath = Path("/Volumes/My Passport/Local-Migrations/base-research-data/T-004/R015/new_liquidation/receipt.json")
        matches = verify_receipt(parse_receipt(vpath), by_tx[h]) if vpath.exists() else []
        record["receipt_source"] = str(vpath)
        record["receipt_reused"] = h in {SEED_TX, FORWARD_TX}
        record["receipt_l1_fee_raw"] = int(parse_receipt(vpath).get("l1Fee", "0x0"), 16) if vpath.exists() and parse_receipt(vpath).get("l1Fee") is not None else None
        receipt_obj = parse_receipt(vpath) if vpath.exists() else {}
        gas_used = receipt_obj.get("gasUsed")
        gas_price = receipt_obj.get("effectiveGasPrice")
        record["receipt_l2_fee_raw"] = int(gas_used, 16) * int(gas_price, 16) if gas_used is not None and gas_price is not None else None
        record["receipt_fee_total_raw"] = (record["receipt_l2_fee_raw"] + record["receipt_l1_fee_raw"] if record["receipt_l2_fee_raw"] is not None and record["receipt_l1_fee_raw"] is not None else None)
        record["verified_events"] = matches
        for event in by_tx[h]:
            loan, coll = event["market"]["loanAsset"], event["market"]["collateralAsset"]
            d = event["data"]
            repaid = current_usd(int(d["repaidAssets"]), loan["decimals"], loan, price_lookup)
            seized = current_usd(int(d["seizedAssets"]), coll["decimals"], coll, price_lookup)
            record["events"].append({"logIndex": int(event["logIndex"]), "borrower": event["user"]["address"],
                "liquidator": d["liquidator"], "marketId": event["market"]["marketId"], "loan": loan,
                "collateral": coll, "market_listed": bool(event["market"].get("listed")),
                "repaid_raw": str(d["repaidAssets"]), "seized_raw": str(d["seizedAssets"]),
                "repaid_current_usd_proxy": repaid, "seized_current_usd_proxy": seized,
                "gross_current_usd_proxy": seized - repaid if repaid is not None and seized is not None else None,
                "bucket_repaid_current_usd_proxy": bucket(repaid), "bucket_note": "repaid amount only; not whole-position size"})
        total_gross = [e["gross_current_usd_proxy"] for e in record["events"]]
        record["aggregate_gross_current_usd_proxy"] = sum(total_gross) if total_gross and all(v is not None for v in total_gross) else None
        record["tx_fee_usd_proxy"] = None
        weth = price_lookup.get("0x4200000000000000000000000000000000000006")
        if record["receipt_fee_total_raw"] is not None and weth and weth.get("usd") is not None:
            record["tx_fee_usd_proxy"] = record["receipt_fee_total_raw"] / 10**18 * float(weth["usd"])
        record["tx_gross_minus_fee_proxy"] = (record["aggregate_gross_current_usd_proxy"] - record["tx_fee_usd_proxy"]
            if record["aggregate_gross_current_usd_proxy"] is not None and record["tx_fee_usd_proxy"] is not None else None)
        record["strict_net"] = None
        record["strict_net_reason"] = "Historical executable swaps/slippage and recipient-level profit attribution are not fully evidenced; transaction fee cannot be assigned to individual liquidation events."
        result["event_rows_verified"] += sum(1 for m in matches if m["api_match"] and all(m["checks"].values()))
        result["selected_tx"].append(record)
    (OUT / "r016_analysis.json").write_text(json.dumps(result, indent=2))
    event_rows = [e for t in result["selected_tx"] for e in t["events"]]
    buckets = {}
    for name in ("<100", "100-1k", "1k-10k", ">10k", "unknown"):
        subset = [e for e in event_rows if e["bucket_repaid_current_usd_proxy"] == name]
        gross = [e["gross_current_usd_proxy"] for e in subset if e["gross_current_usd_proxy"] is not None]
        buckets[name] = {"n_events": len(subset), "median_repaid_usd_current_proxy": median([e["repaid_current_usd_proxy"] for e in subset if e["repaid_current_usd_proxy"] is not None]) if any(e["repaid_current_usd_proxy"] is not None for e in subset) else None,
                         "median_gross_usd_current_proxy": median(gross) if gross else None,
                         "priced_gross_n": len(gross), "strict_net": None}
    result["selected_repaid_amount_buckets"] = buckets
    result["selected_event_count"] = len(event_rows)
    result["selected_gross_sign_counts_current_proxy"] = {
        "positive": sum(1 for e in event_rows if e["gross_current_usd_proxy"] is not None and e["gross_current_usd_proxy"] > 0),
        "negative": sum(1 for e in event_rows if e["gross_current_usd_proxy"] is not None and e["gross_current_usd_proxy"] < 0),
        "zero": sum(1 for e in event_rows if e["gross_current_usd_proxy"] == 0),
        "unknown": sum(1 for e in event_rows if e["gross_current_usd_proxy"] is None)}
    result["price_scope"] = "Active market current-price snapshot; each token price has its own timestamp, not liquidation-time price."
    cutoff_30d = 1791505102 - 30 * 24 * 60 * 60  # fixed census freeze: 2026-10-09T00:18:22Z
    def population_stats(sample):
        repaid_values, gross_values = [], []
        bucket_counts = Counter()
        listed = Counter()
        gross_signs = Counter()
        same_asset = Counter()
        for row in sample:
            loan, coll = row["market"]["loanAsset"], row["market"]["collateralAsset"]
            d = row["data"]
            repaid = current_usd(int(d["repaidAssets"]), loan["decimals"], loan, price_lookup)
            seized = current_usd(int(d["seizedAssets"]), coll["decimals"], coll, price_lookup)
            bucket_counts[bucket(repaid)] += 1
            listed["listed" if row["market"].get("listed") else "unlisted"] += 1
            if repaid is not None:
                repaid_values.append(repaid)
            if repaid is not None and seized is not None:
                gross = seized - repaid
                gross_values.append(gross)
                gross_signs["positive" if gross > 0 else "negative" if gross < 0 else "zero"] += 1
            else:
                gross_signs["unknown"] += 1
            if loan["address"].lower() == coll["address"].lower():
                delta_raw = int(d["seizedAssets"]) - int(d["repaidAssets"])
                same_asset["events"] += 1
                same_asset["positive" if delta_raw > 0 else "negative" if delta_raw < 0 else "zero"] += 1
        def pct(values, q):
            if not values:
                return None
            ordered = sorted(values)
            return ordered[max(0, min(len(ordered) - 1, int(__import__("math").ceil(q * len(ordered)) - 1)))]
        return {"event_rows": len(sample), "distinct_tx": len({tx_key(row) for row in sample}),
                "repaid_priced_n": len(repaid_values), "repaid_unknown_n": len(sample) - len(repaid_values),
                "repaid_current_usd_bucket_counts": {k: bucket_counts.get(k, 0) for k in ("<100", "100-1k", "1k-10k", ">10k", "unknown")},
                "gross_current_usd_proxy_n": len(gross_values), "gross_current_usd_proxy_unknown_n": len(sample) - len(gross_values),
                "gross_median_current_usd_proxy": median(gross_values) if gross_values else None,
                "gross_p90_current_usd_proxy": pct(gross_values, .90), "listed_event_rows": listed.get("listed", 0),
                "unlisted_event_rows": listed.get("unlisted", 0),
                "gross_sign_counts_current_proxy": {k: gross_signs.get(k, 0) for k in ("positive", "negative", "zero", "unknown")},
                "same_asset_raw_gross_sign_counts": {k: same_asset.get(k, 0) for k in ("positive", "negative", "zero")},
                "same_asset_event_rows": same_asset.get("events", 0)}
    result["full_population"] = {"90d": population_stats(rows), "30d": population_stats([r for r in rows if int(r["timestamp"]) >= cutoff_30d]),
        "30d_cutoff_timestamp": cutoff_30d, "interpretation": "current-price revaluation of historical raw amounts; gross is seized value minus repaid value; neither is transaction-time PnL or executable quote"}
    (OUT / "r016_analysis.json").write_text(json.dumps(result, indent=2))
    print(json.dumps({"coverage": coverage, "selected_distinct_tx": len(selected), "selected_event_rows": sum(plan["events_per_tx"].values()),
        "reused_receipts": sum(h in {SEED_TX, FORWARD_TX} for h in selected), "chain_receipts_present": sum(bool(x["verified_events"]) for x in result["selected_tx"]),
        "verified_events": result["event_rows_verified"], "prices_loaded": len(price_lookup), "result": str(OUT / "r016_analysis.json")}, sort_keys=True))
    return result


def bucket(value):
    if value is None:
        return "unknown"
    if value < 100:
        return "<100"
    if value < 1000:
        return "100-1k"
    if value < 10000:
        return "1k-10k"
    return ">10k"


if __name__ == "__main__":
    run()
