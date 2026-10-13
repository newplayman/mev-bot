from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from crash_gate import MorphoCrashGate
from sender import Sender, SenderError, market_id
from s1_monitor import S1Monitor
from s1_gates import (S1GateError, calculate_crash_tier_min_profit,
    check_crash_tier_frequency, check_daily_gas, validate_opportunity,
    truncate_crash_tier_opportunity)
from fork_rehearsal_crash import REAL_BURST_FIXTURE, recorded_burst_block, validate_fork_url

_REAL_CRASH_NOTIFY = patch("crash_gate.t2_notify_cgen")
_REAL_SENDER_NOTIFY = patch("sender.t2_notify_cgen")
_CRASH_NOTIFY_MOCK = _REAL_CRASH_NOTIFY.start()
_SENDER_NOTIFY_MOCK = _REAL_SENDER_NOTIFY.start()


def tearDownModule():
    _REAL_CRASH_NOTIFY.stop()
    _REAL_SENDER_NOTIFY.stop()
    _CRASH_NOTIFY_MOCK.assert_not_called()
    _SENDER_NOTIFY_MOCK.assert_not_called()


def good_opportunity() -> dict:
    return {
        "s1_eligible": True,
        "market_params": {"loan_token":"0x0000000000000000000000000000000000000011",
            "loan_token_symbol":"usdc","collateral_token":"0x0000000000000000000000000000000000000022",
            "oracle":"0x0000000000000000000000000000000000000033",
            "irm":"0x0000000000000000000000000000000000000044","lltv":860000000000000000},
        "borrower":"0x0000000000000000000000000000000000000005","seized_assets":1000,
        "route":[{"kind":"UNIV3_ABI","pool":"0x0000000000000000000000000000000000000055",
                  "zero_for_one":True,"min_out":1}],
        "est_profit_usd":100.0,"loan_token_usd":1.0,"repay_usd":100.0,"route_depth_usd":300.0,
        "collateral_policy":{"verified_contract":True,"fee_on_transfer":False,"rebasing":False,
            "pausable_or_blacklist":False,"upgradeable_proxy":False,"transfer_hooks":False,
            "oracle_type":"chainlink","tier":"secondary"},
        "signal":{"block":100,"fb_index":0},
    }


def recorded_rows():
    return [json.loads(line) for line in REAL_BURST_FIXTURE.read_text(encoding="utf-8").splitlines() if line.strip()]


class CrashTierGateTests(unittest.TestCase):
    def test_real_base_burst_requires_p7_pause_and_explicit_window_ack(self):
        rows=recorded_rows()
        self.assertEqual(len(rows),5)
        self.assertTrue(all(row["chain_id"]==8453 for row in rows))
        with tempfile.TemporaryDirectory() as td:
            alerts=[]
            gate=MorphoCrashGate(Path(td)/"state.json",Path(td)/"events.jsonl",alerts.append)
            result=gate.ingest(rows,observed_at=max(r["block_timestamp"] for r in rows))
            self.assertTrue(result["paused"])
            with self.assertRaisesRegex(S1GateError,"acknowledgment"):
                gate.arm_crash_tier("win-20261008",user_ack=False)
            gate.arm_crash_tier("win-20261008",user_ack=True)
            self.assertEqual(gate.tier_status()["crash_tier"],"armed")
            gate.require_s1_allowed(300_000,tier="crash")
            self.assertEqual(gate.tier_status()["crash_tier"],"active")
            self.assertTrue(gate.paused)  # P7 latch remains; only the acknowledged crash tier bypasses it.
            with self.assertRaisesRegex(S1GateError,"latched"):
                gate.require_s1_allowed(300_000,tier="normal")
            self.assertTrue(any("armed" in msg for msg in alerts))

    def test_ack_cannot_arm_without_existing_pause_and_revocation_relatches(self):
        with tempfile.TemporaryDirectory() as td:
            gate=MorphoCrashGate(Path(td)/"state.json",Path(td)/"events.jsonl")
            with self.assertRaisesRegex(S1GateError,"P7 Morpho-burst"):
                gate.arm_crash_tier("window",user_ack=True)
            gate.paused=True;gate.crash_day="2026-10-08";gate.reason="Morpho Liquidate burst fixture"
            gate.arm_crash_tier("window",user_ack=True)
            with self.assertRaisesRegex(S1GateError,"revocation"):
                gate.revoke_crash_tier("window",acknowledged=False)
            with self.assertRaisesRegex(S1GateError,"does not match"):
                gate.revoke_crash_tier("wrong-window",acknowledged=True)
            gate.revoke_crash_tier("window",acknowledged=True)
            self.assertEqual(gate.tier_status()["crash_tier"],"off")
            self.assertTrue(gate.paused)

    def test_clear_for_ten_minutes_exits_to_p7_pause_without_normal_mode(self):
        rows=recorded_rows();start=max(row["block_timestamp"] for row in rows)
        with tempfile.TemporaryDirectory() as td:
            gate=MorphoCrashGate(Path(td)/"state.json",Path(td)/"events.jsonl",clock=lambda:start)
            gate.ingest(rows,observed_at=start)
            gate.arm_crash_tier("window",user_ack=True)
            gate.require_s1_allowed(tier="crash")
            gate.ingest([],observed_at=start+61)
            self.assertEqual(gate.tier_status()["crash_tier"],"active")
            gate.ingest([],observed_at=start+61+600)
            self.assertEqual(gate.tier_status()["crash_tier"],"off")
            self.assertTrue(gate.paused)
            with self.assertRaisesRegex(S1GateError,"latched"):
                gate.require_s1_allowed(tier="normal")

    def test_live_gate_observes_cross_process_user_revocation(self):
        with tempfile.TemporaryDirectory() as td:
            state=Path(td)/"state.json";events=Path(td)/"events.jsonl"
            gate1=MorphoCrashGate(state,events)
            gate1.paused=True;gate1.crash_day="2026-10-08";gate1.reason="Morpho Liquidate burst fixture";gate1._save()
            gate1.arm_crash_tier("window",user_ack=True)
            gate1.require_s1_allowed(tier="crash")
            gate2=MorphoCrashGate(state,events)
            gate2.revoke_crash_tier("window",acknowledged=True)
            with self.assertRaisesRegex(S1GateError,"user acknowledgment"):
                gate1.require_s1_allowed(tier="crash")
            self.assertEqual(gate1.tier_status()["crash_tier"],"off")

    def test_one_net_loss_starts_30_minute_cooldown_and_latches(self):
        rows=recorded_rows();start=max(row["block_timestamp"] for row in rows)
        with tempfile.TemporaryDirectory() as td:
            gate=MorphoCrashGate(Path(td)/"state.json",Path(td)/"events.jsonl",clock=lambda:start)
            gate.ingest(rows,observed_at=start)
            gate.arm_crash_tier("window",user_ack=True)
            gate.require_s1_allowed(tier="crash")
            self.assertTrue(gate.record_crash_tier_result(status=1,net_pnl_usd=-0.25,
                tx_hash="0xloss",gas_cost_usd=0.4))
            status=gate.tier_status()
            self.assertEqual(status["crash_tier"],"cooling")
            self.assertEqual(status["cooldown_remaining_s"],1800)
            with self.assertRaisesRegex(S1GateError,"cooling"):
                gate.require_s1_allowed(tier="crash")

    def test_two_reverts_start_cooldown_even_without_recorded_negative_pnl(self):
        with tempfile.TemporaryDirectory() as td:
            now=[1000.0]
            gate=MorphoCrashGate(Path(td)/"state.json",Path(td)/"events.jsonl",clock=lambda:now[0])
            gate.paused=True;gate.crash_day="2026-10-08";gate.reason="Morpho Liquidate burst fixture"
            gate._save();gate.arm_crash_tier("window",user_ack=True);gate.require_s1_allowed(tier="crash")
            self.assertFalse(gate.record_crash_tier_result(status=0,net_pnl_usd=1.0,tx_hash="0x1",gas_cost_usd=.1))
            self.assertTrue(gate.record_crash_tier_result(status=0,net_pnl_usd=1.0,tx_hash="0x2",gas_cost_usd=.1))
            now[0]+=1800
            self.assertEqual(gate.tier_status()["cooldown_remaining_s"],0)
            self.assertEqual(gate.tier_status()["crash_tier"],"off")
            self.assertTrue(gate.paused)
            with self.assertRaisesRegex(S1GateError,"user acknowledgment"):
                gate.require_s1_allowed(tier="crash")

    def test_single_revert_gas_loss_does_not_trigger_realized_loss_cooldown(self):
        with tempfile.TemporaryDirectory() as td:
            gate=MorphoCrashGate(Path(td)/"state.json",Path(td)/"events.jsonl",clock=lambda:1000.0)
            gate.paused=True;gate.crash_day="2026-10-08";gate.reason="Morpho Liquidate burst fixture"
            gate._save();gate.arm_crash_tier("window",user_ack=True);gate.require_s1_allowed(tier="crash")
            self.assertFalse(gate.record_crash_tier_result(status=0,net_pnl_usd=-0.5,
                tx_hash="0xearly-revert",gas_cost_usd=0.5))
            state=gate.tier_status()
            self.assertEqual(state["crash_tier"],"active")
            self.assertEqual(state["revert_streak"],1)

    def test_all_state_transitions_write_event_records(self):
        rows=recorded_rows();start=max(row["block_timestamp"] for row in rows)
        with tempfile.TemporaryDirectory() as td:
            gate=MorphoCrashGate(Path(td)/"state.json",Path(td)/"events.jsonl")
            gate.ingest(rows,observed_at=start)
            gate.arm_crash_tier("window",user_ack=True)
            gate.require_s1_allowed(tier="crash")
            gate.record_crash_tier_result(status=1,net_pnl_usd=-1,tx_hash="0xloss",gas_cost_usd=1)
            kinds={json.loads(row)["kind"] for row in Path(td,"events.jsonl").read_text().splitlines()}
            self.assertTrue({"morpho_crash_pause","crash_tier_armed","crash_tier_activated",
                             "crash_tier_result","crash_tier_cooling_started"}.issubset(kinds))


class CrashTierPolicyTests(unittest.TestCase):
    def test_crash_tier_repay_and_depth_limits(self):
        opp=good_opportunity()
        validate_opportunity(opp,[opp["market_params"]["loan_token"]],tier="crash")
        opp["repay_usd"]=10_000;opp["route_depth_usd"]=30_000
        validate_opportunity(opp,[opp["market_params"]["loan_token"]],tier="crash")
        opp=good_opportunity();opp["route_depth_usd"]=299
        with self.assertRaisesRegex(S1GateError,"3x"):
            validate_opportunity(opp,[opp["market_params"]["loan_token"]],tier="crash")

    def test_crash_tier_depth_truncates_seized_amount_profit_and_route_min_out(self):
        opp=good_opportunity();opp.update({"repay_usd":1000,"route_depth_usd":1500,
            "seized_assets":1001,"est_profit_usd":200})
        opp["route"][0]["min_out"]=101
        got=truncate_crash_tier_opportunity(opp)
        self.assertEqual(got["repay_usd"],500)
        self.assertEqual(got["seized_assets"],500)
        self.assertEqual(got["route"][0]["min_out"],50)
        self.assertEqual(got["est_profit_usd"],100)
        self.assertEqual(got["crash_tier_repay_factor"],0.5)
        self.assertEqual(opp["seized_assets"],1001)

    def test_crash_tier_fixed_two_hundred_dollar_cap_is_removed_only_for_crash(self):
        opp=good_opportunity();opp["repay_usd"]=250;opp["route_depth_usd"]=750
        validate_opportunity(opp,[opp["market_params"]["loan_token"]],tier="crash")
        with self.assertRaisesRegex(S1GateError,r"\$200"):
            validate_opportunity(opp,[opp["market_params"]["loan_token"]],tier="normal")

    def test_crash_tier_min_profit_is_max_five_x_gas_and_ten_dollars(self):
        self.assertEqual(calculate_crash_tier_min_profit(200_000,100_000_000_000,3000,1,6),300_000_000)
        self.assertEqual(calculate_crash_tier_min_profit(100_000,1_000_000_000,3000,1,6),10_000_000)

    def test_ten_minute_window_rejects_eleventh_attempt(self):
        check_crash_tier_frequency([100.0+i for i in range(9)],109.0)
        with self.assertRaisesRegex(S1GateError,"10-minute"):
            check_crash_tier_frequency([100.0+i for i in range(10)],110.0)

    def test_separate_tier_caps_and_combined_fifty_dollar_cap_boundaries(self):
        check_daily_gas(20,0,0,20,"S1 normal-tier")
        with self.assertRaisesRegex(S1GateError,r"\$20"):
            check_daily_gas(20,0,.01,20,"S1 normal-tier")
        check_daily_gas(30,0,0,30,"Crash-tier")
        with self.assertRaisesRegex(S1GateError,r"\$30"):
            check_daily_gas(30,0,.01,30,"Crash-tier")
        check_daily_gas(50,0,0,50,"S1 combined")
        with self.assertRaisesRegex(S1GateError,r"\$50"):
            check_daily_gas(50,0,.01,50,"S1 combined")

    def test_parameter_override_keys_are_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaisesRegex(SenderError,"parameter override"):
                Sender({"s1_mode":True,"live":False,"chain_id":8453,"rpc_endpoints":["https://example.invalid"],
                    "work_dir":td,"key_path":str(Path(td)/"key"),"crash_tier_daily_gas_limit_usd":99})
            with self.assertRaisesRegex(SenderError,"parameter override"):
                Sender({"s1_mode":True,"live":False,"chain_id":8453,"rpc_endpoints":["https://example.invalid"],
                    "work_dir":td,"key_path":str(Path(td)/"key"),"crash-tier-daily-gas-cap-usd":99})
            for key, allowed, rejected in (("daily_gas_limit_usd",20,20.01),
                    ("normal_daily_gas_limit_usd",20,20.01),
                    ("crash_tier_daily_gas_limit_usd",30,30.01),
                    ("daily_gas_total_limit_usd",50,50.01)):
                base={"s1_mode":True,"live":False,"chain_id":8453,"rpc_endpoints":["https://example.invalid"],
                      "work_dir":td,"key_path":str(Path(td)/"key")}
                Sender({**base,key:allowed})
                with self.assertRaisesRegex(SenderError,"parameter override"):
                    Sender({**base,key:rejected})

    def test_global_balance_and_net_loss_stops_precede_crash_monitor_and_tier(self):
        with tempfile.TemporaryDirectory() as td:
            runner=Sender({"s1_mode":True,"live":True,"chain_id":8453,
                "rpc_endpoints":["https://example.invalid"],"work_dir":td,"key_path":str(Path(td)/"key")})
            runner.cache.update({"balance":0,"eth_usd":3000,"morpho_crash_monitor_ok":False})
            with self.assertRaisesRegex(SenderError,r"\$40"):
                runner.s1_validate_attempt(good_opportunity(),300_000,1)
            runner.cache["balance"]=10**20
            runner.results_file.write_text(json.dumps({"net_pnl_usd":-10})+"\n")
            with self.assertRaisesRegex(SenderError,"cumulative net loss"):
                runner.s1_validate_attempt(good_opportunity(),300_000,1)

    def test_sender_uses_crash_min_profit_and_six_dollar_tier_cap(self):
        with tempfile.TemporaryDirectory() as td:
            token="0x0000000000000000000000000000000000000011"
            config={"s1_mode":True,"live":True,"chain_id":8453,"rpc_endpoints":["https://example.invalid"],
                "work_dir":td,"key_path":str(Path(td)/"unused"),"live_stop_file":str(Path(td)/"LIVE_STOP"),
                "contract_address":"0x0000000000000000000000000000000000000099",
                "borrow_token_addresses":[token],"loan_token_addresses":[token],
                "loan_token_decimals_by_address":{token:6},"loan_token_usd_by_address":{token:1.0},
                "eth_usd":3000,"expected_l1_fee_wei":0,"revert_probability":0.5,"gas_limit":500_000,
                "min_balance_wei":0,"daily_gas_limit_usd":4,"dedup_blocks":1}
            runner=Sender(config,crash_tier_ack="window")
            runner.crash_gate.notifier=lambda _:None
            runner.crash_gate.paused=True;runner.crash_gate.crash_day="2026-10-08"
            runner.crash_gate.reason="Morpho Liquidate burst fixture";runner.crash_gate._save()
            runner.crash_gate.arm_crash_tier("window",user_ack=True)
            opp=good_opportunity();opp.update({"repay_usd":400,"route_depth_usd":600})
            event_id=f"{opp['signal']['block']}:{market_id(opp)}:{opp['borrower'].lower()}"
            runner.s0_reference_cache[event_id]={"event_id":event_id}
            runner.cache.update({"nonce":0,"base_fee":1_000_000_000,"balance":10**20,
                "today_cost_usd":0.0,"eth_usd":3000.0,"eth_usd_guard_ok":True,
                "morpho_crash_monitor_ok":True})
            class Signed:
                hash=b"\x11"*32
                raw_transaction=b"\x22"
            class AccountStub:
                address="0x0000000000000000000000000000000000000001"
                def sign_transaction(self,tx):self.tx=tx;return Signed()
            account=AccountStub();runner.account=account
            captured={}
            with patch("sender.calldata_for",side_effect=lambda opportunity,min_profit:(captured.update(
                    min_profit=min_profit,seized_assets=opportunity["seized_assets"],
                    repay_usd=opportunity["repay_usd"],profit_usd=opportunity["est_profit_usd"]) or b"\x00")):
                runner.send_to_endpoints=lambda raw:"0x"+"11"*32
                submission=runner.submit_fast(opp)
            max_fee=2*1_000_000_000+account.tx["maxPriorityFeePerGas"]
            expected=calculate_crash_tier_min_profit(500_000,max_fee,3000,1,6)
            self.assertEqual(captured["min_profit"],expected)
            self.assertEqual(captured["repay_usd"],200)
            self.assertEqual(captured["seized_assets"],500)
            self.assertEqual(captured["profit_usd"],50)
            self.assertEqual(submission["crash_tier_window_id"],"window")
            self.assertEqual(runner.crash_gate.tier_status()["crash_tier"],"active")
            runner.reserved_budget_usd=0.0;runner.reserved_crash_budget_usd=0.0
            runner.reserved_balance_wei=0

            opp["signal"]["block"]+=1
            event_id=f"{opp['signal']['block']}:{market_id(opp)}:{opp['borrower'].lower()}"
            runner.s0_reference_cache[event_id]={"event_id":event_id}
            opp.update({"repay_usd":100,"route_depth_usd":30,"est_profit_usd":100})
            sent=[];runner.send_to_endpoints=lambda raw:(sent.append(raw) or "0x"+"11"*32)
            self.assertIsNone(runner.submit_fast(opp))
            self.assertEqual(sent,[])
            self.assertIn("crash_tier_min_profit_unreachable",
                [json.loads(line)["reason"] for line in runner.events_file.read_text().splitlines()
                 if json.loads(line).get("kind")=="opportunity_skipped"])

            runner.cache["today_cost_usd"]=0.0
            opp.update({"repay_usd":400,"route_depth_usd":600,"est_profit_usd":100})
            runner.reserved_crash_budget_usd=30.0
            opp["signal"]["block"]+=1
            event_id=f"{opp['signal']['block']}:{market_id(opp)}:{opp['borrower'].lower()}"
            runner.s0_reference_cache[event_id]={"event_id":event_id}
            with self.assertRaisesRegex(SenderError,r"Crash-tier daily gas cap \$30"):
                runner.submit_fast(opp)
            runner.cache["today_cost_usd"]=50.0
            runner.reserved_crash_budget_usd=0.0
            opp["signal"]["block"]+=1
            event_id=f"{opp['signal']['block']}:{market_id(opp)}:{opp['borrower'].lower()}"
            runner.s0_reference_cache[event_id]={"event_id":event_id}
            with self.assertRaisesRegex(SenderError,r"S1 combined daily gas cap \$50"):
                runner.submit_fast(opp)


class CrashTierHarnessTests(unittest.TestCase):
    def test_reconcile_crash_window_runs_real_subprocess_and_parses_json(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)
            stub=root/"reconcile_stub.py"
            stub.write_text("import json\nprint(json.dumps({'status':'OK','window':'win-test'}))\n",encoding="utf-8")
            config={"s1_mode":True,"live":False,"chain_id":8453,
                "rpc_endpoints":["http://127.0.0.1:8545"],"work_dir":str(root),
                "key_path":str(root/"unused-key.json")}
            runner=Sender(config)
            with patch.dict(os.environ,{"C112_PYTHON":sys.executable}), \
                 patch("sender.t2_notify_cgen") as notify:
                result=runner.reconcile_crash_window("win-test",script_path=stub)
            self.assertEqual(result,{"status":"OK","window":"win-test"})
            notify.assert_called_once_with("[DONE] 崩盘窗口 win-test 对账完成")
            event=json.loads(runner.events_file.read_text(encoding="utf-8").splitlines()[-1])
            self.assertEqual(event["kind"],"crash_tier_reconcile")
            self.assertEqual(event["returncode"],0)

    def test_harness_uses_loopback_only_and_real_fixture_block(self):
        validate_fork_url("http://127.0.0.1:18545")
        with self.assertRaisesRegex(ValueError,"loopback"):
            validate_fork_url("https://mainnet.base.org")
        rows=recorded_rows()
        self.assertEqual(recorded_burst_block(),min(int(row["blockNumber"],16) for row in rows))

    def test_monitor_reports_split_limits_and_combined_daily_gas(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);config=root/"config.json";config.write_text(json.dumps({
                "live":False,"work_dir":td,"rpc_endpoints":["http://127.0.0.1:8545"]}))
            today="2026-10-13"
            (root/"fees.jsonl").write_text(json.dumps({"utc_day":today,"cost_usd":3.5})+"\n"+
                json.dumps({"utc_day":today,"cost_usd":4.0,"tier":"crash","crash_tier_window_id":"window"})+"\n")
            (root/"crash_tier_ledger.jsonl").write_text(json.dumps({"kind":"settlement","utc_day":today,
                "tier":"crash","gas_cost_usd":4.0})+"\n")
            monitor=S1Monitor(config,root,notifier=lambda _:None,clock=lambda:1000.0)
            limits=monitor.check_daily_gas_and_attempts(today)
            self.assertEqual(limits["normal_daily_gas_usd"],3.5)
            self.assertEqual(limits["crash_tier_daily_gas_usd"],4.0)
            self.assertEqual(limits["gas_limit_usd"],50.0)
            self.assertEqual(limits["normal_gas_limit_usd"],20.0)
            self.assertEqual(limits["crash_tier_gas_limit_usd"],30.0)
            self.assertFalse(limits["gas_exceeded"])
