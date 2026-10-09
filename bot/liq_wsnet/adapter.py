"""Read-only adapter from the existing T8 JSONL stream to contract call intents."""
from __future__ import annotations

import argparse
from decimal import Decimal, InvalidOperation, ROUND_UP
from pathlib import Path
from typing import Any
import json
import os
import time
import tomllib

from .cli import append_jsonl, load_intents
from .intent import CHAIN_ID
from .timer import eligible_r007_events, read_predictions
from .morpho import GasEthQuoteProvider, MorphoReadProvider
from .clock_calibration import ClockCalibrationObserver
from .rpc import ReadOnlyRpc, RpcError


class PinnedPoolReadOnlyRpc:
    """Use the verified shared operator pool, a pinned official alias, and its ledgers."""
    def __init__(self, pool: Any, endpoint_alias: str, max_rps: float, sleeper=time.sleep, clock=time.monotonic):
        if not 0 < max_rps <= 1.5:
            raise ValueError("adapter RPC pacing must be within 1.5 requests/second")
        self.pool, self.endpoint_alias = pool, endpoint_alias
        self.interval, self.sleeper, self.clock = 1.0 / max_rps, sleeper, clock
        self.last_request = 0.0
        self.request_count = 0

    def request(self, method: str, params: list[Any]) -> Any:
        now = self.clock()
        delay = self.interval - (now - self.last_request)
        if delay > 0:
            self.sleeper(delay)
        self.last_request = self.clock()
        self.request_count += 1
        return self.pool.read_pinned_endpoint(self.endpoint_alias, method, params)

    def snapshot(self) -> dict[str, Any]:
        started = time.time_ns()
        header = self.request("eth_getBlockByNumber", ["latest", False])
        ended = time.time_ns()
        try:
            number = int(header["number"], 16)
            timestamp = int(header["timestamp"], 16)
            block_hash = str(header["hash"])
        except (TypeError, KeyError, ValueError) as exc:
            raise RpcError("latest block header is incomplete") from exc
        if len(block_hash) != 66 or not block_hash.startswith("0x"):
            raise RpcError("latest block hash is invalid")
        return {"block_number": number, "block_hash": block_hash.lower(),
                "block_timestamp": timestamp, "block_ref": {"blockHash": block_hash, "requireCanonical": True},
                "request_started_ns": started, "response_received_ns": ended}

    def call(self, to: str, data: str, block_ref: Any) -> str:
        value = self.request("eth_call", [{"to": to, "data": data}, block_ref])
        if not isinstance(value, str) or not value.startswith("0x"):
            raise RpcError("eth_call result is not hex data")
        return value

    def gas_price(self) -> int:
        raw = self.request("eth_gasPrice", [])
        try:
            value = int(raw, 16)
        except (TypeError, ValueError) as exc:
            raise RpcError("eth_gasPrice result is invalid") from exc
        if value <= 0:
            raise RpcError("eth_gasPrice returned a nonpositive value")
        return value


LLTV_BY_MARKET = {
    "0xaa586d26a6fe62d9c0f0948fede6e2130500ac7a655587447e2d4a37e6330589": 625000000000000000,
    "0xf47c7a7a1ff6c7444e6fcfa20a71f439e4525f4f9640fe6ba5c080f6f2a9d33f": 385000000000000000,
}


class Adapter:
    def __init__(self, predictions: Path, source_heartbeat: Path, quotes: Path,
                 calls: Path, events: Path, heartbeat: Path, contract_address: str,
                 min_profit_usdg: int | None, quote_max_age_s: float = 60.0,
                 heartbeat_max_age_s: float = 180.0, expected_source_pid: int = 24301,
                 intent_lookahead_s: float = 120.0, quote_refresh_s: float = 35.0,
                 morpho_provider: MorphoReadProvider | None = None,
                 quote_provider: GasEthQuoteProvider | None = None,
                 gas_limit: int | None = None, strict_live_provider: bool = False,
                 clock_observations_path: Path | None = None,
                 clock_calibration_path: Path | None = None,
                 clock_observations_offset: int = 0):
        self.predictions = predictions
        self.source_heartbeat = source_heartbeat
        self.quotes = quotes
        self.calls = calls
        self.events = events
        self.heartbeat = heartbeat
        self.contract_address = contract_address
        self.min_profit_usdg = int(min_profit_usdg) if min_profit_usdg is not None else None
        self.quote_max_age_s = quote_max_age_s
        self.heartbeat_max_age_s = heartbeat_max_age_s
        self.expected_source_pid = expected_source_pid
        self.intent_lookahead_s = intent_lookahead_s
        self.quote_refresh_s = quote_refresh_s
        self.morpho_provider = morpho_provider
        self.quote_provider = quote_provider
        self.gas_limit = gas_limit
        self.strict_live_provider = strict_live_provider
        self.prediction_offset = 0
        self.event_offset = 0
        self.source_event_count = 0
        self.skip_keys: set[tuple[str, str, str]] = set()
        self.last_provider_query: dict[str, float] = {}
        self.pending_events: dict[str, tuple[dict[str, Any], dict[str, Any], int]] = {}
        self.cycle = 0
        self.rpc_calls = 0
        self.rpc_setup_error: str | None = None
        self.clock_observations_path = clock_observations_path or heartbeat.with_name("clock-observations.jsonl")
        self.clock_calibration_path = clock_calibration_path or heartbeat.with_name("clock-calibration.json")
        self.clock_observer = ClockCalibrationObserver(self.clock_observations_path,
            self.clock_calibration_path, clock_observations_offset, max_uncertainty_ms=1000.0)
        self.clock_snapshot_interval_s = 5.37
        self.last_clock_snapshot_monotonic = 0.0
        self.clock_calibration: dict[str, Any] = {"status": "UNKNOWN", "reason": "no observer sample yet"}

    def _observe_clock(self) -> None:
        now = time.monotonic()
        # A non-integer deterministic cadence breaks second-timestamp phase aliasing;
        # all intervals remain >=5 s (<=0.2 snapshot rps).
        interval = self.clock_snapshot_interval_s + 0.01 * (self.cycle % 5)
        if now - self.last_clock_snapshot_monotonic < interval:
            return
        self.last_clock_snapshot_monotonic = now
        rpc = self.morpho_provider.rpc if self.morpho_provider is not None else None
        if rpc is None:
            self.clock_calibration = {"status": "UNKNOWN", "reason": "read-only RPC provider unavailable"}
            return
        try:
            snapshot = rpc.snapshot()
            self.clock_calibration = self.clock_observer.observe(snapshot)
            self.rpc_calls = rpc.request_count
        except (RpcError, ValueError, TypeError, OSError) as exc:
            self.clock_calibration = {"status": "UNKNOWN", "reason": type(exc).__name__}

    def _quote(self) -> dict[str, Any] | None:
        if self.quotes is None:
            return None
        try:
            quote = json.loads(self.quotes.read_text(encoding="utf-8"))
            timestamp = float(quote["quote_timestamp"])
        except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError):
            return None
        if time.time() - timestamp > self.quote_max_age_s or timestamp > time.time() + 1:
            return None
        return quote

    def _source_fresh(self) -> bool:
        try:
            heartbeat = json.loads(self.source_heartbeat.read_text(encoding="utf-8"))
            return (int(heartbeat["pid"]) == self.expected_source_pid
                    and time.time() - float(heartbeat["t"]) <= self.heartbeat_max_age_s)
        except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError):
            return False

    def _skip(self, event: dict[str, Any], reason: str, quote_stamp: str = "") -> None:
        key = (event["event_id"], reason, quote_stamp)
        if key in self.skip_keys:
            return
        self.skip_keys.add(key)
        append_jsonl(self.events, {"at_ns": time.time_ns(), "event_id": event["event_id"],
                                   "status": reason, "mode": "RESEARCH_ADAPTER"})

    def _build(self, event: dict[str, Any], position: dict[str, Any],
               quote: dict[str, Any] | None) -> tuple[dict[str, Any] | None, str | None]:
        market = str(event["market"]).lower()
        if self.strict_live_provider and (self.morpho_provider is None or self.quote_provider is None):
            return None, "SKIPPED_LIVE_PROVIDER_NOT_CONFIGURED"
        params = position.get("market_params", {})
        if not isinstance(params, dict):
            return None, "SKIPPED_MARKET_PARAMS_UNAVAILABLE"
        if self.morpho_provider is None and market not in LLTV_BY_MARKET:
            return None, "SKIPPED_UNKNOWN_MARKET"
        # Collateral balance is provenance only; never infer seized amount from
        # a position balance or USD estimate. Select one explicit raw-unit path.
        seized = position.get("seized_assets_raw")
        repaid = position.get("repaid_shares_raw", position.get("borrow_shares_raw"))
        try:
            seized_raw = int(seized) if seized is not None else 0
            repaid_raw = int(repaid) if repaid is not None else 0
        except (ValueError, TypeError):
            return None, "SKIPPED_INVALID_RAW_AMOUNT"
        if (seized_raw > 0) == (repaid_raw > 0):
            return None, "SKIPPED_MISSING_OR_AMBIGUOUS_RAW_AMOUNT"
        if not self.contract_address or self.min_profit_usdg is None or self.min_profit_usdg <= 0:
            return None, "SKIPPED_MISSING_EXECUTOR_OR_MIN_PROFIT_CONFIG"
        if quote is None:
            return None, "SKIPPED_MISSING_OR_STALE_GAS_ETH_QUOTE"
        quote_unit = quote.get("quote_unit")
        model_budget = quote_unit == "USDG;USDG_USD_parity_unknown"
        if quote_unit not in {None, "USD", "USDG;USDG_USD_parity_unknown"}:
            return None, "SKIPPED_UNSUPPORTED_GAS_QUOTE_UNIT"
        if model_budget and self.morpho_provider is not None:
            position_hash = str(position.get("block_hash", "")).lower()
            quote_hash = str(quote.get("block_hash", "")).lower()
            if not position_hash or position_hash != quote_hash:
                return None, "SKIPPED_UNANCHORED_OR_MISMATCHED_QUOTE_BLOCK"
            if not quote.get("quote_source") or not quote.get("block_timestamp"):
                return None, "SKIPPED_MISSING_ONCHAIN_GAS_PRICE_PROVENANCE"
        try:
            quote_age = time.time() - float(quote["quote_timestamp"])
        except (KeyError, TypeError, ValueError):
            return None, "SKIPPED_INVALID_GAS_QUOTE_TIMESTAMP"
        if quote_age < -2 or quote_age > self.quote_max_age_s:
            return None, "SKIPPED_MISSING_OR_STALE_GAS_ETH_QUOTE"
        try:
            gas_limit = int(quote["gas_limit"])
            gas_price_wei = int(quote["gas_price_wei"])
            eth_usd = Decimal(str(quote["eth_usdg_per_weth"] if model_budget else quote["eth_usd"]))
            quote_stamp = float(quote["quote_timestamp"])
            nonces = [int(value) for value in quote.get("nonce_by_slot", [])]
            if (not nonces and self.morpho_provider is None) or gas_limit <= 0 or gas_price_wei <= 0 or eth_usd <= 0:
                raise ValueError("nonpositive or incomplete quote")
        except (InvalidOperation, ValueError, TypeError, KeyError):
            return None, "SKIPPED_INVALID_GAS_ETH_NONCE_QUOTE"
        worst = (Decimal(gas_limit * gas_price_wei) / Decimal(10**18) * eth_usd * Decimal("1.20"))
        worst = worst.quantize(Decimal("0.00000001"), rounding=ROUND_UP)
        request = {"borrower": event["borrower"], "seized_assets": seized_raw,
                   "repaid_shares": repaid_raw,
                   "min_profit_usdg": self.min_profit_usdg,
                   "market_params": {"loan_token": params.get("loan_token", "0x5fc5360d0400a0fd4f2af552add042d716f1d168"),
                                     "collateral_token": params.get("collateral_token", "0x63c12667638f2ae6fc6ae09b43d98ec84a8586ea"),
                                     "oracle": params.get("oracle", "0xcde9599059f8ae6d6b9f33a0af7877827ec75f16"),
                                     "irm": params.get("irm", "0x2bd3d5965b26b51814ac95127b2b80dd6ccc0fa1"),
                                     "lltv": int(params.get("lltv", LLTV_BY_MARKET.get(market, 0)))}}
        intent = {"event_id": event["event_id"], "market": market,
                  "contract_address": self.contract_address,
                  "requests": [request], "gas_limit": gas_limit,
                  "gas_price_wei": gas_price_wei,
                  "gas_limit_calibration_status": getattr(self, "gas_calibration_status", "CALIBRATION_PENDING"),
                  "eth_usd": None if model_budget else str(eth_usd),
                  "eth_usd_model": str(eth_usd) if model_budget else None,
                  "worst_case_gas_usd": None if model_budget else str(worst),
                  "worst_case_gas_usd_model": str(worst) if model_budget else None,
                  "nonce_by_slot": nonces,
                  "budget_basis": "MODEL_USDG_USD_1" if model_budget else "USD_REFERENCE",
                  "real_usd_cost_status": "UNKNOWN" if model_budget else "REFERENCE_AVAILABLE",
                  "usdg_usd_assumption": "1" if model_budget else None,
                  "eth_usdg_per_weth": str(eth_usd) if model_budget else None,
                  "quote_unit": quote_unit,
                  "quote_timestamp": quote_stamp, "quote_age_s": time.time() - quote_stamp,
                  "chain_id": CHAIN_ID,
                  "position_provenance": {key: position.get(key) for key in
                     ("block_number", "block_hash", "block_timestamp", "provenance")},
                  "quote_provenance": {key: quote.get(key) for key in
                     ("quote_source", "quote_unit", "price_pool", "block_number", "block_hash", "block_timestamp")}}
        return intent, None

    def run_once(self) -> dict[str, int]:
        self._observe_clock()
        rows, self.prediction_offset = read_predictions(self.predictions, self.prediction_offset)
        source_events, self.event_offset = read_predictions(self.source_events, self.event_offset)
        self.source_event_count += len(source_events)
        source_fresh = self._source_fresh()
        quote = self._quote()
        quote_stamp = str(quote.get("quote_timestamp", "")) if quote else "missing"
        existing = load_intents(self.calls)
        built = skipped = 0
        for prediction in rows:
            positions = {str(row.get("u", "")).lower(): row for row in prediction.get("top", [])}
            eligible = list(eligible_r007_events(prediction, now_s=time.time(),
                                                   max_age_s=self.heartbeat_max_age_s))
            current_ids = {str(event["event_id"]) for event in eligible}
            market = str(prediction.get("market", "")).lower()
            for event_id, (previous, _position, _prediction_time) in list(self.pending_events.items()):
                if (str(previous.get("market", "")).lower() == market
                        and event_id not in current_ids):
                    self.pending_events.pop(event_id, None)
            for event in eligible:
                self.pending_events[event["event_id"]] = (
                    event, positions.get(str(event.get("borrower", "")).lower(), {}),
                    int(prediction.get("t", prediction.get("ts", 0)) or 0))
        for event_id, (event, position, prediction_time) in list(self.pending_events.items()):
            if prediction_time <= 0 or time.time() - prediction_time > self.heartbeat_max_age_s:
                self._skip(event, "SKIPPED_STALE_PREDICTION", quote_stamp)
                skipped += 1
                continue
            if int(event["t_star"]) <= int(time.time()):
                self._skip(event, "SKIPPED_EXPIRED_T_STAR", quote_stamp)
                self.pending_events.pop(event_id, None)
                skipped += 1
                continue
            if int(event["t_star"]) - time.time() > self.intent_lookahead_s:
                continue
            if not source_fresh:
                self._skip(event, "SKIPPED_STALE_T8_HEARTBEAT", quote_stamp)
                skipped += 1
                continue
            previous = existing.get(event_id)
            if previous and time.time() - float(previous.get("adapter_built_at", 0)) < self.quote_refresh_s:
                continue
            if (self.morpho_provider is not None and self.quote_provider is not None
                    and time.time() - self.last_provider_query.get(event_id, 0) < self.quote_refresh_s):
                continue
            if self.morpho_provider is not None and self.quote_provider is not None:
                try:
                    self.last_provider_query[event_id] = time.time()
                    snapshot = self.morpho_provider.rpc.snapshot()
                    position = self.morpho_provider.position(event["market"], event["borrower"], snapshot)
                    quote = (self.quote_provider.quote(self.gas_limit, snapshot)
                             if self.gas_limit is not None else None)
                    quote_stamp = str(quote.get("quote_timestamp", "missing")) if quote else "missing"
                    intent, reason = self._build(event, position, quote)
                    self.rpc_calls = self.morpho_provider.rpc.request_count
                except (RpcError, ValueError, TypeError) as exc:
                    intent, reason = None, f"SKIPPED_ONCHAIN_STATE_UNAVAILABLE:{type(exc).__name__}"
            else:
                intent, reason = self._build(event, position, quote)
            if reason:
                self._skip(event, reason, quote_stamp)
                skipped += 1
                continue
            previous = existing.get(event_id)
            stable = ("market", "requests", "gas_limit", "gas_price_wei", "eth_usd",
                      "eth_usd_model", "budget_basis", "nonce_by_slot")
            if previous and all(previous.get(field) == intent.get(field) for field in stable):
                if time.time() - float(previous.get("adapter_built_at", 0)) < self.quote_refresh_s:
                    continue
            intent["adapter_built_at"] = time.time()
            append_jsonl(self.calls, intent)
            append_jsonl(self.events, {"at_ns": time.time_ns(), "event_id": event_id,
                                       "status": "CALL_INTENT_READY", "mode": "RESEARCH_ADAPTER",
                                       "amount_source": "raw_predictor_units",
                                       "gas_quote_timestamp": intent["quote_timestamp"]})
            existing[event_id] = intent
            built += 1
        self.cycle += 1
        hb = {"at_ns": time.time_ns(), "cycle": self.cycle, "source_fresh": source_fresh,
              "quote_fresh": quote is not None, "prediction_offset": self.prediction_offset,
              "event_offset": self.event_offset, "source_events_seen": self.source_event_count,
              "call_intents_built": built,
              "events_skipped": skipped, "rpc_calls": self.rpc_calls,
              "rpc_setup_error": self.rpc_setup_error,
              "clock_calibration_status": self.clock_calibration.get("status", "UNKNOWN"),
              "clock_offset_ms": self.clock_calibration.get("clock_offset_ms"),
              "clock_uncertainty_ms": self.clock_calibration.get("uncertainty_ms"),
              "clock_observation_count": self.clock_calibration.get("sample_count", 0),
              "heartbeat": "RUNNING"}
        append_jsonl(self.heartbeat, hb)
        return {"built": built, "skipped": skipped}

    def run(self, duration_s: float, poll_s: float) -> None:
        deadline = time.monotonic() + duration_s
        while time.monotonic() < deadline:
            self.run_once()
            time.sleep(min(poll_s, max(0, deadline - time.monotonic())))


def main() -> int:
    parser = argparse.ArgumentParser(description="T8 predictions to wsNET call-intent adapter")
    parser.add_argument("--predictions", type=Path, required=True)
    parser.add_argument("--source-heartbeat", type=Path, required=True)
    parser.add_argument("--source-events", type=Path, required=True)
    parser.add_argument("--initial-prediction-offset", type=int, default=0)
    parser.add_argument("--initial-event-offset", type=int, default=0)
    parser.add_argument("--quotes", type=Path)
    parser.add_argument("--rpc-url-env", default="LIQ_READ_RPC_URL")
    parser.add_argument("--rpc-rps", type=float, default=1.5)
    parser.add_argument("--rpc-gate-path", type=Path)
    parser.add_argument("--rpc-pool", type=Path)
    parser.add_argument("--rpc-pool-sha256")
    parser.add_argument("--rpc-measurement", type=Path)
    parser.add_argument("--rpc-measurement-sha256")
    parser.add_argument("--rpc-limiter-state-path", type=Path)
    parser.add_argument("--rpc-endpoint-alias")
    parser.add_argument("--contracts-config", type=Path,
                        default=Path(__file__).resolve().parents[2] / "config" / "contracts.toml")
    parser.add_argument("--gas-limit", type=int)
    parser.add_argument("--gas-calibration-status", choices=("CALIBRATION_PENDING", "REVIEWED"),
                        default="CALIBRATION_PENDING")
    parser.add_argument("--weth-usdg-fee-tier", type=int, default=100)
    parser.add_argument("--calls", type=Path, required=True)
    parser.add_argument("--events", type=Path, required=True)
    parser.add_argument("--heartbeat", type=Path, required=True)
    parser.add_argument("--contract-address")
    parser.add_argument("--min-profit-usdg", type=int)
    parser.add_argument("--duration-seconds", type=float, default=21_600)
    parser.add_argument("--poll-seconds", type=float, default=1.0)
    parser.add_argument("--quote-max-age-seconds", type=float, default=60.0)
    parser.add_argument("--heartbeat-max-age-seconds", type=float, default=180.0)
    parser.add_argument("--source-pid", type=int, default=24301)
    parser.add_argument("--intent-lookahead-seconds", type=float, default=120.0)
    parser.add_argument("--quote-refresh-seconds", type=float, default=35.0)
    parser.add_argument("--clock-observations", type=Path)
    parser.add_argument("--clock-calibration", type=Path)
    parser.add_argument("--clock-observations-offset", type=int, default=0)
    args = parser.parse_args()
    morpho_provider = quote_provider = None
    rpc_error = None
    try:
        if not 0 < args.rpc_rps <= 1.5:
            raise ValueError("adapter RPC pacing must be within 1.5 requests/second")
        if args.rpc_pool is not None:
            if not all((args.rpc_pool_sha256, args.rpc_measurement, args.rpc_measurement_sha256,
                        args.rpc_limiter_state_path, args.rpc_endpoint_alias)):
                raise ValueError("verified shared-pool adapter references are incomplete")
            from .operator_rpc import PublicRpcAdapter
            pool = PublicRpcAdapter(args.rpc_pool, trusted_pool_sha256=args.rpc_pool_sha256.removeprefix("0x"),
                trusted_measurement_sha256=args.rpc_measurement_sha256.removeprefix("0x"),
                measurement_evidence_path=args.rpc_measurement,
                trusted_limiter_state_path=args.rpc_limiter_state_path)
            if not any(ep.name == args.rpc_endpoint_alias and "eth_getBlockByNumber" in ep.capabilities
                       for ep in pool.endpoints):
                raise ValueError("pinned official adapter endpoint is unavailable")
            rpc = PinnedPoolReadOnlyRpc(pool, args.rpc_endpoint_alias, args.rpc_rps)
        else:
            if args.rpc_rps > 0.3:
                raise ValueError("unpooled research RPC remains capped at 0.3 requests/second")
            if args.rpc_gate_path is None:
                raise ValueError("shared external-volume RPC rate-gate path missing")
            rpc = ReadOnlyRpc(args.rpc_url_env, args.rpc_rps, args.rpc_gate_path)
        with args.contracts_config.open("rb") as config_stream:
            contract_config = tomllib.load(config_stream)
        morpho_addr = contract_config["protocols"]["morpho_blue"]["morpho_blue"]
        factory = contract_config["protocols"]["uniswap_v3"]["factory"]
        weth = contract_config["tokens"]["weth"]["address"]
        morpho_provider = MorphoReadProvider(rpc, morpho_addr)
        quote_provider = GasEthQuoteProvider(rpc, factory, weth, args.weth_usdg_fee_tier)
    except (OSError, KeyError, TypeError, ValueError, RpcError) as exc:
        rpc_error = type(exc).__name__
    except Exception as exc:
        # Pool/setup errors are reduced to class names; endpoint URLs never enter logs.
        rpc_error = type(exc).__name__
    adapter = Adapter(args.predictions, args.source_heartbeat, args.quotes, args.calls,
                      args.events, args.heartbeat, args.contract_address,
                      args.min_profit_usdg, args.quote_max_age_seconds,
                      args.heartbeat_max_age_seconds, args.source_pid,
                      args.intent_lookahead_seconds, args.quote_refresh_seconds,
                      morpho_provider, quote_provider, args.gas_limit, True,
                      args.clock_observations, args.clock_calibration,
                      args.clock_observations_offset)
    if args.initial_prediction_offset < 0 or args.initial_event_offset < 0:
        parser.error("initial offsets must be nonnegative byte positions")
    adapter.prediction_offset = args.initial_prediction_offset
    adapter.event_offset = args.initial_event_offset
    adapter.rpc_setup_error = rpc_error
    adapter.gas_calibration_status = args.gas_calibration_status
    adapter.source_events = args.source_events
    adapter.run(args.duration_seconds, args.poll_seconds)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
