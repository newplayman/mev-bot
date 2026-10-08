#!/usr/bin/env python3
"""Bounded read-only historical Morpho Blue health snapshots via RpcPool."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from eth_abi import decode, encode
from eth_utils import keccak

from research.base.rpc_pool import RpcCallError, RpcPool


MORPHO = "0xbbbbbbbbbb9cc5e90e3b3af64bdaf62c37eeffcb"
ORIGIN = Path("/Volumes/My Passport/Local-Migrations/base-research-data/T-004")
OUT = ORIGIN / "R015" / "meta" / "base_seed_health_preblocks_viewprobe_all.json"
SEED_PATH = ORIGIN / "meta" / "receipt_transfer_analysis.json"
PARAMS_PATH = ORIGIN / "meta" / "market_and_preblock_quote.json"
BLOCKS_BACK = (32, 8, 2, 1)
LLTV_SCALE = 10**18
ORACLE_SCALE = 10**36
VIRTUAL_SHARES = 10**6
WAD = 10**18


def sel(sig: str) -> bytes:
    return keccak(text=sig)[:4]


def uhex(n: int) -> str:
    return "0x" + n.to_bytes(32, "big").hex()


def call_data(signature: str, types: list[str], values: list[object]) -> str:
    return "0x" + (sel(signature) + encode(types, values)).hex()


def w_taylor_compounded(rate: int, elapsed: int) -> int:
    """Morpho MathLib.wTaylorCompounded: recursive first three Taylor terms."""
    if elapsed <= 0:
        return 0
    first = rate * elapsed
    second = first * first // (2 * WAD)
    third = second * first // (3 * WAD)
    return first + second + third


def to_assets_up(shares: int, assets: int, total_shares: int) -> int:
    numerator = shares * (assets + 1)
    denominator = total_shares + VIRTUAL_SHARES
    return (numerator + denominator - 1) // denominator


def decode_word(result: str) -> int:
    return int(result, 16)


def main() -> None:
    seed = json.loads(SEED_PATH.read_text())
    params_artifact = json.loads(PARAMS_PATH.read_text())
    events = seed["liquidations"]
    market_id = events[0]["marketId"]
    seed_block = int(events[0]["block"])
    borrowers = sorted({e["borrower"].lower() for e in events})
    p_row = next(r for r in params_artifact["rows"]
                 if r.get("tag") == "market_params_at_sample_block" and r.get("status") == "ok")
    raw_params = bytes.fromhex(p_row["result"][2:])
    loan_token, collateral_token, oracle, irm, lltv = decode(
        ["address", "address", "address", "address", "uint256"], raw_params)
    market_params = (loan_token, collateral_token, oracle, irm, lltv)

    pool = RpcPool.from_env(start_rps=0.5)
    rows: list[dict] = []
    consecutive_errors = 0
    stopped_reason = None

    def rpc(label: str, method: str, params: list, block: int | None = None) -> dict | None:
        nonlocal consecutive_errors, stopped_reason
        try:
            out = pool.call("base", method, params, return_meta=True, retries=1)
            consecutive_errors = 0
            rows.append({"label": label, "method": method, "block": block,
                         "provider": out.get("provider"), "request_id": out.get("request_id"),
                         "attempt_id": out.get("attempt_id"), "result": out["result"]})
            return rows[-1]
        except RpcCallError as exc:
            consecutive_errors += 1
            rows.append({"label": label, "method": method, "block": block,
                         "safe_error": str(exc)})
            if consecutive_errors >= 3:
                stopped_reason = "three_consecutive_all_pool_errors"
            return None

    states: list[dict] = []
    for back in BLOCKS_BACK:
        block = seed_block - back
        bn = hex(block)
        header = rpc(f"header_minus_{back}", "eth_getBlockByNumber", [bn, False], block)
        if stopped_reason:
            break
        if not header or not header.get("result"):
            continue
        timestamp = int(header["result"]["timestamp"], 16)
        mid_params = rpc(f"market_params_minus_{back}", "eth_call",
            [{"to": MORPHO, "data": call_data("idToMarketParams(bytes32)",
                ["bytes32"], [bytes.fromhex(market_id[2:])])}, bn], block)
        market = rpc(f"market_totals_minus_{back}", "eth_call",
            [{"to": MORPHO, "data": call_data("market(bytes32)",
                ["bytes32"], [bytes.fromhex(market_id[2:])])}, bn], block)
        oracle_price = rpc(f"oracle_price_minus_{back}", "eth_call",
            [{"to": oracle, "data": "0x" + sel("price()").hex()}, bn], block)
        if stopped_reason:
            break
        if not (mid_params and market and oracle_price):
            continue
        market_values = decode(["uint128", "uint128", "uint128", "uint128", "uint128", "uint128"],
                               bytes.fromhex(market["result"][2:]))
        market_struct = tuple(int(v) for v in market_values)
        rate_args = ["(address,address,address,address,uint256)",
                     "(uint128,uint128,uint128,uint128,uint128,uint128)"]
        rate_data = call_data(
            "borrowRateView((address,address,address,address,uint256),(uint128,uint128,uint128,uint128,uint128,uint128))",
            rate_args, [market_params, market_struct])
        rate = rpc(f"irm_borrow_rate_minus_{back}", "eth_call",
            [{"to": irm, "data": rate_data}, bn], block)
        positions = []
        for borrower in borrowers:
            pos = rpc(f"position_{borrower}_minus_{back}", "eth_call",
                [{"to": MORPHO, "data": call_data("position(bytes32,address)",
                    ["bytes32", "address"], [bytes.fromhex(market_id[2:]), borrower])}, bn], block)
            positions.append({"borrower": borrower, "row": pos})
            if stopped_reason:
                break
        if stopped_reason:
            break
        if not rate or any(not item["row"] for item in positions):
            continue
        rate_per_second = decode_word(rate["result"])
        interest_factor = w_taylor_compounded(rate_per_second,
            max(0, timestamp - market_struct[4]))
        accrued_borrow_assets = market_struct[2] + market_struct[2] * interest_factor // WAD
        accrued_supply_assets = market_struct[0] + market_struct[2] * interest_factor // WAD
        price = decode_word(oracle_price["result"])
        decoded_positions = []
        for item in positions:
            supply_shares, borrow_shares, collateral = decode(
                ["uint256", "uint128", "uint128"], bytes.fromhex(item["row"]["result"][2:]))
            debt_assets_up = to_assets_up(int(borrow_shares), accrued_borrow_assets, market_struct[3])
            collateral_value = int(collateral) * price // ORACLE_SCALE
            max_borrow_assets = collateral_value * int(lltv) // LLTV_SCALE
            decoded_positions.append({
                "borrower": item["borrower"], "supply_shares": str(supply_shares),
                "borrow_shares": str(borrow_shares), "collateral_assets": str(collateral),
                "debt_assets_accrued_up": str(debt_assets_up),
                "max_borrow_assets_by_lltv": str(max_borrow_assets),
                "healthy_at_sample": debt_assets_up <= max_borrow_assets,
            })
        states.append({"block": block, "blocks_before_liquidation": back,
            "timestamp": timestamp, "market_struct_raw": [str(v) for v in market_struct],
            "rate_per_second_wad": str(rate_per_second),
            "interest_elapsed_seconds": max(0, timestamp - market_struct[4]),
            "interest_factor_wad": str(interest_factor),
            "accrued_total_borrow_assets": str(accrued_borrow_assets),
            "accrued_total_supply_assets": str(accrued_supply_assets),
            "oracle_price_raw": str(price), "lltv_wad": str(lltv),
            "positions": decoded_positions})

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps({
        "started_utc": datetime.now(timezone.utc).isoformat(),
        "chain": "base", "morpho": MORPHO, "seed_transaction": events[0]["tx"],
        "seed_block": seed_block, "market_id": market_id,
        "market_params": {"loan_token": loan_token, "collateral_token": collateral_token,
            "oracle": oracle, "irm": irm, "lltv": str(lltv)},
        "borrowers": borrowers, "blocks_back_requested": list(BLOCKS_BACK),
        "states": states, "queries": rows,
        "query_count_success": sum("request_id" in r for r in rows),
        "query_count_errors": sum("safe_error" in r for r in rows),
        "consecutive_all_pool_errors": consecutive_errors, "stop_reason": stopped_reason,
            "accounting_note": "RpcPool-only read calls. Interest factor follows Morpho MathLib.wTaylorCompounded; health follows Morpho _isHealthy with debt shares toAssetsUp (1 virtual asset, 1e6 virtual shares) and two separate down-rounds for collateral value and LLTV. Samples are block snapshots, not the exact pre-liquidation transaction state or earliest unhealthy time.",
    }, indent=2))
    print("states", len(states), "requests", sum("request_id" in r for r in rows),
          "errors", sum("safe_error" in r for r in rows), "stop", stopped_reason,
          "path", OUT)
    for state in states:
        print("block", state["block"], "back", state["blocks_before_liquidation"],
              "price", state["oracle_price_raw"],
              "positions", [(p["borrower"], p["debt_assets_accrued_up"],
                             p["max_borrow_assets_by_lltv"], p["healthy_at_sample"])
                            for p in state["positions"]])


if __name__ == "__main__":
    main()
