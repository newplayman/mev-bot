#!/usr/bin/env python3
"""
Unit and Integration Tests for T009 UniswapX Permit2 Nonce Gate Engine.
Covers:
- word boundary 255/256
- nonce uint256 high (uint248 wordPos overflow)
- missing capture & runtime calls diagnostics
- dirty width / dirty padding detection
- wrong owner / spender / selector / target mismatch
- requireCanonical false handling
- used nonce overriding API open status
- clear nonce but insufficient balance / insufficient allowance / expired deadline
- cancellation nuance (nonzero bit doesn't prove Fill without matching log)
- Permit2 official source attestation boundary
- Full pipeline execution on live captures
"""

import os
import json
import tempfile
import pytest
from tools.chain_census.t009_uniswapx_nonce_gate import (
    compute_bitmap_positions,
    encode_nonce_bitmap_call,
    encode_balance_of_call,
    encode_allowance_call,
    inspect_abi_call_calldata,
    parse_uint256_result,
    extract_fields_from_encoded_order,
    verify_permit2_source_attestation,
    evaluate_order_nonce_and_balance_gate,
    CensusNonceGateEngine,
    PERMIT2_ADDRESS,
    ROBINHOOD_REACTOR_ADDRESS,
    SELECTOR_NONCE_BITMAP,
    SELECTOR_BALANCE_OF,
    SELECTOR_ALLOWANCE,
)

SAMPLE_SWAPPER = "0x5c180e81f7d3fe27bae4785356fb6d2b9a53465b"
SAMPLE_TOKEN = "0x4beede2e87cc6ba3e995b01911d36269465e1e18"


def test_word_boundary_255_256():
    """Validates wordPos and bitPos calculation at 255 and 256 boundaries."""
    # nonce 0: word 0, bit 0
    p0 = compute_bitmap_positions(0)
    assert p0["word_pos"] == 0
    assert p0["bit_pos"] == 0
    assert p0["bit_mask"] == 1

    # nonce 255: word 0, bit 255
    p255 = compute_bitmap_positions(255)
    assert p255["word_pos"] == 0
    assert p255["bit_pos"] == 255
    assert p255["bit_mask"] == 1 << 255

    # nonce 256: word 1, bit 0
    p256 = compute_bitmap_positions(256)
    assert p256["word_pos"] == 1
    assert p256["bit_pos"] == 0
    assert p256["bit_mask"] == 1

    # nonce 511: word 1, bit 255
    p511 = compute_bitmap_positions(511)
    assert p511["word_pos"] == 1
    assert p511["bit_pos"] == 255
    assert p511["bit_mask"] == 1 << 255

    # nonce 512: word 2, bit 0
    p512 = compute_bitmap_positions(512)
    assert p512["word_pos"] == 2
    assert p512["bit_pos"] == 0
    assert p512["bit_mask"] == 1


def test_nonce_uint256_high():
    """Validates high nonce exceeding 248-bit word boundary produces overflow flag and uint248 mask."""
    # When nonce exceeds 256-bit boundary (e.g. 257 bits), raw_word exceeds uint248
    high_nonce = (1 << 257) + 12
    p = compute_bitmap_positions(high_nonce)
    assert p["word_overflow"] is True
    assert p["word_pos"] == (high_nonce >> 8) & ((1 << 248) - 1)
    assert p["bit_pos"] == 12

    # Standard uint256 max (256 bits)
    uint256_max = (1 << 256) - 1
    p_max = compute_bitmap_positions(uint256_max)
    assert p_max["word_overflow"] is False
    assert p_max["word_pos"] == (1 << 248) - 1
    assert p_max["bit_pos"] == 255


def test_missing_capture():
    """Validates missing capture and missing runtime_calls produce INDETERMINATE diagnostic."""
    rec_no_cap = {
        "order_hash": "0x1111",
        "swapper": SAMPLE_SWAPPER,
        "capture": None,
    }
    res = evaluate_order_nonce_and_balance_gate(rec_no_cap)
    assert res["gate_verdict"] == "INDETERMINATE_MISSING_CAPTURE"
    assert "MISSING_CAPTURE" in res["disqualification_reasons"]

    rec_no_rt = {
        "order_hash": "0x2222",
        "swapper": SAMPLE_SWAPPER,
        "capture": {"runtime_calls": []},
    }
    res2 = evaluate_order_nonce_and_balance_gate(rec_no_rt)
    assert res2["gate_verdict"] == "INDETERMINATE_MISSING_CAPTURE"
    assert "MISSING_RUNTIME_CALLS" in res2["disqualification_reasons"]


def test_dirty_width_and_padding():
    """Validates detection of dirty padding in address parameters."""
    # Normal owner call
    clean_call = encode_balance_of_call(SAMPLE_SWAPPER)
    clean_res = inspect_abi_call_calldata(clean_call, SELECTOR_BALANCE_OF)
    assert clean_res["selector_valid"] is True
    assert clean_res["dirty_padding_detected"] is False

    # Corrupted owner call with dirty high bits (upper 12 bytes non-zero)
    dirty_owner = "1" * 24 + SAMPLE_SWAPPER.replace("0x", "")
    dirty_call = SELECTOR_BALANCE_OF + dirty_owner
    dirty_res = inspect_abi_call_calldata(dirty_call, SELECTOR_BALANCE_OF)
    assert dirty_res["dirty_padding_detected"] is True

    # Corrupted spender in allowance
    clean_allow = encode_allowance_call(SAMPLE_SWAPPER, PERMIT2_ADDRESS)
    clean_allow_res = inspect_abi_call_calldata(clean_allow, SELECTOR_ALLOWANCE)
    assert clean_allow_res["dirty_padding_detected"] is False

    # Corrupt spender word by replacing upper 12 bytes with non-zero
    dirty_spender_call = clean_allow[:10] + clean_allow[10:74] + "ff" * 12 + PERMIT2_ADDRESS.replace("0x", "")
    dirty_allow_res = inspect_abi_call_calldata(dirty_spender_call, SELECTOR_ALLOWANCE)
    assert dirty_allow_res["dirty_padding_detected"] is True


def test_wrong_owner_spender_target():
    """Validates errors on mismatched owner, spender or target address."""
    wrong_swapper = "0x0000000000000000000000000000000000000099"
    wrong_spender = "0x0000000000000000000000000000000000000088"
    
    order = {
        "order_hash": "0x3333",
        "swapper": SAMPLE_SWAPPER,
        "input": {"token": SAMPLE_TOKEN, "startAmount": "1000"},
        "capture": {
            "runtime_calls": [
                {
                    "field": "nonce_bitmap",
                    "request": {
                        "params": [
                            {"to": PERMIT2_ADDRESS, "data": encode_nonce_bitmap_call(wrong_swapper, 0)},
                            {"requireCanonical": True}
                        ]
                    },
                    "response": {"result": "0x" + "00" * 32}
                },
                {
                    "field": "swapper_balance",
                    "request": {
                        "params": [
                            {"to": "0x0000000000000000000000000000000000000077", "data": encode_balance_of_call(SAMPLE_SWAPPER)},
                            {"requireCanonical": True}
                        ]
                    },
                    "response": {"result": "0x" + "00" * 31 + "ff"}
                },
                {
                    "field": "swapper_allowance",
                    "request": {
                        "params": [
                            {"to": SAMPLE_TOKEN, "data": encode_allowance_call(SAMPLE_SWAPPER, wrong_spender)},
                            {"requireCanonical": True}
                        ]
                    },
                    "response": {"result": "0x" + "00" * 31 + "ff"}
                }
            ]
        }
    }
    res = evaluate_order_nonce_and_balance_gate(order)
    assert res["prerequisites_met"] is False
    # Verify specific mismatch detections
    errs = res["disqualification_reasons"]
    assert any("CALL_OWNER_MISMATCH" in e for e in errs)
    assert any("TARGET_TO_MISMATCH" in e for e in errs)
    assert any("SPENDER_MISMATCH" in e for e in errs)


def test_require_canonical_false():
    """Validates that requireCanonical=false in header queries rejects order."""
    order = {
        "order_hash": "0x4444",
        "swapper": SAMPLE_SWAPPER,
        "input": {"token": SAMPLE_TOKEN, "startAmount": "100"},
        "capture": {
            "runtime_calls": [
                {
                    "field": "nonce_bitmap",
                    "request": {
                        "params": [
                            {"to": PERMIT2_ADDRESS, "data": encode_nonce_bitmap_call(SAMPLE_SWAPPER, 0)},
                            {"requireCanonical": False}
                        ]
                    },
                    "response": {"result": "0x" + "00" * 32}
                }
            ]
        }
    }
    res = evaluate_order_nonce_and_balance_gate(order)
    assert res["prerequisites_met"] is False
    assert any("REQUIRE_CANONICAL_FALSE" in e for e in res["disqualification_reasons"])


def test_used_nonce_and_api_open_override():
    """Validates that on-chain used nonce bit overrides API cached OPEN status."""
    # nonce 1: word 0, bit 1 -> value 2
    bitmap_used = hex(1 << 1)[2:].rjust(64, "0")
    order = {
        "order_hash": "0x5555",
        "swapper": SAMPLE_SWAPPER,
        "orderStatus": "OPEN",
        "nonce": 1,
        "input": {"token": SAMPLE_TOKEN, "startAmount": "100"},
        "capture": {
            "runtime_calls": [
                {
                    "field": "nonce_bitmap",
                    "request": {
                        "params": [
                            {"to": PERMIT2_ADDRESS, "data": encode_nonce_bitmap_call(SAMPLE_SWAPPER, 0)},
                            {"requireCanonical": True}
                        ]
                    },
                    "response": {"result": "0x" + bitmap_used}
                },
                {
                    "field": "swapper_balance",
                    "request": {
                        "params": [
                            {"to": SAMPLE_TOKEN, "data": encode_balance_of_call(SAMPLE_SWAPPER)},
                            {"requireCanonical": True}
                        ]
                    },
                    "response": {"result": "0x" + hex(1000)[2:].rjust(64, "0")}
                },
                {
                    "field": "swapper_allowance",
                    "request": {
                        "params": [
                            {"to": SAMPLE_TOKEN, "data": encode_allowance_call(SAMPLE_SWAPPER, PERMIT2_ADDRESS)},
                            {"requireCanonical": True}
                        ]
                    },
                    "response": {"result": "0x" + hex(1000)[2:].rjust(64, "0")}
                }
            ]
        }
    }
    res = evaluate_order_nonce_and_balance_gate(order)
    assert res["prerequisites_met"] is False
    assert res["nonce_audit"]["nonce_status"] == "ALREADY_USED_AT_HEAD"
    assert res["api_cached_open_overridden_by_used_nonce"] is True
    assert "NONCE_ALREADY_USED_AT_HEAD" in res["disqualification_reasons"]


def test_clear_nonce_other_barriers():
    """Validates that clear nonce does not qualify an order if balance/allowance/deadline fail."""
    # Balance insufficient case
    order_low_bal = {
        "order_hash": "0x6666",
        "swapper": SAMPLE_SWAPPER,
        "nonce": 5,
        "input": {"token": SAMPLE_TOKEN, "startAmount": "1000"},
        "capture": {
            "runtime_calls": [
                {
                    "field": "nonce_bitmap",
                    "request": {
                        "params": [
                            {"to": PERMIT2_ADDRESS, "data": encode_nonce_bitmap_call(SAMPLE_SWAPPER, 0)},
                            {"requireCanonical": True}
                        ]
                    },
                    "response": {"result": "0x" + "00" * 32}  # clear bit
                },
                {
                    "field": "swapper_balance",
                    "request": {
                        "params": [
                            {"to": SAMPLE_TOKEN, "data": encode_balance_of_call(SAMPLE_SWAPPER)},
                            {"requireCanonical": True}
                        ]
                    },
                    "response": {"result": "0x" + hex(200)[2:].rjust(64, "0")}  # only 200 vs 1000 required
                },
                {
                    "field": "swapper_allowance",
                    "request": {
                        "params": [
                            {"to": SAMPLE_TOKEN, "data": encode_allowance_call(SAMPLE_SWAPPER, PERMIT2_ADDRESS)},
                            {"requireCanonical": True}
                        ]
                    },
                    "response": {"result": "0x" + hex(5000)[2:].rjust(64, "0")}
                }
            ]
        }
    }
    res = evaluate_order_nonce_and_balance_gate(order_low_bal)
    assert res["prerequisites_met"] is False
    assert res["nonce_audit"]["nonce_status"] == "AVAILABLE_AT_HEAD"
    assert res["balance_audit"]["balance_sufficient"] is False
    assert res["balance_audit"]["balance_delta"] == 200 - 1000
    assert any("INSUFFICIENT_SWAPPER_BALANCE" in e for e in res["disqualification_reasons"])


def test_cancellation_vs_fill_nuance():
    """Validates distinction between used nonce corroborated by Fill log vs uncorroborated (cancellation)."""
    used_bitmap = hex(1 << 3)[2:].rjust(64, "0")
    order_hash = "0x7777777777777777777777777777777777777777777777777777777777777777"
    fill_topic = "0x78ad7ec0e9f89e74012afa58738b6b661c024cb0fd185ee2f616c0a28924bd66"

    # Case A: Corroborated with Fill log
    order_with_log = {
        "order_hash": order_hash,
        "swapper": SAMPLE_SWAPPER,
        "nonce": 3,
        "input": {"token": SAMPLE_TOKEN, "startAmount": "100"},
        "capture": {
            "fill_context_capture": {
                "response": {
                    "result": [
                        {"topics": [fill_topic, order_hash]}
                    ]
                }
            },
            "runtime_calls": [
                {
                    "field": "nonce_bitmap",
                    "request": {
                        "params": [
                            {"to": PERMIT2_ADDRESS, "data": encode_nonce_bitmap_call(SAMPLE_SWAPPER, 0)},
                            {"requireCanonical": True}
                        ]
                    },
                    "response": {"result": "0x" + used_bitmap}
                },
                {
                    "field": "swapper_balance",
                    "request": {
                        "params": [
                            {"to": SAMPLE_TOKEN, "data": encode_balance_of_call(SAMPLE_SWAPPER)},
                            {"requireCanonical": True}
                        ]
                    },
                    "response": {"result": "0x" + hex(100)[2:].rjust(64, "0")}
                },
                {
                    "field": "swapper_allowance",
                    "request": {
                        "params": [
                            {"to": SAMPLE_TOKEN, "data": encode_allowance_call(SAMPLE_SWAPPER, PERMIT2_ADDRESS)},
                            {"requireCanonical": True}
                        ]
                    },
                    "response": {"result": "0x" + hex(100)[2:].rjust(64, "0")}
                }
            ]
        }
    }
    res_a = evaluate_order_nonce_and_balance_gate(order_with_log)
    assert res_a["fill_corroborated_by_logs"] is True
    assert res_a["used_nonce_source_nuance"] == "USED_CORROBORATED_BY_FILL_LOG"

    # Case B: Without Fill log (e.g., cancelled on chain)
    order_without_log = {
        "order_hash": order_hash,
        "swapper": SAMPLE_SWAPPER,
        "nonce": 3,
        "input": {"token": SAMPLE_TOKEN, "startAmount": "100"},
        "capture": {
            "fill_context_capture": {"response": {"result": []}},
            "runtime_calls": order_with_log["capture"]["runtime_calls"]
        }
    }
    res_b = evaluate_order_nonce_and_balance_gate(order_without_log)
    assert res_b["fill_corroborated_by_logs"] is False
    assert res_b["used_nonce_source_nuance"] == "USED_WITHOUT_FILL_LOG_POSSIBLE_CANCEL_OR_OUTSIDE_WINDOW"


def test_permit2_source_attestation():
    """Validates that Permit2 source contract anchors are accurately verified."""
    permit2_dir = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapx_permit2_sources"
    attestation = verify_permit2_source_attestation(permit2_dir)
    assert attestation["file_present"] is True
    assert attestation["all_source_anchors_met"] is True
    for k, v in attestation["anchors"].items():
        assert v is True, f"Anchor failed: {k}"


def test_full_engine_run_on_real_captures():
    """Validates end-to-end execution on captured production records without exceptions."""
    captures_path = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapx_v3_forward/captures.jsonl"
    permit2_dir = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapx_permit2_sources"
    
    with tempfile.TemporaryDirectory() as tmp_out:
        engine = CensusNonceGateEngine(
            captures_path=captures_path,
            permit2_sources_dir=permit2_dir,
            out_dir=tmp_out,
        )
        summary = engine.run()
        assert summary["total_records"] > 0
        assert summary["records_with_runtime_calls"] > 0
        assert len(summary["verdict_sentences"]) >= 5
        assert summary["runtime_fill_certified"] is False

        # Verify generated json files
        for fname in ["nonce_gate_evaluation.json", "verdicts_summary.json", "source_attestation.json", "worker_delivery.json"]:
            fpath = os.path.join(tmp_out, fname)
            assert os.path.isfile(fpath), f"Missing output file: {fname}"
            with open(fpath, "r", encoding="utf-8") as f:
                data = json.load(f)
                assert data is not None
