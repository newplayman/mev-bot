#!/usr/bin/env python3
"""
tools/shadow/amm_math/v2_math.py -- R16-LOCALQUOTE: V2 exact-math resolver.

Reuses tools.v2_quote_adapter.compute_v2_amount_out (the exact
UniswapV2Library.getAmountOut integer formula, already verified/used by
R14-V2ADAPT) and tools.v2_quote_adapter.load_v2_fee_table (the per-factory
fee table at config/v2_fee_table.toml) DIRECTLY -- this module does not
reimplement the getAmountOut formula, per the repo-wide "reuse, do not
duplicate" convention tools/shadow/quote.py and tools/shadow/detect.py both
already follow.

resolve_v2_fee adds ONE fallback the fee table alone does not have: when a
pool's factory is not present in config/v2_fee_table.toml (not every V2 fork
factory in data/pool_registry.json has been individually fee-audited yet),
falls back to that specific pool's own `fee` field in pool_registry.json
(expressed in bps there, per R16-LOCALQUOTE's task background: "部分分叉费
率不是 30bps，从注册表/链上读") -- NEVER to a hardcoded 30bps default. If
neither source has a fee for this pool, returns ok=False rather than
guessing, and the caller must skip local V2 quoting for that pool (falls
back to eth_call, exactly like a hooks!=0 V4 pool or a tax-detected token).
"""
from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Optional

ROOT = Path(__file__).resolve().parent.parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.v2_quote_adapter import compute_v2_amount_out, load_v2_fee_table  # noqa: E402


@dataclass
class V2FeeResolution:
    ok: bool
    reason: str
    fee_numerator: int = 0
    fee_denominator: int = 1_000_000
    source: str = ""
    # R18-C4 (M1): True only when this fee came from config/v2_fee_table.toml's
    # own verified=true entry (i.e. checked against the factory's real
    # router.getAmountsOut, per that file's header comment) -- False for
    # every table entry with verified=false AND for the pool_registry.json
    # fallback below (an inferred/registry figure, never independently
    # checked). Callers (tools/shadow/pipeline.py) surface this as
    # ShadowOrder.fee_status so a UNVERIFIED V2 fee is never silently
    # conflated with a checked one.
    verified: bool = False


def resolve_v2_fee(
    pool_meta: Dict[str, Any],
    fee_table: Optional[Dict[str, Dict[str, Any]]] = None,
    fee_table_path: Optional[Path] = None,
) -> V2FeeResolution:
    """
    fee_table: pre-loaded tools.v2_quote_adapter.load_v2_fee_table() result
    (callers that resolve many pools should load it once and pass it in
    rather than re-reading the TOML file per pool). If omitted, loaded from
    fee_table_path (or the module default) on every call.
    """
    if fee_table is None:
        fee_table = load_v2_fee_table(fee_table_path)

    factory = str(pool_meta.get("factory", "")).strip().lower()
    if factory and factory in fee_table:
        entry = fee_table[factory]
        return V2FeeResolution(
            ok=True, reason="OK",
            fee_numerator=entry["fee_numerator"], fee_denominator=entry["fee_denominator"],
            source=f"v2_fee_table.toml:{factory}(verified={entry['verified']})",
            verified=bool(entry["verified"]),
        )

    registry_fee_bps = pool_meta.get("fee")
    if registry_fee_bps is not None:
        try:
            fee_bps_int = int(registry_fee_bps)
        except (TypeError, ValueError):
            fee_bps_int = None
        if fee_bps_int is not None and 0 <= fee_bps_int < 10_000:
            # pool_registry.json's V2 `fee` field is in bps of a 1e4
            # denominator (matching data/pool_registry.json's own convention
            # for V2 rows) -- NOT the 1e6-pips convention V3/V4 use.
            return V2FeeResolution(
                ok=True, reason="OK",
                fee_numerator=fee_bps_int, fee_denominator=10_000,
                source=f"pool_registry.json.fee={fee_bps_int}bps (factory {factory or 'UNKNOWN'} not in v2_fee_table.toml)",
                verified=False,
            )

    return V2FeeResolution(
        ok=False,
        reason=f"UNSUPPORTED_V2_FEE_UNKNOWN: factory={factory or 'UNKNOWN'} not in v2_fee_table.toml "
               f"and pool_registry.json has no usable fee field",
    )


def get_v2_amount_out(amount_in: int, reserve_in: int, reserve_out: int, fee: V2FeeResolution) -> int:
    if not fee.ok:
        raise ValueError(fee.reason)
    return compute_v2_amount_out(amount_in, reserve_in, reserve_out, fee.fee_numerator, fee.fee_denominator)
