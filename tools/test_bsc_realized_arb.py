#!/usr/bin/env python3
"""
Zero-network unit tests for tools/bsc_realized_arb.py (R14-BSCREAL).

Covers:
1. Closed-loop reconstruction across mixed V2/V3 legs, USD pricing via
   in-window WBNB/USDT trade execution price (not Sync reserves), venue-combo
   breakdown, and top-10 initiator approximation.
2. PATH_INCOMPLETE classification: V4/Infinity CL (unresolvable pool_id),
   missing V2/V3 pool metadata, and chain-discontinuity (legs individually
   resolved but do not chain token_out -> token_in).
3. Ordinary (non-cyclic) multi-hop swaps and single swaps are excluded from
   both closed-loop and path-incomplete counts.
4. Sandwich-candidate detection (same block/pool, front/back same address,
   opposite direction, three distinct tx hashes).
5. Truncated/corrupted sealed segment: partial recovery of lines read before
   the gzip stream error, mirroring a real truncated segment found in
   data/bsc_forward/segments/segment_20260924_18_seq0002.jsonl.gz.sealed.
6. DEGENERATE gating on covered_hours and closed_loop_count thresholds,
   evaluated independently via the function's own threshold parameters.
7. One real-data regression test against a byte-exact excerpt of a sealed
   capture segment (tools/fixtures/bscreal/, see PROVENANCE.md there).
"""

import gzip
import json
import struct
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools.bsc_event_topics import get_event_topic  # noqa: E402
from tools.bsc_realized_arb import build_leg, compute_realized_arb  # noqa: E402

FIXTURE_DIR = ROOT / "tools" / "fixtures" / "bscreal"


def _header_line(block_number: int, timestamp: int) -> dict:
    return {
        "record_type": "header",
        "number": hex(block_number),
        "timestamp": hex(timestamp),
        "parentHash": "0x" + "00" * 32,
    }


class TestBscRealizedArb(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.test_dir = Path(self.temp_dir.name)
        self.token_wbnb = "0xbb4cdb9cbd36b01bd1cbaebf2de08d9173bc095c"
        self.token_usdt = "0x55d398326f99059ff775485246999027b3197955"
        self.token_cake = "0x0e09fabb73bd3ade0a17ecc321fd13a19e81ce82"
        self.quote_config_path = self.test_dir / "bsc_quote_tokens.toml"
        self.quote_config_path.write_text(
            f"""
[quote_tokens.WBNB]
symbol = "WBNB"
address = "{self.token_wbnb}"
decimals = 18
is_anchor_usd = false
price_source = "WBNB_USDT_POOL_TRADE_PRICE"

[quote_tokens.USDT]
symbol = "USDT"
address = "{self.token_usdt}"
decimals = 18
is_anchor_usd = true
price_usd = 1.0
""",
            encoding="utf-8",
        )

    def tearDown(self):
        self.temp_dir.cleanup()

    def _write_segment(self, name: str, lines: list) -> Path:
        seg_file = self.test_dir / name
        with gzip.open(seg_file, "wt", encoding="utf-8") as f:
            for item in lines:
                f.write(json.dumps(item) + "\n")
        return seg_file

    # ------------------------------------------------------------------
    def test_closed_loop_pricing_venue_breakdown_and_initiator(self):
        pool_wbnb_usdt_v2 = "0x1111000000000000000000000000000000000001"
        pool_wbnb_usdt_v3 = "0x2222000000000000000000000000000000000002"
        pool_meta = {
            pool_wbnb_usdt_v2: {
                "token0": self.token_wbnb, "token1": self.token_usdt,
                "token0_symbol": "WBNB", "token1_symbol": "USDT",
                "token0_decimals": 18, "token1_decimals": 18, "version": "V2",
            },
            pool_wbnb_usdt_v3: {
                "token0": self.token_wbnb, "token1": self.token_usdt,
                "token0_symbol": "WBNB", "token1_symbol": "USDT",
                "token0_decimals": 18, "token1_decimals": 18, "version": "V3",
            },
        }
        topic_v2_swap = get_event_topic("PancakeV2_Swap")
        topic_v3_swap = get_event_topic("UniswapV3_Swap")
        attacker = "0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
        other_trader = "0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"

        lines = [
            _header_line(100, 1_800_000_000),
            _header_line(101, 1_800_014_400),  # +4h -> covered_hours >= 3
            # Price-setting reference trade: someone else sells 1 WBNB for 600 USDT on the V2 pool.
            {
                "record_type": "log", "blockNumber": 100,
                "address": pool_wbnb_usdt_v2,
                "topics": [topic_v2_swap, "0x000000000000000000000000" + other_trader[2:], "0x0"],
                "data": f"0x{(1 * 10**18):064x}{0:064x}{0:064x}{(600 * 10**18):064x}",
                "transactionHash": "0xrefswap", "logIndex": 1, "transactionIndex": 0,
            },
            # Arb tx: leg1 V2 pay 10 WBNB get 6100 USDT; leg2 V3 pay 6100 USDT get 10.5 WBNB.
            {
                "record_type": "log", "blockNumber": 101,
                "address": pool_wbnb_usdt_v2,
                "topics": [topic_v2_swap, "0x000000000000000000000000" + attacker[2:], "0x0"],
                "data": f"0x{(10 * 10**18):064x}{0:064x}{0:064x}{(6100 * 10**18):064x}",
                "transactionHash": "0xarb1", "logIndex": 2, "transactionIndex": 1,
            },
            {
                "record_type": "log", "blockNumber": 101,
                "address": pool_wbnb_usdt_v3,
                "topics": [topic_v3_swap, "0x000000000000000000000000" + attacker[2:], "0x0"],
                "data": f"0x{((1 << 256) - int(10.5 * 10**18)):064x}{int(6100 * 10**18):064x}{0:064x}{0:064x}{0:064x}",
                "transactionHash": "0xarb1", "logIndex": 3, "transactionIndex": 1,
            },
        ]
        seg_file = self._write_segment("seg_closed_loop.jsonl.gz.sealed", lines)

        report = compute_realized_arb(
            segment_files=[seg_file], pool_meta=pool_meta,
            quote_tokens_file=self.quote_config_path, http_whitelist_file=None,
        )

        self.assertEqual(report["overall_status"], "DEGENERATE")  # n=1 < 30
        self.assertIn("closed_loop_count=1 < min_closed_loops=30", " ".join(report["degenerate_reasons"]))

        cl = report["closed_loop_arbitrage"]
        self.assertEqual(cl["candidate_count"], 1)
        self.assertEqual(cl["gas_accounting"], "GROSS_BEFORE_GAS")
        ev = cl["events_sample"][0]
        self.assertEqual(ev["venue_path"], "V2->UniV3")
        self.assertAlmostEqual(ev["profit_token"], 0.5, places=4)
        self.assertEqual(ev["initiator_approx"], attacker)

        dist = cl["profit_distribution_usd"]
        self.assertEqual(dist["status"], "PRICED")
        # 0.5 WBNB * 600 USDT/WBNB (from the reference trade's execution price) = 300 USD
        self.assertAlmostEqual(dist["total_profit_usd"], 300.0, places=2)

        wbnb_pricing = report["wbnb_usd_pricing"]
        self.assertEqual(wbnb_pricing["status"], "PRICED")
        self.assertEqual(wbnb_pricing["source_pool"], pool_wbnb_usdt_v2)
        self.assertAlmostEqual(wbnb_pricing["median_price_usd"], 600.0, places=2)

        top10 = cl["top_10_initiators_approx"]
        self.assertEqual(top10[0]["address_approx"], attacker)
        self.assertEqual(top10[0]["count"], 1)

        combo = cl["venue_combo_breakdown"]
        self.assertEqual(combo[0]["venue_path"], "V2->UniV3")
        self.assertEqual(combo[0]["count"], 1)

    # ------------------------------------------------------------------
    def test_path_incomplete_v4_and_infinity_unresolved(self):
        pool_meta = {}  # pool_meta.json has zero V4/Infinity entries in production too
        topic_v4 = get_event_topic("PancakeV4_Swap")
        topic_infinity = get_event_topic("PancakeInfinity_CL_Swap")
        singleton_v4 = "0x28e2ea090877bf75740558f6bfb36a5ffee9e9df"
        singleton_infinity = "0xa0ffb9c1ce1fe56963b0321b32e7a0302114058b"
        sender = "0xcccccccccccccccccccccccccccccccccccccccc"

        lines = [
            _header_line(200, 1_800_000_000),
            {
                "record_type": "log", "blockNumber": 200, "address": singleton_v4,
                "topics": [topic_v4, "0x" + "11" * 32, "0x000000000000000000000000" + sender[2:]],
                "data": f"0x{(10 * 10**18):064x}{((1 << 256) - int(5 * 10**18)):064x}{0:064x}{0:064x}{0:064x}{0:064x}",
                "transactionHash": "0xv4tx", "logIndex": 1, "transactionIndex": 0,
            },
            {
                "record_type": "log", "blockNumber": 200, "address": singleton_infinity,
                "topics": [topic_infinity, "0x" + "22" * 32, "0x000000000000000000000000" + sender[2:]],
                "data": f"0x{(10 * 10**18):064x}{((1 << 256) - int(5 * 10**18)):064x}{0:064x}{0:064x}{0:064x}{0:064x}{0:064x}",
                "transactionHash": "0xinftx", "logIndex": 1, "transactionIndex": 1,
            },
        ]
        seg_file = self._write_segment("seg_v4_infinity.jsonl.gz.sealed", lines)
        report = compute_realized_arb(segment_files=[seg_file], pool_meta=pool_meta, quote_tokens_file=None, http_whitelist_file=None)

        self.assertEqual(report["closed_loop_arbitrage"]["candidate_count"], 0)
        pi = report["path_incomplete"]
        self.assertEqual(pi["count"], 2)
        self.assertEqual(pi["reason_breakdown"].get("V4_OR_INFINITY_POOL_ID_UNRESOLVED"), 2)

    # ------------------------------------------------------------------
    def test_v4_and_infinity_legs_resolve_via_pool_id_keyed_metadata(self):
        """R14-BSCMETA2: once pool_meta has a pool_id-keyed (32-byte hex key)
        entry -- as produced by tools/bsc_pool_meta_v2_fetch.py's on-chain
        PoolKey probe -- a V4/Infinity leg must resolve using it instead of
        unconditionally falling into V4_OR_INFINITY_POOL_ID_UNRESOLVED."""
        token_x = "0x" + "11" * 20
        token_y = "0x" + "22" * 20
        pool_id_1 = "0x" + "aa" * 32
        pool_id_2 = "0x" + "bb" * 32
        pool_meta = {
            pool_id_1: {"pool_id": pool_id_1, "version": "V4", "token0": token_x, "token1": token_y, "pool_status": "OK"},
            pool_id_2: {"pool_id": pool_id_2, "version": "Infinity_CL", "token0": token_y, "token1": token_x, "pool_status": "OK"},
        }
        topic_v4 = get_event_topic("PancakeV4_Swap")
        topic_infinity = get_event_topic("PancakeInfinity_CL_Swap")
        singleton_v4 = "0x28e2ea090877bf75740558f6bfb36a5ffee9e9df"
        singleton_infinity = "0xa0ffb9c1ce1fe56963b0321b32e7a0302114058b"
        sender = "0xeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee"

        # R15-BSCSTRICT round 3: V4/Infinity amount0/amount1 are TRADER-perspective
        # (positive = trader RECEIVES that token) -- see build_leg's
        # POOL_ID_KEYED_VENUE_EVENTS branch. Leg1: trader pays 10 X (token0 of
        # pool_id_1) so amount0 is NEGATIVE; receives 4 Y (token1) so amount1 is
        # POSITIVE. Leg2 (pool_id_2, token0=Y/token1=X): trader pays ~4 Y (matches
        # leg1's 4 Y output within the amount-continuity tolerance) so amount0 is
        # NEGATIVE; receives 10.5 X so amount1 is POSITIVE -- closes the loop back
        # to X with a 0.5 X profit.
        amt0_leg1_neg = (1 << 256) - int(10 * 10**18)
        amt1_leg1 = 4 * 10**18
        amt0_leg2_neg = (1 << 256) - int(4 * 10**18)
        amt1_leg2 = int(10.5 * 10**18)

        lines = [
            _header_line(400, 1_800_000_000),
            {
                "record_type": "log", "blockNumber": 400, "address": singleton_v4,
                "topics": [topic_v4, pool_id_1, "0x000000000000000000000000" + sender[2:]],
                "data": f"0x{amt0_leg1_neg:064x}{amt1_leg1:064x}{0:064x}{0:064x}{0:064x}{0:064x}",
                "transactionHash": "0xv4infclosed", "logIndex": 1, "transactionIndex": 0,
            },
            {
                "record_type": "log", "blockNumber": 400, "address": singleton_infinity,
                "topics": [topic_infinity, pool_id_2, "0x000000000000000000000000" + sender[2:]],
                "data": f"0x{amt0_leg2_neg:064x}{amt1_leg2:064x}{0:064x}{0:064x}{0:064x}{0:064x}{0:064x}",
                "transactionHash": "0xv4infclosed", "logIndex": 2, "transactionIndex": 0,
            },
        ]
        seg_file = self._write_segment("seg_v4_infinity_resolved.jsonl.gz.sealed", lines)
        report = compute_realized_arb(segment_files=[seg_file], pool_meta=pool_meta, quote_tokens_file=None, http_whitelist_file=None)

        pi = report["path_incomplete"]
        self.assertEqual(pi["reason_breakdown"].get("V4_OR_INFINITY_POOL_ID_UNRESOLVED", 0), 0)
        self.assertEqual(report["closed_loop_arbitrage"]["candidate_count"], 1)
        note = report["limitations"]["v4_infinity_cl_coverage_note"]
        self.assertIn("2 pool_id->token0/token1", note)
        self.assertNotIn("zero pool_id", note.lower())

    # ------------------------------------------------------------------
    def test_path_incomplete_missing_pool_metadata(self):
        known_pool = "0x16b9a82891338f9ba80e2d6970fdda79d1eb0dae"
        unknown_pool = "0xf6c42ccaa4381e4a4a1ecc201f9558f5e51ab506"
        pool_meta = {
            known_pool: {
                "token0": self.token_usdt, "token1": self.token_wbnb,
                "token0_symbol": "USDT", "token1_symbol": "WBNB",
                "token0_decimals": 18, "token1_decimals": 18, "version": "V2",
            },
            # unknown_pool intentionally absent, as in production pool_meta.json.
        }
        topic_v2_swap = get_event_topic("PancakeV2_Swap")
        sender = "0xdddddddddddddddddddddddddddddddddddddddd"
        lines = [
            _header_line(300, 1_800_000_000),
            {
                "record_type": "log", "blockNumber": 300, "address": unknown_pool,
                "topics": [topic_v2_swap, "0x000000000000000000000000" + sender[2:], "0x000000000000000000000000" + sender[2:]],
                "data": f"0x{(100 * 10**18):064x}{0:064x}{0:064x}{(5 * 10**18):064x}",
                "transactionHash": "0xmissingmeta", "logIndex": 1, "transactionIndex": 0,
            },
            {
                "record_type": "log", "blockNumber": 300, "address": known_pool,
                "topics": [topic_v2_swap, "0x000000000000000000000000" + sender[2:], "0x000000000000000000000000" + sender[2:]],
                "data": f"0x{0:064x}{(5 * 10**18):064x}{(2900 * 10**18):064x}{0:064x}",
                "transactionHash": "0xmissingmeta", "logIndex": 2, "transactionIndex": 0,
            },
        ]
        seg_file = self._write_segment("seg_missing_meta.jsonl.gz.sealed", lines)
        report = compute_realized_arb(segment_files=[seg_file], pool_meta=pool_meta, quote_tokens_file=None, http_whitelist_file=None)

        self.assertEqual(report["closed_loop_arbitrage"]["candidate_count"], 0)
        pi = report["path_incomplete"]
        self.assertEqual(pi["count"], 1)
        self.assertEqual(pi["reason_breakdown"].get("POOL_METADATA_MISSING"), 1)
        self.assertEqual(pi["events_sample"][0]["tx_hash"], "0xmissingmeta")

    # ------------------------------------------------------------------
    def test_path_incomplete_chain_discontinuity(self):
        """Two fully-resolved legs whose tokens do not chain (implies an unseen
        hop through an uncaptured venue, e.g. a non-whitelisted PancakeV3 pool)."""
        pool_a = "0x3333000000000000000000000000000000000003"  # USDT -> WBNB
        pool_b = "0x4444000000000000000000000000000000000004"  # CAKE -> USDT (does not chain from WBNB)
        pool_meta = {
            pool_a: {
                "token0": self.token_usdt, "token1": self.token_wbnb,
                "token0_symbol": "USDT", "token1_symbol": "WBNB",
                "token0_decimals": 18, "token1_decimals": 18, "version": "V2",
            },
            pool_b: {
                "token0": self.token_cake, "token1": self.token_usdt,
                "token0_symbol": "CAKE", "token1_symbol": "USDT",
                "token0_decimals": 18, "token1_decimals": 18, "version": "V2",
            },
        }
        topic_v2_swap = get_event_topic("PancakeV2_Swap")
        sender = "0xeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee"[:42]
        lines = [
            _header_line(400, 1_800_000_000),
            {
                "record_type": "log", "blockNumber": 400, "address": pool_a,
                "topics": [topic_v2_swap, "0x000000000000000000000000" + sender[2:], "0x000000000000000000000000" + sender[2:]],
                "data": f"0x{(100 * 10**18):064x}{0:064x}{0:064x}{(1 * 10**18):064x}",
                "transactionHash": "0xdiscontinuity", "logIndex": 1, "transactionIndex": 0,
            },
            {
                "record_type": "log", "blockNumber": 400, "address": pool_b,
                "topics": [topic_v2_swap, "0x000000000000000000000000" + sender[2:], "0x000000000000000000000000" + sender[2:]],
                "data": f"0x{(50 * 10**18):064x}{0:064x}{0:064x}{(101 * 10**18):064x}",
                "transactionHash": "0xdiscontinuity", "logIndex": 2, "transactionIndex": 0,
            },
        ]
        seg_file = self._write_segment("seg_discontinuity.jsonl.gz.sealed", lines)
        report = compute_realized_arb(segment_files=[seg_file], pool_meta=pool_meta, quote_tokens_file=None, http_whitelist_file=None)

        self.assertEqual(report["closed_loop_arbitrage"]["candidate_count"], 0)
        pi = report["path_incomplete"]
        self.assertEqual(pi["count"], 1)
        self.assertEqual(pi["reason_breakdown"].get("CHAIN_DISCONTINUITY_LIKELY_UNCAPTURED_VENUE"), 1)

    # ------------------------------------------------------------------
    def test_not_closed_loop_and_single_swap_excluded(self):
        pool_a = "0x5555000000000000000000000000000000000005"  # USDT -> WBNB
        pool_b = "0x6666000000000000000000000000000000000006"  # WBNB -> CAKE (ends in different token: not a loop)
        pool_meta = {
            pool_a: {
                "token0": self.token_usdt, "token1": self.token_wbnb,
                "token0_symbol": "USDT", "token1_symbol": "WBNB",
                "token0_decimals": 18, "token1_decimals": 18, "version": "V2",
            },
            pool_b: {
                "token0": self.token_wbnb, "token1": self.token_cake,
                "token0_symbol": "WBNB", "token1_symbol": "CAKE",
                "token0_decimals": 18, "token1_decimals": 18, "version": "V2",
            },
        }
        topic_v2_swap = get_event_topic("PancakeV2_Swap")
        sender = "0x1212121212121212121212121212121212121212"
        lines = [
            _header_line(500, 1_800_000_000),
            # Ordinary 2-hop route USDT -> WBNB -> CAKE (not a cycle).
            {
                "record_type": "log", "blockNumber": 500, "address": pool_a,
                "topics": [topic_v2_swap, "0x000000000000000000000000" + sender[2:], "0x000000000000000000000000" + sender[2:]],
                "data": f"0x{(100 * 10**18):064x}{0:064x}{0:064x}{(1 * 10**18):064x}",
                "transactionHash": "0xroute", "logIndex": 1, "transactionIndex": 0,
            },
            {
                "record_type": "log", "blockNumber": 500, "address": pool_b,
                "topics": [topic_v2_swap, "0x000000000000000000000000" + sender[2:], "0x000000000000000000000000" + sender[2:]],
                "data": f"0x{(1 * 10**18):064x}{0:064x}{0:064x}{(600 * 10**18):064x}",
                "transactionHash": "0xroute", "logIndex": 2, "transactionIndex": 0,
            },
            # Standalone single swap (no chain to evaluate at all).
            {
                "record_type": "log", "blockNumber": 500, "address": pool_a,
                "topics": [topic_v2_swap, "0x000000000000000000000000" + sender[2:], "0x000000000000000000000000" + sender[2:]],
                "data": f"0x{(10 * 10**18):064x}{0:064x}{0:064x}{(1 * 10**17):064x}",
                "transactionHash": "0xsingleswap", "logIndex": 3, "transactionIndex": 1,
            },
        ]
        seg_file = self._write_segment("seg_not_closed.jsonl.gz.sealed", lines)
        report = compute_realized_arb(segment_files=[seg_file], pool_meta=pool_meta, quote_tokens_file=None, http_whitelist_file=None)

        self.assertEqual(report["closed_loop_arbitrage"]["candidate_count"], 0)
        self.assertEqual(report["path_incomplete"]["count"], 0)
        self.assertEqual(report["not_closed_loop_count"], 1)
        self.assertEqual(report["single_swap_count"], 1)

    # ------------------------------------------------------------------
    def test_sandwich_candidate_detection(self):
        pool_x = "0x7777000000000000000000000000000000000007"
        pool_meta = {
            pool_x: {
                "token0": self.token_usdt, "token1": self.token_wbnb,
                "token0_symbol": "USDT", "token1_symbol": "WBNB",
                "token0_decimals": 18, "token1_decimals": 18, "version": "V2",
            },
        }
        topic_v2_swap = get_event_topic("PancakeV2_Swap")
        attacker = "0xf00df00df00df00df00df00df00df00df00df00d"
        victim = "0xfeedfeedfeedfeedfeedfeedfeedfeedfeedfeed"
        lines = [
            _header_line(600, 1_800_000_000),
            # Front: attacker buys WBNB with USDT (0_in/1_out).
            {
                "record_type": "log", "blockNumber": 600, "address": pool_x,
                "topics": [topic_v2_swap, "0x000000000000000000000000" + attacker[2:], "0x000000000000000000000000" + attacker[2:]],
                "data": f"0x{(50 * 10**18):064x}{0:064x}{0:064x}{(1 * 10**17):064x}",
                "transactionHash": "0xfront", "logIndex": 1, "transactionIndex": 0,
            },
            # Victim: also buys WBNB with USDT (0_in/1_out) at worse price.
            {
                "record_type": "log", "blockNumber": 600, "address": pool_x,
                "topics": [topic_v2_swap, "0x000000000000000000000000" + victim[2:], "0x000000000000000000000000" + victim[2:]],
                "data": f"0x{(50 * 10**18):064x}{0:064x}{0:064x}{(9 * 10**16):064x}",
                "transactionHash": "0xvictim", "logIndex": 2, "transactionIndex": 1,
            },
            # Back: attacker sells WBNB back for USDT (1_in/0_out) - opposite direction.
            {
                "record_type": "log", "blockNumber": 600, "address": pool_x,
                "topics": [topic_v2_swap, "0x000000000000000000000000" + attacker[2:], "0x000000000000000000000000" + attacker[2:]],
                "data": f"0x{0:064x}{(1 * 10**17):064x}{(52 * 10**18):064x}{0:064x}",
                "transactionHash": "0xback", "logIndex": 3, "transactionIndex": 2,
            },
        ]
        seg_file = self._write_segment("seg_sandwich.jsonl.gz.sealed", lines)
        report = compute_realized_arb(segment_files=[seg_file], pool_meta=pool_meta, quote_tokens_file=None, http_whitelist_file=None)
        self.assertEqual(report["sandwich_candidates"]["count"], 1)

    # ------------------------------------------------------------------
    def test_truncated_segment_partial_recovery(self):
        """A sealed segment whose gzip stream ends mid-write (observed in production
        as segment_20260924_18_seq0002.jsonl.gz.sealed, records_count=null in the
        manifest) must not lose data read before the failure point."""
        pool_meta = {}
        lines = [_header_line(700, 1_800_000_000), _header_line(701, 1_800_003_600)]
        good_bytes = gzip.compress(("\n".join(json.dumps(l) for l in lines) + "\n").encode("utf-8"))
        truncated_bytes = good_bytes[: len(good_bytes) - 4]  # drop the gzip trailer/tail

        seg_file = self.test_dir / "seg_truncated.jsonl.gz.sealed"
        seg_file.write_bytes(truncated_bytes)

        report = compute_realized_arb(segment_files=[seg_file], pool_meta=pool_meta, quote_tokens_file=None, http_whitelist_file=None)
        seg_reports = report["coverage"]["segment_read_reports"]
        self.assertEqual(len(seg_reports), 1)
        self.assertTrue(seg_reports[0]["truncated"])
        self.assertGreaterEqual(seg_reports[0]["headers_read"], 1)
        self.assertEqual(report["coverage"]["truncated_segment_count"], 1)

    # ------------------------------------------------------------------
    def test_degenerate_gating_independent_thresholds(self):
        pool_meta = {}
        lines = [_header_line(800, 1_800_000_000)]  # covered_hours == 0.0, closed_loop_count == 0
        seg_file = self._write_segment("seg_degenerate.jsonl.gz.sealed", lines)

        report_default = compute_realized_arb(segment_files=[seg_file], pool_meta=pool_meta, quote_tokens_file=None, http_whitelist_file=None)
        self.assertEqual(report_default["overall_status"], "DEGENERATE")
        self.assertEqual(len(report_default["degenerate_reasons"]), 2)  # both hours and n fail

        report_hours_only = compute_realized_arb(
            segment_files=[seg_file], pool_meta=pool_meta, quote_tokens_file=None, http_whitelist_file=None,
            min_coverage_hours=100.0, min_closed_loops=0,
        )
        self.assertEqual(len(report_hours_only["degenerate_reasons"]), 1)
        self.assertIn("covered_hours", report_hours_only["degenerate_reasons"][0])

        report_n_only = compute_realized_arb(
            segment_files=[seg_file], pool_meta=pool_meta, quote_tokens_file=None, http_whitelist_file=None,
            min_coverage_hours=0.0, min_closed_loops=5,
        )
        self.assertEqual(len(report_n_only["degenerate_reasons"]), 1)
        self.assertIn("closed_loop_count", report_n_only["degenerate_reasons"][0])

    # ------------------------------------------------------------------
    def test_real_sealed_segment_excerpt_path_incomplete(self):
        """Regression test against a byte-exact excerpt of a real sealed capture
        segment. See tools/fixtures/bscreal/PROVENANCE.md for exact source file,
        sha256 and line numbers. The excerpt is tx 0x59dec1fd...20d466 (block
        123797719 on the live capture): a 2-hop V2 route where the FIRST hop's
        pool (0xf6c42cca...) is absent from data/bsc_pool_meta.json in
        production, so the tx must resolve to PATH_INCOMPLETE / POOL_METADATA_MISSING
        even though the second hop alone is fully resolvable."""
        fixture = FIXTURE_DIR / "real_tx_59dec1fd_excerpt.jsonl.gz"
        if not fixture.exists():
            self.skipTest(f"fixture not found: {fixture}")

        known_pool = "0x16b9a82891338f9ba80e2d6970fdda79d1eb0dae"
        pool_meta = {
            known_pool: {
                "token0": self.token_usdt, "token1": self.token_wbnb,
                "token0_symbol": "USDT", "token1_symbol": "WBNB",
                "token0_decimals": 18, "token1_decimals": 18, "version": "V2",
            },
            # 0xf6c42cca... deliberately absent, matching production pool_meta.json.
        }
        report = compute_realized_arb(segment_files=[fixture], pool_meta=pool_meta, quote_tokens_file=None, http_whitelist_file=None)

        self.assertEqual(report["coverage"]["start_block"], 123797719)
        self.assertEqual(report["closed_loop_arbitrage"]["candidate_count"], 0)
        pi = report["path_incomplete"]
        self.assertEqual(pi["count"], 1)
        self.assertEqual(pi["events_sample"][0]["tx_hash"], "0x59dec1fdf061b5440977cb3aeaa747d5d344d16e222acf972a5818dc5620d466")
        self.assertIn("POOL_METADATA_MISSING", pi["events_sample"][0]["reasons"])


class TestBscRealizedArbStrict(unittest.TestCase):
    """R15-BSCSTRICT: zero-network tests for the STRICT/LOOSE/REJECTED
    counterparty-containment tier and the gap-aware coverage-hours fix.
    See tools/bsc_realized_arb.py's module docstring, section "R15-BSCSTRICT",
    for the exact zero-RPC methodology (Swap event sender/to fields only --
    no ERC20 Transfer logs or tx.from are captured by this stream)."""

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.test_dir = Path(self.temp_dir.name)
        self.token_wbnb = "0xbb4cdb9cbd36b01bd1cbaebf2de08d9173bc095c"
        self.token_usdt = "0x55d398326f99059ff775485246999027b3197955"
        self.quote_config_path = self.test_dir / "bsc_quote_tokens.toml"
        self.quote_config_path.write_text(
            f"""
[quote_tokens.WBNB]
symbol = "WBNB"
address = "{self.token_wbnb}"
decimals = 18
is_anchor_usd = false
price_source = "WBNB_USDT_POOL_TRADE_PRICE"

[quote_tokens.USDT]
symbol = "USDT"
address = "{self.token_usdt}"
decimals = 18
is_anchor_usd = true
price_usd = 1.0
""",
            encoding="utf-8",
        )
        self.pool1 = "0x3333000000000000000000000000000000000003"
        self.pool2 = "0x4444000000000000000000000000000000000004"
        self.pool_meta = {
            self.pool1: {
                "token0": self.token_wbnb, "token1": self.token_usdt,
                "token0_symbol": "WBNB", "token1_symbol": "USDT",
                "token0_decimals": 18, "token1_decimals": 18, "version": "V2",
            },
            self.pool2: {
                "token0": self.token_usdt, "token1": self.token_wbnb,
                "token0_symbol": "USDT", "token1_symbol": "WBNB",
                "token0_decimals": 18, "token1_decimals": 18, "version": "V2",
            },
        }
        self.topic_v2_swap = get_event_topic("PancakeV2_Swap")
        self.actor = "0xaaaa1111aaaa1111aaaa1111aaaa1111aaaa1111"
        self.external_eoa = "0xdead0000dead0000dead0000dead0000dead0000"[:42]

    def tearDown(self):
        self.temp_dir.cleanup()

    def _write_segment(self, name: str, lines: list) -> Path:
        seg_file = self.test_dir / name
        with gzip.open(seg_file, "wt", encoding="utf-8") as f:
            for item in lines:
                f.write(json.dumps(item) + "\n")
        return seg_file

    def _topic_addr(self, addr: str) -> str:
        return "0x000000000000000000000000" + addr[2:]

    def _v2_leg(self, tx_hash, log_index, pool, sender, to, amount_in, amount_out, token0_is_in):
        """token0_is_in=True means amount_in is amount0_in/amount_out is amount1_out (WBNB->USDT on pool1)."""
        amount_in = int(amount_in)
        amount_out = int(amount_out)
        sender_topic = self._topic_addr(sender) if sender else "0x0"
        to_topic = self._topic_addr(to) if to else "0x0"
        topics = [self.topic_v2_swap, sender_topic, to_topic]
        if token0_is_in:
            data = f"0x{amount_in:064x}{0:064x}{0:064x}{amount_out:064x}"
        else:
            data = f"0x{0:064x}{amount_in:064x}{amount_out:064x}{0:064x}"
        return {
            "record_type": "log", "blockNumber": 200,
            "address": pool, "topics": topics, "data": data,
            "transactionHash": tx_hash, "logIndex": log_index, "transactionIndex": 1,
        }

    def _run(self, legs, **kwargs):
        lines = [
            _header_line(200, 1_800_000_000),
            _header_line(201, 1_800_014_400),  # +4h continuous, no gap
        ] + legs
        seg_file = self._write_segment("seg.jsonl.gz.sealed", lines)
        return compute_realized_arb(
            segment_files=[seg_file], pool_meta=self.pool_meta,
            quote_tokens_file=self.quote_config_path, http_whitelist_file=None,
            min_coverage_hours=0.0, min_closed_loops=0, **kwargs,
        )

    # ------------------------------------------------------------------
    def test_strict_accepted_loop_closes_to_actor(self):
        """Both legs' sender/to stay within {actor, pool1, pool2} and the
        final leg's `to` closes back to the actor -> STRICT."""
        legs = [
            self._v2_leg("0xtx1", 1, self.pool1, self.actor, self.actor, 10 * 10**18, 6000 * 10**18, True),
            self._v2_leg("0xtx1", 2, self.pool2, self.actor, self.actor, 6000 * 10**18, 10.5 * 10**18, True),
        ]
        report = self._run(legs)
        ev = report["closed_loop_arbitrage"]["events_sample"][0]
        self.assertEqual(ev["strict_verdict"], "STRICT")
        self.assertEqual(ev["evidence_level"], "SWAP_SENDER_RECIPIENT_ONLY")
        self.assertEqual(report["strict_tiers"]["strict"]["count"], 1)
        self.assertEqual(report["strict_tiers"]["loose"]["count"], 0)
        self.assertEqual(report["strict_tiers"]["rejected_from_closed_loop_candidates"]["count"], 0)

    # ------------------------------------------------------------------
    def test_rejected_external_eoa_counterparty(self):
        """Leg1's `to` is an address that is neither the actor nor any pool
        used in this loop -> REJECTED / COUNTERPARTY_EXTERNAL_SWAP_PARTY,
        even though the tx still resolves as a token-level closed loop."""
        legs = [
            self._v2_leg("0xtx2", 1, self.pool1, self.actor, self.external_eoa, 10 * 10**18, 6000 * 10**18, True),
            self._v2_leg("0xtx2", 2, self.pool2, self.actor, self.actor, 6000 * 10**18, 10.5 * 10**18, True),
        ]
        report = self._run(legs)
        ev = report["closed_loop_arbitrage"]["events_sample"][0]
        self.assertEqual(ev["strict_verdict"], "REJECTED")
        self.assertEqual(ev["strict_reject_reason"], "COUNTERPARTY_EXTERNAL_SWAP_PARTY")
        self.assertEqual(len(ev["counterparty_evidence"]), 1)
        self.assertEqual(ev["counterparty_evidence"][0]["address"], self.external_eoa.lower())
        tiers = report["strict_tiers"]
        self.assertEqual(tiers["strict"]["count"], 0)
        self.assertEqual(tiers["rejected_from_closed_loop_candidates"]["count"], 1)
        self.assertEqual(tiers["rejection_reason_counts"]["COUNTERPARTY_EXTERNAL_SWAP_PARTY"], 1)

    # ------------------------------------------------------------------
    def test_loose_when_end_token_not_returned_to_actor(self):
        """Every leg stays within {actor, pools-in-loop}, but the final leg's
        `to` is pool2 itself (not the actor) -- containment holds but the
        payout is not proven to close back to the initiator -> LOOSE, not
        STRICT, and not REJECTED either (no proven external leak)."""
        legs = [
            self._v2_leg("0xtx3", 1, self.pool1, self.actor, self.actor, 10 * 10**18, 6000 * 10**18, True),
            self._v2_leg("0xtx3", 2, self.pool2, self.actor, self.pool2, 6000 * 10**18, 10.5 * 10**18, True),
        ]
        report = self._run(legs)
        ev = report["closed_loop_arbitrage"]["events_sample"][0]
        self.assertEqual(ev["strict_verdict"], "LOOSE")
        self.assertIsNone(ev["strict_reject_reason"])
        self.assertEqual(report["strict_tiers"]["loose"]["count"], 1)

    # ------------------------------------------------------------------
    def test_loose_when_sender_or_to_field_undecodable(self):
        """A leg with no `to` topic at all (sender/to both fail to decode)
        cannot be positively confirmed OR denied as contained -> LOOSE with
        an INDETERMINATE evidence_level, never silently promoted to STRICT."""
        legs = [
            self._v2_leg("0xtx4", 1, self.pool1, self.actor, None, 10 * 10**18, 6000 * 10**18, True),
            self._v2_leg("0xtx4", 2, self.pool2, self.actor, self.actor, 6000 * 10**18, 10.5 * 10**18, True),
        ]
        report = self._run(legs)
        ev = report["closed_loop_arbitrage"]["events_sample"][0]
        self.assertEqual(ev["strict_verdict"], "LOOSE")
        self.assertTrue(ev["evidence_level"].endswith("_INDETERMINATE"))

    # ------------------------------------------------------------------
    def test_rejected_impersonated_quote_token(self):
        """A closed loop that starts/ends on a token whose pool_meta symbol is
        literally "USDT" but whose contract address does NOT match the
        address configured for USDT in bsc_quote_tokens.toml must be REJECTED
        (IMPERSONATED_QUOTE_TOKEN), never silently priced at $1 as if it were
        the real anchor."""
        fake_usdt = "0xfacefacefacefacefacefacefacefacefaceface"[:42]
        pool_fake1 = "0x5555000000000000000000000000000000000005"
        pool_fake2 = "0x6666000000000000000000000000000000000006"
        pool_meta = dict(self.pool_meta)
        pool_meta[pool_fake1] = {
            "token0": fake_usdt, "token1": self.token_wbnb,
            "token0_symbol": "USDT", "token1_symbol": "WBNB",
            "token0_decimals": 18, "token1_decimals": 18, "version": "V2",
        }
        pool_meta[pool_fake2] = {
            "token0": self.token_wbnb, "token1": fake_usdt,
            "token0_symbol": "WBNB", "token1_symbol": "USDT",
            "token0_decimals": 18, "token1_decimals": 18, "version": "V2",
        }
        legs = [
            self._v2_leg("0xtx5", 1, pool_fake1, self.actor, self.actor, 1000 * 10**18, 1 * 10**18, True),
            self._v2_leg("0xtx5", 2, pool_fake2, self.actor, self.actor, 1 * 10**18, 1010 * 10**18, True),
        ]
        lines = [
            _header_line(200, 1_800_000_000),
            _header_line(201, 1_800_014_400),
        ] + legs
        seg_file = self._write_segment("seg_fake.jsonl.gz.sealed", lines)
        report = compute_realized_arb(
            segment_files=[seg_file], pool_meta=pool_meta,
            quote_tokens_file=self.quote_config_path, http_whitelist_file=None,
            min_coverage_hours=0.0, min_closed_loops=0,
        )
        ev = report["closed_loop_arbitrage"]["events_sample"][0]
        self.assertEqual(ev["strict_verdict"], "REJECTED")
        self.assertEqual(ev["strict_reject_reason"], "IMPERSONATED_QUOTE_TOKEN")
        self.assertEqual(report["strict_tiers"]["rejection_reason_counts"]["IMPERSONATED_QUOTE_TOKEN"], 1)

    # ------------------------------------------------------------------
    def test_coverage_hours_excludes_gap(self):
        """A ~2.5h capture gap between two continuous (real BSC block cadence,
        seconds apart) stretches must NOT be counted toward covered_hours --
        only the two contiguous intervals' own (sub-second-scale) spans are
        summed, while the naive (end_ts - start_ts) span would wrongly count
        the whole outage as 'covered'."""
        t0 = 1_800_000_000
        lines = [
            _header_line(300, t0),
            _header_line(301, t0 + 3),          # +3s, real block cadence: same interval
            _header_line(302, t0 + 3 + 9000),    # +2.5h gap (>300s threshold): new interval
            _header_line(303, t0 + 3 + 9000 + 3),  # +3s: still the new interval
        ]
        seg_file = self._write_segment("seg_gap.jsonl.gz.sealed", lines)
        report = compute_realized_arb(
            segment_files=[seg_file], pool_meta=self.pool_meta,
            quote_tokens_file=self.quote_config_path, http_whitelist_file=None,
            min_coverage_hours=0.0, min_closed_loops=0,
        )
        cov = report["coverage"]
        self.assertGreater(cov["covered_hours_naive_span"], 2.4)  # ~2.5017h, gap included
        self.assertLess(cov["covered_hours"], 0.01)  # 3s + 3s of real coverage, gap excluded
        self.assertEqual(len(cov["coverage_gaps"]), 1)
        self.assertGreater(cov["coverage_gaps"][0]["gap_seconds"], 300.0)
        self.assertEqual(len(cov["coverage_intervals"]), 2)

    # ------------------------------------------------------------------
    def test_strict_tier_degenerate_when_n_too_small(self):
        """Anti-falsification rule 3: a STRICT sample count below
        min_strict_samples must self-report DEGENERATE and must not be
        silently folded into a PASS-sounding overall verdict."""
        legs = [
            self._v2_leg("0xtx6", 1, self.pool1, self.actor, self.actor, 10 * 10**18, 6000 * 10**18, True),
            self._v2_leg("0xtx6", 2, self.pool2, self.actor, self.actor, 6000 * 10**18, 10.5 * 10**18, True),
        ]
        report = self._run(legs, min_strict_samples=10)
        st = report["strict_tiers"]
        self.assertEqual(st["strict"]["count"], 1)
        self.assertEqual(st["strict_tier_status"], "DEGENERATE")
        self.assertIn("strict_count=1 < min_strict_samples=10", st["strict_tier_degenerate_reasons"][0])
        conc = st["strict_concentration"]["by_initiator_approx"]
        self.assertEqual(conc["status"], "DEGENERATE")

    # ------------------------------------------------------------------
    # R15-BSCSTRICT round 2: 主审 receipt-verified root-cause regressions.
    # ------------------------------------------------------------------
    def test_same_pool_roundtrip_rejected(self):
        """Structural regression for tx 0xccb22e51...: a user buys a large
        amount of a token with WBNB, then sells a tiny amount of the SAME
        token back in the SAME pool (an unrelated honeypot/rug probe, not an
        arbitrage route). token_in==token_out==WBNB so the pre-fix code
        called this a closed loop; it must now be excluded pre-STRICT as
        SAME_POOL_ROUNDTRIP and never reach closed_loop_arbitrage."""
        legs = [
            # Buy: 10 WBNB -> 6000 "token" on pool1.
            self._v2_leg("0xhoneypot", 1, self.pool1, self.actor, self.actor, 10 * 10**18, 6000 * 10**18, True),
            # Sell only a dust fraction back, in the SAME pool (pool1, not pool2).
            self._v2_leg("0xhoneypot", 2, self.pool1, self.actor, self.actor, int(30 * 10**18), int(0.001 * 10**18), False),
        ]
        report = self._run(legs)
        self.assertEqual(report["closed_loop_arbitrage"]["candidate_count"], 0)
        li = report["loop_integrity"]
        self.assertEqual(li["same_pool_roundtrip_count"], 1)
        self.assertEqual(report["strict_tiers"]["rejection_reason_counts"]["SAME_POOL_ROUNDTRIP"], 1)
        ev = li["rejected_events_sample"][0]
        self.assertEqual(ev["tx_hash"], "0xhoneypot")
        self.assertIn("SAME_POOL_ROUNDTRIP", ev["reasons"])
        self.assertEqual(ev["pools"], [self.pool1, self.pool1])
        self.assertIn("ratios", ev)

    # ------------------------------------------------------------------
    def test_amount_discontinuity_rejected_missing_middle_leg(self):
        """Structural regression for tx 0x807bdab6...: a real arbitrage tx
        whose middle PancakeV3 legs were not captured (outside the HTTP
        whitelist); the remaining UniV3 leg (0.562 WBNB->0.284 X) and V2 leg
        (0.00075 X->WBNB) chain by TOKEN but the second leg's amount_in is
        ~0.26% of what the first leg produced -- proof a leg is missing in
        between, not a real 1-hop-to-1-hop round trip. Must be excluded
        pre-STRICT as AMOUNT_DISCONTINUITY, distinct pools so NOT
        SAME_POOL_ROUNDTRIP."""
        legs = [
            self._v2_leg("0xmissingleg", 1, self.pool1, self.actor, self.actor, int(0.562 * 10**18), int(0.284 * 10**18), True),
            self._v2_leg("0xmissingleg", 2, self.pool2, self.actor, self.actor, int(0.00075 * 10**18), int(0.6 * 10**18), True),
        ]
        report = self._run(legs)
        self.assertEqual(report["closed_loop_arbitrage"]["candidate_count"], 0)
        li = report["loop_integrity"]
        self.assertEqual(li["amount_discontinuity_count"], 1)
        self.assertEqual(li["same_pool_roundtrip_count"], 0)
        self.assertGreaterEqual(li["amount_discontinuity_ratio_lt_0999_count"], 1)
        self.assertEqual(report["strict_tiers"]["rejection_reason_counts"]["AMOUNT_DISCONTINUITY"], 1)
        ev = li["rejected_events_sample"][0]
        self.assertEqual(ev["reasons"], ["AMOUNT_DISCONTINUITY"])
        self.assertAlmostEqual(ev["ratios"][0], 0.00075 / 0.284, places=4)

    # ------------------------------------------------------------------
    def test_normal_two_pool_arbitrage_still_passes_loop_integrity(self):
        """Regression safety net for the fix itself: a genuine two-pool
        round trip where leg2 consumes (approximately) what leg1 produced
        must NOT be caught by either new check, and must still reach
        closed_loop_arbitrage / STRICT exactly as before this round."""
        legs = [
            self._v2_leg("0xrealarb", 1, self.pool1, self.actor, self.actor, 10 * 10**18, 6000 * 10**18, True),
            self._v2_leg("0xrealarb", 2, self.pool2, self.actor, self.actor, 6000 * 10**18, int(10.5 * 10**18), True),
        ]
        report = self._run(legs)
        li = report["loop_integrity"]
        self.assertEqual(li["same_pool_roundtrip_count"], 0)
        self.assertEqual(li["amount_discontinuity_count"], 0)
        self.assertEqual(report["closed_loop_arbitrage"]["candidate_count"], 1)
        ev = report["closed_loop_arbitrage"]["events_sample"][0]
        self.assertEqual(ev["tx_hash"], "0xrealarb")
        self.assertEqual(ev["strict_verdict"], "STRICT")

    # ------------------------------------------------------------------
    # R15-BSCSTRICT round 3: 主审 receipt-verified V4/Infinity direction fix
    # + actor net-position ("middle token") profit accounting.
    # ------------------------------------------------------------------
    def test_v4_infinity_amounts_are_trader_perspective_not_pool_perspective(self):
        """Direct unit test on build_leg(), isolated from chain/loop logic.
        Ground truth from a real receipt (tx 0x687823e5...): a PancakeInfinity
        CL Swap event with amount0=+74,277,115,100,567,469,411 was immediately
        followed, in the SAME tx, by a USDT Transfer log moving exactly that
        many wei from 0x238a3588... INTO the actor 0xcfc344af... . A positive
        amount0 therefore means the ACTOR received token0 (trader-perspective),
        the opposite of a V2/V3 pool's own Swap event (positive = the POOL
        receives it). build_leg's POOL_ID_KEYED_VENUE_EVENTS branch must
        classify this as the actor RECEIVING token0 -- i.e. token_out=token0,
        not token_in=token0."""
        token_usdt = "0x55d398326f99059ff775485246999027b3197955"
        token_x = "0x" + "58" * 20
        pool_id = "0x1042eb7c" + "00" * 28
        pool_meta = {
            pool_id: {"pool_id": pool_id, "version": "Infinity_CL", "token0": token_usdt, "token1": token_x, "pool_status": "OK"},
        }
        parsed_ev = {
            "event_name": "PancakeInfinity_CL_Swap",
            "pool_id": pool_id,
            "amount0": 74_277_115_100_567_469_411,   # actor RECEIVES USDT (token0)
            "amount1": -500 * 10**18,                 # actor SENDS 500 X (token1)
            "sender": "0xcfc344af0fecbbc7e14d05510992931a5e702213",
            "to": "0xcfc344af0fecbbc7e14d05510992931a5e702213",
        }
        leg, reason = build_leg(parsed_ev, pool_meta)
        self.assertIsNone(reason)
        # Actor sent X, received USDT -> token_in=X, token_out=USDT.
        self.assertEqual(leg["token_in"], token_x)
        self.assertEqual(leg["amount_in"], 500 * 10**18)
        self.assertEqual(leg["token_out"], token_usdt)
        self.assertEqual(leg["amount_out"], 74_277_115_100_567_469_411)

    def test_net_actor_position_captures_profit_left_in_middle_token(self):
        """End-to-end regression on the real tx 0x687823e5... pattern: sell X
        for USDT (Infinity CL leg1), buy the SAME quantity of X back with
        USDT (Infinity CL leg2, pool_id e6082e46...). start_token=X nets to
        EXACTLY ZERO (bought back the same amount sold), so the legacy
        start_token-only profit_raw/profit_usd reports 0 -- completely
        missing the real profit/loss, which sat in USDT the whole time. The
        real receipt showed the actor's net USDT Transfer inflow was
        +25,828,783,810,608,484 raw (+0.025828... USDT): a REAL PROFIT, the
        opposite of what the pre-fix analyzer (with both the sign bug AND the
        start_token-only view) reported. net_profit_usd must recover exactly
        this figure via net-position accounting, address-verified USDT
        pricing only."""
        token_x = "0x" + "58" * 20
        pool_id_1 = "0x1042eb7c" + "00" * 28
        pool_id_2 = "0xe6082e46" + "00" * 28
        pool_meta = {
            pool_id_1: {"pool_id": pool_id_1, "version": "Infinity_CL", "token0": self.token_usdt, "token1": token_x, "pool_status": "OK"},
            pool_id_2: {"pool_id": pool_id_2, "version": "Infinity_CL", "token0": self.token_usdt, "token1": token_x, "pool_status": "OK"},
        }
        topic_infinity = get_event_topic("PancakeInfinity_CL_Swap")
        singleton_infinity = "0xa0ffb9c1ce1fe56963b0321b32e7a0302114058b"
        actor = "0xcfc344af0fecbbc7e14d05510992931a5e702213"

        amount0_leg1 = 74_277_115_100_567_469_411       # actor receives USDT
        amount1_leg1_neg = (1 << 256) - 500 * 10**18     # actor sends 500 X
        amount0_leg2_neg = (1 << 256) - 74_251_286_316_756_860_927  # actor sends USDT back
        amount1_leg2 = 500 * 10**18                       # actor receives the same 500 X back

        lines = [
            _header_line(500, 1_800_000_000),
            _header_line(501, 1_800_014_400),
            {
                "record_type": "log", "blockNumber": 500, "address": singleton_infinity,
                "topics": [topic_infinity, pool_id_1, "0x000000000000000000000000" + actor[2:]],
                "data": f"0x{amount0_leg1:064x}{amount1_leg1_neg:064x}{0:064x}{0:064x}{0:064x}{0:064x}{0:064x}",
                "transactionHash": "0x687823e58383e2b5779f1c7552057ded0d83f772a18f9c4896fea8f6dcabb6d2",
                "logIndex": 1, "transactionIndex": 0,
            },
            {
                "record_type": "log", "blockNumber": 500, "address": singleton_infinity,
                "topics": [topic_infinity, pool_id_2, "0x000000000000000000000000" + actor[2:]],
                "data": f"0x{amount0_leg2_neg:064x}{amount1_leg2:064x}{0:064x}{0:064x}{0:064x}{0:064x}{0:064x}",
                "transactionHash": "0x687823e58383e2b5779f1c7552057ded0d83f772a18f9c4896fea8f6dcabb6d2",
                "logIndex": 2, "transactionIndex": 0,
            },
        ]
        seg_file = self._write_segment("seg_v687823.jsonl.gz.sealed", lines)
        report = compute_realized_arb(
            segment_files=[seg_file], pool_meta=pool_meta,
            quote_tokens_file=self.quote_config_path, http_whitelist_file=None,
            min_coverage_hours=0.0, min_closed_loops=0,
        )
        self.assertEqual(report["closed_loop_arbitrage"]["candidate_count"], 1)
        ev = report["closed_loop_arbitrage"]["events_sample"][0]
        self.assertEqual(ev["start_token"], token_x)
        # Legacy field: X nets to exactly 0 -> misses the real P&L entirely.
        self.assertEqual(ev["profit_raw"], 0)
        # New field: net-position accounting recovers the real USDT profit.
        self.assertEqual(ev["net_pricing_status"], "PRICED")
        self.assertAlmostEqual(ev["net_profit_usd"], 0.025828783810608484, places=6)
        # X itself must not even appear in net_positions (net raw == 0, dropped).
        self.assertNotIn(token_x, ev["net_positions"])
        self.assertIn(self.token_usdt, ev["net_positions"])
        self.assertEqual(ev["net_positions"][self.token_usdt]["raw"], 25_828_783_810_608_484)

    # ------------------------------------------------------------------
    # R15-BSCSTRICT round 4: zero-RPC price-backfill regression tests.
    # ------------------------------------------------------------------
    def test_backfill_prices_leftover_token_from_nearest_prior_qualifying_sample(self):
        """A closed loop leaves a +10 T leftover (WBNB net exactly 0, so only
        T needs pricing). A separate T/USDT pool has a qualifying (>=1000 USD
        cumulative notional) price sample at block 600 (2.0 USDT/T, BEFORE
        the arb tx at block 601) and a wildly different sample at block 602
        (100.0 USDT/T, AFTER the arb tx). net_profit_usd must use ONLY the
        block-600 sample (same-block-or-prior, never look-ahead)."""
        token_t = "0x" + "77" * 20
        pool_wbnb_t_buy = "0x8888000000000000000000000000000000000008"
        pool_t_wbnb_sell = "0x9999000000000000000000000000000000000009"
        pool_t_usdt_backfill = "0xaaaa00000000000000000000000000000000aa"
        pool_meta = {
            pool_wbnb_t_buy: {
                "token0": self.token_wbnb, "token1": token_t,
                "token0_symbol": "WBNB", "token1_symbol": "T",
                "token0_decimals": 18, "token1_decimals": 18, "version": "V2",
            },
            pool_t_wbnb_sell: {
                "token0": token_t, "token1": self.token_wbnb,
                "token0_symbol": "T", "token1_symbol": "WBNB",
                "token0_decimals": 18, "token1_decimals": 18, "version": "V2",
            },
            pool_t_usdt_backfill: {
                "token0": token_t, "token1": self.token_usdt,
                "token0_symbol": "T", "token1_symbol": "USDT",
                "token0_decimals": 18, "token1_decimals": 18, "version": "V2",
            },
        }
        lines = [
            _header_line(600, 1_800_000_000),
            _header_line(601, 1_800_000_002),
            _header_line(602, 1_800_000_004),
            # Backfill sample BEFORE the arb tx: 2000 T sold for 4000 USDT -> 2.0 USDT/T.
            self._v2_leg("0xbackfillsample1", 1, pool_t_usdt_backfill, self.actor, self.actor, 2000 * 10**18, 4000 * 10**18, True),
            # Arb loop at block 601: pay 10 WBNB get 1000 T, sell 990 T get exactly 10 WBNB back.
            self._v2_leg("0xarbtx", 2, pool_wbnb_t_buy, self.actor, self.actor, 10 * 10**18, 1000 * 10**18, True),
            self._v2_leg("0xarbtx", 3, pool_t_wbnb_sell, self.actor, self.actor, 990 * 10**18, 10 * 10**18, True),
            # Backfill sample AFTER the arb tx: wildly different price, must be ignored.
            self._v2_leg("0xbackfillsample2_future", 1, pool_t_usdt_backfill, self.actor, self.actor, 1 * 10**18, 100 * 10**18, True),
        ]
        # Re-tag block numbers on each log line (helper always writes 200; override here).
        for l in lines[3:]:
            pass
        # _v2_leg hardcodes blockNumber=200; patch to the intended block per line.
        lines[3]["blockNumber"] = 600
        lines[4]["blockNumber"] = 601
        lines[5]["blockNumber"] = 601
        lines[6]["blockNumber"] = 602

        seg_file = self._write_segment("seg_backfill.jsonl.gz.sealed", lines)
        report = compute_realized_arb(
            segment_files=[seg_file], pool_meta=pool_meta,
            quote_tokens_file=self.quote_config_path, http_whitelist_file=None,
            min_coverage_hours=0.0, min_closed_loops=0,
            backfill_min_pool_notional_usd=1000.0,
        )
        arb_ev = next(e for e in report["closed_loop_arbitrage"]["events_sample"] if e["tx_hash"] == "0xarbtx")
        self.assertNotIn(self.token_wbnb, arb_ev["net_positions"])  # WBNB net == 0, dropped
        self.assertIn(token_t, arb_ev["net_positions"])
        self.assertEqual(arb_ev["net_pricing_status"], "PRICED")
        self.assertAlmostEqual(arb_ev["net_profit_usd"], 20.0, places=4)  # 10 T * 2.0 USDT/T
        t_breakdown = next(b for b in arb_ev["net_token_breakdown"] if b["token"] == token_t)
        self.assertEqual(t_breakdown["pricing_source"]["pool"], pool_t_usdt_backfill)
        self.assertEqual(t_breakdown["pricing_source"]["price_block"], 600)
        self.assertEqual(t_breakdown["pricing_source"]["block_distance"], 1)

    def test_backfill_rejects_pool_below_notional_threshold(self):
        """A T/USDT pool with only 10 USDT of cumulative window notional (well
        under the default 1000 USD threshold) must NOT qualify as a backfill
        source -- the leftover T stays UNPRICED, not silently priced off a
        near-empty pool."""
        token_t = "0x" + "66" * 20
        pool_wbnb_t_buy = "0xbbbb00000000000000000000000000000000bb"
        pool_t_wbnb_sell = "0xcccc00000000000000000000000000000000cc"
        pool_t_usdt_thin = "0xdddd00000000000000000000000000000000dd"
        pool_meta = {
            pool_wbnb_t_buy: {
                "token0": self.token_wbnb, "token1": token_t,
                "token0_symbol": "WBNB", "token1_symbol": "T",
                "token0_decimals": 18, "token1_decimals": 18, "version": "V2",
            },
            pool_t_wbnb_sell: {
                "token0": token_t, "token1": self.token_wbnb,
                "token0_symbol": "T", "token1_symbol": "WBNB",
                "token0_decimals": 18, "token1_decimals": 18, "version": "V2",
            },
            pool_t_usdt_thin: {
                "token0": token_t, "token1": self.token_usdt,
                "token0_symbol": "T", "token1_symbol": "USDT",
                "token0_decimals": 18, "token1_decimals": 18, "version": "V2",
            },
        }
        lines = [
            _header_line(700, 1_800_000_000),
            _header_line(701, 1_800_000_002),
            self._v2_leg("0xthinsample", 1, pool_t_usdt_thin, self.actor, self.actor, 5 * 10**18, 10 * 10**18, True),  # only 10 USDT notional
            self._v2_leg("0xarbtx2", 2, pool_wbnb_t_buy, self.actor, self.actor, 10 * 10**18, 1000 * 10**18, True),
            self._v2_leg("0xarbtx2", 3, pool_t_wbnb_sell, self.actor, self.actor, 990 * 10**18, 10 * 10**18, True),
        ]
        lines[2]["blockNumber"] = 700
        lines[3]["blockNumber"] = 701
        lines[4]["blockNumber"] = 701

        seg_file = self._write_segment("seg_backfill_thin.jsonl.gz.sealed", lines)
        report = compute_realized_arb(
            segment_files=[seg_file], pool_meta=pool_meta,
            quote_tokens_file=self.quote_config_path, http_whitelist_file=None,
            min_coverage_hours=0.0, min_closed_loops=0,
            backfill_min_pool_notional_usd=1000.0,
        )
        arb_ev = next(e for e in report["closed_loop_arbitrage"]["events_sample"] if e["tx_hash"] == "0xarbtx2")
        self.assertEqual(arb_ev["net_pricing_status"], "UNPRICED")
        t_breakdown = next(b for b in arb_ev["net_token_breakdown"] if b["token"] == token_t)
        self.assertEqual(t_breakdown["pricing_status"], "UNPRICED")
        self.assertEqual(t_breakdown["pricing_reason"], "TOKEN_NOT_IN_QUOTE_CONFIG_NO_QUALIFYING_BACKFILL_POOL")

    def test_backfill_only_trusts_configured_quote_addresses_not_symbol(self):
        """A pool pairing T with a token whose on-chain symbol is 'WBNB' but
        whose address does NOT match config/bsc_quote_tokens.toml's
        configured WBNB address must never be treated as a quote-token
        pairing -- no backfill price for T, no matter how much volume that
        pool has."""
        token_t = "0x" + "55" * 20
        fake_wbnb = "0xfacefacefacefacefacefacefacefacefaceface"[:42]
        pool_wbnb_t_buy = "0xeeee00000000000000000000000000000000ee"
        pool_t_wbnb_sell = "0xffff10000000000000000000000000000000ff"
        pool_t_fakewbnb = "0x123400000000000000000000000000000000000000"[:42]
        pool_meta = {
            pool_wbnb_t_buy: {
                "token0": self.token_wbnb, "token1": token_t,
                "token0_symbol": "WBNB", "token1_symbol": "T",
                "token0_decimals": 18, "token1_decimals": 18, "version": "V2",
            },
            pool_t_wbnb_sell: {
                "token0": token_t, "token1": self.token_wbnb,
                "token0_symbol": "T", "token1_symbol": "WBNB",
                "token0_decimals": 18, "token1_decimals": 18, "version": "V2",
            },
            pool_t_fakewbnb: {
                "token0": token_t, "token1": fake_wbnb,
                "token0_symbol": "T", "token1_symbol": "WBNB",  # symbol collision, address differs
                "token0_decimals": 18, "token1_decimals": 18, "version": "V2",
            },
        }
        lines = [
            _header_line(800, 1_800_000_000),
            _header_line(801, 1_800_000_002),
            # Huge volume, but against a WBNB-symbol-lookalike at a different address.
            self._v2_leg("0xfakesample", 1, pool_t_fakewbnb, self.actor, self.actor, 100000 * 10**18, 100000 * 10**18, True),
            self._v2_leg("0xarbtx3", 2, pool_wbnb_t_buy, self.actor, self.actor, 10 * 10**18, 1000 * 10**18, True),
            self._v2_leg("0xarbtx3", 3, pool_t_wbnb_sell, self.actor, self.actor, 990 * 10**18, 10 * 10**18, True),
        ]
        lines[2]["blockNumber"] = 800
        lines[3]["blockNumber"] = 801
        lines[4]["blockNumber"] = 801

        seg_file = self._write_segment("seg_backfill_fake.jsonl.gz.sealed", lines)
        report = compute_realized_arb(
            segment_files=[seg_file], pool_meta=pool_meta,
            quote_tokens_file=self.quote_config_path, http_whitelist_file=None,
            min_coverage_hours=0.0, min_closed_loops=0,
            backfill_min_pool_notional_usd=1000.0,
        )
        arb_ev = next(e for e in report["closed_loop_arbitrage"]["events_sample"] if e["tx_hash"] == "0xarbtx3")
        self.assertEqual(arb_ev["net_pricing_status"], "UNPRICED")
        t_breakdown = next(b for b in arb_ev["net_token_breakdown"] if b["token"] == token_t)
        self.assertEqual(t_breakdown["pricing_reason"], "TOKEN_NOT_IN_QUOTE_CONFIG_NO_QUALIFYING_BACKFILL_POOL")

    # ------------------------------------------------------------------
    # R15-BSCSTRICT round 7: chunked-processing correctness (production
    # memory-safety fix: 2026-09-25 OOM incident on the shared capture host).
    # ------------------------------------------------------------------
    def test_chunk_size_does_not_change_results_across_multiple_segment_files(self):
        """3 independent closed-loop tx spread across 3 SEPARATE segment
        files (each tx fully self-contained in its own file, matching real
        capture behavior). chunk_size=1 (3 chunks, one file each) must
        produce byte-identical aggregate results to chunk_size=100 (1 chunk,
        the old single-pass behavior) -- chunking is a memory optimization,
        not a methodology change."""
        segs = []
        for i, tx in enumerate(["0xchunktx1", "0xchunktx2", "0xchunktx3"]):
            lines = [
                _header_line(900 + i, 1_800_000_000 + i * 3),
                self._v2_leg(tx, 1, self.pool1, self.actor, self.actor, 10 * 10**18, 6000 * 10**18, True),
                self._v2_leg(tx, 2, self.pool2, self.actor, self.actor, 6000 * 10**18, int(10.5 * 10**18), True),
            ]
            lines[1]["blockNumber"] = 900 + i
            lines[2]["blockNumber"] = 900 + i
            segs.append(self._write_segment(f"seg_chunk_{i}.jsonl.gz.sealed", lines))

        report_chunked = compute_realized_arb(
            segment_files=segs, pool_meta=self.pool_meta,
            quote_tokens_file=self.quote_config_path, http_whitelist_file=None,
            min_coverage_hours=0.0, min_closed_loops=0, chunk_size=1,
        )
        report_unchunked = compute_realized_arb(
            segment_files=segs, pool_meta=self.pool_meta,
            quote_tokens_file=self.quote_config_path, http_whitelist_file=None,
            min_coverage_hours=0.0, min_closed_loops=0, chunk_size=100,
        )
        self.assertEqual(report_chunked["closed_loop_arbitrage"]["candidate_count"], 3)
        self.assertEqual(
            report_chunked["closed_loop_arbitrage"]["candidate_count"],
            report_unchunked["closed_loop_arbitrage"]["candidate_count"],
        )
        self.assertEqual(report_chunked["strict_tiers"]["strict"]["count"], report_unchunked["strict_tiers"]["strict"]["count"])
        self.assertEqual(report_chunked["coverage"]["cross_chunk_split_tx_count"], 0)
        self.assertEqual(report_unchunked["coverage"]["cross_chunk_split_tx_count"], 0)

    # ------------------------------------------------------------------
    # R15-BSCSTRICT round 8: carryover-buffer tests (主审 root-cause fix --
    # HTTP-polled venues, polled ~300s, can land a tx's logs up to ~478s
    # after its WS-sourced logs, often landing in the NEXT hour's segment).
    # ------------------------------------------------------------------
    def test_carryover_merges_tx_whose_legs_land_in_two_adjacent_chunks(self):
        """A single tx_hash's two legs are placed in TWO SEPARATE segment
        files (simulating the real pattern: WS leg in one hour's segment,
        the HTTP-polled leg landing minutes later in the next hour's
        segment), both at/near the same block. With chunk_size=1 (each file
        its own chunk) and the default carryover_blocks (2000, far more than
        the 1-block gap here), the FIRST chunk must carry leg1 forward
        instead of settling it prematurely, and the LAST chunk (which always
        settles everything) must merge it with leg2 into ONE correct
        STRICT closed loop -- not silently excluded as a cross-chunk split."""
        leg1_line = self._v2_leg("0xsplittx", 1, self.pool1, self.actor, self.actor, 10 * 10**18, 6000 * 10**18, True)
        leg1_line["blockNumber"] = 950
        leg2_line = self._v2_leg("0xsplittx", 2, self.pool2, self.actor, self.actor, 6000 * 10**18, int(10.5 * 10**18), True)
        leg2_line["blockNumber"] = 950

        seg1 = self._write_segment("seg_split_1.jsonl.gz.sealed", [_header_line(950, 1_800_000_000), leg1_line])
        seg2 = self._write_segment("seg_split_2.jsonl.gz.sealed", [_header_line(951, 1_800_000_003), leg2_line])

        report = compute_realized_arb(
            segment_files=[seg1, seg2], pool_meta=self.pool_meta,
            quote_tokens_file=self.quote_config_path, http_whitelist_file=None,
            min_coverage_hours=0.0, min_closed_loops=0, chunk_size=1,
        )
        self.assertEqual(report["coverage"]["cross_chunk_split_tx_count"], 0)
        self.assertEqual(report["closed_loop_arbitrage"]["candidate_count"], 1)
        ev = report["closed_loop_arbitrage"]["events_sample"][0]
        self.assertEqual(ev["tx_hash"], "0xsplittx")
        self.assertEqual(ev["strict_verdict"], "STRICT")

    def test_carryover_does_not_double_count_a_settled_tx(self):
        """The same carried-over tx must be classified EXACTLY ONCE overall
        (not once when first seen and again after carryover merges more of
        its logs in) -- verified via tx_hash_category_count's effect: no
        cross-chunk-split flag, exactly one closed_loop_arbitrage entry, and
        the merged leg_count reflects BOTH legs (proving the carried-forward
        logs were merged into the SAME settlement, not settled twice)."""
        leg1_line = self._v2_leg("0xnodouble", 1, self.pool1, self.actor, self.actor, 10 * 10**18, 6000 * 10**18, True)
        leg1_line["blockNumber"] = 950
        leg2_line = self._v2_leg("0xnodouble", 2, self.pool2, self.actor, self.actor, 6000 * 10**18, int(10.5 * 10**18), True)
        leg2_line["blockNumber"] = 950
        seg1 = self._write_segment("seg_nodouble_1.jsonl.gz.sealed", [_header_line(950, 1_800_000_000), leg1_line])
        seg2 = self._write_segment("seg_nodouble_2.jsonl.gz.sealed", [_header_line(951, 1_800_000_003), leg2_line])

        report = compute_realized_arb(
            segment_files=[seg1, seg2], pool_meta=self.pool_meta,
            quote_tokens_file=self.quote_config_path, http_whitelist_file=None,
            min_coverage_hours=0.0, min_closed_loops=0, chunk_size=1,
        )
        matching = [e for e in report["closed_loop_arbitrage"]["events_sample"] if e["tx_hash"] == "0xnodouble"]
        self.assertEqual(len(matching), 1)  # not duplicated
        self.assertEqual(matching[0]["leg_count"], 2)  # both legs merged into the one settlement
        self.assertEqual(report["not_closed_loop_count"], 0)
        self.assertEqual(report["single_swap_count"], 0)
        self.assertEqual(report["path_incomplete"]["count"], 0)

    def test_last_chunk_settles_everything_unconditionally(self):
        """A tx sitting in the FINAL chunk must settle even though, in a
        non-last chunk, its block would be within carryover_blocks of the
        chunk's max (and thus normally carried forward) -- there is no next
        chunk to carry into, so the last chunk always settles all of its
        (possibly carryover-merged) tx, never silently drops them."""
        legs = [
            self._v2_leg("0xlastchunk", 1, self.pool1, self.actor, self.actor, 10 * 10**18, 6000 * 10**18, True),
            self._v2_leg("0xlastchunk", 2, self.pool2, self.actor, self.actor, 6000 * 10**18, int(10.5 * 10**18), True),
        ]
        legs[0]["blockNumber"] = 950
        legs[1]["blockNumber"] = 950
        seg_last = self._write_segment("seg_lastchunk.jsonl.gz.sealed", [_header_line(950, 1_800_000_000)] + legs)

        report = compute_realized_arb(
            segment_files=[seg_last], pool_meta=self.pool_meta,
            quote_tokens_file=self.quote_config_path, http_whitelist_file=None,
            min_coverage_hours=0.0, min_closed_loops=0, chunk_size=1, carryover_blocks=2000,
        )
        self.assertEqual(report["closed_loop_arbitrage"]["candidate_count"], 1)
        self.assertEqual(report["coverage"]["cross_chunk_split_tx_count"], 0)

    def test_residual_split_beyond_carryover_window_still_detected_and_excluded(self):
        """If the delay between a tx's two segment-file appearances exceeds
        carryover_blocks (forced here via carryover_blocks=0, simulating a
        delay beyond the configured window), the existing safety net must
        still catch it: excluded from every category, counted explicitly
        -- never silently mis-classified from a partial leg list."""
        leg1_line = self._v2_leg("0xresidual", 1, self.pool1, self.actor, self.actor, 10 * 10**18, 6000 * 10**18, True)
        leg1_line["blockNumber"] = 950
        leg2_line = self._v2_leg("0xresidual", 2, self.pool2, self.actor, self.actor, 6000 * 10**18, int(10.5 * 10**18), True)
        leg2_line["blockNumber"] = 950
        seg1 = self._write_segment("seg_residual_1.jsonl.gz.sealed", [_header_line(950, 1_800_000_000), leg1_line])
        seg2 = self._write_segment("seg_residual_2.jsonl.gz.sealed", [_header_line(951, 1_800_000_003), leg2_line])
        seg3 = self._write_segment("seg_residual_3.jsonl.gz.sealed", [_header_line(952, 1_800_000_006)])

        report = compute_realized_arb(
            segment_files=[seg1, seg2, seg3], pool_meta=self.pool_meta,
            quote_tokens_file=self.quote_config_path, http_whitelist_file=None,
            min_coverage_hours=0.0, min_closed_loops=0, chunk_size=1, carryover_blocks=0,
        )
        self.assertEqual(report["closed_loop_arbitrage"]["candidate_count"], 0)
        self.assertEqual(report["path_incomplete"]["count"], 0)
        self.assertEqual(report["not_closed_loop_count"], 0)
        self.assertEqual(report["single_swap_count"], 0)
        self.assertEqual(report["coverage"]["cross_chunk_split_tx_count"], 1)
        self.assertIn("0xresidual", report["coverage"]["cross_chunk_split_tx_hashes_sample"])

    def test_chunked_vs_whole_window_full_schema_and_numeric_equality(self):
        """Proves that chunk_size=1 (flushing finalized loop records per chunk while retaining
        only in-flight state) produces identical schema and numeric results to a whole-window
        run (chunk_size=100) across STRICT, REJECTED, carryover, incomplete, loop-integrity,
        not-closed-loop, and single-swap categories."""
        untracked_pool = "0x9999999999999999999999999999999999999999"

        # Seg 0: block 1000
        # - STRICT loop 1 (0xstrict1)
        # - Leg 1 of cross-chunk carryover loop (0xcarryloop)
        # - Single swap (0xsingle1)
        s0_l1 = self._v2_leg("0xstrict1", 1, self.pool1, self.actor, self.actor, 10 * 10**18, 6000 * 10**18, True)
        s0_l2 = self._v2_leg("0xstrict1", 2, self.pool2, self.actor, self.actor, 6000 * 10**18, int(10.5 * 10**18), True)
        c_l1 = self._v2_leg("0xcarryloop", 3, self.pool1, self.actor, self.actor, 20 * 10**18, 12000 * 10**18, True)
        single_l = self._v2_leg("0xsingle1", 4, self.pool1, self.actor, self.actor, 1 * 10**18, 600 * 10**18, True)
        for item in (s0_l1, s0_l2, c_l1, single_l):
            item["blockNumber"] = 1000
        seg0 = self._write_segment("seg_full_eq_0.jsonl.gz.sealed", [_header_line(1000, 1_800_000_000), s0_l1, s0_l2, c_l1, single_l])

        # Seg 1: block 1005
        # - Leg 2 of cross-chunk carryover loop (0xcarryloop)
        # - REJECTED loop due to external party (0xreject_ext)
        # - PATH_INCOMPLETE due to missing pool meta (0xincomplete1)
        c_l2 = self._v2_leg("0xcarryloop", 5, self.pool2, self.actor, self.actor, 12000 * 10**18, int(21.0 * 10**18), True)
        c_l2["blockNumber"] = 1000
        r_l1 = self._v2_leg("0xreject_ext", 1, self.pool1, self.actor, self.external_eoa, 10 * 10**18, 6000 * 10**18, True)
        r_l2 = self._v2_leg("0xreject_ext", 2, self.pool2, self.external_eoa, self.actor, 6000 * 10**18, int(10.2 * 10**18), True)
        inc_l = self._v2_leg("0xincomplete1", 3, untracked_pool, self.actor, self.actor, 5 * 10**18, 3000 * 10**18, True)
        for item in (r_l1, r_l2, inc_l):
            item["blockNumber"] = 1005
        seg1 = self._write_segment("seg_full_eq_1.jsonl.gz.sealed", [_header_line(1005, 1_800_000_015), c_l2, r_l1, r_l2, inc_l])

        # Seg 2: block 4000 (advances > carryover_blocks=2000 so Seg 0 & Seg 1 txs settle!)
        # - Same-pool roundtrip rejected by loop_integrity (0xroundtrip1)
        # - STRICT loop 2 (0xstrict2)
        rt_l1 = self._v2_leg("0xroundtrip1", 1, self.pool1, self.actor, self.actor, 5 * 10**18, 3000 * 10**18, True)
        rt_l2 = self._v2_leg("0xroundtrip1", 2, self.pool1, self.actor, self.actor, 3000 * 10**18, int(4.9 * 10**18), False)
        s2_l1 = self._v2_leg("0xstrict2", 3, self.pool1, self.actor, self.actor, 15 * 10**18, 9000 * 10**18, True)
        s2_l2 = self._v2_leg("0xstrict2", 4, self.pool2, self.actor, self.actor, 9000 * 10**18, int(15.8 * 10**18), True)
        for item in (rt_l1, rt_l2, s2_l1, s2_l2):
            item["blockNumber"] = 4000
        seg2 = self._write_segment("seg_full_eq_2.jsonl.gz.sealed", [_header_line(4000, 1_800_009_000), rt_l1, rt_l2, s2_l1, s2_l2])

        seg_files = [seg0, seg1, seg2]

        report_chunked = compute_realized_arb(
            segment_files=seg_files,
            pool_meta=self.pool_meta,
            quote_tokens_file=self.quote_config_path,
            http_whitelist_file=None,
            min_coverage_hours=0.0,
            min_closed_loops=0,
            chunk_size=1,
            carryover_blocks=2000,
        )
        report_whole = compute_realized_arb(
            segment_files=seg_files,
            pool_meta=self.pool_meta,
            quote_tokens_file=self.quote_config_path,
            http_whitelist_file=None,
            min_coverage_hours=0.0,
            min_closed_loops=0,
            chunk_size=100,
            carryover_blocks=2000,
        )

        self.assertEqual(report_chunked["closed_loop_arbitrage"], report_whole["closed_loop_arbitrage"])
        self.assertEqual(report_chunked["strict_tiers"], report_whole["strict_tiers"])
        self.assertEqual(report_chunked["loop_integrity"], report_whole["loop_integrity"])
        self.assertEqual(report_chunked["path_incomplete"], report_whole["path_incomplete"])
        self.assertEqual(report_chunked["not_closed_loop_count"], report_whole["not_closed_loop_count"])
        self.assertEqual(report_chunked["single_swap_count"], report_whole["single_swap_count"])
        self.assertEqual(report_chunked["sandwich_candidates"], report_whole["sandwich_candidates"])
        self.assertEqual(report_chunked["wbnb_usd_pricing"], report_whole["wbnb_usd_pricing"])
        self.assertEqual(report_chunked["summary_statement"], report_whole["summary_statement"])

    def test_max_rss_mb_guard_aborts_cleanly_with_partial_results(self):
        """When max_rss_mb is exceeded between chunks, compute_realized_arb aborts cleanly
        with partial_results=True, partial_results_marker=True, and DEGENERATE status."""
        s0_l1 = self._v2_leg("0xrssl1", 1, self.pool1, self.actor, self.actor, 10 * 10**18, 6000 * 10**18, True)
        s0_l2 = self._v2_leg("0xrssl1", 2, self.pool2, self.actor, self.actor, 6000 * 10**18, int(10.5 * 10**18), True)
        s0_l1["blockNumber"] = 1000
        s0_l2["blockNumber"] = 1000
        seg0 = self._write_segment("seg_rss_arb_0.jsonl.gz.sealed", [_header_line(1000, 1_800_000_000), s0_l1, s0_l2])
        seg1 = self._write_segment("seg_rss_arb_1.jsonl.gz.sealed", [_header_line(4000, 1_800_009_000)])

        report = compute_realized_arb(
            segment_files=[seg0, seg1],
            pool_meta=self.pool_meta,
            quote_tokens_file=self.quote_config_path,
            http_whitelist_file=None,
            min_coverage_hours=0.0,
            min_closed_loops=0,
            chunk_size=1,
            carryover_blocks=0,
            max_rss_mb=0.001,  # 1 KB limit -> triggers clean abort
        )

        self.assertTrue(report.get("partial_results"))
        self.assertTrue(report.get("partial_results_marker"))
        self.assertIn("exceeded --max-rss-mb", report.get("aborted_reason", ""))
        self.assertEqual(report["overall_status"], "DEGENERATE")
        self.assertTrue(any("ABORTED_MAX_RSS_EXCEEDED" in r for r in report["degenerate_reasons"]))

    def test_pool_meta_cli_help_note(self):
        """Verifies CLI help text mentions bsc_pool_meta_v2.json (8860 pools) vs 3158-pool file."""
        import subprocess
        res = subprocess.run(
            [sys.executable, str(ROOT / "tools" / "bsc_realized_arb.py"), "--help"],
            capture_output=True, text=True, check=True,
        )
        self.assertIn("bsc_pool_meta_v2.json", res.stdout)
        self.assertIn("8860", res.stdout)
        self.assertIn("3158", res.stdout)


if __name__ == "__main__":
    unittest.main()

