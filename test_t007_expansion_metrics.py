#!/usr/bin/env python3
"""T007 Expansion Metrics 单元与回归测试套件.

包含:
1. bool_nan_prices_times (类型防守，bool/nan/inf 安全返回 None)
2. missing_gas_never_zero (缺 gas 判定 UNKNOWN，绝不 0 替代)
3. rootgas_mismatches_not_self_label (gas identity 不匹配拒绝 self-label)
4. duplicate_conflicts_ambiguous (歧义检测，拒绝 last-wins)
5. q_offset_no_add (q+1 与 q+2 互斥独立绝不相加)
6. unknown_preplan_preserves_known_subset (存在 preplan_unknown 时保留已知子集诊断)
7. dedup_same_candidate_cost (去重选用同一 candidate 的 gross 与 gas，禁止 cross-row 组合)
8. degeneracy_detection (分母为0或样本过小标记 DEGENERATE 并排除总判)
9. sequential_comparison_semantics (验证基线与扩展组对比语义及非同期算术差)
10. actual_old_t018_input_case (验证老 T018 block-final 输入精确匹配 frozen report，无重分类造假)
11. supervisor_returncode_exit_compatibility_and_rejections (returncode/exit兼容性，缺失fillsim/bool/float退出码拒绝，短lastalive与虚增ended拒绝)
12. gasjoin_strict_validations_and_fakegas_rejection (伪造VALID/rootraw与declaredint不等拒绝，noncanonical/non-rpc_ok/非20字节地址/非32字节哈希拒绝)
"""

from __future__ import annotations

import json
import os
import tarfile
import tempfile
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from tools.chain_census.t007_expansion_metrics import (
    analyze_single_mode,
    check_degeneracy,
    compare_two_modes,
    decode_raw_hex_gas,
    decimal_value,
    extract_child_exit_code,
    is_valid_32byte_hash,
    is_valid_even_hex,
    is_valid_hex_address,
    join_tracegas_index,
    parse_request_gas_limit,
    parse_supervisor_data,
    validate_hex_gas,
    validate_tracegas_event_row,
)


FROZEN_LOGS_DIR = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/p4/T018-logs")
FROZEN_ANALYSIS_PATH = FROZEN_LOGS_DIR / "final-fillsim-analysis-v2/analysis.json"
FROZEN_RESULTS_DIR = FROZEN_LOGS_DIR / "final-shadow-results"


def get_retained_tmpdir(prefix: str = "t007_fixture_") -> Path:
    """创建并保留外部临时目录 (不清理，符合外部 TMPDIR 规则)。"""
    return Path(tempfile.mkdtemp(prefix=prefix))


def test_bool_nan_prices_times():
    """测试 bool、NaN、Infinity 等非法类型防守。"""
    # 1. bool 严禁被误当成数字 1 或 0
    assert decimal_value(True) is None
    assert decimal_value(False) is None
    assert decimal_value("True") is None
    assert decimal_value("False") is None

    # 2. NaN 与 Inf
    assert decimal_value("nan") is None
    assert decimal_value("NaN") is None
    assert decimal_value("inf") is None
    assert decimal_value("-inf") is None
    assert decimal_value(float("nan")) is None
    assert decimal_value(float("inf")) is None

    # 3. gas 校验防守
    gas_int, raw_s, status = validate_hex_gas(True)
    assert gas_int is None
    assert status == "INVALID_TYPE_BOOL"

    gas_int, raw_s, status = validate_hex_gas(False)
    assert gas_int is None
    assert status == "INVALID_TYPE_BOOL"


def test_missing_gas_never_zero():
    """测试缺失 gas 时判定为 MISSING_GAS / UNKNOWN，绝不替代为 0。"""
    gas_int, raw_s, status = validate_hex_gas(None)
    assert gas_int is None
    assert status == "MISSING_GAS"

    gas_int, raw_s, status = validate_hex_gas("0x")
    assert gas_int is None
    assert status == "EMPTY_HEX_BODY"

    gas_int, raw_s, status = validate_hex_gas("not_a_hex")
    assert gas_int is None
    assert status == "INVALID_HEX_PREFIX"


def test_rootgas_mismatches_not_self_label():
    """测试 gas limit identity 不匹配时拒绝自标 MATCHED。"""
    tmp = get_retained_tmpdir("t007_rootgas_test_")
    cand_path = tmp / "candidates.jsonl"
    fillsim_path = tmp / "fillsim.jsonl"
    config_path = tmp / "config.json"
    tracegas_path = tmp / "tracegas.jsonl"

    token_q = "0x0bd7d308f8e1639fab988df18a8011f41eacad73"
    token_b = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"
    from_addr = "0x" + "1" * 40
    to_addr = "0x" + "2" * 40
    b_hash = "0x" + "a" * 64

    config_path.write_text(json.dumps({
        "quote_tokens": {token_q: 18, token_b: 6}
    }), encoding="utf-8")

    # 构建 candidate (gas_limit = 700000 = 0xab550)
    cand_row = {
        "candidate_seq": 1,
        "record": "plan_built",
        "quote_block": 100,
        "gas_limit": 700000,
        "max_fee_per_gas": 100000000,
        "eth_usd": "2500.0",
        "quote_token_usd": "1.0",
        "plan": {"tokenQuote": token_q, "tokenBase": token_b},
        "candidate_order": {"arb_plan": {"tokenQuote": token_q, "tokenBase": token_b}},
    }
    cand_path.write_text(json.dumps(cand_row) + "\n", encoding="utf-8")

    # 构建 fillsim (gas = 0xab550)
    sim_row = {
        "schema": "shadow_fillsim_result_v1",
        "candidate_seq": 1,
        "quote_block": 100,
        "target_block": 101,
        "target_block_hash": b_hash,
        "pipeline": "test-mode",
        "from": from_addr,
        "to": to_addr,
        "gas": "0xab550",
        "calldata": "0x1234",
        "outcome": "ARBEXECUTED",
        "eth_call_outcome": "RETURNED",
        "events": [{
            "kind": "ArbExecuted",
            "token_quote": token_q,
            "token_base": token_b,
            "realized_profit_quote_raw": "1000000000000000000",
        }],
    }
    run_end_row = {
        "schema": "shadow_fillsim_run_end_v1",
        "complete": True,
        "incomplete_rows": 0,
    }
    fillsim_path.write_text(json.dumps(sim_row) + "\n" + json.dumps(run_end_row) + "\n", encoding="utf-8")

    # 构建 tracegas sidecar: gas_limit_int 为 500000 (不匹配 700000)
    import hashlib
    cd_sha = hashlib.sha256("0x1234".encode("utf-8")).hexdigest()
    trace_row = {
        "schema": "t007_tracegas_event_v1",
        "call_data_sha256": cd_sha,
        "block_hash": b_hash,
        "from": from_addr,
        "to": to_addr,
        "gas_limit_int": 500000,  # 故意不同
        "root_gas_used_raw": "0x249f0",
        "root_gas_used_int": 150000,
        "require_canonical": True,
        "rpc_ok": True,
    }
    tracegas_path.write_text(json.dumps(trace_row) + "\n", encoding="utf-8")

    res = analyze_single_mode(
        label="test-mode",
        candidate_path=cand_path,
        fillsim_path=fillsim_path,
        plan_config_path=config_path,
        effective_seconds=Decimal(3600),
        tracegas_path=tracegas_path,
    )

    q1 = res["gross"]["by_offset"]["q+1"]
    # 验证同一 candidate 选出来的 gas 未被标记为 valid 整数 (因为 identity mismatch)
    assert q1["dedup_same_candidate_gas_sum"] is None


def test_duplicate_conflicts_ambiguous():
    """测试 tracegas 索引冲突时标记为 ambiguous，绝不采用 last-wins。"""
    cd_sha = "a" * 64
    b_hash = "b" * 64
    f_addr = "0x" + "1" * 40
    t_addr = "0x" + "2" * 40

    row1 = {
        "call_data_sha256": cd_sha,
        "block_hash": b_hash,
        "from": f_addr,
        "to": t_addr,
        "gas_limit_int": 500000,
        "root_gas_used_raw": "0x186a0",
        "root_gas_used_int": 100000,
        "require_canonical": True,
        "rpc_ok": True,
    }
    row2 = {
        "call_data_sha256": cd_sha,
        "block_hash": b_hash,
        "from": f_addr,
        "to": t_addr,
        "gas_limit_int": 500000,
        "root_gas_used_raw": "0x30d40",
        "root_gas_used_int": 200000,
        "require_canonical": True,
        "rpc_ok": True,
    }

    index, ambiguous = join_tracegas_index([row1, row2])
    key = (cd_sha, b_hash, f_addr, t_addr)
    assert key in ambiguous
    assert key not in index



def test_q_offset_no_add():
    """测试 q+1 与 q+2 互斥独立，绝不相加合并为“产品总计”。"""
    tmp = get_retained_tmpdir("t007_noadd_test_")
    cand_path = tmp / "candidates.jsonl"
    fillsim_path = tmp / "fillsim.jsonl"
    config_path = tmp / "config.json"

    token_q = "0x0bd7d308f8e1639fab988df18a8011f41eacad73"
    token_b = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"
    config_path.write_text(json.dumps({"quote_tokens": {token_q: 18, token_b: 6}}), encoding="utf-8")

    # 1 笔 built candidate
    cand_row = {
        "candidate_seq": 1,
        "record": "plan_built",
        "quote_block": 100,
        "quote_token_usd": "2.0",
        "candidate_order": {"arb_plan": {"tokenQuote": token_q, "tokenBase": token_b}},
    }
    cand_path.write_text(json.dumps(cand_row) + "\n", encoding="utf-8")

    # q+1 ArbExecuted, q+2 ArbExecuted
    sim1 = {
        "schema": "shadow_fillsim_result_v1",
        "candidate_seq": 1,
        "target_block": 101,
        "pipeline": "test-mode",
        "outcome": "ARBEXECUTED",
        "eth_call_outcome": "RETURNED",
        "events": [{
            "kind": "ArbExecuted",
            "token_quote": token_q,
            "token_base": token_b,
            "realized_profit_quote_raw": "1000000000000000000",  # 1 quote = 2 USD
        }],
    }
    sim2 = {
        "schema": "shadow_fillsim_result_v1",
        "candidate_seq": 1,
        "target_block": 102,
        "pipeline": "test-mode",
        "outcome": "ARBEXECUTED",
        "eth_call_outcome": "RETURNED",
        "events": [{
            "kind": "ArbExecuted",
            "token_quote": token_q,
            "token_base": token_b,
            "realized_profit_quote_raw": "1000000000000000000",  # 1 quote = 2 USD
        }],
    }
    run_end = {"schema": "shadow_fillsim_run_end_v1", "complete": True}
    fillsim_path.write_text("\n".join([json.dumps(sim1), json.dumps(sim2), json.dumps(run_end)]) + "\n", encoding="utf-8")

    res = analyze_single_mode(
        label="test-mode",
        candidate_path=cand_path,
        fillsim_path=fillsim_path,
        plan_config_path=config_path,
        effective_seconds=Decimal(3600),
    )

    gross = res["gross"]
    assert gross["both_offsets_diagnostic_not_hourly_or_product_metric"] is True
    assert gross["both_offsets_diagnostic_sum_usd_not_hourly_or_product_metric"] is None
    # 两个 offset 分别独立计算
    assert res["gross"]["by_offset"]["q+1"]["ArbExecuted"] == 1
    assert res["gross"]["by_offset"]["q+2"]["ArbExecuted"] == 1


def test_unknown_preplan_preserves_known_subset():
    """测试存在 preplan_unknown 时，formal EV 为 UNKNOWN，但已知子集诊断完整保留。"""
    tmp = get_retained_tmpdir("t007_preplan_test_")
    cand_path = tmp / "candidates.jsonl"
    fillsim_path = tmp / "fillsim.jsonl"
    config_path = tmp / "config.json"

    token_q = "0x0bd7d308f8e1639fab988df18a8011f41eacad73"
    token_b = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"
    config_path.write_text(json.dumps({"quote_tokens": {token_q: 18, token_b: 6}}), encoding="utf-8")

    # seq 1 正常 built，seq 2 只有 seen (preplan_unknown)
    c1_seen = {"candidate_seq": 1, "record": "candidate_seen"}
    c1_built = {
        "candidate_seq": 1, "record": "plan_built", "quote_block": 50, "quote_token_usd": "10.0",
        "candidate_order": {"arb_plan": {"tokenQuote": token_q, "tokenBase": token_b}}
    }
    c2_seen = {"candidate_seq": 2, "record": "candidate_seen"}  # 无 built 无 rejected

    cand_path.write_text("\n".join([json.dumps(c1_seen), json.dumps(c1_built), json.dumps(c2_seen)]) + "\n", encoding="utf-8")

    # seq 1 的 fillsim
    sim1 = {
        "schema": "shadow_fillsim_result_v1", "candidate_seq": 1, "target_block": 51, "pipeline": "m1",
        "outcome": "ARBEXECUTED", "eth_call_outcome": "RETURNED",
        "events": [{"kind": "ArbExecuted", "token_quote": token_q, "token_base": token_b, "realized_profit_quote_raw": "1000000000000000000"}]
    }
    sim2 = {
        "schema": "shadow_fillsim_result_v1", "candidate_seq": 1, "target_block": 52, "pipeline": "m1",
        "outcome": "ARBSKIPPED", "events": [{"kind": "ArbSkipped", "guard_index": 0}]
    }
    run_end = {"schema": "shadow_fillsim_run_end_v1", "complete": False, "incomplete_rows": 1}
    fillsim_path.write_text("\n".join([json.dumps(sim1), json.dumps(sim2), json.dumps(run_end)]) + "\n", encoding="utf-8")

    res = analyze_single_mode(
        label="m1",
        candidate_path=cand_path,
        fillsim_path=fillsim_path,
        plan_config_path=config_path,
        effective_seconds=Decimal(3600),
    )

    # 1. 完整性失败，formal EV 必须为 UNKNOWN (gross_usd_sum 为 None)
    assert res["data_complete"] is False
    assert res["gross"]["by_offset"]["q+1"]["gross_usd_sum"] is None

    # 2. 已知子集诊断值必须完整保留
    q1 = res["gross"]["by_offset"]["q+1"]
    assert decimal_value(q1["gross_usd_sum_observed_partial_diagnostic_only"]) == Decimal("10.0")
    assert decimal_value(q1["block_pair_dedup_gross_usd_max_per_key_observed_partial_diagnostic_only"]) == Decimal("10.0")


def test_dedup_same_candidate_cost():
    """去重选择必须为同一个 key 绑定同一条 candidate 的毛利与 gas，严禁 cross-row 组合。"""
    tmp = get_retained_tmpdir("t007_dedup_same_")
    cand_path = tmp / "candidates.jsonl"
    fillsim_path = tmp / "fillsim.jsonl"
    config_path = tmp / "config.json"
    tracegas_path = tmp / "tracegas.jsonl"

    token_q = "0x0bd7d308f8e1639fab988df18a8011f41eacad73"
    token_b = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"
    config_path.write_text(json.dumps({"quote_tokens": {token_q: 18, token_b: 6}}), encoding="utf-8")

    # 同一个 target block (101) 和 同一组 token pair 下有两条候选:
    # 候选 1 (seq=1): 毛利 $10.0, gas=500,000
    # 候选 2 (seq=2): 毛利 $2.0, gas=100,000
    c1 = {
        "candidate_seq": 1, "record": "plan_built", "quote_block": 100, "gas_limit": 800000,
        "eth_usd": "2000.0", "quote_token_usd": "1.0",
        "candidate_order": {"arb_plan": {"tokenQuote": token_q, "tokenBase": token_b}}
    }
    c2 = {
        "candidate_seq": 2, "record": "plan_built", "quote_block": 100, "gas_limit": 800000,
        "eth_usd": "2000.0", "quote_token_usd": "1.0",
        "candidate_order": {"arb_plan": {"tokenQuote": token_q, "tokenBase": token_b}}
    }
    cand_path.write_text(json.dumps(c1) + "\n" + json.dumps(c2) + "\n", encoding="utf-8")

    import hashlib
    cd1_raw = "0x1122"
    cd2_raw = "0x3344"
    cd1_sha = hashlib.sha256(cd1_raw.encode("utf-8")).hexdigest()
    cd2_sha = hashlib.sha256(cd2_raw.encode("utf-8")).hexdigest()
    from_addr = "0x" + "1" * 40
    to_addr = "0x" + "2" * 40
    b_hash = "0x" + "b" * 64

    sim1 = {
        "schema": "shadow_fillsim_result_v1", "candidate_seq": 1, "target_block": 101, "pipeline": "m1",
        "outcome": "ARBEXECUTED", "eth_call_outcome": "RETURNED",
        "calldata": cd1_raw, "target_block_hash": b_hash, "from": from_addr, "to": to_addr, "gas": "0xc3500",
        "events": [{"kind": "ArbExecuted", "token_quote": token_q, "token_base": token_b, "realized_profit_quote_raw": "10000000000000000000"}] # 10 quote = 10 USD
    }
    sim2 = {
        "schema": "shadow_fillsim_result_v1", "candidate_seq": 2, "target_block": 101, "pipeline": "m1",
        "outcome": "ARBEXECUTED", "eth_call_outcome": "RETURNED",
        "calldata": cd2_raw, "target_block_hash": b_hash, "from": from_addr, "to": to_addr, "gas": "0xc3500",
        "events": [{"kind": "ArbExecuted", "token_quote": token_q, "token_base": token_b, "realized_profit_quote_raw": "2000000000000000000"}] # 2 quote = 2 USD
    }
    run_end = {"schema": "shadow_fillsim_run_end_v1", "complete": True}
    fillsim_path.write_text("\n".join([json.dumps(sim1), json.dumps(sim2), json.dumps(run_end)]) + "\n", encoding="utf-8")

    # tracegas: seq 1 gas=500,000, seq 2 gas=100,000
    t1 = {
        "schema": "t007_tracegas_event_v1", "call_data_sha256": cd1_sha, "block_hash": b_hash,
        "from": from_addr, "to": to_addr, "gas_limit_int": 800000,
        "root_gas_used_raw": "0x7a120", "root_gas_used_int": 500000,
        "require_canonical": True, "rpc_ok": True, "gas_status": "VALID"
    }
    t2 = {
        "schema": "t007_tracegas_event_v1", "call_data_sha256": cd2_sha, "block_hash": b_hash,
        "from": from_addr, "to": to_addr, "gas_limit_int": 800000,
        "root_gas_used_raw": "0x186a0", "root_gas_used_int": 100000,
        "require_canonical": True, "rpc_ok": True, "gas_status": "VALID"
    }
    tracegas_path.write_text(json.dumps(t1) + "\n" + json.dumps(t2) + "\n", encoding="utf-8")

    res = analyze_single_mode(
        label="m1",
        candidate_path=cand_path,
        fillsim_path=fillsim_path,
        plan_config_path=config_path,
        effective_seconds=Decimal(3600),
        tracegas_path=tracegas_path,
    )

    q1 = res["gross"]["by_offset"]["q+1"]
    assert q1["block_pair_dedup_key_count"] == 1
    # 去重毛利应为 candidate 1 的 10.0
    assert decimal_value(q1["block_pair_dedup_gross_usd_max_per_key_observed_partial_diagnostic_only"]) == Decimal("10.0")
    # 去重对应的 gas 必须是 candidate 1 的 500,000，绝对不能跨行偷换成 candidate 2 的 100,000！
    assert q1["dedup_same_candidate_gas_sum"] == 500000



def test_degeneracy_detection():
    """测试判据退化检测: n=0 或 n < 5 触发退化并排除出总判。"""
    # 1. n=0
    is_deg, reasons = check_degeneracy(total_n=0, built_n=0)
    assert is_deg is True
    assert any("分母为0" in r for r in reasons)

    # 2. n=3 (< 5)
    is_deg, reasons = check_degeneracy(total_n=3, built_n=3)
    assert is_deg is True
    assert any("样本量过小" in r for r in reasons)

    # 3. n=10 (正常)
    is_deg, reasons = check_degeneracy(total_n=10, built_n=10, valid_gas_n=10)
    assert is_deg is False
    assert len(reasons) == 0


def test_sequential_comparison_semantics():
    """测试对比基线组与扩展组时的语义与差值计算。"""
    # 构造两个模式字典
    base_mode = {
        "input_identity": {"plan_config_sha256": "abc"},
        "effective_hours": "1.0",
        "gross": {
            "by_offset": {
                "q+1": {
                    "ArbExecuted": 5,
                    "gross_usd_per_effective_hour_observed_partial_diagnostic_only": "10.0",
                    "block_pair_dedup_gross_usd_per_effective_hour_observed_partial_diagnostic_only": "8.0",
                },
                "q+2": {
                    "ArbExecuted": 4,
                    "gross_usd_per_effective_hour_observed_partial_diagnostic_only": "9.0",
                    "block_pair_dedup_gross_usd_per_effective_hour_observed_partial_diagnostic_only": "7.0",
                },
            }
        }
    }
    ext_mode = {
        "input_identity": {"plan_config_sha256": "abc"},
        "effective_hours": "1.0",
        "gross": {
            "by_offset": {
                "q+1": {
                    "ArbExecuted": 8,
                    "gross_usd_per_effective_hour_observed_partial_diagnostic_only": "15.0",
                    "block_pair_dedup_gross_usd_per_effective_hour_observed_partial_diagnostic_only": "12.0",
                },
                "q+2": {
                    "ArbExecuted": 6,
                    "gross_usd_per_effective_hour_observed_partial_diagnostic_only": "13.0",
                    "block_pair_dedup_gross_usd_per_effective_hour_observed_partial_diagnostic_only": "10.0",
                },
            }
        }
    }

    comp = compare_two_modes(base_mode, ext_mode)
    assert "非同期窗口" in comp["nature"]
    assert comp["immutable_inputs_match"] is True

    diff_q1 = comp["metrics_diff"]["q+1"]
    assert "差值=3" in diff_q1["executed_count_diff"]
    assert "差值=5.0" in diff_q1["gross_usd_per_hour_diff"]
    assert "差值=4.0" in diff_q1["dedup_gross_usd_per_hour_diff"]


def test_actual_old_t018_input_case():
    """使用 T018 真实证据输入，验证 19 built / 20 seen -> formal UNKNOWN 且数值精确匹配 frozen 报告。"""
    cand_path = FROZEN_RESULTS_DIR / "block-final/diag/shadow_candidates.jsonl"
    fillsim_path = FROZEN_RESULTS_DIR / "fillsim.jsonl"
    sup_path = FROZEN_RESULTS_DIR / "supervisor_final.json"

    # 提取 frozen plan_config.json
    tmp = get_retained_tmpdir("t018_frozen_verify_")
    tar_path = FROZEN_LOGS_DIR / "shadow-inputs-public.tar.gz"
    with tarfile.open(tar_path, "r:gz") as tf:
        if hasattr(tarfile, "data_filter"):
            tf.extract("plan_config.json", tmp, filter="data")
        else:
            tf.extract("plan_config.json", tmp)
    cfg_path = tmp / "plan_config.json"

    eff_s = Decimal("3899.957665376016")

    res = analyze_single_mode(
        label="block-final",
        candidate_path=cand_path,
        fillsim_path=fillsim_path,
        plan_config_path=cfg_path,
        effective_seconds=eff_s,
        supervisor_path=sup_path,
    )

    # 1. 验证生命周期数字精确一致
    lc = res["lifecycle"]
    assert lc["candidate_seen"] == 20
    assert lc["plan_built_unique"] == 19
    assert lc["plan_rejected_unique"] == 0
    assert lc["preplan_unknown_unique"] == 1

    # 2. 验证由于 preplan_unknown 和 fillsim exit 2，formal complete 必须为 False，正规指标判定为 UNKNOWN
    assert res["data_complete"] is False
    assert res["gross"]["by_offset"]["q+1"]["gross_usd_sum"] is None
    assert res["gross"]["by_offset"]["q+2"]["gross_usd_sum"] is None

    # 3. 验证已知子集 (observed known subset) 诊断毛利与 frozen report 精确匹配
    frozen_analysis = json.loads(FROZEN_ANALYSIS_PATH.read_text(encoding="utf-8"))
    bf_frozen = frozen_analysis["modes"]["block-final"]
    f_q1 = bf_frozen["gross"]["by_offset"]["q+1"]
    f_q2 = bf_frozen["gross"]["by_offset"]["q+2"]

    q1 = res["gross"]["by_offset"]["q+1"]
    q2 = res["gross"]["by_offset"]["q+2"]

    assert q1["ArbExecuted"] == f_q1["ArbExecuted"] == 7
    assert q1["ArbSkipped"] == f_q1["ArbSkipped"] == 12
    assert q1["gross_usd_sum_observed_partial_diagnostic_only"] == f_q1["gross_usd_sum_observed_partial_diagnostic_only"]
    assert q1["gross_usd_per_effective_hour_observed_partial_diagnostic_only"] == f_q1["gross_usd_per_effective_hour_observed_partial_diagnostic_only"]
    assert q1["block_pair_dedup_gross_usd_max_per_key_observed_partial_diagnostic_only"] == f_q1["block_pair_dedup_gross_usd_max_per_key_observed_partial_diagnostic_only"]
    assert q1["block_pair_dedup_gross_usd_per_effective_hour_observed_partial_diagnostic_only"] == f_q1["block_pair_dedup_gross_usd_per_effective_hour_observed_partial_diagnostic_only"]

    assert q2["ArbExecuted"] == f_q2["ArbExecuted"] == 7
    assert q2["ArbSkipped"] == f_q2["ArbSkipped"] == 12
    assert q2["gross_usd_sum_observed_partial_diagnostic_only"] == f_q2["gross_usd_sum_observed_partial_diagnostic_only"]
    assert q2["gross_usd_per_effective_hour_observed_partial_diagnostic_only"] == f_q2["gross_usd_per_effective_hour_observed_partial_diagnostic_only"]
    assert q2["block_pair_dedup_gross_usd_max_per_key_observed_partial_diagnostic_only"] == f_q2["block_pair_dedup_gross_usd_max_per_key_observed_partial_diagnostic_only"]
    assert q2["block_pair_dedup_gross_usd_per_effective_hour_observed_partial_diagnostic_only"] == f_q2["block_pair_dedup_gross_usd_per_effective_hour_observed_partial_diagnostic_only"]


def test_supervisor_returncode_exit_compatibility_and_rejections():
    """测试 supervisor 退出码提取、兼容性以及异常类型/虚假窗口拒绝。"""
    # 1. extract_child_exit_code strict non-bool int 校验
    code, status = extract_child_exit_code({"returncode": 0})
    assert code == 0 and status == "OK"

    code, status = extract_child_exit_code({"exit": 0})
    assert code == 0 and status == "OK"

    # 严格拒绝 bool (False / True)
    code, status = extract_child_exit_code({"returncode": False})
    assert code is None and status == "INVALID_TYPE_BOOL"

    code, status = extract_child_exit_code({"returncode": True})
    assert code is None and status == "INVALID_TYPE_BOOL"

    # 严格拒绝 float (0.0)
    code, status = extract_child_exit_code({"returncode": 0.0})
    assert code is None and status == "INVALID_TYPE_NOT_INT"

    # 严格拒绝 string
    code, status = extract_child_exit_code({"returncode": "0"})
    assert code is None and status == "INVALID_TYPE_NOT_INT"

    # 2. 针对 single supervisor JSON 解析:
    tmp = get_retained_tmpdir("t007_sup_test_")

    # a) 正常通过 (包含 block-final 和 fillsim，rc=0，且 valid window >= 3600s)
    sup_ok = tmp / "sup_ok.json"
    sup_ok.write_text(json.dumps({
        "status": "COMPLETE",
        "ready_elapsed_s": {"block-final": 10.0},
        "ended_elapsed_s": {"block-final": 3620.0},
        "last_alive_elapsed_s": {"block-final": 3615.0},
        "children": {
            "block-final": {"pid": 111, "returncode": 0},
            "fillsim": {"pid": 222, "returncode": 0},
        }
    }), encoding="utf-8")
    data_ok = parse_supervisor_data(sup_ok, "block-final")
    assert data_ok["all_children_exit_0"] is True
    assert data_ok["required_children_present"] is True
    assert data_ok["alive_ge_3600s"] is True
    assert Decimal(data_ok["common_valid_seconds"]) == Decimal("3605.0")

    # b) 缺失 fillsim 必须被拒绝 (required_children_present == False)
    sup_nofill = tmp / "sup_nofill.json"
    sup_nofill.write_text(json.dumps({
        "status": "COMPLETE",
        "ready_elapsed_s": {"block-final": 10.0},
        "last_alive_elapsed_s": {"block-final": 3615.0},
        "children": {
            "block-final": {"pid": 111, "returncode": 0},
        }
    }), encoding="utf-8")
    data_nofill = parse_supervisor_data(sup_nofill, "block-final")
    assert data_nofill["required_children_present"] is False
    assert data_nofill["all_children_exit_0"] is False

    # c) short last_alive with ended >= 3600 必须拒绝 (poll inflates 无法虚增时间)
    sup_short = tmp / "sup_short.json"
    sup_short.write_text(json.dumps({
        "status": "COMPLETE",
        "ready_elapsed_s": {"block-final": 10.0},
        "ended_elapsed_s": {"block-final": 3650.0},  # ended - ready = 3640s >= 3600
        "last_alive_elapsed_s": {"block-final": 3500.0},  # last_alive - ready = 3490s < 3600
        "children": {
            "block-final": {"pid": 111, "returncode": 0},
            "fillsim": {"pid": 222, "returncode": 0},
        }
    }), encoding="utf-8")
    data_short = parse_supervisor_data(sup_short, "block-final")
    assert data_short["alive_ge_3600s"] is False
    assert Decimal(data_short["common_valid_seconds"]) == Decimal("3490.0")

    # d) legacy exit compatibility (使用 exit: 0 也能正常识别)
    sup_leg = tmp / "sup_leg.json"
    sup_leg.write_text(json.dumps({
        "status": "COMPLETE",
        "common_valid_seconds": "3600.5",
        "children": {
            "block-final": {"pid": 111, "exit": 0},
            "fillsim": {"pid": 222, "exit": 0},
        }
    }), encoding="utf-8")
    data_leg = parse_supervisor_data(sup_leg, "block-final")
    assert data_leg["all_children_exit_0"] is True
    assert data_leg["required_children_present"] is True
    assert data_leg["alive_ge_3600s"] is False
    assert data_leg["reported_duration_s"] == "3600.5"


def test_gasjoin_strict_validations_and_fakegas_rejection():
    """测试 tracegas 严格独立校验、伪造 gas 与非规范字段拒绝。"""
    addr_valid1 = "0x" + "1" * 40
    addr_valid2 = "0x" + "2" * 40
    hash_valid = "0x" + "a" * 64
    cd_sha_valid = "0x" + "c" * 64

    # 1. forged VALID: gas_status 标为 VALID，但 root_gas_used_raw 0xdeadbeef 对应 3735928559，declared 却为 1
    forged_row = {
        "call_data_sha256": cd_sha_valid,
        "block_hash": hash_valid,
        "from": addr_valid1,
        "to": addr_valid2,
        "gas_limit_int": 500000,
        "root_gas_used_raw": "0xdeadbeef",
        "root_gas_used_int": 1,  # 恶意造假
        "require_canonical": True,
        "rpc_ok": True,
        "gas_status": "VALID",
    }
    is_valid, reason, key, gas_used, gas_limit = validate_tracegas_event_row(forged_row)
    assert is_valid is False
    assert reason == "UNKNOWN_DERIVED_GAS_MISMATCH"

    # 2. non-canonical 拒绝: require_canonical 为 False 或非布尔 True
    noncanon_row = dict(forged_row, root_gas_used_raw="0x186a0", root_gas_used_int=100000, require_canonical=False)
    is_valid, reason, _, _, _ = validate_tracegas_event_row(noncanon_row)
    assert is_valid is False
    assert reason == "UNKNOWN_NON_CANONICAL"

    noncanon_str = dict(forged_row, root_gas_used_raw="0x186a0", root_gas_used_int=100000, require_canonical="True")
    is_valid, reason, _, _, _ = validate_tracegas_event_row(noncanon_str)
    assert is_valid is False
    assert reason == "UNKNOWN_NON_CANONICAL"

    # 3. non-rpc_ok 拒绝: rpc_ok 为 False
    rpc_err_row = dict(forged_row, root_gas_used_raw="0x186a0", root_gas_used_int=100000, rpc_ok=False)
    is_valid, reason, _, _, _ = validate_tracegas_event_row(rpc_err_row)
    assert is_valid is False
    assert reason == "UNKNOWN_RPC_ERROR"

    # 4. 地址校验拒绝: 非 20 字节
    bad_addr_row = dict(forged_row, root_gas_used_raw="0x186a0", root_gas_used_int=100000)
    bad_addr_row["from"] = "0x123"
    is_valid, reason, _, _, _ = validate_tracegas_event_row(bad_addr_row)
    assert is_valid is False
    assert reason == "UNKNOWN_INVALID_ADDRESS"

    # 5. 哈希校验拒绝: 非 32 字节
    bad_hash_row = dict(forged_row, root_gas_used_raw="0x186a0", root_gas_used_int=100000, block_hash="0xabc")
    is_valid, reason, _, _, _ = validate_tracegas_event_row(bad_hash_row)
    assert is_valid is False
    assert reason == "UNKNOWN_INVALID_BLOCK_HASH"

    # 6. gas limit 超限 (> 2,000,000) 拒绝
    limit_exceed_row = dict(forged_row, root_gas_used_raw="0x186a0", root_gas_used_int=100000, gas_limit_int=2000001)
    is_valid, reason, _, _, _ = validate_tracegas_event_row(limit_exceed_row)
    assert is_valid is False
    assert "GAS_LIMIT_EXCEEDS_MAX" in reason

    # 7. calldata 校验: 奇数 hex 拒绝
    assert is_valid_even_hex("0x123") is False
    assert is_valid_even_hex("0x1234") is True
    assert is_valid_even_hex(True) is False



def test_primary_duration_label_cannot_override_raw_liveness():
    tmp = get_retained_tmpdir("t007_primary_duration_")
    p = tmp / "supervisor.json"
    raw = {"engine_valid_lower_bound_s": 3601,
           "ready_elapsed_s": {"block-final": 10},
           "last_alive_elapsed_s": {"block-final": 3609},
           "children": {"block-final": {"returncode": 0}, "fillsim": {"returncode": 0}}}
    p.write_text(json.dumps(raw))
    result = parse_supervisor_data(p, "block-final")
    assert result["common_valid_seconds"] == "3599"
    assert result["alive_ge_3600s"] is False
    assert result["duration_label_consistent"] is False
    raw["last_alive_elapsed_s"]["block-final"] = 3611
    p.write_text(json.dumps(raw))
    assert parse_supervisor_data(p, "block-final")["alive_ge_3600s"] is True
    del raw["last_alive_elapsed_s"]
    p.write_text(json.dumps(raw))
    assert parse_supervisor_data(p, "block-final")["alive_ge_3600s"] is False
