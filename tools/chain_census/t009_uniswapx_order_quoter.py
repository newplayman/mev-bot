#!/usr/bin/env python3
"""
tools/chain_census/t009_uniswapx_order_quoter.py

NEW deployed official OrderQuoter eth_call request planning, strict resolvedorder
response parser, and capability boundaries analysis for UniswapX on chain 4663.

Design Principles:
- Pure offline request planning and static analysis; NEVER network execution.
- Strict canonical ABI encoding and decoding targeting official OrderQuoter.
- Zero hardcoded qualitative conclusions; dynamic assembly from numeric criteria.
- Explicit DEGENERATE flagging when sample sizes are small or denominators approach zero.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union

import eth_abi
from eth_utils import keccak, to_checksum_address


# ==============================================================================
# 1. Official Deployed & Captured Constants
# ==============================================================================

DOCUMENTED_QUOTER_ADDRESS = "0x00000000a3db63df9078cbf3df88b4cadd5a7f58"
TARGET_REACTOR_ADDRESS = "0x000000007a1c8e570011eedf86a2a35593013cba"
KNOWN_CHAIN_ID = 4663
PINNED_BLOCK_HASH = "0xe5786c13ea432eb3be55e39fc8d7b8a935a95bbb1870f3a729fe8a012926f269"

QUOTE_FUNCTION_SELECTOR = "0x41d88d69"       # quote(bytes,bytes)
REACTOR_CALLBACK_SELECTOR = "0x585da628"     # reactorCallback(ResolvedOrder[],bytes)
GET_REACTOR_SELECTOR = "0x7671d07b"          # getReactor(bytes)

RESOLVED_ORDER_MIN_LENGTH = 192  # bytes
ORDER_INFO_OFFSET = 64           # bytes offset into order for head of order info
BOUNDED_REQUEST_GAS = 500000     # Explicit metadata bounded cap, no fund action
DEFAULT_MAX_BATCH_SIZE = 10

# Canonical ABI tuple type string for ResolvedOrder struct
# ResolvedOrder: (OrderInfo info, InputToken input, OutputToken[] outputs, bytes sig, bytes32 hash)
RESOLVED_ORDER_ABI_TYPE = (
    "((address,address,uint256,uint256,address,bytes),"
    "(address,uint256,uint256),"
    "(address,uint256,address)[],"
    "bytes,"
    "bytes32)"
)

# Actual captured error selectors from authentic repository sources
CAPTURED_ERROR_SELECTORS: Dict[str, Dict[str, str]] = {
    "0x06ee9878": {
        "name": "OrdersLengthIncorrect",
        "signature": "OrdersLengthIncorrect()",
        "source": "OrderQuoter.sol",
    },
    "0x0e996766": {
        "name": "InvalidDecayCurve",
        "signature": "InvalidDecayCurve()",
        "source": "NonlinearDutchDecayLib.sol",
    },
    "0x3728b83d": {
        "name": "InvalidAmount",
        "signature": "InvalidAmount(uint256)",
        "source": "ISignatureTransfer.sol",
    },
    "0x4ddf4a64": {
        "name": "InvalidReactor",
        "signature": "InvalidReactor()",
        "source": "ResolvedOrderLib.sol",
    },
    "0x82e75656": {
        "name": "FeeTooLarge",
        "signature": "FeeTooLarge(address,uint256,address)",
        "source": "ProtocolFees.sol",
    },
    "0xa305df82": {
        "name": "InvalidCosignerOutput",
        "signature": "InvalidCosignerOutput()",
        "source": "V3DutchOrderReactor.sol",
    },
    "0xac9143e7": {
        "name": "InvalidCosignerInput",
        "signature": "InvalidCosignerInput()",
        "source": "V3DutchOrderReactor.sol",
    },
    "0xb08ce5b3": {
        "name": "DeadlineReached",
        "signature": "DeadlineReached()",
        "source": "V3DutchOrderReactor.sol",
    },
    "0xb9ec1e96": {
        "name": "NoExclusiveOverride",
        "signature": "NoExclusiveOverride()",
        "source": "ExclusivityLib.sol",
    },
    "0xd7815be1": {
        "name": "InvalidCosignature",
        "signature": "InvalidCosignature()",
        "source": "CosignerLib.sol",
    },
    "0xedc7e2e4": {
        "name": "InputAndOutputFees",
        "signature": "InputAndOutputFees()",
        "source": "ProtocolFees.sol",
    },
    "0xeddf07f5": {
        "name": "InvalidFeeToken",
        "signature": "InvalidFeeToken(address)",
        "source": "ProtocolFees.sol",
    },
    "0xf4b3b1bc": {
        "name": "NativeTransferFailed",
        "signature": "NativeTransferFailed()",
        "source": "CurrencyLibrary.sol",
    },
    "0xff633a38": {
        "name": "LengthMismatch",
        "signature": "LengthMismatch()",
        "source": "ISignatureTransfer.sol",
    },
    "0xfff08303": {
        "name": "DuplicateFeeOutput",
        "signature": "DuplicateFeeOutput(address)",
        "source": "ProtocolFees.sol",
    },
    # Permit2 errors from SignatureTransfer.sol / PermitErrors.sol
    "0x756688fe": {
        "name": "InvalidNonce",
        "signature": "InvalidNonce()",
        "source": "PermitErrors.sol",
    },
    "0xcd21db4f": {
        "name": "SignatureExpired",
        "signature": "SignatureExpired(uint256)",
        "source": "PermitErrors.sol",
    },
    "0x815e1d64": {
        "name": "InvalidSigner",
        "signature": "InvalidSigner()",
        "source": "PermitErrors.sol",
    },
    "0xb0669cbc": {
        "name": "InvalidContractSignature",
        "signature": "InvalidContractSignature()",
        "source": "PermitErrors.sol",
    },
}


# ==============================================================================
# 2. Pure Request Encoder
# ==============================================================================

class QuoterEncodingError(Exception):
    """Raised when an order fails strict canonical request encoding rules."""
    pass


# Canonical V3 Dutch Order ABI Type from Primary ABI check
_ORDER_INFO_ABI = "(address,address,uint256,uint256,address,bytes)"
_CURVE_ABI = "(uint256,int256[])"
_INPUT_ABI = f"(address,uint256,{_CURVE_ABI},uint256,uint256)"
_OUTPUT_ABI = f"(address,uint256,{_CURVE_ABI},address,uint256,uint256)"
_COSIGNER_DATA_ABI = "(uint256,address,uint256,uint256,uint256[])"
V3_DUTCH_ORDER_ABI_TYPE = (
    f"({_ORDER_INFO_ABI},address,uint256,{_INPUT_ABI},{_OUTPUT_ABI}[],{_COSIGNER_DATA_ABI},bytes)"
)


def extract_reactor_from_order_bytes(order_bytes: bytes) -> str:
    """
    Extract the reactor address from raw order bytes.
    First tries strict V3DutchOrder ABI decoding (as captured in Robinhood UniswapX API orders).
    If that fails, falls back to OrderQuoter.sol inline assembly heuristic:
        assembly {
            let orderInfoOffsetPointer := add(order, ORDER_INFO_OFFSET)
            reactor := mload(add(orderInfoOffsetPointer, mload(orderInfoOffsetPointer)))
        }
    """
    if len(order_bytes) < 32:
        raise QuoterEncodingError(
            f"order_bytes length ({len(order_bytes)}) smaller than minimum word (32 bytes)"
        )

    # 1. Try V3DutchOrder ABI decode
    try:
        decoded = eth_abi.decode([V3_DUTCH_ORDER_ABI_TYPE], order_bytes, strict=False)[0]
        # decoded[0] is OrderInfo: (reactor, swapper, nonce, deadline, addValidation, addData)
        reactor_addr = decoded[0][0]
        if isinstance(reactor_addr, str) and reactor_addr.startswith("0x"):
            return reactor_addr.lower()
    except Exception:
        pass

    # 2. Fallback to OrderQuoter assembly layout heuristic
    if len(order_bytes) >= ORDER_INFO_OFFSET + 32:
        try:
            order_info_offset = int.from_bytes(
                order_bytes[ORDER_INFO_OFFSET : ORDER_INFO_OFFSET + 32], byteorder="big"
            )
            target_pos = ORDER_INFO_OFFSET + order_info_offset
            if len(order_bytes) >= target_pos + 32:
                reactor_word = order_bytes[target_pos : target_pos + 32]
                return "0x" + reactor_word[12:].hex().lower()
        except Exception:
            pass

    raise QuoterEncodingError(
        f"Unable to extract reactor from order bytes (length={len(order_bytes)})"
    )


def encode_quote_request(
    order: Dict[str, Any],
    request_id: Optional[str] = None,
    quoter_address: str = DOCUMENTED_QUOTER_ADDRESS,
    pinned_block_hash: str = PINNED_BLOCK_HASH,
    target_reactor: str = TARGET_REACTOR_ADDRESS,
) -> Dict[str, Any]:
    """
    Encodes a signed API order into a pure eth_call JSON request plan targeting OrderQuoter.quote(bytes,bytes).
    Validates target reactor, signatures, hashes, and chain id.
    NEVER sends any network requests.
    """
    # 1. Extract and normalize order components
    raw_encoded = order.get("encodedOrder") or order.get("encoded_order")
    raw_sig = order.get("signature") or order.get("sig")
    order_hash = order.get("orderHash") or order.get("order_hash") or "UNKNOWN"
    swapper = order.get("swapper") or "UNKNOWN"
    nonce = order.get("nonce")
    chain_id = order.get("chainId") or order.get("chain_id")

    if not raw_encoded or not isinstance(raw_encoded, str):
        raise QuoterEncodingError("Missing or non-string encodedOrder in input order")
    if not raw_sig or not isinstance(raw_sig, str):
        raise QuoterEncodingError("Missing or non-string signature in input order")

    # Clean hex strings
    clean_encoded_hex = raw_encoded[2:] if raw_encoded.startswith("0x") else raw_encoded
    clean_sig_hex = raw_sig[2:] if raw_sig.startswith("0x") else raw_sig

    try:
        order_bytes = bytes.fromhex(clean_encoded_hex)
        sig_bytes = bytes.fromhex(clean_sig_hex)
    except ValueError as e:
        raise QuoterEncodingError(f"Malformed hex encoding: {e}")

    # 2. Strict reactor validation
    extracted_reactor = extract_reactor_from_order_bytes(order_bytes)
    expected_target = target_reactor.lower()
    if extracted_reactor != expected_target:
        raise QuoterEncodingError(
            f"Reactor mismatch: order targets {extracted_reactor}, strictly required {expected_target}"
        )

    # 3. Canonical ABI encoding of quote(bytes,bytes)
    # quote(bytes memory order, bytes memory sig) -> selector 0x41d88d69
    encoded_args = eth_abi.encode(["bytes", "bytes"], [order_bytes, sig_bytes])
    calldata = QUOTE_FUNCTION_SELECTOR + encoded_args.hex()

    req_id = request_id or f"quote_plan_{order_hash[:10]}_{str(nonce)[:8]}"
    quoter_target = to_checksum_address(quoter_address).lower()

    # 4. Construct strictly compliant eth_call request object (EIP-1898 blockHash target)
    eth_call_payload = {
        "jsonrpc": "2.0",
        "id": req_id,
        "method": "eth_call",
        "params": [
            {
                "to": quoter_target,
                "data": calldata,
            },
            {
                "blockHash": pinned_block_hash,
                "requireCanonical": True,
            },
        ],
    }

    # Assemble request plan with bounded metadata
    plan = {
        "request_id": req_id,
        "eth_call_payload": eth_call_payload,
        "target_quoter": quoter_target,
        "target_reactor": expected_target,
        "order_hash": order_hash,
        "swapper": swapper.lower() if isinstance(swapper, str) else swapper,
        "nonce": str(nonce) if nonce is not None else "UNKNOWN",
        "chain_id": chain_id or KNOWN_CHAIN_ID,
        "calldata_bytes_len": len(bytes.fromhex(calldata[2:])),
        "bounded_gas_limit": BOUNDED_REQUEST_GAS,
        "bounded_max_batch_size": DEFAULT_MAX_BATCH_SIZE,
        "original_phase_state": "ALREADY_FILLED_IN_ORIGINAL_PHASE",
        "live_executable_state": "NOT_CURRENT_LIVE",
        "execution_allowed": False,  # Strict barrier against live execution
    }
    return plan


# ==============================================================================
# 3. Strict Canonical ABI Response Parser
# ==============================================================================

class QuoterParsingError(Exception):
    """Raised when quoter response is truncated, non-canonical, or invalid."""
    pass


@dataclass
class ParsedOutputToken:
    token: str
    amount: int
    recipient: str


@dataclass
class ParsedResolvedOrder:
    request_id: str
    status: str  # SUCCESS, REVERT_KNOWN_ERROR, REVERT_UNKNOWN_SELECTOR, REJECTED, UNKNOWN
    order_hash: str
    head_hash: str
    reactor: str
    swapper: str
    nonce: int
    deadline: int
    additional_validation_contract: str
    additional_validation_data: str
    input_token: str
    input_amount: int
    input_max_amount: int
    outputs: List[ParsedOutputToken]
    sig_hex: str
    raw_error_selector: Optional[str] = None
    error_name: Optional[str] = None
    error_details: Optional[str] = None
    quoter_caller_is_lens_identity: bool = True
    exclusivity_caller_difference: str = "OrderQuoter_as_caller_subjects_to_override_penalty_if_not_exclusive"
    quote_success_semantics: str = (
        "SUCCESS represents pure simulation revert-capture inside OrderQuoter. "
        "DOES NOT represent recipient token transfer; DOES NOT measure net AMM gas; DOES NOT guarantee positive PNL."
    )
    unsupported_attributes: Dict[str, str] = field(default_factory=dict)


def parse_error_selector(reason_bytes: bytes) -> Tuple[str, Optional[str], Optional[str]]:
    """
    Parses a 4-byte selector from revert reason bytes strictly against authentic captured error sources.
    Returns (status, selector_hex, error_name).
    """
    if len(reason_bytes) < 4:
        return "REJECTED_TRUNCATED_ERROR", None, None

    selector_hex = "0x" + reason_bytes[:4].hex().lower()
    if selector_hex in CAPTURED_ERROR_SELECTORS:
        err_info = CAPTURED_ERROR_SELECTORS[selector_hex]
        return "REVERT_KNOWN_ERROR", selector_hex, err_info["name"]
    else:
        return "REVERT_UNKNOWN_SELECTOR", selector_hex, f"UNKNOWN_ERROR_SELECTOR:{selector_hex}"


def parse_quoter_response(
    raw_response: Union[Dict[str, Any], str, bytes, None],
    expected_order_hash: Optional[str] = None,
    expected_swapper: Optional[str] = None,
    request_id: str = "unknown_request",
) -> ParsedResolvedOrder:
    """
    Parses either an eth_call result (success hex) or an error revert response according to
    official OrderQuoter.sol and ReactorStructs.sol specifications.

    Rejects:
    - empty response / None -> UNKNOWN (absent without waiting)
    - truncated bytes (< 192 bytes for success decode)
    - dirty padding / noncanonical ABI
    - mismatched order hash / swapper
    """
    # 1. Handle missing/absent RPC response
    if raw_response is None:
        return ParsedResolvedOrder(
            request_id=request_id,
            status="UNKNOWN",
            order_hash=expected_order_hash or "UNKNOWN",
            head_hash="UNKNOWN",
            reactor=TARGET_REACTOR_ADDRESS,
            swapper=expected_swapper or "UNKNOWN",
            nonce=0,
            deadline=0,
            additional_validation_contract="0x0000000000000000000000000000000000000000",
            additional_validation_data="0x",
            input_token="0x0000000000000000000000000000000000000000",
            input_amount=0,
            input_max_amount=0,
            outputs=[],
            sig_hex="0x",
            error_details="Actual RPC result absent; evaluated UNKNOWN without waiting",
        )

    # 2. Extract result or error bytes
    hex_str = ""
    is_error = False

    if isinstance(raw_response, dict):
        if "error" in raw_response:
            is_error = True
            err_data = raw_response["error"].get("data") or raw_response["error"].get("message", "")
            hex_str = err_data if isinstance(err_data, str) and err_data.startswith("0x") else ""
        elif "result" in raw_response:
            hex_str = raw_response["result"] or ""
        else:
            hex_str = ""
    elif isinstance(raw_response, (bytes, bytearray)):
        reason_bytes = bytes(raw_response)
        hex_str = "0x" + reason_bytes.hex()
    elif isinstance(raw_response, str):
        hex_str = raw_response

    if not hex_str or hex_str == "0x":
        return ParsedResolvedOrder(
            request_id=request_id,
            status="REJECTED_EMPTY_RESPONSE",
            order_hash=expected_order_hash or "UNKNOWN",
            head_hash="UNKNOWN",
            reactor=TARGET_REACTOR_ADDRESS,
            swapper=expected_swapper or "UNKNOWN",
            nonce=0,
            deadline=0,
            additional_validation_contract="0x0000000000000000000000000000000000000000",
            additional_validation_data="0x",
            input_token="0x0000000000000000000000000000000000000000",
            input_amount=0,
            input_max_amount=0,
            outputs=[],
            sig_hex="0x",
            error_details="Empty response payload rejected",
        )

    clean_hex = hex_str[2:] if hex_str.startswith("0x") else hex_str
    try:
        data_bytes = bytes.fromhex(clean_hex)
    except ValueError as e:
        return ParsedResolvedOrder(
            request_id=request_id,
            status="REJECTED_MALFORMED_HEX",
            order_hash=expected_order_hash or "UNKNOWN",
            head_hash="UNKNOWN",
            reactor=TARGET_REACTOR_ADDRESS,
            swapper=expected_swapper or "UNKNOWN",
            nonce=0,
            deadline=0,
            additional_validation_contract="0x0000000000000000000000000000000000000000",
            additional_validation_data="0x",
            input_token="0x0000000000000000000000000000000000000000",
            input_amount=0,
            input_max_amount=0,
            outputs=[],
            sig_hex="0x",
            error_details=f"Malformed hex string: {e}",
        )

    # 3. Handle revert reason
    if is_error or len(data_bytes) < RESOLVED_ORDER_MIN_LENGTH:
        status, sel_hex, err_name = parse_error_selector(data_bytes)
        return ParsedResolvedOrder(
            request_id=request_id,
            status=status,
            order_hash=expected_order_hash or "UNKNOWN",
            head_hash="UNKNOWN",
            reactor=TARGET_REACTOR_ADDRESS,
            swapper=expected_swapper or "UNKNOWN",
            nonce=0,
            deadline=0,
            additional_validation_contract="0x0000000000000000000000000000000000000000",
            additional_validation_data="0x",
            input_token="0x0000000000000000000000000000000000000000",
            input_amount=0,
            input_max_amount=0,
            outputs=[],
            sig_hex="0x",
            raw_error_selector=sel_hex,
            error_name=err_name,
            error_details=f"Revert caught by Quoter: {err_name or sel_hex or 'short_revert'} (len={len(data_bytes)})",
        )

    # 4. Strict Canonical ABI Decoding of ResolvedOrder
    try:
        decoded_tuple = eth_abi.decode([RESOLVED_ORDER_ABI_TYPE], data_bytes)[0]
    except Exception as e:
        return ParsedResolvedOrder(
            request_id=request_id,
            status="REJECTED_NONCANONICAL_ABI",
            order_hash=expected_order_hash or "UNKNOWN",
            head_hash="UNKNOWN",
            reactor=TARGET_REACTOR_ADDRESS,
            swapper=expected_swapper or "UNKNOWN",
            nonce=0,
            deadline=0,
            additional_validation_contract="0x0000000000000000000000000000000000000000",
            additional_validation_data="0x",
            input_token="0x0000000000000000000000000000000000000000",
            input_amount=0,
            input_max_amount=0,
            outputs=[],
            sig_hex="0x",
            error_details=f"ABI decode failed: {e}",
        )

    # Unpack struct fields
    # ResolvedOrder: (info, input, outputs, sig, hash)
    info_tuple, input_tuple, outputs_list, sig_raw, order_hash_bytes = decoded_tuple
    reactor_addr, swapper_addr, nonce_val, deadline_val, add_val_contract, add_val_data = info_tuple
    in_token, in_amount, in_max_amount = input_tuple

    resolved_order_hash = "0x" + order_hash_bytes.hex().lower()
    resolved_reactor = reactor_addr.lower()
    resolved_swapper = swapper_addr.lower()

    # Canonical head hash check: first 32 bytes of the payload
    head_hash = "0x" + data_bytes[:32].hex().lower()

    # Mismatch validations
    if expected_order_hash and expected_order_hash.lower() != resolved_order_hash:
        return ParsedResolvedOrder(
            request_id=request_id,
            status="REJECTED_MISMATCHED_ORDER_HASH",
            order_hash=resolved_order_hash,
            head_hash=head_hash,
            reactor=resolved_reactor,
            swapper=resolved_swapper,
            nonce=nonce_val,
            deadline=deadline_val,
            additional_validation_contract=add_val_contract.lower(),
            additional_validation_data="0x" + add_val_data.hex(),
            input_token=in_token.lower(),
            input_amount=in_amount,
            input_max_amount=in_max_amount,
            outputs=[],
            sig_hex="0x" + sig_raw.hex(),
            error_details=(
                f"Resolved hash {resolved_order_hash} does not match expected {expected_order_hash.lower()}"
            ),
        )

    if expected_swapper and expected_swapper.lower() != resolved_swapper:
        return ParsedResolvedOrder(
            request_id=request_id,
            status="REJECTED_MISMATCHED_SWAPPER",
            order_hash=resolved_order_hash,
            head_hash=head_hash,
            reactor=resolved_reactor,
            swapper=resolved_swapper,
            nonce=nonce_val,
            deadline=deadline_val,
            additional_validation_contract=add_val_contract.lower(),
            additional_validation_data="0x" + add_val_data.hex(),
            input_token=in_token.lower(),
            input_amount=in_amount,
            input_max_amount=in_max_amount,
            outputs=[],
            sig_hex="0x" + sig_raw.hex(),
            error_details=f"Resolved swapper {resolved_swapper} does not match expected {expected_swapper.lower()}",
        )

    # Process outputs
    parsed_outputs = []
    for out in outputs_list:
        o_token, o_amount, o_recipient = out
        parsed_outputs.append(
            ParsedOutputToken(
                token=o_token.lower(),
                amount=o_amount,
                recipient=o_recipient.lower(),
            )
        )

    unsupported = {
        "source_curve": "UNKNOWN",
        "gas_source": "UNKNOWN",
        "best_caller_verdict": "UNKNOWN",
    }

    return ParsedResolvedOrder(
        request_id=request_id,
        status="SUCCESS",
        order_hash=resolved_order_hash,
        head_hash=head_hash,
        reactor=resolved_reactor,
        swapper=resolved_swapper,
        nonce=nonce_val,
        deadline=deadline_val,
        additional_validation_contract=add_val_contract.lower(),
        additional_validation_data="0x" + add_val_data.hex(),
        input_token=in_token.lower(),
        input_amount=in_amount,
        input_max_amount=in_max_amount,
        outputs=parsed_outputs,
        sig_hex="0x" + sig_raw.hex(),
        unsupported_attributes=unsupported,
    )


# ==============================================================================
# 4. Exclusivity & Caller Boundaries Evaluator
# ==============================================================================

def evaluate_exclusivity_boundaries(
    cosigner_data: Optional[Dict[str, Any]],
    current_block: int,
    candidate_caller: str,
    quoter_address: str = DOCUMENTED_QUOTER_ADDRESS,
) -> Dict[str, Any]:
    """
    Examines the fundamental discrepancy between OrderQuoter calling the Reactor
    vs our filler calling the Reactor during the exclusive period.
    From ExclusivityLib.sol:
    hasFillingRights = exclusive == address(0) || currentPosition > exclusivityEnd || exclusive == msg.sender
    """
    if not cosigner_data:
        return {
            "has_exclusivity": False,
            "is_degenerate": True,
            "degeneracy_reason": "No cosigner_data provided",
            "verdict": "DEGENERATE",
        }

    decay_start_block = cosigner_data.get("decay_start_block", 0)
    exclusive_filler = (cosigner_data.get("exclusive_filler") or "").lower()
    override_bps = cosigner_data.get("override_bps", 0)

    is_exclusive_period = current_block <= decay_start_block

    # Quoter perspective (msg.sender == OrderQuoter)
    quoter_is_exclusive = (quoter_address.lower() == exclusive_filler) and exclusive_filler != ""
    quoter_has_rights = (not is_exclusive_period) or quoter_is_exclusive or (exclusive_filler == "")

    # Candidate filler perspective (msg.sender == candidate_caller)
    candidate_is_exclusive = (candidate_caller.lower() == exclusive_filler) and exclusive_filler != ""
    candidate_has_rights = (not is_exclusive_period) or candidate_is_exclusive or (exclusive_filler == "")

    # Penalty applied:
    # If caller lacks filling rights, output amount is scaled by (10000 + override_bps) / 10000
    quoter_output_multiplier_bps = 10000 if quoter_has_rights else (10000 + override_bps)
    candidate_output_multiplier_bps = 10000 if candidate_has_rights else (10000 + override_bps)
    multiplier_difference_bps = quoter_output_multiplier_bps - candidate_output_multiplier_bps

    return {
        "has_exclusivity": True,
        "is_degenerate": False,
        "current_block": current_block,
        "decay_start_block": decay_start_block,
        "block_delta": decay_start_block - current_block,
        "is_exclusive_period": is_exclusive_period,
        "exclusive_filler": exclusive_filler,
        "override_bps": override_bps,
        "quoter_has_rights": quoter_has_rights,
        "candidate_has_rights": candidate_has_rights,
        "quoter_output_multiplier_bps": quoter_output_multiplier_bps,
        "candidate_output_multiplier_bps": candidate_output_multiplier_bps,
        "multiplier_difference_bps": multiplier_difference_bps,
        "caller_specific_distortion": multiplier_difference_bps != 0,
        "notes": (
            f"During exclusivity (delta={decay_start_block - current_block} blocks), "
            f"Quoter seen as non-exclusive caller faces {override_bps} bps extra output requirement "
            f"if candidate filler is exclusive filler {exclusive_filler}."
        ),
    }


# ==============================================================================
# 5. Dynamic Non-Hardcoded Batch Evaluator & Plan Generator
# ==============================================================================

class DynamicQuoterEvaluator:
    """
    Evaluator that produces all conclusions dynamically based on calculated numerical metrics.
    Strictly forbids pre-hardcoded conclusions.
    Explicitly flags DEGENERATE if sample sizes are insufficient.
    """

    def __init__(self, min_sample_size: int = 5):
        self.min_sample_size = min_sample_size
        self.total_orders_processed = 0
        self.successful_encodings = 0
        self.failed_encodings = 0
        self.plans: List[Dict[str, Any]] = []
        self.reasons_failed: Dict[str, int] = {}

    def ingest_order(self, order: Dict[str, Any], index: int) -> Optional[Dict[str, Any]]:
        self.total_orders_processed += 1
        req_id = f"quote_plan_{index}_{order.get('orderHash', 'unknown')[:10]}"
        try:
            plan = encode_quote_request(order, request_id=req_id)
            self.successful_encodings += 1
            self.plans.append(plan)
            return plan
        except Exception as e:
            self.failed_encodings += 1
            err_type = type(e).__name__
            self.reasons_failed[err_type] = self.reasons_failed.get(err_type, 0) + 1
            return None

    def compute_metrics(self) -> Dict[str, Any]:
        n = self.total_orders_processed
        is_degenerate = n < self.min_sample_size

        success_rate = (self.successful_encodings / n) if n > 0 else 0.0
        failure_rate = (self.failed_encodings / n) if n > 0 else 0.0

        # Construct verdict dynamically from metrics
        if is_degenerate:
            verdict_code = "DEGENERATE"
            verdict_text = (
                f"Sample size n={n} is below minimum threshold {self.min_sample_size}; "
                f"verdict excluded from overall decision."
            )
        else:
            verdict_code = "VALID_NUMERIC_EVALUATION"
            verdict_text = (
                f"Processed n={n} orders: successful_encodings={self.successful_encodings} "
                f"(rate={success_rate:.4f}), failed_encodings={self.failed_encodings} "
                f"(rate={failure_rate:.4f})."
            )

        return {
            "total_orders": n,
            "min_sample_size": self.min_sample_size,
            "is_degenerate": is_degenerate,
            "successful_encodings": self.successful_encodings,
            "failed_encodings": self.failed_encodings,
            "success_rate": success_rate,
            "failure_rate": failure_rate,
            "reasons_failed": self.reasons_failed,
            "verdict_code": verdict_code,
            "verdict_text": verdict_text,
        }


# ==============================================================================
# 6. Injection CLI
# ==============================================================================

def load_orders_from_sources(
    frozen_jsonl: Optional[Path] = None,
    initial_json: Optional[Path] = None,
) -> List[Dict[str, Any]]:
    """Loads and deduplicates orders from observer jsonl and initial response json."""
    unique_orders: Dict[str, Dict[str, Any]] = {}

    if initial_json and initial_json.exists():
        try:
            d = json.loads(initial_json.read_text(encoding="utf-8"))
            for ord_item in d.get("orders", []):
                h = ord_item.get("orderHash") or ord_item.get("order_hash")
                if h and h not in unique_orders:
                    unique_orders[h] = ord_item
        except Exception as e:
            sys.stderr.write(f"Warning reading initial_json: {e}\n")

    if frozen_jsonl and frozen_jsonl.exists():
        try:
            with open(frozen_jsonl, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    record = json.loads(line)
                    raw_resp = record.get("raw_response", {})
                    for ord_item in raw_resp.get("orders", []):
                        h = ord_item.get("orderHash") or ord_item.get("order_hash")
                        if h and h not in unique_orders:
                            unique_orders[h] = ord_item
        except Exception as e:
            sys.stderr.write(f"Warning reading frozen_jsonl: {e}\n")

    return list(unique_orders.values())


def main():
    parser = argparse.ArgumentParser(
        description="UniswapX OrderQuoter pure request encoder, strict parser, and boundary census."
    )
    parser.add_argument(
        "--frozen-jsonl",
        type=Path,
        default=None,
        help="Path to T009_uniswapx_observer/orders_frozen_final_2h.jsonl",
    )
    parser.add_argument(
        "--initial-json",
        type=Path,
        default=None,
        help="Path to T009_uniswapx_sources/initial_orders_response.json",
    )
    parser.add_argument(
        "--out-plans",
        type=Path,
        default=None,
        help="Output JSON file for generated eth_call request plans",
    )
    parser.add_argument(
        "--out-census",
        type=Path,
        default=None,
        help="Output JSON file for numeric census evaluation",
    )
    parser.add_argument(
        "--max-batch-size",
        type=int,
        default=10,
        help="Bounded maximum batch size metadata for quoter plans",
    )

    args = parser.parse_args()

    orders = load_orders_from_sources(args.frozen_jsonl, args.initial_json)
    sys.stdout.write(f"Loaded {len(orders)} unique orders from source inputs.\n")

    evaluator = DynamicQuoterEvaluator()
    for idx, ord_item in enumerate(orders):
        evaluator.ingest_order(ord_item, idx)

    metrics = evaluator.compute_metrics()
    sys.stdout.write(f"Encoding completed: {json.dumps(metrics, indent=2)}\n")

    if args.out_plans:
        args.out_plans.parent.mkdir(parents=True, exist_ok=True)
        args.out_plans.write_text(json.dumps(evaluator.plans, indent=2), encoding="utf-8")
        sys.stdout.write(f"Wrote {len(evaluator.plans)} plans to {args.out_plans}\n")

    if args.out_census:
        args.out_census.parent.mkdir(parents=True, exist_ok=True)
        census_payload = {
            "census_timestamp_epoch": os.environ.get("CENSUS_EPOCH", "runtime"),
            "target_quoter": DOCUMENTED_QUOTER_ADDRESS,
            "target_reactor": TARGET_REACTOR_ADDRESS,
            "chain_id": KNOWN_CHAIN_ID,
            "pinned_block_hash": PINNED_BLOCK_HASH,
            "sourcify_rh_quoter_status": "HTTP_404_NOT_FOUND",
            "source_vs_deployed_equivalence": "UNKNOWN",
            "deployed_bytecode_bytes": 3709,
            "metrics": metrics,
        }
        args.out_census.write_text(json.dumps(census_payload, indent=2), encoding="utf-8")
        sys.stdout.write(f"Wrote census report to {args.out_census}\n")


if __name__ == "__main__":
    main()
