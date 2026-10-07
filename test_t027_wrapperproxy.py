#!/usr/bin/env python3
"""
Unit and Regression Test Suite for T027 Wrapper Proxy Provenance Audit.

Tests strictly enforce:
- Safe sourcepaths (rejection of directory traversal).
- Proxy-only classification and implementationUNKNOWN / sourceinterfaceunknown assignment.
- Absent implementation handling.
- Changed source with inverted verdicts (testing dynamic conclusion assembly).
- Broken metadata tolerance and degradation reporting.
- Signature / third-party claims classified as unverified claims (not pinned state proofs).
- Actual JSON foreground execution against supplied production artifacts.

RULE ENFORCEMENT:
- Retains fixtures using tempfile.mkdtemp without deleting any files (no unlink/rmtree/remove/rm).
"""

import os
import sys
import json
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from tools.chain_census.t027_wrapperproxy import (
    sanitize_relative_path,
    safe_extract_sources,
    parse_source_inheritance_and_slots,
    audit_token_native_payout,
    audit_wrapper_proxy,
    derive_eip1967_slot,
)


class TestT027WrapperProxy(unittest.TestCase):
    def setUp(self):
        # Retain fixtures with mkdtemp under TMPDIR without cleanup
        tmp_dir = os.environ.get("TMPDIR", "/tmp")
        self.test_work_dir = Path(tempfile.mkdtemp(prefix="t027_test_run_", dir=tmp_dir))
        self.real_response = Path(
            "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T027_wrapper_source/response.json"
        )
        self.real_fetch_status = Path(
            "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T027_wrapper_source/fetch_status.json"
        )

    def test_safe_sourcepaths_defense(self):
        """Validates bounded path containment and rejection of path traversal."""
        safe_base = self.test_work_dir / "safe_sources"
        safe_base.mkdir(parents=True, exist_ok=True)

        # 1. Normal safe path
        p1 = sanitize_relative_path("contracts/Token.sol", safe_base)
        self.assertEqual(p1, (safe_base / "contracts/Token.sol").resolve())

        # 2. Leading slash normalized
        p2 = sanitize_relative_path("/contracts/Token.sol", safe_base)
        self.assertEqual(p2, (safe_base / "contracts/Token.sol").resolve())

        # 3. Traversal attack: ../../outside.txt must raise ValueError
        with self.assertRaises(ValueError) as ctx:
            sanitize_relative_path("../../outside.txt", safe_base)
        self.assertIn("Path traversal detected", str(ctx.exception))

        # 4. Traversal attack with nested tricks
        with self.assertRaises(ValueError) as ctx2:
            sanitize_relative_path("contracts/../../../../etc/passwd", safe_base)
        self.assertIn("Path traversal detected", str(ctx2.exception))

    def test_proxy_only_audit_classification(self):
        """Validates proxy-only detection when sources only implement ERC1967 proxy."""
        sources = {
            "contracts/MyProxy.sol": {
                "content": """
                contract TransparentUpgradeableProxy is ERC1967Proxy {
                    bytes32 internal constant _IMPLEMENTATION_SLOT = 0x360894a13ba1a3210667c828492db98dca3e2076cc3735a920a3ca505d382bbc;
                    function _fallback() internal virtual {
                        if (msg.sender == _admin()) {
                            revert("TransparentUpgradeableProxy: admin cannot fallback to proxy target");
                        }
                    }
                }
                """
            }
        }
        abi = [
            {"type": "fallback", "stateMutability": "payable"},
            {"type": "receive", "stateMutability": "payable"},
        ]

        payout = audit_token_native_payout(sources, abi)
        self.assertFalse(payout["has_native_payout_defined"])
        self.assertEqual(payout["deposit_definition_count"], 0)
        self.assertEqual(payout["withdraw_definition_count"], 0)

        inheritance = parse_source_inheritance_and_slots(sources)
        self.assertIn("_IMPLEMENTATION_SLOT", inheritance["slots_found"])
        self.assertEqual(len(inheritance["admin_guards"]), 1)

    def test_absent_impl_handling(self):
        """Validates audit handling when implementation resolution is completely absent."""
        mock_response = {
            "address": "0x0bd7d308f8e1639fab988df18a8011f41eacad73",
            "chainId": 4663,
            "runtimeMatch": "exact_match",
            "compilation": {"name": "TransparentUpgradeableProxy"},
            "sources": {
                "contracts/Proxy.sol": {
                    "content": "contract TransparentUpgradeableProxy { bytes32 internal constant _IMPLEMENTATION_SLOT = 0x360894a13ba1a3210667c828492db98dca3e2076cc3735a920a3ca505d382bbc; }"
                }
            },
            "abi": [],
            "proxyResolution": {"isProxy": True, "implementations": []},  # Absent implementation
        }
        mock_fetch = {"status": 200, "address": "0x0bd7d308f8e1639fab988df18a8011f41eacad73"}

        resp_file = self.test_work_dir / "absent_resp.json"
        fetch_file = self.test_work_dir / "absent_fetch.json"
        out_dir = self.test_work_dir / "absent_out"

        resp_file.write_text(json.dumps(mock_response), encoding="utf-8")
        fetch_file.write_text(json.dumps(mock_fetch), encoding="utf-8")

        summary = audit_wrapper_proxy(resp_file, fetch_file, out_dir)

        self.assertTrue(summary["verdict_tokens"]["proxy_only"])
        self.assertEqual(summary["verdict_tokens"]["implementation_status"], "implementationUNKNOWN")
        self.assertEqual(summary["verdict_tokens"]["source_interface_status"], "sourceinterfaceunknown")
        self.assertFalse(summary["verdict_tokens"]["thirdparty_claim_present"])
        self.assertIsNone(summary["verdict_tokens"]["thirdparty_claim_address"])
        self.assertIn("No thirdparty proxyResolution claims present", summary["dynamically_assembled_verdicts"]["thirdparty_claim_assessment"])

    def test_changed_source_inverts_verdict(self):
        """
        Validates Rule 1: verdicts are dynamically assembled from variables,
        not statically hardcoded strings. If source contains real deposit/withdraw,
        verdict must invert accordingly.
        """
        mock_response_with_weth = {
            "address": "0x0bd7d308f8e1639fab988df18a8011f41eacad73",
            "chainId": 4663,
            "runtimeMatch": "exact_match",
            "compilation": {"name": "WETH9"},
            "sources": {
                "contracts/WETH9.sol": {
                    "content": """
                    contract WETH9 {
                        function deposit() public payable { }
                        function withdraw(uint wad) public { }
                    }
                    """
                }
            },
            "abi": [
                {"name": "deposit", "type": "function"},
                {"name": "withdraw", "type": "function"},
            ],
            "proxyResolution": {},
        }
        mock_fetch = {"status": 200, "address": "0x0bd7d308f8e1639fab988df18a8011f41eacad73"}

        resp_file = self.test_work_dir / "weth_resp.json"
        fetch_file = self.test_work_dir / "weth_fetch.json"
        out_dir = self.test_work_dir / "weth_out"

        resp_file.write_text(json.dumps(mock_response_with_weth), encoding="utf-8")
        fetch_file.write_text(json.dumps(mock_fetch), encoding="utf-8")

        summary = audit_wrapper_proxy(resp_file, fetch_file, out_dir)

        # Must flip dynamically
        self.assertFalse(summary["verdict_tokens"]["proxy_only"])
        self.assertTrue(summary["verdict_tokens"]["has_native_payout"])
        self.assertEqual(summary["verdict_tokens"]["implementation_status"], "implementationDEFINED")
        self.assertEqual(summary["verdict_tokens"]["source_interface_status"], "sourceinterfaceDEFINED")
        self.assertIn("defines non-proxy logic", summary["dynamically_assembled_verdicts"]["contract_classification"])

    def test_broken_metadata_handling(self):
        """Validates graceful degradation when metadata fields are missing or corrupted."""
        mock_broken_response = {
            # Missing address, compilation, abi, sources empty
            "sources": {},
        }
        mock_fetch = {"status": 200}

        resp_file = self.test_work_dir / "broken_resp.json"
        fetch_file = self.test_work_dir / "broken_fetch.json"
        out_dir = self.test_work_dir / "broken_out"

        resp_file.write_text(json.dumps(mock_broken_response), encoding="utf-8")
        fetch_file.write_text(json.dumps(mock_fetch), encoding="utf-8")

        summary = audit_wrapper_proxy(resp_file, fetch_file, out_dir)

        # Must record degenerate sources metric (n=0 < 1)
        self.assertTrue(summary["degeneracy_report"]["source_extraction_metric"]["is_degenerate"])
        self.assertEqual(summary["degeneracy_report"]["source_extraction_metric"]["status"], "DEGENERATE")
        self.assertEqual(summary["source_extraction"]["total_files"], 0)

    def test_signature_claim_unknown_and_not_pinned(self):
        """Validates that third-party proxy resolution is marked as an unpinned claim with no historical continuity."""
        mock_response = {
            "address": "0x0bd7d308f8e1639fab988df18a8011f41eacad73",
            "chainId": 4663,
            "compilation": {"name": "TransparentUpgradeableProxy"},
            "sources": {
                "contracts/Proxy.sol": {
                    "content": "contract TransparentUpgradeableProxy { bytes32 internal constant _IMPLEMENTATION_SLOT = 0x360894a13ba1a3210667c828492db98dca3e2076cc3735a920a3ca505d382bbc; }"
                }
            },
            "abi": [],
            "proxyResolution": {
                "isProxy": True,
                "proxyType": "EIP1967Proxy",
                "implementations": [{"address": "0xC6B81b429797E0f555440b70cD99e032D7AE947e", "name": "aeWETH"}],
            },
        }
        mock_fetch = {"status": 200, "address": "0x0bd7d308f8e1639fab988df18a8011f41eacad73"}

        resp_file = self.test_work_dir / "claim_resp.json"
        fetch_file = self.test_work_dir / "claim_fetch.json"
        out_dir = self.test_work_dir / "claim_out"

        resp_file.write_text(json.dumps(mock_response), encoding="utf-8")
        fetch_file.write_text(json.dumps(mock_fetch), encoding="utf-8")

        summary = audit_wrapper_proxy(resp_file, fetch_file, out_dir)

        tokens = summary["verdict_tokens"]
        self.assertTrue(tokens["thirdparty_claim_present"])
        self.assertEqual(tokens["thirdparty_claim_address"], "0xC6B81b429797E0f555440b70cD99e032D7AE947e")
        self.assertFalse(tokens["thirdparty_has_historical_n_continuity"])
        self.assertFalse(tokens["thirdparty_is_pinned_state_proof"])
        self.assertIn("CANNOT be treated as pinned state proof", summary["dynamically_assembled_verdicts"]["thirdparty_claim_assessment"])

    def test_actual_json_foreground_e2e(self):
        """End-to-end execution against actual production evidence artifacts."""
        self.assertTrue(self.real_response.is_file(), f"Missing {self.real_response}")
        self.assertTrue(self.real_fetch_status.is_file(), f"Missing {self.real_fetch_status}")

        out_dir = self.test_work_dir / "e2e_prod_out"
        summary = audit_wrapper_proxy(self.real_response, self.real_fetch_status, out_dir)

        # 1. Integrity
        self.assertEqual(summary["artifact_integrity"]["response_bytes"], 208115)
        self.assertEqual(summary["artifact_integrity"]["fetch_status_bytes"], 287)
        self.assertEqual(summary["target"]["address"], "0x0Bd7D308f8E1639FAb988df18A8011f41EAcAD73")
        self.assertEqual(summary["target"]["chain_id"], 4663)

        # 2. Source extraction
        self.assertEqual(summary["source_extraction"]["total_files"], 9)
        self.assertGreater(summary["source_extraction"]["total_bytes"], 30000)
        self.assertTrue((out_dir / "extracted_sources").is_dir())

        # 3. Slot derivation math checks
        derivations = summary["inheritance_and_slots"]["slot_derivations"]
        for sname in ["_IMPLEMENTATION_SLOT", "_ADMIN_SLOT", "_BEACON_SLOT", "_ROLLBACK_SLOT"]:
            self.assertIn(sname, derivations)
            self.assertEqual(derivations[sname]["numeric_difference"], 0)
            self.assertTrue(derivations[sname]["matches_eip1967"])

        # 4. Proxy-only and missing native payout assertions
        self.assertTrue(summary["verdict_tokens"]["proxy_only"])
        self.assertEqual(summary["verdict_tokens"]["implementation_status"], "implementationUNKNOWN")
        self.assertEqual(summary["verdict_tokens"]["source_interface_status"], "sourceinterfaceunknown")
        self.assertEqual(summary["verdict_tokens"]["deposit_defined_count"], 0)
        self.assertEqual(summary["verdict_tokens"]["withdraw_defined_count"], 0)
        self.assertFalse(summary["verdict_tokens"]["has_native_payout"])

        # 5. Rejected cash attribution and unpinned claim
        self.assertFalse(summary["verdict_tokens"]["assumed_weth9_behavior"])
        self.assertFalse(summary["verdict_tokens"]["cash_attribution_from_erc20_zero_burn"])
        self.assertFalse(summary["verdict_tokens"]["thirdparty_is_pinned_state_proof"])

        # 6. Degeneracy check
        self.assertFalse(summary["degeneracy_report"]["source_extraction_metric"]["is_degenerate"])
        self.assertTrue(summary["degeneracy_report"]["historical_storage_metric"]["is_degenerate"])
        self.assertEqual(summary["degeneracy_report"]["historical_storage_metric"]["sample_size_n"], 0)

        # 7. Followup plan check
        self.assertEqual(summary["followup_plan"]["operation"], "eth_getStorageAt")
        self.assertFalse(summary["followup_plan"]["execution_rules"]["real_rpc_worker"])
        self.assertFalse(summary["followup_plan"]["execution_rules"]["wallet_keys_access"])
        self.assertFalse(summary["followup_plan"]["provability_limits"]["prior_n_decimals_proves_historic_impl"])


if __name__ == "__main__":
    unittest.main()
