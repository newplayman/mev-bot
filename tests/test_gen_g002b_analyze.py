from tools.onchain_research.gen_g002b_analyze import (
    owned_pieces, contains_block, summarize_morpho_events, price_metadata_from_data,
    validate_daily_ranges, daily_data_coverage,
    usd_from_raw, decimal_add, token_in_scope,
)


def test_overlapping_resume_ranges_are_owned_once():
    records = [
        {'from_block': 10, 'to_block': 19, 'leaf_success': True},
        {'from_block': 15, 'to_block': 24, 'leaf_success': True},
        {'from_block': 25, 'to_block': 29, 'leaf_success': True},
    ]
    pieces = owned_pieces(records)
    assert pieces[0][1] == [(10, 19)]
    assert pieces[1][1] == [(20, 24)]
    assert pieces[2][1] == [(25, 29)]
    assert sum(hi - lo + 1 for _, spans in pieces for lo, hi in spans) == 20


def test_nonleaf_or_failed_ranges_are_not_analyzed():
    records = [
        {'from_block': 1, 'to_block': 100, 'leaf_success': False, 'split': True},
        {'from_block': 1, 'to_block': 49, 'leaf_success': True},
        {'from_block': 50, 'to_block': 100, 'leaf_success': False},
    ]
    pieces = owned_pieces(records)
    assert pieces == [(records[1], [(1, 49)])]
    assert contains_block(pieces[0][1], 49)
    assert not contains_block(pieces[0][1], 50)


def test_morpho_competitors_are_distinct_verified_callers_and_deduped_logs():
    from tools.onchain_research.gen_g002b_analyze import MORPHO, LIQUIDATE
    def topic(address): return "0x" + "0" * 24 + address[2:].rjust(40, "0")
    e = {"address": MORPHO, "topics": [LIQUIDATE, "0x"+"1"*64, topic("0x"+"a"*40), topic("0x"+"b"*40)],
         "blockHash": "0xabc", "logIndex": "0x1", "transactionHash": "0xtx", "blockNumber": "0x10"}
    bad = dict(e, topics=[LIQUIDATE, "0x"+"1"*64, "0x1"+"0"*63, topic("0x"+"b"*40)])
    result = summarize_morpho_events([e, e, bad])
    assert result["liquidation_events"] == 1
    assert result["transactions"] == 1
    assert result["unique_callers_competitors"] == 1
    assert result["sample_transactions"][0]["caller"] == "0x"+"a"*40


def test_price_metadata_is_address_keyed_and_missing_values_stay_unknown():
    data = {"tokens": [
        {"address": "0x"+"1"*40, "symbol": "SAME", "decimals": 6, "price_usd": 1.02,
         "metadata_consistent_across_returned_markets": True},
        {"address": "0x"+"2"*40, "symbol": "SAME", "decimals": None, "price_usd": 1,
         "metadata_consistent_across_returned_markets": False},
    ]}
    symbols, decimals, prices = price_metadata_from_data(data)
    assert symbols == {"0x"+"1"*40: "SAME"}
    assert decimals == {"0x"+"1"*40: 6}
    assert set(prices) == {"0x"+"1"*40}


def test_daily_partition_requires_exact_complete_block_coverage():
    ranges = [{"from_block": 10, "to_block": 14}, {"from_block": 15, "to_block": 20}]
    assert validate_daily_ranges(ranges, 10, 20)
    assert not validate_daily_ranges([ranges[0], {"from_block": 16, "to_block": 20}], 10, 20)
    assert not validate_daily_ranges(ranges, 9, 20)


def test_daily_data_coverage_distinguishes_unscanned_blocks_from_zero_flow():
    days = [
        {"utc_date": "2026-10-02", "from_block": 1, "to_block": 3},
        {"utc_date": "2026-10-03", "from_block": 4, "to_block": 6},
        {"utc_date": "2026-10-04", "from_block": 7, "to_block": 9},
    ]
    coverage = daily_data_coverage(days, [(1, 3), (4, 4), (8, 9)])
    assert coverage["2026-10-02"] == {"covered_blocks": 3, "total_blocks": 3, "day_coverage_complete": True}
    assert coverage["2026-10-03"] == {"covered_blocks": 1, "total_blocks": 3, "day_coverage_complete": False}
    assert coverage["2026-10-04"] == {"covered_blocks": 2, "total_blocks": 3, "day_coverage_complete": False}


def test_cross_day_priceable_delta_preserves_full_raw_integer_precision():
    decimals, price = 18, "0.34782263012446657"
    daily_raw = ["123456789012345678901234567890123456789", "987654321098765432109876543210987654321"]
    daily_usd = [usd_from_raw(raw, decimals, price) for raw in daily_raw]
    daily_total = decimal_add(daily_usd[0], daily_usd[1])
    window_total = usd_from_raw(str(sum(map(int, daily_raw))), decimals, price)
    assert daily_total == window_total


def test_all_transfer_scope_accepts_unlisted_standard_token_contracts():
    known_eight = {"0x" + "1" * 40}
    outside_eight = "0x" + "2" * 40
    assert not token_in_scope(outside_eight, known_eight, False)
    assert token_in_scope(outside_eight, known_eight, True)
