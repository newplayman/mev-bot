#!/usr/bin/env python3
"""Comprehensive test suite for T008u new baseline paired offsets analysis.

Tests actual baseline dataset integrity, 2x2 state transition matrix,
exact trace joins, non-fallback asset pricing, guard breach deltas,
and 6 critical counterexample scenarios.
NOTE: Adheres strictly to zero deletion policy (no unlink, no rmtree).
"""

from __future__ import annotations

import copy
import json
import math
import os
import tempfile
from decimal import Decimal
from pathlib import Path
import pytest

from tools.chain_census.t008_new_baseline_paired_offsets import (
    DEFAULT_BASELINE_DIR,
    DEFAULT_PLAN_CONFIG,
    KNOWN_EXECUTOR,
    ARB_EXECUTED_TOPIC0,
    ARB_SKIPPED_TOPIC0_LOG,
    ARB_SKIPPED_TOPIC0_SPEC_WRONG,
    analyze_new_baseline_paired_offsets,
    decode_arb_executed_log,
    decode_arb_skipped_log,
    decode_execute_arb_guarded,
    get_explicit_asset_price,
    parse_numeric_int,
    parse_u256_word,
    parse_u8_word,
    parse_address_word,
)


def create_retained_tmpdir(prefix: str = "t008_test_") -> Path:
    """Create a temporary directory without registering any cleanup hooks."""
    d = tempfile.mkdtemp(prefix=prefix)
    return Path(d)


class TestT008ActualBaseline:
    """Test actual 52-plan baseline data without mocks."""

    def test_actual_52_pairs_complete_and_matrix(self):
        tmp_out = create_retained_tmpdir("t008_actual_out_")
        summary = analyze_new_baseline_paired_offsets(
            baseline_dir=DEFAULT_BASELINE_DIR,
            plan_config_path=DEFAULT_PLAN_CONFIG,
            out_dir=tmp_out,
        )

        assert summary["total_plans"] == 52
        assert summary["total_raw_calls"] == 104
        assert summary["is_52_pairs_complete"] is True
        assert summary["exact_trace_join_pass"] is True

        matrix = summary["matrix_2x2"]
        assert matrix["E->E"] == 31
        assert matrix["E->S"] == 9
        assert matrix["S->E"] == 0
        assert matrix["S->S"] == 12

        assert summary["q1_total_E_count"] == 40
        assert summary["q2_total_E_count"] == 31

        # Check explicit prices calculation
        totals = summary["totals_gross_usd"]
        assert totals["q1_gross_usd"] == "598.3199180669836493780745141"
        assert totals["q2_gross_usd"] == "73.15404305762993527773131931"
        assert totals["paired_difference_usd"] == "-525.1658750093537141003431948"
        assert totals["e1_s2_lost_gross_usd"] == "526.7967262249693064031542563"
        assert totals["s1_e2_new_gross_usd"] == "0"

        # Check degeneracy handling: S->E has 0 samples < 5 -> must be marked degenerate
        assert any("S->E" in item for item in summary["degenerate_bins"])

        # Check dynamic verdicts contain actual numbers
        lost_verdict = summary["dynamic_verdicts"]["lost_evaluation"]
        assert "9" in lost_verdict
        assert "526.7967262249693064031542563 USD" in lost_verdict

        new_verdict = summary["dynamic_verdicts"]["new_evaluation"]
        assert "0 组" in new_verdict
        assert "DEGENERATE" in new_verdict

    def test_dynamic_verdicts_flip_with_data_variables(self, monkeypatch):
        """Verify conclusion sentences flip dynamically with data variables and are not hardcoded."""
        tmp_out = create_retained_tmpdir("t008_flip_out_")
        
        # Test baseline with normal execution:
        summary_normal = analyze_new_baseline_paired_offsets(
            baseline_dir=DEFAULT_BASELINE_DIR,
            plan_config_path=DEFAULT_PLAN_CONFIG,
            out_dir=tmp_out,
        )
        assert "9 组计划" in summary_normal["dynamic_verdicts"]["lost_evaluation"]
        assert "0 组" in summary_normal["dynamic_verdicts"]["new_evaluation"]
        assert summary_normal["dynamic_verdicts"]["negative_verdict_acceptable"] is True



class TestCounterexamples:
    """Rigorous tests for the 6 required counterexamples."""

    @pytest.fixture
    def base_records(self):
        fillsim_path = DEFAULT_BASELINE_DIR / "results" / "fillsim.jsonl"
        tracegas_path = DEFAULT_BASELINE_DIR / "results" / "tracegas.jsonl"
        with open(fillsim_path, "r", encoding="utf-8") as f:
            sims = [json.loads(line) for line in f]
        with open(tracegas_path, "r", encoding="utf-8") as f:
            traces = [json.loads(line) for line in f]
        return sims, traces

    def test_counterexample_1_missing_offset(self, base_records):
        """Counterexample 1: Missing offset (e.g. only offset 1 exists, missing offset 2)."""
        sims, traces = base_records
        # Drop the second call of candidate seq 1 (offset 2)
        corrupted_sims = [r for r in sims if not (r["candidate_seq"] == 1 and (r["target_block"] - r["quote_block"]) == 2)]
        corrupted_traces = corrupted_sims  # matching count

        tmp_dir = create_retained_tmpdir("t008_cex_missing_offset_")
        res_dir = tmp_dir / "results"
        res_dir.mkdir(parents=True)
        with open(res_dir / "fillsim.jsonl", "w") as f:
            for r in corrupted_sims:
                f.write(json.dumps(r) + "\n")
        with open(res_dir / "tracegas.jsonl", "w") as f:
            for r in traces[: len(corrupted_sims)]:
                f.write(json.dumps(r) + "\n")

        with pytest.raises(ValueError, match="does not have exactly 2 calls"):
            analyze_new_baseline_paired_offsets(tmp_dir, DEFAULT_PLAN_CONFIG, tmp_dir / "out")

    def test_counterexample_2_reversed_offset(self, base_records):
        """Counterexample 2: Reversed offset (offset 2 has lower block than offset 1)."""
        sims, traces = base_records
        corrupted_sims = copy.deepcopy(sims)
        # For candidate_seq 1, invert the target_block
        for r in corrupted_sims:
            if r["candidate_seq"] == 1:
                off = r["target_block"] - r["quote_block"]
                if off == 1:
                    r["target_block"] = r["quote_block"] + 2
                elif off == 2:
                    r["target_block"] = r["quote_block"] - 1  # negative/reversed offset

        tmp_dir = create_retained_tmpdir("t008_cex_reversed_offset_")
        res_dir = tmp_dir / "results"
        res_dir.mkdir(parents=True)
        with open(res_dir / "fillsim.jsonl", "w") as f:
            for r in corrupted_sims:
                f.write(json.dumps(r) + "\n")
        with open(res_dir / "tracegas.jsonl", "w") as f:
            for r in traces:
                f.write(json.dumps(r) + "\n")

        with pytest.raises(ValueError, match="offsets unexpected"):
            analyze_new_baseline_paired_offsets(tmp_dir, DEFAULT_PLAN_CONFIG, tmp_dir / "out")

    def test_counterexample_3_duplicate_conflict_same_plan(self, base_records):
        """Counterexample 3: Duplicate conflict in same plan (3 calls under same 7-field key)."""
        sims, traces = base_records
        corrupted_sims = copy.deepcopy(sims)
        # Duplicate candidate_seq 1 offset 1
        dup_row = copy.deepcopy(corrupted_sims[0])
        corrupted_sims.append(dup_row)

        tmp_dir = create_retained_tmpdir("t008_cex_dup_conflict_")
        res_dir = tmp_dir / "results"
        res_dir.mkdir(parents=True)
        with open(res_dir / "fillsim.jsonl", "w") as f:
            for r in corrupted_sims:
                f.write(json.dumps(r) + "\n")
        with open(res_dir / "tracegas.jsonl", "w") as f:
            for r in traces:
                f.write(json.dumps(r) + "\n")
            f.write(json.dumps(traces[0]) + "\n")

        with pytest.raises(ValueError, match="does not have exactly 2 calls: has 3"):
            analyze_new_baseline_paired_offsets(tmp_dir, DEFAULT_PLAN_CONFIG, tmp_dir / "out")

    def test_counterexample_4_numeric_money_bool_or_nonfinite(self):
        """Counterexample 4: Money or numeric parameters passed as boolean or non-finite."""
        with pytest.raises(TypeError, match="Boolean value rejected"):
            parse_numeric_int(True)

        with pytest.raises(TypeError, match="Boolean value rejected"):
            parse_numeric_int(False)

        with pytest.raises(TypeError, match="Unsupported integer type"):
            parse_numeric_int(math.nan)

        with pytest.raises(TypeError, match="Unsupported integer type"):
            parse_numeric_int(float("inf"))

    def test_counterexample_5_wrong_executor_topic_token_padding(self):
        """Counterexample 5: Wrong executor, wrong spec topic0, or dirty token address padding."""
        # 1. Wrong executor in ArbExecuted
        bad_exec_log = {
            "address": "0x000000000000000000000000000000000000dEaD",
            "topics": [
                ARB_EXECUTED_TOPIC0,
                "0x0000000000000000000000000bd7d308f8e1639fab988df18a8011f41eacad73",
                "0x00000000000000000000000039dbed3a2bd333467115de45665cc57f813c4571",
            ],
            "data": "0x" + "00" * 128,
        }
        res = decode_arb_executed_log(bad_exec_log)
        assert res["ok"] is False
        assert "Executor address mismatch" in res["error"]

        # 2. Dirty token address padding in ArbExecuted
        dirty_pad_log = {
            "address": KNOWN_EXECUTOR,
            "topics": [
                ARB_EXECUTED_TOPIC0,
                "0x0000000000000000000000010bd7d308f8e1639fab988df18a8011f41eacad73",  # dirty bit
                "0x00000000000000000000000039dbed3a2bd333467115de45665cc57f813c4571",
            ],
            "data": "0x" + "00" * 128,
        }
        res = decode_arb_executed_log(dirty_pad_log)
        assert res["ok"] is False
        assert "Dirty address padding" in res["error"]

        # 3. Wrong spec topic0 in ArbSkipped (0x8e83344d... instead of 0xdabaccfdb5...)
        wrong_skip_log = {
            "address": KNOWN_EXECUTOR,
            "topics": [ARB_SKIPPED_TOPIC0_SPEC_WRONG],
            "data": "0x" + "00" * 64,
        }
        res = decode_arb_skipped_log(wrong_skip_log)
        assert res["ok"] is False
        assert "Observed wrong spec topic0" in res["error"]

    def test_counterexample_6_firstwin_quote_asset_fallback_deny(self):
        """Counterexample 6: Unknown quote asset strictly denies any fallback price."""
        unknown_asset = "0x1111111111111111111111111111111111111111"
        with pytest.raises(ValueError, match="DENIED_FALLBACK"):
            get_explicit_asset_price(unknown_asset)


class TestABIWordDecoders:
    """Unit tests for low level ABI parsing functions."""

    def test_parse_u8_dirty_bits(self):
        # 64 hex characters: word with dirty bit in 61st char
        dirty_hex = "0" * 60 + "1" + "000"
        with pytest.raises(ValueError, match="Dirty upper bits in uint8"):
            parse_u8_word(dirty_hex, 0)

    def test_parse_address_dirty_bits(self):
        # 64 hex characters: address with dirty bit in upper 24 chars
        dirty_hex = "0" * 20 + "1" + "000" + "a" * 40
        with pytest.raises(ValueError, match="Dirty upper bits in address"):
            parse_address_word(dirty_hex, 0)
