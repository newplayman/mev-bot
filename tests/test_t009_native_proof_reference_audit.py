import copy
import json
from pathlib import Path

import pytest

from tools.chain_census import t009_native_proof_reference_audit as audit


REFERENCE = audit.REFERENCE_PATH
CURRENT = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/"
    "ops/t2/census/T009_shadowfill/nativeproof_current_actual1/sanitized_summary.json"
)
REFERENCE_SHA = audit.EXPECTED_REFERENCE_SHA256


def _load():
    reference = json.loads(REFERENCE.read_text())
    current = json.loads(CURRENT.read_text())
    return reference, current


def test_pinned_primary_reference_and_current_sanitized_code_compare():
    import hashlib

    current_sha = hashlib.sha256(CURRENT.read_bytes()).hexdigest()
    result = audit.audit_files(REFERENCE, REFERENCE_SHA, CURRENT, current_sha)
    assert result["network_requests"] == 0
    assert result["reference"]["calls"] == 6
    assert result["reference"]["all_request_response_ids_match"] is True
    assert result["reference"]["eip1898_code_and_slot_tags_match_reference_head"] is True
    assert result["reference"]["chain_id"] == 4663
    assert result["reference"]["chain_id_matches_expected"] is True
    assert result["reference"]["proxy"]["ethereum_keccak256"] == audit.validator.EXPECTED_PROXY_CODEHASH
    assert result["reference"]["implementation"]["ethereum_keccak256"] == audit.validator.EXPECTED_IMPL_CODEHASH
    assert result["reference_vs_current_code"][audit.validator.EXPECTED_PROXY_ADDRESS] == "EQUAL_BY_BYTE_LENGTH_AND_SHA256"
    assert result["reference_vs_current_code"][audit.validator.EXPECTED_IMPL_ADDRESS] == "EQUAL_BY_BYTE_LENGTH_AND_SHA256"
    assert result["reference"]["identity_getter_evidence"] == "ABSENT_FROM_THIS_REFERENCE"
    assert result["reference"]["expected_name_provenance"] == "EXPECTATION_PROVENANCE_UNKNOWN"
    assert result["current_sanitized_reader"]["keccak_backend_available_on_reader_runtime"] is False
    assert result["current_sanitized_reader"]["all_request_response_ids_match"] is True
    assert result["current_sanitized_reader"]["all_eip1898_getters_match_current_head"] is True


def test_wrong_pinned_reference_sha_is_rejected():
    import hashlib

    current_sha = hashlib.sha256(CURRENT.read_bytes()).hexdigest()
    with pytest.raises(audit.ReferenceAuditError, match="EXPECTED_SHA256_NOT_PRE_REGISTERED"):
        audit.audit_files(REFERENCE, "0" * 64, CURRENT, current_sha)


def test_reference_id_mismatch_is_rejected():
    reference, _current = _load()
    reference = copy.deepcopy(reference)
    reference["calls"][0]["response"]["id"] = 999
    with pytest.raises(audit.ReferenceAuditError, match="REQUEST_RESPONSE_ID_MISMATCH"):
        audit.audit_data(reference, {"records": []}, reference_sha256=REFERENCE_SHA, current_sha256="0" * 64)


def test_byte_equivalence_distinguishes_equal_different_and_unknown():
    reference_code = {"code_bytes": 3, "code_sha256": "abc"}
    current_rows = [{"method": "eth_getCode", "address": "0x1234",
                     "code_identity": {"code_bytes_length": 3, "code_bytes_sha256": "abc"}}]
    assert audit._equivalence(reference_code, current_rows, "0x1234") == "EQUAL_BY_BYTE_LENGTH_AND_SHA256"
    current_rows[0]["code_identity"]["code_bytes_sha256"] = "def"
    assert audit._equivalence(reference_code, current_rows, "0x1234") == "DIFFERENT_BY_BYTE_LENGTH_OR_SHA256"
    assert audit._equivalence(reference_code, [], "0x1234") == "UNKNOWN"


def test_ethereum_keccak_known_empty_code_vector():
    assert audit.validator._keccak_hex("0x") == "0xc5d2460186f7233c927e7db2dcc703c0e500b653ca82273b7bfad8045d85a470"
