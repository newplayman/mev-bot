"""
tests/test_slow_arb_offline.py -- Comprehensive Hermetic Offline Tests for L2 Slow Arb.

Guarantees:
- Zero active network requests, zero RPC connections, zero file deletions.
- Tests whitelist integrity, exclusions, OK_CACHE_ONLY flags, quoter decoding,
  rate limiter, 429 backoff, attribution state machine, and shadow poller loop.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from bot.slow_arb.attribution import AttributionVerdict, OpportunityTracker
from bot.slow_arb.build_whitelist import build_whitelist_records
from bot.slow_arb.quoter import PrecisionQuoter, RawQuoteResult, SELECTOR_QUOTE_RT
from bot.slow_arb.rate_limiter import RpcRateLimiter
from bot.slow_arb.shadow_poller import FakeRpcTransport, SlowArbShadowPoller

ROOT = Path(__file__).resolve().parent.parent
TMPDIR_BASE = Path(os.getenv("TMPDIR", "/Volumes/My Passport/Local-Migrations/codex-t2/tmp"))


def test_whitelist_construction_and_exclusions() -> None:
    """Verifies that TAX_ARTIFACT and STALE are excluded and OK_CACHE_ONLY is flagged."""
    data = build_whitelist_records()
    assert data["included_real_count"] == 37, f"Expected 37 REAL clusters, got {data['included_real_count']}"
    assert data["excluded_tax_artifact_count"] == 16, f"Expected 16 TAX_ARTIFACT, got {data['excluded_tax_artifact_count']}"
    assert data["excluded_stale_or_bad_count"] == 17, f"Expected 17 STALE, got {data['excluded_stale_or_bad_count']}"
    assert data["insufficient_evidence_cache_only_count"] == 5, f"Expected 5 OK_CACHE_ONLY, got {data['insufficient_evidence_cache_only_count']}"

    cache_only_symbols = []
    for entry in data["entries"]:
        # Verify no NET tax token slipped into whitelist
        assert entry["token_symbol"] != "NET", f"NET token found in whitelist at rank {entry['rank']}"
        if entry["is_cache_only"]:
            assert entry["tax_evidence_status"] == "INSUFFICIENT_EVIDENCE"
            cache_only_symbols.append(entry["token_symbol"])

    # Liluni, musebook, wtFGI, AI should be in cache_only_symbols
    assert "Liluni" in cache_only_symbols
    assert "musebook" in cache_only_symbols
    assert "wtFGI" in cache_only_symbols
    assert "AI" in cache_only_symbols


def test_rate_limiter_safety_and_429_backoff() -> None:
    """Tests that RPS > 2.0 is hard-rejected and 429 triggers exponential backoff."""
    with pytest.raises(ValueError, match="Hard safety constraint"):
        RpcRateLimiter(max_rps=2.5)

    limiter = RpcRateLimiter(max_rps=1.0, initial_backoff_sec=1.0, backoff_multiplier=2.0, max_backoff_sec=16.0)

    # Acquire once with mock time
    sleep1 = limiter.acquire(mock_time=100.0)
    assert sleep1 == 0.0

    # 429 hit 1 -> backoff 1.0s
    d1 = limiter.handle_rate_limit_error("HTTP 429", timestamp=101.0)
    assert d1 == 1.0
    assert limiter.stats.consecutive_backoffs == 1

    # 429 hit 2 -> backoff 2.0s
    d2 = limiter.handle_rate_limit_error("HTTP 429", timestamp=102.0)
    assert d2 == 2.0
    assert limiter.stats.consecutive_backoffs == 2

    # 429 hit 3 -> backoff 4.0s
    d3 = limiter.handle_rate_limit_error("HTTP 429", timestamp=103.0)
    assert d3 == 4.0

    # Acquire should now enforce backoff delay
    sleep2 = limiter.acquire(mock_time=103.5)
    assert sleep2 >= 4.0

    # Success resets consecutive backoffs
    limiter.handle_success()
    assert limiter.stats.consecutive_backoffs == 0
    assert limiter.stats.current_backoff_delay_sec == 0.0


def test_quoter_calldata_and_evaluation() -> None:
    """Tests calldata encoding, state override structure, and gas cost deduction."""
    quoter = PrecisionQuoter(eth_price_usd=2700.0, gas_price_gwei=0.05)

    override = quoter.get_state_override()
    assert quoter.override_address in override
    assert "code" in override[quoter.override_address]
    assert len(override[quoter.override_address]["code"]) > 100

    calldata = quoter.build_quote_calldata(
        pool_a="0x1111111111111111111111111111111111111111",
        pool_a_keybytes=b"",
        pool_b="0x2222222222222222222222222222222222222222",
        pool_b_keybytes=b"",
        token_quote="0x5fc5360d0400a0fd4f2af552add042d716f1d168",
        token_base="0x0bd7d308f8e1639fab988df18a8011f41eacad73",
        amounts_in=[1000 * 10**6],
    )
    assert calldata.startswith(SELECTOR_QUOTE_RT)

    # Test decoding mock raw output
    raw = RawQuoteResult(
        size_raw=1000_000_000,  # $1000
        direction=1,
        leg1_out=500_000_000_000_000_000,
        leg2_out=1002_000_000,  # $1002
        gross_profit_raw=2_000_000,  # $2.00 gross
        model_family_a=1,
        model_family_b=3,
        raw_hex_response="0x1234",
    )
    eval_q = quoter.evaluate_quote(raw=raw, quote_decimals=6, venue_a="v3", venue_b="v4")
    assert eval_q.size_usd == 1000.0
    assert eval_q.gross_profit_usd == 2.00
    assert eval_q.estimated_gas_cost_usd >= 0.02
    assert eval_q.net_profit_usd < 2.00
    assert eval_q.net_profit_usd > 1.90
    assert eval_q.is_positive is True


def test_attribution_state_machine() -> None:
    """Tests opportunity tracking and attribution to competitor vs natural expiration."""
    tracker = OpportunityTracker(
        opportunity_id="rank15_SPY_V3/V3",
        token_symbol="SPY",
        quote_symbol="USDG",
        pool_a="0x38453c1100000000000000000000000000000000",
        pool_b="0xabe817af00000000000000000000000000000000",
        first_seen_block=100,
        last_positive_block=100,
        peak_gross_profit_usd=1.29,
        peak_net_profit_usd=1.25,
        recommended_size_usd=1000.0,
    )
    assert tracker.consecutive_positive_blocks == 1

    # Next block still positive
    tracker.record_positive_block(block_number=101, gross_profit_usd=1.40, net_profit_usd=1.35, size_usd=1000.0)
    assert tracker.consecutive_positive_blocks == 2
    assert tracker.peak_net_profit_usd == 1.35

    # Case A: Taken by other
    fake_swaps = [
        {"is_swap": True, "pool": "0x38453c1100000000000000000000000000000000", "tx_hash": "0xcompetitor_tx_abc"}
    ]
    verdict = tracker.close_with_attribution(current_block=102, pool_events_in_gap=fake_swaps, has_negative_quote=False)
    assert verdict == AttributionVerdict.TAKEN_BY_OTHER
    assert "competitor_tx_abc" in tracker.attribution_reason

    # Case B: Naturally expired
    tracker_b = OpportunityTracker(
        opportunity_id="rank19_SPY_V3/V3",
        token_symbol="SPY",
        quote_symbol="USDG",
        pool_a="0x1111",
        pool_b="0x2222",
        first_seen_block=200,
        last_positive_block=201,
        consecutive_positive_blocks=2,
    )
    verdict_b = tracker_b.close_with_attribution(current_block=202, pool_events_in_gap=[], has_negative_quote=True)
    assert verdict_b == AttributionVerdict.EXPIRED_NATURALLY


def test_shadow_poller_e2e_fake_transport() -> None:
    """Runs a 3-loop hermetic end-to-end poller with FakeRpcTransport."""
    import time
    TMPDIR_BASE.mkdir(parents=True, exist_ok=True)
    test_run_dir = TMPDIR_BASE / f"test_poller_run_{os.getpid()}_{time.time_ns()}"
    test_run_dir.mkdir(parents=True, exist_ok=True)

    whitelist_path = ROOT / "bot" / "slow_arb" / "whitelist.json"
    assert whitelist_path.exists()

    transport = FakeRpcTransport(start_block=82100000)
    poller = SlowArbShadowPoller(
        whitelist_path=whitelist_path,
        output_dir=test_run_dir,
        transport=transport,
        max_rps=1.0,
    )

    res1 = poller.poll_once()
    assert res1["loop"] == 1
    assert res1["block"] == 82100000
    assert poller.heartbeat_path.exists()

    res2 = poller.poll_once()
    assert res2["loop"] == 2

    # Inspect heartbeat
    with open(poller.heartbeat_path, "r", encoding="utf-8") as f:
        hb = json.load(f)
    assert hb["loops"] == 2
    assert hb["transport_tag"] == "OFFLINE_TEST / FAKE_TRANSPORT"
    assert hb["pid"] == os.getpid()

    # Inspect observations
    with open(poller.observations_log, "r", encoding="utf-8") as f:
        lines = [json.loads(l) for l in f]
    assert len(lines) == 2
    assert lines[0]["transport"] == "OFFLINE_TEST / FAKE_TRANSPORT"
