#!/usr/bin/env python3
"""R20-SEND-FIX: Mutation check for send channel keepalive and uncertain receipt check.

Validates that each bug / regression (S01~S10, M01, M04, M05, M11, M13, M14) is detected and killed by tests in tools/live/test_send_fix.py:
- S01: 回执查到也 halt
- S02: 回执未查到也不 halt
- S03: 不核对回执 hash/from
- S04: send_rejected 也走回执检查
- S05: 心跳与发送并发
- S06: 心跳失败引发 halt
- S07: off 时也重建/起线程
- S08: 闲置阈值判断用错时间（例如用上次发送而不是上次成功响应）
- S09: 回执检查期间重发交易
- S10: 未查到回执时释放了 in_flight
- M01: 回执 transactionHash 未比对
- M04: 轮询窗口到期返回 True
- M05: 轮询期间读错误当作查到
- M11: 未查到回执时释放了 Governor 预留
- M13: _send_raw 未持有传输互斥锁
- M14: reset_session 是空操作
- N05: 心跳线程在锁之前启动
- N09c: runner validate_config NaN/inf 校验删除
- N09d: runner validate_config idle<interval 校验删除
- N11: 单次读超时夹紧被删
- N16: 在无关方法里 getattr _send_transport

Usage:
    python3 -m tools.live.mutation_check_send_fix [--only S01,S02] [--jobs 8]
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import List, Tuple

ROOT = Path(__file__).resolve().parent.parent.parent
SUB = "tools/live/live_submitter.py"
RUN = "tools/live/live_runner.py"
TESTS = ["tools/live/test_send_fix.py"]

MUTANTS: List[Tuple[str, str, str, str, str]] = [
    (
        "S01",
        SUB,
        "            recovered = self._check_uncertain_receipt(signed)\n            if recovered:",
        "            recovered = self._check_uncertain_receipt(signed)\n            if False:",
        "回执查到也 halt (recovered receipt still halts)",
    ),
    (
        "S02",
        SUB,
        "            recovered = self._check_uncertain_receipt(signed)\n            if recovered:",
        "            recovered = self._check_uncertain_receipt(signed)\n            if True:",
        "回执未查到也不 halt (unrecovered receipt does not halt)",
    ),
    (
        "S03",
        SUB,
        "                if (\n                    isinstance(rc_hash, str)\n                    and rc_hash.lower() == tx_hash.lower()\n                    and isinstance(rc_from, str)\n                    and rc_from.lower() == expected_from\n                ):",
        "                if True:",
        "不核对回执 hash/from (does not verify receipt hash and from address)",
    ),
    (
        "S04",
        SUB,
        '        if reason == "transport_error" and self.cfg.send_uncertain_receipt_check_s > 0:',
        '        if reason in ("transport_error", "send_rejected") and self.cfg.send_uncertain_receipt_check_s > 0:',
        "send_rejected 也走回执检查 (send_rejected enters receipt check)",
    ),
    (
        "S05",
        SUB,
        "        acquired = self._send_transport_mutex.acquire(blocking=False)\n        if not acquired:\n            return",
        "        acquired = True",
        "心跳与发送并发 (heartbeat runs concurrently with send)",
    ),
    (
        "S06",
        SUB,
        "                if res.error is not None:\n                    self.send_keepalive_failures += 1\n                    self._send_needs_reconnect = True",
        '                if res.error is not None:\n                    self.send_keepalive_failures += 1\n                    self._send_needs_reconnect = True\n                    self._halt("keepalive_transport_error")',
        "心跳失败引发 halt (heartbeat failure causes halt)",
    ),
    (
        "S07",
        SUB,
        '        if self.cfg.send_keepalive == "on":\n            self._start_keepalive_thread()',
        "        if True:\n            self._start_keepalive_thread()",
        "off 时也起线程 (keepalive thread started even when off)",
    ),
    (
        "S08",
        SUB,
        "                is_idle = (\n                    self._send_last_success_mono is not None\n                    and (now - self._send_last_success_mono) > self.cfg.send_idle_reconnect_s\n                )",
        "                is_idle = (\n                    self._send_last_send_mono is not None\n                    and (now - self._send_last_send_mono) > self.cfg.send_idle_reconnect_s\n                )",
        "闲置阈值判断用错时间 (idle check uses last send time instead of last success)",
    ),
    (
        "S09",
        SUB,
        "            recovered = self._check_uncertain_receipt(signed)",
        '            self._send_transport.post({"jsonrpc": "2.0", "id": 999, "method": "eth_sendRawTransaction", "params": ["0x" + signed.raw.hex()]})\n            recovered = self._check_uncertain_receipt(signed)',
        "回执检查期间重发交易 (rebroadcasts transaction during receipt check)",
    ),
    (
        "S10",
        SUB,
        "            self.send_uncertain_unrecovered += 1",
        "            self.send_uncertain_unrecovered += 1\n            self.in_flight = None",
        "未查到回执时释放了 in_flight (releases in_flight when receipt not found)",
    ),
    (
        "M01",
        SUB,
        "                    and rc_hash.lower() == tx_hash.lower()\n",
        "",
        "回执 transactionHash 未比对 (receipt transactionHash is not compared)",
    ),
    (
        "M04",
        SUB,
        "            if self.clock.monotonic() >= deadline:\n                return False\n            self.clock.sleep(min(self.cfg.receipt_poll_interval_s",
        "            if self.clock.monotonic() >= deadline:\n                return True\n            self.clock.sleep(min(self.cfg.receipt_poll_interval_s",
        "轮询窗口到期返回 True (poll window expiry returns True)",
    ),
    (
        "M05",
        SUB,
        "            except Exception:\n                rc = None\n            if isinstance(rc, dict):",
        "            except Exception:\n                return True\n            if isinstance(rc, dict):",
        "轮询期间读错误当作查到 (read error during poll counts as found)",
    ),
    (
        "M11",
        SUB,
        "            self.send_uncertain_unrecovered += 1\n",
        "            self.send_uncertain_unrecovered += 1\n            if self.governor is not None:\n                self.governor.release_reservation(order_id)\n",
        "未查到回执时释放了 Governor 预留 (Governor reservation released when unrecovered)",
    ),
    (
        "M13",
        SUB,
        "        with self._send_transport_mutex:\n            now = self.clock.monotonic()\n            self._send_last_send_mono = now",
        "        if True:\n            now = self.clock.monotonic()\n            self._send_last_send_mono = now",
        "_send_raw 未持有传输互斥锁 (send_raw does not hold transport mutex)",
    ),
    (
        "M14",
        SUB,
        "    def reset_session(self) -> None:\n        if self._session is not None:\n            try:",
        "    def reset_session(self) -> None:\n        if False:\n            try:",
        "reset_session 是空操作 (reset_session is a no-op)",
    ),
    (
        "N05",
        SUB,
        "        self._state_path = cfg.state_path\n        _ensure_private_dir(os.path.dirname(self._state_path))\n        self._acquire_lock()\n        try:\n            self._load_state()\n            if live and not os.path.lexists(self._state_path):\n                self._write_state()  # creates the file with the binding\n        except BaseException:\n            self.close()\n            raise\n        if self.cfg.send_keepalive == \"on\":\n            self._start_keepalive_thread()",
        "        if self.cfg.send_keepalive == \"on\":\n            self._start_keepalive_thread()\n        self._state_path = cfg.state_path\n        _ensure_private_dir(os.path.dirname(self._state_path))\n        self._acquire_lock()\n        try:\n            self._load_state()\n            if live and not os.path.lexists(self._state_path):\n                self._write_state()  # creates the file with the binding\n        except BaseException:\n            self.close()\n            raise",
        "心跳线程在锁之前启动 (heartbeat thread started before state lock)",
    ),
    (
        "N09c",
        RUN,
        "        if not isinstance(val, (int, float)) or math.isnan(val) or math.isinf(val):\n            problems.append(f\"{name} must be a finite number\")\n",
        "        pass\n",
        "runner validate_config: NaN/inf 校验删除 (runner validate_config: NaN/inf accepted)",
    ),
    (
        "N09d",
        RUN,
        '    if cfg.send_keepalive == "on" and cfg.send_idle_reconnect_s < cfg.send_keepalive_interval_s:\n        problems.append("--send-idle-reconnect-s cannot be less than --send-keepalive-interval-s when send_keepalive is \'on\'")\n',
        "",
        "runner validate_config: idle<interval 校验删除 (runner validate_config: idle<interval accepted)",
    ),
    (
        "N11",
        SUB,
        "                        self.reader.transport.timeout = min(old_timeout, remaining)",
        "                        self.reader.transport.timeout = old_timeout",
        "单次读超时夹紧被删 (per-read timeout clamp removed)",
    ),
    (
        "N16",
        SUB,
        '        flight = self.in_flight or {}\n        self.spent_upper -= int(flight.get("worst_wei", 0))',
        '        _unused = getattr(self, "_send_transport")\n        flight = self.in_flight or {}\n        self.spent_upper -= int(flight.get("worst_wei", 0))',
        "在无关方法里 getattr _send_transport (getattr _send_transport in unrelated method)",
    ),
]


def _copy_tree(work: Path) -> None:
    shutil.copytree(ROOT / "tools", work / "tools", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    for extra in ("config", "contracts"):
        if (ROOT / extra).exists():
            shutil.copytree(ROOT / extra, work / extra, ignore=shutil.ignore_patterns("lib", "out", "cache", ".git"))


def _pytest(work: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider", *TESTS],
        cwd=work,
        env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        timeout=900,
    )


def run_one(m: Tuple[str, str, str, str, str]) -> Tuple[str, str, str]:
    mid, rel, old, new, desc = m
    work = Path(tempfile.mkdtemp(prefix="mutsendfix_"))
    try:
        _copy_tree(work)
        src = (ROOT / rel).read_text(encoding="utf-8")
        if src.count(old) != 1:
            return mid, "INVALID", f"pattern occurs {src.count(old)}x: {desc}"
        (work / rel).write_text(src.replace(old, new), encoding="utf-8")
        p = _pytest(work)
        fails = [ln for ln in p.stdout.splitlines() if ln.startswith("FAILED") or ln.startswith("ERROR")][:1]
        status = "KILLED" if p.returncode == 1 else ("SURVIVED" if p.returncode == 0 else "INVALID")
        return mid, status, desc + (" [" + fails[0][:110] + "]" if fails else (" [rc=%d]" % p.returncode if status == "INVALID" else ""))
    finally:
        shutil.rmtree(work, ignore_errors=True)


def control() -> int:
    work = Path(tempfile.mkdtemp(prefix="mutsendfix_ctl_"))
    try:
        _copy_tree(work)
        p = _pytest(work)
        if p.returncode != 0:
            print(p.stdout[-3000:])
        return p.returncode
    finally:
        shutil.rmtree(work, ignore_errors=True)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default="")
    ap.add_argument("--jobs", type=int, default=8)
    args = ap.parse_args()
    only = {x for x in args.only.split(",") if x}
    c = control()
    print(f"control (unmutated): {'PASS' if c == 0 else 'FAIL'}", flush=True)
    if c != 0:
        return 2
    ms = [m for m in MUTANTS if not only or m[0] in only]
    bad = []
    with ThreadPoolExecutor(max_workers=max(1, args.jobs)) as ex:
        for mid, status, desc in ex.map(run_one, ms):
            print(f"{mid} {status}: {desc}", flush=True)
            if status != "KILLED":
                bad.append(mid)
    print(f"{len(ms)} mutants, {len(ms) - len(bad)} killed; survivors/invalid: {bad or 'none'}", flush=True)
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main())
