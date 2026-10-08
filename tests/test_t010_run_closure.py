from __future__ import annotations

import importlib.util
import json
import signal
from pathlib import Path

import pytest


MODULE_PATH = Path(__file__).parents[1] / "tools/chain_census/t010_run_closure.py"
SPEC = importlib.util.spec_from_file_location("t010_run_closure", MODULE_PATH)
closure = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(closure)


def test_expired_parent_source_marker_is_rejected(tmp_path):
    marker = tmp_path / "source.json"
    marker.write_text(json.dumps({
        "accepted": True,
        "sourceSHA": closure.SOURCE_SHA,
        "helperSHA": closure.HELPER_SHA,
        "launcherSHA": closure.sha256_file(MODULE_PATH),
        "componentSHAs": closure.component_hashes(),
        "accepted_at_utc": "2026-10-08T00:00:00Z",
        "hard_deadline_utc": "2026-10-08T00:00:25Z",
    }))
    with pytest.raises(closure.ClosureError, match="SOURCE_ACCEPTANCE_DEADLINE_EXPIRED"):
        closure.validate_source_acceptance(marker)


def test_old_listener_preflight_stops_before_any_child_start():
    with pytest.raises(closure.ClosureError, match="OLD_OR_FOREIGN_GATE_LISTENER_OCCUPIES_18600"):
        closure.validate_preflight(p4_present=False, port_free=False,
                                   resources={"root": {"ok": True}, "data": {"ok": True}})


def test_owner_exit_stops_exact_remaining_children_only():
    owner = {"pid": 1001, "start_ticks": 42, "boot_id": "boot-a",
             "argv": ["python", "t010_tri_observer.py", "--mode", "owner-run"],
             "exe": "/usr/bin/python", "cwd": "/data/census_work/T010_runtimebinding_actual_r1"}
    gate = {"pid": 1002, "start_ticks": 43, "boot_id": "boot-a",
            "argv": ["python", "nodeonly_rpc_gate.py"], "exe": "/usr/bin/python",
            "cwd": "/data/census_work/T010_runtimebinding_actual_r1"}
    identities = {"owner": owner, "gate": gate}
    actual = {1002: dict(gate)}
    def read_identity(pid):
        if pid == 1001:
            raise FileNotFoundError(pid)
        return actual[pid]
    sent = []

    result = closure.stop_exact_children(identities, identity_reader=read_identity,
                                         signal_sender=lambda pid, sig: sent.append((pid, sig)))

    assert result == {"owner": "ALREADY_EXITED", "gate": "SIGTERM_SENT_EXACT_IDENTITY"}
    assert sent == [(1002, signal.SIGTERM)]


def test_command_contract_uses_t010_role_and_only_local_services(tmp_path):
    run_dir = Path("/data/census_work/T010_runtimebinding_actual_20261009T010000Z")
    commands = closure.build_commands(run_id="20261009T010000Z", run_dir=run_dir,
                                      deadline_utc="2026-10-09T01:00:00Z",
                                      authorized_reader_file=Path("/data/census_work/reader.sock"),
                                      arm_wait_seconds=120)
    joined = " ".join(commands["owner"])
    assert "T009_nodeactivate_owner" not in joined
    assert "--mode owner-run" in joined
    assert "http://127.0.0.1:18600" in joined
    assert "ws://127.0.0.1:8548" in joined
    assert "--max-blocks 6" in joined and "--max-seconds 25" in joined
    assert "collector_pid" not in joined and "COLLECTOR_RUNNING" not in joined
