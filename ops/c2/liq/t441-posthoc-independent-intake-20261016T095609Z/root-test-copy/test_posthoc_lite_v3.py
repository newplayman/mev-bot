import unittest

import posthoc_lite_v3 as p


def word(n):
    return n.to_bytes(32, "big")


def calldata(max_block=108, min_profit=1, deadline=2000, quote=None):
    quote = quote or p.WETH
    quote_word = bytes(12) + bytes.fromhex(quote[2:])
    tuple_head = word(192) + quote_word + word(100) + word(min_profit) + word(deadline) + word(max_block)
    return "0x" + (p.SELECTOR + word(32) + tuple_head + word(0)).hex()


def candidate(**extra):
    row = {"schema_version": "t421.posthoc-lite.input.v1", "event_id": "sample-1", "kind": "would_send",
           "would_send": True, "block_number": 100, "calldata_kind": "final_unsigned",
           "final_unsigned_calldata": calldata()}
    row.update(extra)
    return row


def response(req, result=None, error=None, response_id=None):
    out = {"jsonrpc": "2.0", "id": req["id"] if response_id is None else response_id}
    if error is not None: out["error"] = error
    else: out["result"] = result
    return out


class Queue:
    def __init__(self, entries): self.entries, self.requests = list(entries), []
    def __call__(self, req):
        self.requests.append(req)
        item = self.entries.pop(0)
        return item(req) if callable(item) else response(req, result=item)


class PosthocLiteTests(unittest.TestCase):
    def test_missing_fields_become_unknown_and_list_rebuild_dependencies(self):
        got = p.prepare({"would_send": True, "block_number": 100, "calldata_kind": "final_unsigned"}, 7)
        self.assertEqual(got["status"], "UNKNOWN")
        self.assertEqual(set(got["missing_fields"]), {"final_unsigned_calldata", "route", "pool_key", "amount_in_wei", "deadline", "max_block_number"})

    def test_missing_field_list_reports_only_absent_rebuild_inputs(self):
        row = {"would_send": True, "block_number": 100, "calldata_kind": "final_unsigned",
               "route": ["a", "b"], "amount_in_wei": "1", "deadline": 2000, "max_block_number": 108}
        got = p.prepare(row, 8)
        self.assertEqual(got["status"], "UNKNOWN")
        self.assertEqual(got["missing_fields"], ["final_unsigned_calldata", "pool_key"])

    def test_schema_kind_is_a_marker_and_non_objects_are_ignored(self):
        self.assertTrue(p.is_would_send({"kind": "would_send"}))
        self.assertFalse(p.is_would_send(["not", "an", "object"]))

    def test_nested_signed_material_field_is_rejected_without_echo(self):
        row = candidate(route=[{"signature": "SYNTHETIC_SENTINEL"}])
        got = p.prepare(row, 9)
        self.assertEqual(got["missing_fields"], ["unsigned_only_input"])
        self.assertNotIn("SYNTHETIC_SENTINEL", repr(got))

    def test_v31c_extend_is_not_relabelled_would_send(self):
        self.assertFalse(p.is_would_send({"chain_action": "Extend", "submit_attempts": 0, "cycle_found": True}))
        self.assertTrue(p.is_would_send({"chain_action": "would-send"}))

    def test_calldata_fixed_owner_target_value_minprofit_and_n_minus_one(self):
        prepared = p.prepare(candidate(), 1)
        self.assertEqual(prepared["status"], "READY")
        self.assertEqual((prepared["call_block"], prepared["from"], prepared["to"], prepared["value_wei"], prepared["min_profit_wei"]),
                         (99, p.OWNER, p.TARGET, "0", "1"))
        q = Queue([{"timestamp": "0x3e8"}, "0x"])
        client = p.RpcClient("http://127.0.0.1:8547", q)
        out = p.call_one(client, prepared, False)
        call = q.requests[1]
        self.assertEqual((out["status"], out["call_block"]), ("SUCCESS", 99))
        self.assertEqual(call["method"], "eth_call")
        self.assertEqual(call["params"][1], "0x63")
        self.assertEqual(call["params"][0], {"from": p.OWNER, "to": p.TARGET, "value": "0x0", "data": candidate()["final_unsigned_calldata"]})
        self.assertEqual(out["eth_call_event_observability"], "NOT_OBSERVABLE_FROM_ETH_CALL")
        self.assertIsNone(out["gross_profit_weth_wei"])
        self.assertIsNone(out["net_profit_wei"])

    def test_expired_max_block_is_stale_not_rewritten(self):
        got = p.prepare(candidate(final_unsigned_calldata=calldata(max_block=98)), 1)
        self.assertEqual((got["status"], got["max_block_number"], got["call_block"]), ("STALE", 98, 99))

    def test_non_one_minprofit_rejected(self):
        self.assertEqual(p.prepare(candidate(final_unsigned_calldata=calldata(min_profit=2)), 1)["reason"], "calldata_min_profit_not_1")

    def test_revert_reason_is_separate_from_success_and_profit(self):
        raw_reason = b"MIN_OUT"
        revert_data = bytes.fromhex("08c379a0") + word(32) + word(len(raw_reason)) + raw_reason + bytes(32-len(raw_reason))
        q = Queue([{"timestamp": "0x3e8"}, lambda req: response(req, error={"code": 3, "message": "execution reverted", "data": "0x" + revert_data.hex()})])
        out = p.call_one(p.RpcClient("http://127.0.0.1:8547", q), p.prepare(candidate(), 1), False)
        self.assertEqual((out["status"], out["revert_reason"]), ("REVERT", "MIN_OUT"))
        self.assertIsNone(out["net_profit_wei"])

    def test_rpc_response_id_mismatch_is_rejected(self):
        q = Queue([lambda req: response(req, result="0x1237", response_id=req["id"] + 1)])
        with self.assertRaises(p.RpcProtocolError): p.RpcClient("http://127.0.0.1:8547", q).call("eth_chainId", [])

    def test_rpc_send_method_and_non_allowlisted_host_are_rejected_before_transport(self):
        q = Queue([]); client = p.RpcClient("http://127.0.0.1:8547", q)
        with self.assertRaises(p.InputError): client.call("eth_sendRawTransaction", ["0x"])
        self.assertEqual(q.requests, [])
        with self.assertRaises(p.InputError): p.RpcClient("http://example.invalid:8547")

    def test_health_requires_chain_4663_synced_false_and_fresh_head(self):
        q = Queue(["0x1237", False, {"timestamp": "0x3d4"}])
        health = p.RpcClient("http://127.0.0.1:8547", q).health(now=1000)
        self.assertEqual(health["chain_id"], 4663)
        self.assertEqual(health["head_age_seconds"], 20)

    def test_eth_simulate_event_is_separate_and_profit_is_weth_wei(self):
        profit = 123456
        data = "0x" + (word(0) + word(0) + word(profit)).hex()
        sim = {"blocks": [{"calls": [{"logs": [{"address": p.TARGET, "topics": [p.ARB_EXECUTED_TOPIC], "data": data}]}]}]}
        self.assertEqual(p.event_profit(sim), {"status": "FOUND", "profit_wei": str(profit)})
        self.assertEqual(p.event_profit({"calls": [{"logs": []}]}), {"status": "NOT_FOUND", "profit_wei": None})
        self.assertEqual(p.event_profit({"calls": [{}]}), {"status": "UNOBSERVABLE", "profit_wei": None})

    def test_real_denominators_thresholds_and_degenerate_exclusion(self):
        rows = ([{"tier": "A", "status": "SUCCESS"}] +
                [{"tier": "B", "status": "SUCCESS"}] * 7 +
                [{"tier": "B", "status": "REVERT"}] * 3)
        got = p.rate_summary(rows, 5)
        self.assertEqual(got["tiers"]["A"]["status"], "DEGENERATE")
        self.assertEqual(got["tiers"]["B"]["n"], 10)
        self.assertEqual(got["tiers"]["B"]["status"], "PASS")
        self.assertEqual(got["total"]["n"], 10)
        self.assertAlmostEqual(got["total"]["success_rate"], .7)
        fail = p.rate_summary([{"status":"SUCCESS"}] * 6 + [{"status":"REVERT"}] * 4, 5)
        self.assertEqual((fail["total"]["n"], fail["total"]["status"]), (10, "FAIL"))
        empty = p.rate_summary([], 5)
        self.assertEqual((empty["total"]["n"], empty["total"]["status"], empty["total"]["success_rate"]), (0, "UNKNOWN", None))


if __name__ == "__main__": unittest.main(verbosity=2)
