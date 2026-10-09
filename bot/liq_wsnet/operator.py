"""User-only LiqWsNet operator path. Importing this module performs no I/O."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Callable
from uuid import uuid4
import fcntl
import hashlib
import json
import math
import os
import re
import stat
import time

from Crypto.Hash import keccak
from eth_account import Account

from .cashflow import reconcile_cashflow_event
from .intent import CHAIN_ID, build_calldata, sign_and_preflight
from .plan import PINNED_ABI_SHA256, PINNED_ARTIFACT_SHA256, PINNED_RUNTIME_SHA256
from .safety import SafetyStop, check_live_stop

_ADDRESS = re.compile(r"^0x[0-9a-fA-F]{40}$")
_HASH = re.compile(r"^0x[0-9a-fA-F]{64}$")
_SENSITIVE = ("private", "secret", "token", "api_key", "raw_transaction", "signed_bytes", "key_file")
_OPERATOR_DISPATCH_PERMIT = object()


class OperatorStop(RuntimeError):
    pass


def _selector(signature: str) -> str:
    return "0x" + keccak.new(digest_bits=256, data=signature.encode()).digest()[:4].hex()


def _address(value: Any, label: str) -> str:
    if not isinstance(value, str) or not _ADDRESS.fullmatch(value):
        raise OperatorStop(f"{label} is not a 20-byte address")
    return value.lower()


def _required_hash(value: Any, label: str) -> str:
    if not isinstance(value, str) or not _HASH.fullmatch(value):
        raise OperatorStop(f"{label} is not a 32-byte hash")
    return value.lower()


def _quantity(value: Any) -> int | None:
    if type(value) is int and value >= 0:
        return value
    if isinstance(value, str):
        try:
            parsed = int(value, 16) if value.startswith(("0x", "0X")) else int(value)
        except ValueError:
            return None
        return parsed if parsed >= 0 else None
    return None


def _receipt_fields(receipt: dict[str, Any], tx_hash: str,
                    executor: str, contract: str) -> tuple[int, int, int, int] | None:
    status = _quantity(receipt.get("status"))
    gas_used = _quantity(receipt.get("gasUsed"))
    effective_price = _quantity(receipt.get("effectiveGasPrice"))
    block = _quantity(receipt.get("blockNumber"))
    block_hash = receipt.get("blockHash")
    if (status not in (0, 1) or gas_used is None or effective_price is None or block is None
            or not isinstance(block_hash, str) or not _HASH.fullmatch(block_hash)
            or not isinstance(receipt.get("transactionHash"), str)
            or receipt["transactionHash"].lower() != tx_hash.lower()
            or not isinstance(receipt.get("from"), str)
            or receipt["from"].lower() != executor.lower()
            or not isinstance(receipt.get("to"), str)
            or receipt["to"].lower() != contract.lower()):
        return None
    return status, gas_used, effective_price, block


def _check_canonical_confirmations(rpc: Any, receipt: dict[str, Any],
                                   required_confirmations: int) -> tuple[str, int]:
    block_number = _quantity(receipt.get("blockNumber"))
    block_hash = receipt.get("blockHash")
    if block_number is None or not isinstance(block_hash, str) or not _HASH.fullmatch(block_hash):
        return "UNKNOWN_RECEIPT_BLOCK", 0
    try:
        first = rpc.read("eth_getBlockByNumber", [hex(block_number), False])
        if not isinstance(first, dict) or str(first.get("hash", "")).lower() != block_hash.lower():
            return "UNKNOWN_REORG", 0
        head = _quantity(rpc.read("eth_blockNumber", []))
        if head is None or head < block_number:
            return "UNKNOWN_CHAIN_HEAD", 0
        depth = head - block_number + 1
        second = rpc.read("eth_getBlockByNumber", [hex(block_number), False])
        if not isinstance(second, dict) or str(second.get("hash", "")).lower() != block_hash.lower():
            return "UNKNOWN_REORG", depth
        if depth < required_confirmations:
            return "UNKNOWN_CONFIRMATIONS", depth
        return "CONFIRMED_CANONICAL", depth
    except Exception:
        return "UNKNOWN_CANONICAL_CHECK", 0


def plan_presign_window(target_at_ns: int, now_ns: int, clock_offset_ms: float,
                        max_clock_offset_ms: float, lead_ms: int = 25_000,
                        tolerance_ms: int = 250) -> dict[str, Any]:
    if type(target_at_ns) is not int or type(now_ns) is not int:
        raise OperatorStop("presign target and wall clock must be integer nanoseconds")
    if (not math.isfinite(float(clock_offset_ms)) or not math.isfinite(float(max_clock_offset_ms))
            or lead_ms != 25_000 or tolerance_ms < 0 or tolerance_ms > 1_000):
        raise OperatorStop("operator pre-sign window or clock-offset input is invalid")
    if abs(clock_offset_ms) > max_clock_offset_ms:
        raise OperatorStop("runtime clock offset exceeds reviewed limit")
    sign_at_ns = target_at_ns - lead_ms * 1_000_000
    delta_ms = (target_at_ns - now_ns) / 1_000_000
    if delta_ms <= 0:
        raise OperatorStop("target time already passed; do not prepare or dispatch")
    if delta_ms > lead_ms + tolerance_ms:
        return {"status": "WAIT_UNTIL_PRESIGN_WINDOW", "target_at_ns": target_at_ns,
                "sign_at_ns": sign_at_ns, "dispatch_due_at_ns": target_at_ns,
                "lead_ms": lead_ms, "clock_offset_ms": clock_offset_ms,
                "broadcast": False, "network_access": False}
    if delta_ms < lead_ms - tolerance_ms:
        raise OperatorStop("missed the 25-second pre-sign window")
    return {"status": "SIGN_NOW", "target_at_ns": target_at_ns,
            "sign_at_ns": sign_at_ns, "dispatch_due_at_ns": target_at_ns,
            "lead_ms": lead_ms, "clock_offset_ms": clock_offset_ms,
            "broadcast": False, "network_access": False}


def _utc_day(now: datetime) -> str:
    return now.astimezone(timezone.utc).date().isoformat()


def _sanitize(value: Any, key: str = "") -> Any:
    if any(part in key.lower() for part in _SENSITIVE):
        return "[REDACTED]"
    if isinstance(value, dict):
        return {str(k): _sanitize(v, str(k)) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_sanitize(v) for v in value]
    if isinstance(value, bytes):
        return "[REDACTED_BYTES]"
    if isinstance(value, str) and value.startswith(("http://", "https://")):
        return "[ENDPOINT_REDACTED]"
    return value


@dataclass(frozen=True)
class LiveAuthorization:
    document: dict[str, Any] = field(repr=False)
    sha256: str
    _authorized: bool = field(default=False, init=False, repr=False)
    _trusted_approval_path: Path | None = field(default=None, init=False, repr=False)
    _trusted_approval_sha256: str | None = field(default=None, init=False, repr=False)

    @property
    def network_send_authorized(self) -> bool:
        return self._authorized and self.assert_integrity()

    def assert_integrity(self) -> bool:
        try:
            canonical = json.dumps(self.document, sort_keys=True, separators=(",", ":")).encode()
            if hashlib.sha256(canonical).hexdigest() != self.sha256:
                return False
            if self._trusted_approval_path is None or self._trusted_approval_sha256 is None:
                return False
            raw = self._trusted_approval_path.read_bytes()
            if hashlib.sha256(raw).hexdigest() != self._trusted_approval_sha256.removeprefix("0x"):
                return False
            sections = [("level1_approval", self.document["level1_approval"]),
                        ("C1", self.document["C1"]), ("C2", self.document["C2"])]
            for _label, section in sections:
                data = Path(section["evidence_path"]).read_bytes()
                if hashlib.sha256(data).hexdigest() != section["evidence_sha256"].removeprefix("0x"):
                    return False
            return True
        except (OSError, KeyError, TypeError, ValueError):
            return False

    @property
    def route(self) -> str:
        return str(self.document["route"])

    @classmethod
    def from_document(cls, document: dict[str, Any], *,
                      trusted_approval_path: Path | None = None,
                      trusted_approval_sha256: str | None = None,
                      runtime_ack: str | None = None) -> "LiveAuthorization":
        if runtime_ack != "AUTHORIZE_LIQ_WSNET_LIVE_SEND":
            raise OperatorStop("explicit user runtime acknowledgement phrase is required")
        if trusted_approval_path is None or trusted_approval_sha256 is None:
            raise OperatorStop("trusted external level-1 approval reference/hash is required")
        expected_record_hash = _required_hash(trusted_approval_sha256, "trusted approval record SHA-256")
        try:
            record_raw = trusted_approval_path.read_bytes()
            record = json.loads(record_raw)
        except (OSError, json.JSONDecodeError) as exc:
            raise OperatorStop("trusted external level-1 approval record is unavailable") from exc
        if hashlib.sha256(record_raw).hexdigest() != expected_record_hash.removeprefix("0x"):
            raise OperatorStop("trusted external approval record hash mismatch")
        if not isinstance(record, dict) or record.get("schema") != "liq-level1-approval-v1" or record.get("status") != "APPROVED":
            raise OperatorStop("trusted external level-1 approval record is not approved")
        if document.get("schema") != "liq-operator-approval-v1":
            raise OperatorStop("approval manifest schema is missing")
        if document.get("user_live_authorized") is not True:
            raise OperatorStop("explicit user live authorization is missing")
        level1 = document.get("level1_approval", {})
        if not isinstance(level1, dict) or level1.get("status") != "APPROVED" or not level1.get("approval_ref"):
            raise OperatorStop("level-1 approval evidence is missing")
        level1_path = level1.get("evidence_path")
        level1_hash = _required_hash(level1.get("evidence_sha256"), "level-1 evidence SHA-256")
        if not isinstance(level1_path, str) or not level1_path:
            raise OperatorStop("level-1 approval evidence file reference is required")
        try:
            observed_level1 = hashlib.sha256(Path(level1_path).read_bytes()).hexdigest()
        except OSError as exc:
            raise OperatorStop("level-1 approval evidence file cannot be read") from exc
        if observed_level1 != level1_hash.removeprefix("0x"):
            raise OperatorStop("level-1 approval evidence file hash mismatch")
        for label in ("C1", "C2"):
            section = document.get(label, {})
            if section.get("status") != "PASS":
                raise OperatorStop(f"{label} evidence is not PASS")
            evidence_hash = _required_hash(section.get("evidence_sha256"), f"{label} evidence SHA-256")
            evidence_path = section.get("evidence_path")
            if not isinstance(evidence_path, str) or not evidence_path:
                raise OperatorStop(f"{label} evidence file reference is required")
            try:
                observed_hash = hashlib.sha256(Path(evidence_path).read_bytes()).hexdigest()
            except OSError as exc:
                raise OperatorStop(f"{label} evidence file cannot be read") from exc
            if observed_hash != evidence_hash.removeprefix("0x"):
                raise OperatorStop(f"{label} evidence file hash mismatch")
        if document.get("chain_id") != CHAIN_ID:
            raise OperatorStop(f"approval manifest chain_id must be {CHAIN_ID}")
        route = document.get("route")
        if route == "blockrazor":
            br = document.get("blockrazor")
            if (not isinstance(br, dict) or br.get("enabled") is not True
                    or br.get("endpoint") != "https://us.robinhood.blockrazor.io"
                    or not isinstance(br.get("token_env"), str)
                    or not re.fullmatch(r"[A-Z][A-Z0-9_]{1,127}", br["token_env"])
                    or not isinstance(br.get("global_state_path"), str)
                    or not Path(br["global_state_path"]).is_absolute()):
                raise OperatorStop("approved BlockRazor route requires fixed Ohio endpoint, token env reference, and absolute shared ledger path")
        elif route != "official_rpc":
            raise OperatorStop("route must be externally approved official_rpc or explicitly configured blockrazor")
        _address(document.get("contract_address"), "contract_address")
        _address(document.get("owner"), "owner")
        executors = document.get("executors")
        if not isinstance(executors, list) or not 1 <= len(executors) <= 3:
            raise OperatorStop("manifest requires 1-3 executor EOAs")
        addresses = [_address(v, "executor") for v in executors]
        if len(set(addresses)) != len(addresses):
            raise OperatorStop("executor EOA addresses must be unique")
        if _required_hash(document.get("artifact_sha256"), "artifact_sha256").removeprefix("0x") != PINNED_ARTIFACT_SHA256:
            raise OperatorStop("artifact SHA does not match frozen LiqWsNet artifact")
        if _required_hash(document.get("abi_sha256"), "abi_sha256").removeprefix("0x") != PINNED_ABI_SHA256:
            raise OperatorStop("ABI SHA does not match frozen LiqWsNet ABI")
        if _required_hash(document.get("runtime_sha256"), "runtime_sha256").removeprefix("0x") != PINNED_RUNTIME_SHA256:
            raise OperatorStop("runtime SHA does not match frozen LiqWsNet runtime")
        if not isinstance(document.get("live_stop_path"), str) or not document["live_stop_path"]:
            raise OperatorStop("LIVE_STOP path reference is required")
        if document.get("budget_basis") != "USD_REFERENCE":
            raise OperatorStop("live operation requires a real USD_REFERENCE budget; model USD is not accepted")
        confirmations = document.get("receipt_confirmations")
        if type(confirmations) is not int or not 1 <= confirmations <= 256:
            raise OperatorStop("receipt_confirmations must be a reviewed integer in 1..256")
        if document.get("pre_sign_lead_ms") != 25_000:
            raise OperatorStop("pre_sign_lead_ms must be reviewed and fixed at 25000")
        tolerance = document.get("pre_sign_tolerance_ms")
        max_clock_offset = document.get("max_clock_offset_ms")
        if type(tolerance) is not int or not 0 <= tolerance <= 1_000:
            raise OperatorStop("pre_sign_tolerance_ms must be a reviewed integer in 0..1000")
        if type(max_clock_offset) not in (int, float) or not 0 < max_clock_offset <= 100:
            raise OperatorStop("max_clock_offset_ms must be reviewed in (0, 100]")
        limits = document.get("limits", {})
        for name in ("gas_limit", "max_gas_price_wei", "max_native_wei_per_tx",
                     "max_native_wei_per_day", "max_attempts_per_event"):
            if type(limits.get(name)) is not int or limits[name] <= 0:
                raise OperatorStop(f"limits.{name} must be a reviewed positive integer")
        if limits["max_attempts_per_event"] > 3:
            raise OperatorStop("K must be between 1 and 3")
        if limits["max_native_wei_per_tx"] < limits["gas_limit"] * limits["max_gas_price_wei"]:
            raise OperatorStop("native per-transaction hard cap is below gas-limit upper bound")
        usd_budget = limits.get("daily_gas_budget_usd")
        if type(usd_budget) not in (int, float) or usd_budget <= 0 or usd_budget > 2:
            raise OperatorStop("daily real USD gas budget must be >0 and <= $2")
        quote = document.get("eth_usd_quote", {})
        try:
            price = Decimal(str(quote["price"]))
            timestamp = float(quote["timestamp"])
        except (KeyError, TypeError, ValueError, InvalidOperation) as exc:
            raise OperatorStop("fresh ETH/USD reference quote is required; UNKNOWN cannot be treated as zero") from exc
        if price <= 0 or quote.get("basis") != "USD_REFERENCE":
            raise OperatorStop("ETH/USD quote must be positive and explicitly USD_REFERENCE")
        max_age = quote.get("max_age_s")
        if type(max_age) not in (int, float) or max_age <= 0 or max_age > 60:
            raise OperatorStop("ETH/USD max_age_s must be in (0, 60]")
        expires = document.get("expires_at")
        if not isinstance(expires, str):
            raise OperatorStop("approval manifest expiry is required")
        try:
            expiry = datetime.fromisoformat(expires.replace("Z", "+00:00"))
        except ValueError as exc:
            raise OperatorStop("approval manifest expiry must be ISO-8601") from exc
        if expiry.tzinfo is None or expiry <= datetime.now(timezone.utc):
            raise OperatorStop("approval manifest is expired or has no timezone")
        canonical = json.dumps(document, sort_keys=True, separators=(",", ":")).encode()
        manifest_hash = hashlib.sha256(canonical).hexdigest()
        if record.get("manifest_sha256") != "0x" + manifest_hash:
            raise OperatorStop("external level-1 record is not bound to this approval manifest")
        if record.get("approval_ref") != level1.get("approval_ref"):
            raise OperatorStop("external level-1 approval reference mismatch")
        if record.get("C1_evidence_sha256") != document["C1"]["evidence_sha256"] or record.get("C2_evidence_sha256") != document["C2"]["evidence_sha256"]:
            raise OperatorStop("external level-1 record does not bind C1/C2 evidence hashes")
        authorization = cls(document=document, sha256=manifest_hash)
        object.__setattr__(authorization, "_trusted_approval_path", trusted_approval_path)
        object.__setattr__(authorization, "_trusted_approval_sha256", expected_record_hash)
        object.__setattr__(authorization, "_authorized", True)
        return authorization

    def assert_fresh_quote(self, now_s: float | None = None) -> Decimal:
        quote = self.document["eth_usd_quote"]
        now = time.time() if now_s is None else now_s
        if now < quote["timestamp"] or now - quote["timestamp"] > quote["max_age_s"]:
            raise OperatorStop("ETH/USD quote is stale; refusing to treat unknown fee USD as zero")
        return Decimal(str(quote["price"]))


def load_live_authorization(path: Path, *, trusted_approval_path: Path | None = None,
                            trusted_approval_sha256: str | None = None,
                            runtime_ack: str | None = None) -> LiveAuthorization:
    """Load user manifest plus separately pinned Level-1 record; never reads private keys."""
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise OperatorStop("approval manifest cannot be loaded") from exc
    if not isinstance(document, dict):
        raise OperatorStop("approval manifest must be a JSON object")
    return LiveAuthorization.from_document(document,
        trusted_approval_path=trusted_approval_path,
        trusted_approval_sha256=trusted_approval_sha256,
        runtime_ack=runtime_ack)


def _assert_approval_current(approval: LiveAuthorization, now: datetime) -> None:
    if not approval.network_send_authorized:
        raise OperatorStop("trusted approval/manifest evidence changed after runtime acknowledgement")
    expiry = datetime.fromisoformat(approval.document["expires_at"].replace("Z", "+00:00"))
    if expiry <= now.astimezone(timezone.utc):
        raise OperatorStop("level-1 approval manifest expired; refusing operation")
    approval.assert_fresh_quote(now.timestamp())


def load_signer_from_file_reference(key_file: Path) -> Any:
    """User-runtime-only helper. The agent never invokes this; key bytes are never logged."""
    try:
        mode = stat.S_IMODE(key_file.stat().st_mode)
        if mode & 0o077:
            raise OperatorStop("key file permissions must be owner-only (0600)")
        raw = key_file.read_bytes().strip()
    except OSError as exc:
        raise OperatorStop("key file reference could not be opened") from exc
    if raw.startswith(b"0x"):
        raw = raw[2:]
    try:
        signer = Account.from_key(bytes.fromhex(raw.decode("ascii")))
    except (ValueError, UnicodeDecodeError) as exc:
        raise OperatorStop("key file does not contain one 32-byte private key") from exc
    return signer


@dataclass(frozen=True)
class PreflightSnapshot:
    block_number: int
    contract_address: str
    runtime_sha256: str
    owner: str
    executors: tuple[str, ...]
    balances_wei: dict[str, int]
    pending_nonces: dict[str, int]


def verify_preflight(rpc: Any, approval: LiveAuthorization) -> PreflightSnapshot:
    doc = approval.document
    chain_id = int(rpc.read("eth_chainId", []), 16)
    if chain_id != CHAIN_ID:
        raise OperatorStop(f"RPC chain mismatch: expected {CHAIN_ID}")
    block_number = int(rpc.read("eth_blockNumber", []), 16)
    contract = doc["contract_address"].lower()
    code = rpc.read("eth_getCode", [contract, "latest"])
    if not isinstance(code, str) or not code.startswith("0x") or len(code) <= 2:
        raise OperatorStop("executor contract code is missing")
    runtime_hash = hashlib.sha256(bytes.fromhex(code[2:])).hexdigest()
    if runtime_hash != doc["runtime_sha256"].lower().removeprefix("0x"):
        raise OperatorStop("executor runtime code hash mismatch")
    owner_data = rpc.read("eth_call", [{"to": contract, "data": _selector("owner()")}, "latest"])
    owner = "0x" + owner_data[-40:].lower()
    if owner != doc["owner"].lower():
        raise OperatorStop("on-chain owner does not match approval manifest")
    executor_count = int(rpc.read("eth_call", [{"to": contract, "data": _selector("executorCount()")}, "latest"]), 16)
    expected_executors = tuple(_address(v, "executor").lower() for v in doc["executors"])
    if executor_count != len(expected_executors):
        raise OperatorStop("on-chain executorCount does not match manifest")
    for executor in expected_executors:
        calldata = _selector("executors(address)") + executor[2:].rjust(64, "0")
        enabled = int(rpc.read("eth_call", [{"to": contract, "data": calldata}, "latest"]), 16)
        if enabled != 1:
            raise OperatorStop("manifest executor is not enabled on chain")
    eoa_addresses = list(dict.fromkeys([doc["owner"].lower(), *expected_executors,
                                       str(doc.get("deployment_deployer") or "").lower(),
                                       str(doc.get("funding_sender") or "").lower()]))
    eoa_addresses = [address for address in eoa_addresses if address]
    balances: dict[str, int] = {}
    nonces: dict[str, int] = {}
    for address in eoa_addresses:
        balances[address] = int(rpc.read("eth_getBalance", [address, "pending"]), 16)
        nonces[address] = int(rpc.read("eth_getTransactionCount", [address, "pending"]), 16)
    min_balance = doc["limits"]["max_native_wei_per_tx"]
    for executor in expected_executors:
        if balances[executor] < min_balance:
            raise OperatorStop("executor native ETH balance is below the reviewed per-tx hard cap")
    return PreflightSnapshot(block_number, contract, runtime_hash, owner,
                             expected_executors, balances, nonces)


class OperatorJournal:
    """Append-only cross-process journal; no raw transaction or key material is persisted."""
    def __init__(self, path: Path):
        self.path = path

    def _open(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        stream = self.path.open("a+", encoding="utf-8")
        fcntl.flock(stream.fileno(), fcntl.LOCK_EX)
        stream.seek(0)
        rows = []
        for line_number, line in enumerate(stream, 1):
            try:
                value = json.loads(line)
            except json.JSONDecodeError as exc:
                raise OperatorStop(f"journal JSON is corrupt at line {line_number}") from exc
            if isinstance(value, dict):
                rows.append(value)
        return stream, rows

    def _append_locked(self, stream: Any, record: dict[str, Any]) -> None:
        stream.seek(0, os.SEEK_END)
        stream.write(json.dumps(_sanitize(record), sort_keys=True) + "\n")
        stream.flush()
        os.fsync(stream.fileno())

    def append(self, record: dict[str, Any]) -> None:
        stream, _ = self._open()
        try:
            self._append_locked(stream, record)
        finally:
            fcntl.flock(stream.fileno(), fcntl.LOCK_UN)
            stream.close()

    def reserve(self, *, event_id: str, executor: str, nonce: int, gas_limit: int,
                gas_price_wei: int, max_native_day: int, max_usd_day: Decimal,
                native_usd: Decimal, max_attempts: int, now: datetime,
                route: str = "official_rpc") -> str:
        attempt_id = uuid4().hex
        day = _utc_day(now)
        reserve_native = gas_limit * gas_price_wei
        reserve_usd = Decimal(reserve_native) * native_usd / Decimal(10**18)
        stream, rows = self._open()
        try:
            if route not in {"official_rpc", "blockrazor"}:
                raise OperatorStop("journal route must be official_rpc or blockrazor")
            attempts = [r for r in rows if r.get("event_id") == event_id and r.get("phase") == "SEND_STARTED"]
            if len(attempts) >= max_attempts:
                raise OperatorStop("K event attempt limit reached")
            blockrazor_attempts = [r for r in attempts if r.get("route") == "blockrazor"]
            if route == "blockrazor" and blockrazor_attempts:
                raise OperatorStop("event BlockRazor attempt cap is one; use only externally approved official route thereafter")
            if any(r.get("event_id") == event_id and r.get("phase") == "RECEIPT"
                   and r.get("liquidation_outcome") == "SKIPPED" for r in rows):
                raise OperatorStop("candidate already terminally skipped; no automatic retry")
            event_states: dict[str, dict[str, Any]] = {}
            for row in rows:
                if row.get("phase") == "RESERVED":
                    event_states[row.get("attempt_id", "")] = row
                elif row.get("phase") in {"RECEIPT", "CANCELLED"}:
                    event_states.pop(row.get("attempt_id", ""), None)
            if any(r.get("event_id") == event_id for r in event_states.values()):
                raise OperatorStop("event already has an unresolved signed reservation")
            if any(r.get("executor") == executor for r in event_states.values()):
                raise OperatorStop("executor has an unresolved nonce/receipt; reconcile before reuse")
            sent_nonces = [int(r["nonce"]) for r in rows
                           if r.get("executor") == executor and r.get("phase") == "SEND_STARTED"]
            if sent_nonces and nonce <= max(sent_nonces):
                raise OperatorStop("RPC pending nonce has not advanced beyond durable send journal")
            spent_native = 0
            spent_usd = Decimal(0)
            reserved_native = 0
            reserved_usd = Decimal(0)
            for row in rows:
                if row.get("day") != day or row.get("phase") != "RESERVED":
                    continue
                terminal = next((candidate for candidate in reversed(rows)
                                 if candidate.get("attempt_id") == row.get("attempt_id")
                                 and candidate.get("phase") in {"RECEIPT", "CANCELLED"}), None)
                if terminal and terminal.get("phase") == "CANCELLED":
                    continue
                if terminal and terminal.get("phase") == "RECEIPT":
                    spent_native += int(terminal.get("actual_native_wei", row["reserve_native_wei"]))
                    # USD price at inclusion is not independently available here; charge the
                    # full signed preflight quote reservation instead of fabricating actual USD.
                    spent_usd += Decimal(str(row["reserve_usd"]))
                else:
                    reserved_native += int(row["reserve_native_wei"])
                    reserved_usd += Decimal(str(row["reserve_usd"]))
            if spent_native + reserved_native + reserve_native > max_native_day:
                raise OperatorStop("native daily gas hard cap would be exceeded")
            if spent_usd + reserved_usd + reserve_usd > max_usd_day:
                raise OperatorStop("USD daily gas budget would be exceeded")
            self._append_locked(stream, {"phase": "RESERVED", "attempt_id": attempt_id,
                "event_id": event_id, "executor": executor, "nonce": nonce, "day": day, "route": route,
                "reserve_native_wei": reserve_native, "reserve_usd": str(reserve_usd),
                "native_usd": str(native_usd),
                "at": now.astimezone(timezone.utc).isoformat()})
            return attempt_id
        finally:
            fcntl.flock(stream.fileno(), fcntl.LOCK_UN)
            stream.close()


@dataclass(frozen=True)
class PreparedAttempt:
    attempt_id: str
    event_id: str
    executor: str
    nonce: int
    tx_hash: str
    raw_transaction: bytes = field(repr=False)
    due_at_ns: int = 0
    intent: dict[str, Any] = field(default_factory=dict)
    borrower: str = ""
    native_usd: Decimal = Decimal(0)
    approval: LiveAuthorization | None = field(default=None, repr=False)


class LiqWsNetOperator:
    """No constructor side effects; user explicitly calls prepare/dispatch at runtime."""
    def __init__(self, approval: LiveAuthorization, rpc: Any, journal: OperatorJournal,
                 live_stop: Path, clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
                 wall_time: Callable[[], float] = time.time,
                 wall_time_ns: Callable[[], int] = time.time_ns,
                 clock_offset_reader: Callable[[], float] | None = None):
        self.approval, self.rpc, self.journal = approval, rpc, journal
        self.live_stop, self.clock, self.wall_time = live_stop, clock, wall_time
        self.wall_time_ns, self.clock_offset_reader = wall_time_ns, clock_offset_reader
        self._prepared: dict[str, PreparedAttempt] = {}

    def prepare(self, event_id: str, request: dict[str, Any], executor: str,
                signer_loader: Callable[[], Any], due_at_ns: int) -> PreparedAttempt:
        approval = self.approval
        doc, limits = approval.document, approval.document["limits"]
        _assert_approval_current(approval, self.clock())
        if approval.route not in {"official_rpc", "blockrazor"} or not approval.network_send_authorized:
            raise OperatorStop("explicit approved send route gate required")
        check_live_stop(self.live_stop)
        if self.clock_offset_reader is None:
            raise OperatorStop("independent read-only runtime clock-offset source is required")
        clock_offset_ms = float(self.clock_offset_reader())
        schedule = plan_presign_window(due_at_ns, self.wall_time_ns(), clock_offset_ms,
            float(doc["max_clock_offset_ms"]), int(doc["pre_sign_lead_ms"]),
            int(doc["pre_sign_tolerance_ms"]))
        if schedule["status"] != "SIGN_NOW":
            raise OperatorStop("pre-sign target is not in the 25-second signing window")
        quote_now = self.wall_time()
        native_usd = approval.assert_fresh_quote(quote_now)
        snapshot = verify_preflight(self.rpc, approval)
        executor = _address(executor, "executor")
        if executor not in snapshot.executors:
            raise OperatorStop("signer executor is absent from verified on-chain executor map")
        gas_price = int(self.rpc.read("eth_gasPrice", []), 16)
        if gas_price <= 0 or gas_price > limits["max_gas_price_wei"]:
            raise OperatorStop("gas price is unknown, zero, or above reviewed cap")
        gas_limit = limits["gas_limit"]
        data = build_calldata([request])
        intent = {"chain_id": CHAIN_ID, "to": snapshot.contract_address, "data": data,
                  "gas_limit": gas_limit, "gas_price_wei": gas_price, "value": 0,
                  "nonce": snapshot.pending_nonces[executor]}
        estimate = int(self.rpc.read("eth_estimateGas", [{"from": executor, "to": snapshot.contract_address,
                                                           "data": data, "value": "0x0"}]), 16)
        if estimate <= 0 or estimate > gas_limit:
            raise OperatorStop("eth_estimateGas exceeds reviewed C1 gas limit")
        if gas_limit * gas_price > limits["max_native_wei_per_tx"]:
            raise OperatorStop("native per-transaction gas hard cap exceeded")
        attempt_id = self.journal.reserve(event_id=event_id, executor=executor,
            nonce=snapshot.pending_nonces[executor], gas_limit=gas_limit,
            gas_price_wei=gas_price, max_native_day=limits["max_native_wei_per_day"],
            max_usd_day=Decimal(str(limits["daily_gas_budget_usd"])),
            native_usd=native_usd, max_attempts=limits["max_attempts_per_event"], now=self.clock(),
            route=approval.route)
        try:
            signer = signer_loader()
            if _address(getattr(signer, "address", None), "signer") != executor:
                raise OperatorStop("runtime signer address does not match executor EOA")
            check_live_stop(self.live_stop)
            raw, local_hash = sign_and_preflight(intent, signer)
            # eth_account's HexBytes.hex() omits the 0x prefix; normalize for JSON-RPC/receipt matching.
            local_hash = "0x" + local_hash.removeprefix("0x")
            borrower = _address(request.get("borrower"), "borrower")
            self.journal.append({"phase": "SIGNED", "attempt_id": attempt_id,
                                 "event_id": event_id, "executor": executor,
                                 "borrower": borrower, "contract_address": snapshot.contract_address,
                                 "nonce": intent["nonce"], "tx_hash": local_hash,
                                 "data_selector": data[:10], "gas_limit": gas_limit,
                                 "gas_price_wei": gas_price})
            check_live_stop(self.live_stop)
            prepared = PreparedAttempt(attempt_id, event_id, executor, intent["nonce"],
                                       local_hash, raw, due_at_ns, intent, borrower, native_usd, approval)
            self._prepared[attempt_id] = prepared
            return prepared
        except Exception:
            self.journal.append({"phase": "CANCELLED", "attempt_id": attempt_id,
                                 "event_id": event_id, "reason": "pre-send preparation failed"})
            raise

    def dispatch(self, prepared: PreparedAttempt) -> dict[str, Any]:
        if prepared.approval is not self.approval or self._prepared.get(prepared.attempt_id) is not prepared:
            raise OperatorStop("prepared intent is not an in-memory operator-prepared attempt")
        _assert_approval_current(self.approval, self.clock())
        check_live_stop(self.live_stop)
        if self.clock_offset_reader is None:
            raise OperatorStop("independent runtime clock-offset source is unavailable")
        current_offset = float(self.clock_offset_reader())
        if (not math.isfinite(current_offset)
                or abs(current_offset) > float(self.approval.document["max_clock_offset_ms"])):
            raise OperatorStop("runtime clock offset exceeds reviewed limit at dispatch")
        now_ns = self.wall_time_ns()
        if now_ns < prepared.due_at_ns:
            return {"status": "WAIT_DUE", "broadcast": False, "tx_hash": prepared.tx_hash}
        late_ms = (now_ns - prepared.due_at_ns) / 1_000_000
        if late_ms > float(self.approval.document.get("max_send_lateness_ms", 250)):
            self._prepared.pop(prepared.attempt_id, None)
            self.journal.append({"phase": "CANCELLED", "attempt_id": prepared.attempt_id,
                                 "event_id": prepared.event_id, "reason": "send schedule too late"})
            raise OperatorStop("prepared intent missed its approved due window")
        check_live_stop(self.live_stop)
        self.approval.assert_fresh_quote(self.wall_time())
        self._prepared.pop(prepared.attempt_id, None)
        self.journal.append({"phase": "SEND_STARTED", "attempt_id": prepared.attempt_id,
                             "event_id": prepared.event_id, "executor": prepared.executor,
                             "nonce": prepared.nonce, "route": self.approval.route,
                             "tx_hash": prepared.tx_hash})
        try:
            returned_hash = self.rpc.submit_raw_transaction(
                prepared.raw_transaction, authorization=self.approval,
                dispatch_permit=_OPERATOR_DISPATCH_PERMIT)
        except Exception as exc:
            self.journal.append({"phase": "UNKNOWN", "attempt_id": prepared.attempt_id,
                                 "event_id": prepared.event_id, "tx_hash": prepared.tx_hash,
                                 "error_type": type(exc).__name__})
            raise OperatorStop("submission outcome unknown; do not retry until receipt reconciliation") from None
        if not isinstance(returned_hash, str) or returned_hash.lower() != prepared.tx_hash.lower():
            observed_hash = returned_hash.lower() if isinstance(returned_hash, str) and _HASH.fullmatch(returned_hash) else "INVALID_SHAPE"
            self.journal.append({"phase": "UNKNOWN", "attempt_id": prepared.attempt_id,
                                 "event_id": prepared.event_id, "tx_hash": prepared.tx_hash,
                                 "provider_tx_hash": observed_hash})
            raise OperatorStop("RPC tx hash differs from signed transaction; reconcile manually")
        self.journal.append({"phase": "SUBMITTED", "attempt_id": prepared.attempt_id,
                             "event_id": prepared.event_id, "tx_hash": prepared.tx_hash})
        check_live_stop(self.live_stop)
        receipt = None
        for _ in range(int(self.approval.document.get("receipt_poll_count", 5))):
            receipt = self.rpc.read("eth_getTransactionReceipt", [prepared.tx_hash])
            if receipt is not None:
                break
            check_live_stop(self.live_stop)
        if not isinstance(receipt, dict):
            self.journal.append({"phase": "UNKNOWN", "attempt_id": prepared.attempt_id,
                                 "event_id": prepared.event_id, "tx_hash": prepared.tx_hash,
                                 "reason": "receipt pending; no automatic resend"})
            return {"status": "UNKNOWN_PENDING_RECEIPT", "broadcast": True,
                    "tx_hash": prepared.tx_hash, "receipt": None}
        receipt_values = _receipt_fields(receipt, prepared.tx_hash, prepared.executor,
                                          self.approval.document["contract_address"])
        if receipt_values is None:
            self.journal.append({"phase": "UNKNOWN", "attempt_id": prepared.attempt_id,
                                 "event_id": prepared.event_id, "tx_hash": prepared.tx_hash,
                                 "reason": "receipt identity/status/fee fields invalid"})
            return {"status": "UNKNOWN_RECEIPT_SHAPE", "broadcast": True,
                    "tx_hash": prepared.tx_hash}
        status, gas_used, effective_price, receipt_block = receipt_values
        finality, observed_depth = _check_canonical_confirmations(
            self.rpc, receipt, self.approval.document["receipt_confirmations"])
        if finality != "CONFIRMED_CANONICAL":
            self.journal.append({"phase": "UNKNOWN", "attempt_id": prepared.attempt_id,
                                 "event_id": prepared.event_id, "tx_hash": prepared.tx_hash,
                                 "reason": finality, "observed_confirmations": observed_depth})
            return {"status": finality, "broadcast": True, "tx_hash": prepared.tx_hash,
                    "observed_confirmations": observed_depth, "resend": False}
        actual_native = gas_used * effective_price
        event_row = {"mode": "REAL", "tx_hash": prepared.tx_hash,
                     "included_block": receipt_block,
                     "to": self.approval.document["contract_address"],
                     "borrower": prepared.borrower,
                     "receipt": receipt}
        event_evidence = reconcile_cashflow_event(event_row, self.approval.document["contract_address"])
        phase = "UNKNOWN" if event_evidence["liquidation_outcome"] == "UNKNOWN" else "RECEIPT"
        self.journal.append({"phase": phase, "attempt_id": prepared.attempt_id,
                             "event_id": prepared.event_id, "tx_hash": prepared.tx_hash,
                             "receipt_status": status, "actual_native_wei": actual_native,
                             "actual_usd": None, "usd_budget_charge_quote": str(
                                 Decimal(prepared.intent["gas_limit"] * prepared.intent["gas_price_wei"])
                                 * prepared.native_usd / Decimal(10**18)),
                             "liquidation_outcome": event_evidence["liquidation_outcome"],
                             "candidate_skip_reason": (event_evidence.get("candidate_skipped_evidence") or {}).get("reason"),
                             "reason": "successful receipt has no canonical CandidateAttempted/CandidateSkipped event"
                                 if phase == "UNKNOWN" else None})
        check_live_stop(self.live_stop)
        return {"status": event_evidence["liquidation_outcome"], "broadcast": True,
                "resend": False, "tx_hash": prepared.tx_hash, "gas_paid_native_wei": actual_native,
                "actual_fee_usd": None, "actual_fee_usd_status": "UNKNOWN_AT_INCLUSION",
                "usd_budget_charge_quote": str(
                    Decimal(self.approval.document["limits"]["gas_limit"] * self.approval.document["limits"]["max_gas_price_wei"])
                    * prepared.native_usd / Decimal(10**18)), "actual_gross_profit_usd": None,
                "actual_net_profit_usd": None,
                "candidate_skip_reason": (event_evidence.get("candidate_skipped_evidence") or {}).get("reason"),
                "receipt": receipt,
                "verification_scope": "receipt/log structural matching; chain endpoint trust not independently proved"}

    def recover_pending(self) -> list[dict[str, Any]]:
        """Reconcile journaled hashes only; never signs or resends during recovery."""
        if not self.journal.path.exists():
            return []
        rows = [json.loads(line) for line in self.journal.path.read_text(encoding="utf-8").splitlines()]
        active: dict[str, dict[str, Any]] = {}
        for row in rows:
            attempt_id = row.get("attempt_id")
            if row.get("phase") == "RESERVED":
                active[attempt_id] = row
            elif row.get("phase") in {"RECEIPT", "CANCELLED"}:
                active.pop(attempt_id, None)
        recovered = []
        for attempt_id, reservation in active.items():
            details = next((row for row in reversed(rows)
                            if row.get("attempt_id") == attempt_id and row.get("phase") == "SIGNED"), {})
            tx_hash = details.get("tx_hash")
            if not tx_hash:
                recovered.append({"attempt_id": attempt_id, "status": "UNKNOWN_NO_TX_HASH", "resend": False})
                continue
            receipt = self.rpc.read("eth_getTransactionReceipt", [tx_hash])
            if receipt is None:
                recovered.append({"attempt_id": attempt_id, "tx_hash": tx_hash,
                                  "status": "UNKNOWN_PENDING_RECEIPT", "resend": False})
                continue
            receipt_values = _receipt_fields(receipt, tx_hash, reservation.get("executor", ""),
                                             self.approval.document["contract_address"])
            valid = receipt_values is not None
            if valid:
                status, gas_used, price, block = receipt_values
            if not valid:
                self.journal.append({"phase": "UNKNOWN", "attempt_id": attempt_id,
                                     "event_id": reservation.get("event_id"), "tx_hash": tx_hash,
                                     "reason": "recovery receipt shape/hash mismatch"})
                recovered.append({"attempt_id": attempt_id, "tx_hash": tx_hash,
                                  "status": "UNKNOWN_RECEIPT_SHAPE", "resend": False})
                continue
            finality, observed_depth = _check_canonical_confirmations(
                self.rpc, receipt, self.approval.document["receipt_confirmations"])
            if finality != "CONFIRMED_CANONICAL":
                self.journal.append({"phase": "UNKNOWN", "attempt_id": attempt_id,
                                     "event_id": reservation.get("event_id"), "tx_hash": tx_hash,
                                     "reason": finality, "observed_confirmations": observed_depth})
                recovered.append({"attempt_id": attempt_id, "tx_hash": tx_hash,
                                  "status": finality, "observed_confirmations": observed_depth,
                                  "resend": False})
                continue
            actual_native = gas_used * price
            event_row = {"mode": "REAL", "tx_hash": tx_hash, "included_block": block,
                         "to": details.get("contract_address"), "borrower": details.get("borrower"),
                         "receipt": receipt}
            evidence = reconcile_cashflow_event(event_row, self.approval.document["contract_address"])
            phase = "UNKNOWN" if evidence["liquidation_outcome"] == "UNKNOWN" else "RECEIPT"
            self.journal.append({"phase": phase, "attempt_id": attempt_id,
                                 "event_id": reservation.get("event_id"), "tx_hash": tx_hash,
                                 "receipt_status": status, "actual_native_wei": actual_native,
                                 "actual_usd": None,
                                 "usd_budget_charge_quote": str(reservation.get("reserve_usd", "UNKNOWN")),
                                 "liquidation_outcome": evidence["liquidation_outcome"],
                                 "candidate_skip_reason": (evidence.get("candidate_skipped_evidence") or {}).get("reason"),
                                 "reason": "successful receipt has no canonical CandidateAttempted/CandidateSkipped event"
                                     if phase == "UNKNOWN" else None,
                                 "recovered": True})
            recovered.append({"attempt_id": attempt_id, "tx_hash": tx_hash,
                              "status": evidence["liquidation_outcome"], "resend": False,
                              "observed_confirmations": observed_depth,
                              "actual_native_wei": actual_native,
                              "candidate_skip_reason": (evidence.get("candidate_skipped_evidence") or {}).get("reason"),
                              "actual_fee_usd": "UNKNOWN_AT_INCLUSION"})
        return recovered
