#!/usr/bin/env python3
"""
tools/radar_full_scanner.py: Full-Market Opportunity Radar & Precision Quoter (R13-H3)
Strictly adheres to R13-H3 and COMMON_RULES_CN.md:
- Expands opportunity radar across all resolvable pools on Robinhood Chain.
- Scans raw capture segments for block-end price series across all pools.
- Detects cross-pool spread candidates (gap_bps > hurdle_bps = fee_a + fee_b).
- Detects triangular loop candidates (product of exchange ratios > 1.0).
- Computes and records gap_bps, hurdle_bps, excess_bps, peak_excess_bps, duration_blocks.
- Neyman-style stratified sampling by peak_excess_bps:
  * Tail stratum: top 500 episodes quoted exhaustively (extrapolation factor = 1.0)
  * Body strata: remaining episodes partitioned into 10 bins, 30 samples each (seed 42)
- Precision quoting via UniversalOpportunityQuoter (contracts/UniversalOpportunityQuoter.sol):
  * Supports Uniswap V3, PancakeSwap V3, Ramses V3, Uniswap V2, and Uniswap V4.
  * Quotes on blockHash (EIP-1898) with state override.
  * Handles V4 pools with verified PoolKeys; unsupported V4 flagged as V4_QUOTE_UNSUPPORTED.
- 6-tier amount grid: [25, 100, 300, 1000, 3000, 10000] USDG equivalent.
- Gas accounting matching Lane E (median_gas_used * baseFeePerGas * eth_price).
- Neyman stratified daily upper bound extrapolation across all strata.
- Dynamic variable-driven conclusion assembly (NO hardcoded text).
- Emits reports/audit8/RADAR_FULL_COVERAGE.json.
"""

from __future__ import annotations

import argparse
import glob
import hashlib
import json
import math
import os
import random
import subprocess
import sys
import time
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import tomllib
from Crypto.Hash import keccak

from tools.alchemy_audit_client import AlchemyAuditClient
from tools.solc_resolver import resolve_solc
from tools.segment_io import iter_segment_files, open_segment_text
from tools.v2_quote_adapter import V2QuoteAdapter, SELECTOR_GET_RESERVES
# R14-TAXPROBE: reuses the SAME state-override probe mechanism already reviewed and
# shipped for R14-EXECV (tools/exec_verify_candidates.py imports these same three names
# from this same module) rather than reinventing it. TARGET_OVERRIDE_ADDR here is
# aliased to TAX_PROBE_OVERRIDE_ADDR: it happens to be the same literal scratch address
# as this file's own STATE_OVERRIDE_ADDR, but that is not a collision -- eth_call state
# overrides are per-call and never persisted, and the two are never used within the same
# eth_call (the roundtrip quoter override and the tax-probe override are always separate
# calls).
from tools.r13h4_exec_sim import (
    TARGET_OVERRIDE_ADDR as TAX_PROBE_OVERRIDE_ADDR,
    get_exec_sim_runtime_bytecode,
    probe_storage_slot,
    test_transfer_tax,
)
# R15-TAXV34: the V4 PoolManager singleton address is already defined and reviewed at
# tools/flash_simulation.py:45 (used there for V4 native-ETH settlement reconstruction).
# Reused here as-is rather than duplicating the literal, so the two can never diverge.
# tools/flash_simulation.py does not import anything from this module, so this import
# creates no cycle.
from tools.flash_simulation import V4_POOL_MANAGER_ADDRESS
# R15-TAXCACHE: persistent, cross-round cache for the same probe mechanism -- see
# tools/rh_tax_probe_cache.py's module docstring for the full problem statement
# (execute_precision_quotes()'s own in-memory caches are recreated empty on every
# call, and tools/rh_radar_hourly.py calls it once PER CANDIDATE, so they saved
# nothing across an hourly run's candidates, let alone across hourly runs).
from tools import rh_tax_probe_cache as tax_probe_cache_mod
# R14-LIQSCAN: tools/pool_liquidity_proxy.py itself imports FROM this module
# (normalize_token_addr, parse_pool_price_from_log, decode_v4_swap_log, WETH_ADDR,
# USDG_ADDR, USDC_ADDR, POOL_WETH_USDG) -- an eager, module-level import of it HERE
# would be a circular import at load time. compute_liquidity_state_for_scan() and
# filter_low_liquidity_episodes() below instead import it lazily, inside the function
# body, which resolves fine once both modules have finished their own top-level
# initialization (pool_liquidity_proxy.py's existing eager import of THIS module is
# left untouched -- it was already reviewed/shipped for R14-LIQRANK).

# R14-V2 depth gate: default minimum USD depth (from block reserves) a V2 pool must
# clear before we spend an eth_call quoting it. Named parameter, not a hardcoded
# conclusion — execute_precision_quotes() accepts an override.
V2_MIN_DEPTH_USD_DEFAULT = 1000.0

# R14-V2DEPTH: bumped whenever the depth-gate RULE (not just the threshold value)
# changes semantics, e.g. this fix (one-side-priced pools no longer auto-excluded).
# Folded into the sampling/resume fingerprint's quote_params so a partial checkpoint
# written under an older depth rule can never be silently resumed under a new one
# (old partials lack this field entirely, which the fingerprint comparison already
# treats as a mismatch).
V2_DEPTH_RULE_VERSION = 2

# R14-EXCAP: default upper bound on peak_excess_bps an episode may carry before it is
# excluded from the sampling population entirely (before stratified sampling, not after
# — see filter_implausible_excess_episodes()). Provenance for this default: a live V4
# full-coverage rerun (~/r14_artifacts/radar_v4full/RADAR_FULL_COVERAGE_V4FULL_T3000.json,
# read-only) showed net_positive_count collapsing from 422/4000 (T3000 baseline) to
# 8/4000 because the tail stratum (top 3000 by peak_excess_bps) became saturated with
# newly-resolved V4 garbage-pool mispricings (2,995/3,000 involve a V4 leg, p10=145,044
# bps, p50=218,748 bps, median quoted net profit -25 USDG), crowding real opportunities
# into the thinly-sampled body layers (100-of-64,690 per decile). Cross-checked against
# real T3000 data: cap=30000 and cap=50000 both retain 100% of T3000's genuinely
# net-positive episodes (their max peak_excess_bps = 26,664.17) while excluding 100% of
# the V4FULL tail garbage; cap=5000 only retains 63.9% of real positives. This module
# does not assert which cap value is "correct" for any given run — it is a parameter
# with this documented empirical origin, not a hardcoded verdict.
MAX_EXCESS_BPS_DEFAULT = 50000.0

# R14-TAXPROBE: the existing UNSUPPORTED_V2_TRANSFER_TAX check
# (tools/v2_quote_adapter.py V2QuoteAdapter.has_transfer_tax, ~line 151-176) is a PURE
# registry-metadata lookup -- it returns True only if resolved_pools already carries an
# is_fee_on_transfer/has_tax/transfer_tax/tax_bps flag for the pool or token, which
# nothing in this codebase ever populates from a real on-chain measurement. It has zero
# ability to catch a token nobody has manually flagged. Execution-level verification
# (~/r14_artifacts/v2exec/V2_EXEC_VERIFY.json, read-only) found exactly this: 36/60
# executed candidates reverted "UniswapV2: K", 100% of them with the tax-bearing base
# token (NET 0xca9c78dd... 5%, 0x20024e48...7777 3%) being pushed INTO the real V2 pool
# as the second leg's input -- a real transfer tax the static registry never recorded.
# The probe below replaces "trust the registry" with "measure the real contract", using
# the exact same ExecSimArb.probeTransfer state-override mechanism already reviewed and
# shipped for R14-EXECV (tools.r13h4_exec_sim, imported above) rather than a new one.
#
# Representative probe amount: a percentage-based fee-on-transfer's received/sent ratio
# is scale-invariant, so this does not need the token's real decimals() queried first
# (an extra eth_call) -- any consistent nonzero probe amount detects the same tax ratio.
V2_TAX_PROBE_AMOUNT_DEFAULT = 10**18

# Tolerance in basis points: a received/sent shortfall of MORE than this many bps is
# treated as a real transfer tax. Default 1 bps allows for integer-rounding noise in the
# probed token's own arithmetic without requiring an exact 100.00% pass-through.
V2_TRANSFER_TAX_TOLERANCE_BPS_DEFAULT = 1.0

# Bumped whenever the PROBE MECHANISM itself changes semantics (not just the amount/
# tolerance parameters, which are already separately fingerprinted) -- mirrors
# V2_DEPTH_RULE_VERSION's precedent so a partial checkpoint written under an older probe
# implementation can never be silently resumed under a new one.
V2_TAX_PROBE_RULE_VERSION = 1

# R15-TAXV34: same rule-version precedent as V2_TAX_PROBE_RULE_VERSION, but for the new
# V3 (pay-into-the-real-pool-address) and V4 (pay-into-the-PoolManager-singleton)
# transfer-tax probes added below. A single shared version (rather than separate
# V3_/V4_ constants) is enough because both extensions ship in the same change and share
# the exact same probe mechanism/amount/tolerance as V2 -- bump this if either probe's
# mechanism changes semantics.
TAXV34_PROBE_RULE_VERSION = 1

# R14-LIQSCAN: default minimum USD-notional trading-volume proxy (see
# tools/pool_liquidity_proxy.py) an episode's WEAKER pool leg (
# min(pool_a_usd_volume, pool_b_usd_volume)) must clear before the episode enters the
# sampling population at all -- applied BEFORE stratified sampling, alongside
# max_excess_bps (see filter_low_liquidity_episodes()), not as a post-hoc filter on
# already-sampled/quoted results. Companion to R14-EXCAP's max_excess_bps cap: that cap
# bounds the WORST mispricing quoted but does nothing about the composition of what
# remains, and a resident-radar cold-start run already showed peak_excess_bps-only
# ranking crowded out by starved/near-dead V4 pools (167 quoted candidates,
# net_positive_count=0; a separate V4CAP tail re-run showed 1,976 already-quoted tail
# episodes at net_positive_count=0, 1,975/1,976 a uniswap_v4-uniswap_v4 pair).
#
# Provenance for this default (R14-LIQRANK's threshold trade-off table, computed by
# actually decoding raw_capture Swap-event amounts for the pools referenced by three
# real comparison sets -- T3000's 422 net_profit_usdg>0 sampled episodes, the V4CAP
# tail's 1,976 already-quoted garbage episodes, and a reproduced top-167 cold-start
# candidate set): at threshold=1000 USD, T3000 net-positive-profit retained =
# 99.8446% (421/422 episodes, 1,060.724...-equivalent share of the 1,062.804385 USDG
# total), and V4CAP-tail-garbage excluded = 99.7976% (1,972/1,976). The reviewer
# selected 1000 over the stricter 2,800.61 (which sits right against a real-data
# cliff -- a 7-episode T3000 cluster sharing one pool's exact observed volume,
# 2,800.6131 -- for the resident hourly-radar deployment) as this module's own default,
# trading a small amount of additional garbage-tail retention for headroom away from
# that cliff. This is a parameter choice made from the evidence available when it was
# set, not an immutable constant; --min-pool-usd-volume overrides it per run, and this
# rationale should be revisited if a materially different sample is computed later.
MIN_POOL_USD_VOLUME_DEFAULT = 1000.0

DEFAULT_RAW_DIR = ROOT / "data" / "raw_capture"
REGISTRY_FILE = ROOT / "data" / "pool_registry.json"
INTEGRITY_FILE = ROOT / "reports" / "audit8" / "CAPTURE_INTEGRITY.json"
INCUMBENT_FILE = ROOT / "reports" / "audit8" / "INCUMBENT_REALIZED.json"
OUTPUT_REPORT = ROOT / "reports" / "audit8" / "RADAR_FULL_COVERAGE.json"
QUOTER_SOL_FILE = ROOT / "contracts" / "UniversalOpportunityQuoter.sol"

STATE_OVERRIDE_ADDR = "0x0000000000000000000000000000000000004663".lower()
AMOUNT_GRID_USDG = [25, 100, 300, 1000, 3000, 10000]

WETH_ADDR = "0x0bd7d308f8e1639fab988df18a8011f41eacad73".lower()
USDG_ADDR = "0x5fc5360d0400a0fd4f2af552add042d716f1d168".lower()
USDC_ADDR = "0x2c03d64e101735a703bc7d7f7fa083ee91e5d326".lower()
POOL_WETH_USDG = "0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca".lower()

ETH_ZERO_ADDR = "0x0000000000000000000000000000000000000000".lower()

KNOWN_SYMBOLS = {
    ETH_ZERO_ADDR: "ETH",
    WETH_ADDR: "WETH",
    USDG_ADDR: "USDG",
    USDC_ADDR: "USDC",
    "0xd0601ce157db5bdc3162bbac2a2c8af5320d9eec".lower(): "NVDA",
    "0x0b2c639c533813f4aa9d7837caf62653d097ff85".lower(): "USDC_ALT",
}


def normalize_token_addr(addr: str) -> str:
    norm = addr.lower()
    return WETH_ADDR if norm == ETH_ZERO_ADDR else norm


def estimate_v2_leg_usd_depth(token_addr: str, raw_reserve: int, eth_price: float) -> Optional[float]:
    """
    R14-V2 depth-gate USD pricing rule for a single V2 pool reserve side:
    - USDG / USDC: 1 USD per unit, 6 decimals.
    - WETH: same-block WETH/USDG main-pool price (`eth_price`, computed by the caller
      from the existing POOL_WETH_USDG slot0 eth_call — never a second/independent
      price source), 18 decimals.
    - Any other token: returns None (DEPTH_UNPRICED). This function never guesses a
      price for a token it has no conversion rule for.
    """
    norm = normalize_token_addr(token_addr)
    if norm in (USDG_ADDR, USDC_ADDR):
        return raw_reserve / 10**6
    if norm == WETH_ADDR:
        return (raw_reserve / 10**18) * eth_price
    return None


_EXEC_SIM_RUNTIME_BYTECODE: Optional[str] = None


def get_cached_exec_sim_runtime_bytecode() -> str:
    """
    tools.r13h4_exec_sim.get_exec_sim_runtime_bytecode() recompiles ExecSimArb.sol via a
    fresh solc subprocess on every call (it has no cache of its own) — this wrapper
    memoizes it at module scope for a single process run, mirroring get_quoter_bytecode's
    own _RUNTIME_BYTECODE caching pattern in this same file.
    """
    global _EXEC_SIM_RUNTIME_BYTECODE
    if _EXEC_SIM_RUNTIME_BYTECODE is None:
        _EXEC_SIM_RUNTIME_BYTECODE = get_exec_sim_runtime_bytecode()
    return _EXEC_SIM_RUNTIME_BYTECODE


def probe_v2_token_transfer_to_pool(
    client: Any,
    exec_sim_bytecode: str,
    token_addr: str,
    recipient_addr: str,
    slot_cache: Dict[str, Tuple[Optional[int], str]],
    probe_amount: int = V2_TAX_PROBE_AMOUNT_DEFAULT,
) -> Dict[str, Any]:
    """
    R14-TAXPROBE: real on-chain transfer-tax probe for a single (token, recipient) pair,
    via tools.r13h4_exec_sim.probe_storage_slot + test_transfer_tax (the same
    ExecSimArb.probeTransfer state-override mechanism already reviewed/shipped for
    R14-EXECV — see this module's import block). `recipient_addr` should be the REAL V2
    pool address the token would actually be transferred into (not an arbitrary
    address): a token's tax logic can be recipient-specific (e.g. only taxing transfers
    into a recognized pair address), so testing against the wrong recipient would be as
    invalid a measurement as never testing at all.

    `slot_cache` (keyed by token address only — the storage slot is a property of the
    TOKEN contract, independent of recipient) should be threaded through by the caller
    so repeated tokens across candidates don't repeat the up-to-~25-eth_call slot search.
    The caller is separately responsible for caching the returned probe result itself,
    keyed by (token, recipient) — this function makes no caching decision for that pair.

    Returns {"status": "OK", "sent": int, "received": int, "deficit_bps": float} on a
    valid measurement, or {"status": "SLOT_PROBE_FAILED" | "TAX_PROBE_FAILED", "sent":
    None|int, "received": None|int, "deficit_bps": None} when the measurement itself
    could not be trusted. In particular, `sent == 0` (the exec-sim never actually held
    or moved the probed amount, so nothing was measured) is deliberately classified
    TAX_PROBE_FAILED, NOT "0% tax" — test_transfer_tax's own is_fee_on_transfer/
    tax_percentage fields default to a false-negative (0%, not fee-on-transfer) when
    sent==0, which this wrapper does not trust or forward.
    """
    token_norm = token_addr.lower()
    recipient_norm = recipient_addr.lower()

    if token_norm not in slot_cache:
        slot_num, slot_key, _notes = probe_storage_slot(client, token_norm, TAX_PROBE_OVERRIDE_ADDR, max_slots=20)
        slot_cache[token_norm] = (slot_num, slot_key)
    slot_num, slot_key = slot_cache[token_norm]

    if slot_num is None or not slot_key:
        return {"status": "SLOT_PROBE_FAILED", "sent": None, "received": None, "deficit_bps": None}

    raw_result = test_transfer_tax(client, exec_sim_bytecode, token_norm, slot_key, recipient_norm, probe_amount)
    if "error" in raw_result:
        return {"status": "TAX_PROBE_FAILED", "sent": None, "received": None, "deficit_bps": None}

    sent = int(raw_result["sent"])
    received = int(raw_result["received"])
    if sent == 0:
        # Invalid measurement: the probe never actually moved a nonzero amount, so no
        # tax ratio can be computed from it. Must not be interpreted as "0% tax".
        return {"status": "TAX_PROBE_FAILED", "sent": sent, "received": received, "deficit_bps": None}

    deficit_bps = (sent - received) / sent * 10000.0
    return {"status": "OK", "sent": sent, "received": received, "deficit_bps": deficit_bps}


def probe_v3_token_transfer_to_pool(
    client: Any,
    exec_sim_bytecode: str,
    token_addr: str,
    recipient_addr: str,
    slot_cache: Dict[str, Tuple[Optional[int], str]],
    probe_amount: int = V2_TAX_PROBE_AMOUNT_DEFAULT,
) -> Dict[str, Any]:
    """
    R15-TAXV34: real on-chain transfer-tax probe for a V3 leg, via the same
    ExecSimArb.probeTransfer mechanism as probe_v2_token_transfer_to_pool (see that
    function's docstring for the full mechanism description -- this is a sibling, not a
    refactor, kept deliberately separate/duplicated rather than shared to avoid touching
    the already-reviewed V2 code path). A Uniswap-V3-style pool has no separate
    router/vault: in the swap callback the payer transfers the input token directly to
    the real V3 pool CONTRACT address, so `recipient_addr` here must be that real pool
    address (p_a/p_b from the candidate) -- exactly like V2's recipient, just for a V3
    pool instead of a V2 pool. `slot_cache` is intentionally the SAME cache the caller
    uses for V2 (and V4) probes: the storage slot is a property of the token contract,
    independent of which venue/recipient is being tested, so sharing it saves a repeated
    ~25-eth_call probe_storage_slot() search the second time a given token is seen under
    a different leg type. Returns the same {"status", "sent", "received", "deficit_bps"}
    contract as probe_v2_token_transfer_to_pool, including the same sent==0 ->
    TAX_PROBE_FAILED (never "0% tax") rule.
    """
    token_norm = token_addr.lower()
    recipient_norm = recipient_addr.lower()

    if token_norm not in slot_cache:
        slot_num, slot_key, _notes = probe_storage_slot(client, token_norm, TAX_PROBE_OVERRIDE_ADDR, max_slots=20)
        slot_cache[token_norm] = (slot_num, slot_key)
    slot_num, slot_key = slot_cache[token_norm]

    if slot_num is None or not slot_key:
        return {"status": "SLOT_PROBE_FAILED", "sent": None, "received": None, "deficit_bps": None}

    raw_result = test_transfer_tax(client, exec_sim_bytecode, token_norm, slot_key, recipient_norm, probe_amount)
    if "error" in raw_result:
        return {"status": "TAX_PROBE_FAILED", "sent": None, "received": None, "deficit_bps": None}

    sent = int(raw_result["sent"])
    received = int(raw_result["received"])
    if sent == 0:
        return {"status": "TAX_PROBE_FAILED", "sent": sent, "received": received, "deficit_bps": None}

    deficit_bps = (sent - received) / sent * 10000.0
    return {"status": "OK", "sent": sent, "received": received, "deficit_bps": deficit_bps}


def probe_v4_token_transfer_to_poolmanager(
    client: Any,
    exec_sim_bytecode: str,
    token_addr: str,
    slot_cache: Dict[str, Tuple[Optional[int], str]],
    probe_amount: int = V2_TAX_PROBE_AMOUNT_DEFAULT,
) -> Dict[str, Any]:
    """
    R15-TAXV34: real on-chain transfer-tax probe for a V4 leg. Unlike V2/V3, a Uniswap V4
    "pool" has no contract address of its own -- all V4 pools are accounted inside the
    single PoolManager singleton (V4_POOL_MANAGER_ADDRESS, imported from
    tools.flash_simulation, already reviewed/shipped there for V4 native-ETH settlement
    reconstruction), and an ERC-20 input token is settled by transferring it TO that one
    PoolManager address regardless of which specific V4 pool is being swapped against.
    This function therefore takes no recipient_addr parameter -- the recipient is always
    V4_POOL_MANAGER_ADDRESS. `slot_cache` is shared with the V2/V3 probes for the same
    reason documented on probe_v3_token_transfer_to_pool. Same return contract and
    sent==0 -> TAX_PROBE_FAILED rule as the V2/V3 probes.
    """
    token_norm = token_addr.lower()
    recipient_norm = V4_POOL_MANAGER_ADDRESS

    if token_norm not in slot_cache:
        slot_num, slot_key, _notes = probe_storage_slot(client, token_norm, TAX_PROBE_OVERRIDE_ADDR, max_slots=20)
        slot_cache[token_norm] = (slot_num, slot_key)
    slot_num, slot_key = slot_cache[token_norm]

    if slot_num is None or not slot_key:
        return {"status": "SLOT_PROBE_FAILED", "sent": None, "received": None, "deficit_bps": None}

    raw_result = test_transfer_tax(client, exec_sim_bytecode, token_norm, slot_key, recipient_norm, probe_amount)
    if "error" in raw_result:
        return {"status": "TAX_PROBE_FAILED", "sent": None, "received": None, "deficit_bps": None}

    sent = int(raw_result["sent"])
    received = int(raw_result["received"])
    if sent == 0:
        return {"status": "TAX_PROBE_FAILED", "sent": sent, "received": received, "deficit_bps": None}

    deficit_bps = (sent - received) / sent * 10000.0
    return {"status": "OK", "sent": sent, "received": received, "deficit_bps": deficit_bps}



def probe_transfer_tax_cached(
    probe_fn: Any,
    recipient_kind: str,
    client: Any,
    exec_sim_bytecode: str,
    token_addr: str,
    recipient_addr: str,
    local_slot_cache: Dict[str, Tuple[Optional[int], str]],
    local_result_cache: Dict[Tuple[str, str], Dict[str, Any]],
    persistent_cache: Optional[Dict[str, Any]],
    rule_version: int,
    probe_amount: int,
    tax_result_ttl_seconds: float,
    cache_stats: Dict[str, Any],
    probed_at_block: Optional[int] = None,
) -> Dict[str, Any]:
    """
    R15-TAXCACHE: wraps probe_v2_token_transfer_to_pool/probe_v3_token_transfer_to_pool/
    probe_v4_token_transfer_to_poolmanager (passed as `probe_fn`, called as
    probe_fn(client, exec_sim_bytecode, token_addr, recipient_addr, slot_cache=...,
    probe_amount=...) for V2/V3, or probe_fn(client, exec_sim_bytecode, token_addr,
    slot_cache=..., probe_amount=...) for V4 -- callers pass a functools.partial or
    lambda that already fixes the recipient_addr-less V4 signature) with two layers of
    caching, in this priority order:

    1. `local_result_cache` (the existing WITHIN-THIS-CALL in-memory cache, keyed
       (token, recipient) exactly as before R15-TAXCACHE): unchanged behavior, a hit
       here is not counted in cache_stats since it predates this feature and reflects no
       cross-round/cross-candidate saving.
    2. `persistent_cache` (tools/rh_tax_probe_cache.py's on-disk structure, possibly
       shared across every candidate in this run AND across hourly runs -- see that
       module's docstring): a fresh (TTL + rule_version matching) tax-result hit skips
       BOTH the storage-slot search and the transfer probe entirely. A slot-only hit
       (no fresh tax-result entry for this exact (token, recipient_kind, recipient), but
       a persistent slot IS known for this token) seeds `local_slot_cache` before calling
       probe_fn, so probe_fn's own `if token_norm not in slot_cache` check skips the
       ~25-eth_call probe_storage_slot() search but a real test_transfer_tax() call is
       still made (this token/recipient combination has never been measured, or its
       cached entry expired/changed rule_version).

    If a probe that used a PERSISTENT (not freshly-probed-this-call) slot comes back
    TAX_PROBE_FAILED (sent==0/malformed -- see probe_v2_token_transfer_to_pool's
    docstring), the cached slot is presumed stale (a genuine storage-layout change, or an
    earlier bad probe that should never have been cached) and probe_transfer_tax_cached
    invalidates it from BOTH local_slot_cache and persistent_cache, then retries once
    with a forced fresh probe_storage_slot() search. This retry happens at most once per
    call (never an unbounded loop): if the fresh probe also fails, that TAX_PROBE_FAILED
    result is returned as-is (and, per put_tax_result()'s own rule, is not persisted --
    next round retries fresh).

    A successful (status == "OK") result is written back to persistent_cache: the slot
    (if this call newly probed one, or to refresh probed_at_block/probed_at_utc even for
    a slot that was already a persistent hit) and the tax result (token, recipient_kind,
    recipient) -> result under the current rule_version.

    cache_stats (mutated in place) accumulates, for the whole execute_precision_quotes()
    call:
    - "tax_result_cache_hits" / "tax_result_cache_misses"
    - "slot_cache_hits" / "slot_cache_misses" (a "miss" here means probe_fn had to run
      probe_storage_slot() for real -- either no persistent slot existed, or the
      persistent slot was just invalidated by the sent==0 retry path)
    - "slot_cache_invalidations" (count of the sent==0-on-cached-slot retry path)
    - "observed_slot_probe_cu_deltas": a list of REAL client.lane_cu_consumed deltas
      measured around each actual fresh probe_storage_slot()-triggering probe_fn call
      this run (used both to update persistent_cache's meta ring buffer and to compute
      this run's own cu_saved_estimate_cu -- see execute_precision_quotes()'s stats
      assembly for how these are turned into a number, never a hardcoded constant).

    persistent_cache may be None (feature disabled / no cache file configured): in that
    case this function behaves exactly as the pre-R15-TAXCACHE inline code did --
    local_result_cache only, no persistent read/write, no stats accumulated beyond what
    local_result_cache already implies (cache_stats' persistent-* counters simply never
    increment).
    """
    cache_key = (token_addr.lower(), recipient_addr.lower())
    if cache_key in local_result_cache:
        return local_result_cache[cache_key]

    if persistent_cache is None:
        result = probe_fn(client, exec_sim_bytecode, token_addr, recipient_addr, slot_cache=local_slot_cache, probe_amount=probe_amount)
        local_result_cache[cache_key] = result
        return result

    cached_result = tax_probe_cache_mod.get_cached_tax_result(
        persistent_cache, token_addr, recipient_kind, recipient_addr, rule_version, tax_result_ttl_seconds,
    )
    if cached_result is not None:
        cache_stats["tax_result_cache_hits"] += 1
        local_result_cache[cache_key] = cached_result
        return cached_result
    cache_stats["tax_result_cache_misses"] += 1

    token_norm = token_addr.lower()
    used_persistent_slot = False
    if token_norm not in local_slot_cache:
        persistent_slot = tax_probe_cache_mod.get_cached_slot(persistent_cache, token_addr)
        if persistent_slot is not None:
            local_slot_cache[token_norm] = persistent_slot
            used_persistent_slot = True
            cache_stats["slot_cache_hits"] += 1

    cu_before = getattr(client, "lane_cu_consumed", None)
    slot_freshly_probed = token_norm not in local_slot_cache
    result = probe_fn(client, exec_sim_bytecode, token_addr, recipient_addr, slot_cache=local_slot_cache, probe_amount=probe_amount)
    if slot_freshly_probed:
        cache_stats["slot_cache_misses"] += 1
        cu_after = getattr(client, "lane_cu_consumed", None)
        if cu_before is not None and cu_after is not None and cu_after >= cu_before:
            cache_stats["observed_slot_probe_cu_deltas"].append(float(cu_after - cu_before))

    if result.get("status") == "TAX_PROBE_FAILED" and used_persistent_slot:
        # The cached slot just failed a real measurement -- do not keep trusting it.
        tax_probe_cache_mod.invalidate_slot(persistent_cache, token_addr)
        local_slot_cache.pop(token_norm, None)
        cache_stats["slot_cache_invalidations"] += 1
        cu_before = getattr(client, "lane_cu_consumed", None)
        result = probe_fn(client, exec_sim_bytecode, token_addr, recipient_addr, slot_cache=local_slot_cache, probe_amount=probe_amount)
        cache_stats["slot_cache_misses"] += 1
        cu_after = getattr(client, "lane_cu_consumed", None)
        if cu_before is not None and cu_after is not None and cu_after >= cu_before:
            cache_stats["observed_slot_probe_cu_deltas"].append(float(cu_after - cu_before))

    if result.get("status") == "OK":
        slot_num, slot_key = local_slot_cache.get(token_norm, (None, None))
        if slot_num is not None and slot_key:
            tax_probe_cache_mod.put_slot(persistent_cache, token_addr, slot_num, slot_key, probed_at_block=probed_at_block)
        tax_probe_cache_mod.put_tax_result(persistent_cache, token_addr, recipient_kind, recipient_addr, rule_version, result)

    local_result_cache[cache_key] = result
    return result


def _v4_probe_fn_adapter(client, exec_sim_bytecode, token_addr, recipient_addr, slot_cache, probe_amount):
    """
    Adapts probe_v4_token_transfer_to_poolmanager's signature (no recipient_addr -- see
    its own docstring: the recipient is always V4_POOL_MANAGER_ADDRESS) to the
    (client, exec_sim_bytecode, token_addr, recipient_addr, slot_cache=..., probe_amount=...)
    shape probe_transfer_tax_cached() calls uniformly for V2/V3/V4. `recipient_addr` is
    accepted and ignored (the caller always passes V4_POOL_MANAGER_ADDRESS for it, which
    is exactly what probe_v4_token_transfer_to_poolmanager itself hardcodes internally,
    so nothing is lost by ignoring the parameter here).
    """
    return probe_v4_token_transfer_to_poolmanager(client, exec_sim_bytecode, token_addr, slot_cache=slot_cache, probe_amount=probe_amount)


def calc_selector(sig: str) -> str:
    """Calculates 4-byte EVM selector at runtime from signature string."""
    k = keccak.new(digest_bits=256)
    k.update(sig.encode("utf-8"))
    return "0x" + k.hexdigest()[:8]


_RUNTIME_BYTECODE: Optional[str] = None
_RUNTIME_BYTECODE_PATH: Optional[Path] = None


class PreflightError(FileNotFoundError, RuntimeError):
    """Raised when preflight validation detects missing required inputs."""

    def __init__(self, missing_items: List[str], degraded_items: Optional[List[str]] = None):
        self.missing_items = list(missing_items)
        self.degraded_items = list(degraded_items or [])
        msg = (
            f"Preflight check failed with {len(self.missing_items)} missing required input(s):\n"
            + "\n".join(f"  - {item}" for item in self.missing_items)
        )
        if self.degraded_items:
            msg += "\nDegraded optional inputs:\n" + "\n".join(f"  - {item}" for item in self.degraded_items)
        super().__init__(msg)


class ResumeMismatchError(RuntimeError):
    """Raised when --resume-partial's sampling/seed configuration cannot be verified
    to match the current run, or is verified to differ. Resuming is refused in either
    case, to avoid silently mixing quotes from two different sample sets."""


def _derive_sampling_meta_path(checkpoint_or_resume_path: Path) -> Path:
    """Derives the sidecar sampling-metadata path for a given partial-checkpoint path,
    handling both the '<output>.json.partial.jsonl' and '<output>.partial.jsonl' spellings."""
    s = str(checkpoint_or_resume_path)
    if s.endswith(".json.partial.jsonl"):
        return Path(s[: -len(".json.partial.jsonl")] + ".sampling_meta.json")
    if s.endswith(".partial.jsonl"):
        return Path(s[: -len(".partial.jsonl")] + ".sampling_meta.json")
    return Path(s + ".sampling_meta.json")


def compute_sampling_fingerprint(
    sampled_candidates: List[Dict[str, Any]],
    tail_count: int,
    body_strata_count: int,
    samples_per_stratum: int,
    random_seed: int,
    max_freshness_blocks: int,
    quote_params: Optional[Dict[str, Any]] = None,
    max_excess_bps: Optional[float] = None,
    min_pool_usd_volume: Optional[float] = None,
) -> Dict[str, Any]:
    """Builds a fingerprint of the sampling configuration and the exact resulting sample set,
    used to detect a seed/sampling mismatch on --resume-partial before any RPC is issued.

    `quote_params` (R14-V2) is a separate field group for parameters that do not change
    WHICH episodes get sampled (sampling is purely a function of peak_excess_bps
    stratification) but DO change how an already-sampled V2 leg gets quoted/classified
    (e.g. v2_min_depth_usd). It is folded into this same fingerprint and checked on
    resume for the same reason as the sampling fields: resuming with a different
    v2_min_depth_usd would silently mix two different quoting regimes into one
    checkpoint/report (a candidate excluded as UNSUPPORTED_V2_LOW_LIQUIDITY under the
    old threshold would not be reconsidered under a new one), which is exactly what the
    resume-consistency guard exists to prevent.

    `max_excess_bps` (R14-EXCAP) is a TOP-LEVEL fingerprint field, not a quote_params
    entry, because unlike v2_min_depth_usd it DOES change which episodes get sampled:
    filter_implausible_excess_episodes() removes episodes above this threshold from the
    population before stratified_sample_neyman ever sees it. A different max_excess_bps
    on resume would silently sample a different population (a candidate excluded above
    the old cap would be back in scope under a higher one, or vice versa) — folding it in
    here makes that mismatch fail the existing sample_episode_ids_sha256 check too, but
    it is recorded explicitly (not just implicitly via the digest) so a mismatch report
    names the actual differing parameter instead of only "the sample set differs".

    `min_pool_usd_volume` (R14-LIQSCAN) is likewise a TOP-LEVEL fingerprint field, for
    the exact same reason as max_excess_bps: filter_low_liquidity_episodes() removes
    episodes whose weaker-leg USD-volume proxy falls below this threshold from the
    population before stratified_sample_neyman ever sees it, so a different value on
    resume would silently sample a different population (a liquidity-state recomputed
    with more raw_capture history, or a different --min-pool-usd-volume, could move an
    episode across the threshold in either direction)."""
    ids = sorted(str(c.get("episode_id", "")) for c in sampled_candidates)
    digest = hashlib.sha256("|".join(ids).encode("utf-8")).hexdigest()
    return {
        "random_seed": random_seed,
        "tail_count": tail_count,
        "body_strata_count": body_strata_count,
        "samples_per_stratum": samples_per_stratum,
        "max_freshness_blocks": max_freshness_blocks,
        "max_excess_bps": max_excess_bps,
        "min_pool_usd_volume": min_pool_usd_volume,
        "total_sampled": len(sampled_candidates),
        "sample_episode_ids_sha256": digest,
        "quote_params": quote_params or {},
    }


def write_sampling_meta(checkpoint_path: Path, meta: Dict[str, Any]) -> None:
    """Atomically writes the sampling fingerprint sidecar next to the partial checkpoint."""
    meta_path = _derive_sampling_meta_path(checkpoint_path)
    meta_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = meta_path.with_name(f"{meta_path.name}.tmp.{os.getpid()}")
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(meta, f, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp_path, meta_path)


def validate_resume_consistency(resume_partial: Path, current_meta: Dict[str, Any]) -> None:
    """Refuses to resume unless the prior run's sampling/seed fingerprint is present and
    identical to the current run's. This prevents silently mixing quotes produced under
    two different sample sets (e.g. a different --seed, --tail, or --samples-per-stratum)."""
    meta_path = _derive_sampling_meta_path(resume_partial)
    if not meta_path.is_file():
        raise ResumeMismatchError(
            f"Cannot verify resume consistency: sampling metadata sidecar not found at {meta_path}. "
            f"Refusing to resume from {resume_partial} because the sampling/seed parameters of the "
            f"run that produced it cannot be confirmed identical to the current invocation."
        )
    with open(meta_path, "r", encoding="utf-8") as f:
        prior_meta = json.load(f)
    mismatches = []
    for key in (
        "random_seed",
        "tail_count",
        "body_strata_count",
        "samples_per_stratum",
        "max_freshness_blocks",
        "max_excess_bps",
        "min_pool_usd_volume",
        "total_sampled",
        "sample_episode_ids_sha256",
        "quote_params",
    ):
        if prior_meta.get(key) != current_meta.get(key):
            mismatches.append(f"{key}: prior={prior_meta.get(key)!r} current={current_meta.get(key)!r}")
    if mismatches:
        raise ResumeMismatchError(
            f"Refusing to resume from {resume_partial}: sampling/seed configuration differs from the "
            "run that produced it. Mismatched fields:\n" + "\n".join(f"  - {m}" for m in mismatches)
        )


def preflight_check(
    registry_file: Path = REGISTRY_FILE,
    integrity_file: Path = INTEGRITY_FILE,
    quoter_sol_file: Path = QUOTER_SOL_FILE,
    raw_dir: Path = DEFAULT_RAW_DIR,
    incumbent_file: Optional[Path] = None,
    resume_partial: Optional[Path] = None,
) -> Dict[str, Any]:
    """
    Validates all required inputs before any RPC calls are executed.
    Collects all missing items at once rather than stopping at the first error.
    """
    missing_required: List[str] = []
    degraded_inputs: List[str] = []

    if not Path(registry_file).is_file():
        missing_required.append(f"REGISTRY_FILE missing: {registry_file}")

    if not Path(integrity_file).is_file():
        missing_required.append(f"INTEGRITY_FILE missing: {integrity_file}")

    if not Path(quoter_sol_file).is_file():
        missing_required.append(f"QUOTER_SOL_FILE missing: {quoter_sol_file}")

    r_dir = Path(raw_dir)
    if not r_dir.exists() or not r_dir.is_dir():
        missing_required.append(f"raw_dir missing or not a directory: {raw_dir}")
    else:
        segments = []
        for r_sub in sorted(p for p in r_dir.iterdir() if p.is_dir()):
            segments.extend(iter_segment_files(r_sub))
        segments.extend(iter_segment_files(r_dir))
        if not segments:
            missing_required.append(f"raw_dir contains zero sealed segments (segment_*.jsonl): {raw_dir}")

    try:
        solc_bin = resolve_solc()
        subprocess.run([solc_bin, "--version"], capture_output=True, text=True, check=True)
    except Exception as e:
        missing_required.append(f"solc resolution or execution failed: {e}")

    if incumbent_file is not None:
        if not Path(incumbent_file).is_file():
            missing_required.append(f"INCUMBENT_FILE missing: {incumbent_file}")
    else:
        degraded_inputs.append("INCUMBENT_FILE not specified; baseline gas comparison degraded to default")

    if resume_partial is not None:
        if not Path(resume_partial).is_file():
            missing_required.append(f"RESUME_PARTIAL missing: {resume_partial}")

    if missing_required:
        raise PreflightError(missing_required, degraded_inputs)

    return {
        "status": "PASSED",
        "missing_required": missing_required,
        "degraded_inputs": degraded_inputs,
    }


def write_checkpoint_atomic(checkpoint_path: Path, results: List[Dict[str, Any]]) -> None:
    """
    Atomically writes completed quoted_results to <output>.partial.jsonl (one JSON object per line).
    Uses write-to-temp + fsync + os.replace to ensure crash safety.
    """
    checkpoint_path = Path(checkpoint_path)
    checkpoint_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = checkpoint_path.with_name(f"{checkpoint_path.name}.tmp.{os.getpid()}")
    with open(tmp_path, "w", encoding="utf-8") as f:
        for r in results:
            f.write(json.dumps(r) + "\n")
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp_path, checkpoint_path)

    str_path = str(checkpoint_path)
    if str_path.endswith(".json.partial.jsonl"):
        alias = Path(str_path[:-19] + ".partial.jsonl")
        try:
            if alias.exists():
                alias.unlink()
            os.link(checkpoint_path, alias)
        except Exception:
            pass
    elif str_path.endswith(".partial.jsonl") and not str_path.endswith(".json.partial.jsonl"):
        alias = Path(str_path[:-14] + ".json.partial.jsonl")
        try:
            if alias.exists():
                alias.unlink()
            os.link(checkpoint_path, alias)
        except Exception:
            pass


def load_resume_partial(resume_path: Path) -> Dict[str, Dict[str, Any]]:
    """Reads an existing partial checkpoint JSONL and returns mapping episode_id -> record."""
    resumed: Dict[str, Dict[str, Any]] = {}
    path = Path(resume_path)
    if not path.is_file():
        raise FileNotFoundError(f"Resume partial file not found: {path}")
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
                ep_id = rec.get("episode_id")
                if ep_id:
                    resumed[ep_id] = rec
            except Exception:
                continue
    return resumed


def get_token_label(addr: str) -> str:
    norm = addr.lower()
    if norm in KNOWN_SYMBOLS:
        return KNOWN_SYMBOLS[norm]
    return f"{norm[:6]}...{norm[-4:]}"


def _read_precompiled_bytecode(filename: str) -> Optional[str]:
    """R16-SHADOWBC: if RH_BYTECODE_DIR is set and contains `filename`, return its
    contents as a 0x-prefixed hex string instead of invoking solc. Lets an ARM64 host
    (no working solc for these contracts) reuse bytecode precompiled elsewhere for the
    exact same .sol source, without ever needing solc installed locally. Returns None
    if RH_BYTECODE_DIR is unset or the file is missing, so the existing live-solc path
    is unchanged for every caller that does not opt in."""
    bytecode_dir = os.environ.get("RH_BYTECODE_DIR")
    if not bytecode_dir:
        return None
    path = Path(bytecode_dir) / filename
    if not path.is_file():
        return None
    hex_str = path.read_text(encoding="utf-8").strip()
    if not hex_str:
        return None
    return hex_str if hex_str.startswith("0x") else "0x" + hex_str


def get_quoter_bytecode(sol_file: Path = QUOTER_SOL_FILE) -> str:
    global _RUNTIME_BYTECODE, _RUNTIME_BYTECODE_PATH
    if _RUNTIME_BYTECODE is not None and _RUNTIME_BYTECODE_PATH == Path(sol_file):
        return _RUNTIME_BYTECODE
    precompiled = _read_precompiled_bytecode("UniversalOpportunityQuoter.bin-runtime.hex")
    if precompiled is not None:
        _RUNTIME_BYTECODE = precompiled
        _RUNTIME_BYTECODE_PATH = Path(sol_file)
        return _RUNTIME_BYTECODE
    solc_bin = resolve_solc()
    out = subprocess.check_output(
        [solc_bin, "--optimize", "--bin-runtime", str(sol_file)]
    ).decode("utf-8")
    bin_hex = "0x" + out.split("UniversalOpportunityQuoter =======\nBinary of the runtime part:\n")[1].split("\n")[0].strip()
    _RUNTIME_BYTECODE = bin_hex
    _RUNTIME_BYTECODE_PATH = Path(sol_file)
    return _RUNTIME_BYTECODE


def decode_v4_swap_log(log: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """
    Decodes Uniswap V4 PoolManager Swap event per official ABI:
    Swap(bytes32 indexed id, address indexed sender, int128 amount0, int128 amount1, uint160 sqrtPriceX96, uint128 liquidity, int24 tick, uint24 fee)
    """
    topics = log.get("topics", [])
    if len(topics) < 3:
        return None
    t0 = topics[0].lower()
    if t0 != "0x40e9cecb9f5f1f1c5b9c97dec2917b7ee92e57ba5563708daca94dd84ad7112f":
        return None
    data_hex = log.get("data", "")
    if data_hex.startswith("0x"):
        data_hex = data_hex[2:]
    if len(data_hex) < 384:
        return None

    pool_id = topics[1].lower()
    sender = "0x" + topics[2][-40:].lower()
    amount0 = int.from_bytes(bytes.fromhex(data_hex[0:64]), "big", signed=True)
    amount1 = int.from_bytes(bytes.fromhex(data_hex[64:128]), "big", signed=True)
    sqrt_price_x96 = int(data_hex[128:192], 16)
    liquidity = int(data_hex[192:256], 16)
    tick = int.from_bytes(bytes.fromhex(data_hex[256:320]), "big", signed=True)
    fee = int(data_hex[320:384], 16)

    return {
        "pool_id": pool_id,
        "sender": sender,
        "amount0": amount0,
        "amount1": amount1,
        "sqrtPriceX96": sqrt_price_x96,
        "liquidity": liquidity,
        "tick": tick,
        "fee": fee,
    }


def parse_pool_price_from_log(
    log: Dict[str, Any],
    pool_meta: Dict[str, Any],
    pair: Tuple[str, str],
    allow_v2_swap: bool = True,
) -> Optional[float]:
    """
    Parses midprice / execution price from an EVM event log:
    - Uniswap V4 PoolManager Swap (topic0: 0x40e9cecb...)
    - Uniswap V3 / Pancakeswap V3 Swap (topic0: 0xc42079f9..., 0x19b47279...)
    - Uniswap V2 Sync (topic0: 0x1c411e9a...)
    - Uniswap V2 Swap (topic0: 0xd78ad95f..., only if allow_v2_swap is True)
    Returns price normalized as units of pair[1] per 1 unit of pair[0], or None.
    """
    topics = log.get("topics", [])
    if not topics:
        return None
    t0 = topics[0].lower()
    data_hex = log.get("data", "")
    if data_hex.startswith("0x"):
        data_hex = data_hex[2:]

    norm_t0 = normalize_token_addr(pool_meta.get("token0", ""))
    norm_t1 = normalize_token_addr(pool_meta.get("token1", ""))

    raw_ratio: Optional[float] = None

    # Uniswap V4 PoolManager Swap
    if t0 == "0x40e9cecb9f5f1f1c5b9c97dec2917b7ee92e57ba5563708daca94dd84ad7112f":
        v4_dec = decode_v4_swap_log(log)
        if v4_dec:
            sqrt_p = v4_dec["sqrtPriceX96"]
            if 4295128740 < sqrt_p < 1461446703485210103287273052203988822378723970341:
                raw_ratio = (sqrt_p / (2**96)) ** 2
    # Uniswap V3 Swap
    elif t0 in (
        "0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67",
        "0x19b47279256b2a23a1665c810c8d55a1758940ee09377d4f8d26497a3577dc83",
    ):
        if len(data_hex) >= 192:
            sqrt_p = int(data_hex[128:192], 16)
            if 4295128740 < sqrt_p < 1461446703485210103287273052203988822378723970341:
                raw_ratio = (sqrt_p / (2**96)) ** 2
    # Uniswap V2 Sync
    elif t0 == "0x1c411e9a96e071241c2f21f7726b17ae89e3cab4c78be50e062b03a9fffbbad1":
        if len(data_hex) >= 128:
            r0 = int(data_hex[0:64], 16)
            r1 = int(data_hex[64:128], 16)
            if r0 > 0 and r1 > 0:
                raw_ratio = r1 / r0
    # Uniswap V2 Swap (legacy fallback, disabled when allow_v2_swap is False)
    elif allow_v2_swap and t0 == "0xd78ad95fa46c994b6551d0da85fc275fe613ce37657fb8d5e3d130840159d822":
        if len(data_hex) >= 256:
            a0_in = int(data_hex[0:64], 16)
            a1_in = int(data_hex[64:128], 16)
            a0_out = int(data_hex[128:192], 16)
            a1_out = int(data_hex[192:256], 16)
            a0 = a0_in if a0_in > 0 else a0_out
            a1 = a1_out if a0_in > 0 else a1_in
            if a0 > 0 and a1 > 0:
                raw_ratio = a1 / a0

    if raw_ratio is None or raw_ratio <= 0:
        return None

    if norm_t0 == pair[0] and norm_t1 == pair[1]:
        return raw_ratio
    elif norm_t0 == pair[1] and norm_t1 == pair[0]:
        return 1.0 / raw_ratio if raw_ratio > 0 else None
    return None


def compute_spread_between_pools(
    pool_a_id: str,
    pool_b_id: str,
    price_a: float,
    price_b: float,
    fee_a_bps: float,
    fee_b_bps: float,
) -> Optional[Dict[str, Any]]:
    """
    Computes cross-pool spread metrics between two pools on the same pair.
    Returns:
      {
        "cheap": str,
        "expensive": str,
        "gap_bps": float,
        "hurdle_bps": float,
        "excess_bps": float,
        "is_opportunity": bool,
        "is_equal": bool,
      }
    or None if prices are invalid, <= 0, or gap_bps >= 1_000_000.
    """
    if min(price_a, price_b) <= 0 or not (math.isfinite(price_a) and math.isfinite(price_b)):
        return None

    if price_a == price_b:
        hurdle = fee_a_bps + fee_b_bps
        return {
            "cheap": pool_a_id,
            "expensive": pool_b_id,
            "gap_bps": 0.0,
            "hurdle_bps": round(hurdle, 2),
            "excess_bps": round(-hurdle, 2),
            "is_opportunity": False,
            "is_equal": True,
        }

    cheap, expensive = (pool_a_id, pool_b_id) if price_a < price_b else (pool_b_id, pool_a_id)
    p_min = min(price_a, price_b)
    p_max = max(price_a, price_b)
    gap_bps = (p_max - p_min) / p_min * 10000.0

    if gap_bps >= 1_000_000.0 or not math.isfinite(gap_bps):
        return None

    hurdle_bps = fee_a_bps + fee_b_bps
    excess_bps = gap_bps - hurdle_bps

    return {
        "cheap": cheap,
        "expensive": expensive,
        "gap_bps": round(gap_bps, 2),
        "hurdle_bps": round(hurdle_bps, 2),
        "excess_bps": round(excess_bps, 2),
        # Unrounded values: scan_episodes keeps its original (pre-extraction) numerics.
        "gap_bps_raw": gap_bps,
        "hurdle_bps_raw": hurdle_bps,
        "excess_bps_raw": excess_bps,
        "is_opportunity": excess_bps > 0,
        "is_equal": False,
    }



def decode_revert_error_selector(revert_hex: str) -> str:
    """Decodes standard EVM and Uniswap V4 error selector from raw revert data."""
    clean = (revert_hex or "").strip().lower()
    if clean.startswith("0x"):
        clean = clean[2:]
    if not clean:
        return "EMPTY_REVERT_OR_ZERO_DELTA"
    if len(clean) >= 8:
        sel = "0x" + clean[:8]
        error_map = {
            "0x08c379a0": "Error(string)",
            "0x4e487b71": "Panic(uint256)",
            "0x00b95574": "V4QuoteDelta(int128,int128)",
            "0x8a924467": "PriceLimitAlreadyExceeded(uint160,uint160)",
            "0x356680b7": "PoolNotInitialized()",
            "0x3b1c6762": "TickSpacingTooLarge(int24)",
            "0x6e2df401": "CurrenciesOutOfOrderOrEqual(address,address)",
            "0xb252496a": "HookReverted(address,bytes)",
            "0xb03b7156": "FeeTooLarge(uint24)",
            "0x3f5b08ef": "InvalidTickSpacing(int24)",
        }
        return error_map.get(sel, f"UNKNOWN_{sel}")
    return "MALFORMED_REVERT"


def encode_v4_pool_key_bytes(meta: Dict[str, Any]) -> bytes:
    """Encodes PoolKey struct as 160 bytes: abi.encode(Currency, Currency, uint24, int24, IHooks)."""
    c0 = bytes.fromhex(meta["token0"].lower().replace("0x", "").zfill(64))
    c1 = bytes.fromhex(meta["token1"].lower().replace("0x", "").zfill(64))
    fee = int(meta["fee"]).to_bytes(32, "big", signed=False)
    ts = int(meta["tickSpacing"])
    tick = ts.to_bytes(32, "big", signed=True)
    hooks = bytes.fromhex(meta.get("hooks", "0").lower().replace("0x", "").zfill(64))
    return c0 + c1 + fee + tick + hooks


def encode_quote_roundtrip_universal(
    pool_a: str,
    key_bytes_a: bytes,
    pool_b: str,
    key_bytes_b: bytes,
    tok_quote: str,
    tok_base: str,
    amounts_in: List[int],
) -> str:
    """
    Encodes quoteRoundtripUniversal(address,bytes,address,bytes,address,address,uint256[])
    Selector: 0x2abd0d64
    Note: For V4 legs, passes 20-byte dummy address so Solidity 0.8+ ABI decoder does not reject dirty higher bits.
    """
    selector = calc_selector(
        "quoteRoundtripUniversal(address,bytes,address,bytes,address,address,uint256[])"
    )
    addr_a = "0000000000000000000000000000000000000000" if (len(key_bytes_a) >= 160 or len(pool_a.replace("0x", "")) > 40) else pool_a.lower().replace("0x", "")[-40:]
    addr_b = "0000000000000000000000000000000000000000" if (len(key_bytes_b) >= 160 or len(pool_b.replace("0x", "")) > 40) else pool_b.lower().replace("0x", "")[-40:]
    pa = addr_a.zfill(64)
    pb = addr_b.zfill(64)
    tq = tok_quote.lower().replace("0x", "").zfill(64)
    tb = tok_base.lower().replace("0x", "").zfill(64)

    # Head: 7 words (224 bytes)
    off_keyA = 224
    pad_len_A = ((len(key_bytes_a) + 31) // 32) * 32
    size_payload_A = 32 + pad_len_A

    off_keyB = off_keyA + size_payload_A
    pad_len_B = ((len(key_bytes_b) + 31) // 32) * 32
    size_payload_B = 32 + pad_len_B

    off_amts = off_keyB + size_payload_B

    head = (
        pa
        + hex(off_keyA)[2:].zfill(64)
        + pb
        + hex(off_keyB)[2:].zfill(64)
        + tq
        + tb
        + hex(off_amts)[2:].zfill(64)
    )

    data_keyA = hex(len(key_bytes_a))[2:].zfill(64) + (
        key_bytes_a.hex().ljust(pad_len_A * 2, "0") if len(key_bytes_a) > 0 else ""
    )
    data_keyB = hex(len(key_bytes_b))[2:].zfill(64) + (
        key_bytes_b.hex().ljust(pad_len_B * 2, "0") if len(key_bytes_b) > 0 else ""
    )
    data_amts = hex(len(amounts_in))[2:].zfill(64) + "".join(
        hex(a)[2:].zfill(64) for a in amounts_in
    )

    return selector + head + data_keyA + data_keyB + data_amts


# Quoter Model Families & Evidence Levels
MODEL_UNSUPPORTED = 0
MODEL_V3_EXACT = 1
MODEL_V2_ADAPTER_VERIFIED_FEE = 2
MODEL_V4_EXACT = 3

MODEL_NAMES = {
    0: "UNSUPPORTED",
    1: "V3_EXACT",
    2: "V2_ADAPTER_VERIFIED_FEE",
    3: "V4_EXACT",
}


class RoundtripResultTuple(tuple):
    """
    Subclass of tuple maintaining 5-tuple backward-compatibility:
    (size_usdg, direction, leg1_out, leg2_out, gross_profit_raw).
    Carries explicit model family and evidence level attributes.
    """
    def __new__(cls, values, model_a: int = 1, model_b: int = 1):
        obj = super().__new__(cls, values)
        obj.model_a = model_a
        obj.model_b = model_b
        obj.model_family_a = MODEL_NAMES.get(model_a, "UNSUPPORTED")
        obj.model_family_b = MODEL_NAMES.get(model_b, "UNSUPPORTED")
        if model_a in (1, 3) and model_b in (1, 3):
            obj.evidence_level = "V3_EXACT" if (model_a == 1 and model_b == 1) else "V4_EXACT"
            obj.is_exact = True
        elif model_a == 2 or model_b == 2:
            obj.evidence_level = "V2_ADAPTER_VERIFIED_FEE"
            obj.is_exact = False
        else:
            obj.evidence_level = "UNSUPPORTED"
            obj.is_exact = False
        return obj


def decode_roundtrip_result(result_hex: str) -> Optional[RoundtripResultTuple]:
    """
    Decodes RoundtripResult:
    (uint256 sizeUsdg, uint8 direction, uint256 leg1Out, uint256 leg2Out, int256 grossProfitUsdg, [uint8 modelA, uint8 modelB])
    """
    if not result_hex or len(result_hex) < 322:
        return None
    raw_b = bytes.fromhex(result_hex[2:])
    size_usdg = int.from_bytes(raw_b[0:32], "big")
    direction = int.from_bytes(raw_b[32:64], "big")
    leg1_out = int.from_bytes(raw_b[64:96], "big")
    leg2_out = int.from_bytes(raw_b[96:128], "big")
    gross_profit_raw = int.from_bytes(raw_b[128:160], "big", signed=True)
    model_a = int.from_bytes(raw_b[160:192], "big") if len(raw_b) >= 192 else 1
    model_b = int.from_bytes(raw_b[192:224], "big") if len(raw_b) >= 224 else 1
    return RoundtripResultTuple((size_usdg, direction, leg1_out, leg2_out, gross_profit_raw), model_a=model_a, model_b=model_b)


# Backward-compatible alias for unit tests
def encode_quote_roundtrip_raw(
    pool_a: str, pool_b: str, tok_quote: str, tok_base: str, amounts_in: List[int]
) -> str:
    selector = calc_selector("quoteRoundtripRaw(address,address,address,address,uint256[])")
    pa = pool_a.lower().replace("0x", "").zfill(64)
    pb = pool_b.lower().replace("0x", "").zfill(64)
    tq = tok_quote.lower().replace("0x", "").zfill(64)
    tb = tok_base.lower().replace("0x", "").zfill(64)
    offset = hex(160)[2:].zfill(64)
    length = hex(len(amounts_in))[2:].zfill(64)
    elements = "".join(hex(s)[2:].zfill(64) for s in amounts_in)
    return selector + pa + pb + tq + tb + offset + length + elements


def compute_distribution(vals: List[float]) -> Dict[str, Optional[float]]:
    if not vals:
        return {"min": None, "p50": None, "p90": None, "max": None, "mean": None}
    s = sorted(vals)
    n = len(s)

    def pct(p: float) -> float:
        k = (n - 1) * p
        f = math.floor(k)
        c = math.ceil(k)
        if f == c:
            return float(s[int(k)])
        return float(s[int(f)] * (c - k) + s[int(c)] * (k - f))

    return {
        "min": round(s[0], 6),
        "p50": round(pct(0.50), 6),
        "p90": round(pct(0.90), 6),
        "max": round(s[-1], 6),
        "mean": round(sum(s) / n, 6),
    }


def compute_percentile_summary(
    vals: List[float],
    percentiles: Tuple[float, ...] = (0.10, 0.50),
) -> Dict[str, Any]:
    """
    Generic percentile summary (same linear-interpolation formula as
    compute_distribution), parametrized by which percentiles to report — used where a
    caller needs a specific percentile compute_distribution's fixed p50/p90 don't cover
    (e.g. R14-EXCAP needs p10). Always includes "count" and "max".

    DEGENERATE case: an empty `vals` returns count=0 and every percentile/max as None.
    Callers must not blend this into a headline number as if it were a real
    distribution — an empty exclusion set is a valid, reportable outcome on its own.
    """
    result: Dict[str, Any] = {"count": len(vals)}
    if not vals:
        for p in percentiles:
            result[f"p{int(round(p * 100))}"] = None
        result["max"] = None
        return result
    s = sorted(vals)
    n = len(s)

    def pct(p: float) -> float:
        k = (n - 1) * p
        f = math.floor(k)
        c = math.ceil(k)
        if f == c:
            return float(s[int(k)])
        return float(s[int(f)] * (c - k) + s[int(c)] * (k - f))

    for p in percentiles:
        result[f"p{int(round(p * 100))}"] = round(pct(p), 6)
    result["max"] = round(s[-1], 6)
    return result


def filter_implausible_excess_episodes(
    episodes: List[Dict[str, Any]],
    max_excess_bps: float = MAX_EXCESS_BPS_DEFAULT,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """
    R14-EXCAP: excludes episodes whose peak_excess_bps exceeds max_excess_bps from the
    sampling population BEFORE stratified_sample_neyman ever sees it (not a post-hoc
    filter on already-sampled/quoted results). See MAX_EXCESS_BPS_DEFAULT's docstring
    for the empirical provenance of the default threshold; this function itself makes no
    claim about what any given run's numbers mean — it only implements the cutoff and
    reports what it excluded.

    Returns (kept_episodes, exclusion_report):
      - kept_episodes: episodes with peak_excess_bps <= max_excess_bps, in their
        original relative order — this is the population handed to
        stratified_sample_neyman, so its N is the POST-exclusion count.
      - exclusion_report: {
          "max_excess_bps": the threshold actually used,
          "total_before_exclusion": len(episodes),
          "total_after_exclusion": len(kept_episodes),
          "excluded_implausible_excess_count": len(excluded episodes),
          "excluded_peak_excess_bps_distribution": compute_percentile_summary(...) of
              the EXCLUDED episodes' peak_excess_bps (p10/p50/max/count) — count=0 and
              all-None fields (DEGENERATE) if nothing was excluded,
          "excluded_venue_combo_top5": up to 5 (venue_a, venue_b) combos by frequency
              among the excluded episodes, each {"venue_a","venue_b","count"} — empty
              list if nothing was excluded.
        }
    """
    kept: List[Dict[str, Any]] = []
    excluded: List[Dict[str, Any]] = []
    for ep in episodes:
        if ep.get("peak_excess_bps", 0.0) > max_excess_bps:
            excluded.append(ep)
        else:
            kept.append(ep)

    excluded_dist = compute_percentile_summary(
        [ep.get("peak_excess_bps", 0.0) for ep in excluded], percentiles=(0.10, 0.50)
    )

    venue_combo_counts: Dict[Tuple[str, str], int] = defaultdict(int)
    for ep in excluded:
        combo = (str(ep.get("venue_a", "unknown")), str(ep.get("venue_b", "unknown")))
        venue_combo_counts[combo] += 1
    top5_combos = sorted(venue_combo_counts.items(), key=lambda kv: kv[1], reverse=True)[:5]
    venue_combo_top5 = [
        {"venue_a": combo[0], "venue_b": combo[1], "count": cnt} for combo, cnt in top5_combos
    ]

    exclusion_report = {
        "max_excess_bps": max_excess_bps,
        "total_before_exclusion": len(episodes),
        "total_after_exclusion": len(kept),
        "excluded_implausible_excess_count": len(excluded),
        "excluded_peak_excess_bps_distribution": excluded_dist,
        "excluded_venue_combo_top5": venue_combo_top5,
    }
    return kept, exclusion_report


def compute_liquidity_state_for_scan(
    raw_dir: Path,
    resolved_pools: Dict[str, Any],
    liquidity_state_file: Optional[Path] = None,
) -> Dict[str, Any]:
    """
    R14-LIQSCAN: one-shot, full-raw_dir USD-volume-proxy computation for a single
    run_full_radar() invocation -- NOT dependent on the resident hourly runner's
    incremental state file (tools/rh_radar_hourly.py's own --liquidity-state), since a
    full-market scan processes the entire raw_dir every time regardless, unlike the
    hourly runner's "only this hour's newly sealed segments" incrementality.

    `liquidity_state_file`, if given, is OPTIONALLY read as a starting point (e.g. to
    reuse a resident runner's already-accumulated state and skip re-decoding segments it
    has already processed) via tools.pool_liquidity_proxy's own idempotent
    processed-segments cursor (apply_segment_file() is a no-op for a segment whose
    sha256/size already match what's recorded) -- it is never REQUIRED: when omitted, or
    when it does not exist yet, this starts from a fresh empty state and processes every
    segment currently in raw_dir. The (possibly updated) state is written back to
    liquidity_state_file if one was given, so a later run pointed at the same file
    benefits from this run's work; if none was given, the computed state is used for
    this run only and never persisted anywhere.
    """
    # Lazy import: see the module-level comment near the top imports for why this
    # cannot be a top-level import (tools.pool_liquidity_proxy imports FROM this module).
    from tools.pool_liquidity_proxy import (
        apply_segment_files as _liquidity_apply_segment_files,
        enumerate_all_segment_files as _liquidity_enumerate_segment_files,
        load_state as _liquidity_load_state,
        new_state as _liquidity_new_state,
        save_state as _liquidity_save_state,
    )

    state = _liquidity_load_state(liquidity_state_file) if liquidity_state_file else _liquidity_new_state()
    segment_files = _liquidity_enumerate_segment_files(raw_dir)
    summary = _liquidity_apply_segment_files(segment_files, resolved_pools, state)
    print(
        f"[*] Liquidity-proxy state: {summary['files_applied']} segment(s) newly applied, "
        f"{summary['files_already_processed']} already up to date, "
        f"{len(state['pool_usd_volume'])} pool(s) with priced volume, "
        f"eth_price_last={state.get('eth_price_last')}."
    )
    if liquidity_state_file:
        _liquidity_save_state(state, liquidity_state_file)
    return state


def filter_low_liquidity_episodes(
    episodes: List[Dict[str, Any]],
    liquidity_state: Dict[str, Any],
    min_pool_usd_volume: float = MIN_POOL_USD_VOLUME_DEFAULT,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """
    R14-LIQSCAN: excludes episodes whose WEAKER pool leg's USD-volume proxy
    (min(pool_a_usd_volume, pool_b_usd_volume), via
    tools.pool_liquidity_proxy.min_pool_usd_volume_for_episode) falls below
    min_pool_usd_volume from the sampling population BEFORE stratified_sample_neyman
    ever sees it -- called AFTER filter_implausible_excess_episodes() in
    run_full_radar() (both filters apply to the same pre-sampling population, counted
    separately from each other so the two exclusion causes are never conflated). See
    MIN_POOL_USD_VOLUME_DEFAULT's docstring for the empirical provenance of the default
    threshold; this function itself makes no claim about what any given run's numbers
    mean -- it only implements the cutoff and reports what it excluded.

    Returns (kept_episodes, exclusion_report) in the same shape
    filter_implausible_excess_episodes() uses (mirrored field names, substituting
    "low_liquidity" for "implausible_excess"):
      - kept_episodes: episodes with min_pool_usd_volume_for_episode(...) >=
        min_pool_usd_volume, in their original relative order.
      - exclusion_report: {
          "min_pool_usd_volume": the threshold actually used,
          "total_before_exclusion": len(episodes),
          "total_after_exclusion": len(kept_episodes),
          "excluded_low_liquidity_count": len(excluded episodes),
          "excluded_peak_excess_bps_distribution": compute_percentile_summary(...) of
              the EXCLUDED episodes' peak_excess_bps (p10/p50/max/count) -- count=0 and
              all-None fields (DEGENERATE) if nothing was excluded,
          "excluded_venue_combo_top5": up to 5 (venue_a, venue_b) combos by frequency
              among the excluded episodes, each {"venue_a","venue_b","count"} -- empty
              list if nothing was excluded.
        }
    """
    # Lazy import: see the module-level comment near the top imports for why this
    # cannot be a top-level import (tools.pool_liquidity_proxy imports FROM this module).
    from tools.pool_liquidity_proxy import min_pool_usd_volume_for_episode

    kept: List[Dict[str, Any]] = []
    excluded: List[Dict[str, Any]] = []
    for ep in episodes:
        if min_pool_usd_volume_for_episode(liquidity_state, ep) < min_pool_usd_volume:
            excluded.append(ep)
        else:
            kept.append(ep)

    excluded_dist = compute_percentile_summary(
        [ep.get("peak_excess_bps", 0.0) for ep in excluded], percentiles=(0.10, 0.50)
    )

    venue_combo_counts: Dict[Tuple[str, str], int] = defaultdict(int)
    for ep in excluded:
        combo = (str(ep.get("venue_a", "unknown")), str(ep.get("venue_b", "unknown")))
        venue_combo_counts[combo] += 1
    top5_combos = sorted(venue_combo_counts.items(), key=lambda kv: kv[1], reverse=True)[:5]
    venue_combo_top5 = [
        {"venue_a": combo[0], "venue_b": combo[1], "count": cnt} for combo, cnt in top5_combos
    ]

    exclusion_report = {
        "min_pool_usd_volume": min_pool_usd_volume,
        "total_before_exclusion": len(episodes),
        "total_after_exclusion": len(kept),
        "excluded_low_liquidity_count": len(excluded),
        "excluded_peak_excess_bps_distribution": excluded_dist,
        "excluded_venue_combo_top5": venue_combo_top5,
    }
    return kept, exclusion_report


def scan_episodes(
    raw_dir: Path,
    registry_file: Path = REGISTRY_FILE,
    max_freshness_blocks: int = 50,
) -> Tuple[List[Dict[str, Any]], int, int, Dict[str, Optional[float]], Dict[str, int]]:
    """
    Scans all raw capture segments and detects:
    1. Cross-pool price spread candidate episodes (with counterparty freshness <= max_freshness_blocks).
    2. Triangular arbitrage candidate episodes (with all legs freshness <= max_freshness_blocks).
    3. Merges consecutive active blocks into continuous episodes with open/close blocks and tx hashes.
    4. Records gap_bps, hurdle_bps, excess_bps, peak_excess_bps, max_gap_bps, duration_blocks.
    """
    if not registry_file.exists():
        raise FileNotFoundError(f"Registry file not found at {registry_file}")

    with open(registry_file, "r", encoding="utf-8") as f:
        reg_data = json.load(f)

    resolved_pools = {
        p.lower(): m for p, m in reg_data.get("pools", {}).items() if m.get("status") == "RESOLVED"
    }
    print(f"[*] Loaded {len(resolved_pools)} resolved pools from registry.")

    # Pair mappings
    pair_to_pools: Dict[Tuple[str, str], List[str]] = defaultdict(list)
    pool_to_pair: Dict[str, Tuple[str, str]] = {}
    pool_fees: Dict[str, float] = {}

    for p, m in resolved_pools.items():
        t0 = normalize_token_addr(m["token0"])
        t1 = normalize_token_addr(m["token1"])
        pair = (min(t0, t1), max(t0, t1))
        pair_to_pools[pair].append(p)
        pool_to_pair[p] = pair
        fee = m.get("fee", 0)
        is_v3 = m.get("is_v3", False)
        is_v4 = m.get("is_v4", False)
        if is_v4:
            pool_fees[p] = fee / 100.0  # fee is in pips (e.g. 100 -> 1 bp)
        elif is_v3:
            pool_fees[p] = fee / 100.0
        else:
            pool_fees[p] = 30.0  # V2 30 bps

    multi_pairs = {k: v for k, v in pair_to_pools.items() if len(v) > 1}
    print(f"[*] Monitoring {len(multi_pairs)} multi-pool pairs across {sum(len(v) for v in multi_pairs.values())} pools.")

    # Adjacency for triangular graph
    adj: Dict[str, Dict[str, str]] = defaultdict(dict)
    for p, m in resolved_pools.items():
        t0 = normalize_token_addr(m["token0"])
        t1 = normalize_token_addr(m["token1"])
        adj[t0][t1] = p
        adj[t1][t0] = p

    nodes = list(adj.keys())
    triangles: List[Tuple[str, str, str, str, str, str]] = []
    for i in range(len(nodes)):
        u = nodes[i]
        for v in adj[u]:
            if v <= u:
                continue
            for w in adj[v]:
                if w <= v:
                    continue
                if u in adj[w]:
                    triangles.append((u, v, w, adj[u][v], adj[v][w], adj[w][u]))

    print(f"[*] Monitoring {len(triangles)} triangular token loops.")

    raw_files_list: List[Path] = []
    if raw_dir.exists():
        for r_sub in sorted(p for p in raw_dir.iterdir() if p.is_dir()):
            raw_files_list.extend(iter_segment_files(r_sub))
        raw_files_list.extend(iter_segment_files(raw_dir))
    raw_files = sorted(set(raw_files_list))
    seg_metas = []
    for s_path in raw_files:
        first_b = None
        date_str = None
        try:
            with open_segment_text(s_path, "r", encoding="utf-8") as f:
                for line in f:
                    if not line.strip() or "eth_getLogs" not in line:
                        continue
                    try:
                        rec = json.loads(line)
                    except Exception:
                        continue
                    r_utc = rec.get("received_utc")
                    if r_utc and not date_str:
                        date_str = r_utc[:10]
                    logs = rec.get("payload_json", {}).get("result", [])
                    if logs and first_b is None:
                        first_b = int(logs[0].get("blockNumber", "0x0"), 16)
                    if first_b is not None and date_str is not None:
                        break
        except Exception:
            pass
        seg_metas.append((first_b if first_b is not None else 0, date_str or "2026-09-23", s_path))

    seg_metas.sort(key=lambda x: x[0])
    files = [m[2] for m in seg_metas]
    print(f"[*] Ingesting raw swap events from {len(files)} sealed segments (chronologically sorted) for episode tracking...")

    pool_prices: Dict[str, float] = {}
    pool_last_block: Dict[str, int] = {}
    pool_last_tx: Dict[str, str] = {}

    raw_candidate_ticks = 0
    stale_counterparty_ticks = 0
    active_episodes: Dict[Any, Dict[str, Any]] = {}
    completed_episodes: List[Dict[str, Any]] = []
    pair_episode_counts: Dict[str, int] = Counter()
    episode_counter = 0

    seg_date_str = "2026-09-23"

    for seg_idx, fpath in enumerate(files):
        with open_segment_text(fpath, "r", encoding="utf-8") as f:
            for line in f:
                if "eth_getLogs" not in line:
                    continue
                try:
                    rec = json.loads(line)
                except Exception:
                    continue
                r_utc = rec.get("received_utc")
                if r_utc:
                    seg_date_str = r_utc[:10]

                logs = rec.get("payload_json", {}).get("result", [])
                for log in logs:
                    topics = log.get("topics", [])
                    if not topics:
                        continue
                    t0 = topics[0].lower()
                    if t0 == "0x40e9cecb9f5f1f1c5b9c97dec2917b7ee92e57ba5563708daca94dd84ad7112f":
                        p_id = topics[1].lower() if len(topics) >= 2 else ""
                    else:
                        p_id = log.get("address", "").lower()

                    if p_id not in resolved_pools:
                        continue

                    b_num = int(log.get("blockNumber", "0x0"), 16)
                    tx_hash = log.get("transactionHash", "")
                    price = parse_pool_price_from_log(log, resolved_pools[p_id], pool_to_pair[p_id])
                    if price is None:
                        continue

                    # Update pool state
                    pool_prices[p_id] = price
                    pool_last_block[p_id] = b_num
                    pool_last_tx[p_id] = tx_hash

                    # 1. Cross-pool episode inspection
                    pair = pool_to_pair[p_id]
                    pools_in_pair = pair_to_pools[pair]
                    if len(pools_in_pair) > 1:
                        pair_str = f"{get_token_label(pair[0])}/{get_token_label(pair[1])}"
                        for other in pools_in_pair:
                            if other == p_id or other not in pool_prices:
                                continue
                            freshness = b_num - pool_last_block[other]
                            if freshness > max_freshness_blocks:
                                stale_counterparty_ticks += 1
                                continue

                            spread = compute_spread_between_pools(
                                p_id, other, price, pool_prices[other], pool_fees[p_id], pool_fees[other]
                            )
                            if spread is None or spread["is_equal"]:
                                continue

                            cheap = spread["cheap"]
                            expensive = spread["expensive"]
                            gap_bps = spread["gap_bps_raw"]
                            hurdle_bps = spread["hurdle_bps_raw"]
                            excess_bps = spread["excess_bps_raw"]

                            ep_key = (pair_str, cheap, expensive)
                            rev_key = (pair_str, expensive, cheap)

                            # If direction reversed, close old episode
                            if rev_key in active_episodes:
                                old_ep = active_episodes.pop(rev_key)
                                old_ep["close_block"] = max(old_ep["open_block"], old_ep.get("last_block", b_num), b_num)
                                old_ep["close_tx"] = tx_hash
                                old_ep["duration_blocks"] = max(1, old_ep["close_block"] - old_ep["open_block"])
                                completed_episodes.append(old_ep)
                                pair_episode_counts[pair_str] += 1

                            if gap_bps > hurdle_bps:
                                raw_candidate_ticks += 1
                                if ep_key in active_episodes:
                                    # Continue existing episode
                                    ep = active_episodes[ep_key]
                                    ep["last_block"] = max(ep.get("last_block", b_num), b_num)
                                    ep["last_tx"] = tx_hash
                                    ep["max_gap_bps"] = max(ep["max_gap_bps"], round(gap_bps, 2))
                                    ep["peak_excess_bps"] = max(ep["peak_excess_bps"], round(excess_bps, 2))
                                else:
                                    # Open new episode
                                    episode_counter += 1
                                    meta_cheap = resolved_pools.get(cheap, {})
                                    meta_exp = resolved_pools.get(expensive, {})
                                    is_v4 = bool(meta_cheap.get("is_v4") or meta_exp.get("is_v4"))
                                    active_episodes[ep_key] = {
                                        "episode_id": f"ep-cp-{b_num}-{episode_counter}",
                                        "type": "CROSS_POOL",
                                        "pair": pair_str,
                                        "tokens": [pair[0], pair[1]],
                                        "pool_a": cheap,
                                        "pool_b": expensive,
                                        "venue_a": meta_cheap.get("venue", "unknown"),
                                        "venue_b": meta_exp.get("venue", "unknown"),
                                        "is_v4": is_v4,
                                        "open_block": b_num,
                                        "open_date": seg_date_str,
                                        "open_tx": tx_hash,
                                        "trigger_tx": tx_hash,
                                        "gap_bps": round(gap_bps, 2),
                                        "open_gap_bps": round(gap_bps, 2),
                                        "max_gap_bps": round(gap_bps, 2),
                                        "hurdle_bps": round(hurdle_bps, 2),
                                        "excess_bps": round(excess_bps, 2),
                                        "peak_excess_bps": round(excess_bps, 2),
                                        "last_block": b_num,
                                        "last_tx": tx_hash,
                                    }
                            else:
                                # Gap dropped below hurdle: close active episode
                                if ep_key in active_episodes:
                                    ep = active_episodes.pop(ep_key)
                                    ep["close_block"] = max(ep["open_block"], ep.get("last_block", b_num), b_num)
                                    ep["close_tx"] = tx_hash
                                    ep["duration_blocks"] = max(1, ep["close_block"] - ep["open_block"])
                                    completed_episodes.append(ep)
                                    pair_episode_counts[pair_str] += 1

        if (seg_idx + 1) % 50 == 0 or (seg_idx + 1 == len(files)):
            print(f"[*] Processed {seg_idx + 1}/{len(files)} segments. Episodes so far: {len(completed_episodes) + len(active_episodes)}...")

    # Close any remaining open episodes at dataset boundary
    for ep in active_episodes.values():
        ep["close_block"] = max(ep["open_block"], ep.get("last_block", ep["open_block"]))
        ep["close_tx"] = ep["last_tx"]
        ep["duration_blocks"] = max(1, ep["close_block"] - ep["open_block"])
        completed_episodes.append(ep)
        pair_episode_counts[ep["pair"]] += 1

    durations = [ep["duration_blocks"] for ep in completed_episodes]
    duration_dist = compute_distribution(durations)

    print(f"[✓] Episode scan complete: {len(completed_episodes)} episodes detected (from {raw_candidate_ticks} raw candidate ticks).")
    print(f"[*] Stale counterparty ticks excluded: {stale_counterparty_ticks}")
    return completed_episodes, raw_candidate_ticks, stale_counterparty_ticks, duration_dist, pair_episode_counts


def stratified_sample_neyman(
    episodes: List[Dict[str, Any]],
    tail_count: int = 500,
    body_strata_count: int = 10,
    samples_per_stratum: int = 30,
    random_seed: int = 42,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """
    Neyman-style stratification by peak_excess_bps:
    - Sorts all episodes by peak_excess_bps descending.
    - Tail stratum: top tail_count (500) episodes quoted exhaustively (extrapolation factor = 1.0).
    - Body strata: remaining episodes partitioned into body_strata_count (10) equal quantiles.
      Each body stratum is randomly sampled for samples_per_stratum (30) episodes (fixed seed 42).
      Extrapolation factor = N_k / n_k.
    Returns:
      sampled_episodes: all episodes to quote (500 tail + 300 body = 800)
      strata_metadata: metadata for each stratum (N_i, n_i, factor, min_bps, max_bps)
    """
    if not episodes:
        return [], []

    # Sort descending by peak_excess_bps
    sorted_eps = sorted(episodes, key=lambda x: x.get("peak_excess_bps", 0.0), reverse=True)
    total_count = len(sorted_eps)
    actual_tail_count = min(tail_count, total_count)

    tail_eps = sorted_eps[:actual_tail_count]
    body_eps = sorted_eps[actual_tail_count:]

    sampled_episodes: List[Dict[str, Any]] = []
    strata_meta: List[Dict[str, Any]] = []

    # 1. Tail stratum
    for ep in tail_eps:
        ep_copy = dict(ep)
        ep_copy["stratum"] = "tail"
        ep_copy["stratum_idx"] = 0
        ep_copy["stratum_extrapolation_factor"] = 1.0
        sampled_episodes.append(ep_copy)

    tail_min_bps = tail_eps[-1]["peak_excess_bps"] if tail_eps else 0.0
    tail_max_bps = tail_eps[0]["peak_excess_bps"] if tail_eps else 0.0

    strata_meta.append({
        "stratum": "tail",
        "stratum_idx": 0,
        "stratum_name": f"Tail (Top {actual_tail_count} Peak Excess)",
        "total_episodes_N_i": len(tail_eps),
        "sampled_episodes_n_i": len(tail_eps),
        "extrapolation_factor": 1.0,
        "min_peak_excess_bps": tail_min_bps,
        "max_peak_excess_bps": tail_max_bps,
    })

    # 2. Body strata (10 equal quantiles)
    rng = random.Random(random_seed)
    n_body = len(body_eps)
    bin_size = n_body // body_strata_count
    remainder = n_body % body_strata_count

    curr_start = 0
    for k in range(1, body_strata_count + 1):
        cur_bin_len = bin_size + (1 if k <= remainder else 0)
        curr_end = curr_start + cur_bin_len
        bin_slice = body_eps[curr_start:curr_end]
        curr_start = curr_end

        if not bin_slice:
            continue

        n_sample = min(samples_per_stratum, len(bin_slice))
        chosen = rng.sample(bin_slice, n_sample)

        w_k = len(bin_slice) / n_sample if n_sample > 0 else 0.0
        for ep in chosen:
            ep_copy = dict(ep)
            ep_copy["stratum"] = f"body_{k}"
            ep_copy["stratum_idx"] = k
            ep_copy["stratum_extrapolation_factor"] = round(w_k, 4)
            sampled_episodes.append(ep_copy)

        b_min = bin_slice[-1]["peak_excess_bps"]
        b_max = bin_slice[0]["peak_excess_bps"]

        strata_meta.append({
            "stratum": f"body_{k}",
            "stratum_idx": k,
            "stratum_name": f"Body Decile {k}",
            "total_episodes_N_i": len(bin_slice),
            "sampled_episodes_n_i": n_sample,
            "extrapolation_factor": round(w_k, 4),
            "min_peak_excess_bps": b_min,
            "max_peak_excess_bps": b_max,
        })

    return sampled_episodes, strata_meta


# Backward compatibility alias
def stratified_sample(
    episodes: List[Dict[str, Any]],
    max_samples: int = 400,
    random_seed: int = 42,
) -> List[Dict[str, Any]]:
    sampled, _ = stratified_sample_neyman(episodes, tail_count=max_samples, body_strata_count=0)
    return sampled[:max_samples]


def execute_precision_quotes(
    client: AlchemyAuditClient,
    sampled_candidates: List[Dict[str, Any]],
    resolved_pools: Dict[str, Any],
    median_gas_used: int = 474834,
    checkpoint_every: int = 100,
    checkpoint_path: Optional[Path] = None,
    resumed_lookup: Optional[Dict[str, Dict[str, Any]]] = None,
    quoter_sol_file: Path = QUOTER_SOL_FILE,
    v2_min_depth_usd: float = V2_MIN_DEPTH_USD_DEFAULT,
    v2_tax_probe_amount: int = V2_TAX_PROBE_AMOUNT_DEFAULT,
    v2_tax_tolerance_bps: float = V2_TRANSFER_TAX_TOLERANCE_BPS_DEFAULT,
    tax_probe_cache: Optional[Dict[str, Any]] = None,
    tax_result_ttl_seconds: float = tax_probe_cache_mod.DEFAULT_TAX_RESULT_TTL_SECONDS,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """
    Executes precision on-chain quotes on sampled candidates at open_block blockHash.
    - Uses UniversalOpportunityQuoter via state override.
    - Seamlessly supports V3, V2, and V4 pools.
    - If a V4 pool is unresolvable (lacking PoolKey), flags as V4_QUOTE_UNSUPPORTED.
    - Supports incremental checkpointing and resume from partial checkpoints.
    - V2 legs are gated by same-block reserve USD depth (v2_min_depth_usd) before any
      quote is attempted (R14-V2 Requirement B.1). This gate's getReserves() calls are
      skipped entirely for any candidate already restored from resumed_lookup (see the
      resumed_lookup fast-path below), so resuming never re-spends RPC on already-quoted
      episodes.
    - V2 legs whose factory fee is present but unverified (verified=false in
      config/v2_fee_table.toml) ARE quoted using the on-chain constant-product result
      the roundtrip quoter contract already computes (real getReserves() at this block);
      they are tagged evidence_level="V2_FEE_INFERRED" and reported separately from the
      verified-only headline numbers (R14-V2 Requirement B.2).
    - V2 legs additionally get a REAL on-chain transfer-tax probe (R14-TAXPROBE) against
      each of the pool's own tokens, recipient=the real pool address, via
      probe_v2_token_transfer_to_pool -- this replaces trusting the static registry-flag
      check (v2_adapter.has_transfer_tax, still run first as a free 0-RPC fast path) for
      tokens nobody has manually flagged. A measured tax beyond v2_tax_tolerance_bps, or
      a failed/untrustworthy measurement (sent==0), excludes the candidate as
      UNSUPPORTED_TRANSFER_TAX -- never silently treated as tax-free.
    - R15-TAXV34: V3 and V4 legs get the same REAL on-chain transfer-tax probe as V2,
      via probe_v3_token_transfer_to_pool (recipient=the real V3 pool address) and
      probe_v4_token_transfer_to_poolmanager (recipient=the V4 PoolManager singleton,
      since a V4 pool has no address of its own). Both reuse v2_tax_probe_amount/
      v2_tax_tolerance_bps and share the token-only slot cache with the V2 probe. Same
      exclusion rule: a measured tax beyond tolerance, or a failed/untrustworthy
      measurement (sent==0), excludes the candidate as UNSUPPORTED_TRANSFER_TAX.
    """
    resumed_lookup = resumed_lookup or {}
    print(f"[*] Executing precision quotes for {len(sampled_candidates)} sampled candidates (resumed: {len(resumed_lookup)})...")
    bin_hex = get_quoter_bytecode(quoter_sol_file)
    state_override = {STATE_OVERRIDE_ADDR: {"code": bin_hex}}
    v2_adapter = V2QuoteAdapter()

    block_hash_cache: Dict[int, Tuple[str, int]] = {}
    # R15-DETAILS: value is (eth_price, source_label) so callers downstream can
    # tell a real on-chain WETH/USDG slot0 price from the 2750.0 fallback
    # constant used when that eth_call fails -- purely additive to what this
    # cache already computed, no new RPC call.
    price_cache: Dict[str, Tuple[float, str]] = {}
    v2_reserve_cache: Dict[Tuple[str, str], Optional[Tuple[int, int]]] = {}
    v2_tax_slot_cache: Dict[str, Tuple[Optional[int], str]] = {}
    v2_tax_probe_cache: Dict[Tuple[str, str], Dict[str, Any]] = {}
    # R15-TAXCACHE: tax_probe_cache is the OPTIONAL persistent, cross-round/cross-
    # candidate structure from tools/rh_tax_probe_cache.py (None disables it entirely --
    # probe_transfer_tax_cached() then behaves exactly as the pre-R15-TAXCACHE inline
    # code did). tax_probe_cache_stats accumulates real hit/miss/invalidation counts and
    # observed CU deltas for THIS call only; the caller (run_full_radar() or
    # tools/rh_radar_hourly.py's quote_new_episodes(), which calls this function once per
    # candidate) is responsible for persisting tax_probe_cache back to disk and for
    # merging tax_probe_cache_stats across repeated calls if it makes more than one.
    tax_probe_cache_stats: Dict[str, Any] = {
        "tax_result_cache_hits": 0,
        "tax_result_cache_misses": 0,
        "slot_cache_hits": 0,
        "slot_cache_misses": 0,
        "slot_cache_invalidations": 0,
        "observed_slot_probe_cu_deltas": [],
    }
    # R15-TAXV34: separate result caches for V3/V4, keyed (token, recipient) exactly like
    # v2_tax_probe_cache -- but they deliberately SHARE v2_tax_slot_cache above (the
    # storage slot is a token-only property, independent of venue/recipient). V4's
    # recipient component is always V4_POOL_MANAGER_ADDRESS (the one singleton), so its
    # cache naturally coalesces every V4 pool of a given token into a single probe.
    v3_tax_probe_cache: Dict[Tuple[str, str], Dict[str, Any]] = {}
    v4_tax_probe_cache: Dict[Tuple[str, str], Dict[str, Any]] = {}

    quoted_results: List[Dict[str, Any]] = []
    net_positive_count = 0
    valid_quoted_count = 0
    revert_count = 0
    v4_unsupported_count = 0
    v2_unsupported_fee_count = 0
    v2_unsupported_tax_count = 0
    v2_unverified_fee_count = 0
    v2_fee_inferred_quoted_count = 0
    v2_low_liquidity_exclusions = 0
    v2_depth_unpriced_exclusions = 0
    # R14-V2DEPTH: breakdown of how a V2 pool's depth was priced, for any candidate that
    # reached a depth decision (pass or UNSUPPORTED_V2_LOW_LIQUIDITY) — NOT incremented
    # for UNSUPPORTED_V2_DEPTH_UNPRICED, which by definition has no basis at all.
    v2_depth_basis_counts: Dict[str, int] = {"BOTH_SIDES": 0, "ONE_SIDE_PRICED": 0}
    # R14-TAXPROBE: candidates excluded by the REAL on-chain probe (as opposed to
    # v2_unsupported_tax_count, which is the pre-existing 0-RPC static-registry-flag
    # check). probe_failed is tracked separately from a genuinely measured tax, since
    # "we could not measure it" and "we measured a real tax" are different findings.
    v2_transfer_tax_probe_excluded_count = 0
    v2_tax_probe_failed_count = 0
    # Per-token breakdown for the report: {token: {"excluded_count", "probe_failed_count",
    # "samples": [{"recipient", "deficit_bps"}, ...]}}.
    v2_tax_exclusions_by_token: Dict[str, Dict[str, Any]] = {}
    # R15-TAXV34: same counters/breakdown shape as the V2 ones above, separately tracked
    # per leg type so a V3 or V4 exclusion is never conflated with a V2 one in reports.
    v3_transfer_tax_probe_excluded_count = 0
    v3_tax_probe_failed_count = 0
    v3_tax_exclusions_by_token: Dict[str, Dict[str, Any]] = {}
    v4_transfer_tax_probe_excluded_count = 0
    v4_tax_probe_failed_count = 0
    v4_tax_exclusions_by_token: Dict[str, Dict[str, Any]] = {}

    net_profits: List[float] = []
    # "Including V2-inferred" is a strict superset of net_profits: every verified/exact
    # quote is appended here too, plus every V2_FEE_INFERRED quote. Kept separate so the
    # headline verdict never silently absorbs an unverified-fee number (R14-V2 anti-
    # fabrication requirement: verified and inferred results must stay isolated).
    net_profits_incl_v2_inferred: List[float] = []
    net_positive_count_incl_v2_inferred = 0

    newly_quoted_count = 0

    for idx, cand in enumerate(sampled_candidates):
        ep_id = cand.get("episode_id")
        if ep_id and ep_id in resumed_lookup:
            # Restore this candidate's counters from its checkpointed record WITHOUT
            # re-issuing any RPC (including the R14-V2 depth-gate getReserves() call) —
            # resuming must never re-spend RPC on an already-quoted episode. The
            # restoration below mirrors every counter/tally the live path below can
            # produce, so a resumed run's stats dict is identical to what a from-scratch
            # run over the same candidates would have produced.
            cand_res = dict(resumed_lookup[ep_id])
            quoted_results.append(cand_res)
            st = cand_res.get("status")
            # R14-V2DEPTH: restore the depth-basis breakdown for any resumed V2 leg that
            # reached a depth decision (set on both the QUOTED and
            # UNSUPPORTED_V2_LOW_LIQUIDITY paths live below) — never for
            # UNSUPPORTED_V2_DEPTH_UNPRICED, which has no basis by definition.
            resumed_depth_basis = cand_res.get("v2_depth_basis")
            if resumed_depth_basis:
                v2_depth_basis_counts[resumed_depth_basis] = v2_depth_basis_counts.get(resumed_depth_basis, 0) + 1
            if st == "QUOTED":
                net_usdg = cand_res.get("net_profit_usdg")
                ev_level = cand_res.get("evidence_level")
                if ev_level == "V2_FEE_INFERRED":
                    # Isolated from the verified-only tally, same as the live path.
                    v2_fee_inferred_quoted_count += 1
                    v2_unverified_fee_count += 1
                    if net_usdg is not None:
                        net_profits_incl_v2_inferred.append(net_usdg)
                        if net_usdg > 0:
                            net_positive_count_incl_v2_inferred += 1
                else:
                    # V3_EXACT / V4_EXACT / V2_FEE_VERIFIED: counts toward the main
                    # verified-only tally, and also toward the incl_v2_inferred
                    # superset (matching the live path's bookkeeping).
                    valid_quoted_count += 1
                    if net_usdg is not None:
                        net_profits.append(net_usdg)
                        net_profits_incl_v2_inferred.append(net_usdg)
                        if net_usdg > 0:
                            net_positive_count += 1
                            net_positive_count_incl_v2_inferred += 1
            elif st in ("QUOTER_REVERT", "UNVERIFIED_OR_DOWNGRADED_MODEL"):
                revert_count += 1
            elif st == "V4_QUOTE_UNSUPPORTED":
                v4_unsupported_count += 1
            elif st == "UNSUPPORTED_V2_FEE_UNKNOWN":
                v2_unsupported_fee_count += 1
            elif st == "UNSUPPORTED_V2_TRANSFER_TAX":
                v2_unsupported_tax_count += 1
            elif st == "UNSUPPORTED_V2_LOW_LIQUIDITY":
                v2_low_liquidity_exclusions += 1
            elif st == "UNSUPPORTED_V2_DEPTH_UNPRICED":
                v2_depth_unpriced_exclusions += 1
            elif st == "UNSUPPORTED_TRANSFER_TAX":
                # R14-TAXPROBE / R15-TAXV34: restore the main counter and the per-token
                # breakdown from the checkpointed record's own fields (never re-probed on
                # resume). Status "UNSUPPORTED_TRANSFER_TAX" is shared across V2/V3/V4 --
                # which field-set (v2_/v3_/v4_transfer_tax_*) is actually present on the
                # resumed record tells us which leg type produced it, so each is restored
                # into its own counters/breakdown and never misattributed to another leg
                # type's tally.
                if "v2_transfer_tax_token" in cand_res:
                    prefix = "v2"
                elif "v3_transfer_tax_token" in cand_res:
                    prefix = "v3"
                elif "v4_transfer_tax_token" in cand_res:
                    prefix = "v4"
                else:
                    prefix = None

                if prefix is not None:
                    resumed_tok = cand_res.get(f"{prefix}_transfer_tax_token")
                    resumed_recipient = cand_res.get(f"{prefix}_transfer_tax_recipient")
                    resumed_deficit = cand_res.get(f"{prefix}_transfer_tax_deficit_bps")
                    resumed_probe_status = cand_res.get(f"{prefix}_transfer_tax_probe_status")

                    if prefix == "v2":
                        if resumed_probe_status:
                            v2_tax_probe_failed_count += 1
                        else:
                            v2_transfer_tax_probe_excluded_count += 1
                        by_token = v2_tax_exclusions_by_token
                    elif prefix == "v3":
                        if resumed_probe_status:
                            v3_tax_probe_failed_count += 1
                        else:
                            v3_transfer_tax_probe_excluded_count += 1
                        by_token = v3_tax_exclusions_by_token
                    else:
                        if resumed_probe_status:
                            v4_tax_probe_failed_count += 1
                        else:
                            v4_transfer_tax_probe_excluded_count += 1
                        by_token = v4_tax_exclusions_by_token

                    if resumed_tok:
                        token_stats = by_token.setdefault(
                            resumed_tok, {"excluded_count": 0, "probe_failed_count": 0, "samples": []}
                        )
                        if resumed_probe_status:
                            token_stats["probe_failed_count"] += 1
                        else:
                            token_stats["excluded_count"] += 1
                            if resumed_deficit is not None and not any(
                                s["recipient"] == resumed_recipient for s in token_stats["samples"]
                            ):
                                token_stats["samples"].append(
                                    {"recipient": resumed_recipient, "deficit_bps": resumed_deficit}
                                )
            continue

        b_num = cand["open_block"]
        pair_str = cand.get("pair", "UNKNOWN")
        c_type = cand.get("type", "CROSS_POOL")
        cand_res = dict(cand)
        cand_res["quoter_revert_data"] = None
        cand_res["quoter_error"] = None

        p_a = cand["pool_a"].lower()
        p_b = cand["pool_b"].lower()
        meta_a = resolved_pools.get(p_a)
        meta_b = resolved_pools.get(p_b)

        # Check if either pool is an unresolvable V4 pool
        is_v4_a = bool(meta_a and meta_a.get("is_v4"))
        is_v4_b = bool(meta_b and meta_b.get("is_v4"))

        if (cand.get("is_v4") and not meta_a and not meta_b) or (is_v4_a and meta_a.get("status") != "RESOLVED") or (is_v4_b and meta_b.get("status") != "RESOLVED"):
            cand_res["status"] = "V4_QUOTE_UNSUPPORTED"
            cand_res["reason"] = "Uniswap V4 pool has unresolvable PoolKey on Robinhood Chain"
            cand_res["gross_profit_usdg"] = None
            cand_res["net_profit_usdg"] = None
            v4_unsupported_count += 1
            quoted_results.append(cand_res)
            newly_quoted_count += 1
            if checkpoint_path and (newly_quoted_count % checkpoint_every == 0):
                write_checkpoint_atomic(checkpoint_path, quoted_results)
                print(f"[*] Checkpoint saved: {len(quoted_results)} quotes ({newly_quoted_count} newly quoted) -> {checkpoint_path}")
            continue

        # Check if either pool is a V2 pool
        is_v2_a = bool(meta_a and not meta_a.get("is_v3") and not meta_a.get("is_v4"))
        is_v2_b = bool(meta_b and not meta_b.get("is_v3") and not meta_b.get("is_v4"))

        if is_v2_a or is_v2_b:
            cand_res["model_family"] = "V2_CONSTANT_PRODUCT"
            # Check transfer tax (0 RPC)
            if (is_v2_a and v2_adapter.has_transfer_tax(meta_a)) or (is_v2_b and v2_adapter.has_transfer_tax(meta_b)):
                cand_res["status"] = "UNSUPPORTED_V2_TRANSFER_TAX"
                cand_res["reason"] = "V2 pool involves token with transfer tax or fee-on-transfer"
                cand_res["fee_verified"] = False
                cand_res["fee_source"] = None
                cand_res["gross_profit_usdg"] = None
                cand_res["net_profit_usdg"] = None
                v2_unsupported_tax_count += 1
                quoted_results.append(cand_res)
                newly_quoted_count += 1
                if checkpoint_path and (newly_quoted_count % checkpoint_every == 0):
                    write_checkpoint_atomic(checkpoint_path, quoted_results)
                    print(f"[*] Checkpoint saved: {len(quoted_results)} quotes ({newly_quoted_count} newly quoted) -> {checkpoint_path}")
                continue

            # Check factory fee in table (0 RPC)
            fact_a = str(meta_a.get("factory", "")).lower() if (is_v2_a and meta_a) else ""
            fact_b = str(meta_b.get("factory", "")).lower() if (is_v2_b and meta_b) else ""

            if (is_v2_a and not v2_adapter.is_factory_supported(fact_a)) or (is_v2_b and not v2_adapter.is_factory_supported(fact_b)):
                cand_res["status"] = "UNSUPPORTED_V2_FEE_UNKNOWN"
                cand_res["reason"] = "V2 pool factory fee unknown or unverified in config/v2_fee_table.toml"
                cand_res["fee_source"] = None
                cand_res["fee_verified"] = False
                cand_res["gross_profit_usdg"] = None
                cand_res["net_profit_usdg"] = None
                v2_unsupported_fee_count += 1
                quoted_results.append(cand_res)
                newly_quoted_count += 1
                if checkpoint_path and (newly_quoted_count % checkpoint_every == 0):
                    write_checkpoint_atomic(checkpoint_path, quoted_results)
                    print(f"[*] Checkpoint saved: {len(quoted_results)} quotes ({newly_quoted_count} newly quoted) -> {checkpoint_path}")
                continue

        # 1. Resolve blockHash & baseFee
        if b_num in block_hash_cache:
            b_hash, base_fee = block_hash_cache[b_num]
        else:
            blk_info = client.get_block_by_number(b_num)
            if not blk_info or "hash" not in blk_info:
                cand_res["status"] = "BLOCK_UNAVAILABLE"
                quoted_results.append(cand_res)
                newly_quoted_count += 1
                if checkpoint_path and (newly_quoted_count % checkpoint_every == 0):
                    write_checkpoint_atomic(checkpoint_path, quoted_results)
                    print(f"[*] Checkpoint saved: {len(quoted_results)} quotes ({newly_quoted_count} newly quoted) -> {checkpoint_path}")
                continue
            b_hash = blk_info["hash"]
            base_fee = int(blk_info.get("baseFeePerGas", "0x0"), 16)
            block_hash_cache[b_num] = (b_hash, base_fee)

        # 2. Resolve ETH price at this blockHash
        if b_hash in price_cache:
            eth_price, eth_price_source = price_cache[b_hash]
        else:
            slot0_call = client.eth_call(POOL_WETH_USDG, "0x3850c7bd", {"blockHash": b_hash})
            if slot0_call.get("ok") and slot0_call.get("result") and len(slot0_call["result"]) >= 66:
                sqrt_p = int(slot0_call["result"][2:66], 16)
                eth_price = ((sqrt_p ** 2) / (2 ** 192)) * 10**12
                eth_price_source = "POOL_WETH_USDG_SLOT0_AT_BLOCK_HASH"
            else:
                eth_price = 2750.0
                eth_price_source = "FALLBACK_CONSTANT_2750"
            price_cache[b_hash] = (eth_price, eth_price_source)

        # Gas cost in USDG
        gas_cost_usdg = (median_gas_used * base_fee / 1e18) * eth_price

        cand_res["block_hash"] = b_hash
        cand_res["gas_cost_usdg"] = round(gas_cost_usdg, 6)
        # R15-DETAILS: persist the eth_price already computed above (and which
        # blockHash it was priced at) so downstream execution-replay tooling
        # can invert a WETH-denominated optimal_size_usdg back to raw wei
        # without a new RPC call. Purely additive -- does not change any
        # quoting decision or output value.
        cand_res["eth_price"] = eth_price
        cand_res["eth_price_source"] = eth_price_source

        # --- R14-V2 Requirement B.1: liquidity depth gate for V2 legs ---
        # Reserves are not already threaded through resolved_pools/candidate metadata
        # anywhere upstream of this function (verified: no reserve0/reserve1/getReserves
        # field exists on resolved_pools or on a sampled candidate at this point) — so we
        # fetch getReserves() directly, once per (pool, block) via v2_reserve_cache, and
        # ONLY for V2 legs that already passed the 0-RPC transfer-tax/factory checks
        # above. This costs exactly one extra eth_call per qualifying V2 leg per unique
        # block (cached across candidates sharing a block).
        v2_depth_excluded = False
        for is_v2_leg, meta_leg, pool_leg in ((is_v2_a, meta_a, p_a), (is_v2_b, meta_b, p_b)):
            if not is_v2_leg or v2_depth_excluded:
                continue

            reserve_key = (pool_leg, b_hash)
            if reserve_key in v2_reserve_cache:
                reserves = v2_reserve_cache[reserve_key]
            else:
                res_call = client.eth_call(pool_leg, SELECTOR_GET_RESERVES, {"blockHash": b_hash})
                rhex = res_call.get("result") if res_call.get("ok") else None
                if isinstance(rhex, str) and len(rhex) >= 130:
                    reserves = (int(rhex[2:66], 16), int(rhex[66:130], 16))
                else:
                    reserves = None
                v2_reserve_cache[reserve_key] = reserves

            if reserves is None:
                cand_res["status"] = "UNSUPPORTED_V2_DEPTH_UNPRICED"
                cand_res["reason"] = f"getReserves() at blockHash failed or malformed for V2 pool {pool_leg}"
                cand_res["model_family"] = "V2_CONSTANT_PRODUCT"
                cand_res["fee_verified"] = False
                cand_res["gross_profit_usdg"] = None
                cand_res["net_profit_usdg"] = None
                v2_depth_unpriced_exclusions += 1
                v2_depth_excluded = True
                continue

            r0, r1 = reserves
            depth0 = estimate_v2_leg_usd_depth(meta_leg.get("token0", ""), r0, eth_price)
            depth1 = estimate_v2_leg_usd_depth(meta_leg.get("token1", ""), r1, eth_price)

            if depth0 is None and depth1 is None:
                # R14-V2DEPTH: only excluded as unpriced when NEITHER side has a
                # USDG/USDC/WETH pricing rule. A single priced side is handled below
                # (ONE_SIDE_PRICED) instead of being discarded here.
                cand_res["status"] = "UNSUPPORTED_V2_DEPTH_UNPRICED"
                cand_res["reason"] = f"V2 pool {pool_leg} has neither reserve side priceable (no USDG/USDC/WETH pricing rule on either token)"
                cand_res["model_family"] = "V2_CONSTANT_PRODUCT"
                cand_res["fee_verified"] = False
                cand_res["gross_profit_usdg"] = None
                cand_res["net_profit_usdg"] = None
                v2_depth_unpriced_exclusions += 1
                v2_depth_excluded = True
                continue

            cand_res["v2_depth_usd_token0"] = round(depth0, 2) if depth0 is not None else None
            cand_res["v2_depth_usd_token1"] = round(depth1, 2) if depth1 is not None else None

            if depth0 is not None and depth1 is not None:
                # Both sides priceable: take the more conservative (smaller) side, as
                # before this fix.
                depth_basis = "BOTH_SIDES"
                pool_depth_usd = min(depth0, depth1)
            else:
                # R14-V2DEPTH fix: exactly one side priceable used to fall into the same
                # UNSUPPORTED_V2_DEPTH_UNPRICED bucket as "neither side priceable", which
                # rejected the vast majority of real V2 candidates (a live re-quote batch
                # showed 186/200 = 93% excluded this way, virtually all WETH/xxx or
                # USDG/xxx pairs where "xxx" has no independent USD price in this
                # codebase). A Uniswap-V2-style constant-product pool holds its two
                # reserve sides at equal USD value when priced at the pool's own implied
                # exchange rate (reserve0 * price0 == reserve1 * price1 by definition of
                # the pool's spot price) — so the one priceable side's USD value is used
                # as the whole pool's depth estimate, rather than discarding the
                # candidate outright. This is an approximation (it assumes the pool's own
                # price is not wildly divergent from fair value, which is exactly the
                # kind of divergence some of these episodes exist to capture) — it is
                # therefore recorded via depth_basis="ONE_SIDE_PRICED" so it is never
                # silently conflated with the more direct BOTH_SIDES measurement.
                depth_basis = "ONE_SIDE_PRICED"
                pool_depth_usd = depth0 if depth0 is not None else depth1

            cand_res["v2_depth_basis"] = depth_basis
            v2_depth_basis_counts[depth_basis] = v2_depth_basis_counts.get(depth_basis, 0) + 1

            if pool_depth_usd < v2_min_depth_usd:
                cand_res["status"] = "UNSUPPORTED_V2_LOW_LIQUIDITY"
                cand_res["reason"] = (
                    f"V2 pool {pool_leg} depth ${pool_depth_usd:,.2f} (basis={depth_basis}) "
                    f"< v2_min_depth_usd ${v2_min_depth_usd:,.2f}"
                )
                cand_res["model_family"] = "V2_CONSTANT_PRODUCT"
                cand_res["fee_verified"] = False
                cand_res["gross_profit_usdg"] = None
                cand_res["net_profit_usdg"] = None
                v2_low_liquidity_exclusions += 1
                v2_depth_excluded = True

        if v2_depth_excluded:
            quoted_results.append(cand_res)
            newly_quoted_count += 1
            if checkpoint_path and (newly_quoted_count % checkpoint_every == 0):
                write_checkpoint_atomic(checkpoint_path, quoted_results)
                print(f"[*] Checkpoint saved: {len(quoted_results)} quotes ({newly_quoted_count} newly quoted) -> {checkpoint_path}")
            continue

        # --- R14-TAXPROBE: real on-chain transfer-tax probe for V2 legs ---
        # The static registry-flag check above (v2_adapter.has_transfer_tax, 0 RPC) only
        # catches tokens someone already manually annotated. This probes the pool's own
        # two tokens' ACTUAL transfer behavior when sent to the real pool address, via
        # the same ExecSimArb.probeTransfer mechanism already reviewed/shipped for
        # R14-EXECV. Only runs for V2 legs that already cleared the (cheaper) depth gate.
        v2_tax_excluded = False
        for is_v2_leg, meta_leg, pool_leg in ((is_v2_a, meta_a, p_a), (is_v2_b, meta_b, p_b)):
            if not is_v2_leg or v2_tax_excluded:
                continue

            for tok in (meta_leg.get("token0", ""), meta_leg.get("token1", "")):
                tok_norm = str(tok).lower()
                if not tok_norm:
                    continue

                probe_result = probe_transfer_tax_cached(
                    probe_fn=probe_v2_token_transfer_to_pool,
                    recipient_kind="V2_PAIR",
                    client=client,
                    exec_sim_bytecode=get_cached_exec_sim_runtime_bytecode(),
                    token_addr=tok_norm,
                    recipient_addr=pool_leg,
                    local_slot_cache=v2_tax_slot_cache,
                    local_result_cache=v2_tax_probe_cache,
                    persistent_cache=tax_probe_cache,
                    rule_version=V2_TAX_PROBE_RULE_VERSION,
                    probe_amount=v2_tax_probe_amount,
                    tax_result_ttl_seconds=tax_result_ttl_seconds,
                    cache_stats=tax_probe_cache_stats,
                    probed_at_block=b_num,
                )

                token_stats = v2_tax_exclusions_by_token.setdefault(
                    tok_norm, {"excluded_count": 0, "probe_failed_count": 0, "samples": []}
                )

                if probe_result["status"] == "OK" and probe_result["deficit_bps"] > v2_tax_tolerance_bps:
                    cand_res["status"] = "UNSUPPORTED_TRANSFER_TAX"
                    cand_res["reason"] = (
                        f"Real on-chain probe: token {tok_norm} transferred to pool {pool_leg} loses "
                        f"{probe_result['deficit_bps']:.4f} bps (sent={probe_result['sent']}, "
                        f"received={probe_result['received']}) > tolerance {v2_tax_tolerance_bps:.4f} bps"
                    )
                    cand_res["model_family"] = "V2_CONSTANT_PRODUCT"
                    cand_res["fee_verified"] = False
                    cand_res["gross_profit_usdg"] = None
                    cand_res["net_profit_usdg"] = None
                    cand_res["v2_transfer_tax_token"] = tok_norm
                    cand_res["v2_transfer_tax_recipient"] = pool_leg
                    cand_res["v2_transfer_tax_deficit_bps"] = round(probe_result["deficit_bps"], 4)
                    v2_transfer_tax_probe_excluded_count += 1
                    token_stats["excluded_count"] += 1
                    if not any(s["recipient"] == pool_leg for s in token_stats["samples"]):
                        token_stats["samples"].append(
                            {"recipient": pool_leg, "deficit_bps": round(probe_result["deficit_bps"], 4)}
                        )
                    v2_tax_excluded = True
                    break
                elif probe_result["status"] != "OK":
                    cand_res["status"] = "UNSUPPORTED_TRANSFER_TAX"
                    cand_res["reason"] = (
                        f"Transfer-tax probe for token {tok_norm} -> pool {pool_leg} could not be "
                        f"trusted (status={probe_result['status']}); excluded conservatively, never "
                        f"treated as tax-free."
                    )
                    cand_res["model_family"] = "V2_CONSTANT_PRODUCT"
                    cand_res["fee_verified"] = False
                    cand_res["gross_profit_usdg"] = None
                    cand_res["net_profit_usdg"] = None
                    cand_res["v2_transfer_tax_token"] = tok_norm
                    cand_res["v2_transfer_tax_recipient"] = pool_leg
                    cand_res["v2_transfer_tax_probe_status"] = probe_result["status"]
                    v2_tax_probe_failed_count += 1
                    token_stats["probe_failed_count"] += 1
                    v2_tax_excluded = True
                    break

        if v2_tax_excluded:
            quoted_results.append(cand_res)
            newly_quoted_count += 1
            if checkpoint_path and (newly_quoted_count % checkpoint_every == 0):
                write_checkpoint_atomic(checkpoint_path, quoted_results)
                print(f"[*] Checkpoint saved: {len(quoted_results)} quotes ({newly_quoted_count} newly quoted) -> {checkpoint_path}")
            continue

        # --- R15-TAXV34: real on-chain transfer-tax probe for V3 legs ---
        # A Uniswap-V3-style pool has no separate router/vault: the payer transfers the
        # input token directly to the real V3 pool CONTRACT address inside the swap
        # callback, exactly analogous to V2's own recipient (the real pool address) --
        # so this mirrors the V2 tax-probe loop above verbatim, just against
        # probe_v3_token_transfer_to_pool/v3_tax_probe_cache/v3_tax_exclusions_by_token.
        is_v3_a = bool(meta_a and meta_a.get("is_v3"))
        is_v3_b = bool(meta_b and meta_b.get("is_v3"))
        v3_tax_excluded = False
        for is_v3_leg, meta_leg, pool_leg in ((is_v3_a, meta_a, p_a), (is_v3_b, meta_b, p_b)):
            if not is_v3_leg or v3_tax_excluded:
                continue

            for tok in (meta_leg.get("token0", ""), meta_leg.get("token1", "")):
                tok_norm = str(tok).lower()
                if not tok_norm:
                    continue

                probe_result = probe_transfer_tax_cached(
                    probe_fn=probe_v3_token_transfer_to_pool,
                    recipient_kind="V3_POOL",
                    client=client,
                    exec_sim_bytecode=get_cached_exec_sim_runtime_bytecode(),
                    token_addr=tok_norm,
                    recipient_addr=pool_leg,
                    local_slot_cache=v2_tax_slot_cache,
                    local_result_cache=v3_tax_probe_cache,
                    persistent_cache=tax_probe_cache,
                    rule_version=TAXV34_PROBE_RULE_VERSION,
                    probe_amount=v2_tax_probe_amount,
                    tax_result_ttl_seconds=tax_result_ttl_seconds,
                    cache_stats=tax_probe_cache_stats,
                    probed_at_block=b_num,
                )

                token_stats = v3_tax_exclusions_by_token.setdefault(
                    tok_norm, {"excluded_count": 0, "probe_failed_count": 0, "samples": []}
                )

                if probe_result["status"] == "OK" and probe_result["deficit_bps"] > v2_tax_tolerance_bps:
                    cand_res["status"] = "UNSUPPORTED_TRANSFER_TAX"
                    cand_res["reason"] = (
                        f"Real on-chain probe: token {tok_norm} transferred to V3 pool {pool_leg} loses "
                        f"{probe_result['deficit_bps']:.4f} bps (sent={probe_result['sent']}, "
                        f"received={probe_result['received']}) > tolerance {v2_tax_tolerance_bps:.4f} bps"
                    )
                    cand_res["fee_verified"] = False
                    cand_res["gross_profit_usdg"] = None
                    cand_res["net_profit_usdg"] = None
                    cand_res["v3_transfer_tax_token"] = tok_norm
                    cand_res["v3_transfer_tax_recipient"] = pool_leg
                    cand_res["v3_transfer_tax_deficit_bps"] = round(probe_result["deficit_bps"], 4)
                    v3_transfer_tax_probe_excluded_count += 1
                    token_stats["excluded_count"] += 1
                    if not any(s["recipient"] == pool_leg for s in token_stats["samples"]):
                        token_stats["samples"].append(
                            {"recipient": pool_leg, "deficit_bps": round(probe_result["deficit_bps"], 4)}
                        )
                    v3_tax_excluded = True
                    break
                elif probe_result["status"] != "OK":
                    cand_res["status"] = "UNSUPPORTED_TRANSFER_TAX"
                    cand_res["reason"] = (
                        f"Transfer-tax probe for token {tok_norm} -> V3 pool {pool_leg} could not be "
                        f"trusted (status={probe_result['status']}); excluded conservatively, never "
                        f"treated as tax-free."
                    )
                    cand_res["fee_verified"] = False
                    cand_res["gross_profit_usdg"] = None
                    cand_res["net_profit_usdg"] = None
                    cand_res["v3_transfer_tax_token"] = tok_norm
                    cand_res["v3_transfer_tax_recipient"] = pool_leg
                    cand_res["v3_transfer_tax_probe_status"] = probe_result["status"]
                    v3_tax_probe_failed_count += 1
                    token_stats["probe_failed_count"] += 1
                    v3_tax_excluded = True
                    break

        if v3_tax_excluded:
            quoted_results.append(cand_res)
            newly_quoted_count += 1
            if checkpoint_path and (newly_quoted_count % checkpoint_every == 0):
                write_checkpoint_atomic(checkpoint_path, quoted_results)
                print(f"[*] Checkpoint saved: {len(quoted_results)} quotes ({newly_quoted_count} newly quoted) -> {checkpoint_path}")
            continue

        # --- R15-TAXV34: real on-chain transfer-tax probe for V4 legs ---
        # Unlike V2/V3, a V4 "pool" has no contract address of its own -- the payer
        # settles the input token to the ONE PoolManager singleton
        # (V4_POOL_MANAGER_ADDRESS) regardless of which specific V4 pool is being
        # swapped against, so the recipient here is always that singleton, not p_a/p_b
        # (is_v4_a/is_v4_b are already computed above, not redefined here). A currency
        # equal to the zero address is native ETH (settled via msg.value, not an ERC-20
        # Transfer) -- probing it with probeTransfer would be meaningless, so it is
        # skipped; the leg's other, real ERC-20 token (if any) is still probed.
        v4_tax_excluded = False
        for is_v4_leg, meta_leg, pool_leg in ((is_v4_a, meta_a, p_a), (is_v4_b, meta_b, p_b)):
            if not is_v4_leg or v4_tax_excluded:
                continue

            for tok in (meta_leg.get("token0", ""), meta_leg.get("token1", "")):
                tok_norm = str(tok).lower()
                if not tok_norm or tok_norm == ETH_ZERO_ADDR:
                    continue

                probe_result = probe_transfer_tax_cached(
                    probe_fn=_v4_probe_fn_adapter,
                    recipient_kind="V4_POOLMANAGER",
                    client=client,
                    exec_sim_bytecode=get_cached_exec_sim_runtime_bytecode(),
                    token_addr=tok_norm,
                    recipient_addr=V4_POOL_MANAGER_ADDRESS,
                    local_slot_cache=v2_tax_slot_cache,
                    local_result_cache=v4_tax_probe_cache,
                    persistent_cache=tax_probe_cache,
                    rule_version=TAXV34_PROBE_RULE_VERSION,
                    probe_amount=v2_tax_probe_amount,
                    tax_result_ttl_seconds=tax_result_ttl_seconds,
                    cache_stats=tax_probe_cache_stats,
                    probed_at_block=b_num,
                )

                token_stats = v4_tax_exclusions_by_token.setdefault(
                    tok_norm, {"excluded_count": 0, "probe_failed_count": 0, "samples": []}
                )

                if probe_result["status"] == "OK" and probe_result["deficit_bps"] > v2_tax_tolerance_bps:
                    cand_res["status"] = "UNSUPPORTED_TRANSFER_TAX"
                    cand_res["reason"] = (
                        f"Real on-chain probe: token {tok_norm} transferred to V4 PoolManager "
                        f"{V4_POOL_MANAGER_ADDRESS} loses {probe_result['deficit_bps']:.4f} bps "
                        f"(sent={probe_result['sent']}, received={probe_result['received']}) > "
                        f"tolerance {v2_tax_tolerance_bps:.4f} bps"
                    )
                    cand_res["fee_verified"] = False
                    cand_res["gross_profit_usdg"] = None
                    cand_res["net_profit_usdg"] = None
                    cand_res["v4_transfer_tax_token"] = tok_norm
                    cand_res["v4_transfer_tax_recipient"] = V4_POOL_MANAGER_ADDRESS
                    cand_res["v4_transfer_tax_deficit_bps"] = round(probe_result["deficit_bps"], 4)
                    v4_transfer_tax_probe_excluded_count += 1
                    token_stats["excluded_count"] += 1
                    if not any(s["recipient"] == V4_POOL_MANAGER_ADDRESS for s in token_stats["samples"]):
                        token_stats["samples"].append(
                            {"recipient": V4_POOL_MANAGER_ADDRESS, "deficit_bps": round(probe_result["deficit_bps"], 4)}
                        )
                    v4_tax_excluded = True
                    break
                elif probe_result["status"] != "OK":
                    cand_res["status"] = "UNSUPPORTED_TRANSFER_TAX"
                    cand_res["reason"] = (
                        f"Transfer-tax probe for token {tok_norm} -> V4 PoolManager "
                        f"{V4_POOL_MANAGER_ADDRESS} could not be trusted (status={probe_result['status']}); "
                        f"excluded conservatively, never treated as tax-free."
                    )
                    cand_res["fee_verified"] = False
                    cand_res["gross_profit_usdg"] = None
                    cand_res["net_profit_usdg"] = None
                    cand_res["v4_transfer_tax_token"] = tok_norm
                    cand_res["v4_transfer_tax_recipient"] = V4_POOL_MANAGER_ADDRESS
                    cand_res["v4_transfer_tax_probe_status"] = probe_result["status"]
                    v4_tax_probe_failed_count += 1
                    token_stats["probe_failed_count"] += 1
                    v4_tax_excluded = True
                    break

        if v4_tax_excluded:
            quoted_results.append(cand_res)
            newly_quoted_count += 1
            if checkpoint_path and (newly_quoted_count % checkpoint_every == 0):
                write_checkpoint_atomic(checkpoint_path, quoted_results)
                print(f"[*] Checkpoint saved: {len(quoted_results)} quotes ({newly_quoted_count} newly quoted) -> {checkpoint_path}")
            continue

        if c_type == "CROSS_POOL":
            tokens = cand.get("tokens", [])
            norm_tokens = [normalize_token_addr(t) for t in tokens]

            if USDG_ADDR in norm_tokens:
                tok_quote = USDG_ADDR
                tok_base = norm_tokens[1] if tok_quote == norm_tokens[0] else norm_tokens[0]
                amounts_in = [s * 10**6 for s in AMOUNT_GRID_USDG]
                quote_type = "USDG"
            elif USDC_ADDR in norm_tokens:
                tok_quote = USDC_ADDR
                tok_base = norm_tokens[1] if tok_quote == norm_tokens[0] else norm_tokens[0]
                amounts_in = [s * 10**6 for s in AMOUNT_GRID_USDG]
                quote_type = "USDC"
            elif WETH_ADDR in norm_tokens:
                tok_quote = WETH_ADDR
                tok_base = norm_tokens[1] if tok_quote == norm_tokens[0] else norm_tokens[0]
                amounts_in = [int((s / eth_price) * 10**18) for s in AMOUNT_GRID_USDG]
                quote_type = "WETH"
            else:
                cand_res["status"] = "UNPRICED_TOKEN_PAIR"
                cand_res["reason"] = "Pair does not contain USDG, USDC, or WETH for dollar conversion"
                quoted_results.append(cand_res)
                newly_quoted_count += 1
                if checkpoint_path and (newly_quoted_count % checkpoint_every == 0):
                    write_checkpoint_atomic(checkpoint_path, quoted_results)
                    print(f"[*] Checkpoint saved: {len(quoted_results)} quotes ({newly_quoted_count} newly quoted) -> {checkpoint_path}")
                continue

            fee_info_a = v2_adapter.get_factory_fee(fact_a) if is_v2_a else None
            fee_info_b = v2_adapter.get_factory_fee(fact_b) if is_v2_b else None
            fee_bps_a = int((fee_info_a["fee_numerator"] * 10000) // fee_info_a["fee_denominator"]) if fee_info_a else 0
            fee_bps_b = int((fee_info_b["fee_numerator"] * 10000) // fee_info_b["fee_denominator"]) if fee_info_b else 0

            # Encode PoolKeys if V4, or feeBps if V2
            key_bytes_a = encode_v4_pool_key_bytes(meta_a) if (meta_a and meta_a.get("is_v4")) else (
                fee_bps_a.to_bytes(32, "big") if is_v2_a else b""
            )
            key_bytes_b = encode_v4_pool_key_bytes(meta_b) if (meta_b and meta_b.get("is_v4")) else (
                fee_bps_b.to_bytes(32, "big") if is_v2_b else b""
            )

            calldata = encode_quote_roundtrip_universal(
                pool_a=p_a,
                key_bytes_a=key_bytes_a,
                pool_b=p_b,
                key_bytes_b=key_bytes_b,
                tok_quote=tok_quote,
                tok_base=tok_base,
                amounts_in=amounts_in,
            )

            res = client.call_raw(
                "eth_call",
                [{"to": STATE_OVERRIDE_ADDR, "data": calldata}, {"blockHash": b_hash}, state_override],
            )
            dec = decode_roundtrip_result(res.get("result", "")) if res.get("ok") else None

            if not dec or dec[0] == 0:
                cand_res["status"] = "QUOTER_REVERT"
                cand_res["gross_profit_usdg"] = None
                cand_res["net_profit_usdg"] = None
                revert_raw = ""
                if isinstance(res.get("error"), dict):
                    revert_raw = res["error"].get("data") or res["error"].get("message") or ""
                elif isinstance(res.get("error"), str):
                    revert_raw = res["error"]
                if not revert_raw and res.get("result") and isinstance(res.get("result"), str) and res["result"] != "0x":
                    revert_raw = res["result"]
                err_name = decode_revert_error_selector(revert_raw) if revert_raw else "EMPTY_REVERT_DATA"
                cand_res["quoter_revert_data"] = revert_raw
                cand_res["quoter_error"] = err_name
                revert_count += 1
            elif not getattr(dec, "is_exact", True) and getattr(dec, "evidence_level", "UNSUPPORTED") == "V2_ADAPTER_VERIFIED_FEE" and (is_v2_a or is_v2_b):
                # R14-V2 Requirement B.2 fix: the roundtrip quoter contract's quoteV2()
                # ALREADY computed a real constant-product amountOut on-chain (real
                # getReserves() at this exact block, exact integer math with the feeBps
                # we passed in) — dec.gross_profit_raw etc. are genuine numbers, not a
                # placeholder. The old code discarded them here for every V2 leg
                # regardless of whether the fee was verified, which is the root cause of
                # every V2-leg sample coming back with gross/net = None. We now only null
                # the numbers for a model that is GENUINELY unsupported (the `else`
                # clause below), and otherwise use the real computed value, isolating it
                # by fee_verified into either the main verified-only tally or the
                # separate "V2_FEE_INFERRED" tally (never both).
                v2_fee_info = fee_info_a if is_v2_a else fee_info_b
                fee_verified_this = bool(v2_fee_info and v2_fee_info.get("verified"))
                cand_res["model_family"] = "V2_CONSTANT_PRODUCT"
                cand_res["model_family_a"] = getattr(dec, "model_family_a", "V2_CONSTANT_PRODUCT")
                cand_res["model_family_b"] = getattr(dec, "model_family_b", "V2_CONSTANT_PRODUCT")
                cand_res["fee_source"] = v2_fee_info.get("source") if v2_fee_info else None
                cand_res["fee_verified"] = fee_verified_this
                cand_res["evidence_level"] = "V2_FEE_VERIFIED" if fee_verified_this else "V2_FEE_INFERRED"
                cand_res["quoter_revert_data"] = None
                cand_res["quoter_error"] = None

                amt_in_raw, dir_code, leg1_out, leg2_out, gross_raw = dec
                if quote_type in ("USDG", "USDC"):
                    optimal_size_usdg = amt_in_raw // 10**6
                    gross_usdg = gross_raw / 1e6
                else:  # WETH
                    optimal_size_usdg = round((amt_in_raw / 1e18) * eth_price, 2)
                    gross_usdg = (gross_raw / 1e18) * eth_price
                net_usdg = gross_usdg - gas_cost_usdg

                cand_res["status"] = "QUOTED"
                cand_res["optimal_size_usdg"] = optimal_size_usdg
                # R15-DETAILS: amt_in_raw is the exact integer amount (in
                # tok_quote's native units) already passed into the on-chain
                # quoter for this episode -- persisting it verbatim (not the
                # lossy USD-converted optimal_size_usdg) lets downstream
                # execution-replay tooling reproduce the ORIGINAL quoted size
                # for every quote_type, USDG/USDC/WETH alike, with no new RPC.
                cand_res["amount_in_raw"] = amt_in_raw
                cand_res["direction"] = dir_code
                cand_res["leg1_out_raw"] = "0x" + hex(leg1_out)[2:].zfill(64)
                cand_res["leg2_out_raw"] = "0x" + hex(leg2_out)[2:].zfill(64)
                cand_res["gross_profit_usdg"] = round(gross_usdg, 6)
                cand_res["net_profit_usdg"] = round(net_usdg, 6)
                cand_res["is_net_positive"] = (net_usdg > 0)

                # Always counted in the "including V2-inferred" parallel tally.
                net_profits_incl_v2_inferred.append(net_usdg)
                if net_usdg > 0:
                    net_positive_count_incl_v2_inferred += 1

                if fee_verified_this:
                    # A verified V2 fee is as trustworthy as V3/V4 exact — counts in the
                    # main headline tally too.
                    valid_quoted_count += 1
                    net_profits.append(net_usdg)
                    if net_usdg > 0:
                        net_positive_count += 1
                else:
                    v2_unverified_fee_count += 1
                    v2_fee_inferred_quoted_count += 1
            elif not getattr(dec, "is_exact", True):
                # Genuinely unsupported model family (e.g. V4 hook/dynamic-fee pool) —
                # unchanged from before: no trustworthy number exists to report.
                cand_res["status"] = "UNVERIFIED_OR_DOWNGRADED_MODEL"
                cand_res["evidence_level"] = getattr(dec, "evidence_level", "UNSUPPORTED")
                cand_res["model_family_a"] = getattr(dec, "model_family_a", "UNSUPPORTED")
                cand_res["model_family_b"] = getattr(dec, "model_family_b", "UNSUPPORTED")
                cand_res["gross_profit_usdg"] = None
                cand_res["net_profit_usdg"] = None
                cand_res["is_net_positive"] = False
                revert_count += 1
            else:
                # is_exact=True never coincides with a V2 leg (model 2 always forces
                # is_exact=False in RoundtripResultTuple) — this is the pure V3/V4 exact
                # path only.
                cand_res["quoter_revert_data"] = None
                cand_res["quoter_error"] = None
                cand_res["evidence_level"] = getattr(dec, "evidence_level", "V3_EXACT")
                cand_res["model_family_a"] = getattr(dec, "model_family_a", "V3_EXACT")
                cand_res["model_family_b"] = getattr(dec, "model_family_b", "V3_EXACT")

                valid_quoted_count += 1

                amt_in_raw, dir_code, leg1_out, leg2_out, gross_raw = dec
                if quote_type in ("USDG", "USDC"):
                    optimal_size_usdg = amt_in_raw // 10**6
                    gross_usdg = gross_raw / 1e6
                else:  # WETH
                    optimal_size_usdg = round((amt_in_raw / 1e18) * eth_price, 2)
                    gross_usdg = (gross_raw / 1e18) * eth_price

                net_usdg = gross_usdg - gas_cost_usdg
                net_profits.append(net_usdg)
                net_profits_incl_v2_inferred.append(net_usdg)

                cand_res["status"] = "QUOTED"
                cand_res["optimal_size_usdg"] = optimal_size_usdg
                # R15-DETAILS: see identical comment in the V2-inferred-fee
                # branch above -- same amt_in_raw persistence rationale.
                cand_res["amount_in_raw"] = amt_in_raw
                cand_res["direction"] = dir_code
                cand_res["leg1_out_raw"] = "0x" + hex(leg1_out)[2:].zfill(64)
                cand_res["leg2_out_raw"] = "0x" + hex(leg2_out)[2:].zfill(64)
                cand_res["gross_profit_usdg"] = round(gross_usdg, 6)
                cand_res["net_profit_usdg"] = round(net_usdg, 6)
                cand_res["is_net_positive"] = (net_usdg > 0)
                if net_usdg > 0:
                    net_positive_count += 1
                    net_positive_count_incl_v2_inferred += 1

        quoted_results.append(cand_res)
        newly_quoted_count += 1
        if checkpoint_path and (newly_quoted_count % checkpoint_every == 0):
            write_checkpoint_atomic(checkpoint_path, quoted_results)
            print(f"[*] Checkpoint saved: {len(quoted_results)} quotes ({newly_quoted_count} newly quoted) -> {checkpoint_path}")

        if (idx + 1) % 50 == 0 or (idx + 1 == len(sampled_candidates)):
            print(f"[*] Quoted {idx + 1}/{len(sampled_candidates)} samples (Lane CU: {client.lane_cu_consumed})...")

    if checkpoint_path:
        if newly_quoted_count > 0 or not Path(checkpoint_path).exists():
            write_checkpoint_atomic(checkpoint_path, quoted_results)
            print(f"[*] Final checkpoint saved: {len(quoted_results)} quotes -> {checkpoint_path}")

    n_total = len(sampled_candidates)
    valid_quoted_incl_v2_inferred = valid_quoted_count + v2_fee_inferred_quoted_count
    stats = {
        "total_sampled": n_total,
        # --- Verified-only headline numbers (V3_EXACT, V4_EXACT, and V2 with a
        # verified=true fee entry — none exist in config/v2_fee_table.toml today, but
        # the code does not assume that stays true). This is the ONLY tally the overall
        # verdict may use.
        "valid_quoted": valid_quoted_count,
        "quoter_revert": revert_count,
        "v4_unsupported": v4_unsupported_count,
        "v2_unsupported_fee_unknown": v2_unsupported_fee_count,
        "v2_unsupported_transfer_tax": v2_unsupported_tax_count,
        "v2_low_liquidity_exclusions": v2_low_liquidity_exclusions,
        "v2_depth_unpriced_exclusions": v2_depth_unpriced_exclusions,
        "v2_depth_basis_counts": dict(v2_depth_basis_counts),
        "v2_min_depth_usd": v2_min_depth_usd,
        "v2_depth_rule_version": V2_DEPTH_RULE_VERSION,
        # R14-TAXPROBE: excluded by the REAL on-chain probe, separate from
        # v2_unsupported_transfer_tax above (the pre-existing 0-RPC static-registry-flag
        # check). v2_tax_probe_failed_count is tracked separately from a genuinely
        # measured tax (see probe_v2_token_transfer_to_pool's docstring: sent==0 is a
        # failed measurement, never "0% tax").
        "v2_transfer_tax_probe_excluded_count": v2_transfer_tax_probe_excluded_count,
        "v2_tax_probe_failed_count": v2_tax_probe_failed_count,
        "v2_tax_probe_amount": v2_tax_probe_amount,
        "v2_tax_tolerance_bps": v2_tax_tolerance_bps,
        "v2_transfer_tax_exclusions_by_token": v2_tax_exclusions_by_token,
        # R15-TAXV34: same real on-chain probe extended to V3 (recipient=the real pool
        # address) and V4 (recipient=the PoolManager singleton) legs, tracked separately
        # from the V2 counters above so a V3/V4 exclusion is never conflated with a V2
        # one in any report.
        "v3_transfer_tax_probe_excluded_count": v3_transfer_tax_probe_excluded_count,
        "v3_tax_probe_failed_count": v3_tax_probe_failed_count,
        "v3_transfer_tax_exclusions_by_token": v3_tax_exclusions_by_token,
        "v4_transfer_tax_probe_excluded_count": v4_transfer_tax_probe_excluded_count,
        "v4_tax_probe_failed_count": v4_tax_probe_failed_count,
        "v4_transfer_tax_exclusions_by_token": v4_tax_exclusions_by_token,
        "v34_probe_rule_version": TAXV34_PROBE_RULE_VERSION,
        "v2_unverified_fee_quoted": v2_unverified_fee_count,
        "v2_fee_inferred_quoted_count": v2_fee_inferred_quoted_count,
        "net_positive_count": net_positive_count,
        "net_positive_ratio": round(net_positive_count / n_total, 4) if n_total else 0.0,
        "net_positive_percentage": f"{(net_positive_count / n_total * 100):.2f}%" if n_total else "0.00%",
        "net_profit_distribution": compute_distribution(net_profits),
        "resumed_count": len(resumed_lookup),
        "newly_quoted_count": newly_quoted_count,
        # --- Parallel "including V2-inferred" numbers (R14-V2 Requirement B.2: shown
        # side by side with the verified-only numbers above, never merged into them).
        "valid_quoted_incl_v2_inferred": valid_quoted_incl_v2_inferred,
        "net_positive_count_incl_v2_inferred": net_positive_count_incl_v2_inferred,
        "net_positive_ratio_incl_v2_inferred": round(net_positive_count_incl_v2_inferred / n_total, 4) if n_total else 0.0,
        "net_positive_percentage_incl_v2_inferred": f"{(net_positive_count_incl_v2_inferred / n_total * 100):.2f}%" if n_total else "0.00%",
        "net_profit_distribution_incl_v2_inferred": compute_distribution(net_profits_incl_v2_inferred),
    }

    # R15-TAXCACHE: fold real hit/miss/invalidation counts (and an honestly-derived CU
    # savings estimate) into the report. cache_hit_rate's denominator is the number of
    # (token, recipient_kind, recipient) tax-result lookups actually attempted this call
    # (hits + misses) -- when that is 0 (e.g. no V2/V3/V4 leg ever reached the tax probe
    # this call, such as a batch excluded earlier by the depth gate), the rate is
    # reported as None with an explicit DEGENERATE reason rather than a fabricated 0.0 or
    # 1.0, per this task's anti-fabrication requirement that a near-zero denominator be
    # flagged and excluded from any overall verdict, never silently folded in.
    tax_hits = tax_probe_cache_stats["tax_result_cache_hits"]
    tax_misses = tax_probe_cache_stats["tax_result_cache_misses"]
    tax_lookups = tax_hits + tax_misses
    slot_hits = tax_probe_cache_stats["slot_cache_hits"]
    slot_misses = tax_probe_cache_stats["slot_cache_misses"]
    observed_deltas = tax_probe_cache_stats["observed_slot_probe_cu_deltas"]

    if tax_probe_cache is not None:
        for delta in observed_deltas:
            tax_probe_cache_mod.record_observed_slot_probe_cu(tax_probe_cache, delta)

    if tax_lookups == 0:
        cache_hit_rate = None
        cache_hit_rate_status = "DEGENERATE: tax_result_cache_hits + tax_result_cache_misses == 0 (no V2/V3/V4 leg reached the tax probe this call)"
    else:
        cache_hit_rate = round(tax_hits / tax_lookups, 4)
        cache_hit_rate_status = "OK"

    # cu_saved_estimate_cu: for each tax-result hit, the full slot-search + transfer-test
    # cost was avoided; for each slot-only hit (a fresh transfer test still ran), only the
    # slot-search cost was avoided. The transfer-test cost itself is an exact known
    # constant (CU_WEIGHTS["eth_call"], one eth_call -- see tools/alchemy_audit_client.py)
    # never an estimate. The slot-search cost is NOT a constant (probe_storage_slot makes
    # up to ~25 eth_calls, stopping as soon as it finds the slot) -- it is taken from this
    # call's own real observed_slot_probe_cu_deltas average when at least one fresh slot
    # probe happened this call, else from tax_probe_cache's persisted historical average
    # (tools/rh_tax_probe_cache.py's meta.observed_slot_probe_cu_avg, itself built only
    # from real past measurements), else left unmeasured (no estimate fabricated).
    eth_call_cu = 26  # tools/alchemy_audit_client.py CU_WEIGHTS["eth_call"] -- exact, not estimated
    if observed_deltas:
        slot_probe_cu_avg = sum(observed_deltas) / len(observed_deltas)
        slot_probe_cu_avg_source = "this_call_observed"
    elif tax_probe_cache is not None and tax_probe_cache.get("meta", {}).get("observed_slot_probe_cu_avg") is not None:
        slot_probe_cu_avg = tax_probe_cache["meta"]["observed_slot_probe_cu_avg"]
        slot_probe_cu_avg_source = "persistent_cache_historical_average"
    else:
        slot_probe_cu_avg = None
        slot_probe_cu_avg_source = "UNMEASURED: no fresh slot probe observed this call or in cache history"

    if slot_probe_cu_avg is None:
        cu_saved_estimate_cu = None
        cu_saved_estimate_status = "UNMEASURED: no real slot-probe CU cost observed yet this call or in cache history"
    else:
        cu_saved_estimate_cu = round(tax_hits * (slot_probe_cu_avg + eth_call_cu) + slot_hits * slot_probe_cu_avg, 2)
        cu_saved_estimate_status = "OK"

    stats["tax_probe_cache_stats"] = {
        "tax_result_cache_hits": tax_hits,
        "tax_result_cache_misses": tax_misses,
        "slot_cache_hits": slot_hits,
        "slot_cache_misses": slot_misses,
        "slot_cache_invalidations": tax_probe_cache_stats["slot_cache_invalidations"],
        "cache_hit_rate": cache_hit_rate,
        "cache_hit_rate_status": cache_hit_rate_status,
        "cu_saved_estimate_cu": cu_saved_estimate_cu,
        "cu_saved_estimate_status": cu_saved_estimate_status,
        "slot_probe_cu_avg_used": slot_probe_cu_avg,
        "slot_probe_cu_avg_source": slot_probe_cu_avg_source,
        "eth_call_cu_weight": eth_call_cu,
        "tax_probe_cache_enabled": tax_probe_cache is not None,
    }

    return quoted_results, stats


def compute_neyman_stratified_extrapolation(
    integrity_file: Path,
    strata_meta: List[Dict[str, Any]],
    quoted_results: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """
    Computes rigorous Neyman-style stratified daily upper bound adhering to R13-H3 rules:
    - Strata: Tail (top 500, factor = 1.0) + Body deciles (10 bins, factor = N_k / 30).
    - Formula: sum_i [ sum(pos_net_profit_i) * (N_i / n_i) ] * (24.0 / coverage_hours).
    - Isolates tail metrics explicitly.
    """
    with open(integrity_file, "r", encoding="utf-8") as f:
        integrity_data = json.load(f)

    covered_blocks = int(integrity_data.get("total_covered_blocks", 461958))
    block_time_sec = 0.1  # Robinhood Chain: 10 blocks / sec
    coverage_hours = (covered_blocks * block_time_sec) / 3600.0
    daily_scaling = 24.0 / coverage_hours if coverage_hours > 0 else 0.0

    by_stratum_quotes: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for qr in quoted_results:
        s_name = qr.get("stratum", "tail")
        by_stratum_quotes[s_name].append(qr)

    strata_breakdown = []
    daily_upper_bound_usdg = 0.0

    tail_positive_count = 0
    tail_positive_sum_usdg = 0.0
    tail_daily_contrib_usdg = 0.0

    for sm in strata_meta:
        s_name = sm["stratum"]
        N_i = sm["total_episodes_N_i"]
        n_i = sm["sampled_episodes_n_i"]
        extrap_ratio = sm["extrapolation_factor"]

        quotes_i = by_stratum_quotes.get(s_name, [])
        pos_samples = [q for q in quotes_i if q.get("net_profit_usdg") is not None and q["net_profit_usdg"] > 0]
        n_pos_i = len(pos_samples)
        S_i = sum(q["net_profit_usdg"] for q in pos_samples)

        daily_contrib = S_i * extrap_ratio * daily_scaling
        daily_upper_bound_usdg += daily_contrib

        if s_name == "tail":
            tail_positive_count = n_pos_i
            tail_positive_sum_usdg = S_i
            tail_daily_contrib_usdg = daily_contrib

        strata_breakdown.append({
            "stratum": s_name,
            "stratum_name": sm.get("stratum_name", s_name),
            "total_episodes_N_i": N_i,
            "sampled_episodes_n_i": n_i,
            "net_positive_samples": n_pos_i,
            "sample_positive_profit_sum_usdg": round(S_i, 6),
            "extrapolation_ratio": round(extrap_ratio, 4),
            "daily_scaling_factor": round(daily_scaling, 4),
            "daily_contribution_usdg": round(daily_contrib, 4),
            "min_peak_excess_bps": sm.get("min_peak_excess_bps"),
            "max_peak_excess_bps": sm.get("max_peak_excess_bps"),
            "status": "VALID",
        })

    return {
        "formula": "daily_upper_bound = sum_{i in STRATA} [ sum(pos_net_profit_i) * (N_i / n_i) ] * (24.0 / coverage_hours)",
        "stratification_method": "Neyman-style by peak_excess_bps: Tail (top 500, factor=1.0) + Body Deciles (10 bins, factor=N_i/30)",
        "total_covered_blocks": covered_blocks,
        "block_time_sec": block_time_sec,
        "coverage_hours": round(coverage_hours, 4),
        "daily_scaling_factor": round(daily_scaling, 4),
        "total_strata_count": len(strata_breakdown),
        "daily_upper_bound_usdg": round(daily_upper_bound_usdg, 2),
        "tail_stratum_summary": {
            "total_tail_episodes": strata_meta[0]["total_episodes_N_i"] if strata_meta else 0,
            "sampled_tail_episodes": strata_meta[0]["sampled_episodes_n_i"] if strata_meta else 0,
            "tail_net_positive_count": tail_positive_count,
            "tail_positive_profit_sum_usdg": round(tail_positive_sum_usdg, 6),
            "tail_daily_contribution_usdg": round(tail_daily_contrib_usdg, 2),
        },
        "strata_breakdown": strata_breakdown,
    }


# Backward-compatible wrapper for compute_stratified_extrapolation
def compute_stratified_extrapolation(
    integrity_file: Path,
    all_episodes: Any,
    quoted_results: List[Dict[str, Any]],
) -> Dict[str, Any]:
    with open(integrity_file, "r", encoding="utf-8") as f:
        integrity_data = json.load(f)

    covered_blocks = int(integrity_data.get("total_covered_blocks", 461958))
    block_time_sec = 0.1
    coverage_hours = (covered_blocks * block_time_sec) / 3600.0
    daily_scaling = 24.0 / coverage_hours if coverage_hours > 0 else 0.0

    if isinstance(all_episodes, dict):
        layer_total_counts = {k: len(v) for k, v in all_episodes.items()}
    else:
        layer_total_counts = Counter(ep["pair"] for ep in all_episodes)
    layer_samples: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for qr in quoted_results:
        layer_samples[qr.get("pair", "UNKNOWN")].append(qr)

    all_layers = sorted(set(layer_total_counts.keys()) | set(layer_samples.keys()))
    layer_breakdown = []
    daily_upper_bound_usdg = 0.0
    degenerate_potential_usdg = 0.0
    valid_layers_count = 0
    degenerate_layers_count = 0

    for layer in all_layers:
        N_i = layer_total_counts.get(layer, 0)
        samples_i = layer_samples.get(layer, [])
        n_i = len(samples_i)

        pos_samples = [s for s in samples_i if s.get("net_profit_usdg") is not None and s["net_profit_usdg"] > 0]
        n_pos_i = len(pos_samples)
        S_i = sum(s["net_profit_usdg"] for s in pos_samples)

        extrap_ratio = (N_i / n_i) if n_i > 0 else 0.0
        daily_contrib = S_i * extrap_ratio * daily_scaling

        is_degenerate = (n_i < 3)
        if is_degenerate:
            status = "DEGENERATE"
            degenerate_layers_count += 1
            degenerate_potential_usdg += daily_contrib
        else:
            status = "VALID"
            valid_layers_count += 1
            daily_upper_bound_usdg += daily_contrib

        layer_breakdown.append({
            "layer": layer,
            "total_episodes_N_i": N_i,
            "sampled_episodes_n_i": n_i,
            "net_positive_samples": n_pos_i,
            "sample_positive_profit_sum_usdg": round(S_i, 4),
            "extrapolation_ratio": round(extrap_ratio, 4),
            "daily_scaling_factor": round(daily_scaling, 4),
            "daily_contribution_usdg": round(daily_contrib, 2),
            "status": status,
        })

    return {
        "formula": "daily_upper_bound = sum_{i in VALID} [ sum(pos_net_profit_i) * (N_i / n_i) ] * (24.0 / coverage_hours)",
        "degenerate_rule": "Layers with sampled count n_i < 3 are classified DEGENERATE and strictly excluded from daily_upper_bound_usdg",
        "total_covered_blocks": covered_blocks,
        "block_time_sec": block_time_sec,
        "coverage_hours": round(coverage_hours, 4),
        "daily_scaling_factor": round(daily_scaling, 4),
        "total_layers": len(all_layers),
        "valid_layers_count": valid_layers_count,
        "degenerate_layers_count": degenerate_layers_count,
        "daily_upper_bound_usdg": round(daily_upper_bound_usdg, 2),
        "degenerate_potential_usdg": round(degenerate_potential_usdg, 2),
        "stratified_layer_breakdown": layer_breakdown,
    }


def run_full_radar(
    raw_dir: Path = DEFAULT_RAW_DIR,
    output_report: Path = OUTPUT_REPORT,
    registry_file: Path = REGISTRY_FILE,
    integrity_file: Path = INTEGRITY_FILE,
    incumbent_file: Optional[Path] = None,
    quoter_sol_file: Path = QUOTER_SOL_FILE,
    tail_count: int = 500,
    body_strata_count: int = 10,
    samples_per_stratum: int = 30,
    random_seed: int = 42,
    max_freshness_blocks: int = 50,
    checkpoint_every: int = 100,
    resume_partial: Optional[Path] = None,
    client: Optional[AlchemyAuditClient] = None,
    v2_min_depth_usd: float = V2_MIN_DEPTH_USD_DEFAULT,
    max_excess_bps: float = MAX_EXCESS_BPS_DEFAULT,
    v2_tax_probe_amount: int = V2_TAX_PROBE_AMOUNT_DEFAULT,
    v2_tax_tolerance_bps: float = V2_TRANSFER_TAX_TOLERANCE_BPS_DEFAULT,
    min_pool_usd_volume: float = MIN_POOL_USD_VOLUME_DEFAULT,
    liquidity_state_file: Optional[Path] = None,
    tax_probe_cache_file: Optional[Path] = None,
    tax_result_ttl_seconds: float = tax_probe_cache_mod.DEFAULT_TAX_RESULT_TTL_SECONDS,
) -> Dict[str, Any]:
    """Main pipeline execution for R13-H3 Full Market Opportunity Radar.

    R15-TAXCACHE: tax_probe_cache_file (None by default -- opt-in, so existing callers/
    tests that never pass it keep the pre-R15-TAXCACHE fresh-every-run behavior exactly)
    points at a tools/rh_tax_probe_cache.py persistent cache file. When set, it is loaded
    once before precision quoting, threaded into execute_precision_quotes() so every
    candidate in this batch shares it, and saved back to disk (atomically) once quoting
    finishes -- a save failure is recorded in tax_probe_cache_write_status, never allowed
    to crash an otherwise-successful run, mirroring cu_ledger_write_status's existing
    pattern in tools/rh_radar_hourly.py.
    """
    print("=" * 70)
    print("  ATS R13-H3: Full Market Opportunity Radar (Neyman Tail Stratification)")
    print("=" * 70)

    # 1. Preflight check: strictly validates all inputs before any RPC or expensive work
    preflight_meta = preflight_check(
        registry_file=registry_file,
        integrity_file=integrity_file,
        quoter_sol_file=quoter_sol_file,
        raw_dir=raw_dir,
        incumbent_file=incumbent_file,
        resume_partial=resume_partial,
    )

    # 2. Checkpoint configuration & resume
    checkpoint_path = Path(f"{output_report}.partial.jsonl")
    resumed_lookup: Dict[str, Dict[str, Any]] = {}
    if resume_partial:
        resumed_lookup = load_resume_partial(resume_partial)
        print(f"[*] Resumed {len(resumed_lookup)} previously quoted episodes from {resume_partial}")

    # 3. Load incumbent median gas if used
    median_gas_used = 474834
    incumbent_status = "NOT_PROVIDED"
    if incumbent_file and Path(incumbent_file).exists():
        try:
            with open(incumbent_file, "r", encoding="utf-8") as f:
                inc_data = json.load(f)
                m = inc_data.get("summary", {}).get("median_gas_used")
                if m and int(m) > 0:
                    median_gas_used = int(m)
                    incumbent_status = "LOADED_FROM_INCUMBENT_FILE"
        except Exception as e:
            incumbent_status = f"DEGRADED: error reading incumbent_file: {e}"
    else:
        incumbent_status = "DEGRADED: No incumbent file specified; using default median gas"

    # 4. Load registry
    with open(registry_file, "r", encoding="utf-8") as f:
        reg_doc = json.load(f)

    resolved_pools = {
        p.lower(): m for p, m in reg_doc.get("pools", {}).items() if m.get("status") == "RESOLVED"
    }
    total_swaps = reg_doc.get("total_swap_events", 0)
    resolvable_swaps = reg_doc.get("resolvable_swap_events", 0)
    coverage_pct = reg_doc.get("coverage_percentage", "0.00%")
    venue_breakdown = reg_doc.get("venue_breakdown", {})
    v4_summary = reg_doc.get("v4_resolution_summary", {})

    # 5. Scan genuine candidate episodes with freshness <= N
    episodes, raw_candidate_ticks, stale_counterparty_ticks, duration_dist, pair_episode_counts = scan_episodes(
        raw_dir=raw_dir,
        registry_file=registry_file,
        max_freshness_blocks=max_freshness_blocks,
    )
    dedup_ratio = (raw_candidate_ticks / len(episodes)) if episodes else 1.0

    gap_bps_list = [ep["gap_bps"] for ep in episodes]
    excess_bps_list = [ep["excess_bps"] for ep in episodes]
    peak_excess_bps_list = [ep["peak_excess_bps"] for ep in episodes]

    gap_dist = compute_distribution(gap_bps_list)
    excess_dist = compute_distribution(excess_bps_list)
    peak_excess_dist = compute_distribution(peak_excess_bps_list)

    # 5b. R14-EXCAP: exclude implausible-peak_excess episodes from the sampling
    # population BEFORE stratified sampling (not after) — see
    # filter_implausible_excess_episodes()/MAX_EXCESS_BPS_DEFAULT for why. The
    # episode_summary distributions above (gap/excess/peak_excess) intentionally still
    # reflect the FULL unfiltered market scan for coverage transparency; only the
    # population handed to stratified_sample_neyman below is filtered.
    episodes_for_sampling, excess_exclusion_report = filter_implausible_excess_episodes(
        episodes, max_excess_bps=max_excess_bps,
    )
    print(
        f"[*] Implausible-excess filter: excluded {excess_exclusion_report['excluded_implausible_excess_count']} "
        f"episode(s) with peak_excess_bps > {max_excess_bps:,.2f} "
        f"({excess_exclusion_report['total_before_exclusion']} -> {excess_exclusion_report['total_after_exclusion']})."
    )

    # 5c. R14-LIQSCAN: exclude low-liquidity episodes from the sampling population
    # BEFORE stratified sampling too -- applied to the ALREADY excess-filtered
    # population from 5b (both filters narrow the same pre-sampling population, counted
    # separately from each other; see filter_low_liquidity_episodes()/
    # MIN_POOL_USD_VOLUME_DEFAULT for why). Liquidity state is a one-shot, full-raw_dir
    # computation for this run (see compute_liquidity_state_for_scan) -- not dependent
    # on the resident hourly runner's own incremental state file, though
    # --liquidity-state optionally seeds/updates one for reuse across runs.
    liquidity_state = compute_liquidity_state_for_scan(
        raw_dir=raw_dir,
        resolved_pools=resolved_pools,
        liquidity_state_file=liquidity_state_file,
    )
    episodes_for_sampling, liquidity_exclusion_report = filter_low_liquidity_episodes(
        episodes_for_sampling, liquidity_state, min_pool_usd_volume=min_pool_usd_volume,
    )
    print(
        f"[*] Low-liquidity filter: excluded {liquidity_exclusion_report['excluded_low_liquidity_count']} "
        f"episode(s) with min_pool_usd_volume < {min_pool_usd_volume:,.2f} "
        f"({liquidity_exclusion_report['total_before_exclusion']} -> {liquidity_exclusion_report['total_after_exclusion']})."
    )

    # 6. Neyman-style stratified sampling by peak_excess_bps
    sampled_candidates, strata_meta = stratified_sample_neyman(
        episodes_for_sampling,
        tail_count=tail_count,
        body_strata_count=body_strata_count,
        samples_per_stratum=samples_per_stratum,
        random_seed=random_seed,
    )
    print(f"[*] Neyman Stratified Sampling complete: {len(sampled_candidates)} samples across {len(strata_meta)} strata (Tail: {tail_count}, Body: {len(sampled_candidates) - tail_count}).")

    # 6b. Resume-consistency guard: the sampling/seed fingerprint MUST match the run that
    # produced resume_partial, or we refuse to resume (avoids silently mixing two sample sets).
    # This runs strictly before any RPC (execute_precision_quotes) below.
    current_sampling_meta = compute_sampling_fingerprint(
        sampled_candidates,
        tail_count=tail_count,
        body_strata_count=body_strata_count,
        samples_per_stratum=samples_per_stratum,
        random_seed=random_seed,
        max_freshness_blocks=max_freshness_blocks,
        max_excess_bps=max_excess_bps,
        min_pool_usd_volume=min_pool_usd_volume,
        quote_params={
            "v2_min_depth_usd": v2_min_depth_usd,
            "v2_depth_rule_version": V2_DEPTH_RULE_VERSION,
            "v2_tax_probe_amount": v2_tax_probe_amount,
            "v2_tax_tolerance_bps": v2_tax_tolerance_bps,
            "v2_tax_probe_rule_version": V2_TAX_PROBE_RULE_VERSION,
            # R15-TAXV34: V3/V4 legs reuse v2_tax_probe_amount/v2_tax_tolerance_bps
            # (already fingerprinted above) as their own probe amount/tolerance -- only
            # the probe RULE VERSION needs its own fingerprint field, so a partial
            # checkpoint written before the V3/V4 extension shipped is refused on resume
            # (it lacks this field entirely, which the fingerprint comparison already
            # treats as a mismatch, mirroring V2_TAX_PROBE_RULE_VERSION's own precedent).
            "taxv34_probe_rule_version": TAXV34_PROBE_RULE_VERSION,
        },
    )
    if resume_partial:
        validate_resume_consistency(resume_partial, current_sampling_meta)
        print(f"[*] Resume consistency verified: sampling/seed fingerprint matches {resume_partial}.")
    write_sampling_meta(checkpoint_path, current_sampling_meta)

    # 7. Precision quoting
    if client is None:
        client = AlchemyAuditClient()
    tax_probe_cache_obj = None
    if tax_probe_cache_file is not None:
        tax_probe_cache_obj = tax_probe_cache_mod.load_cache(Path(tax_probe_cache_file))

    quoted_results, quote_stats = execute_precision_quotes(
        client=client,
        sampled_candidates=sampled_candidates,
        resolved_pools=resolved_pools,
        median_gas_used=median_gas_used,
        checkpoint_every=checkpoint_every,
        checkpoint_path=checkpoint_path,
        resumed_lookup=resumed_lookup,
        quoter_sol_file=quoter_sol_file,
        v2_min_depth_usd=v2_min_depth_usd,
        v2_tax_probe_amount=v2_tax_probe_amount,
        v2_tax_tolerance_bps=v2_tax_tolerance_bps,
        tax_probe_cache=tax_probe_cache_obj,
        tax_result_ttl_seconds=tax_result_ttl_seconds,
    )

    tax_probe_cache_write_status = "SKIPPED_NOT_CONFIGURED"
    if tax_probe_cache_file is not None:
        try:
            tax_probe_cache_mod.save_cache_atomic(tax_probe_cache_obj, Path(tax_probe_cache_file))
            tax_probe_cache_write_status = "OK"
        except Exception as e:
            tax_probe_cache_write_status = f"ERROR: {e}"

    # 8. Persist quote details BEFORE extrapolation (so quotes are NEVER lost even on unhandled crash)
    valid_samples = [qr for qr in quoted_results if qr.get("status") == "QUOTED"][:3]
    audit_samples = []
    for s in valid_samples:
        audit_samples.append({
            "episode_id": s.get("episode_id"),
            "open_block": s.get("open_block"),
            "block_hash": s.get("block_hash"),
            "pair": s.get("pair"),
            "stratum": s.get("stratum"),
            "peak_excess_bps": s.get("peak_excess_bps"),
            "optimal_trade_size_usdg": s.get("optimal_size_usdg"),
            "gross_profit_usdg": s.get("gross_profit_usdg"),
            "gas_cost_usdg": s.get("gas_cost_usdg"),
            "net_profit_usdg": s.get("net_profit_usdg"),
            "raw_leg1_out": s.get("leg1_out_raw"),
            "raw_leg2_out": s.get("leg2_out_raw"),
        })

    initial_report_data = {
        "schema_version": "ats-radar-full-coverage/1.2",
        "generated_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "status": "QUOTING_FINISHED_EXTRAPOLATION_PENDING",
        "extrapolation_status": "PENDING",
        "extrapolation_error": None,
        "conclusion": "Quoting complete; extrapolation pending.",
        "market_coverage": {
            "total_swap_events": total_swaps,
            "resolvable_swap_events": resolvable_swaps,
            "coverage_rate": reg_doc.get("coverage_rate", 0.0),
            "coverage_percentage": coverage_pct,
            "venue_breakdown": venue_breakdown,
            "v4_resolution_summary": v4_summary,
        },
        "episode_summary": {
            "raw_candidate_ticks_before_dedup": raw_candidate_ticks,
            "total_episodes_after_dedup": len(episodes),
            "deduplication_compression_ratio": round(dedup_ratio, 2),
            "stale_counterparty_ticks_filtered": stale_counterparty_ticks,
            "max_freshness_blocks": max_freshness_blocks,
            "gap_bps_distribution": gap_dist,
            "excess_bps_distribution": excess_dist,
            "peak_excess_bps_distribution": peak_excess_dist,
            "episode_duration_blocks_distribution": duration_dist,
            "total_pairs_with_episodes": len(pair_episode_counts),
        },
        "implausible_excess_exclusion": excess_exclusion_report,
        "low_liquidity_exclusion": liquidity_exclusion_report,
        "incumbent_baseline_status": incumbent_status,
        "preflight_degraded_inputs": preflight_meta.get("degraded_inputs", []),
        "precision_quoting_results": quote_stats,
        "neyman_stratified_extrapolation_summary": None,
        "tail_stratum_metrics": None,
        "strata_breakdown_table": [],
        "audit_verification_samples": audit_samples,
        "rpc_cu_consumed_by_lane": client.lane_cu_consumed,
        "tax_probe_cache_write_status": tax_probe_cache_write_status,
        "sampled_episodes": quoted_results,
    }
    output_report.parent.mkdir(parents=True, exist_ok=True)
    with open(output_report, "w", encoding="utf-8") as f:
        json.dump(initial_report_data, f, indent=2)

    # 9. Neyman stratified extrapolation (protected against any exception)
    extrapolation_results = None
    extrapolation_status = "SUCCESS"
    extrapolation_error = None
    try:
        extrapolation_results = compute_neyman_stratified_extrapolation(
            integrity_file=integrity_file,
            strata_meta=strata_meta,
            quoted_results=quoted_results,
        )
    except Exception as e:
        extrapolation_status = "FAILED"
        extrapolation_error = f"{type(e).__name__}: {str(e)}"
        print(f"[!] Warning: Neyman stratified extrapolation failed ({extrapolation_error}). Quote details safely written to disk.")

    net_pos_pct = quote_stats["net_positive_percentage"]
    n_pos = quote_stats["net_positive_count"]
    n_total = quote_stats["total_sampled"]
    v4_unsupported = quote_stats["v4_unsupported"]

    # R14-V2: V2-specific counters, kept strictly separate from the verified-only
    # verdict above. n_pos/net_pos_pct/n_total (used in verdict_str) never include
    # V2_FEE_INFERRED quotes — this clause reports them side by side, assembled from
    # the actual stats dict so it tracks the real numbers rather than a fixed claim.
    # Computed unconditionally (independent of extrapolation_status) so it is available
    # in the extrapolation-failure verdict branch too.
    v2_fee_unknown = quote_stats["v2_unsupported_fee_unknown"]
    v2_transfer_tax = quote_stats["v2_unsupported_transfer_tax"]
    v2_low_liq = quote_stats["v2_low_liquidity_exclusions"]
    v2_depth_unpriced = quote_stats["v2_depth_unpriced_exclusions"]
    v2_min_depth = quote_stats["v2_min_depth_usd"]
    v2_depth_basis = quote_stats["v2_depth_basis_counts"]
    v2_basis_both = v2_depth_basis.get("BOTH_SIDES", 0)
    v2_basis_one = v2_depth_basis.get("ONE_SIDE_PRICED", 0)
    v2_inferred_n = quote_stats["v2_fee_inferred_quoted_count"]
    n_pos_incl_v2 = quote_stats["net_positive_count_incl_v2_inferred"]
    n_valid_incl_v2 = quote_stats["valid_quoted_incl_v2_inferred"]
    net_pos_pct_incl_v2 = quote_stats["net_positive_percentage_incl_v2_inferred"]
    # R14-TAXPROBE
    v2_tax_probe_excluded = quote_stats["v2_transfer_tax_probe_excluded_count"]
    v2_tax_probe_failed = quote_stats["v2_tax_probe_failed_count"]
    v2_tax_by_token = quote_stats["v2_transfer_tax_exclusions_by_token"]
    v2_tax_tolerance = quote_stats["v2_tax_tolerance_bps"]
    v2_tax_token_summary = "; ".join(
        f"{tok}: {info['excluded_count']} 组排除"
        + (f"（样本税率 {[s['deficit_bps'] for s in info['samples']]} bps）" if info["samples"] else "")
        + (f"，{info['probe_failed_count']} 组测量失败" if info["probe_failed_count"] else "")
        for tok, info in v2_tax_by_token.items()
    ) if v2_tax_by_token else "无"
    v2_clause = (
        f"V2 池：{v2_fee_unknown} 组 UNSUPPORTED_V2_FEE_UNKNOWN、{v2_transfer_tax} 组 UNSUPPORTED_V2_TRANSFER_TAX（静态标记）、"
        f"{v2_low_liq} 组深度 < ${v2_min_depth:,.2f} 被 UNSUPPORTED_V2_LOW_LIQUIDITY 排除"
        f"（深度定价口径：{v2_basis_both} 组两侧均可定价取 min、{v2_basis_one} 组仅单侧可定价、"
        f"含通过深度门槛的候选在内）、"
        f"{v2_depth_unpriced} 组因两侧均无法折算 USD 深度被 UNSUPPORTED_V2_DEPTH_UNPRICED 排除；"
        f"实测转账税探测（容差 {v2_tax_tolerance:.4f} bps）：{v2_tax_probe_excluded} 组因实测到账比例不足排除、"
        f"{v2_tax_probe_failed} 组因探测失败（sent=0 等无效测量）保守排除，按代币汇总：{v2_tax_token_summary}；"
        f"另有 {v2_inferred_n} 组以推断费率（evidence_level=V2_FEE_INFERRED）完成报价，未计入上方已验证净正率；"
        f"若并入 V2 推断报价，净正率为 {net_pos_pct_incl_v2}（{n_pos_incl_v2}/{n_total}，已验证+推断共 {n_valid_incl_v2} 组可报价）。"
    )

    # R14-EXCAP: implausible-excess exclusion clause, assembled from
    # excess_exclusion_report (computed before stratified sampling) so it tracks the
    # actual run's numbers rather than a fixed claim about what the cap achieved.
    excap_n_before = excess_exclusion_report["total_before_exclusion"]
    excap_n_after = excess_exclusion_report["total_after_exclusion"]
    excap_excluded_n = excess_exclusion_report["excluded_implausible_excess_count"]
    excap_cap = excess_exclusion_report["max_excess_bps"]
    excap_dist = excess_exclusion_report["excluded_peak_excess_bps_distribution"]
    if excap_excluded_n > 0:
        excap_clause = (
            f"抽样前按 max_excess_bps={excap_cap:,.2f} 排除 {excap_excluded_n} 个隐含超额幅度过高的 episode"
            f"（排除前总体 N={excap_n_before}，排除后 N={excap_n_after}；被排除样本 peak_excess_bps "
            f"p10={excap_dist['p10']}、p50={excap_dist['p50']}、max={excap_dist['max']}）；"
            f"Neyman 外推所用总体为排除后的 N={excap_n_after}。"
        )
    else:
        excap_clause = (
            f"抽样前按 max_excess_bps={excap_cap:,.2f} 排除 0 个 episode（总体 N={excap_n_before} 保持不变）；"
            f"该门槛在本次运行中未产生任何排除，标记为 DEGENERATE（排除分布无样本，不参与总判）。"
        )

    # R14-LIQSCAN: low-liquidity exclusion clause, assembled from
    # liquidity_exclusion_report (computed before stratified sampling, on the ALREADY
    # excess-filtered population) so it tracks the actual run's numbers rather than a
    # fixed claim about what the threshold achieved.
    liq_n_before = liquidity_exclusion_report["total_before_exclusion"]
    liq_n_after = liquidity_exclusion_report["total_after_exclusion"]
    liq_excluded_n = liquidity_exclusion_report["excluded_low_liquidity_count"]
    liq_threshold = liquidity_exclusion_report["min_pool_usd_volume"]
    liq_dist = liquidity_exclusion_report["excluded_peak_excess_bps_distribution"]
    if liq_excluded_n > 0:
        liq_clause = (
            f"（在此之上）再按 min_pool_usd_volume={liq_threshold:,.2f} 排除 {liq_excluded_n} 个弱侧池成交额过低的 episode"
            f"（排除前 N={liq_n_before}，排除后 N={liq_n_after}；被排除样本 peak_excess_bps "
            f"p10={liq_dist['p10']}、p50={liq_dist['p50']}、max={liq_dist['max']}）；"
            f"Neyman 外推所用总体为两道过滤后的 N={liq_n_after}。"
        )
    else:
        liq_clause = (
            f"（在此之上）再按 min_pool_usd_volume={liq_threshold:,.2f} 排除 0 个 episode（总体 N={liq_n_before} 保持不变）；"
            f"该门槛在本次运行中未产生任何排除，标记为 DEGENERATE（排除分布无样本，不参与总判）。"
        )

    if extrapolation_status == "SUCCESS" and extrapolation_results is not None:
        daily_ub = extrapolation_results["daily_upper_bound_usdg"]
        tail_sum = extrapolation_results["tail_stratum_summary"]
        tail_pos_count = tail_sum["tail_net_positive_count"]
        tail_pos_profit = tail_sum["tail_positive_profit_sum_usdg"]
        tail_daily_contrib = tail_sum["tail_daily_contribution_usdg"]

        if n_pos > 0:
            verdict_str = (
                f"RH 全市场可定价池覆盖率 {coverage_pct}（含 V4 真实解析）；"
                f"全市场共识别 {len(episodes)} 个错位 episode（原始候选 {raw_candidate_ticks} 个，去重压缩比 {dedup_ratio:.2f}x，排除 {stale_counterparty_ticks} 个过期交易对手）；"
                f"按峰值超额幅度分层精确报价 {n_total} 组，净正率为 {net_pos_pct}（{n_pos}/{n_total}，另有 {v4_unsupported} 组 V4 池标记为 V4_QUOTE_UNSUPPORTED）；"
                f"尾层 {tail_count} 个候选全部精确报价，其中净正 {tail_pos_count} 个，样本正净利和 {tail_pos_profit:.4f} USDG（贡献日上界 {tail_daily_contrib:.2f} USDG）；"
                f"按 Neyman 分层加权外推后估算每日可捕获净利理论上界为 {daily_ub:.2f} USDG。 {v2_clause} {excap_clause} {liq_clause}"
            )
        else:
            verdict_str = (
                f"RH 全市场可定价池覆盖率 {coverage_pct}（含 V4 真实解析）；"
                f"全市场共识别 {len(episodes)} 个错位 episode（原始候选 {raw_candidate_ticks} 个，去重压缩比 {dedup_ratio:.2f}x，排除 {stale_counterparty_ticks} 个过期交易对手）；"
                f"按峰值超额幅度分层精确报价 {n_total} 组，净正率为 0.00%（0/{n_total}，另有 {v4_unsupported} 组 V4 池标记为 V4_QUOTE_UNSUPPORTED）；"
                f"尾层 {tail_count} 个候选全部精确报价，净正数为 0（正净利和 0.00 USDG，贡献 0.00 USDG）；"
                f"全市场扣除 gas 后未观测到可持续的正净利原子套利空间（日上界 0.00 USDG）。 {v2_clause} {excap_clause} {liq_clause}"
            )
    else:
        daily_ub = None
        tail_sum = None
        verdict_str = (
            f"RH 全市场可定价池覆盖率 {coverage_pct}；"
            f"全市场共识别 {len(episodes)} 个错位 episode（原始候选 {raw_candidate_ticks} 个，去重压缩比 {dedup_ratio:.2f}x，排除 {stale_counterparty_ticks} 个过期交易对手）；"
            f"按峰值超额幅度分层精确报价 {n_total} 组，净正率为 {net_pos_pct}（{n_pos}/{n_total}，另有 {v4_unsupported} 组 V4 池标记为 V4_QUOTE_UNSUPPORTED）；"
            f"外推计算异常（{extrapolation_error}），外推状态记录为 FAILED，理论日上界无法折算，原因是外推异常；"
            f"全部 {len(quoted_results)} 条精确报价明细已安全落盘。 {v2_clause} {excap_clause} {liq_clause}"
        )

    final_report_data = {
        "schema_version": "ats-radar-full-coverage/1.2",
        "generated_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "status": "COMPUTED_OFFLINE_AND_ONCHAIN" if extrapolation_status == "SUCCESS" else "PARTIAL_EXTRAPOLATION_FAILED",
        "extrapolation_status": extrapolation_status,
        "extrapolation_error": extrapolation_error,
        "conclusion": verdict_str,
        "market_coverage": {
            "total_swap_events": total_swaps,
            "resolvable_swap_events": resolvable_swaps,
            "coverage_rate": reg_doc.get("coverage_rate", 0.0),
            "coverage_percentage": coverage_pct,
            "venue_breakdown": venue_breakdown,
            "v4_resolution_summary": v4_summary,
        },
        "episode_summary": {
            "raw_candidate_ticks_before_dedup": raw_candidate_ticks,
            "total_episodes_after_dedup": len(episodes),
            "deduplication_compression_ratio": round(dedup_ratio, 2),
            "stale_counterparty_ticks_filtered": stale_counterparty_ticks,
            "max_freshness_blocks": max_freshness_blocks,
            "gap_bps_distribution": gap_dist,
            "excess_bps_distribution": excess_dist,
            "peak_excess_bps_distribution": peak_excess_dist,
            "episode_duration_blocks_distribution": duration_dist,
            "total_pairs_with_episodes": len(pair_episode_counts),
        },
        "implausible_excess_exclusion": excess_exclusion_report,
        "low_liquidity_exclusion": liquidity_exclusion_report,
        "incumbent_baseline_status": incumbent_status,
        "preflight_degraded_inputs": preflight_meta.get("degraded_inputs", []),
        "precision_quoting_results": quote_stats,
        "neyman_stratified_extrapolation_summary": extrapolation_results,
        "tail_stratum_metrics": tail_sum,
        "strata_breakdown_table": extrapolation_results["strata_breakdown"] if extrapolation_results else [],
        "audit_verification_samples": audit_samples,
        "rpc_cu_consumed_by_lane": client.lane_cu_consumed,
        "tax_probe_cache_write_status": tax_probe_cache_write_status,
        "sampled_episodes": quoted_results,
    }

    with open(output_report, "w", encoding="utf-8") as f:
        json.dump(final_report_data, f, indent=2)

    print(f"[✓] Full coverage radar report written to {output_report} (partial kept at {checkpoint_path})")
    print(f"[*] Conclusion: {verdict_str}")
    return final_report_data


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Full Market Opportunity Radar Pipeline (R13-H3)")
    parser.add_argument("--raw-dir", type=Path, default=DEFAULT_RAW_DIR)
    parser.add_argument("--output", type=Path, default=OUTPUT_REPORT)
    parser.add_argument("--registry-file", type=Path, default=REGISTRY_FILE)
    parser.add_argument("--integrity-file", type=Path, default=INTEGRITY_FILE)
    parser.add_argument("--incumbent-file", type=Path, default=None)
    parser.add_argument("--quoter-sol-file", type=Path, default=QUOTER_SOL_FILE)
    parser.add_argument("--tail", type=int, default=500)
    parser.add_argument("--body-strata", type=int, default=10)
    parser.add_argument("--samples-per-stratum", type=int, default=30)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--max-freshness", type=int, default=50)
    parser.add_argument("--checkpoint-every", type=int, default=100)
    parser.add_argument("--resume-partial", type=Path, default=None)
    parser.add_argument("--v2-min-depth-usd", type=float, default=V2_MIN_DEPTH_USD_DEFAULT,
                         help="Minimum one-sided USD depth (from block reserves) a V2 pool leg must "
                              "clear before it is quoted (R14-V2). Folded into the sampling/resume "
                              "fingerprint as a quote_params field: resuming with a different value "
                              "than the run that produced --resume-partial is refused.")
    parser.add_argument("--max-excess-bps", type=float, default=MAX_EXCESS_BPS_DEFAULT,
                         help="Upper bound on peak_excess_bps an episode may carry before it is excluded "
                              "from the sampling population entirely, BEFORE stratified sampling (R14-EXCAP; "
                              "see MAX_EXCESS_BPS_DEFAULT's docstring in tools/radar_full_scanner.py for the "
                              "empirical provenance of the default). Folded into the sampling/resume "
                              "fingerprint as a top-level field (it changes which episodes are sampled): "
                              "resuming with a different value than the run that produced --resume-partial "
                              "is refused.")
    parser.add_argument("--v2-tax-probe-amount", type=int, default=V2_TAX_PROBE_AMOUNT_DEFAULT,
                         help="Representative token amount used for the real on-chain transfer-tax probe "
                              "(R14-TAXPROBE, ExecSimArb.probeTransfer). A percentage-based fee-on-transfer's "
                              "received/sent ratio is scale-invariant, so this need not match the token's "
                              "real decimals. Folded into quote_params.")
    parser.add_argument("--v2-tax-tolerance-bps", type=float, default=V2_TRANSFER_TAX_TOLERANCE_BPS_DEFAULT,
                         help="Maximum received/sent shortfall (in bps) tolerated before a V2 leg is excluded "
                              "as UNSUPPORTED_TRANSFER_TAX. Folded into quote_params.")
    parser.add_argument("--min-pool-usd-volume", type=float, default=MIN_POOL_USD_VOLUME_DEFAULT,
                         help="Lower bound on an episode's WEAKER pool leg's USD-notional trading-volume "
                              "proxy (min(pool_a_usd_volume, pool_b_usd_volume), via "
                              "tools/pool_liquidity_proxy.py) before it is excluded from the sampling "
                              "population entirely, BEFORE stratified sampling (R14-LIQSCAN; see "
                              "MIN_POOL_USD_VOLUME_DEFAULT's docstring in tools/radar_full_scanner.py for the "
                              "empirical provenance of the default). Folded into the sampling/resume "
                              "fingerprint as a top-level field (it changes which episodes are sampled): "
                              "resuming with a different value than the run that produced --resume-partial "
                              "is refused.")
    parser.add_argument("--liquidity-state", type=Path, default=None,
                         help="Optional path to a tools/pool_liquidity_proxy.py state JSON file to seed "
                              "this run's one-shot liquidity computation from (and write the updated state "
                              "back to) -- never required; omitted, this run computes liquidity fresh over "
                              "the full --raw-dir every time.")
    parser.add_argument("--tax-probe-cache-file", type=Path, default=None,
                         help="R15-TAXCACHE: optional path to a persistent cross-round transfer-tax-probe "
                              "cache (tools/rh_tax_probe_cache.py). Omitted (default): disabled, this run's "
                              "tax probes are fresh every time, exactly as before R15-TAXCACHE. Set it to "
                              "reuse a token's known balance-storage slot and (token, recipient) tax verdict "
                              "across runs -- see tools/rh_tax_probe_cache.py's module docstring.")
    parser.add_argument("--tax-result-ttl-seconds", type=float, default=tax_probe_cache_mod.DEFAULT_TAX_RESULT_TTL_SECONDS,
                         help="R15-TAXCACHE: max age (seconds) a cached (token, recipient) tax verdict is "
                              "trusted before being treated as a miss and re-probed. Only relevant when "
                              "--tax-probe-cache-file is set.")
    args = parser.parse_args()

    try:
        run_full_radar(
            raw_dir=args.raw_dir,
            output_report=args.output,
            registry_file=args.registry_file,
            integrity_file=args.integrity_file,
            incumbent_file=args.incumbent_file,
            quoter_sol_file=args.quoter_sol_file,
            tail_count=args.tail,
            body_strata_count=args.body_strata,
            samples_per_stratum=args.samples_per_stratum,
            random_seed=args.seed,
            max_freshness_blocks=args.max_freshness,
            checkpoint_every=args.checkpoint_every,
            resume_partial=args.resume_partial,
            v2_min_depth_usd=args.v2_min_depth_usd,
            max_excess_bps=args.max_excess_bps,
            v2_tax_probe_amount=args.v2_tax_probe_amount,
            v2_tax_tolerance_bps=args.v2_tax_tolerance_bps,
            min_pool_usd_volume=args.min_pool_usd_volume,
            liquidity_state_file=args.liquidity_state,
            tax_probe_cache_file=args.tax_probe_cache_file,
            tax_result_ttl_seconds=args.tax_result_ttl_seconds,
        )
    except PreflightError as pe:
        print(f"[!] PREFLIGHT ERROR:\n{pe}", file=sys.stderr)
        sys.exit(1)
    except ResumeMismatchError as rme:
        print(f"[!] RESUME CONSISTENCY ERROR:\n{rme}", file=sys.stderr)
        sys.exit(1)
