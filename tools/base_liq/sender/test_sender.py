from __future__ import annotations

import json
import hashlib
import io
import multiprocessing
import os
import shutil
import socket
import subprocess
import tempfile
import time
import unittest
import urllib.request
from pathlib import Path
from contextlib import nullcontext, redirect_stdout
from unittest.mock import patch

from eth_account import Account
from eth_utils import to_checksum_address, keccak

from sender import (CircuitBreaker, Sender, SenderError, calculate_min_profit,
                    calldata_for, main as sender_main, market_id,
                    prepare_smoke_transaction, smoke_fee_budget, smoke_stop_before_sign,
                    SmokeReadOnlyRPC, RPCError, smoke_unsigned_type2_envelope_size,
                    classify_smoke_preflight, smoke_collateral_policy_allowed,
                    reserve_smoke_rpc_budget, smoke_round_ledger_allows)
from sender import (bridge_smoke_summary_to_transaction, initialize_smoke_rpc_budget,
                    pinned_smoke_transaction_matches, dispatch_shared_rpc,
                    smoke_depth_reached, reserve_smoke_signing_path,
                    release_smoke_signing_path, SMOKE_SIGNING_PATH_UPPER_BOUND,
                    SMOKE_SETTLEMENT_RESERVE, SMOKE_RPC_BUDGET_PROFILE_ID,
                    SMOKE_RPC_BUDGET_AUTHORIZED_AT, SMOKE_RPC_BUDGET_LIMIT,
                    verify_smoke_signing_path)
from crash_gate import (LIQUIDATE_TOPIC, MORPHO_BLUE_ADDRESS,
                        WINDOW_SECONDS, MorphoCrashGate)
from prelaunch_check import PrelaunchChecker
_T2_NOTIFY_TEST_PATCH = patch("sender.t2_notify_cgen")
_CRASH_GATE_NOTIFY_TEST_PATCH = patch("crash_gate.t2_notify_cgen")
_T2_NOTIFY_TEST_MOCK = _T2_NOTIFY_TEST_PATCH.start()
_CRASH_GATE_NOTIFY_TEST_MOCK = _CRASH_GATE_NOTIFY_TEST_PATCH.start()

def tearDownModule():
    _CRASH_GATE_NOTIFY_TEST_PATCH.stop()
    _CRASH_GATE_NOTIFY_TEST_MOCK.assert_not_called()
    _T2_NOTIFY_TEST_PATCH.stop()
from s1_gates import (S1GateError, calculate_s1_priority_fee, check_daily_gas,
    check_daily_attempts, check_net_loss, check_balance, check_live_stop,
    check_runtime_window, check_human_review, validate_live_config,
    validate_opportunity, SerializedEndpointGate, is_early_health_revert)


def sample_opportunity(block: int = 1, borrower_suffix: str = "01") -> dict:
    return {
        "market_params": {
            "loan_token": "0x0000000000000000000000000000000000000011",
            "loan_token_symbol": "USDC",
            "loan_token_decimals": 6,
            "collateral_token": "0x0000000000000000000000000000000000000022",
            "oracle": "0x0000000000000000000000000000000000000033",
            "irm": "0x0000000000000000000000000000000000000044",
            "lltv": 860000000000000000,
        },
        "borrower": "0x00000000000000000000000000000000000000" + borrower_suffix,
        "seized_assets": 12345,
        "route": [{
            "kind": "UNIV3_ABI",
            "pool": "0x0000000000000000000000000000000000000055",
            "zero_for_one": True,
            "min_out": 1,
        }],
        "est_profit_usd": 100.0,
        "loan_token_usd": 1.0,
        "signal": {"block": block, "fb_index": 2, "recv_ns": 123456789},
    }


def _reserve_in_child(path: str) -> str:
    try:
        reserve_smoke_rpc_budget(Path(path), min_delay_s=0, expected_limit=300,
                                 profile_id="S1-SMOKE-EXEC-R5-20261013T1954Z")
        return "PASS"
    except RuntimeError:
        return "BLOCKED"


class SmokePreparationTests(unittest.TestCase):
    def setUp(self):
        guard= tempfile.TemporaryDirectory()
        self.addCleanup(guard.cleanup)
        self._guard_env=patch.dict(os.environ,{"C2_RPC_GUARD_DIR":guard.name})
        self._guard_env.start()
        self.addCleanup(self._guard_env.stop)

    def test_all_technical_gates_pass_even_when_sign_broadcast_are_not_reached(self):
        technical_keys=("inputs","live_switch","chain_id_config","opportunity_count","approved_registry",
            "opportunity","smoke_market_risk","LIVE_STOP","key_file_stat","production_ledgers",
            "daily_gas","cumulative_loss","smoke_round_limit","contract_address","owner","chain_state",
            "transaction","signal_freshness","health_eth_call","nonce","balance","eth_usd",
            "deployment_audit","initial_ledger_audit")
        gates={key:{"status":"PASS"} for key in technical_keys}
        gates.update({"approval":{"status":"NOT_ARMED"},"signing":{"status":"NOT_REACHED"},
            "broadcast":{"status":"NOT_REACHED"}})
        result=classify_smoke_preflight(gates)
        self.assertEqual(result["technical_preflight"],"PASS")
        self.assertEqual(result["status"],"PREFLIGHT_READ_ONLY_PASS_NOT_ARMED")
        for key in technical_keys:
            for gate_status in ("UNKNOWN","FAIL"):
                gates[key]["status"]=gate_status
                self.assertEqual(classify_smoke_preflight(gates)["technical_preflight"],"BLOCKED",(key,gate_status))
            gates[key]["status"]="PASS"

    def test_fixed_real_registry_has_30_of_30_static_collateral_policy_passes(self):
        path=Path("/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/p7v3/collateral_registry.live_snapshot.json")
        raw=path.read_bytes(); registry=json.loads(raw)
        rows=[r for r in registry["markets"] if r.get("s1_eligible") is True and r.get("review_status")=="approved"]
        self.assertEqual(len(rows),30)
        self.assertEqual(hashlib.sha256(raw).hexdigest(),"588bb46c7e2753fb73f7804b497aa29460f18c0ec52deef4899fde15726c17c6")
        statuses=[smoke_collateral_policy_allowed(r["collateral_policy"],r["market_params"]["collateral_token"]) for r in rows]
        self.assertEqual(sum(statuses),30)
        for key in ("fee_on_transfer","rebasing","transfer_hooks"):
            bad=dict(rows[1]["collateral_policy"],**{key:True})
            self.assertFalse(smoke_collateral_policy_allowed(bad,rows[1]["market_params"]["collateral_token"]))
        bad=dict(rows[0]["collateral_policy"],issuer="unknown issuer")
        self.assertFalse(smoke_collateral_policy_allowed(bad,rows[0]["market_params"]["collateral_token"]))

    def test_persistent_rpc_budget_shared_across_clients_and_never_resets(self):
        with tempfile.TemporaryDirectory() as td:
            state=Path(td)/"budget.json"; state.write_text(json.dumps({"limit":300,"used":299,
                "profile_id":"S1-SMOKE-EXEC-R5-20261013T1954Z","authorized_at":"2026-10-13T19:54:00Z"}))
            self.assertEqual(reserve_smoke_rpc_budget(state,expected_limit=300,profile_id="S1-SMOKE-EXEC-R5-20261013T1954Z"),300)
            with self.assertRaisesRegex(RuntimeError,"exhausted"):
                reserve_smoke_rpc_budget(state,expected_limit=300,profile_id="S1-SMOKE-EXEC-R5-20261013T1954Z")
            state.write_text('{"limit":100,"used":118}')
            with self.assertRaisesRegex(RuntimeError,"profile mismatch|invalid"):
                reserve_smoke_rpc_budget(state,expected_limit=300,profile_id="S1-SMOKE-EXEC-R5-20261013T1954Z")
            with self.assertRaisesRegex(RuntimeError,"refusing to reset"):
                reserve_smoke_rpc_budget(Path(td) / "missing-budget.json",expected_limit=300,profile_id="S1-SMOKE-EXEC-R5-20261013T1954Z")
            with self.assertRaisesRegex(RuntimeError,"only the authorized"):
                reserve_smoke_rpc_budget(state,expected_limit=10000,profile_id="S1-SMOKE-EXEC-R5-20261013T1954Z")

    def test_persistent_rpc_budget_rejects_cross_process_overrun(self):
        with tempfile.TemporaryDirectory() as td:
            state=Path(td)/"budget.json"; state.write_text(json.dumps({"limit":300,"used":299,
                "profile_id":"S1-SMOKE-EXEC-R5-20261013T1954Z","authorized_at":"2026-10-13T19:54:00Z"}))
            ctx=multiprocessing.get_context("fork")
            with ctx.Pool(4) as pool:
                outcomes=pool.map(_reserve_in_child,[str(state)]*4)
            self.assertEqual(outcomes.count("PASS"),1)
            self.assertEqual(outcomes.count("BLOCKED"),3)
            self.assertEqual(json.loads(state.read_text())["used"],300)

    def test_smoke_round_ledger_persists_across_restart_and_rejects_round_switch(self):
        attempts=[{"kind":"attempt","smoke_round_id":"approval-2026-10-13-a"}]
        self.assertTrue(smoke_round_ledger_allows(attempts,"approval-2026-10-13-a"))
        self.assertFalse(smoke_round_ledger_allows(attempts,"approval-2026-10-13-b"))
        self.assertFalse(smoke_round_ledger_allows([],"S1-SMOKE-CURRENT"))

    def test_new_300_budget_profile_is_initialized_once_and_old_r3_cannot_be_reused(self):
        with tempfile.TemporaryDirectory() as td:
            old=Path(td)/"old.json";old.write_text('{"limit":100,"used":118}')
            with self.assertRaisesRegex(RuntimeError,"invalid|profile mismatch"):
                reserve_smoke_rpc_budget(old,expected_limit=300,profile_id="S1-SMOKE-EXEC-R5-20261013T1954Z")
            fresh=Path(td)/"r5.json"
            initialize_smoke_rpc_budget(fresh,"S1-SMOKE-EXEC-R5-20261013T1954Z","2026-10-13T19:54:00Z")
            self.assertEqual(reserve_smoke_rpc_budget(fresh,expected_limit=300,
                profile_id="S1-SMOKE-EXEC-R5-20261013T1954Z"),1)
            with self.assertRaises(FileExistsError):
                initialize_smoke_rpc_budget(fresh,"S1-SMOKE-EXEC-R5-20261013T1954Z","2026-10-13T19:54:00Z")
            with self.assertRaisesRegex(RuntimeError,"authorized S1-SMOKE-EXEC-R5-20261013T1954Z"):
                reserve_smoke_rpc_budget(fresh,expected_limit=300,profile_id="other-round")

    def test_summary_bridge_maps_all_fee_and_chain_fields_and_detects_drift(self):
        summary={"chain_id":8453,"nonce":7,"to":"0x"+"11"*20,"value":0,
            "data":"0x1234","gas":200000,"tip_wei":1000000,"max_fee_wei":3000000}
        tx=bridge_smoke_summary_to_transaction(summary)
        self.assertEqual(tx["chainId"],8453);self.assertEqual(tx["maxPriorityFeePerGas"],1000000)
        self.assertEqual(tx["maxFeePerGas"],3000000);self.assertTrue(pinned_smoke_transaction_matches(tx,{"transaction":tx}))
        changed=dict(tx,maxFeePerGas=3000001)
        self.assertFalse(pinned_smoke_transaction_matches(changed,{"transaction":tx}))

    def test_sender_endpoint_rpc_persists_pre_update_and_raw_with_shared_budget(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);budget=root/"budget.json"
            budget.write_text(json.dumps({"schema":1,"profile_id":"S1-SMOKE-EXEC-R5-20261013T1954Z","limit":300,"used":0,
                "authorized_at":"2026-10-13T19:54:00Z","last_at_monotonic":0}))
            cfg={"live":False,"chain_id":8453,"rpc_endpoints":["https://base-rpc.publicnode.com"],
                "work_dir":str(root/"stage-work"),"key_path":str(root/"unused"),
                "smoke_rpc_budget_state":str(budget),"smoke_rpc_budget_limit":300,
                "smoke_rpc_budget_profile_id":"S1-SMOKE-EXEC-R5-20261013T1954Z","smoke_rpc_raw_dir":str(root/"raw"),
                "smoke_rpc_ledger_path":str(root/"requests.jsonl"),
                "smoke_host_rate_state_path":str(root/"host-rate.json"),
                "smoke_host_guard_dir":str(root/"host-guard")}
            runner=Sender(cfg,smoke_mode=True,smoke_send_approved=True)
            class Response:
                status=200
                def __enter__(self):return self
                def __exit__(self,*_):return False
                def read(self):return b'{"jsonrpc":"2.0","id":1,"result":"0x2105"}'
            with patch("sender.urllib.request.urlopen",return_value=Response()):
                self.assertEqual(runner.endpoint_rpc(cfg["rpc_endpoints"][0],"eth_chainId",[]),"0x2105")
            self.assertEqual(json.loads(budget.read_text())["used"],1)
            rows=[json.loads(line) for line in (root/"requests.jsonl").read_text().splitlines()]
            self.assertEqual([row["kind"] for row in rows],["PRE","UPDATE"])
            self.assertEqual(rows[-1]["http_status"],200)
            self.assertEqual(hashlib.sha256(next((root/"raw").iterdir()).read_bytes()).hexdigest(),rows[-1]["raw_sha256"])

    def test_sender_429_counts_attempt_pauses_shared_endpoint_and_never_falls_back(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);budget=root/"budget.json"
            budget.write_text(json.dumps({"schema":1,"profile_id":"S1-SMOKE-EXEC-R5-20261013T1954Z","limit":300,"used":0,
                "authorized_at":"2026-10-13T19:54:00Z","last_at_monotonic":0}))
            cfg={"live":False,"chain_id":8453,"rpc_endpoints":["https://base-rpc.publicnode.com","https://base.drpc.org"],
                "work_dir":str(root/"stage-work"),"key_path":str(root/"unused"),
                "smoke_rpc_budget_state":str(budget),"smoke_rpc_budget_limit":300,
                "smoke_rpc_budget_profile_id":"S1-SMOKE-EXEC-R5-20261013T1954Z","smoke_rpc_raw_dir":str(root/"raw"),
                "smoke_rpc_ledger_path":str(root/"requests.jsonl"),
                "smoke_host_rate_state_path":str(root/"host-rate.json"),
                "smoke_host_guard_dir":str(root/"host-guard")}
            runner=Sender(cfg,smoke_mode=True,smoke_send_approved=True)
            error=urllib.request.HTTPError(cfg["rpc_endpoints"][0],429,"Too Many",{},io.BytesIO(b"429"))
            with patch("sender.urllib.request.urlopen",side_effect=error), \
                 self.assertRaisesRegex(SenderError,"429"):
                runner.endpoint_rpc(cfg["rpc_endpoints"][0],"eth_blockNumber",[])
            self.assertEqual(json.loads(budget.read_text())["used"],1)
            rows=[json.loads(line) for line in (root/"requests.jsonl").read_text().splitlines()]
            self.assertEqual([row["kind"] for row in rows],["PRE","UPDATE"])
            self.assertEqual(rows[-1]["http_status"],429)
            self.assertGreater(json.loads((root/"host-rate.json").read_text())["endpoint_pauses"]["publicnode"],time.time())
            self.assertTrue((root/"host-guard"/"base-rpc.publicnode.com.ban").is_file())

    def test_sender_shared_gate_denial_closes_reserved_pre_without_http(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);budget=root/"budget.json"
            initialize_smoke_rpc_budget(budget,"S1-SMOKE-EXEC-R5-20261013T1954Z","2026-10-13T19:54:00Z")
            cfg={"live":False,"chain_id":8453,"rpc_endpoints":["https://base.drpc.org"],
                "work_dir":str(root/"work"),"key_path":str(root/"unused"),
                "smoke_rpc_budget_state":str(budget),"smoke_rpc_budget_limit":300,
                "smoke_rpc_budget_profile_id":"S1-SMOKE-EXEC-R5-20261013T1954Z","smoke_rpc_raw_dir":str(root/"raw"),
                "smoke_rpc_ledger_path":str(root/"requests.jsonl"),
                "smoke_host_rate_state_path":str(root/"host.json"),"smoke_host_guard_dir":str(root/"guard")}
            runner=Sender(cfg,smoke_mode=True,smoke_send_approved=True)
            with patch("sender.dispatch_shared_rpc",side_effect=SenderError("paused")), \
                 patch("sender.urllib.request.urlopen") as urlopen, self.assertRaisesRegex(SenderError,"paused"):
                runner.endpoint_rpc(cfg["rpc_endpoints"][0],"eth_blockNumber",[])
            urlopen.assert_not_called()
            rows=[json.loads(line) for line in (root/"requests.jsonl").read_text().splitlines()]
            self.assertEqual([row["kind"] for row in rows],["PRE","UPDATE"])
            self.assertEqual(rows[-1]["http_status"],"DISPATCH_NOT_REACHED")
            self.assertEqual(json.loads(budget.read_text())["used"],1)

    def test_smoke_rpc_json_revert_preserves_selector_and_records_raw(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);budget=root/"budget.json"
            initialize_smoke_rpc_budget(budget,"S1-SMOKE-EXEC-R5-20261013T1954Z","2026-10-13T19:54:00Z")
            client=SmokeReadOnlyRPC(["https://base.drpc.org"],max_requests=1,
                budget_state_path=budget,budget_limit=300,
                budget_profile_id="S1-SMOKE-EXEC-R5-20261013T1954Z",
                raw_dir=root/"raw",ledger_path=root/"requests.jsonl",
                host_rate_state_path=root/"host.json",host_guard_dir=root/"guard")
            class Response:
                status=200
                def __enter__(self):return self
                def __exit__(self,*_):return False
                def read(self):return b'{"error":{"code":3,"message":"execution reverted","data":"0xddeb79ba0000"}}'
            with patch("sender.urllib.request.urlopen",return_value=Response()), \
                 self.assertRaises(RPCError) as caught:
                client.call("eth_call",[{"to":"0x"+"11"*20,"data":"0x1234"},"0x1"])
            self.assertEqual(caught.exception.rpc_data,"0xddeb79ba0000")
            rows=[json.loads(line) for line in (root/"requests.jsonl").read_text().splitlines()]
            self.assertEqual([row["kind"] for row in rows],["PRE","UPDATE"])
            self.assertEqual(rows[-1]["http_status"],200)
            raw=next((root/"raw").iterdir()).read_bytes()
            self.assertIn(b"0xddeb79ba",raw)

    def test_receipt_fallback_does_not_bypass_429(self):
        with tempfile.TemporaryDirectory() as td:
            runner=Sender({"live":False,"chain_id":8453,
                "rpc_endpoints":["https://base-rpc.publicnode.com","https://base.drpc.org"],
                "work_dir":td,"key_path":str(Path(td)/"unused")},
                smoke_mode=True,smoke_send_approved=True)
            calls=[]
            def rpc_call(endpoint, *_):
                calls.append(endpoint);raise SenderError("RPC HTTP 429; endpoint paused")
            with patch.object(runner,"endpoint_rpc",side_effect=rpc_call),self.assertRaisesRegex(SenderError,"429"):
                runner.smoke_receipt_with_fallback("0x"+"11"*32)
            self.assertEqual(calls,["https://base-rpc.publicnode.com"])

    def test_host_rate_state_uses_observer_alias_schema(self):
        with tempfile.TemporaryDirectory() as td:
            state=Path(td)/"c112_host_rate_limiter.json"
            dispatch_shared_rpc("publicnode",state)
            saved=json.loads(state.read_text())
            self.assertEqual(set(saved),{"last_endpoint_dispatch","last_host_dispatch"})
            self.assertIn("publicnode",saved["last_endpoint_dispatch"])

    def test_confirmation_depth_exact_14_15_boundary(self):
        self.assertFalse(smoke_depth_reached(114,100))
        self.assertTrue(smoke_depth_reached(115,100))

    def test_smoke_receipt_publicnode_403_falls_back_to_drpc(self):
        with tempfile.TemporaryDirectory() as td:
            runner=Sender({"live":False,"chain_id":8453,
                "rpc_endpoints":["https://base-rpc.publicnode.com","https://base.drpc.org"],
                "work_dir":td,"key_path":str(Path(td)/"key")},smoke_mode=True,smoke_send_approved=True)
            seen=[]
            def query(endpoint,method,params):
                seen.append((endpoint,method))
                if endpoint.endswith("publicnode.com"):
                    raise SenderError("HTTP 403 from RPC")
                return {"status":"0x0"}
            with patch.object(runner,"endpoint_rpc",side_effect=query):
                receipt,endpoint=runner.smoke_receipt_with_fallback("0x"+"11"*32)
            self.assertEqual(endpoint,"https://base.drpc.org")
            self.assertEqual(receipt["status"],"0x0")
            self.assertEqual([x[0] for x in seen],["https://base-rpc.publicnode.com","https://base.drpc.org"])

    def test_smoke_sender_without_current_turn_approval_is_rejected_before_key_loading(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)
            with self.assertRaisesRegex(SenderError,"current-turn smoke send approval"):
                Sender({"live":False,"chain_id":8453,"rpc_endpoints":["https://base.drpc.org"],
                    "work_dir":str(root),"key_path":str(root/"key")},smoke_mode=True)
            self.assertFalse((root/"key").exists())

    def test_approved_smoke_uses_shared_submit_receipt_and_ledger_path_with_synthetic_key(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td); opportunity=sample_opportunity(block=256)
            opportunity["s1_eligible"]=True
            policy={"verified_contract":True,"fee_on_transfer":False,"rebasing":False,
                "transfer_hooks":False,"pausable_or_blacklist":False,"upgradeable_proxy":False,
                "oracle_type":"chainlink","tier":"mainstream","issuer":"mock"}
            opportunity["collateral_policy"]=policy
            mid=market_id(opportunity).lower()
            market_row={"market_id":mid,"market_params":opportunity["market_params"],
                "collateral_policy":policy,"s1_eligible":True,"review_status":"approved"}
            config={"live":False,"s1_mode":True,"chain_id":8453,"rpc_endpoints":["https://base.drpc.org"],
                "contract_address":"0x67d8300Eb619e2199D1b1FF3B90E3bbc19f78DaF",
                "work_dir":str(root),"key_path":str(root/"key"),"live_stop_file":str(root/"LIVE_STOP_BASE"),
                "borrow_token_addresses":[opportunity["market_params"]["loan_token"]],"daily_gas_limit_usd":4,
                "smoke_approved_market_rows":{mid:market_row},"smoke_initial_state_proven":True,
                "smoke_round_id":"round-fixed","receipt_timeout_s":32,
                "smoke_rpc_budget_state":str(root/"r5-budget.json"),
                "smoke_rpc_budget_profile_id":"S1-SMOKE-EXEC-R5-20261013T1954Z",
                "smoke_rpc_budget_limit":300,"smoke_rpc_ledger_path":str(root/"r5-requests.jsonl"),
                "smoke_rpc_raw_dir":str(root/"r5-raw")}
            initialize_smoke_rpc_budget(Path(config["smoke_rpc_budget_state"]),
                "S1-SMOKE-EXEC-R5-20261013T1954Z","2026-10-13T19:54:00Z")
            config["smoke_pinned_block"] = 256
            pinned=prepare_smoke_transaction(opportunity,config["contract_address"],8453,7,10_000_000,2500.0,1000)
            config["smoke_pinned_transaction"]=pinned["transaction"]
            runner=Sender(config,smoke_mode=True,smoke_send_approved=True)
            runner.account=Account.from_key("0x"+"11"*32)
            runner.cache.update({"nonce":7,"base_fee":10_000_000,"balance":20_000_000_000_000_000,
                "today_cost_usd":0.0,"eth_usd":2500.0,"smoke_l1_fee_wei":1000,"block_number":256})
            sent={}
            head_calls={"n":0}; clock={"t":0.0}; sleeps=[]
            def fake_send(raw):
                sent["hash"]="0x"+keccak(bytes.fromhex(raw.removeprefix("0x"))).hex()
                return sent["hash"]
            def fake_rpc(endpoint,method,params):
                if method=="eth_blockNumber":
                    head_calls["n"]+=1
                    if head_calls["n"] == 1: return "0x100"  # pre-sign head
                    return hex(0x100 + int(clock["t"] // 2))
                tx_hash=sent["hash"]
                if method=="eth_getTransactionReceipt":return {"status":"0x0","gasUsed":"0x5208","blockNumber":"0x100","transactionIndex":"0x0","effectiveGasPrice":"0x989680","l1Fee":"0x3e8"}
                if method=="eth_getBlockByNumber":return {"transactions":[{"hash":tx_hash}]}
                if method=="eth_getTransactionByHash":return {"blockNumber":"0x100","transactionIndex":"0x0"}
                if method=="debug_traceTransaction":return {"error":"execution reverted","output":"0xddeb79ba"+"0"*56}
                raise AssertionError(method)
            with patch.object(runner,"send_to_endpoints",side_effect=fake_send), \
                 patch.object(runner,"endpoint_rpc",side_effect=fake_rpc), \
                 patch("sender.time.monotonic",side_effect=lambda:clock["t"]), \
                 patch("sender.time.sleep",side_effect=lambda seconds:(sleeps.append(seconds),clock.__setitem__("t",clock["t"]+seconds))):
                result=runner.process_one(opportunity)
            self.assertEqual(result["status"],0)
            self.assertTrue(result["early_health_check_revert"])
            self.assertEqual(result["replay_selector"],"0xddeb79ba")
            self.assertEqual(head_calls["n"],17)  # pre-sign + 16 confirmation samples
            self.assertEqual(clock["t"],30.0)
            self.assertEqual(sleeps,[2.0]*15)
            attempt_rows=[json.loads(x) for x in runner.attempts_file.read_text().splitlines()]
            self.assertEqual([x["kind"] for x in attempt_rows],["attempt","outcome"])
            self.assertEqual(attempt_rows[0]["smoke_round_id"],"round-fixed")
            self.assertTrue(json.loads(runner.fees_file.read_text().splitlines()[0])["smoke_mode"])
            self.assertEqual(json.loads(runner.results_file.read_text().splitlines()[0])["net_pnl_usd"],
                -json.loads(runner.fees_file.read_text().splitlines()[0])["cost_usd"])

    def test_l1_fee_size_uses_encoded_unsigned_type2_transaction(self):
        tx = {"chainId":8453,"nonce":1,"maxPriorityFeePerGas":1_000_000,
            "maxFeePerGas":20_000_000,"gas":200_000,
            "to":"0x0000000000000000000000000000000000000066","value":0,"data":"0x123456"}
        import rlp
        raw = b"\x02" + rlp.encode([8453,1,1_000_000,20_000_000,200_000,
            bytes.fromhex(tx["to"][2:]),0,bytes.fromhex("123456"),[]])
        self.assertEqual(smoke_unsigned_type2_envelope_size(tx),len(raw))

    def test_smoke_transaction_uses_fixed_fields_and_reports_data_digest(self):
        result = prepare_smoke_transaction(sample_opportunity(),
            "0x0000000000000000000000000000000000000066", 8453, 7,
            10_000_000, 2500.0, 1000)
        tx = result["transaction"]
        self.assertEqual(tx["gas"], 200_000)
        self.assertEqual(tx["maxPriorityFeePerGas"], 1_000_000)
        self.assertEqual(tx["maxFeePerGas"], 21_000_000)
        self.assertEqual(tx["nonce"], 7)
        self.assertEqual(len(result["data_sha256"]), 64)
        self.assertTrue(tx["data"].startswith(result["data_prefix"]))
        self.assertEqual(result["budget"]["l1_fee_wei"], 1000)
        from sender import pinned_smoke_transaction_matches
        self.assertTrue(pinned_smoke_transaction_matches(tx,tx))
        for field in ("chainId","nonce","to","value","data","gas",
                      "maxPriorityFeePerGas","maxFeePerGas"):
            drift=dict(tx); drift[field] = ("0x"+"ff"*32) if field in {"to","data"} else int(tx[field])+1
            self.assertFalse(pinned_smoke_transaction_matches(tx,drift),field)

    def test_smoke_fee_budget_fails_closed_on_unknown_l1_fee(self):
        with self.assertRaisesRegex(SenderError, "L1 data fee is unknown"):
            smoke_fee_budget(1, None, 2500.0)

    def test_smoke_fee_budget_caps_max_fee(self):
        with self.assertRaisesRegex(SenderError, "maxFeePerGas"):
            smoke_fee_budget(25_000_001, 1, 2500.0)

    def test_smoke_fee_budget_caps_single_transaction_and_total(self):
        with self.assertRaisesRegex(SenderError, "single-transaction"):
            smoke_fee_budget(10_000_000, 0, 1_000_000.0)
        with self.assertRaisesRegex(SenderError, "cumulative"):
            smoke_fee_budget(10_000_000, 0, 2500.0, prior_spend_usd=0.099)

    def test_stop_before_sign_is_read_only_and_never_loads_key(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            work = root / "production-ledgers"
            work.mkdir()
            (work / "fees.jsonl").write_text('{"utc_day":"2000-01-01","cost_usd":0.01}\n')
            (work / "results.jsonl").write_text('{"net_pnl_usd":-0.01}\n')
            (work / "attempts.jsonl").write_text('{"kind":"attempt"}\n')
            opportunity = sample_opportunity(block=256)
            opportunity_file = root / "opportunity.jsonl"
            opportunity_file.write_text(json.dumps(opportunity) + "\n")
            config = {"live": True, "chain_id": 8453,
                "approved_market_ids": [],
                "live_stop_file": str(root / "LIVE_STOP_BASE"), "key_path": str(root / "key"),
                "work_dir": str(work), "smoke_rpc_budget_state": str(root / "budget.json"),
                "smoke_rpc_ledger_path": str(root / "r5-requests.jsonl"),
                "smoke_rpc_raw_dir": str(root / "r5-raw"),
                "smoke_rpc_budget_profile_id": SMOKE_RPC_BUDGET_PROFILE_ID,
                "smoke_rpc_budget_limit": SMOKE_RPC_BUDGET_LIMIT}
            initialize_smoke_rpc_budget(root / "budget.json","S1-SMOKE-EXEC-R5-20261013T1954Z","2026-10-13T19:54:00Z")
            config_file = root / "config.json"
            config_file.write_text(json.dumps(config))
            output = io.StringIO()
            fake_rpc = SmokeReadOnlyRPC(["https://base-rpc.publicnode.com"],
                budget_state_path=root / "budget.json",
                budget_limit=300,budget_profile_id="S1-SMOKE-EXEC-R5-20261013T1954Z",
                ledger_path=root/"r5-requests.jsonl",raw_dir=root/"r5-raw",
                host_rate_state_path=root/"host.json",
                transport=lambda *_: (_ for _ in ()).throw(RPCError("mock read unavailable")))
            with patch("sys.argv", ["sender.py", "--config", str(config_file),
                    "--opportunities", str(opportunity_file), "--smoke", "--stop-before-sign"]), \
                 patch.object(Sender, "load_key", side_effect=AssertionError("must not load key")), \
                 patch.object(Sender, "send_to_endpoints", side_effect=AssertionError("must not broadcast")), \
                 patch("sender.SmokeReadOnlyRPC", return_value=fake_rpc), \
                 redirect_stdout(output):
                self.assertEqual(sender_main(), 2)
            result = json.loads(output.getvalue())
            self.assertEqual(result["status"], "BLOCKED")
            self.assertFalse(result["signed"])
            self.assertFalse(result["broadcast"])
            self.assertEqual(result["rpc_requests"], 1)
            self.assertEqual(result["gates"]["production_ledgers"]["status"], "PASS")

    def test_pinned_stop_preflight_uses_mock_rpc_and_never_signs_or_broadcasts(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td); work = root / "ledger"; work.mkdir()
            (work / "fees.jsonl").write_text('{"utc_day":"2000-01-01","cost_usd":0.01}\n')
            (work / "results.jsonl").write_text('{"net_pnl_usd":-0.01}\n')
            (work / "attempts.jsonl").write_text('{"kind":"attempt","smoke_round_id":"round-x"}\n')
            opportunity = sample_opportunity(block=256)
            opportunity["s1_eligible"] = True
            opportunity["collateral_policy"] = {"verified_contract": True, "fee_on_transfer": False,
                "rebasing": False, "transfer_hooks": False, "pausable_or_blacklist": False,
                "upgradeable_proxy": False, "oracle_type": "chainlink", "tier": "mainstream", "issuer": "mock"}
            market_row = {"market_id": market_id(opportunity), "market_params": opportunity["market_params"],
                "collateral_policy": opportunity["collateral_policy"], "s1_eligible": True, "review_status": "approved"}
            registry_path = root / "registry.json"
            registry_bytes = json.dumps({"chain_id": 8453, "review_status": "approved", "markets": [market_row]}).encode()
            registry_path.write_bytes(registry_bytes)
            import sender as sender_module
            opp_path = root / "opp.jsonl"; opp_path.write_text(json.dumps(opportunity) + "\n")
            expected_owner = "0x00000000000000000000000000000000000000aa"
            config = {"live": False, "chain_id": 8453, "contract_address":sender_module.SMOKE_CONTRACT_ADDRESS,
                "hot_wallet_address":expected_owner,
                "live_stop_file":str(root / "LIVE_STOP_BASE"), "key_path":str(root / "key"),
                "work_dir":str(work), "eth_usd_feed_address":"0x00000000000000000000000000000000000000bb",
                "eth_usd_feed_decimals":8, "daily_gas_limit_usd":4,
                "smoke_rpc_budget_state":str(root/"budget.json"),
                "smoke_rpc_ledger_path":str(root/"r5-requests.jsonl"),
                "smoke_rpc_raw_dir":str(root/"r5-raw"),
                "smoke_rpc_budget_profile_id":SMOKE_RPC_BUDGET_PROFILE_ID,
                "smoke_rpc_budget_limit":SMOKE_RPC_BUDGET_LIMIT}
            config_path=root / "config.json"; config_path.write_text(json.dumps(config))
            from eth_utils import keccak
            words=[0, 2500_00000000, 0, int(time.time()), 0]
            price_data="0x"+"".join(f"{word:064x}" for word in words)
            calls=[]
            def transport(url, method, params):
                calls.append((method, params))
                if method == "eth_getBlockByNumber": return {"number":"0x100","baseFeePerGas":"0x989680","timestamp":hex(int(time.time()))}
                if method == "eth_chainId": return "0x2105"
                if method == "eth_getCode": return "0x6000"
                if method == "eth_getTransactionCount": return "0x7"
                if method == "eth_getBalance": return hex(20_000_000_000_000_000)
                if method == "eth_estimateL1Fee": return "0x100"
                if method == "eth_getTransactionByHash": return {"nonce":"0x0","from":expected_owner}
                if method == "eth_getTransactionReceipt": return {"status":"0x1","blockNumber":"0x1"}
                if method == "eth_call":
                    data=params[0].get("data")
                    if data == "0x8da5cb5b": return "0x"+"0"*24+expected_owner[2:]
                    if params[0].get("to","").lower().endswith("00bb"): return price_data
                    if params[0].get("to","").lower() == sender_module.BASE_GAS_PRICE_ORACLE.lower() and data.startswith(sender_module.BASE_GPO_L1_FEE_UPPER_BOUND_SELECTOR): return hex(1000)
                    raise RPCError("mock revert", data="0xddeb79ba"+"0"*56)
                raise AssertionError(method)
            budget_state=root/"budget.json"; initialize_smoke_rpc_budget(budget_state,"S1-SMOKE-EXEC-R5-20261013T1954Z","2026-10-13T19:54:00Z")
            client=SmokeReadOnlyRPC(["https://base-rpc.publicnode.com"], min_delay_s=1,
                                    budget_state_path=budget_state,
                                    budget_limit=300,budget_profile_id="S1-SMOKE-EXEC-R5-20261013T1954Z",
                                    ledger_path=root/"r5-requests.jsonl",raw_dir=root/"r5-raw",
                                    host_rate_state_path=root/"host.json",
                                    transport=transport)
            with patch.object(Sender,"load_key",side_effect=AssertionError("key must not be read")), \
                 patch.object(Sender,"send_to_endpoints",side_effect=AssertionError("broadcast forbidden")), \
                patch.object(sender_module,"SMOKE_APPROVED_REGISTRY_SHA256",hashlib.sha256(registry_bytes).hexdigest()):
                result=smoke_stop_before_sign(config_path,opp_path,rpc_client=client,approved_registry_path=registry_path)
            self.assertEqual(result["status"],"BLOCKED")
            self.assertEqual(result["gates"]["health_eth_call"]["selector"],"0xddeb79ba",result["gates"])
            self.assertEqual(result["gates"]["nonce"]["status"],"PASS")
            self.assertEqual(result["gates"]["transaction"]["status"],"PASS")
            self.assertGreater(result["pinned_transaction"]["l1_fee_unsigned_eip1559_rlp_size_bytes"],len(bytes.fromhex(result["pinned_transaction"]["data_prefix"][2:])))
            self.assertEqual(result["pinned_transaction"]["l1_fee_raw_eth_call"]["method"],"eth_call")
            self.assertFalse(result["signed"]); self.assertFalse(result["broadcast"])
            self.assertEqual(result["rpc_requests"],len(calls))
            self.assertEqual(result["gates"]["approval"]["status"],"NOT_ARMED")

    def test_smoke_rpc_forbids_send_and_caps_requests(self):
        client=SmokeReadOnlyRPC(["https://base-rpc.publicnode.com"],max_requests=1,
                                transport=lambda *_: "0x1")
        with self.assertRaisesRegex(SenderError,"budget state path is required"):
            client.call("eth_chainId",[])
        with tempfile.TemporaryDirectory() as td:
            path=Path(td)/"budget.json";initialize_smoke_rpc_budget(path,"S1-SMOKE-EXEC-R5-20261013T1954Z","2026-10-13T19:54:00Z")
            client=SmokeReadOnlyRPC(["https://base-rpc.publicnode.com"],max_requests=1,
                transport=lambda *_:"0x1",budget_state_path=path,
                budget_limit=300,budget_profile_id="S1-SMOKE-EXEC-R5-20261013T1954Z",
                ledger_path=Path(td)/"requests.jsonl",raw_dir=Path(td)/"raw",
                host_rate_state_path=Path(td)/"host.json")
            self.assertEqual(client.call("eth_chainId",[]),"0x1")
            with self.assertRaisesRegex(SenderError,"refuses signing and send"):
                client.call("eth_sendRawTransaction",["0x00"])
            with self.assertRaisesRegex(SenderError,"budget exhausted"):
                client.call("eth_blockNumber",[])

    def test_smoke_rpc_request_budget_allows_only_explicit_300_profile(self):
        with tempfile.TemporaryDirectory() as td:
            client = SmokeReadOnlyRPC(["https://base-rpc.publicnode.com"], max_requests=301,
                budget_state_path=Path(td)/"budget.json",ledger_path=Path(td)/"requests.jsonl",
                raw_dir=Path(td)/"raw",budget_limit=300,
                budget_profile_id="S1-SMOKE-EXEC-R5-20261013T1954Z",transport=lambda *_: "0x1")
            self.assertEqual(client.max_requests,300)

    def test_missing_smoke_inputs_return_structured_fail_without_traceback(self):
        with tempfile.TemporaryDirectory() as td:
            result = smoke_stop_before_sign(Path(td)/"missing-config.json", Path(td)/"missing-opps.json")
        self.assertEqual(result["status"], "FAIL")
        self.assertEqual(result["gates"]["inputs"]["status"], "FAIL")
        self.assertFalse(result["signed"])
        self.assertFalse(result["broadcast"])


class SmokeR5BudgetGateTests(unittest.TestCase):
    """Exercise the actual submit_fast entry with signature/send sentinels."""
    DATA = Path("/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/s1-smoke-r5-budget-20261013")

    def submit_at_remaining(self, remaining: int) -> tuple[Sender, dict[str, int], Path]:
        root = self.DATA / "fixtures" / f"sender-entry-{os.getpid()}-{time.time_ns()}"
        root.mkdir(parents=True, exist_ok=False)
        (root / "work").mkdir()
        budget = root / "r5-budget.json"
        budget.write_text(json.dumps({"schema": 1, "profile_id": SMOKE_RPC_BUDGET_PROFILE_ID,
            "authorized_at": SMOKE_RPC_BUDGET_AUTHORIZED_AT, "limit": SMOKE_RPC_BUDGET_LIMIT,
            "used": SMOKE_RPC_BUDGET_LIMIT - remaining, "last_at_monotonic": 0.0,
            "reserved_signing": None}), encoding="utf-8")
        cfg = {"live": False, "chain_id": 8453, "rpc_endpoints": ["https://base.drpc.org"],
            "work_dir": str(root / "work"), "key_path": str(root / "no-key-read"),
            "contract_address": "0x" + "44" * 20, "live_stop_file": str(root / "LIVE_STOP_BASE"),
            "smoke_rpc_budget_state": str(budget), "smoke_rpc_budget_limit": SMOKE_RPC_BUDGET_LIMIT,
            "smoke_rpc_budget_profile_id": SMOKE_RPC_BUDGET_PROFILE_ID,
            "smoke_rpc_ledger_path": str(root / "r5-requests.jsonl"),
            "smoke_rpc_raw_dir": str(root / "r5-raw"), "smoke_round_id": SMOKE_RPC_BUDGET_PROFILE_ID,
            "smoke_pinned_block": 256, "smoke_initial_state_proven": True,
            "daily_gas_limit_usd": 4}
        runner = Sender(cfg, smoke_mode=True, smoke_send_approved=True)
        runner.account = object()
        runner.cache = {"nonce": 7, "balance": 10**18, "base_fee": 1, "today_cost_usd": 0.0,
                        "eth_usd": 2500.0, "smoke_l1_fee_wei": 0}
        calls = {"sign": 0, "send": 0}
        class Signed:
            hash = bytes.fromhex("11" * 32)
            raw_transaction = b"\x01\x02"
        def sign(_tx):
            calls["sign"] += 1
            return Signed()
        runner.account = type("MockAccount", (), {"sign_transaction": staticmethod(sign)})()
        return runner, calls, root

    def run_actual_sender_entry(self, remaining: int) -> tuple[dict[str, int], Path, BaseException | None]:
        runner, calls, root = self.submit_at_remaining(remaining)
        def endpoint(_endpoint, method, _params):
            if method == "eth_blockNumber": return "0x100"
            if method == "eth_sendRawTransaction":
                calls["send"] += 1
                return "0x" + "11" * 32
            raise AssertionError(method)
        error = None
        with patch.object(runner, "smoke_validate_opportunity"), \
             patch.object(runner, "current_eth_usd", return_value=2500.0), \
             patch.object(runner, "smoke_prior_spend_usd", return_value=0.0), \
             patch.object(runner, "s1_cumulative_net", return_value=0.0), \
             patch.object(runner, "endpoint_rpc", side_effect=endpoint), \
             patch("sender.calldata_for", return_value=b"\x12\x34"), \
             patch("sender.pinned_smoke_transaction_matches", return_value=True):
            try:
                runner.submit_fast(sample_opportunity(block=256))
            except BaseException as exc:
                error = exc
        return calls, root, error

    def test_81_remaining_refuses_actual_sender_sign_and_send(self):
        calls, root, error = self.run_actual_sender_entry(81)
        self.assertIsInstance(error, CircuitBreaker)
        self.assertEqual(calls, {"sign": 0, "send": 0})
        state = json.loads((root / "r5-budget.json").read_text())
        self.assertIsNone(state["reserved_signing"])

    def test_82_remaining_allows_actual_sender_sign_and_send(self):
        calls, root, error = self.run_actual_sender_entry(82)
        self.assertIsNone(error)
        self.assertEqual(calls, {"sign": 1, "send": 1})
        state = json.loads((root / "r5-budget.json").read_text())
        self.assertEqual(state["reserved_signing"]["remaining"], SMOKE_SIGNING_PATH_UPPER_BOUND)
        release_smoke_signing_path(root / "r5-budget.json", state["reserved_signing"]["id"])

    def test_r3_ledger_bytes_stay_unchanged_and_r5_init_never_overwrites(self):
        root = self.DATA / "fixtures" / f"r3-readonly-{os.getpid()}-{time.time_ns()}"
        root.mkdir(parents=True, exist_ok=False)
        r3 = root / "S1-SMOKE-EXEC-R3-20261013T1352Z.json"
        frozen = b'{"profile_id":"S1-SMOKE-EXEC-R3-20261013T1352Z","limit":250,"used":198}\n'
        r3.write_bytes(frozen)
        before = hashlib.sha256(r3.read_bytes()).hexdigest()
        with self.assertRaisesRegex(RuntimeError, "R3 ledger path"):
            initialize_smoke_rpc_budget(r3, SMOKE_RPC_BUDGET_PROFILE_ID, SMOKE_RPC_BUDGET_AUTHORIZED_AT)
        with self.assertRaisesRegex(RuntimeError, "only the authorized"):
            reserve_smoke_rpc_budget(r3, expected_limit=250,
                profile_id="S1-SMOKE-EXEC-R3-20261013T1352Z")
        self.assertEqual(hashlib.sha256(r3.read_bytes()).hexdigest(), before)

    def test_symlink_raw_target_rejected_at_real_rpc_write_entry_before_any_write(self):
        root = self.DATA / "fixtures" / f"r3-symlink-entry-{os.getpid()}-{time.time_ns()}"
        r3 = root / "S1-SMOKE-EXEC-R3-20261013T1352Z" / "raw"
        r3.mkdir(parents=True, exist_ok=False)
        budget = root / "r5-budget.json"
        initialize_smoke_rpc_budget(budget, SMOKE_RPC_BUDGET_PROFILE_ID, SMOKE_RPC_BUDGET_AUTHORIZED_AT)
        link = root / "r5-raw"; link.symlink_to(r3, target_is_directory=True)
        config = {"live":False,"chain_id":8453,"rpc_endpoints":["https://base.drpc.org"],
            "work_dir":str(root/"work"),"key_path":str(root/"unused"),
            "smoke_rpc_budget_state":str(budget),"smoke_rpc_budget_limit":300,
            "smoke_rpc_budget_profile_id":SMOKE_RPC_BUDGET_PROFILE_ID,
            "smoke_rpc_ledger_path":str(root/"r5-requests.jsonl"),"smoke_rpc_raw_dir":str(link)}
        runner = Sender(config, smoke_mode=True, smoke_send_approved=True)
        with patch("sender.urllib.request.urlopen") as urlopen, \
             self.assertRaises(SenderError) as rejected:
            runner.endpoint_rpc("https://base.drpc.org", "eth_chainId", [])
        urlopen.assert_not_called()
        self.assertIn("symlinks", str(rejected.exception.__cause__))
        self.assertEqual(list(r3.iterdir()), [])
        self.assertFalse((root/"r5-requests.jsonl").exists())
        self.assertEqual(json.loads(budget.read_text())["used"], 0)

    def test_legacy_r3_storage_names_rejected_before_sender_rpc_writes(self):
        for suffix in ("s1-smoke-r3-20261013", "S1-SmOkE-ExEc-R3-20261013T1352Z"):
            root = self.DATA / "fixtures" / f"legacy-r3-style-{os.getpid()}-{time.time_ns()}"
            legacy = root / "new-r5-stage" / "legacy" / suffix
            legacy.mkdir(parents=True, exist_ok=False)
            old_ledger = legacy / "http-requests.jsonl"
            old_ledger.write_bytes(b'{"profile_id":"legacy-r3","used":198}\n')
            old_sha = hashlib.sha256(old_ledger.read_bytes()).hexdigest()
            raw = legacy / "raw"; raw.mkdir()
            budget = root / "new-budget.json"
            initialize_smoke_rpc_budget(budget, SMOKE_RPC_BUDGET_PROFILE_ID, SMOKE_RPC_BUDGET_AUTHORIZED_AT)
            config = {"live":False,"chain_id":8453,"rpc_endpoints":["https://base.drpc.org"],
                "work_dir":str(root/"work"),"key_path":str(root/"unused"),
                "smoke_rpc_budget_state":str(budget),"smoke_rpc_budget_profile_id":SMOKE_RPC_BUDGET_PROFILE_ID,
                "smoke_rpc_budget_limit":300,"smoke_rpc_ledger_path":str(old_ledger),
                "smoke_rpc_raw_dir":str(raw)}
            runner = Sender(config, smoke_mode=True, smoke_send_approved=True)
            with patch("sender.urllib.request.urlopen") as urlopen, self.assertRaises(SenderError):
                runner.endpoint_rpc("https://base.drpc.org", "eth_chainId", [])
            urlopen.assert_not_called()
            self.assertEqual(json.loads(budget.read_text())["used"], 0)
            self.assertEqual(hashlib.sha256(old_ledger.read_bytes()).hexdigest(), old_sha)
            self.assertEqual(len(old_ledger.read_text().splitlines()), 1)
            self.assertEqual(list(raw.iterdir()), [])

    def test_wrong_r5_limit_or_profile_is_fail_closed(self):
        root = self.DATA / "fixtures" / f"bad-profile-{os.getpid()}-{time.time_ns()}"
        root.mkdir(parents=True, exist_ok=False)
        ledger = root / "budget.json"
        initialize_smoke_rpc_budget(ledger, SMOKE_RPC_BUDGET_PROFILE_ID, SMOKE_RPC_BUDGET_AUTHORIZED_AT)
        with self.assertRaisesRegex(RuntimeError, "only the authorized"):
            reserve_smoke_rpc_budget(ledger, expected_limit=250, profile_id=SMOKE_RPC_BUDGET_PROFILE_ID)
        with self.assertRaisesRegex(RuntimeError, "only the authorized"):
            reserve_smoke_rpc_budget(ledger, expected_limit=300, profile_id="S1-SMOKE-EXEC-R3-20261013T1352Z")

    def test_reserved_head_request_is_counted_and_other_client_cannot_spend_hold(self):
        root = self.DATA / "fixtures" / f"reservation-{os.getpid()}-{time.time_ns()}"
        root.mkdir(parents=True, exist_ok=False)
        budget = root / "r5-budget.json"
        budget.write_text(json.dumps({"schema": 1, "profile_id": SMOKE_RPC_BUDGET_PROFILE_ID,
            "authorized_at": SMOKE_RPC_BUDGET_AUTHORIZED_AT, "limit": SMOKE_RPC_BUDGET_LIMIT,
            "used": SMOKE_RPC_BUDGET_LIMIT - 82, "last_at_monotonic": 0.0,
            "reserved_signing": None}), encoding="utf-8")
        reservation = reserve_smoke_signing_path(budget, SMOKE_RPC_BUDGET_PROFILE_ID,
                                                  SMOKE_RPC_BUDGET_LIMIT)
        self.assertEqual(reserve_smoke_rpc_budget(budget, min_delay_s=0,
            profile_id=SMOKE_RPC_BUDGET_PROFILE_ID,
            signing_reservation_id=reservation), 219)
        verify_smoke_signing_path(budget, reservation)
        with self.assertRaisesRegex(RuntimeError, "reserve is active"):
            reserve_smoke_rpc_budget(budget, min_delay_s=0,
                profile_id=SMOKE_RPC_BUDGET_PROFILE_ID)
        state = json.loads(budget.read_text())
        self.assertEqual(state["reserved_signing"]["remaining"], SMOKE_SIGNING_PATH_UPPER_BOUND - 1)
        self.assertEqual(state["reserved_signing"]["closeout_reserve"], SMOKE_SETTLEMENT_RESERVE)
        release_smoke_signing_path(budget, reservation)

    def test_prelaunch_checker_requires_fixed_r5_storage_and_limit(self):
        root = self.DATA / "fixtures" / f"prelaunch-r5-{os.getpid()}-{time.time_ns()}"
        root.mkdir(parents=True, exist_ok=False)
        budget = root / "r5-budget.json"
        initialize_smoke_rpc_budget(budget, SMOKE_RPC_BUDGET_PROFILE_ID, SMOKE_RPC_BUDGET_AUTHORIZED_AT)
        config = {"smoke_rpc_budget_state": str(budget),
            "smoke_rpc_ledger_path": str(root / "r5-requests.jsonl"),
            "smoke_rpc_raw_dir": str(root / "r5-raw"),
            "smoke_rpc_budget_profile_id": SMOKE_RPC_BUDGET_PROFILE_ID,
            "smoke_rpc_budget_limit": SMOKE_RPC_BUDGET_LIMIT}
        config_path = root / "config.json"
        config_path.write_text(json.dumps(config), encoding="utf-8")
        checker = PrelaunchChecker(config_path, "0x" + "11" * 20, "source",
            "0x" + "22" * 20, budget_state_path=budget)
        self.assertEqual(checker.rpc_client.budget_limit, SMOKE_RPC_BUDGET_LIMIT)
        self.assertEqual(checker.rpc_client.budget_profile_id, SMOKE_RPC_BUDGET_PROFILE_ID)
        config["smoke_rpc_budget_limit"] = 250
        config_path.write_text(json.dumps(config), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "fixed R5 300-request limit"):
            PrelaunchChecker(config_path, "0x" + "11" * 20, "source",
                "0x" + "22" * 20, budget_state_path=budget)

    def test_prelaunch_rejects_r5_paths_that_resolve_to_r3(self):
        root = self.DATA / "fixtures" / f"prelaunch-symlink-{os.getpid()}-{time.time_ns()}"
        root.mkdir(parents=True, exist_ok=False)
        r3 = root / "S1-SMOKE-EXEC-R3-20261013T1352Z" / "raw"
        r3.mkdir(parents=True)
        link = root / "r5-raw"; link.symlink_to(r3, target_is_directory=True)
        budget = root / "r5-budget.json"
        initialize_smoke_rpc_budget(budget, SMOKE_RPC_BUDGET_PROFILE_ID, SMOKE_RPC_BUDGET_AUTHORIZED_AT)
        cfg = {"smoke_rpc_budget_state":str(budget),"smoke_rpc_budget_profile_id":SMOKE_RPC_BUDGET_PROFILE_ID,
            "smoke_rpc_budget_limit":300,"smoke_rpc_ledger_path":str(root/"r5-requests.jsonl"),
            "smoke_rpc_raw_dir":str(link)}
        config_path = root / "config.json"; config_path.write_text(json.dumps(cfg))
        with self.assertRaisesRegex(ValueError, "symlinks|R3"):
            PrelaunchChecker(config_path, "0x"+"11"*20, "source", "0x"+"22"*20,
                budget_state_path=budget)

    def test_sender_rpc_counts_success_and_http_failure_in_persistent_r5_ledger(self):
        for case in ("success", "http429"):
            root = self.DATA / "fixtures" / f"rpc-{case}-{os.getpid()}-{time.time_ns()}"
            root.mkdir(parents=True, exist_ok=False)
            budget = root / "r5-budget.json"
            initialize_smoke_rpc_budget(budget, SMOKE_RPC_BUDGET_PROFILE_ID, SMOKE_RPC_BUDGET_AUTHORIZED_AT)
            endpoint = "https://base.drpc.org"
            cfg = {"live": False, "chain_id": 8453, "rpc_endpoints": [endpoint],
                "work_dir": str(root / "work"), "key_path": str(root / "no-key-read"),
                "contract_address": "0x" + "44" * 20, "live_stop_file": str(root / "STOP"),
                "smoke_rpc_budget_state": str(budget), "smoke_rpc_budget_limit": SMOKE_RPC_BUDGET_LIMIT,
                "smoke_rpc_budget_profile_id": SMOKE_RPC_BUDGET_PROFILE_ID,
                "smoke_rpc_ledger_path": str(root / "r5-requests.jsonl"),
                "smoke_rpc_raw_dir": str(root / "r5-raw"),
                "smoke_host_rate_state_path": str(root / "host-rate.json"),
                "smoke_host_guard_dir": str(root / "host-guard")}
            runner = Sender(cfg, smoke_mode=True, smoke_send_approved=True)
            class Response:
                status = 200
                def __enter__(self): return self
                def __exit__(self, *_): return False
                def read(self): return b'{"jsonrpc":"2.0","id":1,"result":"0x2105"}'
            response = Response()
            error = urllib.request.HTTPError(endpoint, 429, "Too Many", {}, io.BytesIO(b"429"))
            with patch("sender.dispatch_shared_rpc"), \
                 patch.object(runner, "endpoint_rpc", wraps=runner.endpoint_rpc) as _real, \
                 patch("sender.HOST_RPC_GUARD.acquire", return_value=nullcontext()), \
                 patch("sender.urllib.request.urlopen", side_effect=error if case == "http429" else None,
                       return_value=response):
                if case == "success":
                    self.assertEqual(runner.endpoint_rpc(endpoint, "eth_chainId", []), "0x2105")
                else:
                    with self.assertRaisesRegex(SenderError, "429"):
                        runner.endpoint_rpc(endpoint, "eth_chainId", [])
            state = json.loads(budget.read_text())
            self.assertEqual(state["used"], 1)
            rows = [json.loads(line) for line in (root / "r5-requests.jsonl").read_text().splitlines()]
            self.assertEqual([row["kind"] for row in rows], ["PRE", "UPDATE"])
            self.assertEqual(rows[-1]["http_status"], 200 if case == "success" else 429)

    def test_budget_exhaustion_during_settlement_latches_unknown_and_stop(self):
        runner, _calls, root = self.submit_at_remaining(82)
        state = json.loads((root / "r5-budget.json").read_text())
        state["reserved_signing"] = {"id": "mock-inflight", "remaining": 0,
            "upper_bound": SMOKE_SIGNING_PATH_UPPER_BOUND, "closeout_reserve": SMOKE_SETTLEMENT_RESERVE}
        (root / "r5-budget.json").write_text(json.dumps(state))
        runner.smoke_budget_reservation_id = "mock-inflight"
        runner.config["receipt_timeout_s"] = 1
        with self.assertRaisesRegex(SenderError, "RPC budget reservation failed"):
            runner.settle_receipt({"tx_hash": "0x" + "11" * 32, "send_block": 100})
        stop = json.loads(runner.breaker_file.read_text())
        self.assertIn("UNKNOWN", stop["reason"])
        self.assertIn("STOP", stop["reason"].upper())
        self.assertEqual(json.loads((root / "r5-budget.json").read_text())["reserved_signing"]["id"],
                         "mock-inflight")

    def test_confirmation_depth_15_polls_at_two_seconds(self):
        runner, _calls, root = self.submit_at_remaining(100)
        receipt = {"status": "0x0", "gasUsed": "0x2710", "blockNumber": "0x64",
            "transactionIndex": "0x0", "effectiveGasPrice": "0x1", "l1Fee": "0x0"}
        heads = iter(("0x72", "0x73"))
        requests, waits = [], []
        def mock_rpc(_endpoint, method, _params):
            requests.append(method)
            if method == "eth_getTransactionReceipt": return receipt
            if method == "eth_blockNumber": return next(heads)
            raise AssertionError(method)
        with patch.object(runner, "endpoint_rpc", side_effect=mock_rpc), \
             patch.object(runner, "smoke_trace_health_selector", return_value="0xddeb79ba"), \
             patch("sender.time.sleep", side_effect=waits.append):
            row = runner.settle_receipt({"tx_hash": "0x" + "22" * 32, "send_block": 100,
                "base_fee": 1, "market_id": "0x" + "33" * 32, "borrower": "0x" + "44" * 20,
                "signal_block": 99, "signal_fb_index": 0, "opp_to_send_ms": 1,
                "estimated_usd": 0.001, "estimated_fee_wei": 1})
        self.assertEqual(row["block"], 100)
        self.assertEqual(requests, ["eth_getTransactionReceipt", "eth_blockNumber", "eth_blockNumber"])
        self.assertEqual(waits, [2.0])
        self.assertFalse((root / "work" / "circuit_breaker.json").exists())

    def test_pending_receipt_poll_waits_two_seconds_and_times_out_unknown(self):
        runner, _calls, root = self.submit_at_remaining(100)
        runner.config["receipt_timeout_s"] = 30
        requests, waits = [], []
        def mock_rpc(_endpoint, method, _params):
            requests.append(method)
            if method == "eth_getTransactionReceipt": return None
            if method == "eth_blockNumber": return "0x65"
            raise AssertionError(method)
        with patch.object(runner, "endpoint_rpc", side_effect=mock_rpc), \
             patch("sender.time.sleep", side_effect=waits.append), \
             self.assertRaisesRegex(SenderError, "receipt timeout"):
            runner.settle_receipt({"tx_hash": "0x" + "33" * 32, "send_block": 100})
        self.assertEqual(requests, ["eth_getTransactionReceipt", "eth_blockNumber"] * 15)
        self.assertEqual(waits, [2.0] * 15)
        stop = json.loads(runner.breaker_file.read_text())
        self.assertIn("UNKNOWN+STOP", stop["reason"])


@unittest.skipUnless(shutil.which("anvil"), "anvil unavailable")
class SenderAnvilTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            cls.port = sock.getsockname()[1]
        cls.proc = subprocess.Popen(
            ["anvil", "--chain-id", "31337", "--port", str(cls.port)],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        cls.url = f"http://127.0.0.1:{cls.port}"
        deadline = time.time() + 10
        while time.time() < deadline:
            try:
                import sender
                if int(sender.rpc(cls.url, "eth_chainId", []), 16) == 31337:
                    break
            except Exception:
                time.sleep(0.1)
        else:
            raise RuntimeError("local Anvil did not start")

    @classmethod
    def tearDownClass(cls):
        cls.proc.terminate()
        cls.proc.wait(timeout=5)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.account = Account.create()
        self.key_path = root / "synthetic_anvil_key"
        self.key_path.write_text(self.account.key.hex(), encoding="ascii")
        self.key_path.chmod(0o600)
        import sender
        sender.rpc(self.url, "anvil_setBalance", [self.account.address, hex(10**20)])
        self.config = {
            "chain_id": 31337,
            "rpc_endpoints": [self.url],
            "work_dir": str(root / "run"),
            "key_path": str(self.key_path),
            "contract_address": "0x0000000000000000000000000000000000000099",
            "eth_usd": 3000,
            "loan_token_decimals_by_address": {"0x0000000000000000000000000000000000000011": 6},
            "loan_token_usd_by_address": {"0x0000000000000000000000000000000000000011": 1.0},
            "borrow_token_addresses": ["0x0000000000000000000000000000000000000011"],
            "daily_gas_limit_usd": 100,
            "gas_limit": 500000,
            "min_balance_wei": 0,
        }

    def tearDown(self):
        self.tmp.cleanup()

    def test_calldata_has_liquidate_selector_and_route(self):
        data = calldata_for(sample_opportunity(), 5_000_000)
        self.assertEqual(len(data[:4]), 4)
        self.assertGreater(len(data), 4 + 5 * 32)

    def test_min_profit_uses_gas_risk_and_five_dollar_floor(self):
        opportunity = sample_opportunity()
        floor = calculate_min_profit(21_000, 1_000_000_000, 3000, opportunity,
            self.config["loan_token_decimals_by_address"], self.config["loan_token_usd_by_address"],
            self.config["borrow_token_addresses"])
        self.assertEqual(floor, 5_000_000)
        gas_heavy = calculate_min_profit(700_000, 100_000_000_000, 3000, opportunity,
            self.config["loan_token_decimals_by_address"], self.config["loan_token_usd_by_address"],
            self.config["borrow_token_addresses"])
        less_risk = calculate_min_profit(700_000, 100_000_000_000, 3000, opportunity,
            self.config["loan_token_decimals_by_address"], self.config["loan_token_usd_by_address"],
            self.config["borrow_token_addresses"],
            revert_probability=0)
        self.assertGreater(gas_heavy, 5_000_000)
        self.assertGreater(gas_heavy, less_risk)

    def test_min_profit_uses_each_whitelisted_loan_token_units(self):
        address_map = {"usdc": "0x0000000000000000000000000000000000000011",
                       "eurc": "0x0000000000000000000000000000000000000021",
                       "weth": "0x4200000000000000000000000000000000000006",
                       "cbbtc": "0x0000000000000000000000000000000000000041"}
        decimals = {address_map["usdc"]: 6, address_map["eurc"]: 6,
                    address_map["weth"]: 18, address_map["cbbtc"]: 8}
        prices = {address_map["usdc"]: 1, address_map["eurc"]: 1,
                  address_map["weth"]: 3000, address_map["cbbtc"]: 100000}
        expected = {"usdc": 5_000_000, "eurc": 5_000_000,
                    "weth": 1_666_666_666_666_667, "cbbtc": 5_000}
        allowed = list(address_map.values())
        chainlink_cache = {"eth_usd": 3000.0, "eth_usd_guard_ok": True}
        verified_eth_usd = chainlink_cache["eth_usd"] if chainlink_cache["eth_usd_guard_ok"] is True else None
        for symbol, address in address_map.items():
            opportunity = sample_opportunity()
            opportunity["market_params"].update({"loan_token": address, "loan_token_symbol": symbol,
                                                  "loan_token_decimals": decimals[address]})
            opportunity["loan_token_usd"] = prices[address]
            got = calculate_min_profit(21_000, 1_000_000_000, 3000, opportunity, decimals, prices, allowed,
                verified_eth_usd=verified_eth_usd if symbol == "weth" else None)
            self.assertEqual(got, expected[symbol], symbol)

    def test_min_profit_fails_closed_on_metadata_mismatch_missing_price_and_non_whitelist(self):
        opportunity = sample_opportunity()
        mismatch_decimals = dict(opportunity, loan_token_decimals=18)
        with self.assertRaisesRegex(ValueError, "decimals does not match"):
            calculate_min_profit(21_000, 1_000_000_000, 3000, mismatch_decimals,
                self.config["loan_token_decimals_by_address"], self.config["loan_token_usd_by_address"],
                self.config["borrow_token_addresses"])
        mismatch_price = dict(opportunity, loan_token_usd=0.99)
        with self.assertRaisesRegex(ValueError, "does not match configuration"):
            calculate_min_profit(21_000, 1_000_000_000, 3000, mismatch_price,
                self.config["loan_token_decimals_by_address"], self.config["loan_token_usd_by_address"],
                self.config["borrow_token_addresses"])
        with self.assertRaisesRegex(ValueError, "USD price configuration"):
            calculate_min_profit(21_000, 1_000_000_000, 3000, opportunity,
                self.config["loan_token_decimals_by_address"], {}, self.config["borrow_token_addresses"])
        bad = sample_opportunity(); bad["market_params"]["loan_token_symbol"] = "DAI"
        with self.assertRaisesRegex(ValueError, "outside .* whitelist"):
            calculate_min_profit(21_000, 1_000_000_000, 3000, bad,
                self.config["loan_token_decimals_by_address"], self.config["loan_token_usd_by_address"],
                self.config["borrow_token_addresses"])

    def test_legacy_single_token_price_config_is_rejected(self):
        config = dict(self.config, eth_per_loan_token=0.5)
        with self.assertRaisesRegex(SenderError, "obsolete single-token"):
            Sender(config)

    def test_calldata_uses_supplied_min_profit_and_requires_positive_min_out(self):
        opportunity = sample_opportunity()
        opportunity["min_profit"] = 999
        self.assertTrue(calldata_for(opportunity, 5_000_000))
        opportunity["route"][0]["min_out"] = 0
        with self.assertRaisesRegex(SenderError, "min_out"):
            calldata_for(opportunity, 5_000_000)

    def test_fast_opportunity_path_has_no_prefetch_rpc_and_under_five_ms(self):
        import sender

        call_order = []
        class Signed:
            hash = bytes.fromhex("11" * 32)
            raw_transaction = b"\x01\x02"
        class MockAccount:
            def sign_transaction(self, tx):
                call_order.append("sign")
                self.tx = tx
                return Signed()

        runner = Sender(self.config)
        runner.account = MockAccount()
        runner.cache = {"nonce": 4, "balance": 10**21, "base_fee": 100,
                        "today_cost_usd": 0.0}
        opportunity = sample_opportunity(block=8)
        opportunity["signal"]["base_fee"] = 200
        def encode_mock(*_args):
            call_order.append("encode")
            return b"\x12\x34\x56\x78"
        def broadcast_mock(raw):
            call_order.append("broadcast")
            self.assertEqual(raw, "0x0102")
            return "0x" + "11" * 32

        with patch("sender.rpc", side_effect=AssertionError("RPC on opportunity path")) as rpc_mock, \
             patch("sender.calldata_for", side_effect=encode_mock), \
             patch.object(runner, "send_to_endpoints", side_effect=broadcast_mock):
            submitted = runner.submit_fast(opportunity)
        rpc_mock.assert_not_called()
        self.assertEqual(call_order, ["encode", "sign", "broadcast"])
        print(f"mock opp_to_send_ms={submitted['opp_to_send_ms']:.3f}")
        self.assertLess(submitted["opp_to_send_ms"], 5.0)
        self.assertEqual(runner.cache["base_fee"], 200)
        event = json.loads((Path(self.config["work_dir"]) / "events.jsonl").read_text().splitlines()[-1])
        self.assertLess(event["opp_to_send_ms"], 5.0)

    def test_lowercase_contract_address_is_checksummed_before_signing(self):
        lower = "0xabcdefabcdefabcdefabcdefabcdefabcdefabcd"
        runner = Sender(dict(self.config, contract_address=lower))
        runner.account = self.account
        runner.cache = {"nonce": 0, "balance": 10**21, "base_fee": 100,
                        "today_cost_usd": 0.0}
        captured = {}
        original_sign = self.account.sign_transaction
        def sign(tx):
            captured["tx"] = tx
            captured["signed"] = original_sign(tx)
            return captured["signed"]
        def broadcast(raw):
            self.assertEqual(raw, "0x" + captured["signed"].raw_transaction.hex())
            return "0x" + captured["signed"].hash.hex()

        with patch.object(self.account, "sign_transaction", side_effect=sign), \
             patch.object(runner, "send_to_endpoints", side_effect=broadcast), \
             patch("sender.rpc") as rpc_mock:
            runner.submit_fast(sample_opportunity(block=9))
        self.assertEqual(captured["tx"]["to"], to_checksum_address(lower))
        self.assertNotEqual(captured["tx"]["to"], lower)
        rpc_mock.assert_not_called()

    def test_anvil_send_receipt_fee_accounting_and_dedup(self):
        runner = Sender(self.config)
        summary = runner.run([sample_opportunity(block=5)])
        self.assertEqual(summary, {"processed": 1, "successes": 1, "reverts": 0})
        result = json.loads((Path(self.config["work_dir"]) / "results.jsonl").read_text())
        fee = json.loads((Path(self.config["work_dir"]) / "fees.jsonl").read_text())
        self.assertEqual(result["status"], 1)
        self.assertGreater(result["gas_used"], 21000)
        self.assertGreater(int(fee["total_fee_wei"]), 0)
        self.assertEqual(runner.run([sample_opportunity(block=6)] )["processed"], 0)

    def test_three_mined_reverts_open_circuit_breaker(self):
        import sender
        target = self.config["contract_address"]
        sender.rpc(self.url, "anvil_setCode", [target, "0x60006000fd"])
        for i in range(3):
            runner = Sender(self.config)
            opportunity = sample_opportunity(block=10 + i, borrower_suffix=f"{i + 1:02x}")
            if i < 2:
                self.assertEqual(runner.run([opportunity])["reverts"], 1)
            else:
                with self.assertRaises(CircuitBreaker):
                    runner.run([opportunity])
        breaker = json.loads((Path(self.config["work_dir"]) / "circuit_breaker.json").read_text())
        self.assertEqual(breaker["consecutive_reverts"], 3)
        rows = (Path(self.config["work_dir"]) / "results.jsonl").read_text().splitlines()
        self.assertEqual(len(rows), 3)
        self.assertTrue(all(json.loads(row)["status"] == 0 for row in rows))
        with patch("sender.rpc") as mocked:
            with self.assertRaisesRegex(CircuitBreaker, "latched"):
                Sender(self.config).run([])
            mocked.assert_not_called()

    def test_daily_cap_refuses_broadcast(self):
        self.config["daily_gas_limit_usd"] = 0
        runner = Sender(self.config)
        with patch("sender.rpc", wraps=__import__("sender").rpc) as mocked:
            with self.assertRaisesRegex(SenderError, "daily gas cap"):
                runner.run([sample_opportunity()])
        self.assertFalse((Path(self.config["work_dir"]) / "results.jsonl").exists())
        self.assertFalse(any(call.args[1] == "eth_sendRawTransaction" for call in mocked.call_args_list))

    def test_stop_switch_and_insecure_key_mode_fail_before_rpc(self):
        run_dir = Path(self.config["work_dir"])
        run_dir.mkdir()
        (run_dir / "SEND_STOP").touch()
        with patch("sender.rpc") as mocked:
            with self.assertRaisesRegex(SenderError, "SEND_STOP"):
                Sender(self.config).run([sample_opportunity()])
            mocked.assert_not_called()
        self.key_path.chmod(0o644)
        bad_key_config = dict(self.config, work_dir=str(Path(self.tmp.name) / "bad-key-run"))
        with patch("sender.rpc") as mocked:
            with self.assertRaisesRegex(SenderError, "mode 0600"):
                Sender(bad_key_config).run([sample_opportunity()])
            mocked.assert_not_called()

    def test_non_anvil_configuration_rejected_without_contact(self):
        config = dict(self.config, chain_id=8453, rpc_endpoints=["https://mainnet.base.org"])
        with patch("sender.rpc") as mocked:
            with self.assertRaisesRegex(SenderError, "live gate rejected"):
                Sender(config).run([])
            mocked.assert_not_called()

    def test_http_rpc_sets_sender_user_agent(self):
        import sender

        class Response:
            def __enter__(self): return self
            def __exit__(self, *_args): return False
            def read(self): return b'{"jsonrpc":"2.0","id":1,"result":"0x1"}'

        seen = []
        def fake_urlopen(request, timeout=0):
            seen.append(request.get_header("User-agent"))
            return Response()
        with patch("urllib.request.urlopen", side_effect=fake_urlopen):
            self.assertEqual(sender.rpc("http://127.0.0.1", "eth_chainId", []), "0x1")
        self.assertEqual(seen, ["c112-base-liq-sender/1.0"])


class S1FinalGateTests(unittest.TestCase):
    def good_opportunity(self):
        return {"s1_eligible":True,"market_params":{"loan_token":"0x0000000000000000000000000000000000000011",
                "loan_token_symbol":"USDC"},"collateral_policy":{"verified_contract":True,
                "fee_on_transfer":False,"rebasing":False,"pausable_or_blacklist":False,
                "upgradeable_proxy":False,"transfer_hooks":False,"oracle_type":"chainlink","tier":"mainstream"},
                "repay_usd":500,"route_depth_usd":1000,"est_profit_usd":20,"loan_token_usd":1}
    def test_borrow_token_whitelist_and_address(self):
        validate_opportunity(self.good_opportunity(),["0x0000000000000000000000000000000000000011"])
        bad=self.good_opportunity();bad["market_params"]["loan_token_symbol"]="DAI"
        with self.assertRaisesRegex(S1GateError,"whitelist"):validate_opportunity(bad,[bad["market_params"]["loan_token"]])
        with self.assertRaisesRegex(S1GateError,"address"):validate_opportunity(self.good_opportunity(),[])
    def test_collateral_hard_filters_and_route_depth(self):
        for key in ("fee_on_transfer","rebasing","transfer_hooks"):
            bad=self.good_opportunity();bad["collateral_policy"][key]=True
            with self.subTest(key=key),self.assertRaisesRegex(S1GateError,"hard filter"):validate_opportunity(bad,[bad["market_params"]["loan_token"]])
        bad=self.good_opportunity();bad["collateral_policy"]["pausable_or_blacklist"]=True
        with self.assertRaisesRegex(S1GateError,"pausable_or_blacklist"):
            validate_opportunity(bad,[bad["market_params"]["loan_token"]])
        bad=self.good_opportunity();bad["collateral_policy"]["upgradeable_proxy"]=True
        with self.assertRaisesRegex(S1GateError,"upgradeable"):
            validate_opportunity(bad,[bad["market_params"]["loan_token"]])
        bad=self.good_opportunity();bad["collateral_policy"]["oracle_type"]="custom"
        with self.assertRaisesRegex(S1GateError,"oracle"):validate_opportunity(bad,[bad["market_params"]["loan_token"]])
        bad=self.good_opportunity();bad["route_depth_usd"]=999
        with self.assertRaisesRegex(S1GateError,"2x"):validate_opportunity(bad,[bad["market_params"]["loan_token"]])
    def test_tier_repay_limits(self):
        item=self.good_opportunity();item["collateral_policy"]["tier"]="secondary";item["repay_usd"]=200.01
        with self.assertRaisesRegex(S1GateError,r"\$200"):validate_opportunity(item,[item["market_params"]["loan_token"]])
        item=self.good_opportunity();item["repay_usd"]=500.01
        with self.assertRaisesRegex(S1GateError,r"\$500"):validate_opportunity(item,[item["market_params"]["loan_token"]])
    def test_priority_cap_is_min_of_ten_percent_and_150(self):
        tip,cost=calculate_s1_priority_fee(10,100_000,1_000_000_000,3000)
        self.assertAlmostEqual(100_000*tip/1e18*3000,1.0,places=6)
        tip,_=calculate_s1_priority_fee(100,100_000,1_000_000_000,3000)
        self.assertAlmostEqual(100_000*tip/1e18*3000,1.5,places=6)
    def test_sender_rejects_priority_cap_raising_configuration(self):
        with tempfile.TemporaryDirectory() as td, self.assertRaisesRegex(SenderError,"bid-cap override"):
            Sender({"s1_mode":True,"live":True,"chain_id":8453,"rpc_endpoints":["http://127.0.0.1"],
                "work_dir":td,"key_path":str(Path(td)/"key"),"priority_cap_usd":100})
    def test_daily_gas_attempt_loss_balance_and_stop_switch(self):
        check_daily_gas(2,1,1)
        with self.assertRaisesRegex(S1GateError,r"\$20"):check_daily_gas(19,1,0.01)
        check_daily_attempts(19)
        with self.assertRaisesRegex(S1GateError,"20"):check_daily_attempts(20)
        with self.assertRaisesRegex(S1GateError,r"\$10"):check_net_loss(-10)
        with self.assertRaisesRegex(S1GateError,r"\$40"):check_balance(1,3000)
        with tempfile.TemporaryDirectory() as td:
            path=Path(td)/"LIVE_STOP_BASE";check_live_stop(path);path.touch()
            with self.assertRaisesRegex(S1GateError,"LIVE_STOP_BASE"):check_live_stop(path)
    def test_live_default_ack_chain_host_and_endpoint_gates(self):
        base={"live":False,"chain_id":8453,"live_host_id":"host","rpc_endpoints":["https://rpc.example"],"live_endpoint_hosts":["rpc.example"]}
        with self.assertRaisesRegex(S1GateError,"LIVE"):validate_live_config(base,True,"host")
        base["live"]=True
        with self.assertRaisesRegex(S1GateError,"acknowledgment"):validate_live_config(base,False,"host")
        with self.assertRaisesRegex(S1GateError,"host"):validate_live_config(base,True,"other")
        validate_live_config(base,True,"host")
        bad=dict(base,chain_id=1)
        with self.assertRaisesRegex(S1GateError,"8453"):validate_live_config(bad,True,"host")
        bad=dict(base,rpc_endpoints=["http://rpc.example"])
        with self.assertRaisesRegex(S1GateError,"HTTPS"):validate_live_config(bad,True,"host")
        bad=dict(base,rpc_endpoints=["https://rpc.example","https://rpc.example"])
        with self.assertRaisesRegex(S1GateError,"exactly one"):validate_live_config(bad,True,"host")
    def test_72h_three_attempt_and_ten_attempt_reviews(self):
        check_runtime_window(100,200)
        with self.assertRaisesRegex(S1GateError,"72-hour"):check_runtime_window(0,72*3600)
        check_human_review(2,False)
        with self.assertRaisesRegex(S1GateError,"first 3"):check_human_review(3,False)
        check_human_review(3,True)
        with self.assertRaisesRegex(S1GateError,"10-attempt"):check_human_review(10,True)
    def test_connection_gate_serializes_and_stops_on_4xx(self):
        gate=SerializedEndpointGate(sleep=lambda _:None)
        gate.call(lambda:"ok")
        class HttpError(Exception):code=429
        with self.assertRaisesRegex(S1GateError,"429"):gate.call(lambda:(_ for _ in ()).throw(HttpError()))
        with self.assertRaisesRegex(S1GateError,"stopped"):gate.call(lambda:"should not happen")
        self.assertEqual(gate.max_active,1)
    def test_status_and_gas_threshold_classify_early_health_reverts(self):
        self.assertTrue(is_early_health_revert({"status":0,"gasUsed":74_914}))
        self.assertTrue(is_early_health_revert({"status":"0x0","gasUsed":"0x1869f"}))
        self.assertTrue(is_early_health_revert({"status":0,"gasUsed":129_999}))
        self.assertFalse(is_early_health_revert({"status":0,"gasUsed":130_000}))
        self.assertFalse(is_early_health_revert({"status":1,"gasUsed":50_000}))
    def test_health_guard_reverts_are_separate_from_s1_attempt_counter(self):
        with tempfile.TemporaryDirectory() as td:
            runner=Sender({"rpc_endpoints":["https://example.invalid"],"chain_id":8453,
                           "work_dir":td,"key_path":str(Path(td)/"unused")})
            day=__import__("datetime").datetime.now(__import__("datetime").timezone.utc).date().isoformat()
            for tx_hash, gas, early in (("0x01",74_914,True),("0x02",99_999,True),
                                         ("0x03",100_000,False),("0x04",50_000,False)):
                runner._append(runner.attempts_file,{"kind":"attempt","utc_day":day,"tx_hash":tx_hash})
                runner._append(runner.attempts_file,{"kind":"outcome","utc_day":day,"tx_hash":tx_hash,
                    "early_health_check_revert":early,"status":0,"gas_used":gas})
            self.assertEqual(runner.s1_daily_attempts(),2)
            self.assertEqual(runner.s1_total_attempts(),2)
            self.assertEqual(runner.s1_early_revert_count(),2)


class MorphoCrashGateTests(unittest.TestCase):
    FIXTURE=Path(__file__).resolve().parent/"fixtures/base_morpho_liquidations_20261008_burst.jsonl"
    def test_five_real_base_receipt_logs_within_28_seconds_pause_s1_and_notify_once(self):
        rows=[json.loads(line) for line in self.FIXTURE.read_text().splitlines() if line.strip()]
        self.assertEqual(len(rows),5)
        self.assertTrue(all(row["chain_id"]==8453 for row in rows))
        self.assertTrue(all(row["source"]=="eth_getTransactionReceipt mainnet.base.org" for row in rows))
        timestamps=[row["block_timestamp"] for row in rows]
        self.assertEqual(max(timestamps)-min(timestamps),28)
        self.assertEqual(len({(row["transactionHash"],row["logIndex"]) for row in rows}),5)
        with tempfile.TemporaryDirectory() as td:
            notified=[];gate=MorphoCrashGate(Path(td)/"state.json",Path(td)/"events.jsonl",notified.append)
            last=gate.ingest(rows,observed_at=max(timestamps))
            self.assertEqual(last["count_60s"],5);self.assertTrue(last["triggered"])
            self.assertEqual(len(notified),1)
            with self.assertRaisesRegex(S1GateError,"Morpho Liquidate burst"):
                gate.require_s1_allowed(300_000)
            event_rows=[json.loads(line) for line in Path(td,"events.jsonl").read_text().splitlines()]
            pause=[row for row in event_rows if row["kind"]=="morpho_crash_pause"]
            self.assertEqual(len(pause),1);self.assertEqual(pause[0]["count_60s"],5)

    def test_duplicate_handwritten_log_is_only_a_counterexample_not_a_burst(self):
        row=json.loads(self.FIXTURE.read_text().splitlines()[0])
        rows=[dict(row) for _ in range(4)]
        with tempfile.TemporaryDirectory() as td:
            gate=MorphoCrashGate(Path(td)/"state.json",Path(td)/"events.jsonl")
            result=gate.ingest(rows,observed_at=row["block_timestamp"])
            self.assertEqual(result["count_60s"],1)
            self.assertFalse(result["triggered"])
            self.assertFalse(gate.paused)

    def test_pause_does_not_auto_clear_and_user_resume_allows_685k_gas(self):
        rows=[json.loads(line) for line in self.FIXTURE.read_text().splitlines() if line.strip()]
        start=float(rows[0]["block_timestamp"])
        with tempfile.TemporaryDirectory() as td:
            state=Path(td)/"state.json";gate=MorphoCrashGate(state,Path(td)/"events.jsonl")
            gate.ingest(rows,observed_at=start)
            gate.ingest([],observed_at=start+WINDOW_SECONDS+1)
            reloaded=MorphoCrashGate(state,Path(td)/"events.jsonl")
            self.assertTrue(reloaded.paused)
            with self.assertRaisesRegex(S1GateError,"latched"):
                reloaded.require_s1_allowed(200_000)
            with self.assertRaisesRegex(S1GateError,"explicit user decision"):
                reloaded.resume_after_user_decision(acknowledged=False)
            reloaded.resume_after_user_decision(acknowledged=True)
            reloaded.require_s1_allowed(685_000,today_utc=reloaded.crash_day)

    def test_rpc_log_filter_requires_morpho_blue_and_liquidate_topic(self):
        valid={"address":MORPHO_BLUE_ADDRESS,"topics":[LIQUIDATE_TOPIC],
               "transactionHash":"0x"+"11"*32,"logIndex":"0x2","blockNumber":"0x10"}
        invalid={**valid,"address":"0x0000000000000000000000000000000000000001"}
        with tempfile.TemporaryDirectory() as td:
            gate=MorphoCrashGate(Path(td)/"state.json",Path(td)/"events.jsonl")
            got=gate.ingest([valid,invalid],observed_at=1000)
            self.assertEqual(got["count_60s"],1)

    def test_s1_sender_refuses_opportunity_when_persisted_crash_latch_is_set(self):
        rows=[json.loads(line) for line in self.FIXTURE.read_text().splitlines() if line.strip()]
        with tempfile.TemporaryDirectory() as td:
            with patch("sender.t2_notify_cgen") as notify_mock, patch("crash_gate.t2_notify_cgen") as real_notify:
                runner=Sender({"s1_mode":True,"live":True,"chain_id":8453,
                    "rpc_endpoints":["http://127.0.0.1:18545"],"work_dir":td,"key_path":str(Path(td)/"key")})
                runner.crash_gate.ingest(rows,observed_at=rows[0]["block_timestamp"])
                runner.cache.update({"morpho_crash_monitor_ok":True,"balance":10**20,"eth_usd":3000})
                with self.assertRaisesRegex(SenderError,"crash pause is latched"):
                    runner.s1_validate_attempt(S1FinalGateTests().good_opportunity(),300_000,1)
                notify_mock.assert_called_once()
                real_notify.assert_not_called()


class F123EthUsdGuardTests(unittest.TestCase):
    def make_runner(self, root: Path) -> Sender:
        return Sender({"s1_mode":True,"live":True,"chain_id":8453,
            "rpc_endpoints":["https://example.invalid"],"work_dir":str(root),
            "key_path":str(root/"unused"),"contract_address":"0x0000000000000000000000000000000000000099",
            "loan_token_addresses":[],"loan_token_decimals_by_address":{},"loan_token_usd_by_address":{},
            "borrow_token_addresses":[],
            "eth_usd":3000,"eth_usd_feed_address":"0x0000000000000000000000000000000000000088",
            "eth_usd_feed_decimals":8})

    @staticmethod
    def round_data(price: float, updated_at: int | None = None) -> str:
        from eth_abi import encode
        from eth_utils import to_hex
        now = int(time.time())
        updated = now if updated_at is None else updated_at
        raw = encode(["uint80","int256","uint256","uint256","uint80"],
                     [1,int(price*1e8),now,updated,1])
        return to_hex(raw)

    def refresh_with_feed(self, runner: Sender, feed_result):
        runner.account = Account.create()
        def endpoint(_url, method, _params):
            if method == "eth_call":
                if isinstance(feed_result, Exception): raise feed_result
                return feed_result
            if method == "eth_getTransactionCount": return "0x0"
            if method == "eth_getBalance": return hex(10**20)
            if method == "eth_getBlockByNumber": return {"baseFeePerGas":"0x1","number":"0x64"}
            if method == "eth_getLogs": return []
            raise AssertionError(method)
        with patch.object(runner,"endpoint_rpc",side_effect=endpoint):
            return runner.refresh_cache()

    def test_eth_usd_deviation_4_9_percent_is_accepted_and_cached(self):
        for price in (3147.0,2853.0):
            with self.subTest(price=price),tempfile.TemporaryDirectory() as td:
                runner=self.make_runner(Path(td))
                cache=self.refresh_with_feed(runner,self.round_data(price))
                self.assertAlmostEqual(cache["eth_usd"],price,places=6)
                self.assertTrue(cache["eth_usd_guard_ok"])

    def test_static_weth_price_is_the_chainlink_deviation_reference(self):
        with tempfile.TemporaryDirectory() as td:
            config=self.make_runner(Path(td)).config
            config["eth_usd"]=1000
            config["loan_token_usd_by_address"]={"0x4200000000000000000000000000000000000006":3000}
            runner=Sender(config)
            with patch.object(runner,"endpoint_rpc",return_value=self.round_data(3147)):
                self.assertAlmostEqual(runner.read_verified_eth_usd("https://example.invalid"),3147.0)
            with patch.object(runner,"endpoint_rpc",return_value=self.round_data(3153)):
                with self.assertRaisesRegex(SenderError,"deviates from config"):
                    runner.read_verified_eth_usd("https://example.invalid")

    def assert_price_stop(self, feed_result):
        with tempfile.TemporaryDirectory() as td:
            runner=self.make_runner(Path(td))
            with self.assertRaisesRegex(CircuitBreaker,"Chainlink ETH/USD validation failed"):
                self.refresh_with_feed(runner,feed_result)
            self.assertTrue(runner.breaker_file.is_file())
            with self.assertRaisesRegex(CircuitBreaker,"latched"):
                runner.check_stops()

    def test_eth_usd_deviation_5_1_percent_stops_sender(self):
        for price in (3153.0,2847.0):
            with self.subTest(price=price):
                self.assert_price_stop(self.round_data(price))

    def test_stale_eth_usd_observation_stops_sender(self):
        self.assert_price_stop(self.round_data(3000.0,int(time.time())-3601))

    def test_chainlink_rpc_error_stops_sender(self):
        self.assert_price_stop(SenderError("mock RPC failure"))


class F123MinProfitTests(unittest.TestCase):
    def setUp(self):
        self.addresses={"usdc":"0x0000000000000000000000000000000000000011",
            "eurc":"0x0000000000000000000000000000000000000021",
            "weth":"0x4200000000000000000000000000000000000006",
            "cbbtc":"0x0000000000000000000000000000000000000041"}
        self.decimals={self.addresses["usdc"]:6,self.addresses["eurc"]:6,
            self.addresses["weth"]:18,self.addresses["cbbtc"]:8}
        self.prices={self.addresses["usdc"]:1,self.addresses["eurc"]:1,
            self.addresses["weth"]:3000,self.addresses["cbbtc"]:100000}

    def opportunity(self,symbol):
        address=self.addresses[symbol]
        return {"market_params":{"loan_token":address,"loan_token_symbol":symbol,
            "loan_token_decimals":self.decimals[address]},"loan_token_usd":self.prices[address]}

    def test_all_four_borrow_assets_floor_to_five_usd_in_configured_units(self):
        expected={"usdc":5_000_000,"eurc":5_000_000,
            "weth":1_666_666_666_666_667,"cbbtc":5_000}
        for symbol,raw in expected.items():
            with self.subTest(symbol=symbol):
                self.assertEqual(calculate_min_profit(21_000,1_000_000_000,3000,
                    self.opportunity(symbol),self.decimals,self.prices,list(self.addresses.values()),verified_eth_usd=3000),raw)

    def test_metadata_price_and_address_whitelist_fail_closed(self):
        op=self.opportunity("weth");op["market_params"]["loan_token_decimals"]=6
        with self.assertRaisesRegex(ValueError,"decimals does not match"):
            calculate_min_profit(21_000,1_000_000_000,3000,op,self.decimals,self.prices,list(self.addresses.values()),verified_eth_usd=3000)
        op=self.opportunity("weth");op["loan_token_usd"]=1
        self.assertGreater(calculate_min_profit(21_000,1_000_000_000,3000,op,self.decimals,
            self.prices,list(self.addresses.values()),verified_eth_usd=3000),0)
        with self.assertRaisesRegex(ValueError,"validated Chainlink"):
            calculate_min_profit(21_000,1_000_000_000,3000,self.opportunity("weth"),self.decimals,{},list(self.addresses.values()))
        with self.assertRaisesRegex(ValueError,"configured whitelist"):
            calculate_min_profit(21_000,1_000_000_000,3000,self.opportunity("weth"),self.decimals,self.prices,[],verified_eth_usd=3000)

    def test_legacy_single_token_configuration_is_rejected(self):
        with self.assertRaisesRegex(SenderError,"obsolete single-token"):
            Sender({"rpc_endpoints":["http://127.0.0.1"],"chain_id":31337,
                    "work_dir":"/tmp/unused","key_path":"/tmp/unused",
                    "loan_token_decimals":6})

    def test_weth_min_profit_never_below_five_dollar_equivalent(self):
        raw=calculate_min_profit(700_000,100_000_000_000,3000,self.opportunity("weth"),
            self.decimals,self.prices,list(self.addresses.values()),verified_eth_usd=3000)
        self.assertGreaterEqual(raw,1_666_666_666_666_667)

    def test_weth_uses_validated_dynamic_chainlink_price(self):
        args=(21_000,1_000_000_000,3000,self.opportunity("weth"),self.decimals,
              self.prices,list(self.addresses.values()))
        low=calculate_min_profit(*args,verified_eth_usd=3000)
        high=calculate_min_profit(*args,verified_eth_usd=3150)
        self.assertNotEqual(high,low)

    def test_weth_without_validated_price_or_with_noncanonical_address_fails_closed(self):
        args=(21_000,1_000_000_000,3000,self.opportunity("weth"),self.decimals,
              self.prices,list(self.addresses.values()))
        with self.assertRaisesRegex(ValueError,"validated Chainlink"):
            calculate_min_profit(*args)
        bad=self.opportunity("weth");bad["market_params"]["loan_token"]="0x0000000000000000000000000000000000000031"
        with self.assertRaisesRegex(ValueError,"canonical Base WETH"):
            calculate_min_profit(21_000,1_000_000_000,3000,bad,self.decimals,self.prices,
                list(self.addresses.values()),verified_eth_usd=3000)


class R12AReceiptTests(unittest.TestCase):
    def make_runner(self, root):
        return Sender({"rpc_endpoints":["http://127.0.0.1:18545"],"chain_id":31337,
            "work_dir":str(root),"key_path":str(root/"unused"),"eth_usd":3000})

    def submission(self):
        return {"tx_hash":"0x"+"11"*32,"base_fee":1,"market_id":"0x"+"22"*32,
            "borrower":"0x"+"33"*20,"signal_block":10,"signal_fb_index":0,"opp_to_send_ms":1,
            "estimated_usd":0.01,"estimated_fee_wei":1}

    def test_missing_status_latches_breaker_and_emits_event(self):
        with tempfile.TemporaryDirectory() as td:
            runner=self.make_runner(Path(td)); receipt={"gasUsed":"0x5208","blockNumber":"0x10","transactionIndex":"0x0"}
            with patch.object(runner,"endpoint_rpc",return_value=receipt),self.assertRaisesRegex(CircuitBreaker,"missing required fields: status"):
                runner.settle_receipt(self.submission())
            self.assertTrue(runner.breaker_file.is_file())
            self.assertIn('"status"',runner.breaker_file.read_text())
            event=json.loads(runner.events_file.read_text().splitlines()[-1])
            self.assertEqual(event["kind"],"receipt_missing_field");self.assertIn("status",event["missing_fields"])

    def test_explicit_success_and_revert_statuses_are_processed(self):
        for status,expected in (("0x1",1),("0x0",0)):
            with self.subTest(status=status),tempfile.TemporaryDirectory() as td:
                runner=self.make_runner(Path(td));receipt={"status":status,"gasUsed":"0x5208",
                    "blockNumber":"0x10","transactionIndex":"0x0","effectiveGasPrice":"0x1"}
                with patch.object(runner,"endpoint_rpc",return_value=receipt):
                    result=runner.settle_receipt(self.submission())
                self.assertEqual(result["status"],expected)

    def test_smoke_status_one_without_reconciled_profit_latches_stop(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)
            runner=Sender({"live":False,"chain_id":8453,"rpc_endpoints":["https://base.drpc.org"],
                "work_dir":str(root),"key_path":str(root/"unused"),"contract_address":"0x"+"44"*20,
                "eth_usd":2500,"receipt_timeout_s":1},smoke_mode=True,smoke_send_approved=True)
            runner.cache["eth_usd"]=2500
            receipt={"status":"0x1","gasUsed":"0x5208","blockNumber":"0x10","transactionIndex":"0x0",
                "effectiveGasPrice":"0x1","l1Fee":"0x1","logs":[]}
            def fake_rpc(endpoint,method,params):
                if method=="eth_getTransactionReceipt":return receipt
                if method=="eth_blockNumber":return "0x1f"
                raise AssertionError(method)
            submission={**self.submission(),"s1_loan_token_decimals":6,"s1_loan_token_usd":1.0,
                "loan_token":"0x"+"55"*20}
            with patch.object(runner,"endpoint_rpc",side_effect=fake_rpc), \
                 self.assertRaisesRegex(CircuitBreaker,"realized profit is unknown"):
                runner.settle_receipt(submission)
            stop=json.loads(runner.breaker_file.read_text())
            self.assertIn("successful S1 receipt missing Liquidated profit event",stop["reason"])

    def test_smoke_revert_with_other_or_unknown_replay_selector_latches_stop(self):
        tx_hash="0x"+"11"*32
        for trace in ({"error":"execution reverted","output":"0x12345678"},
                      RPCError("trace unavailable")):
            with self.subTest(trace=type(trace).__name__),tempfile.TemporaryDirectory() as td:
                root=Path(td)
                runner=Sender({"live":False,"chain_id":8453,"rpc_endpoints":["https://base.drpc.org"],
                    "work_dir":str(root),"key_path":str(root/"unused"),"contract_address":"0x"+"44"*20,
                    "eth_usd":2500,"receipt_timeout_s":1},smoke_mode=True,smoke_send_approved=True)
                runner.cache["eth_usd"]=2500
                receipt={"status":"0x0","gasUsed":"0x5208","blockNumber":"0x10","transactionIndex":"0x0",
                    "effectiveGasPrice":"0x1","l1Fee":"0x1"}
                def fake_rpc(endpoint,method,params):
                    if method=="eth_getTransactionReceipt":return receipt
                    if method=="eth_blockNumber":return "0x1f"
                    if method=="eth_getBlockByNumber":return {"transactions":[{"hash":tx_hash}]}
                    if method=="eth_getTransactionByHash":return {"blockNumber":"0x10","transactionIndex":"0x0"}
                    if method=="debug_traceTransaction":
                        if isinstance(trace,Exception):raise trace
                        return trace
                    raise AssertionError(method)
                with patch.object(runner,"endpoint_rpc",side_effect=fake_rpc), \
                     self.assertRaisesRegex(CircuitBreaker,"did not replay selector"):
                    runner.settle_receipt({**self.submission(),"tx_hash":tx_hash})
                self.assertTrue(runner.breaker_file.is_file())

    def test_smoke_actual_receipt_fee_over_cap_stops(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)
            runner=Sender({"live":False,"chain_id":8453,"rpc_endpoints":["https://base.drpc.org"],
                "work_dir":str(root),"key_path":str(root/"unused"),"contract_address":"0x"+"44"*20,
                "eth_usd":2500,"receipt_timeout_s":1},smoke_mode=True,smoke_send_approved=True)
            runner.cache["eth_usd"]=2500
            receipt={"status":"0x0","gasUsed":"0x30d40","blockNumber":"0x10","transactionIndex":"0x0",
                "effectiveGasPrice":"0x3b9aca00","l1Fee":"0x0"}
            with patch.object(runner,"endpoint_rpc",side_effect=lambda _e,m,_p:
                    receipt if m=="eth_getTransactionReceipt" else "0x1f"), \
                    self.assertRaisesRegex(CircuitBreaker,"actual receipt fee exceeds"):
                runner.settle_receipt(self.submission())
            fee_rows=[json.loads(x) for x in runner.fees_file.read_text().splitlines()]
            outcome_rows=[json.loads(x) for x in runner.attempts_file.read_text().splitlines() if json.loads(x).get("kind")=="outcome"]
            self.assertEqual(len(fee_rows),1);self.assertGreater(fee_rows[0]["cost_usd"],0.03)
            self.assertEqual(len(outcome_rows),1)

    def test_pending_smoke_transaction_stops_after_15_blocks_without_receipt(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)
            runner=Sender({"live":False,"chain_id":8453,"rpc_endpoints":["https://base.drpc.org"],
                "work_dir":str(root),"key_path":str(root/"unused"),"receipt_timeout_s":2},
                smoke_mode=True,smoke_send_approved=True)
            calls=[]
            def rpc_call(_endpoint,method,_params):
                calls.append(method)
                return None if method=="eth_getTransactionReceipt" else "0x11f"
            with patch.object(runner,"endpoint_rpc",side_effect=rpc_call), \
                    self.assertRaisesRegex(CircuitBreaker,"15-block receipt window"):
                runner.settle_receipt({**self.submission(),"signal_block":256,"send_block":272})
            self.assertEqual(calls,["eth_getTransactionReceipt","eth_blockNumber"])


class SmokeSettlementFeeAccountingR4Tests(unittest.TestCase):
    """Persistent local fixtures for fee visibility across real settlement exits."""

    DATA = Path("/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/s1-smoke-exec-r4-20261013")

    def setUp(self):
        root = self.DATA / "fixtures" / f"settle-fees-{os.getpid()}-{time.time_ns()}"
        root.mkdir(parents=True, exist_ok=False)
        self.root = root
        self.runner = self.make_runner(root)
        self.runner.cache["eth_usd"] = 2500.0

    def make_runner(self, root):
        runner=Sender({"live":False,"chain_id":8453,"rpc_endpoints":["https://base.drpc.org"],
            "work_dir":str(root),"key_path":str(root/"unused"),"contract_address":"0x"+"44"*20,
            "eth_usd":2500,"receipt_timeout_s":1},smoke_mode=True,smoke_send_approved=True)
        runner.cache["eth_usd"] = 2500.0
        return runner

    def submission(self, tx_byte):
        return {"tx_hash":"0x"+tx_byte*64,"base_fee":1,"market_id":"0x"+"22"*32,
            "borrower":"0x"+"33"*20,"signal_block":10,"signal_fb_index":0,"opp_to_send_ms":1,
            "estimated_usd":0.01,"estimated_fee_wei":1}

    def receipt(self, tx_hash, cost_usd=0.025):
        # 10,000 gas * 1 gwei is $0.025 at the fixed local mock price of $2,500/ETH.
        gas_used = 10_000 if cost_usd <= 0.03 else int(cost_usd / 2500 * 1e18 / 1e9)
        return {"status":"0x0","gasUsed":hex(gas_used),"blockNumber":"0x10","transactionIndex":"0x0",
            "effectiveGasPrice":"0x3b9aca00","l1Fee":"0x0"}

    def settle_mock(self, runner, submission, cost_usd=0.025, selector="0xddeb79ba"):
        receipt = self.receipt(submission["tx_hash"], cost_usd)
        def fake_rpc(_endpoint, method, _params):
            if method == "eth_getTransactionReceipt": return receipt
            if method == "eth_blockNumber": return "0x1f"
            raise AssertionError(method)
        selector_patch=(patch.object(runner,"smoke_trace_health_selector",side_effect=selector)
            if isinstance(selector,Exception) else
            patch.object(runner,"smoke_trace_health_selector",return_value=selector))
        with patch.object(runner,"endpoint_rpc",side_effect=fake_rpc), selector_patch:
            return runner.settle_receipt(submission)

    def write_fee(self, tx_hash, cost_usd):
        Sender._append(self.runner.fees_file,{"utc_day":"2026-10-14","tx_hash":tx_hash,
            "cost_usd":cost_usd,"smoke_mode":True})

    def test_r3_fifty_cent_counterexample_old_exclusion_returns_zero_settle_exit_keeps_fee(self):
        submission=self.submission("a")
        with self.assertRaisesRegex(CircuitBreaker,"actual receipt fee exceeds"):
            self.settle_mock(self.runner,submission,cost_usd=0.50)
        rows=[json.loads(line) for line in self.runner.fees_file.read_text().splitlines()]
        legacy_total=sum(float(row["cost_usd"]) for row in rows
            if row.get("smoke_mode") is True and row.get("tx_hash")
            and str(row["tx_hash"]).lower()!=submission["tx_hash"].lower())
        self.assertEqual(legacy_total,0.0)
        self.assertAlmostEqual(rows[0]["cost_usd"],0.50)
        self.assertAlmostEqual(self.runner.smoke_prior_spend_usd(),0.50)
        self.assertTrue(self.runner.breaker_file.is_file())
        self.assertFalse(hasattr(self.runner,"_exclude_fee_tx_hash"))

    def test_normal_fee_and_two_tx_cumulative_are_visible_after_settle(self):
        first=self.submission("b")
        self.settle_mock(self.runner,first)
        self.assertAlmostEqual(self.runner.smoke_prior_spend_usd(),0.025)
        second=self.submission("c")
        self.settle_mock(self.runner,second)
        self.assertAlmostEqual(self.runner.smoke_prior_spend_usd(),0.05)

    def test_duplicate_settlement_and_restart_restore_persisted_fees_once(self):
        submission=self.submission("d")
        self.settle_mock(self.runner,submission)
        self.settle_mock(self.runner,submission)
        self.assertAlmostEqual(self.runner.smoke_prior_spend_usd(),0.025)
        restarted=self.make_runner(self.root)
        self.assertAlmostEqual(restarted.smoke_prior_spend_usd(),0.025)
        fee_rows=[json.loads(line) for line in restarted.fees_file.read_text().splitlines()]
        self.assertEqual(len(fee_rows),1)

    def test_cumulative_breaker_keeps_existing_ledger_plus_actual_fee_visible(self):
        self.write_fee("0x"+"e"*64,0.085)
        with self.assertRaisesRegex(CircuitBreaker,"actual receipt fee exceeds"):
            self.settle_mock(self.runner,self.submission("f"),cost_usd=0.025)
        self.assertAlmostEqual(self.runner.smoke_prior_spend_usd(),0.11)
        self.assertTrue(self.runner.breaker_file.is_file())
        self.assertEqual(len(self.runner.fees_file.read_text().splitlines()),2)

    def test_selector_exception_after_fee_write_leaves_api_unexcluded(self):
        submission=self.submission("1")
        with self.assertRaisesRegex(CircuitBreaker,"did not replay selector"):
            self.settle_mock(self.runner,submission,selector=RuntimeError("mock selector failure"))
        self.assertAlmostEqual(self.runner.smoke_prior_spend_usd(),0.025)
        restarted=self.make_runner(self.root)
        self.assertAlmostEqual(restarted.smoke_prior_spend_usd(),0.025)
        self.assertFalse(hasattr(self.runner,"_exclude_fee_tx_hash"))


if __name__ == "__main__":
    unittest.main()
