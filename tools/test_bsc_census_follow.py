#!/usr/bin/env python3
"""
Unit and integration tests for tools/bsc_census_follow.py and tools/bsc_census_rollup.py.
Offline mock tests covering:
1. Out-of-order block arrival reordered for strictly sequential analysis
2. Streaming ring-buffer trigger resolution 100% equivalent to batch mode run_census
3. Endpoint failure cooldown (>=5 failures) and 429/403 exponential backoff & failover
4. Lag exceeding max-lag records GAP and skips ahead
5. Hourly file rotation and atomic .sealed renaming on close and shutdown
6. tail_raw written strictly upon net profit threshold with context blocks
7. Disk quota breach stops tail_raw while small files continue
8. Resume restart picks up from last saved block + 1
9. Rollup calculations match manual reference figures exactly and flag DEGENERATE (n < 30)
10. FollowOrchestrator lifecycle with injected stop conditions (max_blocks / stop_event)
"""

from __future__ import annotations

import _thread
import gzip
import json
import os
import signal
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from unittest.mock import MagicMock, patch

import pytest

from tools.bsc_block_census import (
    ADDR_USDC,
    ADDR_USDT,
    ADDR_WBNB,
    ArbTransactionRecord,
    BlockCensusAnalysis,
    analyze_block,
    read_raw_blocks_gz,
    resolve_triggers_for_window,
)
from tools.bsc_census_follow import (
    CachedBlockPools,
    EndpointManager,
    FollowOrchestrator,
    LookbackRingBuffer,
    OutputManager,
)
from tools.bsc_census_rollup import run_rollup
from tools.test_bsc_block_census import (
    DEFAULT_TEST_TOKEN_META,
    _make_transfer_log,
    _make_v2_swap_log,
)


@pytest.fixture(autouse=True)
def test_timeout_guard():
    """
    Enforces a strict 10-second timeout on every test case.
    Uses signal.SIGALRM on Unix/macOS along with a threading.Timer watchdog.
    Times out with a test failure instead of hanging indefinitely.
    """
    timeout_seconds = 10.0
    timed_out = threading.Event()

    def _timeout_handler(signum=None, frame=None):
        timed_out.set()
        pytest.fail(f"Test timed out after {timeout_seconds} seconds")

    def _watchdog_fire():
        timed_out.set()
        _thread.interrupt_main()

    watchdog = threading.Timer(timeout_seconds, _watchdog_fire)
    watchdog.daemon = True
    watchdog.start()

    old_sig = None
    if hasattr(signal, "SIGALRM"):
        old_sig = signal.signal(signal.SIGALRM, _timeout_handler)
        signal.setitimer(signal.ITIMER_REAL, timeout_seconds)

    try:
        yield
    except KeyboardInterrupt:
        if timed_out.is_set():
            pytest.fail(f"Test timed out after {timeout_seconds} seconds")
        raise
    finally:
        watchdog.cancel()
        if hasattr(signal, "SIGALRM"):
            signal.setitimer(signal.ITIMER_REAL, 0)
            if old_sig is not None:
                signal.signal(signal.SIGALRM, old_sig)


def _build_mock_arb_tx(
    tx_hash: str,
    tx_index: int,
    bot_addr: str,
    pool_a: str,
    pool_b: str,
    profit_bnb: float = 0.5,
    gas_price_wei: int = int(5e9),
    gas_used: int = 200000,
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """Builds an atomic two-pool closed-loop arbitrage tx and receipt."""
    tx = {
        "hash": tx_hash,
        "from": bot_addr,
        "to": bot_addr,
        "gasPrice": hex(gas_price_wei),
        "transactionIndex": hex(tx_index),
        "value": "0x0",
    }
    receipt = {
        "transactionHash": tx_hash,
        "transactionIndex": hex(tx_index),
        "status": "0x1",
        "gasUsed": hex(gas_used),
        "effectiveGasPrice": hex(gas_price_wei),
        "logs": [
            _make_v2_swap_log(pool_a, bot_addr, bot_addr),
            _make_v2_swap_log(pool_b, bot_addr, bot_addr),
            _make_transfer_log(ADDR_WBNB, bot_addr, pool_a, int(1.0 * 1e18)),
            _make_transfer_log(ADDR_WBNB, pool_b, bot_addr, int((1.0 + profit_bnb) * 1e18)),
        ],
    }
    return tx, receipt


def _build_mock_regular_tx(
    tx_hash: str,
    tx_index: int,
    user_addr: str,
    pool_addr: str,
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """Builds a regular non-arbitrage swap transaction touching a pool."""
    tx = {
        "hash": tx_hash,
        "from": user_addr,
        "to": pool_addr,
        "gasPrice": hex(int(5e9)),
        "transactionIndex": hex(tx_index),
        "value": "0x0",
    }
    receipt = {
        "transactionHash": tx_hash,
        "transactionIndex": hex(tx_index),
        "status": "0x1",
        "gasUsed": hex(100000),
        "effectiveGasPrice": hex(int(5e9)),
        "logs": [
            _make_v2_swap_log(pool_addr, user_addr, user_addr),
            _make_transfer_log(ADDR_WBNB, user_addr, pool_addr, int(0.1 * 1e18)),
        ],
    }
    return tx, receipt


# =========================================================================
# Test 1: Out-of-order block arrival reordered for strictly sequential analysis
# =========================================================================
def test_out_of_order_arrival_processed_in_strict_order():
    with tempfile.TemporaryDirectory() as tmp_dir:
        out_dir = Path(tmp_dir)
        orch = FollowOrchestrator(
            endpoints=["http://mock-rpc-1"],
            out_dir=out_dir,
            per_endpoint_rps=10.0,
            per_endpoint_concurrency=2,
        )

        pool_1 = "0x000000000000000000000000000000000000p001"
        user_1 = "0x000000000000000000000000000000000000u001"

        def _make_block(bn: int, ts: int):
            tx, rc = _build_mock_regular_tx(f"0x{bn:04x}tx", 0, user_1, pool_1)
            return {
                "block": {
                    "number": hex(bn),
                    "timestamp": hex(ts),
                    "miner": user_1,
                    "transactions": [tx],
                },
                "receipts": [rc],
            }

        # Simulate out-of-order arrivals in fetched_buffer: 102 arrives, then 100, then 101
        orch.current_expected_block = 100
        orch.head_block = 102

        orch.fetched_buffer[102] = (_make_block(102, 1700000020), "http://ep1", 50.0)
        orch.fetched_buffer[100] = (_make_block(100, 1700000000), "http://ep1", 30.0)
        orch.fetched_buffer[101] = (_make_block(101, 1700000010), "http://ep1", 40.0)

        # Process sequential blocks as orch main loop does
        processed_sequence = []
        while orch.current_expected_block in orch.fetched_buffer:
            raw_item, ep, dur = orch.fetched_buffer.pop(orch.current_expected_block)
            orch._process_single_block(raw_item, ep, dur)
            processed_sequence.append(orch.current_expected_block)
            orch.current_expected_block += 1

        assert processed_sequence == [100, 101, 102]

        # Verify output blocks file order
        blocks_files = list((out_dir / "blocks").glob("blocks_*.jsonl*"))
        assert len(blocks_files) >= 1
        written_bns = []
        for bf in blocks_files:
            with open(bf, "r", encoding="utf-8") as f:
                for line in f:
                    if line.strip():
                        written_bns.append(json.loads(line)["block_number"])
        assert written_bns == [100, 101, 102]


# =========================================================================
# Test 2: Streaming ring buffer triggers 100% equivalent to batch mode
# =========================================================================
def test_cross_block_lookback_equivalent_to_batch_mode():
    bot_addr = "0x000000000000000000000000000000000000a001"
    user_addr = "0x000000000000000000000000000000000000u001"
    pool_a = "0x000000000000000000000000000000000000p001"
    pool_b = "0x000000000000000000000000000000000000p002"
    pool_c = "0x000000000000000000000000000000000000p003"
    pool_x = "0x000000000000000000000000000000000000pxxx"

    # Construct 5 blocks with diverse trigger scenarios
    # Block 10: Regular user tx touching pool_a (future cross-block trigger)
    u_tx1, u_rc1 = _build_mock_regular_tx("0x10tx0", 0, user_addr, pool_a)
    b10 = {
        "block": {"number": "0xa", "timestamp": "0x6500000a", "miner": user_addr, "transactions": [u_tx1]},
        "receipts": [u_rc1],
    }

    # Block 11: Regular user tx touching pool_b
    u_tx2, u_rc2 = _build_mock_regular_tx("0x11tx0", 0, user_addr, pool_b)
    b11 = {
        "block": {"number": "0xb", "timestamp": "0x6500000b", "miner": user_addr, "transactions": [u_tx2]},
        "receipts": [u_rc2],
    }

    # Block 12: Arb touching pool_a and pool_c -> should cross-block trigger from Block 10 (gap = 2)
    arb_tx1, arb_rc1 = _build_mock_arb_tx("0x12tx0", 0, bot_addr, pool_a, pool_c, profit_bnb=0.5)
    b12 = {
        "block": {"number": "0xc", "timestamp": "0x6500000c", "miner": user_addr, "transactions": [arb_tx1]},
        "receipts": [arb_rc1],
    }

    # Block 13: User tx on pool_b, immediately followed by Arb on pool_b and pool_c -> same block adjacent
    u_tx3, u_rc3 = _build_mock_regular_tx("0x13tx0", 0, user_addr, pool_b)
    arb_tx2, arb_rc2 = _build_mock_arb_tx("0x13tx1", 1, bot_addr, pool_b, pool_c, profit_bnb=0.4)
    b13 = {
        "block": {"number": "0xd", "timestamp": "0x6500000d", "miner": user_addr, "transactions": [u_tx3, arb_tx2]},
        "receipts": [u_rc3, arb_rc2],
    }

    # Block 14: Arb on pool_x (unknown pool) -> NOT_FOUND or LOOKBACK_TRUNCATED
    arb_tx3, arb_rc3 = _build_mock_arb_tx("0x14tx0", 0, bot_addr, pool_x, pool_c, profit_bnb=0.3)
    b14 = {
        "block": {"number": "0xe", "timestamp": "0x6500000e", "miner": user_addr, "transactions": [arb_tx3]},
        "receipts": [arb_rc3],
    }

    raw_blocks = [b10, b11, b12, b13, b14]

    # Mode A: Batch mode using resolve_triggers_for_window
    batch_analyses = [
        analyze_block(
            block=b["block"],
            receipts=b["receipts"],
            bnb_usd_price=600.0,
            priced_tokens={},
            token_meta=DEFAULT_TEST_TOKEN_META,
        )
        for b in raw_blocks
    ]
    resolve_triggers_for_window(raw_blocks, batch_analyses, lookback_blocks=40)
    batch_arbs = [a for ba in batch_analyses for a in ba.arbs]

    # Mode B: Streaming mode using LookbackRingBuffer
    ring_buffer = LookbackRingBuffer(lookback_blocks=40)
    streaming_arbs = []
    for b in raw_blocks:
        st_analysis = analyze_block(
            block=b["block"],
            receipts=b["receipts"],
            bnb_usd_price=600.0,
            priced_tokens={},
            token_meta=DEFAULT_TEST_TOKEN_META,
        )
        ring_buffer.resolve_triggers(st_analysis, b)
        streaming_arbs.extend(st_analysis.arbs)

    assert len(batch_arbs) == len(streaming_arbs)
    for b_arb, s_arb in zip(batch_arbs, streaming_arbs):
        assert b_arb.tx_hash == s_arb.tx_hash
        assert b_arb.trigger_type == s_arb.trigger_type
        assert b_arb.trigger_tx_hash == s_arb.trigger_tx_hash
        assert b_arb.trigger_gap == s_arb.trigger_gap
        assert b_arb.prev_trigger_block_gap == s_arb.prev_trigger_block_gap
        assert b_arb.prev_trigger_time_gap_ms == s_arb.prev_trigger_time_gap_ms


# =========================================================================
# Test 3: Endpoint failure cooldown (>=5 failures) & backoff & rotation
# =========================================================================
def test_endpoint_cooldown_and_failover():
    urls = ["http://ep1", "http://ep2", "http://ep3"]
    mgr = EndpointManager(urls=urls, per_endpoint_rps=5.0, per_endpoint_concurrency=2)

    ep1 = mgr.endpoints["http://ep1"]
    ep2 = mgr.endpoints["http://ep2"]
    ep3 = mgr.endpoints["http://ep3"]

    # ep1 fails 4 times -> still DEGRADED, not in COOLDOWN
    for _ in range(4):
        mgr.record_failure(ep1, "timeout")
    assert ep1.last_status == "DEGRADED"
    assert time.time() >= ep1.cooldown_until

    # 5th failure -> triggers 60s COOLDOWN
    mgr.record_failure(ep1, "timeout")
    assert ep1.last_status == "COOLDOWN"
    assert ep1.cooldown_until > time.time() + 50.0

    # ep1 must not be selected while in cooldown
    for _ in range(10):
        selected = mgr.get_healthy_endpoint()
        assert selected is not None
        assert selected.url in ("http://ep2", "http://ep3")

    # ep2 receives 429 rate limit -> exponential backoff
    mgr.record_failure(ep2, "HTTP Error 429: Too Many Requests")
    assert ep2.last_status == "BACKOFF"
    assert ep2.cooldown_until > time.time()
    assert ep2.backoff_seconds == 4.0  # 2.0 * 2.0


# =========================================================================
# Test 4: Lag exceeding max-lag records GAP and skips ahead
# =========================================================================
def test_max_lag_exceeded_records_gap_and_skips():
    with tempfile.TemporaryDirectory() as tmp_dir:
        out_dir = Path(tmp_dir)
        orch = FollowOrchestrator(
            endpoints=["http://mock-rpc"],
            out_dir=out_dir,
            max_lag_blocks=100,
        )

        orch.current_expected_block = 1000
        orch.head_block = 1250  # Lag = 250 > max_lag (100)

        # Simulate lag check from main run loop
        current_lag = orch.head_block - orch.current_expected_block
        assert current_lag > orch.max_lag_blocks

        skip_to = orch.head_block
        orch.output_mgr.record_gap(
            start_block=orch.current_expected_block,
            end_block=skip_to - 1,
            reason="MAX_LAG_EXCEEDED",
            head_block=orch.head_block,
        )
        orch.ring_buffer.reset()
        orch.current_expected_block = skip_to

        assert orch.current_expected_block == 1250
        assert orch.ring_buffer.continuous_blocks_count == 0

        # Verify gaps.jsonl written
        gaps_file = out_dir / "gaps.jsonl"
        assert gaps_file.exists()
        with open(gaps_file, "r", encoding="utf-8") as f:
            lines = [json.loads(line) for line in f if line.strip()]
        assert len(lines) == 1
        assert lines[0]["start_block"] == 1000
        assert lines[0]["end_block"] == 1249
        assert lines[0]["count"] == 250
        assert lines[0]["reason"] == "MAX_LAG_EXCEEDED"


# =========================================================================
# Test 5: Hourly file rotation and atomic .sealed renaming
# =========================================================================
def test_hourly_rolling_and_sealed_rename():
    with tempfile.TemporaryDirectory() as tmp_dir:
        out_dir = Path(tmp_dir)
        out_mgr = OutputManager(out_dir=out_dir)

        user_addr = "0x000000000000000000000000000000000000u001"
        raw_dummy = {"block": {}, "receipts": []}

        # Block at 2026-10-03T10:15:00 UTC (timestamp 1791022500)
        ts_10 = 1791022500
        ana_10 = BlockCensusAnalysis(
            block_number=100,
            block_timestamp=ts_10,
            miner=user_addr,
            tx_count=5,
            non_system_gas_price_median=5e9,
            last_three_txs=[],
            last_non_system_tx={"from": user_addr},
            arbs=[],
            failed_tx_count_by_arb_entities=0,
            failed_tx_burned_gas_usd=0.0,
        )
        out_mgr.write_block_and_arbs(ana_10, raw_dummy, "http://ep1", 20.0, 0)

        # Check hour 10 files created
        h10_blocks = out_dir / "blocks" / "blocks_20261003T10.jsonl"
        assert h10_blocks.exists()

        # Block at 2026-10-03T11:05:00 UTC (timestamp 1791025500)
        ts_11 = 1791025500
        ana_11 = BlockCensusAnalysis(
            block_number=101,
            block_timestamp=ts_11,
            miner=user_addr,
            tx_count=6,
            non_system_gas_price_median=5e9,
            last_three_txs=[],
            last_non_system_tx={"from": user_addr},
            arbs=[],
            failed_tx_count_by_arb_entities=0,
            failed_tx_burned_gas_usd=0.0,
        )
        out_mgr.write_block_and_arbs(ana_11, raw_dummy, "http://ep1", 25.0, 0)

        # Hour 10 file must be sealed
        h10_sealed = out_dir / "blocks" / "blocks_20261003T10.jsonl.sealed"
        assert h10_sealed.exists()
        assert not h10_blocks.exists()

        # Hour 11 file is active
        h11_blocks = out_dir / "blocks" / "blocks_20261003T11.jsonl"
        assert h11_blocks.exists()

        # Explicit shutdown seals remaining open files
        out_mgr.seal_current_hourly_files()
        h11_sealed = out_dir / "blocks" / "blocks_20261003T11.jsonl.sealed"
        assert h11_sealed.exists()
        assert not h11_blocks.exists()


# =========================================================================
# Test 6: tail_raw written strictly upon net profit threshold with context
# =========================================================================
def test_tail_raw_written_only_on_threshold_with_context():
    with tempfile.TemporaryDirectory() as tmp_dir:
        out_dir = Path(tmp_dir)
        out_mgr = OutputManager(
            out_dir=out_dir,
            tail_net_usd=2.0,
            tail_context_blocks=2,
        )
        user_addr = "0x000000000000000000000000000000000000u001"

        def _make_analysis(bn: int, net_profit: Optional[float]):
            arbs = []
            if net_profit is not None:
                arbs.append(
                    ArbTransactionRecord(
                        block_number=bn,
                        tx_hash=f"0x{bn:04x}",
                        tx_index=0,
                        block_tx_count=1,
                        relative_position=0.0,
                        tx_from=user_addr,
                        tx_to=user_addr,
                        gas_used=100000,
                        effective_gas_price=int(5e9),
                        block_non_system_gas_price_median=5e9,
                        gas_cost_bnb=0.0005,
                        gas_cost_usd=0.3,
                        gross_profit_usd=net_profit + 0.3,
                        net_profit_usd=net_profit,
                        bribe_ratio=0.1,
                        pools=[],
                        trigger_type="NOT_FOUND",
                        trigger_tx_hash=None,
                        trigger_gap=None,
                        prev_trigger_block_gap=None,
                        prev_trigger_time_gap_ms=None,
                        unpriced_tokens_count=0,
                        unpriced_tokens=[],
                        has_wbnb_withdrawal=False,
                        arb_entity=user_addr,
                        arb_subclass="PRICED_ARB",
                    )
                )
            return BlockCensusAnalysis(
                block_number=bn,
                block_timestamp=1700000000 + bn,
                miner=user_addr,
                tx_count=1,
                non_system_gas_price_median=5e9,
                last_three_txs=[],
                last_non_system_tx={"from": user_addr},
                arbs=arbs,
                failed_tx_count_by_arb_entities=0,
                failed_tx_burned_gas_usd=0.0,
            )

        # Block 50: net profit 0.5 < 2.0 -> no tail_raw
        raw_50 = {"block": {"number": hex(50)}, "receipts": []}
        out_mgr.write_block_and_arbs(_make_analysis(50, 0.5), raw_50, "http://ep1", 10.0, 0)
        assert len(list(out_mgr.tail_raw_dir.glob("*.jsonl.gz"))) == 0

        # Block 51: no arb -> no tail_raw
        raw_51 = {"block": {"number": hex(51)}, "receipts": []}
        out_mgr.write_block_and_arbs(_make_analysis(51, None), raw_51, "http://ep1", 10.0, 0)
        assert len(list(out_mgr.tail_raw_dir.glob("*.jsonl.gz"))) == 0

        # Block 52: net profit 5.0 >= 2.0 -> tail event!
        raw_52 = {"block": {"number": hex(52)}, "receipts": []}
        out_mgr.write_block_and_arbs(_make_analysis(52, 5.0), raw_52, "http://ep1", 10.0, 0)

        tail_files = list(out_mgr.tail_raw_dir.glob("tail_block_52.jsonl.gz"))
        assert len(tail_files) == 1

        # Check content includes 2 context blocks (50, 51) + tail block (52) = 3 blocks
        items = read_raw_blocks_gz(tail_files[0])
        assert len(items) == 3
        bns = [int(it["block"]["number"], 16) for it in items]
        assert bns == [50, 51, 52]


# =========================================================================
# Test 7: Disk quota breach stops tail_raw while small files continue
# =========================================================================
def test_disk_quota_stops_tail_raw():
    with tempfile.TemporaryDirectory() as tmp_dir:
        out_dir = Path(tmp_dir)
        # Quota tiny (0.000001 GB ~ 1 KB)
        out_mgr = OutputManager(
            out_dir=out_dir,
            disk_quota_gb=0.000001,
            tail_net_usd=1.0,
        )

        user_addr = "0x000000000000000000000000000000000000u001"
        # Pre-create a dummy file larger than 10KB to trigger quota
        with open(out_dir / "large_dummy.bin", "wb") as f:
            f.write(b"0" * 20000)

        ana = BlockCensusAnalysis(
            block_number=100,
            block_timestamp=1700000000,
            miner=user_addr,
            tx_count=1,
            non_system_gas_price_median=5e9,
            last_three_txs=[],
            last_non_system_tx={"from": user_addr},
            arbs=[
                ArbTransactionRecord(
                    block_number=100,
                    tx_hash="0x100tx",
                    tx_index=0,
                    block_tx_count=1,
                    relative_position=0.0,
                    tx_from=user_addr,
                    tx_to=user_addr,
                    gas_used=100000,
                    effective_gas_price=int(5e9),
                    block_non_system_gas_price_median=5e9,
                    gas_cost_bnb=0.0005,
                    gas_cost_usd=0.3,
                    gross_profit_usd=10.0,
                    net_profit_usd=9.7,
                    bribe_ratio=0.03,
                    pools=[],
                    trigger_type="NOT_FOUND",
                    trigger_tx_hash=None,
                    trigger_gap=None,
                    prev_trigger_block_gap=None,
                    prev_trigger_time_gap_ms=None,
                    unpriced_tokens_count=0,
                    unpriced_tokens=[],
                    has_wbnb_withdrawal=False,
                    arb_entity=user_addr,
                    arb_subclass="PRICED_ARB",
                )
            ],
            failed_tx_count_by_arb_entities=0,
            failed_tx_burned_gas_usd=0.0,
        )

        raw_item = {"block": {"number": "0x64"}, "receipts": []}
        out_mgr.write_block_and_arbs(ana, raw_item, "http://ep1", 10.0, 0)

        # tail_raw must NOT be created due to quota
        assert len(list(out_mgr.tail_raw_dir.glob("*.jsonl.gz"))) == 0
        assert out_mgr.tail_raw_stopped_by_quota is True

        # status.json reflects flag
        out_mgr.write_status(
            processed_blocks=1,
            current_lag=0,
            head_block=100,
            last_processed_block=100,
            endpoint_summary={},
        )
        with open(out_mgr.status_file, "r", encoding="utf-8") as f:
            status_data = json.load(f)
        assert status_data["tail_raw_stopped_by_quota"] is True


# =========================================================================
# Test 8: Resume restart picks up from last saved block + 1
# =========================================================================
def test_resume_from_last_processed_block_plus_one():
    with tempfile.TemporaryDirectory() as tmp_dir:
        out_dir = Path(tmp_dir)
        blocks_dir = out_dir / "blocks"
        blocks_dir.mkdir(parents=True, exist_ok=True)

        # Write existing block summaries up to 502
        bfile = blocks_dir / "blocks_20261003T10.jsonl.sealed"
        with open(bfile, "w", encoding="utf-8") as f:
            for bn in [500, 501, 502]:
                f.write(json.dumps({"block_number": bn}) + "\n")

        orch = FollowOrchestrator(
            endpoints=["http://mock-rpc"],
            out_dir=out_dir,
            start_block_arg="latest",
            max_lag_blocks=3000,
        )

        with patch.object(orch, "poll_chain_head", return_value=510):
            orch.head_block = 510
            with patch("tools.bsc_census_follow.fetch_token_meta_online", return_value={}):
                orch.init_environment()

        # Verified picked up 502 + 1 = 503
        assert orch.current_expected_block == 503


# =========================================================================
# Test 9: Rollup calculations match manual reference figures exactly
# =========================================================================
def test_rollup_metrics_math_exact():
    with tempfile.TemporaryDirectory() as tmp_dir:
        out_dir = Path(tmp_dir)
        blocks_dir = out_dir / "blocks"
        arbs_dir = out_dir / "arbs"
        blocks_dir.mkdir(parents=True, exist_ok=True)
        arbs_dir.mkdir(parents=True, exist_ok=True)

        user_addr = "0x000000000000000000000000000000000000u001"
        builder_1 = "0x000000000000000000000000000000000000b001"
        contract_1 = "0x000000000000000000000000000000000000c001"

        # Write 2 blocks
        b1 = {
            "block_number": 100,
            "block_timestamp": 1700000000,
            "miner": user_addr,
            "builder_key": builder_1,
            "tx_count": 50,
            "non_system_gas_price_median": 5e9,
            "arb_count": 2,
            "priced_net_profit_sum_usd": 7.0,
            "fetch_endpoint": "http://ep1",
            "fetch_duration_ms": 30.0,
            "head_lag_blocks": 0,
        }
        b2 = {
            "block_number": 101,
            "block_timestamp": 1700000003,
            "miner": user_addr,
            "builder_key": builder_1,
            "tx_count": 60,
            "non_system_gas_price_median": 5e9,
            "arb_count": 1,
            "priced_net_profit_sum_usd": 10.0,
            "fetch_endpoint": "http://ep1",
            "fetch_duration_ms": 35.0,
            "head_lag_blocks": 0,
        }
        with open(blocks_dir / "blocks_20261003T10.jsonl", "w", encoding="utf-8") as f:
            f.write(json.dumps(b1) + "\n")
            f.write(json.dumps(b2) + "\n")

        # Write 3 ARBs with known net profits: 2.0, 5.0, 10.0
        a1 = {
            "block_number": 100,
            "block_timestamp": 1700000000,
            "tx_hash": "0x1",
            "tx_to": contract_1,
            "builder_key": builder_1,
            "arb_subclass": "PRICED_ARB",
            "gross_profit_usd": 2.5,
            "gas_cost_usd": 0.5,
            "net_profit_usd": 2.0,
            "bribe_ratio": 0.2,
            "trigger_type": "BACKRUN_ADJACENT",
        }
        a2 = {
            "block_number": 100,
            "block_timestamp": 1700000000,
            "tx_hash": "0x2",
            "tx_to": contract_1,
            "builder_key": builder_1,
            "arb_subclass": "PRICED_ARB",
            "gross_profit_usd": 5.5,
            "gas_cost_usd": 0.5,
            "net_profit_usd": 5.0,
            "bribe_ratio": 0.09,
            "trigger_type": "CROSS_BLOCK",
            "prev_trigger_block_gap": 1,
        }
        a3 = {
            "block_number": 101,
            "block_timestamp": 1700000003,
            "tx_hash": "0x3",
            "tx_to": contract_1,
            "builder_key": builder_1,
            "arb_subclass": "PRICED_ARB",
            "gross_profit_usd": 11.0,
            "gas_cost_usd": 1.0,
            "net_profit_usd": 10.0,
            "bribe_ratio": 0.09,
            "trigger_type": "NOT_FOUND",
        }
        with open(arbs_dir / "arbs_20261003T10.jsonl", "w", encoding="utf-8") as f:
            f.write(json.dumps(a1) + "\n")
            f.write(json.dumps(a2) + "\n")
            f.write(json.dumps(a3) + "\n")

        # Run rollup
        rollup_json = out_dir / "rollup.json"
        rollup_md = out_dir / "rollup.md"
        data, md = run_rollup(out_dir, rollup_json, rollup_md, tail_threshold=4.0)

        full = data["full_period"]
        assert full["covered_blocks"] == 2
        assert full["total_transactions"] == 110
        assert full["total_arbs"] == 3
        assert full["priced_arbs_count"] == 3
        # Since n = 3 < 30, must be flagged DEGENERATE
        assert full["net_profit_dist"]["status"] == "DEGENERATE"
        assert full["net_profit_dist"]["sum"] == 17.0
        assert full["net_profit_dist"]["max"] == 10.0

        # Top 5 removal: with 3 elements, removing top 5 leaves 0.0
        assert full["net_profit_without_top5_usd"] == 0.0

        # Trigger breakdown
        tb = full["trigger_breakdown"]
        assert tb["BACKRUN_ADJACENT"]["count"] == 1
        assert tb["CROSS_BLOCK_GAP_1"]["count"] == 1
        assert tb["NOT_FOUND"]["count"] == 1

        # Tail events >= 4.0: a2 (5.0) and a3 (10.0) -> 2 events
        assert full["tail_events_count"] == 2
        assert {e["tx_hash"] for e in full["tail_events"]} == {"0x2", "0x3"}

        # HHI: 100% contract_1 -> 10000.0
        assert full["tx_to_hhi"] == 10000.0

        # Markdown report generated
        assert rollup_md.exists()
        assert len(md) > 200


# =========================================================================
# Test 10: FollowOrchestrator lifecycle with injected stop conditions
# =========================================================================
def test_orchestrator_lifecycle_with_stop_conditions():
    with tempfile.TemporaryDirectory() as tmp_dir:
        out_dir = Path(tmp_dir)
        stop_evt = threading.Event()
        orch = FollowOrchestrator(
            endpoints=["http://127.0.0.1:9"],
            out_dir=out_dir,
            max_blocks=2,
            start_block_arg="100",
            stop_event=stop_evt,
        )

        user_addr = "0x000000000000000000000000000000000000u001"
        pool_addr = "0x000000000000000000000000000000000000p001"

        def _mock_fetch(client, bn):
            tx, rc = _build_mock_regular_tx(f"0x{bn:04x}tx", 0, user_addr, pool_addr)
            return {
                "block": {
                    "number": hex(bn),
                    "timestamp": hex(1700000000 + bn),
                    "miner": user_addr,
                    "transactions": [tx],
                },
                "receipts": [rc],
            }

        # Mock online token meta, head poll, Pancake price, and block fetch
        with patch.object(orch, "poll_chain_head", return_value=105), \
             patch("tools.bsc_census_follow.query_pancake_v2_reserves_rpc", return_value=(600.0, "mock")), \
             patch("tools.bsc_census_follow.fetch_token_meta_online", return_value={}), \
             patch("tools.bsc_census_follow.fetch_block_and_receipts", side_effect=_mock_fetch):
            orch.run()

        # Must have processed at least max_blocks and stopped gracefully
        assert orch.processed_blocks_count >= 2
        assert orch.stop_event.is_set()

        # Status and sealed files exist
        assert orch.output_mgr.status_file.exists()
        sealed_blocks = list((out_dir / "blocks").glob("*.sealed"))
        assert len(sealed_blocks) >= 1

