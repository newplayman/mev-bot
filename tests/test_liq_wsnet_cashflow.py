from bot.liq_wsnet.cashflow import candidate_attempt_topic, candidate_skipped_topic, reconcile_cashflow_event


TX = "0x" + "11" * 32
BLOCK_HASH = "0x" + "22" * 32
BORROWER = "0x" + "33" * 20
EXECUTOR = "0x" + "44" * 20


def attempt_log(success=True, tx_hash=TX, block_hash=BLOCK_HASH, block_number=42,
                borrower=BORROWER):
    return {"address": EXECUTOR, "transactionHash": tx_hash,
            "blockNumber": hex(block_number), "blockHash": block_hash,
            "topics": [candidate_attempt_topic(), "0x" + borrower[2:].rjust(64, "0")],
            "data": "0x" + f"{int(success):064x}{1:064x}{100:064x}"}


def receipt(status=1, logs=None):
    return {"to": EXECUTOR, "transactionHash": TX, "blockNumber": "0x2a", "blockHash": BLOCK_HASH,
            "status": hex(status), "gasUsed": "0x5208", "effectiveGasPrice": "0x3b9aca00",
            "logs": logs or []}


def test_missing_receipt_fee_and_gross_remain_unknown_and_model_is_separate():
    flows = [{"token": "USDG", "amount_raw": "123", "source": "unverified"}]
    row = {"mode": "REAL", "tx_hash": TX, "success": True, "included_block": 42,
           "fee_usd": 0, "gross_profit_usd": 0, "budget_basis": "MODEL_USDG_USD_1",
           "token_cashflows": flows}
    result = reconcile_cashflow_event(row, EXECUTOR)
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
    result = reconcile_cashflow_event(row, EXECUTOR)
    assert result["receipt_outcome"] == "STRUCTURAL_RECEIPT_REVERTED"
    assert result["liquidation_outcome"] == "FAIL"
    assert result["gas_paid_wei"] == 21_000 * 1_000_000_000
    assert result["actual_fee_usd"] is None and result["actual_net_profit_usd"] is None


def test_success_needs_candidate_log_in_the_matching_included_receipt():
    row = {"mode": "REAL", "tx_hash": TX, "included_block": 42,
           "to": EXECUTOR, "borrower": BORROWER,
           "receipt": receipt(logs=[attempt_log()]), "success": False,
           "gross_profit_usd": 99,
           "token_cashflows": [{"token": "USDG", "amount_raw": "7", "log_index": 2}]}
    result = reconcile_cashflow_event(row, EXECUTOR)
    assert result["receipt_outcome"] == "STRUCTURAL_RECEIPT_SUCCESS"
    assert result["liquidation_outcome"] == "SUCCESS"
    assert result["gas_paid_wei"] == 21_000 * 1_000_000_000
    assert result["actual_gross_profit_usd"] is None
    assert result["observed_usdg_transfer_net_raw"] is None
    assert result["reported_or_model_values"]["gross_profit_usd"] == 99
    assert result["token_cashflows"] == row["token_cashflows"]


def test_canonical_candidate_skipped_log_is_terminal_skip_with_actual_gas():
    from Crypto.Hash import keccak
    reason = "0x" + keccak.new(digest_bits=256, data=b"HEALTHY").hexdigest()
    log = {"address":EXECUTOR, "transactionHash":TX, "blockNumber":"0x2a",
        "blockHash":BLOCK_HASH, "topics":[candidate_skipped_topic(),
        "0x"+BORROWER[2:].rjust(64,"0"), reason], "data":"0x"}
    row = {"mode":"REAL", "tx_hash":TX, "included_block":42, "to":EXECUTOR,
           "borrower":BORROWER, "receipt":receipt(logs=[log])}
    result = reconcile_cashflow_event(row, EXECUTOR)
    assert result["liquidation_outcome"] == "SKIPPED"
    assert result["candidate_skipped_evidence"]["reason"] == "HEALTHY"
    assert result["gas_paid_wei"] == 21_000 * 1_000_000_000
    assert result["actual_fee_usd"] is None and result["actual_net_profit_usd"] is None


def test_candidate_skipped_log_must_match_contract_tx_block_and_borrower():
    from Crypto.Hash import keccak
    reason = "0x" + keccak.new(digest_bits=256, data=b"ORACLE_REVERT").hexdigest()
    log = {"address":EXECUTOR, "transactionHash":TX, "blockNumber":"0x2a",
        "blockHash":BLOCK_HASH, "topics":[candidate_skipped_topic(),
        "0x"+BORROWER[2:].rjust(64,"0"), reason], "data":"0x"}
    row = {"mode":"REAL", "tx_hash":TX, "included_block":42, "to":EXECUTOR,
           "borrower":BORROWER, "receipt":receipt(logs=[dict(log, blockHash="0x"+"99"*32)])}
    result = reconcile_cashflow_event(row, EXECUTOR)
    assert result["liquidation_outcome"] == "UNKNOWN"
    assert result["candidate_skipped_evidence"] is None


def test_successful_outer_receipt_without_matching_candidate_event_stays_unknown():
    row = {"mode": "REAL", "tx_hash": TX, "included_block": 42,
           "to": EXECUTOR, "borrower": BORROWER,
           "receipt": receipt(logs=[attempt_log(borrower="0x" + "55" * 20)]),
           "success": True}
    assert reconcile_cashflow_event(row, EXECUTOR)["liquidation_outcome"] == "UNKNOWN"


def test_row_cannot_self_assert_expected_executor():
    row = {"mode": "REAL", "tx_hash": TX, "included_block": 42,
           "to": EXECUTOR, "borrower": BORROWER,
           "receipt": receipt(logs=[attempt_log()])}
    assert reconcile_cashflow_event(row, "0x" + "55" * 20)["liquidation_outcome"] == "UNKNOWN"


def test_canonical_usdg_transfer_receipt_reports_only_raw_net():
    from Crypto.Hash import keccak
    from bot.liq_wsnet.intent import USDG
    topic = "0x" + keccak.new(digest_bits=256, data=b"Transfer(address,address,uint256)").hexdigest()
    recipient = "0x" + "55" * 20
    transfer = {"address": USDG, "transactionHash": TX, "blockNumber": "0x2a",
                "blockHash": BLOCK_HASH,
                "topics": [topic, "0x" + EXECUTOR[2:].rjust(64, "0"),
                           "0x" + recipient[2:].rjust(64, "0")],
                "data": "0x" + f"{12345:064x}"}
    row = {"mode": "REAL", "tx_hash": TX, "included_block": 42,
           "to": EXECUTOR, "borrower": BORROWER,
           "receipt": receipt(logs=[attempt_log(), transfer])}
    result = reconcile_cashflow_event(row, EXECUTOR)
    assert result["observed_usdg_transfer_net_raw"] == -12345
    assert result["actual_net_profit_usd"] is None


def test_fabricated_candidate_attempt_row_is_ignored_without_receipt_log():
    row = {"mode": "REAL", "tx_hash": TX, "included_block": 42,
           "to": EXECUTOR, "borrower": BORROWER,
           "candidate_attempt": {"transactionHash": TX, "blockNumber": 42,
                                "blockHash": BLOCK_HASH, "borrower": BORROWER,
                                "success": True},
           "receipt": receipt(logs=[])}
    result = reconcile_cashflow_event(row, EXECUTOR)
    assert result["liquidation_outcome"] == "UNKNOWN"
    assert result["candidate_attempt_evidence"] is None
    assert result["verification_scope"].startswith("structural receipt/log matching")
    assert result["rpc_status"] == "NOT_RUN"
