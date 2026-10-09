from bot.liq_wsnet.cashflow import reconcile_cashflow_event


TX = "0x" + "11" * 32
BLOCK_HASH = "0x" + "22" * 32
BORROWER = "0x" + "33" * 20


def receipt(status=1):
    return {"transactionHash": TX, "blockNumber": "0x2a", "blockHash": BLOCK_HASH,
            "status": hex(status), "gasUsed": "0x5208", "effectiveGasPrice": "0x3b9aca00"}


def test_missing_receipt_fee_and_gross_remain_unknown_and_model_is_separate():
    flows = [{"token": "USDG", "amount_raw": "123", "source": "unverified"}]
    row = {"mode": "REAL", "tx_hash": TX, "success": True, "included_block": 42,
           "fee_usd": 0, "gross_profit_usd": 0, "budget_basis": "MODEL_USDG_USD_1",
           "token_cashflows": flows}
    result = reconcile_cashflow_event(row)
    assert result["receipt_outcome"] == "UNKNOWN"
    assert result["liquidation_outcome"] == "UNKNOWN"
    assert result["gas_paid_wei"] is None
    assert result["actual_fee_usd"] is None and result["actual_gross_profit_usd"] is None
    assert result["token_cashflows"] == flows
    assert result["reported_or_model_values"]["fee_usd"] == 0
    assert result["reported_or_model_values"]["budget_basis"] == "MODEL_USDG_USD_1"


def test_included_failed_receipt_is_failure_and_only_receipt_proves_gas_wei():
    row = {"mode": "REAL", "tx_hash": TX, "included_block": 42,
           "receipt": receipt(status=0), "success": True}
    result = reconcile_cashflow_event(row)
    assert result["receipt_outcome"] == "INCLUDED_REVERTED"
    assert result["liquidation_outcome"] == "FAIL"
    assert result["gas_paid_wei"] == 21_000 * 1_000_000_000
    assert result["actual_fee_usd"] is None and result["actual_net_profit_usd"] is None


def test_outer_success_needs_matching_candidate_event_for_liquidation_success():
    row = {"mode": "REAL", "tx_hash": TX, "included_block": 42,
           "borrower": BORROWER, "receipt": receipt(status=1), "success": True,
           "gross_profit_usd": 99,
           "candidate_attempt": {"transactionHash": TX, "blockNumber": 42,
                                "blockHash": BLOCK_HASH, "borrower": BORROWER,
                                "success": True},
           "token_cashflows": [{"token": "USDG", "amount_raw": "7", "log_index": 2}]}
    result = reconcile_cashflow_event(row)
    assert result["receipt_outcome"] == "INCLUDED_SUCCESS"
    assert result["liquidation_outcome"] == "SUCCESS"
    assert result["gas_paid_wei"] == 21_000 * 1_000_000_000
    assert result["actual_gross_profit_usd"] is None
    assert result["reported_or_model_values"]["gross_profit_usd"] == 99
    assert result["token_cashflows"] == row["token_cashflows"]
