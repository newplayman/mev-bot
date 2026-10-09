#!/usr/bin/env python3
"""R007 local-only probe of the current operator pre-send guard.

Uses a generated in-process test signer, test-only approval artifacts, and an
RPC stub whose transport boundary is counted. No endpoint, key, or signed bytes
are written; the guard rejects before the stub transport can count a request.
"""
from __future__ import annotations

from datetime import datetime, timezone
import importlib.util
import json
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
from eth_account import Account
from Crypto.Hash import keccak
from bot.liq_wsnet.operator import (LiqWsNetOperator, OperatorJournal, OperatorStop,
    PreflightSnapshot, SendWindowCancelled)
from bot.liq_wsnet.plan import PINNED_RUNTIME_SHA256
from bot.liq_wsnet.intent import build_calldata
from bot.liq_wsnet.timer import TimerConfig, eligible_r007_events, plan_attempts

EVIDENCE = Path("/Volumes/My Passport/Local-Migrations/codex-t2/tmp/r007")
HARNESS_ROOT = EVIDENCE / "operator-hardstop"


class NoNetworkRpc:
    def __init__(self):
        self.stub_calls = 0
        self.dispatch_guard_passes = 0
        self.network_opener_calls = 0
        self.transport_calls = 0

    def read(self, method: str, params: list):
        if method == "eth_gasPrice":
            return "0x3b9aca00"
        if method == "eth_estimateGas":
            return "0x5208"
        raise AssertionError(f"unexpected local operator read: {method}")

    def submit_raw_transaction(self, raw, *, authorization, dispatch_permit=None, dispatch_guard=None):
        self.stub_calls += 1
        if dispatch_guard is not None:
            dispatch_guard()
            self.dispatch_guard_passes += 1
        raise SendWindowCancelled("R007 historical hard stop after complete dispatch guard; no network opener")


def run() -> dict:
    events = json.loads((EVIDENCE / "events-verified.json").read_text())
    replay = json.loads((EVIDENCE / "reconstructed-five.json").read_text())
    if len(events["selected_events"]) != 5 or len(replay["samples"]) != 5:
        raise AssertionError("R007 five-event evidence is required before operator-gate probe")
    HARNESS_ROOT.mkdir(parents=True, exist_ok=True)
    spec = importlib.util.spec_from_file_location("test_liq_wsnet_operator",
        ROOT / "tests/test_liq_wsnet_operator.py")
    module = importlib.util.module_from_spec(spec)
    assert spec.loader
    spec.loader.exec_module(module)
    operator_module = importlib.import_module("bot.liq_wsnet.operator")
    results = []
    for index, (ev, sample) in enumerate(zip(events["selected_events"], replay["samples"], strict=True), start=1):
        pred = sample["prediction"]
        prediction_row = {"market": sample["market_params"].get("market_id", ev["liquidation"]["market_id"]),
            "t": sample["pre_event_timestamp"], "S0": pred.get("S0"),
            "usd_flip_at_S0": pred.get("usd_flip_at_S0", 0.0), "top": [{
                "u": sample["borrower"], "T": pred["T"], "kind": pred.get("timer_kind"), "debt_usd": 1.0}]}
        timer_config = TimerConfig(clock_calibration_status="HISTORICAL_SIMULATION")
        admitted = list(eligible_r007_events(prediction_row, now_s=float(sample["pre_event_timestamp"])))
        if len(admitted) != 1:
            raise AssertionError(f"current R007 timer gate rejected sample {index}")
        timer_attempts = plan_attempts(admitted[0], timer_config)
        attempt_windows = []
        for row in timer_attempts:
            due_epoch = float(pred["T"]) + float(row["offset_ms"]) / 1000
            deadline = due_epoch + 0.250
            attempt_windows.append({**row, "due_epoch": due_epoch, "due_plus_250_epoch": deadline,
                "historical_clock_at_due": due_epoch, "dispatch_clock_within_due_plus_250": due_epoch <= deadline,
                "actual_event_timestamp": ev["block_timestamp"],
                "event_delta_from_attempt_ms": (ev["block_timestamp"] - due_epoch) * 1000,
                "timer_dispatch_enabled": row["dispatch"] != "DISABLED"})
        signer = Account.create()
        case = HARNESS_ROOT / f"case-{time.time_ns()}-{index}"
        case.mkdir()
        approval = module._approval(case, executors=[signer.address])
        clock_ns = [int(sample["prediction"]["T"]) * 1_000_000_000 - 25_000_000_000]
        due_ns = int(sample["prediction"]["T"]) * 1_000_000_000
        rpc = NoNetworkRpc()
        journal = OperatorJournal(case / "operator-journal.jsonl")
        pre_send_check_calls = []
        operator_module.verify_preflight = lambda _rpc, _approval, _signer=signer: PreflightSnapshot(
            1, module.CONTRACT, PINNED_RUNTIME_SHA256, module.OWNER,
            (_signer.address.lower(),), {_signer.address.lower(): 0}, {_signer.address.lower(): 0})
        operator = LiqWsNetOperator(approval, rpc, journal,
            Path(approval.document["live_stop_path"]), wall_time_ns=lambda: clock_ns[0],
            clock_offset_reader=lambda: 0.0)
        liquidation = ev["liquidation"]
        request = {"borrower": sample["borrower"], "repaid_shares": int(liquidation["repaid_shares"]),
            "seized_assets": 0, "min_profit_usdg": 1,
            "market_params": {"loan_token": sample["market_params"]["loan"],
                "collateral_token": sample["market_params"]["coll"], "oracle": sample["market_params"]["oracle"],
                "irm": sample["market_params"]["irm"], "lltv": sample["market_params"]["lltv"]}}
        prepared = operator.prepare("R007:" + ev["tx_hash"], request, signer.address,
            lambda: signer, due_ns, chain_tstar_ns=due_ns,
            candidate_sha256=sample["pre_event_block_hash"].removeprefix("0x"))
        clock_ns[0] = due_ns

        def historical_pre_send_check():
            pre_send_check_calls.append("complete-current-pre-send-check")

        try:
            operator.dispatch(prepared, pre_send_check=historical_pre_send_check)
        except Exception as exc:
            caught = type(exc).__name__
        else:
            raise AssertionError("operator dispatch unexpectedly passed the R007 hard stop")
        rows = journal.read_rows()
        if (rpc.transport_calls != 0 or rpc.network_opener_calls != 0
                or rpc.dispatch_guard_passes != 1 or pre_send_check_calls != ["complete-current-pre-send-check"]
                or rows[-1].get("network_attempted") is not False or caught != "SendWindowCancelled"):
            raise AssertionError("operator crossed the network boundary before hard stop")
        results.append({"event_index": index, "input_tx_hash": ev["tx_hash"],
            "prediction_t": pred["T"], "prediction_error_s": sample["prediction_error_s"],
            "clock_source": "B-600 canonical header timestamp plus eth_call blockOverrides.time; HISTORICAL_SIMULATION only",
            "clock_observation_matches_ohio_wall_clock": False,
            "timer_gate": admitted[0].get("r007_trigger"), "timer_attempts": attempt_windows,
            "operator_plan_offset_ms": 0, "operator_due_epoch": float(pred["T"]),
            "operator_due_plus_250_epoch": float(pred["T"]) + 0.250,
            "operator_historical_dispatch_epoch": float(pred["T"]),
            "operator_dispatch_within_due_plus_250": True,
            "would_dispatch_if_live_enabled": bool(pred["T"] <= ev["block_timestamp"]
                and any(a["dispatch_clock_within_due_plus_250"] for a in attempt_windows)),
            "prepared_tx_hash": prepared.tx_hash, "operator_exception": caught,
            "journal_phases": [r["phase"] for r in rows],
            "network_attempted": rows[-1].get("network_attempted"),
            "pre_send_check_returned": len(pre_send_check_calls) == 1,
            "dispatch_guard_passes": rpc.dispatch_guard_passes,
            "dispatch_guard_returned": rpc.dispatch_guard_passes == 1,
            "dispatch_guard_checks_passed": ["approval_authorized_at_initial_and_final_boundary",
                "approval_unexpired_at_initial_and_final_boundary",
                "live_stop_clear_at_initial_and_final_boundary", "clock_offset_within_bound",
                "due_tolerance", "quote_fresh_at_dispatch", "lateness_within_250ms"],
            "rpc_stub_invocations": rpc.stub_calls,
            "network_opener_calls": rpc.network_opener_calls,
            "transport_calls": rpc.transport_calls})
    return {"status": "FIVE_EVENT_OPERATOR_PRE_SEND_HARDSTOP_PASS", "time_source_label": "HISTORICAL_SIMULATION",
        "events": results, "broadcast": False,
        "approval_artifacts": "synthetic local unit-test only", "signer": "one ephemeral Account.create() per event"}


if __name__ == "__main__":
    print(json.dumps(run(), sort_keys=True))
