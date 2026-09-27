#!/usr/bin/env python3
"""
tools/test_shadow_ws_fallback.py -- R16-SHADOW0 requirement 7: zero-network
unit tests for tools/shadow/ws_feed.py's GapTracker/FeedController state
machine (WS disconnect -> eth_getLogs fallback -> gap backfill -> resume).
No socket, no asyncio, no `websockets` import -- these are pure, synchronous
objects by design (see ws_feed.py's module docstring).
"""
from __future__ import annotations

from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.shadow.ws_feed import (
    FeedController,
    FeedStatus,
    GapRange,
    GapTracker,
    build_eth_subscribe_params,
    build_get_logs_params,
)


def test_gap_tracker_no_gap_on_contiguous_blocks():
    t = GapTracker()
    t.mark_block_seen(100)
    t.mark_block_seen(101)
    t.mark_block_seen(102)
    assert t.last_confirmed_block == 102
    assert not t.has_open_gap
    assert t.pending_gap_ranges() == []


def test_gap_tracker_detects_a_jump():
    t = GapTracker()
    t.mark_block_seen(100)
    t.mark_block_seen(105)
    assert t.has_open_gap
    assert t.pending_gap_ranges() == [GapRange(101, 104)]
    assert t.last_confirmed_block == 105


def test_gap_tracker_backfill_clears_the_gap():
    t = GapTracker()
    t.mark_block_seen(100)
    t.mark_block_seen(105)
    gap = t.pending_gap_ranges()[0]
    t.mark_gap_backfilled(gap)
    assert not t.has_open_gap
    assert t.backfilled_ranges == [gap]


def test_gap_tracker_ignores_out_of_order_older_blocks():
    t = GapTracker()
    t.mark_block_seen(100)
    t.mark_block_seen(99)  # stale/duplicate, should not move last_confirmed_block backwards
    assert t.last_confirmed_block == 100
    assert not t.has_open_gap


def test_feed_controller_starts_reconnecting_then_goes_live():
    c = FeedController()
    assert c.status == FeedStatus.RECONNECTING
    c.on_ws_connected()
    assert c.status == FeedStatus.WS_LIVE
    assert c.reconnect_attempts == 0


def test_feed_controller_disconnect_increments_attempts_and_backs_off():
    c = FeedController()
    c.on_ws_connected()
    c.on_ws_disconnected()
    assert c.status == FeedStatus.RECONNECTING
    assert c.reconnect_attempts == 1
    first_backoff = c.reconnect_backoff_seconds(base=1.0, cap=30.0)
    c.on_ws_disconnected()
    second_backoff = c.reconnect_backoff_seconds(base=1.0, cap=30.0)
    assert second_backoff >= first_backoff  # exponential backoff never shrinks
    assert second_backoff <= 30.0  # capped


def test_live_inline_jump_no_longer_triggers_synchronous_gap_fill():
    """R18-C3 (H3): a block-number jump between two FILTERED (address+topic)
    log frames while the WS connection stays live is NOT evidence of a
    missed event -- most blocks touch no watched pool at all. This must no
    longer flip the feed into GAP_FILLING or register anything to backfill;
    only a genuine WS disconnect/reconnect does that now (see
    test_feed_controller_reconnect_after_outage_then_backfill below, the
    only scenario that still uses on_block_confirmed's gap-detection
    logic). Routine live traffic goes through note_live_block instead, which
    tracks no gaps at all."""
    c = FeedController()
    c.on_ws_connected()
    c.note_live_block(100)
    assert c.status == FeedStatus.WS_LIVE
    c.note_live_block(105)  # jump while still connected -- NOT treated as a gap
    assert c.status == FeedStatus.WS_LIVE
    assert c.gap_ranges_to_fill() == []
    assert not c.gaps.has_open_gap
    assert c.gaps.last_confirmed_block == 105


def test_feed_controller_reconnect_after_outage_then_backfill():
    c = FeedController()
    c.on_ws_connected()
    c.on_block_confirmed(100)
    c.on_ws_disconnected()
    assert c.status == FeedStatus.RECONNECTING
    # While disconnected, an out-of-band getLogs poll confirms we're now at block 130.
    c.on_block_confirmed(130)
    assert c.gap_ranges_to_fill() == [GapRange(101, 129)]
    c.on_gap_backfilled(GapRange(101, 129))
    c.on_ws_connected()
    assert c.status == FeedStatus.WS_LIVE
    assert not c.gaps.has_open_gap


def test_build_eth_subscribe_params_includes_v4_poolmanager_once():
    params = build_eth_subscribe_params(["0xaaa", "0xbbb"], "0xaaa", ["0xtopic1"])
    addr_filter = params[1]["address"]
    assert addr_filter.count("0xaaa") == 1
    assert "0xbbb" in addr_filter


def test_build_eth_subscribe_params_omits_v4_when_not_needed():
    params = build_eth_subscribe_params(["0xaaa"], None, ["0xtopic1"])
    assert params[1]["address"] == ["0xaaa"]


def test_build_get_logs_params_hex_encodes_block_range():
    params = build_get_logs_params(101, 104, ["0xaaa"], None, ["0xtopic1"])
    assert params[0]["fromBlock"] == hex(101)
    assert params[0]["toBlock"] == hex(104)
