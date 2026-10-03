#!/usr/bin/env python3
"""Mutation testing for live execution-side hook allowlist planning (R20).
Mutants M5, M6, M7, M8, M9, M10, M14, M15 against tools/live/test_hook_plan.py.
Every mutant must be KILLED.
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
TESTS = ["tools/live/test_hook_plan.py"]

MUTANTS: List[Tuple[str, str, str, str, str]] = [
    # M5: LivePlanConfig.allowed_v4_hooks initialized non-empty by default
    ("M5", "tools/live/live_plan.py",
     'allowed_v4_hooks: Mapping[str, HookGate] = field(default_factory=dict)',
     'allowed_v4_hooks: Mapping[str, HookGate] = field(default_factory=lambda: {"0xd405e0df" + "f2d0cc7eaa48b3aec2e3f2456c072000": HookGate(extra_gas=0, gate=False)})',
     "M5: LivePlanConfig.allowed_v4_hooks initialized non-empty by default"),

    # M6: live_plan allows unallowlisted hooks (simulating permissive or)
    ("M6", "tools/live/live_plan.py",
     'if info.hooks != ZERO_ADDRESS and not cfg.allow_hooked_v4:\n                hook_lower = info.hooks.lower()\n                if hook_lower not in allowed_hooks:',
     'if info.hooks != ZERO_ADDRESS and not cfg.allow_hooked_v4:\n                hook_lower = info.hooks.lower()\n                if False:',
     "M6: live_plan allows unallowlisted hooks (simulating permissive or)"),

    # M7: classify_leg parses fee from leg[32:64] instead of leg[64:96]
    ("M7", "tools/live/live_plan.py",
     'fee=int.from_bytes(leg[64:96], "big"),',
     'fee=int.from_bytes(leg[32:64], "big"),',
     "M7: classify_leg parses fee from leg[32:64] instead of leg[64:96]"),

    # M8: extra_gas not included in minProfit
    ("M8", "tools/live/live_plan.py",
     'gas_limit += extra_gas_total',
     'gas_limit += 0',
     "M8: extra_gas not included in minProfit calculation"),

    # M9: _fast_gas_limit ignores extra_gas
    ("M9", "tools/live/live_runner.py",
     'if extra_gas > 0:\n            return max(1, math.ceil((int(self.plan_cfg.gas_limit_est) + int(extra_gas)) * self.cfg.gas_limit_multiplier))',
     'if False and extra_gas > 0:\n            return max(1, math.ceil((int(self.plan_cfg.gas_limit_est) + int(extra_gas)) * self.cfg.gas_limit_multiplier))',
     "M9: _fast_gas_limit ignores extra_gas"),

    # M10: needs_gate=True orders incorrectly take v2_guard path
    ("M10", "tools/live/live_runner.py",
     'if cfg.v2_guard_replaces_gate:\n            if not getattr(pr, "needs_gate", False):',
     'if cfg.v2_guard_replaces_gate:\n            if True:',
     "M10: needs_gate=True orders incorrectly take v2_guard path"),

    # M14: rejecting allow_hooked_v4=True and allowed_v4_hooks coexistence
    ("M14", "tools/live/limits.py",
     'plan = raw.get("plan") or {}\n    allowed_v4_hooks = _parse_allowed_v4_hooks(plan.get("allowed_v4_hooks"), path)',
     'plan = raw.get("plan") or {}\n    if bool(plan.get("allow_hooked_v4")) and plan.get("allowed_v4_hooks"):\n        raise LimitsError("cannot specify both allow_hooked_v4 and allowed_v4_hooks")\n    allowed_v4_hooks = _parse_allowed_v4_hooks(plan.get("allowed_v4_hooks"), path)',
     "M14: rejecting allow_hooked_v4=True and allowed_v4_hooks coexistence"),

    # M15: allowed hooks takes union instead of intersection
    ("M15", "tools/live/live_runner.py",
     '            for hook_addr in shadow_policy.hooks:\n                h_lower = hook_addr.lower()\n                if h_lower in signed_hooks:\n                    effective_allowed_v4_hooks[h_lower] = signed_hooks[h_lower]',
     '            for hook_addr in shadow_policy.hooks:\n                h_lower = hook_addr.lower()\n                effective_allowed_v4_hooks[h_lower] = signed_hooks.get(h_lower, HookGate(extra_gas=0, gate=False))',
     "M15: allowed hooks takes union instead of intersection"),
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
        timeout=300,
    )


def run_one(m: Tuple[str, str, str, str, str]) -> Tuple[str, str, str]:
    mid, rel, old, new, desc = m
    work = Path(tempfile.mkdtemp(prefix="mutlp_"))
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
    work = Path(tempfile.mkdtemp(prefix="mutlp_ctl_"))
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
    ap.add_argument("--jobs", type=int, default=6)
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
