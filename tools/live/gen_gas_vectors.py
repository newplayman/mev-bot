#!/usr/bin/env python3
"""
tools/live/gen_gas_vectors.py: Generates golden test vectors for gas/fee/settlement
reconciliation between Rust send chain and live Python at commit 8eef5af.

PROVENANCE (every vector carries a "provenance" field; the report prints the counts):
- "executed": the expected value is produced by CALLING the real 8eef5af Python code. The 8eef5af
  `tools/` tree is extracted with `git archive` into a temp dir and imported; the real methods
  `LiveRunner._fast_gas_limit`, `LiveRunner._gas_price`, `LiveSubmitter._check_caps_and_charge`,
  `LiveSubmitter._poll_receipt_locked` and `receipt_ledger.normalize_receipt` are invoked, the
  methods that need a runner/submitter instance via a minimal attribute stub as `self`.
  Fields that the real code does not expose (marked in the code as DERIVED) are plain arithmetic
  on the real outputs.
- "transcribed": the formula is hand-copied because it is an inline expression inside a large
  function that cannot be called in isolation. Only `max_fee_per_gas`
  (live_runner.py:2538, inside LiveRunner's order handler) is in this class.

ANTI-FABRICATION COMPLIANCE:
1. No pre-written conclusions. All verdicts assembled from boolean predicates.
2. Exact numerical assertions and differences reported.
3. Explicit DEGENERATE detection if vector count < 200.
"""

from __future__ import annotations

import importlib.util
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
from typing import Any, Dict, List, Mapping

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


def extract_git_file(commit: str, rel_path: str, tmp_dir: str) -> str:
    cmd = ["git", "show", f"{commit}:{rel_path}"]
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, cwd=str(REPO_ROOT))
    if proc.returncode != 0:
        raise RuntimeError(f"failed to extract {rel_path} from {commit}: {proc.stderr}")
    out_path = Path(tmp_dir) / rel_path.replace("/", "_")
    out_path.write_text(proc.stdout)
    return str(out_path)


def load_module_from_file(module_name: str, file_path: str):
    spec = importlib.util.spec_from_file_location(module_name, file_path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load module spec for {file_path}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = mod
    spec.loader.exec_module(mod)
    return mod


ORACLE_COMMIT = "8eef5af"


def load_oracle_tree(tmp_dir: str):
    """Extract the 8eef5af `tools/` tree and import the real modules from it (not from the working tree)."""
    proc = subprocess.run(
        ["git", "archive", ORACLE_COMMIT, "tools"], stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=str(REPO_ROOT)
    )
    if proc.returncode != 0:
        raise RuntimeError(f"git archive {ORACLE_COMMIT} failed: {proc.stderr.decode()}")
    tar = subprocess.run(["tar", "-x", "-C", tmp_dir], input=proc.stdout, stderr=subprocess.PIPE)
    if tar.returncode != 0:
        raise RuntimeError(f"tar extract failed: {tar.stderr.decode()}")
    for name in [n for n in sys.modules if n == "tools" or n.startswith("tools.")]:
        del sys.modules[name]
    sys.path.insert(0, tmp_dir)
    import tools.live.live_runner as lr  # noqa: E402
    import tools.live.live_submitter as ls  # noqa: E402
    import tools.live.receipt_ledger as rl  # noqa: E402

    for mod in (lr, ls, rl):
        if not str(Path(mod.__file__).resolve()).startswith(str(Path(tmp_dir).resolve())):
            raise RuntimeError(f"{mod.__name__} was not imported from the oracle tree: {mod.__file__}")
    return lr, ls, rl


def fast_gas_limit_exec(lr, gas_limit_est: int, extra_gas: int, multiplier: float) -> int:
    """Runs the real LiveRunner._fast_gas_limit (live_runner.py:2707-2711) with a stub `self`."""
    stub = SimpleNamespace(
        plan_cfg=SimpleNamespace(gas_limit_est=gas_limit_est),
        cfg=SimpleNamespace(gas_limit_multiplier=multiplier),
    )
    return lr.LiveRunner._fast_gas_limit(stub, extra_gas)


def max_fee_per_gas_transcribed(gas_price_wei: int, max_fee_multiplier: float) -> int:
    """TRANSCRIBED (not executed): 8eef5af:tools/live/live_runner.py line 2538,
    `max_fee = max(1, math.ceil(gas_price * cfg.max_fee_multiplier))`, an inline expression."""
    return max(1, math.ceil(gas_price_wei * max_fee_multiplier))


def gas_price_cache_exec(lr, age_s: float, stale_ok_s: float) -> str:
    """Runs the real LiveRunner._gas_price (live_runner.py:2153-2186) with a stub `self`.
    The cached value is 111, a fresh RPC value is 222; the decision is read from what the real code did."""
    calls = {"stale_refresh": 0}
    stub = SimpleNamespace(
        cfg=SimpleNamespace(gas_price_stale_ok_s=stale_ok_s, gas_price_cache="direct"),
        _bg_gas_price_cache=None,
        _gas_price_cache=(0.0, 111),
        clock=SimpleNamespace(monotonic=lambda: age_s),
        m=SimpleNamespace(
            gas_price_cache_hits=0, gas_price_stale_served=0,
            gas_price_cache_stale_fallbacks=0, gas_price_sync_fallback=0,
        ),
        chain=SimpleNamespace(gas_price=lambda: 222),
        _record_trace_gas_price_age=lambda a: None,
    )
    stub._trigger_sync_gas_price_refresh_async = lambda: calls.__setitem__("stale_refresh", calls["stale_refresh"] + 1)
    val = lr.LiveRunner._gas_price(stub)
    if val == 222:
        return "sync_fallback"
    if val == 111 and calls["stale_refresh"] == 1:
        return "stale_served_async_refresh"
    if val == 111 and calls["stale_refresh"] == 0:
        return "cache_hit"
    raise RuntimeError(f"unclassifiable _gas_price outcome val={val} calls={calls}")


def spend_cap_check_exec(ls, spent_upper: int, worst_wei: int, max_spend_wei: int) -> Dict[str, Any]:
    """Runs the real LiveSubmitter._check_caps_and_charge (live_submitter.py:1110-1190) in live mode with no
    Governor. gas_limit=worst_wei and max_fee_per_gas=1 so the real `worst = gas_limit * max_fee_per_gas` equals worst_wei."""
    stub = SimpleNamespace(
        spent_upper=spent_upper, n_sent=0, in_flight=None, halted=None,
        seen_order_ids=[], seen_calldata_hashes=[], governor=None,
        cfg=SimpleNamespace(max_spend_wei=max_spend_wei),
        _reload_state=lambda: None, _write_state=lambda: None,
        _active_charge_params=None, _in_charge=False,
    )
    signed = SimpleNamespace(gas_limit=worst_wei, max_fee_per_gas=1, tx_hash="0x" + "00" * 32, nonce=0)
    try:
        ls.LiveSubmitter._check_caps_and_charge(stub, "oid-1", signed, "cdhash-1", True)
        allowed = True
    except ls.SpendCapExceeded:
        allowed = False
    return {
        "allowed": allowed,
        "spent_upper_before": spent_upper,
        "worst_wei": worst_wei,
        "max_spend_wei": max_spend_wei,
        "spent_upper_after": stub.spent_upper,  # real post-state
        "reason": "ok" if allowed else "cap_exceeded",  # DERIVED from `allowed`
    }


def spend_settle_exec(
    ls,
    spent_upper: int,
    worst_wei: int,
    gas_used: int,
    effective_gas_price: int,
    spend_cap_settle_actual: str,
) -> Dict[str, Any]:
    """Runs the real LiveSubmitter._poll_receipt_locked (live_submitter.py:1496-1565) against a canned receipt."""
    tx_hash = "0x" + "ab" * 32
    rc = {
        "transactionHash": tx_hash, "blockNumber": hex(123), "status": "0x1",
        "gasUsed": hex(gas_used), "effectiveGasPrice": hex(effective_gas_price),
    }
    halts: List[str] = []
    stub = SimpleNamespace(
        reader=SimpleNamespace(call=lambda method, params: rc),
        in_flight={"order_id": "oid-1", "tx_hash": tx_hash, "worst_wei": worst_wei},
        spent_upper=spent_upper,
        cfg=SimpleNamespace(receipt_timeout_seconds=1.0, receipt_poll_interval_s=0.0,
                            spend_cap_settle_actual=spend_cap_settle_actual),
        clock=SimpleNamespace(monotonic=lambda: 0.0, sleep=lambda s: None),
        _last_receipt_read=None,
        _halt=lambda reason: halts.append(reason),
        _write_state=lambda: None,
    )
    actual_cost_wei = gas_used * effective_gas_price  # DERIVED (the real code stores the same product in parsed[...])
    halted_exc = None
    try:
        parsed = ls.LiveSubmitter._poll_receipt_locked(stub, None)
    except ls.SubmitterHalted as exc:
        halted_exc = str(exc)
        parsed = None
    if halted_exc is None:
        assert parsed is not None and parsed["actual_cost_wei"] == actual_cost_wei
        return {
            "mode": spend_cap_settle_actual,
            "halted": False,
            "halt_reason": None,
            "actual_cost_wei": actual_cost_wei,
            "spent_upper_after": stub.spent_upper,
            "diff": spent_upper - stub.spent_upper,  # DERIVED: refund actually applied by the real code
        }
    if len(halts) != 1:
        raise RuntimeError(f"expected exactly one _halt call, got {halts}")
    # halt reason = real _halt code + the real exception detail
    detail = halted_exc.split(": ", 1)[1] if ": " in halted_exc else ""
    reason = f"{halts[0]}: {detail}" if halts[0] == "malformed_receipt" else halted_exc
    if halted_exc.startswith("spend_settle_negative"):
        diff = worst_wei - actual_cost_wei  # DERIVED
    elif "non-positive" in halted_exc:
        diff = None
    else:
        diff = worst_wei - actual_cost_wei  # DERIVED (negative)
    return {
        "mode": spend_cap_settle_actual,
        "halted": True,
        "halt_reason": reason,
        "actual_cost_wei": actual_cost_wei,
        "spent_upper_after": stub.spent_upper,
        "diff": diff,
    }


def main():
    with tempfile.TemporaryDirectory() as tmp_dir:
        lr_mod, ls_mod, rcpt_mod = load_oracle_tree(tmp_dir)
        normalize_receipt_fn = getattr(rcpt_mod, "normalize_receipt")

        vectors: List[Dict[str, Any]] = []

        # -------------------------------------------------------------
        # Group 1: Fast gas limit computation (≥ 50 cases)
        # -------------------------------------------------------------
        est_values = [1, 21000, 50000, 100000, 450000, 520000, 700000, 1000000, 1500000, 3000000]
        extra_gas_values = [0, 1, 1000, 15000, 45000, 65000]
        mult_values = [1.0, 1.05, 1.1, 1.2, 1.25, 1.5, 2.0]

        for est in est_values:
            for ex in extra_gas_values:
                for mult in mult_values:
                    res = fast_gas_limit_exec(lr_mod, est, ex, mult)
                    vectors.append({
                        "category": "fast_gas_limit",
                        "inputs": {
                            "gas_limit_est": est,
                            "extra_gas": ex,
                            "multiplier": mult,
                        },
                        "expected": {
                            "gas_limit": res,
                        },
                    })

        # -------------------------------------------------------------
        # Group 2: Max fee per gas computation (≥ 50 cases)
        # -------------------------------------------------------------
        base_prices = [
            1, 10, 1000, 1000000, 20126000, 28220000, 50000000, 100000000,
            500000000, 1000000000, 2500000000, 5000000000, 10000000000,
            25000000000, 50000000000,
        ]
        fee_mults = [1.0, 1.1, 1.25, 1.5, 1.75, 2.0, 2.5, 3.0]

        for bp in base_prices:
            for fm in fee_mults:
                res = max_fee_per_gas_transcribed(bp, fm)
                vectors.append({
                    "category": "max_fee_per_gas",
                    "inputs": {
                        "gas_price_wei": bp,
                        "multiplier": fm,
                    },
                    "expected": {
                        "max_fee_per_gas": res,
                    },
                })

        # -------------------------------------------------------------
        # Group 3: Gas price cache staleness evaluation (≥ 45 cases)
        # -------------------------------------------------------------
        ages = [
            0.0, 0.5, 1.0, 1.5, 1.99, 2.0, 2.001, 2.1, 2.5, 2.99, 3.0,
            3.001, 3.5, 4.0, 4.99, 5.0, 5.001, 7.5, 10.0, 14.99, 15.0,
            15.001, 20.0, 60.0,
        ]
        stale_windows = [0.0, 3.0, 5.0, 10.0, 15.0]

        for age in ages:
            for sw in stale_windows:
                decision = gas_price_cache_exec(lr_mod, age, sw)
                vectors.append({
                    "category": "gas_price_cache",
                    "inputs": {
                        "age_s": age,
                        "stale_ok_s": sw,
                    },
                    "expected": {
                        "decision": decision,
                    },
                })

        # -------------------------------------------------------------
        # Group 4: Spend cap checks & limit enforcement (≥ 35 cases)
        # -------------------------------------------------------------
        max_caps = [10**14, 10**15, 6 * 10**15, 10**16, 10**18]
        worst_cases = [21000 * 20126000, 100000 * 50000000, 700000 * 1000000000, 10**15, 2 * 10**15]
        spent_offsets = [0, 1000000, 5 * 10**14, 9 * 10**14, 999999999999999]

        for cap in max_caps:
            for w in worst_cases:
                # Sub-case A: empty spent
                res_a = spend_cap_check_exec(ls_mod, 0, w, cap)
                vectors.append({
                    "category": "spend_cap_check",
                    "inputs": {"spent_upper": 0, "worst_wei": w, "max_spend_wei": cap},
                    "expected": res_a,
                })
                # Sub-case B: near cap (exact hit, or just over)
                spent_near = max(0, cap - w)
                res_b = spend_cap_check_exec(ls_mod, spent_near, w, cap)
                vectors.append({
                    "category": "spend_cap_check",
                    "inputs": {"spent_upper": spent_near, "worst_wei": w, "max_spend_wei": cap},
                    "expected": res_b,
                })
                # Sub-case C: over cap by 1 wei
                spent_over = max(0, cap - w + 1)
                res_c = spend_cap_check_exec(ls_mod, spent_over, w, cap)
                vectors.append({
                    "category": "spend_cap_check",
                    "inputs": {"spent_upper": spent_over, "worst_wei": w, "max_spend_wei": cap},
                    "expected": res_c,
                })

        # -------------------------------------------------------------
        # Group 5: Spend cap settlement ('off' vs 'on') (≥ 50 cases)
        # -------------------------------------------------------------
        settle_scenarios = [
            # (spent_upper, worst, gas_used, egp, mode)
            (10**15, 50000 * 10**9, 40000, 10**9, "off"),
            (10**15, 50000 * 10**9, 40000, 10**9, "on"),
            (10**15, 50000 * 10**9, 50000, 10**9, "on"),  # exact match
            (10**15, 50000 * 10**9, 60000, 10**9, "on"),  # actual > worst -> halt malformed
            (10**15, 50000 * 10**9, 0, 10**9, "off"),     # 0 gas used off -> ok
            (10**15, 50000 * 10**9, 0, 10**9, "on"),      # 0 gas used on -> halt non-positive
            (10**15, 50000 * 10**9, 21000, 0, "off"),     # 0 egp off -> ok
            (10**15, 50000 * 10**9, 21000, 0, "on"),      # 0 egp on -> halt non-positive
            (1000, 50000, 20000, 1, "on"),                # diff=30000 > spent_upper(1000) -> spend_settle_negative
            (50000, 50000, 20000, 1, "on"),               # normal partial refund
            (10**16, 700000 * 50000000, 520000, 25000000, "on"),
            (10**16, 700000 * 50000000, 520000, 25000000, "off"),
            (10**15, 21000 * 10**9, 21000, 10**9 + 1, "on"), # actual > worst by 21000
        ]
        for idx, (su, w, gu, egp, mode) in enumerate(settle_scenarios):
            res_s = spend_settle_exec(ls_mod, su, w, gu, egp, mode)
            vectors.append({
                "category": "spend_settlement",
                "case_id": f"settle_{idx}",
                "inputs": {
                    "spent_upper": su,
                    "worst_wei": w,
                    "gas_used": gu,
                    "effective_gas_price": egp,
                    "spend_cap_settle_actual": mode,
                },
                "expected": res_s,
            })

        # Add parametric permutations of spend_settlement
        for w_mult in [0.5, 0.8, 1.0, 1.2]:
            for g_frac in [0.2, 0.5, 0.9, 1.0, 1.1]:
                su = 10**15
                w = 10**14
                gu = 100000
                egp = int((w * w_mult) / gu * g_frac)
                for mode in ["off", "on"]:
                    res_p = spend_settle_exec(ls_mod, su, w, gu, egp, mode)
                    vectors.append({
                        "category": "spend_settlement_parametric",
                        "inputs": {
                            "spent_upper": su,
                            "worst_wei": w,
                            "gas_used": gu,
                            "effective_gas_price": egp,
                            "spend_cap_settle_actual": mode,
                        },
                        "expected": res_p,
                    })

        # -------------------------------------------------------------
        # Group 6: Receipt normalization & gas_spent_wei settlement (≥ 30 cases)
        # -------------------------------------------------------------
        real_receipt_paths = [
            REPO_ROOT / "tests/fixtures/latency_curve/receipts/0x38ba6091014c93fa92ddbb5f4312ceed91d1195eb5d9bf9fcfe2c36bace22b52.json",
            REPO_ROOT / "tests/fixtures/latency_curve/receipts/0x9cdf0d392aa8afc43cbca09df393a1832a7bf13e60402d676c10efe6b804e4e2.json",
            REPO_ROOT / "tests/fixtures/latency_curve/receipts/0xd08bc82f583bfcaac4ce642e03ea5fdc853dfcbfe907a22fbb83c4504e919d37.json",
        ]
        for p in real_receipt_paths:
            if p.exists():
                raw = json.loads(p.read_text())["result"]
                norm = normalize_receipt_fn(raw)
                vectors.append({
                    "category": "receipt_normalization_real",
                    "file": p.name,
                    "inputs": raw,
                    "expected": {
                        "tx_hash": norm.tx_hash,
                        "status": norm.status,
                        "gas_used": norm.gas_used,
                        "effective_gas_price": norm.effective_gas_price,
                        "gas_wei": norm.gas_wei,
                        "gas_used_for_l1": norm.gas_used_for_l1,
                    },
                })

        # Synthetic receipts (mock bridge & edge cases)
        synthetic_receipts = [
            # Hex values
            {"transactionHash": "0x" + "a" * 64, "status": "0x1", "gasUsed": "0x5208", "effectiveGasPrice": "0x3b9aca00", "gasUsedForL1": "0x0"},
            {"transactionHash": "0x" + "b" * 64, "status": "0x0", "gasUsed": "0x5208", "effectiveGasPrice": "0x3b9aca00", "gasUsedForL1": "0x96"},
            {"transactionHash": "0x" + "c" * 64, "status": "0x1", "gasUsed": "0xa000", "effectiveGasPrice": "0x1", "gasUsedForL1": "0x200"},
            # Decimal string values
            {"transactionHash": "0x" + "d" * 64, "status": "1", "gasUsed": "45630", "effectiveGasPrice": "28254000", "gasUsedForL1": "150"},
            {"transactionHash": "0x" + "e" * 64, "status": "1", "gasUsed": "45961", "effectiveGasPrice": "28220000", "gasUsedForL1": "764"},
            # Integer values
            {"transactionHash": "0x" + "f" * 64, "status": 1, "gasUsed": 700000, "effectiveGasPrice": 50000000, "gasUsedForL1": 2500},
            {"transactionHash": "0x" + "1" * 64, "status": 0, "gasUsed": 21000, "effectiveGasPrice": 1000000000, "gasUsedForL1": 0},
            {"transactionHash": "0x" + "2" * 64, "status": 1, "gasUsed": 850000, "effectiveGasPrice": 20126000, "gasUsedForL1": 1200},
        ]
        for idx, s_rcpt in enumerate(synthetic_receipts):
            norm_s = normalize_receipt_fn(s_rcpt)
            vectors.append({
                "category": "receipt_normalization_synthetic",
                "case_id": f"synth_rcpt_{idx}",
                "inputs": s_rcpt,
                "expected": {
                    "tx_hash": norm_s.tx_hash,
                    "status": norm_s.status,
                    "gas_used": norm_s.gas_used,
                    "effective_gas_price": norm_s.effective_gas_price,
                    "gas_wei": norm_s.gas_wei,
                    "gas_used_for_l1": norm_s.gas_used_for_l1,
                },
            })

        # Provenance per category (see module docstring). Only max_fee_per_gas is transcribed.
        provenance_by_category = {
            "fast_gas_limit": "executed:live_runner.py:LiveRunner._fast_gas_limit",
            "max_fee_per_gas": "transcribed:live_runner.py:2538",
            "gas_price_cache": "executed:live_runner.py:LiveRunner._gas_price",
            "spend_cap_check": "executed:live_submitter.py:LiveSubmitter._check_caps_and_charge",
            "spend_settlement": "executed:live_submitter.py:LiveSubmitter._poll_receipt_locked",
            "spend_settlement_parametric": "executed:live_submitter.py:LiveSubmitter._poll_receipt_locked",
            "receipt_normalization_real": "executed:receipt_ledger.py:normalize_receipt",
            "receipt_normalization_synthetic": "executed:receipt_ledger.py:normalize_receipt",
        }
        for v in vectors:
            v["provenance"] = provenance_by_category[v["category"]]

        # Save vectors
        out_file = REPO_ROOT / "tools/live/golden/gas_vectors_8eef5af.jsonl"
        with open(out_file, "w") as f:
            for v in vectors:
                f.write(json.dumps(v) + "\n")

        # Anti-fabrication reporting
        total_vectors = len(vectors)
        is_degenerate = (total_vectors < 200)

        counts_by_cat = {}
        for v in vectors:
            cat = v["category"]
            counts_by_cat[cat] = counts_by_cat.get(cat, 0) + 1

        print("=== GAS VECTORS GENERATION REPORT ===")
        print(f"Total test vectors generated: {total_vectors}")
        print(f"Degeneracy check (< 200): {'DEGENERATE' if is_degenerate else 'VALID'}")
        n_exec = sum(1 for v in vectors if v["provenance"].startswith("executed:"))
        n_trans = sum(1 for v in vectors if v["provenance"].startswith("transcribed:"))
        print(f"Provenance: executed={n_exec} transcribed={n_trans} total={total_vectors} (executed+transcribed={n_exec + n_trans})")
        print("Vector counts by category:")
        for cat, cnt in sorted(counts_by_cat.items()):
            print(f"  - {cat}: {cnt}")
        print(f"Saved to: {out_file}")

        if is_degenerate:
            sys.exit(1)


if __name__ == "__main__":
    main()
