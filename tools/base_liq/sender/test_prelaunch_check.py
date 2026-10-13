#!/usr/bin/env python3
"""Unit tests for prelaunch_check.py using mock RPC responses."""
from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from eth_abi import encode
from eth_utils import to_checksum_address

from prelaunch_check import ARTIFACT_ROOT, PrelaunchChecker, ROOT, main
import prelaunch_check as prelaunch_module

DUMMY_CONTRACT = "0x1111111111111111111111111111111111111111"
DUMMY_HOT_WALLET = "0x2222222222222222222222222222222222222222"
SAMPLE_CONFIG = {
    "borrow_token_addresses": ["0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913"],
    "work_dir": "/tmp/dummy",
    "rpc_endpoints": ["https://base.drpc.org"],
    "smoke_rpc_budget_profile_id": "S1-SMOKE-EXEC-R5-20261013T1954Z",
    "smoke_rpc_budget_limit": 300,
    "live_endpoint_hosts": ["base.drpc.org"],
    "live_host_id": "TEST",
    "chain_id": 8453,
    "key_path": "~/base/secrets/live_key",
    "live_stop_file": "~/base/secrets/LIVE_STOP_BASE",
    "contract_address": DUMMY_CONTRACT,
    "morpho_address": "0xBBBBBbbBBb9cC5e90e3b3Af64bdAF62C37EEFFCb",
    "loan_token_addresses": ["0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913"],
    "loan_token_decimals_by_address": {"0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913": 6},
    "loan_token_usd_by_address": {"0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913": 1.0},
    "s0_ledger_path": "/tmp/s0.jsonl",
    "eth_usd": 2500.0,
    "eth_usd_feed_address": "0x71041dddad3595F9CEd3DcCFBe3D1F4b0a16Bb70",
    "eth_usd_feed_decimals": 8,
    "gas_limit": 1000000,
    "expected_l1_fee_wei": 0,
    "revert_probability": 0.5,
    "min_balance_wei": 0,
    "daily_gas_limit_usd": 4,
    "prefetch_interval_s": 0.5,
    "s1_mode": True,
    "live": False,
}


class PrelaunchCheckTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self.tmp.name)
        self.cfg_file = self.tmp_path / "config.json"
        config = dict(SAMPLE_CONFIG,
            smoke_rpc_budget_state=str(self.tmp_path / "r5-budget.json"),
            smoke_rpc_ledger_path=str(self.tmp_path / "r5-requests.jsonl"),
            smoke_rpc_raw_dir=str(self.tmp_path / "r5-raw"))
        self.cfg_file.write_text(json.dumps(config), encoding="utf-8")
        self.budget_file = self.tmp_path / "shared-budget.json"
        self.budget_file.write_text(json.dumps({"schema":1,"profile_id":"S1-SMOKE-EXEC-R5-20261013T1954Z",
            "limit":300,"used":0,
            "authorized_at":"2026-10-13T19:54:00Z","last_at_monotonic":0}), encoding="utf-8")

        contract_file = ROOT / "contracts" / "MorphoLiquidator.sol"
        self.source_sha = hashlib.sha256(contract_file.read_bytes()).hexdigest()
        artifact_file = ARTIFACT_ROOT / "MorphoLiquidator.sol" / "MorphoLiquidator.json"
        artifact = json.loads(artifact_file.read_text(encoding="utf-8"))
        self.creation_sha = hashlib.sha256(bytes.fromhex(artifact["bytecode"]["object"].removeprefix("0x"))).hexdigest()
        runtime = PrelaunchChecker.mask_immutable_references(
            artifact["deployedBytecode"]["object"], artifact["deployedBytecode"].get("immutableReferences", {}))
        self.runtime_sha = hashlib.sha256(bytes.fromhex(runtime)).hexdigest()

        self.checker = PrelaunchChecker(
            config_path=self.cfg_file,
            contract_address=DUMMY_CONTRACT,
            expected_source_sha=self.source_sha[:8],
            hot_wallet=DUMMY_HOT_WALLET,
            expected_creation_sha=self.creation_sha,
            expected_runtime_sha=self.runtime_sha,
            min_delay_s=0.0,
            budget_state_path=self.budget_file,
        )

    def tearDown(self):
        self.tmp.cleanup()

    def test_strip_cbor_metadata(self):
        # Sample trailing cbor length 0x0033 = 51 bytes = 102 chars, plus 2 bytes length = 53 bytes = 106 chars
        dummy_cbor = "a26469706673582212208ccba9b54020e599ee9ea17af810045fd3e211b84aad4f6fca27645401ccbfde64736f6c63430008180033"
        raw_code = "608060405234801561001057600080fd5b50" + dummy_cbor
        stripped = PrelaunchChecker.strip_cbor_metadata(raw_code)
        self.assertEqual(stripped, "608060405234801561001057600080fd5b50")

    def test_check_a_bytecode_pass(self):
        # Load local artifact deployedBytecode
        artifact_file = ARTIFACT_ROOT / "MorphoLiquidator.sol" / "MorphoLiquidator.json"
        artifact = json.loads(artifact_file.read_text(encoding="utf-8"))
        local_code = artifact["deployedBytecode"]["object"]

        with patch.object(self.checker, "rpc_call", return_value={"result": "0x" + local_code}):
            res = self.checker.check_a_bytecode()
            self.assertEqual(res["status"], "PASS")

    def test_check_a_bytecode_fail_sha_mismatch(self):
        checker_bad_sha = PrelaunchChecker(
            config_path=self.cfg_file,
            contract_address=DUMMY_CONTRACT,
            expected_source_sha="ffffffff",
            hot_wallet=DUMMY_HOT_WALLET,
            expected_creation_sha=self.creation_sha,
            expected_runtime_sha=self.runtime_sha,
            min_delay_s=0.0,
        )
        res = checker_bad_sha.check_a_bytecode()
        self.assertEqual(res["status"], "FAIL")
        self.assertIn("Contract source SHA-256 mismatch", res["reason"])

    def test_check_a_bytecode_missing_creation_or_runtime_pin_fails(self):
        checker = PrelaunchChecker(config_path=self.cfg_file, contract_address=DUMMY_CONTRACT,
            expected_source_sha=self.source_sha, hot_wallet=DUMMY_HOT_WALLET, min_delay_s=0.0)
        res = checker.check_a_bytecode()
        self.assertEqual(res["status"], "FAIL")
        self.assertIn("pins are required", res["reason"])

    def test_check_a_bytecode_fail_code_mismatch(self):
        with patch.object(self.checker, "rpc_call", return_value={"result": "0x6080604052"}):
            res = self.checker.check_a_bytecode()
            self.assertEqual(res["status"], "FAIL")
            self.assertIn("Stripped deployedBytecode does not match", res["reason"])

    def test_check_a_bytecode_fail_artifact_creation_pin_mismatch(self):
        fake_root = self.tmp_path / "repo"
        (fake_root / "contracts").mkdir(parents=True)
        (fake_root / "out" / "MorphoLiquidator.sol").mkdir(parents=True)
        source = ROOT / "contracts" / "MorphoLiquidator.sol"
        (fake_root / "contracts" / source.name).write_bytes(source.read_bytes())
        artifact_path = ARTIFACT_ROOT / "MorphoLiquidator.sol" / "MorphoLiquidator.json"
        artifact = json.loads(artifact_path.read_text(encoding="utf-8"))
        creation = list(artifact["bytecode"]["object"].removeprefix("0x"))
        creation[0] = "f" if creation[0] != "f" else "e"
        artifact["bytecode"]["object"] = "0x" + "".join(creation)
        (fake_root / "out" / "MorphoLiquidator.sol" / artifact_path.name).write_text(json.dumps(artifact))
        checker = PrelaunchChecker(config_path=self.cfg_file, contract_address=DUMMY_CONTRACT,
            expected_source_sha=self.source_sha, hot_wallet=DUMMY_HOT_WALLET,
            expected_creation_sha=self.creation_sha, expected_runtime_sha=self.runtime_sha, min_delay_s=0.0)
        with patch.object(prelaunch_module, "ROOT", fake_root), \
             patch.object(prelaunch_module, "ARTIFACT_ROOT", fake_root / "out"):
            res = checker.check_a_bytecode()
        self.assertEqual(res["status"], "FAIL")
        self.assertIn("Creation bytecode SHA-256 mismatch", res["reason"])

    def test_check_a_bytecode_pass_when_only_immutables_differ(self):
        artifact_file = ARTIFACT_ROOT / "MorphoLiquidator.sol" / "MorphoLiquidator.json"
        artifact = json.loads(artifact_file.read_text(encoding="utf-8"))
        deployed = artifact["deployedBytecode"]["object"].removeprefix("0x")
        refs = artifact["deployedBytecode"].get("immutableReferences", {})
        changed = list(deployed)
        first_ref = next(ref for group in refs.values() for ref in group)
        pos = int(first_ref["start"]) * 2
        changed[pos] = "f" if changed[pos] != "f" else "e"
        with patch.object(self.checker, "rpc_call", return_value={"result": "0x" + "".join(changed)}):
            res = self.checker.check_a_bytecode()
        self.assertEqual(res["status"], "PASS")

    def test_check_b_owner_pass(self):
        # Return owner address padded to 32 bytes
        padded_owner = "0x" + "0" * 24 + DUMMY_HOT_WALLET[2:].lower()
        with patch.object(self.checker, "rpc_call", return_value={"result": padded_owner}):
            res = self.checker.check_b_owner()
            self.assertEqual(res["status"], "PASS")
            self.assertEqual(res["owner"], to_checksum_address(DUMMY_HOT_WALLET))

    def test_check_b_owner_fail_mismatch(self):
        wrong_owner = "0x" + "0" * 24 + "3333333333333333333333333333333333333333"
        with patch.object(self.checker, "rpc_call", return_value={"result": wrong_owner}):
            res = self.checker.check_b_owner()
            self.assertEqual(res["status"], "FAIL")
            self.assertIn("owner() mismatch", res["reason"])

    def test_check_c_allowances_and_balances_pass(self):
        def mock_call(method, params):
            if method == "eth_call":
                # allowance or balanceOf: return 0
                return {"result": "0x" + "0" * 64}
            elif method == "eth_getBalance":
                return {"result": "0x100"}
            return {"result": "0x"}

        with patch.object(self.checker, "rpc_call", side_effect=mock_call):
            res = self.checker.check_c_allowances_and_balances()
            self.assertEqual(res["status"], "PASS")
            self.assertTrue(res["all_allowances_zero"])
            self.assertEqual(res["eth_balance_wei"], 256)

    def test_check_c_allowances_fail_nonzero(self):
        def mock_call(method, params):
            if method == "eth_call":
                data = params[0].get("data", "")
                if data.startswith("0xdd62ed3e"):
                    # allowance returned 1000
                    return {"result": "0x" + hex(1000)[2:].zfill(64)}
                return {"result": "0x" + "0" * 64}
            return {"result": "0x0"}

        with patch.object(self.checker, "rpc_call", side_effect=mock_call):
            res = self.checker.check_c_allowances_and_balances()
            self.assertEqual(res["status"], "FAIL")
            self.assertIn("Found non-zero allowances", res["reason"])

    def test_check_c_allowance_rpc_error_is_unknown_not_zero(self):
        with patch.object(self.checker, "rpc_call", return_value={"error": {"message": "unavailable"}}):
            res = self.checker.check_c_allowances_and_balances()
        self.assertEqual(res["status"], "FAIL")
        self.assertEqual(res["reason"], "allowance query is UNKNOWN")

    def test_check_c_empty_token_balance_is_unknown_not_zero(self):
        def mock_call(method, params):
            if method == "eth_call" and params[0].get("data", "").startswith("0x70a08231"):
                return {"result": "0x"}
            if method == "eth_call":
                return {"result": "0x" + "0" * 64}
            return {"result": "0x0"}
        with patch.object(self.checker, "rpc_call", side_effect=mock_call):
            res = self.checker.check_c_allowances_and_balances()
        self.assertEqual(res["status"], "FAIL")
        self.assertEqual(res["reason"], "token balance query is UNKNOWN")

    def test_rpc_budget_blocks_before_a_51st_request(self):
        checker = PrelaunchChecker(config_path=self.cfg_file, contract_address=DUMMY_CONTRACT,
            expected_source_sha=self.source_sha, hot_wallet=DUMMY_HOT_WALLET,
            rpc_url="https://base.drpc.org", min_delay_s=0.0, max_requests=300)
        checker.max_requests=0
        with patch.object(prelaunch_module.urllib.request, "urlopen") as urlopen:
            with self.assertRaisesRegex(RuntimeError, "budget exhausted"):
                checker.rpc_call("eth_chainId", [])
        urlopen.assert_not_called()
        self.assertEqual(checker.rpc_requests, 0)

    def test_rpc_budget_is_fixed_at_300(self):
        checker = PrelaunchChecker(config_path=self.cfg_file, contract_address=DUMMY_CONTRACT,
            expected_source_sha=self.source_sha, hot_wallet=DUMMY_HOT_WALLET, max_requests=300)
        self.assertEqual(checker.max_requests, 300)
        with self.assertRaisesRegex(ValueError,"authorized 300-request R5 profile"):
            PrelaunchChecker(config_path=self.cfg_file, contract_address=DUMMY_CONTRACT,
                expected_source_sha=self.source_sha, hot_wallet=DUMMY_HOT_WALLET, max_requests=301)

    def test_check_d_stop_file_pass(self):
        res = self.checker.check_d_stop_file()
        self.assertEqual(res["status"], "PASS")
        self.assertTrue(res.get("halted"))
        self.assertFalse(res.get("signed"))
        self.assertIn("LIVE_STOP_BASE", res.get("evidence", ""))

    def test_check_d_live_stop_file_absent_does_not_halt(self):
        import socket
        from sender import Sender
        with tempfile.TemporaryDirectory() as td:
            cfg = dict(SAMPLE_CONFIG)
            cfg.update({
                "work_dir": td,
                "live": True,
                "s1_mode": True,
                "chain_id": 8453,
                "live_host_id": socket.gethostname(),
                "live_endpoint_hosts": ["127.0.0.1"],
                "rpc_endpoints": ["https://127.0.0.1:8545"],
                "live_stop_file": str(Path(td) / "LIVE_STOP_BASE"),
            })
            sender = Sender(cfg, live_approval=True)
            # When stop file does not exist, check_stops does not raise (does not halt)
            sender.check_stops()

    def test_check_e_historical_simulation_skipped(self):
        with patch.object(self.checker, "rpc_call", return_value={"error": {"code": 3, "message": "execution reverted"}}):
            res = self.checker.check_e_historical_simulation()
            self.assertEqual(res["status"], "SKIPPED_ENDPOINT")
            self.assertIn("Public endpoint does not support", res["reason"])

    def test_check_e_historical_simulation_pass(self):
        with patch.object(self.checker, "rpc_call", return_value={"result": "0x00"}):
            res = self.checker.check_e_historical_simulation()
            self.assertEqual(res["status"], "PASS")

    def test_run_all_overall_pass(self):
        padded_owner = "0x" + "0" * 24 + DUMMY_HOT_WALLET[2:].lower()
        artifact_file = ARTIFACT_ROOT / "MorphoLiquidator.sol" / "MorphoLiquidator.json"
        artifact = json.loads(artifact_file.read_text(encoding="utf-8"))
        local_code = artifact["deployedBytecode"]["object"]

        def mock_rpc(method, params):
            if method == "eth_getCode":
                return {"result": "0x" + local_code}
            elif method == "eth_call":
                data = params[0].get("data", "")
                if data.startswith("0x8da5cb5b"):
                    return {"result": padded_owner}
                return {"result": "0x" + "0" * 64}
            elif method == "eth_getBalance":
                return {"result": "0x0"}
            return {"result": "0x"}

        with patch.object(self.checker, "rpc_call", side_effect=mock_rpc):
            results = self.checker.run_all()
            self.assertEqual(results["overall"], "PASS")
            self.assertTrue(results["overall_pass"])
            self.assertEqual(results["a_bytecode"]["status"], "PASS")
            self.assertEqual(results["b_owner"]["status"], "PASS")
            self.assertEqual(results["c_allowances_balances"]["status"], "PASS")
            self.assertEqual(results["d_stop_file"]["status"], "PASS")
            self.assertEqual(results["e_historical_simulation"]["status"], "PASS")

        with patch("sys.argv", ["prelaunch_check.py", "--config", str(self.cfg_file), "--contract", DUMMY_CONTRACT, "--expected-source-sha", self.source_sha[:8], "--expected-creation-sha", self.creation_sha, "--expected-runtime-sha", self.runtime_sha, "--hot-wallet", DUMMY_HOT_WALLET, "--budget-state", str(self.budget_file)]), \
             patch.object(PrelaunchChecker, "run_all", return_value=results):
            self.assertEqual(main(), 0)

    def test_run_all_overall_pass_with_skips(self):
        results = {
            "a_bytecode": {"status": "PASS"},
            "b_owner": {"status": "PASS"},
            "c_allowances_balances": {"status": "PASS"},
            "d_stop_file": {"status": "PASS"},
            "e_historical_simulation": {"status": "SKIPPED_ENDPOINT", "reason": "No archive node"},
        }
        with patch.object(self.checker, "check_a_bytecode", return_value=results["a_bytecode"]), \
             patch.object(self.checker, "check_b_owner", return_value=results["b_owner"]), \
             patch.object(self.checker, "check_c_allowances_and_balances", return_value=results["c_allowances_balances"]), \
             patch.object(self.checker, "check_d_stop_file", return_value=results["d_stop_file"]), \
             patch.object(self.checker, "check_e_historical_simulation", return_value=results["e_historical_simulation"]):
            res = self.checker.run_all()
            self.assertEqual(res["overall"], "PASS_WITH_SKIPS")
            self.assertFalse(res["overall_pass"])

        with patch("sys.argv", ["prelaunch_check.py", "--config", str(self.cfg_file), "--contract", DUMMY_CONTRACT, "--expected-source-sha", self.source_sha[:8], "--expected-creation-sha", self.creation_sha, "--expected-runtime-sha", self.runtime_sha, "--hot-wallet", DUMMY_HOT_WALLET, "--budget-state", str(self.budget_file)]), \
             patch.object(PrelaunchChecker, "run_all", return_value=res):
            self.assertEqual(main(), 2)

    def test_run_all_overall_fail(self):
        results = {
            "a_bytecode": {"status": "FAIL", "reason": "code mismatch"},
            "b_owner": {"status": "PASS"},
            "c_allowances_balances": {"status": "PASS"},
            "d_stop_file": {"status": "PASS"},
            "e_historical_simulation": {"status": "SKIPPED_ENDPOINT"},
        }
        with patch.object(self.checker, "check_a_bytecode", return_value=results["a_bytecode"]), \
             patch.object(self.checker, "check_b_owner", return_value=results["b_owner"]), \
             patch.object(self.checker, "check_c_allowances_and_balances", return_value=results["c_allowances_balances"]), \
             patch.object(self.checker, "check_d_stop_file", return_value=results["d_stop_file"]), \
             patch.object(self.checker, "check_e_historical_simulation", return_value=results["e_historical_simulation"]):
            res = self.checker.run_all()
            self.assertEqual(res["overall"], "FAIL")
            self.assertFalse(res["overall_pass"])

        with patch("sys.argv", ["prelaunch_check.py", "--config", str(self.cfg_file), "--contract", DUMMY_CONTRACT, "--expected-source-sha", self.source_sha[:8], "--expected-creation-sha", self.creation_sha, "--expected-runtime-sha", self.runtime_sha, "--hot-wallet", DUMMY_HOT_WALLET, "--budget-state", str(self.budget_file)]), \
             patch.object(PrelaunchChecker, "run_all", return_value=res):
            self.assertEqual(main(), 1)


if __name__ == "__main__":
    unittest.main()
