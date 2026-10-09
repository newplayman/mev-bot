#!/usr/bin/env python3
"""Checkpointed seven-day ERC20 Transfer scan for G-002b candidate assets.

The scope is explicitly the known RH USDG/USDC/WETH and Morpho-event collateral
contracts, not a census of every token or native/internal ETH movement.
All RPC requests use the merged read-only RH pool and its shared SQLite pacer.
"""
from __future__ import annotations
import argparse
import datetime as dt
import fcntl
import gzip
import io
import json
import os
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, Iterable, List, Tuple

REPO = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3")
POOL_MODULE_DIR = REPO / "tools/onchain_research"
EVENTS_PATH = Path("/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g002/last7d_morpho_liq_events.json")
POOL_CONFIG = POOL_MODULE_DIR / "rh_rpc_pool.json"
POOL_DB = Path("/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/rpc_pool/pacing.db")
TRANSFER_TOPIC = "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef"
ZERO = "0x" + "0" * 40
MAX_SAFE_POCKET_LOGS = 32767
MAX_SAFE_OFFICIAL_LOGS = 9000
MAX_SAFE_DRPC_LOGS = 2000
BASE_SPAN = 2000
MAX_BASE_SPAN = 5000
MIN_SPLIT_SPAN = 64
DRPC_LEAF_SPAN = 100
MAX_DRPC_WORKERS = 4
RPC_CAPTURE = threading.local()
_URL_OPEN = None

sys.path.insert(0, str(POOL_MODULE_DIR))
import gen_rh_rpc_pool as poolmod  # noqa: E402

# eth_getBlockByNumber is a safe, read-only JSON-RPC method required to find an
# exact timestamp boundary. Extend this process-local allowlist only; no pool
# source/config is modified.
poolmod.ALLOWED_METHODS = frozenset(set(poolmod.ALLOWED_METHODS) | {"eth_getBlockByNumber"})


def utc_now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _as_int(value: Any) -> int:
    return int(value, 16) if isinstance(value, str) and value.startswith("0x") else int(value)


def _topic_address(topic: str) -> str:
    if not isinstance(topic, str) or len(topic) != 66 or not topic.startswith("0x"):
        raise ValueError("malformed indexed address")
    if not all(ch in "0123456789abcdefABCDEF" for ch in topic[2:]):
        raise ValueError("non-hex indexed address")
    if topic[2:26].lower() != "0" * 24:
        raise ValueError("non-zero high padding in indexed address")
    return "0x" + topic[-40:].lower()


def build_transfer_filter(lo: int, hi: int, tokens: List[str] | None) -> Dict[str, Any]:
    filt: Dict[str, Any] = {"fromBlock": hex(lo), "toBlock": hex(hi), "topics": [TRANSFER_TOPIC]}
    if tokens is not None:
        filt["address"] = tokens
    return filt


def is_standard_erc20_transfer(log: Dict[str, Any]) -> bool:
    topics = log.get("topics", [])
    if log.get("removed") is True or len(topics) != 3 or str(topics[0]).lower() != TRANSFER_TOPIC:
        return False
    try:
        _topic_address(topics[1]); _topic_address(topics[2])
    except (TypeError, ValueError):
        return False
    address, data = log.get("address"), log.get("data")
    return (isinstance(address, str) and len(address) == 42 and address.startswith("0x")
            and all(ch in "0123456789abcdefABCDEF" for ch in address[2:])
            and isinstance(data, str) and len(data) == 66 and data.startswith("0x")
            and all(ch in "0123456789abcdefABCDEF" for ch in data[2:]))


def log_response_disposition(alias: str, log_count: int, span_blocks: int) -> str:
    """Classify endpoint-threshold responses without treating a guard hit as coverage."""
    cap = {"rh_official": MAX_SAFE_OFFICIAL_LOGS,
           "rh_drpc": MAX_SAFE_DRPC_LOGS}.get(alias, MAX_SAFE_POCKET_LOGS)
    if log_count < cap:
        return "accept"
    return "split" if span_blocks > MIN_SPLIT_SPAN else "uncovered_at_limit"


def partition_ranges(lo: int, hi: int, max_span: int) -> List[Tuple[int, int]]:
    if lo > hi or max_span < 1:
        raise ValueError("invalid block range partition")
    return [(start, min(hi, start + max_span - 1))
            for start in range(lo, hi + 1, max_span)]


def coverage_metrics(intervals: Iterable[Tuple[int, int]], start: int, end: int) -> Dict[str, Any]:
    merged: List[List[int]] = []
    for a, b in sorted(intervals):
        if not merged or a > merged[-1][1] + 1:
            merged.append([a, b])
        else:
            merged[-1][1] = max(merged[-1][1], b)
    covered = sum(max(0, min(b, end) - max(a, start) + 1)
                  for a, b in merged if b >= start and a <= end)
    cursor = start
    prefix = 0
    for a, b in merged:
        if b < cursor:
            continue
        if a > cursor:
            break
        prefix = min(b, end) - start + 1
        cursor = max(cursor, b + 1)
        if cursor > end:
            break
    gaps = []
    cursor = start
    for a, b in merged:
        if b < start or a > end:
            continue
        if a > cursor:
            gaps.append([cursor, min(a - 1, end)])
        cursor = max(cursor, b + 1)
    if cursor <= end:
        gaps.append([cursor, end])
    return {"covered_blocks": min(covered, end - start + 1),
            "contiguous_prefix_blocks": max(0, prefix), "gap_ranges": gaps}


def aggregate_transfer_logs(log_sets: Iterable[List[Dict[str, Any]]]) -> Dict[str, Dict[str, int]]:
    """Return deduplicated ERC20 balance deltas per token/address in raw units."""
    deltas: Dict[str, Dict[str, int]] = {}
    seen = set()
    for logs in log_sets:
        for log in logs:
            topics = log.get("topics", [])
            if not topics or str(topics[0]).lower() != TRANSFER_TOPIC:
                continue
            if len(topics) != 3 or log.get("removed") is True:
                continue
            if not is_standard_erc20_transfer(log):
                raise ValueError("malformed standard ERC20 Transfer log")
            token = str(log.get("address", "")).lower()
            src, dst = _topic_address(topics[1]), _topic_address(topics[2])
            block = str(log.get("blockHash", log.get("blockNumber", ""))).lower()
            log_index = str(log.get("logIndex", "")).lower()
            key = (block, log_index, token)
            if key in seen:
                continue
            seen.add(key)
            amount = _as_int(log.get("data"))
            token_deltas = deltas.setdefault(token, {})
            if src != ZERO:
                token_deltas[src] = token_deltas.get(src, 0) - amount
            if dst != ZERO:
                token_deltas[dst] = token_deltas.get(dst, 0) + amount
    return deltas


def _make_client(alias: str, pacing_db: Path, wait_for_cooldown: bool = True):
    cfg = json.loads(POOL_CONFIG.read_text())
    cfg["endpoints"] = [ep for ep in cfg["endpoints"] if ep.get("alias") == alias]
    if len(cfg["endpoints"]) != 1:
        raise RuntimeError(f"expected one configured endpoint: {alias}")
    return poolmod.RhRpcPool(config_dict=cfg, pacing_db=str(pacing_db), wait_for_cooldown=wait_for_cooldown, max_cooldown_wait_s=30.0)


def _raw_file(directory: Path, alias: str, method: str, params: List[Any], request_utc: str, response: Any) -> str:
    directory.mkdir(parents=True, exist_ok=True)
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    path = directory / f"{stamp}_{alias}_{method}.json.gz"
    payload = {"request_utc": request_utc, "response_utc": utc_now(), "endpoint_alias": alias,
               "method": method, "params": params, "response": response}
    with gzip.open(path, "wt", encoding="utf-8", compresslevel=1) as stream:
        json.dump(payload, stream, separators=(",", ":"))
    return str(path)


def _install_error_capture() -> None:
    """Preserve raw HTTP/RPC error bodies that the shared client sanitizes."""
    global _URL_OPEN
    if _URL_OPEN is not None:
        return
    _URL_OPEN = urllib.request.urlopen

    def capture_body(body: bytes, status: Any, attempt: Dict[str, Any]) -> None:
        context = getattr(RPC_CAPTURE, "context", None)
        if not context:
            return
        stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        path = Path(context["directory"]) / f"{stamp}_{context['alias']}_error.json.gz"
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = {"request_utc": context["request_utc"], "response_utc": utc_now(),
                   "endpoint_alias": context["alias"], "method": context["method"],
                   "params": context["params"], "http_status": status,
                   "raw_response_body_utf8": body.decode("utf-8", errors="replace")}
        with gzip.open(path, "wt", encoding="utf-8", compresslevel=1) as stream:
            json.dump(payload, stream, separators=(",", ":"))
        context["error_raw_path"] = str(path)
        attempt.update({"response_utc": utc_now(), "status": status, "raw_error_path": str(path)})

    class ResponseProxy:
        def __init__(self, response, context, attempt):
            self.response, self.context, self.attempt = response, context, attempt
        def __enter__(self):
            return self
        def __exit__(self, *args):
            return self.response.__exit__(*args)
        def read(self, *args, **kwargs):
            body = self.response.read(*args, **kwargs)
            self.attempt.update({"response_utc": utc_now(), "status": getattr(self.response, "status", None)})
            try:
                parsed = json.loads(body.decode("utf-8"))
                if isinstance(parsed, dict) and parsed.get("error"):
                    capture_body(body, getattr(self.response, "status", None), self.attempt)
            except Exception:
                pass
            return body
        def __getattr__(self, name):
            return getattr(self.response, name)

    def wrapped(req, *args, **kwargs):
        context = getattr(RPC_CAPTURE, "context", None)
        attempt = {"request_utc": utc_now(), "alias": context.get("alias") if context else None,
                   "method": context.get("method") if context else None}
        if context is not None:
            context.setdefault("http_attempts", []).append(attempt)
        try:
            response = _URL_OPEN(req, *args, **kwargs)
            return ResponseProxy(response, context, attempt)
        except urllib.error.HTTPError as exc:
            body = exc.read()
            capture_body(body, exc.code, attempt)
            cloned = urllib.error.HTTPError(exc.url, exc.code, exc.msg, exc.headers, io.BytesIO(body))
            raise cloned
    urllib.request.urlopen = wrapped


class RunLock:
    """Prevent two collector instances from writing the same run directory."""
    def __init__(self, run_dir: Path):
        self.file = (run_dir / "collector.lock").open("a+")
        try:
            fcntl.flock(self.file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            self.file.close()
            raise RuntimeError(f"collector already holds lock: {run_dir}")
    def close(self):
        fcntl.flock(self.file.fileno(), fcntl.LOCK_UN)
        self.file.close()
    def __enter__(self):
        return self
    def __exit__(self, *args):
        self.close()


class ScanIncompleteError(RuntimeError):
    """Raised by strict scans after preserving an explicit partial summary."""
    def __init__(self, summary: Dict[str, Any]):
        self.summary = summary
        reasons = summary.get("incomplete_reasons", [])
        super().__init__("scan not ready: " + "; ".join(reasons or ["full-window coverage gate failed"]))


def _metadata_rpc(client, raw_dir: Path, method: str, params: List[Any]) -> Dict[str, Any]:
    alias = client.endpoints[0]["alias"]
    sent = utc_now()
    _install_error_capture()
    RPC_CAPTURE.context = {"directory": str(raw_dir), "alias": alias, "method": method,
                           "params": params, "request_utc": sent}
    try:
        result = client.request(method, params)
    finally:
        context = RPC_CAPTURE.context
        RPC_CAPTURE.context = None
    _raw_file(raw_dir, alias, method, params, sent, result)
    return result


def _find_window(client, raw_dir: Path) -> Dict[str, Any]:
    chain = _metadata_rpc(client, raw_dir, "eth_chainId", [])
    if _as_int(chain["result"]) != 4663:
        raise RuntimeError("RPC endpoint chainId mismatch")
    head_result = _metadata_rpc(client, raw_dir, "eth_blockNumber", [])
    head = _as_int(head_result["result"])
    head_block = _metadata_rpc(client, raw_dir, "eth_getBlockByNumber", [hex(head), False])["result"]
    head_ts = _as_int(head_block["timestamp"])
    cutoff = head_ts - 7 * 86400
    lo, hi = 0, head
    while lo < hi:
        mid = (lo + hi) // 2
        block = _metadata_rpc(client, raw_dir, "eth_getBlockByNumber", [hex(mid), False])["result"]
        if _as_int(block["timestamp"]) < cutoff:
            lo = mid + 1
        else:
            hi = mid
    first_block = _metadata_rpc(client, raw_dir, "eth_getBlockByNumber", [hex(lo), False])["result"]
    return {"chain_id": 4663, "head_block": head, "head_timestamp": head_ts,
            "head_utc": dt.datetime.fromtimestamp(head_ts, dt.timezone.utc).isoformat().replace("+00:00", "Z"),
            "cutoff_timestamp": cutoff,
            "cutoff_utc": dt.datetime.fromtimestamp(cutoff, dt.timezone.utc).isoformat().replace("+00:00", "Z"),
            "start_block": lo, "start_timestamp": _as_int(first_block["timestamp"]),
            "start_utc": dt.datetime.fromtimestamp(_as_int(first_block["timestamp"]), dt.timezone.utc).isoformat().replace("+00:00", "Z"),
            "block_span": head - lo}


def candidate_tokens() -> List[str]:
    events = json.loads(EVENTS_PATH.read_text())
    tokens = {e["market"]["loanAsset"]["address"].lower() for e in events}
    tokens.update(e["market"]["collateralAsset"]["address"].lower() for e in events)
    tokens.update({"0x5fc5360d0400a0fd4f2af552add042d716f1d168",  # USDG
                  "0x2c03d64e101735a703bc7d7f7fa083ee91e5d326",  # canonical bridged USDC
                  "0x0bd7d308f8e1639fab988df18a8011f41eacad73"})  # WETH
    return sorted(tokens)


def load_frozen_inputs(run_dir: Path, current_tokens: List[str]) -> Tuple[Dict[str, Any], List[str]]:
    """Load the exact original window/scope for checkpoint continuation."""
    window_path, tokens_path = run_dir / "window.json", run_dir / "tokens.json"
    if not window_path.exists() or not tokens_path.exists():
        raise RuntimeError("resume requires frozen window.json and tokens.json")
    window = json.loads(window_path.read_text())
    saved = json.loads(tokens_path.read_text())
    tokens = list(saved.get("addresses", []))
    if tokens != current_tokens:
        raise RuntimeError("resume token scope differs from frozen inventory")
    return window, tokens


def _covered(intervals: List[Tuple[int, int]], lo: int, hi: int) -> bool:
    cursor = lo
    for a, b in sorted(intervals):
        if b < cursor:
            continue
        if a > cursor:
            return False
        cursor = max(cursor, b + 1)
        if cursor > hi:
            return True
    return cursor > hi


class CheckpointScan:
    def __init__(self, run_dir: Path, window: Dict[str, Any], tokens: List[str] | None, resume: bool = False,
                 base_span: int = BASE_SPAN, include_drpc: bool = False, drpc_workers: int = 1,
                 require_full_coverage: bool = False):
        self.run_dir, self.window, self.tokens = run_dir, window, tokens
        if not MIN_SPLIT_SPAN <= base_span <= MAX_BASE_SPAN:
            raise ValueError(f"base span must be between {MIN_SPLIT_SPAN} and {MAX_BASE_SPAN}")
        self.base_span = base_span
        self.include_drpc = include_drpc
        if not 1 <= drpc_workers <= MAX_DRPC_WORKERS:
            raise ValueError(f"dRPC worker count must be between 1 and {MAX_DRPC_WORKERS}")
        if not include_drpc and drpc_workers != 1:
            raise ValueError("dRPC worker count greater than one requires include_drpc")
        self.drpc_workers = drpc_workers if include_drpc else 0
        self.require_full_coverage = require_full_coverage
        self.raw_dir = run_dir / "raw"
        self.manifest_path = run_dir / "manifest.jsonl"
        self.lock = threading.Lock()
        self.counts = {"range_attempts": 0, "rpc_http_attempts": 0, "successes": 0, "failures": 0, "logs": 0, "completed_base": 0}
        self.covered: List[Tuple[int, int]] = []
        if resume and self.manifest_path.exists():
            for line in self.manifest_path.read_text().splitlines():
                try:
                    record = json.loads(line)
                    if record.get("leaf_success"):
                        self.covered.append((int(record["from_block"]), int(record["to_block"])))
                except Exception:
                    continue
        aliases = ("rh_pocket", "rh_official", "rh_drpc") if include_drpc else ("rh_pocket", "rh_official")
        self.clients = {a: _make_client(a, POOL_DB) for a in aliases}
        self.started = time.monotonic()

    def _append(self, record: Dict[str, Any]) -> None:
        with self.lock:
            with self.manifest_path.open("a", encoding="utf-8") as stream:
                stream.write(json.dumps(record, separators=(",", ":")) + "\n")

    def fetch(self, preferred: str, lo: int, hi: int) -> None:
        filt = build_transfer_filter(lo, hi, self.tokens)
        params = [filt]
        record_base = {"from_block": lo, "to_block": hi, "span_blocks": hi - lo + 1,
                       "request_utc": utc_now(), "worker_thread": threading.current_thread().name}
        response, used, err = None, None, None
        attempts = []
        fallback = "rh_official" if preferred in ("rh_pocket", "rh_drpc") else "rh_pocket"
        for alias in (preferred, fallback):
            client = self.clients[alias]
            sent = utc_now()
            _install_error_capture()
            RPC_CAPTURE.context = {"directory": str(self.raw_dir / "rpc_errors"), "alias": alias,
                                   "method": "eth_getLogs", "params": params, "request_utc": sent,
                                   "http_attempts": []}
            try:
                response = client.request("eth_getLogs", params, span_blocks=hi - lo)
                used = alias
                raw = _raw_file(self.raw_dir, alias, "eth_getLogs", params, sent, response)
                context = RPC_CAPTURE.context or {}
                attempts.append({"alias": alias, "request_utc": sent, "response_utc": utc_now(),
                                 "http_attempts": context.get("http_attempts", []), "ok": True})
                break
            except Exception as exc:
                err = f"{type(exc).__name__}:{exc}"
                context = RPC_CAPTURE.context or {}
                attempts.append({"alias": alias, "request_utc": sent, "response_utc": utc_now(),
                                 "http_attempts": context.get("http_attempts", []),
                                 "ok": False, "error": err,
                                 "raw_error_path": context.get("error_raw_path")})
                # A failing large filter may exceed provider result/range bounds;
                # try the other verified pool endpoint before splitting.
            finally:
                RPC_CAPTURE.context = None
        if response is None:
            rec = dict(record_base, endpoint_alias=None, ok=False, leaf_success=False, error=err, endpoint_attempts=attempts)
            self._append(rec)
            with self.lock:
                self.counts["range_attempts"] += 1
                self.counts["rpc_http_attempts"] += sum(len(x.get("http_attempts", [])) for x in attempts)
            if hi - lo + 1 > MIN_SPLIT_SPAN:
                mid = (lo + hi) // 2
                self.fetch(preferred, lo, mid)
                self.fetch(fallback, mid + 1, hi)
            else:
                with self.lock:
                    self.counts["failures"] += 1
            return
        logs = response.get("result")
        if not isinstance(logs, list):
            self._append(dict(record_base, endpoint_alias=used, ok=False, leaf_success=False, raw_path=raw, error="non-list result", endpoint_attempts=attempts))
            return
        disposition = log_response_disposition(used, len(logs), hi - lo + 1)
        if disposition == "split":
            self._append(dict(record_base, endpoint_alias=used, ok=True, leaf_success=False, split=True, log_count=len(logs), raw_path=raw, endpoint_attempts=attempts))
            mid = (lo + hi) // 2
            self.fetch(used, lo, mid)
            split_fallback = "rh_official" if used in ("rh_pocket", "rh_drpc") else "rh_pocket"
            self.fetch(split_fallback, mid + 1, hi)
            with self.lock:
                self.counts["range_attempts"] += 1
                self.counts["rpc_http_attempts"] += sum(len(x.get("http_attempts", [])) for x in attempts)
            return
        if disposition == "uncovered_at_limit":
            self._append(dict(record_base, endpoint_alias=used, ok=True, leaf_success=False,
                              split=False, log_count=len(logs), raw_path=raw,
                              error="response at guard limit at minimum span", endpoint_attempts=attempts))
            with self.lock:
                self.counts["range_attempts"] += 1
                self.counts["rpc_http_attempts"] += sum(len(x.get("http_attempts", [])) for x in attempts)
                self.counts["failures"] += 1
            return
        rec = dict(record_base, endpoint_alias=used, ok=True, leaf_success=True, log_count=len(logs), raw_path=raw, endpoint_attempts=attempts)
        self._append(rec)
        with self.lock:
            self.covered.append((lo, hi))
            self.counts["range_attempts"] += 1
            self.counts["rpc_http_attempts"] += sum(len(x.get("http_attempts", [])) for x in attempts)
            self.counts["successes"] += 1
            self.counts["logs"] += len(logs)

    def run(self) -> Dict[str, Any]:
        start, end = int(self.window["start_block"]), int(self.window["head_block"])
        bases = []
        cur = start
        while cur <= end:
            stop = min(end, cur + self.base_span - 1)
            bases.append((cur, stop))
            cur = stop + 1
        todo = [(i, a, b) for i, (a, b) in enumerate(bases) if not _covered(self.covered, a, b)]
        qlock = threading.Lock()
        pending = list(todo)
        worker_errors: List[Dict[str, str]] = []
        def runner(alias: str) -> None:
            try:
                while True:
                    with qlock:
                        if not pending:
                            return
                        idx, lo, hi = pending.pop(0)
                    if alias == "rh_drpc":
                        for leaf_lo, leaf_hi in partition_ranges(lo, hi, DRPC_LEAF_SPAN):
                            self.fetch(alias, leaf_lo, leaf_hi)
                    else:
                        self.fetch(alias, lo, hi)
                    with self.lock:
                        self.counts["completed_base"] += 1
                        n = self.counts["completed_base"]
                        snap = dict(self.counts)
                    if n % 25 == 0:
                        print(json.dumps({"progress_base_chunks": n, "total_base_chunks": len(bases), **snap,
                                          "elapsed_s": round(time.monotonic() - self.started, 1)}, sort_keys=True), flush=True)
            except BaseException as exc:
                # Thread.join() does not propagate worker exceptions. Preserve a
                # sanitized type/thread marker so strict scans cannot look complete.
                with qlock:
                    worker_errors.append({"thread": threading.current_thread().name,
                                          "exception_type": type(exc).__name__})
        workers = [("rh_pocket", 1), ("rh_official", 1)]
        workers.extend(("rh_drpc", i) for i in range(1, self.drpc_workers + 1))
        threads = [threading.Thread(target=runner, args=(alias,),
                                    name=f"worker-{alias}-{index}", daemon=False)
                   for alias, index in workers]
        for thread in threads: thread.start()
        for thread in threads: thread.join()
        coverage = coverage_metrics(self.covered, start, end)
        summary = {"start_block": start, "head_block": end, "total_blocks": end - start + 1,
                **coverage, "base_chunks": len(bases),
                "drpc_enabled": self.include_drpc,
                "drpc_leaf_span": DRPC_LEAF_SPAN if self.include_drpc else None,
                "drpc_workers": self.drpc_workers,
                "completed_this_run": len(todo), **self.counts,
                "worker_errors": worker_errors,
                "elapsed_s": round(time.monotonic() - self.started, 1)}
        full_window_complete = (summary["covered_blocks"] == summary["total_blocks"]
                                and not summary["gap_ranges"])
        reasons = []
        if not full_window_complete:
            reasons.append(f"coverage partial: {summary['covered_blocks']}/{summary['total_blocks']} blocks; {len(summary['gap_ranges'])} gaps")
        if summary["completed_base"] != len(todo):
            reasons.append(f"base work incomplete: {summary['completed_base']}/{len(todo)}")
        if worker_errors:
            reasons.append(f"worker exceptions: {len(worker_errors)}")
        summary["full_window_complete"] = full_window_complete
        summary["ready_for_analysis"] = full_window_complete and not reasons
        summary["readiness"] = "READY" if summary["ready_for_analysis"] else "PARTIAL"
        summary["incomplete_reasons"] = reasons
        if self.require_full_coverage and not summary["ready_for_analysis"]:
            raise ScanIncompleteError(summary)
        return summary


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--run-dir", required=True, help="New or existing external checkpoint directory")
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args()
    run_dir = Path(args.run_dir)
    run_dir.mkdir(parents=True, exist_ok=True)
    lock = RunLock(run_dir)
    try:
        window_path, tokens_path = run_dir / "window.json", run_dir / "tokens.json"
        manifest_path = run_dir / "manifest.jsonl"
        if args.resume:
            window, tokens = load_frozen_inputs(run_dir, candidate_tokens())
        else:
            if manifest_path.exists() or window_path.exists() or tokens_path.exists():
                raise RuntimeError("run directory already has a checkpoint; use --resume")
            raw_meta = run_dir / "freeze_raw"
            client = _make_client("rh_pocket", POOL_DB)
            window = _find_window(client, raw_meta)
            tokens = candidate_tokens()
            window_path.write_text(json.dumps(window, indent=2) + "\n")
            tokens_path.write_text(json.dumps({"scope": "USDG/USDC/WETH + unique Morpho event collateral token contracts from prior seven-day event inventory", "addresses": tokens}, indent=2) + "\n")
        print(json.dumps({"window": window, "token_addresses": tokens, "resume": args.resume}, sort_keys=True), flush=True)
        scan = CheckpointScan(run_dir, window, tokens, resume=args.resume)
        summary = scan.run()
        (run_dir / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
        print(json.dumps({"FINAL": summary}, sort_keys=True), flush=True)
    finally:
        lock.close()

if __name__ == "__main__":
    main()
