"""Generate guarded calldata fixtures for Foundry E2E tests."""
import sys
from pathlib import Path
from typing import Dict

import eth_abi
from Crypto.Hash import keccak

REPO_ROOT = Path(__file__).resolve().parents[4]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools.live.arbplan import ArbPlan, LegSpec, PoolGuard, POOL_MANAGER, encode_execute_arb_guarded

FIXTURES_DIR = Path(__file__).resolve().parent

# Addresses determined deterministically in ArbExecutorV2PythonE2ETest
Q = "0x29ced945BB6A5acc52d2A29C7c7e8E5f84Cf299d"
B = "0x657Da1235e7DA3ADCAB6B43Fbb4358c06FEeBe1c"
V3_POOL = "0xE73298B17eBe0984411e0Ab68Cd20F96c908Bd1D"
V2_POOL = "0x2E1F9C95261889e1BF32C4Bc1e42dF6c85259c21"

# Onchain state
SQRT_P = 79228162514264337593543950336
RESERVE0 = 1000000000000000000000  # 1000e18
RESERVE1 = 1100000000000000000000  # 1100e18

DEADLINE = 100_000_000_000
MAX_BLOCK_NUMBER = 80_000_000_000
MIN_PROFIT = 1_000


def _compute_v4_pool_id(c0: str, c1: str, fee: int, tick_spacing: int, hooks: str) -> bytes:
    encoded = eth_abi.encode(
        ["address", "address", "uint24", "int24", "address"],
        [c0, c1, fee, tick_spacing, hooks],
    )
    k = keccak.new(digest_bits=256)
    k.update(encoded)
    return k.digest()


def generate_all_fixtures() -> Dict[str, str]:
    # Plan 1: V3 + V2
    leg_a_v3 = LegSpec(kind="v3", pool=V3_POOL).encode()
    leg_b_v2 = LegSpec(kind="v2", pool=V2_POOL, fee_bps=30).encode()

    plan_v3_v2 = ArbPlan(
        leg_a=leg_a_v3,
        leg_b=leg_b_v2,
        token_quote=Q,
        token_base=B,
        direction=1,
        amount_in=10 * 10**18,
        min_profit=MIN_PROFIT,
        deadline=DEADLINE,
        max_block_number=MAX_BLOCK_NUMBER,
    )

    # 1. Passing guards: exact matches
    guards_pass = [
        PoolGuard(kind=2, target=V3_POOL, lo=SQRT_P, hi=SQRT_P, which=0),
        PoolGuard(kind=1, target=V2_POOL, which=0, lo=RESERVE0, hi=RESERVE0),
        PoolGuard(kind=1, target=V2_POOL, which=1, lo=RESERVE1, hi=RESERVE1),
    ]

    # 2. Failing guards: guard 0 fails (lo > observed)
    guards_fail_first = [
        PoolGuard(kind=2, target=V3_POOL, lo=SQRT_P + 100, hi=SQRT_P + 1000, which=0),
        PoolGuard(kind=1, target=V2_POOL, which=0, lo=RESERVE0, hi=RESERVE0),
        PoolGuard(kind=1, target=V2_POOL, which=1, lo=RESERVE1, hi=RESERVE1),
    ]

    # 3. Failing guards: guard 1 fails (second guard fails)
    guards_fail_second = [
        PoolGuard(kind=2, target=V3_POOL, lo=SQRT_P, hi=SQRT_P, which=0),
        PoolGuard(kind=1, target=V2_POOL, which=0, lo=RESERVE0 + 100, hi=RESERVE0 + 1000),
        PoolGuard(kind=1, target=V2_POOL, which=1, lo=RESERVE1, hi=RESERVE1),
    ]

    # Plan 2: V4 + V2
    v4_pool_id = _compute_v4_pool_id(Q, B, 500, 10, "0x0000000000000000000000000000000000000000")
    leg_a_v4 = LegSpec(kind="v4", token0=Q, token1=B, fee=500, tick_spacing=10).encode()

    plan_v4_v2 = ArbPlan(
        leg_a=leg_a_v4,
        leg_b=leg_b_v2,
        token_quote=Q,
        token_base=B,
        direction=1,
        amount_in=10 * 10**18,
        min_profit=MIN_PROFIT,
        deadline=DEADLINE,
        max_block_number=MAX_BLOCK_NUMBER,
    )

    # 4. V4 passing guards
    guards_v4_pass = [
        PoolGuard(kind=3, target=POOL_MANAGER, pool_id=v4_pool_id, lo=SQRT_P, hi=SQRT_P, which=0),
        PoolGuard(kind=1, target=V2_POOL, which=0, lo=RESERVE0, hi=RESERVE0),
        PoolGuard(kind=1, target=V2_POOL, which=1, lo=RESERVE1, hi=RESERVE1),
    ]

    # 5. V4 failing guards
    guards_v4_fail = [
        PoolGuard(kind=3, target=POOL_MANAGER, pool_id=v4_pool_id, lo=SQRT_P + 100, hi=SQRT_P + 1000, which=0),
        PoolGuard(kind=1, target=V2_POOL, which=0, lo=RESERVE0, hi=RESERVE0),
        PoolGuard(kind=1, target=V2_POOL, which=1, lo=RESERVE1, hi=RESERVE1),
    ]

    return {
        "guarded_calldata_pass.hex": encode_execute_arb_guarded(plan_v3_v2, guards_pass),
        "guarded_calldata_fail.hex": encode_execute_arb_guarded(plan_v3_v2, guards_fail_first),
        "guarded_calldata_fail_second.hex": encode_execute_arb_guarded(plan_v3_v2, guards_fail_second),
        "guarded_calldata_v4_pass.hex": encode_execute_arb_guarded(plan_v4_v2, guards_v4_pass),
        "guarded_calldata_v4_fail.hex": encode_execute_arb_guarded(plan_v4_v2, guards_v4_fail),
    }


def write_fixtures() -> None:
    fixtures = generate_all_fixtures()
    for filename, calldata in fixtures.items():
        (FIXTURES_DIR / filename).write_text(calldata + "\n")
        print(f"Generated {FIXTURES_DIR / filename}")


if __name__ == "__main__":
    write_fixtures()
