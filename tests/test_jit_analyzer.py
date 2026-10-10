import pytest
import os
import json
import tempfile
from tools.onchain_research.jit_analyzer import (
    to_signed,
    parse_v4_mod_liq,
    parse_v4_swap,
    parse_v3_mint,
    parse_v3_burn,
    parse_v3_swap,
    analyze_jit,
    generate_report_md,
    TRUSTED_RH_V4_POOL_MANAGER,
    V3_MINT,
    V3_BURN,
    V3_SWAP,
    V4_SWAP,
    V4_MOD_LIQ,
    ERC20_TRANSFER
)

def make_v4_mod_liq_data(t_lower: int = 10, t_upper: int = 20, delta: int = 100, salt: str = "00" * 32) -> str:
    t_low_hex = f"{t_lower & ((1 << 256) - 1):064x}"
    t_upp_hex = f"{t_upper & ((1 << 256) - 1):064x}"
    d_hex = f"{delta & ((1 << 256) - 1):064x}"
    return "0x" + t_low_hex + t_upp_hex + d_hex + salt

def make_v4_swap_data(amount0: int = -1000, amount1: int = 1000, sqrt_price: int = 10000, liquidity: int = 5000, tick: int = 15, fee: int = 3000) -> str:
    a0_hex = f"{amount0 & ((1 << 256) - 1):064x}"
    a1_hex = f"{amount1 & ((1 << 256) - 1):064x}"
    sp_hex = f"{sqrt_price:064x}"
    liq_hex = f"{liquidity:064x}"
    tk_hex = f"{tick & ((1 << 256) - 1):064x}"
    fee_hex = f"{fee:064x}"
    return "0x" + a0_hex + a1_hex + sp_hex + liq_hex + tk_hex + fee_hex

def make_v3_swap_data(amount0: int = -1000, amount1: int = 1000, sqrt_price: int = 10000, liquidity: int = 5000, tick: int = 15) -> str:
    a0_hex = f"{amount0 & ((1 << 256) - 1):064x}"
    a1_hex = f"{amount1 & ((1 << 256) - 1):064x}"
    sp_hex = f"{sqrt_price:064x}"
    liq_hex = f"{liquidity:064x}"
    tk_hex = f"{tick & ((1 << 256) - 1):064x}"
    return "0x" + a0_hex + a1_hex + sp_hex + liq_hex + tk_hex

def make_v3_mint_data(sender: str = "0x" + "a" * 40, amount: int = 100, amount0: int = 500, amount1: int = 500) -> str:
    snd_hex = "00" * 12 + sender[2:]
    amt_hex = f"{amount:064x}"
    a0_hex = f"{amount0:064x}"
    a1_hex = f"{amount1:064x}"
    return "0x" + snd_hex + amt_hex + a0_hex + a1_hex

def make_v3_burn_data(amount: int = 100, amount0: int = 500, amount1: int = 500) -> str:
    amt_hex = f"{amount:064x}"
    a0_hex = f"{amount0:064x}"
    a1_hex = f"{amount1:064x}"
    return "0x" + amt_hex + a0_hex + a1_hex

def test_abi_decoding():
    # to_signed test
    pos_hex = "0" * 63 + "1"
    assert to_signed(pos_hex, 256) == 1
    neg_hex = "f" * 64
    assert to_signed(neg_hex, 256) == -1

    # parse_v4_mod_liq test (ticks, delta, salt)
    pool_id = "0x" + "1" * 64
    sender = "0x" + "2" * 40
    topics_v4_mod = [V4_MOD_LIQ, pool_id, "0x" + "00" * 12 + sender[2:]]
    salt_hex = "11" * 32
    data_v4_mod = make_v4_mod_liq_data(10, 20, 100, salt_hex)
    res_v4_mod = parse_v4_mod_liq(topics_v4_mod, data_v4_mod)
    assert res_v4_mod is not None
    assert res_v4_mod == (pool_id.lower(), sender.lower(), 10, 20, 100, salt_hex.lower())

    # parse_v4_swap test
    topics_v4_swap = [V4_SWAP, pool_id, "0x" + "00" * 12 + sender[2:]]
    data_v4_swap = make_v4_swap_data(-1000, 1000, 500, 200, 15, 3000)
    res_v4_swap = parse_v4_swap(topics_v4_swap, data_v4_swap)
    assert res_v4_swap is not None
    assert res_v4_swap == (pool_id.lower(), sender.lower(), -1000, 1000, 500, 200, 15, 3000)

    # parse_v3_mint test
    owner = "0x" + "a" * 40
    sender_m = "0x" + "b" * 40
    t_low_hex = f"{10:064x}"
    t_upp_hex = f"{20:064x}"
    topics_v3_m = [V3_MINT, "0x" + "00" * 12 + owner[2:], t_low_hex, t_upp_hex]
    mint_data = make_v3_mint_data(sender_m, 100, 500, 600)
    m_res = parse_v3_mint(topics_v3_m, mint_data)
    assert m_res is not None
    assert m_res == (owner.lower(), 10, 20, 100, sender_m.lower(), 500, 600)

    # parse_v3_burn test
    topics_v3_b = [V3_BURN, "0x" + "00" * 12 + owner[2:], t_low_hex, t_upp_hex]
    burn_data = make_v3_burn_data(100, 500, 600)
    b_res = parse_v3_burn(topics_v3_b, burn_data)
    assert b_res is not None
    assert b_res == (owner.lower(), 10, 20, 100, 500, 600)

    # parse_v3_swap test
    recip = "0x" + "c" * 40
    topics_v3_sw = [V3_SWAP, "0x" + "00" * 12 + sender_m[2:], "0x" + "00" * 12 + recip[2:]]
    swap_v3_data = make_v3_swap_data(-500, 500, 300, 150, 12)
    s_res = parse_v3_swap(topics_v3_sw, swap_v3_data)
    assert s_res is not None
    assert s_res == (sender_m.lower(), recip.lower(), -500, 500, 300, 150, 12)

def test_negative_v4_cross_pool_burn():
    # Root rejection B1: poolA mod(+100) -> poolA swap -> poolB mod(-100) must NOT match
    pool_a = "0x" + "1" * 64
    pool_b = "0x" + "2" * 64
    sender = "0x" + "3" * 40
    data_add = make_v4_mod_liq_data(10, 20, 100)
    data_sub = make_v4_mod_liq_data(10, 20, -100)
    data_swap = make_v4_swap_data()

    receipt = {
        "status": "0x1",
        "blockNumber": "0x100",
        "transactionIndex": "0x1",
        "transactionHash": "0xhash_cross_pool",
        "from": "0xcaller",
        "to": sender,
        "gasUsed": "0x5208",
        "effectiveGasPrice": "0x10",
        "logs": [
            {"logIndex": "0x1", "address": TRUSTED_RH_V4_POOL_MANAGER, "topics": [V4_MOD_LIQ, pool_a, "0x" + "00" * 12 + sender[2:]], "data": data_add},
            {"logIndex": "0x2", "address": TRUSTED_RH_V4_POOL_MANAGER, "topics": [V4_SWAP, pool_a, "0x" + "00" * 12 + sender[2:]], "data": data_swap},
            {"logIndex": "0x3", "address": TRUSTED_RH_V4_POOL_MANAGER, "topics": [V4_MOD_LIQ, pool_b, "0x" + "00" * 12 + sender[2:]], "data": data_sub}
        ]
    }
    res = analyze_jit([receipt])
    assert res["summary"]["single_tx_atomic_event_count"] == 0

def test_negative_v3_cross_pool_burn():
    # Root rejection B1: poolA mint -> poolA swap -> poolB burn must NOT match
    pool_a = "0x" + "1" * 40
    pool_b = "0x" + "2" * 40
    owner = "0x" + "3" * 40
    topics_m = [V3_MINT, "0x" + "00" * 12 + owner[2:], f"{10:064x}", f"{20:064x}"]
    topics_b = [V3_BURN, "0x" + "00" * 12 + owner[2:], f"{10:064x}", f"{20:064x}"]
    topics_s = [V3_SWAP, "0x" + "00" * 12 + owner[2:], "0x" + "00" * 12 + pool_a[2:]]
    data_m = make_v3_mint_data(owner, 100)
    data_b = make_v3_burn_data(100)
    data_s = make_v3_swap_data()

    receipt = {
        "status": "0x1",
        "blockNumber": "0x100",
        "transactionIndex": "0x1",
        "transactionHash": "0xhash_v3_cross",
        "from": "0xcaller",
        "to": owner,
        "gasUsed": "0x5208",
        "effectiveGasPrice": "0x10",
        "logs": [
            {"logIndex": "0x1", "address": pool_a, "topics": topics_m, "data": data_m},
            {"logIndex": "0x2", "address": pool_a, "topics": topics_s, "data": data_s},
            {"logIndex": "0x3", "address": pool_b, "topics": topics_b, "data": data_b}
        ]
    }
    res = analyze_jit([receipt])
    assert res["summary"]["single_tx_atomic_event_count"] == 0

def test_negative_v4_untrusted_manager():
    # V4 events emitted from untrusted address must be rejected
    fake_mgr = "0x" + "f" * 40
    pool = "0x" + "1" * 64
    sender = "0x" + "2" * 40
    data_add = make_v4_mod_liq_data(10, 20, 100)
    data_sub = make_v4_mod_liq_data(10, 20, -100)
    data_swap = make_v4_swap_data()

    receipt = {
        "status": "0x1",
        "blockNumber": "0x100",
        "transactionIndex": "0x1",
        "transactionHash": "0xfake_mgr_tx",
        "from": "0xcaller",
        "to": sender,
        "gasUsed": "0x5208",
        "effectiveGasPrice": "0x10",
        "logs": [
            {"logIndex": "0x1", "address": fake_mgr, "topics": [V4_MOD_LIQ, pool, "0x" + "00" * 12 + sender[2:]], "data": data_add},
            {"logIndex": "0x2", "address": fake_mgr, "topics": [V4_SWAP, pool, "0x" + "00" * 12 + sender[2:]], "data": data_swap},
            {"logIndex": "0x3", "address": fake_mgr, "topics": [V4_MOD_LIQ, pool, "0x" + "00" * 12 + sender[2:]], "data": data_sub}
        ]
    }
    res = analyze_jit([receipt])
    assert res["summary"]["single_tx_atomic_event_count"] == 0

def test_negative_v4_cross_position_attributes():
    # Cross ticks and cross salt must be rejected
    pool = "0x" + "1" * 64
    sender = "0x" + "2" * 40
    salt1 = "11" * 32
    salt2 = "22" * 32
    data_add = make_v4_mod_liq_data(10, 20, 100, salt1)
    data_sub_salt = make_v4_mod_liq_data(10, 20, -100, salt2)
    data_swap = make_v4_swap_data()

    receipt_salt = {
        "status": "0x1",
        "blockNumber": "0x100",
        "transactionIndex": "0x1",
        "transactionHash": "0xcross_salt_tx",
        "from": "0xcaller",
        "to": sender,
        "gasUsed": "0x5208",
        "effectiveGasPrice": "0x10",
        "logs": [
            {"logIndex": "0x1", "address": TRUSTED_RH_V4_POOL_MANAGER, "topics": [V4_MOD_LIQ, pool, "0x" + "00" * 12 + sender[2:]], "data": data_add},
            {"logIndex": "0x2", "address": TRUSTED_RH_V4_POOL_MANAGER, "topics": [V4_SWAP, pool, "0x" + "00" * 12 + sender[2:]], "data": data_swap},
            {"logIndex": "0x3", "address": TRUSTED_RH_V4_POOL_MANAGER, "topics": [V4_MOD_LIQ, pool, "0x" + "00" * 12 + sender[2:]], "data": data_sub_salt}
        ]
    }
    res = analyze_jit([receipt_salt])
    assert res["summary"]["single_tx_atomic_event_count"] == 0

def test_negative_failed_receipt():
    # Failed receipt (status == 0) must be ignored
    pool = "0x" + "1" * 64
    sender = "0x" + "2" * 40
    data_add = make_v4_mod_liq_data(10, 20, 100)
    data_sub = make_v4_mod_liq_data(10, 20, -100)
    data_swap = make_v4_swap_data()

    receipt = {
        "status": "0x0",  # Reverted!
        "blockNumber": "0x100",
        "transactionIndex": "0x1",
        "transactionHash": "0xreverted_tx",
        "from": "0xcaller",
        "to": sender,
        "gasUsed": "0x5208",
        "effectiveGasPrice": "0x10",
        "logs": [
            {"logIndex": "0x1", "address": TRUSTED_RH_V4_POOL_MANAGER, "topics": [V4_MOD_LIQ, pool, "0x" + "00" * 12 + sender[2:]], "data": data_add},
            {"logIndex": "0x2", "address": TRUSTED_RH_V4_POOL_MANAGER, "topics": [V4_SWAP, pool, "0x" + "00" * 12 + sender[2:]], "data": data_swap},
            {"logIndex": "0x3", "address": TRUSTED_RH_V4_POOL_MANAGER, "topics": [V4_MOD_LIQ, pool, "0x" + "00" * 12 + sender[2:]], "data": data_sub}
        ]
    }
    res = analyze_jit([receipt])
    assert res["summary"]["valid_receipts_analyzed"] == 0
    assert res["summary"]["single_tx_atomic_event_count"] == 0

def test_negative_out_of_order_lifecycle():
    # Swap before mint: swap(log1) -> mint(log2) -> burn(log3)
    pool = "0x" + "1" * 64
    sender = "0x" + "2" * 40
    data_add = make_v4_mod_liq_data(10, 20, 100)
    data_sub = make_v4_mod_liq_data(10, 20, -100)
    data_swap = make_v4_swap_data()

    receipt = {
        "status": "0x1",
        "blockNumber": "0x100",
        "transactionIndex": "0x1",
        "transactionHash": "0xout_of_order_tx",
        "from": "0xcaller",
        "to": sender,
        "gasUsed": "0x5208",
        "effectiveGasPrice": "0x10",
        "logs": [
            {"logIndex": "0x1", "address": TRUSTED_RH_V4_POOL_MANAGER, "topics": [V4_SWAP, pool, "0x" + "00" * 12 + sender[2:]], "data": data_swap},
            {"logIndex": "0x2", "address": TRUSTED_RH_V4_POOL_MANAGER, "topics": [V4_MOD_LIQ, pool, "0x" + "00" * 12 + sender[2:]], "data": data_add},
            {"logIndex": "0x3", "address": TRUSTED_RH_V4_POOL_MANAGER, "topics": [V4_MOD_LIQ, pool, "0x" + "00" * 12 + sender[2:]], "data": data_sub}
        ]
    }
    res = analyze_jit([receipt])
    assert res["summary"]["single_tx_atomic_event_count"] == 0

# -------------------------------------------------------------
# New Negative ABI Tests (Item 1 Root Rejection Fixes)
# -------------------------------------------------------------

def test_negative_v4_swap_corrupt_data_0x0():
    # Root review Item 1: Swap data changed to "0x0" must drop the swap and not confirm atomic JIT!
    pool = "0x" + "1" * 64
    sender = "0x" + "2" * 40
    caller = "0x" + "9" * 40
    data_add = make_v4_mod_liq_data(10, 20, 100)
    data_sub = make_v4_mod_liq_data(10, 20, -100)

    receipt = {
        "status": "0x1",
        "blockNumber": "0x200",
        "transactionIndex": "0x1",
        "transactionHash": "0xcorrupt_v4_swap_0x0",
        "from": caller,
        "to": sender,
        "gasUsed": "0x5208",
        "effectiveGasPrice": "0x10",
        "logs": [
            {"logIndex": "0x1", "address": TRUSTED_RH_V4_POOL_MANAGER, "topics": [V4_MOD_LIQ, pool, "0x" + "00" * 12 + sender[2:]], "data": data_add},
            {"logIndex": "0x2", "address": TRUSTED_RH_V4_POOL_MANAGER, "topics": [V4_SWAP, pool, "0x" + "00" * 12 + sender[2:]], "data": "0x0"},
            {"logIndex": "0x3", "address": TRUSTED_RH_V4_POOL_MANAGER, "topics": [V4_MOD_LIQ, pool, "0x" + "00" * 12 + sender[2:]], "data": data_sub}
        ]
    }
    res = analyze_jit([receipt])
    assert res["summary"]["single_tx_atomic_event_count"] == 0

def test_negative_v4_swap_incomplete_topics_or_short_data():
    # Truncated V4 Swap data (< 384 chars) or missing topic
    pool = "0x" + "1" * 64
    sender = "0x" + "2" * 40
    data_add = make_v4_mod_liq_data(10, 20, 100)
    data_sub = make_v4_mod_liq_data(10, 20, -100)

    # Incomplete data (only 1 word instead of 6)
    short_swap_data = "0x" + ("00" * 32)
    receipt_short = {
        "status": "0x1",
        "blockNumber": "0x200",
        "transactionIndex": "0x1",
        "transactionHash": "0xshort_v4_swap",
        "from": "0xcaller",
        "to": sender,
        "logs": [
            {"logIndex": "0x1", "address": TRUSTED_RH_V4_POOL_MANAGER, "topics": [V4_MOD_LIQ, pool, "0x" + "00" * 12 + sender[2:]], "data": data_add},
            {"logIndex": "0x2", "address": TRUSTED_RH_V4_POOL_MANAGER, "topics": [V4_SWAP, pool, "0x" + "00" * 12 + sender[2:]], "data": short_swap_data},
            {"logIndex": "0x3", "address": TRUSTED_RH_V4_POOL_MANAGER, "topics": [V4_MOD_LIQ, pool, "0x" + "00" * 12 + sender[2:]], "data": data_sub}
        ]
    }
    res = analyze_jit([receipt_short])
    assert res["summary"]["single_tx_atomic_event_count"] == 0

def test_negative_v3_swap_corrupt_data_0x0():
    # V3 Swap with corrupt data "0x0"
    pool = "0x" + "1" * 40
    owner = "0x" + "2" * 40
    data_m = make_v3_mint_data(owner, 100)
    data_b = make_v3_burn_data(100)
    topics_m = [V3_MINT, "0x" + "00" * 12 + owner[2:], f"{10:064x}", f"{20:064x}"]
    topics_b = [V3_BURN, "0x" + "00" * 12 + owner[2:], f"{10:064x}", f"{20:064x}"]
    topics_s = [V3_SWAP, "0x" + "00" * 12 + owner[2:], "0x" + "00" * 12 + pool[2:]]

    receipt = {
        "status": "0x1",
        "blockNumber": "0x200",
        "transactionIndex": "0x1",
        "transactionHash": "0xcorrupt_v3_swap_0x0",
        "from": "0xcaller",
        "to": owner,
        "logs": [
            {"logIndex": "0x1", "address": pool, "topics": topics_m, "data": data_m},
            {"logIndex": "0x2", "address": pool, "topics": topics_s, "data": "0x0"},
            {"logIndex": "0x3", "address": pool, "topics": topics_b, "data": data_b}
        ]
    }
    res = analyze_jit([receipt])
    assert res["summary"]["single_tx_atomic_event_count"] == 0

def test_negative_v3_mint_and_burn_missing_currency_amounts():
    # V3 Mint missing amount0/amount1 (< 256 hex chars)
    owner = "0x" + "2" * 40
    topics_m = [V3_MINT, "0x" + "00" * 12 + owner[2:], f"{10:064x}", f"{20:064x}"]
    topics_b = [V3_BURN, "0x" + "00" * 12 + owner[2:], f"{10:064x}", f"{20:064x}"]
    truncated_mint = "0x" + ("00" * 32) + ("00" * 31 + "64")  # only 2 words!
    truncated_burn = "0x" + ("00" * 31 + "64")               # only 1 word!

    assert parse_v3_mint(topics_m, truncated_mint) is None
    assert parse_v3_burn(topics_b, truncated_burn) is None

# -------------------------------------------------------------
# Positive Atomic Tests with Full Realistic ABI (Items 1 & 2)
# -------------------------------------------------------------

def test_positive_v4_atomic_same_position():
    pool = "0x" + "1" * 64
    sender = "0x" + "2" * 40
    caller = "0x" + "9" * 40
    salt = "00" * 32
    data_add = make_v4_mod_liq_data(10, 20, 100, salt)
    data_sub = make_v4_mod_liq_data(10, 20, -100, salt)
    data_swap = make_v4_swap_data()

    receipt = {
        "status": "0x1",
        "blockNumber": "0x200",
        "transactionIndex": "0x1",
        "transactionHash": "0xvalid_v4_atomic",
        "from": caller,
        "to": sender,
        "gasUsed": "0x5208",
        "effectiveGasPrice": "0x10",
        "logs": [
            {"logIndex": "0x1", "address": TRUSTED_RH_V4_POOL_MANAGER, "topics": [V4_MOD_LIQ, pool, "0x" + "00" * 12 + sender[2:]], "data": data_add},
            {"logIndex": "0x2", "address": TRUSTED_RH_V4_POOL_MANAGER, "topics": [V4_SWAP, pool, "0x" + "00" * 12 + sender[2:]], "data": data_swap},
            {"logIndex": "0x3", "address": TRUSTED_RH_V4_POOL_MANAGER, "topics": [V4_MOD_LIQ, pool, "0x" + "00" * 12 + sender[2:]], "data": data_sub}
        ]
    }
    res = analyze_jit([receipt])
    summary = res["summary"]
    assert summary["single_tx_atomic_event_count"] == 1
    assert summary["v4_atomic_count"] == 1
    assert summary["atomic_full_burn_count"] == 1
    assert summary["atomic_partial_burn_count"] == 0
    assert summary["atomic_full_burn_ratio"] == 1.0
    ev = res["single_tx_events"][0]
    assert ev["is_full_burn"] is True
    assert ev["liq_added"] == 100
    assert ev["liq_removed"] == -100
    assert ev["lp_fee_profit_usd"] == "UNKNOWN"
    assert ev["net_profit_usd"] == "UNKNOWN"
    assert ev["gas_usd"] == "UNKNOWN"

def test_positive_v3_atomic_same_position():
    pool = "0x" + "1" * 40
    owner = "0x" + "2" * 40
    caller = "0x" + "9" * 40
    topics_m = [V3_MINT, "0x" + "00" * 12 + owner[2:], f"{10:064x}", f"{20:064x}"]
    topics_b = [V3_BURN, "0x" + "00" * 12 + owner[2:], f"{10:064x}", f"{20:064x}"]
    topics_s = [V3_SWAP, "0x" + "00" * 12 + owner[2:], "0x" + "00" * 12 + pool[2:]]
    data_m = make_v3_mint_data(owner, 100)
    data_b = make_v3_burn_data(100)
    data_s = make_v3_swap_data()

    receipt = {
        "status": "0x1",
        "blockNumber": "0x200",
        "transactionIndex": "0x1",
        "transactionHash": "0xvalid_v3_atomic",
        "from": caller,
        "to": owner,
        "gasUsed": "0x5208",
        "effectiveGasPrice": "0x10",
        "logs": [
            {"logIndex": "0x1", "address": pool, "topics": topics_m, "data": data_m},
            {"logIndex": "0x2", "address": pool, "topics": topics_s, "data": data_s},
            {"logIndex": "0x3", "address": pool, "topics": topics_b, "data": data_b}
        ]
    }
    res = analyze_jit([receipt])
    summary = res["summary"]
    assert summary["single_tx_atomic_event_count"] == 1
    assert summary["v3_atomic_count"] == 1
    assert summary["atomic_full_burn_count"] == 1
    assert summary["atomic_partial_burn_count"] == 0
    ev = res["single_tx_events"][0]
    assert ev["is_full_burn"] is True
    assert ev["liq_added"] == 100
    assert ev["liq_removed"] == -100

def test_positive_multi_tx_sandwich_and_g015_policy():
    pool = "0x" + "1" * 40
    owner = "0x" + "2" * 40
    caller = "0x" + "9" * 40
    topics_m = [V3_MINT, "0x" + "00" * 12 + owner[2:], f"{10:064x}", f"{20:064x}"]
    topics_b = [V3_BURN, "0x" + "00" * 12 + owner[2:], f"{10:064x}", f"{20:064x}"]
    topics_s = [V3_SWAP, "0x" + "00" * 12 + caller[2:], "0x" + "00" * 12 + pool[2:]]
    data_m = make_v3_mint_data(owner, 100)
    data_b = make_v3_burn_data(100)
    data_s = make_v3_swap_data()

    r0 = {
        "status": "0x1",
        "blockNumber": "0x300",
        "transactionIndex": "0x0",
        "transactionHash": "0xmint_tx",
        "from": caller,
        "to": owner,
        "logs": [{"logIndex": "0x1", "address": pool, "topics": topics_m, "data": data_m}]
    }
    r1 = {
        "status": "0x1",
        "blockNumber": "0x300",
        "transactionIndex": "0x1",
        "transactionHash": "0xswap_tx",
        "from": "0xvictim",
        "to": pool,
        "logs": [{"logIndex": "0x2", "address": pool, "topics": topics_s, "data": data_s}]
    }
    r2 = {
        "status": "0x1",
        "blockNumber": "0x300",
        "transactionIndex": "0x2",
        "transactionHash": "0xburn_tx",
        "from": caller,
        "to": owner,
        "logs": [{"logIndex": "0x3", "address": pool, "topics": topics_b, "data": data_b}]
    }
    res = analyze_jit([r0, r1, r2])
    summary = res["summary"]
    assert summary["multi_tx_candidate_count"] == 1
    assert summary["multi_tx_confirmed_sandwich_jit_count"] == 1
    assert summary["tier_decision"] == "LOW_COST_STANDBY"

# -------------------------------------------------------------
# New Tests for Item 2 & Item 3 (Dynamic Report & Amount Match)
# -------------------------------------------------------------

def test_actual_report_partial_burn_dynamic_sentence():
    # Root Item 2: Burn delta is -10 (mint was +100). is_full_burn must be False and report reflects 0.00%
    pool = "0x" + "1" * 64
    sender = "0x" + "2" * 40
    caller = "0x" + "9" * 40
    data_add = make_v4_mod_liq_data(10, 20, 100)
    data_sub_partial = make_v4_mod_liq_data(10, 20, -10)
    data_swap = make_v4_swap_data()

    receipt = {
        "status": "0x1",
        "blockNumber": "0x200",
        "transactionIndex": "0x1",
        "transactionHash": "0xpartial_burn_tx",
        "from": caller,
        "to": sender,
        "gasUsed": "0x5208",
        "effectiveGasPrice": "0x10",
        "logs": [
            {"logIndex": "0x1", "address": TRUSTED_RH_V4_POOL_MANAGER, "topics": [V4_MOD_LIQ, pool, "0x" + "00" * 12 + sender[2:]], "data": data_add},
            {"logIndex": "0x2", "address": TRUSTED_RH_V4_POOL_MANAGER, "topics": [V4_SWAP, pool, "0x" + "00" * 12 + sender[2:]], "data": data_swap},
            {"logIndex": "0x3", "address": TRUSTED_RH_V4_POOL_MANAGER, "topics": [V4_MOD_LIQ, pool, "0x" + "00" * 12 + sender[2:]], "data": data_sub_partial}
        ]
    }
    res = analyze_jit([receipt])
    summary = res["summary"]
    assert summary["single_tx_atomic_event_count"] == 1
    assert summary["atomic_full_burn_count"] == 0
    assert summary["atomic_partial_burn_count"] == 1
    assert summary["atomic_full_burn_ratio"] == 0.0
    assert res["single_tx_events"][0]["is_full_burn"] is False

    with tempfile.NamedTemporaryFile("w+", delete=False, suffix=".md") as tmp:
        tmp_path = tmp.name

    try:
        manifest_data = {
            "corpus_stats": {"total_unique_blocks": 100, "total_block_span": 1000, "total_unique_txs": 500}
        }
        generate_report_md(res, manifest_data, tmp_path)
        with open(tmp_path, "r", encoding="utf-8") as f:
            content = f.read()

        # Must report 0.00% completely, NOT 100%
        assert "完全撤资占比0.00%（完全撤资0笔，部分撤资1笔）" in content
        assert "完全撤资占比100%" not in content
    finally:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)

def test_actual_report_degenerate_zero_events():
    # Root Item 2: Degenerate case when sample count n=0 (no division by zero!)
    res = analyze_jit([])
    assert res["summary"]["is_degenerate"] is True

    with tempfile.NamedTemporaryFile("w+", delete=False, suffix=".md") as tmp:
        tmp_path = tmp.name

    try:
        manifest_data = {
            "corpus_stats": {"total_unique_blocks": 0, "total_block_span": 0, "total_unique_txs": 0}
        }
        generate_report_md(res, manifest_data, tmp_path)
        with open(tmp_path, "r", encoding="utf-8") as f:
            content = f.read()

        assert "完全撤资占比DEGENERATE（样本分母为0）" in content
    finally:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)

def test_multi_tx_amount_mismatch_not_confirmed_full_jit():
    # Root Item 2: Multi-tx sandwich with amount mismatch must NOT be confirmed as full JIT
    pool = "0x" + "1" * 40
    owner = "0x" + "2" * 40
    caller = "0x" + "9" * 40
    topics_m = [V3_MINT, "0x" + "00" * 12 + owner[2:], f"{10:064x}", f"{20:064x}"]
    topics_b = [V3_BURN, "0x" + "00" * 12 + owner[2:], f"{10:064x}", f"{20:064x}"]
    topics_s = [V3_SWAP, "0x" + "00" * 12 + caller[2:], "0x" + "00" * 12 + pool[2:]]
    data_m = make_v3_mint_data(owner, 100)
    data_b_mismatch = make_v3_burn_data(50)  # Mismatch amount (50 != 100)
    data_s = make_v3_swap_data()

    r0 = {
        "status": "0x1",
        "blockNumber": "0x300",
        "transactionIndex": "0x0",
        "transactionHash": "0xmint_tx",
        "from": caller,
        "to": owner,
        "logs": [{"logIndex": "0x1", "address": pool, "topics": topics_m, "data": data_m}]
    }
    r1 = {
        "status": "0x1",
        "blockNumber": "0x300",
        "transactionIndex": "0x1",
        "transactionHash": "0xswap_tx",
        "from": "0xvictim",
        "to": pool,
        "logs": [{"logIndex": "0x2", "address": pool, "topics": topics_s, "data": data_s}]
    }
    r2 = {
        "status": "0x1",
        "blockNumber": "0x300",
        "transactionIndex": "0x2",
        "transactionHash": "0xburn_tx",
        "from": caller,
        "to": owner,
        "logs": [{"logIndex": "0x3", "address": pool, "topics": topics_b, "data": data_b_mismatch}]
    }
    res = analyze_jit([r0, r1, r2])
    summary = res["summary"]
    assert summary["multi_tx_candidate_count"] == 1
    # Because amount mismatched, it must NOT be confirmed as full JIT
    assert summary["multi_tx_confirmed_sandwich_jit_count"] == 0
    assert res["multi_tx_events"][0]["candidate_classification"] == "SAME_PROVIDER_PARTIAL_OR_UNMATCHED_AMOUNT_PATTERN"
    assert res["multi_tx_events"][0]["is_confirmed_sandwich_jit"] is False
