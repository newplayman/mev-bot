#!/usr/bin/env python3
"""
P-B Market Data Analyzer: tools/pb_analyze.py
Project: RH_NONATOMIC_RADAR
Mode: READONLY_RESEARCH (Zero-trading, anti-fraud compliant, deterministic metric computation)

Responsibilities:
1. Ingest matched snapshot files from data/raw/matched_snapshots/<date>/*.jsonl.
2. Ingest bridge quotes from data/raw/bridge_across/ and data/raw/bridge_relay/.
3. Compute distribution of funding rate differences and basis (mark - index) across symbols.
4. Estimate hourly rolling delta-neutral arbitrage yield deducting taker/maker fees and capital borrowing costs.
5. Analyze session-specific pricing deviations (Regular US Market Hours, Extended/Post-Market, Weekend).
6. Detect metric degeneration (small sample n, zero denominators) and explicitly tag DEGENERATE.
7. Output deterministic research classification:
   - INSUFFICIENT_EVIDENCE (mandatory if temporal span < 7 days or sample degenerate)
   - CANDIDATE_FOR_PAPER_TRADING (net annualized yield > 8.0%)
   - NO_EDGE_IN_OBSERVED_SCOPE (net annualized yield <= 8.0%)
"""

import argparse
import datetime
import json
import logging
import math
import os
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[logging.StreamHandler(sys.stdout)],
)
logger = logging.getLogger("pb_analyze")

# ASSUMED: Hyperliquid official documentation tier 0 standard fee schedule
# Source: Hyperliquid documentation (https://hyperliquid.gitbook.io/hyperliquid-docs/trading/fees)
ASSUMED_HL_TAKER_FEE = 0.00035  # 0.035% (3.5 bps)
ASSUMED_HL_MAKER_FEE = 0.00010  # 0.010% (1.0 bps)

# ASSUMED: Lighter official documentation fee schedule
# Source: Lighter documentation (https://apidocs.lighter.xyz/)
ASSUMED_LIGHTER_TAKER_FEE = 0.00020  # 0.020% (2.0 bps)
ASSUMED_LIGHTER_MAKER_FEE = 0.00000  # 0.000% (0.0 bps)

# ASSUMED: Opportunity cost of capital / borrowing cost for delta-neutral collateral
# Source: Benchmark USD borrowing rate (e.g., Aave / SOFR benchmark standard)
ASSUMED_ANNUAL_BORROWING_RATE = 0.0500  # 5.00% p.a.

# ASSUMED: Position rebalancing horizon for fee amortization
ASSUMED_HOLDING_DAYS = 7.0  # 7-day average turnover assumption


def compute_quantiles(values: List[float]) -> Dict[str, Optional[float]]:
    if not values:
        return {"min": None, "p25": None, "p50": None, "p75": None, "max": None}
    s = sorted(values)
    n = len(s)

    def quantile(q: float) -> float:
        if n == 1:
            return s[0]
        pos = (n - 1) * q
        low = int(math.floor(pos))
        high = int(math.ceil(pos))
        weight = pos - low
        return s[low] * (1.0 - weight) + s[high] * weight

    return {
        "min": s[0],
        "p25": quantile(0.25),
        "p50": quantile(0.50),
        "p75": quantile(0.75),
        "max": s[-1],
    }


def compute_distribution_stats(values: List[float]) -> Dict[str, Any]:
    n = len(values)
    if n == 0:
        return {
            "n": 0,
            "mean": None,
            "std": None,
            "min": None,
            "p25": None,
            "p50": None,
            "p75": None,
            "max": None,
            "status": "DEGENERATE_EMPTY",
        }
    mean = sum(values) / n
    variance = sum((x - mean) ** 2 for x in values) / n if n > 1 else 0.0
    std = math.sqrt(variance)
    q = compute_quantiles(values)

    return {
        "n": n,
        "mean": mean,
        "std": std,
        "min": q["min"],
        "p25": q["p25"],
        "p50": q["p50"],
        "p75": q["p75"],
        "max": q["max"],
        "status": "DEGENERATE_SMALL_N" if n < 5 else "VALID",
    }


def classify_market_session(utc_dt: datetime.datetime) -> str:
    """
    Classify UTC timestamp into US market session:
    RTH (Regular Trading Hours): Mon-Fri 09:30 - 16:00 ET (UTC-4 during daylight saving)
    EXT (Extended Pre/Post-Market): Mon-Fri 04:00 - 09:30 & 16:00 - 20:00 ET
    WKD_OR_CLOSED (Weekend or Overnight): All other times
    """
    # Approximate US Eastern Time as UTC - 4 hours (EDT in September)
    et_offset = datetime.timezone(datetime.timedelta(hours=-4))
    et_dt = utc_dt.astimezone(et_offset)

    weekday = et_dt.weekday()  # 0=Monday, 6=Sunday
    if weekday in (5, 6):  # Saturday or Sunday
        return "WEEKEND"

    hour_float = et_dt.hour + et_dt.minute / 60.0 + et_dt.second / 3600.0

    if 9.5 <= hour_float < 16.0:
        return "RTH_REGULAR"
    elif (4.0 <= hour_float < 9.5) or (16.0 <= hour_float < 20.0):
        return "EXT_EXTENDED"
    else:
        return "OVERNIGHT_CLOSED"


class PBAnalyzer:
    def __init__(self, data_dir: Path, min_days: float = 7.0):
        self.data_dir = data_dir
        self.min_days = min_days
        self.snapshots: List[Dict[str, Any]] = []
        self.bridge_records: List[Dict[str, Any]] = []

    def load_snapshots(self) -> int:
        snapshots_dir = self.data_dir / "matched_snapshots"
        if not snapshots_dir.exists():
            logger.warning(f"Snapshots directory does not exist: {snapshots_dir}")
            return 0

        loaded = 0
        for jsonl_file in sorted(snapshots_dir.glob("*/*.jsonl")):
            try:
                with open(jsonl_file, "r", encoding="utf-8") as f:
                    for line in f:
                        line = line.strip()
                        if line:
                            data = json.loads(line)
                            self.snapshots.append(data)
                            loaded += 1
            except Exception as e:
                logger.error(f"Error reading snapshot file {jsonl_file}: {e}")

        logger.info(f"Loaded {loaded} snapshots from {snapshots_dir}")
        return loaded

    def load_bridge_data(self) -> int:
        loaded = 0
        for b_name in ["bridge_across", "bridge_relay"]:
            b_dir = self.data_dir / b_name
            if not b_dir.exists():
                continue
            for jsonl_file in sorted(b_dir.glob("*/*.jsonl")):
                try:
                    with open(jsonl_file, "r", encoding="utf-8") as f:
                        for line in f:
                            line = line.strip()
                            if line:
                                self.bridge_records.append(json.loads(line))
                                loaded += 1
                except Exception as e:
                    logger.error(f"Error reading bridge file {jsonl_file}: {e}")
        return loaded

    def analyze(self) -> Dict[str, Any]:
        self.load_snapshots()
        self.load_bridge_data()

        total_snapshots = len(self.snapshots)
        timestamps: List[datetime.datetime] = []

        for s in self.snapshots:
            ts_str = s.get("timestamp")
            if ts_str:
                try:
                    dt = datetime.datetime.fromisoformat(ts_str)
                    timestamps.append(dt)
                except Exception:
                    pass

        timestamps.sort()
        start_time_iso = timestamps[0].isoformat() if timestamps else None
        end_time_iso = timestamps[-1].isoformat() if timestamps else None

        span_days = 0.0
        if len(timestamps) >= 2:
            span_seconds = (timestamps[-1] - timestamps[0]).total_seconds()
            span_days = span_seconds / 86400.0

        # Group matched pairs by symbol
        symbol_series: Dict[str, List[Dict[str, Any]]] = {}
        for s in self.snapshots:
            ts = s.get("timestamp")
            for pair in s.get("matched_pairs", []):
                sym = pair.get("symbol")
                if not sym:
                    continue
                if sym not in symbol_series:
                    symbol_series[sym] = []
                entry = dict(pair)
                entry["_snapshot_timestamp"] = ts
                symbol_series[sym].append(entry)

        # Compute metric distributions per symbol
        symbol_analysis: Dict[str, Any] = {}
        candidate_yields: List[Tuple[str, float]] = []

        for sym, records in symbol_series.items():
            n = len(records)
            funding_spreads = [r["funding_spread"] for r in records if r.get("funding_spread") is not None]
            hl_bases = [r["hl_basis"] for r in records if r.get("hl_basis") is not None]
            li_bases = [r["li_basis"] for r in records if r.get("li_basis") is not None]
            mark_spreads = [r["mark_spread"] for r in records if r.get("mark_spread") is not None]

            # Compute distributions
            funding_stat = compute_distribution_stats(funding_spreads)
            hl_basis_stat = compute_distribution_stats(hl_bases)
            li_basis_stat = compute_distribution_stats(li_bases)
            mark_spread_stat = compute_distribution_stats(mark_spreads)

            # Session breakdown
            session_funding: Dict[str, List[float]] = {"RTH_REGULAR": [], "EXT_EXTENDED": [], "WEEKEND": [], "OVERNIGHT_CLOSED": []}
            for r in records:
                ts_str = r.get("_snapshot_timestamp")
                if ts_str and r.get("funding_spread") is not None:
                    try:
                        dt = datetime.datetime.fromisoformat(ts_str)
                        sess = classify_market_session(dt)
                        session_funding[sess].append(r["funding_spread"])
                    except Exception:
                        pass

            session_stats = {}
            for sess_name, vals in session_funding.items():
                session_stats[sess_name] = compute_distribution_stats(vals)

            # Delta-neutral yield estimation (hourly rolling model)
            # Strategy: Long the lower funding rate perp, short the higher funding rate perp.
            # In Hyperliquid, funding rate is typically 1-hour or 8-hour. In Lighter, base_interest_rate is quoted.
            # Gross funding spread: mean of abs(funding_spread)
            mean_spread = funding_stat["mean"]
            if mean_spread is not None:
                gross_annualized_funding_yield = abs(mean_spread) * 24.0 * 365.0
            else:
                gross_annualized_funding_yield = 0.0

            # Transaction fee drag calculation:
            # Entry + exit roundtrip on both legs:
            # Conservative: Taker on both legs
            roundtrip_taker_fee = 2.0 * (ASSUMED_HL_TAKER_FEE + ASSUMED_LIGHTER_TAKER_FEE)
            # Optimal: Maker on both legs
            roundtrip_maker_fee = 2.0 * (ASSUMED_HL_MAKER_FEE + ASSUMED_LIGHTER_MAKER_FEE)

            # Annual fee drag amortized over holding horizon
            turnovers_per_year = 365.0 / ASSUMED_HOLDING_DAYS
            annual_fee_drag_taker = roundtrip_taker_fee * turnovers_per_year
            annual_fee_drag_maker = roundtrip_maker_fee * turnovers_per_year

            # Net annualized yield = Gross yield - fee drag - capital borrowing cost
            net_annualized_yield_conservative = gross_annualized_funding_yield - annual_fee_drag_taker - ASSUMED_ANNUAL_BORROWING_RATE
            net_annualized_yield_optimal = gross_annualized_funding_yield - annual_fee_drag_maker - ASSUMED_ANNUAL_BORROWING_RATE

            is_degenerate = (n < 5)

            symbol_analysis[sym] = {
                "sample_count": n,
                "is_degenerate": is_degenerate,
                "degeneration_reason": "SAMPLE_COUNT_TOO_SMALL_N<5" if is_degenerate else None,
                "funding_rate_spread": funding_stat,
                "hl_basis": hl_basis_stat,
                "li_basis": li_basis_stat,
                "mark_spread": mark_spread_stat,
                "session_breakdown": session_stats,
                "yield_model": {
                    "assumptions": {
                        "hyperliquid_taker_fee": f"{ASSUMED_HL_TAKER_FEE:.5f} (ASSUMED: Hyperliquid official docs tier 0)",
                        "hyperliquid_maker_fee": f"{ASSUMED_HL_MAKER_FEE:.5f} (ASSUMED: Hyperliquid official docs tier 0)",
                        "lighter_taker_fee": f"{ASSUMED_LIGHTER_TAKER_FEE:.5f} (ASSUMED: Lighter official docs)",
                        "lighter_maker_fee": f"{ASSUMED_LIGHTER_MAKER_FEE:.5f} (ASSUMED: Lighter official docs)",
                        "annual_borrowing_rate": f"{ASSUMED_ANNUAL_BORROWING_RATE:.4f} (ASSUMED: USD borrowing benchmark)",
                        "holding_horizon_days": ASSUMED_HOLDING_DAYS,
                    },
                    "gross_annualized_funding_yield": gross_annualized_funding_yield,
                    "net_annualized_yield_conservative": net_annualized_yield_conservative,
                    "net_annualized_yield_optimal": net_annualized_yield_optimal,
                },
            }

            if not is_degenerate:
                candidate_yields.append((sym, net_annualized_yield_conservative))

        # Bridge performance summary
        bridge_summary: Dict[str, Any] = {"records_count": len(self.bridge_records), "routes": {}}
        for b_rec in self.bridge_records:
            source = b_rec.get("source", "unknown")
            if source not in bridge_summary["routes"]:
                bridge_summary["routes"][source] = {"count": 0, "latencies_ms": []}
            bridge_summary["routes"][source]["count"] += 1
            lat = b_rec.get("latency_ms")
            if lat is not None:
                bridge_summary["routes"][source]["latencies_ms"].append(lat)

        for src, data in bridge_summary["routes"].items():
            lats = data["latencies_ms"]
            data["latency_stats"] = compute_distribution_stats(lats)

        # Decision rule engine:
        # 1. If span_days < min_days (e.g. 7.0), MUST output INSUFFICIENT_EVIDENCE
        # 2. If valid sample size == 0, output INSUFFICIENT_EVIDENCE
        # 3. Else evaluate if max net annualized yield > 0.08 (8.0%)
        decision: str
        decision_reason: str

        if total_snapshots == 0:
            decision = "INSUFFICIENT_EVIDENCE"
            decision_reason = "No matched snapshots found in observed dataset (n=0)."
        elif span_days < self.min_days:
            decision = "INSUFFICIENT_EVIDENCE"
            decision_reason = (
                f"Observed temporal span ({span_days:.4f} days) is less than required {self.min_days:.1f} days "
                f"(snapshots={total_snapshots}, start={start_time_iso}, end={end_time_iso}). "
                f"7-day full time-series is required before declaring edge or lack thereof."
            )
        elif not candidate_yields:
            decision = "INSUFFICIENT_EVIDENCE"
            decision_reason = (
                f"Observed span is {span_days:.4f} days, but all symbols exhibited degenerate sample sizes (n < 5)."
            )
        else:
            best_sym, best_net_yield = max(candidate_yields, key=lambda x: x[1])
            if best_net_yield > 0.08:
                decision = "CANDIDATE_FOR_PAPER_TRADING"
                decision_reason = (
                    f"Symbol {best_sym} achieved net annualized delta-neutral yield of {best_net_yield * 100:.2f}%, "
                    f"exceeding the 8.00% hurdle rate across {span_days:.2f} days."
                )
            else:
                decision = "NO_EDGE_IN_OBSERVED_SCOPE"
                decision_reason = (
                    f"Maximum net annualized yield among {len(candidate_yields)} valid symbols was {best_net_yield * 100:.2f}% "
                    f"({best_sym}), failing to clear the 8.00% hurdle rate across {span_days:.2f} days."
                )

        result = {
            "metadata": {
                "generated_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
                "data_dir": str(self.data_dir),
                "required_min_days": self.min_days,
                "observed_span_days": span_days,
                "total_snapshots": total_snapshots,
                "time_window": {"start": start_time_iso, "end": end_time_iso},
            },
            "decision": decision,
            "decision_reason": decision_reason,
            "symbols_analyzed": len(symbol_analysis),
            "symbols": symbol_analysis,
            "bridges": bridge_summary,
        }
        return result


def main():
    parser = argparse.ArgumentParser(description="P-B Market Data Analyzer")
    parser.add_argument("--data-dir", type=str, default="data/raw", help="Path to raw data directory")
    parser.add_argument("--min-days", type=float, default=7.0, help="Minimum days required for statistical validity")
    parser.add_argument("--json-out", type=str, default=None, help="Save analysis output JSON to file")
    args = parser.parse_args()

    data_dir = ROOT / args.data_dir
    analyzer = PBAnalyzer(data_dir=data_dir, min_days=args.min_days)
    report = analyzer.analyze()

    json_str = json.dumps(report, indent=2, ensure_ascii=False)
    print("=== P-B ARBITRAGE ANALYSIS REPORT ===")
    print(f"Decision: {report['decision']}")
    print(f"Reason: {report['decision_reason']}")
    print(f"Observed Span: {report['metadata']['observed_span_days']:.4f} days (Required: {report['metadata']['required_min_days']} days)")
    print(f"Total Snapshots: {report['metadata']['total_snapshots']}")
    print(f"Symbols Analyzed: {report['symbols_analyzed']}")
    print("=====================================")

    if args.json_out:
        out_path = Path(args.json_out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        with open(out_path, "w", encoding="utf-8") as f:
            f.write(json_str)
        print(f"Saved complete report JSON to {out_path}")


if __name__ == "__main__":
    main()
