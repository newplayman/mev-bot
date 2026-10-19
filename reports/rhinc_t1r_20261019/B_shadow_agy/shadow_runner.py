"""Forward Shadow Runner and Observer for Morpho wsNET/USDG market.
Executes non-broadcasting real-time observation and counterfactual simulations.
Tracks oracle TWAP schedule, calculates discrete step countdown to S0,
monitors active high-risk borrower health ratios, and performs eth_call code override
simulations against RhMorphoWwsNetExecutor runtime.

Adheres strictly to:
- Single concurrency, interval >= 0.55s
- Total RPC budget <= 20,000 requests
- Safe checkpointing and state persistence to JSONL
"""
from __future__ import annotations

import json
import os
import sys
import time
from typing import Any, Dict, List, Optional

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
OBSERVATIONS_FILE = os.path.join(HERE, "forward_shadow_observations.jsonl")
SIMULATIONS_FILE = os.path.join(HERE, "simulation_records.jsonl")
BREAKPOINT_FILE = os.path.join(HERE, "breakpoint.json")
CENSUS_FILE = os.path.join(HERE, "forward_shadow_census.jsonl")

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


def load_priority_borrowers(limit: int = 15) -> list[str]:
    """Loads highest risk active borrowers from census."""
    if not os.path.exists(CENSUS_FILE):
        return []
    active = []
    with open(CENSUS_FILE, "r") as f:
        for line in f:
            try:
                rec = json.loads(line)
                if rec.get("borrow_shares", 0) > 0 and rec.get("health_ratio") is not None:
                    active.append(rec)
            except Exception:
                pass
    active.sort(key=lambda x: x.get("health_ratio") or 999.0)
    return [x["borrower"] for x in active[:limit]]


class ShadowObserver:
    def __init__(self, cycles: int = 10, priority_borrowers: list[str] | None = None):
        self.max_cycles = cycles
        self.priority_borrowers = priority_borrowers or load_priority_borrowers(15)
        self.runtime_hex, self.virtual_executor, self.owner = load_executor_setup()
        self.started_time = time.time()
        self.cycle_count = 0
        self.simulations_run = 0
        self.observations_logged = 0

    def run(self) -> dict:
        print(f"[Shadow Observer] Starting observer for {self.max_cycles} cycles. Priority borrowers: {len(self.priority_borrowers)}")
        print(f"[Shadow Observer] Initial RPC count: {rpc.get_call_count()}")

        # Load or initialize breakpoint
        state: dict[str, Any] = {
            "strategy": "RH_MORPHO_WWSNET_SHADOW",
            "market_id": MARKET_ID,
            "cycles_completed": 0,
            "observations_logged": 0,
            "simulations_run": 0,
            "last_oracle_price": None,
            "last_obs_timestamp": None,
            "last_s0": None,
            "start_time_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "status": "RUNNING",
        }
        if os.path.exists(BREAKPOINT_FILE):
            try:
                with open(BREAKPOINT_FILE, "r") as f:
                    old_state = json.load(f)
                    state["cycles_completed"] = old_state.get("cycles_completed", 0)
                    state["observations_logged"] = old_state.get("observations_logged", 0)
                    state["simulations_run"] = old_state.get("simulations_run", 0)
            except Exception:
                pass

        for c in range(self.max_cycles):
            self.cycle_count += 1
            cycle_idx = state["cycles_completed"] + 1
            t_now = time.time()

            print(f"\n--- [Shadow Cycle {cycle_idx}] Starting cycle at {time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(t_now))} ---")

            # 1. Fetch current block header
            hdr = rpc.call("eth_getBlockByNumber", ["latest", False], f"shadow_hdr_{cycle_idx}")
            block_num = int(hdr["number"], 16)
            block_hash = hdr["hash"]
            block_ts = int(hdr["timestamp"], 16)
            tag = hex(block_num)

            # 2. Fetch market parameters and state
            m_raw = rpc.call("eth_call", [{"to": MORPHO, "data": "0x5c60e39a" + MARKET_ID[2:]}, tag], f"shadow_mkt_{cycle_idx}")
            m_words = [int(m_raw[2 + i * 64:2 + (i + 1) * 64], 16) for i in range(6)]
            mkt_snap = MarketSnapshot(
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

            # 3. Fetch oracle price and TWAP observation
            price_raw = rpc.call("eth_call", [{"to": ORACLE, "data": "0xa035b1fe"}, tag], f"shadow_price_{cycle_idx}")
            price_now = int(price_raw, 16)

            last_obs_raw = rpc.call("eth_call", [{"to": TWAP, "data": "0x1667bcec"}, tag], f"shadow_twap_{cycle_idx}")
            last_obs = int(last_obs_raw, 16)
            S0 = last_obs + PERIOD
            dt_s0 = S0 - block_ts

            # Price at S0-1 and S0 if still before S0
            price_s0_m1 = None
            price_s0 = None
            if block_ts < S0:
                try:
                    p_m1_raw = rpc.call("eth_call", [{"to": ORACLE, "data": "0xa035b1fe"}, tag, {}, {"time": hex(S0 - 1)}], f"shadow_s0m1_{cycle_idx}")
                    price_s0_m1 = int(p_m1_raw, 16)
                    p_s0_raw = rpc.call("eth_call", [{"to": ORACLE, "data": "0xa035b1fe"}, tag, {}, {"time": hex(S0)}], f"shadow_s0_{cycle_idx}")
                    price_s0 = int(p_s0_raw, 16)
                except Exception:
                    pass

            oracle_snap = OracleObservationSnapshot(
                oracle_address=ORACLE,
                last_obs_timestamp=last_obs,
                price_now=price_now,
                price_at_S0_minus_1=price_s0_m1,
                price_at_S0=price_s0,
                input_block_number=block_num,
                input_block_hash=block_hash,
                input_timestamp=block_ts,
            )

            print(f"  Block: {block_num} | Price: {price_now * 1e12 / 1e36:.4f} USDG | LastObs: {last_obs} | S0 in {dt_s0}s")

            # 4. Audit priority borrowers and simulate
            cycle_observations = []
            for b_idx, borrower in enumerate(self.priority_borrowers):
                b_clean = borrower.lower()
                pos_raw = rpc.call(
                    "eth_call",
                    [{"to": MORPHO, "data": "0x93c52062" + MARKET_ID[2:] + b_clean[2:].rjust(64, "0")}, tag],
                    f"shadow_pos_{cycle_idx}_{b_idx}",
                )
                p_words = [int(pos_raw[2 + i * 64:2 + (i + 1) * 64], 16) for i in range(3)]
                pos_snap = PositionSnapshot(
                    user=b_clean,
                    supply_shares=p_words[0],
                    borrow_shares=p_words[1],
                    collateral=p_words[2],
                )

                if pos_snap.borrow_shares == 0:
                    continue

                d_assets = debt(pos_snap.borrow_shares, mkt_snap.total_borrow_assets, mkt_snap.total_borrow_shares)
                mb = max_borrow(pos_snap.collateral, price_now, LLTV)
                hr = (mb / d_assets) if d_assets > 0 else 999.0

                pred = predict_position(
                    market=mkt_snap,
                    position=pos_snap,
                    oracle=oracle_snap,
                    eval_block_number=block_num,
                    eval_block_hash=block_hash,
                    eval_timestamp=block_ts,
                    horizon_seconds=7200,
                )

                # Simulation against RhMorphoWwsNetExecutor runtime
                calldata = "0xc52ab778" + b_clean[2:].rjust(64, "0") + hex(pos_snap.borrow_shares)[2:].rjust(64, "0") + hex(1)[2:].rjust(64, "0")
                state_override = {self.virtual_executor: {"code": self.runtime_hex}}
                call_obj = {"from": self.owner, "to": self.virtual_executor, "data": calldata, "gas": "0x2dc6c0", "value": "0x0"}

                sim_res_record: dict[str, Any] = {
                    "timestamp_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                    "cycle": cycle_idx,
                    "block_number": block_num,
                    "borrower": b_clean,
                    "repaid_shares": pos_snap.borrow_shares,
                    "debt_assets": d_assets,
                    "health_ratio": round(hr, 6),
                }

                try:
                    res_raw = rpc.call("eth_call", [call_obj, tag, state_override], f"shadow_sim_{cycle_idx}_{b_idx}")
                    sim_profit = int(res_raw, 16)
                    sim_res_record["success"] = True
                    sim_res_record["profit_usdg"] = round(sim_profit / 1e6, 6)
                    sim_res_record["classification"] = "SIMULATION_PROFIT_SUCCESS"
                except Exception as e:
                    err = str(e)
                    sim_res_record["success"] = False
                    sim_res_record["revert_reason"] = err
                    if "position is healthy" in err:
                        sim_res_record["classification"] = "HEALTHY_AT_OBSERVED_BLOCK"
                    elif "EmptyCollateral" in err:
                        sim_res_record["classification"] = "REJECTED_EMPTY_COLLATERAL"
                    else:
                        sim_res_record["classification"] = "REVERT_OTHER"

                self.simulations_run += 1
                with open(SIMULATIONS_FILE, "a", encoding="utf-8") as sf:
                    sf.write(json.dumps(sim_res_record) + "\n")

                obs_entry = {
                    "cycle": cycle_idx,
                    "timestamp_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                    "block_number": block_num,
                    "borrower": b_clean,
                    "health_ratio": round(hr, 6),
                    "debt_usd": round(d_assets / 1e6, 4),
                    "collateral_usd": round(pos_snap.collateral * price_now / 1e36 / 1e6, 4),
                    "prediction": {
                        "T_star": pred.T_star,
                        "trigger_kind": pred.trigger_kind,
                        "time_to_liq_seconds": pred.time_to_liq_seconds,
                    },
                    "simulation_result": sim_res_record["classification"],
                }
                cycle_observations.append(obs_entry)
                with open(OBSERVATIONS_FILE, "a", encoding="utf-8") as of:
                    of.write(json.dumps(obs_entry) + "\n")
                self.observations_logged += 1

            # Update state checkpoint
            state["cycles_completed"] = cycle_idx
            state["observations_logged"] = self.observations_logged
            state["simulations_run"] = self.simulations_run
            state["last_block"] = block_num
            state["last_oracle_price"] = price_now
            state["last_obs_timestamp"] = last_obs
            state["last_s0"] = S0
            state["dt_to_s0"] = dt_s0
            state["total_rpc_calls"] = rpc.get_call_count()
            state["updated_utc"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

            with open(BREAKPOINT_FILE, "w", encoding="utf-8") as bpf:
                json.dump(state, bpf, indent=2)

            top1 = cycle_observations[0] if cycle_observations else None
            top1_info = f"Top1 {top1['borrower'][:10]} HR: {top1['health_ratio']}" if top1 else "No active"
            print(f"  Cycle {cycle_idx} finished. {len(cycle_observations)} positions audited. {top1_info}. Total RPC: {state['total_rpc_calls']}")

        state["status"] = "COMPLETED"
        with open(BREAKPOINT_FILE, "w", encoding="utf-8") as bpf:
            json.dump(state, bpf, indent=2)

        print(f"\n[Shadow Observer] Finished {self.max_cycles} cycles. Checkpoint saved to {BREAKPOINT_FILE}.")
        return state


if __name__ == "__main__":
    cycles = int(sys.argv[1]) if len(sys.argv) > 1 else 3
    observer = ShadowObserver(cycles=cycles)
    observer.run()
