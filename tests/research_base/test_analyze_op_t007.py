from research.base.analyze_op_t007 import gross_margin_meets, strict_sender_row, threshold_timestamp, within_window


def test_integer_second_threshold_is_first_tick_below_target():
    # 10 * 100 / elapsed <= 333 first holds at elapsed=3 (floor=333).
    at = threshold_timestamp(1000, 100, 10, 333)
    assert at == 1003
    assert (10 * 100) // (at - 1000) <= 333
    assert (10 * 100) // (at - 1 - 1000) > 333


def test_strict_sender_requires_complete_transfer_and_fee_evidence():
    row = {
        "sender_WETH_net_matches_pair_spread": True,
        "sender_direct_other_erc20_deltas_raw": {},
        "tx_value_native_raw": 0,
        "token_transfers_overflow": False,
        "is_pending_update": False,
        "status": "ok",
        "fee_matches_gas_plus_l1": True,
    }
    assert strict_sender_row(row)
    row["token_transfers_overflow"] = True
    assert not strict_sender_row(row)


def test_frozen_window_is_inclusive_but_rejects_later_rows():
    start, end = 100, 200
    assert within_window("1970-01-01T00:01:40Z", start, end)
    assert within_window("1970-01-01T00:03:20Z", start, end)
    assert not within_window("1970-01-01T00:03:21Z", start, end)


def test_gross_margin_below_target_has_no_optimistic_candidate():
    assert not gross_margin_meets(amount_out=1000, amount_in=950, target=100)
    assert gross_margin_meets(amount_out=1000, amount_in=900, target=100)
