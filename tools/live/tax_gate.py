#!/usr/bin/env python3
"""
tools/live/tax_gate.py -- R20-LIVE (A2 follow-up): transfer-tax gate for the plan's tokenBase.

tokenQuote is restricted to a tiny whitelist (WETH, USDG by default); tokenBase is NOT whitelisted, but a
base token may only be traded live when the persistent transfer-tax probe cache
(tools/rh_tax_probe_cache.py, file format rh_tax_probe_cache.json) says, for EVERY pool leg the token would
move through, that its measured transfer tax is exactly zero:

    no usable entry (cache missing/empty, entry absent, rule_version mismatch, status != OK, no numeric
    deficit)                                                   -> PLAN_TAX_UNKNOWN
    entry older than the TTL (the cache's own rule: age > ttl, default 24h, or a probe time in the future)
                                                               -> PLAN_TAX_STALE
    fresh entry with a non-zero deficit_bps                    -> PLAN_TAX_NONZERO

Precedence when the two legs disagree: NONZERO (a measured loss) > UNKNOWN > STALE.

This module only READS a cache dict the caller already loaded (tools.rh_tax_probe_cache.load_cache) and
borrows the shadow package's read-only recipient-kind resolver so the lookup key is byte-identical to the one
the shadow pipeline's own cache lookups use. live -> shadow imports are allowed; nothing under tools/shadow
imports this file. No RPC, no network, no keys.
"""
from __future__ import annotations

import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Optional, Sequence, Tuple

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import tools.rh_tax_probe_cache as tax_cache_mod  # noqa: E402
from tools.shadow.quote import _recipient_kind_and_addr_for_leg  # noqa: E402  (read-only resolver)

PLAN_TAX_UNKNOWN = "PLAN_TAX_UNKNOWN"
PLAN_TAX_NONZERO = "PLAN_TAX_NONZERO"
PLAN_TAX_STALE = "PLAN_TAX_STALE"

DEFAULT_TTL_SECONDS = tax_cache_mod.DEFAULT_TAX_RESULT_TTL_SECONDS


@dataclass(frozen=True)
class TaxVerdict:
    ok: bool
    code: str = ""
    detail: str = ""


def _leg_verdict(
    cache: Mapping[str, Any], token: str, kind: str, recipient: str, rule_version: int,
    now: datetime, ttl_seconds: float, tolerance_bps: float,
) -> TaxVerdict:
    key = tax_cache_mod.tax_result_key(token, kind, recipient)
    rec = (cache.get("tax_results") or {}).get(key)
    if not rec:
        return TaxVerdict(False, PLAN_TAX_UNKNOWN, f"no tax-cache entry for {key}")
    if rec.get("rule_version") != rule_version:
        return TaxVerdict(False, PLAN_TAX_UNKNOWN, f"tax-cache entry {key} has rule_version {rec.get('rule_version')} != {rule_version}")
    raw_ts = rec.get("probed_at_utc")
    try:
        probed_at = datetime.fromisoformat(raw_ts) if raw_ts else None
    except (TypeError, ValueError):
        probed_at = None
    if probed_at is None:
        return TaxVerdict(False, PLAN_TAX_UNKNOWN, f"tax-cache entry {key} has no parseable probed_at_utc")
    if probed_at.tzinfo is None:
        probed_at = probed_at.replace(tzinfo=timezone.utc)
    age = (now - probed_at).total_seconds()
    if age < 0 or age > ttl_seconds:
        return TaxVerdict(False, PLAN_TAX_STALE, f"tax-cache entry {key} is {age:.0f}s old (ttl {ttl_seconds:.0f}s)")
    deficit = rec.get("deficit_bps")
    if rec.get("status") != "OK" or not isinstance(deficit, (int, float)) or isinstance(deficit, bool):
        return TaxVerdict(False, PLAN_TAX_UNKNOWN, f"tax-cache entry {key} status={rec.get('status')!r} deficit_bps={deficit!r}")
    if abs(float(deficit)) > tolerance_bps:
        return TaxVerdict(False, PLAN_TAX_NONZERO, f"tax-cache entry {key} measured transfer tax {deficit} bps")
    return TaxVerdict(True)


def check_base_token_tax(
    cache: Optional[Mapping[str, Any]],
    token_base: str,
    legs: Sequence[Tuple[str, str]],
    *,
    now_utc: datetime,
    ttl_seconds: float = DEFAULT_TTL_SECONDS,
    tolerance_bps: float = 0.0,
) -> TaxVerdict:
    """`legs` = [(kind, pool_address)] with kind in {"v2","v3","v4"} (pool address ignored for v4: the recipient
    is the singleton PoolManager). Every leg must pass."""
    if cache is None:
        return TaxVerdict(False, PLAN_TAX_UNKNOWN, "tax cache not provided")
    verdicts = []
    for kind, pool in legs:
        meta = {"is_v4": kind == "v4", "is_v3": kind == "v3"}
        rkind, recipient, rule = _recipient_kind_and_addr_for_leg(meta, pool)
        verdicts.append(_leg_verdict(cache, token_base, rkind, recipient, rule, now_utc, ttl_seconds, tolerance_bps))
    for code in (PLAN_TAX_NONZERO, PLAN_TAX_UNKNOWN, PLAN_TAX_STALE):
        for v in verdicts:
            if not v.ok and v.code == code:
                return v
    return TaxVerdict(True)


def zero_tax_tokens(
    cache: Optional[Mapping[str, Any]], *, now_utc: datetime, ttl_seconds: float = DEFAULT_TTL_SECONDS, tolerance_bps: float = 0.0,
) -> set:
    """Lowercase token addresses the cache currently vouches for: at least one entry that is FRESH (age within the
    ttl, never in the future), status OK with a numeric deficit within the tolerance, and NO fresh entry for that token
    that measured a tax. (This seeds the signer's tokenBase whitelist; the per-order gate above stays the real filter.)"""
    good: set = set()
    bad: set = set()
    for key, rec in ((cache or {}).get("tax_results") or {}).items():
        if not isinstance(rec, Mapping) or not isinstance(key, str):
            continue
        token = key.split("|", 1)[0].lower()
        raw_ts = rec.get("probed_at_utc")
        try:
            probed_at = datetime.fromisoformat(raw_ts) if raw_ts else None
        except (TypeError, ValueError):
            probed_at = None
        if probed_at is None:
            continue
        if probed_at.tzinfo is None:
            probed_at = probed_at.replace(tzinfo=timezone.utc)
        age = (now_utc - probed_at).total_seconds()
        if age < 0 or age > ttl_seconds:
            continue
        deficit = rec.get("deficit_bps")
        if rec.get("status") != "OK" or not isinstance(deficit, (int, float)) or isinstance(deficit, bool):
            continue
        (good if abs(float(deficit)) <= tolerance_bps else bad).add(token)
    return good - bad
