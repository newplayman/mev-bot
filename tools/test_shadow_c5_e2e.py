#!/usr/bin/env python3
"""
tools/test_shadow_c5_e2e.py -- R18-C5 end-to-end test: drives a real
SignalPipeline (the SAME class tools/shadow/runner.py and
tools/shadow/replay.py both use) through two independent pool-pair
scenarios -- one that closes BEFORE our estimated submit block (LOSE) and
one that closes AFTER it (WIN) -- via its actual handle_log()/on_new_head()
entrypoints (only the RPC client's eth_call response is faked; every other
mechanism -- detect.judge_pair, quote wiring, sizing, closing-watch
registration/resolution, BlockLocalTimeTable -- runs for real). This
produces a real run directory (shadow_orders.jsonl, <stem>.live_reconcile.jsonl,
block_arrivals.jsonl, run_summary.json), then feeds that directory straight
into tools/shadow/sensitivity.py and tools/shadow/daily_report.py exactly as
a human operator would, and checks their output.

No real network access anywhere in this file.
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pytest

from tools.radar_full_scanner import USDC_ADDR, USDG_ADDR, WETH_ADDR
from tools.rh_tax_probe_cache import _empty_cache, put_tax_result, save_cache_atomic
from tools.shadow import daily_report, sensitivity
from tools.shadow import pipeline as pipeline_mod
from tools.shadow.pipeline import PipelineConfig, SignalPipeline
from tools.shadow.shadow_order import AtomicRotatingJsonlWriter

V2_SYNC_TOPIC = "0x1c411e9a96e071241c2f21f7726b17ae89e3cab4c78be50e062b03a9fffbbad1"
V2_TAX_PROBE_RULE_VERSION = 1  # tools.radar_full_scanner.V2_TAX_PROBE_RULE_VERSION


def _sync_log(pool: str, block_number: int, reserve0: int, reserve1: int, tx_hash: str, log_index: str = "0x0") -> Dict[str, Any]:
    data = "0x" + reserve0.to_bytes(32, "big").hex() + reserve1.to_bytes(32, "big").hex()
    return {
        "address": pool, "topics": [V2_SYNC_TOPIC], "data": data,
        "blockNumber": hex(block_number), "transactionHash": tx_hash, "logIndex": log_index,
        "blockHash": "0x" + "ab" * 32,
    }


def _encode_successful_roundtrip(size_usdg: int, direction: int, leg1_out: int, leg2_out: int, gross_profit_usdg: int) -> str:
    fields = [size_usdg, direction, leg1_out, leg2_out, gross_profit_usdg & (2**256 - 1), 1, 1]
    return "0x" + "".join(f.to_bytes(32, "big").hex() for f in fields)


class _FakeClient:
    """eth_call always succeeds with a crafted, clearly-profitable roundtrip
    result; any other method fails loudly (this scenario never needs one --
    fetch_closing_tx_sender=False, market_refs_refresh_interval_seconds=0)."""

    def __init__(self) -> None:
        self.calls: List[Any] = []

    def call_raw(self, method, params):
        self.calls.append((method, params))
        if method == "eth_call":
            return {"ok": True, "result": _encode_successful_roundtrip(
                size_usdg=1_000_000, direction=1, leg1_out=10**18, leg2_out=1_000_000, gross_profit_usdg=5_000_000,
            )}
        raise AssertionError(f"unexpected RPC call in this scenario: {method}")


def _v2_meta(pool: str, factory: str, tok_quote: str = USDG_ADDR) -> Dict[str, Any]:
    return {"pool": pool, "token0": WETH_ADDR, "token1": tok_quote, "fee": 30, "factory": factory,
            "is_v3": False, "is_v4": False, "usd_volume": 1_000_000.0}


@pytest.fixture(autouse=True)
def _stub_quoter_bytecode(monkeypatch):
    monkeypatch.setattr("tools.shadow.quote.get_quoter_bytecode", lambda *_a, **_kw: "0x600160015b")


def _freeze_wall_clock(monkeypatch) -> None:
    """Pins tools.shadow.pipeline's time.time()/time.time_ns() to a single
    fixed instant for the rest of the test.

    Root cause of the observed CI flake (assert 'STILL_OPEN' == 'WIN',
    tools/test_shadow_c5_e2e.py::test_c5_end_to_end_pipeline_to_sensitivity_and_daily_report):
    this test's block-arrival timeline (on_new_head/_sync_log fed via
    ns_at(), all synthetic offsets from one time.monotonic_ns() anchor --
    zero REAL wall-clock time actually elapses between them) is compared
    against SignalPipeline._try_signal's quote_completed_at, which is a
    genuine `time.time()` call (pipeline.py) capturing whatever REAL
    wall-clock instant this process happens to reach that line at --
    correct and required for live trading (an order's own submit-timing
    estimate must reflect how long this process really took to quote it),
    but NOT tied to the synthetic ns_at() timeline this test built. Under
    normal/idle conditions that gap is sub-millisecond and invisible; under
    CI scheduling jitter/GC pauses it can exceed the ~38ms margin between
    the 12ms submit-latency assumption and the next synthetic block
    arrival (+50ms), silently pushing the WIN order's estimated submit
    block past every recorded arrival -> estimate_submit_block() returns
    None -> the watch stays "deferred" -> STILL_OPEN instead of WIN. This
    is a test-only timing assumption, not a live-pipeline bug: freezing
    time.time()/time.time_ns() to one fixed instant (matching the test's
    own "quoted at ~t=0" intent, see comments below) makes the SUT's own
    wall-clock capture immune to real host speed, without touching any
    assertion.
    """
    frozen_wall = time.time()
    monkeypatch.setattr(pipeline_mod.time, "time", lambda: frozen_wall)
    monkeypatch.setattr(pipeline_mod.time, "time_ns", lambda: int(frozen_wall * 1e9))


def _build_tax_cache(pools: List[str]) -> Dict[str, Any]:
    cache = _empty_cache()
    for pool in pools:
        put_tax_result(
            cache, WETH_ADDR, "V2_PAIR", pool, V2_TAX_PROBE_RULE_VERSION,
            {"status": "OK", "sent": 1_000_000, "received": 999_500, "deficit_bps": 5.0},
        )
    return cache


def test_c5_end_to_end_pipeline_to_sensitivity_and_daily_report(tmp_path: Path, monkeypatch):
    _freeze_wall_clock(monkeypatch)
    run_dir = tmp_path / "shadow_run"
    run_dir.mkdir()
    out_path = run_dir / "shadow_orders.jsonl"
    closing_out_path = run_dir / "shadow_orders.live_reconcile.jsonl"
    block_arrivals_path = run_dir / "block_arrivals.jsonl"

    factory = "0x" + "f1" * 20
    v2_fee_table = {factory: {"fee_numerator": 5, "fee_denominator": 10_000, "source": "test", "verified": True}}

    pool_cheap_lose = "0x" + "c1" * 20
    pool_exp_lose = "0x" + "e1" * 20
    pool_cheap_win = "0x" + "c2" * 20
    pool_exp_win = "0x" + "e2" * 20

    # WIN scenario uses a DIFFERENT quote token (WETH/USDC, not WETH/USDG) --
    # otherwise all four pools would share one (WETH, USDG) pair-index group
    # and the LOSE-scenario pools would cross-signal against the WIN-scenario
    # ones too, which is not what this test is isolating.
    watchlist = {
        pool_cheap_lose: _v2_meta(pool_cheap_lose, factory), pool_exp_lose: _v2_meta(pool_exp_lose, factory),
        pool_cheap_win: _v2_meta(pool_cheap_win, factory, tok_quote=USDC_ADDR),
        pool_exp_win: _v2_meta(pool_exp_win, factory, tok_quote=USDC_ADDR),
    }
    tax_cache = _build_tax_cache([pool_cheap_lose, pool_exp_lose, pool_cheap_win, pool_exp_win])

    config = PipelineConfig(
        eth_price_usd=2000.0, base_fee_wei=1, run_mode="live", run_id="e2e_test",
        min_net_profit_usd=0.0, v2_fee_table=v2_fee_table, tax_probe_cache=tax_cache,
        fetch_closing_tx_sender=False, market_refs_refresh_interval_seconds=0.0,
        closing_horizon_blocks=600, block_arrivals_jsonl_path=block_arrivals_path,
    )
    client = _FakeClient()
    writer = AtomicRotatingJsonlWriter(out_path)
    pipeline = SignalPipeline(
        watchlist=watchlist, client=client, writer=writer, config=config, closing_out_path=closing_out_path,
    )

    anchor_ns = time.monotonic_ns()

    def ns_at(seconds_from_anchor: float) -> int:
        return anchor_ns + int(seconds_from_anchor * 1e9)

    # ---- LOSE scenario: target_block=100, closing at block 101 (BEFORE our
    # estimated submit block, which will land at block 102). ----
    pipeline.handle_log(_sync_log(pool_cheap_lose, 100, 10 * 10**18, 20_000 * 10**6, "0xa1"), ns_at(0.0))
    orders = pipeline.handle_log(_sync_log(pool_exp_lose, 100, 10 * 10**18, 20_200 * 10**6, "0xb1"), ns_at(0.0))
    assert len(orders) == 1, f"expected exactly one order for the LOSE scenario, got {orders}"
    lose_order = orders[0]
    assert lose_order.tax_status == "KNOWN"
    assert lose_order.fee_status == "VERIFIED"

    # ---- WIN scenario: target_block=200, closing at block 205 (AFTER our
    # estimated submit block). ----
    pipeline.handle_log(_sync_log(pool_cheap_win, 200, 10 * 10**18, 20_000 * 10**6, "0xa2"), ns_at(0.0))
    orders2 = pipeline.handle_log(_sync_log(pool_exp_win, 200, 10 * 10**18, 20_200 * 10**6, "0xb2"), ns_at(0.0))
    assert len(orders2) == 1
    win_order = orders2[0]

    # ---- Block-time anchors: block 101 arrives ~5ms in (BEFORE either
    # order's planned_submit_at, ~12ms after quote_completed_at), block 102
    # arrives ~50ms in (AFTER it) -- this pins BOTH orders' estimated submit
    # block to 102 (both were quoted at ~t=0).
    pipeline.on_new_head(101, ns_at(0.005))
    pipeline.on_new_head(102, ns_at(0.05))

    # Closing log for the LOSE scenario, at block 101 (< estimated submit
    # block 102) -- gap closes back to 0.
    pipeline.handle_log(_sync_log(pool_exp_lose, 101, 10 * 10**18, 20_000 * 10**6, "0xc1"), ns_at(0.005))

    # Closing log for the WIN scenario, at block 205 (> estimated submit
    # block 102).
    pipeline.on_new_head(205, ns_at(0.2))
    pipeline.handle_log(_sync_log(pool_exp_win, 205, 10 * 10**18, 20_000 * 10**6, "0xc2"), ns_at(0.2))

    pipeline.finalize_all_remaining(reason="test run ended")
    run_summary_path = run_dir / "run_summary.json"
    run_summary_path.write_text(json.dumps(pipeline.stats_summary(), indent=2, sort_keys=True, default=str), encoding="utf-8")
    writer.close()
    pipeline.close()

    # ---- sanity: the pipeline itself resolved WIN/LOSE correctly online ----
    closing_records = [json.loads(line) for line in closing_out_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(closing_records) == 2
    verdicts_by_target_block = {r["target_block"]: r["verdict"] for r in closing_records}
    assert verdicts_by_target_block[100] == "LOSE"
    assert verdicts_by_target_block[200] == "WIN"

    # ---- now the OFFLINE, zero-RPC tools, on the run dir alone ----
    sens_report, run_data = sensitivity.run_sensitivity(run_dir)
    assert run_data["unmatched_orders"] == 0
    assert len(run_data["orders"]) == 2
    results_12ms = sens_report["submit_latency_ms_results"]["12.0"]
    # At the ORIGINAL 12ms assumption, re-derivation must reproduce the
    # SAME online verdicts (same latency, same evidence).
    assert results_12ms["per_order"]["LOSE"] == 1
    assert results_12ms["per_order"]["WIN"] == 1
    assert results_12ms["total_independent_events"] == 2

    # A much LARGER submit-latency assumption pushes our estimated submit
    # block further into the future -- past block 102 (and even past 205,
    # since no arrival is known for anything after block 205) -- so the
    # previously-WIN order can no longer be judged WIN at this latency
    # (there is no recorded arrival that far out): it must become
    # INDETERMINATE, never silently stay WIN.
    results_huge = sens_report["submit_latency_ms_results"]["250.0"]
    assert results_huge["per_order"]["INDETERMINATE"] >= 1

    sensitivity_json_path = run_dir / "sensitivity.json"
    sensitivity_md_path = run_dir / "sensitivity.md"
    sensitivity_json_path.write_text(json.dumps(sens_report, indent=2, sort_keys=True, default=str), encoding="utf-8")
    sensitivity_md_path.write_text(sensitivity.render_markdown(run_dir, run_data, sens_report["submit_latency_ms_results"]), encoding="utf-8")
    assert sensitivity_json_path.exists() and sensitivity_md_path.exists()

    report = daily_report.build_report(run_dir)
    assert report["orders"]["total_orders"] == 2
    # _current_feed_head() falls back to the log-processing clock
    # (log_clock) when no explicit block-clock source is wired -- by the
    # time each signal's counterpart log is processed, log_clock already
    # equals that same target_block (0 lag), and both orders resolved to a
    # real WIN/LOSE verdict with tax_status KNOWN -- both are valid samples
    # per dispatch §4.
    assert report["orders"]["valid_samples"] == 2
    assert report["closing_verdicts"]["per_order_counts"]["WIN"] == 1
    assert report["closing_verdicts"]["per_order_counts"]["LOSE"] == 1
    assert report["orders"]["still_open_data_gap"] == 0

    md = daily_report.render_markdown(report)
    assert "Valid samples" in md
    assert "quote_fail_reasons" in md.lower() or "quote_fail_reasons" in md

    daily_json_path = run_dir / "daily_report.json"
    daily_md_path = run_dir / "daily_report.md"
    daily_json_path.write_text(json.dumps(report, indent=2, sort_keys=True, default=str), encoding="utf-8")
    daily_md_path.write_text(md, encoding="utf-8")
    assert daily_json_path.exists() and daily_md_path.exists()

    # ---- block_arrivals.jsonl actually has both clocks' entries ----
    arrivals = [json.loads(line) for line in block_arrivals_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    sources = {a["source"] for a in arrivals}
    assert "logs" in sources
    assert "block_clock" in sources


def test_c5_end_to_end_verdict_is_immune_to_real_wall_clock_jitter(tmp_path: Path, monkeypatch):
    """Regression test for the CI flake seen in run 36430283358
    (assert 'STILL_OPEN' == 'WIN' in the test above): reproduces the exact
    mechanism -- a real (not synthetic-ns_at) wall-clock delay landing
    between the LOSE scenario and the WIN scenario's quote -- and asserts
    the verdict is unaffected once time.time()/time.time_ns() are frozen
    via _freeze_wall_clock. Before that helper existed, this same
    real-time.sleep(0.1) injection reliably flipped the WIN order's verdict
    to STILL_OPEN (verified locally against the pre-fix test body), because
    quote_completed_at_utc = time.time() [tools/shadow/pipeline.py] would
    land ~100ms after the synthetic block-arrival timeline's last known
    point (block 205, recorded at anchor+0.2s), pushing
    estimate_submit_block() [tools/shadow/pipeline.py:827] past every
    recorded arrival -> None -> the watch stays deferred -> STILL_OPEN.
    """
    _freeze_wall_clock(monkeypatch)
    run_dir = tmp_path / "shadow_run_jitter"
    run_dir.mkdir()
    out_path = run_dir / "shadow_orders.jsonl"
    closing_out_path = run_dir / "shadow_orders.live_reconcile.jsonl"
    block_arrivals_path = run_dir / "block_arrivals.jsonl"

    factory = "0x" + "f1" * 20
    v2_fee_table = {factory: {"fee_numerator": 5, "fee_denominator": 10_000, "source": "test", "verified": True}}
    pool_cheap_lose = "0x" + "c1" * 20
    pool_exp_lose = "0x" + "e1" * 20
    pool_cheap_win = "0x" + "c2" * 20
    pool_exp_win = "0x" + "e2" * 20
    watchlist = {
        pool_cheap_lose: _v2_meta(pool_cheap_lose, factory), pool_exp_lose: _v2_meta(pool_exp_lose, factory),
        pool_cheap_win: _v2_meta(pool_cheap_win, factory, tok_quote=USDC_ADDR),
        pool_exp_win: _v2_meta(pool_exp_win, factory, tok_quote=USDC_ADDR),
    }
    tax_cache = _build_tax_cache([pool_cheap_lose, pool_exp_lose, pool_cheap_win, pool_exp_win])

    config = PipelineConfig(
        eth_price_usd=2000.0, base_fee_wei=1, run_mode="live", run_id="e2e_jitter_test",
        min_net_profit_usd=0.0, v2_fee_table=v2_fee_table, tax_probe_cache=tax_cache,
        fetch_closing_tx_sender=False, market_refs_refresh_interval_seconds=0.0,
        closing_horizon_blocks=600, block_arrivals_jsonl_path=block_arrivals_path,
    )
    client = _FakeClient()
    writer = AtomicRotatingJsonlWriter(out_path)
    pipeline = SignalPipeline(
        watchlist=watchlist, client=client, writer=writer, config=config, closing_out_path=closing_out_path,
    )

    anchor_ns = time.monotonic_ns()

    def ns_at(seconds_from_anchor: float) -> int:
        return anchor_ns + int(seconds_from_anchor * 1e9)

    pipeline.handle_log(_sync_log(pool_cheap_lose, 100, 10 * 10**18, 20_000 * 10**6, "0xa1"), ns_at(0.0))
    pipeline.handle_log(_sync_log(pool_exp_lose, 100, 10 * 10**18, 20_200 * 10**6, "0xb1"), ns_at(0.0))

    # A REAL wall-clock delay (not a synthetic ns_at() offset) landing right
    # before the WIN scenario's quote completes -- this is exactly what CI
    # scheduling jitter/GC pauses inject nondeterministically. With the
    # wall clock frozen, this has zero effect on quote_completed_at_utc.
    time.sleep(0.1)

    orders2 = pipeline.handle_log(_sync_log(pool_cheap_win, 200, 10 * 10**18, 20_000 * 10**6, "0xa2"), ns_at(0.0))
    orders2 = pipeline.handle_log(_sync_log(pool_exp_win, 200, 10 * 10**18, 20_200 * 10**6, "0xb2"), ns_at(0.0))
    assert len(orders2) == 1

    pipeline.on_new_head(101, ns_at(0.005))
    pipeline.on_new_head(102, ns_at(0.05))
    pipeline.handle_log(_sync_log(pool_exp_lose, 101, 10 * 10**18, 20_000 * 10**6, "0xc1"), ns_at(0.005))
    pipeline.on_new_head(205, ns_at(0.2))
    pipeline.handle_log(_sync_log(pool_exp_win, 205, 10 * 10**18, 20_000 * 10**6, "0xc2"), ns_at(0.2))

    pipeline.finalize_all_remaining(reason="test run ended")
    writer.close()
    pipeline.close()

    closing_records = [json.loads(line) for line in closing_out_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    verdicts_by_target_block = {r["target_block"]: r["verdict"] for r in closing_records}
    assert verdicts_by_target_block[100] == "LOSE"
    assert verdicts_by_target_block[200] == "WIN"


def test_c5_end_to_end_lag_at_quote_known_makes_a_valid_sample(tmp_path: Path):
    """A focused variant that primes feed_head (via on_new_head) BEFORE the
    signal fires, so lag_blocks_at_quote is a real 0/1/2 -- proving a
    genuinely valid sample (tax KNOWN, fee VERIFIED, lag<=2, verdict
    resolved) is actually counted as one by daily_report.build_report."""
    run_dir = tmp_path / "shadow_run2"
    run_dir.mkdir()
    out_path = run_dir / "shadow_orders.jsonl"
    closing_out_path = run_dir / "shadow_orders.live_reconcile.jsonl"
    block_arrivals_path = run_dir / "block_arrivals.jsonl"

    factory = "0x" + "f1" * 20
    v2_fee_table = {factory: {"fee_numerator": 5, "fee_denominator": 10_000, "source": "test", "verified": True}}
    pool_cheap = "0x" + "c3" * 20
    pool_exp = "0x" + "e3" * 20
    # A lone pool on a DIFFERENT pair (WETH/USDC, not WETH/USDG) -- has no
    # counterpart in pair_index, so a log against it can never itself
    # produce a signal. Used purely to advance log_clock (forcing the
    # horizon sweep) without disturbing the pool_cheap/pool_exp watch above.
    pool_dummy = "0x" + "d1" * 20
    watchlist = {
        pool_cheap: _v2_meta(pool_cheap, factory), pool_exp: _v2_meta(pool_exp, factory),
        pool_dummy: _v2_meta(pool_dummy, factory, tok_quote=USDC_ADDR),
    }
    tax_cache = _build_tax_cache([pool_cheap, pool_exp])

    config = PipelineConfig(
        eth_price_usd=2000.0, base_fee_wei=1, run_mode="live", run_id="e2e_test2",
        min_net_profit_usd=0.0, v2_fee_table=v2_fee_table, tax_probe_cache=tax_cache,
        fetch_closing_tx_sender=False, market_refs_refresh_interval_seconds=0.0,
        closing_horizon_blocks=600, block_arrivals_jsonl_path=block_arrivals_path,
    )
    client = _FakeClient()
    writer = AtomicRotatingJsonlWriter(out_path)
    pipeline = SignalPipeline(
        watchlist=watchlist, client=client, writer=writer, config=config, closing_out_path=closing_out_path,
    )
    anchor_ns = time.monotonic_ns()

    def ns_at(seconds_from_anchor: float) -> int:
        return anchor_ns + int(seconds_from_anchor * 1e9)

    # Establish feed_head at block 100 BEFORE the signal fires (both logs
    # target block 100 too -- lag_blocks_at_quote = feed_head - block = 0).
    pipeline.on_new_head(100, ns_at(0.0))
    pipeline.handle_log(_sync_log(pool_cheap, 100, 10 * 10**18, 20_000 * 10**6, "0xa"), ns_at(0.0))
    orders = pipeline.handle_log(_sync_log(pool_exp, 100, 10 * 10**18, 20_200 * 10**6, "0xb"), ns_at(0.0))
    assert len(orders) == 1
    assert orders[0].lag_blocks_at_quote == 0

    pipeline.on_new_head(101, ns_at(0.005))
    pipeline.on_new_head(102, ns_at(0.05))
    # No-close-within-horizon: never bring the gap back down, and sweep
    # forward past closing_horizon_blocks so it resolves STILL_OPEN with
    # reason_code NO_CLOSE_WITHIN_HORIZON (a VALID sample per dispatch §4).
    pipeline.on_new_head(100 + 601, ns_at(0.1))
    pipeline.handle_log(_sync_log(pool_dummy, 100 + 601, 10 * 10**18, 20_000 * 10**6, "0xzz"), ns_at(0.1))

    pipeline.finalize_all_remaining(reason="test run ended")
    run_summary_path = run_dir / "run_summary.json"
    run_summary_path.write_text(json.dumps(pipeline.stats_summary(), indent=2, sort_keys=True, default=str), encoding="utf-8")
    writer.close()
    pipeline.close()

    closing_records = [json.loads(line) for line in closing_out_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(closing_records) == 1
    assert closing_records[0]["verdict"] == "STILL_OPEN"
    assert closing_records[0]["reason_code"] == "NO_CLOSE_WITHIN_HORIZON"

    report = daily_report.build_report(run_dir)
    assert report["orders"]["valid_samples"] == 1
    assert report["orders"]["total_orders"] == 1
