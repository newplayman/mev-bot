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
    validate_required_pins,
)
from eth_utils import keccak


class DeploySelectorTests(unittest.TestCase):
    def test_morpho_getter_selector_matches_keccak_signature(self) -> None:
        self.assertEqual(MORPHO_SELECTOR, "0x" + keccak(text="morpho()")[:4].hex())
        self.assertEqual(MORPHO_SELECTOR, "0xd8fbc833")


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
