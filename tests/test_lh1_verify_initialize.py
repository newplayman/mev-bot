import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools" / "onchain_research"))
from lh1_verify_initialize import verify_row


def test_initialize_identity_requires_blockhash_number_and_transaction_index():
    h = "0x" + "aa" * 32
    t0, t1 = "0x" + "11" * 32, "0x" + "22" * 32
    row = {"block_number": 10, "block_hash": h, "transaction_hash": t1, "transaction_index": 1}
    header = {"number": "0xa", "hash": h, "transactions": [t0, t1]}
    assert verify_row(row, header)["canonical_status"] == "VERIFIED"
    header["transactions"][1] = t0
    assert verify_row(row, header)["canonical_status"] == "MISMATCH"
    header["transactions"][1] = t1
    header["hash"] = "0x" + "bb" * 32
    assert verify_row(row, header)["canonical_status"] == "MISMATCH"


def test_missing_header_is_unknown_not_a_match():
    row = {"block_number": 10, "block_hash": "0x" + "aa" * 32,
           "transaction_hash": "0x" + "22" * 32, "transaction_index": 1}
    assert verify_row(row, None)["canonical_status"] == "UNKNOWN"
