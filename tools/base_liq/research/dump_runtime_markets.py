#!/usr/bin/env python3
"""One-shot dump of Base Morpho Blue market params (same universe as the C112-A observer) for runtime_market_registry.
Gate: 1 request at a time, >=10 s apart, any HTTP 4xx/429 or GraphQL error stops without retry (worst case 360 req/h)."""
import json, sys, time, urllib.request, urllib.error
from pathlib import Path

try:
    from research import host_rpc_guard
except ImportError:
    import host_rpc_guard

URL = "https://blue-api.morpho.org/graphql"
QUERY = """query($first: Int!, $skip: Int!) {
  markets(first: $first, skip: $skip, where: { chainId_in: [8453], borrowAssets_gte: 1 }) {
    pageInfo { countTotal }
    items { marketId lltv irmAddress oracle { address } loanAsset { address symbol decimals } collateralAsset { address symbol decimals } }
  }
}"""


def main(out: Path) -> int:
    items, skip, total = [], 0, None
    while total is None or skip < total:
        if skip:
            time.sleep(10)
        req = urllib.request.Request(URL, json.dumps({"query": QUERY, "variables": {"first": 200, "skip": skip}}).encode(),
                                     {"Content-Type": "application/json", "User-Agent": "C112-Shadow/1.0"})
        try:
            with host_rpc_guard.acquire(URL, min_interval=10.0):
                with urllib.request.urlopen(req, timeout=30) as resp:  # HTTPError (4xx/5xx) propagates: stop, no retry
                    body = json.loads(resp.read())
        except urllib.error.HTTPError as exc:
            if host_rpc_guard.is_rate_limit_error(exc):
                host_rpc_guard.report_rate_limit(URL, reason=f"HTTP {exc.code} rate limit")
            raise
        if body.get("errors"):
            if host_rpc_guard.is_rate_limit_error(body.get("errors")):
                host_rpc_guard.report_rate_limit(URL, reason=f"GraphQL rate limit error: {str(body.get('errors'))[:100]}")
            raise SystemExit(f"GRAPHQL_ERROR {str(body['errors'])[:200]}")
        page = body["data"]["markets"]
        total = page["pageInfo"]["countTotal"]
        if not page["items"]:
            break
        items += page["items"]
        skip += len(page["items"])
    rows = [{"market_id": m["marketId"].lower(), "loan_token": m["loanAsset"]["address"],
             "loan_symbol": m["loanAsset"]["symbol"], "collateral_token": (m.get("collateralAsset") or {}).get("address"),
             "collateral_symbol": (m.get("collateralAsset") or {}).get("symbol"),
             "oracle": (m.get("oracle") or {}).get("address"), "irm": m.get("irmAddress"), "lltv": str(m["lltv"])}
            for m in items]
    out.write_text(json.dumps({"source": URL, "dumped_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                               "count_total": total, "markets": rows}, indent=1))
    print(json.dumps({"out": str(out), "count_total": total, "rows": len(rows),
                      "missing_params": sum(1 for r in rows if not all((r["collateral_token"], r["oracle"], r["irm"])))}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(Path(sys.argv[1])))
