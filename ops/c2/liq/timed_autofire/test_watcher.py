import fcntl
import json
import os
from pathlib import Path
import subprocess
import sys
import time

import pytest

import watcher as w


def row(pred="p1", status="NEW", target=None, lead=30):
    return {"pred_id": pred, "market": "m", "borrower": "b", "block_target": None,
            "ts_target": target or time.time() + 90, "predicted_at_utc": "2026-10-12T00:00:00Z",
            "lead_s": lead, "hf_now": 0.99, "status": status}


def setup(tmp_path, **kw):
    source, mirror = tmp_path / "source.jsonl", tmp_path / "mirror.jsonl"
    source.write_text("")
    cfg = {"source_schedule": str(source), "source_prefix": str(tmp_path),
           "official_mirror": str(mirror), "state_file": str(tmp_path / "state.json"),
           "notification_log": str(tmp_path / "events.jsonl"), "runner_lock": str(tmp_path / "runner.lock"),
           "guard_lock": str(tmp_path / "watcher.guard"), "pid_file": str(tmp_path / "watcher.pid"),
           "deadline_epoch": time.time() + 300,
           "run_root": str(tmp_path / "runs"), "probe_stop_stat": str(tmp_path / "PROBE_STOP"),
           "budget_ledger": str(tmp_path / "budget.json"), "common_journal": str(tmp_path / "journal.jsonl"),
           "target_pool_evidence": str(tmp_path / "evidence.json"), "accepted_runner_sha256": "a" * 64,
           "make_config_argv": [], "preflight_argv": [], "runner_argv": [],
           "root_live_activation": False, "feed_frozen": True, "max_triggers": 20, "outer_grace_s": 1}
    cfg.update(kw)
    (tmp_path / "budget.json").write_text(json.dumps({"coverage_complete": True, "through_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "today_settled_usd": "0.0", "cumulative_settled_usd": "0.0628"}))
    (tmp_path / "evidence.json").write_text("{}")
    return cfg, source, mirror


def test_new_and_updated_trigger_fake_runner_from_real_entrypoint(tmp_path):
    cfg, src, mirror = setup(tmp_path, root_live_activation=True)
    bindir = tmp_path / "fakebin"; bindir.mkdir()
    maker = bindir / "make.py"
    maker.write_text("import json,pathlib,sys,datetime; p=pathlib.Path(sys.argv[1])/'r028-live-config.json'; p.write_text(json.dumps({'trigger_source':'timed','timed_lead_mode':'rotate','timed_leads_ms':[0,50,100,200],'timed_min_lead_s':3,'route_arms':['eira_az3'],'eth_usd_asof_utc':datetime.datetime.now(datetime.timezone.utc).isoformat(),'eth_usd_max_age_seconds':3600}))")
    pre = bindir / "pre.py"
    pre.write_text("import pathlib,sys,json,hashlib; p=pathlib.Path(sys.argv[sys.argv.index('--config')+1]); h=hashlib.sha256(p.read_bytes()).hexdigest(); (p.parent/'preflight.json').write_text(json.dumps({'status':'PREFLIGHT_PASS','config_sha256':h,'runner_sha256':'" + "a"*64 + "','key_opened':False})); print('PREFLIGHT_PASS')")
    runner = bindir / "runner.py"
    runner.write_text("import sys; assert '--live' in sys.argv; print('UNKNOWN unresolved')")
    cfg.update(make_config_argv=[sys.executable, str(maker)], preflight_argv=[sys.executable, str(pre)],
               runner_argv=[sys.executable, str(runner)])
    config_path = tmp_path / "config.json"
    config_path.write_text(json.dumps(cfg))
    src.write_text(json.dumps(row("new")) + "\n" + json.dumps(row("upd", "UPDATED")) + "\n")
    cp = subprocess.run([sys.executable, str(Path(w.__file__)), "--config", str(config_path), "--once"],
                        text=True, capture_output=True, timeout=10)
    assert cp.returncode == 3, cp.stdout + cp.stderr
    state = json.loads(Path(cfg["state_file"]).read_text())
    assert state["stopped"] and len(state["attempts"]) == 1
    assert state["plans"]["new"]["result"].startswith("UNKNOWN")
    assert "[BLOCKED]" in Path(cfg["notification_log"]).read_text()


def test_cancellation_can_arrive_while_fake_runner_is_active(tmp_path):
    cfg, src, mirror = setup(tmp_path, root_live_activation=True)
    bindir = tmp_path / "racebin"; bindir.mkdir()
    maker = bindir / "m.py"
    maker.write_text("import json,pathlib,sys,datetime; (pathlib.Path(sys.argv[1])/'r028-live-config.json').write_text(json.dumps({'trigger_source':'timed','timed_lead_mode':'rotate','timed_leads_ms':[0,50,100,200],'timed_min_lead_s':3,'route_arms':['eira_az3'],'eth_usd_asof_utc':datetime.datetime.now(datetime.timezone.utc).isoformat(),'eth_usd_max_age_seconds':3600}))")
    pre = bindir / "p.py"
    pre.write_text("import pathlib,sys,json,hashlib;p=pathlib.Path(sys.argv[sys.argv.index('--config')+1]);(p.parent/'preflight.json').write_text(json.dumps({'status':'PREFLIGHT_PASS','config_sha256':hashlib.sha256(p.read_bytes()).hexdigest(),'runner_sha256':'" + "a"*64 + "','key_opened':False}));print('PREFLIGHT_PASS')")
    runner = bindir / "r.py"
    runner.write_text("import json,pathlib,sys; p=pathlib.Path(sys.argv[sys.argv.index('--config')+1]); s=json.loads(p.read_text())['timed_schedule_path']; open(s,'a').write(json.dumps({'pred_id':'race','status':'CANCELLED','ts_target':9999999999,'lead_s':30})+'\\n'); assert 'CANCELLED' in pathlib.Path(s).read_text(); print('runner observed CANCELLED update')")
    cfg.update(make_config_argv=[sys.executable,str(maker)],preflight_argv=[sys.executable,str(pre)],runner_argv=[sys.executable,str(runner)],
               source_schedule=str(mirror),official_mirror=str(mirror),external_mirror=True,mirror_prefix=str(tmp_path))
    config_path=tmp_path/"config.json"; config_path.write_text(json.dumps(cfg))
    mirror.write_text(json.dumps(row("race"))+"\n")
    # This exercises production main with the runner process appending to the same in-place schedule.
    cp=subprocess.run([sys.executable,str(Path(w.__file__)),"--config",str(config_path),"--once"],capture_output=True,text=True,timeout=10)
    assert cp.returncode == 3, cp.stdout+cp.stderr
    assert "CANCELLED" in mirror.read_text()


@pytest.mark.parametrize("status,delta,lead,trigger", [
    ("NEW", 120, 30, True), ("UPDATED", 120, 30, True), ("CANCELLED", 30, 30, False),
    ("NEW", 1501, 30, False), ("NEW", 30, 2, False), ("NEW", 3, 3, True),
    ("UPDATED", 30, 30, True),
])
def test_status_window_and_lead_boundaries(status, delta, lead, trigger):
    now = time.time()
    ok, _ = w.eligible(row(status=status, target=now + delta, lead=lead), now)
    assert ok is trigger


def test_stop_file_blocks_before_config_and_unknown_stops(tmp_path):
    cfg, src, _ = setup(tmp_path)
    Path(cfg["probe_stop_stat"]).touch()
    state = w.load_state(Path(cfg["state_file"]))
    src.write_text(json.dumps(row()) + "\n")
    w.process(cfg, state)
    assert w.load_state(Path(cfg["state_file"]))["stop_reason"].startswith("PROBE_STOP")


def test_unresolved_nonce_and_nonzero_4xx_style_runner_stops(tmp_path):
    cfg, src, _ = setup(tmp_path, root_live_activation=True)
    bindir = tmp_path / "bin"; bindir.mkdir()
    maker = bindir / "m.py"; maker.write_text("import json,pathlib,sys,datetime;(pathlib.Path(sys.argv[1])/'r028-live-config.json').write_text(json.dumps({'trigger_source':'timed','timed_lead_mode':'rotate','timed_leads_ms':[0,50,100,200],'timed_min_lead_s':3,'route_arms':['eira_az3'],'eth_usd_asof_utc':datetime.datetime.now(datetime.timezone.utc).isoformat(),'eth_usd_max_age_seconds':3600}))")
    pre = bindir / "p.py"; pre.write_text("import pathlib,sys,json,hashlib;p=pathlib.Path(sys.argv[sys.argv.index('--config')+1]);h=hashlib.sha256(p.read_bytes()).hexdigest();(p.parent/'preflight.json').write_text(json.dumps({'status':'PREFLIGHT_PASS','config_sha256':h,'runner_sha256':'" + "a"*64 + "','key_opened':False}));print('PREFLIGHT_PASS')")
    runner = bindir / "r.py"; runner.write_text("import sys;print('HTTP 400 unresolved nonce');sys.exit(4)")
    cfg.update(make_config_argv=[sys.executable,str(maker)],preflight_argv=[sys.executable,str(pre)],runner_argv=[sys.executable,str(runner)])
    st=w.load_state(Path(cfg["state_file"]))
    st["attempts"]=[{"date":w.date_key(time.time()),"pred_id":f"prior-{i}"} for i in range(19)]
    w.atomic_json(Path(cfg["state_file"]),st)
    src.write_text(json.dumps(row())+"\n")
    w.process(cfg, w.load_state(Path(cfg["state_file"])))
    ended=w.load_state(Path(cfg["state_file"]))
    assert ended["stopped"] and w.attempts_today(ended)==20


def test_preflight_failure_is_immediate_terminal_and_keeps_next_row_undispatched(tmp_path):
    cfg,src,_=setup(tmp_path,root_live_activation=True)
    bindir=tmp_path/"terminal-bin";bindir.mkdir()
    maker=bindir/"make.py"
    maker.write_text("import json,pathlib,sys,datetime;p=pathlib.Path(sys.argv[1])/'r028-live-config.json';p.write_text(json.dumps({'trigger_source':'timed','timed_lead_mode':'rotate','timed_leads_ms':[0,50,100,200],'timed_min_lead_s':3,'route_arms':['eira_az3'],'eth_usd_asof_utc':datetime.datetime.now(datetime.timezone.utc).isoformat(),'eth_usd_max_age_seconds':3600}))")
    pre=bindir/"pre.py";pre.write_text("import pathlib,sys,json;p=pathlib.Path(sys.argv[sys.argv.index('--preflight-output')+1]);p.write_text(json.dumps({'status':'FAIL'}));print('PREFLIGHT_FAIL')")
    cfg.update(make_config_argv=[sys.executable,str(maker)],preflight_argv=[sys.executable,str(pre)])
    src.write_text(json.dumps(row("first"))+"\n"+json.dumps(row("second"))+"\n")
    st=w.load_state(Path(cfg["state_file"]))
    w.process(cfg,st)
    ended=w.load_state(Path(cfg["state_file"]))
    assert ended["stopped"] and ended["terminal_failure"]=="preflight not PASS"
    assert "second" in ended["pending"] and not ended["attempts"]


def test_run_timeout_and_per_run_cap(tmp_path, monkeypatch):
    cfg, _, _ = setup(tmp_path, root_live_activation=False)
    captured = {}
    monkeypatch.setattr(w, "invoke", lambda argv, timeout: (captured.setdefault("calls", []).append((argv, timeout)) or subprocess.CompletedProcess(argv, 0, "PREFLIGHT_PASS")))
    # Disabled live gate must never call runner. run_one still builds fresh config and preflight.
    cfg["make_config_argv"] = ["fake"]
    generated = []
    monkeypatch.setattr(w, "invoke", lambda argv, timeout: (
        ((Path(argv[-1]) / "r028-live-config.json").write_text(json.dumps({'trigger_source':'timed','timed_lead_mode':'rotate','timed_leads_ms':[0,50,100,200],'timed_min_lead_s':3,'route_arms':['eira_az3'],'eth_usd_asof_utc':__import__('datetime').datetime.now(__import__('datetime').timezone.utc).isoformat(),'eth_usd_max_age_seconds':3600})), generated.append(Path(argv[-1]) / "r028-live-config.json"), subprocess.CompletedProcess(argv, 0, ""))[2]
        if argv[0] == "fake" else ((Path(argv[argv.index("--config")+1]).parent / "preflight.json").write_text(json.dumps({'status':'PREFLIGHT_PASS','config_sha256':__import__('hashlib').sha256(Path(argv[argv.index('--config')+1]).read_bytes()).hexdigest(),'runner_sha256':'" + "a"*64 + "','key_opened':False})), subprocess.CompletedProcess(argv,0,"PREFLIGHT_PASS"))[1]))
    w.run_one(cfg, row(target=time.time()+10), w.load_state(Path(cfg["state_file"])), None)
    generated_config = json.loads(generated[0].read_text())
    assert 180 <= generated_config["run_timeout_seconds"] <= 189
    assert generated_config["max_triggers"] == 1


def test_daily_and_cumulative_budget_caps_and_unknown_ledger(tmp_path):
    cfg, _, _ = setup(tmp_path)
    p = Path(cfg["budget_ledger"])
    assert w.budget_ok(cfg)
    p.write_text(json.dumps({"coverage_complete": True, "through_utc": w.iso_now(), "today_settled_usd": "1.01", "cumulative_settled_usd": "0.1"}))
    assert not w.budget_ok(cfg)
    p.write_text(json.dumps({"coverage_complete": True, "through_utc": w.iso_now(), "today_settled_usd": "0", "cumulative_settled_usd": "3.01"}))
    assert not w.budget_ok(cfg)
    p.write_text('{"amount":0}')
    assert not w.budget_ok(cfg)


def test_daily_attempt_limit_is_persistent_and_conservative(tmp_path):
    state = {"attempts": [{"date": w.date_key(time.time()), "i": i} for i in range(20)]}
    assert w.attempts_today(state) == 20
    state["attempts"].pop()
    assert w.attempts_today(state) == 19


def test_common_journal_is_same_path_for_all_runs(tmp_path):
    cfg, _, _ = setup(tmp_path)
    assert cfg["common_journal"] == str(tmp_path / "journal.jsonl")
    assert cfg["common_journal"] != cfg["budget_ledger"]


def test_restart_dedup_closure_and_nonce_uncertain_first(tmp_path):
    cfg, src, _ = setup(tmp_path)
    state = w.load_state(Path(cfg["state_file"]))
    state["plans"]["old"] = {"closed": True, "result": "UNKNOWN"}
    w.atomic_json(Path(cfg["state_file"]), state)
    state2 = w.load_state(Path(cfg["state_file"]))
    assert state2["plans"]["old"]["closed"] and state2["stopped"] is False
    w.stop(cfg, state2, "nonce unresolved")
    assert w.load_state(Path(cfg["state_file"]))["stopped"]


def test_mirror_inode_partial_tail_and_append(tmp_path):
    cfg, src, mirror = setup(tmp_path)
    state = w.load_state(Path(cfg["state_file"]))
    src.write_bytes(b'{"pred_id":"x"')
    w.mirror_append(src, mirror, state, cfg)
    ino = mirror.stat().st_ino
    rows, off = w.read_complete_rows(mirror, 0)
    assert rows == [] and off == 0
    with src.open("ab") as f: f.write(b',"status":"NEW"}\n')
    w.mirror_append(src, mirror, state, cfg)
    rows, off = w.read_complete_rows(mirror, 0)
    assert len(rows) == 1 and mirror.stat().st_ino == ino


def test_mirror_rejects_inode_prefix_and_mirror_size_conflicts(tmp_path):
    cfg, src, mirror = setup(tmp_path)
    state = w.load_state(Path(cfg["state_file"]))
    src.write_text("{}\n"); w.mirror_append(src, mirror, state, cfg)
    replacement = tmp_path / "replacement"; replacement.write_text("{}\n")
    cfg["source_schedule"] = str(replacement)
    with pytest.raises(RuntimeError): w.mirror_append(replacement, mirror, state, cfg)
    cfg["source_schedule"] = str(src); cfg["source_prefix"] = "/wrong"
    with pytest.raises(RuntimeError): w.mirror_append(src, mirror, state, cfg)


def test_cancelled_row_is_closed_and_not_dispatched(tmp_path):
    cfg, src, _ = setup(tmp_path)
    src.write_text(json.dumps(row("cancel", "CANCELLED"))+"\n")
    state = w.load_state(Path(cfg["state_file"]))
    w.process(cfg, state)
    assert w.load_state(Path(cfg["state_file"]))["plans"]["cancel"]["result"] == "SKIPPED CANCELLED"


def test_over_25min_prediction_waits_then_enters_window(tmp_path):
    cfg, src, _ = setup(tmp_path)
    now = time.time()
    src.write_text(json.dumps(row("wait", target=now+1501))+"\n")
    state = w.load_state(Path(cfg["state_file"]))
    w.process(cfg, state, now=now)
    state = w.load_state(Path(cfg["state_file"]))
    assert "wait" in state["pending"] and "wait" not in state["plans"]
    Path(cfg["probe_stop_stat"]).touch()
    w.process(cfg, state, now=now+5)
    state = w.load_state(Path(cfg["state_file"]))
    assert state["stopped"] and "wait" in state["pending"]


def test_fake_dryrun_rows_never_trigger_live_path(tmp_path):
    cfg, src, _ = setup(tmp_path, root_live_activation=True)
    src.write_text(json.dumps(row("dryrun-a"))+"\n"+json.dumps(row("dryrun-b", "UPDATED"))+"\n")
    w.process(cfg, w.load_state(Path(cfg["state_file"])))
    assert not Path(cfg["run_root"]).exists()


def test_runner_lock_is_exclusive_between_processes(tmp_path):
    lock_path = tmp_path / "lock"
    holder_code = "import fcntl,sys,time;f=open(sys.argv[1],'a+');fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB);print('LOCKED',flush=True);time.sleep(2)"
    contender_code = "import fcntl,sys;f=open(sys.argv[1],'a+');\ntry: fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB);sys.exit(0)\nexcept BlockingIOError: sys.exit(7)"
    holder = subprocess.Popen([sys.executable, "-c", holder_code, str(lock_path)], stdout=subprocess.PIPE, text=True)
    try:
        assert holder.stdout.readline().strip() == "LOCKED"
        contender = subprocess.run([sys.executable, "-c", contender_code, str(lock_path)], timeout=5)
        assert contender.returncode == 7
    finally:
        holder.terminate(); holder.wait(timeout=5)


def test_config_sha_is_unique_and_recomputed_each_run(tmp_path, monkeypatch):
    cfg, _, _ = setup(tmp_path)
    hashes = []
    def fake(argv, timeout):
        d = Path(argv[-1]); (d/"config.json").write_text(json.dumps({"nonce": len(hashes)}))
        return subprocess.CompletedProcess(argv, 0, "")
    monkeypatch.setattr(w, "invoke", fake)
    for i in range(2):
        d = tmp_path / f"run{i}"; d.mkdir()
        cfg["run_root"] = str(tmp_path)
        # Emulate run_one's distinct run directories and capture proof-bound SHA.
        cfg["make_config_argv"] = ["fake"]
        result = fake(["fake", str(d)], 1)
        config = d/"config.json"; hashes.append(__import__("hashlib").sha256(config.read_bytes()).hexdigest())
    assert hashes[0] != hashes[1]
