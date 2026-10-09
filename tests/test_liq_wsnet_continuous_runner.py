import json
import time
from concurrent.futures import Future
from pathlib import Path

import pytest
from types import SimpleNamespace

from bot.liq_wsnet.continuous_runner import (
    ContinuousRunner, RunnerInputError, RunnerPolicy, SourcePolicy, T8JsonlCandidateSource,
)
from bot.liq_wsnet.intent import IRM, ORACLE, USDG, WSNET
from bot.liq_wsnet.timer import r007_trigger_eligible

MARKET = "0xaa586d26a6fe62d9c0f0948fede6e2130500ac7a655587447e2d4a37e6330589"
BORROWER = "0x" + "44" * 20
CONTRACT = "0x" + "11" * 20
EXECUTOR = "0x" + "22" * 20
JOURNAL = "/tmp/fake-operator-journal.jsonl"


def _inputs(tmp_path: Path, now: float, *, corrupt: str | None = None):
    predictions = tmp_path / "predictions.jsonl"
    calls = tmp_path / "calls.jsonl"
    source_hb = tmp_path / "source.json"
    adapter_hb = tmp_path / "adapter.jsonl"
    event_id = f"{MARKET}:{BORROWER}:1030"
    prediction = {"market": MARKET, "t": 1000, "S0": 1030,
                  "n_flip_at_S0": 1, "usd_flip_at_S0": 12.5,
                  "top": [{"u": BORROWER, "T": 1030, "kind": "oracle_step_S0"}]}
    params = {"loan_token": USDG, "collateral_token": WSNET, "oracle": ORACLE,
              "irm": IRM, "lltv": 625000000000000000}
    request = {"borrower": BORROWER, "seized_assets": 0, "repaid_shares": 123456,
               "min_profit_usdg": 17, "market_params": params}
    row = {"event_id": event_id, "market": MARKET, "contract_address": CONTRACT,
           "chain_id": 4663, "requests": [request], "adapter_built_at": 1000.0,
           "position_provenance": {"provenance": "morpho_position_eth_call_blockhash",
             "block_hash": "0x" + "66" * 32, "block_number": 999, "block_timestamp": 999.0}}
    if corrupt == "market": row["market"] = "0x" + "77" * 32
    if corrupt == "profit": row["requests"][0]["min_profit_usdg"] = 18
    if corrupt == "raw": row["requests"][0]["repaid_shares"] = 0
    predictions.write_text(json.dumps(prediction) + "\n")
    calls.write_text(json.dumps(row) + "\n")
    source_hb.write_text(json.dumps({"pid": 24301, "t": now}))
    adapter_hb.write_text(json.dumps({"heartbeat": "RUNNING", "source_fresh": True,
                                      "at_ns": int(now * 1e9)}) + "\n")
    policy = SourcePolicy(predictions, calls, source_hb, adapter_hb, CONTRACT, 17)
    return policy, event_id


def test_t8_source_joins_call_by_event_id_and_uses_prediction_tstar(tmp_path):
    policy, event_id = _inputs(tmp_path, 1005.0)
    source = T8JsonlCandidateSource(policy, clock=lambda: 1005.0)
    candidates = source.poll()
    assert len(candidates) == 1
    candidate = candidates[0]
    assert candidate.event_id == event_id
    assert candidate.chain_tstar_ns == 1030 * 1_000_000_000
    assert candidate.borrower == BORROWER
    assert candidate.request["repaid_shares"] == 123456
    assert candidate.request["min_profit_usdg"] == 17
    assert candidate.expiry_ns <= candidate.chain_tstar_ns + 2_250_000_000


def test_t8_source_rejects_mismatched_market_profit_and_ambiguous_raw_amounts(tmp_path):
    for corrupt in ("market", "profit", "raw"):
        case = tmp_path / corrupt
        case.mkdir()
        policy, _event_id = _inputs(case, 1005.0, corrupt=corrupt)
        source = T8JsonlCandidateSource(policy, clock=lambda: 1005.0)
        assert source.poll() == []
        assert source.issues and source.issues[0][1]


def test_r007_market_flip_and_candidate_timing_boundaries():
    market = {"t": 1000, "S0": 1030, "n_flip_at_S0": 1, "usd_flip_at_S0": 12.5}
    jump = {"T": 1030, "kind": "oracle_step_S0", "debt_usd": 500.0}
    assert r007_trigger_eligible(market, jump, now_s=1000) == (True, "s0_positive_usd_flip")
    assert not r007_trigger_eligible({**market, "usd_flip_at_S0": 0}, jump, now_s=1000)[0]
    assert r007_trigger_eligible({"t": 1000, "S0": 1030, "usd_flip_at_S0": 12.5},
                                 jump, now_s=1000)[0]
    assert not r007_trigger_eligible({"t": 1000, "S0": 1030}, jump, now_s=1000)[0]
    assert not r007_trigger_eligible(market, {**jump, "T": 1029}, now_s=1000)[0]
    assert not r007_trigger_eligible(market, jump, now_s=1030)[0]
    assert r007_trigger_eligible(market, jump, now_s=1030,
                                 allow_due_window=True)[0]
    assert not r007_trigger_eligible(market, jump, now_s=1031)[0]

    drift = {"T": 1600, "kind": "interest_or_drift"}
    mapped_drift = {"T": 1600, "kind": "interest_tick"}
    assert r007_trigger_eligible({"t": 1000}, drift, now_s=1000)[0]
    assert r007_trigger_eligible({"t": 1000}, mapped_drift, now_s=1000)[0]
    assert not r007_trigger_eligible({"t": 1000}, {**drift, "T": 1000}, now_s=1000)[0]
    assert not r007_trigger_eligible({"t": 1000}, {**drift, "T": 1601}, now_s=1000)[0]
    assert not r007_trigger_eligible({"t": 1000}, {**drift, "T": 999}, now_s=1000)[0]
    assert not r007_trigger_eligible({"t": 819}, drift, now_s=1000)[0]


def test_r007_latest_empty_prediction_cancels_and_releases_prepared(tmp_path):
    now = [1000.0]
    policy, event_id = _inputs(tmp_path, now[0])
    source = T8JsonlCandidateSource(policy, clock=lambda: now[0])
    operator = _Operator(tmp_path, policy)
    runner = ContinuousRunner(operators_by_route={"official_rpc": operator},
        signer_loaders={EXECUTOR: lambda: object()}, source=source, journal=operator.journal,
        clock_proof_reader=lambda: {"status": "LEARNED", "clock_offset_ms": 0.0, "uncertainty_ms": 1.0},
        live_stop=operator.live_stop, policy=RunnerPolicy(max_duration_s=1.0),
        wall_time_ns=lambda: int(now[0] * 1e9), sleep=lambda _s: None)
    try:
        runner.tick()
        now[0] = 1005.0
        for _ in range(20):
            runner.tick()
            if operator.prepared:
                break
            time.sleep(0.005)
        assert operator.prepared
        assert not operator.cancelled
        policy.predictions_path.open("a").write(json.dumps(
            {"market": MARKET, "t": 1006, "S0": 1030, "n_flip_at_S0": 0,
             "usd_flip_at_S0": 0.0, "top": []}) + "\n")
        policy.source_heartbeat_path.write_text(json.dumps({"pid": 24301, "t": 1006.0}))
        policy.adapter_heartbeat_path.write_text(json.dumps({"heartbeat": "RUNNING",
            "source_fresh": True, "at_ns": 1006_000_000_000}) + "\n")
        now[0] = 1006.0
        runner.tick()
        assert operator.cancelled
        assert runner._scheduled == {}
    finally:
        runner.close()


def test_r007_closed_gate_before_preflight_marks_attempt_without_key_error(tmp_path):
    now = [1000.0]
    policy, _ = _inputs(tmp_path, now[0])
    source = T8JsonlCandidateSource(policy, clock=lambda: now[0])
    operator = _Operator(tmp_path, policy)
    runner = ContinuousRunner(operators_by_route={"official_rpc": operator},
        signer_loaders={EXECUTOR: lambda: object()}, source=source, journal=operator.journal,
        clock_proof_reader=lambda: {"status": "LEARNED", "clock_offset_ms": 0.0, "uncertainty_ms": 1.0},
        live_stop=operator.live_stop, policy=RunnerPolicy(max_duration_s=1.0),
        wall_time_ns=lambda: int(now[0] * 1e9), sleep=lambda _s: None)
    try:
        candidate = source.poll()[0]
        runner._schedule_candidate(candidate, 0.0)
        policy.predictions_path.open("a").write(json.dumps(
            {"market": MARKET, "t": 1000, "S0": 1030, "usd_flip_at_S0": 0.0,
             "top": []}) + "\n")
        runner._preflight_due(1_000_000_000_000, 0.0)
        item = next(iter(runner._scheduled.values()))
        assert item.terminal
        assert operator.preflights == []
        assert runner._seen
    finally:
        runner.close()


def test_r007_only_prearmed_attempt_finishes_through_approved_due_plus_250ms(tmp_path):
    base_policy, event_id = _inputs(tmp_path, 1000.0)
    policy = SourcePolicy(base_policy.predictions_path, base_policy.calls_path,
        base_policy.source_heartbeat_path, base_policy.adapter_heartbeat_path,
        CONTRACT, 17, max_due_offset_ms=2500)
    now = [1000.0]
    source = T8JsonlCandidateSource(policy, clock=lambda: now[0])
    assert [candidate.event_id for candidate in source.poll()] == [event_id]
    now[0] = 1032.75
    assert [candidate.event_id for candidate in source.poll(
        allow_due_event_ids={event_id})] == [event_id]

    (tmp_path / "no-early-arm").mkdir()
    no_early_arm_policy, _ = _inputs(tmp_path / "no-early-arm", 1000.0)
    no_early_arm = T8JsonlCandidateSource(no_early_arm_policy, clock=lambda: 1030.1)
    assert no_early_arm.poll() == []

    expired = T8JsonlCandidateSource(policy, clock=lambda: 1032.751)
    assert expired.poll(allow_due_event_ids={event_id}) == []
    assert expired.issues and "event window" in expired.issues[0][1]


class _Journal:
    def __init__(self, path: Path):
        self.path = path
        self.rows = []

    def read_rows(self):
        return list(self.rows)

    def append_runner_record(self, row):
        assert row["phase"] in {"RUNNER_EVENT_SEEN", "RUNNER_STOPPED", "RUNNER_HEARTBEAT"}
        self.rows.append(dict(row))


class _Operator:
    def __init__(self, root: Path, source_policy: SourcePolicy):
        self.journal = _Journal(root / "operator.jsonl")
        self.live_stop = root / "LIVE_STOP"
        document = {"attempt_plan": [{"executor": EXECUTOR, "route": "official_rpc", "offset_ms": 0}],
                    "operator_journal_path": str(self.journal.path.resolve()),
                    "contract_address": CONTRACT, "owner": "0x" + "33" * 20,
                    "executors": [EXECUTOR], "min_profit_usdg": 17,
                    "candidate_source": source_policy.approval_binding(),
                    "limits": {"max_attempts_per_event": 1}, "asset": "same-global-pins"}
        self.approval = SimpleNamespace(route="official_rpc", document=document)
        self.prepared = []
        self.preflights = []
        self.preflight_gate = None
        self.preflight_read_count = 0
        self.prepare_times = []
        self.cancelled = []
        self.dispatched = []
        self.dispatch_times = []
        self.recoveries = 0

    def preflight(self, event_id, request, executor, *, chain_tstar_ns, due_at_ns, candidate_sha256):
        if self.preflight_gate is not None:
            for _ in range(3):
                self.preflight_gate.read()
                self.preflight_read_count += 1
        snapshot = SimpleNamespace(event_id=event_id, request=request, executor=executor,
            due_at_ns=due_at_ns, chain_tstar_ns=chain_tstar_ns, candidate_sha256=candidate_sha256)
        self.preflights.append(snapshot)
        return snapshot

    def prepare(self, event_id, request, executor, signer_loader, due_at_ns, *, chain_tstar_ns,
                preflight, candidate_sha256):
        assert preflight.event_id == event_id and preflight.candidate_sha256 == candidate_sha256
        self.prepare_times.append(getattr(self, "test_clock", time.time)())
        prepared = SimpleNamespace(event_id=event_id, request=request, executor=executor,
                                   due_at_ns=due_at_ns, chain_tstar_ns=chain_tstar_ns)
        self.prepared.append(prepared)
        return prepared

    def cancel_prepared(self, prepared, reason):
        self.cancelled.append((prepared, reason))
        return {"status": "CANCELLED", "network_attempted": False, "reason": reason}

    def dispatch(self, prepared, *, wait_for_receipt, pre_send_check):
        pre_send_check()
        self.dispatch_times.append(getattr(self, "test_clock", time.time)())
        self.dispatched.append((prepared, wait_for_receipt))
        return {"status": "SUBMITTED_PENDING_RECEIPT", "broadcast": True}

    def recover_pending(self):
        self.recoveries += 1
        return []


def test_runner_prepares_at_chain_adjusted_lead_and_dispatches_nonblocking(tmp_path):
    now = [1000.0]
    base_policy, _ = _inputs(tmp_path, now[0])
    policy = SourcePolicy(base_policy.predictions_path, base_policy.calls_path,
        base_policy.source_heartbeat_path, base_policy.adapter_heartbeat_path,
        CONTRACT, 17, max_due_offset_ms=2500)
    source = T8JsonlCandidateSource(policy, clock=lambda: now[0])
    operator = _Operator(tmp_path, policy)
    operator.approval.document["attempt_plan"][0]["offset_ms"] = 2500
    runner = ContinuousRunner(operators_by_route={"official_rpc": operator},
        signer_loaders={EXECUTOR: lambda: object()}, source=source, journal=operator.journal,
        clock_proof_reader=lambda: {"status": "LEARNED", "clock_offset_ms": 0.0, "uncertainty_ms": 1.0,
            "source": "f09", "observations_sha256": "obs", "calibration_sha256": "cal",
            "latest_valid_observation_ns": 999_000_000_000, "computed_at_ns": 1000_000_000_000},
        live_stop=operator.live_stop, policy=RunnerPolicy(max_duration_s=1.0),
        wall_time_ns=lambda: int(now[0] * 1e9), sleep=lambda _s: None)
    try:
        first = runner.tick()
        assert first["status"] == "RUNNING"
        hb = next(row for row in reversed(operator.journal.rows) if row["phase"] == "RUNNER_HEARTBEAT")
        assert hb["chain_clock_proof"] == {"source": "f09", "observations_sha256": "obs",
            "calibration_sha256": "cal", "latest_valid_observation_ns": 999_000_000_000,
            "computed_at_ns": 1000_000_000_000, "status": "LEARNED",
            "clock_offset_ms": 0.0, "uncertainty_ms": 1.0}
        assert len(operator.preflights) == 1
        for _ in range(20):
            if next(iter(runner._scheduled.values())).preflight is not None:
                break
            time.sleep(0.005)
            runner.tick()
        assert len(operator.prepared) == 0
        now[0] = 1007.5
        runner.tick()
        assert len(operator.prepared) == 1
        assert operator.prepared[0].chain_tstar_ns == 1030 * 1_000_000_000
        now[0] = 1032.75
        _append_fresh_call(policy, now[0], block_number=1001, block_hash="0x" + "77" * 32)
        runner.tick()
        time.sleep(0.02)
        runner.tick()
        assert operator.dispatched
        assert operator.dispatched[0][1] is False
        assert runner.broadcasts == 1
    finally:
        runner.close()


def test_runner_singleton_lock_blocks_parallel_consumers(tmp_path):
    now = 1005.0
    policy, _ = _inputs(tmp_path, now)
    source = T8JsonlCandidateSource(policy, clock=lambda: now)
    first_operator = _Operator(tmp_path, policy)
    first = ContinuousRunner(operators_by_route={"official_rpc": first_operator},
        signer_loaders={EXECUTOR: lambda: object()}, source=source, journal=first_operator.journal,
        clock_proof_reader=lambda: {"status": "LEARNED", "clock_offset_ms": 0.0, "uncertainty_ms": 1.0},
        live_stop=first_operator.live_stop, policy=RunnerPolicy(max_duration_s=1.0),
        wall_time_ns=lambda: int(now * 1e9))
    try:
        second_operator = _Operator(tmp_path, policy)
        with pytest.raises(RunnerInputError, match="singleton lock"):
            ContinuousRunner(operators_by_route={"official_rpc": second_operator},
                signer_loaders={EXECUTOR: lambda: object()},
                source=T8JsonlCandidateSource(policy, clock=lambda: now), journal=second_operator.journal,
                clock_proof_reader=lambda: {"status": "LEARNED", "clock_offset_ms": 0.0, "uncertainty_ms": 1.0},
                live_stop=second_operator.live_stop, policy=RunnerPolicy(max_duration_s=1.0))
    finally:
        first.close()


def _append_fresh_call(policy, now_s, *, block_number, block_hash, repaid_shares=123456):
    row = json.loads(policy.calls_path.read_text().splitlines()[-1])
    row["adapter_built_at"] = now_s
    row["requests"][0]["repaid_shares"] = repaid_shares
    row["position_provenance"].update({"block_number": block_number,
        "block_hash": block_hash, "block_timestamp": now_s})
    with policy.calls_path.open("a") as stream:
        stream.write(json.dumps(row) + "\n")
    policy.source_heartbeat_path.write_text(json.dumps({"pid": 24301, "t": now_s}))
    with policy.adapter_heartbeat_path.open("a") as stream:
        stream.write(json.dumps({"heartbeat": "RUNNING", "source_fresh": True,
                                 "at_ns": int(now_s * 1e9)}) + "\n")


def test_fresh_position_block_change_preserves_material_candidate_digest(tmp_path):
    now = [1005.0]
    policy, _ = _inputs(tmp_path, now[0])
    source = T8JsonlCandidateSource(policy, clock=lambda: now[0])
    first = source.poll()[0]
    now[0] = 1006.0
    _append_fresh_call(policy, now[0], block_number=1000, block_hash="0x" + "77" * 32)
    second = source.poll()[0]
    assert first.candidate_sha256 == second.candidate_sha256
    assert first.source_cursor != second.source_cursor


def test_changed_raw_amount_cancels_prepared_without_resigning(tmp_path):
    now = [1000.0]
    policy, _ = _inputs(tmp_path, now[0])
    source = T8JsonlCandidateSource(policy, clock=lambda: now[0])
    operator = _Operator(tmp_path, policy)
    runner = ContinuousRunner(operators_by_route={"official_rpc": operator},
        signer_loaders={EXECUTOR: lambda: object()}, source=source, journal=operator.journal,
        clock_proof_reader=lambda: {"status": "LEARNED", "clock_offset_ms": 0.0, "uncertainty_ms": 1.0},
        live_stop=operator.live_stop, policy=RunnerPolicy(max_duration_s=1.0),
        wall_time_ns=lambda: int(now[0] * 1e9), sleep=lambda _s: None)
    try:
        runner.tick()
        for _ in range(20):
            if next(iter(runner._scheduled.values())).preflight is not None:
                break
            time.sleep(0.005)
            runner.tick()
        now[0] = 1005.0
        runner.tick()
        assert len(operator.prepared) == 1
        now[0] = 1006.0
        _append_fresh_call(policy, now[0], block_number=1000, block_hash="0x" + "77" * 32,
                           repaid_shares=123457)
        runner.tick()
        assert len(operator.prepared) == 1
        assert len(operator.cancelled) == 1
        assert not operator.dispatched
    finally:
        runner.close()


def _ready_reconciliation(runner, now, rows):
    future = Future()
    future.set_result(rows)
    runner._reconcile_future = future
    runner._last_reconcile = now
    runner._reconcile_background()


def test_failure_streak_counts_canonical_fails_and_only_success_resets(tmp_path):
    now = 1005.0
    policy, _ = _inputs(tmp_path, now)
    operator = _Operator(tmp_path, policy)
    runner = ContinuousRunner(operators_by_route={"official_rpc": operator},
        signer_loaders={EXECUTOR: lambda: object()}, source=T8JsonlCandidateSource(policy, clock=lambda: now),
        journal=operator.journal,
        clock_proof_reader=lambda: {"status": "LEARNED", "clock_offset_ms": 0.0, "uncertainty_ms": 1.0},
        live_stop=operator.live_stop, policy=RunnerPolicy(max_duration_s=1.0),
        wall_time_ns=lambda: int(now * 1e9))
    try:
        _ready_reconciliation(runner, runner.monotonic(), [{"attempt_id": "a", "status": "FAIL"}])
        assert runner._failure_streak == 1
        # A submitted tx is pending evidence, not success; UNKNOWN and SKIP also do not reset.
        pending = Future()
        pending.set_result({"status": "SUBMITTED_PENDING_RECEIPT"})
        runner._scheduled[("pending", EXECUTOR)] = SimpleNamespace(
            dispatch_future=pending, candidate=SimpleNamespace(event_id="pending"), terminal=False)
        runner._failure_streak = 2
        runner._collect_dispatch()
        assert runner._failure_streak == 2
        _ready_reconciliation(runner, runner.monotonic(), [{"attempt_id": "b", "status": "UNKNOWN"},
                                                            {"attempt_id": "c", "status": "SKIPPED"}])
        assert runner._failure_streak == 2
        _ready_reconciliation(runner, runner.monotonic(), [{"attempt_id": "d", "status": "SUCCESS"}])
        assert runner._failure_streak == 0
        # Three independently reconciled canonical FAIL receipts stop the runner across ticks.
        _ready_reconciliation(runner, runner.monotonic(), [{"attempt_id": "e", "status": "FAIL"}])
        assert runner._failure_streak == 1
        _ready_reconciliation(runner, runner.monotonic(), [{"attempt_id": "f", "status": "FAIL"}])
        assert runner._failure_streak == 2
        _ready_reconciliation(runner, runner.monotonic(), [{"attempt_id": "g", "status": "FAIL"}])
        assert runner._failure_streak == 3 and runner._stopped
    finally:
        runner.close()


def test_source_pid_is_manifest_pinned_not_a_frozen_observation_pid(tmp_path):
    policy, _ = _inputs(tmp_path, 1005.0)
    configured = SourcePolicy(policy.predictions_path, policy.calls_path,
        policy.source_heartbeat_path, policy.adapter_heartbeat_path, CONTRACT, 17,
        expected_source_pid=31415)
    assert configured.approval_binding()["expected_source_pid"] == 31415
    configured.source_heartbeat_path.write_text(json.dumps({"pid": 31415, "t": 1005.0}))
    assert len(T8JsonlCandidateSource(configured, clock=lambda: 1005.0).poll()) == 1


def test_source_change_during_dispatch_future_does_not_race_cancel(tmp_path):
    now = [1000.0]
    policy, _ = _inputs(tmp_path, now[0])
    source = T8JsonlCandidateSource(policy, clock=lambda: now[0])
    operator = _Operator(tmp_path, policy)
    runner = ContinuousRunner(operators_by_route={"official_rpc": operator},
        signer_loaders={EXECUTOR: lambda: object()}, source=source, journal=operator.journal,
        clock_proof_reader=lambda: {"status": "LEARNED", "clock_offset_ms": 0.0, "uncertainty_ms": 1.0},
        live_stop=operator.live_stop, policy=RunnerPolicy(max_duration_s=1.0),
        wall_time_ns=lambda: int(now[0] * 1e9), sleep=lambda _s: None)
    try:
        runner.tick()
        for _ in range(20):
            if next(iter(runner._scheduled.values())).preflight is not None:
                break
            time.sleep(0.005)
            runner.tick()
        now[0] = 1005.0
        runner.tick()
        item = next(iter(runner._scheduled.values()))
        active_dispatch = Future()  # models a route gate wait already owned by core
        item.dispatch_future = active_dispatch
        now[0] = 1006.0
        _append_fresh_call(policy, now[0], block_number=1000, block_hash="0x" + "77" * 32,
                           repaid_shares=123457)
        runner.tick()
        assert not operator.cancelled
        assert item.prepared is operator.prepared[0]
        assert not item.terminal
        policy.predictions_path.open("a").write(json.dumps(
            {"market": MARKET, "t": 1006, "S0": 1030, "n_flip_at_S0": 0,
             "usd_flip_at_S0": 0.0, "top": []}) + "\n")
        policy.source_heartbeat_path.write_text(json.dumps({"pid": 24301, "t": 1006.0}))
        policy.adapter_heartbeat_path.write_text(json.dumps({"heartbeat": "RUNNING",
            "source_fresh": True, "at_ns": 1006_000_000_000}) + "\n")
        with pytest.raises(RunnerInputError, match="source became stale or invalid"):
            runner._assert_candidate_current(item)
    finally:
        runner.close()


class _TwoRpsReadGate:
    def __init__(self):
        import threading
        self.lock = threading.Lock()
        self.next_at = time.monotonic()
        self.starts = []

    def read(self):
        with self.lock:
            now = time.monotonic()
            start = max(now, self.next_at)
            self.next_at = start + 0.5
            delay = max(0.0, start - now)
        if delay:
            time.sleep(delay)
        self.starts.append(time.monotonic())


def test_three_eoa_preflight_survives_shared_two_rps_reads_and_staggers_sign_due(tmp_path):
    base = int(time.time())
    t_star = base + 30
    predictions = tmp_path / "predictions.jsonl"
    calls = tmp_path / "calls.jsonl"
    source_hb = tmp_path / "source.json"
    adapter_hb = tmp_path / "adapter.jsonl"
    event_id = f"{MARKET}:{BORROWER}:{t_star}"
    prediction = {"market": MARKET, "t": base, "S0": t_star,
                  "n_flip_at_S0": 1, "usd_flip_at_S0": 12.5,
                  "top": [{"u": BORROWER, "T": t_star, "kind": "oracle_step_S0"}]}
    params = {"loan_token": USDG, "collateral_token": WSNET, "oracle": ORACLE,
              "irm": IRM, "lltv": 625000000000000000}
    request = {"borrower": BORROWER, "seized_assets": 0, "repaid_shares": 123456,
               "min_profit_usdg": 17, "market_params": params}
    row = {"event_id": event_id, "market": MARKET, "contract_address": CONTRACT,
           "chain_id": 4663, "requests": [request], "adapter_built_at": float(base),
           "position_provenance": {"provenance": "morpho_position_eth_call_blockhash",
               "block_hash": "0x" + "66" * 32, "block_number": 999,
               "block_timestamp": float(base)}}
    predictions.write_text(json.dumps(prediction) + "\n")
    calls.write_text(json.dumps(row) + "\n")
    source_hb.write_text(json.dumps({"pid": 24301, "t": float(base)}))
    adapter_hb.write_text(json.dumps({"heartbeat": "RUNNING", "source_fresh": True,
                                      "at_ns": base * 1_000_000_000}) + "\n")
    policy = SourcePolicy(predictions, calls, source_hb, adapter_hb, CONTRACT, 17,
                          max_due_offset_ms=2000)
    e1, e2, e3 = "0x" + "22" * 20, "0x" + "23" * 20, "0x" + "24" * 20
    plan = [{"executor": e1, "route": "blockrazor", "offset_ms": 0},
            {"executor": e2, "route": "official_rpc", "offset_ms": 1000},
            {"executor": e3, "route": "official_rpc", "offset_ms": 2000}]
    op_official = _Operator(tmp_path, policy)
    op_br = _Operator(tmp_path, policy)
    op_br.approval.route = "blockrazor"
    shared_journal = op_official.journal
    op_br.journal = shared_journal
    for op, route_executors in ((op_official, [e1, e2, e3]), (op_br, [e1, e2, e3])):
        op.approval.document["attempt_plan"] = plan
        op.approval.document["executors"] = route_executors
        op.approval.document["limits"]["max_attempts_per_event"] = 3
        op.approval.document["operator_journal_path"] = str(shared_journal.path.resolve())
        op.journal = shared_journal
    gate = _TwoRpsReadGate()
    op_official.preflight_gate = gate
    op_br.preflight_gate = gate
    now = time.time
    sim_clock = [float(base)]
    op_br.test_clock = lambda: sim_clock[0]
    op_official.test_clock = lambda: sim_clock[0]
    runner = ContinuousRunner(operators_by_route={"blockrazor": op_br, "official_rpc": op_official},
        signer_loaders={e1: lambda: object(), e2: lambda: object(), e3: lambda: object()},
        source=T8JsonlCandidateSource(policy, clock=now), journal=shared_journal,
        clock_proof_reader=lambda: {"status": "LEARNED", "clock_offset_ms": 0.0, "uncertainty_ms": 1.0},
        live_stop=tmp_path / "LIVE_STOP", policy=RunnerPolicy(max_duration_s=45.0),
        wall_time_ns=lambda: int(sim_clock[0] * 1e9), sleep=time.sleep)
    try:
        runner.tick()
        deadline = time.monotonic() + 8.0
        while time.monotonic() < deadline:
            runner.tick()
            if all(item.preflight is not None for item in runner._scheduled.values()):
                break
            time.sleep(0.025)
        assert sum(op.preflight_read_count for op in (op_br, op_official)) == 9
        assert len(gate.starts) == 9
        assert all(b - a >= 0.49 for a, b in zip(gate.starts, gate.starts[1:]))
        assert all(item.preflight is not None for item in runner._scheduled.values()),             "3 read-heavy preflights must finish before their staggered 25s signing windows"
        # The fake two-rps gate above consumed real wall time; move only the scheduler clock
        # to the due windows so this remains a fast deterministic test, not a 30-second wait.
        expected = [t_star - 25, t_star - 24, t_star - 23]
        for due in expected:
            sim_clock[0] = float(due)
            runner.tick()
        prepared_times = sorted(op_br.prepare_times + op_official.prepare_times)
        assert len(prepared_times) == 3
        assert all(abs(actual - due) <= 0.30 for actual, due in zip(prepared_times, expected))
        for due in [t_star, t_star + 1, t_star + 2]:
            sim_clock[0] = float(due)
            runner.tick()
            deadline = time.monotonic() + 1.0
            while time.monotonic() < deadline and len(op_br.dispatch_times) + len(op_official.dispatch_times) < due - t_star + 1:
                time.sleep(0.01)
                runner.tick()
        dispatch_times = sorted(op_br.dispatch_times + op_official.dispatch_times)
        assert len(dispatch_times) == 3
        assert all(abs(actual - due) <= 0.30 for actual, due in
                   zip(dispatch_times, [t_star, t_star + 1, t_star + 2]))
    finally:
        runner.close()


def test_material_request_change_after_preflight_never_repreflights_or_signs(tmp_path):
    now = [1000.0]
    policy, _ = _inputs(tmp_path, now[0])
    source = T8JsonlCandidateSource(policy, clock=lambda: now[0])
    operator = _Operator(tmp_path, policy)
    runner = ContinuousRunner(operators_by_route={"official_rpc": operator},
        signer_loaders={EXECUTOR: lambda: object()}, source=source, journal=operator.journal,
        clock_proof_reader=lambda: {"status": "LEARNED", "clock_offset_ms": 0.0, "uncertainty_ms": 1.0},
        live_stop=operator.live_stop, policy=RunnerPolicy(max_duration_s=1.0),
        wall_time_ns=lambda: int(now[0] * 1e9), sleep=lambda _s: None)
    try:
        runner.tick()
        item = next(iter(runner._scheduled.values()))
        for _ in range(20):
            if item.preflight is not None:
                break
            time.sleep(0.005)
            runner.tick()
        assert item.preflight is not None and not operator.prepared
        now[0] = 1001.0
        _append_fresh_call(policy, now[0], block_number=1000, block_hash="0x" + "77" * 32,
                           repaid_shares=123457)
        runner.tick()
        assert item.terminal
        assert len(operator.preflights) == 1
        assert not operator.prepared and not operator.cancelled
    finally:
        runner.close()


def test_canonical_failure_streak_survives_runner_restart(tmp_path):
    now = 1005.0
    policy, _ = _inputs(tmp_path, now)
    operator = _Operator(tmp_path, policy)

    def make_runner():
        return ContinuousRunner(operators_by_route={"official_rpc": operator},
            signer_loaders={EXECUTOR: lambda: object()}, source=T8JsonlCandidateSource(policy, clock=lambda: now),
            journal=operator.journal,
            clock_proof_reader=lambda: {"status": "LEARNED", "clock_offset_ms": 0.0, "uncertainty_ms": 1.0},
            live_stop=operator.live_stop, policy=RunnerPolicy(max_duration_s=1.0),
            wall_time_ns=lambda: int(now * 1e9))

    first = make_runner()
    first._heartbeat(force=True)  # crash checkpoint just before the first canonical fail
    first.close()
    operator.journal.rows.extend([
        {"phase": "RECEIPT", "attempt_id": "restart-a", "liquidation_outcome": "FAIL"},
        {"phase": "RECEIPT", "attempt_id": "restart-b", "liquidation_outcome": "FAIL"},
    ])
    second = make_runner()
    try:
        assert second._failure_streak == 2 and not second._stopped
    finally:
        second.close()
    operator.journal.rows.append(
        {"phase": "RECEIPT", "attempt_id": "restart-c", "liquidation_outcome": "FAIL"})
    third = make_runner()
    try:
        assert third._failure_streak == 3 and third._stopped
        assert any(row.get("phase") == "RUNNER_STOPPED" for row in operator.journal.rows)
    finally:
        third.close()
