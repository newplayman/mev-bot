import hashlib
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from w3leg_g2_candidate_builder import POOL_RUNTIME_SHA256
from w3leg_g2_diagnostic import AMOUNTS, ROUTES, TARGET_POOLS, TouchWindowTracker, build_window_cases


def test_runtime_copy_matches_g1_pinned_hash():
    runtime = (Path(__file__).resolve().parents[2] / "config" / "ExactRingSim.runtime.hex").read_text().strip()
    assert hashlib.sha256(bytes.fromhex(runtime)).hexdigest() == "730dd7f19ab889543c29e6d23f189be85e6bb3f0c7a9ed5f47cbb5a2154fff15"
    assert len(POOL_RUNTIME_SHA256) == 64


def test_builds_four_unsigned_cases_with_pinned_pre_post_and_terminal():
    block_hash = "0x" + "a" * 64
    result = build_window_cases(123, block_hash, segment_id="seg-test")
    assert result["mode"] == "DIAGNOSTIC_COMPARE_ONLY"
    assert result["formal_candidate_qualified"] is False
    assert result["qualification"] == "UNKNOWN"
    assert result["case_count"] == 4
    assert {int(c["candidate"]["amount_in_weth"]) for c in result["cases"]} == set(AMOUNTS)
    assert {c["candidate"]["route_id"] for c in result["cases"]} == set(ROUTES)
    for case in result["cases"]:
        assert case["mode"] == "DIAGNOSTIC_COMPARE_ONLY"
        assert case["formal_candidate_qualified"] is False
        assert case["next_head_terminal"]["required_number"] == "0x7c"
        assert len(case["rpc_methods"]) == 6
        assert case["rpc_methods"][0]["method"] == "eth_getBlockByNumber"
        assert case["rpc_methods"][-1]["method"] == "eth_getBlockByNumber"
        assert sum(x["method"] == "eth_getCode" for x in case["rpc_methods"]) == 3
        call = next(x for x in case["rpc_methods"] if x["method"] == "eth_call")
        assert call["params"][0]["to"].endswith("4663")
        assert call["params"][2]["0x0bd7d308f8e1639fab988df18a8011f41eacad73"]["stateDiff"]


def test_touch_requires_pool_and_canonical_hash_then_dedupes_block():
    tracker = TouchWindowTracker()
    h = "0x" + "b" * 64
    p = sorted(TARGET_POOLS)[0]
    heads = {123: h}
    outside = {"address": "0x" + "f" * 40, "block_number": "0x7b", "block_hash": h}
    assert tracker.on_touch(outside, heads, "seg") is None
    bad = {"address": p, "block_number": "0x7b", "block_hash": "0x" + "c" * 64}
    assert tracker.on_touch(bad, heads, "seg") is None
    touch = {"address": p, "block_number": "0x7b", "block_hash": h, "mono_ns": 10}
    plan = tracker.on_touch(touch, heads, "seg")
    assert plan["case_count"] == 4
    assert tracker.on_touch(touch, heads, "seg") is None
    assert tracker.drop_counts["duplicate_touch"] == 1
    assert tracker.drop_counts["unmatched_pool"] == 1
    assert tracker.drop_counts["invalid_identity"] == 1


def test_terminal_and_late_case_are_explicit():
    tracker = TouchWindowTracker()
    h = "0x" + "d" * 64
    p = sorted(TARGET_POOLS)[0]
    tracker.on_touch({"address": p, "block_number": "0x64", "block_hash": h, "mono_ns": 100}, {100: h}, "seg")
    assert tracker.on_head(101, "0x" + "e" * 64, h, 200)
    row = tracker.record_case(case_id="c0", status="RPC_OK", gross_delta_wei="-1", completed_mono_ns=201, rpc_count=5)
    assert row["late"] is True
    assert row["formal_candidate_qualified"] is False
    closed = tracker.close_window(202)
    assert closed["mode"] == "DIAGNOSTIC_COMPARE_ONLY"
    assert closed["cases_observed"] == 1
    assert closed["late_count"] == 1
    assert closed["qualification"] == "UNKNOWN"


def test_no_forged_terminal_or_profit_default():
    tracker = TouchWindowTracker()
    h = "0x" + "1" * 64
    p = sorted(TARGET_POOLS)[0]
    tracker.on_touch({"address": p, "block_number": "0xc8", "block_hash": h}, {200: h}, "seg")
    tracker.record_case(case_id="c0", status="RPC_ERROR", gross_delta_wei=None, completed_mono_ns=500, rpc_count=2, error="fixture")
    closed = tracker.close_window(501)
    assert closed["next_head_terminal"] is None
    assert closed["cases"][0]["terminal_observed"] is False
    assert closed["cases"][0]["gross_delta_wei"] is None
    assert closed["qualification"] == "UNKNOWN"
