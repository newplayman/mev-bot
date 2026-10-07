import json
import random
from dataclasses import dataclass
from typing import Any
from tools.shadow.v4_hook_models import (
    HOOK_64E9,
    HOOK_E5E7,
    Hook64e9Model,
    HookE5e7Model,
)
from tools.shadow.local_state import LocalTickWindow

@dataclass
class DummyPoolState:
    sqrt_price_x96: int
    tick: int
    liquidity: int
    lp_fee: int = 0
    v4_swap_fee_zfo: Any = None
    v4_swap_fee_ofz: Any = None
    pool: str = ""
    venue: str = "v4"

def make_window():
    win = LocalTickWindow()
    win.initialized = True
    win.min_observed_tick = -887272
    win.max_observed_tick = 887272
    win.ticks = {}
    return win

def generate():
    random.seed(1337)
    vectors = {"hook_64e9": [], "hook_e5e7": []}

    # 1. Hook64e9 vectors (12 cases)
    model_64 = Hook64e9Model()
    pool_id_64 = "0x14f8cf472104b8823340025c004d022de12ab0e4d7e8112a6dc73c1979e044ad"
    
    # Base states
    states_64 = [
        {"sqrt_price_x96": 4113921198654034019224082, "tick": -197325, "liquidity": 3910736539112028, "tick_spacing": 60},
        {"sqrt_price_x96": 79228162514264337593543950336, "tick": 0, "liquidity": 10000000000000000000, "tick_spacing": 60},
        {"sqrt_price_x96": 150000000000000000000000000000, "tick": 12760, "liquidity": 50000000000000000000, "tick_spacing": 10},
    ]

    fee_pips_list = [100, 500, 3000, 10000]
    b_bps_list = [1, 5, 20, 50]
    amounts_64 = [
        7599, 75995, 34837889631952, 348378896319522,
        1000000, 50000000, 1000000000000, 123456789012345,
        999999999, 4242424242, 8888888888888, 10000000000000000
    ]

    for i in range(12):
        st = states_64[i % len(states_64)]
        fee_pips = fee_pips_list[i % len(fee_pips_list)]
        b_bps = b_bps_list[i % len(b_bps_list)]
        zfo = (i % 2 == 0)
        amt = amounts_64[i]

        model_64.init_pool(pool_id_64, fee_pips=fee_pips, b_bps=b_bps, enabled=True)
        pool_state = DummyPoolState(
            sqrt_price_x96=st["sqrt_price_x96"],
            tick=st["tick"],
            liquidity=st["liquidity"],
        )
        win = make_window()
        meta = {"key": {"hooks": HOOK_64E9}, "fee": 0x800000, "tick_spacing": st["tick_spacing"]}

        res = model_64.quote_leg(
            pool_id=pool_id_64,
            pool_meta=meta,
            pool_state=pool_state,
            window=win,
            zero_for_one=zfo,
            amount_in=amt,
            tick_spacing=st["tick_spacing"],
        )
        assert res.ok, f"64e9 quote failed on test {i}: {res.reason}"

        take = (amt * b_bps) // 10000
        eff_in = amt - take
        eff_fee_bps = model_64.effective_fee_bps(pool_id_64, zfo, pool_state, meta, win)

        vectors["hook_64e9"].append({
            "idx": i,
            "pool_id": pool_id_64,
            "fee_pips": fee_pips,
            "b_bps": b_bps,
            "enabled": True,
            "zero_for_one": zfo,
            "amount_in": str(amt),
            "sqrt_price_x96": str(st["sqrt_price_x96"]),
            "tick": st["tick"],
            "liquidity": str(st["liquidity"]),
            "tick_spacing": st["tick_spacing"],
            "expected_take": str(take),
            "expected_effective_in": str(eff_in),
            "expected_actual_out": str(res.amount_out),
            "expected_effective_fee_bps": eff_fee_bps,
        })

    # 2. HookE5e7 vectors (12 cases)
    model_e5 = HookE5e7Model()
    pool_id_e5 = "0x338fce553e60c8b0acccde1956bc378586ef6f2935339ebae5804d429d461e44"

    states_e5 = [
        {"sqrt_price_x96": 79228162514264337593543950336, "tick": 0, "liquidity": 10000000000000000000, "tick_spacing": 60},
        {"sqrt_price_x96": 4113921198654034019224082, "tick": -197325, "liquidity": 3910736539112028, "tick_spacing": 60},
        {"sqrt_price_x96": 200000000000000000000000000000, "tick": 18492, "liquidity": 80000000000000000000, "tick_spacing": 200},
    ]

    creator_bps_list = [0, 10, 50, 150]
    hook_fee_bps_list = [100, 100, 200, 50]
    pool_fees = [0, 500, 3000, 10000]
    amounts_e5 = [
        8459534, 84426675, 12122373332043781107954, 120919956218970354506687,
        500000, 25000000, 9876543210123, 77777777777777,
        1234567, 9876543210, 333333333333333, 55555555555555555
    ]

    for i in range(12):
        st = states_e5[i % len(states_e5)]
        creator_bps = creator_bps_list[i % len(creator_bps_list)]
        hook_fee_bps = hook_fee_bps_list[i % len(hook_fee_bps_list)]
        pool_fee = pool_fees[i % len(pool_fees)]
        zfo = (i % 2 == 1)
        amt = amounts_e5[i]

        model_e5.init_pool(pool_id_e5, creator_bps=creator_bps, hook_fee_bps=hook_fee_bps)
        pool_state = DummyPoolState(
            sqrt_price_x96=st["sqrt_price_x96"],
            tick=st["tick"],
            liquidity=st["liquidity"],
            lp_fee=pool_fee,
        )
        win = make_window()
        meta = {"key": {"hooks": HOOK_E5E7}, "fee": pool_fee, "tick_spacing": st["tick_spacing"]}

        res = model_e5.quote_leg(
            pool_id=pool_id_e5,
            pool_meta=meta,
            pool_state=pool_state,
            window=win,
            zero_for_one=zfo,
            amount_in=amt,
            tick_spacing=st["tick_spacing"],
        )
        assert res.ok, f"e5e7 quote failed on test {i}: {res.reason}"

        eff_fee_bps = model_e5.effective_fee_bps(pool_id_e5, zfo, pool_state, meta, win)

        vectors["hook_e5e7"].append({
            "idx": i,
            "pool_id": pool_id_e5,
            "creator_bps": creator_bps,
            "hook_fee_bps": hook_fee_bps,
            "pool_fee_pips": pool_fee,
            "zero_for_one": zfo,
            "amount_in": str(amt),
            "sqrt_price_x96": str(st["sqrt_price_x96"]),
            "tick": st["tick"],
            "liquidity": str(st["liquidity"]),
            "tick_spacing": st["tick_spacing"],
            "expected_actual_out": str(res.amount_out),
            "expected_effective_fee_bps": eff_fee_bps,
        })

    with open("rh_tri/tests/fixtures/hook_vectors.json", "w") as f:
        json.dump(vectors, f, indent=2)

    print(f"Generated {len(vectors['hook_64e9'])} Hook64e9 vectors and {len(vectors['hook_e5e7'])} HookE5e7 vectors (Total: {len(vectors['hook_64e9']) + len(vectors['hook_e5e7'])})")

if __name__ == "__main__":
    generate()
