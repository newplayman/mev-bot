"""User-runtime continuous runner plus a read-only, manifest-pinned adapter child."""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
import threading
from pathlib import Path
from typing import Any

from .operator import OperatorJournal, OperatorStop, load_signer_from_file_reference
from .operator_cli import _load_operator


class ContinuousStartError(RuntimeError):
    pass


def _namespace(a: argparse.Namespace, approval: Path, level1: Path, level1_sha256: str) -> argparse.Namespace:
    return argparse.Namespace(approval=approval, level1_record=level1,
        level1_sha256=level1_sha256, pool=a.pool, pool_sha256=a.pool_sha256,
        measurement_evidence=a.measurement_evidence, measurement_sha256=a.measurement_sha256,
        journal=a.journal, clock_calibration=a.clock_calibration,
        clock_observations=a.clock_observations)


def _route_specs(a: argparse.Namespace) -> list[tuple[str, Path, Path, str]]:
    specs = []
    for route in ("official", "blockrazor"):
        approval = getattr(a, f"{route}_approval")
        record = getattr(a, f"{route}_level1_record")
        digest = getattr(a, f"{route}_level1_sha256")
        if approval is None and record is None and digest is None:
            continue
        if approval is None or record is None or digest is None:
            raise ContinuousStartError(f"{route} approval, Level-1 record and SHA pin must be supplied together")
        specs.append((route, approval, record, digest))
    if not specs:
        raise ContinuousStartError("at least one externally pinned route manifest is required")
    return specs


def _source_policy(approval: Any, max_due_offset_ms: int = 0):
    from .continuous_runner import SourcePolicy
    doc = approval.document
    source = doc["candidate_source"]
    return SourcePolicy(
        predictions_path=Path(source["predictions_path"]),
        calls_path=Path(source["calls_path"]),
        source_heartbeat_path=Path(source["source_heartbeat_path"]),
        adapter_heartbeat_path=Path(source["adapter_heartbeat_path"]),
        contract_address=doc["contract_address"],
        min_profit_usdg=doc["min_profit_usdg"],
        expected_source_pid=source["expected_source_pid"],
        heartbeat_max_age_s=source["heartbeat_max_age_s"],
        prediction_max_age_s=source["prediction_max_age_s"],
        call_max_age_s=source["call_max_age_s"],
        position_max_age_s=source["position_max_age_s"],
        max_due_offset_ms=max_due_offset_ms)


def _adapter_command(a: argparse.Namespace, policy: Any, approval: Any) -> list[str]:
    source_dir = Path(a.source_dir).resolve(strict=False)
    if source_dir != policy.predictions_path.parent:
        raise ContinuousStartError("mirror input directory differs from manifest-pinned predictions directory")
    if policy.predictions_path.name != "predictions.jsonl":
        raise ContinuousStartError("pinned T8 prediction filename must be predictions.jsonl")
    source_events = policy.predictions_path.with_name("events.jsonl")
    if source_events.parent != source_dir:
        raise ContinuousStartError("source events path is not in the pinned T8 input directory")
    adapter_events = policy.calls_path.with_name("adapter-events.jsonl")
    clock_source = approval.document["clock_source"]
    endpoint_alias = clock_source["rpc_endpoint_alias"]
    adapter_rps = 1.5
    adapter_duration = float(a.duration_seconds) + 300.0
    c1_status = approval.document.get("C1", {}).get("status")
    gas_status = "REVIEWED" if c1_status == "PASS" else "CALIBRATION_PENDING"
    return [sys.executable, "-m", "bot.liq_wsnet.adapter",
        "--predictions", str(policy.predictions_path),
        "--source-heartbeat", str(policy.source_heartbeat_path),
        "--source-events", str(source_events),
        "--rpc-rps", str(adapter_rps),
        "--rpc-pool", str(a.pool), "--rpc-pool-sha256", a.pool_sha256,
        "--rpc-measurement", str(a.measurement_evidence),
        "--rpc-measurement-sha256", a.measurement_sha256,
        "--rpc-limiter-state-path", approval.document["rpc_limiter_state_path"],
        "--rpc-endpoint-alias", endpoint_alias,
        "--calls", str(policy.calls_path), "--events", str(adapter_events),
        "--heartbeat", str(policy.adapter_heartbeat_path),
        "--contract-address", approval.document["contract_address"],
        "--min-profit-usdg", str(approval.document["min_profit_usdg"]),
        "--gas-limit", str(approval.document["limits"]["gas_limit"]),
        "--gas-calibration-status", gas_status,
        "--source-pid", str(policy.expected_source_pid),
        "--duration-seconds", str(adapter_duration), "--poll-seconds", "1",
        "--heartbeat-max-age-seconds", str(policy.heartbeat_max_age_s),
        "--intent-lookahead-seconds", "120", "--quote-refresh-seconds", "35"]


def _adapter_ready(policy: Any) -> bool:
    try:
        source = json.loads(policy.source_heartbeat_path.read_text(encoding="utf-8"))
        lines = policy.adapter_heartbeat_path.read_text(encoding="utf-8").splitlines()
        adapter = json.loads(lines[-1]) if lines else {}
        now = time.time()
        return (int(source["pid"]) == policy.expected_source_pid
            and 0 <= now - float(source["t"]) <= policy.heartbeat_max_age_s
            and adapter.get("heartbeat") == "RUNNING" and adapter.get("source_fresh") is True
            and adapter.get("rpc_setup_error") is None
            and 0 <= now - int(adapter["at_ns"]) / 1e9 <= policy.heartbeat_max_age_s)
    except (OSError, ValueError, TypeError, KeyError, json.JSONDecodeError, IndexError):
        return False



def policy_alias(approval: Any) -> str:
    return str(approval.document["clock_source"]["rpc_endpoint_alias"])

def _clock_observer_worker(operator: Any, stop: threading.Event) -> None:
    """Append f09-compatible raw observations through the shared pinned official pool."""
    from .clock_calibration import ClockCalibrationObserver, read_chrony_tracking
    approval = operator.approval.document
    pin = approval["clock_source"]
    observations = Path(pin["observations_path"])
    calibration = Path(pin["calibration_path"])
    offset = observations.stat().st_size if observations.exists() else 0
    observer = ClockCalibrationObserver(observations, calibration, initial_offset_bytes=offset,
        max_uncertainty_ms=float(approval["max_clock_uncertainty_ms"]))
    rpc = getattr(operator.rpc, "read_rpc", operator.rpc)
    alias = pin["rpc_endpoint_alias"]
    period = float(pin["sample_interval_s"])
    next_sample = time.monotonic()
    while not stop.is_set():
        try:
            started = time.time_ns()
            header = rpc.read_pinned_endpoint(alias, "eth_getBlockByNumber", ["latest", False])
            ended = time.time_ns()
            snapshot = {"block_number": int(header["number"], 16),
                "block_timestamp": int(header["timestamp"], 16), "block_hash": str(header["hash"]),
                "request_started_ns": started, "response_received_ns": ended}
            observer.observe(snapshot)
        except Exception:
            # Missing/429/invalid responses simply leave the raw proof stale/UNKNOWN.
            pass
        next_sample += period
        after_sample = time.monotonic()
        if next_sample <= after_sample:
            next_sample = after_sample + period
        delay = max(0.0, next_sample - after_sample)
        if stop.wait(delay):
            break


def _fresh_clock_proof(operator: Any) -> bool:
    try:
        proof = operator.chain_clock_proof_reader()
        latest = int(proof["latest_valid_observation_ns"])
        now = time.time_ns()
        return (proof.get("status") == "LEARNED" and latest <= now
                and now - latest <= 20_000_000_000)
    except Exception:
        return False


def _quote_refresher_worker(approval: Any, stop: threading.Event) -> None:
    """Keep the independently pinned USD reference fresh outside signing hot paths."""
    source = approval.document["eth_usd_quote_source"]
    interval = float(source["refresh_interval_s"])
    while not stop.is_set():
        try:
            approval.read_fresh_quote(time.time(), refresh=True)
        except Exception:
            # Stale/unknown quote keeps startup closed and later attempts fail closed.
            pass
        if stop.wait(interval):
            break


def _fresh_usd_quote(approval: Any) -> bool:
    try:
        approval.read_fresh_quote(time.time(), refresh=False)
        return True
    except Exception:
        return False


def run_continuous_start(a: argparse.Namespace, *, popen: Any = subprocess.Popen,
                         sleeper: Any = time.sleep, ready_timeout_s: float = 180.0) -> dict[str, Any]:
    """Load pinned route operators, start the readonly adapter, then bounded runner."""
    if os.environ.get("LIQ_LIVE_RUNTIME_ACK") != "AUTHORIZE_LIQ_WSNET_LIVE_SEND":
        raise OperatorStop("user runtime acknowledgement missing")
    if type(a.duration_seconds) not in (int, float) or not 1 <= a.duration_seconds <= 21_600:
        raise ContinuousStartError("continuous duration must be in (0,21600] seconds")
    if not a.measurement_sha256.startswith("0x") or not a.pool_sha256.startswith("0x"):
        raise ContinuousStartError("pool measurement evidence hashes are required")
    specs = _route_specs(a)
    operators = {}
    for route_name, manifest, level1, digest in specs:
        op = _load_operator(_namespace(a, manifest, level1, digest),
                            os.environ["LIQ_LIVE_RUNTIME_ACK"])
        expected = "official_rpc" if route_name == "official" else "blockrazor"
        if op.approval.route != expected:
            raise ContinuousStartError(f"{route_name} manifest pins a different send route")
        operators[expected] = op
    clock_pins = {json.dumps(op.approval.document["clock_source"], sort_keys=True, separators=(",", ":"))
                  for op in operators.values()}
    quote_pins = {json.dumps({"source": op.approval.document["eth_usd_quote_source"],
                              "quote": op.approval.document["eth_usd_quote"]},
                             sort_keys=True, separators=(",", ":"))
                  for op in operators.values()}
    if len(clock_pins) != 1:
        raise ContinuousStartError("official and BlockRazor manifests must pin the same clock files, alias and cadence")
    if len(quote_pins) != 1:
        raise ContinuousStartError("official and BlockRazor manifests must pin the same USD quote source and bounds")
    from .continuous_runner import (ContinuousRunner, RunnerPolicy, T8JsonlCandidateSource)
    first = next(iter(operators.values()))
    max_due_offset_ms = max(int(entry["offset_ms"])
        for operator in operators.values()
        for entry in operator.approval.document["attempt_plan"])
    policy = _source_policy(first.approval, max_due_offset_ms)
    if any(op.approval.document.get("candidate_source") != policy.approval_binding()
           for op in operators.values()):
        raise ContinuousStartError("route manifests must pin the same source and maximum approved due window")
    journal_path = Path(first.approval.document["operator_journal_path"]).resolve(strict=False)
    requested_journal = Path(a.journal).resolve(strict=False)
    if requested_journal != journal_path:
        raise ContinuousStartError("journal path differs from manifest-pinned canonical shared path")
    signer_loaders = {}
    for item in a.signer_ref:
        if "=" not in item:
            raise ContinuousStartError("signer ref must be ADDRESS=absolute-file-reference")
        address, path = item.split("=", 1)
        if not (address.startswith("0x") and len(address) == 42 and Path(path).is_absolute()):
            raise ContinuousStartError("signer address/file reference is malformed")
        if address.lower() in signer_loaders:
            raise ContinuousStartError("duplicate executor signer reference")
        signer_path = Path(path)
        signer_loaders[address.lower()] = lambda p=signer_path: load_signer_from_file_reference(p)
    source = T8JsonlCandidateSource(policy)
    runner = ContinuousRunner(operators_by_route=operators, signer_loaders=signer_loaders,
        source=source, journal=first.journal,
        clock_proof_reader=first.chain_clock_proof_reader,
        live_stop=Path(first.approval.document["live_stop_path"]),
        policy=RunnerPolicy(max_duration_s=float(a.duration_seconds)))
    child = None
    try:
        command = _adapter_command(a, policy, first.approval)
        raw_pool = json.loads(a.pool.read_text(encoding="utf-8"))
        alias = policy_alias(first.approval)
        if raw_pool.get("name") == "robinhood" and "schema" not in raw_pool:
            endpoint_env_name = "LIQ_RPC_URL_" + "".join(
                char if char.isalnum() else "_" for char in alias.upper())
        else:
            endpoint_row = next((row for row in raw_pool.get("endpoints", [])
                                 if isinstance(row, dict) and row.get("name") == alias), None)
            endpoint_env_name = endpoint_row.get("url_env") if endpoint_row else None
        read_rpc = getattr(first.rpc, "read_rpc", first.rpc)
        selected_endpoint = next((ep for ep in read_rpc.endpoints if ep.name == alias), None)
        if not endpoint_env_name or selected_endpoint is None:
            raise ContinuousStartError("pinned official adapter/clock RPC endpoint is not available")
        child_env = {"PATH": os.environ.get("PATH", ""), endpoint_env_name: selected_endpoint.url}
        stop_clock = threading.Event()
        clock_thread = threading.Thread(target=_clock_observer_worker, args=(first, stop_clock),
                                        name="liq-f09-clock-observer", daemon=True)
        stop_quote = threading.Event()
        quote_thread = threading.Thread(target=_quote_refresher_worker,
            args=(first.approval, stop_quote), name="liq-usd-quote-refresher", daemon=True)
        clock_thread.start()
        quote_thread.start()
        child = popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                      stderr=subprocess.DEVNULL, close_fds=True, env=child_env)
        deadline = time.monotonic() + max(240.0, ready_timeout_s)
        adapter_ready = False
        clock_ready = False
        quote_ready = False
        while time.monotonic() < deadline:
            if child.poll() is not None:
                raise ContinuousStartError("read-only adapter exited before its pinned heartbeat became fresh")
            adapter_ready = adapter_ready or _adapter_ready(policy)
            clock_ready = clock_ready or _fresh_clock_proof(first)
            quote_ready = quote_ready or _fresh_usd_quote(first.approval)
            if adapter_ready and clock_ready and quote_ready:
                break
            sleeper(0.25)
        else:
            raise ContinuousStartError("read-only adapter, fresh LEARNED clock proof and fresh USD reference must all be ready")
        result = runner.run()
        return {"status": result.get("status"), "reason": result.get("reason"),
                "pending": result.get("pending"), "confirmed_submissions": result.get("confirmed_submissions"),
                "unknown_send_outcomes": result.get("unknown_send_outcomes"),
                "skipped_receipts": result.get("skipped_receipts"), "unknown_receipts": result.get("unknown_receipts"),
                "broadcast_field_is_count_only": True, "adapter": "started_read_only_from_manifest_pins"}
    finally:
        runner.close()
        if "stop_clock" in locals():
            stop_clock.set()
        if "stop_quote" in locals():
            stop_quote.set()
        if "clock_thread" in locals():
            clock_thread.join(timeout=2)
        if "quote_thread" in locals():
            quote_thread.join(timeout=2)
        if child is not None and child.poll() is None:
            child.terminate()
            try:
                child.wait(timeout=5)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait(timeout=5)
