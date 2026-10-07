#!/usr/bin/env python3
"""
Test Suite for T005i Event Probe & Offline Decoder.
Strict Injected RPC Stub & Offline Unit Tests:
- Positive event ABI (Liquidate, V3 PoolCreated, V4 Initialize with signed int24)
- Malformed bounds (out of range address, uint24, int24, wrong word counts)
- FlashLoan is NEVER classified as Liquidate
- Deduplication, reorg filtering, and corrupt log quarantine (no collapse into (None, None, 0))
- Coverage gap handling & invariant verification (covered + gap == requested, no overlap)
- Null and malformed RPC result adversarial tests (never error/null -> fake complete zero)
- Offline logs missing middle: status OBSERVED_RECORDS (never COMPLETE 901 blocks), covered=0
- Healthguard fail-closed: missing file, lax status, boolean/NaN timestamp, future > 0.5s rejection
- Upstream 0 calls assertion on pause / health failure / parameter violation
- Manifest validation with zero silent fallback on corrupt schema
- Parameter bounds rejection (chunk_blocks <= 0, max_window <= 0, from > to)
"""

import io
import json
import math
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
    load_topics_manifest,
    load_verified_emitters,
    process_logs_batch,
    run_offline_decoder,
    run_online_probe,
    GuardedRPCClient,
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

    def test_06_deduplication_and_reorg_and_quarantine(self):
        """
        Tests that:
        - Reorg (removed=True) logs are skipped.
        - Identical (blockHash, txHash, logIndex) are deduplicated.
        - Malformed logs missing blockHash or txHash are quarantined and NOT collapsed
          into a single (None, None, 0) deduplication key.
        """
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
        # Corrupt log A: missing blockHash
        log_corrupt_a = {
            "address": "0x1111111111111111111111111111111111111111",
            "topics": [TOPIC_MORPHO_FLASH_LOAN],
            "data": "0x",
            "transactionHash": "0xtx_a",
            "logIndex": "0x0",
        }
        # Corrupt log B: missing transactionHash
        log_corrupt_b = {
            "address": "0x1111111111111111111111111111111111111111",
            "topics": [TOPIC_MORPHO_FLASH_LOAN],
            "data": "0x",
            "blockHash": "0xblk_b",
            "logIndex": "0x0",
        }

        seen_keys = set()
        retained, decoded, reorg_cnt, dup_cnt, malformed_cnt, quar_cnt = process_logs_batch(
            [log1, log2, log3_dup, log_corrupt_a, log_corrupt_b], set(), seen_keys
        )
        self.assertEqual(reorg_cnt, 1)
        self.assertEqual(dup_cnt, 1)
        # Both corrupt logs must be quarantined separately, not collapsed into 1 duplicate
        self.assertEqual(quar_cnt, 2)
        self.assertEqual(len(retained), 1)
        # Ensure (None, None, 0) is NEVER in seen_keys
        self.assertNotIn((None, None, 0), seen_keys)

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

    def test_08_p4_pause_exits_42_and_upstream_0_calls(self):
        """
        Tests that detecting P4 pause file exits immediately with code 42
        and upstream RPC is NEVER called (upstream 0 calls).
        """
        pause_file = EXTERNAL_FIXTURES_DIR / "test_p4_pause_signal.flag"
        pause_file.write_text("PAUSE_ACTIVE")
        try:
            with self.assertRaises(SystemExit) as cm:
                check_p4_pause_file(pause_file)
            self.assertEqual(cm.exception.code, 42)

            # Test GuardedRPCClient does not call upstream when pause file exists
            client = GuardedRPCClient(
                rpc_url="http://localhost:18600",
                pause_file=pause_file,
            )
            with patch.object(client, "_dispatch_rpc") as mock_dispatch:
                with self.assertRaises(SystemExit) as cm:
                    client.call("eth_blockNumber", [])
                self.assertEqual(cm.exception.code, 42)
                mock_dispatch.assert_not_called()
        finally:
            if pause_file.exists():
                pause_file.unlink()

    def test_09_health_freshness_failclosed_and_upstream_0_calls(self):
        """
        Tests strict health check fail-closed logic:
        - None or missing file -> False (fail-closed)
        - healthy is not True -> False (lax status OR rejected)
        - fail_closed is True -> False
        - timestamp is boolean / NaN / Inf -> False
        - timestamp in future > 0.5s -> False
        - timestamp stale > 1.0s -> False
        - fresh & healthy is True -> True
        - Upstream 0 calls verified on health failure.
        """
        # 1. Missing / None health file
        healthy, reason = check_health_file(None)
        self.assertFalse(healthy)
        self.assertIn("fail_closed", reason)

        nonexistent = EXTERNAL_FIXTURES_DIR / "nonexistent_health.json"
        if nonexistent.exists():
            nonexistent.unlink()
        healthy, reason = check_health_file(nonexistent)
        self.assertFalse(healthy)
        self.assertIn("fail_closed", reason)

        health_file = EXTERNAL_FIXTURES_DIR / "health_check_test.json"

        # 2. Lax status OR bypass attempt (status="ok" but healthy is not boolean True)
        health_file.write_text(json.dumps({"healthy": "true", "status": "ok", "timestamp_wall": time.time()}))
        healthy, reason = check_health_file(health_file)
        self.assertFalse(healthy)
        self.assertIn("healthy_not_true", reason)

        # 3. fail_closed explicitly set to True
        health_file.write_text(json.dumps({"healthy": True, "fail_closed": True, "timestamp_wall": time.time()}))
        healthy, reason = check_health_file(health_file)
        self.assertFalse(healthy)
        self.assertIn("fail_closed", reason)

        # 4. Timestamp is boolean (True)
        health_file.write_text(json.dumps({"healthy": True, "timestamp_wall": True}))
        healthy, reason = check_health_file(health_file)
        self.assertFalse(healthy)
        self.assertIn("boolean", reason)

        # 5. Timestamp is NaN
        health_file.write_text(json.dumps({"healthy": True, "timestamp_wall": "NaN"}))
        healthy, reason = check_health_file(health_file)
        self.assertFalse(healthy)
        self.assertIn("not_finite", reason)

        # 6. Future timestamp (> 0.5s into future)
        future_ts = time.time() + 1.0
        health_file.write_text(json.dumps({"healthy": True, "timestamp_wall": future_ts}))
        healthy, reason = check_health_file(health_file)
        self.assertFalse(healthy)
        self.assertIn("future", reason)

        # 7. Stale timestamp (> 1.0s)
        stale_ts = time.time() - 2.0
        health_file.write_text(json.dumps({"healthy": True, "timestamp_wall": stale_ts}))
        healthy, reason = check_health_file(health_file)
        self.assertFalse(healthy)
        self.assertIn("stale", reason)

        # 8. Valid fresh health
        now_ts = time.time()
        health_file.write_text(json.dumps({"healthy": True, "timestamp_wall": now_ts}))
        healthy, reason = check_health_file(health_file)
        self.assertTrue(healthy)

        # 9. GuardedRPCClient upstream 0 calls on health failure
        # Point to stale health
        health_file.write_text(json.dumps({"healthy": True, "timestamp_wall": stale_ts}))
        client = GuardedRPCClient(
            rpc_url="http://localhost:18600",
            health_file=health_file,
            max_retries=1,
            backoff_sec=0.01,
        )
        with patch.object(client, "_dispatch_rpc") as mock_dispatch:
            with self.assertRaises(UpstreamHealthError):
                client.call("eth_blockNumber", [])
            mock_dispatch.assert_not_called()

    def test_10_missing_rpc_range_gap_not_zero_and_invariants(self):
        """
        Tests injected RPC stub where one chunk fails.
        Must report PARTIAL coverage, explicit gaps, and maintain coverage invariant:
        covered_blocks + gap_blocks == total_requested with no overlap.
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

        health_file = EXTERNAL_FIXTURES_DIR / "health_ok.json"
        health_file.write_text(json.dumps({"healthy": True, "timestamp_wall": time.time()}))

        out_dir = EXTERNAL_FIXTURES_DIR / "out_gap_test"
        with patch("tools.chain_census.t005_event_probe.GuardedRPCClient.call", side_effect=stub_call):
            res = run_online_probe(
                rpc_url="http://localhost:18600",
                from_block=1000,
                to_block=1499,
                chunk_blocks=250,
                health_file=health_file,
                out_dir=out_dir,
            )

        self.assertEqual(res.status, "PARTIAL")
        self.assertEqual(res.succeeded_ranges, [[1000, 1249]])
        self.assertEqual(res.gaps, [[1250, 1499]])
        self.assertEqual(res.covered_blocks, 250)
        self.assertEqual(res.gap_blocks, 250)
        # Invariant check
        self.assertEqual(res.covered_blocks + res.gap_blocks, 500)
        self.assertIn("缺失率 50.00%", res.assembled_conclusion)
        self.assertIn("DEGENERATE", res.assembled_conclusion)

    def test_11_rpc_null_and_malformed_adversarial_results(self):
        """
        Adversarial Test:
        - eth_getLogs returning None / null / False / dict must NEVER be converted
          via `or []` to fake complete zero!
        - It must be recorded as chunk failure / gap, resulting in PARTIAL / UNKNOWN status.
        """
        call_count = [0]

        def stub_adversarial_call(method, params):
            if method == "eth_getBlockByNumber":
                return {"hash": "0xblockhash", "timestamp": "0x67000000"}
            if method == "eth_getLogs":
                call_count[0] += 1
                if call_count[0] == 1:
                    return None  # Adversarial null/None response
                elif call_count[0] == 2:
                    return False  # Adversarial False response
                elif call_count[0] == 3:
                    return {"result": []}  # Adversarial dict response (not list)
                return []
            raise RuntimeError(f"Unhandled method: {method}")

        health_file = EXTERNAL_FIXTURES_DIR / "health_ok.json"
        health_file.write_text(json.dumps({"healthy": True, "timestamp_wall": time.time()}))

        out_dir = EXTERNAL_FIXTURES_DIR / "out_adversarial_test"
        with patch("tools.chain_census.t005_event_probe.GuardedRPCClient.call", side_effect=stub_adversarial_call):
            res = run_online_probe(
                rpc_url="http://localhost:18600",
                from_block=100,
                to_block=399,
                chunk_blocks=100,
                health_file=health_file,
                out_dir=out_dir,
            )

        # All 3 chunks returned malformed (None, False, dict), none should succeed!
        self.assertEqual(res.status, "UNKNOWN")
        self.assertEqual(res.covered_blocks, 0)
        self.assertEqual(res.gap_blocks, 300)
        self.assertEqual(len(res.succeeded_ranges), 0)
        self.assertEqual(len(res.gaps), 3)
        self.assertEqual(res.gaps, [[100, 199], [200, 299], [300, 399]])

    def test_12_offline_decoder_missing_middle_not_complete(self):
        """
        Tests offline decoder with logs at block 100 and block 1000.
        Must NOT claim 901 blocks covered COMPLETE!
        Status must be OBSERVED_RECORDS, covered_blocks=0, observed_span records span,
        and no events/h or full window claim is made.
        """
        input_jsonl = EXTERNAL_FIXTURES_DIR / "offline_missing_middle.jsonl"
        out_dir = EXTERNAL_FIXTURES_DIR / "out_offline_missing_middle"

        # Construct log at block 100
        market_id = "0x" + "11" * 32
        data_hex = "0x" + "".join([
            (500).to_bytes(32, "big").hex(),
            (490).to_bytes(32, "big").hex(),
            (550).to_bytes(32, "big").hex(),
            (0).to_bytes(32, "big").hex(),
            (0).to_bytes(32, "big").hex(),
        ])
        log1 = {
            "address": "0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
            "topics": [
                TOPIC_MORPHO_LIQUIDATE,
                market_id,
                "0x" + "00" * 12 + "a1" * 20,
                "0x" + "00" * 12 + "b2" * 20,
            ],
            "data": data_hex,
            "blockNumber": 100,
            "blockHash": "0xblock100",
            "transactionHash": "0xtx100",
            "logIndex": 0,
        }

        # Construct log at block 1000
        log2 = {
            "address": "0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
            "topics": [
                TOPIC_MORPHO_LIQUIDATE,
                market_id,
                "0x" + "00" * 12 + "a1" * 20,
                "0x" + "00" * 12 + "b2" * 20,
            ],
            "data": data_hex,
            "blockNumber": 1000,
            "blockHash": "0xblock1000",
            "transactionHash": "0xtx1000",
            "logIndex": 0,
        }

        input_jsonl.write_text(json.dumps(log1) + "\n" + json.dumps(log2) + "\n")

        res = run_offline_decoder(
            input_logs_path=input_jsonl,
            out_dir=out_dir,
        )

        # Crucial assertions:
        self.assertNotEqual(res.status, "COMPLETE")
        self.assertEqual(res.status, "OBSERVED_RECORDS")
        self.assertEqual(res.covered_blocks, 0)
        self.assertIsNotNone(res.observed_span)
        self.assertEqual(res.observed_span["min_block"], 100)
        self.assertEqual(res.observed_span["max_block"], 1000)
        self.assertEqual(res.observed_span["span_blocks"], 901)
        self.assertEqual(res.observed_span["distinct_blocks_count"], 2)
        self.assertEqual(res.counts_by_event["morpho_liquidate"], 2)

        meta = json.loads((out_dir / "metadata.json").read_text())
        self.assertEqual(meta["status"], "OBSERVED_RECORDS")
        self.assertEqual(meta["covered_blocks"], 0)
        self.assertIn("无法证明连续区块覆盖", meta["assembled_conclusion"])
        self.assertNotIn("次/小时", meta["assembled_conclusion"])

    def test_13_manifest_validation_no_silent_fallback(self):
        """
        Tests that invalid manifest files (missing file, bad JSON, schema missing topics)
        explicitly fail and NEVER silently fallback to default topics.
        """
        # 1. Nonexistent topics file
        bad_path = EXTERNAL_FIXTURES_DIR / "nonexistent_manifest.json"
        with self.assertRaises(FileNotFoundError):
            load_topics_manifest(bad_path)

        # 2. Corrupted JSON file
        corrupt_json = EXTERNAL_FIXTURES_DIR / "corrupt_manifest.json"
        corrupt_json.write_text("{this is not json")
        with self.assertRaises(ValueError):
            load_topics_manifest(corrupt_json)

        # 3. Invalid schema (events is empty list)
        bad_schema = EXTERNAL_FIXTURES_DIR / "bad_schema_manifest.json"
        bad_schema.write_text(json.dumps({"schema": "v1", "events": []}))
        with self.assertRaises(ValueError):
            load_topics_manifest(bad_schema)

        # 4. Valid official manifest loads properly
        official_manifest = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T005i_event_topics.json")
        topics = load_topics_manifest(official_manifest)
        self.assertEqual(len(topics), 3)
        self.assertIn(TOPIC_MORPHO_LIQUIDATE.lower(), topics)

    def test_14_parameter_bounds_rejection(self):
        """
        Tests that parameter violations (chunk_blocks <= 0, max_window <= 0, from > to,
        total_requested > max_window) are rejected before any RPC call.
        """
        health_file = EXTERNAL_FIXTURES_DIR / "health_ok.json"
        health_file.write_text(json.dumps({"healthy": True, "timestamp_wall": time.time()}))
        out_dir = EXTERNAL_FIXTURES_DIR / "out_params"

        with patch("tools.chain_census.t005_event_probe.GuardedRPCClient._dispatch_rpc") as mock_dispatch:
            # 1. chunk_blocks <= 0
            with self.assertRaises(ValueError):
                run_online_probe(
                    rpc_url="http://localhost:18600",
                    from_block=100,
                    to_block=200,
                    chunk_blocks=0,
                    health_file=health_file,
                    out_dir=out_dir,
                )

            # 2. max_window_blocks <= 0
            with self.assertRaises(ValueError):
                run_online_probe(
                    rpc_url="http://localhost:18600",
                    from_block=100,
                    to_block=200,
                    max_window_blocks=0,
                    health_file=health_file,
                    out_dir=out_dir,
                )

            # 3. from_block > to_block (negative range)
            with self.assertRaises(ValueError):
                run_online_probe(
                    rpc_url="http://localhost:18600",
                    from_block=200,
                    to_block=100,
                    health_file=health_file,
                    out_dir=out_dir,
                )

            # 4. total_requested > max_window_blocks
            with self.assertRaises(ValueError):
                run_online_probe(
                    rpc_url="http://localhost:18600",
                    from_block=100,
                    to_block=200,
                    max_window_blocks=50,
                    health_file=health_file,
                    out_dir=out_dir,
                )

            # Assert upstream 0 calls on all rejections
            mock_dispatch.assert_not_called()


if __name__ == "__main__":
    unittest.main()
