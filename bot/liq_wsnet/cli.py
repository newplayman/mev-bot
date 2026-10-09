"""Prediction-driven, zero-broadcast runner for LiqWsNet intents."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
import json
import sys
import time
import os
from dataclasses import replace
from decimal import Decimal, InvalidOperation

from eth_account import Account

from .intent import CHAIN_ID, USDG, WSNET, ORACLE, IRM, LLTV, build_calldata, sign_and_preflight
from .safety import Guard, SafetyStop, broadcast, check_live_stop
from .simulation import EthCallOnly, SimulationError
from .clock_calibration import read_calibration
from .state_override import build_state_override, StateOverrideError
from .timer import (TimerConfig, eligible_events, make_event_record, plan_attempts,
                    read_predictions, scheduled_epoch, is_stale_schedule)


class SimulationDependencyError(SimulationError):
    pass


def append_jsonl(path: Path, obj: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(obj, sort_keys=True) + "\n")
        stream.flush()
        os.fsync(stream.fileno())


def load_intents(path: Path | None) -> dict[str, dict[str, Any]]:
    if path is None or not path.exists():
        return {}
    result = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        if isinstance(row, dict) and isinstance(row.get("event_id"), str):
            result[row["event_id"]] = row
    return result


def attempt_key(event_id: str, attempt: int) -> str:
    return f"{event_id}:{attempt}"


def finish_pending(key: tuple[str, int], event: dict[str, Any], plan: dict[str, Any],
                   status: str, reason: str | None, pending: dict,
                   guard: Guard, args: argparse.Namespace,
                   outcome: str | None = None) -> None:
    append_jsonl(args.events, {"event_id": event["event_id"], "attempt": plan["attempt"],
                               "phase": "terminal", "terminal": True,
                               "mode": "SIMULATED", "status": status,
                               "reason": reason, "dispatch": "DISABLED"})
    guard.release_reservation(attempt_key(event["event_id"], int(plan["attempt"])))
    if outcome:
        guard.record_outcome(outcome)
    pending.pop(key, None)
    guard.pending_attempts.pop(attempt_key(event["event_id"], plan["attempt"]), None)
    guard.save(args.guard_state)


def recover_pending(guard: Guard, events_path: Path, state_path: Path) -> dict[tuple[str, int], tuple[dict, dict, float]]:
    pending = {}
    for serialized in guard.pending_attempts.values():
        event, plan, due = serialized["event"], serialized["plan"], float(serialized["due"])
        pending[(event["event_id"], int(plan["attempt"]))] = (event, plan, due)
    if not events_path.exists() and not guard.reservation_records:
        return pending
    terminal, intents, dispatches, simulations = set(), set(), set(), {}
    event_lines = events_path.read_text(encoding="utf-8").splitlines() if events_path.exists() else []
    for line in event_lines:
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(row, dict) or "event_id" not in row or "attempt" not in row:
            continue
        key = (str(row["event_id"]), int(row["attempt"]))
        if row.get("phase") == "terminal" and row.get("terminal") is True:
            terminal.add(key)
            terminal_status = str(row.get("status", ""))
            if terminal_status == "REVERT":
                simulations[key] = {"recovered_category": "KNOWN_FAILURE"}
            elif terminal_status.startswith("SKIPPED") or terminal_status.startswith("STALE"):
                simulations[key] = {"recovered_category": "SKIPPED"}
            else:
                simulations[key] = {"recovered_category": "UNKNOWN"}
        elif row.get("phase") in {"signing", "intent"}:
            intents.add(key)
        elif row.get("phase") == "would_dispatch":
            dispatches.add(key)
        elif row.get("phase") == "simulation":
            simulations[key] = row
    changed = False
    for key, (event, plan, _due) in list(pending.items()):
        if key in terminal:
            if key in dispatches:
                guard.commit_reservation(attempt_key(*key))
            else:
                guard.release_reservation(attempt_key(*key))
            guard.record_outcome(simulations.get(key, {}).get("recovered_category", "UNKNOWN"))
            pending.pop(key)
            guard.pending_attempts.pop(attempt_key(*key), None)
            changed = True
        elif key in intents:
            sim = simulations.get(key)
            status = sim.get("simulation_result") if sim else "UNKNOWN_RECOVERED_AFTER_INTENT"
            outcome = "KNOWN_FAILURE" if status == "REVERT" else "UNKNOWN"
            if key in dispatches:
                guard.commit_reservation(attempt_key(*key))
            else:
                guard.release_reservation(attempt_key(*key))
            append_jsonl(events_path, {"event_id": key[0], "attempt": key[1],
                                       "phase": "terminal", "terminal": True,
                                       "mode": "SIMULATED", "status": status,
                                       "reason": "recovered unfinished intent; never replayed",
                                       "dispatch": "DISABLED"})
            guard.record_outcome(outcome)
            pending.pop(key)
            guard.pending_attempts.pop(attempt_key(*key), None)
            changed = True
        elif attempt_key(key[0], key[1]) in guard.reservation_records:
            guard.release_reservation(attempt_key(key[0], key[1]))
            append_jsonl(events_path, {"event_id": key[0], "attempt": key[1],
                                       "phase": "terminal", "terminal": True,
                                       "mode": "SIMULATED", "status": "RECOVERED_BEFORE_SIGNING",
                                       "reason": "reserved attempt has no durable signing marker",
                                       "dispatch": "DISABLED"})
            guard.record_outcome("SKIPPED")
            pending.pop(key)
            guard.pending_attempts.pop(attempt_key(*key), None)
            changed = True
    if changed:
        guard.save(state_path)
    return pending


def process_attempt(event: dict[str, Any], plan: dict[str, Any], call_spec: dict[str, Any],
                    signer: Any, initial_nonce: int, guard: Guard, config: TimerConfig,
                    events_path: Path, simulator: EthCallOnly | None,
                    state_path: Path | None = None, prepare_only: bool = False) -> str | dict[str, Any]:
    check_live_stop(config.live_stop)
    if config.approved_contract_address is None or call_spec.get("contract_address", "").lower() != config.approved_contract_address.lower():
        raise SafetyStop("destination does not match approved LiqWsNet executor")
    if call_spec.get("event_id") != event.get("event_id") or str(call_spec.get("market", "")).lower() != str(event.get("market", "")).lower():
        raise SafetyStop("contract intent does not match prediction event")
    if config.simulation_required and simulator is None:
        raise SimulationDependencyError(config.simulation_dependency_reason or "reviewed simulation runtime unavailable")
    if (simulator is not None and config.expected_executor_addresses
            and signer.address.lower() not in {address.lower() for address in config.expected_executor_addresses}):
        raise SafetyStop("temporary signer is not in the runtime-verified executor set")
    requests = call_spec.get("requests")
    if not isinstance(requests, list) or len(requests) != 1 or str(requests[0].get("borrower", "")).lower() != str(event.get("borrower", "")).lower():
        raise SafetyStop("request borrower does not match prediction event")
    market_params = requests[0].get("market_params", {})
    if (str(market_params.get("loan_token", USDG)).lower() != USDG.lower()
            or str(market_params.get("collateral_token", WSNET)).lower() != WSNET.lower()
            or str(market_params.get("oracle", ORACLE)).lower() != ORACLE.lower()
            or str(market_params.get("irm", IRM)).lower() != IRM.lower()
            or int(market_params.get("lltv", LLTV)) not in {LLTV, 385000000000000000}):
        raise SafetyStop("request market parameters are outside configured wsNET/USDG markets")
    budget_basis = call_spec.get("budget_basis", "USD_REFERENCE")
    if budget_basis not in {"USD_REFERENCE", "MODEL_USDG_USD_1"}:
        raise SafetyStop("gas-budget valuation classification is unsupported")
    if budget_basis == "MODEL_USDG_USD_1":
        gas_budget_value = call_spec.get("worst_case_gas_usd_model")
    else:
        gas_budget_value = call_spec.get("worst_case_gas_usd")
    if not gas_budget_value:
        raise SafetyStop("worst-case gas budget is missing; refusing to sign")
    if budget_basis == "MODEL_USDG_USD_1":
        quote_provenance = call_spec.get("quote_provenance", {})
        position_provenance = call_spec.get("position_provenance", {})
        try:
            quote_block_timestamp = int(quote_provenance["block_timestamp"])
            quote_timestamp = float(call_spec["quote_timestamp"])
            quote_block_hash = str(quote_provenance["block_hash"]).lower()
            position_block_hash = str(position_provenance["block_hash"]).lower()
        except (KeyError, TypeError, ValueError) as exc:
            raise SafetyStop("model budget is missing block-hash/time provenance") from exc
        if (call_spec.get("real_usd_cost_status") != "UNKNOWN"
                or str(call_spec.get("usdg_usd_assumption")) != "1"
                or call_spec.get("quote_unit") != "USDG;USDG_USD_parity_unknown"
                or quote_provenance.get("quote_source") != "eth_gasPrice+uniswap_v3_WETH_USDG_slot0"
                or len(quote_block_hash) != 66 or quote_block_hash != position_block_hash
                or abs(quote_timestamp - quote_block_timestamp) > 2
                or str(call_spec.get("eth_usd_model")) != str(call_spec.get("eth_usdg_per_weth"))):
            raise SafetyStop("model gas budget lacks matching live quote provenance or UNKNOWN status")
        eth_price_value = call_spec["eth_usd_model"]
    else:
        if not call_spec.get("eth_usd"):
            raise SafetyStop("ETH/USD reference missing; refusing to sign")
        eth_price_value = call_spec["eth_usd"]
    try:
        quote_epoch = float(call_spec["quote_timestamp"])
        quote_age = time.time() - quote_epoch
    except (KeyError, TypeError, ValueError) as exc:
        raise SafetyStop("gas/ETH quote timestamp missing; refusing to sign") from exc
    if quote_age < -1 or quote_age > config.quote_max_age_seconds:
        raise SafetyStop("gas/ETH quote stale; refusing to sign")
    try:
        gas_budget = Decimal(str(gas_budget_value))
        eth_usd = Decimal(str(eth_price_value))
        gas_limit = int(call_spec["gas_limit"])
        gas_price_wei = int(call_spec["gas_price_wei"])
        calculated_worst_case = Decimal(gas_limit * gas_price_wei) / Decimal(10**18) * eth_usd
    except (InvalidOperation, ValueError, KeyError, TypeError) as exc:
        raise SafetyStop("invalid gas reserve inputs") from exc
    if gas_budget <= 0 or eth_usd <= 0 or gas_limit <= 0 or gas_price_wei <= 0 or gas_budget < calculated_worst_case:
        raise SafetyStop("worst-case gas reserve is absent or below configured upper bound")
    simulation_target = call_spec.get("simulation_target", {})
    runtime_verification = None
    if simulator is not None:
        expected_hash = str(config.expected_runtime_code_hash or "")
        expected_owner = str(config.expected_owner_address or "")
        if (not expected_hash or not expected_owner or not config.simulation_runtime_code
                or not config.simulation_state_override or not config.expected_executor_addresses):
            raise SimulationDependencyError("reviewed runtime artifact/state layout or temporary owner/executor set missing")
        quote_block = call_spec.get("quote_provenance", {}).get("block_number")
        if quote_block is None:
            raise SafetyStop("runtime and nonce verification require quote block provenance")
        quote_hash = str(call_spec.get("quote_provenance", {}).get("block_hash", "")).lower()
        if len(quote_hash) != 66:
            raise SafetyStop("runtime and nonce verification require quote block hash")
        config = replace(config, simulation_block_selector={"blockHash": quote_hash,
                                                              "requireCanonical": True})
        runtime_verification = simulator.verify_runtime_override(
            call_spec["contract_address"], config.simulation_runtime_code, expected_hash,
            expected_owner, list(config.expected_executor_addresses),
            config.simulation_state_override,
            config.simulation_block_selector or "latest",
            config.simulation_verify_executor_count)
    gas_budget_float = float(gas_budget)
    if simulator is not None:
        initial_nonce = max(int(initial_nonce), simulator.transaction_count(
            signer.address, config.simulation_block_selector))
    calldata = build_calldata(call_spec["requests"])
    check_live_stop(config.live_stop)
    if time.time() - quote_epoch > config.quote_max_age_seconds:
        raise SafetyStop("gas/ETH quote expired during runtime/nonce verification; refusing to sign")
    if event.get("_require_clock_proof"):
        proof = event.get("clock_calibration_proof") or {}
        now_ns = time.time_ns()
        latest_ns = proof.get("latest_valid_observation_ns")
        computed_ns = proof.get("computed_at_ns")
        if (event.get("clock_calibration_status") != "LEARNED"
                or proof.get("status") != "LEARNED"
                or not isinstance(computed_ns, int) or not isinstance(latest_ns, int)
                or computed_ns > now_ns or latest_ns > now_ns
                or now_ns - computed_ns > 20_000_000_000
                or now_ns - latest_ns > 20_000_000_000
                or not isinstance(proof.get("uncertainty_ms"), (int, float))
                or proof["uncertainty_ms"] > 1000):
            raise SafetyStop("fresh learned raw clock proof required before signing")
    guard.authorize_attempt(event["event_id"])
    reservation_id = attempt_key(event["event_id"], int(plan["attempt"]))
    guard.reserve_worst_case_gas(event["event_id"], gas_budget_float,
                                 budget_basis=budget_basis, reservation_id=reservation_id)
    nonce = guard.next_nonce(int(plan["nonce_slot"]), int(initial_nonce), signer.address)
    if state_path is not None:
        guard.save(state_path)
    intent = {"chain_id": CHAIN_ID, "to": call_spec["contract_address"],
              "data": calldata, "gas_limit": gas_limit,
              "gas_price_wei": gas_price_wei, "value": 0,
              "nonce": nonce}
    # A durable marker before signing prevents a restart from re-signing an attempt
    # if the process dies between signing and writing the final intent record.
    append_jsonl(events_path, {"event_id": event["event_id"], "attempt": plan["attempt"],
                               "phase": "signing", "mode": "SIMULATED",
                               "dispatch": "DISABLED"})
    raw, tx_hash = sign_and_preflight(intent, signer)
    check_live_stop(config.live_stop)
    record = make_event_record(event, attempted_ns=time.time_ns(), simulation="SIMULATED")
    record["phase"] = "intent"
    record["signed_at_ns"] = time.time_ns()
    record.update({"signed_tx_hash": tx_hash, "tx_index": None, "counterparty": None,
                   "fee_usd": None,
                   "worst_case_gas_reserve_usd": gas_budget_float if budget_basis == "USD_REFERENCE" else None,
                   "worst_case_gas_reserve_paper_usd": gas_budget_float,
                   "gas_upper_bound_usd": float(calculated_worst_case) if budget_basis == "USD_REFERENCE" else None,
                   "gas_upper_bound_paper_usd": float(calculated_worst_case),
                   "eth_usd_reference": str(eth_usd) if budget_basis == "USD_REFERENCE" else None,
                   "eth_usd_model": str(eth_usd) if budget_basis == "MODEL_USDG_USD_1" else None,
                   "budget_basis": budget_basis,
                   "gas_limit_calibration_status": call_spec.get("gas_limit_calibration_status", "UNKNOWN"),
                   "real_usd_cost_status": call_spec.get("real_usd_cost_status", "REFERENCE_AVAILABLE"),
                   "usdg_usd_assumption": call_spec.get("usdg_usd_assumption"),
                   "from": signer.address,
                   "nonce_slot": plan["nonce_slot"], "nonce": nonce,
                   "attempt": plan["attempt"], "scheduled_offset_ms": plan["offset_ms"],
                   "scheduled_endpoint": plan["endpoint"], "dispatch": "DISABLED",
                   "rpc_result": None, "simulation_result": "NOT_RUN_OFFLINE",
                   "call_count": 0, "chain_id": CHAIN_ID, "to": intent["to"],
                   "selector": calldata[:10], "runtime_verification": runtime_verification})
    # Persist a reviewable intent before reaching the hard blocked broadcast boundary.
    append_jsonl(events_path, record)
    if prepare_only:
        return {"raw": raw, "tx_hash": tx_hash, "intent": intent, "record": record,
                "call_spec": call_spec, "event": event, "plan": plan,
                "runtime_verification": runtime_verification, "quote_epoch": quote_epoch,
                "block_selector": config.simulation_block_selector}
    try:
        broadcast(raw)
    except SafetyStop as exc:
        if str(exc) != "broadcast transport is not implemented":
            raise
    else:
        raise SafetyStop("broadcast boundary unexpectedly returned")
    if simulator is not None:
        result = simulator.call({"from": signer.address, "to": intent["to"],
                                 "gas": hex(intent["gas_limit"]), "value": "0x0",
                                 "data": calldata},
                                block=config.simulation_block_selector or "latest",
                                state_override=config.simulation_state_override)
        record.update({"simulation_result": result["status"], "rpc_result": result,
                       "simulation_from": signer.address, "call_count": 1})
        if state_path is not None:
            guard.save(state_path)
        append_jsonl(events_path, {"event_id": event["event_id"], "attempt": plan["attempt"],
                                   "phase": "simulation",
                                   "mode": "SIMULATED", "simulation_result": result["status"],
                                   "rpc_result": result, "call_count": 1,
                                   "simulation_from": signer.address,
                                   "signed_tx_hash": tx_hash, "attempted_at_ns": record["attempted_at_ns"]})
        return result["status"]
    _ = raw  # Raw signed bytes remain process-local and are never logged or transmitted.
    return "NOT_RUN_OFFLINE"



def simulate_prepared(prepared: dict[str, Any], config: TimerConfig,
                      simulator: EthCallOnly, events_path: Path,
                      guard: Guard | None = None, state_path: Path | None = None,
                      max_lateness_ms: float = 250.0) -> str:
    """At due time, check timing after shared RPC admission, then make read-only eth_call."""
    check_live_stop(config.live_stop)
    quote_epoch = float(prepared["quote_epoch"])
    if time.time() - quote_epoch > config.quote_max_age_seconds:
        raise SafetyStop("gas/ETH quote expired before scheduled simulation")
    event = prepared["event"]
    plan = prepared["plan"]
    transaction = prepared["intent"]
    due = float(prepared["record"]["scheduled_due_ns"]) / 1e9
    marker: dict[str, int] = {}

    def mark_ready() -> None:
        check_live_stop(config.live_stop)
        if time.time() - quote_epoch > config.quote_max_age_seconds:
            raise SafetyStop("gas/ETH quote expired before scheduled simulation")
        now = time.time()
        if now < due:
            raise SafetyStop("scheduled simulation reached RPC admission before due time")
        if is_stale_schedule(now, due, max_lateness_ms):
            raise SafetyStop("past maximum lateness after shared RPC admission")
        would_dispatch_ns = time.time_ns()
        append_jsonl(events_path, {"event_id": event["event_id"], "attempt": plan["attempt"],
            "phase": "would_dispatch", "mode": "SIMULATED", "dispatch": "DISABLED",
            "would_dispatch_ns": would_dispatch_ns, "scheduled_due_ns": int(due * 1e9),
            "signed_tx_hash": prepared["tx_hash"]})
        if guard is not None:
            guard.commit_reservation(attempt_key(event["event_id"], int(plan["attempt"])))
            if state_path is not None:
                guard.save(state_path)
        marker["would_dispatch_ns"] = would_dispatch_ns

    try:
        result = simulator.call({"from": prepared["record"]["from"], "to": transaction["to"],
                                 "gas": hex(transaction["gas_limit"]), "value": "0x0",
                                 "data": transaction["data"]},
                                block=prepared["block_selector"],
                                state_override=config.simulation_state_override,
                                before_request=mark_ready)
    except SimulationError as exc:
        append_jsonl(events_path, {"event_id": event["event_id"], "attempt": plan["attempt"],
            "phase": "simulation_error", "mode": "SIMULATED", "error_type": type(exc).__name__,
            "simulation_request_started_ns": simulator.last_request_started_ns,
            "simulation_response_received_ns": simulator.last_response_received_ns,
            "would_dispatch_ns": marker.get("would_dispatch_ns"), "dispatch": "DISABLED"})
        raise
    if not marker:
        raise SafetyStop("simulation transport did not confirm RPC admission marker")
    append_jsonl(events_path, {"event_id": event["event_id"],
        "attempt": plan["attempt"], "phase": "simulation", "mode": "SIMULATED",
        "simulation_result": result["status"], "rpc_result": result, "call_count": 1,
        "simulation_from": prepared["record"]["from"], "signed_tx_hash": prepared["tx_hash"],
        "would_dispatch_ns": marker["would_dispatch_ns"],
        "simulation_request_started_ns": simulator.last_request_started_ns,
        "simulation_response_received_ns": simulator.last_response_received_ns,
        "dispatch": "DISABLED"})
    return result["status"]


def run(args: argparse.Namespace) -> int:
    if args.real:
        if not args.key_file:
            print("NOT_RUN: --real requires a key-file reference; no key was opened", file=sys.stderr)
            return 2
        print("NOT_RUN: real mode is disabled pending user authorization; no key was opened")
        return 2
    config = TimerConfig(live_stop=args.live_stop, daily_gas_budget_usd=args.daily_gas_budget_usd,
                         event_attempt_limit=args.event_limit,
                         consecutive_failure_limit=args.failure_limit,
                         nonce_accounts=args.nonce_accounts,
                         wall_clock_offset_ms=args.clock_offset_ms,
                         rpc_budget_rps=args.rpc_budget_rps,
                         first_send_offset_ms=args.first_send_offset_ms,
                         retry_delays_ms=tuple(int(v) for v in args.retry_delays_ms.split(",") if v),
                         drift_window_ms=args.drift_window_ms,
                         block_interval_ms=args.block_interval_ms,
                         approved_contract_address=args.contract_address,
                         quote_max_age_seconds=args.quote_max_age_seconds)
    check_live_stop(config.live_stop)
    guard = Guard.load(args.guard_state,
                       daily_gas_budget_usd=config.daily_gas_budget_usd,
                       max_event_attempts=config.event_attempt_limit,
                       max_consecutive_failures=config.consecutive_failure_limit)
    call_specs: dict[str, dict[str, Any]] = {}
    simulator = None
    signers = [Account.create() for _ in range(config.nonce_accounts)]
    if args.enable_eth_call:
        reason = None
        try:
            if args.eth_call_rps <= 0 or args.eth_call_rps > config.rpc_budget_rps:
                raise SimulationDependencyError("eth_call rate exceeds configured shared RPC budget")
            if args.rpc_gate_path is None or args.runtime_artifact is None:
                raise SimulationDependencyError("shared RPC gate path or reviewed runtime artifact missing")
            if args.contract_address is None:
                raise SimulationDependencyError("approved executor address missing")
            simulator = EthCallOnly(args.rpc_url_env, args.eth_call_rps, gate_path=args.rpc_gate_path)
            override = build_state_override(args.runtime_artifact, args.contract_address,
                signers[0].address, [signer.address for signer in signers])
            config = replace(config, expected_runtime_code_hash=override["runtime_code_hash"],
                expected_owner_address=signers[0].address,
                simulation_runtime_code=override["runtime_code"],
                simulation_state_override=override["state_override"],
                expected_executor_addresses=tuple(signer.address for signer in signers),
                simulation_required=True)
        except (SimulationError, StateOverrideError, ValueError, TypeError) as exc:
            reason = str(exc)
            simulator = None
            config = replace(config, simulation_required=True,
                             simulation_dependency_reason=reason)
    offset = guard.prediction_offset or args.offset
    deadline = time.monotonic() + args.duration_seconds
    pending = recover_pending(guard, args.events, args.guard_state)
    seen: set[str] = set(guard.seen_events)
    rpc_calls = 0
    signed_intents = 0
    prepared_attempts: dict[tuple[str, int], dict[str, Any]] = {}
    prepare_retry_after: dict[tuple[str, int], float] = {}
    while True:
        calibration = read_calibration(args.clock_calibration, args.clock_observations,
                                       expected_offset_bytes=args.clock_observations_offset)
        if calibration.get("status") == "LEARNED":
            config = replace(config, wall_clock_offset_ms=float(calibration["clock_offset_ms"]),
                             clock_calibration_status="LEARNED",
                             clock_offset_uncertainty_ms=float(calibration["uncertainty_ms"]))
        else:
            config = replace(config, wall_clock_offset_ms=args.clock_offset_ms,
                             clock_calibration_status="UNKNOWN",
                             clock_offset_uncertainty_ms=calibration.get("uncertainty_ms"))
        check_live_stop(config.live_stop)
        if calibration.get("status") != "LEARNED":
            now_epoch = time.time()
            for key, (event, plan, due) in list(pending.items()):
                if due <= now_epoch:
                    finish_pending(key, event, plan, "SKIPPED_CLOCK_CALIBRATION_UNKNOWN",
                                   "fresh raw clock calibration unavailable at due time",
                                   pending, guard, args, "SKIPPED")
                    prepared_attempts.pop(key, None)
            guard.save(args.guard_state)
            append_jsonl(args.heartbeat, {"at_ns": time.time_ns(), "events_seen": len(seen),
                "pending_attempts": len(pending), "mode": "DRY_RUN", "rpc_calls": rpc_calls,
                "broadcasts": 0, "clock_offset_ms": None, "clock_calibration_status": "UNKNOWN",
                "clock_offset_uncertainty_ms": calibration.get("uncertainty_ms"),
                "clock_calibration_sha256": calibration.get("observations_sha256"),
                "known_failures": guard.known_failures, "unknown_outcomes": guard.unknown_outcomes,
                "skipped_attempts": guard.skipped_attempts, "consecutive_failures": guard.consecutive_failures,
                "halted": guard.halted})
            if args.once or time.monotonic() >= deadline:
                break
            time.sleep(min(args.poll_seconds, max(0.0, deadline - time.monotonic())))
            continue
        call_specs = load_intents(args.calls)
        rows, offset = read_predictions(args.predictions, offset)
        guard.prediction_offset = offset
        now_epoch = time.time()
        for prediction in rows:
            reader_received_at_ns = time.time_ns()
            prediction_t = float(prediction.get("t", prediction.get("ts", 0)) or 0)
            for event in eligible_events(prediction):
                event["prediction_t"] = prediction_t
                event["reader_received_at_ns"] = reader_received_at_ns
                event["clock_calibration_status"] = config.clock_calibration_status
                event["clock_offset_ms"] = config.wall_clock_offset_ms
                event["clock_offset_uncertainty_ms"] = config.clock_offset_uncertainty_ms
                event["_require_clock_proof"] = True
                event["clock_calibration_proof"] = {key: calibration.get(key) for key in (
                    "status", "method", "clock_offset_ms", "uncertainty_ms", "offset_interval_ms",
                    "sample_count", "computed_at_ns", "latest_valid_observation_ns",
                    "observations_sha256", "observations_offset_bytes", "observations_end_bytes")}
                event_id = event["event_id"]
                if event_id in seen:
                    continue
                seen.add(event_id)
                guard.seen_events.append(event_id)
                plans = plan_attempts(event, config)
                t_star = int(event["t_star"])
                for plan in plans:
                    due = scheduled_epoch(t_star, plan["offset_ms"], config.wall_clock_offset_ms)
                    key = (event_id, int(plan["attempt"]))
                    if due <= now_epoch:
                        append_jsonl(args.events, {"event_id": event_id, "attempt": plan["attempt"],
                                                   "phase": "terminal", "terminal": True,
                                                   "mode": "SIMULATED", "status": "STALE_PREDICTION",
                                                   "t_star": t_star, "scheduled_at_ns": int(due * 1e9),
                                                   "observed_at_ns": time.time_ns(), "dispatch": "DISABLED"})
                        guard.record_outcome("SKIPPED")
                        guard.save(args.guard_state)
                    else:
                        pending[key] = (event, plan, due)
                        guard.pending_attempts[f"{event_id}:{plan['attempt']}"] = {
                            "event": event, "plan": plan, "due": due}
        guard.save(args.guard_state)
        # Bind preparation to the current, freshly revalidated raw clock proof.
        current_clock_proof = {key: calibration.get(key) for key in (
            "status", "method", "clock_offset_ms", "uncertainty_ms", "offset_interval_ms",
            "sample_count", "computed_at_ns", "latest_valid_observation_ns",
            "observations_sha256", "observations_offset_bytes", "observations_end_bytes")}
        for event, _plan, _due in pending.values():
            event["clock_calibration_status"] = "LEARNED"
            event["clock_offset_ms"] = config.wall_clock_offset_ms
            event["clock_offset_uncertainty_ms"] = config.clock_offset_uncertainty_ms
            event["clock_calibration_proof"] = current_clock_proof
        # Perform owner/runtime/nonce reads and sign before the scheduled instant.
        for key, (event, plan, due) in list(pending.items()):
            if (key in prepared_attempts or due - time.time() > args.prepare_lead_seconds
                    or time.time() < prepare_retry_after.get(key, 0.0)):
                continue
            call_spec = call_specs.get(event["event_id"])
            if call_spec is None:
                continue
            slot = int(plan["nonce_slot"])
            signer = signers[slot]
            nonce_array = call_spec.get("nonce_by_slot")
            if (not isinstance(nonce_array, list) or slot >= len(nonce_array)) and simulator is None:
                continue
            initial_nonce = int(nonce_array[slot]) if isinstance(nonce_array, list) and slot < len(nonce_array) else 0
            try:
                result = process_attempt(event, plan, call_spec, signer, initial_nonce, guard, config,
                                         args.events, simulator, args.guard_state, prepare_only=True)
                if not isinstance(result, dict):
                    raise SafetyStop("preparation did not return a process-local signed intent")
                prepared_attempts[key] = result
                signed_intents += 1
            except (SimulationDependencyError, SimulationError, SafetyStop, ValueError, KeyError) as exc:
                prepare_retry_after[key] = time.time() + min(15.0, max(1.0, args.prepare_lead_seconds / 3))
                append_jsonl(args.events, {"event_id": event["event_id"], "attempt": plan["attempt"],
                    "phase": "prepare_skipped", "reason": str(exc), "dispatch": "DISABLED",
                    "retry_after_ns": int(prepare_retry_after[key] * 1e9)})
            if simulator is not None:
                rpc_calls = simulator.calls_made
        due_keys = sorted((key for key, (_, _, due) in pending.items() if due <= time.time()),
                          key=lambda key: (pending[key][2], key))
        for key in due_keys:
            event, plan, due = pending[key]
            if is_stale_schedule(time.time(), due, args.max_lateness_ms):
                finish_pending(key, event, plan, "STALE_SCHEDULER", "past maximum lateness",
                               pending, guard, args, "SKIPPED")
                continue
            call_spec = call_specs.get(event["event_id"])
            if call_spec is None:
                finish_pending(key, event, plan, "SKIPPED_NO_CALLDATA", "no matching call-intent adapter row",
                               pending, guard, args, "SKIPPED")
                continue
            slot = int(plan["nonce_slot"])
            signer = signers[slot]
            prepared = prepared_attempts.get(key)
            if prepared is None:
                finish_pending(key, event, plan, "SKIPPED_UNPREPARED_AT_DUE",
                               "no fresh pre-signed intent before deadline", pending, guard, args, "SKIPPED")
                continue
            try:
                check_live_stop(config.live_stop)
                if is_stale_schedule(time.time(), due, args.max_lateness_ms):
                    raise SafetyStop("past maximum lateness at simulated dispatch")
                if simulator is None:
                    result = "NOT_RUN_OFFLINE"
                else:
                    result = simulate_prepared(prepared, config, simulator, args.events, guard, args.guard_state, args.max_lateness_ms)
                category = "KNOWN_FAILURE" if result == "REVERT" else "UNKNOWN"
                finish_pending(key, event, plan, result, None, pending, guard, args, category)
                prepared_attempts.pop(key, None)
            except SimulationDependencyError as exc:
                finish_pending(key, event, plan, "NOT_RUN_SIMULATION_DEPENDENCY", str(exc),
                               pending, guard, args, "SKIPPED")
            except SimulationError as exc:
                finish_pending(key, event, plan, "UNKNOWN_SIMULATION_ERROR", str(exc),
                               pending, guard, args, "UNKNOWN")
            except (SafetyStop, ValueError, KeyError) as exc:
                finish_pending(key, event, plan, "SKIPPED_REFUSED", str(exc),
                               pending, guard, args, "SKIPPED")
            if simulator is not None:
                rpc_calls = simulator.calls_made
        guard.save(args.guard_state)
        append_jsonl(args.heartbeat, {"at_ns": time.time_ns(), "events_seen": len(seen),
                                      "pending_attempts": len(pending), "mode": "DRY_RUN",
                                      "rpc_calls": rpc_calls, "broadcasts": 0,
                                      "clock_offset_ms": (config.wall_clock_offset_ms if config.clock_calibration_status == "LEARNED" else None),
                                      "clock_calibration_status": config.clock_calibration_status,
                                      "clock_offset_uncertainty_ms": config.clock_offset_uncertainty_ms,
                                      "clock_calibration_sha256": calibration.get("observations_sha256"),
                                      "paper_budget_basis": guard.budget_basis_by_day.get(
                                          datetime.now(timezone.utc).date().isoformat(), "UNSPENT"),
                                      "paper_reserved_usd": guard.paper_reserved_by_day.get(
                                          datetime.now(timezone.utc).date().isoformat(), 0.0),
                                      "hypothetical_committed_upper_bound_usd": guard.hypothetical_committed_upper_bound_by_day.get(
                                          datetime.now(timezone.utc).date().isoformat(), 0.0),
                                      "known_failures": guard.known_failures,
                                      "unknown_outcomes": guard.unknown_outcomes,
                                      "skipped_attempts": guard.skipped_attempts,
                                      "consecutive_failures": guard.consecutive_failures,
                                      "halted": guard.halted})
        if args.once or time.monotonic() >= deadline:
            break
        waits = [args.poll_seconds, max(0.0, deadline - time.monotonic())]
        if pending:
            next_due = min(item[2] for item in pending.values())
            until_prepare = next_due - args.prepare_lead_seconds - time.time()
            if until_prepare > 0:
                waits.append(until_prepare)
        time.sleep(min(waits))
    print(json.dumps({"mode": "DRY_RUN", "events_seen": len(seen), "pending_attempts": len(pending),
                      "rpc_calls": rpc_calls, "signed_intents": signed_intents, "broadcasts": 0,
                      "stopped_at": datetime.now(timezone.utc).isoformat()}, sort_keys=True))
    return 0


def main() -> int:
    p = argparse.ArgumentParser(description="wsNET timing safety gate (zero-send)")
    p.add_argument("--predictions", type=Path, required=True)
    p.add_argument("--calls", type=Path, help="JSONL intents from the contract/predictor adapter")
    p.add_argument("--events", type=Path, required=True)
    p.add_argument("--heartbeat", type=Path, required=True)
    p.add_argument("--guard-state", type=Path, required=True)
    p.add_argument("--live-stop", type=Path, default=Path("LIVE_STOP"))
    p.add_argument("--once", action="store_true")
    p.add_argument("--duration-seconds", type=float, default=21_600)
    p.add_argument("--poll-seconds", type=float, default=1)
    p.add_argument("--daily-gas-budget-usd", type=float, default=2.0,
                   help="zero-send paper gas reserve cap; valuation basis is recorded per intent")
    p.add_argument("--event-limit", type=int, default=3)
    p.add_argument("--failure-limit", type=int, default=3)
    p.add_argument("--nonce-accounts", type=int, choices=(1, 2, 3), default=1)
    p.add_argument("--clock-offset-ms", type=float, default=0.0,
                   help="explicit provisional offset; does not establish calibration")
    p.add_argument("--clock-calibration", type=Path)
    p.add_argument("--clock-observations", type=Path)
    p.add_argument("--clock-observations-offset", type=int, default=0)
    p.add_argument("--rpc-budget-rps", type=float, default=1.5)
    p.add_argument("--first-send-offset-ms", type=float, default=0.0)
    p.add_argument("--retry-delays-ms", default="100,200,300")
    p.add_argument("--drift-window-ms", type=int, default=2500)
    p.add_argument("--block-interval-ms", type=int, default=1000)
    p.add_argument("--max-lateness-ms", type=float, default=250)
    p.add_argument("--prepare-lead-seconds", type=float, default=25.0)
    p.add_argument("--quote-max-age-seconds", type=float, default=60.0)
    p.add_argument("--contract-address", help="approved LiqWsNet executor address")
    p.add_argument("--offset", type=int, default=0)
    p.add_argument("--enable-eth-call", action="store_true")
    p.add_argument("--rpc-gate-path", type=Path, help="shared external-volume RPC pacing state for adapter and timer")
    p.add_argument("--runtime-artifact", type=Path, help="reviewed Foundry artifact with deployedBytecode and storageLayout")
    p.add_argument("--rpc-url-env", default="LIQ_READ_RPC_URL")
    p.add_argument("--eth-call-rps", type=float, default=0.0)
    p.add_argument("--real", action="store_true", help="disabled; accepts only a key-file path reference")
    p.add_argument("--key-file", type=Path, help="path reference only; this CLI never opens it")
    return run(p.parse_args())


if __name__ == "__main__":
    raise SystemExit(main())
