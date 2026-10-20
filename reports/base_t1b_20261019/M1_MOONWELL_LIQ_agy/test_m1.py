import json
import os
import pytest
from events_decoder import (
    TOPIC_LIQUIDATE_BORROW,
    TOPIC_TRANSFER,
    TOPIC_REDEEM,
    TOPIC_BALANCER_FLASHLOAN,
    TOPIC_AAVE_FLASHLOAN,
    TOPIC_UNISWAP_V3_FLASH,
    decode_log
)
from holding_analyzer import (
    calculate_holding_duration,
    calculate_capital_exposure,
    calculate_annualized_return
)
from pnl_calculator import calculate_pnl_entry

def test_events_decoder_liquidate_borrow():
    # Construct a synthetic LiquidateBorrow log
    # topics: [t0, liquidator, borrower]
    # data: repayAmount (32b), cTokenCollateral (32b), seizeTokens (32b)
    liq = "0x" + "11" * 20
    borrower = "0x" + "22" * 20
    collateral = "0x" + "33" * 20
    
    t0 = TOPIC_LIQUIDATE_BORROW
    topics = [t0, "0x" + "00" * 12 + "11" * 20, "0x" + "00" * 12 + "22" * 20]
    
    repay_hex = hex(1000000)[2:].zfill(64)
    collateral_hex = ("00" * 12 + "33" * 20).zfill(64)
    seize_hex = hex(5000000)[2:].zfill(64)
    data = "0x" + repay_hex + collateral_hex + seize_hex

    log = {
        "address": "0x44" * 20,
        "topics": topics,
        "data": data,
        "logIndex": "0xa"
    }

    res = decode_log(log)
    assert res is not None
    assert res["event"] == "LiquidateBorrow"
    assert res["liquidator"] == liq.lower()
    assert res["borrower"] == borrower.lower()
    assert res["repay_amount"] == 1000000
    assert res["collateral_asset"] == collateral.lower()
    assert res["seize_tokens"] == 5000000

def test_events_decoder_transfer():
    t0 = TOPIC_TRANSFER
    from_addr = "0x" + "aa" * 20
    to_addr = "0x" + "bb" * 20
    topics = [t0, "0x" + "00" * 12 + "aa" * 20, "0x" + "00" * 12 + "bb" * 20]
    val_hex = hex(123456)[2:].zfill(64)
    log = {
        "address": "0x" + "cc" * 20,
        "topics": topics,
        "data": "0x" + val_hex,
        "logIndex": "0x1"
    }
    res = decode_log(log)
    assert res is not None
    assert res["event"] == "Transfer"
    assert res["from"] == from_addr.lower()
    assert res["to"] == to_addr.lower()
    assert res["value"] == 123456

def test_events_decoder_flashloan():
    # Test Balancer FlashLoan
    t0 = TOPIC_BALANCER_FLASHLOAN
    recipient = "0x" + "dd" * 20
    token = "0x" + "ee" * 20
    topics = [t0, "0x" + "00" * 12 + "dd" * 20, "0x" + "00" * 12 + "ee" * 20]
    amount_hex = hex(999999)[2:].zfill(64)
    fee_hex = hex(100)[2:].zfill(64)
    log = {
        "address": "0x" + "ff" * 20,
        "topics": topics,
        "data": "0x" + amount_hex + fee_hex,
        "logIndex": "0x2"
    }
    res = decode_log(log)
    assert res is not None
    assert res["event"] == "FlashLoan"
    assert res["protocol"] == "Balancer"
    assert res["recipient"] == recipient.lower()
    assert res["token"] == token.lower()
    assert res["amount"] == 999999
    assert res["fee"] == 100

def test_holding_duration_calculation():
    # Case 1: Same block disposal (flashloan)
    d1 = calculate_holding_duration(liq_block=1000, disposal_block=1000, window_end_block=2000)
    assert d1["holding_blocks"] == 0
    assert d1["holding_hours"] == 0.0
    assert not d1["is_still_holding"]
    assert d1["status"] == "DISPOSED"

    # Case 2: Disposed after 1800 blocks (1 hour, since Base is 2s/block)
    d2 = calculate_holding_duration(liq_block=1000, disposal_block=2800, window_end_block=5000)
    assert d2["holding_blocks"] == 1800
    assert d2["holding_hours"] == 1.0 # 1800 * 2 / 3600 = 1.0 hr
    assert not d2["is_still_holding"]

    # Case 3: Still holding until window end (5400 blocks = 3 hours)
    d3 = calculate_holding_duration(liq_block=1000, disposal_block=None, window_end_block=6400)
    assert d3["holding_blocks"] == 5400
    assert d3["holding_hours"] == 3.0
    assert d3["is_still_holding"]
    assert d3["status"] == "STILL_HOLDING"

def test_annualized_return_calculation():
    # Case 1: Flashloan (0 holding hours) -> returns None
    apr_flash = calculate_annualized_return(profit_usd=50.0, repay_usd=1000.0, holding_hours=0.0)
    assert apr_flash is None

    # Case 2: Inventory holding for 24 hours (1 day = 24/8760 year = 1/365 year)
    # Profit = $10 on $1000 repay -> 1% in 1 day -> APR = 1% * 365 = 3.65 (365%)
    apr_inv = calculate_annualized_return(profit_usd=10.0, repay_usd=1000.0, holding_hours=24.0)
    assert apr_inv is not None
    assert round(apr_inv, 2) == 3.65

    # Case 3: Capital exposure
    exp = calculate_capital_exposure(repay_usd=5000.0, holding_hours=12.5)
    assert exp == 62500.0

def test_pnl_entry_calculation():
    pnl = calculate_pnl_entry(
        repay_usd=1000.0,
        seized_usd=1100.0,
        gas_usd=0.05,
        flash_fee_usd=0.0,
        exchange_rate_seize=1.0,
        exchange_rate_redeem=1.02, # 2% growth in exchange rate
        holding_hours=48.0,
        funding_type="INVENTORY"
    )
    assert pnl["repay_usd"] == 1000.0
    # gross_value = 1100 * 1.02 = 1122.0
    assert pnl["gross_value_usd"] == 1122.0
    # interest gain = 1100 * 0.02 = 22.0
    assert pnl["interest_gain_usd"] == 22.0
    # net_profit = 1122 - 1000 - 0.05 = 121.95
    assert pnl["net_profit_usd"] == 121.95
    assert pnl["holding_hours"] == 48.0
    assert pnl["apr"] is not None

def test_stage1_validation():
    base_dir = os.path.dirname(os.path.abspath(__file__))
    stage1_file = os.path.join(base_dir, "m1_stage1_liquidators.json")
    # Candidate raw input paths for local and remote environments
    candidate_raw_paths = [
        os.path.join(base_dir, "..", "L1_LENDING_agy", "l1_rows_moonwell_full.jsonl"),
        os.path.join(base_dir, "..", "t1b_next_l1_20261019", "l1_rows_moonwell_full.jsonl"),
        os.path.join(base_dir, "l1_rows_moonwell_full.jsonl")
    ]
    raw_file = None
    for p in candidate_raw_paths:
        if os.path.exists(p):
            raw_file = p
            break

    assert os.path.exists(stage1_file), "m1_stage1_liquidators.json must exist"
    assert raw_file is not None and os.path.exists(raw_file), "l1_rows_moonwell_full.jsonl must exist"

    with open(stage1_file, "r", encoding="utf-8") as f:
        s1 = json.load(f)

    with open(raw_file, "r", encoding="utf-8") as f:
        raw_rows = [json.loads(line) for line in f if line.strip()]

    # Validate row count
    assert s1["summary"]["total_txs"] == len(raw_rows)
    assert s1["summary"]["total_liquidators"] == 54

    # Validate sum of repay_usd with precision < 0.01
    total_repay_raw = sum(float(r["repay_usd"]) for r in raw_rows)
    total_repay_s1 = s1["summary"]["total_repay_usd"]
    diff = abs(total_repay_raw - total_repay_s1)
    assert diff < 0.01, f"Repay diff {diff} exceeds threshold 0.01"

    # Validate liquidators list sum matches summary
    sum_list_repay = sum(x["repay_usd_sum"] for x in s1["liquidators"])
    assert abs(sum_list_repay - total_repay_s1) < 0.01

def test_five_samples_verification():
    base_dir = os.path.dirname(os.path.abspath(__file__))
    samples_dir = os.path.join(base_dir, "raw_samples")

    # Sample 1: Flashloan sample
    s1_path = os.path.join(samples_dir, "sample1_flash_0x3554.json")
    with open(s1_path) as f:
        r1 = json.load(f)
    # Check Balancer vault log presence
    balancer_vault = "0xbbbbbbbbbb9cc5e90e3b3af64bdaf62c37eeffcb"
    found_balancer = any(l["address"].lower() == balancer_vault for l in r1["logs"])
    assert found_balancer

    # Sample 2: Inventory sample (no flashloan)
    s2_path = os.path.join(samples_dir, "sample2_inventory_transfer_0xe9a0.json")
    with open(s2_path) as f:
        r2 = json.load(f)
    found_flash = any(l["address"].lower() == balancer_vault for l in r2["logs"])
    assert not found_flash

    # Sample 3: Inventory lock sample
    s3_path = os.path.join(samples_dir, "sample3_inventory_lock_0x4050.json")
    with open(s3_path) as f:
        r3 = json.load(f)
    assert r3["status"] == "0x1"

    # Sample 4: First liq sample
    s4_path = os.path.join(samples_dir, "sample4_first_liq_0x3704.json")
    with open(s4_path) as f:
        r4 = json.load(f)
    assert r4["status"] == "0x1"

    # Sample 5: Partial redeem sample
    s5_path = os.path.join(samples_dir, "sample5_partial_redeem_0x9fdd.json")
    with open(s5_path) as f:
        r5 = json.load(f)
    redeem_events = [l for l in r5["logs"] if l["topics"] and l["topics"][0].lower() == TOPIC_REDEEM]
    assert len(redeem_events) > 0

