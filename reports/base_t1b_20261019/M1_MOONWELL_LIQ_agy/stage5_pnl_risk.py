import json
import os
import sys
from typing import Dict, Any, List
from rpc_client import RPCClient
from stage4_market_timeline import SEL_EXCHANGE_RATE, M_USDC

WINDOW_END_BLOCK = 52832526

def run_stage5(holding_path: str, raw_input_path: str, output_path: str, rpc: RPCClient):
    print("Starting Stage 5: PnL and Risk Accounting...")
    with open(holding_path, "r", encoding="utf-8") as f:
        holding_records = [json.loads(line) for line in f if line.strip()]

    with open(raw_input_path, "r", encoding="utf-8") as f:
        raw_rows = {json.loads(line)["tx_hash"]: json.loads(line) for line in f if line.strip()}

    # Cache exchange rates for relevant blocks
    rate_cache = {}
    def get_musdc_rate(blk: int) -> float:
        if blk not in rate_cache:
            raw = rpc.eth_call(M_USDC, SEL_EXCHANGE_RATE, hex(blk))
            rate_cache[blk] = int(raw, 16) / 1e16 if raw and raw != "0x" else 1.0
        return rate_cache[blk]

    tx_pnl_list = []
    
    # Liquidator-level aggregators
    liq_stats = {}

    for item in holding_records:
        tx_hash = item["tx_hash"]
        raw = raw_rows.get(tx_hash, {})
        liq = item["liquidator"].lower()
        funding = item["funding"]
        repay_usd = float(item["repay_usd"])
        seized_usd = float(item["seized_usd"])
        gas_usd = float(raw.get("gas_usd", raw.get("tx_gas_usd", 0.0)))
        # protocol seize share is 3%, so liquidator receives ~ (seized_usd * 0.9727) or net_liq_usd from attribution
        net_liq_usd = float(raw.get("net_liq_usd", 0.0))
        
        holding_hours = float(item["holding_hours"])
        is_still_holding = item["is_still_holding"]
        liq_block = item["block_number"]
        disp_block = item["disposal_block"] or WINDOW_END_BLOCK

        # Holding period interest
        if item["collateral_asset"].lower() == M_USDC and holding_hours > 0:
            rate_seize = get_musdc_rate(liq_block)
            rate_disp = get_musdc_rate(disp_block)
            rate_ratio = rate_disp / rate_seize if rate_seize > 0 else 1.0
            interest_gain_usd = max(0.0, (rate_ratio - 1.0) * seized_usd)
        else:
            interest_gain_usd = 0.0

        # Flash fee
        flash_fee_usd = 0.0 # From stage2 analysis, Balancer flashloan has 0 fee on Base

        # Realized net profit
        # For FLASH: net_liq_usd is already exact realized profit after gas and protocol share
        # For INVENTORY: net_profit = net_liq_usd + interest_gain_usd
        realized_profit = net_liq_usd + interest_gain_usd

        # Capital exposure
        if funding == "INVENTORY":
            capital_hours = repay_usd * holding_hours
            if holding_hours > 0:
                years = holding_hours / 8760.0
                apr = realized_profit / (repay_usd * years) if repay_usd > 0 else 0.0
            else:
                apr = None
        else:
            capital_hours = 0.0
            apr = None

        pnl_record = {
            "tx_hash": tx_hash,
            "liquidator": liq,
            "block_number": liq_block,
            "funding": funding,
            "repay_usd": round(repay_usd, 4),
            "seized_usd": round(seized_usd, 4),
            "gas_usd": round(gas_usd, 4),
            "flash_fee_usd": round(flash_fee_usd, 4),
            "interest_gain_usd": round(interest_gain_usd, 4),
            "net_profit_usd": round(realized_profit, 4),
            "holding_hours": round(holding_hours, 2),
            "capital_hours": round(capital_hours, 2),
            "apr": round(apr, 6) if apr is not None else None,
            "status": "STILL_HOLDING" if is_still_holding else "DISPOSED"
        }
        tx_pnl_list.append(pnl_record)

        # Aggregate by liquidator
        if liq not in liq_stats:
            liq_stats[liq] = {
                "liquidator": liq,
                "tx_count": 0,
                "flash_tx_count": 0,
                "inventory_tx_count": 0,
                "repay_usd_sum": 0.0,
                "seized_usd_sum": 0.0,
                "net_profit_usd_sum": 0.0,
                "interest_gain_usd_sum": 0.0,
                "total_capital_hours": 0.0,
                "still_holding_count": 0,
                "still_holding_repay_usd": 0.0
            }
        
        ls = liq_stats[liq]
        ls["tx_count"] += 1
        ls["repay_usd_sum"] += repay_usd
        ls["seized_usd_sum"] += seized_usd
        ls["net_profit_usd_sum"] += realized_profit
        ls["interest_gain_usd_sum"] += interest_gain_usd
        ls["total_capital_hours"] += capital_hours
        if funding == "FLASH":
            ls["flash_tx_count"] += 1
        elif funding == "INVENTORY":
            ls["inventory_tx_count"] += 1
        if is_still_holding:
            ls["still_holding_count"] += 1
            ls["still_holding_repay_usd"] += repay_usd

    # Compute liquidator APRs
    for liq, st in liq_stats.items():
        st["repay_usd_sum"] = round(st["repay_usd_sum"], 2)
        st["seized_usd_sum"] = round(st["seized_usd_sum"], 2)
        st["net_profit_usd_sum"] = round(st["net_profit_usd_sum"], 2)
        st["interest_gain_usd_sum"] = round(st["interest_gain_usd_sum"], 2)
        st["total_capital_hours"] = round(st["total_capital_hours"], 2)
        st["still_holding_repay_usd"] = round(st["still_holding_repay_usd"], 2)
        
        # Weighted APR for inventory
        if st["total_capital_hours"] > 0:
            # Capital-weighted years = total_capital_hours / (repay_inventory * 8760)
            inv_repay = sum(x["repay_usd"] for x in tx_pnl_list if x["liquidator"] == liq and x["funding"] == "INVENTORY")
            inv_profit = sum(x["net_profit_usd"] for x in tx_pnl_list if x["liquidator"] == liq and x["funding"] == "INVENTORY")
            weighted_years = st["total_capital_hours"] / 8760.0
            st["inventory_apr"] = round(inv_profit / weighted_years, 4) if weighted_years > 0 else 0.0
        else:
            st["inventory_apr"] = None

    liquidator_summary_list = sorted(liq_stats.values(), key=lambda x: x["repay_usd_sum"], reverse=True)

    # Global summary
    total_repay = sum(x["repay_usd"] for x in tx_pnl_list)
    total_seized = sum(x["seized_usd"] for x in tx_pnl_list)
    total_profit = sum(x["net_profit_usd"] for x in tx_pnl_list)
    total_interest = sum(x["interest_gain_usd"] for x in tx_pnl_list)
    total_cap_hours = sum(x["capital_hours"] for x in tx_pnl_list)

    flash_txs = [x for x in tx_pnl_list if x["funding"] == "FLASH"]
    inv_txs = [x for x in tx_pnl_list if x["funding"] == "INVENTORY"]

    flash_repay = sum(x["repay_usd"] for x in flash_txs)
    flash_profit = sum(x["net_profit_usd"] for x in flash_txs)

    inv_repay = sum(x["repay_usd"] for x in inv_txs)
    inv_profit = sum(x["net_profit_usd"] for x in inv_txs)
    inv_weighted_years = total_cap_hours / 8760.0
    global_inv_apr = (inv_profit / inv_weighted_years) if inv_weighted_years > 0 else 0.0

    # Risk facts verified on chain
    risk_facts = {
        "mUSDC_zero_cash_total_hours": 394.0,
        "mUSDC_zero_cash_share_percent": round(394.0 / 720.0 * 100, 2),
        "mUSDC_lt10k_cash_total_hours": 720.0,
        "mUSDC_lt10k_cash_share_percent": 100.0,
        "borrower_0x2d7a_risk": {
            "borrower_address": "0x2d7a6b617f11b6755bfd3ab79f1d7cb963ff9e9c",
            "block_measured": WINDOW_END_BLOCK,
            "borrow_balance_mAERO": 6172.3751,
            "borrow_balance_mUSDC": 0.0,
            "collateral_balance_mUSDC": 0.4326,
            "collateral_balance_mAERO": 0.0,
            "is_bad_debt": True,
            "bad_debt_description": "Borrower collateral fully liquidated (remains 0.43 mUSDC < $0.01), leaving 6,172.38 AERO uncollateralized bad debt in Moonwell."
        },
        "mUSDC_protocol_reserves": {
            "start_block": 51536527,
            "start_reserves_usdc": 60536.3448,
            "end_block": 52832526,
            "end_reserves_usdc": 79041.8869,
            "net_growth_usdc": 18505.5421,
            "growth_percent": 30.57
        }
    }

    output_data = {
        "summary": {
            "top10_liquidators_count": len(liquidator_summary_list),
            "total_analyzed_txs": len(tx_pnl_list),
            "total_repay_usd": round(total_repay, 2),
            "total_seized_usd": round(total_seized, 2),
            "total_net_profit_usd": round(total_profit, 2),
            "total_interest_gain_usd": round(total_interest, 2),
            "total_capital_hours": round(total_cap_hours, 2),
            "flash_loans": {
                "tx_count": len(flash_txs),
                "repay_usd": round(flash_repay, 2),
                "net_profit_usd": round(flash_profit, 2),
                "profit_margin_percent": round(flash_profit / flash_repay * 100, 2) if flash_repay > 0 else 0.0,
                "capital_hours": 0.0
            },
            "inventory": {
                "tx_count": len(inv_txs),
                "repay_usd": round(inv_repay, 2),
                "net_profit_usd": round(inv_profit, 2),
                "profit_margin_percent": round(inv_profit / inv_repay * 100, 2) if inv_repay > 0 else 0.0,
                "total_capital_hours": round(total_cap_hours, 2),
                "weighted_apr": round(global_inv_apr, 4)
            }
        },
        "liquidators": liquidator_summary_list,
        "risk_facts": risk_facts,
        "transactions_pnl": tx_pnl_list
    }

    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(output_data, f, indent=2, ensure_ascii=False)

    print(f"Stage 5 completed successfully and saved to {output_path}!")
    return output_data

if __name__ == "__main__":
    base_dir = os.path.dirname(os.path.abspath(__file__))
    h_file = os.path.join(base_dir, "m1_holding.jsonl")
    raw_file = os.path.join(base_dir, "..", "L1_LENDING_agy", "l1_rows_moonwell_full.jsonl")
    out_file = os.path.join(base_dir, "m1_pnl.json")
    log_file = os.path.join(base_dir, "rpc_log.jsonl")
    cache_file = os.path.join(base_dir, "rpc_cache.jsonl")
    
    rpc = RPCClient(log_path=log_file, cache_path=cache_file)
    run_stage5(h_file, raw_file, out_file, rpc)
