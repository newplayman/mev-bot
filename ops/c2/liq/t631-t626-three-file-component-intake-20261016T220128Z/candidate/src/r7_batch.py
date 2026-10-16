"""T566 R7 raw T551 journal admission and append-only batch CLI.

This module does not implement ABI encoding. It calls the frozen bridge for
original BOUND reconstruction and the existing shared ArbCoordinator for the
sender state machine. LAB_REPLAY records can prove byte binding but can never
pass sender freshness.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import stat
import sys
import time
import tempfile
import record_inputs
from contextlib import nullcontext
from datetime import datetime, timezone
from dataclasses import replace
from pathlib import Path
from typing import Any, Iterator

import frozen_bridge as bridge
from frozen_bridge_binding import BridgeBindingError, bind_posthoc_record
import arb_runtime_adapter as runtime

LIVE_CLOCK_BASIS = "linux:CLOCK_MONOTONIC"
LAB_CLOCK_BASIS = "LAB_REPLAY/linux:CLOCK_MONOTONIC"
TEST_CLOCK_BASIS = "T566_TEST:CLOCK_MONOTONIC"
T551_PROJECTION_FIELDS = frozenset({
    "calldata_sha256", "calldata_bytes", "calldata_hex", "max_block_number",
    "deadline", "min_profit_wei", "calldata_constructed_mono_ns",
    "producer_boot_id", "clock_basis",
})
FORBIDDEN_WOULD_SEND_FIELDS = frozenset({
    "signed_tx", "signed_transaction", "raw_transaction", "private_key", "signature",
    "r", "s", "v", "tx_object",
})


class BatchFailure(Exception):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


def _hash(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _int(value: Any, code: str) -> int:
    if type(value) is int and value >= 0:
        return value
    if isinstance(value, str) and re.fullmatch(r"[0-9]+", value):
        return int(value)
    raise BatchFailure(code)


def _address(value: Any, code: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"0x[0-9a-fA-F]{40}", value):
        raise BatchFailure(code)
    return value.lower()


def _record_event(record: dict[str, Any]) -> dict[str, Any]:
    nested = record.get("event")
    return nested if isinstance(nested, dict) else record


def _source_route(record: dict[str, Any], config: runtime.RuntimeConfig) -> list[dict[str, Any]]:
    event = _record_event(record)
    discovery = event.get("discovery")
    legs = discovery.get("legs") if isinstance(discovery, dict) else None
    if not isinstance(legs, list) or not 2 <= len(legs) <= 4:
        raise BatchFailure("R7_ROUTE_REQUIRES_TWO_TO_FOUR_LEGS")
    for source in legs:
        if not isinstance(source, dict) or source.get("venue") not in (3, "3", "V3", "v3"):
            raise BatchFailure("R7_NON_V3_ROUTE_REJECTED")
    approved = {pool.lower() for pool in config.approved_v3_pools}
    normalized: list[dict[str, Any]] = []
    previous_out: str | None = None
    for index, source in enumerate(legs):
        if not isinstance(source, dict):
            raise BatchFailure("R7_ROUTE_LEG_NOT_OBJECT")
        venue = source.get("venue")
        if venue not in (3, "3", "V3", "v3"):
            raise BatchFailure("R7_NON_V3_ROUTE_REJECTED")
        if source.get("hook") not in (None, "", "0x", "0x" + "0" * 40) or source.get("hook_address") not in (None, "", "0x", "0x" + "0" * 40):
            raise BatchFailure("R7_HOOK_ROUTE_REJECTED")
        pool = _address(source.get("pool"), "R7_POOL_ADDRESS_INVALID")
        if pool not in approved:
            raise BatchFailure("R7_UNMODELED_V3_POOL_REJECTED")
        token_in = _address(source.get("token_in"), "R7_TOKEN_IN_INVALID")
        token_out = _address(source.get("token_out"), "R7_TOKEN_OUT_INVALID")
        if token_in == token_out or (previous_out is not None and previous_out != token_in):
            raise BatchFailure("R7_ROUTE_TOKEN_CHAIN_OPEN")
        if type(source.get("zero_for_one")) is not bool:
            raise BatchFailure("R7_ROUTE_DIRECTION_INVALID")
        public_leg = None
        if source.get("min_out_wei") is None or source.get("sqrt_price_limit_x96", source.get("sqrt_limit")) is None:
            try:
                public_leg = bridge.decode_plan(event["would_send"]["calldata_hex"])["legs"][index]
            except Exception:
                raise BatchFailure("T551_UNSIGNED_PROJECTION_FIELDS_MISSING") from None
        min_out = _int(source.get("min_out_wei", public_leg["min_out_wei"] if public_leg else None), "R7_SOURCE_MIN_OUT_MISSING")
        sqrt_value = source.get("sqrt_price_limit_x96", source.get("sqrt_limit"))
        if sqrt_value is None and public_leg:
            sqrt_value = public_leg["sqrt_price_limit_x96"]
        sqrt_limit = _int(sqrt_value, "R7_SOURCE_SQRT_LIMIT_MISSING")
        pool_key = source.get("pool_key_hex", source.get("pool_key", "0x"))
        if isinstance(pool_key, bytes):
            pool_key = "0x" + pool_key.hex()
        if not isinstance(pool_key, str) or pool_key.lower() not in ("", "0x"):
            raise BatchFailure("R7_V3_HOOK_OR_POOL_KEY_REJECTED")
        normalized.append({
            "venue": 3, "venue_str": "V3", "pool": pool,
            "pool_key": "0x", "token_in": token_in, "token_out": token_out,
            "zero_for_one": source["zero_for_one"],
            "sqrt_price_limit_x96": sqrt_limit, "min_out_wei": min_out, "fee_pips": 0,
        })
        previous_out = token_out
    try:
        required_weth = runtime.to_checksum_address(config.required_weth).lower()
    except Exception:
        required_weth = config.required_weth.lower()
    if normalized[0]["token_in"] != required_weth or normalized[-1]["token_out"] != required_weth:
        raise BatchFailure("R7_ROUTE_NOT_CLOSED_TO_REQUIRED_WETH")
    return normalized


def bind_t551_record(record: Any, raw_line: bytes, config: runtime.RuntimeConfig) -> dict[str, Any]:
    """Rebuild original bytes from the complete event plan through frozen bridge."""
    if not isinstance(record, dict) or not raw_line or len(raw_line) > 2 * 1024 * 1024:
        raise BatchFailure("T551_RAW_RECORD_INVALID")
    event = _record_event(record)
    if event.get("outcome") not in ("SHADOW_WOULD_SEND", "NODESTATE_WOULD_SEND"):
        raise BatchFailure("T551_RECORD_NOT_WOULD_SEND")
    if event.get("outcome") == "NODESTATE_WOULD_SEND":
        if event.get("path") != "nodestate" or event.get("read_mode") != "receipts":
            raise BatchFailure("NODESTATE_RECEIPTS_RECORD_REQUIRED")
        stage = event.get("stage_a")
        would = event.get("would_send")
        if not isinstance(stage, dict) or not isinstance(would, dict):
            raise BatchFailure("NODESTATE_STAGE_A_REQUIRED")
        for key in T551_PROJECTION_FIELDS:
            if key in stage and stage[key] != would.get(key):
                raise BatchFailure("NODESTATE_STAGE_A_FINALCALLDATA_MISMATCH")
    # Screen the route before inspecting calldata and before any signer access.
    route = _source_route(record, config)
    discovery = event.get("discovery")
    would_send = event.get("would_send")
    if not isinstance(discovery, dict) or not isinstance(would_send, dict):
        raise BatchFailure("T551_FULL_EVENT_PLAN_REQUIRED")
    if any(key in would_send for key in FORBIDDEN_WOULD_SEND_FIELDS):
        raise BatchFailure("T551_TRANSACTION_SHAPED_FIELD_REJECTED")
    if not T551_PROJECTION_FIELDS.issubset(would_send):
        raise BatchFailure("T551_UNSIGNED_PROJECTION_FIELDS_MISSING")
    raw_hex = would_send.get("calldata_hex")
    if not isinstance(raw_hex, str) or not re.fullmatch(r"0x(?:[0-9a-f]{2}){4,8192}", raw_hex):
        raise BatchFailure("T551_CALLDATA_HEX_NOT_CANONICAL_LOWERCASE")
    original = bytes.fromhex(raw_hex[2:])
    original_sha = _hash(original)
    original_len = _int(would_send.get("calldata_bytes"), "T551_CALLDATA_LENGTH_INVALID")
    if original_sha != would_send.get("calldata_sha256") or len(original) != original_len:
        raise BatchFailure("T551_CALLDATA_HASH_OR_LENGTH_MISMATCH")
    try:
        decoded = bridge.decode_plan(raw_hex)
    except Exception:
        raise BatchFailure("T551_FROZEN_DECODER_REJECTED") from None
    if (decoded.get("quote_token", "").lower() != config.required_weth.lower()
            or len(decoded.get("legs", [])) != len(route)):
        raise BatchFailure("T551_DECODED_PLAN_ROUTE_MISMATCH")
    for source, decoded_leg in zip(route, decoded["legs"]):
        if any(source[key] != decoded_leg[key] for key in (
                "venue", "pool", "pool_key", "token_in", "token_out", "zero_for_one",
                "sqrt_price_limit_x96", "min_out_wei")):
            raise BatchFailure("T551_DECODED_LEG_DIFFERS_FROM_SOURCE_PLAN")

    lab_record = (record.get("sample_context") == "LAB_REPLAY_ONLY"
                  or would_send.get("clock_basis") == LAB_CLOCK_BASIS)
    projection = event.get("calldata_plan_projection")
    exec_sim = event.get("exec_sim")
    if isinstance(exec_sim, dict):
        if type(event.get("head_ts_s")) is not int:
            raise BatchFailure("T551_SOURCE_HEAD_TIMESTAMP_MISSING")
        _int(exec_sim.get("gas_cost_wei"), "T551_SOURCE_MIN_PROFIT_COMPONENTS_MISSING")
        _int(exec_sim.get("safety_margin_wei"), "T551_SOURCE_MIN_PROFIT_COMPONENTS_MISSING")
        amount = _int(discovery.get("amount_in_wei"), "T551_SOURCE_AMOUNT_MISSING")
        min_profit = _int(exec_sim["gas_cost_wei"], "GAS_COST_INVALID") + _int(exec_sim["safety_margin_wei"], "MARGIN_INVALID")
        deadline = event["head_ts_s"] + 60
        max_block = _int(exec_sim.get("max_block_number"), "T551_SOURCE_MAX_BLOCK_MISSING")
    elif lab_record and isinstance(projection, dict):
        # These public T544 projections are only used to prove historical byte
        # reconstruction. Freshness rejects them unconditionally below.
        amount = _int(projection.get("amount_in_wei"), "T551_LAB_AMOUNT_MISSING")
        min_profit = _int(projection.get("min_profit_wei"), "T551_LAB_MIN_PROFIT_MISSING")
        deadline = _int(projection.get("deadline"), "T551_LAB_DEADLINE_MISSING")
        max_block = _int(projection.get("max_block_number"), "T551_LAB_MAX_BLOCK_MISSING")
    else:
        missing = [name for name, ok in (
            ("head_ts_s", type(event.get("head_ts_s")) is int),
            ("exec_sim.gas_cost_wei", isinstance(exec_sim, dict) and type(exec_sim.get("gas_cost_wei")) is int),
            ("exec_sim.safety_margin_wei", isinstance(exec_sim, dict) and type(exec_sim.get("safety_margin_wei")) is int),
            ("exec_sim.max_block_number", isinstance(exec_sim, dict) and type(exec_sim.get("max_block_number")) is int),
        ) if not ok]
        raise BatchFailure("T551_SOURCE_FIELDS_MISSING:" + ",".join(missing))
    if (type(would_send.get("max_block_number")) is not int
            or type(would_send.get("deadline")) is not int
            or not isinstance(would_send.get("min_profit_wei"), str)
            or _int(would_send["max_block_number"], "T551_MAX_BLOCK_INVALID") != max_block
            or _int(would_send["deadline"], "T551_DEADLINE_INVALID") != deadline
            or _int(would_send["min_profit_wei"], "T551_MIN_PROFIT_INVALID") != min_profit
            or decoded["amount_in_wei"] != amount or decoded["min_profit_wei"] != min_profit
            or decoded["deadline"] != deadline or decoded["max_block_number"] != max_block):
        raise BatchFailure("T551_SOURCE_PLAN_FIELDS_DIFFER_FROM_FINAL_BYTES")
    if isinstance(projection, dict):
        expected_projection = {"token_quote": config.required_weth,
                               "amount_in_wei": str(amount), "min_profit_wei": str(min_profit),
                               "deadline": deadline, "max_block_number": max_block}
        for key, expected in expected_projection.items():
            actual = projection.get(key)
            if key == "token_quote":
                try:
                    actual = _address(actual, "T551_PLAN_PROJECTION_TOKEN_INVALID")
                    expected = _address(expected, "T551_CONFIG_WETH_INVALID")
                except BatchFailure:
                    raise BatchFailure("T551_PLAN_PROJECTION_MISMATCH") from None
            if actual != expected:
                raise BatchFailure("T551_PLAN_PROJECTION_MISMATCH")

    block = _int(event.get("block"), "T551_SOURCE_BLOCK_MISSING")
    if type(event.get("block_hash")) is not str or not re.fullmatch(r"0x[0-9a-fA-F]{64}", event["block_hash"]):
        raise BatchFailure("T551_SOURCE_BLOCK_HASH_INVALID")
    raw_sha = _hash(raw_line.rstrip(b"\r\n"))
    build_record = {
        "event_id": "t551-" + raw_sha, "block": block, "route": route,
        "token_quote": config.required_weth, "amount": str(amount),
        "minProfit": str(min_profit), "deadline": deadline, "maxBlock": max_block,
        "hash": original_sha, "bytes": original_len,
    }
    rebuilt = bridge.build(build_record)
    if (rebuilt.get("bound_status") != "BOUND" or rebuilt.get("missing_fields") != []
            or rebuilt.get("final_calldata_hex", "").lower() != raw_hex
            or rebuilt.get("hash") != original_sha or rebuilt.get("bytes") != original_len
            or rebuilt.get("value0") != 0 or rebuilt.get("target", "").lower() != bridge.TARGET.lower()
            or rebuilt.get("owner", "").lower() != bridge.OWNER.lower()):
        raise BatchFailure("T551_FROZEN_BRIDGE_NOT_EXACT_BOUND")
    # Reuse the same bridge binding/tightening validator as the single sender.
    if lab_record:
        source_head_ts = deadline - 60
        source_exec = {"gas_cost_wei": min_profit, "safety_margin_wei": 0,
                       "max_block_number": max_block}
    else:
        source_head_ts = event["head_ts_s"]
        source_exec = dict(exec_sim, gas_cost_wei=int(exec_sim["gas_cost_wei"]),
                           safety_margin_wei=int(exec_sim["safety_margin_wei"]))
    source_legs = []
    for leg in route:
        source_legs.append({
            "venue": "V3", "pool": leg["pool"], "pool_key_hex": "0x",
            "token_in": leg["token_in"], "token_out": leg["token_out"],
            "zero_for_one": leg["zero_for_one"],
            "sqrt_price_limit_x96": leg["sqrt_price_limit_x96"],
            "min_out_wei": str(leg["min_out_wei"]), "fee_pips": 0,
        })
    compat_event = {
        "block": block, "head_ts_s": source_head_ts,
        "discovery": {"amount_in_wei": str(amount), "legs": source_legs},
        "exec_sim": source_exec,
        "would_send": {"calldata_sha256": original_sha, "calldata_bytes": original_len},
    }
    bridge_input = {"bridge_output": rebuilt,
                    "journal_record": {"event_id": rebuilt["event_id"], "calldata_sha256": original_sha},
                    "event_record": {"event": compat_event}}
    try:
        proof = bind_posthoc_record(bridge_input)
    except BridgeBindingError as exc:
        raise BatchFailure("T551_BRIDGE_BINDING_REJECTED:" + exc.code) from None
    proof.update({"source_record_sha256": raw_sha, "source_line": event.get("source_line"),
                  "original_sha256": proof["sha256"], "original_bytes": proof["bytes"],
                  "source_block_hash": event["block_hash"], "producer_clock_basis": would_send.get("clock_basis"),
                  "producer_boot_id": would_send.get("producer_boot_id"),
                  "producer_constructed_mono_ns": would_send.get("calldata_constructed_mono_ns"),
                  "lab_replay": lab_record, "bridge_binding": bridge_input})
    return proof


def validate_t551_freshness(proof: dict[str, Any], *, test_fixture: bool,
                            now_monotonic_ns: int | None = None,
                            current_boot_id: str | None = None) -> int:
    if proof.get("lab_replay") is True or proof.get("producer_clock_basis") == LAB_CLOCK_BASIS:
        raise BatchFailure("LAB_REPLAY_NOT_SENDER_ELIGIBLE")
    stamp = proof.get("producer_constructed_mono_ns")
    producer_boot = proof.get("producer_boot_id")
    basis = proof.get("producer_clock_basis")
    if type(stamp) is not int or stamp <= 0 or not isinstance(producer_boot, str) or not producer_boot:
        raise BatchFailure("T551_PRODUCER_CLOCK_FIELDS_MISSING")
    if test_fixture:
        if basis != TEST_CLOCK_BASIS or producer_boot != "T566-TEST-BOOT":
            raise BatchFailure("T551_TEST_CLOCK_FIXTURE_INVALID")
        receiver_boot = current_boot_id or "T566-TEST-BOOT"
    else:
        if basis != LIVE_CLOCK_BASIS or not sys.platform.startswith("linux"):
            raise BatchFailure("T551_PRODUCER_CLOCK_BASIS_NOT_LIVE")
        receiver_boot = current_boot_id or runtime._linux_boot_id()
    if producer_boot != receiver_boot:
        raise BatchFailure("T551_PRODUCER_BOOT_ID_MISMATCH")
    now = now_monotonic_ns
    if now is None:
        try:
            now = time.clock_gettime_ns(time.CLOCK_MONOTONIC)
        except Exception:
            raise BatchFailure("T551_RECEIVER_MONOTONIC_CLOCK_UNAVAILABLE") from None
    if type(now) is not int:
        raise BatchFailure("T551_RECEIVER_MONOTONIC_CLOCK_INVALID")
    age = now - stamp
    if age < 0 or age > runtime.MAX_PRE_SIGN_AGE_NS:
        raise BatchFailure("T551_PRODUCER_RECORD_STALE_OR_FUTURE")
    return age


def iter_complete_jsonl(path_value: str | Path, *, follow: bool,
                        poll_seconds: float = 0.1) -> Iterator[tuple[bytes, int]]:
    path = Path(path_value)
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    except Exception:
        raise BatchFailure("R7_JOURNAL_MISSING_OR_UNKNOWN") from None
    try:
        opened = os.fstat(fd)
        if not stat.S_ISREG(opened.st_mode):
            raise BatchFailure("R7_JOURNAL_NOT_REGULAR")
        with os.fdopen(fd, "rb") as source:
            fd = -1
            offset = 0
            while True:
                current = os.fstat(source.fileno())
                try:
                    linked = path.lstat()
                except Exception:
                    raise BatchFailure("R7_JOURNAL_PATH_CHANGED") from None
                if ((current.st_dev, current.st_ino) != (opened.st_dev, opened.st_ino)
                        or (linked.st_dev, linked.st_ino) != (opened.st_dev, opened.st_ino)
                        or current.st_size < offset):
                    raise BatchFailure("R7_JOURNAL_REPLACED_OR_TRUNCATED")
                line = source.readline(2 * 1024 * 1024 + 1)
                if line:
                    if len(line) > 2 * 1024 * 1024:
                        raise BatchFailure("R7_JOURNAL_LINE_TOO_LARGE")
                    if not line.endswith(b"\n"):
                        if follow:
                            source.seek(offset)
                            time.sleep(poll_seconds)
                            continue
                        raise BatchFailure("R7_JOURNAL_TORN_FINAL_LINE")
                    offset += len(line)
                    yield line, offset
                    continue
                if not follow:
                    return
                now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                if now >= runtime.BATCH_STOP_UTC:
                    return
                time.sleep(poll_seconds)
    except BatchFailure:
        raise
    except Exception:
        raise BatchFailure("R7_JOURNAL_READ_FAILED") from None
    finally:
        if fd >= 0:
            os.close(fd)


def missing_runtime_source_fields(record, event):
    return []  # Sender derives these inputs; no producer-owned sidecars exist.


def bind_journal(path, event, proof):
    found = []
    for raw, _ in iter_complete_jsonl(path, follow=False):
        try:
            row = json.loads(raw)
        except Exception:
            raise BatchFailure("PRODUCER_JOURNAL_JSON_INVALID") from None
        if row.get("event_id") == str(event["block"]) + ":nodestate":
            found.append((row, raw))
    if len(found) != 1:
        raise BatchFailure("PRODUCER_JOURNAL_EVENT_MISSING_OR_AMBIGUOUS")
    row, raw = found[0]
    would = event["would_send"]
    if (row.get("calldata_sha256") != proof["original_sha256"]
            or row.get("sequence") != would.get("sequence")
            or row.get("signed_tx_sha256") != would.get("signed_tx_sha256")):
        raise BatchFailure("PRODUCER_JOURNAL_BINDING_MISMATCH")
    return _hash(raw.rstrip(b"\r\n"))


def main() -> int:
    parser = argparse.ArgumentParser(description="T566 R7 complete T551 journal consumer")
    parser.add_argument("--mode", required=True, choices=("readonly", "live"))
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--evidence-manifest", type=Path, required=True)
    parser.add_argument("--journal", type=Path, required=True)
    parser.add_argument("--inputs", type=Path, required=True)
    parser.add_argument("--producer-journal", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--extension-ledger", type=Path, required=True)
    parser.add_argument("--wallet-lock", type=Path, required=True)
    parser.add_argument("--final-level1-record", type=Path, required=True)
    parser.add_argument("--test-only-fixture", action="store_true")
    args = parser.parse_args()
    output_fd = None
    try:
        config = runtime.load_config(args.config)
        canonical_config = config
        expected_ledger = (config.readonly_extension_ledger_path or config.extension_ledger_path) if args.mode == "readonly" else config.extension_ledger_path
        expected_lock = (config.readonly_wallet_lock_path or config.wallet_lock_path) if args.mode == "readonly" else config.wallet_lock_path
        if args.extension_ledger != expected_ledger or args.wallet_lock != expected_lock:
            raise BatchFailure("R7_CLI_STATE_PATH_DIFFERS_FROM_PINNED_CONFIG")
        if args.test_only_fixture != config.test_only_fixture:
            raise BatchFailure("CLI_FIXTURE_MODE_MISMATCH")
        if args.final_level1_record != config.final_level1_record_path:
            raise BatchFailure("R7_FINAL_REVIEW_PATH_DIFFERS_FROM_RESERVED_PATH")
        if args.mode == "live" and args.test_only_fixture:
            raise BatchFailure("TEST_FIXTURE_CANNOT_AUTHORIZE_LIVE")
        now_utc, now_epoch = runtime._parse_utc_now()
        runtime._check_window(now_utc)
        bundle = runtime.load_evidence_bundle(args.evidence_manifest, config, now_utc=now_utc,
                                              allow_fixture=args.test_only_fixture)
        config = replace(config, extension_ledger_path=expected_ledger, wallet_lock_path=expected_lock)
        if args.mode == "live":
            runtime.verify_final_level1_binding(args.final_level1_record,
                                                expected_candidate_sha256=bundle.candidate_sha256)
        output_fd = os.open(args.output, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(output_fd, "wb") as output:
            output_fd = None
            rpc = runtime.JsonRpcReadOnlyAdapter(config.rpc_url, audit_dir=args.output.parent)
            coordinator = runtime.ArbCoordinator(config, rpc, bundle)
            inputs = record_inputs.load_inputs(args.inputs, config)
            for raw_line, offset in iter_complete_jsonl(args.journal, follow=(args.mode == "live")):
                try:
                    record = json.loads(raw_line)
                except Exception:
                    raise BatchFailure("R7_JOURNAL_JSON_INVALID") from None
                event = _record_event(record) if isinstance(record, dict) else {}
                if not isinstance(record, dict):
                    raise BatchFailure("R7_JOURNAL_RECORD_INVALID")
                if event.get("outcome") not in ("SHADOW_WOULD_SEND", "NODESTATE_WOULD_SEND"):
                    continue
                received_mono = time.clock_gettime_ns(time.CLOCK_MONOTONIC)
                proof = bind_t551_record(record, raw_line, config)
                bound_mono = time.clock_gettime_ns(time.CLOCK_MONOTONIC)
                validate_t551_freshness(proof, test_fixture=args.test_only_fixture)
                if event.get("outcome") != "NODESTATE_WOULD_SEND":
                    raise BatchFailure("FORMAL_CLI_REQUIRES_NODESTATE_RECEIPTS")
                journal_sha = bind_journal(args.producer_journal, event, proof)
                folder = Path(tempfile.mkdtemp(prefix="record-", dir=str(args.output.parent)))
                journal_bound_mono = time.clock_gettime_ns(time.CLOCK_MONOTONIC)
                intent = record_inputs.derive_intent(record, proof, config, rpc, inputs, folder)
                derived_mono = time.clock_gettime_ns(time.CLOCK_MONOTONIC)
                if args.mode == "readonly":
                    with runtime.WalletLock(config.wallet_lock_path) if config.test_only_fixture else nullcontext():
                        result = coordinator.readonly_preflight(intent, now_utc=now_utc,
                                                                now_epoch=now_epoch,
                                                                now_unix_ns=time.time_ns())
                    result["test_wallet_lock_acquired"] = config.test_only_fixture
                    result.update({"status": "NOT_READY_PENDING_FINAL_LEVEL1_BINDING",
                                   "source_record_sha256": proof["source_record_sha256"],
                                   "journal_offset": offset})
                else:
                    result = coordinator.send_once(intent, now_utc=now_utc, now_epoch=now_epoch,
                                                   now_unix_ns=time.time_ns(), allow_fixture=False)
                    # Preserve the sender's authoritative settlement/rollback/unknown state.
                    result.update({"source_record_sha256": proof["source_record_sha256"],
                                   "journal_offset": offset})
                result["producer_journal_record_sha256"] = journal_sha
                result["timing_mono_ns"] = {"constructed": proof["producer_constructed_mono_ns"],
                    "received": received_mono, "bound": bound_mono, "journal_bound": journal_bound_mono,
                    "derived": derived_mono, "pre_sign_returned": time.clock_gettime_ns(time.CLOCK_MONOTONIC)}
                output.write(runtime.canonical_json(result) + b"\n")
                output.flush()
                os.fsync(output.fileno())
        return 0
    except (runtime.GateFailure, BatchFailure) as exc:
        payload = {"status": "BLOCKED", "code": getattr(exc, "code", type(exc).__name__),
                   "details": getattr(exc, "details", {}),
                   "signer_read": False if args.mode == "readonly" else "UNKNOWN",
                   "production_lock_acquired": False if args.mode == "readonly" else "UNKNOWN"}
        print(json.dumps(payload, sort_keys=True))
        return 2
    except OSError:
        payload = {"status": "BLOCKED", "code": "R7_IO_FAILURE_REDACTED",
                   "signer_read": False if args.mode == "readonly" else "UNKNOWN",
                   "production_lock_acquired": False if args.mode == "readonly" else "UNKNOWN"}
        print(json.dumps(payload, sort_keys=True))
        return 2
    finally:
        if output_fd is not None:
            os.close(output_fd)


if __name__ == "__main__":
    raise SystemExit(main())
