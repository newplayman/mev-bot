"""File-backed, fail-closed arb sender adapter for the frozen R2 primitive.

This module contains the same coordinator for injected 127.0.0.1 tests and a
future configured production run.  It never enables live mode from Python
booleans or from absent history.  Creating the companion schema and appending
production events require reviewed file evidence and a future user batch grant.
"""
from __future__ import annotations

import argparse
import fcntl
import hashlib
import http.client
import json
import os
import re
import stat
import sys
import time
import urllib.parse
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

import arb_candidate as ac
from eth_utils import keccak, to_checksum_address
from sender_primitive import R2Submitter, build_signing_dict, official_submit_post
from frozen_bridge_binding import (BridgeBindingError, FROZEN_BRIDGE_SHA256, bind_sender_record,
                                   bind_sender_record_tightened, verify_posthoc_records)


CONFIG_SCHEMA = "t434-arb-runtime-config/v1"
MANIFEST_SCHEMA = "t434-evidence-manifest/v1"
EVIDENCE_SCHEMA = "t434-evidence/v1"
EXT_SCHEMA = "rh-arb-extension-ledger/v1"
ATTEMPT_IMPORT_SCHEMA = "t434-arb-attempt-history/v1"
AUDITED_CREATE_ENTRYPOINT_SHA256 = "ca5f26c78639c86e603e8eb96f96230869978d2717f684cf5c5e032a6f167a4b"
AUTH_START_UTC = "2026-10-14T19:38:20Z"
AUTH_END_UTC = "2026-10-21T19:38:20Z"
BATCH_STOP_UTC = "2026-10-18T00:00:00Z"
R7_USER_AUTH_SHA256 = "7d241507a03179e2c04b24e50d4cd44c11e5725b3f1fed1f7c5ba8ce03994b8e"
CHAIN_ID = 4663
DAY_CAP_WEI = 5 * 10**14
ENVELOPE_CAP_WEI = 2 * 10**15
FLOOR_WEI = 4 * 10**14
ARB_SINGLE_CAP_WEI = 10**14
PROBE_SINGLE_CAP_WEI = 0
ROLLBACK_CAP_WEI = 39 * 10**13
MIN_PROFIT_RESERVE_WEI = 2 * 10**13
MAX_SUBMIT_STARTED_PER_BATCH = 20
MAX_ATTEMPTS_PER_KIND = MAX_SUBMIT_STARTED_PER_BATCH
MAX_PRE_SIGN_AGE_NS = 300_000_000
MAX_PRE_SIGN_BLOCK_GAP = 0
MAX_DEADLINE_SECONDS = 60
REQUIRED_EVIDENCE = (
    "onchain_smoke", "six_hour_would", "posthoc_lite", "independent_review",
    "readonly_review", "arb_ledger_extension_approval",
    "user_batch_authorization", "signer_reference",
    "host_config_approval",
)
SOURCE_FIELD_REQUIREMENTS = {
    "onchain_smoke": ("transaction_hash", "confirmations"),
    "six_hour_would": ("duration_seconds", "non_tax_net_positive_count"),
    "posthoc_lite": ("would_count", "net_positive_count"),
    "independent_review": ("reviewer_id", "author_id", "reviewed_candidate_sha256"),
    "readonly_review": ("reviewer_id", "author_id", "reviewed_candidate_sha256"),
    "level1_final_review": ("decision", "qualification", "approved_candidate_sha256"),
    "arb_ledger_extension_approval": ("allow_schema_create", "allow_arb_events", "source_native_ledger_sha256",
                                      "source_attempt_history_sha256"),
}
READ_METHODS = frozenset({
    "eth_chainId", "eth_getTransactionCount", "eth_getBalance", "eth_getBlockByNumber",
    "eth_getCode", "eth_call", "eth_getTransactionReceipt", "eth_getTransactionByHash",
    "eth_blockNumber", "eth_estimateGas",
})


class GateFailure(Exception):
    def __init__(self, code: str, **details: Any):
        self.code = code
        self.details = details
        super().__init__(code)


def sha256(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def canonical_json(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _json_bytes(raw: bytes, code: str) -> dict[str, Any]:
    try:
        value = json.loads(raw)
    except Exception:
        raise GateFailure(code) from None
    if not isinstance(value, dict):
        raise GateFailure(code)
    return value


def read_regular(path_value: str | Path, *, expected_sha256: str | None = None,
                 max_bytes: int = 16 * 1024 * 1024) -> tuple[Path, bytes]:
    try:
        path = Path(path_value)
    except Exception:
        raise GateFailure("FILE_REFERENCE_INVALID") from None
    try:
        lst = path.lstat()
    except Exception:
        raise GateFailure("FILE_REFERENCE_MISSING_OR_UNKNOWN") from None
    if not stat.S_ISREG(lst.st_mode) or stat.S_ISLNK(lst.st_mode) or lst.st_size > max_bytes:
        raise GateFailure("FILE_REFERENCE_TYPE_OR_SIZE_INVALID")
    fd: int | None = None
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        st = os.fstat(fd)
        if (not stat.S_ISREG(st.st_mode) or (st.st_dev, st.st_ino) != (lst.st_dev, lst.st_ino)
                or st.st_size > max_bytes):
            raise GateFailure("FILE_REFERENCE_CHANGED_OR_INVALID")
        chunks = []
        remaining = max_bytes + 1
        while remaining > 0:
            chunk = os.read(fd, min(65_536, remaining))
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
        raw = b"".join(chunks)
    except Exception:
        raise GateFailure("FILE_REFERENCE_READ_FAILED") from None
    finally:
        if fd is not None:
            os.close(fd)
    if len(raw) > max_bytes:
        raise GateFailure("FILE_REFERENCE_TYPE_OR_SIZE_INVALID")
    actual = sha256(raw)
    if expected_sha256 is not None and (not isinstance(expected_sha256, str)
                                        or not re.fullmatch(r"[0-9a-f]{64}", expected_sha256)
                                        or actual != expected_sha256):
        raise GateFailure("FILE_REFERENCE_SHA_MISMATCH")
    return path, raw


def _strict_checksum(value: Any, code: str) -> str:
    if not isinstance(value, str):
        raise GateFailure(code)
    try:
        canonical = to_checksum_address(value)
    except Exception:
        raise GateFailure(code) from None
    if value != canonical:
        raise GateFailure(code)
    return canonical


def _verify_evidence_source_files(name: str, doc: dict[str, Any], digest: str) -> None:
    expected_fields = SOURCE_FIELD_REQUIREMENTS.get(name)
    if expected_fields is None:
        return
    refs = doc.get("source_files")
    if not isinstance(refs, list) or not refs:
        raise GateFailure("EVIDENCE_SOURCE_FILES_REQUIRED", evidence=name)
    matching = False
    for ref in refs:
        if (not isinstance(ref, dict) or not isinstance(ref.get("path"), str)
                or not isinstance(ref.get("sha256"), str)
                or not re.fullmatch(r"[0-9a-f]{64}", ref["sha256"])):
            raise GateFailure("EVIDENCE_SOURCE_REFERENCE_INVALID", evidence=name)
        _, raw = read_regular(ref["path"], expected_sha256=ref["sha256"])
        source = _json_bytes(raw, "EVIDENCE_SOURCE_JSON_INVALID")
        fields = source.get("fields")
        if (source.get("schema") != "t434-source-artifact/v1" or source.get("type") != name
                or source.get("candidate_sha256") != digest or not isinstance(source.get("source_id"), str)
                or not source["source_id"] or not isinstance(fields, dict)):
            raise GateFailure("EVIDENCE_SOURCE_FIELDS_INVALID", evidence=name)
        if all(fields.get(key) == doc.get(key) for key in expected_fields):
            matching = True
    if not matching:
        raise GateFailure("EVIDENCE_SOURCE_ORIGINAL_FIELDS_MISMATCH", evidence=name)


def candidate_digest() -> str:
    source_files = (
        Path(__file__).with_name("arb_candidate.py"), Path(__file__),
        Path(__file__).with_name("r7_batch.py"), Path(__file__).with_name("record_inputs.py"), Path(__file__).with_name("tax_scope.py"), Path(__file__).with_name("sender_primitive.py"),
        Path(__file__).with_name("frozen_bridge_binding.py"), Path(__file__).with_name("frozen_bridge.py"),
        Path(__file__).with_name("create_entrypoint.py"), Path(__file__).with_name("native_ledger_rebuild.py"),
        Path(__file__).with_name("head_gate.py"), Path(__file__).with_name("initcode.bin"),
        Path(__file__).with_name("runtime.bin"), ac.BASE / "r2_sender.py",
        ac.BASE / "native_wei.py", ac.BASE / "early_smoke.py", ac.BASE / "head_gate.py",
        ac.BASE / "runtime.bin", ac.BASE / "create_entrypoint-audited-reference.py",
    )
    manifest = {str(path.relative_to(ac.OUT)): sha256(path.read_bytes()) for path in source_files}
    if (manifest.get("base/r2_sender.py") != ac.R2_SENDER_SHA256
            or manifest.get("base/runtime.bin") != ac.RUNTIME_SHA256
            or manifest.get("base/create_entrypoint-audited-reference.py") != AUDITED_CREATE_ENTRYPOINT_SHA256
            or manifest.get("frozen_bridge.py") != FROZEN_BRIDGE_SHA256):
        raise GateFailure("FROZEN_CANDIDATE_BINDING_MISMATCH")
    return sha256(canonical_json(manifest))


@dataclass(frozen=True)
class RuntimeConfig:
    path: Path
    config_sha256: str
    chain_id: int
    contract: str
    owner: str
    runtime_sha256: str
    rpc_url: str
    native_ledger_path: Path
    extension_ledger_path: Path
    attempt_history_path: Path
    wallet_lock_path: Path
    signer_path: Path
    signer_sha256: str
    stop_sentinels: tuple[Path, ...]
    required_weth: str
    approved_v3_pools: tuple[str, ...]
    pool_registry_sha256: str
    final_level1_record_path: Path
    test_only_fixture: bool
    readonly_extension_ledger_path: Path | None = None
    readonly_wallet_lock_path: Path | None = None


READ_URL_LITERAL = "http://172.31.20.134:8547"


def validate_read_url(url, *, fixture=False):
    if url == READ_URL_LITERAL:
        return
    if fixture and isinstance(url, str) and re.fullmatch(r"http://127[.]0[.]0[.]1:[1-9][0-9]{0,4}/?", url):
        if 1 <= int(urllib.parse.urlsplit(url).port) <= 65535:
            return
    raise GateFailure("RPC_URL_NOT_EXACT_APPROVED_LITERAL")


def rpc_address(value, code):
    """RPC addresses are exact 20-byte hex, independent of presentation case."""
    if not isinstance(value, str) or not re.fullmatch(r"0x[0-9a-fA-F]{40}", value):
        raise GateFailure(code)
    return to_checksum_address(value)


def load_config(path_value: str | Path) -> RuntimeConfig:
    path, raw = read_regular(path_value)
    doc = _json_bytes(raw, "RUNTIME_CONFIG_INVALID")
    if doc.get("schema") != CONFIG_SCHEMA:
        raise GateFailure("RUNTIME_CONFIG_SCHEMA_INVALID")
    if (type(doc.get("chain_id")) is not int or doc["chain_id"] != CHAIN_ID
            or doc.get("window_start_utc") != AUTH_START_UTC or doc.get("window_end_utc") != AUTH_END_UTC
            or doc.get("runtime_sha256") != ac.RUNTIME_SHA256 or doc.get("r2_sender_sha256") != ac.R2_SENDER_SHA256):
        raise GateFailure("RUNTIME_CONFIG_FROZEN_BINDING_MISMATCH")
    caps = doc.get("caps")
    expected_caps = {"day_wei": DAY_CAP_WEI, "envelope_wei": ENVELOPE_CAP_WEI, "floor_wei": FLOOR_WEI,
                     "arb_single_wei": ARB_SINGLE_CAP_WEI, "probe_single_wei": PROBE_SINGLE_CAP_WEI,
                     "rollback_day_wei": ROLLBACK_CAP_WEI,
                     "max_submit_started": MAX_SUBMIT_STARTED_PER_BATCH,
                     "stop_at_utc": BATCH_STOP_UTC}
    if caps != expected_caps:
        raise GateFailure("RUNTIME_CONFIG_LIMITS_MISMATCH")
    contract = _strict_checksum(doc.get("contract_address"), "RUNTIME_CONTRACT_NOT_EIP55")
    owner = _strict_checksum(doc.get("owner_address"), "RUNTIME_OWNER_NOT_EIP55")
    rpc_url = doc.get("rpc_url")
    fixture = doc.get("test_only_fixture") is True
    validate_read_url(rpc_url, fixture=fixture)
    paths = ("native_ledger_path", "extension_ledger_path", "attempt_history_path", "wallet_lock_path", "signer_path")
    if any(not isinstance(doc.get(name), str) or not doc[name] for name in paths):
        raise GateFailure("RUNTIME_CONFIG_PATH_MISSING")
    if any(not Path(doc[name]).is_absolute() for name in paths):
        raise GateFailure("RUNTIME_CONFIG_PATH_MUST_BE_ABSOLUTE")
    final_record_path = doc.get("final_level1_record_path")
    if not isinstance(final_record_path, str) or not Path(final_record_path).is_absolute():
        raise GateFailure("FINAL_LEVEL1_RECORD_PATH_REQUIRED")
    if not fixture and Path(doc["wallet_lock_path"]) != Path("/home/ubuntu/ohio_research/probe-wallet.lock"):
        raise GateFailure("SHARED_NATIVE_WEI_LOCK_PATH_MISMATCH")
    signer_sha = doc.get("signer_sha256")
    if not isinstance(signer_sha, str) or not re.fullmatch(r"[0-9a-f]{64}", signer_sha):
        raise GateFailure("SIGNER_REFERENCE_SHA_INVALID")
    sentinels = doc.get("stop_sentinels")
    if not isinstance(sentinels, list) or not sentinels or any(not isinstance(x, str) or not x for x in sentinels):
        raise GateFailure("STOP_SENTINEL_REFERENCE_MISSING")
    if fixture:
        fixture_paths = [Path(doc[name]) for name in paths] + [Path(x) for x in sentinels] + [Path(final_record_path)]
        root = ac.OUT.resolve()
        for fixture_path in fixture_paths:
            try:
                fixture_path.absolute().relative_to(root)
            except ValueError:
                raise GateFailure("TEST_FIXTURE_PATH_OUTSIDE_CANDIDATE_OUT") from None
    try:
        from frozen_bridge import WETH as FROZEN_WETH
    except Exception:
        raise GateFailure("FROZEN_WETH_BINDING_UNAVAILABLE") from None
    required_weth = _strict_checksum(doc.get("required_weth"), "RUNTIME_REQUIRED_WETH_INVALID")
    if required_weth.lower() != FROZEN_WETH.lower():
        raise GateFailure("RUNTIME_REQUIRED_WETH_FROZEN_BINDING_MISMATCH")
    pools = doc.get("approved_v3_pools")
    pool_registry_sha = doc.get("pool_registry_sha256")
    if (not isinstance(pools, list) or not pools
            or not isinstance(pool_registry_sha, str)
            or not re.fullmatch(r"[0-9a-f]{64}", pool_registry_sha)):
        raise GateFailure("RUNTIME_V3_POOL_REGISTRY_REQUIRED")
    canonical_pools = tuple(_strict_checksum(item, "RUNTIME_V3_POOL_ADDRESS_INVALID") for item in pools)
    if len(set(map(str.lower, canonical_pools))) != len(canonical_pools):
        raise GateFailure("RUNTIME_V3_POOL_REGISTRY_DUPLICATE")
    if not fixture:
        registry_path = doc.get("pool_registry_path")
        if not isinstance(registry_path, str) or not registry_path or not Path(registry_path).is_absolute():
            raise GateFailure("RUNTIME_V3_POOL_REGISTRY_PATH_REQUIRED")
        _, registry_raw = read_regular(registry_path, expected_sha256=pool_registry_sha)
        registry_doc = _json_bytes(registry_raw, "RUNTIME_V3_POOL_REGISTRY_INVALID")
        if registry_doc.get("schema") != "t566-v3-pool-registry/v1" or registry_doc.get("pools") != pools:
            raise GateFailure("RUNTIME_V3_POOL_REGISTRY_BINDING_INVALID")
    else:
        expected_pool_hash = sha256(canonical_json({"schema": "t566-v3-pool-registry/v1", "pools": pools}))
        if pool_registry_sha != expected_pool_hash:
            raise GateFailure("TEST_V3_POOL_REGISTRY_HASH_INVALID")
    readonly_state = doc.get("readonly_state")
    if readonly_state is not None:
        if (not isinstance(readonly_state, dict) or set(readonly_state) != {"extension_ledger_path", "wallet_lock_path"}
                or any(not isinstance(v, str) or not Path(v).is_absolute() for v in readonly_state.values())):
            raise GateFailure("READONLY_STATE_REFERENCE_INVALID")
        if fixture:
            for value in readonly_state.values():
                try:
                    Path(value).absolute().relative_to(ac.OUT.resolve())
                except ValueError:
                    raise GateFailure("READONLY_TEST_PATH_OUTSIDE_CANDIDATE") from None
        if readonly_state["extension_ledger_path"] == doc["extension_ledger_path"] or readonly_state["wallet_lock_path"] == doc["wallet_lock_path"]:
            raise GateFailure("READONLY_STATE_MUST_BE_DISTINCT")
    return RuntimeConfig(
        path=path, config_sha256=sha256(raw), chain_id=CHAIN_ID, contract=contract, owner=owner,
        runtime_sha256=ac.RUNTIME_SHA256, rpc_url=rpc_url,
        native_ledger_path=Path(doc["native_ledger_path"]), extension_ledger_path=Path(doc["extension_ledger_path"]),
        attempt_history_path=Path(doc["attempt_history_path"]), wallet_lock_path=Path(doc["wallet_lock_path"]),
        signer_path=Path(doc["signer_path"]), signer_sha256=signer_sha,
        stop_sentinels=tuple(Path(x) for x in sentinels), required_weth=required_weth,
        approved_v3_pools=canonical_pools, pool_registry_sha256=pool_registry_sha,
        final_level1_record_path=Path(final_record_path),
        test_only_fixture=fixture,
        readonly_extension_ledger_path=Path(readonly_state["extension_ledger_path"]) if readonly_state else None,
        readonly_wallet_lock_path=Path(readonly_state["wallet_lock_path"]) if readonly_state else None,
    )


def _validate_evidence_doc(name: str, doc: dict[str, Any], *, digest: str,
                           config: RuntimeConfig, now_utc: str, allow_fixture: bool) -> None:
    if (doc.get("schema") != EVIDENCE_SCHEMA or doc.get("type") != name or doc.get("status") != "pass"
            or doc.get("candidate_sha256") != digest or doc.get("window_start_utc") != AUTH_START_UTC
            or doc.get("window_end_utc") != AUTH_END_UTC):
        raise GateFailure("EVIDENCE_FIELDS_OR_BINDING_INVALID", evidence=name)
    fixture = doc.get("test_only_fixture") is True
    if fixture and not allow_fixture:
        raise GateFailure("SYNTHETIC_EVIDENCE_NOT_PRODUCTION_AUTHORITY", evidence=name)
    if not fixture and doc.get("origin") != "primary" and name not in {"user_batch_authorization", "host_config_approval"}:
        raise GateFailure("EVIDENCE_NOT_PRIMARY_SOURCE", evidence=name)
    if fixture and doc.get("origin") != "synthetic-test-fixture":
        raise GateFailure("SYNTHETIC_EVIDENCE_ORIGIN_INVALID", evidence=name)
    if name != "user_batch_authorization":
        _verify_evidence_source_files(name, doc, digest)
    if name in ("independent_review", "readonly_review"):
        reviewer = doc.get("reviewer_id")
        author = doc.get("author_id")
        if (not isinstance(reviewer, str) or not reviewer or not isinstance(author, str) or not author
                or reviewer == author or doc.get("reviewed_candidate_sha256") != digest):
            raise GateFailure("NON_AUTHOR_REVIEW_BINDING_INVALID", evidence=name)
    elif name == "onchain_smoke":
        if (type(doc.get("confirmations")) is not int or doc["confirmations"] < 15
                or not isinstance(doc.get("transaction_hash"), str)
                or not re.fullmatch(r"0x[0-9a-fA-F]{64}", doc["transaction_hash"])):
            raise GateFailure("ONCHAIN_SMOKE_EVIDENCE_INCOMPLETE")
    elif name == "six_hour_would":
        if (type(doc.get("duration_seconds")) is not int or doc["duration_seconds"] < 21_600
                or type(doc.get("non_tax_net_positive_count")) is not int
                or doc["non_tax_net_positive_count"] < 3):
            raise GateFailure("SIX_HOUR_WOULD_EVIDENCE_INCOMPLETE")
    elif name == "posthoc_lite":
        would = doc.get("would_count")
        passed = doc.get("net_positive_count")
        try:
            bridge_records = verify_posthoc_records(doc.get("calldata_bridge_records"))
        except BridgeBindingError:
            raise GateFailure("POSTHOC_BRIDGE_BINDING_INVALID") from None
        if type(would) is not int or would <= 0 or type(passed) is not int or passed < 0 or passed / would < 0.70:
            raise GateFailure("POSTHOC_LITE_DENOMINATOR_OR_RATE_INVALID")
        if len(bridge_records) != would:
            raise GateFailure("POSTHOC_BRIDGE_BINDING_COUNT_MISMATCH")
    elif name == "arb_ledger_extension_approval":
        if (doc.get("allow_schema_create") is not True or doc.get("allow_arb_events") is not True
                or doc.get("source_native_ledger_sha256") is None):
            raise GateFailure("ARB_LEDGER_SCHEMA_APPROVAL_MISSING")
    elif name == "user_batch_authorization":
        required_caps = {"day_wei": DAY_CAP_WEI, "envelope_wei": ENVELOPE_CAP_WEI,
                         "floor_wei": FLOOR_WEI, "arb_single_wei": ARB_SINGLE_CAP_WEI,
                         "probe_single_wei": 0, "rollback_day_wei": ROLLBACK_CAP_WEI}
        if (doc.get("scope") != "T566_R7_BATCH" or doc.get("authorized_candidate_sha256") != digest
                or doc.get("max_submit_started") != MAX_SUBMIT_STARTED_PER_BATCH
                or doc.get("max_probe_attempts") != 0 or doc.get("caps_wei") != required_caps
                or doc.get("batch_stop_utc") != BATCH_STOP_UTC
                or doc.get("window_start_utc") != AUTH_START_UTC or doc.get("window_end_utc") != AUTH_END_UTC):
            raise GateFailure("USER_BATCH_AUTHORIZATION_INVALID")
        if fixture:
            if doc.get("authorization_source_sha256") == R7_USER_AUTH_SHA256:
                raise GateFailure("SYNTHETIC_AUTH_MUST_NOT_CLAIM_USER_SOURCE")
        else:
            source_path = doc.get("authorization_text_path")
            source_sha = doc.get("authorization_source_sha256")
            if (not isinstance(source_path, str) or not isinstance(source_sha, str)
                    or source_sha != R7_USER_AUTH_SHA256):
                raise GateFailure("USER_AUTH_SOURCE_REFERENCE_REQUIRED")
            read_regular(source_path, expected_sha256=R7_USER_AUTH_SHA256)
    elif name == "signer_reference":
        if (doc.get("signer_path") != str(config.signer_path)
                or doc.get("signer_sha256") != config.signer_sha256
                or doc.get("owner_address") != config.owner):
            raise GateFailure("SIGNER_FILE_REFERENCE_BINDING_INVALID")
    elif name == "host_config_approval":
        if (doc.get("rpc_url_sha256") != sha256(config.rpc_url.encode())
                or doc.get("config_sha256") != config.config_sha256
                or doc.get("approved_rpc_host") != urllib.parse.urlsplit(config.rpc_url).hostname
                or doc.get("wallet_lock_path_sha256") != sha256(str(config.wallet_lock_path).encode())
                or doc.get("native_ledger_path_sha256") != sha256(str(config.native_ledger_path).encode())
                or doc.get("extension_ledger_path_sha256") != sha256(str(config.extension_ledger_path).encode())):
            raise GateFailure("RPC_HOST_CONFIGURATION_APPROVAL_INVALID")


@dataclass(frozen=True)
class EvidenceBundle:
    manifest_path: Path
    manifest_sha256: str
    candidate_sha256: str
    config_sha256: str
    documents: dict[str, dict[str, Any]]
    document_hashes: dict[str, str]
    day_cap_wei: int
    rollback_cap_wei: int


def load_evidence_bundle(path_value: str | Path, config: RuntimeConfig, *, now_utc: str,
                         allow_fixture: bool = False) -> EvidenceBundle:
    manifest_path, raw = read_regular(path_value)
    manifest = _json_bytes(raw, "EVIDENCE_MANIFEST_INVALID")
    if manifest.get("schema") != MANIFEST_SCHEMA or manifest.get("config_sha256") != config.config_sha256:
        raise GateFailure("EVIDENCE_MANIFEST_OR_CONFIG_BINDING_INVALID")
    digest = candidate_digest()
    if manifest.get("candidate_sha256") != digest:
        raise GateFailure("EVIDENCE_CANDIDATE_SHA_MISMATCH")
    refs = manifest.get("evidence")
    if not isinstance(refs, dict) or set(refs) != set(REQUIRED_EVIDENCE):
        raise GateFailure("EVIDENCE_MANIFEST_REQUIRED_FILES_MISSING")
    docs: dict[str, dict[str, Any]] = {}
    hashes: dict[str, str] = {}
    for name in REQUIRED_EVIDENCE:
        ref = refs[name]
        if not isinstance(ref, dict) or not isinstance(ref.get("path"), str):
            raise GateFailure("EVIDENCE_FILE_REFERENCE_INVALID", evidence=name)
        if not isinstance(ref.get("sha256"), str) or not re.fullmatch(r"[0-9a-f]{64}", ref["sha256"]):
            raise GateFailure("EVIDENCE_FILE_SHA_REQUIRED", evidence=name)
        doc_path, doc_raw = read_regular(ref["path"], expected_sha256=ref["sha256"])
        doc = _json_bytes(doc_raw, "EVIDENCE_DOCUMENT_INVALID")
        _validate_evidence_doc(name, doc, digest=digest, config=config, now_utc=now_utc,
                               allow_fixture=allow_fixture)
        docs[name] = doc
        hashes[name] = sha256(doc_raw)
    return EvidenceBundle(manifest_path, sha256(raw), digest, config.config_sha256, docs, hashes,
                          DAY_CAP_WEI, ROLLBACK_CAP_WEI)


def verify_final_level1_binding(path_value: str | Path, *, expected_candidate_sha256: str) -> dict[str, Any]:
    """Verify the later first-level ACCEPT package; readonly mode never calls this."""
    _, raw = read_regular(path_value)
    record = _json_bytes(raw, "FINAL_LEVEL1_RECORD_INVALID")
    if (record.get("schema") != "t566-level1-final-binding/v1"
            or record.get("decision") != "ACCEPT"
            or record.get("reviewed_candidate_sha256") != expected_candidate_sha256
            or not isinstance(record.get("author_id"), str)
            or not isinstance(record.get("reviewer_id"), str)
            or not record["author_id"] or not record["reviewer_id"]
            or record["author_id"] == record["reviewer_id"]):
        raise GateFailure("FINAL_LEVEL1_REVIEW_NOT_ACCEPTED_OR_SOURCE_MISMATCH")
    art_path, art_raw = read_regular(record.get("art_record_path", ""),
                                     expected_sha256=record.get("art_record_sha256"))
    art = _json_bytes(art_raw, "FINAL_LEVEL1_ART_RECORD_INVALID")
    if (art.get("decision") != "ACCEPT" or art.get("reviewed_candidate_sha256") != expected_candidate_sha256
            or art.get("author_id") != record.get("author_id")
            or art.get("reviewer_id") != record.get("reviewer_id")):
        raise GateFailure("FINAL_LEVEL1_ART_RECORD_BINDING_INVALID")
    _, commit_raw = read_regular(record.get("commit_record_path", ""),
                                 expected_sha256=record.get("commit_record_sha256"))
    commit = _json_bytes(commit_raw, "FINAL_LEVEL1_COMMIT_RECORD_INVALID")
    _, manifest_raw = read_regular(record.get("source_manifest_path", ""),
                                   expected_sha256=record.get("reviewed_source_manifest_sha256"))
    if (commit.get("schema") != "t566-commit-binding/v1"
            or commit.get("commit_sha256") != record.get("reviewed_commit_sha256")
            or commit.get("source_manifest_sha256") != record.get("reviewed_source_manifest_sha256")
            or record.get("reviewed_source_manifest_sha256") != sha256(manifest_raw)):
        raise GateFailure("FINAL_LEVEL1_COMMIT_BINDING_INVALID")
    host_files = record.get("host_files")
    if not isinstance(host_files, list) or not host_files:
        raise GateFailure("FINAL_LEVEL1_HOST_FILE_SHA_LIST_REQUIRED")
    seen: set[str] = set()
    for item in host_files:
        if (not isinstance(item, dict) or not isinstance(item.get("path"), str)
                or not isinstance(item.get("sha256"), str) or not re.fullmatch(r"[0-9a-f]{64}", item["sha256"])
                or item["path"] in seen):
            raise GateFailure("FINAL_LEVEL1_HOST_FILE_REFERENCE_INVALID")
        read_regular(item["path"], expected_sha256=item["sha256"])
        seen.add(item["path"])
    prereqs = record.get("prerequisites")
    if (record.get("prerequisites_status") != "PASS" or not isinstance(prereqs, list) or not prereqs
            or any(not isinstance(item, dict) or item.get("status") != "PASS"
                   or not isinstance(item.get("path"), str)
                   or not isinstance(item.get("sha256"), str)
                   or not re.fullmatch(r"[0-9a-f]{64}", item["sha256"]) for item in prereqs)):
        raise GateFailure("FINAL_LEVEL1_PREREQUISITES_NOT_PASS")
    for item in prereqs:
        read_regular(item["path"], expected_sha256=item["sha256"])
    import subprocess
    repository = record.get("art_repository_path")
    commit_id = record.get("art_commit")
    relative = record.get("art_record_relative_path")
    if (not isinstance(repository, str) or not Path(repository).is_absolute()
            or not isinstance(commit_id, str) or not re.fullmatch(r"[0-9a-f]{40}", commit_id)
            or not isinstance(relative, str) or Path(relative).is_absolute() or ".." in Path(relative).parts):
        raise GateFailure("FINAL_LEVEL1_REAL_ART_COMMIT_REQUIRED")
    shown = subprocess.run(["git", "-C", repository, "show", commit_id + ":" + relative],
                           capture_output=True, check=False, timeout=8)
    if shown.returncode != 0 or shown.stdout != art_raw:
        raise GateFailure("FINAL_LEVEL1_ART_COMMITTED_BYTES_MISMATCH")
    return {"record_sha256": sha256(raw), "candidate_sha256": expected_candidate_sha256,
            "art_record_sha256": sha256(art_raw), "commit_record_sha256": sha256(commit_raw),
            "host_file_count": len(host_files), "host_files": host_files}


def verify_attempt_history(path_value: str | Path, expected_sha256: str | None = None) -> dict[str, Any]:
    _, raw = read_regular(path_value, expected_sha256=expected_sha256)
    doc = _json_bytes(raw, "ATTEMPT_HISTORY_INVALID")
    if (doc.get("schema") != ATTEMPT_IMPORT_SCHEMA or doc.get("history_complete") is not True
            or not isinstance(doc.get("events"), list)):
        raise GateFailure("ATTEMPT_HISTORY_NOT_COMPLETE")
    events = doc["events"]
    prev: str | None = None
    attempts = {"arb": 0, "probe": 0}
    nonces: set[int] = set()
    pending: set[str] = set()
    reserved: dict[str, dict[str, Any]] = {}
    states: dict[str, str] = {}
    stopped = False
    for index, event in enumerate(events):
        if not isinstance(event, dict) or event.get("schema") != ac.JOURNAL_SCHEMA or event.get("seq") != index:
            raise GateFailure("ATTEMPT_HISTORY_SCHEMA_SEQUENCE_INVALID")
        body = {key: value for key, value in event.items() if key != "event_sha256"}
        claimed = event.get("event_sha256")
        if event.get("previous_event_sha256") != prev or claimed != sha256(canonical_json(body)):
            raise GateFailure("ATTEMPT_HISTORY_HASH_CHAIN_INVALID")
        name = event.get("event")
        rid = event.get("attempt_id")
        if name == "attempt":
            kind = event.get("kind")
            nonce = event.get("nonce")
            cost = event.get("max_cost_wei")
            cap = ARB_SINGLE_CAP_WEI if kind == "arb" else PROBE_SINGLE_CAP_WEI if kind == "probe" else 0
            if (kind not in attempts or not isinstance(rid, str) or rid in reserved or type(nonce) is not int
                    or nonce < 0 or nonce in nonces or type(cost) is not int or cost <= 0 or cost > cap
                    or cap == 0):
                raise GateFailure("ATTEMPT_HISTORY_RESERVATION_INVALID")
            attempts[kind] += 1
            nonces.add(nonce)
            pending.add(rid)
            reserved[rid] = event
            states[rid] = "attempt"
        elif name == "unknown":
            if rid not in pending or states.get(rid) != "attempt":
                raise GateFailure("ATTEMPT_HISTORY_TRANSITION_INVALID")
            states[rid] = "unknown"
        elif name == "submitted":
            if rid not in pending or states.get(rid) not in ("attempt", "unknown"):
                raise GateFailure("ATTEMPT_HISTORY_TRANSITION_INVALID")
            states[rid] = "submitted"
        elif name == "aborted":
            if rid not in pending or states.get(rid) != "attempt":
                raise GateFailure("ATTEMPT_HISTORY_TERMINAL_INVALID")
            pending.remove(rid)
        elif name == "settled":
            if rid not in pending or states.get(rid) != "submitted":
                raise GateFailure("ATTEMPT_HISTORY_UNKNOWN_RESERVATION_MUST_REMAIN")
            fee = event.get("actual_fee_wei")
            if type(fee) is not int or fee < 0 or fee > int(reserved[rid]["max_cost_wei"]):
                raise GateFailure("ATTEMPT_HISTORY_FEE_INVALID")
            pending.remove(rid)
        elif name == "stop":
            stopped = True
        else:
            raise GateFailure("ATTEMPT_HISTORY_EVENT_UNKNOWN")
        prev = claimed
    if pending or stopped:
        raise GateFailure("ATTEMPT_HISTORY_PENDING_OR_STOPPED")
    return {"sha256": sha256(raw), "counts": attempts, "nonces": sorted(nonces), "last_event_sha256": prev}


@dataclass(frozen=True)
class LedgerState:
    source_sha256: str
    source_last_event_sha256: str
    source_events: int
    daily_spent_wei: dict[str, int]
    cumulative_spent_wei: int
    next_nonce: int
    used_nonces: tuple[int, ...]
    pending: tuple[dict[str, Any], ...]
    unknown: bool
    stopped: bool
    rollback_by_day: dict[str, int]
    attempts: dict[str, int]
    last_proof_day: str
    proof_covered_through_nonce: int
    consecutive_reverts: int


def verify_native_ledger(path_value: str | Path, *, expected_owner: str,
                         attempt_history_path: str | Path,
                         attempt_history_sha256: str | None = None) -> tuple[list[dict[str, Any]], LedgerState, dict[str, Any]]:
    """Use the frozen native parser as the only native financial-state authority.

    This adapter retains source-byte, owner, sender/runtime, and reservation identity
    binding. It does not replay native fees, nonce progression, fuses, or rollback
    totals. Native events are inspected only for reservation identity/deduplication.
    """
    path, raw = read_regular(path_value)
    if not raw.endswith(b"\n") or not raw:
        raise GateFailure("NATIVE_LEDGER_TORN_OR_EMPTY")
    nw = ac.NATIVE_WEI
    try:
        events, native = nw.NativeWeiLedger(path)._load(allow_pending=True)
    except nw.GateError as exc:
        raise GateFailure("NATIVE_LEDGER_FROZEN_LOAD_REJECTED", native_error=str(exc)) from None
    except Exception:
        raise GateFailure("NATIVE_LEDGER_FROZEN_LOAD_UNKNOWN") from None
    if not isinstance(events, list) or not events or not isinstance(native, dict):
        raise GateFailure("NATIVE_LEDGER_FROZEN_STATE_SHAPE_INVALID")
    if events[0].get("schema") != nw.LEDGER_SCHEMA or events[0].get("event") != "bootstrap":
        raise GateFailure("NATIVE_LEDGER_GENESIS_SCHEMA_INVALID")
    genesis = events[0]
    if (genesis.get("chain_id") != CHAIN_ID or genesis.get("sender_sha256") != ac.R2_SENDER_SHA256
            or genesis.get("runtime_sha256") != ac.RUNTIME_SHA256
            or genesis.get("window_start_utc") != AUTH_START_UTC
            or genesis.get("window_end_utc") != AUTH_END_UTC
            or not isinstance(genesis.get("deployer"), str)):
        raise GateFailure("NATIVE_LEDGER_GENESIS_BINDING_INVALID")
    try:
        owner = to_checksum_address(genesis["deployer"])
    except Exception:
        raise GateFailure("NATIVE_LEDGER_OWNER_INVALID") from None
    if owner != genesis["deployer"] or owner != _strict_checksum(expected_owner, "RUNTIME_OWNER_NOT_EIP55"):
        raise GateFailure("NATIVE_LEDGER_OWNER_NOT_EIP55")

    # These event fields are provenance/deduplication inputs only. All financial
    # counters and fuses below come directly from the frozen _load() result.
    reservation_ids: set[str] = set()
    source_nonces: set[int] = set()
    for event in events:
        if event.get("event") != "reserve":
            continue
        reservation_id, nonce = event.get("reservation_id"), event.get("nonce")
        if (not isinstance(reservation_id, str) or not reservation_id
                or reservation_id in reservation_ids or type(nonce) is not int or nonce < 0):
            raise GateFailure("NATIVE_LEDGER_RESERVATION_PROVENANCE_INVALID")
        reservation_ids.add(reservation_id)
        source_nonces.add(nonce)

    # Bind the parser result to the exact raw bytes read by this adapter.
    try:
        _, raw_after = read_regular(path)
    except GateFailure:
        raise GateFailure("NATIVE_LEDGER_CHANGED_DURING_LOAD") from None
    if raw_after != raw or sha256(raw_after) != sha256(raw):
        raise GateFailure("NATIVE_LEDGER_CHANGED_DURING_LOAD")

    imported_attempts = verify_attempt_history(attempt_history_path, attempt_history_sha256)
    daily = native.get("day_spent_wei")
    cumulative = native.get("envelope_spent_wei")
    next_nonce = native.get("next_nonce")
    rollback = native.get("rollback_by_day")
    pending_by_id = native.get("pending_reservations")
    unknown = native.get("unknown")
    consecutive = native.get("consecutive_reverts")
    proof_day = native.get("last_proof_day")
    covered_nonce = native.get("covered_through_nonce")
    if (not isinstance(daily, dict) or any(type(day_value) is not int for day_value in daily.values())
            or type(cumulative) is not int or type(next_nonce) is not int
            or not isinstance(rollback, dict) or any(type(value) is not int for value in rollback.values())
            or not isinstance(pending_by_id, dict) or type(unknown) is not bool
            or type(consecutive) is not int or not isinstance(proof_day, str)
            or type(covered_nonce) is not int):
        raise GateFailure("NATIVE_LEDGER_FROZEN_STATE_SHAPE_INVALID")
    imported_nonces = imported_attempts.get("nonces")
    if not isinstance(imported_nonces, (list, tuple)) or any(type(nonce) is not int for nonce in imported_nonces):
        raise GateFailure("ATTEMPT_HISTORY_NONCE_SOURCE_INVALID")
    attempt_counts = imported_attempts.get("counts")
    if not isinstance(attempt_counts, dict):
        raise GateFailure("ATTEMPT_HISTORY_COUNT_SOURCE_INVALID")

    state = LedgerState(
        source_sha256=sha256(raw),
        source_last_event_sha256=str(events[-1].get("event_sha256", "")),
        source_events=len(events),
        daily_spent_wei=dict(daily),
        cumulative_spent_wei=cumulative,
        next_nonce=next_nonce,
        used_nonces=tuple(sorted(source_nonces | set(imported_nonces))),
        pending=tuple(pending_by_id.values()),
        unknown=unknown,
        # A successful frozen _load() has already rejected native stop/fuse state.
        stopped=False,
        rollback_by_day=dict(rollback),
        attempts=dict(attempt_counts),
        last_proof_day=proof_day,
        proof_covered_through_nonce=covered_nonce,
        consecutive_reverts=consecutive,
    )
    return events, state, imported_attempts

def _state_summary(state: LedgerState, attempts_sha: str) -> dict[str, Any]:
    return {
        "source_ledger_sha256": state.source_sha256,
        "source_last_event_sha256": state.source_last_event_sha256,
        "source_events": state.source_events,
        "daily_spent_wei": state.daily_spent_wei,
        "cumulative_spent_wei": state.cumulative_spent_wei,
        "next_nonce": state.next_nonce,
        "used_nonces": list(state.used_nonces),
        "pending_count": len(state.pending),
        "unknown": state.unknown,
        "stopped": state.stopped,
        "attempt_counts": state.attempts,
        "attempt_history_sha256": attempts_sha,
    }


def approved_rollback_cap_wei(rollback_cap_wei: int | None = None) -> int:
    """Return the user-authorized fixed wei cap, bounded by frozen native policy."""
    if rollback_cap_wei is not None and (type(rollback_cap_wei) is not int or rollback_cap_wei < 0):
        raise GateFailure("ROLLBACK_CAP_ARGUMENT_INVALID")
    return min(ROLLBACK_CAP_WEI, ac.NATIVE_WEI.REVERT_DAY_CAP)


def _apply_rollback_settlement(state: dict[str, Any], *, day: str, fee: int, reverted: bool,
                               net_profit_wei: int, rollback_cap_wei: int) -> None:
    if (type(fee) is not int or fee < 0 or type(reverted) is not bool
            or type(net_profit_wei) is not int or type(rollback_cap_wei) is not int or rollback_cap_wei < 0):
        raise GateFailure("ROLLBACK_SETTLEMENT_FIELDS_INVALID")
    if reverted:
        day_total = state["rollback_by_day"].get(day, 0) + fee
        state["rollback_by_day"][day] = day_total
        state["consecutive_reverts"] += 1
        if state["consecutive_reverts"] >= 10 or (day_total > 0 and day_total >= rollback_cap_wei):
            state["stopped"] = True
    elif net_profit_wei <= 0:
        state["stopped"] = True
    else:
        state["consecutive_reverts"] = 0


def _chain_event(event: dict[str, Any], previous: str | None, seq: int) -> dict[str, Any]:
    row = {"schema": EXT_SCHEMA, "seq": seq, **event, "previous_event_sha256": previous}
    row["event_sha256"] = sha256(canonical_json(row))
    return row


def _verified_extension_progress_sha256(state: dict[str, Any]) -> str:
    """Bind nonce gates to the exact hash-linked extension replay result."""
    events = state.get("events")
    used_nonces = state.get("used_nonces")
    if not isinstance(events, list) or not events or not isinstance(used_nonces, set):
        raise GateFailure("ARB_EXTENSION_PROGRESS_SHAPE_INVALID")
    payload = {
        "source_ledger_sha256": state.get("source_ledger_sha256"),
        "last_event_sha256": state.get("last_event_sha256"),
        "event_sha256_chain": [row.get("event_sha256") for row in events if isinstance(row, dict)],
        "daily_spent_wei": state.get("daily_spent_wei"),
        "cumulative_spent_wei": state.get("cumulative_spent_wei"),
        "next_nonce": state.get("next_nonce"),
        "used_nonces": sorted(used_nonces),
        "attempt_counts": state.get("attempt_counts"),
        "submit_started_counts": state.get("submit_started_counts"),
        "processed_record_sha256": sorted(state.get("processed_record_sha256", set())),
        "pending": state.get("pending"),
        "unknown": state.get("unknown"),
        "stopped": state.get("stopped"),
        "rollback_by_day": state.get("rollback_by_day"),
        "consecutive_reverts": state.get("consecutive_reverts"),
    }
    return sha256(canonical_json(payload))


class ArbExtensionLedger:
    """Read-only import of native v2 plus append-only, hash-linked arb extension."""
    def __init__(self, path: Path):
        self.path = path

    def initialize(self, *, config: RuntimeConfig, native_state: LedgerState, attempts: dict[str, Any],
                   lock: "WalletLock", bundle: EvidenceBundle | None = None,
                   test_only_fixture: bool = False) -> dict[str, Any]:
        if not lock.held:
            raise GateFailure("ARB_EXTENSION_IMPORT_REQUIRES_SHARED_WALLET_LOCK")
        if test_only_fixture and not config.test_only_fixture:
            raise GateFailure("TEST_FIXTURE_CANNOT_CREATE_PRODUCTION_SCHEMA")
        if self.path.exists() or self.path.is_symlink():
            raise GateFailure("ARB_EXTENSION_ALREADY_EXISTS")
        if native_state.pending or native_state.unknown or native_state.stopped or attempts["counts"] != native_state.attempts:
            raise GateFailure("ARB_EXTENSION_IMPORT_SOURCE_NOT_TERMINAL")
        if test_only_fixture:
            approval_sha256 = (bundle.document_hashes["arb_ledger_extension_approval"] if bundle is not None
                               else sha256(b"synthetic-test-only-arb-schema-approval"))
        else:
            if bundle is None:
                raise GateFailure("ARB_EXTENSION_SCHEMA_APPROVAL_REQUIRED")
            _validate_approval_matches_ledger(bundle, native_state, config)
            approval = bundle.documents["arb_ledger_extension_approval"]
            user_auth = bundle.documents["user_batch_authorization"]
            if (approval.get("allow_schema_create") is not True or approval.get("source_native_ledger_sha256") != native_state.source_sha256
                    or user_auth.get("scope") != "T566_R7_BATCH"):
                raise GateFailure("ARB_EXTENSION_SCHEMA_APPROVAL_REQUIRED")
            approval_sha256 = bundle.document_hashes["arb_ledger_extension_approval"]
        summary = _state_summary(native_state, attempts["sha256"])
        event = _chain_event({
            "event": "import", "created_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "source_ledger_sha256": native_state.source_sha256,
            "source_last_event_sha256": native_state.source_last_event_sha256,
            "source_summary_sha256": sha256(canonical_json(summary)),
            "attempt_history_sha256": attempts["sha256"], "attempt_counts": attempts["counts"],
            "submit_started_counts": {"arb": 0, "probe": 0},
            "daily_spent_wei": native_state.daily_spent_wei,
            "cumulative_spent_wei": native_state.cumulative_spent_wei,
            "next_nonce": native_state.next_nonce, "used_nonces": list(native_state.used_nonces),
            "schema_approval_sha256": approval_sha256,
            "source_native_schema": ac.NATIVE_WEI.LEDGER_SCHEMA,
        }, None, 0)
        data = canonical_json(event) + b"\n"
        try:
            fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
        except Exception:
            raise GateFailure("ARB_EXTENSION_CREATE_FAILED") from None
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        return event

    def load(self, *, config: RuntimeConfig, native_state: LedgerState,
             attempts: dict[str, Any], rollback_cap_wei: int | None = None) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        rollback_limit = approved_rollback_cap_wei(rollback_cap_wei)
        _, raw = read_regular(self.path)
        if not raw.endswith(b"\n") or not raw:
            raise GateFailure("ARB_EXTENSION_TORN_OR_EMPTY")
        try:
            events = [json.loads(line) for line in raw.splitlines()]
        except Exception:
            raise GateFailure("ARB_EXTENSION_JSON_INVALID") from None
        if not events or any(not isinstance(x, dict) for x in events):
            raise GateFailure("ARB_EXTENSION_MISSING_OR_INVALID")
        prev: str | None = None
        for index, event in enumerate(events):
            if event.get("schema") != EXT_SCHEMA or event.get("seq") != index:
                raise GateFailure("ARB_EXTENSION_SEQUENCE_OR_SCHEMA_INVALID")
            body = {key: value for key, value in event.items() if key != "event_sha256"}
            if event.get("previous_event_sha256") != prev or event.get("event_sha256") != sha256(canonical_json(body)):
                raise GateFailure("ARB_EXTENSION_HASH_CHAIN_INVALID")
            prev = event["event_sha256"]
        genesis = events[0]
        summary = _state_summary(native_state, attempts["sha256"])
        if (genesis.get("event") != "import" or genesis.get("source_native_schema") != ac.NATIVE_WEI.LEDGER_SCHEMA
                or genesis.get("source_ledger_sha256") != native_state.source_sha256
                or genesis.get("source_last_event_sha256") != native_state.source_last_event_sha256
                or genesis.get("source_summary_sha256") != sha256(canonical_json(summary))
                or genesis.get("attempt_history_sha256") != attempts["sha256"]
                or genesis.get("attempt_counts") != attempts["counts"]
                or genesis.get("submit_started_counts") != {"arb": 0, "probe": 0}):
            raise GateFailure("ARB_EXTENSION_IMPORT_BINDING_STALE")
        state = {
            "daily_spent_wei": dict(native_state.daily_spent_wei),
            "cumulative_spent_wei": native_state.cumulative_spent_wei,
            "next_nonce": native_state.next_nonce,
            "used_nonces": set(native_state.used_nonces),
            "attempt_counts": dict(attempts["counts"]),
            "submit_started_counts": {"arb": 0, "probe": 0},
            "processed_record_sha256": set(),
            "pending": {}, "unknown": native_state.unknown,
            "stopped": native_state.stopped,
            "rollback_by_day": dict(native_state.rollback_by_day),
            "consecutive_reverts": native_state.consecutive_reverts,
            "last_event_sha256": prev,
            "events": events,
        }
        for event in events[1:]:
            typ = event.get("event")
            rid = event.get("attempt_id")
            if typ == "reserve":
                kind, nonce, cost = event.get("kind"), event.get("nonce"), event.get("max_cost_wei")
                record_sha = event.get("source_record_sha256")
                if (kind != "arb" or not isinstance(rid, str) or rid in state["pending"]
                        or type(nonce) is not int or nonce != state["next_nonce"] or type(cost) is not int or cost <= 0
                        or nonce in state["used_nonces"]
                        or (record_sha is not None and (not isinstance(record_sha, str)
                            or not re.fullmatch(r"[0-9a-f]{64}", record_sha)
                            or record_sha in state["processed_record_sha256"]))):
                    raise GateFailure("ARB_EXTENSION_RESERVATION_INVALID")
                day = event.get("utc_day")
                if not isinstance(day, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
                    raise GateFailure("ARB_EXTENSION_RESERVATION_DAY_INVALID")
                state["attempt_counts"][kind] += 1
                if record_sha is not None:
                    state["processed_record_sha256"].add(record_sha)
                state["daily_spent_wei"][day] = state["daily_spent_wei"].get(day, 0) + cost
                state["cumulative_spent_wei"] += cost
                state["used_nonces"].add(nonce)
                state["pending"][rid] = dict(event)
            elif typ in ("signed", "submit_started", "submitted", "unknown"):
                if rid not in state["pending"]:
                    raise GateFailure("ARB_EXTENSION_TRANSITION_WITHOUT_RESERVATION")
                current = state["pending"][rid]
                if typ == "signed":
                    if (current.get("state", "reserved") != "reserved"
                            or type(event.get("nonce")) is not int or event.get("nonce") != current["nonce"]
                            or not re.fullmatch(r"[0-9a-f]{64}", str(event.get("signed_tx_sha256", "")))
                            or type(event.get("signed_tx_bytes")) is not int or event["signed_tx_bytes"] <= 0
                            or not re.fullmatch(r"0x[0-9a-fA-F]{64}", str(event.get("expected_tx_hash", "")))):
                        raise GateFailure("ARB_EXTENSION_SIGN_TRANSITION_INVALID")
                elif typ == "submit_started":
                    if (current.get("state") != "signed" or event.get("nonce") != current["nonce"]
                            or event.get("expected_tx_hash") != current.get("expected_tx_hash")):
                        raise GateFailure("ARB_EXTENSION_SUBMIT_TRANSITION_INVALID")
                    kind = current.get("kind")
                    if (kind != "arb" or state["submit_started_counts"].get(kind, 0)
                            >= MAX_SUBMIT_STARTED_PER_BATCH):
                        raise GateFailure("ARB_EXTENSION_SUBMIT_STARTED_CAP_REACHED")
                    state["submit_started_counts"][kind] += 1
                elif typ == "submitted":
                    if (current.get("state") != "submit_started"
                            or type(event.get("nonce")) is not int or event.get("nonce") != current["nonce"]
                            or event.get("tx_hash") != current.get("expected_tx_hash")
                            or event.get("signed_tx_sha256") != current.get("signed_tx_sha256")
                            or not re.fullmatch(r"0x[0-9a-fA-F]{64}", str(event.get("tx_hash", "")))):
                        raise GateFailure("ARB_EXTENSION_SUBMITTED_TRANSITION_INVALID")
                else:
                    if current.get("state") not in ("submit_started", "submitted"):
                        raise GateFailure("ARB_EXTENSION_UNKNOWN_TRANSITION_INVALID")
                    state["unknown"] = True
                    state["stopped"] = True
                current["state"] = typ
                if typ == "signed":
                    current["signed_tx_sha256"] = event["signed_tx_sha256"]
                    current["signed_tx_bytes"] = event["signed_tx_bytes"]
                    current["expected_tx_hash"] = event["expected_tx_hash"]
                elif typ == "submitted":
                    current["tx_hash"] = event["tx_hash"]
                if event.get("event") == "unknown":
                    current["unknown"] = True
            elif typ == "aborted":
                if rid not in state["pending"] or state["pending"][rid].get("state") in ("submit_started", "submitted", "unknown"):
                    raise GateFailure("ARB_EXTENSION_ABORT_TRANSITION_INVALID")
                reserve = state["pending"].pop(rid)
                day = str(reserve["utc_day"])
                cost = int(reserve["max_cost_wei"])
                state["daily_spent_wei"][day] -= cost
                state["cumulative_spent_wei"] -= cost
                state["stopped"] = True
            elif typ == "settled":
                if rid not in state["pending"] or state["pending"][rid].get("state") != "submitted":
                    raise GateFailure("ARB_EXTENSION_SETTLEMENT_TRANSITION_INVALID")
                reserve = state["pending"][rid]
                fee = event.get("actual_fee_wei")
                if type(fee) is not int or fee < 0 or fee > int(reserve["max_cost_wei"]):
                    raise GateFailure("ARB_EXTENSION_SETTLEMENT_FEE_INVALID")
                receipt_binding = event.get("receipt_binding")
                if (type(event.get("nonce")) is not int or event.get("nonce") != reserve.get("nonce")
                        or event.get("tx_hash") != reserve.get("tx_hash")
                        or not isinstance(receipt_binding, dict)
                        or receipt_binding.get("transaction_hash") != reserve.get("tx_hash")
                        or not re.fullmatch(r"0x[0-9a-fA-F]{64}", str(receipt_binding.get("block_hash", "")))
                        or type(receipt_binding.get("block_number")) is not int
                        or receipt_binding["block_number"] < 0
                        or type(receipt_binding.get("confirmations")) is not int
                        or receipt_binding["confirmations"] < 15
                        or receipt_binding.get("confirmations") != event.get("confirmations")
                        or not re.fullmatch(r"[0-9a-f]{64}", str(receipt_binding.get("receipt_sha256", "")))
                        or type(receipt_binding.get("status")) is not int
                        or receipt_binding.get("status") != event.get("status")
                        or receipt_binding.get("gas_used") != event.get("gas_used")
                        or receipt_binding.get("effective_gas_price_wei") != event.get("effective_gas_price_wei")
                        or type(receipt_binding.get("actual_fee_wei")) is not int
                        or receipt_binding.get("actual_fee_wei") != fee
                        or type(receipt_binding.get("gas_used")) is not int
                        or type(receipt_binding.get("effective_gas_price_wei")) is not int
                        or receipt_binding["gas_used"] <= 0
                        or receipt_binding["effective_gas_price_wei"] < 0
                        or receipt_binding["gas_used"] * receipt_binding["effective_gas_price_wei"] != fee):
                    raise GateFailure("ARB_EXTENSION_SETTLEMENT_RECEIPT_BINDING_INVALID")
                reserve = state["pending"].pop(rid)
                delta = fee - int(reserve["max_cost_wei"])
                day = str(reserve["utc_day"])
                state["daily_spent_wei"][day] += delta
                state["cumulative_spent_wei"] += delta
                state["next_nonce"] = max(state["next_nonce"], int(reserve["nonce"]) + 1)
                reverted = event.get("reverted")
                net_profit = event.get("net_profit_wei")
                status = event.get("status", 0 if reverted is True else 1)
                if (type(reverted) is not bool or type(net_profit) is not int
                        or type(status) is not int or status not in (0, 1) or (status == 0) != reverted):
                    raise GateFailure("ARB_EXTENSION_SETTLEMENT_POLICY_FIELDS_INVALID")
                _apply_rollback_settlement(state, day=day, fee=fee, reverted=reverted,
                                           net_profit_wei=net_profit, rollback_cap_wei=rollback_limit)
            elif typ == "stop":
                state["stopped"] = True
            else:
                raise GateFailure("ARB_EXTENSION_EVENT_UNKNOWN")
        if any(total > 0 and total >= rollback_limit for total in state["rollback_by_day"].values()):
            state["stopped"] = True
        if native_state.pending or native_state.unknown or native_state.stopped:
            state["stopped"] = True
        return events, state

    def append(self, event: dict[str, Any], *, lock: "WalletLock") -> dict[str, Any]:
        if not lock.held:
            raise GateFailure("ARB_EXTENSION_APPEND_REQUIRES_SHARED_WALLET_LOCK")
        events = self._read_for_append()
        if event.get("event") == "reserve" and event.get("kind") != "arb":
            raise GateFailure("R7_PROBE_OR_UNKNOWN_KIND_REJECTED")
        if event.get("event") == "submit_started":
            attempts = {row.get("attempt_id"): row.get("kind") for row in events if row.get("event") == "reserve"}
            started = sum(1 for row in events if row.get("event") == "submit_started"
                          and attempts.get(row.get("attempt_id")) == "arb")
            if started >= MAX_SUBMIT_STARTED_PER_BATCH:
                raise GateFailure("ARB_EXTENSION_SUBMIT_STARTED_CAP_REACHED")
        row = _chain_event(event, events[-1]["event_sha256"], len(events))
        data = canonical_json(row) + b"\n"
        try:
            fd = os.open(self.path, os.O_WRONLY | os.O_APPEND | getattr(os, "O_NOFOLLOW", 0))
            with os.fdopen(fd, "ab") as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
        except Exception:
            raise GateFailure("ARB_EXTENSION_APPEND_FAILED") from None
        return row

    def _read_for_append(self) -> list[dict[str, Any]]:
        _, raw = read_regular(self.path)
        if not raw.endswith(b"\n"):
            raise GateFailure("ARB_EXTENSION_TORN_OR_EMPTY")
        try:
            events = [json.loads(line) for line in raw.splitlines()]
        except Exception:
            raise GateFailure("ARB_EXTENSION_JSON_INVALID") from None
        previous: str | None = None
        for index, event in enumerate(events):
            body = {key: value for key, value in event.items() if key != "event_sha256"}
            if (not isinstance(event, dict) or event.get("schema") != EXT_SCHEMA or event.get("seq") != index
                    or event.get("previous_event_sha256") != previous
                    or event.get("event_sha256") != sha256(canonical_json(body))):
                raise GateFailure("ARB_EXTENSION_HASH_CHAIN_INVALID")
            previous = event["event_sha256"]
        if not events:
            raise GateFailure("ARB_EXTENSION_MISSING_OR_INVALID")
        return events


class WalletLock:
    def __init__(self, path: Path):
        self.path = path
        self.fd: int | None = None
        self.held = False

    def __enter__(self) -> "WalletLock":
        try:
            st = self.path.lstat()
        except Exception:
            raise GateFailure("SHARED_WALLET_LOCK_MISSING") from None
        if not stat.S_ISREG(st.st_mode) or stat.S_ISLNK(st.st_mode):
            raise GateFailure("SHARED_WALLET_LOCK_INVALID")
        try:
            self.fd = os.open(self.path, os.O_RDWR | getattr(os, "O_NOFOLLOW", 0))
            fst = os.fstat(self.fd)
            if (fst.st_dev, fst.st_ino) != (st.st_dev, st.st_ino):
                raise GateFailure("SHARED_WALLET_LOCK_INODE_CHANGED")
            fcntl.flock(self.fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except GateFailure:
            if self.fd is not None:
                os.close(self.fd)
                self.fd = None
            raise
        except Exception:
            if self.fd is not None:
                os.close(self.fd)
                self.fd = None
            raise GateFailure("SHARED_WALLET_LOCK_BUSY_OR_UNKNOWN") from None
        self.held = True
        return self

    def __exit__(self, *_: Any) -> bool:
        if self.fd is not None:
            os.close(self.fd)
        self.held = False
        return False


class JsonRpcReadOnlyAdapter:
    """Single-route JSON-RPC reader. Tests inject a transport to a 127.0.0.1 fake."""
    def __init__(self, url: str, *, post: Callable[[str, bytes, dict[str, str]], bytes] | None = None, audit_dir: Path | None = None):
        self.url = url
        self.audit_dir = audit_dir
        self.post = post
        self.calls: list[str] = []
        self._request_id = 0
        self.exchanges = []

    def call(self, method: str, params: list[Any]) -> Any:
        if method not in READ_METHODS:
            raise GateFailure("RPC_METHOD_NOT_READ_ONLY")
        self._request_id += 1
        request_id = self._request_id
        body = json.dumps({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params},
                          separators=(",", ":")).encode()
        headers = {"Content-Type": "application/json", "User-Agent": ac.R2_SENDER.USER_AGENT}
        audit_folder = None
        began = time.clock_gettime_ns(time.CLOCK_MONOTONIC)
        if self.audit_dir is not None:
            import tempfile
            audit_folder = Path(tempfile.mkdtemp(prefix="rpc-", dir=str(self.audit_dir)))
            with (audit_folder / "request.raw").open("xb") as f:
                f.write(body)
        try:
            if self.post is not None:
                response = self.post(self.url, body, headers)
            else:
                response = _single_http_post(self.url, body, headers)
        except Exception as exc:
            raise GateFailure("RPC_TRANSPORT_UNKNOWN_NO_RETRY", error_type=type(exc).__name__) from None
        ended = time.clock_gettime_ns(time.CLOCK_MONOTONIC)
        if audit_folder is not None and isinstance(response, bytes):
            with (audit_folder / "response.raw").open("xb") as f:
                f.write(response)
            import record_inputs
            record_inputs.exclusive(audit_folder / "transport.json", {
                "url_sha256": sha256(self.url.encode()), "method": method, "begin_mono_ns": began,
                "end_mono_ns": ended, "elapsed_ns": ended - began,
                "request_sha256": sha256(body), "response_sha256": sha256(response)})
        if not isinstance(response, bytes) or len(response) > 2 * 1024 * 1024:
            raise GateFailure("RPC_RESPONSE_SIZE_OR_TYPE_INVALID")
        try:
            data = json.loads(response)
        except Exception:
            raise GateFailure("RPC_JSON_INVALID") from None
        if (not isinstance(data, dict) or data.get("id") != request_id or data.get("error") is not None
                or "result" not in data):
            raise GateFailure("RPC_ID_OR_ERROR_INVALID")
        self.exchanges.append({"request_hex": body.hex(), "response_hex": response.hex(),
                               "request_sha256": sha256(body), "response_sha256": sha256(response),
                               "url_sha256": sha256(self.url.encode()), "method": method,
                               "begin_mono_ns": began, "end_mono_ns": ended,
                               "raw_directory": str(audit_folder) if audit_folder else None})
        self.calls.append(method)
        return data["result"]


def _single_http_post(url: str, body: bytes, headers: dict[str, str]) -> bytes:
    validate_read_url(url, fixture=True)
    parsed = urllib.parse.urlsplit(url)
    connection_type = http.client.HTTPSConnection if parsed.scheme == "https" else http.client.HTTPConnection
    connection = connection_type(parsed.hostname, port=parsed.port, timeout=8.0)
    try:
        target = parsed.path or "/"
        if parsed.query:
            target += "?" + parsed.query
        connection.request("POST", target, body=body, headers=headers)
        response = connection.getresponse()
        if response.status != 200:
            raise GateFailure("RPC_HTTP_STATUS_UNKNOWN_NO_RETRY")
        raw = response.read(2 * 1024 * 1024 + 1)
        if len(raw) > 2 * 1024 * 1024:
            raise GateFailure("RPC_RESPONSE_SIZE_LIMIT_EXCEEDED")
        return raw
    except GateFailure:
        raise
    except Exception:
        raise GateFailure("RPC_TRANSPORT_UNKNOWN_NO_RETRY") from None
    finally:
        connection.close()


def loopback_post(url: str, body: bytes, headers: dict[str, str]) -> bytes:
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme != "http" or parsed.hostname != "127.0.0.1" or parsed.port is None:
        raise GateFailure("TEST_TRANSPORT_REFUSES_NON_LOOPBACK")
    conn = http.client.HTTPConnection("127.0.0.1", parsed.port, timeout=8.0)
    try:
        conn.request("POST", parsed.path or "/", body=body, headers=headers)
        response = conn.getresponse()
        raw = response.read(2 * 1024 * 1024 + 1)
        if response.status != 200:
            raise GateFailure("TEST_LOOPBACK_HTTP_STATUS")
        return raw
    except GateFailure:
        raise
    except Exception as exc:
        raise GateFailure("TEST_LOOPBACK_TRANSPORT_UNKNOWN", error_type=type(exc).__name__) from None
    finally:
        conn.close()


class R2FileSigner:
    """File-reference signer; instantiate only after all gates and durable reserve."""
    def __init__(self, path: Path, *, expected_sha256: str, expected_address: str):
        fd: int | None = None
        try:
            fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
            st = os.fstat(fd)
            if (not stat.S_ISREG(st.st_mode) or stat.S_IMODE(st.st_mode) != 0o600
                    or st.st_uid != os.geteuid() or st.st_size > 256):
                raise GateFailure("SIGNER_FILE_METADATA_INVALID")
            raw = os.read(fd, 257)
            if sha256(raw) != expected_sha256:
                raise GateFailure("SIGNER_FILE_SHA_MISMATCH")
            text = raw.decode("ascii").strip()
            if not re.fullmatch(r"(?:0x)?[0-9a-fA-F]{64}", text):
                raise GateFailure("SIGNER_FILE_FORMAT_INVALID")
            from eth_account import Account
            account = Account.from_key(bytes.fromhex(text.removeprefix("0x")))
            if account.address != _strict_checksum(expected_address, "SIGNER_EXPECTED_ADDRESS_INVALID"):
                raise GateFailure("SIGNER_ADDRESS_MISMATCH")
            self._account = account
            self.address = account.address
        except GateFailure:
            raise
        except Exception:
            raise GateFailure("SIGNER_LOAD_FAILED_REDACTED") from None
        finally:
            if fd is not None:
                os.close(fd)

    def sign_transaction(self, transaction: dict[str, Any]) -> bytes:
        try:
            return bytes(self._account.sign_transaction(transaction).raw_transaction)
        except Exception:
            raise GateFailure("SIGN_FAILED_REDACTED") from None


@dataclass(frozen=True)
class RuntimeIntent:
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
    gas_evidence_path: Path
    gas_evidence_sha256: str
    tax_evidence_path: Path
    tax_evidence_sha256: str
    kind: str
    tax_state: str
    gas_includes_l1: bool
    bridge_binding: dict[str, Any]
    bridge_final_sha256: str
    bridge_min_profit_wei: int
    bridge_max_block: int
    bridge_original_sha256: str | None = None
    bridge_observed_head: int | None = None
    producer_constructed_mono_ns: int | None = None
    producer_boot_id: str | None = None
    producer_clock_basis: str | None = None
    source_record_sha256: str | None = None
    test_only_producer: bool = False
    inputs_path: Path | None = None
    inputs_sha256: str | None = None
    derivation_dir: Path | None = None
    tax_scope_context: dict[str, Any] | None = None

    @classmethod
    def load(cls, path_value: str | Path, *, expected_sha256: str | None = None) -> "RuntimeIntent":
        _, raw = read_regular(path_value, expected_sha256=expected_sha256)
        doc = _json_bytes(raw, "INTENT_JSON_INVALID")
        if not isinstance(doc, dict):
            raise GateFailure("INTENT_JSON_INVALID")
        bridge_input = doc.get("bridge_binding")
        if not isinstance(bridge_input, dict):
            raise GateFailure("INTENT_BRIDGE_BINDING_REQUIRED")
        try:
            prepared_block = doc["prepared_block"]
            proof = bind_sender_record_tightened(bridge_input, observed_head=prepared_block, now_epoch=int(time.time()),
                                                  provided_original_calldata=doc.get("calldata"))
            target = doc["to"]
            owner = doc["owner"]
            value_wei = doc["value_wei"]
            if not isinstance(target, str) or target.lower() != proof["target"].lower():
                raise GateFailure("INTENT_BRIDGE_TARGET_MISMATCH")
            if not isinstance(owner, str) or owner.lower() != proof["owner"].lower():
                raise GateFailure("INTENT_BRIDGE_OWNER_MISMATCH")
            if type(value_wei) is not int or value_wei != proof["value0"]:
                raise GateFailure("INTENT_BRIDGE_VALUE_NOT_ZERO")
            return cls(
                chain_id=doc["chain_id"], to=target, owner=owner, value_wei=value_wei,
                calldata=proof["transformed_calldata"], prepared_block=prepared_block,
                prepared_block_hash=doc["prepared_block_hash"], prepared_unix_ns=doc["prepared_unix_ns"],
                prepared_max_fee_per_gas_wei=doc["prepared_max_fee_per_gas_wei"], measured_gas=doc["measured_gas"],
                gas_evidence_path=Path(doc["gas_evidence_path"]), gas_evidence_sha256=doc["gas_evidence_sha256"],
                tax_evidence_path=Path(doc["tax_evidence_path"]), tax_evidence_sha256=doc["tax_evidence_sha256"],
                kind=doc["kind"], tax_state=doc["tax_state"], gas_includes_l1=doc["gas_includes_l1"],
                bridge_binding=bridge_input, bridge_final_sha256=proof["transformed_sha256"],
                bridge_min_profit_wei=proof["min_profit_wei"], bridge_max_block=proof["transformed_max_block"],
                bridge_original_sha256=proof["original_sha256"], bridge_observed_head=proof["observed_head"],
                producer_constructed_mono_ns=doc.get("calldata_constructed_mono_ns"),
                producer_boot_id=doc.get("producer_boot_id"), producer_clock_basis=doc.get("clock_basis"),
                source_record_sha256=doc.get("source_record_sha256"),
                test_only_producer=doc.get("test_only_producer") is True,
            )
        except GateFailure:
            raise
        except BridgeBindingError as exc:
            raise GateFailure(exc.code) from None
        except Exception:
            raise GateFailure("INTENT_FIELDS_MISSING_OR_INVALID") from None


def validate_intent(intent: RuntimeIntent, config: RuntimeConfig, *, now_epoch: int,
                    allow_fixture: bool = False) -> Any:
    if type(intent.chain_id) is not int or intent.chain_id != config.chain_id:
        raise GateFailure("INTENT_CHAIN_ID_MISMATCH")
    try:
        bridge_proof = bind_sender_record_tightened(intent.bridge_binding, observed_head=intent.prepared_block,
            now_epoch=now_epoch, provided_transformed_calldata=intent.calldata)
    except BridgeBindingError as exc:
        raise GateFailure(exc.code) from None
    if (bridge_proof["transformed_sha256"] != intent.bridge_final_sha256
            or bridge_proof["original_sha256"] != intent.bridge_original_sha256
            or bridge_proof["observed_head"] != intent.bridge_observed_head
            or bridge_proof["min_profit_wei"] != intent.bridge_min_profit_wei
            or bridge_proof["transformed_max_block"] != intent.bridge_max_block):
        raise GateFailure("INTENT_BRIDGE_PROOF_MISMATCH")
    to = _strict_checksum(intent.to, "INTENT_TO_NOT_EIP55")
    owner = _strict_checksum(intent.owner, "INTENT_FROM_NOT_EIP55")
    if to != config.contract or owner != config.owner:
        raise GateFailure("INTENT_RUNTIME_IDENTITY_MISMATCH")
    if type(intent.value_wei) is not int or intent.value_wei != 0:
        raise GateFailure("INTENT_VALUE_NOT_ZERO")
    if intent.kind != "arb" or intent.tax_state != "known_zero_tax" or (intent.inputs_path is None and intent.gas_includes_l1 is not True):
        raise GateFailure("INTENT_KIND_TAX_OR_L1_GATE_FAILED")
    if allow_fixture and not config.test_only_fixture:
        raise GateFailure("TEST_FIXTURE_CANNOT_VALIDATE_PRODUCTION_INTENT")
    if type(intent.prepared_block) is not int or intent.prepared_block < 0:
        raise GateFailure("INTENT_PREPARED_BLOCK_INVALID")
    if not re.fullmatch(r"0x[0-9a-fA-F]{64}", str(intent.prepared_block_hash)):
        raise GateFailure("INTENT_PREPARED_BLOCK_HASH_INVALID")
    if type(intent.prepared_unix_ns) is not int or type(intent.measured_gas) is not int or intent.measured_gas <= 0:
        raise GateFailure("INTENT_FRESHNESS_OR_GAS_INVALID")
    if type(intent.prepared_max_fee_per_gas_wei) is not int or intent.prepared_max_fee_per_gas_wei <= 0:
        raise GateFailure("INTENT_PREPARED_FEE_INVALID")
    plan = ac.decode_arb_calldata(intent.calldata)
    if len(plan.legs) not in (2, 3, 4) or plan.token_quote.lower() != config.required_weth.lower():
        raise GateFailure("R7_ROUTE_LENGTH_OR_QUOTE_TOKEN_INVALID")
    approved_pools = {pool.lower() for pool in config.approved_v3_pools}
    for index, leg in enumerate(plan.legs):
        if (leg.venue != 3 or leg.pool.lower() not in approved_pools or leg.pool_key
                or leg.token_in.lower() == leg.token_out.lower()):
            raise GateFailure("R7_ROUTE_VENUE_POOL_OR_HOOK_POLICY_REJECTED", leg=index)
        if index and plan.legs[index - 1].token_out.lower() != leg.token_in.lower():
            raise GateFailure("R7_ROUTE_TOKEN_CHAIN_OPEN")
    if (plan.legs[0].token_in.lower() != config.required_weth.lower()
            or plan.legs[-1].token_out.lower() != config.required_weth.lower()):
        raise GateFailure("R7_ROUTE_NOT_CLOSED_TO_REQUIRED_WETH")
    if intent.source_record_sha256 is None or not re.fullmatch(r"[0-9a-f]{64}", intent.source_record_sha256):
        raise GateFailure("INTENT_RAW_SOURCE_RECORD_HASH_REQUIRED")
    if intent.test_only_producer != allow_fixture:
        raise GateFailure("INTENT_PRODUCER_FIXTURE_MODE_MISMATCH")
    validate_producer_freshness(intent, test_fixture=allow_fixture)
    if (plan.min_profit != intent.bridge_min_profit_wei
            or plan.max_block_number != intent.bridge_max_block):
        raise GateFailure("INTENT_BRIDGE_PROTECTED_FIELDS_MISMATCH")
    if intent.inputs_path is not None:
        import record_inputs
        inputs = record_inputs.load_inputs(intent.inputs_path, config)
        if inputs["sha256"] != intent.inputs_sha256:
            raise GateFailure("INTENT_INPUT_MANIFEST_CHANGED")
        import tax_scope
        record_inputs.qualify_route(inputs, plan, config, scope_context=intent.tax_scope_context,
                                   expected_context=tax_scope.from_intent(intent, config))
    elif not allow_fixture:
        raise GateFailure("PRODUCTION_INTENT_MUST_BE_RECORD_DERIVED")
    else:
        gas_path, gas_raw = read_regular(intent.gas_evidence_path, expected_sha256=intent.gas_evidence_sha256)
        tax_path, tax_raw = read_regular(intent.tax_evidence_path, expected_sha256=intent.tax_evidence_sha256)
        gas = _json_bytes(gas_raw, "GAS_EVIDENCE_INVALID")
        tax = _json_bytes(tax_raw, "TAX_EVIDENCE_INVALID")
        route = [{"venue": leg.venue, "pool": leg.pool, "token_in": leg.token_in, "token_out": leg.token_out}
                 for leg in plan.legs]
        expected_tokens = sorted({plan.token_quote, *[leg.token_in for leg in plan.legs], *[leg.token_out for leg in plan.legs]})
        if (gas.get("measured_gas") != intent.measured_gas or gas.get("l1_included") is not True
                or gas.get("calldata_sha256") != intent.bridge_original_sha256
                or gas.get("route_sha256") != sha256(canonical_json(route))
                or tax.get("state") != "known_zero_tax" or tax.get("covered_tokens") != expected_tokens):
            raise GateFailure("INTENT_GAS_OR_TAX_SOURCE_BINDING_INVALID")
    if plan.max_block_number != intent.prepared_block + 1:
        raise GateFailure("INTENT_MAX_BLOCK_NOT_N_PLUS_ONE")
    if plan.deadline <= now_epoch or plan.deadline > now_epoch + MAX_DEADLINE_SECONDS:
        raise GateFailure("INTENT_DEADLINE_OUT_OF_BOUNDS")
    return plan


def _rpc_int(value: Any, code: str) -> int:
    if not isinstance(value, str) or not re.fullmatch(r"0x[0-9a-fA-F]+", value):
        raise GateFailure(code)
    return int(value, 16)


@dataclass(frozen=True)
class Snapshot:
    latest_nonce: int
    pending_nonce: int
    balance_wei: int
    block_number: int
    block_hash: str
    base_fee_wei: int


def require_native_accounting_ready(state: LedgerState) -> None:
    """Fail closed on unresolved state returned by the frozen native loader."""
    if type(state.next_nonce) is not int or state.next_nonce < 0:
        raise GateFailure("NATIVE_LEDGER_NONCE_STATE_INVALID")
    if state.pending or state.unknown or state.stopped:
        raise GateFailure("NATIVE_LEDGER_PENDING_UNKNOWN_OR_STOPPED")


def require_native_nonce_match(native_state: LedgerState, ledger_state: dict[str, Any],
                               latest_nonce: int, pending_nonce: int) -> None:
    """Bind latest/pending to the unchanged native anchor and verified extension replay."""
    require_native_accounting_ready(native_state)
    if type(latest_nonce) is not int or latest_nonce < 0 or type(pending_nonce) is not int or pending_nonce < 0:
        raise GateFailure("CHAIN_NONCE_OBSERVATION_INVALID")
    if latest_nonce != pending_nonce:
        raise GateFailure("CHAIN_NONCE_LATEST_PENDING_MISMATCH")
    if (ledger_state.get("source_ledger_sha256") != native_state.source_sha256
            or ledger_state.get("native_state") is not native_state
            or ledger_state.get("_verified_progress_sha256") != _verified_extension_progress_sha256(ledger_state)):
        raise GateFailure("ARB_EXTENSION_NATIVE_ANCHOR_OR_PROGRESS_INVALID")
    if ledger_state.get("pending") or ledger_state.get("unknown") or ledger_state.get("stopped"):
        raise GateFailure("ARB_LEDGER_PENDING_UNKNOWN_OR_STOPPED")
    expected_nonce = ledger_state.get("next_nonce")
    used_nonces = ledger_state.get("used_nonces")
    if type(expected_nonce) is not int or expected_nonce < 0 or not isinstance(used_nonces, (list, tuple, set)):
        raise GateFailure("ARB_LEDGER_NONCE_STATE_INVALID")
    if latest_nonce != expected_nonce or latest_nonce in native_state.used_nonces or latest_nonce in used_nonces:
        raise GateFailure("NONCE_CHAIN_LEDGER_OR_ATTEMPT_MISMATCH")


def read_snapshot(rpc: JsonRpcReadOnlyAdapter, config: RuntimeConfig, intent: RuntimeIntent,
                  ledger_state: dict[str, Any], native_state: LedgerState, *, now_unix_ns: int) -> Snapshot:
    validate_producer_freshness(intent, test_fixture=config.test_only_fixture)
    if _rpc_int(rpc.call("eth_chainId", []), "RPC_CHAIN_ID_INVALID") != config.chain_id:
        raise GateFailure("RPC_CHAIN_ID_MISMATCH")
    latest_nonce = _rpc_int(rpc.call("eth_getTransactionCount", [config.owner, "latest"]), "NONCE_LATEST_INVALID")
    pending_nonce = _rpc_int(rpc.call("eth_getTransactionCount", [config.owner, "pending"]), "NONCE_PENDING_INVALID")
    balance = _rpc_int(rpc.call("eth_getBalance", [config.owner, "latest"]), "BALANCE_INVALID")
    latest = rpc.call("eth_getBlockByNumber", ["latest", False])
    if not isinstance(latest, dict):
        raise GateFailure("LATEST_BLOCK_INVALID")
    block_num = _rpc_int(latest.get("number"), "LATEST_BLOCK_NUMBER_INVALID")
    block_hash = latest.get("hash")
    base_fee = _rpc_int(latest.get("baseFeePerGas"), "LATEST_BASE_FEE_INVALID")
    if not isinstance(block_hash, str) or not re.fullmatch(r"0x[0-9a-fA-F]{64}", block_hash):
        raise GateFailure("LATEST_BLOCK_HASH_INVALID")
    gap = block_num - intent.prepared_block
    if gap < 0 or gap > MAX_PRE_SIGN_BLOCK_GAP:
        raise GateFailure("SIGNING_BLOCK_GAP_EXCEEDED")
    prepared = rpc.call("eth_getBlockByNumber", [hex(intent.prepared_block), False])
    if not isinstance(prepared, dict) or str(prepared.get("hash", "")).lower() != intent.prepared_block_hash.lower():
        raise GateFailure("PREPARED_BLOCK_NOT_CANONICAL")
    canonical_latest = rpc.call("eth_getBlockByNumber", [hex(block_num), False])
    if not isinstance(canonical_latest, dict) or str(canonical_latest.get("hash", "")).lower() != block_hash.lower():
        raise GateFailure("LATEST_BLOCK_CANONICAL_HASH_CHANGED")
    code = rpc.call("eth_getCode", [config.contract, hex(block_num)])
    if not isinstance(code, str) or not re.fullmatch(r"0x(?:[0-9a-fA-F]{2})*", code):
        raise GateFailure("CONTRACT_CODE_INVALID")
    if sha256(bytes.fromhex(code[2:])) != config.runtime_sha256:
        raise GateFailure("CONTRACT_RUNTIME_SHA_MISMATCH")
    owner_selector = "0x" + keccak(text="owner()")[:4].hex()
    owner_word = rpc.call("eth_call", [{"to": config.contract, "data": owner_selector}, hex(block_num)])
    if not isinstance(owner_word, str) or not re.fullmatch(r"0x[0-9a-fA-F]{64}", owner_word):
        raise GateFailure("CONTRACT_OWNER_CALL_INVALID")
    owner_value = int(owner_word, 16)
    if owner_value >> 160:
        raise GateFailure("CONTRACT_OWNER_PADDING_INVALID")
    observed_owner = to_checksum_address("0x" + owner_value.to_bytes(32, "big")[-20:].hex())
    if observed_owner != config.owner:
        raise GateFailure("CONTRACT_OWNER_IDENTITY_MISMATCH")
    if getattr(intent, "inputs_path", None) is not None:
        import tax_scope
        tax_scope.refresh(rpc, config, intent)
    final_head = rpc.call("eth_getBlockByNumber", ["latest", False])
    if (not isinstance(final_head, dict) or _rpc_int(final_head.get("number"), "FINAL_HEAD_NUMBER_INVALID") != block_num
            or str(final_head.get("hash", "")).lower() != block_hash.lower()
            or _rpc_int(final_head.get("baseFeePerGas"), "FINAL_HEAD_BASE_FEE_INVALID") != base_fee):
        raise GateFailure("SIGNING_HEAD_CHANGED_DURING_PREFLIGHT")
    validate_producer_freshness(intent, test_fixture=config.test_only_fixture)
    require_native_nonce_match(native_state, ledger_state, latest_nonce, pending_nonce)
    if ledger_state["pending"] or ledger_state["unknown"] or ledger_state["stopped"]:
        raise GateFailure("HISTORIC_PENDING_UNKNOWN_OR_STOPPED")
    return Snapshot(latest_nonce, pending_nonce, balance, block_num, block_hash, base_fee)


def check_stop_sentinels(paths: tuple[Path, ...]) -> None:
    found = False
    for path in paths:
        try:
            path.lstat()
            found = True
        except FileNotFoundError:
            continue
        except Exception:
            raise GateFailure("STOP_STATUS_UNKNOWN") from None
    if found:
        raise GateFailure("STOP_SENTINEL_PRESENT")


def budget_ceiling(*, kind: str, day_cap_wei: int | None = None, day_spent_wei: int,
                   cumulative_spent_wei: int, balance_wei: int, worst_case_cost_wei: int,
                   pending_cost_today_wei: int = 0, pending_cost_cumulative_wei: int = 0,
                   rollback_today_wei: int = 0, rollback_cap_wei: int | None = None) -> dict[str, int]:
    # Caps are fixed by the T566 authorization and never derived from a price source.
    if kind != "arb":
        raise GateFailure("ATTEMPT_KIND_INVALID")
    one_attempt = ARB_SINGLE_CAP_WEI
    day_paid_and_reserved = day_spent_wei + pending_cost_today_wei
    cumulative_paid_and_reserved = cumulative_spent_wei + pending_cost_cumulative_wei
    day_limit = DAY_CAP_WEI
    day_remaining = day_limit - day_paid_and_reserved
    cumulative_remaining = ENVELOPE_CAP_WEI - cumulative_paid_and_reserved
    floor_remaining = balance_wei - FLOOR_WEI
    rollback_limit = approved_rollback_cap_wei(rollback_cap_wei)
    if rollback_today_wei > 0 and rollback_today_wei >= rollback_limit:
        raise GateFailure("ROLLBACK_APPROVED_CAP_REACHED")
    effective = min(one_attempt, day_remaining, cumulative_remaining, floor_remaining)
    if worst_case_cost_wei > effective or effective < 0:
        raise GateFailure("NATIVE_WEI_BUDGET_CAP_EXCEEDED", cost=worst_case_cost_wei, cap=max(0, effective),
                          day_remaining=max(0, day_remaining), cumulative_remaining=max(0, cumulative_remaining),
                          floor_remaining=max(0, floor_remaining), single_cap=one_attempt)
    return {"effective_cap_wei": effective, "day_limit_wei": day_limit, "day_remaining_wei": day_remaining,
            "cumulative_remaining_wei": cumulative_remaining, "floor_remaining_wei": floor_remaining,
            "day_paid_and_reserved_wei": day_paid_and_reserved,
            "cumulative_paid_and_reserved_wei": cumulative_paid_and_reserved,
            "cost_wei": worst_case_cost_wei, "single_cap_wei": one_attempt}


def _state_pending_costs(state: dict[str, Any], day: str) -> tuple[int, int]:
    today = 0
    total = 0
    for item in state["pending"].values():
        amount = int(item["max_cost_wei"])
        total += amount
        if item.get("utc_day") == day:
            today += amount
    return today, total


def _parse_utc_now() -> tuple[str, int]:
    now = datetime.now(timezone.utc)
    return now.strftime("%Y-%m-%dT%H:%M:%SZ"), int(now.timestamp())


def _check_window(now_utc: str) -> None:
    try:
        parsed = datetime.strptime(now_utc, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        canonical = parsed.strftime("%Y-%m-%dT%H:%M:%SZ")
    except Exception:
        raise GateFailure("R2_AUTH_CLOCK_INVALID") from None
    if canonical != now_utc or not AUTH_START_UTC <= canonical <= AUTH_END_UTC:
        raise GateFailure("R2_AUTH_WINDOW_CLOSED")
    if canonical >= BATCH_STOP_UTC:
        raise GateFailure("R7_BATCH_CUTOFF_REACHED")


def _linux_boot_id() -> str:
    if not sys.platform.startswith("linux"):
        raise GateFailure("PRODUCER_CLOCK_REQUIRES_LINUX")
    try:
        value = Path("/proc/sys/kernel/random/boot_id").read_text(encoding="ascii").strip().lower()
    except Exception:
        raise GateFailure("CURRENT_BOOT_ID_UNKNOWN") from None
    if not re.fullmatch(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", value):
        raise GateFailure("CURRENT_BOOT_ID_INVALID")
    return value


def validate_producer_freshness(intent: "RuntimeIntent", *, test_fixture: bool,
                                now_monotonic_ns: int | None = None,
                                current_boot_id: str | None = None) -> int:
    stamp = intent.producer_constructed_mono_ns
    producer_boot = intent.producer_boot_id
    basis = intent.producer_clock_basis
    if type(stamp) is not int or stamp <= 0 or not isinstance(producer_boot, str) or not producer_boot:
        raise GateFailure("PRODUCER_MONOTONIC_FIELDS_REQUIRED")
    if test_fixture:
        if basis != "T566_TEST:CLOCK_MONOTONIC" or producer_boot != "T566-TEST-BOOT":
            raise GateFailure("LAB_OR_UNKNOWN_PRODUCER_CLOCK_REJECTED")
        observed_boot = current_boot_id or "T566-TEST-BOOT"
    else:
        if basis != "linux:CLOCK_MONOTONIC":
            raise GateFailure("PRODUCER_CLOCK_BASIS_NOT_LIVE")
        observed_boot = current_boot_id or _linux_boot_id()
    if producer_boot != observed_boot:
        raise GateFailure("PRODUCER_BOOT_ID_MISMATCH")
    observed_ns = now_monotonic_ns
    if observed_ns is None:
        try:
            observed_ns = time.clock_gettime_ns(time.CLOCK_MONOTONIC)
        except Exception:
            raise GateFailure("RECEIVER_MONOTONIC_CLOCK_UNAVAILABLE") from None
    if type(observed_ns) is not int:
        raise GateFailure("RECEIVER_MONOTONIC_CLOCK_INVALID")
    age = observed_ns - stamp
    if age < 0 or age > MAX_PRE_SIGN_AGE_NS:
        raise GateFailure("PRODUCER_RECORD_STALE_OR_FUTURE")
    return age


def _validate_approval_matches_ledger(bundle: EvidenceBundle, legacy_state: LedgerState,
                                      config: RuntimeConfig) -> None:
    doc = bundle.documents["arb_ledger_extension_approval"]
    if doc.get("source_native_ledger_sha256") != legacy_state.source_sha256:
        raise GateFailure("ARB_EXTENSION_APPROVAL_STALE_FOR_NATIVE_LEDGER")
    _, attempts_raw = read_regular(config.attempt_history_path)
    if doc.get("source_attempt_history_sha256") != sha256(attempts_raw):
        raise GateFailure("ARB_EXTENSION_APPROVAL_STALE_FOR_ATTEMPT_HISTORY")


def _verify_extension(config: RuntimeConfig, bundle: EvidenceBundle) -> tuple[LedgerState, dict[str, Any], ArbExtensionLedger]:
    _, native_state, attempts = verify_native_ledger(config.native_ledger_path, expected_owner=config.owner,
                                                     attempt_history_path=config.attempt_history_path)
    _validate_approval_matches_ledger(bundle, native_state, config)
    extension = ArbExtensionLedger(config.extension_ledger_path)
    events, state = extension.load(config=config, native_state=native_state, attempts=attempts,
                                   rollback_cap_wei=approved_rollback_cap_wei(bundle.rollback_cap_wei))
    if events[0].get("schema_approval_sha256") != bundle.document_hashes["arb_ledger_extension_approval"]:
        raise GateFailure("ARB_EXTENSION_SCHEMA_APPROVAL_HASH_MISMATCH")
    state["source_ledger_sha256"] = native_state.source_sha256
    state["native_state"] = native_state
    state["_verified_progress_sha256"] = _verified_extension_progress_sha256(state)
    return native_state, state, extension


def _validate_stop_after(snapshot: Snapshot, config: RuntimeConfig) -> None:
    check_stop_sentinels(config.stop_sentinels)


def wait_canonical_receipt(rpc: JsonRpcReadOnlyAdapter, tx_hash: str, *, timeout_s: float = 60.0,
                           receipt_timeout_s: float = 15.0, max_reads: int = 60,
                           sleeper: Callable[[float], None] = time.sleep) -> dict[str, Any]:
    started = time.monotonic()
    receipt_deadline = started + receipt_timeout_s
    overall_deadline = started + timeout_s
    reads = 0
    receipt = None
    while time.monotonic() < receipt_deadline and reads < max_reads:
        receipt = rpc.call("eth_getTransactionReceipt", [tx_hash])
        reads += 1
        if receipt is not None:
            break
        sleeper(min(0.3, max(0, receipt_deadline - time.monotonic())))
    if not isinstance(receipt, dict):
        raise GateFailure("RECEIPT_NULL_BOUNDED_UNKNOWN_NO_RETRY")
    if reads + 3 > max_reads:
        raise GateFailure("RECEIPT_READ_BUDGET_EXHAUSTED")
    while time.monotonic() < overall_deadline and reads + 3 <= max_reads:
        tx = rpc.call("eth_getTransactionByHash", [tx_hash]); reads += 1
        block = rpc.call("eth_getBlockByNumber", [receipt.get("blockNumber"), False]); reads += 1
        head = _rpc_int(rpc.call("eth_blockNumber", []), "CONFIRMATION_HEAD_INVALID"); reads += 1
        receipt_number = _rpc_int(receipt.get("blockNumber"), "RECEIPT_BLOCK_INVALID")
        receipt_hash = receipt.get("blockHash")
        if (not isinstance(block, dict) or not isinstance(receipt_hash, str)
                or str(block.get("hash", "")).lower() != receipt_hash.lower()):
            raise GateFailure("RECEIPT_REORG_OR_NONCANONICAL")
        confirmations = head - receipt_number + 1
        if confirmations >= 15:
            return {"receipt": receipt, "tx": tx, "receipt_block": block,
                    "confirmations": confirmations, "head_number": head, "reads": reads}
        sleeper(min(0.3, max(0, overall_deadline - time.monotonic())))
    raise GateFailure("CANONICAL_15_CONFIRMATIONS_UNKNOWN_NO_RETRY")


def verify_receipt(closeout: dict[str, Any], *, tx_hash: str, config: RuntimeConfig,
                   intent: RuntimeIntent, nonce: int, gas_limit: int,
                   max_fee_per_gas_wei: int, reserved_cost_wei: int,
                   confirmations: int) -> dict[str, Any]:
    receipt, tx, block = closeout["receipt"], closeout["tx"], closeout["receipt_block"]
    if not isinstance(tx, dict) or not isinstance(receipt, dict) or confirmations < 15:
        raise GateFailure("RECEIPT_OR_TX_MISSING_OR_UNCONFIRMED")
    if (str(receipt.get("transactionHash", "")).lower() != tx_hash.lower()
            or str(tx.get("hash", "")).lower() != tx_hash.lower()
            or str(tx.get("blockHash", "")).lower() != str(receipt.get("blockHash", "")).lower()
            or str(block.get("hash", "")).lower() != str(receipt.get("blockHash", "")).lower()):
        raise GateFailure("RECEIPT_HASH_BINDING_INVALID")
    if (rpc_address(tx.get("from"), "RECEIPT_FROM_NOT_20_BYTE_HEX") != config.owner
            or rpc_address(tx.get("to"), "RECEIPT_TO_NOT_20_BYTE_HEX") != config.contract
            or _rpc_int(tx.get("nonce"), "RECEIPT_NONCE_INVALID") != nonce
            or _rpc_int(tx.get("value"), "RECEIPT_VALUE_INVALID") != 0
            or _rpc_int(tx.get("chainId"), "RECEIPT_CHAIN_ID_INVALID") != config.chain_id
            or _rpc_int(tx.get("gas"), "RECEIPT_GAS_LIMIT_INVALID") != gas_limit
            or _rpc_int(tx.get("maxFeePerGas"), "RECEIPT_MAX_FEE_INVALID") != max_fee_per_gas_wei
            or _rpc_int(tx.get("maxPriorityFeePerGas"), "RECEIPT_PRIORITY_FEE_INVALID") != 0
            or str(tx.get("input", "")).lower() != intent.calldata.lower()):
        raise GateFailure("CANONICAL_TRANSACTION_IDENTITY_MISMATCH")
    status = _rpc_int(receipt.get("status"), "RECEIPT_STATUS_INVALID")
    if status not in (0, 1):
        raise GateFailure("RECEIPT_STATUS_INVALID")
    gas_used = _rpc_int(receipt.get("gasUsed"), "RECEIPT_GAS_USED_INVALID")
    gas_price = _rpc_int(receipt.get("effectiveGasPrice"), "RECEIPT_GAS_PRICE_INVALID")
    actual_fee = gas_used * gas_price
    if (gas_used <= 0 or gas_used > gas_limit or gas_price > max_fee_per_gas_wei
            or actual_fee > reserved_cost_wei):
        raise GateFailure("RECEIPT_FEE_ABOVE_RESERVATION")
    profit = 0
    if status == 1:
        topic = "0x" + keccak(text="ArbExecutedN(uint256,uint256,uint256)").hex()
        events = [row for row in receipt.get("logs", [])
                  if isinstance(row, dict) and str(row.get("address", "")).lower() == config.contract.lower()
                  and row.get("topics") == [topic]]
        if len(events) != 1:
            raise GateFailure("ARB_RECEIPT_EVENT_COUNT_INVALID")
        data = events[0].get("data")
        if not isinstance(data, str) or not re.fullmatch(r"0x[0-9a-fA-F]{192}", data):
            raise GateFailure("ARB_RECEIPT_EVENT_DATA_INVALID")
        words = [int(data[2 + 64 * i:2 + 64 * (i + 1)], 16) for i in range(3)]
        plan = ac.decode_arb_calldata(intent.calldata)
        if words[0] != len(plan.legs) or words[1] != plan.amount_in or words[2] < plan.min_profit:
            raise GateFailure("ARB_RECEIPT_PLAN_OR_MIN_PROFIT_MISMATCH")
        profit = words[2]
    return {"actual_fee_wei": actual_fee, "gas_used": gas_used, "effective_gas_price_wei": gas_price,
            "actual_profit_wei": profit, "net_profit_wei": profit - actual_fee,
            "reverted": status == 0, "status": status,
            "receipt_binding": {
                "transaction_hash": tx_hash,
                "block_hash": str(receipt.get("blockHash", "")).lower(),
                "block_number": _rpc_int(receipt.get("blockNumber"), "RECEIPT_BLOCK_INVALID"),
                "receipt_sha256": sha256(canonical_json(receipt)),
                "status": status,
                "gas_used": gas_used,
                "effective_gas_price_wei": gas_price,
                "actual_fee_wei": actual_fee,
                "confirmations": confirmations,
            }}


def estimate_final_shape(rpc, config, intent, snapshot, fee):
    # Legacy synthetic component fixtures remain available for the original 99 tests.
    # Production and every complete record CLI always require the derived path.
    if intent.inputs_path is None:
        if config.test_only_fixture:
            return intent
        raise GateFailure("FINAL_SHAPE_ESTIMATE_REQUIRED")
    import record_inputs
    import tempfile
    begin = time.clock_gettime_ns(time.CLOCK_MONOTONIC)
    validate_producer_freshness(intent, test_fixture=config.test_only_fixture)
    shape = {"from": config.owner, "to": config.contract, "value": "0x0", "data": intent.calldata,
             "nonce": hex(snapshot.latest_nonce), "chainId": hex(config.chain_id), "type": "0x2",
             "maxFeePerGas": hex(fee), "maxPriorityFeePerGas": "0x0"}
    params = [shape, hex(snapshot.block_number)]
    result = rpc.call("eth_estimateGas", params)
    exchange = rpc.exchanges[-1]
    request = json.loads(bytes.fromhex(exchange["request_hex"]))
    response = json.loads(bytes.fromhex(exchange["response_hex"]))
    if (request.get("method") != "eth_estimateGas" or request.get("params") != params
            or response.get("result") != result):
        raise GateFailure("ESTIMATE_REQUEST_FINAL_SHAPE_MISMATCH")
    measured = _rpc_int(result, "ESTIMATE_GAS_INVALID")
    if measured <= 0:
        raise GateFailure("ESTIMATE_GAS_INVALID")
    folder = Path(tempfile.mkdtemp(prefix="estimate-", dir=str(intent.derivation_dir)))
    evidence = {"schema": "t579-final-shape-estimate/v1", "test_only_fixture": config.test_only_fixture,
        "source": "synthetic-127" if config.test_only_fixture else READ_URL_LITERAL,
        "source_record_sha256": intent.source_record_sha256, "input_manifest_sha256": intent.inputs_sha256,
        "block_number": snapshot.block_number, "block_hash": snapshot.block_hash,
        "shape": shape, "shape_sha256": sha256(canonical_json(shape)),
        "final_calldata_sha256": intent.bridge_final_sha256, "original_calldata_sha256": intent.bridge_original_sha256,
        "measured_gas": measured, "gas_limit": ac.gas_limit_with_margin(measured),
        "l1_included": True, "l1_basis": "reviewed_rh_estimateGas_policy", "exchange": exchange,
        "begin_mono_ns": begin, "end_mono_ns": time.clock_gettime_ns(time.CLOCK_MONOTONIC)}
    digest = record_inputs.exclusive(folder / "estimate.json", evidence)
    import tax_scope
    tax_scope.refresh(rpc, config, intent)
    tax_scope.verify_transaction(config, intent, nonce=snapshot.latest_nonce,
                                 gas_limit=ac.gas_limit_with_margin(measured), fee=fee)
    final = rpc.call("eth_getBlockByNumber", ["latest", False])
    if (not isinstance(final, dict) or final.get("hash", "").lower() != snapshot.block_hash.lower()
            or _rpc_int(final.get("number"), "ESTIMATE_FINAL_HEAD_INVALID") != snapshot.block_number
            or _rpc_int(final.get("baseFeePerGas"), "ESTIMATE_FINAL_BASE_FEE_INVALID") != snapshot.base_fee_wei):
        raise GateFailure("ESTIMATE_HEAD_CHANGED")
    validate_producer_freshness(intent, test_fixture=config.test_only_fixture)
    return replace(intent, measured_gas=measured, gas_includes_l1=True,
                   gas_evidence_path=folder / "estimate.json", gas_evidence_sha256=digest)


def verify_live_input_bindings(config, bundle, intent):
    import record_inputs
    reviewed = verify_final_level1_binding(config.final_level1_record_path,
                                           expected_candidate_sha256=candidate_digest())
    inputs = record_inputs.load_inputs(intent.inputs_path, config)
    if inputs["sha256"] != intent.inputs_sha256:
        raise GateFailure("LIVE_INPUT_MANIFEST_CHANGED")
    required = {str(config.path): config.config_sha256,
                str(bundle.manifest_path): bundle.manifest_sha256,
                str(inputs["path"]): inputs["sha256"],
                str(inputs["qualification_path"]): inputs["qualification_sha256"]}
    for path, doc, digest in inputs["loaded"].values():
        required[str(path)] = digest
        for ref in doc.get("source_files", []):
            p, _, sha = record_inputs.reference(path.parent, ref); required[str(p)] = sha
    qpath = inputs["qualification_path"]
    q = inputs["qualification"]
    for group in [q, *q.get("tokens", [])]:
        for path, _, digest in record_inputs.source_files(qpath, group):
            required[str(path)] = digest
    path, gas, _ = inputs["loaded"]["gas"]
    path, _, digest = record_inputs.reference(path.parent,
        {"path": gas["gas_bound_review_path"], "sha256": gas["gas_bound_review_sha256"]})
    required[str(path)] = digest
    import tax_scope
    required.update(tax_scope.closure(inputs))
    hosts = {item["path"]: item["sha256"] for item in reviewed["host_files"]}
    if any(hosts.get(path) != digest for path, digest in required.items()):
        raise GateFailure("FINAL_LEVEL1_INPUT_CLOSURE_NOT_PINNED")


def verify_estimated_signing_shape(intent, config, *, nonce, gas_limit, fee):
    if intent.inputs_path is None:
        if config.test_only_fixture:
            return
        raise GateFailure("FINAL_SHAPE_ESTIMATE_REQUIRED")
    import record_inputs, tax_scope
    inputs = record_inputs.load_inputs(intent.inputs_path, config)
    if inputs["sha256"] != intent.inputs_sha256:
        raise GateFailure("INTENT_INPUT_MANIFEST_CHANGED")
    record_inputs.qualify_route(inputs, ac.decode_arb_calldata(intent.calldata), config,
        scope_context=intent.tax_scope_context, expected_context=tax_scope.from_intent(intent, config))
    tax_scope.verify_transaction(config, intent, nonce=nonce, gas_limit=gas_limit, fee=fee)
    _, raw = read_regular(intent.gas_evidence_path, expected_sha256=intent.gas_evidence_sha256)
    doc = _json_bytes(raw, "FINAL_ESTIMATE_EVIDENCE_INVALID")
    shape = {"from": config.owner, "to": config.contract, "value": "0x0", "data": intent.calldata,
             "nonce": hex(nonce), "chainId": hex(config.chain_id), "type": "0x2",
             "maxFeePerGas": hex(fee), "maxPriorityFeePerGas": "0x0"}
    exchange = doc.get("exchange", {})
    try:
        req_raw = bytes.fromhex(exchange["request_hex"])
        resp_raw = bytes.fromhex(exchange["response_hex"])
        req, resp = json.loads(req_raw), json.loads(resp_raw)
    except Exception:
        raise GateFailure("FINAL_ESTIMATE_RAW_INVALID") from None
    if (doc.get("schema") != "t579-final-shape-estimate/v1"
            or doc.get("test_only_fixture") != config.test_only_fixture
            or doc.get("source") != ("synthetic-127" if config.test_only_fixture else READ_URL_LITERAL)
            or doc.get("input_manifest_sha256") != intent.inputs_sha256
            or doc.get("source_record_sha256") != intent.source_record_sha256
            or doc.get("shape") != shape or doc.get("shape_sha256") != sha256(canonical_json(shape))
            or doc.get("final_calldata_sha256") != intent.bridge_final_sha256
            or doc.get("original_calldata_sha256") != intent.bridge_original_sha256
            or doc.get("block_number") != intent.prepared_block
            or doc.get("block_hash", "").lower() != intent.prepared_block_hash.lower()
            or doc.get("measured_gas") != intent.measured_gas or doc.get("l1_included") is not True
            or doc.get("gas_limit") != gas_limit or gas_limit != ac.gas_limit_with_margin(intent.measured_gas)
            or exchange.get("request_sha256") != sha256(req_raw)
            or exchange.get("response_sha256") != sha256(resp_raw)
            or exchange.get("url_sha256") != sha256(config.rpc_url.encode())
            or req.get("method") != "eth_estimateGas" or req.get("params") != [shape, hex(intent.prepared_block)]
            or resp.get("id") != req.get("id") or resp.get("error") is not None
            or _rpc_int(resp.get("result"), "FINAL_ESTIMATE_RESULT_INVALID") != intent.measured_gas):
        raise GateFailure("FINAL_ESTIMATE_SIGNING_SHAPE_MISMATCH")


class ArbCoordinator:
    """One sender state machine used by readonly checks and injected/live transports."""
    def __init__(self, config: RuntimeConfig, rpc: JsonRpcReadOnlyAdapter, bundle: EvidenceBundle):
        self.config = config
        self.rpc = rpc
        self.bundle = bundle
        self.ledger = ArbExtensionLedger(config.extension_ledger_path)

    def _refresh_authority(self, now_utc: str, *, allow_fixture: bool) -> None:
        current_config = load_config(self.config.path)
        if current_config.config_sha256 != self.config.config_sha256:
            raise GateFailure("RUNTIME_CONFIG_CHANGED_AFTER_LOAD")
        current_bundle = load_evidence_bundle(self.bundle.manifest_path, current_config, now_utc=now_utc,
                                              allow_fixture=allow_fixture)
        if (current_bundle.manifest_sha256 != self.bundle.manifest_sha256
                or current_bundle.document_hashes != self.bundle.document_hashes
                or current_bundle.candidate_sha256 != self.bundle.candidate_sha256):
            raise GateFailure("EVIDENCE_PACKAGE_CHANGED_AFTER_LOAD")
        current_paths = (current_config.extension_ledger_path, current_config.wallet_lock_path)
        effective_paths = (self.config.extension_ledger_path, self.config.wallet_lock_path)
        readonly_paths = (current_config.readonly_extension_ledger_path, current_config.readonly_wallet_lock_path)
        if effective_paths not in (current_paths, readonly_paths):
            raise GateFailure("RUNTIME_STATE_PATHS_NOT_REVIEWED")
        self.config = replace(current_config, extension_ledger_path=effective_paths[0], wallet_lock_path=effective_paths[1])
        self.bundle = current_bundle
        self.ledger = ArbExtensionLedger(self.config.extension_ledger_path)

    def _ledger_state(self) -> tuple[LedgerState, dict[str, Any]]:
        native, state, _ = _verify_extension(self.config, self.bundle)
        return native, state

    def readonly_preflight(self, intent: RuntimeIntent, *, now_utc: str, now_epoch: int,
                           now_unix_ns: int) -> dict[str, Any]:
        if not self.config.test_only_fixture:
            now_utc, now_epoch = _parse_utc_now()
        self._refresh_authority(now_utc, allow_fixture=self.config.test_only_fixture)
        _check_window(now_utc)
        _, readonly_native_state, _ = verify_native_ledger(
            self.config.native_ledger_path, expected_owner=self.config.owner,
            attempt_history_path=self.config.attempt_history_path)
        require_native_accounting_ready(readonly_native_state)
        _validate_approval_matches_ledger(self.bundle, readonly_native_state, self.config)
        plan = validate_intent(intent, self.config, now_epoch=int(time.time()),
                               allow_fixture=self.config.test_only_fixture)
        native, state = self._ledger_state()
        require_native_accounting_ready(native)
        if state["pending"] or state["unknown"] or state["stopped"]:
            raise GateFailure("LEDGER_PENDING_UNKNOWN_OR_STOPPED")
        if state["submit_started_counts"].get("arb", 0) >= MAX_SUBMIT_STARTED_PER_BATCH:
            raise GateFailure("SUBMIT_STARTED_BATCH_CAP_REACHED")
        if intent.source_record_sha256 in state["processed_record_sha256"]:
            raise GateFailure("SOURCE_RECORD_ALREADY_RESERVED")
        _validate_stop_after_placeholder(self.config)
        snapshot = read_snapshot(self.rpc, self.config, intent, state, native, now_unix_ns=now_unix_ns)
        fee = ac.effective_fee_cap(intent.prepared_max_fee_per_gas_wei, snapshot.base_fee_wei)
        intent = estimate_final_shape(self.rpc, self.config, intent, snapshot, fee)
        required_profit = ac.required_min_profit(intent.measured_gas, fee)
        if plan.min_profit < required_profit:
            raise GateFailure("MIN_PROFIT_BELOW_SIGN_TIME_FEE_FLOOR")
        gas_limit = ac.gas_limit_with_margin(intent.measured_gas)
        worst_case = gas_limit * fee
        day = now_utc[:10]
        pending_today, pending_total = _state_pending_costs(state, day)
        paid_today = state["daily_spent_wei"].get(day, 0) - pending_today
        paid_cumulative = state["cumulative_spent_wei"] - pending_total
        budget = budget_ceiling(kind=intent.kind, day_cap_wei=self.bundle.day_cap_wei,
                                day_spent_wei=paid_today, cumulative_spent_wei=paid_cumulative,
                                balance_wei=snapshot.balance_wei,
                                worst_case_cost_wei=worst_case, pending_cost_today_wei=pending_today,
                                pending_cost_cumulative_wei=pending_total,
                                rollback_today_wei=state["rollback_by_day"].get(day, 0),
                                rollback_cap_wei=self.bundle.rollback_cap_wei)
        unsigned = build_signing_dict(chain_id=self.config.chain_id, from_address=self.config.owner,
            nonce=snapshot.latest_nonce, to_address=self.config.contract, value_wei=0, calldata=intent.calldata,
            gas_limit=gas_limit, max_fee_per_gas_wei=fee, priority_fee_per_gas_wei=0)
        verify_estimated_signing_shape(intent, self.config, nonce=snapshot.latest_nonce,
                                       gas_limit=gas_limit, fee=fee)
        age = validate_producer_freshness(intent, test_fixture=self.config.test_only_fixture)
        return {"tax_scope_context_sha256": sha256(canonical_json(intent.tax_scope_context)) if intent.tax_scope_context else None,
                "unsigned_transaction_shape": unsigned, "unsigned_transaction_shape_sha256": sha256(canonical_json(unsigned)),
                "gas_evidence_path": str(intent.gas_evidence_path), "gas_evidence_sha256": intent.gas_evidence_sha256,
                "producer_to_final_gate_ns": age, "measured_gas": intent.measured_gas,
                "final_calldata_sha256": intent.bridge_final_sha256,
                "original_calldata_sha256": intent.bridge_original_sha256, "stage": "pre_sign_readonly", "readiness": "NOT_READY_PENDING_FINAL_LEVEL1_BINDING",
                "signer_read": False, "production_lock_acquired": False,
                "final_level1_review_verified": False,
                "rpc_calls": len(self.rpc.calls), "nonce": snapshot.latest_nonce,
                "fee_cap_wei": fee, "required_min_profit_wei": required_profit,
                "worst_case_cost_wei": worst_case, "budget": budget,
                "candidate_sha256": self.bundle.candidate_sha256, "native_ledger_sha256": native.source_sha256}

    def send_once(self, intent: RuntimeIntent, *, now_utc: str, now_epoch: int, now_unix_ns: int,
                  allow_fixture: bool = False, submit_post: Callable[[str, bytes, dict[str, str]], bytes] | None = None,
                  signer_factory: Callable[[], R2FileSigner] | None = None,
                  sleeper: Callable[[float], None] = time.sleep) -> dict[str, Any]:
        if not allow_fixture:
            declared = load_config(self.config.path)
            if (self.config.extension_ledger_path != declared.extension_ledger_path
                    or self.config.wallet_lock_path != declared.wallet_lock_path):
                raise GateFailure("READONLY_STATE_CANNOT_SEND")
        if self.config.test_only_fixture and not allow_fixture:
            raise GateFailure("TEST_FIXTURE_CANNOT_AUTHORIZE_LIVE")
        if allow_fixture and (not self.config.test_only_fixture
                              or urllib.parse.urlsplit(self.config.rpc_url).hostname != "127.0.0.1"):
            raise GateFailure("TEST_FIXTURE_CANNOT_USE_NON_LOOPBACK_OR_PRODUCTION_CONFIG")
        if not allow_fixture:
            now_utc, now_epoch = _parse_utc_now()
            verify_final_level1_binding(self.config.final_level1_record_path,
                                        expected_candidate_sha256=candidate_digest())
        self._refresh_authority(now_utc, allow_fixture=allow_fixture)
        if self.bundle.documents["user_batch_authorization"].get("scope") != "T566_R7_BATCH":
            raise GateFailure("R7_USER_AUTHORIZATION_BINDING_REQUIRED")
        if intent.source_record_sha256 is None or not re.fullmatch(r"[0-9a-f]{64}", intent.source_record_sha256):
            raise GateFailure("INTENT_RAW_SOURCE_RECORD_HASH_REQUIRED")
        _check_window(now_utc)
        _, prelock_native_state, _ = verify_native_ledger(
            self.config.native_ledger_path, expected_owner=self.config.owner,
            attempt_history_path=self.config.attempt_history_path)
        # Keep the existing single fresh latest/pending snapshot under the shared lock.
        # This prelock gate validates frozen local state and intentionally adds no RPC.
        require_native_accounting_ready(prelock_native_state)
        plan = validate_intent(intent, self.config, now_epoch=int(time.time()), allow_fixture=allow_fixture)
        check_stop_sentinels(self.config.stop_sentinels)
        with WalletLock(self.config.wallet_lock_path) as lock:
            # Re-read every bound evidence source while holding the same shared
            # wallet lock used through receipt settlement.
            self._refresh_authority(now_utc, allow_fixture=allow_fixture)
            if not allow_fixture:
                verify_final_level1_binding(self.config.final_level1_record_path,
                                            expected_candidate_sha256=candidate_digest())
            if not allow_fixture:
                verify_live_input_bindings(self.config, self.bundle, intent)
            # Recheck all sender-owned inputs under the shared wallet lock.
            plan = validate_intent(intent, self.config, now_epoch=int(time.time()), allow_fixture=allow_fixture)
            native, state = self._ledger_state()
            require_native_accounting_ready(native)
            if state["pending"] or state["unknown"] or state["stopped"]:
                raise GateFailure("LEDGER_PENDING_UNKNOWN_OR_STOPPED")
            check_stop_sentinels(self.config.stop_sentinels)
            snapshot = read_snapshot(self.rpc, self.config, intent, state, native, now_unix_ns=now_unix_ns)
            fee = ac.effective_fee_cap(intent.prepared_max_fee_per_gas_wei, snapshot.base_fee_wei)
            intent = estimate_final_shape(self.rpc, self.config, intent, snapshot, fee)
            required_profit = ac.required_min_profit(intent.measured_gas, fee)
            if plan.min_profit < required_profit:
                raise GateFailure("MIN_PROFIT_BELOW_SIGN_TIME_FEE_FLOOR")
            gas_limit = ac.gas_limit_with_margin(intent.measured_gas)
            worst_case = gas_limit * fee
            day = now_utc[:10]
            pending_today, pending_total = _state_pending_costs(state, day)
            paid_today = state["daily_spent_wei"].get(day, 0) - pending_today
            paid_cumulative = state["cumulative_spent_wei"] - pending_total
            budget = budget_ceiling(kind=intent.kind, day_cap_wei=self.bundle.day_cap_wei,
                                    day_spent_wei=paid_today, cumulative_spent_wei=paid_cumulative,
                                    balance_wei=snapshot.balance_wei, worst_case_cost_wei=worst_case,
                                    pending_cost_today_wei=pending_today, pending_cost_cumulative_wei=pending_total,
                                    rollback_today_wei=state["rollback_by_day"].get(day, 0),
                                    rollback_cap_wei=self.bundle.rollback_cap_wei)
            if snapshot.latest_nonce in state["used_nonces"]:
                raise GateFailure("DUPLICATE_NONCE_ATTEMPT")
            if state["submit_started_counts"].get("arb", 0) >= MAX_SUBMIT_STARTED_PER_BATCH:
                raise GateFailure("SUBMIT_STARTED_BATCH_CAP_REACHED")
            if intent.source_record_sha256 in state["processed_record_sha256"]:
                raise GateFailure("SOURCE_RECORD_ALREADY_RESERVED")
            attempt_id = f"t434-{intent.kind}-{time.time_ns()}-{len(state['events'])}"
            reservation = {"event": "reserve", "attempt_id": attempt_id, "kind": intent.kind,
                           "nonce": snapshot.latest_nonce, "max_cost_wei": worst_case,
                           "utc_day": day, "registered_unix_ns": time.time_ns(), "state": "reserved",
                           "source_record_sha256": intent.source_record_sha256}
            self.ledger.append(reservation, lock=lock)
            try:
                check_stop_sentinels(self.config.stop_sentinels)
                validate_producer_freshness(intent, test_fixture=allow_fixture)
                signer = signer_factory() if signer_factory else R2FileSigner(
                    self.config.signer_path, expected_sha256=self.config.signer_sha256,
                    expected_address=self.config.owner)
                if _strict_checksum(signer.address, "SIGNER_ADDRESS_NOT_EIP55") != self.config.owner:
                    raise GateFailure("SIGNER_ADDRESS_MISMATCH")
                transaction = build_signing_dict(
                    chain_id=self.config.chain_id, from_address=self.config.owner,
                    nonce=snapshot.latest_nonce, to_address=self.config.contract, value_wei=0,
                    calldata=intent.calldata, gas_limit=gas_limit,
                    max_fee_per_gas_wei=fee, priority_fee_per_gas_wei=0,
                )
                verify_estimated_signing_shape(intent, self.config, nonce=snapshot.latest_nonce,
                                               gas_limit=gas_limit, fee=fee)
                validate_producer_freshness(intent, test_fixture=allow_fixture)
                raw_tx = signer.sign_transaction(transaction)
                if not isinstance(raw_tx, bytes) or not raw_tx:
                    raise GateFailure("SIGNED_TRANSACTION_BYTES_INVALID")
                expected_tx_hash = "0x" + keccak(raw_tx).hex()
                self.ledger.append({"event": "signed", "attempt_id": attempt_id,
                                    "nonce": snapshot.latest_nonce, "expected_tx_hash": expected_tx_hash,
                                    "signed_tx_sha256": sha256(raw_tx), "signed_tx_bytes": len(raw_tx)}, lock=lock)
                check_stop_sentinels(self.config.stop_sentinels)
                validate_producer_freshness(intent, test_fixture=allow_fixture)
            except Exception as exc:
                self.ledger.append({"event": "aborted", "attempt_id": attempt_id,
                                    "error_type": type(exc).__name__}, lock=lock)
                if isinstance(exc, GateFailure):
                    raise
                raise GateFailure("PRE_SUBMIT_SIGN_OR_GATE_FAILURE_REDACTED", error_type=type(exc).__name__) from None
            self.ledger.append({"event": "submit_started", "attempt_id": attempt_id,
                                "nonce": snapshot.latest_nonce, "expected_tx_hash": expected_tx_hash,
                                "started_unix_ns": time.time_ns()}, lock=lock)
            actual_post = submit_post or (lambda url, body, headers: official_submit_post(ac.R2_SENDER, url, body, headers))
            submitter = R2Submitter(ac.R2_SENDER, post=actual_post)
            try:
                tx_hash = submitter.submit_once(raw_tx)
                if (not isinstance(tx_hash, str) or not re.fullmatch(r"0x[0-9a-fA-F]{64}", tx_hash)
                        or tx_hash.lower() != "0x" + keccak(raw_tx).hex()):
                    raise GateFailure("SUBMIT_HASH_BINDING_UNKNOWN")
            except Exception as exc:
                self.ledger.append({"event": "unknown", "attempt_id": attempt_id,
                                    "error_type": type(exc).__name__}, lock=lock)
                self.ledger.append({"event": "stop", "reason": "SUBMIT_UNKNOWN", "attempt_id": attempt_id}, lock=lock)
                raise GateFailure("SUBMIT_UNKNOWN_NO_RETRY") from None
            self.ledger.append({"event": "submitted", "attempt_id": attempt_id, "nonce": snapshot.latest_nonce,
                                "signed_tx_sha256": sha256(raw_tx), "tx_hash": tx_hash,
                                "accepted_unix_ns": time.time_ns()}, lock=lock)
            try:
                closeout = wait_canonical_receipt(self.rpc, tx_hash, sleeper=sleeper)
                settlement = verify_receipt(closeout, tx_hash=tx_hash, config=self.config, intent=intent,
                                            nonce=snapshot.latest_nonce, gas_limit=gas_limit,
                                            max_fee_per_gas_wei=fee, reserved_cost_wei=worst_case,
                                            confirmations=closeout["confirmations"])
                nonce_after = _rpc_int(self.rpc.call("eth_getTransactionCount", [self.config.owner, "latest"]),
                                       "CLOSEOUT_NONCE_INVALID")
                balance_after = _rpc_int(self.rpc.call("eth_getBalance", [self.config.owner, "latest"]),
                                         "CLOSEOUT_BALANCE_INVALID")
                if nonce_after != snapshot.latest_nonce + 1 or snapshot.balance_wei - balance_after != settlement["actual_fee_wei"]:
                    raise GateFailure("CLOSEOUT_NONCE_OR_BALANCE_DELTA_MISMATCH")
            except Exception as exc:
                self.ledger.append({"event": "unknown", "attempt_id": attempt_id,
                                    "error_type": type(exc).__name__}, lock=lock)
                self.ledger.append({"event": "stop", "reason": "CLOSEOUT_UNKNOWN", "attempt_id": attempt_id}, lock=lock)
                raise GateFailure("CLOSEOUT_UNKNOWN_NO_RETRY") from None
            self.ledger.append({"event": "settled", "attempt_id": attempt_id,
                                "nonce": snapshot.latest_nonce, "tx_hash": tx_hash,
                                "actual_fee_wei": settlement["actual_fee_wei"],
                                "gas_used": settlement["gas_used"],
                                "effective_gas_price_wei": settlement["effective_gas_price_wei"],
                                "actual_profit_wei": settlement["actual_profit_wei"],
                                "net_profit_wei": settlement["net_profit_wei"],
                                "status": settlement["status"],
                                "reverted": settlement["reverted"],
                                "confirmations": closeout["confirmations"],
                                "receipt_binding": settlement["receipt_binding"],
                                "balance_delta_wei": snapshot.balance_wei - balance_after}, lock=lock)
            if settlement["status"] == 1 and settlement["net_profit_wei"] <= 0:
                self.ledger.append({"event": "stop", "reason": "STATUS_1_NET_PROFIT_NONPOSITIVE",
                                    "attempt_id": attempt_id}, lock=lock)
                raise GateFailure("NET_LOSS_OR_REVERT_PERMANENT_STOP")
            if settlement["status"] == 0:
                policy_state = {"rollback_by_day": dict(state["rollback_by_day"]),
                                "consecutive_reverts": state["consecutive_reverts"], "stopped": False}
                _apply_rollback_settlement(policy_state, day=day, fee=settlement["actual_fee_wei"],
                    reverted=True, net_profit_wei=settlement["net_profit_wei"],
                    rollback_cap_wei=approved_rollback_cap_wei(self.bundle.rollback_cap_wei))
                if policy_state["stopped"]:
                    self.ledger.append({"event": "stop", "reason": "ROLLBACK_CAP_OR_TEN_CONSECUTIVE",
                                        "attempt_id": attempt_id}, lock=lock)
                    raise GateFailure("ROLLBACK_LIMIT_REACHED_PERMANENT_STOP")
                return {"status": "settled_rollback", "tx_hash": tx_hash, "attempt_id": attempt_id,
                        "submit_calls": submitter.calls, "confirmations": closeout["confirmations"],
                        "settlement": settlement, "budget": budget,
                        "consecutive_reverts": policy_state["consecutive_reverts"],
                        "rollback_today_wei": policy_state["rollback_by_day"].get(day, 0)}
            return {"status": "settled", "tx_hash": tx_hash, "attempt_id": attempt_id,
                    "submit_calls": submitter.calls, "confirmations": closeout["confirmations"],
                    "settlement": settlement, "budget": budget}


def _validate_stop_after_placeholder(config: RuntimeConfig) -> None:
    check_stop_sentinels(config.stop_sentinels)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=("readonly", "live"), default="readonly")
    parser.add_argument("--config", type=Path)
    parser.add_argument("--intent", type=Path)
    parser.add_argument("--evidence-manifest", type=Path)
    parser.add_argument("--test-only-fixture", action="store_true")
    args = parser.parse_args()
    if args.mode == "live" and args.test_only_fixture:
        print(json.dumps({"status": "BLOCKED", "code": "TEST_FIXTURE_CANNOT_AUTHORIZE_LIVE"}, sort_keys=True))
        return 2
    if not args.config or not args.intent or not args.evidence_manifest:
        print(json.dumps({"mode": args.mode, "status": "INPUTS_REQUIRED", "signer_read": False,
                          "production_lock_acquired": False}, sort_keys=True))
        return 0
    try:
        now_utc, now_epoch = _parse_utc_now()
        config = load_config(args.config)
        if args.test_only_fixture and (not config.test_only_fixture or args.mode != "readonly"):
            raise GateFailure("TEST_FIXTURE_FLAG_OR_CONFIG_INVALID")
        bundle = load_evidence_bundle(args.evidence_manifest, config, now_utc=now_utc,
                                      allow_fixture=args.test_only_fixture)
        intent = RuntimeIntent.load(args.intent)
        rpc = JsonRpcReadOnlyAdapter(config.rpc_url, post=loopback_post if args.test_only_fixture else None)
        coordinator = ArbCoordinator(config, rpc, bundle)
        if args.mode == "readonly":
            result = coordinator.readonly_preflight(intent, now_utc=now_utc, now_epoch=now_epoch,
                                                    now_unix_ns=time.time_ns())
            print(json.dumps({"mode": "readonly", "status": "READY_READONLY", **result}, sort_keys=True))
            return 0
        result = coordinator.send_once(intent, now_utc=now_utc, now_epoch=now_epoch,
                                       now_unix_ns=time.time_ns())
        print(json.dumps({"mode": "live", "status": "SETTLED", **result}, sort_keys=True))
        return 0
    except GateFailure as exc:
        print(json.dumps({"mode": args.mode, "status": "BLOCKED", "code": exc.code,
                          "signer_read": False if args.mode == "readonly" else None}, sort_keys=True))
        return 2
    except Exception as exc:
        print(json.dumps({"mode": args.mode, "status": "BLOCKED", "code": "UNEXPECTED_REDACTED",
                          "error_type": type(exc).__name__}, sort_keys=True))
        return 2

