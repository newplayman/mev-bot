#!/usr/bin/env python3
"""
Unit tests for BSC Forward Analyzer and Metadata Fetcher (R14-BSCANA).
Zero-network test suite conforming to Anti-Falsification Rules 1, 2, 3:
1. V3 sqrtPriceX96 -> price conversion with decimal scaling (hand-calculated test vector).
2. Dislocation episode opening, peak updating, and closing.
3. Cyclic arbitrage and sandwich candidate identification on synthetic test fixtures.
4. Pools with missing metadata counted and excluded from price reconstruction.
5. Insufficient coverage / small sample size triggering DEGENERATE status.
6. Pool metadata fetcher rate limiting and call cap enforcement with mock clock.
"""

import sys
import json
import gzip
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools.bsc_event_topics import (
    EVENT_TABLE,
    get_event_topic,
    compute_keccak_topic,
)
from tools.bsc_forward_analyze import (
    calculate_v2_midprice,
    calculate_v3_midprice,
    pool_fee_bps,
    DEFAULT_POOL_FEE_RAW,
    parse_segment_line,
    analyze_forward_data,
    collect_segment_files,
    R1_SUBSCRIBED_TOPICS,
    R1_TOPIC_SET_SHA256,
    R2_SUBSCRIBED_TOPICS,
    R2_TOPIC_SET_SHA256,
    R3_SUBSCRIPTION_GROUPS,
    R3_TOPIC_SET_SHA256,
    resolve_quote_tokens,
    load_quote_tokens_config,
)
from tools.bsc_pool_meta_fetch import (
    PoolMetaFetcher,
    RateLimitedRpcClient,
    compute_selector,
    encode_aggregate3_calldata,
    decode_aggregate3_result,
    decode_string_result,
    MULTICALL3_ADDRESS,
)


class TestBscForwardAnalyze(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.test_dir = Path(self.temp_dir.name)

    def tearDown(self):
        self.temp_dir.cleanup()

    def _write_segment(self, name: str, lines: list) -> Path:
        seg_file = self.test_dir / name
        with gzip.open(seg_file, "wt", encoding="utf-8") as f:
            for item in lines:
                f.write(json.dumps(item) + "\n")
        return seg_file

    def test_v3_price_calculation_hand_calculated_vector(self):
        """
        Hand-calculated V3 sqrtPriceX96 -> price conversion test vector:
        Asset: WBNB (18 decimals, token0) and USDT (6 decimals, token1).
        Target human price = 600.0 USDT per 1 WBNB.
        Raw price P_raw = 600 * 10^6 / 10^18 = 6 * 10^-10.
        sqrt(P_raw) = sqrt(6e-10) = 2.449489742783178e-05.
        sqrtPriceX96 = round(sqrt(P_raw) * 2^96) = 1940685718765243171804.
        """
        token0 = "0xbb4cdb9cbd36b01bd1cbaebf2de08d9173bc095c"  # WBNB
        token1 = "0x55d398326f99059ff775485246999027b3197955"  # USDT
        dec0 = 18
        dec1 = 6

        # Hand-calculated integer for sqrt(6e-10) * 2^96
        # sqrt(6e-10) * (2**96) = 2.4494897427831779e-5 * 79228162514264337593543950336
        sqrt_p_x96 = int((6e-10) ** 0.5 * (1 << 96))

        calc_price = calculate_v3_midprice(
            sqrt_price_x96=sqrt_p_x96,
            dec0=dec0,
            dec1=dec1,
            pool_token0=token0,
            pair_token0=token0,
        )
        self.assertIsNotNone(calc_price)
        # Verify within 0.001% of 600.0
        self.assertAlmostEqual(calc_price, 600.0, places=2)

    def test_pool_fee_bps_uses_1e6_units_for_all_tiers(self):
        """
        pool_meta 'fee' is always in 1e-6 units, so bps = fee / 100 for every tier.
        The old `fee / 100 if fee > 100 else fee` heuristic left fee=100 (1 bp) as
        100 bps and fee=1 (0.01 bp) as 1.0 bps; the uniform conversion must not.
        """
        cases = [
            ({"fee": 100}, 1.0),
            ({"fee": 500}, 5.0),
            ({"fee": 2500}, 25.0),
            ({"fee": 10000}, 100.0),
            ({"fee": 1}, 0.01),  # old heuristic returned 1.0
            ({"fee": 2500, "version": "V2"}, 25.0),
            ({}, 25.0),
            ({"fee": None}, 25.0),
            ({"fee": 0}, 25.0),
        ]
        for meta, expected_bps in cases:
            with self.subTest(meta=meta):
                self.assertAlmostEqual(pool_fee_bps(meta), expected_bps)
        self.assertEqual(DEFAULT_POOL_FEE_RAW, 2500)

    def test_dislocation_episode_open_peak_close(self):
        """
        Tests cross-pool dislocation tracking:
        Block 100: Pool A = 600, Pool B = 600 (diff=0 bps) -> No episode.
        Block 101: Pool A = 600, Pool B = 630 (diff=500 bps > threshold 30 bps) -> Episode OPENS.
        Block 102: Pool A = 600, Pool B = 636 (diff=600 bps) -> Peak updates to 600 bps.
        Block 103: Pool A = 600, Pool B = 601 (diff=16.6 bps < 30 bps) -> Episode CLOSES.
        """
        token_a = "0xaaaa000000000000000000000000000000000000"
        token_b = "0xbbbb000000000000000000000000000000000000"
        pool_v2 = "0x1111000000000000000000000000000000000000"
        pool_v3 = "0x2222000000000000000000000000000000000000"

        pool_meta = {
            pool_v2: {
                "token0": token_a,
                "token1": token_b,
                "token0_decimals": 18,
                "token1_decimals": 18,
                "version": "V2",
                "fee": 2500,  # 25 bps
            },
            pool_v3: {
                "token0": token_a,
                "token1": token_b,
                "token0_decimals": 18,
                "token1_decimals": 18,
                "version": "V3",
                "fee": 500,  # 5 bps
            },
        }

        # Build synthetic segment file
        seg_file = self.test_dir / "segment_test_dislocation.jsonl.gz.sealed"
        topic_sync = get_event_topic("PancakeV2_Sync")
        topic_swap_v3 = get_event_topic("UniswapV3_Swap")

        lines = []
        # Block 100: both at 600
        # V2: r0 = 1000e18, r1 = 600000e18 -> price = 600
        lines.append({
            "synthetic_test_fixture": True,
            "kind": "log",
            "blockNumber": 100,
            "address": pool_v2,
            "topics": [topic_sync],
            "data": f"0x{(1000 * 10**18):064x}{(600000 * 10**18):064x}",
            "transactionHash": "0xtx100a",
            "logIndex": 1,
        })
        # V3: sqrtPriceX96 for 600
        sqrt_600 = int((600.0) ** 0.5 * (1 << 96))
        lines.append({
            "synthetic_test_fixture": True,
            "kind": "log",
            "blockNumber": 100,
            "address": pool_v3,
            "topics": [topic_swap_v3, "0x0", "0x0"],
            "data": f"0x{0:064x}{0:064x}{sqrt_600:064x}{1000:064x}{0:064x}",
            "transactionHash": "0xtx100b",
            "logIndex": 2,
        })

        # Block 101: Pool V3 jumps to 630 (+500 bps)
        sqrt_630 = int((630.0) ** 0.5 * (1 << 96))
        lines.append({
            "synthetic_test_fixture": True,
            "kind": "log",
            "blockNumber": 101,
            "address": pool_v3,
            "topics": [topic_swap_v3, "0x0", "0x0"],
            "data": f"0x{0:064x}{0:064x}{sqrt_630:064x}{1000:064x}{0:064x}",
            "transactionHash": "0xtx101",
            "logIndex": 1,
        })

        # Block 102: Pool V3 jumps to 636 (+600 bps peak)
        sqrt_636 = int((636.0) ** 0.5 * (1 << 96))
        lines.append({
            "synthetic_test_fixture": True,
            "kind": "log",
            "blockNumber": 102,
            "address": pool_v3,
            "topics": [topic_swap_v3, "0x0", "0x0"],
            "data": f"0x{0:064x}{0:064x}{sqrt_630:064x}{1000:064x}{0:064x}",  # overwritten below
            "transactionHash": "0xtx102",
            "logIndex": 1,
        })
        lines[-1]["data"] = f"0x{0:064x}{0:064x}{sqrt_636:064x}{1000:064x}{0:064x}"

        # Block 103: Pool V3 returns to 601 (diff = 16.6 bps < 30 bps threshold)
        sqrt_601 = int((601.0) ** 0.5 * (1 << 96))
        lines.append({
            "synthetic_test_fixture": True,
            "kind": "log",
            "blockNumber": 103,
            "address": pool_v3,
            "topics": [topic_swap_v3, "0x0", "0x0"],
            "data": f"0x{0:064x}{0:064x}{sqrt_601:064x}{1000:064x}{0:064x}",
            "transactionHash": "0xtx103",
            "logIndex": 1,
        })

        with gzip.open(seg_file, "wt", encoding="utf-8") as f:
            for item in lines:
                f.write(json.dumps(item) + "\n")

        report = analyze_forward_data(
            segment_files=[seg_file],
            pool_meta=pool_meta,
            min_blocks=1,
        )

        episodes = report["midprice_dislocation"]["episodes"]
        self.assertEqual(len(episodes), 1)
        ep = episodes[0]
        self.assertEqual(ep["start_block"], 101)
        self.assertEqual(ep["end_block"], 102)
        self.assertEqual(ep["duration_blocks"], 2)
        self.assertAlmostEqual(ep["peak_bps"], 600.0, places=1)
        self.assertTrue(ep["not_an_opportunity"])
        self.assertEqual(ep["evidence_grade"], "Q0_MIDPRICE_DISLOCATION")

    def test_cyclic_arb_and_sandwich_detection(self):
        """
        Tests detection of cyclic arbitrage and sandwich candidates on synthetic fixtures:
        - Cyclic Arb: tx '0xarb' executes Swap1 (tokenA -> tokenB) and Swap2 (tokenB -> tokenA).
        - Sandwich: in block 500, tx1 buys tokenB, tx2 buys tokenB (victim), tx3 sells tokenB (backrun).
        """
        token_a = "0xaaaa000000000000000000000000000000000000"
        token_b = "0xbbbb000000000000000000000000000000000000"
        pool_1 = "0xpool100000000000000000000000000000000000"
        pool_2 = "0xpool200000000000000000000000000000000000"

        pool_meta = {
            pool_1: {"token0": token_a, "token1": token_b, "fee": 2500},
            pool_2: {"token0": token_a, "token1": token_b, "fee": 2500},
        }

        topic_v2_swap = get_event_topic("PancakeV2_Swap")
        attacker_addr = "0xattacker00000000000000000000000000000000"
        victim_addr = "0xvictim0000000000000000000000000000000000"

        lines = []

        # 1. Cyclic Arbitrage in tx 0xarb_cyclic
        lines.append({
            "synthetic_test_fixture": True,
            "kind": "log",
            "blockNumber": 200,
            "transactionHash": "0xarb_cyclic",
            "address": pool_1,
            "topics": [topic_v2_swap, "0x000000000000000000000000" + attacker_addr[2:], "0x0"],
            "data": f"0x{(10 * 10**18):064x}{0:064x}{0:064x}{(6000 * 10**18):064x}",  # token0 in -> token1 out
            "logIndex": 1,
            "transactionIndex": 0,
        })
        lines.append({
            "synthetic_test_fixture": True,
            "kind": "log",
            "blockNumber": 200,
            "transactionHash": "0xarb_cyclic",
            "address": pool_2,
            "topics": [topic_v2_swap, "0x000000000000000000000000" + attacker_addr[2:], "0x0"],
            "data": f"0x{0:064x}{(6000 * 10**18):064x}{(11 * 10**18):064x}{0:064x}",  # token1 in -> token0 out
            "logIndex": 2,
            "transactionIndex": 0,
        })

        # 2. Sandwich in block 300 on pool_1
        # Frontrun: tx A buys token1
        lines.append({
            "synthetic_test_fixture": True,
            "kind": "log",
            "blockNumber": 300,
            "transactionHash": "0xtx_front",
            "address": pool_1,
            "topics": [topic_v2_swap, "0x0", "0x000000000000000000000000" + attacker_addr[2:]],
            "data": f"0x{(5 * 10**18):064x}{0:064x}{0:064x}{(3000 * 10**18):064x}",
            "logIndex": 1,
            "transactionIndex": 1,
        })
        # Victim: tx B buys token1
        lines.append({
            "synthetic_test_fixture": True,
            "kind": "log",
            "blockNumber": 300,
            "transactionHash": "0xtx_victim",
            "address": pool_1,
            "topics": [topic_v2_swap, "0x0", "0x000000000000000000000000" + victim_addr[2:]],
            "data": f"0x{(10 * 10**18):064x}{0:064x}{0:064x}{(5000 * 10**18):064x}",
            "logIndex": 1,
            "transactionIndex": 2,
        })
        # Backrun: tx C sells token1 (opposite direction, same attacker recipient)
        lines.append({
            "synthetic_test_fixture": True,
            "kind": "log",
            "blockNumber": 300,
            "transactionHash": "0xtx_back",
            "address": pool_1,
            "topics": [topic_v2_swap, "0x0", "0x000000000000000000000000" + attacker_addr[2:]],
            "data": f"0x{0:064x}{(3000 * 10**18):064x}{(55 * 10**17):064x}{0:064x}",
            "logIndex": 1,
            "transactionIndex": 3,
        })

        seg_file = self.test_dir / "segment_test_incumbents.jsonl.gz.sealed"
        with gzip.open(seg_file, "wt", encoding="utf-8") as f:
            for item in lines:
                f.write(json.dumps(item) + "\n")

        report = analyze_forward_data(
            segment_files=[seg_file],
            pool_meta=pool_meta,
            min_blocks=1,
            # Isolate from the worktree's real data/bsc_forward/manifest.json (written
            # continuously by whatever forward-collector process may be running here),
            # which would otherwise classify some events as http_whitelist-sourced and
            # make this WS-only synthetic fixture look truncated.
            # Isolate from the worktree's real data/bsc_forward/manifest.json
            # (written continuously by whatever forward-collector process may be
            # running here) by supplying the module's own "no manifest found"
            # fallback grouping (R3_*, chunked <=3 topics/group like a real WS
            # subscription) explicitly, instead of relying on disk discovery.
            manifest_data={
                "topic_set_sha256": R3_TOPIC_SET_SHA256,
                "subscription_groups": R3_SUBSCRIPTION_GROUPS,
            },
        )

        incumbents = report["incumbent_behavior"]
        self.assertEqual(incumbents["cyclic_arbitrage"]["candidate_count"], 1)
        self.assertEqual(incumbents["sandwich"]["candidate_count"], 1)
        self.assertEqual(incumbents["sandwich"]["top_20_actors"][0]["address"], attacker_addr)

    def test_missing_pool_metadata_counted_and_excluded(self):
        """Pools missing in data/bsc_pool_meta.json are counted and excluded from price reconstruction."""
        untracked_pool = "0x9999000000000000000000000000000000000000"
        seg_file = self.test_dir / "segment_test_missing.jsonl.gz.sealed"
        topic_sync = get_event_topic("PancakeV2_Sync")

        line = {
            "synthetic_test_fixture": True,
            "kind": "log",
            "blockNumber": 400,
            "address": untracked_pool,
            "topics": [topic_sync],
            "data": f"0x{(1000 * 10**18):064x}{(600000 * 10**18):064x}",
            "transactionHash": "0xmiss",
            "logIndex": 1,
        }

        with gzip.open(seg_file, "wt", encoding="utf-8") as f:
            f.write(json.dumps(line) + "\n")

        # Empty pool meta
        report = analyze_forward_data(
            segment_files=[seg_file],
            pool_meta={},
            min_blocks=1,
        )

        p_recon = report["pool_state_reconstruction"]
        self.assertEqual(p_recon["missing_metadata_pools_count"], 1)
        self.assertEqual(p_recon["pools_reconstructed_count"], 0)
        self.assertEqual(p_recon["missing_metadata_pools_list"][0]["address"], untracked_pool)

    def test_insufficient_coverage_and_min_blocks_trigger_degenerate(self):
        """
        Anti-falsification Rule 3:
        1. When coverage_ratio < 0.95 in capture status, all daily figures must be DEGENERATE.
        2. When block_span < min_blocks, overall status must be DEGENERATE.
        """
        seg_file = self.test_dir / "segment_test_degenerate.jsonl.gz.sealed"
        with gzip.open(seg_file, "wt", encoding="utf-8") as f:
            f.write(json.dumps({
                "synthetic_test_fixture": True,
                "kind": "header",
                "number": 500,
            }) + "\n")

        # Scenario 1: Coverage ratio 0.80 < 0.95
        bad_status = {
            "coverage_ratio": 0.80,
            "coverage_evaluation": "FAIL",
        }
        report1 = analyze_forward_data(
            segment_files=[seg_file],
            pool_meta={},
            capture_status=bad_status,
            min_blocks=1,
        )
        self.assertEqual(report1["capture_coverage_status"]["daily_rate_status"], "DEGENERATE")
        self.assertIsNone(report1["incumbent_behavior"]["cyclic_arbitrage"]["daily_count"])
        self.assertIsNone(report1["incumbent_behavior"]["sandwich"]["daily_count"])

        # Scenario 2: Sample size 1 < min_blocks=10000
        report2 = analyze_forward_data(
            segment_files=[seg_file],
            pool_meta={},
            capture_status={"coverage_ratio": 0.99, "coverage_evaluation": "PASS"},
            min_blocks=10000,
        )
        self.assertEqual(report2["overall_status"], "DEGENERATE")
        self.assertIn("DEGENERATE", report2["summary_statement"])

    def test_pool_meta_fetcher_rate_limiting_and_call_cap_with_mock_clock(self):
        """
        Tests PoolMetaFetcher using mock clock and mock client:
        - Asserts min interval >= 5.0s (<= 0.2 req/s) enforced.
        - Asserts max-calls cap terminates execution.
        """
        mock_now = [1000.0]
        sleep_durations = []

        def mock_clock():
            return mock_now[0]

        def mock_sleep(sec):
            sleep_durations.append(sec)
            mock_now[0] += sec

        # Subclass RateLimitedRpcClient with mocked call results
        class MockClient(RateLimitedRpcClient):
            def call(self, endpoint_alias, url, method, params, req_id=1, timeout=10.0):
                self._wait_for_rate_limit(endpoint_alias)
                self.last_request_time[endpoint_alias] = self.clock_fn()
                self.calls_executed += 1
                # Return dummy address or uint
                return {
                    "ok": True,
                    "http_status": 200,
                    "result": "0x0000000000000000000000001111111111111111111111111111111111111111",
                }

        client = MockClient(
            min_interval_sec=5.0,
            clock_fn=mock_clock,
            sleep_fn=mock_sleep,
        )

        out_meta = self.test_dir / "bsc_pool_meta.json"
        fetcher = PoolMetaFetcher(
            meta_file=out_meta,
            max_calls=4,  # Cap at 4 calls
            client=client,
            clock_fn=mock_clock,
            sleep_fn=mock_sleep,
        )

        missing_pools = [
            {"address": "0xpool_a", "version": "V2"},
            {"address": "0xpool_b", "version": "V3"},
        ]

        res = fetcher.fetch_missing_pools(missing_pools)

        # Max calls cap should halt execution
        self.assertEqual(res["calls_executed"], 4)
        self.assertEqual(res["halt_reason"], "MAX_CALLS_REACHED")

        # Rate limiting should have forced sleeps
        self.assertGreaterEqual(len(sleep_durations), 3)
        for s in sleep_durations:
            self.assertAlmostEqual(s, 5.0, places=2)

    def test_topic_set_grouping_and_not_subscribed_reporting(self):
        """
        Tests multi-version segment analysis:
        - Segment 1 (blocks 100..199): Topic set R1 (4 census topics: Sync and V3_Swap NOT subscribed).
        - Segment 2 (blocks 200..299): Topic set R2 (7 topics: all subscribed).
        Asserts:
        1. Analyzer reports topic_set_groups grouped by topic_set_sha256.
        2. In R1 group, PancakeV2_Sync, PancakeV3_Swap, PancakeInfinity_CL_Swap are 'NOT_SUBSCRIBED'.
        3. In R1 group, PancakeV4_Swap and Venus_LiquidateBorrow are 0 (subscribed, but no events).
        4. In R2 group, all 7 events are subscribed and have numeric counts.
        """
        segments_dir = self.test_dir / "segments"
        segments_dir.mkdir(parents=True, exist_ok=True)

        seg1_path = segments_dir / "segment_20260924_10_seq0001.jsonl.gz.sealed"
        seg2_path = segments_dir / "segment_20260924_11_seq0002.jsonl.gz.sealed"

        topic_v2_swap = get_event_topic("PancakeV2_Swap")
        topic_v2_sync = get_event_topic("PancakeV2_Sync")
        topic_v3_swap = get_event_topic("PancakeV3_Swap")
        topic_uni_v3_swap = get_event_topic("UniswapV3_Swap")

        # Write Segment 1 (R1 topics: blocks 100..199)
        with gzip.open(seg1_path, "wt", encoding="utf-8") as f:
            # Header
            f.write(json.dumps({"record_type": "header", "number": 100, "topic_set_sha256": R1_TOPIC_SET_SHA256}) + "\n")
            # 5 V2 swaps
            for i in range(5):
                f.write(json.dumps({
                    "record_type": "log",
                    "blockNumber": 100 + i,
                    "topics": [topic_v2_swap],
                    "address": "0xpool1",
                    "topic_set_sha256": R1_TOPIC_SET_SHA256,
                }) + "\n")
            # 3 Uniswap V3 swaps
            for i in range(3):
                f.write(json.dumps({
                    "record_type": "log",
                    "blockNumber": 110 + i,
                    "topics": [topic_uni_v3_swap],
                    "address": "0xpool2",
                    "topic_set_sha256": R1_TOPIC_SET_SHA256,
                }) + "\n")
            # Header end
            f.write(json.dumps({"record_type": "header", "number": 199, "topic_set_sha256": R1_TOPIC_SET_SHA256}) + "\n")

        # Write Segment 2 (R2 topics: blocks 200..299)
        with gzip.open(seg2_path, "wt", encoding="utf-8") as f:
            # Header
            f.write(json.dumps({"record_type": "header", "number": 200, "topic_set_sha256": R2_TOPIC_SET_SHA256}) + "\n")
            # 8 V2 swaps
            for i in range(8):
                f.write(json.dumps({
                    "record_type": "log",
                    "blockNumber": 200 + i,
                    "topics": [topic_v2_swap],
                    "address": "0xpool1",
                    "topic_set_sha256": R2_TOPIC_SET_SHA256,
                }) + "\n")
            # 4 V2 syncs
            for i in range(4):
                f.write(json.dumps({
                    "record_type": "log",
                    "blockNumber": 220 + i,
                    "topics": [topic_v2_sync],
                    "address": "0xpool1",
                    "topic_set_sha256": R2_TOPIC_SET_SHA256,
                }) + "\n")
            # 2 Pancake V3 swaps
            for i in range(2):
                f.write(json.dumps({
                    "record_type": "log",
                    "blockNumber": 250 + i,
                    "topics": [topic_v3_swap],
                    "address": "0xpool3",
                    "topic_set_sha256": R2_TOPIC_SET_SHA256,
                }) + "\n")
            # Header end
            f.write(json.dumps({"record_type": "header", "number": 299, "topic_set_sha256": R2_TOPIC_SET_SHA256}) + "\n")

        # Write manifest.json
        manifest = {
            "schema_version": "bsc-forward-manifest/1.0",
            "topic_set_sha256": R2_TOPIC_SET_SHA256,
            "subscribed_topics": R2_SUBSCRIBED_TOPICS,
            "sealed_segments": [
                {
                    "filename": seg1_path.name,
                    "topic_set_sha256": R1_TOPIC_SET_SHA256,
                    "subscribed_topics": R1_SUBSCRIBED_TOPICS,
                },
                {
                    "filename": seg2_path.name,
                    "topic_set_sha256": R2_TOPIC_SET_SHA256,
                    "subscribed_topics": R2_SUBSCRIBED_TOPICS,
                },
            ],
        }
        with open(self.test_dir / "manifest.json", "w", encoding="utf-8") as f:
            json.dump(manifest, f)

        report = analyze_forward_data(
            segment_files=[seg1_path, seg2_path],
            pool_meta={},
            min_blocks=1,
            data_dir=self.test_dir,
        )

        cov = report["coverage"]
        groups = cov["topic_set_groups"]
        self.assertIn(R1_TOPIC_SET_SHA256, groups)
        self.assertIn(R2_TOPIC_SET_SHA256, groups)

        grp1 = groups[R1_TOPIC_SET_SHA256]
        self.assertEqual(grp1["start_block"], 100)
        self.assertEqual(grp1["end_block"], 199)
        self.assertEqual(grp1["block_span"], 100)
        # In R1: PancakeV2_Swap = 5, UniswapV3_Swap = 3
        self.assertEqual(grp1["event_counts"]["PancakeV2_Swap"], 5)
        self.assertEqual(grp1["event_counts"]["UniswapV3_Swap"], 3)
        # Position 3 (0-indexed 2) is effectively subscribed
        self.assertEqual(grp1["event_counts"]["PancakeV4_Swap"], 0)
        # Position 4 (0-indexed 3) in single-sub is silently dropped by WS endpoint -> NOT_SUBSCRIBED_EFFECTIVE
        self.assertEqual(grp1["event_counts"]["Venus_LiquidateBorrow"], "NOT_SUBSCRIBED_EFFECTIVE")
        # NOT subscribed in R1: must be NOT_SUBSCRIBED string!
        self.assertEqual(grp1["event_counts"]["PancakeV2_Sync"], "NOT_SUBSCRIBED")
        self.assertEqual(grp1["event_counts"]["PancakeV3_Swap"], "NOT_SUBSCRIBED")
        self.assertEqual(grp1["event_counts"]["PancakeInfinity_CL_Swap"], "NOT_SUBSCRIBED")

        grp2 = groups[R2_TOPIC_SET_SHA256]
        self.assertEqual(grp2["start_block"], 200)
        self.assertEqual(grp2["end_block"], 299)
        self.assertEqual(grp2["block_span"], 100)
        # In R2 (single sub with 7 topics): positions 1..3 (index 0, 1, 2) are effectively subscribed
        # index 0: PancakeV2_Swap, index 1: PancakeV2_Sync, index 2: UniswapV3_Swap
        self.assertEqual(grp2["event_counts"]["PancakeV2_Swap"], 8)
        self.assertEqual(grp2["event_counts"]["PancakeV2_Sync"], 4)
        self.assertEqual(grp2["event_counts"]["UniswapV3_Swap"], 0)
        # Positions >= 4 (index >= 3) in R2 single sub are silently dropped -> NOT_SUBSCRIBED_EFFECTIVE
        self.assertEqual(grp2["event_counts"]["PancakeV3_Swap"], "NOT_SUBSCRIBED_EFFECTIVE")
        self.assertEqual(grp2["event_counts"]["PancakeV4_Swap"], "NOT_SUBSCRIBED_EFFECTIVE")
        self.assertEqual(grp2["event_counts"]["PancakeInfinity_CL_Swap"], "NOT_SUBSCRIBED_EFFECTIVE")
        self.assertEqual(grp2["event_counts"]["Venus_LiquidateBorrow"], "NOT_SUBSCRIBED_EFFECTIVE")

        # Check per-event subscription windows
        windows = cov["per_event_subscription_windows"]
        v3_windows = windows["PancakeV3_Swap"]["windows"]
        self.assertEqual(len(v3_windows), 2)
        self.assertEqual(v3_windows[0]["status"], "NOT_SUBSCRIBED")
        self.assertEqual(v3_windows[0]["count"], "NOT_SUBSCRIBED")
        self.assertEqual(v3_windows[1]["status"], "NOT_SUBSCRIBED_EFFECTIVE")
        self.assertEqual(v3_windows[1]["count"], "NOT_SUBSCRIBED_EFFECTIVE")

        uni_windows = windows["UniswapV3_Swap"]["windows"]
        self.assertEqual(len(uni_windows), 2)
        self.assertEqual(uni_windows[0]["status"], "SUBSCRIBED")
        self.assertEqual(uni_windows[0]["count"], 3)
        self.assertEqual(uni_windows[1]["status"], "SUBSCRIBED")
        self.assertEqual(uni_windows[1]["count"], 0)

    # 10. Requirement 4 & 6: Legacy segments position >= 4 marked NOT_SUBSCRIBED_EFFECTIVE; R3 (3/3/1) all effective
    def test_legacy_segment_topic_position_ge_4_not_subscribed_effective(self):
        """Test that single-sub legacy segments with >3 topics mark topic index >= 3 as NOT_SUBSCRIBED_EFFECTIVE, while R3 (3/3/1) marks all 7 effective."""
        from tools.bsc_forward_analyze import R3_TOPIC_SET_SHA256, R3_SUBSCRIPTION_GROUPS

        # Create R3 segment
        seg3_path = self.test_dir / "segment_003.jsonl.gz"
        with gzip.open(seg3_path, "wt", encoding="utf-8") as f:
            f.write(json.dumps({"record_type": "header", "number": 300, "hash": "0x300", "parentHash": "0x299", "timestamp": "0x65000000"}) + "\n")
            f.write(json.dumps({"record_type": "header", "number": 301, "hash": "0x301", "parentHash": "0x300", "timestamp": "0x65000003"}) + "\n")
            # Write 1 log for each of the 7 events
            for i, ev in enumerate(EVENT_TABLE):
                f.write(json.dumps({
                    "record_type": "log",
                    "blockNumber": 300,
                    "address": f"0xpool{i}",
                    "topics": [ev.topic0],
                    "data": "0x",
                    "transactionHash": f"0xtx{i}",
                    "logIndex": hex(i),
                    "transactionIndex": "0x0",
                }) + "\n")

        manifest = {
            "schema_version": "bsc-forward-manifest/1.0",
            "topic_set_sha256": R3_TOPIC_SET_SHA256,
            "subscription_groups": R3_SUBSCRIPTION_GROUPS,
            "sealed_segments": [
                {
                    "filename": seg3_path.name,
                    "topic_set_sha256": R3_TOPIC_SET_SHA256,
                    "subscription_groups": R3_SUBSCRIPTION_GROUPS,
                }
            ],
        }
        with open(self.test_dir / "manifest.json", "w", encoding="utf-8") as f:
            json.dump(manifest, f)

        report = analyze_forward_data(
            segment_files=[seg3_path],
            pool_meta={},
            min_blocks=1,
            data_dir=self.test_dir,
        )

        cov = report["coverage"]
        groups = cov["topic_set_groups"]
        self.assertIn(R3_TOPIC_SET_SHA256, groups)

        grp3 = groups[R3_TOPIC_SET_SHA256]
        # In R3: partitioned 3/3/1, ALL 7 events must have numeric counts (no NOT_SUBSCRIBED_EFFECTIVE)
        self.assertEqual(len(grp3["effective_events"] if "effective_events" in grp3 else grp3["effective_subscribed_events"]), 7)
        self.assertEqual(len(grp3["ineffective_subscribed_events"]), 0)
        for ev in EVENT_TABLE:
            cnt = grp3["event_counts"][ev.name]
            self.assertIsInstance(cnt, int)
            self.assertEqual(cnt, 1)


    def test_aggregate3_encode_decode_allow_failure_and_bytes32_symbol(self):
        """Tests aggregate3 calldata encoding, decoding with allowFailure=True failures,
        and string decoding with both dynamic string and bytes32."""
        sel_token0 = compute_selector("token0()")
        sel_fee = compute_selector("fee()")
        sel_symbol = compute_selector("symbol()")

        calls = [
            ("0x1111111111111111111111111111111111111111", False, sel_token0),
            ("0x2222222222222222222222222222222222222222", True, sel_fee),
            ("0x3333333333333333333333333333333333333333", True, sel_symbol),
            ("0x4444444444444444444444444444444444444444", True, sel_symbol),
        ]
        calldata = encode_aggregate3_calldata(calls)
        sel_agg = compute_selector("aggregate3((address,bool,bytes)[])")
        self.assertTrue(calldata.startswith(sel_agg))

        # Synthetic Result[] payload:
        # Result 0: success=True, token0 address = 0xaaaa000000000000000000000000000000000000
        # Result 1: success=False, returnData = 0x (allowFailure failed item, e.g. V2 pool reverting on fee)
        # Result 2: success=True, bytes32 symbol = "MKR"
        # Result 3: success=True, dynamic string symbol = "CAKE"
        res_token0 = "0x" + f"{0xaaaa000000000000000000000000000000000000:>064x}"
        res_fee_fail = "0x"
        res_sym_bytes32 = "0x" + "MKR".encode("utf-8").hex().ljust(64, "0")
        res_sym_dyn = "0x" + f"{32:064x}" + f"{4:064x}" + "CAKE".encode("utf-8").hex().ljust(64, "0")

        mock_results = [
            (True, res_token0),
            (False, res_fee_fail),
            (True, res_sym_bytes32),
            (True, res_sym_dyn),
        ]

        n = len(mock_results)
        tuple_payloads = []
        for success, ret_data in mock_results:
            s_word = f"{(1 if success else 0):064x}"
            offset_word = f"{64:064x}"
            data_bytes = bytes.fromhex(ret_data[2:] if ret_data.startswith("0x") else ret_data)
            len_word = f"{len(data_bytes):064x}"
            pad = (32 - len(data_bytes) % 32) % 32
            data_hex = data_bytes.hex() + ("00" * pad)
            tuple_payloads.append(s_word + offset_word + len_word + data_hex)

        offsets = []
        cur_off = n * 32
        for tp in tuple_payloads:
            offsets.append(cur_off)
            cur_off += len(tp) // 2

        offsets_hex = "".join(f"{off:064x}" for off in offsets)
        tuples_hex = "".join(tuple_payloads)
        encoded_ret = "0x" + f"{32:064x}" + f"{n:064x}" + offsets_hex + tuples_hex

        decoded = decode_aggregate3_result(encoded_ret)
        self.assertEqual(len(decoded), 4)

        # 1. Success item
        self.assertTrue(decoded[0][0])
        self.assertIn("aaaa", decoded[0][1].lower())

        # 2. Failed allowFailure item
        self.assertFalse(decoded[1][0])
        self.assertEqual(decoded[1][1], "0x")

        # 3. bytes32 symbol decoded
        self.assertTrue(decoded[2][0])
        self.assertEqual(decode_string_result(decoded[2][1]), "MKR")

        # 4. dynamic string symbol decoded
        self.assertTrue(decoded[3][0])
        self.assertEqual(decode_string_result(decoded[3][1]), "CAKE")


    def test_multicall_batch_chunking_and_activity_sorting(self):
        """Tests Multicall3 batch chunking, descending activity sorting,
        and strict eth_getCode check without fallback."""
        mock_now = [1000.0]
        recorded_calls = []

        class MockMulticallClient(RateLimitedRpcClient):
            def __init__(self, has_code=True, **kwargs):
                super().__init__(**kwargs)
                self.has_code = has_code

            def call(self, endpoint_alias, url, method, params, req_id=1, timeout=10.0):
                self._wait_for_rate_limit(endpoint_alias)
                self.last_request_time[endpoint_alias] = self.clock_fn()
                self.calls_executed += 1
                recorded_calls.append((method, params))

                if method == "eth_getCode":
                    if self.has_code:
                        return {"ok": True, "http_status": 200, "result": "0x60806040"}
                    else:
                        return {"ok": True, "http_status": 200, "result": "0x"}

                if method == "eth_call":
                    calldata = params[0].get("data", "")
                    raw = calldata[10:] if calldata.startswith("0x") else calldata[8:]
                    arr_off = int(raw[:64], 16) * 2
                    cnt = int(raw[arr_off : arr_off + 64], 16)

                    results = []
                    for i in range(cnt):
                        results.append((True, "0x0000000000000000000000001111111111111111111111111111111111111111"))

                    n = len(results)
                    tuple_payloads = []
                    for success, ret_data in results:
                        s_word = f"{(1 if success else 0):064x}"
                        offset_word = f"{64:064x}"
                        data_bytes = bytes.fromhex(ret_data[2:])
                        len_word = f"{len(data_bytes):064x}"
                        pad = (32 - len(data_bytes) % 32) % 32
                        data_hex = data_bytes.hex() + ("00" * pad)
                        tuple_payloads.append(s_word + offset_word + len_word + data_hex)

                    offsets = []
                    cur_off = n * 32
                    for tp in tuple_payloads:
                        offsets.append(cur_off)
                        cur_off += len(tp) // 2

                    offsets_hex = "".join(f"{off:064x}" for off in offsets)
                    tuples_hex = "".join(tuple_payloads)
                    enc_ret = "0x" + f"{32:064x}" + f"{n:064x}" + offsets_hex + tuples_hex
                    return {"ok": True, "http_status": 200, "result": enc_ret}

                return {"ok": False, "error": "unknown method"}

        # 1. Verify eth_getCode empty code aborts without fallback
        bad_client = MockMulticallClient(
            has_code=False,
            min_interval_sec=0.0,
            clock_fn=lambda: mock_now[0],
            sleep_fn=lambda s: None,
        )
        fetcher_bad = PoolMetaFetcher(
            meta_file=self.test_dir / "meta_bad.json",
            max_calls=10,
            client=bad_client,
            clock_fn=lambda: mock_now[0],
            sleep_fn=lambda s: None,
        )
        with self.assertRaises(RuntimeError) as ctx:
            fetcher_bad.fetch_missing_pools_multicall([{"address": "0xpool_1", "log_count": 10}])
        self.assertIn("NO code at", str(ctx.exception))
        self.assertEqual(bad_client.calls_executed, 1)

        # 2. Verify activity sorting and batch chunking
        recorded_calls.clear()
        good_client = MockMulticallClient(
            has_code=True,
            min_interval_sec=0.0,
            clock_fn=lambda: mock_now[0],
            sleep_fn=lambda s: None,
        )
        fetcher_good = PoolMetaFetcher(
            meta_file=self.test_dir / "meta_good.json",
            max_calls=10,
            client=good_client,
            clock_fn=lambda: mock_now[0],
            sleep_fn=lambda s: None,
        )

        missing_pools = [
            {"address": "0xpool_low00000000000000000000000000000000", "log_count": 5},
            {"address": "0xpool_top00000000000000000000000000000000", "log_count": 500},
            {"address": "0xpool_mid00000000000000000000000000000000", "log_count": 50},
        ]
        # batch_size=8: 4 subcalls per pool -> 2 pools per batch
        res = fetcher_good.fetch_missing_pools_multicall(missing_pools, batch_size=8)
        self.assertEqual(res["completed"], 3)

        # Check call order: first eth_getCode, then batch 1 with pool_top and pool_mid, then batch 2 with pool_low
        eth_calls = [c for c in recorded_calls if c[0] == "eth_call"]
        self.assertGreaterEqual(len(eth_calls), 2)
        first_batch_calldata = eth_calls[0][1][0]["data"].lower()
        self.assertIn("pool_top", first_batch_calldata)
        self.assertIn("pool_mid", first_batch_calldata)
        second_batch_calldata = eth_calls[1][1][0]["data"].lower()
        self.assertIn("pool_low", second_batch_calldata)


    def test_closed_loop_arbitrage_v2_v3_mixed_two_and_three_legs(self):
        """Tests closed-loop arbitrage profit calculation:
        1. Mixed 2-leg V2 + V3 (signed amounts handling).
        2. Mixed 3-leg V2 + V2 + V3.
        3. USD conversion via window WBNB/USDT midprice.
        4. GROSS_BEFORE_GAS explicit accounting and top-20 market share."""
        token_wbnb = "0xbb4cdb9cbd36b01bd1cbaebf2de08d9173bc095c"
        token_usdt = "0x55d398326f99059ff775485246999027b3197955"
        token_cake = "0x0e09fabb73bd3ade0a17ecc321fd13a19e81ce82"

        pool_wbnb_usdt_v2 = "0x1111000000000000000000000000000000000001"
        pool_wbnb_usdt_v3 = "0x2222000000000000000000000000000000000002"
        pool_wbnb_cake_v2 = "0x3333000000000000000000000000000000000003"
        pool_cake_usdt_v3 = "0x4444000000000000000000000000000000000004"

        pool_meta = {
            pool_wbnb_usdt_v2: {
                "token0": token_wbnb,
                "token1": token_usdt,
                "token0_symbol": "WBNB",
                "token1_symbol": "USDT",
                "token0_decimals": 18,
                "token1_decimals": 18,
                "version": "V2",
                "fee": 2500,
            },
            pool_wbnb_usdt_v3: {
                "token0": token_wbnb,
                "token1": token_usdt,
                "token0_symbol": "WBNB",
                "token1_symbol": "USDT",
                "token0_decimals": 18,
                "token1_decimals": 18,
                "version": "V3",
                "fee": 500,
            },
            pool_wbnb_cake_v2: {
                "token0": token_wbnb,
                "token1": token_cake,
                "token0_symbol": "WBNB",
                "token1_symbol": "CAKE",
                "token0_decimals": 18,
                "token1_decimals": 18,
                "version": "V2",
                "fee": 2500,
            },
            pool_cake_usdt_v3: {
                "token0": token_cake,
                "token1": token_usdt,
                "token0_symbol": "CAKE",
                "token1_symbol": "USDT",
                "token0_decimals": 18,
                "token1_decimals": 18,
                "version": "V3",
                "fee": 500,
            },
        }

        quote_config_path = self.test_dir / "bsc_quote_tokens.toml"
        quote_config_path.write_text(
            f"""
[quote_tokens.WBNB]
symbol = "WBNB"
address = "{token_wbnb}"
decimals = 18
is_anchor_usd = false
price_source = "WBNB_USDT_POOL_MIDPRICE"

[quote_tokens.USDT]
symbol = "USDT"
address = "{token_usdt}"
decimals = 18
is_anchor_usd = true
price_usd = 1.0
""",
            encoding="utf-8",
        )

        topic_sync = get_event_topic("PancakeV2_Sync")
        topic_v2_swap = get_event_topic("PancakeV2_Swap")
        topic_v3_swap = get_event_topic("UniswapV3_Swap")

        attacker_addr = "0xattacker11111111111111111111111111111111"
        lines = []

        # Block 100: V2 Sync setting WBNB price to 600 USDT (r0 = 1000 WBNB, r1 = 600000 USDT)
        lines.append({
            "synthetic_test_fixture": True,
            "kind": "log",
            "blockNumber": 100,
            "address": pool_wbnb_usdt_v2,
            "topics": [topic_sync],
            "data": f"0x{(1000 * 10**18):064x}{(600000 * 10**18):064x}",
            "transactionHash": "0xtx_sync",
            "logIndex": 1,
        })

        # Tx 1: 2-leg V2 + V3 arbitrage starting and ending in WBNB
        # Leg 1: V2 Swap - user pays 10 WBNB (token0 in), gets 6100 USDT (token1 out)
        lines.append({
            "synthetic_test_fixture": True,
            "kind": "log",
            "blockNumber": 100,
            "transactionHash": "0xarb_2leg",
            "address": pool_wbnb_usdt_v2,
            "topics": [topic_v2_swap, "0x000000000000000000000000" + attacker_addr[2:], "0x0"],
            "data": f"0x{(10 * 10**18):064x}{0:064x}{0:064x}{(6100 * 10**18):064x}",
            "logIndex": 2,
            "transactionIndex": 1,
        })
        # Leg 2: V3 Swap - user pays 6100 USDT (amount1 > 0), gets 10.5 WBNB (amount0 < 0)
        amt0_neg = (1 << 256) - int(10.5 * 10**18)
        amt1_pos = int(6100 * 10**18)
        sqrt_600 = int((600.0) ** 0.5 * (1 << 96))
        lines.append({
            "synthetic_test_fixture": True,
            "kind": "log",
            "blockNumber": 100,
            "transactionHash": "0xarb_2leg",
            "address": pool_wbnb_usdt_v3,
            "topics": [topic_v3_swap, "0x000000000000000000000000" + attacker_addr[2:], "0x0"],
            "data": f"0x{amt0_neg:064x}{amt1_pos:064x}{sqrt_600:064x}{1000:064x}{0:064x}",
            "logIndex": 3,
            "transactionIndex": 1,
        })

        # Tx 2: 3-leg V2 + V2 + V3 arbitrage starting and ending in USDT
        # Leg 1: V2 Swap - user pays 1000 USDT (token1 in), gets 1.7 WBNB (token0 out)
        lines.append({
            "synthetic_test_fixture": True,
            "kind": "log",
            "blockNumber": 100,
            "transactionHash": "0xarb_3leg",
            "address": pool_wbnb_usdt_v2,
            "topics": [topic_v2_swap, "0x000000000000000000000000" + attacker_addr[2:], "0x0"],
            "data": f"0x{0:064x}{(1000 * 10**18):064x}{(17 * 10**17):064x}{0:064x}",
            "logIndex": 4,
            "transactionIndex": 2,
        })
        # Leg 2: V2 Swap - user pays 1.7 WBNB (token0 in), gets 500 CAKE (token1 out)
        lines.append({
            "synthetic_test_fixture": True,
            "kind": "log",
            "blockNumber": 100,
            "transactionHash": "0xarb_3leg",
            "address": pool_wbnb_cake_v2,
            "topics": [topic_v2_swap, "0x000000000000000000000000" + attacker_addr[2:], "0x0"],
            "data": f"0x{(17 * 10**17):064x}{0:064x}{0:064x}{(500 * 10**18):064x}",
            "logIndex": 5,
            "transactionIndex": 2,
        })
        # Leg 3: V3 Swap - user pays 500 CAKE (amount0 > 0), gets 1050 USDT (amount1 < 0)
        amt0_pos3 = int(500 * 10**18)
        amt1_neg3 = (1 << 256) - int(1050 * 10**18)
        lines.append({
            "synthetic_test_fixture": True,
            "kind": "log",
            "blockNumber": 100,
            "transactionHash": "0xarb_3leg",
            "address": pool_cake_usdt_v3,
            "topics": [topic_v3_swap, "0x000000000000000000000000" + attacker_addr[2:], "0x0"],
            "data": f"0x{amt0_pos3:064x}{amt1_neg3:064x}{1000:064x}{1000:064x}{0:064x}",
            "logIndex": 6,
            "transactionIndex": 2,
        })

        seg_file = self.test_dir / "segment_closed_loop.jsonl.gz.sealed"
        with gzip.open(seg_file, "wt", encoding="utf-8") as f:
            for item in lines:
                f.write(json.dumps(item) + "\n")

        report = analyze_forward_data(
            segment_files=[seg_file],
            pool_meta=pool_meta,
            min_blocks=1,
            quote_tokens_file=quote_config_path,
            # Isolate from the worktree's real data/bsc_forward/manifest.json (see
            # test_cyclic_arb_and_sandwich_detection for why this matters).
            # Isolate from the worktree's real data/bsc_forward/manifest.json
            # (written continuously by whatever forward-collector process may be
            # running here) by supplying the module's own "no manifest found"
            # fallback grouping (R3_*, chunked <=3 topics/group like a real WS
            # subscription) explicitly, instead of relying on disk discovery.
            manifest_data={
                "topic_set_sha256": R3_TOPIC_SET_SHA256,
                "subscription_groups": R3_SUBSCRIPTION_GROUPS,
            },
        )

        cyclic = report["incumbent_behavior"]["cyclic_arbitrage"]
        self.assertEqual(cyclic["candidate_count"], 2)
        self.assertEqual(cyclic["gas_accounting"], "GROSS_BEFORE_GAS")

        # Check Tx 1 profit: 10.5 - 10.0 = 0.5 WBNB * 600 USDT/WBNB = 300.0 USD
        self.assertAlmostEqual(cyclic["profit_distribution_token"]["WBNB"]["total_profit"], 0.5, places=4)

        # Check Tx 2 profit: 1050 - 1000 = 50.0 USDT * 1.0 = 50.0 USD
        self.assertAlmostEqual(cyclic["profit_distribution_token"]["USDT"]["total_profit"], 50.0, places=4)

        # Check USD total: 300.0 + 50.0 = 350.0 USD
        dist_usd = cyclic["profit_distribution_usd"]
        self.assertEqual(dist_usd["status"], "PRICED")
        self.assertEqual(dist_usd["priced_count"], 2)
        self.assertAlmostEqual(dist_usd["total_profit_usd"], 350.0, places=2)

        # Check Top-20 actor market share
        top_actor = cyclic["top_20_actors"][0]
        self.assertEqual(top_actor["address"], attacker_addr)
        self.assertEqual(top_actor["count"], 2)
        self.assertAlmostEqual(top_actor["share"], 1.0, places=2)
        self.assertAlmostEqual(top_actor["profit_usd_total"], 350.0, places=2)


    def test_closed_loop_arbitrage_unpriced_path(self):
        """Tests UNPRICED handling when quote tokens config table is missing or token is unpriced."""
        token_a = "0xaaaa000000000000000000000000000000000000"
        token_b = "0xbbbb000000000000000000000000000000000000"
        pool_1 = "0xpool100000000000000000000000000000000000"
        pool_2 = "0xpool200000000000000000000000000000000000"

        pool_meta = {
            pool_1: {"token0": token_a, "token1": token_b, "token0_symbol": "TOKENA", "fee": 2500},
            pool_2: {"token0": token_a, "token1": token_b, "token0_symbol": "TOKENA", "fee": 2500},
        }

        topic_v2_swap = get_event_topic("PancakeV2_Swap")
        attacker_addr = "0xattacker00000000000000000000000000000000"

        lines = [
            {
                "synthetic_test_fixture": True,
                "kind": "log",
                "blockNumber": 200,
                "transactionHash": "0xarb_unpriced",
                "address": pool_1,
                "topics": [topic_v2_swap, "0x000000000000000000000000" + attacker_addr[2:], "0x0"],
                "data": f"0x{(10 * 10**18):064x}{0:064x}{0:064x}{(6000 * 10**18):064x}",
                "logIndex": 1,
                "transactionIndex": 0,
            },
            {
                "synthetic_test_fixture": True,
                "kind": "log",
                "blockNumber": 200,
                "transactionHash": "0xarb_unpriced",
                "address": pool_2,
                "topics": [topic_v2_swap, "0x000000000000000000000000" + attacker_addr[2:], "0x0"],
                "data": f"0x{0:064x}{(6000 * 10**18):064x}{(11 * 10**18):064x}{0:064x}",
                "logIndex": 2,
                "transactionIndex": 0,
            },
        ]

        seg_file = self.test_dir / "segment_unpriced.jsonl.gz.sealed"
        with gzip.open(seg_file, "wt", encoding="utf-8") as f:
            for item in lines:
                f.write(json.dumps(item) + "\n")

        # Scenario A: quote_tokens_file is missing / non-existent
        missing_config_path = self.test_dir / "non_existent_config.toml"
        report_missing = analyze_forward_data(
            segment_files=[seg_file],
            pool_meta=pool_meta,
            min_blocks=1,
            quote_tokens_file=missing_config_path,
            # Isolate from the worktree's real data/bsc_forward/manifest.json (see
            # test_cyclic_arb_and_sandwich_detection for why this matters).
            # Isolate from the worktree's real data/bsc_forward/manifest.json
            # (written continuously by whatever forward-collector process may be
            # running here) by supplying the module's own "no manifest found"
            # fallback grouping (R3_*, chunked <=3 topics/group like a real WS
            # subscription) explicitly, instead of relying on disk discovery.
            manifest_data={
                "topic_set_sha256": R3_TOPIC_SET_SHA256,
                "subscription_groups": R3_SUBSCRIPTION_GROUPS,
            },
        )

        cyclic_missing = report_missing["incumbent_behavior"]["cyclic_arbitrage"]
        self.assertEqual(cyclic_missing["candidate_count"], 1)
        self.assertEqual(cyclic_missing["profit_distribution_usd"]["status"], "UNPRICED")
        self.assertIsNone(cyclic_missing["profit_distribution_usd"]["total_profit_usd"])
        self.assertEqual(cyclic_missing["events"][0]["pricing_status"], "UNPRICED")
        self.assertIsNone(cyclic_missing["events"][0]["profit_usd"])
        self.assertAlmostEqual(cyclic_missing["events"][0]["profit_token"], 1.0, places=4)

    def test_resolve_quote_tokens_ignores_blank_address_even_with_symbol_match(self):
        """R14-BSCMETA2 regression: resolve_quote_tokens() must NEVER treat a pool's
        on-chain symbol() string as proof of quote-token identity. BSC has
        imitation/scam tokens whose symbol() returns "WBNB" on a contract that is
        NOT the real WBNB. Before the fix, any pool_meta entry with
        token0_symbol/token1_symbol matching a configured symbol key -- even one
        whose `address` field was left blank in the TOML -- got silently resolved
        to that blank-address symbol's price/anchor metadata. This test asserts
        that a spoofed-symbol token address is absent from the resolved map, and
        that resolving still works normally for a symbol with a real configured
        address."""
        real_wbnb = "0x" + "11" * 20
        fake_wbnb = "0x" + "99" * 20  # imitation contract, symbol()=="WBNB"

        quote_config = {
            "quote_tokens": {
                "WBNB": {"address": real_wbnb, "decimals": 18, "is_anchor_usd": False},
                # FDUSD left blank in config, exactly like the real
                # config/bsc_quote_tokens.toml template pending main-reviewer fill-in.
                "FDUSD": {"address": "", "decimals": 18, "is_anchor_usd": True, "price_usd": 1.0},
            }
        }
        pool_meta = {
            "0xpool_spoofed_fdusd00000000000000000000000": {
                "token0": fake_wbnb,
                "token1": "0xsome_other_token000000000000000000000000",
                "token0_symbol": "FDUSD",  # spoofed: symbol matches config key, address does not
                "token1_symbol": "XYZ",
            },
        }

        resolved = resolve_quote_tokens(quote_config, pool_meta)

        self.assertIn(real_wbnb.lower(), resolved)
        self.assertEqual(resolved[real_wbnb.lower()]["symbol"], "WBNB")
        self.assertNotIn(fake_wbnb.lower(), resolved)
        # Only the one explicitly-configured address is ever present -- a blank
        # config address never gets backfilled from any pool's symbol string.
        self.assertEqual(len(resolved), 1)

    def test_quote_token_spoofed_symbol_stays_unpriced_end_to_end(self):
        """End-to-end (analyze_forward_data, explicit manifest_data, zero network):
        a closed-loop arb whose start/end token has a spoofed "WBNB" symbol() but
        an address NOT present in config/bsc_quote_tokens.toml must be reported
        UNPRICED, never priced off the real WBNB's price_source by symbol
        coincidence."""
        fake_wbnb = "0xfake000000000000000000000000000000000000"
        token_b = "0xtokenb00000000000000000000000000000000000"
        pool_1 = "0xpoolspoof100000000000000000000000000000000"
        pool_2 = "0xpoolspoof200000000000000000000000000000000"

        pool_meta = {
            pool_1: {"token0": fake_wbnb, "token1": token_b, "token0_symbol": "WBNB", "token1_symbol": "XYZ", "fee": 2500},
            pool_2: {"token0": fake_wbnb, "token1": token_b, "token0_symbol": "WBNB", "token1_symbol": "XYZ", "fee": 2500},
        }

        quote_config_path = self.test_dir / "bsc_quote_tokens_spoof.toml"
        quote_config_path.write_text(
            """
[quote_tokens.WBNB]
symbol = "WBNB"
address = "0x0000000000000000000000000000000000beef"
decimals = 18
is_anchor_usd = false
""",
            encoding="utf-8",
        )

        topic_v2_swap = get_event_topic("PancakeV2_Swap")
        attacker_addr = "0xattacker00000000000000000000000000000000"
        lines = [
            {
                "synthetic_test_fixture": True,
                "kind": "log",
                "blockNumber": 300,
                "transactionHash": "0xarb_spoofed_wbnb",
                "address": pool_1,
                "topics": [topic_v2_swap, "0x000000000000000000000000" + attacker_addr[2:], "0x0"],
                "data": f"0x{(10 * 10**18):064x}{0:064x}{0:064x}{(6000 * 10**18):064x}",
                "logIndex": 1,
                "transactionIndex": 0,
            },
            {
                "synthetic_test_fixture": True,
                "kind": "log",
                "blockNumber": 300,
                "transactionHash": "0xarb_spoofed_wbnb",
                "address": pool_2,
                "topics": [topic_v2_swap, "0x000000000000000000000000" + attacker_addr[2:], "0x0"],
                "data": f"0x{0:064x}{(6000 * 10**18):064x}{(11 * 10**18):064x}{0:064x}",
                "logIndex": 2,
                "transactionIndex": 0,
            },
        ]
        seg_file = self.test_dir / "segment_spoofed_wbnb.jsonl.gz.sealed"
        with gzip.open(seg_file, "wt", encoding="utf-8") as f:
            for item in lines:
                f.write(json.dumps(item) + "\n")

        report = analyze_forward_data(
            segment_files=[seg_file],
            pool_meta=pool_meta,
            min_blocks=1,
            quote_tokens_file=quote_config_path,
            manifest_data={
                "topic_set_sha256": R3_TOPIC_SET_SHA256,
                "subscription_groups": R3_SUBSCRIPTION_GROUPS,
            },
        )

        cyclic = report["incumbent_behavior"]["cyclic_arbitrage"]
        self.assertEqual(cyclic["candidate_count"], 1)
        self.assertEqual(
            cyclic["profit_distribution_usd"]["status"],
            "UNPRICED",
            "A pool whose symbol() spoofs WBNB but whose address is not in "
            "config/bsc_quote_tokens.toml must never be priced via the real "
            "WBNB's configured price_source.",
        )



    def test_real_and_fake_wbnb_pools_mixed_same_input(self):
        """R15-WBNBTEST regression (PR #27 / R14-BSCMETA2 fix): a REAL WBNB pool and
        an IMITATION pool whose on-chain symbol() also returns "WBNB" but whose
        contract address is NOT config/bsc_quote_tokens.toml's configured WBNB
        address (0xbb4CdB9CBd36B01bD1cBaEBF2De08d9173bc095c) are fed into
        analyze_forward_data() together, in the SAME segment file / SAME call.
        Asserts:
        1. The imitation pool's token never enters resolve_quote_tokens()'s map,
           so it can never be treated as the WBNB quote token for pairing/pricing.
        2. A closed-loop arb starting/ending in the imitation token stays UNPRICED
           (TOKEN_NOT_IN_QUOTE_CONFIG), never priced via the real WBNB's midprice.
        3. A closed-loop arb starting/ending in the REAL WBNB is priced normally,
           using the window WBNB/USDT anchor midprice computed strictly from the
           REAL WBNB/USDT pool's reserves.
        4. A second imitation pool paired directly against real USDT, whose Sync
           reserves imply a wildly different (~50000) per-"WBNB" USD price, does
           NOT get merged into the WBNB/USDT anchor price pool -- the real
           profit_usd stays exactly at the value implied by the REAL anchor pool
           alone, proving the imitation pool was excluded from pairing, not just
           averaged in and diluted.
        """
        real_wbnb = "0xbb4cdb9cbd36b01bd1cbaebf2de08d9173bc095c"
        real_usdt = "0x55d398326f99059ff775485246999027b3197955"
        fake_wbnb = "0x" + "aa" * 20  # imitation contract, symbol() == "WBNB", NOT the real address
        token_x = "0x" + "b1" * 20
        token_y = "0x" + "c2" * 20

        anchor_pool = "0x" + "d0" * 20          # real WBNB/USDT anchor
        fake_anchor_pool = "0x" + "d9" * 20      # imitation-WBNB/real-USDT decoy anchor
        pool_real_1 = "0x" + "e1" * 20
        pool_real_2 = "0x" + "e2" * 20
        pool_fake_1 = "0x" + "f1" * 20
        pool_fake_2 = "0x" + "f2" * 20

        attacker_real = "0x" + "11" * 20
        attacker_fake = "0x" + "22" * 20

        pool_meta = {
            anchor_pool: {
                "token0": real_usdt, "token1": real_wbnb,
                "token0_decimals": 18, "token1_decimals": 18,
                "token0_symbol": "USDT", "token1_symbol": "WBNB",
                "version": "V2", "fee": 2500,
            },
            fake_anchor_pool: {
                "token0": fake_wbnb, "token1": real_usdt,
                "token0_decimals": 18, "token1_decimals": 18,
                "token0_symbol": "WBNB", "token1_symbol": "USDT",  # symbol spoofed on token0
                "version": "V2", "fee": 2500,
            },
            pool_real_1: {
                "token0": real_wbnb, "token1": token_x,
                "token0_decimals": 18, "token1_decimals": 18,
                "token0_symbol": "WBNB", "token1_symbol": "TOKX",
                "version": "V2", "fee": 2500,
            },
            pool_real_2: {
                "token0": token_x, "token1": real_wbnb,
                "token0_decimals": 18, "token1_decimals": 18,
                "token0_symbol": "TOKX", "token1_symbol": "WBNB",
                "version": "V2", "fee": 2500,
            },
            pool_fake_1: {
                "token0": fake_wbnb, "token1": token_y,
                "token0_decimals": 18, "token1_decimals": 18,
                "token0_symbol": "WBNB", "token1_symbol": "TOKY",  # spoofed symbol
                "version": "V2", "fee": 2500,
            },
            pool_fake_2: {
                "token0": token_y, "token1": fake_wbnb,
                "token0_decimals": 18, "token1_decimals": 18,
                "token0_symbol": "TOKY", "token1_symbol": "WBNB",  # spoofed symbol
                "version": "V2", "fee": 2500,
            },
        }

        quote_config_path = self.test_dir / "bsc_quote_tokens_mixed.toml"
        quote_config_path.write_text(
            f"""
[quote_tokens.WBNB]
symbol = "WBNB"
address = "{real_wbnb}"
decimals = 18
is_anchor_usd = false

[quote_tokens.USDT]
symbol = "USDT"
address = "{real_usdt}"
decimals = 18
is_anchor_usd = true
price_usd = 1.0
""",
            encoding="utf-8",
        )

        # Direct config-resolution check: the imitation address must be absent
        # from the resolved quote map even though pool_meta labels it "WBNB".
        quote_config = load_quote_tokens_config(quote_config_path)
        resolved = resolve_quote_tokens(quote_config, pool_meta)
        self.assertIn(real_wbnb, resolved)
        self.assertNotIn(fake_wbnb, resolved)

        topic_v2_swap = get_event_topic("PancakeV2_Swap")
        topic_sync = get_event_topic("PancakeV2_Sync")

        # REAL WBNB/USDT reserves: 600000 USDT vs 1000 WBNB -> anchor price = 600 USDT/WBNB.
        real_usdt_reserve = 600_000 * 10**18
        real_wbnb_reserve = 1_000 * 10**18
        expected_wbnb_usd_midprice = real_usdt_reserve / real_wbnb_reserve  # 600.0, from real reserves only

        # DECOY anchor reserves implying a wildly different (~50000) per-"WBNB" price.
        # If the pre-fix bug (symbol-based matching) reappeared, this would corrupt
        # the WBNB/USDT anchor pricing pool.
        fake_wbnb_reserve = 1 * 10**18
        fake_usdt_reserve = 50_000 * 10**18

        real_wbnb_in = 10 * 10**18
        real_tokx_out = 5_000 * 10**18
        real_tokx_in = real_tokx_out
        real_wbnb_out = 11 * 10**18
        expected_real_profit_token = (real_wbnb_out - real_wbnb_in) / 10**18  # 1.0 WBNB
        expected_real_profit_usd = round(expected_real_profit_token * expected_wbnb_usd_midprice, 6)

        fake_wbnb_in = 10 * 10**18
        fake_toky_out = 6_000 * 10**18
        fake_toky_in = fake_toky_out
        fake_wbnb_out = 11 * 10**18

        def addr_topic(addr: str) -> str:
            return "0x000000000000000000000000" + addr[2:]

        lines = [
            {
                "synthetic_test_fixture": True, "kind": "log", "blockNumber": 300,
                "address": anchor_pool, "topics": [topic_sync],
                "data": f"0x{real_usdt_reserve:064x}{real_wbnb_reserve:064x}",
                "transactionHash": "0xanchor_real", "logIndex": 1, "transactionIndex": 0,
            },
            {
                "synthetic_test_fixture": True, "kind": "log", "blockNumber": 300,
                "address": fake_anchor_pool, "topics": [topic_sync],
                "data": f"0x{fake_wbnb_reserve:064x}{fake_usdt_reserve:064x}",
                "transactionHash": "0xanchor_fake", "logIndex": 2, "transactionIndex": 1,
            },
            {
                "synthetic_test_fixture": True, "kind": "log", "blockNumber": 301,
                "address": pool_real_1,
                "topics": [topic_v2_swap, addr_topic(attacker_real), addr_topic(attacker_real)],
                "data": f"0x{real_wbnb_in:064x}{0:064x}{0:064x}{real_tokx_out:064x}",
                "transactionHash": "0xarb_real_wbnb", "logIndex": 1, "transactionIndex": 0,
            },
            {
                "synthetic_test_fixture": True, "kind": "log", "blockNumber": 301,
                "address": pool_real_2,
                "topics": [topic_v2_swap, addr_topic(attacker_real), addr_topic(attacker_real)],
                "data": f"0x{real_tokx_in:064x}{0:064x}{0:064x}{real_wbnb_out:064x}",
                "transactionHash": "0xarb_real_wbnb", "logIndex": 2, "transactionIndex": 0,
            },
            {
                "synthetic_test_fixture": True, "kind": "log", "blockNumber": 302,
                "address": pool_fake_1,
                "topics": [topic_v2_swap, addr_topic(attacker_fake), addr_topic(attacker_fake)],
                "data": f"0x{fake_wbnb_in:064x}{0:064x}{0:064x}{fake_toky_out:064x}",
                "transactionHash": "0xarb_fake_wbnb", "logIndex": 1, "transactionIndex": 0,
            },
            {
                "synthetic_test_fixture": True, "kind": "log", "blockNumber": 302,
                "address": pool_fake_2,
                "topics": [topic_v2_swap, addr_topic(attacker_fake), addr_topic(attacker_fake)],
                "data": f"0x{fake_toky_in:064x}{0:064x}{0:064x}{fake_wbnb_out:064x}",
                "transactionHash": "0xarb_fake_wbnb", "logIndex": 2, "transactionIndex": 0,
            },
        ]

        seg_file = self.test_dir / "segment_real_and_fake_wbnb.jsonl.gz.sealed"
        with gzip.open(seg_file, "wt", encoding="utf-8") as f:
            for item in lines:
                f.write(json.dumps(item) + "\n")

        report = analyze_forward_data(
            segment_files=[seg_file],
            pool_meta=pool_meta,
            min_blocks=1,
            quote_tokens_file=quote_config_path,
            manifest_data={
                "topic_set_sha256": R3_TOPIC_SET_SHA256,
                "subscription_groups": R3_SUBSCRIPTION_GROUPS,
            },
        )

        cyclic = report["incumbent_behavior"]["cyclic_arbitrage"]
        self.assertEqual(cyclic["candidate_count"], 2)

        events_by_tx = {e["tx_hash"]: e for e in cyclic["events"]}
        real_event = events_by_tx["0xarb_real_wbnb"]
        fake_event = events_by_tx["0xarb_fake_wbnb"]

        # The two candidates must key off genuinely different token addresses --
        # the imitation pool's token is never conflated with the real WBNB address.
        self.assertEqual(real_event["token"], real_wbnb)
        self.assertEqual(fake_event["token"], fake_wbnb)
        self.assertNotEqual(real_event["token"], fake_event["token"])

        # Real WBNB loop: priced via the REAL WBNB/USDT anchor midprice, and that
        # midprice is unaffected by the decoy anchor's wildly different reserves
        # (proving the imitation pool never entered the WBNB/USDT pairing pool).
        self.assertEqual(real_event["pricing_status"], "PRICED")
        self.assertAlmostEqual(real_event["profit_usd"], expected_real_profit_usd, places=6)
        self.assertAlmostEqual(real_event["profit_usd"], 600.0, places=6)

        # Imitation-WBNB loop: must stay UNPRICED for the config-address reason,
        # never silently priced off the real WBNB's anchor midprice by symbol match.
        self.assertEqual(fake_event["pricing_status"], "UNPRICED")
        self.assertEqual(fake_event["pricing_reason"], "TOKEN_NOT_IN_QUOTE_CONFIG")
        self.assertIsNone(fake_event["profit_usd"])

        dist = cyclic["profit_distribution_usd"]
        self.assertEqual(dist["status"], "PRICED")
        self.assertEqual(dist["priced_count"], 1)
        self.assertEqual(dist["unpriced_count"], 1)
        self.assertAlmostEqual(dist["total_profit_usd"], expected_real_profit_usd, places=4)
        self.assertAlmostEqual(dist["max_usd"], expected_real_profit_usd, places=4)
        self.assertAlmostEqual(dist["min_usd"], expected_real_profit_usd, places=4)

    def test_closed_loop_arbitrage_with_not_subscribed_events(self):
        """Tests compatibility between closed-loop arbitrage profit calculation and NOT_SUBSCRIBED semantics:
        1. In an R1 segment where PancakeV3_Swap is NOT_SUBSCRIBED, unclosed swaps are annotated with
           '事件未采集，闭环可能被截断' and counted in truncated_count.
        2. In an R3 segment where all swap events are effectively subscribed, closed-loop profit
           is accurately computed."""
        token_wbnb = "0xbb4cdb9cbd36b01bd1cbaebf2de08d9173bc095c"
        token_usdt = "0x55d398326f99059ff775485246999027b3197955"
        pool_wbnb_usdt_v2 = "0x1111000000000000000000000000000000000001"
        pool_wbnb_usdt_v3 = "0x2222000000000000000000000000000000000002"

        pool_meta = {
            pool_wbnb_usdt_v2: {
                "token0": token_wbnb,
                "token1": token_usdt,
                "token0_symbol": "WBNB",
                "token1_symbol": "USDT",
                "token0_decimals": 18,
                "token1_decimals": 18,
                "version": "V2",
                "fee": 2500,
            },
            pool_wbnb_usdt_v3: {
                "token0": token_wbnb,
                "token1": token_usdt,
                "token0_symbol": "WBNB",
                "token1_symbol": "USDT",
                "token0_decimals": 18,
                "token1_decimals": 18,
                "version": "V3",
                "fee": 500,
            },
        }

        quote_config_path = self.test_dir / "bsc_quote_tokens.toml"
        quote_config_path.write_text(
            f"""[quote_tokens.WBNB]
symbol = 'WBNB'
address = '{token_wbnb}'
decimals = 18
is_anchor_usd = false
price_source = 'WBNB_USDT_POOL_MIDPRICE'

[quote_tokens.USDT]
symbol = 'USDT'
address = '{token_usdt}'
decimals = 18
is_anchor_usd = true
price_usd = 1.0
"""
        )

        topic_v2_swap = get_event_topic("PancakeV2_Swap")
        topic_v3_swap = get_event_topic("UniswapV3_Swap")
        attacker_addr = "0xattacker00000000000000000000000000000000"

        from tools.bsc_forward_analyze import R3_TOPIC_SET_SHA256, R3_SUBSCRIPTION_GROUPS

        # Seg 1: R1 segment (PancakeV3_Swap is NOT_SUBSCRIBED)
        # Tx in Seg 1: single swap on V2 (unclosed swap in an incomplete subscription segment)
        seg1_lines = [
            {"record_type": "header", "number": 100, "hash": "0x100", "parentHash": "0x099"},
            {
                "synthetic_test_fixture": True,
                "kind": "log",
                "blockNumber": 100,
                "transactionHash": "0xincomplete_arb",
                "address": pool_wbnb_usdt_v2,
                "topics": [topic_v2_swap, "0x000000000000000000000000" + attacker_addr[2:], "0x0"],
                "data": f"0x{(10 * 10**18):064x}{0:064x}{0:064x}{(6000 * 10**18):064x}",
                "logIndex": 1,
                "transactionIndex": 0,
                "topic_set_sha256": R1_TOPIC_SET_SHA256,
            },
        ]
        seg1_file = self.test_dir / "segment_r1.jsonl.gz.sealed"
        with gzip.open(seg1_file, "wt", encoding="utf-8") as f:
            for item in seg1_lines:
                f.write(json.dumps(item) + "\n")

        # Seg 2: R3 segment (all swap events SUBSCRIBED)
        # Tx in Seg 2: complete 2-leg closed loop arb starting and ending in USDT
        sqrt_600 = int((600.0) ** 0.5 * (1 << 96))
        seg2_lines = [
            {"record_type": "header", "number": 200, "hash": "0x200", "parentHash": "0x199"},
            # Leg 1: V2 Swap USDT -> WBNB
            {
                "synthetic_test_fixture": True,
                "kind": "log",
                "blockNumber": 200,
                "transactionHash": "0xcomplete_arb",
                "address": pool_wbnb_usdt_v2,
                "topics": [topic_v2_swap, "0x000000000000000000000000" + attacker_addr[2:], "0x0"],
                "data": f"0x{0:064x}{(600 * 10**18):064x}{(105 * 10**16):064x}{0:064x}",  # 600 USDT in -> 1.05 WBNB out
                "logIndex": 1,
                "transactionIndex": 0,
                "topic_set_sha256": R3_TOPIC_SET_SHA256,
            },
            # Leg 2: V3 Swap WBNB -> USDT
            {
                "synthetic_test_fixture": True,
                "kind": "log",
                "blockNumber": 200,
                "transactionHash": "0xcomplete_arb",
                "address": pool_wbnb_usdt_v3,
                "topics": [topic_v3_swap, "0x000000000000000000000000" + attacker_addr[2:], "0x0"],
                "data": f"0x{(105 * 10**16):064x}{((1 << 256) - int(650 * 10**18)):064x}{sqrt_600:064x}{1000:064x}{0:064x}",  # 1.05 WBNB in -> 650 USDT out
                "logIndex": 2,
                "transactionIndex": 0,
                "topic_set_sha256": R3_TOPIC_SET_SHA256,
            },
        ]
        seg2_file = self.test_dir / "segment_r3.jsonl.gz.sealed"
        with gzip.open(seg2_file, "wt", encoding="utf-8") as f:
            for item in seg2_lines:
                f.write(json.dumps(item) + "\n")

        manifest = {
            "schema_version": "bsc-forward-manifest/1.0",
            "topic_set_sha256": R3_TOPIC_SET_SHA256,
            "subscription_groups": R3_SUBSCRIPTION_GROUPS,
            "sealed_segments": [
                {
                    "filename": seg1_file.name,
                    "topic_set_sha256": R1_TOPIC_SET_SHA256,
                    "subscribed_topics": R1_SUBSCRIBED_TOPICS,
                },
                {
                    "filename": seg2_file.name,
                    "topic_set_sha256": R3_TOPIC_SET_SHA256,
                    "subscription_groups": R3_SUBSCRIPTION_GROUPS,
                },
            ],
        }
        with open(self.test_dir / "manifest.json", "w", encoding="utf-8") as f:
            json.dump(manifest, f)

        report = analyze_forward_data(
            segment_files=[seg1_file, seg2_file],
            pool_meta=pool_meta,
            min_blocks=1,
            data_dir=self.test_dir,
            quote_tokens_file=quote_config_path,
        )

        cyclic = report["incumbent_behavior"]["cyclic_arbitrage"]
        # 1. The complete closed-loop arb in R3 must be counted and priced
        self.assertEqual(cyclic["candidate_count"], 1)
        self.assertEqual(cyclic["gas_accounting"], "GROSS_BEFORE_GAS")
        self.assertAlmostEqual(cyclic["profit_distribution_token"]["USDT"]["total_profit"], 50.0, places=2)

        # 2. In R1 segment, missing swap events / potential truncation must be annotated and counted
        self.assertGreater(cyclic["truncated_count"], 0)
        self.assertEqual(cyclic["truncated_note"], "事件未采集，闭环可能被截断")
        self.assertIn("subscription_compatibility", cyclic)
        self.assertFalse(cyclic["subscription_compatibility"]["all_swap_events_subscribed"])
        self.assertIn("PancakeV3_Swap", cyclic["subscription_compatibility"]["missing_swap_events"])

    def test_r5_source_annotation_http_whitelist(self):
        """
        R5 (research13 hybrid WS+HTTP capture) regression: verifies the analyzer
        annotates each event's data source (source="ws" vs source="http_whitelist")
        in coverage.event_sources, per_event_subscription_windows, and that windows
        carry the source through to the individual window entries.
        """
        seg_path = self.test_dir / "segment_r5_source.jsonl.gz"
        topic_v2_swap = get_event_topic("PancakeV2_Swap")
        topic_v3_swap = get_event_topic("PancakeV3_Swap")

        with gzip.open(seg_path, "wt", encoding="utf-8") as f:
            f.write(json.dumps({"record_type": "header", "number": 500, "hash": "0x500"}) + "\n")
            # WS record
            f.write(json.dumps({
                "record_type": "log",
                "source": "ws",
                "blockNumber": 500,
                "address": "0xpool_v2",
                "topics": [topic_v2_swap],
                "data": "0x",
            }) + "\n")
            # HTTP whitelist record
            f.write(json.dumps({
                "record_type": "log",
                "source": "http_whitelist",
                "blockNumber": 500,
                "address": "0xpool_v3",
                "topics": [topic_v3_swap],
                "data": "0x",
            }) + "\n")
            f.write(json.dumps({"record_type": "header", "number": 501, "hash": "0x501"}) + "\n")

        manifest = {
            "schema_version": "bsc-forward-manifest/1.0",
            "event_classification": {
                "ws_events": ["PancakeV2_Swap", "PancakeV2_Sync", "UniswapV3_Swap"],
                "http_events": ["PancakeV3_Swap", "PancakeV4_Swap", "PancakeInfinity_CL_Swap", "Venus_LiquidateBorrow"],
            },
            "sealed_segments": [
                {
                    "filename": seg_path.name,
                    "event_sources": {
                        "PancakeV2_Swap": "ws",
                        "PancakeV3_Swap": "http_whitelist",
                    },
                }
            ],
        }
        with open(self.test_dir / "manifest.json", "w", encoding="utf-8") as f:
            json.dump(manifest, f)

        report = analyze_forward_data(
            segment_files=[seg_path],
            pool_meta={},
            min_blocks=1,
            data_dir=self.test_dir,
        )

        cov = report["coverage"]
        self.assertIn("event_sources", cov)
        self.assertEqual(cov["event_sources"]["PancakeV2_Swap"], "ws")
        self.assertEqual(cov["event_sources"]["PancakeV3_Swap"], "http_whitelist")
        self.assertEqual(cov["event_sources"]["PancakeV4_Swap"], "http_whitelist")

        windows = cov["per_event_subscription_windows"]
        self.assertEqual(windows["PancakeV3_Swap"]["source"], "http_whitelist")
        self.assertEqual(windows["PancakeV2_Swap"]["source"], "ws")
        self.assertEqual(windows["PancakeV3_Swap"]["windows"][0]["source"], "http_whitelist")

    # 16. Chunked vs non-chunked equality test with dislocation episode spanning chunk boundary
    def test_chunked_vs_non_chunked_equality_spanning_boundary(self):
        """Proves streaming chunked processing produces identical numeric output and schema
        to non-chunked processing on a synthetic multi-segment fixture, including a midprice
        dislocation episode spanning across chunk boundaries."""
        pool_v2 = "0x1111000000000000000000000000000000000001"
        pool_v3 = "0x2222000000000000000000000000000000000002"
        wbnb = "0xbb4cdb9cbd36b01bd1cbaebf2de08d9173bc095c"
        usdt = "0x55d398326f99059ff775485246999027b3197955"
        meta = {
            pool_v2: {
                "token0": wbnb, "token1": usdt,
                "token0_symbol": "WBNB", "token1_symbol": "USDT",
                "token0_decimals": 18, "token1_decimals": 18, "version": "V2",
            },
            pool_v3: {
                "token0": wbnb, "token1": usdt,
                "token0_symbol": "WBNB", "token1_symbol": "USDT",
                "token0_decimals": 18, "token1_decimals": 18, "version": "V3",
            },
        }

        topic_v2_sync = get_event_topic("PancakeV2_Sync")
        topic_v3_swap = get_event_topic("UniswapV3_Swap")

        # Encode sync logs: reserve0 (wbnb), reserve1 (usdt)
        # Baseline price: 600 USDT / WBNB. (reserve0=100e18, reserve1=60000e18)
        def _sync_data(r0: int, r1: int) -> str:
            return f"0x{r0:064x}{r1:064x}"

        # V3 swap data: amount0, amount1, sqrtPriceX96, liquidity, tick
        def _v3_swap_data(sqrt_p: int) -> str:
            return f"0x{0:064x}{0:064x}{sqrt_p:064x}{1000:064x}{0:064x}"

        sqrt_600 = int((600.0 ** 0.5) * (1 << 96))
        sqrt_700 = int((700.0 ** 0.5) * (1 << 96))  # dislocation > 50 bps

        # Seg 1: blocks 100-110. Episode STARTS at block 105 (V2 price 600, V3 jumps to 700 -> >1500 bps dislocation)
        seg1_lines = [
            {"record_type": "header", "number": 100, "hash": "0x100", "parentHash": "0x99", "timestamp": "0x65000000"},
            {"record_type": "log", "blockNumber": 100, "transactionHash": "0xtx1", "transactionIndex": 0, "logIndex": 0,
             "address": pool_v2, "topics": [topic_v2_sync], "data": _sync_data(100 * 10**18, 60000 * 10**18)},
            {"record_type": "log", "blockNumber": 100, "transactionHash": "0xtx1", "transactionIndex": 0, "logIndex": 1,
             "address": pool_v3, "topics": [topic_v3_swap, "0x" + "00"*12 + "11"*20, "0x" + "00"*12 + "22"*20],
             "data": _v3_swap_data(sqrt_600)},
            {"record_type": "header", "number": 105, "hash": "0x105", "parentHash": "0x104", "timestamp": "0x6500000f"},
            {"record_type": "log", "blockNumber": 105, "transactionHash": "0xtx2", "transactionIndex": 0, "logIndex": 0,
             "address": pool_v3, "topics": [topic_v3_swap, "0x" + "00"*12 + "11"*20, "0x" + "00"*12 + "22"*20],
             "data": _v3_swap_data(sqrt_700)},
            {"record_type": "header", "number": 110, "hash": "0x110", "parentHash": "0x109", "timestamp": "0x6500001e"},
        ]

        # Seg 2: blocks 111-120. Episode CONTINUES and reaches peak at block 115 (V3 jumps to 750 -> >2200 bps)
        sqrt_750 = int((750.0 ** 0.5) * (1 << 96))
        seg2_lines = [
            {"record_type": "header", "number": 111, "hash": "0x111", "parentHash": "0x110", "timestamp": "0x65000021"},
            {"record_type": "header", "number": 115, "hash": "0x115", "parentHash": "0x114", "timestamp": "0x65000030"},
            {"record_type": "log", "blockNumber": 115, "transactionHash": "0xtx3", "transactionIndex": 0, "logIndex": 0,
             "address": pool_v3, "topics": [topic_v3_swap, "0x" + "00"*12 + "11"*20, "0x" + "00"*12 + "22"*20],
             "data": _v3_swap_data(sqrt_750)},
            {"record_type": "header", "number": 120, "hash": "0x120", "parentHash": "0x119", "timestamp": "0x6500003f"},
        ]

        # Seg 3: blocks 121-130. Episode RESOLVES at block 125 (V3 returns to 600 -> dislocation < 50 bps)
        seg3_lines = [
            {"record_type": "header", "number": 121, "hash": "0x121", "parentHash": "0x120", "timestamp": "0x65000042"},
            {"record_type": "header", "number": 125, "hash": "0x125", "parentHash": "0x124", "timestamp": "0x65000051"},
            {"record_type": "log", "blockNumber": 125, "transactionHash": "0xtx4", "transactionIndex": 0, "logIndex": 0,
             "address": pool_v3, "topics": [topic_v3_swap, "0x" + "00"*12 + "11"*20, "0x" + "00"*12 + "22"*20],
             "data": _v3_swap_data(sqrt_600)},
            {"record_type": "header", "number": 130, "hash": "0x130", "parentHash": "0x129", "timestamp": "0x65000060"},
        ]

        seg1 = self._write_segment("seg_eq_1.jsonl.gz.sealed", seg1_lines)
        seg2 = self._write_segment("seg_eq_2.jsonl.gz.sealed", seg2_lines)
        seg3 = self._write_segment("seg_eq_3.jsonl.gz.sealed", seg3_lines)
        seg_files = [seg1, seg2, seg3]

        report_chunked = analyze_forward_data(
            segment_files=seg_files,
            pool_meta=meta,
            min_blocks=1,
            data_dir=self.test_dir,
            quote_tokens_file=None,
            chunk_size=1,
        )

        report_unchunked = analyze_forward_data(
            segment_files=seg_files,
            pool_meta=meta,
            min_blocks=1,
            data_dir=self.test_dir,
            quote_tokens_file=None,
            chunk_size=10,
        )

        # 1. Episode was correctly reconstructed across the 3 chunks
        self.assertEqual(report_chunked["midprice_dislocation"]["total_episodes_observed"], 1)
        self.assertEqual(report_unchunked["midprice_dislocation"]["total_episodes_observed"], 1)

        # 2. Episode metrics are identical
        self.assertEqual(
            report_chunked["midprice_dislocation"]["duration_blocks_distribution"],
            report_unchunked["midprice_dislocation"]["duration_blocks_distribution"],
        )
        self.assertEqual(
            report_chunked["midprice_dislocation"]["peak_bps_distribution"],
            report_unchunked["midprice_dislocation"]["peak_bps_distribution"],
        )

        # 3. Coverage metrics are identical
        self.assertEqual(report_chunked["coverage"]["block_span"], report_unchunked["coverage"]["block_span"])
        self.assertEqual(report_chunked["coverage"]["headers_count"], report_unchunked["coverage"]["headers_count"])
        self.assertEqual(report_chunked["coverage"]["total_logs"], report_unchunked["coverage"]["total_logs"])
        self.assertEqual(
            report_chunked["coverage"]["logs_per_block_distribution"],
            report_unchunked["coverage"]["logs_per_block_distribution"],
        )

        # 4. Summary statement is identical
        self.assertEqual(report_chunked["summary_statement"], report_unchunked["summary_statement"])
        self.assertEqual(report_chunked["overall_status"], report_unchunked["overall_status"])

    # 17. Bug fix verification: summary_statement renders sub-statuses separately
    def test_summary_statement_bug_fix_independent_sub_statuses(self):
        """When overall DEGENERATE is caused by sample size (block_span < min_blocks) while
        coverage PASSes (ratio >= 0.95), the summary_statement must separately render
        sample_status=DEGENERATE and coverage_status=PASS, without printing a self-contradictory
        'coverage_ratio=1.0000 < target=0.9500'."""
        status_data = {
            "status": "PASS",
            "coverage_ratio": 1.0,
            "missing_blocks_count": 0,
        }
        status_file = self.test_dir / "capture_status.json"
        with open(status_file, "w", encoding="utf-8") as f:
            json.dump(status_data, f)

        seg_file = self.test_dir / "seg_status_test.jsonl.gz.sealed"
        with gzip.open(seg_file, "wt", encoding="utf-8") as f:
            f.write(json.dumps({"record_type": "header", "number": 100, "hash": "0x100", "timestamp": "0x65000000"}) + "\n")
            f.write(json.dumps({"record_type": "header", "number": 110, "hash": "0x110", "timestamp": "0x6500001e"}) + "\n")

        report = analyze_forward_data(
            segment_files=[seg_file],
            pool_meta={},
            min_blocks=1000,  # block_span=11 < min_blocks=1000 -> sample_status=DEGENERATE
            capture_status=status_data,
            data_dir=self.test_dir,
        )

        self.assertEqual(report["overall_status"], "DEGENERATE")
        summary = report["summary_statement"]
        self.assertIn("sample_status=DEGENERATE", summary)
        self.assertIn("coverage_status=PASS", summary)
        self.assertIn("capture coverage_ratio=1.0000 >= target=0.9500", summary)
        self.assertNotIn("coverage_ratio=1.0000 < target=0.9500", summary)
        self.assertNotIn("coverage_status=DEGENERATE", summary)

    # 18. Guard option: max_rss_mb cleanly aborts with partial results
    def test_max_rss_mb_abort_cleanly(self):
        """When max_rss_mb is set to a low threshold, processing terminates cleanly
        with partial_results=True, partial_results_marker=True, and DEGENERATE status."""
        seg1 = self._write_segment("seg_rss_1.jsonl.gz.sealed", [
            {"record_type": "header", "number": 100, "hash": "0x100", "timestamp": "0x65000000"},
            {"record_type": "header", "number": 105, "hash": "0x105", "timestamp": "0x6500000f"},
        ])
        seg2 = self._write_segment("seg_rss_2.jsonl.gz.sealed", [
            {"record_type": "header", "number": 106, "hash": "0x106", "timestamp": "0x65000012"},
            {"record_type": "header", "number": 110, "hash": "0x110", "timestamp": "0x6500001e"},
        ])

        report = analyze_forward_data(
            segment_files=[seg1, seg2],
            pool_meta={},
            min_blocks=1,
            data_dir=self.test_dir,
            chunk_size=1,
            max_rss_mb=0.001,  # 1 KB limit -> guaranteed abort after chunk 1
        )

        self.assertTrue(report.get("partial_results"))
        self.assertTrue(report.get("partial_results_marker"))
        self.assertIn("exceeded --max-rss-mb", report.get("aborted_reason", ""))
        self.assertEqual(report["overall_status"], "DEGENERATE")
        self.assertIn("ABORTED_MAX_RSS", report["summary_statement"])

    # 19. CLI help text notes bsc_pool_meta_v2.json
    def test_pool_meta_help_note(self):
        """Verifies CLI help text informs the user about bsc_pool_meta_v2.json (8860 vs 3158 pools)."""
        import subprocess
        res = subprocess.run(
            [sys.executable, str(ROOT / "tools" / "bsc_forward_analyze.py"), "--help"],
            capture_output=True, text=True, check=True,
        )
        self.assertIn("bsc_pool_meta_v2.json", res.stdout)
        self.assertIn("8860", res.stdout)
        self.assertIn("3158", res.stdout)

    # 20. rev73 review fix regression: cyclic-arb tx whose 2 legs are split across a
    # chunk boundary must be merged by the (now-functional) carryover_blocks margin
    # and counted exactly once, matching a whole-window (single-chunk) run.
    def test_cyclic_tx_split_across_chunk_boundary_matches_whole_window(self):
        """Before this fix, analyze_forward_data()'s carryover_blocks default was
        hardcoded to 0 (never exposed on the CLI), making the carryover-merge a
        permanent no-op: chunk_max_block - 0 == chunk_max_block, so every tx in a
        chunk always looked 'settleable now'. A 2-leg cyclic-arb tx whose legs land
        in different segment files (a real, measured phenomenon on this dataset --
        see bsc_realized_arb.py's Pass 0 docstring) would settle each leg alone as a
        non-cyclic single-leg tx in whichever chunk it appeared, instead of once as
        a real closed loop. This proves the chunked path now matches whole-window."""
        wbnb = "0xbb4cdb9cbd36b01bd1cbaebf2de08d9173bc095c"
        tokx = "0xcccc000000000000000000000000000000cccc"
        pool_a = "0xaaaa000000000000000000000000000000aaaa"
        pool_b = "0xbbbb000000000000000000000000000000bbbb"
        meta = {
            pool_a: {"token0": wbnb, "token1": tokx, "token0_decimals": 18, "token1_decimals": 18, "version": "V2"},
            pool_b: {"token0": wbnb, "token1": tokx, "token0_decimals": 18, "token1_decimals": 18, "version": "V2"},
        }
        topic_v2_swap = get_event_topic("PancakeV2_Swap")

        def addr_topic(addr: str) -> str:
            return "0x000000000000000000000000" + addr[2:]

        actor = "0x9999000000000000000000000000000000009999"
        wbnb_in = 10 * 10**18
        tokx_out = 6000 * 10**18
        tokx_in = tokx_out
        wbnb_out = int(10.5 * 10**18)

        # Leg 1 (pool_a, block 100) lands in segment/chunk 0.
        seg0 = self._write_segment("seg_cx_0.jsonl.gz.sealed", [
            {"record_type": "header", "number": 100, "hash": "0x100", "timestamp": "0x65000000"},
            {"record_type": "log", "blockNumber": 100, "transactionHash": "0xcyclearb",
             "transactionIndex": 0, "logIndex": 0, "address": pool_a,
             "topics": [topic_v2_swap, addr_topic(actor), addr_topic(actor)],
             "data": f"0x{wbnb_in:064x}{0:064x}{0:064x}{tokx_out:064x}"},
        ])
        # Leg 2 (pool_b, SAME block 100 -- same tx -- but a late-arriving/HTTP-polled
        # venue) lands in segment/chunk 1, a separate segment file/chunk from leg 1.
        seg1 = self._write_segment("seg_cx_1.jsonl.gz.sealed", [
            {"record_type": "log", "blockNumber": 100, "transactionHash": "0xcyclearb",
             "transactionIndex": 0, "logIndex": 1, "address": pool_b,
             "topics": [topic_v2_swap, addr_topic(actor), addr_topic(actor)],
             "data": f"0x{0:064x}{tokx_in:064x}{wbnb_out:064x}{0:064x}"},
        ])
        # A much later filler block/chunk so chunk 1 is not the last chunk (forces
        # the settle_threshold branch, not the unconditional last-chunk flush).
        seg2 = self._write_segment("seg_cx_2.jsonl.gz.sealed", [
            {"record_type": "header", "number": 5000, "hash": "0x5000", "timestamp": "0x65001000"},
        ])
        seg_files = [seg0, seg1, seg2]

        report_chunked = analyze_forward_data(
            segment_files=seg_files, pool_meta=meta, min_blocks=1,
            data_dir=self.test_dir, quote_tokens_file=None, chunk_size=1,
        )
        report_whole = analyze_forward_data(
            segment_files=seg_files, pool_meta=meta, min_blocks=1,
            data_dir=self.test_dir, quote_tokens_file=None, chunk_size=10,
        )

        self.assertEqual(report_chunked["coverage"]["cross_chunk_split_tx_count"], 0)
        self.assertEqual(
            report_chunked["incumbent_behavior"]["cyclic_arbitrage"],
            report_whole["incumbent_behavior"]["cyclic_arbitrage"],
        )
        self.assertEqual(report_chunked["incumbent_behavior"]["cyclic_arbitrage"]["candidate_count"], 1)

    # 21. rev73 review fix regression: a tx_hash settled more than once across
    # non-adjacent chunks (a residual beyond the carryover_blocks margin) must be
    # excluded entirely, never double-counted or kept under a partial-leg verdict.
    def test_residual_cross_chunk_split_tx_excluded(self):
        wbnb = "0xbb4cdb9cbd36b01bd1cbaebf2de08d9173bc095c"
        tokx = "0xcccc000000000000000000000000000000cccc"
        pool_a = "0xaaaa000000000000000000000000000000aaaa"
        meta = {pool_a: {"token0": wbnb, "token1": tokx, "token0_decimals": 18, "token1_decimals": 18, "version": "V2"}}
        topic_v2_swap = get_event_topic("PancakeV2_Swap")

        def addr_topic(addr: str) -> str:
            return "0x000000000000000000000000" + addr[2:]

        actor = "0x9999000000000000000000000000000000009999"
        wbnb_in = 10 * 10**18
        tokx_out = 6000 * 10**18

        # Chunk 0: leg 1 of "0xresid" at block 100.
        seg0 = self._write_segment("seg_res_0.jsonl.gz.sealed", [
            {"record_type": "header", "number": 100, "hash": "0x100", "timestamp": "0x65000000"},
            {"record_type": "log", "blockNumber": 100, "transactionHash": "0xresid",
             "transactionIndex": 0, "logIndex": 0, "address": pool_a,
             "topics": [topic_v2_swap, addr_topic(actor), addr_topic(actor)],
             "data": f"0x{wbnb_in:064x}{0:064x}{0:064x}{tokx_out:064x}"},
        ])
        # Chunk 1: a header far enough past block 100 + carryover_blocks (500) that
        # the carried-over "0xresid" leg 1 settles here alone (single-leg, non-cyclic)
        # instead of waiting further -- this is the "settled once already" state.
        seg1 = self._write_segment("seg_res_1.jsonl.gz.sealed", [
            {"record_type": "header", "number": 700, "hash": "0x700", "timestamp": "0x65000100"},
        ])
        # Chunk 2 (last chunk): a second, late-arriving log for the SAME tx_hash
        # "0xresid" -- e.g. an HTTP-polled venue leg landing hours after the tx was
        # already settled in chunk 1. Without the fix this silently adds a SECOND,
        # separately-counted candidate for the same real transaction.
        seg2 = self._write_segment("seg_res_2.jsonl.gz.sealed", [
            {"record_type": "log", "blockNumber": 5000, "transactionHash": "0xresid",
             "transactionIndex": 0, "logIndex": 1, "address": pool_a,
             "topics": [topic_v2_swap, addr_topic(actor), addr_topic(actor)],
             "data": f"0x{0:064x}{tokx_out:064x}{wbnb_in:064x}{0:064x}"},
        ])

        report = analyze_forward_data(
            segment_files=[seg0, seg1, seg2], pool_meta=meta, min_blocks=1,
            data_dir=self.test_dir, quote_tokens_file=None, chunk_size=1, carryover_blocks=500,
        )

        self.assertEqual(report["coverage"]["cross_chunk_split_tx_count"], 1)
        for ev in report["incumbent_behavior"]["cyclic_arbitrage"]["events"]:
            self.assertNotEqual(ev.get("tx_hash"), "0xresid")


if __name__ == "__main__":
    unittest.main()

