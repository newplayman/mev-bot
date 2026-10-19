"""Full census of all 791 lifetime borrowers on Morpho wsNET market.
Identifies active debt positions, computes exact integer debt & health ratios,
runs predict_position for liquidation timing (T*), and conducts eth_call code-override
simulations against RhMorphoWwsNetExecutor to establish health or closure.
Streams results to forward_shadow_census.jsonl with checkpointing.
"""
from __future__ import annotations

import json
import os
import sys
import time
from typing import Any, Dict, List

from . import rpc
from .predict import (
    PERIOD,
    FuturePricePoint,
    MarketSnapshot,
    OracleObservationSnapshot,
    PositionSnapshot,
    debt,
    max_borrow,
    predict_position,
)

HERE = os.path.dirname(os.path.abspath(__file__))
ALL_BORROWERS_FILE = os.path.join(HERE, "all_borrowers.json")
CENSUS_OUTPUT_FILE = os.path.join(HERE, "forward_shadow_census.jsonl")
CHECKPOINT_FILE = os.path.join(HERE, "census_checkpoint.json")

MORPHO = "0x9D53d5E3bd5E8d4Cbfa6DB1ca238AEA02E651010"
MARKET_ID = "0xaa586d26a6fe62d9c0f0948fede6e2130500ac7a655587447e2d4a37e6330589"
ORACLE = "0xCDE9599059f8Ae6D6B9F33A0aF7877827ec75F16"
TWAP = "0x929631b33f4070d6f54477fba3fd27566567daca"
USDG = "0x5fc5360D0400a0Fd4f2af552ADD042D716F1d168"
WWSNET = "0x63C12667638f2Ae6fC6ae09B43D98Ec84a8586eA"
LLTV = 625000000000000000


def load_executor_setup() -> tuple[str, str, str]:
    evidence_path = os.path.join(HERE, "..", "..", "rh_incremental_20261017", "evidence.json")
    with open(evidence_path, "r") as f:
        d = json.load(f)
    sim = d["B_nitro_fee_simulation"]
    return sim["runtime_hex"], sim["virtual_executor"], sim["owner"]


def run_borrower_census(max_count: int | None = None) -> dict:
    with open(ALL_BORROWERS_FILE, "r") as f:
        all_borrowers = json.load(f)

    if max_count is not None:
        all_borrowers = all_borrowers[:max_count]

    total_borrowers = len(all_borrowers)
    print(f"[Census] Starting census for {total_borrowers} borrowers...")

    runtime_hex, virtual_executor, owner = load_executor_setup()

    # Load checkpoint if exists
    checked_borrowers = set()
    if os.path.exists(CHECKPOINT_FILE):
        try:
            with open(CHECKPOINT_FILE, "r") as f:
                cp = json.load(f)
                checked_borrowers = set(cp.get("checked", []))
                print(f"[Census] Resuming from checkpoint: {len(checked_borrowers)} already audited.")
        except Exception as e:
            print(f"[Census] Warning loading checkpoint: {e}")

    # 1. Capture market baseline and oracle snapshot
    head_hdr = rpc.call("eth_getBlockByNumber", ["latest", False], "census_head")
    head_num = int(head_hdr["number"], 16)
    head_hash = head_hdr["hash"]
    head_ts = int(head_hdr["timestamp"], 16)
    head_tag = hex(head_num)

    m_raw = rpc.call("eth_call", [{"to": MORPHO, "data": "0x5c60e39a" + MARKET_ID[2:]}, head_tag], "census_market")
    m_words = [int(m_raw[2 + i * 64:2 + (i + 1) * 64], 16) for i in range(6)]
    mkt = MarketSnapshot(
        market_id=MARKET_ID,
        total_supply_assets=m_words[0],
        total_supply_shares=m_words[1],
        total_borrow_assets=m_words[2],
        total_borrow_shares=m_words[3],
        last_update=m_words[4],
        fee=m_words[5],
        lltv=LLTV,
        borrow_rate_per_sec=3850000000,
        loan_token=USDG,
        collateral_token=WWSNET,
    )

    p_now_raw = rpc.call("eth_call", [{"to": ORACLE, "data": "0xa035b1fe"}, head_tag], "census_price_now")
    price_now = int(p_now_raw, 16)

    last_obs_raw = rpc.call("eth_call", [{"to": TWAP, "data": "0x1667bcec"}, head_tag], "census_twap_obs")
    last_obs = int(last_obs_raw, 16)
    S0 = last_obs + PERIOD

    price_s0_m1 = None
    price_s0 = None
    if head_ts < S0:
        try:
            p_m1_raw = rpc.call("eth_call", [{"to": ORACLE, "data": "0xa035b1fe"}, head_tag, {}, {"time": hex(S0 - 1)}], "census_s0m1")
            price_s0_m1 = int(p_m1_raw, 16)
            p_s0_raw = rpc.call("eth_call", [{"to": ORACLE, "data": "0xa035b1fe"}, head_tag, {}, {"time": hex(S0)}], "census_s0")
            price_s0 = int(p_s0_raw, 16)
        except Exception as e:
            print(f"[Census] Warning querying S0 price: {e}")

    oracle_snap = OracleObservationSnapshot(
        oracle_address=ORACLE,
        last_obs_timestamp=last_obs,
        price_now=price_now,
        price_at_S0_minus_1=price_s0_m1,
        price_at_S0=price_s0,
        input_block_number=head_num,
        input_block_hash=head_hash,
        input_timestamp=head_ts,
    )

    print(f"[Census] Baseline Block {head_num} (ts: {head_ts}), Price: {price_now}, S0: {S0} (in {S0 - head_ts}s)")

    # 2. Iterate borrowers and audit positions
    active_count = 0
    zero_debt_count = 0
    simulated_healthy_count = 0
    liquidatable_count = 0

    mode = "a" if os.path.exists(CENSUS_OUTPUT_FILE) and checked_borrowers else "w"
    with open(CENSUS_OUTPUT_FILE, mode, encoding="utf-8") as out_f:
        for idx, borrower in enumerate(all_borrowers):
            if borrower in checked_borrowers:
                continue

            borrower_clean = borrower.lower()
            pos_raw = rpc.call(
                "eth_call",
                [{"to": MORPHO, "data": "0x93c52062" + MARKET_ID[2:] + borrower_clean[2:].rjust(64, "0")}, head_tag],
                f"pos_{idx}",
            )
            p_words = [int(pos_raw[2 + i * 64:2 + (i + 1) * 64], 16) for i in range(3)]
            pos_snap = PositionSnapshot(
                user=borrower_clean,
                supply_shares=p_words[0],
                borrow_shares=p_words[1],
                collateral=p_words[2],
            )

            record: dict[str, Any] = {
                "audit_timestamp_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                "block_number": head_num,
                "block_timestamp": head_ts,
                "borrower": borrower_clean,
                "supply_shares": pos_snap.supply_shares,
                "borrow_shares": pos_snap.borrow_shares,
                "collateral": pos_snap.collateral,
            }

            if pos_snap.borrow_shares == 0:
                zero_debt_count += 1
                record["classification"] = "NO_DEBT"
                record["debt_usd"] = 0.0
                record["collateral_usd"] = round(pos_snap.collateral * price_now / 1e36 / 1e6, 4)
                record["health_ratio"] = None
                record["prediction"] = None
                record["simulation"] = None
            else:
                active_count += 1
                d_assets = debt(pos_snap.borrow_shares, mkt.total_borrow_assets, mkt.total_borrow_shares)
                mb = max_borrow(pos_snap.collateral, price_now, LLTV)
                hr = (mb / d_assets) if d_assets > 0 else 999.0

                record["debt_assets_raw"] = d_assets
                record["debt_usd"] = round(d_assets / 1e6, 4)
                record["collateral_usd"] = round(pos_snap.collateral * price_now / 1e36 / 1e6, 4)
                record["health_ratio"] = round(hr, 6)

                # Prediction with predict.py
                pred = predict_position(
                    market=mkt,
                    position=pos_snap,
                    oracle=oracle_snap,
                    eval_block_number=head_num,
                    eval_block_hash=head_hash,
                    eval_timestamp=head_ts,
                    horizon_seconds=7200,
                )
                record["prediction"] = {
                    "T_star": pred.T_star,
                    "trigger_kind": pred.trigger_kind,
                    "time_to_liq_seconds": pred.time_to_liq_seconds,
                    "confidence": pred.uncertainty.get("confidence_level"),
                }

                # eth_call simulation using RhMorphoWwsNetExecutor runtime
                calldata = "0xc52ab778" + borrower_clean[2:].rjust(64, "0") + hex(pos_snap.borrow_shares)[2:].rjust(64, "0") + hex(1)[2:].rjust(64, "0")
                state_override = {virtual_executor: {"code": runtime_hex}}
                call_obj = {"from": owner, "to": virtual_executor, "data": calldata, "gas": "0x2dc6c0", "value": "0x0"}

                sim_record: dict[str, Any] = {"method": "eth_call_code_override"}
                try:
                    sim_res = rpc.call("eth_call", [call_obj, head_tag, state_override], f"sim_{idx}")
                    sim_profit = int(sim_res, 16)
                    sim_record["success"] = True
                    sim_record["profit_raw_usdg"] = sim_profit
                    sim_record["profit_usdg"] = round(sim_profit / 1e6, 6)
                    record["classification"] = "SIMULATION_PROFITABLE_LIQUIDATABLE"
                    liquidatable_count += 1
                except Exception as e:
                    err_str = str(e)
                    sim_record["success"] = False
                    sim_record["revert_reason"] = err_str
                    if "position is healthy" in err_str:
                        record["classification"] = "HEALTHY_AT_OBSERVED_BLOCK"
                        simulated_healthy_count += 1
                    elif "EmptyCollateral" in err_str:
                        record["classification"] = "REJECTED_EMPTY_COLLATERAL"
                    else:
                        record["classification"] = "REVERT_OTHER"
                record["simulation"] = sim_record

            out_f.write(json.dumps(record) + "\n")
            out_f.flush()
            checked_borrowers.add(borrower)

            # Update checkpoint every 25 borrowers or on active position
            if len(checked_borrowers) % 25 == 0 or pos_snap.borrow_shares > 0:
                with open(CHECKPOINT_FILE, "w") as cpf:
                    json.dump({"checked": list(checked_borrowers), "timestamp": time.time()}, cpf)
                print(f"[Census Progress] {len(checked_borrowers)}/{total_borrowers} borrowers audited. Active: {active_count}, Zero Debt: {zero_debt_count}, Simulated Healthy: {simulated_healthy_count}, Liquidatable: {liquidatable_count}")

    # Final summary save
    summary = {
        "audit_name": "FULL_LIFETIME_BORROWER_CENSUS",
        "market_id": MARKET_ID,
        "block_number": head_num,
        "block_timestamp": head_ts,
        "total_borrowers_audited": len(checked_borrowers),
        "zero_debt_count": zero_debt_count,
        "active_debt_count": active_count,
        "simulated_healthy_count": simulated_healthy_count,
        "liquidatable_count": liquidatable_count,
        "oracle_price_now": price_now,
        "oracle_last_obs": last_obs,
        "S0": S0,
        "timestamp_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    print(f"\n[Census] Complete: {summary}")
    return summary


if __name__ == "__main__":
    run_borrower_census()
