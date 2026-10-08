from dataclasses import replace

from tools.chain_census.t009_native_proof_validator import (
    CanonicalProofEvidenceInput,
    EIP1967_IMPL_SLOT,
    EXPECTED_IMPL_ADDRESS,
    EXPECTED_PROXY_ADDRESS,
    SELECTORS,
    T009NativeProofValidator,
    is_current_wrapper_identity_proof,
)


HEAD = "0x" + "11" * 32
OTHER_HEAD = "0x" + "22" * 32


def rpc(method, params, result, block_hash=None, request_id=1, test_only=False):
    return {
        "method": method,
        "address": (params[0] if params and isinstance(params[0], str) and params[0].startswith("0x")
                    else params[0].get("to") if params and isinstance(params[0], dict) else None),
        "params": params,
        "block_hash": block_hash or "",
        "result": result,
        "request_id": request_id,
        "response_id": request_id,
        "test_only": test_only,
        "request": {"jsonrpc": "2.0", "id": request_id, "method": method, "params": params},
        "response": {"jsonrpc": "2.0", "id": request_id, "result": result},
    }


def abi_string(value):
    encoded = value.encode().hex()
    return "0x" + f"{32:064x}" + f"{len(encoded) // 2:064x}" + encoded.ljust(((len(encoded) + 63) // 64) * 64, "0")


def complete_test_records(block_hash=HEAD):
    tag = {"blockHash": block_hash, "requireCanonical": True}
    rows = [rpc("eth_chainId", [], "0x1237", request_id=1, test_only=True)]
    rows.append(rpc("eth_getBlockByNumber", ["latest", False], {"hash": block_hash}, request_id=2, test_only=True))
    rows.extend([
        rpc("eth_getCode", [EXPECTED_PROXY_ADDRESS, tag], "0x" + "00" * 2202, block_hash, 3, True),
        rpc("eth_getCode", [EXPECTED_IMPL_ADDRESS, tag], "0x" + "00" * 6961, block_hash, 4, True),
        rpc("eth_getStorageAt", [EXPECTED_PROXY_ADDRESS, EIP1967_IMPL_SLOT, tag], "0x" + "00" * 12 + EXPECTED_IMPL_ADDRESS[2:], block_hash, 5, True),
        rpc("eth_getBalance", [EXPECTED_PROXY_ADDRESS, tag], "0x64", block_hash, 6, True),
    ])
    for i, (name, value) in enumerate((("name", "Wrapped Ether"), ("symbol", "WETH")), 7):
        rows.append(rpc("eth_call", [{"to": EXPECTED_PROXY_ADDRESS, "data": SELECTORS[name]}, tag], abi_string(value), block_hash, i, True))
    rows.append(rpc("eth_call", [{"to": EXPECTED_PROXY_ADDRESS, "data": SELECTORS["decimals"]}, tag], "0x" + f"{18:064x}", block_hash, 9, True))
    rows.append(rpc("eth_call", [{"to": EXPECTED_PROXY_ADDRESS, "data": SELECTORS["totalSupply"]}, tag], "0x" + f"{100:064x}", block_hash, 10, True))
    return rows


def validate(records=None, block_hash=HEAD, **kwargs):
    return T009NativeProofValidator.validate_proof(
        CanonicalProofEvidenceInput(
            chain_id=4663,
            canonical_block_hash=block_hash,
            raw_rpc_records=list(records or []),
            **kwargs,
        )
    )


def test_same_length_runtime_code_mutation_is_unknown_and_not_identity():
    report = validate(complete_test_records())
    assert report.proxy_code_length_chars == 4406
    assert report.impl_code_length_chars == 13924
    assert not report.proxy_code_valid
    assert not report.impl_code_valid
    assert not report.wrapper_identity_valid
    assert report.typed_verdict != "PROOF_VERIFIED_CANONICAL"
    assert report.verdict_metrics["rejection_reasons_count"] > 0


def test_one_getter_at_another_eip1898_hash_is_rejected():
    rows = complete_test_records()
    rows[7]["params"][1] = {"blockHash": OTHER_HEAD, "requireCanonical": True}
    rows[7]["request"]["params"] = rows[7]["params"]
    report = validate(rows)
    assert report.typed_verdict != "PROOF_VERIFIED_CANONICAL"
    assert any("RPC_EIP1898_TAG_MISMATCH_eth_call" in reason for reason in report.verdict_metrics["rejection_reasons"])


def test_saved_old_block_without_current_head_match_stays_unknown():
    old_hash = "0x" + "33" * 32
    rows = complete_test_records(old_hash)
    rows[1]["result"]["hash"] = HEAD
    rows[1]["response"]["result"] = rows[1]["result"]
    report = validate(rows, block_hash=old_hash)
    assert not report.wrapper_identity_valid
    assert report.typed_verdict != "PROOF_VERIFIED_CANONICAL"
    assert "CURRENT_HEAD_RAW_RPC_UNBOUND_OR_MISMATCH" in report.verdict_metrics["rejection_reasons"]


def test_absent_identity_and_raw_rpc_records_stays_unknown():
    report = validate()
    assert report.typed_verdict == "PROOF_UNKNOWN_GAPS_PENDING"
    assert not report.wrapper_identity_valid
    assert report.proxy_code_length_chars == 0


def test_reconstructed_report_cannot_claim_validator_authority():
    report = validate()
    forged = replace(report, wrapper_identity_valid=True)
    assert forged.wrapper_identity_valid
    assert not is_current_wrapper_identity_proof(forged, report.block_hash_evaluated)


def test_test_only_marker_is_not_proof_even_when_all_fields_are_present():
    report = validate(complete_test_records())
    assert report.typed_verdict != "PROOF_VERIFIED_CANONICAL"
    assert not report.wrapper_identity_valid
    assert "TEST_ONLY_OR_MONKEYPATCH_EVIDENCE_REJECTED" in report.verdict_metrics["rejection_reasons"]


def test_forced_eth_surplus_is_solvency_positive_without_exact_equality():
    rows = complete_test_records()
    rows[5]["result"] = "0x69"
    rows[5]["response"]["result"] = "0x69"
    report = validate(rows)
    assert report.solvency_status == "SOLVENT_FORCED_ETH_SURPLUS"
    assert report.balance_minus_supply_wei == 5
    assert report.typed_verdict != "PROOF_VERIFIED_CANONICAL"
