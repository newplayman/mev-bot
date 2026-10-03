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

    # R19-PLAN: the exact unsigned calldata the LIVE ArbExecutorV1 contract
    # (contracts/ArbExecutorV1.sol) would receive for this same order, built
    # purely off-chain via tools.live.arbplan (zero RPC calls) -- so shadow
    # coverage extends to the REAL execution path, not only ExecSimArbV4's
    # own (differently-shaped) executeArbMixed calldata above. Never signed,
    # never broadcast, never deployed. `arb_plan` is the JSON-serializable
    # ArbPlan struct fields (see tools.live.arbplan.ArbPlan.as_dict) used to
    # build that calldata. `arbplan_error` is set (and the other two left at
    # their default "") when the pure/offline ArbPlan build itself raised --
    # e.g. an implausible target_l2_block or an unresolvable V4 pool key --
    # this NEVER drops the ShadowOrder itself, only this one extra field.
    arb_executor_v1_calldata: str = ""
    arb_plan: Dict[str, Any] = field(default_factory=dict)
    arbplan_error: str = ""

    # R20-V2INT: ArbExecutorV2 guarded calldata and observed pool state.
    # guard_observed is None under v1 (dropped from the JSON line in to_json_line() so
    # pre-change / v1 orders keep their wire format byte-for-byte).
    guard_observed: Optional[List[Dict[str, Any]]] = None
    arb_executor_v2_calldata: str = ""
    guard_status: str = ""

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
    # R20-S3FIX: the UNCLAMPED lag (feed_head - block) behind the two fields
    # above, which are truncated at 0 for gating. -1 = the log arrived
    # before its newHeads frame (normal); <= -2 = feed read loop stalled,
    # freshness unknown (daily_report: FEED_STALLED_LAG, not a valid
    # sample). None on records written before R20-S3FIX.
    lag_at_signal_raw: Optional[int] = None
    lag_at_quote_raw: Optional[int] = None

    # R18-C4 (M1, audit): transfer-tax status. "KNOWN" means BOTH pool legs
    # had a fresh, cached (zero-RPC) transfer-tax measurement for tok_base
    # (see tools.shadow.quote.lookup_cached_tax_status) -- tax_cost_usd
    # above is a REAL estimate in that case. "UNKNOWN" (a cache miss on
    # either leg) means tax_cost_usd is 0.0 by construction (never probed
    # live on this hot path) and this order must be EXCLUDED from any
    # "net-positive" tally -- an unknown cost is not the same claim as a
    # measured zero cost.
    tax_status: str = "UNKNOWN"
    tax_deficit_bps_cheap: Optional[float] = None
    tax_deficit_bps_expensive: Optional[float] = None
    # R18-C4 (PR #60 review): the methodology tag for tax_cost_usd above --
    # see pipeline.py's _finalize_quote_result / TAX_MODEL_CONSERVATIVE_BOTH_LEGS
    # for exactly which transfers are summed and why it is a deliberately
    # pessimistic (never-optimistic) proxy, not an exact simulation.
    tax_model: str = "CONSERVATIVE_BOTH_LEGS"
    # R18-C4: V2 fee-table provenance. fee_status is "VERIFIED" only when
    # BOTH legs' fee came from config/v2_fee_table.toml's own verified=true
    # entry; V3/V4's on-chain fee tier is always "VERIFIED". "UNVERIFIED"
    # covers a table entry with verified=false and the pool_registry.json
    # fallback fee alike -- neither is a hardcoded guess, but neither is
    # independently checked either.
    fee_status: str = "UNVERIFIED"
    fee_status_cheap: str = ""
    fee_status_expensive: str = ""
    fee_source_cheap: str = ""
    fee_source_expensive: str = ""
    # R18-C4: where gas_estimate_units/gas_price_wei/eth_price actually came
    # from on THIS order, so a later re-judgment never has to guess whether
    # a number was measured, refreshed, or a last-resort default.
    gas_source: str = ""
    base_fee_wei_source: Optional[str] = None
    eth_price_usd_used: Optional[float] = None
    eth_price_usd_source: Optional[str] = None
    market_refs_refreshed_at_utc: Optional[float] = None
    # R18-C4: L1 data-fee is not modeled anywhere in this pipeline -- see
    # sizing.NetProfitResult's docstring. Always False/0.0 today.
    l1_fee_modeled: bool = False
    l1_fee_usd: float = 0.0

    # R18-C5: everything below exists SOLELY so an offline pass
    # (tools/shadow/sensitivity.py) can re-judge this order under a
    # different --submit-latency-ms assumption with ZERO further RPC calls.
    signal_log_index: Optional[int] = None
    # This process's own first-observed arrival time for detected_at_block,
    # from EACH clock independently (see pipeline.BlockLocalTimeTable).
    signal_log_arrival_logs_utc: Optional[float] = None
    signal_log_arrival_feed_utc: Optional[float] = None
    quote_block_number_used: int = 0
    quote_block_ref_mode: str = "hash"
    quote_started_at_utc: Optional[float] = None
    # Both pools' raw on-chain state immediately before this quote ran (see
    # pipeline.pool_state_snapshot) -- sqrtPriceX96/tick/liquidity (V3/V4)
    # or reserve0/reserve1 (V2), plus the block/tx/logIndex that produced it.
    pool_state_cheap_pre_quote: Dict[str, Any] = field(default_factory=dict)
    pool_state_expensive_pre_quote: Dict[str, Any] = field(default_factory=dict)
    # The quoter's raw return, before sizing.py ever converts anything to USD.
    quote_raw_leg1_out: int = 0
    quote_raw_leg2_out: int = 0
    quote_raw_gross_profit_quote_units: int = 0
    quote_calldata: str = ""
    # R18-C4/C5 (PR #60 review): the RU-budget degradation ladder's level
    # (see pipeline.SignalPipeline._maybe_apply_ru_degradation) at the exact
    # instant THIS signal was detected -- 0 means no degradation was active.
    # A daily report / sensitivity pass must bucket by this SEPARATELY
    # (never silently pool a degraded-budget period's samples with a
    # healthy-budget period's), since a degraded period's own signal
    # population is itself biased (e.g. the raised min-excess-multiplier
    # step only lets larger-than-normal gaps through).
    ru_degrade_level_at_detection: int = 0

    # R19-LQ: local+verify apples-to-apples audit result. Populated ONLY
    # when quote_mode == "local+verify" AND the local quote itself
    # succeeded (an order whose local quote fell back to eth_call has
    # nothing to verify against -- it IS the eth_call result); every other
    # order leaves these at their neutral defaults (verify_attempted=False,
    # verify_match=None). See pipeline.py's local+verify block in
    # _try_signal for where these are computed, and
    # tools/shadow/quote.py's quote_signal(fixed_amount_in=...) for how the
    # verify eth_call is pinned to EXACTLY the local-chosen size (never the
    # AMOUNT_GRID_USDG tier the un-pinned eth_call path would otherwise
    # offer) -- comparing different sizes is exactly the near-guaranteed-
    # mismatch bug this task fixes.
    verify_attempted: bool = False
    verify_ok: Optional[bool] = None  # whether the verify eth_call itself succeeded (False: e.g. reverted)
    verify_reason: str = ""  # verify_quote.reason when verify_ok is False
    verify_match: Optional[bool] = None  # leg1_out AND leg2_out both exact-matched, at the SAME size
    verify_leg1_abs_diff: Optional[int] = None
    verify_leg1_rel_diff: Optional[float] = None
    verify_leg2_abs_diff: Optional[int] = None
    verify_leg2_rel_diff: Optional[float] = None
    # abs/rel diff of gross_profit_quote_units (leg2_out - amount_in) at that
    # size -- named verify_gross_*, never verify_net_*, so it is never
    # confused with est_net_profit_usd above (a USD figure, after gas/tax,
    # computed once for the WHOLE order, not a local-vs-verify diff).
    verify_gross_abs_diff: Optional[int] = None
    verify_gross_rel_diff: Optional[float] = None
    # True when MORE THAN ONE log landed for either leg's pool in the
    # signal's own block (amm_state.PoolState.logs_in_block > 1) -- local
    # quoting reads INTRA-block (post-log, as of the triggering log) state,
    # while this verify eth_call reads state as of self.config.quote_block_ref_mode
    # (end-of-block, by block number/hash -- see quote.build_eth_call_block_ref).
    # For a single-swap-per-pool-per-block signal those two states are
    # identical; for a multi-swap block they CAN legitimately differ even
    # when both the local math and the eth_call are individually correct,
    # so a mismatch on a flagged order is NOT on its own evidence of a
    # local-math bug -- see pipeline.py's local+verify block docstring.
    verify_state_basis_mismatch_possible: bool = False

    # R19-GOV: the pre-trade risk gate's own decision for this order,
    # recorded on the order itself (not just in a stats counter) so a daily
    # report or a post-hoc audit can see exactly which orders the Governor
    # would have blocked, and why -- without a Governor wired in (the
    # default), these stay at their neutral/empty defaults, matching every
    # order written before this field existed. Deliberately NOT gating: the
    # order below is still written to the shadow stream on a governor
    # rejection too (see tools/shadow/pipeline.py's _finalize_quote_result) --
    # shadow mode wants the "what would the governor have done" data, not a
    # filtered stream.
    governor_decision: str = ""  # "" (no governor wired) | "ALLOWED" | "REJECTED"
    governor_would_allow_if_live: Optional[bool] = None
    governor_stop: bool = False
    governor_reasons: Dict[str, str] = field(default_factory=dict)

    # R19-RU: True when this order's signal was first detected before
    # eth_price_usd/base_fee_wei were known (see
    # tools.shadow.pipeline.PipelineStats.signals_warmup /
    # tools.shadow.detect.MispriceSignal.warmup). tools/shadow/daily_report.py
    # excludes warmup orders from the valid-sample headline entirely (a
    # separate bucket, never pooled with the level0/degraded split) --
    # a market-refs-unknown sample is not evidence about steady-state
    # session quality one way or the other.
    warmup: bool = False

    # R20-QSCHED: how long THIS order's quote task waited in the async quote
    # queue (its own dequeue stamp minus its own enqueue stamp, ms). Pure
    # observation, written under both quote schedulers. None (and the key is
    # dropped from the JSON line, see to_json_line) when the order was quoted
    # synchronously -- there was no queue.
    quote_queue_wait_ms: Optional[float] = None

    # R20-QSCHED: which quote scheduler produced this order ("fifo" |
    # "priority"), and how many same-key signals were merged into this
    # order's task (always 0 under fifo). Under "priority" only the signal
    # with the largest excess_bps per (pool_cheap, pool_expensive, block) is
    # quoted, so the excess distribution of priority orders is systematically
    # higher than fifo's: never pool or directly compare the two modes' WIN
    # rates / profits. Records written before this field carry neither key
    # (readers treat a missing quote_scheduler as "fifo").
    quote_scheduler: str = "fifo"
    coalesced_count: int = 0

    # R20-LPON: local prescreen decision on this order's signal ("pass" |
    # "untrusted_pass" | "holdout"). Emitted under --local-prescreen on. Pre-change
    # records and off/audit mode runs leave this empty (""), and to_json_line()
    # drops it to keep the on-disk/wire JSON shape byte-identical.
    local_prescreen_decision: str = ""

    # R20-S8 observability (only set under --s8-observability / --skip-hooked-signals; None = not emitted and all
    # three keys are dropped from the JSON line, so default runs keep their on-disk shape byte-for-byte):
    # is_hooked_cheap / is_hooked_expensive: that leg is a hooked V4 pool (hooks != 0, the "v4h" bucket label);
    # rate_limit_wait_ms: how long THIS order's quote request waited in the RPC rate limiter (null when unmeasurable:
    # no limiter, local quoting, ...).
    is_hooked_cheap: Optional[bool] = None
    is_hooked_expensive: Optional[bool] = None
    rate_limit_wait_ms: Optional[float] = None

    # R20-LOCAL2: local2 quote source and latency bookkeeping
    quote_source: Optional[str] = None
    local_window_age_blocks: Optional[int] = None
    local_estimate_cpu_ms: Optional[float] = None
    trigger_block: Optional[int] = None
    state_block_cheap: Optional[int] = None
    state_block_expensive: Optional[int] = None

    # Q1 review of PR #64 (M5): the 4 governor_* fields above, dropped from
    # the JSON line entirely (not merely left at a neutral default value)
    # whenever this order was never evaluated by a Governor -- see
    # to_json_line. Object-level access (order.governor_decision, etc.) is
    # unaffected; this only changes the on-disk/wire JSON shape.
    _GOVERNOR_JSON_FIELDS = (
        "governor_decision", "governor_would_allow_if_live", "governor_stop", "governor_reasons",
    )

    def to_json_line(self) -> str:
        payload = asdict(self)
        if not payload.get("governor_decision"):
            # governor_decision is only ever set away from its "" default by
            # tools/shadow/pipeline.py's `if self.governor is not None:`
            # branch -- "" here means either no Governor was wired into this
            # pipeline run at all, or (defensively) some other code path
            # never reached evaluate(). Either way, dropping these 4 keys
            # keeps a governor=None run's on-disk schema BYTE-FOR-BYTE
            # identical to the pre-R19-GOV schema (the pre-PR field list),
            # rather than merely "these 4 keys are present but empty".
            for key in self._GOVERNOR_JSON_FIELDS:
                payload.pop(key, None)
        if payload.get("quote_queue_wait_ms") is None:
            # R20-QSCHED: synchronous-path orders keep their pre-change JSON
            # shape byte-for-byte (no queue => no wait to report).
            payload.pop("quote_queue_wait_ms", None)
        if not payload.get("local_prescreen_decision"):
            # R20-LPON: off/audit mode and pre-change orders keep their JSON
            # shape byte-for-byte (no prescreen decision recorded).
            payload.pop("local_prescreen_decision", None)
        if payload.get("is_hooked_cheap") is None:
            # R20-S8: observability off -> pre-S8 JSON shape byte-for-byte. When on, is_hooked_* are always bool and
            # rate_limit_wait_ms is written even when null.
            for key in ("is_hooked_cheap", "is_hooked_expensive", "rate_limit_wait_ms"):
                payload.pop(key, None)
        if payload.get("quote_source") is None:
            for key in (
                "quote_source", "local_window_age_blocks", "local_estimate_cpu_ms",
                "trigger_block", "state_block_cheap", "state_block_expensive",
            ):
                payload.pop(key, None)
        if payload.get("guard_observed") is None:
            # R20-V2INT: v1 orders keep their wire shape byte-for-byte.
            for key in ("guard_observed", "arb_executor_v2_calldata", "guard_status"):
                payload.pop(key, None)
        if getattr(self, "local2_partial_grid_interior", False):
            payload["local2_partial_grid_interior"] = True
        return json.dumps(payload, sort_keys=True, separators=(",", ":"))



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
