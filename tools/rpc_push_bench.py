#!/usr/bin/env python3
"""
tools/rpc_push_bench.py -- WebSocket RPC vs. Sequencer Feed Push Latency Benchmark.

Measures block arrival times from multiple WebSocket RPC providers (newHeads & logs)
relative to the Robinhood Chain Sequencer Feed.
Outputs arrivals.jsonl, summary.json, and summary.md.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import sys
import time
from collections import deque
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Deque, Dict, Iterable, List, Optional, Sequence, Set, Tuple, Union

# Import sequencer feed client from tools.shadow
from tools.shadow.seq_feed import FEED_URL as DEFAULT_SEQUENCER_FEED_URL, SeqFeedClient

logger = logging.getLogger("rpc_push_bench")

# Uniswap V2 Sync and V3 Swap event topics
V2_SYNC_TOPIC = "0x1c411e9a96e071241c2f21f7726b17ae89e3cab4c78be50e062b03a9fffbbad1"
V3_SWAP_TOPICS = (
    "0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67",
    "0x19b47279256b2a23a1665c810c8d55a1758940ee09377d4f8d26497a3577dc83",
)
DEFAULT_LOG_TOPICS = [V2_SYNC_TOPIC, *V3_SWAP_TOPICS]

BUILTIN_ENDPOINTS = ("chainstack", "alchemy", "quicknode", "drpc")
DEFAULT_MAX_REQUESTS_PER_HOUR = 3600
REDACTED = "<redacted>"


def _read_dotenv(path: Path) -> Dict[str, str]:
    out: Dict[str, str] = {}
    if not path.exists():
        return out
    try:
        content = path.read_text(encoding="utf-8")
        for line in content.splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            out[k.strip()] = v.strip().strip("'").strip('"')
    except Exception as ex:
        logger.warning("Failed to read dotenv file: %s", type(ex).__name__)
    return out


class SecretRedactor:
    """Tracks secrets (URLs, API keys) and strips them from any string."""

    def __init__(self) -> None:
        self._secrets: Set[str] = set()

    def add(self, secret: Optional[str]) -> None:
        if not secret:
            return
        clean = secret.strip()
        if len(clean) >= 4:
            self._secrets.add(clean)
            # Also redact specific parts like path/token if applicable
            for part in clean.replace("//", "/").split("/"):
                sub = part.split("?")[0].strip()
                if len(sub) >= 12:
                    self._secrets.add(sub)
            if "?" in clean:
                qs = clean.split("?", 1)[1]
                for param in qs.split("&"):
                    if "=" in param:
                        val = param.split("=", 1)[1].strip()
                        if len(val) >= 6:
                            self._secrets.add(val)

    def redact(self, text: str) -> str:
        if not text:
            return text
        res = text
        for s in sorted(self._secrets, key=len, reverse=True):
            if s in res:
                res = res.replace(s, REDACTED)
        return res


def _hex_to_int(x: Any) -> Optional[int]:
    if x is None:
        return None
    if isinstance(x, int):
        return x
    try:
        return int(x, 16) if isinstance(x, str) and x.startswith("0x") else int(x)
    except (TypeError, ValueError):
        return None


def resolve_endpoint_url(name: str, env: Dict[str, str]) -> Optional[str]:
    """
    Derives WS URL from environment variables:
    - chainstack: RH_SHADOW_RPC_WS_URL or derived from RH_SHADOW_RPC_HTTP_URL
    - alchemy: ATS_ALCHEMY_RH_WS or derived from ATS_ALCHEMY_RH_HTTP (https -> wss)
    - quicknode: ATS_QUICKNODE_RH_WS or derived from ATS_QUICKNODE_RH_HTTP (https -> wss)
    - drpc: ATS_DRPC_RH_WS or derived from ATS_DRPC_RH_HTTP (https -> wss, /ogrpc -> /ogws)
    - custom endpoints: ATS_{NAME}_RH_WS, {NAME}_WS_URL, ATS_{NAME}_RH_HTTP, {NAME}_HTTP_URL
    """
    name_clean = name.strip().lower()
    ws_val = None
    http_val = None

    if name_clean == "chainstack":
        ws_val = env.get("RH_SHADOW_RPC_WS_URL")
        http_val = env.get("RH_SHADOW_RPC_HTTP_URL")
    elif name_clean == "alchemy":
        ws_val = env.get("ATS_ALCHEMY_RH_WS")
        http_val = env.get("ATS_ALCHEMY_RH_HTTP")
    elif name_clean == "quicknode":
        ws_val = env.get("ATS_QUICKNODE_RH_WS")
        http_val = env.get("ATS_QUICKNODE_RH_HTTP")
    elif name_clean == "drpc":
        ws_val = env.get("ATS_DRPC_RH_WS")
        http_val = env.get("ATS_DRPC_RH_HTTP")
    else:
        u_name = name_clean.upper()
        ws_val = env.get(f"ATS_{u_name}_RH_WS") or env.get(f"{u_name}_WS_URL")
        http_val = env.get(f"ATS_{u_name}_RH_HTTP") or env.get(f"{u_name}_HTTP_URL")

    if ws_val:
        return ws_val.strip()

    if http_val:
        u = http_val.strip()
        if u.startswith("https://"):
            u = "wss://" + u[len("https://") :]
        elif u.startswith("http://"):
            u = "ws://" + u[len("http://") :]

        if name_clean == "drpc":
            u = u.replace("/ogrpc", "/ogws")
        return u

    return None


def _normalize_secrets_files(
    secrets_file: Optional[Union[Path, str, Sequence[Union[Path, str]]]]
) -> List[Path]:
    if secrets_file is None:
        env_val = os.environ.get("RH_SHADOW_SECRETS_FILE")
        if env_val:
            return [Path(p.strip()) for p in env_val.split(os.pathsep) if p.strip()]
        return []
    if isinstance(secrets_file, (str, Path)):
        return [Path(secrets_file)]
    return [Path(p) for p in secrets_file]


def load_endpoints_config(
    secrets_file: Optional[Union[Path, str, Sequence[Union[Path, str]]]],
    endpoint_names: Sequence[str],
    redactor: SecretRedactor,
) -> Tuple[Dict[str, str], Dict[str, bool]]:
    """
    Merges environment and secrets_file(s), resolves URLs for each endpoint,
    adds URLs to redactor, and returns:
    (configured_urls_dict, endpoint_status_dict)
    Earlier secrets files take precedence (later ones do not overwrite existing keys).
    Process environment has the highest precedence.
    """
    sf_list = _normalize_secrets_files(secrets_file)
    merged_file_env: Dict[str, str] = {}
    for sf in sf_list:
        file_env = _read_dotenv(sf)
        for k, v in file_env.items():
            if k not in merged_file_env:
                merged_file_env[k] = v

    merged_env: Dict[str, str] = dict(merged_file_env)
    # Process env has highest precedence
    merged_env.update(os.environ)

    configured_urls: Dict[str, str] = {}
    statuses: Dict[str, bool] = {}

    for name in endpoint_names:
        url = resolve_endpoint_url(name, merged_env)
        if url:
            configured_urls[name] = url
            statuses[name] = True
            redactor.add(url)
        else:
            statuses[name] = False

    return configured_urls, statuses


@dataclass
class ArrivalRecord:
    source: str
    type: str  # "newHeads" | "logs" | "feed"
    block_number: int
    time: float  # time.time()
    monotonic: float  # time.monotonic()

    def to_dict(self) -> Dict[str, Any]:
        return {
            "source": self.source,
            "type": self.type,
            "block_number": self.block_number,
            "time": self.time,
            "monotonic": self.monotonic,
        }


class ArrivalRecorder:
    """Thread-safe and async-friendly recorder for arrival events."""

    def __init__(self, out_file: Optional[Path] = None, redactor: Optional[SecretRedactor] = None) -> None:
        self.out_file = out_file
        self.redactor = redactor or SecretRedactor()
        self._fh = None
        if self.out_file:
            self.out_file.parent.mkdir(parents=True, exist_ok=True)
            self._fh = open(self.out_file, "a", encoding="utf-8")
        # Key: (source, type, block_number)
        self.seen_keys: Set[Tuple[str, str, int]] = set()
        self.records: List[ArrivalRecord] = []
        # Fast access by (source, type) -> block_number -> ArrivalRecord
        self.by_source_type: Dict[Tuple[str, str], Dict[int, ArrivalRecord]] = {}

    def record(self, source: str, type_: str, block_number: int, time_wall: float, time_mono: float) -> bool:
        key = (source, type_, block_number)
        if key in self.seen_keys:
            return False
        self.seen_keys.add(key)

        rec = ArrivalRecord(
            source=source,
            type=type_,
            block_number=block_number,
            time=time_wall,
            monotonic=time_mono,
        )
        self.records.append(rec)
        st_dict = self.by_source_type.setdefault((source, type_), {})
        st_dict[block_number] = rec

        if self._fh and not self._fh.closed:
            line = json.dumps(rec.to_dict()) + "\n"
            safe_line = self.redactor.redact(line)
            self._fh.write(safe_line)
            self._fh.flush()
        return True

    def close(self) -> None:
        if self._fh and not self._fh.closed:
            self._fh.flush()
            self._fh.close()


def compute_percentiles(values: Sequence[float], percentiles: Sequence[float] = (10, 50, 90, 99)) -> Dict[int, float]:
    """Computes percentiles using linear interpolation without numpy."""
    if not values:
        return {int(p): 0.0 for p in percentiles}
    sorted_v = sorted(values)
    n = len(sorted_v)
    res: Dict[int, float] = {}
    for p in percentiles:
        if n == 1:
            res[int(p)] = round(float(sorted_v[0]), 2)
            continue
        idx = (p / 100.0) * (n - 1)
        lower = int(idx)
        upper = min(lower + 1, n - 1)
        weight = idx - lower
        val = sorted_v[lower] * (1.0 - weight) + sorted_v[upper] * weight
        res[int(p)] = round(float(val), 2)
    return res


@dataclass
class SeriesSummary:
    n: int
    p10_ms: float
    p50_ms: float
    p90_ms: float
    p99_ms: float
    earlier_than_feed_pct: float
    missing_blocks: int
    reconnect_count: int
    logs_unsupported: bool
    status: str  # "OK" or "DEGENERATE"
    logs_subscribed: bool = True

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


class RpcWsEndpointWorker:
    """
    Manages connection, subscription, and message parsing for one WS endpoint.
    Independent task with automatic reconnection and hourly request limiter.
    """

    def __init__(
        self,
        name: str,
        ws_url: str,
        recorder: ArrivalRecorder,
        duration_s: float,
        redactor: SecretRedactor,
        max_requests_per_hour: int = DEFAULT_MAX_REQUESTS_PER_HOUR,
        newheads_only: bool = False,
    ) -> None:
        self.name = name
        self.ws_url = ws_url
        self.recorder = recorder
        self.duration_s = duration_s
        self.redactor = redactor
        self.max_requests_per_hour = max_requests_per_hour
        self.newheads_only = newheads_only

        self.reconnect_count = 0
        self.logs_unsupported = False
        self._request_times: Deque[float] = deque()
        self._stop_event = asyncio.Event()

    def _check_rate_limit(self) -> bool:
        now = time.monotonic()
        while self._request_times and (now - self._request_times[0]) > 3600.0:
            self._request_times.popleft()
        return len(self._request_times) < self.max_requests_per_hour

    def _record_request(self) -> None:
        self._request_times.append(time.monotonic())

    def stop(self) -> None:
        self._stop_event.set()

    async def run(self) -> None:
        import websockets

        start_time = time.monotonic()
        deadline = start_time + self.duration_s
        reconnect_attempts = 0
        ever_connected = False

        while time.monotonic() < deadline and not self._stop_event.is_set():
            if not self._check_rate_limit():
                logger.warning("[%s] hourly request limit hit (%d), backing off 10s", self.name, self.max_requests_per_hour)
                await asyncio.sleep(10.0)
                continue

            try:
                self._record_request()
                # Connect with tight ping/pong timeouts
                async with websockets.connect(
                    self.ws_url,
                    ping_interval=10,
                    ping_timeout=10,
                    open_timeout=10,
                    max_size=None,
                ) as ws:
                    if ever_connected:
                        self.reconnect_count += 1
                    ever_connected = True
                    reconnect_attempts = 0

                    new_head_sub_id: Optional[str] = None
                    logs_sub_id: Optional[str] = None

                    # 1. Subscribe to newHeads
                    self._record_request()
                    await ws.send(json.dumps({"jsonrpc": "2.0", "id": 1, "method": "eth_subscribe", "params": ["newHeads"]}))

                    # 2. Subscribe to logs (Uniswap V2 Sync + V3 Swap, unconstrained address)
                    if not self.newheads_only and not self.logs_unsupported:
                        self._record_request()
                        await ws.send(
                            json.dumps({
                                "jsonrpc": "2.0",
                                "id": 2,
                                "method": "eth_subscribe",
                                "params": ["logs", {"topics": [DEFAULT_LOG_TOPICS]}],
                            })
                        )

                    # Frame handling loop
                    while time.monotonic() < deadline and not self._stop_event.is_set():
                        try:
                            raw = await asyncio.wait_for(ws.recv(), timeout=20.0)
                        except asyncio.TimeoutError:
                            continue

                        now_wall = time.time()
                        now_mono = time.monotonic()

                        try:
                            msg = json.loads(raw)
                        except Exception:
                            continue

                        # Handle subscription acks
                        msg_id = msg.get("id")
                        if msg_id == 1:
                            new_head_sub_id = msg.get("result")
                            continue
                        elif msg_id == 2:
                            if "error" in msg or msg.get("result") is None:
                                self.logs_unsupported = True
                                logger.info(
                                    "[%s] provider rejected addressless logs subscription; fallback to newHeads only",
                                    self.name,
                                )
                            else:
                                logs_sub_id = msg.get("result")
                            continue

                        # Handle push events
                        if msg.get("method") == "eth_subscription":
                            params = msg.get("params") or {}
                            sid = params.get("subscription")
                            result = params.get("result")
                            if not isinstance(result, dict):
                                continue

                            # Route newHeads
                            if sid == new_head_sub_id or ("number" in result and "blockNumber" not in result):
                                block_num = _hex_to_int(result.get("number"))
                                if block_num is not None:
                                    self.recorder.record(
                                        source=self.name,
                                        type_="newHeads",
                                        block_number=block_num,
                                        time_wall=now_wall,
                                        time_mono=now_mono,
                                    )

                            # Route logs
                            elif sid == logs_sub_id or ("blockNumber" in result):
                                block_num = _hex_to_int(result.get("blockNumber"))
                                if block_num is not None:
                                    self.recorder.record(
                                        source=self.name,
                                        type_="logs",
                                        block_number=block_num,
                                        time_wall=now_wall,
                                        time_mono=now_mono,
                                    )

            except Exception as ex:
                reconnect_attempts += 1
                safe_err = self.redactor.redact(f"{type(ex).__name__}: {ex}")
                logger.warning("[%s] WS connection closed/failed (attempt %d): %s", self.name, reconnect_attempts, safe_err)
                backoff = min(30.0, 1.0 * (2 ** min(reconnect_attempts - 1, 5)))
                await asyncio.sleep(backoff)


def generate_benchmark_summary(
    recorder: ArrivalRecorder,
    configured_endpoints: Sequence[str],
    workers: Dict[str, RpcWsEndpointWorker],
    feed_reconnects: int = 0,
    newheads_only: bool = False,
) -> Dict[str, Any]:
    """Generates structured statistics matching requirements."""
    feed_records = recorder.by_source_type.get(("feed", "feed"), {})
    feed_blocks = set(feed_records.keys())

    results: Dict[str, Any] = {}

    for src in configured_endpoints:
        worker = workers.get(src)
        reconnects = worker.reconnect_count if worker else 0
        logs_unsupported = worker.logs_unsupported if worker else False
        endpoint_newheads_only = worker.newheads_only if worker else newheads_only
        logs_subscribed = not endpoint_newheads_only

        src_summary: Dict[str, Any] = {
            "reconnect_count": reconnects,
            "logs_unsupported": logs_unsupported,
            "logs_subscribed": logs_subscribed,
            "newHeads": None,
            "logs": None,
            "best": None,
        }

        for sub_type in ("newHeads", "logs"):
            if sub_type == "logs" and (logs_unsupported or not logs_subscribed):
                src_summary[sub_type] = {
                    "n": 0,
                    "p10_ms": 0.0,
                    "p50_ms": 0.0,
                    "p90_ms": 0.0,
                    "p99_ms": 0.0,
                    "earlier_than_feed_pct": 0.0,
                    "missing_blocks": len(feed_blocks),
                    "reconnect_count": reconnects,
                    "logs_unsupported": logs_unsupported,
                    "logs_subscribed": logs_subscribed,
                    "status": "DEGENERATE",
                }
                continue

            records = recorder.by_source_type.get((src, sub_type), {})
            common_blocks = sorted(feed_blocks.intersection(records.keys()))
            deltas_ms = [(records[b].monotonic - feed_records[b].monotonic) * 1000.0 for b in common_blocks]
            n = len(deltas_ms)

            pcts = compute_percentiles(deltas_ms, (10, 50, 90, 99))
            earlier_count = sum(1 for d in deltas_ms if d < 0)
            earlier_pct = round((earlier_count / n * 100.0), 2) if n > 0 else 0.0
            missing_count = len(feed_blocks - set(records.keys()))
            status = "DEGENERATE" if n < 100 else "OK"

            src_summary[sub_type] = {
                "n": n,
                "p10_ms": pcts[10],
                "p50_ms": pcts[50],
                "p90_ms": pcts[90],
                "p99_ms": pcts[99],
                "earlier_than_feed_pct": earlier_pct,
                "missing_blocks": missing_count,
                "reconnect_count": reconnects,
                "logs_unsupported": logs_unsupported,
                "logs_subscribed": logs_subscribed,
                "status": status,
            }

        # Also calculate 'best' (earliest arrival per block across newHeads and logs)
        nh_records = recorder.by_source_type.get((src, "newHeads"), {})
        log_records = (
            recorder.by_source_type.get((src, "logs"), {})
            if (logs_subscribed and not logs_unsupported)
            else {}
        )
        all_src_blocks = set(nh_records.keys()) | set(log_records.keys())
        best_common = sorted(feed_blocks.intersection(all_src_blocks))
        best_deltas_ms = []
        for b in best_common:
            candidates = []
            if b in nh_records:
                candidates.append(nh_records[b].monotonic)
            if b in log_records:
                candidates.append(log_records[b].monotonic)
            best_deltas_ms.append((min(candidates) - feed_records[b].monotonic) * 1000.0)

        n_best = len(best_deltas_ms)
        pcts_best = compute_percentiles(best_deltas_ms, (10, 50, 90, 99))
        earlier_best = sum(1 for d in best_deltas_ms if d < 0)
        earlier_pct_best = round((earlier_best / n_best * 100.0), 2) if n_best > 0 else 0.0
        missing_best = len(feed_blocks - all_src_blocks)
        status_best = "DEGENERATE" if n_best < 100 else "OK"

        src_summary["best"] = {
            "n": n_best,
            "p10_ms": pcts_best[10],
            "p50_ms": pcts_best[50],
            "p90_ms": pcts_best[90],
            "p99_ms": pcts_best[99],
            "earlier_than_feed_pct": earlier_pct_best,
            "missing_blocks": missing_best,
            "reconnect_count": reconnects,
            "logs_unsupported": logs_unsupported,
            "logs_subscribed": logs_subscribed,
            "status": status_best,
        }

        results[src] = src_summary

    return results


def format_markdown_summary(
    summary_data: Dict[str, Any],
    feed_blocks_count: int,
    duration_s: float,
    configured: Sequence[str],
    unconfigured: Sequence[str],
) -> str:
    logs_subscribed = summary_data.get("logs_subscribed", True)
    lines = [
        "# RPC Push Latency Benchmark Summary",
        "",
        f"- **Duration**: {duration_s:.1f} s",
        f"- **Logs Subscribed**: {'true' if logs_subscribed else 'false'}",
        f"- **Total Sequencer Feed Blocks**: {feed_blocks_count}",
        f"- **Configured Endpoints**: {', '.join(configured) if configured else 'none'}",
        f"- **Unconfigured Endpoints**: {', '.join(unconfigured) if unconfigured else 'none'}",
        "",
        "## Latency Distribution (vs. Sequencer Feed)",
        "",
        "| Source | Type | Samples (n) | p10 (ms) | p50 (ms) | p90 (ms) | p99 (ms) | Earlier than Feed (%) | Missing Blocks | Reconnects | Status |",
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]

    findings = []

    for src in configured:
        data = summary_data.get("results", {}).get(src, {})
        for sub_type in ("newHeads", "logs", "best"):
            s = data.get(sub_type)
            if not s:
                continue
            lines.append(
                f"| {src} | {sub_type} | {s['n']} | {s['p10_ms']:.2f} | {s['p50_ms']:.2f} | {s['p90_ms']:.2f} | {s['p99_ms']:.2f} | {s['earlier_than_feed_pct']:.2f}% | {s['missing_blocks']} | {s['reconnect_count']} | {s['status']} |"
            )
            findings.append(
                f"- source={src}, type={sub_type}: n={s['n']}, p50={s['p50_ms']:.2f}ms, p90={s['p90_ms']:.2f}ms, earlier_pct={s['earlier_than_feed_pct']:.2f}%, missing={s['missing_blocks']}, status={s['status']}."
            )

    lines.append("")
    lines.append("## Measured Findings")
    lines.append("")
    if findings:
        lines.extend(findings)
    else:
        lines.append("- No endpoints configured or measured.")
    lines.append("")
    return "\n".join(lines)


async def run_benchmark(
    secrets_file: Optional[Union[Path, str, Sequence[Union[Path, str]]]],
    endpoints: Sequence[str],
    duration_s: float,
    out_dir: Path,
    feed_url: str = DEFAULT_SEQUENCER_FEED_URL,
    max_requests_per_hour: int = DEFAULT_MAX_REQUESTS_PER_HOUR,
    newheads_only: bool = False,
) -> Dict[str, Any]:
    redactor = SecretRedactor()
    out_dir.mkdir(parents=True, exist_ok=True)
    arrivals_path = out_dir / "arrivals.jsonl"
    summary_json_path = out_dir / "summary.json"
    summary_md_path = out_dir / "summary.md"

    configured_urls, statuses = load_endpoints_config(secrets_file, endpoints, redactor)

    configured = [ep for ep in endpoints if statuses.get(ep, False)]
    unconfigured = [ep for ep in endpoints if not statuses.get(ep, False)]

    # Print endpoints configuration status (boolean only, zero secret leakage)
    print("Endpoint Configuration Status:")
    for ep in endpoints:
        print(f"  {ep}: configured={statuses.get(ep, False)}")
    sys.stdout.flush()

    recorder = ArrivalRecorder(arrivals_path, redactor)

    # Wire Sequencer Feed client
    def on_feed_block(block_number: int, received_monotonic_ns: int) -> None:
        now_wall = time.time()
        now_mono = received_monotonic_ns / 1e9
        recorder.record(
            source="feed",
            type_="feed",
            block_number=block_number,
            time_wall=now_wall,
            time_mono=now_mono,
        )

    seq_client = SeqFeedClient(on_block=on_feed_block, feed_url=feed_url)

    # Spawn workers for each configured endpoint
    workers: Dict[str, RpcWsEndpointWorker] = {}
    tasks: List[asyncio.Task] = []

    for name in configured:
        worker = RpcWsEndpointWorker(
            name=name,
            ws_url=configured_urls[name],
            recorder=recorder,
            duration_s=duration_s,
            redactor=redactor,
            max_requests_per_hour=max_requests_per_hour,
            newheads_only=newheads_only,
        )
        workers[name] = worker
        tasks.append(asyncio.create_task(worker.run()))

    # Run sequencer feed client in task
    seq_task = asyncio.create_task(seq_client.run_forever(max_runtime_seconds=duration_s))
    tasks.append(seq_task)

    start_iso = datetime.now(timezone.utc).isoformat()
    try:
        # Wait until duration expires
        await asyncio.sleep(duration_s)
    finally:
        for w in workers.values():
            w.stop()
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        recorder.close()

    end_iso = datetime.now(timezone.utc).isoformat()
    feed_blocks = recorder.by_source_type.get(("feed", "feed"), {})
    feed_blocks_count = len(feed_blocks)

    results = generate_benchmark_summary(
        recorder=recorder,
        configured_endpoints=configured,
        workers=workers,
        feed_reconnects=seq_client.stats.reconnects,
        newheads_only=newheads_only,
    )

    final_payload = {
        "start_time_utc": start_iso,
        "end_time_utc": end_iso,
        "duration_s": duration_s,
        "logs_subscribed": not newheads_only,
        "newheads_only": newheads_only,
        "total_feed_blocks": feed_blocks_count,
        "configured_endpoints": configured,
        "unconfigured_endpoints": unconfigured,
        "results": results,
    }

    # Save summary.json (redacted)
    json_str = redactor.redact(json.dumps(final_payload, indent=2))
    summary_json_path.write_text(json_str, encoding="utf-8")

    # Save summary.md (redacted)
    md_str = redactor.redact(
        format_markdown_summary(
            final_payload,
            feed_blocks_count=feed_blocks_count,
            duration_s=duration_s,
            configured=configured,
            unconfigured=unconfigured,
        )
    )
    summary_md_path.write_text(md_str, encoding="utf-8")

    return final_payload


def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="WebSocket RPC vs Sequencer Feed Push Latency Benchmark")
    parser.add_argument(
        "--secrets-file",
        action="append",
        type=Path,
        dest="secrets_file",
        default=None,
        help="Path to dotenv file with secrets (can be specified multiple times; earlier files take precedence)",
    )
    parser.add_argument(
        "--newheads-only",
        action="store_true",
        default=False,
        help="Only subscribe to newHeads, do not subscribe to logs (avoids per-log billing)",
    )
    parser.add_argument(
        "--endpoints",
        type=str,
        default=",".join(BUILTIN_ENDPOINTS),
        help="Comma-separated list of endpoint names (default: chainstack,alchemy,quicknode,drpc)",
    )
    parser.add_argument(
        "--duration-s",
        type=float,
        default=1800.0,
        help="Benchmark duration in seconds (default: 1800)",
    )
    parser.add_argument(
        "--out",
        type=Path,
        required=True,
        help="Output directory for arrivals.jsonl, summary.json, summary.md",
    )
    parser.add_argument(
        "--feed-url",
        type=str,
        default=DEFAULT_SEQUENCER_FEED_URL,
        help="Robinhood sequencer feed WebSocket URL",
    )
    parser.add_argument(
        "--max-requests-per-hour",
        type=int,
        default=DEFAULT_MAX_REQUESTS_PER_HOUR,
        help="Max WS requests/subscriptions per hour per provider",
    )
    return parser.parse_args(argv)


def main(argv: Optional[List[str]] = None) -> int:
    args = parse_args(argv)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    endpoint_list = [ep.strip() for ep in args.endpoints.split(",") if ep.strip()]
    asyncio.run(
        run_benchmark(
            secrets_file=args.secrets_file,
            endpoints=endpoint_list,
            duration_s=args.duration_s,
            out_dir=args.out,
            feed_url=args.feed_url,
            max_requests_per_hour=args.max_requests_per_hour,
            newheads_only=args.newheads_only,
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
