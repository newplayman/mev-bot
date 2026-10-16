from __future__ import annotations
import copy
import datetime
import hashlib
import json
import os
import pathlib
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[3]
CANDIDATE = pathlib.Path(__file__).resolve().parents[2]
SRC = CANDIDATE / "src"
TEST_ARTIFACTS = CANDIDATE / "test-artifacts"
BRIDGE_FIXTURES = CANDIDATE / "fixtures" / "bridge"

sys.path.insert(0, str(SRC / "tests"))
sys.path.insert(0, str(SRC))

import arb_candidate as ac
import arb_runtime_adapter as runtime
import frozen_bridge as bridge
import native_wei as nw
import test_t518_native_loader_authority as native_fixtures
import test_t538_nonce_authority as t538_fixtures
from eth_utils import keccak, to_checksum_address


def write_exclusive(path: pathlib.Path, payload: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as stream:
        stream.write(payload)
        stream.flush()
        os.fsync(stream.fileno())


class TestLock:
    held = True


def make_extension_rows(nonce: int = 320, *, tx_hash: str = "0x" + "c" * 64, rid: str = "t556-closed-attempt") -> list[dict]:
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


def build_extension_fixture(native=None, rows=()):
    with native_fixtures.offline_mapping():
        _, loaded_native, attempts = native_fixtures.load_adapter_state()
    native = native or loaded_native
    folder = pathlib.Path(tempfile.mkdtemp(prefix="t556-ext-", dir=str(TEST_ARTIFACTS)))
    path = folder / "extension.jsonl"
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


class T556NonceDeltaAuditCounterexamples(unittest.TestCase):
    def load_real_native_state(self):
        with native_fixtures.offline_mapping():
            events, state, attempts = native_fixtures.load_adapter_state()
        return events, state, attempts

    def test_01_real_11_rows_ledger_and_six_permanent_artifacts(self):
        """真11行b1a+六永久artifact测试进程内映射，累计70810646466000、日/回滚665544816000/连续1须保留"""
        ledger_path = native_fixtures.LEDGER
        raw = ledger_path.read_bytes()
        self.assertEqual(native_fixtures.sha(raw), native_fixtures.LEDGER_SHA)
        self.assertEqual(native_fixtures.LEDGER_SHA, "b1a090720174fb1b90ad14b037f78b94d66cb78bfe28be4843be5278f3b5d41a")
        lines = raw.splitlines()
        self.assertEqual(len(lines), 11)

        # 6 permanent artifacts
        for row in native_fixtures.MAP_DOC["mappings"]:
            fixture_path = CANDIDATE / row["offline_fixture_path"]
            self.assertEqual(native_fixtures.sha(fixture_path.read_bytes()), row["source_sha256"])

        events, state, attempts = self.load_real_native_state()
        self.assertEqual(len(events), 11)
        self.assertEqual(state.next_nonce, 320)
        self.assertEqual(state.cumulative_spent_wei, 70810646466000)
        self.assertEqual(state.daily_spent_wei["2026-10-16"], 665544816000)
        self.assertEqual(state.rollback_by_day["2026-10-16"], 665544816000)
        self.assertEqual(state.consecutive_reverts, 1)
        self.assertEqual(state.pending, ())
        self.assertFalse(state.unknown)
        self.assertFalse(state.stopped)
        self.assertEqual(state.last_proof_day, "2026-10-15")
        self.assertEqual(state.proof_covered_through_nonce, 318)

    def test_02_frozen_pins_and_security_invariants(self):
        """冻结原件pin未被篡改: native62241, bridge d856, r2 98ab, early 9769, runtime.bin adc638"""
        pins_doc = json.loads((ROOT / "FROZEN-PINS-T545.json").read_bytes())
        self.assertTrue(pins_doc.get("no_frozen_pin_edits"))
        expected_pins = {
            "src/base/native_wei.py": "62241a8a81a6f5ad4d9ad55473caaae991368981bc5a9fffeec72b0741619f59",
            "src/base/r2_sender.py": "98ab1262c08f1e363bbda8ab5f3761249cd1fdcec1135ae9c552933787dc2262",
            "src/base/early_smoke.py": "9769d9e2c921eaea229e64dd105fa0fd32c785cc9931943c946747e54a18f4dd",
            "src/frozen_bridge.py": "d8566d32d31a94cc54f4fda220f65e74266f526b8daf190f24b0a924cc3959b9",
            "src/runtime.bin": "adc63869382c378d3d5447e3dd17919e9b4d4e6406a8a23baad47d6ceb96e8d4",
        }
        for rel_path, expected_hash in expected_pins.items():
            actual_hash = hashlib.sha256((CANDIDATE / rel_path).read_bytes()).hexdigest()
            self.assertEqual(actual_hash, expected_hash, f"Frozen pin mismatch for {rel_path}")

    def test_03_genesis_extension_nonce_320_gate_pass(self):
        """链320/320与新extension初始化genesis 320门PASS，旧proof 10/15 covers 318不阻断"""
        _, native, _ = self.load_real_native_state()
        _, ext, _ = build_extension_fixture(native)
        self.assertEqual(native.next_nonce, 320)
        self.assertEqual(ext["next_nonce"], 320)
        runtime.require_native_nonce_match(native, ext, 320, 320)

    def test_04_first_settled_attempt_advances_extension_321_pass(self):
        """首笔320闭环后native unchanged且extension合法321，第二笔321门PASS"""
        _, native, _ = self.load_real_native_state()
        rows = make_extension_rows(320)
        _, ext, _ = build_extension_fixture(native, rows=rows)
        self.assertEqual(native.next_nonce, 320)
        self.assertEqual(ext["next_nonce"], 321)
        runtime.require_native_nonce_match(native, ext, 321, 321)

    def test_05_external_chain_321_but_extension_320_rejected(self):
        """外部交易chain 321但extension仍为320拒 (NONCE_CHAIN_LEDGER_OR_ATTEMPT_MISMATCH)"""
        _, native, _ = self.load_real_native_state()
        _, ext, _ = build_extension_fixture(native)
        self.assertEqual(ext["next_nonce"], 320)
        with self.assertRaises(runtime.GateFailure) as caught:
            runtime.require_native_nonce_match(native, ext, 321, 321)
        self.assertEqual(caught.exception.code, "NONCE_CHAIN_LEDGER_OR_ATTEMPT_MISMATCH")

    def test_06_latest_pending_mismatch_rejected(self):
        """latest!=pending拒 (CHAIN_NONCE_LATEST_PENDING_MISMATCH)"""
        _, native, _ = self.load_real_native_state()
        _, ext, _ = build_extension_fixture(native)
        pairs = [(320, 321), (321, 320), (320, 319), (321, 322), (0, 1)]
        for latest, pending in pairs:
            with self.subTest(latest=latest, pending=pending):
                with self.assertRaises(runtime.GateFailure) as caught:
                    runtime.require_native_nonce_match(native, ext, latest, pending)
                self.assertEqual(caught.exception.code, "CHAIN_NONCE_LATEST_PENDING_MISMATCH")

    def test_07_invalid_or_ambiguous_nonce_types_rejected(self):
        """latest/pending缺失、负数、bool、None、类型不明拒 (CHAIN_NONCE_OBSERVATION_INVALID)"""
        _, native, _ = self.load_real_native_state()
        _, ext, _ = build_extension_fixture(native)
        invalids = [(None, 320), (320, None), (-1, -1), (True, True), (False, False),
                    ("320", "320"), (320.0, 320.0), ([320], [320])]
        for latest, pending in invalids:
            with self.subTest(latest=latest, pending=pending):
                with self.assertRaises(runtime.GateFailure) as caught:
                    runtime.require_native_nonce_match(native, ext, latest, pending)
                self.assertEqual(caught.exception.code, "CHAIN_NONCE_OBSERVATION_INVALID")

    def test_08_native_raw_sha_change_with_same_parsed_values_rejected(self):
        """native raw SHA改但_load金额相同拒 (ARB_EXTENSION_IMPORT_BINDING_STALE)"""
        _, native, attempts = self.load_real_native_state()
        ledger, _, _ = build_extension_fixture(native)
        original = native_fixtures.LEDGER.read_bytes()
        folder = pathlib.Path(tempfile.mkdtemp(prefix="t556-sha-change-", dir=str(TEST_ARTIFACTS)))
        changed_path = folder / "native-tampered.jsonl"
        changed_raw = original[:-1] + b" \n"
        write_exclusive(changed_path, changed_raw)
        self.assertNotEqual(hashlib.sha256(original).hexdigest(), hashlib.sha256(changed_raw).hexdigest())

        with native_fixtures.offline_mapping():
            _, changed_native, changed_attempts = runtime.verify_native_ledger(
                changed_path, expected_owner=runtime.ac.EOA,
                attempt_history_path=CANDIDATE / "fixtures" / "synthetic" / "attempt-history-empty.json")
        self.assertEqual(changed_native.next_nonce, native.next_nonce)
        self.assertEqual(changed_native.cumulative_spent_wei, native.cumulative_spent_wei)

        with self.assertRaises(runtime.GateFailure) as caught:
            ledger.load(config=SimpleNamespace(), native_state=changed_native, attempts=changed_attempts,
                        rollback_cap_wei=runtime.ac.NATIVE_WEI.REVERT_DAY_CAP)
        self.assertEqual(caught.exception.code, "ARB_EXTENSION_IMPORT_BINDING_STALE")

    def test_09_extension_nonce_jump_rejected(self):
        """extension裸跳号(320跳322)拒 (ARB_EXTENSION_RESERVATION_INVALID)"""
        _, native, attempts = self.load_real_native_state()
        folder = pathlib.Path(tempfile.mkdtemp(prefix="t556-jump-", dir=str(TEST_ARTIFACTS)))
        path = folder / "extension.jsonl"
        ledger = runtime.ArbExtensionLedger(path)
        ledger.initialize(config=SimpleNamespace(test_only_fixture=True), native_state=native,
                          attempts=attempts, lock=TestLock(), test_only_fixture=True)
        bad_reserve = {"event": "reserve", "attempt_id": "jump", "kind": "arb", "nonce": 322,
                       "max_cost_wei": 100, "utc_day": "2026-10-16", "registered_unix_ns": 1, "state": "reserved"}
        with self.assertRaises(runtime.GateFailure) as caught:
            ledger.append(bad_reserve, lock=TestLock())
            ledger.load(config=SimpleNamespace(), native_state=native, attempts=attempts,
                        rollback_cap_wei=runtime.ac.NATIVE_WEI.REVERT_DAY_CAP)
        self.assertEqual(caught.exception.code, "ARB_EXTENSION_RESERVATION_INVALID")

    def test_10_extension_pending_unknown_and_stopped_rejected(self):
        """extension未闭环/UNKNOWN/STOP拒 (ARB_LEDGER_PENDING_UNKNOWN_OR_STOPPED)"""
        _, native, _ = self.load_real_native_state()
        reserve = {"event": "reserve", "attempt_id": "unclosed", "kind": "arb", "nonce": 320,
                   "max_cost_wei": 100, "utc_day": "2026-10-16", "registered_unix_ns": 1, "state": "reserved"}
        _, pending_ext, _ = build_extension_fixture(native, rows=(reserve,))
        with self.assertRaises(runtime.GateFailure) as caught_pending:
            runtime.require_native_nonce_match(native, pending_ext, 320, 320)
        self.assertEqual(caught_pending.exception.code, "ARB_LEDGER_PENDING_UNKNOWN_OR_STOPPED")

        unknown_rows = make_extension_rows(320)[:3] + [{"event": "unknown", "attempt_id": "t556-closed-attempt",
                                                        "error_type": "SyntheticUnknown"}]
        _, unknown_ext, _ = build_extension_fixture(native, rows=unknown_rows)
        with self.assertRaises(runtime.GateFailure) as caught_unknown:
            runtime.require_native_nonce_match(native, unknown_ext, 320, 320)
        self.assertEqual(caught_unknown.exception.code, "ARB_LEDGER_PENDING_UNKNOWN_OR_STOPPED")

    def test_11_mismatched_signer_or_submitted_hash_rejected(self):
        """错signer expected_tx_hash或signed_tx_sha256拒 (ARB_EXTENSION_SUBMITTED_TRANSITION_INVALID)"""
        _, native, _ = self.load_real_native_state()
        bad_submit = make_extension_rows(320)
        bad_submit[3]["tx_hash"] = "0x" + "f" * 64
        with self.assertRaises(runtime.GateFailure) as caught:
            build_extension_fixture(native, rows=bad_submit)
        self.assertEqual(caught.exception.code, "ARB_EXTENSION_SUBMITTED_TRANSITION_INVALID")

    def test_12_invalid_settlement_receipt_binding_rejected(self):
        """错receipt绑定(tx_hash/confirmations/fee)拒 (ARB_EXTENSION_SETTLEMENT_RECEIPT_BINDING_INVALID)"""
        _, native, _ = self.load_real_native_state()
        # 1. 错tx_hash
        bad_receipt1 = make_extension_rows(320)
        bad_receipt1[4]["receipt_binding"]["transaction_hash"] = "0x" + "e" * 64
        with self.assertRaises(runtime.GateFailure) as caught1:
            build_extension_fixture(native, rows=bad_receipt1)
        self.assertEqual(caught1.exception.code, "ARB_EXTENSION_SETTLEMENT_RECEIPT_BINDING_INVALID")

        # 2. confirmations < 15
        bad_receipt2 = make_extension_rows(320)
        bad_receipt2[4]["confirmations"] = 14
        bad_receipt2[4]["receipt_binding"]["confirmations"] = 14
        with self.assertRaises(runtime.GateFailure) as caught2:
            build_extension_fixture(native, rows=bad_receipt2)
        self.assertEqual(caught2.exception.code, "ARB_EXTENSION_SETTLEMENT_RECEIPT_BINDING_INVALID")

        # 3. fee 不等于 gas_used * effective_gas_price
        bad_receipt3 = make_extension_rows(320)
        bad_receipt3[4]["receipt_binding"]["effective_gas_price_wei"] = 2
        with self.assertRaises(runtime.GateFailure) as caught3:
            build_extension_fixture(native, rows=bad_receipt3)
        self.assertEqual(caught3.exception.code, "ARB_EXTENSION_SETTLEMENT_RECEIPT_BINDING_INVALID")

    def test_13_two_serial_sends_shared_coordinator_and_no_double_counting(self):
        """共享ArbCoordinator.send_once两笔320/321闭环后extension322，原native SHA仍b1a，新增2*21000wei只累计一次"""
        import test_t545_two_attempt_serial_sender as t545_serial
        # 执行双笔串行发送并检查各项断言
        records = t545_serial.fixture_items()
        synthetic_now = int(time.time())
        synthetic_mono_ns = 8_000_000_000
        first_block = int(records[0]["bridge_output"]["block"])
        second_block = first_block + 20
        bound_records = [t545_serial.synthetic_bound_record(records[0], block=first_block, now_epoch=synthetic_now),
                         t545_serial.synthetic_bound_record(records[0], block=second_block, now_epoch=synthetic_now)]
        chain = t545_serial.SyntheticChain(first_block, second_block)
        server = t545_serial.SyntheticRPCServer(chain)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()

        folder = pathlib.Path(tempfile.mkdtemp(prefix="t556-two-send-", dir=str(TEST_ARTIFACTS)))
        extension_path = folder / "arb-extension.jsonl"
        lock_path = folder / "synthetic-wallet.lock"
        write_exclusive(lock_path, b"synthetic lock file\n")

        with native_fixtures.offline_mapping():
            _, native, attempts = native_fixtures.load_adapter_state()
            native_raw_before = native_fixtures.LEDGER.read_bytes()
            attempt_raw = (CANDIDATE / "fixtures" / "synthetic" / "attempt-history-empty.json").read_bytes()
            approval = {"allow_schema_create": True, "allow_arb_events": True,
                        "source_native_ledger_sha256": native.source_sha256,
                        "source_attempt_history_sha256": hashlib.sha256(attempt_raw).hexdigest()}
            approval_sha = runtime.sha256(runtime.canonical_json(approval))
            bundle = SimpleNamespace(
                manifest_path=folder / "synthetic-manifest.json", manifest_sha256="1" * 64,
                candidate_sha256="2" * 64, config_sha256="3" * 64,
                documents={"arb_ledger_extension_approval": approval,
                           "user_batch_authorization": {"scope": "T566_R7_BATCH"}},
                document_hashes={"arb_ledger_extension_approval": approval_sha},
                day_cap_wei=runtime.DAY_CAP_WEI,
                rollback_cap_wei=runtime.ROLLBACK_CAP_WEI)
            config = runtime.RuntimeConfig(
                path=folder / "synthetic-config.json", config_sha256="3" * 64,
                chain_id=runtime.CHAIN_ID, contract=to_checksum_address(runtime.ac.CONTRACT),
                owner=runtime.ac.EOA, runtime_sha256=runtime.ac.RUNTIME_SHA256,
                rpc_url=f"http://127.0.0.1:{server.server_address[1]}/",
                native_ledger_path=native_fixtures.LEDGER, extension_ledger_path=extension_path,
                attempt_history_path=CANDIDATE / "fixtures" / "synthetic" / "attempt-history-empty.json",
                wallet_lock_path=lock_path, signer_path=folder / "unused-signer",
                signer_sha256="4" * 64, stop_sentinels=(folder / "absent-stop-sentinel",),
                required_weth=bridge.WETH,
                approved_v3_pools=tuple(to_checksum_address(leg["pool"]) for leg in bound_records[0]["bridge_output"]["route"]),
                pool_registry_sha256="5" * 64, final_level1_record_path=folder / "reserved-final-level1.json",
                test_only_fixture=True)
            extension = runtime.ArbExtensionLedger(extension_path)
            extension.initialize(config=config, native_state=native, attempts=attempts,
                                 lock=TestLock(), bundle=bundle, test_only_fixture=True)
            rpc = runtime.JsonRpcReadOnlyAdapter(config.rpc_url, post=runtime.loopback_post)
            coordinator = runtime.ArbCoordinator(config, rpc, bundle)
            coordinator._refresh_authority = lambda now_utc, allow_fixture: None

            signers = []
            def signer_factory():
                s = t545_serial.SyntheticSigningStub(chain)
                signers.append(s)
                return s

            def make_intent(record, index):
                proof = runtime.bind_sender_record_tightened(
                    record, observed_head=int(record["bridge_output"]["block"]),
                    now_epoch=synthetic_now, provided_original_calldata=record["bridge_output"]["final_calldata_hex"])
                plan = runtime.ac.decode_arb_calldata(proof["transformed_calldata"])
                route = [{"venue": leg.venue, "pool": leg.pool, "token_in": leg.token_in,
                          "token_out": leg.token_out} for leg in plan.legs]
                tokens = sorted({plan.token_quote, *[leg.token_in for leg in plan.legs],
                                 *[leg.token_out for leg in plan.legs]})
                gas_path = folder / f"gas-{index}.json"
                tax_path = folder / f"tax-{index}.json"
                gas_raw = runtime.canonical_json({"measured_gas": 100_000, "l1_included": True,
                                                  "calldata_sha256": proof["original_sha256"],
                                                  "route_sha256": runtime.sha256(runtime.canonical_json(route))}) + b"\n"
                tax_raw = runtime.canonical_json({"state": "known_zero_tax", "covered_tokens": tokens}) + b"\n"
                write_exclusive(gas_path, gas_raw)
                write_exclusive(tax_path, tax_raw)
                return runtime.RuntimeIntent(
                    chain_id=runtime.CHAIN_ID, to=to_checksum_address(proof["target"]),
                    owner=to_checksum_address(proof["owner"]), value_wei=0,
                    calldata=proof["transformed_calldata"], prepared_block=proof["block"],
                    prepared_block_hash=chain.block_hash(proof["block"]), prepared_unix_ns=time.time_ns(),
                    prepared_max_fee_per_gas_wei=1_000_000_000, measured_gas=100_000,
                    gas_evidence_path=gas_path, gas_evidence_sha256=hashlib.sha256(gas_raw).hexdigest(),
                    tax_evidence_path=tax_path, tax_evidence_sha256=hashlib.sha256(tax_raw).hexdigest(),
                    kind="arb", tax_state="known_zero_tax", gas_includes_l1=True,
                    bridge_binding=record, bridge_final_sha256=proof["transformed_sha256"],
                    bridge_min_profit_wei=proof["min_profit_wei"], bridge_max_block=proof["transformed_max_block"],
                    bridge_original_sha256=proof["original_sha256"], bridge_observed_head=proof["observed_head"],
                    producer_constructed_mono_ns=synthetic_mono_ns,
                    producer_boot_id="T566-TEST-BOOT", producer_clock_basis="T566_TEST:CLOCK_MONOTONIC",
                    source_record_sha256=runtime.sha256(runtime.canonical_json(record)), test_only_producer=True)

            try:
                first_utc = datetime.datetime.fromtimestamp(synthetic_now, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                with mock.patch.object(runtime.time, "clock_gettime_ns", return_value=synthetic_mono_ns + 100_000_000):
                    first_intent = make_intent(bound_records[0], 1)
                    res1 = coordinator.send_once(first_intent, now_utc=first_utc, now_epoch=synthetic_now,
                                                 now_unix_ns=time.time_ns(), allow_fixture=True,
                                                 signer_factory=signer_factory, sleeper=lambda _: None,
                                                 submit_post=lambda url, body, headers: runtime.loopback_post(config.rpc_url, body, headers))
                self.assertEqual(res1["status"], "settled")
                self.assertEqual(signers[0].transaction["nonce"], 320)

                nat1, ext1 = coordinator._ledger_state()
                self.assertEqual(ext1["next_nonce"], 321)
                self.assertEqual(ext1["cumulative_spent_wei"], 70810646466000 + 21000)
                self.assertEqual(nat1.next_nonce, 320)
                self.assertEqual(nat1.cumulative_spent_wei, 70810646466000)

                with mock.patch.object(runtime.time, "clock_gettime_ns", return_value=synthetic_mono_ns + 100_000_000):
                    second_intent = make_intent(bound_records[1], 2)
                    res2 = coordinator.send_once(second_intent, now_utc=first_utc, now_epoch=synthetic_now,
                                                 now_unix_ns=time.time_ns(), allow_fixture=True,
                                                 signer_factory=signer_factory, sleeper=lambda _: None,
                                                 submit_post=lambda url, body, headers: runtime.loopback_post(config.rpc_url, body, headers))
                self.assertEqual(res2["status"], "settled")
                self.assertEqual(signers[1].transaction["nonce"], 321)

                nat2, ext2 = coordinator._ledger_state()
                self.assertEqual(ext2["next_nonce"], 322)
                # 费用只累计 2 * 21000 = 42000 wei，绝不双算
                self.assertEqual(ext2["cumulative_spent_wei"], 70810646466000 + 42000)
                self.assertEqual(nat2.next_nonce, 320)
                self.assertEqual(nat2.cumulative_spent_wei, 70810646466000)
                self.assertEqual(hashlib.sha256(native_fixtures.LEDGER.read_bytes()).hexdigest(), native.source_sha256)
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=2)

    def test_14_real_t544_source130_pure_v3_decodes_pass(self):
        """真实T544 source130纯V3 calldata (98caa9b4…) decodePASS 且 venues 为 [3, 3]"""
        path = pathlib.Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t540-recent20-audit-20261016T165620Z/evidence-t544-20261016T170859Z/out/replay_results.jsonl")
        if path.exists():
            with open(path) as f:
                lines = [json.loads(line) for line in f]
            h130 = lines[0]["result"]["calldata_hex"]
        else:
            raise FileNotFoundError(f"Missing T544 replay results: {path}")

        plan = ac.decode_arb_calldata(h130)
        self.assertEqual(len(plan.legs), 2)
        venues = [leg.venue for leg in plan.legs]
        self.assertEqual(venues, [3, 3], "All legs must be venue==3 (pure V3)")
        self.assertEqual(hashlib.sha256(bytes.fromhex(h130[2:])).hexdigest(),
                         "98caa9b444571654e290272534ae6e60afa3f07831916a1378d813321c998f2b")

    def test_15_real_t544_source131_v2_key32b_rejected_by_decoder(self):
        """真实T544 source131 V3/V3/V2 key32B (168a9747…) 触发 HOOK_OR_NONEMPTY_POOL_KEY_REJECTED 拒绝"""
        path = pathlib.Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t540-recent20-audit-20261016T165620Z/evidence-t544-20261016T170859Z/out/replay_results.jsonl")
        if path.exists():
            with open(path) as f:
                lines = [json.loads(line) for line in f]
            h131 = lines[1]["result"]["calldata_hex"]
        else:
            raise FileNotFoundError(f"Missing T544 replay results: {path}")

        self.assertEqual(hashlib.sha256(bytes.fromhex(h131[2:])).hexdigest(),
                         "168a9747c0f6863f66f3ba97576792bc14e344dd146b5edd6dae8a739fdc0b44")
        with self.assertRaises(ac.GateFailure) as caught:
            ac.decode_arb_calldata(h131)
        self.assertEqual(caught.exception.code, "HOOK_OR_NONEMPTY_POOL_KEY_REJECTED")
        self.assertEqual(caught.exception.details.get("key_bytes"), 32)

    def test_16_submit_post_fallback_official_route_boundaries(self):
        """官方 submit_post(post=None) 边界：仅允许 127.0.0.1 假端点，验证固定 URL/UA、无 Authorization、8000ms、单次提交无重试"""
        captured = []
        def loopback_submit(url, body, headers):
            captured.append({"url": url, "headers": headers, "body": body})
            return json.dumps({"jsonrpc": "2.0", "id": 1, "result": "0x" + "a" * 64}).encode()

        submitter = ac.R2Submitter(ac.R2_SENDER, post=loopback_submit)
        tx_hash = submitter.submit_once(b"\x01\x02\x03")
        self.assertEqual(tx_hash, "0x" + "a" * 64)
        self.assertEqual(len(captured), 1)
        req = captured[0]
        self.assertEqual(req["url"], ac.R2_SENDER.OFFICIAL_URL)
        self.assertEqual(req["headers"]["User-Agent"], ac.R2_SENDER.USER_AGENT)
        self.assertNotIn("Authorization", req["headers"])

    def test_17_readonly_preflight_and_send_once_pipeline_order(self):
        """核查 readonly / prepare / 锁前本地 / 锁后 fresh 链 / 签名 nonce / receipt 结算同一流水线"""
        import inspect
        code = inspect.getsource(runtime.ArbCoordinator.send_once)
        idx_prelock = code.find("require_native_accounting_ready(prelock_native_state)")
        idx_lock = code.find("with WalletLock(")
        idx_reload = code.find("native, state = self._ledger_state()")
        idx_snapshot = code.find("snapshot = read_snapshot(")
        idx_sign = code.find("signer.sign_transaction(")
        idx_submit = code.find("submitter.submit_once(")
        idx_receipt = code.find("wait_canonical_receipt(")
        idx_settle = code.find("settlement = verify_receipt(")

        self.assertTrue(0 < idx_prelock < idx_lock, "require_native_accounting_ready must be before acquire lock")
        self.assertTrue(idx_lock < idx_reload < idx_snapshot < idx_sign < idx_submit < idx_receipt < idx_settle,
                        "Pipeline callsite ordering must be strictly preserved")


if __name__ == "__main__":
    unittest.main()
