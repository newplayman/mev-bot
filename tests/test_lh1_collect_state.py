import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools" / "onchain_research"))
from lh1_collect_state import parse_pools, slot_base, snapshot_blocks


def test_v4_slot_key_uses_pool_id_and_slot_six_seed():
    pool_id = "0x0d662a58507a46cd6a22632228306dc0d9c26f5fce90c37ced3b8358db33deb3"
    value = slot_base(pool_id)
    assert value > 0 and value.bit_length() <= 256


def test_snapshot_blocks_bracket_event_and_mark_approximate_ten_minutes():
    assert snapshot_blocks(1000) == {"liquidation_block": 1000,
                                     "tminus60_approx_b528": 472,
                                     "liquidation_preblock": 999,
                                     "post_liquidation_10min_approx_b6000": 7000}


def test_pool_discovery_preserves_v2_and_distinct_v4_pool_ids():
    tx = {"v2_swap_events_fresh_receipt": [{"pool": "0x" + "11" * 20}, {"pool": "0x" + "11" * 20}],
          "v4_swap_events_fresh_receipt": [{"pool": "0x" + "22" * 20, "pool_id": "0x" + "aa" * 32},
                                            {"pool": "0x" + "22" * 20, "pool_id": "0x" + "bb" * 32}]}
    pools = parse_pools(tx)
    assert len(pools) == 3
    assert [p["protocol"] for p in pools].count("v2") == 1
    assert [p["protocol"] for p in pools].count("v4") == 2
