#!/usr/bin/env python3
"""R20-SPEED-3 mutation experiments for execution-side speedups:
F1: --v2-guard-replaces-gate {off, on}
F2: --submitter-head-source {rpc, provider}
F3: --gas-price-cache {sync, background}

Runs mutants G01-G17 against tools/live/test_guard_gate.py in isolated temporary directories.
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
RUN = "tools/live/live_runner.py"
SUB = "tools/live/live_submitter.py"
TESTS = ["tools/live/test_guard_gate.py"]

MUTANTS: List[Tuple[str, str, str, str, str]] = [
    # ---- F1: V2 guard replaces gate (G01 - G09) ----
    ("G01", RUN,
     '        if cfg.executor_version != "v2":',
     '        if False and cfg.executor_version != "v2":',
     "G01: config validation: v2 guard replaces gate allowed with executor_version != v2"),

    ("G02", RUN,
     "        gov_order.target_block = int(plan.max_block_number)  # the reservation carries the window actually signed\n        if cfg.v2_guard_replaces_gate:",
     "        gov_order.target_block = int(plan.max_block_number)  # the reservation carries the window actually signed\n        if True:",
     "G02: gate skipped even when v2_guard_replaces_gate is off"),

    ("G03", RUN,
     "            if False and gate.cls != OK_PROFIT: return",
     "            if gate.cls != OK_PROFIT: return",
     "G03: refuse mode: gate result affects decision (diverges from live decision)"),

    ("G04", RUN,
     '        if cfg.mode == "live":\n            sim_record = {',
     '        if False and cfg.mode == "live":\n            sim_record = {',
     "G04: live mode executes guard evaluation / extra simulation"),

    ("G05", RUN,
     '        if not getattr(pr, "sim_calldata", None) or pr.calldata == pr.sim_calldata:',
     '        if False:',
     "G05: gate skipped even when calldata == sim_calldata (unguarded)"),

    ("G06", RUN,
     '                        if which == 0:\n                            obs_now = int.from_bytes(raw_b[0:32], "big")\n                        elif which == 1:\n                            obs_now = int.from_bytes(raw_b[32:64], "big")',
     '                        if which == 0:\n                            obs_now = int.from_bytes(raw_b[32:64], "big")\n                        elif which == 1:\n                            obs_now = int.from_bytes(raw_b[0:32], "big")',
     "G06: kind1: which 0 and 1 reserves swapped"),

    ("G07", RUN,
     'slot = bytes(keccak(bytes.fromhex(pid_hex) + (6).to_bytes(32, "big")))',
     'slot = bytes(keccak(bytes.fromhex(pid_hex) + (5).to_bytes(32, "big")))',
     "G07: kind3: wrong slot offset (5 instead of 6)"),

    ("G08", RUN,
     '                elif kind == 2:\n                    # contracts/ArbExecutorV2.sol:665-682: staticcall slot0() (0x3850c7bd), lower 160 bits\n                    res = self.chain.call({"to": target, "data": "0x3850c7bd"}, block_hex)\n                    raw_b = bytes.fromhex(res[2:] if res.startswith("0x") else res)\n                    if len(raw_b) < 32:\n                        g_err = True\n                    else:\n                        first_word = int.from_bytes(raw_b[0:32], "big")',
     '                elif kind == 2:\n                    # contracts/ArbExecutorV2.sol:665-682: staticcall slot0() (0x3850c7bd), lower 160 bits\n                    res = self.chain.call({"to": target, "data": "0x3850c7bd"}, block_hex)\n                    raw_b = bytes.fromhex(res[2:] if res.startswith("0x") else res)\n                    if len(raw_b) < 32:\n                        g_err = True\n                    else:\n                        first_word = int.from_bytes(raw_b[32:64], "big")',
     "G08: kind2: wrong word extracted from slot0 result"),

    ("G09", RUN,
     '            elif guard_all_pass:\n                if gate.cls == OK_PROFIT:\n                    m.v2_shadow_table["guard_pass_gate_ok"] += 1\n                else:\n                    m.v2_shadow_table["guard_pass_gate_fail"] += 1\n            else:\n                if gate.cls == OK_PROFIT:\n                    m.v2_shadow_table["guard_fail_gate_ok"] += 1\n                else:\n                    m.v2_shadow_table["guard_fail_gate_fail"] += 1',
     '            elif guard_all_pass:\n                if gate.cls == OK_PROFIT:\n                    m.v2_shadow_table["guard_pass_gate_ok"] += 1\n                else:\n                    m.v2_shadow_table["guard_fail_gate_ok"] += 1\n            else:\n                if gate.cls == OK_PROFIT:\n                    m.v2_shadow_table["guard_pass_gate_fail"] += 1\n                else:\n                    m.v2_shadow_table["guard_fail_gate_fail"] += 1',
     "G09: guard_pass_gate_fail and guard_fail_gate_ok counts swapped in 2x2 shadow table"),

    # ---- F2: Submitter head source from provider (G10 - G13) ----
    ("G10", RUN,
     '        guard = getattr(self, "_pre_charge", None)\n        if guard is not None and guard._limits is not None and self.cfg.nonce_local:\n            guard._recheck_margins()',
     '        guard = getattr(self, "_pre_charge", None)\n        if False and guard is not None and guard._limits is not None and self.cfg.nonce_local:\n            guard._recheck_margins()',
     "G10: submitter head_source does not recheck pre-charge margins"),

    ("G11", SUB,
     '                self._halt("read_error")\n                raise SubmitterHalted(f"read failed: {ex}") from None\n            current_block = own_head if current_block is None else max(own_head, current_block)',
     '                own_head = 0\n            current_block = own_head if current_block is None else max(own_head, current_block)',
     "G11: head_source exception swallowed without halting submitter"),

    ("G12", SUB,
     '                from tools.live.live_runner import PreChargeSkip\n                if isinstance(ex, PreChargeSkip):\n                    raise',
     '                from tools.live.live_runner import PreChargeSkip\n                if False and isinstance(ex, PreChargeSkip):\n                    raise',
     "G12: PreChargeSkip treated as read_error and halts submitter"),

    ("G13", SUB,
     '        if self.head_source is not None:\n            try:\n                own_head = int(self.head_source())',
     '        if False and self.head_source is not None:\n            try:\n                own_head = int(self.head_source())',
     "G13: provider mode falls back to reading eth_blockNumber"),

    # ---- F3: GasPrice background cache (G14 - G17) ----
    ("G14", RUN,
     'val is not None and isinstance(val, int) and val > 0 and age is not None and age < GAS_PRICE_TTL_S:',
     'val is not None and isinstance(val, int) and val > 0 and age is not None and age < 20.0:',
     "G14: gas_price background cache age threshold relaxed beyond 2.0s"),

    ("G15", RUN,
     '                gp = ls._hex_int(self.reader.call("eth_gasPrice"))\n                if gp <= 0:',
     '                gp = ls._hex_int(self.reader.call("eth_gasPrice"))\n                if False and gp <= 0:',
     "G15: GasPriceCache accepts non-positive gas price"),

    ("G16", RUN,
     'if len(self._refresh_attempts) >= self.max_per_hour:',
     'if False and len(self._refresh_attempts) >= self.max_per_hour:',
     "G16: GasPriceCache max_per_hour rate limit not enforced"),

    ("G17", RUN,
     'self._bg_gas_price_cache: Optional[GasPriceCache] = self._make_gas_price_cache(gas_price_transport) if cfg.gas_price_cache == "background" else None',
     'self._bg_gas_price_cache: Optional[GasPriceCache] = self._make_gas_price_cache(gas_price_transport) if True else None',
     "G17: sync mode starts background gas price cache thread"),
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
    work = Path(tempfile.mkdtemp(prefix="mutgg_"))
    try:
        _copy_tree(work)
        src = (ROOT / rel).read_text()
        if src.count(old) != 1:
            return mid, "INVALID", f"pattern occurs {src.count(old)}x: {desc}"
        (work / rel).write_text(src.replace(old, new))
        p = _pytest(work)
        fails = [ln for ln in p.stdout.splitlines() if ln.startswith("FAILED") or ln.startswith("ERROR")][:1]
        status = "KILLED" if p.returncode == 1 else ("SURVIVED" if p.returncode == 0 else "INVALID")
        return mid, status, desc + (" [" + fails[0][:110] + "]" if fails else (" [rc=%d]" % p.returncode if status == "INVALID" else ""))
    finally:
        shutil.rmtree(work, ignore_errors=True)


def control() -> int:
    work = Path(tempfile.mkdtemp(prefix="mutgg_ctl_"))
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
