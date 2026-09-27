#!/usr/bin/env python3
"""
tools/shadow/shadow_order.py -- R16-SHADOW0: the shadow order record and its
atomic, rotating JSONL writer.

A "shadow order" is the record of what the runner WOULD have submitted, had
it been live: when the mispricing was first detected, when the (unsigned)
quote finished, the planned submission instant, the target block, the trade
path/size, the estimated net profit, and the full unsigned ExecSimArbV4
calldata -- nothing here is ever signed or sent (see tools/shadow/safety.py,
and tools/test_shadow_safety.py which asserts this whole package contains no
signing path).
"""
from __future__ import annotations

import dataclasses
import json
import os
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional


@dataclass
class ShadowOrder:
    schema_version: str = "r16-shadow0/1.0"

    # Detection timeline (all wall-clock UTC unix seconds unless noted)
    detected_at_utc: float = 0.0
    detected_at_block: int = 0
    quote_completed_at_utc: float = 0.0
    planned_submit_at_utc: float = 0.0
    submit_latency_ms_assumed: float = 0.0
    target_block: int = 0

    # Path
    pair_token0: str = ""
    pair_token1: str = ""
    pool_cheap: str = ""
    pool_expensive: str = ""
    venue_cheap: str = ""
    venue_expensive: str = ""
    direction: int = 0  # matches ExecSimArbV4 executeArbMixed's `direction` arg

    # Signal
    gap_bps: float = 0.0
    hurdle_bps: float = 0.0
    excess_bps: float = 0.0

    # Sizing / economics
    size_in_wei: int = 0
    size_asset: str = ""
    flashloan_asset: str = ""
    flashloan_amount_wei: int = 0
    flashloan_cap_wei: int = 0
    gross_profit_usd: float = 0.0
    gas_estimate_units: int = 0
    gas_price_wei: int = 0
    gas_cost_usd: float = 0.0
    tax_cost_usd: float = 0.0
    est_net_profit_usd: float = 0.0

    # Unsigned calldata (never signed, never broadcast)
    exec_sim_arb_v4_calldata: str = ""
    exec_sim_arb_v4_target: str = ""

    # Provenance / run metadata
    run_mode: str = ""  # "live" | "replay"
    run_id: str = ""
    quote_model_cheap: Optional[int] = None
    quote_model_expensive: Optional[int] = None
    notes: str = ""

    # R16-LOCALQUOTE: which quoting path produced this order's size/legs, and
    # (when local quoting ran, whether or not it ultimately succeeded) how
    # long the local computation took. "rpc" orders leave
    # local_quote_latency_ms as None -- there is no local computation to time.
    quote_mode: str = "rpc"
    local_quote_latency_ms: Optional[float] = None

    # R18-C1/C2: how far behind the known chain head (feed_head, falling
    # back to the log-processing clock when no block-clock source is wired)
    # this order's signal/quote were, in blocks -- None when no feed-head
    # source was available at all yet. See tools/shadow/pipeline.py's
    # SignalPipeline._compute_lag / PipelineConfig.max_quote_lag_blocks.
    lag_blocks_at_signal: Optional[int] = None
    lag_blocks_at_quote: Optional[int] = None

    def to_json_line(self) -> str:
        return json.dumps(asdict(self), sort_keys=True, separators=(",", ":"))


class AtomicRotatingJsonlWriter:
    """
    Append-only JSONL writer with:
      - atomic per-line appends (open with O_APPEND; a single write() of one
        newline-terminated JSON line under PIPE_BUF is atomic on POSIX, so
        concurrent readers never observe a torn line), and
      - size-based rotation, performed via os.replace (atomic rename) so a
        reader never observes a half-rotated file: the writer closes the
        current file, os.replace()s it to a timestamped sibling, then opens a
        fresh file at the original path.

    Directory layout: `base_path` (e.g. .../shadow_orders.jsonl) is always the
    currently-open file; rotated-out files are renamed to
    f"{base_path}.{unix_ts}.jsonl".
    """

    def __init__(self, base_path: Path, max_bytes: int = 64 * 1024 * 1024) -> None:
        self.base_path = Path(base_path)
        self.max_bytes = max_bytes
        self.base_path.parent.mkdir(parents=True, exist_ok=True)
        self._fh = open(self.base_path, "a", encoding="utf-8")
        self.lines_written = 0
        self.rotations = 0

    def _current_size(self) -> int:
        try:
            return self.base_path.stat().st_size
        except FileNotFoundError:
            return 0

    def _rotate_if_needed(self) -> None:
        if self._current_size() < self.max_bytes:
            return
        self._fh.close()
        rotated_to = self.base_path.with_name(f"{self.base_path.name}.{int(time.time())}.jsonl")
        os.replace(self.base_path, rotated_to)
        self._fh = open(self.base_path, "a", encoding="utf-8")
        self.rotations += 1

    def write(self, order: ShadowOrder) -> None:
        self._rotate_if_needed()
        line = order.to_json_line() + "\n"
        self._fh.write(line)
        self._fh.flush()
        os.fsync(self._fh.fileno())
        self.lines_written += 1

    def close(self) -> None:
        self._fh.close()

    def __enter__(self) -> "AtomicRotatingJsonlWriter":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()


def read_shadow_orders(path: Path) -> List[Dict[str, Any]]:
    """Reads a shadow-order JSONL file (or glob of rotated siblings) back into dicts."""
    out: List[Dict[str, Any]] = []
    path = Path(path)
    files = sorted(path.parent.glob(f"{path.name}*")) if path.parent.exists() else []
    if path not in files and path.exists():
        files.append(path)
    for f in sorted(set(files)):
        with open(f, "r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                out.append(json.loads(line))
    return out
