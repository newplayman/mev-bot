#!/usr/bin/env python3
"""
tools/test_shadow_runner_pricing_ref_gate.py -- R19-RU (Q1 review of PR #65):
verifies tools/shadow/runner.py's main() refuses to start (sys.exit(1),
BEFORE opening any provider/network connection) when the final watchlist has
no WETH/USDG or WETH/USDC pricing-reference pool AND --eth-price-usd was not
given -- such a session could never set eth_price_usd, silently failing
every net-profit/tax-USD calculation (MISSING_ETH_PRICE) for its whole run.

Every heavy dependency is monkeypatched (same pattern as
tools/test_shadow_runner_offsetchecker_wiring.py); no real network/websockets.
"""
from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pytest

from tools.shadow import runner as runner_mod


class _FakeWriter:
    def __init__(self, path):
        self.base_path = path
        self.lines_written = 0

    def write(self, order):
        self.lines_written += 1

    def close(self):
        pass


class _RecordingWsFeedRunner:
    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.message_counts = {}

    async def run_forever(self, max_runtime_seconds=None):
        return None

    def health(self):
        return SimpleNamespace(logs_ws_state="WS_LIVE", seconds_since_last_logs_message=0.0)


def _watchlist_report(pricing_ref_pools: int):
    return {
        "watchlist_size": 0, "watchlist_v2_count": 0, "watchlist_v3_count": 0, "watchlist_v4_count": 0,
        "watchlist_mode": "arb-pairs", "prune": None,
        "before_prune": {"watchlist_size": 0, "v2v3_addresses": 0, "v4_pool_ids": 0, "pricing_ref_pools": pricing_ref_pools},
        "after_prune": {"watchlist_size": 0, "v2v3_addresses": 0, "v4_pool_ids": 0, "pricing_ref_pools": pricing_ref_pools},
    }


def _patch_past_watchlist_gate(monkeypatch, tmp_path: Path, pricing_ref_pools: int, block_clock: str = "none"):
    """Stubs everything AFTER the pricing-reference gate too, so a test that
    expects main() to run to completion (the gate does NOT fire) never
    touches real network/websockets either."""
    monkeypatch.setattr(runner_mod, "build_runtime_watchlist", lambda *a, **kw: ({}, _watchlist_report(pricing_ref_pools)))
    monkeypatch.setattr(runner_mod, "watchlist_addresses_for_subscription", lambda wl: ([], False))
    monkeypatch.setattr(runner_mod, "watchlist_v4_pool_ids", lambda wl: [])
    monkeypatch.setattr(runner_mod, "load_provider_config", lambda *a, **kw: SimpleNamespace(ws_url="wss://fake"))
    monkeypatch.setattr(runner_mod, "JsonRpcHttpClient", lambda *a, **kw: SimpleNamespace(request_count=0))
    monkeypatch.setattr(runner_mod, "AtomicRotatingJsonlWriter", lambda path: _FakeWriter(path))
    monkeypatch.setattr(runner_mod, "SeqFeedClient", lambda *a, **kw: None)
    monkeypatch.setattr(runner_mod, "WsFeedRunner", _RecordingWsFeedRunner)
    monkeypatch.setattr(runner_mod, "load_v2_fee_table", lambda *a, **kw: {})
    monkeypatch.setattr(runner_mod.tax_cache_mod, "load_cache", lambda *a, **kw: {"slots": {}, "tax_results": {}, "meta": {}})

    def _fake_asyncio_run(coro):
        coro.close()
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


def _patch_before_watchlist_gate_only(monkeypatch, tmp_path: Path, pricing_ref_pools: int):
    """Stubs ONLY build_runtime_watchlist -- if main() proceeds past the
    pricing-reference gate in this setup, the NEXT call (load_provider_config,
    a real network config loader) would raise/behave unexpectedly, which is
    exactly how a test that expects sys.exit(1) BEFORE that point notices a
    regression that let it slip through."""
    monkeypatch.setattr(runner_mod, "build_runtime_watchlist", lambda *a, **kw: ({}, _watchlist_report(pricing_ref_pools)))
    monkeypatch.setattr(runner_mod, "watchlist_addresses_for_subscription", lambda wl: ([], False))
    monkeypatch.setattr(runner_mod, "watchlist_v4_pool_ids", lambda wl: [])

    argv = [
        "runner.py",
        "--registry-file", str(tmp_path / "registry.json"),
        "--liquidity-state-file", str(tmp_path / "liq.json"),
        "--out", str(tmp_path / "shadow_orders.jsonl"),
        "--max-runtime-seconds", "1",
        "--cu-budget", "100",
    ]
    monkeypatch.setattr(sys, "argv", argv)


def test_no_pricing_ref_pool_and_no_eth_price_flag_exits_nonzero(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    _patch_before_watchlist_gate_only(monkeypatch, tmp_path, pricing_ref_pools=0)
    # load_provider_config is deliberately NOT stubbed here -- if the gate
    # fails to fire, main() would go on to call it (and fail loudly for an
    # UNRELATED reason), which would make a broken gate look like a pass. A
    # real SystemExit(1) must come from the gate itself.
    with pytest.raises(SystemExit) as exc_info:
        runner_mod.main()
    assert exc_info.value.code == 1


def test_no_pricing_ref_pool_but_explicit_eth_price_does_not_exit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    _patch_past_watchlist_gate(monkeypatch, tmp_path, pricing_ref_pools=0)
    argv = list(sys.argv) + ["--eth-price-usd", "2500.0"]
    monkeypatch.setattr(sys, "argv", argv)
    runner_mod.main()  # must not raise SystemExit


def test_pricing_ref_pool_present_does_not_exit_even_without_eth_price_flag(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
):
    _patch_past_watchlist_gate(monkeypatch, tmp_path, pricing_ref_pools=1)
    runner_mod.main()  # must not raise SystemExit
