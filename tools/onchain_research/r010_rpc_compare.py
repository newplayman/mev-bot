#!/usr/bin/env python3
"""R010 HTTP RPC comparison primitives; no signing or transaction methods."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import argparse
from contextlib import contextmanager
import concurrent.futures
import json
import math
import os
import re
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Callable, Iterable


@dataclass
class MethodGate:
    """One lock and one schedule for every HTTP method sent to a provider."""
    interval: float
    clock: Callable[[], float] = time.monotonic
    sleeper: Callable[[float], None] = time.sleep
    _next: float = 0.0
    backoff_until: float = 0.0
    disabled: bool = False
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)
    sent_starts: list[float] = field(default_factory=list, repr=False)

    def defer(self, seconds: float) -> None:
        with self._lock:
            self.backoff_until = max(self.backoff_until, self.clock() + max(0.0, seconds))

    @contextmanager
    def request_slot(self, deadline: float, stopped: Callable[[], bool] = lambda: False):
        """Hold the endpoint gate through completion; next request starts ≥interval later."""
        self._lock.acquire()
        try:
            while True:
                if stopped() or self.disabled:
                    raise InterruptedError("stopped")
                now = self.clock()
                if now >= deadline:
                    raise TimeoutError("deadline")
                wait = max(self._next, self.backoff_until) - now
                if wait <= 0:
                    break
                self.sleeper(min(wait, deadline - now))
            start = self.clock()
            yield start
        finally:
            self._next = max(self._next, self.clock() + self.interval)
            self._lock.release()


def retry_after_seconds(value: str | None, now: datetime | None = None) -> float | None:
    if not value:
        return None
    try:
        return max(0.0, float(value.strip()))
    except ValueError:
        try:
            when = parsedate_to_datetime(value)
            if when.tzinfo is None:
                when = when.replace(tzinfo=timezone.utc)
            now = now or datetime.now(timezone.utc)
            return max(0.0, (when - now).total_seconds())
        except (TypeError, ValueError, OverflowError):
            return None


def disable_endpoint_group_for_status(gate: MethodGate, status: int) -> bool:
    """Disable same-endpoint aliases on client errors, except rate-limit backoff."""
    if 400 <= status < 500 and status != 429:
        gate.disabled = True
        return True
    return False


_SECRET_URL = re.compile(r"(?i)https?://[^\s/@:]+:[^\s/@]+@[^\s]+")
_TOKEN = re.compile(r"(?i)(api[-_]?key|token|secret|authorization)\s*[:=]\s*[^\s,;]+")


def safe_error_class(exc: BaseException) -> str:
    """Return an allowlisted class label; never serialize exception text/URL."""
    name = type(exc).__name__
    allowed = {"TimeoutError", "URLError", "HTTPError", "ConnectionError", "OSError", "JSONDecodeError", "ValueError"}
    return name if name in allowed else "RequestError"


def sanitize_text(text: str) -> str:
    text = _SECRET_URL.sub("[redacted-url]", text)
    return _TOKEN.sub(lambda m: m.group(1) + "=[redacted]", text)


def exact_block_matches(headers: dict[str, dict[int, str]]) -> dict[int, str]:
    """Only return heights for which every source reports the same hash."""
    if not headers:
        return {}
    common = set.intersection(*(set(v) for v in headers.values()))
    result: dict[int, str] = {}
    for height in sorted(common):
        hashes = {source[height].lower() for source in headers.values()}
        if len(hashes) == 1:
            result[height] = hashes.pop()
    return result


def valid_null_result(row: dict) -> bool:
    return bool(row.get("http_status") == 200 and row.get("valid_jsonrpc") and row.get("result_is_null"))


def valid_block_result(row: dict, expected_height: int) -> bool:
    if row.get("http_status") != 200 or not row.get("valid_jsonrpc"):
        return False
    block = row.get("result")
    if not isinstance(block, dict):
        return False
    try:
        height = int(block.get("number", ""), 16)
    except (TypeError, ValueError):
        return False
    return height == expected_height and bool(re.fullmatch(r"0x[0-9a-fA-F]{64}", block.get("hash", "")))


def valid_eth_call_result(row: dict) -> bool:
    return bool(row.get("http_status") == 200 and row.get("valid_jsonrpc")
                and row.get("error_class") is None
                and isinstance(row.get("result"), str)
                and re.fullmatch(r"0x[0-9a-fA-F]{64}", row["result"]))


def first_seen_intervals(events: Iterable[tuple[int, float, str | None]]) -> dict[int, tuple[float, float, str | None]]:
    """Map block height to [last-missing time, first-seen time] and observed hash."""
    result: dict[int, tuple[float, float, str | None]] = {}
    for height, stamp, block_hash in events:
        if height not in result:
            result[height] = (stamp, stamp, block_hash)
        else:
            prev = result[height]
            result[height] = (prev[0], stamp, block_hash or prev[2])
    return result


def percentile(values: Iterable[float], p: float) -> float | None:
    ordered = sorted(values)
    if not ordered:
        return None
    if len(ordered) == 1:
        return ordered[0]
    rank = (len(ordered) - 1) * p
    lo = math.floor(rank)
    hi = math.ceil(rank)
    return ordered[lo] + (ordered[hi] - ordered[lo]) * (rank - lo)


ORACLE = "0xCDE9599059f8Ae6D6B9F33A0aF7877827ec75F16"
SLOT_SECONDS = 1.05


def _selector() -> str:
    from keccak_topic import keccak256
    return "0x" + keccak256(b"price()").hex()[:8]


def load_endpoint(path: str, varname: str | None) -> str:
    """Source exactly one authorized file; return the selected value over a private pipe."""
    if varname:
        script = 'set +x; set -a; . "$1" >/dev/null 2>&1 || exit 20; set +x >/dev/null 2>&1; trap - DEBUG RETURN ERR EXIT; printf "%s\\0" "${!2-}"'
        args = ["bash", "-c", script, "r010-source", path, varname]
    else:
        script = ('set +x; set -a; . "$1" >/dev/null 2>&1 || exit 20; set +x >/dev/null 2>&1; trap - DEBUG RETURN ERR EXIT; matched=0; '
                  'for n in $(compgen -e); do case "$n" in *CHAINSTACK*HTTP*|*chainstack*http*|*RH*SHADOW*RPC*HTTP*|*rh*shadow*rpc*http*) '
                  'matched=1; printf "%s\\0%s\\0" "$n" "${!n}";; esac; done; [ "$matched" -eq 1 ] || exit 22')
        args = ["bash", "-c", script, "r010-source", path]
    args[4] = os.path.expanduser(path)
    proc = subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=15, check=False,
                          env={"PATH": os.environ.get("PATH", "/usr/bin:/bin"),
                               "HOME": os.path.expanduser("~"), "BASH_ENV": "/dev/null"})
    if proc.returncode != 0:
        raise RuntimeError(f"credential-source-failed-{proc.returncode}")
    if varname:
        values = [proc.stdout[:-1].decode("utf-8")] if proc.stdout.endswith(b"\0") else []
    else:
        chunks = proc.stdout.split(b"\0")
        pairs = list(zip(chunks[0::2], chunks[1::2]))
        values = []
        eligible_names = []
        for _, raw_value in pairs:
            try:
                candidate = raw_value.decode("utf-8")
                parsed = urllib.parse.urlsplit(candidate)
            except (UnicodeDecodeError, ValueError):
                continue
            host = (parsed.hostname or "").lower()
            trusted_suffixes = ("p2pify.com", "chainstack.com", "chainstacklabs.com")
            trusted_host = any(host == suffix or host.endswith("." + suffix)
                               for suffix in trusted_suffixes)
            if (parsed.scheme == "https" and parsed.netloc
                    and parsed.username is None and parsed.password is None
                    and trusted_host):
                values.append(candidate)
                eligible_names.append(_.decode("ascii", errors="ignore"))
        values = list(dict.fromkeys(values))
        if len(values) > 1:
            safe_names = ",".join(sorted(set(eligible_names)))
            raise RuntimeError(f"credential-source-ambiguous:{safe_names}")
    value = values[0] if values else ""
    if not value.startswith("https://"):
        raise RuntimeError("endpoint-scheme-invalid")
    return value


class Provider:
    def __init__(self, source_id: str, endpoint: str, gate: MethodGate, raw_path: str):
        self.source_id = source_id
        self.endpoint = endpoint
        self.gate = gate
        self.raw_path = raw_path
        self.lock = threading.Lock()
        self.request_id = 0
        self.request_counts: dict[str, int] = {}
        self.error_counts: dict[str, int] = {}
        self.request_starts: list[float] = []
        self.disabled = False
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        self.raw = open(raw_path, "a", encoding="utf-8", buffering=1)

    def close(self):
        self.raw.close()

    def rpc(self, method: str, params: list, deadline: float, stop: Callable[[], bool] = lambda: False):
        if self.disabled or self.gate.disabled:
            raise InterruptedError("source-disabled")
        if self.disabled:
            raise InterruptedError("source-disabled")
        with self.lock:
            self.request_id += 1
            req_id = self.request_id
        body = json.dumps({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params}, separators=(",", ":")).encode()
        request = urllib.request.Request(self.endpoint, body, {"content-type": "application/json", "user-agent": "r010-http-rpc-compare/1"})
        status, result, err_class, retry, valid_jsonrpc = 0, None, None, None, False
        started = ended = 0.0
        started_utc = ended_utc = ""
        with self.gate.request_slot(deadline, stop):
            started = time.monotonic()
            self.gate.sent_starts.append(started)
            started_utc = datetime.now(timezone.utc).isoformat()
            try:
                timeout = min(5.0, deadline - started)
                if timeout <= 0:
                    raise TimeoutError("deadline")
                with self.opener.open(request, timeout=timeout) as response:
                    status = int(response.status)
                    payload = json.loads(response.read())
                valid_jsonrpc = (isinstance(payload, dict) and payload.get("jsonrpc") == "2.0"
                                 and payload.get("id") == req_id and "result" in payload and "error" not in payload)
                result = payload.get("result") if valid_jsonrpc else None
                if isinstance(payload, dict) and payload.get("error"):
                    err_class = "RpcError"
                elif not valid_jsonrpc:
                    err_class = "InvalidJsonRpcResponse"
            except urllib.error.HTTPError as exc:
                status = int(exc.code)
                err_class = "HTTPError"
                retry = retry_after_seconds((exc.headers or {}).get("Retry-After")) if status == 429 else None
                if status == 429:
                    self.gate.backoff_until = max(self.gate.backoff_until,
                                                  time.monotonic() + (retry if retry is not None else 2.0))
                elif 400 <= status < 500:
                    self.disabled = True
                    disable_endpoint_group_for_status(self.gate, status)
            except Exception as exc:
                err_class = safe_error_class(exc)
            ended = time.monotonic()
            ended_utc = datetime.now(timezone.utc).isoformat()
        if ended > deadline:
            result = None
            valid_jsonrpc = False
            err_class = "DeadlineExceededAfterResponse"
        if status == 429:
            self.gate.defer(retry if retry is not None else 2.0)
        ended = time.monotonic()
        ended_utc = datetime.now(timezone.utc).isoformat()
        row = {"source_id": self.source_id, "method": method, "request_id": req_id,
               "http_status": status, "start_utc": started_utc, "end_utc": ended_utc,
               "start_mono": started, "end_mono": ended,
               "rtt_ms": round((ended - started) * 1000, 3), "error_class": err_class,
               "retry_after_s": retry, "valid_jsonrpc": bool(valid_jsonrpc),
               "result_is_null": bool(valid_jsonrpc and result is None),
               "params": params, "result": result}
        with self.lock:
            self.raw.write(json.dumps(row, separators=(",", ":")) + "\n")
            self.request_counts[method] = self.request_counts.get(method, 0) + 1
            self.request_starts.append(started)
            if err_class:
                self.error_counts[err_class] = self.error_counts.get(err_class, 0) + 1
        return row


def run(args) -> None:
    start_epoch_text = os.environ.pop("R010_TASK_START_EPOCH", None)
    if start_epoch_text is None:
        task_start_mono = time.monotonic()
        task_start_utc = datetime.now(timezone.utc).isoformat()
    else:
        task_start_epoch = float(start_epoch_text)
        wall_elapsed = max(0.0, time.time() - task_start_epoch)
        task_start_mono = time.monotonic() - wall_elapsed
        task_start_utc = datetime.fromtimestamp(task_start_epoch, timezone.utc).isoformat()
    home = os.path.abspath(os.path.expanduser("~"))
    allowed = {
        "main": os.path.join(home, "rh", "secrets.env"),
        "shadow": os.path.join(home, "rh", "rh_shadow_secrets.env"),
        "alchemy": os.path.join(home, "rh", "secrets", "rpc_bench.env"),
    }
    for label, requested in (("main", args.main_file), ("shadow", args.shadow_file), ("alchemy", args.alchemy_file)):
        expanded = os.path.abspath(os.path.expanduser(requested))
        if expanded != allowed[label] or os.path.realpath(expanded) != allowed[label]:
            raise RuntimeError("source-path-not-authorized")
    if not 5 < args.duration_seconds <= 1800:
        raise RuntimeError("duration-out-of-bounds")
    research_root = os.path.join(home, "ohio_research")
    raw_path = os.path.abspath(os.path.expanduser(args.raw_dir))
    task_root = os.path.dirname(raw_path)
    if (os.path.commonpath((research_root, task_root)) != research_root
            or os.path.dirname(task_root) != research_root
            or not os.path.basename(task_root).startswith("liq-r010-rpc-")
            or os.path.basename(raw_path) != "raw"):
        raise RuntimeError("raw-path-not-authorized")
    os.makedirs(raw_path, exist_ok=False)
    # All four values stay in memory only. Equal endpoint values share one gate.
    endpoints = {
        "official": "https://rpc.mainnet.chain.robinhood.com",
        "chainstack_main": load_endpoint(args.main_file, "CHAINSTACK_RH_HTTP"),
        "chainstack_shadow": load_endpoint(args.shadow_file, None),
        "alchemy": load_endpoint(args.alchemy_file, "ATS_ALCHEMY_RH_HTTP"),
    }
    gates: dict[str, MethodGate] = {}
    providers = {}
    for source_id, endpoint in endpoints.items():
        # Exact endpoint equality is checked only in memory; no endpoint or hash is emitted.
        gate = gates.setdefault(endpoint, MethodGate(SLOT_SECONDS))
        providers[source_id] = Provider(source_id, endpoint, gate, os.path.join(raw_path, source_id + ".jsonl"))
    started_utc = datetime.now(timezone.utc).isoformat()
    start_mono = time.monotonic()
    runtime_deadline = task_start_mono + args.duration_seconds
    deadline = runtime_deadline - 5.0
    print(json.dumps({"event": "START", "pid": os.getpid(), "started_utc": started_utc,
                      "duration_seconds": args.duration_seconds, "task_hard_deadline_utc":
                      datetime.fromtimestamp(time.time() + (runtime_deadline - time.monotonic()), timezone.utc).isoformat(),
                      "no_new_http_after_utc":
                      datetime.fromtimestamp(time.time() + (deadline - time.monotonic()), timezone.utc).isoformat(),
                      "source_ids": list(providers),
                      "slot_seconds": SLOT_SECONDS, "methods": ["eth_chainId", "eth_blockNumber", "eth_getBlockByNumber", "eth_call"]},
                     separators=(",", ":")), flush=True)
    events: dict[str, list] = {s: [] for s in providers}
    calls: dict[str, list[float]] = {s: [] for s in providers}
    call_results: dict[str, list[dict]] = {s: [] for s in providers}
    disabled: set[str] = set()
    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            def fanout(fn, *fargs, source_ids=None):
                selected = providers.keys() if source_ids is None else source_ids
                futs = {s: pool.submit(fn, s, providers[s], *fargs) for s in selected if s not in disabled}
                out = {}
                for s, fut in futs.items():
                    try:
                        out[s] = fut.result(timeout=max(0.1, deadline - time.monotonic()))
                    except Exception as exc:
                        out[s] = {"source_id": s, "error_class": safe_error_class(exc), "result": None}
                for source_id, provider in providers.items():
                    if provider.disabled or provider.gate.disabled:
                        provider.disabled = True
                        disabled.add(source_id)
                return out

            def chain_id(s, p):
                row = p.rpc("eth_chainId", [], deadline)
                try:
                    chain_id_value = int(row["result"], 16)
                except (TypeError, ValueError):
                    chain_id_value = -1
                if chain_id_value != 4663:
                    disabled.add(s)
                    p.disabled = True
                return row

            def head(s, p):
                row = p.rpc("eth_blockNumber", [], deadline)
                try:
                    row["height"] = int(row["result"], 16)
                except (TypeError, ValueError):
                    row["height"] = None
                return row

            chain_rows = fanout(chain_id)
            for s in chain_rows:
                if providers[s].disabled:
                    disabled.add(s)
            baseline = fanout(head)
            for s in baseline:
                if providers[s].disabled:
                    disabled.add(s)
            valid_heads = [r["height"] for r in baseline.values() if r.get("height") is not None and not r.get("error_class")]
            if len(valid_heads) < 2:
                raise RuntimeError("fewer-than-two-chain-valid-sources")
            target_index = 0
            last_target = 0
            while time.monotonic() < deadline and len(providers) - len(disabled) >= 2:
                target_index += 1
                # Re-read every active head so each target is future relative to the latest observed source.
                head_rows = fanout(head)
                for s in head_rows:
                    if providers[s].disabled:
                        disabled.add(s)
                heads = [r["height"] for r in head_rows.values() if r.get("height") is not None and not r.get("error_class")]
                active_sources = [s for s in providers if s not in disabled]
                if len(heads) < len(active_sources) or len(active_sources) < 2:
                    continue
                target = max(max(heads) + 3, last_target + 1)
                last_target = target
                tag = hex(target)
                params = [tag, False]

                def header(s, p):
                    return p.rpc("eth_getBlockByNumber", params, min(deadline, round_end))

                round_start = time.monotonic()
                observed = {s: None for s in active_sources}
                last_null: dict[str, float | None] = {s: None for s in observed}
                max_group_size = max(sum(1 for e in endpoints.values() if e == endpoint) for endpoint in set(endpoints.values()))
                round_end = min(deadline, round_start + max(5.0, 2 * max_group_size * SLOT_SECONDS + 1.0))
                while time.monotonic() < round_end and any(v is None and s not in disabled for s, v in observed.items()):
                    pending = [s for s, value in observed.items() if value is None and s not in disabled]
                    results = fanout(header, source_ids=pending)
                    for s, row in results.items():
                        if valid_block_result(row, target):
                            observed[s] = row
                        elif valid_null_result(row):
                            last_null[s] = row.get("end_mono")
                        if providers[s].disabled:
                            disabled.add(s)
                    # A source with a header is removed from this round's next fanout.
                    # Wait no more than the common request gate interval before retrying nulls.
                    if any(v is None for v in observed.values()) and time.monotonic() < round_end:
                        time.sleep(min(0.02, round_end - time.monotonic()))
                hashes = {v["result"].get("hash", "").lower() for v in observed.values() if v}
                active_now = [s for s in providers if s not in disabled]
                exact = len(active_now) >= 2 and all(observed.get(s) for s in active_now) and len(hashes) == 1
                if exact:
                    selector = _selector()
                    call_params = [{"to": ORACLE, "data": selector}, tag]
                    call_rows = fanout(lambda s, p, *x: p.rpc("eth_call", call_params, deadline), source_ids=active_now)
                    for s, row in call_rows.items():
                        if valid_eth_call_result(row):
                            calls[s].append(row["rtt_ms"])
                            call_results[s].append({"height": target, "result": row.get("result")})
                for s in providers:
                    row = observed.get(s)
                    block = row["result"] if row else None
                    events[s].append({"height": target, "hash": block.get("hash") if block else None,
                                      "seen_request_start_mono": row.get("start_mono") if row else None,
                                      "seen_response_end_mono": row.get("end_mono") if row else None,
                                      "last_null_response_mono": last_null[s],
                                      "round_start_mono": round_start, "active_source_ids": active_now,
                                      "exact_match": bool(exact)})
            end_utc = datetime.now(timezone.utc).isoformat()
    finally:
        for p in providers.values():
            p.close()
    summary = {"task_started_utc": task_start_utc, "started_utc": started_utc, "ended_utc": end_utc, "runner_pid": os.getpid(),
               "task_hard_deadline_utc": datetime.fromtimestamp(time.time() + (runtime_deadline - time.monotonic()), timezone.utc).isoformat(),
               "request_stop_deadline_utc": datetime.fromtimestamp(time.time() + (deadline - time.monotonic()), timezone.utc).isoformat(),
               "source_ids": list(providers),
               "methods": ["eth_chainId", "eth_blockNumber", "eth_getBlockByNumber", "eth_call"],
               "target": {"to": ORACLE, "data": _selector(), "call_rate": "one per exact common target"},
               "counts": {s: {"target_events": len(v), "missing_targets": sum(1 for e in v if e["hash"] is None),
                               "methods": providers[s].request_counts, "errors": providers[s].error_counts,
                               "min_method_start_gap_s": min((b - a for a, b in zip(providers[s].request_starts, providers[s].request_starts[1:])), default=None),
                               "total_requests_per_second": len(providers[s].request_starts) / max(0.001, min(time.monotonic(), deadline) - start_mono)} for s, v in events.items()},
               "endpoint_groups": [sorted(s for s, endpoint in endpoints.items() if endpoint == key) for key in gates],
               "actual_min_method_interval_s": {"all_sources": min((b - a for gate in gates.values() for a, b in zip(gate.sent_starts, gate.sent_starts[1:])), default=None)},
               "call_count": {s: len(v) for s, v in calls.items()},
               "call_rtt_ms": {s: {"n": len(v), **{f"p{n}": percentile(v, n / 100) for n in (50, 90, 99)}} for s, v in calls.items()},
               "exact_hash_matches": 0,
               "disabled_source_ids": sorted(disabled)}
    # Exact-match denominator is computed from the raw rows below without endpoint data.
    active_exact_heights = {event["height"] for rows in events.values() for event in rows if event["exact_match"]}
    full_four_source_heights = {event["height"] for rows in events.values() for event in rows
                                if event["exact_match"] and len(event["active_source_ids"]) == 4}
    summary["exact_hash_matches"] = len(active_exact_heights)
    by_source = {s: {e["height"]: e for e in rows} for s, rows in events.items()}
    common_heights = set.intersection(*(set(m) for m in by_source.values())) if by_source else set()
    deltas: dict[str, list[float]] = {s: [] for s in providers}
    for height in full_four_source_heights:
        rows = {s: by_source[s][height] for s in by_source}
        hashes = {r["hash"].lower() for r in rows.values() if r["hash"]}
        if len(hashes) == 1 and all(r["seen_response_end_mono"] is not None for r in rows.values()):
            earliest = min(r["seen_response_end_mono"] for r in rows.values())
            for source_id in deltas:
                deltas[source_id].append((rows[source_id]["seen_response_end_mono"] - earliest) * 1000)
    summary["active_cohort_exact_heights"] = len(active_exact_heights)
    summary["common_exact_heights"] = len(full_four_source_heights)
    summary["relative_first_seen_ms_from_fastest"] = {s: {"n": len(v), **{f"p{n}": percentile(v, n / 100) for n in (50, 90, 99)}} for s, v in deltas.items()}
    summary["missing_per_source"] = {s: sum(1 for e in rows if e["hash"] is None) for s, rows in events.items()}
    summary["first_seen_bounds"] = {s: {"bounded": sum(1 for e in rows if e["hash"] is not None and e["last_null_response_mono"] is not None),
                                       "left_bound_unknown": sum(1 for e in rows if e["hash"] is not None and e["last_null_response_mono"] is None)} for s, rows in events.items()}
    summary["hash_conflict_heights"] = sorted(h for h in common_heights if len({by_source[s][h]["hash"].lower() for s in by_source if by_source[s][h]["hash"]}) > 1)
    calls_by_target = {s: {r["height"]: r["result"] for r in rows} for s, rows in call_results.items()}
    common_call_targets = set.intersection(*(set(m) for m in calls_by_target.values())) if calls_by_target else set()
    summary["call_result_agreement"] = {"common_targets": len(common_call_targets),
                                         "matching": sum(1 for h in common_call_targets if len({calls_by_target[s][h] for s in calls_by_target}) == 1),
                                         "mismatch_targets": sorted(h for h in common_call_targets if len({calls_by_target[s][h] for s in calls_by_target}) != 1)}
    with open(os.path.join(raw_path, "summary.json"), "x", encoding="utf-8") as f:
        json.dump(summary, f, indent=2)
    print(json.dumps(summary, separators=(",", ":")))
    print(json.dumps({"event": "STOP", "pid": os.getpid(), "utc": end_utc}, separators=(",", ":")), flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--main-file", required=True)
    parser.add_argument("--shadow-file", required=True)
    parser.add_argument("--alchemy-file", required=True)
    parser.add_argument("--raw-dir", required=True)
    parser.add_argument("--duration-seconds", type=float, default=1800.0)
    args = parser.parse_args()
    run(args)


if __name__ == "__main__":
    main()
