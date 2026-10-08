#!/usr/bin/env python3
"""
tools/shadow/w3leg_segment_collector.py -- T010W-G2 单 8548WS 诊断采集分段运行器 (防覆写 / O_EXCL / 统一 Mono Epoch)
"""
from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import os
import signal
import subprocess
import sys
import time
import uuid
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Dict, Optional, Set, Tuple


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
    if not directives_file.exists():
        return {}
    res = {}
    for line in directives_file.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if ":" in line and not line.startswith("#"):
            k, v = line.split(":", 1)
            res[k.strip()] = v.strip().strip('"').strip("'")
    return res


def check_directives_stop(directives: Dict[str, str]) -> Tuple[bool, str]:
    if directives.get("STOP_NOW") in ("1", "true", "True"):
        return True, "STOP_NOW_REQUESTED_BY_PARENT"
    if directives.get("STOP_FOR_P4") in ("1", "true", "True"):
        return True, "STOP_FOR_P4_REQUESTED_BY_PARENT"
    if directives.get("USER_YIELD") in ("1", "true", "True"):
        return True, "USER_YIELD_REQUESTED_BY_PARENT"
    return False, ""


def run_segment_collection(
    base_artifact_dir: Path,
    max_duration_s: float = 600.0,
    ssh_host: str = "ubuntu@18.191.158.48",
    ssh_key: str = "/Users/bendu/.ssh/aws-rh.pem",
    remote_python: str = "/home/ubuntu/hotpath/fpvenv/bin/python3",
    remote_whitelist_path: str = "/data/t025_shadow_v1_inputs/pool_whitelist.json",
    adapter_script_path: Optional[Path] = None,
    mock_mode: bool = False,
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
    heartbeat_file = seg_dir / "HEARTBEAT.jsonl"
    stopped_file = seg_dir / "node_shadow.stopped.json"
    directives_file = base_artifact_dir / "PARENT_DIRECTIVES_CN.md"

    # 4. 写入 READY 标记与命令日志（O_EXCL）
    cmd_str = (
        f"ssh -i {ssh_key} {ssh_host} nice -n 19 {remote_python} -u - "
        f"--mode live_ws --ws-url ws://127.0.0.1:8548 "
        f"--pool-whitelist-file {remote_whitelist_path} "
        f"--max-duration-s 1800 --stream-stdout"
    )
    with ExclusiveFileOpener.open_exclusive_writer(command_log_file) as f_cmd:
        f_cmd.write(f"{cmd_str}\nstart_utc={wall_start_utc}\nmono_start_ns={mono_start_ns}\n")

    # 5. 检查指令文件是否已要求停止
    initial_directives = read_directives(directives_file)
    should_stop, stop_reason = check_directives_stop(initial_directives)
    if should_stop:
        stopped_record = {
            "segment_id": segment_id,
            "stopped_at_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            "wall_start_ns": wall_start_ns,
            "mono_start_ns": mono_start_ns,
            "mono_end_ns": time.monotonic_ns(),
            "pid": None,
            "duration_s": (time.monotonic_ns() - mono_start_ns) / 1e9,
            "action": f"STOPPED_BEFORE_START: {stop_reason}",
            "exit_code": 0,
            "frames_received": 0,
            "canonical_heads": 0,
            "filtered_logs": 0,
            "touched_pools_count": 0,
            "audit": "O_EXCL_SAFE_INITIALIZED_NO_OVERWRITE"
        }
        with ExclusiveFileOpener.open_exclusive_writer(stopped_file) as f_stop:
            json.dump(stopped_record, f_stop, indent=2)
        return stopped_record

    # 6. 打开输出管道并启动子进程
    stdout_fp = ExclusiveFileOpener.open_exclusive_binary_writer(stream_file)
    stderr_fp = ExclusiveFileOpener.open_exclusive_binary_writer(stderr_file)
    hb_fp = ExclusiveFileOpener.open_exclusive_writer(heartbeat_file)

    adapter_code_bytes = adapter_script_path.read_bytes()
    v2_projection_file = Path(__file__).resolve().parent.parent.parent / "config" / "v2_38_pools_projection.json"
    if v2_projection_file.exists():
        v2_38_pools = json.loads(v2_projection_file.read_text())
    else:
        v2_38_pools = []

    bootstrap_code = f"""import sys, os, json, hashlib

whitelist_path = {json.dumps(remote_whitelist_path)}
expected_sha = "73ac9f5ce3550e8bd3a6d0a7b65bd99bdb037211dd53d99298c35c59db9d0308"
with open(whitelist_path, "rb") as f:
    raw_bytes = f.read()
actual_sha = hashlib.sha256(raw_bytes).hexdigest()
if actual_sha != expected_sha:
    sys.stderr.write(f"SECURITY_VIOLATION: WHITELIST_SHA_MISMATCH: got {{actual_sha}}\\n")
    sys.exit(86)

v2_pools = {json.dumps(v2_38_pools)}
sys.argv = [
    "w3leg_node_adapter.py",
    "--mode", "live_ws",
    "--ws-url", "ws://127.0.0.1:8548",
    "--pool-whitelist-file", whitelist_path,
    "--max-duration-s", "1800",
    "--stream-stdout"
]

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
        f"nice -n 19 {remote_python} -u -"
    ]

    if mock_mode:
        # Mock mode for deterministic tests
        ssh_argv = [sys.executable, str(adapter_script_path), "--mode", "fixture", "--max-blocks", "5"]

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

    # 7. 监护循环
    deadline_mono = mono_start_ns + int(max_duration_s * 1e9)
    termination_reason = "MAX_DURATION_REACHED"
    exit_code = 0

    try:
        while time.monotonic_ns() < deadline_mono:
            ret = proc.poll()
            if ret is not None:
                termination_reason = f"PROCESS_EXITED_{ret}"
                exit_code = ret
                break

            cur_mono_ns = time.monotonic_ns()
            cur_wall_ns = time.time_ns()

            # 写入心跳记录
            hb_entry = {
                "type": "HEARTBEAT",
                "segment_id": segment_id,
                "mono_ns": cur_mono_ns,
                "wall_ns": cur_wall_ns,
                "elapsed_s": (cur_mono_ns - mono_start_ns) / 1e9,
                "pid_alive": True,
            }
            hb_fp.write(json.dumps(hb_entry) + "\n")
            hb_fp.flush()

            # 检查指令文件
            directives = read_directives(directives_file)
            stop_req, req_reason = check_directives_stop(directives)
            if stop_req:
                termination_reason = req_reason
                proc.send_signal(signal.SIGTERM)
                try:
                    proc.wait(timeout=10.0)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
                exit_code = proc.returncode or 0
                break

            time.sleep(1.0)
        else:
            proc.send_signal(signal.SIGTERM)
            try:
                proc.wait(timeout=10.0)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
            exit_code = proc.returncode or 0

    except KeyboardInterrupt:
        termination_reason = "KEYBOARD_INTERRUPT"
        proc.send_signal(signal.SIGTERM)
        try:
            proc.wait(timeout=5.0)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
        exit_code = proc.returncode or 0

    finally:
        stdout_fp.close()
        stderr_fp.close()
        hb_fp.close()

    mono_end_ns = time.monotonic_ns()
    duration_s = (mono_end_ns - mono_start_ns) / 1e9

    # 8. 统计分析
    canonical_heads_count = 0
    filtered_logs_count = 0
    touched_addresses: Set[str] = set()
    frames_count = 0

    if stream_file.exists():
        with open(stream_file, "r", encoding="utf-8", errors="replace") as sf:
            for line in sf:
                line = line.strip()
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
                except Exception:
                    pass

    stopped_record = {
        "segment_id": segment_id,
        "segment_dir": str(seg_dir),
        "stopped_at_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "wall_start_ns": wall_start_ns,
        "mono_start_ns": mono_start_ns,
        "mono_end_ns": mono_end_ns,
        "duration_s": duration_s,
        "pid": launcher_pid,
        "action": termination_reason,
        "exit_code": exit_code,
        "frames_received": frames_count,
        "canonical_heads": canonical_heads_count,
        "filtered_logs": filtered_logs_count,
        "touched_pools_count": len(touched_addresses),
        "touched_pools": sorted(list(touched_addresses)),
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
    args = parser.parse_args(argv)

    rec = run_segment_collection(
        base_artifact_dir=args.artifact_dir,
        max_duration_s=args.max_duration_s,
        ssh_host=args.ssh_host,
        ssh_key=args.ssh_key,
    )
    print(f"[Segment] Finished {rec['segment_id']}: frames={rec['frames_received']}, reason={rec['action']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
