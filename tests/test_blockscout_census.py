import unittest

from research.base.blockscout_census import Page, compare_sources, scan_cursor_pages


def log(tx, index="0x0", block="0xblock"):
    return {"transactionHash": tx, "logIndex": index, "blockHash": block,
            "blockNumber": "0x10", "topics": ["0xtopic"], "data": "0x"}


class CensusPaginationTests(unittest.TestCase):
    def test_v2_cursor_pages_keep_request_ids_and_prove_exhaustion(self):
        responses = iter([
            Page([log("0xtx1")], {"block_number": 16, "index": 0, "items_count": 50}, "req-1", "blockscout_v2"),
            Page([log("0xtx2")], None, "req-2", "blockscout_v2"),
        ])
        proof = scan_cursor_pages(source="blockscout_v2", address="0xabc", start_block=16,
                                  cutoff_block=16, fetch_page=lambda _a, _c: next(responses))
        self.assertTrue(proof.complete)
        self.assertEqual(proof.stop_reason, "cursor_exhausted")
        self.assertEqual([p["request_id"] for p in proof.pages], ["req-1", "req-2"])
        self.assertEqual(len(proof.unique_logs), 2)

    def test_dispute_is_reported_without_unioning_sources(self):
        a = scan_cursor_pages(source="a", address="0xabc", start_block=1, cutoff_block=1,
            fetch_page=lambda *_: Page([log("0xa")], None, "a1", "a"))
        b = scan_cursor_pages(source="b", address="0xabc", start_block=1, cutoff_block=1,
            fetch_page=lambda *_: Page([log("0xb")], None, "b1", "b"))
        result = compare_sources(a, b)
        self.assertEqual(result["status"], "dispute")
        self.assertFalse(result["combined_as_complete"])

    def test_repeated_cursor_stops_as_incomplete(self):
        cursor = {"block_number": 20, "index": 1, "items_count": 50}
        calls = iter([Page([log("0xa")], cursor, "r1", "v2"), Page([log("0xb")], cursor, "r2", "v2")])
        proof = scan_cursor_pages(source="v2", address="0xabc", start_block=1, cutoff_block=20,
                                  fetch_page=lambda *_: next(calls))
        self.assertFalse(proof.complete)
        self.assertEqual(proof.stop_reason, "cursor_cycle")


if __name__ == "__main__":
    unittest.main()
