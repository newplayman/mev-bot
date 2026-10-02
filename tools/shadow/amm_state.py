#!/usr/bin/env python3
"""
tools/shadow/amm_state.py -- R16-SHADOW0 shadow-runner pool price/state layer.

Maintains an in-memory per-pool price/liquidity snapshot, updated from raw EVM
event logs (V2 Sync, V2 Swap fallback, V3 Swap, V4 PoolManager Swap) delivered
either by a live WS subscription (tools/shadow/ws_feed.py) or by replaying
captured eth_getLogs responses (tools/shadow/replay.py) -- the update call is
IDENTICAL either way (`PoolStateStore.update_from_log`), which is what makes a
replay-mode run comparable to a live run.

Price/liquidity decoding is NOT reimplemented here: it reuses
tools.radar_full_scanner.parse_pool_price_from_log / decode_v4_swap_log /
normalize_token_addr, the same functions tools/radar_full_scanner.py itself
uses to build its own episode-scan price series, per the R16-SHADOW0 task's
"reuse the radar's quote/tax-probe code and persistent cache, do not duplicate
its logic" instruction. Only the topic0 constants are restated here (verified
byte-for-byte against tools/radar_full_scanner.py's inline literals) because
that module does not export them as named constants.
"""
from __future__ import annotations

import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.radar_full_scanner import (  # noqa: E402
    decode_v4_swap_log,
    normalize_token_addr,
    parse_pool_price_from_log,
)

# Verified identical to the literals inline in
# tools.radar_full_scanner.parse_pool_price_from_log (see that function's
# docstring/body) -- restated here only because that module keeps them as
# unnamed literals rather than module-level constants.
V2_SYNC_TOPIC = "0x1c411e9a96e071241c2f21f7726b17ae89e3cab4c78be50e062b03a9fffbbad1"
V2_SWAP_TOPIC = "0xd78ad95fa46c994b6551d0da85fc275fe613ce37657fb8d5e3d130840159d822"
V3_SWAP_TOPICS = (
    "0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67",
    "0x19b47279256b2a23a1665c810c8d55a1758940ee09377d4f8d26497a3577dc83",
)
V4_SWAP_TOPIC = "0x40e9cecb9f5f1f1c5b9c97dec2917b7ee92e57ba5563708daca94dd84ad7112f"

KNOWN_TOPICS = frozenset({V2_SYNC_TOPIC, V2_SWAP_TOPIC, V4_SWAP_TOPIC, *V3_SWAP_TOPICS})


def classify_log_venue(log: Dict[str, Any]) -> Optional[str]:
    """Returns 'v2_sync' / 'v2_swap' / 'v3' / 'v4', or None if topic0 is unrecognized."""
    topics = log.get("topics") or []
    if not topics:
        return None
    t0 = topics[0].lower()
    if t0 == V2_SYNC_TOPIC:
        return "v2_sync"
    if t0 == V2_SWAP_TOPIC:
        return "v2_swap"
    if t0 in V3_SWAP_TOPICS:
        return "v3"
    if t0 == V4_SWAP_TOPIC:
        return "v4"
    return None


def _hex_to_int(x: Any) -> Optional[int]:
    if x is None:
        return None
    if isinstance(x, int):
        return x
    try:
        return int(x, 16) if isinstance(x, str) and x.startswith("0x") else int(x)
    except (TypeError, ValueError):
        return None


@dataclass
class PoolState:
    """Latest known state for one pool, as of the last log applied to it."""

    pool: str
    venue: str  # "v2" | "v3" | "v4"
    pair: Tuple[str, str]  # (token0_norm, token1_norm)
    price: float  # units of pair[1] per 1 unit of pair[0]
    block_number: int
    tx_hash: Optional[str]
    log_index: Optional[int]
    updated_local_monotonic_ns: int
    updated_wall_utc: float
    # V2-only
    reserve0: Optional[int] = None
    reserve1: Optional[int] = None
    # V3/V4-only
    sqrt_price_x96: Optional[int] = None
    liquidity: Optional[int] = None
    tick: Optional[int] = None
    # R19-LQ: how many logs have been applied to THIS pool within its own
    # block_number (reset to 1 whenever a new log's block_number differs
    # from the previous one recorded for this pool) -- lets a caller (see
    # pipeline.py's local+verify audit) flag "more than one Swap/Sync log
    # landed on this pool in the signal's block" cheaply, without having to
    # scan raw logs again. Not itself used by any quote math. Can UNDER-
    # count (never over-count): the (block, logIndex) monotonic guard below
    # drops a log that arrives after a same-or-later one already applied
    # (e.g. a reordered/backfilled lower-logIndex log), so a dropped log
    # never increments this -- a consumer's "only one log" reading can be a
    # false negative, never a false positive.
    logs_in_block: int = 1
    # Latency bookkeeping: est. block-produced unix ts (via BlockTimeIndex,
    # injected by the caller) vs. local receipt time. None when no estimator
    # was supplied or the block falls outside the estimator's anchor range.
    block_to_local_latency_ms: Optional[float] = None
    update_count: int = 0
    # R20-FIX (closing_transaction_index): the log's own transactionIndex,
    # captured alongside tx_hash/log_index for the same reason -- so a
    # downstream consumer (pipeline._finalize_closing's
    # closing_transaction_index field) never has to re-derive it or make a
    # new RPC call for same-block tie-breaking ordering. Previously not
    # captured at all: every closing_transaction_index ever written was a
    # hardcoded None (see pipeline.py's two _finalize_closing call sites).
    # Fixed forward only -- does NOT retroactively populate already-written
    # closing records (the raw log's transactionIndex was never persisted
    # anywhere for those, so it cannot be recovered without new RPC).
    # Trailing + defaulted so this is purely additive: no existing
    # PoolState(...) call site (production or test) needs to change.
    tx_index: Optional[int] = None
    # R20-LQFIX (V4 only): the actual swapFee (pips, protocolFee and lpFee already
    # combined by the PoolManager) from the most recent V4 Swap log whose swap went
    # in that direction. The Swap event's trailing `fee` (uint24) is exactly the
    # swapFee Pool.swap used for that swap; the protocolFee part is per-direction,
    # so the two directions are tracked separately. None = not observed yet.
    v4_swap_fee_zfo: Optional[int] = None  # zeroForOne (token0 -> token1) swaps
    v4_swap_fee_ofz: Optional[int] = None  # oneForZero (token1 -> token0) swaps
    # R20-ENGPREP/LOCAL2: provenance of V2 reserves (only inherited from same-tx Sync)
    reserve_source_tx: Optional[str] = None
    reserve_source_log_index: Optional[int] = None
    reserve_source_block: Optional[int] = None


class PoolStateStore:
    """
    In-memory {pool_addr: PoolState}, fed one decoded log at a time via
    update_from_log(). Never performs network I/O; the caller (ws_feed.py in
    live mode, replay.py in replay mode) is solely responsible for sourcing
    logs.
    """

    def __init__(
        self,
        pool_meta: Dict[str, Dict[str, Any]],
        block_time_estimator: Optional[Callable[[int], Optional[float]]] = None,
    ) -> None:
        """
        pool_meta: {pool_addr_lower: {"token0":..., "token1":..., "fee":...,
            "is_v3": bool, "is_v4": bool, "tickSpacing":..., "hooks":...}},
            e.g. as produced by tools/shadow/pool_watchlist.py.
        block_time_estimator: optional block_number -> unix_ts callable (e.g.
            tools.block_time_index.BlockTimeIndex.block_to_ts) used only to
            compute block_to_local_latency_ms; state math never depends on it.
        """
        self.pool_meta = pool_meta
        self._block_time_estimator = block_time_estimator
        self.states: Dict[str, PoolState] = {}
        self.last_seen_block: Optional[int] = None
        self.skipped_unknown_pool = 0
        self.skipped_undecodable = 0
        # R18-C3 (H3): count of logs rejected by the (block, logIndex)
        # monotonic guard below -- an older/duplicate log arriving after a
        # newer one (e.g. via a WS reconnect-catchup getLogs backfill racing
        # against the live subscription, or any out-of-order redelivery)
        # must never overwrite the newer state.
        self.skipped_stale_out_of_order = 0
        self.inherit_v2_swap_reserves = True  # the pipeline switches it off for default rpc mode (1654a14 parity)

    def _pair_for(self, pool_addr: str) -> Optional[Tuple[str, str]]:
        meta = self.pool_meta.get(pool_addr.lower())
        if not meta:
            return None
        t0 = normalize_token_addr(meta["token0"])
        t1 = normalize_token_addr(meta["token1"])
        return (t0, t1)

    def update_from_log(
        self, log: Dict[str, Any], received_monotonic_ns: Optional[int] = None
    ) -> Optional[PoolState]:
        """
        Applies one raw EVM log to the store. Returns the updated PoolState,
        or None if the log's pool is not on the watchlist or the log could
        not be decoded (both counters are tracked on the store for
        diagnostics).

        For V4 logs, `log["address"]` is the singleton PoolManager, not the
        pool itself -- the pool is identified via topics[1] (V4 pool id) by
        looking it up in pool_meta's "pool_id" field (populated by
        pool_watchlist.py for V4 entries).
        """
        received_monotonic_ns = time.monotonic_ns() if received_monotonic_ns is None else received_monotonic_ns
        wall_utc = time.time()

        venue_kind = classify_log_venue(log)
        if venue_kind is None:
            self.skipped_undecodable += 1
            return None

        if venue_kind == "v4":
            v4dec = decode_v4_swap_log(log)
            if v4dec is None:
                self.skipped_undecodable += 1
                return None
            pool_addr = self._resolve_v4_pool(v4dec["pool_id"])
            if pool_addr is None:
                self.skipped_unknown_pool += 1
                return None
        else:
            pool_addr = (log.get("address") or "").lower()
            if pool_addr not in self.pool_meta:
                self.skipped_unknown_pool += 1
                return None

        pair = self._pair_for(pool_addr)
        if pair is None:
            self.skipped_unknown_pool += 1
            return None

        price = parse_pool_price_from_log(log, self.pool_meta[pool_addr], pair)
        if price is None:
            self.skipped_undecodable += 1
            return None

        block_number = _hex_to_int(log.get("blockNumber")) or 0
        log_index = _hex_to_int(log.get("logIndex"))
        tx_index = _hex_to_int(log.get("transactionIndex"))
        prev = self.states.get(pool_addr)
        prev_count = prev.update_count if prev else 0

        # R18-C3 (H3): monotonic (block, logIndex) guard -- an older log
        # (lower (block_number, log_index) tuple than the state already
        # recorded for this pool) must never overwrite newer state. Without
        # this, a getLogs backfill racing the live WS subscription (or any
        # other out-of-order redelivery) could silently roll a pool's price
        # BACKWARDS, corrupting every closing-watch check that reads
        # self.states afterward. A log_index of None (missing field) sorts
        # as -1 -- never treated as "newer" than an already-known logIndex.
        if prev is not None:
            prev_key = (prev.block_number, prev.log_index if prev.log_index is not None else -1)
            new_key = (block_number, log_index if log_index is not None else -1)
            if new_key <= prev_key:
                self.skipped_stale_out_of_order += 1
                return None

        logs_in_block = 1
        if prev is not None and prev.block_number == block_number:
            logs_in_block = prev.logs_in_block + 1

        state = PoolState(
            pool=pool_addr,
            venue="v2" if venue_kind in ("v2_sync", "v2_swap") else venue_kind,
            pair=pair,
            price=price,
            block_number=block_number,
            tx_hash=log.get("transactionHash"),
            log_index=log_index,
            tx_index=tx_index,
            updated_local_monotonic_ns=received_monotonic_ns,
            updated_wall_utc=wall_utc,
            update_count=prev_count + 1,
            logs_in_block=logs_in_block,
        )
        if prev is not None:  # R20-LQFIX: carry the last observed per-direction V4 swapFee forward
            state.v4_swap_fee_zfo = prev.v4_swap_fee_zfo
            state.v4_swap_fee_ofz = prev.v4_swap_fee_ofz

        if venue_kind in ("v2_sync",):
            data_hex = (log.get("data") or "")[2:]
            if len(data_hex) >= 128:
                state.reserve0 = int(data_hex[0:64], 16)
                state.reserve1 = int(data_hex[64:128], 16)
                state.reserve_source_tx = state.tx_hash
                state.reserve_source_log_index = state.log_index
                state.reserve_source_block = state.block_number
        elif venue_kind == "v2_swap":
            tx_h = log.get("transactionHash")
            if (
                self.inherit_v2_swap_reserves
                and prev is not None
                and prev.reserve_source_tx is not None
                and prev.reserve_source_tx == tx_h
                and prev.reserve_source_block == block_number
                and prev.block_number == block_number
                and prev.reserve_source_log_index is not None
                and log_index is not None
                and prev.reserve_source_log_index < log_index
                and prev.reserve0 is not None
                and prev.reserve1 is not None
            ):
                state.reserve0 = prev.reserve0
                state.reserve1 = prev.reserve1
                state.reserve_source_tx = prev.reserve_source_tx
                state.reserve_source_log_index = prev.reserve_source_log_index
                state.reserve_source_block = prev.reserve_source_block
            else:
                state.reserve0 = None
                state.reserve1 = None
        elif venue_kind == "v3":
            data_hex = (log.get("data") or "")[2:]
            # Swap(address,address,int256,int256,uint160,uint128,int24):
            # amount0 [0:64), amount1 [64:128), sqrtPriceX96 [128:192),
            # liquidity [192:256), tick [256:320) -- an int24, but ABI-
            # encoded as a full signed 32-byte word (the compiler already
            # sign-extends it when writing the log), so a plain big-endian
            # signed decode of the whole word is correct, exactly as
            # tools.radar_full_scanner.decode_v4_swap_log already does for
            # V4's own trailing int24 tick field. Before this fix, `tick`
            # was never populated here (stayed at the PoolState default of
            # None), which made every V3 leg in "local"/"local+verify"
            # quote mode fail with MISSING_V3V4_STATE and fall back to
            # eth_call -- see quote_leg_v3_v4's `tick is None` check.
            if len(data_hex) >= 192:
                state.sqrt_price_x96 = int(data_hex[128:192], 16)
            if len(data_hex) >= 256:
                state.liquidity = int(data_hex[192:256], 16)
            if len(data_hex) >= 320:
                state.tick = int.from_bytes(bytes.fromhex(data_hex[256:320]), "big", signed=True)
        elif venue_kind == "v4":
            state.sqrt_price_x96 = v4dec.get("sqrtPriceX96")
            state.liquidity = v4dec.get("liquidity")
            state.tick = v4dec.get("tick")
            # R20-LQFIX: keep the Swap event's actual swapFee (previously discarded).
            # PoolManager emits Swap with the SWAPPER's deltas (negative = swapper pays),
            # so amount0 < 0 <=> zeroForOne (exact-in and exact-out alike).
            _fee = v4dec.get("fee")
            if _fee is not None and 0 <= _fee < 1_000_000:
                if v4dec["amount0"] < 0:
                    state.v4_swap_fee_zfo = int(_fee)
                elif v4dec["amount0"] > 0 and v4dec["amount1"] < 0:
                    state.v4_swap_fee_ofz = int(_fee)

        if self._block_time_estimator is not None and block_number:
            est_ts = self._block_time_estimator(block_number)
            if est_ts is not None:
                state.block_to_local_latency_ms = (wall_utc - est_ts) * 1000.0

        self.states[pool_addr] = state
        if self.last_seen_block is None or block_number > self.last_seen_block:
            self.last_seen_block = block_number
        return state

    def _resolve_v4_pool(self, pool_id_topic: str) -> Optional[str]:
        # For V4 entries, pool_registry.json's own key IS the pool_id (there is
        # no per-pool contract address, only the PoolManager singleton) --
        # confirmed against data/pool_registry.json: V4 rows are keyed by a
        # 32-byte pool_id identical in form to topics[1] of the V4 Swap log.
        # So pool_meta is looked up directly by pool_id, no separate index.
        key = pool_id_topic.lower()
        return key if key in self.pool_meta else None
