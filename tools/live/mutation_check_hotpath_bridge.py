#!/usr/bin/env python3
"""tools/live/mutation_check_hotpath_bridge.py -- Mutation tests for hotpath bridge.

Validates that test_hotpath_bridge.py kills >= 10 critical regressions:
  M01: Missing release of stale lease:* on startup
  M02: outcome_ack sent before record_outcome
  M03: Trusting Rust gas instead of RPC receipt gas
  M04: Heartbeat timeout threshold loosened/skipped
  M05: Kill-file check ignored
  M06: governor_ok hardcoded True
  M07: Lease renewal does not refresh TTL
  M08: order_sent fails to reserve order_id
  M09: expired_unknown releases or books 0 instead of Governor full amount
  M10: Lease granted when state_flock_held is false
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from typing import List, Tuple

ROOT = Path(__file__).resolve().parent.parent.parent
BRIDGE_FILE = "tools/live/hotpath_bridge.py"
TESTS = ["tools/live/test_hotpath_bridge.py"]

MUTANTS: List[Tuple[str, str, str, str, str]] = [
    (
        "M01",
        BRIDGE_FILE,
        "        for oid in stale_leases:\n            released = self.gov.release_reservation(oid)",
        "        for oid in stale_leases:\n            pass",
        "startup reconcile: stale lease:* reservations are never released",
    ),
    (
        "M02",
        BRIDGE_FILE,
        "            # Record outcome with Python's computed real values\n            self.gov.record_outcome(order_id, real_result, pnl_usd, real_gas)",
        "            # mutant: ack before record outcome\n            self.send_msg('outcome_ack', order_id=order_id, governor_ok=self.is_governor_ok(), lease_remaining_orders=0, lease_remaining_wei=0)\n            self.gov.record_outcome(order_id, real_result, pnl_usd, real_gas)",
        "ordering: outcome_ack emitted before Governor.record_outcome updates risk state",
    ),
    (
        "M03",
        BRIDGE_FILE,
        "            self.gov.record_outcome(order_id, real_result, pnl_usd, real_gas)",
        "            self.gov.record_outcome(order_id, real_result, pnl_usd, int(rust_gas) if rust_gas is not None else real_gas)",
        "untrusted input: books gas_spent_wei from Rust peer rather than verified receipt",
    ),
    (
        "M04",
        BRIDGE_FILE,
        "        if self.rust_hello is not None and (now - self.last_rx_time) > self.cfg.heartbeat_timeout_s:",
        "        if self.rust_hello is not None and (now - self.last_rx_time) > 30.0:",
        "fail-closed: heartbeat timeout check loosened beyond 3s",
    ),
    (
        "M05",
        BRIDGE_FILE,
        "        kill_file = Path(gov.config.kill_switch_file)\n        if kill_file_present(kill_file):\n            return False",
        "        kill_file = Path(gov.config.kill_switch_file)\n        if False and kill_file_present(kill_file):\n            return False",
        "risk gate: kill_file_present check bypassed in is_governor_ok",
    ),
    (
        "M06",
        BRIDGE_FILE,
        "    def is_governor_ok(self) -> bool:\n        \"\"\"Evaluate if Governor allows continuing operations.",
        "    def is_governor_ok(self) -> bool:\n        return True\n        \"\"\"Evaluate if Governor allows continuing operations.",
        "risk gate: is_governor_ok hardcoded to True",
    ),
    (
        "M07",
        BRIDGE_FILE,
        "        self.gov.reserve(lease_order_id, gas_wei_estimate=spend_left)\n        self.active_lease[\"granted_at\"] = self.clock()",
        "        pass\n        self.active_lease[\"granted_at\"] = self.clock()",
        "lease lifecycle: refresh_lease_ttl fails to re-reserve and refresh TTL in Governor",
    ),
    (
        "M08",
        BRIDGE_FILE,
        "        # 1. Reserve actual order\n        self.gov.reserve(order_id, gas_wei_estimate=worst_case_wei, target_block=quote_block)",
        "        # 1. Reserve actual order\n        pass",
        "accounting: order_sent fails to reserve order_id against daily limits",
    ),
    (
        "M09",
        BRIDGE_FILE,
        "        else:\n            # 30 s no receipt or unavailable -> expired_unknown (full reserved gas charged)\n            self.gov.record_outcome(order_id, \"expired_unknown\", 0.0, 0)",
        "        else:\n            # 30 s no receipt or unavailable -> expired_unknown (full reserved gas charged)\n            self.gov.release_reservation(order_id)",
        "accounting: missing receipt settled by releasing reservation instead of charging full worst-case gas",
    ),
    (
        "M11",
        BRIDGE_FILE,
        "        # Invariant check: Fail-closed #3: Previous outcome_ack must have arrived\n        if self.in_flight_order_id is not None:",
        "        # Invariant check: Fail-closed #3: Previous outcome_ack must have arrived\n        if False and self.in_flight_order_id is not None:",
        "concurrency invariant: order_sent accepted while previous order still in flight without outcome_ack",
    ),
    (
        "M12",
        BRIDGE_FILE,
        "        # 2. Overwrite lease reservation with remaining spend\n        self.gov.reserve(lease[\"order_id\"], gas_wei_estimate=lease[\"spend_left_wei\"])",
        "        # 2. Overwrite lease reservation with remaining spend\n        pass",
        "lease accounting: order_sent fails to overwrite lease reservation with remaining spend",
    ),
    (
        "M10",
        BRIDGE_FILE,
        "        if not self.rust_hello.get(\"state_flock_held\"):\n            return False, \"STATE_FLOCK_NOT_HELD\"",
        "        if False and not self.rust_hello.get(\"state_flock_held\"):\n            return False, \"STATE_FLOCK_NOT_HELD\"",
        "key validation: lease granted even when rust_hello reports state_flock_held=false",
    ),
    (
        "M13",
        BRIDGE_FILE,
        "            pnl_usd = sr.pnl_usd",
        "            pnl_usd = float(gross_usd)  # mutant: bypass settle_order_receipt pnl",
        "settlement: bypass settle_order_receipt pnl with self-computed pnl",
    ),
    (
        "M14",
        BRIDGE_FILE,
        "            real_result = sr.result",
        "            real_result = 'success' if sr.result == 'skipped_onchain' else sr.result",
        "classification: skipped_onchain outcome misclassified as success",
    ),
]


def _copy_tree(dst: Path) -> None:
    dst.mkdir(parents=True, exist_ok=True)
    for sub in ("tools", "config", "contracts"):
        src = ROOT / sub
        if src.is_dir():
            shutil.copytree(src, dst / sub, symlinks=True)


def _pytest(work_dir: Path) -> subprocess.CompletedProcess[str]:
    cmd = [
        sys.executable,
        "-m",
        "pytest",
        "-q",
        "-p",
        "no:cacheprovider",
        *TESTS,
    ]
    return subprocess.run(
        cmd,
        cwd=str(work_dir),
        env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        timeout=180,
    )


def run_one(m: Tuple[str, str, str, str, str]) -> Tuple[str, str, str]:
    mid, rel, old, new, desc = m
    work = Path(tempfile.mkdtemp(prefix="muthp_"))
    try:
        _copy_tree(work)
        src = (ROOT / rel).read_text()
        if src.count(old) != 1:
            return mid, "INVALID", f"pattern occurs {src.count(old)}x: {desc}"
        (work / rel).write_text(src.replace(old, new))
        p = _pytest(work)
        fails = [
            ln
            for ln in p.stdout.splitlines()
            if ln.startswith("FAILED") or ln.startswith("ERROR")
        ][:1]
        status = "KILLED" if p.returncode == 1 else ("SURVIVED" if p.returncode == 0 else "INVALID")
        detail = desc + (" [" + fails[0][:100] + "]" if fails else (f" [rc={p.returncode}]" if status == "INVALID" else ""))
        return mid, status, detail
    finally:
        shutil.rmtree(work, ignore_errors=True)


def control() -> int:
    work = Path(tempfile.mkdtemp(prefix="muthp_ctl_"))
    try:
        _copy_tree(work)
        p = _pytest(work)
        if p.returncode != 0:
            print(p.stdout[-3000:])
        return p.returncode
    finally:
        shutil.rmtree(work, ignore_errors=True)


def main() -> int:
    ap = argparse.ArgumentParser(description="Mutation checks for hotpath bridge.")
    ap.add_argument("--only", default="")
    ap.add_argument("--jobs", type=int, default=4)
    args = ap.parse_args()

    c = control()
    print(f"control (unmutated): {'PASS' if c == 0 else 'FAIL'}", flush=True)
    if c != 0:
        return 2

    only = {x.strip() for x in args.only.split(",") if x.strip()}
    ms = [m for m in MUTANTS if not only or m[0] in only]
    bad = []

    with ThreadPoolExecutor(max_workers=max(1, args.jobs)) as ex:
        for mid, status, desc in ex.map(run_one, ms):
            print(f"{mid} {status}: {desc}", flush=True)
            if status != "KILLED":
                bad.append(mid)

    print(f"\nResult: {len(ms)} mutants, {len(ms) - len(bad)} killed; survivors/invalid: {bad or 'none'}", flush=True)
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main())
