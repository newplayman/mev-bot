#!/usr/bin/env python3
"""T422 offline harness retained for regression tests; T434 runtime adapter is adjacent.

The default CLI delegates to arb_runtime_adapter and is read-only.  Production
signing and submission require file-backed authorization, a shared wallet lock,
an imported hash-linked ledger, and the frozen R2 submit primitive.
"""
from __future__ import annotations

import ast
import fcntl
import hashlib
import http.client
import importlib
import json
import os
import re
import stat
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Protocol
from eth_utils import to_checksum_address

sys.dont_write_bytecode = True

OUT = Path(__file__).resolve().parent
BASE = OUT / "base"
CONTRACT = "0xfa63e26dcd9524fe7b55ff69b9bf13934f919abe"
EOA = "0xb9848821eEFfeec00f0Ca06ec3155F6f2B9FA91A"
CHAIN_ID = 4663
RUNTIME_SHA256 = "adc63869382c378d3d5447e3dd17919e9b4d4e6406a8a23baad47d6ceb96e8d4"
R2_SENDER_SHA256 = "98ab1262c08f1e363bbda8ab5f3761249cd1fdcec1135ae9c552933787dc2262"
NATIVE_WEI_SHA256 = "62241a8a81a6f5ad4d9ad55473caaae991368981bc5a9fffeec72b0741619f59"
EARLY_SMOKE_SHA256 = "9769d9e2c921eaea229e64dd105fa0fd32c785cc9931943c946747e54a18f4dd"
HEAD_GATE_SHA256 = "5d04312f15b8bc3dc8f5e1f484601a80f4d84470544c8745897890d3707579ac"
RUNTIME_FILENAME_SHA256 = RUNTIME_SHA256
JOURNAL_SCHEMA = "t422-attempt-journal/v1"
HOST_LEDGER_SCHEMA = "rh-native-wei-ledger/v2"
DAY_CAP_WEI = 5 * 10**14
ENVELOPE_CAP_WEI = 2 * 10**15
FLOOR_WEI = 4 * 10**14
ARB_SINGLE_CAP_WEI = 10**14
PROBE_SINGLE_CAP_WEI = 0
# Frozen native ledger's own day cap remains 1e15. R7 applies its tighter
# 5e14 submit ceiling in the active runtime adapter without rewriting native.
FROZEN_NATIVE_DAY_CAP_WEI = 10**15
MIN_PROFIT_RESERVE_WEI = 2 * 10**13
MAX_DEADLINE_SECONDS = 60
MAX_PRE_SIGN_AGE_NS = 300_000_000
MAX_PRE_SIGN_BLOCK_GAP = 1
MAX_ATTEMPTS_PER_KIND = 20
USER_AGENT = "rh-c2-sender-r2/1.0"
ETH_SEND_METHOD = "eth_sendRawTransaction"
ARB_SIGNATURE = "executeArbN(((uint8,address,bytes,address,address,bool,uint160,uint256)[],address,uint256,uint256,uint256,uint256))"


class GateFailure(Exception):
    def __init__(self, code: str, **details: Any):
        self.code = code
        self.details = details
        super().__init__(code)


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def canonical_json(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode()


def _checked_baseline() -> tuple[Any, Any, Any, str, str]:
    expected = {
        "r2_sender.py": R2_SENDER_SHA256,
        "native_wei.py": NATIVE_WEI_SHA256,
        "early_smoke.py": EARLY_SMOKE_SHA256,
        "head_gate.py": HEAD_GATE_SHA256,
        "runtime.bin": RUNTIME_FILENAME_SHA256,
    }
    observed: dict[str, str] = {}
    for name, digest in expected.items():
        try:
            observed[name] = sha256((BASE / name).read_bytes())
        except OSError:
            raise GateFailure("FROZEN_BASE_FILE_MISSING", file=name) from None
        if observed[name] != digest:
            raise GateFailure("FROZEN_BASE_SHA_MISMATCH", file=name, expected=digest, observed=observed[name])
    source = (BASE / "early_smoke.py").read_text()
    tree = ast.parse(source)
    values: dict[str, Any] = {}
    for node in tree.body:
        if isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            value = node.value
            for target in targets:
                if isinstance(target, ast.Name) and target.id in {"EXEC_SIGNATURE", "EXEC_SELECTOR"}:
                    values[target.id] = ast.literal_eval(value)
    signature = values.get("EXEC_SIGNATURE")
    selector = values.get("EXEC_SELECTOR")
    if signature != ARB_SIGNATURE or not isinstance(selector, str) or not re.fullmatch(r"0x[0-9a-fA-F]{8}", selector):
        raise GateFailure("EARLY_SMOKE_ABI_BINDING_INVALID")
    try:
        from eth_utils import keccak
    except Exception:
        raise GateFailure("ABI_KECCAK_UNAVAILABLE") from None
    computed = "0x" + keccak(text=signature)[:4].hex()
    if computed.lower() != selector.lower():
        raise GateFailure("EARLY_SMOKE_SELECTOR_MISMATCH", expected=selector, computed=computed)
    sys.path.insert(0, str(BASE))
    try:
        rs = importlib.import_module("r2_sender")
        nw = importlib.import_module("native_wei")
        hg = importlib.import_module("head_gate")
    except Exception as exc:
        raise GateFailure("FROZEN_BASE_IMPORT_FAILED", error_type=type(exc).__name__) from None
    for module, filename, expected_sha in (
        (rs, "r2_sender.py", R2_SENDER_SHA256),
        (nw, "native_wei.py", NATIVE_WEI_SHA256),
        (hg, "head_gate.py", HEAD_GATE_SHA256),
    ):
        module_file = getattr(module, "__file__", None)
        if not isinstance(module_file, str):
            raise GateFailure("FROZEN_MODULE_FILE_MISSING", module=filename)
        module_path = Path(module_file).resolve()
        try:
            module_path.relative_to(BASE.resolve())
        except ValueError:
            raise GateFailure("FROZEN_MODULE_PATH_OUTSIDE_BASE", module=filename) from None
        if module_path.name != filename or sha256(module_path.read_bytes()) != expected_sha:
            raise GateFailure("FROZEN_MODULE_BYTES_OR_NAME_MISMATCH", module=filename)
    if getattr(nw, "LEDGER_SCHEMA", None) != HOST_LEDGER_SCHEMA:
        raise GateFailure("HOST_LEDGER_SCHEMA_BINDING_MISMATCH")
    if (getattr(nw, "DAY_CAP", None), getattr(nw, "ENVELOPE_CAP", None), getattr(nw, "NATIVE_FLOOR", None)) != (
        FROZEN_NATIVE_DAY_CAP_WEI,
        ENVELOPE_CAP_WEI,
        FLOOR_WEI,
    ):
        raise GateFailure("HOST_LEDGER_CAP_BINDING_MISMATCH")
    if getattr(rs, "RUNTIME_SHA", None) != RUNTIME_SHA256:
        raise GateFailure("R2_RUNTIME_BINDING_MISMATCH")
    if (getattr(hg, "STRICT_AGE_NS", None), getattr(hg, "STRICT_MAX_HEAD_GAP", None)) != (
        MAX_PRE_SIGN_AGE_NS, MAX_PRE_SIGN_BLOCK_GAP
    ):
        raise GateFailure("FROZEN_STRICT_FRESHNESS_BINDING_MISMATCH")
    if getattr(hg, "phase_mode", lambda _phase: None)("arb") != "strict_prepared_snapshot":
        raise GateFailure("FROZEN_ARB_HEAD_POLICY_MISMATCH")
    return rs, nw, hg, signature, selector


R2_SENDER, NATIVE_WEI, HEAD_GATE, ABI_SIGNATURE, ABI_SELECTOR = _checked_baseline()
RUNTIME_CODE = (BASE / "runtime.bin").read_bytes()
from sender_primitive import R2Submitter, build_signing_dict


def _word(blob: bytes, offset: int) -> int:
    if offset < 0 or offset + 32 > len(blob):
        raise GateFailure("ABI_WORD_OUT_OF_RANGE", offset=offset, length=len(blob))
    return int.from_bytes(blob[offset : offset + 32], "big")


def _address(blob: bytes, offset: int) -> str:
    value = _word(blob, offset)
    if value >> 160:
        raise GateFailure("ABI_ADDRESS_PADDING_INVALID", offset=offset)
    return "0x" + value.to_bytes(32, "big")[-20:].hex()


def _dynamic_bytes(blob: bytes, tuple_start: int, relative: int) -> tuple[bytes, int]:
    if relative != 8 * 32:
        raise GateFailure("ABI_LEG_BYTES_OFFSET_NONCANONICAL", relative=relative)
    start = tuple_start + relative
    length = _word(blob, start)
    padded_length = ((length + 31) // 32) * 32
    end = start + 32 + padded_length
    if end > len(blob):
        raise GateFailure("ABI_LEG_BYTES_TRUNCATED", length=length)
    value = blob[start + 32 : start + 32 + length]
    padding = blob[start + 32 + length : end]
    if any(padding):
        raise GateFailure("ABI_LEG_BYTES_PADDING_NONZERO")
    return value, end


@dataclass(frozen=True)
class Leg:
    venue: int
    pool: str
    pool_key: bytes
    token_in: str
    token_out: str
    zero_for_one: bool
    sqrt_price_limit_x96: int
    min_out: int


@dataclass(frozen=True)
class DecodedPlan:
    legs: tuple[Leg, ...]
    token_quote: str
    amount_in: int
    min_profit: int
    deadline: int
    max_block_number: int


def decode_arb_calldata(calldata: str) -> DecodedPlan:
    if not isinstance(calldata, str) or not re.fullmatch(r"0x(?:[0-9a-fA-F]{2})+", calldata):
        raise GateFailure("CALLDATA_HEX_INVALID")
    raw = bytes.fromhex(calldata[2:])
    if len(raw) < 4 + 32 + 6 * 32 or raw[:4].hex().lower() != ABI_SELECTOR[2:].lower():
        raise GateFailure("CALLDATA_SELECTOR_OR_LENGTH_INVALID")
    args_start = 4
    outer_offset = _word(raw, args_start)
    if outer_offset != 32:
        raise GateFailure("ABI_TUPLE_OFFSET_NONCANONICAL", outer_offset=outer_offset)
    tuple_start = args_start + outer_offset
    legs_offset = _word(raw, tuple_start)
    if legs_offset != 6 * 32:
        raise GateFailure("ABI_ARRAY_OFFSET_NONCANONICAL", legs_offset=legs_offset)
    token_quote = _address(raw, tuple_start + 32)
    amount_in = _word(raw, tuple_start + 64)
    min_profit = _word(raw, tuple_start + 96)
    deadline = _word(raw, tuple_start + 128)
    max_block = _word(raw, tuple_start + 160)
    array_start = tuple_start + legs_offset
    count = _word(raw, array_start)
    if count < 2 or count > 4:
        raise GateFailure("LEG_COUNT_OUT_OF_RANGE", leg_count=count)
    offsets_start = array_start + 32
    expected_relative = count * 32
    parsed: list[Leg] = []
    final_end = offsets_start + count * 32
    for index in range(count):
        relative = _word(raw, offsets_start + index * 32)
        if relative != expected_relative:
            raise GateFailure("ABI_LEG_OFFSET_NONCANONICAL", index=index, relative=relative, expected=expected_relative)
        leg_start = offsets_start + relative
        venue = _word(raw, leg_start)
        pool = _address(raw, leg_start + 32)
        key_relative = _word(raw, leg_start + 64)
        token_in = _address(raw, leg_start + 96)
        token_out = _address(raw, leg_start + 128)
        direction = _word(raw, leg_start + 160)
        sqrt_limit = _word(raw, leg_start + 192)
        min_out = _word(raw, leg_start + 224)
        if venue not in (2, 3):
            raise GateFailure("VENUE_NOT_V2_OR_V3", index=index, venue=venue)
        if direction not in (0, 1):
            raise GateFailure("ABI_DIRECTION_INVALID", index=index, direction=direction)
        if sqrt_limit >= 2**160:
            raise GateFailure("ABI_UINT160_OUT_OF_RANGE", index=index)
        key, end = _dynamic_bytes(raw, leg_start, key_relative)
        if key:
            raise GateFailure("HOOK_OR_NONEMPTY_POOL_KEY_REJECTED", index=index, key_bytes=len(key))
        if pool == "0x" + "00" * 20 or token_in == token_out or token_in == "0x" + "00" * 20 or token_out == "0x" + "00" * 20:
            raise GateFailure("LEG_ADDRESS_OR_TOKEN_INVALID", index=index)
        parsed.append(Leg(venue, pool, key, token_in, token_out, bool(direction), sqrt_limit, min_out))
        final_end = end
        expected_relative += end - leg_start
    if final_end != len(raw):
        raise GateFailure("ABI_TRAILING_OR_MISSING_DATA", expected_end=final_end, actual_length=len(raw))
    if amount_in <= 0 or min_profit <= 0 or token_quote == "0x" + "00" * 20:
        raise GateFailure("PLAN_AMOUNT_OR_QUOTE_INVALID")
    if parsed[0].token_in != token_quote:
        raise GateFailure("ROUTE_START_NOT_QUOTE_TOKEN")
    for left, right in zip(parsed, parsed[1:]):
        if left.token_out != right.token_in:
            raise GateFailure("ROUTE_DISCONTINUITY")
    if parsed[-1].token_out != token_quote:
        raise GateFailure("ROUTE_DOES_NOT_CLOSE_TO_QUOTE")
    return DecodedPlan(tuple(parsed), token_quote, amount_in, min_profit, deadline, max_block)


@dataclass(frozen=True)
class PreparedIntent:
    chain_id: int
    to: str
    owner: str
    value_wei: int
    calldata: str
    prepared_block: int
    prepared_block_hash: str
    prepared_unix_ns: int
    prepared_max_fee_per_gas_wei: int
    measured_gas: int
    gas_includes_l1: bool
    gas_evidence_sha256: str
    gas_evidence_path: str
    runtime_sha256: str
    tax_state: str
    tax_evidence_sha256: str | None
    tax_evidence_path: str | None
    kind: str = "arb"


def validate_prepared(intent: PreparedIntent, *, now_epoch: int | None = None) -> DecodedPlan:
    if type(intent.chain_id) is not int or intent.chain_id != CHAIN_ID:
        raise GateFailure("CHAIN_ID_MISMATCH", observed=intent.chain_id, expected=CHAIN_ID)
    if not isinstance(intent.to, str) or intent.to.lower() != CONTRACT:
        raise GateFailure("CONTRACT_TO_MISMATCH", observed=intent.to, expected=CONTRACT)
    if not isinstance(intent.owner, str) or intent.owner.lower() != EOA.lower():
        raise GateFailure("OWNER_IDENTITY_MISMATCH")
    if type(intent.value_wei) is not int or intent.value_wei != 0:
        raise GateFailure("TX_VALUE_MUST_BE_ZERO", observed=intent.value_wei)
    if intent.kind not in ("arb", "probe"):
        raise GateFailure("ATTEMPT_KIND_INVALID", kind=intent.kind)
    if intent.runtime_sha256 != RUNTIME_SHA256:
        raise GateFailure("RUNTIME_SHA_MISMATCH", observed=intent.runtime_sha256)
    if type(intent.prepared_block) is not int or intent.prepared_block < 0:
        raise GateFailure("PREPARED_BLOCK_INVALID")
    if not re.fullmatch(r"0x[0-9a-fA-F]{64}", intent.prepared_block_hash):
        raise GateFailure("PREPARED_BLOCK_HASH_INVALID")
    if intent.measured_gas <= 0 or intent.prepared_max_fee_per_gas_wei <= 0:
        raise GateFailure("GAS_OR_PREPARED_FEE_INVALID")
    if intent.gas_includes_l1 is not True:
        raise GateFailure("L1_GAS_ACCOUNTING_UNVERIFIED")
    plan = decode_arb_calldata(intent.calldata)
    if intent.tax_state != "known_zero_tax" or not intent.tax_evidence_path or not intent.tax_evidence_sha256:
        raise GateFailure("TAX_NOT_PROVEN_ZERO")
    gas_raw = _read_out_evidence(intent.gas_evidence_path, intent.gas_evidence_sha256, "GAS")
    tax_raw = _read_out_evidence(intent.tax_evidence_path, intent.tax_evidence_sha256, "TAX")
    try:
        gas_evidence = json.loads(gas_raw)
        tax_evidence = json.loads(tax_raw)
    except Exception:
        raise GateFailure("GAS_OR_TAX_EVIDENCE_JSON_INVALID") from None
    route_binding = [{"venue": leg.venue, "pool": leg.pool, "token_in": leg.token_in, "token_out": leg.token_out} for leg in plan.legs]
    expected_calldata_sha = sha256(bytes.fromhex(intent.calldata[2:]))
    expected_route_sha = sha256(canonical_json(route_binding))
    if (gas_evidence.get("measured_gas") != intent.measured_gas or gas_evidence.get("l1_included") is not True
            or gas_evidence.get("calldata_sha256") != expected_calldata_sha
            or gas_evidence.get("route_sha256") != expected_route_sha
            or intent.gas_includes_l1 is not True):
        raise GateFailure("GAS_EVIDENCE_NOT_BOUND_TO_CALldata_ROUTE_OR_L1", expected_route_sha=expected_route_sha)
    expected_tokens = sorted({plan.token_quote, *[leg.token_in for leg in plan.legs], *[leg.token_out for leg in plan.legs]})
    if (intent.tax_state != "known_zero_tax" or tax_evidence.get("state") != "known_zero_tax"
            or tax_evidence.get("covered_tokens") != expected_tokens):
        raise GateFailure("TAX_NOT_PROVEN_ZERO_FOR_DECODED_ROUTE", tokens=expected_tokens)
    if plan.max_block_number != intent.prepared_block + 1:
        raise GateFailure("MAX_BLOCK_NOT_PREPARED_N_PLUS_ONE", observed=plan.max_block_number, expected=intent.prepared_block + 1)
    epoch = int(time.time()) if now_epoch is None else now_epoch
    if plan.deadline <= epoch or plan.deadline > epoch + MAX_DEADLINE_SECONDS:
        raise GateFailure("DEADLINE_OUT_OF_BOUNDS", deadline=plan.deadline, now=epoch, max_delta=MAX_DEADLINE_SECONDS)
    return plan


def _read_out_evidence(path_value: str | None, expected_sha: str | None, label: str) -> bytes:
    if not isinstance(path_value, str) or not re.fullmatch(r"[0-9a-f]{64}", str(expected_sha)):
        raise GateFailure(label + "_EVIDENCE_REFERENCE_INVALID")
    path = Path(path_value)
    try:
        if path.is_symlink():
            raise GateFailure(label + "_EVIDENCE_SYMLINK_REJECTED")
        resolved = path.resolve(strict=True)
        if OUT.resolve() not in resolved.parents:
            raise GateFailure(label + "_EVIDENCE_OUTSIDE_OUT")
        info = resolved.stat(follow_symlinks=False)
        if not stat.S_ISREG(info.st_mode) or resolved.is_symlink():
            raise GateFailure(label + "_EVIDENCE_NOT_REGULAR")
        raw = resolved.read_bytes()
    except GateFailure:
        raise
    except Exception:
        raise GateFailure(label + "_EVIDENCE_MISSING_OR_UNREADABLE") from None
    actual = sha256(raw)
    if actual != expected_sha:
        raise GateFailure(label + "_EVIDENCE_SHA_MISMATCH", expected=expected_sha, observed=actual)
    return raw


def gas_limit_with_margin(measured_gas: int) -> int:
    if type(measured_gas) is not int or measured_gas <= 0:
        raise GateFailure("MEASURED_GAS_INVALID")
    return (measured_gas * 13 + 9) // 10


def effective_fee_cap(prepared_max_fee: int, current_base_fee: int) -> int:
    if type(prepared_max_fee) is not int or type(current_base_fee) is not int or prepared_max_fee <= 0 or current_base_fee <= 0:
        raise GateFailure("SIGN_FEE_INPUT_INVALID")
    if current_base_fee > prepared_max_fee:
        raise GateFailure("BASE_FEE_ABOVE_PREPARED_MAX_FEE", current_base_fee_wei=current_base_fee,
                          prepared_max_fee_wei=prepared_max_fee,
                          excess_wei=current_base_fee - prepared_max_fee)
    return min(prepared_max_fee, 3 * current_base_fee)


def required_min_profit(measured_gas: int, effective_max_fee: int) -> int:
    return gas_limit_with_margin(measured_gas) * effective_max_fee + MIN_PROFIT_RESERVE_WEI


@dataclass(frozen=True)
class BudgetHistory:
    day_spent_wei: int
    envelope_spent_wei: int
    balance_wei: int
    imported_history_sha256: str
    imported_history_fixture: str
    ledger_schema: str = HOST_LEDGER_SCHEMA
    rollback_spent_today_wei: int = 0
    consecutive_rollbacks: int = 0
    known_nonces: tuple[int, ...] = ()
    unresolved_unknown: bool = False

    def check_fixture(self) -> None:
        if self.imported_history_fixture != "synthetic-imported-history-test-only":
            raise GateFailure("HISTORIC_HOST_LEDGER_IMPORT_REQUIRED")
        if self.ledger_schema != HOST_LEDGER_SCHEMA:
            raise GateFailure("HOST_LEDGER_SCHEMA_UNKNOWN")
        if not re.fullmatch(r"[0-9a-f]{64}", self.imported_history_sha256):
            raise GateFailure("IMPORTED_HISTORY_SHA_INVALID")
        if self.day_spent_wei < 0 or self.envelope_spent_wei < self.day_spent_wei or self.balance_wei < 0:
            raise GateFailure("IMPORTED_HISTORY_COUNTER_INVALID")
        if self.unresolved_unknown or self.consecutive_rollbacks >= 10:
            raise GateFailure("HISTORIC_STOP_OR_UNKNOWN_FUSE")


@dataclass(frozen=True)
class BudgetApproval:
    price_bound_usd_micros_per_native: int | None = None
    daily_gas_cap_wei: int | None = None
    rollback_cap_wei: int | None = None
    price_source_sha256: str | None = None
    level1_approval_ref: str | None = None
    valid_from_utc: str | None = None
    valid_through_utc: str | None = None


def require_usd_wei_approval(approval: BudgetApproval, *, now_utc: str | None = None) -> dict[str, int]:
    fields = (
        approval.price_bound_usd_micros_per_native,
        approval.daily_gas_cap_wei,
        approval.rollback_cap_wei,
        approval.price_source_sha256,
        approval.level1_approval_ref,
        approval.valid_from_utc,
        approval.valid_through_utc,
    )
    if any(value is None for value in fields):
        raise GateFailure("USD_NATIVE_WEI_APPROVAL_FIELDS_MISSING")
    price = int(approval.price_bound_usd_micros_per_native)
    if price <= 0 or not re.fullmatch(r"[0-9a-f]{64}", str(approval.price_source_sha256)):
        raise GateFailure("USD_PRICE_BOUND_INVALID")
    if not str(approval.level1_approval_ref).strip():
        raise GateFailure("LEVEL1_APPROVAL_REFERENCE_INVALID")
    from datetime import datetime, timezone

    now = now_utc or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    if not (str(approval.valid_from_utc) <= now <= str(approval.valid_through_utc)):
        raise GateFailure("USD_NATIVE_WEI_APPROVAL_OUTSIDE_VALIDITY")
    expected_daily = (2 * 10**24) // price
    expected_rollback = (10**24) // price
    if approval.daily_gas_cap_wei != expected_daily or approval.rollback_cap_wei != expected_rollback:
        raise GateFailure("USD_NATIVE_WEI_APPROVED_CAP_FORMULA_MISMATCH", expected_daily=expected_daily, expected_rollback=expected_rollback)
    return {"daily_gas_cap_wei": expected_daily, "rollback_cap_wei": expected_rollback}


def budget_ceiling(intent: PreparedIntent, history: BudgetHistory, worst_case_cost_wei: int, approval: BudgetApproval | None) -> dict[str, int]:
    history.check_fixture()
    if intent.kind == "arb":
        one_attempt = ARB_SINGLE_CAP_WEI
    else:
        one_attempt = PROBE_SINGLE_CAP_WEI
    day_remaining = max(0, DAY_CAP_WEI - history.day_spent_wei)
    envelope_remaining = max(0, ENVELOPE_CAP_WEI - history.envelope_spent_wei)
    balance_above_floor = max(0, history.balance_wei - FLOOR_WEI)
    caps = [one_attempt, day_remaining, envelope_remaining, balance_above_floor]
    if approval is not None:
        usd_caps = require_usd_wei_approval(approval)
        caps.append(usd_caps["daily_gas_cap_wei"])
        rollback_cap = usd_caps["rollback_cap_wei"]
        if history.rollback_spent_today_wei > rollback_cap:
            raise GateFailure("ROLLBACK_USD_NATIVE_CAP_EXCEEDED", spent=history.rollback_spent_today_wei, cap=rollback_cap)
    cap = min(caps)
    if worst_case_cost_wei > cap:
        raise GateFailure("NATIVE_WEI_BUDGET_CAP_EXCEEDED", cost=worst_case_cost_wei, cap=cap, caps=caps)
    return {"cost_wei": worst_case_cost_wei, "effective_cap_wei": cap, "single_cap_wei": one_attempt,
            "day_remaining_wei": day_remaining, "envelope_remaining_wei": envelope_remaining,
            "balance_above_floor_wei": balance_above_floor}


def proposal_cap_wei(usd_budget: int, price_bound_usd_micros_per_native: int | None) -> int | None:
    if price_bound_usd_micros_per_native is None or price_bound_usd_micros_per_native <= 0:
        return None
    return (usd_budget * 10**24) // price_bound_usd_micros_per_native


class StopProbe(Protocol):
    def check(self, boundary: str) -> None: ...


class FileStopProbe:
    def __init__(self, paths: tuple[Path, ...]):
        for path in paths:
            if path.is_symlink() or (OUT.resolve() not in path.resolve().parents):
                raise GateFailure("STOP_EVIDENCE_PATH_OUTSIDE_OUT")
        self.paths = paths

    def check(self, boundary: str) -> None:
        found: list[str] = []
        unknown: list[str] = []
        for path in self.paths:
            try:
                path.lstat()
                found.append(path.name)
            except FileNotFoundError:
                continue
            except OSError as exc:
                unknown.append(type(exc).__name__)
        if found or unknown:
            raise GateFailure("STOP_OR_STATUS_UNKNOWN", boundary=boundary, found=found, unknown=unknown)


class WalletLock:
    def __init__(self, path: Path):
        self.path = path
        self.fd: int | None = None
        self.held = False

    def __enter__(self) -> "WalletLock":
        if self.path.resolve().parent != OUT.resolve() and OUT.resolve() not in self.path.resolve().parents:
            raise GateFailure("TEST_LOCK_PATH_OUTSIDE_OUT")
        try:
            st = self.path.stat(follow_symlinks=False)
        except OSError:
            raise GateFailure("TEST_LOCK_FILE_MISSING") from None
        if not stat.S_ISREG(st.st_mode) or self.path.is_symlink():
            raise GateFailure("TEST_LOCK_FILE_INVALID")
        self.fd = os.open(self.path, os.O_RDWR | getattr(os, "O_NOFOLLOW", 0))
        fst = os.fstat(self.fd)
        if (st.st_dev, st.st_ino) != (fst.st_dev, fst.st_ino):
            os.close(self.fd)
            self.fd = None
            raise GateFailure("TEST_LOCK_INODE_CHANGED")
        try:
            fcntl.flock(self.fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            os.close(self.fd)
            self.fd = None
            raise GateFailure("WALLET_LOCK_BUSY") from None
        self.held = True
        return self

    def __exit__(self, *_: Any) -> bool:
        if self.fd is not None:
            os.close(self.fd)
        self.held = False
        return False


class AttemptJournal:
    def __init__(self, path: Path):
        resolved = path.resolve()
        if OUT.resolve() not in resolved.parents:
            raise GateFailure("ATTEMPT_JOURNAL_PATH_OUTSIDE_OUT")
        if path.is_symlink():
            raise GateFailure("ATTEMPT_JOURNAL_SYMLINK_REJECTED")
        self.path = path

    def _read(self) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
        if self.path.is_symlink():
            raise GateFailure("ATTEMPT_JOURNAL_SYMLINK_REJECTED")
        try:
            raw = self.path.read_bytes()
        except FileNotFoundError:
            self._counts = {"arb": 0, "probe": 0}
            self._reserved_nonces = set()
            self._pending = {}
            self._stopped = False
            return [], {}
        if not raw or not raw.endswith(b"\n"):
            raise GateFailure("ATTEMPT_JOURNAL_EMPTY_OR_TORN")
        events: list[dict[str, Any]] = []
        pending: dict[str, dict[str, Any]] = {}
        previous: str | None = None
        seen_ids: set[str] = set()
        reservations: dict[str, dict[str, Any]] = {}
        reserved_nonces: set[int] = set()
        counts = {"arb": 0, "probe": 0}
        stopped = False
        try:
            for line in raw.splitlines():
                event = json.loads(line)
                if not isinstance(event, dict) or event.get("schema") != JOURNAL_SCHEMA or event.get("seq") != len(events):
                    raise ValueError("schema_or_sequence")
                claimed = event.get("event_sha256")
                body = {key: value for key, value in event.items() if key != "event_sha256"}
                if event.get("previous_event_sha256") != previous or claimed != sha256(canonical_json(body)):
                    raise ValueError("hash_chain")
                kind = event.get("kind")
                attempt_id = event.get("attempt_id")
                if event.get("event") == "attempt":
                    nonce = event.get("nonce")
                    if kind not in counts or not isinstance(attempt_id, str) or attempt_id in seen_ids or type(nonce) is not int or nonce < 0:
                        raise ValueError("attempt_fields")
                    seen_ids.add(attempt_id)
                    counts[kind] += 1
                    reserved_nonces.add(nonce)
                    reservations[attempt_id] = event
                    pending[attempt_id] = event
                elif event.get("event") in ("unknown", "submitted"):
                    if attempt_id not in pending:
                        raise ValueError("transition_without_attempt")
                    pending[attempt_id] = event
                elif event.get("event") in ("aborted", "settled"):
                    if attempt_id not in pending:
                        raise ValueError("terminal_without_attempt")
                    if event.get("event") == "settled":
                        actual_fee = event.get("actual_fee_wei")
                        if type(actual_fee) is not int or actual_fee < 0 or actual_fee > reservations[attempt_id].get("max_cost_wei", -1):
                            raise ValueError("settlement_fee_invalid")
                    del pending[attempt_id]
                elif event.get("event") == "stop":
                    stopped = True
                else:
                    raise ValueError("event_unknown")
                events.append(event)
                previous = claimed
        except Exception:
            raise GateFailure("ATTEMPT_JOURNAL_SCHEMA_HASH_OR_TRANSITION_INVALID") from None
        self._counts = counts
        self._reserved_nonces = reserved_nonces
        self._pending = pending
        self._stopped = stopped
        return events, pending

    def state(self) -> dict[str, Any]:
        events, pending = self._read()
        return {"events": events, "pending": pending, "counts": dict(self._counts), "reserved_nonces": set(self._reserved_nonces),
                "stopped": self._stopped}

    def append(self, event_name: str, **fields: Any) -> dict[str, Any]:
        events, _ = self._read() if self.path.exists() else ([], {})
        prior = events[-1].get("event_sha256") if events else None
        event = {"schema": JOURNAL_SCHEMA, "seq": len(events), "event": event_name, **fields, "previous_event_sha256": prior}
        event["event_sha256"] = sha256(canonical_json(event))
        data = canonical_json(event) + b"\n"
        fd = os.open(self.path, os.O_WRONLY | os.O_APPEND | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600)
        with os.fdopen(fd, "ab") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        return event

    def reserve(self, *, kind: str, nonce: int, max_cost_wei: int) -> str:
        state = self.state()
        if state["stopped"]:
            raise GateFailure("PERMANENT_STOP_LATCHED")
        if state["pending"]:
            raise GateFailure("OPEN_OR_UNKNOWN_RESERVATION_PRESENT", count=len(state["pending"]))
        if nonce in state["reserved_nonces"]:
            raise GateFailure("DUPLICATE_NONCE_ATTEMPT", nonce=nonce)
        if kind not in ("arb", "probe"):
            raise GateFailure("ATTEMPT_KIND_INVALID", kind=kind)
        if state["counts"][kind] >= MAX_ATTEMPTS_PER_KIND:
            raise GateFailure("ATTEMPT_CAP_REACHED", kind=kind, count=state["counts"][kind], cap=MAX_ATTEMPTS_PER_KIND)
        attempt_id = f"t422-{kind}-{time.time_ns()}-{len(state['events'])}"
        self.append("attempt", attempt_id=attempt_id, kind=kind, nonce=nonce, max_cost_wei=max_cost_wei, registered_unix_ns=time.time_ns())
        return attempt_id


@dataclass(frozen=True)
class CurrentSnapshot:
    chain_id: int
    latest_nonce: int
    pending_nonce: int
    balance_wei: int
    block_number: int
    block_hash: str
    base_fee_wei: int
    runtime_sha256: str
    owner: str


class OfflineRpcAdapter:
    """In-memory JSON-RPC fixture. It has no socket or URL support."""
    def __init__(self, values: dict[tuple[str, bytes], Any], *, fault_method: str | None = None,
                 fault: str | None = None):
        self.values = values
        self.fault_method = fault_method
        self.fault = fault
        self.calls: list[tuple[str, bytes]] = []
        self._sequence_index: dict[tuple[str, bytes], int] = {}
        self.sleeper: Callable[[float], None] = lambda _seconds: None

    def bind_submission(self, tx_hash: str, transaction: dict[str, Any], *, actual_fee_rate: int = 1_500_000_000,
                        actual_profit_wei: int = 500_000_000_000_000, receipt_present: bool = True) -> None:
        nonce = int(transaction["nonce"])
        gas_used = int(transaction["gas"] * 10 // 13)
        gas_used = max(1, gas_used)
        fee = gas_used * actual_fee_rate
        event_topic = "0x" + __import__("eth_utils").keccak(text="ArbExecutedN(uint256,uint256,uint256)").hex()
        event_data = "0x" + "".join(value.to_bytes(32, "big").hex() for value in (
            len(decode_arb_calldata(transaction["data"]).legs),
            decode_arb_calldata(transaction["data"]).amount_in,
            actual_profit_wei,
        ))
        receipt = {
            "transactionHash": tx_hash, "blockNumber": "0x64", "blockHash": "0x" + "10" * 32,
            "status": "0x1", "gasUsed": hex(gas_used), "effectiveGasPrice": hex(actual_fee_rate),
            "logs": [{"address": CONTRACT, "topics": [event_topic], "data": event_data}],
        }
        tx = {"hash": tx_hash, "from": EOA, "to": CONTRACT, "nonce": hex(nonce), "value": "0x0",
              "input": transaction["data"], "blockHash": receipt["blockHash"], "blockNumber": receipt["blockNumber"]}
        self.values[("eth_getTransactionReceipt", canonical_json([tx_hash]))] = receipt if receipt_present else None
        self.values[("eth_getTransactionByHash", canonical_json([tx_hash]))] = tx
        self.values[("eth_getBlockByNumber", canonical_json(["0x64", False]))] = {
            "number": "0x64", "hash": receipt["blockHash"], "baseFeePerGas": "0x3b9aca00"}
        self.values[("eth_blockNumber", canonical_json([]))] = "0x72"
        latest_nonce_key = ("eth_getTransactionCount", canonical_json([EOA, "latest"]))
        self.values[latest_nonce_key] = [hex(nonce), hex(nonce + 1)]
        self._sequence_index[latest_nonce_key] = 1
        balance_key = ("eth_getBalance", canonical_json([EOA, "latest"]))
        initial_balance = 2 * 10**18
        self.values[balance_key] = [hex(initial_balance), hex(initial_balance - fee)]
        self._sequence_index[balance_key] = 1
        self.synthetic_actual_fee_wei = fee
        self.synthetic_actual_profit_wei = actual_profit_wei

    def call(self, method: str, params: list[Any]) -> Any:
        encoded_params = canonical_json(params)
        key = (method, encoded_params)
        self.calls.append(key)
        if method == self.fault_method:
            if self.fault == "reject":
                raise GateFailure("RPC_JSONRPC_REJECT_NO_RETRY", method=method)
            if self.fault == "timeout":
                raise GateFailure("RPC_TIMEOUT_NO_RETRY", method=method)
        if key not in self.values:
            raise GateFailure("RPC_FIXTURE_METHOD_UNEXPECTED", method=method, params_sha256=sha256(encoded_params))
        value = self.values[key]
        if isinstance(value, list):
            index = self._sequence_index.get(key, 0)
            self._sequence_index[key] = index + 1
            return value[min(index, len(value) - 1)]
        return value


def _rpc_int(value: Any, field: str) -> int:
    if not isinstance(value, str) or not re.fullmatch(r"0x[0-9a-fA-F]+", value):
        raise GateFailure("RPC_HEX_FIELD_INVALID", field=field)
    return int(value, 16)


def _owner_selector() -> str:
    from eth_utils import keccak
    return "0x" + keccak(text="owner()")[:4].hex()


def read_pre_sign_snapshot(rpc: Any, intent: PreparedIntent, history: BudgetHistory, *, now_unix_ns: int | None = None) -> CurrentSnapshot:
    history.check_fixture()
    now_ns = time.time_ns() if now_unix_ns is None else now_unix_ns
    age = now_ns - intent.prepared_unix_ns
    if age < 0 or age > MAX_PRE_SIGN_AGE_NS:
        raise GateFailure("SIGNING_SNAPSHOT_STALE", age_ns=age, max_age_ns=MAX_PRE_SIGN_AGE_NS)
    chain = _rpc_int(rpc.call("eth_chainId", []), "chainId")
    if chain != CHAIN_ID:
        raise GateFailure("RPC_CHAIN_ID_MISMATCH", observed=chain, expected=CHAIN_ID)
    latest = _rpc_int(rpc.call("eth_getTransactionCount", [EOA, "latest"]), "nonce_latest")
    pending = _rpc_int(rpc.call("eth_getTransactionCount", [EOA, "pending"]), "nonce_pending")
    balance = _rpc_int(rpc.call("eth_getBalance", [EOA, "latest"]), "balance")
    block = rpc.call("eth_getBlockByNumber", ["latest", False])
    if not isinstance(block, dict):
        raise GateFailure("LATEST_BLOCK_UNKNOWN")
    block_number = _rpc_int(block.get("number"), "block_number")
    block_hash = block.get("hash")
    base_fee = _rpc_int(block.get("baseFeePerGas"), "base_fee")
    if not isinstance(block_hash, str) or not re.fullmatch(r"0x[0-9a-fA-F]{64}", block_hash):
        raise GateFailure("LATEST_BLOCK_HASH_INVALID")
    gap = block_number - intent.prepared_block
    if gap < 0 or gap > MAX_PRE_SIGN_BLOCK_GAP or block_number > intent.prepared_block + 1:
        raise GateFailure("SIGNING_BLOCK_GAP_EXCEEDED", gap=gap, max_gap=MAX_PRE_SIGN_BLOCK_GAP)
    prepared_block = rpc.call("eth_getBlockByNumber", [hex(intent.prepared_block), False])
    if not isinstance(prepared_block, dict) or str(prepared_block.get("hash", "")).lower() != intent.prepared_block_hash.lower():
        raise GateFailure("PREPARED_BLOCK_NOT_CANONICAL")
    latest_again = rpc.call("eth_getBlockByNumber", [hex(block_number), False])
    if not isinstance(latest_again, dict) or str(latest_again.get("hash", "")).lower() != block_hash.lower():
        raise GateFailure("LATEST_BLOCK_CANONICAL_HASH_CHANGED")
    code = rpc.call("eth_getCode", [CONTRACT, hex(block_number)])
    if not isinstance(code, str) or not re.fullmatch(r"0x(?:[0-9a-fA-F]{2})*", code):
        raise GateFailure("CONTRACT_CODE_HEX_INVALID")
    code_hash = sha256(bytes.fromhex(code[2:]))
    if code_hash != RUNTIME_SHA256:
        raise GateFailure("CONTRACT_RUNTIME_SHA_MISMATCH", observed=code_hash, expected=RUNTIME_SHA256)
    owner_data = _owner_selector()
    owner_result = rpc.call("eth_call", [{"to": CONTRACT, "data": owner_data}, hex(block_number)])
    if not isinstance(owner_result, str) or not re.fullmatch(r"0x[0-9a-fA-F]{64}", owner_result):
        raise GateFailure("OWNER_CALL_RESULT_INVALID")
    owner_value = int(owner_result, 16)
    if owner_value >> 160:
        raise GateFailure("OWNER_RESULT_PADDING_INVALID")
    owner = "0x" + owner_value.to_bytes(32, "big")[-20:].hex()
    if owner.lower() != EOA.lower():
        raise GateFailure("CONTRACT_OWNER_MISMATCH", observed=owner, expected=EOA)
    if latest != pending or latest in history.known_nonces:
        raise GateFailure("NONCE_DUPLICATE_OR_PENDING", latest=latest, pending=pending)
    if history.unresolved_unknown:
        raise GateFailure("HISTORIC_UNKNOWN_RESERVATION_PRESENT")
    return CurrentSnapshot(chain, latest, pending, balance, block_number, block_hash, base_fee, code_hash, owner)


def canonical_wait(rpc: OfflineRpcAdapter, tx_hash: str, *, timeout_s: float = 60.0, receipt_timeout_s: float = 15.0,
                   max_reads: int = 60, sleeper: Callable[[float], None] = time.sleep) -> dict[str, Any]:
    started = time.monotonic()
    overall = started + timeout_s
    receipt_deadline = min(started + receipt_timeout_s, overall)
    reads = 0
    receipt = None
    while time.monotonic() < receipt_deadline and reads < max_reads:
        receipt = rpc.call("eth_getTransactionReceipt", [tx_hash])
        reads += 1
        if receipt is not None:
            break
        sleeper(min(0.3, max(0.0, receipt_deadline - time.monotonic())))
    if receipt is None:
        raise GateFailure("RECEIPT_NULL_BOUNDED_UNKNOWN_NO_RETRY", reads=reads, deadline_seconds=receipt_timeout_s)
    if reads + 3 > max_reads:
        raise GateFailure("RECEIPT_CONFIRMATION_READ_BUDGET_EXHAUSTED", reads=reads, max_reads=max_reads)
    while time.monotonic() < overall and reads + 3 <= max_reads:
        tx = rpc.call("eth_getTransactionByHash", [tx_hash]); reads += 1
        block = rpc.call("eth_getBlockByNumber", [receipt["blockNumber"], False]); reads += 1
        head = _rpc_int(rpc.call("eth_blockNumber", []), "head_number"); reads += 1
        receipt_block = _rpc_int(receipt.get("blockNumber"), "receipt_block")
        if not isinstance(block, dict) or block.get("hash", "").lower() != str(receipt.get("blockHash", "")).lower():
            raise GateFailure("RECEIPT_REORG_OR_NONCANONICAL")
        if head - receipt_block + 1 >= 15:
            return {"receipt": receipt, "tx": tx, "receipt_block": block, "head_number": head,
                    "confirmations": head - receipt_block + 1, "reads": reads}
        sleeper(min(0.3, max(0.0, overall - time.monotonic())))
    raise GateFailure("CANONICAL_15_CONFIRMATIONS_UNKNOWN_NO_RETRY", reads=reads, required_confirmations=15)


def verify_arb_receipt(closeout: dict[str, Any], *, tx_hash: str, intent: PreparedIntent, decoded: DecodedPlan,
                       nonce: int, gas_limit: int, reserved_cost_wei: int) -> dict[str, int | bool]:
    receipt = closeout["receipt"]
    tx = closeout["tx"]
    block = closeout["receipt_block"]
    if not isinstance(tx, dict) or not isinstance(receipt, dict):
        raise GateFailure("RECEIPT_OR_TX_MISSING")
    if str(receipt.get("transactionHash", "")).lower() != tx_hash.lower() or str(tx.get("hash", "")).lower() != tx_hash.lower():
        raise GateFailure("RECEIPT_TXHASH_BINDING_MISMATCH")
    if str(receipt.get("blockHash", "")).lower() != str(block.get("hash", "")).lower():
        raise GateFailure("RECEIPT_CANONICAL_HASH_MISMATCH")
    if str(tx.get("blockHash", "")).lower() != str(receipt.get("blockHash", "")).lower():
        raise GateFailure("TX_CANONICAL_HASH_MISMATCH")
    tx_nonce = _rpc_int(tx.get("nonce"), "tx_nonce")
    tx_value = _rpc_int(tx.get("value"), "tx_value")
    if (str(tx.get("from", "")).lower() != EOA.lower() or str(tx.get("to", "")).lower() != CONTRACT
            or tx_nonce != nonce or tx_value != 0 or str(tx.get("input", "")).lower() != intent.calldata.lower()):
        raise GateFailure("CANONICAL_TX_IDENTITY_MISMATCH")
    status = _rpc_int(receipt.get("status"), "receipt_status")
    if status not in (0, 1):
        raise GateFailure("RECEIPT_STATUS_INVALID", status=status)
    gas_used = _rpc_int(receipt.get("gasUsed"), "receipt_gas_used")
    effective_price = _rpc_int(receipt.get("effectiveGasPrice"), "receipt_effective_gas_price")
    actual_fee = gas_used * effective_price
    if gas_used <= 0 or gas_used > gas_limit or actual_fee > reserved_cost_wei:
        raise GateFailure("ACTUAL_FEE_EXCEEDS_RESERVED_MAX", gas_used=gas_used, gas_limit=gas_limit,
                          actual_fee_wei=actual_fee, reserved_cost_wei=reserved_cost_wei)
    actual_profit = 0
    if status == 1:
        topic = "0x" + __import__("eth_utils").keccak(text="ArbExecutedN(uint256,uint256,uint256)").hex()
        events = [log for log in receipt.get("logs", []) if str(log.get("address", "")).lower() == CONTRACT
                  and log.get("topics") == [topic]]
        if len(events) != 1:
            raise GateFailure("ARB_EXECUTION_EVENT_COUNT_INVALID", event_count=len(events))
        data = events[0].get("data")
        if not isinstance(data, str) or not re.fullmatch(r"0x[0-9a-fA-F]{192}", data):
            raise GateFailure("ARB_EXECUTION_EVENT_DATA_INVALID")
        words = [int(data[2 + index * 64:2 + (index + 1) * 64], 16) for index in range(3)]
        if words[0] != len(decoded.legs) or words[1] != decoded.amount_in:
            raise GateFailure("ARB_EXECUTION_EVENT_PLAN_BINDING_MISMATCH")
        actual_profit = words[2]
        if actual_profit < decoded.min_profit:
            raise GateFailure("ACTUAL_PROFIT_BELOW_CALldata_MIN_PROFIT", actual_profit_wei=actual_profit,
                              min_profit_wei=decoded.min_profit, delta_wei=actual_profit - decoded.min_profit)
    net_profit = actual_profit - actual_fee
    return {"actual_fee_wei": actual_fee, "gas_used": gas_used, "effective_gas_price_wei": effective_price,
            "actual_profit_wei": actual_profit, "net_profit_wei": net_profit, "reverted": status == 0,
            "status": status}


class Signer(Protocol):
    address: str
    def sign_transaction(self, transaction: dict[str, Any]) -> bytes: ...


class LoopbackSubmitAdapter:
    """R2 SubmitTransport wrapper whose only socket destination is 127.0.0.1."""
    def __init__(self, port: int, path: str = "/submit"):
        if type(port) is not int or not 1 <= port <= 65535 or not path.startswith("/"):
            raise GateFailure("LOOPBACK_DESTINATION_INVALID")
        self.port = port
        self.path = path
        self.calls = 0
        self.last_metadata: dict[str, Any] | None = None
        self._transport = R2Submitter(R2_SENDER, post=self._post)

    def _post(self, url: str, body: bytes, headers: dict[str, str]) -> bytes:
        if url != R2_SENDER.OFFICIAL_URL:
            raise GateFailure("AUDITED_SUBMIT_ROUTE_BINDING_MISMATCH")
        if headers.get("User-Agent") != USER_AGENT:
            raise GateFailure("AUDITED_USER_AGENT_BINDING_MISMATCH")
        self.calls += 1
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=8.0)
        try:
            connection.request("POST", self.path, body=body, headers=headers)
            response = connection.getresponse()
            raw = response.read(2 * 1024 * 1024 + 1)
            if response.status != 200:
                raise GateFailure("LOOPBACK_HTTP_STATUS", status=response.status)
            request = json.loads(body)
            self.last_metadata = {"method": request.get("method"), "id": request.get("id"), "user_agent": headers.get("User-Agent"), "status": response.status}
            return raw
        except GateFailure:
            raise
        except Exception as exc:
            raise GateFailure("LOOPBACK_TRANSPORT_UNKNOWN_NO_RETRY", error_type=type(exc).__name__) from None
        finally:
            connection.close()

    def submit_once(self, raw_transaction: bytes) -> str:
        try:
            return self._transport.submit_once(raw_transaction)
        except Exception:
            raise GateFailure("AUDITED_SUBMIT_UNKNOWN_NO_RETRY") from None


@dataclass(frozen=True)
class SendResult:
    tx_hash: str
    attempt_id: str
    nonce: int
    cost_cap_wei: int
    effective_fee_wei: int
    required_min_profit_wei: int
    decoded: DecodedPlan
    synthetic_signer_address: str
    submit_calls: int
    worst_case_cost_wei: int
    actual_fee_wei: int
    actual_profit_wei: int
    net_profit_wei: int
    confirmations: int
    gas_used: int


class OfflineHarness:
    """Test-only sign/send path. Constructor rejects all non-test mode use."""
    def __init__(self, *, test_only: bool):
        if test_only is not True:
            raise GateFailure("LIVE_SIGNER_CONSTRUCTION_DISABLED")
        self.test_only = True

    def send_once(self, *, intent: PreparedIntent, rpc: Any, history: BudgetHistory, journal: AttemptJournal,
                  lock: WalletLock, stop_probe: StopProbe, signer: Signer, transport: LoopbackSubmitAdapter,
                  approval: BudgetApproval | None = None, now_epoch: int | None = None,
                  now_unix_ns: int | None = None) -> SendResult:
        if not isinstance(transport, LoopbackSubmitAdapter):
            raise GateFailure("NON_LOOPBACK_TRANSPORT_REJECTED")
        if not isinstance(rpc, OfflineRpcAdapter):
            raise GateFailure("NON_FIXTURE_RPC_REJECTED")
        decoded = validate_prepared(intent, now_epoch=now_epoch)
        history.check_fixture()
        stop_probe.check("before_lock_and_reservation")
        with lock:
            snapshot = read_pre_sign_snapshot(rpc, intent, history, now_unix_ns=now_unix_ns)
            fee = effective_fee_cap(intent.prepared_max_fee_per_gas_wei, snapshot.base_fee_wei)
            needed_profit = required_min_profit(intent.measured_gas, fee)
            if decoded.min_profit < needed_profit:
                raise GateFailure("MIN_PROFIT_BELOW_SIGN_TIME_FEE_FLOOR", min_profit=decoded.min_profit, required=needed_profit,
                                  delta_wei=decoded.min_profit - needed_profit)
            gas_limit = gas_limit_with_margin(intent.measured_gas)
            worst_case = gas_limit * fee
            budget = budget_ceiling(intent, history, worst_case, approval)
            attempt_id = journal.reserve(kind=intent.kind, nonce=snapshot.latest_nonce, max_cost_wei=worst_case)
            try:
                stop_probe.check("before_sign")
            except GateFailure as exc:
                journal.append("aborted", attempt_id=attempt_id, reason="STOP", boundary="before_sign", code=exc.code)
                journal.append("stop", reason="STOP", boundary="before_sign", code=exc.code)
                raise
            try:
                transaction = build_signing_dict(chain_id=CHAIN_ID, from_address=EOA, nonce=snapshot.latest_nonce,
                                                 to_address=to_checksum_address(CONTRACT), value_wei=0,
                                                 calldata=intent.calldata, gas_limit=gas_limit,
                                                 max_fee_per_gas_wei=fee, priority_fee_per_gas_wei=0)
            except Exception:
                journal.append("aborted", attempt_id=attempt_id, reason="SIGNING_FIELDS_INVALID")
                raise GateFailure("SIGNING_FIELDS_INVALID") from None
            try:
                raw_transaction = signer.sign_transaction(transaction)
            except Exception as exc:
                error_type = type(exc).__name__
                journal.append("aborted", attempt_id=attempt_id, reason="SIGN_FAILURE", error_type=error_type)
                raise GateFailure("SIGN_FAILURE_REDACTED", error_type=error_type) from None
            if not isinstance(raw_transaction, bytes) or len(raw_transaction) == 0:
                journal.append("aborted", attempt_id=attempt_id, reason="SIGNATURE_EMPTY")
                raise GateFailure("SIGNED_TRANSACTION_BYTES_INVALID")
            try:
                stop_probe.check("before_broadcast_reservation")
            except GateFailure as exc:
                journal.append("aborted", attempt_id=attempt_id, reason="STOP", boundary="before_broadcast_reservation", code=exc.code)
                journal.append("stop", reason="STOP", boundary="before_broadcast_reservation", code=exc.code)
                raise
            journal.append("unknown", attempt_id=attempt_id, registered_unix_ns=time.time_ns(), max_cost_wei=worst_case)
            try:
                tx_hash = transport.submit_once(raw_transaction)
            except GateFailure as exc:
                journal.append("stop", reason="SUBMIT_UNKNOWN", attempt_id=attempt_id, code=exc.code)
                raise
            journal.append("submitted", attempt_id=attempt_id, tx_hash=tx_hash, accepted_unix_ns=time.time_ns())
            try:
                rpc.bind_submission(tx_hash, transaction)
                closeout = canonical_wait(rpc, tx_hash, max_reads=60, sleeper=rpc.sleeper)
                settlement = verify_arb_receipt(closeout, tx_hash=tx_hash, intent=intent, decoded=decoded,
                                                 nonce=snapshot.latest_nonce, gas_limit=gas_limit,
                                                 reserved_cost_wei=worst_case)
                nonce_after = _rpc_int(rpc.call("eth_getTransactionCount", [EOA, "latest"]), "nonce_after")
                balance_after = _rpc_int(rpc.call("eth_getBalance", [EOA, "latest"]), "balance_after")
                if nonce_after != snapshot.latest_nonce + 1:
                    raise GateFailure("CLOSEOUT_NONCE_DELTA_MISMATCH", before=snapshot.latest_nonce, after=nonce_after)
                balance_delta = snapshot.balance_wei - balance_after
                if balance_delta != settlement["actual_fee_wei"]:
                    raise GateFailure("CLOSEOUT_BALANCE_FEE_DELTA_MISMATCH", balance_delta_wei=balance_delta,
                                      actual_fee_wei=settlement["actual_fee_wei"],
                                      delta_wei=balance_delta - int(settlement["actual_fee_wei"]))
                journal.append("settled", attempt_id=attempt_id, tx_hash=tx_hash,
                               actual_fee_wei=settlement["actual_fee_wei"], gas_used=settlement["gas_used"],
                               effective_gas_price_wei=settlement["effective_gas_price_wei"],
                               actual_profit_wei=settlement["actual_profit_wei"], net_profit_wei=settlement["net_profit_wei"],
                               reverted=settlement["reverted"], confirmations=closeout["confirmations"],
                               nonce_after=nonce_after, balance_delta_wei=balance_delta)
                if settlement["net_profit_wei"] <= 0 or settlement["reverted"]:
                    journal.append("stop", reason="NET_LOSS_OR_REVERT", attempt_id=attempt_id,
                                   net_profit_wei=settlement["net_profit_wei"], reverted=settlement["reverted"])
                    raise GateFailure("NET_LOSS_OR_REVERT_PERMANENT_STOP", net_profit_wei=settlement["net_profit_wei"],
                                      reverted=settlement["reverted"])
            except GateFailure as exc:
                if exc.code != "NET_LOSS_OR_REVERT_PERMANENT_STOP":
                    journal.append("stop", reason="CLOSEOUT_UNKNOWN", attempt_id=attempt_id, code=exc.code)
                raise
            return SendResult(tx_hash, attempt_id, snapshot.latest_nonce, budget["effective_cap_wei"], fee,
                              needed_profit, decoded, signer.address, transport.calls, worst_case,
                              int(settlement["actual_fee_wei"]), int(settlement["actual_profit_wei"]),
                              int(settlement["net_profit_wei"]), int(closeout["confirmations"]),
                              int(settlement["gas_used"]))


def live_scope_predicates(values: dict[str, bool]) -> dict[str, Any]:
    raise GateFailure("FILE_BACKED_EVIDENCE_MANIFEST_REQUIRED")


def classify_sample_bin(name: str, rows: list[dict[str, Any]], *, minimum_n: int = 3) -> dict[str, Any]:
    n = len(rows)
    denominator = sum(1 for row in rows if row.get("eligible") is True)
    degenerate = n < minimum_n or denominator < minimum_n
    included = not degenerate
    pass_n = sum(1 for row in rows if row.get("pass") is True and row.get("eligible") is True)
    rate_num = pass_n if denominator else 0
    rate_den = denominator if denominator else 0
    return {"name": name, "n": n, "denominator": denominator, "required_n": minimum_n,
            "status": "DEGENERATE" if degenerate else "MEASURED", "aggregate_included": included,
            "rate_numerator": rate_num, "rate_denominator": rate_den}


def aggregate_bins(bins: list[dict[str, Any]]) -> dict[str, Any]:
    included = [item for item in bins if item.get("aggregate_included") is True]
    degenerate = [item for item in bins if item.get("status") == "DEGENERATE"]
    numerator = sum(int(item["rate_numerator"]) for item in included)
    denominator = sum(int(item["rate_denominator"]) for item in included)
    if denominator == 0:
        return {"status": "DEGENERATE", "aggregate_included": False, "numerator": numerator, "denominator": denominator,
                "excluded_bins": [item["name"] for item in degenerate]}
    return {"status": "MEASURED", "aggregate_included": True, "numerator": numerator, "denominator": denominator,
            "rate": numerator / denominator, "excluded_bins": [item["name"] for item in degenerate]}


def computed_scope_report(values: dict[str, bool], sample_rows: list[dict[str, Any]]) -> dict[str, Any]:
    live = live_scope_predicates(values)
    sample_bin = classify_sample_bin("synthetic_sender_vectors", sample_rows)
    aggregate = aggregate_bins([sample_bin])
    return {"live": live, "synthetic_test_sample": sample_bin, "aggregate": aggregate,
            "negative_result_acceptable": True, "negative_result_expected_until_prerequisites": not live["live_enabled"]}


def main() -> int:
    from r7_batch import main as batch_main
    return batch_main()


if __name__ == "__main__":
    raise SystemExit(main())
