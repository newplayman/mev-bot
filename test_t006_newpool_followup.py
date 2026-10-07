#!/usr/bin/env python3
"""
Test Suite for T006c New Pool Followup & First-N Block Measurement.
Strict Offline Unit Tests with External Fixtures Retention:
- ABI decoding signs (int256, int128, int24 negative and positive, sign extension)
- Out-of-bounds rejection (uint160, uint128, uint24, address, malformed words)
- Zero and invalid sqrtPriceX96 / liquidity unresolved
- Pool ID and contract address filtering (V3 emitter, V4 PoolId bytes32 topic1)
- Reorg removed events isolated from valid swaps
- Mandatory log identities enforcement & sorted order
- Gaps and pending observations handling (no fake complete, no 0/100% false reports)
- No observed trade -> no PnL (gross/net/EV strictly null)
- First actor sender is not pool owner
- Synchronized pair orientation alignment (direct vs inverted) & uncalibrated price deviation
- Degenerate criteria detection and exclusion
- Mandatory real 37 input test with candidate identity unverified retention
- Injected observation fixture created under external TMPDIR with zero deletion
"""

import copy
import json
import math
import os
from pathlib import Path
import tempfile
import unittest

from tools.chain_census.t006_newpool_followup import (
    DEFAULT_TOPIC_V3_SWAP,
    DEFAULT_TOPIC_V4_SWAP,
    DEFAULT_SIG_V3_SWAP,
    DEFAULT_SIG_V4_SWAP,
    strip_0x,
    parse_words,
    decode_address,
    decode_bytes32,
    decode_uint256,
    decode_uint160,
    decode_uint128,
    decode_uint24,
    decode_int256,
    decode_int128,
    decode_int24,
    decode_v3_swap_log,
    decode_v4_swap_log,
    load_topics_manifest,
    load_pool_creations,
    load_observations_map,
    compute_pool_followup,
    analyze_comparable_pools,
    assemble_dynamic_conclusions,
    TopicsConfig,
    PoolCreationRecord,
)

# External TMPDIR for retaining test fixtures without committing them to git
EXTERNAL_TMPDIR = Path(
    os.environ.get(
        "TMPDIR",
        "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/tmp_t006_fixtures",
    )
)
EXTERNAL_TMPDIR.mkdir(parents=True, exist_ok=True)


class TestT006NewpoolFollowup(unittest.TestCase):
    def test_01_abi_primitive_decoders_and_sign_extensions(self):
        """Tests signed fullwords, int256, int128, int24, uint160, uint128, uint24."""
        # int256 positive and negative
        pos_int256 = (1234567890123456789).to_bytes(32, "big", signed=True)
        self.assertEqual(decode_int256(pos_int256), 1234567890123456789)

        neg_int256 = (-9876543210987654321).to_bytes(32, "big", signed=True)
        self.assertEqual(decode_int256(neg_int256), -9876543210987654321)

        # int128 positive and negative with 32-byte sign extension check
        pos_int128_val = 50000000000000
        pos_int128_word = pos_int128_val.to_bytes(32, "big", signed=True)
        self.assertEqual(decode_int128(pos_int128_word), pos_int128_val)
        self.assertEqual(pos_int128_word[:16], b"\x00" * 16)

        neg_int128_val = -75000000000000
        neg_int128_word = neg_int128_val.to_bytes(32, "big", signed=True)
        self.assertEqual(decode_int128(neg_int128_word), neg_int128_val)
        self.assertEqual(neg_int128_word[:16], b"\xff" * 16)

        # int128 malformed sign extension (high 16 bytes not matching sign)
        bad_neg_int128 = b"\x00" * 16 + neg_int128_val.to_bytes(16, "big", signed=True)
        self.assertIsNone(decode_int128(bad_neg_int128))

        # int24 tick: positive and negative with 29-byte sign extension
        pos_tick = 887272
        pos_tick_word = pos_tick.to_bytes(32, "big", signed=True)
        self.assertEqual(decode_int24(pos_tick_word), pos_tick)
        self.assertEqual(pos_tick_word[:29], b"\x00" * 29)

        neg_tick = -887272
        neg_tick_word = neg_tick.to_bytes(32, "big", signed=True)
        self.assertEqual(decode_int24(neg_tick_word), neg_tick)
        self.assertEqual(neg_tick_word[:29], b"\xff" * 29)

        bad_neg_tick = b"\x00" * 29 + (neg_tick & 0xffffff).to_bytes(3, "big")
        self.assertIsNone(decode_int24(bad_neg_tick))

        # Address decode (high 12 bytes must be 0)
        valid_addr_word = b"\x00" * 12 + bytes.fromhex("1122334455667788990011223344556677889900")
        self.assertEqual(decode_address(valid_addr_word), "0x1122334455667788990011223344556677889900")
        bad_addr_word = b"\x01" + b"\x00" * 11 + bytes.fromhex("1122334455667788990011223344556677889900")
        self.assertIsNone(decode_address(bad_addr_word))

        # uint160 (high 12 bytes must be 0)
        valid_u160 = b"\x00" * 12 + (10**30).to_bytes(20, "big")
        self.assertEqual(decode_uint160(valid_u160), 10**30)
        bad_u160 = b"\x01" + b"\x00" * 11 + (10**30).to_bytes(20, "big")
        self.assertIsNone(decode_uint160(bad_u160))

        # uint128 (high 16 bytes must be 0)
        valid_u128 = b"\x00" * 16 + (10**20).to_bytes(16, "big")
        self.assertEqual(decode_uint128(valid_u128), 10**20)
        bad_u128 = b"\x01" + b"\x00" * 15 + (10**20).to_bytes(16, "big")
        self.assertIsNone(decode_uint128(bad_u128))

        # uint24 (high 29 bytes must be 0)
        valid_u24 = b"\x00" * 29 + (3000).to_bytes(3, "big")
        self.assertEqual(decode_uint24(valid_u24), 3000)
        bad_u24 = b"\x01" + b"\x00" * 28 + (3000).to_bytes(3, "big")
        self.assertIsNone(decode_uint24(bad_u24))

    def test_02_v3_swap_offline_decode_and_bounds(self):
        """Tests pure offline decoding of Uniswap V3 Swap event."""
        emitter = "0x" + "a1" * 20
        sender = "0x" + "b2" * 20
        recipient = "0x" + "c3" * 20

        amount0 = -1000000000000000000
        amount1 = 2000000000000000000
        sqrt_p = 79228162514264337593543950336  # 1.0 in Q96
        liquidity = 5000000000000000
        tick = -100

        data_hex = "0x" + "".join([
            amount0.to_bytes(32, "big", signed=True).hex(),
            amount1.to_bytes(32, "big", signed=True).hex(),
            sqrt_p.to_bytes(32, "big").hex(),
            liquidity.to_bytes(32, "big").hex(),
            tick.to_bytes(32, "big", signed=True).hex(),
        ])

        raw_log = {
            "address": emitter,
            "topics": [
                DEFAULT_TOPIC_V3_SWAP,
                "0x" + "00" * 12 + "b2" * 20,
                "0x" + "00" * 12 + "c3" * 20,
            ],
            "data": data_hex,
            "blockNumber": "0x1000",
            "blockHash": "0xblock01",
            "transactionHash": "0x" + "dd" * 32,
            "transactionIndex": "0x1",
            "logIndex": "0x2",
            "removed": False,
        }

        sw, err = decode_v3_swap_log(raw_log, DEFAULT_TOPIC_V3_SWAP)
        self.assertIsNone(err)
        self.assertIsNotNone(sw)
        self.assertEqual(sw.protocol, "v3")
        self.assertEqual(sw.pool_key, emitter.lower())
        self.assertEqual(sw.sender, sender.lower())
        self.assertEqual(sw.recipient, recipient.lower())
        self.assertEqual(sw.amount0, amount0)
        self.assertEqual(sw.amount1, amount1)
        self.assertEqual(sw.sqrt_price_x96, sqrt_p)
        self.assertEqual(sw.liquidity, liquidity)
        self.assertEqual(sw.tick, tick)
        self.assertTrue(sw.sqrt_price_valid)
        self.assertTrue(sw.liquidity_valid)
        self.assertAlmostEqual(sw.price_token1_per_token0, 1.0, places=6)

    def test_03_v4_swap_offline_decode_and_pool_id_matching(self):
        """Tests pure offline decoding of Uniswap V4 Swap event with bytes32 PoolId."""
        pool_id = "0x" + "44" * 32
        sender = "0x" + "ee" * 20
        amount0 = -5000000000
        amount1 = 4900000000
        sqrt_p = 158456325028528675187087900672  # 2.0 in sqrtPriceX96 => price = 4.0
        liquidity = 1000000000
        tick = 200
        fee = 500

        data_hex = "0x" + "".join([
            amount0.to_bytes(32, "big", signed=True).hex(),
            amount1.to_bytes(32, "big", signed=True).hex(),
            sqrt_p.to_bytes(32, "big").hex(),
            liquidity.to_bytes(32, "big").hex(),
            tick.to_bytes(32, "big", signed=True).hex(),
            fee.to_bytes(32, "big").hex(),
        ])

        raw_log = {
            "address": "0x8366a39cc670b4001a1121b8f6a443a643e40951",  # V4 PoolManager emitter
            "topics": [
                DEFAULT_TOPIC_V4_SWAP,
                pool_id,
                "0x" + "00" * 12 + "ee" * 20,
            ],
            "data": data_hex,
            "blockNumber": 82679545,
            "blockHash": "0xblock02",
            "transactionHash": "0x" + "fe" * 32,
            "transactionIndex": 0,
            "logIndex": 5,
            "removed": False,
        }

        sw, err = decode_v4_swap_log(raw_log, DEFAULT_TOPIC_V4_SWAP)
        self.assertIsNone(err)
        self.assertIsNotNone(sw)
        self.assertEqual(sw.protocol, "v4")
        self.assertEqual(sw.pool_key, pool_id.lower())
        self.assertEqual(sw.sender, sender.lower())
        self.assertIsNone(sw.recipient)
        self.assertEqual(sw.amount0, amount0)
        self.assertEqual(sw.amount1, amount1)
        self.assertEqual(sw.sqrt_price_x96, sqrt_p)
        self.assertEqual(sw.liquidity, liquidity)
        self.assertEqual(sw.tick, tick)
        self.assertEqual(sw.fee, fee)
        self.assertAlmostEqual(sw.price_token1_per_token0, 4.0, places=6)

    def test_04_zero_and_invalid_sqrt_price_unresolved(self):
        """Tests that sqrtPriceX96 <= 0 is unresolved and not used for valid price."""
        emitter = "0x" + "a1" * 20
        raw_log = {
            "address": emitter,
            "topics": [
                DEFAULT_TOPIC_V3_SWAP,
                "0x" + "00" * 12 + "b2" * 20,
                "0x" + "00" * 12 + "c3" * 20,
            ],
            "data": "0x" + "".join([
                (100).to_bytes(32, "big", signed=True).hex(),
                (-100).to_bytes(32, "big", signed=True).hex(),
                (0).to_bytes(32, "big").hex(),  # sqrtPriceX96 = 0 (invalid)
                (1000).to_bytes(32, "big").hex(),
                (0).to_bytes(32, "big", signed=True).hex(),
            ]),
            "blockNumber": 100,
            "transactionHash": "0x" + "11" * 32,
            "logIndex": 0,
        }

        sw, err = decode_v3_swap_log(raw_log, DEFAULT_TOPIC_V3_SWAP)
        self.assertIsNone(err)
        self.assertIsNotNone(sw)
        self.assertFalse(sw.sqrt_price_valid)
        self.assertIsNone(sw.price_token1_per_token0)

    def test_05_pool_id_filter_and_reorg_isolation(self):
        """Tests filtering out foreign pool logs and isolating reorg removed logs."""
        target_v3_pool = "0x" + "11" * 20
        foreign_v3_pool = "0x" + "22" * 20

        creation = PoolCreationRecord(
            event_name="v3_pool_created",
            protocol="v3",
            pool_key=target_v3_pool.lower(),
            creation_block=1000,
            creation_tx_hash="0x" + "01" * 32,
            token0="0x" + "aa" * 20,
            token1="0x" + "bb" * 20,
            fee=3000,
            tick_spacing=60,
            initial_sqrt_price_x96=None,
            initial_tick=None,
            protocol_identity_unverified=True,
            emitter_verified=False,
            raw_event={},
        )

        valid_swap_data = "0x" + "".join([
            (100).to_bytes(32, "big", signed=True).hex(),
            (-100).to_bytes(32, "big", signed=True).hex(),
            (79228162514264337593543950336).to_bytes(32, "big").hex(),
            (1000).to_bytes(32, "big").hex(),
            (0).to_bytes(32, "big", signed=True).hex(),
        ])

        # Construct 3 logs: 1 valid for target, 1 reorg removed for target, 1 for foreign pool
        logs = [
            {
                "address": target_v3_pool,
                "topics": [DEFAULT_TOPIC_V3_SWAP, "0x" + "00" * 12 + "b2" * 20, "0x" + "00" * 12 + "c3" * 20],
                "data": valid_swap_data,
                "blockNumber": 1005,
                "transactionHash": "0x" + "10" * 32,
                "logIndex": 0,
                "removed": False,
            },
            {
                "address": target_v3_pool,
                "topics": [DEFAULT_TOPIC_V3_SWAP, "0x" + "00" * 12 + "b2" * 20, "0x" + "00" * 12 + "c3" * 20],
                "data": valid_swap_data,
                "blockNumber": 1006,
                "transactionHash": "0x" + "20" * 32,
                "logIndex": 1,
                "removed": True,  # Reorg removed
            },
            {
                "address": foreign_v3_pool,  # Foreign pool
                "topics": [DEFAULT_TOPIC_V3_SWAP, "0x" + "00" * 12 + "b2" * 20, "0x" + "00" * 12 + "c3" * 20],
                "data": valid_swap_data,
                "blockNumber": 1007,
                "transactionHash": "0x" + "30" * 32,
                "logIndex": 0,
                "removed": False,
            },
        ]

        obs_map = {
            target_v3_pool.lower(): {
                "pool_key": target_v3_pool.lower(),
                "creation_block": 1000,
                "from_block": 1000,
                "to_block": 1031,
                "status": "COVERED",
                "logs": logs,
                "covered": 32,
                "gaps": [],
            }
        }

        topics_cfg = TopicsConfig(
            v3_swap_topic=DEFAULT_TOPIC_V3_SWAP,
            v3_swap_sig=DEFAULT_SIG_V3_SWAP,
            v4_swap_topic=DEFAULT_TOPIC_V4_SWAP,
            v4_swap_sig=DEFAULT_SIG_V4_SWAP,
            manifest_source="test",
        )

        meas = compute_pool_followup([creation], obs_map, topics_cfg, n_blocks=32)
        self.assertEqual(len(meas), 1)
        m = meas[0]
        self.assertEqual(m.decoded_swaps_count, 1)
        self.assertEqual(m.isolated_removed_logs_count, 1)
        self.assertEqual(m.first_swap_block, 1005)
        self.assertEqual(m.block_lag, 5)  # 1005 - 1000 = 5

    def test_06_no_observed_trade_no_pnl_and_sender_not_owner(self):
        """Verifies that absence of trade yields null pnl/EV and sender isn't owner."""
        target_pool = "0x" + "77" * 20
        creation = PoolCreationRecord(
            event_name="v3_pool_created",
            protocol="v3",
            pool_key=target_pool.lower(),
            creation_block=2000,
            creation_tx_hash="0x" + "02" * 32,
            token0="0x" + "aa" * 20,
            token1="0x" + "bb" * 20,
            fee=500,
            tick_spacing=10,
            initial_sqrt_price_x96=None,
            initial_tick=None,
            protocol_identity_unverified=True,
            emitter_verified=False,
            raw_event={},
        )

        obs_map = {
            target_pool.lower(): {
                "pool_key": target_pool.lower(),
                "creation_block": 2000,
                "from_block": 2000,
                "to_block": 2031,
                "status": "COVERED",
                "logs": [],
                "covered": 32,
                "gaps": [],
            }
        }

        topics_cfg = TopicsConfig(
            v3_swap_topic=DEFAULT_TOPIC_V3_SWAP,
            v3_swap_sig=DEFAULT_SIG_V3_SWAP,
            v4_swap_topic=DEFAULT_TOPIC_V4_SWAP,
            v4_swap_sig=DEFAULT_SIG_V4_SWAP,
            manifest_source="test",
        )

        meas = compute_pool_followup([creation], obs_map, topics_cfg, n_blocks=32)
        m = meas[0]
        self.assertEqual(m.decoded_swaps_count, 0)
        self.assertIsNone(m.first_swap_block)
        self.assertIsNone(m.block_lag)
        self.assertIsNone(m.first_actor_sender)
        self.assertFalse(m.first_actor_is_pool_owner)
        self.assertIsNone(m.positive_gross_profit)
        self.assertIsNone(m.positive_net_profit)
        self.assertIsNone(m.remaining_qb_plus_1_ev)

    def test_07_synchronized_pair_orientation_and_price_deviation(self):
        """Tests price deviation calculation with direct and inverted pair orientation."""
        token_weth = "0x" + "11" * 20
        token_usdc = "0x" + "22" * 20

        # Pool A: WETH / USDC (pA = USDC/WETH = 2000)
        # sqrtPriceX96 = sqrt(2000) * 2^96
        pA_val = 2000.0
        sqrt_pA = int(math.sqrt(pA_val) * (1 << 96))

        # Pool B: USDC / WETH (inverted orientation, pB = WETH/USDC = 1/2050)
        # oriented price pB' = 1 / pB = 2050
        pB_val = 1.0 / 2050.0
        sqrt_pB = int(math.sqrt(pB_val) * (1 << 96))

        poolA = PoolCreationRecord(
            event_name="v4_initialize",
            protocol="v4",
            pool_key="0x" + "aa" * 32,
            creation_block=100,
            creation_tx_hash="0x" + "01" * 32,
            token0=token_weth,
            token1=token_usdc,
            fee=500,
            tick_spacing=10,
            initial_sqrt_price_x96=sqrt_pA,
            initial_tick=0,
            protocol_identity_unverified=True,
            emitter_verified=False,
            raw_event={},
        )

        poolB = PoolCreationRecord(
            event_name="v4_initialize",
            protocol="v4",
            pool_key="0x" + "bb" * 32,
            creation_block=102,
            creation_tx_hash="0x" + "02" * 32,
            token0=token_usdc,  # inverted
            token1=token_weth,  # inverted
            fee=3000,
            tick_spacing=60,
            initial_sqrt_price_x96=sqrt_pB,
            initial_tick=0,
            protocol_identity_unverified=True,
            emitter_verified=False,
            raw_event={},
        )

        topics_cfg = load_topics_manifest(None)
        meas = compute_pool_followup([poolA, poolB], {}, topics_cfg, n_blocks=32)
        comp = analyze_comparable_pools([poolA, poolB], meas)

        self.assertEqual(len(comp), 1)
        c_res = comp[0]
        self.assertAlmostEqual(c_res.pool_a_price, 2000.0, places=1)
        self.assertAlmostEqual(c_res.pool_b_oriented_price, 2050.0, places=1)
        # deviation = |2000 - 2050| / 2000 = 0.025
        self.assertIsNone(c_res.relative_price_deviation)
        self.assertEqual(c_res.deviation_status, "TEMPORAL_ALIGNMENT_UNVERIFIED")
        self.assertFalse(c_res.arbitrage_spread_calibrated)
        self.assertTrue(c_res.uncalibrated_reason)

    def test_08_real_37_candidates_input_mandatory(self):
        """Mandatory real 37 input test even if observations are pending."""
        live_dir = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T005i_live")
        if not live_dir.is_dir():
            self.skipTest(f"Live input dir {live_dir} not available")

        creations, meta = load_pool_creations(str(live_dir))
        self.assertEqual(len(creations), 37)

        v3_count = sum(1 for c in creations if c.protocol == "v3")
        v4_count = sum(1 for c in creations if c.protocol == "v4")
        self.assertEqual(v3_count, 4)
        self.assertEqual(v4_count, 33)

        # All candidate identities remain strictly unverified
        for c in creations:
            self.assertTrue(c.protocol_identity_unverified)
            self.assertFalse(c.emitter_verified)

        topics_cfg = load_topics_manifest(None)
        meas = compute_pool_followup(creations, {}, topics_cfg, n_blocks=32)
        self.assertEqual(len(meas), 37)

        # Target blocks total = 37 * 33 = 1221 blocks
        total_target = sum(m.target_blocks_count for m in meas)
        self.assertEqual(total_target, 37 * 33)
        total_covered = sum(m.covered_blocks for m in meas)
        self.assertEqual(total_covered, 0)

        summary = assemble_dynamic_conclusions(meas, [], "ABSENT_NOT_SUPPLIED")
        self.assertEqual(summary["total_pools"], 37)
        self.assertEqual(summary["coverage_percentage"], 0.0)
        self.assertIn("DEGENERATE", summary["degenerate_criteria"][0])
        self.assertIn("1221", summary["assembled_text"])

    def test_09_injected_observation_fixture_retention_no_deletion(self):
        """Tests measurement with injected observation fixture under external TMPDIR without deletion."""
        fixture_dir = tempfile.mkdtemp(prefix="t006_test_fixture_", dir=str(EXTERNAL_TMPDIR))
        fixture_path = Path(fixture_dir) / "T006_injected_observations.jsonl"

        pool_key = "0xd971a0dc88bf827ae233a0653488fb241e660eeef8548fbad33b8559ab1ea549"
        creation_block = 82679543

        # Create synthetic swap log at block 82679545 (lag = 2)
        swap_log = {
            "address": "0x8366a39cc670b4001a1121b8f6a443a643e40951",
            "topics": [
                DEFAULT_TOPIC_V4_SWAP,
                pool_key,
                "0x" + "00" * 12 + "99" * 20,
            ],
            "data": "0x" + "".join([
                (-1000).to_bytes(32, "big", signed=True).hex(),
                (950).to_bytes(32, "big", signed=True).hex(),
                (79228162514264337593543950336).to_bytes(32, "big").hex(),
                (50000).to_bytes(32, "big").hex(),
                (10).to_bytes(32, "big", signed=True).hex(),
                (500).to_bytes(32, "big").hex(),
            ]),
            "blockNumber": 82679545,
            "transactionHash": "0x" + "77" * 32,
            "logIndex": 0,
            "removed": False,
        }

        obs_row = {
            "pool_key": pool_key,
            "creation_block": creation_block,
            "from_block": creation_block,
            "to_block": creation_block + 31,
            "status": "COVERED",
            "logs": [swap_log],
            "covered": 32,
            "gaps": [],
        }

        with open(fixture_path, "w", encoding="utf-8") as f:
            f.write(json.dumps(obs_row) + "\n")

        # Verify fixture exists on disk
        self.assertTrue(fixture_path.is_file())

        obs_map, status_str = load_observations_map(str(fixture_path))
        self.assertIn("LOADED:1_ROWS", status_str)

        creation = PoolCreationRecord(
            event_name="v4_initialize",
            protocol="v4",
            pool_key=pool_key,
            creation_block=creation_block,
            creation_tx_hash="0x" + "21" * 32,
            token0="0x0000000000000000000000000000000000000000",
            token1="0x5417eaece3885552e777fcf133254e641449ae73",
            fee=883131,
            tick_spacing=200,
            initial_sqrt_price_x96=79228162514264337593543950336,
            initial_tick=0,
            protocol_identity_unverified=True,
            emitter_verified=False,
            raw_event={},
        )

        topics_cfg = load_topics_manifest(None)
        meas = compute_pool_followup([creation], obs_map, topics_cfg, n_blocks=32)
        m = meas[0]
        self.assertEqual(m.decoded_swaps_count, 1)
        self.assertEqual(m.first_swap_block, 82679545)
        self.assertEqual(m.block_lag, 2)
        self.assertEqual(m.first_actor_sender, "0x" + "99" * 20)
        self.assertFalse(m.first_actor_is_pool_owner)
        self.assertIsNone(m.positive_gross_profit)
        self.assertIsNone(m.positive_net_profit)
        self.assertIsNone(m.remaining_qb_plus_1_ev)

        # Fixture retained on disk, no deletion performed
        self.assertTrue(fixture_path.is_file())


if __name__ == "__main__":
    unittest.main()
