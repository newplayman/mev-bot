from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import tempfile
import time
import unittest
import urllib.request
from pathlib import Path
from unittest.mock import patch

from eth_account import Account
from eth_utils import to_checksum_address

from sender import CircuitBreaker, Sender, SenderError, calculate_min_profit, calldata_for


def sample_opportunity(block: int = 1, borrower_suffix: str = "01") -> dict:
    return {
        "market_params": {
            "loan_token": "0x0000000000000000000000000000000000000011",
            "collateral_token": "0x0000000000000000000000000000000000000022",
            "oracle": "0x0000000000000000000000000000000000000033",
            "irm": "0x0000000000000000000000000000000000000044",
            "lltv": 860000000000000000,
        },
        "borrower": "0x00000000000000000000000000000000000000" + borrower_suffix,
        "seized_assets": 12345,
        "route": [{
            "kind": "UNIV3_ABI",
            "pool": "0x0000000000000000000000000000000000000055",
            "zero_for_one": True,
            "min_out": 1,
        }],
        "est_profit_usd": 100.0,
        "signal": {"block": block, "fb_index": 2, "recv_ns": 123456789},
    }


@unittest.skipUnless(shutil.which("anvil"), "anvil unavailable")
class SenderAnvilTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            cls.port = sock.getsockname()[1]
        cls.proc = subprocess.Popen(
            ["anvil", "--chain-id", "31337", "--port", str(cls.port)],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        cls.url = f"http://127.0.0.1:{cls.port}"
        deadline = time.time() + 10
        while time.time() < deadline:
            try:
                import sender
                if int(sender.rpc(cls.url, "eth_chainId", []), 16) == 31337:
                    break
            except Exception:
                time.sleep(0.1)
        else:
            raise RuntimeError("local Anvil did not start")

    @classmethod
    def tearDownClass(cls):
        cls.proc.terminate()
        cls.proc.wait(timeout=5)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.account = Account.create()
        self.key_path = root / "synthetic_anvil_key"
        self.key_path.write_text(self.account.key.hex(), encoding="ascii")
        self.key_path.chmod(0o600)
        import sender
        sender.rpc(self.url, "anvil_setBalance", [self.account.address, hex(10**20)])
        self.config = {
            "chain_id": 31337,
            "rpc_endpoints": [self.url],
            "work_dir": str(root / "run"),
            "key_path": str(self.key_path),
            "contract_address": "0x0000000000000000000000000000000000000099",
            "eth_usd": 3000,
            "eth_per_loan_token": "0.000333333333333333333333333333",
            "loan_token_decimals": 6,
            "daily_gas_limit_usd": 100,
            "gas_limit": 500000,
            "min_balance_wei": 0,
        }

    def tearDown(self):
        self.tmp.cleanup()

    def test_calldata_has_liquidate_selector_and_route(self):
        data = calldata_for(sample_opportunity(), 5_000_000)
        self.assertEqual(len(data[:4]), 4)
        self.assertGreater(len(data), 4 + 5 * 32)

    def test_min_profit_uses_gas_risk_and_five_dollar_floor(self):
        floor = calculate_min_profit(21_000, 1_000_000_000, 3000, "0.000333333333333333333333333333", 6)
        self.assertGreaterEqual(floor, 5_000_000)
        self.assertLessEqual(floor, 5_000_001)
        gas_heavy = calculate_min_profit(700_000, 100_000_000_000, 3000, "0.000333333333333333333333333333", 6)
        less_risk = calculate_min_profit(700_000, 100_000_000_000, 3000, "0.000333333333333333333333333333", 6,
                                         revert_probability=0)
        self.assertGreater(gas_heavy, 5_000_000)
        self.assertGreater(gas_heavy, less_risk)

    def test_calldata_uses_supplied_min_profit_and_requires_positive_min_out(self):
        opportunity = sample_opportunity()
        opportunity["min_profit"] = 999
        self.assertTrue(calldata_for(opportunity, 5_000_000))
        opportunity["route"][0]["min_out"] = 0
        with self.assertRaisesRegex(SenderError, "min_out"):
            calldata_for(opportunity, 5_000_000)

    def test_fast_opportunity_path_has_no_prefetch_rpc_and_under_five_ms(self):
        import sender

        call_order = []
        class Signed:
            hash = bytes.fromhex("11" * 32)
            raw_transaction = b"\x01\x02"
        class MockAccount:
            def sign_transaction(self, tx):
                call_order.append("sign")
                self.tx = tx
                return Signed()

        runner = Sender(self.config)
        runner.account = MockAccount()
        runner.cache = {"nonce": 4, "balance": 10**21, "base_fee": 100,
                        "today_cost_usd": 0.0}
        opportunity = sample_opportunity(block=8)
        opportunity["signal"]["base_fee"] = 200
        def encode_mock(*_args):
            call_order.append("encode")
            return b"\x12\x34\x56\x78"
        def broadcast_mock(raw):
            call_order.append("broadcast")
            self.assertEqual(raw, "0x0102")
            return "0x" + "11" * 32

        with patch("sender.rpc", side_effect=AssertionError("RPC on opportunity path")) as rpc_mock, \
             patch("sender.calldata_for", side_effect=encode_mock), \
             patch.object(runner, "send_to_endpoints", side_effect=broadcast_mock):
            submitted = runner.submit_fast(opportunity)
        rpc_mock.assert_not_called()
        self.assertEqual(call_order, ["encode", "sign", "broadcast"])
        print(f"mock opp_to_send_ms={submitted['opp_to_send_ms']:.3f}")
        self.assertLess(submitted["opp_to_send_ms"], 5.0)
        self.assertEqual(runner.cache["base_fee"], 200)
        event = json.loads((Path(self.config["work_dir"]) / "events.jsonl").read_text().splitlines()[-1])
        self.assertLess(event["opp_to_send_ms"], 5.0)

    def test_lowercase_contract_address_is_checksummed_before_signing(self):
        lower = "0xabcdefabcdefabcdefabcdefabcdefabcdefabcd"
        runner = Sender(dict(self.config, contract_address=lower))
        runner.account = self.account
        runner.cache = {"nonce": 0, "balance": 10**21, "base_fee": 100,
                        "today_cost_usd": 0.0}
        captured = {}
        original_sign = self.account.sign_transaction
        def sign(tx):
            captured["tx"] = tx
            captured["signed"] = original_sign(tx)
            return captured["signed"]
        def broadcast(raw):
            self.assertEqual(raw, "0x" + captured["signed"].raw_transaction.hex())
            return "0x" + captured["signed"].hash.hex()

        with patch.object(self.account, "sign_transaction", side_effect=sign), \
             patch.object(runner, "send_to_endpoints", side_effect=broadcast), \
             patch("sender.rpc") as rpc_mock:
            runner.submit_fast(sample_opportunity(block=9))
        self.assertEqual(captured["tx"]["to"], to_checksum_address(lower))
        self.assertNotEqual(captured["tx"]["to"], lower)
        rpc_mock.assert_not_called()

    def test_anvil_send_receipt_fee_accounting_and_dedup(self):
        runner = Sender(self.config)
        summary = runner.run([sample_opportunity(block=5)])
        self.assertEqual(summary, {"processed": 1, "successes": 1, "reverts": 0})
        result = json.loads((Path(self.config["work_dir"]) / "results.jsonl").read_text())
        fee = json.loads((Path(self.config["work_dir"]) / "fees.jsonl").read_text())
        self.assertEqual(result["status"], 1)
        self.assertGreater(result["gas_used"], 21000)
        self.assertGreater(int(fee["total_fee_wei"]), 0)
        self.assertEqual(runner.run([sample_opportunity(block=6)] )["processed"], 0)

    def test_three_mined_reverts_open_circuit_breaker(self):
        import sender
        target = self.config["contract_address"]
        sender.rpc(self.url, "anvil_setCode", [target, "0x60006000fd"])
        for i in range(3):
            runner = Sender(self.config)
            opportunity = sample_opportunity(block=10 + i, borrower_suffix=f"{i + 1:02x}")
            if i < 2:
                self.assertEqual(runner.run([opportunity])["reverts"], 1)
            else:
                with self.assertRaises(CircuitBreaker):
                    runner.run([opportunity])
        breaker = json.loads((Path(self.config["work_dir"]) / "circuit_breaker.json").read_text())
        self.assertEqual(breaker["consecutive_reverts"], 3)
        rows = (Path(self.config["work_dir"]) / "results.jsonl").read_text().splitlines()
        self.assertEqual(len(rows), 3)
        self.assertTrue(all(json.loads(row)["status"] == 0 for row in rows))
        with patch("sender.rpc") as mocked:
            with self.assertRaisesRegex(CircuitBreaker, "latched"):
                Sender(self.config).run([])
            mocked.assert_not_called()

    def test_daily_cap_refuses_broadcast(self):
        self.config["daily_gas_limit_usd"] = 0
        runner = Sender(self.config)
        with patch("sender.rpc", wraps=__import__("sender").rpc) as mocked:
            with self.assertRaisesRegex(SenderError, "daily gas cap"):
                runner.run([sample_opportunity()])
        self.assertFalse((Path(self.config["work_dir"]) / "results.jsonl").exists())
        self.assertFalse(any(call.args[1] == "eth_sendRawTransaction" for call in mocked.call_args_list))

    def test_stop_switch_and_insecure_key_mode_fail_before_rpc(self):
        run_dir = Path(self.config["work_dir"])
        run_dir.mkdir()
        (run_dir / "SEND_STOP").touch()
        with patch("sender.rpc") as mocked:
            with self.assertRaisesRegex(SenderError, "SEND_STOP"):
                Sender(self.config).run([sample_opportunity()])
            mocked.assert_not_called()
        self.key_path.chmod(0o644)
        bad_key_config = dict(self.config, work_dir=str(Path(self.tmp.name) / "bad-key-run"))
        with patch("sender.rpc") as mocked:
            with self.assertRaisesRegex(SenderError, "mode 0600"):
                Sender(bad_key_config).run([sample_opportunity()])
            mocked.assert_not_called()

    def test_non_anvil_configuration_rejected_without_contact(self):
        config = dict(self.config, chain_id=8453, rpc_endpoints=["https://mainnet.base.org"])
        with patch("sender.rpc") as mocked:
            with self.assertRaisesRegex(SenderError, "live gate rejected"):
                Sender(config).run([])
            mocked.assert_not_called()

    def test_http_rpc_sets_sender_user_agent(self):
        import sender

        class Response:
            def __enter__(self): return self
            def __exit__(self, *_args): return False
            def read(self): return b'{"jsonrpc":"2.0","id":1,"result":"0x1"}'

        seen = []
        def fake_urlopen(request, timeout=0):
            seen.append(request.get_header("User-agent"))
            return Response()
        with patch("urllib.request.urlopen", side_effect=fake_urlopen):
            self.assertEqual(sender.rpc("http://127.0.0.1", "eth_chainId", []), "0x1")
        self.assertEqual(seen, ["c112-base-liq-sender/1.0"])


if __name__ == "__main__":
    unittest.main()
