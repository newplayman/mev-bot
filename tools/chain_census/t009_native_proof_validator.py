#!/usr/bin/env python3
"""Fail-closed validator for block-pinned Robinhood WETH proof evidence.

The expected runtime identities below are Ethereum Keccak-256 hashes of the
saved ``eth_getCode`` originals in
``ops/t2/census/T009_uniswapx_weth_sources/primary_proxy_implementation_capture.json``
(capture SHA256: 2b140ed3cd150652fa186b1c6a0a1703d6081374c4a828354880b515c668e9ef). Lengths are diagnostic
only. The helper never performs RPC and does not treat test fixtures as proof.
PyCryptodome is the fast path; a local pure-Python Ethereum Keccak-f[1600]
implementation is used only when that backend is unavailable.
"""

import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

try:
    from Crypto.Hash import keccak as _keccak
except ImportError:  # use local Ethereum-Keccak implementation, never NIST SHA3
    _keccak = None

try:
    from tools.chain_census.keccak256_fallback import keccak256 as _python_keccak256
except ImportError:  # direct package-relative import
    try:
        from .keccak256_fallback import keccak256 as _python_keccak256
    except ImportError:
        _python_keccak256 = None

EXPECTED_CHAIN_ID = 4663
EXPECTED_PROXY_ADDRESS = "0x0bd7d308f8e1639fab988df18a8011f41eacad73"
EXPECTED_IMPL_ADDRESS = "0xc6b81b429797e0f555440b70cd99e032d7ae947e"
EIP1967_IMPL_SLOT = "0x360894a13ba1a3210667c828492db98dca3e2076cc3735a920a3ca505d382bbc"
EXPECTED_PROXY_CODEHASH = "0x5706be52f64875fee65a2cec0d80e47a23d8793cbe85d214b48445e2d05f5353"
EXPECTED_IMPL_CODEHASH = "0xbe1295f37be34ffe03ad779bda0ef278907e1856b51a3be2f35ee541d75d4650"
EXPECTED_PROXY_BYTECODE_CHARS = 4406
EXPECTED_IMPL_BYTECODE_CHARS = 13924
EXPECTED_DECIMALS = 18
EXPECTED_SYMBOL = "WETH"
EXPECTED_NAME = "Wrapped Ether"
_VALIDATION_AUTHORITY = object()
SELECTORS = {
    "name": "0x06fdde03",
    "symbol": "0x95d89b41",
    "decimals": "0x313ce567",
    "totalSupply": "0x18160ddd",
}


def normalize_addr(value: Optional[str]) -> Optional[str]:
    if not isinstance(value, str) or not value.strip():
        return None
    value = value.strip().lower()
    return value if value.startswith("0x") else "0x" + value


def _valid_hash(value: Any) -> bool:
    return isinstance(value, str) and bool(re.fullmatch(r"0x[0-9a-fA-F]{64}", value))


def _keccak_hex(code: Any) -> Optional[str]:
    if not isinstance(code, str) or not re.fullmatch(r"0x(?:[0-9a-fA-F]{2})*", code):
        return None
    raw = bytes.fromhex(code[2:])
    if _keccak is not None:
        digest = _keccak.new(digest_bits=256)
        digest.update(raw)
        return "0x" + digest.hexdigest()
    if _python_keccak256 is not None:
        return "0x" + _python_keccak256(raw).hex()
    return None


def keccak_backend_name() -> str:
    if _keccak is not None:
        return "pycryptodome_crypto_hash_keccak"
    if _python_keccak256 is not None:
        return "python_keccak_f1600_fallback"
    return "unavailable"


def _decode_abi_string(value: Any) -> Optional[str]:
    if not isinstance(value, str) or not re.fullmatch(r"0x[0-9a-fA-F]{128,}", value):
        return None
    try:
        raw = bytes.fromhex(value[2:])
        offset = int.from_bytes(raw[:32], "big")
        if offset + 32 > len(raw):
            return None
        size = int.from_bytes(raw[offset:offset + 32], "big")
        if offset + 32 + size > len(raw):
            return None
        return raw[offset + 32:offset + 32 + size].decode("utf-8")
    except (ValueError, UnicodeDecodeError):
        return None


@dataclass
class CanonicalProofEvidenceInput:
    """Evidence is a set of paired raw JSON-RPC request/response records.

    Record schema: method, address (optional), params, block_hash (the EIP-1898
    hash used by the request), result, request_id, response_id, test_only.
    Convenience fields retained for compatibility are deliberately ignored as
    proof unless their exact values are present in these records.
    """
    chain_id: int = EXPECTED_CHAIN_ID
    canonical_block_hash: str = ""
    canonical_block_number: Optional[int] = None
    raw_rpc_records: List[Dict[str, Any]] = field(default_factory=list)
    proxy_address: str = EXPECTED_PROXY_ADDRESS
    raw_proxy_code: Optional[str] = None
    raw_impl_code: Optional[str] = None
    raw_eip1967_slot_value: Optional[str] = None
    raw_native_balance_wei: Optional[int] = None
    raw_total_supply_wei: Optional[int] = None
    raw_token_name: Optional[str] = None
    raw_token_symbol: Optional[str] = None
    raw_token_decimals: Optional[int] = None
    source_contract_name: Optional[str] = None
    source_compilation_runtime_equivalence: str = "UNKNOWN"
    is_test_monkeypatch: bool = False


@dataclass(frozen=True)
class ProofValidationReport:
    chain_id_evaluated: int
    chain_id_valid: bool
    chain_id_diff: int
    single_canonical_block_adherence: bool
    block_hash_evaluated: str
    no_test_monkeypatch_adherence: bool
    proxy_address_evaluated: str
    proxy_address_valid: bool
    proxy_code_length_chars: int
    proxy_code_valid: bool
    impl_address_extracted: Optional[str]
    impl_address_valid: bool
    impl_code_length_chars: int
    impl_code_valid: bool
    token_identity_valid: bool
    wrapper_identity_valid: bool
    decimals_evaluated: Optional[int]
    decimals_valid: bool
    solvency_status: str
    native_balance_wei: Optional[int]
    total_supply_wei: Optional[int]
    balance_minus_supply_wei: Optional[int]
    source_compilation_status: str
    sample_degeneracy_status: str
    typed_verdict: str
    assembled_verdict_narrative: str
    verdict_metrics: Dict[str, Any] = field(default_factory=dict)
    _validation_authority: Any = field(default=None, repr=False, compare=False, init=False)


def is_current_wrapper_identity_proof(report: Any, block_hash: str) -> bool:
    """Check a report produced by this validator for the exact queried hash."""
    return bool(
        isinstance(report, ProofValidationReport)
        and report._validation_authority is _VALIDATION_AUTHORITY
        and report.wrapper_identity_valid is True
        and report.block_hash_evaluated.lower() == str(block_hash).lower()
    )


def _record_index(records: List[Dict[str, Any]], method: str, address: Optional[str], selector: Optional[str], block_hash: str) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    matches = []
    for record in records:
        if not isinstance(record, dict) or record.get("method") != method:
            continue
        if normalize_addr(record.get("address")) != normalize_addr(address):
            continue
        params = record.get("params")
        if not isinstance(params, list):
            continue
        if selector is not None:
            if len(params) < 2 or not isinstance(params[0], dict) or str(params[0].get("data", "")).lower() != selector:
                continue
        matches.append(record)
    if len(matches) != 1:
        return None, f"RPC_RECORD_COUNT_{method}_{normalize_addr(address)}_{selector or ''}={len(matches)}"
    record = matches[0]
    request = record.get("request")
    response = record.get("response")
    if not isinstance(request, dict) or not isinstance(response, dict):
        return None, "RAW_RPC_REQUEST_RESPONSE_PAIR_MISSING"
    if request.get("jsonrpc") != "2.0" or response.get("jsonrpc") != "2.0":
        return None, "RAW_RPC_JSONRPC_VERSION_INVALID"
    if request.get("method") != method or request.get("params") != record.get("params"):
        return None, "RAW_RPC_REQUEST_BINDING_MISMATCH"
    if request.get("id") is None or request.get("id") != response.get("id"):
        return None, "RPC_REQUEST_RESPONSE_ID_MISMATCH"
    if "result" not in response or "error" in response or response.get("result") != record.get("result"):
        return None, "RAW_RPC_RESPONSE_RESULT_BINDING_MISMATCH"
    params = record["params"]
    if method in ("eth_getCode", "eth_getBalance", "eth_getStorageAt", "eth_call"):
        tag_idx = 2 if method == "eth_getStorageAt" else 1
        if len(params) <= tag_idx or not isinstance(params[tag_idx], dict):
            return None, f"RPC_EIP1898_TAG_MISSING_{method}"
        tag = params[tag_idx]
        if tag != {"blockHash": block_hash, "requireCanonical": True}:
            return None, f"RPC_EIP1898_TAG_MISMATCH_{method}"
        if record.get("block_hash", "").lower() != block_hash:
            return None, f"RPC_RECORD_BLOCK_HASH_MISMATCH_{method}"
    if method == "eth_getCode" and (len(params) != 2 or normalize_addr(params[0]) != normalize_addr(address)):
        return None, "RPC_GETCODE_PARAMS_MISMATCH"
    if method == "eth_getBalance" and (len(params) != 2 or normalize_addr(params[0]) != normalize_addr(address)):
        return None, "RPC_GETBALANCE_PARAMS_MISMATCH"
    if method == "eth_getStorageAt" and (len(params) != 3 or normalize_addr(params[0]) != normalize_addr(address) or str(params[1]).lower() != EIP1967_IMPL_SLOT):
        return None, "RPC_STORAGE_PARAMS_MISMATCH"
    if method == "eth_call" and (len(params) != 2 or normalize_addr(params[0].get("to")) != normalize_addr(address)):
        return None, "RPC_ETH_CALL_PARAMS_MISMATCH"
    return record, None


class T009NativeProofValidator:
    """Offline proof checker; absence or malformed evidence always yields Unknown."""

    @staticmethod
    def validate_proof(evidence: CanonicalProofEvidenceInput) -> ProofValidationReport:
        chain_diff = int(evidence.chain_id) - EXPECTED_CHAIN_ID
        chain_valid = chain_diff == 0
        block_hash = evidence.canonical_block_hash.lower()
        valid_block_hash = _valid_hash(block_hash)
        records = evidence.raw_rpc_records if isinstance(evidence.raw_rpc_records, list) else []
        reasons: List[str] = []
        test_flag = bool(evidence.is_test_monkeypatch) or any(isinstance(r, dict) and r.get("test_only") is True for r in records)

        def get(method: str, address: Optional[str], selector: Optional[str] = None) -> Optional[Dict[str, Any]]:
            if not valid_block_hash:
                reasons.append("CANONICAL_BLOCK_HASH_INVALID")
                return None
            record, error = _record_index(records, method, address, selector, block_hash)
            if error:
                reasons.append(error)
                return None
            return record

        chain_records = [r for r in records if isinstance(r, dict) and r.get("method") == "eth_chainId"]
        chain_rpc_valid = (len(chain_records) == 1 and chain_records[0].get("params") == []
                           and chain_records[0].get("result") == hex(EXPECTED_CHAIN_ID)
                           and isinstance(chain_records[0].get("request"), dict)
                           and isinstance(chain_records[0].get("response"), dict)
                           and chain_records[0]["request"].get("jsonrpc") == "2.0"
                           and chain_records[0]["request"].get("method") == "eth_chainId"
                           and chain_records[0]["request"].get("params") == []
                           and chain_records[0]["request"].get("id") == chain_records[0]["response"].get("id")
                           and chain_records[0]["response"].get("result") == chain_records[0].get("result"))
        if not chain_rpc_valid:
            reasons.append("CHAIN_ID_RAW_RPC_UNBOUND_OR_INVALID")

        head_records = [r for r in records if isinstance(r, dict) and r.get("method") == "eth_getBlockByNumber"]
        head_valid = (len(head_records) == 1 and head_records[0].get("params") == ["latest", False]
                      and isinstance(head_records[0].get("result"), dict)
                      and str(head_records[0]["result"].get("hash", "")).lower() == block_hash
                      and isinstance(head_records[0].get("request"), dict)
                      and isinstance(head_records[0].get("response"), dict)
                      and head_records[0]["request"].get("jsonrpc") == "2.0"
                      and head_records[0]["request"].get("method") == "eth_getBlockByNumber"
                      and head_records[0]["request"].get("params") == ["latest", False]
                      and head_records[0]["request"].get("id") == head_records[0]["response"].get("id")
                      and head_records[0]["response"].get("result") == head_records[0].get("result"))
        if not head_valid:
            reasons.append("CURRENT_HEAD_RAW_RPC_UNBOUND_OR_MISMATCH")

        proxy_rec = get("eth_getCode", EXPECTED_PROXY_ADDRESS)
        impl_rec = get("eth_getCode", EXPECTED_IMPL_ADDRESS)
        slot_rec = get("eth_getStorageAt", EXPECTED_PROXY_ADDRESS)
        balance_rec = get("eth_getBalance", EXPECTED_PROXY_ADDRESS)
        name_rec = get("eth_call", EXPECTED_PROXY_ADDRESS, SELECTORS["name"])
        symbol_rec = get("eth_call", EXPECTED_PROXY_ADDRESS, SELECTORS["symbol"])
        decimals_rec = get("eth_call", EXPECTED_PROXY_ADDRESS, SELECTORS["decimals"])
        supply_rec = get("eth_call", EXPECTED_PROXY_ADDRESS, SELECTORS["totalSupply"])

        proxy_code = proxy_rec.get("result") if proxy_rec else None
        impl_code = impl_rec.get("result") if impl_rec else None
        slot_value = slot_rec.get("result") if slot_rec else None
        proxy_len = len(proxy_code) if isinstance(proxy_code, str) else 0
        impl_len = len(impl_code) if isinstance(impl_code, str) else 0
        proxy_hash = _keccak_hex(proxy_code)
        impl_hash = _keccak_hex(impl_code)
        proxy_valid = proxy_hash == EXPECTED_PROXY_CODEHASH
        impl_code_valid = impl_hash == EXPECTED_IMPL_CODEHASH
        if not proxy_valid:
            cause = "BACKEND_UNAVAILABLE" if proxy_hash is None and keccak_backend_name() == "unavailable" else "UNKNOWN_OR_MISMATCH"
            reasons.append(f"PROXY_CODEHASH_{cause}(actual={proxy_hash},backend={keccak_backend_name()})")
        if not impl_code_valid:
            cause = "BACKEND_UNAVAILABLE" if impl_hash is None and keccak_backend_name() == "unavailable" else "UNKNOWN_OR_MISMATCH"
            reasons.append(f"IMPL_CODEHASH_{cause}(actual={impl_hash},backend={keccak_backend_name()})")

        impl_extracted = None
        if isinstance(slot_value, str) and re.fullmatch(r"0x[0-9a-fA-F]{64}", slot_value):
            impl_extracted = "0x" + slot_value[-40:].lower()
        impl_addr_valid = impl_extracted == EXPECTED_IMPL_ADDRESS and impl_code_valid
        if not impl_addr_valid:
            reasons.append(f"IMPL_SLOT_IDENTITY_UNKNOWN_OR_MISMATCH(actual={impl_extracted})")

        name = _decode_abi_string(name_rec.get("result")) if name_rec else None
        symbol = _decode_abi_string(symbol_rec.get("result")) if symbol_rec else None
        try:
            decimals = int(decimals_rec["result"], 16) if decimals_rec and isinstance(decimals_rec.get("result"), str) else None
        except ValueError:
            decimals = None
        try:
            balance = int(balance_rec["result"], 16) if balance_rec and isinstance(balance_rec.get("result"), str) else None
            supply = int(supply_rec["result"], 16) if supply_rec and isinstance(supply_rec.get("result"), str) else None
        except ValueError:
            balance, supply = None, None
        token_valid = name == EXPECTED_NAME and symbol == EXPECTED_SYMBOL and decimals == EXPECTED_DECIMALS
        if not token_valid:
            reasons.append(f"TOKEN_IDENTITY_UNKNOWN_OR_MISMATCH(name={name},symbol={symbol},decimals={decimals})")
        delta = balance - supply if balance is not None and supply is not None else None
        solvency = ("SOLVENT_EXACT_EQUAL" if delta == 0 else "SOLVENT_FORCED_ETH_SURPLUS" if delta is not None and delta > 0 else "INSOLVENT_DEFICIT" if delta is not None else "SOLVENCY_UNKNOWN_DATA_MISSING")
        if delta is None:
            reasons.append("SOLVENCY_RAW_RPC_UNKNOWN")
        elif delta < 0:
            reasons.append(f"INSOLVENT_DEFICIT(balance={balance},supply={supply},delta={delta})")

        proxy_address_valid = normalize_addr(evidence.proxy_address) == EXPECTED_PROXY_ADDRESS
        if not proxy_address_valid:
            reasons.append("PROXY_ADDRESS_MISMATCH")
        if not chain_valid or not chain_rpc_valid:
            reasons.append(f"CHAIN_ID_INVALID(actual={evidence.chain_id},diff={chain_diff})")
        if test_flag:
            reasons.append("TEST_ONLY_OR_MONKEYPATCH_EVIDENCE_REJECTED")

        identity_records = [proxy_rec, impl_rec, slot_rec, name_rec, symbol_rec, decimals_rec]
        identity_records_complete = all(record is not None for record in identity_records)
        required_records = identity_records + [balance_rec, supply_rec]
        evidence_complete = all(record is not None for record in required_records) and chain_rpc_valid
        if not valid_block_hash:
            reasons.append("CANONICAL_BLOCK_HASH_INVALID")
        wrapper_identity_valid = (proxy_valid and impl_addr_valid and token_valid and proxy_address_valid
                                  and chain_valid and chain_rpc_valid and head_valid and identity_records_complete
                                  and valid_block_hash and not test_flag)
        complete_identity = wrapper_identity_valid
        if evidence_complete and complete_identity and delta is not None and delta >= 0 and not test_flag and valid_block_hash:
            verdict = "PROOF_VERIFIED_CANONICAL"
        elif delta is not None and delta < 0 or not chain_valid or test_flag:
            verdict = "PROOF_REJECTED_FATAL"
        else:
            verdict = "PROOF_UNKNOWN_GAPS_PENDING"

        src_status = evidence.source_compilation_runtime_equivalence or "UNKNOWN"
        degeneracy_reasons = []
        if not proxy_valid:
            degeneracy_reasons.append("PROXY_CODE_IDENTITY_MISSING")
        if not impl_code_valid:
            degeneracy_reasons.append("IMPL_CODE_IDENTITY_MISSING")
        if delta is None:
            degeneracy_reasons.append("SOLVENCY_DATA_MISSING")
        degeneracy = "DEGENERATE" if degeneracy_reasons else "SAMPLE_COMPLETE"
        narrative = "; ".join([
            f"verdict={verdict}", f"chain_id={evidence.chain_id}(diff={chain_diff},raw_bound={chain_rpc_valid})",
            f"block_hash={block_hash}(valid={valid_block_hash},rpc_records={len(records)})",
            f"proxy_codehash_match={proxy_valid}(actual={proxy_hash},expected={EXPECTED_PROXY_CODEHASH})",
            f"impl_codehash_match={impl_code_valid}(actual={impl_hash},expected={EXPECTED_IMPL_CODEHASH})",
            f"impl_slot_match={impl_addr_valid}(actual={impl_extracted})", f"token_identity={token_valid}",
            f"wrapper_identity_current={wrapper_identity_valid}",
            f"solvency={solvency}(delta_wei={delta})", f"source_equivalence={src_status}",
            f"degeneracy={degeneracy}[{','.join(degeneracy_reasons)}]", f"reasons=[{';'.join(dict.fromkeys(reasons))}]",
        ])
        report = ProofValidationReport(
            chain_id_evaluated=evidence.chain_id, chain_id_valid=chain_valid and chain_rpc_valid,
            chain_id_diff=chain_diff, single_canonical_block_adherence=valid_block_hash and evidence_complete and head_valid,
            block_hash_evaluated=evidence.canonical_block_hash, no_test_monkeypatch_adherence=not test_flag,
            proxy_address_evaluated=evidence.proxy_address, proxy_address_valid=proxy_address_valid,
            proxy_code_length_chars=proxy_len, proxy_code_valid=proxy_valid, impl_address_extracted=impl_extracted,
            impl_address_valid=impl_addr_valid, impl_code_length_chars=impl_len, impl_code_valid=impl_code_valid,
            token_identity_valid=token_valid, wrapper_identity_valid=wrapper_identity_valid,
            decimals_evaluated=decimals, decimals_valid=decimals == EXPECTED_DECIMALS,
            solvency_status=solvency, native_balance_wei=balance, total_supply_wei=supply,
            balance_minus_supply_wei=delta, source_compilation_status=src_status,
            sample_degeneracy_status=degeneracy, typed_verdict=verdict,
            assembled_verdict_narrative=narrative,
            verdict_metrics={"rejection_reasons_count": len(set(reasons)), "rejection_reasons": list(dict.fromkeys(reasons)),
                             "degeneracy_reasons": degeneracy_reasons, "proxy_codehash": proxy_hash,
                             "impl_codehash": impl_hash, "rpc_record_count": len(records), "evidence_complete": evidence_complete,
                             "identity_records_complete": identity_records_complete},
        )
        object.__setattr__(report, "_validation_authority", _VALIDATION_AUTHORITY)
        return report
