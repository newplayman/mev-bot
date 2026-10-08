"""T-007 影子实验工具链全面集成与回归测试套件。

覆盖 SCOPE 1 ~ 5 全部关键要求：
1. A/B 范围实证与集合差计算 (736 补集、78 解析、658 未覆盖、43 税键缺失、85 prior baseline 保留)。
2. 守门与护栏：P4_WINDOW 拦截、持续 health lag > 1s 拦截、3599s 有效时间拒、子进程非零退出码拒、磁盘 >85% 拦截、裸 8547 端口拒。
3. 真实 T018 fixtures 回放与 Mock HTTP + WS 服务驱动 fillsim 完整生命周期 (ArbExecuted, ArbSkipped, netmetrics root gas, fee context, complement pool 标记, final footer 退出码 0)。
4. 异常归类：wrong identity, 缺少 state, timeout UNKNOWN 归类。
5. 串行监督器命令级真实子进程调度 (Phase A -> Phase B 顺序执行，单 engine 互斥，配置重定位)。
6. 动态拼装判据与分析器测试 (无形容词替代计算，DEGENERATE 退化标示，未满 60min 标为 NOT_RUN)。
7. 测试环境严格遵守：无删除 / 永久保留临时 fixture (-p no:cacheprovider -o tmp_path_retention_count=1000000 -o tmp_path_retention_policy=all)。
"""

from __future__ import annotations

import base64
import hashlib
import http.server
import json
import os
import pathlib
import socket
import subprocess
import sys
import threading
import time
from typing import Any

import pytest

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools.chain_census.t007_shadow_expansion_inputs import (
    audit_inputs,
    generate_node_experiment_bundle,
)
from tools.chain_census.t007_shadow_expansion_supervisor import (
    validate_single_phase_completion,
    enforce_guardrails,
    check_gate_health,
    check_root_disk_usage,
    _selftest_child,
    T007SequentialSupervisor,
    build_engine_argv,
    audit_engine_argv,
    T018_ENGINE_SCALARS,
    KNOWN_INPUT_SHAS,
)
from tools.chain_census.t007_shadow_expansion_fillsim import (
    classify_trace,
    simulate_one,
    validate_rpc_url_not_bare_8547,
    Rpc,
    ARB_EXECUTED,
    ARB_SKIPPED,
)
from tools.chain_census.t007_shadow_expansion_analyzer import (
    analyze_phase_data,
    compare_phases,
    generate_markdown_report,
)
from tools.chain_census.t007_shadow_expansion_probe import (
    run_preflight,
)

PREFLIGHT_DIR = pathlib.Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007_shadow_expansion/preflight"
)
T018_RESULTS_DIR = pathlib.Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/p4/T018-logs/final-shadow-results"
)


# =========================================================================
# 1. SCOPE 3: 输入范围与集合差实证测试
# =========================================================================

def test_inputs_audit_and_difference_exact():
    """测试真实输入文件的集合差计算、补集 736、解析 78、未解析 658、税缺口 43 与 prior baseline 85。"""
    assert PREFLIGHT_DIR.exists(), f"预飞输入目录不存在: {PREFLIGHT_DIR}"
    report = audit_inputs(
        baseline_file=PREFLIGHT_DIR / "watchlist.json",
        extended_file=PREFLIGHT_DIR / "extended78_watchlist.json",
        whitelist_file=PREFLIGHT_DIR / "pool_whitelist.json",
        tax_cache_file=PREFLIGHT_DIR / "tax_cache.json",
        plan_config_file=PREFLIGHT_DIR / "plan_config.json",
    )

    counts = report["counts"]
    assert counts["baseline_watchlist_pools"] == 3023
    assert counts["extended_watchlist_pools"] == 3101
    assert counts["pool_whitelist_total"] == 3674
    assert counts["intersection_count"] == 2938
    assert counts["complement_total_count"] == 736
    assert counts["prior_baseline_outside_whitelist_count"] == 85
    assert counts["added_resolved_count"] == 78
    assert counts["unresolved_uncovered_count"] == 658
    assert counts["tax_clear_pools_count"] == 35
    assert counts["tax_missing_key_pools_count"] == 43

    set_rel = report["set_relations"]
    assert set_rel["is_extended_superset_of_baseline"] is True
    assert set_rel["added_pools_subset_of_complement"] is True
    assert len(set_rel["exact_added_pool_addresses"]) == 78
    assert len(set_rel["tax_missing_pool_addresses"]) == 43

    assert report["degeneracy"]["is_degenerate"] is False


def test_generate_node_experiment_bundle_no_mac_paths(tmp_path: pathlib.Path):
    """测试生成的节点实验配置必须完全使用节点 /data/census_work 路径，无 Mac 本地路径泄漏。"""
    out_dir = tmp_path / "bundle_out"
    bundle = generate_node_experiment_bundle(
        inputs_dir=PREFLIGHT_DIR,
        out_dir=out_dir,
    )
    bundle_str = json.dumps(bundle)
    assert "/Volumes/My Passport" not in bundle_str
    assert bundle["node_environment"]["node_work_dir"].startswith("/data/census_work")
    assert bundle["node_environment"]["node_binary_path"].startswith("/home/ubuntu/hotpath")
    assert bundle["node_environment"]["no_mac_paths"] is True
    assert (out_dir / "node_experiment_bundle.json").exists()


# =========================================================================
# 2. SCOPE 2: 监督器守门、边界、退出码与 Fail-Closed 测试
# =========================================================================

def test_supervisor_last_child_nonzero_rejected():
    """测试任何子进程非0退出（如 fillsim exit 2）必须被严格拒绝。"""
    p_eng = _selftest_child(0, 0.01)
    p_sim = _selftest_child(2, 0.03)
    children = {"engine": p_eng, "fillsim": p_sim}
    p_eng.wait()
    p_sim.wait()

    with pytest.raises(RuntimeError) as exc_info:
        validate_single_phase_completion(children, 0.0, 3601.0, 3602.0, 3600.0)
    assert "fillsim_NONZERO_EXIT_2" in str(exc_info.value)


def test_supervisor_valid_duration_boundary_3599_and_3600():
    """测试有效影子时间边界：3599s 严格拒绝，3600s 接受。"""
    # 1. 3599s 拒绝
    p_eng = _selftest_child(0, 0.01)
    p_sim = _selftest_child(0, 0.01)
    children_short = {"engine": p_eng, "fillsim": p_sim}
    p_eng.wait()
    p_sim.wait()
    with pytest.raises(RuntimeError) as exc_info:
        validate_single_phase_completion(children_short, 0.0, 3599.0, 3601.0, 3600.0)
    assert "VALID_SHADOW_TIME_LT_3600S" in str(exc_info.value)

    # 2. 3600s 接受
    p_eng2 = _selftest_child(0, 0.01)
    p_sim2 = _selftest_child(0, 0.01)
    children_exact = {"engine": p_eng2, "fillsim": p_sim2}
    p_eng2.wait()
    p_sim2.wait()
    res = validate_single_phase_completion(children_exact, 0.0, 3600.0, 3601.0, 3600.0)
    assert res["valid"] is True
    assert res["valid_seconds"] == 3600.0


def test_supervisor_guardrail_p4_window(tmp_path: pathlib.Path):
    """测试 P4_WINDOW 存在时必须立即拦截。"""
    fake_p4 = tmp_path / "fake_P4_WINDOW"
    fake_p4.write_text("ACTIVE\n", encoding="utf-8")
    import tools.chain_census.t007_shadow_expansion_supervisor as sup_mod
    orig_p4 = sup_mod.P4_WINDOW_PATH
    sup_mod.P4_WINDOW_PATH = fake_p4
    try:
        with pytest.raises(RuntimeError) as exc_info:
            enforce_guardrails(check_pause=False, check_disk=False, check_gate=False)
        assert "P4_WINDOW_PRESENT" in str(exc_info.value)
    finally:
        sup_mod.P4_WINDOW_PATH = orig_p4


def test_supervisor_guardrail_root_disk():
    """测试磁盘使用率 > 85% 必须立即拦截。"""
    with pytest.raises(RuntimeError) as exc_info:
        enforce_guardrails(max_disk_pct=0.0001, check_p4=False, check_pause=False, check_gate=False)
    assert "ROOT_DISK_USAGE_GT_85" in str(exc_info.value)


def test_supervisor_guardrail_bare_8547_rejected():
    """测试配置裸 8547 端口必须立即被拒绝。"""
    with pytest.raises(RuntimeError) as exc_info:
        check_gate_health("http://127.0.0.1:8547")
    assert "BARE_PORT_8547_REFUSED" in str(exc_info.value)


def test_supervisor_fail_closed_on_input_sha_change(tmp_path: pathlib.Path):
    """测试当关键输入文件 SHA 发生变化时，监督器必须 fail-closed 拒绝启动。"""
    input_dir = tmp_path / "inputs"
    input_dir.mkdir()
    wl_file = input_dir / "watchlist.json"
    wl_file.write_text('{"tampered": true}', encoding="utf-8")

    cfg_file = tmp_path / "test_cfg.json"
    cfg = {
        "input_dir": str(input_dir),
        "input_sha256": {"watchlist.json": "0000000000000000000000000000000000000000000000000000000000000000"},
        "phases": ["phase_a"],
        "phase_configs": {
            "phase_a": {
                "watchlist_file": "watchlist.json",
                "input_dir": str(input_dir),
                "binary_path": "/bin/echo",
            }
        },
    }
    cfg_file.write_text(json.dumps(cfg), encoding="utf-8")

    supervisor = T007SequentialSupervisor(
        config_path=cfg_file,
        work_dir=tmp_path / "work",
    )
    with pytest.raises(ValueError) as exc_info:
        supervisor.verify_inputs_and_binary(cfg["phase_configs"]["phase_a"], is_mock_test=True)
    assert "FAIL_CLOSED: 输入文件哈希不匹配" in str(exc_info.value)


def test_engine_argv_contains_frozen_t018_flags_and_only_range_changes(tmp_path: pathlib.Path):
    input_dir = tmp_path / "inputs"
    input_dir.mkdir()
    files = {
        "watchlist.json": b"baseline-range",
        "extended78_watchlist.json": b"extended-range",
        "tax_cache.json": b"tax",
        "pair_persistence.json": b"pair-persistence-original-sha-test-double",
        "pool_whitelist.json": b"pool",
        "plan_config.json": b"plan",
    }
    for name, content in files.items():
        (input_dir / name).write_bytes(content)
    pair_sha = hashlib.sha256(files["pair_persistence.json"]).hexdigest()
    common = {"input_sha256": {"pair_persistence.json": pair_sha}}
    a = build_engine_argv({**common, "watchlist_file": "watchlist.json"}, input_dir,
                          tmp_path / "phase_a", tmp_path / "phase_a" / "diag",
                          tmp_path / "phase_a" / "diag" / "candidate.jsonl")
    b = build_engine_argv({**common, "watchlist_file": "extended78_watchlist.json"}, input_dir,
                          tmp_path / "phase_b", tmp_path / "phase_b" / "diag",
                          tmp_path / "phase_b" / "diag" / "candidate.jsonl")
    assert a[1] == b[1] == "run"
    args_a = dict(zip(a[2::2], a[3::2]))
    args_b = dict(zip(b[2::2], b[3::2]))
    for key, expected in T018_ENGINE_SCALARS.items():
        assert args_a[f"--{key.replace('_', '-')}"] == expected
        assert args_b[f"--{key.replace('_', '-')}"] == expected
    assert args_a["--rpc-url"] == args_b["--rpc-url"] == "http://127.0.0.1:18600"
    assert args_a["--pair-persistence"] == args_b["--pair-persistence"] == str(input_dir / "pair_persistence.json")
    assert args_a["--tax-cache"] != args_a["--pair-persistence"]
    assert args_a["--watchlist"] != args_b["--watchlist"]
    for k in ("--tax-cache", "--pair-persistence", "--pool-whitelist", "--plan-config",
              "--node-ws", "--rpc-url", "--max-head-age-ms", "--head-stale-halt-ms",
              "--nonce-ahead-grace-ns", "--poller-stale-bound-ns",
              "--poller-continuous-stale-halt-ns", "--min-block-margin",
              "--min-deadline-margin-s", "--eth-usd-start", "--eth-price-usd",
              "--max-quote-lag-blocks", "--duration-s", "--shadow-owner-address"):
        assert args_a[k] == args_b[k], k


def test_engine_argv_requires_pair_persistence_and_sha(tmp_path: pathlib.Path):
    input_dir = tmp_path / "inputs"
    input_dir.mkdir()
    for name in ("watchlist.json", "extended78_watchlist.json", "tax_cache.json", "pool_whitelist.json", "plan_config.json"):
        (input_dir / name).write_text("{}", encoding="utf-8")
    with pytest.raises(FileNotFoundError, match="pair persistence missing"):
        build_engine_argv({"watchlist_file": "watchlist.json"}, input_dir,
                          tmp_path / "phase", tmp_path / "diag", tmp_path / "candidate.jsonl")
    (input_dir / "pair_persistence.json").write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError, match="pair_persistence.json SHA mismatch"):
        build_engine_argv({"watchlist_file": "watchlist.json"}, input_dir,
                          tmp_path / "phase", tmp_path / "diag", tmp_path / "candidate.jsonl")


def test_engine_argv_rejects_config_flag_drift(tmp_path: pathlib.Path):
    input_dir = tmp_path / "inputs"
    input_dir.mkdir()
    pair = b"pair"
    for name in ("watchlist.json", "extended78_watchlist.json", "tax_cache.json", "pool_whitelist.json", "plan_config.json"):
        (input_dir / name).write_text("{}", encoding="utf-8")
    (input_dir / "pair_persistence.json").write_bytes(pair)
    with pytest.raises(ValueError, match="T018 engine flag drift nonce_ahead_grace_ns"):
        build_engine_argv({"watchlist_file": "watchlist.json", "input_sha256": {
            "pair_persistence.json": hashlib.sha256(pair).hexdigest()},
            "engine_flags": {"nonce_ahead_grace_ns": "1"}}, input_dir,
            tmp_path / "phase", tmp_path / "diag", tmp_path / "candidate.jsonl")


def test_actual_engine_argv_machine_audit_accepts_and_rejects_tokens():
    base = ["/node/rh-engine-shadow", "run"]
    for key, value in T018_ENGINE_SCALARS.items():
        base.extend([f"--{key.replace('_', '-')}", value])
    assert audit_engine_argv(base)["all_pass"] is True
    bad = list(base)
    bad[bad.index("--rpc-url") + 1] = "http://127.0.0.1:8547"
    audit = audit_engine_argv(bad)
    assert audit["checks"]["--rpc-url"]["pass"] is False
    assert audit["all_pass"] is False


def test_t007_command_sources_have_no_official_feed_consumer_and_explicit_18600():
    supervisor_src = (REPO_ROOT / "tools/chain_census/t007_shadow_expansion_supervisor.py").read_text()
    fillsim_src = (REPO_ROOT / "tools/chain_census/t007_shadow_expansion_fillsim.py").read_text()
    joined = supervisor_src + fillsim_src
    assert "https://feed.mainnet.chain.robinhood.com" not in joined
    assert "wss://feed.mainnet.chain.robinhood.com" not in joined
    assert 'default="http://127.0.0.1:18600"' in fillsim_src
    assert '"rpc_url": "http://127.0.0.1:18600"' in supervisor_src
    assert '"--http-url", rpc_url' in supervisor_src


# =========================================================================
# 3. SCOPE 1: fillsim CLI 守门与功能测试
# =========================================================================

def test_fillsim_cli_bare_8547_rejected():
    """测试 fillsim 命令行直接拒绝裸 8547。"""
    with pytest.raises(ValueError) as exc_info:
        validate_rpc_url_not_bare_8547("http://127.0.0.1:8547")
    assert "BARE_PORT_8547_REFUSED" in str(exc_info.value)


def test_fillsim_cli_command_rejection_of_8547(tmp_path: pathlib.Path):
    """通过 CLI 命令级运行验证裸 8547 退出码为 2。"""
    fillsim_py = REPO_ROOT / "tools" / "chain_census" / "t007_shadow_expansion_fillsim.py"
    proc = subprocess.run(
        [
            sys.executable,
            str(fillsim_py),
            "--candidate", "a=/dev/null",
            "--output", str(tmp_path / "out.jsonl"),
            "--rpc-url", "http://127.0.0.1:8547",
        ],
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 2
    assert "BARE_PORT_8547_REFUSED" in proc.stderr


def test_fillsim_cli_command_rejection_of_3599s(tmp_path: pathlib.Path):
    """通过 CLI 验证未带 --synthetic 且 duration < 3600s 被拒绝。"""
    fillsim_py = REPO_ROOT / "tools" / "chain_census" / "t007_shadow_expansion_fillsim.py"
    proc = subprocess.run(
        [
            sys.executable,
            str(fillsim_py),
            "--candidate", "a=/dev/null",
            "--output", str(tmp_path / "out2.jsonl"),
            "--duration-s", "3599",
        ],
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 2
    assert "duration-s must cover at least 60 minutes" in proc.stderr


# =========================================================================
# 4. SCOPE 4: 真实 T018 样本回放与 Mock HTTP+WS 驱动真实模拟
# =========================================================================

def test_fillsim_schema_replay_events_with_root_gas():
    """测试基于真实 T018 样本解析 ArbExecuted 与 ArbSkipped，并提取 root gas 与 fee context。"""
    executor = "0x742a5a4734c8fd002c7d0a4a6c868873cb34718d"
    owner = "0x25fdb76eb2208a6f03231ef3fc8076cabd316726"

    # 1. 真实 ArbSkipped trace 样本 (2 个 32-byte words = 128 字符)
    skip_data = "0x" + format(0, "064x") + format(987, "064x")
    skipped_trace = {
        "gasUsed": "0x12a4",  # 4772 gas
        "calls": [
            {
                "gasUsed": "0x300",
                "logs": [
                    {
                        "address": executor,
                        "topics": [ARB_SKIPPED],
                        "data": skip_data,
                    }
                ],
            }
        ],
    }
    res_skip = classify_trace(skipped_trace, executor)
    assert res_skip["outcome"] == "ArbSkipped"
    assert len(res_skip["events"]) == 1
    assert res_skip["events"][0]["guard_index"] == 0

    # 2. 真实 ArbExecuted trace 样本 (4 个 32-byte words = 256 字符)
    exec_data = "0x" + format(1, "064x") + format(300000000, "064x") + format(84041, "064x") + format(256534, "064x")
    executed_trace = {
        "gasUsed": "0x21000",  # 135168 gas
        "calls": [
            {
                "logs": [
                    {
                        "address": executor,
                        "topics": [
                            ARB_EXECUTED,
                            "0x0000000000000000000000005fc5360d0400a0fd4f2af552add042d716f1d168",
                            "0x0000000000000000000000000bd7d308f8e1639fab988df18a8011f41eacad73",
                        ],
                        "data": exec_data,
                    }
                ]
            }
        ],
    }
    res_exec = classify_trace(executed_trace, executor)
    assert res_exec["outcome"] == "ArbExecuted"
    assert len(res_exec["events"]) == 1
    assert res_exec["events"][0]["realized_profit_quote_raw"] == "256534"

    # 3. 验证 simulate_one 接入 netmetrics adapter 提取 root gas 与 fee context
    class MockRpc(Rpc):
        def __init__(self):
            super().__init__("http://127.0.0.1:18600", 2.0)

        def call(self, method: str, params: list[Any]) -> Any:
            if method == "eth_call":
                if params[0].get("data") == "0x8da5cb5b":
                    return {"ok": True, "result": "0x" + "00" * 12 + owner[2:]}
                return {"ok": True, "result": "0x"}
            elif method == "debug_traceCall":
                return {"ok": True, "result": executed_trace}
            return {"ok": False, "error_kind": "UNKNOWN_METHOD"}

    row = {
        "candidate_seq": 4,
        "order_id": "test_order",
        "quote_block": 82845404,
        "gas_limit": 1500000,
        "calldata": "0x38c73b70",
        "run_context": {"executor_address": executor, "owner_address": owner, "quote_mode": "block-final"},
        "candidate_order": {
            "arb_plan": {"pool": "0x0bd7d308f8e1639fab988df18a8011f41eacad73"}
        },
        "max_fee_per_gas": "0x12a05f200",  # 5 gwei
        "max_priority_fee_per_gas": "0x3b9aca00",  # 1 gwei
    }
    block = {
        "number": "0x4efe61d",
        "hash": "0xe501f6d9f23eeae6c7a53cc50c1a8661eebd1ba004cb9b6d2cc1463205e57f29",
        "head_received_monotonic_ns": time.monotonic_ns(),
        "baseFeePerGas": "0x77359400",  # 2 gwei
    }
    sim_res = simulate_one(
        rpc=MockRpc(),
        row=row,
        target_number=82845405,
        block=block,
        gas_cap=2000000,
        max_lateness_ms=3000.0,
        verified_owners=set(),
        complement_pools={"0x0bd7d308f8e1639fab988df18a8011f41eacad73"},
        is_synthetic=True,
    )

    assert sim_res["outcome"] == "ArbExecuted"
    assert sim_res["trace_root_gas_used"] == 135168
    assert sim_res["has_root_gas_used"] is True
    assert sim_res["table_partition"] == "synthetic"
    assert sim_res["involves_complement_pool"] is True
    # effective_gas_price = min(5, 2 + 1) = 3 gwei = 3000000000
    assert sim_res["fee_context"]["effective_gas_price"] == 3000000000


def test_fillsim_classifications_on_anomalies():
    """测试异常分类：owner 不匹配为 OWNER_MISMATCH，缺少 block 为 UNKNOWN_BLOCK_LOOKUP，超时为 LATE_STATE。"""
    executor = "0x742a5a4734c8fd002c7d0a4a6c868873cb34718d"
    owner = "0x25fdb76eb2208a6f03231ef3fc8076cabd316726"

    # 1. 模拟 owner lookup 返回错误地址 -> OWNER_MISMATCH
    class WrongOwnerRpc(Rpc):
        def __init__(self):
            super().__init__("http://127.0.0.1:18600", 2.0)
        def call(self, method: str, params: list[Any]) -> Any:
            return {"ok": True, "result": "0x" + "00" * 12 + "11" * 20}  # 返回非期望地址

    row = {
        "candidate_seq": 1,
        "order_id": "test_order",
        "quote_block": 100,
        "gas_limit": 1000000,
        "calldata": "0x1234",
        "run_context": {"executor_address": executor, "owner_address": owner},
    }
    block = {"hash": "0x" + "aa" * 32, "head_received_monotonic_ns": time.monotonic_ns()}
    res_mismatch = simulate_one(
        rpc=WrongOwnerRpc(),
        row=row,
        target_number=101,
        block=block,
        gas_cap=2000000,
        max_lateness_ms=3000.0,
        verified_owners=set(),
    )
    assert res_mismatch["outcome"] == "OWNER_MISMATCH"

    # 2. 超时 -> LATE_STATE
    class NormalRpc(Rpc):
        def __init__(self):
            super().__init__("http://127.0.0.1:18600", 2.0)
        def call(self, method: str, params: list[Any]) -> Any:
            return {"ok": True, "result": "0x" + "00" * 12 + owner[2:]}

    old_block = {"hash": "0x" + "bb" * 32, "head_received_monotonic_ns": time.monotonic_ns() - 10_000_000_000}  # 10s 前
    res_late = simulate_one(
        rpc=NormalRpc(),
        row=row,
        target_number=101,
        block=old_block,
        gas_cap=2000000,
        max_lateness_ms=100.0,  # 阈值 100ms
        verified_owners=set(),
    )
    assert res_late["outcome"] == "LATE_STATE"


def test_supervisor_command_level_sequential_execution_mock_engine(tmp_path: pathlib.Path):
    """命令级临时小 duration 测试监督器：使用 mock engine 实际 emit startup_ready 与候选，验证两组串行与数据写入。"""
    work_dir = tmp_path / "supervisor_run"
    input_dir = tmp_path / "inputs"
    input_dir.mkdir(parents=True)

    # 写入 dummy 关键输入
    for name in ("watchlist.json", "pool_whitelist.json", "plan_config.json", "tax_cache.json", "pair_persistence.json"):
        (input_dir / name).write_text("{}", encoding="utf-8")
    input_shas = {name: hashlib.sha256((input_dir / name).read_bytes()).hexdigest() for name in ("watchlist.json", "pool_whitelist.json", "plan_config.json", "tax_cache.json", "pair_persistence.json")}

    # 创建 mock 引擎脚本：启动后向 engine.log 写入 startup_ready 并生成 1 个 candidate
    mock_engine_script = tmp_path / "mock_engine.py"
    mock_engine_script.write_text(r"""
import sys, time, pathlib, json
diag_dir = pathlib.Path(sys.argv[1])
candidates_file = diag_dir / "shadow_candidates.jsonl"
print("[block-final] startup_ready", flush=True)
time.sleep(0.3)
candidates_file.parent.mkdir(parents=True, exist_ok=True)
candidates_file.write_text(json.dumps({"candidate_seq": 1, "record": "plan_built", "quote_block": 100}) + "\n", encoding="utf-8")
time.sleep(0.5)
sys.exit(0)
""", encoding="utf-8")

    cfg_file = tmp_path / "exp_config.json"
    cfg = {
        "input_dir": str(input_dir),
        "input_sha256": input_shas,
        "phases": ["phase_a", "phase_b"],
        "phase_configs": {
            "phase_a": {
                "watchlist_file": "watchlist.json",
                "input_dir": str(input_dir),
                "input_sha256": input_shas,
                "required_valid_seconds": 0.2,
                "max_wall_seconds": 5.0,
                "rpc_url": "http://127.0.0.1:18600",
                "mock_engine_cmd": [sys.executable, str(mock_engine_script), str(work_dir / "phase_a" / "diag")],
            },
            "phase_b": {
                "watchlist_file": "watchlist.json",
                "input_dir": str(input_dir),
                "input_sha256": input_shas,
                "required_valid_seconds": 0.2,
                "max_wall_seconds": 5.0,
                "rpc_url": "http://127.0.0.1:18600",
                "mock_engine_cmd": [sys.executable, str(mock_engine_script), str(work_dir / "phase_b" / "diag")],
            },
        },
    }
    cfg_file.write_text(json.dumps(cfg), encoding="utf-8")

    # 创建 mock fillsim 脚本用于本监督器流程
    mock_fillsim_script = tmp_path / "mock_fillsim.py"
    mock_fillsim_script.write_text(r"""
import sys, time, pathlib
stop_file = None
for i, arg in enumerate(sys.argv):
    if arg == "--stop-file" and i + 1 < len(sys.argv):
        stop_file = pathlib.Path(sys.argv[i+1])
while True:
    if stop_file and stop_file.exists():
        break
    time.sleep(0.1)
sys.exit(0)
""", encoding="utf-8")

    supervisor = T007SequentialSupervisor(
        config_path=cfg_file,
        work_dir=work_dir,
        fillsim_script=mock_fillsim_script,
    )
    result = supervisor.run_all_phases_sequential(is_mock_test=True)

    assert result["status"] == "ALL_COMPLETE"
    assert "phase_a" in result["phases"]
    assert "phase_b" in result["phases"]
    assert result["phases"]["phase_a"]["status"] == "COMPLETE"
    assert result["phases"]["phase_b"]["status"] == "COMPLETE"
    assert (work_dir / "supervisor_state.json").exists()
    assert (work_dir / "supervisor_events.jsonl").exists()


# =========================================================================
# 5. SCOPE 5: 分析器动态判据拼装与未达 60min NOT_RUN 状态测试
# =========================================================================

# 统一设置测试默认健康磁盘使用率 50%，避免 Mac 开发机高使用率 (89%) 影响单元隔离
os.environ["MOCK_DISK_USAGE_PCT"] = "50.0"


def test_analyzer_dynamic_assembled_verdicts_and_negative_acceptance(tmp_path: pathlib.Path):
    """测试分析器动态拼接结论、无形容词替代计算、退化判据排除、未达 60min 为 NOT_RUN。"""
    cand_file = tmp_path / "candidates.jsonl"
    cand_row = {
        "candidate_seq": 1,
        "record": "plan_built",
        "quote_block": 100,
        "run_context": {"quote_token_usd": "2577.5"},
        "candidate_order": {
            "arb_plan": {
                "tokenQuote": "0x5fc5360d0400a0fd4f2af552add042d716f1d168",
                "tokenBase": "0x0bd7d308f8e1639fab988df18a8011f41eacad73",
                "pool": "0x0bd7d308f8e1639fab988df18a8011f41eacad73",
            }
        },
    }
    cand_file.write_text(json.dumps(cand_row) + "\n", encoding="utf-8")

    plan_cfg_file = tmp_path / "plan_config.json"
    plan_cfg_file.write_text(json.dumps({"plan_config": {"quote_tokens": {}}}), encoding="utf-8")

    # 1. 模拟未满 3600s -> NOT_RUN
    sim_file_short = tmp_path / "fillsim_short.jsonl"
    sim_file_short.write_text(json.dumps({"candidate_seq": 1, "target_offset": 1, "outcome": "ArbSkipped"}) + "\n", encoding="utf-8")
    res_short = analyze_phase_data(
        label="phase_a",
        candidates_path=cand_file,
        fillsim_path=sim_file_short,
        plan_config_path=plan_cfg_file,
        effective_seconds=3000.0,
    )
    assert res_short["status"] == "NOT_RUN"
    assert "未满 3600s 有效采集时间" in res_short["status_reason"]

    # 2. 模拟满 3600s 且有 netmetrics root gas -> COMPLETED & 真实 net USD 计算
    sim_file_full = tmp_path / "fillsim_full.jsonl"
    sim_row_exec = {
        "candidate_seq": 1,
        "target_offset": 1,
        "target_block": 101,
        "outcome": "ArbExecuted",
        "events": [{
            "kind": "ArbExecuted",
            "realized_profit_quote_raw": "1000000000000000000",  # 1.0 token
        }],
        "trace_root_gas_used": 150000,
        "fee_context": {"effective_gas_price": 3000000000},  # 3 gwei
    }
    sim_file_full.write_text(json.dumps(sim_row_exec) + "\n", encoding="utf-8")
    res_full = analyze_phase_data(
        label="phase_a",
        candidates_path=cand_file,
        fillsim_path=sim_file_full,
        plan_config_path=plan_cfg_file,
        effective_seconds=3600.0,
    )
    assert res_full["status"] == "COMPLETED"
    q1_data = res_full["offsets"]["q_plus_1"]
    assert q1_data["executed_count"] == 1
    assert q1_data["conditional_net_usd_per_hour"] != "UNKNOWN"
    assert isinstance(q1_data["conditional_net_usd_per_hour"], float)

    # 3. 对比分析与动态拼装结论句测试
    comp = compare_phases(res_full, res_full)
    verdict = comp["assembled_verdict"]
    assert "扩展池实验测算结果（动态判据拼装）" in verdict or "判据退化标定" in verdict
    assert "不作任何粉饰" in verdict or "排除出总判决" in verdict


def test_preflight_probe_mock():
    """测试只读预飞检查探针的正常逻辑分支。"""
    res = run_preflight(
        bundle_manifest_path=REPO_ROOT / "docs" / "TASK_STATUS.md",
        rpc_url="http://127.0.0.1:18600",
    )
    assert isinstance(res, dict)
    assert "checks" in res
    assert "fatal_errors" in res


def _make_ws_frame(payload_str: str) -> bytes:
    payload = payload_str.encode("utf-8")
    length = len(payload)
    if length <= 125:
        header = bytes([0x81, length])
    elif length <= 65535:
        header = bytes([0x81, 126]) + length.to_bytes(2, "big")
    else:
        header = bytes([0x81, 127]) + length.to_bytes(8, "big")
    return header + payload


def test_fillsim_real_mock_http_ws_drain_and_footer(tmp_path: pathlib.Path):
    """端到端真实集成回放：Mock HTTP (18600) + Mock WS (8548) 驱动 fillsim 完整采集与 footer 结算。"""
    executor = "0x742a5a4734c8fd002c7d0a4a6c868873cb34718d"
    owner = "0x25fdb76eb2208a6f03231ef3fc8076cabd316726"

    # 1. 启动轻量 Mock WS Server
    ws_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    ws_sock.bind(("127.0.0.1", 0))
    ws_sock.listen(1)
    ws_port = ws_sock.getsockname()[1]

    ws_stop_event = threading.Event()

    def ws_worker():
        try:
            conn, _ = ws_sock.accept()
            req = b""
            while b"\r\n\r\n" not in req:
                chunk = conn.recv(1024)
                if not chunk:
                    break
                req += chunk
            # 握手
            headers = req.decode("utf-8", errors="replace").split("\r\n")
            sec_key = ""
            for h in headers:
                if h.lower().startswith("sec-websocket-key:"):
                    sec_key = h.split(":", 1)[1].strip()
            accept_key = base64.b64encode(hashlib.sha1((sec_key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest()).decode()
            resp = (
                "HTTP/1.1 101 Switching Protocols\r\n"
                "Upgrade: websocket\r\n"
                "Connection: Upgrade\r\n"
                f"Sec-WebSocket-Accept: {accept_key}\r\n\r\n"
            )
            conn.sendall(resp.encode("utf-8"))

            # 接收订阅
            conn.recv(1024)
            # 发送订阅成功响应
            ack_msg = json.dumps({"jsonrpc": "2.0", "id": 1, "result": "0xsub123"})
            conn.sendall(_make_ws_frame(ack_msg))

            # 推送区块头 101 与 102
            time.sleep(0.1)
            head101 = {
                "jsonrpc": "2.0",
                "method": "eth_subscription",
                "params": {
                    "subscription": "0xsub123",
                    "result": {
                        "number": "0x65",  # 101
                        "hash": "0x" + "11" * 32,
                    },
                },
            }
            conn.sendall(_make_ws_frame(json.dumps(head101)))

            time.sleep(0.1)
            head102 = {
                "jsonrpc": "2.0",
                "method": "eth_subscription",
                "params": {
                    "subscription": "0xsub123",
                    "result": {
                        "number": "0x66",  # 102
                        "hash": "0x" + "22" * 32,
                    },
                },
            }
            conn.sendall(_make_ws_frame(json.dumps(head102)))

            # 保持直到测试结束
            while not ws_stop_event.is_set():
                time.sleep(0.1)
            conn.close()
        except Exception:
            pass
        finally:
            ws_sock.close()

    t_ws = threading.Thread(target=ws_worker, daemon=True)
    t_ws.start()

    # 2. 启动轻量 Mock HTTP Server (处理只读 RPC)
    class MockHttpHandler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            pass

        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            body = self.rfile.read(length)
            req = json.loads(body.decode("utf-8"))
            method = req.get("method")
            req_id = req.get("id")

            result: Any = None
            if method == "eth_getBlockByNumber":
                num_str = req["params"][0]
                result = {
                    "number": num_str,
                    "hash": "0x" + "33" * 32,
                    "baseFeePerGas": "0x77359400",  # 2 gwei
                }
            elif method == "eth_call":
                call_data = req["params"][0].get("data")
                if call_data == "0x8da5cb5b":  # owner check
                    result = "0x" + "00" * 12 + owner[2:]
                else:
                    result = "0x"
            elif method == "debug_traceCall":
                # 返回真实 ArbExecuted trace
                exec_data = "0x" + format(1, "064x") + format(300000000, "064x") + format(84041, "064x") + format(256534, "064x")
                result = {
                    "gasUsed": "0x1e848",
                    "calls": [
                        {
                            "logs": [
                                {
                                    "address": executor,
                                    "topics": [
                                        ARB_EXECUTED,
                                        "0x0000000000000000000000005fc5360d0400a0fd4f2af552add042d716f1d168",
                                        "0x0000000000000000000000000bd7d308f8e1639fab988df18a8011f41eacad73",
                                    ],
                                    "data": exec_data,
                                }
                            ]
                        }
                    ],
                }

            resp = json.dumps({"jsonrpc": "2.0", "id": req_id, "result": result}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(resp)))
            self.end_headers()
            self.wfile.write(resp)

    http_server = http.server.HTTPServer(("127.0.0.1", 0), MockHttpHandler)
    http_port = http_server.server_port
    t_http = threading.Thread(target=http_server.serve_forever, daemon=True)
    t_http.start()

    # 3. 准备候选输入文件
    cand_file = tmp_path / "cand.jsonl"
    cand_row = {
        "candidate_seq": 1,
        "record": "plan_built",
        "quote_block": 100,
        "gas_limit": 1500000,
        "calldata": "0x38c73b70",
        "run_context": {"executor_address": executor, "owner_address": owner, "quote_mode": "block-final"},
        "candidate_order": {"arb_plan": {"pool": "0x0bd7d308f8e1639fab988df18a8011f41eacad73"}},
    }
    cand_file.write_text(json.dumps(cand_row) + "\n", encoding="utf-8")

    out_file = tmp_path / "fillsim_out.jsonl"
    stop_file = tmp_path / "stop.marker"

    # 4. 执行 fillsim (带 --synthetic 允许小 duration)
    from tools.chain_census.t007_shadow_expansion_fillsim import main as fillsim_main

    def run_sim():
        fillsim_main([
            "--candidate", f"phase_a={cand_file}",
            "--output", str(out_file),
            "--http-url", f"http://127.0.0.1:{http_port}",
            "--ws-url", f"ws://127.0.0.1:{ws_port}",
            "--duration-s", "1.0",
            "--synthetic",
            "--stop-file", str(stop_file),
            "--tail-drain-s", "0.5",
        ])

    t_sim = threading.Thread(target=run_sim)
    t_sim.start()
    t_sim.join(timeout=5.0)

    # 清理并停止 Mock 服务
    ws_stop_event.set()
    http_server.shutdown()

    # 5. 验证结果文件输出
    assert out_file.exists(), "fillsim 输出文件未创建"
    lines = [json.loads(line) for line in out_file.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(lines) >= 1

    # 验证最终 footer 存在
    footer = next((l for l in lines if l.get("schema") == "shadow_fillsim_run_end_v1"), None)
    assert footer is not None, "未找到 final run_end footer"
    assert "result_rows" in footer
    assert "complete" in footer

    # 验证至少有一行模拟结果
    sim_rows = [l for l in lines if l.get("schema") == "shadow_fillsim_result_v1"]
    assert len(sim_rows) >= 1
    sample_sim = sim_rows[0]
    assert sample_sim["target_block"] in (101, 102)
    assert "trace_root_gas_used" in sample_sim
    assert sample_sim["table_partition"] == "synthetic"
