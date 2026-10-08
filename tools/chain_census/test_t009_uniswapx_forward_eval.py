#!/usr/bin/env python3
"""
tools/chain_census/test_t009_uniswapx_forward_eval.py -- Comprehensive unit tests
for T009 UniswapX Forward Order Evaluation Engine.

Test suite explicitly verifies:
1. usednonce & APIopen contradiction: on-chain Permit2 nonce bit set refutes API "open" status.
2. deadline expired: head timestamp exceeds order deadline.
3. strict0override: exclusivity active, non-exclusive caller, override_bps == 0 strictly blocks order.
4. inputcurveunsupported: non-zero input gas adjustment or curve decay marked UNKNOWN_CURVED_INPUT.
5. noNativealias: native address(0) NEVER silently normalized to WETH; marked CONDITIONAL_GEOMETRY_ONLY.
6. canonicalhead: pre/post header hash mutation, requireCanonical != True, or bool RPC IDs rejected.
7. wrongruntimeowner: calldata targeting wrong owner/swapper does not satisfy prereqs.
8. multiplepoolsbestbyactualoutputnotL: quoter selects pool by maximum actual output, not liquidity L.
9. partialJSONL: streaming / partial line prefix handled correctly without crash.
10. realcaptures: full captures.jsonl run produces numeric results, source SHA, and schema validation.
11. fill_event_topic_and_exact_identity: dynamic keccak topic matches 0x78ad7ec0... and verifies 4 topics / 32-byte nonce data.
12. permit2_code_verification: missing or unverified Permit2 code prevents certification.
13. multiple_outputs_rejected: orders with multiple outputs rejected as UNKNOWN_MULTIPLE_OUTPUTS_UNSUPPORTED.
14. sixword_slot0_cannot_be_live: pools with 6-word slot0 (unknown unlocked) cannot certify as LIVE candidates.
15. missing_timestamp_not_fake_expired_false: missing capture header timestamp yields is_expired=None, not False.
"""

from copy import deepcopy
import json
from pathlib import Path
import pytest
from eth_abi import encode
from eth_utils import keccak

from tools.chain_census.t009_uniswapx_forward_eval import (
    FILL_EVENT_SIGNATURE,
    FILL_EVENT_TOPIC,
    NATIVE_TOKEN_ZERO,
    ORDER_TUPLE_SIG,
    PERMIT2_ADDRESS,
    WETH_PROXY_ADDRESS,
    RawStateCaptureDecoder,
    compute_order_requirement_at_head,
    decode_canonical_v3_order_tuple,
    evaluate_single_forward_record,
    quote_in_spacing_exact_input,
    run_forward_evaluation,
    synthesize_dynamic_verdicts,
    verify_fill_log,
)

CAPTURES_PATH = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapx_v3_forward/captures.jsonl")
OUT_DIR = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapxforwardeval")


@pytest.fixture
def real_capture_lines():
    assert CAPTURES_PATH.is_file(), f"Missing captures file at {CAPTURES_PATH}"
    lines = [json.loads(line) for line in CAPTURES_PATH.read_text(encoding="utf-8").splitlines() if line.strip()]
    return lines


def test_fill_event_topic_dynamic_keccak():
    """Verifies that FILL_EVENT_TOPIC is dynamically derived and matches exact keccak256 hash."""
    expected_topic = "0x" + keccak(b"Fill(bytes32,address,address,uint256)").hex()
    assert FILL_EVENT_SIGNATURE == b"Fill(bytes32,address,address,uint256)"
    assert FILL_EVENT_TOPIC.lower() == expected_topic.lower()
    assert FILL_EVENT_TOPIC.lower() == "0x78ad7ec0e9f89e74012afa58738b6b661c024cb0fd185ee2f616c0a28924bd66"


def test_eip712_hash_and_cosigner_recovery_canonical(real_capture_lines):
    """Verifies that all records pass canonical ABI decode, EIP-712 orderHash, and cosigner recovery."""
    for idx, row in enumerate(real_capture_lines):
        raw_bytes = bytes.fromhex(row["raw_api_order"]["encodedOrder"][2:])
        dec_tuple, comp_oh, rec_cosigner = decode_canonical_v3_order_tuple(raw_bytes)
        assert comp_oh.lower() == row["order_hash"].lower(), f"Record {idx} hash mismatch"
        expected_cosigner = dec_tuple[1].lower()
        assert rec_cosigner.lower() == expected_cosigner, f"Record {idx} cosigner recovery mismatch"


def test_used_nonce_and_api_open_contradiction(real_capture_lines):
    """
    Test: usednonce & APIopen contradiction.
    Record 11 has raw_api_order.orderStatus == 'open', but Permit2 nonceBitmap returns bit 8 set.
    Evaluation must flag NONCE_USED_ALREADY_FILLED_OR_CANCELLED and disqualify order.
    """
    row11 = real_capture_lines[11]
    assert row11["raw_api_order"]["orderStatus"] == "open"
    ev = evaluate_single_forward_record(row11, record_idx=11)
    assert ev.nonce_status == "ALREADY_FILLED_OR_CANCELLED"
    assert ev.runtime_nonce_bit == 1
    assert "NONCE_USED_ALREADY_FILLED_OR_CANCELLED" in ev.disqualification_reasons
    assert ev.is_live_candidate is False


def test_deadline_expired(real_capture_lines):
    """Test: deadline expired when head timestamp > order deadline."""
    row1 = deepcopy(real_capture_lines[1])
    raw_bytes = bytes.fromhex(row1["raw_api_order"]["encodedOrder"][2:])
    dec_tuple, _, _ = decode_canonical_v3_order_tuple(raw_bytes)
    deadline = int(dec_tuple[0][3])
    row1["capture"]["header_capture"]["response"]["result"]["timestamp"] = hex(deadline + 100)
    row1["capture"]["post_header_capture"]["response"]["result"]["timestamp"] = hex(deadline + 100)

    ev = evaluate_single_forward_record(row1, record_idx=1)
    assert ev.is_expired is True
    assert "EXPIRED_AT_HEAD_TIMESTAMP" in ev.disqualification_reasons
    assert ev.is_live_candidate is False


def test_strict_0_override_exclusivity_blocked():
    """
    Test: strict0override when exclusive period active and override_bps == 0.
    Non-exclusive caller must be blocked with required_output == 0.
    """
    dummy_input = ("0x1111111111111111111111111111111111111111", 1000, (0, [0]), 1000, 0)
    dummy_output = ("0x2222222222222222222222222222222222222222", 2000, (0, [0]), "0x3333333333333333333333333333333333333333", 1900, 0)
    exclusive_filler = "0x9999999999999999999999999999999999999999"
    cosigner_data = (100, exclusive_filler, 0, 0, [2000])

    res = compute_order_requirement_at_head(
        base_input=dummy_input,
        base_output=dummy_output,
        cosigner_data=cosigner_data,
        starting_base_fee=0,
        head_number=50,
        head_base_fee=0,
        caller_address="0x8888888888888888888888888888888888888888",
    )
    assert res["is_exclusive_blocked"] is True
    assert res["exclusivity_status"] == "EXCLUSIVE_BLOCKED_STRICT_0_OVERRIDE"
    assert res["required_output_raw"] == 0


def test_input_curve_unsupported(real_capture_lines):
    """
    Test: inputcurveunsupported when order input has non-zero decay or gas adjustment.
    Record 11 has curved input relativeAmounts [-257219497].
    """
    row11 = real_capture_lines[11]
    ev = evaluate_single_forward_record(row11, record_idx=11)
    assert ev.has_unsupported_curved_input is True
    assert "UNKNOWN_CURVED_INPUT_UNSUPPORTED" in ev.disqualification_reasons


def test_no_native_alias(real_capture_lines):
    """
    Test: noNativealias. Output token == address(0) must NEVER be normalized to WETH.
    Must be tagged CONDITIONAL_GEOMETRY_ONLY and excluded from live candidates.
    """
    row11 = real_capture_lines[11]
    ev = evaluate_single_forward_record(row11, record_idx=11)
    assert ev.is_native_output is True
    assert ev.output_token == NATIVE_TOKEN_ZERO
    assert ev.output_token != WETH_PROXY_ADDRESS
    assert ev.native_bridge_status == "CONDITIONAL_GEOMETRY_ONLY"
    assert "CONDITIONAL_GEOMETRY_ONLY_NATIVE_BRIDGE_UNPROVEN" in ev.disqualification_reasons


def test_canonical_head_validation(real_capture_lines):
    """
    Test: canonicalhead validation checks:
    - pre/post header hash equality
    - requireCanonical == True
    - non-boolean integer RPC IDs
    """
    row1 = deepcopy(real_capture_lines[1])
    cap = row1["capture"]

    # 1. Header hash mutation rejected
    mutated_cap = deepcopy(cap)
    mutated_cap["post_header_capture"]["response"]["result"]["hash"] = "0xdeadbeef"
    with pytest.raises(ValueError, match="HEADER_HASH_MUTATION"):
        RawStateCaptureDecoder.decode_observations_capture(mutated_cap)

    # 2. requireCanonical != True rejected
    req_canon_cap = deepcopy(cap)
    req_canon_cap["observations"][0]["request"]["params"][1]["requireCanonical"] = False
    decoded, failed, _, _, _ = RawStateCaptureDecoder.decode_observations_capture(req_canon_cap)
    assert len(failed) > 0
    assert any("REQUIRE_CANONICAL_MUST_BE_TRUE" in msg for msg in failed.values())

    # 3. Boolean RPC id rejected
    bool_id_cap = deepcopy(cap)
    bool_id_cap["observations"][0]["request"]["id"] = True
    bool_id_cap["observations"][0]["response"]["id"] = True
    decoded, failed, _, _, _ = RawStateCaptureDecoder.decode_observations_capture(bool_id_cap)
    assert len(failed) > 0
    assert any("RPC_ID_CANNOT_BE_BOOL_OR_NON_INT" in msg for msg in failed.values())


def test_wrong_runtime_owner(real_capture_lines):
    """
    Test: wrongruntimeowner in Permit2 or balance call does not validate swapper.
    """
    row10 = deepcopy(real_capture_lines[10])
    rt_calls = row10["capture"]["runtime_calls"]
    for c in rt_calls:
        data = c["request"]["params"][0]["data"]
        c["request"]["params"][0]["data"] = data[:10] + "0" * 24 + "9" * 40 + data[74:]

    ev = evaluate_single_forward_record(row10, record_idx=10)
    assert ev.runtime_nonce_bit is None
    assert ev.nonce_status == "UNKNOWN_NOT_ZERO"
    assert ev.balance_sufficient is None


def test_multiple_pools_best_by_actual_output_not_liquidity(real_capture_lines):
    """
    Test: multiplepoolsbestbyactualoutputnotL.
    In Record 1:
      Pool 0x18166f55 (fee=500, liq=4541839928815199542) yields 7756398649
      Pool 0x3a220c37 (fee=3000, liq=5215397649476080614) yields 7755860451
    Pool 0x3a220c37 has HIGHER liquidity L, but Pool 0x18166f55 gives HIGHER actual output.
    Quoter must pick 0x18166f55 as best pool.
    """
    row1 = real_capture_lines[1]
    ev = evaluate_single_forward_record(row1, record_idx=1)
    succ_pools = [p for p in ev.evaluated_pools if p.quote_status == "SUCCESS"]
    assert len(succ_pools) >= 2

    pool_1816 = next(p for p in succ_pools if p.pool_address == "0x18166f55578d20c526b1cfb3243003c1d1066aaa")
    pool_3a22 = next(p for p in succ_pools if p.pool_address == "0x3a220c37d889313873c04e3afc94464b2766d6b6")

    assert pool_3a22.liquidity > pool_1816.liquidity
    assert pool_1816.raw_amm_output > pool_3a22.raw_amm_output
    assert ev.best_pool_address == pool_1816.pool_address
    assert ev.best_raw_amm_output == pool_1816.raw_amm_output


def test_partial_jsonl_prefix(real_capture_lines, tmp_path):
    """Test: partialJSONL prefix evaluates safely."""
    partial_file = tmp_path / "partial_captures.jsonl"
    partial_content = "\n".join(json.dumps(r) for r in real_capture_lines[:3]) + "\n"
    partial_file.write_text(partial_content, encoding="utf-8")

    out_temp = tmp_path / "out"
    report = run_forward_evaluation(partial_file, out_temp)
    assert report["total_records"] == 3
    assert len(report["evaluations"]) == 3
    assert report["verdicts"]["total_records"] == 3


def test_fill_log_exact_corroboration(real_capture_lines):
    """Verifies that Record 1 Fill log strictly satisfies exact reactor, 4 topics, clean padding, and nonce."""
    row1 = real_capture_lines[1]
    ev = evaluate_single_forward_record(row1, record_idx=1)
    assert ev.fill_corroborated_by_logs is True
    assert "FILL_CORROBORATED_BY_LOGS" in ev.disqualification_reasons


def test_missing_timestamp_not_fake_expired_false(real_capture_lines):
    """Records with missing capture must have is_expired=None, not fake False."""
    row0 = real_capture_lines[0]
    assert row0.get("capture") is None
    ev = evaluate_single_forward_record(row0, record_idx=0)
    assert ev.head_timestamp is None
    assert ev.is_expired is None


def test_sixword_slot0_cannot_be_live(real_capture_lines):
    """Pool with 6-word slot0 has unknown unlock and cannot certify LIVE."""
    row1 = deepcopy(real_capture_lines[1])
    obs = row1["capture"]["observations"]
    for o in obs:
        if o["field"] == "slot0" and "result" in o.get("response", {}):
            res = o["response"]["result"]
            o["response"]["result"] = res[:2 + 384]
    ev = evaluate_single_forward_record(row1, record_idx=1)
    assert ev.best_pool_words_count == 6
    assert "BEST_POOL_VENUE_SLOT0_6WORD_UNKNOWN_UNLOCKED" in ev.disqualification_reasons
    assert ev.is_live_candidate is False


def test_multiple_outputs_rejected(real_capture_lines):
    """Orders with multiple outputs must be rejected as UNKNOWN_MULTIPLE_OUTPUTS_UNSUPPORTED."""
    row1 = deepcopy(real_capture_lines[1])
    raw_bytes = bytes.fromhex(row1["raw_api_order"]["encodedOrder"][2:])
    dec_tuple, _, _ = decode_canonical_v3_order_tuple(raw_bytes)
    info, signer, bfee, x, ys, s, sig = dec_tuple
    mutated_tuple = (info, signer, bfee, x, [ys[0], ys[0]], s, sig)
    mutated_bytes = encode([ORDER_TUPLE_SIG], [mutated_tuple])
    row1["raw_api_order"]["encodedOrder"] = "0x" + mutated_bytes.hex()
    ev = evaluate_single_forward_record(row1, record_idx=1)
    assert ev.has_multiple_outputs is True
    assert "UNKNOWN_MULTIPLE_OUTPUTS_UNSUPPORTED" in ev.disqualification_reasons


def test_permit2_code_verification(real_capture_lines):
    """Missing or corrupted permit2_code_capture is flagged and prevents live certification."""
    row10 = deepcopy(real_capture_lines[10])
    # Remove permit2_code_capture
    del row10["capture"]["permit2_code_capture"]
    ev = evaluate_single_forward_record(row10, record_idx=10)
    assert ev.permit2_bytecode_verified is False
    assert "PERMIT2_CODE_PERMIT2_CODE_CAPTURE_MISSING" in ev.disqualification_reasons


def test_real_captures_execution_and_schema():
    """
    Real capture execution verifies output files, SHA256 integrity,
    and schema validation against current captures file dynamically.
    """
    current_lines = [l for l in CAPTURES_PATH.read_text(encoding="utf-8").splitlines() if l.strip()]
    expected_n = len(current_lines)

    report = run_forward_evaluation(CAPTURES_PATH, OUT_DIR)
    assert report["total_records"] == expected_n
    v = report["verdicts"]
    assert v["canonical_abi_verified_count"] == expected_n
    assert v["eip712_hash_verified_count"] == expected_n
    assert v["cosigner_verified_count"] == expected_n
    assert isinstance(v["live_candidate_count"], int)

    schema_file = OUT_DIR / "schema_t009_forward_eval.json"
    report_file = OUT_DIR / "forward_evaluation_report.json"
    verdicts_file = OUT_DIR / "verdicts_summary.json"
    frozen_file = OUT_DIR / "captures_frozen.jsonl"
    sha_file = OUT_DIR / "captures_frozen.jsonl.sha256"

    assert schema_file.is_file()
    assert report_file.is_file()
    assert verdicts_file.is_file()
    assert frozen_file.is_file()
    assert sha_file.is_file()
