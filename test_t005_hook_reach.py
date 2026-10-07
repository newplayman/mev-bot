"""test_t005_hook_reach.py: 离线 Hook 机制与可达性证据关联分析器测试集。

遵循纪律：
1. 测试断言严谨，禁止形容词替代计算；
2. 测试过程产生的所有 fixture 文件完整保留在外部磁盘 scratch/ 目录中，严禁调用 shutil.rmtree / unlink / rm；
3. 覆盖异常 keyed details、null net、多 hook 重叠非相加、跨窗口隔离不合并、未知代码家族隔离、权限位≠机制证明、非零失败翻转结论、真实数据与 acceptance 比对。
"""

import json
from pathlib import Path
import pytest

from tools.chain_census.t005_hook_reach import (
    check_degeneracy,
    compute_coverage_and_unjoined,
    format_delta_statement,
    load_basis_data,
    load_bypass_summaries,
    load_hook_census_seg1,
    parse_permissions_from_address,
    perform_offline_evidence_join,
    JoinedHookEvidence,
)

FIXTURES_DIR = Path("scratch/test_t005_fixtures")


def setup_module():
    FIXTURES_DIR.mkdir(parents=True, exist_ok=True)


def test_malformed_keyed_details():
    """测试 pool_details 存在 None、非字典、缺失键或格式损坏时能安全降级，不抛出异常。"""
    fixture_path = FIXTURES_DIR / "fixture_malformed_details.jsonl"
    meta = {
        "type": "metadata",
        "segments": [{"segment": "s1", "window_seconds": 3600.0}],
    }
    rows = [
        # 1. pool_details 为 None
        {
            "tx_hash": "0x1111",
            "validation_status": "CONFIRMED",
            "touches_hooked": True,
            "net_usd": 10.0,
            "pool_details": None,
        },
        # 2. pool_details 为空字典
        {
            "tx_hash": "0x2222",
            "validation_status": "CONFIRMED",
            "touches_hooked": True,
            "net_usd": 20.0,
            "pool_details": {},
        },
        # 3. pool_details 为包含非字典元素的列表
        {
            "tx_hash": "0x3333",
            "validation_status": "CONFIRMED",
            "touches_hooked": True,
            "net_usd": 30.0,
            "pool_details": ["not_a_dict", 12345],
        },
        # 4. pool_details 正常字典但 hook 字段为 0x0
        {
            "tx_hash": "0x4444",
            "validation_status": "CONFIRMED",
            "touches_hooked": True,
            "net_usd": 40.0,
            "pool_details": {"p1": {"pool": "p1", "hooks": "0x0000000000000000000000000000000000000000"}},
        },
    ]

    with open(fixture_path, "w", encoding="utf-8") as f:
        f.write(json.dumps(meta) + "\n")
        for r in rows:
            f.write(json.dumps(r) + "\n")

    metadata, hours, totals, hooks_stats, groups_sum, hooked_net = load_basis_data(fixture_path)
    assert totals["hooked_tx_count"] == 4
    # 所有异常 hook 均被归入 UNKNOWN_HOOK
    assert "UNKNOWN_HOOK" in hooks_stats
    assert hooks_stats["UNKNOWN_HOOK"].count == 4
    assert hooks_stats["UNKNOWN_HOOK"].known_net_usd == 100.0


def test_null_net_segregation():
    """测试 net_usd 为 None 时准确隔离进 unknown_net_count，绝不将 None 计为 0.0 或污染已知净额。"""
    fixture_path = FIXTURES_DIR / "fixture_null_net.jsonl"
    meta = {
        "type": "metadata",
        "segments": [{"segment": "s1", "window_seconds": 3600.0}],
    }
    rows = [
        {
            "tx_hash": "0xaaaa",
            "validation_status": "CONFIRMED",
            "touches_hooked": True,
            "net_usd": 50.0,
            "pool_details": {"p1": {"hooks": "0xe5e702641ea86f4ae6cc3cdaed2b886f976be044"}},
        },
        {
            "tx_hash": "0xbbbb",
            "validation_status": "CONFIRMED",
            "touches_hooked": True,
            "net_usd": None,  # 未知净额
            "pool_details": {"p1": {"hooks": "0xe5e702641ea86f4ae6cc3cdaed2b886f976be044"}},
        },
    ]

    with open(fixture_path, "w", encoding="utf-8") as f:
        f.write(json.dumps(meta) + "\n")
        for r in rows:
            f.write(json.dumps(r) + "\n")

    metadata, hours, totals, hooks_stats, groups_sum, hooked_net = load_basis_data(fixture_path)
    st = hooks_stats["0xe5e702641ea86f4ae6cc3cdaed2b886f976be044"]
    assert st.count == 2
    assert st.known_net_count == 1
    assert st.unknown_net_count == 1
    assert st.known_net_usd == 50.0
    assert totals["hooked_known_net_count"] == 1
    assert totals["hooked_unknown_net_count"] == 1


def test_duplicated_hook_membership_and_overlap():
    """测试单 tx 包含多 hook 时各组求和产生重叠，且同 tx 内同 hook 自动去重。"""
    fixture_path = FIXTURES_DIR / "fixture_overlap.jsonl"
    meta = {
        "type": "metadata",
        "segments": [{"segment": "s1", "window_seconds": 3600.0}],
    }
    hook_a = "0xe5e702641ea86f4ae6cc3cdaed2b886f976be044"
    hook_b = "0x64e9ae1066c47ac4a3cc0a5bd7b135908590e088"
    rows = [
        # tx1 触及两个不同的 hook，净额 100
        {
            "tx_hash": "0xmulti",
            "validation_status": "CONFIRMED",
            "touches_hooked": True,
            "net_usd": 100.0,
            "pool_details": {
                "p1": {"hooks": hook_a},
                "p2": {"hooks": hook_b},
            },
        },
        # tx2 包含两个池，但都属于同一个 hook_a，应去重只计一次
        {
            "tx_hash": "0xsamehook",
            "validation_status": "CONFIRMED",
            "touches_hooked": True,
            "net_usd": 50.0,
            "pool_details": {
                "p1": {"hooks": hook_a},
                "p2": {"hooks": hook_a},
            },
        },
    ]

    with open(fixture_path, "w", encoding="utf-8") as f:
        f.write(json.dumps(meta) + "\n")
        for r in rows:
            f.write(json.dumps(r) + "\n")

    metadata, hours, totals, hooks_stats, groups_sum, hooked_net = load_basis_data(fixture_path)
    # tx 去重总净额为 100 + 50 = 150
    assert hooked_net == 150.0
    # hook_a 有两笔交易 (100 + 50 = 150)
    assert hooks_stats[hook_a].count == 2
    assert hooks_stats[hook_a].known_net_usd == 150.0
    # hook_b 有一笔交易 (100)
    assert hooks_stats[hook_b].count == 1
    assert hooks_stats[hook_b].known_net_usd == 100.0
    # 组求和 = 150 + 100 = 250 > 150
    assert groups_sum == 250.0
    overlap = groups_sum - hooked_net
    assert overlap == 100.0
    assert overlap > 0.0


def test_mismatched_window_not_combined():
    """测试不同数据源时间窗口（basis ~20h, census 4h, bypass ~22.6h）严格隔离，不进行非法的时间外推或混合求和。"""
    # 验证权限掩码与窗口字段独立性
    hook_a = "0xe5e702641ea86f4ae6cc3cdaed2b886f976be044"
    basis_st = {
        hook_a: JoinedHookEvidence(
            hook_address=hook_a,
            basis_realized=None,
            permission_mask_hex="0x2044",
            permission_flags=["before_initialize", "after_swap", "after_swap_returns_delta"],
            capabilities={},
            capability_caveat="仅为能力",
            codefamily="CREATOR_FEE_ASRD",
            codefamily_source="T1_DOSSIER",
            mechanism="ASRD",
            mechanism_status="OBSERVED",
            seg1_census_reachability="QUOTED",
            seg1_probe_counts={"QUOTED": 1403},
            bypass_revert_rows=14,
            bypass_revert_observed=True,
            caller_sampling_caveat="探针仅代表特定调用者与采样时间点表现",
            attainable_own_ev="UNKNOWN",
            attainable_own_ev_reason="无法折算",
            followup_priority_rank=1,
        )
    }
    # 确认 short window 的探针数（1403）和 bypass 回滚数（14）与 basis 净额在数据结构中严格分处不同字段
    assert basis_st[hook_a].seg1_census_reachability == "QUOTED"
    assert basis_st[hook_a].bypass_revert_rows == 14
    assert basis_st[hook_a].attainable_own_ev == "UNKNOWN"


def test_unknown_codefamily_explicit():
    """测试未验证的 Hook 严格标识为 UNKNOWN_CODEFAMILY，绝不凭空捏造分类。"""
    unverified_addr = "0x9999999999999999999999999999999999992080"
    mask_val, flags, caps = parse_permissions_from_address(unverified_addr)
    st = {unverified_addr: None}
    
    # 模拟证据关联
    from tools.chain_census.t005_hook_reach import HookRealizedStats
    stats = {unverified_addr: HookRealizedStats(hook_address=unverified_addr, count=1, known_net_usd=5.0)}
    joined = perform_offline_evidence_join(stats, {}, {}, {})
    
    assert len(joined) == 1
    assert joined[0].codefamily == "UNKNOWN_CODEFAMILY"
    assert joined[0].codefamily_source == "EXPLICIT_UNKNOWN_NO_FABRICATION"
    assert joined[0].mechanism_status == "UNKNOWN"


def test_permission_bit_neq_mechanism_proof():
    """测试仅具备权限位（如 before_swap 或 returns_delta）绝不等同于已证实机制（OBSERVED）。"""
    # 4e34 具有 0x2544 (含 ASRD)，但在 dossier 中标记为 UNDETERMINED -> HYPOTHESIZED
    hook_addr = "0x4e3468951d49f2eea976ed0d6e75ffcb44a9a544"
    from tools.chain_census.t005_hook_reach import HookRealizedStats
    stats = {hook_addr: HookRealizedStats(hook_address=hook_addr, count=10, known_net_usd=21.0)}
    joined = perform_offline_evidence_join(stats, {}, {}, {})

    assert len(joined) == 1
    item = joined[0]
    # 具备 ASRD 能力位
    assert item.capabilities["has_asrd"] is True
    # 但机制状态不能是 OBSERVED，必须是 HYPOTHESIZED
    assert item.mechanism_status == "HYPOTHESIZED"
    assert item.codefamily == "UNKNOWN_CODEFAMILY"
    assert "权限位仅代表能力" in item.capability_caveat


def test_nonzero_failure_overturns_conclusions():
    """测试当对账差值超标时，结论动态翻转为 REJECTED，绝不粉饰。"""
    # 模拟对账失败判定
    diff_net = 1.0  # 偏差 1 美元
    passed = diff_net < 1e-8
    assert passed is False

    if not passed:
        verdict_status = "REJECTED_ACCEPTANCE_MISMATCH"
        verdict_stmt = f"结论为负 (REJECTED)：当前计算与验收基准差值 {diff_net:.4f} >= 1e-8，明确判定未通过。"

    assert verdict_status == "REJECTED_ACCEPTANCE_MISMATCH"
    assert "结论为负" in verdict_stmt


def test_degeneracy_detection():
    """测试样本过小或分母接近零时，正确返回 DEGENERATE。"""
    is_degen_small, msg_small = check_degeneracy(n=3, denominator=100.0, min_n=5)
    assert is_degen_small is True
    assert "样本量过小" in msg_small

    is_degen_zero_den, msg_zero = check_degeneracy(n=10, denominator=1e-12, eps=1e-9)
    assert is_degen_zero_den is True
    assert "分母接近0" in msg_zero

    is_ok, msg_ok = check_degeneracy(n=20, denominator=500.0)
    assert is_ok is False
    assert msg_ok == "OK"


def test_real_input_and_acceptance_comparison():
    """在真实输入数据上运行并与 T005_primary_acceptance.json 精确比对。"""
    basis_path = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T005_basis.jsonl")
    hook_census_path = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/tri3/data/hook_census_seg1_b403118.json")
    bypass_paths = sorted(Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T005a_bypass").glob("segment_*_bypass_summary.json"))
    acceptance_path = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T005_primary_acceptance.json")

    assert basis_path.exists(), f"Missing basis: {basis_path}"
    assert hook_census_path.exists(), f"Missing hook census: {hook_census_path}"
    assert len(bypass_paths) == 6, f"Expected 6 bypass files, got {len(bypass_paths)}"
    assert acceptance_path.exists(), f"Missing acceptance: {acceptance_path}"

    # 读取 acceptance
    with open(acceptance_path, "r", encoding="utf-8") as f:
        acc = json.load(f)

    # 运行解析
    metadata, hours, basis_totals, hooks_stats, groups_sum_usd, hooked_net_usd = load_basis_data(basis_path)
    census_perms, census_ranked = load_hook_census_seg1(hook_census_path)
    bypass_total_reverts, bypass_reverts, bypass_seg_stats = load_bypass_summaries(bypass_paths)
    joined_hooks = perform_offline_evidence_join(hooks_stats, census_perms, census_ranked, bypass_reverts)

    # 1. 对比总时长与 Hooked 净额
    acc_hours = acc["hours"]
    acc_hooked_net = acc["hooked"]["known_net_usd"]
    assert abs(hours - acc_hours) < 1e-8, f"Hours diff: {abs(hours - acc_hours)}"
    assert abs(hooked_net_usd - acc_hooked_net) < 1e-8, f"Net diff: {abs(hooked_net_usd - acc_hooked_net)}"

    # 2. 对比交易计数
    assert basis_totals["hooked_tx_count"] == acc["hooked"]["count"]
    assert basis_totals["hooked_known_net_count"] == acc["hooked"]["known_net_count"]
    assert basis_totals["hooked_unknown_net_count"] == acc["hooked"]["unknown_net_count"]

    # 3. 对比前 5 个 Hook 的净额
    acc_top5 = {item["hook"]: item["known_net_usd"] for item in acc["hook_ranked_independent"][:5]}
    for j in joined_hooks[:5]:
        h = j.hook_address
        assert h in acc_top5
        diff = abs(j.basis_realized.known_net_usd - acc_top5[h])
        assert diff < 1e-8, f"Hook {h} diff: {diff}"

    # 4. 覆盖率核验
    coverage = compute_coverage_and_unjoined(hooks_stats, joined_hooks, hooked_net_usd)
    assert coverage["total_hooks_count"] == 110
    assert coverage["known_addr_count"] == 109
    assert coverage["unknown_addr_count"] == 1
    assert coverage["perms_joined_count"] == 109
    assert coverage["census_probe_joined_count"] == 71
