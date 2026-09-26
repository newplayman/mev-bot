#!/usr/bin/env python3
"""
tools/shadow/local_state.py -- R16-LOCALQUOTE: local (in-memory, eth_call-
free on the hot path) tick-level state for V3/V4 pools, layered on top of
tools/shadow/amm_state.PoolStateStore (which already tracks each pool's
current sqrtPriceX96/tick/liquidity/reserves from the SAME Swap/Sync WS logs
the shadow pipeline already consumes -- this module does not duplicate that;
it only adds the piece PoolStateStore does not carry: the initialized-tick
liquidityNet map needed to walk a swap across a tick boundary).

Two RPC touch points only, both BOOTSTRAP/refresh, never per-signal:
  - init_v3_window() / init_v4_window(): one-time (or periodic-refresh)
    eth_call read of a bounded tickBitmap+ticks window around the pool's
    current tick. V3 uses the pool contract's own public tickBitmap(int16)/
    ticks(int24) view functions; V4 has no per-pool contract, so it reads
    the PoolManager's storage directly via extsload(bytes32), using the
    slot layout tools/r14_artifacts/toppair/rpc_probe.py already used and
    cross-validated for slot0/liquidity (POOLS_SLOT=6, per v4-periphery's
    StateLibrary.sol) -- this module extends that layout to the `ticks` and
    `tickBitmap` mappings the same struct holds (declared right after
    `liquidity` in Pool.State: slot+4 = ticks, slot+5 = tickBitmap).
  - CORRECTION (coordinator review, 2026-09-26): an earlier version of this
    docstring claimed "no RH StateView periphery contract is deployed",
    based only on grepping this repo (zero prior hits for "StateView") --
    that claim was WRONG. A v4-periphery StateView IS deployed on RH (see
    config/contracts.toml's [protocols.uniswap_v4].state_view -- address
    sourced from docs.uniswap.org/contracts/v4/deployments, independently
    re-confirmed here via eth_getCode returning non-empty bytecode). This
    module still reads V4 state via PoolManager.extsload directly (the
    approach r14_artifacts/toppair/rpc_probe.py already used and cross-
    validated for slot0/liquidity), rather than StateView's getSlot0()/
    getLiquidity()/getTickBitmap()/getTickLiquidity().
    CROSS-CHECKED (coordinator follow-up, same day): StateView.getSlot0()
    and getLiquidity() were called directly for 5 real RESOLVED V4 pools and
    compared field-for-field against this module's extsload reads at the
    same block -- sqrtPriceX96, tick, and liquidity matched EXACTLY on
    5/5 pools (see ~/r14_artifacts/localquote/STATEVIEW_CROSSCHECK_R16.json,
    sandbox, not committed). This externally validates the POOLS_SLOT=6 /
    slot0=+0 / liquidity=+3 portion of the offset table below.
    getTickBitmap()/getTickLiquidity() (which would validate the ticks=+4 /
    tickBitmap=+5 offsets used for the cross-tick liquidityNet map) were
    NOT cross-checked -- this task's CU budget was exhausted investigating a
    separate, V3-specific finding first (see below) and ran out before
    reaching this V4-specific check. Still an open item.

  - RESOLVED, V3/V4 (coordinator follow-up, 2026-09-26): the two near-exact
    ("parts per million") wei mismatches this task originally reported were
    traced to a real bug in THIS module, not a chain/fork data anomaly.
    Uniswap V3/V4 core's `mapping(int24 => Tick.Info) ticks` is keyed by
    the RAW tick (a multiple of tickSpacing) -- the tick/tickSpacing
    "compressed index" is an implementation detail INTERNAL to
    TickBitmap's word/bit packing only, never the ticks() mapping's own
    key. This module's `ticks` dict was already correctly keyed by raw
    tick everywhere it was CONSUMED (`ticks[idx * tick_spacing] = ...`),
    but the eth_call/extsload argument used to POPULATE it was passing the
    compressed index directly -- e.g. `ticks(1675)` instead of
    `ticks(1675 * 200 = 335000)` for a tick_spacing=200 pool. This went
    undetected by every earlier check because tick_spacing=1 pools have
    compressed==raw (no observable difference), including this task's very
    first successful real-chain cross-check against QuoterV2. Confirmed by
    direct experiment: `ticks(1675)` (compressed) returned an all-zero
    struct while `ticks(335000)` (raw), same pool, same block, returned
    real non-zero liquidityGross/liquidityNet -- not a fork/fabricated-
    layout deviation, and not the negative-tick sign-handling bug an
    earlier round of this review also checked (and correctly found
    innocent). Fixed in both _scan_v3_bitmap (eth_call argument) and
    _scan_v4_bitmap (extsload storage-slot key derivation).

Incremental updates (the actual point of "local"): apply_v3_mint(),
apply_v3_burn(), apply_v4_modify_liquidity() are PURE, ZERO-NETWORK
functions that patch the ticks dict from a decoded Mint/Burn/ModifyLiquidity
log -- no eth_call. decode_v3_mint_log / decode_v3_burn_log /
decode_v4_modify_liquidity_log decode the raw log into the (tickLower,
tickUpper, liquidityDelta) triple these apply_* functions need, with every
selector/topic0 computed at runtime via keccak256 (never a hardcoded hash
literal), matching this repo's existing compute_selector convention (see
e.g. tools/bsc_pool_meta_fetch.py).

Every RPC call in this module is read-only (eth_call) and is gated through
tools.shadow.safety.guard_rpc_method, exactly like every other tools/shadow
module.
"""
from __future__ import annotations

import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from Crypto.Hash import keccak

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.radar_full_scanner import V2_TRANSFER_TAX_TOLERANCE_BPS_DEFAULT  # noqa: E402
from tools.shadow.safety import guard_rpc_method  # noqa: E402
import tools.rh_tax_probe_cache as tax_cache_mod  # noqa: E402

ZERO_ADDRESS = "0x0000000000000000000000000000000000000000"

# v4-periphery StateLibrary.sol: `mapping(PoolId => Pool.State) internal pools`
# is declared at storage slot 6 of PoolManager. Pool.State's own field order
# (v4-core Pool.sol): slot0 (+0), feeGrowthGlobal0X128 (+1),
# feeGrowthGlobal1X128 (+2), liquidity (+3), ticks (+4), tickBitmap (+5),
# positions (+6). +0/+3 were independently cross-validated against live
# slot0()/liquidity() reads in r14_artifacts/toppair/rpc_probe.py /
# build_report.py (2026-09-24, multiple blocks, consistent). +4/+5 are used
# here for the FIRST time in this repo -- deliverable 3's byte-for-byte
# replay against real executions is what actually confirms them; if it does
# not, this offset table is the first thing to revisit.
V4_POOLS_BASE_SLOT = 6
V4_TICKS_OFFSET = 4
V4_TICK_BITMAP_OFFSET = 5


def _keccak256(b: bytes) -> bytes:
    h = keccak.new(digest_bits=256)
    h.update(b)
    return h.digest()


def compute_selector(signature: str) -> str:
    return "0x" + _keccak256(signature.encode("utf-8")).hex()[:8]


def compute_topic0(signature: str) -> str:
    return "0x" + _keccak256(signature.encode("utf-8")).hex()


def _to_signed(word: int, bits: int) -> int:
    half = 1 << (bits - 1)
    mask = (1 << bits) - 1
    word &= mask
    return word - (1 << bits) if word >= half else word


def _int24_word(tick: int) -> bytes:
    """32-byte, sign-extended two's-complement encoding of an int24 value,
    matching how Solidity ABI-encodes a signed integer as an indexed topic
    or a mapping key (used for both event-topic decoding and storage-slot
    key derivation)."""
    return (tick & ((1 << 256) - 1)).to_bytes(32, "big")


# ---------------------------------------------------------------------------
# V3: standard public view functions (slot0/liquidity/tickBitmap/ticks)
# ---------------------------------------------------------------------------

SEL_SLOT0 = compute_selector("slot0()")
SEL_LIQUIDITY = compute_selector("liquidity()")
SEL_TICK_BITMAP = compute_selector("tickBitmap(int16)")
SEL_TICKS = compute_selector("ticks(int24)")
SEL_TICK_SPACING = compute_selector("tickSpacing()")
SEL_EXTSLOAD = compute_selector("extsload(bytes32)")

V3_MINT_TOPIC = compute_topic0("Mint(address,address,int24,int24,uint128,uint256,uint256)")
V3_BURN_TOPIC = compute_topic0("Burn(address,int24,int24,uint128,uint256,uint256)")
V4_MODIFY_LIQUIDITY_TOPIC = compute_topic0("ModifyLiquidity(bytes32,address,int24,int24,int256,bytes32)")


def _eth_call_raw(client: Any, to: str, data: str, block_ref: Any) -> Tuple[Optional[str], Optional[str]]:
    """
    Returns (result_hex, error). R17-SHADOW-403-FIX (R17_SHADOW_403_RCA,
    2026-09-26): the previous _eth_call() below discarded res.get("error")
    on any RPC failure, collapsing TICKSPACING_CALL_FAILED /
    SLOT0_CALL_FAILED / V4_SLOT0_EXTSLOAD_FAILED into an undiagnosable
    boolean -- a live smoke run recorded 62 SLOT0_CALL_FAILED bootstrap
    failures with no way to tell an HTTP 403 (e.g. the same archive-request
    misclassification quote_signal's blockHash param triggered -- see
    tools.shadow.quote.build_eth_call_block_ref) apart from a genuinely
    stale/non-contract registry address or a transient connection error.
    This helper (and the analogous _extsload_raw below) preserve the exact
    same success/failure classification as before (a call that succeeds but
    returns "0x" is still treated as "no data", not an error -- e.g. a
    non-contract address), but now also surface *why* an RPC-level failure
    happened, for every init_reason string a caller wants to enrich with it.
    """
    guard_rpc_method("eth_call")
    res = client.call_raw("eth_call", [{"to": to, "data": data}, block_ref])
    if not res.get("ok"):
        return None, str(res.get("error"))
    result = res.get("result")
    if not result or result == "0x":
        return None, None
    return result, None


def _eth_call(client: Any, to: str, data: str, block_ref: Any) -> Optional[str]:
    result, _err = _eth_call_raw(client, to, data, block_ref)
    return result


def _word_pos(tick_index: int) -> Tuple[int, int]:
    """tick_index = tick // tick_spacing (compressed). Returns (word_pos, bit_pos)."""
    word_pos = tick_index >> 8
    if tick_index < 0 and (tick_index & 255) != 0:
        # Python's >> floors toward -inf already (matches Solidity's int16(tick>>8)
        # arithmetic shift for negative numbers), so no extra adjustment needed --
        # kept as an explicit branch (no-op) purely to document the equivalence.
        pass
    bit_pos = tick_index & 255
    return word_pos, bit_pos


@dataclass
class LocalTickWindow:
    ticks: Dict[int, int] = field(default_factory=dict)  # tick -> liquidityNet
    min_observed_tick: int = 0
    max_observed_tick: int = 0
    tick_spacing: int = 1
    fee_pips: int = 0
    initialized: bool = False
    last_refresh_block: Optional[int] = None
    last_refresh_monotonic_ns: Optional[int] = None
    init_reason: str = ""
    # Snapshotted AT BOOTSTRAP TIME (block_ref passed to init_v3_window /
    # init_v4_window) -- NOT kept live-updated by this dataclass itself
    # (that is PoolStateStore's job for the live pipeline's per-log path;
    # tools/shadow/verify_local_quote.py, which bootstraps a fresh window
    # per historical block_hash rather than tracking a live pool, reads
    # these three fields directly instead of going through PoolStateStore).
    sqrt_price_x96: Optional[int] = None
    tick: Optional[int] = None
    liquidity: Optional[int] = None


class LocalStateStore:
    """
    pool_key(lower) -> LocalTickWindow, for V3/V4 pools only (V2 needs no
    tick window -- its whole state is the reserve pair already tracked by
    PoolStateStore).
    """

    def __init__(
        self, refresh_interval_seconds: float = 300.0, half_width_words: int = 8,
        max_initialized_ticks_per_window: int = 150,
    ) -> None:
        self.windows: Dict[str, LocalTickWindow] = {}
        self.refresh_interval_seconds = refresh_interval_seconds
        self.half_width_words = half_width_words
        # R17-LOCALQUOTE-BOOTSTRAP: a live trace against the highest-
        # usd_volume watchlist pool (Ohio VPS, 2026-09-26) found the
        # tickBitmap scan (cheap, ~17 eth_calls for half_width_words=8)
        # flagging 500+ initialized bits within that single window -- heavy
        # concentrated-liquidity pools can have hundreds-to-thousands of
        # initialized ticks, and this module fetches ticks()/extsload for
        # EVERY one of them (one eth_call each). Left unbounded, bootstrapping
        # ONE such pool can exhaust an entire run's --cu-budget and starve
        # bootstrap for every other watchlist pool -- exactly the pools
        # eager_bootstrap_local_state prioritizes first (highest usd_volume).
        # Fail the window closed (before spending any of those per-tick
        # calls) once the bitmap scan alone shows more than this many
        # initialized ticks in range; the caller falls back to eth_call
        # quoting for that pool, same fail-closed philosophy as the
        # phantom-tick check below.
        self.max_initialized_ticks_per_window = max_initialized_ticks_per_window
        self.mint_burn_applied = 0
        self.bootstrap_calls = 0
        # Count of ticks the bitmap flagged as initialized but ticks()/
        # extsload showed liquidityGross==0 for, at the same block -- see
        # _scan_v3_bitmap's comment. Excluded from the ticks dict rather
        # than trusted with a fabricated liquidityNet=0.
        self.phantom_ticks_excluded = 0
        # Count of windows that failed closed because of the cap above.
        self.too_many_ticks_excluded = 0

    # ---- bootstrap / refresh (eth_call, off the per-signal hot path) ----

    def init_v3_window(
        self, client: Any, pool_addr: str, tick_spacing: Optional[int], fee_pips: int,
        block_ref: Any = "latest", current_block: Optional[int] = None,
    ) -> LocalTickWindow:
        """
        tick_spacing: pass None to fetch it on-chain via the pool's own
        tickSpacing() view function (one extra eth_call) -- REQUIRED in
        practice, because data/pool_registry.json's V3 rows do not carry a
        tickSpacing field at all (verified: 0/2651 V3 rows have one, and V3
        fee tiers on RH chain's many forks are far too varied -- over 60
        distinct values observed, not just Uniswap's canonical
        {100,500,3000,10000} -- for a fee->spacing lookup table to be
        trustworthy). Passing an explicit int is still supported for tests
        that construct a known scenario without a live tickSpacing() call.
        """
        pool_addr = pool_addr.lower()
        if tick_spacing is None:
            ts_raw, ts_err = _eth_call_raw(client, pool_addr, SEL_TICK_SPACING, block_ref)
            self.bootstrap_calls += 1
            if ts_raw is None:
                reason = "TICKSPACING_CALL_FAILED" + (f": {ts_err}" if ts_err else "")
                win = LocalTickWindow(tick_spacing=1, fee_pips=fee_pips, initialized=False,
                                       init_reason=reason)
                self.windows[pool_addr] = win
                return win
            tick_spacing = _to_signed(int(ts_raw, 16), 24)
        slot0_raw, slot0_err = _eth_call_raw(client, pool_addr, SEL_SLOT0, block_ref)
        self.bootstrap_calls += 1
        if slot0_raw is None or len(slot0_raw) < 2 + 64:
            reason = "SLOT0_CALL_FAILED" + (f": {slot0_err}" if slot0_err else "")
            win = LocalTickWindow(tick_spacing=tick_spacing, fee_pips=fee_pips, initialized=False,
                                   init_reason=reason)
            self.windows[pool_addr] = win
            return win
        raw = bytes.fromhex(slot0_raw[2:])
        sqrt_price_x96 = int.from_bytes(raw[0:32], "big")
        tick = _to_signed(int.from_bytes(raw[32:64], "big"), 24)

        liq_raw = _eth_call(client, pool_addr, SEL_LIQUIDITY, block_ref)
        self.bootstrap_calls += 1
        liquidity = int(liq_raw, 16) if liq_raw else 0

        tick_index = tick // tick_spacing if tick_spacing else tick
        ticks, min_t, max_t, phantom_count, too_many_count = self._scan_v3_bitmap(
            client, pool_addr, tick_index, tick_spacing, block_ref,
        )
        if too_many_count > 0:
            self.too_many_ticks_excluded += 1
            win = LocalTickWindow(
                ticks={}, min_observed_tick=min_t, max_observed_tick=max_t,
                tick_spacing=tick_spacing, fee_pips=fee_pips, initialized=False,
                last_refresh_block=current_block, last_refresh_monotonic_ns=time.monotonic_ns(),
                init_reason=f"TOO_MANY_INITIALIZED_TICKS:{too_many_count}",
                sqrt_price_x96=sqrt_price_x96, tick=tick, liquidity=liquidity,
            )
            self.windows[pool_addr] = win
            return win
        self.phantom_ticks_excluded += phantom_count

        # Coordinator-review follow-up (2026-09-26), post-raw-tick-key-fix:
        # with the correct ticks() argument, a bitmap-flagged tick reading
        # back liquidityGross==0 should no longer occur in practice. If it
        # STILL happens, that is now a genuine, unexplained anomaly this
        # module cannot safely reason past -- FAIL THE WHOLE WINDOW (fall
        # back to eth_call for this pool/block) rather than silently
        # excluding just that one tick and continuing local computation
        # around it, which could still walk past the true boundary using
        # wrong liquidity on either side of it.
        if phantom_count > 0:
            win = LocalTickWindow(
                ticks=ticks, min_observed_tick=min_t, max_observed_tick=max_t,
                tick_spacing=tick_spacing, fee_pips=fee_pips, initialized=False,
                last_refresh_block=current_block, last_refresh_monotonic_ns=time.monotonic_ns(),
                init_reason=f"TICK_BITMAP_TICKS_INCONSISTENT:{phantom_count}_phantom_tick(s)",
                sqrt_price_x96=sqrt_price_x96, tick=tick, liquidity=liquidity,
            )
            self.windows[pool_addr] = win
            return win

        win = LocalTickWindow(
            ticks=ticks, min_observed_tick=min_t, max_observed_tick=max_t,
            tick_spacing=tick_spacing, fee_pips=fee_pips, initialized=True,
            last_refresh_block=current_block, last_refresh_monotonic_ns=time.monotonic_ns(),
            init_reason="OK", sqrt_price_x96=sqrt_price_x96, tick=tick, liquidity=liquidity,
        )
        self.windows[pool_addr] = win
        return win

    def _scan_v3_bitmap(
        self, client: Any, pool_addr: str, tick_index: int, tick_spacing: int, block_ref: Any,
    ) -> Tuple[Dict[int, int], int, int, int, int]:
        center_word, _ = _word_pos(tick_index)
        ticks: Dict[int, int] = {}
        initialized_indices: List[int] = []
        for w in range(center_word - self.half_width_words, center_word + self.half_width_words + 1):
            word_hex = "0x" + (w & ((1 << 16) - 1)).to_bytes(2, "big", signed=False).hex() if w >= 0 else None
            # int16 argument, ABI-encoded as a 32-byte sign-extended word.
            arg = (w & ((1 << 256) - 1)).to_bytes(32, "big").hex()
            calldata = SEL_TICK_BITMAP + arg
            raw = _eth_call(client, pool_addr, calldata, block_ref)
            self.bootstrap_calls += 1
            if raw is None:
                continue
            bitmap = int(raw, 16)
            if bitmap == 0:
                continue
            for bit in range(256):
                if (bitmap >> bit) & 1:
                    initialized_indices.append(w * 256 + bit)

        lo_word = center_word - self.half_width_words
        hi_word = center_word + self.half_width_words
        min_observed = lo_word * 256 * tick_spacing
        max_observed = (hi_word * 256 + 255) * tick_spacing

        # R17-LOCALQUOTE-BOOTSTRAP: bail out BEFORE spending a single ticks()
        # eth_call once the (cheap, ~2*half_width_words+1 calls) bitmap scan
        # alone shows more initialized ticks than this window is willing to
        # pay for -- see max_initialized_ticks_per_window's docstring on
        # __init__. Returning here, not after the loop below, is the whole
        # point: a live trace found 500+ ticks() calls issued for one single
        # high-usd_volume pool before this cap existed.
        if len(initialized_indices) > self.max_initialized_ticks_per_window:
            return {}, min_observed, max_observed, 0, len(initialized_indices)

        phantom_count = 0
        for idx in initialized_indices:
            # ROOT CAUSE FOUND (coordinator-review follow-up, 2026-09-26):
            # Uniswap V3 core's `mapping(int24 => Tick.Info) public ticks`
            # is keyed by the RAW tick (a multiple of tickSpacing) -- the
            # tick/tickSpacing "compressed index" is an implementation
            # detail INTERNAL to TickBitmap's word/bit packing only; outside
            # TickBitmap, the pool always operates in raw-tick space (this
            # module's own `ticks` dict was ALREADY keyed by raw tick
            # everywhere else -- `ticks[idx * tick_spacing] = ...` below,
            # and tools.wp3_precision_quotes.py's independently-written
            # reference engine's ticks_data was raw-tick-keyed from the
            # start). The bug was narrowly in THIS eth_call's own argument:
            # it was passing the compressed `idx` straight to `ticks(int24)`
            # instead of the raw tick `idx * tick_spacing`. This went
            # unnoticed by every earlier cross-check because tick_spacing=1
            # pools have compressed==raw (no observable difference), and
            # this task's very first passing real-chain comparison happened
            # to be a tick_spacing=1 pool. Confirmed empirically per the
            # coordinator's suggested test: `ticks(1675)` (compressed) on a
            # tick_spacing=200 pool returns an all-zero struct, while
            # `ticks(335000)` (raw = 1675*200) on the SAME pool, SAME block,
            # returns real non-zero liquidityGross/liquidityNet -- this was
            # never a fork/factory-specific storage-layout deviation.
            raw_tick = idx * tick_spacing
            arg = (raw_tick & ((1 << 256) - 1)).to_bytes(32, "big").hex()
            calldata = SEL_TICKS + arg
            raw = _eth_call(client, pool_addr, calldata, block_ref)
            self.bootstrap_calls += 1
            if raw is None or len(raw) < 2 + 64:
                continue
            data = bytes.fromhex(raw[2:])
            # ticks(int24) ABI return: liquidityGross(uint128,32B),
            # liquidityNet(int128,32B), feeGrowthOutside0X128, ... -- each
            # return value is its own right-aligned 32-byte word (ABI
            # return encoding, unlike storage packing).
            liquidity_gross = int.from_bytes(data[0:32], "big")
            liquidity_net = _to_signed(int.from_bytes(data[32:64], "big"), 128)
            # Defensive fallback kept regardless: with the correct raw-tick
            # key, a bitmap-flagged tick reading back liquidityGross==0
            # would now be a genuine anomaly (not this module's own
            # argument bug) -- still excluded rather than trusted with a
            # fabricated liquidityNet=0, per the same fail-safe reasoning.
            if liquidity_gross == 0:
                phantom_count += 1
                continue
            ticks[raw_tick] = liquidity_net
        # phantom_count is returned to the caller (init_v3_window/
        # init_v4_window), which decides whether to fail the whole window
        # closed -- NOT accumulated into self.phantom_ticks_excluded here,
        # to avoid double-counting (the caller does that after deciding).
        return ticks, min_observed, max_observed, phantom_count, 0

    def init_v4_window(
        self, client: Any, pool_id_hex: str, pool_manager_addr: str, tick_spacing: int, fee_pips: int,
        block_ref: Any = "latest", current_block: Optional[int] = None,
    ) -> LocalTickWindow:
        pool_id_hex = pool_id_hex.lower().replace("0x", "")
        pool_id_bytes = bytes.fromhex(pool_id_hex.rjust(64, "0"))
        state_slot = _keccak256(pool_id_bytes + V4_POOLS_BASE_SLOT.to_bytes(32, "big"))
        state_slot_int = int.from_bytes(state_slot, "big")

        slot0_raw, slot0_err = self._extsload_raw(client, pool_manager_addr, state_slot, block_ref)
        self.bootstrap_calls += 1
        if slot0_raw is None:
            reason = "V4_SLOT0_EXTSLOAD_FAILED" + (f": {slot0_err}" if slot0_err else "")
            win = LocalTickWindow(tick_spacing=tick_spacing, fee_pips=fee_pips, initialized=False,
                                   init_reason=reason)
            self.windows[pool_id_hex] = win
            return win
        val = int(slot0_raw, 16)
        sqrt_price_x96 = val & ((1 << 160) - 1)
        tick = _to_signed((val >> 160) & ((1 << 24) - 1), 24)

        liquidity_slot = (state_slot_int + 3).to_bytes(32, "big")
        liq_raw = self._extsload(client, pool_manager_addr, liquidity_slot, block_ref)
        self.bootstrap_calls += 1
        liquidity = int(liq_raw, 16) if liq_raw else 0

        ticks_base_slot = (state_slot_int + V4_TICKS_OFFSET).to_bytes(32, "big")
        bitmap_base_slot = (state_slot_int + V4_TICK_BITMAP_OFFSET).to_bytes(32, "big")

        tick_index = tick // tick_spacing if tick_spacing else tick
        ticks, min_t, max_t, phantom_count, too_many_count = self._scan_v4_bitmap(
            client, pool_manager_addr, tick_index, tick_spacing, bitmap_base_slot, ticks_base_slot, block_ref,
        )
        if too_many_count > 0:
            self.too_many_ticks_excluded += 1
            win = LocalTickWindow(
                ticks={}, min_observed_tick=min_t, max_observed_tick=max_t,
                tick_spacing=tick_spacing, fee_pips=fee_pips, initialized=False,
                last_refresh_block=current_block, last_refresh_monotonic_ns=time.monotonic_ns(),
                init_reason=f"TOO_MANY_INITIALIZED_TICKS:{too_many_count}",
                sqrt_price_x96=sqrt_price_x96, tick=tick, liquidity=liquidity,
            )
            self.windows[pool_id_hex] = win
            return win
        self.phantom_ticks_excluded += phantom_count

        # See init_v3_window's identical comment for the full rationale:
        # fail the whole window (fall back to eth_call) rather than exclude
        # one suspicious tick and keep computing locally around it.
        if phantom_count > 0:
            win = LocalTickWindow(
                ticks=ticks, min_observed_tick=min_t, max_observed_tick=max_t,
                tick_spacing=tick_spacing, fee_pips=fee_pips, initialized=False,
                last_refresh_block=current_block, last_refresh_monotonic_ns=time.monotonic_ns(),
                init_reason=f"TICK_BITMAP_TICKS_INCONSISTENT:{phantom_count}_phantom_tick(s)",
                sqrt_price_x96=sqrt_price_x96, tick=tick, liquidity=liquidity,
            )
            self.windows[pool_id_hex] = win
            return win

        win = LocalTickWindow(
            ticks=ticks, min_observed_tick=min_t, max_observed_tick=max_t,
            tick_spacing=tick_spacing, fee_pips=fee_pips, initialized=True,
            last_refresh_block=current_block, last_refresh_monotonic_ns=time.monotonic_ns(),
            init_reason="OK", sqrt_price_x96=sqrt_price_x96, tick=tick, liquidity=liquidity,
        )
        self.windows[pool_id_hex] = win
        return win

    def _extsload(self, client: Any, pool_manager_addr: str, slot: bytes, block_ref: Any) -> Optional[str]:
        result, _err = self._extsload_raw(client, pool_manager_addr, slot, block_ref)
        return result

    def _extsload_raw(
        self, client: Any, pool_manager_addr: str, slot: bytes, block_ref: Any,
    ) -> Tuple[Optional[str], Optional[str]]:
        calldata = SEL_EXTSLOAD + slot.hex()
        return _eth_call_raw(client, pool_manager_addr, calldata, block_ref)

    def _scan_v4_bitmap(
        self, client: Any, pool_manager_addr: str, tick_index: int, tick_spacing: int,
        bitmap_base_slot: bytes, ticks_base_slot: bytes, block_ref: Any,
    ) -> Tuple[Dict[int, int], int, int, int, int]:
        center_word, _ = _word_pos(tick_index)
        ticks: Dict[int, int] = {}
        initialized_indices: List[int] = []
        for w in range(center_word - self.half_width_words, center_word + self.half_width_words + 1):
            key = (w & ((1 << 256) - 1)).to_bytes(32, "big")
            slot = _keccak256(key + bitmap_base_slot)
            raw = self._extsload(client, pool_manager_addr, slot, block_ref)
            self.bootstrap_calls += 1
            if raw is None:
                continue
            bitmap = int(raw, 16)
            if bitmap == 0:
                continue
            for bit in range(256):
                if (bitmap >> bit) & 1:
                    initialized_indices.append(w * 256 + bit)

        lo_word = center_word - self.half_width_words
        hi_word = center_word + self.half_width_words
        min_observed = lo_word * 256 * tick_spacing
        max_observed = (hi_word * 256 + 255) * tick_spacing

        # See _scan_v3_bitmap's identical comment for the full rationale.
        if len(initialized_indices) > self.max_initialized_ticks_per_window:
            return {}, min_observed, max_observed, 0, len(initialized_indices)

        phantom_count = 0
        for idx in initialized_indices:
            # SAME ROOT CAUSE AS _scan_v3_bitmap (see that method's comment
            # for the full writeup): v4-core's `mapping(int24 => TickInfo)
            # ticks` is ALSO keyed by the RAW tick, not the compressed
            # tick/tickSpacing index used for TickBitmap's word/bit packing.
            raw_tick = idx * tick_spacing
            key = _int24_word(raw_tick)
            slot = _keccak256(key + ticks_base_slot)
            raw = self._extsload(client, pool_manager_addr, slot, block_ref)
            self.bootstrap_calls += 1
            if raw is None:
                continue
            word_val = int(raw, 16)
            # TickInfo.liquidityGross (low 128 bits) packs with
            # TickInfo.liquidityNet (high 128 bits) in ONE storage slot
            # (v4-core Pool.sol: the two uint128/int128 fields are declared
            # consecutively and together fill exactly one 256-bit word).
            liquidity_gross = word_val & ((1 << 128) - 1)
            liquidity_net = _to_signed((word_val >> 128) & ((1 << 128) - 1), 128)
            # Defensive fallback kept regardless -- see _scan_v3_bitmap.
            if liquidity_gross == 0:
                phantom_count += 1
                continue
            ticks[raw_tick] = liquidity_net
        # phantom_count is returned to the caller (init_v3_window/
        # init_v4_window), which decides whether to fail the whole window
        # closed -- NOT accumulated into self.phantom_ticks_excluded here,
        # to avoid double-counting (the caller does that after deciding).
        return ticks, min_observed, max_observed, phantom_count, 0

    # ---- incremental, zero-network updates ----

    def needs_refresh(self, pool_key: str, current_block: Optional[int]) -> bool:
        win = self.windows.get(pool_key.lower())
        if win is None or not win.initialized:
            return True
        if win.last_refresh_monotonic_ns is None:
            return True
        age_s = (time.monotonic_ns() - win.last_refresh_monotonic_ns) / 1e9
        return age_s >= self.refresh_interval_seconds

    def apply_v3_mint(self, pool_key: str, tick_lower: int, tick_upper: int, amount: int) -> bool:
        return self._apply_liquidity_delta(pool_key, tick_lower, tick_upper, amount)

    def apply_v3_burn(self, pool_key: str, tick_lower: int, tick_upper: int, amount: int) -> bool:
        return self._apply_liquidity_delta(pool_key, tick_lower, tick_upper, -amount)

    def apply_v4_modify_liquidity(self, pool_key: str, tick_lower: int, tick_upper: int, liquidity_delta: int) -> bool:
        return self._apply_liquidity_delta(pool_key, tick_lower, tick_upper, liquidity_delta)

    def _apply_liquidity_delta(self, pool_key: str, tick_lower: int, tick_upper: int, delta: int) -> bool:
        """Pool._updatePosition's tick-boundary bookkeeping (Uniswap V3/V4
        core, identical in both): adding `delta` liquidity over
        [tick_lower, tick_upper) flips liquidityNet at the lower bound by
        +delta and at the upper bound by -delta. Zero network I/O. Returns
        False (no-op) if this pool has no bootstrapped window yet -- the
        event is simply not applicable until init_v3_window/init_v4_window
        has run at least once (a subsequent periodic refresh will pick up
        the pool's true state including this event's effect anyway).

        R17-LOCALQUOTE-CORRECTNESS (P3): Uniswap V3/V4 core's own
        Pool._updatePosition does ONE more thing this method must mirror:
        when [tick_lower, tick_upper) STRADDLES the pool's CURRENT tick
        (tickLower <= tick < tickUpper), the same `delta` is ALSO applied
        immediately to the pool's in-range aggregate `liquidity` (the
        active liquidity a swap starting at the current price actually
        trades against) -- not just to the two boundary liquidityNet
        entries used when CROSSING a tick later. This module only ever
        patches win.ticks (the crossing map) here; win.liquidity (this
        window's snapshotted aggregate, used as quote_leg_v3_v4's
        curr_liq seed whenever the live per-swap PoolState hasn't been
        populated yet -- see local_quote.py::_quote_one_leg) was left
        UNCHANGED, so a Mint/Burn/ModifyLiquidity straddling the current
        tick with no accompanying Swap silently made win.liquidity wrong
        until the next bootstrap/refresh. Rather than replicate
        Uniswap's full in-range bookkeeping here (a second place the same
        bug class could hide), fail closed: mark win.liquidity untrusted
        (None) so _quote_one_leg's existing "all three snapshot fields
        must be present together" check falls back to eth_call for this
        pool instead of quoting off a stale aggregate. win.tick/
        win.sqrt_price_x96 are NOT touched -- a Mint/Burn/ModifyLiquidity
        with no Swap does not move price, so those two stay valid."""
        win = self.windows.get(pool_key.lower())
        if win is None or not win.initialized:
            return False
        win.ticks[tick_lower] = win.ticks.get(tick_lower, 0) + delta
        win.ticks[tick_upper] = win.ticks.get(tick_upper, 0) - delta
        if win.tick is not None and tick_lower <= win.tick < tick_upper:
            win.liquidity = None
        self.mint_burn_applied += 1
        return True

    # ---- log decoding (pure, zero network) ----

    @staticmethod
    def decode_v3_mint_or_burn_log(log: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        topics = log.get("topics") or []
        if not topics:
            return None
        t0 = topics[0].lower()
        data_hex = (log.get("data") or "")[2:]
        if t0 == V3_MINT_TOPIC:
            if len(topics) < 4 or len(data_hex) < 192:
                return None
            tick_lower = _to_signed(int(topics[2], 16), 256)
            tick_upper = _to_signed(int(topics[3], 16), 256)
            amount = int(data_hex[64:128], 16)  # word[1] = amount (word[0] = sender)
            return {"kind": "v3_mint", "pool": (log.get("address") or "").lower(),
                    "tick_lower": tick_lower, "tick_upper": tick_upper, "amount": amount}
        if t0 == V3_BURN_TOPIC:
            if len(topics) < 4 or len(data_hex) < 64:
                return None
            tick_lower = _to_signed(int(topics[2], 16), 256)
            tick_upper = _to_signed(int(topics[3], 16), 256)
            amount = int(data_hex[0:64], 16)  # word[0] = amount
            return {"kind": "v3_burn", "pool": (log.get("address") or "").lower(),
                    "tick_lower": tick_lower, "tick_upper": tick_upper, "amount": amount}
        return None

    @staticmethod
    def decode_v4_modify_liquidity_log(log: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        topics = log.get("topics") or []
        if not topics or topics[0].lower() != V4_MODIFY_LIQUIDITY_TOPIC:
            return None
        if len(topics) < 2:
            return None
        data_hex = (log.get("data") or "")[2:]
        if len(data_hex) < 192:
            return None
        pool_id = topics[1].lower()
        tick_lower = _to_signed(int(data_hex[0:64], 16), 256)
        tick_upper = _to_signed(int(data_hex[64:128], 16), 256)
        liquidity_delta = _to_signed(int(data_hex[128:192], 16), 256)
        return {"kind": "v4_modify_liquidity", "pool_id": pool_id,
                "tick_lower": tick_lower, "tick_upper": tick_upper, "liquidity_delta": liquidity_delta}


# ---------------------------------------------------------------------------
# hooks / tax gating -- decide whether local quoting is trusted for a pool
# ---------------------------------------------------------------------------

def v4_hooks_nonzero(pool_meta: Dict[str, Any]) -> bool:
    hooks = str(pool_meta.get("hooks", ZERO_ADDRESS) or ZERO_ADDRESS).lower()
    return hooks not in (ZERO_ADDRESS, "0x0", "", "0")


def token_has_cached_tax(
    persistent_cache: Optional[Dict[str, Any]], token_addr: str, recipient_kind: str, recipient_addr: str,
    rule_version: str, tolerance_bps: float = V2_TRANSFER_TAX_TOLERANCE_BPS_DEFAULT,
    ttl_seconds: float = tax_cache_mod.DEFAULT_TAX_RESULT_TTL_SECONDS,
) -> Tuple[bool, str]:
    """Read-only lookup against the R15-TAXCACHE persistent cache (never
    triggers a fresh probe -- if there is no cached verdict for this
    (token, recipient) pair, this returns (False, 'NO_CACHED_VERDICT'), i.e.
    local quoting proceeds; it is the eth_call quote/tax-probe path's job to
    populate the cache, not this module's."""
    if persistent_cache is None:
        return False, "NO_PERSISTENT_CACHE_SUPPLIED"
    rec = tax_cache_mod.get_cached_tax_result(
        persistent_cache, token_addr, recipient_kind, recipient_addr, rule_version, ttl_seconds,
    )
    if rec is None:
        return False, "NO_CACHED_VERDICT"
    if rec.get("status") == "OK" and (rec.get("deficit_bps") or 0.0) > tolerance_bps:
        return True, f"CACHED_TAX_DEFICIT_BPS={rec.get('deficit_bps')}"
    return False, "CACHED_NO_TAX_OR_BELOW_TOLERANCE"
