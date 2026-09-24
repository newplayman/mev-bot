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
from tools.bsc_realized_arb import compute_realized_arb  # noqa: E402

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

        amt0_leg1 = 10 * 10**18
        amt1_leg1_neg = (1 << 256) - int(4 * 10**18)
        amt0_leg2 = 4 * 10**18
        amt1_leg2_neg = (1 << 256) - int(4.5 * 10**18)

        lines = [
            _header_line(400, 1_800_000_000),
            {
                "record_type": "log", "blockNumber": 400, "address": singleton_v4,
                "topics": [topic_v4, pool_id_1, "0x000000000000000000000000" + sender[2:]],
                "data": f"0x{amt0_leg1:064x}{amt1_leg1_neg:064x}{0:064x}{0:064x}{0:064x}{0:064x}",
                "transactionHash": "0xv4infclosed", "logIndex": 1, "transactionIndex": 0,
            },
            {
                "record_type": "log", "blockNumber": 400, "address": singleton_infinity,
                "topics": [topic_infinity, pool_id_2, "0x000000000000000000000000" + sender[2:]],
                "data": f"0x{amt0_leg2:064x}{amt1_leg2_neg:064x}{0:064x}{0:064x}{0:064x}{0:064x}{0:064x}",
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


if __name__ == "__main__":
    unittest.main()
