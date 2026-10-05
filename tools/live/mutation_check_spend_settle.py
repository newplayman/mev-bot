#!/usr/bin/env python3
"""R20-SPEND-SETTLE: Mutation check for submitter session spend cap settlement.

Validates that each bug / regression (SS01~SS17, N01~N14) is detected and killed by tests in tools/live/test_spend_settle.py:
- SS01 (R03): 回调用 worst 而非 actual (settles using worst instead of actual)
- SS02 (R01): 回执未知也回调 (settles even when receipt is unknown / timed out)
- SS03 (R02): 回调两次 (settles twice / double discount)
- SS04 (R18): 回调未持久化 (settlement state is not persisted to disk)
- SS05 (R07): off 也回调 (settles even when spend_cap_settle_actual is off)
- SS06 (R10): actual 用 gasLimit 而非 gasUsed (actual cost uses gasLimit instead of gasUsed)
- SS07 (R17): 移除负数检查（remove new_spent < 0 halt check, python -O equivalent）
- SS08 (R08): revert 不回调 (does not settle reverted transactions)
- SS09 (R05): 两次写入崩溃非原子 (two-write settle: decrement persisted while in_flight still set)
- SS10 (R06): 先写状态后清 in_flight (in_flight cleared only after state write)
- SS11 (R09): revert 视为免费 (revert treated as free diff=worst)
- SS12 (R11): on 模式跳过 session spend cap 检查 (on disables session spend cap check)
- SS13 (R12): on 模式跳过 Governor 日 gas 限制 (on skips Governor daily gas cap)
- SS14 (R13): on 模式跳过 Governor 单笔 trade gas 限制 (on skips Governor per-trade gas cap)
- SS15 (R14): on 模式 cap 检查忽略新单 worst (on ignores new order's worst in cap check)
- SS16 (R16): actual > worst 时夹紧为 0 释放而非 halt (actual clamped to <= worst)
- SS17 (W13): 允许非正 gas 指标回执 (skip gasUsed / effectiveGasPrice > 0 check)
- N01~N14: 复审第2轮新增变异 (overage tolerance, negative bounds, memory-only halt, missing worst_wei, etc.)

Usage:
    python3 -m tools.live.mutation_check_spend_settle [--only SS01,SS02] [--jobs 3]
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
TESTS = ["tools/live/test_spend_settle.py"]

MUTANTS: List[Tuple[str, str, str, str, str]] = [
    (
        "SS01",
        SUB,
        "                    diff = worst - actual_fee",
        "                    diff = worst - worst",
        "回调用 worst 而非 actual (settles using worst instead of actual)",
    ),
    (
        "SS02",
        SUB,
        "            if self.clock.monotonic() >= deadline:\n                return None",
        "            if self.clock.monotonic() >= deadline:\n                if self.cfg.spend_cap_settle_actual == \"on\" and self.in_flight is not None:\n                    self.spent_upper -= int(self.in_flight.get(\"worst_wei\", 0))\n                return None",
        "回执未知也回调 (settles even when receipt is unknown / timed out)",
    ),
    (
        "SS03",
        SUB,
        "                    self.spent_upper -= diff",
        "                    self.spent_upper -= diff * 2",
        "回调两次 (settles twice / double discount)",
    ),
    (
        "SS04",
        SUB,
        "                self.in_flight = None\n                self._write_state()\n                return parsed",
        "                self.in_flight = None\n                # self._write_state()\n                return parsed",
        "回调未持久化 (settlement state is not persisted to disk)",
    ),
    (
        "SS05",
        SUB,
        "                if self.cfg.spend_cap_settle_actual == \"on\":\n",
        "                if True:\n",
        "off 也回调 (settles even when spend_cap_settle_actual is off)",
    ),
    (
        "SS06",
        SUB,
        "                        \"gas_used\": _hex_int(rc.get(\"gasUsed\")),\n",
        "                        \"gas_used\": 700000,\n",
        "actual 用 gasLimit 而非 gasUsed (actual cost uses gasLimit instead of gasUsed)",
    ),
    (
        "SS07",
        SUB,
        "                    new_spent = self.spent_upper - diff\n                    if new_spent < 0:\n                        self._halt(\"spend_settle_negative\")\n                        raise SubmitterHalted(f\"spend_settle_negative: {new_spent}\")",
        "                    new_spent = self.spent_upper - diff",
        "R17: 移除负数检查 (remove new_spent < 0 halt check, python -O equivalent)",
    ),
    (
        "SS08",
        SUB,
        "                if self.cfg.spend_cap_settle_actual == \"on\":\n",
        "                if self.cfg.spend_cap_settle_actual == \"on\" and parsed[\"status\"] == 1:\n",
        "revert 不回调 (does not settle reverted transactions)",
    ),
    (
        "SS09_R05",
        SUB,
        "                    self.spent_upper -= diff\n",
        "                    self.spent_upper -= diff\n                    self._write_state()\n",
        "R05: 两次写入崩溃非原子 (decrement persisted while in_flight still set)",
    ),
    (
        "SS10_R06",
        SUB,
        "                self.in_flight = None\n                self._write_state()\n                return parsed",
        "                self._write_state()\n                self.in_flight = None\n                return parsed",
        "R06: 写状态后再清 in_flight (disk keeps in_flight with decremented spend)",
    ),
    (
        "SS11_R09",
        SUB,
        "                    diff = worst - actual_fee\n",
        "                    diff = worst - actual_fee if parsed[\"status\"] == 1 else worst\n",
        "R09: revert 视为免费 (revert treated as free diff=worst)",
    ),
    (
        "SS12_R11",
        SUB,
        "        if self.spent_upper + worst > self.cfg.max_spend_wei:\n",
        "        if self.cfg.spend_cap_settle_actual != \"on\" and self.spent_upper + worst > self.cfg.max_spend_wei:\n",
        "R11: on 模式跳过 session spend cap 检查",
    ),
    (
        "SS13_R12",
        SUB,
        "            if used + worst > gc.max_gas_wei_per_day:\n",
        "            if self.cfg.spend_cap_settle_actual != \"on\" and used + worst > gc.max_gas_wei_per_day:\n",
        "R12: on 模式跳过 Governor 日 gas 限制",
    ),
    (
        "SS14_R13",
        SUB,
        "            if worst > gc.max_gas_wei_per_trade:\n",
        "            if self.cfg.spend_cap_settle_actual != \"on\" and worst > gc.max_gas_wei_per_trade:\n",
        "R13: on 模式跳过 Governor 单笔 trade gas 限制",
    ),
    (
        "SS15_R14",
        SUB,
        "        if self.spent_upper + worst > self.cfg.max_spend_wei:\n",
        "        if self.spent_upper + (0 if self.cfg.spend_cap_settle_actual == \"on\" else worst) > self.cfg.max_spend_wei:\n",
        "R14: on 模式 cap 检查忽略新单 worst",
    ),
    (
        "SS16_R16",
        SUB,
        "                    if diff < 0:\n                        logger.warning(\n                            \"receipt actual cost %d exceeds worst %d for order %s; halting without negative refund\",\n                            actual_fee, worst, self.in_flight.get(\"order_id\"),\n                        )\n                        self._halt(\"malformed_receipt\")\n                        raise SubmitterHalted(\"malformed receipt: actual cost exceeds worst\")",
        "                    diff = max(0, diff)",
        "R16: actual > worst 时夹紧为 0 释放而非 halt (actual clamped to <= worst)",
    ),
    (
        "SS17_W13",
        SUB,
        "                    gas_u = parsed[\"gas_used\"]\n                    eff_p = parsed[\"effective_gas_price\"]\n                    if gas_u <= 0 or eff_p <= 0:\n                        self._halt(\"malformed_receipt\")\n                        raise SubmitterHalted(\"malformed receipt: non-positive gas metrics\")",
        "                    pass",
        "W13: 允许非正 gas 指标回执 (skip gasUsed / effectiveGasPrice > 0 check)",
    ),
    (
        "N01",
        SUB,
        "                    if diff < 0:\n",
        "                    if diff < -(10**12):\n",
        "N01: over-worst 容忍 1e12 (tolerate small overage: diff < -1e12)",
    ),
    (
        "N02",
        SUB,
        "if new_spent < 0:",
        "if new_spent < -1:",
        "N02: negative guard 容忍 -1 (new_spent < -1)",
    ),
    (
        "N03",
        SUB,
        "                        self._halt(\"malformed_receipt\")\n                        raise SubmitterHalted(\"malformed receipt: actual cost exceeds worst\")",
        "                        raise SubmitterHalted(\"malformed receipt: actual cost exceeds worst\")",
        "N03: over-worst 分支 raise 但不 _halt",
    ),
    (
        "N04",
        SUB,
        "                        self._halt(\"malformed_receipt\")\n                        raise SubmitterHalted(\"malformed receipt: actual cost exceeds worst\")",
        "                        self._halt(\"malformed_receipt\")\n                        self.in_flight = None\n                        raise SubmitterHalted(\"malformed receipt: actual cost exceeds worst\")",
        "N04: over-worst 分支先清 in_flight",
    ),
    (
        "N05",
        SUB,
        "                    new_spent = self.spent_upper - diff\n",
        "                    new_spent = self.spent_upper - diff\n                    self.spent_upper -= diff\n",
        "N05: 先 mutate 再检查 (spent_upper -= diff before negative guard)",
    ),
    (
        "N06",
        SUB,
        "if gas_u <= 0 or eff_p <= 0:",
        "if gas_u <= 0 and eff_p <= 0:",
        "N06: gas guard 使用 and 代替 or",
    ),
    (
        "N07",
        SUB,
        "                        self._halt(\"malformed_receipt\")\n                        raise SubmitterHalted(\"malformed receipt: actual cost exceeds worst\")",
        "                        self.halted = self.halted or \"malformed_receipt\"\n                        raise SubmitterHalted(\"malformed receipt: actual cost exceeds worst\")",
        "N07: over-worst 分支仅内存 halt (不落盘)",
    ),
    (
        "N08",
        RUN,
        "                    self._event(\"startup_recovered_submitter_in_flight\", order_id=oid, tx_hash=txh)\n                if self.cfg.spend_cap_settle_actual == \"on\":\n                    settle_info = parsed.get(\"spend_settled\")",
        "                    self._event(\"startup_recovered_submitter_in_flight\", order_id=oid, tx_hash=txh)\n                if False:\n                    settle_info = parsed.get(\"spend_settled\")",
        "N08: 启动恢复 spend_settled journal 关闭",
    ),
    (
        "N09",
        SUB,
        "seen_hash.lower() != tx_hash",
        "False",
        "N09: 回执 tx hash 校验去掉",
    ),
    (
        "N10",
        SUB,
        "                    if diff < 0:\n",
        "                    if diff <= 0:\n",
        "N10: 边界 actual == worst 也 halt (diff <= 0)",
    ),
    (
        "N11",
        SUB,
        "if new_spent < 0:",
        "if new_spent <= 0:",
        "N11: 边界 new_spent == 0 也 halt (new_spent <= 0)",
    ),
    (
        "N12",
        SUB,
        "                        self._halt(\"malformed_receipt\")\n                        raise SubmitterHalted(\"malformed receipt: actual cost exceeds worst\")",
        "                        self._halt(\"malformed_receipt\")\n                        diff = 0",
        "N12: over-worst 分支夹紧为 0 后继续结算 (不 raise)",
    ),
    (
        "N13",
        SUB,
        "worst = int(self.in_flight.get(\"worst_wei\", 0))",
        "worst = int(self.in_flight.get(\"worst_wei\", parsed[\"actual_cost_wei\"]))",
        "N13: in_flight 缺 worst_wei 时默认 actual (default 0 -> actual)",
    ),
    (
        "N14",
        SUB,
        "if gas_u <= 0 or eff_p <= 0:",
        "if eff_p <= 0:",
        "N14: gas guard 去掉 gasUsed 项 (eff price only)",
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
    work = Path(tempfile.mkdtemp(prefix="mutspendsettle_"))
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
    work = Path(tempfile.mkdtemp(prefix="mutspendsettle_ctl_"))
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
    ap.add_argument("--jobs", type=int, default=3)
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
