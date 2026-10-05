#!/usr/bin/env python3
"""tools/live/mutation_check_presend_journal.py -- Mutation experiments for pre-send intent journal.

Evaluates test coverage by injecting deliberate faults into pre-send journal implementation:
1. PJ01: Intent log skips fsync before send
2. PJ02: Pre-send intent records zero worst_wei
3. PJ03: Recovery skips governor reservation reconstruction
4. PJ04: Uncompleted intents loader ignores completed events (double recovery)
5. PJ05: Completion record written prematurely before post-send persistence completes
6. PJ06: Journal mode still synchronously persists ledger & governor before send (4 fsyncs)
7. PJ07: Strict mode default flipped to journal
8. PJ08: Startup check ignores submitter halted state after journal recovery
9. PJ09: Recovery skips submitter in_flight reconstruction
10. PJ10: Recovery skips submitter spent_upper reconstruction
11. PJ11: Intent log file created with 0666 instead of 0600 permissions
12. PJ12: Recovery skips ledger registration reconstruction
13. PJ13: Engine summary omits presend_durability field
14. PJ14: Submitter state still synchronously persisted before send in journal mode
15. PJ15: Recovery omits submitter n_sent increment (V1)
16. PJ16: finish_presend_recovery prematurely marks unsettled as completed (V3)
17. PJ17: Post-send completed record written with fsync=False (V12)

All mutants must be KILLED (tests fail on mutated code, pass on control).

Usage:
    python3 -m tools.live.mutation_check_presend_journal [--only PJ01,PJ02] [--jobs 3]
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import List, Tuple

ROOT = Path(__file__).resolve().parent.parent.parent
PJ = "tools/live/presend_journal.py"
SUB = "tools/live/live_submitter.py"
RUN = "tools/live/live_runner.py"
ENG = "tools/live/engine.py"
TESTS = ["tools/live/test_presend_journal.py"]

MUTANTS: List[Tuple[str, str, str, str, str]] = [
    (
        "PJ01",
        PJ,
        "                if fsync:\n                    os.fsync(fd)",
        "                if False:\n                    os.fsync(fd)",
        "intent fsync: pre-send intent log append skips os.fsync",
    ),
    (
        "PJ02",
        SUB,
        "            worst_wei=worst,",
        "            worst_wei=0,",
        "accounting: pre-send intent records zero worst_wei",
    ),
    (
        "PJ03",
        PJ,
        "            # 1. Governor reservation reconstruction (idempotent)\n            if governor is not None:",
        "            # 1. Governor reservation reconstruction (idempotent)\n            if False:",
        "recovery: skip governor reservation reconstruction",
    ),
    (
        "PJ04",
        PJ,
        "                elif ev == \"completed\":\n                    completed.add(oid)",
        "                elif ev == \"completed\":\n                    pass  # PJ04: ignore completed",
        "settlement: completed events ignored causing double recovery",
    ),
    (
        "PJ05",
        RUN,
        "            pj = self.presend_journal or (getattr(self.submitter, \"presend_journal\", None) if self.submitter else None)\n            if pj is not None:\n                pj.record_completed(oid, out.tx_hash, fsync=True)",
        "            pj = None  # PJ05: completion marker dropped\n            if False:\n                pj.record_completed(oid, out.tx_hash, fsync=True)",
        "completion timing: completion marker dropped or omitted",
    ),
    (
        "PJ06",
        RUN,
        "                if cfg.presend_durability == \"journal\":\n                    self.ledger.register_order(oid, gas_wei_estimate=worst_wei, worst_loss_usd=worst_usd, target_block=gov_order.target_block, persist=False)",
        "                if False:\n                    self.ledger.register_order(oid, gas_wei_estimate=worst_wei, worst_loss_usd=worst_usd, target_block=gov_order.target_block, persist=False)",
        "fsync count: journal mode still executes pre-send synchronous ledger/governor persist",
    ),
    (
        "PJ07",
        RUN,
        "    presend_durability: str = \"strict\"",
        "    presend_durability: str = \"journal\"",
        "strict baseline: default presend_durability flipped from strict to journal",
    ),
    (
        "PJ08",
        PJ,
        "                    submitter.halted = \"in_flight_unresolved_at_start\"",
        "                    pass  # PJ08: recovery skips setting submitter halted",
        "halt semantics: journal recovery skips setting submitter halted on unresolved in-flight",
    ),
    (
        "PJ09",
        PJ,
        "                    submitter.in_flight = {\n                        \"order_id\": oid,",
        "                    if False:\n                        submitter.in_flight = {\n                            \"order_id\": oid,",
        "recovery: skip submitter in_flight reconstruction",
    ),
    (
        "PJ10",
        PJ,
        "                    submitter.spent_upper += worst_wei",
        "                    pass  # PJ10: skip spent_upper addition",
        "recovery: skip submitter spent_upper reconstruction",
    ),
    (
        "PJ11",
        PJ,
        "            fd = os.open(str(self.path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)",
        "            fd = os.open(str(self.path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666)",
        "file permissions: presend intent log created with 0666 instead of 0600",
    ),
    (
        "PJ12",
        PJ,
        "                if entry is None:\n                    ledger.register_order(",
        "                if False:\n                    ledger.register_order(",
        "recovery: skip ledger order registration reconstruction",
    ),
    (
        "PJ13",
        ENG,
        "            \"presend_durability\": getattr(self.runner.cfg, \"presend_durability\", \"strict\"),",
        "            # PJ13: omit presend_durability from summary",
        "summary: engine summary omits presend_durability field",
    ),
    (
        "PJ14",
        SUB,
        "        if getattr(self, \"_in_charge\", False) and self.cfg.presend_durability == \"journal\":",
        "        if False and self.cfg.presend_durability == \"journal\":",
        "pre-send state: submitter state synchronously persisted before send in journal mode",
    ),
    (
        "PJ15",
        PJ,
        "                    submitter.n_sent += 1\n",
        "                    pass\n",
        "accounting: recover omits submitter n_sent increment (V1)",
    ),
    (
        "PJ16",
        RUN,
        "            if entry and entry.get(\"state\") == \"settled\":\n                pj.record_completed",
        "            if True:\n                pj.record_completed",
        "completion timing: finish_presend_recovery prematurely marks unsettled as completed (V3)",
    ),
    (
        "PJ17",
        RUN,
        "                pj.record_completed(oid, out.tx_hash, fsync=True)",
        "                pj.record_completed(oid, out.tx_hash, fsync=False)",
        "fsync: post-send completed record written with fsync=False (V12)",
    ),
]


def _copy_tree(dst: Path) -> None:
    shutil.copytree(ROOT / "tools", dst / "tools", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    for extra in ("config", "contracts"):
        if (ROOT / extra).exists():
            shutil.copytree(ROOT / extra, dst / extra, ignore=shutil.ignore_patterns("lib", "out", "cache", ".git"))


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
    # Never delete files/dirs; use isolated /private/tmp directories
    work = Path(tempfile.mkdtemp(prefix=f"psj_mut_{mid}_{uuid.uuid4().hex[:6]}_"))
    _copy_tree(work)
    src = (ROOT / rel).read_text(encoding="utf-8")
    if src.count(old) != 1:
        return mid, "INVALID", f"pattern occurs {src.count(old)}x: {desc}"
    (work / rel).write_text(src.replace(old, new, 1), encoding="utf-8")
    p = _pytest(work)
    fails = [ln for ln in p.stdout.splitlines() if ln.startswith("FAILED") or ln.startswith("ERROR")][:1]
    status = "KILLED" if p.returncode == 1 else ("SURVIVED" if p.returncode == 0 else "INVALID")
    return mid, status, desc + (" [" + fails[0][:110] + "]" if fails else (f" [rc={p.returncode}]" if status == "INVALID" else ""))


def control() -> int:
    work = Path(tempfile.mkdtemp(prefix=f"psj_mut_ctl_{uuid.uuid4().hex[:6]}_"))
    _copy_tree(work)
    p = _pytest(work)
    if p.returncode != 0:
        print(p.stdout[-3000:])
    return p.returncode


def main() -> int:
    ap = argparse.ArgumentParser(description="Run mutation check for pre-send intent journal")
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
