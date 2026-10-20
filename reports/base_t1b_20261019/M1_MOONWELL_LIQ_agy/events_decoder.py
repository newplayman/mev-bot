from typing import Dict, Any, Optional
from Crypto.Hash import keccak

def _calc_topic0(sig: str) -> str:
    k = keccak.new(digest_bits=256)
    k.update(sig.encode("utf-8"))
    return "0x" + k.hexdigest()

TOPIC_LIQUIDATE_BORROW = _calc_topic0("LiquidateBorrow(address,address,uint256,address,uint256)")
TOPIC_TRANSFER = _calc_topic0("Transfer(address,address,uint256)")
TOPIC_REDEEM = _calc_topic0("Redeem(address,uint256,uint256)")
TOPIC_MINT = _calc_topic0("Mint(address,uint256,uint256)")
TOPIC_BORROW = _calc_topic0("Borrow(address,uint256,uint256,uint256)")
TOPIC_REPAY_BORROW = _calc_topic0("RepayBorrow(address,address,uint256,uint256,uint256)")

# Flash loan signatures
TOPIC_AAVE_FLASHLOAN = _calc_topic0("FlashLoan(address,address,address,uint256,uint8,uint256,uint16)")
TOPIC_BALANCER_FLASHLOAN = _calc_topic0("FlashLoan(address,address,uint256,uint256)")
TOPIC_UNISWAP_V3_FLASH = _calc_topic0("Flash(address,address,uint256,uint256,uint256,uint256)")

def _hex_to_address(h: str) -> str:
    h = h.replace("0x", "")
    return "0x" + h[-40:].lower()

def _parse_uint256(h: str) -> int:
    if not h:
        return 0
    return int(h, 16)

def decode_log(log: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    topics = log.get("topics", [])
    if not topics:
        return None
    
    t0 = topics[0].lower()
    data = log.get("data", "0x")
    data_clean = data[2:] if data.startswith("0x") else data
    contract_addr = log.get("address", "").lower()
    log_index = int(log.get("logIndex", "0x0"), 16) if isinstance(log.get("logIndex"), str) else log.get("logIndex", 0)

    # 1. LiquidateBorrow(address liquidator, address borrower, uint256 repayAmount, address cTokenCollateral, uint256 seizeTokens)
    if t0 == TOPIC_LIQUIDATE_BORROW:
        # topics: [t0, liquidator, borrower]
        # data: repayAmount (32 bytes), cTokenCollateral (32 bytes), seizeTokens (32 bytes)
        liquidator = _hex_to_address(topics[1]) if len(topics) > 1 else ""
        borrower = _hex_to_address(topics[2]) if len(topics) > 2 else ""
        repay_amount = _parse_uint256(data_clean[0:64]) if len(data_clean) >= 64 else 0
        collateral_asset = _hex_to_address(data_clean[64:128]) if len(data_clean) >= 128 else ""
        seize_tokens = _parse_uint256(data_clean[128:192]) if len(data_clean) >= 192 else 0
        return {
            "event": "LiquidateBorrow",
            "contract": contract_addr,
            "log_index": log_index,
            "liquidator": liquidator,
            "borrower": borrower,
            "repay_amount": repay_amount,
            "collateral_asset": collateral_asset,
            "seize_tokens": seize_tokens
        }

    # 2. Transfer(address from, address to, uint256 value)
    if t0 == TOPIC_TRANSFER:
        # Standard ERC20/mToken: topics: [t0, from, to], data: value
        if len(topics) >= 3:
            from_addr = _hex_to_address(topics[1])
            to_addr = _hex_to_address(topics[2])
            value = _parse_uint256(data_clean[:64]) if len(data_clean) >= 64 else 0
        else:
            # Some non-standard transfers put parameters in data
            return None
        return {
            "event": "Transfer",
            "contract": contract_addr,
            "log_index": log_index,
            "from": from_addr,
            "to": to_addr,
            "value": value
        }

    # 3. Redeem(address redeemer, uint256 redeemAmount, uint256 redeemTokens)
    if t0 == TOPIC_REDEEM:
        # In Compound v2: Redeem(address redeemer, uint256 redeemAmount, uint256 redeemTokens)
        # Some implementations have redeemer indexed, some not. Usually data contains redeemer or indexed.
        redeemer = _hex_to_address(topics[1]) if len(topics) > 1 else ""
        if len(topics) > 1:
            redeem_amount = _parse_uint256(data_clean[0:64]) if len(data_clean) >= 64 else 0
            redeem_tokens = _parse_uint256(data_clean[64:128]) if len(data_clean) >= 128 else 0
        else:
            # Not indexed: redeemer (32), redeemAmount (32), redeemTokens (32)
            redeemer = _hex_to_address(data_clean[0:64]) if len(data_clean) >= 64 else ""
            redeem_amount = _parse_uint256(data_clean[64:128]) if len(data_clean) >= 128 else 0
            redeem_tokens = _parse_uint256(data_clean[128:192]) if len(data_clean) >= 192 else 0
        return {
            "event": "Redeem",
            "contract": contract_addr,
            "log_index": log_index,
            "redeemer": redeemer,
            "redeem_amount": redeem_amount,
            "redeem_tokens": redeem_tokens
        }

    # 4. Mint(address minter, uint256 mintAmount, uint256 mintTokens)
    if t0 == TOPIC_MINT:
        minter = _hex_to_address(topics[1]) if len(topics) > 1 else ""
        if len(topics) > 1:
            mint_amount = _parse_uint256(data_clean[0:64]) if len(data_clean) >= 64 else 0
            mint_tokens = _parse_uint256(data_clean[64:128]) if len(data_clean) >= 128 else 0
        else:
            minter = _hex_to_address(data_clean[0:64]) if len(data_clean) >= 64 else ""
            mint_amount = _parse_uint256(data_clean[64:128]) if len(data_clean) >= 128 else 0
            mint_tokens = _parse_uint256(data_clean[128:192]) if len(data_clean) >= 192 else 0
        return {
            "event": "Mint",
            "contract": contract_addr,
            "log_index": log_index,
            "minter": minter,
            "mint_amount": mint_amount,
            "mint_tokens": mint_tokens
        }

    # 5. FlashLoan events
    if t0 == TOPIC_BALANCER_FLASHLOAN:
        # Balancer: FlashLoan(address recipient, address token, uint256 amount, uint256 feeAmount)
        recipient = _hex_to_address(topics[1]) if len(topics) > 1 else ""
        token = _hex_to_address(topics[2]) if len(topics) > 2 else ""
        amount = _parse_uint256(data_clean[0:64]) if len(data_clean) >= 64 else 0
        fee = _parse_uint256(data_clean[64:128]) if len(data_clean) >= 128 else 0
        return {
            "event": "FlashLoan",
            "protocol": "Balancer",
            "contract": contract_addr,
            "log_index": log_index,
            "recipient": recipient,
            "token": token,
            "amount": amount,
            "fee": fee
        }

    if t0 == TOPIC_AAVE_FLASHLOAN:
        # Aave v3: FlashLoan(address target, address initiator, address asset, uint256 amount, uint8 interestRateMode, uint256 premium, uint16 referralCode)
        target = _hex_to_address(topics[1]) if len(topics) > 1 else ""
        initiator = _hex_to_address(topics[2]) if len(topics) > 2 else ""
        asset = _hex_to_address(topics[3]) if len(topics) > 3 else ""
        amount = _parse_uint256(data_clean[0:64]) if len(data_clean) >= 64 else 0
        premium = _parse_uint256(data_clean[64:128]) if len(data_clean) >= 128 else 0
        return {
            "event": "FlashLoan",
            "protocol": "Aave",
            "contract": contract_addr,
            "log_index": log_index,
            "recipient": target,
            "token": asset,
            "amount": amount,
            "fee": premium
        }

    if t0 == TOPIC_UNISWAP_V3_FLASH:
        sender = _hex_to_address(topics[1]) if len(topics) > 1 else ""
        recipient = _hex_to_address(topics[2]) if len(topics) > 2 else ""
        amount0 = _parse_uint256(data_clean[0:64]) if len(data_clean) >= 64 else 0
        amount1 = _parse_uint256(data_clean[64:128]) if len(data_clean) >= 128 else 0
        paid0 = _parse_uint256(data_clean[128:192]) if len(data_clean) >= 192 else 0
        paid1 = _parse_uint256(data_clean[192:256]) if len(data_clean) >= 256 else 0
        return {
            "event": "FlashLoan",
            "protocol": "UniswapV3",
            "contract": contract_addr,
            "log_index": log_index,
            "recipient": recipient,
            "token": contract_addr,
            "amount0": amount0,
            "amount1": amount1,
            "paid0": paid0,
            "paid1": paid1,
            "fee": max(0, paid0 - amount0 + paid1 - amount1)
        }

    return None
