#!/usr/bin/env python3
"""
tools/shadow/w3leg_segment_collector.py -- T010W-G2 单 8548WS 诊断采集分段运行器 (防覆写 / O_EXCL / 统一 Mono Epoch)
"""
from __future__ import annotations

import argparse
import fcntl
import datetime
import hashlib
import json
import os
import re
import shlex
import signal
import subprocess
import sys
import time
import uuid
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Dict, Optional, Set, Tuple

DEFAULT_CONTROL_FILE = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/feed/T010W-logs/g2-window-runtime/PARENT_DIRECTIVES_CN.md")
DEFAULT_LOCK_FILE = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/feed/T010W-logs/g2-window-runtime/collector.lock")
DIRECTIVE_KEYS = ("STOP_NOW", "STOP_FOR_P4", "USER_YIELD")
SEGMENT_TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{1,128}$")


@dataclass
class SegmentMetadata:
    segment_id: str
    segment_dir: str
    wall_start_utc: str
    wall_start_ns: int
    mono_start_ns: int
    ssh_host: str
    rpc_ws: str
    nice_level: int
    source_commit: str


class ExclusiveFileOpener:
    """以 O_CREAT | O_EXCL 方式独占创建文件，杜绝任何覆写可能"""
    @staticmethod
    def open_exclusive_writer(path: Path):
        fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
        return os.fdopen(fd, "w", encoding="utf-8")

    @staticmethod
    def open_exclusive_binary_writer(path: Path):
        fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
        return os.fdopen(fd, "wb", buffering=0)


class SegmentSafetyError(RuntimeError):
    pass


def read_directives(directives_file: Path) -> Dict[str, str]:
    try:
        lines = directives_file.read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        raise SegmentSafetyError(f"CONTROL_FILE_UNREADABLE: {directives_file}: {exc}") from exc
    res: Dict[str, str] = {}
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#") or ":" not in line:
            continue
        k, v = line.split(":", 1)
        k = k.strip()
        if k not in DIRECTIVE_KEYS:
            continue
        if k in res:
            raise SegmentSafetyError(f"CONTROL_DIRECTIVE_DUPLICATE: {k}")
        v = v.strip().strip('"').strip("'")
        if v not in ("0", "1", "true", "True", "false", "False"):
            raise SegmentSafetyError(f"CONTROL_DIRECTIVE_AMBIGUOUS: {k}={v!r}")
        res[k] = v
    missing = [k for k in DIRECTIVE_KEYS if k not in res]
    if missing:
        raise SegmentSafetyError(f"CONTROL_DIRECTIVE_MISSING: {','.join(missing)}")
    return res


def check_directives_stop(directives: Dict[str, str]) -> Tuple[bool, str]:
    if directives.get("STOP_NOW") in ("1", "true", "True"):
        return True, "STOP_NOW_REQUESTED_BY_PARENT"
    if directives.get("STOP_FOR_P4") in ("1", "true", "True"):
        return True, "STOP_FOR_P4_REQUESTED_BY_PARENT"
    if directives.get("USER_YIELD") in ("1", "true", "True"):
        return True, "USER_YIELD_REQUESTED_BY_PARENT"
    return False, ""


def remote_identity_check_code() -> str:
    """Remote Python prelude: match PID, proc starttime, UID, and inherited token."""
    return (
        "import os,sys; p=int(sys.argv[1]); s=sys.argv[2]; u=int(sys.argv[3]); t=sys.argv[4]; "
        "root=sys.argv[5]; st=open(f'{root}/{p}/stat').read(); actual=st[st.rfind(')')+2:].split()[19]; "
        "uid=int(next(x.split()[1] for x in open(f'{root}/{p}/status') if x.startswith('Uid:'))); "
        "env=open(f'{root}/{p}/environ','rb').read().split(b'\\0'); "
        "ok=(actual==s and uid==u and b'W3LEG_SEGMENT_TOKEN='+t.encode() in env); "
        "print('IDENTITY_MATCH' if ok else 'IDENTITY_MISMATCH')"
    )


def remote_process_absence_verified(returncode: int, stdout: str, stderr: str) -> bool:
    """Only a remote /proc FileNotFoundError proves exit; ALIVE/SSH errors do not."""
    return returncode != 0 and "FileNotFoundError" in stderr and "/proc/" in stderr and "ALIVE" not in stdout


def remote_launch_command(remote_python: str, segment_token: str) -> str:
    """Place the token in execve's initial environment for reliable /proc lookup."""
    if not SEGMENT_TOKEN_RE.fullmatch(segment_token):
        raise SegmentSafetyError("SEGMENT_TOKEN_INVALID")
    return f"env W3LEG_SEGMENT_TOKEN={segment_token} nice -n 19 {shlex.quote(remote_python)} -u -"


def build_g2_module_prelude(builder_source: str, diagnostic_source: str, runtime_hex: str) -> str:
    """Create the self-contained remote module bootstrap used by stdin Python."""
    return f'''import types, sys
g2_builder_mod = types.ModuleType("w3leg_g2_candidate_builder")
g2_builder_mod.__file__ = "w3leg_g2_candidate_builder.py"
g2_builder_mod.G2_RUNTIME_HEX = {json.dumps(runtime_hex)}
sys.modules["w3leg_g2_candidate_builder"] = g2_builder_mod
exec(compile({repr(builder_source)}, "w3leg_g2_candidate_builder.py", "exec"), g2_builder_mod.__dict__)
g2_diag_mod = types.ModuleType("w3leg_g2_diagnostic")
g2_diag_mod.__file__ = "w3leg_g2_diagnostic.py"
sys.modules["w3leg_g2_diagnostic"] = g2_diag_mod
exec(compile({repr(diagnostic_source)}, "w3leg_g2_diagnostic.py", "exec"), g2_diag_mod.__dict__)
'''


def run_segment_collection(
    base_artifact_dir: Path,
    max_duration_s: float = 600.0,
    ssh_host: str = "ubuntu@18.191.158.48",
    ssh_key: str = "/Users/bendu/.ssh/aws-rh.pem",
    remote_python: str = "/home/ubuntu/hotpath/fpvenv/bin/python3",
    remote_whitelist_path: str = "/data/t025_shadow_v1_inputs/pool_whitelist.json",
    adapter_script_path: Optional[Path] = None,
    mock_mode: bool = False,
    control_file: Path = DEFAULT_CONTROL_FILE,
    lock_file: Path = DEFAULT_LOCK_FILE,
    g2_diagnostic_compare: bool = False,
    max_head_lag_s: float = 2.0,
    continuous_mismatch_s: float = 30.0,
) -> Dict[str, Any]:
    if not (0 < max_head_lag_s < float("inf") and 0 < continuous_mismatch_s < float("inf")):
        raise SegmentSafetyError("HEALTH_GUARDRAIL_THRESHOLDS_MUST_BE_POSITIVE_FINITE")
    if g2_diagnostic_compare and max_duration_s < 1850:
        raise SegmentSafetyError("G2_DIAGNOSTIC_REQUIRES_1850S_OUTER_BUDGET")
    # Control is pinned independently of the output root; flock spans a full run.
    read_directives(control_file)
    lock_file.parent.mkdir(parents=True, exist_ok=True)
    lock_fd = os.open(str(lock_file), os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError as exc:
        os.close(lock_fd)
        raise SegmentSafetyError(f"COLLECTOR_ALREADY_RUNNING: {lock_file}") from exc
    try:
        return _run_segment_collection_locked(
            base_artifact_dir, max_duration_s, ssh_host, ssh_key, remote_python,
            remote_whitelist_path, adapter_script_path, mock_mode, control_file,
            g2_diagnostic_compare, max_head_lag_s, continuous_mismatch_s,
        )
    finally:
        fcntl.flock(lock_fd, fcntl.LOCK_UN)
        os.close(lock_fd)


def _run_segment_collection_locked(
    base_artifact_dir: Path,
    max_duration_s: float,
    ssh_host: str,
    ssh_key: str,
    remote_python: str,
    remote_whitelist_path: str,
    adapter_script_path: Optional[Path],
    mock_mode: bool,
    control_file: Path,
    g2_diagnostic_compare: bool = False,
    max_head_lag_s: float = 2.0,
    continuous_mismatch_s: float = 30.0,
) -> Dict[str, Any]:
    if adapter_script_path is None:
        adapter_script_path = Path(__file__).resolve().parent / "w3leg_node_adapter.py"

    segments_root = base_artifact_dir / "segments"
    segments_root.mkdir(parents=True, exist_ok=True)

    timestamp_str = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    unique_suffix = uuid.uuid4().hex[:12]
    segment_id = f"seg_{timestamp_str}_{unique_suffix}"
    seg_dir = segments_root / segment_id

    # 1. 严格使用 exist_ok=False 独占创建分段目录
    try:
        os.makedirs(seg_dir, exist_ok=False)
    except FileExistsError as e:
        raise SegmentSafetyError(f"SEGMENT_DIR_COLLISION: {seg_dir} already exists") from e

    # 2. 初始化单调时钟与绝对时钟 epoch
    wall_start_ns = time.time_ns()
    mono_start_ns = time.monotonic_ns()
    wall_start_utc = datetime.datetime.now(datetime.timezone.utc).isoformat()

    # 3. 准备独占文件路径
    identity_file = seg_dir / "node_shadow.identity.json"
    pid_file = seg_dir / "node_shadow.pid"
    command_log_file = seg_dir / "raw_stream.command.log"
    stream_file = seg_dir / "raw_stream.jsonl"
    stderr_file = seg_dir / "raw_stream.stderr.log"
    stopped_file = seg_dir / "node_shadow.stopped.json"
    remote_pid_file = seg_dir / "remote_node.pid"
    kill_proof_file = seg_dir / "remote_kill.proof.json"
    directives_file = control_file

    clock_epoch_id = f"epoch_{wall_start_ns}_{unique_suffix}"

    # 4. 写入命令日志（O_EXCL）
    g2_flag = " --g2-diagnostic-compare" if g2_diagnostic_compare else ""
    cmd_str = (
        f"ssh -i {ssh_key} {ssh_host} nice -n 19 {remote_python} -u - "
        f"--mode live_ws --ws-url ws://127.0.0.1:8548 "
        f"--pool-whitelist-file {remote_whitelist_path} "
        f"--segment-id {segment_id} --clock-epoch-id {clock_epoch_id} "
        f"--max-duration-s {max_duration_s if g2_diagnostic_compare else 1800} "
        f"--max-head-lag-s {max_head_lag_s} --continuous-mismatch-s {continuous_mismatch_s} "
        f"--stream-stdout{g2_flag}"
    )
    with ExclusiveFileOpener.open_exclusive_writer(command_log_file) as f_cmd:
        f_cmd.write(f"{cmd_str}\nstart_utc={wall_start_utc}\nmono_start_ns={mono_start_ns}\n")

    # 5. 检查指令文件是否已要求停止
    initial_directives = read_directives(directives_file)
    should_stop, stop_reason = check_directives_stop(initial_directives)
    if should_stop:
        stopped_record = {
            "segment_id": segment_id,
            "clock_epoch_id": clock_epoch_id,
            "stopped_at_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            "wall_start_ns": wall_start_ns,
            "mono_start_ns": mono_start_ns,
            "mono_end_ns": time.monotonic_ns(),
            "pid": None,
            "remote_pid": None,
            "duration_s": (time.monotonic_ns() - mono_start_ns) / 1e9,
            "action": f"STOPPED_BEFORE_START: {stop_reason}",
            "health_guardrail": {
                "max_head_lag_s": max_head_lag_s,
                "continuous_mismatch_s": continuous_mismatch_s,
            },
            "exit_code": 0,
            "frames_received": 0,
            "canonical_heads": 0,
            "filtered_logs": 0,
            "ready_events": 0,
            "heartbeat_events": 0,
            "end_events": 0,
            "gap_events": 0,
            "touched_pools_count": 0,
            "raw_stream_sha256": hashlib.sha256(b"").hexdigest(),
            "audit": "O_EXCL_SAFE_INITIALIZED_NO_OVERWRITE"
        }
        with ExclusiveFileOpener.open_exclusive_writer(stopped_file) as f_stop:
            json.dump(stopped_record, f_stop, indent=2)
        return stopped_record

    # 6. 打开输出管道并启动子进程
    stdout_fp = ExclusiveFileOpener.open_exclusive_binary_writer(stream_file)
    stderr_fp = ExclusiveFileOpener.open_exclusive_binary_writer(stderr_file)

    adapter_code_bytes = adapter_script_path.read_bytes()
    adapter_dir = adapter_script_path.resolve().parent
    g2_builder_path = adapter_dir / "w3leg_g2_candidate_builder.py"
    g2_diagnostic_path = adapter_dir / "w3leg_g2_diagnostic.py"
    g2_runtime_path = adapter_dir.parent.parent / "config" / "ExactRingSim.runtime.hex"
    try:
        g2_builder_src = g2_builder_path.read_text()
        g2_diagnostic_src = g2_diagnostic_path.read_text()
        g2_runtime_hex = g2_runtime_path.read_text().strip()
    except OSError as exc:
        raise SegmentSafetyError(f"G2_DIAGNOSTIC_SOURCE_MISSING: {exc}") from exc
    g2_runtime_sha = hashlib.sha256(bytes.fromhex(g2_runtime_hex)).hexdigest()
    if g2_runtime_sha != "730dd7f19ab889543c29e6d23f189be85e6bb3f0c7a9ed5f47cbb5a2154fff15":
        raise SegmentSafetyError(f"G2_RUNTIME_SHA256_MISMATCH: {g2_runtime_sha}")
    g2_module_prelude = build_g2_module_prelude(g2_builder_src, g2_diagnostic_src, g2_runtime_hex)
    v2_projection_file = Path(__file__).resolve().parent.parent.parent / "config" / "v2_38_pools_projection.json"
    if not v2_projection_file.exists():
        raise SegmentSafetyError(f"V2_PROJECTION_FILE_MISSING: {v2_projection_file}")
    v2_38_pools = json.loads(v2_projection_file.read_text())
    if len(v2_38_pools) != 38:
        raise SegmentSafetyError(f"V2_PROJECTION_INVALID_COUNT: expected 38, got {len(v2_38_pools)}")

    bootstrap_code = f"""import sys, os, json, hashlib

# 立即宣告远端真实 PID 并由控制器捕获
remote_pid = os.getpid()
segment_token = {json.dumps(segment_id)}
stat = open(f"/proc/{{remote_pid}}/stat", "r").read()
proc_starttime = stat[stat.rfind(")") + 2:].split()[19]
remote_uid = os.stat(f"/proc/{{remote_pid}}").st_uid
sys.stderr.write("REMOTE_IDENTITY:" + json.dumps({{"pid": remote_pid, "proc_starttime": proc_starttime, "uid": remote_uid, "segment_token": segment_token}}) + "\\n")
sys.stderr.flush()

whitelist_path = {json.dumps(remote_whitelist_path)}
expected_sha = "73ac9f5ce3550e8bd3a6d0a7b65bd99bdb037211dd53d99298c35c59db9d0308"
try:
    with open(whitelist_path, "rb") as f:
        raw_bytes = f.read()
except Exception as e:
    sys.stderr.write(f"SECURITY_VIOLATION: WHITELIST_READ_FAILED: {{e}}\\n")
    sys.exit(86)

actual_sha = hashlib.sha256(raw_bytes).hexdigest()
if actual_sha != expected_sha:
    sys.stderr.write(f"SECURITY_VIOLATION: WHITELIST_SHA_MISMATCH: got {{actual_sha}}\\n")
    sys.exit(86)

# 严格投影标准 V2 38 池
v2_pools = {json.dumps(v2_38_pools)}
full_wl = set(json.loads(raw_bytes.decode('utf-8')))
if not all(p in full_wl for p in v2_pools):
    sys.stderr.write("SECURITY_VIOLATION: PROJECTION_NOT_SUBSET_OF_FORMAL_WHITELIST\\n")
    sys.exit(86)

sys.argv = [
    "w3leg_node_adapter.py",
    "--mode", "live_ws",
    "--ws-url", "ws://127.0.0.1:8548",
    "--pool-whitelist-file", whitelist_path,
    "--segment-id", {json.dumps(segment_id)},
    "--clock-epoch-id", {json.dumps(clock_epoch_id)},
    "--max-duration-s", {json.dumps(str(max_duration_s if g2_diagnostic_compare else 1800))},
    "--max-head-lag-s", {json.dumps(str(max_head_lag_s))},
    "--continuous-mismatch-s", {json.dumps(str(continuous_mismatch_s))},
    "--stream-stdout"
    {', "--g2-diagnostic-compare"' if g2_diagnostic_compare else ''}
]

{g2_module_prelude}

adapter_src = {repr(adapter_code_bytes.decode('utf-8'))}
code_obj = compile(adapter_src, "w3leg_node_adapter.py", "exec")
mod_ns = {{"__name__": "__main__", "__file__": "w3leg_node_adapter.py", "PROJECTED_V2_38_POOLS": v2_pools}}
exec(code_obj, mod_ns)
"""
    ssh_argv = [
        "ssh",
        "-i", ssh_key,
        "-o", "BatchMode=yes",
        "-o", "ConnectTimeout=10",
        "-o", "StrictHostKeyChecking=accept-new",
        ssh_host,
        remote_launch_command(remote_python, segment_id)
    ]

    if mock_mode:
        # Mock mode for deterministic tests
        ssh_argv = [
            sys.executable, str(adapter_script_path),
            "--mode", "fixture",
            "--mock-disk-pct", "50.0",
            "--mock-nice", "19",
            "--segment-id", segment_id,
            "--clock-epoch-id", clock_epoch_id,
            "--max-blocks", "5"
        ]

    # Re-read the pinned parent control at the final launch boundary.
    launch_directives = read_directives(directives_file)
    launch_stop, launch_reason = check_directives_stop(launch_directives)
    if launch_stop:
        stdout_fp.close()
        stderr_fp.close()
        stopped_record = {
            "segment_id": segment_id,
            "clock_epoch_id": clock_epoch_id,
            "stopped_at_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            "wall_start_ns": wall_start_ns,
            "mono_start_ns": mono_start_ns,
            "mono_end_ns": time.monotonic_ns(),
            "pid": None,
            "remote_pid": None,
            "duration_s": (time.monotonic_ns() - mono_start_ns) / 1e9,
            "action": f"STOPPED_BEFORE_START: {launch_reason}",
            "health_guardrail": {
                "max_head_lag_s": max_head_lag_s,
                "continuous_mismatch_s": continuous_mismatch_s,
            },
            "exit_code": 0,
            "frames_received": 0,
            "canonical_heads": 0,
            "filtered_logs": 0,
            "ready_events": 0,
            "heartbeat_events": 0,
            "end_events": 0,
            "gap_events": 0,
            "touched_pools_count": 0,
            "raw_stream_sha256": hashlib.sha256(b"").hexdigest(),
            "audit": "O_EXCL_SAFE_INITIALIZED_NO_OVERWRITE",
        }
        with ExclusiveFileOpener.open_exclusive_writer(stopped_file) as f_stop:
            json.dump(stopped_record, f_stop, indent=2)
        return stopped_record

    proc = subprocess.Popen(
        ssh_argv,
        stdin=subprocess.PIPE,
        stdout=stdout_fp,
        stderr=stderr_fp,
    )

    if not mock_mode:
        proc.stdin.write(bootstrap_code.encode("utf-8"))
        proc.stdin.flush()
        proc.stdin.close()

    launcher_pid = proc.pid
    with ExclusiveFileOpener.open_exclusive_writer(pid_file) as f_pid:
        f_pid.write(f"{launcher_pid}\n")

    identity_record = {
        "segment_id": segment_id,
        "clock_epoch_id": clock_epoch_id,
        "pid": launcher_pid,
        "user": os.environ.get("USER", "bendu"),
        "created_at_utc": wall_start_utc,
        "wall_start_ns": wall_start_ns,
        "mono_start_ns": mono_start_ns,
        "ssh_host": ssh_host,
        "node_ws_url": "ws://127.0.0.1:8548",
        "command_signature": f"nice -n 19 {remote_python} -u - --mode live_ws",
        "segment_dir": str(seg_dir),
        "stream_file": str(stream_file),
        "stderr_file": str(stderr_file),
        "status": "RUNNING",
        "creation_mode": "O_CREAT_O_EXCL"
    }
    with ExclusiveFileOpener.open_exclusive_writer(identity_file) as f_id:
        json.dump(identity_record, f_id, indent=2)

    # 7. 监护循环与远端 PID 探测
    deadline_mono = mono_start_ns + int(max_duration_s * 1e9)
    termination_reason = "MAX_DURATION_REACHED"
    exit_code = 0
    remote_identity: Optional[Dict[str, Any]] = None

    try:
        while time.monotonic_ns() < deadline_mono:
            ret = proc.poll()
            if ret is not None:
                termination_reason = f"PROCESS_EXITED_{ret}"
                exit_code = ret
                break

            # 尝试从 stderr 读取远端 PID (前几秒)
            if remote_identity is None and not mock_mode and stderr_file.exists():
                try:
                    with open(stderr_file, "r", encoding="utf-8", errors="replace") as ef:
                        for line in ef:
                            if "REMOTE_IDENTITY:" in line:
                                candidate = json.loads(line.split("REMOTE_IDENTITY:", 1)[1].strip())
                                if set(candidate) == {"pid", "proc_starttime", "uid", "segment_token"} and candidate["segment_token"] == segment_id:
                                    remote_identity = candidate
                                    with ExclusiveFileOpener.open_exclusive_writer(remote_pid_file) as f_rpid:
                                        json.dump(candidate, f_rpid)
                                    break
                except Exception:
                    pass

            # 检查指令文件
            directives = read_directives(directives_file)
            stop_req, req_reason = check_directives_stop(directives)
            if stop_req:
                termination_reason = req_reason
                break

            time.sleep(0.25)
        else:
            termination_reason = "MAX_DURATION_REACHED"

    except KeyboardInterrupt:
        termination_reason = "KEYBOARD_INTERRUPT"

    finally:
        # 安全停止远端进程并证明 (杜绝孤儿与假停止)
        stop_req_time_utc = datetime.datetime.now(datetime.timezone.utc).isoformat()
        remote_kill_ok = False
        kill_0_response = "UNCHECKED"
        final_ps_output = ""
        signal_actions = []

        if remote_identity is not None and not mock_mode:
            try:
                q = shlex.quote
                ident = [str(remote_identity[k]) for k in ("pid", "proc_starttime", "uid", "segment_token")]
                check = remote_identity_check_code()

                def remote_action(action: str) -> subprocess.CompletedProcess:
                    code = check + "; " + action
                    remote_cmd = f"python3 -c {q(code)} " + " ".join(q(v) for v in ident + ["/proc"])
                    return subprocess.run(
                        ["ssh", "-i", ssh_key, "-o", "BatchMode=yes", "-o", "ConnectTimeout=5", ssh_host, remote_cmd],
                        timeout=8.0, capture_output=True, text=True, check=False,
                    )

                term = remote_action("os.kill(p,15) if ok else None")
                signal_actions.append({"signal": "SIGTERM", "returncode": term.returncode, "stdout": term.stdout.strip(), "stderr": term.stderr.strip()})
                for _ in range(8):
                    chk = remote_action("print('ALIVE' if ok else 'IDENTITY_MISMATCH')")
                    output = chk.stdout.strip()
                    if remote_process_absence_verified(chk.returncode, chk.stdout, chk.stderr):
                        kill_0_response, remote_kill_ok = "DEAD", True
                        break
                    if "IDENTITY_MISMATCH" in output:
                        kill_0_response = "IDENTITY_MISMATCH_NO_SIGNAL"
                        break
                    time.sleep(0.5)
                if not remote_kill_ok and kill_0_response != "IDENTITY_MISMATCH_NO_SIGNAL":
                    k9 = remote_action("os.kill(p,9) if ok else None")
                    signal_actions.append({"signal": "SIGKILL", "returncode": k9.returncode, "stdout": k9.stdout.strip(), "stderr": k9.stderr.strip()})
                    for _ in range(10):
                        chk = remote_action("print('ALIVE' if ok else 'IDENTITY_MISMATCH')")
                        if remote_process_absence_verified(chk.returncode, chk.stdout, chk.stderr):
                            kill_0_response, remote_kill_ok = "DEAD_AFTER_SIGKILL", True
                            break
                        time.sleep(0.5)
                final_ps_output = remote_action("print('ALIVE' if ok else 'IDENTITY_MISMATCH')").stdout.strip()
            except Exception as e:
                kill_0_response = f"SSH_CHECK_EXCEPTION: {e}"

        # Give the remote adapter time to emit its real STREAM_END before closing SSH.
        if proc.poll() is None:
            proc.send_signal(signal.SIGTERM)
            try:
                proc.wait(timeout=5.0)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
        exit_code = proc.returncode if proc.returncode is not None else 0

        # 写入独占的远端停止证明
        kill_proof_record = {
            "segment_id": segment_id,
            "remote_pid": remote_identity.get("pid") if remote_identity else None,
            "remote_identity": remote_identity,
            "local_ssh_pid": launcher_pid,
            "stop_requested_at_utc": stop_req_time_utc,
            "stop_reason": termination_reason,
            "verified_dead": remote_kill_ok if not mock_mode else True,
            "kill_0_response": kill_0_response if not mock_mode else "DEAD_MOCK",
            "final_ps_output": final_ps_output if not mock_mode else "MOCK_CLEAN",
            "signal_actions": signal_actions,
            "audit": "REMOTE_IDENTITY_CHECKED_AND_EXIT_RECHECKED" if remote_kill_ok else "REMOTE_EXIT_UNVERIFIED"
        }
        with ExclusiveFileOpener.open_exclusive_writer(kill_proof_file) as f_kp:
            json.dump(kill_proof_record, f_kp, indent=2)

        stdout_fp.close()
        stderr_fp.close()

    mono_end_ns = time.monotonic_ns()
    duration_s = (mono_end_ns - mono_start_ns) / 1e9

    # 8. 统计分析与 raw SHA256 闭合计算
    canonical_heads_count = 0
    filtered_logs_count = 0
    ready_count = 0
    heartbeat_count = 0
    end_count = 0
    gap_count = 0
    touched_addresses: Set[str] = set()
    frames_count = 0
    health_guardrail_config: Optional[Dict[str, Any]] = None
    health_transition_count = 0
    last_health_transition: Optional[Dict[str, Any]] = None
    adapter_closeout_reason: Optional[str] = None
    raw_hasher = hashlib.sha256()

    if stream_file.exists():
        with open(stream_file, "rb") as sf:
            for raw_line in sf:
                raw_hasher.update(raw_line)
                line = raw_line.decode("utf-8", errors="replace").strip()
                if not line:
                    continue
                frames_count += 1
                try:
                    obj = json.loads(line)
                    t = obj.get("type")
                    if t == "CANONICAL_HEAD":
                        canonical_heads_count += 1
                    elif t == "FILTERED_LOG":
                        filtered_logs_count += 1
                        addr = obj.get("address")
                        if addr:
                            touched_addresses.add(addr.lower())
                    elif t == "READY":
                        ready_count += 1
                    elif t == "HEARTBEAT":
                        heartbeat_count += 1
                    elif t in ("STREAM_END", "CLOSEOUT_EOF"):
                        end_count += 1
                        if t == "CLOSEOUT_EOF":
                            summary = obj.get("summary", {})
                            adapter_closeout_reason = summary.get("reason")
                    elif t == "GAP":
                        gap_count += 1
                    elif t == "HEALTH_GUARDRAIL_CONFIG":
                        health_guardrail_config = {
                            "max_head_lag_s": obj.get("max_head_lag_s"),
                            "continuous_mismatch_threshold_s": obj.get("continuous_mismatch_threshold_s"),
                            "single_block_action": obj.get("single_block_action"),
                            "continuous_mismatch_action": obj.get("continuous_mismatch_action"),
                            "socket_silence_checked": obj.get("socket_silence_checked"),
                        }
                    elif t == "HEALTH_GUARDRAIL_TRANSITION":
                        health_transition_count += 1
                        last_health_transition = obj
                except Exception:
                    pass

    raw_stream_sha = raw_hasher.hexdigest()

    stopped_record = {
        "segment_id": segment_id,
        "clock_epoch_id": clock_epoch_id,
        "segment_dir": str(seg_dir),
        "stopped_at_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "wall_start_ns": wall_start_ns,
        "mono_start_ns": mono_start_ns,
        "mono_end_ns": mono_end_ns,
        "duration_s": duration_s,
        "pid": launcher_pid,
        "remote_pid": remote_identity.get("pid") if remote_identity else None,
        "action": termination_reason,
        "health_guardrail": {
            "max_head_lag_s": max_head_lag_s,
            "continuous_mismatch_s": continuous_mismatch_s,
            "adapter_config": health_guardrail_config,
            "transition_count": health_transition_count,
            "last_transition": last_health_transition,
            "adapter_closeout_reason": adapter_closeout_reason,
        },
        "exit_code": exit_code,
        "frames_received": frames_count,
        "canonical_heads": canonical_heads_count,
        "filtered_logs": filtered_logs_count,
        "ready_events": ready_count,
        "heartbeat_events": heartbeat_count,
        "end_events": end_count,
        "gap_events": gap_count,
        "touched_pools_count": len(touched_addresses),
        "touched_pools": sorted(list(touched_addresses)),
        "raw_stream_sha256": raw_stream_sha,
        "remote_kill_verified": kill_proof_record["verified_dead"],
        "audit": "O_EXCL_SAFE_FINISHED_NO_OVERWRITE"
    }

    with ExclusiveFileOpener.open_exclusive_writer(stopped_file) as f_stop:
        json.dump(stopped_record, f_stop, indent=2)

    return stopped_record


def main(argv: Optional[list] = None) -> int:
    parser = argparse.ArgumentParser(description="Run non-destructive live WS diagnostic segment")
    parser.add_argument("--artifact-dir", type=Path, required=True, help="Base artifact directory")
    parser.add_argument("--max-duration-s", type=float, default=300.0, help="Max run duration")
    parser.add_argument("--ssh-host", default="ubuntu@18.191.158.48")
    parser.add_argument("--ssh-key", default="/Users/bendu/.ssh/aws-rh.pem")
    parser.add_argument("--control-file", type=Path, default=DEFAULT_CONTROL_FILE, help="Pinned parent control file (absolute path)")
    parser.add_argument("--lock-file", type=Path, default=DEFAULT_LOCK_FILE, help="Persistent cross-segment flock file")
    parser.add_argument("--g2-diagnostic-compare", action="store_true", help="opt-in unsigned G2 diagnostic compare using the existing WS")
    parser.add_argument("--max-head-lag-s", type=float, default=2.0, help="single-head lag drop threshold")
    parser.add_argument("--continuous-mismatch-s", type=float, default=30.0, help="continuous mismatch termination threshold")
    args = parser.parse_args(argv)

    rec = run_segment_collection(
        base_artifact_dir=args.artifact_dir,
        max_duration_s=args.max_duration_s,
        ssh_host=args.ssh_host,
        ssh_key=args.ssh_key,
        control_file=args.control_file,
        lock_file=args.lock_file,
        g2_diagnostic_compare=args.g2_diagnostic_compare,
        max_head_lag_s=args.max_head_lag_s,
        continuous_mismatch_s=args.continuous_mismatch_s,
    )
    print(f"[Segment] Finished {rec['segment_id']}: frames={rec['frames_received']}, reason={rec['action']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
