#!/usr/bin/env python3
"""
DEPRECATED (r3: superseded by rh-engine record-all). Kept for reference only; not part of the pipeline.

tools/chain_census/state_rebuild.py: Genesis replay state reconstruction and correctness gating.
Conforms strictly to:
- In-scope pool filtering:
  - Multi-pool pairs (shared with another pool for two-leg arb) OR both tokens in Top-N (for three-leg arb, default N=30).
  - Excludes venues where fee cannot be determined from events (e.g. dynamic-fee v3 forks without log fees) and records excluded_fee_unknown.
- V3 genesis replay:
  - Initialize sets initial sqrtPriceX96 and tick.
  - Mint / Burn updates tick->liquidityNet via LocalStateStore.apply_v3_mint / apply_v3_burn.
  - Swap events update sqrtPriceX96, tick, and liquidity.
  - Resulting LocalTickWindow has full tick table, min/max ticks spanning all observed ticks, init_reason="genesis_replay".
- V4 genesis replay:
  - Initialize sets fee, tickSpacing, hooks, sqrtPriceX96, tick.
  - ModifyLiquidity updates tick table via LocalStateStore.apply_v4_modify_liquidity.
  - Swap events update state and fee (dynamic fee pools use log fee).
  - Flags hooked pools (hooks != address(0)).
- V2 initial reserve:
  - Sync event immediately preceding window start (backward search).
  - In-window Sync events update reserves.
- Mandatory correctness gate:
  - Compares reconstructed state at block B against on-chain snapshot:
    - V2 reserves exact match.
    - V3/V4 sqrtPriceX96, tick, liquidity exact match.
    - All initialized ticks and liquidityNet exact match (no missing, no extra non-zero ticks).
  - Venue consistency >= 99% required; venues < 99% marked STATE_UNVERIFIED and excluded from overall arbitrage verdicts.
"""

from __future__ import annotations

import argparse
import gzip
import json
import os
import sys
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from Crypto.Hash import keccak

from tools.shadow.local_state import (
    LocalStateStore,
    LocalTickWindow,
    V3_MINT_TOPIC,
    V3_BURN_TOPIC,
    V4_MODIFY_LIQUIDITY_TOPIC,
    canonical_pool_key,
)
from tools.shadow.amm_state import PoolState


def compute_keccak_topic(signature: str) -> str:
    k = keccak.new(digest_bits=256)
    k.update(signature.encode("utf-8"))
    return "0x" + k.hexdigest()


TOPIC_V2_SYNC = compute_keccak_topic("Sync(uint112,uint112)")
TOPIC_V2_SWAP = compute_keccak_topic("Swap(address,uint256,uint256,uint256,uint256,address)")
TOPIC_V3_SWAP = compute_keccak_topic("Swap(address,address,int256,int256,uint160,uint128,int24)")
TOPIC_PANCAKE_V3_SWAP = compute_keccak_topic("Swap(address,address,int256,int256,uint160,uint128,int24,uint128,uint128)")
TOPIC_V3_INITIALIZE = compute_keccak_topic("Initialize(uint160,int24)")
TOPIC_V4_SWAP = compute_keccak_topic("Swap(bytes32,address,int128,int128,uint160,uint128,int24,uint24)")
TOPIC_V4_INITIALIZE = compute_keccak_topic("Initialize(bytes32,address,address,uint24,int24,address,uint160,int24)")

ZERO_ADDR = "0x0000000000000000000000000000000000000000"


def _to_signed(val: int, bits: int = 256) -> int:
    if val >= (1 << (bits - 1)):
        return val - (1 << bits)
    return val


def decode_v3_swap_log(log: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Decodes V3 Swap event log."""
    topics = log.get("topics") or []
    if not topics:
        return None
    t0 = topics[0].lower()
    if t0 != TOPIC_V3_SWAP.lower() and t0 != TOPIC_PANCAKE_V3_SWAP.lower():
        return None

    data_hex = (log.get("data") or "").replace("0x", "")
    if len(data_hex) < 320:
        return None

    sqrt_price_x96 = int(data_hex[128:192], 16)
    liquidity = int(data_hex[192:256], 16)
    tick = _to_signed(int(data_hex[256:320], 16), 256)

    pool = (log.get("address") or "").lower()
    bn = int(log.get("blockNumber", "0x0"), 16) if isinstance(log.get("blockNumber"), str) else log.get("blockNumber", 0)
    tx_idx = int(log.get("transactionIndex", "0x0"), 16) if isinstance(log.get("transactionIndex"), str) else log.get("transactionIndex", 0)
    log_idx = int(log.get("logIndex", "0x0"), 16) if isinstance(log.get("logIndex"), str) else log.get("logIndex", 0)

    return {
        "pool": pool,
        "sqrt_price_x96": sqrt_price_x96,
        "liquidity": liquidity,
        "tick": tick,
        "block_number": bn,
        "transaction_index": tx_idx,
        "log_index": log_idx,
    }


def decode_v4_swap_log(log: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Decodes V4 Swap event log."""
    topics = log.get("topics") or []
    if not topics or topics[0].lower() != TOPIC_V4_SWAP.lower():
        return None
    if len(topics) < 2:
        return None

    pool_id = topics[1].lower()
    data_hex = (log.get("data") or "").replace("0x", "")
    if len(data_hex) < 448:
        return None

    sqrt_price_x96 = int(data_hex[192:256], 16)
    liquidity = int(data_hex[256:320], 16)
    tick = _to_signed(int(data_hex[320:384], 16), 256)
    fee = int(data_hex[384:448], 16)

    bn = int(log.get("blockNumber", "0x0"), 16) if isinstance(log.get("blockNumber"), str) else log.get("blockNumber", 0)
    tx_idx = int(log.get("transactionIndex", "0x0"), 16) if isinstance(log.get("transactionIndex"), str) else log.get("transactionIndex", 0)
    log_idx = int(log.get("logIndex", "0x0"), 16) if isinstance(log.get("logIndex"), str) else log.get("logIndex", 0)

    return {
        "pool": pool_id,
        "pool_id": pool_id,
        "sqrt_price_x96": sqrt_price_x96,
        "liquidity": liquidity,
        "tick": tick,
        "fee": fee,
        "block_number": bn,
        "transaction_index": tx_idx,
        "log_index": log_idx,
    }


def filter_in_scope_pools(
    universe: Dict[str, Dict[str, Any]],
    top_n_tokens: Optional[Set[str]] = None,
    max_top_n: int = 30,
) -> Tuple[Dict[str, Dict[str, Any]], Dict[str, Any]]:
    """
    Filters universe pools for arbitrage census scope:
    - Must have determinable fee (excludes venues with unknown/dynamic fee not in events, e.g. ramses_v3 without log fee).
    - Scope criteria:
      1. Multi-pool pair: pair is shared with >= 2 pools (for two-leg arb).
      2. OR both tokens are in top_n_tokens (for three-leg arb).
    Returns (in_scope_pools, filter_stats).
    """
    excluded_fee_unknown: List[str] = []
    pools_with_known_fee: Dict[str, Dict[str, Any]] = {}

    for p_key, meta in universe.items():
        # Exclude unknown fee
        venue = meta.get("venue", "")
        fee = meta.get("fee")
        factory = meta.get("factory", "").lower()

        # Check known dynamic fee forks without log fee
        if "ramses" in str(venue).lower() or "0x1ac9db4a" in factory:
            excluded_fee_unknown.append(p_key)
            continue
        if fee is None or (isinstance(fee, int) and fee < 0):
            excluded_fee_unknown.append(p_key)
            continue

        pools_with_known_fee[p_key] = meta

    # Group by pair
    pair_to_pools: Dict[Tuple[str, str], List[str]] = defaultdict(list)
    token_counts: Dict[str, int] = defaultdict(int)

    for p_key, meta in pools_with_known_fee.items():
        t0 = meta.get("token0", "").lower()
        t1 = meta.get("token1", "").lower()
        if t0 and t1:
            pair = tuple(sorted([t0, t1]))
            pair_to_pools[pair].append(p_key)
            token_counts[t0] += 1
            token_counts[t1] += 1

    # Multi-pool pairs
    multi_pool_pairs = {pair for pair, p_list in pair_to_pools.items() if len(p_list) >= 2}

    # Top-N tokens by pool frequency if not provided
    if top_n_tokens is None:
        sorted_tokens = [t for t, cnt in sorted(token_counts.items(), key=lambda x: x[1], reverse=True)]
        top_n_tokens = set(sorted_tokens[:max_top_n])

    in_scope_pools: Dict[str, Dict[str, Any]] = {}
    in_scope_reason: Dict[str, str] = {}

    for p_key, meta in pools_with_known_fee.items():
        t0 = meta.get("token0", "").lower()
        t1 = meta.get("token1", "").lower()
        pair = tuple(sorted([t0, t1]))

        is_multi_pool = pair in multi_pool_pairs
        is_top_n = (t0 in top_n_tokens and t1 in top_n_tokens)

        if is_multi_pool or is_top_n:
            meta_copy = dict(meta)
            reason = []
            if is_multi_pool:
                reason.append("multi_pool_pair")
            if is_top_n:
                reason.append("top_n_tokens")
            meta_copy["scope_reason"] = "+".join(reason)
            in_scope_pools[p_key] = meta_copy
            in_scope_reason[p_key] = "+".join(reason)

    stats = {
        "total_universe": len(universe),
        "excluded_fee_unknown_count": len(excluded_fee_unknown),
        "excluded_fee_unknown": excluded_fee_unknown,
        "in_scope_count": len(in_scope_pools),
        "multi_pool_pairs_count": len(multi_pool_pairs),
        "top_n_tokens_count": len(top_n_tokens),
    }

    return in_scope_pools, stats


class GenesisPoolRebuilder:
    """
    Maintains full-fidelity genesis state and complete tick windows for all in-scope pools.
    """

    def __init__(self, in_scope_pools: Dict[str, Dict[str, Any]]):
        self.pools_meta = in_scope_pools
        self.store = LocalStateStore()

        # State storage: pool_key -> PoolState
        self.states: Dict[str, PoolState] = {}
        # Windows storage: pool_key -> LocalTickWindow (with complete ticks map)
        self.windows: Dict[str, LocalTickWindow] = {}
        # Hooked status
        self.hooked_pools: Set[str] = set()

        self._init_pools()

    def _init_pools(self) -> None:
        for p_key, meta in self.pools_meta.items():
            p_addr = p_key.lower()
            venue = meta.get("venue", "v2").lower()
            t0 = meta.get("token0", "").lower()
            t1 = meta.get("token1", "").lower()
            pair = (t0, t1)
            ts = meta.get("tickSpacing") or meta.get("tick_spacing") or 1
            fee = meta.get("fee") or 3000
            hooks = meta.get("hooks", ZERO_ADDR).lower()

            if hooks != ZERO_ADDR:
                self.hooked_pools.add(p_addr)

            st = PoolState(
                pool=p_addr,
                venue=venue,
                pair=pair,
                price=0.0,
                block_number=0,
                tx_hash="",
                log_index=0,
                updated_local_monotonic_ns=0,
                updated_wall_utc=0.0,
                reserve0=0,
                reserve1=0,
                sqrt_price_x96=0,
                liquidity=0,
                tick=0,
            )
            self.states[p_addr] = st

            if venue in ("v3", "v4"):
                win = LocalTickWindow(
                    ticks={},
                    min_observed_tick=0,
                    max_observed_tick=0,
                    tick_spacing=ts,
                    fee_pips=fee,
                    initialized=False,
                    init_reason="pending_initialize",
                    sqrt_price_x96=0,
                    tick=0,
                    liquidity=0,
                )
                self.windows[p_addr] = win
                self.store.windows[canonical_pool_key(p_addr)] = win

    def find_v2_initial_sync(self, pre_window_logs: List[Dict[str, Any]]) -> None:
        """
        Populates V2 pool initial reserves from the last Sync event strictly preceding window start.
        """
        # Logs must be sorted by blockNumber, logIndex
        sorted_logs = sorted(
            pre_window_logs,
            key=lambda l: (
                int(l.get("blockNumber", "0x0"), 16) if isinstance(l.get("blockNumber"), str) else l.get("blockNumber", 0),
                int(l.get("logIndex", "0x0"), 16) if isinstance(l.get("logIndex"), str) else l.get("logIndex", 0),
            )
        )
        for log in sorted_logs:
            topics = log.get("topics") or []
            if not topics or topics[0].lower() != TOPIC_V2_SYNC.lower():
                continue
            addr = (log.get("address") or "").lower()
            if addr in self.states and self.states[addr].venue == "v2":
                data_hex = (log.get("data") or "").replace("0x", "")
                if len(data_hex) >= 128:
                    r0 = int(data_hex[0:64], 16)
                    r1 = int(data_hex[64:128], 16)
                    self.states[addr].reserve0 = r0
                    self.states[addr].reserve1 = r1

    def apply_log(self, log: Dict[str, Any]) -> None:
        """
        Applies a single log event to maintain full state and tick window.
        """
        topics = log.get("topics") or []
        if not topics:
            return
        t0 = topics[0].lower()
        addr = (log.get("address") or "").lower()
        bn = int(log.get("blockNumber", "0x0"), 16) if isinstance(log.get("blockNumber"), str) else log.get("blockNumber", 0)
        log_idx = int(log.get("logIndex", "0x0"), 16) if isinstance(log.get("logIndex"), str) else log.get("logIndex", 0)

        # 1. V2 Sync
        if t0 == TOPIC_V2_SYNC.lower():
            if addr in self.states and self.states[addr].venue == "v2":
                data_hex = (log.get("data") or "").replace("0x", "")
                if len(data_hex) >= 128:
                    r0 = int(data_hex[0:64], 16)
                    r1 = int(data_hex[64:128], 16)
                    st = self.states[addr]
                    st.reserve0 = r0
                    st.reserve1 = r1
                    st.block_number = bn
                    st.log_index = log_idx

        # 2. V3 Initialize
        elif t0 == TOPIC_V3_INITIALIZE.lower():
            if addr in self.windows and self.states[addr].venue == "v3":
                data_hex = (log.get("data") or "").replace("0x", "")
                if len(data_hex) >= 128:
                    sqrt_p = int(data_hex[0:64], 16)
                    tick = _to_signed(int(data_hex[64:128], 16), 256)
                    win = self.windows[addr]
                    win.sqrt_price_x96 = sqrt_p
                    win.tick = tick
                    win.initialized = True
                    win.init_reason = "genesis_replay"
                    win.min_observed_tick = tick
                    win.max_observed_tick = tick
                    st = self.states[addr]
                    st.sqrt_price_x96 = sqrt_p
                    st.tick = tick
                    st.block_number = bn
                    st.log_index = log_idx

        # 3. V3 Mint / Burn
        elif t0 in (V3_MINT_TOPIC.lower(), V3_BURN_TOPIC.lower()):
            dec = LocalStateStore.decode_v3_mint_or_burn_log(log)
            if dec:
                p = dec["pool"].lower()
                if p in self.windows and self.states[p].venue == "v3":
                    win = self.windows[p]
                    win.initialized = True
                    win.init_reason = "genesis_replay"
                    tl = dec["tick_lower"]
                    tu = dec["tick_upper"]
                    amt = dec["amount"]
                    st = self.states[p]
                    if dec["kind"] == "v3_mint":
                        self.store.apply_v3_mint(p, tl, tu, amt, block_number=bn, current_tick=win.tick, state=st, log_index=log_idx)
                    else:
                        self.store.apply_v3_burn(p, tl, tu, amt, block_number=bn, current_tick=win.tick, state=st, log_index=log_idx)
                    # Track global observed tick bounds
                    if win.ticks:
                        win.min_observed_tick = min(win.min_observed_tick, tl, tu)
                        win.max_observed_tick = max(win.max_observed_tick, tl, tu)

        # 4. V3 Swap
        elif t0 in (TOPIC_V3_SWAP.lower(), TOPIC_PANCAKE_V3_SWAP.lower()):
            dec_sw = decode_v3_swap_log(log)
            if dec_sw:
                p = dec_sw["pool"].lower()
                if p in self.windows and self.states[p].venue == "v3":
                    win = self.windows[p]
                    win.sqrt_price_x96 = dec_sw["sqrt_price_x96"]
                    win.tick = dec_sw["tick"]
                    win.liquidity = dec_sw["liquidity"]
                    win.initialized = True
                    win.init_reason = "genesis_replay"
                    st = self.states[p]
                    st.sqrt_price_x96 = dec_sw["sqrt_price_x96"]
                    st.tick = dec_sw["tick"]
                    st.liquidity = dec_sw["liquidity"]
                    st.block_number = bn
                    st.log_index = log_idx

        # 5. V4 Initialize
        elif t0 == TOPIC_V4_INITIALIZE.lower():
            if len(topics) >= 2:
                p_id = topics[1].lower()
                if p_id in self.windows and self.states[p_id].venue == "v4":
                    data_hex = (log.get("data") or "").replace("0x", "")
                    if len(data_hex) >= 320:
                        fee = int(data_hex[0:64], 16)
                        ts = _to_signed(int(data_hex[64:128], 16), 256)
                        hooks = ("0x" + data_hex[128:192][-40:]).lower()
                        sqrt_p = int(data_hex[192:256], 16)
                        tick = _to_signed(int(data_hex[256:320], 16), 256)
                        if hooks != ZERO_ADDR:
                            self.hooked_pools.add(p_id)
                        win = self.windows[p_id]
                        win.fee_pips = fee
                        win.tick_spacing = ts
                        win.sqrt_price_x96 = sqrt_p
                        win.tick = tick
                        win.initialized = True
                        win.init_reason = "genesis_replay"
                        win.min_observed_tick = tick
                        win.max_observed_tick = tick
                        st = self.states[p_id]
                        st.sqrt_price_x96 = sqrt_p
                        st.tick = tick
                        st.block_number = bn
                        st.log_index = log_idx

        # 6. V4 ModifyLiquidity
        elif t0 == V4_MODIFY_LIQUIDITY_TOPIC.lower():
            dec_ml = LocalStateStore.decode_v4_modify_liquidity_log(log)
            if dec_ml:
                p_id = dec_ml["pool_id"].lower()
                if p_id in self.windows and self.states[p_id].venue == "v4":
                    win = self.windows[p_id]
                    win.initialized = True
                    win.init_reason = "genesis_replay"
                    tl = dec_ml["tick_lower"]
                    tu = dec_ml["tick_upper"]
                    delta = dec_ml["liquidity_delta"]
                    st = self.states[p_id]
                    self.store.apply_v4_modify_liquidity(p_id, tl, tu, delta, block_number=bn, current_tick=win.tick, state=st, log_index=log_idx)
                    if win.ticks:
                        win.min_observed_tick = min(win.min_observed_tick, tl, tu)
                        win.max_observed_tick = max(win.max_observed_tick, tl, tu)

        # 7. V4 Swap
        elif t0 == TOPIC_V4_SWAP.lower():
            dec_v4 = decode_v4_swap_log(log)
            if dec_v4:
                p_id = dec_v4["pool_id"].lower()
                if p_id in self.windows and self.states[p_id].venue == "v4":
                    win = self.windows[p_id]
                    win.sqrt_price_x96 = dec_v4["sqrt_price_x96"]
                    win.tick = dec_v4["tick"]
                    win.liquidity = dec_v4["liquidity"]
                    if dec_v4["fee"] > 0:
                        win.fee_pips = dec_v4["fee"]
                    win.initialized = True
                    win.init_reason = "genesis_replay"
                    st = self.states[p_id]
                    st.sqrt_price_x96 = dec_v4["sqrt_price_x96"]
                    st.tick = dec_v4["tick"]
                    st.liquidity = dec_v4["liquidity"]
                    st.block_number = bn
                    st.log_index = log_idx


def verify_against_snapshot(
    rebuilt_states: Dict[str, PoolState],
    rebuilt_windows: Dict[str, LocalTickWindow],
    snapshot_data: Dict[str, Any],
) -> Dict[str, Any]:
    """
    Mandatory correctness gate:
    Compares reconstructed state against on-chain snapshot taken at block B.
    Exact match requirements:
    - V2 reserves exact match.
    - V3/V4 sqrtPriceX96, tick, liquidity exact match.
    - All initialized non-zero ticks and liquidityNet exact match (neither missing nor extra).
    Venue consistency must be >= 99%; otherwise venue is marked STATE_UNVERIFIED.
    """
    snap_pools = snapshot_data.get("pools", {})
    results_by_venue = {
        "v2": {"verified": 0, "total": 0, "failed_pools": []},
        "v3": {"verified": 0, "total": 0, "failed_pools": []},
        "v4": {"verified": 0, "total": 0, "failed_pools": []},
    }

    all_failed_pools: Set[str] = set()

    for pool_key, snap in snap_pools.items():
        pk = pool_key.lower()
        if pk not in rebuilt_states:
            continue

        venue = snap.get("venue", "").lower()
        if venue not in results_by_venue:
            continue

        results_by_venue[venue]["total"] += 1
        st = rebuilt_states[pk]
        mismatches: List[str] = []

        if venue == "v2":
            snap_r0 = snap.get("reserve0")
            snap_r1 = snap.get("reserve1")
            if st.reserve0 != snap_r0 or st.reserve1 != snap_r1:
                mismatches.append(f"reserves mismatch: rebuilt=({st.reserve0},{st.reserve1}) vs snap=({snap_r0},{snap_r1})")

        elif venue in ("v3", "v4"):
            snap_sqrt = snap.get("sqrt_price_x96")
            snap_tick = snap.get("tick")
            snap_liq = snap.get("liquidity")

            if st.sqrt_price_x96 != snap_sqrt:
                mismatches.append(f"sqrtPriceX96 mismatch: rebuilt={st.sqrt_price_x96} vs snap={snap_sqrt}")
            if st.tick != snap_tick:
                mismatches.append(f"tick mismatch: rebuilt={st.tick} vs snap={snap_tick}")
            if st.liquidity != snap_liq:
                mismatches.append(f"liquidity mismatch: rebuilt={st.liquidity} vs snap={snap_liq}")

            # Tick table verification
            win = rebuilt_windows.get(pk)
            rebuilt_ticks = {int(t): val for t, val in win.ticks.items() if val != 0} if win else {}
            snap_raw_ticks = snap.get("ticks") or {}
            snap_ticks = {int(t): val for t, val in snap_raw_ticks.items() if val != 0}

            # Check every initialized tick in snap matches rebuilt
            for t_idx, val in snap_ticks.items():
                if t_idx not in rebuilt_ticks:
                    mismatches.append(f"tick {t_idx} missing in rebuilt table")
                elif rebuilt_ticks[t_idx] != val:
                    mismatches.append(f"tick {t_idx} net mismatch: rebuilt={rebuilt_ticks[t_idx]} vs snap={val}")

            # Check rebuilt has no extra non-zero ticks
            for t_idx in rebuilt_ticks:
                if t_idx not in snap_ticks:
                    mismatches.append(f"tick {t_idx} extra in rebuilt table (not in snap)")

        if not mismatches:
            results_by_venue[venue]["verified"] += 1
        else:
            results_by_venue[venue]["failed_pools"].append({"pool": pk, "errors": mismatches})
            all_failed_pools.add(pk)

    # Evaluate venue pass criteria (>= 99%)
    venue_verdicts = {}
    for v_name, v_data in results_by_venue.items():
        tot = v_data["total"]
        ver = v_data["verified"]
        rate = (ver / tot) if tot > 0 else 1.0
        status = "VERIFIED" if rate >= 0.99 else "STATE_UNVERIFIED"
        venue_verdicts[v_name] = {
            "verified": ver,
            "total": tot,
            "rate": round(rate, 4),
            "status": status,
        }

    return {
        "venue_verdicts": venue_verdicts,
        "failed_pools_count": len(all_failed_pools),
        "failed_pools": sorted(all_failed_pools),
        "details_by_venue": results_by_venue,
    }
