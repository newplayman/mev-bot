"""Bounded read-only C2 smoke using one fresh T8 prediction and real RH state.

This path signs only with an in-memory random account. The broadcast function is
structurally disabled; only eth_call is reachable. It stops before 13 RPC calls.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import time
import tomllib
from pathlib import Path
from typing import Any

from eth_account import Account

from .cli import process_attempt
from .morpho import GasEthQuoteProvider, MorphoReadProvider
from .rpc import ReadOnlyRpc
from .safety import Guard, SafetyStop
from .simulation import EthCallOnly
from .state_override import PINNED_ARTIFACT_SHA256, build_state_override
from .timer import TimerConfig, eligible_events, plan_attempts

MAX_REQUESTS = 12
SYNTHETIC_SMOKE_TSTAR_S = 120


def latest_fresh_prediction(path: Path, now: float, max_age_s: float = 180) -> dict[str, Any]:
    # Prediction mirror is small append-only JSONL; scan backward so an empty
    # latest market row does not hide another fresh candidate in the same cycle.
    with path.open("rb") as stream:
        rows = stream.read().splitlines()
    for line in reversed(rows):
        if not line.strip():
            continue
        try:
            item = json.loads(line)
        except (UnicodeDecodeError, json.JSONDecodeError):
            continue
        if not isinstance(item, dict):
            continue
        stamp = float(item.get("ts", item.get("t", 0)) or 0)
        has_candidate = any(isinstance(row, dict) and isinstance(row.get("u"), str)
                            and len(row["u"]) == 42 and row["u"].startswith("0x")
                            for row in item.get("top", []))
        if (has_candidate and item.get("market", "").lower() in {
                "0xaa586d26a6fe62d9c0f0948fede6e2130500ac7a655587447e2d4a37e6330589",
                "0xf47c7a7a1ff6c7444e6fcfa20a71f439e4525f4f9640fe6ba5c080f6f2a9d33f"
                } and 0 <= now - stamp <= max_age_s):
            item["_smoke_source_timestamp"] = stamp
            return item
    raise ValueError("no fresh T8 prediction row has a borrower candidate")


def main() -> int:
    parser = argparse.ArgumentParser(description="≤12-call zero-send RH C2 smoke")
    parser.add_argument("--source-dir", type=Path, required=True)
    parser.add_argument("--contracts-config", type=Path,
                        default=Path(__file__).resolve().parents[2] / "config" / "contracts.toml")
    parser.add_argument("--runtime-artifact", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--contract-address", default="0x0000000000000000000000000000000000009004",
                        help="ephemeral eth_call target; bytecode/state are always locally overridden")
    parser.add_argument("--min-profit-usdg", type=int, default=1_000_000,
                        help="smoke-only threshold in raw USDG base units")
    parser.add_argument("--gas-limit", type=int, default=1_200_000)
    parser.add_argument("--rpc-rps", type=float, default=0.3)
    parser.add_argument("--rpc-url-env", default="LIQ_READ_RPC_URL")
    parser.add_argument("--rpc-gate-path", type=Path, required=True)
    parser.add_argument("--source-pid", type=int, default=24301)
    parser.add_argument("--quote-max-age-seconds", type=float, default=60)
    args = parser.parse_args()
    if not 0 < args.rpc_rps <= 0.3:
        parser.error("shared smoke budget must be at most 0.3 requests/second")
    if args.gas_limit <= 0 or args.min_profit_usdg <= 0:
        parser.error("gas limit and smoke min-profit must be positive")
    if args.output_dir.exists() and any(args.output_dir.iterdir()):
        parser.error("output directory must be new or empty; existing evidence is never overwritten")
    args.output_dir.mkdir(parents=True, exist_ok=True)
    stop_path = args.output_dir / "SMOKE_LIVE_STOP"
    if stop_path.exists():
        raise SafetyStop("smoke LIVE_STOP already exists")

    source_hb = json.loads((args.source_dir / "heartbeat.json").read_text())
    if int(source_hb.get("pid", -1)) != args.source_pid:
        raise SafetyStop("T8 source heartbeat PID mismatch")
    if time.time() - float(source_hb.get("t", 0)) > 180:
        raise SafetyStop("T8 source heartbeat is stale")
    prediction = latest_fresh_prediction(args.source_dir / "predictions.jsonl", time.time())
    candidates = list(eligible_events(prediction))
    if candidates:
        event = candidates[0]
        source_tstar = event.get("t_star")
    else:
        row = next((item for item in prediction.get("top", [])
                    if isinstance(item, dict) and isinstance(item.get("u"), str)
                    and len(item["u"]) == 42 and item["u"].startswith("0x")), None)
        if row is None:
            raise SafetyStop("latest prediction has no borrower candidate")
        source_tstar = None
        event = {"event_id": f"{prediction['market']}:{row['u']}:SMOKE_ONLY",
                 "market": prediction["market"], "borrower": row["u"],
                 "trigger_kind": row.get("kind", "SMOKE_ONLY"), "debt_usd": row.get("debt_usd")}
    # A smoke may lack T*; its synthetic time key is excluded from study acceptance.
    event["t_star"] = int(time.time()) + SYNTHETIC_SMOKE_TSTAR_S
    event["event_id"] = "SMOKE_ONLY:" + event["event_id"]
    event["trigger_kind"] = "C2_READONLY_SMOKE"

    with args.contracts_config.open("rb") as stream:
        contracts = tomllib.load(stream)
    morpho_address = contracts["protocols"]["morpho_blue"]["morpho_blue"]
    factory = contracts["protocols"]["uniswap_v3"]["factory"]
    weth = contracts["tokens"]["weth"]["address"]
    rpc = ReadOnlyRpc(args.rpc_url_env, args.rpc_rps, args.rpc_gate_path)
    rpc.trace_path = args.output_dir / "rpc-responses.jsonl"
    snapshot = rpc.snapshot()
    position = MorphoReadProvider(rpc, morpho_address).position(
        event["market"], event["borrower"], snapshot)
    quote = GasEthQuoteProvider(rpc, factory, weth).quote(args.gas_limit, snapshot)
    if position["block_hash"].lower() != quote["block_hash"].lower():
        raise SafetyStop("position and gas quote block hashes differ")

    signer = Account.create()
    override = build_state_override(args.runtime_artifact, args.contract_address,
                                    signer.address, [signer.address])
    simulator = EthCallOnly(args.rpc_url_env, args.rpc_rps, gate_path=args.rpc_gate_path)
    simulator.trace_path = args.output_dir / "rpc-responses.jsonl"
    target_code = simulator.get_code(args.contract_address, snapshot["block_ref"])
    if target_code != "0x":
        raise SafetyStop("eth_call target already has chain code; refusing to override nonempty address")
    proof = simulator.verify_runtime_override(
        args.contract_address, override["runtime_code"], override["runtime_code_hash"],
        signer.address, [signer.address], override["state_override"], snapshot["block_ref"],
        verify_executor_count=False)
    override_json = json.dumps(override, sort_keys=True, separators=(",", ":"))
    override_path = args.output_dir / "smoke-state-override.json"
    with override_path.open("x", encoding="utf-8") as stream:
        stream.write(override_json + "\n")
    override_sha256 = hashlib.sha256(override_json.encode()).hexdigest()
    calls_before_execution = rpc.request_count + simulator.calls_made
    if calls_before_execution != 10:
        raise SafetyStop(f"smoke RPC budget invariant failed before execution: {calls_before_execution}, expected 10")

    market_params = position["market_params"]
    request = {"borrower": event["borrower"], "seized_assets": 0,
               "repaid_shares": position["borrow_shares_raw"],
               "min_profit_usdg": args.min_profit_usdg,
               "market_params": market_params}
    gas_usdg = quote["worst_case_gas_usdg"]
    call_spec = {"event_id": event["event_id"], "market": event["market"],
        "contract_address": args.contract_address, "requests": [request],
        "gas_limit": args.gas_limit, "gas_price_wei": quote["gas_price_wei"],
        "eth_usd": None, "eth_usd_model": quote["eth_usdg_per_weth"],
        "eth_usdg_per_weth": quote["eth_usdg_per_weth"],
        "worst_case_gas_usd": None, "worst_case_gas_usd_model": gas_usdg,
        "nonce_by_slot": [], "budget_basis": "MODEL_USDG_USD_1",
        "real_usd_cost_status": "UNKNOWN", "usdg_usd_assumption": "1",
        "quote_unit": "USDG;USDG_USD_parity_unknown",
        "gas_limit_calibration_status": "CALIBRATION_PENDING",
        "quote_timestamp": quote["quote_timestamp"],
        "quote_provenance": {key: quote.get(key) for key in
            ("quote_source", "quote_unit", "price_pool", "block_number", "block_hash", "block_timestamp")},
        "position_provenance": {key: position.get(key) for key in
            ("block_number", "block_hash", "block_timestamp", "provenance")}}
    config = TimerConfig(live_stop=stop_path, daily_gas_budget_usd=2.0,
        nonce_accounts=1, approved_contract_address=args.contract_address,
        quote_max_age_seconds=args.quote_max_age_seconds,
        expected_runtime_code_hash=override["runtime_code_hash"],
        expected_owner_address=signer.address,
        simulation_runtime_code=override["runtime_code"],
        simulation_state_override=override["state_override"],
        expected_executor_addresses=(signer.address,), simulation_required=True,
        simulation_block_selector=snapshot["block_ref"],
        simulation_verify_executor_count=False)
    plan = plan_attempts(event, config)[0]
    started = time.time()
    result = process_attempt(event, plan, call_spec, signer, 0, Guard(), config,
        args.output_dir / "smoke-events.jsonl", simulator, None)
    elapsed = time.time() - started
    total_calls = rpc.request_count + simulator.calls_made
    if total_calls > MAX_REQUESTS:
        raise SafetyStop(f"smoke exceeded {MAX_REQUESTS} RPC requests: {total_calls}")
    summary = {"mode": "C2_READONLY_SMOKE", "result": result,
        "classification": "SMOKE_ONLY_NOT_C2_ACCEPTANCE",
        "source_pid": args.source_pid,
        "source_prediction_timestamp": prediction.get("_smoke_source_timestamp"),
        "source_prediction_tstar": source_tstar,
        "synthetic_smoke_tstar_excluded_from_acceptance": True,
        "snapshot_block": snapshot["block_number"], "snapshot_hash": snapshot["block_hash"],
        "position_provenance": position["provenance"],
        "quote_source": quote["quote_source"], "quote_unit": quote["quote_unit"],
        "real_usd_cost_status": "UNKNOWN", "budget_basis": "MODEL_USDG_USD_1",
        "runtime_verification": proof["verification"],
        "artifact_sha256": override["artifact_sha256"],
        "runtime_code_hash": override["runtime_code_hash"],
        "target_chain_code": "EMPTY",
        "state_override_path": str(override_path), "state_override_sha256": override_sha256,
        "rpc_methods": rpc.methods + simulator.methods,
        "rpc_raw_response_trace": rpc.responses + simulator.responses,
        "rpc_calls": total_calls, "elapsed_s": round(elapsed, 3), "broadcasts": 0}
    summary_path = args.output_dir / "smoke-summary.json"
    with summary_path.open("x", encoding="utf-8") as stream:
        stream.write(json.dumps(summary, sort_keys=True) + "\n")
    print(json.dumps(summary, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
