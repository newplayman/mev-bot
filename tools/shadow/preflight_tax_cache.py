#!/usr/bin/env python3
"""
tools/shadow/preflight_tax_cache.py -- R20: read-only pre-flight check for the
persistent transfer-tax probe cache (tools.rh_tax_probe_cache) BEFORE starting
a live tools/shadow/runner.py session -- the incident this closes: on
2026-09-28 every single order from an Ohio shadow session had
tax_status=UNKNOWN because the tax cache file at the resolved path was
missing, and runner.py logged nothing about it (see runner.py's
TAX_CACHE_MISSING_OR_EMPTY gate, added in the same change as this tool).

Never mutates or writes anything: --tax-cache-file is loaded via
tools.rh_tax_probe_cache.load_cache() (read-only, never raises), and
--registry-file / --shadow-orders-jsonl are plain read-only JSON/JSONL reads.

Two coverage modes, combinable (both run whenever their required input is
given):

1. Registry-based (always available given --registry-file): for every
   RESOLVED pool in the registry, BOTH of its tokens are checked as if they
   were tok_base through THAT pool's own leg, using the exact same key logic
   tools.shadow.quote.lookup_cached_tax_status uses at runtime --
   tools.shadow.quote._recipient_kind_and_addr_for_leg to derive
   (recipient_kind, recipient_addr, rule_version), then
   tools.rh_tax_probe_cache.get_cached_tax_result with that SAME rule_version
   and the module's DEFAULT_TAX_RESULT_TTL_SECONDS (24h) TTL for the actual
   hit/miss decision. A real live signal only ever looks up ONE of a pool's
   two tokens (whichever is tok_base for that specific arb pair, never both),
   so this mode's coverage ratio is a conservative LOWER bound on what a live
   run would actually see -- never an overstatement.

2. Replay-based (only when --shadow-orders-jsonl is given): replays each
   historical order's ACTUAL (tok_base, pool_cheap, pool_expensive, venue)
   tuple -- tok_base re-derived from pair_token0/pair_token1 with the exact
   same rule tools.shadow.quote.quote_signal uses (whichever leg is NOT
   USDG/USDC/WETH) -- against the CURRENT cache, reporting what tax_status a
   rerun would see TODAY given the cache as it stands right now. This is the
   precise, no-over-approximation number, but only covers pairs that were
   actually detected in that prior run.

Exit code 2 if the resolved cache file is missing or has zero tax_results
entries (mirrors runner.py's TAX_CACHE_MISSING_OR_EMPTY gate) -- there is no
meaningful coverage number to report in that case, and printing one would
risk being mistaken for a real measurement.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import tools.rh_tax_probe_cache as tax_cache_mod  # noqa: E402
from tools.shadow.pool_watchlist import V4_POOL_MANAGER_ADDRESS, load_json  # noqa: E402
from tools.shadow.quote import (  # noqa: E402
    TAXV34_PROBE_RULE_VERSION,
    USDC_ADDR,
    USDG_ADDR,
    V2_TAX_PROBE_RULE_VERSION,
    WETH_ADDR,
    _recipient_kind_and_addr_for_leg,
)


def _tok_base_from_pair(pair_token0: str, pair_token1: str) -> Optional[str]:
    """Same rule as tools.shadow.quote.quote_signal: whichever leg is NOT the
    USDG/USDC/WETH pricing leg is tok_base. Returns None if neither leg is
    priceable (mirrors quote_signal's own UNPRICED_TOKEN_PAIR reason -- such
    an order/pool pair would never have been quoted at all, so it
    contributes no lookup either way)."""
    if not pair_token0 or not pair_token1:
        return None
    pair = (pair_token0, pair_token1)
    if USDG_ADDR in pair:
        return pair[0] if pair[1] == USDG_ADDR else pair[1]
    if USDC_ADDR in pair:
        return pair[0] if pair[1] == USDC_ADDR else pair[1]
    if WETH_ADDR in pair:
        return pair[0] if pair[1] == WETH_ADDR else pair[1]
    return None


def _venue_leg(venue: str, pool_addr: str) -> Tuple[str, str, int]:
    """Reconstructs the SAME (recipient_kind, recipient_addr, rule_version)
    triple tools.shadow.quote._recipient_kind_and_addr_for_leg would return,
    from a ShadowOrder's own venue_cheap/venue_expensive string ("v2"/"v3"/
    "v4" -- see pipeline.py's ShadowOrder construction) instead of a
    pool_meta dict, since a historical ShadowOrder record never stored the
    full pool_meta, only this venue label and the pool's own address."""
    if venue == "v4":
        return "V4_POOLMANAGER", V4_POOL_MANAGER_ADDRESS, TAXV34_PROBE_RULE_VERSION
    if venue == "v3":
        return "V3_POOL", pool_addr, TAXV34_PROBE_RULE_VERSION
    return "V2_PAIR", pool_addr, V2_TAX_PROBE_RULE_VERSION


def registry_coverage(
    cache: Dict[str, Any], registry: Dict[str, Any], now_utc: Optional[datetime] = None,
) -> Dict[str, Any]:
    pools = registry.get("pools", {})
    resolved = {k.lower(): v for k, v in pools.items() if v.get("status") == "RESOLVED"}
    total = 0
    known = 0
    by_kind: Dict[str, Dict[str, int]] = {}
    for pool_addr, meta in resolved.items():
        kind, recipient_addr, rule_version = _recipient_kind_and_addr_for_leg(meta, pool_addr)
        bucket = by_kind.setdefault(kind, {"total": 0, "known": 0})
        for token_field in ("token0", "token1"):
            token = meta.get(token_field)
            if not token:
                continue
            total += 1
            bucket["total"] += 1
            hit = tax_cache_mod.get_cached_tax_result(
                cache, token, kind, recipient_addr, rule_version,
                ttl_seconds=tax_cache_mod.DEFAULT_TAX_RESULT_TTL_SECONDS, now_utc=now_utc,
            )
            if hit is not None and hit.get("deficit_bps") is not None:
                known += 1
                bucket["known"] += 1
    return {
        "mode": "registry_both_legs_lower_bound",
        "resolved_pools": len(resolved),
        "total_lookups": total,
        "known_lookups": known,
        "coverage_ratio": round(known / total, 4) if total else 0.0,
        "by_recipient_kind": by_kind,
    }


def replay_coverage(
    cache: Dict[str, Any], orders: List[Dict[str, Any]], now_utc: Optional[datetime] = None,
) -> Dict[str, Any]:
    total = 0
    known = 0
    skipped_unpriced_pair = 0
    for order in orders:
        tok_base = _tok_base_from_pair(order.get("pair_token0", ""), order.get("pair_token1", ""))
        if tok_base is None:
            skipped_unpriced_pair += 1
            continue
        kind_cheap, recipient_cheap, rule_cheap = _venue_leg(
            order.get("venue_cheap", "v2"), order.get("pool_cheap", ""),
        )
        kind_exp, recipient_exp, rule_exp = _venue_leg(
            order.get("venue_expensive", "v2"), order.get("pool_expensive", ""),
        )
        total += 1
        hit_cheap = tax_cache_mod.get_cached_tax_result(
            cache, tok_base, kind_cheap, recipient_cheap, rule_cheap,
            ttl_seconds=tax_cache_mod.DEFAULT_TAX_RESULT_TTL_SECONDS, now_utc=now_utc,
        )
        hit_exp = tax_cache_mod.get_cached_tax_result(
            cache, tok_base, kind_exp, recipient_exp, rule_exp,
            ttl_seconds=tax_cache_mod.DEFAULT_TAX_RESULT_TTL_SECONDS, now_utc=now_utc,
        )
        deficit_cheap = hit_cheap.get("deficit_bps") if hit_cheap else None
        deficit_exp = hit_exp.get("deficit_bps") if hit_exp else None
        if deficit_cheap is not None and deficit_exp is not None:
            known += 1
    return {
        "mode": "replay_shadow_orders",
        "orders_considered": total,
        "orders_would_be_known": known,
        "orders_skipped_unpriced_pair": skipped_unpriced_pair,
        "coverage_ratio": round(known / total, 4) if total else 0.0,
    }


def _read_jsonl(path: Path) -> List[Dict[str, Any]]:
    records: List[Dict[str, Any]] = []
    if not path.exists():
        return records
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            records.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return records


def run_preflight(
    tax_cache_file: Path,
    registry_file: Optional[Path] = None,
    shadow_orders_jsonl: Optional[Path] = None,
    now_utc: Optional[datetime] = None,
) -> Tuple[Dict[str, Any], int]:
    """Returns (report, exit_code). Never raises for a missing/corrupt cache
    or registry -- callers get a report with an explicit `error` key and
    exit_code 2 instead (same "never crash the operator's preflight check"
    contract tools.rh_tax_probe_cache.load_cache already guarantees)."""
    cache_info = tax_cache_mod.inspect_cache(tax_cache_file, now_utc=now_utc)
    cache = tax_cache_mod.load_cache(tax_cache_file)

    report: Dict[str, Any] = {
        "schema_version": "r20-preflight-tax-cache/1.0",
        "tax_cache": cache_info,
    }

    if cache_info["missing_or_empty"]:
        report["error"] = "TAX_CACHE_MISSING_OR_EMPTY"
        return report, 2

    if registry_file is not None:
        registry = load_json(registry_file)
        report["registry_coverage"] = registry_coverage(cache, registry, now_utc=now_utc)

    if shadow_orders_jsonl is not None:
        orders = _read_jsonl(shadow_orders_jsonl)
        report["replay_coverage"] = replay_coverage(cache, orders, now_utc=now_utc)
        report["replay_orders_read"] = len(orders)

    return report, 0


def main() -> None:
    p = argparse.ArgumentParser(
        description="R20: read-only pre-flight coverage check for the persistent transfer-tax "
                     "probe cache, before starting a live tools/shadow/runner.py session.",
    )
    p.add_argument("--tax-cache-file", type=Path, default=None,
                    help="Defaults to tools.rh_tax_probe_cache.DEFAULT_CACHE_FILE (itself resolving "
                         "the ATS_TAX_PROBE_CACHE_FILE env var if set), the SAME default runner.py's "
                         "--tax-cache-file uses.")
    p.add_argument("--registry-file", type=Path, default=None,
                    help="data/pool_registry.json -- enables the registry-based (both-legs, lower-"
                         "bound) coverage check.")
    p.add_argument("--shadow-orders-jsonl", type=Path, default=None,
                    help="A previous run's shadow_orders.jsonl -- enables the replay-based (exact, "
                         "actually-detected-pairs-only) coverage check.")
    p.add_argument("--now-utc", type=str, default=None,
                    help="ISO-8601 UTC timestamp to use as \"now\" for TTL/age math, instead of the "
                         "real wall clock -- for reproducible output (e.g. in tests or a fixed-point "
                         "audit). Example: 2026-09-28T12:00:00+00:00.")
    args = p.parse_args()

    now_utc: Optional[datetime] = None
    if args.now_utc is not None:
        now_utc = datetime.fromisoformat(args.now_utc)
        if now_utc.tzinfo is None:
            now_utc = now_utc.replace(tzinfo=timezone.utc)

    tax_cache_file = args.tax_cache_file if args.tax_cache_file is not None else tax_cache_mod.DEFAULT_CACHE_FILE

    report, exit_code = run_preflight(
        tax_cache_file=tax_cache_file,
        registry_file=args.registry_file,
        shadow_orders_jsonl=args.shadow_orders_jsonl,
        now_utc=now_utc,
    )
    print(json.dumps(report, indent=2, sort_keys=True, default=str))
    if exit_code != 0:
        print(
            f"[!] ERROR: TAX_CACHE_MISSING_OR_EMPTY -- {report['tax_cache']['resolved_path']} is "
            "missing or has zero tax_results entries.",
            file=sys.stderr,
        )
    sys.exit(exit_code)


if __name__ == "__main__":
    main()
