#!/usr/bin/env python3
"""
tools/shadow/sizing.py -- R16-SHADOW0: turns one QuoteResult (the on-chain
quoter's own best-size pick, see tools/shadow/quote.py) into a USD net-profit
figure, net of gas and any measured transfer tax, and enforces the Morpho
flashloan borrowable-cap constraint (Morpho is zero-fee, so the only cost of
capital modeled is gas -- there is no borrow-fee term).

Nothing here searches for an optimal size (tools/shadow/quote.py's on-chain
quoter already did that over the caller's offered grid) -- this module only
converts units and subtracts costs, using the SAME gas-cost formula
tools.radar_full_scanner.execute_precision_quotes uses:

    gas_cost_usd = (median_gas_used * base_fee_wei / 1e18) * eth_price_usd

(see tools/radar_full_scanner.py, gas_cost_usdg = ... line, restated here
because that expression lives inline inside execute_precision_quotes rather
than as an importable function).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, Optional

from tools.shadow.quote import DEFAULT_MEDIAN_GAS_USED, QuoteResult

# Morpho flashloan borrowable caps, as configurable defaults (NOT hardcoded
# ground truth -- caps drift with pool utilization; the R16-SHADOW0 task
# background cites these as the auditor-verified snapshot as of 2026-09-26).
# Callers (runner.py / replay.py CLI flags) may override either value.
DEFAULT_MORPHO_CAP_USDG_WEI = 48_000_000 * 10**6  # ~48M USDG, 6 decimals
DEFAULT_MORPHO_CAP_USDC_WEI = 48_000_000 * 10**6  # same order of magnitude as USDG; no separate figure was verified
DEFAULT_MORPHO_CAP_WETH_WEI = 19 * 10**18  # ~19 WETH, 18 decimals


def default_flashloan_caps_wei() -> Dict[str, int]:
    return {
        "USDG": DEFAULT_MORPHO_CAP_USDG_WEI,
        "USDC": DEFAULT_MORPHO_CAP_USDC_WEI,
        "WETH": DEFAULT_MORPHO_CAP_WETH_WEI,
    }


@dataclass
class NetProfitResult:
    ok: bool
    reason: str
    gross_profit_usd: float = 0.0
    gas_cost_usd: float = 0.0
    tax_cost_usd: float = 0.0
    net_profit_usd: float = 0.0
    size_quote_units: int = 0
    size_asset: str = ""
    flashloan_cap_wei: int = 0
    within_flashloan_cap: bool = True
    # R18-C4 (M1): L1 data-fee (Arbitrum-Orbit-style calldata posting cost) is
    # NOT modeled anywhere in this pipeline -- there is no in-repo measured
    # constant for it, and inventing one would be exactly the kind of
    # fabricated-number bug this task closes. Always False/0.0 today;
    # surfaced explicitly (rather than silently omitted) so a consumer of
    # this net-profit figure knows it is understated by an un-modeled,
    # non-zero amount, not that L1 fees are zero on this chain.
    l1_fee_modeled: bool = False
    l1_fee_usd: float = 0.0


def quote_units_to_usd(units: int, decimals: int, tok_quote: str, eth_price_usd: Optional[float]) -> Optional[float]:
    """Public (R18-C4): converts a raw on-chain quote-asset amount to USD --
    used both by compute_net_profit_usd (gross profit) and by
    tools.shadow.pipeline's cache-only transfer-tax cost estimate (tax
    deficit bps applied against the trade's own USD notional)."""
    value = units / (10**decimals)
    if tok_quote_is_usd_stable(tok_quote):
        return value
    if eth_price_usd:
        return value * eth_price_usd
    return None


# Back-compat alias -- pre-R18-C4 internal name, kept so nothing importing it
# under the old (leading-underscore) spelling breaks.
_quote_units_to_usd = quote_units_to_usd


def tok_quote_is_usd_stable(tok_quote: str) -> bool:
    from tools.radar_full_scanner import USDC_ADDR, USDG_ADDR

    return tok_quote in (USDG_ADDR, USDC_ADDR)


def compute_net_profit_usd(
    quote: QuoteResult,
    eth_price_usd: Optional[float],
    base_fee_wei: int,
    flashloan_cap_wei_by_asset: Dict[str, int],
    tax_cost_usd: float = 0.0,
    median_gas_used: int = DEFAULT_MEDIAN_GAS_USED,
) -> NetProfitResult:
    """
    Consumes gas_estimate/gross_profit already denominated in tok_quote's
    on-chain units (as decoded by tools.shadow.quote.quote_signal), converts
    both to USD, subtracts gas (median_gas_used * base_fee_wei) and any
    measured transfer tax, and reports whether the winning size respects the
    caller's flashloan cap for that asset (it always should, by construction
    of tools.shadow.quote.quote_signal's pre-filtered amount grid -- this is
    a second, independent check rather than trusting that invariant blindly).
    """
    if not quote.ok:
        return NetProfitResult(ok=False, reason=f"QUOTE_NOT_OK: {quote.reason}")

    asset_label = {
        "USDG": "USDG",
        "USDC": "USDC",
        "WETH": "WETH",
    }.get(_asset_label_for_tok(quote.tok_quote), None)
    if asset_label is None:
        return NetProfitResult(ok=False, reason=f"UNKNOWN_QUOTE_ASSET: {quote.tok_quote}")

    cap_wei = flashloan_cap_wei_by_asset.get(asset_label, 0)
    within_cap = quote.size_quote_units <= cap_wei if cap_wei else True

    gross_usd = _quote_units_to_usd(quote.gross_profit_quote_units, quote.tok_quote_decimals, quote.tok_quote, eth_price_usd)
    if gross_usd is None:
        return NetProfitResult(ok=False, reason="MISSING_ETH_PRICE: cannot convert gross profit to USD")

    if not eth_price_usd or eth_price_usd <= 0:
        return NetProfitResult(ok=False, reason="MISSING_ETH_PRICE: cannot price gas cost in USD")
    gas_cost_usd = (median_gas_used * base_fee_wei / 1e18) * eth_price_usd

    net_usd = gross_usd - gas_cost_usd - tax_cost_usd

    return NetProfitResult(
        ok=True,
        reason="OK",
        gross_profit_usd=gross_usd,
        gas_cost_usd=gas_cost_usd,
        tax_cost_usd=tax_cost_usd,
        net_profit_usd=net_usd,
        size_quote_units=quote.size_quote_units,
        size_asset=asset_label,
        flashloan_cap_wei=cap_wei,
        within_flashloan_cap=within_cap,
    )


def _asset_label_for_tok(tok_quote: str) -> str:
    from tools.radar_full_scanner import USDC_ADDR, USDG_ADDR, WETH_ADDR

    if tok_quote == USDG_ADDR:
        return "USDG"
    if tok_quote == USDC_ADDR:
        return "USDC"
    if tok_quote == WETH_ADDR:
        return "WETH"
    return ""
