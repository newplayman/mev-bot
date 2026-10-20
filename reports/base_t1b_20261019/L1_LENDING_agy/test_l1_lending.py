#!/usr/bin/env python3
"""
test_l1_lending.py:
离线单元测试，覆盖 SPEC L1_LENDING 的所有核心逻辑：
1. 事件解码 (Aave LiquidationCall, Moonwell LiquidateBorrow, Compound AbsorbDebt)
2. 健康度视图解析 (Aave, Moonwell, Compound)
3. 四分类判定逻辑 (SELF_UPDATE, PRE_BLOCK, SAME_BLOCK_PUSH, IN_BLOCK_UNEXPLAINED)
4. 二分查找与单调性检查
5. 金额计算 (gross_bonus_usd, gas_usd, net_est_usd)
6. 限速器与退避逻辑
"""
import pytest
from l1_lending import (
    decode_aave_liquidation_call,
    decode_moonwell_liquidate_borrow,
    decode_compound_absorb_debt,
    parse_aave_health_factor,
    parse_moonwell_liquidity,
    parse_compound_liquidatable,
    determine_trigger_class,
    bisection_find_window,
    compute_financials,
    EndpointState,
    TOPIC_LIQUIDATION_CALL,
    TOPIC_LIQUIDATE_BORROW,
    TOPIC_ABSORB_DEBT,
    ATLAS_ADDRESS
)

# ---------------------------------------------------------
# 1. 事件解码测试
# ---------------------------------------------------------
def test_decode_aave_liquidation_call():
    # 模拟真实 Aave LiquidationCall log
    col = "0x4200000000000000000000000000000000000006" # WETH
    debt = "0x833589fcd6edb6e08f4c7c32d4f71b54bda02913" # USDC
    user = "0x1111111111111111111111111111111111111111"
    liquidator = "0x2222222222222222222222222222222222222222"
    debt_to_cover = 1000 * 10**6
    col_amount = 4 * 10**17

    topics = [
        TOPIC_LIQUIDATION_CALL,
        "0x000000000000000000000000" + col[2:],
        "0x000000000000000000000000" + debt[2:],
        "0x000000000000000000000000" + user[2:]
    ]
    data = (
        f"{debt_to_cover:064x}"
        + f"{col_amount:064x}"
        + f"000000000000000000000000{liquidator[2:]}"
        + f"{0:064x}"
    )
    raw_log = {
        "address": "0xA238Dd80C259a72e81d7e4664a9801593F98d1c5",
        "topics": topics,
        "data": "0x" + data,
        "blockNumber": "0x3100000",
        "transactionHash": "0xabc",
        "transactionIndex": "0x5",
        "logIndex": "0xa"
    }

    res = decode_aave_liquidation_call(raw_log)
    assert res["collateral_asset"].lower() == col.lower()
    assert res["debt_asset"].lower() == debt.lower()
    assert res["borrower"].lower() == user.lower()
    assert res["liquidator"].lower() == liquidator.lower()
    assert res["debt_to_cover"] == debt_to_cover
    assert res["collateral_amount"] == col_amount


def test_decode_moonwell_liquidate_borrow():
    liquidator = "0x1111111111111111111111111111111111111111"
    borrower = "0x2222222222222222222222222222222222222222"
    repay_amount = 500 * 10**6
    c_collateral = "0x3333333333333333333333333333333333333333"
    seize_tokens = 2000 * 10**8

    data = (
        f"000000000000000000000000{liquidator[2:]}"
        + f"000000000000000000000000{borrower[2:]}"
        + f"{repay_amount:064x}"
        + f"000000000000000000000000{c_collateral[2:]}"
        + f"{seize_tokens:064x}"
    )
    raw_log = {
        "address": "0xedc817a28e8b93b03976fbd4a3ddbc9f7d176c22",
        "topics": [TOPIC_LIQUIDATE_BORROW],
        "data": "0x" + data,
        "blockNumber": "0x3100000",
        "transactionHash": "0xabc",
        "transactionIndex": "0x5",
        "logIndex": "0xa"
    }
    res = decode_moonwell_liquidate_borrow(raw_log)
    assert res["liquidator"].lower() == liquidator.lower()
    assert res["borrower"].lower() == borrower.lower()
    assert res["repay_amount"] == repay_amount
    assert res["collateral_ctoken"].lower() == c_collateral.lower()
    assert res["seize_tokens"] == seize_tokens


def test_decode_compound_absorb_debt():
    absorber = "0x1111111111111111111111111111111111111111"
    borrower = "0x2222222222222222222222222222222222222222"
    base_paid_out = 1500 * 10**6
    usd_value = 1550 * 10**8

    topics = [
        TOPIC_ABSORB_DEBT,
        "0x000000000000000000000000" + absorber[2:],
        "0x000000000000000000000000" + borrower[2:]
    ]
    data = f"{base_paid_out:064x}{usd_value:064x}"
    raw_log = {
        "address": "0xb125E6687d4313864e53df431d5425969c15Eb2F",
        "topics": topics,
        "data": "0x" + data,
        "blockNumber": "0x3100000",
        "transactionHash": "0xabc",
        "transactionIndex": "0x5",
        "logIndex": "0xa"
    }
    res = decode_compound_absorb_debt(raw_log)
    assert res["absorber"].lower() == absorber.lower()
    assert res["borrower"].lower() == borrower.lower()
    assert res["base_paid_out"] == base_paid_out
    assert res["usd_value"] == usd_value

# ---------------------------------------------------------
# 2. 块前健康度解析测试
# ---------------------------------------------------------
def test_parse_aave_health_factor():
    # getUserAccountData 返回 6 个 uint256: 最后一个是 healthFactor
    # healthFactor = 0.95 * 1e18 = 950000000000000000
    hf_val = int(0.95 * 1e18)
    raw_hex = "0x" + "00" * 32 * 5 + f"{hf_val:064x}"
    hf, is_liq = parse_aave_health_factor(raw_hex)
    assert abs(hf - 0.95) < 1e-6
    assert is_liq is True

    # healthy: 1.05 * 1e18
    hf_val2 = int(1.05 * 1e18)
    raw_hex2 = "0x" + "00" * 32 * 5 + f"{hf_val2:064x}"
    hf2, is_liq2 = parse_aave_health_factor(raw_hex2)
    assert abs(hf2 - 1.05) < 1e-6
    assert is_liq2 is False


def test_parse_moonwell_liquidity():
    # error, liquidity, shortfall
    # case 1: healthy (liquidity > 0, shortfall == 0)
    raw_healthy = "0x" + f"{0:064x}" + f"{1000000:064x}" + f"{0:064x}"
    err, liq, sf, is_liq = parse_moonwell_liquidity(raw_healthy)
    assert err == 0
    assert liq == 1000000
    assert sf == 0
    assert is_liq is False

    # case 2: shortfall > 0 -> liquidatable
    raw_liq = "0x" + f"{0:064x}" + f"{0:064x}" + f"{500000:064x}"
    err2, liq2, sf2, is_liq2 = parse_moonwell_liquidity(raw_liq)
    assert sf2 == 500000
    assert is_liq2 is True


def test_parse_compound_liquidatable():
    assert parse_compound_liquidatable("0x" + f"{1:064x}") is True
    assert parse_compound_liquidatable("0x" + f"{0:064x}") is False

# ---------------------------------------------------------
# 3. 四分类逻辑测试
# ---------------------------------------------------------
def test_determine_trigger_class():
    # 1. SELF_UPDATE (发往 Atlas)
    c, r = determine_trigger_class(
        tx_to=ATLAS_ADDRESS,
        has_prior_oracle_logs=False,
        has_prior_price_topic=False,
        pre_block_liquidatable=True,
        same_block_push_hit=False,
        price_changed_in_l=False
    )
    assert c == "SELF_UPDATE"

    # 2. SELF_UPDATE (同 tx 内有价格更新事件)
    c, r = determine_trigger_class(
        tx_to="0x1234",
        has_prior_oracle_logs=False,
        has_prior_price_topic=True,
        pre_block_liquidatable=False,
        same_block_push_hit=False,
        price_changed_in_l=False
    )
    assert c == "SELF_UPDATE"

    # 3. PRE_BLOCK
    c, r = determine_trigger_class(
        tx_to="0x1234",
        has_prior_oracle_logs=False,
        has_prior_price_topic=False,
        pre_block_liquidatable=True,
        same_block_push_hit=False,
        price_changed_in_l=False
    )
    assert c == "PRE_BLOCK"

    # 4. SAME_BLOCK_PUSH
    c, r = determine_trigger_class(
        tx_to="0x1234",
        has_prior_oracle_logs=False,
        has_prior_price_topic=False,
        pre_block_liquidatable=False,
        same_block_push_hit=True,
        price_changed_in_l=True
    )
    assert c == "SAME_BLOCK_PUSH"

    # 5. IN_BLOCK_UNEXPLAINED
    c, r = determine_trigger_class(
        tx_to="0x1234",
        has_prior_oracle_logs=False,
        has_prior_price_topic=False,
        pre_block_liquidatable=False,
        same_block_push_hit=False,
        price_changed_in_l=True
    )
    assert c == "IN_BLOCK_UNEXPLAINED"

    # 6. HEALTHY_PRICE_UNCHANGED
    c, r = determine_trigger_class(
        tx_to="0x1234",
        has_prior_oracle_logs=False,
        has_prior_price_topic=False,
        pre_block_liquidatable=False,
        same_block_push_hit=False,
        price_changed_in_l=False
    )
    assert c == "HEALTHY_PRICE_UNCHANGED"

# ---------------------------------------------------------
# 4. 二分查找与单调性测试
# ---------------------------------------------------------
def test_bisection_find_window():
    L = 1000
    # 模拟在 block >= 980 时可清算
    def mock_liq_fn(b):
        return b >= 980

    F, win_blocks, lag_blocks, non_mono, probes = bisection_find_window(L, mock_liq_fn)
    assert F == 980
    assert win_blocks == L - 980 # 20
    assert lag_blocks == win_blocks - 1 # 19
    assert non_mono is False

    # 边界情况：在 L-1800 时就已经可清算
    def mock_always_liq(b):
        return True
    F2, win2, lag2, non_mono2, _ = bisection_find_window(L, mock_always_liq)
    assert F2 == max(0, L - 1800)
    assert win2 == L - F2

# ---------------------------------------------------------
# 5. 金额计算测试
# ---------------------------------------------------------
def test_compute_financials():
    # 抵押品价值 $1050, 偿还债务 $1000 -> gross bonus = $50
    # gasUsed 150000, gasPrice 0.05 gwei, l1Fee 0.00001 ETH, ETH price $2600
    seized_usd = 1050.0
    repaid_usd = 1000.0
    gas_used = 150000
    eff_gas_price_wei = int(0.05 * 1e9)
    l1_fee_wei = int(0.00001 * 1e18)
    eth_price = 2600.0

    res = compute_financials(seized_usd, repaid_usd, gas_used, eff_gas_price_wei, l1_fee_wei, eth_price)
    assert abs(res["gross_bonus_usd"] - 50.0) < 1e-4
    # gas_fee_eth = (150000 * 0.05e-9) + 0.00001 = 0.0000075 + 0.00001 = 0.0000175 ETH
    # gas_usd = 0.0000175 * 2600 = $0.0455
    assert abs(res["gas_usd"] - 0.0455) < 1e-4
    assert abs(res["net_est_usd"] - (50.0 - 0.0455)) < 1e-4

# ---------------------------------------------------------
# 6. 限速器与退避状态测试
# ---------------------------------------------------------
def test_endpoint_state_backoff():
    ep = EndpointState("https://mainnet.base.org")
    assert ep.banned is False
    assert ep.is_available() is True

    # 触发 429
    ep.record_429()
    assert ep.count_429 == 1
    assert ep.is_available() is False
    assert ep.current_backoff == 60.0 # 指数翻倍

    # 触发 403
    ep.record_ban()
    assert ep.banned is True
    assert ep.is_available() is False
