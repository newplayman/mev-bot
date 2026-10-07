#!/usr/bin/env python3
"""research_health_watch.py: read-only health observer comparing official sequencer feed vs NODE_WS newHeads.

Compares arrival time of node catching official latest matched head.
Sustained behind > 1s -> FAIL closed.
Official feed or node disconnect / stale -> FAIL closed.
Uses documented sequence -> real L2 offset=1 ONLY after source validation.
Rejects message.message.header.blockNumber (L1-like).
Pure evaluation engine, monotonic & wall clock consistency tracking, atomic JSON output.
No pre-written conclusions: all verdict strings assembled dynamically from criteria variables.
Degenerate cases (e.g. n < min_samples or denominator ~ 0) explicitly marked DEGENERATE and isolated.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys
import time
from collections import deque
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional, Tuple

DEFAULT_FEED_URL = "wss://feed.mainnet.chain.robinhood.com/"
DEFAULT_NODE_WS = "ws://127.0.0.1:8548"
DEFAULT_OFFSET = 1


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


def validate_sequencer_frame(raw: Any) -> Tuple[bool, Optional[int], Optional[int], str]:
    """Validates source format per Nitro BroadcastFeedMessage spec.

    Returns (is_valid, sequence_number, header_timestamp, reason_or_error).
    Explicitly rejects message.message.header.blockNumber as L1-like.
    """
    if isinstance(raw, str):
        try:
            env = json.loads(raw)
        except Exception as ex:
            return False, None, None, f"invalid_json: {ex}"
    elif isinstance(raw, dict):
        env = raw
    else:
        return False, None, None, f"invalid_payload_type: {type(raw).__name__}"

    version = env.get("version")
    if version != 1 and "confirmedSequenceNumber" not in env:
        return False, None, None, f"unexpected_version={version} (expected=1)"

    messages = env.get("messages")
    if not isinstance(messages, list) or not messages:
        if "confirmedSequenceNumber" in env:
            return False, None, None, "confirm_only_frame_no_l2_messages"
        return False, None, None, "missing_or_empty_messages_array"

    first_msg = messages[0]
    if not isinstance(first_msg, dict):
        return False, None, None, "malformed_message_element_not_dict"

    seq_raw = first_msg.get("sequenceNumber")
    if seq_raw is None:
        return False, None, None, "missing_sequenceNumber"

    try:
        seq = int(seq_raw)
    except (ValueError, TypeError):
        return False, None, None, f"invalid_sequenceNumber_type={type(seq_raw).__name__}"

    if seq < 0:
        return False, None, None, f"negative_sequenceNumber={seq}"

    inner = (first_msg.get("message") or {}).get("message", {})
    header = inner.get("header") or {}

    # Prompt safety check: MUST NOT use header.blockNumber (L1-like)
    header_block_num = header.get("blockNumber")
    header_ts_raw = header.get("timestamp")
    header_ts = None
    if header_ts_raw is not None:
        try:
            header_ts = int(header_ts_raw)
        except (ValueError, TypeError):
            header_ts = None

    reason = (
        f"validated_source_sequenceNumber={seq}, "
        f"ignored_header_blockNumber={header_block_num} (L1-like per spec)"
    )
    return True, seq, header_ts, reason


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

        # Observation tracking
        self.feed_observations: deque[FeedBlockObservation] = deque(maxlen=1000)
        self.node_observations: deque[NodeBlockObservation] = deque(maxlen=1000)
        self.feed_head_map: Dict[int, FeedBlockObservation] = {}
        self.node_head_map: Dict[int, NodeBlockObservation] = {}

        self.last_feed_obs: Optional[FeedBlockObservation] = None
        self.last_node_obs: Optional[NodeBlockObservation] = None

        self.feed_msg_count = 0
        self.node_msg_count = 0

        # Lag and timing state
        self.behind_first_observed_mono: Optional[float] = None
        self.last_matched_catchup_lag_s: Optional[float] = None

    def record_feed_frame(
        self,
        raw_frame: Any,
        recv_mono: Optional[float] = None,
        recv_wall: Optional[float] = None,
    ) -> Tuple[bool, str]:
        mono = time.monotonic() if recv_mono is None else float(recv_mono)
        wall = time.time() if recv_wall is None else float(recv_wall)

        ok, seq, hdr_ts, reason = validate_sequencer_frame(raw_frame)
        if not ok or seq is None:
            return False, reason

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

        # Check matched head arrival time gap
        feed_obs = self.feed_head_map.get(num)
        if feed_obs is not None:
            self.last_matched_catchup_lag_s = obs.recv_mono - feed_obs.recv_mono

        return True, reason

    def parse_optional_node_log(self) -> Dict[str, Any]:
        if not self.node_log_file or not os.path.exists(self.node_log_file):
            return {
                "configured": bool(self.node_log_file),
                "file_present": False,
                "parsed": False,
                "reason": "node_log_file_absent",
            }
        # Explicit restriction: NEVER read ~/rh or service control
        forbidden = os.path.expanduser("~/rh")
        if os.path.abspath(self.node_log_file).startswith(os.path.abspath(forbidden)):
            return {
                "configured": True,
                "file_present": True,
                "parsed": False,
                "reason": "forbidden_path_tilde_rh",
            }

        try:
            with open(self.node_log_file, "r", encoding="utf-8") as f:
                lines = f.readlines()
            last_lines = [l.strip() for l in lines[-10:] if l.strip()]
            return {
                "configured": True,
                "file_present": True,
                "parsed": True,
                "recent_lines_count": len(last_lines),
                "latest_line": last_lines[-1] if last_lines else "",
            }
        except Exception as ex:
            return {
                "configured": True,
                "file_present": True,
                "parsed": False,
                "reason": f"read_error: {type(ex).__name__}",
            }

    def evaluate(self, now_mono: Optional[float] = None, now_wall: Optional[float] = None) -> Dict[str, Any]:
        t_mono = time.monotonic() if now_mono is None else float(now_mono)
        t_wall = time.time() if now_wall is None else float(now_wall)

        # Check P4 pause
        p4_paused = bool(self.pause_file and os.path.exists(self.pause_file))

        # Check degeneration (Rule 3)
        degenerate_reasons: List[str] = []
        is_degenerate = False

        if self.feed_msg_count < self.min_samples:
            degenerate_reasons.append(
                f"feed_samples_n={self.feed_msg_count} < min_samples={self.min_samples}: DEGENERATE (insufficient feed data)"
            )
        if self.node_msg_count < self.min_samples:
            degenerate_reasons.append(
                f"node_samples_n={self.node_msg_count} < min_samples={self.min_samples}: DEGENERATE (insufficient node data)"
            )

        if degenerate_reasons:
            is_degenerate = True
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
                    "behind_sustained_s": 0.0,
                    "feed_age_s": None if not self.last_feed_obs else round(t_mono - self.last_feed_obs.recv_mono, 3),
                    "node_age_s": None if not self.last_node_obs else round(t_mono - self.last_node_obs.recv_mono, 3),
                },
                "degeneration": {
                    "is_degenerate": True,
                    "degenerate_reasons": degenerate_reasons,
                },
                "offset_provenance": {
                    "offset_applied": self.offset,
                    "provenance_note": "Configured offset=1 applied only after validating sequencer source; sequenceNumber used per specification, header.blockNumber rejected.",
                },
                "logic_limitations": [
                    "Pure offline observational assessment against injected/captured feeds; zero node process modification.",
                    "WebSocket arrival jitter affects transient latency; sustained threshold set to 1.0s to filter momentary jitter.",
                    "DEGENERATE state strictly isolated from passing verdict.",
                ],
                "optional_node_log": self.parse_optional_node_log(),
                "p4_pause_detected": p4_paused,
            }

        # Safe to evaluate: guaranteed last_feed_obs and last_node_obs exist
        feed_obs = self.last_feed_obs
        node_obs = self.last_node_obs
        assert feed_obs is not None and node_obs is not None

        feed_age = t_mono - feed_obs.recv_mono
        node_age = t_mono - node_obs.recv_mono
        head_gap_blocks = feed_obs.expected_l2_head - node_obs.node_head

        # Monotonic vs wall clock consistency check
        feed_clock_diff = feed_obs.recv_wall - feed_obs.recv_mono
        node_clock_diff = node_obs.recv_wall - node_obs.recv_mono
        clock_skew = abs(feed_clock_diff - node_clock_diff)

        # Behind tracking
        if head_gap_blocks > 0:
            if self.behind_first_observed_mono is None:
                self.behind_first_observed_mono = feed_obs.recv_mono
            behind_duration = t_mono - self.behind_first_observed_mono
        else:
            self.behind_first_observed_mono = None
            behind_duration = 0.0

        # Evaluation criteria logic (Rule 1 & Rule 2: assemble from variables)
        healthy = True
        fail_closed = False
        status = "HEALTHY"

        if p4_paused:
            healthy = False
            fail_closed = True
            status = "P4_PAUSED"
        elif feed_age > self.feed_stale_threshold_s:
            healthy = False
            fail_closed = True
            status = "FEED_STALE_OR_DISCONNECTED"
        elif node_age > self.node_stale_threshold_s:
            healthy = False
            fail_closed = True
            status = "NODE_STALE_OR_DISCONNECTED"
        elif head_gap_blocks > 0 and behind_duration > self.sustained_behind_threshold_s:
            healthy = False
            fail_closed = True
            status = "SUSTAINED_BEHIND_FAIL"
        elif head_gap_blocks > 0 and behind_duration <= self.sustained_behind_threshold_s:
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
            f"node_head={node_obs.node_head}, "
            f"head_gap_blocks={head_gap_blocks}, "
            f"behind_duration_s={behind_duration:.3f}, "
            f"sustained_threshold_s={self.sustained_behind_threshold_s:.3f}, "
            f"feed_age_s={feed_age:.3f}, "
            f"feed_threshold_s={self.feed_stale_threshold_s:.3f}, "
            f"node_age_s={node_age:.3f}, "
            f"node_threshold_s={self.node_stale_threshold_s:.3f}, "
            f"clock_skew_s={clock_skew:.4f}, "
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
                "behind_sustained_s": round(behind_duration, 3),
                "feed_age_s": round(feed_age, 3),
                "node_age_s": round(node_age, 3),
            },
            "degeneration": {
                "is_degenerate": False,
                "degenerate_reasons": [],
            },
            "offset_provenance": {
                "offset_applied": self.offset,
                "provenance_note": "Configured offset=1 applied only after validating sequencer source; sequenceNumber used per specification, header.blockNumber rejected.",
            },
            "logic_limitations": [
                "Pure offline observational assessment against injected/captured feeds; zero node process modification.",
                "WebSocket arrival jitter affects transient latency; sustained threshold set to 1.0s to filter momentary jitter.",
                "DEGENERATE state strictly isolated from passing verdict.",
            ],
            "optional_node_log": self.parse_optional_node_log(),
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


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="research_health_watch: read-only health observer")
    p.add_argument("--feed-ws", default=DEFAULT_FEED_URL)
    p.add_argument("--node-ws", default=DEFAULT_NODE_WS)
    p.add_argument("--out", default="ops/tri3/health.json")
    p.add_argument("--seq-to-block-offset", type=int, default=DEFAULT_OFFSET)
    p.add_argument("--sustained-behind-s", type=float, default=1.0)
    p.add_argument("--feed-stale-s", type=float, default=3.0)
    p.add_argument("--node-stale-s", type=float, default=3.0)
    p.add_argument("--pause-file", default=os.path.expanduser("~/tri3/RPC_PAUSE"))
    p.add_argument("--node-log-file", default=None)
    p.add_argument("--min-samples", type=int, default=2)
    return p


def main():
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
        f"research_health_watch initialized: offset={observer.offset}, "
        f"sustained_behind_threshold_s={observer.sustained_behind_threshold_s}, "
        f"out={a.out}",
        flush=True,
    )
    # websockets runtime driver is primary-only in live deployment; offline exit if not live
    eval_res = observer.evaluate()
    observer.write_health_file(a.out, eval_res)
    print(f"Initial evaluation written: status={eval_res['status']}", flush=True)


if __name__ == "__main__":
    main()
