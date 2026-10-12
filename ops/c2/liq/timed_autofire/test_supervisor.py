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
    stop = tmp_path / "PROBE_STOP"
    helper = tmp_path / "fake.py"
    helper.write_text("import json,pathlib,sys,time,os\np=pathlib.Path(sys.argv[1]); w=pathlib.Path(sys.argv[2]); n=p.read_text() if p.exists() else '0'; n=str(int(n)+1); p.write_text(n); q=w.with_suffix('.tmp'); q.write_text(json.dumps({'attempts': [], 'plans': {}, 'cursor': 4, 'stopped': False, 'round_exit': {'kind':'NORMAL_DEADLINE'}})); os.replace(q,w); time.sleep(.05)\nif n == '2': pathlib.Path(sys.argv[3]).touch()\n")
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
    watcher.atomic_json(Path(cfg["watcher_state"]), st)
    # Supervisor bookkeeping is deliberately distinct from the financial watcher state.
    Path(cfg["supervisor_state"]).write_text(json.dumps({"stopped": False, "attempts": []}))
    assert "daily attempt cap" in s.validate(cfg, json.loads(Path(cfg["supervisor_state"]).read_text()))
    st["attempts"] = []
    st["stopped"] = True
    watcher.atomic_json(Path(cfg["watcher_state"]), st)
    assert "stopped" in s.validate(cfg, st)


def test_engine_live_stop_is_not_part_of_c006_stop_gate(tmp_path):
    cfg, _ = fixture(tmp_path)
    (tmp_path / "LIVE_STOP").touch()
    assert s.validate(cfg, {"attempts": [], "stopped": False}) is None


def test_jobs_two_captured_normal_exits_and_probe_stop_blocks_third(tmp_path):
    cfg, stop = fixture(tmp_path)
    worker_state, count, worker = tmp_path / "job.json", tmp_path / "job-count", tmp_path / "job.py"
    worker.write_text("import pathlib,json,sys,time,os\nc=pathlib.Path(sys.argv[1]); p=pathlib.Path(sys.argv[2]); n=int(c.read_text())+1 if c.exists() else 1; c.write_text(str(n)); t=p.with_suffix('.tmp'); t.write_text(json.dumps({'offset':77,'source_ino':99,'round_exit':{'kind':'NORMAL_DEADLINE'}})); os.replace(t,p); time.sleep(.04)\nif n==2: pathlib.Path(sys.argv[3]).touch()\n")
    cfg.update(financial_validation=False, jobs=[{"name":"mirror","argv":[sys.executable,str(worker),str(count),str(worker_state),str(stop)],
              "state_path":str(worker_state),"stop_mode":"local","stop_paths":[str(stop)],"first_round_seconds":10,"round_seconds":2700}])
    assert s.run(cfg, sleep=lambda _: None) == 3
    st=json.loads(Path(cfg["supervisor_state"]).read_text())["jobs"]["mirror"]["rounds"]
    assert len(st)==2 and st[0]["pid"] != st[1]["pid"]
    assert [r["status"] for r in st] == ["NORMAL_DEADLINE","STOPPED"]
    assert json.loads(worker_state.read_text())["offset"] == 77


def test_supervisor_restart_with_reserved_running_job_is_unknown_and_no_spawn(tmp_path):
    cfg, _ = fixture(tmp_path)
    cfg["jobs"]=[{"name":"bridge","argv":["/no/launch"],"state_path":"unused"}]
    Path(cfg["supervisor_state"]).write_text(json.dumps({"stopped":False,"jobs":{"bridge":{"rounds":[{"status":"RUNNING","pid":123}]}}}))
    assert s.run(cfg) == 3
    st=json.loads(Path(cfg["supervisor_state"]).read_text())
    assert st["stopped"] and "UNKNOWN" in st["stop_reason"]


def test_ssh_probe_stop_error_is_unknown_not_clear(monkeypatch):
    import subprocess
    cfg={"ssh_bin":"ssh","ssh_key_path":"/key/ref","ssh_destination":"ubuntu@18.188.1.151","remote_probe_stop_path":"/home/ubuntu/rh/secrets/PROBE_STOP"}
    monkeypatch.setattr(subprocess,"run",lambda *a,**k: subprocess.CompletedProcess(a,255,b"",b""))
    assert s.remote_probe_stop(cfg) == (None,"remote STOP check UNKNOWN")


def test_mac_helpers_round_metadata_preserves_offsets_and_started_at(tmp_path, monkeypatch):
    import mirror_daemon as mirror
    import mac_event_bridge as bridge
    import subprocess
    source=tmp_path/"source.jsonl"; source.write_bytes(b"1234567")
    for module, name in ((mirror,"mirror"),(bridge,"bridge")):
        state=tmp_path/f"{name}.json"; state.write_text(json.dumps({"offset":7,"started_at":1,"source_ino":source.stat().st_ino,"remote_ino":9,"kept":"C109","terminal_failure":"old SSH UNKNOWN","last_error":"old SSH UNKNOWN"}))
        base={"state_file":str(state),"guard_lock":str(tmp_path/f"{name}.lock"),"pid_file":str(tmp_path/f"{name}.pid"),"deadline_epoch":time.time()+20,"poll_seconds":1}
        if name=="mirror":
            base.update(source=str(source),source_prefix=str(tmp_path),ssh_bin="ssh",ssh_args=[],destination="ubuntu@18.188.1.151",remote_path="/data/mirror")
        else:
            (tmp_path/"events").write_text("prior-event\n"); (tmp_path/"results").write_text("prior-result\n")
            base.update(ssh_bin="ssh",ssh_args=[],destination="ubuntu@18.188.1.151",remote_events="/data/events",local_event_log=str(tmp_path/"events"),probe_results_path=str(tmp_path/"results"),notify_bin="/bin/true")
            monkeypatch.setattr(subprocess,"run",lambda argv,**kw: subprocess.CompletedProcess(argv,0,json.dumps({"next":7,"data":""}).encode(),b""))
        config=tmp_path/f"{name}-config.json"; config.write_text(json.dumps(base))
        monkeypatch.setattr(sys,"argv",[name,"--config",str(config),"--round-deadline-epoch",str(time.time()+.05)])
        assert module.main()==0
        saved=json.loads(state.read_text())
        assert saved["offset"]==7 and saved["started_at"]==1 and saved["kept"]=="C109"
        assert saved["round_exit"]["kind"]=="NORMAL_DEADLINE"
        assert saved["last_status"]=="NORMAL_DEADLINE"
        assert "terminal_failure" not in saved and "last_error" not in saved
        if name=="bridge":
            assert (tmp_path/"events").read_text()=="prior-event\n"
            assert (tmp_path/"results").read_text()=="prior-result\n"


def test_c021_stale_failure_normal_round_renews_then_current_unknown_stops(tmp_path):
    cfg, stop = fixture(tmp_path)
    ws, count, worker = tmp_path / "bridge.json", tmp_path / "count-c021", tmp_path / "bridge.py"
    worker.write_text("import pathlib,json,sys\np=pathlib.Path(sys.argv[1]); c=pathlib.Path(sys.argv[2]); n=int(c.read_text())+1 if c.exists() else 1; c.write_text(str(n)); p.write_text(json.dumps({'offset':398,'remote_ino':99,'terminal_failure':'old SSH UNKNOWN' if n==1 else 'current UNKNOWN','round_exit':{'kind':'NORMAL_DEADLINE' if n==1 else 'TERMINAL'}})); sys.exit(0 if n==1 else 2)\n")
    cfg.update(financial_validation=False, jobs=[{"name":"bridge","argv":[sys.executable,str(worker),str(ws),str(count)],"state_path":str(ws),"stop_mode":"local","stop_paths":[str(stop)],"first_round_seconds":10,"round_seconds":2700}])
    assert s.run(cfg, sleep=lambda _: None) == 3
    st=json.loads(Path(cfg["supervisor_state"]).read_text())
    rounds=st["jobs"]["bridge"]["rounds"]
    assert len(rounds)==2 and rounds[0]["status"]=="NORMAL_DEADLINE"
    assert rounds[1]["exit_code"]==2 and st["stopped"]
    saved=json.loads(ws.read_text())
    assert saved["offset"]==398 and saved["remote_ino"]==99
    assert saved["terminal_failure"]=="current UNKNOWN" and saved["last_status"]=="UNKNOWN"


def test_c021_unknown_never_cleared_by_stale_normal_metadata():
    for code,kind in [(2,"NORMAL_DEADLINE"),(0,"TERMINAL"),(0,"UNKNOWN")]:
        state={"terminal_failure":"current UNKNOWN","round_exit":{"kind":kind},"offset":398}
        assert not s.normal_job_exit(code,state)
        assert state["terminal_failure"]=="current UNKNOWN" and state["offset"]==398
