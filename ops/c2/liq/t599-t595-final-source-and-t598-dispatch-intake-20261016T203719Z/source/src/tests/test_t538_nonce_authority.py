from __future__ import annotations
import hashlib
import json
import os
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

import arb_runtime_adapter as runtime
import test_t518_native_loader_authority as fixtures


class NonceObservationRPC:
    def __init__(self, latest_nonce=320, pending_nonce=320):
        self.latest_nonce = latest_nonce
        self.pending_nonce = pending_nonce
        self.calls = []
        self.block_hash = "0x" + "ab" * 32
        self.head = {"number": "0x64", "hash": self.block_hash, "baseFeePerGas": "0x1"}
        self.owner_word = "0x" + f"{int(runtime.ac.EOA, 16):064x}"

    def call(self, method, params):
        self.calls.append((method, tuple(params)))
        if method == "eth_chainId":
            return hex(runtime.CHAIN_ID)
        if method == "eth_getTransactionCount":
            return hex(self.latest_nonce if params[1] == "latest" else self.pending_nonce)
        if method == "eth_getBalance":
            return hex(10**18)
        if method == "eth_getBlockByNumber":
            return self.head
        if method == "eth_getCode":
            return "0x"
        if method == "eth_call":
            return self.owner_word
        raise AssertionError(f"unexpected method: {method}")


class TestLock:
    held = True


def extension_rows(nonce=320, *, tx_hash="0x" + "c" * 64):
    rid = "t545-closed-attempt"
    fee = 10
    return [
        {"event": "reserve", "attempt_id": rid, "kind": "arb", "nonce": nonce,
         "max_cost_wei": 100, "utc_day": "2026-10-16", "registered_unix_ns": 1, "state": "reserved"},
        {"event": "signed", "attempt_id": rid, "nonce": nonce, "expected_tx_hash": tx_hash,
         "signed_tx_sha256": "5" * 64, "signed_tx_bytes": 1},
        {"event": "submit_started", "attempt_id": rid, "nonce": nonce,
         "expected_tx_hash": tx_hash, "started_unix_ns": 2},
        {"event": "submitted", "attempt_id": rid, "nonce": nonce,
         "signed_tx_sha256": "5" * 64, "tx_hash": tx_hash, "accepted_unix_ns": 3},
        {"event": "settled", "attempt_id": rid, "nonce": nonce, "tx_hash": tx_hash,
         "actual_fee_wei": fee, "gas_used": fee, "effective_gas_price_wei": 1,
         "net_profit_wei": 20, "status": 1, "reverted": False, "confirmations": 15,
         "receipt_binding": {"transaction_hash": tx_hash, "block_hash": "0x" + "7" * 64,
                             "block_number": 100, "receipt_sha256": "8" * 64, "status": 1,
                             "gas_used": fee, "effective_gas_price_wei": 1,
                             "actual_fee_wei": fee, "confirmations": 15}},
    ]


def extension_fixture(native=None, rows=()):
    with fixtures.offline_mapping():
        _, loaded_native, attempts = fixtures.load_adapter_state()
    native = native or loaded_native
    path = fixtures.unique_dir("t545-extension-") / "extension.jsonl"
    ledger = runtime.ArbExtensionLedger(path)
    ledger.initialize(config=SimpleNamespace(test_only_fixture=True), native_state=native,
                      attempts=attempts, lock=TestLock(), test_only_fixture=True)
    for event in rows:
        ledger.append(event, lock=TestLock())
    _, state = ledger.load(config=SimpleNamespace(), native_state=native, attempts=attempts,
                           rollback_cap_wei=runtime.ac.NATIVE_WEI.REVERT_DAY_CAP)
    state["source_ledger_sha256"] = native.source_sha256
    state["native_state"] = native
    state["_verified_progress_sha256"] = runtime._verified_extension_progress_sha256(state)
    return ledger, state, attempts


def fixture_intent():
    return SimpleNamespace(prepared_unix_ns=time.time_ns(), prepared_block=100,
                           prepared_block_hash="0x" + "ab" * 32,
                           producer_constructed_mono_ns=time.clock_gettime_ns(time.CLOCK_MONOTONIC),
                           producer_boot_id="T566-TEST-BOOT",
                           producer_clock_basis="T566_TEST:CLOCK_MONOTONIC")


class T538NativeNonceAuthorityTests(unittest.TestCase):
    def load_real_state(self):
        with fixtures.offline_mapping():
            _, state, _ = fixtures.load_adapter_state()
        return state

    def test_real_ledger_nonce_320_passes_even_with_stale_daily_proof(self):
        native = self.load_real_state()
        _, ext, _ = extension_fixture(native)
        self.assertEqual(native.next_nonce, 320)
        self.assertEqual(native.last_proof_day, "2026-10-15")
        self.assertEqual(native.proof_covered_through_nonce, 318)
        runtime.require_native_nonce_match(native, ext, 320, 320)

    def test_external_latest_pending_321_rejected_when_extension_is_still_320(self):
        native = self.load_real_state()
        _, ext, _ = extension_fixture(native)
        with self.assertRaises(runtime.GateFailure) as caught:
            runtime.require_native_nonce_match(native, ext, 321, 321)
        self.assertEqual(caught.exception.code, "NONCE_CHAIN_LEDGER_OR_ATTEMPT_MISMATCH")

    def test_one_fully_closed_extension_attempt_advances_exactly_one_nonce(self):
        native = self.load_real_state()
        _, ext, _ = extension_fixture(native, rows=extension_rows())
        self.assertEqual(native.next_nonce, 320)
        self.assertEqual(ext["next_nonce"], 321)
        runtime.require_native_nonce_match(native, ext, 321, 321)

    def test_native_raw_sha_change_with_identical_frozen_values_rejects_old_extension(self):
        native = self.load_real_state()
        ledger, _, attempts = extension_fixture(native)
        original = fixtures.LEDGER.read_bytes()
        changed_path = fixtures.unique_dir("t545-native-sha-change-") / "native-copy.jsonl"
        changed_raw = original[:-1] + b" \n"
        fixtures.write_exclusive(changed_path, changed_raw)
        self.assertNotEqual(hashlib.sha256(original).hexdigest(), hashlib.sha256(changed_raw).hexdigest())
        with fixtures.offline_mapping():
            _, changed_native, changed_attempts = runtime.verify_native_ledger(
                changed_path, expected_owner=runtime.ac.EOA,
                attempt_history_path=fixtures.CANDIDATE / "fixtures" / "synthetic" / "attempt-history-empty.json")
        self.assertEqual(changed_native.next_nonce, native.next_nonce)
        self.assertEqual(changed_native.cumulative_spent_wei, native.cumulative_spent_wei)
        self.assertEqual(changed_native.daily_spent_wei, native.daily_spent_wei)
        self.assertEqual(changed_attempts["sha256"], attempts["sha256"])
        with self.assertRaises(runtime.GateFailure) as caught:
            ledger.load(config=SimpleNamespace(), native_state=changed_native, attempts=changed_attempts,
                        rollback_cap_wei=runtime.ac.NATIVE_WEI.REVERT_DAY_CAP)
        self.assertEqual(caught.exception.code, "ARB_EXTENSION_IMPORT_BINDING_STALE")

    def test_pending_unknown_and_nonce_jump_do_not_advance_extension(self):
        native = self.load_real_state()
        reserve = {"event": "reserve", "attempt_id": "t545-pending", "kind": "arb", "nonce": 320,
                   "max_cost_wei": 100, "utc_day": "2026-10-16", "registered_unix_ns": 1, "state": "reserved"}
        _, pending, _ = extension_fixture(native, rows=(reserve,))
        self.assertEqual(pending["next_nonce"], 320)
        with self.assertRaises(runtime.GateFailure) as caught:
            runtime.require_native_nonce_match(native, pending, 320, 320)
        self.assertEqual(caught.exception.code, "ARB_LEDGER_PENDING_UNKNOWN_OR_STOPPED")
        unknown_rows = extension_rows()[:3] + [{"event": "unknown", "attempt_id": "t545-closed-attempt",
                                                "error_type": "SyntheticUnknown"}]
        _, unknown, _ = extension_fixture(native, rows=unknown_rows)
        self.assertEqual(unknown["next_nonce"], 320)
        with self.assertRaises(runtime.GateFailure) as unknown_error:
            runtime.require_native_nonce_match(native, unknown, 320, 320)
        self.assertEqual(unknown_error.exception.code, "ARB_LEDGER_PENDING_UNKNOWN_OR_STOPPED")
        aborted_rows = [extension_rows()[0], {"event": "aborted", "attempt_id": "t545-closed-attempt",
                                                "error_type": "SyntheticBeforeSubmit"}]
        _, aborted, _ = extension_fixture(native, rows=aborted_rows)
        self.assertEqual(aborted["next_nonce"], 320)
        with self.assertRaises(runtime.GateFailure) as aborted_error:
            runtime.require_native_nonce_match(native, aborted, 320, 320)
        self.assertEqual(aborted_error.exception.code, "ARB_LEDGER_PENDING_UNKNOWN_OR_STOPPED")
        with fixtures.offline_mapping():
            _, _, attempts = fixtures.load_adapter_state()
        path = fixtures.unique_dir("t545-extension-jump-") / "extension.jsonl"
        ledger = runtime.ArbExtensionLedger(path)
        ledger.initialize(config=SimpleNamespace(test_only_fixture=True), native_state=native,
                          attempts=attempts, lock=TestLock(), test_only_fixture=True)
        with self.assertRaises(runtime.GateFailure) as jumped:
            ledger.append({**reserve, "attempt_id": "t545-jump", "nonce": 321}, lock=TestLock())
            ledger.load(config=SimpleNamespace(), native_state=native, attempts=attempts,
                        rollback_cap_wei=runtime.ac.NATIVE_WEI.REVERT_DAY_CAP)
        self.assertEqual(jumped.exception.code, "ARB_EXTENSION_RESERVATION_INVALID")

    def test_submitted_and_settled_events_must_bind_signer_hash_and_receipt(self):
        native = self.load_real_state()
        bad_submit = extension_rows()
        bad_submit[3]["tx_hash"] = "0x" + "d" * 64
        with self.assertRaises(runtime.GateFailure) as submitted_error:
            extension_fixture(native, rows=bad_submit)
        self.assertEqual(submitted_error.exception.code, "ARB_EXTENSION_SUBMITTED_TRANSITION_INVALID")
        bad_receipt = extension_rows()
        bad_receipt[4]["receipt_binding"]["transaction_hash"] = "0x" + "e" * 64
        with self.assertRaises(runtime.GateFailure) as receipt_error:
            extension_fixture(native, rows=bad_receipt)
        self.assertEqual(receipt_error.exception.code, "ARB_EXTENSION_SETTLEMENT_RECEIPT_BINDING_INVALID")

    def test_latest_and_pending_must_be_equal(self):
        native = self.load_real_state()
        _, ext, _ = extension_fixture(native)
        with self.assertRaises(runtime.GateFailure) as caught:
            runtime.require_native_nonce_match(native, ext, 320, 321)
        self.assertEqual(caught.exception.code, "CHAIN_NONCE_LATEST_PENDING_MISMATCH")

    def test_missing_negative_or_ambiguous_nonce_values_rejected(self):
        native = self.load_real_state()
        _, ext, _ = extension_fixture(native)
        for latest, pending in ((None, 320), (-1, -1), (True, True), ("320", "320")):
            with self.subTest(latest=latest, pending=pending):
                with self.assertRaises(runtime.GateFailure) as caught:
                    runtime.require_native_nonce_match(native, ext, latest, pending)
                self.assertEqual(caught.exception.code, "CHAIN_NONCE_OBSERVATION_INVALID")

    def test_extension_nonce_or_attempt_use_cannot_override_native_authority(self):
        native = self.load_real_state()
        _, extension, _ = extension_fixture(native)
        wrong_extension = dict(extension)
        wrong_extension["next_nonce"] = 321
        with self.assertRaises(runtime.GateFailure) as caught:
            runtime.require_native_nonce_match(native, wrong_extension, 320, 320)
        self.assertEqual(caught.exception.code, "ARB_EXTENSION_NATIVE_ANCHOR_OR_PROGRESS_INVALID")
        used_extension = dict(extension)
        used_extension["native_state"] = SimpleNamespace(**native.__dict__)
        with self.assertRaises(runtime.GateFailure) as caught2:
            runtime.require_native_nonce_match(native, used_extension, 320, 320)
        self.assertEqual(caught2.exception.code, "ARB_EXTENSION_NATIVE_ANCHOR_OR_PROGRESS_INVALID")

    def test_pending_or_unknown_native_accounting_blocks_nonce_gate(self):
        native = self.load_real_state()
        _, ext, _ = extension_fixture(native)
        for bad in (SimpleNamespace(**{**native.__dict__, "unknown": True}),
                    SimpleNamespace(**{**native.__dict__, "pending": ({"reservation_id": "fixture"},)})):
            with self.subTest(unknown=bad.unknown, pending=bool(bad.pending)):
                with self.assertRaises(runtime.GateFailure) as caught:
                    runtime.require_native_nonce_match(bad, ext, 320, 320)
                self.assertEqual(caught.exception.code, "NATIVE_LEDGER_PENDING_UNKNOWN_OR_STOPPED")

    def test_read_snapshot_uses_one_existing_latest_pending_pair(self):
        native = self.load_real_state()
        _, ledger, _ = extension_fixture(native)
        rpc = NonceObservationRPC()
        config = SimpleNamespace(chain_id=runtime.CHAIN_ID, owner=runtime.ac.EOA,
                                 contract=runtime.ac.CONTRACT,
                                 runtime_sha256=hashlib.sha256(b"").hexdigest(), test_only_fixture=True)
        snapshot = runtime.read_snapshot(rpc, config, fixture_intent(), ledger, native,
                                         now_unix_ns=time.time_ns())
        self.assertEqual((snapshot.latest_nonce, snapshot.pending_nonce), (320, 320))
        nonce_calls = [call for call in rpc.calls if call[0] == "eth_getTransactionCount"]
        self.assertEqual(len(nonce_calls), 2)
        self.assertEqual([call[1][1] for call in nonce_calls], ["latest", "pending"])

    def test_read_snapshot_rejects_nonce_mismatch(self):
        native = self.load_real_state()
        _, ext, _ = extension_fixture(native)
        rpc = NonceObservationRPC(latest_nonce=321, pending_nonce=321)
        config = SimpleNamespace(chain_id=runtime.CHAIN_ID, owner=runtime.ac.EOA,
                                 contract=runtime.ac.CONTRACT,
                                 runtime_sha256=hashlib.sha256(b"").hexdigest(), test_only_fixture=True)
        with self.assertRaises(runtime.GateFailure) as caught:
            runtime.read_snapshot(rpc, config, fixture_intent(), ext, native,
                                  now_unix_ns=time.time_ns())
        self.assertEqual(caught.exception.code, "NONCE_CHAIN_LEDGER_OR_ATTEMPT_MISMATCH")

    def test_callsite_order_preserves_prelock_local_gate_and_locked_fresh_nonce(self):
        source = Path(runtime.__file__).read_text()
        self.assertNotIn("require_current_native_daily_proof", source)
        send = runtime.ArbCoordinator.send_once.__code__
        del send
        import inspect
        body = inspect.getsource(runtime.ArbCoordinator.send_once)
        prelock = body.index("require_native_accounting_ready(prelock_native_state)")
        lock = body.index("with WalletLock(")
        snapshot = body.index("read_snapshot(self.rpc, self.config, intent, state, native")
        self.assertLess(prelock, lock)
        self.assertLess(lock, snapshot)
        self.assertEqual(body.count("read_snapshot("), 1)


if __name__ == "__main__":
    unittest.main()
