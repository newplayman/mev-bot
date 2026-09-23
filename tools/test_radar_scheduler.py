#!/usr/bin/env python3
"""
Unit and regression tests for Work Package S1 & T1 (Audit 10: Resident Monitoring Scheduler & Topics).
Tests:
1. Disk watermark pause/warn/normal logic.
2. Single-instance lock acquisition and rejection.
3. Crash restart protection (<5 restarts/hour).
4. Topics configuration loading and verification.
5. Mutation tests on daily radar report generation (changing inputs changes output).
6. T3 Episode lifecycle tracking (open on excess spread, close when below fee).
7. Sandwich pattern detector.
8. Missing inputs produce null + reason without hardcoded fallbacks.
"""

import json
import os
import shutil
import tempfile
import time
from pathlib import Path
from unittest.mock import patch
import pytest

from tools.radar_scheduler import (
    SingleInstanceLock,
    CrashRestartTracker,
    check_disk_watermark,
    load_topics_config,
    T3EpisodeTracker,
    StockTokenMonitor,
    CorporateActionDetector,
    MorphoMonitor,
    LpFeeLvrEstimator,
    SandwichDetector,
    RadarScheduler,
    DEFAULT_TOPICS_FILE,
)


class TestDiskWatermark:
    def test_disk_watermark_thresholds(self, monkeypatch):
        # 1. Critical pause: free space < 10%
        def mock_disk_usage_5_pct(path):
            class Usage:
                total = 100_000_000_000
                free = 5_000_000_000  # 5%
                used = 95_000_000_000
            return Usage()

        monkeypatch.setattr(shutil, "disk_usage", mock_disk_usage_5_pct)
        res = check_disk_watermark()
        assert res["status"] == "PAUSE"
        assert res["can_write"] is False
        assert res["free_pct"] == 5.0
        assert "Writing paused" in res["message"]

        # 2. Warning: 10% <= free space < 20%
        def mock_disk_usage_15_pct(path):
            class Usage:
                total = 100_000_000_000
                free = 15_000_000_000  # 15%
                used = 85_000_000_000
            return Usage()

        monkeypatch.setattr(shutil, "disk_usage", mock_disk_usage_15_pct)
        res = check_disk_watermark()
        assert res["status"] == "WARN"
        assert res["can_write"] is True
        assert res["free_pct"] == 15.0

        # 3. Normal: free space >= 20%
        def mock_disk_usage_50_pct(path):
            class Usage:
                total = 100_000_000_000
                free = 50_000_000_000  # 50%
                used = 50_000_000_000
            return Usage()

        monkeypatch.setattr(shutil, "disk_usage", mock_disk_usage_50_pct)
        res = check_disk_watermark()
        assert res["status"] == "NORMAL"
        assert res["can_write"] is True
        assert res["free_pct"] == 50.0

    def test_scheduler_skips_write_on_disk_pause(self, monkeypatch, tmp_path):
        def mock_disk_usage_critical(path):
            class Usage:
                total = 100_000_000_000
                free = 2_000_000_000  # 2%
                used = 98_000_000_000
            return Usage()

        monkeypatch.setattr(shutil, "disk_usage", mock_disk_usage_critical)

        reports_dir = tmp_path / "reports"
        scheduler = RadarScheduler(
            lock_file=tmp_path / "lock.lock",
            restarts_file=tmp_path / "restarts.json",
            reports_dir=reports_dir,
        )

        rep = scheduler.run_cycle("2026-09-23")
        assert rep["disk_watermark"]["status"] == "PAUSE"
        # File must NOT have been written
        target_file = reports_dir / "2026-09-23" / "DAILY_RADAR.json"
        assert not target_file.exists(), "Report writing must be skipped when disk watermark is PAUSE"


class TestSingleInstanceLock:
    def test_single_instance_lock_rejection_and_release(self, tmp_path):
        lock_file = tmp_path / "test_radar.lock"

        lock1 = SingleInstanceLock(lock_file)
        lock2 = SingleInstanceLock(lock_file)

        # 1. Instance 1 acquires lock
        assert lock1.acquire() is True
        assert lock_file.exists()

        # 2. Instance 2 tries to acquire same lock -> rejected
        assert lock2.acquire() is False

        # 3. Instance 1 releases lock
        lock1.release()

        # 4. Instance 2 can now acquire lock
        assert lock2.acquire() is True
        lock2.release()


class TestCrashRestartTracker:
    def test_crash_restart_limit_protection(self, tmp_path):
        restarts_file = tmp_path / "restarts.json"
        tracker = CrashRestartTracker(restarts_file=restarts_file, max_restarts_per_hour=5, window_seconds=3600.0)

        base_time = 1_000_000.0

        # First 5 restarts within an hour are accepted
        for i in range(5):
            ok, msg = tracker.check_and_record(current_time=base_time + i * 60)
            assert ok is True, f"Restart {i+1} should be accepted"

        # 6th restart within the hour MUST be rejected
        ok, msg = tracker.check_and_record(current_time=base_time + 300)
        assert ok is False
        assert "CRASH_LOOP_DETECTED" in msg

        # After window expires (1 hour later), restart is allowed again
        ok, msg = tracker.check_and_record(current_time=base_time + 3700.0)
        assert ok is True


class TestTopicsConfig:
    def test_canonical_topics_config(self):
        cfg = load_topics_config(DEFAULT_TOPICS_FILE)
        assert "swaps" in cfg
        assert "liquidity" in cfg
        assert "pools" in cfg

        swaps = cfg["swaps"]
        assert len(swaps) == 4
        assert swaps["univ3_swap"] == "0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67"
        assert swaps["univ4_swap"] == "0x40e9cecb9f5f1f1c5b9c97dec2917b7ee92e57ba5563708daca94dd84ad7112f"
        assert swaps["pancake_v3_swap"] == "0x19b47279256b2a23a1665c810c8d55a1758940ee09377d4f8d26497a3577dc83"
        assert swaps["univ2_swap"] == "0xd78ad95fa46c994b6551d0da85fc275fe613ce37657fb8d5e3d130840159d822"

        liquidity = cfg["liquidity"]
        assert len(liquidity) == 4
        assert liquidity["univ3_mint"] == "0x7a53080ba414158be7ec69b987b5fb7d07dee101fe85488f0853ae16239d0bde"
        assert liquidity["univ3_burn"] == "0x0c396cd989a39f4459b5fa1aed6a9a8dcdbc45908acfd67e028cd568da98982c"
        assert liquidity["univ4_modify_liquidity"] == "0xf208f4912782fd25c7f114ca3723a2d5dd6f3bcc3ac8db5af63baa85f711d5ec"
        assert liquidity["univ2_sync"] == "0x1c411e9a96e071241c2f21f7726b17ae89e3cab4c78be50e062b03a9fffbbad1"

        pools = cfg["pools"]
        assert len(pools) == 11
        assert pools["univ3_pool_created"] == "0x783cca1c0412dd0d695e784568c96da2e9c22ff989357a2e8b1d9b2b4e6b7118"
        assert pools["univ4_initialize"] == "0xdd466e674ea557f56295e2d0218a125ea4b4f0f6f3307b95f85e6110838d6438"
        assert pools["morpho_create_market"] == "0xac4b2400f169220b0c0afdde7a0b32e775ba727ea1cb30b35f935cdaab8683ac"
        assert pools["morpho_borrow"] == "0x570954540bed6b1304a87dfe815a5eda4a648f7097a16240dcd85c9b5fd42a43"
        assert pools["morpho_flash_loan"] == "0xc76f1b4fe4396ac07a9fa55a415d4ca430e72651d37d3401f3bed7cb13fc4f12"

    def test_missing_topics_file_raises_error(self, tmp_path):
        with pytest.raises(FileNotFoundError):
            load_topics_config(tmp_path / "nonexistent.toml")

    def test_malformed_topics_file_raises_error(self, tmp_path):
        bad_toml = tmp_path / "bad.toml"
        bad_toml.write_text("[swaps]\nuniv3_swap = '0x123'\n")  # missing liquidity and pools
        with pytest.raises(ValueError, match="Missing required group"):
            load_topics_config(bad_toml)


class TestMutationReportGeneration:
    """Mutation tests: changing inputs must change output. No hardcoded results."""

    def test_mutation_swaps_change_episode_and_excess(self, tmp_path):
        reports_dir = tmp_path / "reports"
        scheduler = RadarScheduler(
            lock_file=tmp_path / "lock.lock",
            restarts_file=tmp_path / "restarts.json",
            reports_dir=reports_dir,
        )

        # Base Input A
        swaps_A = [
            {
                "pool": "0x1111111111111111111111111111111111111111",
                "asset_pair": "WETH/USDG",
                "block_number": 100,
                "tx_hash": "0xaaa1",
                "sqrt_price_x96": 2 << 96,
                "fee_bps": 10,
                "category": "MAIN",
            },
            {
                "pool": "0x2222222222222222222222222222222222222222",
                "asset_pair": "WETH/USDG",
                "block_number": 100,
                "tx_hash": "0xaaa2",
                "sqrt_price_x96": (2 << 96) + ((2 << 96) * 50 // 10000),  # spread ~100 bps
                "fee_bps": 10,
                "category": "MAIN",
            },
        ]

        rep_A = scheduler.run_cycle("2026-09-23", swaps_input=swaps_A)

        # Mutated Input B (change sqrt_price of pool B to much wider spread)
        scheduler_B = RadarScheduler(
            lock_file=tmp_path / "lock2.lock",
            restarts_file=tmp_path / "restarts2.json",
            reports_dir=reports_dir,
        )
        swaps_B = [
            {
                "pool": "0x1111111111111111111111111111111111111111",
                "asset_pair": "WETH/USDG",
                "block_number": 100,
                "tx_hash": "0xaaa1",
                "sqrt_price_x96": 2 << 96,
                "fee_bps": 10,
                "category": "MAIN",
            },
            {
                "pool": "0x2222222222222222222222222222222222222222",
                "asset_pair": "WETH/USDG",
                "block_number": 100,
                "tx_hash": "0xaaa2",
                "sqrt_price_x96": (2 << 96) + ((2 << 96) * 300 // 10000),  # spread ~600 bps!
                "fee_bps": 10,
                "category": "MAIN",
            },
        ]
        rep_B = scheduler_B.run_cycle("2026-09-23", swaps_input=swaps_B)

        # Output MUST differ because inputs differed
        assert rep_A != rep_B
        active_A = scheduler.t3_tracker.active_episodes
        active_B = scheduler_B.t3_tracker.active_episodes
        key = "0x1111111111111111111111111111111111111111:0x2222222222222222222222222222222222222222"
        assert active_A[key]["peak_excess_bps"] != active_B[key]["peak_excess_bps"]
        assert active_B[key]["peak_excess_bps"] > active_A[key]["peak_excess_bps"]

    def test_mutation_stock_token_data(self, tmp_path):
        scheduler = RadarScheduler(
            lock_file=tmp_path / "lock.lock",
            restarts_file=tmp_path / "restarts.json",
            reports_dir=tmp_path / "reports",
        )

        toks_1 = [{"symbol": "NVDA", "address": "0x123", "mock_dex_price": 120.5}]
        toks_2 = [{"symbol": "NVDA", "address": "0x123", "mock_dex_price": 135.0}]

        rep_1 = scheduler.run_cycle("2026-09-23", stock_tokens_input=toks_1)
        rep_2 = scheduler.run_cycle("2026-09-23", stock_tokens_input=toks_2)

        assert rep_1["stock_tokens"]["data"]["NVDA"]["dex_price"] != rep_2["stock_tokens"]["data"]["NVDA"]["dex_price"]
        assert rep_1["stock_tokens"]["data"]["NVDA"]["dex_price"] == 120.5
        assert rep_2["stock_tokens"]["data"]["NVDA"]["dex_price"] == 135.0


class TestMissingDataContract:
    def test_missing_data_returns_null_and_reason_never_hardcoded(self, tmp_path):
        scheduler = RadarScheduler(
            lock_file=tmp_path / "lock.lock",
            restarts_file=tmp_path / "restarts.json",
            reports_dir=tmp_path / "reports",
        )

        # Call with no inputs (all None)
        rep = scheduler.run_cycle("2026-09-23")

        # 1. Stock tokens
        assert rep["stock_tokens"]["status"] == "INCOMPLETE"
        assert rep["stock_tokens"]["data"] is None
        assert rep["stock_tokens"]["reason"] is not None

        # 2. Morpho markets
        assert rep["morpho_markets"]["status"] == "INCOMPLETE"
        assert rep["morpho_markets"]["data"] is None
        assert rep["morpho_markets"]["reason"] == "NO_MORPHO_LOGS_AVAILABLE"

        # 3. LP fees & LVR
        assert rep["lp_fees_and_lvr"]["status"] == "INCOMPLETE"
        assert rep["lp_fees_and_lvr"]["data"] is None
        assert rep["lp_fees_and_lvr"]["reason"] == "INSUFFICIENT_24H_HISTORY"

        # Verify no hardcoded 4538 or forbidden magic numbers appear in the report
        rep_str = json.dumps(rep)
        assert "4538" not in rep_str
        assert "288853" not in rep_str


class TestT3EpisodeLifecycle:
    def test_episode_opens_and_closes_across_blocks(self):
        tracker = T3EpisodeTracker()

        pool_a = "0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
        pool_b = "0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"

        # Block 100: spread is 100 bps > fee 20 bps -> Episode opens
        swaps_100 = [
            {"pool": pool_a, "asset_pair": "WETH/USDG", "block_number": 100, "tx_hash": "0x1", "sqrt_price_x96": 2 << 96, "fee_bps": 10},
            {"pool": pool_b, "asset_pair": "WETH/USDG", "block_number": 100, "tx_hash": "0x2", "sqrt_price_x96": (2 << 96) + ((2 << 96) * 50 // 10000), "fee_bps": 10},
        ]
        res1 = tracker.process_swaps(swaps_100)
        assert res1["active_episodes_count"] == 1
        assert res1["episodes_count"] == 0

        # Block 101: spread is even wider (200 bps) -> Episode continues, peak updated
        swaps_101 = [
            {"pool": pool_a, "asset_pair": "WETH/USDG", "block_number": 101, "tx_hash": "0x3", "sqrt_price_x96": 2 << 96, "fee_bps": 10},
            {"pool": pool_b, "asset_pair": "WETH/USDG", "block_number": 101, "tx_hash": "0x4", "sqrt_price_x96": (2 << 96) + ((2 << 96) * 100 // 10000), "fee_bps": 10},
        ]
        res2 = tracker.process_swaps(swaps_101)
        assert res2["active_episodes_count"] == 1
        key = f"{pool_a}:{pool_b}"
        assert tracker.active_episodes[key]["duration_blocks"] == 2

        # Block 102: prices converge (spread 5 bps < fee 20 bps) -> Episode closes
        swaps_102 = [
            {"pool": pool_a, "asset_pair": "WETH/USDG", "block_number": 102, "tx_hash": "0x5", "sqrt_price_x96": 2 << 96, "fee_bps": 10},
            {"pool": pool_b, "asset_pair": "WETH/USDG", "block_number": 102, "tx_hash": "0x6", "sqrt_price_x96": (2 << 96) + ((2 << 96) * 2 // 10000), "fee_bps": 10},
        ]
        res3 = tracker.process_swaps(swaps_102)
        assert res3["active_episodes_count"] == 0
        assert res3["episodes_count"] == 1

        closed_ep = res3["episodes"][0]
        assert closed_ep["opened_block"] == 100
        assert closed_ep["closed_block"] == 102
        assert closed_ep["duration_blocks"] == 2
        assert closed_ep["peak_excess_bps"] > 0


class TestSandwichDetector:
    def test_sandwich_detected_in_block(self):
        detector = SandwichDetector()

        txs = [
            {"block_number": 500, "hash": "0xtx1", "sender": "0xattacker", "token": "0xtoken1", "action": "BUY"},
            {"block_number": 500, "hash": "0xtx2", "sender": "0xvictim", "token": "0xtoken1", "action": "BUY"},
            {"block_number": 500, "hash": "0xtx3", "sender": "0xattacker", "token": "0xtoken1", "action": "SELL"},
        ]

        res = detector.detect_block(txs)
        assert res["status"] == "OK"
        assert res["detected_count"] == 1
        pattern = res["patterns"][0]
        assert pattern["frontrun_tx"] == "0xtx1"
        assert pattern["victim_tx"] == "0xtx2"
        assert pattern["backrun_tx"] == "0xtx3"
        assert pattern["attacker"] == "0xattacker"

    def test_no_sandwich_when_no_victim(self):
        detector = SandwichDetector()
        txs = [
            {"block_number": 500, "hash": "0xtx1", "sender": "0xattacker", "token": "0xtoken1", "action": "BUY"},
            {"block_number": 500, "hash": "0xtx3", "sender": "0xattacker", "token": "0xtoken1", "action": "SELL"},
        ]
        res = detector.detect_block(txs)
        assert res["detected_count"] == 0
