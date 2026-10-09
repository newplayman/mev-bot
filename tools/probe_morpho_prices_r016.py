#!/usr/bin/env python3
"""Bounded current-price snapshot for the 90d-active Base Morpho market set."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from research.base.rpc_pool import RpcCallError, RpcPool

BASE = Path("/Volumes/My Passport/Local-Migrations/base-research-data/T-004/R016")
OUT = BASE / "prices"
RAW_LIMIT = 10 * 1024 * 1024


def save_result(pool: RpcPool, label: str, query: str, variables: dict | None = None) -> dict | None:
    try:
        result = pool.query_morpho_graphql(query, variables, timeout=20, return_meta=True)
    except RpcCallError as exc:
        details = getattr(exc, "details", {})
        raw = details.get("raw_text")
        metadata = {k: details.get(k) for k in ("provider", "request_id", "attempt_id", "http_status", "raw_sha256", "error_type")}
        metadata["query_sha256"] = hashlib.sha256(query.encode()).hexdigest()
        if raw is not None and len(raw.encode("utf-8")) <= RAW_LIMIT:
            (OUT / f"{label}.json").write_text(raw, encoding="utf-8")
        (OUT / f"{label}.meta.json").write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")
        print(f"{label}: error_type={metadata['error_type']} request_id={metadata['request_id']} attempt_id={metadata['attempt_id']} raw_sha256={metadata['raw_sha256']}")
        return None
    raw = result.pop("raw_text")
    if len(raw.encode("utf-8")) > RAW_LIMIT:
        raise RuntimeError("response exceeds 10 MB output budget")
    metadata = {k: result[k] for k in ("provider", "request_id", "attempt_id", "http_status", "raw_sha256")}
    metadata["query_sha256"] = hashlib.sha256(query.encode()).hexdigest()
    if variables:
        metadata["variables"] = variables
    (OUT / f"{label}.json").write_text(raw, encoding="utf-8")
    (OUT / f"{label}.meta.json").write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")
    print(f"{label}: provider={result['provider']} request_id={result['request_id']} attempt_id={result['attempt_id']} http={result['http_status']} raw_sha256={result['raw_sha256']} raw_bytes={len(raw.encode())}")
    return result["body"]


def load_active_markets() -> list[str]:
    raw_dir = BASE / "official_90d" / "raw"
    markets = set()
    for path in sorted(raw_dir.glob("page_*.json")):
        body = json.loads(path.read_text(encoding="utf-8"))
        for item in body["data"]["marketTransactions"]["items"]:
            if item.get("chain", {}).get("id") == 8453 and item.get("type") == "Liquidation":
                market_id = item.get("market", {}).get("marketId")
                if isinstance(market_id, str) and market_id.startswith("0x"):
                    markets.add(market_id)
    return sorted(markets)


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    market_ids = load_active_markets()
    if len(market_ids) != 78:
        raise SystemExit(f"expected the frozen 78-market set; found {len(market_ids)}")
    pool = RpcPool.from_env(public_endpoints=False, start_rps=0.2)
    schema_query = '''query R016PriceSchema { price: __type(name:"AssetPrice") { name fields { name args { name type { kind name ofType { kind name } } } type { kind name ofType { kind name } } } } }'''
    schema = save_result(pool, "schema_asset_price", schema_query)
    if not schema or not schema.get("data", {}).get("price"):
        pool.close()
        return 2
    fields = {x["name"]: x for x in schema["data"]["price"].get("fields", [])}
    if "usd" not in fields:
        print("schema_asset_price: AssetPrice.usd not exposed; price result unknown")
        pool.close()
        return 3
    selected = ["usd"]
    for name in ("timestamp", "updatedAt", "lastUpdated", "lastUpdatedAt"):
        if name in fields:
            selected.append(name)
            break
    price_selection = "price { " + " ".join(selected) + " }"
    query = '''query R016ActiveMarketPrices($where: MarketFilters!, $first: Int!, $skip: Int!) {
      markets(where:$where, first:$first, skip:$skip) {
        pageInfo { countTotal count limit skip }
        items { chain { id } marketId loanAsset { address symbol decimals ''' + price_selection + ''' }
          collateralAsset { address symbol decimals ''' + price_selection + ''' } }
      }
    }'''
    variables = {"where": {"chainId_in": [8453], "uniqueKey_in": market_ids}, "first": 100, "skip": 0}
    body = save_result(pool, "active_market_prices_page_000", query, variables)
    if body is None:
        pool.close()
        return 4
    if body.get("data") is None:
        print("active_market_prices_page_000: null data; no price coverage inferred")
        pool.close()
        return 5
    page = body["data"]["markets"]
    items = page.get("items", [])
    page_info = page.get("pageInfo", {})
    covered = {item.get("marketId", "").lower() for item in items}
    expected = {x.lower() for x in market_ids}
    missing = sorted(expected - covered)
    extra = sorted(covered - expected)
    loan_null = sum((item.get("loanAsset") or {}).get("price") is None for item in items)
    collateral_null = sum((item.get("collateralAsset") or {}).get("price") is None for item in items)
    report = {"expected_market_count": len(market_ids), "returned_market_count": len(items),
              "page_info": page_info, "missing_market_ids": missing, "unexpected_market_ids": extra,
              "loan_price_null_count": loan_null, "collateral_price_null_count": collateral_null,
              "price_fields_selected": selected}
    (OUT / "coverage_summary.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print("coverage=" + json.dumps(report, separators=(",", ":")))
    pool.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
