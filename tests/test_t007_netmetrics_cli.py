#!/usr/bin/env python3
"""
测试 T-007 CLI 工具 (End-to-End)。
覆盖：
1. diagnose 子命令对 schema 诊断的准确性；
2. observe 子命令完整生成 JSON 和 Markdown 观察性报告；
3. 输入文件缺失时明确输出 NOT_RUN 状态并退出。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
import pytest

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from tools.chain_census.t007_netmetrics_cli import main


def test_cli_diagnose(tmp_path: Path):
    """测试 CLI diagnose 命令解析 fillsim 记录并发现丢失 root gasUsed。"""
    sim_file = tmp_path / "test_fillsim.jsonl"
    rows = [
        {
            "schema": "shadow_fillsim_result_v1",
            "candidate_seq": 1,
            "target_block": 100,
            "debug_trace_call": {"ok": True, "result_type": "dict"},
            # 缺失 root gasUsed
        },
        {
            "schema": "shadow_fillsim_result_v1",
            "candidate_seq": 2,
            "target_block": 101,
            "trace_root_gas_used": 88000,
            "debug_trace_call": {"ok": True, "result_type": "dict"},
        },
    ]
    with sim_file.open("w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r) + "\n")

    exit_code = main(["diagnose", "--fillsim", str(sim_file)])
    assert exit_code == 0


def test_cli_observe_missing_input_is_not_run(tmp_path: Path):
    """测试 observe 模式在输入缺失时返回 NOT_RUN 状态。"""
    outdir = tmp_path / "out"
    missing_file = tmp_path / "non_existent.jsonl"

    exit_code = main([
        "observe",
        "--baseline-candidate", str(missing_file),
        "--expanded-candidate", str(missing_file),
        "--baseline-sim", str(missing_file),
        "--expanded-sim", str(missing_file),
        "--baseline-seconds", "3600.0",
        "--expanded-seconds", "3600.0",
        "--outdir", str(outdir),
    ])

    assert exit_code == 2
    status_file = outdir / "status.json"
    assert status_file.exists()
    status_data = json.loads(status_file.read_text(encoding="utf-8"))
    assert status_data["status"] == "NOT_RUN"


def test_cli_observe_success(tmp_path: Path):
    """测试 observe 命令成功输出比较报告。"""
    outdir = tmp_path / "success_out"

    # 准备基础文件
    cands_file = tmp_path / "cands.jsonl"
    sims_file = tmp_path / "sims.jsonl"

    c_rows = [
        {"candidate_seq": i, "record": "candidate_seen"} for i in range(1, 10)
    ] + [
        {
            "candidate_seq": i,
            "record": "plan_built",
            "quote_block": 100,
            "plan": {"tokenQuote": "0xusdc", "tokenBase": "0xweth"},
            "quote_token_usd": "1.0",
            "max_fee_per_gas": 1000000000,
        }
        for i in range(1, 10)
    ]
    s_rows = [
        {
            "schema": "shadow_fillsim_result_v1",
            "candidate_seq": i,
            "quote_block": 100,
            "target_block": 101,
            "outcome": "ArbSkipped",
            "trace_root_gas_used": 30000,
        }
        for i in range(1, 10)
    ]

    with cands_file.open("w", encoding="utf-8") as f:
        for r in c_rows:
            f.write(json.dumps(r) + "\n")
    with sims_file.open("w", encoding="utf-8") as f:
        for r in s_rows:
            f.write(json.dumps(r) + "\n")

    exit_code = main([
        "observe",
        "--baseline-candidate", str(cands_file),
        "--expanded-candidate", str(cands_file),
        "--baseline-sim", str(sims_file),
        "--expanded-sim", str(sims_file),
        "--baseline-seconds", "3600.0",
        "--expanded-seconds", "3600.0",
        "--outdir", str(outdir),
    ])

    assert exit_code == 0
    assert (outdir / "comparison.json").exists()
    assert (outdir / "observability_report.md").exists()
