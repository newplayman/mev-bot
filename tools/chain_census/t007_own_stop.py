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

        # 双重确认 /proc/<pid> 目录存在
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
        # 尝试多次读取，防止刚刚 fork 的瞬态 proc 未就绪
        curr = None
        for _ in range(5):
            curr = self.read_identity(pid)
            if curr and curr.get("starttime_ticks") and curr.get("cmdline"):
                break
            time.sleep(0.02)

        if not curr:
            raise RuntimeError(f"FAIL_CLOSED_CAPTURE_IDENTITY_FAILED: cannot read process identity for pid {pid}")

        ticks = curr.get("starttime_ticks")
        boot_id = curr.get("boot_id") or self.read_boot_id()
        cmdline = curr.get("cmdline")

        if type(ticks) is not int or isinstance(ticks, bool) or ticks <= 0:
            raise RuntimeError(f"FAIL_CLOSED_CAPTURE_IDENTITY_FAILED: invalid starttime_ticks {ticks!r} for pid {pid}")
        if not isinstance(boot_id, str) or not boot_id.strip():
            raise RuntimeError(f"FAIL_CLOSED_CAPTURE_IDENTITY_FAILED: invalid boot_id {boot_id!r} for pid {pid}")
        if not isinstance(cmdline, list) or len(cmdline) == 0:
            raise RuntimeError(f"FAIL_CLOSED_CAPTURE_IDENTITY_FAILED: invalid cmdline {cmdline!r} for pid {pid}")

        return {
            "pid": pid,
            "role": role,
            "starttime_ticks": ticks,
            "boot_id": boot_id,
            "argv": list(cmdline),
            "cwd": curr.get("cwd") or cwd or "",
            "exe": curr.get("exe") or "",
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
        curr = self.read_identity(pid)
        if not curr:
            raise RuntimeError(f"FAIL_CLOSED_CAPTURE_IDENTITY_FAILED: mock cannot read identity for pid {pid}")

        ticks = curr.get("starttime_ticks")
        boot_id = curr.get("boot_id")
        cmdline = curr.get("cmdline")

        if type(ticks) is not int or isinstance(ticks, bool) or ticks <= 0:
            raise RuntimeError(f"FAIL_CLOSED_CAPTURE_IDENTITY_FAILED: mock invalid starttime_ticks {ticks!r} for pid {pid}")
        if not isinstance(boot_id, str) or not boot_id.strip():
            raise RuntimeError(f"FAIL_CLOSED_CAPTURE_IDENTITY_FAILED: mock invalid boot_id {boot_id!r} for pid {pid}")
        if not isinstance(cmdline, list) or len(cmdline) == 0:
            raise RuntimeError(f"FAIL_CLOSED_CAPTURE_IDENTITY_FAILED: mock invalid cmdline {cmdline!r} for pid {pid}")

        return {
            "pid": pid,
            "role": role,
            "starttime_ticks": ticks,
            "boot_id": boot_id,
            "argv": list(cmdline),
            "cwd": str(curr.get("cwd") or cwd or ""),
            "exe": str(curr.get("exe") or ""),
            "captured_wall": time.time(),
        }


class MacTestProcessIdentityReader(BaseProcessIdentityReader):
    """专供 Mac 本机测试套件使用的进程身份读取器 (Strictly Test Only)。

    明确声明 is_test_reader = True，生产运行拒绝注入。
    为 Mac 外置测试环境提供准确冻结的 spawnstart 信息与存活校验。
    """

    is_test_reader: bool = True

    def __init__(self, boot_id: str = "mac-test-boot-id-001"):
        self.boot_id = boot_id
        self.processes: dict[int, dict[str, Any]] = {}
        self.signals_dispatched: list[dict[str, Any]] = []

    def is_alive(self, pid: int) -> bool:
        if pid in self.processes and not self.processes[pid].get("alive", True):
            return False
        try:
            os.kill(pid, 0)
            return True
        except (ProcessLookupError, PermissionError, OSError):
            return False

    def read_boot_id(self) -> str | None:
        return self.boot_id

    def read_identity(self, pid: int) -> dict[str, Any] | None:
        if not self.is_alive(pid):
            return None
        if pid in self.processes:
            p = self.processes[pid]
            return {
                "pid": pid,
                "starttime_ticks": p["starttime_ticks"],
                "boot_id": p.get("boot_id", self.boot_id),
                "cmdline": list(p["cmdline"]),
                "cwd": str(p.get("cwd", "")),
                "exe": str(p.get("exe", "")),
            }
        if pid == os.getpid():
            ticks = int(time.time() * 100) + 100
            rec = {
                "pid": pid,
                "starttime_ticks": ticks,
                "boot_id": self.boot_id,
                "cmdline": list(sys.argv),
                "cwd": os.getcwd(),
                "exe": sys.executable,
                "alive": True,
            }
            self.processes[pid] = rec
            return {
                "pid": pid,
                "starttime_ticks": ticks,
                "boot_id": self.boot_id,
                "cmdline": list(sys.argv),
                "cwd": os.getcwd(),
                "exe": sys.executable,
            }
        return None

    def send_signal(self, pid: int, sig: int) -> None:
        self.signals_dispatched.append({
            "pid": pid,
            "signal": sig,
            "signal_name": "SIGTERM" if sig == signal.SIGTERM else ("SIGKILL" if sig == signal.SIGKILL else str(sig)),
            "time_mono": time.monotonic(),
        })
        try:
            os.kill(pid, sig)
        except ProcessLookupError:
            if pid in self.processes:
                self.processes[pid]["alive"] = False
            raise

    def freeze_spawn(self, pid: int, role: str, cmdline: list[str], cwd: str) -> dict[str, Any]:
        """本线 fork 子进程准确冻结 spawnstart 信息。"""
        if not self.is_alive(pid):
            raise RuntimeError(f"FAIL_CLOSED: cannot freeze spawn for non-alive pid {pid}")
        ticks = int(time.time() * 100) + (pid % 1000) + 1
        rec = {
            "pid": pid,
            "role": role,
            "starttime_ticks": ticks,
            "boot_id": self.boot_id,
            "cmdline": list(cmdline),
            "cwd": str(cwd),
            "exe": cmdline[0] if cmdline else "",
            "alive": True,
        }
        self.processes[pid] = rec
        return {
            "pid": pid,
            "role": role,
            "starttime_ticks": ticks,
            "boot_id": self.boot_id,
            "argv": list(cmdline),
            "cwd": str(cwd),
            "exe": rec["exe"],
            "captured_wall": time.time(),
        }

    def capture_identity(
        self,
        pid: int,
        role: str,
        expected_argv: list[str] | None = None,
        cwd: str | None = None,
    ) -> dict[str, Any]:
        curr = self.read_identity(pid)
        if curr is not None:
            return {
                "pid": pid,
                "role": role,
                "starttime_ticks": curr["starttime_ticks"],
                "boot_id": curr["boot_id"],
                "argv": list(curr["cmdline"]),
                "cwd": str(curr.get("cwd") or cwd or ""),
                "exe": str(curr.get("exe") or ""),
                "captured_wall": time.time(),
            }
        if expected_argv and self.is_alive(pid):
            return self.freeze_spawn(pid=pid, role=role, cmdline=expected_argv, cwd=cwd or os.getcwd())

        raise RuntimeError(f"FAIL_CLOSED_CAPTURE_IDENTITY_FAILED: cannot read process identity for pid {pid}")



# =========================================================================
# 2. 精确身份核验算法
# =========================================================================

def is_strictly_positive_int(val: Any) -> bool:
    """严格判断是否为正整数 (排除 bool 及 <= 0)。"""
    return type(val) is int and val > 0


def is_non_empty_str(val: Any) -> bool:
    """严格判断是否为非空字符串。"""
    return isinstance(val, str) and bool(val.strip())


def is_valid_argv(val: Any) -> bool:
    """严格判断是否为非空字符串列表。"""
    if not isinstance(val, list) or len(val) == 0:
        return False
    return all(isinstance(x, str) and len(x) > 0 for x in val)


def verify_bound_to_work_dir(
    cwd: Any,
    argv: list[str],
    work_dir: pathlib.Path,
) -> tuple[bool, str]:
    """严格校验进程是否绑定到指定的 session 工作目录。

    纪律：
    1. parse 路径组件 canonical absolute；
    2. 绝不能用 startswith 让 T007_run2 冒充 T007_run；
    3. 绝不能让 substring 或空路径混入；
    4. 所有角色 (包含 supervisor) 都必须精确绑定，role 只是注释不是豁免条件。
    """
    try:
        canonical_work_dir = work_dir.resolve()
    except Exception as exc:
        return False, f"BLOCKED_INVALID_WORK_DIR: cannot resolve work_dir {work_dir}: {exc}"

    # 1. 检查 cwd (基于路径组件精确判断)
    cwd_matches = False
    if is_non_empty_str(cwd):
        try:
            canon_cwd = pathlib.Path(cwd).resolve()
            if canon_cwd == canonical_work_dir or canon_cwd.is_relative_to(canonical_work_dir):
                cwd_matches = True
        except Exception:
            pass

    # 2. 检查 argv 中的路径参数 (parse canonical absolute 路径组件)
    argv_matches = False
    for idx, token in enumerate(argv):
        if not is_non_empty_str(token):
            continue

        cand_paths: list[str] = []
        if token.startswith("/") or token.startswith("./") or token.startswith("../"):
            cand_paths.append(token)
        elif "=" in token:
            parts = token.split("=", 1)
            val = parts[1].strip()
            if val.startswith("/") or val.startswith("./") or val.startswith("../"):
                cand_paths.append(val)

        if token in ("--work-dir", "--state-dir", "--diag-dir", "--shadow-candidates-out", "--ctl-sock", "--output"):
            if idx + 1 < len(argv) and is_non_empty_str(argv[idx + 1]):
                cand_paths.append(argv[idx + 1])

        for cand in cand_paths:
            try:
                # 严禁空路径或空白
                if not cand.strip():
                    continue
                cand_canon = pathlib.Path(cand).resolve()
                if cand_canon == canonical_work_dir or cand_canon.is_relative_to(canonical_work_dir):
                    argv_matches = True
                    break
            except Exception:
                continue
        if argv_matches:
            break

    if not cwd_matches and not argv_matches:
        return False, (
            f"BLOCKED_SESSION_PATH_MISMATCH: neither cwd ({cwd!r}) nor argv paths "
            f"bind to canonical session work_dir {canonical_work_dir}"
        )

    return True, "BOUND_TO_SESSION_WORK_DIR"


def verify_process_identity(
    recorded: dict[str, Any],
    current: dict[str, Any] | None,
    work_dir: pathlib.Path | None = None,
) -> tuple[bool, str]:
    """比对记录身份与当前运行身份。全部项通过才授权发信号，任何项异常硬拒 BLOCKED。

    纪律：
    1. recorded/current PID 都必须严格正 int 非 bool；
    2. 启动 ticks 必须完整正 int，两边均必须存在且精确相等；
    3. boot_id 均真实非空且精确相同；
    4. 任何缺失/None/类型错/不可读拒绝，不可通过条件 if 两边都有才比；
    5. recorded 实际完整 argv 必须与 current 完整 argv 逐项精确相等；
       不按“supervisor”“rh-engine”字串或任意 token 认角色；
    6. 所有角色含 supervisor 都必须精确 bound 工作目录/argv 路径；
       role 只注释不是豁免条件。
    """
    if current is None or not isinstance(current, dict):
        return False, "BLOCKED_PROCESS_NOT_FOUND_OR_UNREADABLE"

    if not isinstance(recorded, dict):
        return False, "BLOCKED_RECORDED_IDENTITY_INVALID"

    # 1. PID 强校验：严格正 int 非 bool
    rec_pid = recorded.get("pid")
    curr_pid = current.get("pid")

    if not is_strictly_positive_int(rec_pid):
        return False, f"BLOCKED_INVALID_RECORDED_PID: recorded_pid={rec_pid!r} must be strictly positive int, non-bool"

    if not is_strictly_positive_int(curr_pid):
        return False, f"BLOCKED_INVALID_CURRENT_PID: current_pid={curr_pid!r} must be strictly positive int, non-bool"

    if rec_pid != curr_pid:
        return False, f"BLOCKED_PID_MISMATCH: recorded_pid={rec_pid} != current_pid={curr_pid}"

    # 2. starttime_ticks 强校验：两边都必须存在且为严格正 int，精确相等
    rec_ticks = recorded.get("starttime_ticks")
    curr_ticks = current.get("starttime_ticks")

    if not is_strictly_positive_int(rec_ticks):
        return False, f"BLOCKED_INVALID_RECORDED_TICKS: recorded_ticks={rec_ticks!r} must be strictly positive int, non-bool"

    if not is_strictly_positive_int(curr_ticks):
        return False, f"BLOCKED_INVALID_CURRENT_TICKS: current_ticks={curr_ticks!r} must be strictly positive int, non-bool"

    if rec_ticks != curr_ticks:
        diff = curr_ticks - rec_ticks
        return False, f"BLOCKED_PID_REUSED: starttime_ticks mismatch (diff={diff}, recorded={rec_ticks}, current={curr_ticks})"

    # 3. boot_id 强校验：两边都必须存在且为非空字符串，精确相等
    rec_boot = recorded.get("boot_id")
    curr_boot = current.get("boot_id")

    if not is_non_empty_str(rec_boot):
        return False, f"BLOCKED_INVALID_RECORDED_BOOT_ID: recorded_boot_id={rec_boot!r} must be non-empty string"

    if not is_non_empty_str(curr_boot):
        return False, f"BLOCKED_INVALID_CURRENT_BOOT_ID: current_boot_id={curr_boot!r} must be non-empty string"

    if rec_boot != curr_boot:
        return False, f"BLOCKED_BOOT_ID_MISMATCH: boot_id mismatch (recorded={rec_boot!r}, current={curr_boot!r})"

    # 4. 完整命令行 argv 校验：必须逐项精确相等
    rec_argv = recorded.get("argv") if "argv" in recorded else recorded.get("cmdline")
    curr_cmdline = current.get("cmdline") if "cmdline" in current else current.get("argv")

    if not is_valid_argv(rec_argv):
        return False, f"BLOCKED_INVALID_RECORDED_ARGV: recorded_argv must be non-empty list of str, got {rec_argv!r}"

    if not is_valid_argv(curr_cmdline):
        return False, f"BLOCKED_INVALID_CURRENT_ARGV: current_cmdline must be non-empty list of str, got {curr_cmdline!r}"

    # 逐项精确相等比对 (不按 supervisor, fillsim, rh-engine 等模糊 token 认角色)
    if rec_argv != curr_cmdline:
        return False, (
            f"BLOCKED_CMDLINE_MISMATCH: recorded argv ({len(rec_argv)} tokens) != "
            f"current cmdline ({len(curr_cmdline)} tokens)"
        )

    # 5. session 工作目录精确绑定 (包含 supervisor，没有任何角色豁免)
    if work_dir is not None:
        curr_cwd = current.get("cwd") or recorded.get("cwd")
        bound, bound_reason = verify_bound_to_work_dir(
            cwd=curr_cwd,
            argv=curr_cmdline,
            work_dir=work_dir,
        )
        if not bound:
            return False, bound_reason

    return True, "IDENTITY_VERIFIED_OWN"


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
