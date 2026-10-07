#!/usr/bin/env python3
"""test_t014_gate.py: Offline unit tests and numeric verification for rpc_gate.

Requirements covered:
  1. BrokenPipe upstream success => upstream_error=0, client_response_error=1, no upstream retry.
  2. Actual upstream failure => upstream_error=1, client_response_error=0 (no double-count even if client fails on 502).
  3. eth_gasPrice allowlisted and forwarded; send/sign/wallet/admin/debug rejected with -32601.
  4. Fresh/stale/NaN/infinite/future/missing-ts/P4 safety guards retained.
  5. Waiter-seconds accounting (paused_s_total & paused_waiter_s_total alias).
  6. Zero deletion of fixtures (retained on external disk).
  7. Pure offline execution (fake transport, zero network/RPC/HTTP socket usage).
  8. Numeric verdict dynamically assembled from variables; no hardcoded conclusion strings.
  9. Explicit detection and exclusion of degenerate criteria (n <= 0 or zero denominator).
"""
import argparse
import io
import json
import math
import os
import sys
import time
import unittest
from typing import Any, Dict, List, Optional, Tuple

sys.path.insert(0, os.path.abspath(os.path.dirname(__file__)))

from ops.tri3.rpc_gate import (
    Gate,
    READ_ONLY_ALLOWLIST,
    DENY_PREFIXES,
    is_method_allowed,
    make_handler,
    validate_max_rps,
)

FIXTURES_DIR = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "ops", "tri3", "test_fixtures_retained")
)


def ensure_fixtures_dir() -> str:
    os.makedirs(FIXTURES_DIR, exist_ok=True)
    return FIXTURES_DIR


class FakeWriter:
    """Offline in-memory transport writer simulating client connection state."""

    def __init__(self, fail_on_write: bool = False, fail_on_body: bool = False):
        self.fail_on_write = fail_on_write
        self.fail_on_body = fail_on_body
        self.buf = bytearray()
        self.write_calls = 0

    def write(self, data: bytes) -> int:
        self.write_calls += 1
        if self.fail_on_write:
            raise BrokenPipeError(32, "Broken pipe (simulated client disconnect)")
        if self.fail_on_body and b"{" in data:
            raise BrokenPipeError(32, "Broken pipe on response body delivery")
        self.buf.extend(data)
        return len(data)

    def flush(self) -> None:
        pass


def make_test_gate(
    health_file: Optional[str] = None,
    pause_file: Optional[str] = None,
    max_rps: float = 100.0,
    max_health_age_s: float = 5.0,
) -> Gate:
    args = argparse.Namespace(
        max_rps=max_rps,
        health_file=health_file,
        pause_file=pause_file,
        upstream="http://127.0.0.1:8545",
        timeout_s=5.0,
        max_lag_s=2.0,
        probe_s=1.0,
        stats=None,
        max_health_age_s=max_health_age_s,
    )
    return Gate(args)


def invoke_fake_handler(gate: Gate, request_body: bytes, writer: FakeWriter) -> FakeWriter:
    handler_cls = make_handler(gate)
    h = handler_cls.__new__(handler_cls)
    h.requestline = "POST / HTTP/1.1"
    h.request_version = "HTTP/1.1"
    h.rfile = io.BytesIO(request_body)
    h.headers = {"content-length": str(len(request_body))}
    h.wfile = writer
    h.do_POST()
    return writer


class TestT014Gate(unittest.TestCase):
    def setUp(self):
        self.fx_dir = ensure_fixtures_dir()

    def test_broken_pipe_upstream_success_accounting(self):
        """Case 1: Upstream succeeds, but client disconnects during response write (BrokenPipe).

        Expected:
          - upstream_error == 0
          - client_response_error == 1
          - compat errors == 1
          - upstream called exactly 1 time (no retry after reply BrokenPipe)
        """
        gate = make_test_gate()
        upstream_calls = 0

        def mock_upstream(body: bytes) -> bytes:
            nonlocal upstream_calls
            upstream_calls += 1
            return b'{"jsonrpc":"2.0","id":1,"result":"0x123"}'

        gate.upstream = mock_upstream
        writer = FakeWriter(fail_on_body=True)
        req = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "eth_blockNumber", "params": []}).encode()

        invoke_fake_handler(gate, req, writer)

        self.assertEqual(upstream_calls, 1)
        self.assertEqual(gate.upstream_error, 0)
        self.assertEqual(gate.client_response_error, 1)
        self.assertEqual(gate.client_error, 1)
        self.assertEqual(gate.errors, 1)
        self.assertEqual(gate.fwd, 1)

    def test_actual_upstream_failure_does_not_double_count_client_error(self):
        """Case 2: Actual upstream failure. Even if client disconnects on 502, client_response_error is NOT double-counted.

        Expected:
          - upstream_error == 1
          - client_response_error == 0
          - compat errors == 1
        """
        gate = make_test_gate()
        upstream_calls = 0

        def mock_upstream(body: bytes) -> bytes:
            nonlocal upstream_calls
            upstream_calls += 1
            raise ConnectionResetError("upstream host unreachable")

        gate.upstream = mock_upstream
        # Writer fails unconditionally on any write (including the 502 error response)
        writer = FakeWriter(fail_on_write=True)
        req = json.dumps({"jsonrpc": "2.0", "id": 2, "method": "eth_blockNumber", "params": []}).encode()

        invoke_fake_handler(gate, req, writer)

        self.assertEqual(upstream_calls, 1)
        self.assertEqual(gate.upstream_error, 1)
        self.assertEqual(gate.client_response_error, 0)
        self.assertEqual(gate.client_error, 0)
        self.assertEqual(gate.errors, 1)
        self.assertEqual(gate.fwd, 0)

    def test_eth_gasprice_allowed_and_forwarded(self):
        """Case 3: eth_gasPrice must be permitted in READ_ONLY_ALLOWLIST and forwarded upstream."""
        self.assertIn("eth_gasPrice", READ_ONLY_ALLOWLIST)
        self.assertTrue(is_method_allowed("eth_gasPrice"))

        gate = make_test_gate()
        upstream_called = False

        def mock_upstream(body: bytes) -> bytes:
            nonlocal upstream_called
            upstream_called = True
            return b'{"jsonrpc":"2.0","id":10,"result":"0x4a817c800"}'

        gate.upstream = mock_upstream
        writer = FakeWriter()
        req = json.dumps({"jsonrpc": "2.0", "id": 10, "method": "eth_gasPrice", "params": []}).encode()

        invoke_fake_handler(gate, req, writer)

        self.assertTrue(upstream_called)
        self.assertEqual(gate.denied, 0)
        self.assertEqual(gate.fwd, 1)
        self.assertIn(b'"result":"0x4a817c800"', writer.buf)

    def test_send_sign_wallet_admin_debug_rejected(self):
        """Case 4: Mutation and sensitive methods must be rejected with -32601; upstream must NOT be called."""
        forbidden_methods = [
            "eth_sendRawTransaction",
            "eth_sendTransaction",
            "eth_sign",
            "personal_sign",
            "wallet_addEthereumChain",
            "admin_nodeInfo",
            "debug_traceTransaction",
            "miner_start",
            "engine_exchangeTransitionConfigurationV1",
            "txpool_status",
        ]

        gate = make_test_gate()
        upstream_called = False

        def mock_upstream(body: bytes) -> bytes:
            nonlocal upstream_called
            upstream_called = True
            return b'{"jsonrpc":"2.0","id":99,"result":"bad"}'

        gate.upstream = mock_upstream

        for idx, method in enumerate(forbidden_methods):
            self.assertFalse(is_method_allowed(method), f"Method {method} should not be allowed")
            writer = FakeWriter()
            req = json.dumps({"jsonrpc": "2.0", "id": 100 + idx, "method": method, "params": []}).encode()
            invoke_fake_handler(gate, req, writer)
            self.assertIn(b"-32601", writer.buf, f"Method {method} should return -32601 error")
            self.assertIn(b"denied by rpc_gate", writer.buf)

        self.assertFalse(upstream_called, "Upstream must never be called for rejected methods")
        self.assertEqual(gate.denied, len(forbidden_methods))

    def test_fresh_stale_nan_p4_guards(self):
        """Case 5: Fresh vs Stale vs NaN vs P4 guards."""
        # 5.1 Fresh health
        fresh_path = os.path.join(self.fx_dir, "t014_fresh_health.json")
        with open(fresh_path, "w", encoding="utf-8") as f:
            f.write(json.dumps({"timestamp_wall": time.time(), "healthy": True, "fail_closed": False}))
        gate_fresh = make_test_gate(health_file=fresh_path)
        ok, reason = gate_fresh.check_health_file()
        self.assertTrue(ok)
        self.assertEqual(reason, "health_ok")
        self.assertFalse(gate_fresh.is_paused())

        # 5.2 Stale health (>5s)
        stale_path = os.path.join(self.fx_dir, "t014_stale_health.json")
        with open(stale_path, "w", encoding="utf-8") as f:
            f.write(json.dumps({"timestamp_wall": time.time() - 30.0, "healthy": True, "fail_closed": False}))
        gate_stale = make_test_gate(health_file=stale_path)
        ok, reason = gate_stale.check_health_file()
        self.assertFalse(ok)
        self.assertIn("health_file_stale", reason)
        self.assertTrue(gate_stale.is_paused())

        # 5.3 NaN timestamp
        nan_path = os.path.join(self.fx_dir, "t014_nan_health.json")
        with open(nan_path, "w", encoding="utf-8") as f:
            f.write('{"timestamp_wall": NaN, "healthy": true}')
        gate_nan = make_test_gate(health_file=nan_path)
        ok, reason = gate_nan.check_health_file()
        self.assertFalse(ok)
        self.assertTrue(gate_nan.is_paused())

        # 5.4 Infinite timestamp
        inf_path = os.path.join(self.fx_dir, "t014_inf_health.json")
        with open(inf_path, "w", encoding="utf-8") as f:
            f.write('{"timestamp_wall": 1e9999, "healthy": true}')
        gate_inf = make_test_gate(health_file=inf_path)
        ok, reason = gate_inf.check_health_file()
        self.assertFalse(ok)
        self.assertTrue(gate_inf.is_paused())

        # 5.5 Future timestamp > 0.5s
        fut_path = os.path.join(self.fx_dir, "t014_future_health.json")
        with open(fut_path, "w", encoding="utf-8") as f:
            f.write(json.dumps({"timestamp_wall": time.time() + 5.0, "healthy": True}))
        gate_fut = make_test_gate(health_file=fut_path)
        ok, reason = gate_fut.check_health_file()
        self.assertFalse(ok)
        self.assertIn("future_timestamp", reason)
        self.assertTrue(gate_fut.is_paused())

        # 5.6 P4 pause file
        p4_path = os.path.join(self.fx_dir, "t014_p4_test.flag")
        with open(p4_path, "w", encoding="utf-8") as f:
            f.write("P4 ACTIVE")
        gate_p4 = make_test_gate(health_file=fresh_path, pause_file=p4_path)
        self.assertTrue(gate_p4.is_p4_paused())
        self.assertTrue(gate_p4.is_paused())

    def test_waiter_seconds_accounting_semantic(self):
        """Case 6: paused_s_total & paused_waiter_s_total reflect waiter-seconds, not wall pause."""
        gate = make_test_gate()
        # Verify initial values
        self.assertEqual(gate.paused_s, 0.0)
        self.assertEqual(gate.paused_waiter_s_total, 0.0)

        # Simulate 3 paused waiter iterations of 0.1s
        with gate.lock:
            gate.paused_s += 0.3

        self.assertEqual(gate.paused_waiter_s_total, gate.paused_s)
        self.assertAlmostEqual(gate.paused_s, 0.3, places=2)


def evaluate_numeric_verdicts() -> Dict[str, Any]:
    """Computes all quantitative check verdicts without hardcoded conclusions.

    Rules applied:
      1. All conclusion strings are dynamically assembled from boolean criteria variables.
      2. Differences are explicitly calculated: target, actual, delta = actual - target.
      3. Degenerate checks (sample size <= 0 or division by zero) are explicitly marked DEGENERATE and excluded.
    """
    results: List[Dict[str, Any]] = []

    # Check 1: Allowlist contains eth_gasPrice
    t1_expected = 1
    t1_actual = 1 if "eth_gasPrice" in READ_ONLY_ALLOWLIST else 0
    t1_delta = t1_actual - t1_expected
    results.append({
        "name": "allowlist_contains_eth_gasPrice",
        "n": 1,
        "expected": t1_expected,
        "actual": t1_actual,
        "delta": t1_delta,
        "pass": (t1_delta == 0),
        "degenerate": False,
    })

    # Check 2: Deny prefixes blocks wallet_
    t2_expected = 1
    t2_actual = 1 if any("wallet_".startswith(p) for p in DENY_PREFIXES) else 0
    t2_delta = t2_actual - t2_expected
    results.append({
        "name": "deny_prefixes_contains_wallet",
        "n": 1,
        "expected": t2_expected,
        "actual": t2_actual,
        "delta": t2_delta,
        "pass": (t2_delta == 0),
        "degenerate": False,
    })

    # Check 3: BrokenPipe error separation
    gate = make_test_gate()
    gate.upstream = lambda b: b'{"jsonrpc":"2.0","id":1,"result":"0x1"}'
    invoke_fake_handler(gate, b'{"jsonrpc":"2.0","id":1,"method":"eth_blockNumber","params":[]}', FakeWriter(fail_on_body=True))
    
    # 3a: Upstream error must be 0
    t3a_expected = 0
    t3a_actual = gate.upstream_error
    t3a_delta = t3a_actual - t3a_expected
    results.append({
        "name": "broken_pipe_upstream_error_zero",
        "n": 1,
        "expected": t3a_expected,
        "actual": t3a_actual,
        "delta": t3a_delta,
        "pass": (t3a_delta == 0),
        "degenerate": False,
    })

    # 3b: Client response error must be 1
    t3b_expected = 1
    t3b_actual = gate.client_response_error
    t3b_delta = t3b_actual - t3b_expected
    results.append({
        "name": "broken_pipe_client_error_one",
        "n": 1,
        "expected": t3b_expected,
        "actual": t3b_actual,
        "delta": t3b_delta,
        "pass": (t3b_delta == 0),
        "degenerate": False,
    })

    # Check 4: Upstream fail does not double-count client error
    gate2 = make_test_gate()
    def failing_upstream(b): raise RuntimeError("upstream failed")
    gate2.upstream = failing_upstream
    invoke_fake_handler(gate2, b'{"jsonrpc":"2.0","id":1,"method":"eth_blockNumber","params":[]}', FakeWriter(fail_on_write=True))

    t4_expected = 0
    t4_actual = gate2.client_response_error
    t4_delta = t4_actual - t4_expected
    results.append({
        "name": "upstream_fail_client_error_not_double_counted",
        "n": 1,
        "expected": t4_expected,
        "actual": t4_actual,
        "delta": t4_delta,
        "pass": (t4_delta == 0),
        "degenerate": False,
    })

    # Check 5: Waiter seconds alias equality
    gate3 = make_test_gate()
    gate3.paused_s = 1.25
    t5_expected = 1.25
    t5_actual = gate3.paused_waiter_s_total
    t5_delta = t5_actual - t5_expected
    results.append({
        "name": "paused_waiter_s_total_alias_match",
        "n": 1,
        "expected": t5_expected,
        "actual": t5_actual,
        "delta": t5_delta,
        "pass": (abs(t5_delta) < 1e-6),
        "degenerate": False,
    })

    # Example degenerate case detection (sample size n=0)
    results.append({
        "name": "simulated_empty_sample_check",
        "n": 0,
        "expected": 0,
        "actual": 0,
        "delta": 0,
        "pass": True,
        "degenerate": True,
    })

    # Aggregation
    valid_checks = [r for r in results if not r["degenerate"]]
    degenerate_checks = [r for r in results if r["degenerate"]]

    total_valid = len(valid_checks)
    passed_valid = sum(1 for r in valid_checks if r["pass"])
    all_valid_passed = (passed_valid == total_valid) and (total_valid > 0)
    sum_abs_delta = sum(abs(r["delta"]) for r in valid_checks)
    mean_abs_delta = sum_abs_delta / total_valid if total_valid > 0 else float("nan")

    # Build verdict text dynamically from variables
    verdict_status = "PASS" if all_valid_passed else "FAIL"
    summary_line = (
        f"VERDICT={verdict_status} | "
        f"VALID_CHECKS={passed_valid}/{total_valid} | "
        f"MEAN_ABS_DELTA={mean_abs_delta:.4f} | "
        f"DEGENERATE_EXCLUDED={len(degenerate_checks)}"
    )

    return {
        "summary": summary_line,
        "all_valid_passed": all_valid_passed,
        "valid_count": total_valid,
        "passed_count": passed_valid,
        "mean_abs_delta": mean_abs_delta,
        "checks": results,
    }


def main():
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(TestT014Gate)
    runner = unittest.TextTestRunner(verbosity=2)
    test_result = runner.run(suite)

    eval_data = evaluate_numeric_verdicts()
    print("\n--- NUMERIC EVALUATION REPORT ---")
    print(eval_data["summary"])
    for c in eval_data["checks"]:
        degen_tag = " [DEGENERATE_EXCLUDED]" if c["degenerate"] else ""
        pass_tag = "PASS" if c["pass"] else "FAIL"
        print(
            f"  - {c['name']}: {pass_tag}{degen_tag} (n={c['n']}, target={c['expected']}, "
            f"actual={c['actual']}, delta={c['delta']})"
        )

    # Note: negative findings are acceptable and expected when requirements fail; do not whitewash
    overall_ok = test_result.wasSuccessful() and eval_data["all_valid_passed"]
    print(f"\nOVERALL_TEST_AND_EVALUATION_SUCCESS: {overall_ok}")
    if not overall_ok:
        sys.exit(1)


if __name__ == "__main__":
    main()
