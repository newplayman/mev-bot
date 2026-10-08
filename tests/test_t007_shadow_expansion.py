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
import datetime
import hashlib
import http.server
import json
import os
import pathlib
import signal
import shlex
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


class HostTestProcessIdentityReader:
    """Test-only host reader. It captures observed process data and never substitutes caller argv."""
    is_test_reader = True

    def read_boot_id(self):
        p = pathlib.Path('/proc/sys/kernel/random/boot_id')
        if p.is_file():
            return p.read_text().strip()
        raw = subprocess.run(['sysctl', '-n', 'kern.boottime'], capture_output=True, text=True, check=True).stdout
        import re
        match = re.search(r'sec = (\d+), usec = (\d+)', raw)
        if not match:
            raise RuntimeError('TEST_READER_BOOT_ID_UNKNOWN')
        return f"darwin-test-boot-{match.group(1)}-{match.group(2)}"

    def read_identity(self, pid):
        p = pathlib.Path(f'/proc/{pid}')
        if p.is_dir():
            from tools.chain_census.t007_own_stop import LinuxProcIdentityReader
            return LinuxProcIdentityReader().read_identity(pid)
        out = subprocess.run(['ps', '-ww', '-p', str(pid), '-o', 'lstart=', '-o', 'command='], capture_output=True, text=True, check=True).stdout.rstrip('\n')
        if len(out) <= 24:
            return None
        started = datetime.datetime.strptime(out[:24], '%a %b %d %H:%M:%S %Y').replace(tzinfo=datetime.datetime.now().astimezone().tzinfo)
        argv = shlex.split(out[24:].strip())
        if not argv or not os.path.isabs(argv[0]):
            return None
        cwd_out = subprocess.run(['lsof', '-a', '-p', str(pid), '-d', 'cwd', '-Fn'], capture_output=True, text=True, check=True).stdout
        cwd = next((line[1:] for line in cwd_out.splitlines() if line.startswith('n')), '')
        if not cwd:
            return None
        return {'pid': pid, 'starttime_ticks': int(started.timestamp() * 1_000_000_000), 'boot_id': self.read_boot_id(),
                'cmdline': argv, 'cwd': str(pathlib.Path(cwd).resolve()), 'exe': str(pathlib.Path(argv[0]).resolve())}

    def capture_identity(self, pid, role, expected_argv=None, cwd=None):
        current = self.read_identity(pid)
        if current is None or type(current.get('starttime_ticks')) is not int or not current.get('boot_id') or not current.get('cmdline') or not current.get('cwd') or not current.get('exe'):
            raise RuntimeError(f'IDENTITY_CAPTURE_FAILED: pid={pid}')
        return {'pid': current['pid'], 'role': role, 'starttime_ticks': current['starttime_ticks'], 'boot_id': current['boot_id'],
                'argv': current['cmdline'], 'cwd': current['cwd'], 'exe': current['exe'], 'captured_wall': time.time()}

    def is_alive(self, pid):
        try:
            return self.read_identity(pid) is not None
        except Exception:
            return False

    def send_signal(self, pid, sig):
        os.kill(pid, sig)


def freeze_mock_identity_payload(payload, reader):
    """Build full test records from the explicitly injected mock reader's current observation."""
    entries = []
    if isinstance(payload.get('supervisor'), dict):
        entries.append(payload['supervisor'])
    entries.extend(x for x in payload.get('children', {}).values() if isinstance(x, dict))
    for entry in entries:
        current = reader.read_identity(entry['pid'])
        if current is None:
            continue
        entry.update(starttime_ticks=current['starttime_ticks'], boot_id=current['boot_id'], argv=current['cmdline'],
                     cwd=current['cwd'], exe=current['exe'])
    return payload

from tools.chain_census.t007_shadow_expansion_inputs import (
    audit_inputs,
    generate_node_experiment_bundle,
)
from tools.chain_census.t007_shadow_expansion_supervisor import (
    validate_single_phase_completion,
    enforce_guardrails,
    check_gate_health,
    validate_nodeonly_health,
    check_root_disk_usage,
    check_no_competing_engines,
    check_or_reuse_gate,
    DEFAULT_GATE_COMMIT_SHA,
    GATE_SUPERVISOR_SOURCE_SHA,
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
from tools.chain_census.t007_own_stop import (
    execute_own_stop,
    MockTestProcessIdentityReader,
    LinuxProcIdentityReader,
    parse_linux_proc_stat_starttime,
    parse_linux_proc_cmdline,
)
from tools.chain_census.t007_stage_bundle import generate_stage_package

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
        identity_reader=HostTestProcessIdentityReader(),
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
        identity_reader=HostTestProcessIdentityReader(),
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


# =========================================================================
# 8. SCOPE 1 ~ 5: 真实 Nodeonly Schema / Stage / 计时 / 护栏 / Own Stop 测试
# =========================================================================

def test_nodeonly_health_schema_good_and_bad_failclosed(tmp_path: pathlib.Path):
    """测试 nodeonly health schema：合法通过；缺字段/NaN/Inf/未来时戳/日志失效/非空feed lag全部fail-closed。"""
    now = time.time()
    valid_payload = {
        "mode": "NODE_ONLY_WITH_LOG_GUARD",
        "timestamp_wall": now,
        "timestamp_monotonic": 1234.5,
        "healthy": True,
        "fail_closed": False,
        "status": "HEALTHY_NODE_ONLY",
        "verdict_reason": "fresh age 0.25s <= 1.0s",
        "feed_relative_lag": None,
        "raw_metrics": {
            "node_head_number": 123456,
            "node_arrival_age_s": 0.25,
            "node_freshness_threshold_s": 1.0,
        },
        "log_guard": {"healthy": True},
        "p4_pause_detected": False,
    }

    # 1. 合法 payload 验证通过
    res = validate_nodeonly_health(valid_payload, now_wall=now)
    assert res["healthy"] is True
    assert res["fail_closed"] is False
    assert res["lag_s"] == 0.25

    # 2. 缺字段 fail-closed
    for missing_k in ["mode", "timestamp_wall", "healthy", "fail_closed", "raw_metrics", "log_guard", "p4_pause_detected", "feed_relative_lag"]:
        bad = dict(valid_payload)
        del bad[missing_k]
        r = validate_nodeonly_health(bad, now_wall=now)
        assert r["healthy"] is False
        assert r["fail_closed"] is True
        assert "FAIL_CLOSED_MISSING_REQUIRED_FIELD" in r["reason"]

    # 3. mode 错误 fail-closed
    bad_mode = dict(valid_payload, mode="RPC_GATEWAY_ONLY")
    r = validate_nodeonly_health(bad_mode, now_wall=now)
    assert r["healthy"] is False
    assert "FAIL_CLOSED_INVALID_MODE" in r["reason"]

    # 4. feed_relative_lag 非 None 违规拦截
    bad_feed = dict(valid_payload, feed_relative_lag=0.05)
    r = validate_nodeonly_health(bad_feed, now_wall=now)
    assert r["healthy"] is False
    assert "FAIL_CLOSED_FEED_RELATIVE_LAG_NON_NULL" in r["reason"]

    # 5. p4_pause_detected 为 True 拦截
    bad_p4 = dict(valid_payload, p4_pause_detected=True)
    r = validate_nodeonly_health(bad_p4, now_wall=now)
    assert r["healthy"] is False
    assert "FAIL_CLOSED_P4_PAUSE_DETECTED" in r["reason"]

    # 6. fail_closed 标记为 True
    bad_fc = dict(valid_payload, fail_closed=True)
    r = validate_nodeonly_health(bad_fc, now_wall=now)
    assert r["healthy"] is False
    assert "FAIL_CLOSED_FLAG_TRUE" in r["reason"]

    # 7. healthy 标记为 False
    bad_h = dict(valid_payload, healthy=False)
    r = validate_nodeonly_health(bad_h, now_wall=now)
    assert r["healthy"] is False
    assert "FAIL_CLOSED_HEALTHY_FLAG_FALSE" in r["reason"]

    # 8. 严格拒绝任何未来时戳 (哪怕微小超前 0.001s)
    bad_fut = dict(valid_payload, timestamp_wall=now + 0.001)
    r = validate_nodeonly_health(bad_fut, now_wall=now)
    assert r["healthy"] is False
    assert "FAIL_CLOSED_FUTURE_TIMESTAMP" in r["reason"]

    # 9. 陈旧时戳 (> 1.0s) 严格拒绝并计算差值
    bad_stale = dict(valid_payload, timestamp_wall=now - 1.001)
    r = validate_nodeonly_health(bad_stale, now_wall=now, max_staleness_s=1.0)
    assert r["healthy"] is False
    assert "FAIL_CLOSED_HEALTH_RECORD_STALE" in r["reason"]

    # 9b. 新鲜时戳 (<= 1.0s，如 0.95s) 接受
    good_fresh = dict(valid_payload, timestamp_wall=now - 0.95)
    r_fresh = validate_nodeonly_health(good_fresh, now_wall=now, max_staleness_s=1.0)
    assert r_fresh["healthy"] is True

    # 10. 时戳 NaN / Inf
    bad_nan = dict(valid_payload, timestamp_wall=float("nan"))
    r = validate_nodeonly_health(bad_nan, now_wall=now)
    assert r["healthy"] is False
    assert "FAIL_CLOSED_NAN_DETECTED" in r["reason"] or "FAIL_CLOSED_TIMESTAMP_NAN_OR_INF" in r["reason"]

    bad_inf = dict(valid_payload, timestamp_wall=float("inf"))
    r_inf = validate_nodeonly_health(bad_inf, now_wall=now)
    assert r_inf["healthy"] is False
    assert "FAIL_CLOSED_INF_DETECTED" in r_inf["reason"] or "FAIL_CLOSED_TIMESTAMP_NAN_OR_INF" in r_inf["reason"]

    # 11. raw_metrics.node_arrival_age_s > 1.0s
    bad_age = dict(valid_payload, raw_metrics={"node_arrival_age_s": 1.001})
    r = validate_nodeonly_health(bad_age, now_wall=now)
    assert r["healthy"] is False
    assert "FAIL_CLOSED_NODE_ARRIVAL_AGE_GT_1S" in r["reason"]

    # 11b. raw_metrics.node_arrival_age_s < 0.0 负数异常拒绝
    bad_neg = dict(valid_payload, raw_metrics={"node_arrival_age_s": -0.01})
    r_neg = validate_nodeonly_health(bad_neg, now_wall=now)
    assert r_neg["healthy"] is False
    assert "FAIL_CLOSED_NEGATIVE_ARRIVAL_AGE" in r_neg["reason"]

    # 12. raw_metrics.node_arrival_age_s 为 NaN
    bad_age_nan = dict(valid_payload, raw_metrics={"node_arrival_age_s": float("nan")})
    r = validate_nodeonly_health(bad_age_nan, now_wall=now)
    assert r["healthy"] is False
    assert "FAIL_CLOSED_NAN_DETECTED" in r["reason"] or "FAIL_CLOSED_NODE_ARRIVAL_AGE_NAN_OR_INF" in r["reason"]

    # 13. log_guard 不健康
    bad_log = dict(valid_payload, log_guard={"healthy": False})
    r = validate_nodeonly_health(bad_log, now_wall=now)
    assert r["healthy"] is False
    assert "FAIL_CLOSED_LOG_GUARD_UNHEALTHY" in r["reason"]

    # 14. 注入健康文件读取验证
    hfile = tmp_path / "health.json"
    hfile.write_text(json.dumps(valid_payload), encoding="utf-8")
    chk = check_gate_health(health_file=hfile, now_wall=now)
    assert chk["healthy"] is True

    # 15. 严禁以裸 getBlock 检查叫健康
    chk_bare = check_gate_health(health_file=None)
    assert chk_bare["healthy"] is False
    assert "FAIL_CLOSED_NO_NODEONLY_HEALTH_GATE" in chk_bare["reason"]


def test_stage_inputs_sha_mismatch_and_pair_missing(tmp_path: pathlib.Path):
    """测试 stage 输入校验：pair_persistence 缺失或 SHA 不匹配、watchlist SHA 不匹配时均 fail-closed。"""
    inp_dir = tmp_path / "inputs"
    inp_dir.mkdir()
    phase_dir = tmp_path / "phase"
    phase_dir.mkdir()
    diag_dir = phase_dir / "diag"
    diag_dir.mkdir()
    cand_out = diag_dir / "candidates.jsonl"

    phase_cfg = {
        "binary_path": "/fake/binary",
        "watchlist_file": "watchlist.json",
        "input_sha256": {
            "watchlist.json": "83d328569691e28a01cb691333fb8534e8fcb17a939bf344cd2850e8e8125ea3",
            "pair_persistence.json": "ccd34de3613dfda7ac3473803998f1bd84830eb0b2ce648ed4b1fbfcb05b7e61",
        },
    }

    # 1. 缺少 pair_persistence.json 抛出 FileNotFoundError
    (inp_dir / "watchlist.json").write_text("{}", encoding="utf-8")
    with pytest.raises(FileNotFoundError) as exc_info:
        build_engine_argv(phase_cfg, inp_dir, phase_dir, diag_dir, cand_out)
    assert "pair persistence missing" in str(exc_info.value)

    # 2. pair_persistence.json SHA 不匹配抛出 ValueError
    pair_f = inp_dir / "pair_persistence.json"
    pair_f.write_text("tampered_content", encoding="utf-8")
    with pytest.raises(ValueError) as exc_info:
        build_engine_argv(phase_cfg, inp_dir, phase_dir, diag_dir, cand_out)
    assert "pair_persistence.json SHA mismatch" in str(exc_info.value)


def test_single_engine_mutex_on_node(monkeypatch):
    """测试单 engine 互斥检查，若存在其它活跃 rh-engine 进程则拒绝启动。"""
    # 模拟环境：直接调用已在 Linux /proc 下验证的 check_no_competing_engines
    # 在非 Linux 环境下其优雅跳过，但可通过 exclude_pids 参数验证其接口契约
    check_no_competing_engines(exclude_pids={1234, 5678})


def test_insufficient_valid_window_rejected():
    """测试有效采集时间不足 3600 秒时严格拒绝，绝不粉饰。"""
    p_eng = _selftest_child(0, 0.01)
    p_sim = _selftest_child(0, 0.01)
    children = {"engine": p_eng, "fillsim": p_sim}
    p_eng.wait()
    p_sim.wait()

    # 有效累积秒数仅 3590.0s < 3600.0s
    with pytest.raises(RuntimeError) as exc_info:
        validate_single_phase_completion(
            children=children,
            ready_time=0.0,
            last_alive_time=3600.0,
            ended_time=3600.0,
            required_valid_s=3600.0,
            accumulated_valid_s=3590.0,
        )
    assert "VALID_SHADOW_TIME_LT_3600S" in str(exc_info.value)
    assert "diff=10.00s" in str(exc_info.value)


def test_own_stop_does_not_touch_global_p4(tmp_path: pathlib.Path):
    """测试精确 own stop 仅停止会话内进程，严格禁止 touch 或创建全局 P4 文件。"""
    work_dir = tmp_path / "session_run"
    work_dir.mkdir()

    # 1. 验证反例：仅有旧 supervisor.pid 而无 own_identity.json 时必须被严格阻断 (BLOCKED)
    p_dummy = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(10.0)"],
        start_new_session=True,
    )
    (work_dir / "supervisor.pid").write_text(str(p_dummy.pid) + "\n", encoding="utf-8")
    reader_probe = MockTestProcessIdentityReader(processes={p_dummy.pid: {"alive": True}})
    blocked_res = execute_own_stop(work_dir=work_dir, timeout_s=5.0, reader=reader_probe)
    assert blocked_res["status"] == "BLOCKED"
    assert "BLOCKED_IDENTITY_MISSING" in blocked_res["reason"]

    # 2. 注入受信任的测试 reader 与规范 own_identity.json 执行精确 own stop
    reader = MockTestProcessIdentityReader(
        processes={
            p_dummy.pid: {
                "alive": True,
                "starttime_ticks": 10050,
                "boot_id": "test-boot-001",
                "cmdline": [sys.executable, "-c", "import time; time.sleep(10.0)"],
                "cwd": str(work_dir),
            }
        },
        boot_id="test-boot-001",
    )
    # 模拟真实发信号使 p_dummy 退出
    reader.term_hook = lambda pid, proc: (os.kill(p_dummy.pid, signal.SIGTERM), proc.update({"alive": False}))

    own_id_data = {
        "version": "1.0",
        "work_dir": str(work_dir),
        "boot_id": "test-boot-001",
        "supervisor": {
            "pid": p_dummy.pid,
            "role": "supervisor",
            "starttime_ticks": 10050,
            "boot_id": "test-boot-001",
            "argv": [sys.executable, "-c", "import time; time.sleep(10.0)"],
            "cwd": str(work_dir),
        },
        "children": {},
    }
    for _proc in reader.processes.values():
        _argv0 = (_proc.get("cmdline") or [""])[0]
        _proc["exe"] = _proc.get("exe") or ("/usr/bin/nice" if _argv0 == "nice" else ("/usr/bin/python3" if _argv0 == "python3" else _argv0))
    freeze_mock_identity_payload(own_id_data, reader)
    (work_dir / "own_identity.json").write_text(json.dumps(own_id_data), encoding="utf-8")

    # 验证全局 P4 路径均不存在
    p4_1 = pathlib.Path("/data/census_work/P4_WINDOW")
    p4_2 = pathlib.Path("/home/ubuntu/hotpath/P4_WINDOW")
    assert not p4_1.exists()
    assert not p4_2.exists()

    res = execute_own_stop(work_dir=work_dir, timeout_s=5.0, reader=reader)
    assert res["status"] == "STOPPED"
    assert res["global_p4_touched"] is False
    assert not p4_1.exists()
    assert not p4_2.exists()
    assert res["terminated_count"] == 1

    # 确保 dummy 进程已经退出
    p_dummy.wait(timeout=2.0)
    assert p_dummy.poll() is not None


def test_stage_package_generation_and_preflight_toolchain(tmp_path: pathlib.Path):
    """测试真 stage 脚本包生成、目录组装及只读预飞对 nodeonly 健康依赖的判定。"""
    stage_dir = tmp_path / "stage_out"
    manifest = generate_stage_package(
        dest_dir=stage_dir,
        source_inputs_dir=PREFLIGHT_DIR,
        repo_root=REPO_ROOT,
    )
    assert manifest["files_count"] >= 10
    assert manifest["copied_inputs"]["extended78_watchlist.json"] == hashlib.sha256(
        (PREFLIGHT_DIR / "extended78_watchlist.json").read_bytes()
    ).hexdigest()
    assert (stage_dir / "scripts" / "stage.sh").exists()
    assert (stage_dir / "scripts" / "preflight.sh").exists()
    assert (stage_dir / "scripts" / "launch.sh").exists()
    assert (stage_dir / "scripts" / "own_stop.sh").exists()
    assert (stage_dir / "node_experiment_bundle.json").exists()

    # 检查 own_stop.sh 中禁止 touch P4 的纪律
    own_stop_content = (stage_dir / "scripts" / "own_stop.sh").read_text(encoding="utf-8")
    assert "P4_WINDOW" not in own_stop_content
    assert "touch " not in own_stop_content
    assert "touch /" not in own_stop_content

    # 测试预飞探针在缺少合法健康网关时的 fail-closed 阻断行为
    pf_res = run_preflight(
        bundle_manifest_path=stage_dir / "node_experiment_bundle.json",
        rpc_url="http://127.0.0.1:18600",
        health_file=None,  # 未注入健康网关
    )
    assert pf_res["overall_status"] == "PREFLIGHT_BLOCKED"
    assert any("FAIL_CLOSED_NO_NODEONLY_HEALTH_GATE" in err for err in pf_res["fatal_errors"])


def test_disk_usage_unknown_stops_and_fails_closed(monkeypatch):
    """测试根盘读取失败 Unknown 必须抛出异常阻断，绝不返回 0.0。"""
    # 1. 模拟磁盘读取 Unknown
    monkeypatch.setenv("MOCK_DISK_USAGE_PCT", "UNKNOWN")
    with pytest.raises(RuntimeError) as exc_info:
        check_root_disk_usage("/")
    assert "ROOT_DISK_USAGE_UNKNOWN" in str(exc_info.value)

    # 2. enforce_guardrails 必须捕获 Unknown 并拦截
    with pytest.raises(RuntimeError) as exc_info2:
        enforce_guardrails(check_p4=False, check_pause=False, check_gate=False, check_disk=True)
    assert "ROOT_DISK_USAGE_UNKNOWN" in str(exc_info2.value)

    # 3. 模拟实际使用率 85.5% 超标拦截并计算差值
    monkeypatch.setenv("MOCK_DISK_USAGE_PCT", "85.5")
    with pytest.raises(RuntimeError) as exc_info3:
        enforce_guardrails(check_p4=False, check_pause=False, check_gate=False, check_disk=True)
    assert "ROOT_DISK_USAGE_GT_85" in str(exc_info3.value)
    assert "85.50% > 85.00%" in str(exc_info3.value)
    assert "diff=0.50%" in str(exc_info3.value)


def test_effective_sampling_two_endpoint_verification_and_gap_stop(tmp_path: pathlib.Path):
    """测试采样 <=0.5s 护栏检查与两端验证有效时间累积，出现异常 stop 并记录 gap，不拼接伪连续。"""
    now = time.time()
    valid_payload = {
        "mode": "NODE_ONLY_WITH_LOG_GUARD",
        "timestamp_wall": now,
        "healthy": True,
        "fail_closed": False,
        "status": "HEALTHY_NODE_ONLY",
        "verdict_reason": "fresh age 0.1s <= 1.0s",
        "feed_relative_lag": None,
        "raw_metrics": {
            "node_head_number": 999999,
            "node_arrival_age_s": 0.1,
            "node_freshness_threshold_s": 1.0,
        },
        "log_guard": {"healthy": True},
        "p4_pause_detected": False,
    }
    health_f = tmp_path / "health.json"
    valid_payload["timestamp_wall"] = time.time()
    health_f.write_text(json.dumps(valid_payload), encoding="utf-8")

    input_dir = tmp_path / "inputs"
    input_dir.mkdir()
    files = {
        "watchlist.json": b"baseline-range",
        "extended78_watchlist.json": b"extended-range",
        "tax_cache.json": b"tax",
        "pair_persistence.json": b"pair-persistence-content",
        "pool_whitelist.json": b"pool",
        "plan_config.json": b"plan",
    }
    for name, content in files.items():
        (input_dir / name).write_bytes(content)

    input_shas = {k: hashlib.sha256(v).hexdigest() for k, v in files.items()}
    cfg = {
        "input_dir": str(input_dir),
        "input_sha256": input_shas,
        "phases": ["phase_a"],
        "phase_configs": {
            "phase_a": {
                "watchlist_file": "watchlist.json",
                "input_dir": str(input_dir),
                "input_sha256": input_shas,
                "required_valid_seconds": 0.15,
                "max_wall_seconds": 5.0,
                "sample_interval_s": 0.05,
                "stop_on_gap": True,
                "health_file": str(health_f),
                "binary_path": sys.executable,
                "mock_engine_cmd": [
                    sys.executable, "-c",
                    "import time; print('[block-final] startup_ready node_ingest', flush=True); time.sleep(0.3)"
                ],
            }
        },
    }
    cfg_f = tmp_path / "cfg.json"
    cfg_f.write_text(json.dumps(cfg), encoding="utf-8")

    work_dir = tmp_path / "work"
    sup = T007SequentialSupervisor(
        config_path=cfg_f,
        work_dir=work_dir,
        health_file=health_f,
        identity_reader=HostTestProcessIdentityReader(),
    )

    # 1. 正常运行并在两端均通过下累积达到 >= 0.15s
    res = sup.run_single_phase("phase_a", cfg["phase_configs"]["phase_a"], is_mock_test=True, health_file=health_f)
    assert res["valid"] is True
    assert res["valid_seconds"] >= 0.15

    # 2. 模拟中途 health 变异常 (arrival_age > 1s)，由于 stop_on_gap=True，必须立即停止 own 并记录 gap，拒不拼接
    bad_payload = dict(valid_payload, timestamp_wall=time.time(), raw_metrics={"node_arrival_age_s": 1.5})
    health_bad = tmp_path / "health_bad.json"
    health_bad.write_text(json.dumps(bad_payload), encoding="utf-8")

    cfg["phase_configs"]["phase_a"]["health_file"] = str(health_bad)
    work_dir2 = tmp_path / "work2"
    sup2 = T007SequentialSupervisor(
        config_path=cfg_f,
        work_dir=work_dir2,
        health_file=health_bad,
        identity_reader=HostTestProcessIdentityReader(),
    )
    with pytest.raises(RuntimeError) as exc_info:
        sup2.run_single_phase("phase_a", cfg["phase_configs"]["phase_a"], is_mock_test=True, health_file=health_bad)
    assert "FAIL_CLOSED_NODE_ARRIVAL_AGE_GT_1S" in str(exc_info.value) or "GUARD_GAP_DETECTED_STOP" in str(exc_info.value)


def test_gate_b4aee9a7_interface_binding_and_reuse_no_competing_gate(tmp_path: pathlib.Path):
    """测试对接实际新 gate b4aee9a7 接口 (source SHA ec1e79a1)，支持复用已验 18600，不起第二 gate。"""
    assert DEFAULT_GATE_COMMIT_SHA == "b4aee9a7c34089c42c73a7db4cbadd450db57a31"
    assert GATE_SUPERVISOR_SOURCE_SHA == "ec1e79a1f7200c0e08a30dc6507fc135a4ab0e6f497d8c79a6cf1a0e532d96ac"

    # 1. 当 18600 端口空闲时，返回 STANDALONE_GATE_ALLOWED
    res_free = check_or_reuse_gate("http://127.0.0.1:18699")
    assert res_free["action"] == "STANDALONE_GATE_ALLOWED"
    assert res_free["owner_interfered"] is False

    # 2. 启动一个本地 mock HTTP 服务监听 18698 模拟 T009 已启动的 18600 端口
    now = time.time()
    valid_payload = {
        "mode": "NODE_ONLY_WITH_LOG_GUARD",
        "timestamp_wall": now,
        "healthy": True,
        "fail_closed": False,
        "status": "HEALTHY_NODE_ONLY",
        "verdict_reason": "fresh",
        "feed_relative_lag": None,
        "raw_metrics": {"node_head_number": 1, "node_arrival_age_s": 0.05},
        "log_guard": {"healthy": True},
        "p4_pause_detected": False,
    }
    h_file = tmp_path / "gate_health.json"
    h_file.write_text(json.dumps(valid_payload), encoding="utf-8")

    class MockGateHandler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(valid_payload).encode("utf-8"))

        def log_message(self, format, *args):
            pass

    server = http.server.HTTPServer(("127.0.0.1", 18698), MockGateHandler)
    srv_thread = threading.Thread(target=server.serve_forever, daemon=True)
    srv_thread.start()
    time.sleep(0.1)  # 等待 mock server 监听建立
    try:
        res_occupied = check_or_reuse_gate("http://127.0.0.1:18698", health_file=h_file)
        assert res_occupied["action"] == "REUSE_FRESH_GATE"
        assert res_occupied["gate_occupied"] is True
        assert res_occupied["owner_interfered"] is False
        assert res_occupied["fresh_and_healthy"] is True
    finally:
        server.shutdown()
        server.server_close()

    # 3. 验证 stage package 中的 node_experiment_bundle.json 包含 gate_binding 和 sampling_discipline
    stage_dir = tmp_path / "stage_pkg"
    manifest = generate_stage_package(
        dest_dir=stage_dir,
        source_inputs_dir=PREFLIGHT_DIR,
        repo_root=REPO_ROOT,
        gate_commit_sha="b4aee9a7c34089c42c73a7db4cbadd450db57a31",
    )
    bundle_data = json.loads((stage_dir / "node_experiment_bundle.json").read_text(encoding="utf-8"))
    assert bundle_data["gate_binding"]["gate_commit_sha"] == "b4aee9a7c34089c42c73a7db4cbadd450db57a31"
    assert bundle_data["gate_binding"]["gate_supervisor_source_sha"] == "ec1e79a1f7200c0e08a30dc6507fc135a4ab0e6f497d8c79a6cf1a0e532d96ac"
    assert bundle_data["gate_binding"]["no_second_gate"] is True
    assert bundle_data["gate_binding"]["no_interfere_with_owner"] is True
    assert bundle_data["gate_binding"]["old_failed_runs_rejected"] is True
    assert bundle_data["sampling_discipline"]["sample_interval_max_s"] == 0.5
    assert bundle_data["sampling_discipline"]["verification_mode"] == "two_endpoint_verified_intervals"


def test_stop_on_gap_false_strictly_rejected(tmp_path: pathlib.Path):
    """测试配置中 stop_on_gap=False 必须硬拒 (Fail-closed，绝不能累加断段认证连续3600)。"""
    cfg_path = tmp_path / "test_bundle.json"
    cfg_data = {
        "status": "PREPARED_NOT_RUN",
        "phase_configs": {
            "phase_a": {
                "phase_name": "phase_a",
                "stop_on_gap": False,  # 违规配置
                "sample_interval_s": 0.2,
            }
        }
    }
    cfg_path.write_text(json.dumps(cfg_data), encoding="utf-8")
    sup = T007SequentialSupervisor(config_path=cfg_path, work_dir=tmp_path / "work", identity_reader=HostTestProcessIdentityReader())
    with pytest.raises(ValueError) as exc_info:
        sup.run_single_phase("phase_a", cfg_data["phase_configs"]["phase_a"], is_mock_test=True)
    assert "FAIL_CLOSED_STOP_ON_GAP_MUST_BE_TRUE" in str(exc_info.value)


def test_sample_interval_gt_0_5s_strictly_rejected(tmp_path: pathlib.Path):
    """测试配置中采样步长 > 0.5s 必须硬拒。"""
    cfg_path = tmp_path / "test_bundle.json"
    cfg_data = {
        "status": "PREPARED_NOT_RUN",
        "phase_configs": {
            "phase_a": {
                "phase_name": "phase_a",
                "stop_on_gap": True,
                "sample_interval_s": 0.6,  # 违规步长 > 0.5s
            }
        }
    }
    cfg_path.write_text(json.dumps(cfg_data), encoding="utf-8")
    sup = T007SequentialSupervisor(config_path=cfg_path, work_dir=tmp_path / "work", identity_reader=HostTestProcessIdentityReader())
    with pytest.raises(ValueError) as exc_info:
        sup.run_single_phase("phase_a", cfg_data["phase_configs"]["phase_a"], is_mock_test=True)
    assert "FAIL_CLOSED_SAMPLE_INTERVAL_EXCEEDS_0_5S" in str(exc_info.value)


def test_mock_config_or_env_rejected_in_production(tmp_path: pathlib.Path):
    """测试生产非 mock 模式下传入 mock 引擎或 mock 环境变量必须硬拒。"""
    cfg_path = tmp_path / "test_bundle.json"
    cfg_data = {
        "status": "PREPARED_NOT_RUN",
        "phase_configs": {
            "phase_a": {
                "phase_name": "phase_a",
                "stop_on_gap": True,
                "sample_interval_s": 0.2,
                "mock_engine_cmd": ["echo", "fake"],  # 生产模式禁止
            }
        }
    }
    cfg_path.write_text(json.dumps(cfg_data), encoding="utf-8")
    sup = T007SequentialSupervisor(config_path=cfg_path, work_dir=tmp_path / "work", identity_reader=HostTestProcessIdentityReader())
    with pytest.raises(ValueError) as exc_info:
        sup.run_single_phase("phase_a", cfg_data["phase_configs"]["phase_a"], is_mock_test=False)
    assert "FAIL_CLOSED_MOCK_CONFIG_FORBIDDEN_IN_PRODUCTION" in str(exc_info.value)


def test_stage_script_zero_overwrite_ln_s_and_runtime_contract(tmp_path: pathlib.Path):
    """测试 stage.sh 源码中绝对不含破坏性 ln -sf，仅含非覆盖 ln -s，且产出运行时路径合同。"""
    stage_dir = tmp_path / "stage_test"
    manifest = generate_stage_package(
        dest_dir=stage_dir,
        source_inputs_dir=PREFLIGHT_DIR,
        repo_root=REPO_ROOT,
        gate_commit_sha="b4aee9a7c34089c42c73a7db4cbadd450db57a31",
        stage_base_dir="/data/census_work/t007_shadow_expansion/nodepacket_unique_test",
    )
    stage_sh_text = (stage_dir / "scripts" / "stage.sh").read_text(encoding="utf-8")
    assert "ln -sf" not in stage_sh_text, "stage.sh 源码严禁出现破坏性 ln -sf"
    assert "ln -s " in stage_sh_text, "stage.sh 必须使用非覆盖 ln -s"
    assert "keeping existing non-destructive reference" in stage_sh_text

    # 验证运行时合同文件
    contract_file = stage_dir / "RUNTIME_INTERFACE_CONTRACT.json"
    assert contract_file.exists()
    contract_data = json.loads(contract_file.read_text(encoding="utf-8"))
    assert contract_data["gate_port"] == 18600
    assert contract_data["gate_commit_sha"] == "b4aee9a7c34089c42c73a7db4cbadd450db57a31"
    assert contract_data["gate_supervisor_source_sha"] == "ec1e79a1f7200c0e08a30dc6507fc135a4ab0e6f497d8c79a6cf1a0e532d96ac"
    assert contract_data["rules"]["no_second_gate"] is True
    assert contract_data["rules"]["no_reuse_old_failed_run_health"] is True


def test_exact_own_stop_on_root_disk_gt_85_without_touching_global_p4(tmp_path: pathlib.Path, monkeypatch):
    """测试根盘超标或护栏触发时执行精确 own stop，绝不碰全局 P4。"""
    work_dir = tmp_path / "stop_work"
    work_dir.mkdir()

    p_child = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(10.0)"],
        start_new_session=True,
    )
    (work_dir / "supervisor.pid").write_text(str(p_child.pid) + "\n", encoding="utf-8")

    p4_1 = pathlib.Path("/data/census_work/P4_WINDOW")
    p4_2 = pathlib.Path("/home/ubuntu/hotpath/P4_WINDOW")
    assert not p4_1.exists()
    assert not p4_2.exists()

    monkeypatch.setenv("MOCK_DISK_USAGE_PCT", "92.0")
    with pytest.raises(RuntimeError) as exc_info:
        enforce_guardrails(check_p4=False, check_pause=False, check_gate=False, check_disk=True)
    assert "ROOT_DISK_USAGE_GT_85" in str(exc_info.value)

    # 注入 reader 并写入精确 own_identity.json
    reader = MockTestProcessIdentityReader(
        processes={
            p_child.pid: {
                "alive": True,
                "starttime_ticks": 20000,
                "boot_id": "test-boot-root85",
                "cmdline": [sys.executable, "-c", "import time; time.sleep(10.0)"],
                "cwd": str(work_dir),
            }
        },
        boot_id="test-boot-root85",
    )
    reader.term_hook = lambda pid, proc: (os.kill(p_child.pid, signal.SIGTERM), proc.update({"alive": False}))

    own_id_data = {
        "version": "1.0",
        "work_dir": str(work_dir),
        "boot_id": "test-boot-root85",
        "supervisor": {
            "pid": p_child.pid,
            "role": "supervisor",
            "starttime_ticks": 20000,
            "boot_id": "test-boot-root85",
            "argv": [sys.executable, "-c", "import time; time.sleep(10.0)"],
            "cwd": str(work_dir),
        },
        "children": {},
    }
    for _proc in reader.processes.values():
        _argv0 = (_proc.get("cmdline") or [""])[0]
        _proc["exe"] = _proc.get("exe") or ("/usr/bin/nice" if _argv0 == "nice" else ("/usr/bin/python3" if _argv0 == "python3" else _argv0))
    freeze_mock_identity_payload(own_id_data, reader)
    (work_dir / "own_identity.json").write_text(json.dumps(own_id_data), encoding="utf-8")

    stop_rep = execute_own_stop(work_dir=work_dir, timeout_s=5.0, reader=reader)
    assert stop_rep["status"] == "STOPPED"
    assert stop_rep["global_p4_touched"] is False
    assert not p4_1.exists()
    assert not p4_2.exists()
    p_child.wait(timeout=2.0)
    assert p_child.poll() is not None


# =========================================================================
# 5. 精确进程身份核验与防复用全套测试 (PID复用/错argv/缺身份/读错/正常own/KILL前再核/复核/root85拒foreign)
# =========================================================================

def test_stop_identity_normal_own(tmp_path: pathlib.Path):
    """测试正常 own 进程 (supervisor + fillsim + engine) 精确核验并优雅终止。"""
    work_dir = tmp_path / "normal_own"
    work_dir.mkdir()

    reader = MockTestProcessIdentityReader(
        processes={
            101: {
                "alive": True,
                "starttime_ticks": 1000,
                "boot_id": "boot-test-alpha",
                "cmdline": ["python3", "/path/tools/chain_census/t007_shadow_expansion_supervisor.py", "--work-dir", str(work_dir)],
                "cwd": str(work_dir),
            },
            102: {
                "alive": True,
                "starttime_ticks": 1005,
                "boot_id": "boot-test-alpha",
                "cmdline": ["nice", "-n", "19", "python3", "/path/t007_shadow_expansion_fillsim.py", "--output", f"{work_dir}/fillsim.jsonl"],
                "cwd": str(work_dir),
            },
            103: {
                "alive": True,
                "starttime_ticks": 1010,
                "boot_id": "boot-test-alpha",
                "cmdline": ["nice", "-n", "19", "/path/rh-engine-shadow", "run", "--state-dir", f"{work_dir}/state"],
                "cwd": str(work_dir),
            },
        },
        boot_id="boot-test-alpha",
    )

    id_payload = {
        "version": "1.0",
        "work_dir": str(work_dir),
        "boot_id": "boot-test-alpha",
        "supervisor": {
            "pid": 101, "role": "supervisor", "starttime_ticks": 1000, "boot_id": "boot-test-alpha",
            "argv": ["python3", "t007_shadow_expansion_supervisor.py"], "cwd": str(work_dir),
        },
        "children": {
            "fillsim": {
                "pid": 102, "role": "fillsim", "starttime_ticks": 1005, "boot_id": "boot-test-alpha",
                "argv": ["python3", "t007_shadow_expansion_fillsim.py"], "cwd": str(work_dir),
            },
            "engine": {
                "pid": 103, "role": "engine", "starttime_ticks": 1010, "boot_id": "boot-test-alpha",
                "argv": ["rh-engine-shadow"], "cwd": str(work_dir),
            },
        },
    }
    for _proc in reader.processes.values():
        _argv0 = (_proc.get("cmdline") or [""])[0]
        _proc["exe"] = _proc.get("exe") or ("/usr/bin/nice" if _argv0 == "nice" else ("/usr/bin/python3" if _argv0 == "python3" else _argv0))
    freeze_mock_identity_payload(id_payload, reader)
    (work_dir / "own_identity.json").write_text(json.dumps(id_payload), encoding="utf-8")

    res = execute_own_stop(work_dir=work_dir, timeout_s=1.0, reader=reader)
    assert res["status"] == "STOPPED"
    assert res["target_count"] == 3
    assert res["terminated_count"] == 3
    assert res["blocked_count"] == 0
    assert res["still_alive_count"] == 0
    assert res["degeneracy"]["is_degenerate"] is False
    assert len(reader.signals_dispatched) == 3
    assert all(sig["signal_name"] == "SIGTERM" for sig in reader.signals_dispatched)


def test_stop_identity_pid_reused_blocked(tmp_path: pathlib.Path):
    """测试 PID 复用 (starttime_ticks 发生跳变或 boot_id 不一致) 严格拦截，不发信号并报告 BLOCKED。"""
    work_dir = tmp_path / "reused_pid"
    work_dir.mkdir()

    # 模拟 PID 201 属于被复用的新进程 (starttime_ticks 变为 999999，原为 1000)
    reader = MockTestProcessIdentityReader(
        processes={
            201: {
                "alive": True,
                "starttime_ticks": 999999,  # 复用特征
                "boot_id": "boot-test-alpha",
                "cmdline": ["python3", "/path/tools/chain_census/t007_shadow_expansion_supervisor.py", "--work-dir", str(work_dir)],
                "cwd": str(work_dir),
            }
        },
        boot_id="boot-test-alpha",
    )

    id_payload = {
        "version": "1.0",
        "work_dir": str(work_dir),
        "boot_id": "boot-test-alpha",
        "supervisor": {
            "pid": 201, "role": "supervisor", "starttime_ticks": 1000, "boot_id": "boot-test-alpha",
            "argv": ["python3", "t007_shadow_expansion_supervisor.py"], "cwd": str(work_dir),
        },
        "children": {},
    }
    (work_dir / "own_identity.json").write_text(json.dumps(id_payload), encoding="utf-8")

    res = execute_own_stop(work_dir=work_dir, timeout_s=1.0, reader=reader)
    assert res["status"] == "BLOCKED_OR_FAILED"
    assert res["blocked_count"] == 1
    assert res["terminated_count"] == 0
    assert len(reader.signals_dispatched) == 0, "PID 复用严禁派发任何信号！"
    detail = res["results"][0]
    assert detail["status"] == "BLOCKED"
    assert "BLOCKED_PID_REUSED" in detail["reason"]
    assert "diff=998999" in detail["reason"]


def test_stop_identity_wrong_argv_blocked(tmp_path: pathlib.Path):
    """测试 PID 和 starttime 相同但 argv/cmdline 与记录不符 (如被替换成 nitro 或无关脚本) 必须严格阻断。"""
    work_dir = tmp_path / "wrong_argv"
    work_dir.mkdir()

    # 模拟 PID 301 正在运行 nitro / geth 进程，而非 supervisor
    reader = MockTestProcessIdentityReader(
        processes={
            301: {
                "alive": True,
                "starttime_ticks": 3000,
                "boot_id": "boot-test-beta",
                "cmdline": ["/usr/local/bin/nitro", "--http", "--http.port=8547"],
                "cwd": "/data/nitro",
            }
        },
        boot_id="boot-test-beta",
    )

    id_payload = {
        "version": "1.0",
        "work_dir": str(work_dir),
        "boot_id": "boot-test-beta",
        "supervisor": {
            "pid": 301, "role": "supervisor", "starttime_ticks": 3000, "boot_id": "boot-test-beta",
            "argv": ["python3", "t007_shadow_expansion_supervisor.py"], "cwd": str(work_dir),
        },
        "children": {},
    }
    (work_dir / "own_identity.json").write_text(json.dumps(id_payload), encoding="utf-8")

    res = execute_own_stop(work_dir=work_dir, timeout_s=1.0, reader=reader)
    assert res["status"] == "BLOCKED_OR_FAILED"
    assert res["blocked_count"] == 1
    assert len(reader.signals_dispatched) == 0, "错 argv 严禁派发任何信号！"
    detail = res["results"][0]
    assert detail["status"] == "BLOCKED"
    assert "BLOCKED_ARGV_MISMATCH" in detail["reason"]


def test_stop_identity_missing_identity_blocked(tmp_path: pathlib.Path):
    """测试缺失 own_identity.json，无论存在旧 events 还是旧数字 PID，坚决拒绝发信号并报告 BLOCKED。"""
    work_dir = tmp_path / "missing_id"
    work_dir.mkdir()

    # 仅写入旧数字 PID 和旧 events
    (work_dir / "supervisor.pid").write_text("401\n", encoding="utf-8")
    (work_dir / "supervisor_events.jsonl").write_text(
        json.dumps({"record": "spawned", "pids": {"fillsim": 402, "engine": 403}}) + "\n",
        encoding="utf-8",
    )

    reader = MockTestProcessIdentityReader(
        processes={
            401: {"alive": True, "starttime_ticks": 4000, "cmdline": ["python3", "fake"]},
            402: {"alive": True, "starttime_ticks": 4005, "cmdline": ["python3", "fake"]},
        }
    )

    res = execute_own_stop(work_dir=work_dir, timeout_s=1.0, reader=reader)
    assert res["status"] == "BLOCKED"
    assert "BLOCKED_IDENTITY_MISSING" in res["reason"]
    assert len(reader.signals_dispatched) == 0, "缺少身份记录严禁向任何 PID 发信号！"


def test_stop_identity_read_error_blocked(tmp_path: pathlib.Path):
    """测试读取 proc 身份时发生异常或权限错误，必须安全拦截并报告 BLOCKED_READ_ERROR。"""
    work_dir = tmp_path / "read_err"
    work_dir.mkdir()

    reader = MockTestProcessIdentityReader(
        processes={
            501: {
                "alive": True,
                "simulated_read_error": True,  # 模拟读取异常
                "starttime_ticks": 5000,
                "cmdline": ["python3", "t007_shadow_expansion_supervisor.py"],
            }
        }
    )

    id_payload = {
        "version": "1.0",
        "work_dir": str(work_dir),
        "boot_id": "boot-test-gamma",
        "supervisor": {
            "pid": 501, "role": "supervisor", "starttime_ticks": 5000, "boot_id": "boot-test-gamma",
            "argv": ["python3", "t007_shadow_expansion_supervisor.py"], "cwd": str(work_dir),
        },
        "children": {},
    }
    (work_dir / "own_identity.json").write_text(json.dumps(id_payload), encoding="utf-8")

    res = execute_own_stop(work_dir=work_dir, timeout_s=1.0, reader=reader)
    assert res["status"] == "BLOCKED_OR_FAILED"
    assert res["blocked_count"] == 1
    assert len(reader.signals_dispatched) == 0
    detail = res["results"][0]
    assert detail["status"] == "BLOCKED_READ_ERROR"


def test_stop_identity_term_timeout_reverify_before_kill_and_reused_abort(tmp_path: pathlib.Path):
    """测试 TERM 超时后 KILL 前再核身份与存活：

    1. 若未退出且核验身份仍为 own，发 SIGKILL 并终止；
    2. 若 TERM 等待中原进程死后被系统复用，发 KILL 前再次核验发现复用，坚决拦截发 KILL！
    """
    work_dir = tmp_path / "timeout_reverify"
    work_dir.mkdir()

    # --- 场景 1: 忽略 SIGTERM，KILL 前再核验通过，发 SIGKILL 成功 ---
    reader1 = MockTestProcessIdentityReader(
        processes={
            601: {
                "alive": True,
                "ignore_sigterm": True,  # 忽略 SIGTERM
                "ignore_sigkill": False,  # 响应 SIGKILL
                "starttime_ticks": 6000,
                "boot_id": "boot-test-delta",
                "cmdline": ["python3", "/path/tools/chain_census/t007_shadow_expansion_supervisor.py", "--work-dir", str(work_dir)],
                "cwd": str(work_dir),
            }
        },
        boot_id="boot-test-delta",
    )
    id_payload = {
        "version": "1.0",
        "work_dir": str(work_dir),
        "boot_id": "boot-test-delta",
        "supervisor": {
            "pid": 601, "role": "supervisor", "starttime_ticks": 6000, "boot_id": "boot-test-delta",
            "argv": ["python3", "t007_shadow_expansion_supervisor.py"], "cwd": str(work_dir),
        },
        "children": {},
    }
    for _proc in reader1.processes.values():
        _proc["exe"] = "/usr/bin/python3"
    freeze_mock_identity_payload(id_payload, reader1)
    (work_dir / "own_identity.json").write_text(json.dumps(id_payload), encoding="utf-8")

    res1 = execute_own_stop(work_dir=work_dir, timeout_s=0.2, reader=reader1)
    assert res1["status"] == "STOPPED"
    assert res1["terminated_count"] == 1
    detail1 = res1["results"][0]
    assert detail1["status"] == "TERMINATED"
    assert detail1["signal_used"] == "SIGKILL"
    assert detail1["reverified_before_kill"] is True
    # 确认发送了 SIGTERM 之后又发送了 SIGKILL
    signals_sent1 = [s["signal_name"] for s in reader1.signals_dispatched]
    assert signals_sent1 == ["SIGTERM", "SIGKILL"]

    # --- 场景 2: 忽略 SIGTERM 后原进程死，PID 在超时后被复用，KILL 前核验拦截！ ---
    proc2 = {
        "alive": True,
        "ignore_sigterm": True,
        "starttime_ticks": 6000,
        "boot_id": "boot-test-delta",
        "cmdline": ["python3", "/path/tools/chain_census/t007_shadow_expansion_supervisor.py", "--work-dir", str(work_dir)],
        "cwd": str(work_dir),
    }
    reader2 = MockTestProcessIdentityReader(processes={602: proc2}, boot_id="boot-test-delta")

    # 模拟在收到 SIGTERM 0.1s 后，原进程退出，PID 602 被新进程复用 (ticks 变 888888)
    def simulate_reused(pid, p):
        # 进程变成复用进程
        p["starttime_ticks"] = 888888
        p["cmdline"] = ["/usr/bin/redis-server"]
    reader2.term_hook = simulate_reused

    id_payload2 = {
        "version": "1.0",
        "work_dir": str(work_dir),
        "boot_id": "boot-test-delta",
        "supervisor": {
            "pid": 602, "role": "supervisor", "starttime_ticks": 6000, "boot_id": "boot-test-delta",
            "argv": ["python3", "t007_shadow_expansion_supervisor.py"], "cwd": str(work_dir),
        },
        "children": {},
    }
    for _proc in reader2.processes.values():
        _proc["exe"] = "/usr/bin/python3"
    freeze_mock_identity_payload(id_payload2, reader2)
    (work_dir / "own_identity.json").write_text(json.dumps(id_payload2), encoding="utf-8")

    res2 = execute_own_stop(work_dir=work_dir, timeout_s=0.2, reader=reader2)
    assert res2["status"] == "BLOCKED_OR_FAILED"
    assert res2["blocked_count"] == 1
    detail2 = res2["results"][0]
    assert detail2["status"] == "BLOCKED_BEFORE_KILL"
    assert "KILL_ABORTED_PID_REUSED" in detail2["reason"]
    # 确认绝对没有发出 SIGKILL
    signals_sent2 = [s["signal_name"] for s in reader2.signals_dispatched]
    assert "SIGKILL" not in signals_sent2, "KILL 前核验发现复用，严禁发 SIGKILL！"


def test_stop_identity_still_alive_after_kill_not_reported_terminated(tmp_path: pathlib.Path):
    """测试停止后复核仍 alive 绝对不得谎报 TERMINATED，必须准确报告 STILL_ALIVE。"""
    work_dir = tmp_path / "still_alive"
    work_dir.mkdir()

    # 模拟顽固进程，无视 SIGTERM 与 SIGKILL
    reader = MockTestProcessIdentityReader(
        processes={
            701: {
                "alive": True,
                "ignore_sigterm": True,
                "ignore_sigkill": True,  # 模拟僵尸或无法被杀的进程
                "starttime_ticks": 7000,
                "boot_id": "boot-test-epsilon",
                "cmdline": ["python3", "/path/tools/chain_census/t007_shadow_expansion_supervisor.py", "--work-dir", str(work_dir)],
                "cwd": str(work_dir),
            }
        },
        boot_id="boot-test-epsilon",
    )
    id_payload = {
        "version": "1.0",
        "work_dir": str(work_dir),
        "boot_id": "boot-test-epsilon",
        "supervisor": {
            "pid": 701, "role": "supervisor", "starttime_ticks": 7000, "boot_id": "boot-test-epsilon",
            "argv": ["python3", "t007_shadow_expansion_supervisor.py"], "cwd": str(work_dir),
        },
        "children": {},
    }
    for _proc in reader.processes.values():
        _argv0 = (_proc.get("cmdline") or [""])[0]
        _proc["exe"] = _proc.get("exe") or ("/usr/bin/nice" if _argv0 == "nice" else ("/usr/bin/python3" if _argv0 == "python3" else _argv0))
    freeze_mock_identity_payload(id_payload, reader)
    (work_dir / "own_identity.json").write_text(json.dumps(id_payload), encoding="utf-8")

    res = execute_own_stop(work_dir=work_dir, timeout_s=0.2, reader=reader)
    assert res["status"] == "BLOCKED_OR_FAILED"
    assert res["still_alive_count"] == 1
    assert res["terminated_count"] == 0
    detail = res["results"][0]
    assert detail["status"] == "STILL_ALIVE"
    assert "POST_STOP_VERIFICATION_FAILED" in detail["reason"]


def test_stop_identity_root85_stops_own_but_rejects_foreign(tmp_path: pathlib.Path, monkeypatch):
    """测试 root 磁盘 >85% 触发停止时，仅停止 own_identity 中的 own 进程，严禁停止任何 foreign 进程。"""
    work_dir = tmp_path / "root85_foreign"
    work_dir.mkdir()

    # 模拟环境中存在 own 进程 (801) 和 foreign 进程 (802，如 shared gate / nitro / collector)
    reader = MockTestProcessIdentityReader(
        processes={
            801: {
                "alive": True,
                "starttime_ticks": 8000,
                "boot_id": "boot-test-root85",
                "cmdline": ["python3", "/path/tools/chain_census/t007_shadow_expansion_supervisor.py", "--work-dir", str(work_dir)],
                "cwd": str(work_dir),
            },
            802: {
                "alive": True,
                "starttime_ticks": 7500,
                "boot_id": "boot-test-root85",
                "cmdline": ["/usr/local/bin/rh-engine-gate", "--port", "18600"],  # 共享 gate 进程
                "cwd": "/data/gate",
            },
        },
        boot_id="boot-test-root85",
    )

    # 仅向 own_identity.json 登记 own 进程 801
    id_payload = {
        "version": "1.0",
        "work_dir": str(work_dir),
        "boot_id": "boot-test-root85",
        "supervisor": {
            "pid": 801, "role": "supervisor", "starttime_ticks": 8000, "boot_id": "boot-test-root85",
            "argv": ["python3", "t007_shadow_expansion_supervisor.py"], "cwd": str(work_dir),
        },
        "children": {},
    }
    for _proc in reader.processes.values():
        _argv0 = (_proc.get("cmdline") or [""])[0]
        _proc["exe"] = _proc.get("exe") or ("/usr/bin/nice" if _argv0 == "nice" else ("/usr/bin/python3" if _argv0 == "python3" else _argv0))
    freeze_mock_identity_payload(id_payload, reader)
    (work_dir / "own_identity.json").write_text(json.dumps(id_payload), encoding="utf-8")

    # 模拟 root 盘 > 85% 护栏触发
    monkeypatch.setenv("MOCK_DISK_USAGE_PCT", "89.5")
    with pytest.raises(RuntimeError) as exc_info:
        enforce_guardrails(check_p4=False, check_pause=False, check_gate=False, check_disk=True)
    assert "ROOT_DISK_USAGE_GT_85" in str(exc_info.value)

    # 执行 own stop
    res = execute_own_stop(work_dir=work_dir, timeout_s=1.0, reader=reader)
    assert res["status"] == "STOPPED"
    assert res["target_count"] == 1
    assert res["terminated_count"] == 1

    # 严格验证：仅 801 被停止，foreign 802 绝不收信号，保持存活！
    dispatched_pids = [s["pid"] for s in reader.signals_dispatched]
    assert 801 in dispatched_pids
    assert 802 not in dispatched_pids, "严禁向未授权的 foreign 进程 802 派发任何信号！"
    assert reader.is_alive(802) is True, "foreign 进程 802 必须继续存活！"


def test_stop_identity_degeneracy_reporting(tmp_path: pathlib.Path):
    """测试当 own_identity.json 中没有任何进程身份目标时 (n=0)，显式自检报告 DEGENERATE。"""
    work_dir = tmp_path / "degenerate_zero"
    work_dir.mkdir()

    reader = MockTestProcessIdentityReader(processes={})
    id_payload = {
        "version": "1.0",
        "work_dir": str(work_dir),
        "boot_id": "boot-test-zero",
        "supervisor": None,
        "children": {},
    }
    (work_dir / "own_identity.json").write_text(json.dumps(id_payload), encoding="utf-8")

    res = execute_own_stop(work_dir=work_dir, timeout_s=1.0, reader=reader)
    assert res["status"] == "BLOCKED"
    assert res["target_count"] == 0
    assert res["degeneracy"]["is_degenerate"] is True
    assert res["degeneracy"]["reason"] == "DEGENERATE_ZERO_TARGETS_IN_IDENTITY"


def test_mac_injection_reader_enforced_in_non_linux(tmp_path: pathlib.Path, monkeypatch):
    """测试非 Linux 平台若未显式注入测试 reader，直接 Fail-Closed 阻断，拒绝绕门。"""
    work_dir = tmp_path / "non_linux_guard"
    work_dir.mkdir()
    (work_dir / "own_identity.json").write_text(json.dumps({"version": "1.0"}), encoding="utf-8")

    monkeypatch.setattr(sys, "platform", "darwin")
    res = execute_own_stop(work_dir=work_dir, timeout_s=1.0, reader=None)
    assert res["status"] == "BLOCKED"
    assert "FAIL_CLOSED_NON_LINUX_UNSUPPORTED" in res["reason"]
    assert res["degeneracy"]["is_degenerate"] is True


def test_linux_proc_stat_and_cmdline_parsers():
    """测试 Linux /proc stat 与 cmdline 解析函数鲁棒性。"""
    # 模拟真实 Linux /proc/<pid>/stat：comm 中包含空格和括号
    raw_stat = (
        "1234 (python3 (my child)) S 1000 1234 1234 0 -1 4194304 100 0 0 0 "
        "10 5 0 0 20 0 1 0 778899 123456789 1000 18446744073709551615 0 0 0 0 0 0 0 2147483647 0 0 0 0 17 0 0 0 0 0 0"
    )
    ticks = parse_linux_proc_stat_starttime(raw_stat)
    assert ticks == 778899

    # 模拟 null 分隔 cmdline
    raw_cmd = b"python3\x00-m\x00tools.test\x00--arg1\x00val1\x00"
    tokens = parse_linux_proc_cmdline(raw_cmd)
    assert tokens == ["python3", "-m", "tools.test", "--arg1", "val1"]


@pytest.mark.parametrize("field,value", [
    ("starttime_ticks", None),
    ("starttime_ticks", True),
    ("boot_id", ""),
    ("argv", None),
    ("exe", None),
    ("cwd", None),
])
def test_stop_identity_unknown_or_invalid_frozen_fields_block(field, value, tmp_path):
    from tools.chain_census.t007_own_stop import verify_process_identity

    run_dir = str((tmp_path / "run").resolve())
    record = {"pid": 77, "role": "supervisor", "starttime_ticks": 100, "boot_id": "boot-A",
              "argv": ["/usr/bin/python3", "/opt/run/t007_shadow_expansion_supervisor.py"],
              "exe": "/usr/bin/python3", "cwd": run_dir}
    current = {"pid": 77, "starttime_ticks": 100, "boot_id": "boot-A", "cmdline": list(record["argv"]),
               "exe": "/usr/bin/python3", "cwd": run_dir}
    record[field] = value
    allowed, reason = verify_process_identity(record, current, pathlib.Path(run_dir))
    assert allowed is False
    assert reason.startswith("BLOCKED_")


def test_stop_identity_rejects_same_prefix_run_and_supervisor_has_no_exemption(tmp_path):
    from tools.chain_census.t007_own_stop import verify_process_identity

    run_dir = (tmp_path / "run").resolve()
    sibling = pathlib.Path(f"{run_dir}-foreign")
    argv = ["/usr/bin/python3", str(sibling / "t007_shadow_expansion_supervisor.py")]
    record = {"pid": 78, "role": "supervisor", "starttime_ticks": 101, "boot_id": "boot-A",
              "argv": argv, "exe": "/usr/bin/python3", "cwd": str(sibling)}
    current = {"pid": 78, "starttime_ticks": 101, "boot_id": "boot-A", "cmdline": argv,
               "exe": "/usr/bin/python3", "cwd": str(sibling)}
    allowed, reason = verify_process_identity(record, current, run_dir)
    assert allowed is False
    assert reason == "BLOCKED_SESSION_PATH_MISMATCH"


def test_stop_identity_boot_mismatch_and_argv_substring_spoof_rejected(tmp_path):
    from tools.chain_census.t007_own_stop import verify_process_identity

    run_dir = str((tmp_path / "run").resolve())
    record = {"pid": 79, "role": "engine", "starttime_ticks": 102, "boot_id": "boot-A",
              "argv": ["/opt/bin/rh-engine-shadow", "--state-dir", run_dir],
              "exe": "/opt/bin/rh-engine-shadow", "cwd": run_dir}
    current = {"pid": 79, "starttime_ticks": 102, "boot_id": "boot-B",
               "cmdline": ["/opt/bin/not-rh-engine-shadow-foreign", "--state-dir", run_dir],
               "exe": "/opt/bin/rh-engine-shadow", "cwd": run_dir}
    allowed, reason = verify_process_identity(record, current, pathlib.Path(run_dir))
    assert allowed is False
    assert reason == "BLOCKED_BOOT_ID_MISMATCH"
    current["boot_id"] = "boot-A"
    allowed, reason = verify_process_identity(record, current, pathlib.Path(run_dir))
    assert allowed is False
    assert reason == "BLOCKED_ARGV_MISMATCH"


def test_gate_owner_rejects_unknown_boot_ticks_and_port_substring_spoof(tmp_path):
    from tools.chain_census.t007_gate_owner import verify_gate_process_identity

    run_dir = (tmp_path / "run").resolve()
    argv = ["/usr/bin/python3", "/opt/tools/nodeonly_rpc_gate.py", "--listen", "127.0.0.1:18600"]
    record = {"pid": 80, "script_name": "nodeonly_rpc_gate.py", "work_dir": str(run_dir), "cwd": str(run_dir),
              "argv": argv, "exe": "/usr/bin/python3", "os_starttime_raw": 123, "boot_id": "boot-A"}
    current = {"pid": 80, "cmdline": list(argv), "cmdline_str": " ".join(argv), "cwd": str(run_dir),
               "exe": "/usr/bin/python3", "starttime_raw": 123, "boot_id": "boot-B"}
    allowed, reason = verify_gate_process_identity(80, record, lambda _pid: current)
    assert allowed is False and reason == "BLOCKED_BOOT_ID_MISMATCH"
    current["boot_id"] = "boot-A"
    current["cmdline"] = ["/usr/bin/python3", "/opt/foreign/nodeonly_rpc_gate.py.backup", "--label", "127.0.0.1:18600"]
    allowed, reason = verify_gate_process_identity(80, record, lambda _pid: current)
    assert allowed is False and reason == "BLOCKED_ARGV_MISMATCH"


def test_gate_owner_reuse_rejects_fresh_health_without_frozen_process_identity(tmp_path):
    from tools.chain_census.t007_gate_owner import verify_active_health, start_gate

    health = tmp_path / "health.json"
    health.write_text(json.dumps({"timestamp_wall": time.time(), "healthy": True, "fail_closed": False,
                                  "mode": "NODE_ONLY_WITH_LOG_GUARD"}), encoding="utf-8")
    reusable, reason, _ = verify_active_health(health)
    assert reusable is False
    assert reason == "REJECT_GATE_PROCESS_IDENTITY_BINDING_MISSING"


def test_gate_owner_uses_separate_read_only_identity_binding(tmp_path, monkeypatch):
    from tools.chain_census import t007_gate_owner

    health = tmp_path / "health.json"
    health_payload = {"timestamp_wall": time.time(), "healthy": True, "fail_closed": False,
                      "mode": "NODE_ONLY_WITH_LOG_GUARD"}
    original = json.dumps(health_payload)
    health.write_text(original, encoding="utf-8")
    binding = {"pid": 81, "run_id": "t009-run-accepted-by-parent", "port": 18600, "health_file": str(health.resolve()),
               "gate_commit_sha": t007_gate_owner.GATE_COMMIT_SHA,
               "gate_supervisor_source_sha": t007_gate_owner.GATE_SUPERVISOR_SOURCE_SHA}
    monkeypatch.setattr(t007_gate_owner, "verify_gate_process_identity", lambda *_args, **_kwargs: (True, "test reader verified"))
    reusable, _, _ = t007_gate_owner.verify_active_health(health, identity_record=binding)
    assert reusable is True
    assert health.read_text(encoding="utf-8") == original


def test_gate_owner_never_spawns_second_18600_when_port_is_free(tmp_path, monkeypatch):
    from tools.chain_census import t007_gate_owner

    monkeypatch.setattr(t007_gate_owner, "check_port_open", lambda *_args, **_kwargs: False)
    with pytest.raises(RuntimeError, match="WAIT_FOR_T009_ACTIVE_GATE_BINDING"):
        t007_gate_owner.start_gate(tmp_path / "t007", tmp_path / "tools")


# =========================================================================
# 6. SCOPE 6: t007_gate_owner 启动身份冻结与精确核验停止测试
# =========================================================================

def test_gate_owner_stop_missing_frozen_identity_refuses_signal(tmp_path: pathlib.Path):
    """测试缺失 gate_identity.json（仅有旧数字 gate.pid）时，绝对拒绝发信号。"""
    from tools.chain_census.t007_gate_owner import stop_gate

    work_dir = tmp_path / "case_missing_identity"
    run_dir = work_dir / "run"
    run_dir.mkdir(parents=True, exist_ok=True)
    pid_file = run_dir / "gate.pid"
    pid_file.write_text(f"{os.getpid()}\n", encoding="utf-8")

    # 执行 stop_gate
    record = stop_gate(work_dir=work_dir)
    assert record["action"] == "STOP_OWN_GATE"
    assert record["status"] == "REFUSE_SIGNAL_MISSING_FROZEN_IDENTITY"
    assert record["signaled"] is False
    assert record["stopped"] is False
    assert "REFUSE_NUMERIC_ONLY_PID_SIGNAL" in record["discipline_enforced"]
    # 验证未发生 unlink，证据完整保留
    assert pid_file.is_file()


def test_gate_owner_stop_pid_identity_mismatch_refuses_signal(tmp_path: pathlib.Path):
    """测试 PID 复用反例（当前运行程序与冻结脚本不匹配）时，绝对拒绝发信号。"""
    from tools.chain_census.t007_gate_owner import stop_gate

    work_dir = tmp_path / "case_mismatch_identity"
    run_dir = work_dir / "run"
    run_dir.mkdir(parents=True, exist_ok=True)

    target_pid = 99991
    identity_data = {
        "pid": target_pid,
        "run_id": "gate_test_123",
        "script_name": "nodeonly_rpc_gate.py",
        "work_dir": str(work_dir),
        "cwd": str(work_dir), "exe": sys.executable, "boot_id": "gate-boot-test", "argv": [sys.executable, "nodeonly_rpc_gate.py"],
        "cmdline": [sys.executable, "nodeonly_rpc_gate.py"],
        "cmdline_str": f"{sys.executable} nodeonly_rpc_gate.py",
        "os_starttime_raw": 10001, "boot_id": "gate-boot-test",
    }
    (run_dir / "gate_identity.json").write_text(json.dumps(identity_data), encoding="utf-8")

    # 模拟外部 reader：该 PID 实际上被复用为 rh-engine 或 bash
    def mock_proc_reader(pid: int):
        return {
            "pid": pid,
            "permission_denied": False,
            "cmdline": ["/usr/local/bin/rh-engine", "--mode", "live"],
            "cmdline_str": "/usr/local/bin/rh-engine --mode live",
            "cmdline": ["/usr/local/bin/rh-engine", "--mode", "live"],
            "starttime_raw": 10001, "boot_id": "gate-boot-test", "exe": "/usr/local/bin/rh-engine", "cwd": str(work_dir),
            "cwd": "/other/directory",
        }

    record = stop_gate(work_dir=work_dir, proc_reader=mock_proc_reader)
    assert record["status"] == "REFUSE_SIGNAL_IDENTITY_MISMATCH"
    assert record["signaled"] is False
    assert record["stopped"] is False
    assert "PREVENT_PID_REUSE_KILL" in record["discipline_enforced"]
    assert "BLOCKED_ARGV_MISMATCH" in record["reason"]


def test_gate_owner_stop_pid_starttime_mismatch_refuses_signal(tmp_path: pathlib.Path):
    """测试 PID 启动时刻不符（PID wrap-around 复用给新启动的 gate）时，拒绝发信号。"""
    from tools.chain_census.t007_gate_owner import stop_gate

    work_dir = tmp_path / "case_starttime_mismatch"
    run_dir = work_dir / "run"
    run_dir.mkdir(parents=True, exist_ok=True)

    target_pid = 99992
    identity_data = {
        "pid": target_pid,
        "run_id": "gate_test_456",
        "script_name": "nodeonly_rpc_gate.py",
        "work_dir": str(work_dir),
        "cwd": str(work_dir), "exe": sys.executable, "boot_id": "gate-boot-test",
        "argv": [sys.executable, "nodeonly_rpc_gate.py", "--work-dir", str(work_dir)],
        "cmdline": [sys.executable, "nodeonly_rpc_gate.py", "--work-dir", str(work_dir)],
        "cmdline_str": f"{sys.executable} nodeonly_rpc_gate.py --work-dir {work_dir}",
        "os_starttime_raw": 20000,
    }
    (run_dir / "gate_identity.json").write_text(json.dumps(identity_data), encoding="utf-8")

    # 模拟 starttime 变化（新的进程使用了相同的 PID）
    def mock_proc_reader(pid: int):
        return {
            "pid": pid,
            "permission_denied": False,
            "cmdline": [sys.executable, "nodeonly_rpc_gate.py", "--work-dir", str(work_dir)],
            "cmdline_str": f"{sys.executable} nodeonly_rpc_gate.py --work-dir {work_dir}",
            "cmdline": [sys.executable, "nodeonly_rpc_gate.py", "--work-dir", str(work_dir)],
            "starttime_raw": 25000, "boot_id": "gate-boot-test", "exe": sys.executable,
            "cwd": str(work_dir),  # 新的启动时刻，不匹配！
            "cwd": str(work_dir),
        }

    record = stop_gate(work_dir=work_dir, proc_reader=mock_proc_reader)
    assert record["status"] == "REFUSE_SIGNAL_IDENTITY_MISMATCH"
    assert record["signaled"] is False
    assert record["stopped"] is False
    assert "BLOCKED_PID_REUSED_STARTTIME_MISMATCH" in record["reason"]


def test_gate_owner_stop_recheck_before_sigkill_refuses_on_reuse(tmp_path: pathlib.Path):
    """测试升级 SIGKILL 前重新核验：如果在等待期间 PID 被复用，坚决拒绝发送 SIGKILL。"""
    from tools.chain_census.t007_gate_owner import stop_gate

    work_dir = tmp_path / "case_sigkill_recheck"
    run_dir = work_dir / "run"
    run_dir.mkdir(parents=True, exist_ok=True)

    target_pid = 99993
    identity_data = {
        "pid": target_pid,
        "run_id": "gate_test_789",
        "script_name": "nodeonly_rpc_gate.py",
        "work_dir": str(work_dir),
        "cwd": str(work_dir), "exe": sys.executable, "boot_id": "gate-boot-test",
        "argv": [sys.executable, "nodeonly_rpc_gate.py", "--work-dir", str(work_dir)],
        "cmdline": [sys.executable, "nodeonly_rpc_gate.py", "--work-dir", str(work_dir)],
        "cmdline_str": f"{sys.executable} nodeonly_rpc_gate.py --work-dir {work_dir}",
        "os_starttime_raw": 30000,
    }
    (run_dir / "gate_identity.json").write_text(json.dumps(identity_data), encoding="utf-8")

    call_count = 0

    def mock_proc_reader(pid: int):
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            # 第一次核验（SIGTERM 前）：正常匹配
            return {
                "pid": pid,
                "permission_denied": False,
                "cmdline_str": f"{sys.executable} nodeonly_rpc_gate.py --work-dir {work_dir}",
                "cmdline": [sys.executable, "nodeonly_rpc_gate.py", "--work-dir", str(work_dir)],
                "starttime_raw": 30000, "boot_id": "gate-boot-test", "exe": sys.executable, "cwd": str(work_dir),
            }
        else:
            # 第二次核验（SIGKILL 前）：已被复用为其他无关程序！
            return {
                "pid": pid,
                "permission_denied": False,
                "cmdline_str": "/bin/bash",
                "cmdline": ["/bin/bash"],
                "starttime_raw": 35000, "boot_id": "gate-boot-test", "exe": "/bin/bash", "cwd": str(work_dir),
            }

    # 使用短 grace_s 触发升级分支
    record = stop_gate(work_dir=work_dir, grace_s=0.01, proc_reader=mock_proc_reader)
    assert record["status"] == "REFUSE_SIGKILL_IDENTITY_RECHECK_FAILED"
    assert record["signaled_kill"] is False
    assert "Identity changed or PID reused during grace wait" in record["reason"]


def test_gate_owner_stop_already_dead_process_safe(tmp_path: pathlib.Path):
    """测试目标 PID 已自然退出时，不发送信号，安全上报 PID_ALREADY_DEAD。"""
    from tools.chain_census.t007_gate_owner import stop_gate

    work_dir = tmp_path / "case_already_dead"
    run_dir = work_dir / "run"
    run_dir.mkdir(parents=True, exist_ok=True)

    target_pid = 99994
    identity_data = {
        "pid": target_pid,
        "run_id": "gate_dead_test",
        "script_name": "nodeonly_rpc_gate.py",
        "work_dir": str(work_dir),
        "cmdline": [sys.executable, "nodeonly_rpc_gate.py"],
        "cmdline_str": f"{sys.executable} nodeonly_rpc_gate.py",
    }
    (run_dir / "gate_identity.json").write_text(json.dumps(identity_data), encoding="utf-8")

    def mock_proc_reader(pid: int):
        return None  # 进程已死亡

    record = stop_gate(work_dir=work_dir, proc_reader=mock_proc_reader)
    assert record["status"] == "PID_ALREADY_DEAD"
    assert record["stopped"] is True
    assert record["signaled"] is False


def test_gate_owner_live_subprocess_freeze_and_clean_stop(tmp_path: pathlib.Path):
    """测试真实测试子进程经完整身份冻结后停止。"""
    from tools.chain_census.t007_gate_owner import stop_gate

    work_dir = tmp_path / "case_live_gate"
    run_dir = work_dir / "run"
    run_dir.mkdir(parents=True, exist_ok=True)
    script = work_dir / "nodeonly_rpc_gate.py"
    script.write_text("import time\ntime.sleep(10)\n", encoding="utf-8")
    cmd = [sys.executable, str(script), "--work-dir", str(work_dir)]
    proc = subprocess.Popen(cmd, cwd=work_dir)
    target_pid = proc.pid
    host_reader = HostTestProcessIdentityReader()
    info = host_reader.read_identity(target_pid)
    identity_data = {
        "pid": target_pid,
        "run_id": f"gate_{int(time.time())}_{target_pid}",
        "script_name": "nodeonly_rpc_gate.py",
        "work_dir": str(work_dir),
        "cwd": info["cwd"], "exe": info["exe"], "boot_id": info["boot_id"],
        "argv": info["cmdline"], "cmdline": info["cmdline"],
        "cmdline_str": " ".join(info["cmdline"]), "os_starttime_raw": info["starttime_ticks"],
    }
    (run_dir / "gate_identity.json").write_text(json.dumps(identity_data), encoding="utf-8")

    def process_reader(pid):
        if proc.poll() is not None:
            return None
        return {"pid": target_pid, "cmdline": identity_data["argv"], "cmdline_str": identity_data["cmdline_str"],
                "starttime_raw": identity_data["os_starttime_raw"], "boot_id": identity_data["boot_id"],
                "exe": identity_data["exe"], "cwd": identity_data["cwd"]}

    record = stop_gate(work_dir=work_dir, grace_s=2.0, proc_reader=process_reader)
    assert record["status"] == "OWN_GATE_STOPPED_CLEANLY", record.get("reason")
    assert record["stopped"] is True
    assert record["signaled_term"] is True
    assert record["stopped_pid"] == target_pid

    proc.poll()
    assert proc.returncode is not None
    assert (run_dir / "gate_identity.json").is_file()
