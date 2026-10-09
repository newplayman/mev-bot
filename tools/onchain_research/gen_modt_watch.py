#!/usr/bin/env python3
"""Read-only MODT oracle watcher with globally paced public HTTPS RPC calls."""
from __future__ import annotations

import argparse
import hashlib
import fcntl
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from threading import Lock
from typing import Any
from urllib.parse import urlparse

DEFAULT_MANIFEST = Path(__file__).resolve().parents[2] / "configs/onchain_research/gen_modt_manifest.json"
DEFAULT_DATA = Path("/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/modt")
NOTIFIER = "/Volumes/My Passport/Local-Migrations/codex-t2/bin/t2-notify"
MULTICALL3 = "0xcA11bde05977b3631167028862bE2a173976CA11"
MULTICALL3_AGGREGATE_SELECTOR = "0x82ad56cb"  # aggregate3((address,bool,bytes)[])
MULTICALL3_RUNTIME_SHA256 = "2756d7c52baee85cacb504f6ee1df7aad6809ac8d94a4a111d76991f90d36d6e"
PACER_SECONDS = 2.1
ALERT_THRESHOLD_FRACTION = Decimal("0.70")

# Selectors are grounded in the independently checked Ethereum implementation ABI;
# per-instance request/response evidence is retained separately. Other implementations
# remain semantically UNKNOWN until their source is verified.
VIEWS = {
    "isChallenged": "0x9df4d0fe",
    "isPrimary": "0x3682152b",
    "isDeviant": "0xde1a6975",
    "primaryOracle": "0xbd8f238e",
    "primaryPrice": "0x362a07ae",
    "backupOracle": "0x836efd31",
    "backupPrice": "0xad891006",
    "getDeviation": "0x89ab3532",
    "deviationThreshold": "0xd94ad837",
    "challengeExpiresAt": "0xccc1b9cd",
    "challengeTimelockDuration": "0x498e8b6e",
    "healingExpiresAt": "0xf9e34447",
    "healingTimelockDuration": "0xd83ed440",
}
ALLOWED_METHODS = {"eth_chainId", "eth_getCode", "eth_call"}


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def append_jsonl(path: Path, item: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(item, sort_keys=True, separators=(",", ":"), ensure_ascii=False) + "\n")


class GlobalPacer:
    def __init__(self, interval: float = PACER_SECONDS, clock=time.monotonic, sleeper=time.sleep):
        self.interval, self.clock, self.sleeper = interval, clock, sleeper
        self.last: float | None = None
        self.lock = Lock()
        self.actual_gaps: list[float] = []

    def wait(self) -> None:
        with self.lock:
            now = self.clock()
            if self.last is not None:
                delay = self.interval - (now - self.last)
                if delay > 0:
                    self.sleeper(delay)
                now = self.clock()
                self.actual_gaps.append(now - self.last)
            self.last = now


class RpcClient:
    def __init__(self, endpoint: str, expected_chain: int, raw_path: Path,
                 pacer: GlobalPacer, opener=urllib.request.urlopen, retries: int = 2):
        parsed = urlparse(endpoint)
        if parsed.scheme != "https" or parsed.hostname not in {
            "ethereum-rpc.publicnode.com", "polygon-bor-rpc.publicnode.com",
            "base-rpc.publicnode.com", "arbitrum-one-rpc.publicnode.com",
            "robinhood-rpc.publicnode.com", "rpc.monad.xyz",
        }:
            raise ValueError("endpoint must be an approved free public HTTPS endpoint")
        self.endpoint, self.expected_chain, self.raw_path = endpoint, expected_chain, raw_path
        self.pacer, self.opener, self.retries = pacer, opener, retries
        self.counter = 0

    def request(self, method: str, params: list[Any]) -> Any:
        if method not in ALLOWED_METHODS:
            raise ValueError(f"RPC method is not read-only allowlisted: {method}")
        last_error: Exception | None = None
        for attempt in range(self.retries + 1):
            self.counter += 1
            body = {"jsonrpc": "2.0", "id": self.counter, "method": method, "params": params}
            self.pacer.wait()
            record: dict[str, Any] = {"ts_utc": utc_now(), "chain_id": self.expected_chain,
                                      "endpoint": self.endpoint, "request": body, "attempt": attempt + 1}
            try:
                req = urllib.request.Request(self.endpoint, data=json.dumps(body).encode(),
                                             headers={"Content-Type": "application/json", "User-Agent": "gen-modt-watch/1"})
                with self.opener(req, timeout=20) as response:
                    payload = json.loads(response.read())
                    record["response"] = payload
                    append_jsonl(self.raw_path, record)
                    if "error" in payload:
                        raise RuntimeError(f"RPC error: {payload['error']}")
                    return payload["result"]
            except urllib.error.HTTPError as exc:
                last_error = exc
                record["http_status"] = exc.code
                record["error"] = str(exc)
                append_jsonl(self.raw_path, record)
                if exc.code != 429 or attempt >= self.retries:
                    break
                retry_after = exc.headers.get("Retry-After") if exc.headers else None
                wait = min(30.0, max(PACER_SECONDS, float(retry_after) if retry_after else PACER_SECONDS * (2 ** attempt)))
                time.sleep(wait)
            except Exception as exc:
                last_error = exc
                if "response" not in record:
                    record["error"] = f"{type(exc).__name__}: {exc}"
                    append_jsonl(self.raw_path, record)
                if attempt >= self.retries or isinstance(exc, ValueError):
                    break
                time.sleep(PACER_SECONDS * (attempt + 1))
        raise RuntimeError(f"{method} failed after retries: {last_error}")

    def check_chain(self) -> int:
        actual = int(self.request("eth_chainId", []), 16)
        if actual != self.expected_chain:
            raise RuntimeError(f"endpoint chain mismatch: expected {self.expected_chain}, got {actual}")
        return actual

    def get_code(self, address: str) -> str:
        if address.lower() != MULTICALL3.lower():
            raise ValueError("eth_getCode address is not the fixed Multicall3 deployment")
        return self.request("eth_getCode", [address, "latest"])

    def call(self, address: str, selector: str) -> str:
        if selector not in VIEWS.values():
            raise ValueError(f"eth_call selector is not view allowlisted: {selector}")
        return self.request("eth_call", [{"to": address, "data": selector}, "latest"])

    def aggregate_views(self, address: str, selectors: list[str]) -> list[tuple[bool, str]]:
        if not selectors or any(selector not in VIEWS.values() for selector in selectors):
            raise ValueError("aggregate3 accepts only the fixed view selector allowlist")
        calldata = encode_aggregate3(address, selectors)
        result = self.request("eth_call", [{"to": MULTICALL3, "data": calldata}, "latest"])
        return decode_aggregate3(result, len(selectors))


def decode_word(raw: str) -> int:
    if not isinstance(raw, str) or not raw.startswith("0x") or len(raw) != 66:
        raise ValueError(f"expected one ABI word, got {raw!r}")
    return int(raw[2:], 16)


def _abi_word(value: int) -> str:
    return f"{value:064x}"


def encode_aggregate3(address: str, selectors: list[str]) -> str:
    """Encode fixed view calls for Multicall3 aggregate3; no JSON-RPC batch is used."""
    if len(address) != 42 or not address.startswith("0x") or any(s not in VIEWS.values() for s in selectors):
        raise ValueError("invalid oracle address or selector")
    tuples = []
    for selector in selectors:
        call_data = selector[2:].lower()
        padded = call_data.ljust(((len(call_data) + 63) // 64) * 64, "0")
        tuples.append(_abi_word(int(address[2:], 16)) + _abi_word(1) + _abi_word(96) +
                      _abi_word(len(call_data) // 2) + padded)
    offsets, cursor = [], len(selectors) * 32
    for item in tuples:
        offsets.append(_abi_word(cursor))
        cursor += len(item) // 2
    array = _abi_word(len(selectors)) + "".join(offsets) + "".join(tuples)
    return MULTICALL3_AGGREGATE_SELECTOR + _abi_word(32) + array


def decode_aggregate3(raw: str, expected: int) -> list[tuple[bool, str]]:
    if not isinstance(raw, str) or not raw.startswith("0x"):
        raise ValueError("invalid aggregate3 response")
    data = raw[2:]
    def at(offset: int) -> int:
        start = offset * 2
        if offset < 0 or start + 64 > len(data):
            raise ValueError("truncated aggregate3 response")
        return int(data[start:start + 64], 16)
    array = at(0)
    count = at(array)
    if count != expected:
        raise ValueError(f"aggregate3 result count {count} != {expected}")
    element_heads = array + 32
    results = []
    for i in range(count):
        item = element_heads + at(element_heads + i * 32)
        success = at(item) == 1
        payload_offset = at(item + 32)
        size = at(item + payload_offset)
        start = item + payload_offset + 32
        end = start + size
        if end * 2 > len(data):
            raise ValueError("truncated aggregate3 item bytes")
        results.append((success, "0x" + data[start * 2:end * 2]))
    return results


def decode_view(name: str, raw: str) -> Any:
    word = decode_word(raw)
    if name in {"isChallenged", "isPrimary", "isDeviant"}:
        if word not in (0, 1):
            raise ValueError(f"invalid ABI bool for {name}: {word}")
        return bool(word)
    if name in {"primaryOracle", "backupOracle"}:
        return "0x" + f"{word:040x}"
    return word


def deviation(primary: int, backup: int, denominator: str = "backup") -> Decimal | None:
    if backup == 0:
        if denominator == "average":
            return Decimal(0) if primary == 0 else None
        return Decimal(0) if primary == 0 else None
    if denominator == "average":
        base = (primary + backup) // 2
        return Decimal(abs(primary - backup)) / Decimal(base) if base else None
    if denominator != "backup":
        raise ValueError(f"unsupported deviation basis: {denominator}")
    return Decimal(abs(primary - backup)) / Decimal(backup)


def deviation_from_contract(raw_1e18: int) -> Decimal:
    return Decimal(raw_1e18) / Decimal(10**18)


def poll_oracle(oracle: dict[str, Any], rpc: RpcClient, use_multicall: bool = False) -> dict[str, Any]:
    values: dict[str, Any] = {}
    errors: dict[str, str] = {}
    if use_multicall:
        try:
            responses = rpc.aggregate_views(oracle["address"], list(VIEWS.values()))
            for (name, _), (success, response) in zip(VIEWS.items(), responses):
                if not success:
                    errors[name] = "aggregate3 inner view call failed"
                    continue
                try:
                    values[name] = decode_view(name, response)
                except Exception as exc:
                    errors[name] = f"{type(exc).__name__}: {exc}"
        except Exception as exc:
            errors["aggregate3"] = f"{type(exc).__name__}: {exc}"
    else:
        for name, selector in VIEWS.items():
            try:
                values[name] = decode_view(name, rpc.call(oracle["address"], selector))
            except Exception as exc:
                errors[name] = f"{type(exc).__name__}: {exc}"
    p, b = values.get("primaryPrice"), values.get("backupPrice")
    deviation_raw = values.get("getDeviation")
    dev = deviation_from_contract(deviation_raw) if isinstance(deviation_raw, int) else None
    complete = all(k in values for k in ("isChallenged", "isPrimary", "isDeviant", "primaryPrice", "backupPrice", "getDeviation"))
    return {"chain_id": oracle["chain_id"], "chain": oracle["chain"], "address": oracle["address"],
            "markets": oracle["markets"], "borrow_usd": oracle["borrow_usd"],
            "snapshot_utc": oracle.get("snapshot_utc"), "sample_utc": utc_now(),
            "values": values, "deviation": str(dev) if dev is not None else None,
            "deviation_raw_1e18": deviation_raw, "deviation_source": "getDeviation()" if deviation_raw is not None else "UNKNOWN",
            "deviation_formula": oracle.get("deviation_formula", "UNKNOWN"),
            "source_status": oracle.get("source_status", "UNKNOWN"),
            "classification": oracle.get("classification", "MODT source verified"),
            "complete": complete, "errors": errors}


def evaluate_alert(sample: dict[str, Any], prior: dict[str, Any] | None) -> list[str]:
    values = sample["values"]
    reasons: list[str] = []
    if values.get("isChallenged") is True and (prior is None or prior.get("is_challenged") is not True):
        reasons.append("challenge_initial_or_state_change")
    if prior is not None and "isChallenged" in values and values["isChallenged"] != prior.get("is_challenged"):
        if "challenge_initial_or_state_change" not in reasons:
            reasons.append("challenge_state_change")
    if prior is not None and "isPrimary" in values and values["isPrimary"] != prior.get("is_primary"):
        reasons.append("primary_state_change")
    dev = sample.get("deviation")
    threshold_raw = values.get("deviationThreshold")
    if dev is not None and isinstance(threshold_raw, int):
        threshold = Decimal(threshold_raw) / Decimal(10**18)
        if Decimal(dev) >= threshold * ALERT_THRESHOLD_FRACTION:
            reasons.append("deviation_at_or_above_70pct_of_onchain_threshold")
    return reasons


def notify(message: str, runner=subprocess.run) -> tuple[bool, str | None]:
    try:
        result = runner([NOTIFIER, message], check=False, capture_output=True, text=True, timeout=20)
        if result.returncode:
            return False, (result.stderr or result.stdout or f"exit {result.returncode}").strip()
        return True, None
    except Exception as exc:
        return False, f"{type(exc).__name__}: {exc}"


def run_cycle(manifest: dict[str, Any], data_dir: Path, pacer: GlobalPacer,
              client_factory=RpcClient, notifier=notify, interval_s: int = 300,
              use_multicall: bool = False) -> dict[str, Any]:
    cycle_monotonic_start = time.monotonic()
    data_dir.mkdir(parents=True, exist_ok=True)
    state_path, sample_path, alert_path = data_dir / "state.json", data_dir / "samples.jsonl", data_dir / "alerts.jsonl"
    prior_state = json.loads(state_path.read_text()) if state_path.exists() else {}
    heartbeat_path = data_dir / "heartbeat.json"
    # heartbeat.json is replaced at cycle end; a prior run's file stays visible while this cycle runs.
    heartbeat = {"cycle_start_utc": utc_now(), "cycle_end_utc": None, "last_success_utc": prior_state.get("last_success_utc"), "errors": [], "next_poll_utc": None}
    append_jsonl(data_dir / "watch.log.jsonl", {"event": "cycle_start", "ts_utc": heartbeat["cycle_start_utc"]})
    chains: dict[int, RpcClient] = {}
    chain_errors: dict[int, str] = {}
    multicall_ready: dict[int, bool] = {}
    for entry in manifest["chains"]:
        cid = int(entry["chain_id"])
        try:
            client = client_factory(entry["endpoint"], cid, data_dir / "raw_rpc.jsonl", pacer)
            client.check_chain()
            chains[cid] = client
            if use_multicall:
                code = client.get_code(MULTICALL3)
                code_hash = hashlib.sha256(bytes.fromhex(code[2:])).hexdigest() if isinstance(code, str) and code.startswith("0x") else ""
                multicall_ready[cid] = code_hash == MULTICALL3_RUNTIME_SHA256
                if not multicall_ready[cid]:
                    heartbeat["errors"].append({"chain_id": cid,
                        "error": f"Multicall3 runtime mismatch: sha256={code_hash or 'NO_CODE'}"})
        except Exception as exc:
            chain_errors[cid] = f"{type(exc).__name__}: {exc}"
            heartbeat["errors"].append({"chain_id": cid, "error": chain_errors[cid]})
    fallback_ready: dict[int, bool] = {}
    if use_multicall:
        completed_calls = len(pacer.actual_gaps) + (1 if pacer.last is not None else 0)
        future_calls = sum(1 if multicall_ready.get(int(o["chain_id"]), False) else len(VIEWS)
                           for o in manifest["oracles"] if int(o["chain_id"]) in chains)
        fallback_budget_ok = (completed_calls + future_calls) * PACER_SECONDS <= interval_s
        for cid in chains:
            if not multicall_ready.get(cid, False):
                fallback_ready[cid] = fallback_budget_ok
                if not fallback_budget_ok:
                    heartbeat["errors"].append({"chain_id": cid,
                        "error": "Multicall3 unavailable and paced direct fallback exceeds interval budget"})
    new_state = dict(prior_state)
    samples: list[dict[str, Any]] = []
    alerts_n = 0
    for oracle in manifest["oracles"]:
        cid = int(oracle["chain_id"])
        if cid not in chains:
            sample = {"chain_id": cid, "chain": oracle["chain"], "address": oracle["address"],
                      "markets": oracle["markets"], "borrow_usd": oracle["borrow_usd"],
                      "snapshot_utc": oracle.get("snapshot_utc"), "sample_utc": utc_now(),
                      "values": {}, "deviation": None, "complete": False,
                      "errors": {"endpoint": chain_errors.get(cid, "not configured")}}
        elif use_multicall and not multicall_ready.get(cid, False) and not fallback_ready.get(cid, False):
            sample = {"chain_id": cid, "chain": oracle["chain"], "address": oracle["address"],
                      "markets": oracle["markets"], "borrow_usd": oracle["borrow_usd"],
                      "snapshot_utc": oracle.get("snapshot_utc"), "sample_utc": utc_now(),
                      "values": {}, "deviation": None, "complete": False,
                      "errors": {"multicall3": "not deployed/verified; direct fallback would exceed 300s cadence"}}
        else:
            sample = poll_oracle(oracle, chains[cid], use_multicall=use_multicall and multicall_ready.get(cid, False))
        key = f"{cid}:{oracle['address'].lower()}"
        baseline = new_state.get(key)
        reasons = evaluate_alert(sample, baseline)
        sample["alert_reasons"] = reasons
        append_jsonl(sample_path, sample)
        samples.append(sample)
        if sample["errors"]:
            heartbeat["errors"].append({"chain_id": cid, "address": oracle["address"],
                                        "errors": sample["errors"]})
        if reasons:
            alert = {"ts_utc": sample["sample_utc"], "chain_id": cid, "chain": oracle["chain"],
                     "address": oracle["address"], "deviation": sample["deviation"],
                     "source_status": sample["source_status"],
                     "deviation_raw_1e18": sample["deviation_raw_1e18"],
                     "deviation_formula": sample["deviation_formula"],
                     "deviation_threshold_1e18": sample["values"].get("deviationThreshold"),
                     "is_deviant": sample["values"].get("isDeviant"), "reasons": reasons}
            append_jsonl(alert_path, alert)
            threshold_raw = sample["values"].get("deviationThreshold")
            threshold = str(Decimal(threshold_raw) / Decimal(10**18)) if isinstance(threshold_raw, int) else "UNKNOWN"
            deviant = sample["values"].get("isDeviant", "UNKNOWN")
            msg = f"[ALERT] MODT chain={cid} oracle={oracle['address']} reasons={','.join(reasons)} deviation={sample['deviation']} alertFloor=0.70x_threshold threshold={threshold} isDeviant={deviant} sourceStatus={sample['source_status']} [ESCALATE]"
            delivered, delivery_error = notifier(msg)
            append_jsonl(data_dir / "notifications.jsonl", {"ts_utc": utc_now(), "message": msg,
                         "delivered": delivered, "error": delivery_error})
            alerts_n += 1
        # Update only fields that this sample actually returned; failed views never erase a baseline.
        if "isChallenged" in sample["values"] or "isPrimary" in sample["values"]:
            baseline = dict(baseline or {})
            if "isChallenged" in sample["values"]:
                baseline["is_challenged"] = sample["values"]["isChallenged"]
            if "isPrimary" in sample["values"]:
                baseline["is_primary"] = sample["values"]["isPrimary"]
            baseline["updated_utc"] = sample["sample_utc"]
            new_state[key] = baseline
    if any(s["complete"] for s in samples):
        new_state["last_success_utc"] = utc_now()
    state_path.write_text(json.dumps(new_state, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    heartbeat["cycle_end_utc"] = utc_now()
    heartbeat["cycle_elapsed_s"] = round(time.monotonic() - cycle_monotonic_start, 3)
    cycle_start_utc = datetime.fromisoformat(heartbeat["cycle_start_utc"].replace("Z", "+00:00"))
    cycle_end_utc = datetime.fromisoformat(heartbeat["cycle_end_utc"].replace("Z", "+00:00"))
    scheduled_next_poll = cycle_start_utc + timedelta(seconds=interval_s)
    if scheduled_next_poll <= cycle_end_utc:
        heartbeat["next_poll_utc"] = heartbeat["cycle_end_utc"]
        heartbeat["next_poll_mode"] = "immediate_cycle_overrun"
    else:
        heartbeat["next_poll_utc"] = scheduled_next_poll.isoformat(timespec="milliseconds").replace("+00:00", "Z")
        heartbeat["next_poll_mode"] = "cycle_start_plus_interval"
    heartbeat["last_success_utc"] = new_state.get("last_success_utc")
    heartbeat["coverage"] = {"oracles": len(samples), "complete": sum(1 for s in samples if s["complete"]),
                              "errors": sum(len(s["errors"]) for s in samples), "alerts": alerts_n,
                              "rpc_calls": len(pacer.actual_gaps) + (1 if pacer.last is not None else 0),
                              "min_rpc_gap_s": min(pacer.actual_gaps) if pacer.actual_gaps else None}
    heartbeat["multicall3_code_verified"] = {str(cid): ready for cid, ready in multicall_ready.items()}
    heartbeat["direct_fallback_chains"] = sorted(cid for cid, ready in fallback_ready.items() if ready)
    with heartbeat_path.open("w", encoding="utf-8") as f:
        json.dump(heartbeat, f, sort_keys=True, indent=2)
        f.write("\n")
    append_jsonl(data_dir / "watch.log.jsonl", {"event": "cycle_end", "ts_utc": heartbeat["cycle_end_utc"],
                 "coverage": heartbeat["coverage"]})
    return {"heartbeat": heartbeat, "samples": samples, "alerts": alerts_n}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    parser.add_argument("--data-dir", type=Path, default=DEFAULT_DATA)
    parser.add_argument("--interval", type=int, default=300)
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--multicall", action="store_true", help="use verified Multicall3 aggregate3 even for --once")
    args = parser.parse_args(argv)
    if args.interval < 300:
        parser.error("interval must be at least 300 seconds")
    args.data_dir.mkdir(parents=True, exist_ok=True)
    lock_file = (args.data_dir / "watch.lock").open("a+")
    try:
        fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        print("watcher already running (OS lock held)", file=sys.stderr)
        return 2
    (args.data_dir / "watch.pid").write_text(f"{os.getpid()}\n", encoding="ascii")
    manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
    try:
        while True:
            cycle_start = time.monotonic()
            result = run_cycle(manifest, args.data_dir, GlobalPacer(), interval_s=args.interval,
                               use_multicall=(not args.once or args.multicall))
            print(json.dumps({"cycle_end_utc": result["heartbeat"]["cycle_end_utc"],
                              "coverage": result["heartbeat"]["coverage"]}, sort_keys=True), flush=True)
            if args.once:
                break
            elapsed = time.monotonic() - cycle_start
            time.sleep(max(0, args.interval - elapsed))
        return 0
    finally:
        fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)
        lock_file.close()


if __name__ == "__main__":
    raise SystemExit(main())
