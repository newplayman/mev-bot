"""Offline static counterfactual for OP WETH/WETH TPDA target margins."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from research.base.analyze_op_r010 import analyze as analyze_r010, load_logs, timestamp

WETH = 10**18
TARGETS_WETH = (100_000_000_000_000, 300_000_000_000_000, 1_000_000_000_000_000)
PERIOD = 21_600
MIN_PRICE = 100
UINT192_MAX = (1 << 192) - 1
CUTOFF = "2026-09-08T21:13:55Z"  # final T-007 frozen wall-clock cutoff
WINDOW_END = "2026-10-08T21:13:55Z"
WINDOW_END_BLOCK = 157_947_629
WINDOW_END_TS = 1_791_494_035


def threshold_timestamp(last_at: int, last_price: int, period: int, required_input: int) -> int | None:
    """First integer second when TPDA price is <= required_input."""
    if required_input < MIN_PRICE:
        return None
    if required_input >= UINT192_MAX:
        return last_at
    # For t>A, floor(T*L/(t-A)) <= B iff t-A > T*L/(B+1).
    return last_at + (period * last_price) // (required_input + 1) + 1


def strict_sender_row(row: dict) -> bool:
    return (
        row.get("sender_WETH_net_matches_pair_spread") is True
        and not row.get("sender_direct_other_erc20_deltas_raw")
        and row.get("tx_value_native_raw") == 0
        and row.get("token_transfers_overflow") is False
        and row.get("is_pending_update") is False
        and row.get("status") == "ok"
        and row.get("fee_matches_gas_plus_l1") is True
    )


def within_window(value: str, start_ts: int, end_ts: int) -> bool:
    ts = timestamp(value)
    return start_ts <= ts <= end_ts


def gross_margin_meets(amount_out: int, amount_in: int, target: int) -> bool:
    return amount_out - amount_in >= target


def build() -> dict:
    logs = load_logs()
    # Include every already-captured transaction detail, even while the
    # 751-row collection is incomplete. Coverage is measured explicitly below.
    r010 = analyze_r010(include_partial=True)
    details = {r["tx_hash"].lower(): r for r in r010["transactions"]}
    cutoff_ts = timestamp(CUTOFF)
    recent = [r for r in logs if within_window(r["timestamp"], cutoff_ts, WINDOW_END_TS)]
    records = []
    for i, row in enumerate(logs):
        if not within_window(row["timestamp"], cutoff_ts, WINDOW_END_TS):
            continue
        prev = logs[i - 1] if i else None
        detail = details.get(row["tx_hash"].lower())
        if not prev:
            continue
        anchor = timestamp(prev["timestamp"])
        win_ts = timestamp(row["timestamp"])
        fee = detail["reported_fee_raw_ETH"] if detail else None
        strict = bool(detail and strict_sender_row(detail))
        per_target = {}
        for x in TARGETS_WETH:
            # Fee unknown rows can show only the zero-fee gross condition and are
            # deliberately excluded from conditional opportunity counts.
            effective_fee = fee if fee is not None else 0
            required = row["amountOut"] - effective_fee - x
            be_at = threshold_timestamp(anchor, prev["amountIn"], PERIOD, required)
            delay = win_ts - be_at if be_at is not None else None
            mathematically_reached = delay is not None and delay >= 0
            gross_required = row["amountOut"] - x
            gross_be_at = threshold_timestamp(anchor, prev["amountIn"], PERIOD, gross_required)
            gross_delay = win_ts - gross_be_at if gross_be_at is not None else None
            per_target[str(x)] = {
                "required_input_raw_WETH": required,
                "threshold_utc": datetime.fromtimestamp(be_at, timezone.utc).isoformat() if be_at is not None else None,
                "winner_minus_threshold_seconds": delay,
                "fixed_lot_curve_reached_by_winner": mathematically_reached,
                "zero_fee_fixed_lot_curve_reached_by_winner": gross_delay is not None and gross_delay >= 0,
                "observed_event_gross_margin_ge_target": gross_margin_meets(row["amountOut"], row["amountIn"], x),
                "fee_known": fee is not None,
                "strict_sender_attribution": strict,
                "actual_block_margin_ge_2_proven": False,
                "pre_threshold_source_cap_proven_for_lot": False,
                "strict_sample_eligible": False,
                "strict_exclusion": "No two-block pre-winner header/cap history for this threshold; historical maxAmountOut and pre-winner inventory are not evidenced.",
            }
        records.append({
            "tx_hash": row["tx_hash"], "block": row["block"], "timestamp": row["timestamp"],
            "amountOut_raw_WETH": row["amountOut"], "amountIn_raw_WETH": row["amountIn"],
            "prior_event_block": prev["block"], "prior_event_timestamp": prev["timestamp"],
            "request_id": detail.get("request_id") if detail else None,
            "reported_fee_raw_ETH": fee,
            "strict_sender_attribution": strict,
            "targets": per_target,
        })
    counts = {}
    for x in TARGETS_WETH:
        key = str(x)
        conditioned = [r for r in records if r["strict_sender_attribution"]
                       and r["targets"][key]["fee_known"]
                       and r["targets"][key]["fixed_lot_curve_reached_by_winner"]]
        gross_sufficient = [r for r in records if r["targets"][key]["observed_event_gross_margin_ge_target"]]
        zero_fee_static = [r for r in records if r["targets"][key]["zero_fee_fixed_lot_curve_reached_by_winner"]]
        unknown_fee = [r for r in records if r["reported_fee_raw_ETH"] is None]
        counts[key] = {
            "target_WETH": x / WETH,
            "recent_pair_events": len(recent),
            "events_with_R010_detail_in_recent_window": sum(r["tx_hash"].lower() in details for r in recent),
            "strict_sender_attributed_fee_known_events": sum(r["strict_sender_attribution"] and r["targets"][key]["fee_known"] for r in records),
            "conditional_static_event_count": len(conditioned),
            "conditional_static_events_per_30d": len(conditioned) / 30,
            "conditional_static_daily_net_amount_scenario_WETH": (x / WETH) * len(conditioned) / 30,
            "actual_event_gross_margin_ge_target_zero_fee_optimistic_count": len(gross_sufficient),
            "actual_event_gross_margin_ge_target_zero_fee_optimistic_per_30d": len(gross_sufficient) / 30,
            "zero_fee_fixed_lot_static_curve_reach_count": len(zero_fee_static),
            "fee_unknown_event_count": len(unknown_fee),
            "verified_strict_count": 0,
            "verified_strict_count_per_30d": 0,
            "strategy_daily_net_lower_bound": None,
            "strict_zero_interpretation": "No verified strict sample counted; zero is not a strategy profit/loss guarantee.",
        }
    return {
        "captured_utc": datetime.now(timezone.utc).isoformat(),
        "cutoff_utc_wall_clock": CUTOFF,
        "denominator_days": 30,
        "window_end_utc_wall_clock": WINDOW_END,
        "window_end_block": WINDOW_END_BLOCK,
        "scope": "OP single WETH/WETH pair; historical logs intersected inclusively with the frozen 30-day window; fees/sender flows use all R010 details captured at analysis time.",
        "observed_pair_logs_total": len(logs),
        "recent_pair_log_events": len(recent),
        "latest_available_pair_event_block": logs[-1]["block"] if logs else None,
        "latest_available_pair_event_timestamp": logs[-1]["timestamp"] if logs else None,
        "log_coverage_to_frozen_end": "incomplete; local 801-event pagination ends before the frozen 30-day window end block",
        "recent_detail_count": sum(r["tx_hash"].lower() in details for r in recent),
        "total_detail_count_currently_captured": len(details),
        "target_summaries": counts,
        "events": records,
        "limitations": [
            "Per-event calculations hold the historical lot and prior auction state fixed; a real fill changes both auction state and source inventory, so sums are static counterfactual upper-bound counts, not a persistent strategy trajectory.",
            "Conditional counts include only available recent events with strict sender attribution and known transaction fee; the local event logs end before the frozen window end, so counts are observed partial-window counts divided by the required 30-day denominator, not extrapolated rates.",
            "X*count/30 is a static scenario only, not path-based daily profit. The separate event-gross count is a zero-fee optimistic diagnostic, not a profit upper bound.",
            "No general historical block-header mapping or pre-winner maxAmountOut/source-cap evidence is attached. Strict two-block-and-cap-qualified count is therefore zero in this interim output.",
            "No USD valuation; ETH fees are treated 1:1 with WETH only for threshold calculation. Internal native transfers/operator beneficiary control remain unknown.",
            "One T004 source-cap point exists for block 157239017 before event block 157239019, but its observed net margin is below all three requested targets; it is not generalized to other events.",
        ],
    }


if __name__ == "__main__":
    import os
    output_path = Path(os.environ.get("T007_OUTPUT", "/Volumes/My Passport/Local-Migrations/base-research-data/T-003b/T-007/op_t007_interim.json"))
    output_path.parent.mkdir(parents=True, exist_ok=True)
    data = build()
    output_path.write_text(json.dumps(data, indent=2))
    print(json.dumps({k: v for k, v in data.items() if k not in ("events", "limitations")}, indent=2))
