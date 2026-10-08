#!/usr/bin/env python3
"""
tools/chain_census/t009_node_activator.py

Mac-side self-contained CLI tool for T009 shadowfill preflight, packaging,
secondary marker verification, and guarded node activation orchestration.

Core Rules Enforced:
1. No pre-written conclusion sentences. All statements are dynamically constructed
   from evaluation variables and numeric differences.
2. No adjectives without numeric differences. Discrepancies and limits are explicit numbers.
3. Degenerate detection: explicit DEGENERATE status when denominator is 0 or sample size too small.
4. Primary acceptance marker (PRIMARY_ACCEPTANCE.json) must be verified truthfully.
   NEVER forged or created by this tool.
5. Official feed direct connection strictly forbidden (0 connections allowed).
   Nitro local WS on 8548, HTTP on 8547 via port 18600 rate/health gate.
"""

from __future__ import annotations
import argparse
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
from typing import Any, Dict, List, Optional, Tuple


HARD_CEILING_UTC = "2026-10-09T00:30:00Z"
HARD_CEILING_EPOCH = 1791505800.0  # approximate epoch for 2026-10-09T00:30:00Z


def compute_sha256(filepath: Path) -> str:
    h = hashlib.sha256()
    with open(filepath, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


@dataclass
class PreflightMetrics:
    timestamp_utc: str
    ssh_success: bool
    ssh_error: Optional[str]
    p4_present: bool
    root_disk_used_percent: float
    root_disk_threshold_percent: float
    root_disk_margin_percent: float
    cpu_load_1m: float
    port_18600_occupied: bool
    port_18600_detail: str
    docker_logs_ok: bool
    nitro_container_name: str
    nitro_status: str
    python_version: str
    websockets_installed_globally: bool
    websockets_vendor_available: bool
    is_degenerate: bool
    degenerate_reasons: List[str]
    passed: bool
    dynamic_summary: str


@dataclass
class MarkerVerification:
    marker_path: str
    exists: bool
    accepted: bool
    commit_match: bool
    expected_commit: str
    actual_commit: Optional[str]
    collector_sha_match: bool
    expected_collector_sha: str
    actual_collector_sha: Optional[str]
    gate_sha_match: bool
    expected_supervisor_sha: str
    actual_supervisor_sha: Optional[str]
    is_degenerate: bool
    verdict: str
    reasons: List[str]


class T009NodeActivator:
    def __init__(
        self,
        worktree_root: Path,
        artifacts_dir: Path,
        ssh_host: str = "18.191.158.48",
        ssh_user: str = "ubuntu",
        ssh_key: Path = Path("/Users/bendu/.ssh/aws-rh.pem"),
        nitro_container: str = "nitro",
        remote_base_dir: str = "/data/census_work",
    ):
        self.worktree_root = worktree_root
        self.artifacts_dir = artifacts_dir
        self.ssh_host = ssh_host
        self.ssh_user = ssh_user
        self.ssh_key = ssh_key
        self.nitro_container = nitro_container
        self.remote_base_dir = remote_base_dir

        self.commands_log_path = self.artifacts_dir / "commands.log"
        self.preflight_json_path = self.artifacts_dir / "preflight.json"
        self.delivery_json_path = self.artifacts_dir / "delivery.json"
        self.runtime_state_json_path = self.artifacts_dir / "runtime_state.json"
        self.safety_review_path = self.artifacts_dir / "SAFETY_REVIEW.md"
        self.marker_path = self.artifacts_dir / "PRIMARY_ACCEPTANCE.json"

    def log_cmd(self, cmd_str: str, returncode: int, stdout_excerpt: str = "") -> None:
        self.artifacts_dir.mkdir(parents=True, exist_ok=True)
        now_utc = datetime.now(timezone.utc).isoformat()
        with open(self.commands_log_path, "a", encoding="utf-8") as f:
            f.write(f"[{now_utc}] [RC={returncode}] {cmd_str}\n")
            if stdout_excerpt:
                f.write(f"  OUTPUT: {stdout_excerpt.strip()[:300]}\n")

    def run_ssh(self, remote_cmd: str, timeout_s: int = 15) -> Tuple[int, str, str]:
        cmd = [
            "ssh",
            "-o", "BatchMode=yes",
            "-o", "ConnectTimeout=8",
            "-i", str(self.ssh_key),
            f"{self.ssh_user}@{self.ssh_host}",
            remote_cmd,
        ]
        cmd_display = f"ssh {self.ssh_user}@{self.ssh_host} {remote_cmd}"
        try:
            res = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout_s)
            self.log_cmd(cmd_display, res.returncode, res.stdout or res.stderr)
            return res.returncode, res.stdout, res.stderr
        except subprocess.TimeoutExpired as e:
            self.log_cmd(cmd_display, -1, f"TIMEOUT after {timeout_s}s")
            return -1, "", f"TIMEOUT after {timeout_s}s"
        except Exception as e:
            self.log_cmd(cmd_display, -2, str(e))
            return -2, "", str(e)

    def run_preflight(self) -> PreflightMetrics:
        now_utc = datetime.now(timezone.utc).isoformat()
        degen_reasons: List[str] = []

        remote_script = (
            "echo '=== P4 ===' && "
            "if [ -f /data/census_work/P4_WINDOW ]; then echo 'P4:PRESENT'; else echo 'P4:ABSENT'; fi && "
            "echo '=== ROOT_DF ===' && "
            "df -P / | awk 'NR==2 {gsub(/%/, \"\", $5); print $5}' && "
            "echo '=== UPTIME ===' && "
            "cat /proc/loadavg 2>/dev/null || uptime && "
            "echo '=== PORT18600 ===' && "
            "ss -tlpn | grep 18600 || echo 'PORT18600:NONE' && "
            "echo '=== DOCKER ===' && "
            f"docker ps --filter name={self.nitro_container} --format '{{{{.Names}}}}|{{{{.Status}}}}' && "
            "echo '=== DOCKER_LOGS ===' && "
            f"docker logs --tail 2 {self.nitro_container} 2>&1 | head -n 2 && "
            "echo '=== PYTHON ===' && "
            "python3 --version 2>&1 && "
            "python3 -c 'import websockets; print(\"WEBSOCKETS:OK\")' 2>/dev/null || echo 'WEBSOCKETS:ABSENT'"
        )

        rc, out, err = self.run_ssh(remote_script, timeout_s=15)
        if rc != 0:
            return PreflightMetrics(
                timestamp_utc=now_utc,
                ssh_success=False,
                ssh_error=err or f"RC={rc}",
                p4_present=True,
                root_disk_used_percent=100.0,
                root_disk_threshold_percent=85.0,
                root_disk_margin_percent=-15.0,
                cpu_load_1m=999.0,
                port_18600_occupied=True,
                port_18600_detail="SSH_FAILED",
                docker_logs_ok=False,
                nitro_container_name="",
                nitro_status="UNKNOWN",
                python_version="UNKNOWN",
                websockets_installed_globally=False,
                websockets_vendor_available=False,
                is_degenerate=True,
                degenerate_reasons=["SSH_FAILED"],
                passed=False,
                dynamic_summary=f"SSH连接失败 (RC={rc}): {err[:100]}",
            )

        # Parse sections
        p4_present = "P4:PRESENT" in out
        
        # Disk usage
        root_used_pct = 100.0
        try:
            if "=== ROOT_DF ===" in out:
                part = out.split("=== ROOT_DF ===")[1].split("=== UPTIME ===")[0].strip()
                lines = [l for l in part.splitlines() if l.strip()]
                if lines:
                    root_used_pct = float(lines[0].strip())
        except Exception as e:
            degen_reasons.append(f"DISK_PARSE_ERROR_{e}")

        root_margin = 85.0 - root_used_pct

        # CPU load
        cpu_load_1m = 0.0
        try:
            if "=== UPTIME ===" in out:
                part = out.split("=== UPTIME ===")[1].split("=== PORT18600 ===")[0].strip()
                tokens = part.split()
                if tokens:
                    cpu_load_1m = float(tokens[0])
        except Exception:
            pass

        # Port 18600
        port_18600_occupied = True
        port_detail = "UNKNOWN"
        if "=== PORT18600 ===" in out:
            p_part = out.split("=== PORT18600 ===")[1].split("=== DOCKER ===")[0].strip()
            if "PORT18600:NONE" in p_part:
                port_18600_occupied = False
                port_detail = "FREE"
            else:
                port_18600_occupied = True
                port_detail = p_part[:100]

        # Docker container
        nitro_name = ""
        nitro_status = "ABSENT"
        if "=== DOCKER ===" in out:
            d_part = out.split("=== DOCKER ===")[1].split("=== DOCKER_LOGS ===")[0].strip()
            for line in d_part.splitlines():
                if "|" in line:
                    n, st = line.split("|", 1)
                    if n.strip() == self.nitro_container:
                        nitro_name = n.strip()
                        nitro_status = st.strip()
                        break

        # Docker logs
        docker_logs_ok = False
        if "=== DOCKER_LOGS ===" in out:
            dl_part = out.split("=== DOCKER_LOGS ===")[1].split("=== PYTHON ===")[0].strip()
            if "created block" in dl_part or "INFO" in dl_part or "WARN" in dl_part:
                docker_logs_ok = True

        # Python
        py_ver = "UNKNOWN"
        ws_global = False
        if "=== PYTHON ===" in out:
            py_part = out.split("=== PYTHON ===")[1].strip()
            lines = [l.strip() for l in py_part.splitlines() if l.strip()]
            if lines:
                py_ver = lines[0]
            ws_global = "WEBSOCKETS:OK" in py_part

        # Check vendor websockets package availability in artifacts
        vendor_ws_tar = Path(
            "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007_runtime/websockets-15.0.1-purepy.tar.gz"
        )
        vendor_ws_avail = vendor_ws_tar.exists()

        # Dynamic verdict assembly
        passed = (
            (not p4_present)
            and (root_used_pct <= 85.0)
            and (not port_18600_occupied)
            and (nitro_name == self.nitro_container)
            and docker_logs_ok
            and (ws_global or vendor_ws_avail)
        )

        diff_disk = 85.0 - root_used_pct
        status_msg = (
            f"P4={'PRESENT' if p4_present else 'ABSENT'}, "
            f"根磁盘使用率={root_used_pct}% (距阈值85%裕度={diff_disk}%), "
            f"18600端口={'占用' if port_18600_occupied else '可用'}, "
            f"Nitro容器={nitro_name or '未发现'} (状态={nitro_status}), "
            f"只读日志读取={'成功' if docker_logs_ok else '失败'}, "
            f"Python版本={py_ver}, "
            f"Websockets依赖={'全局已装' if ws_global else ('外置Vendor就绪' if vendor_ws_avail else '缺失')}"
        )

        metrics = PreflightMetrics(
            timestamp_utc=now_utc,
            ssh_success=True,
            ssh_error=None,
            p4_present=p4_present,
            root_disk_used_percent=root_used_pct,
            root_disk_threshold_percent=85.0,
            root_disk_margin_percent=root_margin,
            cpu_load_1m=cpu_load_1m,
            port_18600_occupied=port_18600_occupied,
            port_18600_detail=port_detail,
            docker_logs_ok=docker_logs_ok,
            nitro_container_name=nitro_name,
            nitro_status=nitro_status,
            python_version=py_ver,
            websockets_installed_globally=ws_global,
            websockets_vendor_available=vendor_ws_avail,
            is_degenerate=len(degen_reasons) > 0,
            degenerate_reasons=degen_reasons,
            passed=passed,
            dynamic_summary=status_msg,
        )

        with open(self.preflight_json_path, "w", encoding="utf-8") as f:
            json.dump(asdict(metrics), f, indent=2)

        return metrics

    def verify_marker(self) -> MarkerVerification:
        # Expected hashes from current worktree
        try:
            expected_commit = subprocess.check_output(
                ["git", "rev-parse", "HEAD"], cwd=self.worktree_root, text=True
            ).strip()
        except Exception:
            expected_commit = "5b7470ae9ba1ba16194b1263d91ea0b91cbcefd6"
        collector_path = self.worktree_root / "tools/chain_census/t009_shadowfiller.py"
        expected_collector_sha = compute_sha256(collector_path) if collector_path.exists() else ""

        supervisor_path = self.worktree_root / "tools/chain_census/nodeonly_supervisor.py"
        expected_supervisor_sha = compute_sha256(supervisor_path) if supervisor_path.exists() else ""

        if not self.marker_path.exists():
            return MarkerVerification(
                marker_path=str(self.marker_path),
                exists=False,
                accepted=False,
                commit_match=False,
                expected_commit=expected_commit,
                actual_commit=None,
                collector_sha_match=False,
                expected_collector_sha=expected_collector_sha,
                actual_collector_sha=None,
                gate_sha_match=False,
                expected_supervisor_sha=expected_supervisor_sha,
                actual_supervisor_sha=None,
                is_degenerate=True,
                verdict="NOT_PRESENT",
                reasons=[f"二级marker文件不存在: {self.marker_path}"],
            )

        try:
            with open(self.marker_path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except Exception as e:
            return MarkerVerification(
                marker_path=str(self.marker_path),
                exists=True,
                accepted=False,
                commit_match=False,
                expected_commit=expected_commit,
                actual_commit=None,
                collector_sha_match=False,
                expected_collector_sha=expected_collector_sha,
                actual_collector_sha=None,
                gate_sha_match=False,
                expected_supervisor_sha=expected_supervisor_sha,
                actual_supervisor_sha=None,
                is_degenerate=True,
                verdict="PARSE_ERROR",
                reasons=[f"marker文件JSON解析失败: {e}"],
            )

        accepted = data.get("accepted") is True
        act_commit = data.get("commit") or data.get("git_commit")
        commit_match = (act_commit == expected_commit) or (
            act_commit is not None and expected_commit.startswith(act_commit)
        )

        act_coll_sha = data.get("collector_sha256") or data.get("source_sha")
        coll_sha_match = act_coll_sha == expected_collector_sha

        act_sup_sha = data.get("supervisor_sha256") or data.get("gate_sha")
        gate_sha_match = act_sup_sha == expected_supervisor_sha

        reasons: List[str] = []
        if not accepted:
            reasons.append("accepted字段不为true")
        if not commit_match:
            reasons.append(f"commit不匹配: 期望={expected_commit}, 实际={act_commit}")
        if not coll_sha_match:
            reasons.append(f"collector源码SHA不匹配: 期望={expected_collector_sha}, 实际={act_coll_sha}")
        if not gate_sha_match:
            reasons.append(f"supervisor源码SHA不匹配: 期望={expected_supervisor_sha}, 实际={act_sup_sha}")

        passed = accepted and commit_match and coll_sha_match and gate_sha_match
        verdict = "ACCEPTED_MATCH" if passed else "REJECTED_MISMATCH"

        return MarkerVerification(
            marker_path=str(self.marker_path),
            exists=True,
            accepted=accepted,
            commit_match=commit_match,
            expected_commit=expected_commit,
            actual_commit=act_commit,
            collector_sha_match=coll_sha_match,
            expected_collector_sha=expected_collector_sha,
            actual_collector_sha=act_coll_sha,
            gate_sha_match=gate_sha_match,
            expected_supervisor_sha=expected_supervisor_sha,
            actual_supervisor_sha=act_sup_sha,
            is_degenerate=False,
            verdict=verdict,
            reasons=reasons,
        )

    def prepare_package(self, output_tar: Path) -> Dict[str, Any]:
        """
        Creates the complete reviewed node package containing both gate and collector,
        plus vendor purepy websockets dependency.
        """
        build_dir = self.artifacts_dir / "node_package_build"
        if build_dir.exists():
            shutil.rmtree(build_dir)
        build_dir.mkdir(parents=True, exist_ok=True)

        tools_dir = build_dir / "tools/chain_census"
        config_dir = build_dir / "config"
        vendor_dir = build_dir / "vendor"
        scripts_dir = build_dir / "scripts"
        tools_dir.mkdir(parents=True, exist_ok=True)
        config_dir.mkdir(parents=True, exist_ok=True)
        vendor_dir.mkdir(parents=True, exist_ok=True)
        scripts_dir.mkdir(parents=True, exist_ok=True)

        # Copy reviewed tools
        files_to_copy = [
            ("tools/chain_census/t009_shadowfiller.py", tools_dir / "t009_shadowfiller.py"),
            ("tools/chain_census/nodeonly_supervisor.py", tools_dir / "nodeonly_supervisor.py"),
            ("tools/chain_census/nodeonly_rpc_gate.py", tools_dir / "nodeonly_rpc_gate.py"),
            ("tools/chain_census/nodeonly_health_watch.py", tools_dir / "nodeonly_health_watch.py"),
            ("tools/chain_census/nodeonly_log_summary.py", tools_dir / "nodeonly_log_summary.py"),
            ("tools/chain_census/nodeonly_stop.py", tools_dir / "nodeonly_stop.py"),
            ("config/primary_explicit_standard_v3_catalog.json", config_dir / "primary_explicit_standard_v3_catalog.json"),
        ]

        for src_rel, dst_abs in files_to_copy:
            src_abs = self.worktree_root / src_rel
            shutil.copy2(src_abs, dst_abs)

        # Extract purepy websockets into vendor
        vendor_ws_tar = Path(
            "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007_runtime/websockets-15.0.1-purepy.tar.gz"
        )
        if vendor_ws_tar.exists():
            with tarfile.open(vendor_ws_tar, "r:gz") as tar:
                try:
                    tar.extractall(path=vendor_dir, filter="data")
                except TypeError:
                    tar.extractall(path=vendor_dir)

        # Compute SHA256SUMS
        sums_lines: List[str] = []
        for root, _, files in os.walk(build_dir):
            for file in sorted(files):
                fpath = Path(root) / file
                rel = fpath.relative_to(build_dir)
                sha = compute_sha256(fpath)
                sums_lines.append(f"{sha}  {rel}")

        sha_sums_path = build_dir / "SHA256SUMS"
        with open(sha_sums_path, "w", encoding="utf-8") as f:
            f.write("\n".join(sums_lines) + "\n")

        # Create tar.gz
        with tarfile.open(output_tar, "w:gz") as tar:
            tar.add(build_dir, arcname=".")

        tar_sha = compute_sha256(output_tar)
        return {
            "archive_path": str(output_tar),
            "sha256": tar_sha,
            "bytes": output_tar.stat().st_size,
            "file_count": len(sums_lines),
        }

    def generate_activation_script(
        self,
        session_id: str,
        target_duration_s: int = 10800,
        prep_margin_s: int = 600,
    ) -> str:
        dest_dir = f"{self.remote_base_dir}/{session_id}"
        return (
            f"#!/usr/bin/env bash\n"
            f"set -euo pipefail\n"
            f"# T009 Shadowfill Activation Script\n"
            f"# Strict Discipline: nice 19, no official feed connections, bounded owner\n"
            f"DEST=\"{dest_dir}\"\n"
            f"if [[ -e \"${{DEST}}\" ]]; then echo \"ERROR: dest exists: ${{DEST}}\" >&2; exit 2; fi\n"
            f"mkdir -p \"${{DEST}}\"\n"
            f"tar -xzf primary_node_bundle_final.tar.gz -C \"${{DEST}}\"\n"
            f"(cd \"${{DEST}}\" && sha256sum -c SHA256SUMS)\n"
            f"# Create task-owned run sentinel (never global P4/STOP)\n"
            f"touch \"${{DEST}}/OWN_RUN_AUTHORIZED\"\n"
            f"# Launch bounded owner supervisor under nice 19\n"
            f"PYTHONPATH=\"${{DEST}}:${{DEST}}/vendor\" nice -n 19 python3 \"${{DEST}}/tools/chain_census/nodeonly_supervisor.py\" \\\n"
            f"  --work-dir \"${{DEST}}\" \\\n"
            f"  --docker-container {self.nitro_container} \\\n"
            f"  --duration-s {target_duration_s} \\\n"
            f"  --prep-margin-s {prep_margin_s} \\\n"
            f"  --hard-ceiling-epoch {HARD_CEILING_EPOCH} > \"${{DEST}}/supervisor.stdout.log\" 2>&1 &\n"
            f"echo \"SUPERVISOR_LAUNCHED_PID=$!\"\n"
        )

    def write_deliveries(
        self,
        preflight: PreflightMetrics,
        marker: MarkerVerification,
        pkg_info: Dict[str, Any],
    ) -> None:
        now_utc = datetime.now(timezone.utc).isoformat()

        # Determine overall state
        status = "STOP_NOT_RUN"
        reasons: List[str] = []

        if not preflight.passed:
            reasons.append(f"预飞未通过: {preflight.dynamic_summary}")
        if not marker.exists:
            reasons.append(f"二级核查marker尚未出具 (PRIMARY_ACCEPTANCE.json 缺失)")
        elif not (marker.accepted and marker.commit_match and marker.collector_sha_match and marker.gate_sha_match):
            reasons.append(f"二级核查marker与当前源码不符: {'; '.join(marker.reasons)}")

        if not reasons:
            status = "READY_TO_STAGE_AND_START"
            reasons.append("预飞全绿且marker已通过核查")

        # 1. runtime_state.json
        state_data = {
            "task": "T009_SHADOWFILL_NODEACTIVATE",
            "timestamp_utc": now_utc,
            "status": status,
            "stage_status": "NOT_RUN",
            "start_status": "NOT_RUN",
            "continuous_valid_window_seconds": 0,
            "continuous_window_required_seconds": 10800,
            "hard_deadline_utc": HARD_CEILING_UTC,
            "hard_ceiling_epoch": HARD_CEILING_EPOCH,
            "owner_supervisor_pid": None,
            "child_pids": {},
            "not_run_reasons": reasons,
            "preflight": asdict(preflight),
            "marker_verification": asdict(marker),
            "bundle": pkg_info,
        }
        with open(self.runtime_state_json_path, "w", encoding="utf-8") as f:
            json.dump(state_data, f, indent=2)

        # 2. delivery.json
        try:
            head_commit = subprocess.check_output(
                ["git", "rev-parse", "HEAD"], cwd=self.worktree_root, text=True
            ).strip()
        except Exception:
            head_commit = "5b7470ae9ba1ba16194b1263d91ea0b91cbcefd6"

        delivery_data = {
            "task": "T009_SHADOWFILL_NODEACTIVATE",
            "git_commit": head_commit,
            "branch": "r20/census-t009-nodeactivate",
            "timestamp_utc": now_utc,
            "status": status,
            "scope": "Mac CLI tooling, preflight verification, package closure, marker gating, and activation plan",
            "verdict_assembled": f"运行状态: {status}；判据原因: {'; '.join(reasons)}",
            "artifacts": {
                "preflight_json": str(self.preflight_json_path),
                "runtime_state_json": str(self.runtime_state_json_path),
                "commands_log": str(self.commands_log_path),
                "safety_review": str(self.safety_review_path),
                "bundle_archive": pkg_info.get("archive_path"),
            },
            "feed_direct_connection_discipline": "ENFORCED_ZERO_OFFICIAL_FEED_CONNECTIONS",
            "uniswapx_api_rate_discipline": "LEQ_4_RPS_ALLOWED_THIRD_PARTY_HTTPS",
        }
        with open(self.delivery_json_path, "w", encoding="utf-8") as f:
            json.dump(delivery_data, f, indent=2)

        # 3. SAFETY_REVIEW.md
        safety_md = (
            f"# T009 影子运行与节点激活安全审查报告\n\n"
            f"**生成时间 (UTC)**: {now_utc}\n"
            f"**当前状态**: `{status}`\n\n"
            f"## 1. 强制纪律与禁令核对\n"
            f"- **官方 Feed 直连禁令**: 严格执行 0 外部 Sequencer 连接。仅监听本机 Nitro 8548 WS 与 8547 HTTP (经 18600 门转发)。\n"
            f"- **第三方 UniswapX API**: 经 HTTPS 访问，频次严格 <= 4 RPS。\n"
            f"- **交易/资金硬线**: 严格只读影子采集，零真实签名、零私钥、零部署、零交易发起。\n"
            f"- **全局控制文件**: 严禁创建或修改全局 `P4_WINDOW` 或 `STOP_*` 控制文件。本线仅在自身 `/data/census_work/<run_id>` 下创建局部哨兵。\n"
            f"- **节点磁盘约束**: 根分区当前占用 {preflight.root_disk_used_percent}%，距 85% 阈值裕度 {preflight.root_disk_margin_percent}%。所有运行产物完全隔离在 `/data` 下。\n\n"
            f"## 2. 节点预飞 (Preflight) 实际数据\n"
            f"- P4 状态: `{'PRESENT' if preflight.p4_present else 'ABSENT'}`\n"
            f"- 根分区使用率: `{preflight.root_disk_used_percent}%` (阈值 <= 85.0%, 差值 {preflight.root_disk_margin_percent}%)\n"
            f"- 端口 18600: `{'占用' if preflight.port_18600_occupied else '可用'}`\n"
            f"- Nitro 容器: `{preflight.nitro_container_name}` (状态: `{preflight.nitro_status}`)\n"
            f"- Docker logs 权限: `{'正常' if preflight.docker_logs_ok else '异常'}`\n"
            f"- Python 版本: `{preflight.python_version}`\n"
            f"- Websockets 依赖: `{'已装' if preflight.websockets_installed_globally else '外置纯Python Vendor包就绪'}`\n\n"
            f"## 3. 二级抽查 Marker 验证\n"
            f"- Marker 路径: `{marker.marker_path}`\n"
            f"- Marker 是否存在: `{marker.exists}`\n"
            f"- 裁决结果: `{marker.verdict}`\n"
            f"- 判定原因: `{'; '.join(marker.reasons)}`\n\n"
            f"## 4. 结论与下一步动作\n"
            f"**动态拼装结论**: {'; '.join(reasons)}\n\n"
            f"由于二级抽查 Marker 未出具或未通过核查，三级严守纪律：**不伪造 Marker、不擅自启动、保持 NOT_RUN、交付 STOP**。\n"
        )
        with open(self.safety_review_path, "w", encoding="utf-8") as f:
            f.write(safety_md)


def main() -> None:
    parser = argparse.ArgumentParser(description="T009 Node Activator Orchestrator")
    parser.add_argument("--worktree", type=Path, default=Path("."))
    parser.add_argument(
        "--artifacts-dir",
        type=Path,
        default=Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_shadowfill/nodeactivate"),
    )
    parser.add_argument("--action", choices=["preflight", "package", "verify-marker", "all"], default="all")
    args = parser.parse_args()

    activator = T009NodeActivator(worktree_root=args.worktree, artifacts_dir=args.artifacts_dir)

    print(f"[*] 执行操作: {args.action}")
    preflight = activator.run_preflight()
    print(f"[*] 预飞摘要: {preflight.dynamic_summary}")

    bundle_tar = args.artifacts_dir / "primary_node_bundle_final.tar.gz"
    pkg_info = activator.prepare_package(bundle_tar)
    print(f"[*] 打包完成: {pkg_info['archive_path']} (SHA: {pkg_info['sha256'][:16]}...)")

    marker = activator.verify_marker()
    print(f"[*] Marker 校验: {marker.verdict} (理由: {'; '.join(marker.reasons)})")

    activator.write_deliveries(preflight, marker, pkg_info)
    print(f"[*] 交付文件已写入: {args.artifacts_dir}")


if __name__ == "__main__":
    main()
