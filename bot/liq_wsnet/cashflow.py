"""Receipt-bound L1 cash-flow classification; never fills missing amounts with zero."""
from __future__ import annotations

from typing import Any
from Crypto.Hash import keccak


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


def _address(value: Any) -> str | None:
    if not isinstance(value, str) or len(value) != 42 or not value.startswith("0x"):
        return None
    try:
        bytes.fromhex(value[2:])
    except ValueError:
        return None
    return value.lower()


def candidate_attempt_topic() -> str:
    digest = keccak.new(digest_bits=256, data=b"CandidateAttempted(address,bool,uint256,uint256)").digest()
    return "0x" + digest.hex()


def candidate_skipped_topic() -> str:
    digest = keccak.new(digest_bits=256, data=b"CandidateSkipped(address,bytes32)").digest()
    return "0x" + digest.hex()


def _skip_reason_hash(label: str) -> str:
    return "0x" + keccak.new(digest_bits=256, data=label.encode()).hexdigest()


SKIP_REASONS = {
    _skip_reason_hash("UNSUPPORTED_MARKET"): "UNSUPPORTED_MARKET",
    _skip_reason_hash("ZERO_ORACLE_PRICE"): "ZERO_ORACLE_PRICE",
    _skip_reason_hash("ORACLE_REVERT"): "ORACLE_REVERT",
    _skip_reason_hash("HEALTH_CHECK_REVERT"): "HEALTH_CHECK_REVERT",
    _skip_reason_hash("HEALTHY"): "HEALTHY",
}


def _candidate_attempt_from_receipt(row: dict[str, Any], receipt: dict[str, Any],
                                    expected_executor: str, tx_hash: str, block: int,
                                    block_hash: str) -> dict[str, Any] | None:
    contract = _address(expected_executor)
    receipt_to = _address(receipt.get("to"))
    row_to = _address(row.get("to"))
    borrower = _address(row.get("borrower"))
    if not contract or receipt_to != contract or row_to != contract:
        return None
    logs = receipt.get("logs")
    if not contract or not borrower or not isinstance(logs, list):
        return None
    indexed_borrower = "0x" + borrower[2:].rjust(64, "0")
    for log in logs:
        if not isinstance(log, dict):
            continue
        topics = log.get("topics")
        if not isinstance(topics, list) or len(topics) != 2:
            continue
        if (_address(log.get("address")) != contract
                or _hash(topics[0]) != candidate_attempt_topic()
                or str(topics[1]).lower() != indexed_borrower):
            continue
        if (_hash(log.get("transactionHash")) != tx_hash
                or _integer(log.get("blockNumber")) != block
                or _hash(log.get("blockHash")) != block_hash):
            continue
        data = log.get("data")
        if not isinstance(data, str) or not data.startswith("0x") or len(data) != 2 + 96 * 2:
            continue
        try:
            success_word = int(data[2:66], 16)
            repaid_assets = int(data[66:130], 16)
            seized_assets = int(data[130:194], 16)
        except ValueError:
            continue
        if success_word not in (0, 1):
            continue
        return {"log": log, "success": bool(success_word),
                "repaid_assets": repaid_assets, "seized_assets": seized_assets}
    return None


def _candidate_skipped_from_receipt(row: dict[str, Any], receipt: dict[str, Any],
                                    expected_contract: str, tx_hash: str, block: int,
                                    block_hash: str) -> dict[str, Any] | None:
    contract = _address(expected_contract)
    borrower = _address(row.get("borrower"))
    if (not contract or not borrower or _address(row.get("to")) != contract
            or _address(receipt.get("to")) != contract):
        return None
    indexed_borrower = "0x" + borrower[2:].rjust(64, "0")
    logs = receipt.get("logs")
    if not isinstance(logs, list):
        return None
    for log in logs:
        if not isinstance(log, dict):
            continue
        topics = log.get("topics")
        if (not isinstance(topics, list) or len(topics) != 3
                or _address(log.get("address")) != contract
                or _hash(topics[0]) != candidate_skipped_topic()
                or str(topics[1]).lower() != indexed_borrower
                or _hash(log.get("transactionHash")) != tx_hash
                or _integer(log.get("blockNumber")) != block
                or _hash(log.get("blockHash")) != block_hash
                or log.get("data") not in ("0x", "0X")):
            continue
        reason_hash = _hash(topics[2])
        if not reason_hash:
            continue
        return {"log": log, "reason_hash": reason_hash,
                "reason": SKIP_REASONS.get(reason_hash, "UNKNOWN_REASON")}
    return None


def _usdg_transfer_net_raw(receipt: dict[str, Any], executor: str, tx_hash: str,
                           block: int, block_hash: str) -> int | None:
    """Return receipt-local net USDG raw units; None means no canonical transfer evidence."""
    from .intent import USDG
    transfer_topic = "0x" + keccak.new(digest_bits=256, data=b"Transfer(address,address,uint256)").hexdigest()
    executor_topic = "0x" + executor[2:].rjust(64, "0")
    net = 0
    found = False
    for log in receipt.get("logs", []):
        if not isinstance(log, dict):
            continue
        topics = log.get("topics")
        if (_address(log.get("address")) != USDG.lower() or not isinstance(topics, list)
                or len(topics) != 3 or _hash(topics[0]) != transfer_topic
                or _hash(log.get("transactionHash")) != tx_hash
                or _integer(log.get("blockNumber")) != block
                or _hash(log.get("blockHash")) != block_hash):
            continue
        try:
            amount = int(log.get("data", "")[2:], 16)
        except (TypeError, ValueError):
            continue
        if len(log.get("data", "")) != 66:
            continue
        sender, recipient = str(topics[1]).lower(), str(topics[2]).lower()
        if sender == executor_topic:
            net -= amount
            found = True
        if recipient == executor_topic:
            net += amount
            found = True
    return net if found else None


def reconcile_cashflow_event(row: dict[str, Any], expected_executor: str) -> dict[str, Any]:
    """Classify one REAL candidate from structurally matching receipt bytes and log.

    A successful outer transaction is not enough: liquidation outcome also needs
    this executor's CandidateAttempted event for the same tx, block and borrower.
    Raw receipt and token-flow evidence are preserved. USD gross/fee/net remain
    UNKNOWN unless a later evidence parser supplies separately verified values.
    """
    receipt = row.get("receipt")
    expected_executor = _address(expected_executor)
    tx_hash = _hash(row.get("tx_hash") or row.get("signed_tx_hash"))
    included_block = _integer(row.get("included_block"))
    receipt_hash = _hash(receipt.get("transactionHash")) if isinstance(receipt, dict) else None
    receipt_block = _integer(receipt.get("blockNumber")) if isinstance(receipt, dict) else None
    receipt_block_hash = _hash(receipt.get("blockHash")) if isinstance(receipt, dict) else None
    receipt_status = _integer(receipt.get("status")) if isinstance(receipt, dict) else None
    included = bool(
        expected_executor and row.get("mode") == "REAL" and tx_hash and receipt_hash == tx_hash
        and included_block is not None and receipt_block == included_block
        and receipt_block_hash and receipt_status in (0, 1)
    )

    if not included:
        receipt_outcome = "UNKNOWN"
        liquidation_outcome = "UNKNOWN"
        gas_paid_wei = None
        attempt_evidence = None
    else:
        receipt_outcome = "STRUCTURAL_RECEIPT_SUCCESS" if receipt_status == 1 else "STRUCTURAL_RECEIPT_REVERTED"
        gas_used = _integer(receipt.get("gasUsed"))
        effective_gas_price = _integer(receipt.get("effectiveGasPrice"))
        gas_paid_wei = gas_used * effective_gas_price if gas_used is not None and effective_gas_price is not None else None
        if receipt_status == 0:
            liquidation_outcome = "FAIL"
            attempt_evidence = None
        else:
            attempt_evidence = _candidate_attempt_from_receipt(
                row, receipt, expected_executor, tx_hash, included_block, receipt_block_hash
            )
            skip_evidence = _candidate_skipped_from_receipt(
                row, receipt, expected_executor, tx_hash, included_block, receipt_block_hash
            )
            if attempt_evidence is not None:
                liquidation_outcome = "SUCCESS" if attempt_evidence["success"] else "FAIL"
            elif skip_evidence is not None:
                liquidation_outcome = "SKIPPED"
            else:
                liquidation_outcome = "UNKNOWN"

    if not included or receipt_status != 1:
        skip_evidence = None
    transfer_net = (_usdg_transfer_net_raw(receipt, expected_executor, tx_hash,
                      included_block, receipt_block_hash)
                    if included and receipt_status == 1 and expected_executor and receipt_hash
                    and receipt_block_hash else None)
    return {
        "mode": row.get("mode"),
        "verification_scope": "structural receipt/log matching only; not chain verification",
        "rpc_status": "NOT_RUN",
        "tx_hash": tx_hash,
        "included_block": included_block,
        "receipt_outcome": receipt_outcome,
        "liquidation_outcome": liquidation_outcome,
        "receipt_evidence": receipt,
        "candidate_attempt_evidence": attempt_evidence,
        "candidate_skipped_evidence": skip_evidence,
        "token_cashflows": row.get("token_cashflows"),
        "observed_usdg_transfer_net_raw": transfer_net,
        "observed_usdg_transfer_basis": "canonical_receipt_logs_only; raw token units, not USD" if transfer_net is not None else "UNKNOWN",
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
