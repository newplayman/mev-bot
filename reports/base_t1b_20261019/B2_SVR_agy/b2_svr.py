#!/usr/bin/env python3
"""
b2_svr.py: Chainlink SVR Liquidation Analysis on Base
- Parse ERC20 Transfers & Atlas OEV events from receipts
- Calculate net token flows per address
- Classify addresses into MORPHO, POOL, EXECUTOR, SEARCHER, RECAPTURE
- Compute retention, bid_share, slippage, and residuals against gross liquidation reward
"""

import json
import time
import math
from typing import Dict, List, Any, Tuple, Optional, Set

# Known core protocol constants
MORPHO_BLUE = "0xbbbbbbbbbb9cc5e90e3b3af64bdaf62c37eeffcb"
ATLAS_CONTRACT = "0x583dcfef0d240dc80753f0f0b26513fee27d9b77"
DAPP_CONTROL = "0xa5e1a36938769cbd5a26f5e19d8fcb379f597c83"
WETH = "0x4200000000000000000000000000000000000006"
USDC = "0x833589fcd6edb6e08f4c7c32d4f71b54bda02913"

TRANSFER_TOPIC = "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef"
WETH_WITHDRAWAL_TOPIC = "0x7fcf532c15f0a6db0bd6d0e038bea71d30d808c7d98cb3bf7268a95bf5081b65"
WETH_DEPOSIT_TOPIC = "0xe1fff88700000000000000000000000000000000000000000000000000000000"
SOLVER_TX_RESULT_TOPIC = "0x94e79da376f3bc5202c947c2466a329832d3e9af2f4e094a18c160868453273c"
OEV_ALLOCATED_TOPIC = "0x55e296174f36ba9a31749a5aa57250d20c2d72f19774c393762cddd0847e9493"

DEFAULT_DECIMALS = {
    USDC: 6,
    WETH: 18,
    "0x2ae3f1ec7e1f50164e11ad6c905b504e49c585d0": 18, # cbETH
    "0xc1cba3fcea344f92d9239c08c0568f6f2f0ee452": 18, # wstETH
    "0xcbb7c0000ab88b473b1f5afd9ef808440eed33bf": 8,  # cbBTC
    "0x940181a94a35a4569e4529a3cdfb74e38fd98631": 18, # AERO
    "0x60a3e35cc302bfa44cb288bc5a4f316fdb1adb42": 6,  # EURC
    "0xcb585250f852c6c6bf90434ab21a00f02833a4af": 6,  # cbXRP
}

def parse_erc20_transfers(logs: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Parse all ERC20 Transfer events from transaction logs."""
    transfers = []
    for log in logs:
        topics = log.get("topics", [])
        if not topics or topics[0].lower() != TRANSFER_TOPIC:
            continue
        if len(topics) < 3:
            continue
        try:
            token = log.get("address", "").lower()
            from_addr = "0x" + topics[1][-40:].lower()
            to_addr = "0x" + topics[2][-40:].lower()
            data_hex = log.get("data", "0x0")
            amount = int(data_hex, 16) if data_hex and data_hex != "0x" else 0
            transfers.append({
                "token": token,
                "from": from_addr,
                "to": to_addr,
                "amount": amount,
                "log_index": int(log.get("logIndex", "0x0"), 16) if isinstance(log.get("logIndex"), str) else log.get("logIndex", 0)
            })
        except Exception:
            continue
    return transfers


def parse_atlas_events(logs: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Parse Atlas and OEV specific logs (SolverTxResult, OevAllocated, WETH withdrawal)."""
    res = {
        "solver_address": None,
        "execution_environment": None,
        "dapp_control": None,
        "bid_token": None,
        "bid_amount_raw": 0,
        "oev_allocated_amount_raw": 0,
        "weth_withdrawn_by_solver_raw": 0,
    }

    for log in logs:
        topics = log.get("topics", [])
        if not topics:
            continue
        t0 = topics[0].lower()

        # SolverTxResult(address solver, address executionEnvironment, address dAppControl, address bidToken, uint256 bidAmount, bool success, bool result, uint256 gasUsed)
        if t0 == SOLVER_TX_RESULT_TOPIC and len(topics) >= 4:
            try:
                res["solver_address"] = "0x" + topics[1][-40:].lower()
                res["execution_environment"] = "0x" + topics[2][-40:].lower()
                res["dapp_control"] = "0x" + topics[3][-40:].lower()
                data = log.get("data", "")
                if data.startswith("0x"): data = data[2:]
                # abi decoded: [0:32] bidToken, [32:64] bidAmount, [64:96] success, [96:128] result, [128:160] gasUsed
                if len(data) >= 128:
                    bid_token_addr = "0x" + data[24:64].lower()
                    bid_amt = int(data[64:128], 16)
                    res["bid_token"] = bid_token_addr
                    res["bid_amount_raw"] = bid_amt
            except Exception:
                pass

        # OevAllocated(address protocol, address recipient, uint256 oevAmount, uint256 chainlinkFee, uint256 totalRecaptured)
        elif t0 == OEV_ALLOCATED_TOPIC:
            try:
                data = log.get("data", "")
                if data.startswith("0x"): data = data[2:]
                if len(data) >= 64:
                    res["oev_allocated_amount_raw"] = int(data[:64], 16)
            except Exception:
                pass

        # WETH Withdrawal
        elif t0 == WETH_WITHDRAWAL_TOPIC and len(topics) >= 2:
            try:
                withdrawer = "0x" + topics[1][-40:].lower()
                data_hex = log.get("data", "0x0")
                amt = int(data_hex, 16) if data_hex and data_hex != "0x" else 0
                if res["solver_address"] and withdrawer == res["solver_address"]:
                    res["weth_withdrawn_by_solver_raw"] += amt
                elif not res["solver_address"]:
                    res["weth_withdrawn_by_solver_raw"] += amt
            except Exception:
                pass

    return res


def calculate_address_token_flows(transfers: List[Dict[str, Any]]) -> Dict[str, Dict[str, int]]:
    """Compute net token balance change per address in the transaction (positive = net inflow)."""
    flows: Dict[str, Dict[str, int]] = {}
    for t in transfers:
        tok = t["token"].lower()
        frm = t["from"].lower()
        to_a = t["to"].lower()
        amt = t["amount"]

        if frm not in flows: flows[frm] = {}
        if to_a not in flows: flows[to_a] = {}

        flows[frm][tok] = flows[frm].get(tok, 0) - amt
        flows[to_a][tok] = flows[to_a].get(tok, 0) + amt

    # Remove 0 balance entries
    cleaned_flows = {}
    for addr, tok_dict in flows.items():
        nonzero = {k: v for k, v in tok_dict.items() if v != 0}
        if nonzero:
            cleaned_flows[addr] = nonzero
    return cleaned_flows


def classify_addresses(
    flows: Dict[str, Dict[str, int]],
    tx_from: str,
    tx_to: str,
    solver_addr: Optional[str] = None,
    execution_env: Optional[str] = None
) -> Dict[str, str]:
    """
    Classify addresses into MORPHO, POOL, EXECUTOR, SEARCHER, RECAPTURE, BORROWER/OTHER.
    """
    classification = {}
    tx_from = tx_from.lower()
    tx_to = tx_to.lower()
    morpho = MORPHO_BLUE.lower()
    solver = solver_addr.lower() if solver_addr else None
    exec_env = execution_env.lower() if execution_env else None

    for addr, tok_dict in flows.items():
        addr_l = addr.lower()
        if addr_l == morpho:
            classification[addr_l] = "MORPHO"
        elif addr_l == tx_to or addr_l == exec_env:
            classification[addr_l] = "EXECUTOR"
        elif addr_l == tx_from or addr_l == solver:
            classification[addr_l] = "SEARCHER"
        else:
            # Check if POOL: has both positive and negative flow across different tokens
            pos_tokens = [tok for tok, amt in tok_dict.items() if amt > 0]
            neg_tokens = [tok for tok, amt in tok_dict.items() if amt < 0]
            if len(pos_tokens) >= 1 and len(neg_tokens) >= 1:
                classification[addr_l] = "POOL"
            elif any(amt > 0 for amt in tok_dict.values()):
                # Net inflow address that is not Morpho, not Searcher, not Pool -> Candidate for RECAPTURE
                classification[addr_l] = "RECAPTURE"
            else:
                classification[addr_l] = "OTHER"

    return classification


def compute_retention_metrics(
    flows: Dict[str, Dict[str, int]],
    classification: Dict[str, str],
    token_prices: Dict[str, float],
    token_decimals: Dict[str, int],
    gross_reward_usdc: float,
    atlas_events: Optional[Dict[str, Any]] = None
) -> Dict[str, Any]:
    """
    Convert net flows into USDC terms and calculate retention, bid_share, slippage, residual.
    """
    net_flows_usdc: Dict[str, float] = {addr: 0.0 for addr in flows}

    for addr, tok_dict in flows.items():
        total_usdc = 0.0
        for tok, raw_amt in tok_dict.items():
            dec = token_decimals.get(tok.lower(), 18)
            price = token_prices.get(tok.lower(), 0.0)
            token_units = raw_amt / (10 ** dec)
            usdc_val = token_units * price
            total_usdc += usdc_val
        net_flows_usdc[addr] = total_usdc

    # Sum by category
    searcher_net = sum(val for addr, val in net_flows_usdc.items() if classification.get(addr) == "SEARCHER")
    recapture_net = sum(val for addr, val in net_flows_usdc.items() if classification.get(addr) == "RECAPTURE")
    pool_slippage = sum(val for addr, val in net_flows_usdc.items() if classification.get(addr) == "POOL")
    executor_net = sum(val for addr, val in net_flows_usdc.items() if classification.get(addr) == "EXECUTOR")
    morpho_net = sum(val for addr, val in net_flows_usdc.items() if classification.get(addr) == "MORPHO")

    # If Atlas bidAmount was recorded in ETH and not captured in ERC20 transfers (native ETH bid payment)
    # The solver withdrew WETH or paid native ETH to executionEnvironment
    atlas_bid_usdc = 0.0
    if atlas_events and atlas_events.get("bid_amount_raw", 0) > 0:
        eth_price = token_prices.get(WETH.lower(), 0.0)
        atlas_bid_usdc = (atlas_events["bid_amount_raw"] / 1e18) * eth_price

    # In SVR architecture, the recapture is the bid paid to execution environment/protocol
    # If recapture_net is 0 because bid was in native ETH, use atlas_bid_usdc
    effective_recapture_usdc = max(recapture_net, atlas_bid_usdc)

    # In case searcher net includes the withdrawn ETH that was paid out as bid, adjust searcher net:
    # If WETH was withdrawn into ETH and paid as bid, the WETH outflow is already in searcher_net (negative),
    # meaning searcher_net reflects post-bid net retention!
    retention_ratio = searcher_net / gross_reward_usdc if gross_reward_usdc > 0 else 0.0
    bid_share_ratio = effective_recapture_usdc / gross_reward_usdc if gross_reward_usdc > 0 else 0.0

    # Residual represents the unexplained gap between gross liquidation reward and accounted flows
    # In perfect arbitrage: gross_reward ~= searcher_net + recapture + pool_slippage (accounting for pool spread)
    explained_val = searcher_net + effective_recapture_usdc + pool_slippage
    residual_usdc = gross_reward_usdc - explained_val

    return {
        "gross_reward_usdc": round(gross_reward_usdc, 4),
        "searcher_net_usdc": round(searcher_net, 4),
        "recapture_usdc": round(effective_recapture_usdc, 4),
        "atlas_bid_usdc": round(atlas_bid_usdc, 4),
        "pool_slippage_usdc": round(pool_slippage, 4),
        "executor_net_usdc": round(executor_net, 4),
        "morpho_net_usdc": round(morpho_net, 4),
        "residual_usdc": round(residual_usdc, 4),
        "retention": round(retention_ratio, 6),
        "bid_share": round(bid_share_ratio, 6),
        "address_flows_usdc": {k: round(v, 4) for k, v in net_flows_usdc.items()},
        "classification": classification
    }
