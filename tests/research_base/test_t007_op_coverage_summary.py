import importlib.util
from pathlib import Path


MODULE_PATH = Path(__file__).parents[2] / "research" / "base" / "summarize_op_recent30d_r012.py"
spec = importlib.util.spec_from_file_location("t007_summary", MODULE_PATH)
t007_summary = importlib.util.module_from_spec(spec)
assert spec and spec.loader
spec.loader.exec_module(t007_summary)
SCANNER_PATH = Path(__file__).parents[2] / "research" / "base" / "scan_op_recent30d_r012.py"
scanner_spec = importlib.util.spec_from_file_location("t007_scanner", SCANNER_PATH)
t007_scanner = importlib.util.module_from_spec(scanner_spec)
assert scanner_spec and scanner_spec.loader
scanner_spec.loader.exec_module(t007_scanner)


def test_event_key_normalizes_hex_and_decimal_log_indexes():
    hex_row = {"pair": "0xAbC", "tx_hash": "0xDeF", "log_index": "0x02"}
    decimal_row = {"pair": "0xabc", "transaction_hash": "0xdef", "index": 2}
    assert t007_summary.event_key(hex_row) == t007_summary.event_key(decimal_row) == ("0xabc", "0xdef", 2)


def test_summary_deduplicates_overlap_but_preserves_cross_pair_transaction():
    rows = [
        {"pair": "0xaaa", "tx_hash": "0xtx1", "log_index": "0x01", "timestamp": 100,
         "block_hash": "0xblock", "topics": ["0xtopic"], "data": "0x01"},
        {"pair": "0xaaa", "tx_hash": "0xtx1", "log_index": 1, "timestamp": 100,
         "block_hash": "0xblock", "topics": ["0xtopic"], "data": "0x01"},
        {"pair": "0xbbb", "transaction_hash": "0xtx1", "index": 2, "timestamp": 100,
         "block_hash": "0xblock", "topics": ["0xtopic"], "data": "0x02"},
    ]
    out = t007_summary.summarize(rows, 100, 100)
    assert out["window_swap_rows_before_dedup"] == 3
    assert out["unique_event_keys_in_window"] == 2
    assert out["duplicate_event_keys_in_window"] == 1
    assert out["canonical_payload_conflict_count"] == 0
    assert out["unique_transactions_in_window"] == 1
    assert out["multi_pair_transactions_in_window"] == 1
    assert out["daily_utc"]["1970-01-01"]["unique_swap_events"] == 2


def test_repeated_cursor_guard_is_order_independent_and_does_not_flag_new_cursor():
    prior = t007_scanner.cursor_identity({"index": 50, "block_number": 123, "items_count": 50})
    assert t007_scanner.cursor_repeats({"items_count": 50, "block_number": 123, "index": 50}, [prior])
    assert not t007_scanner.cursor_repeats({"index": 51, "block_number": 122, "items_count": 50}, [prior])
