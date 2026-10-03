#!/usr/bin/env python3
"""tools/live/mutation_check_latency_trace.py -- Mutation experiments for latency trace,

GIL scheduling, and analyzer.
Ensures that all mutants are KILLED by tools/live/test_latency_trace.py.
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
ENG = "tools/live/engine.py"
RUN = "tools/live/live_runner.py"
TRC = "tools/live/latency_trace.py"
ANZ = "tools/live/analyze_latency_trace.py"
TESTS = ["tools/live/test_latency_trace.py"]

MUTANTS: List[Tuple[str, str, str, str, str]] = [
    ("M01", TRC,
     '    if flag != "on":\n        return None',
     '    if False:\n        return None',
     "off mode still installs latency trace and creates file"),

    ("M02", ENG,
     '        if getattr(args, "latency_trace", "off") == "on":\n            from tools.live import latency_trace\n            self._trace = latency_trace.install(self)',
     '        if True:\n            from tools.live import latency_trace\n            self._trace = latency_trace.install(self)',
     "off mode always invokes install and installs wrappers"),

    ("M03", TRC,
     '        except Exception:\n            self.write_errors += 1',
     '        except Exception:\n            self.write_errors += 1\n            raise',
     "log write exception is raised instead of swallowed"),

    ("M04", TRC,
        '''        send_start_mono, send_start_utc = self._trace.mark_send_start(current_oid)
        res = None
        exc = None
        try:
            res = self._inner.post(payload)''',
        '''        res = None
        exc = None
        try:
            res = self._inner.post(payload)
            send_start_mono, send_start_utc = self._trace.mark_send_start(current_oid)''',
     "send_start timestamp captured at wrong position (after post instead of before)"),

    ("M05", ENG,
     '        if gil_interval is not None:\n            if not (0.0001 <= gil_interval <= 0.005):',
     '        if gil_interval is not None:\n            if False:',
     "GIL switch interval range check (0.0001 <= v <= 0.005) is skipped"),

    ("M06", ENG,
     '        gil_interval = getattr(args, "gil_switch_interval_s", None)',
     '        gil_interval = getattr(args, "gil_switch_interval_s", None) or 0.001',
     "GIL switch interval is called by default with a fallback value"),

    ("M07", ANZ,
     '    status = "OK" if n >= MIN_N else "DEGENERATE"',
     '    status = "OK"',
     "analyzer fails to flag DEGENERATE when n < 20"),
]


def run_one(m: Tuple[str, str, str, str, str], scratch_root: Path) -> Tuple[str, bool, str]:
    mid, rel_file, old_text, new_text, desc = m
    sdir = scratch_root / mid
    if sdir.exists():
        shutil.rmtree(sdir)
    shutil.copytree(ROOT / "tools", sdir / "tools")
    for extra in ("contracts", "config"):
        p = ROOT / extra
        if p.exists():
            shutil.copytree(p, sdir / extra)

    target = sdir / rel_file
    content = target.read_text(encoding="utf-8")
    if content.count(old_text) != 1:
        return mid, False, f"INVALID pattern: found {content.count(old_text)} occurrences in {rel_file}"

    target.write_text(content.replace(old_text, new_text, 1), encoding="utf-8")

    cmd = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"] + TESTS
    env = dict(os.environ)
    env["PYTHONPATH"] = str(sdir)
    res = subprocess.run(cmd, cwd=str(sdir), env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    if res.returncode != 0:
        return mid, True, f"{mid} KILLED: {desc} [{res.stdout.splitlines()[-1] if res.stdout else 'FAILED'}]"
    return mid, False, f"{mid} SURVIVED: {desc}"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--jobs", type=int, default=1)
    args = ap.parse_args()

    scratch = Path(tempfile.mkdtemp(prefix="mut_latinstr_"))
    try:
        # Check control (unmutated)
        cmd = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"] + TESTS
        res = subprocess.run(cmd, cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        if res.returncode != 0:
            print("control (unmutated): FAILED")
            print(res.stdout)
            return 1
        print("control (unmutated): PASS")

        results = []
        if args.jobs > 1:
            with ThreadPoolExecutor(max_workers=args.jobs) as ex:
                results = list(ex.map(lambda m: run_one(m, scratch), MUTANTS))
        else:
            for m in MUTANTS:
                results.append(run_one(m, scratch))

        all_killed = True
        for mid, killed, msg in results:
            print(msg)
            if not killed:
                all_killed = False

        if all_killed:
            print(f"{len(MUTANTS)} mutants, {len(MUTANTS)} killed; survivors/invalid: none")
            return 0
        else:
            print("SOME MUTANTS SURVIVED OR INVALID")
            return 1
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
