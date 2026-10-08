#!/usr/bin/env python3
"""
Unit and integration tests for T010 Three-Leg Arbitrage Persistence Census Tool.
覆盖核心测试需求：
1. repeatedtxgap != persistence
2. 2leg >= 2blocks 不能借用认证 3leg
3. 3 hash context 混用隔离
4. unknown TTL/tax/gas
5. negative profit 负净不截断
6. missing trigger qb 不静默默认
7. exact closed graph & zero native != wrapped
8. conflicting duplicate 审计
9. 真实 fullsix 前缀与 SHA256 审计
10. 动态判据随变量翻转（非硬编码）
11. 外部 TMPDIR 保留 fixture 标记（禁删）
"""

import json
import os
from pathlib import Path
import sys
import tempfile
from decimal import Decimal
import pytest

# 添加项目根路径
project_root = Path(__file__).resolve().parent.parent
if str(project_root) not in sys.path:
    sys.path.insert(0, str(project_root))

from tools.chain_census.t010_tripersistence import (
    DEFAULT_BASIS_PATH,
    DEFAULT_ENDSTATES_PATH,
    ZERO_ADDRESS,
    NATIVE_TOKEN_ADDRESSES,
    analyze_t010_persistence,
    assemble_flip_verdicts,
    compute_graph_identity,
    compute_percentiles,
    compute_sha256,
    is_native_token,
    normalize_address,
    parse_basis_provenance,
    run_pipeline,
    validate_closed_3leg_graph,
    ProvenanceInfo,
    SegmentMetadata,
)


@pytest.fixture(scope="session")
def retained_fixture_dir():
    """保留 fixture 目录，严格禁止任何 unlink / rmtree / remove / cleanup。"""
    tmpdir = os.environ.get("TMPDIR", "/tmp")
    fixture_dir = tempfile.mkdtemp(prefix="t010_tripersistence_retained_fixture_", dir=tmpdir)
    # 不做清理，持久保留在外部 TMPDIR
    yield Path(fixture_dir)


def _make_dummy_provenance(tmp_path: Path, hours: Decimal = Decimal("20.0")) -> ProvenanceInfo:
    sec = hours * Decimal("3600")
    return ProvenanceInfo(
        basis_path=str(tmp_path / "basis.jsonl"),
        basis_sha256="dummy_sha256",
        basis_file_size=1024,
        total_raw_lines=10,
        metadata_record_present=True,
        segments=[
            SegmentMetadata(
                segment="seg1",
                from_block=1000,
                to_block=2000,
                window_seconds=sec,
                eth_usd=Decimal("2600.0"),
                report_flags=[],
                count=10,
                net_usd=Decimal("100.0"),
            )
        ],
        total_window_seconds=sec,
        total_window_hours=hours,
        endstates_path="",
        endstates_sha256="",
        endstates_lines=0,
    )


def test_meaningful_repeatedtxgap_not_persistence(retained_fixture_dir):
    """测试 repeatedtxgap != persistence：
    同路线交易在 block N 与 block N+1/N+2 连续发生，属于重复交易到达间隔，绝对不等于同一机会跨块持续。
    """
    rows = [
        {
            "tx_hash": "0x1111111111111111111111111111111111111111111111111111111111111111",
            "block_number": 80000000,
            "transaction_index": 1,
            "swap_count": 3,
            "validation_status": "CONFIRMED",
            "pools": ["0xaaaa01", "0xaaaa02", "0xaaaa03"],
            "tokens": ["0xtok01", "0xtok02", "0xtok03"],
            "cycle_token": "0xtok01",
            "net_usd": 0.5,
            "linked_episodes": [],
        },
        {
            "tx_hash": "0x2222222222222222222222222222222222222222222222222222222222222222",
            "block_number": 80000001,  # block gap = 1
            "transaction_index": 2,
            "swap_count": 3,
            "validation_status": "CONFIRMED",
            "pools": ["0xaaaa01", "0xaaaa02", "0xaaaa03"],
            "tokens": ["0xtok01", "0xtok02", "0xtok03"],
            "cycle_token": "0xtok01",
            "net_usd": 0.4,
            "linked_episodes": [],
        },
        {
            "tx_hash": "0x3333333333333333333333333333333333333333333333333333333333333333",
            "block_number": 80000003,  # block gap = 2
            "transaction_index": 1,
            "swap_count": 3,
            "validation_status": "CONFIRMED",
            "pools": ["0xaaaa01", "0xaaaa02", "0xaaaa03"],
            "tokens": ["0xtok01", "0xtok02", "0xtok03"],
            "cycle_token": "0xtok01",
            "net_usd": 0.3,
            "linked_episodes": [],
        },
    ]

    prov = _make_dummy_provenance(retained_fixture_dir)
    res = analyze_t010_persistence(rows, prov, endstates_path=None)

    gap_analysis = res["inter_tx_arrival_gap_analysis"]
    assert gap_analysis["pairs_total"] == 2
    assert gap_analysis["pairs_gap_le_1"] == 1
    assert gap_analysis["pairs_gap_le_2"] == 2
    assert gap_analysis["rule"] == "repeatedtxgap != persistence"

    # 持续性合格数必须为 0，不能将 block_gap <= 2 认证为跨块持续
    assert res["multi_block_persistence_audit"]["qualified_consecutive_3leg_simulations"] == 0
    assert res["multi_block_persistence_audit"]["status"] == "QUALIFIED_ZERO_NO_3LEG_STATE_EVIDENCE"


def test_meaningful_2leg_cannot_certify_3leg(retained_fixture_dir):
    """测试 2leg >= 2blocks 不能借用认证 3leg：
    T007 或 T018 中的 2 腿跨块状态材料，严禁借用证明 3 腿存在持续性。
    """
    endstates_file = retained_fixture_dir / "test_endstates.jsonl"
    dummy_endstates = [
        {
            "tx_hash": "0x2leg01",
            "arbitrage_block": 100,
            "pool_states": {
                "0xpool1": {"before_tx": {}, "end_prev_block": {}, "end_arb_block": {}},
                "0xpool2": {"before_tx": {}, "end_prev_block": {}, "end_arb_block": {}},
            },
        },
        {
            "tx_hash": "0x2leg02",
            "arbitrage_block": 101,
            "pool_states": {
                "0xpool1": {"before_tx": {}, "end_prev_block": {}, "end_arb_block": {}},
                "0xpool2": {"before_tx": {}, "end_prev_block": {}, "end_arb_block": {}},
            },
        },
    ]
    with open(endstates_file, "w", encoding="utf-8") as f:
        for r in dummy_endstates:
            f.write(json.dumps(r) + "\n")

    # 3 腿记录
    rows = [
        {
            "tx_hash": "0x3leg01",
            "block_number": 100,
            "swap_count": 3,
            "validation_status": "CONFIRMED",
            "pools": ["0xp1", "0xp2", "0xp3"],
            "tokens": ["0xt1", "0xt2", "0xt3"],
            "cycle_token": "0xt1",
            "net_usd": 1.0,
            "linked_episodes": [],
        }
    ]

    prov = _make_dummy_provenance(retained_fixture_dir)
    res = analyze_t010_persistence(rows, prov, endstates_path=endstates_file)

    mat_info = res["material_intersection_analysis"]
    assert mat_info["endstates_2leg_count"] == 2
    assert mat_info["endstates_3leg_count"] == 0
    assert mat_info["basis_3leg_intersection_count"] == 0
    assert mat_info["rule_2leg_cross_certification"] == "2leg >= 2blocks 不能借用认证 3leg"


def test_meaningful_3hashcontext_isolation():
    """测试 3 hash context 混用隔离：
    池图谱哈希、代币图谱哈希以及执行上下文必须独立计算，不得混淆。
    """
    pools_a = ["0xP1", "0xP2", "0xP3"]
    tokens_a = ["0xT1", "0xT2", "0xT3"]
    cycle_a = "0xT1"

    pools_b = ["0xP1", "0xP2", "0xP4"]  # 池子不同
    tokens_b = ["0xT1", "0xT2", "0xT3"]  # 代币相同
    cycle_b = "0xT1"

    _, _, _, hash_a = compute_graph_identity(pools_a, tokens_a, cycle_a)
    _, _, _, hash_b = compute_graph_identity(pools_b, tokens_b, cycle_b)
    assert hash_a != hash_b, "不同池组合即使代币相同也必须产生不同的图谱哈希"

    # 相同池子，不同起止闭环代币
    cycle_c = "0xT2"
    _, _, _, hash_c = compute_graph_identity(pools_a, tokens_a, cycle_c)
    assert hash_a != hash_c, "不同起点代币必须产生不同的闭环哈希"


def test_meaningful_unknown_ttl_tax_gas(retained_fixture_dir):
    """测试 unknown TTL/tax/gas：
    当缺乏真实触发前序交易、实时 tax、gas 测定时，不可假设或默认，统一标为 UNKNOWN。
    """
    rows = [
        {
            "tx_hash": "0x4444",
            "block_number": 800,
            "swap_count": 3,
            "validation_status": "CONFIRMED",
            "pools": ["0xp1", "0xp2", "0xp3"],
            "tokens": ["0xt1", "0xt2", "0xt3"],
            "cycle_token": "0xt1",
            "confirmed_gross_usd": 1.0,
            "gas_usd": None,  # gas unknown
            "net_usd": None,
            "linked_episodes": [],
        }
    ]
    prov = _make_dummy_provenance(retained_fixture_dir)
    res = analyze_t010_persistence(rows, prov, endstates_path=None)

    assert res["financial_totals"]["null_net_count"] == 1
    assert res["multi_block_persistence_audit"]["trigger_qb_status"] == "UNKNOWN_NO_TRIGGER_EVENT"
    assert res["multi_block_persistence_audit"]["qb_plus_1_baseline_status"] == "UNKNOWN_MISSING_TRIGGER"


def test_meaningful_negative_profit(retained_fixture_dir):
    """测试 negativeprofit 负净不截断原则：
    竞争对手在链上因 gas 超过毛利产生亏损时，net_usd 为负值，必须忠实累加，不得通过 max(0, x) 截断。
    """
    rows = [
        {
            "tx_hash": "0xneg01",
            "block_number": 100,
            "swap_count": 3,
            "validation_status": "CONFIRMED",
            "pools": ["0xp1", "0xp2", "0xp3"],
            "tokens": ["0xt1", "0xt2", "0xt3"],
            "cycle_token": "0xt1",
            "confirmed_gross_usd": 0.01,
            "gas_usd": 0.05,
            "net_usd": -0.04,  # 亏损
            "linked_episodes": [],
        },
        {
            "tx_hash": "0xpos01",
            "block_number": 101,
            "swap_count": 3,
            "validation_status": "CONFIRMED",
            "pools": ["0xp1", "0xp2", "0xp3"],
            "tokens": ["0xt1", "0xt2", "0xt3"],
            "cycle_token": "0xt1",
            "confirmed_gross_usd": 0.10,
            "gas_usd": 0.02,
            "net_usd": 0.08,
            "linked_episodes": [],
        },
    ]
    prov = _make_dummy_provenance(retained_fixture_dir, hours=Decimal("1.0"))
    res = analyze_t010_persistence(rows, prov, endstates_path=None)

    fin = res["financial_totals"]
    assert fin["negative_net_count"] == 1
    assert fin["positive_net_count"] == 1
    # 净利润应为 0.08 - 0.04 = 0.04，无截断
    assert Decimal(fin["net_usd_sum"]) == Decimal("0.040000")


def test_meaningful_missing_trigger(retained_fixture_dir):
    """测试 missingtrigger：
    真实触发交易 qb 未知时，不得静默默认当前块-1 为基准，必须显式输出 UNKNOWN。
    """
    rows = [
        {
            "tx_hash": "0xtrig01",
            "block_number": 500,
            "swap_count": 3,
            "validation_status": "CONFIRMED",
            "pools": ["0xp1", "0xp2", "0xp3"],
            "tokens": ["0xt1", "0xt2", "0xt3"],
            "cycle_token": "0xt1",
            "net_usd": 0.2,
            "linked_episodes": [],
        }
    ]
    prov = _make_dummy_provenance(retained_fixture_dir)
    res = analyze_t010_persistence(rows, prov, endstates_path=None)

    assert res["multi_block_persistence_audit"]["trigger_qb_status"] == "UNKNOWN_NO_TRIGGER_EVENT"
    assert res["multi_block_persistence_audit"]["qb_plus_1_baseline_status"] == "UNKNOWN_MISSING_TRIGGER"


def test_meaningful_exactclosedgraph_zero_native_not_wrapped():
    """测试 exactclosedgraph / zero native != wrapped：
    原生代币（0x0, 0xeeee）与 Wrapped 代币必须严格区分，不得混为一谈。
    """
    native_zero = "0x0000000000000000000000000000000000000000"
    wrapped_weth = "0xc02aaa39b223fe8d0a0e5c4f27ead9083c756cc2"
    wrapped_wbnb = "0xbb4cdb9cbd36b01bd1cbaebf2de08d9173bc095c"

    assert is_native_token(native_zero) is True
    assert is_native_token(wrapped_weth) is False
    assert is_native_token(wrapped_wbnb) is False
    assert normalize_address(native_zero) != normalize_address(wrapped_weth)

    # 验证闭环有效性
    valid_graph = validate_closed_3leg_graph(
        pools=["0xp1", "0xp2", "0xp3"],
        tokens=["0xt1", "0xt2", "0xt3"],
        cycle_token="0xt1",
    )
    assert valid_graph["is_valid_closed_graph"] is True

    # 代币不足 3 种
    invalid_graph = validate_closed_3leg_graph(
        pools=["0xp1", "0xp2", "0xp3"],
        tokens=["0xt1", "0xt2"],
        cycle_token="0xt1",
    )
    assert invalid_graph["is_valid_closed_graph"] is False

    # cycle_token 不在 tokens 列表中
    broken_cycle = validate_closed_3leg_graph(
        pools=["0xp1", "0xp2", "0xp3"],
        tokens=["0xt1", "0xt2", "0xt3"],
        cycle_token="0xt99",
    )
    assert broken_cycle["is_valid_closed_graph"] is False


def test_meaningful_conflicting_duplicate(retained_fixture_dir):
    """测试 conflictingduplicate：
    检测相同 tx_hash 但字段存在矛盾的数据行，并显式记录冲突。
    """
    rows = [
        {
            "tx_hash": "0xdup01",
            "block_number": 100,
            "swap_count": 3,
            "validation_status": "CONFIRMED",
            "pools": ["0xp1", "0xp2", "0xp3"],
            "tokens": ["0xt1", "0xt2", "0xt3"],
            "cycle_token": "0xt1",
            "net_usd": 0.5,
            "linked_episodes": [],
        },
        {
            "tx_hash": "0xdup01",  # 冲突行：block_number 与 net_usd 发生冲突
            "block_number": 105,
            "swap_count": 3,
            "validation_status": "CONFIRMED",
            "pools": ["0xp1", "0xp2", "0xp3"],
            "tokens": ["0xt1", "0xt2", "0xt3"],
            "cycle_token": "0xt1",
            "net_usd": 0.8,
            "linked_episodes": [],
        },
    ]
    prov = _make_dummy_provenance(retained_fixture_dir)
    res = analyze_t010_persistence(rows, prov, endstates_path=None)

    assert res["dataset_counters"]["duplicate_count"] == 1
    assert res["dataset_counters"]["conflicting_duplicates_count"] == 1
    assert len(res["conflicting_duplicates"]) == 1
    assert res["conflicting_duplicates"][0]["tx_hash"] == "0xdup01"


def test_meaningful_real_fullsix_prefix_and_sha256():
    """测试真实 fullsix basis 物理文件及其 SHA256 与前缀元数据：
    严禁使用旧前五段同名文件，主文件必须匹配 SHA 52964ed7e507003005cb3083af2a944a67519f7f2ec80f864c6011bf20924ed5，
    总计 14458 全量 / 6640 三腿 / 22.643017h。
    """
    basis_path = DEFAULT_BASIS_PATH
    assert basis_path.exists(), f"主输入文件不存在: {basis_path}"

    real_sha = compute_sha256(basis_path)
    expected_sha = "52964ed7e507003005cb3083af2a944a67519f7f2ec80f864c6011bf20924ed5"
    assert real_sha == expected_sha, f"SHA256 不匹配: {real_sha} != {expected_sha}"

    prov, rows, meta = parse_basis_provenance(basis_path, endstates_path=None)
    assert prov.total_raw_lines == 14459
    assert len(rows) == 14458
    assert len(prov.segments) == 6

    # 验证总窗口秒数与小时数
    assert abs(prov.total_window_hours - Decimal("22.64301735455638888888888889")) < Decimal("0.000001")


def test_dynamic_flip_verdicts():
    """测试规则 1 & 规则 3：动态判据随变量翻转，杜绝写死结论，退化样本自发现。"""
    # 1. 负面结果 / 无证据样本 (qualified == 0) -> QUALIFIED_ZERO_NO_3LEG_STATE_EVIDENCE
    v_zero = assemble_flip_verdicts(
        three_leg_count=6640,
        hours=Decimal("22.64"),
        net_usd_sum=Decimal("1584.86"),
        usd_per_hour=Decimal("69.99"),
        pairs_total=3500,
        pairs_gap_le_2=40,
        endstate_2leg_count=3117,
        endstate_3leg_count=0,
        intersection_3leg_count=0,
        non_empty_linked_episodes_count=0,
        qualified_simulations=0,
        candidates_count=3,
        min_sample=5,
    )
    assert "QUALIFIED_ZERO_NO_3LEG_STATE_EVIDENCE" in v_zero["persistence_verdict"]
    assert "结论为负是客观事实，不进行粉饰" in v_zero["persistence_verdict"]

    # 2. 充足样本翻转 (qualified == 10 >= min_sample 5) -> EVIDENCE_CONFIRMED
    v_confirmed = assemble_flip_verdicts(
        three_leg_count=6640,
        hours=Decimal("22.64"),
        net_usd_sum=Decimal("1584.86"),
        usd_per_hour=Decimal("69.99"),
        pairs_total=3500,
        pairs_gap_le_2=40,
        endstate_2leg_count=3117,
        endstate_3leg_count=0,
        intersection_3leg_count=0,
        non_empty_linked_episodes_count=0,
        qualified_simulations=10,
        candidates_count=3,
        min_sample=5,
    )
    assert "EVIDENCE_CONFIRMED" in v_confirmed["persistence_verdict"]

    # 3. 退化样本翻转 (qualified == 3 < min_sample 5) -> DEGENERATE_SAMPLE_TOO_SMALL
    v_degen = assemble_flip_verdicts(
        three_leg_count=6640,
        hours=Decimal("22.64"),
        net_usd_sum=Decimal("1584.86"),
        usd_per_hour=Decimal("69.99"),
        pairs_total=3500,
        pairs_gap_le_2=40,
        endstate_2leg_count=3117,
        endstate_3leg_count=0,
        intersection_3leg_count=0,
        non_empty_linked_episodes_count=0,
        qualified_simulations=3,
        candidates_count=3,
        min_sample=5,
    )
    assert "DEGENERATE_SAMPLE_TOO_SMALL" in v_degen["persistence_verdict"]

    # 4. 分母为 0 退化 -> DEGENERATE_ZERO_DENOMINATOR
    v_zero_den = assemble_flip_verdicts(
        three_leg_count=100,
        hours=Decimal("0.0"),
        net_usd_sum=Decimal("100.0"),
        usd_per_hour=Decimal("0.0"),
        pairs_total=0,
        pairs_gap_le_2=0,
        endstate_2leg_count=0,
        endstate_3leg_count=0,
        intersection_3leg_count=0,
        non_empty_linked_episodes_count=0,
        qualified_simulations=0,
        candidates_count=0,
        min_sample=5,
    )
    assert "DEGENERATE_ZERO_DENOMINATOR" in v_zero_den["upper_bound_verdict"]
    assert "DEGENERATE_ZERO_SAMPLE" in v_zero_den["gap_vs_persistence_verdict"]


def test_full_pipeline_execution():
    """测试完整 pipeline 执行与输出产物落地。"""
    summary = run_pipeline()
    assert summary["dataset_counters"]["three_leg_count"] == 6640
    assert summary["dataset_counters"]["total_input_txs"] == 14458
    assert summary["multi_block_persistence_audit"]["qualified_consecutive_3leg_simulations"] == 0
    assert len(summary["measurement_expansion_candidates"]) == 3
