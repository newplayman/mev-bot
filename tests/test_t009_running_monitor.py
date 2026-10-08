import json
import pytest
from pathlib import Path
from unittest.mock import patch, MagicMock
from tools.chain_census.t009_running_monitor import T009RunningMonitor, NODE_STREAMING_SUMMARIZER_CODE


def test_command_log_truncation(tmp_path):
    """反例覆盖：严禁将超大原始输出全量灌入 commands.stdout.log"""
    artifacts_dir = tmp_path / "artifacts"
    monitor = T009RunningMonitor(
        worktree_root=tmp_path,
        artifacts_dir=artifacts_dir,
    )
    huge_stdout = "X" * 100000  # 100KB
    huge_stderr = "Y" * 50000   # 50KB

    monitor.log_cmd("ssh dummy_cmd", 0, huge_stdout, huge_stderr)

    log_path = monitor.commands_stdout_log
    assert log_path.exists()
    content = log_path.read_text(encoding="utf-8")
    # 验证日志文件绝不包含 150KB，而是被截断
    assert len(content.encode("utf-8")) < 5000
    assert "TRUNCATED" in content
    assert "[STDOUT_BYTES=100000]" in content
    assert "[STDERR_BYTES=50000]" in content


def test_small_state_32kb_limit(tmp_path):
    """反例覆盖：拉回单份 state 必须强制 <= 32KB"""
    monitor = T009RunningMonitor(
        worktree_root=tmp_path,
        artifacts_dir=tmp_path / "artifacts",
    )
    with patch.object(monitor, "run_ssh") as mock_ssh:
        # 模拟远程返回 40000 字节
        overflow_content = "A" * 40000
        mock_ssh.return_value = (0, overflow_content, "")

        res = monitor.fetch_small_state_file("owner_state.json", max_bytes=32768)
        assert res is not None
        assert len(res.encode("utf-8")) <= 32768
        assert "head -c 32768" in mock_ssh.call_args[0][0]


def test_log_tail_100_lines_and_32kb_limit(tmp_path):
    """反例覆盖：日志拉取只 tail 最近 100 行且截字节 <= 32KB"""
    monitor = T009RunningMonitor(
        worktree_root=tmp_path,
        artifacts_dir=tmp_path / "artifacts",
    )
    with patch.object(monitor, "run_ssh") as mock_ssh:
        mock_ssh.return_value = (0, "line\n" * 50, "")
        res = monitor.fetch_log_tail("node_log_flags.log", lines=100, max_bytes=32768)
        assert res is not None
        assert len(res.encode("utf-8")) <= 32768
        assert "tail -n 100" in mock_ssh.call_args[0][0]
        assert "head -c 32768" in mock_ssh.call_args[0][0]


def test_preflight_decoupled_error_no_swallowing(tmp_path):
    """反例覆盖：预飞失败或命令异常时不认证健康、P4 标记为 Unknown，不用 || true 吞错误"""
    monitor = T009RunningMonitor(
        worktree_root=tmp_path,
        artifacts_dir=tmp_path / "artifacts",
    )

    # 1. 模拟 P4 检查返回非 0 非 1 (如异常 exit 255)
    def mock_run_ssh_error(cmd, timeout_s=25):
        if "test -f" in cmd:
            return 255, "", "SSH connection timed out or network error"
        elif "date -u" in cmd:
            return 0, "Thu Oct  8 17:03:00 UTC 2026\n", ""
        elif "df -h /" in cmd:
            return 0, "Filesystem Size Used Avail Use% Mounted on\n/dev/root 48G 30G 18G 63% /\n", ""
        elif "ps -p" in cmd:
            return 0, "554354 S python3\n", ""
        return 0, "", ""

    with patch.object(monitor, "run_ssh", side_effect=mock_run_ssh_error):
        pf = monitor.run_preflight()
        # 必须显式标记为 Unknown，绝不能因容错被当作 ABSENT！
        assert pf["p4_status"] == "Unknown"
        assert pf["healthy_node_gate_pass"] is False
        assert pf["steps"]["p4"]["status"] == "ERROR"

    # 2. 模拟根盘使用率 > 85% 触发守门保护
    def mock_run_ssh_disk_full(cmd, timeout_s=25):
        if "test -f" in cmd:
            return 1, "", ""  # ABSENT
        elif "date -u" in cmd:
            return 0, "Thu Oct  8 17:03:00 UTC 2026\n", ""
        elif "df -h /" in cmd:
            return 0, "Filesystem Size Used Avail Use% Mounted on\n/dev/root 48G 42G 6G 88% /\n", ""
        elif "ps -p" in cmd:
            return 0, "", ""
        return 0, "", ""

    with patch.object(monitor, "run_ssh", side_effect=mock_run_ssh_disk_full):
        pf_disk = monitor.run_preflight()
        assert pf_disk["p4_status"] == "ABSENT"
        assert pf_disk["root_usage_percent"] == 88.0
        # root > 85% 必须判门不过
        assert pf_disk["healthy_node_gate_pass"] is False


def test_api_rate_missing_request_start_marked_unknown(tmp_path):
    """反例覆盖：actualrequeststart 缺失标 Unknown，禁止写‘严格<=1’"""
    monitor = T009RunningMonitor(
        worktree_root=tmp_path,
        artifacts_dir=tmp_path / "artifacts",
    )

    api_data = {
        "total_api_polls": 50,
        "poll_interval_stats": {
            "mean": 1.05,
            "min": 1.00,
            "max": 1.15,
        },
        "http_status_counts": {200: 50},
        "empty_responses_count": 48,
        "nonempty_responses_count": 2,
        "unique_orders_count": 2,
    }
    eval_data = {
        "total_evaluations": 10,
        "eval_unique_orders_count": 2,
        "gross_positive_count": 0,
        "gross_negative_count": 10,
        "gas_unmeasured_count": 10,
        "net_measured_count": 0,
    }

    res = monitor.analyze_api_and_orders(api_data, eval_data)
    assert res["actualrequeststart_status"] == "Unknown"
    # 验证不得使用“严格<=1”过断言
    assert "严格<=1" not in res["api_rate_contract_verdict"]
    assert "严格 <= 1" not in res["api_rate_contract_verdict"]
    assert "pre-throttle" in res["api_rate_contract_verdict"] or "实际网络" in res["api_rate_contract_verdict"] or "Unknown" in res["api_rate_contract_verdict"]
    assert res["observed_mean_rps"] == pytest.approx(1.0 / 1.05, rel=1e-2)


def test_duplicate_orders_deduplication_and_zero_eval_opportunity(tmp_path):
    """反例覆盖：相同 hash 重复 nonceused 按唯一 order 去重，0eval 不零机会"""
    monitor = T009RunningMonitor(
        worktree_root=tmp_path,
        artifacts_dir=tmp_path / "artifacts",
    )

    api_data = {
        "total_api_polls": 10,
        "poll_interval_stats": {"mean": 1.0},
        "unique_orders_count": 1,
    }
    eval_data = {
        "total_evaluations": 0,
        "eval_unique_orders_count": 0,
        "gross_positive_count": 0,
        "gross_negative_count": 0,
        "gas_unmeasured_count": 0,
        "net_measured_count": 0,
    }

    res = monitor.analyze_api_and_orders(api_data, eval_data)
    assert res["unique_orders_count"] == 1
    assert res["total_evaluations"] == 0
    # 0 eval 不等于 0 机会
    assert "不等同于 0 机会" in res["opportunity_verdict"]


def test_sample_degeneracy_detection(tmp_path):
    """反例覆盖：样本量不足时显式标 DEGENERATE 并排除出总判"""
    monitor = T009RunningMonitor(
        worktree_root=tmp_path,
        artifacts_dir=tmp_path / "artifacts",
    )

    # 1. 样本数 n < 100 触发退化
    res_degen = monitor.analyze_api_and_orders(
        {"total_api_polls": 10, "unique_orders_count": 2, "poll_interval_stats": {}},
        {"total_evaluations": 15, "eval_unique_orders_count": 2, "gross_positive_count": 0, "gross_negative_count": 15, "gas_unmeasured_count": 15, "net_measured_count": 0}
    )
    assert res_degen["degeneracy_status"] == "DEGENERATE"
    assert "DEGENERATE" in res_degen["degeneracy_explanation"]
    assert "排除出" in res_degen["degeneracy_explanation"]

    # 2. 样本数充足时不退化
    res_adeq = monitor.analyze_api_and_orders(
        {"total_api_polls": 1000, "unique_orders_count": 10, "poll_interval_stats": {"mean": 1.0}},
        {"total_evaluations": 150, "eval_unique_orders_count": 10, "gross_positive_count": 0, "gross_negative_count": 150, "gas_unmeasured_count": 150, "net_measured_count": 0}
    )
    assert res_adeq["degeneracy_status"] == "ADEQUATE"


def test_window_verdict_dynamic_sentence_reversal(tmp_path):
    """反例覆盖：结论句由判据变量拼装、随数据翻转，无硬编码与形容词代替计算"""
    monitor = T009RunningMonitor(
        worktree_root=tmp_path,
        artifacts_dir=tmp_path / "artifacts",
        collector_target_valid_seconds=100.0,
    )

    # 1. 未达标数据
    runtime_short = {
        "head_count": 2,
        "footer_count": 2,
        "complete_footers_count": 2,
        "continuity_intact": True,
        "consecutive_blocks_count": 2,
        "first_canonical_footer": {"block_number": 100, "block_hash": "0x1", "epoch": 1000.0},
        "last_canonical_footer": {"block_number": 101, "block_hash": "0x2", "epoch": 1025.0},
    }
    res_short = monitor.analyze_block_continuity(runtime_short)
    assert res_short["window_verdict_code"] == "WINDOW_TARGET_NOT_REACHED"
    assert "未达目标" in res_short["window_verdict_sentence"]
    assert "短缺 75.000s" in res_short["window_verdict_sentence"]
    assert "完成率: 25.00%" in res_short["window_verdict_sentence"]

    # 2. 达标数据
    runtime_long = {
        "head_count": 2,
        "footer_count": 2,
        "complete_footers_count": 2,
        "continuity_intact": True,
        "consecutive_blocks_count": 2,
        "first_canonical_footer": {"block_number": 100, "block_hash": "0x1", "epoch": 1000.0},
        "last_canonical_footer": {"block_number": 101, "block_hash": "0x2", "epoch": 1150.0},
    }
    res_long = monitor.analyze_block_continuity(runtime_long)
    assert res_long["window_verdict_code"] == "WINDOW_TARGET_REACHED"
    assert "达到或超过目标" in res_long["window_verdict_sentence"]
    assert "差值: +50.000s" in res_long["window_verdict_sentence"]
    assert "完成率: 150.00%" in res_long["window_verdict_sentence"]


def test_node_streaming_summarizer_code_syntax_and_partial_line(tmp_path):
    """测试节点端流式摘要脚本的标准库解析与残缺尾行 (partial line) 容错能力"""
    # 在本地模拟一个 run 目录运行 NODE_STREAMING_SUMMARIZER_CODE
    run_dir = tmp_path / "mock_run"
    collector_dir = run_dir / "collector"
    collector_dir.mkdir(parents=True)

    # 写入带残缺尾行的 runtime_evidence.jsonl
    re_path = collector_dir / "runtime_evidence.jsonl"
    line1 = json.dumps({"type": "head", "number": 100}) + "\n"
    line2 = json.dumps({
        "type": "block_footer",
        "block_number": 100,
        "block_hash": "0xabc",
        "block_timestamp": 1000,
        "consumer_lag_s": 0.05,
        "complete": True,
        "status": "COMPLETE",
        "epoch": 1000.1
    }) + "\n"
    partial_line = '{"type": "head", "number": 101'  # 未闭合残缺行
    re_path.write_text(line1 + line2 + partial_line, encoding="utf-8")

    # 执行脚本代码
    import subprocess
    cmd = [
        "python3",
        "-c",
        NODE_STREAMING_SUMMARIZER_CODE,
        str(run_dir),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True)
    assert res.returncode == 0
    # 验证输出严格是合法 JSON 且大小 <= 32KB
    assert len(res.stdout.encode("utf-8")) <= 32768
    data = json.loads(res.stdout)
    assert data["runtime"]["head_count"] == 1
    assert data["runtime"]["complete_footers_count"] == 1
    # 验证残缺行被正确计数并容错
    assert data["partial_lines"]["runtime_evidence"] == 1
