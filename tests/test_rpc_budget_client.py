#!/usr/bin/env python3
"""
tests/test_rpc_budget_client.py

Offline regression tests for RPCBudgetClient gating:
- Inter-process atomic pre-deduction preventing cap breach (resolves cap26 vs actual52 counterexample)
- Fail-closed behavior on corrupted journal entries (CorruptedJournalError)
- Persistent 429 halting across restarts and instances
- Preserved pre-deduction on request failure (never roll back)
- Shared inter-process rate limiting (<= 8 rps)
- Sensitive endpoint URL masking in exceptions
- Test fixtures persisted permanently on external drive (NEVER deleted).
"""
import multiprocessing
import os
import time
import uuid
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch
import urllib.error

from tools.rpc_budget_client import (
    RPCBudgetClient,
    BudgetExceededError,
    RateLimit429Error,
    CorruptedJournalError,
    SanitizedRPCError,
    CU_TABLE,
)

FIXTURES_BASE_DIR = Path("/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g022/test_fixtures")


def _worker_pre_deduct(journal_path, raw_dir, cap, result_queue):
    try:
        client = RPCBudgetClient(journal_path, raw_dir, max_budget_cu=cap)
        client._pre_deduct_and_pace_cu("eth_call", 26, "concurrent_req")
        result_queue.put(("SUCCESS", 26))
    except BudgetExceededError:
        result_queue.put(("BUDGET_EXCEEDED", 0))
    except Exception as e:
        result_queue.put((f"ERROR:{type(e).__name__}", 0))


class TestRPCBudgetClient(unittest.TestCase):
    def setUp(self):
        FIXTURES_BASE_DIR.mkdir(parents=True, exist_ok=True)
        # Unique timestamped fixture dir per test to guarantee retention without deletion
        self.fixture_dir = FIXTURES_BASE_DIR / f"run_{time.strftime('%Y%m%d_%H%M%S')}_{os.getpid()}_{uuid.uuid4().hex}"
        self.fixture_dir.mkdir(parents=True, exist_ok=True)
        self.journal = self.fixture_dir / "cu_journal.jsonl"
        self.raw_dir = self.fixture_dir / "raw_rpc"
        self.raw_dir.mkdir(parents=True, exist_ok=True)

    def test_journal_persistence_and_restart(self):
        """Verify journal persists across restarts and accumulates."""
        with patch.dict(os.environ, {"STATE_RPC_URL": "http://127.0.0.1:8545"}):
            client = RPCBudgetClient(self.journal, self.raw_dir, max_budget_cu=1000)
            self.assertEqual(client.total_cu_consumed, 0)
            client._pre_deduct_and_pace_cu("eth_call", 26, "sha_test_1")
            client._pre_deduct_and_pace_cu("eth_getStorageAt", 20, "sha_test_2")
            self.assertEqual(client.total_cu_consumed, 46)

            # Restart client with same journal
            client2 = RPCBudgetClient(self.journal, self.raw_dir, max_budget_cu=1000)
            self.assertEqual(client2.total_cu_consumed, 46)
            self.assertEqual(client2.method_counts["eth_call"], 1)
            self.assertEqual(client2.method_counts["eth_getStorageAt"], 1)

    def test_concurrent_atomic_budget_limit_prevents_cap_breach(self):
        """
        Regression test for parent offline counterexample:
        When cap=26, two simultaneous instances attempting 26 CU deduction must
        result in strictly 1 success, 1 BudgetExceededError, and total CU == 26 (never 52).
        """
        q = multiprocessing.Queue()
        p1 = multiprocessing.Process(target=_worker_pre_deduct, args=(self.journal, self.raw_dir, 26, q))
        p2 = multiprocessing.Process(target=_worker_pre_deduct, args=(self.journal, self.raw_dir, 26, q))

        p1.start()
        p2.start()
        p1.join(timeout=5)
        p2.join(timeout=5)

        res1 = q.get(timeout=2)
        res2 = q.get(timeout=2)

        statuses = [res1[0], res2[0]]
        self.assertIn("SUCCESS", statuses)
        self.assertIn("BUDGET_EXCEEDED", statuses)

        # Verify journal total CU is strictly 26, never 52
        client = RPCBudgetClient(self.journal, self.raw_dir, max_budget_cu=100)
        self.assertEqual(client.total_cu_consumed, 26)

    def test_cross_process_pacing_is_shared(self):
        """Two independent clients share one 8 rps pacing clock under flock."""
        q = multiprocessing.Queue()
        p1 = multiprocessing.Process(target=_worker_pre_deduct, args=(self.journal, self.raw_dir, 52, q))
        p2 = multiprocessing.Process(target=_worker_pre_deduct, args=(self.journal, self.raw_dir, 52, q))
        start = time.monotonic()
        p1.start()
        p2.start()
        p1.join(timeout=5)
        p2.join(timeout=5)
        elapsed = time.monotonic() - start
        statuses = [q.get(timeout=2)[0], q.get(timeout=2)[0]]
        self.assertEqual(statuses.count("SUCCESS"), 2)
        self.assertGreaterEqual(elapsed, 0.12)

    def test_nonpositive_rps_cannot_disable_pacing(self):
        with self.assertRaises(ValueError):
            RPCBudgetClient(self.journal, self.raw_dir, max_budget_cu=1000, max_rps=0)

    @patch("urllib.request.urlopen")
    def test_response_body_and_request_mapping_are_persisted(self, mock_urlopen):
        body = b'{"jsonrpc":"2.0","id":1,"result":"0x1234"}'
        response = MagicMock()
        response.__enter__.return_value = response
        response.read.return_value = body
        mock_urlopen.return_value = response
        params = [{"to": "0x0000000000000000000000000000000000000001", "data": "0x12345678"}, "0x10"]
        with patch.dict(os.environ, {"STATE_RPC_URL": "http://127.0.0.1:8545"}):
            client = RPCBudgetClient(self.journal, self.raw_dir, max_budget_cu=1000)
            result, response_sha = client.execute_rpc("eth_call", params)
        self.assertEqual(result["result"], "0x1234")
        self.assertEqual((self.raw_dir / f"{response_sha}.json").read_bytes(), body)
        mapping = self.mapping_rows()[-1]
        self.assertEqual(mapping["params"], params)
        self.assertEqual(mapping["response_sha256"], response_sha)
        self.assertEqual(mapping["outcome"], "RESPONSE")

    def test_fail_closed_on_corrupted_journal(self):
        """Verify that any corrupted unparseable non-empty line causes fail-closed CorruptedJournalError."""
        with open(self.journal, "w", encoding="utf-8") as f:
            f.write('{"ts": "2026-10-10T00:00:00Z", "method": "eth_call", "cu_cost": 26, "pre_deducted": true}\n')
            f.write('THIS_IS_CORRUPTED_NON_JSON_DATA\n')

        with self.assertRaises(CorruptedJournalError):
            RPCBudgetClient(self.journal, self.raw_dir, max_budget_cu=1000)

    def test_persistent_429_halt_blocks_restarts_and_instances(self):
        """Verify 429 creates persistent marker that halts all subsequent calls and instances."""
        mock_resp = MagicMock()
        err = urllib.error.HTTPError(
            url="http://dummy/secret_key", code=429, msg="Too Many Requests", hdrs={}, fp=None
        )

        with patch("urllib.request.urlopen", side_effect=err):
            with patch.dict(os.environ, {"STATE_RPC_URL": "http://dummy/secret_key"}):
                client = RPCBudgetClient(self.journal, self.raw_dir, max_budget_cu=1000)
                with self.assertRaises(RateLimit429Error):
                    client.execute_rpc("eth_call", [{}, "latest"])

                # Check marker files exist
                self.assertTrue(client.halt_file_path.exists())
                mapping = self.mapping_rows()
                self.assertEqual(mapping[-1]["outcome"], "HALT_429")
                self.assertIsNone(mapping[-1]["response_sha256"])

                # Restart client in new instance: must fail closed immediately on initialization
                with self.assertRaises(RateLimit429Error):
                    RPCBudgetClient(self.journal, self.raw_dir, max_budget_cu=1000)

    def test_preserved_deduction_on_network_failure(self):
        """Verify pre-deducted CU is strictly preserved even when the network call fails."""
        mock_resp = MagicMock()
        err = urllib.error.HTTPError(
            url="http://dummy/endpoint", code=500, msg="Server Error", hdrs={}, fp=None
        )

        with patch("urllib.request.urlopen", side_effect=err):
            with patch.dict(os.environ, {"STATE_RPC_URL": "http://dummy/endpoint"}):
                client = RPCBudgetClient(self.journal, self.raw_dir, max_budget_cu=1000)
                with self.assertRaises(SanitizedRPCError):
                    client.execute_rpc("eth_call", [{}, "latest"])

                self.assertEqual(client.total_cu_consumed, 26)

                # Re-opening client verifies journal still retains the 26 CU deduction
                client2 = RPCBudgetClient(self.journal, self.raw_dir, max_budget_cu=1000)
                self.assertEqual(client2.total_cu_consumed, 26)

    def test_rate_limiter_pacing(self):
        """Verify client respects <= max_rps (0.1s minimum for 10 rps)."""
        with patch.dict(os.environ, {"STATE_RPC_URL": "http://127.0.0.1:8545"}):
            client = RPCBudgetClient(self.journal, self.raw_dir, max_budget_cu=1000, max_rps=8.0)
            self.assertLessEqual(client.max_rps, 8.0)
            start = time.monotonic()
            client._pre_deduct_and_pace_cu("eth_getStorageAt", 20, "req1")
            client._pre_deduct_and_pace_cu("eth_getStorageAt", 20, "req2")
            client._pre_deduct_and_pace_cu("eth_getStorageAt", 20, "req3")
            elapsed = time.monotonic() - start
            # 3 calls at 8 rps should take >= 0.25s
            self.assertGreaterEqual(elapsed, 0.25)

    def mapping_rows(self):
        path = self.journal.parent / "rpc_request_response_map.jsonl"
        return [__import__("json").loads(line) for line in path.read_text().splitlines()]

    @patch("urllib.request.urlopen")
    def test_sensitive_url_sanitization(self, mock_urlopen):
        """Verify exception strings never leak the secret RPC URL."""
        secret_url = "https://robinhood-rpc.secret.alchemy.com/v2/SUPER_SECRET_KEY_12345"
        err = urllib.error.HTTPError(
            url=secret_url, code=500, msg="Internal Server Error", hdrs={}, fp=None
        )
        mock_urlopen.side_effect = err

        with patch.dict(os.environ, {"STATE_RPC_URL": secret_url}):
            client = RPCBudgetClient(self.journal, self.raw_dir, max_budget_cu=1000)
            try:
                client.execute_rpc("eth_call", [{}, "latest"])
            except SanitizedRPCError as e:
                err_msg = str(e)
                self.assertNotIn("SUPER_SECRET_KEY", err_msg)
                self.assertNotIn("alchemy.com", err_msg)
                self.assertIn("HTTP 500", err_msg)
                self.assertIn("HTTPError", err_msg)


if __name__ == "__main__":
    unittest.main()
