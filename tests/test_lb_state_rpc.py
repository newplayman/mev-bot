import json, os, pathlib, sys, tempfile, threading, unittest, urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import tools.lb_state_rpc as state_rpc

SECRET_SENTINEL = "alch_secret_key_99999_xyz"

class FakeRpcServer(BaseHTTPRequestHandler):
    mode = "ok"
    head = 100
    syncing = False
    chain_id = "0x1237"
    received_requests = []

    def log_message(self, *a): pass

    def reply(self, status, data, headers=None):
        b = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        if headers:
            for k, v in headers.items():
                self.send_header(k, v)
        self.end_headers()
        self.wfile.write(b)

    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0))
        body = json.loads(self.rfile.read(n)) if n else {}
        FakeRpcServer.received_requests.append((self.path, body))
        m = body.get("method")

        if FakeRpcServer.mode == "redirect":
            return self.reply(302, {"redirect": True}, headers={"Location": "https://evil.example.com/steal"})

        if FakeRpcServer.mode == "429":
            return self.reply(429, {"detail": f"rate limit exceeded with secret echo {SECRET_SENTINEL}"})
        if FakeRpcServer.mode == "401":
            return self.reply(401, {"error": {"code": 401, "message": f"unauthorized secret {SECRET_SENTINEL}"}})
        if FakeRpcServer.mode == "403":
            return self.reply(403, {"error": {"code": 403, "message": f"forbidden key {SECRET_SENTINEL}"}})
        if FakeRpcServer.mode == "503":
            return self.reply(503, {"error": f"service unavailable: {SECRET_SENTINEL}"})
        if FakeRpcServer.mode == "result_and_error":
            return self.reply(200, {"jsonrpc": "2.0", "id": body.get("id"), "result": "0x1237", "error": {"code": -32000, "message": "error with result"}})

        if m == "eth_chainId":
            cid = "0x1" if FakeRpcServer.mode == "wrongchain" else FakeRpcServer.chain_id
            return self.reply(200, {"jsonrpc": "2.0", "id": body.get("id"), "result": cid})
        if m == "eth_syncing":
            sync_res = True if FakeRpcServer.mode == "syncing_true" else FakeRpcServer.syncing
            return self.reply(200, {"jsonrpc": "2.0", "id": body.get("id"), "result": sync_res})
        if m == "eth_blockNumber":
            h = FakeRpcServer.head
            return self.reply(200, {"jsonrpc": "2.0", "id": body.get("id"), "result": hex(h)})
        if m == "eth_call":
            # return standard 7-word slot0
            result = "0x" + "".join(x.to_bytes(32, "big").hex() for x in ((1 << 96), 0, 1, 1, 1, 0, 1))
            return self.reply(200, {"jsonrpc": "2.0", "id": body.get("id"), "result": result})

        return self.reply(400, {"error": "unsupported method"})


class StateRpcUnitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), FakeRpcServer)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.port = cls.server.server_port
        cls.base_url = f"http://127.0.0.1:{cls.port}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.thread.join()
        cls.server.server_close()

    def setUp(self):
        FakeRpcServer.mode = "ok"
        FakeRpcServer.head = 100
        FakeRpcServer.syncing = False
        FakeRpcServer.chain_id = "0x1237"
        FakeRpcServer.received_requests = []

    def test_alchemy_official_cu_table_values(self):
        self.assertEqual(state_rpc.ALCHEM_CU_TABLE["eth_call"], 26)
        self.assertEqual(state_rpc.ALCHEM_CU_TABLE["eth_blockNumber"], 10)
        self.assertEqual(state_rpc.ALCHEM_CU_TABLE["eth_chainId"], 0)
        self.assertEqual(state_rpc.ALCHEM_CU_TABLE["eth_syncing"], 0)
        with tempfile.TemporaryDirectory() as td:
            mgr = state_rpc.SharedBudgetManager(pathlib.Path(td, "b.jsonl"), max_shared_cu=150000, max_run_http=500)
            with self.assertRaises(ValueError):
                mgr.pre_deduct("key2_rh", "unknown_method_xyz")

    def test_key2_url_strict_validation(self):
        valid = f"https://robinhood-mainnet.g.alchemy.com/v2/{SECRET_SENTINEL}"
        self.assertEqual(state_rpc.validate_key2_url(valid), SECRET_SENTINEL)

        invalids = [
            "http://robinhood-mainnet.g.alchemy.com/v2/key",
            f"https://user:pass@robinhood-mainnet.g.alchemy.com/v2/{SECRET_SENTINEL}",
            f"https://robinhood-mainnet.g.alchemy.com/v2/{SECRET_SENTINEL}?foo=bar",
            f"https://robinhood-mainnet.g.alchemy.com/v2/{SECRET_SENTINEL}#frag",
            f"https://evil.alchemy.com/v2/{SECRET_SENTINEL}",
            "https://robinhood-mainnet.g.alchemy.com/v1/key",
            "https://robinhood-mainnet.g.alchemy.com/v2/",
            f"https://robinhood-mainnet.g.alchemy.com:8545/v2/{SECRET_SENTINEL}",
            f"https://robinhood-mainnet.g.alchemy.com/v2/{SECRET_SENTINEL}/extra",
            f"https://robinhood-mainnet.g.alchemy.com/v2/{SECRET_SENTINEL}%2fbad",
        ]
        for inv in invalids:
            with self.subTest(url=inv):
                with self.assertRaises(ValueError):
                    state_rpc.validate_key2_url(inv)

    def test_home_url_strict_validation(self):
        valid = "http://192.168.3.111:8547"
        state_rpc.validate_home_url(valid)

        invalids = [
            "https://192.168.3.111:8547",
            "http://192.168.3.111:8548",
            "http://192.168.3.112:8547",
            "http://192.168.3.111:8547/admin",
            "http://user:pass@192.168.3.111:8547",
            "http://192.168.3.111:8547?action=reboot",
        ]
        for inv in invalids:
            with self.subTest(url=inv):
                with self.assertRaises(ValueError):
                    state_rpc.validate_home_url(inv)

    def test_secret_sanitization_and_hex_integrity(self):
        hex_data = "0x" + "".join(x.to_bytes(32, "big").hex() for x in ((1 << 96), 0, 1, 1, 1, 0, 1))
        dirty = {
            "error": f"Failed with {SECRET_SENTINEL}",
            "raw": [f"echo https://robinhood-mainnet.g.alchemy.com/v2/{SECRET_SENTINEL}"],
            "nested": {"key": SECRET_SENTINEL},
            "valid_hex": hex_data,
        }
        clean = state_rpc.sanitize_obj(dirty, SECRET_SENTINEL)
        dumped = json.dumps(clean)
        self.assertNotIn(SECRET_SENTINEL, dumped)
        self.assertNotIn("robinhood-mainnet.g.alchemy.com", dumped)
        self.assertEqual(clean["valid_hex"], hex_data)

    def test_no_redirect_enforcement(self):
        with tempfile.TemporaryDirectory() as td:
            mgr = state_rpc.SharedBudgetManager(pathlib.Path(td, "b.jsonl"))
            client = state_rpc.StateRpcClient(
                mode="key2",
                budget_manager=mgr,
                key2_url=f"https://robinhood-mainnet.g.alchemy.com/v2/{SECRET_SENTINEL}",
                pacing_interval_sec=0.0
            )
            client.key2_url = self.base_url
            FakeRpcServer.mode = "redirect"
            resp = client.dispatch_raw("key2_rh", "eth_chainId", [])
            self.assertIn("transport_error", resp["raw"])
            self.assertIn("redirect", resp["raw"]["transport_error"].lower())

    def test_shared_budget_atomic_flock_concurrency_and_exhaustion(self):
        with tempfile.TemporaryDirectory() as td:
            budget_file = pathlib.Path(td, "shared_budget.jsonl")
            mgr = state_rpc.SharedBudgetManager(budget_file, max_shared_cu=100, max_run_http=5, run_id="run_test_1")

            # Pre-deduct eth_call (26 CU) x 3 = 78 CU
            res1 = mgr.pre_deduct("key2_rh", "eth_call")
            self.assertEqual(res1["cu_cost"], 26)
            self.assertEqual(res1["cumulative_cu"], 26)

            res2 = mgr.pre_deduct("key2_rh", "eth_call")
            self.assertEqual(res2["cumulative_cu"], 52)

            res3 = mgr.pre_deduct("key2_rh", "eth_call")
            self.assertEqual(res3["cumulative_cu"], 78)

            # 4th eth_call would be 78 + 26 = 104 > 100 CU -> BudgetExhaustedError
            with self.assertRaises(state_rpc.BudgetExhaustedError):
                mgr.pre_deduct("key2_rh", "eth_call")

            # Check that home_rh (0 CU) still respects run HTTP limit (currently 3 calls used)
            mgr.pre_deduct("home_rh", "eth_syncing") # 4th HTTP call
            mgr.pre_deduct("home_rh", "eth_syncing") # 5th HTTP call
            with self.assertRaises(state_rpc.BudgetExhaustedError):
                mgr.pre_deduct("home_rh", "eth_syncing") # 6th HTTP call -> exceeds max_run_http=5

            # Restart/re-open shared budget across runs -> total CU is preserved (not reset)
            mgr_run2 = state_rpc.SharedBudgetManager(budget_file, max_shared_cu=100, max_run_http=10, run_id="run_test_2")
            self.assertEqual(mgr_run2.get_total_cu(), 78)
            with self.assertRaises(state_rpc.BudgetExhaustedError):
                mgr_run2.pre_deduct("key2_rh", "eth_call")

            # Same run_id across restarts preserves run_http_count
            mgr_run1_restart = state_rpc.SharedBudgetManager(budget_file, max_shared_cu=100, max_run_http=5, run_id="run_test_1")
            with self.assertRaises(state_rpc.BudgetExhaustedError):
                mgr_run1_restart.pre_deduct("home_rh", "eth_syncing")

            # Same run_id attempting to relax cap to 1000 still fails closed
            mgr_run1_relax_attempt = state_rpc.SharedBudgetManager(budget_file, max_shared_cu=100, max_run_http=1000, run_id="run_test_1")
            with self.assertRaises(state_rpc.BudgetExhaustedError):
                mgr_run1_relax_attempt.pre_deduct("home_rh", "eth_syncing")

    def test_shared_budget_thread_concurrency(self):
        with tempfile.TemporaryDirectory() as td:
            budget_file = pathlib.Path(td, "concurrency_budget.jsonl")
            mgr = state_rpc.SharedBudgetManager(budget_file, max_shared_cu=150000, max_run_http=20, run_id="thread_run")
            errors = []

            def worker():
                for _ in range(10):
                    try:
                        mgr.pre_deduct("home_rh", "eth_syncing")
                    except state_rpc.BudgetExhaustedError as e:
                        errors.append(e)

            threads = [threading.Thread(target=worker) for _ in range(5)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()

            # HTTP count must not exceed 20
            self.assertEqual(mgr.get_run_http_count("thread_run"), 20)
            self.assertGreater(len(errors), 0)

    def test_429_persistent_halt_across_instances(self):
        with tempfile.TemporaryDirectory() as td:
            budget_file = pathlib.Path(td, "shared_budget.jsonl")
            mgr1 = state_rpc.SharedBudgetManager(budget_file, max_shared_cu=150000, max_run_http=500)
            mgr1.record_429_halt("key2_rh")

            with self.assertRaises(state_rpc.RateLimit429Stop):
                mgr1.pre_deduct("key2_rh", "eth_blockNumber")

            mgr2 = state_rpc.SharedBudgetManager(budget_file, max_shared_cu=150000, max_run_http=500)
            with self.assertRaises(state_rpc.RateLimit429Stop):
                mgr2.pre_deduct("home_rh", "eth_syncing")

    def test_json_rpc_envelope_with_error_is_rejected(self):
        raw_bad = {"jsonrpc": "2.0", "id": 1, "result": "0x1237", "error": {"code": -32000, "message": "revert"}}
        self.assertFalse(state_rpc.is_rpc_response_ok(raw_bad))

    def test_source_selection_matrix(self):
        with tempfile.TemporaryDirectory() as td:
            budget_file = pathlib.Path(td, "budget.jsonl")
            mgr = state_rpc.SharedBudgetManager(budget_file)
            client = state_rpc.StateRpcClient(
                mode="key2",
                budget_manager=mgr,
                key2_url=f"https://robinhood-mainnet.g.alchemy.com/v2/{SECRET_SENTINEL}",
                home_url="http://192.168.3.111:8547",
                pacing_interval_sec=0.0
            )
            client.key2_url = self.base_url
            FakeRpcServer.chain_id = "0x1237"
            sel = client.select_source()
            self.assertEqual(sel["selected_source"], "key2_rh")
            self.assertTrue(sel["key2_chain_ok"])
            self.assertFalse(sel["home_checked"])
            self.assertGreaterEqual(len(sel["probes"]), 1)

            # 2. forced key2 with wrong chain_id fails closed
            FakeRpcServer.chain_id = "0x1"
            sel_bad = client.select_source()
            self.assertFalse(sel_bad["key2_chain_ok"])

            # 3. auto mode: home lag <= 20, syncing=false, chain=4663 -> selects home_rh
            client_auto = state_rpc.StateRpcClient(
                mode="auto",
                budget_manager=mgr,
                key2_url=f"https://robinhood-mainnet.g.alchemy.com/v2/{SECRET_SENTINEL}",
                home_url="http://192.168.3.111:8547",
                pacing_interval_sec=0.0
            )
            client_auto.key2_url = self.base_url
            client_auto.home_url = self.base_url
            FakeRpcServer.chain_id = "0x1237"
            FakeRpcServer.head = 100
            FakeRpcServer.syncing = False
            sel_auto = client_auto.select_source()
            self.assertEqual(sel_auto["selected_source"], "home_rh")
            self.assertEqual(sel_auto["head_diff"], 0)

            # 4. auto mode: lag = 6 -> selects home_rh under the 20-block limit
            orig_dispatch = client_auto.dispatch_raw
            def mock_dispatch(source_label, method, params, *args, **kwargs):
                if source_label == "home_rh" and method == "eth_blockNumber":
                    res = orig_dispatch(source_label, method, params, *args, **kwargs)
                    res["raw"]["result"] = hex(94)
                    return res
                return orig_dispatch(source_label, method, params, *args, **kwargs)

            client_auto.dispatch_raw = mock_dispatch
            sel_lag6 = client_auto.select_source()
            self.assertEqual(sel_lag6["selected_source"], "home_rh")
            self.assertEqual(sel_lag6["head_diff"], 6)

            # Boundary: a 20-block gap qualifies; a 21-block gap falls back.
            for gap, expected in ((20, "home_rh"), (21, "key2_rh")):
                def mock_dispatch_gap(source_label, method, params, *args, **kwargs):
                    if source_label == "home_rh" and method == "eth_blockNumber":
                        res = orig_dispatch(source_label, method, params, *args, **kwargs)
                        res["raw"]["result"] = hex(100 - gap)
                        return res
                    return orig_dispatch(source_label, method, params, *args, **kwargs)

                client_auto.dispatch_raw = mock_dispatch_gap
                sel_gap = client_auto.select_source()
                self.assertEqual(sel_gap["selected_source"], expected)
                self.assertEqual(sel_gap["head_diff"], gap)

            # 5. auto mode: syncing is true -> fall back to key2_rh
            client_auto.dispatch_raw = orig_dispatch
            FakeRpcServer.mode = "syncing_true"
            sel_sync = client_auto.select_source()
            self.assertEqual(sel_sync["selected_source"], "key2_rh")
            self.assertFalse(sel_sync["home_syncing_false"])

            # Wrong home chain also falls back to key2_rh.
            FakeRpcServer.mode = "ok"
            def mock_dispatch_wrong_home_chain(source_label, method, params, *args, **kwargs):
                res = orig_dispatch(source_label, method, params, *args, **kwargs)
                if source_label == "home_rh" and method == "eth_chainId":
                    res["raw"]["result"] = "0x1"
                return res

            client_auto.dispatch_raw = mock_dispatch_wrong_home_chain
            sel_wrong_home_chain = client_auto.select_source()
            self.assertEqual(sel_wrong_home_chain["selected_source"], "key2_rh")
            self.assertFalse(sel_wrong_home_chain["home_chain_ok"])

            # 6. auto mode: home HTTP 503 -> fall back to key2_rh
            def mock_dispatch_503(source_label, method, params, *args, **kwargs):
                if source_label == "home_rh":
                    return {"source": "home_rh", "http_status": 503, "raw": {"error": "service unavailable"}, "cu_cost": 0, "cumulative_cu": 0, "run_http_count": 1}
                return orig_dispatch(source_label, method, params, *args, **kwargs)

            client_auto.dispatch_raw = mock_dispatch_503
            sel_503 = client_auto.select_source()
            self.assertEqual(sel_503["selected_source"], "key2_rh")

            # 7. auto mode: home HTTP 401/403 -> AUTH_ERROR STOP, NEVER FALLBACK!
            FakeRpcServer.mode = "ok"
            def mock_dispatch_auth(source_label, method, params, *args, **kwargs):
                if source_label == "home_rh":
                    return {"source": "home_rh", "http_status": 401, "raw": {"error": "unauthorized"}, "cu_cost": 0, "cumulative_cu": 0, "run_http_count": 1}
                return orig_dispatch(source_label, method, params, *args, **kwargs)

            client_auto.dispatch_raw = mock_dispatch_auth
            sel_401 = client_auto.select_source()
            self.assertTrue(sel_401["auth_error"])
            self.assertIsNone(sel_401["selected_source"])
            self.assertIn("HOME_AUTH_ERROR_FAIL_STOP", sel_401["decision_reason"])

            def mock_dispatch_403(source_label, method, params, *args, **kwargs):
                if source_label == "home_rh":
                    return {"source": "home_rh", "http_status": 403, "raw": {"error": "forbidden"}, "cu_cost": 0, "cumulative_cu": 0, "run_http_count": 1}
                return orig_dispatch(source_label, method, params, *args, **kwargs)

            client_auto.dispatch_raw = mock_dispatch_403
            sel_403 = client_auto.select_source()
            self.assertTrue(sel_403["auth_error"])
            self.assertIsNone(sel_403["selected_source"])
            self.assertIn("HOME_AUTH_ERROR_FAIL_STOP", sel_403["decision_reason"])


if __name__ == "__main__":
    unittest.main()
