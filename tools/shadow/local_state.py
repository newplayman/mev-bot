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

import logging
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from Crypto.Hash import keccak

logger = logging.getLogger(__name__)
_WARNED_BASE_FEE_UNAVAILABLE = False

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.radar_full_scanner import V2_TRANSFER_TAX_TOLERANCE_BPS_DEFAULT  # noqa: E402
from tools.shadow.amm_math.tickmath import MAX_TICK, MIN_TICK  # noqa: E402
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
PIPS_DENOMINATOR_V3 = 1_000_000  # a V3 fee() answer must be < 100% (R20-LQ2 sanity bound)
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


def canonical_pool_key(key: str) -> str:
    """R20-LPAUDIT: the ONE key form LocalStateStore.windows uses: lowercase
    with a 0x prefix. A V3 key is the pool address ("0x"+40 hex); a V4 key is
    the 32-byte pool_id ("0x"+64 hex) -- exactly the form pool_registry.json /
    the watchlist / PoolStateStore / the V4 log's topics[1] all use.
    (Before R20-LPAUDIT init_v4_window stored the V4 window under the
    0x-STRIPPED id while every reader used the 0x form, so a V4 window was
    never found by local quoting, needs_refresh() or a ModifyLiquidity
    patch.)"""
    k = (key or "").strip().lower()
    if not k:
        return k
    return k if k.startswith("0x") else "0x" + k


def _pinned_block_from_ref(block_ref: Any, current_block: Optional[int]) -> Optional[int]:
    """The pinned block number when block_ref is a concrete hex block number
    equal to current_block (> 0); None for "latest" / tags / block hashes."""
    if not isinstance(block_ref, str) or not block_ref.startswith("0x") or len(block_ref) >= 66:
        return None
    try:
        n = int(block_ref, 16)
    except ValueError:
        return None
    if n <= 0 or current_block is None or n != current_block:
        return None
    return n


# ---------------------------------------------------------------------------
# V3: standard public view functions (slot0/liquidity/tickBitmap/ticks)
# ---------------------------------------------------------------------------

SEL_SLOT0 = compute_selector("slot0()")
SEL_LIQUIDITY = compute_selector("liquidity()")
SEL_TICK_BITMAP = compute_selector("tickBitmap(int16)")
SEL_TICKS = compute_selector("ticks(int24)")
SEL_TICK_SPACING = compute_selector("tickSpacing()")
SEL_FEE = compute_selector("fee()")  # R20-LQ2: V3 pool's actual swap fee (pips)
SEL_EXTSLOAD = compute_selector("extsload(bytes32)")
# R20-LBATCH: batched bootstrap reads. Multicall3 is deployed at the canonical address on
# RH chain (eth_getCode non-empty, verified 2026-10-01); V4 PoolManager natively has
# extsload(bytes32[]).
MULTICALL3_ADDRESS = "0xcA11bde05977b3631167028862bE2a173976CA11"
SEL_AGGREGATE3 = compute_selector("aggregate3((address,bool,bytes)[])")
SEL_EXTSLOAD_ARRAY = compute_selector("extsload(bytes32[])")
BOOTSTRAP_MODES = ("batch", "legacy")
DEFAULT_MULTICALL_MAX_SUBCALLS = 256

V3_MINT_TOPIC = compute_topic0("Mint(address,address,int24,int24,uint128,uint256,uint256)")
V3_BURN_TOPIC = compute_topic0("Burn(address,int24,int24,uint128,uint256,uint256)")
V4_MODIFY_LIQUIDITY_TOPIC = compute_topic0("ModifyLiquidity(bytes32,address,int24,int24,int256,bytes32)")
RAMSES_FEE_ADJUSTMENT_TOPIC = compute_topic0("FeeAdjustment(uint24,uint24)")

from tools.shadow.slipstream_fee import (
    DEFAULT_FACTORY_PARAMS,
    DEFAULT_MODULE_FOR_FACTORY,
    SEL_DEFAULT_FEE_CAP,
    SEL_DEFAULT_SCALING_FACTOR,
    SEL_DYNAMIC_FEE_CONFIG,
    SEL_SECONDS_AGO,
    SEL_SWAP_FEE_MODULE,
    SEL_TICK_SPACING_TO_FEE,
    WINDOW_SECONDS,
)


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


# ---------------------------------------------------------------------------
# R20-LBATCH: minimal ABI codecs for Multicall3.aggregate3 and extsload(bytes32[])
# ---------------------------------------------------------------------------

def _pad32(b: bytes) -> bytes:
    return b + b"\x00" * ((-len(b)) % 32)


def encode_aggregate3(calls: List[Tuple[str, bytes]]) -> str:
    """calldata (0x-hex) for Multicall3.aggregate3((address target,bool allowFailure,bytes callData)[])
    with allowFailure=true for every sub-call."""
    n = len(calls)
    elems: List[bytes] = []
    for target, cd in calls:
        tgt = bytes.fromhex(target[2:] if target.startswith("0x") else target).rjust(32, b"\x00")
        body = tgt + (1).to_bytes(32, "big") + (0x60).to_bytes(32, "big") + len(cd).to_bytes(32, "big") + _pad32(cd)
        elems.append(body)
    offsets: List[int] = []
    cur = 32 * n
    for e in elems:
        offsets.append(cur)
        cur += len(e)
    arr = n.to_bytes(32, "big") + b"".join(o.to_bytes(32, "big") for o in offsets) + b"".join(elems)
    return SEL_AGGREGATE3 + ((0x20).to_bytes(32, "big") + arr).hex()


def decode_aggregate3(result_hex: str) -> List[Tuple[bool, bytes]]:
    """Decode aggregate3's Result[] return value. Raises ValueError on any malformed/truncated payload."""
    try:
        data = bytes.fromhex(result_hex[2:] if result_hex.startswith("0x") else result_hex)
    except ValueError as e:
        raise ValueError(f"non-hex multicall result: {e}") from e

    def word(off: int) -> int:
        if off < 0 or off + 32 > len(data):
            raise ValueError("multicall result truncated")
        return int.from_bytes(data[off:off + 32], "big")

    arr = word(0)
    n = word(arr)
    if n > 1 << 20:
        raise ValueError("multicall result absurd length")
    base = arr + 32
    out: List[Tuple[bool, bytes]] = []
    for i in range(n):
        tup = base + word(base + 32 * i)
        success = word(tup) != 0
        rd_off = tup + word(tup + 32)
        rd_len = word(rd_off)
        if rd_off + 32 + rd_len > len(data):
            raise ValueError("multicall result truncated (returnData)")
        out.append((success, data[rd_off + 32:rd_off + 32 + rd_len]))
    return out


def encode_extsload_array(slots: List[bytes]) -> str:
    """calldata (0x-hex) for PoolManager.extsload(bytes32[] slots)."""
    return SEL_EXTSLOAD_ARRAY + ((0x20).to_bytes(32, "big") + len(slots).to_bytes(32, "big") + b"".join(slots)).hex()


def decode_bytes32_array(result_hex: str) -> List[bytes]:
    """Decode an ABI `bytes32[]` return value. Raises ValueError on a malformed payload."""
    try:
        data = bytes.fromhex(result_hex[2:] if result_hex.startswith("0x") else result_hex)
    except ValueError as e:
        raise ValueError(f"non-hex extsload result: {e}") from e
    if len(data) < 64:
        raise ValueError("extsload result truncated")
    off = int.from_bytes(data[0:32], "big")
    if off + 32 > len(data):
        raise ValueError("extsload result truncated (offset)")
    n = int.from_bytes(data[off:off + 32], "big")
    if n > 1 << 20 or off + 32 + 32 * n > len(data):
        raise ValueError("extsload result truncated (items)")
    return [data[off + 32 + 32 * i:off + 64 + 32 * i] for i in range(n)]


def _sub_hex(success: bool, rd: bytes) -> Optional[str]:
    """A multicall sub-result in the SAME shape _eth_call_raw returns: None for a failed or empty
    ("0x") sub-call, else 0x-hex."""
    if not success or not rd:
        return None
    return "0x" + rd.hex()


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


def clamp_tick_window(raw_min: int, raw_max: int, tick_spacing: int) -> Tuple[int, int]:
    """Clamps window bounds to valid [MIN_TICK, MAX_TICK], aligned to tickSpacing."""
    ts = max(1, tick_spacing)
    min_bound = -((-MIN_TICK) // ts) * ts
    max_bound = (MAX_TICK // ts) * ts
    return max(min_bound, raw_min), min(max_bound, raw_max)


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
    # R20-LPAUDIT: real bootstrap eth_call count incurred for this window
    bootstrap_calls: int = 0
    # R20-LPAUDIT: the block this window's snapshot was pinned to (every
    # eth_call used block_ref=hex(pinned_block)); None for a "latest" window
    # (the legacy local-mode bootstrap). Mint/Burn/ModifyLiquidity gating is
    # only meaningful -- and only enabled -- for a pinned window.
    pinned_block: Optional[int] = None
    # R20-LPAUDIT: (block, logIndex) of every Mint/Burn/ModifyLiquidity already
    # applied on top of the snapshot (bounded; duplicate/replay guard).
    applied_event_ids: Set[Tuple[int, int]] = field(default_factory=set)
    applied_event_max_block: int = 0
    # R20-LPAUDIT: multiplier on the store's refresh interval (random +/- jitter so a batch of
    # windows bootstrapped together does not expire and refresh together). 1.0 = none.
    refresh_jitter: float = 1.0
    # R20-LQFIX: V4 slot0 fee fields read at bootstrap (None for V3 / when not
    # read). v4-core Slot0 packs sqrtPriceX96(160) | tick(24, bit 160) |
    # protocolFee(24, bit 184) | lpFee(24, bit 208). protocolFee holds TWO 12-bit
    # fees: low 12 bits = zeroForOne, high 12 bits = oneForZero. The effective
    # per-direction swapFee is computed in local_quote.v4_effective_fee_pips.
    v4_protocol_fee: Optional[int] = None
    v4_lp_fee: Optional[int] = None
    # R20-LQ2: V3 actual swap fee (pips) read via fee() in the batch bootstrap step 1 (allowFailure).
    # None = not read (feature off / legacy bootstrap) OR the sub-call failed -> the registry `fee_pips`
    # stays in force. When not None, local quoting of this V3 pool uses it instead of the registry fee.
    onchain_fee_pips: Optional[int] = None
    onchain_fee_margin_pips: int = 0
    onchain_fee_attempted: bool = False
    onchain_fee_required: bool = False
    fee_last_confirmed_monotonic_ns: Optional[int] = None
    fee_source: str = "onchain_fee()"
    last_fee_event_id: Optional[Tuple[int, int]] = None
    slipstream_cfg: Optional[Tuple[int, int, int]] = None
    slipstream_module: Optional[str] = None
    slipstream_tick_spacing_fee: int = 0
    slipstream_default_cap: int = 10000
    slipstream_default_scale: int = 10_000_000
    revision: int = 0  # bumped by every applied Mint/Burn/ModifyLiquidity (per-window dedup fingerprint)

    @property
    def effective_onchain_fee_pips(self) -> Optional[int]:
        if self.onchain_fee_pips is None:
            return None
        return self.onchain_fee_pips + self.onchain_fee_margin_pips


class LocalStateStore:
    """
    pool_key(lower) -> LocalTickWindow, for V3/V4 pools only (V2 needs no
    tick window -- its whole state is the reserve pair already tracked by
    PoolStateStore).
    """

    def __init__(
        self, refresh_interval_seconds: float = 300.0, half_width_words: int = 8,
        bootstrap_mode: str = "legacy", multicall_max_subcalls: int = DEFAULT_MULTICALL_MAX_SUBCALLS,
        read_v3_fee: bool = False,
        slipstream_params_refresh_s: Optional[float] = None,
    ) -> None:
        self.windows: Dict[str, LocalTickWindow] = {}
        self.refresh_interval_seconds = refresh_interval_seconds
        self.slipstream_params_refresh_s = float(slipstream_params_refresh_s) if slipstream_params_refresh_s is not None else refresh_interval_seconds
        self.half_width_words = half_width_words
        # R20-LBATCH: "legacy" = one eth_call per tickSpacing/slot0/liquidity/word/tick (the
        # original path, kept for fallback / A-B comparison); "batch" = Multicall3.aggregate3
        # (V3) / extsload(bytes32[]) (V4), at most 3 steps per pool, every step at the SAME block_ref.
        if bootstrap_mode not in BOOTSTRAP_MODES:
            raise ValueError(f"bootstrap_mode must be one of {BOOTSTRAP_MODES}, got {bootstrap_mode!r}")
        self.bootstrap_mode = bootstrap_mode
        self.multicall_max_subcalls = max(1, int(multicall_max_subcalls))
        # R20-LQ2: batch mode only; adds a fee() sub-call (allowFailure) to V3 step 1. Default False =
        # byte-identical requests to before (off mode / --quote-mode local never enable it).
        self.read_v3_fee = bool(read_v3_fee)
        self.fee_subcall_failures = 0  # fee() sub-calls that failed (NOT counted in multicall_subcall_failures)
        # R20-LBATCH: sub-calls (V3) / storage slots (V4) submitted in batched requests, those that
        # came back success=false (V3 only), and batched requests that failed as a whole (RPC error).
        self.multicall_subcalls = 0
        self.multicall_subcall_failures = 0
        self.multicall_rpc_failures = 0
        self.batch_decode_errors = 0
        self.last_batch_decode_error = ""
        self.mint_burn_applied = 0
        # R20-LPAUDIT: Mint/Burn/ModifyLiquidity gating counters (pinned windows only)
        self.strict_pinned = False  # audit mode: refuse to patch an unpinned ("latest") window
        self.mint_burn_skipped_stale_block = 0  # block <= snapshot block
        self.mint_burn_skipped_duplicate = 0  # exact (block, logIndex) already applied
        self.mint_burn_skipped_unpinned = 0
        self.mint_burn_skipped_no_block = 0
        self.mint_burn_liquidity_already_in_state = 0  # event older than the state's last Swap log
        self.bootstrap_calls = 0
        # Count of ticks the bitmap flagged as initialized but ticks()/
        # extsload showed liquidityGross==0 for, at the same block -- see
        # _scan_v3_bitmap's comment. Excluded from the ticks dict rather
        # than trusted with a fabricated liquidityNet=0.
        self.phantom_ticks_excluded = 0
        self._slipstream_module_verified: Dict[str, bool] = {}
        self._slipstream_module_verified_at: Dict[str, float] = {}
        self.slipstream_params_mismatch_count = 0
        self.slipstream_params_read_failures = 0
        self.slipstream_base_fee_read_failures = 0

    # ---- bootstrap / refresh (eth_call, off the per-signal hot path) ----

    def init_v3_window(
        self, client: Any, pool_addr: str, tick_spacing: Optional[int], fee_pips: int,
        block_ref: Any = "latest", current_block: Optional[int] = None,
        read_fee: Optional[bool] = None, fee_required: bool = False,
        slipstream_factory: Optional[str] = None,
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
        if self.bootstrap_mode == "batch":
            return self._init_v3_window_batch(
                client, pool_addr, tick_spacing, fee_pips, block_ref, current_block,
                read_fee=read_fee, fee_required=fee_required,
                slipstream_factory=slipstream_factory,
            )
        pool_addr = canonical_pool_key(pool_addr)
        start_calls = self.bootstrap_calls
        if tick_spacing is None:
            ts_raw, ts_err = _eth_call_raw(client, pool_addr, SEL_TICK_SPACING, block_ref)
            self.bootstrap_calls += 1
            if ts_raw is None:
                reason = "TICKSPACING_CALL_FAILED" + (f": {ts_err}" if ts_err else "")
                win = LocalTickWindow(tick_spacing=1, fee_pips=fee_pips, initialized=False,
                                       init_reason=reason, bootstrap_calls=self.bootstrap_calls - start_calls,
                                       pinned_block=_pinned_block_from_ref(block_ref, current_block))
                self.windows[pool_addr] = win
                return win
            tick_spacing = _to_signed(int(ts_raw, 16), 24)
        slot0_raw, slot0_err = _eth_call_raw(client, pool_addr, SEL_SLOT0, block_ref)
        self.bootstrap_calls += 1
        if slot0_raw is None or len(slot0_raw) < 2 + 64:
            reason = "SLOT0_CALL_FAILED" + (f": {slot0_err}" if slot0_err else "")
            win = LocalTickWindow(tick_spacing=tick_spacing, fee_pips=fee_pips, initialized=False,
                                   init_reason=reason, bootstrap_calls=self.bootstrap_calls - start_calls,
                                       pinned_block=_pinned_block_from_ref(block_ref, current_block))
            self.windows[pool_addr] = win
            return win
        raw = bytes.fromhex(slot0_raw[2:])
        sqrt_price_x96 = int.from_bytes(raw[0:32], "big")
        tick = _to_signed(int.from_bytes(raw[32:64], "big"), 24)

        liq_raw = _eth_call(client, pool_addr, SEL_LIQUIDITY, block_ref)
        self.bootstrap_calls += 1
        liquidity = int(liq_raw, 16) if liq_raw else 0

        tick_index = tick // tick_spacing if tick_spacing else tick
        ticks, min_t, max_t, phantom_count = self._scan_v3_bitmap(client, pool_addr, tick_index, tick_spacing, block_ref)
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
                bootstrap_calls=self.bootstrap_calls - start_calls,
                pinned_block=_pinned_block_from_ref(block_ref, current_block),
            )
            self.windows[pool_addr] = win
            return win

        win = LocalTickWindow(
            ticks=ticks, min_observed_tick=min_t, max_observed_tick=max_t,
            tick_spacing=tick_spacing, fee_pips=fee_pips, initialized=True,
            last_refresh_block=current_block, last_refresh_monotonic_ns=time.monotonic_ns(),
            init_reason="OK", sqrt_price_x96=sqrt_price_x96, tick=tick, liquidity=liquidity,
            bootstrap_calls=self.bootstrap_calls - start_calls,
            pinned_block=_pinned_block_from_ref(block_ref, current_block),
        )
        self.windows[pool_addr] = win
        return win

    def _scan_v3_bitmap(
        self, client: Any, pool_addr: str, tick_index: int, tick_spacing: int, block_ref: Any,
    ) -> Tuple[Dict[int, int], int, int, int]:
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

        lo_word = center_word - self.half_width_words
        hi_word = center_word + self.half_width_words
        min_observed = lo_word * 256 * tick_spacing
        max_observed = (hi_word * 256 + 255) * tick_spacing
        min_observed, max_observed = clamp_tick_window(min_observed, max_observed, tick_spacing)
        return ticks, min_observed, max_observed, phantom_count

    def init_v4_window(
        self, client: Any, pool_id_hex: str, pool_manager_addr: str, tick_spacing: int, fee_pips: int,
        block_ref: Any = "latest", current_block: Optional[int] = None,
    ) -> LocalTickWindow:
        if self.bootstrap_mode == "batch":
            return self._init_v4_window_batch(
                client, pool_id_hex, pool_manager_addr, tick_spacing, fee_pips, block_ref, current_block,
            )
        pool_id_hex = pool_id_hex.lower().replace("0x", "")
        start_calls = self.bootstrap_calls
        pool_id_bytes = bytes.fromhex(pool_id_hex.rjust(64, "0"))
        state_slot = _keccak256(pool_id_bytes + V4_POOLS_BASE_SLOT.to_bytes(32, "big"))
        state_slot_int = int.from_bytes(state_slot, "big")

        slot0_raw, slot0_err = self._extsload_raw(client, pool_manager_addr, state_slot, block_ref)
        self.bootstrap_calls += 1
        if slot0_raw is None:
            reason = "V4_SLOT0_EXTSLOAD_FAILED" + (f": {slot0_err}" if slot0_err else "")
            win = LocalTickWindow(tick_spacing=tick_spacing, fee_pips=fee_pips, initialized=False,
                                   init_reason=reason, bootstrap_calls=self.bootstrap_calls - start_calls,
                                       pinned_block=_pinned_block_from_ref(block_ref, current_block))
            self.windows[canonical_pool_key(pool_id_hex)] = win
            return win
        val = int(slot0_raw, 16)
        sqrt_price_x96 = val & ((1 << 160) - 1)
        tick = _to_signed((val >> 160) & ((1 << 24) - 1), 24)
        # R20-LQFIX: bit 184..207 = protocolFee (2 x 12 bit), bit 208..231 = lpFee
        # (v4-core Slot0.sol PROTOCOL_FEE_OFFSET=184 / LP_FEE_OFFSET=208). These were
        # previously dropped, so V4 legs were quoted with the registry LP fee only.
        v4_protocol_fee = (val >> 184) & ((1 << 24) - 1)
        v4_lp_fee = (val >> 208) & ((1 << 24) - 1)

        liquidity_slot = (state_slot_int + 3).to_bytes(32, "big")
        liq_raw = self._extsload(client, pool_manager_addr, liquidity_slot, block_ref)
        self.bootstrap_calls += 1
        liquidity = int(liq_raw, 16) if liq_raw else 0

        ticks_base_slot = (state_slot_int + V4_TICKS_OFFSET).to_bytes(32, "big")
        bitmap_base_slot = (state_slot_int + V4_TICK_BITMAP_OFFSET).to_bytes(32, "big")

        tick_index = tick // tick_spacing if tick_spacing else tick
        ticks, min_t, max_t, phantom_count = self._scan_v4_bitmap(
            client, pool_manager_addr, tick_index, tick_spacing, bitmap_base_slot, ticks_base_slot, block_ref,
        )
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
                v4_protocol_fee=v4_protocol_fee, v4_lp_fee=v4_lp_fee,
                bootstrap_calls=self.bootstrap_calls - start_calls,
                pinned_block=_pinned_block_from_ref(block_ref, current_block),
            )
            self.windows[canonical_pool_key(pool_id_hex)] = win
            return win

        win = LocalTickWindow(
            ticks=ticks, min_observed_tick=min_t, max_observed_tick=max_t,
            tick_spacing=tick_spacing, fee_pips=fee_pips, initialized=True,
            last_refresh_block=current_block, last_refresh_monotonic_ns=time.monotonic_ns(),
            init_reason="OK", sqrt_price_x96=sqrt_price_x96, tick=tick, liquidity=liquidity,
            v4_protocol_fee=v4_protocol_fee, v4_lp_fee=v4_lp_fee,
            bootstrap_calls=self.bootstrap_calls - start_calls,
            pinned_block=_pinned_block_from_ref(block_ref, current_block),
        )
        self.windows[canonical_pool_key(pool_id_hex)] = win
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
    ) -> Tuple[Dict[int, int], int, int, int]:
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

        lo_word = center_word - self.half_width_words
        hi_word = center_word + self.half_width_words
        min_observed = lo_word * 256 * tick_spacing
        max_observed = (hi_word * 256 + 255) * tick_spacing
        min_observed, max_observed = clamp_tick_window(min_observed, max_observed, tick_spacing)
        return ticks, min_observed, max_observed, phantom_count

    # ---- R20-LBATCH: batched bootstrap (Multicall3 for V3, extsload(bytes32[]) for V4) ----
    #
    # Same decoding, same failure reasons, same phantom-tick rule as the legacy one-call-per-field
    # path above (see tools/test_shadow_local_batch.py: identical windows from identical fake
    # chain state). Every request of one window uses the one block_ref passed in.
    #
    # Deliberate difference: when a WHOLE step-2/3 request fails (RPC error / 429 /
    # RATE_LIMITED_LOCAL / undecodable), the window is marked NOT initialized
    # (TICK_BITMAP_CALL_FAILED / TICKS_CALL_FAILED / V4_*_EXTSLOAD_FAILED) instead of silently
    # becoming an initialized window with holes (what N independent failed legacy calls would
    # produce). A single failed sub-call (allowFailure) is skipped exactly like a failed legacy call.

    def _batched_requests(
        self, client: Any, to: str, items: List[Any], build: Any, parse: Any, block_ref: Any,
    ) -> Tuple[Optional[List[Any]], Optional[str]]:
        """Send `items` in chunks of <= self.multicall_max_subcalls. build(chunk) -> calldata,
        parse(result_hex, n) -> list of n sub-results. Returns (results_for_all_items, None) or
        (None, error) as soon as any chunk fails as a whole."""
        out: List[Any] = []
        step = self.multicall_max_subcalls
        for i in range(0, len(items), step):
            chunk = items[i:i + step]
            raw, err = _eth_call_raw(client, to, build(chunk), block_ref)
            self.bootstrap_calls += 1
            self.multicall_subcalls += len(chunk)
            if raw is None:
                self.multicall_rpc_failures += 1
                return None, (err or "EMPTY_BATCH_RESULT")
            try:
                parsed = parse(raw, len(chunk))
            except ValueError as e:
                self.multicall_rpc_failures += 1
                # R20-LBATCH (review MINOR-2): FIXED reason text (no variable numbers -> no group
                # explosion in analyze_local_audit); the detail is kept on the store for logs/tests.
                self.batch_decode_errors += 1
                self.last_batch_decode_error = str(e)
                return None, "BATCH_DECODE_ERROR"
            out.extend(parsed)
        return out, None

    def _multicall3(
        self, client: Any, calls: List[Tuple[str, bytes]], block_ref: Any,
    ) -> Tuple[Optional[List[Tuple[bool, bytes]]], Optional[str]]:
        def parse(raw: str, n: int) -> List[Tuple[bool, bytes]]:
            res = decode_aggregate3(raw)
            if len(res) != n:
                raise ValueError(f"multicall returned {len(res)} results for {n} calls")
            self.multicall_subcall_failures += sum(1 for ok, _ in res if not ok)
            return res
        return self._batched_requests(
            client, MULTICALL3_ADDRESS, calls, lambda ch: encode_aggregate3(ch), parse, block_ref,
        )

    def _extsload_many(
        self, client: Any, pool_manager_addr: str, slots: List[bytes], block_ref: Any,
    ) -> Tuple[Optional[List[bytes]], Optional[str]]:
        def parse(raw: str, n: int) -> List[bytes]:
            res = decode_bytes32_array(raw)
            if len(res) != n:
                raise ValueError(f"extsload returned {len(res)} words for {n} slots")
            return res
        return self._batched_requests(
            client, pool_manager_addr, slots, lambda ch: encode_extsload_array(ch), parse, block_ref,
        )

    def _init_v3_window_batch(
        self, client: Any, pool_addr: str, tick_spacing: Optional[int], fee_pips: int,
        block_ref: Any, current_block: Optional[int],
        read_fee: Optional[bool] = None, fee_required: bool = False,
        slipstream_factory: Optional[str] = None,
    ) -> LocalTickWindow:
        pool_addr = canonical_pool_key(pool_addr)
        start_calls = self.bootstrap_calls
        pinned_block = _pinned_block_from_ref(block_ref, current_block)
        do_read_fee = self.read_v3_fee if read_fee is None else bool(read_fee)

        def fail(reason: str, ts: int) -> LocalTickWindow:
            win = LocalTickWindow(tick_spacing=ts, fee_pips=fee_pips, initialized=False, init_reason=reason,
                                   bootstrap_calls=self.bootstrap_calls - start_calls, pinned_block=pinned_block,
                                   onchain_fee_attempted=do_read_fee, onchain_fee_required=bool(fee_required))
            self.windows[pool_addr] = win
            return win

        # step 1: tickSpacing (if unknown) + slot0 + liquidity, one aggregate3
        calls1: List[Tuple[str, bytes]] = []
        if tick_spacing is None:
            calls1.append((pool_addr, bytes.fromhex(SEL_TICK_SPACING[2:])))
        calls1.append((pool_addr, bytes.fromhex(SEL_SLOT0[2:])))
        calls1.append((pool_addr, bytes.fromhex(SEL_LIQUIDITY[2:])))
        if do_read_fee:
            calls1.append((pool_addr, bytes.fromhex(SEL_FEE[2:])))  # R20-LQ2: last, so existing indices hold

        slip_cfg_idx: Optional[int] = None
        slip_mod_idx: Optional[int] = None
        slip_mod: Optional[str] = None
        slip_def_cap = 10000
        slip_def_scale = 10_000_000
        if slipstream_factory:
            fac_lower = slipstream_factory.lower()
            def_p = DEFAULT_FACTORY_PARAMS.get(fac_lower, {})
            slip_def_cap = def_p.get("cap", 10000)
            slip_def_scale = def_p.get("scale", 10_000_000)
            slip_mod = DEFAULT_MODULE_FOR_FACTORY.get(fac_lower)
            slip_mod_idx = len(calls1)
            calls1.append((slipstream_factory, bytes.fromhex(SEL_SWAP_FEE_MODULE[2:])))
            if slip_mod is not None:
                slip_cfg_idx = len(calls1)
                p_pad = pool_addr[2:].rjust(64, "0")
                calls1.append((slip_mod, bytes.fromhex(SEL_DYNAMIC_FEE_CONFIG[2:] + p_pad)))

        res1, err1 = self._multicall3(client, calls1, block_ref)
        if res1 is None:
            if tick_spacing is None:
                return fail("TICKSPACING_CALL_FAILED" + (f": {err1}" if err1 else ""), 1)
            return fail("SLOT0_CALL_FAILED" + (f": {err1}" if err1 else ""), tick_spacing)
        # R20-LQ2: fee() is best-effort. A failed / short / out-of-range answer keeps the registry fee and
        # never fails the window; its failure is counted apart from the slot0/tick sub-call failures.
        onchain_fee: Optional[int] = None
        if do_read_fee:
            fee_call_idx = 3 if tick_spacing is None else 2
            fee_ok, fee_rd = res1[fee_call_idx]
            fee_raw = _sub_hex(fee_ok, fee_rd)
            if fee_raw is not None and len(fee_raw) >= 2 + 64:
                fv = int(fee_raw[:66], 16)
                if 0 <= fv < PIPS_DENOMINATOR_V3:
                    onchain_fee = fv
            if onchain_fee is None:
                self.fee_subcall_failures += 1
                if not fee_ok:
                    self.multicall_subcall_failures -= 1  # parse() counted it; keep that counter about slot0/ticks

        slip_cfg: Optional[Tuple[int, int, int]] = None
        if slipstream_factory and res1:
            if slip_mod_idx is not None and slip_mod_idx < len(res1):
                m_ok, m_rd = res1[slip_mod_idx]
                m_raw = _sub_hex(m_ok, m_rd)
                onchain_mod: Optional[str] = None
                if m_raw and len(m_raw) >= 66:
                    onchain_mod = "0x" + m_raw[-40:].lower()
                expected_mod = DEFAULT_MODULE_FOR_FACTORY.get(fac_lower)
                if expected_mod is not None:
                    if not m_ok or onchain_mod is None or onchain_mod != expected_mod.lower():
                        self.slipstream_params_mismatch_count += 1
                        logger.warning(
                            "Slipstream swapFeeModule mismatch for factory %s: onchain=%s expected=%s",
                            slipstream_factory, onchain_mod, expected_mod,
                        )
                        return fail("SLIPSTREAM_PARAMS_MISMATCH: MODULE_MISMATCH", 1 if tick_spacing is None else tick_spacing)
                elif onchain_mod:
                    slip_mod = onchain_mod
            if slip_cfg_idx is not None and slip_cfg_idx < len(res1):
                c_ok, c_rd = res1[slip_cfg_idx]
                c_raw = _sub_hex(c_ok, c_rd)
                if c_raw and len(c_raw) >= 2 + 64 * 3:
                    h = c_raw[2:]
                    slip_cfg = (
                        int(h[0:64], 16),
                        int(h[64:128], 16),
                        int(h[128:192], 16),
                    )
        k = 0
        if tick_spacing is None:
            ts_ok, ts_rd = res1[0]
            k = 1
            ts_raw = _sub_hex(ts_ok, ts_rd)
            if ts_raw is None:
                return fail("TICKSPACING_CALL_FAILED" + ("" if ts_ok else ": MULTICALL_SUBCALL_FAILED"), 1)
            tick_spacing = _to_signed(int(ts_raw, 16), 24)
        slot0_raw = _sub_hex(*res1[k])
        if slot0_raw is None or len(slot0_raw) < 2 + 64:
            return fail("SLOT0_CALL_FAILED" + ("" if res1[k][0] else ": MULTICALL_SUBCALL_FAILED"), tick_spacing)
        raw = bytes.fromhex(slot0_raw[2:])
        sqrt_price_x96 = int.from_bytes(raw[0:32], "big")
        tick = _to_signed(int.from_bytes(raw[32:64], "big"), 24)
        liq_raw = _sub_hex(*res1[k + 1])
        if liq_raw is None or len(liq_raw) < 2 + 64:
            # R20-LBATCH (review MAJOR-2): a failed/short liquidity() sub-call fails the WHOLE window.
            # Never write liquidity=0 into the window (and from there into PoolState.liquidity).
            return fail("SLOT0_CALL_FAILED: LIQUIDITY_SUBCALL_FAILED", tick_spacing)
        liquidity = int(liq_raw, 16)

        # F5: Verify module parameters (defaultFeeCap, defaultScalingFactor, secondsAgo) against model
        if slipstream_factory and slip_mod:
            fac_lower = slipstream_factory.lower()
            ttl = self.slipstream_params_refresh_s if self.slipstream_params_refresh_s is not None else self.refresh_interval_seconds
            now_mono = time.monotonic()
            v_cached = self._slipstream_module_verified.get(slip_mod)
            v_ts = self._slipstream_module_verified_at.get(slip_mod, 0.0)
            if v_cached is True and (now_mono - v_ts < ttl):
                needs_verify = False
            else:
                needs_verify = True

            if needs_verify:
                calls_v = [
                    (slip_mod, bytes.fromhex(SEL_DEFAULT_FEE_CAP[2:])),
                    (slip_mod, bytes.fromhex(SEL_DEFAULT_SCALING_FACTOR[2:])),
                    (slip_mod, bytes.fromhex(SEL_SECONDS_AGO[2:])),
                ]
                res_v, _ = self._multicall3(client, calls_v, block_ref)
                v_ok = False
                v_read_failed = True  # fail-closed (M2): stays True unless all three values were read
                exp_p = DEFAULT_FACTORY_PARAMS.get(fac_lower, {})
                exp_cap = exp_p.get("cap")
                exp_scale = exp_p.get("scale")
                if res_v and len(res_v) == 3 and all(r[0] for r in res_v):
                    r_cap = _sub_hex(*res_v[0])
                    r_scale = _sub_hex(*res_v[1])
                    r_sec = _sub_hex(*res_v[2])
                    if r_cap and r_scale and r_sec:
                        v_read_failed = False
                        chain_cap = int(r_cap[:66], 16)
                        chain_scale = int(r_scale[:66], 16)
                        chain_sec = int(r_sec[:66], 16)
                        if (exp_cap is None or chain_cap == exp_cap) and \
                           (exp_scale is None or chain_scale == exp_scale) and \
                           (chain_sec == WINDOW_SECONDS):
                            v_ok = True
                else:
                    raw_cap, _ = _eth_call_raw(client, slip_mod, SEL_DEFAULT_FEE_CAP, block_ref)
                    self.bootstrap_calls += 1
                    raw_scale, _ = _eth_call_raw(client, slip_mod, SEL_DEFAULT_SCALING_FACTOR, block_ref)
                    self.bootstrap_calls += 1
                    raw_sec, _ = _eth_call_raw(client, slip_mod, SEL_SECONDS_AGO, block_ref)
                    self.bootstrap_calls += 1
                    if raw_cap and raw_scale and raw_sec:
                        v_read_failed = False
                        chain_cap = int(raw_cap[:66], 16)
                        chain_scale = int(raw_scale[:66], 16)
                        chain_sec = int(raw_sec[:66], 16)
                        if (exp_cap is None or chain_cap == exp_cap) and \
                           (exp_scale is None or chain_scale == exp_scale) and \
                           (chain_sec == WINDOW_SECONDS):
                            v_ok = True
                self._slipstream_module_verified[slip_mod] = v_ok
                self._slipstream_module_verified_at[slip_mod] = now_mono
                if not v_ok:
                    self.slipstream_params_mismatch_count += 1
                    if v_read_failed:
                        self.slipstream_params_read_failures += 1
                        return fail("SLIPSTREAM_PARAMS_MISMATCH: READ_FAILED", tick_spacing)
                    return fail("SLIPSTREAM_PARAMS_MISMATCH", tick_spacing)

        # If module was discovered dynamically and cfg wasn't read yet, read it now
        if slipstream_factory and slip_mod and slip_cfg is None:
            p_pad = pool_addr[2:].rjust(64, "0")
            c_raw, _ = _eth_call_raw(client, slip_mod, SEL_DYNAMIC_FEE_CONFIG + p_pad, block_ref)
            self.bootstrap_calls += 1
            if c_raw and len(c_raw) >= 2 + 64 * 3:
                h = c_raw[2:]
                slip_cfg = (
                    int(h[0:64], 16),
                    int(h[64:128], 16),
                    int(h[128:192], 16),
                )

        # If baseFee == 0, fetch tickSpacingToFee(ts)
        slip_tsfee = 0
        if slipstream_factory and slip_cfg and slip_cfg[0] == 0:
            ts_hex = hex(tick_spacing % (1 << 256))[2:].rjust(64, "0")
            ts_raw, _ = _eth_call_raw(client, slipstream_factory, SEL_TICK_SPACING_TO_FEE + ts_hex, block_ref)
            self.bootstrap_calls += 1
            if ts_raw and len(ts_raw) >= 2 + 64:
                slip_tsfee = int(ts_raw[:66], 16)
            if slip_tsfee <= 0:
                self.slipstream_base_fee_read_failures += 1
                global _WARNED_BASE_FEE_UNAVAILABLE
                if not _WARNED_BASE_FEE_UNAVAILABLE:
                    _WARNED_BASE_FEE_UNAVAILABLE = True
                    logger.warning(
                        "Slipstream tickSpacingToFee unavailable or returned zero for factory %s pool %s: fee=%s",
                        slipstream_factory, pool_addr, slip_tsfee,
                    )
                return fail("SLIPSTREAM_BASE_FEE_UNAVAILABLE", tick_spacing)

        tick_index = tick // tick_spacing if tick_spacing else tick
        ticks, min_t, max_t, phantom_count, scan_err = self._scan_v3_bitmap_batch(
            client, pool_addr, tick_index, tick_spacing, block_ref,
        )
        self.phantom_ticks_excluded += phantom_count
        init_reason = "OK"
        initialized = True
        if scan_err is not None:
            initialized, init_reason = False, scan_err
        elif phantom_count > 0:
            initialized, init_reason = False, f"TICK_BITMAP_TICKS_INCONSISTENT:{phantom_count}_phantom_tick(s)"
        win = LocalTickWindow(
            ticks=ticks, min_observed_tick=min_t, max_observed_tick=max_t,
            tick_spacing=tick_spacing, fee_pips=fee_pips, initialized=initialized,
            last_refresh_block=current_block, last_refresh_monotonic_ns=time.monotonic_ns(),
            init_reason=init_reason, sqrt_price_x96=sqrt_price_x96, tick=tick, liquidity=liquidity,
            bootstrap_calls=self.bootstrap_calls - start_calls, pinned_block=pinned_block,
            onchain_fee_pips=onchain_fee, onchain_fee_attempted=do_read_fee,
            onchain_fee_required=bool(fee_required),
            fee_last_confirmed_monotonic_ns=(time.monotonic_ns() if onchain_fee is not None else None),
            fee_source="onchain_fee()",
            slipstream_cfg=slip_cfg,
            slipstream_module=slip_mod,
            slipstream_tick_spacing_fee=slip_tsfee,
            slipstream_default_cap=slip_def_cap,
            slipstream_default_scale=slip_def_scale,
        )
        self.windows[pool_addr] = win
        return win

    def _scan_v3_bitmap_batch(
        self, client: Any, pool_addr: str, tick_index: int, tick_spacing: int, block_ref: Any,
    ) -> Tuple[Dict[int, int], int, int, int, Optional[str]]:
        center_word, _ = _word_pos(tick_index)
        lo_word = center_word - self.half_width_words
        hi_word = center_word + self.half_width_words
        min_observed = lo_word * 256 * tick_spacing
        max_observed = (hi_word * 256 + 255) * tick_spacing
        min_observed, max_observed = clamp_tick_window(min_observed, max_observed, tick_spacing)
        ticks: Dict[int, int] = {}
        words = list(range(lo_word, hi_word + 1))
        calls2 = [
            (pool_addr, bytes.fromhex(SEL_TICK_BITMAP[2:]) + (w & ((1 << 256) - 1)).to_bytes(32, "big"))
            for w in words
        ]
        res2, err2 = self._multicall3(client, calls2, block_ref)
        if res2 is None:
            return ticks, min_observed, max_observed, 0, "TICK_BITMAP_CALL_FAILED" + (f": {err2}" if err2 else "")
        initialized_indices: List[int] = []
        # R20-LBATCH (review MAJOR-2): batch mode is STRICTER than legacy -- any failed / short sub-call
        # in step 2 or 3 fails the whole window closed (legacy silently skipped it, leaving a hole).
        for ok, rd in res2:
            if not ok:
                return ticks, min_observed, max_observed, 0, "TICK_BITMAP_CALL_FAILED: MULTICALL_SUBCALL_FAILED"
            if len(rd) < 32:
                return ticks, min_observed, max_observed, 0, "TICK_BITMAP_CALL_FAILED: SUBCALL_SHORT_RETURNDATA"
        for w, (ok, rd) in zip(words, res2):
            raw = _sub_hex(ok, rd)
            bitmap = int(raw, 16)
            if bitmap == 0:
                continue
            for bit in range(256):
                if (bitmap >> bit) & 1:
                    initialized_indices.append(w * 256 + bit)
        phantom_count = 0
        if initialized_indices:
            # R20-LBATCH: RAW tick (= compressed index * tickSpacing) is the ticks(int24) key -- see
            # the root-cause comment in _scan_v3_bitmap.
            raw_ticks = [idx * tick_spacing for idx in initialized_indices]
            calls3 = [
                (pool_addr, bytes.fromhex(SEL_TICKS[2:]) + (rt & ((1 << 256) - 1)).to_bytes(32, "big"))
                for rt in raw_ticks
            ]
            res3, err3 = self._multicall3(client, calls3, block_ref)
            if res3 is None:
                return ticks, min_observed, max_observed, 0, "TICKS_CALL_FAILED" + (f": {err3}" if err3 else "")
            for ok, rd in res3:
                if not ok:
                    return ticks, min_observed, max_observed, 0, "TICKS_CALL_FAILED: MULTICALL_SUBCALL_FAILED"
                if len(rd) < 64:  # liquidityGross + liquidityNet words are both read
                    return ticks, min_observed, max_observed, 0, "TICKS_CALL_FAILED: SUBCALL_SHORT_RETURNDATA"
            for raw_tick, (ok, rd) in zip(raw_ticks, res3):
                data = rd
                liquidity_gross = int.from_bytes(data[0:32], "big")
                liquidity_net = _to_signed(int.from_bytes(data[32:64], "big"), 128)
                if liquidity_gross == 0:
                    phantom_count += 1
                    continue
                ticks[raw_tick] = liquidity_net
        return ticks, min_observed, max_observed, phantom_count, None

    def _init_v4_window_batch(
        self, client: Any, pool_id_hex: str, pool_manager_addr: str, tick_spacing: int, fee_pips: int,
        block_ref: Any, current_block: Optional[int],
    ) -> LocalTickWindow:
        pool_id_hex = pool_id_hex.lower().replace("0x", "")
        start_calls = self.bootstrap_calls
        pinned_block = _pinned_block_from_ref(block_ref, current_block)
        pool_id_bytes = bytes.fromhex(pool_id_hex.rjust(64, "0"))
        state_slot = _keccak256(pool_id_bytes + V4_POOLS_BASE_SLOT.to_bytes(32, "big"))
        state_slot_int = int.from_bytes(state_slot, "big")
        wkey = canonical_pool_key(pool_id_hex)

        # step 1: slot0 (+0) and liquidity (+3), ONE extsload(bytes32[])
        liquidity_slot = (state_slot_int + 3).to_bytes(32, "big")
        res1, err1 = self._extsload_many(client, pool_manager_addr, [state_slot, liquidity_slot], block_ref)
        if res1 is None:
            reason = "V4_SLOT0_EXTSLOAD_FAILED" + (f": {err1}" if err1 else "")
            win = LocalTickWindow(tick_spacing=tick_spacing, fee_pips=fee_pips, initialized=False,
                                   init_reason=reason, bootstrap_calls=self.bootstrap_calls - start_calls,
                                   pinned_block=pinned_block)
            self.windows[wkey] = win
            return win
        val = int.from_bytes(res1[0], "big")
        sqrt_price_x96 = val & ((1 << 160) - 1)
        tick = _to_signed((val >> 160) & ((1 << 24) - 1), 24)
        v4_protocol_fee = (val >> 184) & ((1 << 24) - 1)
        v4_lp_fee = (val >> 208) & ((1 << 24) - 1)
        liquidity = int.from_bytes(res1[1], "big")

        ticks_base_slot = (state_slot_int + V4_TICKS_OFFSET).to_bytes(32, "big")
        bitmap_base_slot = (state_slot_int + V4_TICK_BITMAP_OFFSET).to_bytes(32, "big")
        tick_index = tick // tick_spacing if tick_spacing else tick
        ticks, min_t, max_t, phantom_count, scan_err = self._scan_v4_bitmap_batch(
            client, pool_manager_addr, tick_index, tick_spacing, bitmap_base_slot, ticks_base_slot, block_ref,
        )
        self.phantom_ticks_excluded += phantom_count
        init_reason = "OK"
        initialized = True
        if scan_err is not None:
            initialized, init_reason = False, scan_err
        elif phantom_count > 0:
            initialized, init_reason = False, f"TICK_BITMAP_TICKS_INCONSISTENT:{phantom_count}_phantom_tick(s)"
        win = LocalTickWindow(
            ticks=ticks, min_observed_tick=min_t, max_observed_tick=max_t,
            tick_spacing=tick_spacing, fee_pips=fee_pips, initialized=initialized,
            last_refresh_block=current_block, last_refresh_monotonic_ns=time.monotonic_ns(),
            init_reason=init_reason, sqrt_price_x96=sqrt_price_x96, tick=tick, liquidity=liquidity,
            v4_protocol_fee=v4_protocol_fee, v4_lp_fee=v4_lp_fee,
            bootstrap_calls=self.bootstrap_calls - start_calls, pinned_block=pinned_block,
        )
        self.windows[wkey] = win
        return win

    def _scan_v4_bitmap_batch(
        self, client: Any, pool_manager_addr: str, tick_index: int, tick_spacing: int,
        bitmap_base_slot: bytes, ticks_base_slot: bytes, block_ref: Any,
    ) -> Tuple[Dict[int, int], int, int, int, Optional[str]]:
        center_word, _ = _word_pos(tick_index)
        lo_word = center_word - self.half_width_words
        hi_word = center_word + self.half_width_words
        min_observed = lo_word * 256 * tick_spacing
        max_observed = (hi_word * 256 + 255) * tick_spacing
        min_observed, max_observed = clamp_tick_window(min_observed, max_observed, tick_spacing)
        ticks: Dict[int, int] = {}
        words = list(range(lo_word, hi_word + 1))
        # slot derivation identical to _scan_v4_bitmap (formula untouched)
        slots2 = [_keccak256((w & ((1 << 256) - 1)).to_bytes(32, "big") + bitmap_base_slot) for w in words]
        res2, err2 = self._extsload_many(client, pool_manager_addr, slots2, block_ref)
        if res2 is None:
            return ticks, min_observed, max_observed, 0, "V4_TICK_BITMAP_EXTSLOAD_FAILED" + (f": {err2}" if err2 else "")
        initialized_indices: List[int] = []
        for w, word_b in zip(words, res2):
            bitmap = int.from_bytes(word_b, "big")
            if bitmap == 0:
                continue
            for bit in range(256):
                if (bitmap >> bit) & 1:
                    initialized_indices.append(w * 256 + bit)
        phantom_count = 0
        if initialized_indices:
            raw_ticks = [idx * tick_spacing for idx in initialized_indices]
            slots3 = [_keccak256(_int24_word(rt) + ticks_base_slot) for rt in raw_ticks]
            res3, err3 = self._extsload_many(client, pool_manager_addr, slots3, block_ref)
            if res3 is None:
                return ticks, min_observed, max_observed, 0, "V4_TICKS_EXTSLOAD_FAILED" + (f": {err3}" if err3 else "")
            for raw_tick, word_b in zip(raw_ticks, res3):
                word_val = int.from_bytes(word_b, "big")
                liquidity_gross = word_val & ((1 << 128) - 1)
                liquidity_net = _to_signed((word_val >> 128) & ((1 << 128) - 1), 128)
                if liquidity_gross == 0:
                    phantom_count += 1
                    continue
                ticks[raw_tick] = liquidity_net
        return ticks, min_observed, max_observed, phantom_count, None

    # ---- incremental, zero-network updates ----

    def needs_refresh(self, pool_key: str, current_block: Optional[int], refresh_interval_seconds: Optional[float] = None) -> bool:
        win = self.windows.get(canonical_pool_key(pool_key))
        if win is None or not win.initialized:
            return True
        if win.last_refresh_monotonic_ns is None:
            return True
        interval = self.refresh_interval_seconds if refresh_interval_seconds is None else float(refresh_interval_seconds)
        age_s = (time.monotonic_ns() - win.last_refresh_monotonic_ns) / 1e9
        return age_s >= interval * win.refresh_jitter

    def apply_v3_mint(
        self, pool_key: str, tick_lower: int, tick_upper: int, amount: int,
        block_number: Optional[int] = None, current_tick: Optional[int] = None,
        state: Optional[Any] = None, log_index: Optional[int] = None,
    ) -> bool:
        return self._apply_liquidity_delta(
            pool_key, tick_lower, tick_upper, amount,
            block_number=block_number, current_tick=current_tick, state=state, log_index=log_index,
        )

    def apply_v3_burn(
        self, pool_key: str, tick_lower: int, tick_upper: int, amount: int,
        block_number: Optional[int] = None, current_tick: Optional[int] = None,
        state: Optional[Any] = None, log_index: Optional[int] = None,
    ) -> bool:
        return self._apply_liquidity_delta(
            pool_key, tick_lower, tick_upper, -amount,
            block_number=block_number, current_tick=current_tick, state=state, log_index=log_index,
        )

    def apply_v4_modify_liquidity(
        self, pool_key: str, tick_lower: int, tick_upper: int, liquidity_delta: int,
        block_number: Optional[int] = None, current_tick: Optional[int] = None,
        state: Optional[Any] = None, log_index: Optional[int] = None,
    ) -> bool:
        return self._apply_liquidity_delta(
            pool_key, tick_lower, tick_upper, liquidity_delta,
            block_number=block_number, current_tick=current_tick, state=state, log_index=log_index,
        )

    def _apply_liquidity_delta(
        self, pool_key: str, tick_lower: int, tick_upper: int, delta: int,
        block_number: Optional[int] = None, current_tick: Optional[int] = None,
        state: Optional[Any] = None, log_index: Optional[int] = None,
    ) -> bool:
        """Pool._updatePosition's tick-boundary bookkeeping (Uniswap V3/V4
        core, identical in both): adding `delta` liquidity over
        [tick_lower, tick_upper) flips liquidityNet at the lower bound by
        +delta and at the upper bound by -delta. Zero network I/O. Returns
        False (no-op) if this pool has no bootstrapped window yet.

        R20-LPAUDIT gating, three modes:
          * legacy (window.pinned_block is None and not self.strict_pinned):
            exactly the pre-R20-LPAUDIT behaviour -- patch the ticks dict
            only, no block gating, no active-liquidity update (the --quote-mode
            local path, whose windows are bootstrapped at "latest").
          * strict_pinned store + unpinned window ("latest", block 0): NOT
            updated at all (mint_burn_skipped_unpinned) -- without a known
            snapshot block there is no way to tell an already-included event
            from a new one.
          * pinned window: the event must be strictly AFTER the snapshot
            block (eth_call at block N sees the END of block N, so every event
            in block <= N is already in the snapshot) and its exact
            (block, logIndex) must not have been applied before
            (duplicate/replay guard -- an out-of-order-but-new event IS
            applied: the ticks patch is a commutative sum). The active
            liquidity (state.liquidity / window.liquidity) is patched only
            when the event's (block, logIndex) is AFTER the pool state's
            last applied log, because every V3/V4 Swap/ log carries the
            post-swap liquidity: a Swap at a later chain position has
            already absorbed this Mint/Burn. This is the documented
            same-block Swap-vs-ModifyLiquidity ordering rule: the tick map
            is order-independent, the active liquidity follows chain
            position (block, logIndex), not arrival order; a Swap log lost or
            reordered across the boundary can leave active liquidity off by
            one event until the next Swap log corrects it.
        """
        win = self.windows.get(canonical_pool_key(pool_key))
        if win is None or not win.initialized:
            return False

        gated = win.pinned_block is not None and win.pinned_block > 0
        if not gated:
            if self.strict_pinned:
                self.mint_burn_skipped_unpinned += 1
                return False
            win.ticks[tick_lower] = win.ticks.get(tick_lower, 0) + delta
            win.ticks[tick_upper] = win.ticks.get(tick_upper, 0) - delta
            win.revision += 1
            self.mint_burn_applied += 1
            return True

        if block_number is None:
            self.mint_burn_skipped_no_block += 1
            return False
        if block_number <= win.pinned_block:
            self.mint_burn_skipped_stale_block += 1
            return False
        ev_id = (block_number, log_index if log_index is not None else -1)
        if log_index is not None and ev_id in win.applied_event_ids:
            self.mint_burn_skipped_duplicate += 1
            return False

        win.ticks[tick_lower] = win.ticks.get(tick_lower, 0) + delta
        win.ticks[tick_upper] = win.ticks.get(tick_upper, 0) - delta
        if log_index is not None:
            win.applied_event_ids.add(ev_id)
            if block_number > win.applied_event_max_block:
                win.applied_event_max_block = block_number
                if len(win.applied_event_ids) > 4096:
                    keep_from = block_number - 64
                    win.applied_event_ids = {e for e in win.applied_event_ids if e[0] >= keep_from}

        # Active liquidity: only when this event is AFTER the state's last log.
        ev_pos = (block_number, log_index if log_index is not None else 1 << 62)
        st_pos: Optional[Tuple[int, int]] = None
        if state is not None and getattr(state, "block_number", None) is not None:
            st_pos = (state.block_number, getattr(state, "log_index", None) or 0)
        eff_tick = current_tick
        if eff_tick is None and state is not None and getattr(state, "tick", None) is not None:
            eff_tick = state.tick
        if eff_tick is None and win.tick is not None:
            eff_tick = win.tick
        event_after_state = st_pos is None or ev_pos > st_pos
        if event_after_state and eff_tick is not None and tick_lower <= eff_tick < tick_upper:
            if win.liquidity is not None:
                win.liquidity = max(0, win.liquidity + delta)
            if state is not None and getattr(state, "liquidity", None) is not None:
                state.liquidity = max(0, state.liquidity + delta)
        elif not event_after_state:
            self.mint_burn_liquidity_already_in_state += 1

        win.revision += 1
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
    def decode_v3_fee_adjustment_log(log: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        topics = log.get("topics") or []
        if not topics:
            return None
        t0 = topics[0].lower()
        if t0 != RAMSES_FEE_ADJUSTMENT_TOPIC.lower():
            return None
        data_hex = log.get("data") or ""
        if data_hex.startswith("0x") or data_hex.startswith("0X"):
            data_hex = data_hex[2:]
        if len(data_hex) < 128:
            return None
        try:
            old_fee = int(data_hex[0:64], 16)
            new_fee = int(data_hex[64:128], 16)
            blk_raw = log.get("blockNumber")
            idx_raw = log.get("logIndex")
            block_number = int(blk_raw, 16) if isinstance(blk_raw, str) else int(blk_raw or 0)
            log_index = int(idx_raw, 16) if isinstance(idx_raw, str) else int(idx_raw or 0)
        except (ValueError, TypeError):
            return None
        if not (0 < new_fee < PIPS_DENOMINATOR_V3):
            return None
        pool = canonical_pool_key(log.get("address") or "")
        return {
            "pool": pool,
            "old_fee": old_fee,
            "new_fee": new_fee,
            "block_number": block_number,
            "log_index": log_index,
        }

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
    if pool_meta.get("hook_tier") or pool_meta.get("hook_model"):
        return False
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
