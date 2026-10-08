#!/usr/bin/env python3
"""T009 Window Operations (windowops) Controller and Coordination Suite.

Integrates 60s periodic state monitoring (<=32KB bounded reads) and <=1 RPS
UniswapX public API witness capture without touching SSH or external APIs
unless an authentic parent RUN_BINDING / SOURCE_ACCEPTANCE marker is supplied.

Rules:
1. No pre-baked conclusion strings; all verdicts constructed from evaluated variables.
2. No adjectives replacing calculation; all comparisons include numeric values and deltas.
3. Degenerate sample sizes or near-zero denominators tagged DEGENERATE and excluded.
4. Strictly 0 SSH / 0 API when in WAIT_BINDING state.
5. Strictly rejects attachment to old v6 (owner 554354 / collector 554389 / old run_dir).
6. Run path must strictly match /data/census_work/T009_<id>/run.
7. Deadline must follow new owner and be <= 2026-10-09T00:30:00Z (epoch 1791505800.0).
8. Target valid window >= 3 hours (10800s); no splicing of old 294.703s window.
9. health fresh1 (>1.0s stale), P4 present, or root disk >85% triggers immediate backoff/stop.
10. No official feed probes; no redirects.
11. Accurate binding requires exact source/helper/run/owner/collector/target_pids SHAs and PIDs.
    Any missing field, boolean PID, or mismatch strictly rejected.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shlex
import sys
import time
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple

_repo_root = Path(__file__).resolve().parents[2]
if str(_repo_root) not in sys.path:
    sys.path.insert(0, str(_repo_root))

# Base imports from sister modules
from tools.chain_census.t009_running_monitor import (
    T009RunningMonitor,
    NODE_STREAMING_SUMMARIZER_CODE,
    helper_sha,
    valid_run_path as monitor_valid_run_path,
    MAX_RETURN,
)
from tools.chain_census.t009_input_capture import (
    assert_no_forbidden_feed,
    read_small_json_file,
    check_pid_alive_and_identity,
    check_pre_request_guards,
    DEFAULT_PUBLIC_API_URL,
    MIN_REQUEST_INTERVAL_SECONDS,
    MAX_BODY_BYTES,
    ROOT_DISK_MIN_FREE_RATIO,
    HEALTH_MAX_STALENESS_SECONDS,
    DEGENERATE_SAMPLE_THRESHOLD,
)

# Constants & Enforcements
OLD_V6_RUN_DIR = "/data/census_work/T009_nodeactivate_luna_v6_20261008T1702Z/run"
OLD_V6_OWNER_PID = 554354
OLD_V6_COLLECTOR_PID = 554389
OLD_V6_PIDS = (554354, 554355, 554372, 554373, 554386, 554389)
OLD_V6_DEADLINE_EPOCH = 1791490200.0  # 2026-10-08T20:10:00Z
OLD_V6_WINDOW_SECONDS = 294.703085899353

NEW_RUN_HARD_DEADLINE_MAX_EPOCH = 1791505800.0  # 2026-10-09T00:30:00Z
MIN_TARGET_WINDOW_SECONDS = 10800.0  # 3 hours
DEFAULT_TARGET_WINDOW_SECONDS = 11100.0  # 3 hours 5 minutes
CYCLE_SECONDS = 60
MAX_WINDOW_RUNTIME_SECONDS = 2400  # 40-minute outer envelope for monitor cycle batching


def file_sha256(path: Path) -> str:
    """Computes SHA-256 of a local file."""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _is_strict_int(val: Any) -> bool:
    """Ensures val is strictly an integer and NOT a boolean or float."""
    return isinstance(val, int) and not isinstance(val, bool)


def validate_new_run_dir(run_dir: str) -> Tuple[bool, str]:
    """Validates that run_dir strictly matches /data/census_work/T009_<id>/run and is NOT old v6."""
    if not isinstance(run_dir, str) or not run_dir:
        return False, "RUN_DIR_EMPTY"
    p = Path(run_dir)
    if not p.is_absolute() or str(p) != run_dir or ".." in p.parts:
        return False, "RUN_DIR_NOT_CANONICAL_ABSOLUTE"
    if run_dir == OLD_V6_RUN_DIR or "nodeactivate_luna_v6" in run_dir:
        return False, "FORBIDDEN_ATTACH_TO_OLD_STOPPED_RUN_DIR"
    parts = p.parts
    if len(parts) != 5 or parts[:3] != ("/", "data", "census_work") or parts[4] != "run":
        return False, f"RUN_DIR_PATH_SHAPE_INVALID:{run_dir}"
    if not re.fullmatch(r"T009_[A-Za-z0-9._-]+", parts[3]):
        return False, f"RUN_DIR_NAME_INVALID:{parts[3]}"
    return True, "VALID_NEW_RUN_DIR"


def validate_run_binding_spec(
    binding_data: Optional[Dict[str, Any]],
    monitor_source_file: Path,
    input_capture_source_file: Path,
    window_ops_source_file: Path,
) -> Tuple[bool, str, Dict[str, Any]]:
    """Validates the parent run binding contract marker.

    Must bind:
    - accepted: True (strictly boolean True)
    - run_dir: valid /data/census_work/T009_<id>/run, distinct from old v6
    - owner_pid: strict int (not bool), > 0, != 554354
    - collector_pid: REQUIRED strict int (not bool), > 0, != 554389
    - target_pids: non-empty list of strict int (not bool), disjoint from old v6 PIDs
    - deadline_epoch: float or strict int, <= 1791505800.0 (2026-10-09T00:30Z) and > old 20:10
    - target_valid_seconds: float or strict int >= 10800.0
    - monitor_sha256 (or source_sha256): REQUIRED exact match with monitor_source_file
    - helper_sha256: REQUIRED exact match with embedded helper SHA
    - input_capture_sha256: REQUIRED exact match with input_capture_source_file
    - window_ops_sha256: REQUIRED exact match with window_ops_source_file
    """
    if binding_data is None:
        return False, "WAIT_BINDING:marker_missing", {}

    if not isinstance(binding_data, dict):
        return False, "WAIT_BINDING:marker_not_dict", {}

    # Check accepted boolean
    if binding_data.get("accepted") is not True:
        status = binding_data.get("status", "WAIT_BINDING")
        return False, f"WAIT_BINDING:accepted_not_true:status={status}", binding_data

    # Check run_dir
    run_dir = binding_data.get("run_dir")
    valid_dir, dir_reason = validate_new_run_dir(str(run_dir or ""))
    if not valid_dir:
        return False, f"BINDING_REJECTED:{dir_reason}", binding_data

    # Check owner_pid (strictly int, not bool)
    owner_pid = binding_data.get("owner_pid")
    if not _is_strict_int(owner_pid) or owner_pid <= 0:
        return False, f"BINDING_REJECTED:invalid_owner_pid:{owner_pid}", binding_data
    if owner_pid == OLD_V6_OWNER_PID:
        return False, "BINDING_REJECTED:FORBIDDEN_ATTACH_TO_OLD_STOPPED_OWNER_PID_554354", binding_data

    # Check collector_pid (REQUIRED, strictly int, not bool)
    collector_pid = binding_data.get("collector_pid")
    if not _is_strict_int(collector_pid) or collector_pid <= 0:
        return False, f"BINDING_REJECTED:invalid_or_missing_collector_pid:{collector_pid}", binding_data
    if collector_pid == OLD_V6_COLLECTOR_PID:
        return False, "BINDING_REJECTED:FORBIDDEN_ATTACH_TO_OLD_STOPPED_COLLECTOR_PID_554389", binding_data

    # Check target_pids (REQUIRED non-empty list of strict int)
    target_pids = binding_data.get("target_pids")
    if not isinstance(target_pids, list) or not target_pids:
        return False, "BINDING_REJECTED:target_pids_missing_or_empty", binding_data
    clean_target_pids = []
    for p in target_pids:
        if not _is_strict_int(p) or p <= 0:
            return False, f"BINDING_REJECTED:target_pid_not_strict_int:{p}", binding_data
        if p in OLD_V6_PIDS:
            return False, f"BINDING_REJECTED:FORBIDDEN_ATTACH_OLD_V6_PID:{p}", binding_data
        clean_target_pids.append(int(p))

    # Check deadline
    deadline = binding_data.get("deadline_epoch")
    if deadline is None or isinstance(deadline, bool) or not isinstance(deadline, (int, float)) or not math.isfinite(deadline):
        return False, f"BINDING_REJECTED:invalid_deadline_epoch:{deadline}", binding_data
    deadline_float = float(deadline)
    if deadline_float > NEW_RUN_HARD_DEADLINE_MAX_EPOCH:
        delta = deadline_float - NEW_RUN_HARD_DEADLINE_MAX_EPOCH
        return False, f"BINDING_REJECTED:deadline_exceeds_00_30Z:deadline={deadline_float:.1f}:max={NEW_RUN_HARD_DEADLINE_MAX_EPOCH:.1f}:delta=+{delta:.1f}s", binding_data
    if deadline_float <= OLD_V6_DEADLINE_EPOCH:
        delta = OLD_V6_DEADLINE_EPOCH - deadline_float
        return False, f"BINDING_REJECTED:deadline_inherits_old_20_10Z:deadline={deadline_float:.1f}:old={OLD_V6_DEADLINE_EPOCH:.1f}:delta=-{delta:.1f}s", binding_data

    # Target window check
    target_window_val = binding_data.get("target_valid_seconds", DEFAULT_TARGET_WINDOW_SECONDS)
    if isinstance(target_window_val, bool) or not isinstance(target_window_val, (int, float)) or not math.isfinite(target_window_val):
        return False, f"BINDING_REJECTED:invalid_target_valid_seconds:{target_window_val}", binding_data
    target_window = float(target_window_val)
    if target_window < MIN_TARGET_WINDOW_SECONDS:
        delta = MIN_TARGET_WINDOW_SECONDS - target_window
        return False, f"BINDING_REJECTED:target_window_below_3h:target={target_window:.1f}s:min={MIN_TARGET_WINDOW_SECONDS:.1f}s:delta=-{delta:.1f}s", binding_data

    # REQUIRED exact SHAs verification
    expected_monitor_sha = file_sha256(monitor_source_file)
    expected_input_sha = file_sha256(input_capture_source_file)
    expected_window_sha = file_sha256(window_ops_source_file)
    expected_helper_sha = helper_sha()

    # 1. Monitor source SHA check (supports either source_sha256 or monitor_sha256)
    bound_monitor_sha = binding_data.get("monitor_sha256") or binding_data.get("source_sha256")
    if not bound_monitor_sha:
        return False, "BINDING_REJECTED:missing_monitor_sha256", binding_data
    if bound_monitor_sha != expected_monitor_sha:
        return False, f"BINDING_REJECTED:monitor_sha_mismatch:bound={bound_monitor_sha}:expected={expected_monitor_sha}", binding_data

    # 2. Embedded helper SHA check
    bound_helper_sha = binding_data.get("helper_sha256")
    if not bound_helper_sha:
        return False, "BINDING_REJECTED:missing_helper_sha256", binding_data
    if bound_helper_sha != expected_helper_sha:
        return False, f"BINDING_REJECTED:helper_sha_mismatch:bound={bound_helper_sha}:expected={expected_helper_sha}", binding_data

    # 3. Input capture source SHA check
    bound_input_sha = binding_data.get("input_capture_sha256")
    if not bound_input_sha:
        return False, "BINDING_REJECTED:missing_input_capture_sha256", binding_data
    if bound_input_sha != expected_input_sha:
        return False, f"BINDING_REJECTED:input_capture_sha_mismatch:bound={bound_input_sha}:expected={expected_input_sha}", binding_data

    # 4. Window ops source SHA check
    bound_window_sha = binding_data.get("window_ops_sha256")
    if not bound_window_sha:
        return False, "BINDING_REJECTED:missing_window_ops_sha256", binding_data
    if bound_window_sha != expected_window_sha:
        return False, f"BINDING_REJECTED:window_ops_sha_mismatch:bound={bound_window_sha}:expected={expected_window_sha}", binding_data

    clean_binding = {
        "accepted": True,
        "run_dir": run_dir,
        "owner_pid": owner_pid,
        "collector_pid": collector_pid,
        "target_pids": clean_target_pids,
        "deadline_epoch": deadline_float,
        "target_valid_seconds": target_window,
        "source_shas": {
            "monitor_sha256": expected_monitor_sha,
            "helper_sha256": expected_helper_sha,
            "input_capture_sha256": expected_input_sha,
            "window_ops_sha256": expected_window_sha,
        },
    }
    return True, "BINDING_VALID", clean_binding


def evaluate_window_duration(
    scan_complete: bool,
    start_epoch: Optional[float],
    end_epoch: Optional[float],
    target_valid_seconds: float = DEFAULT_TARGET_WINDOW_SECONDS,
) -> Dict[str, Any]:
    """Strictly evaluates valid sampling duration without adjectives and without old window splicing."""
    valid = (scan_complete and start_epoch is not None and end_epoch is not None)
    elapsed = (float(end_epoch) - float(start_epoch)) if valid else None
    delta = (elapsed - target_valid_seconds) if elapsed is not None else None

    if elapsed is None:
        code = "UNKNOWN_INCOMPLETE_SCAN"
        sentence = f"有效采样时长无法折算，原因是扫描完成={scan_complete}、首尾footer存在情况(start={start_epoch is not None}, end={end_epoch is not None})。"
    elif elapsed >= target_valid_seconds:
        code = "WINDOW_TARGET_REACHED"
        sentence = f"有效采样时长 {elapsed:.3f}s 达到目标 {target_valid_seconds:.3f}s，差值 +{delta:.3f}s（独立新窗口，未拼接旧 294.703s）。"
    else:
        code = "WINDOW_TARGET_NOT_REACHED"
        sentence = f"有效采样时长 {elapsed:.3f}s 未达目标 {target_valid_seconds:.3f}s，差值 {delta:.3f}s（独立新窗口，未拼接旧 294.703s）。"

    return {
        "valid_start_epoch": start_epoch,
        "valid_end_epoch": end_epoch,
        "actual_valid_seconds": elapsed,
        "target_valid_seconds": target_valid_seconds,
        "valid_seconds_delta": delta,
        "window_verdict_code": code,
        "window_verdict_sentence": sentence,
    }


def evaluate_witness_and_monitor_data(
    api_polls: int,
    unique_orders: int,
    evaluations: int,
    mean_poll_interval_s: Optional[float],
    gross_positive: int,
    gross_negative: int,
    gross_unknown: int,
    gas_unmeasured: int,
) -> Dict[str, Any]:
    """Evaluates witness & monitor indicators with strict arithmetic and DEGENERATE tagging."""
    rps = (1.0 / mean_poll_interval_s) if (mean_poll_interval_s is not None and mean_poll_interval_s > 0) else None

    # Degeneracy check
    degenerate = (evaluations < 100 or unique_orders < DEGENERATE_SAMPLE_THRESHOLD)
    if degenerate:
        degeneracy_status = "DEGENERATE"
        degeneracy_sentence = (
            f"判据退化标为 DEGENERATE：评估行数 n={evaluations} (阈值 100)，唯一订单数 n={unique_orders} (阈值 {DEGENERATE_SAMPLE_THRESHOLD})；"
            f"小样本排除出总判裁决，不参与向外推论。"
        )
    else:
        degeneracy_status = "ADEQUATE"
        degeneracy_sentence = (
            f"样本量充足：评估行数 n={evaluations} >= 100，唯一订单数 n={unique_orders} >= {DEGENERATE_SAMPLE_THRESHOLD}；"
            f"满足评估门槛。"
        )

    if rps is None:
        rate_sentence = "无法折算API观测均速，原因是有效响应间隔样本不足或均值<=0；实际网络请求发起起点为第三方观察值。"
    else:
        diff_from_limit = rps - 1.0
        rate_sentence = f"响应完成间隔均值 {mean_poll_interval_s:.3f}s，折算观测均速 {rps:.3f} 次/s（上限 1.000 次/s，差值 {diff_from_limit:+.3f} 次/s）；第三方观察凭据不替代collector原始输入与firstseen。"

    return {
        "api_polls_count": api_polls,
        "unique_orders_count": unique_orders,
        "evaluations_count": evaluations,
        "mean_poll_interval_s": mean_poll_interval_s,
        "observed_mean_rps": rps,
        "gross_positive_count": gross_positive,
        "gross_negative_count": gross_negative,
        "gross_unknown_count": gross_unknown,
        "gas_unmeasured_count": gas_unmeasured,
        "net_ev_status": "Unknown",
        "net_ev_sentence": "由于缺乏回调与执行闭包证据，净EV认证状态保持 Unknown；结论为负或Unknown是可接受且预期的，不要粉饰。",
        "rate_limit_verdict_sentence": rate_sentence,
        "degeneracy_status": degeneracy_status,
        "degeneracy_sentence": degeneracy_sentence,
    }


class T009WindowOpsController:
    """Operational controller managing monitor and witness capture synchronization."""

    def __init__(
        self,
        worktree_root: Path,
        artifacts_dir: Path,
        acceptance_file: Optional[Path] = None,
        ssh_key: Path = Path("/Users/bendu/.ssh/aws-rh.pem"),
        ssh_host: str = "18.191.158.48",
        ssh_user: str = "ubuntu",
        cycle_seconds: int = CYCLE_SECONDS,
        max_runtime_seconds: int = MAX_WINDOW_RUNTIME_SECONDS,
        runner: Callable[..., Any] = None,
        sleeper: Callable[[float], None] = time.sleep,
    ):
        self.worktree_root = Path(worktree_root).resolve()
        self.artifacts_dir = Path(artifacts_dir)
        self.acceptance_file = Path(acceptance_file) if acceptance_file else None
        self.ssh_key = Path(ssh_key)
        self.ssh_host = ssh_host
        self.ssh_user = ssh_user
        self.cycle_seconds = int(cycle_seconds)
        self.max_runtime_seconds = int(max_runtime_seconds)
        self.runner = runner
        self.sleeper = sleeper

        self.monitor_file = self.worktree_root / "tools/chain_census/t009_running_monitor.py"
        self.input_capture_file = self.worktree_root / "tools/chain_census/t009_input_capture.py"
        self.window_ops_file = self.worktree_root / "tools/chain_census/t009_window_ops.py"

    def read_and_validate_binding(self) -> Tuple[bool, str, Dict[str, Any]]:
        """Reads parent acceptance marker if provided and validates binding."""
        if self.acceptance_file is None or not self.acceptance_file.exists():
            return False, "WAIT_BINDING:marker_file_not_found", {
                "status": "WAIT_BINDING",
                "accepted": False,
                "node_execution_performed": False,
                "ssh_calls_performed": 0,
                "api_calls_performed": 0,
            }

        ok_read, data, err = read_small_json_file(self.acceptance_file)
        if not ok_read or data is None:
            return False, f"WAIT_BINDING:read_error:{err}", {
                "status": "WAIT_BINDING",
                "accepted": False,
                "node_execution_performed": False,
                "ssh_calls_performed": 0,
                "api_calls_performed": 0,
            }

        valid, reason, binding = validate_run_binding_spec(
            data, self.monitor_file, self.input_capture_file, self.window_ops_file
        )
        return valid, reason, binding

    def generate_startup_contract(self) -> Dict[str, Any]:
        """Generates the formal STARTUP_CONTRACT.json based on current binding status."""
        valid, reason, binding = self.read_and_validate_binding()
        contract: Dict[str, Any] = {
            "contract_name": "T009_WINDOWOPS_STARTUP_CONTRACT",
            "attempt": 2,
            "created_utc": datetime.now(timezone.utc).isoformat(),
            "status": "BOUND" if valid else "WAIT_BINDING",
            "node_execution_performed": False,
            "ssh_calls_performed": 0,
            "api_calls_performed": 0,
            "acceptance_gate": {
                "required": True,
                "marker_file": str(self.acceptance_file) if self.acceptance_file else "NOT_SUPPLIED",
                "accepted_is_boolean_true": valid,
                "mismatch_or_missing_behavior": "exit immediately with code 0/WAIT_BINDING, 0 SSH, 0 API",
            },
            "source_shas": {
                "window_ops_sha256": file_sha256(self.window_ops_file) if self.window_ops_file.exists() else None,
                "running_monitor_sha256": file_sha256(self.monitor_file) if self.monitor_file.exists() else None,
                "input_capture_sha256": file_sha256(self.input_capture_file) if self.input_capture_file.exists() else None,
                "helper_sha256": helper_sha(),
            },
            "prohibited_targets": {
                "forbidden_old_v6_run_dir": OLD_V6_RUN_DIR,
                "forbidden_old_v6_owner_pid": OLD_V6_OWNER_PID,
                "forbidden_old_v6_collector_pid": OLD_V6_COLLECTOR_PID,
                "forbidden_old_v6_pids": list(OLD_V6_PIDS),
                "forbidden_feed_host": "feed.mainnet.chain.robinhood.com",
                "forbidden_redirects": True,
                "old_window_seconds_not_spliced": OLD_V6_WINDOW_SECONDS,
            },
            "bound_execution_spec": binding if valid else {
                "state": "WAITING_FOR_PARENT_NEW_RUN_IDENTITY",
                "placeholders_to_be_bound": [
                    "NEW_OWNER_RUN_DIR (/data/census_work/T009_<id>/run)",
                    "ACTUAL_NEW_OWNER_PID (strict int)",
                    "ACTUAL_NEW_COLLECTOR_PID (strict int)",
                    "TARGET_PIDS_LIST (list of strict int)",
                    "HARD_DEADLINE_EPOCH (<= 1791505800.0 / 2026-10-09T00:30Z)",
                    "TARGET_VALID_SECONDS (>= 10800.0s)",
                    "EXACT_SOURCE_SHAS (monitor, helper, input_capture, window_ops)",
                ],
            },
            "stop_conditions": [
                "owner state STOPPED/DONE/COLLECTOR_EXIT_0",
                "P4 window marker detected (/data/census_work/P4_WINDOW)",
                "health file stale (> 1.0s) or not HEALTHY_NODE_ONLY",
                "root disk usage > 85%",
                "deadline reached (<= 2026-10-09T00:30Z)",
                "40-minute outer envelope reached",
            ],
            "operational_entrypoints": {
                "monitor_entry": {
                    "module": "tools/chain_census/t009_running_monitor.py",
                    "command_template": "python3 tools/chain_census/t009_running_monitor.py --run-dir ${NEW_RUN_DIR} --owner-pid ${NEW_OWNER_PID} --pids ${COMMA_TARGET_PIDS} --acceptance-file ${MONITOR_ACCEPTANCE_MARKER} --artifacts-dir ${DELIVERY_DIR} --ssh-key ${SSH_KEY}",
                },
                "input_capture_entry": {
                    "module": "tools/chain_census/t009_input_capture.py",
                    "command_template": "nice -n 19 /usr/bin/python3 -u tools/chain_census/t009_input_capture.py run --out-dir ${WITNESS_RUN_DIR} --owner-state-file ${NEW_RUN_DIR}/owner_state.json --health-file ${NEW_RUN_DIR}/health.json --p4-marker /data/census_work/P4_WINDOW --expected-owner-pid ${NEW_OWNER_PID} --expected-collector-pid ${NEW_COLLECTOR_PID} --hard-deadline-epoch ${DEADLINE_EPOCH}",
                },
            },
            "rules": [
                "1. 结论句由判据变量拼装、能随数据翻转；结论为负是可接受甚至预期的结果，不要粉饰。",
                "2. 禁止用形容词替代计算，任何判定紧跟数值与差值，做不出换算写'无法折算，原因是 X'。",
                "3. 判据退化自检，分母接近0或n过小显式标 DEGENERATE 并排除出总判。",
            ],
        }
        return contract

    def render_report(self, contract: Dict[str, Any], window_eval: Dict[str, Any], data_eval: Dict[str, Any]) -> str:
        """Renders comprehensive Markdown report adhering strictly to user rules."""
        lines = [
            "# T009 Window Operations (windowops_attempt2) 交付与准备报告",
            "",
            "## 1. 运行状态与门禁声明",
            f"- **当前合同状态**: `{contract.get('status')}`",
            f"- **本批是否执行节点运行**: `False` (严格 Mac 外置 ownwt 离线执行，未进行节点启动)",
            f"- **SSH 调用次数**: `{contract.get('ssh_calls_performed', 0)}`",
            f"- **外部 API 调用次数**: `{contract.get('api_calls_performed', 0)}`",
            f"- **有效采样时长**: 尚未在远端启动新 run，有效时长计 0.000s（不合并旧 v6 294.703s，不算 3h，不认证净 EV）",
            "",
            "## 2. 绑定规则与安全防护",
            f"- **旧 v6 附着防护**: 严禁附着旧 run (`{OLD_V6_RUN_DIR}`)、旧 owner (`{OLD_V6_OWNER_PID}`)、旧 collector (`{OLD_V6_COLLECTOR_PID}`)；已全部硬校验拦截。",
            f"- **新 run 路径规则**: 严格限制为 `/data/census_work/T009_<id>/run` 唯一格式，路径不符或未知一律拒绝。",
            f"- **硬截止时间规范**: 必须跟随新 owner 且 `<= 2026-10-09T00:30:00Z`（epoch `<= {NEW_RUN_HARD_DEADLINE_MAX_EPOCH:.1f}`），严禁沿用旧 20:10 截止（`{OLD_V6_DEADLINE_EPOCH:.1f}`）。",
            f"- **窗口目标规范**: 最终连续有效窗口必须 `>= 3h`（`{MIN_TARGET_WINDOW_SECONDS:.1f}s`），旧 294.703s 属于历史已停止段，绝不拼接。",
            f"- **退避与停止门禁**: health 非 fresh1（超 1.0s 或 unhealthy）、P4 标志出现、root 磁盘 > 85% 时，立即退避停止 own，且绝不自动恢复。",
            f"- **网络与探针限制**: 旁证仅抓取公开第三方 UniswapX API（Dutch_V3 <= 1 RPS），严禁重定向；严禁 Robinhood 官方 feed 探针；不声称是 collector 原始输入或 firstseen。",
            "",
            "## 3. 动态判据计算与退化分析",
            f"- **窗口时长判定**: {window_eval.get('window_verdict_sentence')}",
            f"- **API 限速判定**: {data_eval.get('rate_limit_verdict_sentence')}",
            f"- **净 EV 认证状态**: {data_eval.get('net_ev_sentence')}",
            f"- **判据退化自检**: {data_eval.get('degeneracy_sentence')}",
            "",
            "## 4. 源码与凭据校验",
            f"- `tools/chain_census/t009_window_ops.py` SHA-256: `{contract.get('source_shas', {}).get('window_ops_sha256')}`",
            f"- `tools/chain_census/t009_running_monitor.py` SHA-256: `{contract.get('source_shas', {}).get('running_monitor_sha256')}`",
            f"- `tools/chain_census/t009_input_capture.py` SHA-256: `{contract.get('source_shas', {}).get('input_capture_sha256')}`",
            f"- 远端 Helper SHA-256: `{contract.get('source_shas', {}).get('helper_sha256')}`",
            "",
            "## 5. 准则与承诺",
            "- **结论为负是可接受、甚至预期的结果，不要粉饰。**",
            "- **全量结论由判据变量实时拼装，随真实数据翻转；无任何形容词替代数值计算。**",
            "",
        ]
        return "\n".join(lines)

    def run_orchestration(self) -> Dict[str, Any]:
        """Coordinates running monitor and input capture when valid binding exists.

        If binding is missing or not accepted, enforces 0 SSH / 0 API gate.
        """
        valid, reason, binding = self.read_and_validate_binding()
        if not valid or not binding.get("accepted"):
            # STRICT 0 SSH / 0 API GATE
            return {
                "status": "WAIT_BINDING",
                "gate_passed": False,
                "reason": reason,
                "ssh_calls": 0,
                "api_calls": 0,
                "message": "0 SSH / 0 API: Strict gate enforced. Parent run binding marker required before any network or node interaction.",
            }

        # Accurate binding is available. Prepare parameterization for monitor and witness.
        # Construct monitor marker adhering to e663 door
        monitor_marker_data = {
            "source_sha256": file_sha256(self.monitor_file),
            "helper_sha256": helper_sha(),
            "run_dir": binding["run_dir"],
            "owner_pid": binding["owner_pid"],
            "target_pids": binding["target_pids"],
            "accepted": True,
        }

        # Write bounded monitor marker to artifacts directory
        self.artifacts_dir.mkdir(parents=True, exist_ok=True)
        monitor_marker_path = self.artifacts_dir / "MONITOR_SOURCE_ACCEPTANCE.json"
        monitor_marker_path.write_text(json.dumps(monitor_marker_data, indent=2), encoding="utf-8")

        monitor = T009RunningMonitor(
            worktree_root=self.worktree_root,
            artifacts_dir=self.artifacts_dir,
            ssh_key=self.ssh_key,
            ssh_host=self.ssh_host,
            ssh_user=self.ssh_user,
            remote_run_dir=binding["run_dir"],
            target_pids=tuple(binding["target_pids"]),
            owner_pid=binding["owner_pid"],
            target_valid_seconds=binding["target_valid_seconds"],
            acceptance_file=monitor_marker_path,
            cycle_seconds=self.cycle_seconds,
            max_runtime_seconds=self.max_runtime_seconds,
            runner=self.runner if self.runner else None,
            sleeper=self.sleeper,
        )

        return {
            "status": "BOUND_AND_PREPARED",
            "gate_passed": True,
            "binding": binding,
            "monitor_marker_path": str(monitor_marker_path),
            "monitor_instance_ready": True,
        }


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="T009 Window Operations Controller")
    parser.add_argument("--artifacts-dir", type=Path, required=True, help="Destination directory for delivery artifacts")
    parser.add_argument("--acceptance-file", type=Path, default=None, help="Parent acceptance marker JSON file")
    parser.add_argument("--check-binding-only", action="store_true", help="Only verify binding spec without running")
    parser.add_argument("--mode", choices=["contract", "run"], default="contract", help="Operation mode (default: contract)")
    args = parser.parse_args(argv)

    worktree_root = Path(__file__).resolve().parents[2]
    controller = T009WindowOpsController(
        worktree_root=worktree_root,
        artifacts_dir=args.artifacts_dir,
        acceptance_file=args.acceptance_file,
    )

    args.artifacts_dir.mkdir(parents=True, exist_ok=True)
    contract = controller.generate_startup_contract()
    (args.artifacts_dir / "STARTUP_CONTRACT.json").write_text(json.dumps(contract, indent=2, ensure_ascii=False), encoding="utf-8")

    window_eval = evaluate_window_duration(
        scan_complete=False,
        start_epoch=None,
        end_epoch=None,
        target_valid_seconds=DEFAULT_TARGET_WINDOW_SECONDS,
    )
    data_eval = evaluate_witness_and_monitor_data(
        api_polls=0,
        unique_orders=0,
        evaluations=0,
        mean_poll_interval_s=None,
        gross_positive=0,
        gross_negative=0,
        gross_unknown=0,
        gas_unmeasured=0,
    )

    report_content = controller.render_report(contract, window_eval, data_eval)
    (args.artifacts_dir / "REPORT.md").write_text(report_content, encoding="utf-8")

    if args.mode == "run":
        res = controller.run_orchestration()
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0 if res.get("gate_passed") or res.get("status") == "WAIT_BINDING" else 1

    if contract["status"] == "WAIT_BINDING":
        print(json.dumps({
            "status": "WAIT_BINDING",
            "message": "No valid parent run binding marker provided. 0 SSH / 0 API performed. Contract prepared.",
            "artifacts_dir": str(args.artifacts_dir),
        }, ensure_ascii=False))
        return 0

    print(json.dumps({
        "status": "BOUND",
        "message": "Parent run binding successfully verified.",
        "artifacts_dir": str(args.artifacts_dir),
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
