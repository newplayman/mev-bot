"""
G025 Onchain Production Parser & Accounting Engine
固化自原外置 pipeline/analysis 必要代码，供生产环境及单元测试统一调用。
"""

import json
from decimal import Decimal

# Liquity v2 TroveManager and Registry Constants
WETH_TROVE_MANAGER = "0x7bcb64b2c9206a5b699ed43363f6f98d4776cf5a".lower()
WSTETH_TROVE_MANAGER = "0xa2895d6a3bf110561dfe4b71ca539d84e1928b22".lower()
COLLATERAL_REGISTRY = "0x892ac00216f9658fdf656b8607f4d785b660e68e".lower()

# Event Topics
LIQUITY_REDEMPTION_TOPIC = "0x84ec8e1674d62e3a8ff294b1a7f53527d2d10291765fadf94e0ce431b2334334".lower()
LIQUITY_LIQUIDATION_TOPIC = "0x7243af9a1cff94d3429b2ee00b78c1c10589259f20dc167cb67704f38f9e824e".lower()
AAVE_V3_LIQUIDATION_TOPIC = "0xe413a321e86e6605b3a8632f00ff03e8be9677b28f02fb5e70c78279a11a6a66".lower()
MAKER_CLIP_KICK_TOPIC = "0x7c5bfdc0a5e8192f6cd4972f382cec69116862fb62e6abff8003874c58e064b8".lower()
MAKER_CLIP_TAKE_TOPIC = "0x05e309fd6ce72f2ab888a20056bb4210df08daed86f21f95053deb19964d86b1".lower()
FLUID_LIQUIDATE_TOPIC = "0x80fd9cc6b1821f4a510e45ffce6852ea3404807b5d3d833ffa85664408afcb66".lower()


def validate_rpc_response(resp):
    """
    严谨校验 JSON-RPC 响应：
    如果包含 'error' 或缺失 'result'，绝不能当作空列表或 0 事件，必须抛出 ValueError。
    """
    if not isinstance(resp, dict):
        raise ValueError(f"Invalid RPC response type: {type(resp)}")
    if "error" in resp and resp["error"] is not None:
        raise ValueError(f"RPC returned error: {resp['error']}")
    if "result" not in resp:
        raise ValueError("RPC response missing 'result' field")
    return resp["result"]


def parse_liquity_redemption_log(data_hex):
    """
    解析 Liquity v2 TroveManager 的 Redemption 事件 data 字段。
    ABI: event Redemption(
        uint256 _attemptedBoldAmount,
        uint256 _actualBoldAmount,
        uint256 _collSent,
        uint256 _collFee,
        uint256 _price,
        uint256 _redemptionRate
    )
    data 为 6 个 32-byte (64 hex 字符) 的 uint256。
    """
    raw = data_hex[2:] if data_hex.startswith("0x") else data_hex
    if len(raw) < 6 * 64:
        raise ValueError(f"Invalid data length for Redemption log: expected at least 384 hex chars, got {len(raw)}")
    
    words = [int(raw[i*64:(i+1)*64], 16) for i in range(6)]
    attempted_bold = words[0]
    actual_bold = words[1]
    coll_sent = words[2]
    coll_fee = words[3]
    price = words[4]
    redemption_rate = words[5]

    # Decimals & Non-negative verification
    if any(w < 0 for w in words):
        raise ValueError("Decoded event value cannot be negative")

    return {
        "attemptedBoldAmount": attempted_bold,
        "actualBoldAmount": actual_bold,
        "collSent": coll_sent,
        "collFee": coll_fee,
        "price": price,
        "redemptionRate": redemption_rate
    }


def calculate_tx_receipt_gas(receipt):
    """
    从交易 receipt 中精确解析 gasUsed 与 effectiveGasPrice，
    并精确计算基础费用，避免单位混淆（如将 wei 换算时缺少 1e3 或误当成 Gwei）。
    gas_fee_wei = gasUsed * effectiveGasPrice
    gas_fee_eth = gas_fee_wei / 1e18
    effective_gas_price_gwei = effectiveGasPrice / 1e9
    """
    if "gasUsed" not in receipt:
        raise ValueError("Receipt missing 'gasUsed'")
    
    gas_used_raw = receipt["gasUsed"]
    gas_used = int(gas_used_raw, 16) if isinstance(gas_used_raw, str) and gas_used_raw.startswith("0x") else int(gas_used_raw)

    if "effectiveGasPrice" in receipt:
        egp_raw = receipt["effectiveGasPrice"]
        eff_gas_price = int(egp_raw, 16) if isinstance(egp_raw, str) and egp_raw.startswith("0x") else int(egp_raw)
    elif "gasPrice" in receipt:
        gp_raw = receipt["gasPrice"]
        eff_gas_price = int(gp_raw, 16) if isinstance(gp_raw, str) and gp_raw.startswith("0x") else int(gp_raw)
    else:
        raise ValueError("Receipt missing both 'effectiveGasPrice' and 'gasPrice'")

    fee_wei = gas_used * eff_gas_price
    fee_eth = fee_wei / 1e18
    eff_gwei = eff_gas_price / 1e9

    block_number = receipt.get("blockNumber")
    if isinstance(block_number, str) and block_number.startswith("0x"):
        block_number = int(block_number, 16)

    return {
        "gas_used": gas_used,
        "effective_gas_price_wei": eff_gas_price,
        "effective_gas_price_gwei": eff_gwei,
        "fee_wei": fee_wei,
        "fee_eth": fee_eth,
        "block_number": block_number,
        "from": receipt.get("from", "").lower(),
        "to": receipt.get("to", "").lower() if receipt.get("to") else None,
        "transaction_hash": receipt.get("transactionHash", "").lower()
    }


def calculate_liquity_redemption_economics(actual_bold, coll_sent, coll_fee, price, gas_used, effective_gas_price, is_native_eth=True):
    """
    计算单笔赎回的财务经济学指标。
    注意：
    1. collSent 为实际转账给赎回者的抵押品；collFee 为协议扣除的手续费，
       从 Trove 中扣除的总抵押品为 (collSent + collFee)，不重复扣除手续费。
    2. price 为该抵押品在预言机中的价格（以 18 位 decimals 计量，如 2492.68 USD/WETH）。
    3. 如果抵押品非 native ETH（如 wstETH），其 price 为 wstETH 价格，
       绝对不可拿 wstETH price 直接乘 native ETH gas！
       若缺乏经过链上可核验证的 native ETH/USD 价格，gas 折合 USD 必须返回 UNKNOWN。
    4. 真实净利润需获知签名者获取 BOLD 的实际折价成本、闪电贷费率及外部 DEX 兑回滑点，
       因无外部对冲腿及折价证据，净利润状态必须为 UNKNOWN。
    """
    bold_burned = actual_bold / 1e18
    coll_received = coll_sent / 1e18
    fee_incurred = coll_fee / 1e18
    asset_price = price / 1e18

    # Gas calculation
    gas_cost_wei = gas_used * effective_gas_price
    gas_cost_eth = gas_cost_wei / 1e18
    eff_gas_gwei = effective_gas_price / 1e9

    gross_coll_received_usd = coll_received * asset_price
    protocol_fee_usd = fee_incurred * asset_price

    if is_native_eth:
        # For WETH, the oracle price is ETH/USD
        gas_cost_usd = gas_cost_eth * asset_price
    else:
        # For non-ETH collateral (e.g. wstETH), cannot multiply wstETH price by native ETH gas
        gas_cost_usd = "UNKNOWN"

    return {
        "bold_burned": bold_burned,
        "coll_received": coll_received,
        "gross_coll_usd": gross_coll_received_usd,
        "protocol_fee_coll": fee_incurred,
        "protocol_fee_usd": protocol_fee_usd,
        "gas_cost_wei": gas_cost_wei,
        "gas_cost_eth": gas_cost_eth,
        "effective_gas_gwei": eff_gas_gwei,
        "gas_cost_usd": gas_cost_usd,
        "net_profit_status": "UNKNOWN"
    }


def deduplicate_logs(logs):
    """
    对原始 RPC logs 去重，返回去重后的 logs 列表，并提供独立 tx、区块数统计。
    去重键：(transactionHash, blockNumber, logIndex)
    """
    seen = set()
    unique_logs = []
    unique_txs = set()
    unique_blocks = set()

    for l in logs:
        tx = l.get("transactionHash", "").lower()
        blk = l.get("blockNumber")
        idx = l.get("logIndex")
        key = (tx, blk, idx)
        if key not in seen:
            seen.add(key)
            unique_logs.append(l)
            if tx:
                unique_txs.add(tx)
            if blk:
                unique_blocks.add(blk)

    return {
        "unique_logs": unique_logs,
        "log_count": len(unique_logs),
        "unique_tx_count": len(unique_txs),
        "unique_tx_hashes": sorted(list(unique_txs)),
        "unique_block_count": len(unique_blocks)
    }


def extract_signers_stats(tx_list, total_expected_txs=None):
    """
    从交易数据原件中提取真实签名者 (from) 地址并计算分布。
    明确分子与分母：
    - known_tx_count: 已取得 from 原件的交易数
    - total_tx_count: 样本总交易数（分母）
    - top1_share: top1_count / total_tx_count (若全部取得) 或 top1_count / known_tx_count
    """
    from collections import Counter
    signers = []
    for tx in tx_list:
        from_addr = tx.get("from")
        if from_addr:
            signers.append(from_addr.lower())

    known_count = len(signers)
    denominator = total_expected_txs if total_expected_txs is not None else known_count

    if not signers:
        return {
            "known_signer_count": 0,
            "unique_signer_count": 0,
            "top1_signer": "UNKNOWN",
            "top1_tx_count": 0,
            "denominator": denominator,
            "top1_share": "UNKNOWN"
        }

    counts = Counter(signers)
    top1_addr, top1_txs = counts.most_common(1)[0]
    unique_count = len(counts)

    if denominator > 0:
        top1_share_pct = (top1_txs / denominator) * 100.0
    else:
        top1_share_pct = "UNKNOWN"

    return {
        "known_signer_count": known_count,
        "unique_signer_count": unique_count,
        "top1_signer": top1_addr,
        "top1_tx_count": top1_txs,
        "denominator": denominator,
        "top1_share_pct": top1_share_pct,
        "distribution": dict(counts)
    }
