#!/usr/bin/env python3
"""
tools/live/test_receipt_ledger_v2.py -- Tests for ArbExecutorV2 ArbSkipped settlement,
skip_counts_as_failure governor behavior, and conflicting/multiple event alert handling.
"""
from __future__ import annotations

from pathlib import Path
from decimal import Decimal
import pytest

from tools.live.governor import USDG_ADDR, WETH_ADDR, Governor, GovernorConfig
from tools.live.receipt_ledger import (
    ARB_EXECUTED_TOPIC0,
    ARB_SKIPPED_TOPIC0,
    OUTCOME_SETTLED,
    ReceiptLedger,
    parse_arb_skipped,
)
from tools.live.test_receipt_ledger import (
    ETH_USD,
    EXECUTOR,
    GAS_PRICE,
    H1,
    H2,
    H3,
    make_cfg,
    open_order,
    rpc_receipt,
)


def _word(n: int) -> str:
    return n.to_bytes(32, "big").hex()


def _pad(a: str) -> str:
    return "0x" + a.lower().replace("0x", "").zfill(64)


def arb_skipped_log(guard_index: int, observed: int, address: str = EXECUTOR):
    return {
        "address": address,
        "topics": [ARB_SKIPPED_TOPIC0],
        "data": "0x" + _word(guard_index) + _word(observed),
    }


def arb_executed_log(realized: int, address: str = EXECUTOR, token_quote: str = USDG_ADDR):
    return {
        "address": address,
        "topics": [ARB_EXECUTED_TOPIC0, _pad(token_quote), _pad(WETH_ADDR)],
        "data": "0x" + _word(1) + _word(25_000_000) + _word(111_000) + _word(realized),
    }


def make_stack_v2(tmp_path: Path, skip_counts_as_failure: bool = True):
    cfg = make_cfg(tmp_path, skip_counts_as_failure=skip_counts_as_failure)
    gov = Governor(cfg)
    led = ReceiptLedger(tmp_path / "ledger", gov, executor_address=EXECUTOR, executor_version="v2")
    return cfg, gov, led


def test_parse_arb_skipped():
    """parse_arb_skipped correctly decodes guardIndex, observed value, and observed_read_failed."""
    sentinel = (1 << 256) - 1
    logs = (
        arb_skipped_log(guard_index=1, observed=123456789),
        arb_skipped_log(guard_index=2, observed=sentinel),
        arb_skipped_log(guard_index=3, observed=987654321, address="0x" + "99" * 20),
    )
    parsed_all = parse_arb_skipped(logs)
    assert len(parsed_all) == 3
    assert parsed_all[0] == {"guardIndex": 1, "observed": 123456789, "observed_read_failed": False}
    assert parsed_all[1] == {"guardIndex": 2, "observed": sentinel, "observed_read_failed": True}
    assert parsed_all[2] == {"guardIndex": 3, "observed": 987654321, "observed_read_failed": False}

    parsed_filtered = parse_arb_skipped(logs, executor_address=EXECUTOR)
    assert len(parsed_filtered) == 2
    assert parsed_filtered[0] == {"guardIndex": 1, "observed": 123456789, "observed_read_failed": False}
    assert parsed_filtered[1] == {"guardIndex": 2, "observed": sentinel, "observed_read_failed": True}


def test_skipped_onchain_settlement_and_pnl(tmp_path: Path):
    """status 1 with ArbSkipped and no ArbExecuted settles as skipped_onchain, gross=0, pnl=-gas."""
    cfg, gov, led = make_stack_v2(tmp_path, skip_counts_as_failure=True)
    open_order(led, "o1", H1, 1, gas_est=10**13)

    rcpt = rpc_receipt(H1, status=1, gas_used=150_000, logs=[arb_skipped_log(1, 100_000)])
    res = led.settle_from_receipt(rcpt, eth_usd=ETH_USD)

    assert res.outcome == OUTCOME_SETTLED
    assert res.result == "skipped_onchain"
    assert res.gross_usd == 0.0
    assert res.observed_read_failed is False
    assert led.get("o1")["settlement"]["observed_read_failed"] is False
    expected_gas_usd = float(Decimal(150_000 * GAS_PRICE) / Decimal(10**18) * Decimal(str(ETH_USD)))
    assert res.gas_usd == pytest.approx(expected_gas_usd)
    assert res.pnl_usd == pytest.approx(-expected_gas_usd)

    # Governor state checks
    assert gov.state.daily_gas_wei_used == 150_000 * GAS_PRICE
    assert gov.state.daily_loss_usd == pytest.approx(expected_gas_usd)


def test_skipped_onchain_sentinel_observed_read_failed(tmp_path: Path):
    """When ArbSkipped observed value equals type(uint256).max, observed_read_failed is true in settlement."""
    cfg, gov, led = make_stack_v2(tmp_path)
    open_order(led, "o1", H1, 1)

    sentinel = (1 << 256) - 1
    rcpt = rpc_receipt(H1, status=1, gas_used=120_000, logs=[arb_skipped_log(0, sentinel)])
    res = led.settle_from_receipt(rcpt, eth_usd=ETH_USD)

    assert res.outcome == OUTCOME_SETTLED
    assert res.result == "skipped_onchain"
    assert res.observed_read_failed is True
    settlement = led.get("o1")["settlement"]
    assert settlement is not None
    assert settlement.get("observed_read_failed") is True


def test_skip_counts_as_failure_true_increments_consecutive_failures(tmp_path: Path):
    """When skip_counts_as_failure=True (default), skipped_onchain increments consecutive_failures."""
    cfg, gov, led = make_stack_v2(tmp_path, skip_counts_as_failure=True)
    assert gov.config.skip_counts_as_failure is True
    assert gov.state.consecutive_failures == 0

    open_order(led, "o1", H1, 1)
    led.settle_from_receipt(rpc_receipt(H1, logs=[arb_skipped_log(0, 10)]), eth_usd=ETH_USD)
    assert gov.state.consecutive_failures == 1

    open_order(led, "o2", H2, 2)
    led.settle_from_receipt(rpc_receipt(H2, logs=[arb_skipped_log(2, 20)]), eth_usd=ETH_USD)
    assert gov.state.consecutive_failures == 2


def test_skip_counts_as_failure_false_leaves_consecutive_failures_unchanged(tmp_path: Path):
    """When skip_counts_as_failure=False, skipped_onchain records as success=None (consecutive_failures untouched)."""
    cfg, gov, led = make_stack_v2(tmp_path, skip_counts_as_failure=False)
    assert gov.config.skip_counts_as_failure is False

    # Simulate one real revert first to establish consecutive_failures == 1
    open_order(led, "o1", H1, 1)
    led.settle_from_receipt(rpc_receipt(H1, status=0, gas_used=100_000), eth_usd=ETH_USD)
    assert gov.state.consecutive_failures == 1
    revert_loss = gov.state.daily_loss_usd

    # Now settle a skipped_onchain order
    open_order(led, "o2", H2, 2)
    res = led.settle_from_receipt(rpc_receipt(H2, status=1, gas_used=150_000, logs=[arb_skipped_log(1, 99)]), eth_usd=ETH_USD)
    assert res.result == "skipped_onchain"

    # consecutive_failures must still be exactly 1 (not reset, not incremented)
    assert gov.state.consecutive_failures == 1
    # But gas and loss are charged against daily caps
    assert gov.state.daily_gas_wei_used == (100_000 + 150_000) * GAS_PRICE
    assert gov.state.daily_loss_usd > revert_loss


def test_conflicting_skipped_and_executed_logs_treated_as_revert_with_alert(tmp_path: Path):
    """Having both ArbSkipped and ArbExecuted triggers an alert and is conservatively treated as revert."""
    cfg, gov, led = make_stack_v2(tmp_path)
    open_order(led, "o1", H1, 1)

    conflicting_rcpt = rpc_receipt(
        H1, status=1, gas_used=200_000,
        logs=[arb_skipped_log(0, 100), arb_executed_log(500_000)]
    )
    res = led.settle_from_receipt(conflicting_rcpt, eth_usd=ETH_USD)

    assert res.result == "revert"
    assert res.gross_usd == 0.0
    assert res.alert == "CONFLICTING_SKIPPED_AND_EXECUTED_LOGS"
    assert "CONFLICTING_SKIPPED_AND_EXECUTED_LOGS" in led.get("o1")["settlement"]["alerts"]
    assert gov.state.consecutive_failures == 1


def test_multiple_arb_executed_logs_treated_as_revert_with_alert(tmp_path: Path):
    """Having more than one ArbExecuted log triggers an alert and is conservatively treated as revert."""
    cfg, gov, led = make_stack_v2(tmp_path)
    open_order(led, "o1", H1, 1)

    multi_rcpt = rpc_receipt(
        H1, status=1, gas_used=300_000,
        logs=[arb_executed_log(100_000), arb_executed_log(200_000)]
    )
    res = led.settle_from_receipt(multi_rcpt, eth_usd=ETH_USD)

    assert res.result == "revert"
    assert res.gross_usd == 0.0
    assert res.alert == "MULTIPLE_ARB_EXECUTED_LOGS"
    assert "MULTIPLE_ARB_EXECUTED_LOGS" in led.get("o1")["settlement"]["alerts"]
    assert gov.state.consecutive_failures == 1


def test_v1_multiple_arb_executed_keeps_legacy_behavior(tmp_path: Path):
    """Under v1, multiple ArbExecuted logs are summed and treated as success (legacy behavior), alert is None."""
    cfg = make_cfg(tmp_path)
    gov = Governor(cfg)
    led = ReceiptLedger(tmp_path / "ledger", gov, executor_address=EXECUTOR, executor_version="v1")
    open_order(led, "o1", H1, 1)

    multi_rcpt = rpc_receipt(
        H1, status=1, gas_used=300_000,
        logs=[arb_executed_log(100_000), arb_executed_log(200_000)]
    )
    token_usd = {USDG_ADDR.lower(): (6, 1.0)}
    res = led.settle_from_receipt(multi_rcpt, eth_usd=ETH_USD, token_usd=token_usd)

    assert res.result == "success"
    assert res.gross_usd == pytest.approx(0.3)
    assert res.alert is None

