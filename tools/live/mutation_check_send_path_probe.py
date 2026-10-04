#!/usr/bin/env python3
"""
tools/live/mutation_check_send_path_probe.py -- Mutation testing for send_path_probe.py.

Verifies that every safety rule in tools/live/send_path_probe.py is enforced:
if any safety check is weakened or deleted, the offline test suite MUST fail.

Usage:
    python3 -m tools.live.mutation_check_send_path_probe [--jobs 3] [--only M01,M05]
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
PROBE_FILE = "tools/live/send_path_probe.py"
TEST_FILES = ["tools/live/test_send_path_probe.py"]

MUTANTS: List[Tuple[str, str, str, str, str]] = [
    (
        "M01",
        PROBE_FILE,
        "if per_path > ABSOLUTE_MAX_PER_PATH:",
        "if False:",
        "drop per_path absolute ceiling check (40)",
    ),
    (
        "M02",
        PROBE_FILE,
        "if max_total_spend_wei > ABSOLUTE_MAX_TOTAL_SPEND_WEI:",
        "if False:",
        "drop max_total_spend_wei absolute ceiling check (1e15 wei)",
    ),
    (
        "M03",
        PROBE_FILE,
        "if kill_file_present(exp):",
        "if False:",
        "drop kill file present check",
    ),
    (
        "M04",
        PROBE_FILE,
        "if pids:",
        "if False:",
        "drop live engine running check",
    ),
    (
        "M05",
        PROBE_FILE,
        'raise ReceiptTimeout(f"Receipt for {tx_hash} timed out after {self.receipt_timeout_s}s")',
        'return {}',
        "drop receipt timeout halt",
    ),
    (
        "M06",
        PROBE_FILE,
        "if len(executed) > 0:",
        "if False:",
        "drop ArbExecuted fund swap check in receipt",
    ),
    (
        "M07",
        PROBE_FILE,
        "if len(skipped) == 0:",
        "if False:",
        "drop ArbSkipped event check in receipt",
    ),
    (
        "M08",
        PROBE_FILE,
        "if self.cumulative_spent_wei >= self.max_total_spend_wei:",
        "if False:",
        "drop cumulative spend cap halt check",
    ),
    (
        "M09",
        PROBE_FILE,
        "if host not in allowed_hosts:",
        "if False:",
        "drop endpoint host allow-list check",
    ),
    (
        "M10",
        PROBE_FILE,
        'if res.result != "0x":',
        "if False:",
        "drop eth_call simulation result check (accepts non-0x / revert)",
    ),
    (
        "M11",
        PROBE_FILE,
        "if is_429:",
        "if False:",
        "drop Eira 429 rate limit backoff retry",
    ),
    (
        "M12",
        PROBE_FILE,
        'if isinstance(err, dict) and err.get("code") == -32006:',
        "if False:",
        "drop Eira -32006 already submitted handling",
    ),
    (
        "M13",
        PROBE_FILE,
        "if mode != 0o600:",
        "if False:",
        "drop secret file mode 0600 permissions check",
    ),
    (
        "M14",
        PROBE_FILE,
        "if p.is_symlink():",
        "if False:",
        "drop secret file symlink check",
    ),
]


def run_one_mutant(
    mid: str,
    target_rel: str,
    old_text: str,
    new_text: str,
    desc: str,
    test_args: List[str],
) -> Tuple[str, bool, str]:
    """Runs a single mutant in an isolated temporary directory."""
    with tempfile.TemporaryDirectory(prefix=f"probe_mut_{mid}_") as tmpdir:
        tmp_root = Path(tmpdir)
        # Copy tools directory
        shutil.copytree(ROOT / "tools", tmp_root / "tools", symlinks=True)

        target_file = tmp_root / target_rel
        content = target_file.read_text(encoding="utf-8")
        if old_text not in content:
            return mid, False, f"INVALID: pattern not found in {target_rel}"
        if content.count(old_text) != 1:
            return mid, False, f"INVALID: pattern occurs {content.count(old_text)} times, expected 1"

        mutated = content.replace(old_text, new_text, 1)
        target_file.write_text(mutated, encoding="utf-8")

        # Run pytest inside the mutated copy
        cmd = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"] + test_args
        env = dict(os.environ)
        env["PYTHONPATH"] = str(tmp_root)

        res = subprocess.run(
            cmd,
            cwd=str(tmp_root),
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )

        out = res.stdout + res.stderr
        # Killed only if pytest exited with non-zero exit code and reported failure
        if res.returncode == 1 and ("failed" in out.lower() or "failure" in out.lower() or "error" in out.lower()):
            # Find which test killed it
            failed_tests = []
            for line in out.splitlines():
                if "FAILED" in line:
                    parts = line.split()
                    for p in parts:
                        if "::" in p:
                            failed_tests.append(p.split("::")[-1])
            test_str = f" [{', '.join(failed_tests[:2])}]" if failed_tests else ""
            return mid, True, f"{mid} KILLED: {desc}{test_str}"
        elif res.returncode == 0:
            return mid, False, f"{mid} SURVIVED: {desc} (tests unexpectedly passed)"
        else:
            return mid, False, f"{mid} INVALID: pytest exited with code {res.returncode}\n{out[:300]}"


def main(argv: List[str] = None) -> int:
    parser = argparse.ArgumentParser(description="Mutation check for send_path_probe.py")
    parser.add_argument("--jobs", "-j", type=int, default=3, help="Parallel worker threads")
    parser.add_argument("--only", default=None, help="Comma-separated mutant IDs to run")
    args = parser.parse_args(argv)

    mutants = MUTANTS
    if args.only:
        allowed = set(args.only.split(","))
        mutants = [m for m in mutants if m[0] in allowed]

    print(f"Running {len(mutants)} mutation checks on send_path_probe.py (jobs={args.jobs})...")

    # 1. First run control (unmutated tests must pass)
    control_cmd = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"] + TEST_FILES
    control_res = subprocess.run(control_cmd, cwd=str(ROOT), capture_output=True, text=True, check=False)
    if control_res.returncode != 0:
        print("ERROR: Control run failed before mutation testing!")
        print(control_res.stdout + control_res.stderr)
        return 2

    # 2. Run mutants in thread pool
    results = []
    with ThreadPoolExecutor(max_workers=args.jobs) as ex:
        futures = [
            ex.submit(run_one_mutant, mid, rel, old, new, desc, TEST_FILES)
            for mid, rel, old, new, desc in mutants
        ]
        for f in futures:
            results.append(f.result())

    # Sort by mutant ID
    results.sort(key=lambda x: x[0])

    killed = sum(1 for _, ok, _ in results if ok)
    total = len(results)

    for _, ok, msg in results:
        print(msg)

    print(f"\n{killed} mutants, {killed} killed; survivors/invalid: {total - killed}")
    return 0 if killed == total else 1


if __name__ == "__main__":
    sys.exit(main())
