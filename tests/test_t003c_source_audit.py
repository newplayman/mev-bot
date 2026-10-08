import unittest

from tools.t003c_source_audit import AuditError, SourceSnapshot, compare_snapshots


def log(index=0, data="0xaabb"):
    return {"blockHash": "0x" + "ab" * 32,
            "transactionHash": "0x" + "cd" * 32,
            "logIndex": hex(index), "topics": ["0x" + "ef" * 32], "data": data}


def snapshot(source, logs, *, complete=True, cutoff=51666928, page_count=1, request_ids=None):
    return SourceSnapshot(source, logs, complete, cutoff, 51666919, 51666928,
                          page_count, [source + "-req-1"] if request_ids is None else request_ids)


class SourceAuditTests(unittest.TestCase):
    def test_equal_logs_match_despite_hex_case_and_order(self):
        a = log(2)
        b = log(2)
        b["blockHash"] = b["blockHash"].upper().replace("0X", "0x")
        result = compare_snapshots(snapshot("blockscout", [a]),
                                   snapshot("public_rpc", [b]),
                                   from_block=51666919, to_block=51666928)
        self.assertEqual(result["status"], "MATCH")
        self.assertEqual(result["sha256"]["blockscout"], result["sha256"]["public_rpc"])
        self.assertFalse(result["union_used"])

    def test_data_mismatch_fails_and_reports_identity(self):
        result = compare_snapshots(snapshot("blockscout", [log(data="0xaa")]),
                                   snapshot("public_rpc", [log(data="0xbb")]),
                                   from_block=51666919, to_block=51666928)
        self.assertEqual(result["status"], "MISMATCH")
        self.assertEqual(len(result["mismatches"]), 1)

    def test_empty_responses_are_valid_only_with_explicit_completeness_and_ledger(self):
        a, b = snapshot("blockscout", []), snapshot("public_rpc", [])
        self.assertEqual(compare_snapshots(a, b, from_block=51666919,
                                           to_block=51666928)["status"], "MATCH")
        with self.assertRaisesRegex(AuditError, "completeness"):
            compare_snapshots(snapshot("blockscout", [], complete=False), b,
                              from_block=51666919, to_block=51666928)
        with self.assertRaisesRegex(AuditError, "request IDs"):
            compare_snapshots(snapshot("blockscout", [], request_ids=[]), b,
                              from_block=51666919, to_block=51666928)

    def test_cutoff_range_pagination_and_duplicates_are_guarded(self):
        with self.assertRaisesRegex(AuditError, "cutoff"):
            compare_snapshots(snapshot("blockscout", [], cutoff=51666927),
                              snapshot("public_rpc", []), from_block=51666919,
                              to_block=51666928)
        with self.assertRaisesRegex(AuditError, "pagination"):
            compare_snapshots(snapshot("blockscout", [], page_count=0),
                              snapshot("public_rpc", []), from_block=51666919,
                              to_block=51666928)
        with self.assertRaisesRegex(AuditError, "duplicate"):
            compare_snapshots(snapshot("blockscout", [log(), log()]),
                              snapshot("public_rpc", [log()]), from_block=51666919,
                              to_block=51666928)

    def test_log_index_is_canonicalized(self):
        a, b = log(15), log(15)
        a["logIndex"], b["logIndex"] = 15, "0x000f"
        self.assertEqual(compare_snapshots(snapshot("blockscout", [a]),
                                           snapshot("public_rpc", [b]),
                                           from_block=51666919,
                                           to_block=51666928)["status"], "MATCH")


if __name__ == "__main__":
    unittest.main()
