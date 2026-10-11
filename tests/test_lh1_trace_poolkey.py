import sys
from pathlib import Path
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools" / "onchain_research"))
from keccak_topic import keccak256
from lh1_trace_poolkey import (
    POOL_MANAGER,
    SWAP_SELECTOR,
    extract_poolkey_from_input,
    extract_trace_v4_swaps,
    identify_trace_sell_leg,
    make_pool_binding_from_trace,
    parse_balance_delta,
)


def _pad_word(val_hex: str) -> str:
    return val_hex.zfill(64)


def _address_word(addr: str) -> str:
    raw = addr[2:] if addr.startswith("0x") else addr
    return "0" * 24 + raw.lower()


def _int24_word(val: int) -> str:
    if val < 0:
        val = (1 << 256) + val
    return f"{val:064x}"


def test_extract_poolkey_from_input_valid():
    c0 = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"
    c1 = "0xca9c78dd337a67f6e0077f65f5e9218719d30edf"
    fee = 9000
    ts = 90
    hooks = "0x0000000000000000000000000000000000000000"

    raw_hex = (
        _address_word(c0)
        + _address_word(c1)
        + f"{fee:064x}"
        + _int24_word(ts)
        + _address_word(hooks)
    )

    result = extract_poolkey_from_input(raw_hex)
    assert result["currency0"] == c0
    assert result["currency1"] == c1
    assert result["fee_raw"] == fee
    assert result["tick_spacing"] == ts
    assert result["hooks"] == hooks
    assert result["pool_id"] == "0x0d662a58507a46cd6a22632228306dc0d9c26f5fce90c37ced3b8358db33deb3"


def test_extract_poolkey_rejects_reversed_currencies():
    c0 = "0xca9c78dd337a67f6e0077f65f5e9218719d30edf"
    c1 = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"
    raw_hex = (
        _address_word(c0)
        + _address_word(c1)
        + f"{9000:064x}"
        + _int24_word(90)
        + _address_word("0x" + "00" * 20)
    )
    with pytest.raises(ValueError, match="currencies out of order"):
        extract_poolkey_from_input(raw_hex)


def test_extract_poolkey_rejects_bad_padding():
    c0 = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"
    c1 = "0xca9c78dd337a67f6e0077f65f5e9218719d30edf"
    bad_c0_word = "1" * 24 + c0[2:]
    raw_hex = (
        bad_c0_word
        + _address_word(c1)
        + f"{9000:064x}"
        + _int24_word(90)
        + _address_word("0x" + "00" * 20)
    )
    with pytest.raises(ValueError, match="noncanonical currency0 address padding"):
        extract_poolkey_from_input(raw_hex)


def test_extract_poolkey_rejects_short_input():
    with pytest.raises(ValueError, match="input too short"):
        extract_poolkey_from_input("1234")


def test_parse_balance_delta():
    a0 = 194545743
    a1 = -817207155
    a0_u = a0 & ((1 << 128) - 1)
    a1_u = a1 & ((1 << 128) - 1)
    out_hex = f"0x{a0_u:032x}{a1_u:032x}"
    p0, p1 = parse_balance_delta(out_hex)
    assert p0 == a0
    assert p1 == a1


def test_extract_trace_v4_swaps_recursive():
    c0 = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"
    c1 = "0xca9c78dd337a67f6e0077f65f5e9218719d30edf"
    raw_key = (
        _address_word(c0)
        + _address_word(c1)
        + f"{9000:064x}"
        + _int24_word(90)
        + _address_word("0x" + "00" * 20)
    )
    call_tree = {
        "type": "CALL",
        "to": "0x" + "11" * 20,
        "input": "0x12345678",
        "calls": [
            {
                "type": "CALL",
                "to": POOL_MANAGER,
                "input": SWAP_SELECTOR + raw_key + "00" * 96,
                "output": "0x" + f"{100:032x}" + f"{(-200 & ((1<<128)-1)):032x}",
            },
            {
                "type": "CALL",
                "to": "0x" + "22" * 20,
                "input": "0x",
                "calls": [
                    {
                        "type": "CALL",
                        "to": POOL_MANAGER,
                        "input": SWAP_SELECTOR + "1234",
                        "output": "0x",
                    }
                ],
            },
        ],
    }
    swaps = extract_trace_v4_swaps(call_tree)
    assert len(swaps) == 1
    assert swaps[0]["pool_id"] == "0x0d662a58507a46cd6a22632228306dc0d9c26f5fce90c37ced3b8358db33deb3"
    assert swaps[0]["amount0"] == 100
    assert swaps[0]["amount1"] == -200


def test_sample1_balance_delta_and_swap_event_sign_convention():
    """Lock BalanceDelta and Swap event caller-perspective sign convention using Sample 1 original values:
    amount0 (USDG) = +329,987,641 (positive = caller received USDG)
    amount1 (NET)  = -1,641,752,308 (negative = caller paid NET)
    -> Caller sold 1.641752308 NET and received 329.987641 USDG (sell leg).
    """
    # Sample 1 BalanceDelta output hex from trace/call
    a0 = 329987641
    a1 = -1641752308
    a0_u = a0 & ((1 << 128) - 1)
    a1_u = a1 & ((1 << 128) - 1)
    out_hex = f"0x{a0_u:032x}{a1_u:032x}"
    p0, p1 = parse_balance_delta(out_hex)
    assert p0 == a0 == 329987641
    assert p1 == a1 == -1641752308

    # Swapper perspective:
    # Negative delta means caller pays into pool (sold).
    # Positive delta means caller receives from pool (bought).
    swaps = [
        {
            "currency0": "0x5fc5360d0400a0fd4f2af552add042d716f1d168",  # USDG
            "currency1": "0xca9c78dd337a67f6e0077f65f5e9218719d30edf",  # NET
            "amount0": p0,
            "amount1": p1,
            "pool_id": "0x0d662a58507a46cd6a22632228306dc0d9c26f5fce90c37ced3b8358db33deb3",
        }
    ]
    leg = identify_trace_sell_leg(swaps)
    assert leg is not None
    assert leg["sold_asset"] == "0xca9c78dd337a67f6e0077f65f5e9218719d30edf"
    assert leg["sold_amount"] == 1641752308
    assert leg["sold_side"] == "currency1"
    assert leg["bought_asset"] == "0x5fc5360d0400a0fd4f2af552add042d716f1d168"
    assert leg["bought_amount"] == 329987641


def test_identify_sell_leg_criteria():
    """Verify sell leg criteria:
    1. Selling NET -> USDG is recognized as sell leg.
    2. Buying wsNET (e.g. sample 2 amount0 = -6424534581782191 to pool -> caller received wsNET) is NOT a sell leg.
    """
    net = "0xca9c78dd337a67f6e0077f65f5e9218719d30edf"
    usdg = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"
    wsnet = "0x63c12667638f2ae6fc6ae09b43d98ec84a8586ea"
    shroom = "0xab093def657f15df31b33922a95e047add645b29"

    # Selling NET for USDG (caller pays NET: amount1 = -100, receives USDG: amount0 = +50)
    sell_swap = {
        "currency0": usdg,
        "currency1": net,
        "amount0": 50,
        "amount1": -100,
        "pool_id": "0x0d",
    }
    leg = identify_trace_sell_leg([sell_swap])
    assert leg is not None
    assert leg["sold_asset"] == net
    assert leg["sold_amount"] == 100

    # Buying wsNET (Sample 2: caller receives wsNET amount0 = +6424534581782191, caller pays SHROOM amount1 = -650...)
    # In Sample 2 Swap event, caller paid SHROOM (amount1 > 0 pool perspective? Caller perspective amount0 = +6.42e15 wsNET received, amount1 = -6.5e20 SHROOM paid)
    # If caller bought wsNET (amount0 > 0 received wsNET, amount1 < 0 paid other token):
    buy_wsnet_swap = {
        "currency0": wsnet,
        "currency1": shroom,
        "amount0": 6424534581782191,  # caller received wsNET
        "amount1": -650050173672884315901,  # caller paid SHROOM
        "pool_id": "0x48",
    }
    # This must NOT be recognized as a sell leg
    assert identify_trace_sell_leg([buy_wsnet_swap]) is None


def test_make_pool_binding_from_trace_valid_and_keccak_rejection():
    c0 = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"
    c1 = "0xca9c78dd337a67f6e0077f65f5e9218719d30edf"
    raw_key = (
        _address_word(c0)
        + _address_word(c1)
        + f"{9000:064x}"
        + _int24_word(90)
        + _address_word("0x" + "00" * 20)
    )
    pool_info = extract_poolkey_from_input(raw_key)
    
    binding = make_pool_binding_from_trace(
        pool_info=pool_info,
        tx_hash="0x" + "11" * 32,
        block_number=100,
        block_hash="0x" + "22" * 32,
        transaction_index=1,
    )
    assert binding["canonical_status"] == "VERIFIED"
    assert binding["binding_source"] == "TRACE_POOLKEY_KECCAK"
    assert binding["pool_id"] == "0x0d662a58507a46cd6a22632228306dc0d9c26f5fce90c37ced3b8358db33deb3"

    pool_info_tampered = dict(pool_info)
    pool_info_tampered["pool_id"] = "0x" + "ff" * 32
    with pytest.raises(ValueError, match="keccak mismatch"):
        make_pool_binding_from_trace(
            pool_info=pool_info_tampered,
            tx_hash="0x" + "11" * 32,
            block_number=100,
            block_hash="0x" + "22" * 32,
            transaction_index=1,
        )
