import ast
import copy
import gzip
import hashlib
import io
import json
import urllib.error
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from scripts.liq_wsnet import r028_trigger_runner as runner
from scripts.liq_wsnet import r046_runpack
from scripts.liq_wsnet.r028_funds_path import AppendOnlyJournal, GateError
from scripts.liq_wsnet.reconcile_not_onchain import READ_METHODS, reconcile
from scripts.liq_wsnet.reconcile_not_onchain import (
    RECORDING_MAX_GAP_S, RECORDING_WINDOW_AFTER_S, RECORDING_WINDOW_BEFORE_S,
    RPCRequestError, _epoch_ns, _recording_evidence, rpc_call,
)
from scripts.liq_wsnet import reconcile_not_onchain as reconcile_module


RUN = "c020-c027-batch1-20261012T1615Z"
NONCE = 256
TX = "0x" + "ab" * 32
EOA = "0xb9848821eEFfeec00f0Ca06ec3155F6f2B9FA91A"
RH_URL = "https://rpc.mainnet.chain.robinhood.com"
ALCHEMY_URL = "https://robinhood-mainnet.g.alchemy.com/v2"
SENT = datetime(2026, 10, 12, 16, 17, tzinfo=timezone.utc)
NOW = SENT + timedelta(seconds=130)


def _seed_journal(path):
    path.write_text(json.dumps({"run_id": RUN, "task_run_id": RUN, "nonce": NONCE,
                                "status": "SIGNED", "timestamp_utc": SENT.isoformat(),
                                "utc_date": SENT.date().isoformat(), "spend_usd": "0"}) + "\n" +
                    json.dumps({"run_id": RUN, "task_run_id": RUN, "nonce": NONCE,
                                "status": "SEND_START", "tx_hash": "", "result": TX,
                                "send_start_utc": SENT.isoformat(),
                                "timestamp_utc": SENT.isoformat(), "utc_date": SENT.date().isoformat(),
                                "spend_usd": "0"}) + "\n")


def _fake_call(overrides=None):
    calls = []
    overrides = overrides or {}

    def call(url, method, params, *, bearer_file=None, endpoint_label="unknown"):
        assert method in READ_METHODS
        calls.append((url, method, tuple(params), bearer_file))
        key = (url, method, tuple(params))
        if key in overrides:
            return overrides[key]
        if method in {"eth_getTransactionByHash", "eth_getTransactionReceipt"}:
            return None
        if method == "eth_blockNumber":
            return "0x1234"
        return hex(NONCE)
    return call, calls


def test_rpc_call_reports_redacted_403_evidence_and_sets_user_agent(monkeypatch):
    seen = {}
    token = "secret-token-value"

    def fake_urlopen(request, timeout):
        seen["ua"] = request.get_header("User-agent")
        seen["authorization"] = request.get_header("Authorization")
        raise urllib.error.HTTPError(
            request.full_url, 403, "Forbidden", {},
            io.BytesIO(b"error code: 1010 Authorization=secret-token-value"),
        )

    monkeypatch.setattr(reconcile_module.urllib.request, "urlopen", fake_urlopen)
    token_file = Path("/tmp/c033-auth-token-test")
    # rpc_call reads only the file reference; the token is never included in diagnostics.
    monkeypatch.setattr(reconcile_module.Path, "read_text", lambda *a, **k: token)
    with pytest.raises(RPCRequestError) as caught:
        rpc_call(ALCHEMY_URL, "eth_blockNumber", [], endpoint_label="alchemy",
                 bearer_file=str(token_file))
    err = caught.value
    assert seen["ua"] == "rh-probe/1.0"
    assert seen["authorization"] == "Bearer " + token
    assert err.http_status == 403 and err.endpoint == "alchemy"
    assert "error code: 1010" in err.response_prefix
    assert token not in json.dumps(err.evidence())


def test_rpc_call_retries_429_twice_then_succeeds_with_bounded_backoff(monkeypatch):
    attempts, delays, headers = [], [], []

    def fake_urlopen(request, timeout):
        headers.append(request.get_header("User-agent"))
        attempts.append(1)
        if len(attempts) <= 2:
            raise urllib.error.HTTPError(request.full_url, 429, "Too Many Requests", {},
                                         io.BytesIO(b"limited"))
        return io.BytesIO(b'{"jsonrpc":"2.0","id":1,"result":"0x42"}')

    monkeypatch.setattr(reconcile_module.urllib.request, "urlopen", fake_urlopen)
    result = rpc_call(RH_URL, "eth_blockNumber", [], endpoint_label="rh_official",
                      sleep=delays.append)
    assert result == "0x42"
    assert len(attempts) == 3 and delays == [0.5, 1.0]
    assert headers == ["rh-probe/1.0"] * 3


def test_rpc_call_fails_closed_after_three_429_responses(monkeypatch):
    attempts, delays = [], []

    def fake_urlopen(request, timeout):
        attempts.append(1)
        raise urllib.error.HTTPError(request.full_url, 429, "Too Many Requests", {},
                                     io.BytesIO(b"limited"))

    monkeypatch.setattr(reconcile_module.urllib.request, "urlopen", fake_urlopen)
    with pytest.raises(RPCRequestError) as caught:
        rpc_call(RH_URL, "eth_blockNumber", [], endpoint_label="rh_official",
                 sleep=delays.append)
    assert len(attempts) == 3 and delays == [0.5, 1.0]
    assert caught.value.http_status == 429


def test_cli_emits_endpoint_status_and_redacted_response_on_stdout(monkeypatch, capsys):
    token = "must-not-appear"
    monkeypatch.setenv("RH_OFFICIAL_RPC_URL", RH_URL)
    monkeypatch.setenv("ALCHEMY_RPC_URL", ALCHEMY_URL)
    monkeypatch.setattr(Path, "read_text", lambda *a, **k: token)
    monkeypatch.setattr(reconcile_module, "reconcile", lambda **kwargs: (_ for _ in ()).throw(
        RPCRequestError("rh_official", "eth_blockNumber", http_status=403,
                        response_prefix="error code: 1010 [REDACTED]", error_type="HTTPError")))
    rc = reconcile_module.main([
        "--run-id", RUN, "--nonce", str(NONCE), "--tx-hash", TX, "--sender", EOA,
        "--send-start-utc", SENT.isoformat(), "--recording", "recording.jsonl",
        "--journal", "journal.jsonl", "--alchemy-auth-file", "/auth/path",
    ])
    output = capsys.readouterr().out
    evidence = json.loads(output)
    assert rc == 2 and evidence["endpoint"] == "rh_official"
    assert evidence["http_status"] == 403 and "error code: 1010" in evidence["response_prefix"]
    assert token not in output


def _run(path, call=None, *, now=NOW, recording=None):
    journal = path / "journal.jsonl"
    _seed_journal(journal)
    rec = recording or path / "recording.jsonl"
    if not rec.exists():
        _write_gzip_or_plain(rec, [
            {"recv_wall_ns": _epoch_ns(SENT) + offset * 1_000_000_000,
             "tx_hash": "0x" + "cd" * 32, "from": "0x" + "11" * 20}
            for offset in range(-5, 21)
        ])
    rpc, calls = call or _fake_call()
    out = reconcile(run_id=RUN, nonce=NONCE, tx_hash=TX, sender=EOA,
                    send_start_utc=SENT.isoformat(), recording_paths=[rec],
                    rh_url=RH_URL, alchemy_url=ALCHEMY_URL, alchemy_auth_file="/auth/path",
                    journal_path=journal, call=rpc, now=lambda: now)
    return out, calls, journal


def _write_gzip_or_plain(path, rows):
    text = "".join(json.dumps(row) + "\n" for row in rows)
    if path.name.endswith(".gz"):
        with gzip.open(path, "wt", encoding="utf-8") as out:
            out.write(text)
    else:
        path.write_text(text)


def test_reconcile_uses_only_read_methods_and_appends_zero_spend_with_complete_proof(tmp_path):
    out, calls, journal_path = _run(tmp_path)
    assert out["status"] == "RECONCILED_NOT_ONCHAIN" and out["spend_usd"] == "0"
    assert {row[1] for row in calls} == READ_METHODS
    assert len(calls) == 10 and {row[0] for row in calls} == {RH_URL, ALCHEMY_URL}
    row = json.loads(journal_path.read_text().splitlines()[-1])
    assert row["status"] == "RECONCILED_NOT_ONCHAIN"
    assert row["spend_usd"] == "0" and row["tx_hash"] == TX
    assert row["reconciliation_evidence"]["recording"]["tx_hash_or_sender_hit_count"] == 0
    assert set(row["reconciliation_evidence"]["endpoints"]) == {"rh_official", "alchemy"}


@pytest.mark.parametrize("rh_url,alchemy_url", [
    ("https://wrong.example", ALCHEMY_URL),
    ("http://rpc.mainnet.chain.robinhood.com", ALCHEMY_URL),
    (RH_URL, "https://wrong.example/v2"),
    (RH_URL, "https://rpc.mainnet.chain.robinhood.com/v2"),
])
def test_unapproved_or_same_host_endpoints_reject_before_rpc(tmp_path, rh_url, alchemy_url):
    journal = tmp_path / "journal.jsonl"
    _seed_journal(journal)
    recording = tmp_path / "recording.jsonl"
    recording.write_text("")
    call, calls = _fake_call()
    before = journal.read_bytes()
    with pytest.raises(ValueError, match="endpoint"):
        reconcile(run_id=RUN, nonce=NONCE, tx_hash=TX, sender=EOA,
                  send_start_utc=SENT.isoformat(), recording_paths=[recording],
                  rh_url=rh_url, alchemy_url=alchemy_url, alchemy_auth_file="/auth/path",
                  journal_path=journal, call=call, now=lambda: NOW)
    assert calls == [] and journal.read_bytes() == before


@pytest.mark.parametrize("method,result", [
    ("eth_getTransactionByHash", {"hash": TX}),
    ("eth_getTransactionReceipt", {"transactionHash": TX}),
    ("eth_blockNumber", None),
    ("eth_getTransactionCount", "0x101"),
])
def test_rpc_uncertainty_or_nonce_mismatch_fails_without_journal_write(tmp_path, method, result):
    journal = tmp_path / "journal.jsonl"
    _seed_journal(journal)
    call, _ = _fake_call({(RH_URL, method, (TX,)): result,
                          (RH_URL, method, ()): result,
                          (RH_URL, method, (EOA, "pending")): result,
                          (RH_URL, method, (EOA, "latest")): result})
    before = journal.read_bytes()
    with pytest.raises((ValueError, TypeError)):
        reconcile(run_id=RUN, nonce=NONCE, tx_hash=TX, sender=EOA,
                  send_start_utc=SENT.isoformat(), recording_paths=[tmp_path / "missing-recording"],
                  rh_url=RH_URL, alchemy_url=ALCHEMY_URL, alchemy_auth_file="/auth/path",
                  journal_path=journal, call=call, now=lambda: NOW)
    assert journal.read_bytes() == before


def test_send_start_delay_and_recording_activity_fail_closed(tmp_path):
    journal = tmp_path / "journal.jsonl"
    _seed_journal(journal)
    recording = tmp_path / "recording.jsonl"
    recording.write_text(json.dumps({"recv_wall_ns": _epoch_ns(NOW), "from": EOA}) + "\n")
    before = journal.read_bytes()
    with pytest.raises(ValueError, match="below 120"):
        reconcile(run_id=RUN, nonce=NONCE, tx_hash=TX, sender=EOA,
                  send_start_utc=SENT.isoformat(), recording_paths=[recording],
                  rh_url=RH_URL, alchemy_url=ALCHEMY_URL, alchemy_auth_file="/auth/path",
                  journal_path=journal, call=_fake_call()[0], now=lambda: SENT + timedelta(seconds=119))
    with pytest.raises(ValueError, match="recording"):
        _run(tmp_path, recording=recording)
    assert journal.read_bytes() == before


def _write_gzip_recording(path, rows):
    with gzip.open(path, "wt", encoding="utf-8") as out:
        for row in rows:
            out.write(json.dumps(row) + "\n")


def test_gzipped_recorder_schema_scans_inclusive_window_and_binds_compressed_sha(tmp_path):
    rec = tmp_path / "feed-20261012T16-0000.jsonl.gz"
    start = SENT - timedelta(seconds=RECORDING_WINDOW_BEFORE_S)
    end = SENT + timedelta(seconds=RECORDING_WINDOW_AFTER_S)
    outside_before = {"recv_wall_ns": _epoch_ns(start) - 1, "tx_hash": TX, "from": EOA}
    middle = [{"recv_wall_ns": _epoch_ns(SENT) + offset * 1_000_000_000,
               "tx_hash": "0x" + "cd" * 32, "from": "0x" + "11" * 20}
              for offset in range(-4, 20)]
    inside_start = {"recv_wall_ns": _epoch_ns(start), "tx_hash": "0x" + "cd" * 32,
                    "from": "0x" + "11" * 20}
    inside_end = {"recv_wall_ns": _epoch_ns(end), "tx_hash": "0x" + "ef" * 32,
                  "from": "0x" + "22" * 20}
    outside_after = {"recv_wall_ns": _epoch_ns(end) + 1, "tx_hash": TX, "from": EOA}
    _write_gzip_recording(rec, [outside_before, inside_start, *middle, inside_end, outside_after])
    out, _, journal = _run(tmp_path, recording=rec)
    evidence = out["evidence"]["recording"]
    assert evidence["tx_hash_or_sender_hit_count"] == 0
    assert evidence["coverage_policy"]["time_field"] == "recv_wall_ns"
    assert evidence["coverage_policy"]["inclusive"] is True
    assert evidence["files"][0]["sha256"] == hashlib.sha256(rec.read_bytes()).hexdigest()
    assert evidence["merged"]["max_adjacent_gap_seconds"] <= RECORDING_MAX_GAP_S
    assert json.loads(journal.read_text().splitlines()[-1])["status"] == "RECONCILED_NOT_ONCHAIN"


@pytest.mark.parametrize("boundary", ["start", "end"])
def test_gzipped_recording_hits_at_either_exact_boundary_fail_closed(tmp_path, boundary):
    rec = tmp_path / "recording.jsonl.gz"
    stamp = (SENT - timedelta(seconds=RECORDING_WINDOW_BEFORE_S)
             if boundary == "start" else SENT + timedelta(seconds=RECORDING_WINDOW_AFTER_S))
    rows = [{"recv_wall_ns": _epoch_ns(SENT) + offset * 1_000_000_000,
             "tx_hash": "0x" + "cd" * 32, "from": "0x" + "11" * 20}
            for offset in range(-5, 21)]
    rows[0 if boundary == "start" else -1] = {"recv_wall_ns": _epoch_ns(stamp), "tx_hash": TX, "from": EOA}
    _write_gzip_recording(rec, rows)
    journal = tmp_path / "journal.jsonl"
    _seed_journal(journal)
    before = journal.read_bytes()
    call, _ = _fake_call()
    with pytest.raises(ValueError, match="recording window"):
        reconcile(run_id=RUN, nonce=NONCE, tx_hash=TX, sender=EOA,
                  send_start_utc=SENT.isoformat(), recording_paths=[rec],
                  rh_url=RH_URL, alchemy_url=ALCHEMY_URL, alchemy_auth_file="/auth/path",
                  journal_path=journal, call=call, now=lambda: NOW)
    assert journal.read_bytes() == before


def test_recorder_rows_without_recv_wall_ns_fail_closed(tmp_path):
    rec = tmp_path / "recording.jsonl.gz"
    _write_gzip_recording(rec, [{"timestamp_utc": SENT.isoformat(), "tx_hash": TX, "from": EOA}])
    journal = tmp_path / "journal.jsonl"
    _seed_journal(journal)
    before = journal.read_bytes()
    call, _ = _fake_call()
    with pytest.raises(ValueError, match="recv_wall_ns"):
        reconcile(run_id=RUN, nonce=NONCE, tx_hash=TX, sender=EOA,
                  send_start_utc=SENT.isoformat(), recording_paths=[rec],
                  rh_url=RH_URL, alchemy_url=ALCHEMY_URL, alchemy_auth_file="/auth/path",
                  journal_path=journal, call=call, now=lambda: NOW)
    assert journal.read_bytes() == before


def test_recording_segments_merge_to_cover_window_and_reject_short_or_unrelated_files(tmp_path):
    start_ns = _epoch_ns(SENT) - RECORDING_WINDOW_BEFORE_S * 1_000_000_000
    end_ns = _epoch_ns(SENT) + RECORDING_WINDOW_AFTER_S * 1_000_000_000
    full_rows = [{"recv_wall_ns": start_ns + i * 1_000_000_000,
                  "tx_hash": "0x" + "cd" * 32, "from": "0x" + "11" * 20}
                 for i in range(26)]
    left, right = tmp_path / "segment-a.jsonl", tmp_path / "segment-b.jsonl.gz"
    _write_gzip_or_plain(left, full_rows[:14])
    _write_gzip_or_plain(right, full_rows[13:])
    evidence = _recording_evidence([left, right], start=SENT - timedelta(seconds=5),
                                   end=SENT + timedelta(seconds=20), tx_hash=TX, sender=EOA)
    assert len(evidence["files"]) == 2
    assert evidence["merged"]["first_recv_wall_ns"] == start_ns
    assert evidence["merged"]["last_recv_wall_ns"] == end_ns
    assert evidence["merged"]["max_adjacent_gap_seconds"] == 1.0
    with pytest.raises(ValueError, match="do not cover"):
        _recording_evidence([left], start=SENT - timedelta(seconds=5),
                            end=SENT + timedelta(seconds=20), tx_hash=TX, sender=EOA)
    unrelated = tmp_path / "unrelated.jsonl"
    _write_gzip_or_plain(unrelated, [{"recv_wall_ns": _epoch_ns(SENT) + 100_000_000_000,
                                      "tx_hash": "0x" + "cd" * 32,
                                      "from": "0x" + "11" * 20}])
    with pytest.raises(ValueError, match="unrelated"):
        _recording_evidence([unrelated], start=SENT - timedelta(seconds=5),
                            end=SENT + timedelta(seconds=20), tx_hash=TX, sender=EOA)


def test_recording_window_rejects_gap_over_limit_and_truncated_gzip(tmp_path):
    gap_path = tmp_path / "gap.jsonl"
    start_ns = _epoch_ns(SENT) - 5_000_000_000
    _write_gzip_or_plain(gap_path, [
        {"recv_wall_ns": start_ns, "tx_hash": "other", "from": "other"},
        {"recv_wall_ns": start_ns + 3_000_000_000, "tx_hash": "other", "from": "other"},
        {"recv_wall_ns": _epoch_ns(SENT) + 20_000_000_000, "tx_hash": "other", "from": "other"},
    ])
    with pytest.raises(ValueError, match="gap above limit"):
        _recording_evidence([gap_path], start=SENT - timedelta(seconds=5),
                            end=SENT + timedelta(seconds=20), tx_hash=TX, sender=EOA)
    truncated = tmp_path / "truncated.jsonl.gz"
    full = tmp_path / "full.jsonl.gz"
    _write_gzip_or_plain(full, [{"recv_wall_ns": start_ns + i * 1_000_000_000,
                                 "tx_hash": "other", "from": "other"}
                                for i in range(26)])
    truncated.write_bytes(full.read_bytes()[:-8])
    with pytest.raises(ValueError, match="truncated|sealed"):
        _recording_evidence([truncated], start=SENT - timedelta(seconds=5),
                            end=SENT + timedelta(seconds=20), tx_hash=TX, sender=EOA)


def test_c031_golden_recording_proves_selected_window_coverage():
    golden = Path(__file__).parent / "fixtures/c033/feed-20261012T16-0000.jsonl.gz"
    sent = datetime(2026, 10, 12, 16, 16, 46, tzinfo=timezone.utc)
    assert hashlib.sha256(golden.read_bytes()).hexdigest() == (
        "4badf470bd8bf02f02651802faf54705b4cbad0593675ee84a9d5fb5febc75cc")
    proof = _recording_evidence([golden], start=sent - timedelta(seconds=5),
                                end=sent + timedelta(seconds=20), tx_hash=TX, sender=EOA)
    assert proof["files"][0]["row_count"] == 2598
    assert proof["merged"]["first_recv_wall_ns"] <= _epoch_ns(sent - timedelta(seconds=5))
    assert proof["merged"]["last_recv_wall_ns"] >= _epoch_ns(sent + timedelta(seconds=20))
    assert proof["merged"]["max_adjacent_gap_seconds"] <= RECORDING_MAX_GAP_S


def test_recording_cli_accepts_repeated_segments():
    from scripts.liq_wsnet.reconcile_not_onchain import main
    import inspect
    # argparse configuration is exercised indirectly by checking the documented repeatable option.
    source = inspect.getsource(main)
    assert 'action="append"' in source and '"--recording"' in source


def _journal_status_literals(source_path):
    tree = ast.parse(source_path.read_text())
    found = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
            continue
        if node.func.attr != "append":
            continue
        receiver = node.func.value
        is_journal = ((isinstance(receiver, ast.Attribute) and receiver.attr == "journal")
                      or (isinstance(receiver, ast.Name) and receiver.id == "journal"))
        if not is_journal:
            continue
        status = next((kw.value for kw in node.keywords if kw.arg == "status"), None)
        if isinstance(status, ast.Constant) and isinstance(status.value, str):
            found.append(status.value)
    return found


def test_runner_and_controller_r028_status_literals_are_allowed_and_r011_stays_separate():
    root = Path(__file__).parents[1]
    allowed = AppendOnlyJournal.ALLOWED
    runner_path = root / "scripts/liq_wsnet/r028_trigger_runner.py"
    controller_path = root / "ops/c2/liq/c020_controller.py"
    runner_statuses = _journal_status_literals(runner_path)
    controller_statuses = _journal_status_literals(controller_path)
    assert "PRE_ARM_DRAIN" in runner_statuses
    assert runner_statuses and set(runner_statuses) <= allowed
    assert set(controller_statuses) <= allowed

    r011 = (root / "scripts/liq_wsnet/r011_send_prepare.py").read_text()
    r011_tree = ast.parse(r011)
    r011_statuses = set(_journal_status_literals(root / "scripts/liq_wsnet/r011_send_prepare.py"))
    assert {"INVALID", "LOSS_ACK", "ROUND_INVALID_SETTLED"} <= r011_statuses
    assert not {"INVALID", "LOSS_ACK", "ROUND_INVALID_SETTLED"} & allowed
    assert "SafetyJournal(" in r011 and "AppendOnlyJournal" not in r011
    assert any(isinstance(node, ast.ClassDef) and node.name == "SafetyJournal"
               for node in ast.walk(r011_tree))


def _valid_evidence():
    sha = hashlib.sha256(b"recording").hexdigest()
    proof = {"transaction": None, "receipt": None, "query_utc": NOW.isoformat(),
             "block_number": 4660, "pending_nonce": NONCE, "latest_nonce": NONCE}
    return {"status": "PASS", "send_start_utc": SENT.isoformat(),
            "send_start_age_seconds": 130,
            "endpoints": {"rh_official": copy.deepcopy(proof), "alchemy": copy.deepcopy(proof)},
            "recording": {"files": [{"path": "/recording", "sha256": sha, "row_count": 1}],
                          "merged": {"first_recv_wall_ns": 1, "last_recv_wall_ns": 2,
                                     "max_adjacent_gap_seconds": 1},
                          "coverage_policy": {"start": SENT.isoformat(), "end": NOW.isoformat(),
                                              "time_field": "recv_wall_ns"},
                          "tx_hash_or_sender_hit_count": 0}}


@pytest.mark.parametrize("mutate", [
    lambda e: e["endpoints"]["rh_official"].pop("transaction"),
    lambda e: e["endpoints"]["alchemy"].pop("receipt"),
    lambda e: e["endpoints"]["rh_official"].pop("query_utc"),
    lambda e: e["endpoints"]["alchemy"].pop("block_number"),
    lambda e: e["endpoints"]["rh_official"].pop("pending_nonce"),
    lambda e: e["endpoints"]["alchemy"].pop("latest_nonce"),
    lambda e: e["recording"].pop("files"),
    lambda e: e["recording"]["files"][0].pop("sha256"),
    lambda e: e["recording"].pop("coverage_policy"),
    lambda e: e["recording"].update(tx_hash_or_sender_hit_count=1),
])
def test_journal_helper_rejects_each_missing_or_bad_evidence_field(tmp_path, mutate):
    path = tmp_path / "journal.jsonl"
    _seed_journal(path)
    journal = AppendOnlyJournal(path, RUN, reconcile_key=(RUN, NONCE))
    evidence = _valid_evidence()
    mutate(evidence)
    before = path.read_bytes()
    with pytest.raises(GateError):
        journal.append_reconciled_not_onchain(nonce=NONCE, tx_hash=TX, evidence=evidence)
    journal.close()
    assert path.read_bytes() == before


def test_repeated_terminal_write_is_rejected_and_existing_behavior_is_preserved(tmp_path):
    out, _, path = _run(tmp_path)
    with pytest.raises(GateError, match="not an unresolved nonce"):
        AppendOnlyJournal(path, RUN, reconcile_key=(RUN, NONCE))
    next_journal = AppendOnlyJournal(path, "c020-next-run")
    next_journal.append("RUN_PREFLIGHT", nonce=NONCE)
    next_journal.close()
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    assert [row["status"] for row in rows[-2:]] == ["RECONCILED_NOT_ONCHAIN", "RUN_PREFLIGHT"]


def test_readers_release_nonce_without_counting_spend(tmp_path):
    path = tmp_path / "journal.jsonl"
    _seed_journal(path)
    journal = AppendOnlyJournal(path, RUN, reconcile_key=(RUN, NONCE))
    journal.append_reconciled_not_onchain(nonce=NONCE, tx_hash=TX, evidence=_valid_evidence())
    journal.close()
    summary = runner.summarize_r028_journal(path, utc_today="2026-10-12")
    assert summary["unresolved_nonce_count"] == 0
    assert summary["today_spent"] == 0 and summary["cumulative_spent"] == 0


def test_r046_budget_reducer_accepts_terminal_with_zero_spend(tmp_path):
    dated = datetime.now(timezone.utc).date().isoformat()
    run = dated.replace("-", "") + "Tc020-c033"
    row = {"task_run_id": run, "nonce": NONCE, "status": "RECONCILED_NOT_ONCHAIN",
           "tx_hash": TX, "spend_usd": "0", "timestamp_utc": NOW.isoformat(),
           "utc_date": NOW.date().isoformat(), "reconciliation_evidence": _valid_evidence()}
    carry, closure, validation = (tmp_path / "carry.jsonl", tmp_path / "closure.json",
                                  tmp_path / "empty-run.jsonl")
    carry.write_text(json.dumps(row) + "\n")
    closure.write_text(json.dumps({"derived_settlements": []}))
    validation.write_text("")
    result = r046_runpack.stage_budget_ledger(
        dated_utc=dated, carry_journal=carry, canonical_closure=closure,
        output_journal=tmp_path / "staged" / "carry.jsonl",
        output_ledger=tmp_path / "staged" / "ledger.json", validation_journal=validation)
    assert result["status"] == "PASS"
    assert result["ledger"]["cumulative_settled_usd"] == "0"
    assert result["ledger"]["today_settled_usd"] == "0"
