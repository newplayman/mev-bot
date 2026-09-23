#!/usr/bin/env python3
"""
Dump RPC Routing Specification, Provider Capability, and Budget Allocation reports.
"""

import json
from pathlib import Path
from datetime import datetime, timezone

ROOT = Path(__file__).resolve().parent.parent
REPORTS_DIR = ROOT / "reports" / "audit8"
REPORTS_DIR.mkdir(parents=True, exist_ok=True)

now_iso = datetime.now(timezone.utc).isoformat()

# 1. RPC_ROUTING_SPECIFICATION.json
routing_spec = {
    "schema_version": "ats-rpc-routing-spec/1.0",
    "updated_utc": now_iso,
    "chain_targets": {
        "robinhood_mainnet": {
            "chain_id": 4663,
            "architecture": "DUAL_TIER_HYBRID",
            "tier_1_bulk_logs": {
                "role": "BULK_LOGS_HARVEST",
                "providers": ["robinhood-rpc-primary", "robinhood-rpc-secondary"],
                "allowed_hosts": ["rpc.mainnet.chain.robinhood.com", "robinhood-rpc.publicnode.com"],
                "rate_limit_policy": "STRICT_THROTTLE",
                "minimum_interval_ms": 4000,
                "target_rate_hz": 0.25,
                "max_blocks_per_query": 500,
                "notes": "Dedicated to F1 historical gap backfill and continuous block log ingestion."
            },
            "tier_2_call_simulation": {
                "role": "ONLINE_CALL_AND_SIMULATION",
                "providers": ["alchemy-rh-key1", "alchemy-rh-key2", "alchemy-rh-key3"],
                "allowed_host": "robinhood-mainnet.g.alchemy.com",
                "rate_limit_policy": "ROUND_ROBIN_BURST_SAFE",
                "minimum_interval_ms_per_key": 500,
                "aggregate_capacity_hz": 6.0,
                "capabilities": ["identity", "block_number", "call", "state_override"],
                "max_blocks_per_query": 10,
                "notes": "Dedicated to F2 online QuoterV2 pricing, differential radar, and atomic simulation."
            }
        },
        "bnb_smart_chain": {
            "chain_id": 56,
            "architecture": "ROUND_ROBIN_PARALLEL",
            "tier_1_mev_radar": {
                "role": "BSC_MEV_RADAR",
                "providers": ["alchemy-bsc-key1", "alchemy-bsc-key2", "alchemy-bsc-key3"],
                "allowed_host": "bnb-mainnet.g.alchemy.com",
                "minimum_interval_ms_per_key": 500,
                "aggregate_capacity_hz": 6.0,
                "capabilities": ["identity", "block_number", "call", "logs", "state_override"],
                "max_blocks_per_query": 10,
                "notes": "Dedicated to BSC MEV Radar (Pancakeswap V3 / Uniswap V3 arbitrage observation)."
            }
        }
    }
}

# 2. PROVIDER_CAPABILITY.json
provider_capability = {
    "schema_version": "ats-provider-capability/1.0",
    "updated_utc": now_iso,
    "providers": [
        {
            "id": "robinhood-rpc-primary",
            "chain_id": 4663,
            "host": "rpc.mainnet.chain.robinhood.com",
            "role": "BULK_LOGS_HARVEST",
            "cost_tier": "FREE_OFFICIAL",
            "capabilities": {
                "eth_chainId": "VERIFIED_SUPPORTED",
                "eth_blockNumber": "VERIFIED_SUPPORTED",
                "eth_getBlockByHash": "VERIFIED_SUPPORTED",
                "eth_getLogs": "VERIFIED_SUPPORTED_UP_TO_500_BLOCKS",
                "eth_call": "UNTESTED_FOR_SIMULATION",
                "state_override": "UNSUPPORTED"
            },
            "pacing_min_ms": 4000
        },
        {
            "id": "robinhood-rpc-secondary",
            "chain_id": 4663,
            "host": "robinhood-rpc.publicnode.com",
            "role": "BULK_LOGS_HARVEST_BACKUP",
            "cost_tier": "FREE_COMMUNITY",
            "capabilities": {
                "eth_chainId": "VERIFIED_SUPPORTED",
                "eth_blockNumber": "VERIFIED_SUPPORTED",
                "eth_getBlockByHash": "VERIFIED_SUPPORTED",
                "eth_getLogs": "VERIFIED_SUPPORTED_UP_TO_500_BLOCKS",
                "state_override": "UNSUPPORTED"
            },
            "pacing_min_ms": 4000
        },
        {
            "id": "alchemy-rh-key1",
            "chain_id": 4663,
            "host": "robinhood-mainnet.g.alchemy.com",
            "role": "ONLINE_CALL_AND_SIMULATION",
            "cost_tier": "FREE_TIER",
            "capabilities": {
                "eth_chainId": "VERIFIED_SUPPORTED",
                "eth_blockNumber": "VERIFIED_SUPPORTED",
                "eth_call": "VERIFIED_SUPPORTED",
                "state_override": "VERIFIED_SUPPORTED",
                "archive_depth": "VERIFIED_DEEP_ARCHIVE",
                "eth_getLogs": "CONSTRAINED_TO_10_BLOCKS"
            },
            "pacing_min_ms": 500
        },
        {
            "id": "alchemy-rh-key2",
            "chain_id": 4663,
            "host": "robinhood-mainnet.g.alchemy.com",
            "role": "ONLINE_CALL_AND_SIMULATION",
            "cost_tier": "FREE_TIER",
            "capabilities": {
                "eth_chainId": "VERIFIED_SUPPORTED",
                "eth_blockNumber": "VERIFIED_SUPPORTED",
                "eth_call": "VERIFIED_SUPPORTED",
                "state_override": "VERIFIED_SUPPORTED",
                "archive_depth": "VERIFIED_DEEP_ARCHIVE",
                "eth_getLogs": "CONSTRAINED_TO_10_BLOCKS"
            },
            "pacing_min_ms": 500
        },
        {
            "id": "alchemy-rh-key3",
            "chain_id": 4663,
            "host": "robinhood-mainnet.g.alchemy.com",
            "role": "ONLINE_CALL_AND_SIMULATION",
            "cost_tier": "FREE_TIER",
            "capabilities": {
                "eth_chainId": "VERIFIED_SUPPORTED",
                "eth_blockNumber": "VERIFIED_SUPPORTED",
                "eth_call": "VERIFIED_SUPPORTED",
                "state_override": "VERIFIED_SUPPORTED",
                "archive_depth": "VERIFIED_DEEP_ARCHIVE",
                "eth_getLogs": "CONSTRAINED_TO_10_BLOCKS"
            },
            "pacing_min_ms": 500
        },
        {
            "id": "alchemy-bsc-keys-1-to-3",
            "chain_id": 56,
            "host": "bnb-mainnet.g.alchemy.com",
            "role": "BSC_MEV_RADAR",
            "cost_tier": "FREE_TIER",
            "capabilities": {
                "eth_chainId": "VERIFIED_SUPPORTED (0x38)",
                "eth_blockNumber": "VERIFIED_SUPPORTED",
                "eth_call": "VERIFIED_SUPPORTED",
                "state_override": "VERIFIED_SUPPORTED",
                "eth_getLogs": "CONSTRAINED_TO_10_BLOCKS"
            },
            "pacing_min_ms": 500
        }
    ]
}

# 3. RPC_BUDGET_ALLOCATION.json
budget_allocation = {
    "schema_version": "ats-rpc-budget/1.0",
    "updated_utc": now_iso,
    "allocation_strategy": "STRICT_SEPARATION_OF_DOMAINS",
    "accounts": {
        "robinhood_official": {
            "provider_ids": ["robinhood-rpc-primary", "robinhood-rpc-secondary"],
            "period": "CAPTURE_PILOT_PERIOD",
            "budget_unit": "RPC_REQUEST",
            "hard_cap": 1000000,
            "min_interval_ms": 4000,
            "daily_requests_max": 21600,
            "purpose": "F1 Block Log Streams & Continuous Head Synchronization"
        },
        "alchemy_account_key1": {
            "provider_ids": ["alchemy-rh-key1", "alchemy-bsc-key1"],
            "period": "FREE_MONTHLY_TIER",
            "budget_unit": "COMPUTE_UNITS",
            "hard_cap": 30000000,
            "min_interval_ms": 500,
            "burst_rate_hz": 2.0,
            "purpose": "Primary Online QuoterV2 differential & BSC Radar Primary"
        },
        "alchemy_account_key2": {
            "provider_ids": ["alchemy-rh-key2", "alchemy-bsc-key2"],
            "period": "FREE_MONTHLY_TIER",
            "budget_unit": "COMPUTE_UNITS",
            "hard_cap": 30000000,
            "min_interval_ms": 500,
            "burst_rate_hz": 2.0,
            "purpose": "Secondary Online QuoterV2 differential & BSC Radar Fallback"
        },
        "alchemy_account_key3": {
            "provider_ids": ["alchemy-rh-key3", "alchemy-bsc-key3"],
            "period": "FREE_MONTHLY_TIER",
            "budget_unit": "COMPUTE_UNITS",
            "hard_cap": 30000000,
            "min_interval_ms": 500,
            "burst_rate_hz": 2.0,
            "purpose": "Tertiary Online QuoterV2 differential & BSC Radar Secondary"
        }
    }
}

with open(REPORTS_DIR / "RPC_ROUTING_SPECIFICATION.json", "w") as f:
    json.dump(routing_spec, f, indent=2)

with open(REPORTS_DIR / "PROVIDER_CAPABILITY.json", "w") as f:
    json.dump(provider_capability, f, indent=2)

with open(REPORTS_DIR / "RPC_BUDGET_ALLOCATION.json", "w") as f:
    json.dump(budget_allocation, f, indent=2)

print("[+] Successfully generated all 3 RPC pool and routing specification reports in reports/audit8/")
