"""LiqWsNet calldata builder and shared signed-intent preflight."""
from __future__ import annotations

from typing import Any

from Crypto.Hash import keccak
from eth_abi import encode
from eth_account import Account

from .safety import SafetyStop


CHAIN_ID = 4663
USDG = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"
WSNET = "0x63c12667638f2ae6fc6ae09b43d98ec84a8586ea"
ORACLE = "0xcde9599059f8ae6d6b9f33a0af7877827ec75f16"
IRM = "0x2bd3d5965b26b51814ac95127b2b80dd6ccc0fa1"
LLTV = 625000000000000000
REQUEST_ARRAY_TYPE = "((address,address,address,address,uint256),address,uint256,uint256,uint256)[]"
FUNCTION_SIGNATURE = "liquidate(" + REQUEST_ARRAY_TYPE + ")"


def function_selector() -> str:
    digest = keccak.new(digest_bits=256, data=FUNCTION_SIGNATURE.encode()).digest()
    return "0x" + digest[:4].hex()


def build_calldata(requests: list[dict[str, Any]]) -> str:
    if not requests:
        raise ValueError("liquidation request list cannot be empty")
    rows = []
    for item in requests:
        borrower = item["borrower"]
        seized = int(item.get("seized_assets", 0))
        repaid = int(item.get("repaid_shares", 0))
        min_profit = int(item["min_profit_usdg"])
        if (seized > 0) == (repaid > 0) or min_profit < 0:
            raise ValueError("each request needs exactly one positive amount and nonnegative min profit")
        params = item.get("market_params", {})
        market = (params.get("loan_token", USDG), params.get("collateral_token", WSNET),
                  params.get("oracle", ORACLE), params.get("irm", IRM),
                  int(params.get("lltv", LLTV)))
        rows.append((market, borrower, seized, repaid, min_profit))
    return function_selector() + encode([REQUEST_ARRAY_TYPE], [rows]).hex()


def sign_and_preflight(intent: dict[str, Any], signer: Any) -> tuple[bytes, str]:
    """Sign the exact contract intent and validate it immediately before intent logging."""
    required = ("chain_id", "to", "data", "gas_limit", "gas_price_wei", "value", "nonce")
    missing = [field for field in required if field not in intent]
    if missing:
        raise SafetyStop("intent missing required fields: " + ",".join(missing))
    if int(intent["chain_id"]) != CHAIN_ID or int(intent["value"]) != 0:
        raise SafetyStop("intent chain or value check failed")
    if not (isinstance(intent["to"], str) and len(intent["to"]) == 42 and intent["to"].startswith("0x")):
        raise SafetyStop("intent destination is not a 20-byte address")
    data = str(intent["data"])
    if not data.startswith(function_selector()) or len(data) < 10:
        raise SafetyStop("intent does not use the LiqWsNet liquidate selector")
    tx = {"chainId": CHAIN_ID, "nonce": int(intent["nonce"]), "to": intent["to"],
          "value": 0, "gas": int(intent["gas_limit"]),
          "gasPrice": int(intent["gas_price_wei"]), "data": bytes.fromhex(data[2:])}
    signed = Account.sign_transaction(tx, signer.key)
    raw = bytes(signed.raw_transaction)
    if Account.recover_transaction(raw).lower() != signer.address.lower():
        raise SafetyStop("signature recovery mismatch")
    # Recheck the same unsigned values after signing, immediately before intent logging.
    if tx["chainId"] != CHAIN_ID or tx["to"].lower() != intent["to"].lower() or tx["value"] != 0 or tx["data"].hex() != data[2:].lower():
        raise SafetyStop("post-sign transaction check failed")
    return raw, signed.hash.hex()
