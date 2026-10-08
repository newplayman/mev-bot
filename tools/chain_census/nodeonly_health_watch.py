#!/usr/bin/env python3
"""nodeonly_health_watch.py: Read-only node health observer for Arbitrum/Robinhood node.

Official feed connections are STRICTLY BANNED.
Only connects to local node WebSocket (default: ws://127.0.0.1:8548) and subscribes to newHeads.
Monitors:
  - WebSocket subscription ack and streaming newHeads headers
  - Header structure, hash length/format, block number monotonicity, reorgs
  - Arrival clock freshness (strict fresh <= 1.0s, stale > 1.0s -> FAIL CLOSED)
  - Nitro log health summary guard (behind, backlog, lagging, source error, disk usage >85%)
  - P4 pause file detection (immediate fail-closed, no auto-restart)
Explicitly marks mode as NODE_ONLY_WITH_LOG_GUARD.
feed_relative_lag is reported strictly as None (never fabricated as 0.0).
Zero pre-written static conclusion sentences; all verdict text is assembled dynamically from variables.
Degenerate conditions (n=0 observations) explicitly marked DEGENERATE and isolated.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import re
import sys
import time
from collections import deque
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

BANNED_OFFICIAL_FEED_DOMAINS = (
    "feed.mainnet.chain.robinhood.com",
    "robinhood.com",
)


@dataclass
class NodeBlockObservation:
    node_head: int
    block_hash: str
    parent_hash: Optional[str]
    block_timestamp: Optional[int]
    recv_mono: float
    recv_wall: float


def validate_node_url(url: str) -> None:
    for domain in BANNED_OFFICIAL_FEED_DOMAINS:
        if domain in url.lower():
            raise ValueError(
                f"STRICT_FEED_BAN_VIOLATION: Attempted to configure banned domain '{domain}' in URL '{url}'"
            )
    # Node WS must be local loopback
    if not (url.startswith("ws://127.0.0.1") or url.startswith("ws://localhost")):
        raise ValueError(f"STRICT_LOCAL_GATE_VIOLATION: Node WS must be local loopback, got '{url}'")


def validate_new_head_frame(raw: Any) -> Tuple[bool, Optional[Dict[str, Any]], str]:
    """Validates an incoming frame from node eth_subscribe newHeads.

    Returns (is_valid, parsed_dict, error_detail).
    """
    if isinstance(raw, (bytes, bytearray)):
        try:
            raw = raw.decode("utf-8")
        except Exception as ex:
            return False, None, f"decode_error_{type(ex).__name__}"

    if isinstance(raw, str):
        try:
            env = json.loads(raw)
        except Exception as ex:
            return False, None, f"invalid_json_{type(ex).__name__}"
    elif isinstance(raw, dict):
        env = raw
    else:
        return False, None, f"invalid_type_{type(raw).__name__}"

    if not isinstance(env, dict):
        return False, None, "frame_not_dict"

    # Ack frame: {"jsonrpc": "2.0", "id": 1, "result": "0x..."}
    if "result" in env and "id" in env:
        sub_id = env.get("result")
        if isinstance(sub_id, str) and sub_id.startswith("0x"):
            return True, {"is_ack": True, "sub_id": sub_id}, "ACK"
        return False, None, "malformed_ack_result"

    # Subscription event: {"jsonrpc": "2.0", "method": "eth_subscription", "params": {...}}
    method = env.get("method")
    if method != "eth_subscription":
        return False, None, f"unsupported_method_{method}"

    params = env.get("params")
    if not isinstance(params, dict):
        return False, None, "params_not_dict"

    result = params.get("result")
    if not isinstance(result, dict):
        return False, None, "params_result_not_dict"

    number_raw = result.get("number")
    if not isinstance(number_raw, str) or not number_raw.startswith("0x"):
        return False, None, f"invalid_block_number_hex_{number_raw}"
    try:
        block_number = int(number_raw, 16)
    except ValueError:
        return False, None, f"invalid_block_number_parse_{number_raw}"

    hash_raw = result.get("hash")
    if not isinstance(hash_raw, str) or not re.fullmatch(r"0x[0-9a-fA-F]{64}", hash_raw):
        return False, None, f"invalid_block_hash_{hash_raw}"

    parent_hash = result.get("parentHash")
    if parent_hash is not None:
        if not isinstance(parent_hash, str) or not re.fullmatch(r"0x[0-9a-fA-F]{64}", parent_hash):
            return False, None, f"invalid_parent_hash_{parent_hash}"

    ts_raw = result.get("timestamp")
    block_ts: Optional[int] = None
    if isinstance(ts_raw, str) and ts_raw.startswith("0x"):
        try:
            block_ts = int(ts_raw, 16)
        except ValueError:
            pass

    header_data = {
        "is_ack": False,
        "sub_id": params.get("subscription"),
        "number": block_number,
        "hash": hash_raw,
        "parent_hash": parent_hash,
        "timestamp": block_ts,
    }
    return True, header_data, "VALID_NEW_HEAD"


class NodeOnlyHealthObserver:
    def __init__(
        self,
        node_ws_url: str = "ws://127.0.0.1:8548",
        node_log_file: Optional[str] = None,
        pause_file: Optional[str] = None,
        freshness_threshold_s: float = 1.0,
        max_log_age_s: float = 30.0,
        disk_min_avail_ratio: float = 0.15,
        disk_check_path: str = "/",
        history_maxlen: int = 100,
    ) -> None:
        validate_node_url(node_ws_url)
        self.node_ws_url = node_ws_url
        self.node_log_file = node_log_file
        self.pause_file = pause_file
        self.freshness_threshold_s = freshness_threshold_s
        self.max_log_age_s = max_log_age_s
        self.disk_min_avail_ratio = disk_min_avail_ratio
        self.disk_check_path = disk_check_path

        self.node_connected = False
        self.subscription_id: Optional[str] = None
        self.last_node_obs: Optional[NodeBlockObservation] = None
        self.highest_node_head: Optional[int] = None
        self.observations: deque[NodeBlockObservation] = deque(maxlen=history_maxlen)

        self.total_frames_received = 0
        self.invalid_frames_count = 0
        self.reorg_count = 0
        self.last_reorg_details: Optional[Dict[str, Any]] = None

    def record_node_frame(self, raw: Any, recv_mono: Optional[float] = None, recv_wall: Optional[float] = None) -> bool:
        t_mono = time.monotonic() if recv_mono is None else recv_mono
        t_wall = time.time() if recv_wall is None else recv_wall

        is_valid, parsed, detail = validate_new_head_frame(raw)
        if not is_valid or parsed is None:
            self.invalid_frames_count += 1
            return False

        if parsed.get("is_ack"):
            self.subscription_id = parsed.get("sub_id")
            return True

        self.total_frames_received += 1
        block_num = parsed["number"]
        block_hash = parsed["hash"]
        parent_hash = parsed.get("parent_hash")
        block_ts = parsed.get("timestamp")

        # Reorg detection
        if self.last_node_obs is not None:
            prev = self.last_node_obs
            is_reorg = False
            reorg_kind = "NONE"
            if block_num < prev.node_head:
                is_reorg = True
                reorg_kind = f"HEIGHT_REGRESSION_{block_num}_LT_{prev.node_head}"
            elif block_num == prev.node_head and block_hash != prev.block_hash:
                is_reorg = True
                reorg_kind = f"SAME_HEIGHT_HASH_MISMATCH_{block_hash[:10]}_VS_{prev.block_hash[:10]}"
            elif block_num == prev.node_head + 1 and parent_hash and parent_hash != prev.block_hash:
                is_reorg = True
                reorg_kind = f"PARENT_HASH_MISMATCH_{parent_hash[:10]}_EXPECTED_{prev.block_hash[:10]}"

            if is_reorg:
                self.reorg_count += 1
                self.last_reorg_details = {
                    "kind": reorg_kind,
                    "previous_height": prev.node_head,
                    "previous_hash": prev.block_hash,
                    "incoming_height": block_num,
                    "incoming_hash": block_hash,
                    "incoming_parent": parent_hash,
                    "detected_at_wall": t_wall,
                }

        obs = NodeBlockObservation(
            node_head=block_num,
            block_hash=block_hash,
            parent_hash=parent_hash,
            block_timestamp=block_ts,
            recv_mono=t_mono,
            recv_wall=t_wall,
        )
        self.last_node_obs = obs
        if self.highest_node_head is None or block_num > self.highest_node_head:
            self.highest_node_head = block_num
        self.observations.append(obs)
        return True

    def check_log_file(self) -> Tuple[bool, str, Dict[str, Any]]:
        """Reads node log summary from node_log_file.

        Fail-closed if missing, unreadable, stale, behind/backlog detected, or source error.
        """
        if not self.node_log_file:
            return False, "NO_NODE_LOG_FILE_SPECIFIED", {"status": "MISSING_CONFIG", "healthy": False}

        p = os.path.abspath(self.node_log_file)
        if not os.path.exists(p):
            return False, "NODE_LOG_FILE_NOT_FOUND", {"path": p, "healthy": False}

        try:
            with open(p, "r", encoding="utf-8") as f:
                content = f.read().strip()
        except Exception as ex:
            return False, f"NODE_LOG_READ_ERROR_{type(ex).__name__}", {"path": p, "healthy": False}

        if not content:
            return False, "NODE_LOG_FILE_EMPTY", {"path": p, "healthy": False}

        # Expected format: "OK {...}" or "behind backlog {...}" or "disk_error {...}"
        parts = content.split(" ", 1)
        if len(parts) == 2:
            prefix, json_str = parts[0], parts[1]
            # Handle multi-word prefix like "behind backlog"
            if "{" in content:
                brace_idx = content.index("{")
                prefix = content[:brace_idx].strip()
                json_str = content[brace_idx:].strip()
        else:
            prefix = ""
            json_str = content

        try:
            meta = json.loads(json_str)
        except Exception as ex:
            return False, f"NODE_LOG_JSON_PARSE_ERROR_{type(ex).__name__}", {"raw": content[:100], "healthy": False}

        if not isinstance(meta, dict):
            return False, "NODE_LOG_PAYLOAD_NOT_DICT", {"healthy": False}

        observed_epoch = meta.get("observed_epoch")
        if observed_epoch is None:
            return False, "NODE_LOG_MISSING_OBSERVED_EPOCH", meta

        if isinstance(observed_epoch, bool):
            return False, "NODE_LOG_OBSERVED_EPOCH_BOOL_INVALID", meta

        try:
            obs_epoch_f = float(observed_epoch)
        except (ValueError, TypeError):
            return False, "NODE_LOG_OBSERVED_EPOCH_NON_NUMERIC", meta

        if math.isnan(obs_epoch_f) or math.isinf(obs_epoch_f):
            return False, "NODE_LOG_OBSERVED_EPOCH_NON_FINITE", meta

        now_wall = time.time()
        if obs_epoch_f - now_wall > 0.5:
            return False, f"NODE_LOG_FUTURE_TIMESTAMP_diff={obs_epoch_f - now_wall:.3f}s", meta

        age_s = now_wall - obs_epoch_f
        if age_s > self.max_log_age_s:
            return False, f"NODE_LOG_STALE_AGE_{age_s:.2f}S_EXCEEDS_{self.max_log_age_s:.2f}S", {
                "age_s": round(age_s, 2),
                "threshold_s": self.max_log_age_s,
                "meta": meta,
            }

        # Check matched_lines typed valid
        matched_raw = meta.get("matched_lines", 0)
        if isinstance(matched_raw, bool):
            return False, "NODE_LOG_MATCHED_LINES_BOOL_INVALID", meta
        try:
            matched_f = float(matched_raw)
        except (ValueError, TypeError):
            return False, "NODE_LOG_MATCHED_LINES_NON_NUMERIC", meta
        if math.isnan(matched_f) or math.isinf(matched_f):
            return False, "NODE_LOG_MATCHED_LINES_NON_FINITE", meta
        matched_lines = int(matched_f)

        # Check sampled_lines typed valid
        sampled_raw = meta.get("sampled_lines", 0)
        if isinstance(sampled_raw, bool):
            return False, "NODE_LOG_SAMPLED_LINES_BOOL_INVALID", meta
        try:
            sampled_f = float(sampled_raw)
        except (ValueError, TypeError):
            return False, "NODE_LOG_SAMPLED_LINES_NON_NUMERIC", meta
        if math.isnan(sampled_f) or math.isinf(sampled_f):
            return False, "NODE_LOG_SAMPLED_LINES_NON_FINITE", meta

        if meta.get("disk_error") is True or meta.get("disk_usage_exceeded") is True:
            return False, "NODE_LOG_REPORTED_DISK_USAGE_EXCEEDED_85_PERCENT", meta

        if meta.get("source_error") is True:
            return False, f"NODE_LOG_SOURCE_ERROR_{meta.get('source_detail', 'unknown')}", meta

        if matched_lines > 0:
            return False, f"NODE_LOG_BEHIND_BACKLOG_MATCHES_{matched_lines}", meta

        if prefix != "OK":
            return False, f"NODE_LOG_PREFIX_NOT_OK_{prefix}", meta

        return True, f"LOG_OK_AGE_{age_s:.2f}S", {"age_s": round(age_s, 2), "meta": meta}

    def check_root_disk(self) -> Tuple[bool, float, float]:
        try:
            st = os.statvfs(self.disk_check_path)
            avail_ratio = st.f_bavail / st.f_blocks if st.f_blocks > 0 else 0.0
            usage_ratio = 1.0 - avail_ratio
            passed = avail_ratio > self.disk_min_avail_ratio
            return passed, avail_ratio, usage_ratio
        except Exception:
            return False, 0.0, 1.0

    def evaluate(self) -> Dict[str, Any]:
        """Evaluates node health with zero external feed comparison."""
        t_mono = time.monotonic()
        t_wall = time.time()

        # 1. P4 Check
        p4_paused = bool(self.pause_file and os.path.exists(self.pause_file))

        # 2. Disk Check
        disk_ok, avail_ratio, usage_ratio = self.check_root_disk()

        # 3. Log Summary Guard Check
        log_healthy, log_reason, log_data = self.check_log_file()

        # 4. Observation Freshness Check
        has_obs = self.last_node_obs is not None
        obs = self.last_node_obs

        # Calculate arrival age
        if has_obs and obs is not None:
            arrival_age_mono = t_mono - obs.recv_mono
            arrival_age_wall = t_wall - obs.recv_wall
            fresh = (arrival_age_mono <= self.freshness_threshold_s)
            diff_freshness = round(arrival_age_mono - self.freshness_threshold_s, 3)
        else:
            arrival_age_mono = None
            arrival_age_wall = None
            fresh = False
            diff_freshness = None

        # Build dynamic status and verdict reason from variables (Rules 1 & 2)
        is_degenerate = not has_obs or len(self.observations) == 0
        fail_closed = False
        healthy = False
        status = "INIT"
        reasons: List[str] = []

        if p4_paused:
            healthy = False
            fail_closed = True
            status = "P4_PAUSED"
            reasons.append("p4_marker_exists=True")
        elif not disk_ok:
            healthy = False
            fail_closed = True
            status = "ROOT_DISK_USAGE_EXCEEDED"
            reasons.append(f"root_usage_ratio={usage_ratio:.3f}>0.850_avail_ratio={avail_ratio:.3f}<=0.150")
        elif not log_healthy:
            healthy = False
            fail_closed = True
            status = f"NODE_LOG_FAIL_{log_reason}"
            reasons.append(f"log_guard_failed_{log_reason}")
        elif not self.node_connected:
            healthy = False
            fail_closed = True
            status = "NODE_WS_DISCONNECTED"
            reasons.append("node_ws_connected=False")
        elif is_degenerate:
            healthy = False
            fail_closed = True
            status = "DEGENERATE_NO_OBSERVATIONS"
            reasons.append("observations_count=0")
        elif not fresh:
            healthy = False
            fail_closed = True
            status = "NODE_STALE_OR_DISCONNECTED"
            reasons.append(f"arrival_age_mono={arrival_age_mono:.3f}s>limit={self.freshness_threshold_s:.3f}s_diff={diff_freshness:+.3f}s")
        else:
            healthy = True
            fail_closed = False
            status = "HEALTHY_NODE_ONLY"
            reasons.append(
                f"arrival_age_mono={arrival_age_mono:.3f}s<=limit={self.freshness_threshold_s:.3f}s_diff={diff_freshness:+.3f}s"
            )
            reasons.append(f"log_status={log_reason}")
            reasons.append(f"disk_usage={usage_ratio:.3f}<=0.850")

        verdict_reason = "; ".join(reasons)

        # Assemble limitation statements dynamically from operational variables
        limitations = [
            f"mode=NODE_ONLY_WITH_LOG_GUARD",
            f"official_feed_direct_connection=STRICTLY_BANNED_BY_PROTOCOL_ORDER_20261008",
            f"feed_relative_lag_measured=FALSE_NONE_UNAVAILABLE_WITHOUT_FEED",
            f"node_freshness_enforced_strictly_under={self.freshness_threshold_s:.2f}s",
            f"nitro_log_guard_enforced_with_max_age={self.max_log_age_s:.1f}s",
        ]

        payload: Dict[str, Any] = {
            "mode": "NODE_ONLY_WITH_LOG_GUARD",
            "timestamp_wall": t_wall,
            "timestamp_monotonic": t_mono,
            "healthy": healthy,
            "fail_closed": fail_closed,
            "status": status,
            "verdict_reason": verdict_reason,
            "feed_relative_lag": None,
            "raw_metrics": {
                "node_head_number": None if not obs else obs.node_head,
                "node_head_hash": None if not obs else obs.block_hash,
                "node_parent_hash": None if not obs else obs.parent_hash,
                "node_block_timestamp": None if not obs else obs.block_timestamp,
                "node_receive_wall_ts": None if not obs else obs.recv_wall,
                "node_receive_mono_ts": None if not obs else obs.recv_mono,
                "node_arrival_age_s": None if arrival_age_mono is None else round(arrival_age_mono, 3),
                "node_freshness_threshold_s": self.freshness_threshold_s,
                "total_headers_received": self.total_frames_received,
                "invalid_frames_count": self.invalid_frames_count,
                "reorg_count": self.reorg_count,
                "last_reorg_details": self.last_reorg_details,
                "disk_usage_ratio": round(usage_ratio, 4),
                "disk_avail_ratio": round(avail_ratio, 4),
            },
            "log_guard": {
                "configured_path": self.node_log_file,
                "healthy": log_healthy,
                "reason": log_reason,
                "data": log_data,
            },
            "p4_pause_detected": p4_paused,
            "degeneration": {
                "is_degenerate": is_degenerate,
                "reasons": ["no_node_newhead_observations_yet"] if is_degenerate else [],
            },
            "limitations": limitations,
        }
        return payload

    def write_health_file(self, out_file: str, payload: Dict[str, Any]) -> None:
        p = os.path.abspath(out_file)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        tmp = f"{p}.tmp.{os.getpid()}"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2)
            f.write("\n")
        os.replace(tmp, p)


async def run_node_ws_consumer(
    node_ws_url: str,
    observer: NodeOnlyHealthObserver,
    stop_event: asyncio.Event,
) -> None:
    try:
        import websockets
    except ImportError:
        raise RuntimeError("websockets_library_missing")

    while not stop_event.is_set():
        try:
            async with websockets.connect(
                node_ws_url,
                additional_headers={"User-Agent": "nodeonly-health-watch"},
                open_timeout=5.0,
            ) as ws:
                observer.node_connected = True
                sub_payload = json.dumps({
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "eth_subscribe",
                    "params": ["newHeads"],
                })
                await ws.send(sub_payload)
                while not stop_event.is_set():
                    try:
                        msg = await asyncio.wait_for(ws.recv(), timeout=0.5)
                        observer.record_node_frame(msg)
                    except asyncio.TimeoutError:
                        continue
        except Exception:
            observer.node_connected = False
            if stop_event.is_set():
                break
            await asyncio.sleep(0.2)


async def run_periodic_evaluator(
    out_file: str,
    observer: NodeOnlyHealthObserver,
    stop_event: asyncio.Event,
    eval_interval_s: float = 0.1,
) -> None:
    while not stop_event.is_set():
        if observer.pause_file and os.path.exists(observer.pause_file):
            eval_res = observer.evaluate()
            observer.write_health_file(out_file, eval_res)
            stop_event.set()
            break

        eval_res = observer.evaluate()
        observer.write_health_file(out_file, eval_res)
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=eval_interval_s)
        except asyncio.TimeoutError:
            pass


async def run_driver(
    node_ws: str,
    out_file: str,
    observer: NodeOnlyHealthObserver,
    eval_interval_s: float = 0.1,
    stop_event: Optional[asyncio.Event] = None,
) -> None:
    if stop_event is None:
        stop_event = asyncio.Event()

    tasks = [
        asyncio.create_task(run_node_ws_consumer(node_ws, observer, stop_event)),
        asyncio.create_task(run_periodic_evaluator(out_file, observer, stop_event, eval_interval_s)),
    ]
    try:
        await asyncio.gather(*tasks)
    except asyncio.CancelledError:
        stop_event.set()
        for t in tasks:
            t.cancel()


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="nodeonly_health_watch: Read-only node health observer")
    p.add_argument("--node-ws", default="ws://127.0.0.1:8548", help="Local node WebSocket endpoint")
    p.add_argument("--out-file", default="health.json", help="Output health state JSON file")
    p.add_argument("--node-log-file", default=None, help="Path to node_log_flags summary file")
    p.add_argument("--pause-file", default="/data/census_work/P4_WINDOW", help="P4 pause flag path")
    p.add_argument("--disk-check-path", default="/", help="Path to check disk filesystem statistics")
    p.add_argument("--disk-min-avail-ratio", type=float, default=0.15, help="Minimum disk free ratio (default 0.15 for 85% limit)")
    p.add_argument("--freshness-threshold-s", type=float, default=1.0, help="Max acceptable head arrival age (<=1.0s)")
    p.add_argument("--max-log-age-s", type=float, default=30.0, help="Max acceptable age for log summary")
    p.add_argument("--eval-interval-s", type=float, default=0.1, help="Evaluation and write interval seconds")
    return p.parse_args()


def main() -> int:
    args = parse_args()
    validate_node_url(args.node_ws)

    observer = NodeOnlyHealthObserver(
        node_ws_url=args.node_ws,
        node_log_file=args.node_log_file,
        pause_file=args.pause_file,
        freshness_threshold_s=args.freshness_threshold_s,
        max_log_age_s=args.max_log_age_s,
        disk_min_avail_ratio=args.disk_min_avail_ratio,
        disk_check_path=args.disk_check_path,
    )

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    try:
        loop.run_until_complete(
            run_driver(
                node_ws=args.node_ws,
                out_file=args.out_file,
                observer=observer,
                eval_interval_s=args.eval_interval_s,
            )
        )
    except KeyboardInterrupt:
        pass
    finally:
        loop.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
