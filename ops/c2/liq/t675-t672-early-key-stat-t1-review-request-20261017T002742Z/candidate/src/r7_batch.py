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


# Static upper bounds are part of the reviewed generator; policy may only tighten.
CURSOR_SCHEMA = "t638-startup-cursor-policy/v1"
CURSOR_LIMITS = {"max_prefix_bytes": 2 * 1024**3, "max_prefix_lines": 2_000_000,
                 "max_scan_ns": 10_000_000_000, "max_line_bytes": 2 * 1024 * 1024,
                 "readonly_idle_ns": 120_000_000_000}


def load_cursor_policy(path, *, journal, producer_journal, test_fixture):
    _, raw = runtime.read_regular(path)
    doc = runtime._json_bytes(raw, "CURSOR_POLICY_JSON_INVALID")
    if (doc.get("schema") != CURSOR_SCHEMA or set(doc) !=
            {"schema", "journal_path", "producer_journal_path", "producer_run_path",
             "producer_clock_basis", *CURSOR_LIMITS}):
        raise BatchFailure("CURSOR_POLICY_SCHEMA_INVALID")
    for name, cap in CURSOR_LIMITS.items():
        if type(doc[name]) is not int or not 0 < doc[name] <= cap:
            raise BatchFailure("CURSOR_POLICY_LIMIT_INVALID")
    if any(not isinstance(doc[name], str) or not doc[name]
           for name in ("journal_path", "producer_journal_path", "producer_run_path")):
        raise BatchFailure("CURSOR_PRODUCER_RUN_PATH_INVALID")
    paths = [Path(doc[name]) for name in ("journal_path", "producer_journal_path", "producer_run_path")]
    if (any(not p.is_absolute() or ".." in p.parts for p in paths)
            or paths[0] != journal or paths[1] != producer_journal
            or paths[0] != paths[2] / "nodestate-events.jsonl"
            or paths[1] != paths[2] / "nodestate" / "nodestate-would-send-journal.jsonl"):
        raise BatchFailure("CURSOR_PRODUCER_RUN_PATH_MISMATCH")
    if doc["producer_clock_basis"] != (TEST_CLOCK_BASIS if test_fixture else LIVE_CLOCK_BASIS):
        raise BatchFailure("CURSOR_CLOCK_POLICY_MISMATCH")
    return doc, _hash(raw)


def verify_cursor_review(bundle, policy_path, policy, policy_sha):
    frozen = {"schema": "t638-reviewed-startup-cursor/v1",
              "generator_sha256": _hash(Path(__file__).read_bytes()),
              "policy_path": str(policy_path), "policy_sha256": policy_sha, "policy": policy}
    review = bundle.documents["independent_review"]
    if review.get("reviewed_startup_cursor") != frozen:
        raise BatchFailure("CURSOR_POLICY_INDEPENDENT_REVIEW_REQUIRED")
    matching = False
    for ref in review.get("source_files", []):
        _, raw = runtime.read_regular(ref["path"], expected_sha256=ref["sha256"])
        source = runtime._json_bytes(raw, "CURSOR_REVIEW_SOURCE_JSON_INVALID")
        fields = source.get("fields", {})
        if (source.get("schema") == "t434-source-artifact/v1"
                and source.get("type") == "independent_review"
                and source.get("candidate_sha256") == bundle.candidate_sha256
                and fields.get("reviewed_startup_cursor") == frozen
                and all(fields.get(key) == review.get(key) for key in
                        runtime.SOURCE_FIELD_REQUIREMENTS["independent_review"])):
            matching = True
    if not matching:
        raise BatchFailure("CURSOR_POLICY_SOURCE_BINDING_REQUIRED")


class StartupCursor:
    """One FD, one finite snapshot, then LF-complete consumption without recursor."""
    def __init__(self, path, policy, policy_sha, output, *, test_fixture, stop_sentinels=()):
        self.path, self.policy, self.policy_sha = Path(path), policy, policy_sha
        self.output, self.test_fixture = output, test_fixture
        self.stop_sentinels = stop_sentinels
        self.fd = None
        self.tree_fds = []
        self.source_bindings = []
        self.producer_fd = None
        self.producer_path = Path(policy["producer_journal_path"])
        self.prefix_clock_identity = None
        self.offset = 0
        self.high_water = 0
        self.boot = "T566-TEST-BOOT" if test_fixture else runtime._linux_boot_id()

    def audit(self, row, *, sync=True):
        self.output.write(runtime.canonical_json(row) + b"\n")
        self.output.flush()
        if sync:
            os.fsync(self.output.fileno())

    def bind_tree(self):
        run = Path(self.policy["producer_run_path"])
        run_fd = os.open(run, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        self.tree_fds.append(run_fd)
        nested = run / "nodestate"
        nested_fd = os.open("nodestate", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=run_fd)
        self.tree_fds.append(nested_fd)
        self.producer_fd = os.open("nodestate-would-send-journal.jsonl", os.O_RDONLY | os.O_NOFOLLOW, dir_fd=nested_fd)
        for path, fd, directory in ((run, run_fd, True), (nested, nested_fd, True),
                                    (self.producer_path, self.producer_fd, False)):
            st = os.fstat(fd)
            if not (stat.S_ISDIR(st.st_mode) if directory else stat.S_ISREG(st.st_mode)):
                raise BatchFailure("CURSOR_SOURCE_TREE_TYPE_INVALID")
            self.source_bindings.append((path, fd, directory, (st.st_dev, st.st_ino)))
        self.producer_high_water = os.fstat(self.producer_fd).st_size
        return run_fd

    def producer_records(self):
        # The matched nested journal is pinned to its own NOFOLLOW FD too.
        self.check()
        remaining = os.fstat(self.producer_fd).st_size
        if remaining > self.policy["max_prefix_bytes"]:
            raise BatchFailure("PRODUCER_JOURNAL_BYTE_LIMIT")
        os.lseek(self.producer_fd, 0, os.SEEK_SET)
        began, pending, count, offset = self.clock(), b"", 0, 0
        while remaining:
            self.check()
            chunk = os.read(self.producer_fd, min(65_536, remaining))
            if not chunk:
                raise BatchFailure("PRODUCER_JOURNAL_TRUNCATED")
            remaining -= len(chunk)
            pending += chunk
            while b"\n" in pending:
                raw, pending = pending.split(b"\n", 1)
                raw += b"\n"
                count += 1
                if count > self.policy["max_prefix_lines"] or len(raw) > self.policy["max_line_bytes"]:
                    raise BatchFailure("PRODUCER_JOURNAL_LINE_LIMIT")
                if self.clock() - began > self.policy["max_scan_ns"]:
                    raise BatchFailure("PRODUCER_JOURNAL_TIME_LIMIT")
                offset += len(raw)
                yield raw, offset
            if len(pending) > self.policy["max_line_bytes"]:
                raise BatchFailure("PRODUCER_JOURNAL_LINE_LIMIT")
        self.check()
        if pending:
            raise BatchFailure("PRODUCER_JOURNAL_TORN_FINAL_LINE")
        if self.clock() - began > self.policy["max_scan_ns"]:
            raise BatchFailure("PRODUCER_JOURNAL_TIME_LIMIT")

    def check(self):
        runtime.check_stop_sentinels(self.stop_sentinels)
        for path, fd, directory, identity in self.source_bindings:
            st, linked = os.fstat(fd), path.lstat()
            valid_type = stat.S_ISDIR(linked.st_mode) if directory else stat.S_ISREG(linked.st_mode)
            if (not valid_type or (st.st_dev, st.st_ino) != identity
                    or (linked.st_dev, linked.st_ino) != identity):
                raise BatchFailure("CURSOR_SOURCE_TREE_CHANGED")
        producer_size = os.fstat(self.producer_fd).st_size
        if producer_size < self.producer_high_water:
            raise BatchFailure("PRODUCER_JOURNAL_TRUNCATED")
        self.producer_high_water = producer_size
        current, linked = os.fstat(self.fd), self.path.lstat()
        if (not stat.S_ISREG(linked.st_mode)
                or (linked.st_dev, linked.st_ino) != self.identity
                or (current.st_dev, current.st_ino) != self.identity
                or current.st_size < self.high_water):
            raise BatchFailure("CURSOR_REPLACED_OR_TRUNCATED")
        self.high_water = current.st_size
        return current

    def clock(self):
        now = time.clock_gettime_ns(time.CLOCK_MONOTONIC)
        if type(now) is not int or now < self.last_clock:
            raise BatchFailure("CURSOR_RECEIVER_CLOCK_ANOMALY")
        self.last_clock = now
        return now

    def parse(self, raw, *, prefix):
        try:
            row = json.loads(raw)
        except Exception:
            raise BatchFailure("CURSOR_JSON_INVALID") from None
        if not isinstance(row, dict) or not isinstance(row.get("event", row), dict):
            raise BatchFailure("CURSOR_RECORD_INVALID")
        event = _record_event(row)
        would = event.get("outcome") in ("NODESTATE_WOULD_SEND", "SHADOW_WOULD_SEND")
        stamp, boot, basis = None, None, None
        received = self.clock()
        if would:
            w = event.get("would_send")
            if not isinstance(w, dict):
                raise BatchFailure("CURSOR_PRODUCER_CLOCK_MISSING")
            stamp, boot, basis = (w.get("calldata_constructed_mono_ns"),
                                  w.get("producer_boot_id"), w.get("clock_basis"))
            if type(stamp) is not int or stamp <= 0 or not isinstance(boot, str) or not boot:
                raise BatchFailure("CURSOR_PRODUCER_CLOCK_OR_BOOT_INVALID")
            historical_fixture = prefix and self.test_fixture and basis == LIVE_CLOCK_BASIS
            if historical_fixture:
                # Byte-exact Ohio snapshot on Mac: audit original clocks, never
                # compare different-host monotonic values or admit these rows.
                if self.prefix_clock_identity not in (None, (boot, basis)):
                    raise BatchFailure("CURSOR_PREFIX_BOOT_CHANGED")
                self.prefix_clock_identity = (boot, basis)
            elif boot != self.boot or basis != self.policy["producer_clock_basis"] or stamp > received:
                raise BatchFailure("CURSOR_PRODUCER_CLOCK_OR_BOOT_INVALID")
            if not prefix and received - stamp > runtime.MAX_PRE_SIGN_AGE_NS:
                raise BatchFailure("T551_PRODUCER_RECORD_STALE_OR_FUTURE")
        return would, {"producer_constructed_mono_ns": stamp, "producer_boot_id": boot,
                       "producer_clock_basis": basis, "receiver_monotonic_ns": received}

    def __enter__(self):
        self.last_clock = time.clock_gettime_ns(time.CLOCK_MONOTONIC)
        self.started = self.last_clock
        try:
            run_fd = self.bind_tree()
            self.fd = os.open(self.path.name, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=run_fd)
            opened = os.fstat(self.fd)
            if not stat.S_ISREG(opened.st_mode):
                raise BatchFailure("CURSOR_NOT_REGULAR")
            self.identity = (opened.st_dev, opened.st_ino)
            self.high_water = opened.st_size
            self.check()
            snapshot = opened.st_size
            if snapshot > self.policy["max_prefix_bytes"]:
                raise BatchFailure("CURSOR_PREFIX_BYTE_LIMIT")
            # Snapshot once: concurrent appends are never chased into this prefix.
            remaining, pending, digest, lines, excluded = snapshot, b"", hashlib.sha256(), 0, 0
            clock_samples = []
            while remaining:
                self.check()
                if self.clock() - self.started > self.policy["max_scan_ns"]:
                    raise BatchFailure("CURSOR_PREFIX_TIME_LIMIT")
                chunk = os.read(self.fd, min(65_536, remaining))
                if not chunk:
                    raise BatchFailure("CURSOR_REPLACED_OR_TRUNCATED")
                remaining -= len(chunk)
                pending += chunk
                while b"\n" in pending:
                    raw, pending = pending.split(b"\n", 1)
                    raw += b"\n"
                    lines += 1
                    if lines > self.policy["max_prefix_lines"]:
                        raise BatchFailure("CURSOR_PREFIX_LINE_LIMIT")
                    if len(raw) > self.policy["max_line_bytes"]:
                        raise BatchFailure("CURSOR_LINE_BYTE_LIMIT")
                    would, clocks = self.parse(raw, prefix=True)
                    excluded += int(would)
                    digest.update(raw)
                    self.offset += len(raw)
                    if would and len(clock_samples) < 8:
                        clock_samples.append(dict(clocks, line=lines, raw_sha256=_hash(raw),
                                                  complete_lf_offset=self.offset))
                    if self.clock() - self.started > self.policy["max_scan_ns"]:
                        raise BatchFailure("CURSOR_PREFIX_TIME_LIMIT")
                if len(pending) > self.policy["max_line_bytes"]:
                    raise BatchFailure("CURSOR_LINE_BYTE_LIMIT")
            self.check()
            if self.clock() - self.started > self.policy["max_scan_ns"]:
                raise BatchFailure("CURSOR_PREFIX_TIME_LIMIT")
            # Rewind only the unfinished tail on THIS fd, preserving every byte.
            os.lseek(self.fd, self.offset, os.SEEK_SET)
            self.audit({"audit": "PRE_ADMISSION_UNATTEMPTED", "prefix_sha256": digest.hexdigest(),
                        "complete_lf_offset": self.offset, "prefix_lines": lines,
                        "excluded_would_send": excluded, "submit_started_delta": 0,
                        "original_clock_samples": clock_samples,
                        "omitted_would_clock_samples": max(0, excluded - len(clock_samples))}, sync=False)
            self.audit({"audit": "CURSOR_READY", "dev": opened.st_dev, "inode": opened.st_ino,
                        "producer_run_path": self.policy["producer_run_path"], "boot_id": self.boot,
                        "policy_sha256": self.policy_sha, "prefix_sha256": digest.hexdigest(),
                        "offset": self.offset, "complete_lf_boundary": True,
                        "snapshot_bytes": snapshot, "preserved_tail_bytes": len(pending),
                        "prefix_lines": lines, "excluded_would_send": excluded,
                        "submit_started_delta": 0, "receiver_monotonic_ns": self.clock(),
                        "scan_elapsed_ns": self.clock() - self.started,
                        "source_tree": [{"path": str(path), "dev": identity[0], "inode": identity[1]}
                                        for path, _, _, identity in self.source_bindings]})
            if self.clock() - self.started > self.policy["max_scan_ns"]:
                raise BatchFailure("CURSOR_PREFIX_TIME_LIMIT")
            return self
        except BaseException:
            self.__exit__()
            raise

    def arm_follow_deadline(self):
        # Original UTC constants stay authoritative. Never renew this mapping.
        mono = self.clock()
        wall = time.time_ns()
        start = int(datetime.strptime(runtime.AUTH_START_UTC, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp()) * 1_000_000_000
        stop = int(datetime.strptime(runtime.BATCH_STOP_UTC, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp()) * 1_000_000_000
        if type(wall) is not int or wall < start:
            raise BatchFailure("CURSOR_FOLLOW_WALL_CLOCK_INVALID")
        self.follow_last_wall = wall
        self.follow_stop_wall = stop
        self.follow_stop_mono = mono + max(0, stop - wall)
        self.audit({"audit": "FOLLOW_DEADLINE_ARMED", "original_stop_utc": runtime.BATCH_STOP_UTC,
                    "anchor_wall_ns": wall, "anchor_receiver_mono_ns": mono,
                    "fixed_stop_mono_ns": self.follow_stop_mono}, sync=False)
        self.check_follow_deadline()

    def check_follow_deadline(self):
        mono = self.clock()  # Existing per-read monotonic regression/type gate.
        wall = time.time_ns()
        if type(wall) is not int or wall < self.follow_last_wall:
            raise BatchFailure("CURSOR_FOLLOW_WALL_CLOCK_REGRESSION_OR_INVALID")
        self.follow_last_wall = wall
        if wall >= self.follow_stop_wall or mono >= self.follow_stop_mono:
            self.audit({"audit": "AUTHORIZATION_WINDOW_ENDED", "status": "NOT_READY",
                "original_stop_utc": runtime.BATCH_STOP_UTC, "wall_ns": wall,
                "receiver_mono_ns": mono, "fixed_stop_mono_ns": self.follow_stop_mono,
                "wall_deadline_reached": wall >= self.follow_stop_wall,
                "mono_deadline_reached": mono >= self.follow_stop_mono})
            raise BatchFailure("CURSOR_AUTHORIZATION_WINDOW_ENDED")

    def records(self, *, follow):
        pending = b""
        wait_started = self.clock()
        if follow:
            self.arm_follow_deadline()
        while True:
            self.check()
            if follow:
                self.check_follow_deadline()
            if not follow and self.clock() - wait_started >= self.policy["readonly_idle_ns"]:
                code = "CURSOR_TORN_FINAL_LINE" if pending else "READONLY_FRESH_CANDIDATE_TIMEOUT"
                self.audit({"audit": "READONLY_WAIT_EXPIRED", "status": "NOT_READY", "code": code,
                            "waited_ns": self.clock() - wait_started, "fresh_candidate_validated": False})
                raise BatchFailure(code)
            chunk = os.read(self.fd, min(65_536, self.policy["max_line_bytes"] + 1))
            if chunk:
                pending += chunk
                while b"\n" in pending:
                    raw, pending = pending.split(b"\n", 1)
                    raw += b"\n"
                    if len(raw) > self.policy["max_line_bytes"]:
                        raise BatchFailure("CURSOR_LINE_BYTE_LIMIT")
                    self.check()
                    if follow:
                        self.check_follow_deadline()
                    would, clocks = self.parse(raw, prefix=False)
                    self.offset += len(raw)
                    if would:
                        self.audit(dict(clocks, audit="FRESH_RECORD_OBSERVED", raw_sha256=_hash(raw),
                                        complete_lf_offset=self.offset, qualification="NOT_YET_VALIDATED"), sync=False)
                    yield raw, self.offset
                if len(pending) > self.policy["max_line_bytes"]:
                    raise BatchFailure("CURSOR_LINE_BYTE_LIMIT")
                continue
            now = self.clock()
            if not follow and datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") >= runtime.BATCH_STOP_UTC:
                if pending:
                    raise BatchFailure("CURSOR_TORN_FINAL_LINE")
                self.audit({"audit": "AUTHORIZATION_WINDOW_ENDED", "status": "NOT_READY"})
                raise BatchFailure("CURSOR_AUTHORIZATION_WINDOW_ENDED")
            time.sleep(0.005)

    def __exit__(self, *_):
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None
        if self.producer_fd is not None:
            os.close(self.producer_fd)
            self.producer_fd = None
        for fd in reversed(self.tree_fds):
            os.close(fd)
        self.tree_fds = []
        return False


def missing_runtime_source_fields(record, event):
    return []  # Sender derives these inputs; no producer-owned sidecars exist.


def bind_journal(path, event, proof, *, cursor=None):
    if cursor is not None and Path(path) != cursor.producer_path:
        raise BatchFailure("PRODUCER_JOURNAL_PATH_MISMATCH")
    found = []
    records = cursor.producer_records() if cursor is not None else iter_complete_jsonl(path, follow=False)
    for raw, _ in records:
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


# C4 observes frozen functions; it never substitutes their implementations.
_C4_GATES = {f.__code__: name for name, f in {
    "authority": runtime.ArbCoordinator._refresh_authority,
    "window": runtime._check_window, "native": runtime.verify_native_ledger,
    "native_accounting": runtime.require_native_accounting_ready,
    "approval": runtime._validate_approval_matches_ledger,
    "intent_tax": runtime.validate_intent, "ledger": runtime.ArbCoordinator._ledger_state,
    "extension": runtime._verify_extension, "stop": runtime._validate_stop_after_placeholder,
    "snapshot": runtime.read_snapshot, "estimate": runtime.estimate_final_shape,
    "budget": runtime.budget_ceiling, "unsigned": runtime.build_signing_dict,
    "estimated_shape": runtime.verify_estimated_signing_shape,
    "freshness": runtime.validate_producer_freshness,
    "preflight": runtime.ArbCoordinator.readonly_preflight,
}.items()}
_C4_FORBIDDEN = {runtime.R2FileSigner.__init__.__code__: "signer_factory_called",
    runtime.R2FileSigner.sign_transaction.__code__: "sign",
    runtime.R2Submitter.submit_once.__code__: "send",
    runtime.official_submit_post.__code__: "send"}
_C4_ACTIVE = None
_C4_AUDIT_INSTALLED = False


def _c4_audit(event, args):
    observer = _C4_ACTIVE
    if observer is None or event != "open":
        return
    name = args[0]
    if isinstance(name, (str, bytes, os.PathLike)):
        path = os.fsdecode(name)
        same = os.path.abspath(path) == str(observer.key_path)
        if not same and observer.key_identity is not None:
            try:
                st = os.stat(path, follow_symlinks=True)
                same = (st.st_dev, st.st_ino) == observer.key_identity
            except OSError:
                pass
        if same:
            observer.counts["key_read"] += 1
            raise BatchFailure("C4_KEY_CONTENT_OPEN_FORBIDDEN")


class ReadonlyObservation:
    """Process-local call/open observations plus stat-only metadata evidence.

    An absent observation is UNKNOWN. A returned frozen preflight and its
    required calls are necessary; the old readiness string is not evidence.
    """
    def __init__(self, config, *, signer_path=None):
        self.config = config
        selected_signer_path = signer_path if signer_path is not None else config.signer_path
        self.key_path = Path(os.path.abspath(selected_signer_path))
        self.key_identity = None
        self.counts = dict.fromkeys(("key_read", "sign", "send", "signer_factory_called"), 0)
        self.calls, self.values = {}, {}
        self.active = False
        self.baseline = {"status": "NOT_AVAILABLE"}
        self.cross = []
        self.metadata = {"status": "NOT_AVAILABLE"}

    def _sample_key_identity(self):
        # Stat only. Reject symlinks before following anything; never open or hash the key.
        try:
            st = self.key_path.lstat()
            valid = (stat.S_ISREG(st.st_mode) and not stat.S_ISLNK(st.st_mode)
                and stat.S_IMODE(st.st_mode) == 0o600 and st.st_uid == os.geteuid()
                and 0 < st.st_size <= 256)
            again = self.key_path.lstat()
            stable = (again.st_dev, again.st_ino, again.st_size, again.st_mode, again.st_uid)
            original = (st.st_dev, st.st_ino, st.st_size, st.st_mode, st.st_uid)
            valid = valid and stable == original
            self.metadata = {"status": "STAT_ONLY" if valid else "NOT_READY", "valid": valid,
                "path": str(self.key_path), "dev": st.st_dev, "inode": st.st_ino,
                "mode": oct(stat.S_IMODE(st.st_mode)), "uid": st.st_uid,
                "size": st.st_size, "content_read": False}
            if valid:
                self.key_identity = (st.st_dev, st.st_ino)
                return True
        except (OSError, ValueError):
            self.metadata = {"status": "NOT_READY", "valid": False,
                "reason": "KEY_METADATA_UNAVAILABLE", "content_read": False}
        self.key_identity = None
        return False

    def start(self):
        global _C4_ACTIVE, _C4_AUDIT_INSTALLED
        if _C4_ACTIVE is not None or sys.getprofile() is not None or sys.gettrace() is not None:
            raise BatchFailure("C4_OBSERVATION_UNAVAILABLE")
        if not self._sample_key_identity():
            raise BatchFailure("C4_KEY_METADATA_NOT_READY")
        if not _C4_AUDIT_INSTALLED:
            sys.addaudithook(_c4_audit)
            _C4_AUDIT_INSTALLED = True
        _C4_ACTIVE = self
        self.active = True
        sys.setprofile(self.profile)

    def close(self):
        global _C4_ACTIVE
        if self.active:
            sys.setprofile(None)
            self.active = False
            _C4_ACTIVE = None

    def profile(self, frame, event, value):
        if event == "call" and frame.f_code in _C4_FORBIDDEN:
            self.counts[_C4_FORBIDDEN[frame.f_code]] += 1
            raise BatchFailure("C4_FORBIDDEN_SIGNER_OR_SEND_ENTRY")
        name = _C4_GATES.get(frame.f_code)
        if name and event == "return":
            self.calls[name] = self.calls.get(name, 0) + 1
            self.values[name] = value

    def prepare(self, inputs):
        # Recheck the initially sampled identity; never replace it after alias auditing starts.
        initial_identity = self.key_identity
        if not self._sample_key_identity() or self.key_identity != initial_identity:
            self.key_identity = initial_identity
            self.metadata["valid"] = False
            self.metadata["status"] = "NOT_READY"
            raise BatchFailure("C4_KEY_METADATA_CHANGED")
        cross_path, doc, _ = inputs["loaded"]["cross"]
        for path, _, digest in record_inputs.source_files(cross_path, doc):
            self.cross.append({"path": str(path), "sha256": digest, "exists_and_hash_verified": True})
        ro = self.config.readonly_extension_ledger_path
        production = self.config.extension_ledger_path
        if ro is None or ro == production:
            self.baseline = {"status": "NOT_AVAILABLE", "reason": "DISTINCT_READONLY_COPY_REQUIRED"}
            return
        try:
            _, original = runtime.read_regular(production)
            _, copied = runtime.read_regular(ro)
            self.baseline = {"status": "FIXTURE_BYTES_ONLY" if self.config.test_only_fixture else "EXISTING_COPY_OBSERVED",
                "production_path": str(production), "readonly_path": str(ro),
                "production_sha256": runtime.sha256(original), "readonly_sha256": runtime.sha256(copied),
                "equal": original == copied, "observed_before_preflight": True}
        except runtime.GateFailure as exc:
            self.baseline = {"status": "NOT_AVAILABLE", "code": exc.code}

    def flags(self):
        return {name: bool(count) if self.active and sys.getprofile() == self.profile else None
                for name, count in self.counts.items()}

    def report(self, result, intent, proof):
        values = self.values
        required = set(_C4_GATES.values())
        complete = (self.active and sys.getprofile() == self.profile
            and required <= self.calls.keys() and values.get("preflight") is result)
        unsigned = result.get("unsigned_transaction_shape")
        budget = result.get("budget")
        estimated = values.get("estimate")
        gas_ok = False
        if estimated is not None:
            _, raw = runtime.read_regular(estimated.gas_evidence_path,
                expected_sha256=estimated.gas_evidence_sha256)
            gas_ok = (bool(raw) and result.get("gas_evidence_sha256") == estimated.gas_evidence_sha256
                and result.get("measured_gas") == estimated.measured_gas
                and result.get("final_calldata_sha256") == estimated.bridge_final_sha256)
        native_result = values.get("native")
        extension_result = values.get("extension")
        snapshot = values.get("snapshot")
        native_evidence = None
        if isinstance(native_result, tuple) and len(native_result) == 3:
            events, native, history = native_result
            native_evidence = {"source_sha256": native.source_sha256, "events": len(events),
                "history_sha256": history["sha256"], "next_nonce": native.next_nonce,
                "pending": bool(native.pending), "unknown": bool(native.unknown), "stopped": native.stopped}
        extension_evidence = None
        if isinstance(extension_result, tuple) and len(extension_result) == 3:
            state = extension_result[1]
            extension_evidence = {"pending": bool(state["pending"]), "unknown": bool(state["unknown"]),
                "stopped": state["stopped"], "next_nonce": state["next_nonce"], "submit_started_counts": state["submit_started_counts"]}
        snapshot_evidence = ({name: getattr(snapshot, name) for name in
            ("latest_nonce", "pending_nonce", "balance_wei", "block_hash", "base_fee_wei")}
            if snapshot is not None else None)
        checks = {"frozen_preflight_completed": complete,
            "native_history_evidence": (native_evidence is not None
                and native_evidence["source_sha256"] == result.get("native_ledger_sha256")
                and not any(native_evidence[k] for k in ("pending", "unknown", "stopped"))),
            "extension_terminal_evidence": (extension_evidence is not None
                and not any(extension_evidence[k] for k in ("pending", "unknown", "stopped"))),
            "snapshot_nonce_evidence": (snapshot_evidence is not None and extension_evidence is not None
                and snapshot_evidence["latest_nonce"] == snapshot_evidence["pending_nonce"] == result.get("nonce")
                and snapshot_evidence["latest_nonce"] == extension_evidence["next_nonce"]),
            "cross_sender_source_files": bool(self.cross) and all(r["exists_and_hash_verified"] for r in self.cross),
            "readonly_copy_sha_before_run": (self.baseline.get("status") == "EXISTING_COPY_OBSERVED"
                and self.baseline.get("equal") is True),
            "key_metadata_stat_only": self.metadata.get("valid") is True,
            "final_estimate_evidence": gas_ok,
            "unsigned_shape": (isinstance(unsigned, dict) and bool(unsigned)
                and values.get("unsigned") == unsigned
                and runtime.sha256(runtime.canonical_json(unsigned)) == result.get("unsigned_transaction_shape_sha256")),
            "budget_evidence": (isinstance(budget, dict) and bool(budget) and values.get("budget") == budget
                and budget.get("cost_wei") == result.get("worst_case_cost_wei")
                and budget.get("effective_cap_wei", -1) >= budget.get("cost_wei", 0)),
            "profit_floor": (estimated is not None and result.get("required_min_profit_wei")
                == runtime.ac.required_min_profit(estimated.measured_gas, result["fee_cap_wei"])),
            "real_production_context": (not self.config.test_only_fixture
                and proof.get("producer_clock_basis") == LIVE_CLOCK_BASIS
                and not self.config.rpc_url.startswith("http://127.")),
        }
        for name in sorted(required - {"preflight", "unsigned", "budget", "estimate", "freshness"}):
            checks["executed_" + name] = complete and self.calls.get(name, 0) > 0
        # Reporting preparation stays inside the original construction-to-sign clock.
        frozen_runtime_sha = runtime.sha256(Path(runtime.__file__).read_bytes())
        age = runtime.validate_producer_freshness(intent, test_fixture=self.config.test_only_fixture)
        checked_at = time.clock_gettime_ns(time.CLOCK_MONOTONIC)
        flags = self.flags()
        checks["original_monotonic_300ms"] = (0 <= age <= 300_000_000
            and intent.producer_constructed_mono_ns == proof["producer_constructed_mono_ns"])
        checks["zero_forbidden_entries_observed"] = all(v is False for v in flags.values())
        ready = bool(checks) and all(value is True for value in checks.values())
        return {"schema": "t650-c4-readonly-observation/v1", "status": "READY_FOR_REVIEW" if ready else "NOT_READY",
            "data_checks": checks, **flags, "observation_counts": dict(self.counts),
            "frozen_gate_return_counts": dict(self.calls),
            "observed_values": {"native": native_evidence, "extension": extension_evidence, "snapshot": snapshot_evidence},
            "observation_scope": "CURRENT_CLI_THREAD_CALLS_AND_PROCESS_WIDE_KEY_OPEN_AUDIT",
            "frozen_runtime_sha256": frozen_runtime_sha,
            "key_metadata": self.metadata, "cross_sender_source_files": self.cross,
            "production_extension_copy": self.baseline,
            "extension_provenance": "RO_SYNTHETIC_GENESIS" if self.config.test_only_fixture else "EXISTING_READONLY_COPY",
            "funds_review": {"status": "PENDING_FINAL_LEVEL1_BINDING", "authorized": False},
            "pre_sign_check_mono_ns": checked_at, "original_producer_constructed_mono_ns": proof["producer_constructed_mono_ns"],
            "producer_to_report_gate_ns": age,
            "offline_branch_complete": complete and gas_ok and checks["unsigned_shape"] and checks["budget_evidence"]}


def main(*, fixture_io=None) -> int:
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
    parser.add_argument("--cursor-policy", type=Path, required=True)
    parser.add_argument("--test-only-fixture", action="store_true")
    args = parser.parse_args()
    output_fd = None
    observation = None
    try:
        if args.mode == "readonly":
            # Read only the config document needed to discover signer_path; full config references
            # (including the pool registry) are loaded only after key identity and audits are active.
            _, config_raw = runtime.read_regular(args.config)
            config_doc = runtime._json_bytes(config_raw, "RUNTIME_CONFIG_INVALID")
            signer_path = config_doc.get("signer_path")
            if not isinstance(signer_path, str) or not Path(signer_path).is_absolute():
                raise BatchFailure("C4_SIGNER_PATH_NOT_AVAILABLE")
            observation = ReadonlyObservation(None, signer_path=signer_path)
            observation.start()
        config = runtime.load_config(args.config)
        if observation is not None:
            observation.config = config
        canonical_config = config
        expected_ledger = (config.readonly_extension_ledger_path or config.extension_ledger_path) if args.mode == "readonly" else config.extension_ledger_path
        expected_lock = (config.readonly_wallet_lock_path or config.wallet_lock_path) if args.mode == "readonly" else config.wallet_lock_path
        if args.extension_ledger != expected_ledger or args.wallet_lock != expected_lock:
            raise BatchFailure("R7_CLI_STATE_PATH_DIFFERS_FROM_PINNED_CONFIG")
        if args.test_only_fixture != config.test_only_fixture:
            raise BatchFailure("CLI_FIXTURE_MODE_MISMATCH")
        if args.final_level1_record != config.final_level1_record_path:
            raise BatchFailure("R7_FINAL_REVIEW_PATH_DIFFERS_FROM_RESERVED_PATH")
        fixture_live = (fixture_io is not None and args.test_only_fixture and config.test_only_fixture)
        if fixture_io is not None and (not fixture_live
                or not callable(getattr(fixture_io, "signer_factory", None))
                or not callable(getattr(fixture_io, "submit_post", None))):
            raise BatchFailure("PROCESS_LOCAL_FIXTURE_IO_INVALID")
        if args.mode == "live" and args.test_only_fixture and not fixture_live:
            raise BatchFailure("TEST_FIXTURE_CANNOT_AUTHORIZE_LIVE")
        policy, policy_sha = load_cursor_policy(args.cursor_policy, journal=args.journal,
            producer_journal=args.producer_journal, test_fixture=args.test_only_fixture)
        now_utc, now_epoch = runtime._parse_utc_now()
        runtime._check_window(now_utc)
        bundle = runtime.load_evidence_bundle(args.evidence_manifest, config, now_utc=now_utc,
                                              allow_fixture=args.test_only_fixture)
        verify_cursor_review(bundle, args.cursor_policy, policy, policy_sha)
        config = replace(config, extension_ledger_path=expected_ledger, wallet_lock_path=expected_lock)
        if args.mode == "live" and not fixture_live:
            runtime.verify_final_level1_binding(args.final_level1_record,
                                                expected_candidate_sha256=bundle.candidate_sha256)
        output_fd = os.open(args.output, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(output_fd, "wb") as output:
            output_fd = None
            rpc = runtime.JsonRpcReadOnlyAdapter(config.rpc_url, audit_dir=args.output.parent)
            coordinator = runtime.ArbCoordinator(config, rpc, bundle)
            inputs = record_inputs.load_inputs(args.inputs, config)
            if observation is not None:
                observation.prepare(inputs)
            coordinator._refresh_authority(now_utc, allow_fixture=args.test_only_fixture)
            native, startup_state = coordinator._ledger_state()
            runtime.require_native_accounting_ready(native)
            runtime.check_stop_sentinels(config.stop_sentinels)
            if startup_state["pending"] or startup_state["unknown"] or startup_state["stopped"]:
                raise BatchFailure("LEDGER_PENDING_UNKNOWN_OR_STOPPED")
            if startup_state["submit_started_counts"].get("arb", 0) >= runtime.MAX_SUBMIT_STARTED_PER_BATCH:
                if args.mode == "readonly":
                    raise BatchFailure("C4_NO_PREFLIGHT_BATCH_CAP_ALREADY_REACHED")
                output.write(runtime.canonical_json({"audit": "BATCH_SUBMIT_CAP_COMPLETE",
                    "submit_started": startup_state["submit_started_counts"]["arb"]}) + b"\n")
                output.flush()
                os.fsync(output.fileno())
                return 0
            with StartupCursor(args.journal, policy, policy_sha, output,
                               test_fixture=args.test_only_fixture, stop_sentinels=config.stop_sentinels) as cursor:
                return consume_cursor(cursor, args, config, rpc, coordinator, inputs,
                                      now_utc, now_epoch, output, fixture_io=fixture_io, observation=observation)
        return 0
    except (runtime.GateFailure, BatchFailure) as exc:
        payload = {"status": "BLOCKED", "code": getattr(exc, "code", type(exc).__name__),
                   "details": getattr(exc, "details", {}),
                   "signer_read": (observation.flags()["key_read"] if observation else None),
                   **(observation.flags() if observation else dict.fromkeys(("key_read", "sign", "send", "signer_factory_called"))),
                   "production_lock_acquired": False if args.mode == "readonly" else "UNKNOWN",
                   **({"readonly_readiness": observation.metadata.get("status", "NOT_READY"),
                       "key_metadata": observation.metadata} if observation and args.mode == "readonly" else {})}
        print(json.dumps(payload, sort_keys=True))
        return 2
    except OSError:
        print(json.dumps({"status": "BLOCKED", "code": "R7_IO_FAILURE_REDACTED"}))
        return 2
    finally:
        if observation is not None:
            observation.close()
        if output_fd is not None:
            os.close(output_fd)


def consume_cursor(cursor, args, config, rpc, coordinator, inputs, now_utc, now_epoch, output, *, fixture_io=None, observation=None):
    for raw_line, offset in cursor.records(follow=(args.mode == "live")):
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
        journal_sha = bind_journal(args.producer_journal, event, proof, cursor=cursor)
        folder = Path(tempfile.mkdtemp(prefix="record-", dir=str(args.output.parent)))
        journal_bound_mono = time.clock_gettime_ns(time.CLOCK_MONOTONIC)
        intent = record_inputs.derive_intent(record, proof, config, rpc, inputs, folder)
        derived_mono = time.clock_gettime_ns(time.CLOCK_MONOTONIC)
        if args.mode == "readonly":
            with runtime.WalletLock(config.wallet_lock_path) if config.test_only_fixture else nullcontext():
                result = coordinator.readonly_preflight(intent, now_utc=now_utc,
                                                        now_epoch=now_epoch,
                                                        now_unix_ns=time.time_ns())
            c4 = observation.report(result, intent, proof)
            result["frozen_runtime_readiness_label"] = result.pop("readiness", None)
            result.update(c4)
            result["readiness"] = result["status"]
            result.update({"source_record_sha256": proof["source_record_sha256"], "journal_offset": offset,
                "test_wallet_lock_acquired": config.test_only_fixture})
        else:
            result = coordinator.send_once(intent, now_utc=now_utc, now_epoch=now_epoch,
                                           now_unix_ns=time.time_ns(), allow_fixture=fixture_io is not None,
                                           **({"signer_factory": fixture_io.signer_factory,
                                               "submit_post": fixture_io.submit_post, "sleeper": lambda _: None}
                                              if fixture_io is not None else {}))
            # Preserve the sender's authoritative settlement/rollback/unknown state.
            result.update({"source_record_sha256": proof["source_record_sha256"],
                           "journal_offset": offset})
        result["producer_journal_record_sha256"] = journal_sha
        result["timing_mono_ns"] = {"constructed": proof["producer_constructed_mono_ns"],
            "received": received_mono, "bound": bound_mono, "journal_bound": journal_bound_mono,
            "derived": derived_mono, "pre_sign_returned": time.clock_gettime_ns(time.CLOCK_MONOTONIC)}
        if args.mode == "readonly":
            result["producer_to_report_gate_ns"] = runtime.validate_producer_freshness(
                intent, test_fixture=config.test_only_fixture)
            result["pre_sign_check_mono_ns"] = time.clock_gettime_ns(time.CLOCK_MONOTONIC)
        output.write(runtime.canonical_json(result) + b"\n")
        output.flush()
        os.fsync(output.fileno())
        if args.mode == "readonly":
            # One fresh candidate reached the unchanged full readonly gate.
            # Empty/heartbeat-only streams can never take this success return.
            return 0 if result["status"] == "READY_FOR_REVIEW" else 2
        if args.mode == "live":
            _, authoritative_state = coordinator._ledger_state()
            count = authoritative_state["submit_started_counts"].get("arb", 0)
            if count >= runtime.MAX_SUBMIT_STARTED_PER_BATCH:
                cursor.audit({"audit": "BATCH_SUBMIT_CAP_COMPLETE", "submit_started": count})
                break
    return 2 if args.mode == "readonly" else 0


if __name__ == "__main__":
    raise SystemExit(main())
