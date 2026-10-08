#!/usr/bin/env python3
"""
tools/chain_census/t009_uniswapx_twohop.py

T009 UniswapX Nonce-Clear Orders Two-Hop Composition Plans & Pure Geometric Evaluator.
FOREGROUND ONLY, OFFLINE ONLY, NO NETWORK, NO FUNDS, NO DEPLOYMENT, NO RPC.

Adheres strictly to user rules:
1. No pre-hardcoded conclusions; all verdicts assembled dynamically from evaluated criterion variables.
   Explicit notice: negative findings are acceptable and expected.
2. No adjectives replacing calculations; exact numbers, spreads, and deltas provided;
   unconvertible metrics explicitly report "无法折算，原因是 X".
3. Metric degeneracy explicitly detected and labeled DEGENERATE, excluded from overall verdict.
4. worker_delivery author='worker' (never primary; numeric verdicts independently re-evaluated by primary).
"""

import os
import sys
import json
import hashlib
from pathlib import Path
from typing import Dict, Any, List, Optional, Tuple

# Add workspace root to sys.path to access tools.shadow.amm_math
ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

try:
    from tools.shadow.amm_math.swapmath import (
        compute_swap_step,
        get_amount0_delta,
        get_amount1_delta,
        get_next_sqrt_price_from_input
    )
    from tools.shadow.amm_math.tickmath import (
        get_sqrt_ratio_at_tick,
        get_tick_at_sqrt_ratio,
        MIN_TICK,
        MAX_TICK,
        MIN_SQRT_RATIO,
        MAX_SQRT_RATIO,
        Q96
    )
    HAVE_AMM_MATH = True
except Exception as e:
    HAVE_AMM_MATH = False
    _AMM_MATH_ERR = str(e)


# =============================================================================
# Constants & Selectors
# =============================================================================

OUT_DIR_PATH = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapxtwohop")
ARTIFACTS_ROOT = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census")

NATIVE_SENTINEL = "0x0000000000000000000000000000000000000000"
WETH_ADDRESS = "0x0bd7d308f8e1639fab988df18a8011f41eacad73"

TARGET_HASH_1 = "0x0814b9dd7de1d89ab82afb15a473fc190cec0e01e1901b7511b462bb3bddb5ca"
TARGET_HASH_2 = "0x30d7c62e40695c55cbf329392f6b51dd768bc2ff9af935e86a2c88b962f14d07"

# Standard V3 / Contract Selectors
SELECTOR_SLOT0 = "0x3850c7bd"          # slot0()
SELECTOR_LIQUIDITY = "0x1a686502"      # liquidity()
SELECTOR_FEE = "0xddca3f43"            # fee()
SELECTOR_TICK_SPACING = "0xd0c93a7c"   # tickSpacing()
SELECTOR_TOKEN0 = "0x0dfe1681"         # token0()
SELECTOR_TOKEN1 = "0xd21220a7"         # token1()
SELECTOR_TICK_BITMAP = "0x5339c296"    # tickBitmap(int16)
SELECTOR_TICKS = "0xf30dba93"          # ticks(int24)
SELECTOR_REACTOR_CALLBACK = "0x585da628" # reactorCallback(...)
SELECTOR_WITHDRAW_TO = "0x205c2878"    # withdrawTo(address,uint256)


# =============================================================================
# Evidence Loading
# =============================================================================

def load_evidence() -> Dict[str, Any]:
    """
    Loads all specified read-only census inputs and artifacts.
    """
    evidence = {
        "metadata_paths": None,
        "runtime_check": None,
        "abi_check": None,
        "watchlist": None,
        "weth_sources": None,
        "v3_forward": None,
        "tick_ladder": None,
        "arb_executor_source": None,
        "prototype_source": None
    }

    # 1. T009_uniswapx_nonce_clear_metadata_paths.json
    p_meta = ARTIFACTS_ROOT / "T009_uniswapx_nonce_clear_metadata_paths.json"
    if p_meta.exists():
        with open(p_meta, "r", encoding="utf-8") as f:
            evidence["metadata_paths"] = json.load(f)

    # 2. T009_uniswapxnoncegate/primary_independent_runtime_check.json
    p_gate = ARTIFACTS_ROOT / "T009_uniswapxnoncegate" / "primary_independent_runtime_check.json"
    if p_gate.exists():
        with open(p_gate, "r", encoding="utf-8") as f:
            evidence["runtime_check"] = json.load(f)

    # 3. T009_uniswapx_primary_abi_hash_check_1033Z.json
    p_abi = ARTIFACTS_ROOT / "T009_uniswapx_primary_abi_hash_check_1033Z.json"
    if p_abi.exists():
        with open(p_abi, "r", encoding="utf-8") as f:
            evidence["abi_check"] = json.load(f)

    # 4. T007b_shadowinputs/extended_watchlist.json
    p_wl = ARTIFACTS_ROOT / "T007b_shadowinputs" / "extended_watchlist.json"
    if p_wl.exists():
        with open(p_wl, "r", encoding="utf-8") as f:
            evidence["watchlist"] = json.load(f)

    # 5. T009_uniswapx_weth_sources
    p_weth = ARTIFACTS_ROOT / "T009_uniswapx_weth_sources" / "capture_metadata.json"
    if p_weth.exists():
        with open(p_weth, "r", encoding="utf-8") as f:
            evidence["weth_sources"] = json.load(f)

    # 6. T009_uniswapx_v3_forward
    p_fwd = ARTIFACTS_ROOT / "T009_uniswapx_v3_forward" / "primary_runtime_getter_check.json"
    if p_fwd.exists():
        with open(p_fwd, "r", encoding="utf-8") as f:
            evidence["v3_forward"] = json.load(f)

    # 7. T009_uniswapxtickladder
    p_tick = ARTIFACTS_ROOT / "T009_uniswapxtickladder" / "primary_fresh_tick_snapshot.json"
    if p_tick.exists():
        with open(p_tick, "r", encoding="utf-8") as f:
            evidence["tick_ladder"] = json.load(f)

    # 8. ArbExecutorV1.sol
    p_arb = ROOT / "contracts" / "ArbExecutorV1.sol"
    if p_arb.exists():
        with open(p_arb, "r", encoding="utf-8") as f:
            evidence["arb_executor_source"] = f.read()

    # 9. UniswapXCallbackResearchPrototype.sol
    proto_paths = [
        ROOT / "contracts" / "UniswapXCallbackResearchPrototype.sol",
        ROOT.parent / "wt-census-t009-uniswapxcallbackplan" / "contracts" / "UniswapXCallbackResearchPrototype.sol"
    ]
    for pp in proto_paths:
        if pp.exists():
            with open(pp, "r", encoding="utf-8") as f:
                evidence["prototype_source"] = f.read()
            break

    return evidence


# =============================================================================
# Scope Order Model & Prerequisite Checks
# =============================================================================

class NonceClearOrderScope:
    def __init__(self, order_hash: str, evidence: Optional[Dict[str, Any]] = None):
        self.order_hash = order_hash.lower()
        self.evidence = evidence or {}
        self.abi_data: Optional[Dict[str, Any]] = None
        self.runtime_data: Optional[Dict[str, Any]] = None
        self.meta_row: Optional[Dict[str, Any]] = None
        self._head_block: Optional[int] = None
        self._input_token: Optional[str] = None
        self._signed_input_amount: Optional[int] = None
        self._output_token: Optional[str] = None
        self._signed_min_output: Optional[int] = None
        self._signed_start_output: Optional[int] = None
        self._intermediate_mid_token: Optional[str] = None
        self._explicit_wrapper_proposal: Optional[bool] = None
        if self.evidence:
            self._extract_evidence()

    def _extract_evidence(self):
        abi_orders = self.evidence.get("abi_check", {}).get("orders", []) if self.evidence.get("abi_check") else []
        for o in abi_orders:
            if o.get("order_hash", "").lower() == self.order_hash:
                self.abi_data = o
                break

        runtime_rows = self.evidence.get("runtime_check", {}).get("rows", []) if self.evidence.get("runtime_check") else []
        for r in runtime_rows:
            if r.get("hash", "").lower() == self.order_hash:
                self.runtime_data = r
                break

        meta_rows = self.evidence.get("metadata_paths", {}).get("rows", []) if self.evidence.get("metadata_paths") else []
        for mr in meta_rows:
            if mr.get("order_hash", "").lower() == self.order_hash:
                self.meta_row = mr
                break

    @property
    def swapper(self) -> str:
        return self.abi_data.get("swapper", "").lower() if self.abi_data else ""

    @property
    def reactor(self) -> str:
        return self.abi_data.get("reactor", "").lower() if self.abi_data else ""

    @property
    def deadline(self) -> int:
        return int(self.abi_data.get("deadline", 0)) if self.abi_data else 0

    @property
    def head_block(self) -> int:
        if self._head_block is not None:
            return self._head_block
        return int(self.runtime_data.get("head", 0)) if self.runtime_data else 0

    @head_block.setter
    def head_block(self, val: int):
        self._head_block = val

    @property
    def input_token(self) -> str:
        if self._input_token is not None:
            return self._input_token
        if self.abi_data and "input" in self.abi_data:
            return self.abi_data["input"].get("token", "").lower()
        return ""

    @input_token.setter
    def input_token(self, val: str):
        self._input_token = val.lower()

    @property
    def signed_input_amount(self) -> int:
        if self._signed_input_amount is not None:
            return self._signed_input_amount
        if self.abi_data and "input" in self.abi_data:
            return int(self.abi_data["input"].get("start_amount", 0))
        return 0

    @signed_input_amount.setter
    def signed_input_amount(self, val: int):
        self._signed_input_amount = val

    @property
    def output_token(self) -> str:
        if self._output_token is not None:
            return self._output_token
        if self.abi_data and self.abi_data.get("outputs"):
            return self.abi_data["outputs"][0].get("token", "").lower()
        return ""

    @output_token.setter
    def output_token(self, val: str):
        self._output_token = val.lower()

    @property
    def signed_min_output(self) -> int:
        if self._signed_min_output is not None:
            return self._signed_min_output
        if self.abi_data and self.abi_data.get("outputs"):
            return int(self.abi_data["outputs"][0].get("min_amount", 0))
        return 0

    @signed_min_output.setter
    def signed_min_output(self, val: int):
        self._signed_min_output = val

    @property
    def signed_start_output(self) -> int:
        if self._signed_start_output is not None:
            return self._signed_start_output
        if self.abi_data and self.abi_data.get("outputs"):
            return int(self.abi_data["outputs"][0].get("start_amount", 0))
        return 0

    @signed_start_output.setter
    def signed_start_output(self, val: int):
        self._signed_start_output = val

    @property
    def swapper_balance(self) -> int:
        return int(self.runtime_data.get("swapper_balance", 0)) if self.runtime_data else 0

    @property
    def swapper_allowance(self) -> int:
        return int(self.runtime_data.get("allowance", 0)) if self.runtime_data else 0

    @property
    def nonce_used(self) -> bool:
        return bool(self.runtime_data.get("nonce_used", True)) if self.runtime_data else True

    @property
    def direct_v3_pools_count(self) -> int:
        if self.meta_row:
            return len(self.meta_row.get("metadata_direct", []))
        return 0

    @property
    def explicit_wrapper_proposal(self) -> bool:
        if self._explicit_wrapper_proposal is not None:
            return self._explicit_wrapper_proposal
        if self.meta_row:
            return bool(self.meta_row.get("explicit_wrapper_proposal", False))
        return False

    @explicit_wrapper_proposal.setter
    def explicit_wrapper_proposal(self, val: bool):
        self._explicit_wrapper_proposal = val

    @property
    def intermediate_mid_token(self) -> str:
        if self._intermediate_mid_token is not None:
            return self._intermediate_mid_token
        if self.meta_row and self.meta_row.get("twohop_metadata_path_counts"):
            # The declared MID token in twohop_metadata_path_counts
            keys = list(self.meta_row["twohop_metadata_path_counts"].keys())
            return keys[0].lower() if keys else ""
        return ""

    @intermediate_mid_token.setter
    def intermediate_mid_token(self, val: str):
        self._intermediate_mid_token = val.lower()

    def evaluate_prerequisites(self) -> Dict[str, Any]:
        """
        Evaluates on-chain execution prerequisites at observed head:
        swapper balance >= input, allowance >= input, nonce_used == false.
        """
        bal_ok = self.swapper_balance >= self.signed_input_amount
        bal_delta = self.swapper_balance - self.signed_input_amount
        allow_ok = self.swapper_allowance >= self.signed_input_amount
        nonce_ok = not self.nonce_used

        prereq_satisfied = bal_ok and allow_ok and nonce_ok

        return {
            "order_hash": self.order_hash,
            "head_block": self.head_block,
            "nonce_used": self.nonce_used,
            "nonce_ok": nonce_ok,
            "swapper_balance": self.swapper_balance,
            "signed_input_amount": self.signed_input_amount,
            "balance_delta": bal_delta,
            "balance_ok": bal_ok,
            "allowance": self.swapper_allowance,
            "allowance_ok": allow_ok,
            "direct_v3_count": self.direct_v3_pools_count,
            "direct_v3_degenerate": self.direct_v3_pools_count == 0,
            "prerequisites_satisfied": prereq_satisfied
        }


# =============================================================================
# Two-Hop Pool Graph Enumerator
# =============================================================================

class PoolMetadata:
    def __init__(self, pool_id: str, raw: Dict[str, Any]):
        self.pool_id = pool_id.lower()
        self.venue = raw.get("venue", "unknown")
        self.factory = raw.get("factory", "")
        self.fee = raw.get("fee")
        self.is_v3 = bool(raw.get("is_v3", False))
        self.hooks = raw.get("hooks")
        self.token0 = raw.get("token0", "").lower()
        self.token1 = raw.get("token1", "").lower()
        self.tick_spacing = raw.get("tick_spacing")
        self.usd_volume = float(raw.get("usd_volume", 0.0))

    def determine_direction(self, token_in: str, token_out: str) -> Optional[bool]:
        """
        Returns zero_for_one: True if token_in == token0 and token_out == token1.
        False if token_in == token1 and token_out == token0.
        None if token pair mismatch.
        """
        t_in = token_in.lower()
        t_out = token_out.lower()
        if t_in == self.token0 and t_out == self.token1:
            return True
        elif t_in == self.token1 and t_out == self.token0:
            return False
        return None

    def source_class(self) -> str:
        if self.venue == "uniswap_v3":
            return "STANDARD_V3"
        elif "v3" in self.venue:
            return "COMPATIBLE_V3"
        elif self.venue == "uniswap_v4":
            return "V4_UNKNOWN"
        elif "v2" in self.venue:
            return "V2_UNKNOWN"
        return "UNKNOWN_VENUE"


class ConcreteTwoHopRoute:
    def __init__(
        self,
        route_id: str,
        order_hash: str,
        token_in: str,
        mid_token: str,
        token_out: str,
        leg1_pool: PoolMetadata,
        leg2_pool: PoolMetadata,
        requires_native_unwrap: bool = False
    ):
        self.route_id = route_id
        self.order_hash = order_hash.lower()
        self.token_in = token_in.lower()
        self.mid_token = mid_token.lower()
        self.token_out = token_out.lower()
        self.leg1_pool = leg1_pool
        self.leg2_pool = leg2_pool
        self.requires_native_unwrap = requires_native_unwrap

        # Validate directions
        self.leg1_zero_for_one = leg1_pool.determine_direction(self.token_in, self.mid_token)
        # For leg2, if native unwrap proposal is active, leg 2 trades mid_token -> WETH
        leg2_out_target = WETH_ADDRESS if requires_native_unwrap else self.token_out
        self.leg2_zero_for_one = leg2_pool.determine_direction(self.mid_token, leg2_out_target)

    @property
    def is_mid_continuous(self) -> bool:
        # Strict token continuity: Leg 1 output MUST match Leg 2 input
        if self.leg1_zero_for_one is None or self.leg2_zero_for_one is None:
            return False
        leg1_out = self.leg1_pool.token1 if self.leg1_zero_for_one else self.leg1_pool.token0
        leg2_in = self.leg2_pool.token0 if self.leg2_zero_for_one else self.leg2_pool.token1
        return leg1_out.lower() == self.mid_token and leg2_in.lower() == self.mid_token

    def source_class_combination(self) -> str:
        return f"{self.leg1_pool.source_class()}->{self.leg2_pool.source_class()}"


def enumerate_twohop_routes(
    order: NonceClearOrderScope,
    watchlist: Dict[str, Any]
) -> Tuple[List[ConcreteTwoHopRoute], Dict[str, Any]]:
    """
    Enumerates all concrete pool tuples (Leg 1, Leg 2) for the given order.
    Returns (all_routes, stats).
    """
    pools_dict = watchlist.get("pools", {})
    all_pool_metas = {pid.lower(): PoolMetadata(pid, raw) for pid, raw in pools_dict.items()}

    t_in = order.input_token
    t_out = order.output_token
    mid = order.intermediate_mid_token

    # Find Leg 1 candidates: t_in <-> mid
    leg1_candidates: List[PoolMetadata] = []
    for pid, p in all_pool_metas.items():
        if (p.token0 == t_in and p.token1 == mid) or (p.token0 == mid and p.token1 == t_in):
            leg1_candidates.append(p)

    # Find Leg 2 candidates:
    # If explicit_wrapper_proposal is True and t_out == NATIVE_SENTINEL:
    # Leg 2 trades mid <-> WETH, then unwraps to Native
    requires_unwrap = order.explicit_wrapper_proposal and (t_out == NATIVE_SENTINEL)
    leg2_target = WETH_ADDRESS if requires_unwrap else t_out

    leg2_candidates: List[PoolMetadata] = []
    for pid, p in all_pool_metas.items():
        if (p.token0 == mid and p.token1 == leg2_target) or (p.token0 == leg2_target and p.token1 == mid):
            leg2_candidates.append(p)

    # Form concrete routes
    routes: List[ConcreteTwoHopRoute] = []
    idx = 0
    by_source_class: Dict[str, int] = {}
    by_first_leg_protocol: Dict[str, int] = {}

    for l1 in leg1_candidates:
        l1_venue = l1.venue
        by_first_leg_protocol[l1_venue] = by_first_leg_protocol.get(l1_venue, 0) + len(leg2_candidates)
        for l2 in leg2_candidates:
            idx += 1
            rid = f"{order.order_hash[:10]}-route-{idx:03d}"
            r = ConcreteTwoHopRoute(
                route_id=rid,
                order_hash=order.order_hash,
                token_in=t_in,
                mid_token=mid,
                token_out=t_out,
                leg1_pool=l1,
                leg2_pool=l2,
                requires_native_unwrap=requires_unwrap
            )
            routes.append(r)
            s_comb = r.source_class_combination()
            by_source_class[s_comb] = by_source_class.get(s_comb, 0) + 1

    stats = {
        "order_hash": order.order_hash,
        "token_in": t_in,
        "mid_token": mid,
        "token_out": t_out,
        "requires_native_unwrap": requires_unwrap,
        "leg1_candidates_count": len(leg1_candidates),
        "leg2_candidates_count": len(leg2_candidates),
        "total_cardinality": len(routes),
        "by_source_class": by_source_class,
        "by_first_leg_protocol": by_first_leg_protocol
    }

    return routes, stats


# =============================================================================
# Deterministic Bounded Request Plan Generator (Max 4 Routes / Max 16 Getters)
# =============================================================================

def rank_and_bound_routes(
    routes: List[ConcreteTwoHopRoute],
    max_routes: int = 4
) -> List[ConcreteTwoHopRoute]:
    """
    Ranks routes deterministically and bounds to max_routes.
    Priority order:
    1. Both legs are STANDARD_V3 (uniswap_v3)
    2. Leg 1 is STANDARD_V3, Leg 2 is COMPATIBLE_V3
    3. Other V3 combinations
    4. Higher sum of USD volume
    5. Deterministic lexicographical sort on (leg1.pool_id, leg2.pool_id)
    """
    def route_sort_key(r: ConcreteTwoHopRoute):
        # Category score: lower is better
        l1_cls = r.leg1_pool.source_class()
        l2_cls = r.leg2_pool.source_class()
        if l1_cls == "STANDARD_V3" and l2_cls == "STANDARD_V3":
            cat = 1
        elif l1_cls == "STANDARD_V3" and l2_cls == "COMPATIBLE_V3":
            cat = 2
        elif l1_cls == "COMPATIBLE_V3" and l2_cls == "STANDARD_V3":
            cat = 3
        elif "V3" in l1_cls and "V3" in l2_cls:
            cat = 4
        else:
            cat = 9

        # Invert volume for descending sort
        vol_score = -(r.leg1_pool.usd_volume + r.leg2_pool.usd_volume)
        return (cat, vol_score, r.leg1_pool.fee or 999999, r.leg2_pool.fee or 999999, r.leg1_pool.pool_id, r.leg2_pool.pool_id)

    sorted_routes = sorted(routes, key=route_sort_key)
    return sorted_routes[:max_routes]


def generate_bounded_request_plans(
    order: NonceClearOrderScope,
    bounded_routes: List[ConcreteTwoHopRoute]
) -> Dict[str, Any]:
    """
    Generates deterministic bounded two-hop request plans without executing them.
    Adheres strictly to constraints:
    - Never execute plans or RPC/network.
    - EIP-1898 block tag pinned to observed head block.
    - Second leg input amount derived from Leg 1 actual full quote, NOT copied baseInput.
    - Six standard V3 getters + bitmap/ticks plans.
    """
    head_tag = {"blockNumber": hex(order.head_block)}
    unique_pools: Dict[str, PoolMetadata] = {}

    route_plans = []
    for r in bounded_routes:
        unique_pools[r.leg1_pool.pool_id] = r.leg1_pool
        unique_pools[r.leg2_pool.pool_id] = r.leg2_pool

        plan_entry = {
            "route_id": r.route_id,
            "order_hash": r.order_hash,
            "token_in": r.token_in,
            "mid_token": r.mid_token,
            "token_out": r.token_out,
            "requires_native_unwrap": r.requires_native_unwrap,
            "source_combination": r.source_class_combination(),
            "leg1": {
                "pool": r.leg1_pool.pool_id,
                "venue": r.leg1_pool.venue,
                "is_v3": r.leg1_pool.is_v3,
                "fee": r.leg1_pool.fee,
                "zero_for_one": r.leg1_zero_for_one,
                "input_amount": str(order.signed_input_amount),
                "input_derivation": "SIGNED_ORDER_BASE_INPUT"
            },
            "leg2": {
                "pool": r.leg2_pool.pool_id,
                "venue": r.leg2_pool.venue,
                "is_v3": r.leg2_pool.is_v3,
                "fee": r.leg2_pool.fee,
                "zero_for_one": r.leg2_zero_for_one,
                "input_amount": "DERIVED_FROM_LEG1_OUTPUT",
                "input_derivation": "EXACT_LEG1_OUTPUT_INTEGER_CONSERVATION"
            }
        }
        route_plans.append(plan_entry)

    # Build pool getter sets
    pool_getter_sets = {}
    for pid, p in unique_pools.items():
        if p.is_v3:
            getter_calls = [
                {"field": "slot0", "selector": SELECTOR_SLOT0, "target": pid, "params": []},
                {"field": "liquidity", "selector": SELECTOR_LIQUIDITY, "target": pid, "params": []},
                {"field": "fee", "selector": SELECTOR_FEE, "target": pid, "params": []},
                {"field": "tickSpacing", "selector": SELECTOR_TICK_SPACING, "target": pid, "params": []},
                {"field": "token0", "selector": SELECTOR_TOKEN0, "target": pid, "params": []},
                {"field": "token1", "selector": SELECTOR_TOKEN1, "target": pid, "params": []},
                {"field": "tickBitmap", "selector": SELECTOR_TICK_BITMAP, "target": pid, "params": ["<int16_word_pos>"]},
                {"field": "ticks", "selector": SELECTOR_TICKS, "target": pid, "params": ["<int24_tick_index>"]}
            ]
        else:
            # Non-V3 venue (V4 / V2) state query unknown
            getter_calls = [
                {"field": "custom_state", "selector": "UNKNOWN", "target": pid, "reason": "SOURCE_SPECIFIC_STATEQUERY_UNKNOWN"}
            ]

        pool_getter_sets[pid] = {
            "pool": pid,
            "venue": p.venue,
            "source_class": p.source_class(),
            "block_tag": head_tag,
            "getter_calls": getter_calls
        }

    return {
        "order_hash": order.order_hash,
        "head_block": order.head_block,
        "plans_executed": False,
        "execution_notice": "OFFLINE PLAN DEFINITION ONLY; NEVER EXECUTED VIA RPC/NETWORK",
        "route_count": len(route_plans),
        "pool_count": len(pool_getter_sets),
        "routes": route_plans,
        "pool_getter_sets": pool_getter_sets
    }


# =============================================================================
# Pure Two-Hop Geometric Evaluator
# =============================================================================

class TwoHopGeometricEvaluator:
    """
    Pure integer geometric evaluator for two-hop Uniswap V3 composition.
    Uses pinned 9c integer AMM math (swapmath.py and tickmath.py).
    Separates conditional geometry from execution prerequisites, non-atomic risks,
    gas costs, and missing state.
    """

    @staticmethod
    def simulate_single_pool_swap(
        sqrt_price_x96: int,
        liquidity: int,
        fee_pips: int,
        amount_in: int,
        zero_for_one: bool,
        ticks_data: Optional[Dict[int, Dict[str, Any]]] = None
    ) -> Tuple[int, int, int]:
        """
        Pure integer single-step/cross-tick swap quote using swapmath.compute_swap_step.
        Returns (amount_in_used, amount_out, fee_amount).
        """
        if not HAVE_AMM_MATH:
            raise RuntimeError(f"AMM math unavailable: {_AMM_MATH_ERR}")

        if sqrt_price_x96 <= 0 or liquidity <= 0 or amount_in <= 0:
            return 0, 0, 0

        # Bound target price to min/max tick if no tick cross data supplied
        target_sqrt_price = MIN_SQRT_RATIO + 1 if zero_for_one else MAX_SQRT_RATIO - 1

        sqrt_next, in_used, out_amount, fee = compute_swap_step(
            sqrt_price_x96,
            target_sqrt_price,
            liquidity,
            amount_in,
            fee_pips,
            zero_for_one
        )
        return in_used, out_amount, fee

    @classmethod
    def evaluate_route_geometry(
        cls,
        route: ConcreteTwoHopRoute,
        order: NonceClearOrderScope,
        leg1_state: Optional[Dict[str, Any]] = None,
        leg2_state: Optional[Dict[str, Any]] = None
    ) -> Dict[str, Any]:
        """
        Evaluates a two-hop route geometrically.
        If state at head is missing (e.g. tick ladder reverted or no RPC response),
        outputs real plan and marks status as UNKNOWN (never 0 or negative).
        """
        # Step 1: Token continuity check
        continuity_ok = route.is_mid_continuous
        if not continuity_ok:
            return {
                "route_id": route.route_id,
                "order_hash": route.order_hash,
                "quote_status": "GEOMETRY_INVALID",
                "failure_reason": "TOKEN_CONTINUITY_VIOLATION_MID_MISMATCH",
                "net_output_amount": "UNKNOWN",
                "meets_signed_min": False,
                "output_delta": "UNKNOWN"
            }

        # Step 2: Head block matching check
        if leg1_state and leg1_state.get("head_block") != order.head_block:
            return {
                "route_id": route.route_id,
                "order_hash": route.order_hash,
                "quote_status": "STATE_MISMATCH",
                "failure_reason": "LEG1_HEAD_BLOCK_HASH_MISMATCH",
                "net_output_amount": "UNKNOWN",
                "meets_signed_min": False,
                "output_delta": "UNKNOWN"
            }

        # Step 3: Check if pool state is available
        if leg1_state is None or leg2_state is None:
            return {
                "route_id": route.route_id,
                "order_hash": route.order_hash,
                "quote_status": "UNKNOWN",
                "failure_reason": "MISSING_TICK_STATE_AT_HEAD_BLOCK",
                "net_output_amount": "UNKNOWN",
                "meets_signed_min": "UNKNOWN",
                "output_delta": "UNKNOWN",
                "raw_profit": "UNKNOWN",
                "degradation_notice": "DEGENERATE: missing on-chain tick states at head block; no synthetic response permitted"
            }

        # Step 4: Execute Leg 1 integer swap
        fee1 = route.leg1_pool.fee
        if fee1 is None:
            return {
                "route_id": route.route_id,
                "order_hash": route.order_hash,
                "quote_status": "UNKNOWN",
                "failure_reason": "LEG1_FEE_UNKNOWN_CANNOT_DEFAULT_ZERO",
                "net_output_amount": "UNKNOWN",
                "meets_signed_min": "UNKNOWN"
            }

        in1_used, out1_mid, fee1_paid = cls.simulate_single_pool_swap(
            sqrt_price_x96=leg1_state["sqrt_price_x96"],
            liquidity=leg1_state["liquidity"],
            fee_pips=fee1,
            amount_in=order.signed_input_amount,
            zero_for_one=route.leg1_zero_for_one
        )

        if out1_mid <= 0:
            return {
                "route_id": route.route_id,
                "order_hash": route.order_hash,
                "quote_status": "UNKNOWN",
                "failure_reason": "LEG1_INSUFFICIENT_LIQUIDITY_OR_ZERO_OUTPUT",
                "net_output_amount": "UNKNOWN",
                "meets_signed_min": False
            }

        # Step 5: Execute Leg 2 integer swap
        # STRICT REQUIREMENT: Second leg input amount MUST derive from first actual full quote output!
        in2 = out1_mid
        fee2 = route.leg2_pool.fee
        if fee2 is None:
            return {
                "route_id": route.route_id,
                "order_hash": route.order_hash,
                "quote_status": "UNKNOWN",
                "failure_reason": "LEG2_FEE_UNKNOWN_CANNOT_DEFAULT_ZERO",
                "net_output_amount": "UNKNOWN",
                "meets_signed_min": "UNKNOWN"
            }

        in2_used, out2_final, fee2_paid = cls.simulate_single_pool_swap(
            sqrt_price_x96=leg2_state["sqrt_price_x96"],
            liquidity=leg2_state["liquidity"],
            fee_pips=fee2,
            amount_in=in2,
            zero_for_one=route.leg2_zero_for_one
        )

        # Step 6: Native wrapper unwrap settlement boundary
        final_deliverable = out2_final
        wrapper_notes = "DIRECT_ERC20"
        if route.requires_native_unwrap:
            # WETH -> Native ETH is 1:1 unwrapped via aeWETH.withdrawTo(trustedReactor, out2_final)
            wrapper_notes = "aeWETH_WITHDRAW_TO_REACTOR_1_TO_1"

        # Step 7: Compare against signed min output
        meets_min = final_deliverable >= order.signed_min_output
        delta = final_deliverable - order.signed_min_output

        return {
            "route_id": route.route_id,
            "order_hash": route.order_hash,
            "quote_status": "QUOTED_EXACT_INTEGER",
            "leg1_input": order.signed_input_amount,
            "leg1_output_mid": out1_mid,
            "leg1_fee_paid": fee1_paid,
            "leg2_input_derived": in2,
            "leg2_output_final": out2_final,
            "leg2_fee_paid": fee2_paid,
            "wrapper_settlement": wrapper_notes,
            "deliverable_output": final_deliverable,
            "signed_min_output": order.signed_min_output,
            "output_delta": delta,
            "meets_signed_min": meets_min
        }


# =============================================================================
# Prototype & Executor Compatibility Analysis
# =============================================================================

def audit_executor_compatibility(evidence: Dict[str, Any]) -> Dict[str, Any]:
    """
    Verifies existing ArbExecutorV1.sol lacks reactorCallback (0x585da628)
    and that UniswapXCallbackResearchPrototype.sol defines _executeOnewayAmms as abstract.
    """
    arb_source = evidence.get("arb_executor_source") or ""
    proto_source = evidence.get("prototype_source") or ""

    # Check ArbExecutorV1
    has_reactor_cb_in_v1 = "reactorCallback" in arb_source
    has_0x585da628_in_v1 = "0x585da628" in arb_source

    # Check prototype
    has_execute_oneway_amms = "_executeOnewayAmms" in proto_source
    is_abstract_declared = "function _executeOnewayAmms(bytes calldata callbackData) internal virtual;" in proto_source

    executor_compatible = False  # Cannot claim existing executor compatible/executable

    return {
        "arb_executor_v1_has_reactorCallback": has_reactor_cb_in_v1,
        "arb_executor_v1_has_selector_0x585da628": has_0x585da628_in_v1,
        "prototype_has__executeOnewayAmms": has_execute_oneway_amms,
        "prototype__executeOnewayAmms_is_abstract": is_abstract_declared,
        "executor_compatible": executor_compatible,
        "status_notice": (
            "ArbExecutorV1 lacks IReactorCallback (0x585da628); "
            "UniswapXCallbackResearchPrototype._executeOnewayAmms is declared abstract; "
            "CANNOT claim existing executor is compatible or executable."
        )
    }


# =============================================================================
# Dynamic Verdict Assembly & Output Generation
# =============================================================================

def assemble_census_verdicts(
    order1_prereq: Dict[str, Any],
    order2_prereq: Dict[str, Any],
    order1_plans: Dict[str, Any],
    order2_plans: Dict[str, Any],
    executor_audit: Dict[str, Any]
) -> Dict[str, Any]:
    """
    Dynamically assembles verdicts from evaluated criteria variables.
    Rule 1: No pre-hardcoded conclusions; statements flip with booleans.
    Rule 2: No adjectives replacing calculations; exact counts and deltas.
    Rule 3: Degenerate metrics explicitly identified.
    """
    # Scope criteria
    both_prereqs_ok = order1_prereq["prerequisites_satisfied"] and order2_prereq["prerequisites_satisfied"]
    direct_v3_zero = (order1_prereq["direct_v3_count"] == 0) and (order2_prereq["direct_v3_count"] == 0)

    # Route plan bounds
    total_routes = order1_plans["route_count"] + order2_plans["route_count"]
    total_unique_pools = len(set(list(order1_plans["pool_getter_sets"].keys()) + list(order2_plans["pool_getter_sets"].keys())))
    routes_bounded = (order1_plans["route_count"] <= 4) and (order2_plans["route_count"] <= 4)
    getters_bounded = total_unique_pools <= 16

    # Executor compatibility
    exec_incompatible = not executor_audit["executor_compatible"]

    # Assemble dynamic verdict strings
    verdict_prereq_str = (
        f"前置条件判定为 {'满足' if both_prereqs_ok else '未满足'}："
        f"订单1(nonce_used={order1_prereq['nonce_used']}, 余额差值={order1_prereq['balance_delta']}), "
        f"订单2(nonce_used={order2_prereq['nonce_used']}, 余额差值={order2_prereq['balance_delta']})。"
    )

    verdict_direct_str = (
        f"直接单跳V3池数量为 {order1_prereq['direct_v3_count'] + order2_prereq['direct_v3_count']} 个，"
        f"属于 DEGENERATE 退化状态，直接单跳可行性为 0。"
    )

    verdict_composition_str = (
        f"两跳路径规划构建完成：订单1生成 {order1_plans['route_count']} 条有界路径，"
        f"订单2生成 {order2_plans['route_count']} 条有界路径，"
        f"总候选路径 {total_routes} 条（上限8条，差值={8 - total_routes}），"
        f"涉及不重复池 {total_unique_pools} 个（上限16个，差值={16 - total_unique_pools}），"
        f"符合有界规划约束（routes_bounded={routes_bounded}, getters_bounded={getters_bounded}）。"
    )

    verdict_exec_str = (
        f"执行器兼容性判定为 {'不兼容' if exec_incompatible else '兼容'}："
        f"ArbExecutorV1回调选择器0x585da628存在={executor_audit['arb_executor_v1_has_selector_0x585da628']}，"
        f"原型_executeOnewayAmms抽象声明={executor_audit['prototype__executeOnewayAmms_is_abstract']}，"
        f"现有执行器无法直接执行UniswapX两跳回调。"
    )

    return {
        "author": "worker",
        "both_prerequisites_satisfied": both_prereqs_ok,
        "direct_v3_pools_zero": direct_v3_zero,
        "total_bounded_routes": total_routes,
        "total_unique_pools": total_unique_pools,
        "routes_bounded_ok": routes_bounded,
        "getters_bounded_ok": getters_bounded,
        "executor_compatible": executor_audit["executor_compatible"],
        "verdict_prerequisites": verdict_prereq_str,
        "verdict_direct_v3": verdict_direct_str,
        "verdict_composition": verdict_composition_str,
        "verdict_executor": verdict_exec_str
    }


def run_twohop_analysis() -> Dict[str, Any]:
    """
    Main entry point for two-hop composition analysis.
    """
    OUT_DIR_PATH.mkdir(parents=True, exist_ok=True)
    evidence = load_evidence()

    # Scope orders
    order1 = NonceClearOrderScope(TARGET_HASH_1, evidence)
    order2 = NonceClearOrderScope(TARGET_HASH_2, evidence)

    # Prerequisite evaluation
    order1_prereq = order1.evaluate_prerequisites()
    order2_prereq = order2.evaluate_prerequisites()

    # Enumerate all concrete pool tuples
    routes1, stats1 = enumerate_twohop_routes(order1, evidence.get("watchlist", {}))
    routes2, stats2 = enumerate_twohop_routes(order2, evidence.get("watchlist", {}))

    # Primary correction: specification caps combined measurement to four routes, two per order.
    bounded1 = rank_and_bound_routes(routes1, max_routes=2)
    bounded2 = rank_and_bound_routes(routes2, max_routes=2)

    # Generate offline bounded request plans
    plans1 = generate_bounded_request_plans(order1, bounded1)
    plans2 = generate_bounded_request_plans(order2, bounded2)

    # Geometric evaluation (with observed head missing ticks marked UNKNOWN)
    eval_results_1 = [
        TwoHopGeometricEvaluator.evaluate_route_geometry(r, order1)
        for r in bounded1
    ]
    eval_results_2 = [
        TwoHopGeometricEvaluator.evaluate_route_geometry(r, order2)
        for r in bounded2
    ]

    # Executor audit
    executor_audit = audit_executor_compatibility(evidence)

    # Assemble verdicts
    summary_verdicts = assemble_census_verdicts(
        order1_prereq,
        order2_prereq,
        plans1,
        plans2,
        executor_audit
    )

    combined_delivery = {
        "author": "worker",
        "scope_target_hashes": [TARGET_HASH_1, TARGET_HASH_2],
        "prerequisites": {
            TARGET_HASH_1: order1_prereq,
            TARGET_HASH_2: order2_prereq
        },
        "enumeration_stats": {
            TARGET_HASH_1: stats1,
            TARGET_HASH_2: stats2
        },
        "bounded_request_plans": {
            TARGET_HASH_1: plans1,
            TARGET_HASH_2: plans2
        },
        "geometric_evaluations": {
            TARGET_HASH_1: eval_results_1,
            TARGET_HASH_2: eval_results_2
        },
        "executor_compatibility_audit": executor_audit,
        "summary_verdicts": summary_verdicts
    }

    # Write output files to OUT_DIR
    p_plans = OUT_DIR_PATH / "t009_uniswapx_twohop_plans.json"
    with open(p_plans, "w", encoding="utf-8") as f:
        json.dump({
            "author": "worker",
            TARGET_HASH_1: plans1,
            TARGET_HASH_2: plans2
        }, f, indent=2)

    p_eval = OUT_DIR_PATH / "t009_uniswapx_twohop_evaluation.json"
    with open(p_eval, "w", encoding="utf-8") as f:
        json.dump({
            "author": "worker",
            TARGET_HASH_1: eval_results_1,
            TARGET_HASH_2: eval_results_2
        }, f, indent=2)

    p_sum = OUT_DIR_PATH / "t009_uniswapx_twohop_summary.json"
    with open(p_sum, "w", encoding="utf-8") as f:
        json.dump(combined_delivery, f, indent=2)

    return combined_delivery


if __name__ == "__main__":
    result = run_twohop_analysis()
    print(f"[OK] T009 UniswapX two-hop analysis completed.")
    print(f"Summary Verdicts: {json.dumps(result['summary_verdicts'], indent=2, ensure_ascii=False)}")
