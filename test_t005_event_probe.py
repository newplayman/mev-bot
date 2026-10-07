#!/usr/bin/env python3
"""
Test Suite for T005i Event Probe & Offline Decoder.
Strict Injected RPC Stub & Offline Unit Tests:
- Positive event ABI (Liquidate, V3 PoolCreated, V4 Initialize with signed int24)
- Malformed bounds (out of range address, uint24, int24, wrong word counts)
- FlashLoan is NEVER classified as Liquidate
- Deduplication and reorg filtering
- Coverage gap handling (missing RPC range -> status PARTIAL/UNKNOWN, never error -> zero)
- P4 pause denies upstream (exit code 42)
- Health freshness <= 1.0s enforcement
- Port 8547 rejection & localhost:18600 enforcement
- Manifest source URL validation
"""

import io
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import time
import unittest
from unittest.mock import MagicMock, patch

from tools.chain_census.t005_event_probe import (
    TOPIC_MORPHO_LIQUIDATE,
    TOPIC_V3_POOL_CREATED,
    TOPIC_V4_INITIALIZE,
    TOPIC_MORPHO_FLASH_LOAN,
    decode_address,
    decode_uint24,
    decode_int24,
    decode_uint160,
    decode_log,
    decode_morpho_liquidate,
    decode_v3_pool_created,
    decode_v4_initialize,
    validate_rpc_url,
    check_p4_pause_file,
    check_health_file,
    process_logs_batch,
    run_offline_decoder,
    run_online_probe,
    SecurityViolationError,
    UpstreamHealthError,
)

# External TMPDIR for retaining test fixtures without committing them to git
EXTERNAL_FIXTURES_DIR = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/tmp_t005i_fixtures")


class TestT005EventProbe(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        EXTERNAL_FIXTURES_DIR.mkdir(parents=True, exist_ok=True)

    def test_01_positive_morpho_liquidate_abi(self):
        """Tests standard Liquidate event decoding with 5 data words and 4 topics."""
        market_id = "0x" + "11" * 32
        caller_addr = "0x" + "a1" * 20
        borrower_addr = "0x" + "b2" * 20

        # Construct padded topics
        t0 = TOPIC_MORPHO_LIQUIDATE
        t1 = market_id
        t2 = "0x" + "00" * 12 + "a1" * 20
        t3 = "0x" + "00" * 12 + "b2" * 20

        # Construct 5 data words (uint256 values: 1000, 950, 1100, 0, 0)
        repaid_assets = 1000
        repaid_shares = 950
        seized_assets = 1100
        bad_debt_assets = 0
        bad_debt_shares = 0

        data_hex = "0x" + "".join([
            repaid_assets.to_bytes(32, "big").hex(),
            repaid_shares.to_bytes(32, "big").hex(),
            seized_assets.to_bytes(32, "big").hex(),
            bad_debt_assets.to_bytes(32, "big").hex(),
            bad_debt_shares.to_bytes(32, "big").hex(),
        ])

        raw_log = {
            "address": "0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
            "topics": [t0, t1, t2, t3],
            "data": data_hex,
            "blockNumber": "0x100",
            "blockHash": "0xblock100",
            "transactionHash": "0xtx01",
            "logIndex": "0x0",
        }

        event, err = decode_log(raw_log, verified_emitters=set())
        self.assertIsNone(err)
        self.assertIsNotNone(event)
        self.assertEqual(event["event_name"], "morpho_liquidate")
        self.assertEqual(event["caller"], caller_addr.lower())
        self.assertEqual(event["borrower"], borrower_addr.lower())
        self.assertEqual(event["repaid_assets"], "1000")
        self.assertEqual(event["seized_assets"], "1100")
        self.assertIsNone(event["usd_value"])
        self.assertFalse(event["pnl_calculable"])
        self.assertTrue(event["protocol_identity_unverified"])

    def test_02_positive_v3_pool_created_abi(self):
        """Tests Uniswap V3 PoolCreated event decoding."""
        token0 = "0x" + "11" * 20
        token1 = "0x" + "22" * 20
        fee = 3000
        tick_spacing = 60
        pool = "0x" + "33" * 20

        t0 = TOPIC_V3_POOL_CREATED
        t1 = "0x" + "00" * 12 + "11" * 20
        t2 = "0x" + "00" * 12 + "22" * 20
        t3 = "0x" + "00" * 29 + fee.to_bytes(3, "big").hex()

        data_hex = "0x" + "".join([
            tick_spacing.to_bytes(32, "big", signed=True).hex(),
            ("00" * 12 + "33" * 20),
        ])

        raw_log = {
            "address": "0x1f98431c8ad98523631ae4a59f267346ea31f984",
            "topics": [t0, t1, t2, t3],
            "data": data_hex,
            "blockNumber": "0x200",
            "blockHash": "0xblock200",
            "transactionHash": "0xtx02",
            "logIndex": "0x1",
        }

        event, err = decode_log(raw_log, verified_emitters=set())
        self.assertIsNone(err)
        self.assertIsNotNone(event)
        self.assertEqual(event["event_name"], "v3_pool_created")
        self.assertEqual(event["token0"], token0.lower())
        self.assertEqual(event["token1"], token1.lower())
        self.assertEqual(event["fee"], 3000)
        self.assertEqual(event["tick_spacing"], 60)
        self.assertEqual(event["pool"], pool.lower())
        self.assertTrue(event["is_opportunity_candidate"])
        self.assertFalse(event["profitable_without_evidence"])

    def test_03_positive_v4_initialize_abi(self):
        """Tests Uniswap V4 Initialize event with signed int24 tick and tickSpacing."""
        pool_id = "0x" + "44" * 32
        curr0 = "0x" + "55" * 20
        curr1 = "0x" + "66" * 20

        fee = 500
        tick_spacing = -10  # negative int24
        hooks = "0x" + "77" * 20
        sqrt_price_x96 = 79228162514264337593543950336  # ~1.0
        tick = -887272  # negative int24 tick

        t0 = TOPIC_V4_INITIALIZE
        t1 = pool_id
        t2 = "0x" + "00" * 12 + "55" * 20
        t3 = "0x" + "00" * 12 + "66" * 20

        # Construct 5 words data
        w0 = "00" * 29 + fee.to_bytes(3, "big").hex()
        w1 = tick_spacing.to_bytes(32, "big", signed=True).hex()
        w2 = "00" * 12 + "77" * 20
        w3 = "00" * 12 + sqrt_price_x96.to_bytes(20, "big").hex()
        w4 = tick.to_bytes(32, "big", signed=True).hex()

        raw_log = {
            "address": "0x000000000004444c5dc75cB358380D2e3dE08A90",
            "topics": [t0, t1, t2, t3],
            "data": "0x" + w0 + w1 + w2 + w3 + w4,
            "blockNumber": "0x300",
            "blockHash": "0xblock300",
            "transactionHash": "0xtx03",
            "logIndex": "0x2",
        }

        event, err = decode_log(raw_log, verified_emitters=set())
        self.assertIsNone(err)
        self.assertIsNotNone(event)
        self.assertEqual(event["event_name"], "v4_initialize")
        self.assertEqual(event["tick_spacing"], -10)
        self.assertEqual(event["tick"], -887272)
        self.assertEqual(event["fee"], 500)
        self.assertEqual(event["hooks"], hooks.lower())
        self.assertFalse(event["profitable_without_evidence"])

    def test_04_malformed_bounds_rejection(self):
        """Tests that out-of-bounds address, uint24, int24 and wrong word counts are rejected."""
        # 1. Address with non-zero upper 12 bytes
        malformed_addr_word = bytes.fromhex("000000000000000000000001" + "11" * 20)
        self.assertIsNone(decode_address(malformed_addr_word))

        # 2. uint24 with non-zero upper bits
        malformed_uint24_word = bytes.fromhex("00" * 28 + "01" + "ffffff")
        self.assertIsNone(decode_uint24(malformed_uint24_word))

        # 3. int24 positive out of bound (> 8388607)
        overflow_int24 = bytes.fromhex("00" * 29 + "800000")  # 8388608
        self.assertIsNone(decode_int24(overflow_int24))

        # 4. int24 negative with invalid sign extension (upper bytes not all 0xff)
        bad_neg_int24 = bytes.fromhex("00" * 29 + "fffff0")
        self.assertIsNone(decode_int24(bad_neg_int24))

        # 5. Liquidate with only 4 data words (expects 5)
        short_data = "0x" + ("00" * 32) * 4
        bad_log = {
            "address": "0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
            "topics": [
                TOPIC_MORPHO_LIQUIDATE,
                "0x" + "11" * 32,
                "0x" + "00" * 12 + "a1" * 20,
                "0x" + "00" * 12 + "b2" * 20,
            ],
            "data": short_data,
        }
        event, err = decode_log(bad_log, set())
        self.assertIsNone(event)
        self.assertIn("mismatch", err)

    def test_05_flashloan_never_liquidation(self):
        """Strict Rule: FlashLoan is NEVER classified as Liquidate."""
        flashloan_log = {
            "address": "0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
            "topics": [
                TOPIC_MORPHO_FLASH_LOAN,
                "0x" + "00" * 12 + "11" * 20,
                "0x" + "00" * 12 + "22" * 20,
            ],
            "data": "0x" + "00" * 31 + "64",
        }
        event, err = decode_log(flashloan_log, set())
        self.assertIsNone(event)
        self.assertEqual(err, "flashloan_event_ignored_never_liquidate")

    def test_06_deduplication_and_reorg_handling(self):
        """Tests that duplicates by (blockhash, txhash, logindex) are excluded and removed=true flagged."""
        log1 = {
            "address": "0x1111111111111111111111111111111111111111",
            "topics": [TOPIC_MORPHO_FLASH_LOAN],
            "data": "0x",
            "blockHash": "0xblk1",
            "transactionHash": "0xtx1",
            "logIndex": "0x1",
            "removed": True,  # Reorg removed
        }
        log2 = {
            "address": "0x1111111111111111111111111111111111111111",
            "topics": [TOPIC_MORPHO_FLASH_LOAN],
            "data": "0x",
            "blockHash": "0xblk2",
            "transactionHash": "0xtx2",
            "logIndex": "0x0",
        }
        log3_dup = {
            "address": "0x1111111111111111111111111111111111111111",
            "topics": [TOPIC_MORPHO_FLASH_LOAN],
            "data": "0x",
            "blockHash": "0xblk2",
            "transactionHash": "0xtx2",
            "logIndex": "0x0",  # Duplicate of log2
        }

        retained, decoded, reorg_cnt, dup_cnt, malformed_cnt = process_logs_batch(
            [log1, log2, log3_dup], set(), set()
        )
        self.assertEqual(reorg_cnt, 1)
        self.assertEqual(dup_cnt, 1)
        self.assertEqual(len(retained), 1)

    def test_07_security_url_validation(self):
        """Tests that RPC port 8547 is forbidden and only localhost:18600 is allowed."""
        # Forbidden port 8547
        with self.assertRaises(SecurityViolationError):
            validate_rpc_url("http://127.0.0.1:8547")
        with self.assertRaises(SecurityViolationError):
            validate_rpc_url("http://localhost:8547")

        # Wrong port
        with self.assertRaises(SecurityViolationError):
            validate_rpc_url("http://localhost:8545")

        # Remote host
        with self.assertRaises(SecurityViolationError):
            validate_rpc_url("http://192.168.1.100:18600")

        # Valid localhost:18600
        validate_rpc_url("http://localhost:18600")
        validate_rpc_url("http://127.0.0.1:18600")

    def test_08_p4_pause_exits_42(self):
        """Tests that detecting P4 pause file exits immediately with code 42."""
        pause_file = EXTERNAL_FIXTURES_DIR / "test_p4_pause_signal.flag"
        pause_file.write_text("PAUSE_ACTIVE")
        try:
            with self.assertRaises(SystemExit) as cm:
                check_p4_pause_file(pause_file)
            self.assertEqual(cm.exception.code, 42)
        finally:
            if pause_file.exists():
                pause_file.unlink()

    def test_09_health_freshness_enforcement(self):
        """Tests that stale health file (> 1.0s) or unhealthy status denies upstream."""
        health_file = EXTERNAL_FIXTURES_DIR / "health_check.json"

        # 1. Fresh and healthy
        health_file.write_text(json.dumps({"healthy": True, "status": "ok", "timestamp": time.time()}))
        healthy, reason = check_health_file(health_file, max_age_seconds=1.0)
        self.assertTrue(healthy)

        # 2. Unhealthy content
        health_file.write_text(json.dumps({"healthy": False, "status": "down", "timestamp": time.time()}))
        healthy, reason = check_health_file(health_file, max_age_seconds=1.0)
        self.assertFalse(healthy)
        self.assertIn("unhealthy", reason)

        # 3. Stale file (mtime 2 seconds ago)
        health_file.write_text(json.dumps({"healthy": True, "status": "ok", "timestamp": time.time() - 2.5}))
        old_time = time.time() - 2.5
        os.utime(health_file, (old_time, old_time))
        healthy, reason = check_health_file(health_file, max_age_seconds=1.0)
        self.assertFalse(healthy)
        self.assertIn("stale", reason)

    def test_10_missing_rpc_range_gap_not_zero(self):
        """
        Tests injected RPC stub where one chunk fails.
        Must report PARTIAL coverage, explicit gaps, and never claim total events=0 as conclusive.
        """
        def stub_call(method, params):
            if method == "eth_getBlockByNumber":
                return {"hash": "0xblockhash", "timestamp": "0x67000000"}
            if method == "eth_getLogs":
                from_b = int(params[0]["fromBlock"], 16)
                if from_b == 1250:
                    raise RuntimeError("Injected upstream timeout on chunk 1250-1499")
                return []
            raise RuntimeError(f"Unhandled method: {method}")

        out_dir = EXTERNAL_FIXTURES_DIR / "out_gap_test"
        with patch("tools.chain_census.t005_event_probe.GuardedRPCClient.call", side_effect=stub_call):
            res = run_online_probe(
                rpc_url="http://localhost:18600",
                from_block=1000,
                to_block=1499,
                chunk_blocks=250,
                out_dir=out_dir,
            )

        self.assertEqual(res.status, "PARTIAL")
        self.assertEqual(res.gaps, [[1250, 1499]])
        self.assertEqual(res.covered_blocks, 250)
        self.assertEqual(res.gap_blocks, 250)
        self.assertIn("缺失率 50.00%", res.assembled_conclusion)
        self.assertIn("DEGENERATE", res.assembled_conclusion)

    def test_11_offline_decoder_e2e(self):
        """Tests offline JSONL input decoding end-to-end with metadata creation."""
        input_jsonl = EXTERNAL_FIXTURES_DIR / "offline_input.jsonl"
        out_dir = EXTERNAL_FIXTURES_DIR / "out_offline_e2e"

        # Generate sample log
        market_id = "0x" + "11" * 32
        data_hex = "0x" + "".join([
            (500).to_bytes(32, "big").hex(),
            (490).to_bytes(32, "big").hex(),
            (550).to_bytes(32, "big").hex(),
            (0).to_bytes(32, "big").hex(),
            (0).to_bytes(32, "big").hex(),
        ])
        log = {
            "address": "0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
            "topics": [
                TOPIC_MORPHO_LIQUIDATE,
                market_id,
                "0x" + "00" * 12 + "a1" * 20,
                "0x" + "00" * 12 + "b2" * 20,
            ],
            "data": data_hex,
            "blockNumber": "0x100",
            "blockHash": "0xblock100",
            "transactionHash": "0xtx01",
            "logIndex": "0x0",
        }

        input_jsonl.write_text(json.dumps(log) + "\n")

        res = run_offline_decoder(
            input_logs_path=input_jsonl,
            out_dir=out_dir,
        )

        self.assertEqual(res.status, "COMPLETE")
        self.assertEqual(res.counts_by_event["morpho_liquidate"], 1)
        self.assertTrue((out_dir / "raw_logs.jsonl").exists())
        self.assertTrue((out_dir / "decoded_events.jsonl").exists())
        self.assertTrue((out_dir / "metadata.json").exists())

        meta = json.loads((out_dir / "metadata.json").read_text())
        self.assertEqual(meta["counts_by_event"]["morpho_liquidate"], 1)
        self.assertIn("Liquidate=1", meta["assembled_conclusion"])

    def test_12_manifest_sources_match(self):
        """Validates that topics and sources match official verified manifest."""
        manifest_path = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T005i_event_topics.json")
        self.assertTrue(manifest_path.exists())
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

        topic_map = {ev["topic"].lower(): ev for ev in manifest.get("events", [])}
        self.assertIn(TOPIC_MORPHO_LIQUIDATE.lower(), topic_map)
        self.assertIn(TOPIC_V3_POOL_CREATED.lower(), topic_map)
        self.assertIn(TOPIC_V4_INITIALIZE.lower(), topic_map)

        self.assertEqual(
            topic_map[TOPIC_MORPHO_LIQUIDATE.lower()]["source"],
            "https://raw.githubusercontent.com/morpho-org/morpho-blue/main/src/libraries/EventsLib.sol",
        )
        self.assertEqual(
            topic_map[TOPIC_V3_POOL_CREATED.lower()]["source"],
            "https://raw.githubusercontent.com/Uniswap/v3-core/main/contracts/interfaces/IUniswapV3Factory.sol",
        )
        self.assertEqual(
            topic_map[TOPIC_V4_INITIALIZE.lower()]["source"],
            "https://raw.githubusercontent.com/Uniswap/v4-core/main/src/interfaces/IPoolManager.sol",
        )


if __name__ == "__main__":
    unittest.main()
