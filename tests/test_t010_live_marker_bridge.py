import hashlib
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from tools.chain_census import t010_live_marker_bridge as bridge


RUN = "20261009T010000Z"
RUN_DIR = f"/data/census_work/T010_runtimebinding_actual_{RUN}"
SOURCE_SHA = "a" * 64
HELPER_SHA = "b" * 64
LAUNCHER_SHA = "c" * 64
MANIFEST_SHA = "d" * 64
BRIDGE_SHA = hashlib.sha256((Path(__file__).parents[1] / "tools/chain_census/t010_live_marker_bridge.py").read_bytes()).hexdigest()


def iso(dt):
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def identity(role, pid):
    common = {"pid": pid, "start_ticks": pid * 100, "boot_id": "boot-test", "cwd": RUN_DIR,
              "exe": "/usr/bin/python3.12", "name": f"T010_{role.upper()}", "argv": ["/usr/bin/python3"]}
    return common


def fixtures(now=None, *, max_blocks=6, max_seconds=25):
    now = now or datetime.now(timezone.utc)
    accepted = iso(now - timedelta(seconds=2))
    deadline = iso(now + timedelta(minutes=4))
    owner = identity("readonly_observer", 9001)
    owner.update({"name": "T010_READONLY_OBSERVER", "run_dir": RUN_DIR})
    owner["argv"] = [
        "/usr/bin/python3", "/package/t010_tri_observer.py", "--mode", "owner-run",
        "--head-source", "nitro-ws", "--newheads-url", "ws://127.0.0.1:8548",
        "--feed-regime", "DELAYED_FEED_ONLY",
        "--rpc-url", "http://127.0.0.1:18600", "--max-blocks", str(max_blocks), "--max-seconds", str(float(max_seconds)),
        "--arm-wait-seconds", "300.0",
        "--deadline-utc", deadline, "--gate-marker-file", f"{RUN_DIR}/gate_marker.json",
        "--expected-run", RUN, "--run-dir", RUN_DIR, "--expected-source-sha", SOURCE_SHA,
        "--expected-helper-sha", HELPER_SHA,
    ]
    gate = identity("readonly_rpc_gate", 9002)
    gate["argv"] = ["/usr/bin/python3", "nodeonly_rpc_gate.py", "--listen", "127.0.0.1:18600", "--max-rps", "0"]
    health = identity("readonly_health_watch", 9003)
    health["argv"] = ["/usr/bin/python3", "nodeonly_health_watch.py", "--node-ws", "ws://127.0.0.1:8548"]
    log = identity("readonly_log_guard", 9004)
    log["argv"] = ["/usr/bin/python3", "nodeonly_log_summary.py", "--docker-container", "nitro"]
    launcher = identity("readonly_launcher", 9005)
    launcher["argv"] = ["python3", "-B", "t010_run_closure.py"]
    source = {
        "accepted": True, "accepted_source_only": True, "run": RUN, "run_dir": RUN_DIR,
        "sourceSHA": SOURCE_SHA, "helperSHA": HELPER_SHA, "launcherSHA": LAUNCHER_SHA,
        "bridgeSHA": BRIDGE_SHA,
        "manifestSHA": MANIFEST_SHA, "source_commit": "e" * 40,
        "componentSHAs": {"nodeonly_rpc_gate.py": "f" * 64}, "max_blocks": max_blocks, "max_seconds": max_seconds,
        "arm_wait_seconds": 300,
        "hard_deadline_utc": deadline, "accepted_at_utc": accepted,
        "head_source": "nitro-ws", "log_source": {"type": "docker-container", "value": "nitro"},
        "feed_regime": "DELAYED_FEED_ONLY", "feed_regime_event_utc": "2026-10-09T00:16:00Z",
        "feed_lag_ms_user_reported": 500,
        "feed_regime_evidence": "USER_REPORTED_NOT_INDEPENDENTLY_MEASURED",
        "runtime_started": False, "live_binding_accepted": False,
    }
    marker = {**{k: source[k] for k in (
        "run", "run_dir", "sourceSHA", "helperSHA", "launcherSHA", "bridgeSHA", "manifestSHA", "source_commit",
        "componentSHAs", "max_blocks", "max_seconds", "arm_wait_seconds", "hard_deadline_utc",
        "head_source", "log_source", "feed_regime", "feed_regime_event_utc",
        "feed_lag_ms_user_reported", "feed_regime_evidence")},
        "accepted": True, "accepted_source_only": True, "accepted_at_utc": iso(now),
        "owner": owner, "gate": gate, "health": health, "log": log, "launcher": launcher,
    }
    source["hard_deadline_utc"] = deadline
    return source, marker, now.timestamp()


def save_json(path, obj):
    path.write_text(json.dumps(obj, sort_keys=True), encoding="utf-8")


def test_absent_marker_times_out_without_transport(tmp_path):
    source, _, _ = fixtures()
    source_path = tmp_path / "source.json"
    save_json(source_path, source)
    calls = []
    result = bridge.wait_for_marker(tmp_path / f"LIVE_BINDING_ACCEPTANCE_{RUN}.json", source_path,
                                   RUN, 0, transmitter=lambda *_: calls.append(1))
    assert result["status"] == "POLL_TIMEOUT_NO_SEND"
    assert calls == []


@pytest.mark.parametrize("mutation,reason", [
    (lambda m: m.update(run="wrong"), "run_mismatch"),
    (lambda m: m.update(sourceSHA="0" * 64), "source_binding_mismatch:sourceSHA"),
    (lambda m: m.update(bridgeSHA="0" * 64), "source_binding_mismatch:bridgeSHA"),
    (lambda m: m.update(arm_wait_seconds=240), "source_binding_mismatch:arm_wait_seconds"),
    (lambda m: m.update(hard_deadline_utc="2026-10-09T00:00:00Z"), "source_binding_mismatch:hard_deadline_utc"),
    (lambda m: m.update(owner={}), "owner_identity_malformed"),
    (lambda m: m["owner"]["argv"].__setitem__(m["owner"]["argv"].index("--rpc-url") + 1, "https://example.invalid"), "owner_argv_mismatch:--rpc-url"),
])
def test_invalid_marker_rejected_without_transport(tmp_path, mutation, reason):
    source, marker, now = fixtures()
    mutation(marker)
    source_path = tmp_path / "source.json"
    marker_path = tmp_path / f"LIVE_BINDING_ACCEPTANCE_{RUN}.json"
    save_json(source_path, source)
    save_json(marker_path, marker)
    calls = []
    with pytest.raises(bridge.MarkerError, match=reason):
        bridge.wait_for_marker(marker_path, source_path, RUN, 1,
                               now_fn=lambda: now, sleeper=lambda _: None,
                               transmitter=lambda *_: calls.append(1))
    assert calls == []


def test_expired_and_future_live_clock_reject(tmp_path):
    source, marker, now = fixtures()
    source["accepted_at_utc"] = iso(datetime.fromtimestamp(now, timezone.utc) - timedelta(minutes=2))
    source_path = tmp_path / "source.json"
    marker_path = tmp_path / f"LIVE_BINDING_ACCEPTANCE_{RUN}.json"
    save_json(source_path, source)
    marker["accepted_at_utc"] = iso(datetime.fromtimestamp(now, timezone.utc) - timedelta(seconds=26))
    save_json(marker_path, marker)
    with pytest.raises(bridge.MarkerError, match="live_marker_expired"):
        bridge.wait_for_marker(marker_path, source_path, RUN, 1, now_fn=lambda: now, sleeper=lambda _: None)
    marker["accepted_at_utc"] = iso(datetime.fromtimestamp(now, timezone.utc) + timedelta(seconds=4))
    save_json(marker_path, marker)
    with pytest.raises(bridge.MarkerError, match="live_marker_clock_in_future"):
        bridge.wait_for_marker(marker_path, source_path, RUN, 1, now_fn=lambda: now, sleeper=lambda _: None)


def test_longer_window_budget_is_bound_and_not_aged_by_fixed_25_seconds(tmp_path):
    source, marker, now = fixtures(max_blocks=1200, max_seconds=120)
    source["accepted_at_utc"] = iso(datetime.fromtimestamp(now, timezone.utc) - timedelta(seconds=90))
    marker["accepted_at_utc"] = iso(datetime.fromtimestamp(now, timezone.utc) - timedelta(seconds=80))
    source_path = tmp_path / "source.json"
    marker_path = tmp_path / f"LIVE_BINDING_ACCEPTANCE_{RUN}.json"
    save_json(source_path, source)
    save_json(marker_path, marker)
    calls = []
    result = bridge.wait_for_marker(marker_path, source_path, RUN, 1, now_fn=lambda: now,
                                   sleeper=lambda _: None,
                                   transmitter=lambda payload, digest: calls.append(digest) or {
                                       "ssh_exit": 0, "remote": {"ok": True, "marker_sha256": digest}})
    assert result["status"] == "SENT_ONCE"
    assert len(calls) == 1


def test_longer_window_old_live_marker_and_parameter_drift_reject_without_send(tmp_path):
    source, marker, now = fixtures(max_blocks=1200, max_seconds=120)
    source["accepted_at_utc"] = iso(datetime.fromtimestamp(now, timezone.utc) - timedelta(seconds=130))
    marker_path = tmp_path / f"LIVE_BINDING_ACCEPTANCE_{RUN}.json"
    source_path = tmp_path / "source.json"
    save_json(source_path, source)
    calls = []
    marker["accepted_at_utc"] = iso(datetime.fromtimestamp(now, timezone.utc) - timedelta(seconds=121))
    save_json(marker_path, marker)
    with pytest.raises(bridge.MarkerError, match="live_marker_expired"):
        bridge.wait_for_marker(marker_path, source_path, RUN, 1, now_fn=lambda: now,
                               sleeper=lambda _: None, transmitter=lambda *_: calls.append(1))
    marker["accepted_at_utc"] = iso(datetime.fromtimestamp(now, timezone.utc))
    marker["max_seconds"] = 90
    save_json(marker_path, marker)
    with pytest.raises(bridge.MarkerError, match="source_binding_mismatch:max_seconds"):
        bridge.wait_for_marker(marker_path, source_path, RUN, 1, now_fn=lambda: now,
                               sleeper=lambda _: None, transmitter=lambda *_: calls.append(1))
    assert calls == []


@pytest.mark.parametrize("max_blocks,max_seconds,reason", [
    (1201, 120, "capture_blocks_out_of_range"),
    (6, 120.1, "capture_seconds_out_of_range"),
    (True, 25, "capture_blocks_out_of_range"),
])
def test_capture_budget_above_hard_cap_rejects_without_send(tmp_path, max_blocks, max_seconds, reason):
    source, marker, now = fixtures(max_blocks=max_blocks, max_seconds=max_seconds)
    source_path = tmp_path / "source.json"
    marker_path = tmp_path / f"LIVE_BINDING_ACCEPTANCE_{RUN}.json"
    save_json(source_path, source)
    save_json(marker_path, marker)
    calls = []
    with pytest.raises(bridge.MarkerError, match=reason):
        bridge.wait_for_marker(marker_path, source_path, RUN, 1, now_fn=lambda: now,
                               sleeper=lambda _: None, transmitter=lambda *_: calls.append(1))
    assert calls == []


def test_invalid_json_and_nonregular_marker_reject_without_send(tmp_path):
    source, _, now = fixtures()
    source_path = tmp_path / "source.json"
    marker_path = tmp_path / f"LIVE_BINDING_ACCEPTANCE_{RUN}.json"
    save_json(source_path, source)
    marker_path.write_text("{not-json", encoding="utf-8")
    with pytest.raises(bridge.MarkerError, match="live_marker_invalid_json"):
        bridge.wait_for_marker(marker_path, source_path, RUN, 1, now_fn=lambda: now, sleeper=lambda _: None)
    marker_path.unlink()
    marker_path.mkdir()
    with pytest.raises(bridge.MarkerError, match="marker_not_regular_file"):
        bridge.wait_for_marker(marker_path, source_path, RUN, 1, now_fn=lambda: now, sleeper=lambda _: None)


def test_file_mutation_during_stability_check_rejects(tmp_path):
    source, marker, now = fixtures()
    source_path = tmp_path / "source.json"
    marker_path = tmp_path / f"LIVE_BINDING_ACCEPTANCE_{RUN}.json"
    save_json(source_path, source)
    save_json(marker_path, marker)
    calls = []
    changed = False
    sleeps = 0

    def mutate(_):
        nonlocal changed, sleeps
        sleeps += 1
        if sleeps == 2 and not changed:
            changed = True
            marker_path.write_text(marker_path.read_text() + " ", encoding="utf-8")

    with pytest.raises(bridge.MarkerError, match="marker_changed_during_stability_check|marker_size_changed_during_read"):
        bridge.wait_for_marker(marker_path, source_path, RUN, 1, now_fn=lambda: now,
                               sleeper=mutate, transmitter=lambda *_: calls.append(1))
    assert calls == []


def test_valid_marker_is_transferred_once_and_receipt_binds_exact_bytes(tmp_path):
    source, marker, now = fixtures()
    source_path = tmp_path / "source.json"
    marker_path = tmp_path / f"LIVE_BINDING_ACCEPTANCE_{RUN}.json"
    save_json(source_path, source)
    payload = json.dumps(marker, sort_keys=True).encode()
    marker_path.write_bytes(payload)
    sends = []

    def stub_transport(received, digest):
        sends.append((received, digest))
        return {"ssh_exit": 0, "remote": {"ok": True, "marker_sha256": digest, "sent_wall": now}}

    result = bridge.wait_for_marker(marker_path, source_path, RUN, 1, now_fn=lambda: now,
                                    sleeper=lambda _: None, transmitter=stub_transport)
    assert result["status"] == "SENT_ONCE"
    assert len(sends) == 1
    assert sends[0][0] == payload
    assert sends[0][1] == hashlib.sha256(payload).hexdigest()
    assert result["marker_sha256"] == sends[0][1]
    assert result["send_started_utc"].endswith("Z")
    assert result["send_completed_utc"].endswith("Z")


def test_remote_preflight_rejection_is_recorded_without_retry(tmp_path):
    source, marker, now = fixtures()
    source_path = tmp_path / "source.json"
    marker_path = tmp_path / f"LIVE_BINDING_ACCEPTANCE_{RUN}.json"
    save_json(source_path, source)
    save_json(marker_path, marker)
    calls = []

    def reject_once(payload, digest):
        calls.append((payload, digest))
        return {"ssh_exit": 3, "remote": {"ok": False, "reason": "health_stale"}}

    result = bridge.wait_for_marker(marker_path, source_path, RUN, 1, now_fn=lambda: now,
                                    sleeper=lambda _: None, transmitter=reject_once)
    assert result["status"] == "SEND_REJECTED_NO_MARKER"
    assert result["send_result"]["ssh_exit"] == 3
    assert len(calls) == 1


def test_transport_timeout_is_unknown_and_never_retried(tmp_path):
    source, marker, now = fixtures()
    source_path = tmp_path / "source.json"
    marker_path = tmp_path / f"LIVE_BINDING_ACCEPTANCE_{RUN}.json"
    save_json(source_path, source)
    save_json(marker_path, marker)
    calls = []

    def timeout_once(_payload, _digest):
        calls.append(1)
        raise bridge.MarkerError("ssh_timeout_delivery_unknown_no_retry")

    result = bridge.wait_for_marker(marker_path, source_path, RUN, 1, now_fn=lambda: now,
                                    sleeper=lambda _: None, transmitter=timeout_once)
    assert result["status"] == "DELIVERY_UNKNOWN_NO_RETRY"
    assert result["ssh_exit"] is None
    assert len(calls) == 1


def test_source_marker_for_another_run_fails_before_poll(tmp_path):
    source, _, _ = fixtures()
    source["run"] = "20261009T020000Z"
    source_path = tmp_path / "source.json"
    save_json(source_path, source)
    with pytest.raises(bridge.MarkerError, match="source_acceptance_not_for_expected_run"):
        bridge.wait_for_marker(tmp_path / "missing.json", source_path, RUN, 1)


def test_remote_guard_keeps_exact_pid_health_p4_disk_and_noclobber_checks():
    code = bridge.REMOTE_VALIDATE_AND_CREATE
    for token in (
        "ARMED_WAITING_PARENT_BINDING", "start_ticks", "boot_id", "p4_present",
        "health_stale", "disk_limit", "os.O_EXCL", "marker_destination_exists",
    ):
        assert token in code


def test_bridge_rejects_feed_regime_drift():
    source, marker, now = fixtures()
    marker["feed_lag_ms_user_reported"] = 501
    with pytest.raises(bridge.MarkerError, match="source_binding_mismatch:feed_lag_ms_user_reported"):
        bridge.validate_marker(marker, source, RUN, now)
