import csv
import json
from decimal import Decimal
from pathlib import Path
import pytest
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools" / "onchain_research"))
from lh1_replay_r2 import replay_r2, decode_slot0, simulate_v4_fill, V4_MAIN_POOL


def test_decode_slot0_valid():
    # Slot0 with sqrtPriceX96 and tick
    raw = "0x0000000023283e83e800317d0000000000000001e253a8bad2778175fcbb6cf3"
    sp, tick = decode_slot0(raw)
    assert sp == 0x1e253a8bad2778175fcbb6cf3
    assert tick == 12669


def test_simulate_v4_fill_usd_and_net_degeneracy():
    P_t60 = Decimal("200")
    P_post = Decimal("205")
    L_pool = Decimal("100000000000")
    sold_net_raw = Decimal("1000000000")  # 1 NET

    # USDG side: eligible
    res_usdg = simulate_v4_fill(Decimal("1000"), Decimal("0.02"), P_t60, P_post, L_pool, sold_net_raw, "USDG")
    assert res_usdg["eligible"] is True
    assert res_usdg["sample_status"] == "MODELED"
    assert Decimal(res_usdg["net_pnl_usd"]) > 0

    # NET side: degenerate
    res_net = simulate_v4_fill(Decimal("1000"), Decimal("0.02"), P_t60, P_post, L_pool, sold_net_raw, "NET")
    assert res_net["eligible"] is False
    assert res_net["sample_status"] == "DEGENERATE"


def test_replay_r2_execution(tmp_path):
    tx_hash = "0x" + "11" * 32
    block = 81007003
    summary_data = {
        "transactions": [
            {
                "tx": tx_hash,
                "source_block": block,
                "verified_trace": True,
                "receipt_flows_verified": True,
                "receipt_status_success": True,
                "full_tx_identity_match": True,
                "v4_swap_events_fresh_receipt": [
                    {
                        "pool_id": V4_MAIN_POOL,
                        "amount0": 329987641,
                        "amount1": -1641752308,
                    }
                ],
                "v2_swap_events_fresh_receipt": [],
            }
        ]
    }
    state_row = {
        "tx": tx_hash,
        "block": block,
        "state_values": {
            f"tminus60_approx_b528:v4_slot0:{V4_MAIN_POOL}": "0x0000000023283e83e800317d0000000000000001e253a8bad2778175fcbb6cf3",
            f"liquidation_preblock:v4_slot0:{V4_MAIN_POOL}": "0x0000000023283e83e800317d0000000000000001e253a8bad2778175fcbb6cf3",
            f"post_liquidation_10min_approx_b6000:v4_slot0:{V4_MAIN_POOL}": "0x0000000023283e83e80031850000000000000001e286894572e3688bcf24a299",
            f"tminus60_approx_b528:v4_liquidity:{V4_MAIN_POOL}": "0x0000000000000000000000000000000000000000000000000000001bd0eb5164",
        }
    }
    summary_file = tmp_path / "summary.json"
    state_file = tmp_path / "state.jsonl"
    out_dir = tmp_path / "out"

    summary_file.write_text(json.dumps(summary_data))
    state_file.write_text(json.dumps(state_row) + "\n")

    summary_res = replay_r2(summary_file, state_file, None, out_dir)
    assert summary_res["total_tx_count"] == 1
    assert summary_res["sell_leg_count"] == 1
    assert (out_dir / "sell_legs.csv").exists()
    assert (out_dir / "scenarios.csv").exists()
    assert (out_dir / "summary.json").exists()
