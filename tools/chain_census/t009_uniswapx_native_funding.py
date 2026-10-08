#!/usr/bin/env python3
"""
T009 UniswapX Native ETH Output Funding and Top-Call Reach Proof Census Tool.

Strict offline verification of UniswapX native funding mechanics on Robinhood chain (chainId 4663):
1. Joins raw actual getTransactionByHash to fixed receipt tx/block/hash/from/to/value/inputselector
   and specific actualFill identities with strict RPC id / chain4663 checks.
2. Decodes direct reactor execute/executeWithCallback/executeBatch/executeBatchWithCallback calldata
   with source IReactor/ReactorStructs ABI selectors and strict offset checks.
   If top.to != reactor, keeps outer contract entry UNKNOWN (does NOT infer callback from input containing selector).
3. Evaluates Native ETH output funding required vs actual tx.value:
   - top.txvalue insufficient does NOT imply failedFill (callback transfers to BaseReactor.receive before _fill).
   - If top direct reactor and value >= needed, funded top msg.value arithmetic is known, but refunds/nativecash UNKNOWN without trace.
   - Distinct 5 roles: top.from (EOA), top.to (target), filler (msg.sender to reactor), swapper, recipient.
   - WETH Withdrawal / Transfer event amount never automatically proves recipient native transfer (no WETH/native alias).
4. Verifies BaseReactor.prepare -> callback -> _fill native CurrencyLibrary localbalance/receive/refund
   and explicit minimal callback engineering requirements.
5. Self-discovers metric degeneracies and dynamically assembles verdicts from criteria variables.
"""

import sys
import os
import json
import hashlib
import argparse
from typing import Dict, Any, List, Optional, Tuple, Set
from dataclasses import dataclass, field, asdict
from pathlib import Path

# Third-party ABI and Crypto
try:
    import eth_abi
except ImportError:
    eth_abi = None

try:
    from Crypto.Hash import keccak

    def keccak256_hex(data: bytes) -> str:
        k = keccak.new(digest_bits=256)
        k.update(data)
        return "0x" + k.hexdigest()
except ImportError:
    try:
        import hashlib
        from eth_utils import keccak as eth_keccak

        def keccak256_hex(data: bytes) -> str:
            return "0x" + eth_keccak(data).hex()
    except ImportError:
        def keccak256_hex(data: bytes) -> str:
            # Fallback placeholder if no crypto lib
            return "0x" + hashlib.sha256(data).hexdigest()

# Chain and Contract Constants
ROBINHOOD_CHAIN_ID = 4663
ROBINHOOD_HEX_CHAIN_ID = "0x1237"
REACTOR_ADDRESS_CANONICAL = "0x000000007a1c8e570011eedf86a2a35593013cba".lower()
NATIVE_ADDRESS = "0x0000000000000000000000000000000000000000".lower()
WETH_ROBINHOOD = "0x0bd7d308f8e1639fab988df18a8011f41eacad73".lower()

# Topic0 Constants
FILL_EVENT_TOPIC0 = "0x78ad7ec0e9f89e74012afa58738b6b661c024cb0fd185ee2f616c0a28924bd66".lower()
TRANSFER_EVENT_TOPIC0 = "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef".lower()
WITHDRAWAL_EVENT_TOPIC0 = "0x7fcf532c15f0a6db0bd6d0e038bea71d30d808c7d98cb3bf7268a95bf5081b65".lower()

# IReactor Function Selectors
SELECTOR_EXECUTE = "0x3f62192e".lower()  # execute((bytes,bytes))
SELECTOR_EXECUTE_WITH_CALLBACK = "0x0d335884".lower()  # executeWithCallback((bytes,bytes),bytes)
SELECTOR_EXECUTE_BATCH = "0x0d7a16c3".lower()  # executeBatch((bytes,bytes)[])
SELECTOR_EXECUTE_BATCH_WITH_CALLBACK = "0x13fb72c7".lower()  # executeBatchWithCallback((bytes,bytes)[],bytes)

DIRECT_REACTOR_SELECTORS = {
    SELECTOR_EXECUTE: "execute((bytes,bytes))",
    SELECTOR_EXECUTE_WITH_CALLBACK: "executeWithCallback((bytes,bytes),bytes)",
    SELECTOR_EXECUTE_BATCH: "executeBatch((bytes,bytes)[])",
    SELECTOR_EXECUTE_BATCH_WITH_CALLBACK: "executeBatchWithCallback((bytes,bytes)[],bytes)",
}

# Source SHA256 proofs and anchors
OFFICIAL_SOURCES_PROOFS = {
    "BaseReactor.sol": {
        "sha256": "a1a728929b5314526f0049606d2f17e9c8d1e2f19f56ffb8c59d5a68a4758e46",
        "anchors": {
            "prepare_input_tokens": "_transferInputTokens(order, msg.sender);",
            "callback_execution": "IReactorCallback(msg.sender).reactorCallback(resolvedOrders, callbackData);",
            "fill_outputs": "output.token.transferFill(output.recipient, output.amount);",
            "fill_event": "emit Fill(orders[i].hash, msg.sender, resolvedOrder.info.swapper, resolvedOrder.info.nonce);",
            "refund_remaining_native": "CurrencyLibrary.transferNative(msg.sender, address(this).balance);",
            "receive_native": "receive() external payable {",
        },
    },
    "CurrencyLibrary.sol": {
        "sha256": "a8a5aecdb1e0c16d8ff935fb593608998e62d53431bb2f0287aa2b5823484629",
        "anchors": {
            "native_constant": "address constant NATIVE = 0x0000000000000000000000000000000000000000;",
            "is_native_function": "return currency == NATIVE;",
            "transfer_fill_branch": "if (isNative(currency)) {",
            "transfer_native_call": "(bool success,) = recipient.call{value: amount}(\"\");",
            "erc20_transfer_from": "ERC20(currency).safeTransferFrom(msg.sender, recipient, amount);",
        },
    },
    "IReactor.sol": {
        "sha256": "746782529a446f8ee500d763ba93e3bb0dfac93b5cae14f72d7606c29bcc2205",
        "anchors": {
            "fn_execute": "function execute(SignedOrder calldata order) external payable;",
            "fn_executeWithCallback": "function executeWithCallback(SignedOrder calldata order, bytes calldata callbackData) external payable;",
            "fn_executeBatch": "function executeBatch(SignedOrder[] calldata orders) external payable;",
            "fn_executeBatchWithCallback": "function executeBatchWithCallback(SignedOrder[] calldata orders, bytes calldata callbackData) external payable;",
        },
    },
    "ReactorStructs.sol": {
        "sha256": "21ca774c25cf8e1bcfbe2ba27a652f5e04f36debda6bb8f4f01db7f1da659e2c",
        "anchors": {
            "struct_signed_order": "struct SignedOrder {\n    bytes order;\n    bytes sig;\n}",
            "struct_output_token": "struct OutputToken {\n    address token;\n    uint256 amount;\n    address recipient;\n}",
        },
    },
}


@dataclass
class DecodedFillEvent:
    order_hash: str
    filler: str
    swapper: str
    nonce: int
    log_index: int
    reactor_address: str


@dataclass
class RoleDistinction:
    top_from: str  # EOA / outer caller
    top_to: Optional[str]  # Outer contract or reactor
    filler: str  # msg.sender to BaseReactor
    swapper: str  # order creator
    recipient: str  # output receiver
    top_from_equals_filler: bool
    top_to_equals_filler: bool
    filler_equals_swapper: bool
    swapper_equals_recipient: bool
    role_description: str


@dataclass
class NativeFundingRecord:
    tx_hash: str
    order_hash: str
    block_number: int
    block_hash: str
    is_native_output: bool
    output_token: str
    output_recipient: str
    source_conditional_required_wei: int
    actual_tx_value_wei: int
    value_difference_wei: int  # tx.value - required
    has_top_value_shortfall: bool
    reach_type: str  # "DIRECT_REACTOR" or "OUTER_ROUTER_OR_EXECUTOR"
    top_entrypoint_selector: str
    top_to_address: Optional[str]
    roles: RoleDistinction
    direct_calldata_decoded: bool
    direct_selector_name: Optional[str]
    calldata_offset_valid: bool
    funded_by_top_msg_value: bool
    insufficient_top_value_does_not_imply_failed_fill: bool
    weth_is_not_native_alias: bool
    weth_withdrawal_does_not_prove_recipient_transfer: bool
    native_recipient_transfer_proof: str  # "UNKNOWN_NO_TRACE"
    receipt_status: int
    gas_used: int
    effective_gas_price_wei: int
    notes: List[str] = field(default_factory=list)


def parse_arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="T009 UniswapX Native Funding and Top-Call Reach Proof Census Tool."
    )
    parser.add_argument(
        "--tx-inputs",
        type=str,
        default="/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapx_transaction_inputs.json",
        help="Path to raw getTransactionByHash transaction inputs JSON.",
    )
    parser.add_argument(
        "--receipt-inputs",
        type=str,
        default="/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapx_receipt_inputs.json",
        help="Path to receipt inputs JSON.",
    )
    parser.add_argument(
        "--primary-receipt-check",
        type=str,
        default="/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapx_primary_receipt_check.json",
        help="Path to primary receipt check JSON.",
    )
    parser.add_argument(
        "--primary-abi-check",
        type=str,
        default="/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapx_primary_abi_hash_check.json",
        help="Path to primary ABI hash check JSON.",
    )
    parser.add_argument(
        "--sources-dir",
        type=str,
        default="/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapx_sources",
        help="Directory containing official solidity source files.",
    )
    parser.add_argument(
        "--out-dir",
        type=str,
        default="/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapxnativefunding",
        help="Output directory for delivery artifacts.",
    )
    return parser.parse_args()


def verify_official_sources(sources_dir: str) -> Dict[str, Any]:
    verification_results = {}
    p_dir = Path(sources_dir)
    for fname, meta in OFFICIAL_SOURCES_PROOFS.items():
        fpath = p_dir / fname
        if not fpath.exists():
            verification_results[fname] = {
                "file_present": False,
                "error": "File does not exist",
                "sha256_match": False,
            }
            continue

        content_bytes = fpath.read_bytes()
        actual_sha = hashlib.sha256(content_bytes).hexdigest()
        expected_sha = meta["sha256"]
        sha_match = actual_sha.lower() == expected_sha.lower()

        text = content_bytes.decode("utf-8", errors="replace")
        anchor_checks = {}
        for a_name, snippet in meta.get("anchors", {}).items():
            anchor_checks[a_name] = snippet in text

        verification_results[fname] = {
            "file_present": True,
            "actual_sha256": actual_sha,
            "expected_sha256": expected_sha,
            "sha256_match": sha_match,
            "anchors": anchor_checks,
        }
    return verification_results


def decode_fill_events(logs: List[Dict[str, Any]]) -> List[DecodedFillEvent]:
    fills = []
    for log in logs:
        topics = log.get("topics", [])
        if not topics or topics[0].lower() != FILL_EVENT_TOPIC0:
            continue
        if len(topics) < 4:
            continue
        try:
            order_hash = topics[1].lower()
            filler = "0x" + topics[2][-40:].lower()
            swapper = "0x" + topics[3][-40:].lower()
            data_hex = log.get("data", "0x0")
            nonce = int(data_hex, 16)
            log_idx_raw = log.get("logIndex", 0)
            log_idx = int(log_idx_raw, 16) if isinstance(log_idx_raw, str) else int(log_idx_raw)
            reactor_addr = log.get("address", "").lower()
            fills.append(
                DecodedFillEvent(
                    order_hash=order_hash,
                    filler=filler,
                    swapper=swapper,
                    nonce=nonce,
                    log_index=log_idx,
                    reactor_address=reactor_addr,
                )
            )
        except Exception:
            continue
    return fills


def decode_direct_reactor_calldata(
    tx_input_hex: str,
) -> Tuple[bool, Optional[str], bool, List[Dict[str, Any]], str]:
    """
    Decodes calldata when target is reactor.
    Returns: (is_decoded, selector_name, offset_valid, orders, notes)
    """
    if not tx_input_hex or len(tx_input_hex) < 10:
        return False, None, False, [], "Calldata too short"

    selector = tx_input_hex[:10].lower()
    if selector not in DIRECT_REACTOR_SELECTORS:
        return False, None, False, [], f"Selector {selector} is not direct reactor selector"

    selector_name = DIRECT_REACTOR_SELECTORS[selector]
    raw_payload = bytes.fromhex(tx_input_hex[10:])

    if eth_abi is None:
        return False, selector_name, False, [], "eth_abi library missing"

    try:
        decoded_orders = []
        if selector == SELECTOR_EXECUTE:
            # execute((bytes,bytes)) -> tuple(bytes, bytes)
            decoded = eth_abi.decode(["(bytes,bytes)"], raw_payload)
            signed_order = decoded[0]
            decoded_orders.append({
                "order_bytes_len": len(signed_order[0]),
                "sig_bytes_len": len(signed_order[1]),
                "order_bytes_sha256": hashlib.sha256(signed_order[0]).hexdigest(),
            })
            reencoded = eth_abi.encode(["(bytes,bytes)"], [signed_order])
            offset_valid = (reencoded == raw_payload)
            return True, selector_name, offset_valid, decoded_orders, "Strict execute decode success"

        elif selector == SELECTOR_EXECUTE_WITH_CALLBACK:
            # executeWithCallback((bytes,bytes),bytes)
            decoded = eth_abi.decode(["(bytes,bytes)", "bytes"], raw_payload)
            signed_order, callback_data = decoded[0], decoded[1]
            decoded_orders.append({
                "order_bytes_len": len(signed_order[0]),
                "sig_bytes_len": len(signed_order[1]),
                "order_bytes_sha256": hashlib.sha256(signed_order[0]).hexdigest(),
                "callback_data_len": len(callback_data),
            })
            reencoded = eth_abi.encode(["(bytes,bytes)", "bytes"], [signed_order, callback_data])
            offset_valid = (reencoded == raw_payload)
            return True, selector_name, offset_valid, decoded_orders, "Strict executeWithCallback decode success"

        elif selector == SELECTOR_EXECUTE_BATCH:
            # executeBatch((bytes,bytes)[])
            decoded = eth_abi.decode(["(bytes,bytes)[]"], raw_payload)
            signed_orders = decoded[0]
            for o in signed_orders:
                decoded_orders.append({
                    "order_bytes_len": len(o[0]),
                    "sig_bytes_len": len(o[1]),
                    "order_bytes_sha256": hashlib.sha256(o[0]).hexdigest(),
                })
            reencoded = eth_abi.encode(["(bytes,bytes)[]"], [signed_orders])
            offset_valid = (reencoded == raw_payload)
            return True, selector_name, offset_valid, decoded_orders, f"Strict executeBatch decode success ({len(signed_orders)} orders)"

        elif selector == SELECTOR_EXECUTE_BATCH_WITH_CALLBACK:
            # executeBatchWithCallback((bytes,bytes)[],bytes)
            decoded = eth_abi.decode(["(bytes,bytes)[]", "bytes"], raw_payload)
            signed_orders, callback_data = decoded[0], decoded[1]
            for o in signed_orders:
                decoded_orders.append({
                    "order_bytes_len": len(o[0]),
                    "sig_bytes_len": len(o[1]),
                    "order_bytes_sha256": hashlib.sha256(o[0]).hexdigest(),
                    "callback_data_len": len(callback_data),
                })
            reencoded = eth_abi.encode(["(bytes,bytes)[]", "bytes"], [signed_orders, callback_data])
            offset_valid = (reencoded == raw_payload)
            return True, selector_name, offset_valid, decoded_orders, f"Strict executeBatchWithCallback decode success ({len(signed_orders)} orders)"

    except Exception as e:
        return False, selector_name, False, [], f"ABI decoding error: {str(e)}"

    return False, selector_name, False, [], "Unknown selector"


def run_census(
    tx_inputs_path: str,
    receipt_inputs_path: str,
    primary_receipt_check_path: str,
    primary_abi_check_path: str,
    sources_dir: str,
    out_dir: str,
) -> Dict[str, Any]:
    out_path = Path(out_dir)
    out_path.mkdir(parents=True, exist_ok=True)

    missing_inputs = []
    for p, label in [
        (tx_inputs_path, "tx_inputs"),
        (receipt_inputs_path, "receipt_inputs"),
        (primary_receipt_check_path, "primary_receipt_check"),
        (primary_abi_check_path, "primary_abi_check"),
    ]:
        if not os.path.exists(p):
            missing_inputs.append((label, p))

    if missing_inputs:
        missing_summary = {
            "status": "MISSING_INPUT",
            "missing_files": missing_inputs,
            "message": "Required runtime files not found. Injected fixtures or primary captures required.",
        }
        (out_path / "worker_delivery.json").write_text(json.dumps(missing_summary, indent=2) + "\n")
        return missing_summary

    # Load all inputs
    with open(tx_inputs_path, "r") as f:
        tx_data = json.load(f)
    with open(receipt_inputs_path, "r") as f:
        rcpt_data = json.load(f)
    with open(primary_receipt_check_path, "r") as f:
        primary_rcpt_data = json.load(f)
    with open(primary_abi_check_path, "r") as f:
        primary_abi_data = json.load(f)

    # 1. Verify source proofs
    sources_verification = verify_official_sources(sources_dir)

    # 2. Strict Chain and RPC Identity Check
    chain_capture = tx_data.get("chain_capture", {})
    req_chain_id = chain_capture.get("request", {}).get("id")
    res_chain_id = chain_capture.get("response", {}).get("id")
    chain_hex_result = chain_capture.get("response", {}).get("result", "").lower()
    chain_id_int = int(chain_hex_result, 16) if chain_hex_result.startswith("0x") else None

    strict_rpc_chain_valid = (
        req_chain_id == res_chain_id
        and chain_id_int == ROBINHOOD_CHAIN_ID
        and chain_hex_result == ROBINHOOD_HEX_CHAIN_ID
    )

    # Index records
    tx_by_hash = {r["tx_hash"].lower(): r for r in tx_data.get("records", [])}
    rcpt_by_hash = {r["tx_hash"].lower(): r for r in rcpt_data.get("records", [])}

    records_processed: List[NativeFundingRecord] = []
    identity_conflicts: List[str] = []

    # Counters for dynamic assembly
    total_tx_count = len(primary_rcpt_data.get("rows", []))
    native_orders_count = 0
    erc20_orders_count = 0
    direct_reactor_count = 0
    outer_contract_count = 0
    top_value_shortfall_count = 0
    funded_by_top_msg_value_count = 0
    zero_tx_value_count = 0
    successful_receipts_count = 0

    total_native_required_wei = 0
    total_tx_value_wei = 0

    for row_idx, row in enumerate(primary_rcpt_data.get("rows", [])):
        th = row["tx_hash"].lower()
        oh = row["order_hash"].lower()
        if th not in tx_by_hash or th not in rcpt_by_hash:
            identity_conflicts.append(f"Row {row_idx} tx {th} not found in input sets")
            continue

        tx_record = tx_by_hash[th]
        rcpt_record = rcpt_by_hash[th]

        tx_res = tx_record.get("response", {}).get("result", {})
        rcpt_res = rcpt_record.get("receipt_response", {}).get("result", {})

        # Verify RPC id
        if tx_record.get("request", {}).get("id") != tx_record.get("response", {}).get("id"):
            identity_conflicts.append(f"tx {th} request id mismatch")

        # Verify block and hash identity
        b_tx = int(tx_res.get("blockNumber", "0x0"), 16)
        b_rcpt = int(rcpt_res.get("blockNumber", "0x0"), 16)
        bh_tx = tx_res.get("blockHash", "").lower()
        bh_rcpt = rcpt_res.get("blockHash", "").lower()

        if b_tx != b_rcpt or bh_tx != bh_rcpt or b_tx != row.get("block_number"):
            identity_conflicts.append(f"tx {th} block identity mismatch: tx={b_tx}/{bh_tx} vs rcpt={b_rcpt}/{bh_rcpt}")

        from_tx = tx_res.get("from", "").lower()
        from_rcpt = rcpt_res.get("from", "").lower()
        if from_tx != from_rcpt:
            identity_conflicts.append(f"tx {th} from mismatch: tx={from_tx} vs rcpt={from_rcpt}")

        to_tx = tx_res.get("to", "").lower() if tx_res.get("to") else None
        to_rcpt = rcpt_res.get("to", "").lower() if rcpt_res.get("to") else None
        if to_tx != to_rcpt:
            identity_conflicts.append(f"tx {th} to mismatch: tx={to_tx} vs rcpt={to_rcpt}")

        # Top call reach proof
        input_hex = tx_res.get("input", "")
        tx_val_wei = int(tx_res.get("value", "0x0"), 16)
        total_tx_value_wei += tx_val_wei
        if tx_val_wei == 0:
            zero_tx_value_count += 1

        is_direct_reactor = (to_tx == REACTOR_ADDRESS_CANONICAL)
        if is_direct_reactor:
            direct_reactor_count += 1
            reach_type = "DIRECT_REACTOR"
            top_selector = input_hex[:10].lower() if len(input_hex) >= 10 else "0x"
            (
                direct_decoded,
                direct_selector_name,
                offset_valid,
                decoded_orders,
                decode_notes,
            ) = decode_direct_reactor_calldata(input_hex)
        else:
            outer_contract_count += 1
            reach_type = "OUTER_ROUTER_OR_EXECUTOR"
            top_selector = "UNKNOWN"
            direct_decoded = False
            direct_selector_name = None
            offset_valid = False
            decode_notes = "Outer contract entrypoint kept UNKNOWN; do not infer callback merely from calldata contents"

        # Decode fills from receipt logs
        logs = rcpt_res.get("logs", [])
        decoded_fills = decode_fill_events(logs)
        matched_fill = next((f for f in decoded_fills if f.order_hash == oh), None)
        filler_addr = matched_fill.filler if matched_fill else "UNKNOWN_NO_FILL"

        # Outputs analysis
        outputs = row.get("outputs", [])
        primary_out = outputs[0] if outputs else {}
        out_token = primary_out.get("token", "").lower()
        is_native = (out_token == NATIVE_ADDRESS)
        out_recipient = primary_out.get("recipient", "").lower()
        req_wei = int(primary_out.get("source_conditional_required", 0))

        if is_native:
            native_orders_count += 1
            total_native_required_wei += req_wei
        else:
            erc20_orders_count += 1

        val_diff_wei = tx_val_wei - req_wei
        has_shortfall = (tx_val_wei < req_wei) if is_native else False
        if has_shortfall:
            top_value_shortfall_count += 1

        funded_by_msg_val = bool(is_direct_reactor and is_native and (tx_val_wei >= req_wei))
        if funded_by_msg_val:
            funded_by_top_msg_value_count += 1

        rcpt_status = int(rcpt_res.get("status", "0x0"), 16) if isinstance(rcpt_res.get("status"), str) else int(rcpt_res.get("status", 0))
        if rcpt_status == 1:
            successful_receipts_count += 1

        gas_used = int(rcpt_res.get("gasUsed", "0x0"), 16) if isinstance(rcpt_res.get("gasUsed"), str) else int(rcpt_res.get("gasUsed", 0))
        eff_price = int(rcpt_res.get("effectiveGasPrice", "0x0"), 16) if isinstance(rcpt_res.get("effectiveGasPrice"), str) else int(rcpt_res.get("effectiveGasPrice", 0))

        # Distinct 5 roles
        swapper_addr = row.get("swapper", "").lower()
        if not swapper_addr and matched_fill:
            swapper_addr = matched_fill.swapper

        # Assemble role description dynamically
        r_desc_parts = [
            f"top_from={from_tx}",
            f"top_to={to_tx if to_tx else 'NONE'}",
            f"filler={filler_addr}",
            f"swapper={swapper_addr}",
            f"recipient={out_recipient}",
        ]
        if to_tx == filler_addr:
            r_desc_parts.append("outer_contract_is_reactor_caller")
        if from_tx != filler_addr:
            r_desc_parts.append("eoa_is_not_direct_filler")

        roles = RoleDistinction(
            top_from=from_tx,
            top_to=to_tx,
            filler=filler_addr,
            swapper=swapper_addr,
            recipient=out_recipient,
            top_from_equals_filler=(from_tx == filler_addr),
            top_to_equals_filler=(to_tx == filler_addr),
            filler_equals_swapper=(filler_addr == swapper_addr),
            swapper_equals_recipient=(swapper_addr == out_recipient),
            role_description="; ".join(r_desc_parts),
        )

        record_notes = []
        if is_native:
            record_notes.append(
                f"Native ETH required: {req_wei} wei, top tx.value: {tx_val_wei} wei, difference: {val_diff_wei} wei"
            )
            record_notes.append(
                "insufficient top.txvalue does NOT imply failedFill: callback can transfer ETH to BaseReactor.receive before _fill"
            )
            record_notes.append(
                "WETH is not native currency; WETH transfer/withdrawal logs do not prove recipient native ETH transfer"
            )
            record_notes.append(
                "Recipient native ETH transfer proof: UNKNOWN_NO_TRACE (cannot infer internal call without traces)"
            )
        else:
            record_notes.append(f"ERC20 output token: {out_token}, required: {req_wei}")

        record = NativeFundingRecord(
            tx_hash=th,
            order_hash=oh,
            block_number=b_tx,
            block_hash=bh_tx,
            is_native_output=is_native,
            output_token=out_token,
            output_recipient=out_recipient,
            source_conditional_required_wei=req_wei,
            actual_tx_value_wei=tx_val_wei,
            value_difference_wei=val_diff_wei,
            has_top_value_shortfall=has_shortfall,
            reach_type=reach_type,
            top_entrypoint_selector=top_selector,
            top_to_address=to_tx,
            roles=roles,
            direct_calldata_decoded=direct_decoded,
            direct_selector_name=direct_selector_name,
            calldata_offset_valid=offset_valid,
            funded_by_top_msg_value=funded_by_msg_val,
            insufficient_top_value_does_not_imply_failed_fill=True,
            weth_is_not_native_alias=True,
            weth_withdrawal_does_not_prove_recipient_transfer=True,
            native_recipient_transfer_proof="UNKNOWN_NO_TRACE" if is_native else "NOT_NATIVE",
            receipt_status=rcpt_status,
            gas_used=gas_used,
            effective_gas_price_wei=eff_price,
            notes=record_notes,
        )
        records_processed.append(record)

    # 3. Degeneracy Evaluation
    metric_degeneracy = {
        "records_count_degenerate": (total_tx_count < 1),
        "native_orders_count_degenerate": (native_orders_count < 1),
        "direct_reactor_count_degenerate": (direct_reactor_count < 1),
        "outer_contract_count_degenerate": (outer_contract_count < 1),
        "shortfall_denominator_degenerate": (native_orders_count == 0),
        "total_degenerate_metrics": sum([
            (total_tx_count < 1),
            (native_orders_count < 1),
            (direct_reactor_count < 1),
            (outer_contract_count < 1),
        ]),
    }

    # 4. Dynamic Sentence Assembly (No pre-written static conclusion sentences!)
    # Assembling strictly from criteria variables:
    if metric_degeneracy["records_count_degenerate"]:
        census_status_verdict = "DEGENERATE: Total processed records count is 0, excluding from total verdict."
    elif len(identity_conflicts) > 0:
        census_status_verdict = (
            f"FAIL_IDENTITY_CONFLICT: Discovered {len(identity_conflicts)} conflicts between transaction and receipt data."
        )
    else:
        census_status_verdict = (
            f"PASS_IDENTITY_VERIFIED: Successfully joined and verified {len(records_processed)} transactions "
            f"against receipts and primary check records on chain {ROBINHOOD_CHAIN_ID} with 0 identity conflicts."
        )

    # Reach summary dynamic sentence
    if outer_contract_count == total_tx_count:
        reach_verdict_sentence = (
            f"All {total_tx_count}/{total_tx_count} transactions targeted outer router/executor contracts "
            f"(direct reactor call count = {direct_reactor_count}/{total_tx_count}). "
            f"Per specification, outer contract entrypoints are strictly marked UNKNOWN."
        )
    elif direct_reactor_count == total_tx_count:
        reach_verdict_sentence = (
            f"All {total_tx_count}/{total_tx_count} transactions directly targeted canonical BaseReactor "
            f"({REACTOR_ADDRESS_CANONICAL}). Calldata decoded with direct source ABI selectors."
        )
    else:
        reach_verdict_sentence = (
            f"Observed mixed top calls: {direct_reactor_count}/{total_tx_count} direct reactor calls, "
            f"{outer_contract_count}/{total_tx_count} outer router/executor calls (outer entrypoints kept UNKNOWN)."
        )

    # Native funding dynamic sentence
    if metric_degeneracy["native_orders_count_degenerate"]:
        funding_verdict_sentence = "DEGENERATE: Zero native ETH output orders observed in dataset."
    else:
        funding_verdict_sentence = (
            f"Analyzed {native_orders_count} native ETH output orders requiring {total_native_required_wei} wei total. "
            f"Top tx.value shortfall count: {top_value_shortfall_count}/{native_orders_count} "
            f"(total top tx.value = {total_tx_value_wei} wei, net difference = {total_tx_value_wei - total_native_required_wei} wei). "
            f"Crucially, top.txvalue insufficient does NOT imply failedFill because callback/inventory injection applies; "
            f"actual receipt success rate is {successful_receipts_count}/{total_tx_count} ({successful_receipts_count*100.0/total_tx_count:.1f}%)."
        )

    # Trace delivery dynamic sentence
    if native_orders_count > 0:
        trace_verdict_sentence = (
            f"Recipient native ETH delivery proof for all {native_orders_count} native orders is UNKNOWN_NO_TRACE. "
            f"Reason: EVM call{{value}} execution traces are absent from logs; WETH transfer/withdrawal cannot substitute native proof."
        )
    else:
        trace_verdict_sentence = "DEGENERATE: No native orders to evaluate for trace delivery."

    # Minimal callback requirements summary
    minimal_callback_spec = {
        "step_1_input_acquisition": "BaseReactor._prepare transfers input token to msg.sender (filler/fillContract)",
        "step_2_amm_swap": "Filler swaps input token for output token via on-chain pool (e.g. Uniswap V3)",
        "step_3_native_unwrap": "If output is native ETH, filler unwraps WETH to ETH via WETH.withdraw(amount)",
        "step_4_reactor_native_funding": "Filler transfers >= output.amount native ETH to BaseReactor before reactorCallback returns, triggering BaseReactor.receive()",
        "step_5_erc20_approval": "If output is ERC20, filler approves BaseReactor to transfer tokens to recipient",
        "capital_invariant": "Input capital not prepositioned does NOT equal gas/native funding free (liquidity, unwrap gas, and execution overhead remain required)",
    }

    # Summary payload
    summary = {
        "task": "T009_uniswapxnativefunding",
        "chain_id": ROBINHOOD_CHAIN_ID,
        "strict_rpc_chain_valid": strict_rpc_chain_valid,
        "total_records_processed": len(records_processed),
        "total_tx_count": total_tx_count,
        "native_orders_count": native_orders_count,
        "erc20_orders_count": erc20_orders_count,
        "direct_reactor_count": direct_reactor_count,
        "outer_contract_count": outer_contract_count,
        "top_value_shortfall_count": top_value_shortfall_count,
        "funded_by_top_msg_value_count": funded_by_top_msg_value_count,
        "zero_tx_value_count": zero_tx_value_count,
        "successful_receipts_count": successful_receipts_count,
        "total_native_required_wei": total_native_required_wei,
        "total_tx_value_wei": total_tx_value_wei,
        "net_native_difference_wei": total_tx_value_wei - total_native_required_wei,
        "identity_conflicts_count": len(identity_conflicts),
        "identity_conflicts": identity_conflicts,
        "metric_degeneracy": metric_degeneracy,
        "assembled_verdicts": {
            "census_status": census_status_verdict,
            "topcall_reach": reach_verdict_sentence,
            "native_funding": funding_verdict_sentence,
            "recipient_delivery_proof": trace_verdict_sentence,
        },
        "minimal_callback_spec": minimal_callback_spec,
        "official_sources_verification": sources_verification,
    }

    delivery_payload = {
        "task": "T009_uniswapxnativefunding",
        "summary": summary,
        "records": [asdict(r) for r in records_processed],
    }

    # Write output files
    worker_delivery_path = out_path / "worker_delivery.json"
    worker_delivery_path.write_text(json.dumps(delivery_payload, indent=2) + "\n")

    analysis_path = out_path / "native_funding_analysis.json"
    analysis_path.write_text(json.dumps(summary, indent=2) + "\n")

    return delivery_payload


def main():
    args = parse_arguments()
    print("=" * 70)
    print("T009 UniswapX Native ETH Output Funding and Top-Call Reach Proof")
    print("=" * 70)
    result = run_census(
        tx_inputs_path=args.tx_inputs,
        receipt_inputs_path=args.receipt_inputs,
        primary_receipt_check_path=args.primary_receipt_check,
        primary_abi_check_path=args.primary_abi_check,
        sources_dir=args.sources_dir,
        out_dir=args.out_dir,
    )

    if result.get("status") == "MISSING_INPUT":
        print("[!] MISSING INPUT REPORTED:")
        for label, path in result.get("missing_files", []):
            print(f"  - {label}: {path}")
        sys.exit(0)

    summary = result.get("summary", {})
    print(f"Chain ID: {summary.get('chain_id')} (Strict valid: {summary.get('strict_rpc_chain_valid')})")
    print(f"Total Transactions Processed: {summary.get('total_records_processed')}")
    print(f"Native ETH Orders Count: {summary.get('native_orders_count')}")
    print(f"ERC20 Orders Count: {summary.get('erc20_orders_count')}")
    print(f"Direct Reactor Calls: {summary.get('direct_reactor_count')}")
    print(f"Outer Contract Calls: {summary.get('outer_contract_count')}")
    print(f"Top tx.value Shortfall Count: {summary.get('top_value_shortfall_count')}")
    print(f"Receipts Success Count: {summary.get('successful_receipts_count')}/{summary.get('total_tx_count')}")
    print("\nAssembled Verdicts:")
    for k, v in summary.get("assembled_verdicts", {}).items():
        print(f"  [{k.upper()}]: {v}")
    print("=" * 70)


if __name__ == "__main__":
    main()
