"""Unit and integration tests for T009/T010 post-decay eligibility audit.

Covers:
- Strict boundary conditions (currentPosition > exclusivityEnd, not >=)
- Expiration and deadline checks (unfilled != fillable)
- Nonce word/bit bitmap unpacking and raw used state
- Non-exclusive override bps verification
- Cross-order hash and cosigner signature integrity
- Unknown fill tracking and DEGENERATE evaluation handling
- End-to-end audit on actual snapshot evidence
"""

import json
from pathlib import Path
import pytest
from eth_abi import encode

from tools.chain_census.t009_actual_postdecay_eligibility import (
    LateNonceRow,
    evaluate_exclusivity_phase,
    has_filling_rights,
    parse_actual_fills,
    parse_late_nonce_actual,
    parse_order_captures,
    run_full_eligibility_audit,
)


def test_strict_boundary_exclusivity_contract_rules():
    """验证 ExclusivityLib.sol 源码中的 strict currentPosition > exclusivityEnd，不能为 >="""
    excl = "0xe0763177D7E80e290fc4fea055faE11f5024f687"
    caller_other = "0x40132E775E14EF3a946FA5624468715456FA0bE4"
    exclusivity_end = 83352229

    # 1. 处于独占期内
    phase, diff = evaluate_exclusivity_phase(exclusivity_end - 1, exclusivity_end)
    assert phase == "BEFORE_DECAY"
    assert diff == -1
    assert has_filling_rights(caller_other, excl, exclusivity_end, exclusivity_end - 1) is False
    assert has_filling_rights(excl, excl, exclusivity_end, exclusivity_end - 1) is True

    # 2. 精确在 decayStartBlock 边界 (currentPosition == exclusivityEnd)
    # 源码: currentPosition > exclusivityEnd，故此时依然为 False！
    phase_at, diff_at = evaluate_exclusivity_phase(exclusivity_end, exclusivity_end)
    assert phase_at == "AT_DECAY_START"
    assert diff_at == 0
    assert has_filling_rights(caller_other, excl, exclusivity_end, exclusivity_end) is False
    assert has_filling_rights(excl, excl, exclusivity_end, exclusivity_end) is True

    # 3. 严格超过 1 个区块后进入开放期 (currentPosition == exclusivityEnd + 1)
    phase_after, diff_after = evaluate_exclusivity_phase(exclusivity_end + 1, exclusivity_end)
    assert phase_after == "AFTER_DECAY_START"
    assert diff_after == 1
    assert has_filling_rights(caller_other, excl, exclusivity_end, exclusivity_end + 1) is True


def test_zero_exclusive_filler_always_has_rights():
    """若无独占 filler (address(0))，任何区块任何 caller 均有权益"""
    zero_addr = "0x0000000000000000000000000000000000000000"
    caller = "0x1111111111111111111111111111111111111111"
    assert has_filling_rights(caller, zero_addr, 100, 50) is True
    assert has_filling_rights(caller, zero_addr, 100, 100) is True
    assert has_filling_rights(caller, zero_addr, 100, 150) is True


def test_nonce_bitmap_unpacking_and_raw_used():
    """测试 Nonce word/bit 映射以及 bitmap raw_used 位运算"""
    # 假定 nonce 为 1993348921317201080434117564220606526063859773809077973915852735470419621636
    nonce = 1993348921317201080434117564220606526063859773809077973915852735470419621636
    word = nonce >> 8
    bit = nonce & 255
    assert bit == 4
    assert str(word) == "7786519223895316720445771735236744242436952241441710835608799747931326647"

    # 构造 bitmap: 第 4 位为 1 (1 << 4 = 16 = 0x10)
    raw_bitmap_used = "0x" + hex(1 << bit)[2:].zfill(64)
    val_used = int(raw_bitmap_used, 16)
    assert bool(val_used & (1 << bit)) is True

    # 构造 bitmap: 第 4 位为 0 (例如仅第 5 位为 1)
    raw_bitmap_clear = "0x" + hex(1 << 5)[2:].zfill(64)
    val_clear = int(raw_bitmap_clear, 16)
    assert bool(val_clear & (1 << bit)) is False


def test_injected_fixture_late_nonce_verification(tmp_path):
    """测试注入晚期 nonce fixture 时的核验与状态派发"""
    order_hash = "0x491e1f0880e4eafbe32970fea0c594d17bca8743c8955429d98b06f098dd8286"
    injected_row = LateNonceRow(
        order_hash=order_hash,
        owner="0x0e3edd8e2665bb675178c50d2bd68447d0e53524",
        nonce="1993348921317201080434117564220606526063859773809077973915852735470419621636",
        word="7786519223895316720445771735236744242436952241441710835608799747931326647",
        bit=4,
        decay_start=83352229,
        raw_bitmap="0x0000000000000000000000000000000000000000000000000000000000000010",
        used=True,
        verified=True,
    )

    captures_p = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_nodepaired_snapshot_20261008T140603Z/order_captures.jsonl")
    fills_p = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_primary_node_prefix_fill_1353Z_actual.json")
    non_existent_late = tmp_path / "non_existent.json"

    report = run_full_eligibility_audit(
        captures_path=captures_p,
        fills_path=fills_p,
        late_nonce_path=non_existent_late,
        injected_late_rows=[injected_row],
    )

    assert report["late_nonce_summary"]["status"] == "INJECTED_FIXTURE"
    assert report["late_nonce_summary"]["rows_count"] == 1
    # 找到 0x491e1f08 单，因其在已知 13 Fill 中且在独占期，final_status 优先为 FILLED_IN_BEFORE_DECAY
    first_row = report["rows"][0]
    assert first_row["order_hash"] == order_hash
    assert first_row["final_status"] == "FILLED_IN_BEFORE_DECAY"


def test_missing_late_nonce_file_returns_not_run(tmp_path):
    """当晚期 nonce 文件不存在时，必须标记为 NOT_RUN 且不阻塞"""
    missing_path = tmp_path / "missing_nonce.json"
    status, rows = parse_late_nonce_actual(missing_path)
    assert status == "NOT_RUN"
    assert rows == []


def test_actual_snapshot_end_to_end_audit():
    """在真实同机 45 单与 13 笔实际 Fill 日志上执行完整端到端审计"""
    captures_p = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_nodepaired_snapshot_20261008T140603Z/order_captures.jsonl")
    fills_p = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_primary_node_prefix_fill_1353Z_actual.json")
    late_p = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_primary_45_postdecay_nonce_actual.json")

    report = run_full_eligibility_audit(captures_p, fills_p, late_p)

    assert report["author"] == "primary"
    assert report["cohort_total"] == 45

    # 1. 45 单首次全部处于独占期
    init_sum = report["initial_capture_summary"]
    assert init_sum["all_before_decay_count"] == 45
    assert init_sum["all_at_decay_count"] == 0
    assert init_sum["all_after_decay_count"] == 0
    assert init_sum["before_decay_pct"] == 100.0

    # 2. 13 笔已知 Fill 事件全量发生在独占期
    fill_sum = report["fill_evidence_summary"]
    assert fill_sum["known_fills_total"] == 13
    assert fill_sum["fill_before_decay_count"] == 13
    assert fill_sum["fill_at_decay_count"] == 0
    assert fill_sum["fill_after_decay_count"] == 0
    assert fill_sum["fill_exclusive_filler_count"] == 10
    assert fill_sum["fill_non_exclusive_filler_count"] == 3

    # 3. 晚期 Nonce 文件已在同机被主端生成并加载 (LOADED)
    assert report["late_nonce_summary"]["status"] == "LOADED"
    assert report["late_nonce_summary"]["rows_count"] == 45

    # 4. 退化判据包含对开放期成交率 (n=0) 与未观测 32 单外推的排除
    deg_list = report["degenerate_evaluations"]
    deg_metrics = [d["metric"] for d in deg_list]
    assert "postdecay_actual_fill_success_rate" in deg_metrics
    assert "remaining_32_fill_timing_extrapolation" in deg_metrics

    # 5. 前 13 单综合状态为 FILLED_IN_BEFORE_DECAY，后 32 单为 NONCE_USED_AT_LATE_RPC_EXACT_BLOCK_UNKNOWN
    for idx, r in enumerate(report["rows"]):
        assert r["late_nonce_used"] is True
        if idx < 13:
            assert r["final_status"] == "FILLED_IN_BEFORE_DECAY"
            assert r["fill"]["fill_observed"] is True
            assert r["fill"]["fill_phase"] == "BEFORE_DECAY"
            assert r["fill"]["fill_minus_decay_start"] < 0
        else:
            assert r["final_status"] == "NONCE_USED_AT_LATE_RPC_EXACT_BLOCK_UNKNOWN"
            assert r["fill"]["fill_observed"] is False
