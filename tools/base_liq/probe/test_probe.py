from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import tempfile
import time
import unittest
import urllib.error
from unittest.mock import AsyncMock
from pathlib import Path
from unittest.mock import patch

from eth_account import Account
from eth_utils import keccak

from common import (L1_FEE_ESTIMATE_WEI, USER_AGENT, budget_allows, decode_flashblock,
                    estimate_tx_fee_wei, stop_requested)
from keygen import create_key
from probe import Probe, StaleSignal, next_fb_target, raw_hashes, serialized_transaction_hashes


class ProbeUnitTests(unittest.TestCase):
    def test_budget_caps_and_stop_switch(self):
        with tempfile.TemporaryDirectory() as tmp:
            fees = Path(tmp) / "fees.jsonl"
            self.assertTrue(budget_allows(fees, 10**12, 5000))
            fees.write_text(json.dumps({"utc_day": time.strftime("%Y-%m-%d", time.gmtime()),
                                        "total_fee_wei": str(10**15)}) + "\n")
            self.assertFalse(budget_allows(fees, 0, 5000))
            stop = Path(tmp) / "PROBE_STOP"
            self.assertFalse(stop_requested(stop))
            stop.touch()
            self.assertTrue(stop_requested(stop))

    def test_gas_limit_scales_estimate_and_respects_daily_one_dollar_cap(self):
        with tempfile.TemporaryDirectory() as tmp:
            fees = Path(tmp) / "fees.jsonl"
            max_fee = 2 * 1_000_000_000 + 1_000_000
            estimate_21k = estimate_tx_fee_wei(21_000, max_fee, 0)
            estimate_700k = estimate_tx_fee_wei(700_000, max_fee, 0)
            self.assertEqual(estimate_700k, 700_000 * max_fee)
            self.assertGreater(estimate_700k, estimate_21k)
            small = Probe(Path(tmp) / "key", Path(tmp) / "small", "http://unused", "ws://unused",
                          "ws://unused", "nh", 1, 5_000, gas_limit=21_000)
            large = Probe(Path(tmp) / "key", Path(tmp) / "large", "http://unused", "ws://unused",
                          "ws://unused", "nh", 1, 5_000, gas_limit=700_000)
            small.cache = {"today_cost_usd": 0.0, "total_cost_usd": 0.0, "balance": 10**20}
            large.cache = dict(small.cache)
            self.assertTrue(small.budget_ok(1_000_000_000))
            self.assertFalse(large.budget_ok(1_000_000_000))
            fees.write_text(json.dumps({"utc_day": time.strftime("%Y-%m-%d", time.gmtime()),
                                        "total_fee_wei": str(int(0.95 / 5_000 * 1e18))}) + "\n")
            self.assertFalse(budget_allows(fees, 11_000_000_000_000, 5_000))
            self.assertEqual(estimate_tx_fee_wei(21_000, max_fee),
                             21_000 * max_fee + L1_FEE_ESTIMATE_WEI)

    def test_probe_default_gas_limit_is_21000_and_zero_rejected(self):
        args = (Path("key"), Path("work"), "http://rpc", "ws://heads", "ws://fb", "nh", 1, 5000)
        self.assertEqual(Probe(*args).gas_limit, 21_000)
        with self.assertRaisesRegex(ValueError, "gas_limit must be positive"):
            Probe(*args, gas_limit=0)

    def test_decode_flashblock_json_and_invalid(self):
        self.assertEqual(decode_flashblock('{"index":3,"metadata":{"block_number":"0x10"}}')["block"], 16)
        with self.assertRaises(ValueError):
            decode_flashblock(b"not a flashblock")

    def test_flashblock_receipt_hashes_in_dict_keys_are_collected(self):
        tx_hash = "0x" + "ab" * 32
        payload = {"index": 4, "metadata": {"receipts": {tx_hash[2:].upper(): {"status": "0x1"}}}}
        self.assertIn(tx_hash, raw_hashes(payload))

    def test_flashblock_raw_diff_transactions_are_hashed_to_inclusion_index_key(self):
        raw_tx = bytes.fromhex("02" + "ab" * 40)
        tx_hash = "0x" + keccak(raw_tx).hex()
        payload = {"diff": {"transactions": ["0x" + raw_tx.hex()]}}
        self.assertEqual(serialized_transaction_hashes(payload), {tx_hash})
        runner = Probe(Path("key"), Path("work"), "http://rpc", "ws://heads", "ws://fb",
                       "fb", 1, 5000)
        runner.fb_seen.update({h: 7 for h in raw_hashes(payload) | serialized_transaction_hashes(payload)})
        self.assertEqual(runner.fb_seen.get(tx_hash), 7)

    def test_fb_target_index_rotates_zero_through_ten(self):
        self.assertEqual([next_fb_target(n) for n in range(22)], list(range(11)) * 2)

    def test_preflight_probes_only_selected_channel(self):
        import preflight
        with tempfile.TemporaryDirectory() as tmp:
            def fake_rpc(_url, method, params):
                return {"eth_chainId": "0x2105", "eth_getBalance": "0x100000000000000000",
                        "eth_getTransactionCount": "0x0",
                        "eth_getBlockByNumber": {"baseFeePerGas": "0x3b9aca00"}}[method]
            with patch("preflight.rpc", side_effect=fake_rpc), \
                 patch("preflight.ws_probe", new=AsyncMock(return_value=True)) as ws:
                result = preflight.run_preflight("0x" + "11" * 20, "http://rpc", "ws://heads", "ws://fb",
                    Path(tmp) / "PROBE_STOP", Path(tmp) / "fees.jsonl", channel="fb", gas_limit=700_000)
            self.assertTrue(result["flashblocks_ws"])
            self.assertEqual(result["gas_limit"], 700_000)
            self.assertEqual(result["forty_tx_estimate_wei"], 40 * (
                700_000 * result["max_fee_per_gas"] + L1_FEE_ESTIMATE_WEI))
            ws.assert_awaited_once_with("ws://fb", None)

    def test_all_http_json_rpc_requests_send_probe_user_agent(self):
        import preflight
        import probe
        class Response:
            def __enter__(self): return self
            def __exit__(self, *_args): return False
            def read(self): return b'{"jsonrpc":"2.0","id":1,"result":"0x1"}'
        seen = []
        def fake_urlopen(request, timeout=0):
            seen.append(request.get_header("User-agent"))
            return Response()
        with patch("urllib.request.urlopen", side_effect=fake_urlopen):
            self.assertEqual(preflight.rpc("http://rpc", "eth_chainId", []), "0x1")
            self.assertEqual(probe.send_rpc("http://rpc", "eth_chainId", []), "0x1")
        self.assertEqual(seen, [USER_AGENT, USER_AGENT])

    def test_stale_signal_is_rejected_before_signing(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            acct = Account.create()
            key = root / "key"
            key.write_text(acct.key.hex())
            key.chmod(0o600)
            runner = Probe(key, root / "work", "http://unused", "ws://unused", "ws://unused", "nh", 1, 5000)
            runner.account = acct
            runner.cache = {"nonce": 0, "base_fee": 1, "balance": 10**18}
            with self.assertRaises(StaleSignal):
                runner.transact({"channel": "nh", "block": 1, "fb_index": None,
                                 "recv_ns": time.time_ns() - 100_000_000})

    def test_http_429_is_written_to_events(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            acct = Account.create()
            key = root / "key"
            key.write_text(acct.key.hex())
            key.chmod(0o600)
            runner = Probe(key, root / "work", "http://unused", "ws://unused", "ws://unused", "nh", 1, 5000)
            runner.account = acct
            runner.cache = {"nonce": 0, "base_fee": 1, "balance": 10**18}
            error = urllib.error.HTTPError("http://unused", 429, "Too Many Requests", {}, None)
            with patch("probe.send_rpc", side_effect=error), self.assertRaises(urllib.error.HTTPError):
                runner.transact({"channel": "nh", "block": 1, "fb_index": None, "recv_ns": time.time_ns()})
            events = [json.loads(line) for line in (root / "work" / "events.jsonl").read_text().splitlines()]
            self.assertTrue(any(e.get("status_code") == 429 for e in events))

    def test_keygen_permissions_and_no_overwrite(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "secrets" / "probe_key"
            # The key is created only in this temporary local test directory and never printed.
            address = create_key(target)
            self.assertTrue(address.startswith("0x"))
            self.assertEqual(target.stat().st_mode & 0o777, 0o600)
            with self.assertRaises(FileExistsError):
                create_key(target)


@unittest.skipUnless(shutil.which("anvil"), "anvil unavailable")
class AnvilSmokeTest(unittest.TestCase):
    def test_zero_value_self_transfer_mines_on_local_anvil(self):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        proc = subprocess.Popen(["anvil", "--chain-id", "8453", "--port", str(port)],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            url = f"http://127.0.0.1:{port}"
            deadline = time.time() + 8
            while time.time() < deadline:
                try:
                    from preflight import rpc
                    if int(rpc(url, "eth_chainId", []), 16) == 8453:
                        break
                except Exception:
                    time.sleep(0.1)
            else:
                self.fail("local Anvil did not start")
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                acct = Account.create()
                # Local-only faucet RPC; test key remains in memory.
                from preflight import rpc as call
                call(url, "anvil_setBalance", [acct.address, hex(10**18)])
                key_file = root / "probe_key"
                key_file.write_text(acct.key.hex())
                key_file.chmod(0o600)
                runner = Probe(key_file, root / "run", url, "ws://127.0.0.1:1", "ws://127.0.0.1:2",
                               "nh", 1, 5000, gas_limit=700_000)
                runner.refresh_cache()
                original_rpc = __import__("probe").rpc
                rpc_calls = []
                original_send = __import__("probe").send_rpc
                def watched_rpc(*args):
                    rpc_calls.append(args[1])
                    return original_rpc(*args)
                def watched_send(*args):
                    self.assertEqual(rpc_calls, [], "RPC occurred between signal receipt and send")
                    sent_hash = original_send(*args)
                    runner.fb_seen[sent_hash.lower()] = 7
                    return sent_hash
                with patch("probe.rpc", side_effect=watched_rpc), patch("probe.send_rpc", side_effect=watched_send):
                    row = runner.transact({"channel": "nh", "block": 0, "fb_index": None,
                                           "recv_ns": time.time_ns(), "base_fee": runner.cache["base_fee"]})
                self.assertEqual(row["R"], row["block"])
                self.assertEqual(row["gas_used"], 21000)
                self.assertEqual(row["included_fb_index"], 7)
                mined_tx = call(url, "eth_getTransactionByHash", [row["tx_hash"]])
                self.assertEqual(int(mined_tx["gas"], 16), 700_000)
                record = json.loads((root / "run" / "results.jsonl").read_text())
                self.assertEqual(record["signal_channel"], "nh")
                self.assertEqual(record["l1_fee_wei"], 0)
        finally:
            proc.terminate()
            proc.wait(timeout=5)


if __name__ == "__main__":
    unittest.main()
