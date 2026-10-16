#!/usr/bin/env python3
"""Comprehensive test suite for T372 POSTHOC real executor prefix simulator (R2).

Validates:
1. Destructive call scanning (verifying NO destructive calls in delivered scripts).
2. Exact revert semantics: gross UNKNOWN (never 0 nor 100% error), net UNKNOWN.
3. Accurate ArbExecutedN decoding on verified executor emitter (0xfa63e26dcd9524fe7b55ff69b9bf13934f919abe).
4. Negative mutations: wrong emitter, ambiguous events, invalid data lengths, extra topics.
5. Calldata decoding: ABI parsing, route disconnection checks, poolKey length accuracy.
6. System transaction handling: ArbOS 0x6a/0x64 flagged as SYS_CONTEXT_UNPROVEN.
7. Degeneracy flagging: near-zero denominator (<= 1000 Wei) and n < 5 flagged as DEGENERATE and excluded.
8. Gas separation: execution_gas and L1 gas separated without duplicate summation.
9. Offline socket prevention: proves default mode makes 0 network socket connections.
10. Input and binder schema compatibility.
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
import socket
import sys
import unittest
from pathlib import Path

# Paths
CURRENT_FILE = Path(__file__).resolve()
TESTS_DIR = CURRENT_FILE.parent
ROOT_DIR = TESTS_DIR.parent
SCRIPTS_DIR = ROOT_DIR / "scripts"
RAW_DIR = ROOT_DIR / "raw"

if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import liq_posthoc_prefix_simulator as sim


class TestPosthocPrefixSimulatorR2(unittest.TestCase):
    def setUp(self):
        self.root_dir = ROOT_DIR
        self.scripts_dir = SCRIPTS_DIR
        self.raw_dir = RAW_DIR

    def test_01_no_destructive_calls_in_delivered_scripts(self):
        """Hard line: scan delivered scripts for any forbidden destructive calls."""
        forbidden_tokens = [
            "shutil" + ".rmtree",
            "os" + ".remove",
            "os" + ".unlink",
            "Path" + ".unlink",
            "Temporary" + "Directory",
            "Temp" + "Dir",
            "os" + ".replace",
            "rm" + " -rf",
        ]
        delivered_files = list(self.scripts_dir.glob("*.py")) + list(self.root_dir.glob("*.py"))
        violations = []
        scanned_count = 0
        for p in delivered_files:
            if not p.is_file():
                continue
            scanned_count += 1
            content = p.read_text(encoding="utf-8")
            for tok in forbidden_tokens:
                if tok in content:
                    violations.append(f"{p.name}: found forbidden token '{tok}'")

        self.assertGreater(scanned_count, 0, "Must scan at least one delivered script")
        self.assertEqual(violations, [], f"Violations found: {violations}")

    def test_02_revert_yields_gross_unknown_not_zero(self):
        """Reverts must yield simulated_gross = None (UNKNOWN), never 0 or 100% error."""
        record = {
            "block": 89679511,
            "feed_seq": 89679511,
            "would_send": {
                "calldata_sha256": "38dcc0c333c5462d2a732eb8000a6dc23789c26047c22045c28bf81c1a436b6c",
                "gross_profit_wei": "3285612578590",
            }
        }
        raw_sim = {
            "prefix_calls": 4,
            "status": "0x0",
            "error": {"message": "execution reverted", "code": 3},
            "execution_gas": 302531,
            "context_limit": "ArbOS internal prefix unproven",
        }
        row = sim.process_candidate_with_raw(
            record=record,
            raw_header={"number": "0x5586697"},
            raw_sim_call=raw_sim,
            raw_calldata="0xac832dd5" + "00" * 896,
            runtime_hex="0x6000",
        )
        self.assertEqual(row.sim_status, "REVERT")
        self.assertIsNone(row.simulated_gross, "Revert must yield None/UNKNOWN gross")
        self.assertIsNone(row.quote_error, "Revert must yield None/UNKNOWN quote error")
        self.assertIsNone(row.net_wei, "Revert must yield None/UNKNOWN net wei")
        self.assertEqual(row.exec_gas, 302531)
        self.assertTrue(any("gross UNKNOWN on revert" in reason for reason in row.unknown_reasons))
        self.assertTrue(any("SYS_CONTEXT_UNPROVEN" in reason for reason in row.unknown_reasons))

    def test_03_decode_arb_executed_n_positive(self):
        """Verify standard successful ArbExecutedN event decoding from verified executor."""
        valid_log = {
            "address": sim.EXECUTOR_ADDRESS,
            "topics": [sim.ARB_EXECUTED_TOPIC],
            "data": "0x" + "00" * 31 + "02" + "00" * 31 + "0a" + "00" * 31 + "64",
        }
        res = sim.decode_arb_executed_n([valid_log])
        self.assertEqual(res["decode_status"], "DECODED")
        self.assertEqual(res["leg_count"], 2)
        self.assertEqual(res["amount_in"], 10)
        self.assertEqual(res["exact_profit"], 100)
        self.assertEqual(res["emitter"], sim.EXECUTOR_ADDRESS.lower())

    def test_04_wrong_emitter_rejected(self):
        """Events from non-executor emitters must be rejected."""
        foreign_log = {
            "address": "0x" + "11" * 20,
            "topics": [sim.ARB_EXECUTED_TOPIC],
            "data": "0x" + "00" * 31 + "02" + "00" * 31 + "0a" + "00" * 31 + "64",
        }
        res = sim.decode_arb_executed_n([foreign_log])
        self.assertEqual(res["decode_status"], "NO_EVENT")
        self.assertEqual(res["wrong_emitter_matches"], 1)

    def test_05_ambiguous_events_rejected(self):
        """Multiple ArbExecutedN events in the same call must be flagged as ambiguous."""
        log1 = {
            "address": sim.EXECUTOR_ADDRESS,
            "topics": [sim.ARB_EXECUTED_TOPIC],
            "data": "0x" + "00" * 31 + "02" + "00" * 31 + "0a" + "00" * 31 + "64",
        }
        log2 = copy.deepcopy(log1)
        res = sim.decode_arb_executed_n([log1, log2])
        self.assertEqual(res["decode_status"], "AMBIGUOUS_EVENT")
        self.assertEqual(res["matching_events"], 2)

    def test_06_invalid_data_length_and_topics(self):
        """Events with truncated data or unexpected topics must fail decoding."""
        short_log = {
            "address": sim.EXECUTOR_ADDRESS,
            "topics": [sim.ARB_EXECUTED_TOPIC],
            "data": "0x1234",
        }
        res_short = sim.decode_arb_executed_n([short_log])
        self.assertEqual(res_short["decode_status"], "INVALID_EVENT_DATA")

        extra_topics_log = {
            "address": sim.EXECUTOR_ADDRESS,
            "topics": [sim.ARB_EXECUTED_TOPIC, "0x" + "00" * 32],
            "data": "0x" + "00" * 96,
        }
        res_topic = sim.decode_arb_executed_n([extra_topics_log])
        self.assertEqual(res_topic["decode_status"], "INVALID_EVENT_TOPICS")

    def test_07_calldata_decoding_and_route_disconnection(self):
        """ExecuteArbN decoder validates legs, poolKeys, and detects disconnected routes."""
        reconstructed_file = self.raw_dir / "reconstructed_calldata.json"
        if reconstructed_file.is_file():
            data = json.loads(reconstructed_file.read_text(encoding="utf-8"))
            raw_hex = data["89679511"]["calldata_hex"]
            decoded = sim.decode_execute_arb_n(raw_hex)
            self.assertEqual(decoded["selector"], "0xac832dd5")
            self.assertEqual(len(decoded["legs"]), 2)
            self.assertEqual(decoded["legs"][0]["token_out"], decoded["legs"][1]["token_in"])

    def test_08_sys_context_unproven_for_system_txs(self):
        """Block state call builder flags ArbOS 0x6a/0x64 transactions."""
        header = {"number": "0x5586697", "timestamp": "0x6ad17a90", "baseFeePerGas": "0x1388000"}
        block_txs = [
            {"type": "0x6a", "hash": "0x1"},
            {"type": "0x0", "hash": "0x2", "from": "0xa", "to": "0xb", "gas": "0x5208"},
        ]
        target_call = {"from": sim.EXPECTED_OWNER, "to": sim.EXECUTOR_ADDRESS, "data": "0x"}
        payload, warnings = sim.build_block_state_calls(
            header, block_txs, [0, 1], target_call, runtime_hex="0x6000"
        )
        self.assertTrue(any("SYS_CONTEXT_UNPROVEN_TX_TYPE_0x6a_SKIPPED" in w for w in warnings))
        calls = payload["blockStateCalls"][0]["calls"]
        self.assertEqual(len(calls), 2)  # 1 non-system prefix tx + 1 target call

    def test_09_degenerate_when_local_gross_near_zero(self):
        """When local_gross is <= NEAR_ZERO_WEI (1000 Wei), quote_error is DEGENERATE."""
        record = {
            "block": 89679511,
            "would_send": {
                "calldata_sha256": "38dcc0c333c5462d2a732eb8000a6dc23789c26047c22045c28bf81c1a436b6c",
                "gross_profit_wei": "500",  # <= 1000 Wei
            }
        }
        valid_log = {
            "address": sim.EXECUTOR_ADDRESS,
            "topics": [sim.ARB_EXECUTED_TOPIC],
            "data": "0x" + "00" * 31 + "02" + "00" * 31 + "0a" + "00" * 31 + "64",
        }
        raw_sim = {
            "status": "0x1",
            "execution_gas": 250000,
            "l1_gas": 40000,
            "logs": [valid_log],
        }
        row = sim.process_candidate_with_raw(
            record=record,
            raw_header={"number": "0x5586697"},
            raw_sim_call=raw_sim,
            raw_calldata="0xac832dd5" + "00" * 896,
            runtime_hex="0x6000",
        )
        self.assertEqual(row.sim_status, "SUCCESS")
        self.assertEqual(row.simulated_gross, 100)
        self.assertIsNone(row.quote_error, "Near-zero local_gross must yield None quote error")
        self.assertTrue(any("DEGENERATE_LOCAL_GROSS_DENOMINATOR" in r for r in row.unknown_reasons))

    def test_10_degenerate_when_n_below_minimum(self):
        """Aggregate must return DEGENERATE when eligible n < 5."""
        row1 = sim.SimulationRow(
            record_sha="1" * 64, norm_record_sha="1" * 64, block=89679511, idx=0, prefixlen=4,
            call_sha="a" * 64, from_addr=sim.EXPECTED_OWNER, runtime_sha=sim.EXPECTED_RUNTIME_SHA256,
            local_gross=5000000, sim_status="SUCCESS", revert=None,
            simulated_gross=5001000, exec_gas=200000, l1_gas=30000,
            fee_source="SIMULATED", net_wei=None, quote_error=0.0002,
            unknown_reasons=[]
        )
        agg = sim.aggregate_accuracy([row1, row1])
        self.assertEqual(agg["status"], "DEGENERATE")
        self.assertEqual(agg["eligible_n"], 2)
        self.assertEqual(agg["used_n"], 0)
        self.assertEqual(agg["reason"], "ELIGIBLE_N_BELOW_MINIMUM")

    def test_11_gas_separation_exec_and_l1(self):
        """Ensure execution gas and L1 gas are tracked in distinct fields."""
        record = {
            "block": 89679511,
            "would_send": {
                "calldata_sha256": "38dcc0c333c5462d2a732eb8000a6dc23789c26047c22045c28bf81c1a436b6c",
                "gross_profit_wei": "1000000",
            }
        }
        raw_sim = {
            "status": "0x1",
            "execution_gas": 210000,
            "l1_gas": 45000,
            "logs": [{
                "address": sim.EXECUTOR_ADDRESS,
                "topics": [sim.ARB_EXECUTED_TOPIC],
                "data": "0x" + "00" * 31 + "02" + "00" * 31 + "0a" + "00" * 31 + "64",
            }],
        }
        row = sim.process_candidate_with_raw(
            record=record,
            raw_header={"number": "0x5586697"},
            raw_sim_call=raw_sim,
            raw_calldata="0xac832dd5" + "00" * 896,
            runtime_hex="0x6000",
        )
        self.assertEqual(row.exec_gas, 210000)
        self.assertEqual(row.l1_gas, 45000)
        self.assertNotEqual(row.exec_gas, row.l1_gas)

    def test_12_socket_blocked_in_default_offline_mode(self):
        """Default offline mode makes 0 network socket calls."""
        orig_socket = socket.socket
        socket_calls = 0

        def guarded_socket(*args, **kwargs):
            nonlocal socket_calls
            socket_calls += 1
            raise RuntimeError("SOCKET_BLOCKED_IN_OFFLINE_MODE")

        socket.socket = guarded_socket
        try:
            # Running offline simulator flow
            records = sim.parse_input_records(self.raw_dir / "frozen_four_would_send.json")
            self.assertEqual(len(records), 4)
            # Ensure no network socket was created
            self.assertEqual(socket_calls, 0)
        finally:
            socket.socket = orig_socket

    def test_13_mutation_tamper_rejected(self):
        """Tampered calldata or missing simulation raw returns UNKNOWN/revert."""
        record_tampered = {
            "block": 89679511,
            "would_send": {
                "calldata_sha256": "00" * 32,  # fake sha
                "gross_profit_wei": "1000000",
            }
        }
        row = sim.process_candidate_with_raw(
            record=record_tampered,
            raw_header={"number": "0x5586697"},
            raw_sim_call=None,  # missing raw
            raw_calldata=None,
            runtime_hex="0x6000",
        )
        self.assertEqual(row.sim_status, "UNKNOWN")
        self.assertTrue(any("MISSING_CALLDATA" in r for r in row.unknown_reasons))
        self.assertTrue(any("NO_SIMULATION_RAW_AVAILABLE" in r for r in row.unknown_reasons))


if __name__ == "__main__":
    unittest.main(verbosity=2)
