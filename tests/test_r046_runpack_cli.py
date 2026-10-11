import hashlib
import json
import os
import pytest
from datetime import datetime, timezone
from decimal import Decimal

from scripts.liq_wsnet import r028_trigger_runner as runner
from scripts.liq_wsnet.r028_funds_path import AppendOnlyJournal


def test_main_scheduled_probe_fake_deps_runs_50_with_real_append_only_journals(tmp_path, monkeypatch, capsys):
    class Clock:
        ns = 10_000_000_000
        seconds = 100.0
        def monotonic_ns(self): return self.ns
        def monotonic(self): return self.seconds
        def sleep(self, seconds):
            self.ns += int(seconds * 1e9); self.seconds += seconds
            if hasattr(self, "on_advance"): self.on_advance()
    clock = Clock()

    class Adapter:
        def __init__(self): self.sent = []; self.nonce = 0; self.loads = 0; self.bad_fee = False
        def preflight(self): return {"status": "READ_ONLY_PREFLIGHT", "chainId": 4663, "key_opened": False}
        def estimate_gas(self, deadline): return 21000
        def fee_status(self, deadline): return (2_000_000_000, 1) if self.bad_fee else (1, 1)
        def warm_status(self, route): return {"socket_alive": True, "connection_reused": True,
            "warm_seconds": 2.0, "limiter_wait_seconds": 0.0}
        def load_signer(self): self.loads += 1; return object()
        def sign(self, signer, nonce): return f"fake-{nonce}".encode(), "0x" + f"{nonce:064x}"
        def send(self, route, raw, expected_hash, nonce):
            self.nonce = nonce; start = clock.monotonic_ns()
            self.sent.append((route, nonce))
            return {"ack_hash": expected_hash, "send_start_ns": start, "send_end_ns": start + 1000}
        def receipt(self, tx_hash, deadline): return {"transactionHash": tx_hash,
            "blockHash": "0x" + "cd" * 32, "blockNumber": "0x64", "status": "0x1",
            "gasUsed": hex(21000), "gasUsedForL1": "0x0", "transactionIndex": "0x0",
            "effectiveGasPrice": "0x3b9aca00", "from": runner.R028_EOA, "to": runner.R028_EOA}
        def block(self, number, deadline): return {"hash": "0x" + "cd" * 32,
            "number": "0x64", "transactions": [{"hash": "0x" + f"{self.nonce:064x}"}]}
        def head(self, deadline): return 100
        def latest_nonce(self, deadline): return self.nonce + 1
        def close(self): pass

    # Real independent carry-in source and validator, with zero settled spend.
    carry = tmp_path / "carry.jsonl"
    source = AppendOnlyJournal(carry, "r046-20261011T000000Z-carry")
    source.append(nonce=1, status="NOT_SENT_DISCARDED", spend_usd="0")
    source.close()
    ledger = tmp_path / "budget.json"
    ledger.write_text(json.dumps({"coverage_complete": True, "through_utc":
        datetime.now(timezone.utc).date().isoformat() + "T00:00:00Z", "cumulative_settled_usd": "0",
        "today_settled_usd": "0", "source_journal": {"path": str(carry),
        "sha256": hashlib.sha256(carry.read_bytes()).hexdigest()}}))
    config = {"eoa": runner.R028_EOA, "key_file": runner.R028_KEY_FILE,
        "trusted_router_selectors": {"0x" + "99" * 20: ["0x12345678"]},
        "routes": {name: {"send_method": "eth_sendRawTransaction", "send_params": ["{raw_tx}"]}
                   for name in runner.r011.ROUTES},
        "starting_nonce": 70, "gas_limit": 21000, "gas_hard_limit": 21000, "gas_margin": 0,
        "eth_usd_upper_bound": "1", "max_fee_gwei": "1", "reserve_factor": "1",
        "timeout_seconds": 1, "run_timeout_seconds": 1800, "fee_refresh_threshold_gwei": "0.005",
        "confirmations": 1, "presign_cache_seconds": 60}
    config_path = tmp_path / "config.json"; config_path.write_text(json.dumps(config))
    proof = tmp_path / "proof.json"
    proof.write_text(json.dumps({"status": "PREFLIGHT_PASS", "key_opened": False,
        "runner_sha256": "a" * 64, "config_sha256": "a" * 64}))
    monkeypatch.setattr(runner, "_config_sha", lambda _path: "a" * 64)
    monkeypatch.setattr(runner, "validate_live_config", lambda value: {**value,
        "eth_usd_upper_bound": Decimal("1"), "max_fee_gwei": Decimal("1"),
        "reserve_factor": Decimal("1")})
    monkeypatch.setattr(runner.time, "monotonic_ns", clock.monotonic_ns)
    monkeypatch.setattr(runner.time, "monotonic", clock.monotonic)
    journal = tmp_path / "probe.jsonl"
    manifest = {"recording_active": True, "recording_health": "HEALTHY", "elapsed_seconds": 3600,
        "health_observed_mono_ns": clock.ns, "machine_id": os.uname().nodename, "clock_source_id": "CLOCK_MONOTONIC",
        "source_id": "source-fixture", "clock_run_id": "clock-fixture", "source_sha256": "ab" * 32}
    adapter = Adapter()
    args = ["--live", "--ack-live-risk", "--accepted-runner-sha256", "a" * 64,
        "--config", str(config_path), "--preflight-proof", str(proof), "--budget-ledger", str(ledger),
        "--recording-manifest", str(tmp_path / "manifest.json"), "--journal", str(journal),
        "--task-run-id", "r046-20261011T100000Z-fake", "--scheduled-probe", "--seed", "98765",
        "--max-triggers", "50"]
    (tmp_path / "manifest.json").write_text(json.dumps(manifest))
    def refresh_manifest():
        current = json.loads((tmp_path / "manifest.json").read_text())
        current["health_observed_mono_ns"] = clock.ns
        (tmp_path / "manifest.json").write_text(json.dumps(current))
    clock.on_advance = refresh_manifest
    assert runner.main(args, _fake_deps={"adapter": adapter, "clock": clock.monotonic,
        "sleep": clock.sleep, "monotonic_ns": clock.monotonic_ns}) == 0
    output = json.loads(capsys.readouterr().out)
    assert output["probe_count"] == 50 and len(adapter.sent) == 50
    assert sum(route == "rh_official" for route, _ in adapter.sent) == 25
    assert sum(route == "blockrazor_us" for route, _ in adapter.sent) == 25
    rows = [json.loads(line) for line in journal.read_text().splitlines()]
    assert sum(row.get("status") == "ROUTE_RESULT" for row in rows) == 50
    assert sum(row.get("status") == "SETTLED" for row in rows) == 50

    loads, sends = adapter.loads, len(adapter.sent)
    invalid_manifest = {**manifest, "recording_health": "UNKNOWN"}
    (tmp_path / "manifest.json").write_text(json.dumps(invalid_manifest))
    def alternate_args(run_id, journal_path):
        changed = list(args)
        changed[changed.index("--task-run-id") + 1] = run_id
        changed[changed.index("--journal") + 1] = str(journal_path)
        return changed
    with pytest.raises(runner.RunnerError, match="recorder health"):
        runner.main(alternate_args("r046-20261011T100100Z-badhealth", tmp_path / "bad-health.jsonl"),
            _fake_deps={"adapter": adapter, "clock": clock.monotonic,
                "sleep": clock.sleep, "monotonic_ns": clock.monotonic_ns})
    assert adapter.loads == loads and len(adapter.sent) == sends

    invalid_manifest["recording_health"] = "HEALTHY"
    invalid_manifest["health_observed_mono_ns"] = clock.ns
    (tmp_path / "manifest.json").write_text(json.dumps(invalid_manifest))
    invalid_config = {**config, "starting_nonce": -1}
    config_path.write_text(json.dumps(invalid_config))
    with pytest.raises(runner.RunnerError, match="starting nonce"):
        runner.main(alternate_args("r046-20261011T100200Z-badnonce", tmp_path / "bad-nonce.jsonl"),
            _fake_deps={"adapter": adapter, "clock": clock.monotonic,
                "sleep": clock.sleep, "monotonic_ns": clock.monotonic_ns})
    assert adapter.loads == loads and len(adapter.sent) == sends

    config_path.write_text(json.dumps(config))
    adapter.bad_fee = True
    with pytest.raises(runner.RunnerError, match="violates approved cap"):
        runner.main(alternate_args("r046-20261011T100300Z-badfee", tmp_path / "bad-fee.jsonl"),
            _fake_deps={"adapter": adapter, "clock": clock.monotonic,
                "sleep": clock.sleep, "monotonic_ns": clock.monotonic_ns})
    adapter.bad_fee = False
    assert adapter.loads == loads and len(adapter.sent) == sends

    unresolved = tmp_path / "carry-unresolved.jsonl"
    unresolved_journal = AppendOnlyJournal(unresolved, "r046-20261011T000000Z-unresolved")
    unresolved_journal.append(nonce=9, status="UNKNOWN", spend_usd="0")
    unresolved_journal.close()
    unresolved_ledger = tmp_path / "budget-unresolved.json"
    unresolved_ledger.write_text(json.dumps({"coverage_complete": True, "through_utc":
        datetime.now(timezone.utc).date().isoformat() + "T00:00:00Z", "cumulative_settled_usd": "0",
        "today_settled_usd": "0", "source_journal": {"path": str(unresolved),
        "sha256": hashlib.sha256(unresolved.read_bytes()).hexdigest()}}))
    bad_ledger_args = alternate_args("r046-20261011T100400Z-unresolved", tmp_path / "unresolved.jsonl")
    bad_ledger_args[bad_ledger_args.index("--budget-ledger") + 1] = str(unresolved_ledger)
    with pytest.raises(runner.RunnerError, match="unresolved"):
        runner.main(bad_ledger_args, _fake_deps={"adapter": adapter, "clock": clock.monotonic,
            "sleep": clock.sleep, "monotonic_ns": clock.monotonic_ns})
    assert adapter.loads == loads and len(adapter.sent) == sends
