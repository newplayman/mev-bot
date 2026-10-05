#!/usr/bin/env python3
"""
tools/live/arbplan.py -- R19-PLAN: off-chain ArbPlan builder for
contracts/ArbExecutorV1.sol's executeArb(ArbPlan) entry point.

This module builds the EXACT unsigned calldata the LIVE ArbExecutorV1
contract would receive for a two-leg V2/V3/V4 flash-loan arbitrage, purely
off-chain and with zero RPC calls. It exists so tools/shadow/pipeline.py can
attach `arb_executor_v1_calldata` to every ShadowOrder -- shadow coverage of
the REAL execution path, not just ExecSimArbV4's own (differently-shaped)
executeArbMixed calldata (see tools/shadow/calldata.py).

Nothing in this module signs, broadcasts, or deploys anything: it only
constructs a Python ArbPlan dataclass and ABI-encodes it into a hex string.
There is no private key, Account object, or RPC client anywhere in this file.

Leg encoding is REUSED, not reimplemented, from the tooling that already
validated it against real compiled bytecode / real eth_call replays:
  - V2 legs:  tools.exec_verify_v4.encode_v2_leg (abi.encode(uint8 kind=2,
    address pair, uint16 feeBps) -- ArbExecutorV1._decodeV2Leg's exact
    format, LEG_KIND_V2=2 and the 10000 fee-bps denominator both match
    contracts/ArbExecutorV1.sol byte-for-byte).
  - V4 legs:  tools.radar_full_scanner.encode_v4_pool_key_bytes (the 160-byte
    abi.encode(Currency,Currency,uint24,int24,IHooks) PoolKey, matching
    ArbExecutorV1._executeLeg's `_isV4Leg` >= 160-byte dispatch and
    `abi.decode(legData, (PoolKey))`).
  - V3 legs: a raw 20-byte pool address (ArbExecutorV1._decodeV3Pool's
    `legData.length == 20` branch), the same convention
    tools/exec0_verify_replay.py's `resolve_leg` already uses for the 60
    historical V3 replay records.
  - The top-level executeArb((bytes,bytes,address,...)) ABI encoding itself
    is moved here UNCHANGED from tools/exec0_verify_replay.py's own
    `encode_execute_arb` (which that module now imports from here instead of
    defining locally) -- see `encode_execute_arb` below.

CRITICAL (contracts/ArbExecutorV1_NOTES.md, section (a)/(d)/(g).3):
`ArbPlan.maxBlockNumber` is checked on-chain against
`IArbSys(0x0000...0064).arbBlockNumber()`, NEVER Solidity's own
`block.number`. On Arbitrum Nitro/Orbit chains (RH, chain_id 4663, included)
`block.number` returns an L1-DERIVED APPROXIMATION, not the true L2 sequencer
height -- verified on RH 2026-09-26 via eth_getBlockByNumber("latest"): true
L2 "number" = 72,524,222 vs L1-derived "l1BlockNumber" (what block.number
would evaluate to) = 26,056,941 AT THE SAME INSTANT. A caller that filled
`maxBlockNumber` with an L1-scale figure (or any block-number source that
is NOT eth_blockNumber / ArbSys.arbBlockNumber()'s own numbering) would make
the on-chain check permanently true (or, if some future L1 height creeps
past a small L2-scale number, permanently false) -- silently disabling the
staleness protection either way. `compute_max_block_number` below therefore
hard-asserts its `target_l2_block` input is above `L2_BLOCK_SANITY_MIN`
rather than silently accepting whatever a caller passes.
"""
from __future__ import annotations

import json
import re
import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Container, Dict, FrozenSet, List, Optional, Sequence, Tuple, Union

import eth_abi

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from Crypto.Hash import keccak  # noqa: E402

from tools.exec_verify_v4 import encode_v2_leg  # noqa: E402
from tools.radar_full_scanner import encode_v4_pool_key_bytes  # noqa: E402
from tools.live.arbplan_decode import (  # noqa: E402
    decode_execute_arb_calldata,
    decode_execute_arb_guarded_calldata,
)

# ---------------------------------------------------------------------------
# Canonical Robinhood Chain (chain_id 4663) constants, mirrored verbatim from
# contracts/ArbExecutorV1.sol so this module never needs the .sol source or a
# live RPC call to build calldata offline. All four are already present in
# tools/protocol_constants_allowlist.toml under [contracts]/[tokens]
# (univ4_pool_manager, weth, morpho_blue, arbsys_precompile respectively), so
# re-declaring the literals here does not introduce a new unwhitelisted
# address for tools/check_no_synthetic.py's hex-literal gate.
# ---------------------------------------------------------------------------
POOL_MANAGER = "0x8366a39CC670B4001A1121B8F6A443A643e40951"
WETH_ADDR = "0x0Bd7D308f8E1639FAb988df18A8011f41EAcAD73"
MORPHO_BLUE = "0x9D53d5E3bd5E8d4Cbfa6DB1ca238AEA02E651010"
ARBSYS = "0x0000000000000000000000000000000000000064"

# ArbExecutorV1.sol's single external entry point: executeArb(ArbPlan calldata).
# ArbPlan is (bytes legA, bytes legB, address tokenQuote, address tokenBase,
# uint8 direction, uint256 amountIn, uint256 minProfit, uint256 deadline,
# uint256 maxBlockNumber) -- the struct's own field order, read directly off
# contracts/ArbExecutorV1.sol's `struct ArbPlan { ... }` declaration.
EXECUTE_ARB_SIGNATURE = (
    "executeArb((bytes,bytes,address,address,uint8,uint256,uint256,uint256,uint256))"
)


def compute_selector(signature: str) -> str:
    """Computes the 4-byte EVM function selector via keccak-256 -- identical
    algorithm to tools/exec_verify_candidates.py's own compute_selector (not
    imported directly, to keep this pure calldata-building module free of
    that module's RPC-client import graph)."""
    k = keccak.new(digest_bits=256)
    k.update(signature.encode("utf-8"))
    return "0x" + k.hexdigest()[:8]


# Computed here (not hardcoded) so a future edit to EXECUTE_ARB_SIGNATURE that
# drifts from the real struct layout changes this value too, rather than
# silently keeping a stale selector. tools/test_arbplan_golden.py separately
# asserts this equals the literal "0x5e24f239" that
# tools/exec0_verify_replay.py hardcoded (and that ArbExecutorV1's real
# compiled runtime bytecode was independently grepped for -- see that
# module's own `encode_execute_arb` docstring, moved verbatim below).
EXECUTE_ARB_SELECTOR = compute_selector(EXECUTE_ARB_SIGNATURE)

EXECUTE_ARB_GUARDED_SIGNATURE = (
    "executeArbGuarded((bytes,bytes,address,address,uint8,uint256,uint256,uint256,uint256),(uint8,address,bytes32,uint256,uint256,uint8)[])"
)
EXECUTE_ARB_GUARDED_SELECTOR = compute_selector(EXECUTE_ARB_GUARDED_SIGNATURE)

# See module docstring's "CRITICAL" section above for the full evidence this
# bound is based on. 50,000,000 sits comfortably below the true L2 height
# (72,524,222 as of 2026-09-26, monotonically increasing) and comfortably
# above the L1-derived `block.number` figure at the same instant
# (26,056,941) -- so a `target_l2_block` at or below it is far more likely to
# be an L1-scale/web2 block number passed in by mistake than a genuine
# current-or-near-future RH L2 height, and is rejected rather than silently
# producing a plan whose on-chain staleness check would be meaningless.
L2_BLOCK_SANITY_MIN = 50_000_000

DEFAULT_MAX_BLOCK_SLACK = 2
DEFAULT_MIN_PROFIT_SAFETY_FACTOR = 0.95
DEFAULT_MIN_PROFIT_FLOOR_RAW = 1


class ArbPlanError(ValueError):
    """Raised when ArbPlan inputs would violate a hard safety invariant (an
    L1-scale/implausible maxBlockNumber, a non-positive minProfit, a
    malformed leg) rather than silently building calldata whose on-chain
    checks would be meaningless or that could authorize an unprofitable
    trade."""


# ---------------------------------------------------------------------------
# Leg encoding
# ---------------------------------------------------------------------------


@dataclass
class LegSpec:
    """One ArbPlan leg (legA or legB), before ABI encoding.

    kind: "v2", "v3", or "v4" -- matches ArbExecutorV1._executeLeg's own
    length-based dispatch (_isV4Leg: >=160 bytes, _isV2Leg: ==96 bytes, else
    V3) once encoded; this dataclass just holds the pre-encoding fields.
    """

    kind: str
    # v2 / v3
    pool: Optional[str] = None
    # v2 only
    fee_bps: Optional[int] = None
    # v3 only: ArbExecutorV1._decodeV3Pool (contracts/ArbExecutorV1.sol)
    # accepts a V3 leg in TWO distinct byte forms, dispatched purely by
    # `legData.length`:
    #   - length == 20: a RAW packed address (`shr(96, mload(add(legData, 32)))`
    #     in assembly) -- i.e. the leg `bytes` value's own content IS the
    #     20-byte address, no further ABI wrapping. This is the form
    #     tools/exec0_verify_replay.py's `resolve_leg` already produces for
    #     all 60 historical V3 replay records
    #     (`bytes.fromhex(pool_id_norm...)[-40:]`, 20 bytes), so it is this
    #     module's default too (v3_word_length=20).
    #   - length == 32: `abi.decode(legData, (address))` -- the address
    #     LEFT-PADDED to a full 32-byte word, the ordinary Solidity ABI
    #     encoding of a bare `address`. This is the form
    #     tools/shadow/calldata.py's `leg_bytes_for_pool` uses for
    #     ExecSimArbV4's (differently-shaped) executeArbMixed V3 legs
    #     (`bytes.fromhex(pool_key...zfill(64))`, 32 bytes) -- a DIFFERENT
    #     contract's leg encoding, included here only as v3_word_length=32
    #     for completeness/parity, not because ArbExecutorV1 itself prefers
    #     it over the 20-byte form.
    # Both forms decode to the exact same pool address on-chain; which one a
    # given ArbPlan uses has no effect on execution, only on calldata size.
    v3_word_length: int = 20
    # v4 only (PoolKey fields)
    token0: Optional[str] = None
    token1: Optional[str] = None
    fee: Optional[int] = None
    tick_spacing: Optional[int] = None
    hooks: str = "0x0000000000000000000000000000000000000000"

    def encode(self) -> bytes:
        kind = self.kind.lower()
        if kind == "v4":
            missing = [f for f in ("token0", "token1", "fee", "tick_spacing") if getattr(self, f) is None]
            if missing:
                raise ArbPlanError(f"V4 leg missing required field(s): {missing}")
            meta = {
                "token0": self.token0,
                "token1": self.token1,
                "fee": self.fee,
                "tickSpacing": self.tick_spacing,
                "hooks": self.hooks,
            }
            return encode_v4_pool_key_bytes(meta)
        if kind == "v2":
            if self.pool is None or self.fee_bps is None:
                raise ArbPlanError("V2 leg requires both 'pool' and 'fee_bps'")
            return encode_v2_leg(self.pool, self.fee_bps)
        if kind == "v3":
            if self.pool is None:
                raise ArbPlanError("V3 leg requires 'pool'")
            addr_hex = self.pool.lower().replace("0x", "").zfill(40)[-40:]
            if self.v3_word_length == 20:
                return bytes.fromhex(addr_hex)
            if self.v3_word_length == 32:
                return bytes.fromhex(addr_hex.zfill(64))
            raise ArbPlanError(f"v3_word_length must be 20 or 32, got {self.v3_word_length}")
        raise ArbPlanError(f"Unknown leg kind {self.kind!r}; expected 'v2', 'v3', or 'v4'")


LegInput = Union[LegSpec, bytes, bytearray]


def _leg_bytes(leg: LegInput) -> bytes:
    if isinstance(leg, LegSpec):
        return leg.encode()
    return bytes(leg)


def leg_spec_from_pool_meta(
    pool_key: str, meta: Dict[str, Any], fee_bps_if_v2: Optional[int] = None
) -> LegSpec:
    """Builds a LegSpec from the exact pool_key/meta shape already used
    throughout this repo's pool registries and tools/shadow/pipeline.py's
    meta_cheap/meta_expensive (is_v4 / is_v3 / token0 / token1 / fee /
    tickSpacing / hooks) -- mirrors tools/shadow/calldata.py's
    `leg_bytes_for_pool` dispatch so a shadow order's ExecSimArbV4 calldata
    and its ArbExecutorV1 ArbPlan calldata always resolve the SAME leg for
    the SAME pool, never two independently-guessed encodings."""
    if meta.get("is_v4"):
        required = ("token0", "token1", "fee", "tickSpacing")
        missing = [f for f in required if f not in meta]
        if missing:
            raise ArbPlanError(f"V4 pool meta missing required field(s): {missing}")
        return LegSpec(
            kind="v4",
            token0=meta["token0"],
            token1=meta["token1"],
            fee=int(meta["fee"]),
            tick_spacing=int(meta["tickSpacing"]),
            hooks=meta.get("hooks", "0x0000000000000000000000000000000000000000"),
        )
    if meta.get("is_v3"):
        return LegSpec(kind="v3", pool=pool_key)
    if fee_bps_if_v2 is None:
        raise ArbPlanError("V2 pool leg requires fee_bps_if_v2 (resolve via config/v2_fee_table.toml)")
    return LegSpec(kind="v2", pool=pool_key, fee_bps=int(fee_bps_if_v2))


# ---------------------------------------------------------------------------
# ArbPlan struct + safety-critical field derivations
# ---------------------------------------------------------------------------


@dataclass
class ArbPlan:
    """Python mirror of contracts/ArbExecutorV1.sol's `struct ArbPlan`, field
    for field and in the SAME declared order (order matters: it is also the
    ABI head-word order in `encode_execute_arb` below)."""

    leg_a: bytes
    leg_b: bytes
    token_quote: str
    token_base: str
    direction: int
    amount_in: int
    min_profit: int
    deadline: int
    max_block_number: int

    def as_dict(self) -> Dict[str, Any]:
        """JSON-serializable view (hex strings for bytes/addresses), suitable
        for ShadowOrder.arb_plan."""
        return {
            "legA": "0x" + self.leg_a.hex(),
            "legB": "0x" + self.leg_b.hex(),
            "tokenQuote": self.token_quote,
            "tokenBase": self.token_base,
            "direction": self.direction,
            "amountIn": self.amount_in,
            "minProfit": self.min_profit,
            "deadline": self.deadline,
            "maxBlockNumber": self.max_block_number,
        }


def compute_max_block_number(
    target_l2_block: int, slack_blocks: int = DEFAULT_MAX_BLOCK_SLACK
) -> int:
    """Derives ArbPlan.maxBlockNumber from a caller-supplied L2 (Arbitrum
    ArbSys / eth_blockNumber-scale) target block plus a small slack, so the
    plan stays valid for `slack_blocks` additional L2 blocks past the target
    -- never derived from `block.number`, an L1 height, or any other non-L2
    source. See this module's docstring for the full evidence of why that
    distinction matters on RH."""
    if target_l2_block <= L2_BLOCK_SANITY_MIN:
        raise ArbPlanError(
            f"target_l2_block={target_l2_block} is at or below the L2-scale sanity bound "
            f"({L2_BLOCK_SANITY_MIN}). ArbExecutorV1.executeArb checks maxBlockNumber against "
            f"IArbSys(ARBSYS).arbBlockNumber(), NOT Solidity's own block.number -- on RH "
            f"(Arbitrum Orbit, chain_id 4663) block.number is an L1-DERIVED approximation "
            f"(verified 2026-09-26: L1-derived value 26,056,941 vs true L2 height 72,524,222 "
            f"at the same instant; see contracts/ArbExecutorV1_NOTES.md). This value looks "
            f"like it came from block.number, an L1 explorer, or another non-L2 source rather "
            f"than eth_blockNumber / ArbSys.arbBlockNumber() -- refusing to build a plan whose "
            f"on-chain staleness check would be meaningless."
        )
    if slack_blocks < 0:
        raise ArbPlanError(f"slack_blocks must be >= 0, got {slack_blocks}")
    return target_l2_block + slack_blocks


def compute_min_profit(
    est_net_profit_raw: int,
    safety_factor: float = DEFAULT_MIN_PROFIT_SAFETY_FACTOR,
    floor_raw: int = DEFAULT_MIN_PROFIT_FLOOR_RAW,
) -> int:
    """Derives ArbPlan.minProfit (raw units of tokenQuote) from an estimated
    net profit, scaled down by `safety_factor` (<= 1.0) so a slightly
    pessimistic realized profit still clears the on-chain
    `balanceAfter >= balanceBefore + plan.minProfit` floor, with a hard
    `floor_raw` (must be > 0) so a genuinely positive-but-small estimate is
    never floored to a `minProfit` of 0.

    Q1 review (PR #63): a NON-positive `est_net_profit_raw` (<= 0) is NOT
    floored up to `floor_raw` either -- doing so would fabricate a positive
    minProfit for a trade this pipeline itself estimated as breakeven or a
    net LOSS, i.e. it would make ArbExecutorV1's on-chain profit floor look
    satisfiable for a plan that was never actually expected to be
    profitable. Instead this raises ArbPlanError("NON_POSITIVE_EST_PROFIT: ...")
    so the caller (tools/shadow/pipeline.py's arbplan block) records
    ShadowOrder.arbplan_error and still writes the order -- shadow keeps
    visibility into these would-be-losing signals (e.g. a run started with
    --min-net-profit-usd < 0, which only makes sense in shadow/replay -- see
    tools.shadow.pipeline.SignalPipeline's own live-mode assertion) without
    ever synthesizing a fictitious minProfit for one."""
    if floor_raw <= 0:
        raise ArbPlanError(
            f"floor_raw must be > 0 (minProfit <= 0 disables ArbExecutorV1's atomic profit "
            f"floor entirely), got {floor_raw}"
        )
    if not (0.0 < safety_factor <= 1.0):
        raise ArbPlanError(f"safety_factor must be in (0.0, 1.0], got {safety_factor}")
    if est_net_profit_raw <= 0:
        raise ArbPlanError(
            f"NON_POSITIVE_EST_PROFIT: est_net_profit_raw={est_net_profit_raw} <= 0 -- refusing "
            f"to synthesize a minProfit floor for a plan with no positive estimated profit "
            f"(a real submission of this plan would not be expected to clear ArbExecutorV1's "
            f"on-chain profit floor at all)."
        )
    scaled = int(est_net_profit_raw * safety_factor)
    return max(scaled, floor_raw)


def build_arb_plan(
    leg_a: LegInput,
    leg_b: LegInput,
    token_quote: str,
    token_base: str,
    direction: int,
    amount_in: int,
    est_net_profit_raw: int,
    target_l2_block: int,
    deadline: int,
    *,
    max_block_slack: int = DEFAULT_MAX_BLOCK_SLACK,
    min_profit_safety_factor: float = DEFAULT_MIN_PROFIT_SAFETY_FACTOR,
    min_profit_floor_raw: int = DEFAULT_MIN_PROFIT_FLOOR_RAW,
    min_profit_override: Optional[int] = None,
) -> ArbPlan:
    """Builds a fully-populated, validated ArbPlan from ShadowOrder-shaped
    inputs: pools/legs (V2/V3/V4, as LegSpec or already-encoded bytes),
    direction, amountIn (== the flash-loaned amount; ArbExecutorV1 flash-
    borrows exactly `plan.amountIn` of `plan.tokenQuote`, so there are no
    separate flashloan_asset/flashloan_amount fields -- they ARE
    token_quote/amount_in), an estimated net profit (raw tokenQuote units,
    used to derive minProfit), a target L2 block, and a deadline (unix
    seconds, compared against the L2 sequencer's own block.timestamp -- see
    ArbExecutorV1's ArbPlan.deadline field comment; block.timestamp, unlike
    block.number, is NOT an L1-derived approximation on Arbitrum, so no
    equivalent sanity bound is needed there)."""
    if not (0 <= direction <= 255):
        raise ArbPlanError(f"direction must fit in a uint8 (0-255), got {direction}")
    if amount_in <= 0:
        raise ArbPlanError(f"amount_in must be > 0 (ArbExecutorV1 reverts ZERO_AMOUNT_IN), got {amount_in}")
    if deadline <= 0:
        raise ArbPlanError(f"deadline must be > 0, got {deadline}")

    leg_a_bytes = _leg_bytes(leg_a)
    leg_b_bytes = _leg_bytes(leg_b)

    min_profit = (
        int(min_profit_override)
        if min_profit_override is not None
        else compute_min_profit(est_net_profit_raw, min_profit_safety_factor, min_profit_floor_raw)
    )
    if min_profit <= 0:
        raise ArbPlanError(f"minProfit must be > 0, got {min_profit}")

    max_block_number = compute_max_block_number(target_l2_block, max_block_slack)

    return ArbPlan(
        leg_a=leg_a_bytes,
        leg_b=leg_b_bytes,
        token_quote=token_quote,
        token_base=token_base,
        direction=int(direction),
        amount_in=int(amount_in),
        min_profit=int(min_profit),
        deadline=int(deadline),
        max_block_number=int(max_block_number),
    )


# ---------------------------------------------------------------------------
# ABI encoding: executeArb(ArbPlan) calldata
# ---------------------------------------------------------------------------


def _encode_dynamic_bytes(b: bytes) -> bytes:
    pad_len = ((len(b) + 31) // 32) * 32
    return len(b).to_bytes(32, "big") + b.ljust(pad_len, b"\x00")


def _addr_word(a: str) -> bytes:
    return bytes.fromhex(a.lower().replace("0x", "").zfill(64))


def _uint_word(n: int) -> bytes:
    if n < 0:
        raise ArbPlanError(f"ArbPlan uint field must be non-negative, got {n}")
    return int(n).to_bytes(32, "big")


def encode_execute_arb(
    leg_a_bytes: bytes,
    leg_b_bytes: bytes,
    token_quote: str,
    token_base: str,
    direction: int,
    amount_in: int,
    min_profit: int,
    deadline: int,
    max_block_number: int,
) -> str:
    """
    ABI-encodes executeArb((bytes,bytes,address,address,uint8,uint256,uint256,uint256,uint256))
    Selector: EXECUTE_ARB_SELECTOR (0x5e24f239 -- confirmed via keccak256 of
    the signature AND by grepping the real compiled runtime bytecode for
    this exact 4-byte value -- both independently agree; see
    tools/test_arbplan_golden.py).

    executeArb takes a SINGLE struct (ArbPlan) parameter. Since the struct
    contains two dynamic `bytes` members, the struct itself is a dynamic
    type, so per the ABI spec the top-level call has exactly one head word
    (the offset to the tuple's own encoding, always 0x20 since there is only
    one parameter), followed by the tuple's own encoding: a 9-word head (one
    word per struct member, in declaration order) followed by a tail
    carrying the two dynamic `bytes` payloads at the offsets given in the
    head.

    R19-PLAN: moved here UNCHANGED from tools/exec0_verify_replay.py's
    inline `encode_execute_arb` (that module now imports this function
    instead of redefining it, so its 60-record historical replay and this
    module's golden tests share exactly one encoder, not two that could
    silently drift apart).
    """
    NUM_MEMBERS = 9
    tuple_head_size = NUM_MEMBERS * 32

    leg_a_encoded = _encode_dynamic_bytes(leg_a_bytes)
    leg_b_encoded = _encode_dynamic_bytes(leg_b_bytes)
    offset_leg_a = tuple_head_size
    offset_leg_b = tuple_head_size + len(leg_a_encoded)

    tuple_head = (
        _uint_word(offset_leg_a)
        + _uint_word(offset_leg_b)
        + _addr_word(token_quote)
        + _addr_word(token_base)
        + _uint_word(direction)
        + _uint_word(amount_in)
        + _uint_word(min_profit)
        + _uint_word(deadline)
        + _uint_word(max_block_number)
    )
    tuple_tail = leg_a_encoded + leg_b_encoded
    top_level = _uint_word(0x20) + tuple_head + tuple_tail
    return EXECUTE_ARB_SELECTOR + top_level.hex()


def encode_execute_arb_calldata(plan: ArbPlan) -> str:
    """Convenience wrapper: encode_execute_arb(...) from an already-built
    ArbPlan's own fields."""
    return encode_execute_arb(
        plan.leg_a,
        plan.leg_b,
        plan.token_quote,
        plan.token_base,
        plan.direction,
        plan.amount_in,
        plan.min_profit,
        plan.deadline,
        plan.max_block_number,
    )


def build_arb_executor_v1_calldata(*args: Any, **kwargs: Any) -> str:
    """One-shot: build_arb_plan(...) then encode_execute_arb_calldata(...).
    Accepts the exact same arguments as build_arb_plan."""
    plan = build_arb_plan(*args, **kwargs)
    return encode_execute_arb_calldata(plan)


# ---------------------------------------------------------------------------
# PoolGuard struct + ArbExecutorV2 encode / decode / builder helpers
# ---------------------------------------------------------------------------

_ADDR_RE = re.compile(r"^0x[0-9a-fA-F]{40}$")
_BYTES32_RE = re.compile(r"^0x[0-9a-fA-F]{64}$")
MAX_GUARDS = 4


@dataclass
class PoolGuard:
    """Python mirror of contracts/ArbExecutorV2.sol's `struct PoolGuard`."""

    kind: int  # 1 = V2 reserves, 2 = V3 sqrtPriceX96, 3 = V4 sqrtPriceX96
    target: str  # kind 1/2: pool address; kind 3: PoolManager
    lo: int  # inclusive lower bound
    hi: int  # inclusive upper bound
    pool_id: Union[str, bytes] = "0x" + "00" * 32  # kind 3 only: V4 poolId
    which: int = 0  # kind 1 only: 0 = reserve0, 1 = reserve1

    def __post_init__(self) -> None:
        if type(self.kind) is not int or self.kind not in (1, 2, 3):
            raise ArbPlanError(f"PoolGuard kind must be 1, 2, or 3, got {self.kind!r}")
        if type(self.lo) is not int or type(self.hi) is not int:
            raise ArbPlanError("PoolGuard lo and hi must be ints")
        if not (0 <= self.lo <= self.hi):
            raise ArbPlanError(f"PoolGuard bounds invalid: lo={self.lo}, hi={self.hi} (must be 0 <= lo <= hi)")
        if self.lo >= 2**256 or self.hi >= 2**256:
            raise ArbPlanError(f"PoolGuard bounds out of uint256 range: lo={self.lo}, hi={self.hi}")
        if not isinstance(self.target, str) or not _ADDR_RE.fullmatch(self.target):
            raise ArbPlanError(f"PoolGuard target must be a valid 20-byte 0x address, got {self.target!r}")
        if self.kind == 1:
            if type(self.which) is not int or self.which not in (0, 1):
                raise ArbPlanError(f"PoolGuard which must be 0 or 1 for kind 1, got {self.which!r}")
        if self.kind == 3:
            pid = self.pool_id_hex
            if not pid or not _BYTES32_RE.fullmatch(pid):
                raise ArbPlanError(f"PoolGuard kind 3 requires a valid 32-byte poolId, got {self.pool_id!r}")

    @property
    def pool_id_hex(self) -> str:
        if isinstance(self.pool_id, (bytes, bytearray)):
            return "0x" + bytes(self.pool_id).hex().lower()
        if isinstance(self.pool_id, str):
            p = self.pool_id.lower()
            return p if p.startswith("0x") else "0x" + p
        return ""

    @property
    def pool_id_bytes(self) -> bytes:
        if isinstance(self.pool_id, (bytes, bytearray)):
            return bytes(self.pool_id)
        if isinstance(self.pool_id, str):
            p = self.pool_id[2:] if self.pool_id.startswith("0x") else self.pool_id
            return bytes.fromhex(p)
        return b"\x00" * 32

    def as_dict(self) -> Dict[str, Any]:
        return {
            "kind": self.kind,
            "target": self.target.lower(),
            "poolId": self.pool_id_hex,
            "lo": self.lo,
            "hi": self.hi,
            "which": self.which,
        }


def encode_execute_arb_guarded(plan: ArbPlan, guards: Sequence[PoolGuard]) -> str:
    """ABI-encodes executeArbGuarded((bytes,bytes,address,address,uint8,uint256,uint256,uint256,uint256),(uint8,address,bytes32,uint256,uint256,uint8)[])
    calldata for ArbExecutorV2."""
    NUM_MEMBERS = 9
    tuple_head_size = NUM_MEMBERS * 32

    leg_a_encoded = _encode_dynamic_bytes(plan.leg_a)
    leg_b_encoded = _encode_dynamic_bytes(plan.leg_b)
    offset_leg_a = tuple_head_size
    offset_leg_b = tuple_head_size + len(leg_a_encoded)

    tuple_head = (
        _uint_word(offset_leg_a)
        + _uint_word(offset_leg_b)
        + _addr_word(plan.token_quote)
        + _addr_word(plan.token_base)
        + _uint_word(plan.direction)
        + _uint_word(plan.amount_in)
        + _uint_word(plan.min_profit)
        + _uint_word(plan.deadline)
        + _uint_word(plan.max_block_number)
    )
    tuple_tail = leg_a_encoded + leg_b_encoded
    plan_encoded = tuple_head + tuple_tail

    guards_head = _uint_word(len(guards))
    guards_items = bytearray()
    for g in guards:
        guards_items.extend(_uint_word(g.kind))
        guards_items.extend(_addr_word(g.target))
        pid = g.pool_id_bytes
        if len(pid) > 32:
            raise ArbPlanError(f"poolId bytes exceeds 32 bytes: {len(pid)}")
        guards_items.extend(pid.rjust(32, b"\x00"))
        guards_items.extend(_uint_word(g.lo))
        guards_items.extend(_uint_word(g.hi))
        guards_items.extend(_uint_word(g.which))
    guards_encoded = guards_head + bytes(guards_items)

    offset_arg0 = 2 * 32  # 0x40
    offset_arg1 = offset_arg0 + len(plan_encoded)

    top_level = _uint_word(offset_arg0) + _uint_word(offset_arg1) + plan_encoded + guards_encoded
    return EXECUTE_ARB_GUARDED_SELECTOR + top_level.hex()


def encode_execute_arb_guarded_calldata(plan: ArbPlan, guards: Sequence[PoolGuard]) -> str:
    """Convenience alias for encode_execute_arb_guarded."""
    return encode_execute_arb_guarded(plan, guards)


def _extract_leg_target_info(leg_bytes: bytes) -> Tuple[str, str, bytes]:
    """Extracts (venue_kind, target_address, pool_id_bytes) matching ArbExecutorV2._extractLegTarget."""
    n = len(leg_bytes)
    if n == 96:
        kind = int.from_bytes(leg_bytes[0:32], "big")
        if kind == 2:
            pair = "0x" + leg_bytes[44:64].hex().lower()
            return "v2", pair, b"\x00" * 32
    elif n == 20:
        return "v3", "0x" + leg_bytes.hex().lower(), b"\x00" * 32
    elif n == 32 and leg_bytes[:12] == b"\x00" * 12:
        return "v3", "0x" + leg_bytes[12:].hex().lower(), b"\x00" * 32
    elif n >= 160:
        try:
            key = eth_abi.decode(["address", "address", "uint24", "int24", "address"], leg_bytes[:160])
            norm_bytes = eth_abi.encode(["address", "address", "uint24", "int24", "address"], key)
            k = keccak.new(digest_bits=256)
            k.update(norm_bytes)
            return "v4", POOL_MANAGER.lower(), k.digest()
        except Exception:
            return "unknown", "", b"\x00" * 32
    return "unknown", "", b"\x00" * 32


def load_algebra_pools(
    variants_toml: Path = ROOT / "config" / "unsupported_v3_variants.toml",
    registry_json: Optional[Path] = ROOT / "tools" / "fixtures" / "incmkt" / "pool_registry.json",
) -> FrozenSet[str]:
    """Lowercase addresses of V3-style pools known to be Algebra: the hand-curated `pools` list plus
    every registry pool whose `factory` is in the curated `factories` list. Pure file reads."""
    with open(variants_toml, "rb") as f:
        cfg = tomllib.load(f)
    pools = {str(p).lower() for p in cfg.get("pools", [])}
    factories = {str(p).lower() for p in cfg.get("factories", [])}
    if registry_json is not None and factories and Path(registry_json).exists():
        with open(registry_json, "r", encoding="utf-8") as f:
            reg = json.load(f)
        for addr, meta in (reg.get("pools") or {}).items():
            if str(meta.get("factory", "")).lower() in factories:
                pools.add(str(addr).lower())
    return frozenset(pools)


def build_guards_for_plan(
    plan: ArbPlan,
    observed: Any,
    algebra_pools: Optional[Container[str]] = None,
    *,
    guard_band_mode: str = "exact",
    adverse_frac: float = 0.5,
    favorable_bps: float = 500.0,
    excess_bps: Optional[float] = None,
    max_excess_bps: float = 1000.0,
    residual_cap_bps: Optional[float] = None,
) -> Optional[List[PoolGuard]]:
    """Builds pool state guards for ArbExecutorV2.executeArbGuarded.
    - V2: two guards (reserve0, reserve1)
    - V3: sqrtPriceX96 guard
    - V4: sqrtPriceX96 guard (target=POOL_MANAGER, poolId=keccak256(leg))
    When guard_band_mode == 'exact' (default), excess_bps is invalid/missing/<=0,
    or excess_bps > max_excess_bps (or a > 0.10), lo=hi=observed (fallback exact).
    When guard_band_mode == 'profit_band' with valid excess_bps, builds range band guards.
    Returns None if any pool is an Algebra pool or if observed state is missing.
    Raises ArbPlanError if total guard count > 4.
    """
    if algebra_pools is None:
        algebra_pools = load_algebra_pools()

    algebra_set = {str(a).lower() for a in algebra_pools}

    obs_map: Dict[str, Dict[str, Any]] = {}
    if isinstance(observed, (list, tuple)):
        for item in observed:
            if isinstance(item, dict):
                p = item.get("pool")
                if p:
                    obs_map[str(p).lower()] = item
                pid = item.get("poolId") or item.get("pool_id")
                if pid:
                    obs_map[str(pid).lower()] = item
    elif isinstance(observed, dict):
        for k, v in observed.items():
            if isinstance(v, dict):
                obs_map[str(k).lower()] = v
                p = v.get("pool")
                if p:
                    obs_map[str(p).lower()] = v
                pid = v.get("poolId") or v.get("pool_id")
                if pid:
                    obs_map[str(pid).lower()] = v
            else:
                d: Dict[str, Any] = {"pool": getattr(v, "pool", k)}
                if hasattr(v, "reserve0"):
                    d["reserve0"] = getattr(v, "reserve0")
                if hasattr(v, "reserve1"):
                    d["reserve1"] = getattr(v, "reserve1")
                if hasattr(v, "sqrt_price_x96"):
                    d["value"] = getattr(v, "sqrt_price_x96")
                obs_map[str(k).lower()] = d
                if getattr(v, "pool", None):
                    obs_map[str(getattr(v, "pool")).lower()] = d

    use_band = False
    if guard_band_mode == "profit_band":
        from tools.live.range_guard import is_valid_excess_bps
        if is_valid_excess_bps(excess_bps):
            ex_val = float(excess_bps)
            # MAJOR-2: excess_bps exceeds max_excess_bps or a > 0.10 -> fallback exact
            eff_a = adverse_frac * ex_val
            if residual_cap_bps is not None:
                eff_a = min(eff_a, float(residual_cap_bps))
            if ex_val <= max_excess_bps and (eff_a / 10000.0) <= 0.10:
                use_band = True

    guards: List[PoolGuard] = []

    for leg_idx, leg in enumerate((plan.leg_a, plan.leg_b)):
        v_kind, target, pid_bytes = _extract_leg_target_info(leg)
        if v_kind == "unknown":
            return None

        if use_band:
            from tools.live.range_guard import (
                resolve_plan_leg_direction,
                compute_v3_v4_bounds,
                compute_v2_reserves_box,
            )
            _, zero_for_one, fee_bps_v2 = resolve_plan_leg_direction(plan, leg_idx)

        if v_kind == "v2":
            obs = obs_map.get(target.lower())
            if obs is None:
                return None
            r0 = obs.get("reserve0")
            r1 = obs.get("reserve1")
            if r0 is None or r1 is None:
                return None
            if use_band and fee_bps_v2 is not None:
                (r0_lo, r0_hi), (r1_lo, r1_hi) = compute_v2_reserves_box(
                    int(r0), int(r1), zero_for_one, plan.amount_in, fee_bps_v2,
                    float(excess_bps), adverse_frac, favorable_bps,
                    residual_cap_bps=residual_cap_bps,
                )
            else:
                r0_lo, r0_hi = int(r0), int(r0)
                r1_lo, r1_hi = int(r1), int(r1)
            guards.append(
                PoolGuard(kind=1, target=target, pool_id=b"\x00" * 32, lo=r0_lo, hi=r0_hi, which=0)
            )
            guards.append(
                PoolGuard(kind=1, target=target, pool_id=b"\x00" * 32, lo=r1_lo, hi=r1_hi, which=1)
            )
        elif v_kind == "v3":
            if target.lower() in algebra_set:
                return None
            obs = obs_map.get(target.lower())
            if obs is None:
                return None
            val = obs.get("value") if obs.get("value") is not None else obs.get("sqrt_price_x96")
            if val is None:
                return None
            if use_band:
                lo, hi = compute_v3_v4_bounds(
                    int(val), zero_for_one, float(excess_bps), adverse_frac, favorable_bps,
                    residual_cap_bps=residual_cap_bps,
                )
            else:
                lo, hi = int(val), int(val)
            guards.append(
                PoolGuard(kind=2, target=target, pool_id=b"\x00" * 32, lo=lo, hi=hi, which=0)
            )
        elif v_kind == "v4":
            pid_hex = "0x" + pid_bytes.hex().lower()
            obs = obs_map.get(pid_hex)
            if obs is None:
                return None
            val = obs.get("value") if obs.get("value") is not None else obs.get("sqrt_price_x96")
            if val is None:
                return None
            if use_band:
                lo, hi = compute_v3_v4_bounds(
                    int(val), zero_for_one, float(excess_bps), adverse_frac, favorable_bps,
                    residual_cap_bps=residual_cap_bps,
                )
            else:
                lo, hi = int(val), int(val)
            guards.append(
                PoolGuard(kind=3, target=POOL_MANAGER, pool_id=pid_hex, lo=lo, hi=hi, which=0)
            )

    if len(guards) > MAX_GUARDS:
        raise ArbPlanError(f"MAX_GUARDS exceeded: {len(guards)} > {MAX_GUARDS}")

    return guards


def build_arb_executor_v2_calldata(
    plan: ArbPlan,
    observed: Any,
    algebra_pools: Optional[Container[str]] = None,
    *,
    guard_band_mode: str = "exact",
    adverse_frac: float = 0.5,
    favorable_bps: float = 500.0,
    excess_bps: Optional[float] = None,
    max_excess_bps: float = 1000.0,
    residual_cap_bps: Optional[float] = None,
) -> Optional[str]:
    """Convenience wrapper: builds guards then encodes executeArbGuarded calldata. Returns None on skip."""
    guards = build_guards_for_plan(
        plan, observed, algebra_pools=algebra_pools,
        guard_band_mode=guard_band_mode, adverse_frac=adverse_frac,
        favorable_bps=favorable_bps, excess_bps=excess_bps,
        max_excess_bps=max_excess_bps,
        residual_cap_bps=residual_cap_bps,
    )
    if guards is None:
        return None
    return encode_execute_arb_guarded(plan, guards)

