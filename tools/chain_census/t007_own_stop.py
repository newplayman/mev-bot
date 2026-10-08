#!/usr/bin/env python3
"""T-007 精确会话独立停止工具 (Own Stop Tool)。

严格纪律与红线：
1. 精确进程身份核验：
   - 仅对本会话工作目录下 own_identity.json 中冻结的精确身份发送信号；
   - 严格核验 PID + 启动时刻 (Linux /proc/<pid>/stat starttime_ticks 或 boot_id) + 准确 argv/程序路径/本 run 路径；
   - 未知 / 记录缺失 / 当前命令不符 / PID 复用 / 读取错误，绝对不发信号，准确报告 BLOCKED；
   - 严禁根据全名泛 pkill，不信旧 events 裸数字 PID。
2. TERM 超时后 KILL 前再核身份与存活：
   - 优雅终止若超时，在发送 SIGKILL 前必须再次重新读取与核验进程身份与存活状态；
   - 若超时期间原进程已死且 PID 被操作系统复用，立即拦截 SIGKILL 并报告 BLOCKED_BEFORE_KILL。
3. 停止后严格复核存活状态：
   - 停止后再次复核进程是否确实退出；未退出或仍 alive 绝对不得虚假报告 TERMINATED。
4. 绝对禁止 touch 全局 P4：
   - 全局 P4 是不可逆的只读信号，严禁本任务的任何停止逻辑创建或修改全局 P4 文件。
5. 动态拼装判据：
   - 所有结论句必须由判据变量与数值动态组装，严禁写死结论或形容词；
   - 结论为负是可接受、甚至预期的结果，不要粉饰；
   - 判据退化自检并显式标注 DEGENERATE。
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import signal
import sys
import time
from typing import Any

GLOBAL_P4_PATHS = [
    pathlib.Path("/data/census_work/P4_WINDOW"),
    pathlib.Path("/home/ubuntu/hotpath/P4_WINDOW"),
]


# =========================================================================
# 1. 进程身份读取器 (Reader) 规范与实现
# =========================================================================

class BaseProcessIdentityReader:
    """进程身份读取器基础抽象类。"""

    is_test_reader: bool = False

    def is_alive(self, pid: int) -> bool:
        raise NotImplementedError

    def read_identity(self, pid: int) -> dict[str, Any] | None:
        raise NotImplementedError

    def read_boot_id(self) -> str | None:
        raise NotImplementedError

    def send_signal(self, pid: int, sig: int) -> None:
        raise NotImplementedError

    def capture_identity(
        self,
        pid: int,
        role: str,
        expected_argv: list[str] | None = None,
        cwd: str | None = None,
    ) -> dict[str, Any]:
        raise NotImplementedError


def parse_linux_proc_stat_starttime(stat_text: str) -> int:
    """从 Linux /proc/<pid>/stat 文本中解析 starttime ticks (第 22 字段)。"""
    rparen = stat_text.rfind(")")
    if rparen == -1:
        raise ValueError("INVALID_PROC_STAT: missing closing parenthesis in comm")
    rest = stat_text[rparen + 1:].strip().split()
    # rest[0] 是 state (第 3 字段)
    # 字段 22 对应 rest[22 - 3] = rest[19]
    if len(rest) < 20:
        raise ValueError(f"INVALID_PROC_STAT: insufficient fields ({len(rest)} < 20)")
    return int(rest[19])


def parse_linux_proc_cmdline(raw_bytes: bytes) -> list[str]:
    """从 Linux /proc/<pid>/cmdline 字节流中解析 null 分隔的参数列表。"""
    if not raw_bytes:
        return []
    parts = raw_bytes.split(b"\x00")
    return [p.decode("utf-8", errors="replace") for p in parts if p]


class LinuxProcIdentityReader(BaseProcessIdentityReader):
    """Linux 生产环境真实 /proc 文件系统身份读取器。"""

    is_test_reader: bool = False

    def is_alive(self, pid: int) -> bool:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        except PermissionError:
            # 存活但属于其他用户或权限受限
            return True
        except OSError:
            return False

        # 双重确认 Linux /proc 条目。
        return pathlib.Path(f"/proc/{pid}").is_dir()

    def read_boot_id(self) -> str | None:
        p = pathlib.Path("/proc/sys/kernel/random/boot_id")
        if p.is_file():
            try:
                return p.read_text(encoding="utf-8").strip()
            except Exception:
                return None
        return None

    def read_identity(self, pid: int) -> dict[str, Any] | None:
        proc_dir = pathlib.Path(f"/proc/{pid}")
        if not proc_dir.is_dir():
            return None

        stat_file = proc_dir / "stat"
        cmdline_file = proc_dir / "cmdline"
        cwd_link = proc_dir / "cwd"
        exe_link = proc_dir / "exe"

        try:
            stat_text = stat_file.read_text(encoding="utf-8", errors="replace")
            starttime_ticks = parse_linux_proc_stat_starttime(stat_text)
        except Exception:
            # 进程在读取瞬间退出或无权限
            return None

        cmdline: list[str] = []
        try:
            cmdline = parse_linux_proc_cmdline(cmdline_file.read_bytes())
        except Exception:
            pass

        cwd = ""
        try:
            cwd = str(pathlib.Path(os.readlink(cwd_link)).resolve())
        except Exception:
            pass

        exe = ""
        try:
            exe = str(pathlib.Path(os.readlink(exe_link)).resolve())
        except Exception:
            pass

        return {
            "pid": pid,
            "starttime_ticks": starttime_ticks,
            "boot_id": self.read_boot_id(),
            "cmdline": cmdline,
            "cwd": cwd,
            "exe": exe,
        }

    def send_signal(self, pid: int, sig: int) -> None:
        os.kill(pid, sig)

    def capture_identity(
        self,
        pid: int,
        role: str,
        expected_argv: list[str] | None = None,
        cwd: str | None = None,
    ) -> dict[str, Any]:
        curr = self.read_identity(pid)
        if curr is None:
            raise RuntimeError(f"IDENTITY_CAPTURE_FAILED: pid={pid} unavailable")
        if (
            type(curr.get("pid")) is not int
            or type(curr.get("starttime_ticks")) is not int
            or curr["starttime_ticks"] <= 0
            or not isinstance(curr.get("boot_id"), str)
            or not curr["boot_id"].strip()
            or not curr.get("cmdline")
            or not all(isinstance(x, str) and x for x in curr["cmdline"])
            or not isinstance(curr.get("cwd"), str)
            or not curr["cwd"]
            or not isinstance(curr.get("exe"), str)
            or not curr["exe"]
        ):
            raise RuntimeError(f"IDENTITY_CAPTURE_INCOMPLETE: pid={pid}")
        return {
            "pid": curr["pid"],
            "role": role,
            "starttime_ticks": curr["starttime_ticks"],
            "boot_id": curr["boot_id"],
            "argv": list(curr["cmdline"]),
            "cwd": str(pathlib.Path(curr["cwd"]).resolve()),
            "exe": str(pathlib.Path(curr["exe"]).resolve()),
            "captured_wall": time.time(),
        }


class MockTestProcessIdentityReader(BaseProcessIdentityReader):
    """仅供测试注入使用的进程身份模拟器 (Strictly Test Only)。

    明确声明 is_test_reader = True，生产运行拒绝注入。
    """

    is_test_reader: bool = True

    def __init__(
        self,
        processes: dict[int, dict[str, Any]] | None = None,
        boot_id: str = "test-mock-boot-id-001",
    ):
        self.processes: dict[int, dict[str, Any]] = processes or {}
        self.boot_id = boot_id
        self.signals_dispatched: list[dict[str, Any]] = []
        self.term_hook: Any | None = None
        self.before_kill_hook: Any | None = None

    def is_alive(self, pid: int) -> bool:
        proc = self.processes.get(pid)
        if not proc:
            return False
        return bool(proc.get("alive", False))

    def read_boot_id(self) -> str | None:
        return self.boot_id

    def read_identity(self, pid: int) -> dict[str, Any] | None:
        proc = self.processes.get(pid)
        if not proc or not proc.get("alive", False):
            return None
        if proc.get("simulated_read_error"):
            raise OSError(f"Simulated read error for pid {pid}")
        return {
            "pid": pid,
            "starttime_ticks": proc.get("starttime_ticks"),
            "boot_id": proc.get("boot_id", self.boot_id),
            "cmdline": list(proc.get("cmdline", [])),
            "cwd": str(proc.get("cwd", "")),
            "exe": str(proc.get("exe", "")),
        }

    def send_signal(self, pid: int, sig: int) -> None:
        self.signals_dispatched.append({
            "pid": pid,
            "signal": sig,
            "signal_name": "SIGTERM" if sig == signal.SIGTERM else ("SIGKILL" if sig == signal.SIGKILL else str(sig)),
            "time_mono": time.monotonic(),
        })
        proc = self.processes.get(pid)
        if not proc or not proc.get("alive", False):
            raise ProcessLookupError(f"PID {pid} does not exist or is already dead")

        if sig == signal.SIGTERM:
            if self.term_hook:
                self.term_hook(pid, proc)
            elif not proc.get("ignore_sigterm", False):
                proc["alive"] = False
        elif sig == signal.SIGKILL:
            if not proc.get("ignore_sigkill", False):
                proc["alive"] = False

    def capture_identity(
        self,
        pid: int,
        role: str,
        expected_argv: list[str] | None = None,
        cwd: str | None = None,
    ) -> dict[str, Any]:
        proc = self.processes.get(pid)
        if proc and proc.get("alive", False) and not proc.get("simulated_read_error"):
            argv = proc.get("cmdline")
            exe = proc.get("exe")
            proc_cwd = proc.get("cwd")
            ticks = proc.get("starttime_ticks")
            boot = proc.get("boot_id", self.boot_id)
            if (type(ticks) is not int or ticks <= 0 or not isinstance(boot, str) or not boot.strip()
                    or not isinstance(argv, list) or not argv or not all(isinstance(x, str) and x for x in argv)
                    or not isinstance(proc_cwd, str) or not proc_cwd or not isinstance(exe, str) or not exe):
                raise RuntimeError(f"IDENTITY_CAPTURE_INCOMPLETE: pid={pid}")
            return {
                "pid": pid,
                "role": role,
                "starttime_ticks": ticks,
                "boot_id": boot,
                "argv": list(argv),
                "cwd": str(pathlib.Path(proc_cwd).resolve()),
                "exe": str(pathlib.Path(exe).resolve()),
                "captured_wall": time.time(),
            }
        raise RuntimeError(f"IDENTITY_CAPTURE_FAILED: pid={pid} unavailable")


# =========================================================================
# 2. 精确身份核验算法
# =========================================================================

def verify_process_identity(
    recorded: dict[str, Any],
    current: dict[str, Any] | None,
    work_dir: pathlib.Path | None = None,
) -> tuple[bool, str]:
    """比对记录身份与当前运行身份。全部项通过才授权发信号，任何项异常硬拒 BLOCKED。"""
    if not isinstance(recorded, dict) or current is None:
        return False, "BLOCKED_PROCESS_NOT_FOUND_OR_UNREADABLE"
    rec_pid, curr_pid = recorded.get("pid"), current.get("pid")
    if type(rec_pid) is not int or rec_pid <= 0 or type(curr_pid) is not int or curr_pid <= 0:
        return False, "BLOCKED_INVALID_PID"
    if rec_pid != curr_pid:
        return False, f"BLOCKED_PID_MISMATCH: recorded_pid={rec_pid} != current_pid={curr_pid}"
    rec_ticks, curr_ticks = recorded.get("starttime_ticks"), current.get("starttime_ticks")
    if type(rec_ticks) is not int or rec_ticks <= 0 or type(curr_ticks) is not int or curr_ticks <= 0:
        return False, "BLOCKED_UNKNOWN_STARTTIME_TICKS"
    if rec_ticks != curr_ticks:
        return False, f"BLOCKED_PID_REUSED: starttime_ticks mismatch (diff={curr_ticks-rec_ticks}, recorded={rec_ticks}, current={curr_ticks})"
    rec_boot, curr_boot = recorded.get("boot_id"), current.get("boot_id")
    if not isinstance(rec_boot, str) or not rec_boot.strip() or not isinstance(curr_boot, str) or not curr_boot.strip():
        return False, "BLOCKED_UNKNOWN_BOOT_ID"
    if rec_boot != curr_boot:
        return False, "BLOCKED_BOOT_ID_MISMATCH"
    rec_argv = recorded.get("argv")
    curr_argv = current.get("cmdline")
    if not isinstance(rec_argv, list) or not rec_argv or not all(isinstance(x, str) and x for x in rec_argv):
        return False, "BLOCKED_UNKNOWN_RECORDED_ARGV"
    if not isinstance(curr_argv, list) or not curr_argv or not all(isinstance(x, str) and x for x in curr_argv):
        return False, "BLOCKED_UNKNOWN_CURRENT_ARGV"
    if rec_argv != curr_argv:
        return False, "BLOCKED_ARGV_MISMATCH"
    rec_exe, curr_exe = recorded.get("exe"), current.get("exe")
    if not isinstance(rec_exe, str) or not rec_exe or not isinstance(curr_exe, str) or not curr_exe:
        return False, "BLOCKED_UNKNOWN_EXECUTABLE_PATH"
    if str(pathlib.Path(rec_exe).resolve()) != str(pathlib.Path(curr_exe).resolve()):
        return False, "BLOCKED_EXECUTABLE_PATH_MISMATCH"
    rec_cwd, curr_cwd = recorded.get("cwd"), current.get("cwd")
    if not isinstance(rec_cwd, str) or not rec_cwd or not isinstance(curr_cwd, str) or not curr_cwd:
        return False, "BLOCKED_UNKNOWN_WORKDIR"
    rec_cwd = str(pathlib.Path(rec_cwd).resolve())
    curr_cwd = str(pathlib.Path(curr_cwd).resolve())
    if rec_cwd != curr_cwd:
        return False, "BLOCKED_WORKDIR_MISMATCH"
    if work_dir is not None:
        canonical_work = str(work_dir.resolve())
        argv_paths = []
        for token in curr_argv:
            if os.path.isabs(token):
                try:
                    argv_paths.append(str(pathlib.Path(token).resolve()))
                except (OSError, RuntimeError):
                    pass
        attributed = curr_cwd == canonical_work or any(
            p == canonical_work or p.startswith(canonical_work + os.sep) for p in argv_paths
        )
        if not attributed:
            return False, "BLOCKED_SESSION_PATH_MISMATCH"
    return True, "IDENTITY_VERIFIED_EXACT"


# =========================================================================
# 3. 单进程优雅终止与 KILL 前再核验
# =========================================================================

def stop_own_process_graceful(
    recorded_identity: dict[str, Any],
    reader: BaseProcessIdentityReader,
    work_dir: pathlib.Path,
    timeout_s: float = 15.0,
) -> dict[str, Any]:
    """对单个精确 own 进程执行优雅停止。

    纪律：
    1. 初核身份：不符合直接 BLOCKED，严禁发信号；
    2. 优雅 TERM 并轮询等待；
    3. 超时若仍 alive，在发 SIGKILL 之前必须再次重新读取身份并核验！
       若发生 PID 复用，立即放弃 KILL 并报告 BLOCKED_BEFORE_KILL；
    4. 停止后再次复核存活：若仍 alive 绝对不得报 TERMINATED。
    """
    pid = recorded_identity["pid"]
    role = recorded_identity.get("role", "unknown")
    start_mono = time.monotonic()

    # 步骤 1: 存活检查
    if not reader.is_alive(pid):
        return {
            "pid": pid,
            "role": role,
            "status": "ALREADY_EXITED",
            "reason": "Process was not alive prior to signal dispatch",
            "signal_used": "NONE",
            "reverified_before_kill": False,
            "elapsed_s": 0.0,
        }

    # 步骤 2: 初次身份核验
    try:
        current_identity = reader.read_identity(pid)
    except Exception as exc:
        return {
            "pid": pid,
            "role": role,
            "status": "BLOCKED_READ_ERROR",
            "reason": f"Initial identity read raised exception: {exc}",
            "signal_used": "NONE",
            "reverified_before_kill": False,
            "elapsed_s": 0.0,
        }

    passed, reason = verify_process_identity(recorded_identity, current_identity, work_dir=work_dir)
    if not passed:
        return {
            "pid": pid,
            "role": role,
            "status": "BLOCKED",
            "reason": reason,
            "signal_used": "NONE",
            "reverified_before_kill": False,
            "elapsed_s": 0.0,
        }

    # 步骤 3: 授权发送 SIGTERM
    try:
        reader.send_signal(pid, signal.SIGTERM)
        signal_used = "SIGTERM"
    except Exception as exc:
        return {
            "pid": pid,
            "role": role,
            "status": "SIGNAL_DISPATCH_ERROR",
            "reason": f"Failed to send SIGTERM: {exc}",
            "signal_used": "SIGTERM",
            "reverified_before_kill": False,
            "elapsed_s": round(time.monotonic() - start_mono, 4),
        }

    # 步骤 4: 轮询等待退出
    deadline = time.monotonic() + timeout_s
    exited = False
    while time.monotonic() < deadline:
        if not reader.is_alive(pid):
            exited = True
            break
        time.sleep(0.1)

    reverified_before_kill = False

    # 步骤 5: TERM 超时，KILL 前再核身份与存活
    if not exited and reader.is_alive(pid):
        reverified_before_kill = True
        # 调用 reader 重新读取当前系统身份
        try:
            recheck_identity = reader.read_identity(pid)
        except Exception as exc:
            return {
                "pid": pid,
                "role": role,
                "status": "BLOCKED_BEFORE_KILL",
                "reason": f"Identity read failed during pre-kill reverification: {exc}",
                "signal_used": signal_used,
                "reverified_before_kill": True,
                "elapsed_s": round(time.monotonic() - start_mono, 4),
            }

        if recheck_identity is None:
            # 进程在复核瞬间退出
            exited = True
        else:
            recheck_passed, recheck_reason = verify_process_identity(
                recorded_identity, recheck_identity, work_dir=work_dir
            )
            if not recheck_passed:
                # 关键拦截：等待期间 PID 被操作系统复用！严禁发 KILL！
                return {
                    "pid": pid,
                    "role": role,
                    "status": "BLOCKED_BEFORE_KILL",
                    "reason": f"KILL_ABORTED_PID_REUSED: {recheck_reason}",
                    "signal_used": signal_used,
                    "reverified_before_kill": True,
                    "elapsed_s": round(time.monotonic() - start_mono, 4),
                }

            # 身份完全吻合且仍存活，才允许发 SIGKILL
            try:
                reader.send_signal(pid, signal.SIGKILL)
                signal_used = "SIGKILL"
            except Exception as exc:
                return {
                    "pid": pid,
                    "role": role,
                    "status": "SIGNAL_DISPATCH_ERROR",
                    "reason": f"Failed to send SIGKILL: {exc}",
                    "signal_used": signal_used,
                    "reverified_before_kill": True,
                    "elapsed_s": round(time.monotonic() - start_mono, 4),
                }

            time.sleep(0.1)
            exited = not reader.is_alive(pid)

    # 步骤 6: 停止后复核未退出或仍 alive 不得报 TERMINATED
    time.sleep(0.05)
    still_alive = reader.is_alive(pid)
    elapsed = round(time.monotonic() - start_mono, 4)

    if still_alive:
        return {
            "pid": pid,
            "role": role,
            "status": "STILL_ALIVE",
            "reason": "POST_STOP_VERIFICATION_FAILED: process remains alive after termination attempts",
            "signal_used": signal_used,
            "reverified_before_kill": reverified_before_kill,
            "elapsed_s": elapsed,
        }

    return {
        "pid": pid,
        "role": role,
        "status": "TERMINATED",
        "reason": f"Terminated successfully via {signal_used}",
        "signal_used": signal_used,
        "reverified_before_kill": reverified_before_kill,
        "elapsed_s": elapsed,
    }


# =========================================================================
# 4. 执行自身独立停止主逻辑
# =========================================================================

def execute_own_stop(
    work_dir: pathlib.Path,
    timeout_s: float = 15.0,
    reader: BaseProcessIdentityReader | None = None,
) -> dict[str, Any]:
    """针对工作目录下的特定会话执行精确自身停止，绝不碰全局 P4。"""
    # 记录停止前全局 P4 是否存在（只读检查）
    p4_states_before = {str(p): p.exists() for p in GLOBAL_P4_PATHS}

    # 确定有效 Reader：若未提供，Linux 使用原生 proc，非 Linux 必须拒绝生产绕门
    effective_reader: BaseProcessIdentityReader
    if reader is not None:
        if not getattr(reader, "is_test_reader", False):
            raise ValueError("INVALID_READER: Injected reader must be explicitly declared as test reader")
        effective_reader = reader
    else:
        if not sys.platform.startswith("linux"):
            return {
                "status": "BLOCKED",
                "work_dir": str(work_dir),
                "reason": (
                    "FAIL_CLOSED_NON_LINUX_UNSUPPORTED: Production requires Linux /proc filesystem. "
                    "Mac/other platforms strictly require injected test reader to prevent untrusted kill bypasses."
                ),
                "pids_scanned": [],
                "target_count": 0,
                "terminated_count": 0,
                "already_exited_count": 0,
                "blocked_count": 0,
                "still_alive_count": 0,
                "results": [],
                "global_p4_touched": False,
                "verdict_reason": "非 Linux 生产运行无注入测试 reader，严格阻断停止",
                "degeneracy": {"is_degenerate": True, "reason": "DEGENERATE_UNSUPPORTED_PLATFORM_WITHOUT_TEST_READER"},
            }
        effective_reader = LinuxProcIdentityReader()

    identity_file = work_dir / "own_identity.json"
    targets: list[dict[str, Any]] = []

    # 严格纪律：未知/记录缺失/当前命令不符/复用，不 signal 并准确报告 BLOCKED，不信旧 events 数字 PID
    if not identity_file.is_file():
        # 记录缺失，直接拒绝并报告 BLOCKED
        return {
            "status": "BLOCKED",
            "work_dir": str(work_dir),
            "reason": (
                f"BLOCKED_IDENTITY_MISSING: own_identity.json missing at {identity_file}. "
                "Refusing to signal unverified legacy pid numbers or events pids."
            ),
            "pids_scanned": [],
            "target_count": 0,
            "terminated_count": 0,
            "already_exited_count": 0,
            "blocked_count": 0,
            "still_alive_count": 0,
            "results": [],
            "global_p4_touched": False,
            "verdict_reason": f"工作目录 {work_dir} 缺少精确身份记录 own_identity.json，按纪律严格阻断发信号",
            "degeneracy": {"is_degenerate": True, "reason": "DEGENERATE_IDENTITY_FILE_ABSENT"},
        }

    try:
        identity_data = json.loads(identity_file.read_text(encoding="utf-8"))
    except Exception as exc:
        return {
            "status": "BLOCKED",
            "work_dir": str(work_dir),
            "reason": f"BLOCKED_IDENTITY_INVALID_JSON: Failed to parse {identity_file}: {exc}",
            "pids_scanned": [],
            "target_count": 0,
            "terminated_count": 0,
            "already_exited_count": 0,
            "blocked_count": 0,
            "still_alive_count": 0,
            "results": [],
            "global_p4_touched": False,
            "verdict_reason": f"身份文件 {identity_file} 损坏，按纪律严格阻断发信号",
            "degeneracy": {"is_degenerate": True, "reason": "DEGENERATE_IDENTITY_FILE_CORRUPTED"},
        }

    # 提取 children 身份（fillsim, engine 等）
    children_map = identity_data.get("children", {})
    if isinstance(children_map, dict):
        for role, child_id in children_map.items():
            if isinstance(child_id, dict) and "pid" in child_id:
                child_rec = dict(child_id)
                child_rec.setdefault("role", role)
                targets.append(child_rec)

    # 提取 supervisor 身份
    sup_id = identity_data.get("supervisor")
    if isinstance(sup_id, dict) and "pid" in sup_id:
        sup_rec = dict(sup_id)
        sup_rec.setdefault("role", "supervisor")
        targets.append(sup_rec)

    # 判据退化检查：无有效目标
    target_count = len(targets)
    if target_count == 0:
        return {
            "status": "BLOCKED",
            "work_dir": str(work_dir),
            "reason": "BLOCKED_NO_IDENTITIES_FOUND: No process identity entries in own_identity.json",
            "pids_scanned": [],
            "target_count": 0,
            "terminated_count": 0,
            "already_exited_count": 0,
            "blocked_count": 0,
            "still_alive_count": 0,
            "results": [],
            "global_p4_touched": False,
            "verdict_reason": f"身份文件 {identity_file} 中目标进程数为 0 (n=0 判据退化)",
            "degeneracy": {"is_degenerate": True, "reason": "DEGENERATE_ZERO_TARGETS_IN_IDENTITY"},
        }

    # 逐个对目标执行停止
    stop_results: list[dict[str, Any]] = []
    pids_scanned: list[int] = []

    for target in targets:
        pids_scanned.append(target["pid"])
        res = stop_own_process_graceful(
            recorded_identity=target,
            reader=effective_reader,
            work_dir=work_dir,
            timeout_s=timeout_s,
        )
        stop_results.append(res)

    # 停止后再次验证全局 P4 状态，确保未被创建
    p4_states_after = {str(p): p.exists() for p in GLOBAL_P4_PATHS}
    global_p4_touched = any(
        (not p4_states_before[k]) and p4_states_after[k]
        for k in p4_states_before
    )

    if global_p4_touched:
        raise RuntimeError("FATAL_DISCIPLINE_VIOLATION: own_stop 过程中全局 P4 状态被意外创建！立即停止！")

    # 统计数值与判据组装（禁止形容词替代计算）
    terminated_count = sum(1 for r in stop_results if r["status"] == "TERMINATED")
    already_exited_count = sum(1 for r in stop_results if r["status"] == "ALREADY_EXITED")
    blocked_count = sum(1 for r in stop_results if str(r["status"]).startswith("BLOCKED"))
    still_alive_count = sum(1 for r in stop_results if r["status"] == "STILL_ALIVE")
    other_errors_count = sum(
        1 for r in stop_results
        if r["status"] not in ("TERMINATED", "ALREADY_EXITED", "STILL_ALIVE")
        and not str(r["status"]).startswith("BLOCKED")
    )

    all_own_cleared = (still_alive_count == 0 and blocked_count == 0 and other_errors_count == 0)
    status_verdict = "STOPPED" if all_own_cleared else "BLOCKED_OR_FAILED"

    verdict_reason = (
        f"精确自身停止统计: 总扫描目标数={target_count}, 成功终止={terminated_count}, "
        f"事先已退出={already_exited_count}, 阻断拦截={blocked_count}, 仍存活={still_alive_count}, "
        f"异常错误={other_errors_count}. 全局 P4 触碰={global_p4_touched} (P4_WINDOW_TOUCHED={global_p4_touched}), "
        f"作用域完全限制在 own session 目录 {work_dir}."
    )

    return {
        "status": status_verdict,
        "work_dir": str(work_dir),
        "pids_scanned": pids_scanned,
        "target_count": target_count,
        "terminated_count": terminated_count,
        "already_exited_count": already_exited_count,
        "blocked_count": blocked_count,
        "still_alive_count": still_alive_count,
        "other_errors_count": other_errors_count,
        "results": stop_results,
        "global_p4_touched": global_p4_touched,
        "p4_states_after": p4_states_after,
        "verdict_reason": verdict_reason,
        "degeneracy": {"is_degenerate": False, "reason": None},
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work-dir", type=pathlib.Path, required=True, help="会话工作目录")
    parser.add_argument("--timeout-s", type=float, default=15.0, help="优雅终止等待超时")
    args = parser.parse_args(argv)

    try:
        report = execute_own_stop(work_dir=args.work_dir, timeout_s=args.timeout_s)
        print(json.dumps(report, indent=2, ensure_ascii=False))
        if report["status"] == "STOPPED":
            return 0
        return 2
    except Exception as exc:
        err = {"status": "FAILED", "reason": f"{type(exc).__name__}: {exc}"}
        print(json.dumps(err, indent=2, ensure_ascii=False), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
