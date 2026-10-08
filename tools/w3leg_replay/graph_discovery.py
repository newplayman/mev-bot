#!/usr/bin/env python3
"""
tools/w3leg_replay/graph_discovery.py

Implements candidate 3-leg cycle discovery over the full engineering whitelist graph
given causal touched pools from incoming block/tx events.
Adheres strictly to:
1. Candidate discovery on the FULL whitelist graph, NOT just the 3 opponent pools.
2. Direction-preserving rotation normalization and reverse isolation.
3. Budget truncation (budget_exhausted = true) counted as incomplete coverage.
4. Exact Mac monotonic clock latency measurement (P50/P99 in microseconds).
"""
from __future__ import annotations

import time
from collections import defaultdict
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Set, Tuple


@dataclass
class DiscoveryBenchmarkResult:
    total_evaluated: int
    discovered_count: int
    discovery_rate_pct: float
    budget_exhausted_count: int
    budget_exhausted_pct: float
    budget_limit: int
    p50_us: float
    p99_us: float
    durations_us: List[float]


def normalize_route_rotation(
    ordered_pools: List[str], ordered_tokens: Optional[List[str]] = None
) -> Tuple[List[str], Optional[List[str]], str]:
    """
    Normalizes a 3-pool cycle by rotating in the same direction so the
    lexicographically smallest pool is first.
    Does NOT reverse the direction.
    """
    assert len(ordered_pools) == 3, "Must have exactly 3 pools"

    pools_lower = [p.lower() for p in ordered_pools]
    min_idx = 0
    min_pool = pools_lower[0]
    for i in range(1, 3):
        if pools_lower[i] < min_pool:
            min_pool = pools_lower[i]
            min_idx = i

    norm_pools = [ordered_pools[(min_idx + i) % 3] for i in range(3)]
    norm_tokens = None
    if ordered_tokens and len(ordered_tokens) == 3:
        norm_tokens = [ordered_tokens[(min_idx + i) % 3] for i in range(3)]

    canonical_key = f"{norm_pools[0].lower()}->{norm_pools[1].lower()}->{norm_pools[2].lower()}"
    return norm_pools, norm_tokens, canonical_key


class WhitelistGraphDiscovery:
    """
    In-memory graph of all known whitelist pools and tokens.
    """

    def __init__(self, pool_meta: Dict[str, Dict[str, Any]], whitelist_pools: Set[str]):
        self.pool_meta = {k.lower(): v for k, v in pool_meta.items()}
        self.whitelist_pools = {p.lower() for p in whitelist_pools}
        self.token_to_pools: Dict[str, List[Tuple[str, str]]] = defaultdict(list)
        self._build_graph()

    def _build_graph(self) -> None:
        for p in self.whitelist_pools:
            if p in self.pool_meta:
                m = self.pool_meta[p]
                t0 = str(m.get("token0", "")).lower()
                t1 = str(m.get("token1", "")).lower()
                if t0 and t1 and t0 != t1:
                    self.token_to_pools[t0].append((p, t1))
                    self.token_to_pools[t1].append((p, t0))

    def discover_candidates(
        self, touched_pools: List[str], budget: int = 64
    ) -> Tuple[Set[str], bool, float]:
        """
        Discovers 3-leg cycles containing at least one pool in touched_pools.
        Returns: (candidate_canonical_keys, budget_exhausted, duration_us).
        """
        t_start = time.perf_counter_ns()
        candidates: Set[str] = set()
        budget_exhausted = False

        for p0 in touched_pools:
            p0_lower = p0.lower()
            if p0_lower not in self.whitelist_pools or p0_lower not in self.pool_meta:
                continue

            m0 = self.pool_meta[p0_lower]
            t0_raw = str(m0.get("token0", "")).lower()
            t1_raw = str(m0.get("token1", "")).lower()
            if not t0_raw or not t1_raw or t0_raw == t1_raw:
                continue

            # Direction 1: t0 -> t1, Direction 2: t1 -> t0
            directions = [(t0_raw, t1_raw), (t1_raw, t0_raw)]
            for t_start_tok, t_next_tok in directions:
                # Hop 2: from t_next_tok to t2
                for p1, t2 in self.token_to_pools[t_next_tok]:
                    if p1 == p0_lower or t2 == t_start_tok:
                        continue
                    # Hop 3: from t2 back to t_start_tok
                    for p2, t_end in self.token_to_pools[t2]:
                        if t_end == t_start_tok and p2 != p0_lower and p2 != p1:
                            _, _, c_key = normalize_route_rotation([p0_lower, p1, p2])
                            candidates.add(c_key)
                            if len(candidates) >= budget:
                                budget_exhausted = True
                                duration_us = (time.perf_counter_ns() - t_start) / 1000.0
                                return candidates, budget_exhausted, duration_us

        duration_us = (time.perf_counter_ns() - t_start) / 1000.0
        return candidates, budget_exhausted, duration_us
