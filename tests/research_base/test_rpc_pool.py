import json
import tempfile
import unittest
from urllib.error import HTTPError
from pathlib import Path
from datetime import datetime, timezone
from unittest.mock import patch

from research.base.rpc_pool import Endpoint, RpcCallError, RpcPool, read_env_file


class RpcPoolTests(unittest.TestCase):
    def test_env_parser_does_not_expand_shell_and_skips_empty_values(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "rpc.env"
            p.write_text('RPC_BASE_ALCHEMY_HTTP="https://x/key"\nRPC_OP_ALCHEMY_HTTP=\nexport BAD=thing\n')
            parsed = read_env_file(p)
            self.assertEqual(parsed, {"RPC_BASE_ALCHEMY_HTTP": "https://x/key"})

    def test_read_allowlist_and_method_counts_and_ledger(self):
        responses = []
        def fake(url, req, timeout):
            responses.append(req["method"])
            return {"result": "0x123"}
        with tempfile.TemporaryDirectory() as tmp:
            ledger = Path(tmp) / "usage.json"
            pool = RpcPool([Endpoint("mock", "base", "https://redacted", rps=100)],
                           transport=fake, ledger_path=ledger, sleep=lambda _: None)
            self.assertEqual(pool.call("base", "eth_blockNumber"), "0x123")
            self.assertEqual(pool.endpoints[0].calls["eth_blockNumber"], 1)
            data = json.loads(ledger.read_text())
            self.assertEqual(data[0]["provider"], "mock")
            self.assertEqual(data[0]["estimated_cu"], 10)
            with self.assertRaises(ValueError):
                pool.call("base", "eth_sendRawTransaction", ["sensitive"])
            self.assertEqual(len(responses), 1)
            pool.close()

    def test_errors_are_redacted_and_trigger_backoff(self):
        def bad(url, req, timeout):
            raise RuntimeError("https://secret/key leaked")
        ep = Endpoint("mock", "base", "https://secret/key", rps=100)
        pool = RpcPool([ep], transport=bad, sleep=lambda _: None)
        with self.assertRaises(RpcCallError) as ctx:
            pool.call("base", "eth_chainId", retries=0)
        self.assertNotIn("secret", str(ctx.exception))
        self.assertEqual(ep.failures, 1)
        self.assertGreater(ep.cooldown_until, 0)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "usage.json"
            pool = RpcPool([Endpoint("mock", "base", "https://redacted")],
                           transport=lambda *_: (_ for _ in ()).throw(RuntimeError("offline")),
                           ledger_path=path, sleep=lambda _: None)
            with self.assertRaises(RpcCallError):
                pool.call("base", "eth_blockNumber", retries=0)
            self.assertEqual(json.loads(path.read_text())[0]["calls"], 1)
            pool.close()
            restarted = RpcPool([Endpoint("mock", "base", "https://redacted")],
                                transport=lambda *_: {"result": "ok"}, ledger_path=path,
                                sleep=lambda _: None)
            self.assertEqual(restarted._group_usage(restarted.endpoints[0])["day_cu"], 10)
            restarted.call("base", "eth_blockNumber")
            self.assertEqual(json.loads(path.read_text())[0]["calls"], 2)
            self.assertEqual(json.loads(path.read_text())[0]["calls_by_method"]["eth_blockNumber"], 2)
            self.assertEqual(json.loads(path.read_text())[0]["estimated_cu"], 20)
            restarted.close()

    def test_quota_threshold_slows_but_does_not_stop_and_shares_budget_group(self):
        calls = []
        eps = [Endpoint("base", "base", "https://hidden", monthly_cu_limit=20,
                        budget_group="account"),
               Endpoint("op", "optimism", "https://hidden", monthly_cu_limit=20,
                        budget_group="account")]
        pool = RpcPool(eps, transport=lambda _u, req, _t: calls.append(req["method"]) or {"result": "ok"},
                       sleep=lambda _: None)
        pool.call("base", "eth_blockNumber")
        pool.call("base", "eth_blockNumber")
        self.assertEqual(pool._group_usage(eps[1])["month_cu"], 20)
        pool.call("optimism", "eth_blockNumber")
        self.assertEqual(len(calls), 3)
        self.assertLessEqual(eps[1].rps, 0.1)
        pool.close()

    def test_same_ledger_rejects_concurrent_process_use(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "usage.json"
            first = RpcPool([Endpoint("mock", "base", "url")], ledger_path=path)
            with self.assertRaisesRegex(RuntimeError, "already in use"):
                RpcPool([Endpoint("mock", "base", "url")], ledger_path=path)
            first.close()
            second = RpcPool([Endpoint("mock", "base", "url")], ledger_path=path)
            second.close()

    def test_http_status_is_reported_without_url_or_body(self):
        def failed(url, req, timeout):
            raise HTTPError(url, 400, "bad request", {}, None)
        pool = RpcPool([Endpoint("mock", "base", "https://secret/key")],
                       transport=failed, sleep=lambda _: None)
        with self.assertRaises(RpcCallError) as ctx:
            pool.call("base", "eth_getLogs", retries=0)
        self.assertIn("HTTPError_400", str(ctx.exception))
        self.assertNotIn("secret", str(ctx.exception))
        pool.close()

    def test_utc_day_restart_resets_daily_and_retains_monthly_usage(self):
        with tempfile.TemporaryDirectory() as tmp:
            now = [datetime(2026, 10, 8, 23, 59, 0, tzinfo=timezone.utc)]
            path = Path(tmp) / "usage.json"
            endpoint = Endpoint("mock", "base", "url")
            pool = RpcPool([endpoint], ledger_path=path,
                           transport=lambda *_: {"result": "ok"}, sleep=lambda _: None,
                           clock=lambda: now[0])
            pool.call("base", "eth_blockNumber")
            pool.close()

            now[0] = datetime(2026, 10, 9, 0, 1, 0, tzinfo=timezone.utc)
            restarted = RpcPool([Endpoint("mock", "base", "url")], ledger_path=path,
                                transport=lambda *_: {"result": "ok"}, sleep=lambda _: None,
                                clock=lambda: now[0])
            group = restarted._group_usage(restarted.endpoints[0])
            endpoint_usage = restarted._endpoint_usage(restarted.endpoints[0])
            self.assertEqual(group["day_cu"], 0)
            self.assertEqual(group["month_cu"], 10)
            self.assertEqual(endpoint_usage["day_calls"], 0)
            self.assertEqual(endpoint_usage["month_calls"], 1)
            restarted.call("base", "eth_blockNumber")
            group = restarted._group_usage(restarted.endpoints[0])
            self.assertEqual(group["day_cu"], 10)
            self.assertEqual(group["month_cu"], 20)
            restarted.close()

    def test_long_running_pool_resets_day_and_month_at_utc_month_rollover(self):
        now = [datetime(2026, 10, 31, 23, 59, 0, tzinfo=timezone.utc)]
        ep = Endpoint("mock", "base", "url", monthly_cu_limit=10)
        pool = RpcPool([ep], transport=lambda *_: {"result": "ok"},
                       sleep=lambda _: None, clock=lambda: now[0])
        pool.call("base", "eth_blockNumber")
        now[0] = datetime(2026, 11, 1, 0, 1, 0, tzinfo=timezone.utc)
        pool.call("base", "eth_blockNumber")
        group = pool._group_usage(ep)
        endpoint_usage = pool._endpoint_usage(ep)
        self.assertEqual(group["day_cu"], 10)
        self.assertEqual(group["month_cu"], 10)
        self.assertEqual(endpoint_usage["day_calls"], 1)
        self.assertEqual(endpoint_usage["month_calls"], 1)
        self.assertEqual(ep.rps, 0.5)
        pool.close()

    def test_unpriced_allowlisted_method_is_unknown_and_rate_limited(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "usage.json"
            pool = RpcPool([Endpoint("mock", "base", "url", monthly_cu_limit=1000)],
                           ledger_path=path, transport=lambda *_: {"result": "ok"},
                           sleep=lambda _: None)
            with patch("research.base.rpc_pool.READ_METHODS",
                       frozenset({"future_read"})):
                self.assertEqual(pool.call("base", "future_read"), "ok")
            row = json.loads(path.read_text())[0]
            self.assertEqual(row["cu_estimate_state"], "unknown_for_unpriced_methods")
            self.assertEqual(row["unpriced_methods"], ["future_read"])
            self.assertIsNone(row["ledger_monthly_quota_pct_estimate"])
            self.assertTrue(row["warning"])
            self.assertTrue(row["rate_throttled"])
            pool.close()

    def test_unknown_quota_is_marked_unknown(self):
        pool = RpcPool([Endpoint("public", "base", "https://public", monthly_cu_limit=None)],
                       transport=lambda *_: {"result": "ok"}, sleep=lambda _: None)
        self.assertEqual(pool.call("base", "eth_chainId"), "ok")
        self.assertEqual(pool.endpoints[0].quota_state, "unknown")
        pool.close()

    def test_chain_mismatch_fails_closed_and_rotates_to_expected_chain(self):
        seen = []
        def fake(url, req, timeout):
            seen.append((url, req["method"]))
            if req["method"] == "eth_chainId":
                return {"result": "0x2105" if url == "wrong" else "0xa"}
            return {"result": "0xabc"}
        wrong = Endpoint("misconfigured", "optimism", "wrong", expected_chain_id=10)
        correct = Endpoint("public", "optimism", "right", monthly_cu_limit=None,
                           expected_chain_id=10)
        pool = RpcPool([wrong, correct], transport=fake, sleep=lambda _: None)
        self.assertEqual(pool.call("optimism", "eth_blockNumber", retries=1), "0xabc")
        self.assertEqual(wrong.disabled_reason, "chain_id_mismatch")
        self.assertEqual([m for u, m in seen if u == "wrong"], ["eth_chainId"])
        self.assertEqual(correct.verified_chain_id, 10)
        pool.close()


if __name__ == "__main__":
    unittest.main()
