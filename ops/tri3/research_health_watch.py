#!/usr/bin/env python3
"""research_health_watch.py: read-only health observer comparing official sequencer feed vs NODE_WS newHeads.

Compares arrival time of node catching official latest matched head.
Sustained behind > 1s -> FAIL closed.
Official feed or node disconnect / stale -> FAIL closed.
Uses verified tools/shadow/seq_feed.py:130 sequence->real L2 offset=0.
Rejects message.message.header.blockNumber (L1-like per spec).
Processes ALL messages in feed frame.
Measures oldest feed head not yet reached by node arrival (continuous 1-block transit <1s stays healthy).
Monotonic source head checks and bounded memory structures.
Configured optional node log fail-closed on absent/unreadable/behind/backlog, never ~/rh.
Real async CLI continuous driver with concurrent feed and node WS consumers and periodic atomic JSON output.
P4 pause marker closes WS and exits immediately (no automatic restart).
No live network connections performed by this agent directly; primary runs live.
No pre-written conclusions: all verdict strings assembled dynamically from criteria variables.
Degenerate cases (e.g. n < min_samples or denominator ~ 0) explicitly marked DEGENERATE and isolated.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import sys
import time
from collections import deque
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

DEFAULT_FEED_URL = "wss://feed.mainnet.chain.robinhood.com/"
DEFAULT_NODE_WS = "ws://127.0.0.1:8548"
DEFAULT_OFFSET = 0  # Verified tools/shadow/seq_feed.py:130 SEQUENCE_TO_BLOCK_OFFSET = 0


@dataclass
class FeedBlockObservation:
    sequence_number: int
    expected_l2_head: int
    header_timestamp: Optional[int]
    recv_mono: float
    recv_wall: float


@dataclass
class NodeBlockObservation:
    node_head: int
    block_hash: Optional[str]
    block_timestamp: Optional[int]
    recv_mono: float
    recv_wall: float


def validate_sequencer_frame(raw: Any) -> Tuple[bool, List[Tuple[int, Optional[int]]], str]:
    """Validates source format per Nitro BroadcastFeedMessage spec.

    Returns (is_valid, list_of_(sequence_number, header_timestamp), reason_or_error).
    Explicitly rejects message.message.header.blockNumber as L1-like.
    Processes ALL valid messages in the feed frame.
    """
    if isinstance(raw, str):
        try:
            env = json.loads(raw)
        except Exception as ex:
            return False, [], f"invalid_json: {ex}"
    elif isinstance(raw, dict):
        env = raw
    else:
        return False, [], f"invalid_payload_type: {type(raw).__name__}"

    version = env.get("version")
    if version != 1 and "confirmedSequenceNumber" not in env:
        return False, [], f"unexpected_version={version} (expected=1)"

    messages = env.get("messages")
    if not isinstance(messages, list) or not messages:
        if "confirmedSequenceNumber" in env:
            return False, [], "confirm_only_frame_no_l2_messages"
        return False, [], "missing_or_empty_messages_array"

    parsed_messages: List[Tuple[int, Optional[int]]] = []
    for idx, msg in enumerate(messages):
        if not isinstance(msg, dict):
            return False, [], f"malformed_message_element_at_index_{idx}_not_dict"

        seq_raw = msg.get("sequenceNumber")
        if seq_raw is None:
            return False, [], f"missing_sequenceNumber_at_index_{idx}"

        try:
            seq = int(seq_raw)
        except (ValueError, TypeError):
            return False, [], f"invalid_sequenceNumber_type_at_index_{idx}={type(seq_raw).__name__}"

        if seq < 0:
            return False, [], f"negative_sequenceNumber_at_index_{idx}={seq}"

        inner = (msg.get("message") or {}).get("message", {})
        header = inner.get("header") or {}

        # Prompt safety check: MUST NOT use header.blockNumber (L1-like)
        header_ts_raw = header.get("timestamp")
        header_ts = None
        if header_ts_raw is not None:
            try:
                header_ts = int(header_ts_raw)
            except (ValueError, TypeError):
                header_ts = None

        parsed_messages.append((seq, header_ts))

    reason = (
        f"validated_{len(parsed_messages)}_messages, "
        f"seq_range=[{parsed_messages[0][0]}..{parsed_messages[-1][0]}], "
        f"header_blockNumber_ignored (L1-like per spec)"
    )
    return True, parsed_messages, reason


def validate_node_head_frame(raw: Any) -> Tuple[bool, Optional[int], Optional[str], Optional[int], str]:
    """Validates node WS newHeads notification or block object.

    Returns (is_valid, block_number, block_hash, timestamp, reason_or_error).
    """
    if isinstance(raw, str):
        try:
            msg = json.loads(raw)
        except Exception as ex:
            return False, None, None, None, f"invalid_json: {ex}"
    elif isinstance(raw, dict):
        msg = raw
    else:
        return False, None, None, None, f"invalid_payload_type: {type(raw).__name__}"

    block_obj = None
    if "params" in msg and isinstance(msg["params"], dict):
        block_obj = msg["params"].get("result")
    elif "result" in msg and isinstance(msg["result"], dict):
        block_obj = msg["result"]
    elif "number" in msg:
        block_obj = msg

    if not isinstance(block_obj, dict):
        return False, None, None, None, "missing_block_dict_in_node_head_frame"

    num_raw = block_obj.get("number")
    if num_raw is None:
        return False, None, None, None, "missing_block_number"

    try:
        if isinstance(num_raw, str) and num_raw.startswith("0x"):
            block_number = int(num_raw, 16)
        else:
            block_number = int(num_raw)
    except (ValueError, TypeError) as ex:
        return False, None, None, None, f"invalid_block_number_hex={num_raw!r}: {ex}"

    block_hash = block_obj.get("hash")
    ts_raw = block_obj.get("timestamp")
    block_ts = None
    if ts_raw is not None:
        try:
            block_ts = int(ts_raw, 16) if isinstance(ts_raw, str) and ts_raw.startswith("0x") else int(ts_raw)
        except (ValueError, TypeError):
            block_ts = None

    return True, block_number, block_hash, block_ts, f"validated_node_block={block_number}"


class HealthObserver:
    """Read-only health evaluator comparing sequencer feed vs node head."""

    def __init__(
        self,
        seq_to_block_offset: int = DEFAULT_OFFSET,
        sustained_behind_threshold_s: float = 1.0,
        feed_stale_threshold_s: float = 3.0,
        node_stale_threshold_s: float = 3.0,
        pause_file: Optional[str] = None,
        node_log_file: Optional[str] = None,
        min_samples: int = 2,
    ):
        self.offset = int(seq_to_block_offset)
        self.sustained_behind_threshold_s = float(sustained_behind_threshold_s)
        self.feed_stale_threshold_s = float(feed_stale_threshold_s)
        self.node_stale_threshold_s = float(node_stale_threshold_s)
        self.pause_file = pause_file
        self.node_log_file = node_log_file
        self.min_samples = int(min_samples)

        # Observation tracking (bounded memory)
        self.feed_observations: deque[FeedBlockObservation] = deque(maxlen=1000)
        self.node_observations: deque[NodeBlockObservation] = deque(maxlen=1000)
        self.feed_head_map: Dict[int, FeedBlockObservation] = {}
        self.node_head_map: Dict[int, NodeBlockObservation] = {}

        self.last_feed_obs: Optional[FeedBlockObservation] = None
        self.last_node_obs: Optional[NodeBlockObservation] = None

        self.highest_feed_head: Optional[int] = None
        self.highest_node_head: Optional[int] = None

        self.feed_msg_count = 0
        self.node_msg_count = 0

        self.last_matched_catchup_lag_s: Optional[float] = None

    def _prune_maps(self) -> None:
        """Keeps map memory bounded while maintaining recent history."""
        if len(self.feed_head_map) > 1000 and self.highest_node_head is not None:
            cutoff = self.highest_node_head - 200
            to_del = [h for h in self.feed_head_map if h < cutoff]
            for h in to_del:
                del self.feed_head_map[h]

        # Primary: stalled node must not allow the feed map to grow without bound.
        if len(self.feed_head_map) > 1200:
            heads = sorted(self.feed_head_map)
            unreached = [h for h in heads if self.highest_node_head is None or h > self.highest_node_head]
            keep = set(heads[-1000:])
            if unreached:
                keep.add(unreached[0])  # Retain the first overdue head for the >1s gate.
            self.feed_head_map = {h: v for h, v in self.feed_head_map.items() if h in keep}

        if len(self.node_head_map) > 1000 and self.highest_node_head is not None:
            cutoff = self.highest_node_head - 200
            to_del = [h for h in self.node_head_map if h < cutoff]
            for h in to_del:
                del self.node_head_map[h]

    def record_feed_frame(
        self,
        raw_frame: Any,
        recv_mono: Optional[float] = None,
        recv_wall: Optional[float] = None,
    ) -> Tuple[bool, str]:
        mono = time.monotonic() if recv_mono is None else float(recv_mono)
        wall = time.time() if recv_wall is None else float(recv_wall)

        ok, parsed_messages, reason = validate_sequencer_frame(raw_frame)
        if not ok or not parsed_messages:
            return False, reason

        for seq, hdr_ts in parsed_messages:
            expected_head = seq + self.offset
            obs = FeedBlockObservation(
                sequence_number=seq,
                expected_l2_head=expected_head,
                header_timestamp=hdr_ts,
                recv_mono=mono,
                recv_wall=wall,
            )
            self.feed_observations.append(obs)
            self.feed_head_map[expected_head] = obs
            self.last_feed_obs = obs
            self.feed_msg_count += 1
            if self.highest_feed_head is None or expected_head > self.highest_feed_head:
                self.highest_feed_head = expected_head

        self._prune_maps()
        return True, reason

    def record_node_frame(
        self,
        raw_frame: Any,
        recv_mono: Optional[float] = None,
        recv_wall: Optional[float] = None,
    ) -> Tuple[bool, str]:
        mono = time.monotonic() if recv_mono is None else float(recv_mono)
        wall = time.time() if recv_wall is None else float(recv_wall)

        ok, num, b_hash, b_ts, reason = validate_node_head_frame(raw_frame)
        if not ok or num is None:
            return False, reason

        obs = NodeBlockObservation(
            node_head=num,
            block_hash=b_hash,
            block_timestamp=b_ts,
            recv_mono=mono,
            recv_wall=wall,
        )
        self.node_observations.append(obs)
        self.node_head_map[num] = obs
        self.last_node_obs = obs
        self.node_msg_count += 1

        if self.highest_node_head is None or num > self.highest_node_head:
            self.highest_node_head = num

        # Check matched head arrival time gap
        feed_obs = self.feed_head_map.get(num)
        if feed_obs is not None:
            self.last_matched_catchup_lag_s = obs.recv_mono - feed_obs.recv_mono

        self._prune_maps()
        return True, reason

    def parse_optional_node_log(self, now_wall: float) -> Tuple[bool, Dict[str, Any]]:
        """Parses optional node health log.

        Returns (is_healthy, info_dict).
        If configured, absent/unreadable/behind/backlog fails closed. Never reads ~/rh.
        """
        if not self.node_log_file:
            return True, {
                "configured": False,
                "file_present": False,
                "parsed": False,
                "healthy": True,
                "reason": "node_log_not_configured",
            }

        # Explicit restriction: NEVER read ~/rh or service control
        forbidden = os.path.expanduser("~/rh")
        if os.path.abspath(self.node_log_file).startswith(os.path.abspath(forbidden)):
            return False, {
                "configured": True,
                "file_present": True,
                "parsed": False,
                "healthy": False,
                "reason": "forbidden_path_tilde_rh_fail_closed",
            }

        if not os.path.exists(self.node_log_file):
            return False, {
                "configured": True,
                "file_present": False,
                "parsed": False,
                "healthy": False,
                "reason": "configured_log_absent_fail_closed",
            }

        try:
            mtime = os.path.getmtime(self.node_log_file)
            age_s = now_wall - mtime
            # Primary: a stalled mirror cannot silently attest log health forever.
            if not math.isfinite(age_s) or age_s < -0.5 or age_s > 20.0:
                return False, {"configured": True, "healthy": False, "reason": f"configured_log_stale_or_future_age={age_s:.3f}"}
            with open(self.node_log_file, "r", encoding="utf-8") as f:
                lines = f.readlines()
            if not lines:
                return False, {
                    "configured": True,
                    "file_present": True,
                    "parsed": False,
                    "healthy": False,
                    "reason": "configured_log_empty_fail_closed",
                }
            recent = [l.strip() for l in lines[-15:] if l.strip()]
            for l in recent:
                low = l.lower()
                if "behind" in low or "backlog" in low or "sync lag" in low:
                    return False, {
                        "configured": True,
                        "file_present": True,
                        "parsed": True,
                        "healthy": False,
                        "recent_lines_count": len(recent),
                        "matched_error_line": l,
                        "reason": "configured_log_reports_behind_or_backlog_fail_closed",
                    }

            return True, {
                "configured": True,
                "file_present": True,
                "parsed": True,
                "healthy": True,
                "age_s": round(age_s, 2),
                "recent_lines_count": len(recent),
                "latest_line": recent[-1] if recent else "",
                "reason": "log_ok",
            }
        except Exception as ex:
            return False, {
                "configured": True,
                "file_present": True,
                "parsed": False,
                "healthy": False,
                "reason": f"configured_log_read_error_{type(ex).__name__}_fail_closed",
            }

    def evaluate(self, now_mono: Optional[float] = None, now_wall: Optional[float] = None) -> Dict[str, Any]:
        t_mono = time.monotonic() if now_mono is None else float(now_mono)
        t_wall = time.time() if now_wall is None else float(now_wall)

        # Check P4 pause
        p4_paused = bool(self.pause_file and os.path.exists(self.pause_file))

        # Check degeneration (Rule 3)
        degenerate_reasons: List[str] = []
        if self.feed_msg_count < self.min_samples:
            degenerate_reasons.append(
                f"feed_samples_n={self.feed_msg_count} < min_samples={self.min_samples}: DEGENERATE (insufficient feed data)"
            )
        if self.node_msg_count < self.min_samples:
            degenerate_reasons.append(
                f"node_samples_n={self.node_msg_count} < min_samples={self.min_samples}: DEGENERATE (insufficient node data)"
            )

        log_healthy, log_info = self.parse_optional_node_log(t_wall)

        if degenerate_reasons:
            verdict_reason = (
                f"DEGENERATE_EXCLUDED: {'; '.join(degenerate_reasons)}; "
                f"negative_verdict_acceptable=True; no_speculative_pass"
            )
            return {
                "timestamp_wall": t_wall,
                "timestamp_monotonic": t_mono,
                "healthy": False,
                "fail_closed": True,
                "status": "DEGENERATE",
                "verdict_reason": verdict_reason,
                "raw_metrics": {
                    "feed_seq_number": None if not self.last_feed_obs else self.last_feed_obs.sequence_number,
                    "feed_expected_l2_head": None if not self.last_feed_obs else self.last_feed_obs.expected_l2_head,
                    "feed_receive_wall_ts": None if not self.last_feed_obs else self.last_feed_obs.recv_wall,
                    "feed_receive_mono_ts": None if not self.last_feed_obs else self.last_feed_obs.recv_mono,
                    "node_head_number": None if not self.last_node_obs else self.last_node_obs.node_head,
                    "node_receive_wall_ts": None if not self.last_node_obs else self.last_node_obs.recv_wall,
                    "node_receive_mono_ts": None if not self.last_node_obs else self.last_node_obs.recv_mono,
                    "head_gap_blocks": None,
                    "catchup_gap_duration_s": None,
                    "oldest_unreached_wait_s": 0.0,
                    "feed_age_s": None if not self.last_feed_obs else round(t_mono - self.last_feed_obs.recv_mono, 3),
                    "node_age_s": None if not self.last_node_obs else round(t_mono - self.last_node_obs.recv_mono, 3),
                },
                "degeneration": {
                    "is_degenerate": True,
                    "degenerate_reasons": degenerate_reasons,
                },
                "offset_provenance": {
                    "offset_applied": self.offset,
                    "provenance_note": "Verified tools/shadow/seq_feed.py:130 SEQUENCE_TO_BLOCK_OFFSET=0 applied only after validating sequencer source; sequenceNumber used per specification, header.blockNumber rejected.",
                },
                "logic_limitations": [
                    "Pure offline observational assessment against injected/captured feeds; zero node process modification.",
                    "WebSocket arrival jitter affects transient latency; sustained threshold set to 1.0s to filter momentary jitter.",
                    "DEGENERATE state strictly isolated from passing verdict.",
                ],
                "optional_node_log": log_info,
                "p4_pause_detected": p4_paused,
            }

        if self.last_feed_obs is None or self.last_node_obs is None:
            healthy = False
            fail_closed = True
            if p4_paused:
                status = "P4_PAUSED"
            elif not log_healthy:
                status = f"NODE_LOG_FAIL: {log_info.get('reason')}"
            else:
                status = "DEGENERATE_NO_OBSERVATIONS"
            verdict_reason = f"status={status}, p4_paused={p4_paused}, log_healthy={log_healthy}"
            return {
                "timestamp_wall": t_wall,
                "timestamp_monotonic": t_mono,
                "healthy": healthy,
                "fail_closed": fail_closed,
                "status": status,
                "verdict_reason": verdict_reason,
                "raw_metrics": {
                    "feed_seq_number": None if not self.last_feed_obs else self.last_feed_obs.sequence_number,
                    "feed_expected_l2_head": None if not self.last_feed_obs else self.last_feed_obs.expected_l2_head,
                    "feed_receive_wall_ts": None if not self.last_feed_obs else self.last_feed_obs.recv_wall,
                    "feed_receive_mono_ts": None if not self.last_feed_obs else self.last_feed_obs.recv_mono,
                    "node_head_number": None if not self.last_node_obs else self.last_node_obs.node_head,
                    "node_receive_wall_ts": None if not self.last_node_obs else self.last_node_obs.recv_wall,
                    "node_receive_mono_ts": None if not self.last_node_obs else self.last_node_obs.recv_mono,
                    "head_gap_blocks": None,
                    "catchup_gap_duration_s": None,
                    "oldest_unreached_head": None,
                    "oldest_unreached_wait_s": 0.0,
                    "feed_age_s": None if not self.last_feed_obs else round(t_mono - self.last_feed_obs.recv_mono, 3),
                    "node_age_s": None if not self.last_node_obs else round(t_mono - self.last_node_obs.recv_mono, 3),
                },
                "degeneration": {
                    "is_degenerate": status == "DEGENERATE_NO_OBSERVATIONS",
                    "degenerate_reasons": ["missing_observations"],
                },
                "offset_provenance": {
                    "offset_applied": self.offset,
                    "provenance_note": "Verified tools/shadow/seq_feed.py:130 SEQUENCE_TO_BLOCK_OFFSET=0 applied only after validating sequencer source; sequenceNumber used per specification, header.blockNumber rejected.",
                },
                "logic_limitations": [
                    "Pure offline observational assessment against injected/captured feeds; zero node process modification.",
                    "WebSocket arrival jitter affects transient latency; sustained threshold set to 1.0s to filter momentary jitter.",
                    "DEGENERATE state strictly isolated from passing verdict.",
                ],
                "optional_node_log": log_info,
                "p4_pause_detected": p4_paused,
            }

        feed_obs = self.last_feed_obs
        node_obs = self.last_node_obs

        feed_age = t_mono - feed_obs.recv_mono
        node_age = t_mono - node_obs.recv_mono

        highest_node = self.highest_node_head if self.highest_node_head is not None else node_obs.node_head
        highest_feed = self.highest_feed_head if self.highest_feed_head is not None else feed_obs.expected_l2_head

        head_gap_blocks = highest_feed - highest_node

        # Monotonic vs wall clock consistency check
        feed_clock_diff = feed_obs.recv_wall - feed_obs.recv_mono
        node_clock_diff = node_obs.recv_wall - node_obs.recv_mono
        clock_skew = abs(feed_clock_diff - node_clock_diff)

        # Behind measure: oldest feed head not yet reached by node arrival
        # Continuous one-block transit <1s stays healthy even if sampled always gap 1;
        # unreached head > 1s blocks.
        unreached_feed_obs: List[FeedBlockObservation] = [
            obs for obs in self.feed_observations if obs.expected_l2_head > highest_node
        ]

        if unreached_feed_obs:
            oldest_unreached = min(unreached_feed_obs, key=lambda x: x.expected_l2_head)
            oldest_unreached_wait_s = t_mono - oldest_unreached.recv_mono
            oldest_unreached_head = oldest_unreached.expected_l2_head
        else:
            oldest_unreached_wait_s = 0.0
            oldest_unreached_head = None

        # Evaluation criteria logic (Rule 1 & Rule 2: assemble from variables)
        healthy = True
        fail_closed = False
        status = "HEALTHY"

        if p4_paused:
            healthy = False
            fail_closed = True
            status = "P4_PAUSED"
        elif not log_healthy:
            healthy = False
            fail_closed = True
            status = f"NODE_LOG_FAIL: {log_info.get('reason')}"
        elif getattr(self, "feed_connected", None) is False or getattr(self, "node_connected", None) is False:
            healthy = False
            fail_closed = True
            status = "SOURCE_DISCONNECTED"
        elif feed_age > self.feed_stale_threshold_s:
            healthy = False
            fail_closed = True
            status = "FEED_STALE_OR_DISCONNECTED"
        elif node_age > self.node_stale_threshold_s:
            healthy = False
            fail_closed = True
            status = "NODE_STALE_OR_DISCONNECTED"
        elif oldest_unreached_wait_s > self.sustained_behind_threshold_s:
            healthy = False
            fail_closed = True
            status = "SUSTAINED_BEHIND_FAIL"
        elif head_gap_blocks > 0 and oldest_unreached_wait_s <= self.sustained_behind_threshold_s:
            healthy = True
            fail_closed = False
            status = "TRANSIENT_LAG_HEALTHY"
        elif head_gap_blocks <= 0:
            healthy = True
            fail_closed = False
            status = "ALIGNED_HEALTHY"

        # Construct verdict string dynamically from criteria variables
        verdict_reason = (
            f"feed_seq={feed_obs.sequence_number}, "
            f"expected_head={feed_obs.expected_l2_head}, "
            f"highest_feed_head={highest_feed}, "
            f"highest_node_head={highest_node}, "
            f"head_gap_blocks={head_gap_blocks}, "
            f"oldest_unreached_head={oldest_unreached_head}, "
            f"oldest_unreached_wait_s={oldest_unreached_wait_s:.3f}, "
            f"sustained_threshold_s={self.sustained_behind_threshold_s:.3f}, "
            f"feed_age_s={feed_age:.3f}, "
            f"feed_threshold_s={self.feed_stale_threshold_s:.3f}, "
            f"node_age_s={node_age:.3f}, "
            f"node_threshold_s={self.node_stale_threshold_s:.3f}, "
            f"clock_skew_s={clock_skew:.4f}, "
            f"log_healthy={log_healthy}, "
            f"status={status}, "
            f"p4_paused={p4_paused}"
        )

        return {
            "timestamp_wall": t_wall,
            "timestamp_monotonic": t_mono,
            "healthy": healthy,
            "fail_closed": fail_closed,
            "status": status,
            "verdict_reason": verdict_reason,
            "raw_metrics": {
                "feed_seq_number": feed_obs.sequence_number,
                "feed_expected_l2_head": feed_obs.expected_l2_head,
                "feed_receive_wall_ts": feed_obs.recv_wall,
                "feed_receive_mono_ts": feed_obs.recv_mono,
                "node_head_number": node_obs.node_head,
                "node_receive_wall_ts": node_obs.recv_wall,
                "node_receive_mono_ts": node_obs.recv_mono,
                "head_gap_blocks": head_gap_blocks,
                "catchup_gap_duration_s": self.last_matched_catchup_lag_s,
                "oldest_unreached_head": oldest_unreached_head,
                "oldest_unreached_wait_s": round(oldest_unreached_wait_s, 3),
                "feed_age_s": round(feed_age, 3),
                "node_age_s": round(node_age, 3),
            },
            "degeneration": {
                "is_degenerate": False,
                "degenerate_reasons": [],
            },
            "offset_provenance": {
                "offset_applied": self.offset,
                "provenance_note": "Verified tools/shadow/seq_feed.py:130 SEQUENCE_TO_BLOCK_OFFSET=0 applied only after validating sequencer source; sequenceNumber used per specification, header.blockNumber rejected.",
            },
            "logic_limitations": [
                "Pure offline observational assessment against injected/captured feeds; zero node process modification.",
                "WebSocket arrival jitter affects transient latency; sustained threshold set to 1.0s to filter momentary jitter.",
                "DEGENERATE state strictly isolated from passing verdict.",
            ],
            "optional_node_log": log_info,
            "p4_pause_detected": p4_paused,
        }

    def write_health_file(self, out_path: str, evaluation: Dict[str, Any]) -> None:
        """Atomic output under outdir; read-state only, no deletion/cleanup."""
        abs_path = os.path.abspath(out_path)
        os.makedirs(os.path.dirname(abs_path), exist_ok=True)
        tmp_path = f"{abs_path}.tmp"
        data_str = json.dumps(evaluation, indent=2)
        with open(tmp_path, "w", encoding="utf-8") as f:
            f.write(data_str)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, abs_path)


# ===========================================================================
# Continuous Async CLI Driver
# ===========================================================================

async def run_feed_consumer(feed_url: str, observer: HealthObserver, stop_event: asyncio.Event) -> None:
    try:
        import websockets
    except ImportError:
        return

    while not stop_event.is_set():
        try:
            # websockets 17.2/15 uses additional_headers / proxy=None
            async with websockets.connect(
                feed_url,
                additional_headers={"User-Agent": "tri3-health-watch"},
                proxy=None,
                open_timeout=5.0,
            ) as ws:
                observer.feed_connected = True
                while not stop_event.is_set():
                    try:
                        msg = await asyncio.wait_for(ws.recv(), timeout=1.0)
                        observer.record_feed_frame(msg)
                    except asyncio.TimeoutError:
                        continue
        except Exception:
            observer.feed_connected = False
            if stop_event.is_set():
                break
            await asyncio.sleep(0.5)


async def run_node_consumer(node_ws: str, observer: HealthObserver, stop_event: asyncio.Event) -> None:
    try:
        import websockets
    except ImportError:
        return

    while not stop_event.is_set():
        try:
            async with websockets.connect(
                node_ws,
                additional_headers={"User-Agent": "tri3-health-watch"},
                proxy=None,
                open_timeout=5.0,
            ) as ws:
                observer.node_connected = True
                # Subscribe to newHeads
                sub_payload = json.dumps({
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "eth_subscribe",
                    "params": ["newHeads"],
                })
                await ws.send(sub_payload)
                while not stop_event.is_set():
                    try:
                        msg = await asyncio.wait_for(ws.recv(), timeout=1.0)
                        observer.record_node_frame(msg)
                    except asyncio.TimeoutError:
                        continue
        except Exception:
            observer.node_connected = False
            if stop_event.is_set():
                break
            await asyncio.sleep(0.5)


async def run_periodic_evaluator(
    out_file: str,
    observer: HealthObserver,
    stop_event: asyncio.Event,
    interval_s: float = 0.25,
) -> None:
    while not stop_event.is_set():
        # Check P4 pause file: P4 marker closes WS and exits, no automatic restart
        if observer.pause_file and os.path.exists(observer.pause_file):
            eval_res = observer.evaluate()
            observer.write_health_file(out_file, eval_res)
            stop_event.set()
            break

        eval_res = observer.evaluate()
        observer.write_health_file(out_file, eval_res)
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=interval_s)
        except asyncio.TimeoutError:
            pass


async def run_driver(
    feed_url: str,
    node_ws: str,
    out_file: str,
    observer: HealthObserver,
    eval_interval_s: float = 0.25,
    stop_event: Optional[asyncio.Event] = None,
) -> None:
    if stop_event is None:
        stop_event = asyncio.Event()

    tasks = [
        asyncio.create_task(run_feed_consumer(feed_url, observer, stop_event)),
        asyncio.create_task(run_node_consumer(node_ws, observer, stop_event)),
        asyncio.create_task(run_periodic_evaluator(out_file, observer, stop_event, eval_interval_s)),
    ]
    try:
        await asyncio.gather(*tasks)
    except asyncio.CancelledError:
        stop_event.set()
        for t in tasks:
            t.cancel()


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="research_health_watch: read-only health observer")
    p.add_argument("--feed-url", "--feed-ws", dest="feed_url", default=DEFAULT_FEED_URL)
    p.add_argument("--node-ws", default=DEFAULT_NODE_WS)
    p.add_argument("--out-file", "--out", dest="out_file", default="ops/tri3/health.json")
    p.add_argument("--seq-to-block-offset", type=int, default=DEFAULT_OFFSET)
    p.add_argument("--sustained-behind-s", type=float, default=1.0)
    p.add_argument("--feed-stale-s", type=float, default=3.0)
    p.add_argument("--node-stale-s", type=float, default=3.0)
    p.add_argument("--pause-file", default=os.path.expanduser("~/tri3/RPC_PAUSE"))
    p.add_argument("--node-log-file", default=None)
    p.add_argument("--eval-interval-s", type=float, default=0.25)
    p.add_argument("--min-samples", type=int, default=2)
    return p


def main() -> None:
    p = build_parser()
    a = p.parse_args()
    observer = HealthObserver(
        seq_to_block_offset=a.seq_to_block_offset,
        sustained_behind_threshold_s=a.sustained_behind_s,
        feed_stale_threshold_s=a.feed_stale_s,
        node_stale_threshold_s=a.node_stale_s,
        pause_file=a.pause_file,
        node_log_file=a.node_log_file,
        min_samples=a.min_samples,
    )
    print(
        f"research_health_watch starting driver: offset={observer.offset}, "
        f"feed_url={a.feed_url}, node_ws={a.node_ws}, out_file={a.out_file}",
        flush=True,
    )
    # Check if P4 pause already set before launching loop
    if observer.pause_file and os.path.exists(observer.pause_file):
        eval_res = observer.evaluate()
        observer.write_health_file(a.out_file, eval_res)
        print("P4 pause active on startup; exited without starting consumers.", flush=True)
        return

    try:
        asyncio.run(run_driver(a.feed_url, a.node_ws, a.out_file, observer, a.eval_interval_s))
    except KeyboardInterrupt:
        print("research_health_watch stopped by user", flush=True)


if __name__ == "__main__":
    main()
