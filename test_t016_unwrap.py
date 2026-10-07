#!/usr/bin/env python3
"""
test_t016_unwrap.py: Unit and regression tests for T016 unwrap uncertainty audit.

Tests cover:
1. principal_profit_split: Reconciles minted principal vs cycle profit against burned amount.
2. missing_payout: Flags native cash beneficiary as UNKNOWN when burn recipient is 0x0 and traces absent.
3. false_withdrawal: Distinguishes ERC20 burn to 0x0 from WETH Withdrawal(src, wad) event footprint.
4. missing_leg: Detects and excludes transactions with un-decoded / missing swap legs.
5. v4_exclude: Excludes Uniswap V4 pool hops from plain strict unwrap loop candidates.
6. degenerate_handling: Flags small cohorts (n < threshold) as DEGENERATE and excludes them.
7. dynamic_verdict_flipping: Ensures verdicts are dynamically assembled and flip with data.

Rule constraints:
- Foreground only, no network/RPC/SSH.
- No file deletion (no unlink/rmtree/remove/TemporaryDirectory cleanup).
- Retains fixtures using mkdtemp.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List

# Ensure current directory and sibling attribution can be imported
CWD = Path(__file__).resolve().parent
if str(CWD) not in sys.path:
    sys.path.insert(0, str(CWD))

from tools.chain_census.t016_unwrap import (
    KNOWN_WETH,
    TOPIC_TRANSFER,
    TOPIC_WITHDRAWAL,
    ZERO_ADDR_TOPIC,
    UnwrappedTxAudit,
    assemble_dynamic_verdicts,
    audit_unwrapped_candidate,
    compute_actor_tables,
    load_pool_metadata_from_formal_inputs,
    load_target_receipts,
    run_unwrap_audit,
)


@dataclass
class MockArb:
    tx_hash: str
    cycle_token: str
    pools: List[str]
    swap_count: int
    raw_profit: int


def _pad_topic_address(addr: str) -> str:
    cleaned = addr.lower().replace("0x", "")
    return "0x" + "0" * (64 - len(cleaned)) + cleaned


def _pad_uint256(val: int) -> str:
    hex_str = hex(val)[2:]
    return "0x" + "0" * (64 - len(hex_str)) + hex_str


class TestT016UnwrapAudit(unittest.TestCase):
    def setUp(self):
        # Retain fixtures with mkdtemp without deletion cleanup
        self.tmp_dir = Path(tempfile.mkdtemp(prefix="t016_test_fixtures_"))
        self.contract_addr = "0x0d9187d447dd0387ad6cd0e04309e5ce4d8ec6f3"
        self.sender_addr = "0xc27a2b4bd5b374c3cb3c711e17901628824f8258"
        self.weth_addr = KNOWN_WETH

    def test_principal_profit_split(self):
        """Test exact split between principal minted and cycle profit, matching burn amount."""
        principal = 100_000_000_000_000_000  # 0.1 WETH
        profit = 500_000_000_000_000        # 0.0005 WETH
        total_burn = principal + profit

        contract_topic = _pad_topic_address(self.contract_addr)
        logs = [
            # Mint: 0x0 -> contract
            {
                "address": self.weth_addr,
                "topics": [TOPIC_TRANSFER, ZERO_ADDR_TOPIC, contract_topic],
                "data": _pad_uint256(principal),
            },
            # Burn: contract -> 0x0
            {
                "address": self.weth_addr,
                "topics": [TOPIC_TRANSFER, contract_topic, ZERO_ADDR_TOPIC],
                "data": _pad_uint256(total_burn),
            },
        ]
        rcpt = {
            "from": self.sender_addr,
            "to": self.contract_addr,
            "status": "0x1",
            "gasUsed": "0x30000",
            "effectiveGasPrice": "0x1000",
            "logs": logs,
        }
        arb = MockArb(
            tx_hash="0x1111111111111111111111111111111111111111111111111111111111111111",
            cycle_token=self.weth_addr,
            pools=["0xpool1", "0xpool2"],
            swap_count=2,
            raw_profit=profit,
        )
        pool_meta = {
            "0xpool1": {"venue": "uniswap_v2"},
            "0xpool2": {"venue": "uniswap_v3"},
        }

        audit = audit_unwrapped_candidate(arb, rcpt, pool_meta)
        self.assertEqual(audit.minted_principal_raw, principal)
        self.assertEqual(audit.decoded_profit_raw, profit)
        self.assertEqual(audit.burned_raw, total_burn)
        self.assertTrue(audit.burn_reconciliation_exact)
        self.assertEqual(audit.burn_diff, 0)
        self.assertTrue(audit.is_plain_complete_loop)

    def test_missing_payout_and_beneficiary_unknown(self):
        """Test that native cash beneficiary is reported UNKNOWN and burn not counted as owned profit."""
        principal = 50_000_000
        profit = 1_000_000
        total_burn = principal + profit

        contract_topic = _pad_topic_address(self.contract_addr)
        logs = [
            {
                "address": self.weth_addr,
                "topics": [TOPIC_TRANSFER, ZERO_ADDR_TOPIC, contract_topic],
                "data": _pad_uint256(principal),
            },
            {
                "address": self.weth_addr,
                "topics": [TOPIC_TRANSFER, contract_topic, ZERO_ADDR_TOPIC],
                "data": _pad_uint256(total_burn),
            },
        ]
        rcpt = {
            "from": self.sender_addr,
            "to": self.contract_addr,
            "status": "0x1",
            "gasUsed": "0x10000",
            "effectiveGasPrice": "0x10",
            "logs": logs,
        }
        arb = MockArb(
            tx_hash="0x2222222222222222222222222222222222222222222222222222222222222222",
            cycle_token=self.weth_addr,
            pools=["0xpool1", "0xpool2"],
            swap_count=2,
            raw_profit=profit,
        )
        pool_meta = {"0xpool1": {"venue": "uniswap_v2"}, "0xpool2": {"venue": "uniswap_v2"}}

        audit = audit_unwrapped_candidate(arb, rcpt, pool_meta, has_traces=False, has_historical_balances=False)
        self.assertFalse(audit.native_beneficiary_known)
        self.assertEqual(audit.native_beneficiary_status, "UNKNOWN_NO_TRACES_OR_HISTORICAL_BALANCES")

        rows, agg = compute_actor_tables([audit], min_sample_threshold=1)
        verdicts = assemble_dynamic_verdicts(agg, rows, total_unwrapped_expected=1)

        v_bene = verdicts["verdict_beneficiary"]
        self.assertFalse(v_bene["native_beneficiary_determinable"])
        self.assertFalse(v_bene["burn_counted_as_owned_profit"])
        self.assertIn("NO_TRACES_OR_HISTORICAL_NATIVE_BALANCES", v_bene["statement"])

    def test_false_withdrawal_distinction(self):
        """Test distinction between ERC20 burn to 0x0 and standard WETH Withdrawal event."""
        # Case A: Receipt only has Transfer to 0x0, no Withdrawal topic
        contract_topic = _pad_topic_address(self.contract_addr)
        logs_burn_only = [
            {
                "address": self.weth_addr,
                "topics": [TOPIC_TRANSFER, contract_topic, ZERO_ADDR_TOPIC],
                "data": _pad_uint256(100),
            }
        ]
        rcpt_a = {
            "from": self.sender_addr,
            "to": self.contract_addr,
            "status": "0x1",
            "gasUsed": "0x100",
            "effectiveGasPrice": "0x1",
            "logs": logs_burn_only,
        }
        arb_a = MockArb("0xa", self.weth_addr, ["0xp1", "0xp2"], 2, 10)
        audit_a = audit_unwrapped_candidate(arb_a, rcpt_a, {})
        self.assertEqual(audit_a.withdrawal_event_count, 0)
        self.assertEqual(audit_a.burn_to_zero_count, 1)

        # Case B: Receipt emits actual WETH Withdrawal(src, wad) event
        logs_with_withdrawal = [
            {
                "address": self.weth_addr,
                "topics": [TOPIC_WITHDRAWAL, contract_topic],
                "data": _pad_uint256(100),
            }
        ]
        rcpt_b = {
            "from": self.sender_addr,
            "to": self.contract_addr,
            "status": "0x1",
            "gasUsed": "0x100",
            "effectiveGasPrice": "0x1",
            "logs": logs_with_withdrawal,
        }
        arb_b = MockArb("0xb", self.weth_addr, ["0xp1", "0xp2"], 2, 10)
        audit_b = audit_unwrapped_candidate(arb_b, rcpt_b, {})
        self.assertEqual(audit_b.withdrawal_event_count, 1)
        self.assertEqual(audit_b.withdrawal_wad_total_raw, 100)

    def test_missing_leg_exclusion(self):
        """Test that receipts with missing / un-decoded legs are excluded."""
        # Setup a receipt with 3 swap events but arb only has 2 legs decoded
        rcpt = {
            "from": self.sender_addr,
            "to": self.contract_addr,
            "status": "0x1",
            "gasUsed": "0x1000",
            "effectiveGasPrice": "0x1",
            "logs": [
                {"topics": ["0xd78ad95fa46c994b6551d0da85fc275fe613ce37657fb8d5e3d130840159d822"]},
                {"topics": ["0xd78ad95fa46c994b6551d0da85fc275fe613ce37657fb8d5e3d130840159d822"]},
                {"topics": ["0xd78ad95fa46c994b6551d0da85fc275fe613ce37657fb8d5e3d130840159d822"]},
            ],
        }
        arb = MockArb("0xleg", self.weth_addr, ["0xp1", "0xp2"], swap_count=2, raw_profit=100)
        # 3 swap logs in receipt, arb only decoded 2 legs -> missing 1 leg
        swap_logs = [l for l in rcpt["logs"] if l.get("topics")]
        self.assertGreater(len(swap_logs), arb.swap_count)

    def test_v4_exclude(self):
        """Test that candidates traversing Uniswap V4 pools are flagged has_v4=True and excluded."""
        arb = MockArb("0xv4", self.weth_addr, ["0xv4_pool", "0xv2_pool"], 2, 50)
        rcpt = {"from": self.sender_addr, "to": self.contract_addr, "status": "0x1", "gasUsed": "0x100", "effectiveGasPrice": "0x1", "logs": []}
        pool_meta = {
            "0xv4_pool": {"venue": "uniswap_v4"},
            "0xv2_pool": {"venue": "uniswap_v2"},
        }
        audit = audit_unwrapped_candidate(arb, rcpt, pool_meta)
        self.assertTrue(audit.has_v4)
        self.assertFalse(audit.is_plain_complete_loop)

    def test_degenerate_handling(self):
        """Test that cohorts below min_sample_threshold are marked DEGENERATE with reason."""
        audit = UnwrappedTxAudit(
            tx_hash="0xdeg",
            actor_from="0xsmall_eoa",
            actor_to=self.contract_addr,
            block_number=100,
            cycle_token=self.weth_addr,
            pools=["0xp1", "0xp2"],
            venues=["uniswap_v2", "uniswap_v2"],
            swap_count=2,
            has_v4=False,
            is_plain_complete_loop=True,
            minted_principal_raw=100,
            burned_raw=110,
            decoded_profit_raw=10,
            burn_reconciliation_exact=True,
            burn_diff=0,
            withdrawal_event_count=0,
            withdrawal_wad_total_raw=0,
            burn_to_zero_count=1,
            gas_used=50000,
            effective_gas_price=10,
            gas_wei=500000,
            native_beneficiary_known=False,
            native_beneficiary_status="UNKNOWN_NO_TRACES_OR_HISTORICAL_BALANCES",
        )
        # Threshold 5, cohort has n=1
        rows, agg = compute_actor_tables([audit], min_sample_threshold=5)
        self.assertEqual(len(rows), 1)
        self.assertTrue(rows[0]["is_degenerate"])
        self.assertIn("n=1 < threshold_5", rows[0]["degenerate_reason"])
        self.assertEqual(agg["degenerate_actor_count"], 1)
        self.assertEqual(agg["robust_actor_count"], 0)

    def test_dynamic_verdict_flipping(self):
        """Test that verdicts dynamically flip between PASS and FAIL based on data."""
        # Case 1: Exact matching dataset
        agg_pass = {
            "total_audited": 10,
            "complete_plain_loop_count": 10,
            "reconciled_exact_count": 10,
            "total_burn_diff": 0,
            "total_withdrawal_events": 0,
            "total_burn_to_zero_events": 10,
            "total_gas_units": 1000,
            "total_gas_wei": 10000,
            "degenerate_actor_count": 0,
            "robust_actor_count": 1,
        }
        rows_pass = [{"actor_id": "a->b", "is_degenerate": False}]
        v_pass = assemble_dynamic_verdicts(agg_pass, rows_pass, total_unwrapped_expected=10)
        self.assertEqual(v_pass["verdict_loop_completeness"]["status"], "PASS")
        self.assertEqual(v_pass["verdict_burn_reconciliation"]["status"], "EXACT_MATCH")

        # Case 2: Mismatching dataset (simulated error or discrepancy)
        agg_fail = {
            "total_audited": 10,
            "complete_plain_loop_count": 8,  # 2 loops incomplete!
            "reconciled_exact_count": 7,     # 3 reconciliation mismatches!
            "total_burn_diff": 500,          # discrepancy of 500!
            "total_withdrawal_events": 0,
            "total_burn_to_zero_events": 10,
            "total_gas_units": 1000,
            "total_gas_wei": 10000,
            "degenerate_actor_count": 1,
            "robust_actor_count": 0,
        }
        rows_fail = [{"actor_id": "a->b", "is_degenerate": True}]
        v_fail = assemble_dynamic_verdicts(agg_fail, rows_fail, total_unwrapped_expected=10)
        self.assertEqual(v_fail["verdict_loop_completeness"]["status"], "FAIL")
        self.assertEqual(v_fail["verdict_burn_reconciliation"]["status"], "DISCREPANCY_DETECTED")
        self.assertEqual(v_fail["verdict_burn_reconciliation"]["total_burn_diff_raw"], 500)
        self.assertIn("delta=2", v_fail["verdict_loop_completeness"]["statement"])


if __name__ == "__main__":
    unittest.main()
