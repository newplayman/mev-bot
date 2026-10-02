#!/usr/bin/env python3
"""
tools/test_shadow_state.py -- R16-SHADOW0 requirement 7: zero-network unit
tests for the V2/V3/V4 state-update math in tools/shadow/amm_state.py.

All logs here are synthetic (no RPC call, no fixture recorded from a live
node) -- they exercise PoolStateStore.update_from_log's decode path via
tools.radar_full_scanner.parse_pool_price_from_log/decode_v4_swap_log, which
is imported, not reimplemented (see amm_state.py's module docstring).
"""
from __future__ import annotations

from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.shadow.amm_state import (
    PoolStateStore,
    V2_SWAP_TOPIC,
    V2_SYNC_TOPIC,
    V3_SWAP_TOPICS,
    V4_SWAP_TOPIC,
    classify_log_venue,
)

TOKEN0 = "0x0000000000000000000000000000000000000001"
TOKEN1 = "0x0000000000000000000000000000000000000002"
V2_POOL = "0x00000000000000000000000000000000000abc01"
V3_POOL = "0x00000000000000000000000000000000000abc02"
V4_POOL_ID = "0x" + "ab" * 32
V4_POOL_MANAGER = "0x8366a39cc670b4001a1121b8f6a443a643e40951"


def _watchlist():
    return {
        V2_POOL: {"token0": TOKEN0, "token1": TOKEN1, "fee": 0, "is_v3": False, "is_v4": False, "usd_volume": 5000.0},
        V3_POOL: {"token0": TOKEN0, "token1": TOKEN1, "fee": 3000, "is_v3": True, "is_v4": False, "usd_volume": 5000.0},
        V4_POOL_ID: {
            "token0": TOKEN0, "token1": TOKEN1, "fee": 3000, "tickSpacing": 60,
            "hooks": "0x0000000000000000000000000000000000000000",
            "is_v3": False, "is_v4": True, "usd_volume": 5000.0,
        },
    }


def _v2_sync_log(reserve0: int, reserve1: int, block_number: int = 100):
    data = reserve0.to_bytes(32, "big").hex() + reserve1.to_bytes(32, "big").hex()
    return {
        "address": V2_POOL,
        "topics": [V2_SYNC_TOPIC],
        "data": "0x" + data,
        "blockNumber": hex(block_number),
        "transactionHash": "0x" + "11" * 32,
        "logIndex": "0x0",
    }


def _v3_swap_log(sqrt_price_x96: int, block_number: int = 100):
    amount0 = (0).to_bytes(32, "big")
    amount1 = (0).to_bytes(32, "big")
    sqrt_p = sqrt_price_x96.to_bytes(32, "big")
    liquidity = (10**18).to_bytes(32, "big")
    tick = (0).to_bytes(32, "big")
    data = amount0 + amount1 + sqrt_p + liquidity + tick
    return {
        "address": V3_POOL,
        "topics": [V3_SWAP_TOPICS[0]],
        "data": "0x" + data.hex(),
        "blockNumber": hex(block_number),
        "transactionHash": "0x" + "22" * 32,
        "logIndex": "0x0",
    }


def _v4_swap_log(sqrt_price_x96: int, block_number: int = 100):
    amount0 = (0).to_bytes(32, "big", signed=True)
    amount1 = (0).to_bytes(32, "big", signed=True)
    sqrt_p = sqrt_price_x96.to_bytes(32, "big")
    liquidity = (10**18).to_bytes(32, "big")
    tick = (0).to_bytes(32, "big", signed=True)
    fee = (3000).to_bytes(32, "big")
    data = amount0 + amount1 + sqrt_p + liquidity + tick + fee
    sender_topic = "0x" + "00" * 12 + "ab" * 20
    return {
        "address": V4_POOL_MANAGER,
        "topics": [V4_SWAP_TOPIC, V4_POOL_ID, sender_topic],
        "data": "0x" + data.hex(),
        "blockNumber": hex(block_number),
        "transactionHash": "0x" + "33" * 32,
        "logIndex": "0x0",
    }


def test_classify_log_venue():
    assert classify_log_venue(_v2_sync_log(1, 1)) == "v2_sync"
    assert classify_log_venue(_v3_swap_log(2**96)) == "v3"
    assert classify_log_venue(_v4_swap_log(2**96)) == "v4"
    assert classify_log_venue({"topics": ["0xdeadbeef"]}) is None
    assert classify_log_venue({"topics": []}) is None


def test_v2_sync_updates_price_and_reserves():
    store = PoolStateStore(_watchlist())
    log = _v2_sync_log(reserve0=1000 * 10**18, reserve1=4000 * 10**18)
    state = store.update_from_log(log, received_monotonic_ns=1)
    assert state is not None
    assert state.venue == "v2"
    assert state.price == 4.0  # r1/r0
    assert state.reserve0 == 1000 * 10**18
    assert state.reserve1 == 4000 * 10**18
    assert state.block_number == 100
    assert store.states[V2_POOL].update_count == 1


def test_v3_swap_updates_price_from_sqrt_price():
    store = PoolStateStore(_watchlist())
    sqrt_p = 2 * (2**96)  # price = (sqrtP / 2**96)**2 = 4.0
    log = _v3_swap_log(sqrt_price_x96=sqrt_p)
    state = store.update_from_log(log, received_monotonic_ns=1)
    assert state is not None
    assert state.venue == "v3"
    assert abs(state.price - 4.0) < 1e-9
    assert state.sqrt_price_x96 == sqrt_p
    assert state.liquidity == 10**18


def test_v4_swap_updates_price_and_resolves_pool_by_pool_id():
    store = PoolStateStore(_watchlist())
    sqrt_p = 3 * (2**96)  # price = 9.0
    log = _v4_swap_log(sqrt_price_x96=sqrt_p)
    state = store.update_from_log(log, received_monotonic_ns=1)
    assert state is not None
    assert state.venue == "v4"
    assert state.pool == V4_POOL_ID
    assert abs(state.price - 9.0) < 1e-9
    assert state.liquidity == 10**18


def test_v4_swap_unknown_pool_id_is_skipped_not_crashed():
    store = PoolStateStore(_watchlist())
    log = _v4_swap_log(sqrt_price_x96=2 * (2**96))
    log["topics"][1] = "0x" + "ff" * 32  # not on the watchlist
    state = store.update_from_log(log, received_monotonic_ns=1)
    assert state is None
    assert store.skipped_unknown_pool == 1


def test_unknown_pool_address_is_skipped_not_crashed():
    store = PoolStateStore(_watchlist())
    log = _v2_sync_log(1000, 4000)
    log["address"] = "0x" + "99" * 20
    state = store.update_from_log(log, received_monotonic_ns=1)
    assert state is None
    assert store.skipped_unknown_pool == 1


def test_undecodable_topic_is_skipped_not_crashed():
    store = PoolStateStore(_watchlist())
    log = {"address": V2_POOL, "topics": ["0x" + "00" * 32], "data": "0x", "blockNumber": "0x1"}
    state = store.update_from_log(log, received_monotonic_ns=1)
    assert state is None
    assert store.skipped_undecodable == 1


def test_last_seen_block_tracks_max():
    store = PoolStateStore(_watchlist())
    store.update_from_log(_v2_sync_log(1000, 4000, block_number=100), received_monotonic_ns=1)
    store.update_from_log(_v3_swap_log(2 * 2**96, block_number=105), received_monotonic_ns=2)
    store.update_from_log(_v2_sync_log(1000, 4001, block_number=103), received_monotonic_ns=3)
    assert store.last_seen_block == 105


# ---- R18-C3 (H3): (block, logIndex) monotonic guard ----

def _v2_sync_log_with_index(
    reserve0: int, reserve1: int, block_number: int, log_index: int, tx_hash: Optional[str] = None
) -> dict:
    log = _v2_sync_log(reserve0, reserve1, block_number=block_number)
    log["logIndex"] = hex(log_index)
    if tx_hash is not None:
        log["transactionHash"] = tx_hash
    return log


def test_older_block_never_overwrites_newer_state():
    store = PoolStateStore(_watchlist())
    store.update_from_log(_v2_sync_log(1000, 4000, block_number=105), received_monotonic_ns=1)
    # A stale/out-of-order redelivery of an OLDER block must not roll price backwards.
    state = store.update_from_log(_v2_sync_log(1000, 9999, block_number=100), received_monotonic_ns=2)
    assert state is None
    assert store.skipped_stale_out_of_order == 1
    assert store.states[V2_POOL].block_number == 105
    assert store.states[V2_POOL].price == 4.0  # unchanged from the block-105 update


def test_same_block_older_log_index_never_overwrites_newer_state():
    store = PoolStateStore(_watchlist())
    store.update_from_log(_v2_sync_log_with_index(1000, 4000, block_number=100, log_index=5), received_monotonic_ns=1)
    state = store.update_from_log(_v2_sync_log_with_index(1000, 9999, block_number=100, log_index=2), received_monotonic_ns=2)
    assert state is None
    assert store.skipped_stale_out_of_order == 1
    assert store.states[V2_POOL].price == 4.0


def test_same_block_newer_log_index_does_overwrite():
    store = PoolStateStore(_watchlist())
    store.update_from_log(_v2_sync_log_with_index(1000, 4000, block_number=100, log_index=2), received_monotonic_ns=1)
    state = store.update_from_log(_v2_sync_log_with_index(1000, 9999, block_number=100, log_index=5), received_monotonic_ns=2)
    assert state is not None
    assert store.skipped_stale_out_of_order == 0
    assert store.states[V2_POOL].price == 9.999


def test_exact_duplicate_log_is_treated_as_stale_not_reapplied():
    store = PoolStateStore(_watchlist())
    log = _v2_sync_log_with_index(1000, 4000, block_number=100, log_index=2)
    store.update_from_log(log, received_monotonic_ns=1)
    state = store.update_from_log(dict(log), received_monotonic_ns=2)
    assert state is None
    assert store.skipped_stale_out_of_order == 1
    assert store.states[V2_POOL].update_count == 1


def _v2_swap_log(
    amount0_in: int, amount1_in: int, amount0_out: int, amount1_out: int,
    block_number: int = 100, log_index: int = 1, tx_hash: str = "0x" + "11" * 32,
):
    data = (
        amount0_in.to_bytes(32, "big").hex()
        + amount1_in.to_bytes(32, "big").hex()
        + amount0_out.to_bytes(32, "big").hex()
        + amount1_out.to_bytes(32, "big").hex()
    )
    return {
        "address": V2_POOL,
        "topics": [V2_SWAP_TOPIC, "0x" + "aa" * 32, "0x" + "bb" * 32],
        "data": "0x" + data,
        "blockNumber": hex(block_number),
        "transactionHash": tx_hash,
        "logIndex": hex(log_index),
    }


def test_v2_swap_inherits_reserves_from_sync():
    store = PoolStateStore(_watchlist())
    sync_log = _v2_sync_log_with_index(
        reserve0=1000 * 10**18, reserve1=4000 * 10**18, block_number=100, log_index=0
    )
    sync_state = store.update_from_log(sync_log, received_monotonic_ns=1)
    assert sync_state is not None
    assert sync_state.reserve0 == 1000 * 10**18
    assert sync_state.reserve1 == 4000 * 10**18

    # Swap 1 in same tx, log_index=1
    swap_log1 = _v2_swap_log(
        amount0_in=10 * 10**18, amount1_in=0,
        amount0_out=0, amount1_out=39 * 10**18,
        block_number=100, log_index=1,
    )
    swap_state1 = store.update_from_log(swap_log1, received_monotonic_ns=2)
    assert swap_state1 is not None
    assert swap_state1.venue == "v2"
    assert store.states[V2_POOL].reserve0 == 1000 * 10**18
    assert store.states[V2_POOL].reserve1 == 4000 * 10**18

    # Swap 2 consecutive in same block, log_index=2
    swap_log2 = _v2_swap_log(
        amount0_in=5 * 10**18, amount1_in=0,
        amount0_out=0, amount1_out=19 * 10**18,
        block_number=100, log_index=2,
    )
    swap_state2 = store.update_from_log(swap_log2, received_monotonic_ns=3)
    assert swap_state2 is not None
    assert store.states[V2_POOL].reserve0 == 1000 * 10**18
    assert store.states[V2_POOL].reserve1 == 4000 * 10**18

    # Subsequent Sync in same block, log_index=3 overwrites reserves
    sync_log2 = _v2_sync_log_with_index(
        reserve0=1015 * 10**18, reserve1=3942 * 10**18, block_number=100, log_index=3
    )
    sync_state2 = store.update_from_log(sync_log2, received_monotonic_ns=4)
    assert sync_state2 is not None
    assert sync_state2.reserve0 == 1015 * 10**18
    assert sync_state2.reserve1 == 3942 * 10**18
    assert store.states[V2_POOL].reserve0 == 1015 * 10**18
    assert store.states[V2_POOL].reserve1 == 3942 * 10**18


def test_v2_swap_without_prior_sync_reserves_are_none():
    store = PoolStateStore(_watchlist())
    swap_log = _v2_swap_log(
        amount0_in=10 * 10**18, amount1_in=0,
        amount0_out=0, amount1_out=39 * 10**18,
        block_number=100, log_index=1,
    )
    swap_state = store.update_from_log(swap_log, received_monotonic_ns=1)
    assert swap_state is not None
    assert swap_state.venue == "v2"
    assert swap_state.reserve0 is None
    assert swap_state.reserve1 is None


def test_v2_swap_cross_block_reserves_are_none():
    store = PoolStateStore(_watchlist())
    tx_hash = "0x" + "11" * 32
    # Sync in block 100
    sync_log = _v2_sync_log_with_index(
        reserve0=1000 * 10**18, reserve1=4000 * 10**18, block_number=100, log_index=1, tx_hash=tx_hash
    )
    store.update_from_log(sync_log, received_monotonic_ns=1)

    # Swap in block 101 with same tx_hash
    swap_log = _v2_swap_log(
        amount0_in=10 * 10**18, amount1_in=0,
        amount0_out=0, amount1_out=39 * 10**18,
        block_number=101, log_index=2, tx_hash=tx_hash,
    )
    swap_state = store.update_from_log(swap_log, received_monotonic_ns=2)
    assert swap_state is not None
    assert swap_state.reserve0 is None
    assert swap_state.reserve1 is None


def test_v2_swap_different_tx_lost_sync_reserves_are_none():
    store = PoolStateStore(_watchlist())
    # Sync in tx1
    sync_log = _v2_sync_log_with_index(
        reserve0=1000 * 10**18, reserve1=4000 * 10**18, block_number=100, log_index=1, tx_hash="0x" + "11" * 32
    )
    store.update_from_log(sync_log, received_monotonic_ns=1)

    # Swap in tx2 (Sync for tx2 was missed/lost)
    swap_log = _v2_swap_log(
        amount0_in=10 * 10**18, amount1_in=0,
        amount0_out=0, amount1_out=39 * 10**18,
        block_number=100, log_index=2, tx_hash="0x" + "22" * 32,
    )
    swap_state = store.update_from_log(swap_log, received_monotonic_ns=2)
    assert swap_state is not None
    assert swap_state.reserve0 is None
    assert swap_state.reserve1 is None


def test_v2_swap_out_of_order_reserves_are_none():
    store = PoolStateStore(_watchlist())
    tx_hash = "0x" + "11" * 32
    # Sync at log_index=5
    sync_log = _v2_sync_log_with_index(
        reserve0=1000 * 10**18, reserve1=4000 * 10**18, block_number=100, log_index=5, tx_hash=tx_hash
    )
    store.update_from_log(sync_log, received_monotonic_ns=1)

    # Out of order Swap at log_index=3 (smaller than Sync)
    swap_log = _v2_swap_log(
        amount0_in=10 * 10**18, amount1_in=0,
        amount0_out=0, amount1_out=39 * 10**18,
        block_number=100, log_index=3, tx_hash=tx_hash,
    )
    # If store treats it as stale or updates it, reserve must not inherit
    swap_state = store.update_from_log(swap_log, received_monotonic_ns=2)
    if swap_state is not None:
        assert swap_state.reserve0 is None
        assert swap_state.reserve1 is None


def test_v2_swap_same_tx_normal_inheritance():
    store = PoolStateStore(_watchlist())
    tx_hash = "0x" + "11" * 32
    sync_log = _v2_sync_log_with_index(
        reserve0=1000 * 10**18, reserve1=4000 * 10**18, block_number=100, log_index=1, tx_hash=tx_hash
    )
    store.update_from_log(sync_log, received_monotonic_ns=1)

    swap_log = _v2_swap_log(
        amount0_in=10 * 10**18, amount1_in=0,
        amount0_out=0, amount1_out=39 * 10**18,
        block_number=100, log_index=2, tx_hash=tx_hash,
    )
    swap_state = store.update_from_log(swap_log, received_monotonic_ns=2)
    assert swap_state is not None
    assert swap_state.reserve0 == 1000 * 10**18
    assert swap_state.reserve1 == 4000 * 10**18
    assert swap_state.reserve_source_tx == tx_hash
    assert swap_state.reserve_source_log_index == 1





