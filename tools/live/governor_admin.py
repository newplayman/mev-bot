#!/usr/bin/env python3
"""
tools/live/governor_admin.py -- Governor 运维工具（熔断复位 / 状态查看）

供用户本人在 Ohio 上执行：
1. show: 只读查看 Governor 状态和最近审计记录；
2. reset-breaker: 在多重安全条件满足并明确确认下，复位连败计数（consecutive_failures -> 0）。

安全原则：
- 不联网、不读任何私钥/密钥文件；
- 状态目录强校验（绝对路径、非软链、属主与 0700 权限，禁止 root 运行）；
- 状态文件损坏或缺失时拒绝，绝不静默创建新状态；
- 复位期间独占持有 submitter_state.json.lock 的 flock（非阻塞）；
- 强校验：submitter 必需键、in_flight is not None 拒绝、halted is not None 拒绝、
  Governor pending_orders 为空、reason 长度 >= 8、显式确认 flag；
- 若 consecutive_failures 已为 0，直接返回无需复位，不写状态不写审计；
- 先追加审计日志（fsync 落盘），成功后再原子写回状态；审计失败不动状态且不抛裸回溯；
- 复位操作纯度：只改 consecutive_failures，日亏、累计亏损、总单数、gas 统计等其它字段一律原样保留；
- 原子写回 + 审计日志追加 + fsync 刷盘。
"""
from __future__ import annotations

import argparse
import fcntl
import json
import os
import stat
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.live.governor import GovernorState, atomic_write_json, kill_file_present

DEFAULT_KILL_FILE = os.path.expanduser("~/rh/secrets/LIVE_STOP")
SUBMITTER_REQUIRED_KEYS = ("binding", "n_sent", "spent_upper_wei")


def _validate_state_dir(state_dir_arg: Path | str) -> Path:
    """Validate that state_dir is absolute, non-symlink, owned by current user, mode 0700, and non-root."""
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        raise ValueError("running as root is forbidden (euid == 0)")
    raw_str = str(state_dir_arg)
    if not os.path.isabs(raw_str):
        raise ValueError(f"--state-dir must be an absolute path: {raw_str}")
    if os.path.islink(raw_str):
        raise ValueError(f"--state-dir is a symlink: {raw_str}")
    if not os.path.exists(raw_str):
        raise ValueError(f"--state-dir does not exist: {raw_str}")
    st = os.lstat(raw_str)
    if not stat.S_ISDIR(st.st_mode):
        raise ValueError(f"--state-dir is not a directory: {raw_str}")
    if hasattr(os, "getuid") and st.st_uid != os.getuid():
        raise ValueError(f"--state-dir is not owned by the current user (owner uid={st.st_uid}, current uid={os.getuid()})")
    if stat.S_IMODE(st.st_mode) != 0o700:
        raise ValueError(f"--state-dir mode must be 0700 (got {oct(stat.S_IMODE(st.st_mode))})")
    return Path(raw_str)


def _validate_submitter_state(raw_submitter: Any) -> None:
    """Validate that submitter state has all required keys expected by LiveSubmitter._apply_state."""
    if not isinstance(raw_submitter, dict):
        raise ValueError("submitter state is not a dict")
    missing = [k for k in SUBMITTER_REQUIRED_KEYS if k not in raw_submitter]
    if missing:
        raise ValueError(f"submitter state missing required keys: {sorted(missing)}")
    if not isinstance(raw_submitter["binding"], dict):
        raise ValueError("submitter state binding must be a dict")
    try:
        int(raw_submitter["n_sent"])
        int(raw_submitter["spent_upper_wei"])
    except (ValueError, TypeError) as ex:
        raise ValueError(f"submitter state numerical field invalid: {ex}") from ex


def _append_audit_record(audit_path: Path, record: Dict[str, Any]) -> None:
    """Atomic append to audit log with flush and fsync discipline."""
    audit_path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(record, separators=(",", ":"), default=str) + "\n"
    with open(audit_path, "a", encoding="utf-8") as f:
        f.write(line)
        f.flush()
        os.fsync(f.fileno())


def cmd_show(state_dir: Path) -> int:
    """Readonly display of governor state and the last 5 audit entries."""
    try:
        state_dir = _validate_state_dir(state_dir)
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    print(f"Resolved state-dir: {state_dir}")

    gov_dir = state_dir / "governor"
    gov_state_file = gov_dir / "governor_state.json"
    gov_audit_file = gov_dir / "governor_audit.jsonl"

    if not gov_state_file.is_file():
        print(f"ERROR: governor state file not found: {gov_state_file}", file=sys.stderr)
        return 1

    try:
        with open(gov_state_file, "r", encoding="utf-8") as f:
            raw_payload = json.load(f)
        state = GovernorState.from_dict(raw_payload)
    except Exception as exc:
        print(f"ERROR: governor state file is corrupt or unreadable: {exc}", file=sys.stderr)
        return 1

    print("=== Governor State ===")
    print(json.dumps(state.to_dict(), indent=2, sort_keys=True))

    print("\n=== Recent Audit Log (Last 5 Entries) ===")
    if not gov_audit_file.is_file():
        print("(no audit log file found)")
    else:
        recent_lines: List[str] = []
        try:
            with open(gov_audit_file, "r", encoding="utf-8") as f:
                for line in f:
                    stripped = line.strip()
                    if stripped:
                        recent_lines.append(stripped)
            last_5 = recent_lines[-5:]
            if not last_5:
                print("(audit log is empty)")
            else:
                for idx, entry_str in enumerate(last_5, 1):
                    try:
                        entry_obj = json.loads(entry_str)
                        print(f"[{idx}] {json.dumps(entry_obj, sort_keys=True)}")
                    except Exception:
                        print(f"[{idx}] {entry_str}")
        except Exception as exc:
            print(f"(error reading audit log: {exc})", file=sys.stderr)

    return 0


def cmd_reset_breaker(
    state_dir: Path,
    reason: str,
    approved: bool,
    kill_file: str = DEFAULT_KILL_FILE,
) -> int:
    """Reset consecutive_failures to 0 after verifying all safety invariants."""
    # 1. Flag check
    if not approved:
        print("ERROR: reset refused: missing confirmation flag --i-am-the-user-and-approve-reset", file=sys.stderr)
        return 1

    # 2. Reason length check
    if not reason or len(reason.strip()) < 8:
        print(f"ERROR: reset refused: --reason must be at least 8 characters (got {len(reason.strip()) if reason else 0})", file=sys.stderr)
        return 1

    # 3. State dir validation
    try:
        state_dir = _validate_state_dir(state_dir)
    except ValueError as exc:
        print(f"ERROR: reset refused: state-dir invalid: {exc}", file=sys.stderr)
        return 1

    print(f"Resolved state-dir: {state_dir}")

    submitter_lock_file = state_dir / "submitter_state.json.lock"
    submitter_state_file = state_dir / "submitter_state.json"
    gov_dir = state_dir / "governor"
    gov_state_file = gov_dir / "governor_state.json"
    gov_audit_file = gov_dir / "governor_audit.jsonl"

    # Pre-lock check: state files must exist and not be corrupt. Reject immediately without creating any files.
    if not gov_state_file.is_file():
        print(f"ERROR: reset refused: governor state file not found: {gov_state_file}", file=sys.stderr)
        return 1

    try:
        with open(gov_state_file, "r", encoding="utf-8") as f:
            raw_gov = json.load(f)
        GovernorState.from_dict(raw_gov)
    except Exception as exc:
        print(f"ERROR: reset refused: governor state file is corrupt: {exc}", file=sys.stderr)
        return 1

    if not submitter_state_file.is_file():
        print(f"ERROR: reset refused: submitter state file not found: {submitter_state_file}", file=sys.stderr)
        return 1

    try:
        with open(submitter_state_file, "r", encoding="utf-8") as f:
            raw_submitter = json.load(f)
        _validate_submitter_state(raw_submitter)
    except Exception as exc:
        print(f"ERROR: reset refused: submitter state file is corrupt: {exc}", file=sys.stderr)
        return 1

    # 4. Non-blocking exclusive flock on submitter_state.json.lock
    try:
        submitter_lock_file.parent.mkdir(parents=True, exist_ok=True)
        flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0)
        lock_fd = os.open(str(submitter_lock_file), flags, 0o600)
    except OSError as exc:
        print(f"ERROR: reset refused: cannot open submitter lock file: {exc}", file=sys.stderr)
        return 1

    try:
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except (BlockingIOError, OSError):
            print("ERROR: reset refused: state lock is held by another submitter/runner/engine instance", file=sys.stderr)
            return 1

        # Re-read state under the exclusive lock
        try:
            with open(submitter_state_file, "r", encoding="utf-8") as f:
                raw_submitter = json.load(f)
            _validate_submitter_state(raw_submitter)
        except Exception as exc:
            print(f"ERROR: reset refused: submitter state file read error under lock: {exc}", file=sys.stderr)
            return 1

        try:
            with open(gov_state_file, "r", encoding="utf-8") as f:
                raw_gov = json.load(f)
            gov_state = GovernorState.from_dict(raw_gov)
        except Exception as exc:
            print(f"ERROR: reset refused: governor state file read error under lock: {exc}", file=sys.stderr)
            return 1

        # Check submitter state invariants: in_flight is not None, halted is not None (m2)
        in_flight = raw_submitter.get("in_flight")
        if in_flight is not None:
            print(f"ERROR: reset refused: submitter has active in_flight order: {in_flight}", file=sys.stderr)
            return 1

        halted = raw_submitter.get("halted")
        if halted is not None:
            print(f"ERROR: reset refused: submitter is in halted state: {halted}", file=sys.stderr)
            return 1

        # Check governor pending_orders is empty
        if gov_state.pending_orders:
            print(f"ERROR: reset refused: governor has pending_orders: {list(gov_state.pending_orders.keys())}", file=sys.stderr)
            return 1

        # Check if reset is actually needed (m8: cf == 0 -> return 0 directly without write or audit)
        if gov_state.consecutive_failures == 0:
            print("consecutive_failures is already 0; reset not needed.")
            return 0

        # Check kill file (notify only, do not block reset)
        if kill_file_present(kill_file):
            print(f"NOTICE: kill file is present ({kill_file}); trading will remain stopped until removed.", file=sys.stderr)

        # 5. Execute reset: ONLY consecutive_failures -> 0, all other fields preserved
        before_failures = gov_state.consecutive_failures
        gov_state.consecutive_failures = 0

        # m1: Append audit record first (record intent, fsync). State untouched if audit fails.
        audit_record = {
            "event": "operator_reset_breaker",
            "before": before_failures,
            "after": 0,
            "reason": reason,
            "ts": time.time(),
            "operator": "user-cli",
        }
        try:
            _append_audit_record(gov_audit_file, audit_record)
        except Exception as exc:
            print(f"ERROR: reset failed: could not write audit log: {exc}", file=sys.stderr)
            return 1

        # After audit succeeds, atomically persist governor state
        try:
            atomic_write_json(gov_state_file, gov_state.to_dict())
        except Exception as exc:
            print(f"ERROR: reset failed: could not write governor state: {exc}", file=sys.stderr)
            return 1

        # Print before/after comparison
        print("=== Breaker Reset Successful ===")
        print(f"consecutive_failures: {before_failures} -> {gov_state.consecutive_failures}")
        print("Preserved risk counters:")
        print(f"  daily_loss_usd: {gov_state.daily_loss_usd}")
        print(f"  cumulative_loss_from_baseline_usd: {gov_state.cumulative_loss_from_baseline_usd}")
        print(f"  orders_total: {gov_state.orders_total}")
        print(f"  daily_gas_wei_used: {gov_state.daily_gas_wei_used}")
        print(f"  daily_gas_wei_reserved: {gov_state.daily_gas_wei_reserved}")
        print(f"  expired_unknown_count: {gov_state.expired_unknown_count}")
        print(f"  current_day: {gov_state.current_day.isoformat()}")
        print(f"Audit log appended to: {gov_audit_file}")
        return 0

    finally:
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_UN)
        except OSError:
            pass
        try:
            os.close(lock_fd)
        except OSError:
            pass


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Governor admin tool for inspection and breaker reset.")
    subparsers = parser.add_subparsers(dest="subcommand", required=True)

    # show
    show_parser = subparsers.add_parser("show", help="Show governor state and recent audit logs.")
    show_parser.add_argument("--state-dir", required=True, type=Path, help="State directory containing governor/ and submitter state.")

    # reset-breaker
    reset_parser = subparsers.add_parser("reset-breaker", help="Reset consecutive_failures breaker.")
    reset_parser.add_argument("--state-dir", required=True, type=Path, help="State directory containing governor/ and submitter state.")
    reset_parser.add_argument("--reason", required=True, type=str, help="Reason for resetting breaker (min 8 chars).")
    reset_parser.add_argument(
        "--i-am-the-user-and-approve-reset",
        dest="approved",
        action="store_true",
        default=False,
        help="Explicit operator confirmation flag.",
    )
    reset_parser.add_argument(
        "--kill-file",
        default=DEFAULT_KILL_FILE,
        type=str,
        help=f"Path to live kill file (default {DEFAULT_KILL_FILE}).",
    )

    args = parser.parse_args(argv)

    if args.subcommand == "show":
        return cmd_show(args.state_dir)
    elif args.subcommand == "reset-breaker":
        return cmd_reset_breaker(
            state_dir=args.state_dir,
            reason=args.reason,
            approved=args.approved,
            kill_file=args.kill_file,
        )
    return 1


if __name__ == "__main__":
    sys.exit(main())
