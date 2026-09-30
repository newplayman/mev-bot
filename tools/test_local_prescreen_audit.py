#!/usr/bin/env python3
"""
tools/test_local_prescreen_audit.py -- R20-LPAUDIT unit and integration tests:
  1. Off mode: byte-identical behavior, zero state store / workers / writers initialized.
  2. Audit mode: preserves order creation and RPC quoting path, logs local vs on-chain to local_audit.jsonl.
  3. Two-direction estimates & reason codes on ineligible pools (V4 hooked, unverified V2, uninitialized).
  4. Background bootstrap on worker thread, pinned block ref, accurate RU accounting, log replay.
  5. Active liquidity incremental updates with block gating.
  6. Offline analysis script (analyze_local_audit.py) stats, Wilson lower bound, and threshold verdicts.
"""
from __future__ import annotations

import json
import queue
import time
from pathlib import Path
from typing import Any, Dict, List, Optional
from unittest.mock import MagicMock

import pytest

from tools.radar_full_scanner import USDG_ADDR, WETH_ADDR
from tools.shadow.amm_state import PoolState, PoolStateStore
from tools.shadow.detect import MispriceSignal
from tools.shadow.local_audit import LocalAuditWriter
from tools.shadow.local_quote import local_prescreen_estimate
from tools.shadow.local_state import LocalStateStore, LocalTickWindow
from tools.shadow.pipeline import PipelineConfig, SignalPipeline
from tools.shadow.quote import QuoteResult
from tools.shadow.shadow_order import AtomicRotatingJsonlWriter
from tools.shadow.analyze_local_audit import (
    compute_percentiles,
    compute_wilson_lower_bound,
    parse_audit_file,
    render_markdown_report,
)

POOL_A = "0x" + "aa" * 20
POOL_B = "0x" + "bb" * 20
TOK0 = WETH_ADDR
TOK1 = USDG_ADDR

V2_SYNC_TOPIC = "0x1c411e9a96e071241c2f21f7726b17ae89e3cab4c78be50e062b03a9fffbbad1"
V3_MINT_TOPIC = "0x7a53080ba414158be7ec69b987b5fb7d07dee101fe85488f0853ae16239d0bde"


def _sync_log(pool: str, block_number: int, reserve0: int, reserve1: int, tx_hash: str) -> dict:
    data = "0x" + reserve0.to_bytes(32, "big").hex() + reserve1.to_bytes(32, "big").hex()
    return {
        "address": pool,
        "topics": [V2_SYNC_TOPIC],
        "data": data,
        "blockNumber": hex(block_number),
        "transactionHash": tx_hash,
        "logIndex": "0x0",
        "blockHash": "0x" + "ab" * 32,
    }


def _mint_log(pool: str, block_number: int, sender: str, owner: str, tick_lower: int, tick_upper: int, amount: int) -> dict:
    s_bytes = bytes.fromhex(sender[2:]).rjust(32, b"\x00")
    tl_bytes = (tick_lower if tick_lower >= 0 else (1 << 256) + tick_lower).to_bytes(32, "big")
    tu_bytes = (tick_upper if tick_upper >= 0 else (1 << 256) + tick_upper).to_bytes(32, "big")
    o_bytes = bytes.fromhex(owner[2:]).rjust(32, b"\x00")
    amt_bytes = amount.to_bytes(32, "big")
    a0_bytes = (0).to_bytes(32, "big")
    a1_bytes = (0).to_bytes(32, "big")
    return {
        "address": pool,
        "topics": [
            V3_MINT_TOPIC,
            "0x" + s_bytes.hex(),
            "0x" + tl_bytes.hex(),
            "0x" + tu_bytes.hex(),
        ],
        "data": "0x" + o_bytes.hex() + amt_bytes.hex() + a0_bytes.hex() + a1_bytes.hex(),
        "blockNumber": hex(block_number),
        "transactionHash": "0x" + "ff" * 32,
        "logIndex": "0x1",
    }


class FakeHttpClient:
    def __init__(self, responses: Optional[Dict[str, Any]] = None):
        self.responses = responses or {}
        self.calls: List[Tuple[str, Any]] = []

    def call_raw(self, method: str, params: Any) -> Dict[str, Any]:
        self.calls.append((method, params))
        if method in self.responses:
            return self.responses[method]
        return {"ok": True, "result": "0x" + "00" * 32}


def _make_pool_state(
    pool: str,
    venue: str,
    pair: Tuple[str, str],
    price: float,
    block_number: int,
    reserve0: Optional[int] = None,
    reserve1: Optional[int] = None,
    sqrt_price_x96: Optional[int] = None,
    liquidity: Optional[int] = None,
    tick: Optional[int] = None,
) -> PoolState:
    return PoolState(
        pool=pool,
        venue=venue,
        pair=pair,
        price=price,
        block_number=block_number,
        tx_hash="0x" + "11" * 32,
        log_index=0,
        updated_local_monotonic_ns=1000,
        updated_wall_utc=time.time(),
        reserve0=reserve0,
        reserve1=reserve1,
        sqrt_price_x96=sqrt_price_x96,
        liquidity=liquidity,
        tick=tick,
    )


# -----------------------------------------------------------------------------
# 1. Off mode test
# -----------------------------------------------------------------------------
def test_local_prescreen_off_zero_behavior_change(tmp_path: Path):
    """R20-LPAUDIT: when local_prescreen is 'off' (default), no local store, no worker, no writer."""
    config = PipelineConfig(
        eth_price_usd=2700.0,
        base_fee_wei=1_000_000_000,
        run_mode="live",
        run_id="test",
        quote_mode="rpc",
        local_prescreen="off",
    )
    writer = AtomicRotatingJsonlWriter(tmp_path / "orders.jsonl")
    watchlist = {
        POOL_A: {"pool": POOL_A, "token0": TOK0, "token1": TOK1, "fee": 30, "factory": "0xf1", "is_v3": False, "is_v4": False, "usd_volume": 1_000_000.0},
        POOL_B: {"pool": POOL_B, "token0": TOK0, "token1": TOK1, "fee": 30, "factory": "0xf1", "is_v3": False, "is_v4": False, "usd_volume": 1_000_000.0},
    }
    client = FakeHttpClient()
    pipeline = SignalPipeline(watchlist=watchlist, client=client, writer=writer, config=config)

    assert pipeline.local_state_store is None
    assert pipeline._bootstrap_worker is None
    assert pipeline._local_audit_writer is None
    assert pipeline.stats.local_prescreen_mode == "off"
    assert pipeline.stats.local_audit_rows_written == 0
    assert pipeline.stats.local_state_bootstrap_requests == 0
    pipeline.close()


# -----------------------------------------------------------------------------
# 2. Audit mode preserves orders and writes audit row
# -----------------------------------------------------------------------------
def test_local_prescreen_audit_mode_preserves_orders_and_writes_audit(tmp_path: Path):
    """R20-LPAUDIT: audit mode keeps RPC order and quoting logic intact, writes to local_audit.jsonl."""
    audit_path = tmp_path / "local_audit.jsonl"
    v2_fee_table = {"0xf1": {"fee_numerator": 30, "fee_denominator": 10_000, "source": "test", "verified": True}}
    config = PipelineConfig(
        eth_price_usd=2700.0,
        base_fee_wei=1_000_000_000,
        run_mode="live",
        run_id="test",
        quote_mode="rpc",
        local_prescreen="audit",
        local_audit_path=audit_path,
        v2_fee_table=v2_fee_table,
        async_quoting=False,  # synchronous for direct inspection
    )
    writer = AtomicRotatingJsonlWriter(tmp_path / "orders.jsonl")
    watchlist = {
        POOL_A: {"pool": POOL_A, "token0": TOK0, "token1": TOK1, "fee": 30, "factory": "0xf1", "is_v3": False, "is_v4": False, "usd_volume": 1_000_000.0},
        POOL_B: {"pool": POOL_B, "token0": TOK0, "token1": TOK1, "fee": 30, "factory": "0xf1", "is_v3": False, "is_v4": False, "usd_volume": 1_000_000.0},
    }
    client = FakeHttpClient()
    pipeline = SignalPipeline(watchlist=watchlist, client=client, writer=writer, config=config)
    assert pipeline.local_state_store is not None
    assert pipeline._local_audit_writer is not None

    # Feed logs to form reserves and trigger signal
    pipeline.handle_log(_sync_log(POOL_A, 100, reserve0=10_000 * 10**18, reserve1=20_000_000 * 10**6, tx_hash="0xa"), 1)
    # Mock quote_signal return value on pipeline
    fake_quote = QuoteResult(
        ok=True,
        reason="",
        direction=1,
        size_quote_units=100 * 10**6,
        leg1_out=50 * 10**18,
        leg2_out=105 * 10**6,
        gross_profit_quote_units=5 * 10**6,
        tok_quote=TOK1,
        tok_quote_decimals=6,
        tok_base=TOK0,
    )
    pipeline.client.call_raw = MagicMock(return_value={"ok": True, "result": "0x"})

    # Patch quote_signal directly to return our controlled fake_quote
    from unittest.mock import patch
    with patch("tools.shadow.pipeline.quote_signal", return_value=fake_quote):
        orders = pipeline.handle_log(_sync_log(POOL_B, 100, reserve0=10_000 * 10**18, reserve1=21_000_000 * 10**6, tx_hash="0xb"), 2)

    # Order path is active and unmodified
    assert len(orders) == 1
    assert orders[0].quote_mode == "rpc"

    # Wait for audit writer to flush
    pipeline.close()

    assert audit_path.exists()
    lines = audit_path.read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 1
    row = json.loads(lines[0])
    assert row["onchain_ok"] is True
    assert row["onchain_direction"] == 1
    assert row["onchain_gross_usd"] is not None
    assert "local_dir1_size" in row
    assert "local_dir2_size" in row
    assert "delta_gross_usd" in row


# -----------------------------------------------------------------------------
# 3. Two direction estimates & reason codes
# -----------------------------------------------------------------------------
def test_local_prescreen_estimate_two_directions_and_reason_codes():
    """R20-LPAUDIT: verifies direction 1 and 2 calculation and reason code propagation."""
    sig = MispriceSignal(
        pool_cheap=POOL_A,
        pool_expensive=POOL_B,
        pair=(TOK0, TOK1),
        price_cheap=2000.0,
        price_expensive=2100.0,
        gap_bps=500.0,
        hurdle_bps=60.0,
        excess_bps=440.0,
        fee_cheap_bps=30.0,
        fee_expensive_bps=30.0,
        usd_volume_cheap=1_000_000.0,
        usd_volume_expensive=1_000_000.0,
        block_number=100,
        detected_local_monotonic_ns=1000,
    )
    meta_cheap = {"pool": POOL_A, "token0": TOK0, "token1": TOK1, "fee": 30, "factory": "0xf1", "is_v3": False, "is_v4": False}
    meta_exp = {"pool": POOL_B, "token0": TOK0, "token1": TOK1, "fee": 30, "factory": "0xf1", "is_v3": False, "is_v4": False}
    state_cheap = _make_pool_state(pool=POOL_A, venue="v2", pair=(TOK0, TOK1), price=2000.0, block_number=100, reserve0=10_000 * 10**18, reserve1=20_000_000 * 10**6)
    state_exp = _make_pool_state(pool=POOL_B, venue="v2", pair=(TOK0, TOK1), price=2100.0, block_number=100, reserve0=10_000 * 10**18, reserve1=21_000_000 * 10**6)
    states = {POOL_A: state_cheap, POOL_B: state_exp}

    # Case A: unverified V2 fee -> untrusted reason
    res_unverified = local_prescreen_estimate(
        signal=sig,
        pool_meta_cheap=meta_cheap,
        pool_meta_expensive=meta_exp,
        pool_states=states,
        local_windows={},
        eth_price_usd=2700.0,
        v2_fee_table={},  # empty fee table
    )
    assert not res_unverified.ok
    assert "UNVERIFIED_V2_FEE" in res_unverified.reason

    # Case B: verified V2 fee -> succeeds with both direction 1 & 2 evaluated
    fee_table = {"0xf1": {"fee_numerator": 30, "fee_denominator": 10000, "verified": True}}
    res_ok = local_prescreen_estimate(
        signal=sig,
        pool_meta_cheap=meta_cheap,
        pool_meta_expensive=meta_exp,
        pool_states=states,
        local_windows={},
        eth_price_usd=2700.0,
        v2_fee_table=fee_table,
    )
    assert res_ok.ok
    assert res_ok.dir1_gross is not None
    assert res_ok.dir2_gross is not None
    assert res_ok.best_dir in (1, 2)
    assert (1, 100 * 10**6) in res_ok.grid_evals or (1, 25 * 10**6) in res_ok.grid_evals

    # Case C: hooked V4 pool -> returns V4_HOOKS_NONZERO
    meta_hooked = {"pool": POOL_A, "token0": TOK0, "token1": TOK1, "is_v3": False, "is_v4": True, "hooks": "0x" + "12" * 20}
    res_hooked = local_prescreen_estimate(
        signal=sig,
        pool_meta_cheap=meta_hooked,
        pool_meta_expensive=meta_exp,
        pool_states=states,
        local_windows={},
        eth_price_usd=2700.0,
    )
    assert not res_hooked.ok
    assert "V4_HOOKS_NONZERO" in res_hooked.reason


# -----------------------------------------------------------------------------
# 4. Background bootstrap, pinned block, RU accounting, log replay
# -----------------------------------------------------------------------------
def test_background_bootstrap_pinned_block_and_ru_accounting(tmp_path: Path):
    """R20-LPAUDIT: window bootstrap runs on background thread at pinned block, logs actual calls."""
    config = PipelineConfig(
        eth_price_usd=2700.0,
        base_fee_wei=1_000_000_000,
        run_mode="live",
        run_id="test",
        quote_mode="rpc",
        local_prescreen="audit",
        local_audit_path=tmp_path / "local_audit.jsonl",
    )
    writer = AtomicRotatingJsonlWriter(tmp_path / "orders.jsonl")
    watchlist = {
        POOL_A: {"pool": POOL_A, "token0": TOK0, "token1": TOK1, "fee": 500, "is_v3": True, "is_v4": False, "usd_volume": 1_000_000.0},
    }
    client = FakeHttpClient()
    pipeline = SignalPipeline(watchlist=watchlist, client=client, writer=writer, config=config)
    pipeline.feed_head = 200

    # Mock init_v3_window to record 25 bootstrap calls
    def fake_init_v3_window(client, pool, tick_spacing, fee_pips, block_ref, current_block):
        pipeline.local_state_store.bootstrap_calls += 25
        win = LocalTickWindow(
            fee_pips=fee_pips, tick_spacing=10, initialized=True,
            tick=100, sqrt_price_x96=2**96, liquidity=1_000_000,
            ticks={}, last_refresh_block=current_block,
        )
        return win

    pipeline.local_state_store.init_v3_window = fake_init_v3_window

    # Queue pool A bootstrap at current block 200
    pipeline._ensure_local_window(watchlist[POOL_A], 200)

    # Buffer a mint log arriving while bootstrap is in flight
    mint_log = _mint_log(POOL_A, 205, sender="0x" + "11"*20, owner="0x" + "22"*20, tick_lower=0, tick_upper=200, amount=5000)
    pipeline.handle_log(mint_log, 10)

    # Allow worker thread to finish
    time.sleep(0.1)

    # Pump results
    pipeline.pump_bootstrap_results()

    # Verify state store has window
    assert POOL_A in pipeline.local_state_store.windows
    assert pipeline.local_state_store.windows[POOL_A].last_refresh_block == 200

    # Verify RU and request accounting
    assert pipeline.stats.local_state_bootstrap_requests == 25
    assert pipeline.stats.cu_used >= 25 * 26

    # Verify buffered log was replayed and applied
    assert pipeline.stats.mint_burn_modify_liquidity_logs_received >= 1
    assert pipeline.stats.mint_burn_modify_liquidity_logs_applied == 1

    pipeline.close()


# -----------------------------------------------------------------------------
# 5. Liquidity incremental update & block gating
# -----------------------------------------------------------------------------
def test_liquidity_update_and_block_gating(tmp_path: Path):
    """R20-LPAUDIT: Mint/Burn updates active liquidity when tick in range, drops stale blocks."""
    store = LocalStateStore()
    pool = POOL_A
    win = LocalTickWindow(
        fee_pips=500, tick_spacing=10, initialized=True,
        tick=100, sqrt_price_x96=2**96, liquidity=1_000_000,
        ticks={}, last_refresh_block=500,
    )
    store.windows[pool] = win
    state = _make_pool_state(pool=pool, venue="v3", pair=(TOK0, TOK1), price=2000.0, block_number=500, tick=100, liquidity=1_000_000)

    # Case A: stale log (block 499 <= last_refresh_block 500) -> skipped
    applied_stale = store.apply_v3_mint(pool, 50, 150, 200_000, block_number=499, state=state)
    assert not applied_stale
    assert store.mint_burn_skipped_stale_block == 1
    assert win.liquidity == 1_000_000

    # Case B: fresh log (block 501 > 500), tick 100 in range [50, 150] -> applied and updates liquidity
    applied_fresh = store.apply_v3_mint(pool, 50, 150, 200_000, block_number=501, state=state)
    assert applied_fresh
    assert win.liquidity == 1_200_000
    assert state.liquidity == 1_200_000

    # Case C: fresh log, tick 100 outside range [120, 200] -> tick updated but active liquidity unchanged
    applied_out = store.apply_v3_mint(pool, 120, 200, 100_000, block_number=502, state=state)
    assert applied_out
    assert win.liquidity == 1_200_000
    assert state.liquidity == 1_200_000


# -----------------------------------------------------------------------------
# 6. Offline analysis script (analyze_local_audit.py)
# -----------------------------------------------------------------------------
def test_analyze_local_audit_stats_and_thresholds(tmp_path: Path):
    """R20-LPAUDIT: verifies parse_audit_file, Wilson score lower bound, and threshold verdicts."""
    audit_file = tmp_path / "test_audit.jsonl"
    recs = []

    # 1. Generate 35 positive samples (onchain_net_usd = 0.50), high recall (34 recalled)
    for i in range(35):
        recs.append({
            "signal_key": f"sig_{i}",
            "pool_type": "v3/v3",
            "is_hooked": False,
            "local_ok": True,
            "local_best_net_usd": 0.49 if i < 34 else -0.10,
            "local_best_size": 100,
            "local_latency_ms": 1.2,
            "onchain_ok": True,
            "onchain_net_usd": 0.50,
            "onchain_gross_usd": 0.55,
            "delta_gross_bps": 0.5,
            "delta_gross_usd": 0.005,
        })

    # 2. Add 200 negative samples to keep pass rate <= 8%
    for i in range(35, 500):
        recs.append({
            "signal_key": f"sig_{i}",
            "pool_type": "v3/v3",
            "is_hooked": False,
            "local_ok": False,
            "local_reason": "LOCAL_NET_NEGATIVE",
            "local_best_net_usd": -0.05,
            "local_latency_ms": 0.8,
            "onchain_ok": True,
            "onchain_net_usd": -0.05,
            "onchain_gross_usd": 0.01,
            "delta_gross_bps": 1.0,
            "delta_gross_usd": 0.01,
        })

    audit_file.write_text("\n".join(json.dumps(r) for r in recs), encoding="utf-8")

    # Parse and check PASS verdict
    res = parse_audit_file(audit_file, m_abs=0.0, m_bps=0.0, min_net_profit_usd=0.0)
    strata = res["strata"]
    assert "ALL" in strata
    assert "v3/v3" in strata

    v3_stat = strata["v3/v3"]
    assert v3_stat["pos_samples_n"] == 35
    assert v3_stat["recall"] >= 0.95
    assert v3_stat["wilson_95_lower"] >= 0.80
    assert v3_stat["g2_delta_gross_pass"] is True
    assert v3_stat["g7_latency_pass"] is True
    assert v3_stat["g6_pass_rate_pass"] is True

    # Check Markdown report generation
    md_out = render_markdown_report(res)
    assert "# 本地预筛校准分析报告" in md_out
    assert "`v3/v3`" in md_out

    # Test insufficient samples (<30)
    small_audit_file = tmp_path / "small_audit.jsonl"
    small_audit_file.write_text("\n".join(json.dumps(r) for r in recs[:20]), encoding="utf-8")
    res_small = parse_audit_file(small_audit_file)
    assert res_small["strata"]["v3/v3"]["verdict"] == "INSUFFICIENT_SAMPLES"
