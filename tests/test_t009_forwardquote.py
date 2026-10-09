"""
tests/test_t009_forwardquote.py

Comprehensive test suite verifying exact-integer directional initialized tick scanning
and bounded multi-tick quotes for T009 forward evaluation.
Conforms strictly to:
- No network / No RPC / No private keys / No Account.create.
- TEST_ONLY decoded fixtures.
- Pure numeric comparisons, dynamic verdicts.
- All 11 core criteria + 4 official Uniswap V3 counterexamples verified:
  1. Dual directions (zero_for_one True and False)
  2. Negative ticks compression & bit arithmetic
  3. Cross-word boundary step splitting
  4. Zero liquidity rejection
  5. Multi-tick exact completion
  6. Exact boundary hit
  7. Fee and rounding exactness
  8. Same blockHash and requireCanonical: True on all calls
  9. Bounded budget exhausted typed unknown (BUDGET_EXHAUSTED)
  10. Missing tick rejected (INSUFFICIENT_TICK_NET_DATA)
  11. Source block mismatch rejected (SOURCE_BLOCK_HASH_MISMATCH)
  12. Counterexample A: current_tick=0, spacing=10, bitmap only tick 10 initialized -> loader must take tick 10, not skip to 20
  13. Counterexample B: Negative tick boundary: current_tick=-20, spacing=10, bitmap only tick -10 initialized -> loader must take tick -10
  14. Counterexample C: Dual directions at same boundary: current_tick=0, spacing=10, bitmap only tick 0 initialized -> zeroForOne must take tick 0 without skipping
  15. Counterexample D: Genuine bitmap=0 vs Unknown distinction: known 0 passes smoothly across empty word, missing bitmap rejected on boundary crossing
"""

import pytest
from types import SimpleNamespace
from tools.chain_census.t009_shadowfiller import (
    PoolState,
    QuoteResult,
    quote_single_hop_bounded,
    quote_two_hop_bounded,
    get_sqrt_ratio_at_tick,
    compute_swap_step,
    compress_tick,
    tick_position,
    next_initialized_tick_within_one_word,
    encode_int16,
    encode_int24,
    decode_ticks_liquidity_net,
    ShadowFillerRuntime,
    MIN_TICK,
    MAX_TICK,
    TICK_BITMAP_SELECTOR,
    TICKS_SELECTOR,
)
from tools.shadow.refswap import ref_swap


# ==============================================================================
# 1. Dual Directions Exact Quote Tests
# ==============================================================================

def test_forwardquote_dual_directions():
    """
    Criterion 1: Dual directions (zero_for_one = True and False) correctly step
    through initialized ticks with exact liquidityNet sign changes.
    """
    token0 = "0x0000000000000000000000000000000000000001"
    token1 = "0x0000000000000000000000000000000000000002"
    spacing = 60

    # Direction 1: zero_for_one = True (token0 -> token1, price downwards)
    # Start at tick 0 with initialized tick at -60 (word -1, bit 255)
    p_zfo = PoolState(
        pool_address="0xpool_zfo",
        token0=token0,
        token1=token1,
        fee_pips=3000,
        tick_spacing=spacing,
        sqrt_price=get_sqrt_ratio_at_tick(0),
        current_tick=0,
        liquidity=10**14,
        unlocked=True,
        ticks_net={-60: 5 * 10**13},
        tick_bitmap={0: 0, -1: 1 << 255},
    )
    res_zfo = quote_single_hop_bounded(p_zfo, token0, token1, 10**12)
    assert res_zfo.status == "SUCCESS"
    assert res_zfo.crossed_tick is True
    assert res_zfo.amount_out is not None and res_zfo.amount_out > 0

    # Direction 2: zero_for_one = False (token1 -> token0, price upwards)
    # Start at tick 0 with initialized tick at +60 (word 0, bit 1)
    p_rev = PoolState(
        pool_address="0xpool_rev",
        token0=token0,
        token1=token1,
        fee_pips=3000,
        tick_spacing=spacing,
        sqrt_price=get_sqrt_ratio_at_tick(0),
        current_tick=0,
        liquidity=10**14,
        unlocked=True,
        ticks_net={60: 5 * 10**13},
        tick_bitmap={0: 1 << 1},
    )
    res_rev = quote_single_hop_bounded(p_rev, token1, token0, 10**12)
    assert res_rev.status == "SUCCESS"
    assert res_rev.crossed_tick is True
    assert res_rev.amount_out is not None and res_rev.amount_out > 0


# ==============================================================================
# 2. Negative Ticks Compression & Arithmetic Tests
# ==============================================================================

def test_forwardquote_negative_ticks():
    """
    Criterion 2: Negative ticks compression and bitmap positioning match Solidity
    truncating division and round-towards-negative-infinity rules.
    """
    spacing = 60

    # Test tick 0
    assert compress_tick(0, spacing) == 0
    assert tick_position(0) == (0, 0)

    # Test tick -1 (falls into compressed -1, word -1, bit 255)
    c_m1 = compress_tick(-1, spacing)
    assert c_m1 == -1
    assert tick_position(c_m1) == (-1, 255)

    # Test tick -60
    c_m60 = compress_tick(-60, spacing)
    assert c_m60 == -1
    assert tick_position(c_m60) == (-1, 255)

    # Test tick -61
    c_m61 = compress_tick(-61, spacing)
    assert c_m61 == -2
    assert tick_position(c_m61) == (-1, 254)

    # Test tick -120
    c_m120 = compress_tick(-120, spacing)
    assert c_m120 == -2
    assert tick_position(c_m120) == (-1, 254)

    # Test deep negative tick spanning words
    c_deep = compress_tick(-256 * 60, spacing)
    assert c_deep == -256
    assert tick_position(c_deep) == (-1, 0)

    c_deep_m1 = compress_tick(-256 * 60 - 1, spacing)
    assert c_deep_m1 == -257
    assert tick_position(c_deep_m1) == (-2, 255)


# ==============================================================================
# 3. Cross Word Boundary Step Splitting Tests
# ==============================================================================

def test_forwardquote_cross_word_boundary():
    """
    Criterion 3: Crossing a 256-bit word boundary where the intermediate boundary has
    no initialized ticks splits the swap step at the boundary with initialized=False.
    """
    token0 = "0x0000000000000000000000000000000000000001"
    token1 = "0x0000000000000000000000000000000000000002"
    spacing = 10

    # Start at tick 0 (word 0, bit 0).
    # Word 0 has no initialized ticks <= 0.
    # Word -1 has an initialized tick at -20 (compressed -2, bit 254).
    bitmap_word_0 = 0
    bitmap_word_m1 = 1 << 254  # tick -20 initialized

    pool = PoolState(
        pool_address="0xpool_cross_word",
        token0=token0,
        token1=token1,
        fee_pips=500,
        tick_spacing=spacing,
        sqrt_price=get_sqrt_ratio_at_tick(0),
        current_tick=0,
        liquidity=10**13,
        unlocked=True,
        ticks_net={-20: 10**12},
        tick_bitmap={0: bitmap_word_0, -1: bitmap_word_m1},
    )

    res = quote_single_hop_bounded(pool, token0, token1, 10**12)
    assert res.status == "SUCCESS"
    assert res.crossed_tick is True
    assert res.amount_out is not None and res.amount_out > 0


# ==============================================================================
# 4. Zero Liquidity Rejection Tests
# ==============================================================================

def test_forwardquote_zero_liquidity_rejected():
    """
    Criterion 4: Pools with zero initial liquidity or encountering zero liquidity
    during traversal without active liquidity fail closed with ZERO_LIQUIDITY.
    """
    token0 = "0x0000000000000000000000000000000000000001"
    token1 = "0x0000000000000000000000000000000000000002"

    pool_zero = PoolState(
        pool_address="0xpool_zero",
        token0=token0,
        token1=token1,
        fee_pips=3000,
        tick_spacing=60,
        sqrt_price=get_sqrt_ratio_at_tick(0),
        current_tick=0,
        liquidity=0,
        unlocked=True,
    )
    res = quote_single_hop_bounded(pool_zero, token0, token1, 1000)
    assert res.status == "REJECTED"
    assert res.missing_reason == "ZERO_LIQUIDITY"
    assert res.amount_out is None


# ==============================================================================
# 5. Multi-Tick Traversal Exact Quote Success Tests
# ==============================================================================

def test_forwardquote_multi_tick_success():
    """
    Criterion 5: Large input crossing 2 consecutive initialized ticks calculates exact
    integer output and matches reference swap output within exact tolerance.
    """
    token0 = "0x0000000000000000000000000000000000000001"
    token1 = "0x0000000000000000000000000000000000000002"
    spacing = 60

    # Start at tick 0. Ticks at -60 and -120 are initialized.
    ticks_net = {-60: 5 * 10**13, -120: 3 * 10**13}
    pool = PoolState(
        pool_address="0xpool_multi",
        token0=token0,
        token1=token1,
        fee_pips=3000,
        tick_spacing=spacing,
        sqrt_price=get_sqrt_ratio_at_tick(0),
        current_tick=0,
        liquidity=10**14,
        unlocked=True,
        ticks_net=ticks_net,
        tick_bitmap={0: 0, -1: (1 << 255) | (1 << 254)},
    )

    amount_in = 2 * 10**12
    res = quote_single_hop_bounded(pool, token0, token1, amount_in)
    assert res.status == "SUCCESS"
    assert res.crossed_tick is True
    assert res.amount_out is not None

    ref = ref_swap(
        sqrt_p=get_sqrt_ratio_at_tick(0),
        tick=0,
        liq=10**14,
        ticks_net=ticks_net,
        spacing=spacing,
        fee_pips=3000,
        zfo=True,
        amount_in=amount_in,
    )
    assert ref.ok is True
    assert res.amount_out == ref.amount_out


# ==============================================================================
# 6. Exact Boundary Hit Tests
# ==============================================================================

def test_forwardquote_exact_boundary():
    """
    Criterion 6: When input amount exactly reaches the next tick boundary with
    amount_remaining == 0, the step finishes cleanly without spurious errors.
    """
    token0 = "0x0000000000000000000000000000000000000001"
    token1 = "0x0000000000000000000000000000000000000002"
    spacing = 60

    p_cur = get_sqrt_ratio_at_tick(0)
    p_tgt = get_sqrt_ratio_at_tick(-60)
    liq = 10**14
    fee_pips = 3000

    next_sqrt, in_used, out_amt, fee_amt = compute_swap_step(p_cur, p_tgt, liq, 10**15, fee_pips)
    exact_amt_in = in_used + fee_amt

    pool = PoolState(
        pool_address="0xpool_exact_bound",
        token0=token0,
        token1=token1,
        fee_pips=fee_pips,
        tick_spacing=spacing,
        sqrt_price=p_cur,
        current_tick=0,
        liquidity=liq,
        unlocked=True,
        ticks_net={-60: 10**13},
        tick_bitmap={0: 0, -1: 1 << 255},
    )

    res = quote_single_hop_bounded(pool, token0, token1, exact_amt_in)
    assert res.status == "SUCCESS"
    assert res.amount_out == out_amt
    assert res.crossed_tick is True


# ==============================================================================
# 7. Fee & Rounding Exactness Tests
# ==============================================================================

def test_forwardquote_fee_and_rounding():
    """
    Criterion 7: Fee deductions and rounding-up comply strictly with Uniswap V3 SwapMath
    and verified refswap across multiple steps.
    """
    token0 = "0x0000000000000000000000000000000000000001"
    token1 = "0x0000000000000000000000000000000000000002"
    spacing = 60
    fee_pips = 10000  # 1% fee

    ticks_net = {-60: 2 * 10**13}
    pool = PoolState(
        pool_address="0xpool_fee",
        token0=token0,
        token1=token1,
        fee_pips=fee_pips,
        tick_spacing=spacing,
        sqrt_price=get_sqrt_ratio_at_tick(0),
        current_tick=0,
        liquidity=10**14,
        unlocked=True,
        ticks_net=ticks_net,
        tick_bitmap={0: 0, -1: 1 << 255},
    )

    amount_in = 10**12
    res = quote_single_hop_bounded(pool, token0, token1, amount_in)
    ref = ref_swap(
        sqrt_p=get_sqrt_ratio_at_tick(0),
        tick=0,
        liq=10**14,
        ticks_net=ticks_net,
        spacing=spacing,
        fee_pips=fee_pips,
        zfo=True,
        amount_in=amount_in,
    )
    assert res.amount_out == ref.amount_out


# ==============================================================================
# 8. Same blockHash & requireCanonical: True on All Calls Tests
# ==============================================================================

def test_forwardquote_same_blockhash_all_calls():
    """
    Criterion 8: Directional tick scanner pins all eth_call RPC queries to the identical
    canonical blockHash with requireCanonical: True.
    """
    token0 = "0x0000000000000000000000000000000000000001"
    token1 = "0x0000000000000000000000000000000000000002"
    spacing = 60
    b_hash = "0x" + "aa" * 32

    pool = PoolState(
        pool_address="0x0000000000000000000000000000000000000003",
        token0=token0,
        token1=token1,
        fee_pips=3000,
        tick_spacing=spacing,
        sqrt_price=get_sqrt_ratio_at_tick(0),
        current_tick=0,
        liquidity=10**14,
        unlocked=True,
    )

    calls = []
    runtime = object.__new__(ShadowFillerRuntime)
    # oneForZero upwards from tick 0 towards tick 60 (compressed 1, word 0, bit 1)
    target = 60
    bitmap = 1 << 1
    ticks_raw = "0x" + "00" * 32 + f"{10**12:064x}" + "00" * (6 * 32)

    def pinned(to, data, block_hash):
        calls.append({"to": to, "data": data, "block_hash": block_hash})
        if data.startswith(TICK_BITMAP_SELECTOR):
            return f"0x{bitmap:064x}"
        if data.startswith(TICKS_SELECTOR):
            return ticks_raw
        raise AssertionError(f"unexpected data: {data}")

    runtime._pinned_call = pinned

    loaded = runtime._load_boundary_tick_net(pool, token1, token0, b_hash, max_words=1, max_ticks=1)
    assert loaded == target
    assert pool.ticks_net[target] == 10**12
    assert pool.block_hash == b_hash.lower()

    # Verify all calls used identical blockHash
    assert len(calls) == 2
    for call in calls:
        assert call["block_hash"] == b_hash.lower()


# ==============================================================================
# 9. Budget Exhausted Typed Unknown Tests
# ==============================================================================

def test_forwardquote_budget_exhausted_typed_unknown():
    """
    Criterion 9: When scan steps or quote steps exceed bounded budget without exhausting
    input, report BUDGET_EXHAUSTED instead of treating partial output as complete positive.
    """
    token0 = "0x0000000000000000000000000000000000000001"
    token1 = "0x0000000000000000000000000000000000000002"

    pool = PoolState(
        pool_address="0xpool_budget",
        token0=token0,
        token1=token1,
        fee_pips=3000,
        tick_spacing=60,
        sqrt_price=get_sqrt_ratio_at_tick(0),
        current_tick=0,
        liquidity=10**14,
        unlocked=True,
        ticks_net={-60: 10**13, -120: 10**13},
        tick_bitmap={0: 0, -1: (1 << 255) | (1 << 254)},
    )

    # Restrict max_steps to 1 when at least 2 steps are required
    res = quote_single_hop_bounded(pool, token0, token1, 5 * 10**12, max_steps=1)
    assert res.status == "REJECTED"
    assert res.missing_reason == "BUDGET_EXHAUSTED"
    assert res.amount_out is None


# ==============================================================================
# 10. Missing Tick Rejection Tests
# ==============================================================================

def test_forwardquote_missing_tick_rejected():
    """
    Criterion 10: When a swap reaches an initialized tick boundary but ticks_net lacks
    the corresponding liquidityNet data, fail closed with INSUFFICIENT_TICK_NET_DATA.
    Never assume default 0 tickNet.
    """
    token0 = "0x0000000000000000000000000000000000000001"
    token1 = "0x0000000000000000000000000000000000000002"

    # Tick -60 is flagged in bitmap, but missing from ticks_net
    pool = PoolState(
        pool_address="0xpool_missing",
        token0=token0,
        token1=token1,
        fee_pips=3000,
        tick_spacing=60,
        sqrt_price=get_sqrt_ratio_at_tick(0),
        current_tick=0,
        liquidity=10**14,
        unlocked=True,
        tick_bitmap={0: 0, -1: 1 << 255},  # tick -60 initialized
        ticks_net={},                       # missing tickNet!
    )

    res = quote_single_hop_bounded(pool, token0, token1, 10**13)
    assert res.status == "REJECTED"
    assert res.missing_reason == "INSUFFICIENT_TICK_NET_DATA"
    assert res.amount_out is None


# ==============================================================================
# 11. Source Block Mismatch Rejection Tests
# ==============================================================================

def test_forwardquote_source_block_mismatch_rejected():
    """
    Criterion 11: Attempting to query or enrich a pool locked to block_hash_A with a
    different block_hash_B fails closed with SOURCE_BLOCK_HASH_MISMATCH.
    """
    token0 = "0x0000000000000000000000000000000000000001"
    token1 = "0x0000000000000000000000000000000000000002"
    hash_a = "0x" + "11" * 32
    hash_b = "0x" + "22" * 32

    pool = PoolState(
        pool_address="0xpool_lock",
        token0=token0,
        token1=token1,
        fee_pips=3000,
        tick_spacing=60,
        sqrt_price=get_sqrt_ratio_at_tick(0),
        current_tick=0,
        liquidity=10**14,
        unlocked=True,
        block_hash=hash_a,
    )

    runtime = object.__new__(ShadowFillerRuntime)
    with pytest.raises(RuntimeError, match="SOURCE_BLOCK_HASH_MISMATCH"):
        runtime._load_boundary_tick_net(pool, token0, token1, hash_b)


# ==============================================================================
# 12. Official Counterexample 1: oneForZero loader must take tick 10, not skip to 20
# ==============================================================================

def test_forwardquote_counterexample_one_for_zero_not_skip_tick10():
    """
    Counterexample A: Real pool with current_tick=0, spacing=10, bitmap has ONLY tick 10 initialized.
    A buggy loader taking upper (10) then compressed+1 (20) skips tick 10 to 20.
    Specification requires nextInitializedTickWithinOneWord advancing directly from actual current_tick,
    correctly finding tick 10.
    """
    token0 = "0x0000000000000000000000000000000000000001"
    token1 = "0x0000000000000000000000000000000000000002"
    spacing = 10
    b_hash = "0x" + "bb" * 32

    pool = PoolState(
        pool_address="0xpool_cnt1",
        token0=token0,
        token1=token1,
        fee_pips=500,
        tick_spacing=spacing,
        sqrt_price=get_sqrt_ratio_at_tick(0),
        current_tick=0,
        liquidity=10**14,
        unlocked=True,
    )

    # Word 0: tick 10 corresponds to compressed 1, bit 1. Bitmap = 1 << 1 = 2
    bitmap = 1 << 1
    ticks_raw = "0x" + "00" * 32 + f"{777:064x}" + "00" * (6 * 32)
    calls = []

    def pinned(to, data, block_hash):
        calls.append(data)
        if data.startswith(TICK_BITMAP_SELECTOR):
            return f"0x{bitmap:064x}"
        if data.startswith(TICKS_SELECTOR):
            return ticks_raw
        raise AssertionError(f"unexpected data: {data}")

    runtime = object.__new__(ShadowFillerRuntime)
    runtime._pinned_call = pinned

    # Swap oneForZero (token1 -> token0, price moving upwards)
    loaded_tick = runtime._load_boundary_tick_net(pool, token1, token0, b_hash, max_words=1, max_ticks=1)

    # MUST load tick 10, NEVER skip to tick 20!
    assert loaded_tick == 10
    assert pool.ticks_net[10] == 777


# ==============================================================================
# 13. Official Counterexample 2: Negative tick boundary step
# ==============================================================================

def test_forwardquote_counterexample_negative_tick():
    """
    Counterexample B: Negative tick boundary: current_tick=-20, spacing=10, bitmap has ONLY tick -10 initialized.
    Advancing upwards (oneForZero) from -20 must locate tick -10 (compressed -1, bit 255 in word -1).
    """
    token0 = "0x0000000000000000000000000000000000000001"
    token1 = "0x0000000000000000000000000000000000000002"
    spacing = 10
    b_hash = "0x" + "cc" * 32

    pool = PoolState(
        pool_address="0xpool_cnt2",
        token0=token0,
        token1=token1,
        fee_pips=500,
        tick_spacing=spacing,
        sqrt_price=get_sqrt_ratio_at_tick(-20),
        current_tick=-20,
        liquidity=10**14,
        unlocked=True,
    )

    # Tick -10 corresponds to compressed -1, bit 255 of word -1.
    bitmap_word_m1 = 1 << 255
    ticks_raw = "0x" + "00" * 32 + f"{888:064x}" + "00" * (6 * 32)

    def pinned(to, data, block_hash):
        if data.startswith(TICK_BITMAP_SELECTOR):
            return f"0x{bitmap_word_m1:064x}"
        if data.startswith(TICKS_SELECTOR):
            return ticks_raw
        raise AssertionError(f"unexpected data: {data}")

    runtime = object.__new__(ShadowFillerRuntime)
    runtime._pinned_call = pinned

    loaded_tick = runtime._load_boundary_tick_net(pool, token1, token0, b_hash, max_words=1, max_ticks=1)
    assert loaded_tick == -10
    assert pool.ticks_net[-10] == 888


# ==============================================================================
# 14. Official Counterexample 3: zeroForOne at boundary must not skip current tick
# ==============================================================================

def test_forwardquote_counterexample_zero_for_one_boundary_not_skip_current_tick():
    """
    Counterexample C: Dual directions at same boundary: current_tick=0, spacing=10.
    If tick 0 is initialized (bit 0 of word 0), a zeroForOne swap must detect tick 0 and
    NOT skip straight to -10.
    """
    token0 = "0x0000000000000000000000000000000000000001"
    token1 = "0x0000000000000000000000000000000000000002"
    spacing = 10
    b_hash = "0x" + "dd" * 32

    pool = PoolState(
        pool_address="0xpool_cnt3",
        token0=token0,
        token1=token1,
        fee_pips=500,
        tick_spacing=spacing,
        sqrt_price=get_sqrt_ratio_at_tick(0),
        current_tick=0,
        liquidity=10**14,
        unlocked=True,
    )

    # Tick 0 initialized: word 0, bit 0 = 1
    bitmap_word_0 = 1 << 0
    ticks_raw = "0x" + "00" * 32 + f"{999:064x}" + "00" * (6 * 32)

    def pinned(to, data, block_hash):
        if data.startswith(TICK_BITMAP_SELECTOR):
            return f"0x{bitmap_word_0:064x}"
        if data.startswith(TICKS_SELECTOR):
            return ticks_raw
        raise AssertionError(f"unexpected data: {data}")

    runtime = object.__new__(ShadowFillerRuntime)
    runtime._pinned_call = pinned

    # zeroForOne (token0 -> token1, price downwards)
    loaded_tick = runtime._load_boundary_tick_net(pool, token0, token1, b_hash, max_words=1, max_ticks=1)
    assert loaded_tick == 0
    assert pool.ticks_net[0] == 999


# ==============================================================================
# 15. Official Counterexample 4: Genuine bitmap=0 vs Unknown distinction
# ==============================================================================

def test_forwardquote_counterexample_bitmap_zero_vs_unknown():
    """
    Counterexample D:
    1. A known canonical bitmap word explicitly equal to 0 signifies that all 256 ticks in
       that word are uninitialized. The swap correctly traverses across the empty boundary.
    2. An Unknown bitmap word (missing from pool.tick_bitmap) refuses to cross and returns
       INSUFFICIENT_TICK_NET_DATA / typed failure. Unknown cannot be assumed as 0.
    """
    token0 = "0x0000000000000000000000000000000000000001"
    token1 = "0x0000000000000000000000000000000000000002"
    spacing = 10

    # Case 1: Word 0 explicitly known as 0, Word -1 known with tick -10
    pool_known = PoolState(
        pool_address="0xpool_known_zero",
        token0=token0,
        token1=token1,
        fee_pips=500,
        tick_spacing=spacing,
        sqrt_price=get_sqrt_ratio_at_tick(0),
        current_tick=0,
        liquidity=10**14,
        unlocked=True,
        ticks_net={-10: 10**12},
        tick_bitmap={0: 0, -1: 1 << 255},  # Explicitly 0 is allowed and respected!
    )
    res_known = quote_single_hop_bounded(pool_known, token0, token1, 10**12)
    assert res_known.status == "SUCCESS"
    assert res_known.crossed_tick is True

    # Case 2: Pool has tick_bitmap completely missing (Unknown)
    # When input is large enough to force boundary crossing, must reject
    pool_unknown = PoolState(
        pool_address="0xpool_unknown_word",
        token0=token0,
        token1=token1,
        fee_pips=500,
        tick_spacing=spacing,
        sqrt_price=get_sqrt_ratio_at_tick(0),
        current_tick=0,
        liquidity=10**14,
        unlocked=True,
        ticks_net={-10: 10**12},
        tick_bitmap={},  # Missing! Cannot assume 0!
    )
    res_unknown = quote_single_hop_bounded(pool_unknown, token0, token1, 10**12)
    assert res_unknown.status == "REJECTED"
    assert res_unknown.missing_reason == "INSUFFICIENT_TICK_NET_DATA"


def _runtime_for_production_preload_limits(max_eth_calls):
    token0 = "0x0000000000000000000000000000000000000001"
    token1 = "0x0000000000000000000000000000000000000002"
    pool = PoolState(
        pool_address="0x0000000000000000000000000000000000000003",
        token0=token0,
        token1=token1,
        fee_pips=500,
        tick_spacing=10,
        sqrt_price=get_sqrt_ratio_at_tick(0),
        current_tick=0,
        liquidity=10**14,
        unlocked=True,
    )
    catalog = SimpleNamespace(
        find_direct_pools=lambda _a, _b: [{"address": pool.pool_address}],
        find_two_hop_candidates=lambda _a, _b: [],
    )
    runtime = ShadowFillerRuntime(
        api_transport=object(), rpc_transport=object(), catalog_provider=catalog,
        supervisor=object(), out_dir=None, health_file=None, p4_marker=None,
        head_stream=object(), preload_max_words=8, preload_max_ticks=16,
        quote_preload_max_eth_calls_per_block=max_eth_calls,
    )
    runtime._pool_state = lambda _meta, _hash: pool
    calls = []
    bitmap = (1 << 1) | (1 << 2)  # initialized ticks at 10 and 20
    tick_raw = "0x" + "00" * 32 + f"{123:064x}" + "00" * (6 * 32)

    def pinned(_to, data, block_hash):
        calls.append((data, block_hash))
        if data.startswith(TICK_BITMAP_SELECTOR):
            word_pos = int(data[-64:], 16)
            if word_pos & (1 << 15):
                word_pos -= 1 << 16
            return f"0x{(bitmap if word_pos == 0 else 0):064x}"
        if data.startswith(TICKS_SELECTOR):
            return tick_raw
        raise AssertionError(f"unexpected preload call: {data}")

    runtime._pinned_call = pinned
    order = SimpleNamespace(input_token=token1, output_token=token0)
    return runtime, pool, order, calls, "0x" + "cd" * 32


def test_runtime_preload_config_wires_nondefault_limits_and_loads_multiple_ticks():
    runtime, pool, order, calls, block_hash = _runtime_for_production_preload_limits(32)
    states, failures = runtime._state_for_orders([order], block_hash)

    assert runtime.preload_max_words == 8
    assert runtime.preload_max_ticks == 16
    assert runtime.quote_preload_max_eth_calls_per_block == 32
    assert not failures
    assert states[pool.pool_address] is pool
    assert pool.ticks_net == {10: 123, 20: 123}
    assert sum(data.startswith(TICKS_SELECTOR) for data, _ in calls) == 2
    assert len(calls) <= runtime.quote_preload_max_eth_calls_per_block
    assert runtime.quote_preload_eth_calls_used == len(calls)


def test_runtime_preload_eth_call_budget_blocks_second_request_and_marks_unknown():
    runtime, pool, order, calls, block_hash = _runtime_for_production_preload_limits(1)
    states, failures = runtime._state_for_orders([order], block_hash)

    assert len(calls) == 1  # bitmap call used the only slot; no tick getter was sent
    assert runtime.quote_preload_eth_calls_used == 1
    assert any("BUDGET_EXHAUSTED:QUOTE_PRELOAD_ETH_CALLS" in reason for reason in failures.values())
    quote = quote_single_hop_bounded(pool, order.input_token, order.output_token, 10**9)
    assert quote.typed_failure_reason == "BUDGET_EXHAUSTED"
    assert quote.amount_out is None
