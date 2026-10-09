#!/usr/bin/env python3
"""R017 Morpho reward approximation and size-bucket competition summary.

Every HTTP query is routed through the fixed-endpoint RpcPool adapter. Historical
prices are nearest-prior API points, not block-exact oracle values or executable
quotes. Transaction amounts remain integer/Decimal values throughout.
"""
from __future__ import annotations

import bisect
import hashlib
import json
import math
from collections import Counter, defaultdict
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from research.base.rpc_pool import RpcCallError, RpcPool

BASE = Path("/Volumes/My Passport/Local-Migrations/base-research-data/T-004/R016")
OUT = Path("/Volumes/My Passport/Local-Migrations/base-research-data/T-004/R017/rewards")
RAW_LIMIT = 100 * 1024 * 1024
PRICE_QUERY = """query R017AssetHistoricalPrices($where: AssetsFilters!, $first: Int!, $skip: Int!, $options: TimeseriesOptions!) {
  assets(where: $where, first: $first, skip: $skip) {
    pageInfo { countTotal count limit skip }
    items { address symbol decimals isListed historicalPriceUsd(options: $options) { x y } }
  }
}"""


def load_rows() -> tuple[list[dict[str, Any]], dict[str, Any]]:
    folder = BASE / "official_90d"
    state = json.loads((folder / "scan_state.json").read_text(encoding="utf-8"))
    rows: list[dict[str, Any]] = []
    for page in state["pages"]:
        path = folder / "raw" / Path(page["raw_path"]).name
        body = json.loads(path.read_text(encoding="utf-8"))
        rows.extend(body["data"]["marketTransactions"]["items"])
    return rows, state


def asset_universe(rows: list[dict[str, Any]]) -> list[str]:
    return sorted({
        asset["address"].lower()
        for row in rows
        for asset in (row.get("market", {}).get("loanAsset"), row.get("market", {}).get("collateralAsset"))
        if asset and isinstance(asset.get("address"), str)
    })


def json_write(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")


def fetch_hourly_history(rows: list[dict[str, Any]], state: dict[str, Any]) -> dict[str, Any]:
    assets = asset_universe(rows)
    start = int(state["timestamp_gte_30d"]) - 3600
    end = int(state["timestamp_lte"])
    variables = {
        "where": {"chainId_in": [8453], "address_in": assets},
        "first": 100,
        "skip": 0,
        "options": {"startTimestamp": start, "endTimestamp": end, "interval": "HOUR"},
    }
    pool = RpcPool.from_env(public_endpoints=False, start_rps=0.2)
    try:
        try:
            result = pool.query_morpho_graphql(PRICE_QUERY, variables, timeout=45, return_meta=True)
        except RpcCallError as exc:
            details = getattr(exc, "details", {}) or {}
            error_meta = {key: details.get(key) for key in ("provider", "request_id", "attempt_id", "http_status", "raw_sha256")}
            error_meta.update({"query_sha256": hashlib.sha256(PRICE_QUERY.encode()).hexdigest(),
                               "assets_requested": len(assets), "stored_at_utc": datetime.now(timezone.utc).isoformat()})
            raw = details.get("raw_text")
            if raw is not None and len(raw.encode("utf-8")) <= RAW_LIMIT:
                (OUT / "raw" / "asset_history_30d_hourly_error.json").write_text(raw, encoding="utf-8")
            json_write(OUT / "meta" / "asset_history_30d_hourly_error.json", error_meta)
            raise
    finally:
        pool.close()

    raw = result.pop("raw_text")
    if len(raw.encode("utf-8")) > RAW_LIMIT:
        raise RuntimeError("response_over_100MB_cap")
    raw_path = OUT / "raw" / "asset_history_30d_hourly.json"
    raw_path.parent.mkdir(parents=True, exist_ok=True)
    raw_path.write_text(raw, encoding="utf-8")  # raw first
    body = result.pop("body")
    meta = {key: result.get(key) for key in ("provider", "request_id", "attempt_id", "http_status", "raw_sha256")}
    meta.update({"query_sha256": hashlib.sha256(PRICE_QUERY.encode()).hexdigest(),
                 "assets_requested": len(assets), "variables": variables,
                 "raw_bytes": len(raw.encode()), "stored_at_utc": datetime.now(timezone.utc).isoformat()})
    json_write(OUT / "meta" / "asset_history_30d_hourly.json", meta)
    data = body["data"]["assets"]
    items = data.get("items", [])
    returned = {str(item.get("address", "")).lower() for item in items}
    expected = set(assets)
    point_counts = {str(item["address"]).lower(): len(item.get("historicalPriceUsd") or []) for item in items}
    coverage = {
        "freeze_utc": state["frozen_at_utc"],
        "query_start_utc": datetime.fromtimestamp(start, timezone.utc).isoformat().replace("+00:00", "Z"),
        "window_start_30d_utc": datetime.fromtimestamp(state["timestamp_gte_30d"], timezone.utc).isoformat().replace("+00:00", "Z"),
        "query_end_utc": datetime.fromtimestamp(end, timezone.utc).isoformat().replace("+00:00", "Z"),
        "expected_asset_count": len(assets), "returned_asset_count": len(items),
        "page_info": data.get("pageInfo"), "missing_addresses": sorted(expected - returned),
        "unexpected_addresses": sorted(returned - expected), "point_count_by_asset": point_counts,
        "total_points": sum(point_counts.values()), "empty_series": sorted(a for a, n in point_counts.items() if n == 0),
        "raw_path": str(raw_path), "meta_path": str(OUT / "meta" / "asset_history_30d_hourly.json"),
        "request_id": meta["request_id"], "attempt_id": meta["attempt_id"],
        "raw_sha256": meta["raw_sha256"], "raw_bytes": meta["raw_bytes"],
        "price_kind": "Morpho historicalPriceUsd hourly points; nearest-prior only; approximate, not block oracle/executable quote",
    }
    json_write(OUT / "hourly_price_coverage.json", coverage)
    print(f"history_assets requested={len(assets)} returned={len(items)} points={coverage['total_points']} missing={len(coverage['missing_addresses'])} empty={len(coverage['empty_series'])} request_id={meta['request_id']} attempt_id={meta['attempt_id']} sha256={meta['raw_sha256']} bytes={meta['raw_bytes']}")
    return {"items": items, "coverage": coverage}


def load_history(path: Path | None = None) -> dict[str, list[dict[str, Any]]]:
    path = path or (OUT / "raw" / "asset_history_30d_hourly.json")
    body = json.loads(path.read_text(encoding="utf-8"))
    result: dict[str, list[dict[str, Any]]] = {}
    for item in body["data"]["assets"]["items"]:
        result[str(item["address"]).lower()] = sorted(item.get("historicalPriceUsd") or [], key=lambda p: float(p["x"]))
    return result


def nearest_prior(points: list[dict[str, Any]], timestamp: int) -> tuple[Decimal | None, int | None]:
    """Return nearest non-null y with x <= timestamp and its exact age in seconds."""
    xs = [int(float(point["x"])) for point in points]
    index = bisect.bisect_right(xs, timestamp) - 1
    while index >= 0:
        point = points[index]
        value = point.get("y")
        if value is not None:
            return Decimal(str(value)), timestamp - xs[index]
        index -= 1
    return None, None


def amount_usd(raw: Any, decimals: Any, price: Decimal | None) -> Decimal | None:
    if raw is None or decimals is None or price is None:
        return None
    try:
        dec = Decimal(str(decimals))
        if dec != dec.to_integral_value():
            return None
        return Decimal(str(raw)) * price / (Decimal(10) ** int(dec))
    except (InvalidOperation, ValueError, OverflowError):
        return None


def bucket(value: Decimal | None) -> str:
    if value is None:
        return "unknown"
    if value < 100:
        return "<$100"
    if value < 1000:
        return "$100–<$1k"
    if value < 10000:
        return "$1k–<$10k"
    return "≥$10k"


def load_current_prices() -> dict[str, Decimal]:
    path = BASE / "prices" / "active_market_prices_page_000.json"
    body = json.loads(path.read_text(encoding="utf-8"))
    out: dict[str, Decimal] = {}
    for market in body["data"]["markets"]["items"]:
        for field in ("loanAsset", "collateralAsset"):
            asset = market.get(field) or {}
            price = (asset.get("price") or {}).get("usd")
            if price is not None and asset.get("address"):
                out[asset["address"].lower()] = Decimal(str(price))
    return out


def competition(rows: list[dict[str, Any]], current_prices: dict[str, Decimal], start: int, end: int,
                historical_repaid_values: dict[tuple[str, str], Decimal | None] | None = None) -> dict[str, Any]:
    window = [r for r in rows if start <= int(r["timestamp"]) <= end]
    buckets: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in window:
        market = row["market"]
        loan, coll = market["loanAsset"], market.get("collateralAsset") or {}
        price = current_prices.get(str(loan["address"]).lower())
        key = (row["txHash"].lower(), str(row["logIndex"]))
        repaid = (historical_repaid_values.get(key) if historical_repaid_values is not None else
                  amount_usd(row["data"].get("repaidAssets"), loan.get("decimals"), price))
        rowcopy = dict(row)
        rowcopy["_repaid_current_usd"] = repaid
        rowcopy["_bucket"] = bucket(repaid)
        rowcopy["_listed"] = market.get("listed")
        buckets[rowcopy["_bucket"]].append(rowcopy)

    output: dict[str, Any] = {"rows": len(window), "tx_count": len({r["txHash"].lower() for r in window}), "buckets": {}}
    for name in ("<$100", "$100–<$1k", "$1k–<$10k", "≥$10k", "unknown"):
        group = buckets[name]
        actors = Counter(str(r["data"].get("liquidator", "")).lower() for r in group)
        tx_actor_sets: dict[str, set[str]] = defaultdict(set)
        actor_all: Counter[str] = Counter()
        listed_counts = Counter()
        for row in group:
            tx_actor_sets[row["txHash"].lower()].add(str(row["data"].get("liquidator", "")).lower())
            actor_all[str(row["data"].get("liquidator", "")).lower()] += 1
            listed_counts[str(row.get("_listed"))] += 1
        totals_by_actor: Counter[str] = Counter(str(r["data"].get("liquidator", "")).lower() for r in window)
        small_actor = []
        for actor, nsmall in actors.most_common(10):
            nall = totals_by_actor[actor]
            small_actor.append({"liquidator": actor, "small_bucket_rows": nsmall,
                                "all_window_rows": nall,
                                "share_of_this_bucket": nsmall / len(group) if group else None,
                                "share_of_liquidator_rows_that_are_this_bucket": nsmall / nall if nall else None})
        # Transaction-presence shares can overlap where one tx has multiple liquidators.
        tx_presence = Counter(actor for actor_set in tx_actor_sets.values() for actor in actor_set if actor)
        tx_total = len({r["txHash"].lower() for r in group})
        top = actors.most_common()
        output["buckets"][name] = {
            "rows": len(group), "tx_count": tx_total,
            "repaid_usd_proxy_min": str(min((r["_repaid_current_usd"] for r in group if r["_repaid_current_usd"] is not None), default="")),
            "repaid_usd_proxy_max": str(max((r["_repaid_current_usd"] for r in group if r["_repaid_current_usd"] is not None), default="")),
            "independent_liquidator_addresses": len([a for a in actors if a]),
            "top1_top3_top5_event_share": [sum(n for _, n in top[:k]) / len(group) if group else None for k in (1, 3, 5)],
            "top1_top3_top5_distinct_tx_presence_share_nonexclusive": [sum(n for _, n in tx_presence.most_common(k)) / tx_total if tx_total else None for k in (1, 3, 5)],
            "transactions_with_multiple_liquidator_addresses": sum(len(s) > 1 for s in tx_actor_sets.values()),
            "listed_vs_unlisted_event_rows": dict(listed_counts),
            "small_order_specialists_by_liquidator": small_actor,
        }
    output["listed_vs_unlisted_by_bucket"] = {
        listing: {name: sum(1 for row in window if str(row["market"].get("listed")) == listing and bucket(
            amount_usd(row["data"].get("repaidAssets"), row["market"]["loanAsset"].get("decimals"),
                       current_prices.get(str(row["market"]["loanAsset"]["address"]).lower()))) == name)
                  for name in ("<$100", "$100–<$1k", "$1k–<$10k", "≥$10k", "unknown")}
        for listing in ("True", "False", "None")
    }
    small_rows = [row for group_name in ("<$100", "$100–<$1k") for row in buckets[group_name]]
    small_actor_counts = Counter(str(row["data"].get("liquidator", "")).lower() for row in small_rows)
    all_actor_counts = Counter(str(row["data"].get("liquidator", "")).lower() for row in window)
    output["lt_1k_specialists_by_liquidator"] = [
        {"liquidator": actor, "lt_1k_rows": count, "all_window_rows": all_actor_counts[actor],
         "share_of_lt_1k_rows": count / len(small_rows) if small_rows else None,
         "share_of_liquidator_rows_that_are_lt_1k": count / all_actor_counts[actor] if all_actor_counts[actor] else None}
        for actor, count in small_actor_counts.most_common(10)
    ]
    output["lt_1k_total_rows"] = len(small_rows)
    return output


def reward_estimates(rows: list[dict[str, Any]], history: dict[str, list[dict[str, Any]]], start: int, end: int) -> dict[str, Any]:
    result = []
    for row in rows:
        timestamp = int(row["timestamp"])
        if not start <= timestamp <= end:
            continue
        market = row["market"]
        loan = market["loanAsset"]
        collateral = market.get("collateralAsset")
        if not collateral:
            continue
        loan_price, loan_age = nearest_prior(history.get(loan["address"].lower(), []), timestamp)
        collateral_price, collateral_age = nearest_prior(history.get(collateral["address"].lower(), []), timestamp)
        repaid_usd = amount_usd(row["data"].get("repaidAssets"), loan.get("decimals"), loan_price)
        seized_usd = amount_usd(row["data"].get("seizedAssets"), collateral.get("decimals"), collateral_price)
        gross = seized_usd - repaid_usd if seized_usd is not None and repaid_usd is not None else None
        result.append({"event_key": [row["txHash"].lower(), str(row["logIndex"])],
                       "txHash": row["txHash"], "blockNumber": row["blockNumber"], "timestamp": timestamp,
                       "marketId": market["marketId"], "liquidator": row["data"].get("liquidator"),
                       "borrower": row.get("user", {}).get("address"), "listed": market.get("listed"),
                       "repaid_usd_historical_nearest_prior": str(repaid_usd) if repaid_usd is not None else None,
                       "seized_usd_historical_nearest_prior": str(seized_usd) if seized_usd is not None else None,
                       "gross_reward_usd_proxy": str(gross) if gross is not None else None,
                       "historical_repaid_bucket": bucket(repaid_usd), "loan_price_age_seconds": loan_age,
                       "collateral_price_age_seconds": collateral_age,
                       "loan_price_timestamp": timestamp - loan_age if loan_age is not None else None,
                       "collateral_price_timestamp": timestamp - collateral_age if collateral_age is not None else None})
    grouped: dict[str, list[Decimal]] = defaultdict(list)
    unknown = Counter()
    for row in result:
        gross = row["gross_reward_usd_proxy"]
        if gross is None:
            unknown[row["historical_repaid_bucket"]] += 1
        else:
            grouped[row["historical_repaid_bucket"]].append(Decimal(gross))
    stats = {}
    for name in ("<$100", "$100–<$1k", "$1k–<$10k", "≥$10k", "unknown"):
        values = sorted(grouped[name])
        def percentile(p: float) -> str | None:
            if not values:
                return None
            return str(values[max(0, math.ceil(p * len(values)) - 1)])
        if values:
            middle = len(values) // 2
            med = values[middle] if len(values) % 2 else (values[middle - 1] + values[middle]) / 2
            med_text = str(med)
        else:
            med_text = None
        stats[name] = {"n_priced": len(values), "n_unpriced": unknown[name],
                       "median_gross_reward_usd_approx": med_text, "p90_gross_reward_usd_approx": percentile(0.9)}

    priced_events = [row for row in result if row["gross_reward_usd_proxy"] is not None]

    def integer_summary(values: list[int]) -> dict[str, Any]:
        ordered = sorted(values)
        return {"n": len(ordered),
                "median_seconds": (ordered[len(ordered) // 2] if len(ordered) % 2 else
                                   (ordered[len(ordered) // 2 - 1] + ordered[len(ordered) // 2]) / 2) if ordered else None,
                "p90_seconds_nearest_rank": ordered[math.ceil(0.9 * len(ordered)) - 1] if ordered else None,
                "max_seconds": max(ordered) if ordered else None,
                "over_1h": sum(value > 3600 for value in ordered),
                "over_6h": sum(value > 21600 for value in ordered),
                "over_12h": sum(value > 43200 for value in ordered)}

    ages = {
        "loan": integer_summary([int(row["loan_price_age_seconds"]) for row in priced_events]),
        "collateral": integer_summary([int(row["collateral_price_age_seconds"]) for row in priced_events]),
        "worst_side_per_event": integer_summary([
            max(int(row["loan_price_age_seconds"]), int(row["collateral_price_age_seconds"]))
            for row in priced_events]),
    }

    def gross_summary(events: list[dict[str, Any]]) -> dict[str, Any]:
        values = sorted(Decimal(row["gross_reward_usd_proxy"]) for row in events)
        if not values:
            return {"n": 0, "median": None, "p90_nearest_rank": None, "positive": 0, "negative": 0, "zero": 0}
        middle = len(values) // 2
        med = values[middle] if len(values) % 2 else (values[middle - 1] + values[middle]) / 2
        return {"n": len(values), "median": str(med),
                "p90_nearest_rank": str(values[math.ceil(0.9 * len(values)) - 1]),
                "positive": sum(value > 0 for value in values),
                "negative": sum(value < 0 for value in values),
                "zero": sum(value == 0 for value in values)}

    stale_sensitivity = {}
    for max_age in (3600, 21600):
        kept = [row for row in priced_events
                if max(int(row["loan_price_age_seconds"]), int(row["collateral_price_age_seconds"])) <= max_age]
        stale_sensitivity[str(max_age)] = {"max_worst_side_age_seconds": max_age,
                                           "dropped_stale_events": len(priced_events) - len(kept),
                                           **gross_summary(kept)}
    return {"events": result, "bucket_stats": stats, "priced_count": sum(map(len, grouped.values())),
            "unpriced_count": sum(unknown.values()),
            "price_age_seconds_for_fully_priced_events": ages,
            "stale_sensitivity_for_fully_priced_events": stale_sensitivity,
            "method": "USD gross proxy = nearest-prior Morpho historicalPriceUsd(seized token) × seized raw units − nearest-prior loan token USD × repaid raw units; no execution quote, no fee/slippage, and all ages retained"}


def bucket_migration(rows: list[dict[str, Any]], current_prices: dict[str, Decimal],
                     history: dict[str, list[dict[str, Any]]], start: int, end: int) -> dict[str, Any]:
    matrix: dict[str, Counter[str]] = defaultdict(Counter)
    for row in rows:
        timestamp = int(row["timestamp"])
        if not start <= timestamp <= end:
            continue
        market = row["market"]
        loan = market["loanAsset"]
        address = str(loan["address"]).lower()
        current_value = amount_usd(row["data"].get("repaidAssets"), loan.get("decimals"), current_prices.get(address))
        historical_price, _ = nearest_prior(history.get(address, []), timestamp)
        historical_value = amount_usd(row["data"].get("repaidAssets"), loan.get("decimals"), historical_price)
        matrix[bucket(current_value)][bucket(historical_value)] += 1
    labels = ("<$100", "$100–<$1k", "$1k–<$10k", "≥$10k", "unknown")
    matrix_out = {current: {historical: matrix[current][historical] for historical in labels}
                  for current in labels}
    total = sum(sum(row.values()) for row in matrix_out.values())
    same_bucket = sum(matrix_out[label][label] for label in labels)
    return {"current_snapshot_bucket_rows_to_historical_nearest_prior_bucket_rows": matrix_out,
            "total_rows": total, "same_bucket_rows": same_bucket,
            "migrated_or_became_unknown_rows": total - same_bucket,
            "definition": "repaidAssets USD bins under R016 current Asset.price snapshot vs R017 historicalPriceUsd nearest-prior hourly value; both are provisional valuation bins"}


def main() -> int:
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--fetch", action="store_true", help="fetch one 30d hourly historical price page for the 60 asset universe")
    args = parser.parse_args()
    rows, state = load_rows()
    if args.fetch:
        price_data = fetch_hourly_history(rows, state)
        history = {str(item["address"]).lower(): sorted(item.get("historicalPriceUsd") or [], key=lambda p: float(p["x"]))
                   for item in price_data["items"]}
    else:
        history = load_history()
    prices = load_current_prices()
    summary = json.loads((OUT / "hourly_price_coverage.json").read_text(encoding="utf-8")) if (OUT / "hourly_price_coverage.json").exists() else None
    start30, end, start90 = int(state["timestamp_gte_30d"]), int(state["timestamp_lte"]), int(state["timestamp_gte_90d"])
    comp30 = competition(rows, prices, start30, end)
    comp90 = competition(rows, prices, start90, end)
    gross30 = reward_estimates(rows, history, start30, end)
    historical_values = {
        (event["txHash"].lower(), str(event["event_key"][1])):
        (Decimal(event["repaid_usd_historical_nearest_prior"])
         if event["repaid_usd_historical_nearest_prior"] is not None else None)
        for event in gross30["events"]
    }
    comp30_historical = competition(rows, prices, start30, end, historical_values)
    migration30 = bucket_migration(rows, prices, history, start30, end)
    output = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "freeze_utc": state["frozen_at_utc"],
        "source_limits": {"competition_size_buckets": "R016 active-market API spot snapshot; provisional current-repaid USD bins, not historical scale",
                          "historical_reward_prices": "Morpho historicalPriceUsd hourly nearest-prior points, approximate timestamped USD values, not oracle/executable quotes",
                          "caller": "liquidator field is protocol/API label; transaction EOA caller not inferred for 3,224 rows"},
        "universe": {"rows_90d": len(rows), "unique_assets": len(asset_universe(rows)),
                     "rows_30d": sum(start30 <= int(r["timestamp"]) <= end for r in rows),
                     "rows_are_events_not_transactions": True},
        "competition_30d": comp30, "competition_30d_historical_nearest_prior": comp30_historical,
        "competition_90d": comp90,
        "historical_gross_reward_30d_hourly": gross30,
        "repaid_bucket_migration_30d": migration30,
        "hourly_price_manifest": summary,
    }
    json_write(OUT / "r017_rewards_competition_summary.json", output)
    gross_path = OUT / "r017_30d_historical_gross_events.json"
    json_write(gross_path, gross30)
    print(f"events30d={comp30['rows']} tx30d={comp30['tx_count']} current_price_assets={len(prices)} hourly_assets={len(history)} priced_gross={gross30['priced_count']} unpriced={gross30['unpriced_count']}")
    for window_name, comp in (("30d", comp30), ("90d", comp90)):
        print(window_name + " buckets=" + json.dumps({k:{"rows":v["rows"],"tx":v["tx_count"],"liquidators":v["independent_liquidator_addresses"],"event_shares":v["top1_top3_top5_event_share"]} for k,v in comp['buckets'].items()},separators=(',',':')))
    print("summary=" + str(OUT / "r017_rewards_competition_summary.json"))
    print("bucket_migration=" + json.dumps(migration30, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
