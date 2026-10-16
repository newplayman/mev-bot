import unittest

import posthoc_lite_t432 as p


def word(n):
    return n.to_bytes(32, "big")


def sample_leg():
    return {"venue": 3, "pool": "0x1111111111111111111111111111111111111111",
            "pool_key": "0x01020304", "token_in": p.WETH,
            "token_out": "0x2222222222222222222222222222222222222222",
            "zero_for_one": True, "sqrt_price_limit_x96": 123456,
            "min_out_wei": 987654321}


def calldata(max_block=108, min_profit=1, deadline=2000, quote=None, legs=None):
    quote = quote or p.WETH
    return p.encode_plan({"legs": [] if legs is None else legs, "quote_token": quote,
                          "amount_in_wei": 100, "min_profit_wei": min_profit,
                          "deadline": deadline, "max_block_number": max_block})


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
        self.assertEqual(set(got["missing_fields"]), {"final_unsigned_calldata", "route", "pool_key", "quote_token", "amount_in_wei", "min_profit_wei", "deadline", "max_block_number"})

    def test_missing_field_list_reports_only_absent_rebuild_inputs(self):
        row = {"would_send": True, "block_number": 100, "calldata_kind": "final_unsigned",
               "route": ["a", "b"], "amount_in_wei": "1", "deadline": 2000, "max_block_number": 108}
        got = p.prepare(row, 8)
        self.assertEqual(got["status"], "UNKNOWN")
        self.assertEqual(set(got["missing_fields"]), {"final_unsigned_calldata", "pool_key", "quote_token", "min_profit_wei", "route[0].leg_object", "route[1].leg_object"})

    def test_complete_rebuild_fields_do_not_guess_without_frozen_encoder(self):
        row = {"would_send": True, "block_number": 100, "calldata_kind": "final_unsigned",
               "route": [sample_leg()], "quote_token": p.WETH, "amount_in_wei": 100,
               "min_profit_wei": 20_000_000_000_000, "deadline": 2000, "max_block_number": 108}
        got = p.prepare(row, 8)
        self.assertEqual(got["status"], "UNKNOWN")
        self.assertEqual(got["reason"], "calldata_reconstruction_unavailable")
        self.assertEqual(got["missing_fields"], ["final_unsigned_calldata", "frozen_encoder_module"])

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

    def test_final_minprofit_two_e13_is_patched_to_one_and_other_abi_words_are_unchanged(self):
        original = calldata(min_profit=20_000_000_000_000, legs=[sample_leg(), sample_leg() | {"venue": 4}])
        row = candidate(final_unsigned_calldata=original)
        prepared = p.prepare(row, 1)
        before = p.decode_plan(original)
        after = p.decode_plan(prepared["calldata"])
        expected = dict(before, min_profit_wei=1)
        self.assertEqual(prepared["status"], "READY")
        self.assertEqual(prepared["input_min_profit_wei"], "20000000000000")
        self.assertTrue(prepared["min_profit_patch_applied"])
        self.assertEqual(after, expected)
        patch_start = 4 + 32 + 3 * 32
        original_bytes = bytes.fromhex(original[2:])
        replay_bytes = bytes.fromhex(prepared["calldata"][2:])
        self.assertEqual(original_bytes[:patch_start], replay_bytes[:patch_start])
        self.assertEqual(original_bytes[patch_start + 32:], replay_bytes[patch_start + 32:])
        self.assertEqual(p.decode_plan(original)["legs"], [sample_leg(), sample_leg() | {"venue": 4}])
        self.assertEqual(p.decode_plan(prepared["calldata"])["legs"], before["legs"])
        self.assertEqual(row["final_unsigned_calldata"], original)

    def test_minprofit_one_patch_is_idempotent(self):
        original = calldata(min_profit=1, legs=[sample_leg()])
        replay, source_min_profit = p.replay_calldata_min_profit_one(original)
        self.assertEqual((replay, source_min_profit), (original, 1))

    def test_noncanonical_execute_arb_n_abi_is_rejected(self):
        raw = bytearray.fromhex(calldata(legs=[sample_leg()])[2:])
        raw[4:36] = word(64)
        with self.assertRaises(ValueError): p.decode_plan("0x" + raw.hex())
        raw = bytearray.fromhex(calldata(legs=[sample_leg()])[2:])
        raw.extend(bytes(32))
        with self.assertRaises(ValueError): p.decode_plan("0x" + raw.hex())
        raw = bytearray.fromhex(calldata(legs=[sample_leg()])[2:])
        array_table = 4 + 32 + 192 + 32
        leg_start = array_table + int.from_bytes(raw[array_table:array_table + 32], "big")
        raw[leg_start + 64:leg_start + 96] = word(224)
        with self.assertRaises(ValueError): p.decode_plan("0x" + raw.hex())
        raw = bytearray.fromhex(calldata(legs=[sample_leg()])[2:])
        raw[array_table:array_table + 32] = word(64)
        with self.assertRaises(ValueError): p.decode_plan("0x" + raw.hex())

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

    def test_three_success_three_unknown_main_rate_uses_every_would_send(self):
        rows = ([{"tier": "A", "status": "SUCCESS"}] * 3 +
                [{"tier": "A", "status": "UNKNOWN"}] * 3)
        total = p.rate_summary(rows)["total"]
        self.assertEqual((total["would_send_n"], total["verified_success_n"], total["unknown_n"]), (6, 3, 3))
        self.assertEqual(total["verified_success_rate"], .5)
        self.assertEqual(total["execution_success_rate"], 1.0)
        self.assertEqual(total["coverage_rate"], .5)
        self.assertEqual(total["decision"], "FAIL")

    def test_three_successes_are_reported_without_an_extra_min_n_gate(self):
        total = p.rate_summary([{"status": "SUCCESS"}] * 3)["total"]
        self.assertEqual((total["would_send_n"], total["verified_success_n"], total["decision"]), (3, 3, "PASS"))
        self.assertEqual(total["verified_success_rate"], 1.0)
        self.assertIn("statistical confidence is not claimed", total["uncertainty_note"])

    def test_zero_denominator_is_unknown(self):
        total = p.rate_summary([])["total"]
        self.assertEqual((total["would_send_n"], total["decision"]), (0, "UNKNOWN"))
        self.assertIsNone(total["verified_success_rate"])
        self.assertIsNone(total["execution_success_rate"])
        self.assertIsNone(total["coverage_rate"])

    def test_tier_grouping_does_not_remove_rows_from_total_denominator(self):
        rows = ([{"tier": "A", "status": "SUCCESS"}] * 3 +
                [{"tier": "B", "status": "UNKNOWN"}] * 3)
        summary = p.rate_summary(rows)
        self.assertEqual(summary["tiers"]["A"]["would_send_n"], 3)
        self.assertEqual(summary["tiers"]["B"]["would_send_n"], 3)
        self.assertEqual(summary["total"]["would_send_n"], 6)
        self.assertEqual(summary["total"]["verified_success_rate"], .5)


if __name__ == "__main__": unittest.main(verbosity=2)
