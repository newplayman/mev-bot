#!/usr/bin/env python3
# TEST_FIXTURE_ONLY
"""Mutation testing for Class-D V4 hook models (R20).
Mutants M01..M10 against tools/shadow/test_hook_models.py.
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
TESTS = ["tools/shadow/test_hook_models.py"]

MUTANTS: List[Tuple[str, str, str, str, str]] = [
    # M01: 64e9 cut direction error (cut applied to output instead of input)
    (
        "M01",
        "tools/shadow/v4_hook_models.py",
        '        take = (amount_in * cfg.b_bps) // 10000\n        effective_in = amount_in - take\n        if effective_in <= 0:\n            return LocalLegResult(ok=False, reason="ZERO_EFFECTIVE_INPUT")\n\n        # The swap executes with fee = cfg.fee_pips\n        res = quote_leg_v3_v4(\n            sqrt_price_x96=pool_state.sqrt_price_x96,\n            tick=pool_state.tick,\n            liquidity=pool_state.liquidity,\n            fee_pips=cfg.fee_pips,\n            tick_spacing=tick_spacing,\n            window=window,\n            zero_for_one=zero_for_one,\n            amount_in=effective_in,\n        )\n        return res',
        '        res = quote_leg_v3_v4(\n            sqrt_price_x96=pool_state.sqrt_price_x96,\n            tick=pool_state.tick,\n            liquidity=pool_state.liquidity,\n            fee_pips=cfg.fee_pips,\n            tick_spacing=tick_spacing,\n            window=window,\n            zero_for_one=zero_for_one,\n            amount_in=amount_in,\n        )\n        if res.ok:\n            from dataclasses import replace\n            take = (res.amount_out * cfg.b_bps) // 10000\n            return replace(res, amount_out=max(0, res.amount_out - take))\n        return res',
        "M01: 64e9 cut direction error (cut applied to output instead of input)",
    ),

    # M02: e5e7 cut direction error (cut applied to input instead of output)
    (
        "M02",
        "tools/shadow/v4_hook_models.py",
        '        res = quote_leg_v3_v4(\n            sqrt_price_x96=pool_state.sqrt_price_x96,\n            tick=pool_state.tick,\n            liquidity=pool_state.liquidity,\n            fee_pips=fee_opt,\n            tick_spacing=tick_spacing,\n            window=window,\n            zero_for_one=zero_for_one,\n            amount_in=amount_in,\n        )\n        if not res.ok:\n            return res\n\n        pure_out = res.amount_out\n        cut_creator = (pure_out * cfg.creator_bps) // 10000\n        cut_hook = (pure_out * cfg.hook_fee_bps) // 10000\n        actual_out = max(0, pure_out - cut_creator - cut_hook)\n        return replace(res, amount_out=actual_out)',
        '        cut_in = (amount_in * (cfg.creator_bps + cfg.hook_fee_bps)) // 10000\n        effective_in = max(1, amount_in - cut_in)\n        res = quote_leg_v3_v4(\n            sqrt_price_x96=pool_state.sqrt_price_x96,\n            tick=pool_state.tick,\n            liquidity=pool_state.liquidity,\n            fee_pips=fee_opt,\n            tick_spacing=tick_spacing,\n            window=window,\n            zero_for_one=zero_for_one,\n            amount_in=effective_in,\n        )\n        return res',
        "M02: e5e7 cut direction error (cut applied to input instead of output)",
    ),

    # M03: bps denominator error (1000 instead of 10000)
    (
        "M03",
        "tools/shadow/v4_hook_models.py",
        '        take = (amount_in * cfg.b_bps) // 10000',
        '        take = (amount_in * cfg.b_bps) // 1000',
        "M03: bps denominator error (1000 instead of 10000)",
    ),

    # M04: floor truncation replaced with round
    (
        "M04",
        "tools/shadow/v4_hook_models.py",
        '        take = (amount_in * cfg.b_bps) // 10000',
        '        take = round((amount_in * cfg.b_bps) / 10000)',
        "M04: floor truncation replaced with round",
    ),

    # M05: enabled flag ignored (always trusted even when enabled=False)
    (
        "M05",
        "tools/shadow/v4_hook_models.py",
        '        trusted = bool(enabled)\n        reason = None if trusted else "HOOK_DISABLED"',
        '        trusted = True\n        reason = None',
        "M05: enabled flag ignored (always trusted even when enabled=False)",
    ),

    # M06: F does not update dynamically on Swap fee field
    (
        "M06",
        "tools/shadow/pipeline.py",
        '        # R20-HOOK-MODELS: F updates dynamically on Swap event\'s fee field\n        if self._hook_models_enabled and self._hook_model_registry:\n            meta = self.watchlist.get(updated.pool)\n            if meta and meta.get("hook_model_instance"):\n                model = meta["hook_model_instance"]\n                from tools.shadow.v4_hook_models import Hook64e9Model\n                if isinstance(model, Hook64e9Model):\n                    data = log.get("data")\n                    raw_data = (data[2:] if data.startswith("0x") else data) if isinstance(data, str) else ""\n                    fee = None\n                    if len(raw_data) >= 384:\n                        amount0 = int.from_bytes(bytes.fromhex(raw_data[0:64]), "big", signed=True)\n                        amount1 = int.from_bytes(bytes.fromhex(raw_data[64:128]), "big", signed=True)\n                        if amount0 < 0:\n                            fee = updated.v4_swap_fee_zfo\n                        elif amount0 > 0 and amount1 < 0:\n                            fee = updated.v4_swap_fee_ofz\n                        if fee is None:\n                            fee_val = int(raw_data[320:384], 16)\n                            if 0 <= fee_val < 1_000_000:\n                                fee = fee_val\n                    elif updated.v4_swap_fee_zfo is not None or updated.v4_swap_fee_ofz is not None:\n                        fee = updated.v4_swap_fee_zfo if updated.v4_swap_fee_zfo is not None else updated.v4_swap_fee_ofz\n\n                    if fee is not None:\n                        model.update_fee(updated.pool, fee)',
        '        # R20-HOOK-MODELS: F updates dynamically on Swap event\'s fee field\n        if False and self._hook_models_enabled:\n            pass',
        "M06: F does not update dynamically on Swap fee field",
    ),

    # M07: Detection layer hurdle ignores effective hook cut
    (
        "M07",
        "tools/shadow/pipeline.py",
        '        # R20-HOOK-MODELS: effective cost override for modeled V4 hook pools\n        if self._hook_models_enabled and self._hook_model_registry:\n            for state, meta, is_a in ((state_a, meta_a, True), (state_b, meta_b, False)):\n                hook_model = meta.get("hook_model_instance")\n                if hook_model is not None:\n                    pid = meta.get("pool") or meta.get("id") or meta.get("pool_id")\n                    if not hook_model.is_trusted(pid):\n                        reason = hook_model.get_untrusted_reason(pid) or "HOOK_MODEL_UNTRUSTED"\n                        self.stats.signals_skipped_hook_model_untrusted += 1\n                        self.stats.hook_model_untrusted_reasons[reason] = (\n                            self.stats.hook_model_untrusted_reasons.get(reason, 0) + 1\n                        )\n                        return None\n                    eff_fee = hook_model.effective_fee_bps(pid, zero_for_one=True, pool_state=state)\n                    if is_a:\n                        fee_a_bps = eff_fee\n                    else:\n                        fee_b_bps = eff_fee',
        '        # R20-HOOK-MODELS: effective cost override for modeled V4 hook pools\n        if False and self._hook_models_enabled:\n            pass',
        "M07: detection layer hurdle ignores effective hook cut",
    ),

    # M08: Unmodeled hook also passed through in watchlist
    (
        "M08",
        "tools/shadow/pool_watchlist.py",
        '        hooks_addr = str(meta.get("hooks") or key_obj.get("hooks") or "").strip().lower()\n        if norm_models and hooks_addr in norm_models:',
        '        hooks_addr = str(meta.get("hooks") or key_obj.get("hooks") or "").strip().lower()\n        if norm_models:',
        "M08: unmodeled hook also passed through in watchlist",
    ),

    # M09: Enabled even when flag is off
    (
        "M09",
        "tools/shadow/pool_watchlist.py",
        '        if norm_models and hooks_addr in norm_models:',
        '        if hooks_addr == "0x64e9ae1066c47ac4a3cc0a5bd7b135908590e088":',
        "M09: hook pool retained even when --v4-hook-models is off/empty",
    ),

    # M10: e5e7 combined truncation instead of separate floor truncation
    (
        "M10",
        "tools/shadow/v4_hook_models.py",
        '        pure_out = res.amount_out\n        cut_creator = (pure_out * cfg.creator_bps) // 10000\n        cut_hook = (pure_out * cfg.hook_fee_bps) // 10000\n        actual_out = max(0, pure_out - cut_creator - cut_hook)',
        '        pure_out = res.amount_out\n        actual_out = max(0, pure_out - (pure_out * (cfg.creator_bps + cfg.hook_fee_bps)) // 10000)',
        "M10: e5e7 combined truncation instead of separate floor truncation",
    ),

    # M11 (R01): 64e9 bootstrap decodes F/b swapped
    (
        "M11",
        "tools/shadow/v4_hook_models.py",
        'f_pips = int(data_hex[0:64], 16)\n                b_bps = int(data_hex[64:128], 16)',
        'f_pips = int(data_hex[64:128], 16)\n                b_bps = int(data_hex[0:64], 16)',
        "M11: 64e9 bootstrap decodes F/b swapped",
    ),

    # M12 (R02): 64e9 bootstrap enabled word wrong (word 1)
    (
        "M12",
        "tools/shadow/v4_hook_models.py",
        'b_bps = int(data_hex[64:128], 16)\n                enabled = int(data_hex[128:192], 16) != 0',
        'b_bps = int(data_hex[64:128], 16)\n                enabled = int(data_hex[64:128], 16) != 0',
        "M12: 64e9 bootstrap enabled word wrong (word 1)",
    ),

    # M13 (R03): e5e7 creatorBps word index 6
    (
        "M13",
        "tools/shadow/v4_hook_models.py",
        '# word 7 (index 7)\n                creator_bps = int(cfg_hex[64 * 7 : 64 * 8], 16)',
        '# word 7 (index 7)\n                creator_bps = int(cfg_hex[64 * 6 : 64 * 7], 16)',
        "M13: e5e7 creatorBps word index 6",
    ),

    # M14 (R04): e5e7 hookFeeBps selector wrong
    (
        "M14",
        "tools/shadow/v4_hook_models.py",
        'SEL_HOOK_FEE_BPS = "0xea26abcf"',
        'SEL_HOOK_FEE_BPS = "0xea26abcc"',
        "M14: e5e7 hookFeeBps selector wrong",
    ),

    # M15 (R05): 64e9 view selector wrong
    (
        "M15",
        "tools/shadow/v4_hook_models.py",
        'SEL_07EF2190 = "0x07ef2190"',
        'SEL_07EF2190 = "0x07ef2191"',
        "M15: 64e9 view selector wrong",
    ),

    # M16 (R06): update_fee range guard removed (F>=1e6 accepted)
    (
        "M16",
        "tools/shadow/v4_hook_models.py",
        'if 0 <= fee_pips < 1_000_000:',
        'if True:',
        "M16: update_fee range guard removed (F>=1e6 accepted)",
    ),

    # M17 (R07): local_quote _quote_one_leg hook branch bypassed
    (
        "M17",
        "tools/shadow/local_quote.py",
        'if hook_model is not None:\n            pid = pool_meta.get("pool") or pool_meta.get("id") or pool_meta.get("pool_id")\n            if not hook_model.is_trusted(pid):\n                return LocalLegResult(ok=False, reason="HOOK_MODEL_UNTRUSTED")\n            tick_spacing',
        'if False:\n            pid = pool_meta.get("pool") or pool_meta.get("id") or pool_meta.get("pool_id")\n            if not hook_model.is_trusted(pid):\n                return LocalLegResult(ok=False, reason="HOOK_MODEL_UNTRUSTED")\n            tick_spacing',
        "M17: local_quote _quote_one_leg hook branch bypassed",
    ),

    # M18 (R08): _leg_fee_fraction hook branch bypassed
    (
        "M18",
        "tools/shadow/local_quote.py",
        '        hook_model = meta.get("hook_model_instance")\n        if hook_model is not None:\n            pid = meta.get',
        '        hook_model = meta.get("hook_model_instance")\n        if False:\n            pid = meta.get',
        "M18: _leg_fee_fraction hook branch bypassed",
    ),

    # M19 (R09): _leg_fee_fraction ignores untrusted
    (
        "M19",
        "tools/shadow/local_quote.py",
        '            if not hook_model.is_trusted(pid):\n                return None\n            return hook_model.effective_fee_bps',
        '            return hook_model.effective_fee_bps',
        "M19: _leg_fee_fraction ignores untrusted",
    ),

    # M20 (R10): _quote_one_leg ignores untrusted
    (
        "M20",
        "tools/shadow/local_quote.py",
        '            if not hook_model.is_trusted(pid):\n                return LocalLegResult(ok=False, reason="HOOK_MODEL_UNTRUSTED")\n            tick_spacing',
        '            tick_spacing',
        "M20: _quote_one_leg ignores untrusted",
    ),

    # M21 (R11): e5e7 quote ignores v4_effective_fee_pips
    (
        "M21",
        "tools/shadow/v4_hook_models.py",
        '        res = quote_leg_v3_v4(\n            sqrt_price_x96=pool_state.sqrt_price_x96,\n            tick=pool_state.tick,\n            liquidity=pool_state.liquidity,\n            fee_pips=fee_opt,\n            tick_spacing=tick_spacing,\n            window=window,\n            zero_for_one=zero_for_one,\n            amount_in=amount_in,\n        )\n        if not res.ok:',
        '        res = quote_leg_v3_v4(\n            sqrt_price_x96=pool_state.sqrt_price_x96,\n            tick=pool_state.tick,\n            liquidity=pool_state.liquidity,\n            fee_pips=0,\n            tick_spacing=tick_spacing,\n            window=window,\n            zero_for_one=zero_for_one,\n            amount_in=amount_in,\n        )\n        if not res.ok:',
        "M21: e5e7 quote ignores v4_effective_fee_pips (fee=0)",
    ),

    # M22 (R14): pipeline hurdle override applied only to leg A
    (
        "M22",
        "tools/shadow/pipeline.py",
        '                    if is_a:\n                        fee_a_bps = eff_fee\n                    else:\n                        fee_b_bps = eff_fee\n\n        kwargs',
        '                    if is_a:\n                        fee_a_bps = eff_fee\n\n        kwargs',
        "M22: pipeline hurdle override applied only to leg A",
    ),

    # M23 (R15): pipeline F update fallback prefers ofz over zfo
    (
        "M23",
        "tools/shadow/pipeline.py",
        'elif updated.v4_swap_fee_zfo is not None or updated.v4_swap_fee_ofz is not None:\n                        fee = updated.v4_swap_fee_zfo if updated.v4_swap_fee_zfo is not None else updated.v4_swap_fee_ofz',
        'elif updated.v4_swap_fee_zfo is not None or updated.v4_swap_fee_ofz is not None:\n                        fee = updated.v4_swap_fee_ofz if updated.v4_swap_fee_ofz is not None else updated.v4_swap_fee_zfo',
        "M23: pipeline F update fallback prefers ofz over zfo",
    ),

    # M24 (R16): v4_hooks_nonzero blindly trusted
    (
        "M24",
        "tools/shadow/local_state.py",
        '    if pool_meta.get("hook_tier") or pool_meta.get("hook_model"):\n        return False',
        '    return False',
        "M24: v4_hooks_nonzero hook_model tag trusted blindly (always False)",
    ),

    # M25 (R20): e5e7 untrusted-on-bootstrap-failure swallowed
    (
        "M25",
        "tools/shadow/v4_hook_models.py",
        '            except Exception as e:\n                model.set_untrusted(pid, "HOOK_VIEW_READ_FAILED")\n                untrusted_counts["HOOK_VIEW_READ_FAILED"] = untrusted_counts.get("HOOK_VIEW_READ_FAILED", 0) + 1\n\n    return untrusted_counts',
        '            except Exception as e:\n                model.init_pool(pid, 0, 100)\n\n    return untrusted_counts',
        "M25: e5e7 untrusted-on-bootstrap-failure swallowed",
    ),

    # M26 (B1): periodic hook model refresh scheduling removed from runner
    (
        "M26",
        "tools/shadow/runner.py",
        '        if hook_model_registry is not None:\n            hook_refresh_task = asyncio.ensure_future(\n                _periodic_hook_model_refresh(',
        '        if False and hook_model_registry is not None:\n            hook_refresh_task = asyncio.ensure_future(\n                _periodic_hook_model_refresh(',
        "M26: periodic hook model refresh scheduling removed from runner",
    ),

    # M27 (B1): periodic hook model refresh interval unit error (*1000)
    (
        "M27",
        "tools/shadow/runner.py",
        'refresh_interval_s=float(getattr(args, "v4_hook_model_refresh_s", 300.0) or 300.0),\n                    stop_event=stop_event,\n                    pipeline=pipeline,',
        'refresh_interval_s=float(getattr(args, "v4_hook_model_refresh_s", 300.0) or 300.0) * 1000.0,\n                    stop_event=stop_event,\n                    pipeline=pipeline,',
        "M27: periodic hook model refresh interval unit error (*1000)",
    ),

    # M28 (B1): hook model refresh executed synchronously in handle_log hot path
    (
        "M28",
        "tools/shadow/pipeline.py",
        '    def handle_log(self, log: Dict[str, Any], received_monotonic_ns: int) -> List[ShadowOrder]:\n        self._last_log_activity_wall_utc = time.time()',
        '    def handle_log(self, log: Dict[str, Any], received_monotonic_ns: int) -> List[ShadowOrder]:\n        if self._hook_model_registry is not None:\n            self._hook_model_registry.refresh(self.watchlist, self.client)\n        self._last_log_activity_wall_utc = time.time()',
        "M28: hook model refresh executed synchronously in handle_log hot path",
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
    work = Path(tempfile.mkdtemp(prefix="muthook_"))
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

    work = Path(tempfile.mkdtemp(prefix=f"chk_import_hook_{mid}_"))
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
    work = Path(tempfile.mkdtemp(prefix="muthook_ctl_"))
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
    ap.add_argument("--jobs", type=int, default=3)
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
