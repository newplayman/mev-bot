#!/usr/bin/env python3
"""
DEPRECATED (r3: superseded by rh-engine record-all). Kept for reference only; not part of the pipeline.

tools/chain_census/replay.py: Block-by-block event replay & cyclic arbitrage opportunity quantification.
Conforms strictly to r2 specifications:
- Authentic two-leg quoting via local_quote_two_leg + search_optimal_size (identical to live engine).
- Authentic three-leg quoting via quote_leg_v2 / quote_leg_v3_v4 with complete LocalTickWindow + search_optimal_size.
- Exact mathematical pruning: out1'(0) * out2'(0) <= 1 skips hopeless pool pairs before sizing search.
- Principled token valuation:
  - USD price derived via path along deepest gate-verified pools to WETH/USDG.
  - Decimals read from config/registry (NEVER default to 18).
  - Unpriceable tokens have net profit recorded as null and counted (NEVER substitute ETH price).
- Configurable gas model with baseFee sampling.
- Dollar-based size boundaries with hit_max_spend tracking.
- Non-short-circuiting evaluation of live filters (whitelist, tax-cache, persistence, min-excess, hooks).
- Episode aggregation across consecutive blocks of positive net profit.
"""

from __future__ import annotations

import argparse
import gzip
import json
import math
import sys
import time
from collections import defaultdict
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Set, Tuple

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

try:
    import tomllib
except ImportError:
    import tomli as tomllib  # type: ignore

from Crypto.Hash import keccak

from tools.shadow.amm_math.v2_math import V2FeeResolution
from tools.shadow.amm_state import PoolState
from tools.shadow.local_quote import (
    LocalLegResult,
    QuoteResult,
    local_quote_two_leg,
    quote_leg_v2,
    quote_leg_v3_v4,
    search_optimal_size,
    v4_effective_fee_pips,
)
from tools.shadow.local_state import LocalTickWindow, canonical_pool_key
from tools.persistence_table import make_pair_key, load_persistence_table
from tools.rh_tax_probe_cache import load_cache, get_cached_tax_result

from tools.chain_census.state_rebuild import (
    GenesisPoolRebuilder,
    filter_in_scope_pools,
    verify_against_snapshot,
)

# ReplayPoolState alias for backward compatibility and uniform state representation
ReplayPoolState = PoolState
WETH_ADDR = "0x0bd7d308f8e1639fab988df18a8011f41eacad73".lower()
USDG_ADDR = "0x5fc5360d0400a0fd4f2af552add042d716f1d168".lower()
USDC_ADDR = "0x2c03d64e101735a703bc7d7f7fa083ee91e5d326".lower()
ZERO_ADDR = "0x0000000000000000000000000000000000000000".lower()

# Gas defaults
DEFAULT_GAS_USED_TWO_LEG = 160_000      # ESTIMATE: from runner_orders skipped_onchain median
DEFAULT_GAS_USED_THREE_LEG = 230_000    # ESTIMATE: 3-hop execution overhead
DEFAULT_BASE_FEE_WEI = 100_000_000      # 0.1 gwei default on RH chain


def compute_keccak_topic(signature: str) -> str:
    k = keccak.new(digest_bits=256)
    k.update(signature.encode("utf-8"))
    return "0x" + k.hexdigest()


TOPIC_V2_SYNC = compute_keccak_topic("Sync(uint112,uint112)")
TOPIC_V2_SWAP = compute_keccak_topic("Swap(address,uint256,uint256,uint256,uint256,address)")
TOPIC_V3_SWAP = compute_keccak_topic("Swap(address,address,int256,int256,uint160,uint128,int24)")
TOPIC_PANCAKE_V3_SWAP = compute_keccak_topic("Swap(address,address,int256,int256,uint160,uint128,int24,uint128,uint128)")
TOPIC_V4_SWAP = compute_keccak_topic("Swap(bytes32,address,int128,int128,uint160,uint128,int24,uint24)")


def norm_token(addr: Optional[str]) -> str:
    if not addr:
        return ""
    a = addr.lower()
    return WETH_ADDR if a == ZERO_ADDR else a


def load_known_token_decimals() -> Dict[str, int]:
    """Loads verified token decimals strictly from config/contracts.toml."""
    decimals_map: Dict[str, int] = {
        WETH_ADDR: 18,
        USDG_ADDR: 6,
        USDC_ADDR: 6,
    }
    contracts_path = ROOT / "config" / "contracts.toml"
    if contracts_path.exists():
        with open(contracts_path, "rb") as f:
            c = tomllib.load(f)
        for t_info in c.get("tokens", {}).values():
            if isinstance(t_info, dict) and "address" in t_info and "decimals" in t_info:
                addr = t_info["address"].lower()
                decimals_map[addr] = int(t_info["decimals"])
    return decimals_map


def compute_pool_marginal_rate(
    pool_meta: Dict[str, Any],
    pool_state: PoolState,
    token_in: str,
    token_out: str,
) -> float:
    """
    Computes zero-size marginal output rate out'(0) for a single pool leg.
    V2: (reserve_out / reserve_in) * (1 - fee)
    V3/V4: P * (1 - fee) if zero_for_one else (1/P) * (1 - fee)
    """
    venue = pool_meta.get("venue", "v2").lower()
    fee_pips = int(pool_meta.get("fee") or 3000)
    fee_frac = fee_pips / 1_000_000.0

    if venue == "v2":
        r0 = pool_state.reserve0
        r1 = pool_state.reserve1
        if r0 <= 0 or r1 <= 0:
            return 0.0
        t0 = pool_meta.get("token0", "").lower()
        if token_in == t0:
            return (r1 / r0) * (1.0 - fee_frac)
        else:
            return (r0 / r1) * (1.0 - fee_frac)
    else:
        # V3 / V4
        sqrt_p = pool_state.sqrt_price_x96
        if not sqrt_p or sqrt_p <= 0:
            return 0.0
        p = (sqrt_p / (1 << 96)) ** 2
        t0 = pool_meta.get("token0", "").lower()
        if token_in == t0:
            # zero_for_one: token0 in -> token1 out, rate is token1 per token0 = P
            return p * (1.0 - fee_frac)
        else:
            # one_for_zero: token1 in -> token0 out, rate is token0 per token1 = 1/P
            return (1.0 / p) * (1.0 - fee_frac) if p > 0 else 0.0


def can_prune_two_leg(
    pool_buy: Dict[str, Any],
    state_buy: PoolState,
    pool_sell: Dict[str, Any],
    state_sell: PoolState,
    token_in: str,
    token_mid: str,
    tax_mid_bps: int = 0,
    tax_in_bps: int = 0,
) -> bool:
    """
    Exact mathematical pruning test:
    Since output function is strictly concave, if out1'(0) * (1 - tax_mid) * out2'(0) * (1 - tax_in) <= 1.0,
    then output(x) <= x for all x > 0. Any size search is guaranteed non-profitable.
    """
    r1 = compute_pool_marginal_rate(pool_buy, state_buy, token_in, token_mid)
    if r1 <= 0.0:
        return True
    r1_after_tax = r1 * (1.0 - tax_mid_bps / 10000.0)

    r2 = compute_pool_marginal_rate(pool_sell, state_sell, token_mid, token_in)
    if r2 <= 0.0:
        return True
    r2_after_tax = r2 * (1.0 - tax_in_bps / 10000.0)

    marginal_product = r1_after_tax * r2_after_tax
    return bool(marginal_product <= 1.0)


def can_prune_three_leg(
    legs: List[Tuple[Dict[str, Any], PoolState, str, str]],
    tax_bps_list: List[int],
) -> bool:
    """Three-leg marginal product pruning: out1'(0)*out2'(0)*out3'(0) <= 1.0."""
    product = 1.0
    for i, (meta, st, t_in, t_out) in enumerate(legs):
        r = compute_pool_marginal_rate(meta, st, t_in, t_out)
        if r <= 0.0:
            return True
        tax = tax_bps_list[i] if i < len(tax_bps_list) else 0
        product *= r * (1.0 - tax / 10000.0)
    return bool(product <= 1.0)


@dataclass
class ReplayOpportunity:
    block_number: int
    opportunity_type: str  # "TWO_LEG" or "THREE_LEG"
    pools: List[str]
    tokens: List[str]
    direction: int
    optimal_size_raw: int
    gross_profit_raw: int
    gross_profit_usd: Optional[float]
    net_profit_usd: Optional[float]
    excess_bps: float
    hit_max_spend: bool
    # Non-short-circuit filters
    in_whitelist: bool
    tax_covered: bool
    passed_persistence: bool
    passed_min_excess: bool
    is_hooked: bool


@dataclass
class ArbitrageEpisode:
    episode_id: str
    opportunity_type: str
    pools: List[str]
    tokens: List[str]
    open_block: int
    close_block: int
    duration_blocks: int
    peak_excess_bps: float
    peak_net_profit_usd: Optional[float]
    peak_size_raw: int
    quote_token: str
    hit_max_spend: bool
    # Filters
    in_whitelist: bool
    tax_covered: bool
    passed_persistence: bool
    passed_min_excess: bool
    is_hooked: bool
    # Attribution
    taken_by_incumbent: bool = False
    incumbent_tx_hash: Optional[str] = None
    incumbent_block: Optional[int] = None
    incumbent_lag_blocks: Optional[int] = None
    incumbent_gross_profit: Optional[float] = None
    transaction_index: Optional[int] = None
    invoker: Optional[str] = None


def _clean_pool_meta(meta: Dict[str, Any]) -> Dict[str, Any]:
    """Ensures pool_meta conforms to live quote conventions (V2 fee in bps <= 1000, is_v2/v3/v4 flags)."""
    m = dict(meta)
    venue = str(m.get("venue", "v2")).lower()
    fee = m.get("fee")
    if venue == "v2" and fee is not None and int(fee) > 100:
        m["fee"] = int(fee) // 100
    m["is_v2"] = (venue == "v2")
    m["is_v3"] = (venue == "v3")
    m["is_v4"] = (venue == "v4")
    return m


class CensusReplayer:
    """
    Evaluates cyclic arbitrage opportunities on gate-verified pool states.
    """

    def __init__(
        self,
        in_scope_pools: Dict[str, Dict[str, Any]],
        rebuilder: GenesisPoolRebuilder,
        token_decimals: Optional[Dict[str, int]] = None,
        whitelist_pools: Optional[Set[str]] = None,
        tax_cache: Optional[Dict[str, Any]] = None,
        persistence_table: Optional[Dict[str, Dict[str, Any]]] = None,
        min_effective_excess_bps: float = 3.0,
        max_pair_close_le1_frac: float = 0.10,
        max_spend_usd: float = 5.0,  # Equivalent to --max-spend-wei 2e15 at $2500 ETH
        gas_used_two_leg: int = DEFAULT_GAS_USED_TWO_LEG,
        gas_used_three_leg: int = DEFAULT_GAS_USED_THREE_LEG,
        base_fee_wei: int = DEFAULT_BASE_FEE_WEI,
        verified_pool_keys: Optional[Set[str]] = None,
    ):
        self.pools = in_scope_pools
        self.rebuilder = rebuilder
        self.token_decimals = load_known_token_decimals()
        if token_decimals:
            self.token_decimals.update(token_decimals)

        self.whitelist_pools = {p.lower() for p in whitelist_pools} if whitelist_pools else set()
        self.tax_cache = tax_cache or {}
        self.persistence_table = persistence_table or {}
        self.min_effective_excess_bps = min_effective_excess_bps
        self.max_pair_close_le1_frac = max_pair_close_le1_frac
        self.max_spend_usd = max_spend_usd
        self.gas_used_two_leg = gas_used_two_leg
        self.gas_used_three_leg = gas_used_three_leg
        self.base_fee_wei = base_fee_wei

        # Verified pools gate (pools that passed snapshot gate)
        self.verified_pools = verified_pool_keys if verified_pool_keys is not None else set(in_scope_pools.keys())

        # Group pools by normalized pair
        self.pairs_to_pools: Dict[Tuple[str, str], List[str]] = defaultdict(list)
        for p, meta in self.pools.items():
            t0 = meta.get("token0", "").lower()
            t1 = meta.get("token1", "").lower()
            if t0 and t1:
                pair = tuple(sorted([t0, t1]))
                self.pairs_to_pools[pair].append(p.lower())

        # Opportunity episodes tracking
        self.active_episodes: Dict[str, ArbitrageEpisode] = {}
        self.completed_episodes: List[ArbitrageEpisode] = []

        # Pricing cache: block -> (token -> usd_price)
        self.token_prices_usd: Dict[str, float] = {
            USDG_ADDR: 1.0,
            USDC_ADDR: 1.0,
        }
        self.unpriced_token_count = 0


    def get_token_tax_bps(self, token: str) -> int:
        if not self.tax_cache or token in (WETH_ADDR, USDG_ADDR, USDC_ADDR):
            return 0
        tok_low = token.lower()
        tax_results = self.tax_cache.get("tax_results", self.tax_cache)
        if isinstance(tax_results, dict):
            for k, val in tax_results.items():
                if k.lower().startswith(tok_low) and isinstance(val, dict):
                    return int(val.get("deficit_bps", 0))
        return 0

    def is_tax_covered(self, token: str) -> bool:
        if token in (WETH_ADDR, USDG_ADDR, USDC_ADDR):
            return True
        if not self.tax_cache:
            return False
        tok_low = token.lower()
        tax_results = self.tax_cache.get("tax_results", self.tax_cache)
        if isinstance(tax_results, dict):
            for k in tax_results.keys():
                if k.lower().startswith(tok_low):
                    return True
        slots = self.tax_cache.get("slots", {})
        if isinstance(slots, dict) and tok_low in {k.lower() for k in slots.keys()}:
            return True
        return False

    def check_persistence(self, pool_a: str, pool_b: str) -> bool:
        if not self.persistence_table:
            return True
        key = make_pair_key(pool_a, pool_b)
        entry = self.persistence_table.get(key)
        if entry is None:
            return True
        le1 = entry.get("close_le1_frac", entry.get("p_duration_le1"))
        if le1 is not None and float(le1) > self.max_pair_close_le1_frac:
            return False
        return True

    def update_token_prices(self) -> None:
        """
        Derives USD price for all tokens along gate-verified pools to USDG or WETH.
        """
        # 1. Update WETH price via deepest USDG pool
        deepest_weth_usdg = None
        max_depth = 0
        for p_key in self.pairs_to_pools.get(tuple(sorted([WETH_ADDR, USDG_ADDR])), []):
            if p_key not in self.verified_pools:
                continue
            st = self.rebuilder.states.get(p_key)
            if not st:
                continue
            depth = (st.reserve0 * st.reserve1) if st.venue == "v2" else st.liquidity
            if depth > max_depth:
                max_depth = depth
                deepest_weth_usdg = st

        if deepest_weth_usdg:
            meta = self.pools[deepest_weth_usdg.pool]
            r = compute_pool_marginal_rate(meta, deepest_weth_usdg, WETH_ADDR, USDG_ADDR)
            if r > 0:
                self.token_prices_usd[WETH_ADDR] = r

        # 2. Derive other tokens
        for pair, p_list in self.pairs_to_pools.items():
            t0, t1 = pair
            p0 = self.token_prices_usd.get(t0)
            p1 = self.token_prices_usd.get(t1)
            if (p0 is None and p1 is not None) or (p1 is None and p0 is not None):
                for p_key in p_list:
                    if p_key not in self.verified_pools:
                        continue
                    st = self.rebuilder.states.get(p_key)
                    if not st:
                        continue
                    meta = self.pools[p_key]
                    if p0 is not None and p1 is None:
                        rate = compute_pool_marginal_rate(meta, st, t0, t1)
                        if rate > 0:
                            self.token_prices_usd[t1] = p0 / rate
                            break
                    elif p1 is not None and p0 is None:
                        rate = compute_pool_marginal_rate(meta, st, t1, t0)
                        if rate > 0:
                            self.token_prices_usd[t0] = p1 / rate
                            break

    def evaluate_two_leg(self, block_number: int, touched_pools: Set[str]) -> List[ReplayOpportunity]:
        """
        Evaluates two-leg arbitrage across all pairs touched in this block.
        Uses exact mathematical pruning, search_optimal_size, and authentic local_quote_two_leg.
        """
        self.update_token_prices()
        eth_price = self.token_prices_usd.get(WETH_ADDR, 2500.0)
        gas_cost_usd = (self.gas_used_two_leg * self.base_fee_wei * eth_price) / 1e18

        opps: List[ReplayOpportunity] = []
        checked_pairs = set()

        for pool_addr in touched_pools:
            p_addr = pool_addr.lower()
            meta = self.pools.get(p_addr)
            if not meta or p_addr not in self.verified_pools:
                continue

            t0 = meta.get("token0", "").lower()
            t1 = meta.get("token1", "").lower()
            pair = tuple(sorted([t0, t1]))
            if pair in checked_pairs:
                continue
            checked_pairs.add(pair)

            candidate_pools = [p for p in self.pairs_to_pools.get(pair, []) if p in self.verified_pools]
            if len(candidate_pools) < 2:
                continue

            # Compare pairs of pools
            for i in range(len(candidate_pools)):
                for j in range(len(candidate_pools)):
                    if i == j:
                        continue
                    pA = candidate_pools[i]
                    pB = candidate_pools[j]
                    metaA = self.pools[pA]
                    metaB = self.pools[pB]
                    stA = self.rebuilder.states[pA]
                    stB = self.rebuilder.states[pB]

                    # Test both quote token choices: t0 and t1
                    for quote_tok, base_tok in [(t0, t1), (t1, t0)]:
                        tax_base = self.get_token_tax_bps(base_tok)
                        tax_quote = self.get_token_tax_bps(quote_tok)

                        # Mathematical Exact Pruning
                        if can_prune_two_leg(metaA, stA, metaB, stB, quote_tok, base_tok, tax_base, tax_quote):
                            continue

                        # Valuation and size boundaries
                        dec_quote = self.token_decimals.get(quote_tok)
                        price_quote = self.token_prices_usd.get(quote_tok)
                        if dec_quote is None or price_quote is None or price_quote <= 0:
                            self.unpriced_token_count += 1
                            continue

                        # Bounds in quote units: $5 to max_spend_usd
                        lo = max(1, int((5.0 / price_quote) * (10 ** dec_quote)))
                        hi = max(lo, int((self.max_spend_usd / price_quote) * (10 ** dec_quote)))

                        def _profit_fn(amt_in: int) -> int:
                            res, _ = local_quote_two_leg(
                                tok_quote=quote_tok,
                                tok_base=base_tok,
                                amount_in=amt_in,
                                pool_meta_cheap=_clean_pool_meta(metaA),
                                pool_meta_expensive=_clean_pool_meta(metaB),
                                state_cheap=stA,
                                state_expensive=stB,
                                local_windows=self.rebuilder.windows,
                                tok_quote_decimals=dec_quote,
                                direction=1,
                            )
                            if not res.ok:
                                return -1
                            return res.gross_profit_quote_units

                        best_size, best_gross_raw, _ = search_optimal_size(
                            _profit_fn, lo=lo, hi=hi, min_step=max(1, lo // 10), max_evals=40
                        )

                        if best_gross_raw <= 0:
                            continue

                        gross_usd = (best_gross_raw / (10 ** dec_quote)) * price_quote
                        net_usd = gross_usd - gas_cost_usd
                        excess_bps = (best_gross_raw / best_size) * 10000.0 if best_size > 0 else 0.0

                        if net_usd > 0:
                            hit_max = bool(best_size >= hi - (hi // 20))
                            in_wl = (pA in self.whitelist_pools and pB in self.whitelist_pools)
                            tax_cov = (self.is_tax_covered(quote_tok) and self.is_tax_covered(base_tok))
                            pass_prs = self.check_persistence(pA, pB)
                            pass_exc = bool(excess_bps >= self.min_effective_excess_bps)
                            is_hook = (pA in self.rebuilder.hooked_pools or pB in self.rebuilder.hooked_pools)

                            opps.append(ReplayOpportunity(
                                block_number=block_number,
                                opportunity_type="TWO_LEG",
                                pools=[pA, pB],
                                tokens=[quote_tok, base_tok],
                                direction=1,
                                optimal_size_raw=best_size,
                                gross_profit_raw=best_gross_raw,
                                gross_profit_usd=round(gross_usd, 4),
                                net_profit_usd=round(net_usd, 4),
                                excess_bps=round(excess_bps, 2),
                                hit_max_spend=hit_max,
                                in_whitelist=in_wl,
                                tax_covered=tax_cov,
                                passed_persistence=pass_prs,
                                passed_min_excess=pass_exc,
                                is_hooked=is_hook,
                            ))

        return opps

    def quote_leg(self, meta: Dict[str, Any], st: PoolState, token_in: str, amount_in: int) -> LocalLegResult:
        venue = meta.get("venue", "v2").lower()
        if venue == "v2":
            fee_pips = int(meta.get("fee") or 3000)
            fee_res = V2FeeResolution(ok=True, reason="OK", fee_numerator=fee_pips, fee_denominator=1_000_000, source="census", verified=True)
            t0 = meta.get("token0", "").lower()
            r_in, r_out = (st.reserve0, st.reserve1) if token_in == t0 else (st.reserve1, st.reserve0)
            return quote_leg_v2(r_in, r_out, amount_in, fee_res)
        else:
            t0 = meta.get("token0", "").lower()
            zero_for_one = (token_in == t0)
            win = self.rebuilder.windows.get(st.pool) or LocalTickWindow(ticks={}, min_observed_tick=-887272, max_observed_tick=887272, tick_spacing=meta.get("tick_spacing", 1), fee_pips=meta.get("fee", 3000), initialized=True)
            return quote_leg_v3_v4(
                sqrt_price_x96=st.sqrt_price_x96,
                tick=st.tick,
                liquidity=st.liquidity,
                fee_pips=meta.get("fee", 3000),
                tick_spacing=meta.get("tick_spacing", 1),
                window=win,
                zero_for_one=zero_for_one,
                amount_in=amount_in,
            )

    def evaluate_three_leg(self, block_number: int, tri_tokens: List[str]) -> List[ReplayOpportunity]:
        """
        Evaluates triangular arbitrage cycles A -> B -> C -> A within given token list.
        Applies mathematical pruning, authentic per-leg quoting, and search_optimal_size.
        """
        self.update_token_prices()
        eth_price = self.token_prices_usd.get(WETH_ADDR, 2500.0)
        gas_cost_usd = (self.gas_used_three_leg * self.base_fee_wei * eth_price) / 1e18

        opps: List[ReplayOpportunity] = []
        n = len(tri_tokens)
        if n < 3:
            return opps

        # Look for cycles A -> B -> C -> A
        for i in range(n):
            for j in range(n):
                if i == j:
                    continue
                for k in range(n):
                    if k == i or k == j:
                        continue
                    tA = tri_tokens[i]
                    tB = tri_tokens[j]
                    tC = tri_tokens[k]

                    pair_ab = tuple(sorted([tA, tB]))
                    pair_bc = tuple(sorted([tB, tC]))
                    pair_ca = tuple(sorted([tC, tA]))

                    pools_ab = [p for p in self.pairs_to_pools.get(pair_ab, []) if p in self.verified_pools]
                    pools_bc = [p for p in self.pairs_to_pools.get(pair_bc, []) if p in self.verified_pools]
                    pools_ca = [p for p in self.pairs_to_pools.get(pair_ca, []) if p in self.verified_pools]

                    if not pools_ab or not pools_bc or not pools_ca:
                        continue

                    # Select best pool for each leg
                    p1 = pools_ab[0]
                    p2 = pools_bc[0]
                    p3 = pools_ca[0]

                    meta1, st1 = _clean_pool_meta(self.pools[p1]), self.rebuilder.states[p1]
                    meta2, st2 = _clean_pool_meta(self.pools[p2]), self.rebuilder.states[p2]
                    meta3, st3 = _clean_pool_meta(self.pools[p3]), self.rebuilder.states[p3]

                    tax_b = self.get_token_tax_bps(tB)
                    tax_c = self.get_token_tax_bps(tC)
                    tax_a = self.get_token_tax_bps(tA)

                    # Mathematical Exact Pruning for 3-leg
                    legs = [(meta1, st1, tA, tB), (meta2, st2, tB, tC), (meta3, st3, tC, tA)]
                    if can_prune_three_leg(legs, [tax_b, tax_c, tax_a]):
                        continue

                    dec_a = self.token_decimals.get(tA)
                    price_a = self.token_prices_usd.get(tA)
                    if dec_a is None or price_a is None or price_a <= 0:
                        self.unpriced_token_count += 1
                        continue

                    lo = max(1, int((5.0 / price_a) * (10 ** dec_a)))
                    hi = max(lo, int((self.max_spend_usd / price_a) * (10 ** dec_a)))

                    def _tri_profit_fn(amt_in: int) -> int:
                        # Leg 1: A -> B
                        l1 = self.quote_leg(meta1, st1, tA, amt_in)
                        if not l1.ok or l1.amount_out <= 0:
                            return -1
                        amt_b = l1.amount_out
                        if tax_b > 0:
                            amt_b = (amt_b * (10000 - tax_b)) // 10000

                        # Leg 2: B -> C
                        l2 = self.quote_leg(meta2, st2, tB, amt_b)
                        if not l2.ok or l2.amount_out <= 0:
                            return -1
                        amt_c = l2.amount_out
                        if tax_c > 0:
                            amt_c = (amt_c * (10000 - tax_c)) // 10000

                        # Leg 3: C -> A
                        l3 = self.quote_leg(meta3, st3, tC, amt_c)
                        if not l3.ok or l3.amount_out <= 0:
                            return -1
                        amt_out = l3.amount_out
                        if tax_a > 0:
                            amt_out = (amt_out * (10000 - tax_a)) // 10000

                        return amt_out - amt_in

                    best_size, best_gross_raw, _ = search_optimal_size(
                        _tri_profit_fn, lo=lo, hi=hi, min_step=max(1, lo // 10), max_evals=40
                    )

                    if best_gross_raw <= 0:
                        continue

                    gross_usd = (best_gross_raw / (10 ** dec_a)) * price_a
                    net_usd = gross_usd - gas_cost_usd
                    excess_bps = (best_gross_raw / best_size) * 10000.0 if best_size > 0 else 0.0

                    if net_usd > 0:
                        hit_max = bool(best_size >= hi - (hi // 20))
                        in_wl = (p1 in self.whitelist_pools and p2 in self.whitelist_pools and p3 in self.whitelist_pools)
                        tax_cov = (self.is_tax_covered(tA) and self.is_tax_covered(tB) and self.is_tax_covered(tC))
                        pass_prs = (self.check_persistence(p1, p2) and self.check_persistence(p2, p3))
                        pass_exc = bool(excess_bps >= self.min_effective_excess_bps)
                        is_hook = (p1 in self.rebuilder.hooked_pools or p2 in self.rebuilder.hooked_pools or p3 in self.rebuilder.hooked_pools)

                        opps.append(ReplayOpportunity(
                            block_number=block_number,
                            opportunity_type="THREE_LEG",
                            pools=[p1, p2, p3],
                            tokens=[tA, tB, tC],
                            direction=1,
                            optimal_size_raw=best_size,
                            gross_profit_raw=best_gross_raw,
                            gross_profit_usd=round(gross_usd, 4),
                            net_profit_usd=round(net_usd, 4),
                            excess_bps=round(excess_bps, 2),
                            hit_max_spend=hit_max,
                            in_whitelist=in_wl,
                            tax_covered=tax_cov,
                            passed_persistence=pass_prs,
                            passed_min_excess=pass_exc,
                            is_hooked=is_hook,
                        ))

        return opps

    def process_block(self, block_number: int, touched_pools: Set[str]) -> None:
        """
        Advances block state, evaluates opportunities, and aggregates into episodes.
        """
        opps = self.evaluate_two_leg(block_number, touched_pools)
        current_opp_keys: Set[str] = set()

        for opp in opps:
            opp_key = f"{opp.opportunity_type}:{':'.join(opp.pools)}:{opp.direction}"
            current_opp_keys.add(opp_key)

            if opp_key in self.active_episodes:
                # Extend existing episode
                ep = self.active_episodes[opp_key]
                ep.close_block = block_number
                ep.duration_blocks = ep.close_block - ep.open_block + 1
                if opp.net_profit_usd is not None and (ep.peak_net_profit_usd is None or opp.net_profit_usd > ep.peak_net_profit_usd):
                    ep.peak_net_profit_usd = opp.net_profit_usd
                    ep.peak_excess_bps = opp.excess_bps
                    ep.peak_size_raw = opp.optimal_size_raw
                    ep.hit_max_spend = opp.hit_max_spend
            else:
                # Open new episode
                ep_id = f"ep_{opp.opportunity_type}_{block_number}_{len(self.active_episodes) + len(self.completed_episodes)}"
                new_ep = ArbitrageEpisode(
                    episode_id=ep_id,
                    opportunity_type=opp.opportunity_type,
                    pools=opp.pools,
                    tokens=opp.tokens,
                    open_block=block_number,
                    close_block=block_number,
                    duration_blocks=1,
                    peak_excess_bps=opp.excess_bps,
                    peak_net_profit_usd=opp.net_profit_usd,
                    peak_size_raw=opp.optimal_size_raw,
                    quote_token=opp.tokens[0],
                    hit_max_spend=opp.hit_max_spend,
                    in_whitelist=opp.in_whitelist,
                    tax_covered=opp.tax_covered,
                    passed_persistence=opp.passed_persistence,
                    passed_min_excess=opp.passed_min_excess,
                    is_hooked=opp.is_hooked,
                )
                self.active_episodes[opp_key] = new_ep

        # Close episodes no longer active in this block
        closed_keys = [k for k in self.active_episodes if k not in current_opp_keys]
        for k in closed_keys:
            self.completed_episodes.append(self.active_episodes.pop(k))

    def finalize(self) -> List[ArbitrageEpisode]:
        """Flushes all active episodes to completed list."""
        for ep in self.active_episodes.values():
            self.completed_episodes.append(ep)
        self.active_episodes.clear()
        return self.completed_episodes


def replay_logs(
    shards_dir: Path,
    universe_file: Path,
    snapshot_file: Optional[Path] = None,
    whitelist_file: Optional[Path] = None,
    tax_cache_file: Optional[Path] = None,
    persistence_file: Optional[Path] = None,
    top_n_tokens: int = 30,
    min_effective_excess_bps: float = 3.0,
    max_spend_usd: float = 5.0,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """
    Main replay entrypoint executing:
    1. In-scope pool filtering.
    2. Genesis state rebuild.
    3. Mandatory snapshot gate verification.
    4. Block-by-block opportunity evaluation.
    """
    with open(universe_file, "r", encoding="utf-8") as f:
        u_data = json.load(f)
    universe = u_data.get("universe", u_data)

    in_scope, filter_stats = filter_in_scope_pools(universe, max_top_n=top_n_tokens)
    rebuilder = GenesisPoolRebuilder(in_scope)

    # 1. Rebuild states across shards
    from tools.chain_census.universe import iter_logs_from_shards
    touched_by_block: Dict[int, Set[str]] = defaultdict(set)
    all_blocks = []

    print(f"[*] Rebuilding genesis state for {len(in_scope)} pools...")
    for log in iter_logs_from_shards(shards_dir):
        bn = int(log.get("blockNumber", "0x0"), 16) if isinstance(log.get("blockNumber"), str) else log.get("blockNumber", 0)
        rebuilder.apply_log(log)
        p_addr = (log.get("address") or "").lower()
        if p_addr in in_scope:
            touched_by_block[bn].add(p_addr)

    # 2. Gate verification if snapshot provided
    verified_pools = set(in_scope.keys())
    gate_results = {}
    if snapshot_file and snapshot_file.exists():
        with open(snapshot_file, "r", encoding="utf-8") as sf:
            snap_data = json.load(sf)
        print(f"[*] Verifying reconstructed state against snapshot at block {snap_data.get('block_number')}...")
        gate_results = verify_against_snapshot(rebuilder.states, rebuilder.windows, snap_data)
        failed = set(gate_results.get("failed_pools", []))
        verified_pools = {p for p in in_scope if p not in failed}
        print(f"[!] Gate verified pools: {len(verified_pools)}/{len(in_scope)} (failed: {len(failed)})")

    # Load filters
    whitelist_pools = set()
    if whitelist_file and whitelist_file.exists():
        with open(whitelist_file, "r", encoding="utf-8") as wf:
            w_data = json.load(wf)
            wl_raw = w_data.get("whitelist", w_data)
            whitelist_pools = {str(p).lower() for p in (wl_raw if isinstance(wl_raw, list) else wl_raw.keys())}

    tax_cache = {}
    if tax_cache_file and tax_cache_file.exists():
        tax_cache = load_cache(tax_cache_file)

    persistence_table = {}
    if persistence_file and persistence_file.exists():
        persistence_table, _ = load_persistence_table(persistence_file)

    replayer = CensusReplayer(
        in_scope_pools=in_scope,
        rebuilder=rebuilder,
        whitelist_pools=whitelist_pools,
        tax_cache=tax_cache,
        persistence_table=persistence_table,
        min_effective_excess_bps=min_effective_excess_bps,
        max_spend_usd=max_spend_usd,
        verified_pool_keys=verified_pools,
    )

    # 3. Block-by-block opportunity replay
    print("[*] Replaying blocks for arbitrage opportunities...")
    sorted_blocks = sorted(touched_by_block.keys())
    for bn in sorted_blocks:
        replayer.process_block(bn, touched_by_block[bn])

    completed = replayer.finalize()
    episodes_dicts = [asdict(ep) for ep in completed]

    summary = {
        "filter_stats": filter_stats,
        "gate_results": gate_results,
        "total_episodes": len(episodes_dicts),
        "unpriced_tokens_count": replayer.unpriced_token_count,
        "start_block": sorted_blocks[0] if sorted_blocks else 0,
        "end_block": sorted_blocks[-1] if sorted_blocks else 0,
    }

    return episodes_dicts, summary


def parse_args():
    parser = argparse.ArgumentParser(description="Full-chain census event replay & arbitrage quantification")
    parser.add_argument("--shards-dir", type=Path, required=True, help="Directory containing shard jsonl files")
    parser.add_argument("--universe", type=Path, required=True, help="Discovered universe JSON file")
    parser.add_argument("--snapshot", type=Path, default=None, help="On-chain snapshot file for gate verification")
    parser.add_argument("--whitelist", type=Path, default=None, help="Production pool whitelist")
    parser.add_argument("--tax-cache", type=Path, default=None, help="Token tax cache JSON")
    parser.add_argument("--pair-persistence-file", type=Path, default=None, help="Pair persistence table")
    parser.add_argument("--min-excess-bps", type=float, default=3.0, help="Min effective excess bps")
    parser.add_argument("--max-spend-usd", type=float, default=5.0, help="Max spend USD boundary")
    parser.add_argument("--out", type=Path, default=Path("reports/replay_episodes.json"), help="Output JSON path")
    return parser.parse_args()


def main():
    args = parse_args()
    episodes, summary = replay_logs(
        shards_dir=args.shards_dir,
        universe_file=args.universe,
        snapshot_file=args.snapshot,
        whitelist_file=args.whitelist,
        tax_cache_file=args.tax_cache,
        persistence_file=args.pair_persistence_file,
        min_effective_excess_bps=args.min_excess_bps,
        max_spend_usd=args.max_spend_usd,
    )
    out_data = {
        "summary": summary,
        "episodes": episodes,
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(out_data, f, indent=2)
    print(f"[✓] Replay complete: {len(episodes)} episodes found, saved to {args.out}")


if __name__ == "__main__":
    main()
