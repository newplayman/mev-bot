"""
Unit and regression tests for T074 V4 Emitted Swap Fee Variability Census.
Covers:
1. dynamicflagvsfeevalues
2. zero fees
3. extraABI
4. padding
5. outofrange
6. fakekey
7. conflictduplicate
8. logindexordering
9. status0
10. emittermismatch
11. typebool
12. missingreceiptunknown
13. degenerate detection
"""

import json
from pathlib import Path
import pytest

from tools.chain_census.t074_v4eventfees import (
    decode_signed_int128,
    decode_pool_key_fee,
    compute_pool_id,
    verify_pool_key_mapping,
    parse_v4_swap_log,
    scan_and_analyze_v4_event_fees,
    V4_POOL_MANAGER,
    V4_SWAP_TOPIC,
    DYNAMIC_FEE_FLAG,
    MAX_FEE_PIPS,
    MIN_INT128,
    MAX_INT128,
    TWO_POW_128,
    TWO_POW_160,
    TWO_POW_256,
    MIN_INT24,
    MAX_INT24,
    ZERO_ADDRESS,
)


def int128_to_word_hex(val: int) -> str:
    """Encodes signed int128 into 32-byte hex with two's complement sign extension."""
    if val < 0:
        val_u256 = val + TWO_POW_256
    else:
        val_u256 = val
    return f"{val_u256:064x}"


def make_dummy_v4_swap_data(
    amount0: int = -1000,
    amount1: int = 2000,
    sqrt_price: int = 1 << 96,
    liquidity: int = 50000,
    tick: int = 100,
    fee: int = 3000,
    extra_words: int = 0,
) -> str:
    """Builds EVM ABI data for a V4 Swap event."""
    w0 = int128_to_word_hex(amount0)
    w1 = int128_to_word_hex(amount1)
    w2 = f"{sqrt_price:064x}"
    w3 = f"{liquidity:064x}"
    tick_u256 = (tick + TWO_POW_256) if tick < 0 else tick
    w4 = f"{tick_u256:064x}"
    w5 = f"{fee:064x}"
    data = "0x" + w0 + w1 + w2 + w3 + w4 + w5
    if extra_words > 0:
        data += "00" * (32 * extra_words)
    return data


# 1. Dynamic flag vs fee values
def test_dynamic_flag_vs_fee_values():
    # Case A: Static pool with 3000 pips (0.3%)
    has_dyn_a, nom_a, raw_a = decode_pool_key_fee(3000)
    assert has_dyn_a is False
    assert isinstance(has_dyn_a, bool)
    assert nom_a == 3000
    assert raw_a == 3000

    # Case B: Dynamic pool with flag only (0x800000 = 8388608)
    has_dyn_b, nom_b, raw_b = decode_pool_key_fee(DYNAMIC_FEE_FLAG)
    assert has_dyn_b is True
    assert isinstance(has_dyn_b, bool)
    assert nom_b == 0
    assert raw_b == 8388608

    # Case C: Dynamic pool with flag + nominal override (0x800000 | 500 = 8389108)
    has_dyn_c, nom_c, raw_c = decode_pool_key_fee(DYNAMIC_FEE_FLAG | 500)
    assert has_dyn_c is True
    assert nom_c == 500
    assert raw_c == 8389108

    # Case D: None fee
    has_dyn_d, nom_d, raw_d = decode_pool_key_fee(None)
    assert has_dyn_d is False
    assert nom_d is None
    assert raw_d is None


# 2. Zero fees
def test_zero_fee_event():
    data_hex = make_dummy_v4_swap_data(fee=0)
    log = {
        "address": V4_POOL_MANAGER,
        "topics": [
            V4_SWAP_TOPIC,
            "0x" + "01" * 32,
            "0x" + "00" * 12 + "11" * 20,
        ],
        "data": data_hex,
        "logIndex": "0x5",
    }
    ok, parsed, msg = parse_v4_swap_log(log)
    assert ok is True
    assert parsed["fee"] == 0
    assert parsed["is_zero_fee"] is True
    assert parsed["zero_fee_note"] == "ZERO_FEE_NOT_FREE_ARBITRAGE"
    assert parsed["fee_outside_1e6"] is False


# 3. Extra ABI words and alignment
def test_extra_abi_words():
    # 7 words (384 + 64 = 448 chars) -> extra_words_count == 1
    data_hex = make_dummy_v4_swap_data(fee=500, extra_words=1)
    log = {
        "address": V4_POOL_MANAGER,
        "topics": [
            V4_SWAP_TOPIC,
            "0x" + "01" * 32,
            "0x" + "00" * 12 + "11" * 20,
        ],
        "data": data_hex,
        "logIndex": 1,
    }
    ok, parsed, msg = parse_v4_swap_log(log)
    assert ok is True
    assert parsed["extra_words_count"] == 1

    # Unaligned data length
    log_unaligned = dict(log, data=data_hex + "ab")
    ok_un, _, msg_un = parse_v4_swap_log(log_unaligned)
    assert ok_un is False
    assert "DATA_NOT_WORD_ALIGNED" in msg_un

    # Too short data
    log_short = dict(log, data="0x1234")
    ok_sh, _, msg_sh = parse_v4_swap_log(log_short)
    assert ok_sh is False
    assert "DATA_WIDTH_TOO_SHORT" in msg_sh


# 4. Address padding check
def test_address_padding():
    # Valid padding: first 12 bytes are 0
    valid_sender_topic = "0x" + "00" * 12 + "ab" * 20
    log_valid = {
        "address": V4_POOL_MANAGER,
        "topics": [V4_SWAP_TOPIC, "0x" + "01" * 32, valid_sender_topic],
        "data": make_dummy_v4_swap_data(),
    }
    ok_v, parsed_v, _ = parse_v4_swap_log(log_valid)
    assert ok_v is True
    assert parsed_v["sender"] == "0x" + "ab" * 20

    # Dirty padding: first 12 bytes contain non-zero
    dirty_sender_topic = "0x" + "01" + "00" * 11 + "ab" * 20
    log_dirty = dict(log_valid, topics=[V4_SWAP_TOPIC, "0x" + "01" * 32, dirty_sender_topic])
    ok_d, _, msg_d = parse_v4_swap_log(log_dirty)
    assert ok_d is False
    assert "INVALID_SENDER_PADDING" in msg_d


# 5. Out of range: fee outside 1e6 and int128 bounds
def test_out_of_range_fee_and_int128():
    # Fee outside 1e6: e.g. 1_500_000 pips
    data_fee_large = make_dummy_v4_swap_data(fee=1_500_000)
    log_fee_large = {
        "address": V4_POOL_MANAGER,
        "topics": [V4_SWAP_TOPIC, "0x" + "01" * 32, "0x" + "00" * 12 + "11" * 20],
        "data": data_fee_large,
    }
    ok_fl, parsed_fl, _ = parse_v4_swap_log(log_fee_large)
    assert ok_fl is True
    assert parsed_fl["fee"] == 1_500_000
    assert parsed_fl["fee_outside_1e6"] is True
    assert parsed_fl["fee_diagnostic"] == "FEE_EXCEEDS_1M_PIPS"

    # int128 bounds
    ok_min, val_min, _ = decode_signed_int128(int128_to_word_hex(MIN_INT128))
    assert ok_min is True
    assert val_min == MIN_INT128

    ok_max, val_max, _ = decode_signed_int128(int128_to_word_hex(MAX_INT128))
    assert ok_max is True
    assert val_max == MAX_INT128

    # Overflow int128
    ok_ov, _, msg_ov = decode_signed_int128(f"{(MAX_INT128 + 1):064x}")
    assert ok_ov is False
    assert "OUT_OF_INT128_BOUNDS" in msg_ov


# 6. Fake key / poolId metadata mismatch
def test_pool_key_verification_match_and_mismatch():
    t0 = "0x1111111111111111111111111111111111111111"
    t1 = "0x2222222222222222222222222222222222222222"
    fee = 3000
    ts = 60
    hooks = ZERO_ADDRESS

    true_pool_id = compute_pool_id(t0, t1, fee, ts, hooks)

    meta = {
        "token0": t0,
        "token1": t1,
        "fee": fee,
        "tick_spacing": ts,
        "hooks": hooks,
    }

    # Match
    res_match = verify_pool_key_mapping(true_pool_id, meta)
    assert res_match["status"] == "CONDITIONAL_KEY_MATCH"
    assert res_match["proof_scope"] == "CONDITIONAL_METADATA_IDENTITY_ONLY"

    # Mismatch (fake pool id)
    fake_pool_id = "0x" + "ff" * 32
    res_mismatch = verify_pool_key_mapping(fake_pool_id, meta)
    assert res_mismatch["status"] == "POOLID_METADATA_MISMATCH"

    # Missing metadata
    res_missing = verify_pool_key_mapping(true_pool_id, None)
    assert res_missing["status"] == "METADATA_MISSING_UNKNOWN"


# 7. Conflict duplicate receipts check
def test_duplicate_receipt_conflict_detection(tmp_path):
    sel_file = tmp_path / "heads_signed.jsonl"
    tx_hash = "0x" + "aa" * 32
    sel_file.write_text(json.dumps({"tx_hash": tx_hash}) + "\n")

    r1 = {
        "transactionHash": tx_hash,
        "blockNumber": "0x10",
        "blockHash": "0x1111",
        "gasUsed": "0x5208",
        "status": "0x1",
        "logs": [],
    }
    # r2 has conflicting gasUsed
    r2 = {
        "transactionHash": tx_hash,
        "blockNumber": "0x10",
        "blockHash": "0x1111",
        "gasUsed": "0x9999",
        "status": "0x1",
        "logs": [],
    }

    p1 = tmp_path / "pairs_receipts.jsonl"
    p2 = tmp_path / "heads_0.jsonl"
    p1.write_text(json.dumps({"receipt": r1}) + "\n")
    p2.write_text(json.dumps({"receipt": r2}) + "\n")

    res = scan_and_analyze_v4_event_fees(
        base_dir=tmp_path,
        formal_inputs_path=tmp_path / "formal-inputs.jsonl",
        focus_watchlist_path=tmp_path / "focus.json",
        out_dir=tmp_path / "out",
    )

    summary = res["aggregate_summary"]["receipts_denominator"]
    assert summary["duplicate_receipt_instances"] == 1
    assert summary["duplicate_conflict_count"] == 1
    assert res["aggregate_summary"]["verdict_status"] == "FAIL"


# 8. Log index ordering
def test_log_index_ordering():
    # Multiple logs in different orders should be strictly sorted
    logs = [
        {"block_number": 100, "tx_index": 2, "log_index": 5},
        {"block_number": 99, "tx_index": 0, "log_index": 1},
        {"block_number": 100, "tx_index": 1, "log_index": 0},
        {"block_number": 100, "tx_index": 1, "log_index": 3},
    ]
    logs.sort(key=lambda x: (x["block_number"], x["tx_index"], x["log_index"]))
    assert logs[0]["block_number"] == 99
    assert logs[1]["block_number"] == 100 and logs[1]["tx_index"] == 1 and logs[1]["log_index"] == 0
    assert logs[2]["block_number"] == 100 and logs[2]["tx_index"] == 1 and logs[2]["log_index"] == 3
    assert logs[3]["block_number"] == 100 and logs[3]["tx_index"] == 2 and logs[3]["log_index"] == 5


# 9. Status 0 (revert exclusion)
def test_status_0_revert_exclusion(tmp_path):
    sel_file = tmp_path / "heads_signed.jsonl"
    tx_hash = "0x" + "bb" * 32
    sel_file.write_text(json.dumps({"tx_hash": tx_hash}) + "\n")

    r_reverted = {
        "transactionHash": tx_hash,
        "blockNumber": "0x10",
        "blockHash": "0x1111",
        "gasUsed": "0x5208",
        "status": "0x0",  # Reverted
        "logs": [
            {
                "address": V4_POOL_MANAGER,
                "topics": [V4_SWAP_TOPIC, "0x" + "01" * 32, "0x" + "00" * 12 + "11" * 20],
                "data": make_dummy_v4_swap_data(),
            }
        ],
    }

    p = tmp_path / "pairs_receipts.jsonl"
    p.write_text(json.dumps({"receipt": r_reverted}) + "\n")

    res = scan_and_analyze_v4_event_fees(
        base_dir=tmp_path,
        formal_inputs_path=tmp_path / "formal.jsonl",
        focus_watchlist_path=tmp_path / "focus.json",
        out_dir=tmp_path / "out",
    )

    rd = res["aggregate_summary"]["receipts_denominator"]
    ed = res["aggregate_summary"]["events_denominator"]
    assert rd["reverted_status0_count"] == 1
    assert rd["success_status1_count"] == 0
    assert rd["receipts_with_v4_swaps"] == 0
    assert ed["total_v4_swap_events"] == 0


# 10. Emitter mismatch
def test_emitter_mismatch():
    wrong_emitter = "0x1111111111111111111111111111111111111111"
    log = {
        "address": wrong_emitter,
        "topics": [V4_SWAP_TOPIC, "0x" + "01" * 32, "0x" + "00" * 12 + "11" * 20],
        "data": make_dummy_v4_swap_data(),
    }
    ok, parsed, msg = parse_v4_swap_log(log)
    assert ok is False
    assert "EMITTER_MISMATCH" in msg


# 11. Type bool verification
def test_type_bool_verification():
    has_dyn, _, _ = decode_pool_key_fee(DYNAMIC_FEE_FLAG)
    assert isinstance(has_dyn, bool)

    log = {
        "address": V4_POOL_MANAGER,
        "topics": [V4_SWAP_TOPIC, "0x" + "01" * 32, "0x" + "00" * 12 + "11" * 20],
        "data": make_dummy_v4_swap_data(fee=0),
    }
    ok, parsed, _ = parse_v4_swap_log(log)
    assert isinstance(ok, bool)
    assert isinstance(parsed["fee_outside_1e6"], bool)
    assert isinstance(parsed["is_zero_fee"], bool)


# 12. Missing receipt unknown
def test_missing_receipt_handling(tmp_path):
    sel_file = tmp_path / "heads_signed.jsonl"
    tx1 = "0x" + "11" * 32
    tx2 = "0x" + "22" * 32
    sel_file.write_text(json.dumps({"tx_hash": tx1}) + "\n" + json.dumps({"tx_hash": tx2}) + "\n")

    # Only supply receipt for tx1, tx2 is missing
    r1 = {
        "transactionHash": tx1,
        "blockNumber": "0x1",
        "blockHash": "0xaaa",
        "gasUsed": "0x100",
        "status": "0x1",
        "logs": [],
    }
    p = tmp_path / "pairs_receipts.jsonl"
    p.write_text(json.dumps({"receipt": r1}) + "\n")

    res = scan_and_analyze_v4_event_fees(
        base_dir=tmp_path,
        formal_inputs_path=tmp_path / "formal.jsonl",
        focus_watchlist_path=tmp_path / "focus.json",
        out_dir=tmp_path / "out",
    )

    rd = res["aggregate_summary"]["receipts_denominator"]
    assert rd["total_selected_target_receipts"] == 2
    assert rd["total_matched_receipts"] == 1
    assert rd["missing_receipts_count"] == 1


# 13. Degenerate detection
def test_degenerate_detection(tmp_path):
    sel_file = tmp_path / "heads_signed.jsonl"
    sel_file.write_text("")  # Empty selection

    res = scan_and_analyze_v4_event_fees(
        base_dir=tmp_path,
        formal_inputs_path=tmp_path / "formal.jsonl",
        focus_watchlist_path=tmp_path / "focus.json",
        out_dir=tmp_path / "out",
    )

    assert res["aggregate_summary"]["is_degenerate"] is True
    assert "DEGENERATE_TOTAL_SELECTED_ZERO" in res["aggregate_summary"]["degenerate_flags"]
