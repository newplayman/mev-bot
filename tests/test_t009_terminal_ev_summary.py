import hashlib
import json
from pathlib import Path

import pytest

from tools.chain_census import t009_terminal_ev_summary as ev


def put_json(path: Path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, separators=(",", ":")) + "\n", encoding="utf-8")


def fixture_run(monkeypatch, tmp_path, publish_upstream_reference=True):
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
    source_manifest_sha = hashlib.sha256((source / "source_manifest.json").read_bytes()).hexdigest()
    upstream_obj = {"accepted": True, "accepted_source_only": True,
                    "source_manifest_sha256": source_manifest_sha,
                    "collector_sha256": ev.COLLECTOR_SHA, "owner_sha256": ev.OWNER_SHA}
    upstream_bytes = (json.dumps(upstream_obj, separators=(",", ":")) + "\n").encode()
    upstream = ev.upstream_reference_path(run)
    if publish_upstream_reference:
        upstream.write_bytes(upstream_bytes)
    monkeypatch.setattr(ev, "UPSTREAM_ACCEPTANCE_SHA", hashlib.sha256(upstream_bytes).hexdigest())
    acceptance = ev.terminal_acceptance_path(run)
    put_json(acceptance, {"accepted": True, "accepted_source_only": True, "run_id": ev.RUN_ID,
                          "run_dir": str(run), "source_root": str(source),
                          "source_manifest_sha256": source_manifest_sha,
                          "upstream_source_acceptance": {"referenced_path": str(upstream),
                              "sha256": ev.UPSTREAM_ACCEPTANCE_SHA},
                          "collector_sha256": ev.COLLECTOR_SHA, "owner_sha256": ev.OWNER_SHA,
                          "terminal_helper_sha256": hashlib.sha256(Path(ev.__file__).read_bytes()).hexdigest(),
                          "captured_processes": [{"pid": p, "start_ticks": t, "boot_id": ev.BOOT_ID}
                                                 for p, t in ev.CAPTURED.items()]})
    put_json(run / "owner_state.json", {"status": "STOPPED", "owner_pid": 101, "gate_pid": 102,
                                       "collector_pid": 106, "exit_reason": "COLLECTOR_EXIT_1",
                                       "owner_finished_epoch": 10000})
    runtime = []
    for i in range(5):
        runtime.append({"type": "head", "number": 100 + i, "hash": f"0x{i:064x}", "received_epoch": 900 + i})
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
                      "required_output_raw": 90 + i, "best_quote_out_raw": 100 + i, "route_used": "UNISWAP_V3",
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


def generate(run, acceptance, **kwargs):
    acceptance_sha = hashlib.sha256(acceptance.read_bytes()).hexdigest()
    return ev.generate(run, acceptance, acceptance_sha, **kwargs)


def test_terminal_summary_reports_unknown_net_and_absent_valid_start(monkeypatch, tmp_path):
    run, collector, source, acceptance = fixture_run(monkeypatch, tmp_path)
    upstream_before = ev.upstream_reference_path(run).read_bytes()
    result = generate(run, acceptance, process_probe=exited, guard_probe=safe_guard)
    assert result["accepted"] is False and result["runtime_started"] is False
    assert result["summary"]["net"]["positive_unique_orders"] is None
    assert result["summary"]["header"]["valid_start_epoch"] is None
    assert result["summary"]["api"]["unique_orders_per_hour"] is None
    assert result["parent_acceptance"]["terminal_marker_sha256"] == hashlib.sha256(acceptance.read_bytes()).hexdigest()
    assert len(json.dumps(result).encode()) <= 32768
    assert ev.upstream_reference_path(run).read_bytes() == upstream_before
    assert not (run / "SOURCE_ACCEPTANCE.json").exists()
    assert acceptance.name.startswith("TERMINAL_EV_SOURCE_ACCEPTANCE_")


def test_existing_legacy_acceptance_file_is_never_overwritten_or_used(monkeypatch, tmp_path):
    run, collector, source, acceptance = fixture_run(monkeypatch, tmp_path)
    legacy = run / "SOURCE_ACCEPTANCE.json"
    legacy.write_bytes(b"legacy path must stay untouched\n")
    before = legacy.read_bytes()
    result = generate(run, acceptance, process_probe=exited, guard_probe=safe_guard)
    assert result["accepted"] is False
    assert legacy.read_bytes() == before


def test_upstream_reference_path_and_sha_are_explicitly_bound(monkeypatch, tmp_path):
    run, collector, source, acceptance = fixture_run(monkeypatch, tmp_path)
    obj = json.loads(acceptance.read_text())
    obj["upstream_source_acceptance"]["referenced_path"] = str(run / "SOURCE_ACCEPTANCE.json")
    put_json(acceptance, obj)
    with pytest.raises(ev.Reject, match="UPSTREAM_ACCEPTANCE_REFERENCE_BINDING_MISMATCH"):
        generate(run, acceptance, process_probe=exited, guard_probe=safe_guard)


def test_upstream_reference_bytes_must_match_bound_sha(monkeypatch, tmp_path):
    run, collector, source, acceptance = fixture_run(monkeypatch, tmp_path)
    ref = ev.upstream_reference_path(run)
    ref.write_bytes(ref.read_bytes() + b" ")
    with pytest.raises(ev.Reject, match="UPSTREAM_SOURCE_ACCEPTANCE_FILE_SHA256_MISMATCH"):
        generate(run, acceptance, process_probe=exited, guard_probe=safe_guard)


def test_missing_unique_upstream_reference_fails_closed(monkeypatch, tmp_path):
    run, collector, source, acceptance = fixture_run(monkeypatch, tmp_path, publish_upstream_reference=False)
    with pytest.raises(ev.Reject, match="UPSTREAM_SOURCE_ACCEPTANCE_FILE_SHA256_MISMATCH"):
        generate(run, acceptance, process_probe=exited, guard_probe=safe_guard)


def test_bad_manifest_is_rejected(monkeypatch, tmp_path):
    run, collector, source, acceptance = fixture_run(monkeypatch, tmp_path)
    (source / "tools/chain_census/t009_nodeactivate_owner.py").write_text("mutated\n")
    with pytest.raises(ev.Reject, match="SOURCE_FILE_HASH_MISMATCH"):
        generate(run, acceptance, process_probe=exited, guard_probe=safe_guard)


def test_wrong_run_and_unaccepted_manifest_are_rejected(monkeypatch, tmp_path):
    run, collector, source, acceptance = fixture_run(monkeypatch, tmp_path)
    with pytest.raises(ev.Reject, match="RUN_PATH_MISMATCH"):
        ev.generate(run.parent / "other", acceptance, hashlib.sha256(acceptance.read_bytes()).hexdigest(), process_probe=exited)
    obj = json.loads(acceptance.read_text())
    obj["accepted"] = False
    put_json(acceptance, obj)
    with pytest.raises(ev.Reject, match="PARENT_SOURCE_ACCEPTANCE_REQUIRED"):
        generate(run, acceptance, process_probe=exited, guard_probe=safe_guard)


def test_parent_acceptance_wholefile_sha_is_mandatory(monkeypatch, tmp_path):
    run, collector, source, acceptance = fixture_run(monkeypatch, tmp_path)
    with pytest.raises(ev.Reject, match="PARENT_ACCEPTANCE_WHOLEFILE_SHA256_MISMATCH"):
        ev.generate(run, acceptance, "0" * 64, process_probe=exited, guard_probe=safe_guard)


def test_bad_parent_sha_is_rejected_before_raw_inventory(monkeypatch, tmp_path):
    run, collector, source, acceptance = fixture_run(monkeypatch, tmp_path)
    original = ev.inventory_inputs
    def forbidden(_collector):
        raise AssertionError("raw collector inventory must wait for parent whole-file SHA")
    monkeypatch.setattr(ev, "inventory_inputs", forbidden)
    with pytest.raises(ev.Reject, match="PARENT_ACCEPTANCE_WHOLEFILE_SHA256_MISMATCH"):
        ev.generate(run, acceptance, "0" * 64, process_probe=exited, guard_probe=safe_guard)
    monkeypatch.setattr(ev, "inventory_inputs", original)
    assert ev.upstream_reference_path(run).read_bytes()


def test_marker_mutation_after_verification_fails_closed(monkeypatch, tmp_path):
    run, collector, source, acceptance = fixture_run(monkeypatch, tmp_path)
    verify = ev.verify_parent_acceptance
    def verify_then_mutate(*args):
        result = verify(*args)
        with acceptance.open("a", encoding="utf-8") as f: f.write(" ")
        return result
    monkeypatch.setattr(ev, "verify_parent_acceptance", verify_then_mutate)
    with pytest.raises(ev.Reject, match="ACCEPTED_SOURCE_CHANGED_AFTER_PREFLIGHT"):
        generate(run, acceptance, process_probe=exited, guard_probe=safe_guard)


def test_footer_hash_must_match_same_height_head(monkeypatch, tmp_path):
    run, collector, source, acceptance = fixture_run(monkeypatch, tmp_path)
    rows = [json.loads(x) for x in (collector / "runtime_evidence.jsonl").read_text().splitlines()]
    footer = next(x for x in rows if x.get("type") == "block_footer")
    footer["block_hash"] = "0x" + "f" * 64
    (collector / "runtime_evidence.jsonl").write_text("".join(json.dumps(x) + "\n" for x in rows))
    with pytest.raises(ev.Reject, match="FOOTER_HEADER_HASH_MISMATCH"):
        generate(run, acceptance, process_probe=exited, guard_probe=safe_guard)


def test_nonfinite_footer_epoch_fails_closed(monkeypatch, tmp_path):
    run, collector, source, acceptance = fixture_run(monkeypatch, tmp_path)
    rows = [json.loads(x) for x in (collector / "runtime_evidence.jsonl").read_text().splitlines()]
    footer = next(x for x in rows if x.get("type") == "block_footer")
    footer["epoch"] = float("nan")
    (collector / "runtime_evidence.jsonl").write_text("".join(json.dumps(x) + "\n" for x in rows))
    with pytest.raises(ev.Reject, match="FOOTER_HEIGHT_HASH_OR_EPOCH_INVALID"):
        generate(run, acceptance, process_probe=exited, guard_probe=safe_guard)


def test_corrupt_footer_hash_fails_closed(monkeypatch, tmp_path):
    run, collector, source, acceptance = fixture_run(monkeypatch, tmp_path)
    rows = [json.loads(x) for x in (collector / "runtime_evidence.jsonl").read_text().splitlines()]
    footer = next(x for x in rows if x.get("type") == "block_footer")
    footer["block_hash"] = "0x1234"
    (collector / "runtime_evidence.jsonl").write_text("".join(json.dumps(x) + "\n" for x in rows))
    with pytest.raises(ev.Reject, match="FOOTER_HEIGHT_HASH_OR_EPOCH_INVALID"):
        generate(run, acceptance, process_probe=exited, guard_probe=safe_guard)


def test_header_and_footer_epoch_regressions_disable_continuity(monkeypatch, tmp_path):
    run, collector, source, acceptance = fixture_run(monkeypatch, tmp_path)
    rows = [json.loads(x) for x in (collector / "runtime_evidence.jsonl").read_text().splitlines()]
    heads = [x for x in rows if x.get("type") == "head"]
    footers = [x for x in rows if x.get("type") == "block_footer"]
    heads[1]["received_epoch"] = 800
    footers[1]["epoch"] = 999
    (collector / "runtime_evidence.jsonl").write_text("".join(json.dumps(x) + "\n" for x in rows))
    summary = generate(run, acceptance, process_probe=exited, guard_probe=safe_guard)["summary"]
    assert summary["header"]["epoch_regression_count"] == 1
    assert summary["footer"]["footer_epoch_regression_count"] == 1
    assert summary["footer"]["continuous"] is False


def test_incomplete_sampling_gap_footer_without_head_is_counted_not_certified(monkeypatch, tmp_path):
    run, collector, source, acceptance = fixture_run(monkeypatch, tmp_path)
    rows = [json.loads(x) for x in (collector / "runtime_evidence.jsonl").read_text().splitlines()]
    target_height = 102
    rows = [x for x in rows if not (x.get("type") == "head" and x.get("number") == target_height)]
    footer = next(x for x in rows if x.get("type") == "block_footer" and x.get("block_number") == target_height)
    footer.update(complete=False, status="SAMPLING_GAP")
    (collector / "runtime_evidence.jsonl").write_text("".join(json.dumps(x) + "\n" for x in rows))
    summary = generate(run, acceptance, process_probe=exited, guard_probe=safe_guard)["summary"]["footer"]
    assert summary["incomplete_footers_without_head_record"] == 1
    assert summary["continuous"] is False


def test_live_captured_pid_fails_closed(monkeypatch, tmp_path):
    run, collector, source, acceptance = fixture_run(monkeypatch, tmp_path)
    def alive(pid):
        if pid == 101: return ("present", 1001, "boot-test")
        return ("absent", None, None)
    with pytest.raises(ev.Reject, match="PROCESS_IDENTITY_NOT_TERMINAL"):
        generate(run, acceptance, process_probe=alive, guard_probe=safe_guard)


def test_corrupt_jsonl_fails_closed(monkeypatch, tmp_path):
    run, collector, source, acceptance = fixture_run(monkeypatch, tmp_path)
    with (collector / "evaluations.jsonl").open("a") as f: f.write('{"truncated":\n')
    with pytest.raises(ev.Reject, match="CORRUPT_JSONL"):
        generate(run, acceptance, process_probe=exited, guard_probe=safe_guard)


def test_fake_net_claim_and_zero_quote_do_not_become_positive_or_negative(monkeypatch, tmp_path):
    run, collector, source, acceptance = fixture_run(monkeypatch, tmp_path)
    rows = [json.loads(x) for x in (collector / "evaluations.jsonl").read_text().splitlines()]
    rows[0]["best_quote_out_raw"] = 0
    rows[0]["can_claim_net_positive"] = True
    rows[0]["gas_status"] = "EXACTCALL_MEASURED_SAME_WEI_UNIT"
    rows[0]["net_profit_raw"] = 999
    (collector / "evaluations.jsonl").write_text("".join(json.dumps(x) + "\n" for x in rows))
    summary = generate(run, acceptance, process_probe=exited, guard_probe=safe_guard)["summary"]
    assert summary["net"]["positive_unique_orders"] is None
    assert summary["evaluations"]["quote_zero_sentinel_count"] == 1
    assert summary["evaluations"]["quote_success_count"] == 4


def test_fill_flag_does_not_promote_evaluation_block_to_actual_fill_block(monkeypatch, tmp_path):
    run, collector, source, acceptance = fixture_run(monkeypatch, tmp_path)
    rows = [json.loads(x) for x in (collector / "evaluations.jsonl").read_text().splitlines()]
    rows[0].update(on_chain_fill_detected=True, fill_timestamp=1101.0, quote_completed_timestamp=1100.0)
    rows[1].update(on_chain_fill_detected=True, fill_timestamp=1102.0, quote_completed_timestamp=0)
    (collector / "evaluations.jsonl").write_text("".join(json.dumps(x) + "\n" for x in rows))
    runtime_path = collector / "runtime_evidence.jsonl"
    runtime_rows = [json.loads(x) for x in runtime_path.read_text().splitlines()]
    runtime_rows = [x for x in runtime_rows if x.get("order_hash") != rows[1]["order_hash"]]
    runtime_path.write_text("".join(json.dumps(x) + "\n" for x in runtime_rows))
    summary = generate(run, acceptance, process_probe=exited, guard_probe=safe_guard)["summary"]["fills_by_unique_order"]
    assert summary["actual_fill_block"] is None
    assert summary["actual_fill_block_known_orders"] == 0
    assert summary["fill_detected_without_independent_block_orders"] == 2
    assert summary["same_block_unknown_timing"] is None
    assert summary["earlier_than_fill"] is None
    assert summary["firstseen_clock_missing_orders"] == 1
    assert summary["quote_block_relation_to_fill_block"]["same_current_evaluation_block_orders"] == 2
    assert summary["completed_before_observed_fill_receipt_orders"] == 1


def test_gross_flag_is_checked_against_quote_minus_required_scalar(monkeypatch, tmp_path):
    run, collector, source, acceptance = fixture_run(monkeypatch, tmp_path)
    rows = [json.loads(x) for x in (collector / "evaluations.jsonl").read_text().splitlines()]
    rows[0]["required_output_raw"] = rows[0]["best_quote_out_raw"] + 1
    (collector / "evaluations.jsonl").write_text("".join(json.dumps(x) + "\n" for x in rows))
    summary = generate(run, acceptance, process_probe=exited, guard_probe=safe_guard)["summary"]
    assert summary["gross_scalar_diagnostic"]["matches_reported_flag_records"] == 4
    assert summary["gross_scalar_diagnostic"]["mismatches_reported_flag_records"] == 1
    assert summary["gross"]["positive_records"] == 4
    assert summary["gross"]["reported_positive_flag_records"] == 5
    assert summary["net"]["first_certifiable_netpositive_orders"] is None
    assert summary["net"]["early_before_fill_count"] is None


def test_unrelated_summary_file_is_ignored_but_symlinks_are_rejected(monkeypatch, tmp_path):
    run, collector, source, acceptance = fixture_run(monkeypatch, tmp_path)
    (collector / "terminal_ev_summary.json").write_text("existing\n")
    assert generate(run, acceptance, process_probe=exited, guard_probe=safe_guard)["accepted"] is False
    link = collector / "bad-link.jsonl"
    link.symlink_to(collector / "evaluations.jsonl")
    with pytest.raises(ev.Reject, match="COLLECTOR_SYMLINK"):
        generate(run, acceptance, process_probe=exited, guard_probe=safe_guard)


def test_source_mutation_during_streaming_fails_closed(monkeypatch, tmp_path):
    run, collector, source, acceptance = fixture_run(monkeypatch, tmp_path)
    original = ev.summarize_inputs
    def mutate_after_read(path):
        value = original(path)
        with (collector / "evaluations.jsonl").open("a") as f: f.write("{}\n")
        return value
    monkeypatch.setattr(ev, "summarize_inputs", mutate_after_read)
    with pytest.raises(ev.Reject, match="INPUT_INODE_SIZE_MTIME_OR_SHA_CHANGED"):
        generate(run, acceptance, process_probe=exited, guard_probe=safe_guard)


def test_failed_runtime_guard_never_summarizes(monkeypatch, tmp_path):
    run, collector, source, acceptance = fixture_run(monkeypatch, tmp_path)
    def blocked(): raise ev.Reject("P4_WINDOW_PRESENT")
    with pytest.raises(ev.Reject, match="P4_WINDOW_PRESENT"):
        generate(run, acceptance, process_probe=exited, guard_probe=blocked)
