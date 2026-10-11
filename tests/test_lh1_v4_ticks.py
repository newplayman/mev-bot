import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools" / "onchain_research"))
from lh1_v4_ticks import (decode_slot0, decode_tick_info, initialized_ticks,
                          decode_abi_string, price_tick_bounds, tick_bitmap_slot, tick_info_slot)


def test_slot0_decodes_signed_tick_and_fee_fields():
    tick = -123
    packed = (1 << 96) | ((1 << 24) + tick) << 160 | 7 << 184 | 3000 << 208
    decoded = decode_slot0("0x" + f"{packed:064x}")
    assert decoded == {"sqrt_price_x96": 1 << 96, "tick": tick,
                       "protocol_fee_raw": 7, "lp_fee_raw": 3000}


def test_tick_mapping_words_are_distinct_and_signed_mapping_keys():
    pool_id = "0x" + "11" * 32
    assert tick_bitmap_slot(pool_id, -1) != tick_bitmap_slot(pool_id, 1)
    assert tick_info_slot(pool_id, -60) != tick_info_slot(pool_id, 60)


def test_five_percent_tick_bounds_and_bitmap_expansion():
    lower, upper = price_tick_bounds(0)
    assert lower <= -512 and upper >= 487
    # In bitmap word 0, bit 0 is compressed tick zero; bit 1 is spacing*1.
    ticks = initialized_ticks({0: "0x" + f"{0b11:064x}"}, 10, -100, 100)
    assert ticks == [0, 10]


def test_tick_info_decodes_signed_liquidity_net():
    net = -7
    word = ((1 << 128) + net) << 128 | 99
    assert decode_tick_info("0x" + f"{word:064x}") == {"liquidity_gross": 99, "liquidity_net": -7}


def test_erc20_metadata_string_is_strict_and_unicode_aware():
    payload = b"USDG"
    encoded = "0x" + f"{32:064x}" + f"{len(payload):064x}" + payload.hex().ljust(64, "0")
    assert decode_abi_string(encoded) == "USDG"
    assert decode_abi_string("0x" + "00" * 64) is None
