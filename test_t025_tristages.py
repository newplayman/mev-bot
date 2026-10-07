"""Unit tests for T025 Tri-Stages Census Tool.

Ensures correct handling of:
- Blank lines and malformed JSON
- Trailing partial lines
- Missing optional fields
- Enum states and reason classification
- Repeated cycles and concentration calculation
- Dynamic verdict assembly (flipping based on criteria)
- Degenerate denominator and small sample size markings
- Retention of fixtures (no unlink/rmdir/rmtree).
"""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path

from tools.chain_census.t025_tristages import (
    classify_incomplete_reason,
    compute_file_sha256,
    extract_missing_pool,
    parse_jsonl_line,
    run_census,
    write_census_outputs,
)


class TestT025Tristages(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        # Create persistent external temp directory for fixtures
        cls.fixture_dir = Path(tempfile.mkdtemp(prefix="t025_fixtures_"))

    def _write_fixture(self, name: str, data: bytes) -> Path:
        p = self.fixture_dir / name
        p.write_bytes(data)
        return p

    def test_parse_jsonl_line_blank_and_empty(self) -> None:
        res1 = parse_jsonl_line(b"")
        self.assertIsNone(res1.valid_record)
        self.assertFalse(res1.is_malformed)
        self.assertFalse(res1.is_partial_trailing)

        res2 = parse_jsonl_line(b"   \n   \t  ")
        self.assertIsNone(res2.valid_record)
        self.assertFalse(res2.is_malformed)

    def test_parse_jsonl_line_valid(self) -> None:
        line = b'{"block": 100, "state_complete": true, "gross_raw": "100"}\n'
        res = parse_jsonl_line(line)
        self.assertIsNotNone(res.valid_record)
        self.assertEqual(res.valid_record["block"], 100)
        self.assertFalse(res.is_malformed)

    def test_parse_jsonl_line_malformed(self) -> None:
        line = b'{"block": 100, "state_complete": true'  # truncated
        res = parse_jsonl_line(line)
        self.assertIsNone(res.valid_record)
        self.assertTrue(res.is_malformed)
        self.assertTrue(res.is_partial_trailing)

    def test_classify_incomplete_reason(self) -> None:
        r1 = 'LOCAL_STATE_NOT_INITIALIZED: TICKSPACING_CALL_FAILED: {"code":-32000,"message":"historical state abc is not available"}'
        spec1, root1 = classify_incomplete_reason(r1)
        self.assertEqual(spec1, "TICKSPACING_CALL_FAILED")
        self.assertEqual(root1, "RPC_HISTORICAL_ARCHIVE_STATE_UNAVAILABLE")

        r2 = "MISSING_POOL_STATE: 0x1dc1ff0e15f95ebbe6f065b2bd08865cb5f8872c"
        spec2, root2 = classify_incomplete_reason(r2)
        self.assertEqual(spec2, "MISSING_POOL_STATE")
        self.assertEqual(root2, "LOCAL_POOL_METADATA_OR_STATE_ABSENT")
        self.assertEqual(extract_missing_pool(r2), "0x1dc1ff0e15f95ebbe6f065b2bd08865cb5f8872c")

        r3 = "MISSING_LOCAL_MARKET_REFERENCE"
        spec3, root3 = classify_incomplete_reason(r3)
        self.assertEqual(spec3, "MISSING_LOCAL_MARKET_REFERENCE")
        self.assertEqual(root3, "LOCAL_MARKET_REFERENCE_PRICE_ABSENT")

        r4 = "LOCAL_STATE_NOT_INITIALIZED: SLOT0_CALL_FAILED: MULTICALL_SUBCALL_FAILED"
        spec4, root4 = classify_incomplete_reason(r4)
        self.assertEqual(spec4, "SLOT0_CALL_FAILED")
        self.assertEqual(root4, "RPC_MULTICALL_SUBCALL_FAILED")

    def test_trailing_partial_handling_in_run_census(self) -> None:
        valid_row = json.dumps({"block": 100, "block_ts": 1000.0, "state_complete": False, "state_incomplete_reason": "MISSING_LOCAL_MARKET_REFERENCE"}) + "\n"
        partial_row = '{"block": 101, "block_ts": 1001.0, "state_comp'  # No newline, incomplete
        p = self._write_fixture("test_trailing.jsonl", (valid_row + partial_row).encode("utf-8"))

        res = run_census(p)
        audit = res["schema_audit"]
        self.assertEqual(audit["valid_records_count"], 1)
        self.assertTrue(audit["trailing_partial_detected"])
        self.assertGreater(audit["trailing_partial_bytes"], 0)

    def test_missing_optional_fields_resilience(self) -> None:
        # Records with missing optional fields like gross_usd, net_usd, legs_out
        rows = [
            {"block": 100, "state_complete": True, "gross_raw": "50"},
            {"block": 101, "state_complete": False},  # no reason, no gross
        ]
        data = "\n".join(json.dumps(r) for r in rows) + "\n"
        p = self._write_fixture("test_missing_optional.jsonl", data.encode("utf-8"))

        res = run_census(p)
        self.assertEqual(res["schema_audit"]["valid_records_count"], 2)
        self.assertEqual(res["stage_metrics"]["state_complete_count"], 1)
        self.assertEqual(res["stage_metrics"]["state_incomplete_count"], 1)
        self.assertEqual(res["stage_metrics"]["gross_raw_positive_count"], 1)

    def test_dynamic_verdict_flipping_logic(self) -> None:
        # 1. Zero positive quotes
        r_zero = [
            {"block": 1, "state_complete": True, "gross_raw": "-1", "gross_usd": -0.01, "net_usd": -0.05},
            {"block": 1, "state_complete": False, "state_incomplete_reason": "MISSING_LOCAL_MARKET_REFERENCE"},
        ]
        p_zero = self._write_fixture("test_zero.jsonl", ("\n".join(json.dumps(r) for r in r_zero) + "\n").encode("utf-8"))
        res_zero = run_census(p_zero)
        self.assertEqual(res_zero["verdict_code"], "ZERO_POSITIVE_GROSS_OR_NET_QUOTES")

        # 2. Positive gross but negative net
        r_gross = [
            {"block": 1, "state_complete": True, "gross_raw": "1000", "gross_usd": 0.05, "net_usd": -0.01},
        ]
        p_gross = self._write_fixture("test_gross.jsonl", ("\n".join(json.dumps(r) for r in r_gross) + "\n").encode("utf-8"))
        res_gross = run_census(p_gross)
        self.assertEqual(res_gross["verdict_code"], "POSITIVE_GROSS_ONLY_NEGATIVE_NET_AFTER_GAS")

        # 3. Positive net profit
        r_net = [
            {"block": 1, "state_complete": True, "gross_raw": "10000", "gross_usd": 0.50, "net_usd": 0.25},
        ]
        p_net = self._write_fixture("test_net.jsonl", ("\n".join(json.dumps(r) for r in r_net) + "\n").encode("utf-8"))
        res_net = run_census(p_net)
        self.assertEqual(res_net["verdict_code"], "POSITIVE_NET_PROFIT_OPPORTUNITIES_IDENTIFIED")

    def test_degenerate_sample_size_flag(self) -> None:
        # 5 positive items (< 30) should be marked DEGENERATE
        rows = [{"block": i, "state_complete": True, "gross_raw": "1", "gross_usd": 0.01, "net_usd": -0.01} for i in range(5)]
        p = self._write_fixture("test_degenerate.jsonl", ("\n".join(json.dumps(r) for r in rows) + "\n").encode("utf-8"))
        res = run_census(p)
        self.assertEqual(res["stage_metrics"]["gross_raw_positive_status"], "DEGENERATE")
        self.assertEqual(res["stage_metrics"]["net_usd_positive_status"], "ZERO_EVENTS")

    def test_concentration_and_duplicate_cycles(self) -> None:
        cycle1 = {"pools": ["0x1", "0x2", "0x3"], "tokens": ["0xa", "0xb", "0xc", "0xa"], "zero_for_one": [True, False, True]}
        cycle2 = {"pools": ["0x4", "0x5", "0x6"], "tokens": ["0xd", "0xe", "0xf", "0xd"], "zero_for_one": [False, True, False]}
        rows = [
            {"block": 100, "cycle": cycle1, "state_complete": False, "state_incomplete_reason": "MISSING_LOCAL_MARKET_REFERENCE"},
            {"block": 100, "cycle": cycle1, "state_complete": False, "state_incomplete_reason": "MISSING_LOCAL_MARKET_REFERENCE"},
            {"block": 101, "cycle": cycle1, "state_complete": False, "state_incomplete_reason": "MISSING_LOCAL_MARKET_REFERENCE"},
            {"block": 102, "cycle": cycle2, "state_complete": False, "state_incomplete_reason": "MISSING_LOCAL_MARKET_REFERENCE"},
        ]
        p = self._write_fixture("test_repeats.jsonl", ("\n".join(json.dumps(r) for r in rows) + "\n").encode("utf-8"))
        res = run_census(p)
        conc = res["concentration"]
        self.assertEqual(conc["total_records"], 4)
        self.assertEqual(conc["distinct_cycles"], 2)
        self.assertEqual(conc["cycle_repeat_ratio"], 2.0)
        self.assertEqual(conc["top_repeated_cycles"][0]["occurrences"], 3)

    def test_metrics_reconciliation(self) -> None:
        rows = [{"block": 100, "state_complete": False, "state_incomplete_reason": "MISSING_LOCAL_MARKET_REFERENCE"} for _ in range(10)]
        p_jsonl = self._write_fixture("test_recon.jsonl", ("\n".join(json.dumps(r) for r in rows) + "\n").encode("utf-8"))

        mock_metrics = {
            "tri": {
                "total_decisions_produced": 10,
                "cycles_enumerated": 15,
                "state_incomplete_count": 10,
                "quotes_evaluated": 0,
            }
        }
        p_metrics = self._write_fixture("test_recon_metrics.json", json.dumps(mock_metrics).encode("utf-8"))

        res = run_census(p_jsonl, p_metrics)
        recon = res["metric_reconciliation"]
        self.assertIsNotNone(recon)
        self.assertTrue(recon["decisions_count_match"])
        self.assertEqual(recon["decisions_count_diff"], 0)
        self.assertTrue(recon["state_incomplete_count_match"])
        self.assertEqual(recon["state_incomplete_count_diff"], 0)
        self.assertEqual(recon["cycles_enumerated_vs_records_diff"], -5)

    def test_full_real_data_execution_if_present(self) -> None:
        real_jsonl = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T025_run4_tri_decisions.jsonl")
        real_metrics = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T018_run4_final_metrics.json")
        if not real_jsonl.exists():
            self.skipTest("Real JSONL file not found in environment")

        res = run_census(real_jsonl, real_metrics if real_metrics.exists() else None)
        self.assertEqual(res["schema_audit"]["valid_records_count"], 56354)
        self.assertEqual(res["stage_metrics"]["state_incomplete_count"], 55210)
        self.assertEqual(res["stage_metrics"]["state_complete_count"], 1144)
        self.assertEqual(res["stage_metrics"]["net_usd_positive_count"], 0)
        self.assertEqual(res["verdict_code"], "POSITIVE_GROSS_ONLY_NEGATIVE_NET_AFTER_GAS")


if __name__ == "__main__":
    unittest.main()
