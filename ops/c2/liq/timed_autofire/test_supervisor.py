import hashlib
import json
import sys
import time
from pathlib import Path

import supervisor as s
import watcher


def fixture(tmp_path):
    stamp = watcher.iso_now()
    ledger = tmp_path / "budget.json"
    ledger.write_text(json.dumps({"coverage_complete": True, "through_utc": stamp,
                                  "today_settled_usd": "0", "cumulative_settled_usd": "0"}))
    journal, runner = tmp_path / "journal.jsonl", tmp_path / "runner.py"
    journal.write_text(""); runner.write_text("# approved fixture\n")
    ws = tmp_path / "watcher-state.json"
    state = {"attempts": [], "plans": {}, "cursor": 4, "stopped": False}
    watcher.atomic_json(ws, state)
    wc = tmp_path / "watcher.json"
    wc.write_text(json.dumps({"budget_ledger": str(ledger), "common_journal": str(journal)}))
    stop = tmp_path / "LIVE_STOP"
    helper = tmp_path / "fake.py"
    helper.write_text("import json,pathlib,sys,time\np=pathlib.Path(sys.argv[1]); w=pathlib.Path(sys.argv[2]); n=p.read_text() if p.exists() else '0'; n=str(int(n)+1); p.write_text(n); w.write_text(json.dumps({'attempts': [], 'plans': {}, 'cursor': 4, 'stopped': False, 'round_exit': {'kind':'NORMAL_DEADLINE'}})); time.sleep(.05)\nif n == '2': pathlib.Path(sys.argv[3]).touch()\n")
    return {"supervisor_state": str(tmp_path / "supervisor-state.json"),
            "supervisor_lock": str(tmp_path / "supervisor.lock"), "supervisor_pid": str(tmp_path / "supervisor.pid"),
            "event_log": str(tmp_path / "events.jsonl"), "watcher_state": str(ws), "watcher_config": str(wc),
            "journal_path": str(journal), "runner_path": str(runner), "runner_sha256": hashlib.sha256(runner.read_bytes()).hexdigest(),
            "watcher_argv": [sys.executable, str(helper), str(tmp_path / "count"), str(ws), str(stop)],
            "stop_paths": [str(stop)], "hard_cutoff_epoch": time.time() + 30,
            "min_renewal_spacing_s": 5, "poll_seconds": .01}, stop


def test_owned_normal_deadline_renews_second_pid_then_stop_blocks_third(tmp_path, monkeypatch):
    cfg, stop = fixture(tmp_path)
    assert s.run(cfg, sleep=lambda _: None) == 3
    state = json.loads(Path(cfg["supervisor_state"]).read_text())
    assert len(state["rounds"]) == 2
    assert state["rounds"][0]["pid"] != state["rounds"][1]["pid"]
    assert state["rounds"][0]["status"] == "NORMAL_DEADLINE"
    assert state["rounds"][1]["status"] == "STOPPED"
    assert state["day_attempts"] and sum(state["day_attempts"].values()) == 2
    assert stop.exists() and state["stopped"]


def test_stop_before_launch_persists_terminal_without_spawn(tmp_path):
    cfg, stop = fixture(tmp_path); stop.touch()
    assert s.run(cfg) == 3
    state = json.loads(Path(cfg["supervisor_state"]).read_text())
    assert state["stopped"] and state["rounds"] == []


def test_runner_sha_and_journal_validation_fail_closed(tmp_path):
    cfg, _ = fixture(tmp_path)
    Path(cfg["runner_path"]).write_text("changed")
    assert "SHA" in s.validate(cfg, {"attempts": [], "stopped": False})
    Path(cfg["runner_path"]).write_text("# approved fixture\n")
    Path(cfg["journal_path"]).write_text("{broken\n")
    assert "journal" in s.validate(cfg, {"attempts": [], "stopped": False})


def test_persistent_stopped_state_and_daily_attempts_carry(tmp_path):
    cfg, _ = fixture(tmp_path)
    st = {"attempts": [{"date": watcher.date_key(time.time())} for _ in range(20)], "stopped": False}
    assert "daily attempt cap" in s.validate(cfg, st)
    st["stopped"] = True
    assert "stopped" in s.validate(cfg, st)
