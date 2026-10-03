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
        "        with os.fdopen(fd, \"w\", encoding=\"utf-8\") as f:\n            fd = -1\n            f.write(text)\n            f.flush()\n            _d = getattr(self.governor, 'durability', None)\n            if not (_d is not None and _d.mode == 'deferred_aux'):\n                os.fsync(f.fileno())",
        "state durability: submitter state fsync skipped or deferred under deferred_aux",
    ),
    (
        "D02",
        DUR,
        "        if self.mode == MODE_STRICT:\n            os.fsync(fd)\n        else:",
        "        if False:  # D02: strict mode also defers\n            os.fsync(fd)\n        else:",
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
        "        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND | getattr(os, \"O_NOFOLLOW\", 0), 0o600)\n        try:\n            os.write(fd, line.encode())",
        "        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND | getattr(os, \"O_NOFOLLOW\", 0), 0o600)\n        try:\n            if hasattr(self, 'durability') and self.durability.mode == 'deferred_aux' and not getattr(self, '_deferred_write_unlocked', False):\n                pass  # D05: defer OS write until after send\n            else:\n                os.write(fd, line.encode())",
        "immediate write: auxiliary file OS write skipped under deferred_aux (write dropped)",
    ),
    (
        "D06",
        RUN,
        "        self._write_sim_record(oid, order, pr, gate, send_head, gas_price, eth_usd=eth_usd, quote_block=quote_block,\n                               head_first=head_first, head_lag=head_lag, wait_ms=wait_ms, sim_q=None, sim_l=gate)",
        "        # D06: simulate record write swapped to run after send instead of before\n        setattr(self, '_post_send_sim', lambda: self._write_sim_record(oid, order, pr, gate, send_head, gas_price, eth_usd=eth_usd, quote_block=quote_block, head_first=head_first, head_lag=head_lag, wait_ms=wait_ms, sim_q=None, sim_l=gate))",
        "write ordering: simulate record write dropped (scheduled to uncalled post_send hook)",
    ),
    (
        "D07",
        LED,
        "            self._append_line(record)\n            self._apply(record)",
        "            self._apply(record)\n            self._append_line(record)",
        "ledger discipline: memory state mutated before appending and fsyncing JSONL log",
    ),
    (
        "D08",
        RUN,
        "            self._fp_reads0 = self._fp_reads_end = None\n            if hasattr(self, \"durability\"):\n                self.durability.flush()",
        "            self._fp_reads0 = self._fp_reads_end = None\n        if hasattr(self, \"durability\"):\n            self.durability.flush()",
        "M05 flush: process_order flushes only when no exception propagates (finally -> after)",
    ),
    (
        "D09",
        DUR,
        "        self._lock = threading.RLock()",
        "        import contextlib\n        self._lock = contextlib.nullcontext()",
        "M06 thread safety: coordinator lock removed",
    ),
    (
        "D10",
        LED,
        "        _atomic_write_json(self.snapshot_path, payload)\n        self._events_since_snapshot = 0",
        "        _d = getattr(self.governor, 'durability', None)\n        if _d is not None and _d.mode == 'deferred_aux':\n            with open(self.snapshot_path, 'w', encoding='utf-8') as _f:\n                json.dump(payload, _f, separators=(',', ':'), sort_keys=True, default=str)\n        else:\n            _atomic_write_json(self.snapshot_path, payload)\n        self._events_since_snapshot = 0",
        "M09 core (post-send): ledger snapshot fsync/dir fsync skipped in deferred_aux",
    ),
    (
        "D11",
        DUR,
        "        self._pending_paths: Set[Path] = set()",
        "        self._pending_paths = []",
        "M17 efficiency: pending 'set' -> list (a path appended N times is fsynced N times)",
    ),
    (
        "D12",
        DUR,
        "        if self.mode == MODE_STRICT:\n            os.fsync(fd)",
        "        if self.mode == MODE_STRICT:\n            if Path(path).name != 'runner_orders.jsonl':\n                os.fsync(fd)",
        "M18 strict: the journal (runner_orders.jsonl) is never fsynced in strict mode",
    ),
    (
        "F05",
        DUR,
        "        if self._flush_owner == threading.get_ident():\n            return 0\n",
        "",
        "N3: the same-thread re-entrancy guard removed (nested flush self-deadlocks)",
    ),
    (
        "F06",
        DUR,
        "                        self._pending_rotated.add(resolved)\n",
        "                        pass\n",
        "N4: a rotation between two deferred appends is not remembered",
    ),
    (
        "F11",
        DUR,
        "                            failed_paths.add(p)\n                            if self.on_error is not None:\n                                try:\n                                    self.on_error(\"durability_flush_error\", OSError(f\"inode mismatch for {p}\"))\n                                except Exception:\n                                    pass\n                            continue\n                        if expected_ino",
        "                            if self.on_error is not None:\n                                try:\n                                    self.on_error(\"durability_flush_error\", OSError(f\"inode mismatch for {p}\"))\n                                except Exception:\n                                    pass\n                            continue\n                        if expected_ino",
        "N4: a path that failed the rotation check is forgotten instead of staying pending",
    ),
    (
        "F12",
        DUR,
        "                            self._pending_inodes.pop(p, None)\n",
        "                            pass\n",
        "N4: the inode record is not dropped after a successful sync (a later benign rotation is flagged)",
    ),
    (
        "F13",
        DUR,
        "                                self.flush_errors_by_category[cat] = self.flush_errors_by_category.get(cat, 0) + 1\n                                self._pending_rotated.discard(p)\n",
        "                                self.flush_errors_by_category[cat] = self.flush_errors_by_category.get(cat, 0) + 1\n",
        "N4: the rotation mark is not cleared after it was reported (error repeats on every flush)",
    ),
    (
        "F14",
        DUR,
        "            try:\n                yield\n            finally:\n                self._flush_owner = None\n",
        "            yield\n            self._flush_owner = None\n",
        "N3: owner not reset when flush raises",
    ),
]

EXTRA = {
    "D11": [("                self._pending_paths.add(Path(path).resolve())", "                self._pending_paths.append(Path(path).resolve())")],
}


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
