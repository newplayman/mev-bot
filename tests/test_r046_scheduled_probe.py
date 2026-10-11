import json
from decimal import Decimal
from pathlib import Path

from scripts.liq_wsnet.r046_scheduled_probe import assess_gates, build_schedule, pair_echoes
from scripts.liq_wsnet.r028_funds_path import AppendOnlyJournal
from scripts.liq_wsnet import r028_trigger_runner as runner


def test_seeded_random_schedule_has_fifty_single_route_nonces_and_spacing(tmp_path):
    rows = build_schedule(72819, 1_000_000_000, 400)
    assert len(rows) == 50
    assert sum(row["route"] == "rh_official" for row in rows) == 25
    assert sum(row["route"] == "blockrazor_us" for row in rows) == 25
    assert [row["nonce"] for row in rows] == list(range(400, 450))
    assert all((b["t_send_offset_ns"] - a["t_send_offset_ns"]) >= 30_000_000_000
               for a, b in zip(rows, rows[1:]))
    journal_path = tmp_path / "fake-journal.jsonl"
    journal = AppendOnlyJournal(journal_path, "r046fake")
    try:
        for row in rows:
            journal.append(status="RUN_PREFLIGHT", nonce=row["nonce"], route=row["route"],
                           schedule_index=row["index"], send_offset_ns=row["t_send_offset_ns"])
    finally:
        journal.close()
    assert len(journal_path.read_text().splitlines()) == 50


def test_pairing_uses_same_source_monotonic_clock_and_fixed_offset():
    tx_hash = "0x" + "ab" * 32
    identity = {"source_id": "feed-a", "machine_id": "ohio-a", "clock_run_id": "clock-a",
                "source_sha256": "cd" * 32}
    sends = [{"tx_hash": tx_hash, **identity, "t_send_mono_ns": 1_000_000_000}]
    echoes = [{"tx_hash": tx_hash, **identity, "t_echo_mono_ns": 2_000_000_000}]
    result = pair_echoes(sends, echoes)
    assert result["paired"][0]["delta_ours_ms"] == 1001.06
    assert result["n_paired"] == 1


def test_missing_echo_and_recording_gap_are_unknown_without_imputation():
    sends = [{"tx_hash": "0xabc", "source_id": "feed-a", "t_send_mono_ns": 100}]
    assert pair_echoes(sends, [])["paired"][0]["status"] == "UNKNOWN"
    result = pair_echoes(sends, [{"tx_hash": "0xabc", "source_id": "feed-a",
                                  "t_echo_mono_ns": 200}], recording_gap=True)
    assert "delta_ours_ms" not in result["paired"][0]
    assert result["n_unknown"] == 1


def test_budget_nonce_recording_gates_are_data_driven():
    common = dict(preflight="PASS", daily_upper_usd=.5, cumulative_upper_usd=2,
                  carryover_known=True, recording_seconds=3600, recording_health="HEALTHY",
                  nonce_interval_seconds=[30, 31], routes=["rh_official"] * 25 + ["blockrazor_us"] * 25)
    assert assess_gates(**common)["verdict"] == "PASS"
    common["daily_upper_usd"] = 1.01
    result = assess_gates(**common)
    assert result["checks"]["daily_budget"] is False
    assert result["verdict"] == "BLOCKED"


def test_pair_rejects_missing_source_identity_and_negative_delta():
    send = {"tx_hash": "0x" + "11" * 32, "t_send_mono_ns": 2_000_000_000}
    echo = {"tx_hash": send["tx_hash"], "t_echo_mono_ns": 1_000_000_000}
    result = pair_echoes([send], [echo])
    assert result["paired"][0]["status"] == "UNKNOWN"
    assert "delta_ours_ms" not in result["paired"][0]


def test_pair_rejects_duplicate_echo_and_recording_gap():
    tx_hash = "0x" + "22" * 32
    identity = {"source_id": "feed-a", "machine_id": "ohio-a", "clock_run_id": "clock-a",
                "source_sha256": "cd" * 32}
    send = {"tx_hash": tx_hash, **identity, "t_send_mono_ns": 100}
    echo = {"tx_hash": tx_hash, **identity, "t_echo_mono_ns": 200}
    assert pair_echoes([send], [echo, echo])["paired"][0]["status"] == "UNKNOWN"
    gap = pair_echoes([send], [echo], recording_gap=True)
    assert gap["paired"][0]["status"] == "UNKNOWN"
    assert "delta_ours_ms" not in gap["paired"][0]


def test_negative_nonfinite_budget_and_bad_intervals_block():
    base = dict(preflight="PASS", daily_upper_usd=-1, cumulative_upper_usd=-2,
                carryover_known=True, recording_seconds=3600, recording_health="HEALTHY",
                nonce_interval_seconds=[30], routes=["rh_official"] * 25 + ["blockrazor_us"] * 25)
    assert assess_gates(**base)["verdict"] == "BLOCKED"
    base["daily_upper_usd"] = float("nan")
    base["cumulative_upper_usd"] = float("inf")
    base["nonce_interval_seconds"] = [-1]
    assert assess_gates(**base)["verdict"] == "BLOCKED"


def test_invalid_schedule_start_nonce_and_recording_health_are_rejected():
    import pytest
    from scripts.liq_wsnet.r028_trigger_runner import RunnerError, validate_r046_recording_manifest

    with pytest.raises(ValueError):
        build_schedule(1, -1, 0)
    with pytest.raises(ValueError):
        build_schedule(1, 0, -1)
    valid = {"recording_active": True, "recording_health": "HEALTHY",
             "elapsed_seconds": 3600, "health_observed_mono_ns": 100,
             "machine_id": "ohio", "clock_source_id": "CLOCK_MONOTONIC",
             "source_id": "source", "clock_run_id": "run", "source_sha256": "ab" * 32}
    for invalid in ({**valid, "elapsed_seconds": -1}, {**valid, "recording_health": "UNKNOWN"},
                    {**valid, "health_observed_mono_ns": -1}, {**valid, "clock_run_id": ""}):
        with pytest.raises(RunnerError):
            validate_r046_recording_manifest(invalid, now_mono_ns=100, machine_id="ohio")
def test_run_scheduled_e2e_uses_r028_send_recovery_settlement_and_real_journal(tmp_path):
    class FakeClock:
        def __init__(self): self.ns, self.seconds = 10_000_000_000, 100.0
        def monotonic_ns(self): return self.ns
        def monotonic(self): return self.seconds
        def sleep(self, seconds):
            advance = int(seconds * 1_000_000_000)
            self.ns += advance
            self.seconds += seconds

    clock = FakeClock()

    class FakeTransportAdapter:
        def __init__(self): self.sent = []; self.nonce = None
        def preflight(self): return {"status": "READ_ONLY_PREFLIGHT", "chainId": 4663, "key_opened": False}
        def estimate_gas(self, deadline): return 21000
        def fee_status(self, deadline): return 1, 1
        def warm_status(self, route):
            return {"socket_alive": True, "connection_reused": True,
                    "warm_seconds": 2.0, "limiter_wait_seconds": 0.0}
        def load_signer(self): return object()
        def sign(self, signer, nonce):
            raw = f"fake-signed-zero-self-transfer-{nonce}".encode()
            return raw, "0x" + f"{nonce:064x}"
        def send(self, route, raw, expected_hash, nonce):
            self.nonce = nonce
            actual_send_ns = clock.monotonic_ns()
            self.sent.append({"route": route, "nonce": nonce, "raw": raw,
                              "tx_hash": expected_hash, "t_send_mono_ns": actual_send_ns})
            return {"ack_hash": expected_hash, "send_start_ns": actual_send_ns,
                    "send_end_ns": actual_send_ns + 1000}
        def receipt(self, tx_hash, deadline):
            return {"transactionHash": tx_hash, "blockHash": "0x" + "cd" * 32,
                    "blockNumber": "0x64", "status": "0x1", "gasUsed": hex(21000),
                    "gasUsedForL1": "0x0", "transactionIndex": "0x0",
                    "effectiveGasPrice": "0x3b9aca00", "from": runner.R028_EOA,
                    "to": runner.R028_EOA}
        def block(self, number, deadline):
            return {"hash": "0x" + "cd" * 32, "number": "0x64",
                    "transactions": [{"hash": "0x" + f"{self.nonce:064x}"}]}
        def head(self, deadline): return 100
        def latest_nonce(self, deadline): return (self.nonce or 0) + 1

    journal_path = tmp_path / "scheduled-real-journal.jsonl"
    journal = AppendOnlyJournal(journal_path, "r046e2e")
    journal.prior_spent = Decimal("0")
    journal.cumulative_spent = Decimal("0")
    journal.today_trigger_count = 0
    journal.ledger_ready = True
    journal.clock_source_id = "CLOCK_MONOTONIC"
    journal.machine_id = "fake-ohio"
    adapter = FakeTransportAdapter()
    config = {"eoa": runner.R028_EOA, "starting_nonce": 70, "gas_limit": 21000,
              "gas_hard_limit": 21000, "gas_margin": 0,
              "eth_usd_upper_bound": Decimal("1"), "max_fee_gwei": Decimal("1"),
              "reserve_factor": Decimal("1"), "timeout_seconds": 1,
              "fee_refresh_threshold_gwei": "0.005", "confirmations": 1,
              "presign_cache_seconds": 60}
    schedule = [{"index": i, "nonce": 70 + i,
                 "route": ("rh_official", "blockrazor_us", "rh_official")[i],
                 "t_send_offset_ns": i * 30_000_000_000} for i in range(3)]
    def recording_manifest():
        return {"recording_active": True, "recording_health": "HEALTHY",
                "elapsed_seconds": 3600, "health_observed_mono_ns": clock.ns,
                "machine_id": "fake-ohio", "clock_source_id": "CLOCK_MONOTONIC",
                "source_id": "recorder-source-7", "clock_run_id": "clock-run-7",
                "source_sha256": "ab" * 32}
    probe = runner.R028TriggerRunner(config, "", adapter, None, journal,
                                     clock=clock.monotonic, sleep=clock.sleep,
                                     monotonic_ns=clock.monotonic_ns, max_triggers=3,
                                     scheduled_mode=True)
    try:
        results = probe.run_scheduled(19, recording_manifest=recording_manifest, schedule=schedule)
    finally:
        journal.close()
    rows = [json.loads(line) for line in journal_path.read_text().splitlines()]
    assert len(adapter.sent) == 3 and len(results) == 3
    assert [row["route"] for row in adapter.sent] == ["rh_official", "blockrazor_us", "rh_official"]
    assert [row["nonce"] for row in adapter.sent] == [70, 71, 72]
    assert all(row["tx_to"] == runner.R028_EOA and row["tx_value_wei"] == 0
               and row["calldata_bytes"] == 0 for row in rows if row["status"] == "SIGNED")
    assert sum(row["status"] == "SEND_START" for row in rows) == 3
    assert sum(row["status"] == "ACK" for row in rows) == 3
    assert sum(row["status"] == "CANONICAL_WINNER" for row in rows) == 3
    assert sum(row["status"] == "SETTLED" for row in rows) == 3
    assert all(row["transport_send_start_mono_ns"] > 0 for row in rows if row["status"] == "ACK")
    assert all(row["clock_run_id"] == "clock-run-7" for row in rows if row["status"] == "ARMED")
