"""Bounded continuous scheduler joining T8 predictions to pinned LiqWsNet call intents.

This module never constructs an RPC client or reads key material. Callers inject the
reviewed operator(s), fresh f09 chain-clock proof reader, and signer file references.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping
import fcntl
import hashlib
import json
import math
import os
import re
import time
import threading

from .intent import CHAIN_ID, IRM, LLTV, ORACLE, USDG, WSNET
from .safety import check_live_stop
from .timer import eligible_r007_events, r007_trigger_eligible

_ADDRESS = re.compile(r"^0x[0-9a-fA-F]{40}$")
_HASH = re.compile(r"^0x[0-9a-fA-F]{64}$")
_LLTV_BY_MARKET = {
    "0xaa586d26a6fe62d9c0f0948fede6e2130500ac7a655587447e2d4a37e6330589": 625000000000000000,
    "0xf47c7a7a1ff6c7444e6fcfa20a71f439e4525f4f9640fe6ba5c080f6f2a9d33f": 385000000000000000,
}


class RunnerInputError(RuntimeError):
    """A source or approval boundary is malformed, stale, or inconsistent."""


@dataclass(frozen=True)
class Candidate:
    event_id: str
    market: str
    borrower: str
    chain_tstar_ns: int
    expiry_ns: int
    request: dict[str, Any]
    source_cursor: str
    candidate_sha256: str


@dataclass(frozen=True)
class SourcePolicy:
    predictions_path: Path
    calls_path: Path
    source_heartbeat_path: Path
    adapter_heartbeat_path: Path
    contract_address: str
    min_profit_usdg: int
    expected_source_pid: int = 24301
    chain_id: int = CHAIN_ID
    heartbeat_max_age_s: float = 180.0
    prediction_max_age_s: float = 180.0
    call_max_age_s: float = 60.0
    position_max_age_s: float = 60.0
    max_due_offset_ms: int = 0

    def __post_init__(self) -> None:
        paths = (self.predictions_path, self.calls_path, self.source_heartbeat_path, self.adapter_heartbeat_path)
        if any(not path.is_absolute() or path.resolve(strict=False) != path for path in paths):
            raise ValueError("all candidate source paths must be canonical absolute references")
        if (not _ADDRESS.fullmatch(self.contract_address) or self.chain_id != CHAIN_ID
                or type(self.expected_source_pid) is not int or self.expected_source_pid <= 1
                or type(self.max_due_offset_ms) is not int or not -10_000 <= self.max_due_offset_ms <= 10_000
                or type(self.min_profit_usdg) is not int
                or self.min_profit_usdg <= 0
                or any(not 0 < age <= 180 for age in (self.heartbeat_max_age_s, self.prediction_max_age_s,
                                                        self.call_max_age_s, self.position_max_age_s))):
            raise ValueError("candidate source policy is outside the reviewed T8/LiqWsNet bounds")

    def approval_binding(self) -> dict[str, Any]:
        # Source identity and freshness are L1-bound. The send-window end is
        # separately derived from the already L1-bound attempt_plan.
        return {"predictions_path": str(self.predictions_path), "calls_path": str(self.calls_path),
                "source_heartbeat_path": str(self.source_heartbeat_path),
                "adapter_heartbeat_path": str(self.adapter_heartbeat_path),
                "expected_source_pid": self.expected_source_pid,
                "heartbeat_max_age_s": self.heartbeat_max_age_s,
                "prediction_max_age_s": self.prediction_max_age_s,
                "call_max_age_s": self.call_max_age_s, "position_max_age_s": self.position_max_age_s}


class T8JsonlCandidateSource:
    """Read-only incremental join of T8 prediction JSONL and adapter call JSONL.

    Prediction T* is taken only from the source T8 top[] row; it is never parsed from
    event_id. The adapter call is accepted only when its exact event/market/borrower,
    raw units, approved route contract, chain and block-pinned position provenance match.
    """
    def __init__(self, policy: SourcePolicy, *, clock: Callable[[], float] = time.time):
        self.policy = policy
        self.clock = clock
        self.prediction_offset = 0
        self.calls_offset = 0
        self.pending_predictions: dict[str, dict[str, Any]] = {}
        self.latest_prediction_by_market: dict[str, tuple[dict[str, Any], float]] = {}
        self.latest_calls: dict[str, dict[str, Any]] = {}
        self._candidates: dict[str, Candidate] = {}
        self.issues: list[tuple[str, str]] = []

    @staticmethod
    def _read_jsonl(path: Path, offset: int) -> tuple[list[tuple[dict[str, Any], int]], int]:
        if not path.exists():
            return [], offset
        rows: list[tuple[dict[str, Any], int]] = []
        with path.open("rb") as stream:
            stream.seek(offset)
            while True:
                start = stream.tell()
                line = stream.readline()
                if not line:
                    break
                if not line.endswith(b"\n"):
                    stream.seek(start)
                    break
                try:
                    row = json.loads(line)
                except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                    raise RunnerInputError(f"malformed JSONL row in {path.name} at byte {start}") from exc
                if not isinstance(row, dict):
                    raise RunnerInputError(f"non-object JSONL row in {path.name} at byte {start}")
                rows.append((row, stream.tell()))
            return rows, stream.tell()

    @staticmethod
    def _read_latest_json(path: Path) -> dict[str, Any]:
        try:
            value = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise RunnerInputError(f"heartbeat unavailable or invalid: {path.name}") from exc
        if not isinstance(value, dict):
            raise RunnerInputError(f"heartbeat must be a JSON object: {path.name}")
        return value

    @staticmethod
    def _read_latest_jsonl(path: Path) -> dict[str, Any]:
        rows, _ = T8JsonlCandidateSource._read_jsonl(path, 0)
        if not rows:
            raise RunnerInputError(f"adapter heartbeat has no complete row: {path.name}")
        return rows[-1][0]

    def _assert_heartbeats(self, now_s: float) -> None:
        source = self._read_latest_json(self.policy.source_heartbeat_path)
        try:
            source_pid = int(source["pid"])
            source_at = float(source["t"])
        except (KeyError, TypeError, ValueError) as exc:
            raise RunnerInputError("T8 source heartbeat lacks pid/t") from exc
        if source_pid != self.policy.expected_source_pid or not 0 <= now_s - source_at <= self.policy.heartbeat_max_age_s:
            raise RunnerInputError("T8 source heartbeat PID/freshness check failed")
        adapter = self._read_latest_jsonl(self.policy.adapter_heartbeat_path)
        try:
            at_s = int(adapter["at_ns"]) / 1e9
        except (KeyError, TypeError, ValueError) as exc:
            raise RunnerInputError("adapter heartbeat lacks at_ns") from exc
        if (adapter.get("heartbeat") != "RUNNING" or adapter.get("source_fresh") is not True
                or not 0 <= now_s - at_s <= self.policy.heartbeat_max_age_s):
            raise RunnerInputError("adapter heartbeat/source freshness check failed")

    @staticmethod
    def _raw_uint(value: Any, label: str) -> int:
        if type(value) is int and value >= 0:
            return value
        if isinstance(value, str) and re.fullmatch(r"(?:0|[1-9][0-9]*)", value):
            return int(value)
        raise RunnerInputError(f"{label} must be a nonnegative raw integer")

    def _validate_call(self, event: dict[str, Any], row: dict[str, Any], now_s: float,
                        prediction_time_s: float, *, allow_due_window: bool = False) -> Candidate:
        event_id = str(event["event_id"])
        market = str(event["market"]).lower()
        borrower = str(event["borrower"]).lower()
        if not _HASH.fullmatch(market) or not _ADDRESS.fullmatch(borrower):
            raise RunnerInputError("prediction market/borrower identifiers are malformed")
        if (row.get("event_id") != event_id or str(row.get("market", "")).lower() != market
                or row.get("chain_id") != self.policy.chain_id
                or self.policy.chain_id != CHAIN_ID
                or not isinstance(row.get("contract_address"), str)
                or row["contract_address"].lower() != self.policy.contract_address.lower()):
            raise RunnerInputError("call intent event/market/chain/contract mismatch")
        try:
            built_at = float(row["adapter_built_at"])
            t_star = int(event["t_star"])
        except (KeyError, TypeError, ValueError) as exc:
            raise RunnerInputError("prediction T* or adapter build time is absent") from exc
        # Chain block time is second-quantized and can differ from host by the reviewed <=2s bound.
        source_expiry_s = t_star + (self.policy.max_due_offset_ms + 250) / 1000
        if source_expiry_s < now_s:
            raise RunnerInputError("approved event window expired")
        if (not math.isfinite(built_at) or not 0 <= now_s - built_at <= self.policy.call_max_age_s
                or not 0 <= now_s - prediction_time_s <= self.policy.prediction_max_age_s):
            raise RunnerInputError("prediction/call is stale or T* has passed")
        prediction_state = self.latest_prediction_by_market.get(market)
        if prediction_state is None:
            raise RunnerInputError("current market prediction is unavailable")
        prediction, prediction_time = prediction_state
        position = next((item for item in prediction.get("top", [])
                         if isinstance(item, dict)
                         and str(item.get("u", "")).lower() == borrower
                         and item.get("T", item.get("T*", item.get("t_star"))) == t_star), None)
        if position is None:
            raise RunnerInputError("current T8 prediction no longer contains this borrower/T*")
        eligible, reason = r007_trigger_eligible(
            prediction, position, now_s=now_s, max_age_s=self.policy.prediction_max_age_s,
            allow_due_window=allow_due_window)
        if not eligible or prediction_time != prediction_time_s:
            raise RunnerInputError(f"R007 condition gate closed: {reason}")
        requests = row.get("requests")
        if not isinstance(requests, list) or len(requests) != 1 or not isinstance(requests[0], dict):
            raise RunnerInputError("adapter must supply exactly one request")
        request = requests[0]
        if not isinstance(request.get("borrower"), str) or request["borrower"].lower() != borrower:
            raise RunnerInputError("request borrower does not match T8 event")
        params = request.get("market_params")
        if not isinstance(params, dict):
            raise RunnerInputError("request market parameters are missing")
        expected_lltv = _LLTV_BY_MARKET.get(market)
        expected_params = {"loan_token": USDG.lower(), "collateral_token": WSNET.lower(),
                           "oracle": ORACLE.lower(), "irm": IRM.lower()}
        actual_params = {key: str(params.get(key, "")).lower() for key in expected_params}
        if (expected_lltv is None or actual_params != expected_params
                or type(params.get("lltv")) is not int or params["lltv"] != expected_lltv):
            raise RunnerInputError("request parameters do not match the approved wsNET/USDG market")
        seized = self._raw_uint(request.get("seized_assets"), "seized_assets")
        repaid = self._raw_uint(request.get("repaid_shares"), "repaid_shares")
        if (seized > 0) == (repaid > 0):
            raise RunnerInputError("request must specify exactly one positive raw amount")
        if self._raw_uint(request.get("min_profit_usdg"), "min_profit_usdg") != self.policy.min_profit_usdg:
            raise RunnerInputError("request min_profit_usdg differs from approved raw threshold")
        provenance = row.get("position_provenance")
        if not isinstance(provenance, dict) or provenance.get("provenance") != "morpho_position_eth_call_blockhash":
            raise RunnerInputError("position does not carry approved block-hash-pinned Morpho provenance")
        block_hash = provenance.get("block_hash")
        if not isinstance(block_hash, str) or not _HASH.fullmatch(block_hash):
            raise RunnerInputError("position block hash is malformed")
        try:
            block_timestamp = float(provenance["block_timestamp"])
            block_number = self._raw_uint(provenance["block_number"], "position block_number")
        except (KeyError, TypeError, ValueError) as exc:
            raise RunnerInputError("position block timestamp/number is missing") from exc
        if block_number <= 0 or not 0 <= now_s - block_timestamp <= self.policy.position_max_age_s:
            raise RunnerInputError("Morpho position snapshot is stale or from a future block")
        # This digest binds economic intent only. Position block provenance is validated
        # on every poll/send, but normal fresh block advancement must not cancel an unchanged
        # pre-signed request.
        canonical = json.dumps({"event_id": event_id, "market": market, "borrower": borrower,
                                "request": request, "contract": row["contract_address"].lower(),
                                "chain_id": row["chain_id"]},
                               sort_keys=True, separators=(",", ":")).encode()
        expiry = int(min(prediction_time_s + self.policy.prediction_max_age_s,
                         built_at + self.policy.call_max_age_s,
                         block_timestamp + self.policy.position_max_age_s, source_expiry_s) * 1e9)
        return Candidate(event_id, market, borrower, t_star * 1_000_000_000, expiry,
                         dict(request), f"{self.prediction_offset}:{self.calls_offset}",
                         hashlib.sha256(canonical).hexdigest())

    def poll(self, *, now_s: float | None = None,
             allow_due_event_ids: set[str] | None = None) -> list[Candidate]:
        now = self.clock() if now_s is None else now_s
        self._assert_heartbeats(now)
        predictions, self.prediction_offset = self._read_jsonl(self.policy.predictions_path, self.prediction_offset)
        calls, self.calls_offset = self._read_jsonl(self.policy.calls_path, self.calls_offset)
        self.issues = []
        for row, cursor in predictions:
            raw_market = row.get("market")
            if not isinstance(raw_market, str) or not _HASH.fullmatch(raw_market):
                raise RunnerInputError("T8 prediction market is missing or malformed")
            market_key = raw_market.lower()
            stamp_value = row.get("t", row.get("ts"))
            try:
                prediction_time = float(stamp_value)
            except (TypeError, ValueError):
                prediction_time = float("nan")
            self.latest_prediction_by_market[market_key] = (row, prediction_time)
            eligible = list(eligible_r007_events(row, now_s=now,
                max_age_s=self.policy.prediction_max_age_s,
                allow_due_event_ids=allow_due_event_ids))
            current_ids = {str(event["event_id"]) for event in eligible}
            for event_id, pending in list(self.pending_predictions.items()):
                if str(pending["event"].get("market", "")).lower() == market_key and event_id not in current_ids:
                    self.issues.append((event_id, "R007 condition gate closed by latest prediction"))
                    self.acknowledge(event_id)
            for event in eligible:
                event_id = str(event["event_id"])
                previous = self.pending_predictions.get(event_id)
                if previous is None or prediction_time >= previous["prediction_time_s"]:
                    self.pending_predictions[event_id] = {"event": event, "prediction_time_s": prediction_time,
                                                          "cursor": cursor, "prediction": row}
        for row, _cursor in calls:
            event_id = row.get("event_id")
            if isinstance(event_id, str):
                self.latest_calls[event_id] = row
        candidates: list[Candidate] = []
        for event_id, pending in list(self.pending_predictions.items()):
            row = self.latest_calls.get(event_id)
            if row is None:
                try:
                    expired = (now - float(pending["prediction_time_s"]) > self.policy.prediction_max_age_s
                               or int(pending["event"]["t_star"]) <= now)
                except (TypeError, ValueError, KeyError):
                    expired = True
                if expired:
                    self.issues.append((event_id, "prediction_expired_before_matching_call"))
                    self.acknowledge(event_id)
                continue
            try:
                candidate = self._validate_call(pending["event"], row, now,
                    pending["prediction_time_s"],
                    allow_due_window=str(event_id) in (allow_due_event_ids or set()))
            except RunnerInputError as exc:
                self.issues.append((event_id, str(exc)))
                self.acknowledge(event_id)
                continue
            self._candidates[event_id] = candidate
            candidates.append(candidate)
        return candidates

    def acknowledge(self, event_id: str) -> None:
        self.pending_predictions.pop(event_id, None)
        self.latest_calls.pop(event_id, None)
        self._candidates.pop(event_id, None)

    def export_state(self) -> dict[str, Any]:
        return {"prediction_offset": self.prediction_offset, "calls_offset": self.calls_offset,
                "pending_predictions": self.pending_predictions, "latest_calls": self.latest_calls}

    def restore_state(self, state: Mapping[str, Any]) -> None:
        for field_name in ("prediction_offset", "calls_offset"):
            value = state.get(field_name, 0)
            if type(value) is not int or value < 0:
                raise RunnerInputError("journalled source cursor is malformed")
            setattr(self, field_name, value)
        pending = state.get("pending_predictions", {})
        latest = state.get("latest_calls", {})
        if not isinstance(pending, dict) or not isinstance(latest, dict):
            raise RunnerInputError("journalled pending source state is malformed")
        self.pending_predictions = {str(k): dict(v) for k, v in pending.items()
                                    if isinstance(v, dict)}
        self.latest_calls = {str(k): dict(v) for k, v in latest.items()
                             if isinstance(v, dict)}


@dataclass(frozen=True)
class RunnerPolicy:
    max_duration_s: float
    poll_interval_s: float = 0.05
    receipt_reconcile_interval_s: float = 1.0
    max_consecutive_failures: int = 3
    max_outstanding: int = 3
    pre_sign_lead_ms: int = 25_000
    pre_sign_tolerance_ms: int = 250
    max_send_lateness_ms: int = 250
    heartbeat_interval_s: float = 1.0

    def __post_init__(self) -> None:
        if (self.max_duration_s <= 0 or self.max_duration_s > 21_600
                or self.poll_interval_s <= 0 or self.heartbeat_interval_s < 1.0
                or self.receipt_reconcile_interval_s < 1.0
                or not 1 <= self.max_consecutive_failures <= 10
                or not 1 <= self.max_outstanding <= 3
                or self.pre_sign_lead_ms != 25_000
                or not 0 <= self.pre_sign_tolerance_ms <= 1000
                or not 0 <= self.max_send_lateness_ms <= 1000):
            raise ValueError("runner policy exceeds reviewed bounds")


@dataclass
class _Scheduled:
    candidate: Candidate
    executor: str
    route: str
    offset_ms: int
    operator: Any
    signer_loader: Callable[[], Any]
    host_due_ns: int
    preflight: Any = None
    preflight_future: Any = None
    prepared: Any = None
    dispatch_future: Any = None
    terminal: bool = False
    result: dict[str, Any] | None = None


class ContinuousRunner:
    """Bounded driver for core operator APIs; the operator remains the only sign/send gate."""
    def __init__(self, *, operators_by_route: Mapping[str, Any],
                 signer_loaders: Mapping[str, Callable[[], Any]],
                 source: T8JsonlCandidateSource, journal: Any,
                 clock_proof_reader: Callable[[], dict[str, Any]], live_stop: Path,
                 policy: RunnerPolicy, monotonic: Callable[[], float] = time.monotonic,
                 wall_time_ns: Callable[[], int] = time.time_ns,
                 sleep: Callable[[float], None] = time.sleep,
                 executor_factory: Callable[..., Any] | None = None):
        self.operators = dict(operators_by_route)
        if not self.operators:
            raise RunnerInputError("at least one reviewed route operator is required")
        self.signer_loaders = {key.lower(): value for key, value in signer_loaders.items()}
        self.source, self.journal = source, journal
        self.clock_proof_reader, self.live_stop, self.policy = clock_proof_reader, live_stop, policy
        self.monotonic, self.wall_time_ns, self.sleep = monotonic, wall_time_ns, sleep
        self._executor_factory = executor_factory
        self._future_pool = None
        self._preflight_pool = None
        self._reconcile_pool = None
        self._reconcile_future = None
        self._source_lock = threading.RLock()
        self._scheduled: dict[tuple[str, str], _Scheduled] = {}
        self._seen: set[tuple[str, str]] = set()
        self._failure_streak = 0
        self._last_reconcile = 0.0
        self._last_heartbeat = 0.0
        self._last_clock_proof: dict[str, Any] = {}
        self._stopped = False
        self.broadcasts = 0
        self.send_outcomes_unknown = 0
        self.skipped_receipts = 0
        self.unknown_receipts = 0
        self._reconciled_terminal_attempts: set[str] = set()
        self._plan = self._load_pinned_plan()
        journal_paths = {str(Path(op.journal.path).resolve(strict=False)) for op in self.operators.values()}
        if len(journal_paths) != 1:
            raise RunnerInputError("all route operators must share one canonical operator journal")
        self._lock_stream = Path(next(iter(journal_paths)) + ".runner.lock").open("a+")
        try:
            fcntl.flock(self._lock_stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            self._lock_stream.close()
            raise RunnerInputError("another runner process holds the canonical singleton lock") from exc
        self._restore_journal()

    def _load_pinned_plan(self) -> list[dict[str, Any]]:
        plans = []
        global_docs = []
        for route, operator in self.operators.items():
            approval = operator.approval
            if approval.route != route:
                raise RunnerInputError("operator route differs from its Level-1-pinned approval")
            plan = approval.document.get("attempt_plan")
            if not isinstance(plan, list) or not plan:
                raise RunnerInputError("externally pinned attempt_plan is required")
            plans.append(plan)
            global_doc = dict(approval.document)
            global_doc.pop("route", None)
            global_doc.pop("blockrazor", None)
            global_doc.pop("level1_approval", None)
            global_docs.append(json.dumps(global_doc, sort_keys=True, separators=(",", ":")))
            approved_source = approval.document.get("candidate_source")
            if not isinstance(approved_source, dict) or json.dumps(approved_source, sort_keys=True, separators=(",", ":")) != json.dumps(self.source.policy.approval_binding(), sort_keys=True, separators=(",", ":")):
                raise RunnerInputError("T8 predictions/calls/heartbeat paths and thresholds must match external manifest pins")
            journal_ref = str(Path(approval.document["operator_journal_path"]).resolve(strict=False))
            if journal_ref != str(Path(operator.journal.path).resolve(strict=False)):
                raise RunnerInputError("operator journal differs from manifest-pinned canonical path")
            if int(approval.document.get("min_profit_usdg", -1)) != self.source.policy.min_profit_usdg:
                raise RunnerInputError("source min_profit_usdg differs from Level-1-pinned raw threshold")
        if any(doc != global_docs[0] for doc in global_docs[1:]):
            raise RunnerInputError("route manifests disagree on globally pinned approvals, limits, quote or addresses")
        first = json.dumps(plans[0], sort_keys=True, separators=(",", ":"))
        if any(json.dumps(plan, sort_keys=True, separators=(",", ":")) != first for plan in plans[1:]):
            raise RunnerInputError("route operators do not share the same externally pinned attempt_plan")
        plan = plans[0]
        seen_executors: set[str] = set()
        last_offset: int | None = None
        blockrazor_count = 0
        for row in plan:
            if not isinstance(row, dict):
                raise RunnerInputError("attempt_plan row is malformed")
            executor = row.get("executor")
            route = row.get("route")
            offset = row.get("offset_ms")
            if (not isinstance(executor, str) or not _ADDRESS.fullmatch(executor)
                    or route not in {"blockrazor", "official_rpc"}
                    or type(offset) is not int or offset < -30_000 or offset > 30_000
                    or executor.lower() in seen_executors):
                raise RunnerInputError("attempt_plan executor/route/offset is invalid")
            operator = self.operators.get(route)
            if operator is None or executor.lower() not in {a.lower() for a in operator.approval.document["executors"]}:
                raise RunnerInputError("attempt_plan route/executor lacks its own approved operator")
            if executor.lower() not in self.signer_loaders:
                raise RunnerInputError("attempt_plan executor has no file-reference signer loader")
            if last_offset is not None and offset - last_offset < 1000:
                raise RunnerInputError("attempt_plan due offsets must be strictly staggered by at least 1000ms")
            if route == "blockrazor":
                blockrazor_count += 1
            last_offset = offset
            seen_executors.add(executor.lower())
        if blockrazor_count > 1:
            raise RunnerInputError("BlockRazor is limited to one attempt per candidate")
        if len(plan) > 3 or len(plan) > int(self.operators[next(iter(self.operators))].approval.document["limits"]["max_attempts_per_event"]):
            raise RunnerInputError("attempt_plan exceeds K or three approved EOAs")
        # Every route must own its own pinned operator; no caller may override route per transaction.
        canonical_journals = {str(Path(op.approval.document["operator_journal_path"]).resolve(strict=False))
                              for op in self.operators.values()}
        if len(canonical_journals) != 1 or canonical_journals != {str(Path(next(iter(self.operators.values())).journal.path).resolve(strict=False))}:
            raise RunnerInputError("route approvals must pin the same canonical shared journal")
        contracts = {str(op.approval.document["contract_address"]).lower() for op in self.operators.values()}
        if len(contracts) != 1 or self.source.policy.contract_address.lower() not in contracts:
            raise RunnerInputError("candidate source and all route approvals must pin the same contract")
        return [dict(row, executor=row["executor"].lower()) for row in plan]

    def _restore_journal(self) -> None:
        rows = self.journal.read_rows()
        heartbeat = next((row for row in reversed(rows) if row.get("phase") == "RUNNER_HEARTBEAT"), None)
        if heartbeat is not None:
            expected_source = hashlib.sha256(json.dumps(self.source.policy.approval_binding(),
                sort_keys=True, separators=(",", ":")).encode()).hexdigest()
            expected_plan = hashlib.sha256(json.dumps(self._plan, sort_keys=True,
                separators=(",", ":")).encode()).hexdigest()
            if (heartbeat.get("source_binding_sha256") != expected_source
                    or heartbeat.get("attempt_plan_sha256") != expected_plan):
                raise RunnerInputError("journal runner state belongs to different source/attempt-plan pins")
            state = heartbeat.get("source_state")
            if isinstance(state, dict):
                self.source.restore_state(state)
        self._failure_streak = 0
        terminal_receipts: set[str] = set()
        deterministic_failures: set[tuple[str, str, str, str]] = set()
        for row in rows:
            phase = row.get("phase")
            if phase == "RUNNER_HEARTBEAT":
                value = row.get("consecutive_failures", 0)
                if type(value) is not int or value < 0:
                    raise RunnerInputError("journal runner failure checkpoint is malformed")
                self._failure_streak = value
                if row.get("stopped") is True:
                    self._stopped = True
            elif phase == "RECEIPT":
                attempt_id = str(row.get("attempt_id", ""))
                outcome = row.get("liquidation_outcome")
                if attempt_id and attempt_id not in terminal_receipts:
                    terminal_receipts.add(attempt_id)
                    self._reconciled_terminal_attempts.add(attempt_id)
                    if outcome == "FAIL":
                        self._failure_streak += 1
                    elif outcome == "SUCCESS":
                        self._failure_streak = 0
                    # SKIPPED is terminal but neither a failure nor profitable success.
            elif phase == "RUNNER_EVENT_SEEN":
                executor = str(row.get("executor", "")).lower()
                event_id = row.get("event_id")
                if isinstance(event_id, str) and executor:
                    self._seen.add((event_id, executor))
                status = str(row.get("status", ""))
                if status in {"PREFLIGHT_FAILED", "PREPARE_FAILED", "PREFLIGHT_WINDOW_MISSED",
                              "MISSED_PRESIGN_WINDOW", "DISPATCH_WINDOW_MISSED", "DISPATCH_FAILED"}:
                    identity = (str(event_id or ""), executor, status,
                                str(row.get("candidate_sha256", "")))
                    if identity not in deterministic_failures:
                        deterministic_failures.add(identity)
                        self._failure_streak += 1
            elif phase == "RUNNER_STOPPED":
                self._stopped = True
        if self._failure_streak >= self.policy.max_consecutive_failures:
            if not self._stopped:
                self._append("RUNNER_STOPPED", reason="restored_consecutive_failures_limit",
                             failures=self._failure_streak)
            self._stopped = True
        elif heartbeat is not None and heartbeat.get("stopped") is True:
            self._stopped = True

    def _append(self, phase: str, *, event_id: str = "", **fields: Any) -> None:
        self.journal.append_runner_record({"phase": phase, "event_id": event_id,
                                           "at_ns": self.wall_time_ns(), **fields})

    def _heartbeat(self, *, force: bool = False) -> None:
        now = self.monotonic()
        if not force and now - self._last_heartbeat < self.policy.heartbeat_interval_s:
            return
        source_binding = json.dumps(self.source.policy.approval_binding(), sort_keys=True,
                                    separators=(",", ":")).encode()
        plan_binding = json.dumps(self._plan, sort_keys=True, separators=(",", ":")).encode()
        self._append("RUNNER_HEARTBEAT", source_state=self.source.export_state(),
                     source_binding_sha256=hashlib.sha256(source_binding).hexdigest(),
                     attempt_plan_sha256=hashlib.sha256(plan_binding).hexdigest(),
                     pending=len(self._scheduled), consecutive_failures=self._failure_streak,
                     stopped=self._stopped, confirmed_submissions=self.broadcasts,
                     unknown_send_outcomes=self.send_outcomes_unknown,
                     skipped_receipts=self.skipped_receipts, unknown_receipts=self.unknown_receipts,
                     chain_clock_proof=dict(self._last_clock_proof),
                     runner_scope="continuous_candidate_scheduler")
        self._last_heartbeat = now

    def _record_failure(self, reason: str, event_id: str = "") -> None:
        self._failure_streak += 1
        if self._failure_streak >= self.policy.max_consecutive_failures and not self._stopped:
            self._stopped = True
            self._append("RUNNER_STOPPED", event_id=event_id, reason="consecutive_failures_limit",
                         failures=self._failure_streak, last_error=reason[:160])

    def _proof(self) -> tuple[float, float]:
        proof = self.clock_proof_reader()
        if not isinstance(proof, dict) or proof.get("status") != "LEARNED":
            raise RunnerInputError("fresh f09 chain-clock proof is not LEARNED")
        offset = float(proof["clock_offset_ms"]); uncertainty = float(proof["uncertainty_ms"])
        if not math.isfinite(offset) or not math.isfinite(uncertainty) or uncertainty < 0:
            raise RunnerInputError("chain-clock proof has invalid offset/uncertainty")
        if uncertainty > self.policy.pre_sign_tolerance_ms:
            raise RunnerInputError("chain-clock uncertainty exceeds pre-sign tolerance")
        self._last_clock_proof = {key: proof[key] for key in (
            "source", "observations_sha256", "calibration_sha256",
            "latest_valid_observation_ns", "computed_at_ns") if key in proof}
        self._last_clock_proof.update({"status": "LEARNED", "clock_offset_ms": offset,
                                       "uncertainty_ms": uncertainty})
        return offset, uncertainty

    def _schedule_candidate(self, candidate: Candidate, offset_ms: float) -> None:
        added = False
        for row in self._plan:
            executor = row["executor"]
            key = (candidate.event_id, executor)
            due_ns = candidate.chain_tstar_ns + int(row["offset_ms"] * 1_000_000)
            host_due_ns = due_ns - int(offset_ms * 1_000_000)
            if key in self._scheduled:
                scheduled = self._scheduled[key]
                if scheduled.terminal:
                    continue
                changed = scheduled.candidate.candidate_sha256 != candidate.candidate_sha256
                if changed and scheduled.dispatch_future is None and (scheduled.prepared is not None or scheduled.preflight is not None or scheduled.preflight_future is not None):
                    # Read-only preflight snapshots and unsent signatures are both invalidated
                    # by a material intent change. No second signing attempt is made.
                    if scheduled.prepared is not None:
                        scheduled.operator.cancel_prepared(scheduled.prepared, "candidate source digest changed")
                    scheduled.prepared = None
                    scheduled.preflight = None
                    scheduled.terminal = True
                    self._append("RUNNER_EVENT_SEEN", event_id=candidate.event_id, executor=executor,
                                 route=scheduled.route, offset_ms=scheduled.offset_ms,
                                 status="CANCELLED_SOURCE_CHANGED",
                                 candidate_sha256=candidate.candidate_sha256)
                elif scheduled.prepared is None and scheduled.preflight is None and scheduled.preflight_future is None:
                    # Refresh raw request and position provenance before any preflight.
                    scheduled.candidate = candidate
                    scheduled.host_due_ns = host_due_ns
                elif changed and scheduled.dispatch_future is not None:
                    # Active dispatch owns the final zero-I/O source check after pacing.
                    continue
                elif changed:
                    continue
                elif scheduled.prepared is None and scheduled.dispatch_future is None:
                    # Same economic input with fresh position provenance remains valid.
                    scheduled.candidate = candidate
                elif scheduled.prepared is not None:
                    # Keep current validated block provenance while preserving the already
                    # prepared economic request and due time.
                    scheduled.candidate = candidate
                continue
            if key in self._seen:
                continue
            self._scheduled[key] = _Scheduled(candidate, executor, row["route"], row["offset_ms"],
                self.operators[row["route"]], self.signer_loaders[executor], host_due_ns)
            added = True
        active = any(item.candidate.event_id == candidate.event_id and not item.terminal
                     for item in self._scheduled.values())
        if not added and not active and all((candidate.event_id, row["executor"]) in self._seen
                                            for row in self._plan):
            self.source.acknowledge(candidate.event_id)

    def _make_preflight_executor(self):
        if self._preflight_pool is None:
            from concurrent.futures import ThreadPoolExecutor
            self._preflight_pool = ThreadPoolExecutor(max_workers=self.policy.max_outstanding,
                                                       thread_name_prefix="liq-preflight")
        return self._preflight_pool

    def _preflight_due(self, now_ns: int, offset_ms: float) -> None:
        # Read-only RPC and live quote refresh must complete before the fixed 25-second
        # signer window. A 60-second snapshot TTL plus 25-second signer lead gives 85s;
        # start at first observation inside that bound, never sign from a stale snapshot.
        for key, item in self._scheduled.items():
            if self._stopped:
                break
            if item.terminal or item.preflight is not None or item.preflight_future is not None:
                continue
            if item.prepared is not None:
                continue
            item.host_due_ns = item.candidate.chain_tstar_ns + int(item.offset_ms * 1_000_000)
            item.host_due_ns -= int(offset_ms * 1_000_000)
            lead_ms = (item.host_due_ns - now_ns) / 1_000_000
            if lead_ms > self.policy.pre_sign_lead_ms + 60_000:
                continue
            if now_ns >= item.candidate.expiry_ns:
                continue
            check_live_stop(item.operator.live_stop)
            try:
                self._assert_candidate_current(item)
            except Exception as exc:
                item.terminal = True
                self._seen.add(key)
                self._append("RUNNER_EVENT_SEEN", event_id=item.candidate.event_id,
                             executor=item.executor, route=item.route, offset_ms=item.offset_ms,
                             status="CANCELLED_R007_BEFORE_PREFLIGHT", error_type=type(exc).__name__,
                             candidate_sha256=item.candidate.candidate_sha256)
                continue
            item.preflight_future = self._make_preflight_executor().submit(
                item.operator.preflight, item.candidate.event_id, item.candidate.request,
                item.executor, chain_tstar_ns=item.candidate.chain_tstar_ns,
                due_at_ns=item.host_due_ns, candidate_sha256=item.candidate.candidate_sha256)

    def _collect_preflights(self) -> None:
        for key, item in list(self._scheduled.items()):
            future = item.preflight_future
            if future is None or not future.done():
                continue
            item.preflight_future = None
            if item.terminal:
                continue
            try:
                item.preflight = future.result()
            except Exception as exc:
                item.terminal = True
                self._seen.add(key)
                self._append("RUNNER_EVENT_SEEN", event_id=item.candidate.event_id,
                             executor=item.executor, route=item.route, offset_ms=item.offset_ms,
                             status="PREFLIGHT_FAILED", error_type=type(exc).__name__,
                             candidate_sha256=item.candidate.candidate_sha256)
                self._record_failure(type(exc).__name__, item.candidate.event_id)

    def _prepare_due(self, now_ns: int, offset_ms: float) -> None:
        for key, item in list(self._scheduled.items()):
            if self._stopped:
                break
            if item.prepared is not None or item.terminal:
                continue
            if now_ns >= item.candidate.expiry_ns:
                self._append("RUNNER_EVENT_SEEN", event_id=item.candidate.event_id, executor=item.executor,
                             route=item.route, offset_ms=item.offset_ms, status="EXPIRED_BEFORE_PREPARE",
                             candidate_sha256=item.candidate.candidate_sha256)
                self._seen.add(key); item.terminal = True
                continue
            lead_ms = (item.host_due_ns - now_ns) / 1_000_000
            if item.preflight is None:
                if lead_ms < self.policy.pre_sign_lead_ms - self.policy.pre_sign_tolerance_ms:
                    self._append("RUNNER_EVENT_SEEN", event_id=item.candidate.event_id, executor=item.executor,
                                 route=item.route, offset_ms=item.offset_ms, status="PREFLIGHT_WINDOW_MISSED",
                                 candidate_sha256=item.candidate.candidate_sha256)
                    self._seen.add(key); item.terminal = True
                    self._record_failure("preflight_window_missed", item.candidate.event_id)
                continue
            if lead_ms > self.policy.pre_sign_lead_ms + self.policy.pre_sign_tolerance_ms:
                continue
            if lead_ms < self.policy.pre_sign_lead_ms - self.policy.pre_sign_tolerance_ms:
                self._append("RUNNER_EVENT_SEEN", event_id=item.candidate.event_id, executor=item.executor,
                             route=item.route, offset_ms=item.offset_ms, status="MISSED_PRESIGN_WINDOW",
                             candidate_sha256=item.candidate.candidate_sha256)
                self._seen.add(key); item.terminal = True
                self._record_failure("missed_presign_window", item.candidate.event_id)
                continue
            check_live_stop(item.operator.live_stop)
            # Final source revalidation before core consumes one-time preflight and signs.
            try:
                self._assert_candidate_current(item)
            except Exception as exc:
                item.terminal = True; self._seen.add(key)
                self._append("RUNNER_EVENT_SEEN", event_id=item.candidate.event_id,
                             executor=item.executor, route=item.route, offset_ms=item.offset_ms,
                             status="CANCELLED_SOURCE_CHANGED", error_type=type(exc).__name__,
                             candidate_sha256=item.candidate.candidate_sha256)
                continue
            self._append("RUNNER_EVENT_SEEN", event_id=item.candidate.event_id, executor=item.executor,
                         route=item.route, offset_ms=item.offset_ms, status="PREPARE_STARTED",
                         candidate_sha256=item.candidate.candidate_sha256)
            self._seen.add(key)
            try:
                item.prepared = item.operator.prepare(item.candidate.event_id, item.candidate.request,
                    item.executor, item.signer_loader, item.host_due_ns,
                    chain_tstar_ns=item.candidate.chain_tstar_ns, preflight=item.preflight,
                    candidate_sha256=item.candidate.candidate_sha256)
                item.preflight = None
            except Exception as exc:
                item.preflight = None
                item.terminal = True
                self._append("RUNNER_EVENT_SEEN", event_id=item.candidate.event_id,
                             executor=item.executor, route=item.route, offset_ms=item.offset_ms,
                             status="PREPARE_FAILED", error_type=type(exc).__name__,
                             candidate_sha256=item.candidate.candidate_sha256)
                self._record_failure(type(exc).__name__, item.candidate.event_id)

    def _make_executor(self):
        if self._future_pool is None:
            from concurrent.futures import ThreadPoolExecutor
            self._future_pool = ThreadPoolExecutor(max_workers=self.policy.max_outstanding,
                                                    thread_name_prefix="liq-due-send")
        return self._future_pool

    def _cancel_event_for_source_issue(self, event_id: str, reason: str) -> None:
        for key, item in self._scheduled.items():
            if item.candidate.event_id != event_id or item.terminal:
                continue
            if item.dispatch_future is None and item.prepared is not None:
                item.operator.cancel_prepared(item.prepared, reason)
                item.prepared = None
            if item.dispatch_future is None:
                item.terminal = True
                self._seen.add(key)
                self._append("RUNNER_EVENT_SEEN", event_id=event_id, executor=item.executor,
                             route=item.route, offset_ms=item.offset_ms, status="CANCELLED_SOURCE_INVALID",
                             reason=reason[:160], candidate_sha256=item.candidate.candidate_sha256)

    def _assert_candidate_current(self, item: _Scheduled, *, allow_due_window: bool = False) -> None:
        # Revalidate source at preflight/sign/send boundaries; only a prepared send may finish its pinned window.
        with self._source_lock:
            allowed = {item.candidate.event_id} if allow_due_window and item.prepared is not None else set()
            candidates = self.source.poll(allow_due_event_ids=allowed)
            if any(event_id == item.candidate.event_id for event_id, _reason in self.source.issues):
                raise RunnerInputError("T8/adapter source became stale or invalid before dispatch")
            current = next((candidate for candidate in candidates
                            if candidate.event_id == item.candidate.event_id), None)
            if current is None or current.candidate_sha256 != item.candidate.candidate_sha256:
                raise RunnerInputError("current raw request/position digest differs from prepared intent")

    def _dispatch_due(self, now_ns: int) -> None:
        for item in self._scheduled.values():
            if self._stopped:
                break
            if item.prepared is None or item.terminal or item.dispatch_future is not None:
                continue
            if now_ns < item.host_due_ns:
                continue
            if (now_ns - item.host_due_ns) / 1_000_000 > self.policy.max_send_lateness_ms:
                item.terminal = True
                self._append("RUNNER_EVENT_SEEN", event_id=item.candidate.event_id,
                             executor=item.executor, route=item.route, offset_ms=item.offset_ms,
                             status="DISPATCH_WINDOW_MISSED",
                             candidate_sha256=item.candidate.candidate_sha256)
                self._seen.add((item.candidate.event_id, item.executor))
                self._record_failure("dispatch_due_lateness", item.candidate.event_id)
                continue
            item.dispatch_future = self._make_executor().submit(
                item.operator.dispatch, item.prepared, wait_for_receipt=False,
                pre_send_check=lambda current=item: self._assert_candidate_current(
                    current, allow_due_window=True))

    def _collect_dispatch(self) -> None:
        for item in self._scheduled.values():
            future = item.dispatch_future
            if future is None or not future.done():
                continue
            try:
                item.result = future.result()
                if item.result.get("status") == "WAIT_DUE":
                    item.dispatch_future = None
                    continue
                if item.result.get("status") == "SUBMITTED_PENDING_RECEIPT":
                    self.broadcasts += 1
                elif str(item.result.get("status", "")).startswith("UNKNOWN"):
                    self.send_outcomes_unknown += 1
                    # Core locks the attempt and nonce; an unknown result never authorizes a resend.
                else:
                    self._append("RUNNER_EVENT_SEEN", event_id=item.candidate.event_id,
                                 executor=item.executor, route=item.route, offset_ms=item.offset_ms,
                                 status="DISPATCH_FAILED", result_status=str(item.result.get("status", ""))[:80],
                                 candidate_sha256=item.candidate.candidate_sha256)
                    self._record_failure(str(item.result.get("status")), item.candidate.event_id)
            except Exception as exc:
                # A pacing-window/source guard cancellation is proven zero-I/O by core.
                if type(exc).__name__ == "SendWindowCancelled":
                    item.result = {"status": "CANCELLED_ZERO_IO"}
                else:
                    # Transport outcome may be ambiguous. Preserve the core's UNKNOWN lock;
                    # only canonical receipt FAIL or deterministic pre-send prepare failure
                    # advances the failure stop counter.
                    self.send_outcomes_unknown += 1
            item.terminal = True

    def _recover_all_pending(self) -> list[dict[str, Any]]:
        # Separate route operators may apply route-specific receipt policy. Recover through
        # each pinned operator, sequentially and without resubmission, then dedupe by attempt.
        merged: dict[str, dict[str, Any]] = {}
        for operator in self.operators.values():
            for row in operator.recover_pending() or []:
                if not isinstance(row, dict):
                    continue
                attempt_id = str(row.get("attempt_id", ""))
                if attempt_id:
                    merged[attempt_id] = row
        return list(merged.values())

    def _reconcile_background(self) -> None:
        now = self.monotonic()
        active = getattr(self, "_reconcile_future", None)
        if active is not None and active.done():
            try:
                results = active.result()
                for row in results or []:
                    status = str(row.get("status", ""))
                    attempt_id = str(row.get("attempt_id", ""))
                    if status == "SUCCESS":
                        if attempt_id and attempt_id not in self._reconciled_terminal_attempts:
                            self._reconciled_terminal_attempts.add(attempt_id)
                            self._failure_streak = 0
                    elif status == "FAIL":
                        if attempt_id and attempt_id not in self._reconciled_terminal_attempts:
                            self._reconciled_terminal_attempts.add(attempt_id)
                            self._record_failure("canonical_receipt_FAIL")
                    elif status == "SKIPPED":
                        if attempt_id and attempt_id not in self._reconciled_terminal_attempts:
                            self._reconciled_terminal_attempts.add(attempt_id)
                            self.skipped_receipts += 1
                    elif status.startswith("UNKNOWN"):
                        if attempt_id:
                            self.unknown_receipts += 1
                        # unresolved remains locked; unknown is never success or a retry signal
            except Exception:
                # Recovery transport/read errors leave receipts unresolved; they are not
                # canonical FAIL and must not alter the receipt-based consecutive streak.
                self.unknown_receipts += 1
            self._reconcile_future = None
        if self._reconcile_future is None and now - self._last_reconcile >= self.policy.receipt_reconcile_interval_s:
            if self._reconcile_pool is None:
                from concurrent.futures import ThreadPoolExecutor
                self._reconcile_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="liq-receipt-recovery")
            self._reconcile_future = self._reconcile_pool.submit(self._recover_all_pending)
            self._last_reconcile = now

    def tick(self) -> dict[str, Any]:
        if self._stopped:
            return {"status": "STOPPED", "pending": len(self._scheduled)}
        try:
            check_live_stop(self.live_stop)
            offset_ms, _uncertainty = self._proof()
            allowed_due_event_ids = {item.candidate.event_id for item in self._scheduled.values()
                                     if item.prepared is not None and not item.terminal}
            with self._source_lock:
                candidates = self.source.poll(allow_due_event_ids=allowed_due_event_ids)
            for event_id, reason in self.source.issues:
                self._append("RUNNER_EVENT_SEEN", event_id=event_id, status="REJECTED_SOURCE",
                             reason=reason[:160])
                self._cancel_event_for_source_issue(event_id, reason)
                self.source.acknowledge(event_id)
            for candidate in candidates:
                self._schedule_candidate(candidate, offset_ms)
            now_ns = self.wall_time_ns()
            self._preflight_due(now_ns, offset_ms)
            self._collect_preflights()
            self._prepare_due(now_ns, offset_ms)
            self._dispatch_due(now_ns)
            self._collect_dispatch()
            self._reconcile_background()
            # A source event is acknowledged only when each approved plan entry is consumed.
            completed_events = []
            for event_id in {item.candidate.event_id for item in self._scheduled.values()}:
                entries = [item for item in self._scheduled.values() if item.candidate.event_id == event_id]
                if entries and all(item.terminal for item in entries):
                    self.source.acknowledge(event_id)
                    completed_events.append(event_id)
            if completed_events:
                self._scheduled = {key: item for key, item in self._scheduled.items()
                                   if item.candidate.event_id not in set(completed_events)}
            self._heartbeat()
            return {"status": "STOPPED" if self._stopped else "RUNNING", "candidates": len(candidates),
                    "pending": sum(not item.terminal for item in self._scheduled.values()),
                    "consecutive_failures": self._failure_streak, "confirmed_submissions": self.broadcasts,
                    "unknown_send_outcomes": self.send_outcomes_unknown}
        except Exception as exc:
            if self.live_stop.exists():
                self._stopped = True
                self._append("RUNNER_STOPPED", reason="LIVE_STOP", status="HALTED")
            # Source, clock, or heartbeat failures are operational halts, not canonical
            # transaction FAIL receipts; keep them out of the receipt-based streak.
            self._stopped = True
            self._append("RUNNER_STOPPED", reason="runner_input_or_clock_error",
                         error_type=type(exc).__name__, status="HALTED")
            self._heartbeat(force=True)
            return {"status": "STOPPED" if self._stopped else "INPUT_OR_CLOCK_ERROR",
                    "error_type": type(exc).__name__, "pending": len(self._scheduled),
                    "consecutive_failures": self._failure_streak, "confirmed_submissions": self.broadcasts,
                    "unknown_send_outcomes": self.send_outcomes_unknown,
                    "skipped_receipts": self.skipped_receipts, "unknown_receipts": self.unknown_receipts}

    def close(self) -> None:
        if self._preflight_pool is not None:
            self._preflight_pool.shutdown(wait=True, cancel_futures=False)
            self._preflight_pool = None
        if self._future_pool is not None:
            self._future_pool.shutdown(wait=True, cancel_futures=False)
            self._future_pool = None
        if self._reconcile_pool is not None:
            self._reconcile_pool.shutdown(wait=True, cancel_futures=False)
            self._reconcile_pool = None
        if not self._lock_stream.closed:
            fcntl.flock(self._lock_stream.fileno(), fcntl.LOCK_UN)
            self._lock_stream.close()

    def run(self) -> dict[str, Any]:
        deadline = self.monotonic() + self.policy.max_duration_s
        while not self._stopped and self.monotonic() < deadline:
            self.tick()
            self.sleep(min(self.policy.poll_interval_s, max(0.0, deadline - self.monotonic())))
        if not self._stopped:
            self._append("RUNNER_STOPPED", reason="bounded_duration_complete",
                         status="COMPLETE", pending=sum(not x.terminal for x in self._scheduled.values()),
                         confirmed_submissions=self.broadcasts, unknown_send_outcomes=self.send_outcomes_unknown)
        self._stopped = True
        self.close()
        return {"status": "STOPPED", "reason": "failure_limit" if self._failure_streak >= self.policy.max_consecutive_failures else "bounded_duration_complete",
                "pending": sum(not item.terminal for item in self._scheduled.values()),
                "confirmed_submissions": self.broadcasts, "unknown_send_outcomes": self.send_outcomes_unknown,
                "skipped_receipts": self.skipped_receipts, "unknown_receipts": self.unknown_receipts,
                "consecutive_failures": self._failure_streak}
