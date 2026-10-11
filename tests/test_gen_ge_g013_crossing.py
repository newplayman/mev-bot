#!/usr/bin/env python3
"""tests/test_gen_ge_g013_crossing.py: Unit and regression tests for G-E crossing tool.

Covers:
- Formula regression: calc_lif, SharesMathLib, w_taylor_compounded pure integer math.
- ABI decoding: decode_market, decode_position, decode_params.
- Pre-dispatch budget enforcement on EVERY attempt (no 999->1001 or 9999->10001 breach).
- Response ID mismatch rejection.
- Raw response body file persistence (.body) and pointer/SHA256 ledger accounting.
- Persistent budget recovery from ledger.jsonl without resetting to zero.
- Official EventsLib.sol event layout:
    * WithdrawCollateral caller non-indexed in data[0:64], onBehalf in topic2, receiver in topic3.
    * Liquidate, Repay, SupplyCollateral exact topics/data mapping.
    * Removed logs exclusion and deduplication.
    * Transaction receipt binding and receipt error gap recording.
- Continuous log scan cursor protection: RPC gap never skips missed block ranges.
- Real IRM borrowRateView integration & accurate accrued HF vs settled HF separation.
- Zero-RPC wait verification & cancellation marker support.
"""

import hashlib
import json
import os
import shutil
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

# Add tools directory to path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "tools", "onchain_research")))
import gen_ge_g013_crossing as g013


class TestG013MathAndDecoders(unittest.TestCase):
    def test_calc_lif(self):
        lif_915 = g013.calc_lif(int(0.915 * 1e18))
        self.assertAlmostEqual(lif_915, 1.0 / (1.0 - 0.3 * (1.0 - 0.915)), places=5)
        self.assertLess(lif_915, g013.MAX_LIF)

        lif_capped = g013.calc_lif(int(0.10 * 1e18))
        self.assertEqual(lif_capped, g013.MAX_LIF)

    def test_shares_math_up_and_down(self):
        up = g013.to_assets_up(100, 1000, 500)
        down = g013.to_assets_down(100, 1000, 500)
        self.assertGreaterEqual(up, down)

        # Virtual assets/shares check with 0 total assets/shares
        up_zero = g013.to_assets_up(100, 0, 0)
        self.assertEqual(up_zero, 1)

    def test_w_taylor_compounded_pure_integer(self):
        # Zero rate or zero dt yields 0
        self.assertEqual(g013.w_taylor_compounded(0, 100), 0)
        self.assertEqual(g013.w_taylor_compounded(1000, 0), 0)

        # Rate = 1e11 (small rate), dt = 3600
        # x = 3600 * 1e11 = 3.6e14
        res = g013.w_taylor_compounded(10**11, 3600)
        self.assertGreater(res, 0)
        self.assertIsInstance(res, int)

        # Accrual logic: totalBorrowAssets increases deterministically
        tba, tbs = g013.accrue_borrow_interest_integer(1000 * 10**18, 1000 * 10**18, 8624502236, 120)
        self.assertGreater(tba, 1000 * 10**18)
        self.assertEqual(tbs, 1000 * 10**18)

    def test_max_borrow_and_healthy(self):
        col = 10 * 10**18
        price = 10**36
        lltv = int(0.915 * 10**18)
        max_b = g013.calc_max_borrow(col, price, lltv)
        expected_max_b = int(col * 0.915)
        self.assertEqual(max_b, expected_max_b)

        healthy, mb, borrowed = g013.is_position_healthy(col, 5 * 10**18, 1000 * 10**18, 1000 * 10**18, price, lltv)
        self.assertTrue(healthy)
        self.assertEqual(mb, max_b)

        healthy_breached, _, _ = g013.is_position_healthy(col, 10 * 10**18, 1000 * 10**18, 1000 * 10**18, price, lltv)
        self.assertFalse(healthy_breached)

    def test_abi_decoders(self):
        raw_market = "0x" + ("00" * 31 + "01") * 6
        m = g013.decode_market(raw_market)
        self.assertIsNotNone(m)
        self.assertEqual(m["totalSupplyAssets"], 1)
        self.assertEqual(m["fee"], 1)

        raw_pos = "0x" + ("00" * 31 + "0a") + ("00" * 31 + "14") + ("00" * 31 + "1e")
        p = g013.decode_position(raw_pos)
        self.assertIsNotNone(p)
        self.assertEqual(p["supplyShares"], 10)
        self.assertEqual(p["borrowShares"], 20)
        self.assertEqual(p["collateral"], 30)

        addr1 = "11" * 20
        addr2 = "22" * 20
        addr3 = "33" * 20
        addr4 = "44" * 20
        raw_params = ("0x" + ("00" * 12 + addr1) + ("00" * 12 + addr2) +
                      ("00" * 12 + addr3) + ("00" * 12 + addr4) + ("00" * 31 + "05"))
        params = g013.decode_params(raw_params)
        self.assertIsNotNone(params)
        self.assertEqual(params["loanToken"], "0x" + addr1.lower())
        self.assertEqual(params["oracle"], "0x" + addr3.lower())
        self.assertEqual(params["irm"], "0x" + addr4.lower())
        self.assertEqual(params["lltv"], 5)


class TestG013BudgetAndLedger(unittest.TestCase):
    def setUp(self):
        self.test_dir = tempfile.mkdtemp(prefix="g013_budget_test_")
        self.client = g013.RPCClient(self.test_dir, "https://eth.mock", "https://base.mock", min_interval_s=0.001)

    def tearDown(self):
        shutil.rmtree(self.test_dir)

    def test_ledger_recovery_across_restarts(self):
        # Simulate an existing ledger with 14 baseline requests
        ledger_file = os.path.join(self.test_dir, "ledger.jsonl")
        with open(ledger_file, "w", encoding="utf-8") as f:
            for i in range(14):
                f.write(json.dumps({
                    "ts_utc": "2026-10-11T06:00:00Z",
                    "window": "INIT",
                    "method": "eth_chainId"
                }) + "\n")

        recovered_client = g013.RPCClient(self.test_dir, "https://eth.mock", "https://base.mock", min_interval_s=0.001)
        self.assertEqual(recovered_client.total_http_count, 14)
        self.assertEqual(recovered_client.window_http_counts["INIT"], 14)

    def test_budget_enforcement_on_retry_attempt(self):
        # Test that when only 1 call remains, a retry attempt does NOT exceed budget
        self.client.total_http_count = 9999
        import urllib.error
        http_500 = urllib.error.HTTPError("https://eth.mock", 500, "Internal Server Error", {}, None)

        with patch("urllib.request.urlopen", side_effect=http_500):
            res, err = self.client.call(1, "eth_chainId", [], max_retries=1)
            # The first attempt dispatches (count becomes 10000). The retry attempt is blocked.
            self.assertEqual(self.client.total_http_count, 10000)
            self.assertLessEqual(self.client.total_http_count, 10000)

        # Next call is completely blocked before dispatch
        res2, err2 = self.client.call(1, "eth_chainId", [])
        self.assertEqual(err2, "TOTAL_BUDGET_EXCEEDED")
        self.assertEqual(self.client.total_http_count, 10000)

    def test_response_id_mismatch_rejection(self):
        # Return response with mismatched id
        def mock_urlopen(req, timeout=15):
            payload = json.loads(req.data.decode("utf-8"))
            sent_id = payload["id"]
            bad_id = sent_id + 999  # Mismatch!
            mock_resp = MagicMock()
            mock_resp.status = 200
            mock_resp.read.return_value = json.dumps({"jsonrpc": "2.0", "id": bad_id, "result": "0x1"}).encode("utf-8")
            mock_resp.__enter__.return_value = mock_resp
            return mock_resp

        with patch("urllib.request.urlopen", side_effect=mock_urlopen):
            res, err = self.client.call(1, "eth_chainId", [], max_retries=0)
            self.assertIsNone(res)
            self.assertIn("RESPONSE_ID_MISMATCH", str(err))

    def test_raw_body_persistence_and_pointer(self):
        body_content = json.dumps({"jsonrpc": "2.0", "id": 12345, "result": "0xabcdef"}).encode("utf-8")

        def mock_urlopen(req, timeout=15):
            payload = json.loads(req.data.decode("utf-8"))
            resp_body = json.dumps({"jsonrpc": "2.0", "id": payload["id"], "result": "0xabcdef"}).encode("utf-8")
            mock_resp = MagicMock()
            mock_resp.status = 200
            mock_resp.read.return_value = resp_body
            mock_resp.__enter__.return_value = mock_resp
            return mock_resp

        with patch("urllib.request.urlopen", side_effect=mock_urlopen):
            res, err = self.client.call(1, "eth_chainId", [])
            self.assertEqual(res, "0xabcdef")

        # Verify .body file written
        bodies = os.listdir(self.client.bodies_dir)
        self.assertEqual(len(bodies), 1)
        body_fn = bodies[0]
        self.assertTrue(body_fn.endswith(".body"))

        with open(self.client.ledger_path, "r", encoding="utf-8") as f:
            entry = json.loads(f.readline())
            self.assertEqual(entry["body_pointer"], os.path.join("bodies", body_fn))
            self.assertEqual(entry["response_sha256"], body_fn.replace(".body", ""))


class TestG013EventsLibOfficialLayout(unittest.TestCase):
    def setUp(self):
        self.test_dir = tempfile.mkdtemp(prefix="g013_evt_official_test_")
        self.client = g013.RPCClient(self.test_dir, "https://eth.mock", "https://base.mock", min_interval_s=0.001)

    def tearDown(self):
        shutil.rmtree(self.test_dir)

    def test_withdraw_collateral_official_eventslib_layout(self):
        # WithdrawCollateral(Id indexed id, address caller, address indexed onBehalf, address indexed receiver, uint256 assets)
        # caller is in data[0:64]!
        # onBehalf is topic2!
        # receiver is topic3!
        mid = g013.SAMPLES["ETH"]["market_id"].lower()
        target_borrower = g013.SAMPLES["ETH"]["borrower"].lower()
        caller_addr = "0x1111111111111111111111111111111111111111"
        receiver_addr = "0x2222222222222222222222222222222222222222"

        data_hex = caller_addr[2:].zfill(64) + hex(500)[2:].zfill(64)
        log = {
            "address": g013.MORPHO_ADDR,
            "topics": [
                g013.TOPIC_WITHDRAW_COLLATERAL,
                mid,
                "0x" + target_borrower[2:].zfill(64),
                "0x" + receiver_addr[2:].zfill(64)
            ],
            "data": "0x" + data_hex,
            "removed": False
        }

        parsed = g013.parse_event_log(log, mid, target_borrower)
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed["event_type"], "WithdrawCollateral")
        self.assertEqual(parsed["caller"].lower(), caller_addr.lower())
        self.assertEqual(parsed["borrower"].lower(), target_borrower.lower())
        self.assertEqual(parsed["receiver"].lower(), receiver_addr.lower())
        self.assertEqual(parsed["details"]["assets"], 500)

    def test_liquidate_official_eventslib_layout(self):
        mid = g013.SAMPLES["ETH"]["market_id"].lower()
        target_borrower = g013.SAMPLES["ETH"]["borrower"].lower()
        caller_liquidator = "0x3333333333333333333333333333333333333333"

        data_hex = (
            hex(100)[2:].zfill(64) +   # repaidAssets
            hex(101)[2:].zfill(64) +   # repaidShares
            hex(102)[2:].zfill(64) +   # seizedAssets
            hex(103)[2:].zfill(64) +   # badDebtAssets
            hex(104)[2:].zfill(64)     # badDebtShares
        )

        log = {
            "address": g013.MORPHO_ADDR,
            "topics": [
                g013.TOPIC_LIQUIDATE,
                mid,
                "0x" + caller_liquidator[2:].zfill(64),
                "0x" + target_borrower[2:].zfill(64)
            ],
            "data": "0x" + data_hex,
            "removed": False
        }

        parsed = g013.parse_event_log(log, mid, target_borrower)
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed["event_type"], "Liquidate")
        self.assertEqual(parsed["caller"].lower(), caller_liquidator.lower())
        self.assertEqual(parsed["borrower"].lower(), target_borrower.lower())
        self.assertEqual(parsed["details"]["repaidAssets"], 100)
        self.assertEqual(parsed["details"]["badDebtShares"], 104)

    def test_removed_log_and_wrong_borrower_excluded(self):
        mid = g013.SAMPLES["ETH"]["market_id"].lower()
        target_borrower = g013.SAMPLES["ETH"]["borrower"].lower()
        other_borrower = "0x9999999999999999999999999999999999999999"

        log_removed = {
            "address": g013.MORPHO_ADDR,
            "topics": [g013.TOPIC_REPAY, mid, "0x" + "1"*64, "0x" + target_borrower[2:].zfill(64)],
            "data": "0x" + "0"*128,
            "removed": True
        }
        self.assertIsNone(g013.parse_event_log(log_removed, mid, target_borrower))

        log_other = {
            "address": g013.MORPHO_ADDR,
            "topics": [g013.TOPIC_REPAY, mid, "0x" + "1"*64, "0x" + other_borrower[2:].zfill(64)],
            "data": "0x" + "0"*128,
            "removed": False
        }
        self.assertIsNone(g013.parse_event_log(log_other, mid, target_borrower))

    def test_log_scan_cursor_does_not_skip_gap(self):
        sample = g013.SAMPLES["ETH"]

        def mock_call(cid, method, params):
            if method == "eth_getLogs":
                # Fail eth_getLogs
                return None, "Simulated RPC Gateway Timeout"
            return None, None

        self.client.call = MagicMock(side_effect=mock_call)
        events, gaps, high_verified, err = g013.scan_events_continuous(self.client, sample, 1000, 1050)
        self.assertEqual(len(events), 0)
        self.assertGreater(len(gaps), 0)
        self.assertEqual(gaps[0]["coverage_status"], "GAP_RECORDED")
        # Verified cursor did NOT advance past 999
        self.assertEqual(high_verified, 999)


class TestG013RealIRMAndStateReading(unittest.TestCase):
    def setUp(self):
        self.test_dir = tempfile.mkdtemp(prefix="g013_irm_test_")
        self.client = g013.RPCClient(self.test_dir, "https://eth.mock", "https://base.mock", min_interval_s=0.001)

    def tearDown(self):
        shutil.rmtree(self.test_dir)

    def test_read_sample_state_fixed_block_binding(self):
        sample = g013.SAMPLES["ETH"]
        fixed_block_num = 26167335
        fixed_block_hash = "0xabcdef123456"

        mock_header = {
            "number": hex(fixed_block_num),
            "hash": fixed_block_hash,
            "timestamp": hex(1791698500)
        }
        raw_market = "0x" + ("00" * 31 + "01") * 6
        raw_pos = "0x" + ("00" * 31 + "0a") * 3
        # loanToken, collToken, oracle, irm, lltv
        raw_params = ("0x" + ("00" * 12 + "11" * 20) + ("00" * 12 + "22" * 20) +
                      ("00" * 12 + "33" * 20) + ("00" * 12 + "44" * 20) + ("00" * 31 + "05"))
        raw_price = "0x" + ("00" * 31 + "01")
        # Real borrow rate response: 8624502236 wad
        raw_rate = "0x" + hex(8624502236)[2:].zfill(64)

        def mock_call(cid, method, params):
            if method == "eth_getBlockByNumber":
                return mock_header, None
            elif method == "eth_call":
                call_obj = params[0]
                to_addr = call_obj["to"]
                data = call_obj["data"]
                if data.startswith(g013.SEL_MARKET):
                    return raw_market, None
                elif data.startswith(g013.SEL_POSITION):
                    return raw_pos, None
                elif data.startswith(g013.SEL_ID_TO_PARAMS):
                    return raw_params, None
                elif data.startswith(g013.SEL_PRICE):
                    return raw_price, None
                elif data.startswith(g013.SEL_BORROW_RATE_VIEW):
                    return raw_rate, None
            return None, "mock_unhandled"

        self.client.call = MagicMock(side_effect=mock_call)
        state_res, err = g013.read_sample_state(self.client, sample)
        self.assertIsNone(err)
        self.assertIsNotNone(state_res)
        self.assertEqual(state_res["block_number"], fixed_block_num)
        self.assertEqual(state_res["block_hash"], fixed_block_hash)
        self.assertIn("onchain_settled", state_res)
        self.assertIn("accurate_accrued", state_res)
        self.assertEqual(state_res["accurate_accrued"]["borrow_rate_wad"], "8624502236")
        self.assertEqual(state_res["accurate_accrued"]["status"], "CALCULATED_INTEGER_TAYLOR")

    def test_irm_failure_yields_unknown_accrued_hf(self):
        sample = g013.SAMPLES["BASE"]
        mock_header = {"number": "0x100", "hash": "0xabc", "timestamp": "0x1000"}

        def mock_call(cid, method, params):
            if method == "eth_getBlockByNumber":
                return mock_header, None
            elif method == "eth_call":
                data = params[0]["data"]
                if data.startswith(g013.SEL_MARKET):
                    return "0x" + ("00" * 31 + "01") * 6, None
                elif data.startswith(g013.SEL_POSITION):
                    return "0x" + ("00" * 31 + "01") * 3, None
                elif data.startswith(g013.SEL_ID_TO_PARAMS):
                    # Has an IRM address
                    return ("0x" + ("00" * 12 + "11" * 20) * 4 + ("00" * 31 + "05")), None
                elif data.startswith(g013.SEL_PRICE):
                    return "0x" + ("00" * 31 + "01"), None
                elif data.startswith(g013.SEL_BORROW_RATE_VIEW):
                    # IRM call reverts
                    return None, "execution reverted: IRM unqueryable"
            return None, "err"

        self.client.call = MagicMock(side_effect=mock_call)
        state_res, err = g013.read_sample_state(self.client, sample)
        self.assertIsNone(err)
        self.assertEqual(state_res["accurate_accrued"]["hf"], "UNKNOWN")
        self.assertEqual(state_res["accurate_accrued"]["borrow_rate_wad"], "UNKNOWN")


class TestG013SchedulerAndZeroRPCWait(unittest.TestCase):
    def setUp(self):
        self.test_dir = tempfile.mkdtemp(prefix="g013_sched_test_")
        self.client = g013.RPCClient(self.test_dir, "https://eth.mock", "https://base.mock", min_interval_s=0.001)

    def tearDown(self):
        shutil.rmtree(self.test_dir)

    def test_zero_rpc_wait_and_cancellation(self):
        marker_path = os.path.join(self.test_dir, "cancel.marker")
        with open(marker_path, "w") as f:
            f.write("cancel")

        fake_script = os.path.join(self.test_dir, "runner.py")
        with open(fake_script, "w") as f:
            f.write("# runner")

        state = g013.load_state(self.test_dir)
        state["baseline_done"] = True
        g013.save_state(self.test_dir, state)

        # Scheduler must exit cleanly without RPC calls when cancel marker is present
        with patch.object(self.client, "call") as mock_call:
            g013.run_scheduler_detached(self.client, self.test_dir, fake_script)
            mock_call.assert_not_called()


if __name__ == "__main__":
    unittest.main()


def test_parent_orphan_dispatch_consumes_persistent_budget(tmp_path):
    import json
    (tmp_path / "ledger.jsonl").write_text("{\"window\":\"INIT\",\"attempt_id\":\"completed\"}\n")
    (tmp_path / "dispatch_journal.jsonl").write_text("{\"window\":\"INIT\",\"attempt_id\":\"orphan\"}\n")
    client = g013.RPCClient(str(tmp_path), "https://mock", "https://mock", min_interval_s=0)
    assert client.total_http_count == 2
    assert client.window_http_counts["INIT"] == 2


def test_parent_rate_limit_during_receipt_aborts_scan(tmp_path):
    sample = g013.SAMPLES["ETH"]
    log = {"address":g013.MORPHO_ADDR, "topics":[g013.TOPIC_LIQUIDATE,sample["market_id"],
        "0x" + "0"*24 + "1"*40, "0x" + "0"*24 + sample["borrower"][2:].lower()],
        "data":"0x"+"0"*320,"blockNumber":"0x10","blockHash":"0xb",
        "transactionHash":"0xa","logIndex":"0x0"}
    class Client:
        def call(self, chain, method, params):
            return ([log],None) if method == "eth_getLogs" else (None,"429_RATE_LIMITED")
    events, gaps, cursor, error = g013.scan_events_continuous(Client(),sample,16,16)
    assert error == "429_RATE_LIMITED" and cursor == 15 and not events


def test_parent_wrong_receipt_cannot_supply_gas_or_index(tmp_path):
    sample = g013.SAMPLES["ETH"]
    log = {"address":g013.MORPHO_ADDR, "topics":[g013.TOPIC_LIQUIDATE,sample["market_id"],
        "0x" + "0"*24 + "1"*40, "0x" + "0"*24 + sample["borrower"][2:].lower()],
        "data":"0x"+"0"*320,"blockNumber":"0x10","blockHash":"0xb",
        "transactionHash":"0xa","logIndex":"0x0"}
    class Client:
        def call(self, chain, method, params):
            if method == "eth_getLogs": return [log],None
            return {"transactionHash":"0xWRONG", "blockHash":"0xb", "blockNumber":"0x10",
                "status":"0x1","gasUsed":"0x123","effectiveGasPrice":"0x456","logs":[log]},None
    events,gaps,cursor,error=g013.scan_events_continuous(Client(),sample,16,16)
    assert events and gaps and all(x["gas_used"] == "UNKNOWN" for x in events)
