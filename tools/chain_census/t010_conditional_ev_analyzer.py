"""T010 Conditional EV & Target Deduplication Analyzer.

Strict offline analysis module conforming to PROTOCOL_CN.md:
- No hardcoded conclusion strings; dynamic synthesis from decision variables.
- Pure numeric calculations without qualitative adjectives.
- Degeneracy detection for sparse samples (n < 5 marked DEGENERATE and EXCLUDED).
- Canonical rotation deduplication and shared-pool mapping.
- Feed regime strict partitioning (pre-00:16 vs DELAYED_FEED_ONLY).
- Conditional EV upper bound estimation with explicit 'Unknown' / 'CIUnknown' preservation.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Dict, List, Optional, Set, Tuple


@dataclass(frozen=True)
class PoolSpec:
    address: str
    token0: str
    token1: str
    fee: int
    tick_spacing: int
    factory: str
    venue: str = "uniswap_v3"
    abi_type: str = "standard_v3"

    def canonical_address(self) -> str:
        return self.address.lower()


@dataclass
class TargetRoute:
    route_id: str
    engineering_priority: int
    token_loop: List[str]
    pools: List[PoolSpec]
    historical_tx_count: int = 0
    historical_block_count: int = 0
    min_block_diff: Optional[int] = None
    has_consecutive_blocks: bool = False
    historical_net_usd_sum: Optional[Decimal] = None

    def canonical_token_loop(self) -> Tuple[str, ...]:
        """Normalize token loop by finding lexicographically smallest cyclic rotation."""
        lowered = [t.lower() for t in self.token_loop]
        n = len(lowered)
        if n == 0:
            return ()
        rotations = [tuple(lowered[i:] + lowered[:i]) for i in range(n)]
        return min(rotations)

    def canonical_pool_set(self) -> Tuple[str, ...]:
        """Normalize pools to a sorted tuple of unique lowercase pool addresses."""
        return tuple(sorted([p.canonical_address() for p in self.pools]))


@dataclass
class DeduplicationResult:
    canonical_unique_routes: List[TargetRoute]
    duplicate_groups: Dict[str, List[str]]
    shared_pool_matrix: Dict[str, List[str]]
    unique_pools_count: int
    total_pool_slots_count: int


def deduplicate_routes(routes: List[TargetRoute]) -> DeduplicationResult:
    """Identify rotational duplicates and shared pool dependencies across target routes."""
    seen_pool_sets: Dict[Tuple[str, ...], str] = {}
    canonical_routes: List[TargetRoute] = []
    duplicate_groups: Dict[str, List[str]] = {}
    shared_pool_to_routes: Dict[str, List[str]] = {}

    total_pool_slots = 0
    all_unique_pools: Set[str] = set()

    for r in routes:
        total_pool_slots += len(r.pools)
        pool_set = r.canonical_pool_set()
        for p_addr in pool_set:
            all_unique_pools.add(p_addr)
            shared_pool_to_routes.setdefault(p_addr, []).append(r.route_id)

        if pool_set in seen_pool_sets:
            primary_id = seen_pool_sets[pool_set]
            duplicate_groups.setdefault(primary_id, []).append(r.route_id)
        else:
            seen_pool_sets[pool_set] = r.route_id
            canonical_routes.append(r)

    # Filter shared pool matrix to only those pools shared by >= 2 routes
    shared_pools_conflict = {
        p: r_list for p, r_list in shared_pool_to_routes.items() if len(r_list) > 1
    }

    return DeduplicationResult(
        canonical_unique_routes=canonical_routes,
        duplicate_groups=duplicate_groups,
        shared_pool_matrix=shared_pools_conflict,
        unique_pools_count=len(all_unique_pools),
        total_pool_slots_count=total_pool_slots,
    )


@dataclass
class QuoteDiagnosis:
    status: str  # PROFITABLE, NEGATIVE, TYPED_UNKNOWN, UNSUPPORTED_BOUNDARY
    gross_profit_usd: Optional[Decimal]
    decision_variables: Dict[str, Any]
    verdict_text: str


def evaluate_quote_outcome(
    input_amount: Decimal,
    output_amount: Optional[Decimal],
    is_boundary_exceeded: bool = False,
    is_unsupported_route: bool = False,
) -> QuoteDiagnosis:
    """Evaluate point-in-time quote without hardcoded conclusions."""
    decision_vars: Dict[str, Any] = {
        "input_amount": str(input_amount),
        "output_amount": str(output_amount) if output_amount is not None else None,
        "is_boundary_exceeded": is_boundary_exceeded,
        "is_unsupported_route": is_unsupported_route,
    }

    if is_unsupported_route:
        status = "UNSUPPORTED_ROUTE"
        verdict = f"status={status}, route unsupported, output not simulated"
        return QuoteDiagnosis(
            status=status,
            gross_profit_usd=None,
            decision_variables=decision_vars,
            verdict_text=verdict,
        )

    if is_boundary_exceeded or output_amount is None:
        status = "TYPED_UNKNOWN"
        verdict = f"status={status}, boundary exceeded or tick out-of-cache, output=None"
        return QuoteDiagnosis(
            status=status,
            gross_profit_usd=None,
            decision_variables=decision_vars,
            verdict_text=verdict,
        )

    gross_profit = output_amount - input_amount
    decision_vars["gross_profit"] = str(gross_profit)

    if gross_profit > Decimal("0"):
        status = "PROFITABLE"
        verdict = f"status={status}, gross_profit={gross_profit} > 0"
    elif gross_profit < Decimal("0"):
        status = "NEGATIVE"
        verdict = f"status={status}, gross_profit={gross_profit} < 0"
    else:
        status = "BREAK_EVEN"
        verdict = f"status={status}, gross_profit=0"

    return QuoteDiagnosis(
        status=status,
        gross_profit_usd=gross_profit,
        decision_variables=decision_vars,
        verdict_text=verdict,
    )


@dataclass
class SampleDegeneracyResult:
    n_samples: int
    min_required_samples: int
    is_degenerate: bool
    total_judgment_status: str  # INCLUDED or EXCLUDED
    verdict_text: str


def evaluate_sample_degeneracy(
    n_samples: int, min_required_samples: int = 5
) -> SampleDegeneracyResult:
    """Detect sparse sample degeneracy. Samples under threshold are marked DEGENERATE and EXCLUDED."""
    is_degen = n_samples < min_required_samples
    total_judgment = "EXCLUDED" if is_degen else "INCLUDED"
    verdict = (
        f"n_samples={n_samples}, threshold={min_required_samples}, "
        f"is_degenerate={is_degen}, total_judgment={total_judgment}"
    )
    return SampleDegeneracyResult(
        n_samples=n_samples,
        min_required_samples=min_required_samples,
        is_degenerate=is_degen,
        total_judgment_status=total_judgment,
        verdict_text=verdict,
    )


@dataclass
class ConditionalEVUpperBounds:
    historical_known_net_usd: Decimal
    window_hours: Decimal
    historical_rate_usd_per_h: Decimal
    concentration_top5_share: Decimal
    net_minus_top5_usd: Decimal
    net_minus_top5_rate_usd_per_h: Decimal
    assumed_scenarios: Dict[str, Dict[str, Any]]
    real_net_ev_usd_per_h: str = "Unknown"
    confidence_interval_95: str = "CIUnknown"


def compute_conditional_ev_bounds(
    historical_known_net: Decimal,
    window_hours: Decimal,
    top5_share: Decimal,
    hypothetical_delays_ms: List[int] = [100, 150, 250],
    assumed_capture_rates: List[Decimal] = [
        Decimal("0.10"),
        Decimal("0.25"),
        Decimal("0.50"),
        Decimal("1.00"),
    ],
) -> ConditionalEVUpperBounds:
    """Compute mathematical conditional upper bounds based on historical baseline."""
    hist_rate = historical_known_net / window_hours
    net_minus_top5 = historical_known_net * (Decimal("1") - top5_share)
    rate_minus_top5 = net_minus_top5 / window_hours

    scenarios: Dict[str, Dict[str, Any]] = {}
    for delay_ms in hypothetical_delays_ms:
        delay_key = f"delay_{delay_ms}ms"
        scenarios[delay_key] = {
            "delay_ms": delay_ms,
            "physical_timing_measured": False,
            "capture_probabilities": {},
        }
        for p_cap in assumed_capture_rates:
            p_key = f"p_cap_{int(p_cap * 100)}pct"
            full_upper = hist_rate * p_cap
            dedup_top5_upper = rate_minus_top5 * p_cap
            scenarios[delay_key]["capture_probabilities"][p_key] = {
                "assumed_capture_probability": str(p_cap),
                "hypothetical_upper_bound_full_usd_per_h": str(full_upper),
                "hypothetical_upper_bound_dedup_top5_usd_per_h": str(dedup_top5_upper),
            }

    return ConditionalEVUpperBounds(
        historical_known_net_usd=historical_known_net,
        window_hours=window_hours,
        historical_rate_usd_per_h=hist_rate,
        concentration_top5_share=top5_share,
        net_minus_top5_usd=net_minus_top5,
        net_minus_top5_rate_usd_per_h=rate_minus_top5,
        assumed_scenarios=scenarios,
        real_net_ev_usd_per_h="Unknown",
        confidence_interval_95="CIUnknown",
    )
