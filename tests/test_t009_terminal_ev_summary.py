import hashlib
import json
from pathlib import Path

import pytest

from tools.chain_census import t009_terminal_ev_summary as ev


def put_json(path: Path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, separators=(",", ":")) + "\n", encoding="utf-8")


def fixture_run(monkeypatch, tmp_path):
    run = tmp_path / "run"
    source = tmp_path / "src"
    collector = run / "collector"
    collector.mkdir(parents=True)
    source.mkdir()
    monkeypatch.setattr(ev, "RUN_DIR", run)
    monkeypatch.setattr(ev, "SOURCE_DIR", source)
    monkeypatch.setattr(ev, "RUN_ID", "TEST_RUN")
    monkeypatch.setattr(ev, "BOOT_ID", "boot-test")
    monkeypatch.setattr(ev, "CAPTURED", {101: 1001, 102: 1002, 103: 1003, 104: 1004, 105: 1005, 106: 1006})
    collector_source = source / "tools/chain_census/t009_shadowfiller.py"
    owner_source = source / "tools/chain_census/t009_nodeactivate_owner.py"
    collector_source.parent.mkdir(parents=True)
    collector_source.write_text("collector schema fixture\n")
    owner_source.write_text("owner schema fixture\n")
    monkeypatch.setattr(ev, "COLLECTOR_SHA", hashlib.sha256(collector_source.read_bytes()).hexdigest())
    monkeypatch.setattr(ev, "OWNER_SHA", hashlib.sha256(owner_source.read_bytes()).hexdigest())
    filemap = {
        "tools/chain_census/t009_shadowfiller.py": hashlib.sha256(collector_source.read_bytes()).hexdigest(),
        "tools/chain_census/t009_nodeactivate_owner.py": hashlib.sha256(owner_source.read_bytes()).hexdigest(),
    }
    manifest = {"bundle_file_count": len(filemap), "collector_sha256": ev.COLLECTOR_SHA,
                "owner_sha256": ev.OWNER_SHA, "files": filemap}
    put_json(source / "source_manifest.json", manifest)
    acceptance = run / "SOURCE_ACCEPTANCE.json"
    put_json(acceptance, {"accepted": True, "accepted_source_only": True, "run_id": ev.RUN_ID,
                          "run_dir": str(run), "source_root": str(source),
                          "source_manifest_sha256": hashlib.sha256((source / "source_manifest.json").read_bytes()).hexdigest(),
                          "upstream_source_acceptance_sha256": ev.UPSTREAM_ACCEPTANCE_SHA,
                          "collector_sha256": ev.COLLECTOR_SHA, "owner_sha256": ev.OWNER_SHA,
                          "terminal_helper_sha256": hashlib.sha256(Path(ev.__file__).read_bytes()).hexdigest(),
                          "captured_processes": [{"pid": p, "start_ticks": t, "boot_id": ev.BOOT_ID}
                                                 for p, t in ev.CAPTURED.items()]})
    put_json(run / "owner_state.json", {"status": "STOPPED", "owner_pid": 101, "gate_pid": 102,
                                       "collector_pid": 106, "exit_reason": "COLLECTOR_EXIT_1",
                                       "owner_finished_epoch": 10000})
    runtime = []
    for i in range(5):
        runtime.append({"type": "head", "number": 100 + i, "hash": f"0x{i:064x}"})
        runtime.append({"type": "block_footer", "block_number": 100 + i, "block_hash": f"0x{i:064x}",
                        "complete": True, "status": "COMPLETE", "epoch": 1000 + i})
    (collector / "runtime_evidence.jsonl").write_text("".join(json.dumps(x) + "\n" for x in runtime))
    (collector / "sampling_gaps.jsonl").write_text("")
    (collector / "api_poll_evidence.jsonl").write_text(json.dumps({"type": "api_response", "received_epoch": 1,
                                                                          "metadata": {}}) + "\n")
    evals = []
    for i in range(5):
        evals.append({"order_hash": f"0x{i+1:064x}", "block_number": 100 + i,
                      "evaluation_node_epoch": 1000 + i, "quote_completed_timestamp": 1100 + i,
                      "best_quote_out_raw": 100 + i, "route_used": "UNISWAP_V3",
                      "is_gross_positive": True, "gross_spread_raw": 10,
                      "gas_status": "GAS_UNMEASURED", "net_profit_raw": 9,
                      "can_claim_net_positive": True})
        runtime.append({"type": "order_verified", "order_hash": f"0x{i+1:064x}",
                        "api_response_epoch": 900 + i, "block_number": 100 + i})
    (collector / "runtime_evidence.jsonl").write_text("".join(json.dumps(x) + "\n" for x in runtime))
    (collector / "evaluations.jsonl").write_text("".join(json.dumps(x) + "\n" for x in evals))
    return run, collector, source, acceptance


def exited(_pid):
    return ("absent", None, None)


def safe_guard():
    return {"p4_window": "ABSENT", "root_used_percent": 50.0}


def test_terminal_summary_reports_unknown_net_and_absent_valid_start(monkeypatch, tmp_path):
    run, collector, source, acceptance = fixture_run(monkeypatch, tmp_path)
    result = ev.generate(run, acceptance, process_probe=exited, guard_probe=safe_guard)
    assert result["accepted"] is False and result["runtime_started"] is False
    assert result["summary"]["net"]["positive_unique_orders"] is None
    assert result["summary"]["header"]["valid_start_epoch"] is None
    assert result["summary"]["api"]["unique_orders_per_hour"] is None
    assert len(json.dumps(result).encode()) <= 32768


def test_bad_manifest_is_rejected(monkeypatch, tmp_path):
    run, collector, source, acceptance = fixture_run(monkeypatch, tmp_path)
    (source / "tools/chain_census/t009_nodeactivate_owner.py").write_text("mutated\n")
    with pytest.raises(ev.Reject, match="SOURCE_FILE_HASH_MISMATCH"):
        ev.generate(run, acceptance, process_probe=exited, guard_probe=safe_guard)


def test_wrong_run_and_unaccepted_manifest_are_rejected(monkeypatch, tmp_path):
    run, collector, source, acceptance = fixture_run(monkeypatch, tmp_path)
    with pytest.raises(ev.Reject, match="RUN_PATH_MISMATCH"):
        ev.generate(run.parent / "other", acceptance, process_probe=exited)
    obj = json.loads(acceptance.read_text())
    obj["accepted"] = False
    put_json(acceptance, obj)
    with pytest.raises(ev.Reject, match="PARENT_SOURCE_ACCEPTANCE_REQUIRED"):
        ev.generate(run, acceptance, process_probe=exited, guard_probe=safe_guard)


def test_live_captured_pid_fails_closed(monkeypatch, tmp_path):
    run, collector, source, acceptance = fixture_run(monkeypatch, tmp_path)
    def alive(pid):
        if pid == 101: return ("present", 1001, "boot-test")
        return ("absent", None, None)
    with pytest.raises(ev.Reject, match="PROCESS_IDENTITY_NOT_TERMINAL"):
        ev.generate(run, acceptance, process_probe=alive, guard_probe=safe_guard)


def test_corrupt_jsonl_fails_closed(monkeypatch, tmp_path):
    run, collector, source, acceptance = fixture_run(monkeypatch, tmp_path)
    with (collector / "evaluations.jsonl").open("a") as f: f.write('{"truncated":\n')
    with pytest.raises(ev.Reject, match="CORRUPT_JSONL"):
        ev.generate(run, acceptance, process_probe=exited, guard_probe=safe_guard)


def test_fake_net_claim_and_zero_quote_do_not_become_positive_or_negative(monkeypatch, tmp_path):
    run, collector, source, acceptance = fixture_run(monkeypatch, tmp_path)
    rows = [json.loads(x) for x in (collector / "evaluations.jsonl").read_text().splitlines()]
    rows[0]["best_quote_out_raw"] = 0
    rows[0]["can_claim_net_positive"] = True
    rows[0]["gas_status"] = "EXACTCALL_MEASURED_SAME_WEI_UNIT"
    rows[0]["net_profit_raw"] = 999
    (collector / "evaluations.jsonl").write_text("".join(json.dumps(x) + "\n" for x in rows))
    summary = ev.generate(run, acceptance, process_probe=exited, guard_probe=safe_guard)["summary"]
    assert summary["net"]["positive_unique_orders"] is None
    assert summary["evaluations"]["quote_zero_sentinel_count"] == 1
    assert summary["evaluations"]["quote_success_count"] == 4


def test_same_block_fill_is_unknown_and_missing_completion_is_separate(monkeypatch, tmp_path):
    run, collector, source, acceptance = fixture_run(monkeypatch, tmp_path)
    rows = [json.loads(x) for x in (collector / "evaluations.jsonl").read_text().splitlines()]
    rows[0].update(on_chain_fill_detected=True, fill_timestamp=1101.0, quote_completed_timestamp=1100.0)
    rows[1].update(on_chain_fill_detected=True, fill_timestamp=1102.0, quote_completed_timestamp=0)
    (collector / "evaluations.jsonl").write_text("".join(json.dumps(x) + "\n" for x in rows))
    runtime_path = collector / "runtime_evidence.jsonl"
    runtime_rows = [json.loads(x) for x in runtime_path.read_text().splitlines()]
    runtime_rows = [x for x in runtime_rows if x.get("order_hash") != rows[1]["order_hash"]]
    runtime_path.write_text("".join(json.dumps(x) + "\n" for x in runtime_rows))
    summary = ev.generate(run, acceptance, process_probe=exited, guard_probe=safe_guard)["summary"]["fills_by_unique_order"]
    assert summary["same_block_unknown_timing"] == 1
    assert summary["no_firstseen_clock"] == 1
    assert summary["earlier_than_fill"] == 0


def test_unrelated_summary_file_is_ignored_but_symlinks_are_rejected(monkeypatch, tmp_path):
    run, collector, source, acceptance = fixture_run(monkeypatch, tmp_path)
    (collector / "terminal_ev_summary.json").write_text("existing\n")
    assert ev.generate(run, acceptance, process_probe=exited, guard_probe=safe_guard)["accepted"] is False
    link = collector / "bad-link.jsonl"
    link.symlink_to(collector / "evaluations.jsonl")
    with pytest.raises(ev.Reject, match="COLLECTOR_SYMLINK"):
        ev.generate(run, acceptance, process_probe=exited, guard_probe=safe_guard)


def test_source_mutation_during_streaming_fails_closed(monkeypatch, tmp_path):
    run, collector, source, acceptance = fixture_run(monkeypatch, tmp_path)
    original = ev.summarize_inputs
    def mutate_after_read(path):
        value = original(path)
        with (collector / "evaluations.jsonl").open("a") as f: f.write("{}\n")
        return value
    monkeypatch.setattr(ev, "summarize_inputs", mutate_after_read)
    with pytest.raises(ev.Reject, match="INPUT_INODE_SIZE_MTIME_OR_SHA_CHANGED"):
        ev.generate(run, acceptance, process_probe=exited, guard_probe=safe_guard)


def test_failed_runtime_guard_never_summarizes(monkeypatch, tmp_path):
    run, collector, source, acceptance = fixture_run(monkeypatch, tmp_path)
    def blocked(): raise ev.Reject("P4_WINDOW_PRESENT")
    with pytest.raises(ev.Reject, match="P4_WINDOW_PRESENT"):
        ev.generate(run, acceptance, process_probe=exited, guard_probe=blocked)
