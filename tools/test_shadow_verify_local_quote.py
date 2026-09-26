#!/usr/bin/env python3
"""
tools/test_shadow_verify_local_quote.py -- R16-LOCALQUOTE coordinator-review
follow-up (2026-09-26): zero-network regression test for
tools/shadow/verify_local_quote.py's resolve_leg_order(), which fixes the
"pool_a is always leg1" bug that made every direction=2 record in this
task's original wei-exact verification run compare the wrong pool's output
against the recorded leg1 (see ExecSimArbV4.sol::executeArbMixed: leg1
executes on `(direction==1) ? legA : legB`).

Also covers quote_at_exact_size() -- R17-LOCALQUOTE-CORRECTNESS (P1): the
fixed-single-amount replacement for tools.shadow.quote.quote_signal's
discrete AMOUNT_GRID_USDG in the live runner's local+verify audit path (see
that function's module-level comment for the root-cause writeup).
"""
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.shadow.verify_local_quote import quote_at_exact_size, resolve_leg_order

META_A = {"pool": "0xaaaa", "is_v3": True}
META_B = {"pool": "0xbbbb", "is_v4": True}


def test_direction_1_leg1_is_pool_a():
    order = resolve_leg_order(1, "0xaaaa", META_A, "0xbbbb", META_B)
    assert order == ("0xaaaa", META_A, "0xbbbb", META_B)


def test_direction_2_leg1_is_pool_b():
    order = resolve_leg_order(2, "0xaaaa", META_A, "0xbbbb", META_B)
    assert order == ("0xbbbb", META_B, "0xaaaa", META_A)


def test_unrecognized_direction_returns_none_not_a_guess():
    assert resolve_leg_order(0, "0xaaaa", META_A, "0xbbbb", META_B) is None
    assert resolve_leg_order(None, "0xaaaa", META_A, "0xbbbb", META_B) is None
    assert resolve_leg_order(3, "0xaaaa", META_A, "0xbbbb", META_B) is None


# ---------------------------------------------------------------------------
# R17-LOCALQUOTE-CORRECTNESS (P1): quote_at_exact_size
# ---------------------------------------------------------------------------

TOK_QUOTE = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"  # USDG-shaped
TOK_BASE = "0x0bd7d308f8e1639fab988df18a8011f41eacad73"  # WETH-shaped

POOL_CHEAP_META = {"pool": "0x" + "11" * 20, "token0": TOK_BASE, "token1": TOK_QUOTE, "is_v3": True, "is_v4": False}
POOL_EXP_META = {"pool": "0x" + "22" * 20, "token0": TOK_BASE, "token1": TOK_QUOTE, "is_v3": True, "is_v4": False}
SIGNAL = SimpleNamespace(pool_cheap=POOL_CHEAP_META["pool"], pool_expensive=POOL_EXP_META["pool"])


def _encode_roundtrip_result(size_units: int, direction: int, leg1_out: int, leg2_out: int,
                              gross_profit: int, model_a: int = 2, model_b: int = 2) -> str:
    def w(v: int, signed: bool = False) -> str:
        return (v & ((1 << 256) - 1)).to_bytes(32, "big").hex()
    return "0x" + w(size_units) + w(direction) + w(leg1_out) + w(leg2_out) + w(gross_profit) + w(model_a) + w(model_b)


class _StubQuoterClient:
    """Returns a fixed roundtrip result regardless of the requested amount --
    the test controls what "the chain" says; quote_at_exact_size's own
    ECHOED_DIFFERENT_SIZE guard is exercised by mismatching this stub's
    returned size_units against the amount_in the test passes in."""

    def __init__(self, ok: bool = True, result_hex: str = "", error: str = ""):
        self._ok, self._result_hex, self._error = ok, result_hex, error
        self.calls = []

    def call_raw(self, method, params):
        self.calls.append((method, params))
        if not self._ok:
            return {"ok": False, "error": self._error}
        return {"ok": True, "result": self._result_hex}


def test_quote_at_exact_size_matches_when_quoter_echoes_requested_size():
    amount_in = 12_345_678
    result_hex = _encode_roundtrip_result(amount_in, 1, 999_000, 998_500, -500)
    client = _StubQuoterClient(ok=True, result_hex=result_hex)

    q = quote_at_exact_size(
        client=client, signal=SIGNAL, pool_meta_cheap=POOL_CHEAP_META, pool_meta_expensive=POOL_EXP_META,
        fee_bps_cheap=3000, fee_bps_expensive=3000, tok_quote=TOK_QUOTE, tok_base=TOK_BASE, decimals=6,
        amount_in=amount_in, block_hash="0x" + "ab" * 32, block_number=1000, block_ref_mode="number",
    )
    assert q.ok, q.reason
    assert q.size_quote_units == amount_in
    assert q.leg1_out == 999_000
    assert q.leg2_out == 998_500
    assert len(client.calls) == 1


def test_quote_at_exact_size_fails_loudly_when_quoter_echoes_a_different_size():
    """R17-LOCALQUOTE-CORRECTNESS (P1) root-cause guard: quote_signal()'s
    grid-based sizing let the quoter silently pick a DIFFERENT amount than
    the one being verified -- quote_at_exact_size must never do the same
    thing silently; if the one candidate offered is not what came back,
    that is a loud, distinct failure, not a comparison against the wrong
    trade."""
    amount_in = 12_345_678
    result_hex = _encode_roundtrip_result(999_999, 1, 999_000, 998_500, -500)  # echoes a DIFFERENT size
    client = _StubQuoterClient(ok=True, result_hex=result_hex)

    q = quote_at_exact_size(
        client=client, signal=SIGNAL, pool_meta_cheap=POOL_CHEAP_META, pool_meta_expensive=POOL_EXP_META,
        fee_bps_cheap=3000, fee_bps_expensive=3000, tok_quote=TOK_QUOTE, tok_base=TOK_BASE, decimals=6,
        amount_in=amount_in, block_hash="0x" + "ab" * 32, block_number=1000, block_ref_mode="number",
    )
    assert not q.ok
    assert "QUOTER_ECHOED_DIFFERENT_SIZE" in q.reason


def test_quote_at_exact_size_propagates_eth_call_failure():
    client = _StubQuoterClient(ok=False, error="HTTP_403")
    q = quote_at_exact_size(
        client=client, signal=SIGNAL, pool_meta_cheap=POOL_CHEAP_META, pool_meta_expensive=POOL_EXP_META,
        fee_bps_cheap=3000, fee_bps_expensive=3000, tok_quote=TOK_QUOTE, tok_base=TOK_BASE, decimals=6,
        amount_in=1000, block_hash="0x" + "ab" * 32, block_number=1000, block_ref_mode="number",
    )
    assert not q.ok
    assert "ETH_CALL_FAILED" in q.reason


def test_quote_at_exact_size_rejects_non_positive_amount():
    q = quote_at_exact_size(
        client=_StubQuoterClient(), signal=SIGNAL, pool_meta_cheap=POOL_CHEAP_META, pool_meta_expensive=POOL_EXP_META,
        fee_bps_cheap=3000, fee_bps_expensive=3000, tok_quote=TOK_QUOTE, tok_base=TOK_BASE, decimals=6,
        amount_in=0, block_hash="0x" + "ab" * 32, block_number=1000, block_ref_mode="number",
    )
    assert not q.ok
    assert q.reason == "ZERO_OR_NEGATIVE_AMOUNT_IN"
