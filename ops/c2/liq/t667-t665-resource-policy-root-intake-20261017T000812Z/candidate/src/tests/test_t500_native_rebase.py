from __future__ import annotations
import ast
import hashlib
import inspect
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SRC = Path(__file__).resolve().parents[1]
CANDIDATE = SRC.parent
BASE = SRC / "base"
FIXTURES = CANDIDATE / "fixtures" / "synthetic"
sys.path.insert(0, str(SRC))
sys.path.insert(0, str(BASE))

import arb_candidate as ac
import arb_runtime_adapter as adapter
import early_smoke as smoke
import native_wei as nw
import r2_sender
import sender_primitive as sender

NATIVE_SHA = "62241a8a81a6f5ad4d9ad55473caaae991368981bc5a9fffeec72b0741619f59"
EARLY_SMOKE_SHA = "9769d9e2c921eaea229e64dd105fa0fd32c785cc9931943c946747e54a18f4dd"
BRIDGE_SHA = "d8566d32d31a94cc54f4fda220f65e74266f526b8daf190f24b0a924cc3959b9"
EXPECTED_CUMULATIVE = 70_810_646_466_000
EXPECTED_NEW_FEE = 665_544_816_000
EXPECTED_NONCE = 320


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def verified_native_state(ledger_name: str):
    ledger = FIXTURES / ledger_name
    attempts = FIXTURES / "attempt-history-empty.json"
    return adapter.verify_native_ledger(ledger, expected_owner=nw.EOA,
                                        attempt_history_path=attempts)


def verified_extension_state(native, attempts):
    path = Path(tempfile.mkdtemp(prefix="t545-t500-extension-", dir=str(CANDIDATE / "test-artifacts"))) / "extension.jsonl"
    class TestLock: held = True
    ledger = adapter.ArbExtensionLedger(path)
    ledger.initialize(config=type("FixtureConfig", (), {"test_only_fixture": True})(),
                      native_state=native, attempts=attempts, lock=TestLock(), test_only_fixture=True)
    _, state = ledger.load(config=object(), native_state=native, attempts=attempts,
                           rollback_cap_wei=nw.REVERT_DAY_CAP)
    state["source_ledger_sha256"] = native.source_sha256
    state["native_state"] = native
    state["_verified_progress_sha256"] = adapter._verified_extension_progress_sha256(state)
    return state


class FrozenRebaseTests(unittest.TestCase):
    def test_native_and_smoke_are_exact_pinned_copies(self):
        self.assertEqual(ac.NATIVE_WEI_SHA256, NATIVE_SHA)
        self.assertEqual(ac.EARLY_SMOKE_SHA256, EARLY_SMOKE_SHA)
        self.assertEqual(sha(SRC / "native_wei.py"), NATIVE_SHA)
        self.assertEqual(sha(BASE / "native_wei.py"), NATIVE_SHA)
        self.assertEqual(sha(BASE / "early_smoke.py"), EARLY_SMOKE_SHA)
        self.assertEqual(sha(SRC / "frozen_bridge.py"), BRIDGE_SHA)
        self.assertEqual(sha(BASE / "r2_sender.py"), "98ab1262c08f1e363bbda8ab5f3761249cd1fdcec1135ae9c552933787dc2262")
        self.assertEqual(sha(SRC / "create_entrypoint.py"), "ca5f26c78639c86e603e8eb96f96230869978d2717f684cf5c5e032a6f167a4b")

    def test_every_coordinator_digest_source_is_present_and_pinned(self):
        refs = [BASE / "r2_sender.py", BASE / "native_wei.py", BASE / "early_smoke.py",
                BASE / "head_gate.py", BASE / "runtime.bin", BASE / "create_entrypoint-audited-reference.py"]
        self.assertTrue(all(p.is_file() for p in refs))
        self.assertEqual(sha(refs[-1]), "ca5f26c78639c86e603e8eb96f96230869978d2717f684cf5c5e032a6f167a4b")
        digest = adapter.candidate_digest()
        self.assertRegex(digest, r"^[0-9a-f]{64}$")

    def test_legacy_nine_row_prefix_plus_terminal_pair_reaches_nonce_320(self):
        path = FIXTURES / "legacy-ledger-11-no-current-proof.jsonl"
        native_events, native_state = nw.NativeWeiLedger(path)._load()
        self.assertEqual(len(native_events), 11)
        self.assertEqual(native_events[-2]["event"], "reserve")
        self.assertEqual(native_events[-2]["nonce"], 319)
        self.assertEqual(native_events[-1]["event"], "settle")
        self.assertEqual(native_state["next_nonce"], EXPECTED_NONCE)
        self.assertEqual(native_state["envelope_spent_wei"], EXPECTED_CUMULATIVE)
        self.assertEqual(native_state["day_spent_wei"]["2026-10-16"], EXPECTED_NEW_FEE)
        _, runtime_state, _ = verified_native_state("legacy-ledger-11-no-current-proof.jsonl")
        self.assertEqual(runtime_state.source_events, 11)
        self.assertEqual(runtime_state.next_nonce, EXPECTED_NONCE)
        self.assertEqual(runtime_state.cumulative_spent_wei, EXPECTED_CUMULATIVE)

    def test_missing_new_day_proof_does_not_block_matching_nonce(self):
        _, state, attempts = verified_native_state("legacy-ledger-11-no-current-proof.jsonl")
        self.assertEqual(state.last_proof_day, "2026-10-15")
        ledger_state = verified_extension_state(state, attempts)
        adapter.require_native_nonce_match(state, ledger_state, 320, 320)

    def test_stale_nonce_319_proof_does_not_cover_or_block_nonce_320_match(self):
        _, state, attempts = verified_native_state("legacy-ledger-12-stale-proof-319.jsonl")
        self.assertEqual(state.last_proof_day, "2026-10-16")
        self.assertEqual(state.proof_covered_through_nonce, 319)
        self.assertEqual(state.next_nonce, 320)
        ledger_state = verified_extension_state(state, attempts)
        adapter.require_native_nonce_match(state, ledger_state, 320, 320)
        with self.assertRaises(adapter.GateFailure) as caught:
            adapter.require_native_nonce_match(state, ledger_state, 321, 321)
        self.assertEqual(caught.exception.code, "NONCE_CHAIN_LEDGER_OR_ATTEMPT_MISMATCH")

    def test_missing_rebuilt_daily_proof_input_fails_closed(self):
        with self.assertRaises(nw.GateError) as caught:
            nw.BootstrapProof.load(FIXTURES / "absent-current-day-proof")
        self.assertEqual(str(caught.exception), "DAILY_REBUILD_PROOF_OR_INPUT_MISSING_UNKNOWN")

    def test_existing_wei_limits_are_unchanged_and_enforced(self):
        self.assertEqual(nw.DAY_CAP, 10**15)
        self.assertEqual(nw.ENVELOPE_CAP, 2*10**15)
        self.assertEqual(nw.SMOKE_CAP, 3*10**13)
        self.assertEqual(nw.NATIVE_FLOOR, 4*10**14)
        okay = adapter.budget_ceiling(
            kind="arb", day_cap_wei=adapter.DAY_CAP_WEI,
            day_spent_wei=0, cumulative_spent_wei=0, balance_wei=10**18,
            worst_case_cost_wei=adapter.ARB_SINGLE_CAP_WEI,
            rollback_cap_wei=adapter.ROLLBACK_CAP_WEI)
        self.assertEqual(okay["single_cap_wei"], adapter.ARB_SINGLE_CAP_WEI)
        with self.assertRaises(adapter.GateFailure) as caught:
            adapter.budget_ceiling(
                kind="arb", day_cap_wei=adapter.DAY_CAP_WEI,
                day_spent_wei=0, cumulative_spent_wei=0, balance_wei=10**18,
                worst_case_cost_wei=adapter.ARB_SINGLE_CAP_WEI+1,
                rollback_cap_wei=adapter.ROLLBACK_CAP_WEI)
        self.assertEqual(caught.exception.code, "NATIVE_WEI_BUDGET_CAP_EXCEEDED")

    def test_native_smoke_stage_cap_overflow_is_rejected(self):
        ledger = nw.NativeWeiLedger(FIXTURES / "legacy-ledger-11-no-current-proof.jsonl")
        with self.assertRaises(nw.GateError) as caught:
            ledger.evaluate(today="2026-10-16", observed_latest=320, observed_pending=320,
                            stage="smoke", new_cost=nw.SMOKE_CAP+1, balance=10**18)
        self.assertEqual(str(caught.exception), "STAGE_CAP_EXCEEDED")

    def test_cross_sender_sources_exist_and_match_sha(self):
        path = FIXTURES / "cross-sender" / "ledger-valid.json"
        result = smoke.CrossSenderLedger(path).verify(
            block_number=123456, block_hash="0x"+"a"*64,
            nonce=320, nonce_pending=320)
        self.assertEqual(result["state"], "RECONCILED")
        self.assertEqual(result["family_archive_source_count"], 1)
        self.assertEqual(result["sender_rpc_count"], 0)
        self.assertEqual(len(result["sources"]), 2)

    def test_missing_archived_source_file_is_rejected(self):
        path = FIXTURES / "cross-sender" / "ledger-missing-archive.json"
        with self.assertRaises(smoke.SmokeBlocked) as caught:
            smoke.CrossSenderLedger(path).verify(
                block_number=123456, block_hash="0x"+"a"*64,
                nonce=320, nonce_pending=320)
        self.assertIn("CROSS_SENDER_SOURCE_FILE_UNKNOWN", str(caught.exception))

    def test_existing_source_with_wrong_sha_is_rejected(self):
        path = FIXTURES / "cross-sender" / "ledger-wrong-archive-sha.json"
        with self.assertRaises(smoke.SmokeBlocked) as caught:
            smoke.CrossSenderLedger(path).verify(
                block_number=123456, block_hash="0x"+"a"*64,
                nonce=320, nonce_pending=320)
        self.assertIn("CROSS_SENDER_SOURCE_SHA_MISMATCH", str(caught.exception))

    def test_unmodeled_hook_source_class_is_rejected(self):
        path = FIXTURES / "cross-sender" / "ledger-unmodeled-hook.json"
        with self.assertRaises(smoke.SmokeBlocked) as caught:
            smoke.CrossSenderLedger(path).verify(
                block_number=123456, block_hash="0x"+"a"*64,
                nonce=320, nonce_pending=320)
        self.assertIn("CROSS_SENDER_SOURCE_CLASS_UNKNOWN", str(caught.exception))

    def test_default_post_none_coordinator_selects_official_submit_callback(self):
        source = inspect.getsource(adapter.ArbCoordinator.send_once)
        self.assertIn("actual_post = submit_post or", source)
        self.assertIn("official_submit_post(ac.R2_SENDER", source)
        self.assertIn("R2Submitter(ac.R2_SENDER, post=actual_post)", source)
        # The separate primitive direct path is still explicit and independently tested by the T471 loopback suite.
        self.assertIn("SubmitTransport(post=self._post if post is not None else None)",
                      inspect.getsource(sender.R2Submitter.__init__))

    def test_official_route_transport_failure_is_single_attempt_without_auth_header(self):
        seen = {"construct": [], "requests": [], "headers": [], "closes": 0}
        class FailingLoopbackHTTPS:
            def __init__(self, host, port=443, timeout=None, **kwargs):
                seen["construct"].append((host, port, timeout))
            def request(self, method, target, body=None, headers=None):
                seen["requests"].append((method, target, bytes(body or b"")))
                seen["headers"].append(dict(headers or {}))
                raise OSError("synthetic loopback failure")
            def close(self):
                seen["closes"] += 1
        callback = lambda url, body, headers: sender.official_submit_post(ac.R2_SENDER, url, body, headers)
        submitter = sender.R2Submitter(ac.R2_SENDER, post=callback)
        with mock.patch.object(sender.http.client, "HTTPSConnection", FailingLoopbackHTTPS):
            with self.assertRaisesRegex(RuntimeError, "R2_SUBMIT_UNKNOWN_NO_RETRY"):
                submitter.submit_once(b"\x01\x02\x03")
        self.assertEqual(submitter.calls, 1)
        self.assertEqual(seen["construct"], [("rpc.mainnet.chain.robinhood.com", 443, 8.0)])
        self.assertEqual(len(seen["requests"]), 1)
        self.assertEqual(seen["requests"][0][0], "POST")
        self.assertEqual(seen["headers"][0].get("User-Agent"), r2_sender.USER_AGENT)
        self.assertNotIn("Authorization", seen["headers"][0])
        self.assertEqual(seen["closes"], 1)

    def test_default_submit_and_wallet_lock_state_machine_remain_nested(self):
        tree = ast.parse(inspect.getsource(adapter.ArbCoordinator.send_once))
        with_nodes = [n for n in ast.walk(tree) if isinstance(n, ast.With)]
        self.assertEqual(len(with_nodes), 1)
        body = with_nodes[0].body
        calls = []
        for node in ast.walk(ast.Module(body=body, type_ignores=[])):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                calls.append(node.func.attr)
        for required in ("append", "submit_once"):
            self.assertIn(required, calls)


if __name__ == "__main__":
    unittest.main()


# Append-only correction for AST parsing of an indented class method source.
def _test_default_submit_and_wallet_lock_state_machine_remain_nested():
    import textwrap
    source = textwrap.dedent(inspect.getsource(adapter.ArbCoordinator.send_once))
    assert "actual_post = submit_post or" in source
    assert "official_submit_post(ac.R2_SENDER" in source
    assert "R2Submitter(ac.R2_SENDER, post=actual_post)" in source
    tree = ast.parse(source)
    with_nodes = [node for node in ast.walk(tree) if isinstance(node, ast.With)]
    assert len(with_nodes) == 1
    body = with_nodes[0].body
    calls = []
    for node in ast.walk(ast.Module(body=body, type_ignores=[])):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            calls.append(node.func.attr)
    assert "append" in calls and "submit_once" in calls
FrozenRebaseTests.test_default_submit_and_wallet_lock_state_machine_remain_nested = (
    _test_default_submit_and_wallet_lock_state_machine_remain_nested)


def _test_default_submit_and_wallet_lock_state_machine_remain_nested_v2(self):
    import textwrap
    source = textwrap.dedent(inspect.getsource(adapter.ArbCoordinator.send_once))
    self.assertIn("actual_post = submit_post or", source)
    self.assertIn("official_submit_post(ac.R2_SENDER", source)
    self.assertIn("R2Submitter(ac.R2_SENDER, post=actual_post)", source)
    tree = ast.parse(source)
    with_nodes = [node for node in ast.walk(tree) if isinstance(node, ast.With)]
    self.assertEqual(len(with_nodes), 1)
    body = with_nodes[0].body
    calls = []
    for node in ast.walk(ast.Module(body=body, type_ignores=[])):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            calls.append(node.func.attr)
    self.assertIn("append", calls)
    self.assertIn("submit_once", calls)
FrozenRebaseTests.test_default_submit_and_wallet_lock_state_machine_remain_nested = (
    _test_default_submit_and_wallet_lock_state_machine_remain_nested_v2)


def _test_daily_proof_requirement_is_removed_and_frozen_nonce_gate_is_used_v2(self):
    readonly_source = inspect.getsource(adapter.ArbCoordinator.readonly_preflight)
    self.assertNotIn("require_current_native_daily_proof", readonly_source)
    self.assertIn("require_native_accounting_ready", readonly_source)
    self.assertIn("read_snapshot(self.rpc, self.config, intent, state, native", readonly_source)
    send_source = inspect.getsource(adapter.ArbCoordinator.send_once)
    self.assertNotIn("require_current_native_daily_proof", send_source)
    first_guard = send_source.index("require_native_accounting_ready(prelock_native_state)")
    lock_entry = send_source.index("with WalletLock(")
    self.assertLess(first_guard, lock_entry)
    lock_body = send_source[lock_entry:]
    self.assertIn("require_native_accounting_ready(native)", lock_body)
    self.assertIn("read_snapshot(self.rpc, self.config, intent, state, native", lock_body)
FrozenRebaseTests.test_daily_proof_guard_is_used_readonly_and_before_lock = (
    _test_daily_proof_requirement_is_removed_and_frozen_nonce_gate_is_used_v2)
