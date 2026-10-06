#!/usr/bin/env python3
"""
tools/chain_census/replay.py: Block-by-block event replay & cyclic arbitrage opportunity quantification.
Conforms strictly to:
- State maintenance: V2 reserves (from Sync/Swap), V3/V4 tick/liquidity/sqrtPriceX96.
- End-of-block two-leg arbitrage search on multi-pool pairs using authentic local_quote.
- End-of-block three-leg triangular arbitrage search (A->B->C->A) restricted to Top-N liquidity tokens.
- Deducts exact fees and known transfer taxes (from tools/rh_tax_probe_cache.py).
- Outputs episode duration (open/close blocks), peak excess bps, and theoretical net profit (after gas).
- Pure offline: no network, no live mutations.
"""

from __future__ import annotations

import argparse
import gzip
import json
import math
import sys
from collections import defaultdict
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from Crypto.Hash import keccak

from tools.shadow.amm_math.v2_math import V2FeeResolution, get_v2_amount_out
from tools.shadow.local_quote import LocalLegResult, quote_leg_v2, quote_leg_v3_v4
from tools.shadow.local_state import LocalTickWindow
from tools.rh_tax_probe_cache import load_cache, get_cached_tax_result, DEFAULT_TAX_RESULT_TTL_SECONDS

# Pre-calculate topic hashes
def compute_keccak_topic(signature: str) -> str:
    k = keccak.new(digest_bits=256)
    k.update(signature.encode("utf-8"))
    return "0x" + k.hexdigest()

TOPIC_V2_SYNC = compute_keccak_topic("Sync(uint112,uint112)")
TOPIC_V2_SWAP = compute_keccak_topic("Swap(address,uint256,uint256,uint256,uint256,address)")
TOPIC_V3_SWAP = compute_keccak_topic("Swap(address,address,int256,int256,uint160,uint128,int24)")
TOPIC_PANCAKE_V3_SWAP = compute_keccak_topic("Swap(address,address,int256,int256,uint160,uint128,int24,uint128,uint128)")
TOPIC_V4_SWAP = compute_keccak_topic("Swap(bytes32,address,int128,int128,uint160,uint128,int24,uint24)")
TOPIC_V4_INITIALIZE = compute_keccak_topic("Initialize(bytes32,address,address,uint24,int24,address,uint160,int24)")
TOPIC_V2_PAIR_CREATED = compute_keccak_topic("PairCreated(address,address,address,uint256)")
TOPIC_V3_POOL_CREATED = compute_keccak_topic("PoolCreated(address,address,uint24,int24,address)")

# Canonical tokens
WETH_ADDR = "0x0bd7d308f8e1639fab988df18a8011f41eacad73".lower()
USDG_ADDR = "0x5fc5360d0400a0fd4f2af552add042d716f1d168".lower()
USDC_ADDR = "0x2c03d64e101735a703bc7d7f7fa083ee91e5d326".lower()
ZERO_ADDR = "0x0000000000000000000000000000000000000000".lower()

# Default gas cost estimate for 2-leg / 3-leg cycle on Robinhood chain
DEFAULT_ESTIMATED_GAS_USED_TWO_LEG = 160_000
DEFAULT_ESTIMATED_GAS_USED_THREE_LEG = 230_000
DEFAULT_GAS_PRICE_GWEI = 0.1  # Low on RH chain
DEFAULT_ETH_PRICE_USDG = 2500.0


def norm_token(addr: Optional[str]) -> str:
    if not addr:
        return ""
    a = addr.lower()
    return WETH_ADDR if a == ZERO_ADDR else a


@dataclass
class ReplayPoolState:
    pool: str
    venue: str  # "v2", "v3", "v4"
    token0: str
    token1: str
    fee: int  # pips (e.g. 3000 = 30 bps)
    tick_spacing: int = 1
    # V2
    reserve0: int = 0
    reserve1: int = 0
    # V3/V4
    sqrt_price_x96: int = 0
    liquidity: int = 0
    tick: int = 0
    hooks: str = ZERO_ADDR
    last_block: int = 0
    # Dynamic tick window for quote
    tick_window: Optional[LocalTickWindow] = None

    def get_price(self) -> Optional[float]:
        """Price of token0 in terms of token1 (token1 per token0)."""
        if self.venue == "v2":
            if self.reserve0 > 0 and self.reserve1 > 0:
                return self.reserve1 / self.reserve0
            return None
        else:
            if self.sqrt_price_x96 > 0:
                return (self.sqrt_price_x96 / (2 ** 96)) ** 2
            return None


@dataclass
class ArbitrageEpisode:
    episode_id: str
    opportunity_type: str  # "TWO_LEG" or "THREE_LEG"
    pools: List[str]
    tokens: List[str]
    open_block: int
    close_block: int
    duration_blocks: int
    peak_excess_bps: float
    peak_net_profit_usdg: float
    optimal_size_in: int
    quote_token: str
    # Filter attributes
    in_whitelist: bool
    tax_covered: bool
    close_le1_frac: float = 0.0  # From pair historical stats
    passed_persistence: bool = True
    passed_min_excess: bool = True
    # Attribution
    taken_by_incumbent: bool = False
    incumbent_tx_hash: Optional[str] = None
    incumbent_block: Optional[int] = None
    incumbent_lag_blocks: Optional[int] = None
    incumbent_gross_profit: Optional[float] = None


class CensusReplayer:
    """
    Stateful replayer maintaining pool states and detecting cyclic arbitrage opportunities.
    """

    def __init__(
        self,
        registry_meta: Optional[Dict[str, Any]] = None,
        tax_cache_data: Optional[Dict[str, Any]] = None,
        top_n_tri_tokens: int = 20,
        min_effective_excess_bps: float = 3.0,
        max_pair_close_le1_frac: float = 0.10,
        gas_price_gwei: float = DEFAULT_GAS_PRICE_GWEI,
        eth_price_usdg: float = DEFAULT_ETH_PRICE_USDG,
    ):
        self.registry_meta = registry_meta or {}
        self.tax_cache = tax_cache_data or {}
        self.top_n_tri_tokens = top_n_tri_tokens
        self.min_effective_excess_bps = min_effective_excess_bps
        self.max_pair_close_le1_frac = max_pair_close_le1_frac
        self.gas_price_gwei = gas_price_gwei
        self.eth_price_usdg = eth_price_usdg

        self.pools: Dict[str, ReplayPoolState] = {}
        self.pairs_to_pools: Dict[Tuple[str, str], Set[str]] = defaultdict(set)
        self.token_activity: Dict[str, int] = defaultdict(int)

        self.active_episodes: Dict[str, ArbitrageEpisode] = {}
        self.completed_episodes: List[ArbitrageEpisode] = []

        # Pair duration history for persistence filter tracking: pair -> [durations]
        self.pair_closed_durations: Dict[Tuple[str, str], List[int]] = defaultdict(list)

        # Pre-seed pools from registry if provided
        self._init_from_registry()

    def _init_from_registry(self) -> None:
        reg_pools = self.registry_meta.get("pools", self.registry_meta)
        if not isinstance(reg_pools, dict):
            return
        for p_key, meta in reg_pools.items():
            if not isinstance(meta, dict):
                continue
            p_addr = p_key.lower()
            t0 = norm_token(meta.get("token0"))
            t1 = norm_token(meta.get("token1"))
            if not t0 or not t1:
                continue
            is_v4 = bool(meta.get("is_v4"))
            is_v3 = bool(meta.get("is_v3"))
            venue = "v4" if is_v4 else ("v3" if is_v3 else "v2")
            fee = int(meta.get("fee", 3000) or 3000)
            ts = int(meta.get("tickSpacing", 1) or 1)
            hooks = str(meta.get("hooks", ZERO_ADDR)).lower()

            st = ReplayPoolState(
                pool=p_addr,
                venue=venue,
                token0=t0,
                token1=t1,
                fee=fee,
                tick_spacing=ts,
                hooks=hooks,
            )
            self.pools[p_addr] = st
            pair_key = tuple(sorted([t0, t1]))
            self.pairs_to_pools[pair_key].add(p_addr)

    def get_token_tax_bps(self, token: str) -> int:
        """Looks up transfer tax deficit in bps from rh_tax_probe_cache. Defaults to 0 for canonical."""
        t_norm = norm_token(token)
        if t_norm in (WETH_ADDR, USDG_ADDR, USDC_ADDR):
            return 0
        tax_res = self.tax_cache.get("tax_results", {})
        # Look for any recent entry for this token
        for k, v in tax_res.items():
            if isinstance(k, str) and k.startswith(t_norm + "|"):
                if isinstance(v, dict):
                    return int(v.get("deficit_bps", 0) or 0)
        return 0

    def is_tax_covered(self, token: str) -> bool:
        t_norm = norm_token(token)
        if t_norm in (WETH_ADDR, USDG_ADDR, USDC_ADDR):
            return True
        slots = self.tax_cache.get("slots", {})
        if t_norm in slots:
            return True
        tax_res = self.tax_cache.get("tax_results", {})
        for k in tax_res.keys():
            if isinstance(k, str) and k.startswith(t_norm + "|"):
                return True
        return False

    def is_pool_in_whitelist(self, pool_addr: str) -> bool:
        reg_pools = self.registry_meta.get("pools", self.registry_meta)
        if isinstance(reg_pools, dict):
            return pool_addr.lower() in reg_pools
        return False

    def process_log(self, log: Dict[str, Any], block_number: int) -> None:
        """Updates internal pool states from a single event log."""
        topics = log.get("topics") or []
        if not topics:
            return
        t0 = topics[0].lower()
        addr = (log.get("address") or "").lower()
        data_hex = (log.get("data") or "").replace("0x", "")

        # 1. Factory PairCreated / PoolCreated / Initialize
        if t0 == TOPIC_V2_PAIR_CREATED.lower():
            if len(topics) >= 3 and len(data_hex) >= 64:
                p = ("0x" + data_hex[24:64]).lower()
                c0 = norm_token("0x" + topics[1][-40:])
                c1 = norm_token("0x" + topics[2][-40:])
                st = ReplayPoolState(pool=p, venue="v2", token0=c0, token1=c1, fee=3000, last_block=block_number)
                self.pools[p] = st
                self.pairs_to_pools[tuple(sorted([c0, c1]))].add(p)
            return

        if t0 == TOPIC_V3_POOL_CREATED.lower():
            if len(topics) >= 4 and len(data_hex) >= 128:
                p = ("0x" + data_hex[88:128]).lower()
                c0 = norm_token("0x" + topics[1][-40:])
                c1 = norm_token("0x" + topics[2][-40:])
                fee = int(topics[3], 16)
                ts = int.from_bytes(bytes.fromhex(data_hex[0:64]), "big", signed=True)
                st = ReplayPoolState(pool=p, venue="v3", token0=c0, token1=c1, fee=fee, tick_spacing=ts, last_block=block_number)
                self.pools[p] = st
                self.pairs_to_pools[tuple(sorted([c0, c1]))].add(p)
            return

        if t0 == TOPIC_V4_INITIALIZE.lower():
            if len(topics) >= 2 and len(data_hex) >= 448:
                pid = topics[1].lower()
                c0 = norm_token("0x" + data_hex[24:64])
                c1 = norm_token("0x" + data_hex[88:128])
                fee = int(data_hex[128:192], 16)
                ts = int.from_bytes(bytes.fromhex(data_hex[192:256]), "big", signed=True)
                hooks = ("0x" + data_hex[280:320]).lower()
                sqrt_p = int(data_hex[320:384], 16)
                tick = int.from_bytes(bytes.fromhex(data_hex[384:448]), "big", signed=True)
                st = ReplayPoolState(
                    pool=pid, venue="v4", token0=c0, token1=c1, fee=fee, tick_spacing=ts,
                    hooks=hooks, sqrt_price_x96=sqrt_p, tick=tick, last_block=block_number
                )
                self.pools[pid] = st
                self.pairs_to_pools[tuple(sorted([c0, c1]))].add(pid)
            return

        # 2. V2 Sync
        if t0 == TOPIC_V2_SYNC.lower():
            st = self.pools.get(addr)
            if st and len(data_hex) >= 128:
                st.reserve0 = int(data_hex[0:64], 16)
                st.reserve1 = int(data_hex[64:128], 16)
                st.last_block = block_number
                self.token_activity[st.token0] += 1
                self.token_activity[st.token1] += 1
            return

        # 3. V3 Swap / Pancake V3 Swap
        if t0 in (TOPIC_V3_SWAP.lower(), TOPIC_PANCAKE_V3_SWAP.lower()):
            st = self.pools.get(addr)
            if st and len(data_hex) >= 320:
                st.sqrt_price_x96 = int(data_hex[128:192], 16)
                st.liquidity = int(data_hex[192:256], 16)
                st.tick = int.from_bytes(bytes.fromhex(data_hex[256:320]), "big", signed=True)
                st.last_block = block_number
                self.token_activity[st.token0] += 1
                self.token_activity[st.token1] += 1
            return

        # 4. V4 Swap
        if t0 == TOPIC_V4_SWAP.lower():
            if len(topics) >= 2:
                pid = topics[1].lower()
                st = self.pools.get(pid)
                if st and len(data_hex) >= 320:
                    st.sqrt_price_x96 = int(data_hex[128:192], 16)
                    st.liquidity = int(data_hex[192:256], 16)
                    st.tick = int.from_bytes(bytes.fromhex(data_hex[256:320]), "big", signed=True)
                    if len(data_hex) >= 384:
                        st.fee = int(data_hex[320:384], 16)
                    st.last_block = block_number
                    self.token_activity[st.token0] += 1
                    self.token_activity[st.token1] += 1
            return

    def quote_pool_leg(self, pool: ReplayPoolState, token_in: str, amount_in: int) -> LocalLegResult:
        """Quotes a single leg on a pool using local_quote functions."""
        if amount_in <= 0:
            return LocalLegResult(ok=False, reason="ZERO_AMOUNT_IN")

        if pool.venue == "v2":
            if pool.reserve0 <= 0 or pool.reserve1 <= 0:
                return LocalLegResult(ok=False, reason="ZERO_RESERVES")
            is_token0_in = (token_in == pool.token0)
            r_in = pool.reserve0 if is_token0_in else pool.reserve1
            r_out = pool.reserve1 if is_token0_in else pool.reserve0
            fee_pips = pool.fee if pool.fee > 100 else pool.fee * 100
            fee_res = V2FeeResolution(
                ok=True, reason="OK", fee_numerator=fee_pips, fee_denominator=1_000_000,
                source="census", verified=True
            )
            return quote_leg_v2(r_in, r_out, amount_in, fee_res)
        else:
            # V3 / V4
            if pool.sqrt_price_x96 <= 0 or pool.liquidity <= 0:
                return LocalLegResult(ok=False, reason="ZERO_LIQUIDITY_OR_PRICE")
            zero_for_one = (token_in == pool.token0)
            if pool.tick_window is None:
                pool.tick_window = LocalTickWindow(
                    ticks={},
                    min_observed_tick=-887272,
                    max_observed_tick=887272,
                    tick_spacing=pool.tick_spacing,
                    fee_pips=pool.fee,
                    initialized=True,
                )

            return quote_leg_v3_v4(
                sqrt_price_x96=pool.sqrt_price_x96,
                tick=pool.tick,
                liquidity=pool.liquidity,
                fee_pips=pool.fee,
                tick_spacing=pool.tick_spacing,
                window=pool.tick_window,
                zero_for_one=zero_for_one,
                amount_in=amount_in,
            )

    def _estimate_gas_cost_usdg(self, is_three_leg: bool) -> float:
        gas_used = DEFAULT_ESTIMATED_GAS_USED_THREE_LEG if is_three_leg else DEFAULT_ESTIMATED_GAS_USED_TWO_LEG
        gas_eth = (gas_used * (self.gas_price_gwei * 1e9)) / 1e18
        return gas_eth * self.eth_price_usdg

    def evaluate_block_opportunities(self, block_number: int) -> None:
        """
        End of block arbitrage evaluation:
        1. Multi-pool two-leg arbitrage.
        2. Triangular 3-leg arbitrage over top liquidity tokens.
        """
        current_block_episodes: Dict[str, Dict[str, Any]] = {}

        # ---------------------------------------------------------
        # 1. Two-Leg Opportunities
        # ---------------------------------------------------------
        for pair_key, pool_addrs in self.pairs_to_pools.items():
            if len(pool_addrs) < 2:
                continue
            active_p_list = [self.pools[p] for p in pool_addrs if p in self.pools]
            # Must have at least two pools with valid prices
            valid_pools = [p for p in active_p_list if p.get_price() is not None]
            if len(valid_pools) < 2:
                continue

            t0, t1 = pair_key
            # Try both directions
            for p_buy in valid_pools:
                for p_sell in valid_pools:
                    if p_buy.pool == p_sell.pool:
                        continue

                    for tin, tmid in [(t0, t1), (t1, t0)]:
                        best_excess_bps, best_net_profit, best_size = self._search_two_leg_profit(
                            p_buy=p_buy, p_sell=p_sell, token_in=tin, token_mid=tmid
                        )
                        if best_net_profit > 0:
                            ep_key = f"TWO_LEG:{p_buy.pool}:{p_sell.pool}:{tin}"
                            current_block_episodes[ep_key] = {
                                "type": "TWO_LEG",
                                "pools": [p_buy.pool, p_sell.pool],
                                "tokens": [tin, tmid],
                                "peak_excess_bps": best_excess_bps,
                                "net_profit_usdg": best_net_profit,
                                "size_in": best_size,
                                "quote_token": tin,
                                "pair_key": pair_key,
                            }

        # ---------------------------------------------------------
        # 2. Three-Leg Opportunities
        # ---------------------------------------------------------
        top_tokens = [t for t, _ in sorted(self.token_activity.items(), key=lambda x: x[1], reverse=True)[:self.top_n_tri_tokens]]
        if len(top_tokens) >= 3:
            tri_opps = self._search_three_leg_opportunities(top_tokens)
            for opp in tri_opps:
                ep_key = f"THREE_LEG:{':'.join(opp['pools'])}:{opp['quote_token']}"
                current_block_episodes[ep_key] = opp

        # ---------------------------------------------------------
        # 3. Update Lifecycle of Episodes
        # ---------------------------------------------------------
        # Active episodes that disappeared in this block -> close them
        disappeared_keys = set(self.active_episodes.keys()) - set(current_block_episodes.keys())
        for k in disappeared_keys:
            ep = self.active_episodes.pop(k)
            ep.duration_blocks = ep.close_block - ep.open_block + 1
            self.completed_episodes.append(ep)
            if len(ep.tokens) >= 2:
                pk = tuple(sorted([ep.tokens[0], ep.tokens[1]]))
                self.pair_closed_durations[pk].append(ep.duration_blocks)

        # Existing or new episodes
        for k, opp_data in current_block_episodes.items():
            if k in self.active_episodes:
                # Update existing
                ep = self.active_episodes[k]
                ep.close_block = block_number
                ep.peak_excess_bps = max(ep.peak_excess_bps, opp_data["peak_excess_bps"])
                ep.peak_net_profit_usdg = max(ep.peak_net_profit_usdg, opp_data["net_profit_usdg"])
            else:
                # Create new
                pk = tuple(sorted([opp_data["tokens"][0], opp_data["tokens"][1]]))
                # Determine persistence filter
                history = self.pair_closed_durations.get(pk, [])
                close_le1_frac = (sum(1 for d in history if d <= 1) / len(history)) if history else 0.0
                passed_persist = bool(close_le1_frac <= self.max_pair_close_le1_frac)
                passed_excess = bool(opp_data["peak_excess_bps"] >= self.min_effective_excess_bps)

                in_wl = all(self.is_pool_in_whitelist(p) for p in opp_data["pools"])
                tax_cov = all(self.is_tax_covered(t) for t in opp_data["tokens"])

                ep = ArbitrageEpisode(
                    episode_id=k,
                    opportunity_type=opp_data["type"],
                    pools=opp_data["pools"],
                    tokens=opp_data["tokens"],
                    open_block=block_number,
                    close_block=block_number,
                    duration_blocks=1,
                    peak_excess_bps=opp_data["peak_excess_bps"],
                    peak_net_profit_usdg=opp_data["net_profit_usdg"],
                    optimal_size_in=opp_data["size_in"],
                    quote_token=opp_data["quote_token"],
                    in_whitelist=in_wl,
                    tax_covered=tax_cov,
                    close_le1_frac=close_le1_frac,
                    passed_persistence=passed_persist,
                    passed_min_excess=passed_excess,
                )
                self.active_episodes[k] = ep

    def _search_two_leg_profit(
        self, p_buy: ReplayPoolState, p_sell: ReplayPoolState, token_in: str, token_mid: str
    ) -> Tuple[float, float, int]:
        """Tests input sizes on p_buy -> p_sell to find maximum theoretical profit."""
        tax_mid_bps = self.get_token_tax_bps(token_mid)
        tax_in_bps = self.get_token_tax_bps(token_in)

        # Candidate sizes: [100, 500, 1000, 5000, 10000] in native decimals
        is_usdg_or_usdc = (token_in in (USDG_ADDR, USDC_ADDR))
        unit = 10**6 if is_usdg_or_usdc else 10**18
        test_amounts = [int(x * unit) for x in [25, 100, 300, 1000, 3000, 10000]]

        gas_cost_usdg = self._estimate_gas_cost_usdg(is_three_leg=False)
        best_excess_bps = 0.0
        best_net_profit = -1.0
        best_size = 0

        for amt_in in test_amounts:
            leg1 = self.quote_pool_leg(p_buy, token_in, amt_in)
            if not leg1.ok or leg1.amount_out <= 0:
                continue
            amt_mid = leg1.amount_out
            if tax_mid_bps > 0:
                amt_mid = (amt_mid * (10000 - tax_mid_bps)) // 10000

            leg2 = self.quote_pool_leg(p_sell, token_mid, amt_mid)
            if not leg2.ok or leg2.amount_out <= 0:
                continue
            amt_out = leg2.amount_out
            if tax_in_bps > 0:
                amt_out = (amt_out * (10000 - tax_in_bps)) // 10000

            if amt_out > amt_in:
                gross_diff = amt_out - amt_in
                gross_profit_usdg = (gross_diff / unit) if is_usdg_or_usdc else (gross_diff / unit) * self.eth_price_usdg
                net_profit = gross_profit_usdg - gas_cost_usdg
                excess_bps = (gross_diff / amt_in) * 10000.0

                if net_profit > best_net_profit:
                    best_net_profit = net_profit
                    best_excess_bps = excess_bps
                    best_size = amt_in

        return best_excess_bps, best_net_profit, best_size

    def _search_three_leg_opportunities(self, top_tokens: List[str]) -> List[Dict[str, Any]]:
        """Finds profitable 3-leg triangular cycles within top liquidity tokens."""
        opps: List[Dict[str, Any]] = []
        token_set = set(top_tokens)

        # Build token graph: token -> {neighbor_token: [pool]}
        adj: Dict[str, Dict[str, List[ReplayPoolState]]] = defaultdict(lambda: defaultdict(list))
        for p in self.pools.values():
            if p.token0 in token_set and p.token1 in token_set:
                adj[p.token0][p.token1].append(p)
                adj[p.token1][p.token0].append(p)

        # Prefer USDG or WETH as base quote token
        base_tokens = [USDG_ADDR, WETH_ADDR]
        tested_cycles: Set[Tuple[str, str, str]] = set()

        for tA in base_tokens:
            if tA not in adj:
                continue
            for tB in adj[tA]:
                if tB == tA:
                    continue
                for tC in adj[tB]:
                    if tC in (tA, tB):
                        continue
                    if tA not in adj[tC]:
                        continue

                    cycle_key = (tA, tB, tC)
                    if cycle_key in tested_cycles:
                        continue
                    tested_cycles.add(cycle_key)

                    # For each pool combination (pick best pool for each hop)
                    pools_ab = adj[tA][tB][:2]
                    pools_bc = adj[tB][tC][:2]
                    pools_ca = adj[tC][tA][:2]

                    for p1 in pools_ab:
                        for p2 in pools_bc:
                            for p3 in pools_ca:
                                excess_bps, net_profit, size_in = self._quote_three_leg(
                                    tA, tB, tC, p1, p2, p3
                                )
                                if net_profit > 0:
                                    opps.append({
                                        "type": "THREE_LEG",
                                        "pools": [p1.pool, p2.pool, p3.pool],
                                        "tokens": [tA, tB, tC],
                                        "peak_excess_bps": excess_bps,
                                        "net_profit_usdg": net_profit,
                                        "size_in": size_in,
                                        "quote_token": tA,
                                    })
        return opps

    def _quote_three_leg(
        self, tA: str, tB: str, tC: str, p1: ReplayPoolState, p2: ReplayPoolState, p3: ReplayPoolState
    ) -> Tuple[float, float, int]:
        tax_B_bps = self.get_token_tax_bps(tB)
        tax_C_bps = self.get_token_tax_bps(tC)
        tax_A_bps = self.get_token_tax_bps(tA)

        is_usdg = (tA == USDG_ADDR)
        unit = 10**6 if is_usdg else 10**18
        test_amounts = [int(x * unit) for x in [100, 500, 1000, 3000]]
        gas_cost_usdg = self._estimate_gas_cost_usdg(is_three_leg=True)

        best_excess_bps = 0.0
        best_net_profit = -1.0
        best_size = 0

        for amt_in in test_amounts:
            # Hop 1: tA -> tB on p1
            leg1 = self.quote_pool_leg(p1, tA, amt_in)
            if not leg1.ok or leg1.amount_out <= 0:
                continue
            amt_B = leg1.amount_out
            if tax_B_bps > 0:
                amt_B = (amt_B * (10000 - tax_B_bps)) // 10000

            # Hop 2: tB -> tC on p2
            leg2 = self.quote_pool_leg(p2, tB, amt_B)
            if not leg2.ok or leg2.amount_out <= 0:
                continue
            amt_C = leg2.amount_out
            if tax_C_bps > 0:
                amt_C = (amt_C * (10000 - tax_C_bps)) // 10000

            # Hop 3: tC -> tA on p3
            leg3 = self.quote_pool_leg(p3, tC, amt_C)
            if not leg3.ok or leg3.amount_out <= 0:
                continue
            amt_out = leg3.amount_out
            if tax_A_bps > 0:
                amt_out = (amt_out * (10000 - tax_A_bps)) // 10000

            if amt_out > amt_in:
                diff = amt_out - amt_in
                gross_usdg = (diff / unit) if is_usdg else (diff / unit) * self.eth_price_usdg
                net_profit = gross_usdg - gas_cost_usdg
                excess_bps = (diff / amt_in) * 10000.0

                if net_profit > best_net_profit:
                    best_net_profit = net_profit
                    best_excess_bps = excess_bps
                    best_size = amt_in

        return best_excess_bps, best_net_profit, best_size

    def finalize(self) -> List[ArbitrageEpisode]:
        """Closes all remaining active episodes and returns full list."""
        for ep in self.active_episodes.values():
            ep.duration_blocks = ep.close_block - ep.open_block + 1
            self.completed_episodes.append(ep)
        self.active_episodes.clear()
        return self.completed_episodes


def replay_logs(
    logs_stream: Iterable[Dict[str, Any]],
    registry_meta: Optional[Dict[str, Any]] = None,
    tax_cache_data: Optional[Dict[str, Any]] = None,
    top_n_tri_tokens: int = 20,
    min_effective_excess_bps: float = 3.0,
    max_pair_close_le1_frac: float = 0.10,
) -> Tuple[List[ArbitrageEpisode], Dict[str, Any]]:
    """
    Executes block-by-block replay on stream of logs.
    Groups logs by blockNumber, updates state, and evaluates opportunities at each block boundary.
    """
    replayer = CensusReplayer(
        registry_meta=registry_meta,
        tax_cache_data=tax_cache_data,
        top_n_tri_tokens=top_n_tri_tokens,
        min_effective_excess_bps=min_effective_excess_bps,
        max_pair_close_le1_frac=max_pair_close_le1_frac,
    )

    current_block: Optional[int] = None
    blocks_processed = 0
    total_logs_processed = 0

    for log in logs_stream:
        bn = log.get("blockNumber")
        if isinstance(bn, str):
            bn = int(bn, 16)
        elif bn is None:
            bn = 0

        if current_block is None:
            current_block = bn
        elif bn != current_block:
            # End of block reached: evaluate opportunities
            replayer.evaluate_block_opportunities(current_block)
            blocks_processed += 1
            current_block = bn

        replayer.process_log(log, bn)
        total_logs_processed += 1

    if current_block is not None:
        replayer.evaluate_block_opportunities(current_block)
        blocks_processed += 1

    episodes = replayer.finalize()

    stats = {
        "blocks_processed": blocks_processed,
        "total_logs_processed": total_logs_processed,
        "total_episodes_found": len(episodes),
        "two_leg_count": sum(1 for e in episodes if e.opportunity_type == "TWO_LEG"),
        "three_leg_count": sum(1 for e in episodes if e.opportunity_type == "THREE_LEG"),
    }
    return episodes, stats


def parse_args():
    parser = argparse.ArgumentParser(description="Replay full-chain logs for arbitrage opportunity census")
    parser.add_argument("--shards-dir", type=Path, required=True, help="Directory containing shard jsonl files")
    parser.add_argument("--registry", type=Path, default=Path("data/pool_registry.json"), help="Registry JSON path")
    parser.add_argument("--tax-cache", type=Path, default=Path("data/rh_tax_probe_cache.json"), help="Tax cache JSON path")
    parser.add_argument("--out", type=Path, default=Path("reports/replay_opportunities.json"), help="Output opportunities JSON path")
    parser.add_argument("--top-n", type=int, default=20, help="Top N tokens for 3-leg search")
    parser.add_argument("--min-excess-bps", type=float, default=3.0, help="Min effective excess bps")
    parser.add_argument("--max-close-le1-frac", type=float, default=0.10, help="Max close <= 1 block frac")
    return parser.parse_args()


def main():
    args = parse_args()
    from tools.chain_census.universe import iter_logs_from_shards

    reg_data = {}
    if args.registry.exists():
        with open(args.registry, "r", encoding="utf-8") as f:
            reg_data = json.load(f)

    tax_data = load_cache(args.tax_cache)

    print(f"[*] Starting replay over shards in {args.shards_dir}...")
    episodes, stats = replay_logs(
        logs_stream=iter_logs_from_shards(args.shards_dir),
        registry_meta=reg_data,
        tax_cache_data=tax_data,
        top_n_tri_tokens=args.top_n,
        min_effective_excess_bps=args.min_excess_bps,
        max_pair_close_le1_frac=args.max_close_le1_frac,
    )
    print(f"[✓] Replay finished: {stats['total_episodes_found']} opportunities across {stats['blocks_processed']} blocks.")
    print(f"    - Two-leg: {stats['two_leg_count']}, Three-leg: {stats['three_leg_count']}")

    args.out.parent.mkdir(parents=True, exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump({
            "stats": stats,
            "episodes": [asdict(e) for e in episodes],
        }, f, indent=2)
    print(f"[✓] Saved replay output to {args.out}")


if __name__ == "__main__":
    main()
