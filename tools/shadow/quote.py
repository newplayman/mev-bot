#!/usr/bin/env python3
"""
tools/shadow/quote.py -- R16-SHADOW0: real eth_call quoting + transfer-tax
probing for a single detected mispricing signal.

Every encode/decode/bytecode/probe/cache primitive used here is IMPORTED from
tools.radar_full_scanner and tools.rh_tax_probe_cache -- this module builds
ONE eth_call and interprets its result using those primitives; it does not
reimplement ABI encoding, quoter bytecode compilation, transfer-tax probing,
or the persistent cross-round cache (R15-TAXCACHE, PR #44), per the R16-
SHADOW0 task's explicit "reuse, do not duplicate" instruction.

quote_signal() pins its eth_call to the block the mispricing was observed in
(block_hash) and offers the quoter the radar's own AMOUNT_GRID_USDG tiers,
pre-filtered to whatever fits under the caller-supplied Morpho flashloan cap
for the quote asset -- decode_roundtrip_result's first field is the SIZE THE
QUOTER ITSELF PICKED AS BEST among the offered amounts (see
tools.radar_full_scanner.decode_roundtrip_result's docstring: it returns one
winning (sizeUsdg, direction, leg1Out, leg2Out, grossProfitUsdg) tuple, not
one row per offered amount), so this module does not re-implement a sizing
search of its own -- tools/shadow/sizing.py only turns that single winning
result into a USD net-profit figure (gas, tax, flashloan-cap already
accounted for by construction of the grid offered).

R19-LQ: quote_signal() also accepts an optional `fixed_amount_in`, which
replaces the whole AMOUNT_GRID_USDG offer with a single, caller-chosen size
-- used by pipeline.py's "local+verify" audit to eth_call at EXACTLY the
size tools.shadow.local_quote already picked for that signal, rather than
whatever grid tier happens to be the quoter's own best-of-grid pick (an
unrelated, near-always-different number -- see local_quote.py's module
docstring for the mismatch this was producing before this fix).
"""
from __future__ import annotations

import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.radar_full_scanner import (  # noqa: E402
    AMOUNT_GRID_USDG,
    QUOTER_SOL_FILE,
    STATE_OVERRIDE_ADDR,
    USDC_ADDR,
    USDG_ADDR,
    V2_TAX_PROBE_AMOUNT_DEFAULT,
    WETH_ADDR,
    decode_roundtrip_result,
    encode_quote_roundtrip_universal,
    encode_v4_pool_key_bytes,
    get_cached_exec_sim_runtime_bytecode,
    get_quoter_bytecode,
    probe_transfer_tax_cached,
    probe_v2_token_transfer_to_pool,
    probe_v3_token_transfer_to_pool,
    _v4_probe_fn_adapter,
)
from tools.radar_full_scanner import V2_TAX_PROBE_RULE_VERSION, TAXV34_PROBE_RULE_VERSION  # noqa: E402
import tools.rh_tax_probe_cache as tax_cache_mod  # noqa: E402
from tools.shadow.detect import MispriceSignal  # noqa: E402
from tools.shadow.safety import guard_rpc_method  # noqa: E402

DEFAULT_MEDIAN_GAS_USED = 474834  # same Lane-E empirical default radar_full_scanner.py uses


@dataclass
class QuoteResult:
    ok: bool
    reason: str
    size_quote_units: int = 0
    direction: int = 0
    leg1_out: int = 0
    leg2_out: int = 0
    gross_profit_quote_units: int = 0
    model_cheap: int = 1
    model_expensive: int = 1
    quote_calldata: str = ""
    tok_quote: str = ""
    tok_base: str = ""
    tok_quote_decimals: int = 18
    fee_pips_leg1: Optional[int] = None
    fee_pips_leg2: Optional[int] = None


def _key_bytes_for_pool(meta: Dict[str, Any], fee_bps_if_v2: int) -> bytes:
    if meta.get("is_v4"):
        return encode_v4_pool_key_bytes(meta)
    if meta.get("is_v3"):
        return b""
    return int(fee_bps_if_v2).to_bytes(32, "big")


def build_eth_call_block_ref(block_hash: str, block_number: Optional[int], block_ref_mode: str) -> Dict[str, str]:
    """
    R17-SHADOW-403-FIX: picks the eth_call block-reference SHAPE.

    "hash" (default, unchanged pre-R17 behavior): {"blockHash": block_hash} --
    pins to the EXACT fork/state the signal was observed on, at the cost of
    requiring archive-node support from the RPC provider (see below). This
    remains the default so tools/shadow/replay.py -- which quotes via
    tools.alchemy_audit_client.AlchemyAuditClient, a paid/archive-capable
    provider, and wants byte-exact historical-fork determinism for its
    audit/backtest role -- is completely unaffected unless it opts in.

    "number" (opt-in, live runner default as of R17): {"blockNumber": hex(n)}.
    ROOT CAUSE this exists for (R17_SHADOW_403_RCA, 2026-09-26): a live
    Chainstack-free-plan smoke run (20260926T055748Z_r17smoke) found
    quote_fail_reasons={"ETH_CALL_FAILED:HTTP_403": 585} out of 591 failed
    quotes (99%), and an earlier 2h run at 92% failure -- reproduced directly
    against the Chainstack free endpoint from the Ohio VPS: an eth_call whose
    block parameter is ANY {"blockHash": ...} object -- independent of state
    override presence/size/JSON-RPC batching, all ruled out by direct probe
    -- is unconditionally rejected with HTTP 403 / JSON-RPC code -32002
    ("Archive, Debug and Trace requests are not available on your current
    plan"), because Chainstack cannot cheaply confirm a hash refers to a
    recent block without an archive index. The SAME pool/method queried by
    {"blockNumber": hex(n)} for n within roughly the last ~100-150 blocks of
    the current head (empirically confirmed: head and head-50 -> 200 OK,
    head-150 and head-500 -> the identical 403/-32002) succeeds, matching
    this provider's documented eth_getLogs "~100-140 recent blocks" free-plan
    window. Since quote_signal() is invoked moments after the triggering log
    arrives (RH chain block time ~0.1s/block; the pipeline's own median
    detect->quote latency was 102ms in the 2026-09-25 run), signal.block_number
    is essentially always within that recent window in live mode -- switching
    the live runner to "number" trades an unenforceable exact-fork pin (the
    provider tier cannot honor it anyway) for one that actually works.
    """
    if block_ref_mode == "number" and block_number is not None:
        return {"blockNumber": hex(block_number)}
    return {"blockHash": block_hash}


def quote_signal(
    client: Any,
    signal: MispriceSignal,
    pool_meta_cheap: Dict[str, Any],
    pool_meta_expensive: Dict[str, Any],
    fee_bps_cheap: int,
    fee_bps_expensive: int,
    eth_price_usd: Optional[float],
    block_hash: str,
    flashloan_cap_wei_by_asset: Dict[str, int],
    block_number: Optional[int] = None,
    block_ref_mode: str = "hash",
    fixed_amount_in: Optional[int] = None,
) -> QuoteResult:
    """
    fixed_amount_in (R19-LQ, local+verify): when given, quote at EXACTLY
    this one size instead of offering the radar's AMOUNT_GRID_USDG tiers for
    the on-chain quoter to pick a winner from -- this is what
    pipeline.py's local+verify audit needs: comparing the eth_call result at
    the SAME size local quoting already chose (via
    local_quote.search_optimal_size), not whatever grid tier the quoter's
    own best-of-grid selection happens to land on (which, for an arbitrary
    local-chosen size, is essentially never the same number -- see that
    docstring's module-level background on why the original local+verify
    comparison was near-guaranteed to mismatch). The flashloan cap is
    intentionally NOT re-applied here: local_quote_signal already searched
    under the same cap (flashloan_cap_wei_by_asset), so re-filtering the
    single size it chose would only ever turn a legitimate audit into a
    silent no-op.
    """
    pair = signal.pair
    if USDG_ADDR in pair:
        tok_quote = USDG_ADDR
        tok_base = pair[0] if pair[1] == USDG_ADDR else pair[1]
        asset_label, decimals = "USDG", 6
    elif USDC_ADDR in pair:
        tok_quote = USDC_ADDR
        tok_base = pair[0] if pair[1] == USDC_ADDR else pair[1]
        asset_label, decimals = "USDC", 6
    elif WETH_ADDR in pair:
        tok_quote = WETH_ADDR
        tok_base = pair[0] if pair[1] == WETH_ADDR else pair[1]
        asset_label, decimals = "WETH", 18
    else:
        return QuoteResult(ok=False, reason="UNPRICED_TOKEN_PAIR: pair has no USDG/USDC/WETH leg to price in")

    if fixed_amount_in is not None:
        if fixed_amount_in <= 0:
            return QuoteResult(ok=False, reason="FIXED_AMOUNT_IN_NOT_POSITIVE")
        amounts_in = [fixed_amount_in]
    else:
        if decimals == 6:
            candidate_units = [s * 10**6 for s in AMOUNT_GRID_USDG]
        else:
            if not eth_price_usd or eth_price_usd <= 0:
                return QuoteResult(
                    ok=False,
                    reason="MISSING_ETH_PRICE: cannot convert the USD amount grid to WETH wei without eth_price_usd",
                )
            candidate_units = [int((s / eth_price_usd) * 10**18) for s in AMOUNT_GRID_USDG]

        cap = flashloan_cap_wei_by_asset.get(asset_label)
        amounts_in = [a for a in candidate_units if cap is None or a <= cap]
        if not amounts_in:
            return QuoteResult(
                ok=False,
                reason=f"FLASHLOAN_CAP_TOO_LOW: no AMOUNT_GRID_USDG tier fits under cap={cap} for asset={asset_label}",
            )

    key_bytes_cheap = _key_bytes_for_pool(pool_meta_cheap, fee_bps_cheap)
    key_bytes_expensive = _key_bytes_for_pool(pool_meta_expensive, fee_bps_expensive)

    calldata = encode_quote_roundtrip_universal(
        pool_a=signal.pool_cheap,
        key_bytes_a=key_bytes_cheap,
        pool_b=signal.pool_expensive,
        key_bytes_b=key_bytes_expensive,
        tok_quote=tok_quote,
        tok_base=tok_base,
        amounts_in=amounts_in,
    )

    guard_rpc_method("eth_call")
    bin_hex = get_quoter_bytecode(QUOTER_SOL_FILE)
    state_override = {STATE_OVERRIDE_ADDR: {"code": bin_hex}}
    block_ref = build_eth_call_block_ref(block_hash, block_number, block_ref_mode)
    res = client.call_raw(
        "eth_call",
        [{"to": STATE_OVERRIDE_ADDR, "data": calldata}, block_ref, state_override],
    )
    if not res.get("ok"):
        return QuoteResult(
            ok=False, reason=f"ETH_CALL_FAILED: {res.get('error')}",
            quote_calldata=calldata, tok_quote=tok_quote, tok_base=tok_base, tok_quote_decimals=decimals,
        )

    dec = decode_roundtrip_result(res.get("result", ""))
    if not dec or dec[0] == 0:
        return QuoteResult(
            ok=False, reason="QUOTER_REVERT_OR_ZERO_SIZE",
            quote_calldata=calldata, tok_quote=tok_quote, tok_base=tok_base, tok_quote_decimals=decimals,
        )

    size_units, direction, leg1_out, leg2_out, gross_profit_raw = dec
    return QuoteResult(
        ok=True,
        reason="OK",
        size_quote_units=size_units,
        direction=direction,
        leg1_out=leg1_out,
        leg2_out=leg2_out,
        gross_profit_quote_units=gross_profit_raw,
        model_cheap=dec.model_a,
        model_expensive=dec.model_b,
        quote_calldata=calldata,
        tok_quote=tok_quote,
        tok_base=tok_base,
        tok_quote_decimals=decimals,
    )


@dataclass
class CachedTaxStatus:
    """R18-C4 (M1): result of a ZERO-RPC, cache-ONLY lookup of the persistent
    transfer-tax probe cache (tools.rh_tax_probe_cache, R15-TAXCACHE) for one
    signal's non-quote leg (tok_base), for BOTH pools it would actually
    transfer through. Never probes live -- see lookup_cached_tax_status."""
    status: str  # "KNOWN" | "UNKNOWN"
    deficit_bps_cheap: Optional[float] = None
    deficit_bps_expensive: Optional[float] = None
    recipient_kind_cheap: str = ""
    recipient_kind_expensive: str = ""

    @property
    def total_deficit_bps(self) -> float:
        return (self.deficit_bps_cheap or 0.0) + (self.deficit_bps_expensive or 0.0)


def _recipient_kind_and_addr_for_leg(pool_meta: Dict[str, Any], pool_addr: str) -> "tuple[str, str, int]":
    """Returns (recipient_kind, recipient_addr, rule_version) using the SAME
    recipient_kind string literals tools.radar_full_scanner.execute_precision_quotes
    actually writes into the persistent cache ("V2_PAIR"/"V3_POOL"/
    "V4_POOLMANAGER") -- NOT tools.shadow.quote.probe_transfer_tax_for_leg's
    own lowercase kind strings above, which key a probe this module never
    calls from the hot path and which would otherwise silently miss every
    real cache entry rh_radar_hourly.py's production runs actually wrote."""
    if pool_meta.get("is_v4"):
        from tools.shadow.pool_watchlist import V4_POOL_MANAGER_ADDRESS
        return "V4_POOLMANAGER", V4_POOL_MANAGER_ADDRESS, TAXV34_PROBE_RULE_VERSION
    if pool_meta.get("is_v3"):
        return "V3_POOL", pool_addr, TAXV34_PROBE_RULE_VERSION
    return "V2_PAIR", pool_addr, V2_TAX_PROBE_RULE_VERSION


def lookup_cached_tax_status(
    persistent_cache: Optional[Dict[str, Any]],
    tok_base: str,
    pool_meta_cheap: Dict[str, Any],
    pool_meta_expensive: Dict[str, Any],
    pool_addr_cheap: str,
    pool_addr_expensive: str,
) -> CachedTaxStatus:
    """
    R18-C4 (M1 fix): the hot detect->quote->size path must NEVER issue a
    fresh on-chain transfer-tax probe (that is exactly the eth_call cost the
    R15-TAXCACHE persistent cache exists to amortize away, and doing it here
    would put an unbudgeted eth_call on every single signal). This function
    performs ONLY a local dict lookup against an already-loaded
    tools.rh_tax_probe_cache cache (see tools/shadow/runner.py: loaded once
    at process start, never re-probed inline) for tok_base (the arb's non-
    stable leg -- the token that actually moves through both pools) against
    EACH pool leg's own recipient (a V2 pair's own address, a V3 pool's own
    address, or the singleton V4 PoolManager). A miss on EITHER leg makes
    the whole signal's tax_status UNKNOWN -- callers must still write the
    order (see ShadowOrder.tax_status), just exclude it from net-positive
    stats (dispatch C4 rule), rather than silently treating a miss as
    "0% tax" (which is exactly the systematic-optimism bug this closes).
    """
    if persistent_cache is None:
        return CachedTaxStatus(status="UNKNOWN")

    kind_cheap, recipient_cheap, rule_cheap = _recipient_kind_and_addr_for_leg(pool_meta_cheap, pool_addr_cheap)
    kind_exp, recipient_exp, rule_exp = _recipient_kind_and_addr_for_leg(pool_meta_expensive, pool_addr_expensive)

    cached_cheap = tax_cache_mod.get_cached_tax_result(persistent_cache, tok_base, kind_cheap, recipient_cheap, rule_cheap)
    cached_exp = tax_cache_mod.get_cached_tax_result(persistent_cache, tok_base, kind_exp, recipient_exp, rule_exp)

    deficit_cheap = cached_cheap.get("deficit_bps") if cached_cheap else None
    deficit_exp = cached_exp.get("deficit_bps") if cached_exp else None
    if deficit_cheap is None or deficit_exp is None:
        # Either leg missing (never probed, expired, rule_version bumped, or
        # cached as a non-OK status with no numeric deficit e.g.
        # SLOT_PROBE_FAILED) -- the whole signal's tax cost is unknown, not
        # zero.
        return CachedTaxStatus(
            status="UNKNOWN", deficit_bps_cheap=deficit_cheap, deficit_bps_expensive=deficit_exp,
            recipient_kind_cheap=kind_cheap, recipient_kind_expensive=kind_exp,
        )
    return CachedTaxStatus(
        status="KNOWN", deficit_bps_cheap=float(deficit_cheap), deficit_bps_expensive=float(deficit_exp),
        recipient_kind_cheap=kind_cheap, recipient_kind_expensive=kind_exp,
    )


@dataclass
class TaxProbeOutcome:
    token_addr: str
    recipient_kind: str  # "v2_pool" | "v3_pool" | "v4_poolmanager"
    result: Dict[str, Any]


def probe_transfer_tax_for_leg(
    client: Any,
    token_addr: str,
    recipient_kind: str,
    recipient_addr: str,
    persistent_cache: Optional[Dict[str, Any]],
    local_slot_cache: Dict[str, Any],
    local_result_cache: Dict[Any, Any],
    cache_stats: Dict[str, Any],
    probed_at_block: Optional[int] = None,
    probe_amount: int = V2_TAX_PROBE_AMOUNT_DEFAULT,
) -> TaxProbeOutcome:
    """
    Thin reuse wrapper around tools.radar_full_scanner.probe_transfer_tax_cached
    (which itself dispatches to probe_v2_token_transfer_to_pool /
    probe_v3_token_transfer_to_pool / the V4 adapter, and reads/writes the
    SAME persistent cross-round cache file R15-TAXCACHE (#44) introduced, via
    tools.rh_tax_probe_cache). `persistent_cache` should be
    tools.rh_tax_probe_cache.load_cache()'s return value; the caller is
    responsible for save_cache_atomic()-ing it back (this function never
    writes the cache file itself -- see tools/shadow/runner.py and
    tools/shadow/replay.py for the load/save-once-per-run pattern, matching
    how tools/rh_radar_hourly.py already does it).
    """
    guard_rpc_method("eth_call")
    exec_sim_bytecode = get_cached_exec_sim_runtime_bytecode()

    if recipient_kind == "v2_pool":
        probe_fn, rule_version = probe_v2_token_transfer_to_pool, V2_TAX_PROBE_RULE_VERSION
    elif recipient_kind == "v3_pool":
        probe_fn, rule_version = probe_v3_token_transfer_to_pool, TAXV34_PROBE_RULE_VERSION
    elif recipient_kind == "v4_poolmanager":
        probe_fn, rule_version = _v4_probe_fn_adapter, TAXV34_PROBE_RULE_VERSION
    else:
        raise ValueError(f"unknown recipient_kind {recipient_kind!r}")

    result = probe_transfer_tax_cached(
        probe_fn=probe_fn,
        recipient_kind=recipient_kind,
        client=client,
        exec_sim_bytecode=exec_sim_bytecode,
        token_addr=token_addr,
        recipient_addr=recipient_addr,
        local_slot_cache=local_slot_cache,
        local_result_cache=local_result_cache,
        persistent_cache=persistent_cache,
        rule_version=rule_version,
        probe_amount=probe_amount,
        tax_result_ttl_seconds=tax_cache_mod.DEFAULT_TAX_RESULT_TTL_SECONDS,
        cache_stats=cache_stats,
        probed_at_block=probed_at_block,
    )
    return TaxProbeOutcome(token_addr=token_addr, recipient_kind=recipient_kind, result=result)
