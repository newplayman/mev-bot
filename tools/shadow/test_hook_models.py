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
    v4_swap_fee_zfo: Any = None
    v4_swap_fee_ofz: Any = None
    pool: str = ""
    venue: str = "v4"
    price: float = 1.0
    block_number: int = 100

    def __post_init__(self):
        if self.lp_fee and self.v4_swap_fee_zfo is None:
            self.v4_swap_fee_zfo = self.lp_fee
        if self.lp_fee and self.v4_swap_fee_ofz is None:
            self.v4_swap_fee_ofz = self.lp_fee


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


# ---------------------------------------------------------------------------
# Review Witnesses & Mutants Kills
# ---------------------------------------------------------------------------
SWAP_TOPIC = "0x40e9cecb9f5f1f1c5b9c97dec2917b7ee92e57ba5563708daca94dd84ad7112f"


def _swap_log(zfo, fee, block, idx, pid=POOL_64E9_ID):
    a0, a1 = (-100, 100) if zfo else (100, -100)
    w = lambda v: (v % (1 << 256)).to_bytes(32, "big").hex()
    data = (
        "0x"
        + w(a0)
        + w(a1)
        + hex(4113921198654034019224082)[2:].zfill(64)
        + hex(3910736539112028)[2:].zfill(64)
        + w(-197325)
        + hex(fee)[2:].zfill(64)
    )
    return {
        "address": "0x8366a39cc670b4001a1121b8f6a443a643e40951",
        "topics": [SWAP_TOPIC, pid, "0x000000000000000000000000742a5a4734c8fd002c7d0a4a6c868873cb34718d"],
        "data": data,
        "blockNumber": hex(block),
        "logIndex": hex(idx),
        "transactionHash": "0xabc%d" % idx,
    }


def _pipe_64e9(pid=POOL_64E9_ID):
    model = Hook64e9Model()
    model.init_pool(pid, fee_pips=100, b_bps=1, enabled=True)
    reg = V4HookModelRegistry(frozenset([HOOK_64E9]))
    reg.models[HOOK_64E9] = model
    meta = {
        "pool": pid,
        "pool_id": pid,
        "is_v4": True,
        "hooks": HOOK_64E9,
        "fee": 0x800000,
        "token0": "0x01",
        "token1": "0x02",
        "hook_model": HOOK_64E9,
        "hook_model_instance": model,
    }
    cfg = PipelineConfig(v4_hook_models=frozenset([HOOK_64E9]), hook_model_registry=reg)
    return model, SignalPipeline(watchlist={pid: meta}, client=MagicMock(), writer=MagicMock(), config=cfg)


def test_W1_F_update_uses_stale_other_direction_fee():
    """zfo swap with fee 300, then ofz swap with fee 700: the model's F must be 700 (latest Swap fee)."""
    model, pipe = _pipe_64e9()
    pipe.handle_log(_swap_log(True, 300, 101, 1), 1)
    assert model.pools[POOL_64E9_ID].fee_pips == 300
    pipe.handle_log(_swap_log(False, 700, 102, 1), 2)
    assert model.pools[POOL_64E9_ID].fee_pips == 700


def test_W1b_ofz_only_then_zfo_then_ofz():
    model, pipe = _pipe_64e9()
    pipe.handle_log(_swap_log(False, 300, 101, 1), 1)
    pipe.handle_log(_swap_log(True, 700, 102, 1), 2)
    pipe.handle_log(_swap_log(False, 900, 103, 1), 3)
    assert model.pools[POOL_64E9_ID].fee_pips == 900


def test_W2_and_A1_production_client_with_call_raw():
    """Real JsonRpcHttpClient shape with fake in-memory transport must succeed and initialize trusted pool."""
    import json
    from tools.shadow.provider import JsonRpcHttpClient, ProviderConfig

    client = JsonRpcHttpClient(ProviderConfig(http_url="http://127.0.0.1:9/"), keepalive=True)
    assert not hasattr(client, "eth_call") and not hasattr(client, "call") and not callable(client)
    assert hasattr(client, "call_raw")

    def fake_post(body):
        req = json.loads(body.decode("utf-8"))
        assert req["method"] == "eth_call"
        raw_res = "0x" + (100).to_bytes(32, "big").hex() + (1).to_bytes(32, "big").hex() + (1).to_bytes(32, "big").hex()
        resp = {"jsonrpc": "2.0", "id": req["id"], "result": raw_res}
        return {"status": 200, "data": json.dumps(resp).encode("utf-8")}

    client._post_keepalive = fake_post

    reg = V4HookModelRegistry(frozenset([HOOK_64E9]))
    counts = bootstrap_hook_models(reg, {POOL_64E9_ID: {"is_v4": True, "hooks": HOOK_64E9}}, client)
    assert client.request_count == 1
    assert counts == {}
    assert reg.get_model(HOOK_64E9).is_trusted(POOL_64E9_ID)


def test_W2b_call_raw_only_client():
    class C:
        def call_raw(self, method, params):
            return {
                "ok": True,
                "result": "0x"
                + (100).to_bytes(32, "big").hex()
                + (1).to_bytes(32, "big").hex()
                + (1).to_bytes(32, "big").hex(),
            }

    reg = V4HookModelRegistry(frozenset([HOOK_64E9]))
    bootstrap_hook_models(reg, {POOL_64E9_ID: {"is_v4": True, "hooks": HOOK_64E9}}, C())
    assert reg.get_model(HOOK_64E9).is_trusted(POOL_64E9_ID)


def test_W3_e5e7_effective_fee_ignores_pool_fee_with_real_poolstate():
    from tools.shadow.amm_state import PoolState

    m = HookE5e7Model()
    m.init_pool(POOL_E5E7_ID, creator_bps=100, hook_fee_bps=100)
    st = PoolState(
        pool=POOL_E5E7_ID,
        venue="v4",
        pair=("a", "b"),
        price=1.0,
        block_number=1,
        log_index=0,
        tx_hash="0x0",
        updated_local_monotonic_ns=0,
        updated_wall_utc=0.0,
        sqrt_price_x96=1,
        tick=0,
        liquidity=1,
    )
    st.v4_swap_fee_zfo = 3000
    assert not hasattr(st, "lp_fee")
    assert m.effective_fee_bps(POOL_E5E7_ID, True, st) == 230.0


def test_W4_e5e7_hookfeebps_read_failure_fail_closed():
    reg = V4HookModelRegistry(frozenset([HOOK_E5E7]))
    cfg = "0x" + "".join((0).to_bytes(32, "big").hex() for _ in range(13))

    class C:
        def eth_call(self, tx, blk):
            return cfg if tx["data"].startswith("0xad091230") else "0x"

    pid = POOL_E5E7_ID
    bootstrap_hook_models(reg, {pid: {"is_v4": True, "hooks": HOOK_E5E7}}, C())
    assert not reg.get_model(HOOK_E5E7).is_trusted(pid)


def test_W5_refresh_methods_exist():
    import tools.shadow.v4_hook_models as hm

    assert hasattr(hm.Hook64e9Model, "refresh")
    assert hasattr(hm.HookE5e7Model, "refresh")
    assert hasattr(hm.V4HookModelRegistry, "refresh")


def test_R01_64e9_bootstrap_decodes_f_and_b_correctly():
    """Kills R01: 64e9 bootstrap must not swap F and b."""
    raw = "0x" + (100).to_bytes(32, "big").hex() + (2).to_bytes(32, "big").hex() + (1).to_bytes(32, "big").hex()

    class C:
        def eth_call(self, tx, blk):
            return raw

    reg = V4HookModelRegistry(frozenset([HOOK_64E9]))
    bootstrap_hook_models(reg, {POOL_64E9_ID: {"is_v4": True, "hooks": HOOK_64E9}}, C())
    m = reg.get_model(HOOK_64E9)
    assert m.pools[POOL_64E9_ID].fee_pips == 100
    assert m.pools[POOL_64E9_ID].b_bps == 2


def test_R02_64e9_bootstrap_enabled_word():
    """Kills R02: enabled must come from word 2, not word 1."""
    # word 0 = 100 (F), word 1 = 5 (b != 0), word 2 = 0 (enabled = False)
    raw = "0x" + (100).to_bytes(32, "big").hex() + (5).to_bytes(32, "big").hex() + (0).to_bytes(32, "big").hex()

    class C:
        def eth_call(self, tx, blk):
            return raw

    reg = V4HookModelRegistry(frozenset([HOOK_64E9]))
    bootstrap_hook_models(reg, {POOL_64E9_ID: {"is_v4": True, "hooks": HOOK_64E9}}, C())
    m = reg.get_model(HOOK_64E9)
    assert not m.is_trusted(POOL_64E9_ID)
    assert m.pools[POOL_64E9_ID].untrusted_reason == "HOOK_DISABLED"

    # Also test refresh directly
    m2 = Hook64e9Model()
    m2.init_pool(POOL_64E9_ID, 100, 1, True)
    ok = m2.refresh(POOL_64E9_ID, C())
    assert not ok
    assert not m2.is_trusted(POOL_64E9_ID)
    assert m2.pools[POOL_64E9_ID].untrusted_reason == "HOOK_DISABLED"


def test_R03_e5e7_creator_bps_word7():
    """Kills R03: creatorBps must be decoded from word 7, not word 6."""
    words = [0] * 13
    words[6] = 999
    words[7] = 250
    raw_cfg = "0x" + "".join(w.to_bytes(32, "big").hex() for w in words)
    raw_fee = "0x" + (100).to_bytes(32, "big").hex()

    class C:
        def eth_call(self, tx, blk):
            return raw_cfg if tx["data"].startswith("0xad091230") else raw_fee

    reg = V4HookModelRegistry(frozenset([HOOK_E5E7]))
    bootstrap_hook_models(reg, {POOL_E5E7_ID: {"is_v4": True, "hooks": HOOK_E5E7}}, C())
    m = reg.get_model(HOOK_E5E7)
    assert m.pools[POOL_E5E7_ID].creator_bps == 250

    # Also test refresh directly
    m2 = HookE5e7Model()
    m2.init_pool(POOL_E5E7_ID, 0, 0)
    ok = m2.refresh(POOL_E5E7_ID, C())
    assert ok
    assert m2.pools[POOL_E5E7_ID].creator_bps == 250


def test_R04_R05_selectors():
    """Kills R04, R05: selector constants check."""
    from tools.shadow.v4_hook_models import SEL_07EF2190, SEL_HOOK_FEE_BPS

    assert SEL_07EF2190 == "0x07ef2190"
    assert SEL_HOOK_FEE_BPS == "0xea26abcf"


def test_R06_update_fee_range_guard():
    """Kills R06: update_fee must reject fee_pips >= 1_000_000."""
    m = Hook64e9Model()
    m.init_pool(POOL_64E9_ID, 100, 1, True)
    m.update_fee(POOL_64E9_ID, 1_500_000)
    assert m.pools[POOL_64E9_ID].fee_pips == 100


def test_R07_R10_local_quote_quote_one_leg():
    """Kills R07, R10: _quote_one_leg must call hook_model and enforce is_trusted."""
    from tools.shadow.amm_state import PoolState
    from tools.shadow.local_quote import _quote_one_leg
    from tools.shadow.local_state import LocalStateStore, LocalTickWindow

    store = LocalStateStore()
    win = LocalTickWindow()
    win.initialized = True
    win.min_observed_tick = -887272
    win.max_observed_tick = 887272
    win.ticks = {-197340: 1000, -197280: -1000}
    store.windows[POOL_64E9_ID] = win
    st = PoolState(
        pool=POOL_64E9_ID,
        venue="v4",
        pair=("a", "b"),
        price=1.0,
        block_number=100,
        log_index=1,
        tx_hash="0x0",
        updated_local_monotonic_ns=0,
        updated_wall_utc=0.0,
        sqrt_price_x96=4113921198654034019224082,
        tick=-197325,
        liquidity=3910736539112028,
    )
    m = Hook64e9Model()
    m.init_pool(POOL_64E9_ID, 100, 1, True)
    meta = {
        "pool": POOL_64E9_ID,
        "is_v4": True,
        "hooks": HOOK_64E9,
        "fee": 100,
        "tickSpacing": 60,
        "token0": "0x01",
        "hook_model_instance": m,
    }

    res = _quote_one_leg(meta, st, store.windows, "0x01", 34837889631952, None)
    assert res.ok
    assert res.amount_out == 93911

    # R10: untrusted must fail
    m.set_untrusted(POOL_64E9_ID, "HOOK_DISABLED")
    res_untrusted = _quote_one_leg(meta, st, store.windows, "0x01", 34837889631952, None)
    assert not res_untrusted.ok
    assert res_untrusted.reason == "HOOK_MODEL_UNTRUSTED"

    # R10: test that _quote_one_leg itself enforces is_trusted even if model.quote_leg would return ok
    class FakeBypassModel:
        def is_trusted(self, pid):
            return False

        def quote_leg(self, *args, **kwargs):
            from tools.shadow.local_quote import LocalLegResult
            return LocalLegResult(ok=True, amount_out=999999)

    meta_bypass = dict(meta, hook_model_instance=FakeBypassModel())
    res_bypass = _quote_one_leg(meta_bypass, st, store.windows, "0x01", 34837889631952, None)
    assert not res_bypass.ok
    assert res_bypass.reason == "HOOK_MODEL_UNTRUSTED"


def test_R08_R09_leg_fee_fraction():
    """Kills R08, R09: _leg_fee_fraction must respect hook_model and fail on untrusted."""
    from tools.shadow.amm_state import PoolState
    from tools.shadow.local_quote import _leg_fee_fraction

    m = Hook64e9Model()
    m.init_pool(POOL_64E9_ID, 100, 1, True)
    meta = {"pool": POOL_64E9_ID, "is_v4": True, "hooks": HOOK_64E9, "fee": 100, "hook_model_instance": m}
    st = PoolState(
        pool=POOL_64E9_ID,
        venue="v4",
        pair=("a", "b"),
        price=1.0,
        block_number=1,
        log_index=0,
        tx_hash="0x0",
        updated_local_monotonic_ns=0,
        updated_wall_utc=0.0,
        sqrt_price_x96=1,
        tick=0,
        liquidity=1,
    )
    frac = _leg_fee_fraction(meta, st, True, "0x01", None)
    assert frac == pytest.approx(0.0002)  # (1.0 + 1.0) / 10000 = 0.0002

    # R09: untrusted returns None
    m.set_untrusted(POOL_64E9_ID, "HOOK_DISABLED")
    assert _leg_fee_fraction(meta, st, True, "0x01", None) is None


def test_R11_e5e7_quote_uses_v4_effective_fee_pips():
    """Kills R11: HookE5e7Model.quote_leg must use v4_effective_fee_pips, not fee_pips=0."""
    from tools.shadow.amm_state import PoolState
    from tools.shadow.local_state import LocalTickWindow

    m = HookE5e7Model()
    m.init_pool(POOL_E5E7_ID, creator_bps=0, hook_fee_bps=0)
    st = PoolState(
        pool=POOL_E5E7_ID,
        venue="v4",
        pair=("a", "b"),
        price=1.0,
        block_number=100,
        log_index=1,
        tx_hash="0x0",
        updated_local_monotonic_ns=0,
        updated_wall_utc=0.0,
        sqrt_price_x96=79228162514264337593543950336,
        tick=0,
        liquidity=10**18,
    )
    win = LocalTickWindow()
    win.initialized = True
    win.min_observed_tick = -887272
    win.max_observed_tick = 887272
    win.ticks = {-60: 10**18, 60: -(10**18)}
    meta = {"pool": POOL_E5E7_ID, "is_v4": True, "fee": 3000, "tickSpacing": 60}
    res_fee = m.quote_leg(POOL_E5E7_ID, meta, st, win, True, 10**15, 60)
    assert res_fee.ok

    res_zero = quote_leg_v3_v4(st.sqrt_price_x96, st.tick, st.liquidity, 0, 60, win, True, 10**15)
    assert res_fee.amount_out < res_zero.amount_out


def test_R14_pipeline_hurdle_override_leg_b():
    """Kills R14: hook hurdle override must apply to leg B as well as leg A."""
    from tools.shadow.amm_state import PoolState

    registry = V4HookModelRegistry(frozenset([HOOK_64E9]))
    model = registry.get_model(HOOK_64E9)
    model.init_pool(POOL_64E9_ID, fee_pips=5000, b_bps=1, enabled=True)

    meta_a = {
        "pool": "0xpool_a",
        "pool_id": "0xpool_a",
        "is_v4": False,
        "fee": 30,
        "usd_volume": 10000.0,
        "token0": "0x01",
        "token1": "0x02",
    }
    meta_b = {
        "pool": POOL_64E9_ID,
        "pool_id": POOL_64E9_ID,
        "is_v4": True,
        "hooks": HOOK_64E9,
        "fee": 100,
        "tickSpacing": 60,
        "hook_model": HOOK_64E9,
        "hook_model_instance": model,
        "usd_volume": 10000.0,
        "token0": "0x01",
        "token1": "0x02",
    }
    wl = {"0xpool_a": meta_a, POOL_64E9_ID: meta_b}
    cfg = PipelineConfig(
        v4_hook_models=frozenset([HOOK_64E9]),
        hook_model_registry=registry,
        min_pool_usd_volume=1000.0,
    )
    pipe = SignalPipeline(watchlist=wl, client=MagicMock(), writer=MagicMock(), config=cfg)

    state_a = PoolState(
        pool="0xpool_a",
        venue="v3",
        pair=("0x01", "0x02"),
        price=1.00,
        block_number=100,
        log_index=1,
        tx_hash="0x0",
        updated_local_monotonic_ns=1000,
        updated_wall_utc=1000.0,
        sqrt_price_x96=1,
        tick=0,
        liquidity=1,
    )
    state_b = PoolState(
        pool=POOL_64E9_ID,
        venue="v4",
        pair=("0x01", "0x02"),
        price=1.05,
        block_number=100,
        log_index=1,
        tx_hash="0x0",
        updated_local_monotonic_ns=1000,
        updated_wall_utc=1000.0,
        sqrt_price_x96=1,
        tick=0,
        liquidity=1,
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

    assert captured_kwargs.get("fee_a_bps") == 30.0
    assert captured_kwargs.get("fee_b_bps") == 51.0  # (5000 / 100) + 1.0


def test_R16_v4_hooks_nonzero_regular_pool():
    """Kills R16: v4_hooks_nonzero must return True for regular hooked pool without hook_model or hook_tier."""
    meta = {"hooks": "0x1234567890123456789012345678901234567890"}
    assert v4_hooks_nonzero(meta) is True


def test_refresh_timeout_marks_pool_untrusted():
    """Minor 1: pool with age > 2 * refresh_interval must become untrusted."""
    m = Hook64e9Model()
    m.init_pool(POOL_64E9_ID, 100, 1, True, refresh_interval_s=300.0)
    assert m.is_trusted(POOL_64E9_ID)

    now_ns = m.pools[POOL_64E9_ID].last_success_ns + int(601 * 1e9)
    assert not m.is_trusted(POOL_64E9_ID, now_ns=now_ns)
    assert m.get_untrusted_reason(POOL_64E9_ID, now_ns=now_ns) == "HOOK_REFRESH_TIMEOUT"


def test_view_bounds_checking():
    """Minor 3: values exceeding bounds fail-closed."""
    m64 = Hook64e9Model()
    m64.init_pool(POOL_64E9_ID, fee_pips=100, b_bps=10001, enabled=True)
    assert not m64.is_trusted(POOL_64E9_ID)
    assert m64.pools[POOL_64E9_ID].untrusted_reason == "HOOK_VIEW_OUT_OF_BOUNDS"

    me5 = HookE5e7Model()
    me5.init_pool(POOL_E5E7_ID, creator_bps=6000, hook_fee_bps=5000)
    assert not me5.is_trusted(POOL_E5E7_ID)
    assert me5.pools[POOL_E5E7_ID].untrusted_reason == "HOOK_VIEW_OUT_OF_BOUNDS"


def test_order_fee_provenance_records_hook_model():
    """Minor 4: order carries effective fee and hook_model provenance."""
    from tools.shadow.amm_state import PoolState

    registry = V4HookModelRegistry(frozenset([HOOK_64E9]))
    model = registry.get_model(HOOK_64E9)
    model.init_pool(POOL_64E9_ID, fee_pips=100, b_bps=1, enabled=True)

    from tools.radar_full_scanner import USDG_ADDR, WETH_ADDR

    meta_a = {
        "pool": POOL_64E9_ID,
        "pool_id": POOL_64E9_ID,
        "is_v4": True,
        "hooks": HOOK_64E9,
        "fee": 0x800000,
        "tickSpacing": 60,
        "hook_model": HOOK_64E9,
        "hook_model_instance": model,
        "usd_volume": 10000.0,
        "token0": WETH_ADDR,
        "token1": USDG_ADDR,
    }
    meta_b = {
        "pool": "0xpool_b",
        "pool_id": "0xpool_b",
        "is_v4": False,
        "fee": 30,
        "usd_volume": 10000.0,
        "token0": WETH_ADDR,
        "token1": USDG_ADDR,
    }
    wl = {POOL_64E9_ID: meta_a, "0xpool_b": meta_b}
    cfg = PipelineConfig(
        v4_hook_models=frozenset([HOOK_64E9]),
        hook_model_registry=registry,
        min_pool_usd_volume=1000.0,
        eth_price_usd=2500.0,
        base_fee_wei=1_000_000_000,
    )
    pipe = SignalPipeline(watchlist=wl, client=MagicMock(), writer=MagicMock(), config=cfg)
    pipe._local2_mode = False

    state_a = PoolState(
        pool=POOL_64E9_ID,
        venue="v4",
        pair=(WETH_ADDR, USDG_ADDR),
        price=1.00,
        block_number=100,
        log_index=1,
        tx_hash="0x0",
        updated_local_monotonic_ns=1000,
        updated_wall_utc=1000.0,
        sqrt_price_x96=1,
        tick=0,
        liquidity=1,
    )
    state_b = PoolState(
        pool="0xpool_b",
        venue="v3",
        pair=(WETH_ADDR, USDG_ADDR),
        price=1.10,
        block_number=100,
        log_index=1,
        tx_hash="0x0",
        updated_local_monotonic_ns=1000,
        updated_wall_utc=1000.0,
        sqrt_price_x96=1,
        tick=0,
        liquidity=1,
    )

    captured_extra = {}
    orig_finalize = pipe._finalize_quote_result

    def mock_finalize(*args, **kwargs):
        captured_extra.update(kwargs.get("record_extra") or {})
        return orig_finalize(*args, **kwargs)

    pipe._finalize_quote_result = mock_finalize

    pipe._try_signal(state_a, state_b, {"blockNumber": 100, "data": "0x", "logIndex": "0x1"})

    assert captured_extra.get("fee_source_cheap") == "hook_model"
    assert captured_extra.get("fee_status_cheap") == "VERIFIED"
    assert captured_extra.get("fee_bps_cheap") == 2  # (100 / 100) + 1 = 2


def test_cli_v4_hook_model_refresh_validation():
    """Minor 1: CLI validation for --v4-hook-model-refresh-s."""
    from tools.shadow.runner import build_parser, validate_prescreen_args

    p = build_parser()
    base_args = [
        "--registry-file", "data/pool_registry.json",
        "--liquidity-state-file", "data/liquidity_state.json",
        "--max-runtime-seconds", "10",
        "--out", "/tmp/out.jsonl",
        "--cu-budget", "100",
    ]
    # Out of range low
    args_low = p.parse_args(base_args + ["--v4-hook-model-refresh-s", "29"])
    with pytest.raises(SystemExit):
        validate_prescreen_args(p, args_low)
    # Out of range high
    args_high = p.parse_args(base_args + ["--v4-hook-model-refresh-s", "3601"])
    with pytest.raises(SystemExit):
        validate_prescreen_args(p, args_high)
    # Valid
    args_ok = p.parse_args(base_args + ["--v4-hook-model-refresh-s", "120"])
    validate_prescreen_args(p, args_ok)
    assert args_ok.v4_hook_model_refresh_s == 120.0


def test_R15_pipeline_f_update_fallback_prefers_zfo():
    """Kills R15: when log has no full calldata, fallback fee update prefers zfo over ofz."""
    from tools.shadow.amm_state import PoolState

    model, pipe = _pipe_64e9()
    short_log = {
        "address": "0x8366a39cc670b4001a1121b8f6a443a643e40951",
        "topics": [SWAP_TOPIC, POOL_64E9_ID, "0x000000000000000000000000742a5a4734c8fd002c7d0a4a6c868873cb34718d"],
        "data": "0x",
        "blockNumber": "0x100",
        "logIndex": "0x1",
        "transactionHash": "0xabc",
    }
    st = PoolState(
        pool=POOL_64E9_ID,
        venue="v4",
        pair=("0x01", "0x02"),
        price=1.0,
        block_number=0x100,
        log_index=1,
        tx_hash="0xabc",
        updated_local_monotonic_ns=0,
        updated_wall_utc=0.0,
        sqrt_price_x96=1,
        tick=0,
        liquidity=1,
    )
    st.v4_swap_fee_zfo = 300
    st.v4_swap_fee_ofz = 700
    monkey = pytest.MonkeyPatch()
    monkey.setattr(pipe.store, "update_from_log", lambda *args, **kwargs: st)
    try:
        pipe.handle_log(short_log, 1)
    finally:
        monkey.undo()
    # Fallback must prefer zfo (300) over ofz (700)
    assert model.pools[POOL_64E9_ID].fee_pips == 300


def test_R20_e5e7_bootstrap_exception_untrusted():
    """Kills R20: exception during bootstrap marks pool untrusted, does not initialize trusted."""
    class FailClient:
        def eth_call(self, tx, blk):
            raise RuntimeError("rpc network failure")

    reg = V4HookModelRegistry(frozenset([HOOK_E5E7]))
    counts = bootstrap_hook_models(reg, {POOL_E5E7_ID: {"is_v4": True, "hooks": HOOK_E5E7}}, FailClient())
    assert counts.get("HOOK_VIEW_READ_FAILED") == 1
    m = reg.get_model(HOOK_E5E7)
    assert not m.is_trusted(POOL_E5E7_ID)
    assert m.pools[POOL_E5E7_ID].untrusted_reason == "HOOK_VIEW_READ_FAILED"


def test_periodic_hook_model_refresh_advancing_clock_keeps_pool_trusted():
    """B1: Advancing fake clock across multiple refresh intervals calls refresh and keeps pool trusted."""
    import asyncio
    from tools.shadow.runner import _periodic_hook_model_refresh

    m = Hook64e9Model()
    t0_ns = 1_000_000_000
    m.init_pool(POOL_64E9_ID, 100, 1, True, refresh_interval_s=30.0, now_ns=t0_ns)
    reg = V4HookModelRegistry(frozenset([HOOK_64E9]))
    reg.models[HOOK_64E9] = m
    wl = {POOL_64E9_ID: {"is_v4": True, "hooks": HOOK_64E9}}

    # At 59s: trusted; at 61s: without refresh, untrusted
    assert m.is_trusted(POOL_64E9_ID, now_ns=t0_ns + int(59 * 1e9))
    assert not m.is_trusted(POOL_64E9_ID, now_ns=t0_ns + int(61 * 1e9))
    # Re-init for the loop
    m.init_pool(POOL_64E9_ID, 100, 1, True, refresh_interval_s=30.0, now_ns=t0_ns)

    class FakeClient:
        call_count = 0
        def call_raw(self, method, params, **kw):
            FakeClient.call_count += 1
            return {"ok": True, "result": "0x" + (150).to_bytes(32, "big").hex() + (2).to_bytes(32, "big").hex() + (1).to_bytes(32, "big").hex()}
        def eth_call(self, tx, blk="latest"):
            FakeClient.call_count += 1
            return "0x" + (150).to_bytes(32, "big").hex() + (2).to_bytes(32, "big").hex() + (1).to_bytes(32, "big").hex()

    client = FakeClient()
    stop_event = asyncio.Event()

    current_ns = [t0_ns]
    durations_slept = []

    async def fake_sleep(duration):
        if FakeClient.call_count >= 3:
            stop_event.set()
            return
        durations_slept.append(duration)
        current_ns[0] += int(duration * 1e9)

    async def run_test():
        await _periodic_hook_model_refresh(
            hook_model_registry=reg,
            watchlist=wl,
            client=client,
            refresh_interval_s=30.0,
            stop_event=stop_event,
            now_fn=lambda: current_ns[0],
            sleep_fn=fake_sleep,
        )

    asyncio.run(run_test())

    # 1. 3 cycles slept with exact 30.0s interval
    assert durations_slept == [30.0, 30.0, 30.0]
    # 2. Refresh was called on each cycle
    assert client.call_count == 3
    # 3. Clock is now at t0 + 90s, well beyond 2 * 30s = 60s
    assert current_ns[0] == t0_ns + int(90 * 1e9)
    # 4. Pool is STILL trusted because refresh was called!
    assert m.is_trusted(POOL_64E9_ID, now_ns=current_ns[0])
    assert m.pools[POOL_64E9_ID].fee_pips == 150
    assert m.pools[POOL_64E9_ID].b_bps == 2

    # 5. Single failure test: failed refresh does NOT clear existing trusted parameters
    class FailOnceClient:
        def eth_call(self, tx, blk="latest"):
            return "0x"  # invalid / failure

    failures = reg.refresh(wl, FailOnceClient(), now_ns=current_ns[0] + int(5 * 1e9))
    assert failures == {POOL_64E9_ID: 1}
    # Parameters and trust NOT cleared
    assert m.is_trusted(POOL_64E9_ID, now_ns=current_ns[0] + int(5 * 1e9))
    assert m.pools[POOL_64E9_ID].fee_pips == 150

    # 6. Exceeding 2x interval without refresh becomes untrusted
    assert not m.is_trusted(POOL_64E9_ID, now_ns=current_ns[0] + int(61 * 1e9))
    assert m.get_untrusted_reason(POOL_64E9_ID, now_ns=current_ns[0] + int(61 * 1e9)) == "HOOK_REFRESH_TIMEOUT"


def test_run_session_schedules_hook_model_refresh(tmp_path):
    """B1: run_session schedules _periodic_hook_model_refresh with correct refresh_interval_s (kills M26, M27)."""
    from unittest.mock import patch
    import tools.shadow.runner as runner_mod
    from types import SimpleNamespace

    parser = runner_mod.build_parser()
    args = parser.parse_args([
        "--registry-file", "data/pool_registry.json",
        "--liquidity-state-file", "data/liquidity_state.json",
        "--out", str(tmp_path / "out.jsonl"),
        "--max-runtime-seconds", "10",
        "--cu-budget", "100",
        "--v4-hook-models", HOOK_64E9,
        "--v4-hook-model-refresh-s", "120.0",
    ])

    wl = {
        POOL_64E9_ID: {
            "pool": POOL_64E9_ID,
            "pool_id": POOL_64E9_ID,
            "is_v4": True,
            "hooks": HOOK_64E9,
            "venue": "v4",
            "token0": "0x1111111111111111111111111111111111111111",
            "token1": "0x2222222222222222222222222222222222222222",
            "fee": 100,
        }
    }

    class FakeFeed:
        message_counts = {}

        def __init__(self, *args, **kwargs):
            self.message_counts = {}

        async def run_forever(self, max_runtime_seconds=None):
            return

        def is_alive(self):
            return True

        def stats(self):
            return {}

        def health(self):
            return {"healthy": True}

        def pool_pushes_summary(self):
            return {}

    class FakeClient:
        request_count = 0
        def stats(self):
            return {}
        def call_raw(self, method, params, **kw):
            return {"ok": True, "result": "0x" + (100).to_bytes(32, "big").hex() + (1).to_bytes(32, "big").hex() + (1).to_bytes(32, "big").hex()}
        def eth_call(self, tx, blk="latest"):
            return "0x" + (100).to_bytes(32, "big").hex() + (1).to_bytes(32, "big").hex() + (1).to_bytes(32, "big").hex()

    scheduled_calls = []

    async def mock_periodic(*a, **kw):
        scheduled_calls.append((a, kw))
        return

    with patch.object(runner_mod, "build_runtime_watchlist", return_value=(wl, {"after_prune": {"pricing_ref_pools": 1}})), \
         patch.object(runner_mod, "load_v2_fee_table", return_value={}), \
         patch.object(runner_mod, "load_default_gas_estimate", return_value=(150000, "default")), \
         patch.object(runner_mod, "load_provider_config", return_value=SimpleNamespace(ws_url="ws://127.0.0.1:8546")), \
         patch.object(runner_mod, "JsonRpcHttpClient", return_value=FakeClient()), \
         patch.object(runner_mod.tax_cache_mod, "load_cache", return_value={}), \
         patch.object(runner_mod.tax_cache_mod, "inspect_cache", return_value={
             "resolved_path": "cache.json", "exists": True, "entry_count": 1,
             "rule_version": "v1", "newest_entry_age_s": 1, "oldest_entry_age_s": 1,
             "missing_or_empty": False,
         }), \
         patch.object(runner_mod, "WsFeedRunner", FakeFeed), \
         patch.object(runner_mod, "_periodic_hook_model_refresh", side_effect=mock_periodic):
        rc = runner_mod.run_session(args)
        assert rc == 0

    # Must have been scheduled exactly once
    assert len(scheduled_calls) == 1, "Periodic refresh was not scheduled in run_session (kills M26)"
    call_args, call_kw = scheduled_calls[0]
    interval_passed = call_kw.get("refresh_interval_s")
    assert interval_passed == 120.0, f"refresh_interval_s={interval_passed}, expected 120.0 (kills M27)"


def test_hook_model_refresh_not_called_in_log_hot_path():
    """B1: hook model refresh must not be called synchronously in handle_log hot path (kills M28)."""
    from unittest.mock import MagicMock

    reg = V4HookModelRegistry(frozenset([HOOK_64E9]))
    m = Hook64e9Model()
    m.init_pool(POOL_64E9_ID, 100, 1, True)
    reg.models[HOOK_64E9] = m

    meta = {
        "pool": POOL_64E9_ID, "pool_id": POOL_64E9_ID, "is_v4": True, "hooks": HOOK_64E9, "fee": 100,
        "token0": "0x01", "token1": "0x02",
        "hook_model": HOOK_64E9, "hook_model_instance": m,
    }
    cfg = PipelineConfig(v4_hook_models=frozenset([HOOK_64E9]), hook_model_registry=reg)
    client = MagicMock()
    pipe = SignalPipeline(watchlist={POOL_64E9_ID: meta}, client=client, writer=MagicMock(), config=cfg)

    # Spy/mock registry.refresh
    reg.refresh = MagicMock(side_effect=RuntimeError("refresh must not run on hot path!"))

    log = {
        "address": POOL_64E9_ID,
        "blockNumber": 100,
        "logIndex": 1,
        "topics": ["0x1c411e9a96e071241c2f21f7726b17ae89e3cab4c78be50e062b03a9fffbbad1"],
        "data": "0x" + (1000).to_bytes(32, "big").hex() + (2000).to_bytes(32, "big").hex(),
    }
    pipe.handle_log(log, 1000)
    assert reg.refresh.call_count == 0, "registry.refresh was called synchronously in handle_log (kills M28)"



