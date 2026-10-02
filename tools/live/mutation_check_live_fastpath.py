#!/usr/bin/env python3
"""R20-LIVE-SPEED --live-fast-path: mutation experiments (the fast path of the real send path, the fixed gas limit, the single pinned gate,
the token bucket, and the "never in simulate / dry_sign" scope).

Copies ``tools/`` (+ config, contracts) to a temp dir per mutant (the working tree is NEVER modified), applies ONE mutation to the copy, runs
the offline test files against it and requires the run to FAIL. Exit code 0 only if the unmutated control passes and every mutant is killed
(a pattern that does not occur exactly once is INVALID, never a kill).

    python3 -m tools.live.mutation_check_live_fastpath [--only FP01,FP05] [--jobs 4]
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
RUN = "tools/live/live_runner.py"
FAST = "tools/live/fast_read.py"
TESTS = [
    "tools/live/test_live_fast_path.py", "tools/live/test_live_runner.py", "tools/live/test_live_runner_review.py",
    "tools/live/test_live_runner_speed.py", "tools/live/test_live_core_safety.py",
]

GATE_CALL = "        gate = self._simulate(pr.sim_calldata or pr.calldata, hex(self._max_head), estimate=False)\n        if gate.head_unavailable:"
MARGIN = ("        send_head = max(send_head, self._max_head)\n        block_margin = int(plan.max_block_number) - send_head\n"
          "        deadline_margin = float(plan.deadline) - self.clock.utc_epoch()\n        m.block_margin.append(float(block_margin))\n"
          "        m.deadline_margin_s.append(deadline_margin)\n        if block_margin < cfg.min_block_margin or deadline_margin < cfg.min_deadline_margin_s:")

# (id, file, old text (must occur exactly once), new text, description)
MUTANTS: List[Tuple[str, str, str, str, str]] = [
    ("FP01", RUN, '        if gate.cls != OK_PROFIT:\n            m.skipped_dead_at_latest += 1\n            self._journal(oid, "skipped_dead_at_latest", cls=gate.cls, reason=gate.reason[:160], head=send_head, fast_path=True)',
     '        if False:\n            m.skipped_dead_at_latest += 1\n            self._journal(oid, "skipped_dead_at_latest", cls=gate.cls, reason=gate.reason[:160], head=send_head, fast_path=True)',
     "the final gate is skipped: a non-OK_PROFIT gate still goes to the submitter"),
    ("FP02", RUN, GATE_CALL, GATE_CALL.replace("hex(self._max_head)", '"latest"'), "the gate is not pinned to the highest head seen (`latest`)"),
    ("FP03", RUN, "        return max(1, math.ceil(int(self.plan_cfg.gas_limit_est) * self.cfg.gas_limit_multiplier))",
     "        return max(1, math.ceil(int(self.plan_cfg.gas_limit_est) * self.cfg.gas_limit_multiplier * 10))", "the fixed gas_limit is 10x too big (over the cap)"),
    ("FP04", RUN, "        gov_units = fixed_gas_limit if fp else gas_est_plan", "        gov_units = gas_est_plan",
     "the Governor sees the plan estimate, not the fixed gas limit that is signed (max_gas_wei_per_trade bypass)"),
    ("FP05", RUN, "        self.fast_path: bool = bool(cfg.live_fast_path) and cfg.mode in FAST_PATH_MODES", "        self.fast_path: bool = bool(cfg.live_fast_path)",
     "the fast path leaks into simulate mode"),
    ("FP06", RUN, 'FAST_PATH_MODES = ("refuse", "live")', 'FAST_PATH_MODES = ("dry_sign", "refuse", "live")', "the fast path leaks into dry_sign mode"),
    ("FP07", RUN, "                if head <= 0 or (qb0 is not None and head < qb0):", "                if True:", "eth_blockNumber is read for every order (not only while the head is below N)"),
    ("FP08", RUN, "GAS_PRICE_TTL_S = 2.0", "GAS_PRICE_TTL_S = 0.0", "the gas price is read for every order (no 2 s cache)"),
    ("FP09", RUN, GATE_CALL, GATE_CALL.replace("estimate=False", "estimate=True"), "the fast path still asks eth_estimateGas"),
    ("FP10", FAST, "FAST_PATH_BURST = 6", "FAST_PATH_BURST = 1", "the token bucket has no burst"),
    ("FP11", RUN, "inner, cfg.fast_read_max_rps, self.clock, burst=fast_read.FAST_PATH_BURST if self.fast_path else None)",
     "inner, cfg.fast_read_max_rps, self.clock, burst=fast_read.FAST_PATH_BURST)", "the token bucket is used without the flag too"),
    ("FP12", RUN, MARGIN, MARGIN[:-len("        if block_margin < cfg.min_block_margin or deadline_margin < cfg.min_deadline_margin_s:")]
     + "        if False:", "the fast tail does not check the window margins after the gate"),
    ("FP13", RUN, '        if gate.head_unavailable:\n            self._skip_gate_head_unavailable(oid, gate, "latest_gate")\n            return\n        m.latest_gate_classes[gate.cls] += 1\n        self._write_sim_record',
     '        if False:\n            self._skip_gate_head_unavailable(oid, gate, "latest_gate")\n            return\n        m.latest_gate_classes[gate.cls] += 1\n        self._write_sim_record',
     "an unavailable gate block is not a skip in the fast path"),
    ("FP14", RUN, "send_head, gas_limit, max_fee, observed, bal, worst_wei, worst_usd, eth_usd)", "send_head, gas_limit + 1, max_fee, observed, bal, worst_wei, worst_usd, eth_usd)",
     "the signed gas limit is not the fixed one"),
    ("FP15", RUN, "                self._fp_reads_end = self.budget.calls  # fast path", "                pass  # fast path",
     "the pre-send read count also counts the receipt polling"),
    ("FP16", RUN, "        worst_wei = max_fee * gas_limit  # (the fixed gas limit that is signed)\n        worst_usd = worst_wei / 1e18 * eth_usd\n        self._submit(",
     "        worst_wei = int(self.plan_cfg.gas_limit_est) * max_fee  # (the fixed gas limit that is signed)\n        worst_usd = worst_wei / 1e18 * eth_usd\n        self._submit(",
     "the in-flight worst-case loss is priced on the plan estimate, not on the signed gas limit"),
    ("FP17", RUN, "        if self.fast_path:\n            return CALLS_PER_ORDER_FAST[self.cfg.mode]", "        if False:\n            return CALLS_PER_ORDER_FAST[self.cfg.mode]",
     "the fast path keeps the old per-order RPC budget"),
    ("FP18", RUN, "        if self.fast_path:\n            self.m.fp_observe_to_sign_ms.append((done - observed) * 1000.0)", "        if False:\n            self.m.fp_observe_to_sign_ms.append((done - observed) * 1000.0)",
     "observe_to_sign of the fast path is not recorded"),
    ("FP19", RUN, "            m.fp_orders += 1\n", "            pass\n", "fast-path orders are not counted"),
    ("FP20", FAST, "                if self._tokens < 1.0 - 1e-9:", "                if False:", "the token bucket never limits"),
]


def _tests(root: Path) -> List[str]:
    return TESTS


def run_one(m: Tuple[str, str, str, str, str]) -> Tuple[str, str, str]:
    mid, rel, old, new, desc = m
    work = Path(tempfile.mkdtemp(prefix="mutfp_"))
    try:
        shutil.copytree(ROOT / "tools", work / "tools", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        for extra in ("config", "contracts"):
            if (ROOT / extra).exists():
                shutil.copytree(ROOT / extra, work / extra, ignore=shutil.ignore_patterns("lib", "out", "cache", ".git"))
        src = (ROOT / rel).read_text()
        if src.count(old) != 1:
            return mid, "INVALID", f"pattern occurs {src.count(old)}x: {desc}"
        (work / rel).write_text(src.replace(old, new))
        p = subprocess.run([sys.executable, "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider", *_tests(work)], cwd=work,
                           env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=900)
        fails = [ln for ln in p.stdout.splitlines() if ln.startswith("FAILED")][:1]
        status = "KILLED" if p.returncode == 1 else ("SURVIVED" if p.returncode == 0 else "INVALID")
        return mid, status, desc + (" [" + fails[0][7:100] + "]" if fails else "")
    finally:
        shutil.rmtree(work, ignore_errors=True)


def control() -> int:
    work = Path(tempfile.mkdtemp(prefix="mutfp_ctl_"))
    try:
        shutil.copytree(ROOT / "tools", work / "tools", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        for extra in ("config", "contracts"):
            if (ROOT / extra).exists():
                shutil.copytree(ROOT / extra, work / extra, ignore=shutil.ignore_patterns("lib", "out", "cache", ".git"))
        return subprocess.run([sys.executable, "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider", *_tests(work)], cwd=work,
                              env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True).returncode
    finally:
        shutil.rmtree(work, ignore_errors=True)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default="")
    ap.add_argument("--jobs", type=int, default=4)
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
