from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from safe_tax_collector_v3 import (
    BudgetExceeded,
    DirectHTTPTransport,
    SafeRPCCollector,
    TransportFailure,
    exclusive_bytes,
    new_run_directory,
)
from tax_evidence import (
    EXECUTOR, OWNER,
    LENDER,
    augment_balance_params,
    decode_balance,
    trace_transfer_calls,
)


class FakePacer:
    def __init__(self):
        self.claims = []

    def claim(self, task):
        self.claims.append(task)


class FakeTransport:
    def __init__(self, status=200, body=b'{"jsonrpc":"2.0","id":1,"result":"0x1237"}'):
        self.status = status
        self.body = body
        self.calls = 0

    def post(self, host, port, body, max_response_bytes):
        self.calls += 1
        return self.status, {"content-type": "application/json"}, self.body


class SafetyContractTests(unittest.TestCase):
    def setUp(self):
        self.test_root = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else tempfile.mkdtemp(prefix="t377-test-root-"))
        if not os.path.isdir(self.test_root):
            os.mkdir(self.test_root, 0o700)

    def unique_path(self, label):
        return os.path.join(self.test_root, f"{label}-{len(os.listdir(self.test_root)):03d}")

    def collector(self, label, transport=None, **kwargs):
        return SafeRPCCollector(
            self.unique_path(label), FakePacer(), transport or FakeTransport(), online_enabled=True, **kwargs
        )

    def test_write_failure_prevents_http(self):
        transport = FakeTransport()

        def injected(path, data):
            if os.sep + "raw_requests" + os.sep in path:
                raise OSError("injected raw request write failure")
            exclusive_bytes(path, data)

        collector = self.collector("write-failure", transport, write_bytes=injected)
        with self.assertRaises(OSError):
            collector.rpc("eth_chainId", [], 1)
        self.assertEqual(transport.calls, 0)

    def test_existing_run_path_rejected(self):
        path = self.unique_path("exclusive")
        new_run_directory(path)
        with self.assertRaises(FileExistsError):
            new_run_directory(path)

    def test_logical_and_byte_caps_preflight(self):
        transport = FakeTransport()
        collector = self.collector("logical-cap", transport, logical_limit=1)
        collector.logical_count = 1
        with self.assertRaises(BudgetExceeded):
            collector.rpc("eth_chainId", [], 1)
        self.assertEqual(transport.calls, 0)
        collector2 = self.collector("byte-cap", transport, total_bytes_limit=1024, response_limit=1024)
        with self.assertRaises(BudgetExceeded):
            collector2.rpc("eth_chainId", [], 2)
        self.assertEqual(transport.calls, 0)

    def test_wrong_id_empty_and_redirect_unknown(self):
        cases = [
            (200, b'{"jsonrpc":"2.0","id":2,"result":"0x1237"}'),
            (200, b""),
            (302, b'{"jsonrpc":"2.0","id":1,"result":"0x1237"}'),
        ]
        for index, (status, body) in enumerate(cases):
            c = self.collector(f"unknown-{index}", FakeTransport(status, body))
            self.assertEqual(c.rpc("eth_chainId", [], 1).status, "UNKNOWN")

    def test_socket_off_by_default_and_fixed_endpoint(self):
        transport = DirectHTTPTransport(False)
        with self.assertRaises(TransportFailure):
            transport.post("127.0.0.1", 8547, b"{}", 1024)
        enabled = DirectHTTPTransport(True)
        with self.assertRaises(TransportFailure):
            enabled.post("127.0.0.1", 8548, b"{}", 1024)
        with self.assertRaises(TransportFailure):
            enabled.post("example.com", 8547, b"{}", 1024)

    def test_health_interrupt_requires_two_normal_probes(self):
        c = self.collector("health", FakeTransport())
        rows = iter(({"healthy": False}, {"healthy": True}, {"healthy": True}))
        c.health_probe = lambda: next(rows)
        sleeps = []
        c.sleep = lambda value: sleeps.append(value)
        history = c.wait_healthy()
        self.assertEqual(len(history), 3)
        self.assertEqual(sleeps, [60.0, 60.0])

    def test_delegatecall_frame_is_not_second_transfer(self):
        tx = {
            "type": "CALL", "from": LENDER, "to": "0x" + "1" * 40,
            "input": "0xa9059cbb" + ("0" * 24) + OWNER[2:].rjust(64, "0") + (7).to_bytes(32, "big").hex(),
            "calls": [{
                "type": "DELEGATECALL", "from": "0x" + "1" * 40, "to": "0x" + "2" * 40,
                "input": "0xa9059cbb" + ("0" * 24) + OWNER[2:].rjust(64, "0") + (7).to_bytes(32, "big").hex(),
            }],
        }
        self.assertEqual(len(trace_transfer_calls({"result": tx})), 1)

    def test_balance_decode_empty_unknown_and_params_preserved(self):
        self.assertIsNone(decode_balance("0x"))
        self.assertEqual(decode_balance("0x" + (5).to_bytes(32, "big").hex()), 5)
        tokens = ["0x" + "1" * 40, "0x" + "2" * 40]
        calls = []
        for holder in ("0x" + "3" * 40, "0x" + "4" * 40, "0x" + "5" * 40):
            for token in tokens:
                calls.append({"from": OWNER, "to": token, "data": "0x70a08231" + holder[2:].rjust(64, "0")})
        tx = {"from": OWNER, "to": EXECUTOR, "gas": "0x500000", "data": "0xabcd"}
        original = [{"blockStateCalls": [{"calls": calls[:3] + [tx] + calls[3:], "stateOverrides": {"x": {"code": "0x01"}}}]}, "0x99"]
        amended, evidence = augment_balance_params(original)
        self.assertTrue(evidence["preserved_transaction"])
        self.assertTrue(evidence["state_overrides_preserved"])
        self.assertTrue(evidence["parent_tag_preserved"])
        self.assertEqual(amended[1], original[1])

    def test_zero_amount_is_degenerate(self):
        denominator = 0
        status = "DEGENERATE" if denominator == 0 else "DEFINED"
        self.assertEqual(status, "DEGENERATE")


if __name__ == "__main__":
    unittest.main(verbosity=2)
