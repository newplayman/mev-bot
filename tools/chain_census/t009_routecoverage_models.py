"""
T009 Route Coverage Models & Data Definitions
Author: Census T009 Route Coverage Attempt 2
"""

from dataclasses import dataclass, field
from enum import Enum
from typing import Dict, List, Optional, Any, Set


# Arbitrum Canonical Token & Factory Constants
ARBITRUM_WETH = "0x82af49447d8a07e3bd95bd0d56f35241523fbab1"
NATIVE_ETH = "0x0000000000000000000000000000000000000000"
STANDARD_UNISWAP_V3_FACTORY = "0x1f7d7550b1b028f7571e69a784071f0205fd2efa"

# Base & Intermediate Routing Tokens on Arbitrum
INTERMEDIATE_TOKENS = {
    "WETH": ARBITRUM_WETH,
    "USDC": "0xaf88d065e77c8cc2239327c5edb3a432268e5831",
    "USDC.e": "0xff970a61a04b1ca14834a43f5de4533ebddb5cc8",
    "USDT": "0xfd086bc7cd5c481dcc9c85ebe478a1c0b69fcbb9",
    "ARB": "0x912ce59144771c418457247772972525b0c654ab",
    "USDG": "0x59519766d364753b6ec274c5d53c89c8a8db5f3b",
}


class TypedMissingReason(str, Enum):
    """
    Typed Missing Reasons for UniswapX orders route and metadata coverage.
    Strictly classified per SPEC-T010-t009routecoverage.
    """
    NO_MATCHING_POOL_TOPOLOGY = "NO_MATCHING_POOL_TOPOLOGY"
    V4_POOL_ID_BYTES32_INVALID_TARGET = "V4_POOL_ID_BYTES32_INVALID_TARGET"
    NON_STANDARD_FACTORY_INCOMPATIBLE_ABI = "NON_STANDARD_FACTORY_INCOMPATIBLE_ABI"
    MISSING_TICK_SPACING_GETTER = "MISSING_TICK_SPACING_GETTER"
    NATIVE_WRAPPER_UNVERIFIED_PROXY = "NATIVE_WRAPPER_UNVERIFIED_PROXY"
    TAX_CACHE_UNPROBED_OR_DEFECTIVE = "TAX_CACHE_UNPROBED_OR_DEFECTIVE"
    CROSS_TICK_LIQUIDITY_NET_MISSING = "CROSS_TICK_LIQUIDITY_NET_MISSING"
    INSUFFICIENT_RUNTIME_PROOF = "INSUFFICIENT_RUNTIME_PROOF"


@dataclass
class PoolCandidate:
    pool_id_or_address: str
    token0: str
    token1: str
    fee: int
    tick_spacing: Optional[int]
    factory: Optional[str]
    venue: str
    is_v3: bool
    is_v4: bool
    is_standard_v3: bool
    is_20byte_address: bool
    metadata_source: str

    def connects(self, t_a: str, t_b: str) -> bool:
        t_a_l, t_b_l = t_a.lower(), t_b.lower()
        t0_l, t1_l = self.token0.lower(), self.token1.lower()
        return (t0_l == t_a_l and t1_l == t_b_l) or (t0_l == t_b_l and t1_l == t_a_l)


@dataclass
class SingleHopRoute:
    pool: str
    token_in: str
    token_out: str
    fee: int
    tick_spacing: Optional[int]
    factory: Optional[str]
    is_standard_v3: bool
    tick_spacing_verified: bool
    requires_getter_tick_spacing: bool


@dataclass
class TwoHopRoute:
    pool1: str
    pool2: str
    token_in: str
    mid_token: str
    token_out: str
    fee1: int
    fee2: int
    tick_spacing1: Optional[int]
    tick_spacing2: Optional[int]
    factory1: Optional[str]
    factory2: Optional[str]
    is_standard_v3: bool
    tick_spacing_verified: bool
    requires_getter_tick_spacing: bool


@dataclass
class CollectorGetterItem:
    pool: str
    method: str
    abi_signature: str
    calldata: str
    data_abi_source: str
    purpose: str
    require_canonical_hash: bool
    request_id_binding: bool


@dataclass
class OrderRouteAnalysis:
    order_hash: str
    source_dataset: str
    raw_token_in: str
    raw_token_out: str
    normalized_token_in: str
    normalized_token_out: str
    amount_in: Optional[str]
    amount_out: Optional[str]
    is_native_input: bool
    is_native_output: bool
    native_wrapper_verified: bool
    single_hop_candidates: List[SingleHopRoute] = field(default_factory=list)
    two_hop_candidates: List[TwoHopRoute] = field(default_factory=list)
    has_valid_route: bool = False
    typed_missing_reasons: List[str] = field(default_factory=list)
    collector_plan: List[CollectorGetterItem] = field(default_factory=list)
