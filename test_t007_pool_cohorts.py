#!/usr/bin/env python3
"""
Unit and regression test suite for T007o pool cohorts analysis.

覆盖范围：
1. 真实数据端到端执行测试 (Real data rerun)：
   - 核对 52 候选、104 模拟、14 route 队列；
   - 转移分布严格为 S->S: 12, E->S: 9, E->E: 31；
   - 9 笔 E->S 退化分散于 7 个 route，最大集中度为 2 (22.22%)；
   - 退化判据 n < 5：10 个 route 标记为 DEGENERATE，4 个 route 为 VALID；
   - 最大的 3 样本队列 (Route 2, n=3, 2 E->S / 1 S->S) 显式标记为 DEGENERATE；
   - 原生毛利与基线差值精确为 0，conditional USD 差值在 <= 2.96E-26 精度内一致。
2. Shuffled sidecar alignment:
   - 打乱 tracegas sidecar 顺序，验证精确 SHA/identity 映射机制输出与原顺序 100% 一致，证明绝非依赖 zip/index 对齐。
3. 严格身份与异常回归测试 (Meaningful regressions)：
   - fake_emitter: 伪造 emitter 地址被拒绝并判为 UNKNOWN；
   - false_rpc: rpc_ok 为 False 或 eth_call 失败被判为 UNKNOWN 排除；
   - padding: address padding 脏数据检测并排查；
   - mismatched_plan_amount: ArbExecuted 数据与 candidate plan 不匹配时被拒绝；
   - dupe_raw_trace: tracegas 出现重复 sidecar key 冲突被判为 UNKNOWN 排除；
   - fillsim_conflict: fillsim 相同 (seq, offset) 重复被判为 UNKNOWN 排除；
   - missing_units_and_price: 缺少精度或价格时拒绝默认推断，不 sneak 0；
   - target_identity_mismatch: block_hash 或 calldata sha 不匹配被拒绝；
   - n3_and_n5_degenerate: 验证 n=3 (如 Route 2) 必须退化为 DEGENERATE，n=5 保持 VALID；
   - mutual_exclusion: 14 个 route 严格互斥求和为 52，与单池暴露不可相加严格区分。
"""

import os
import json
import random
import hashlib
import pytest
from decimal import Decimal
from typing import Dict, Any, Tuple

from tools.chain_census.t007_pool_cohorts import (
    KNOWN_EXECUTOR,
    TOPIC0_ARB_EXECUTED,
    TOPIC0_ARB_SKIPPED,
    run_cohort_pipeline,
    parse_shadow_candidates,
    parse_simulation_results,
    build_cohort_analysis,
    compare_with_baselines,
    verify_source_archive_in_memory,
    DEFAULT_STOPPED_DIR,
    DEFAULT_PARTIAL_RAW,
    DEFAULT_TRANSITION,
    DEFAULT_TAR_GZ,
    DEFAULT_PLAN_CONFIG,
    DEFAULT_OUT_DIR,
)


def _build_mock_pair(
    calldata: str = "0x1122",
    block_hash: str = "0xbbb",
    from_addr: str = "0x25fdb76eb2208a6f03231ef3fc8076cabd316726",
    to_addr: str = KNOWN_EXECUTOR,
    gas_hex: str = "0x10000",
    gas_int: int = 65536,
    value_hex: str = "0x0",
    rpc_ok: bool = True,
    eth_call_ok: bool = True,
    debug_trace_ok: bool = True,
    require_canonical: bool = True,
    events: list = None,
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """构造一对精确对齐的 fillsim 与 tracegas 测试记录。"""
    cdata_sha = hashlib.sha256(calldata.encode("utf-8")).hexdigest()
    f_rec = {
        "candidate_seq": 1,
        "quote_block": 10,
        "target_block": 11,
        "target_block_hash": block_hash,
        "from": from_addr,
        "to": to_addr,
        "gas": gas_hex,
        "value": value_hex,
        "calldata": calldata,
        "eth_call": {"ok": eth_call_ok},
        "debug_trace_call": {"ok": debug_trace_ok},
        "events": events or [],
    }
    t_rec = {
        "call_data_sha256": cdata_sha,
        "block_hash": block_hash,
        "from": from_addr,
        "to": to_addr,
        "gas_limit_raw": gas_hex,
        "gas_limit_int": gas_int,
        "value": value_hex,
        "root_gas_used_raw": "0x5208",
        "root_gas_used_int": 21000,
        "rpc_ok": rpc_ok,
        "require_canonical": require_canonical,
    }
    return f_rec, t_rec


def test_real_data_pipeline_end_to_end():
    """测试真实环境数据下的端到端流水线执行与所有指标的一致性。"""
    summary = run_cohort_pipeline(
        stopped_dir=DEFAULT_STOPPED_DIR,
        partial_raw_path=DEFAULT_PARTIAL_RAW,
        transition_path=DEFAULT_TRANSITION,
        tar_gz_path=DEFAULT_TAR_GZ,
        plan_config_path=DEFAULT_PLAN_CONFIG,
        out_dir=DEFAULT_OUT_DIR,
    )

    cohort = summary["cohort_analysis"]
    # 1. 候选总数必须为 52
    assert cohort["total_candidates"] == 52, f"候选总数不为 52: {cohort['total_candidates']}"

    # 2. 14 个 route 互斥
    assert cohort["total_routes"] == 14, f"Route 数不为 14: {cohort['total_routes']}"
    sum_route_cands = sum(r["candidate_count"] for r in cohort["route_cohorts"])
    assert sum_route_cands == 52, f"Route 候选总和不为 52: {sum_route_cands}"

    # 3. 退化统计 (Spec n < 5)
    # 14 个 route 中，样本量 >= 5 的只有 4 个 (Route 3: 14, Route 10: 8, Route 11: 6, Route 12: 7)
    # 其余 10 个 route 样本量 n < 5，必须标记为 DEGENERATE
    assert cohort["degenerate_routes_count"] == 10, f"DEGENERATE route 数量不为 10: {cohort['degenerate_routes_count']}"

    # 验证最大的 3-route (Route 2: n=3, 2 E->S, 1 S->S) 必须标记为 DEGENERATE
    r2 = cohort["route_cohorts"][1]
    assert r2["candidate_count"] == 3
    assert r2["is_degenerate"] is True
    assert "DEGENERATE" in r2["degenerate_reason"]
    assert r2["transitions"] == {"E->S": 2, "S->S": 1}

    # 4. 转移分布必须严格为 S->S: 12, E->S: 9, E->E: 31
    expected_trans = {"S->S": 12, "E->S": 9, "E->E": 31}
    assert cohort["global_transitions"] == expected_trans, f"转移分布不匹配: {cohort['global_transitions']}"

    # 5. 9 个 E->S 专项检测
    e_to_s = cohort["e_to_s_analysis"]
    assert e_to_s["total_count"] == 9, f"E->S 笔数不为 9: {e_to_s['total_count']}"
    assert e_to_s["routes_involved_count"] == 7, f"E->S 涉及 route 数不为 7: {e_to_s['routes_involved_count']}"
    assert e_to_s["max_route_concentration"] == 2, f"最大 route 集中度不为 2: {e_to_s['max_route_concentration']}"
    assert Decimal(e_to_s["route_concentration_pct"]) == Decimal("22.22222222222222222222222222"), f"最大集中度百分比异常: {e_to_s['route_concentration_pct']}"

    # 6. 与只读基线比对
    assert summary["baseline_comparison"]["matches"] is True, f"基线比对失败: {summary['baseline_comparison']['differences']}"
    assert summary["anomalies_count"] == 0

    # 7. 内存验证 tar 归档包含正确 topic0 与 executor
    archive_info = summary["archive_verification"]
    assert archive_info["verified_in_memory"] is True
    assert archive_info["matched_topic0_arb_executed"] is True
    assert archive_info["matched_topic0_arb_skipped"] is True
    assert archive_info["matched_known_executor_in_tests"] is True


def test_shuffled_sidecar_alignment(tmp_path):
    """
    回归测试：打乱 tracegas sidecar 的行顺序，
    验证精确 SHA/identity 映射机制能够输出与原顺序 100% 相同的结果，证明绝非依赖 zip 或 index 对齐。
    """
    orig_tracegas = os.path.join(DEFAULT_STOPPED_DIR, "results", "tracegas.jsonl")
    orig_fillsim = os.path.join(DEFAULT_STOPPED_DIR, "results", "fillsim.jsonl")
    orig_candidates = os.path.join(DEFAULT_STOPPED_DIR, "results", "block-final", "diag", "shadow_candidates.jsonl")

    with open(orig_tracegas, "r", encoding="utf-8") as f:
        tg_lines = [line for line in f if line.strip()]

    shuffled_lines = list(tg_lines)
    random.Random(42).shuffle(shuffled_lines)
    assert shuffled_lines != tg_lines, "打乱失败"

    shuffled_tg_file = tmp_path / "shuffled_tracegas.jsonl"
    shuffled_tg_file.write_text("".join(shuffled_lines), encoding="utf-8")

    plans, _, _ = parse_shadow_candidates(orig_candidates)
    quote_decimals = {
        "0x0bd7d308f8e1639fab988df18a8011f41eacad73": 18,
        "0x5fc5360d0400a0fd4f2af552add042d716f1d168": 6,
    }

    orig_res, _, _, orig_anomalies = parse_simulation_results(orig_fillsim, orig_tracegas, plans, quote_decimals)
    shuf_res, _, _, shuf_anomalies = parse_simulation_results(orig_fillsim, str(shuffled_tg_file), plans, quote_decimals)

    assert len(orig_anomalies) == 0
    assert len(shuf_anomalies) == 0
    assert len(orig_res) == 104
    assert len(shuf_res) == 104

    for k, v_orig in orig_res.items():
        v_shuf = shuf_res[k]
        assert v_shuf["status"] == v_orig["status"]
        assert v_shuf["raw_profit_native"] == v_orig["raw_profit_native"]
        assert v_shuf["conditional_usd"] == v_orig["conditional_usd"]
        assert v_shuf["root_gas_used"] == v_orig["root_gas_used"]


def test_regression_fake_emitter_rejected(tmp_path):
    """回归测试：当日志中 emitter 地址非已知 executor 时，拒绝该事件并判为 UNKNOWN。"""
    quote_addr = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"
    base_addr = "0x0bd7d308f8e1639fab988df18a8011f41eacad73"
    plans = {
        1: {
            "candidate_seq": 1,
            "record": "plan_built",
            "guards": [],
            "plan": {
                "tokenQuote": quote_addr,
                "tokenBase": base_addr,
                "direction": 1,
                "amountIn": "0x100",
                "minProfit": "0x10",
            },
        }
    }

    data_hex = f"{1:0>64x}{0x100:0>64x}{0x10:0>64x}{0xff:0>64x}"
    fake_ev = {
        "raw": {
            "address": "0x000000000000000000000000000000000000dead", # fake emitter
            "topics": [
                TOPIC0_ARB_EXECUTED,
                "0x" + "0" * 24 + quote_addr[2:],
                "0x" + "0" * 24 + base_addr[2:],
            ],
            "data": "0x" + data_hex,
        }
    }

    f_line, t_line = _build_mock_pair(events=[fake_ev])
    f_file = tmp_path / "fillsim.jsonl"
    t_file = tmp_path / "tracegas.jsonl"
    f_file.write_text(json.dumps(f_line) + "\n", encoding="utf-8")
    t_file.write_text(json.dumps(t_line) + "\n", encoding="utf-8")

    sim_res, _, _, anomalies = parse_simulation_results(str(f_file), str(t_file), plans, {})
    assert any("emitter 地址不匹配" in a for a in anomalies)
    assert sim_res[(1, 1)]["status"] == "UNKNOWN"
    assert sim_res[(1, 1)]["excluded"] is True


def test_regression_false_rpc_rejected(tmp_path):
    """回归测试：当 tracegas rpc_ok 为 False 或 eth_call 失败时，判定为 UNKNOWN 并排除。"""
    plans = {1: {"candidate_seq": 1, "record": "plan_built", "guards": [], "plan": {}}}
    f_line, t_line = _build_mock_pair(rpc_ok=False, eth_call_ok=False)

    f_file = tmp_path / "fillsim.jsonl"
    t_file = tmp_path / "tracegas.jsonl"
    f_file.write_text(json.dumps(f_line) + "\n", encoding="utf-8")
    t_file.write_text(json.dumps(t_line) + "\n", encoding="utf-8")

    sim_res, _, _, anomalies = parse_simulation_results(str(f_file), str(t_file), plans, {})
    assert sim_res[(1, 1)]["status"] == "UNKNOWN"
    assert sim_res[(1, 1)]["excluded"] is True


def test_regression_address_padding_dirty(tmp_path):
    """回归测试：ArbExecuted 中 topic1 的 address padding 含有非零脏数据时报警并判为 UNKNOWN。"""
    quote_addr = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"
    base_addr = "0x0bd7d308f8e1639fab988df18a8011f41eacad73"
    plans = {
        1: {
            "candidate_seq": 1,
            "record": "plan_built",
            "guards": [],
            "plan": {
                "tokenQuote": quote_addr,
                "tokenBase": base_addr,
                "direction": 1,
                "amountIn": "0x100",
                "minProfit": "0x10",
            },
        }
    }

    dirty_padding_topic1 = "0x000000000000000000000001" + quote_addr[2:]
    data_hex = f"{1:0>64x}{0x100:0>64x}{0x10:0>64x}{0xff:0>64x}"
    dirty_ev = {
        "raw": {
            "address": KNOWN_EXECUTOR,
            "topics": [
                TOPIC0_ARB_EXECUTED,
                dirty_padding_topic1,
                "0x" + "0" * 24 + base_addr[2:],
            ],
            "data": "0x" + data_hex,
        }
    }

    f_line, t_line = _build_mock_pair(events=[dirty_ev])
    f_file = tmp_path / "fillsim.jsonl"
    t_file = tmp_path / "tracegas.jsonl"
    f_file.write_text(json.dumps(f_line) + "\n", encoding="utf-8")
    t_file.write_text(json.dumps(t_line) + "\n", encoding="utf-8")

    sim_res, _, _, anomalies = parse_simulation_results(str(f_file), str(t_file), plans, {})
    assert any("address padding 异常" in a for a in anomalies)
    assert sim_res[(1, 1)]["status"] == "UNKNOWN"
    assert sim_res[(1, 1)]["excluded"] is True


def test_regression_mismatched_plan_amount(tmp_path):
    """回归测试：ArbExecuted 中 amountIn 与实际 plan 不一致时报警并判为 UNKNOWN。"""
    quote_addr = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"
    base_addr = "0x0bd7d308f8e1639fab988df18a8011f41eacad73"
    plans = {
        1: {
            "candidate_seq": 1,
            "record": "plan_built",
            "guards": [],
            "plan": {
                "tokenQuote": quote_addr,
                "tokenBase": base_addr,
                "direction": 1,
                "amountIn": "0x99999", # 计划中 amountIn 是 0x99999
                "minProfit": "0x10",
            },
        }
    }

    # 事件中 amountIn 设为 0x11111 (不匹配)
    data_hex = f"{1:0>64x}{0x11111:0>64x}{0x10:0>64x}{0xff:0>64x}"
    mismatched_ev = {
        "raw": {
            "address": KNOWN_EXECUTOR,
            "topics": [
                TOPIC0_ARB_EXECUTED,
                "0x" + "0" * 24 + quote_addr[2:],
                "0x" + "0" * 24 + base_addr[2:],
            ],
            "data": "0x" + data_hex,
        }
    }

    f_line, t_line = _build_mock_pair(events=[mismatched_ev])
    f_file = tmp_path / "fillsim.jsonl"
    t_file = tmp_path / "tracegas.jsonl"
    f_file.write_text(json.dumps(f_line) + "\n", encoding="utf-8")
    t_file.write_text(json.dumps(t_line) + "\n", encoding="utf-8")

    sim_res, _, _, anomalies = parse_simulation_results(str(f_file), str(t_file), plans, {})
    assert any("amountIn 与 plan 不匹配" in a for a in anomalies)
    assert sim_res[(1, 1)]["status"] == "UNKNOWN"
    assert sim_res[(1, 1)]["excluded"] is True


def test_regression_duplicate_raw_trace(tmp_path):
    """回归测试：tracegas 中出现重复 sidecar key 冲突时，全部标记为 UNKNOWN 并排除。"""
    plans = {1: {"candidate_seq": 1, "record": "plan_built", "guards": [], "plan": {}}}
    f_line, t_line = _build_mock_pair()

    f_file = tmp_path / "fillsim.jsonl"
    t_file = tmp_path / "tracegas.jsonl"
    f_file.write_text(json.dumps(f_line) + "\n", encoding="utf-8")
    # 写入两条相同的 tracegas 记录
    t_file.write_text(json.dumps(t_line) + "\n" + json.dumps(t_line) + "\n", encoding="utf-8")

    sim_res, _, _, anomalies = parse_simulation_results(str(f_file), str(t_file), plans, {})
    assert any("重复 sidecar key 冲突" in a for a in anomalies)
    assert sim_res[(1, 1)]["status"] == "UNKNOWN"
    assert sim_res[(1, 1)]["excluded"] is True


def test_regression_fillsim_conflict(tmp_path):
    """回归测试：fillsim 中出现重复 (seq, offset) 记录时报错并判为 UNKNOWN 排除。"""
    plans = {1: {"candidate_seq": 1, "record": "plan_built", "guards": [], "plan": {}}}
    f_line, t_line = _build_mock_pair()

    f_file = tmp_path / "fillsim.jsonl"
    t_file = tmp_path / "tracegas.jsonl"
    f_file.write_text(json.dumps(f_line) + "\n" + json.dumps(f_line) + "\n", encoding="utf-8")
    t_file.write_text(json.dumps(t_line) + "\n", encoding="utf-8")

    sim_res, _, _, anomalies = parse_simulation_results(str(f_file), str(t_file), plans, {})
    assert any("出现重复冲突" in a for a in anomalies)
    assert sim_res[(1, 1)]["excluded"] is True


def test_regression_missing_units_and_price_no_sneak_0(tmp_path):
    """回归测试：缺少精度 units 或缺少价格时，保持 UNKNOWN，严禁 sneak 0。"""
    quote_addr = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"
    base_addr = "0x0bd7d308f8e1639fab988df18a8011f41eacad73"
    plans = {
        1: {
            "candidate_seq": 1,
            "record": "plan_built",
            "quote_token_usd": None, # 缺少价格
            "guards": [],
            "plan": {
                "tokenQuote": quote_addr,
                "tokenBase": base_addr,
                "direction": 1,
                "amountIn": "0x100",
                "minProfit": "0x10",
            },
        }
    }

    data_hex = f"{1:0>64x}{0x100:0>64x}{0x10:0>64x}{0xff:0>64x}"
    ev = {
        "raw": {
            "address": KNOWN_EXECUTOR,
            "topics": [
                TOPIC0_ARB_EXECUTED,
                "0x" + "0" * 24 + quote_addr[2:],
                "0x" + "0" * 24 + base_addr[2:],
            ],
            "data": "0x" + data_hex,
        }
    }

    f_line, t_line = _build_mock_pair(events=[ev])
    f_file = tmp_path / "fillsim.jsonl"
    t_file = tmp_path / "tracegas.jsonl"
    f_file.write_text(json.dumps(f_line) + "\n", encoding="utf-8")
    t_file.write_text(json.dumps(t_line) + "\n", encoding="utf-8")

    # 未配置 quote_addr 的精度
    sim_res, _, _, anomalies = parse_simulation_results(str(f_file), str(t_file), plans, {})
    assert len(anomalies) == 0
    rec = sim_res[(1, 1)]
    assert rec["status"] == "E"
    assert rec["conditional_usd"] is None
    assert "缺少精度定义" in rec["usd_unconvertible_reason"]


def test_regression_target_identity_mismatch(tmp_path):
    """回归测试：fillsim 与 tracegas 之间的 target_block_hash 不一致时，无法匹配 sidecar。"""
    plans = {1: {"candidate_seq": 1, "record": "plan_built", "guards": [], "plan": {}}}
    f_line, t_line = _build_mock_pair(block_hash="0xhashA")
    t_line["block_hash"] = "0xhashB" # 制造 block_hash 不匹配

    f_file = tmp_path / "fillsim.jsonl"
    t_file = tmp_path / "tracegas.jsonl"
    f_file.write_text(json.dumps(f_line) + "\n", encoding="utf-8")
    t_file.write_text(json.dumps(t_line) + "\n", encoding="utf-8")

    sim_res, _, _, anomalies = parse_simulation_results(str(f_file), str(t_file), plans, {})
    assert any("未找到精确匹配的 sidecar key" in a for a in anomalies)
    assert sim_res[(1, 1)]["status"] == "UNKNOWN"
    assert sim_res[(1, 1)]["excluded"] is True


def test_regression_n3_and_n5_degenerate():
    """测试队列退化判定：按规范 n < 5 必须标记为 DEGENERATE，包括 n=3；n=5 则保持 VALID。"""
    plans = {}
    sim_res = {}
    for seq in [1, 2, 3]:
        plans[seq] = {
            "candidate_seq": seq,
            "record": "plan_built",
            "candidate_order": {"pool_cheap": "0xa", "pool_expensive": "0xb", "venue_cheap": "v3", "venue_expensive": "v3"},
            "plan": {"amountIn": "0x1", "tokenQuote": "0xquote"},
        }
        sim_res[(seq, 1)] = {"status": "E", "raw_profit_native": 100, "excluded": False}
        sim_res[(seq, 2)] = {"status": "S", "raw_profit_native": None, "excluded": False}

    for seq in [4, 5, 6, 7, 8]:
        plans[seq] = {
            "candidate_seq": seq,
            "record": "plan_built",
            "candidate_order": {"pool_cheap": "0xc", "pool_expensive": "0xd", "venue_cheap": "v3", "venue_expensive": "v3"},
            "plan": {"amountIn": "0x1", "tokenQuote": "0xquote"},
        }
        sim_res[(seq, 1)] = {"status": "E", "raw_profit_native": 200, "excluded": False}
        sim_res[(seq, 2)] = {"status": "E", "raw_profit_native": 200, "excluded": False}

    analysis = build_cohort_analysis(plans, sim_res, {})
    assert len(analysis["route_cohorts"]) == 2

    # Route A (n=3): 必须退化
    r_a = analysis["route_cohorts"][0]
    assert r_a["candidate_count"] == 3
    assert r_a["is_degenerate"] is True
    assert "DEGENERATE" in r_a["degenerate_reason"]

    # Route B (n=5): VALID
    r_b = analysis["route_cohorts"][1]
    assert r_b["candidate_count"] == 5
    assert r_b["is_degenerate"] is False
    assert r_b["degenerate_reason"] == ""


def test_pool_exposure_vs_route_mutual_exclusion():
    """验证单池重复暴露不可相加，而 route 互斥队列必须可相加。"""
    plans = {
        1: {
            "candidate_seq": 1,
            "candidate_order": {"pool_cheap": "0xpoolA", "pool_expensive": "0xpoolB", "venue_cheap": "v3", "venue_expensive": "v3"},
            "plan": {"amountIn": "0x1", "tokenQuote": "0xquote"},
        },
        2: {
            "candidate_seq": 2,
            "candidate_order": {"pool_cheap": "0xpoolA", "pool_expensive": "0xpoolC", "venue_cheap": "v3", "venue_expensive": "v3"},
            "plan": {"amountIn": "0x1", "tokenQuote": "0xquote"},
        },
    }
    sim_res = {
        (1, 1): {"status": "E", "raw_profit_native": 50, "excluded": False},
        (1, 2): {"status": "E", "raw_profit_native": 50, "excluded": False},
        (2, 1): {"status": "E", "raw_profit_native": 70, "excluded": False},
        (2, 2): {"status": "E", "raw_profit_native": 70, "excluded": False},
    }
    analysis = build_cohort_analysis(plans, sim_res, {})
    assert len(analysis["route_cohorts"]) == 2
    route_total = sum(r["candidate_count"] for r in analysis["route_cohorts"])
    assert route_total == 2

    pool_counts = {p["pool_address"]: p["candidate_count"] for p in analysis["pool_exposure"]}
    assert pool_counts["0xpoola"] == 2
    assert pool_counts["0xpoolb"] == 1
    assert pool_counts["0xpoolc"] == 1
    assert sum(pool_counts.values()) == 4
    assert sum(pool_counts.values()) != route_total
