import unittest

from research.base.blockscout_census import (Page, compare_sources, decode_swap,
                                            etherscan_page_fetcher, scan_cursor_pages,
                                            summarize_competition, v2_page_fetcher)


def log(tx, index="0x0", block="0xblock"):
    return {"transactionHash": tx, "logIndex": index, "blockHash": block,
            "blockNumber": "0x10", "address": "0xabc", "topics": ["0xtopic"], "data": "0x"}


def head_evidence(height):
    return {"provider": "blockscout_base", "request_id": "head-req", "height": height}


def cutoff_evidence(height):
    return {"provider": "blockscout_base", "request_id": "cutoff-req", "height": height,
            "hash": "0x" + "c" * 64}


class CensusPaginationTests(unittest.TestCase):
    def test_v2_adapter_preserves_full_cursor_and_pool_request_metadata(self):
        class Pool:
            def __init__(self): self.calls = []
            def get_blockscout_logs(self, chain, address, params, *, api, return_meta):
                self.calls.append((chain, address, params, api, return_meta))
                return {"body": {"items": [], "next_page_params": {
                            "block_number": 99, "index": 3, "items_count": 50}},
                        "provider": "blockscout_base", "request_id": "req-v2", "attempt_id": "att-v2"}
        pool = Pool()
        page = v2_page_fetcher(pool, "base", address="0xabc")("0xabc", None)
        self.assertEqual(page.next_cursor, {"block_number": 99, "index": 3, "items_count": 50})
        self.assertEqual(page.request_id, "req-v2")
        self.assertEqual(page.attempt_id, "att-v2")
        self.assertEqual(page.raw_response, {"items": [], "next_page_params": {
            "block_number": 99, "index": 3, "items_count": 50}})
        self.assertEqual(pool.calls[0][2], {})
        self.assertEqual(pool.calls[0][3:], ("v2", True))

    def test_etherscan_adapter_pages_capped_results(self):
        class Pool:
            def __init__(self): self.calls = []
            def get_blockscout_logs(self, chain, address, params, *, api, return_meta):
                self.calls.append(params)
                page_num = params["page"]
                result = [log("0x" + str(i)) for i in range(2)] if page_num == 1 else [log("0xlast")]
                return {"body": {"status": "1", "message": "OK", "result": result},
                        "provider": "blockscout_base", "request_id": f"req-{page_num}",
                        "attempt_id": f"att-{page_num}"}
        pool = Pool()
        fetch = etherscan_page_fetcher(pool, "base", address="0xabc", from_block=10,
                                       to_block=20, topic0="0xtopic", offset=2)
        first = fetch("0xabc", None)
        second = fetch("0xabc", first.next_cursor)
        self.assertEqual(first.next_cursor, {"page": 2, "offset": 2})
        self.assertIsNone(second.next_cursor)
        self.assertEqual(pool.calls[0]["fromBlock"], 10)
        self.assertEqual(pool.calls[1]["page"], 2)

    def test_v2_cursor_pages_keep_request_ids_and_prove_exhaustion(self):
        responses = iter([
            Page([log("0xtx1")], {"block_number": 16, "index": 0, "items_count": 50}, "req-1", "blockscout_v2"),
            Page([log("0xtx2")], None, "req-2", "blockscout_v2"),
        ])
        proof = scan_cursor_pages(source="blockscout_v2", address="0xabc", start_block=16,
                                  cutoff_block=16, indexed_head=16, cutoff_block_hash="0x" + "c" * 64,
                                  indexed_head_evidence=head_evidence(16), cutoff_evidence=cutoff_evidence(16),
                                  query_fingerprint="pair/topic",
                                  fetch_page=lambda _a, _c: next(responses))
        self.assertTrue(proof.complete)
        self.assertEqual(proof.stop_reason, "cursor_exhausted")
        self.assertEqual([p["request_id"] for p in proof.pages], ["req-1", "req-2"])
        self.assertEqual(len(proof.unique_logs), 2)

    def test_dispute_is_reported_without_unioning_sources(self):
        a = scan_cursor_pages(source="a", address="0xabc", start_block=1, cutoff_block=16,
            indexed_head=16, cutoff_block_hash="0x" + "c" * 64,
            indexed_head_evidence=head_evidence(16), cutoff_evidence=cutoff_evidence(16), query_fingerprint="same",
            fetch_page=lambda *_: Page([log("0xa", block="0x01")], None, "a1", "a"))
        b = scan_cursor_pages(source="b", address="0xabc", start_block=1, cutoff_block=16,
            indexed_head=16, cutoff_block_hash="0x" + "c" * 64,
            indexed_head_evidence=head_evidence(16), cutoff_evidence=cutoff_evidence(16), query_fingerprint="same",
            fetch_page=lambda *_: Page([log("0xb", index=0, block="0x01")], None, "b1", "b"))
        result = compare_sources(a, b)
        self.assertEqual(result["status"], "dispute")
        self.assertFalse(result["combined_as_complete"])

    def test_repeated_cursor_stops_as_incomplete(self):
        cursor = {"block_number": 20, "index": 1, "items_count": 50}
        calls = iter([Page([log("0xa")], cursor, "r1", "v2"), Page([log("0xb")], cursor, "r2", "v2")])
        proof = scan_cursor_pages(source="v2", address="0xabc", start_block=1, cutoff_block=20,
                                  indexed_head=20, cutoff_block_hash="0x" + "c" * 64,
                                  indexed_head_evidence=head_evidence(20), cutoff_evidence=cutoff_evidence(20),
                                  query_fingerprint="pair/topic",
                                  fetch_page=lambda *_: next(calls))
        self.assertFalse(proof.complete)
        self.assertEqual(proof.stop_reason, "cursor_cycle")

    def test_payload_conflict_for_same_identity_is_a_dispute(self):
        a = scan_cursor_pages(source="a", address="0xabc", start_block=1, cutoff_block=20,
            indexed_head=20, cutoff_block_hash="0x" + "c" * 64,
            indexed_head_evidence=head_evidence(20), cutoff_evidence=cutoff_evidence(20), query_fingerprint="same",
            fetch_page=lambda *_: Page([log("0xtx", index="0x1", block="0xb")], None, "a", "a"))
        b = scan_cursor_pages(source="b", address="0xabc", start_block=1, cutoff_block=20,
            indexed_head=20, cutoff_block_hash="0x" + "c" * 64,
            indexed_head_evidence=head_evidence(20), cutoff_evidence=cutoff_evidence(20), query_fingerprint="same",
            fetch_page=lambda *_: Page([log("0xtx", index=1, block="0xb") | {"data": "0x01"}], None, "b", "b"))
        result = compare_sources(a, b)
        self.assertEqual(result["status"], "dispute")
        self.assertEqual(result["payload_disagreements"], [["0xtx", 1, "0xb"]])

    def test_unverified_indexed_head_cannot_prove_completion_and_post_cutoff_is_excluded(self):
        proof = scan_cursor_pages(source="v2", address="0xabc", start_block=1, cutoff_block=10,
            indexed_head=None, query_fingerprint="same",
            fetch_page=lambda *_: Page([log("0xnew", block="0xc", index=12)], None, "r", "v2"))
        self.assertFalse(proof.complete)
        self.assertEqual(proof.stop_reason, "indexed_head_below_cutoff_or_unverified")
        self.assertEqual(len(proof.unique_logs), 0)
        self.assertEqual(len(proof.raw_pages[0]["logs"]), 1)

    def test_decode_keeps_unverified_profit_and_fee_fields_null(self):
        event_topic = "0x6abc2d6699315cdd965afdaa01e9bfd32b512397f6ed431a17b64af87b2c3555"
        address_topic = "0x" + "0" * 24 + "a" * 40
        words = [1, 2, 1, 128, 0]
        data = "0x" + "".join(f"{word:064x}" for word in words)
        row = decode_swap({"topics": [event_topic, address_topic, address_topic], "data": data,
                           "blockNumber": "0x10", "transactionHash": "0xtx", "logIndex": "0x1"},
                          pair="0xpair", token_in="0xin", token_out="0xout")
        self.assertEqual(row["amount_in_raw"], 1)
        self.assertEqual(row["amount_out_raw"], 1)
        self.assertIsNone(row["gross_profit_usd"])
        self.assertIsNone(row["total_fee_usd"])
        self.assertEqual(row["pnl_state"], "unpriced")

    def test_competition_summary_reports_sample_denominators(self):
        records = [
            {"tx_hash": "t1", "pair": "p1", "tx_from": "f1", "called_contract": "c1"},
            {"tx_hash": "t1", "pair": "p2", "tx_from": "f1", "called_contract": "c1"},
            {"tx_hash": "t2", "pair": "p3", "tx_from": "f2", "called_contract": "c2"},
        ]
        result = summarize_competition(records)
        self.assertEqual(result["sample_tx_count"], 2)
        self.assertEqual(result["batch_tx_count"], 1)
        self.assertEqual(result["batch_tx_share"], 0.5)
        self.assertEqual(result["by_tx_from"]["transaction_denominator"], 2)


if __name__ == "__main__":
    unittest.main()
