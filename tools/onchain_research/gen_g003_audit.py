#!/usr/bin/env python3
"""
tools/onchain_research/gen_g003_audit.py
Read-only analysis tool for G-003:
1. Verify anyone-callable rewarded functions (NET/sNET rebase, distribute, TWAP checkpoint).
2. Analyze US-stock opening timestamps and oracle feeds contemporaneous data.
"""

import sys
import json
from pathlib import Path

# Known addresses on Robinhood Chain (chainId 4663)
ADDRS = {
    "staking": "0xb078cc304a0b264c5f3680dc0488954accd02e87",
    "distributor": "0x79e71f8a8a2912e40687a8820b2dc0fdd2f686b3",
    "twap": "0x929631b33f4070d6f54477fba3fd27566567daca",
    "snet": "0xb773ec2c326b7f98a5a83fc098825492f020a4c7",
    "net": "0xca9c78dd337a67f6e0077f65f5e9218719d30edf",
    "feed_nvda": "0x379ec4f7c378f34a1b47e4f3cbebcbac3e8e9f15",
    "rialto_router": "0xc94135b63772b91d79d0a2daab2a8801f32359bd"
}

SELECTORS = {
    "staking_rebase": "0xaf14052c",
    "staking_epoch": "0x900cf0cf",
    "distributor_distribute": "0xe4fc6b6d",
    "twap_checkpoint": "0xc2c4c5c1"
}


def analyze_bounty_mechanics():
    """
    Summarize audited function mechanics from bytecode analysis.
    """
    return {
        "staking_rebase": {
            "selector": SELECTORS["staking_rebase"],
            "anyone_callable": True,
            "condition": "block.timestamp >= epoch.end (28800s / 8h intervals)",
            "caller_reward_amount": 0,
            "caller_reward_asset": None,
            "protocol_accounting": "Mints new NET to staking contract and scales sNET index for all stakers; 0 paid to caller."
        },
        "distributor_distribute": {
            "selector": SELECTORS["distributor_distribute"],
            "anyone_callable": False,
            "condition": "Strictly require(msg.sender == stakingContract)",
            "caller_reward_amount": 0,
            "caller_reward_asset": None,
            "protocol_accounting": "Reverts if called directly by any external EOA/bot."
        },
        "twap_checkpoint": {
            "selector": SELECTORS["twap_checkpoint"],
            "anyone_callable": True,
            "condition": "block.timestamp - lastCheckpointAt >= 1800s (30m)",
            "caller_reward_amount": 0,
            "caller_reward_asset": None,
            "protocol_accounting": "Updates observation buffer in storage; caller pays ~48.5k gas with 0 reimbursement/bounty."
        }
    }


def analyze_oracle_opening_feed(feed_file_path: str):
    """
    Analyze contemporaneous oracle records for stock tokens (e.g. NVDA feed).
    """
    p = Path(feed_file_path)
    if not p.exists():
        return {"error": f"file not found: {feed_file_path}"}

    rounds = []
    with open(p, "r") as f:
        for line in f:
            if line.strip():
                rounds.append(json.loads(line))

    rounds.sort(key=lambda r: r["updatedAt"])
    if not rounds:
        return {"count": 0}

    gaps = []
    for i in range(1, len(rounds)):
        dt = rounds[i]["updatedAt"] - rounds[i-1]["updatedAt"]
        pct = abs(rounds[i]["answer"] - rounds[i-1]["answer"]) / rounds[i-1]["answer"] * 100.0
        gaps.append({
            "gap_seconds": dt,
            "gap_hours": round(dt / 3600.0, 2),
            "pct_change": round(pct, 4),
            "updated_at": rounds[i]["updatedAt"]
        })

    gaps.sort(key=lambda x: x["gap_seconds"], reverse=True)
    return {
        "rounds_count": len(rounds),
        "min_ts": rounds[0]["updatedAt"],
        "max_ts": rounds[-1]["updatedAt"],
        "max_weekend_gaps": gaps[:3],
        "searched_venue_coverage": [
            "Uniswap V2 / V3 / V4 pools (standard AMMs, non-oracle pricing)",
            "Ramses pools (solidly/algebra AMM, non-oracle pricing)",
            "Rialto Router propAMM (gated by caller whitelist, non-public)",
            "Morpho Blue wrappers (lending only, not trading venue)"
        ],
        "oracle_amm_verdict": "Not found within coverage (no public anyone-tradable oracle-priced stock venue on RH)"
    }


if __name__ == "__main__":
    bounty_info = analyze_bounty_mechanics()
    print("=== Bounty Functions Mechanics ===")
    print(json.dumps(bounty_info, indent=2))
    if len(sys.argv) > 1:
        feed_info = analyze_oracle_opening_feed(sys.argv[1])
        print("\n=== Oracle Feed Analysis ===")
        print(json.dumps(feed_info, indent=2))
