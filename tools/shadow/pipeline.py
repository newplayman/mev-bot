#!/usr/bin/env python3
"""
tools/shadow/pipeline.py -- R16-SHADOW0: the single "one decoded log in ->
zero or one ShadowOrder out" pipeline shared BYTE-FOR-BYTE by
tools/shadow/runner.py (live) and tools/shadow/replay.py (replay), so the two
modes are comparable by construction rather than by two hand-synced
implementations drifting apart.

Pipeline per log: PoolStateStore.update_from_log -> for every other pool
sharing the same token pair, detect.judge_pair -> on a signal,
quote.quote_signal (real eth_call, CU-budget gated) -> sizing.compute_net_profit_usd
-> on a net profit above threshold, calldata.build_exec_sim_arb_v4_calldata ->
ShadowOrder written via AtomicRotatingJsonlWriter.
"""
from __future__ import annotations

import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.alchemy_audit_client import CU_WEIGHTS  # noqa: E402
from tools.live.governor import Governor  # noqa: E402
from tools.radar_full_scanner import normalize_token_addr  # noqa: E402
from tools.shadow.amm_state import PoolState, PoolStateStore  # noqa: E402
from tools.shadow.calldata import build_exec_sim_arb_v4_calldata  # noqa: E402
from tools.shadow.detect import judge_pair  # noqa: E402
from tools.shadow.quote import DEFAULT_MEDIAN_GAS_USED, quote_signal  # noqa: E402
from tools.shadow.shadow_order import AtomicRotatingJsonlWriter, ShadowOrder  # noqa: E402
from tools.shadow.sizing import compute_net_profit_usd, default_flashloan_caps_wei  # noqa: E402


def build_pair_index(watchlist: Dict[str, Dict[str, Any]]) -> Dict[Tuple[str, str], List[str]]:
    pair_to_pools: Dict[Tuple[str, str], List[str]] = {}
    for key, meta in watchlist.items():
        t0 = normalize_token_addr(meta["token0"])
        t1 = normalize_token_addr(meta["token1"])
        pair = (min(t0, t1), max(t0, t1))
        pair_to_pools.setdefault(pair, []).append(key)
    return pair_to_pools


def fee_bps_for(meta: Dict[str, Any]) -> float:
    fee = meta.get("fee", 0)
    if meta.get("is_v4") or meta.get("is_v3"):
        return fee / 100.0  # fee is in pips (e.g. 100 -> 1 bp), same convention tools.radar_full_scanner.scan_episodes uses
    return 30.0  # V2 default 30 bps, same convention scan_episodes uses


@dataclass
class PipelineConfig:
    min_pool_usd_volume: float = 1000.0
    max_excess_bps: Optional[float] = None
    min_net_profit_usd: float = 0.0
    submit_latency_ms: float = 250.0
    eth_price_usd: Optional[float] = None
    base_fee_wei: Optional[int] = None
    flashloan_caps_wei: Dict[str, int] = field(default_factory=default_flashloan_caps_wei)
    cu_budget: Optional[int] = None  # None == unbounded (live mode has its own provider-side budget)
    run_mode: str = "live"
    run_id: str = "live"


@dataclass
class PipelineStats:
    logs_applied: int = 0
    logs_skipped_unknown_pool: int = 0
    logs_skipped_undecodable: int = 0
    signals_detected: int = 0
    quotes_attempted: int = 0
    quotes_skipped_cu_budget: int = 0
    quotes_ok: int = 0
    quotes_failed: int = 0
    shadow_orders_written: int = 0
    cu_used: int = 0
    first_block: Optional[int] = None
    last_block: Optional[int] = None
    governor_allowed: int = 0
    governor_rejected: int = 0
    governor_would_allow_if_live: int = 0
    governor_stopped: int = 0


class SignalPipeline:
    def __init__(
        self,
        watchlist: Dict[str, Dict[str, Any]],
        client: Any,
        writer: AtomicRotatingJsonlWriter,
        config: PipelineConfig,
        on_signal: Optional[Any] = None,
        governor: Optional[Governor] = None,
    ) -> None:
        self.watchlist = watchlist
        self.pair_index = build_pair_index(watchlist)
        self.store = PoolStateStore(watchlist)
        self.client = client
        self.writer = writer
        self.config = config
        self.stats = PipelineStats()
        # Optional callback(signal: detect.MispriceSignal) -> None, invoked for
        # EVERY detected mispricing signal, independent of whether it goes on
        # to be quoted or clears the net-profit threshold. Used by
        # tools/shadow/replay.py to record the detection layer's full output
        # for comparison against the resident radar's own candidate ranking
        # (both use the identical gap_bps/hurdle_bps/excess_bps judge), since
        # only a CU-budget-limited fraction of signals ever reach quote_signal.
        self.on_signal = on_signal
        self.governor = governor

    def handle_log(self, log: Dict[str, Any], received_monotonic_ns: int) -> List[ShadowOrder]:
        pool_addr_before = (log.get("address") or "").lower()
        updated = self.store.update_from_log(log, received_monotonic_ns=received_monotonic_ns)
        if updated is None:
            if pool_addr_before in self.watchlist:
                self.stats.logs_skipped_undecodable += 1
            else:
                self.stats.logs_skipped_unknown_pool += 1
            return []

        self.stats.logs_applied += 1
        if self.stats.first_block is None or updated.block_number < self.stats.first_block:
            self.stats.first_block = updated.block_number
        if self.stats.last_block is None or updated.block_number > self.stats.last_block:
            self.stats.last_block = updated.block_number

        # Check EVERY other pool sharing this pair, not just until the first
        # profitable signal -- an update can simultaneously mispricing-cross
        # several counterparty pools, and stopping early would silently drop
        # otherwise-legitimate additional shadow orders in the same log.
        orders: List[ShadowOrder] = []
        for other_key in self.pair_index.get(updated.pair, []):
            if other_key == updated.pool:
                continue
            other_state = self.store.states.get(other_key)
            if other_state is None:
                continue
            order = self._try_signal(updated, other_state, log)
            if order is not None:
                orders.append(order)
        return orders

    def _try_signal(self, state_a: PoolState, state_b: PoolState, log: Dict[str, Any]) -> Optional[ShadowOrder]:
        meta_a = self.watchlist[state_a.pool]
        meta_b = self.watchlist[state_b.pool]
        kwargs: Dict[str, Any] = dict(
            state_a=state_a, state_b=state_b,
            fee_a_bps=fee_bps_for(meta_a), fee_b_bps=fee_bps_for(meta_b),
            usd_volume_a=meta_a["usd_volume"], usd_volume_b=meta_b["usd_volume"],
            min_pool_usd_volume=self.config.min_pool_usd_volume,
        )
        if self.config.max_excess_bps is not None:
            kwargs["max_excess_bps"] = self.config.max_excess_bps
        signal = judge_pair(**kwargs)
        if signal is None:
            return None
        self.stats.signals_detected += 1
        if self.on_signal is not None:
            self.on_signal(signal)

        est_cu = CU_WEIGHTS.get("eth_call", 26)
        if self.config.cu_budget is not None and self.stats.cu_used + est_cu > self.config.cu_budget:
            self.stats.quotes_skipped_cu_budget += 1
            return None

        detected_at = time.time()
        self.stats.quotes_attempted += 1
        block_hash = log.get("blockHash") or ""
        meta_cheap = self.watchlist[signal.pool_cheap]
        meta_expensive = self.watchlist[signal.pool_expensive]
        quote = quote_signal(
            client=self.client, signal=signal,
            pool_meta_cheap=meta_cheap, pool_meta_expensive=meta_expensive,
            fee_bps_cheap=int(fee_bps_for(meta_cheap)), fee_bps_expensive=int(fee_bps_for(meta_expensive)),
            eth_price_usd=self.config.eth_price_usd, block_hash=block_hash,
            flashloan_cap_wei_by_asset=self.config.flashloan_caps_wei,
        )
        self.stats.cu_used += est_cu
        if not quote.ok:
            self.stats.quotes_failed += 1
            return None
        self.stats.quotes_ok += 1

        if self.config.base_fee_wei is None:
            return None  # cannot price gas in USD without a base-fee input; skip rather than fabricate

        net = compute_net_profit_usd(
            quote=quote, eth_price_usd=self.config.eth_price_usd, base_fee_wei=self.config.base_fee_wei,
            flashloan_cap_wei_by_asset=self.config.flashloan_caps_wei,
        )
        if not net.ok or net.net_profit_usd < self.config.min_net_profit_usd:
            return None

        quote_completed_at = time.time()
        planned_submit_at = quote_completed_at + self.config.submit_latency_ms / 1000.0
        calldata = build_exec_sim_arb_v4_calldata(
            pool_cheap_key=signal.pool_cheap, pool_cheap_meta=meta_cheap,
            fee_bps_cheap=int(fee_bps_for(meta_cheap)),
            pool_expensive_key=signal.pool_expensive, pool_expensive_meta=meta_expensive,
            fee_bps_expensive=int(fee_bps_for(meta_expensive)),
            tok_quote=quote.tok_quote, tok_base=quote.tok_base,
            direction=quote.direction, amount_in=quote.size_quote_units,
        )
        order = ShadowOrder(
            detected_at_utc=detected_at, detected_at_block=signal.block_number,
            quote_completed_at_utc=quote_completed_at, planned_submit_at_utc=planned_submit_at,
            submit_latency_ms_assumed=self.config.submit_latency_ms, target_block=signal.block_number,
            pair_token0=signal.pair[0], pair_token1=signal.pair[1],
            pool_cheap=signal.pool_cheap, pool_expensive=signal.pool_expensive,
            venue_cheap=("v4" if meta_cheap.get("is_v4") else "v3" if meta_cheap.get("is_v3") else "v2"),
            venue_expensive=("v4" if meta_expensive.get("is_v4") else "v3" if meta_expensive.get("is_v3") else "v2"),
            direction=quote.direction, gap_bps=signal.gap_bps, hurdle_bps=signal.hurdle_bps,
            excess_bps=signal.excess_bps, size_in_wei=quote.size_quote_units,
            size_asset=net.size_asset, flashloan_asset=net.size_asset,
            flashloan_amount_wei=quote.size_quote_units, flashloan_cap_wei=net.flashloan_cap_wei,
            gross_profit_usd=net.gross_profit_usd, gas_cost_usd=net.gas_cost_usd,
            gas_estimate_units=DEFAULT_MEDIAN_GAS_USED, gas_price_wei=self.config.base_fee_wei,
            tax_cost_usd=net.tax_cost_usd, est_net_profit_usd=net.net_profit_usd,
            exec_sim_arb_v4_calldata=calldata,
            run_mode=self.config.run_mode, run_id=self.config.run_id,
            quote_model_cheap=quote.model_cheap, quote_model_expensive=quote.model_expensive,
            notes="" if net.within_flashloan_cap else "WARNING: size exceeded flashloan cap check",
        )
        self.writer.write(order)
        self.stats.shadow_orders_written += 1

        if self.governor is not None:
            order_id = f"{self.config.run_id}:{signal.block_number}:{detected_at:.6f}"
            decision = self.governor.evaluate(order, order_id)
            if decision.allowed:
                self.stats.governor_allowed += 1
            else:
                self.stats.governor_rejected += 1
            if decision.would_allow_if_live:
                self.stats.governor_would_allow_if_live += 1
            if decision.stop:
                self.stats.governor_stopped += 1

        return order
