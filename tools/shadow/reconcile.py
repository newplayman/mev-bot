#!/usr/bin/env python3
"""
tools/shadow/reconcile.py -- R16-SHADOW0 requirement 4: post-hoc
reconciliation of shadow orders against what actually closed each mispricing
on-chain.

Source-agnostic: `log_stream` is any chronologically-sorted list of decoded
logs (block_number, log_index, tx_hash, pool address/pool_id, price) for the
two pools a shadow order names -- it can come from tools/shadow/replay.py
replaying data/raw_capture/*, or from a live eth_getLogs fetch covering the
reconciliation window; this module does not care which.

Every conclusion string this module or its CLI prints is assembled from the
judged counts/ratios at the point of printing -- never a literal pre-written
sentence -- per the task's anti-fabrication rule: a negative/near-zero
capture rate is an acceptable, unmassaged output, not something to soften
with adjectives.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from tools.shadow.amm_state import classify_log_venue, V4_SWAP_TOPIC  # noqa: F401 (topic re-export for callers)
from tools.shadow.shadow_order import ShadowOrder


class Verdict(Enum):
    WIN = "WIN"
    LOSE = "LOSE"
    TIE = "TIE"
    UNRESOLVED = "UNRESOLVED"  # closing event not found in the given window, or timing undecidable


@dataclass
class ClosingEvent:
    block_number: int
    log_index: Optional[int]
    tx_hash: Optional[str]
    gap_bps_after: float


@dataclass
class ReconciledOrder:
    order: Dict[str, Any]
    closing_event: Optional[ClosingEvent]
    verdict: Verdict
    reason: str
    our_estimated_submit_block: Optional[int] = None


def find_closing_event(
    order: Dict[str, Any],
    price_events: Sequence[Tuple[int, Optional[int], Optional[str], str, float]],
) -> Optional[ClosingEvent]:
    """
    price_events: chronologically sorted (block_number, log_index, tx_hash,
    pool_key, price) tuples covering ONLY the order's two pools
    (order["pool_cheap"], order["pool_expensive"]), starting at
    order["target_block"] inclusive.

    Walks forward maintaining "last known price per pool" (seeded at the
    order's own recorded gap) and returns the first event, at or after
    target_block, after which gap_bps <= order["hurdle_bps"] -- i.e. the
    event that (from this data alone) most plausibly resolved the
    mispricing. Returns None if no such event exists in price_events (the
    caller's window did not extend far enough, or the mispricing genuinely
    was never observed closing on this data -- reported as UNRESOLVED, not
    guessed at).
    """
    pool_cheap = order["pool_cheap"]
    pool_expensive = order["pool_expensive"]
    hurdle_bps = order["hurdle_bps"]

    last_price: Dict[str, float] = {
        pool_cheap: order["price_cheap"] if "price_cheap" in order else None,
        pool_expensive: order["price_expensive"] if "price_expensive" in order else None,
    }

    for block_number, log_index, tx_hash, pool_key, price in price_events:
        if pool_key not in (pool_cheap, pool_expensive):
            continue
        last_price[pool_key] = price
        p_cheap, p_exp = last_price.get(pool_cheap), last_price.get(pool_expensive)
        if p_cheap is None or p_exp is None or p_cheap <= 0 or p_exp <= 0:
            continue
        lo, hi = (p_cheap, p_exp) if p_cheap <= p_exp else (p_exp, p_cheap)
        gap_bps_now = (hi - lo) / lo * 10000.0
        if gap_bps_now <= hurdle_bps:
            return ClosingEvent(
                block_number=block_number, log_index=log_index, tx_hash=tx_hash, gap_bps_after=gap_bps_now
            )
    return None


def judge_order(
    order: Dict[str, Any],
    closing_event: Optional[ClosingEvent],
    block_time_estimator: Optional[Callable[[float], Optional[int]]] = None,
) -> ReconciledOrder:
    """
    block_time_estimator: unix_ts -> estimated block_number (e.g.
    tools.block_time_index.BlockTimeIndex.ts_to_block), used to place
    order["planned_submit_at_utc"] on the same block axis as closing_event.
    When it is None, or returns None for this timestamp (out of the index's
    anchor range), the order is UNRESOLVED for timing -- never guessed.
    """
    if closing_event is None:
        return ReconciledOrder(order=order, closing_event=None, verdict=Verdict.UNRESOLVED,
                                reason="no closing event found within the supplied price_events window")

    if block_time_estimator is None:
        our_block = None
    else:
        our_block = block_time_estimator(order["planned_submit_at_utc"])

    if our_block is None:
        return ReconciledOrder(
            order=order, closing_event=closing_event, verdict=Verdict.UNRESOLVED,
            reason="no block_time_estimator available (or planned_submit_at_utc outside its anchor "
                   "range) to place our planned submission on the same block axis as the closing event",
        )

    if our_block < closing_event.block_number:
        verdict, reason = Verdict.WIN, (
            f"our_estimated_submit_block={our_block} < closing_block={closing_event.block_number}"
        )
    elif our_block > closing_event.block_number:
        verdict, reason = Verdict.LOSE, (
            f"our_estimated_submit_block={our_block} > closing_block={closing_event.block_number}"
        )
    else:
        verdict, reason = Verdict.TIE, (
            f"our_estimated_submit_block == closing_block == {our_block}: same-block ordering "
            f"cannot be determined from block-level data alone"
        )

    return ReconciledOrder(
        order=order, closing_event=closing_event, verdict=verdict, reason=reason,
        our_estimated_submit_block=our_block,
    )


@dataclass
class ReconciliationSummary:
    total_orders: int
    win_count: int
    lose_count: int
    tie_count: int
    unresolved_count: int
    judged_count: int  # win+lose+tie, i.e. total_orders - unresolved_count
    capture_rate: Optional[float]  # win_count / judged_count, None if judged_count == 0 (DEGENERATE)
    capturable_net_profit_usd: float  # sum of est_net_profit_usd over WIN orders
    actual_run_hours: float
    capturable_net_profit_usd_per_day: Optional[float]  # None if actual_run_hours <= 0 (DEGENERATE)
    degenerate: bool
    degenerate_reasons: List[str]


MIN_JUDGED_N_FOR_NONDEGENERATE = 5


def summarize(reconciled: List[ReconciledOrder], actual_run_hours: float) -> ReconciliationSummary:
    win = [r for r in reconciled if r.verdict == Verdict.WIN]
    lose = [r for r in reconciled if r.verdict == Verdict.LOSE]
    tie = [r for r in reconciled if r.verdict == Verdict.TIE]
    unresolved = [r for r in reconciled if r.verdict == Verdict.UNRESOLVED]

    judged_count = len(win) + len(lose) + len(tie)
    degenerate_reasons: List[str] = []

    capture_rate: Optional[float]
    if judged_count == 0:
        capture_rate = None
        degenerate_reasons.append("judged_count == 0 (no order had a determinable closing event + timing)")
    else:
        capture_rate = len(win) / judged_count
        if judged_count < MIN_JUDGED_N_FOR_NONDEGENERATE:
            degenerate_reasons.append(
                f"judged_count={judged_count} < MIN_JUDGED_N_FOR_NONDEGENERATE={MIN_JUDGED_N_FOR_NONDEGENERATE}"
            )

    capturable_net_profit_usd = sum(float(r.order.get("est_net_profit_usd", 0.0)) for r in win)

    if actual_run_hours <= 0:
        capturable_net_profit_usd_per_day = None
        degenerate_reasons.append(f"actual_run_hours={actual_run_hours} <= 0")
    else:
        capturable_net_profit_usd_per_day = capturable_net_profit_usd / actual_run_hours * 24.0

    return ReconciliationSummary(
        total_orders=len(reconciled),
        win_count=len(win),
        lose_count=len(lose),
        tie_count=len(tie),
        unresolved_count=len(unresolved),
        judged_count=judged_count,
        capture_rate=capture_rate,
        capturable_net_profit_usd=capturable_net_profit_usd,
        actual_run_hours=actual_run_hours,
        capturable_net_profit_usd_per_day=capturable_net_profit_usd_per_day,
        degenerate=len(degenerate_reasons) > 0,
        degenerate_reasons=degenerate_reasons,
    )
