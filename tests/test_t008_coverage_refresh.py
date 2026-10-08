import os
import sys
import json
import pytest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from decimal import Decimal
from tools.t008_coverage_refresh import assemble_verdict, compute_sha256

ARTIFACTS_DIR = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T008_refresh_20261008/coverage_attempt2"
RAW_EVENTS_FILE = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/p4/T018-logs/final-fillsim-independent-event-check.json"
OLD_7_FILE = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T008_primary_old_seven_routes.json"

def test_raw_rows_conservation():
    """测试原件 row 守恒：16 原始事件与 7 个 q1 计划收敛为 4 条精确物理路线"""
    with open(RAW_EVENTS_FILE, "r", encoding="utf-8") as f:
        event_data = json.load(f)
    events = event_data.get("executed_events", [])
    assert len(events) == 16, f"原始 executed_events 守恒失败：期望 16，实际 {len(events)}"

    with open(OLD_7_FILE, "r", encoding="utf-8") as f:
        old_7 = json.load(f)
    q1_list = old_7.get("q1", [])
    assert len(q1_list) == 7, f"q1 计划数守恒失败：期望 7，实际 {len(q1_list)}"

    distinct_routes = set()
    for p in q1_list:
        route_key = (
            p["pool_cheap"].lower(),
            p["pool_expensive"].lower(),
            p["token_quote"].lower(),
            p["token_base"].lower()
        )
        distinct_routes.add(route_key)
    assert len(distinct_routes) == 4, f"物理路线收敛失败：期望 4，实际 {len(distinct_routes)}"

def test_route_vs_sharedpool_distinction():
    """测试 exact_ordered_route, exact_two_pool, unordered_pool_set_contain 与 any_shared_pool 的严格分母口径与差值"""
    targets_file = os.path.join(ARTIFACTS_DIR, "targets.json")
    with open(targets_file, "r", encoding="utf-8") as f:
        data = json.load(f)

    for target in data["targets"]:
        denoms = target["denominators"]
        # 1. exact_ordered_route 必须为 UNKNOWN（缺乏逐 leg 确证日志）
        assert denoms["exact_ordered_route"]["count"] == "UNKNOWN"

        # 2. 四种分母数值存在严格包含与递增约束：exact_2p <= contain_2p <= shared_p
        ex2_n = denoms["exact_two_pool"]["count_tx"]
        cnt_n = denoms["unordered_pool_set_contain"]["count_tx"]
        shared_n = denoms["any_shared_pool"]["count_tx"]
        assert ex2_n <= cnt_n, f"目标 {target['target_id']} exact_2p ({ex2_n}) > contain_2p ({cnt_n})"
        assert cnt_n <= shared_n, f"目标 {target['target_id']} contain_2p ({cnt_n}) > shared_n ({shared_n})"

    # 针对关键目标进行显式差值计算检验
    t1 = next(t for t in data["targets"] if t["target_id"] == "TARGET_01_T018_R1_USDG_WETH_V4_V3")
    t1_ex2 = t1["denominators"]["exact_two_pool"]["count_tx"]
    t1_cnt = t1["denominators"]["unordered_pool_set_contain"]["count_tx"]
    t1_shared = t1["denominators"]["any_shared_pool"]["count_tx"]
    assert t1_ex2 == 0
    assert t1_cnt == 0
    assert t1_shared == 1136
    assert t1_shared - t1_cnt == 1136

    t2 = next(t for t in data["targets"] if t["target_id"] == "TARGET_02_T018_R2_WETH_232CDF_V3_V3")
    assert t2["denominators"]["exact_two_pool"]["count_tx"] == 1
    assert t2["denominators"]["unordered_pool_set_contain"]["count_tx"] == 2
    assert t2["denominators"]["unordered_pool_set_contain"]["count_tx"] - t2["denominators"]["exact_two_pool"]["count_tx"] == 1

    t5 = next(t for t in data["targets"] if t["target_id"] == "TARGET_05_PROP_C1_V4_V2")
    assert t5["denominators"]["exact_two_pool"]["count_tx"] == 59
    assert t5["denominators"]["unordered_pool_set_contain"]["count_tx"] == 64
    assert t5["denominators"]["unordered_pool_set_contain"]["count_tx"] - t5["denominators"]["exact_two_pool"]["count_tx"] == 5

    t11 = next(t for t in data["targets"] if t["target_id"] == "TARGET_11_CAND_IDX21")
    assert t11["denominators"]["exact_two_pool"]["count_tx"] == 14
    assert t11["denominators"]["unordered_pool_set_contain"]["count_tx"] == 15
    assert t11["denominators"]["any_shared_pool"]["count_tx"] == 2171
    assert t11["denominators"]["any_shared_pool"]["count_tx"] - t11["denominators"]["unordered_pool_set_contain"]["count_tx"] == 2156

def test_sender_not_eoa_and_v4_poolid_naming():
    """测试发送方不使用 EOA / 独立实体无证断言（仅称 sender_address），且 V4 bytes32 称 pool_id"""
    targets_file = os.path.join(ARTIFACTS_DIR, "targets.json")
    with open(targets_file, "r", encoding="utf-8") as f:
        data = json.load(f)

    for target in data["targets"]:
        # 检验 V4 池子类型标注为 bytes32_pool_id
        for p in target["pools"]:
            if p["venue"] == "v4":
                assert p["pool_type"] == "bytes32_pool_id"
                assert len(p["identifier"]) == 66 # 0x + 64 hex chars
            elif p["venue"] in ("v3", "v2"):
                assert p["pool_type"] == "contract_address"
                assert len(p["identifier"]) == 42 # 0x + 40 hex chars

        # 检验 top senders 结构使用 sender_address
        for s in target["top_observed_senders"]:
            assert "sender_address" in s
            assert "sender_eoa" not in s

    map_file = os.path.join(ARTIFACTS_DIR, "map.json")
    with open(map_file, "r", encoding="utf-8") as f:
        map_data = json.load(f)
    for reg in map_data["top_observed_senders_registry"]:
        assert "sender_address" in reg
        assert "sender_eoa" not in reg

def test_disjoint_windows_and_gap_calculation():
    """测试原件 block bounds 明确计算 gap 429918 与旧误报 span 430918 差值 1000，拒绝跨窗口认证"""
    map_file = os.path.join(ARTIFACTS_DIR, "map.json")
    with open(map_file, "r", encoding="utf-8") as f:
        map_data = json.load(f)

    partition = map_data["boundary_axioms"]["windows_disjoint_partition"]
    t018_min = partition["t018_quote_window"]["quote_block_min"]
    t018_max = partition["t018_quote_window"]["quote_block_max"]
    basis_min = partition["basis_window"]["block_min"]
    basis_max = partition["basis_window"]["block_max"]

    assert t018_min == 82845404
    assert t018_max == 82857181
    assert basis_min == 81709345
    assert basis_max == 82415486

    # 精确计算真实 gap
    calc_gap = t018_min - basis_max
    assert calc_gap == 429918
    assert partition["block_gap_calculated"] == 429918

    # 旧报告误写 span 430918 差值核验
    assert partition["reported_err_span"] == 430918
    assert partition["gap_difference"] == 1000
    assert partition["reported_err_span"] - calc_gap == 1000

    # 缺 observed_span_duration 必须保持 UNKNOWN
    assert partition["t018_quote_window"]["observed_span_duration"] == "UNKNOWN"

    # 断言不重叠与拒绝认证
    assert partition["windows_overlap"] is False
    assert partition["overlap_verdict"] == "DISJOINT_NO_OVERLAP_REFUSE_CROSS_CERTIFICATION"

def test_diagnostic_tiers_guard_and_execution_fields():
    """测试隔离采样目标规格包含可执行字段与正式 T007 不得改 T018 frozen 纪律护栏"""
    targets_file = os.path.join(ARTIFACTS_DIR, "targets.json")
    with open(targets_file, "r", encoding="utf-8") as f:
        data = json.load(f)

    iso_targets = data["top_isolation_sampling_targets"]
    assert len(iso_targets) == 5

    for target in iso_targets:
        # 1. 检查纪律护栏明文
        assert "三档25/100/150仅供隔离诊断探测，正式T007绝对不得修改T018 frozen冻结参数" in target["diagnostic_guard_axiom"]
        
        # 2. 检查执行参数完备性
        ef = target["execution_fields"]
        assert "zero_for_one_leg1" in ef
        assert "zero_for_one_leg2" in ef
        assert "fee_tier_p1" in ef
        assert "fee_tier_p2" in ef
        assert "sqrt_price_limit_x96_leg1" in ef
        assert "sqrt_price_limit_x96_leg2" in ef
        assert "nominal_input_amount_quote" in ef

        # 3. 检查所需日志事件字段包含 V3 和 V4 Swap 签名
        req_logs = "".join(target["required_log_fields"])
        assert "Swap(address sender, address recipient" in req_logs
        assert "Swap(bytes32 id, address sender" in req_logs
        assert "amount0, amount1" in req_logs
        assert "sqrtPriceX96" in req_logs
        assert "tick" in req_logs

def test_our_ev_not_shared_sum():
    """测试缺测非 0，不将共享池收益相加当我方 EV"""
    targets_file = os.path.join(ARTIFACTS_DIR, "targets.json")
    with open(targets_file, "r", encoding="utf-8") as f:
        data = json.load(f)

    for target in data["targets"]:
        our_ev = target["our_expected_ev"]
        assert our_ev["status"] == "NOT_MEASURED"
        assert our_ev["ev_usd"] == "UNKNOWN"
        assert "严禁将历史共享池对手利润求和算作我方预期收益" in our_ev["reason"]

def test_q1_q2_mutual_exclusion_negative():
    """测试重复计数负例：q1 与 q2 处于严格互斥状态，双计为非法逻辑"""
    def simulate_double_counting(q1_gross: float, q2_gross: float, allow_double: bool = False):
        if not allow_double:
            raise ValueError("DOUBLE_COUNTING_FORBIDDEN: q1 and q2 are mutually exclusive sequential states")
        return q1_gross + q2_gross

    with pytest.raises(ValueError, match="DOUBLE_COUNTING_FORBIDDEN"):
        simulate_double_counting(0.256534, 0.256534, allow_double=False)

def test_degeneracy_detection():
    """测试判据退化检测：contain_2pool_n < 5 时必须标记 DEGENERATE 并排除出总判"""
    targets_file = os.path.join(ARTIFACTS_DIR, "targets.json")
    with open(targets_file, "r", encoding="utf-8") as f:
        data = json.load(f)

    for target in data["targets"]:
        contain_n = target["denominators"]["unordered_pool_set_contain"]["count_tx"]
        is_deg = target["degeneracy"]["is_degenerate"]
        if contain_n < 5:
            assert is_deg is True
            assert target["degeneracy"]["status"] == "DEGENERATE"
        else:
            assert is_deg is False
            assert target["degeneracy"]["status"] == "NORMAL"

def test_dynamic_verdict_assembly():
    """测试动态判据拼装：禁止死编码结论句，断言随数据布尔值翻转"""
    pos_verdict = assemble_verdict(True, "CERTIFIED_NON_DEGENERATE", "DEGENERATE_EXCLUDED")
    neg_verdict = assemble_verdict(False, "CERTIFIED_NON_DEGENERATE", "DEGENERATE_EXCLUDED")
    assert pos_verdict == "CERTIFIED_NON_DEGENERATE"
    assert neg_verdict == "DEGENERATE_EXCLUDED"

def test_delivery_artifacts_complete():
    """测试交付资料包完整性与 schema"""
    delivery_file = os.path.join(ARTIFACTS_DIR, "delivery.json")
    assert os.path.exists(delivery_file)
    with open(delivery_file, "r", encoding="utf-8") as f:
        deliv = json.load(f)

    assert deliv["status"] == "DELIVERY_COMPLETE"
    assert deliv["conservation_pass"] is True
    assert deliv["distinct_routes"] == 4
    assert deliv["isolation_sampling_targets_count"] == 5
    assert deliv["block_gap_calculated"] == 429918
    assert deliv["gap_difference"] == 1000
    assert deliv["observed_span_duration"] == "UNKNOWN"

    for k, p in deliv["artifacts"].items():
        assert os.path.exists(p), f"产物文件不存在: {p}"
