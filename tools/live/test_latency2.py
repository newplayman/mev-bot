"""Tests for latency2 optimizations:
1. Gas price stale-ok cache window (--gas-price-stale-ok-s)
2. Zero-RPC await-head wake-up in event mode (--await-head-mode event)
3. Latency trace gas_price_age_s recording and maxFee calculation invariance
4. Equivalence and fail-safe fallback behavior
"""
from __future__ import annotations

import dataclasses
import math
import os
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional
from unittest import mock

import pytest

from tools.live import _live_run_test_support as S
from tools.live import live_runner as lr
from tools.live import live_submitter as ls
from tools.live import latency_trace


# ===========================================================================
# 1. Config validation tests
# ===========================================================================
def test_config_validation_gas_price_stale_ok(tmp_path: Path) -> None:
    env = S.Env(tmp_path)
    base_cfg = env.cfg("simulate")

    # default 0.0 is valid
    assert base_cfg.gas_price_stale_ok_s == 0.0
    lr.validate_config(base_cfg)

    # valid range: 0.0 or 1.0 <= v <= 15.0
    lr.validate_config(dataclasses.replace(base_cfg, gas_price_stale_ok_s=1.0))
    lr.validate_config(dataclasses.replace(base_cfg, gas_price_stale_ok_s=5.0))
    lr.validate_config(dataclasses.replace(base_cfg, gas_price_stale_ok_s=15.0))

    # invalid: outside range
    with pytest.raises(lr.ConfigError, match="--gas-price-stale-ok-s must be 0"):
        lr.validate_config(dataclasses.replace(base_cfg, gas_price_stale_ok_s=0.5))
    with pytest.raises(lr.ConfigError, match="--gas-price-stale-ok-s must be 0"):
        lr.validate_config(dataclasses.replace(base_cfg, gas_price_stale_ok_s=16.0))
    with pytest.raises(lr.ConfigError, match="--gas-price-stale-ok-s must be 0"):
        lr.validate_config(dataclasses.replace(base_cfg, gas_price_stale_ok_s=-1.0))

    # invalid: non-number, bool, nan, inf
    with pytest.raises(lr.ConfigError, match="--gas-price-stale-ok-s must be a finite number"):
        lr.validate_config(dataclasses.replace(base_cfg, gas_price_stale_ok_s=True))
    with pytest.raises(lr.ConfigError, match="--gas-price-stale-ok-s must be a finite number"):
        lr.validate_config(dataclasses.replace(base_cfg, gas_price_stale_ok_s=float("nan")))
    with pytest.raises(lr.ConfigError, match="--gas-price-stale-ok-s must be a finite number"):
        lr.validate_config(dataclasses.replace(base_cfg, gas_price_stale_ok_s=float("inf")))


# ===========================================================================
# 2. Gas price stale-ok in-window usage and async background refresh
# ===========================================================================
def test_gas_price_stale_ok_in_window_served_and_async_refresh_triggered(tmp_path: Path) -> None:
    env = S.Env(tmp_path)
    clock = ls.SimClock(mono=100.0, epoch=1_800_000_000.0)
    node = S.FakeNode(block=77_000_000, gas_price=20_000_000_000)
    node.clock = clock

    r = env.runner(
        "refuse",
        node=node,
        clock=clock,
        gas_price_cache="background",
        gas_price_stale_ok_s=5.0,
    )
    cache = r._bg_gas_price_cache
    assert cache is not None
    cache.reader = ls.Reader(node)

    # Populate cache at mono=100.0 with 25 Gwei
    with cache._lock:
        cache._gas_price = 25_000_000_000
        cache._stamp = 100.0

    # Advance clock to mono=103.0 (age = 3.0s, which is > TTL 2.0s and <= stale_ok 5.0s)
    clock.advance(3.0)
    assert cache.age_s() == pytest.approx(3.0)

    # Initial calls count to node for eth_gasPrice
    initial_gp_calls = len([c for c in node.calls if c["method"] == "eth_gasPrice"])

    refresh_started = threading.Event()
    refresh_allow = threading.Event()
    real_refresh = cache.refresh

    def controlled_refresh() -> Optional[int]:
        refresh_started.set()
        refresh_allow.wait(timeout=2.0)
        return real_refresh()

    cache.refresh = controlled_refresh  # type: ignore[assignment]

    # Hot-path call to _gas_price
    gp = r._gas_price()
    assert gp == 25_000_000_000
    assert r.m.gas_price_stale_served == 1
    assert r.m.stale_served == 1
    assert r.m.gas_price_sync_fallback == 0
    assert r._last_gas_price_age_s == pytest.approx(3.0)

    # Hot path did NOT make a synchronous RPC call
    post_gp_calls = len([c for c in node.calls if c["method"] == "eth_gasPrice"])
    assert post_gp_calls == initial_gp_calls

    # Now let background refresh complete
    assert refresh_started.wait(timeout=1.0) is True
    refresh_allow.set()
    time.sleep(0.1)
    final_gp_calls = len([c for c in node.calls if c["method"] == "eth_gasPrice"])
    assert final_gp_calls >= initial_gp_calls + 1


def test_gas_price_stale_ok_dedupes_async_refresh_queue(tmp_path: Path) -> None:
    env = S.Env(tmp_path)
    clock = ls.SimClock(mono=100.0, epoch=1_800_000_000.0)
    node = S.FakeNode(block=77_000_000, gas_price=20_000_000_000)
    node.clock = clock

    r = env.runner(
        "refuse",
        node=node,
        clock=clock,
        gas_price_cache="background",
        gas_price_stale_ok_s=5.0,
    )
    cache = r._bg_gas_price_cache
    assert cache is not None

    with cache._lock:
        cache._gas_price = 25_000_000_000
        cache._stamp = 100.0
    clock.advance(3.0)

    # Block the background refresh worker to test deduping while in-flight
    refresh_event = threading.Event()
    refresh_started = threading.Event()
    real_refresh = cache.refresh
    refresh_count = 0
    refresh_lock = threading.Lock()

    def slow_refresh() -> Optional[int]:
        nonlocal refresh_count
        with refresh_lock:
            refresh_count += 1
        refresh_started.set()
        refresh_event.wait(timeout=2.0)
        return real_refresh()

    cache.refresh = slow_refresh  # type: ignore[assignment]

    # Trigger first time: should start thread
    t1_started = cache.trigger_refresh_async()
    assert t1_started is True
    assert refresh_started.wait(timeout=1.0) is True

    # While first is running, another call must NOT queue or start a second thread
    t2_started = cache.trigger_refresh_async()
    assert t2_started is False

    t3_started = cache.trigger_refresh_async()
    assert t3_started is False

    # Unblock
    refresh_event.set()
    time.sleep(0.1)
    with refresh_lock:
        assert refresh_count == 1


# ===========================================================================
# 3. Gas price over-window falls back to synchronous RPC (fail-safe)
# ===========================================================================
def test_gas_price_over_window_sync_fallback(tmp_path: Path) -> None:
    env = S.Env(tmp_path)
    clock = ls.SimClock(mono=100.0, epoch=1_800_000_000.0)
    node = S.FakeNode(block=77_000_000, gas_price=33_000_000_000)
    node.clock = clock

    r = env.runner(
        "refuse",
        node=node,
        clock=clock,
        gas_price_cache="background",
        gas_price_stale_ok_s=5.0,
    )
    cache = r._bg_gas_price_cache
    assert cache is not None

    with cache._lock:
        cache._gas_price = 20_000_000_000
        cache._stamp = 100.0

    # Advance clock to mono=106.0 (age = 6.0s > stale_ok 5.0s)
    clock.advance(6.0)
    assert cache.age_s() == pytest.approx(6.0)

    initial_gp_calls = len([c for c in node.calls if c["method"] == "eth_gasPrice"])

    gp = r._gas_price()
    # Must have performed sync read and returned new value
    assert gp == 33_000_000_000
    assert r.m.gas_price_cache_stale_fallbacks == 1
    assert r.m.gas_price_sync_fallback == 1
    assert r.m.gas_price_stale_served == 0
    assert r._last_gas_price_age_s == 0.0

    post_gp_calls = len([c for c in node.calls if c["method"] == "eth_gasPrice"])
    assert post_gp_calls == initial_gp_calls + 1


# ===========================================================================
# 4. Refresh failure handling: next order falls back to sync if over-window
# ===========================================================================
def test_refresh_failure_does_not_swallow_staleness(tmp_path: Path) -> None:
    env = S.Env(tmp_path)
    clock = ls.SimClock(mono=100.0, epoch=1_800_000_000.0)
    node = S.FakeNode(block=77_000_000, gas_price=40_000_000_000)
    node.clock = clock

    r = env.runner(
        "refuse",
        node=node,
        clock=clock,
        gas_price_cache="background",
        gas_price_stale_ok_s=5.0,
    )
    cache = r._bg_gas_price_cache
    assert cache is not None

    with cache._lock:
        cache._gas_price = 20_000_000_000
        cache._stamp = 100.0

    clock.advance(3.0)  # age = 3.0s (in window)

    # Simulate refresh failure via reader raising an exception
    cache.reader.call = mock.MagicMock(side_effect=ls.RpcError("MockRpcError"))

    # First order: served stale (age 3.0s)
    gp1 = r._gas_price()
    assert gp1 == 20_000_000_000
    assert r.m.gas_price_stale_served == 1

    t_wait = time.time()
    while time.time() - t_wait < 1.0:
        with cache._lock:
            if cache.refresh_failed >= 1:
                break
        time.sleep(0.01)

    # Cache stamp must NOT have been updated
    with cache._lock:
        assert cache._stamp == 100.0
        assert cache.refresh_failed >= 1

    # Time advances further to mono=106.0 (age = 6.0s > 5.0s)
    clock.advance(3.0)
    # Next order: MUST NOT stay stale forever, must fall back to sync read
    gp2 = r._gas_price()
    assert gp2 == 40_000_000_000
    assert r.m.gas_price_sync_fallback == 1


# ===========================================================================
# 5. Await-head event mode wake-up: 0 RPCs when feed head reaches quote block
# ===========================================================================
def test_await_head_event_mode_zero_rpc_when_feed_head_sufficient(tmp_path: Path) -> None:
    env = S.Env(tmp_path)
    clock = ls.RealClock()
    node = S.FakeNode(block=77_000_000)

    # Provider returns 77_000_000 initially, then 77_000_005 after notify
    provider_head_val = 77_000_000
    def head_prov() -> int:
        return provider_head_val

    r = env.runner(
        "refuse",
        node=node,
        clock=clock,
        live_fast_path=True,
        executor_version="v2",
        v2_guard_replaces_gate=True,
        await_head_mode="event",
        max_head_wait_ms=500.0,
        head_poll_ms=100.0,
        head_provider=head_prov,
    )
    r._note_head(77_000_000)

    # In event mode, when woken up and provider head is sufficient, _head() must NOT be called at all!
    r._head = mock.MagicMock(side_effect=AssertionError("redundant _head call when feed head reached"))  # type: ignore[assignment]

    # Clear calls
    node.calls.clear()

    # Launch background thread to simulate pipeline notifying new head after 30 ms
    def notify_worker() -> None:
        time.sleep(0.03)
        nonlocal provider_head_val
        provider_head_val = 77_000_005
        r.notify_head(77_000_005)

    th = threading.Thread(target=notify_worker)
    th.start()

    head, wait_ms, reached = r._await_head(quote_block=77_000_005, head=77_000_000)
    th.join()

    assert reached is True
    assert head >= 77_000_005
    # The wake-up checked provider head directly: ZERO RPC calls to eth_blockNumber!
    block_rpc_calls = [c for c in node.calls if c["method"] == "eth_blockNumber"]
    assert len(block_rpc_calls) == 0
    assert r.m.head_provider_used >= 1


# ===========================================================================
# 6. Flag off equivalence: when gas_price_stale_ok_s == 0, fallback is immediate
# ===========================================================================
def test_flag_off_equivalence(tmp_path: Path) -> None:
    env = S.Env(tmp_path)
    clock = ls.SimClock(mono=100.0, epoch=1_800_000_000.0)
    node = S.FakeNode(block=77_000_000, gas_price=50_000_000_000)
    node.clock = clock

    # gas_price_stale_ok_s is 0.0 (default off)
    r = env.runner(
        "refuse",
        node=node,
        clock=clock,
        gas_price_cache="background",
        gas_price_stale_ok_s=0.0,
    )
    cache = r._bg_gas_price_cache
    assert cache is not None

    with cache._lock:
        cache._gas_price = 20_000_000_000
        cache._stamp = 100.0

    # Advance clock to mono=102.5 (age = 2.5s > TTL 2.0s)
    clock.advance(2.5)

    # When off, even at age 2.5s, it MUST fall back to sync immediately
    gp = r._gas_price()
    assert gp == 50_000_000_000
    assert r.m.gas_price_stale_served == 0
    assert r.m.gas_price_cache_stale_fallbacks == 1

    # Summary must NOT include stale_ok fields when disabled
    s = r.summary()
    assert "gas_price_stale_ok_s" not in s
    assert "stale_served" not in s
    assert "sync_fallback" not in s


# ===========================================================================
# 7. Latency trace records gas_price_age_s and maxFee calculation invariance
# ===========================================================================
def test_latency_trace_records_gas_price_age_and_max_fee_invariance(tmp_path: Path) -> None:
    env = S.Env(tmp_path)
    clock = ls.SimClock(mono=100.0, epoch=1_800_000_000.0)
    node = S.FakeNode(block=77_000_000, gas_price=20_000_000_000)
    node.clock = clock

    r = env.runner(
        "simulate",
        node=node,
        clock=clock,
        gas_price_cache="background",
        gas_price_stale_ok_s=5.0,
        latency_trace="on",
    )
    cache = r._bg_gas_price_cache
    assert cache is not None
    trace = latency_trace.install(r)

    with cache._lock:
        cache._gas_price = 21_000_000_000
        cache._stamp = 100.0
    clock.advance(3.5)  # age = 3.5s

    # Simulate an order
    order = S.make_order(now=clock.utc_epoch(), order_id="test_ord_age_1", quote_block=77_000_000)
    r.process_order(order)

    # Verify last recorded age
    assert r._last_gas_price_age_s == pytest.approx(3.5)

    # Verify latency trace file contains gas_price_age_s
    trace = getattr(r, "_trace", None)
    assert trace is not None
    trace.flush()
    assert trace.trace_file.exists()
    import json
    rows = [json.loads(ln) for ln in trace.trace_file.read_text().splitlines() if ln.strip()]
    assert len(rows) >= 1
    order_rec = rows[0]
    assert "gas_price_age_s" in order_rec
    assert order_rec["gas_price_age_s"] == pytest.approx(3.5)

    # Verify maxFee calculation invariance: max(1, math.ceil(gas_price * max_fee_multiplier))
    expected_max_fee = max(1, math.ceil(21_000_000_000 * r.cfg.max_fee_multiplier))
    calculated_max_fee = max(1, math.ceil(r._gas_price() * r.cfg.max_fee_multiplier))
    assert calculated_max_fee == expected_max_fee


def test_max_fee_calculation_invariance(tmp_path: Path) -> None:
    env = S.Env(tmp_path)
    clock = ls.SimClock(mono=100.0, epoch=S.NOW + 10.0)
    node = S.FakeNode(block=77_000_000, gas_price=20_000_000_000)
    node.clock = clock

    r = env.runner(
        "refuse",
        node=node,
        clock=clock,
        gas_price_cache="background",
        gas_price_stale_ok_s=5.0,
        max_fee_multiplier=2.0,
    )
    r.startup()
    cache = r._bg_gas_price_cache
    assert cache is not None
    with cache._lock:
        cache._gas_price = 20_000_000
        cache._stamp = clock.monotonic()
    clock.advance(3.0)

    captured_gov_order: List[Any] = []
    orig_eval = r.governor.evaluate
    def capture_evaluate(gov_order: Any, *a: Any, **kw: Any) -> Any:
        captured_gov_order.append(gov_order)
        return orig_eval(gov_order, *a, **kw)
    r.governor.evaluate = capture_evaluate  # type: ignore[assignment]

    order = S.make_order(now=clock.utc_epoch(), quote_block=77_000_000)
    r.process_order(order)

    assert len(captured_gov_order) >= 1
    # maxFee = ceil(20_000_000 * 2.0) = 40_000_000
    assert captured_gov_order[0].gas_price_wei == 40_000_000
