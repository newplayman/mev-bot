from research.base.analyze_op_t007 import strict_sender_row, threshold_timestamp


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
