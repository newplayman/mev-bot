#!/usr/bin/env python3
"""
R16-PROPAMM: assembles the final PROPAMM_R16.json deliverable from the
already-written intermediate artifacts. Pure aggregation -- no new numbers are
computed here beyond simple pass-through/summary, and no conclusion sentence is
hard-coded; `overall_verdict_inputs` exposes the raw counters the final human/agent
report must read to build any PASS/FAIL/inconclusive statement.
"""
import json
from pathlib import Path
from datetime import datetime, timezone

ARTIFACT_DIR = Path.home() / "r14_artifacts" / "propamm"


def load(name):
    p = ARTIFACT_DIR / name
    return json.loads(p.read_text()) if p.exists() else None


def main():
    inventory = load("PROPAMM_INVENTORY.json")
    probe = load("PROPAMM_PROBE.json")
    probe2 = load("PROPAMM_PROBE2.json")
    analysis = load("PROPAMM_ANALYSIS.json")
    market_top = json.loads((ARTIFACT_DIR / "scripts" / "top_stock_markets.json").read_text()) \
        if (ARTIFACT_DIR / "scripts" / "top_stock_markets.json").exists() else None

    report = {
        "schema_version": "r16-propamm-final/1.0",
        "task_id": "R16-PROPAMM",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "chain_id": 4663,
        "note_market_session": (
            "Report generation window falls on a Saturday UTC; US equities cash market is closed. "
            "Any liquidity/spread/volume figures captured during step 3 reflect a closed-market "
            "trading session and are NOT necessarily representative of active-session (weekday, "
            "US market hours) conditions. This is a sample-representativeness caveat, not a defect."
        ),
        "step1_inventory": inventory,
        "step2_onchain_interface_probe": probe,
        "step2_funded_fillability_simulation": probe2,
        "step3_spread_and_arbitrage_analysis": analysis,
    }

    if analysis:
        report["overall_verdict_inputs"] = analysis.get("overall")

    out_path = ARTIFACT_DIR / "PROPAMM_R16.json"
    out_path.write_text(json.dumps(report, indent=2, default=str))
    print(f"WROTE {out_path}  size_bytes={out_path.stat().st_size}")


if __name__ == "__main__":
    main()
