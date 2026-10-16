from __future__ import annotations

import copy
import hashlib
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import arb_runtime_adapter as runtime
import frozen_bridge as bridge
import r7_batch
from eth_utils import to_checksum_address

CANDIDATE = Path(__file__).resolve().parents[2]
T566_ROOT = CANDIDATE.parent
T551 = T566_ROOT / "references" / "t551" / "samples" / "T551-writer-offline-records.jsonl"
TEST_ARTIFACTS = CANDIDATE / "test-artifacts"


def write_exclusive(path: Path, raw: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as stream:
        stream.write(raw)
        stream.flush()
        os.fsync(stream.fileno())


def t551_rows():
    raw = T551.read_bytes()
    return raw, [(json.loads(line), line + b"\n") for line in raw.splitlines() if line]


def t551_config(row: dict) -> SimpleNamespace:
    pools = tuple(to_checksum_address(leg["pool"]) for leg in row["discovery"]["legs"])
    return SimpleNamespace(required_weth=to_checksum_address(bridge.WETH), approved_v3_pools=pools)


def native_state_for_extension():
    return runtime.LedgerState(
        source_sha256="1" * 64, source_last_event_sha256="2" * 64, source_events=1,
        daily_spent_wei={"2026-10-16": 0}, cumulative_spent_wei=0, next_nonce=320,
        used_nonces=(), pending=(), unknown=False, stopped=False, rollback_by_day={},
        attempts={"arb": 0, "probe": 0}, last_proof_day="2026-10-16",
        proof_covered_through_nonce=319, consecutive_reverts=0)


def attempts_fixture():
    return {"sha256": "3" * 64, "counts": {"arb": 0, "probe": 0}, "nonces": (),
            "last_event_sha256": None}


class TestT566R7Contract(unittest.TestCase):
    def test_fixed_wei_caps_and_probe_zero(self):
        self.assertEqual(runtime.ARB_SINGLE_CAP_WEI, 10**14)
        self.assertEqual(runtime.DAY_CAP_WEI, 5 * 10**14)
        self.assertEqual(runtime.ROLLBACK_CAP_WEI, 39 * 10**13)
        self.assertEqual(runtime.ENVELOPE_CAP_WEI, 2 * 10**15)
        self.assertEqual(runtime.FLOOR_WEI, 4 * 10**14)
        self.assertEqual(runtime.PROBE_SINGLE_CAP_WEI, 0)
        accepted = runtime.budget_ceiling(
            kind="arb", day_cap_wei=999 * runtime.DAY_CAP_WEI,
            day_spent_wei=0, cumulative_spent_wei=0,
            balance_wei=runtime.FLOOR_WEI + runtime.ARB_SINGLE_CAP_WEI,
            worst_case_cost_wei=runtime.ARB_SINGLE_CAP_WEI,
            rollback_cap_wei=runtime.ROLLBACK_CAP_WEI)
        self.assertEqual(accepted["effective_cap_wei"], runtime.ARB_SINGLE_CAP_WEI)
        with self.assertRaises(runtime.GateFailure) as over_single:
            runtime.budget_ceiling(kind="arb", day_spent_wei=0, cumulative_spent_wei=0,
                balance_wei=10**18, worst_case_cost_wei=10**14 + 1)
        self.assertEqual(over_single.exception.code, "NATIVE_WEI_BUDGET_CAP_EXCEEDED")
        with self.assertRaises(runtime.GateFailure) as probe:
            runtime.budget_ceiling(kind="probe", day_spent_wei=0, cumulative_spent_wei=0,
                balance_wei=10**18, worst_case_cost_wei=1)
        self.assertEqual(probe.exception.code, "ATTEMPT_KIND_INVALID")

    def test_utc_day_cap_and_rollback_cap_are_independent(self):
        at_day = runtime.budget_ceiling(kind="arb", day_spent_wei=4 * 10**14,
            cumulative_spent_wei=0, balance_wei=10**18, worst_case_cost_wei=10**14,
            rollback_today_wei=runtime.ROLLBACK_CAP_WEI - 1)
        self.assertEqual(at_day["day_limit_wei"], 5 * 10**14)
        self.assertEqual(at_day["effective_cap_wei"], 10**14)
        with self.assertRaises(runtime.GateFailure):
            runtime.budget_ceiling(kind="arb", day_spent_wei=4 * 10**14 + 1,
                cumulative_spent_wei=0, balance_wei=10**18, worst_case_cost_wei=10**14)
        with self.assertRaises(runtime.GateFailure) as rollback:
            runtime.budget_ceiling(kind="arb", day_spent_wei=0, cumulative_spent_wei=0,
                balance_wei=10**18, worst_case_cost_wei=1,
                rollback_today_wei=runtime.ROLLBACK_CAP_WEI)
        self.assertEqual(rollback.exception.code, "ROLLBACK_APPROVED_CAP_REACHED")

    def test_probe_zero_user_authorization_fixture_and_probe_intent_reject(self):
        digest = "a" * 64
        doc = {"schema": runtime.EVIDENCE_SCHEMA, "type": "user_batch_authorization", "status": "pass",
               "candidate_sha256": digest, "window_start_utc": runtime.AUTH_START_UTC,
               "window_end_utc": runtime.AUTH_END_UTC, "origin": "synthetic-test-fixture",
               "test_only_fixture": True, "scope": "T566_R7_BATCH",
               "authorized_candidate_sha256": digest, "max_submit_started": 20,
               "max_probe_attempts": 0, "batch_stop_utc": runtime.BATCH_STOP_UTC,
               "caps_wei": {"day_wei": 5 * 10**14, "envelope_wei": 2 * 10**15,
                   "floor_wei": 4 * 10**14, "arb_single_wei": 10**14,
                   "probe_single_wei": 0, "rollback_day_wei": 39 * 10**13}}
        runtime._validate_evidence_doc("user_batch_authorization", doc, digest=digest,
            config=SimpleNamespace(), now_utc="2026-10-17T00:00:00Z", allow_fixture=True)
        bad = dict(doc, max_probe_attempts=20)
        with self.assertRaises(runtime.GateFailure):
            runtime._validate_evidence_doc("user_batch_authorization", bad, digest=digest,
                config=SimpleNamespace(), now_utc="2026-10-17T00:00:00Z", allow_fixture=True)

    def test_t551_public_golden_130_rebuilds_bound_then_lab_clock_rejects(self):
        _, rows = t551_rows()
        record, raw_line = rows[0]
        proof = r7_batch.bind_t551_record(record, raw_line, t551_config(record))
        self.assertEqual(proof["source_line"], 130)
        self.assertEqual(proof["bound_status"], "BOUND")
        self.assertEqual(proof["bytes"], 900)
        self.assertEqual(proof["sha256"], "98caa9b444571654e290272534ae6e60afa3f07831916a1378d813321c998f2b")
        self.assertEqual(proof["max_block"], 90199819)
        with self.assertRaises(r7_batch.BatchFailure) as caught:
            r7_batch.validate_t551_freshness(proof, test_fixture=True)
        self.assertEqual(caught.exception.code, "LAB_REPLAY_NOT_SENDER_ELIGIBLE")

    def test_v2_with_empty_or_nonempty_key_rejected_before_calldata_access(self):
        _, rows = t551_rows()
        record, raw_line = rows[1]
        bad = copy_record = json.loads(json.dumps(record))
        bad["would_send"].pop("calldata_hex", None)
        with self.assertRaises(r7_batch.BatchFailure) as caught:
            r7_batch.bind_t551_record(bad, raw_line, t551_config(record))
        self.assertEqual(caught.exception.code, "R7_NON_V3_ROUTE_REJECTED")
        self.assertEqual(copy_record["discovery"]["legs"][2]["venue"], 2)

    def test_t551_bad_hash_or_length_fails_frozen_binding(self):
        _, rows = t551_rows()
        record, raw_line = rows[0]
        bad_hash = json.loads(json.dumps(record))
        bad_hash["would_send"]["calldata_sha256"] = "0" * 64
        with self.assertRaises(r7_batch.BatchFailure) as caught:
            r7_batch.bind_t551_record(bad_hash, raw_line, t551_config(record))
        self.assertEqual(caught.exception.code, "T551_CALLDATA_HASH_OR_LENGTH_MISMATCH")
        bad_len = json.loads(json.dumps(record))
        bad_len["would_send"]["calldata_bytes"] += 1
        with self.assertRaises(r7_batch.BatchFailure):
            r7_batch.bind_t551_record(bad_len, raw_line, t551_config(record))

    def test_producer_clock_same_boot_exact_300ms_and_rejection_edges(self):
        good = {"lab_replay": False, "producer_clock_basis": r7_batch.TEST_CLOCK_BASIS,
                "producer_boot_id": "T566-TEST-BOOT", "producer_constructed_mono_ns": 1_000_000_000}
        self.assertEqual(r7_batch.validate_t551_freshness(good, test_fixture=True,
            now_monotonic_ns=1_300_000_000), 300_000_000)
        for now, boot, expected in ((1_300_000_001, "T566-TEST-BOOT", "T551_PRODUCER_RECORD_STALE_OR_FUTURE"),
                                    (999_999_999, "T566-TEST-BOOT", "T551_PRODUCER_RECORD_STALE_OR_FUTURE"),
                                    (1_100_000_000, "other-boot", "T551_PRODUCER_BOOT_ID_MISMATCH")):
            with self.subTest(now=now, boot=boot):
                with self.assertRaises(r7_batch.BatchFailure) as caught:
                    r7_batch.validate_t551_freshness(good, test_fixture=True,
                        now_monotonic_ns=now, current_boot_id=boot)
                self.assertEqual(caught.exception.code, expected)

    def test_final_review_missing_blocks_before_sender_side_effects(self):
        missing = CANDIDATE / "test-artifacts" / "absent-final-level1.json"
        with self.assertRaises(runtime.GateFailure) as caught:
            runtime.verify_final_level1_binding(missing, expected_candidate_sha256="b" * 64)
        self.assertEqual(caught.exception.code, "FILE_REFERENCE_MISSING_OR_UNKNOWN")

    def test_batch_adapter_lists_missing_source_bound_intent_material(self):
        _, rows = t551_rows()
        record, _ = rows[0]
        missing = r7_batch.missing_runtime_source_fields(record, record)
        self.assertEqual(missing, [])

    def test_complete_jsonl_reader_is_finite_in_readonly_mode_and_hashes_raw_line(self):
        folder = Path(tempfile.mkdtemp(prefix="t566-journal-read-", dir=str(TEST_ARTIFACTS)))
        journal = folder / "journal.jsonl"
        raw = b'{"outcome":"SKIP"}\n'
        write_exclusive(journal, raw)
        rows = list(r7_batch.iter_complete_jsonl(journal, follow=False))
        self.assertEqual(rows, [(raw, len(raw))])

    def test_arb_candidate_cli_delegates_to_r7_batch_entry(self):
        import arb_candidate as candidate
        with mock.patch.object(r7_batch, "main", return_value=7):
            self.assertEqual(candidate.main(), 7)

    def test_submit_started_count_survives_reload_and_stops_at_twenty(self):
        folder = Path(tempfile.mkdtemp(prefix="t566-submit-cap-", dir=str(TEST_ARTIFACTS)))
        ledger_path = folder / "extension.jsonl"
        native = native_state_for_extension()
        attempts = attempts_fixture()
        ledger = runtime.ArbExtensionLedger(ledger_path)

        class TestLock:
            held = True

        ledger.initialize(config=SimpleNamespace(test_only_fixture=True), native_state=native,
                          attempts=attempts, lock=TestLock(), test_only_fixture=True)
        for index in range(20):
            nonce = 320 + index
            rid = f"t566-attempt-{index}"
            tx_hash = "0x" + f"{index + 1:064x}"
            rows = [
                {"event": "reserve", "attempt_id": rid, "kind": "arb", "nonce": nonce,
                 "max_cost_wei": 10, "utc_day": "2026-10-16", "registered_unix_ns": index + 1,
                 "state": "reserved", "source_record_sha256": hashlib.sha256(str(index).encode()).hexdigest()},
                {"event": "signed", "attempt_id": rid, "nonce": nonce, "expected_tx_hash": tx_hash,
                 "signed_tx_sha256": "d" * 64, "signed_tx_bytes": 1},
                {"event": "submit_started", "attempt_id": rid, "nonce": nonce,
                 "expected_tx_hash": tx_hash, "started_unix_ns": index + 1},
                {"event": "submitted", "attempt_id": rid, "nonce": nonce,
                 "signed_tx_sha256": "d" * 64, "tx_hash": tx_hash, "accepted_unix_ns": index + 1},
                {"event": "settled", "attempt_id": rid, "nonce": nonce, "tx_hash": tx_hash,
                 "actual_fee_wei": 1, "gas_used": 1, "effective_gas_price_wei": 1,
                 "actual_profit_wei": 3, "net_profit_wei": 2, "status": 1, "reverted": False,
                 "confirmations": 15,
                 "receipt_binding": {"transaction_hash": tx_hash, "block_hash": "0x" + "7" * 64,
                     "block_number": index, "receipt_sha256": "8" * 64, "status": 1,
                     "gas_used": 1, "effective_gas_price_wei": 1, "actual_fee_wei": 1,
                     "confirmations": 15}},
            ]
            for event in rows:
                ledger.append(event, lock=TestLock())
        reloaded = runtime.ArbExtensionLedger(ledger_path)
        _, state = reloaded.load(config=SimpleNamespace(), native_state=native, attempts=attempts,
                                 rollback_cap_wei=runtime.ROLLBACK_CAP_WEI)
        self.assertEqual(state["submit_started_counts"]["arb"], 20)
        self.assertEqual(state["next_nonce"], 340)
        rejected = {"event": "submit_started", "attempt_id": "t566-attempt-20", "nonce": 340,
                    "expected_tx_hash": "0x" + "a" * 64, "started_unix_ns": 30}
        with self.assertRaises(runtime.GateFailure) as caught:
            reloaded.append(rejected, lock=TestLock())
        self.assertEqual(caught.exception.code, "ARB_EXTENSION_SUBMIT_STARTED_CAP_REACHED")


if __name__ == "__main__":
    unittest.main()
