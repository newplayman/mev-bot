#!/usr/bin/env python3
"""R20-LATENCY2: mutation experiments for latency2 optimizations.

Copies ``tools/`` (+ config, contracts) to a temp dir per mutant (working tree is NEVER modified),
applies ONE mutation to the copy and runs tools/live/test_latency2.py against it;
the run must FAIL (= the mutant is KILLED).

    python3 -m tools.live.mutation_check_latency2 [--only L2M01,L2M02] [--jobs 3]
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
TESTS = ["tools/live/test_latency2.py"]

MUTANTS: List[Tuple[str, str, str, str, str]] = [
    (
        "L2M01",
        RUN,
        "elif stale_ok_s > 0 and age <= stale_ok_s:",
        "elif False and age <= stale_ok_s:  # L2M01",
        "gas price stale window does not serve cached price in window (stale window ineffective)",
    ),
    (
        "L2M02",
        RUN,
        "elif stale_ok_s > 0 and age <= stale_ok_s:",
        "elif stale_ok_s > 0:  # L2M02: omit age <= stale_ok_s check",
        "gas price over-window still serves stale cached price instead of sync fallback",
    ),
    (
        "L2M03",
        RUN,
        "        with self._lock:\n            if self._refreshing or self._stop.is_set():\n                return False\n            self._refreshing = True",
        "        with self._lock:\n            if self._stop.is_set():\n                return False\n            # L2M03: omit self._refreshing check causing duplicated queue\n            self._refreshing = True",
        "gas price background refresh duplicates queue instead of deduping",
    ),
    (
        "L2M04",
        RUN,
        "            except Exception as exc:  # noqa: BLE001\n                with self._lock:\n                    self.refresh_failed += 1; self.last_error = type(exc).__name__\n                return None",
        "            except Exception as exc:  # noqa: BLE001\n                with self._lock:\n                    self._stamp = t_req  # L2M04: swallow error and reset stamp\n                    self.refresh_failed += 1; self.last_error = type(exc).__name__\n                return None",
        "gas price refresh failure swallowed and resets stamp causing perpetual staleness",
    ),
    (
        "L2M05",
        RUN,
        """                with self._head_cond:
                    signaled = self._head_cond.wait(timeout=step)
                if expires_epoch is not None and self.clock.utc_epoch() > expires_epoch:
                    self._head_wait_expired = True
                    break
                if self.head_provider is not None:
                    ph = self._provider_head()
                    if ph is not None and int(self._max_head) >= quote_block:
                        self.m.head_provider_used += 1
                        return self._max_head, (self.clock.monotonic() - t0) * 1000.0, True""",
        """                with self._head_cond:
                    signaled = self._head_cond.wait(timeout=step)
                if expires_epoch is not None and self.clock.utc_epoch() > expires_epoch:
                    self._head_wait_expired = True
                    break
                if False:  # L2M05: do not check provider head upon event wake
                    ph = self._provider_head()
                    if ph is not None and int(self._max_head) >= quote_block:
                        self.m.head_provider_used += 1
                        return self._max_head, (self.clock.monotonic() - t0) * 1000.0, True""",
        "await head event wake-up fails to check provider head and makes redundant RPC",
    ),
    (
        "L2M06",
        RUN,
        "elif stale_ok_s > 0 and age <= stale_ok_s:",
        "elif True and age <= (stale_ok_s or 5.0):  # L2M06: active even when off",
        "gas price stale ok serves cached price even when disabled (flag off also effective)",
    ),
    (
        "L2M07",
        RUN,
        "self._last_gas_price_age_s = float(age)",
        "self._last_gas_price_age_s = 0.0  # L2M07: age field wrong",
        "gas price age field recorded incorrectly in trace and runner",
    ),
    (
        "L2M08",
        RUN,
        "max_fee = max(1, math.ceil(gas_price * cfg.max_fee_multiplier))",
        "max_fee = max(1, math.ceil((gas_price + 100) * cfg.max_fee_multiplier))  # L2M08",
        "maxFee calculation formula modified unexpectedly",
    ),
    (
        "L2M09",
        RUN,
        "elif stale_ok_s > 0 and c_age <= stale_ok_s:",
        "elif stale_ok_s > 0 and c_age <= 1e9:  # L2M09: sync-cache stale window unbounded",
        "sync-cache stale window unbounded",
    ),
    (
        "L2M10",
        RUN,
        "                self.m.gas_price_stale_served += 1\n                self._trigger_sync_gas_price_refresh_async()\n                self._record_trace_gas_price_age(c_age)",
        "                self.m.gas_price_stale_served += 1\n                self._record_trace_gas_price_age(c_age)  # L2M10: no refresh triggered",
        "sync-cache stale path never triggers a refresh",
    ),
    (
        "L2M11",
        RUN,
        "            if self._gas_price_sync_refreshing or self.stopped:",
        "            if self.stopped:  # L2M11: sync refresh dedupe removed",
        "sync async-refresh dedupe removed (queue storm)",
    ),
    (
        "L2M12",
        RUN,
        "                    self._gas_price_cache = (now, gp)\n            except Exception:\n                pass",
        "                    self._gas_price_cache = (now - 100.0, gp)  # L2M12: ancient stamp\n            except Exception:\n                pass",
        "sync async-refresh stores an ancient stamp (value fresh, age never resets)",
    ),
    (
        "L2M13",
        RUN,
        "            finally:\n                with self._lock:\n                    self._refreshing = False",
        "            finally:\n                pass  # L2M13: bg refreshing flag never released",
        "bg refreshing flag never released (async refresh wedges after the first one)",
    ),
    (
        "L2M14",
        RUN,
        "                self._trigger_sync_gas_price_refresh_async()\n                self._record_trace_gas_price_age(c_age)",
        "                self._trigger_sync_gas_price_refresh_async()\n                self._record_trace_gas_price_age(0.0)  # L2M14: wrong age",
        "trace age wrong in the sync-cache stale branch",
    ),
    (
        "L2M15",
        RUN,
        "                if self._max_head >= quote_block:\n                    return self._max_head, (self.clock.monotonic() - t0) * 1000.0, True\n                if signaled:",
        "                if self._max_head >= quote_block - 1:\n                    return self._max_head, (self.clock.monotonic() - t0) * 1000.0, True\n                if signaled:  # L2M15",
        "event wake shortcut off by one block (weaker head check)",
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
        timeout=180,
    )


def run_one(m: Tuple[str, str, str, str, str]) -> Tuple[str, str, str]:
    mid, rel, old, new, desc = m
    work = Path(tempfile.mkdtemp(prefix="mutlat2_"))
    try:
        _copy_tree(work)
        src = (ROOT / rel).read_text()
        if src.count(old) != 1:
            return mid, "INVALID", f"pattern occurs {src.count(old)}x: {desc}"
        (work / rel).write_text(src.replace(old, new))
        imp = subprocess.run(
            [sys.executable, "-c", "import tools.live.live_runner, tools.live.latency_trace"],
            cwd=work,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            timeout=60,
        )
        if imp.returncode != 0:
            return mid, "INVALID", f"import check failed: {imp.stdout[-200:]}"
        p = _pytest(work)
        fails = [ln for ln in p.stdout.splitlines() if ln.startswith("FAILED") or ln.startswith("ERROR")][:1]
        status = "KILLED" if p.returncode == 1 else ("SURVIVED" if p.returncode == 0 else "INVALID")
        return mid, status, desc + (" [" + fails[0][:110] + "]" if fails else (f" [rc={p.returncode}]" if status == "INVALID" else ""))
    finally:
        shutil.rmtree(work, ignore_errors=True)


def control() -> int:
    work = Path(tempfile.mkdtemp(prefix="mutlat2_ctl_"))
    try:
        _copy_tree(work)
        p = _pytest(work)
        if p.returncode != 0:
            print(p.stdout[-3000:])
            return 1
        return 0
    finally:
        shutil.rmtree(work, ignore_errors=True)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default="")
    ap.add_argument("--jobs", type=int, default=3)
    args = ap.parse_args()

    ctl = control()
    if ctl != 0:
        print("FAIL: control run on unmutated tree did not pass cleanly")
        return 1
    print("OK: control run clean")

    mutants = MUTANTS
    if args.only:
        wanted = set(args.only.split(","))
        mutants = [m for m in mutants if m[0] in wanted]

    with ThreadPoolExecutor(max_workers=max(1, args.jobs)) as ex:
        results = list(ex.map(run_one, mutants))

    killed = sum(1 for _, st, _ in results if st == "KILLED")
    total = len(results)
    print(f"\nResults: {killed}/{total} KILLED\n")
    for mid, st, desc in results:
        print(f"  [{st:<8}] {mid}: {desc}")

    return 0 if (killed == total and total > 0) else 1


if __name__ == "__main__":
    sys.exit(main())
