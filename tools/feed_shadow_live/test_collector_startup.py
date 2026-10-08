import importlib.util
import pathlib
import unittest


SOURCE = pathlib.Path(__file__).with_name("collector_readonly.py")
SPEC = importlib.util.spec_from_file_location("feed_shadow_live_collector", SOURCE)
assert SPEC and SPEC.loader
collector = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(collector)


class StartupSubscriptionTests(unittest.TestCase):
    def test_proc_stat_parser_handles_parentheses_in_comm(self):
        # Fields after comm begin with state (3), ppid (4), ... utime/stime (14/15).
        rest = ["S", "7", "0", "0", "0", "0", "0", "0", "0", "0", "0", "123", "45"]
        parsed = collector.parse_proc_stat("321 (rust mirror (worker)) " + " ".join(rest))
        self.assertEqual(parsed["pid"], 321)
        self.assertEqual(parsed["comm"], "rust mirror (worker)")
        self.assertEqual(parsed["ppid"], 7)
        self.assertGreater(parsed["cpu_total_s"], 0)

    def test_active_parent_and_collector_resources_are_sampled_from_proc(self):
        import os
        if not os.path.exists("/proc/self/stat"):
            self.skipTest("procfs is unavailable on this platform")
        sampled = collector.sample_process_resources(now_mono=100.0)
        self.assertEqual(sampled["collector_self"]["pid"], os.getpid())
        self.assertEqual(sampled["parent_mirror"]["pid"], os.getppid())
        self.assertIsInstance(sampled["collector_self"]["cpu_total_s"], float)
        self.assertIsInstance(sampled["collector_self"]["resident_bytes"], int)
        self.assertIsInstance(sampled["parent_mirror"]["cpu_total_s"], float)
        self.assertIsInstance(sampled["parent_mirror"]["resident_bytes"], int)
        self.assertIsNone(sampled["parent_mirror"]["maxrss_bytes"])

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


    def test_collector_initializes_resource_and_head_lag_metrics(self):
        import argparse
        args = argparse.Namespace(
            duration=10.0,
            p4_window_path="",
            sample_target=10,
            sample_skip_heads=1,
            max_rps=1.0,
            feed_host="127.0.0.1",
            node_ws_url="127.0.0.1:8548",
            node_http_url="http://127.0.0.1:8547",
            feed_port=443,
            feed_path="/",
            feed_tls=True,
            inputs_dir="",
            pool_whitelist_file="",
            watchlist_file="",
        )
        instance = collector.FeedStage0Collector(args)
        self.assertIsNone(instance.latest_head_lag_s)
        self.assertIsNone(instance.latest_head_number)
        self.assertIsNone(instance.latest_head_timestamp)


if __name__ == "__main__":
    unittest.main()
