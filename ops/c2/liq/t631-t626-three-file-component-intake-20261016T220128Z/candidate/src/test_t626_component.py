from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

import arb_candidate as ac
import arb_runtime_adapter as runtime
import r7_batch

# Public unsigned calldata copied from T615 event-line 3032 (4 closed V3 legs).
V3_CALLDATA = '0xac832dd5000000000000000000000000000000000000000000000000000000000000002000000000000000000000000000000000000000000000000000000000000000c00000000000000000000000000bd7d308f8e1639fab988df18a8011f41eacad7300000000000000000000000000000000000000000000000000470de4df820000000000000000000000000000000000000000000000000000000016579c19f2c6000000000000000000000000000000000000000000000000000000006ad293f300000000000000000000000000000000000000000000000000000000056342850000000000000000000000000000000000000000000000000000000000000004000000000000000000000000000000000000000000000000000000000000008000000000000000000000000000000000000000000000000000000000000001a000000000000000000000000000000000000000000000000000000000000002c000000000000000000000000000000000000000000000000000000000000003e00000000000000000000000000000000000000000000000000000000000000003000000000000000000000000a9d49caa5e906558dacdc66d563ac78f0c26d4ef00000000000000000000000000000000000000000000000000000000000001000000000000000000000000000bd7d308f8e1639fab988df18a8011f41eacad73000000000000000000000000e934e36a439c94017b64a3fece66af12099abf50000000000000000000000000000000000000000000000000000000000000000100000000000000000000000000000000000000000000000000000001000276a40000000000000000000000000000000000000000000001b2abb5ca2943ef87e4000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000030000000000000000000000003319caf98a5c6c947cb7e6ec6d45d0a8ca0906680000000000000000000000000000000000000000000000000000000000000100000000000000000000000000e934e36a439c94017b64a3fece66af12099abf500000000000000000000000005fc5360d0400a0fd4f2af552add042d716f1d1680000000000000000000000000000000000000000000000000000000000000000000000000000000000000000fffd8963efd1fc6a506488495d951d5263988d250000000000000000000000000000000000000000000000000000000002e16f4f00000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000003000000000000000000000000e2b46c905e12ab8e2f864e4821a4325884c1b12600000000000000000000000000000000000000000000000000000000000001000000000000000000000000005fc5360d0400a0fd4f2af552add042d716f1d1680000000000000000000000001b0e319c6a659f002271b69db8a7df2f911c153e0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000fffd8963efd1fc6a506488495d951d5263988d250000000000000000000000000000000000000000000000001906f2cf1e2b74f900000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000003000000000000000000000000c6bcc95043dc48c204bb2d57fb264a10efe0a60700000000000000000000000000000000000000000000000000000000000001000000000000000000000000001b0e319c6a659f002271b69db8a7df2f911c153e0000000000000000000000000bd7d308f8e1639fab988df18a8011f41eacad730000000000000000000000000000000000000000000000000000000000000000000000000000000000000000fffd8963efd1fc6a506488495d951d5263988d2500000000000000000000000000000000000000000000000000471ebb88cf426f0000000000000000000000000000000000000000000000000000000000000000'
WETH = "0x0bd7d308f8e1639fab988df18a8011f41eacad73"


def with_first_venue(calldata: str, venue: int) -> str:
    raw = bytearray.fromhex(calldata[2:])
    tuple_start = 4 + int.from_bytes(raw[4:36], "big")
    array_start = tuple_start + int.from_bytes(raw[tuple_start:tuple_start + 32], "big")
    offsets_start = array_start + 32
    first_relative = int.from_bytes(raw[offsets_start:offsets_start + 32], "big")
    leg_start = offsets_start + first_relative
    raw[leg_start:leg_start + 32] = venue.to_bytes(32, "big")
    return "0x" + raw.hex()


def test_real_abi_decoder_is_v3_only_and_v2_key_empty_is_rejected():
    plan = ac.decode_arb_calldata(V3_CALLDATA)
    assert len(plan.legs) == 4 and all(leg.venue == 3 for leg in plan.legs)
    v2 = with_first_venue(V3_CALLDATA, 2)  # preserves real ABI layout and the empty dynamic pool key
    with pytest.raises(ac.GateFailure) as caught:
        ac.decode_arb_calldata(v2)
    assert caught.value.code == "VENUE_V3_ONLY"
    assert caught.value.details == {"index": 0, "venue": 2}


def test_formal_sender_rejects_v2_before_key_reserve_or_submit(tmp_path, monkeypatch):
    v2 = with_first_venue(V3_CALLDATA, 2)
    plan3 = ac.decode_arb_calldata(V3_CALLDATA)
    calldata_sha = ac.sha256(bytes.fromhex(v2[2:]))
    counts = {"key": 0, "reserve": 0, "submit": 0, "lock": 0}
    now = 1_792_185_271
    intent = runtime.RuntimeIntent(
        chain_id=runtime.CHAIN_ID, to=ac.CONTRACT, owner=ac.EOA, value_wei=0,
        calldata=v2, prepared_block=90391165, prepared_block_hash="0x" + "11" * 32,
        prepared_unix_ns=1, prepared_max_fee_per_gas_wei=1, measured_gas=1,
        gas_evidence_path=tmp_path / "gas.json", gas_evidence_sha256="0" * 64,
        tax_evidence_path=tmp_path / "tax.json", tax_evidence_sha256="1" * 64,
        kind="arb", tax_state="known_zero_tax", gas_includes_l1=True, bridge_binding={},
        bridge_final_sha256=calldata_sha, bridge_min_profit_wei=plan3.min_profit,
        bridge_max_block=plan3.max_block_number, bridge_original_sha256=calldata_sha,
        bridge_observed_head=90391165, producer_constructed_mono_ns=1,
        producer_boot_id="fixture-boot", producer_clock_basis="T626_TEST",
        source_record_sha256="2" * 64, test_only_producer=True, inputs_path=tmp_path / "inputs.json",
        inputs_sha256="3" * 64)
    config = SimpleNamespace(
        path=tmp_path / "config.json", test_only_fixture=True, rpc_url="http://127.0.0.1:8545",
        extension_ledger_path=tmp_path / "ledger.jsonl", wallet_lock_path=tmp_path / "wallet.lock",
        documents=None, chain_id=runtime.CHAIN_ID, contract=ac.CONTRACT, owner=ac.EOA,
        required_weth=WETH, approved_v3_pools=tuple(leg.pool for leg in plan3.legs),
        final_level1_record_path=tmp_path / "review.json", native_ledger_path=tmp_path / "native.jsonl",
        attempt_history_path=tmp_path / "attempts.jsonl", stop_sentinels=())
    bundle = SimpleNamespace(documents={"user_batch_authorization": {"scope": "T566_R7_BATCH"}})
    coordinator = runtime.ArbCoordinator(config, SimpleNamespace(), bundle)
    monkeypatch.setattr(coordinator, "_refresh_authority", lambda *a, **k: None)
    monkeypatch.setattr(runtime, "_check_window", lambda *a, **k: None)
    monkeypatch.setattr(runtime, "verify_native_ledger", lambda *a, **k: (None, object(), None))
    monkeypatch.setattr(runtime, "require_native_accounting_ready", lambda *a, **k: None)
    monkeypatch.setattr(runtime, "bind_sender_record_tightened", lambda *a, **k: {
        "transformed_sha256": calldata_sha, "original_sha256": calldata_sha,
        "observed_head": 90391165, "min_profit_wei": plan3.min_profit,
        "transformed_max_block": plan3.max_block_number})
    monkeypatch.setattr(runtime, "_strict_checksum", lambda value, label: value)
    monkeypatch.setattr(runtime, "validate_producer_freshness", lambda *a, **k: 0)
    original_append = runtime.ArbExtensionLedger.append
    def count_reserve(self, *args, **kwargs):
        counts["reserve"] += 1
        return original_append(self, *args, **kwargs)
    monkeypatch.setattr(runtime.ArbExtensionLedger, "append", count_reserve)
    class CountLock:
        def __init__(self, *a, **k): counts["lock"] += 1
        def __enter__(self): return self
        def __exit__(self, *a): return False
    monkeypatch.setattr(runtime, "WalletLock", CountLock)
    def signer_factory():
        counts["key"] += 1
        raise AssertionError("key path must remain unreachable")
    def submit_post(*a, **k):
        counts["submit"] += 1
        raise AssertionError("submit path must remain unreachable")
    with pytest.raises(ac.GateFailure) as caught:
        coordinator.send_once(intent, now_utc="2026-10-16T21:14:31Z", now_epoch=now,
                              now_unix_ns=1, allow_fixture=True, signer_factory=signer_factory,
                              submit_post=submit_post)
    assert caught.value.code == "VENUE_V3_ONLY" and caught.value.details == {"index": 0, "venue": 2}
    assert counts == {"key": 0, "reserve": 0, "submit": 0, "lock": 0}


def test_r7_main_preserves_sender_terminal_states(tmp_path, monkeypatch, capsys):
    config_path = tmp_path / "config.json"
    evidence = tmp_path / "evidence.json"
    journal = tmp_path / "journal.jsonl"
    inputs = tmp_path / "inputs.json"
    producer = tmp_path / "producer.jsonl"
    output = tmp_path / "output.jsonl"
    ledger = tmp_path / "ledger.jsonl"
    lock = tmp_path / "wallet.lock"
    review = tmp_path / "review.json"
    config = SimpleNamespace(readonly_extension_ledger_path=ledger, extension_ledger_path=ledger,
        readonly_wallet_lock_path=lock, wallet_lock_path=lock, test_only_fixture=False,
        final_level1_record_path=review, rpc_url="http://127.0.0.1:8545")
    bundle = SimpleNamespace(candidate_sha256="a" * 64)
    monkeypatch.setattr(r7_batch.runtime, "load_config", lambda p: config)
    monkeypatch.setattr(r7_batch.runtime, "_parse_utc_now", lambda: ("2026-10-16T21:14:31Z", 1_792_185_271))
    monkeypatch.setattr(r7_batch.runtime, "_check_window", lambda *a, **k: None)
    monkeypatch.setattr(r7_batch.runtime, "load_evidence_bundle", lambda *a, **k: bundle)
    monkeypatch.setattr(r7_batch.runtime, "verify_final_level1_binding", lambda *a, **k: None)
    monkeypatch.setattr(r7_batch, "iter_complete_jsonl", lambda *a, **k: iter([(b"{}", 0)]))
    monkeypatch.setattr(r7_batch, "_record_event", lambda r: {"outcome": "NODESTATE_WOULD_SEND"})
    proof = {"original_sha256": "b" * 64, "source_record_sha256": "c" * 64,
             "producer_constructed_mono_ns": 1}
    monkeypatch.setattr(r7_batch, "bind_t551_record", lambda *a, **k: proof)
    monkeypatch.setattr(r7_batch, "validate_t551_freshness", lambda *a, **k: None)
    monkeypatch.setattr(r7_batch, "bind_journal", lambda *a, **k: "d" * 64)
    monkeypatch.setattr(r7_batch.record_inputs, "load_inputs", lambda *a, **k: object())
    monkeypatch.setattr(r7_batch.record_inputs, "derive_intent", lambda *a, **k: object())
    monkeypatch.setattr(r7_batch.time, "clock_gettime_ns", lambda *a: 5)
    monkeypatch.setattr(r7_batch.time, "time_ns", lambda: 6)
    monkeypatch.setattr(r7_batch, "tempfile", SimpleNamespace(mkdtemp=lambda **k: str(tmp_path / "record")))
    class FakeRpc: pass
    class FakeCoordinator:
        def __init__(self, *a): pass
        def send_once(self, *a, **k):
            receipt_status = {"settled_rollback": "0x0", "settled": "0x1", "UNKNOWN": None}[state]
            return {"status": state, "receipt": {"status": receipt_status}}
    monkeypatch.setattr(r7_batch.runtime, "JsonRpcReadOnlyAdapter", lambda *a, **k: FakeRpc())
    monkeypatch.setattr(r7_batch.runtime, "ArbCoordinator", FakeCoordinator)
    monkeypatch.setattr(r7_batch, "replace", lambda obj, **kwargs: obj)
    for state in ("settled_rollback", "settled", "UNKNOWN"):
        target = tmp_path / (state + ".jsonl")
        monkeypatch.setattr(sys, "argv", ["r7_batch", "--mode", "live", "--config", str(config_path),
            "--evidence-manifest", str(evidence), "--journal", str(journal), "--inputs", str(inputs),
            "--producer-journal", str(producer), "--output", str(target), "--extension-ledger", str(ledger),
            "--wallet-lock", str(lock), "--final-level1-record", str(review)])
        assert r7_batch.main() == 0
        row = json.loads(target.read_text())
        assert row["status"] == state
        assert row["receipt"]["status"] == {"settled_rollback": "0x0", "settled": "0x1", "UNKNOWN": None}[state]
    assert capsys.readouterr().out == ""
