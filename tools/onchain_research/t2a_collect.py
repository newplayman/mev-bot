#!/usr/bin/env python3
"""T2a: DefiLlama chain + DEX volume collection (stdlib only, read-only, free endpoints).

Usage: python3 t2a_collect.py <raw_dir>
Writes raw JSON into <raw_dir> and prints a compact summary to stdout.
"""
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

UA = "t2a-chain-research/1.0 (read-only)"
SLEEP_S = 1.2


def get_json(url, retries=4):
    backoff = 5.0
    for attempt in range(retries):
        req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            if e.code == 429 and attempt < retries - 1:
                time.sleep(backoff)
                backoff *= 2
                continue
            raise
        except urllib.error.URLError:
            if attempt < retries - 1:
                time.sleep(backoff)
                backoff *= 2
                continue
            raise
    raise RuntimeError("unreachable")


def save(raw_dir, name, obj):
    with open(os.path.join(raw_dir, name), "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False)


def main():
    raw_dir = sys.argv[1]
    os.makedirs(raw_dir, exist_ok=True)
    q = "excludeTotalDataChart=true&excludeTotalDataChartBreakdown=true"

    chains = get_json("https://api.llama.fi/v2/chains")
    save(raw_dir, "chains.json", chains)
    time.sleep(SLEEP_S)

    overview = get_json(f"https://api.llama.fi/overview/dexs?{q}")
    save(raw_dir, "dexs_overview.json", overview)
    time.sleep(SLEEP_S)

    # Aggregate protocol-level breakdown30d / breakdown24h by DefiLlama chain slug.
    agg30, agg24 = {}, {}
    per_slug_protocols = {}
    for p in overview.get("protocols", []):
        name = p.get("displayName") or p.get("name")
        for key, agg in (("breakdown30d", agg30), ("breakdown24h", agg24)):
            bd = p.get(key) or {}
            for slug, versions in bd.items():
                if not isinstance(versions, dict):
                    continue
                for _ver, vol in versions.items():
                    v = float(vol or 0)
                    agg[slug] = agg.get(slug, 0.0) + v
                    if key == "breakdown30d" and v > 0:
                        per_slug_protocols.setdefault(slug, {})
                        per_slug_protocols[slug][name] = per_slug_protocols[slug].get(name, 0.0) + v

    # Per-chain endpoint (exact chain-level totals) for EVM chains with 30d agg >= $1M,
    # to cross-check the aggregate and record the official chain-level figure.
    evm = [c for c in chains if c.get("chainId")]
    per_chain = {}
    for c in evm:
        name = c["name"]
        url = "https://api.llama.fi/overview/dexs/" + urllib.parse.quote(name) + "?" + q
        try:
            d = get_json(url)
            per_chain[name] = {
                "total24h": d.get("total24h"),
                "total30d": d.get("total30d"),
                "protocol_count": len(d.get("protocols") or []),
                "url": url,
            }
            safe = "".join(ch if ch.isalnum() else "_" for ch in name)
            save(raw_dir, f"dexs_chain_{safe}.json", d)
        except Exception as e:  # keep going; record failure
            per_chain[name] = {"error": str(e), "url": url}
        time.sleep(SLEEP_S)

    save(raw_dir, "agg_by_slug.json", {
        "agg30": agg30, "agg24": agg24,
        "per_slug_top_protocols30": {
            s: sorted(v.items(), key=lambda kv: -kv[1])[:5] for s, v in per_slug_protocols.items()
        },
    })
    save(raw_dir, "per_chain_totals.json", per_chain)
    print(f"evm_chains={len(evm)} per_chain_ok={sum(1 for v in per_chain.values() if 'error' not in v)}")


if __name__ == "__main__":
    main()
