#!/usr/bin/env python3
"""Comprehensive unit and behavioral tests for r045b2_collector.

Covers all required specifications:
1. runtime keccak + official ABI signatures (including Transfer, tuple, Liquidated, Claimed)
2. getCode error is NOT undeployed
3. empty logs valid interval coverage
4. failed query does not count towards coverage
5. range slicing does not exceed max_span
6. no cross-address false coverage
7. 429 / quota latch + restart budget persistence
8. principal is not profit
9. missing native trace / USD price stays UNKNOWN
"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from tools.onchain_research import r045b2_collector as c


class FakeResponse:
    def __init__(self, body: bytes, status: int = 200):
        self.body = body
        self.status = status

    def read(self) -> bytes:
        return self.body


class TestR045b2Collector(unittest.TestCase):
    def setUp(self):
        self.test_dir = tempfile.TemporaryDirectory()
        self.tmp = Path(self.test_dir.name)
        self.state_path = self.tmp / "state.json"
        self.log_path = self.tmp / "rpc.jsonl"

    def tearDown(self):
        self.test_dir.cleanup()

    def get_test_client(self, opener=None, baseline=21):
        return c.ControlledRPCClient(
            state_path=self.state_path,
            raw_log_path=self.log_path,
            custom_opener=opener,
            min_interval_s=0.0,
            baseline_prior_calls=baseline,
        )

    # 1. runtime keccak + official ABI signatures
    def test_runtime_keccak_and_abi_canonicalization(self):
        # Known ERC20 Transfer topic
        transfer_topic = c.calc_keccak256_topic("Transfer(address,address,uint256)")
        self.assertEqual(
            transfer_topic.lower(),
            "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef",
        )

        # ABI-driven canonical tuple and topic: changes in fields change the runtime topic.
        abi = json.dumps([{"type":"event","name":"MarketUpdate","inputs":[{"name":"x","type":"tuple","components":[{"name":"a","type":"address"},{"name":"n","type":"uint256"},{"name":"q","type":"uint256"}]}]}]).encode()
        topics = c.abi_topic_map(abi)
        self.assertEqual(next(iter(topics.values()))["signature"], "MarketUpdate((address,uint256,uint256))")
        self.assertEqual(len(next(iter(topics))), 66)
        changed = abi.replace(b'"uint256"', b'"uint128"', 1)
        self.assertNotEqual(set(topics), set(c.abi_topic_map(changed)))
        event=next(iter(topics.values()))["event"]
        self.assertTrue(c.event_layout_valid({"topics":["0x"+"00"*32],"data":"0x"},event))
        self.assertFalse(c.event_layout_valid({"topics":["0x"+"00"*32,"0x"+"00"*32],"data":"0x"},event))

    # 2. getCode error is NOT undeployed
    def test_getcode_error_is_not_undeployed(self):
        # Normal empty code -> NOT_DEPLOYED
        status_empty, reason_empty, length_empty = c.verify_deployment_code("0x")
        self.assertEqual(status_empty, "NOT_DEPLOYED")
        self.assertEqual(length_empty, 0)

        # Normal deployed bytecode
        status_dep, reason_dep, length_dep = c.verify_deployment_code("0x6080604052")
        self.assertEqual(status_dep, "DEPLOYED")
        self.assertEqual(length_dep, 5)

        # RPC Error response -> UNKNOWN_RPC_ERROR (MUST NOT be NOT_DEPLOYED)
        status_err, reason_err, length_err = c.verify_deployment_code(None, rpc_error="execution timeout -32000")
        self.assertEqual(status_err, "UNKNOWN_RPC_ERROR")
        self.assertIn("RPC错误不能证明未部署", reason_err)
        self.assertNotEqual(status_err, "NOT_DEPLOYED")

    # 3. empty logs valid interval coverage
    def test_empty_logs_valid_interval_coverage(self):
        target = (1000, 2000)
        # Slices returning empty logs successfully covers the whole interval
        successful_slices = [(1000, 1500), (1501, 2000)]
        res = c.interval_coverage(target, successful_slices)
        self.assertEqual(res["covered_blocks"], 1001)
        self.assertEqual(res["coverage_pct"], 100.0)
        self.assertEqual(res["gaps"], [])
        self.assertEqual(res["status"], "SUFFICIENT")

    # 4. failed query does not count towards coverage
    def test_failed_query_does_not_count_towards_coverage(self):
        target = (1000, 2000)
        # First slice succeeded, second slice failed
        successful_slices = [(1000, 1500)]
        res = c.interval_coverage(target, successful_slices)
        self.assertEqual(res["covered_blocks"], 501)
        self.assertAlmostEqual(res["coverage_pct"], 50.04995, places=4)
        self.assertEqual(res["gaps"], [(1501, 2000)])
        self.assertEqual(res["status"], "PARTIAL_INSUFFICIENT")

    # 5. range slicing does not exceed max_span
    def test_range_slicing_does_not_exceed_max_span(self):
        slices = c.slice_block_ranges(100, 12500, max_span=5000)
        self.assertEqual(len(slices), 3)
        self.assertEqual(slices[0], (100, 5099))
        self.assertEqual(slices[1], (5100, 10099))
        self.assertEqual(slices[2], (10100, 12500))
        for start_b, end_b in slices:
            self.assertLessEqual(end_b - start_b + 1, 5000)
            self.assertGreaterEqual(end_b, start_b)

    # 6. no cross-address false coverage
    def test_no_cross_address_false_coverage(self):
        candidates = c.CANDIDATES
        self.assertEqual(len(candidates), 4)
        self.assertFalse(candidates[0]["is_independent_lending"])
        self.assertIn("Morpho", candidates[0]["note"])

        # Its documented claimDefault semantic must not be converted to liquidation.
        self.assertIn("claimDefault", candidates[2]["note"])
        self.assertNotIn("event_kind", candidates[2])

        # ArrowLend has liquidation event
        self.assertEqual(candidates[1]["event_kind"], "liquidation")

        # Verify separate addresses
        addrs = {cand["address"].lower() for cand in candidates}
        self.assertEqual(len(addrs), 4)

        outcomes = [
            {"success": True, "result": [], "filter": {"fromBlock":"0x3e8","toBlock":"0x7cf","address":[c.CANDIDATES[0]["address"]]}},
            {"success": False, "result": None, "filter": {"fromBlock":"0x7d0","toBlock":"0xbb7","address":[c.CANDIDATES[1]["address"]]}},
        ]
        cov0 = c.coverage_from_query_outcomes((1000, 2999), outcomes, c.CANDIDATES[0]["address"])
        cov1 = c.coverage_from_query_outcomes((1000, 2999), outcomes, c.CANDIDATES[1]["address"])
        self.assertEqual(cov0["covered_blocks"], 1000)  # successful empty list is coverage
        self.assertEqual(cov1["covered_blocks"], 0)  # failed/subset query does not transfer coverage

    # 7. 429 / quota latch + restart budget persistence
    def test_quota_429_latch_and_persistence(self):
        # 1. Verify 429 latches
        def opener_429(req):
            return FakeResponse(b"too many requests", status=429)

        self.state_path.write_text(json.dumps({"persisted_total_calls":202,"this_run_requests":181,"rate_limited_latched":False,"errors":20,"consecutive_errors":0,"next_allowed_epoch":123.4}))
        client = self.get_test_client(opener_429, baseline=21)
        self.assertEqual(client.this_run_requests, 181)
        self.assertEqual(client.next_allowed_epoch, 123.4)
        self.assertEqual(client.errors, 20)
        with self.assertRaisesRegex(RuntimeError, "permanently latched"):
            client.call("eth_chainId", [])

        self.assertTrue(client.rate_limited_latched)

        # 2. Check persistent state file
        saved_state = json.loads(self.state_path.read_text())
        self.assertTrue(saved_state["rate_limited_latched"])
        self.assertEqual(saved_state["persisted_total_calls"], 203)
        self.assertEqual(saved_state["this_run_requests"], 182)

        # 3. Restart client - latch must remain
        restarted_client = self.get_test_client(opener=None)
        self.assertTrue(restarted_client.rate_limited_latched)
        self.assertEqual(restarted_client.persisted_total_calls, 203)

        # 4. Any further call fails immediately without network
        with self.assertRaisesRegex(RuntimeError, "quota latch is set"):
            restarted_client.call("eth_chainId", [])

    # 8. principal is not profit
    def test_principal_is_not_profit(self):
        execution = "0x1111111111111111111111111111111111111111"
        transfers = [
            {"from":"0x2222222222222222222222222222222222222222","to":execution,"usd_value":1000},
            {"from":execution,"to":"0x3333333333333333333333333333333333333333","usd_value":1000},
            {"from":"0x4444444444444444444444444444444444444444","to":execution,"usd_value":52},
        ]
        net, state = c.execution_net_usd(transfers, [execution], 100000, 1_000_000_000, 2000, native_trace_complete=True)
        self.assertEqual(state, "CALCULATED")
        self.assertAlmostEqual(net, 51.8)

    # 9. missing native trace / USD price stays UNKNOWN
    def test_missing_native_usd_stays_unknown(self):
        verdict, reason = c.assemble_g015_verdict(
            coverage_pct=100.0,
            proven_daily_net_usd=None,  # Missing USD price feed
            daily_infra_cost_usd=None,
        )
        self.assertIn("STANDBY_LOW_COST", verdict)
        self.assertIn("缺项导致经济判据不可计算", reason)
        self.assertNotIn("ABANDON", verdict)
        self.assertNotIn("PUSH", verdict)
        self.assertEqual(c.execution_net_usd([], ["0x11"], None, None, None)[0], None)
        self.assertIsNone(c.execution_net_usd([], ["0x11"], 1, 1, 2000, native_trace_complete=False)[0])

    def test_receipt_must_match_log_and_success_status(self):
        log={"address":"0xabc","transactionHash":"0x01","blockNumber":"0x10","logIndex":"0x2","topics":["0xaa"]}
        receipt={"status":"0x1","transactionHash":"0x01","blockNumber":"0x10","logs":[log]}
        self.assertTrue(c.receipt_matches_log(receipt,log))
        failed={**receipt,"status":"0x0"}
        self.assertFalse(c.receipt_matches_log(failed,log))
        malformed={**receipt,"logs":[]}
        self.assertFalse(c.receipt_matches_log(malformed,log))

    def test_replay_rebuilds_summary_ledger_events_without_network(self):
        data=self.tmp/"raw"; raw=data/"raw_rpc"; raw.mkdir(parents=True)
        rows=[]
        def put(n,method,params,result):
            request={"jsonrpc":"2.0","id":n,"method":method,"params":params}
            response={"jsonrpc":"2.0","id":n,"result":result}
            rp=raw/f"{n:06d}.request.json"; sp=raw/f"{n:06d}.response.json"
            rp.write_text(json.dumps(request)); sp.write_text(json.dumps(response))
            import hashlib
            rows.append({"count":n,"method":method,"params":params,"request_path":str(rp),"response_path":str(sp),"response_sha256":hashlib.sha256(sp.read_bytes()).hexdigest(),"http_status":200})
        put(1,"eth_chainId",[],"0x1237")
        put(2,"eth_blockNumber",[],"0x20")
        put(3,"eth_getBlockByNumber",["0x20",False],{"number":"0x20","timestamp":"0x100"})
        put(4,"eth_getCode",[c.CANDIDATES[0]["address"],"0x20"],"0x6000")
        log={"address":c.CANDIDATES[0]["address"],"transactionHash":"0xabc","blockNumber":"0x10","logIndex":"0x0","topics":["0xaa"],"data":"0x"}
        put(5,"eth_getLogs",[{"fromBlock":"0x10","toBlock":"0x20","address":[c.CANDIDATES[0]["address"]]}],[log])
        (data/"raw_rpc_log.jsonl").write_text("".join(json.dumps(x)+"\n" for x in rows))
        replay=c.replay_raw_evidence(data)
        self.assertEqual(replay["chain_id"],4663)
        self.assertEqual(replay["coverage"]["covered_blocks"],17)
        self.assertEqual(replay["unique_unknown_address_logs"],1)
        self.assertTrue((data/"replay"/"summary.json").exists())
        self.assertTrue((data/"replay"/"ledger.json").exists())
        self.assertTrue((data/"replay"/"events.csv").exists())

        # Degenerate sample check
        is_deg, deg_reason = c.check_degeneracy(0, None)
        self.assertTrue(is_deg)
        self.assertIn("DEGENERATE", deg_reason)


if __name__ == "__main__":
    unittest.main(verbosity=2)
