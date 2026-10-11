#!/usr/bin/env python3
"""Root-local R046 observer and independent process guard; remote access is read-only."""
import argparse
import datetime as dt
import json
import os
import shlex
import signal
import subprocess
import sys
import time
from pathlib import Path

SSH_KEY = Path.home() / ".ssh/aws-rh.pem"
REMOTE = "ubuntu@3.18.104.246"
NOTIFY = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-t2tools/bin/t2-notify")
STOP = False


def save(path: Path, doc: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.parent / ("." + path.name + ".tmp")
    tmp.write_text(json.dumps(doc, sort_keys=True, indent=2) + "\n")
    os.replace(tmp, path)


def pid_argv(pid: int) -> list[str] | None:
    result = subprocess.run(["ps", "-p", str(pid), "-o", "command="], capture_output=True, text=True, check=False)
    value = result.stdout.strip()
    return value.split() if result.returncode == 0 and value else None


def pid_matches(pid: int, fragments: list[str]) -> bool:
    argv = pid_argv(pid)
    return argv is not None and all(fragment in " ".join(argv) for fragment in fragments)


def pid_parent(pid: int) -> int | None:
    result=subprocess.run(["ps","-p",str(pid),"-o","ppid="],capture_output=True,text=True,check=False)
    try: return int(result.stdout.strip()) if result.returncode==0 else None
    except ValueError: return None


def verify_pair(state: dict, state_dir: Path, script: str | None = None) -> dict:
    script = script or str(Path(__file__).resolve())
    watcher=state.get("watcher_pid"); guard_pid=state.get("guard_pid")
    watcher_ok=type(watcher) is int and pid_matches(watcher,[script,"--run",str(state.get("run_path")),"--state-dir",str(state_dir)])
    guard_ok=(type(guard_pid) is int and pid_matches(guard_pid,[script,"--guard-parent",str(watcher),"--state-dir",str(state_dir)])
              and pid_parent(guard_pid)==watcher)
    return {"status":"PASS" if watcher_ok and guard_ok else "BLOCKED","watcher_pid":watcher,
            "guard_pid":guard_pid,"watcher_argv_match":watcher_ok,"guard_argv_match":guard_ok,
            "run_path":state.get("run_path")}


def classify_state(state: dict, now_utc: dt.datetime | None = None) -> dict:
    now_utc = now_utc or dt.datetime.now(dt.timezone.utc)
    terminal, planned = state.get("terminal"), state.get("planned")
    if terminal is None and state.get("guard_report"):
        return {"classification": "GUARD_NONTERMINAL", "guard": state["guard_report"]}
    if terminal is None and state.get("controller_alive") is False:
        return {"classification": "CONTROLLER_EXIT_NO_TERMINAL"}
    if terminal is None and planned and planned.get("planned") is True:
        start = planned.get("start_utc")
        if start:
            age = (now_utc - dt.datetime.fromisoformat(start.replace("Z", "+00:00"))).total_seconds()
            if age > 700:
                return {"classification": "PLANNED_PAUSE_OVERRUN", "pause_age_seconds": age}
        return {"classification": "PLANNED_PAUSE_IN_PROGRESS", "pause_start_utc": planned.get("start_utc")}
    if terminal is None:
        return {"classification": "CONTROLLER_RUNNING"}
    status = terminal.get("status", "UNKNOWN")
    monitor=state.get("resume_monitor") or {}
    if monitor.get("alive") is True:
        if monitor.get("health_status")=="UNKNOWN":
            return {"classification":"RESUMED_HEALTH_UNKNOWN","terminal_status":status,
                    "resume_watcher_pid":monitor.get("pid"),"sample_n":monitor.get("sample_n")}
        return {"classification":"TERMINAL_PASS_RESUME_WATCHING" if status=="COMPLETE" else "TERMINAL_NONPASS_RESUME_WATCHING",
                "terminal_status":status,"resume_watcher_pid":monitor.get("pid"),"sample_n":monitor.get("sample_n")}
    if monitor.get("pid") is not None:
        health=monitor.get("health_status")
        complete=monitor.get("watch_complete") is True
        classification="TERMINAL_PASS" if status=="COMPLETE" and health=="PASS" and complete else "TERMINAL_NONPASS"
        return {"classification":classification,"terminal_status":status,"resume_health_status":health,
                "resume_sample_n":monitor.get("sample_n"),"resume_watcher_alive":False,
                "resume_watch_complete":complete,"resume_watch_stopped_by_signal":monitor.get("watch_stopped_by_signal")}
    classification = "TERMINAL_PASS" if status == "COMPLETE" else "TERMINAL_NONPASS"
    return {"classification": classification, "terminal_status": status}


def observe(run_path: str, *, ssh=subprocess.run) -> dict:
    remote_expr = (
        "import json,pathlib; p=pathlib.Path(" + repr(run_path) + "); "
        "terminal=p/'controller-exit.json'; planned=p/'planned-pause.json'; "
        "guard=p/'controller-guard-report.json'; pidfile=p/'controller.pid'; "
        "pid=int(pidfile.read_text()) if pidfile.is_file() else None; "
        "alive=(pathlib.Path('/proc')/str(pid)).exists() if pid else None; "
        "rpf=p/'resumed-health-watcher.pid'; rpid=int(rpf.read_text()) if rpf.is_file() else None; "
        "rhf=p/'resumed-health-watch.json'; rh=json.loads(rhf.read_text()) if rhf.is_file() else {}; "
        "rha=(pathlib.Path('/proc')/str(rpid)).exists() if rpid else None; "
        "print(json.dumps({'terminal':json.loads(terminal.read_text()) if terminal.is_file() else None, "
        "'planned':json.loads(planned.read_text()) if planned.is_file() else None, "
        "'guard_report':json.loads(guard.read_text()) if guard.is_file() else None,'controller_alive':alive, "
        "'resume_monitor':{'pid':rpid,'alive':rha,'health_status':rh.get('status'),"
        "'sample_n':rh.get('sample_n'),'watch_complete':rh.get('watch_complete'),"
        "'watch_stopped_by_signal':rh.get('watch_stopped_by_signal')}}))"
    )
    cmd = ["ssh", "-i", str(SSH_KEY), "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes",
           REMOTE, "python3 -c " + shlex.quote(remote_expr)]
    result = ssh(cmd, capture_output=True, text=True, timeout=25, check=False)
    if result.returncode != 0:
        return {"classification": "SSH_UNKNOWN", "returncode": result.returncode}
    try: state = json.loads(result.stdout)
    except Exception: return {"classification": "REMOTE_STATE_UNKNOWN"}
    return classify_state(state)


def notify(classification: str, detail: str) -> None:
    subprocess.run([str(NOTIFY), "[STATUS] R046 classification=" + classification + " detail=" + detail],
                   check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def guard(parent_pid: int, state_dir: Path) -> dict:
    state_path=state_dir/"watch-state.json"
    while pid_argv(parent_pid) is not None: time.sleep(.5)
    state=json.loads(state_path.read_text()) if state_path.is_file() else {}
    expected=state.get("terminal_observed") is True
    classification="EXPECTED_TERMINAL_EXIT" if expected else "WATCHER_EXIT_UNEXPECTED"
    report={"classification":classification,"parent_pid":parent_pid,"terminal_observed":expected,
            "observed_utc":dt.datetime.now(dt.timezone.utc).isoformat()}
    save(state_dir/"watch-guard-report.json",report)
    if not expected: notify(classification,str(state.get("run_path","missing_state")))
    return report


def handle_signal(signum, frame):
    global STOP
    STOP=True


def main() -> int:
    parser=argparse.ArgumentParser()
    parser.add_argument("--run")
    parser.add_argument("--state-dir",type=Path,required=True)
    parser.add_argument("--interval-seconds",type=int,default=30)
    parser.add_argument("--verify",action="store_true")
    parser.add_argument("--guard-parent",type=int)
    args=parser.parse_args()
    state_dir=args.state_dir.resolve()
    allowed=Path("/Volumes/My Passport/Local-Migrations/codex-t2/r046").resolve()
    if allowed not in state_dir.parents: parser.error("state directory must stay under external R046 staging")
    if args.guard_parent is not None:
        print(json.dumps(guard(args.guard_parent,state_dir),sort_keys=True)); return 0
    state_path=state_dir/"watch-state.json"
    if args.verify:
        state=json.loads(state_path.read_text()) if state_path.is_file() else {}
        result=verify_pair(state,state_dir)
        print(json.dumps(result,sort_keys=True)); return 0 if result["status"]=="PASS" else 2
    if not args.run or not args.run.startswith("/home/ubuntu/ohio_research/r046-trigger-"):
        parser.error("--run must use the authorized Ohio R046 staging prefix")
    if not NOTIFY.is_file() or not os.access(NOTIFY,os.X_OK):
        parser.error("root status notifier is unavailable")
    state_dir.mkdir(parents=True,exist_ok=True)
    stop=signal.signal(signal.SIGINT,handle_signal); term=signal.signal(signal.SIGTERM,handle_signal)
    parent=os.getpid(); log=(state_dir/"watch-guard.log").open("ab")
    child=subprocess.Popen([sys.executable,str(Path(__file__).resolve()),"--guard-parent",str(parent),"--state-dir",str(state_dir)],
                           stdout=log,stderr=subprocess.STDOUT,start_new_session=True,close_fds=True)
    log.close()
    save(state_path,{"watcher_pid":parent,"guard_pid":child.pid,"run_path":args.run,
         "watcher_argv":sys.argv,"terminal_observed":False,"started_utc":dt.datetime.now(dt.timezone.utc).isoformat()})
    failures=0
    resume_unknown_observations=0
    try:
        while not STOP:
            result=observe(args.run); kind=result["classification"]
            save(state_dir/"watch-last-observation.json",{"observed_utc":dt.datetime.now(dt.timezone.utc).isoformat(),**result})
            print(json.dumps({"observed_epoch":time.time(),**result},sort_keys=True),flush=True)
            if kind=="SSH_UNKNOWN":
                failures+=1
                if failures==3: notify(kind,"consecutive_failures="+str(failures))
            else: failures=0
            if kind in {"TERMINAL_PASS_RESUME_WATCHING","TERMINAL_NONPASS_RESUME_WATCHING"}:
                state=json.loads(state_path.read_text()); state["controller_terminal_seen"]=True
                state["controller_terminal_status"]=result.get("terminal_status"); save(state_path,state)
                if not state.get("controller_terminal_notified"):
                    notify("CONTROLLER_TERMINAL",str(result.get("terminal_status")))
                    state=json.loads(state_path.read_text()); state["controller_terminal_notified"]=True; save(state_path,state)
            elif kind=="RESUMED_HEALTH_UNKNOWN":
                state=json.loads(state_path.read_text())
                if not state.get("controller_terminal_notified"):
                    notify("CONTROLLER_TERMINAL",str(result.get("terminal_status")))
                    state["controller_terminal_seen"]=True; state["controller_terminal_status"]=result.get("terminal_status")
                    state["controller_terminal_notified"]=True; save(state_path,state)
                resume_unknown_observations+=1
                if resume_unknown_observations>=2 and not state.get("resume_unknown_notified"):
                    notify(kind,"sample_n="+str(result.get("sample_n")))
                    state["resume_unknown_notified"]=True; save(state_path,state)
            elif kind in {"TERMINAL_NONPASS","GUARD_NONTERMINAL","CONTROLLER_EXIT_NO_TERMINAL","PLANNED_PAUSE_OVERRUN","TERMINAL_PASS"}:
                state=json.loads(state_path.read_text()); state["terminal_observed"]=True; state["terminal_classification"]=kind
                save(state_path,state); notify(kind,str(result.get("terminal_status",result.get("pause_age_seconds","unknown")))); return 0
            time.sleep(args.interval_seconds)
    finally:
        signal.signal(signal.SIGINT,stop); signal.signal(signal.SIGTERM,term)
    return 0


if __name__ == "__main__": raise SystemExit(main())
