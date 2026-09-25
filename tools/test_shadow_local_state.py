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
    token_has_cached_tax, v4_hooks_nonzero,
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
