#!/usr/bin/env python3
"""
tools/test_shadow_runner_offsetchecker_wiring.py -- R18-C6: verifies
tools/shadow/runner.py's main() actually wires seq_feed.OffsetChecker into
the live SeqFeedClient/WsFeedRunner when --block-clock feed is active (and
does NOT construct one otherwise), without any real network/websockets --
every heavy dependency (watchlist build, provider config, HTTP client,
WsFeedRunner, SeqFeedClient, asyncio.run) is monkeypatched to a lightweight
recorder, and the run is stopped immediately after wiring (asyncio.run is
replaced with a no-op) so this test never actually drives an event loop.
"""
from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pytest

from tools.shadow import runner as runner_mod
from tools.shadow.seq_feed import OffsetChecker


class _FakeWriter:
    def __init__(self, path):
        self.base_path = path
        self.lines_written = 0

    def write(self, order):
        self.lines_written += 1

    def close(self):
        pass


class _RecordingSeqFeedClient:
    """Captures the kwargs runner.py constructs it with -- the actual
    assertions this test cares about."""
    last_instance = None

    def __init__(self, on_block=None, on_tx_hashes=None, **kwargs):
        self.on_block = on_block
        self.on_tx_hashes = on_tx_hashes
        self.stats = SimpleNamespace(as_dict=lambda: {})
        _RecordingSeqFeedClient.last_instance = self

    async def run_forever(self, max_runtime_seconds=None):
        return None


class _RecordingWsFeedRunner:
    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.message_counts = {}

    async def run_forever(self, max_runtime_seconds=None):
        return None

    def health(self):
        return SimpleNamespace(logs_ws_state="WS_LIVE", seconds_since_last_logs_message=0.0)


def _patch_common(monkeypatch, tmp_path: Path, block_clock: str):
    _RecordingSeqFeedClient.last_instance = None  # class-level state -- reset between tests
    # R19-RU (Q1 review of PR #65): runner.py now calls build_runtime_watchlist
    # (the single entry point) instead of build_watchlist +
    # prune_watchlist_to_arb_pairs directly -- patch THAT instead.
    # after_prune.pricing_ref_pools=1 keeps the startup fail-loud check (no
    # pricing-reference pool AND no --eth-price-usd) from firing in this
    # test, which is not what it exercises.
    monkeypatch.setattr(
        runner_mod, "build_runtime_watchlist",
        lambda *a, **kw: ({}, {
            "watchlist_size": 0, "watchlist_v2_count": 0, "watchlist_v3_count": 0, "watchlist_v4_count": 0,
            "watchlist_mode": "arb-pairs", "prune": None,
            "before_prune": {"watchlist_size": 0, "v2v3_addresses": 0, "v4_pool_ids": 0, "pricing_ref_pools": 1},
            "after_prune": {"watchlist_size": 0, "v2v3_addresses": 0, "v4_pool_ids": 0, "pricing_ref_pools": 1},
        }),
    )
    monkeypatch.setattr(runner_mod, "watchlist_addresses_for_subscription", lambda wl: ([], False))
    monkeypatch.setattr(runner_mod, "watchlist_v4_pool_ids", lambda wl: [])
    monkeypatch.setattr(
        runner_mod, "load_provider_config",
        lambda *a, **kw: SimpleNamespace(ws_url="wss://fake"),
    )
    monkeypatch.setattr(runner_mod, "JsonRpcHttpClient", lambda *a, **kw: SimpleNamespace(request_count=0))
    monkeypatch.setattr(runner_mod, "AtomicRotatingJsonlWriter", lambda path: _FakeWriter(path))
    monkeypatch.setattr(runner_mod, "SeqFeedClient", _RecordingSeqFeedClient)
    monkeypatch.setattr(runner_mod, "WsFeedRunner", _RecordingWsFeedRunner)
    monkeypatch.setattr(runner_mod, "load_v2_fee_table", lambda *a, **kw: {})
    monkeypatch.setattr(runner_mod.tax_cache_mod, "load_cache", lambda *a, **kw: {"slots": {}, "tax_results": {}, "meta": {}})
    def _fake_asyncio_run(coro):
        coro.close()  # avoid a "coroutine was never awaited" warning
        return None

    monkeypatch.setattr(runner_mod.asyncio, "run", _fake_asyncio_run)

    argv = [
        "runner.py",
        "--registry-file", str(tmp_path / "registry.json"),
        "--liquidity-state-file", str(tmp_path / "liq.json"),
        "--out", str(tmp_path / "shadow_orders.jsonl"),
        "--max-runtime-seconds", "1",
        "--cu-budget", "100",
        "--block-clock", block_clock,
    ]
    monkeypatch.setattr(sys, "argv", argv)


def test_offset_checker_wired_when_block_clock_feed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    _patch_common(monkeypatch, tmp_path, block_clock="feed")
    runner_mod.main()

    seq_client = _RecordingSeqFeedClient.last_instance
    assert seq_client is not None
    assert seq_client.on_tx_hashes is not None
    assert seq_client.on_tx_hashes.__self__.__class__ is OffsetChecker

    offset_checker = seq_client.on_tx_hashes.__self__
    assert offset_checker.jsonl_path == tmp_path / "feed_offset_check.jsonl"


def test_offset_checker_not_wired_when_block_clock_none(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    _patch_common(monkeypatch, tmp_path, block_clock="none")
    runner_mod.main()

    seq_client = _RecordingSeqFeedClient.last_instance
    # --block-clock none never constructs a SeqFeedClient at all.
    assert seq_client is None
    assert not (tmp_path / "feed_offset_check.jsonl").exists()


def test_run_summary_json_written_on_shutdown(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    _patch_common(monkeypatch, tmp_path, block_clock="none")
    runner_mod.main()

    run_summary_path = tmp_path / "run_summary.json"
    assert run_summary_path.exists()
    import json
    data = json.loads(run_summary_path.read_text(encoding="utf-8"))
    assert data["schema_version"] == "r18-run-summary/1.0"
    assert "stats" in data
