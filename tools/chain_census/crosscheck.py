#!/usr/bin/env python3
"""
DEPRECATED (r3: superseded by rh-engine record-all). Kept for reference only; not part of the pipeline.

tools/chain_census/crosscheck.py: Cross-check census replayed state and quotes against live shadow_orders.jsonl.
Conforms strictly to r2 specifications:
- Input: shadow_orders.jsonl from live run directory (or explicit path).
- Re-evaluates each order at its detected_at_block using rebuilt pool states and local_quote_two_leg.
- Metrics:
  - Decision agreement rate (both > 0 or both <= 0).
  - Relative profit difference distribution (p50 / p90).
  - Per-order primary divergence reason.
- Strict anti-fabrication:
  - n < 20 marked as DEGENERATE.
  - No static hardcoded narrative conclusions; conclusions are strictly synthesized from numeric variables.
"""

from __future__ import annotations

import argparse
import json
import math
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent.parent
from tools.shadow.amm_state import PoolState
from tools.shadow.local_quote import local_quote_two_leg
from tools.shadow.local_state import LocalTickWindow


def compute_linear_percentile(data: List[float], q: float) -> Optional[float]:
    """Computes linear percentile matching numpy.percentile(data, q, method='linear')."""
    if not data:
        return None
    s = sorted(data)
    n = len(s)
    if n == 1:
        return float(s[0])
    idx = (q / 100.0) * (n - 1)
    i = int(math.floor(idx))
    f = idx - i
    if i >= n - 1:
        return float(s[-1])
    return float(s[i] + f * (s[i + 1] - s[i]))


def read_shadow_orders(orders_path: Path) -> List[Dict[str, Any]]:
    """Reads ShadowOrder records from a jsonl file."""
    if not orders_path.exists():
        return []
    orders = []
    with open(orders_path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
                orders.append(rec)
            except Exception:
                continue
    return orders


def crosscheck_orders(
    orders: List[Dict[str, Any]],
    pool_meta_map: Dict[str, Any],
    pool_states_by_block: Optional[Dict[int, Dict[str, PoolState]]] = None,
    tick_windows_by_block: Optional[Dict[int, Dict[str, LocalTickWindow]]] = None,
    token_decimals: Optional[Dict[str, int]] = None,
    token_prices_usd: Optional[Dict[str, float]] = None,
) -> Dict[str, Any]:
    """
    Re-quotes each shadow order at its quotation block and compares decisions and profits.
    """
    total_orders = len(orders)
    is_degenerate = bool(total_orders < 20)
    status = "DEGENERATE" if is_degenerate else "OK"

    if total_orders == 0:
        return {
            "status": "DEGENERATE",
            "is_degenerate": True,
            "total_orders": 0,
            "decision_agreement_rate": 0.0,
            "p50_relative_difference": None,
            "p90_relative_difference": None,
            "divergence_breakdown": {},
            "conclusion": "No shadow orders evaluated (sample size 0 < 20, DEGENERATE).",
            "orders": [],
        }

    agreed_decisions = 0
    relative_diffs: List[float] = []
    divergence_reasons: Counter[str] = Counter()
    detailed_results: List[Dict[str, Any]] = []

    decimals_map = token_decimals or {}
    prices_map = token_prices_usd or {}

    for idx, order in enumerate(orders):
        order_id = order.get("order_id", f"order_{idx}")
        blk = order.get("detected_at_block", 0)
        p_cheap = (order.get("pool_cheap") or "").lower()
        p_expensive = (order.get("pool_expensive") or "").lower()
        direction = order.get("direction", 0)
        size_in = order.get("size_in_wei", 0)
        shadow_net_profit = float(order.get("est_net_profit_usd", 0.0))
        shadow_decision = (shadow_net_profit > 0.0)

        meta_cheap = pool_meta_map.get(p_cheap)
        meta_expensive = pool_meta_map.get(p_expensive)

        # Retrieve states at block if provided
        blk_states = (pool_states_by_block or {}).get(blk, {})
        st_cheap = blk_states.get(p_cheap)
        st_expensive = blk_states.get(p_expensive)
        windows = (tick_windows_by_block or {}).get(blk, {})

        recheck_net_profit: Optional[float] = None
        recheck_decision = False
        divergence_reason = "MATCH"

        if not meta_cheap or not meta_expensive:
            divergence_reason = "MISSING_POOL_METADATA"
        elif not st_cheap or not st_expensive:
            divergence_reason = "STATE_UNAVAILABLE_AT_BLOCK"
        else:
            # Reconstruct quote token & base token based on direction
            t0 = meta_cheap.get("token0", "").lower()
            t1 = meta_cheap.get("token1", "").lower()
            if direction == 0:
                quote_tok = t0
                base_tok = t1
            else:
                quote_tok = t1
                base_tok = t0

            # Execute local quote
            try:
                res_cheap, res_expensive = local_quote_two_leg(
                    tok_quote=quote_tok,
                    tok_base=base_tok,
                    amount_in=size_in,
                    pool_meta_cheap=meta_cheap,
                    pool_meta_expensive=meta_expensive,
                    state_cheap=st_cheap,
                    state_expensive=st_expensive,
                    local_windows=windows,
                )

                if res_cheap.ok and res_expensive.ok and res_expensive.amount_out > size_in:
                    gross_raw = res_expensive.amount_out - size_in
                    dec = decimals_map.get(quote_tok, 18)
                    price = prices_map.get(quote_tok, 0.0)
                    gross_usd = (gross_raw / (10 ** dec)) * price if price > 0 else 0.0
                    gas_cost = float(order.get("gas_cost_usd", 0.0))
                    recheck_net_profit = round(gross_usd - gas_cost, 4)
                else:
                    recheck_net_profit = 0.0

            except Exception:
                divergence_reason = "QUOTE_EXECUTION_EXCEPTION"
                recheck_net_profit = 0.0

        if recheck_net_profit is not None:
            recheck_decision = (recheck_net_profit > 0.0)

            # Check decision agreement
            if shadow_decision == recheck_decision:
                agreed_decisions += 1
                # If both decisions agree and profits are positive, calculate relative difference
                if shadow_decision and shadow_net_profit > 0.0:
                    diff = abs(recheck_net_profit - shadow_net_profit)
                    denom = max(abs(shadow_net_profit), 1e-6)
                    rel_diff = diff / denom
                    relative_diffs.append(rel_diff)
                    if rel_diff > 0.10:
                        divergence_reason = "PROFIT_MAGNITUDE_DIVERGENCE"
                    else:
                        divergence_reason = "MATCH"
                else:
                    divergence_reason = "MATCH"
            else:
                divergence_reason = "DECISION_DISAGREEMENT"

        divergence_reasons[divergence_reason] += 1
        detailed_results.append({
            "order_id": order_id,
            "block_number": blk,
            "pool_cheap": p_cheap,
            "pool_expensive": p_expensive,
            "shadow_net_profit": shadow_net_profit,
            "recheck_net_profit": recheck_net_profit,
            "shadow_decision": shadow_decision,
            "recheck_decision": recheck_decision,
            "divergence_reason": divergence_reason,
        })

    decision_rate = round(agreed_decisions / total_orders, 4) if total_orders > 0 else 0.0
    p50_diff = compute_linear_percentile(relative_diffs, 50)
    p90_diff = compute_linear_percentile(relative_diffs, 90)

    p50_str = f"{p50_diff:.4f}" if p50_diff is not None else "N/A"
    p90_str = f"{p90_diff:.4f}" if p90_diff is not None else "N/A"

    # Synthesize conclusion purely from runtime numbers
    if is_degenerate:
        conclusion_str = (
            f"Sample size {total_orders} < 20 (status: DEGENERATE). "
            f"Decision agreement rate: {decision_rate * 100:.1f}% ({agreed_decisions}/{total_orders}). "
            f"Relative difference p50: {p50_str}, p90: {p90_str}."
        )
    else:
        conclusion_str = (
            f"Evaluated {total_orders} orders (status: OK). "
            f"Decision agreement rate: {decision_rate * 100:.1f}% ({agreed_decisions}/{total_orders}). "
            f"Relative profit difference p50: {p50_str}, p90: {p90_str} across "
            f"{len(relative_diffs)} profitable orders."
        )

    return {
        "status": status,
        "is_degenerate": is_degenerate,
        "total_orders": total_orders,
        "agreed_decisions": agreed_decisions,
        "decision_agreement_rate": decision_rate,
        "p50_relative_difference": round(p50_diff, 4) if p50_diff is not None else None,
        "p90_relative_difference": round(p90_diff, 4) if p90_diff is not None else None,
        "divergence_breakdown": dict(divergence_reasons),
        "conclusion": conclusion_str,
        "orders": detailed_results,
    }


def parse_args():
    parser = argparse.ArgumentParser(description="Cross-check census quotes against live shadow_orders.jsonl")
    parser.add_argument("--orders", type=Path, required=True, help="Path to shadow_orders.jsonl")
    parser.add_argument("--universe", type=Path, required=True, help="Universe metadata JSON file")
    parser.add_argument("--out", type=Path, default=Path("reports/crosscheck_report.json"), help="Output JSON path")
    return parser.parse_args()


def main():
    args = parse_args()
    orders = read_shadow_orders(args.orders)
    print(f"[*] Read {len(orders)} shadow orders from {args.orders}")

    with open(args.universe, "r", encoding="utf-8") as f:
        u_data = json.load(f)
    universe = u_data.get("universe", u_data)

    report = crosscheck_orders(orders, universe)
    print(f"[*] Cross-check complete: status={report['status']}, agreement={report['decision_agreement_rate']*100:.1f}%")
    print(f"[*] Conclusion: {report['conclusion']}")

    args.out.parent.mkdir(parents=True, exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2)
    print(f"[✓] Saved report to {args.out}")


if __name__ == "__main__":
    main()
