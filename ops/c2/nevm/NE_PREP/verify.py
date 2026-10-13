#!/usr/bin/env python3
"""Lightweight offline verification script for N-E 10/14 prep."""
import json
from decimal import Decimal
from pathlib import Path

DATA_BASE = Path("/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/ne/proxy_t092")
ART_BASE = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3")


def verify_proxy_day(date_str: str):
    day_dir = DATA_BASE / date_str
    if not day_dir.exists():
        return {"status": "PENDING", "reason": f"slot {date_str} directory missing"}

    candles_file = day_dir / "candles.response"
    usd_file = day_dir / "usd_reference.response"
    result_file = day_dir / "RESULT.json"

    if not (candles_file.exists() and usd_file.exists() and result_file.exists()):
        return {"status": "INCOMPLETE", "reason": "missing response or RESULT file"}

    candles = json.loads(candles_file.read_bytes())
    usd_ref = json.loads(usd_file.read_bytes())
    res = json.loads(result_file.read_bytes())

    # Verify candle count & calculate
    candle_count = len(candles)
    if candle_count != 1:
        return {"status": "ERROR", "reason": f"expected 1 candle, got {candle_count}"}

    c = candles[0]
    v = Decimal(c["v"])
    close_px = Decimal(c["c"])
    quote = v * close_px
    usdc_px = Decimal(str(usd_ref["coins"]["coingecko:usd-coin"]["price"]))
    daily_usd = quote * usdc_px
    weekly_usd = daily_usd * 7

    assert str(quote) == res["quote_notional_approx"], f"quote mismatch {quote} vs {res['quote_notional_approx']}"
    assert str(daily_usd) == res["daily_proxy_usd"], f"daily mismatch {daily_usd} vs {res['daily_proxy_usd']}"
    assert str(weekly_usd) == res["weekly_proxy_usd"], f"weekly mismatch {weekly_usd} vs {res['weekly_proxy_usd']}"

    return {
        "status": res["status"],
        "market_outcome": res["market"]["outcome"],
        "candles": candle_count,
        "candle_t_ms": c["t"],
        "candle_T_ms": c["T"],
        "window_start_ms": res["window_start_ms"],
        "window_end_ms": res["window_end_ms"],
        "is_true_weekly_volume": False,
        "coverage_span_hours": 1,
        "base_vol": str(v),
        "close_px": str(close_px),
        "quote_notional": str(quote),
        "usdc_px": str(usdc_px),
        "daily_proxy_usd": str(daily_usd),
        "weekly_proxy_usd": str(weekly_usd),
        "initial_proxy_decision": res.get("initial_proxy_decision"),
        "recalc_match": True,
    }


def verify_nc3():
    hl_file = ART_BASE / "ops/c2/nevm/NC3/result_hl.json"
    data = json.loads(hl_file.read_bytes())
    trimmed_daily_net = data.get("dust_excluded_trimmed_daily_net_usd")
    bots = data.get("distinct_bot_contracts_cyclic")
    return {
        "dust_excluded_trimmed_daily_net_usd": trimmed_daily_net,
        "distinct_bot_contracts_cyclic": bots,
        "mechanical_daily_low": trimmed_daily_net / bots if bots else None,
        "mechanical_daily_high_15pct": trimmed_daily_net * 0.15 if trimmed_daily_net else None,
    }


def main():
    res_12 = verify_proxy_day("2026-10-12")
    res_13 = verify_proxy_day("2026-10-13")
    res_14 = verify_proxy_day("2026-10-14")
    nc3_res = verify_nc3()

    print("=== Verification Summary ===")
    print("2026-10-12:", "MATCH" if res_12.get("recalc_match") else res_12)
    print("2026-10-13:", "MATCH" if res_13.get("recalc_match") else res_13)
    print("2026-10-14:", res_14)
    print("NC3 HyperEVM:", nc3_res)
    for day, result in [("10/12", res_12), ("10/13", res_13), ("10/14", res_14)]:
        if day != "10/14" or result.get("status") != "PENDING":
            assert result.get("recalc_match"), f"{day} incomplete/error: {result}"
    print("Available slots verified; 10/14 pending is not final completeness.")


if __name__ == "__main__":
    main()
