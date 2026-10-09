"""
bot/slow_arb/attribution.py -- Opportunity Lifecycle Tracking and Attribution.

Classifies why an arbitrage opportunity closed:
- TAKEN_BY_OTHER: An on-chain swap event occurred in the pool, consumed the spread (requires receipt/log evidence).
- UNKNOWN: Inconclusive state, missing block logs, or unresolvable RPC failure.
           Strictly assigned when no logs/receipts are present, even if quote turned negative.
- EXPIRED_NATURALLY: Only when exhaustive block receipts/logs confirm zero pool swap activity.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional, Tuple


class AttributionVerdict(str, Enum):
    ACTIVE = "ACTIVE"
    TAKEN_BY_OTHER = "TAKEN_BY_OTHER"
    EXPIRED_NATURALLY = "EXPIRED_NATURALLY"
    UNKNOWN = "UNKNOWN"


@dataclass
class OpportunityTracker:
    opportunity_id: str
    token_symbol: str
    quote_symbol: str
    pool_a: str
    pool_b: str
    first_seen_block: int
    last_positive_block: int
    consecutive_positive_blocks: int = 1
    duplicate_block_samples: int = 0
    coverage_gaps: List[Tuple[int, int]] = field(default_factory=list)
    peak_gross_profit_usd: float = 0.0
    peak_net_profit_usd: float = 0.0
    recommended_size_usd: float = 0.0
    verdict: AttributionVerdict = AttributionVerdict.ACTIVE
    verdict_block: Optional[int] = None
    attribution_reason: str = ""
    evidence_events: List[Dict[str, Any]] = field(default_factory=list)

    def record_positive_block(
        self,
        block_number: int,
        gross_profit_usd: float,
        net_profit_usd: float,
        size_usd: float,
    ) -> None:
        if block_number == self.last_positive_block:
            # Duplicate block sampled in successive poll loops -- do NOT increment consecutive count
            self.duplicate_block_samples += 1
        elif block_number == self.last_positive_block + 1:
            # Exactly consecutive block
            self.consecutive_positive_blocks += 1
        elif block_number > self.last_positive_block + 1:
            # Gap in detection: missing blocks between last_positive and current
            gap_range = (self.last_positive_block + 1, block_number - 1)
            self.coverage_gaps.append(gap_range)
            # Reset consecutive count back to 1
            self.consecutive_positive_blocks = 1

        self.last_positive_block = block_number
        if gross_profit_usd > self.peak_gross_profit_usd:
            self.peak_gross_profit_usd = gross_profit_usd
        if net_profit_usd > self.peak_net_profit_usd:
            self.peak_net_profit_usd = net_profit_usd
        self.recommended_size_usd = size_usd

    def close_with_attribution(
        self,
        current_block: int,
        pool_events_in_gap: List[Dict[str, Any]],
        has_negative_quote: bool = False,
        exhaustive_receipts_checked: bool = False,
    ) -> AttributionVerdict:
        """
        Determines the cause of opportunity disappearance.
        STRICT RULE: In the absence of receipt/log/pool event evidence,
        verdict MUST be UNKNOWN. Do not assume EXPIRED_NATURALLY simply because
        quote turned negative.
        """
        self.verdict_block = current_block

        # Check for verified swap events in either pool
        competitor_swaps = [
            ev for ev in pool_events_in_gap
            if ev.get("is_swap", False) and ev.get("pool") in (self.pool_a, self.pool_b)
        ]

        if competitor_swaps:
            self.verdict = AttributionVerdict.TAKEN_BY_OTHER
            self.evidence_events = competitor_swaps
            tx_hashes = [ev.get("tx_hash", "0xunknown") for ev in competitor_swaps]
            self.attribution_reason = (
                f"Competitor swap detected at block {current_block} "
                f"in pools [{self.pool_a[:10]}/{self.pool_b[:10]}]. Tx: {tx_hashes}"
            )
        elif exhaustive_receipts_checked and has_negative_quote:
            # Only when exhaustive logs confirm NO swap took place in the block interval
            self.verdict = AttributionVerdict.EXPIRED_NATURALLY
            self.attribution_reason = (
                f"Exhaustive receipts verified: zero pool swaps in gap, "
                f"quote dissipated naturally at block {current_block}."
            )
        else:
            # Default when no receipt / log / pool event evidence is provided
            self.verdict = AttributionVerdict.UNKNOWN
            self.attribution_reason = (
                f"UNKNOWN: No on-chain swap receipt or event logs observed at block {current_block}; "
                f"cannot distinguish competitor swap from natural dissipation without eth_getLogs."
            )

        return self.verdict

    def to_dict(self) -> Dict[str, Any]:
        return {
            "opportunity_id": self.opportunity_id,
            "token_symbol": self.token_symbol,
            "quote_symbol": self.quote_symbol,
            "pool_a": self.pool_a,
            "pool_b": self.pool_b,
            "first_seen_block": self.first_seen_block,
            "last_positive_block": self.last_positive_block,
            "consecutive_positive_blocks": self.consecutive_positive_blocks,
            "duplicate_block_samples": self.duplicate_block_samples,
            "coverage_gaps": self.coverage_gaps,
            "peak_gross_profit_usd": self.peak_gross_profit_usd,
            "peak_net_profit_usd": self.peak_net_profit_usd,
            "recommended_size_usd": self.recommended_size_usd,
            "verdict": self.verdict.value,
            "verdict_block": self.verdict_block,
            "attribution_reason": self.attribution_reason,
            "evidence_count": len(self.evidence_events),
        }
