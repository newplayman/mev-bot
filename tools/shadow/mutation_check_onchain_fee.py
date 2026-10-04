#!/usr/bin/env python3
"""Mutation testing for local2 on-chain fee reading & dynamic fee policy (R20).
Mutants M1..M7 against tools/shadow/test_onchain_fee.py.
All mutants must be KILLED.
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
TESTS = ["tools/shadow/test_onchain_fee.py"]

MUTANTS: List[Tuple[str, str, str, str, str]] = [
    # M1: local_quote still uses registry fee when onchain_fee_pips is present
    (
        "M1",
        "tools/shadow/local_quote.py",
        '        onchain_fee = getattr(window, "onchain_fee_pips", None)\n        if onchain_fee is not None:\n            fee_pips = int(onchain_fee)',
        '        onchain_fee = getattr(window, "onchain_fee_pips", None)\n        if False and onchain_fee is not None:\n            fee_pips = int(onchain_fee)',
        "M1: local_quote still uses registry fee when onchain_fee_pips is present",
    ),

    # M2: fee read failure still quotes in _quote_one_leg (fail-closed disabled)
    (
        "M2",
        "tools/shadow/local_quote.py",
        '        if getattr(window, "onchain_fee_required", False) and getattr(window, "onchain_fee_pips", None) is None:\n            return LocalLegResult(ok=False, reason="ONCHAIN_FEE_READ_FAILED")',
        '        if False and getattr(window, "onchain_fee_required", False) and getattr(window, "onchain_fee_pips", None) is None:\n            return LocalLegResult(ok=False, reason="ONCHAIN_FEE_READ_FAILED")',
        "M2: fee read failure still quotes in _quote_one_leg (fail-closed disabled)",
    ),

    # M2B: fee read failure not untrusted in pipeline local2
    (
        "M2B",
        "tools/shadow/pipeline.py",
        '                    if win.onchain_fee_pips is None:\n                        self.stats.local2_untrusted_by_reason["V3_ONCHAIN_FEE_READ_FAILED"] = (\n                            self.stats.local2_untrusted_by_reason.get("V3_ONCHAIN_FEE_READ_FAILED", 0) + 1\n                        )\n                        self._request_window_async(meta_cheap, signal.block_number)\n                        self._request_window_async(meta_expensive, signal.block_number)\n                        return None',
        '                    if False and win.onchain_fee_pips is None:\n                        self.stats.local2_untrusted_by_reason["V3_ONCHAIN_FEE_READ_FAILED"] = (\n                            self.stats.local2_untrusted_by_reason.get("V3_ONCHAIN_FEE_READ_FAILED", 0) + 1\n                        )\n                        self._request_window_async(meta_cheap, signal.block_number)\n                        self._request_window_async(meta_expensive, signal.block_number)\n                        return None',
        "M2B: fee read failure not marked untrusted in pipeline local2",
    ),

    # M3: refresh interval not applied to on-chain fee pool in _request_window_async
    (
        "M3",
        "tools/shadow/pipeline.py",
        '        refresh_s = self.config.v3_onchain_fee_refresh_s if self._is_v3_onchain_fee_pool(pool_meta) else None\n        if not force and not store.needs_refresh(key, current_block, refresh_interval_seconds=refresh_s):\n            return "fresh"',
        '        refresh_s = None\n        if not force and not store.needs_refresh(key, current_block, refresh_interval_seconds=refresh_s):\n            return "fresh"',
        "M3: refresh interval not applied to on-chain fee pool in _request_window_async",
    ),

    # M5: mismatch between on-chain fee and registry is not counted
    (
        "M5",
        "tools/shadow/pipeline.py",
        '                    if win.onchain_fee_pips is not None:\n                        reg_fee = int(target_meta.get("fee", win.fee_pips) if target_meta else win.fee_pips)\n                        if win.onchain_fee_pips != reg_fee:\n                            self._v3_fee_mismatch_pools.add(key)',
        '                    if win.onchain_fee_pips is not None:\n                        pass',
        "M5: mismatch between on-chain fee and registry is not counted",
    ),

    # M6: on-chain fee check applies to unlisted venues
    (
        "M6",
        "tools/shadow/pipeline.py",
        '        venue = str(pool_meta.get("venue", "")).strip().lower()\n        return bool(venue and venue in self.config.v3_onchain_fee_venues)',
        '        return True',
        "M6: on-chain fee check applies to unlisted venues",
    ),

    # M7: fee_source_* not marked as onchain_fee()
    (
        "M7",
        "tools/shadow/pipeline.py",
        '        if self._is_v3_onchain_fee_pool(meta_cheap) and win_c_lookup is not None and win_c_lookup.onchain_fee_pips is not None:\n            rec_extra["fee_source_cheap"] = getattr(win_c_lookup, "fee_source", "onchain_fee()")',
        '        if False and self._is_v3_onchain_fee_pool(meta_cheap) and win_c_lookup is not None and win_c_lookup.onchain_fee_pips is not None:\n            rec_extra["fee_source_cheap"] = getattr(win_c_lookup, "fee_source", "onchain_fee()")',
        "M7: fee_source_* not marked as onchain_fee()",
    ),

    # M8: Event does not update fee
    (
        "M8",
        "tools/shadow/pipeline.py",
        '                win.onchain_fee_pips = new_fee\n                win.fee_source = "fee_event"',
        '                pass',
        "M8: fee adjustment event does not update window fee",
    ),

    # M9: Out-of-order fee adjustment event overwrites newer fee
    (
        "M9",
        "tools/shadow/pipeline.py",
        '        if prev_adj is not None and evt_id <= prev_adj[1]:\n            # Out of order: older than already known adjustment\n            return True',
        '        if False and prev_adj is not None and evt_id <= prev_adj[1]:\n            return True',
        "M9: out-of-order fee adjustment event overwrites newer fee",
    ),

    # M10: max-age freshness check disabled
    (
        "M10",
        "tools/shadow/pipeline.py",
        '                    if self.config.v3_onchain_fee_max_age_s > 0:\n                        now_ns = time.monotonic_ns()\n                        last_conf = win.fee_last_confirmed_monotonic_ns\n                        if last_conf is None or (now_ns - last_conf) > int(self.config.v3_onchain_fee_max_age_s * 1e9):\n                            self.stats.local2_untrusted_by_reason["V3_ONCHAIN_FEE_STALE"] = (',
        '                    if self.config.v3_onchain_fee_max_age_s > 0:\n                        now_ns = time.monotonic_ns()\n                        last_conf = win.fee_last_confirmed_monotonic_ns\n                        if False and (last_conf is None or (now_ns - last_conf) > int(self.config.v3_onchain_fee_max_age_s * 1e9)):\n                            self.stats.local2_untrusted_by_reason["V3_ONCHAIN_FEE_STALE"] = (',
        "M10: max-age freshness check disabled",
    ),

    # M11: Detection layer still uses registry fee
    (
        "M11",
        "tools/shadow/pipeline.py",
        '                    if is_a:\n                        fee_a_bps = win.onchain_fee_pips / 100.0\n                    else:\n                        fee_b_bps = win.onchain_fee_pips / 100.0',
        '                    pass',
        "M11: detection layer still uses registry fee instead of onchain fee",
    ),

    # M12: FeeAdjustment subscribed even when off
    (
        "M12",
        "tools/shadow/runner.py",
        '    if v3_onchain_fee_venues:\n        extra_v2v3.append(RAMSES_FEE_ADJUSTMENT_TOPIC)',
        '    extra_v2v3.append(RAMSES_FEE_ADJUSTMENT_TOPIC)',
        "M12: FeeAdjustment topic subscribed even when onchain fee venues is empty/off",
    ),

    # M13: run_session does not pass v3_onchain_fee_venues to configure_feed_subscriptions
    (
        "M13",
        "tools/shadow/runner.py",
        '        v3_onchain_fee_venues=v3_venues,\n    )',
        '    )',
        "M13: run_session does not pass v3_onchain_fee_venues to configure_feed_subscriptions",
    ),


    # Y2: event topic has wrong signature
    (
        "Y2",
        "tools/shadow/local_state.py",
        'compute_topic0("FeeAdjustment(uint24,uint24)")',
        'compute_topic0("FeeAdjusted(uint24,uint24)")',
        "Y2: event topic has wrong signature",
    ),

    # Y4: event does not refresh freshness stamp
    (
        "Y4",
        "tools/shadow/pipeline.py",
        '                win.fee_source = "fee_event"\n                win.fee_last_confirmed_monotonic_ns = now_ns\n',
        '                win.fee_source = "fee_event"\n',
        "Y4: event does not refresh freshness stamp",
    ),

    # Y5: install-time event replay removed
    (
        "Y5",
        "tools/shadow/pipeline.py",
        'if win.pinned_block is None or adj_evt_id[0] >= win.pinned_block:',
        'if False:',
        "Y5: install-time event replay removed",
    ),

    # Y9b: detection layer ignores on-chain fee on cheap side
    (
        "Y9b",
        "tools/shadow/pipeline.py",
        '                    if is_a:\n                        fee_a_bps = win.onchain_fee_pips / 100.0',
        '                    if is_a:\n                        pass',
        "Y9b: detection layer ignores on-chain fee on cheap side",
    ),

    # Y10: event applied to unlisted pools too
    (
        "Y10",
        "tools/shadow/pipeline.py",
        '        if not self._is_v3_onchain_fee_pool(meta):\n            return True  # recognized event on unlisted pool: absorb and skip price path',
        '        if False:\n            return True',
        "Y10: event applied to unlisted pools too",
    ),

    # Y22: expensive leg fee_source always labeled onchain_fee()
    (
        "Y22",
        "tools/shadow/pipeline.py",
        'rec_extra["fee_source_expensive"] = getattr(win_e_lookup, "fee_source", "onchain_fee()")',
        'rec_extra["fee_source_expensive"] = "onchain_fee()"',
        "Y22: expensive leg fee_source always labeled onchain_fee()",
    ),

    # Y23: install sets no freshness stamp
    (
        "Y23",
        "tools/shadow/pipeline.py",
        '                        win.fee_last_confirmed_monotonic_ns = time.monotonic_ns()\n                        win.fee_source = "onchain_fee()"',
        '                        win.fee_source = "onchain_fee()"',
        "Y23: install sets no freshness stamp",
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
        timeout=300,
    )


def run_one(m: Tuple[str, str, str, str, str]) -> Tuple[str, str, str]:
    mid, rel, old, new, desc = m
    work = Path(tempfile.mkdtemp(prefix="mutonchain_"))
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


def verify_mutant_importability(m: Tuple[str, str, str, str, str]) -> None:
    """Pre-flight check: mutant must parse as valid AST and import cleanly."""
    import ast
    mid, rel, old, new, desc = m
    src = (ROOT / rel).read_text(encoding="utf-8")
    assert src.count(old) == 1, f"Mutant {mid}: pattern occurs {src.count(old)}x, expected 1"
    mutated_src = src.replace(old, new)
    try:
        ast.parse(mutated_src)
    except SyntaxError as e:
        raise AssertionError(f"Mutant {mid} produces SyntaxError: {e}") from e

    work = Path(tempfile.mkdtemp(prefix=f"chk_import_onchain_{mid}_"))
    try:
        _copy_tree(work)
        (work / rel).write_text(mutated_src, encoding="utf-8")
        mod_name = (rel[:-3] if rel.endswith(".py") else rel).replace("/", ".")
        p = subprocess.run(
            [sys.executable, "-c", f"import {mod_name}"],
            cwd=work,
            env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            timeout=30,
        )
        if p.returncode != 0:
            raise AssertionError(f"Mutant {mid} failed to import cleanly:\n{p.stdout}")
    finally:
        shutil.rmtree(work, ignore_errors=True)


def control() -> int:
    work = Path(tempfile.mkdtemp(prefix="mutonchain_ctl_"))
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

    print(f"Pre-flight import check on {len(ms)} mutants...")
    for m in ms:
        verify_mutant_importability(m)
    print("All mutants are syntactically valid and import cleanly!")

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
