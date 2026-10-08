import importlib.util
import pathlib
import unittest


SOURCE = pathlib.Path(__file__).with_name("collector_readonly.py")
SPEC = importlib.util.spec_from_file_location("feed_shadow_live_collector", SOURCE)
assert SPEC and SPEC.loader
collector = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(collector)


class StartupSubscriptionTests(unittest.TestCase):
    def test_start_metadata_preserves_full_whitelist_pool_type_denominators(self):
        meta = {
            "pool_whitelist_sha256": "a" * 64,
            "watchlist_sha256": "b" * 64,
            "intersection_total": 2,
            "capture_scope": "full_whitelist",
            "total_whitelist": 3,
            "unknown_watchlist_metadata": 1,
            "v2v3_count": 1,
            "v4_count": 1,
            "v2v3_addresses": ["0x" + "11" * 20],
            "v4_pool_ids": ["0x" + "22" * 32],
        }
        start = collector.start_input_metadata(meta)
        self.assertEqual(start["v2v3_addresses"], meta["v2v3_addresses"])
        self.assertEqual(start["v4_pool_ids"], meta["v4_pool_ids"])
        self.assertEqual(start["capture_scope"], "full_whitelist")

    def test_new_heads_first_and_burst_is_bounded_at_eight(self):
        meta = {
            "v2v3_addresses": ["0x" + "11" * 20],
            "v4_pool_ids": ["0x" + f"{i:064x}" for i in range(3000)],
        }
        requests = collector.build_node_subscriptions(meta)
        self.assertEqual(requests[0], (1, "newHeads", ["newHeads"]))
        self.assertEqual(len(requests), 8)
        self.assertEqual(requests[-1][1], "v4_logs_chunk_5")

    def test_oversized_subscription_set_fails_closed(self):
        meta = {
            "v2v3_addresses": ["0x" + "11" * 20],
            "v4_pool_ids": ["0x" + f"{i:064x}" for i in range(3001)],
        }
        with self.assertRaisesRegex(ValueError, "exceeds bounded burst 8"):
            collector.build_node_subscriptions(meta)


if __name__ == "__main__":
    unittest.main()
