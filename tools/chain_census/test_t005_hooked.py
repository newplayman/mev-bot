#!/usr/bin/env python3
"""
tools/chain_census/test_t005_hooked.py: Tests for T005 Hooked Offline Streaming Analyzer.

Strictly follows:
- No shutil.rmtree, no os.unlink, no rm, no fixture deletion.
- Meaningful negative mutation-suitable cases.
- Validates missing gas, unknown hook, overlap non-additivity, top5 tail flip, duplicate tx exclusion, and degeneracy.
- Proves verdict flips dynamically with data with zero hardcoded narrative sentences.
"""

import json
import os
import pytest

from tools.chain_census.t005_hooked import (
    HookedStreamingAnalyzer,
    TransactionRecord,
    check_degeneracy,
    compute_concentration,
    run_pipeline,
)


def make_record(
    tx_hash: str,
    segment: str = "seg1",
    status: str = "CONFIRMED",
    gross: float = 10.0,
    gas: float = 0.5,
    net: float = 9.5,
    touches_hooked: bool = False,
    pool_details=None,
    pools=None,
    invoker_from: str = "0x1111111111111111111111111111111111111111",
) -> TransactionRecord:
    return TransactionRecord(
        segment=segment,
        tx_hash=tx_hash,
        block_number=1000,
        transaction_index=1,
        invoker_from=invoker_from,
        invoker_to="0x2222222222222222222222222222222222222222",
        swap_count=2,
        pools=pools or ["0xpool1"],
        tokens=["0xtoken0", "0xtoken1"],
        cycle_token="0xtoken0",
        validation_status=status,
        confirmed_gross_usd=gross,
        gas_usd=gas,
        net_usd=net,
        touches_hooked=touches_hooked,
        venue_combo="v4+v3",
        all_legs_in_watchlist=True,
        pool_details=pool_details,
    )


# 1. Missing gas & unknown hook
def test_missing_gas_and_unknown_hook():
    analyzer = HookedStreamingAnalyzer(metadata={"segment_windows": {"seg1": 3600.0}})
    
    # tx1: gas is None, net is None
    r1 = make_record("0x01", gross=10.0, gas=None, net=None, touches_hooked=True, pool_details=[])
    # tx2: touches_hooked True but pool_details has no hook address
    r2 = make_record("0x02", gross=20.0, gas=1.0, net=19.0, touches_hooked=True, pool_details=[{"pool_id": "0xp1"}])
    # tx3: touches_hooked True with explicit hook
    r3 = make_record("0x03", gross=30.0, gas=1.0, net=29.0, touches_hooked=True, pool_details=[{"hook_address": "0x64e9ae1066c47ac4a3cc0a5bd7b135908590e088"}])
    # tx4: non-hooked
    r4 = make_record("0x04", gross=5.0, gas=0.2, net=4.8, touches_hooked=False)

    analyzer.feed_record(r1)
    analyzer.feed_record(r2)
    analyzer.feed_record(r3)
    analyzer.feed_record(r4)

    summary = analyzer.compute_summary()
    ov = summary["overall"]

    # 4 txs total
    assert ov["count"] == 4
    assert ov["net_n"] == 3
    assert ov["missing_net_count"] == 1
    assert ov["gas_unknown_count"] == 1
    assert ov["confirmed_gross_usd"] == 65.0
    assert ov["gas_known_net_usd"] == 19.0 + 29.0 + 4.8

    # Hook addresses check: r1 and r2 both labeled UNKNOWN_HOOK
    ranked_hooks = {h["hook_address"]: h for h in summary["hook_groups"]["ranked_hooks"]}
    assert "UNKNOWN_HOOK" in ranked_hooks
    assert ranked_hooks["UNKNOWN_HOOK"]["metrics"]["count"] == 2
    assert "0x64e9ae1066c47ac4a3cc0a5bd7b135908590e088" in ranked_hooks
    assert ranked_hooks["0x64e9ae1066c47ac4a3cc0a5bd7b135908590e088"]["metrics"]["count"] == 1


# 2. Overlap non-additivity test
def test_overlap_nonadditivity():
    analyzer = HookedStreamingAnalyzer(metadata={"segment_windows": {"seg1": 3600.0}})
    
    hook_a = "0xe5e702641ea86f4ae6cc3cdaed2b886f976be044"
    hook_b = "0x64e9ae1066c47ac4a3cc0a5bd7b135908590e088"

    # Single tx touches BOTH hook_a and hook_b
    pd = [
        {"pool_id": "0xpa", "hook_address": hook_a},
        {"pool_id": "0xpb", "hook_address": hook_b},
    ]
    r_multi = make_record("0xmulti", gross=100.0, gas=2.0, net=98.0, touches_hooked=True, pool_details=pd)
    analyzer.feed_record(r_multi)

    summary = analyzer.compute_summary()
    hg = summary["hook_groups"]

    assert hg["overlapping_non_additive"] is True
    assert hg["deduplicated_hooked_actual"]["actual_count"] == 1
    assert hg["deduplicated_hooked_actual"]["actual_net_usd"] == 98.0

    # Sum of groups double counts the single tx
    assert hg["sum_of_hook_groups"]["sum_count"] == 2
    assert hg["sum_of_hook_groups"]["sum_net_usd"] == 196.0

    # Inflation delta verification
    assert hg["overlap_inflation_delta"]["count_diff"] == 1
    assert hg["overlap_inflation_delta"]["net_usd_diff"] == 98.0


# 3. Top5 removal flips tail test
def test_top5_removal_flips_tail():
    # Case A: Concentrated top 5 takes 90% of value
    records_concentrated = []
    # 5 whales: $18 each = $90 total
    for i in range(5):
        records_concentrated.append(make_record(f"0xwhale_{i}", gross=20.0, gas=2.0, net=18.0))
    # 10 small: $1 each = $10 total
    for i in range(10):
        records_concentrated.append(make_record(f"0xsmall_{i}", gross=1.2, gas=0.2, net=1.0))

    conc_a = compute_concentration(records_concentrated)
    assert conc_a["status"] == "VALID"
    assert conc_a["total_usd"] == 100.0
    assert conc_a["top5_usd"] == 90.0
    assert conc_a["top5_share"] == 0.90
    assert conc_a["ex_top5_usd"] == 10.0
    assert conc_a["ex_top5_share"] == 0.10
    assert conc_a["tail_status"] == "TAIL_COLLAPSED_INTO_TOP5"

    # Case B: Uniformly distributed across 10 txs ($10 each = $100 total)
    records_uniform = []
    for i in range(10):
        records_uniform.append(make_record(f"0xunif_{i}", gross=10.5, gas=0.5, net=10.0))

    conc_b = compute_concentration(records_uniform)
    assert conc_b["status"] == "VALID"
    assert conc_b["total_usd"] == 100.0
    assert conc_b["top5_usd"] == 50.0
    assert conc_b["top5_share"] == 0.50
    assert conc_b["ex_top5_usd"] == 50.0
    assert conc_b["ex_top5_share"] == 0.50
    assert conc_b["tail_status"] == "TAIL_DISTRIBUTED"


# 4. Duplicate transaction exclusion test
def test_duplicate_tx_exclusion():
    analyzer = HookedStreamingAnalyzer(metadata={"segment_windows": {"seg1": 3600.0, "seg2": 3600.0}})

    # Same tx_hash in seg1 and seg2
    r_seg1 = make_record("0xdup_hash", segment="seg1", gross=50.0, gas=1.0, net=49.0)
    r_seg2 = make_record("0xdup_hash", segment="seg2", gross=50.0, gas=1.0, net=49.0)
    r_other = make_record("0xunique_hash", segment="seg2", gross=10.0, gas=1.0, net=9.0)

    analyzer.feed_record(r_seg1)
    analyzer.feed_record(r_seg2)
    analyzer.feed_record(r_other)

    summary = analyzer.compute_summary()
    assert summary["deduplication"]["distinct_realized_tx_count"] == 2
    assert summary["deduplication"]["duplicate_tx_count"] == 1
    assert summary["deduplication"]["duplicate_records"][0]["tx_hash"] == "0xdup_hash"
    assert summary["overall"]["gas_known_net_usd"] == 49.0 + 9.0


# 5. Non-additive CONFIRMED_SINK_CONTRACT isolation
def test_sink_contract_isolation():
    analyzer = HookedStreamingAnalyzer()

    r_realized = make_record("0xrealized", status="CONFIRMED_SINK", gross=25.0, gas=1.0, net=24.0)
    r_sink_contract = make_record("0xsink_contract", status="CONFIRMED_SINK_CONTRACT", gross=500.0, gas=5.0, net=495.0)
    r_unconfirmed = make_record("0xunconfirmed", status="UNCONFIRMED", gross=100.0, gas=1.0, net=99.0)

    analyzer.feed_record(r_realized)
    analyzer.feed_record(r_sink_contract)
    analyzer.feed_record(r_unconfirmed)

    summary = analyzer.compute_summary()
    # Realized must only contain r_realized
    assert summary["overall"]["count"] == 1
    assert summary["overall"]["confirmed_gross_usd"] == 25.0
    assert summary["overall"]["gas_known_net_usd"] == 24.0

    # CONFIRMED_SINK_CONTRACT isolated
    sc = summary["non_additive_isolated_statuses"]["CONFIRMED_SINK_CONTRACT"]
    assert sc["count"] == 1
    assert sc["gross_usd"] == 500.0
    assert summary["non_additive_isolated_statuses"]["other_unconfirmed_or_rejected_count"] == 1


# 6. Degenerate detection and isolation test
def test_degenerate_detection():
    # Low sample count (n < 5)
    degen_n, msg_n = check_degeneracy(n=3, denominator=100.0, min_n=5)
    assert degen_n is True
    assert "样本量过小" in msg_n

    # Denominator ~ 0
    degen_zero, msg_zero = check_degeneracy(n=10, denominator=1e-12, eps=1e-9)
    assert degen_zero is True
    assert "分母接近0" in msg_zero

    # Valid
    degen_ok, msg_ok = check_degeneracy(n=10, denominator=100.0)
    assert degen_ok is False
    assert msg_ok == "OK"


# 7. Verdict flipping dynamically with data (No hardcoded narrative)
def test_verdict_flipping_no_hardcoded():
    # Scenario 1: Hooked dominant and concentrated
    analyzer1 = HookedStreamingAnalyzer(metadata={"segment_windows": {"seg1": 3600.0}})
    for i in range(5):
        analyzer1.feed_record(make_record(f"0xh_{i}", gross=20.0, gas=1.0, net=19.0, touches_hooked=True))
    for i in range(5):
        analyzer1.feed_record(make_record(f"0xnh_{i}", gross=1.0, gas=0.5, net=0.5, touches_hooked=False))
    s1 = analyzer1.compute_summary()
    assert s1["verdict"]["verdict_code"] == "HOOKED_DOMINANT_TAIL_COLLAPSED"

    # Scenario 2: Data flips! Non-hooked dominant
    analyzer2 = HookedStreamingAnalyzer(metadata={"segment_windows": {"seg1": 3600.0}})
    for i in range(5):
        analyzer2.feed_record(make_record(f"0xh_{i}", gross=1.0, gas=0.5, net=0.5, touches_hooked=True))
    for i in range(5):
        analyzer2.feed_record(make_record(f"0xnh_{i}", gross=20.0, gas=1.0, net=19.0, touches_hooked=False))
    s2 = analyzer2.compute_summary()
    assert s2["verdict"]["verdict_code"] == "NONHOOK_DOMINANT_OR_BALANCED"

    # Scenario 3: Data flips to Degenerate (sample too small)
    analyzer3 = HookedStreamingAnalyzer(metadata={"segment_windows": {"seg1": 3600.0}})
    analyzer3.feed_record(make_record("0xsmall_1", gross=10.0, gas=1.0, net=9.0, touches_hooked=True))
    s3 = analyzer3.compute_summary()
    assert s3["verdict"]["verdict_code"] == "DEGENERATE"
    assert len(s3["verdict"]["degenerate_subchecks"]) > 0


# 8. End-to-end pipeline file execution test (Preserve fixture on disk)
def test_pipeline_streaming_e2e():
    test_dir = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-census-t005-hooked/tools/chain_census/test_fixtures_t005"
    os.makedirs(test_dir, exist_ok=True)
    jsonl_path = os.path.join(test_dir, "synthetic_basis.jsonl")
    out_dir = os.path.join(test_dir, "out_run")

    # Write synthetic JSONL if not exists
    lines = [
        json.dumps({
            "type": "metadata",
            "source_sha": "test_sha_123",
            "segment_windows": {"seg1": 7200.0, "seg2": 7200.0},
        }),
        json.dumps({
            "type": "incumbent",
            "segment": "seg1",
            "tx_hash": "0x101",
            "validation_status": "CONFIRMED",
            "confirmed_gross_usd": 50.0,
            "gas_usd": 1.0,
            "net_usd": 49.0,
            "touches_hooked": True,
            "pool_details": [{"hook_address": "0x64e9ae1066c47ac4a3cc0a5bd7b135908590e088"}],
        }),
        json.dumps({
            "type": "incumbent",
            "segment": "seg1",
            "tx_hash": "0x102",
            "validation_status": "CONFIRMED_SINK",
            "confirmed_gross_usd": 30.0,
            "gas_usd": 1.0,
            "net_usd": 29.0,
            "touches_hooked": False,
        }),
        json.dumps({
            "type": "incumbent",
            "segment": "seg2",
            "tx_hash": "0x103",
            "validation_status": "CONFIRMED",
            "confirmed_gross_usd": 20.0,
            "gas_usd": 0.5,
            "net_usd": 19.5,
            "touches_hooked": True,
            "pool_details": [{"hook_address": "0xe5e702641ea86f4ae6cc3cdaed2b886f976be044"}],
        }),
        json.dumps({
            "type": "incumbent",
            "segment": "seg2",
            "tx_hash": "0x104",
            "validation_status": "CONFIRMED",
            "confirmed_gross_usd": 15.0,
            "gas_usd": 0.5,
            "net_usd": 14.5,
            "touches_hooked": False,
        }),
        json.dumps({
            "type": "incumbent",
            "segment": "seg2",
            "tx_hash": "0x105",
            "validation_status": "CONFIRMED",
            "confirmed_gross_usd": 10.0,
            "gas_usd": 0.5,
            "net_usd": 9.5,
            "touches_hooked": False,
        }),
    ]

    with open(jsonl_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")

    summary = run_pipeline([jsonl_path], out_dir)
    assert os.path.exists(os.path.join(out_dir, "summary.json"))
    assert os.path.exists(os.path.join(out_dir, "report.md"))
    assert summary["overall"]["count"] == 5
    assert summary["metadata"]["total_window_hours"] == 4.0
    assert summary["verdict"]["verdict_code"] in ("HOOKED_DOMINANT_TAIL_COLLAPSED", "HOOKED_DOMINANT_TAIL_DISTRIBUTED", "NONHOOK_DOMINANT_OR_BALANCED")
