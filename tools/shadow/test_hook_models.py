"""
Unit and regression tests for Class-D V4 hook precision models (R20).
References: MODELING_FEASIBILITY_CN.md §2.2, §2.4, §4

Test Coverage:
1. Hook64e9Model precision: byte-for-byte / wei-for-wei parity with on-chain probe samples.
2. Hook64e9Model effective fee rate calculation and dynamic fee update on Swap events.
3. Hook64e9Model enabled=False and read failure fail-closed behavior.
4. HookE5e7Model precision: wei-for-wei parity with on-chain verify samples and separate floor truncation.
5. HookE5e7Model effective fee rate calculation and read failure fail-closed behavior.
6. Fail-closed startup on unsupported or invalid hook address.
7. Selective pass-through in watchlist pruning: only modeled hooks are kept, others excluded.
8. Detection layer (judge_pair hurdle and excess_bps) and guard inputs use effective cost.
9. Pipeline untrusted pool rejection and statistics tracking.
10. Byte-for-byte equivalence when flags are off (summary keys and stats clean).
"""

from __future__ import annotations

import copy
from dataclasses import dataclass
from typing import Any, Dict
from unittest.mock import MagicMock

import pytest

from tools.shadow.detect import judge_pair
from tools.shadow.local_quote import LocalLegResult, quote_leg_v3_v4
from tools.shadow.local_state import LocalTickWindow, v4_hooks_nonzero
from tools.shadow.pipeline import PipelineConfig, PipelineStats, SignalPipeline, _hooks_field_is_hook_risk
from tools.shadow.pool_watchlist import (
    build_runtime_watchlist,
    prune_watchlist_exclude_hooked_v4,
)
from tools.shadow.v4_hook_models import (
    HOOK_64E9,
    HOOK_E5E7,
    Hook64e9Model,
    HookE5e7Model,
    V4HookModelRegistry,
    bootstrap_hook_models,
    parse_v4_hook_models,
)

# ---------------------------------------------------------------------------
# Offline Fixtures (taken from real on-chain probe & verify data)
# ---------------------------------------------------------------------------

POOL_64E9_ID = "0x14f8cf472104b8823340025c004d022de12ab0e4d7e8112a6dc73c1979e044ad"
POOL_64E9_STATE = {
    "sqrt_price_x96": 4113921198654034019224082,
    "tick": -197325,
    "liquidity": 3910736539112028,
}
# 4 Real probe samples from dprobe_D64e9_0x14f8cf47.json (F=100, b=1)
PROBE_64E9_SAMPLES = [
    {"zfo": True, "amt": 34837889631952, "expected_out": 93911},
    {"zfo": True, "amt": 348378896319522, "expected_out": 939108},
    {"zfo": False, "amt": 7599, "expected_out": 2818035781773},
    {"zfo": False, "amt": 75995, "expected_out": 28180348328015},
]

POOL_E5E7_ID = "0x338fce553e60c8b0acccde1956bc378586ef6f2935339ebae5804d429d461e44"
# Real verify samples from d_verify.json (creatorBps=0, hookFeeBps=100)
VERIFY_E5E7_SAMPLES = [
    {"pure_out": 12122373332043781107954, "creator_bps": 0, "hook_fee_bps": 100, "expected_out": 12001149598723343296875},
    {"pure_out": 120919956218970354506687, "creator_bps": 0, "hook_fee_bps": 100, "expected_out": 119710756656780650961621},
    {"pure_out": 8459534, "creator_bps": 0, "hook_fee_bps": 100, "expected_out": 8374939},
    {"pure_out": 84426675, "creator_bps": 0, "hook_fee_bps": 100, "expected_out": 83582409},
]


@dataclass
class DummyPoolState:
    sqrt_price_x96: int
    tick: int
    liquidity: int
    lp_fee: int = 0
    pool: str = ""
    venue: str = "v4"
    price: float = 1.0
    block_number: int = 100


def _make_dummy_window() -> LocalTickWindow:
    win = LocalTickWindow()
    win.initialized = True
    win.min_observed_tick = -887272
    win.max_observed_tick = 887272
    win.ticks = {}
    return win


# ---------------------------------------------------------------------------
# Test Cases
# ---------------------------------------------------------------------------


def test_hook_64e9_precision_onchain_samples():
    """Validates 0x64e9ae10 quote matches on-chain probed output to the exact wei."""
    model = Hook64e9Model()
    model.init_pool(POOL_64E9_ID, fee_pips=100, b_bps=1, enabled=True)
    state = DummyPoolState(
        sqrt_price_x96=POOL_64E9_STATE["sqrt_price_x96"],
        tick=POOL_64E9_STATE["tick"],
        liquidity=POOL_64E9_STATE["liquidity"],
    )
    win = _make_dummy_window()

    for s in PROBE_64E9_SAMPLES:
        res = model.quote_leg(
            pool_id=POOL_64E9_ID,
            pool_meta={},
            pool_state=state,
            window=win,
            zero_for_one=s["zfo"],
            amount_in=s["amt"],
            tick_spacing=1,
        )
        assert res.ok is True
        assert res.amount_out == s["expected_out"], f"mismatch: got {res.amount_out}, expected {s['expected_out']}"


def test_hook_64e9_effective_fee_and_swap_event_update():
    """Validates 0x64e9 effective fee bps formula and dynamic update on Swap fee field."""
    model = Hook64e9Model()
    model.init_pool(POOL_64E9_ID, fee_pips=100, b_bps=2, enabled=True)
    # Total cost = F/100 + b = 1.0 + 2.0 = 3.0 bps
    assert model.effective_fee_bps(POOL_64E9_ID, zero_for_one=True) == 3.0
    assert model.effective_fee_bps(POOL_64E9_ID, zero_for_one=False) == 3.0

    # Dynamic update on Swap fee field
    model.update_fee(POOL_64E9_ID, 250)
    assert model.pools[POOL_64E9_ID.lower()].fee_pips == 250
    assert model.effective_fee_bps(POOL_64E9_ID, zero_for_one=True) == 4.5


def test_hook_64e9_enabled_and_read_failure_fail_closed():
    """Validates 0x64e9 becomes untrusted when enabled=False or read fails."""
    model = Hook64e9Model()
    model.init_pool(POOL_64E9_ID, fee_pips=100, b_bps=1, enabled=False)
    assert not model.is_trusted(POOL_64E9_ID)
    assert model.get_untrusted_reason(POOL_64E9_ID) == "HOOK_DISABLED"

    state = DummyPoolState(sqrt_price_x96=1, tick=0, liquidity=1)
    res = model.quote_leg(POOL_64E9_ID, {}, state, _make_dummy_window(), True, 1000, 1)
    assert res.ok is False
    assert res.reason == "HOOK_MODEL_UNTRUSTED"

    # Bootstrap read failure
    registry = V4HookModelRegistry(frozenset([HOOK_64E9]))
    fake_client = MagicMock()
    fake_client.eth_call.return_value = "0x"  # empty response
    counts = bootstrap_hook_models(registry, {POOL_64E9_ID: {"is_v4": True, "hooks": HOOK_64E9}}, fake_client)
    assert counts.get("HOOK_VIEW_READ_FAILED") == 1
    m64 = registry.get_model(HOOK_64E9)
    assert not m64.is_trusted(POOL_64E9_ID)


def test_hook_e5e7_precision_and_separate_truncation():
    """Validates 0xe5e70264 output扣除 matches on-chain samples and enforces separate floor truncation."""
    model = HookE5e7Model()
    model.init_pool(POOL_E5E7_ID, creator_bps=0, hook_fee_bps=100)
    assert model.is_trusted(POOL_E5E7_ID)
    assert model.effective_fee_bps(POOL_E5E7_ID, True) == 100.0

    for s in VERIFY_E5E7_SAMPLES:
        pure = s["pure_out"]
        cut_c = (pure * s["creator_bps"]) // 10000
        cut_h = (pure * s["hook_fee_bps"]) // 10000
        act = pure - cut_c - cut_h
        assert act == s["expected_out"]

    # Test separate floor truncation with non-divisible numbers
    # If pure = 19999, creator = 33 bps, hook_fee = 77 bps
    pure = 19999
    c_bps, h_bps = 33, 77
    separate_cut = (pure * c_bps) // 10000 + (pure * h_bps) // 10000
    combined_cut = (pure * (c_bps + h_bps)) // 10000
    assert separate_cut == 218
    assert combined_cut == 219
    assert separate_cut != combined_cut

    # Test direct model.quote_leg execution to verify:
    # 1. Output-side cut (input is not cut) -> kills M02
    # 2. Separate floor cuts -> kills M10
    model_cut = HookE5e7Model()
    model_cut.init_pool(POOL_E5E7_ID, creator_bps=33, hook_fee_bps=77)
    state = DummyPoolState(sqrt_price_x96=1, tick=0, liquidity=1)
    win = _make_dummy_window()
    meta = {"fee": 0}

    import tools.shadow.local_quote as lq_mod
    monkey = pytest.MonkeyPatch()
    seen_args = {}

    def mock_quote_leg_v3_v4(**kw):
        seen_args.update(kw)
        return LocalLegResult(ok=True, reason="OK", amount_out=19999)

    monkey.setattr(lq_mod, "quote_leg_v3_v4", mock_quote_leg_v3_v4)
    try:
        res = model_cut.quote_leg(
            pool_id=POOL_E5E7_ID,
            pool_meta=meta,
            pool_state=state,
            window=win,
            zero_for_one=True,
            amount_in=10000,
            tick_spacing=1,
        )
        assert res.ok is True
        # amount_in passed to swap must remain exactly 10000 (not reduced on input!) -> kills M02
        assert seen_args.get("amount_in") == 10000
        # 19999 - (19999*33)//10000 - (19999*77)//10000 = 19999 - 65 - 153 = 19781 (kills M10)
        assert res.amount_out == 19781
    finally:
        monkey.undo()


def test_hook_e5e7_effective_fee_and_read_failure():
    """Validates 0xe5e7 effective fee bps and read failure handling."""
    model = HookE5e7Model()
    model.init_pool(POOL_E5E7_ID, creator_bps=50, hook_fee_bps=100)
    state = DummyPoolState(sqrt_price_x96=1, tick=0, liquidity=1, lp_fee=3000)
    # Total fee = pool_fee(30 bps) + creator(50) + hook(100) = 180 bps
    assert model.effective_fee_bps(POOL_E5E7_ID, True, pool_state=state) == 180.0

    # Read failure during bootstrap
    registry = V4HookModelRegistry(frozenset([HOOK_E5E7]))
    fake_client = MagicMock()
    fake_client.eth_call.side_effect = RuntimeError("RPC error")
    counts = bootstrap_hook_models(registry, {POOL_E5E7_ID: {"is_v4": True, "hooks": HOOK_E5E7}}, fake_client)
    assert counts.get("HOOK_VIEW_READ_FAILED") == 1
    m_e5 = registry.get_model(HOOK_E5E7)
    assert not m_e5.is_trusted(POOL_E5E7_ID)


def test_unsupported_hook_model_fails_closed():
    """Validates any unsupported or unmodeled hook address raises ValueError (fail-closed)."""
    with pytest.raises(ValueError, match="Unsupported V4 hook model"):
        parse_v4_hook_models("0x1111111111111111111111111111111111111111")

    with pytest.raises(ValueError, match="Unsupported hook model address"):
        V4HookModelRegistry(frozenset(["0x1111111111111111111111111111111111111111"]))


def test_watchlist_selective_passthrough():
    """Validates only modeled hooks are retained; unmodeled hooked pools are pruned."""
    unmodeled_hook = "0x9999999999999999999999999999999999999999"
    wl = {
        "p_64e9": {
            "pool": POOL_64E9_ID,
            "is_v4": True,
            "hooks": HOOK_64E9,
            "token0": "0x01",
            "token1": "0x02",
        },
        "p_unmodeled": {
            "pool": "0xunmodeled",
            "is_v4": True,
            "hooks": unmodeled_hook,
            "token0": "0x01",
            "token1": "0x02",
        },
        "p_v2": {
            "pool": "0xv2",
            "is_v4": False,
            "token0": "0x01",
            "token1": "0x02",
        },
    }

    # When modeled hook is passed
    pruned, rep = prune_watchlist_exclude_hooked_v4(wl, hook_models=frozenset([HOOK_64E9]))
    assert "p_64e9" in pruned
    assert pruned["p_64e9"]["hook_model"] == HOOK_64E9
    assert "p_unmodeled" not in pruned
    assert "p_v2" in pruned
    assert rep["hooked_v4_removed_count"] == 1
    assert rep["hook_models_kept_count"] == 1

    # Status check helper parity
    assert v4_hooks_nonzero(pruned["p_64e9"]) is False
    assert _hooks_field_is_hook_risk(pruned["p_64e9"]) is False


def test_detection_layer_and_guard_use_effective_cost():
    """Validates judge_pair hurdle and excess_bps incorporate effective hook cut."""
    from tools.shadow.amm_state import PoolState

    state_a = PoolState(
        pool="p_a", venue="v4", pair=("0x01", "0x02"), price=1.05,
        block_number=100, log_index=1, tx_hash="0x0",
        updated_local_monotonic_ns=1000, updated_wall_utc=1000.0,
        sqrt_price_x96=1, tick=0, liquidity=1,
    )
    state_b = PoolState(
        pool="p_b", venue="v4", pair=("0x01", "0x02"), price=1.00,
        block_number=100, log_index=1, tx_hash="0x0",
        updated_local_monotonic_ns=1000, updated_wall_utc=1000.0,
        sqrt_price_x96=1, tick=0, liquidity=1,
    )

    # Base fees: 30 bps each -> hurdle = 60 bps, gap = 500 bps -> excess = 440 bps
    sig_base = judge_pair(
        state_a, state_b,
        fee_a_bps=30.0, fee_b_bps=30.0,
        usd_volume_a=10000.0, usd_volume_b=10000.0,
    )
    assert sig_base is not None
    assert sig_base.hurdle_bps == 60.0
    assert abs(sig_base.excess_bps - 440.0) < 1e-4

    # With hook cost: fee_a_bps = 30 + 100 (effective) = 130 bps
    # hurdle = 130 + 30 = 160 bps -> excess = 500 - 160 = 340 bps
    sig_hook = judge_pair(
        state_a, state_b,
        fee_a_bps=130.0, fee_b_bps=30.0,
        usd_volume_a=10000.0, usd_volume_b=10000.0,
    )
    assert sig_hook is not None
    assert sig_hook.hurdle_bps == 160.0
    assert abs(sig_hook.excess_bps - 340.0) < 1e-4
    # excess_bps directly flows to range_guard as inputs
    assert sig_hook.excess_bps < sig_base.excess_bps


def test_pipeline_untrusted_skip_and_stats():
    """Validates pipeline skips untrusted hook pools and tracks reasons."""
    hook_model = Hook64e9Model()
    hook_model.init_pool(POOL_64E9_ID, fee_pips=100, b_bps=1, enabled=False)  # untrusted
    registry = V4HookModelRegistry(frozenset([HOOK_64E9]))
    registry.models[HOOK_64E9] = hook_model

    meta_a = {
        "pool": POOL_64E9_ID, "is_v4": True, "hooks": HOOK_64E9, "fee": 100,
        "usd_volume": 10000.0, "token0": "0x01", "token1": "0x02",
        "hook_model": HOOK_64E9, "hook_model_instance": hook_model,
    }
    meta_b = {
        "pool": "0xpool_b", "is_v4": False, "is_v3": True, "fee": 3000,
        "usd_volume": 10000.0, "token0": "0x01", "token1": "0x02",
    }
    wl = {POOL_64E9_ID: meta_a, "0xpool_b": meta_b}
    cfg = PipelineConfig(
        v4_hook_models=frozenset([HOOK_64E9]),
        hook_model_registry=registry,
        min_pool_usd_volume=1000.0,
    )
    pipe = SignalPipeline(watchlist=wl, client=MagicMock(), writer=MagicMock(), config=cfg)
    assert pipe.stats.hook_pools_enabled == 1

    state_a = DummyPoolState(sqrt_price_x96=1, tick=0, liquidity=1, price=1.05, pool=POOL_64E9_ID)
    state_b = DummyPoolState(sqrt_price_x96=1, tick=0, liquidity=1, price=1.00, pool="0xpool_b")

    order = pipe._try_signal(state_a, state_b, {"blockNumber": 100})
    assert order is None
    assert pipe.stats.signals_skipped_hook_model_untrusted == 1
    assert pipe.stats.hook_model_untrusted_reasons.get("HOOK_DISABLED") == 1

    summary = pipe.stats_summary()
    assert "hook_pools_enabled" in summary
    assert "hook_model_untrusted_reasons" in summary


def test_equivalence_when_off():
    """Validates summary keys and stats are completely absent when flag is off."""
    wl = {
        "0xv2": {
            "pool": "0xv2", "is_v4": False, "is_v2": True, "fee_bps": 30.0,
            "usd_volume": 10000.0, "token0": "0x01", "token1": "0x02",
        }
    }
    cfg = PipelineConfig(v4_hook_models=frozenset())
    pipe = SignalPipeline(watchlist=wl, client=MagicMock(), writer=MagicMock(), config=cfg)
    summary = pipe.stats_summary()

    assert "hook_pools_enabled" not in summary
    assert "hook_model_untrusted_reasons" not in summary
    assert "signals_skipped_hook_model_untrusted" not in summary.get("stats", {})
    assert "hook_pools_enabled" not in summary.get("stats", {})
    assert "hook_model_untrusted_reasons" not in summary.get("stats", {})

    # Pruning when off excludes all hooked pools even if valid hook address
    wl_with_hook = {
        "p_hook": {
            "pool": POOL_64E9_ID, "is_v4": True, "hooks": HOOK_64E9,
            "token0": "0x01", "token1": "0x02",
        }
    }
    pruned, rep = prune_watchlist_exclude_hooked_v4(wl_with_hook, hook_models=frozenset())
    assert "p_hook" not in pruned
    assert "hook_models_kept_count" not in rep


def test_hook_64e9_strict_floor_truncation():
    """Validates 64e9 strictly truncates with floor (//) and never rounds up."""
    model = Hook64e9Model()
    model.init_pool(POOL_64E9_ID, fee_pips=100, b_bps=1, enabled=True)
    state = DummyPoolState(sqrt_price_x96=POOL_64E9_STATE["sqrt_price_x96"], tick=-197325, liquidity=3910736539112028)
    win = _make_dummy_window()

    # amt = 75995 (zfo=False, token1 in -> token0 out):
    # 75995 * 1 % 10000 = 5995 >= 5000.
    # floor: take = 7, effective_in = 75995 - 7 = 75988
    # round: take = 8, effective_in = 75995 - 8 = 75987
    amt = 75995
    res = model.quote_leg(POOL_64E9_ID, {}, state, win, False, amt, 1)
    res_floor = quote_leg_v3_v4(state.sqrt_price_x96, state.tick, state.liquidity, 100, 1, win, False, 75988)
    res_round = quote_leg_v3_v4(state.sqrt_price_x96, state.tick, state.liquidity, 100, 1, win, False, 75987)
    assert res.amount_out == res_floor.amount_out
    assert res.amount_out != res_round.amount_out


def test_pipeline_dynamic_swap_fee_updates_model():
    """Validates that a V4 Swap log received in handle_log dynamically updates Hook64e9Model's fee."""
    model = Hook64e9Model()
    model.init_pool(POOL_64E9_ID, fee_pips=100, b_bps=1, enabled=True)
    registry = V4HookModelRegistry(frozenset([HOOK_64E9]))
    registry.models[HOOK_64E9] = model

    meta = {
        "pool": POOL_64E9_ID, "pool_id": POOL_64E9_ID, "is_v4": True, "hooks": HOOK_64E9, "fee": 100,
        "token0": "0x01", "token1": "0x02",
        "hook_model": HOOK_64E9, "hook_model_instance": model,
    }
    cfg = PipelineConfig(v4_hook_models=frozenset([HOOK_64E9]), hook_model_registry=registry)
    pipe = SignalPipeline(watchlist={POOL_64E9_ID: meta}, client=MagicMock(), writer=MagicMock(), config=cfg)

    # Initial fee
    assert model.pools[POOL_64E9_ID.lower()].fee_pips == 100

    # Build a complete valid V4 Swap event for this pool with new fee = 500 pips
    topics = [
        "0x40e9cecb9f5f1f1c5b9c97dec2917b7ee92e57ba5563708daca94dd84ad7112f",
        POOL_64E9_ID,
        "0x000000000000000000000000742a5a4734c8fd002c7d0a4a6c868873cb34718d",
    ]
    w0 = (100).to_bytes(32, "big", signed=True).hex()
    w1 = (-100).to_bytes(32, "big", signed=True).hex()
    w2 = hex(4113921198654034019224082)[2:].zfill(64)
    w3 = hex(3910736539112028)[2:].zfill(64)
    w4 = (-197325).to_bytes(32, "big", signed=True).hex()
    w5 = hex(500)[2:].zfill(64)
    data = "0x" + w0 + w1 + w2 + w3 + w4 + w5

    swap_log = {
        "address": "0x8366a39cc670b4001a1121b8f6a443a643e40951",
        "topics": topics,
        "data": data,
        "blockNumber": hex(101),
        "logIndex": hex(1),
        "transactionHash": "0xabc",
    }
    pipe.handle_log(swap_log, 1)

    # Model's fee must be updated to 500!
    assert model.pools[POOL_64E9_ID.lower()].fee_pips == 500
    assert model.effective_fee_bps(POOL_64E9_ID, True) == 6.0


def test_pipeline_try_signal_incorporates_effective_fee():
    """Validates pipeline._try_signal computes hurdle using effective hook fee."""
    from tools.shadow.amm_state import PoolState

    model = Hook64e9Model()
    # fee_pips=100 (1 bp), b_bps=50 (50 bps) -> effective fee = 51.0 bps
    model.init_pool(POOL_64E9_ID, fee_pips=100, b_bps=50, enabled=True)
    registry = V4HookModelRegistry(frozenset([HOOK_64E9]))
    registry.models[HOOK_64E9] = model

    meta_a = {
        "pool": POOL_64E9_ID, "is_v4": True, "hooks": HOOK_64E9, "fee": 100,
        "usd_volume": 10000.0, "token0": "0x01", "token1": "0x02",
        "hook_model": HOOK_64E9, "hook_model_instance": model,
    }
    meta_b = {
        "pool": "0xpool_b", "is_v4": False, "is_v3": True, "fee": 3000,
        "usd_volume": 10000.0, "token0": "0x01", "token1": "0x02",
    }
    wl = {POOL_64E9_ID: meta_a, "0xpool_b": meta_b}
    cfg = PipelineConfig(
        v4_hook_models=frozenset([HOOK_64E9]),
        hook_model_registry=registry,
        min_pool_usd_volume=1000.0,
    )
    pipe = SignalPipeline(watchlist=wl, client=MagicMock(), writer=MagicMock(), config=cfg)

    state_a = PoolState(
        pool=POOL_64E9_ID, venue="v4", pair=("0x01", "0x02"), price=1.05,
        block_number=100, log_index=1, tx_hash="0x0",
        updated_local_monotonic_ns=1000, updated_wall_utc=1000.0,
        sqrt_price_x96=1, tick=0, liquidity=1,
    )
    state_b = PoolState(
        pool="0xpool_b", venue="v3", pair=("0x01", "0x02"), price=1.00,
        block_number=100, log_index=1, tx_hash="0x0",
        updated_local_monotonic_ns=1000, updated_wall_utc=1000.0,
        sqrt_price_x96=1, tick=0, liquidity=1,
    )

    captured_kwargs = {}
    orig_judge = pipe.judge_pair if hasattr(pipe, "judge_pair") else judge_pair

    def mock_judge(**kwargs):
        captured_kwargs.update(kwargs)
        return orig_judge(**kwargs)

    import tools.shadow.pipeline as pl_mod
    monkey = pytest.MonkeyPatch()
    monkey.setattr(pl_mod, "judge_pair", mock_judge)
    try:
        pipe._try_signal(state_a, state_b, {"blockNumber": 100})
    finally:
        monkey.undo()

    # fee_a_bps must equal 51.0 (effective hook fee), NOT 1.0 (raw pool fee)!
    assert captured_kwargs.get("fee_a_bps") == 51.0
    assert captured_kwargs.get("fee_b_bps") == 30.0

