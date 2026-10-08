#!/usr/bin/env python3
"""
Unit and integration tests for T010 Three-Leg Arbitrage Persistence Census Tool (Revised).

全面覆盖 PRIMARY 驳回修正项与第一性原理准则：
1. observedknownnetrate 不是严格上界：包含 457 负 net 与 30 unknown net，正向小计 positiveknownsubtotal
   速率更高；conditionalreplicationcap 列明 samecost/knownsubset/negativeexcluded 假设；含负/unknown 动态翻转标签。
2. partial arb 仍可剩利润反例（counterexample）：部分填单/小 size 多轮可剩正余量，重复交易 gap 无法识别
   同一机会跨块残留 vs 新行情事件，绝不因前序 arb 存在断言价差必已闭合。
3. qualified_input_evidence_count 真实派生自输入：输入无 timed 3pool state 时模拟未执行（NOT_RUN），
   经济机会规模保持 UNKNOWN，不硬写模拟数量或伪造 proof；注入真实 state 时判据动态翻转。
4. 测量扩展包：6 项只读 × 3 池 = 18 项固定哈希身份调用；无 tickSpacing 元数据时显式标未知不得猜；
   fillcall 统一标为 PLANNED_MISSING_EXECUTOR_CAPABILITY / selector None，对齐 2leg 执行器边界，不虚构方法。
5. 真实 fullsix basis 物理文件 SHA256 与 22.643017h / 6640 三腿精确溯源。
6. exactclosedgraph / zero native != wrapped 隔离。
7. 3 hash context 混用隔离。
8. conflicting duplicate 审计。
9. 2leg >= 2blocks 严禁借用认证 3leg。
10. missing trigger qb 不静默默认。
11. 外部 TMPDIR 保留 fixture 标记（严格禁止任何删除）。
12. 动态判据随数据客观翻转（无硬编码结论）。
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
    V3_POOL_READONLY_METHODS,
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
    # 持久保留在外部 TMPDIR，不调用清理逻辑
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


def test_meaningful_observedknownnetrate_vs_positive_subtotal_and_negative_unknown_flip(retained_fixture_dir):
    """测试修正项 1：
    totalnet 包含负净交易损耗与未知记录，绝非严格上界！
    命名 observedknownnetrate，另算 positiveknownsubtotal、负损耗与 unknown 数；
    conditionalreplicationcap 必须列明 samecost/knownsubset/negativeexcluded 假设；
    数据含负/unknown 可动态翻转上界标签。
    """
    rows_with_neg_and_null = [
        {
            "tx_hash": "0xpos01",
            "block_number": 100,
            "swap_count": 3,
            "validation_status": "CONFIRMED",
            "pools": ["0xp1", "0xp2", "0xp3"],
            "tokens": ["0xt1", "0xt2", "0xt3"],
            "cycle_token": "0xt1",
            "net_usd": 10.0,  # 正
        },
        {
            "tx_hash": "0xneg01",
            "block_number": 101,
            "swap_count": 3,
            "validation_status": "CONFIRMED",
            "pools": ["0xp1", "0xp2", "0xp3"],
            "tokens": ["0xt1", "0xt2", "0xt3"],
            "cycle_token": "0xt1",
            "net_usd": -2.0,  # 负净亏损
        },
        {
            "tx_hash": "0xnull01",
            "block_number": 102,
            "swap_count": 3,
            "validation_status": "CONFIRMED",
            "pools": ["0xp1", "0xp2", "0xp3"],
            "tokens": ["0xt1", "0xt2", "0xt3"],
            "cycle_token": "0xt1",
            "net_usd": None,  # 未知净收益
        },
    ]

    hours = Decimal("2.0")
    prov = _make_dummy_provenance(retained_fixture_dir, hours=hours)
    res = analyze_t010_persistence(rows_with_neg_and_null, prov, endstates_path=None)

    fin = res["financial_totals"]
    assert fin["positive_net_count"] == 1
    assert fin["negative_net_count"] == 1
    assert fin["unknown_net_count"] == 1
    assert Decimal(fin["observed_known_net_sum"]) == Decimal("8.000000")
    assert Decimal(fin["positive_known_subtotal"]) == Decimal("10.000000")
    assert Decimal(fin["negative_known_subtotal"]) == Decimal("-2.000000")
    assert Decimal(fin["observed_known_net_rate"]) == Decimal("4.000000")  # 8 / 2
    assert Decimal(fin["positive_known_rate"]) == Decimal("5.000000")      # 10 / 2
    assert fin["rate_nature"] == "OBSERVED_KNOWN_NET_RATE_NOT_STRICT_UPPER_BOUND"

    cap = fin["conditional_replication_cap"]
    assert cap["is_strict_upper_bound"] is False
    assert "samecost" in cap["replication_assumptions"]
    assert "knownsubset" in cap["replication_assumptions"]
    assert "negativeexcluded" in cap["replication_assumptions"]
    assert Decimal(cap["positive_excluded_negative_rate_usd_per_hour"]) > Decimal(cap["observed_known_net_rate_usd_per_hour"])

    # 翻转测试：当样本中无负净且无 unknown 时，标签翻转为严格净速率
    rows_clean = [
        {
            "tx_hash": "0xclean01",
            "block_number": 100,
            "swap_count": 3,
            "validation_status": "CONFIRMED",
            "pools": ["0xp1", "0xp2", "0xp3"],
            "tokens": ["0xt1", "0xt2", "0xt3"],
            "cycle_token": "0xt1",
            "net_usd": 10.0,
        }
    ]
    res_clean = analyze_t010_persistence(rows_clean, prov, endstates_path=None)
    assert res_clean["financial_totals"]["negative_net_count"] == 0
    assert res_clean["financial_totals"]["unknown_net_count"] == 0
    assert "已知子集严格净速率" in res_clean["assembled_verdicts"]["upper_bound_verdict"]


def test_meaningful_partial_arb_counterexample_and_gap_unidentifiable(retained_fixture_dir):
    """测试修正项 2：
    撤销“前序套利必已闭合价差，后续全新独立事件”的武断断言；
    重复交易 gap 无法识别同一机会跨块残留 vs 新行情事件；
    部分填单或小 size 多轮可剩正余量（counterexample），绝不因前序 arb 存在断言持续性为负。
    """
    rows = [
        {
            "tx_hash": "0xpart01",
            "block_number": 5000,
            "transaction_index": 0,
            "swap_count": 3,
            "validation_status": "CONFIRMED",
            "pools": ["0xpa", "0xpb", "0xpc"],
            "tokens": ["0xta", "0xtb", "0xtc"],
            "cycle_token": "0xta",
            "net_usd": 1.2,
        },
        {
            "tx_hash": "0xpart02",
            "block_number": 5001,  # gap = 1
            "transaction_index": 1,
            "swap_count": 3,
            "validation_status": "CONFIRMED",
            "pools": ["0xpa", "0xpb", "0xpc"],
            "tokens": ["0xta", "0xtb", "0xtc"],
            "cycle_token": "0xta",
            "net_usd": 0.8,
        },
    ]
    prov = _make_dummy_provenance(retained_fixture_dir)
    res = analyze_t010_persistence(rows, prov, endstates_path=None)

    gap_info = res["inter_tx_arrival_gap_analysis"]
    assert gap_info["pairs_total"] == 1
    assert gap_info["pairs_gap_le_1"] == 1
    assert gap_info["opportunity_continuity_status"] == "UNIDENTIFIABLE_FROM_GAPS_ALONE"
    assert "部分填单" in gap_info["counterexample_note"]
    assert "无原件证明前序套利必已完全闭合价差" in res["assembled_verdicts"]["gap_vs_persistence_verdict"]
    assert "无原件证明该机会跨块持续且无人竞争" in res["assembled_verdicts"]["gap_vs_persistence_verdict"]


def test_meaningful_qualified_evidence_zero_and_simulation_not_run(retained_fixture_dir):
    """测试修正项 3：
    输入缺乏 timed 3pool state 时，输入证据记为 0，模拟执行状态为 NOT_RUN，经济机会为 UNKNOWN；
    明确测量未执行，不硬写模拟数量或伪造 proof；
    有效判断从 actual input 派生，当注入合法 timed 状态时自动翻转。
    """
    rows_missing_timed = [
        {
            "tx_hash": "0xno_timed01",
            "block_number": 200,
            "swap_count": 3,
            "validation_status": "CONFIRMED",
            "pools": ["0xp1", "0xp2", "0xp3"],
            "tokens": ["0xt1", "0xt2", "0xt3"],
            "cycle_token": "0xt1",
            "net_usd": 0.5,
        }
    ]
    prov = _make_dummy_provenance(retained_fixture_dir)
    res = analyze_t010_persistence(rows_missing_timed, prov, endstates_path=None)

    mb = res["multi_block_persistence_audit"]
    assert mb["qualified_input_evidence_count"] == 0
    assert mb["simulation_execution_status"] == "NOT_RUN"
    assert mb["qualified_simulation_result"] == "NOT_RUN"
    assert mb["economic_opportunity_verdict"] == "UNKNOWN_MEASUREMENT_NOT_RUN"
    assert mb["input_evidence_verdict"] == "QUALIFIED_INPUT_EVIDENCE_ZERO"
    assert mb["minimum_evidence_checklist"]["timed_raw_3state"]["status"] == "MISSING"

    # 翻转测试：向输入中注入具备跨块 timed_raw_3state 的记录
    rows_with_timed = [
        {
            "tx_hash": f"0xtimed{i}",
            "block_number": 200 + i,
            "swap_count": 3,
            "validation_status": "CONFIRMED",
            "pools": ["0xp1", "0xp2", "0xp3"],
            "tokens": ["0xt1", "0xt2", "0xt3"],
            "cycle_token": "0xt1",
            "net_usd": 0.5,
            "timed_raw_3state": {"block_n": {}, "block_n_plus_1": {}},  # 具备跨块状态
        }
        for i in range(6)
    ]
    res_flipped = analyze_t010_persistence(rows_with_timed, prov, endstates_path=None, min_sample=5)
    assert res_flipped["multi_block_persistence_audit"]["qualified_input_evidence_count"] == 6
    assert "具备开展三腿跨块连续模拟的输入条件" in res_flipped["assembled_verdicts"]["persistence_verdict"]


def test_meaningful_18_getter_items_and_missing_executor_capability(retained_fixture_dir):
    """测试修正项 4：
    候选路线规划 6 项只读 × 3 池 = 18 项固定哈希身份调用；
    V3 元数据中缺失 tickSpacing 时标为 UNKNOWN_NOT_IN_METADATA_DO_NOT_GUESS，严禁猜测；
    fillcall 标为 PLANNED_MISSING_EXECUTOR_CAPABILITY，selector 为 None，对齐 2leg 执行器边界，不虚构方法。
    """
    rows = [
        {
            "tx_hash": "0xv3cand01",
            "block_number": 300,
            "swap_count": 3,
            "validation_status": "CONFIRMED",
            "pools": ["0xpoolA", "0xpoolB", "0xpoolC"],
            "tokens": ["0xtokA", "0xtokB", "0xtokC"],
            "cycle_token": "0xtokA",
            "net_usd": 2.5,
            "pool_details": {
                "0xpoolA": {"venue": "uniswap_v3", "is_v3": True, "hooks": None, "fee": 500, "token0": "0xtokA", "token1": "0xtokB"},
                "0xpoolB": {"venue": "uniswap_v3", "is_v3": True, "hooks": None, "fee": 3000, "token0": "0xtokB", "token1": "0xtokC"},
                "0xpoolC": {"venue": "uniswap_v3", "is_v3": True, "hooks": None, "fee": 10000, "token0": "0xtokC", "token1": "0xtokA"},
            },
        }
    ]
    prov = _make_dummy_provenance(retained_fixture_dir)
    res = analyze_t010_persistence(rows, prov, endstates_path=None)

    cands = res["measurement_expansion_candidates"]
    assert len(cands) == 1
    cand = cands[0]

    # 验证元数据中 tickSpacing 缺失标记，无猜测
    for p_meta in cand["pool_identity_metadatas"]:
        assert p_meta["tick_spacing_in_metadata"] == "UNKNOWN_NOT_IN_METADATA_DO_NOT_GUESS"

    # 验证 6 项 × 3 池 = 18 项固定哈希只读调用
    getter_bundle = cand["readonly_state_getter_bundle"]
    assert getter_bundle["total_readonly_calls"] == 18
    assert len(getter_bundle["getter_plan_18_items"]) == 18
    selectors_used = {item["selector"] for item in getter_bundle["getter_plan_18_items"]}
    assert len(selectors_used) == 6  # 6 种标准只读方法选择器

    # 验证 fillcall 包：严禁编造 executeTripleV3
    fillcall = cand["fillcall_bundle"]
    assert fillcall["status"] == "PLANNED_MISSING_EXECUTOR_CAPABILITY"
    assert fillcall["call_signature"] is None
    assert fillcall["selector"] is None
    assert fillcall["target_executor"] == "NONE_NO_3LEG_EXECUTOR_EXISTS"
    assert fillcall["engine_boundary_alignment"] == "ALIGNED_WITH_T010_TRIPACKETS_2LEG_EXECUTOR_BOUNDARY"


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
    池图谱哈希、代币图谱哈希以及起止闭环身份必须独立计算，不得混淆。
    """
    pools_a = ["0xP1", "0xP2", "0xP3"]
    tokens_a = ["0xT1", "0xT2", "0xT3"]
    cycle_a = "0xT1"

    pools_b = ["0xP1", "0xP2", "0xP4"]
    tokens_b = ["0xT1", "0xT2", "0xT3"]
    cycle_b = "0xT1"

    _, _, _, hash_a = compute_graph_identity(pools_a, tokens_a, cycle_a)
    _, _, _, hash_b = compute_graph_identity(pools_b, tokens_b, cycle_b)
    assert hash_a != hash_b, "不同池组合即使代币相同也必须产生不同的图谱哈希"

    cycle_c = "0xT2"
    _, _, _, hash_c = compute_graph_identity(pools_a, tokens_a, cycle_c)
    assert hash_a != hash_c, "不同起点代币必须产生不同的闭环哈希"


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

    valid_graph = validate_closed_3leg_graph(
        pools=["0xp1", "0xp2", "0xp3"],
        tokens=["0xt1", "0xt2", "0xt3"],
        cycle_token="0xt1",
    )
    assert valid_graph["is_valid_closed_graph"] is True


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
        },
        {
            "tx_hash": "0xdup01",
            "block_number": 105,
            "swap_count": 3,
            "validation_status": "CONFIRMED",
            "pools": ["0xp1", "0xp2", "0xp3"],
            "tokens": ["0xt1", "0xt2", "0xt3"],
            "cycle_token": "0xt1",
            "net_usd": 0.8,
        },
    ]
    prov = _make_dummy_provenance(retained_fixture_dir)
    res = analyze_t010_persistence(rows, prov, endstates_path=None)

    assert res["dataset_counters"]["duplicate_count"] == 1
    assert res["dataset_counters"]["conflicting_duplicates_count"] == 1
    assert len(res["conflicting_duplicates"]) == 1
    assert res["conflicting_duplicates"][0]["tx_hash"] == "0xdup01"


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
        }
    ]
    prov = _make_dummy_provenance(retained_fixture_dir)
    res = analyze_t010_persistence(rows, prov, endstates_path=None)

    assert res["multi_block_persistence_audit"]["trigger_qb_status"] == "UNKNOWN_NO_TRIGGER_EVENT"
    assert res["multi_block_persistence_audit"]["qb_plus_1_baseline_status"] == "UNKNOWN_MISSING_TRIGGER"


def test_full_pipeline_execution():
    """测试完整 pipeline 执行与输出产物落地。"""
    summary = run_pipeline()
    assert summary["dataset_counters"]["three_leg_count"] == 6640
    assert summary["dataset_counters"]["total_input_txs"] == 14458
    assert summary["multi_block_persistence_audit"]["qualified_input_evidence_count"] == 0
    assert summary["multi_block_persistence_audit"]["simulation_execution_status"] == "NOT_RUN"
    assert len(summary["measurement_expansion_candidates"]) == 3
    assert summary["financial_totals"]["negative_net_count"] == 457
    assert summary["financial_totals"]["unknown_net_count"] == 30
    assert Decimal(summary["financial_totals"]["observed_known_net_rate"]) == Decimal("69.993689")
    assert Decimal(summary["financial_totals"]["positive_known_rate"]) == Decimal("70.295887")
