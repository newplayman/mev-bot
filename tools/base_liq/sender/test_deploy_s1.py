from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

SENDER_DIR = Path(__file__).resolve().parent
if str(SENDER_DIR) not in sys.path:
    sys.path.insert(0, str(SENDER_DIR))

from deploy_s1 import (
    DEPLOY_ONLY_OWNER,
    DEPLOY_PIN_NAMES,
    MORPHO_SELECTOR,
    load_deploy_only_account,
    read_contract_value,
    retry_readback,
    stopped_result,
    validate_required_pins,
)
from eth_utils import keccak


class DeploySelectorTests(unittest.TestCase):
    def test_morpho_getter_selector_matches_keccak_signature(self) -> None:
        self.assertEqual(MORPHO_SELECTOR, "0x" + keccak(text="morpho()")[:4].hex())
        self.assertEqual(MORPHO_SELECTOR, "0xd8fbc833")


class DeployReadbackTests(unittest.TestCase):
    def test_empty_and_wrong_owner_then_correct_retries_at_receipt_block(self) -> None:
        expected = "0x" + "a" * 40
        responses = iter(["0x", "0x" + "0" * 24 + "b" * 40, "0x" + "0" * 24 + "a" * 40])
        calls = []
        sleeps = []

        def read():
            calls.append(("eth_call", "0xcafe"))
            return next(responses)

        value = retry_readback(read, lambda raw: bool(raw and raw[-40:].lower() == expected[2:]),
                               "owner()", sleep_fn=sleeps.append)
        self.assertEqual(value[-40:].lower(), expected[2:])
        self.assertEqual(calls, [("eth_call", "0xcafe")] * 3)
        self.assertEqual(sleeps, [2.0, 2.0])

    def test_contract_call_retries_use_receipt_block_tag(self) -> None:
        expected = "0x" + "a" * 40
        rpc_responses = ["0x", "0x" + "0" * 24 + "b" * 40,
                         "0x" + "0" * 24 + "a" * 40]
        calls = []
        def mock_rpc(url, method, params, timeout=12):
            calls.append((method, params, timeout))
            return rpc_responses.pop(0)
        with patch("deploy_s1.rpc", side_effect=mock_rpc):
            value = read_contract_value("https://rpc.invalid", "0x" + "1" * 40, "0x12345678",
                                        expected, "0xabc", timeout=99, sleep_fn=lambda _:None)
        self.assertTrue(value.endswith("a" * 40))
        self.assertEqual(len(calls), 3)
        self.assertTrue(all(call[0] == "eth_call" and call[1][1] == "0xabc" and call[2] == 99 for call in calls))

    def test_three_wrong_owner_reads_fail_and_error_marks_broadcast(self) -> None:
        sleeps = []
        with self.assertRaisesRegex(RuntimeError, "after 3 attempts"):
            retry_readback(lambda: "0x" + "0" * 64, lambda raw: raw.endswith("a" * 40),
                           "owner()", sleep_fn=sleeps.append)
        self.assertEqual(sleeps, [2.0, 2.0])
        payload = stopped_result(RuntimeError("owner() readback failed"), True, "0xtxhash")
        self.assertTrue(payload["broadcast"])
        self.assertEqual(payload["tx_hash"], "0xtxhash")
        self.assertEqual(payload["post_deploy_check"], "failed")

    def test_pre_broadcast_error_keeps_broadcast_false(self) -> None:
        payload = stopped_result(RuntimeError("pin mismatch"), False, None)
        self.assertFalse(payload["broadcast"])
        self.assertNotIn("post_deploy_check", payload)


class DeployOnlyGateTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.key_path = Path(self.temp.name) / "test-key"
        self.key_path.write_text("test-only-placeholder", encoding="ascii")
        self.key_path.chmod(0o600)
        self.config = {
            "live": False,
            "s1_mode": True,
            "chain_id": 8453,
            "live_host_id": "deploy-host",
            "rpc_endpoints": ["https://mainnet.base.org"],
            "live_endpoint_hosts": ["mainnet.base.org"],
            "key_path": str(self.key_path),
        }
        self.account = type("AccountStub", (), {"address": DEPLOY_ONLY_OWNER})()
        self.account_loader = patch("deploy_s1.Account.from_key", return_value=self.account)
        self.account_loader.start()

    def tearDown(self) -> None:
        self.account_loader.stop()
        self.temp.cleanup()

    def test_deploy_only_accepts_live_false_and_expected_local_signer(self) -> None:
        result = load_deploy_only_account(self.config, True, "deploy-host")
        self.assertIs(result, self.account)

    def test_deploy_only_requires_explicit_ack(self) -> None:
        with self.assertRaisesRegex(RuntimeError, "--user-ack-deploy"):
            load_deploy_only_account(self.config, False, "deploy-host")

    def test_deploy_only_rejects_wrong_host(self) -> None:
        with self.assertRaisesRegex(RuntimeError, "host identity"):
            load_deploy_only_account(self.config, True, "other-host")

    def test_deploy_only_requires_live_false(self) -> None:
        config = {**self.config, "live": True}
        with self.assertRaisesRegex(RuntimeError, "LIVE=false"):
            load_deploy_only_account(config, True, "deploy-host")

    def test_deploy_only_rejects_key_permissions_other_than_600(self) -> None:
        self.key_path.chmod(0o644)
        with self.assertRaisesRegex(RuntimeError, "mode 0600"):
            load_deploy_only_account(self.config, True, "deploy-host")

    def test_deploy_only_rejects_signer_address_mismatch(self) -> None:
        wrong_account = type("AccountStub", (), {"address": "0x0000000000000000000000000000000000000001"})()
        with patch("deploy_s1.Account.from_key", return_value=wrong_account):
            with self.assertRaisesRegex(RuntimeError, "signer does not match"):
                load_deploy_only_account(self.config, True, "deploy-host")

    def test_deploy_only_requires_exact_sha_pins(self) -> None:
        actual = {name: "a" * 64 for name in DEPLOY_PIN_NAMES}
        validate_required_pins(actual, actual.copy())
        with self.assertRaisesRegex(RuntimeError, "pin missing or does not match"):
            validate_required_pins(actual, {**actual, DEPLOY_PIN_NAMES[0]: ""})


if __name__ == "__main__":
    unittest.main()
