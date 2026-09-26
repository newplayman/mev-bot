"""tools/shadow/amm_math -- R16-LOCALQUOTE exact integer AMM math, ported
byte-for-byte from the Solidity source of Uniswap V3 core's TickMath.sol /
SqrtPriceMath.sol / SwapMath.sol (the same libraries Uniswap V3 and V4 pools
themselves execute on-chain), plus a thin V2 wrapper.

Nothing in this package performs network I/O; every function is pure integer
arithmetic, so it is fully covered by zero-network unit tests
(tools/test_shadow_amm_math.py) against the official Uniswap test vectors.

get_sqrt_ratio_at_tick / get_amount0_delta / get_amount1_delta /
get_next_sqrt_price_from_input / compute_swap_step were verified working in
tools/wp3_precision_quotes.py (Audit 10 Phase 3 T4) prior to this task; this
package restates them as importable, independently-tested functions (that
module keeps them as inline helpers, not an importable library) and adds the
one primitive it did not need: get_tick_at_sqrt_ratio.
"""
from tools.shadow.amm_math.tickmath import (  # noqa: F401
    MAX_SQRT_RATIO,
    MAX_TICK,
    MIN_SQRT_RATIO,
    MIN_TICK,
    Q96,
    get_sqrt_ratio_at_tick,
    get_tick_at_sqrt_ratio,
)
from tools.shadow.amm_math.swapmath import (  # noqa: F401
    compute_swap_step,
    get_amount0_delta,
    get_amount1_delta,
    get_next_sqrt_price_from_input,
)
from tools.shadow.amm_math.v2_math import (  # noqa: F401
    V2FeeResolution,
    get_v2_amount_out,
    resolve_v2_fee,
)
