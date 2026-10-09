"""Receipt-bound L1 cash-flow classification; never fills missing amounts with zero."""
from __future__ import annotations

from typing import Any


def _integer(value: Any) -> int | None:
    if type(value) is int and value >= 0:
        return value
    if isinstance(value, str):
        try:
            result = int(value, 16) if value.startswith(("0x", "0X")) else int(value)
        except ValueError:
            return None
        return result if result >= 0 else None
    return None


def _hash(value: Any) -> str | None:
    if not isinstance(value, str) or len(value) != 66 or not value.startswith("0x"):
        return None
    try:
        bytes.fromhex(value[2:])
    except ValueError:
        return None
    return value.lower()


def reconcile_cashflow_event(row: dict[str, Any]) -> dict[str, Any]:
    """Classify one REAL candidate from an included receipt and its candidate event.

    `receipt` must be a transaction receipt matching the event row's tx hash and
    included block. `candidate_attempt` must be decoded from that receipt's
    CandidateAttempted event and match transaction, block, and borrower. This
    distinguishes a successful outer tx from a liquidation the contract skipped.
    Raw token-flow evidence is preserved verbatim; this function does not infer
    USD value from model estimates or missing gross/fee fields.
    """
    receipt = row.get("receipt")
    tx_hash = _hash(row.get("tx_hash") or row.get("signed_tx_hash"))
    included_block = _integer(row.get("included_block"))
    receipt_hash = _hash(receipt.get("transactionHash")) if isinstance(receipt, dict) else None
    receipt_block = _integer(receipt.get("blockNumber")) if isinstance(receipt, dict) else None
    receipt_block_hash = _hash(receipt.get("blockHash")) if isinstance(receipt, dict) else None
    receipt_status = _integer(receipt.get("status")) if isinstance(receipt, dict) else None
    included = bool(
        row.get("mode") == "REAL" and tx_hash and receipt_hash == tx_hash
        and included_block is not None and receipt_block == included_block
        and receipt_block_hash and receipt_status in (0, 1)
    )

    if not included:
        receipt_outcome = "UNKNOWN"
        liquidation_outcome = "UNKNOWN"
        gas_paid_wei = None
    else:
        receipt_outcome = "INCLUDED_SUCCESS" if receipt_status == 1 else "INCLUDED_REVERTED"
        gas_used = _integer(receipt.get("gasUsed"))
        effective_gas_price = _integer(receipt.get("effectiveGasPrice"))
        gas_paid_wei = gas_used * effective_gas_price if gas_used is not None and effective_gas_price is not None else None
        if receipt_status == 0:
            liquidation_outcome = "FAIL"
        else:
            attempt = row.get("candidate_attempt")
            attempt_matches = (
                isinstance(attempt, dict)
                and _hash(attempt.get("transactionHash")) == tx_hash
                and _integer(attempt.get("blockNumber")) == included_block
                and _hash(attempt.get("blockHash")) == receipt_block_hash
                and isinstance(row.get("borrower"), str)
                and str(attempt.get("borrower", "")).lower() == row["borrower"].lower()
                and type(attempt.get("success")) is bool
            )
            liquidation_outcome = (
                "SUCCESS" if attempt["success"] else "FAIL"
            ) if attempt_matches else "UNKNOWN"

    return {
        "mode": row.get("mode"),
        "tx_hash": tx_hash,
        "included_block": included_block,
        "receipt_outcome": receipt_outcome,
        "liquidation_outcome": liquidation_outcome,
        "receipt_evidence": receipt,
        "candidate_attempt_evidence": row.get("candidate_attempt"),
        "token_cashflows": row.get("token_cashflows"),
        "gas_paid_wei": gas_paid_wei,
        "actual_fee_usd": None,
        "actual_gross_profit_usd": None,
        "actual_net_profit_usd": None,
        "actual_usd_status": "UNKNOWN",
        "reported_or_model_values": {
            "budget_basis": row.get("budget_basis"),
            "gross_profit_usd": row.get("gross_profit_usd"),
            "fee_usd": row.get("fee_usd"),
            "gas_upper_bound_paper_usd": row.get("gas_upper_bound_paper_usd"),
        },
    }
