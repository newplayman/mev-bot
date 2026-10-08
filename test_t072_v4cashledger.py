"""
Unit tests for T072 signed Uniswap V4 cash asset ledger census.
Covers strict V4 decoding, Transfer decoding, duplicate failclosed identity,
manifest hashing, pool key verification, and population separation.
"""

import pytest
from pathlib import Path
import json
import tempfile
import shutil

from tools.chain_census.t072_v4cashledger import (
    decode_signed_int128_strict,
    compute_pool_id,
    parse_v4_swap_log,
    strict_parse_erc20_transfer,
    extract_erc20_transfers_and_burns,
    verify_pool_key_mapping,
    load_and_merge_pool_metadata,
    check_receipt_equality,
    audit_and_hash_source_files,
    scan_and_analyze_v4_ledger,
    V4_POOL_MANAGER,
    V4_SWAP_TOPIC,
    ERC20_TRANSFER_TOPIC,
    MIN_INT128,
    MAX_INT128,
    ZERO_ADDRESS,
    WETH_ADDRESS,
)


def make_v4_swap_hex(
    amount0: int = 1000,
    amount1: int = -2000,
    sqrt_price: int = 1 << 96,
    liquidity: int = 5000000,
    tick: int = 100,
    fee: int = 3000,
) -> str:
    # Word 0: amount0
    w0_int = amount0 if amount0 >= 0 else (amount0 + (1 << 256))
    w0 = f"{w0_int:064x}"

    # Word 1: amount1
    w1_int = amount1 if amount1 >= 0 else (amount1 + (1 << 256))
    w1 = f"{w1_int:064x}"

    # Word 2: sqrtPriceX96 (uint160)
    w2 = f"{sqrt_price:064x}"

    # Word 3: liquidity (uint128)
    w3 = f"{liquidity:064x}"

    # Word 4: tick (int24)
    w4_int = tick if tick >= 0 else (tick + (1 << 256))
    w4 = f"{w4_int:064x}"

    # Word 5: fee (uint24)
    w5 = f"{fee:064x}"

    return "0x" + w0 + w1 + w2 + w3 + w4 + w5


def test_signed_int128_bounds_and_sign_extension():
    # Valid positive
    ok, val, err = decode_signed_int128_strict("0" * 32 + f"{12345:032x}")
    assert ok and val == 12345

    # Valid negative (-1)
    ok, val, err = decode_signed_int128_strict("f" * 64)
    assert ok and val == -1

    # Valid bounds
    ok_min, val_min, _ = decode_signed_int128_strict("f" * 32 + f"{MIN_INT128 + (1 << 128):032x}")
    assert ok_min and val_min == MIN_INT128

    ok_max, val_max, _ = decode_signed_int128_strict("0" * 32 + f"{MAX_INT128:032x}")
    assert ok_max and val_max == MAX_INT128

    # Sign extension mismatch: positive number with non-zero high word
    bad_pos = "0" * 30 + "01" + "0" * 32
    ok_bp, _, err_bp = decode_signed_int128_strict(bad_pos)
    assert not ok_bp
    assert "SIGN_EXTENSION_INVALID_POSITIVE" in err_bp

    # Sign extension mismatch: negative number without all f high word
    bad_neg = "f" * 30 + "00" + "f" * 32
    ok_bn, _, err_bn = decode_signed_int128_strict(bad_neg)
    assert not ok_bn
    assert "SIGN_EXTENSION_INVALID_NEGATIVE" in err_bn


def test_malformed_extra_abi():
    valid_data = make_v4_swap_hex()
    # 7 words = 448 hex chars (extra ABI word appended)
    extra_abi_data = valid_data + "00" * 32

    log = {
        "address": V4_POOL_MANAGER,
        "topics": [
            V4_SWAP_TOPIC,
            "0x" + "aa" * 32,
            "0x" + "00" * 12 + "11" * 20,
        ],
        "data": extra_abi_data,
    }
    ok, parsed, err = parse_v4_swap_log(log)
    assert not ok
    assert "DATA_WIDTH_NOT_EXACT_6_WORDS" in err


def test_hex_and_invalid_emitter():
    # Non-hex characters in topics
    log_bad_topic = {
        "address": V4_POOL_MANAGER,
        "topics": [
            V4_SWAP_TOPIC,
            "0x" + "zz" * 32,
            "0x" + "00" * 12 + "11" * 20,
        ],
        "data": make_v4_swap_hex(),
    }
    ok, _, err = parse_v4_swap_log(log_bad_topic)
    assert not ok
    assert "INVALID_TOPIC_HEX" in err

    # Non-hex characters in data
    bad_data = make_v4_swap_hex()[:-2] + "qq"
    log_bad_data = {
        "address": V4_POOL_MANAGER,
        "topics": [
            V4_SWAP_TOPIC,
            "0x" + "aa" * 32,
            "0x" + "00" * 12 + "11" * 20,
        ],
        "data": bad_data,
    }
    ok2, _, err2 = parse_v4_swap_log(log_bad_data)
    assert not ok2
    assert "DATA_NOT_VALID_HEX" in err2

    # Invalid emitter address
    log_bad_emitter = {
        "address": "0x123",
        "topics": [
            V4_SWAP_TOPIC,
            "0x" + "aa" * 32,
            "0x" + "00" * 12 + "11" * 20,
        ],
        "data": make_v4_swap_hex(),
    }
    ok3, _, err3 = parse_v4_swap_log(log_bad_emitter)
    assert not ok3
    assert "INVALID_EMITTER_ADDRESS" in err3


def test_padding_validation():
    # Sender address padding in topic2 is not 12 zero bytes
    bad_sender_topic = "0x" + "00" * 11 + "01" + "11" * 20
    log = {
        "address": V4_POOL_MANAGER,
        "topics": [
            V4_SWAP_TOPIC,
            "0x" + "aa" * 32,
            bad_sender_topic,
        ],
        "data": make_v4_swap_hex(),
    }
    ok, _, err = parse_v4_swap_log(log)
    assert not ok
    assert "SENDER_ADDRESS_PADDING_NOT_ZERO" in err

    # Transfer address padding not zero
    bad_transfer = {
        "address": "0x" + "11" * 20,
        "topics": [
            ERC20_TRANSFER_TOPIC,
            "0x" + "00" * 11 + "01" + "22" * 20,
            "0x" + "00" * 12 + "33" * 20,
        ],
        "data": "0x" + f"{1000:064x}",
    }
    ok_tf, _, err_tf = strict_parse_erc20_transfer(bad_transfer)
    assert not ok_tf
    assert "FROM_ADDRESS_PADDING_NOT_ZERO" in err_tf

    # SqrtPrice high-word not zero
    bad_sqrt_data = make_v4_swap_hex()
    bad_sqrt_raw = bad_sqrt_data[2:]
    bad_sqrt_modified = bad_sqrt_raw[:128] + "01" + "00" * 11 + bad_sqrt_raw[152:]
    log_sqrt = {
        "address": V4_POOL_MANAGER,
        "topics": [
            V4_SWAP_TOPIC,
            "0x" + "aa" * 32,
            "0x" + "00" * 12 + "11" * 20,
        ],
        "data": "0x" + bad_sqrt_modified,
    }
    ok_s, _, err_s = parse_v4_swap_log(log_sqrt)
    assert not ok_s
    assert "SQRT_PRICE_HIGH_WORD_NOT_ZERO" in err_s


def test_typed_bool_malformed_type():
    # log is bool
    ok, _, err = parse_v4_swap_log(True)
    assert not ok and err == "UNKNOWN_MALFORMED_TYPE"

    # address is bool
    log_bool_addr = {
        "address": False,
        "topics": [V4_SWAP_TOPIC, "0x" + "00" * 32, "0x" + "00" * 32],
        "data": make_v4_swap_hex(),
    }
    ok2, _, err2 = parse_v4_swap_log(log_bool_addr)
    assert not ok2 and err2 == "UNKNOWN_MALFORMED_TYPE"

    # data is bool
    log_bool_data = {
        "address": V4_POOL_MANAGER,
        "topics": [V4_SWAP_TOPIC, "0x" + "00" * 32, "0x" + "00" * 32],
        "data": True,
    }
    ok3, _, err3 = parse_v4_swap_log(log_bool_data)
    assert not ok3 and err3 == "UNKNOWN_MALFORMED_TYPE"


def test_duplicate_changed_logs_failclosed():
    r1 = {
        "status": "0x1",
        "blockNumber": "0x10",
        "from": "0x" + "11" * 20,
        "to": "0x" + "22" * 20,
        "gasUsed": "0x5208",
        "effectiveGasPrice": "0x1",
        "logs": [{"logIndex": "0x0", "data": "0x12"}],
    }
    r2 = {
        "status": "0x1",
        "blockNumber": "0x10",
        "from": "0x" + "11" * 20,
        "to": "0x" + "22" * 20,
        "gasUsed": "0x5208",
        "effectiveGasPrice": "0x1",
        "logs": [{"logIndex": "0x0", "data": "0x99"}],  # differing logs, same gas
    }
    is_eq, mismatches = check_receipt_equality(r1, r2)
    assert not is_eq
    assert any("LOGS_CONTENT_MISMATCH" in m for m in mismatches)


def test_record_wrong_hash():
    # Intentionally mismatch computed id with pool_id
    meta = {
        "token0": "0x" + "11" * 20,
        "token1": "0x" + "22" * 20,
        "fee": 3000,
        "tick_spacing": 60,
        "hooks": ZERO_ADDRESS,
    }
    arbitrary_pool_id = "0x" + "ff" * 32
    res = verify_pool_key_mapping(arbitrary_pool_id, meta)
    assert res["status"] == "POOLID_METADATA_MISMATCH"
    assert res["proof_scope"] == "CONDITIONAL_KEY_MAPPING_ONLY"


def test_unknown_metadata_and_hook_missing():
    # None metadata
    res_none = verify_pool_key_mapping("0x" + "11" * 32, None)
    assert res_none["status"] == "METADATA_MISSING_UNKNOWN"

    # Missing hooks (must NOT default to zero address)
    meta_no_hook = {
        "token0": "0x" + "11" * 20,
        "token1": "0x" + "22" * 20,
        "fee": 3000,
        "tick_spacing": 60,
    }
    res_nohook = verify_pool_key_mapping("0x" + "11" * 32, meta_no_hook)
    assert res_nohook["status"] == "METADATA_INCOMPLETE_UNKNOWN"

    # Missing tick_spacing (must NOT default to 0)
    meta_no_tick = {
        "token0": "0x" + "11" * 20,
        "token1": "0x" + "22" * 20,
        "fee": 3000,
        "hooks": ZERO_ADDRESS,
    }
    res_notick = verify_pool_key_mapping("0x" + "11" * 32, meta_no_tick)
    assert res_notick["status"] == "METADATA_INCOMPLETE_UNKNOWN"


def test_status_0_revert_excluded():
    tmp_dir = Path(tempfile.mkdtemp(prefix="test_t072_status0_"))
    try:
        acc_path = tmp_dir / "actual_spray_accounting.json"
        heads_path = tmp_dir / "heads_signed.jsonl"
        receipts_path = tmp_dir / "test_receipts.jsonl"

        tx_revert = "0x" + "11" * 32
        heads_path.write_text(json.dumps({"tx_hash": tx_revert}) + "\n")

        valid_v4_log = {
            "address": V4_POOL_MANAGER,
            "topics": [
                V4_SWAP_TOPIC,
                "0x" + "aa" * 32,
                "0x" + "00" * 12 + "11" * 20,
            ],
            "data": make_v4_swap_hex(),
        }

        receipts_path.write_text(json.dumps({
            "receipt": {
                "transactionHash": tx_revert,
                "status": "0x0",  # Reverted!
                "logs": [valid_v4_log],
            }
        }) + "\n")

        acc_path.write_text(json.dumps({
            "source_files": [{"path": str(receipts_path), "sha256": "dummy", "bytes": receipts_path.stat().st_size}],
            "selected_transactions": 1,
            "strict_cash_unknown_reasons": {"v4_not_in_plain_strict_scope": 31},
        }))

        res = scan_and_analyze_v4_ledger(acc_path)
        verdict = res["verdict"]

        assert verdict["reverted_receipts"] == 1
        assert verdict["successful_receipts"] == 0
        assert verdict["discovered_v4_receipt_denominator"] == 0
        assert verdict["dataset_conserved"] is True
    finally:
        pass


def test_token_mix_and_multiasset_inventory():
    tok_a = "0x" + "aa" * 20
    tok_b = "0x" + "bb" * 20
    target_addr = "0x" + "ee" * 20
    user_addr = "0x" + "ff" * 20

    logs = [
        {
            "address": tok_a,
            "topics": [ERC20_TRANSFER_TOPIC, "0x" + "00" * 12 + user_addr[2:], "0x" + "00" * 12 + target_addr[2:]],
            "data": "0x" + f"{10000:064x}",
        },
        {
            "address": tok_b,
            "topics": [ERC20_TRANSFER_TOPIC, "0x" + "00" * 12 + target_addr[2:], "0x" + "00" * 12 + user_addr[2:]],
            "data": "0x" + f"{20000:064x}",
        },
    ]

    res = extract_erc20_transfers_and_burns(logs, target_contract=target_addr, tx_from=user_addr)
    assert res["has_multiasset_inventory"] is True
    assert res["automatic_pnl_possible"] is False
    assert res["automatic_pnl_exclusion_reason"] == "MULTI_ASSET_UNPRICED_OR_MISSING_INTERNAL_NATIVE_BALANCE"
    assert res["native_internal_balance"] == "UNKNOWN"


def test_native_unknown_and_burn_not_profit():
    user_addr = "0x" + "ff" * 20
    target_addr = "0x" + "ee" * 20

    logs = [
        {
            "address": WETH_ADDRESS,
            "topics": [ERC20_TRANSFER_TOPIC, "0x" + "00" * 12 + target_addr[2:], "0x" + "00" * 12 + ZERO_ADDRESS[2:]],
            "data": "0x" + f"{5000000000:064x}",
        }
    ]

    res = extract_erc20_transfers_and_burns(logs, target_contract=target_addr, tx_from=user_addr)
    assert res["weth_burn_raw"] == 5000000000
    assert res["weth_burn_note"] == "WETH_BURN_IS_NOT_NATIVE_PROFIT"
    assert res["native_internal_balance"] == "UNKNOWN"


def test_degeneracy_detection_empty_input():
    tmp_dir = Path(tempfile.mkdtemp(prefix="test_t072_degen_"))
    try:
        acc_path = tmp_dir / "actual_spray_accounting.json"
        empty_rec = tmp_dir / "empty.jsonl"
        empty_rec.write_text("")

        acc_path.write_text(json.dumps({
            "source_files": [{"path": str(empty_rec), "sha256": "dummy", "bytes": 0}],
            "selected_transactions": 0,
        }))

        res = scan_and_analyze_v4_ledger(acc_path)
        verdict = res["verdict"]

        assert "DEGENERATE_TOTAL_RECEIPTS_ZERO" in verdict["degenerate_flags"]
        assert "DEGENERATE_SUCCESS_RECEIPTS_ZERO" in verdict["degenerate_flags"]
        assert "DEGENERATE_V4_SUBSET_ZERO" in verdict["degenerate_flags"]
    finally:
        pass


def test_actual_dataset_counts_and_manifest_audit():
    base_art = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census")
    acc_p = base_art / "T006e_primary/actual_spray_accounting.json"
    formal_p = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/feed/T002-capture/formal-inputs.jsonl")
    focus_p = base_art / "T031_focus_inputs/tri3_focus_watchlist.json"

    if not acc_p.exists():
        pytest.skip("Actual dataset not present on disk")

    res = scan_and_analyze_v4_ledger(acc_p, formal_p, focus_p)
    verdict = res["verdict"]
    audit = res["input_manifest_audit"]

    # Manifest audit: all 16 files present and matched declared SHA-256
    assert audit["files_count"] == 16
    assert audit["all_declared_sha_matched"] is True

    # Exact raw receipt counts
    assert verdict["raw_receipt_lines_seen"] == 33509
    assert verdict["duplicate_receipt_instances"] == 0
    assert verdict["unique_matched_receipts"] == 32157
    assert verdict["reverted_receipts"] == 3827
    assert verdict["successful_receipts"] == 28330
    assert verdict["other_status_receipts"] == 0
    assert verdict["missing_receipts_count"] == 0
    assert verdict["dataset_conserved"] is True
    assert verdict["conservation_diff"] == 0

    # Distinct denominators
    assert verdict["discovered_v4_event_count"] == 38016
    assert verdict["discovered_v4_receipt_denominator"] == 22542
    assert verdict["discovered_v4_unique_pools_count"] == 923

    # Population separation vs original 31 cycle exclusions
    assert verdict["original_31_cycle_exclusions"] == 31
    assert verdict["population_difference"] == 22511
    assert pytest.approx(verdict["population_ratio"], 0.01) == 727.16

    # Quality and integrity checks
    assert verdict["int128_bounds_violations"] == 0
    assert verdict["extra_abi_words_detected"] == 0
    assert verdict["duplicate_inconsistencies"] == 0
    assert verdict["pool_key_conditional_matches"] == 3576
    assert verdict["pool_key_mismatches"] == 0
    assert verdict["pool_key_unknown"] == 34440
    assert verdict["degenerate_flags"] == []
