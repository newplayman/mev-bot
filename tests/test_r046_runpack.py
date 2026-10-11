import gzip
import hashlib
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

from scripts.liq_wsnet.r046_runpack import analyze_echo_sources
from scripts.liq_wsnet.r046_scheduled_probe import assess_gates
from scripts.liq_wsnet.r028_funds_path import AppendOnlyJournal
from scripts.liq_wsnet.r046_runpack import budget_proof, stage_budget_ledger


def _echo_fixture(tmp_path):
    run = tmp_path / "recorder"; run.mkdir()
    journal_path = tmp_path / "probe.jsonl"
    journal = AppendOnlyJournal(journal_path, "r046-20261011T100000Z-echo")
    rows, metadata_rows = [], []
    for i in range(50):
        tx_hash = "0x" + f"{i + 1:064x}"
        route = "rh_official" if i < 25 else "blockrazor_us"
        send_ns, echo_ns = 1_000_000_000 + i * 30_000_000_000, 3_000_000_000 + i * 30_000_000_000
        journal.append(nonce=i, route="*", status="ROUTE_RESULT", result=tx_hash,
            route_selected=route, t_send_mono_ns=send_ns, source_id="source-a", machine_id="ohio-a",
            clock_run_id="boot-a:pid-a", source_sha256="ab" * 32)
        rows.append({"tx_hash": tx_hash, "recv_monotonic_ns": echo_ns, "seq": i + 1})
        metadata_rows.append(rows[-1])
    journal.close()
    metadata = run / "feed-20261011T10-0000.jsonl.gz"
    with gzip.open(metadata, "wt") as stream:
        for row in metadata_rows:
            stream.write(json.dumps(row) + "\n")
    raw = metadata.read_bytes()
    unknown = tmp_path / "r046-unknown-transactions.jsonl"
    unknown.write_text(json.dumps({"type": "unrelated_annotation", "tx_hash": "0x" + "ff" * 32}) + "\n")
    gaps = tmp_path / "r046-feed-gaps.jsonl"; gaps.write_text("")
    proof = {"path": str(metadata), "sha256": hashlib.sha256(raw).hexdigest(),
             "size_bytes": len(raw), "sealed": True}
    manifest = {"recording_active": True, "recording_health": "HEALTHY", "clock_source_id": "CLOCK_MONOTONIC",
        "source_id": "source-a", "machine_id": "ohio-a", "clock_run_id": "boot-a:pid-a",
        "source_sha256": "ab" * 32, "evidence": {"run_dir": str(run),
            "metadata_file_proofs": [proof], "first_original_recv_monotonic_ns": rows[0]["recv_monotonic_ns"],
            "latest_original_recv_monotonic_ns": rows[-1]["recv_monotonic_ns"]}}
    manifest_path = tmp_path / "health.json"; manifest_path.write_text(json.dumps(manifest))
    return journal_path, metadata, unknown, gaps, manifest_path, rows


def _analyze(fixture):
    journal, metadata, unknown, gaps, manifest, _ = fixture
    return analyze_echo_sources(journal, [metadata], unknown, gaps, manifest)


def test_hash_bound_provenance_pairs_50_samples_with_25_per_route(tmp_path):
    fixture = _echo_fixture(tmp_path)
    result = _analyze(fixture)
    assert result["n_paired"] == 50 and result["n_unknown"] == 0
    assert result["pairing_identity_status"] == "AVAILABLE_FROM_HASH_BOUND_RUN_PROVENANCE"
    assert result["quantile_status"] == "PASS"
    assert result["per_route"]["rh_official"]["n_paired"] == 25
    assert result["per_route"]["blockrazor_us"]["p50_ms"] == 2001.06


def test_real_module_cli_pairs_50_samples_across_concatenated_gzip_members(tmp_path):
    fixture = _echo_fixture(tmp_path)
    _, metadata, unknown, gaps, manifest, rows = fixture
    first = gzip.compress(b"".join((json.dumps(row) + "\n").encode() for row in rows[:25]), mtime=0)
    second = gzip.compress(b"".join((json.dumps(row) + "\n").encode() for row in rows[25:]), mtime=0)
    metadata.write_bytes(first + second)
    proof = {"path": str(metadata), "sha256": hashlib.sha256(metadata.read_bytes()).hexdigest(),
             "size_bytes": metadata.stat().st_size, "sealed": True}
    manifest_doc = json.loads(manifest.read_text())
    manifest_doc["evidence"]["metadata_file_proofs"] = [proof]
    manifest.write_text(json.dumps(manifest_doc))
    output = tmp_path / "echo-output.json"
    command = [sys.executable, "-m", "scripts.liq_wsnet.r046_runpack", "echo",
        "--journal", str(fixture[0]), "--metadata", str(metadata), "--unknown-ledger", str(unknown),
        "--gap-ledger", str(gaps), "--manifest", str(manifest), "--output", str(output)]
    completed = subprocess.run(command, capture_output=True, text=True, check=False)
    assert completed.returncode == 0, completed.stdout + completed.stderr
    result = json.loads(output.read_text())
    assert result["status"] == "PASS"
    assert result["n_paired"] == 50
    assert result["per_route"]["rh_official"]["n_paired"] == 25
    assert result["per_route"]["blockrazor_us"]["n_paired"] == 25


def test_unrelated_unknown_type_does_not_stop_pairs_and_gap_only_excludes_matching_window(tmp_path):
    fixture = _echo_fixture(tmp_path)
    fixture[3].write_text(json.dumps({"type": "gap", "start_mono_ns": fixture[5][3]["recv_monotonic_ns"],
                                      "end_mono_ns": fixture[5][3]["recv_monotonic_ns"]}) + "\n")
    result = _analyze(fixture)
    assert result["per_route"]["rh_official"]["status"] == "UNKNOWN"
    assert result["per_route"]["rh_official"]["n_paired"] == 24
    assert result["per_route"]["blockrazor_us"]["status"] == "PASS"
    assert result["gap_ledger"]["matched_echo_rows"] == 1
    assert result["quantile_status"] == "UNKNOWN"


def test_unmatched_unknown_hash_does_not_poison_sends_but_matching_hash_does(tmp_path):
    fixture = _echo_fixture(tmp_path)
    fixture[2].write_text(json.dumps({"type": "unknown_tx", "tx_hash": "0x" + "ee" * 32}) + "\n")
    assert _analyze(fixture)["n_paired"] == 50
    fixture[2].write_text(json.dumps({"type": "unknown_tx", "tx_hash": fixture[5][0]["tx_hash"]}) + "\n")
    result = _analyze(fixture)
    assert result["per_route"]["rh_official"]["n_unknown"] == 1
    assert result["per_route"]["rh_official"]["status"] == "UNKNOWN"


def test_modified_or_unlisted_metadata_cannot_receive_manifest_identity(tmp_path):
    fixture = _echo_fixture(tmp_path)
    fixture[1].write_bytes(fixture[1].read_bytes() + b"tamper")
    with pytest.raises(ValueError, match="SHA/size"):
        _analyze(fixture)


def test_small_route_denominator_is_degenerate_and_excluded(tmp_path):
    fixture = _echo_fixture(tmp_path)
    rows = fixture[5]
    # Remove the last 25 BR journal entries while preserving the source metadata; route n is still explicit.
    kept = [json.loads(line) for line in fixture[0].read_text().splitlines()
            if json.loads(line).get("route_selected") == "rh_official"]
    fixture[0].write_text("".join(json.dumps(row) + "\n" for row in kept))
    result = _analyze(fixture)
    assert result["per_route"]["blockrazor_us"]["status"] == "DEGENERATE"
    assert result["excluded_degenerate_routes"] == ["blockrazor_us"]
    assert result["quantile_status"] == "DEGENERATE"


def test_gate_assessment_returns_data_derived_negative_result():
    result = assess_gates(preflight="BLOCKED", daily_upper_usd="1.01", cumulative_upper_usd="4",
        carryover_known=False, recording_seconds=3599, recording_health="UNKNOWN",
        nonce_interval_seconds=[29], routes=["rh_official"])
    assert result["verdict"] == "BLOCKED"
    assert not any(result["checks"].values())


def _budget_fixture(tmp_path):
    source = tmp_path / "carry.jsonl"
    carry = AppendOnlyJournal(source, "r046-20261011T090000Z-carry")
    carry.append(status="SETTLED", nonce=4, spend_usd="0.2")
    carry.close()
    today = datetime.now(timezone.utc).date().isoformat()
    ledger = tmp_path / "ledger.json"
    ledger.write_text(json.dumps({"coverage_complete": True, "through_utc": today + "T00:00:00Z",
        "cumulative_settled_usd": "0.2", "today_settled_usd": "0.2",
        "source_journal": {"path": str(source), "sha256": hashlib.sha256(source.read_bytes()).hexdigest()}}))
    config = tmp_path / "config.json"; config.write_text(json.dumps({"starting_nonce": 10}))
    runner = tmp_path / "runner.py"; runner.write_text("pass\n")
    journal = tmp_path / "probe.jsonl"; journal.write_text("")
    evidence = []
    for name, unit, value in (("balance", "wei", "123"), ("fee", "gwei", "1")):
        source_path = tmp_path / f"{name}-source.json"; source_path.write_text(json.dumps({"value": value}))
        path = tmp_path / f"{name}.json"
        path.write_text(json.dumps({"schema": "r046-readonly-value-v1",
            "observed_utc": datetime.now(timezone.utc).isoformat(), "value": value, "unit": unit,
            "source_path": str(source_path), "source_sha256": hashlib.sha256(source_path.read_bytes()).hexdigest()}))
        evidence.append(path)
    return today, config, runner, journal, ledger, evidence


def _budget_call(fixture, *, daily="0.3", cumulative="0.5", start_nonce=10, pending_nonce=10):
    today, config, runner, journal, ledger, evidence = fixture
    return budget_proof(dated_utc=today, config_path=config, runner_path=runner,
        journal_path=journal, canonical_path=ledger, daily_upper_usd=daily,
        cumulative_upper_usd=cumulative, starting_nonce=start_nonce, pending_nonce=pending_nonce,
        balance_evidence_path=evidence[0], fee_evidence_path=evidence[1])


def test_budget_proof_checks_real_settlements_evidence_age_sha_and_nonce(tmp_path):
    fixture = _budget_fixture(tmp_path)
    result = _budget_call(fixture)
    assert result["status"] == "PASS"
    assert result["dated_today_total_usd"] == "0.2"
    assert _budget_call(fixture, daily="0.1")["status"] == "BLOCKED"
    assert _budget_call(fixture, start_nonce=10, pending_nonce=11)["status"] == "BLOCKED"
    own = AppendOnlyJournal(fixture[3], "r046-20261011T100000Z-own")
    own.append(status="UNKNOWN", nonce=10, spend_usd="0")
    own.close()
    assert _budget_call(fixture)["status"] == "BLOCKED"
    fixture[3].write_text("")
    evidence = fixture[-1][0]
    doc = json.loads(evidence.read_text()); doc["source_sha256"] = "bad"
    evidence.write_text(json.dumps(doc))
    assert _budget_call(fixture)["status"] == "BLOCKED"


def test_stage_budget_ledger_checks_canonical_closure_and_runner_validator(tmp_path):
    source = tmp_path / "carry-source.jsonl"
    carry = AppendOnlyJournal(source, "r046-20261011T090000Z-carry")
    tx_hash = "0x" + "33" * 32
    carry.append(status="SETTLED", nonce=88, spend_usd="0.15", result=tx_hash)
    carry.close()
    closure = tmp_path / "closure.json"
    closure.write_text(json.dumps({"derived_settlements": [{"task_run_id": "r046-20261011T090000Z-carry",
        "nonce": 88, "status": "SETTLED", "spend_usd": "0.15", "transaction_hash": tx_hash}]}))
    output_source, output_ledger = tmp_path / "staged-carry.jsonl", tmp_path / "staged-ledger.json"
    validation_journal = tmp_path / "empty-probe.jsonl"; validation_journal.write_text("")
    result = stage_budget_ledger(dated_utc=datetime.now(timezone.utc).date().isoformat(),
        carry_journal=source, canonical_closure=closure, output_journal=output_source,
        output_ledger=output_ledger, validation_journal=validation_journal)
    assert result["status"] == "PASS"
    assert result["validator_cumulative_usd"] == "0.15"
    closure.write_text(json.dumps({"derived_settlements": [{"task_run_id": "r046-20261011T090000Z-carry",
        "nonce": 89, "status": "SETTLED", "spend_usd": "0.15", "transaction_hash": tx_hash}]}))
    result = stage_budget_ledger(dated_utc=datetime.now(timezone.utc).date().isoformat(),
        carry_journal=source, canonical_closure=closure, output_journal=output_source,
        output_ledger=output_ledger, validation_journal=validation_journal)
    assert result["status"] == "BLOCKED"
