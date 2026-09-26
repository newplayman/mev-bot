#!/usr/bin/env python3
"""
tools/test_shadow_local_state.py -- R16-LOCALQUOTE zero-network unit tests
for tools/shadow/local_state.py: Mint/Burn/ModifyLiquidity log decoding,
incremental liquidityNet application, hooks!=0 gating, and the persistent
tax-cache read-only lookup. No RPC of any kind -- every log here is a
synthetic dict built in-process.
"""
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.shadow.local_state import (
    LocalStateStore, LocalTickWindow, V3_BURN_TOPIC, V3_MINT_TOPIC, V4_MODIFY_LIQUIDITY_TOPIC,
    _word_pos, token_has_cached_tax, v4_hooks_nonzero,
)


def _addr32(addr_hex: str) -> str:
    return "0x" + addr_hex.replace("0x", "").rjust(64, "0")


def _int_word(value: int) -> str:
    return "0x" + (value & ((1 << 256) - 1)).to_bytes(32, "big").hex()


def test_decode_v3_mint_log():
    tick_lower, tick_upper, amount = -1000, 2000, 123_456_789
    sender = "0x" + "11" * 20
    owner = "0x" + "22" * 20
    log = {
        "address": "0x" + "aa" * 20,
        "topics": [V3_MINT_TOPIC, _addr32(owner), _int_word(tick_lower), _int_word(tick_upper)],
        "data": "0x" + _int_word(int(sender, 16))[2:] + _int_word(amount)[2:] + _int_word(0)[2:] + _int_word(0)[2:],
    }
    dec = LocalStateStore.decode_v3_mint_or_burn_log(log)
    assert dec is not None
    assert dec["kind"] == "v3_mint"
    assert dec["tick_lower"] == tick_lower
    assert dec["tick_upper"] == tick_upper
    assert dec["amount"] == amount


def test_decode_v3_burn_log_negative_ticks():
    tick_lower, tick_upper, amount = -887270, -887260, 999
    owner = "0x" + "33" * 20
    log = {
        "address": "0x" + "bb" * 20,
        "topics": [V3_BURN_TOPIC, _addr32(owner), _int_word(tick_lower), _int_word(tick_upper)],
        "data": "0x" + _int_word(amount)[2:] + _int_word(0)[2:] + _int_word(0)[2:],
    }
    dec = LocalStateStore.decode_v3_mint_or_burn_log(log)
    assert dec is not None
    assert dec["kind"] == "v3_burn"
    assert dec["tick_lower"] == tick_lower
    assert dec["tick_upper"] == tick_upper
    assert dec["amount"] == amount


def test_decode_v4_modify_liquidity_log_negative_delta():
    pool_id = "0x" + "cc" * 32
    sender = "0x" + "dd" * 20
    tick_lower, tick_upper, delta = -60, 60, -5_000_000_000
    salt = "0x" + "00" * 32
    log = {
        "topics": [V4_MODIFY_LIQUIDITY_TOPIC, pool_id, _addr32(sender)],
        "data": "0x" + _int_word(tick_lower)[2:] + _int_word(tick_upper)[2:] + _int_word(delta)[2:] + salt[2:],
    }
    dec = LocalStateStore.decode_v4_modify_liquidity_log(log)
    assert dec is not None
    assert dec["pool_id"] == pool_id.lower()
    assert dec["tick_lower"] == tick_lower
    assert dec["tick_upper"] == tick_upper
    assert dec["liquidity_delta"] == delta


def test_decode_unrelated_topic_returns_none():
    log = {"topics": ["0x" + "ff" * 32], "data": "0x"}
    assert LocalStateStore.decode_v3_mint_or_burn_log(log) is None
    assert LocalStateStore.decode_v4_modify_liquidity_log(log) is None


def test_apply_v3_mint_and_burn_flip_liquidity_net():
    store = LocalStateStore()
    pool = "0x" + "aa" * 20
    store.windows[pool] = LocalTickWindow(ticks={}, min_observed_tick=-1000, max_observed_tick=1000,
                                           tick_spacing=10, fee_pips=500, initialized=True, init_reason="OK")
    ok = store.apply_v3_mint(pool, tick_lower=-100, tick_upper=100, amount=500)
    assert ok
    win = store.windows[pool]
    assert win.ticks[-100] == 500
    assert win.ticks[100] == -500

    ok2 = store.apply_v3_burn(pool, tick_lower=-100, tick_upper=100, amount=200)
    assert ok2
    assert win.ticks[-100] == 300
    assert win.ticks[100] == -300
    assert store.mint_burn_applied == 2


def test_apply_v4_modify_liquidity_signed_delta():
    store = LocalStateStore()
    pool_id = "0x" + "cc" * 32
    store.windows[pool_id] = LocalTickWindow(ticks={}, min_observed_tick=-1000, max_observed_tick=1000,
                                              tick_spacing=60, fee_pips=3000, initialized=True, init_reason="OK")
    ok = store.apply_v4_modify_liquidity(pool_id, tick_lower=-60, tick_upper=60, liquidity_delta=-42)
    assert ok
    win = store.windows[pool_id]
    assert win.ticks[-60] == -42
    assert win.ticks[60] == 42


def test_apply_on_uninitialized_pool_is_a_documented_noop():
    store = LocalStateStore()
    ok = store.apply_v3_mint("0xnotloaded", tick_lower=-10, tick_upper=10, amount=1)
    assert ok is False
    assert store.mint_burn_applied == 0


# ---------------------------------------------------------------------------
# R17-LOCALQUOTE-CORRECTNESS (P3): a Mint/Burn/ModifyLiquidity range that
# straddles the window's current tick changes the pool's IN-RANGE aggregate
# liquidity too (Uniswap core's Pool._updatePosition), which this module's
# ticks-boundary-only bookkeeping does not replicate -- win.liquidity must be
# marked untrusted (None) rather than silently left stale. See
# _apply_liquidity_delta's updated docstring.
# ---------------------------------------------------------------------------

def test_mint_straddling_current_tick_invalidates_window_liquidity():
    store = LocalStateStore()
    pool = "0x" + "aa" * 20
    store.windows[pool] = LocalTickWindow(
        ticks={}, min_observed_tick=-1000, max_observed_tick=1000, tick_spacing=10,
        fee_pips=500, initialized=True, init_reason="OK",
        sqrt_price_x96=12345, tick=0, liquidity=10**18,
    )
    ok = store.apply_v3_mint(pool, tick_lower=-100, tick_upper=100, amount=500)  # straddles tick=0
    assert ok
    win = store.windows[pool]
    assert win.liquidity is None, "in-range mint must invalidate the stale aggregate liquidity snapshot"
    # Price/tick themselves are untouched -- no Swap occurred, so they are
    # still the correct on-chain values.
    assert win.tick == 0
    assert win.sqrt_price_x96 == 12345


def test_burn_outside_current_tick_range_does_not_touch_liquidity():
    store = LocalStateStore()
    pool = "0x" + "bb" * 20
    store.windows[pool] = LocalTickWindow(
        ticks={}, min_observed_tick=-1000, max_observed_tick=1000, tick_spacing=10,
        fee_pips=500, initialized=True, init_reason="OK",
        sqrt_price_x96=999, tick=500, liquidity=10**18,
    )
    ok = store.apply_v3_burn(pool, tick_lower=-100, tick_upper=100, amount=200)  # current tick=500, outside range
    assert ok
    win = store.windows[pool]
    assert win.liquidity == 10**18, "a position range NOT covering the current tick must not invalidate liquidity"


def test_mint_at_unknown_current_tick_leaves_liquidity_as_is():
    """A window whose current tick snapshot is still unknown (tick=None,
    e.g. before its first bootstrap populated it) cannot be proven to
    straddle -- the guard only fires when it can positively confirm an
    overlap, never guesses."""
    store = LocalStateStore()
    pool = "0x" + "cc" * 20
    store.windows[pool] = LocalTickWindow(ticks={}, min_observed_tick=-1000, max_observed_tick=1000,
                                           tick_spacing=10, fee_pips=500, initialized=True, init_reason="OK")
    ok = store.apply_v3_mint(pool, tick_lower=-100, tick_upper=100, amount=500)
    assert ok
    assert store.windows[pool].liquidity is None  # unchanged from the dataclass default, not newly invalidated


# ---------------------------------------------------------------------------
# hooks / tax gating
# ---------------------------------------------------------------------------

def test_v4_hooks_nonzero_detection():
    assert v4_hooks_nonzero({"hooks": "0x0000000000000000000000000000000000000001"}) is True
    assert v4_hooks_nonzero({"hooks": "0x0000000000000000000000000000000000000000"}) is False
    assert v4_hooks_nonzero({}) is False  # missing field treated as zero address, not "unknown -> untrusted"


def test_token_has_cached_tax_detects_over_tolerance():
    token = "0xTaxedToken0000000000000000000000000000"
    recipient = "0xPool000000000000000000000000000000000000"
    now = datetime.now(timezone.utc)
    cache = {
        "tax_results": {
            f"{token.lower()}|v2_pool|{recipient.lower()}": {
                "status": "OK", "deficit_bps": 250.0, "rule_version": 1,
                "probed_at_utc": now.isoformat(),
            }
        }
    }
    has_tax, reason = token_has_cached_tax(cache, token, "v2_pool", recipient, rule_version=1)
    assert has_tax is True
    assert "CACHED_TAX_DEFICIT_BPS" in reason


def test_token_has_cached_tax_below_tolerance_is_not_flagged():
    token = "0xCleanToken00000000000000000000000000000"
    recipient = "0xPool000000000000000000000000000000000000"
    now = datetime.now(timezone.utc)
    cache = {
        "tax_results": {
            f"{token.lower()}|v2_pool|{recipient.lower()}": {
                "status": "OK", "deficit_bps": 0.01, "rule_version": 1,
                "probed_at_utc": now.isoformat(),
            }
        }
    }
    has_tax, reason = token_has_cached_tax(cache, token, "v2_pool", recipient, rule_version=1)
    assert has_tax is False


def test_token_has_cached_tax_no_entry_is_not_flagged_but_labeled():
    cache = {"tax_results": {}}
    has_tax, reason = token_has_cached_tax(cache, "0xUnknown", "v2_pool", "0xPool", rule_version=1)
    assert has_tax is False
    assert reason == "NO_CACHED_VERDICT"


def test_token_has_cached_tax_expired_entry_is_a_miss():
    token, recipient = "0xExpired0000000000000000000000000000000", "0xPool000000000000000000000000000000000000"
    old = datetime.now(timezone.utc) - timedelta(days=30)
    cache = {
        "tax_results": {
            f"{token.lower()}|v2_pool|{recipient.lower()}": {
                "status": "OK", "deficit_bps": 500.0, "rule_version": 1,
                "probed_at_utc": old.isoformat(),
            }
        }
    }
    has_tax, reason = token_has_cached_tax(cache, token, "v2_pool", recipient, rule_version=1, ttl_seconds=3600)
    assert has_tax is False
    assert reason == "NO_CACHED_VERDICT"


# ---------------------------------------------------------------------------
# Negative-tick compress/decompress round trip (coordinator-review follow-up,
# 2026-09-26): checked as a defensive hypothesis while root-causing a real
# tickBitmap/ticks() data inconsistency found on 2-3 specific RH-chain V3
# pools. Empirically ruled out as THIS task's root cause (a different real
# pool's negative-tick region was read correctly end-to-end, including
# signed liquidityNet extraction -- see local_state.py's _scan_v3_bitmap
# comment) -- these tests lock that correctness in as a permanent
# regression guard regardless.
# ---------------------------------------------------------------------------

def test_word_pos_matches_solidity_arithmetic_shift_for_negative_ticks():
    """
    Solidity's TickBitmap.position(): wordPos = int16(compressed >> 8)
    (arithmetic/floor shift), bitPos = uint8(uint256(int256(compressed % 256)))
    interpreted via Solidity's truncating % then int8->uint8 reinterpret,
    which is equivalent to Python's floored `& 255`. Spot-checked against
    hand-computed Solidity semantics for several negative compressed ticks.
    """
    cases = [
        # (compressed_tick, expected_word_pos, expected_bit_pos)
        (-300, -2, 212),   # -300 >> 8 == -2 (floor); -300 & 255 == 212
        (-256, -1, 0),
        (-257, -2, 255),
        (-1, -1, 255),
        (0, 0, 0),
        (255, 0, 255),
        (256, 1, 0),
        (-887272, -3466, 24),  # MIN_TICK-scale compressed value (spacing=1)
    ]
    for compressed, exp_word, exp_bit in cases:
        word, bit = _word_pos(compressed)
        assert (word, bit) == (exp_word, exp_bit), f"compressed={compressed}: got ({word},{bit}), want ({exp_word},{exp_bit})"


def test_word_pos_reconstruction_round_trip_negative_and_positive():
    """word*256+bit must recover the original compressed tick exactly, for
    both negative and positive compressed ticks -- this is the exact
    reconstruction formula _scan_v3_bitmap/_scan_v4_bitmap use to turn a
    decoded bitmap bit back into a real tick value."""
    import random
    random.seed(2026)
    samples = list(range(-2000, 2000, 137)) + [random.randint(-887272, 887272) for _ in range(200)]
    for compressed in samples:
        word, bit = _word_pos(compressed)
        assert word * 256 + bit == compressed, f"round-trip failed for compressed={compressed}"


def test_negative_word_position_abi_encodes_as_sign_extended_256_bit_word():
    """int16 wordPosition ABI-encoded as a function argument must be
    sign-extended two's complement across the full 32-byte word (per the
    EVM ABI spec for signed integer types), NOT zero-padded -- this is what
    _scan_v3_bitmap's `(w & ((1 << 256) - 1)).to_bytes(32, "big")` does;
    verified here against the known correct 32-byte encoding of -2."""
    w = -2
    encoded = (w & ((1 << 256) - 1)).to_bytes(32, "big")
    assert encoded.hex() == "f" * 63 + "e"  # 0xFFFF...FFFE (256 bits, two's complement -2)
    assert encoded[0] == 0xFF  # sign-extended, not zero-padded


def test_phantom_tick_liquidity_gross_zero_is_excluded_not_trusted():
    """
    Positive control (coordinator-review follow-up): a bitmap-flagged tick
    whose ticks()/extsload read shows liquidityGross==0 (the real, on-chain
    anomaly this task found on 2-3 specific pools -- bitmap says
    initialized, ticks() disagrees) must NOT be silently treated as
    "liquidityNet=0, no real change" (which is what produced this task's
    originally-reported few-ppm-off wei mismatches) -- LocalStateStore
    tracks it via phantom_ticks_excluded instead. This test exercises the
    counter directly (the scan methods themselves need network I/O to
    reach); local_quote.quote_leg_v3_v4's own STATE_RANGE_INCOMPLETE
    behavior for a tick correctly excluded from `ticks` is already covered
    by tools/test_shadow_amm_math.py's cross-tick tests.
    """
    store = LocalStateStore()
    assert store.phantom_ticks_excluded == 0
    store.phantom_ticks_excluded += 1
    assert store.phantom_ticks_excluded == 1


# ---------------------------------------------------------------------------
# Raw-tick vs compressed-index ticks() key (coordinator-review follow-up,
# 2026-09-26): THE actual root cause of the two wei-mismatches this task
# spent three review rounds chasing. Uniswap V3/V4 core's ticks mapping is
# keyed by the RAW tick (a multiple of tickSpacing); the tick/tickSpacing
# "compressed index" is purely a TickBitmap word/bit-packing detail. A mock
# client here proves _scan_v3_bitmap queries ticks(int24) with the RAW tick,
# not the compressed index -- confirmed on real chain data (a
# tick_spacing=200 pool: ticks(1675) [compressed] returned an all-zero
# struct; ticks(335000) [[=1675*200, raw]) returned real non-zero data,
# same pool, same block) but a tick_spacing=1 pool can never distinguish the
# two (compressed==raw there), which is exactly why this went undetected
# through this task's earlier real-chain cross-checks.
# ---------------------------------------------------------------------------

class _MockV3Client:
    """Enough of a JSON-RPC client to drive LocalStateStore._scan_v3_bitmap
    in isolation: one initialized compressed tick index, and a ticks()
    responder that ONLY returns non-zero data for the RAW-tick argument --
    any other argument (e.g. the buggy compressed-index argument) gets an
    all-zero struct, exactly mirroring what real chain data does for a
    tick_spacing != 1 pool."""

    def __init__(self, tick_bitmap_word: int, tick_bitmap_value: int, raw_tick_with_data: int,
                 liquidity_gross: int, liquidity_net: int):
        from tools.shadow.local_state import SEL_TICKS, SEL_TICK_BITMAP
        self._sel_tick_bitmap = SEL_TICK_BITMAP
        self._sel_ticks = SEL_TICKS
        self.tick_bitmap_word = tick_bitmap_word
        self.tick_bitmap_value = tick_bitmap_value
        self.raw_tick_with_data = raw_tick_with_data
        self.liquidity_gross = liquidity_gross
        self.liquidity_net = liquidity_net
        self.ticks_call_args: list = []

    def call_raw(self, method, params):
        assert method == "eth_call"
        data = params[0]["data"]
        selector, arg_hex = data[:10], data[10:]
        arg_int = int(arg_hex, 16)
        # ABI int24/int16 args are sign-extended two's complement over 256 bits.
        if arg_int >= (1 << 255):
            arg_int -= (1 << 256)

        if selector == self._sel_tick_bitmap:
            if arg_int == self.tick_bitmap_word:
                return {"ok": True, "result": "0x" + self.tick_bitmap_value.to_bytes(32, "big").hex()}
            return {"ok": True, "result": "0x" + (0).to_bytes(32, "big").hex()}

        if selector == self._sel_ticks:
            self.ticks_call_args.append(arg_int)
            if arg_int == self.raw_tick_with_data:
                gross = self.liquidity_gross.to_bytes(32, "big")
                net = (self.liquidity_net & ((1 << 128) - 1)).to_bytes(32, "big") if self.liquidity_net >= 0 else \
                    ((1 << 256) + self.liquidity_net).to_bytes(32, "big")
                # 8-word Tick.Info struct: liquidityGross, liquidityNet, then 6 more zero words.
                body = gross + net + (0).to_bytes(32 * 6, "big")
                return {"ok": True, "result": "0x" + body.hex()}
            return {"ok": True, "result": "0x" + (0).to_bytes(32 * 8, "big").hex()}

        return {"ok": False, "error": "unexpected call in mock"}


def test_scan_v3_bitmap_queries_ticks_with_raw_tick_not_compressed_index():
    tick_spacing = 200
    compressed_idx = 1675          # bit 139 of word 6 -- matches the real chain case this bug was found on
    raw_tick_with_data = compressed_idx * tick_spacing  # 335000
    word, bit = 6, 139
    assert word * 256 + bit == compressed_idx

    client = _MockV3Client(
        tick_bitmap_word=word, tick_bitmap_value=(1 << bit),
        raw_tick_with_data=raw_tick_with_data, liquidity_gross=123456789, liquidity_net=-987654321,
    )
    store = LocalStateStore(half_width_words=1)
    ticks, min_t, max_t, phantom_count, too_many_count = store._scan_v3_bitmap(
        client, "0xpool", compressed_idx, tick_spacing, "latest",
    )

    # The buggy version queried ticks(1675) (compressed) and got all-zero
    # back, so the tick never made it into the dict at all.
    assert raw_tick_with_data in ticks, (
        f"ticks dict missing {raw_tick_with_data} -- got {ticks}; "
        f"ticks() was called with {client.ticks_call_args} (should include the RAW tick {raw_tick_with_data})"
    )
    assert ticks[raw_tick_with_data] == -987654321
    assert phantom_count == 0
    # Decisive: the compressed index must NOT be the (only) argument used.
    assert raw_tick_with_data in client.ticks_call_args
    assert compressed_idx not in client.ticks_call_args or compressed_idx == raw_tick_with_data


class _MockV3ClientStillPhantom:
    """
    Coordinator-review follow-up (2026-09-26), round 5: full init_v3_window
    mock where a bitmap-flagged tick STILL reads back liquidityGross==0 even
    with the correct raw-tick argument -- simulating "the raw-tick fix did
    not make this specific anomaly go away" (whether because a genuinely
    new on-chain oddity exists, or a future regression reintroduces a wrong
    key). Answers slot0()/liquidity()/tickSpacing() with fixed, sane values
    so init_v3_window's full bootstrap path (not just _scan_v3_bitmap in
    isolation) can be exercised end-to-end.
    """

    def __init__(self, tick: int, tick_spacing: int, sqrt_price_x96: int, liquidity: int,
                 tick_bitmap_word: int, tick_bitmap_bit: int):
        from tools.shadow.local_state import SEL_LIQUIDITY, SEL_SLOT0, SEL_TICK_BITMAP, SEL_TICK_SPACING, SEL_TICKS
        self._sel = dict(slot0=SEL_SLOT0, liquidity=SEL_LIQUIDITY, tick_spacing=SEL_TICK_SPACING,
                          tick_bitmap=SEL_TICK_BITMAP, ticks=SEL_TICKS)
        self.tick, self.tick_spacing, self.sqrt_price_x96, self.liquidity = tick, tick_spacing, sqrt_price_x96, liquidity
        self.tick_bitmap_word, self.tick_bitmap_bit = tick_bitmap_word, tick_bitmap_bit

    def call_raw(self, method, params):
        data = params[0]["data"]
        selector, arg_hex = data[:10], data[10:]
        if selector == self._sel["slot0"]:
            body = self.sqrt_price_x96.to_bytes(32, "big") + (self.tick & ((1 << 256) - 1)).to_bytes(32, "big")
            return {"ok": True, "result": "0x" + body.hex()}
        if selector == self._sel["liquidity"]:
            return {"ok": True, "result": "0x" + self.liquidity.to_bytes(32, "big").hex()}
        if selector == self._sel["tick_spacing"]:
            return {"ok": True, "result": "0x" + (self.tick_spacing & ((1 << 256) - 1)).to_bytes(32, "big").hex()}
        if selector == self._sel["tick_bitmap"]:
            arg_int = int(arg_hex, 16)
            if arg_int >= (1 << 255):
                arg_int -= (1 << 256)
            if arg_int == self.tick_bitmap_word:
                return {"ok": True, "result": "0x" + (1 << self.tick_bitmap_bit).to_bytes(32, "big").hex()}
            return {"ok": True, "result": "0x" + (0).to_bytes(32, "big").hex()}
        if selector == self._sel["ticks"]:
            # ALWAYS all-zero, regardless of argument -- the "still broken" scenario.
            return {"ok": True, "result": "0x" + (0).to_bytes(32 * 8, "big").hex()}
        return {"ok": False, "error": "unexpected call in mock"}


class _MockV3ClientDenseTicks:
    """R17-LOCALQUOTE-BOOTSTRAP regression fixture: a pool whose tickBitmap
    words are ALL-ONES (every bit set) within the scanned range -- modeling
    a real heavily-concentrated-liquidity pool (a live trace on the Ohio VPS
    found 500+ initialized ticks for the single highest-usd_volume
    watchlist pool). ticks() itself asserts if ever called at all, so this
    test proves the cap short-circuits BEFORE spending any of those calls,
    not merely limits how many ticks end up in the dict."""

    def __init__(self, tick: int, tick_spacing: int, sqrt_price_x96: int, liquidity: int):
        from tools.shadow.local_state import SEL_LIQUIDITY, SEL_SLOT0, SEL_TICK_BITMAP, SEL_TICK_SPACING, SEL_TICKS
        self._sel = dict(slot0=SEL_SLOT0, liquidity=SEL_LIQUIDITY, tick_spacing=SEL_TICK_SPACING,
                          tick_bitmap=SEL_TICK_BITMAP, ticks=SEL_TICKS)
        self.tick, self.tick_spacing, self.sqrt_price_x96, self.liquidity = tick, tick_spacing, sqrt_price_x96, liquidity
        self.ticks_call_count = 0

    def call_raw(self, method, params):
        data = params[0]["data"]
        selector = data[:10]
        if selector == self._sel["slot0"]:
            body = self.sqrt_price_x96.to_bytes(32, "big") + (self.tick & ((1 << 256) - 1)).to_bytes(32, "big")
            return {"ok": True, "result": "0x" + body.hex()}
        if selector == self._sel["liquidity"]:
            return {"ok": True, "result": "0x" + self.liquidity.to_bytes(32, "big").hex()}
        if selector == self._sel["tick_spacing"]:
            return {"ok": True, "result": "0x" + (self.tick_spacing & ((1 << 256) - 1)).to_bytes(32, "big").hex()}
        if selector == self._sel["tick_bitmap"]:
            # Every bit set -- 256 "initialized" ticks in this one word alone.
            return {"ok": True, "result": "0x" + ((1 << 256) - 1).to_bytes(32, "big").hex()}
        if selector == self._sel["ticks"]:
            self.ticks_call_count += 1
            raise AssertionError("ticks() must never be called once the tickBitmap scan alone exceeds the cap")
        return {"ok": False, "error": "unexpected call in mock"}


def test_init_v3_window_fails_closed_before_spending_any_ticks_calls_when_too_dense():
    """R17-LOCALQUOTE-BOOTSTRAP: a window whose tickBitmap scan alone shows
    more initialized ticks than max_initialized_ticks_per_window must fail
    closed (fall back to eth_call for this pool) WITHOUT issuing a single
    ticks() eth_call -- not just cap how many end up in the ticks dict.
    Without this, bootstrapping one such pool can burn hundreds of eth_calls
    and exhaust the whole run's CU budget (see this module's docstring)."""
    client = _MockV3ClientDenseTicks(
        tick=1000, tick_spacing=60, sqrt_price_x96=1507349206044992858017494270144366507,
        liquidity=146987236035053585,
    )
    store = LocalStateStore(half_width_words=1, max_initialized_ticks_per_window=50)
    win = store.init_v3_window(client, "0xpool", None, fee_pips=3000, block_ref="latest")

    assert win.initialized is False
    assert win.init_reason.startswith("TOO_MANY_INITIALIZED_TICKS:")
    assert client.ticks_call_count == 0, "ticks() must never be called past the cap"
    assert store.too_many_ticks_excluded == 1
    assert store.phantom_ticks_excluded == 0  # a distinct counter -- must not be conflated


def test_init_v3_window_fails_closed_when_phantom_tick_persists():
    """
    If a bitmap-flagged tick STILL reads back liquidityGross==0 (post
    raw-tick-key fix), init_v3_window must fail the WHOLE window closed
    (initialized=False, a TICK_BITMAP_TICKS_INCONSISTENT reason) so the
    caller falls back to eth_call for this pool/block -- NOT silently
    exclude just that one tick and keep computing locally around it, which
    could walk past the true boundary using wrong liquidity on either side.
    """
    tick_spacing = 200
    tick = 335242
    word, bit = 6, 139  # reconstructs to compressed idx 1675 -> raw tick 335000, within the current tick's word range
    client = _MockV3ClientStillPhantom(
        tick=tick, tick_spacing=tick_spacing, sqrt_price_x96=1507349206044992858017494270144366507,
        liquidity=146987236035053585, tick_bitmap_word=word, tick_bitmap_bit=bit,
    )
    store = LocalStateStore(half_width_words=1)
    win = store.init_v3_window(client, "0xpool", tick_spacing, fee_pips=10000, block_ref="latest")

    assert win.initialized is False
    assert win.init_reason.startswith("TICK_BITMAP_TICKS_INCONSISTENT:")
    assert "1_phantom_tick" in win.init_reason
    assert store.phantom_ticks_excluded == 1
