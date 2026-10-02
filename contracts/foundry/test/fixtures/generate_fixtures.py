"""Generate guarded calldata fixtures for Foundry E2E tests."""
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[4]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools.live.arbplan import ArbPlan, LegSpec, PoolGuard, encode_execute_arb_guarded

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

leg_a = LegSpec(kind="v3", pool=V3_POOL).encode()
leg_b = LegSpec(kind="v2", pool=V2_POOL, fee_bps=30).encode()

plan = ArbPlan(
    leg_a=leg_a,
    leg_b=leg_b,
    token_quote=Q,
    token_base=B,
    direction=1,
    amount_in=10 * 10**18,
    min_profit=0,
    deadline=100_000_000_000,
    max_block_number=100_000_000_000,
)

# 1. Passing guards: exact matches
guards_pass = [
    PoolGuard(kind=2, target=V3_POOL, lo=SQRT_P, hi=SQRT_P),
    PoolGuard(kind=1, target=V2_POOL, which=0, lo=RESERVE0, hi=RESERVE0),
    PoolGuard(kind=1, target=V2_POOL, which=1, lo=RESERVE1, hi=RESERVE1),
]

calldata_pass = encode_execute_arb_guarded(plan, guards_pass)
(FIXTURES_DIR / "guarded_calldata_pass.hex").write_text(calldata_pass + "\n")

# 2. Failing guards: lo > observed (so guard fails)
guards_fail = [
    PoolGuard(kind=2, target=V3_POOL, lo=SQRT_P + 100, hi=SQRT_P + 1000),
    PoolGuard(kind=1, target=V2_POOL, which=0, lo=RESERVE0, hi=RESERVE0),
    PoolGuard(kind=1, target=V2_POOL, which=1, lo=RESERVE1, hi=RESERVE1),
]

calldata_fail = encode_execute_arb_guarded(plan, guards_fail)
(FIXTURES_DIR / "guarded_calldata_fail.hex").write_text(calldata_fail + "\n")

print(f"Generated {FIXTURES_DIR / 'guarded_calldata_pass.hex'}")
print(f"Generated {FIXTURES_DIR / 'guarded_calldata_fail.hex'}")
