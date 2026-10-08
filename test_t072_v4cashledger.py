"""
Unit and regression tests for T072 V4 Cash Asset Ledger Exposure Census.
Covers:
- signed bounds (int128 boundaries, overflow, underflow)
- type bool and strict field checking
- status 0 (revert exclusion)
- extra ABI / padding and data width validation
- duplicate tx identity and consistency checks
- token mix and multi-asset inventory
- native balance unknown
- WETH burn not native profit
- poolid metadata mismatch vs conditional key mapping vs missing unknown
- missing receipt handling (explicit UNKNOWN, no fake count)
- actual dataset counts conservation & separate population from 31
- degeneracy detection
"""

import pytest
from pathlib import Path
import json
from tools.chain_census.t072_v4cashledger import (
    decode_signed_int128,
    compute_pool_id,
    parse_v4_swap_log,
    verify_pool_key_mapping,
    extract_erc20_transfers_and_burns,
    scan_and_analyze_v4_ledger,
    MIN_INT128,
    MAX_INT128,
    TWO_POW_128,
    TWO_POW_256,
    V4_POOL_MANAGER,
    V4_SWAP_TOPIC,
    ERC20_TRANSFER_TOPIC,
    ZERO_ADDRESS,
    WETH_ADDRESS,
)


def int128_to_word_hex(val: int) -> str:
    """Helper to encode a signed int128 to 32-byte hex with proper sign extension."""
    if val < 0:
        val_u256 = val + TWO_POW_256
    else:
        val_u256 = val
    return f"{val_u256:064x}"


# 1. Signed Bounds
def test_signed_int128_bounds_valid():
    # Min bound: -2^127
    hex_min = int128_to_word_hex(MIN_INT128)
    ok_min, val_min, msg_min = decode_signed_int128(hex_min)
    assert ok_min is True
    assert isinstance(ok_min, bool)
    assert val_min == MIN_INT128
    assert msg_min == "OK"

    # Max bound: 2^127 - 1
    hex_max = int128_to_word_hex(MAX_INT128)
    ok_max, val_max, msg_max = decode_signed_int128(hex_max)
    assert ok_max is True
    assert val_max == MAX_INT128
    assert msg_max == "OK"

    # Zero
    ok_zero, val_zero, _ = decode_signed_int128("0" * 64)
    assert ok_zero is True
    assert val_zero == 0

    # Negative one (-1)
    ok_neg1, val_neg1, _ = decode_signed_int128("f" * 64)
    assert ok_neg1 is True
    assert val_neg1 == -1


def test_signed_int128_bounds_overflow():
    # Value MAX_INT128 + 1: 0x0000...0080000000000000000000000000000000
    overflow_val = MAX_INT128 + 1
    hex_overflow = f"{overflow_val:064x}"
    ok, val, msg = decode_signed_int128(hex_overflow)
    assert ok is False
    assert "OUT_OF_INT128_BOUNDS" in msg

    # Value MIN_INT128 - 1
    underflow_val = MIN_INT128 - 1
    underflow_u256 = underflow_val + TWO_POW_256
    hex_underflow = f"{underflow_u256:064x}"
    ok_u, val_u, msg_u = decode_signed_int128(hex_underflow)
    assert ok_u is False
    assert "OUT_OF_INT128_BOUNDS" in msg_u

    # Bad length
    ok_len, _, msg_len = decode_signed_int128("00" * 31)
    assert ok_len is False
    assert "INVALID_WORD_LENGTH" in msg_len


# 2. Type Bool and Strict Field Checking
def test_v4_swap_log_type_bool_and_strict_fields():
    # Valid log
    dummy_pool_id = "0x" + "11" * 32
    dummy_sender = "0x" + "00" * 12 + "aa" * 20
    data_words = [
        int128_to_word_hex(-1000000),      # amount0
        int128_to_word_hex(995000),        # amount1
        f"{1 << 96:064x}",                 # sqrtPriceX96
        f"{5000:064x}",                    # liquidity
        int128_to_word_hex(100),           # tick
        f"{3000:064x}",                    # fee
    ]
    valid_data = "0x" + "".join(data_words)
    valid_log = {
        "address": V4_POOL_MANAGER,
        "topics": [V4_SWAP_TOPIC, dummy_pool_id, dummy_sender],
        "data": valid_data,
        "logIndex": "0x5",
    }
    is_valid, parsed, err = parse_v4_swap_log(valid_log)
    assert is_valid is True
    assert isinstance(is_valid, bool)
    assert parsed is not None
    assert parsed["amount0"] == -1000000
    assert parsed["amount1"] == 995000
    assert parsed["fee"] == 3000
    assert parsed["sender"] == "0x" + "aa" * 20

    # Wrong emitter
    bogus_log = dict(valid_log, address="0x" + "99" * 20)
    is_valid_bogus, _, err_bogus = parse_v4_swap_log(bogus_log)
    assert is_valid_bogus is False
    assert isinstance(is_valid_bogus, bool)
    assert "EMITTER_MISMATCH" in err_bogus

    # Wrong topic count
    short_topics_log = dict(valid_log, topics=[V4_SWAP_TOPIC, dummy_pool_id])
    is_valid_st, _, err_st = parse_v4_swap_log(short_topics_log)
    assert is_valid_st is False
    assert "TOPIC_COUNT_MISMATCH" in err_st

    # Wrong topic0
    wrong_topic_log = dict(valid_log, topics=["0x" + "22" * 32, dummy_pool_id, dummy_sender])
    is_valid_wt, _, err_wt = parse_v4_swap_log(wrong_topic_log)
    assert is_valid_wt is False
    assert "TOPIC0_MISMATCH" in err_wt


# 3. Status 0 (Reverts Excluded)
def test_status_0_revert_excluded(tmp_path):
    th = "0x" + "44" * 32
    r_revert = {
        "transactionHash": th,
        "blockHash": "0x" + "bb" * 32,
        "gasUsed": "0x5208",
        "status": "0x0",
        "logs": [
            {
                "address": V4_POOL_MANAGER,
                "topics": [V4_SWAP_TOPIC, "0x" + "11" * 32, "0x" + "00" * 12 + "aa" * 20],
                "data": "0x" + "".join([int128_to_word_hex(1)] * 6),
            }
        ]
    }
    # Write synthetic fixtures
    acc_file = tmp_path / "actual_spray_accounting.json"
    acc_file.write_text(json.dumps({
        "selected_transactions": 1,
        "strict_cash_unknown_reasons": {"v4_not_in_plain_strict_scope": 31},
    }))
    heads_file = tmp_path / "heads_signed.jsonl"
    heads_file.write_text(json.dumps({"tx_hash": th}) + "\n")
    receipts_file = tmp_path / "pairs_receipts.jsonl"
    receipts_file.write_text(json.dumps({"receipt": r_revert}) + "\n")

    res = scan_and_analyze_v4_ledger(acc_file, formal_inputs_path=None, out_dir=tmp_path / "out")
    assert res["conservation_accounting"]["reverted_status0"] == 1
    assert res["conservation_accounting"]["success_status1"] == 0
    assert res["v4_swaps_and_key_verification"]["total_v4_receipts_in_window"] == 0
    assert res["conservation_accounting"]["conservation_check_passed"] is True


# 4. Extra ABI and Padding Checks
def test_extra_abi_and_padding():
    dummy_pool_id = "0x" + "11" * 32
    dummy_sender = "0x" + "00" * 12 + "aa" * 20
    six_words = [int128_to_word_hex(1)] * 6
    
    # 7 words: 1 extra word
    seven_words_data = "0x" + "".join(six_words) + f"{999:064x}"
    log_extra = {
        "address": V4_POOL_MANAGER,
        "topics": [V4_SWAP_TOPIC, dummy_pool_id, dummy_sender],
        "data": seven_words_data,
    }
    ok_ext, parsed_ext, _ = parse_v4_swap_log(log_extra)
    assert ok_ext is True
    assert parsed_ext["extra_words_count"] == 1

    # Not word-aligned (e.g. odd length)
    bad_align_log = dict(log_extra, data=seven_words_data + "a")
    ok_align, _, err_align = parse_v4_swap_log(bad_align_log)
    assert ok_align is False
    assert "DATA_NOT_WORD_ALIGNED" in err_align

    # Too short (< 384 hex chars)
    too_short_log = dict(log_extra, data="0x" + "".join(six_words[:5]))
    ok_short, _, err_short = parse_v4_swap_log(too_short_log)
    assert ok_short is False
    assert "DATA_WIDTH_TOO_SHORT" in err_short


# 5. Duplicate Tx Identity and Inconsistency
def test_duplicate_tx_consistency(tmp_path):
    th = "0x" + "55" * 32
    r1 = {
        "transactionHash": th,
        "blockHash": "0x" + "aa" * 32,
        "gasUsed": "0x1000",
        "status": "0x1",
        "logs": [],
    }
    # Duplicate with same fields
    r2 = dict(r1)
    # Duplicate with conflicting gasUsed
    r3 = dict(r1, gasUsed="0x2000")

    acc_file = tmp_path / "actual_spray_accounting.json"
    acc_file.write_text(json.dumps({"selected_transactions": 1}))
    heads_file = tmp_path / "heads_signed.jsonl"
    heads_file.write_text(json.dumps({"tx_hash": th}) + "\n")
    receipts_file = tmp_path / "pairs_receipts.jsonl"
    receipts_file.write_text(
        json.dumps({"receipt": r1}) + "\n" +
        json.dumps({"receipt": r2}) + "\n" +
        json.dumps({"receipt": r3}) + "\n"
    )

    res = scan_and_analyze_v4_ledger(acc_file, out_dir=tmp_path / "out")
    assert res["conservation_accounting"]["duplicate_receipt_instances"] == 2
    assert res["verdict"]["duplicate_inconsistencies"] == 1
    assert res["conservation_accounting"]["unique_selected_matched"] == 1


# 6. Token Mix and Multi-Asset Inventory
def test_token_mix_and_multiasset_inventory():
    target_contract = "0x" + "aa" * 20
    tx_from = "0x" + "bb" * 20
    tokA = "0x" + "10" * 20
    tokB = "0x" + "20" * 20

    logs = [
        # tokA transferred to target
        {
            "address": tokA,
            "topics": [ERC20_TRANSFER_TOPIC, "0x" + "00" * 12 + "cc" * 20, "0x" + "00" * 12 + "aa" * 20],
            "data": f"{1000:064x}",
        },
        # tokB transferred from target
        {
            "address": tokB,
            "topics": [ERC20_TRANSFER_TOPIC, "0x" + "00" * 12 + "aa" * 20, "0x" + "00" * 12 + "dd" * 20],
            "data": f"{500:064x}",
        },
    ]

    res = extract_erc20_transfers_and_burns(logs, target_contract, tx_from)
    assert res["target_balance_deltas"][tokA] == 1000
    assert res["target_balance_deltas"][tokB] == -500
    assert res["has_multiasset_inventory"] is True
    assert res["automatic_pnl_possible"] is False
    assert res["automatic_pnl_exclusion_reason"] == "MULTI_ASSET_UNPRICED_OR_MISSING_INTERNAL_NATIVE_BALANCE"


# 7. Native Unknown and WETH Burn Not Profit
def test_native_unknown_and_burn_not_profit():
    target = "0x" + "aa" * 20
    tx_from = "0x" + "bb" * 20
    logs = [
        # WETH burn
        {
            "address": WETH_ADDRESS,
            "topics": [ERC20_TRANSFER_TOPIC, "0x" + "00" * 12 + "aa" * 20, "0x" + "00" * 12 + "00" * 20],
            "data": f"{10**18:064x}",
        }
    ]
    res = extract_erc20_transfers_and_burns(logs, target, tx_from)
    assert res["burns_by_token"][WETH_ADDRESS] == 10**18
    assert res["weth_burn_raw"] == 10**18
    assert res["weth_burn_note"] == "WETH_BURN_IS_NOT_NATIVE_PROFIT"
    assert res["native_internal_balance"] == "UNKNOWN"


# 8. PoolId Metadata Mismatch vs Conditional Key Mapping vs Missing
def test_pool_key_verification():
    c0 = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"
    c1 = "0x9fa1c5e90a11294f83a9f135b81ad1b537a5ffdc"
    fee = 42210
    tick_spacing = 422
    hooks = ZERO_ADDRESS
    expected_id = compute_pool_id(c0, c1, fee, tick_spacing, hooks)

    # 1. Match
    meta_ok = {
        "token0": c0,
        "token1": c1,
        "fee": fee,
        "tick_spacing": tick_spacing,
        "hooks": hooks,
    }
    res_ok = verify_pool_key_mapping(expected_id, meta_ok)
    assert res_ok["status"] == "CONDITIONAL_KEY_MATCH"
    assert res_ok["proof_scope"] == "CONDITIONAL_KEY_MAPPING_ONLY"

    # 2. Mismatch (different fee)
    meta_mismatch = dict(meta_ok, fee=3000)
    res_mis = verify_pool_key_mapping(expected_id, meta_mismatch)
    assert res_mis["status"] == "POOLID_METADATA_MISMATCH"

    # 3. Missing metadata
    res_none = verify_pool_key_mapping(expected_id, None)
    assert res_none["status"] == "METADATA_MISSING_UNKNOWN"


# 9. Missing Receipt Unknown Handling
def test_missing_receipt_handling(tmp_path):
    th_present = "0x" + "11" * 32
    th_missing = "0x" + "22" * 32

    acc_file = tmp_path / "actual_spray_accounting.json"
    acc_file.write_text(json.dumps({"selected_transactions": 2}))
    heads_file = tmp_path / "heads_signed.jsonl"
    heads_file.write_text(
        json.dumps({"tx_hash": th_present}) + "\n" +
        json.dumps({"tx_hash": th_missing}) + "\n"
    )
    receipts_file = tmp_path / "pairs_receipts.jsonl"
    receipts_file.write_text(
        json.dumps({"receipt": {"transactionHash": th_present, "status": "0x1", "logs": []}}) + "\n"
    )

    res = scan_and_analyze_v4_ledger(acc_file, out_dir=tmp_path / "out")
    assert res["verdict"]["missing_receipts_count"] == 1
    assert res["conservation_accounting"]["unique_selected_matched"] == 1


# 10. Actual Dataset Conservation & Population Separation
def test_actual_dataset_counts_and_population_separation():
    base_art = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census")
    acc_p = base_art / "T006e_primary/actual_spray_accounting.json"
    formal_p = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/feed/T002-capture/formal-inputs.jsonl")
    
    if not acc_p.exists():
        pytest.skip("Actual dataset accounting file not present in this test environment")

    res = scan_and_analyze_v4_ledger(acc_p, formal_p, out_dir=None)

    # 1. Dataset conservation check
    c = res["conservation_accounting"]
    assert c["conservation_check_passed"] is True
    assert c["unique_selected_matched"] == 32157
    assert c["reverted_status0"] == 3827
    assert c["success_status1"] == 28330
    assert c["status_other"] == 0
    assert c["reverted_status0"] + c["success_status1"] + c["status_other"] == c["unique_selected_matched"]

    # 2. Population separation check (not same counter as 31)
    p = res["population_separation"]
    assert p["discovered_v4_receipt_denominator"] == 22542
    assert p["original_31_cycle_exclusions"] == 31
    assert p["difference_count"] == 22511
    assert p["discovered_v4_receipt_denominator"] != p["original_31_cycle_exclusions"]

    # 3. Dynamic statement assembled without hardcoded conclusions
    v = res["verdict"]
    assert "数据守恒状态=守恒(差值0)" in v["dynamic_summary_statement"]
    assert "独立发现V4收据分母=22542" in v["dynamic_summary_statement"]
    assert "原始31排除数=31" in v["dynamic_summary_statement"]


# 11. Degeneracy Detection on Empty Inputs
def test_degeneracy_detection_empty_input(tmp_path):
    acc_file = tmp_path / "actual_spray_accounting.json"
    acc_file.write_text(json.dumps({"selected_transactions": 0}))
    heads_file = tmp_path / "heads_signed.jsonl"
    heads_file.write_text("")
    receipts_file = tmp_path / "pairs_receipts.jsonl"
    receipts_file.write_text("")

    res = scan_and_analyze_v4_ledger(acc_file, out_dir=tmp_path / "out")
    v = res["verdict"]
    assert "DEGENERATE_TOTAL_RECEIPTS_ZERO" in v["degenerate_flags"]
    assert "DEGENERATE_SUCCESS_RECEIPTS_ZERO" in v["degenerate_flags"]
    assert "DEGENERATE_V4_SUBSET_ZERO" in v["degenerate_flags"]
