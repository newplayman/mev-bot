#!/usr/bin/env python3
"""R20-DURABILITY: mutation experiments for durability mode (strict vs deferred_aux).

Copies ``tools/`` (+ config, contracts) to a temp dir per mutant (working tree is NEVER modified),
applies ONE mutation to the copy and runs tools/live/test_durability.py against it;
the run must FAIL (= the mutant is KILLED).

    python3 -m tools.live.mutation_check_durability [--only D01,D02] [--jobs 8]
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
DUR = "tools/live/durability.py"
RUN = "tools/live/live_runner.py"
SUB = "tools/live/live_submitter.py"
LED = "tools/live/receipt_ledger.py"
GOV = "tools/live/governor.py"
TESTS = ["tools/live/test_durability.py"]

MUTANTS: List[Tuple[str, str, str, str, str]] = [
    (
        "D01",
        SUB,
        "        with os.fdopen(fd, \"w\", encoding=\"utf-8\") as f:\n            fd = -1\n            f.write(text)\n            f.flush()\n            os.fsync(f.fileno())",
        "        with os.fdopen(fd, \"w\", encoding=\"utf-8\") as f:\n            fd = -1\n            f.write(text)\n            f.flush()\n            pass  # D01: submitter state fsync deferred/skipped",
        "state durability: submitter state fsync skipped or deferred under deferred_aux",
    ),
    (
        "D02",
        DUR,
        "            if self.mode == MODE_STRICT:\n                os.fsync(fd)\n            else:",
        "            if False:  # D02: strict mode also defers\n                os.fsync(fd)\n            else:",
        "durability mode: strict mode defers auxiliary log fsyncs instead of syncing immediately",
    ),
    (
        "D03",
        RUN,
        "            self._fp_reads0 = self._fp_reads_end = None\n            if hasattr(self, \"durability\"):\n                self.durability.flush()",
        "            self._fp_reads0 = self._fp_reads_end = None\n            pass  # D03: flush not performed when order ends / rejected",
        "flush discipline: deferred fsyncs are not flushed when order is rejected or processing ends",
    ),
    (
        "D04",
        RUN,
        "    def finish(self) -> None:\n        \"\"\"The end of run(): book what is still in flight as unresolved, write runner_summary.json, close budget / submitter.\"\"\"\n        if hasattr(self, \"durability\"):\n            self.durability.flush()",
        "    def finish(self) -> None:\n        \"\"\"The end of run(): book what is still in flight as unresolved, write runner_summary.json, close budget / submitter.\"\"\"\n        pass  # D04: durability flush skipped at finish",
        "finish discipline: durability flush skipped when runner finishes",
    ),
    (
        "D05",
        RUN,
        "        try:\n            os.write(fd, line.encode())\n            if hasattr(self, \"durability\"):",
        "        try:\n            if hasattr(self, \"durability\") and self.durability.mode == MODE_STRICT: os.write(fd, line.encode())\n            if hasattr(self, \"durability\"):",
        "immediate write: deferred_aux defers OS write and flush until later instead of immediate write",
    ),
    (
        "D06",
        RUN,
        "        self._write_sim_record(oid, order, pr, gate, send_head, gas_price, eth_usd=eth_usd, quote_block=quote_block,\n                               head_first=head_first, head_lag=head_lag, wait_ms=wait_ms, sim_q=None, sim_l=gate)",
        "        pass  # D06: simulate record write skipped or swapped after send",
        "write ordering: simulate record writing order broken relative to order submission",
    ),
    (
        "D07",
        LED,
        "            self._append_line(record)\n            self._apply(record)",
        "            self._apply(record)\n            self._append_line(record)",
        "ledger discipline: memory state mutated before appending and fsyncing JSONL log",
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
    work = Path(tempfile.mkdtemp(prefix="mutdurab_"))
    try:
        _copy_tree(work)
        src = (ROOT / rel).read_text()
        if src.count(old) != 1:
            return mid, "INVALID", f"pattern occurs {src.count(old)}x: {desc}"
        (work / rel).write_text(src.replace(old, new))
        p = _pytest(work)
        fails = [ln for ln in p.stdout.splitlines() if ln.startswith("FAILED") or ln.startswith("ERROR")][:1]
        status = "KILLED" if p.returncode == 1 else ("SURVIVED" if p.returncode == 0 else "INVALID")
        return mid, status, desc + (" [" + fails[0][:110] + "]" if fails else (f" [rc={p.returncode}]" if status == "INVALID" else ""))
    finally:
        shutil.rmtree(work, ignore_errors=True)


def control() -> int:
    work = Path(tempfile.mkdtemp(prefix="mutdurab_ctl_"))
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
