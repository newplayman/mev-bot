#!/usr/bin/env python3
"""Bounded root-only R046 orchestration; never executed during package preparation."""
from __future__ import annotations
import argparse, datetime as dt, fcntl, hashlib, json, os, random, re, signal, socket, subprocess, sys, time
from decimal import Decimal
from pathlib import Path

RUNNER_SHA = "ea4f036d4bacb323ba3ebc4decfe28c4c4a548a515cc49c22102ab6f5732691f"
BINARY_SHA = "d57e712fa4d1c3ba0e2b43bafb0e6cd8c1cf5f2779c8461dfa083db3b86906ae"
ACCEPTED_COMMIT = "db0df7a2aebf022114b4ebd378f9d13120107a58"
ACCEPTED_MAIN = "6f41f24b"
LEDGER_SHA = "8807e1f928b4eed94b5099e4c437249a410cbf71b2f001331376aa4495dc9970"
LEDGER_SOURCE = Path("/home/ubuntu/ohio_research/r046-budget-20261011T1017Z/budget-ledger.json")
RECORDER_RUN = Path("/home/ubuntu/ohio_research/r046-record-20261011T090537Z/run")
RECORDER_PACK = Path("/home/ubuntu/ohio_research/r046-record-20261011T090537Z/pack")
LOCK = Path("/home/ubuntu/ohio_research/liq-feed.lock")
PYTHON = Path("/home/ubuntu/ohio_research/r033-smoke/run-20261010T032717Z/venv/bin/python")
RECORDER_DEADLINE = dt.datetime.fromisoformat("2026-10-12T09:06:33.928397+00:00")
CAMPAIGN_WINDOWS = {
    "MARKET": (dt.datetime.fromisoformat("2026-10-12T14:00:00+00:00"),
               dt.datetime.fromisoformat("2026-10-12T19:00:00+00:00")),
}
WATCHER_PIDS = (45130, 45131)


def sha(path: Path) -> str:
    h=hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda:f.read(1<<20),b""): h.update(chunk)
    return h.hexdigest()


def save(path: Path, doc: dict) -> None:
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(doc,sort_keys=True,indent=2)+"\n")


def read_json(path: Path) -> dict:
    return json.loads(path.read_text())


def proc_argv(pid: int) -> list[str]:
    return [x.decode(errors="replace") for x in Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0") if x]


def lock_free(path: Path=LOCK) -> bool:
    fd=os.open(path,os.O_RDONLY)
    try:
        try: fcntl.flock(fd,fcntl.LOCK_SH|fcntl.LOCK_NB)
        except BlockingIOError: return False
        fcntl.flock(fd,fcntl.LOCK_UN); return True
    finally: os.close(fd)


def feed_connections() -> list[str]:
    ips={v[4][0] for v in socket.getaddrinfo("feed.mainnet.chain.robinhood.com",443,type=socket.SOCK_STREAM)}
    output=subprocess.run(["ss","-tnp"],text=True,capture_output=True,check=True).stdout
    return [line for line in output.splitlines() if "ESTAB" in line and any(ip+":443" in line for ip in ips)]


def feed_connection_owners(connections: list[str]) -> set[int]:
    owners=set()
    for line in connections:
        for match in re.findall(r"pid=(\d+),",line): owners.add(int(match))
    return owners


def verify_manifest(pack: Path) -> dict:
    m=read_json(pack/"deployment-manifest.json"); failures=[]
    for rel,want in m.get("files",{}).items():
        path=pack/rel
        got=sha(path) if path.is_file() else None
        if got!=want: failures.append({"path":rel,"expected":want,"actual":got})
    checks={"manifest_files":bool(m.get("files")),"manifest_sha":not failures,
            "runner_sha":m.get("runner_sha256")==RUNNER_SHA,
            "accepted_commit":m.get("accepted_commit")==ACCEPTED_COMMIT,
            "accepted_main":str(m.get("source_main","")).startswith(ACCEPTED_MAIN),
            "binary_sha":m.get("files",{}).get("bin/r040-rust-feed")==BINARY_SHA}
    return {"checks":checks,"failures":failures,"manifest_sha256":sha(pack/"deployment-manifest.json")}


def carry_includes_completed_batch(ledger_path: Path, prior_journal_path: Path) -> bool:
    try:
        ledger=read_json(ledger_path); source=ledger["source_journal"]
        source_path=Path(source["path"])
        raw=source_path.read_bytes()
        if sha(source_path)!=source["sha256"]: return False
        carried={json.dumps(json.loads(line),sort_keys=True,separators=(",",":"))
                 for line in raw.splitlines() if line.strip()}
        prior={json.dumps(json.loads(line),sort_keys=True,separators=(",",":"))
               for line in prior_journal_path.read_bytes().splitlines() if line.strip()}
        return bool(prior) and prior.issubset(carried)
    except Exception:
        return False


def validate_evidence(pack: Path, run: Path, expected_ledger_sha: str=LEDGER_SHA) -> dict:
    cfg=read_json(run/"r028-live-config.json"); proof=read_json(run/"preflight-proof.json")
    official=read_json(run/"preflight/official-readonly-evidence.json")
    price_doc=read_json(run/"preflight/eth-usd-coinbase.json")
    price_raw=run/"preflight/eth-usd-coinbase.raw.json"
    comparison=read_json(run/"preflight/source-comparison.json")
    mode=read_json(pack/"scripts/liq_wsnet/r046_triggered_mode.json")
    ledger=run/"budget-ledger.json"; journal=run/"journal-r046-triggered.jsonl"
    m=verify_manifest(pack)
    errors=[]
    # Cross-source assertions use the values captured from the two configured endpoints.
    for key in ("chainId","nonce_latest","nonce_pending","balance"):
        if official.get("official",{}).get(key)!=official.get("canonical",{}).get(key): errors.append(f"source_delta_{key}")
    if comparison.get("status")!="PASS" or comparison.get("differences")!={}: errors.append("source_comparison")
    try:
        observed=dt.datetime.fromisoformat(official["observed_utc"].replace("Z","+00:00"))
        age=(dt.datetime.now(dt.timezone.utc)-observed).total_seconds()
        price=Decimal(str(price_doc["amount"])); upper=Decimal(str(cfg["eth_usd_upper_bound"]))
        price_age=(dt.datetime.now(dt.timezone.utc)-dt.datetime.fromisoformat(price_doc["asof_utc"].replace("Z","+00:00"))).total_seconds()
        if age<0 or age>60: errors.append("account_observation_stale")
        if price_age<0 or price_age>3600: errors.append("coinbase_price_stale")
        if price_raw.is_file() is False or sha(price_raw)!=official.get("coinbase_raw_sha256"): errors.append("coinbase_raw_sha")
        if price<=0 or upper!=price*Decimal("1.1"): errors.append("coinbase_upper_bound")
        if cfg.get("eth_usd_sha256")!=sha(price_raw): errors.append("config_price_sha")
    except Exception: errors.append("price_or_freshness_evidence_invalid")
    if proof.get("status")!="PREFLIGHT_PASS" or proof.get("key_opened") is not False: errors.append("runner_preflight")
    if proof.get("runner_sha256")!=RUNNER_SHA or proof.get("config_sha256")!=sha(run/"r028-live-config.json"): errors.append("proof_sha_binding")
    if proof.get("chainId")!=official.get("official",{}).get("chainId"): errors.append("chain_id_delta")
    for key in ("nonce","latest_nonce"):
        if proof.get(key)!=official.get("official",{}).get("nonce_pending"): errors.append(f"proof_{key}_delta")
    if cfg.get("chain_id")!=4663 or cfg.get("starting_nonce")!=official.get("official",{}).get("nonce_pending"): errors.append("config_nonce_or_chain")
    if cfg.get("eoa","").lower()!="0xb9848821eeffeec00f0ca06ec3155f6f2b9fa91a" or cfg.get("key_file")!="/home/ubuntu/rh/secrets/probe_key": errors.append("account_or_key_reference")
    if cfg.get("canonical_rpc")!={"endpoint":"https://robinhood.drpc.org","auth":{"type":"none"}}: errors.append("canonical_config_changed")
    if cfg.get("routes",{}).get("blockrazor_us",{}).get("read_methods") is not False: errors.append("blockrazor_read_methods")
    if set(cfg.get("routes",{}))!={"eira_az3","blockrazor_us","rh_official"}: errors.append("route_set")
    if cfg.get("max_triggers")!=50 or cfg.get("run_timeout_seconds")!=600 or cfg.get("min_send_interval_seconds")!=6: errors.append("campaign_limits")
    if cfg.get("target_pool_evidence_sha256")!=sha(pack/"target-pool-evidence.json"): errors.append("target_evidence_sha")
    if (mode.get("route_allocation")!={"rh_official":25,"blockrazor_us":25,"single_route_per_nonce":True,"seeded_shuffle":True}
            or mode.get("run_timeout_seconds_max")!=600 or mode.get("outer_timeout_seconds")!=660
            or mode.get("cadence_seconds",{}).get("send_start_minimum")!=6
            or mode.get("evaluation_delay",{}).get("group_a_ms")!=0
            or mode.get("evaluation_delay",{}).get("group_b_ms")!=8
            or mode.get("windows",{}).get("IMMEDIATE",{}).get("triggers_per_route")!=25
            or mode.get("windows",{}).get("MARKET",{}).get("triggers_per_route")!=25): errors.append("triggered_mode")
    if sha(ledger)!=expected_ledger_sha: errors.append("ledger_sha")
    if journal.stat().st_size!=0: errors.append("pre-run_journal_not_empty")
    required_raw=("official-eth_chainId.raw.json","official-eth_getTransactionCount-latest.raw.json",
        "official-eth_getTransactionCount-pending.raw.json","official-eth_getBalance.raw.json",
        "official-eth_gasPrice.raw.json","official-eth_getBlockByNumber.raw.json",
        "canonical-eth_chainId.raw.json","canonical-eth_getTransactionCount-latest.raw.json",
        "canonical-eth_getTransactionCount-pending.raw.json","canonical-eth_getBalance.raw.json")
    if any(not (run/"preflight"/name).is_file() for name in required_raw): errors.append("readonly_raw_source_missing")
    # Validate current carry independently; never synthesize an empty carry.
    sys.path.insert(0,str(pack))
    from scripts.liq_wsnet.r028_trigger_runner import validate_budget_ledger
    carry=validate_budget_ledger(ledger,journal,utc_today=dt.datetime.now(dt.timezone.utc).date().isoformat())
    eth=Decimal(str(cfg["eth_usd_upper_bound"]))
    fee=Decimal(str(cfg["max_fee_gwei"]))*(Decimal(10)**9)
    gas_cap=Decimal(cfg.get("gas_hard_limit",cfg["gas_limit"]))
    reserve=gas_cap*fee*Decimal(50)*Decimal(str(cfg.get("reserve_factor","1.2")))/Decimal(10**18)*eth
    daily=Decimal(str(carry["today_spent"]))+reserve
    cumulative=Decimal(str(carry["cumulative_spent"]))+reserve
    balance=Decimal(str(official["official"]["balance"]))
    balance_eth=balance/Decimal(10**18)
    budget_checks={"reserve_usd":str(reserve),"daily_upper_usd":str(daily),"cumulative_upper_usd":str(cumulative),
                   "daily_limit_usd":str(cfg["budget_usd"]),"cumulative_limit_usd":str(cfg.get("cumulative_budget_usd","3")),
                   "balance_wei":str(balance),"balance_eth":str(balance_eth),
                   "gas_cap":str(gas_cap),
                   "reserve_wei":str(gas_cap*fee*Decimal(50)*Decimal(str(cfg.get("reserve_factor","1.2")))),
                   "daily_within_limit":daily<=Decimal(str(cfg["budget_usd"])),
                   "cumulative_within_limit":cumulative<=Decimal(str(cfg.get("cumulative_budget_usd","3"))),
                   "balance_covers_reserve":balance>=gas_cap*fee*Decimal(50)*Decimal(str(cfg.get("reserve_factor","1.2")))}
    checks={**m["checks"],"evidence":not errors,"budget":all(budget_checks[k] for k in ("daily_within_limit","cumulative_within_limit","balance_covers_reserve"))}
    return {"checks":checks,"errors":errors,"budget":budget_checks,"carry":{"settled_rows":carry["settled_rows"],"cumulative_usd":str(carry["cumulative_spent"]),"today_usd":str(carry["today_spent"])} }


def _alive(pid: int) -> bool:
    try:
        os.kill(pid,0)
        statline=Path(f"/proc/{pid}/stat").read_text()
        state=statline[statline.rfind(")")+2:].split()[0]
        return state!="Z"
    except (ProcessLookupError,FileNotFoundError): return False


def preflight_allows_pause(gate_doc: dict) -> bool:
    return gate_doc.get("status") == "READY" and gate_doc.get("ready") is True and all(
        bool(value) for section in gate_doc.get("checks", {}).values()
        if isinstance(section, dict) for value in section.get("checks", {}).values())


def _notify(executable: str, event: str, run_id: str) -> None:
    subprocess.run([executable,f"R046 {event} run={run_id}"],check=False,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)


def controller_guard(parent_pid: int, run: Path, notify: str, *, sleep=time.sleep) -> dict:
    while _alive(parent_pid): sleep(0.5)
    terminal=run/"controller-exit.json"
    planned=run/"planned-pause.json"
    if terminal.is_file(): classification="TERMINAL_RECORDED"
    elif planned.is_file(): classification="PLANNED_PAUSE_INTERRUPTED"
    else: classification="EXIT_BEFORE_PAUSE_MARKER"
    report={"classification":classification,"parent_pid":parent_pid,"terminal_recorded":terminal.is_file(),
            "planned_pause_recorded":planned.is_file(),"observed_utc":dt.datetime.now(dt.timezone.utc).isoformat()}
    save(run/"controller-guard-report.json",report)
    if classification!="TERMINAL_RECORDED": _notify(notify,classification,run.name)
    return report


def campaign_verdict(exit_code: int | None, results_doc: dict | None, unknown_n: int, pack: Path,
                     *, window="IMMEDIATE", previous_window_rows=None) -> dict:
    rows=results_doc.get("results") if isinstance(results_doc,dict) else None
    rows=rows if isinstance(rows,list) else []
    sys.path.insert(0,str(pack))
    from scripts.liq_wsnet.r046_triggered_mode import campaign_totals, evaluate_results
    coverage=evaluate_results(rows)
    identity_ok=all(row.get("experiment_window")==window for row in rows)
    if not identity_ok:
        status="UNKNOWN"
    elif unknown_n:
        status="UNKNOWN"
    elif coverage["coverage_status"]=="DEGENERATE":
        status="DEGENERATE"
    elif coverage["coverage_status"]!="PASS":
        status="UNKNOWN"
    elif exit_code!=0:
        status="PARTIAL"
    else:
        status="PASS"
    cumulative=None
    if window=="MARKET":
        cumulative=campaign_totals({"IMMEDIATE":previous_window_rows or [],"MARKET":rows})
        if status=="PASS": status=cumulative["status"]
    return {"status":status,"exit_code":exit_code,"unknown_journal_rows":unknown_n,"coverage":coverage,
            "cumulative":cumulative,
            "included_in_total":status=="PASS" and coverage["included_in_total"] is True
                and (cumulative is None or cumulative.get("included_in_total") is True)}


def controller_lifecycle(*, stop_requested, pause_recorder, wait_recorder_stopped,
                         recorder_is_stopped, mark_pause, launch_child, supervise_child,
                         child_is_stopped, stop_child, lock_free_now, no_feed_connections,
                         reconcile, resume, pause_required=True, sleep=time.sleep) -> dict:
    """One bounded campaign, optionally borrowing an active recorder's feed slot."""
    state={"pause_attempted":False,"child_started":False,"child_fully_exited":True,
           "recorder_stopped":False,"resume_attempted":False,"reconciliation":{"status":"NOT_RUN"},
           "resume":{"resumed":False,"reason":"NOT_ATTEMPTED"},
           "pause_required":bool(pause_required),"phase":"PRE_PAUSE"}
    child=None
    try:
        if stop_requested():
            state["phase"]="INTERRUPTED_BEFORE_PAUSE" if pause_required else "INTERRUPTED_BEFORE_LAUNCH"
        elif not pause_required:
            state["recorder_stopped"]=None
            state["recorder_state"]="NOT_EXPECTED"
            state["phase"]="CHECKING_EXCLUSIVE_FEED_SLOT"
            state["lock_free_before_launch"]=bool(lock_free_now())
            state["feed_connection_n_before_launch"]=0 if no_feed_connections() else None
            if not state["lock_free_before_launch"] or state["feed_connection_n_before_launch"]!=0:
                state["phase"]="BLOCKED_FEED_SLOT_NOT_EXCLUSIVE"
            else:
                state["phase"]="STARTING_CHILD"
                child=launch_child()
                state["child_started"]=True
                state["phase"]="RUNNING_CHILD"
                child_result=supervise_child(child)
                state.update(child_result)
                state["child_fully_exited"]=bool(child_is_stopped(child))
                state["phase"]="CHILD_EXITED" if state["child_fully_exited"] else "BLOCKED_CHILD_ALIVE"
        else:
            mark_pause()
            state["pause_attempted"]=True
            state["phase"]="PAUSING_RECORDER"
            pause_recorder()
            state["recorder_stopped"]=bool(wait_recorder_stopped())
            if not state["recorder_stopped"]:
                state["phase"]="BLOCKED_RECORDER_NOT_STOPPED"
            elif stop_requested():
                state["phase"]="INTERRUPTED_BEFORE_LAUNCH"
            else:
                state["phase"]="STARTING_CHILD"
                child=launch_child()
                state["child_started"]=True
                state["phase"]="RUNNING_CHILD"
                child_result=supervise_child(child)
                state.update(child_result)
                state["child_fully_exited"]=bool(child_is_stopped(child))
                state["phase"]="CHILD_EXITED" if state["child_fully_exited"] else "BLOCKED_CHILD_ALIVE"
    except BaseException as exc:
        state["phase"]="EXCEPTION"
        state["error_type"]=type(exc).__name__
    finally:
        if state["pause_attempted"] or state["child_started"]:
            if child is not None and not child_is_stopped(child):
                try: stop_child(child)
                except BaseException as exc: state["child_stop_error_type"]=type(exc).__name__
                state["child_fully_exited"]=bool(child_is_stopped(child))
            # Recheck actual old runtime and dynamic descendants after every path;
            # never trust only a prior wait result or stale sidecar PID.
            if state["pause_required"]:
                try: state["recorder_stopped"]=bool(recorder_is_stopped())
                except BaseException as exc:
                    state["recorder_stopped"]=False; state["recorder_check_error_type"]=type(exc).__name__
            try: state["lock_free"] = bool(lock_free_now())
            except BaseException as exc: state["lock_free"]=False; state["lock_check_error_type"]=type(exc).__name__
            try: state["feed_connection_n"] = 0 if no_feed_connections() else None
            except BaseException as exc: state["feed_connection_n"]=None; state["feed_check_error_type"]=type(exc).__name__
            safe=(state["child_fully_exited"] and state["lock_free"] and state["feed_connection_n"]==0
                  and (state["recorder_stopped"] if state["pause_required"] else True))
            if safe:
                try: state["reconciliation"]=reconcile()
                except BaseException as exc: state["reconciliation"]={"status":"UNKNOWN","error_type":type(exc).__name__}
                if state["pause_required"]:
                    state["resume_attempted"]=True
                    try:
                        resumed=resume()
                        state["resume"]=resumed if isinstance(resumed,dict) else {"resumed":bool(resumed)}
                    except BaseException as exc: state["resume"]={"resumed":False,"error_type":type(exc).__name__}
                else:
                    state["resume"]={"resumed":False,"reason":"NO_RECORDER_EXPECTED"}
            else:
                state["phase"]="BLOCKED_RECOVERY_REQUIRED"
    return state


def overall_verdict(lifecycle: dict) -> str:
    if lifecycle.get("pause_attempted") and (not lifecycle.get("recorder_stopped")
            or not lifecycle.get("child_fully_exited") or lifecycle.get("lock_free") is not True
            or lifecycle.get("feed_connection_n")!=0):
        return "BLOCKED_RECOVERY_REQUIRED"
    if not lifecycle.get("pause_attempted"):
        if lifecycle.get("pause_required") is False:
            if (not lifecycle.get("child_started") or not lifecycle.get("child_fully_exited")
                    or lifecycle.get("lock_free") is not True or lifecycle.get("feed_connection_n") != 0):
                return "BLOCKED_RECOVERY_REQUIRED"
        else:
            return "INTERRUPTED_BEFORE_PAUSE" if lifecycle.get("phase")=="INTERRUPTED_BEFORE_PAUSE" else "BLOCKED"
    campaign=lifecycle.get("campaign",{})
    if campaign.get("status") in {"DEGENERATE","UNKNOWN","PARTIAL"}: return campaign["status"]
    if campaign.get("status")!="PASS": return "UNKNOWN"
    if lifecycle.get("child_exit_code")!=0: return "PARTIAL"
    if lifecycle.get("stop_reason") is not None:
        return "UNKNOWN" if lifecycle.get("stop_reason")=="UNKNOWN_STOP" else "PARTIAL"
    if lifecycle.get("reconciliation",{}).get("status")!="PASS":
        return "UNKNOWN"
    if lifecycle.get("pause_required") is not False and lifecycle.get("resume",{}).get("resumed") is not True:
        return "UNKNOWN"
    return "COMPLETE"


def _run(argv: list[str], *, cwd: Path, env: dict, stdout: Path, stderr: Path | None=None) -> int:
    stdout.parent.mkdir(parents=True,exist_ok=True)
    with stdout.open("ab") as out:
        err=stderr.open("ab") if stderr else subprocess.STDOUT
        try: return subprocess.run(argv,cwd=cwd,env=env,stdout=out,stderr=err,check=False).returncode
        finally:
            if stderr and err is not subprocess.STDOUT: err.close()


def _recording_health(pack: Path, out: Path, env: dict) -> dict:
    sys.path.insert(0,str(pack))
    from scripts.liq_wsnet.r046_runpack import health_snapshot
    deadline=time.monotonic()+20.0
    attempts=[]
    while True:
        h=health_snapshot(RECORDER_RUN,lock_path=LOCK)
        attempts.append(h)
        save(out/f"recorder-health-attempt-{len(attempts):02d}.json",h)
        if h.get("recording_health")=="HEALTHY" and h.get("recording_active") is True:
            save(out/"recorder-health.json",h)
            return h
        retryable="stale" in str(h.get("reason","")) and time.monotonic()<deadline
        if not retryable: break
        time.sleep(.25)
    save(out/"recorder-health.json",attempts[-1])
    raise RuntimeError("recorder_health_gate:"+str(attempts[-1].get("reason","UNKNOWN")))


def _verify_recorder_identity(health: dict) -> tuple[int,list[int]]:
    acceptance=read_json(Path(__file__).resolve().parent/"recording-acceptance.json")
    evidence=health.get("evidence",{}); runtime_pid=evidence.get("runtime_pid")
    expected_runtime=acceptance["health"]["evidence"]["runtime_sha256"]
    runtime_path=RECORDER_PACK/"scripts/liq_wsnet/r046_runtime.py"
    if not isinstance(runtime_pid,int) or sha(runtime_path)!=expected_runtime: raise RuntimeError("recorder_runtime_identity")
    argv=proc_argv(runtime_pid)
    if not argv or str(runtime_path) not in argv or str(RECORDER_RUN) not in argv: raise RuntimeError("recorder_pid_argv")
    children=[]
    for pid_text,cmdline in evidence.get("sidecar_cmdlines",{}).items():
        pid=int(pid_text); child_argv=proc_argv(pid)
        statline=Path(f"/proc/{pid}/stat").read_text().split()
        if len(child_argv)<3 or child_argv[0]!=str(RECORDER_PACK/"r040-rust-feed") or "--config" not in child_argv or str(RECORDER_RUN) not in child_argv[child_argv.index("--config")+1]:
            raise RuntimeError("recorder_sidecar_argv")
        if int(statline[3])!=runtime_pid: raise RuntimeError("recorder_sidecar_parent")
        children.append(pid)
    if len(children)!=1 or not evidence.get("global_feed_lock_held"): raise RuntimeError("recorder_lock_owner")
    return runtime_pid,children


def _descendants(root_pid: int) -> set[int]:
    found=set(); pending=[root_pid]
    while pending:
        parent=pending.pop()
        p=Path(f"/proc/{parent}/task/{parent}/children")
        try: children=[int(x) for x in p.read_text().split()]
        except (FileNotFoundError,ProcessLookupError): children=[]
        for child in children:
            if child not in found: found.add(child); pending.append(child)
    return found


def _process_group_alive(pgid: int) -> bool:
    try: os.killpg(pgid,0); return True
    except ProcessLookupError: return False


def _unknown_journal_rows(journal: Path) -> int:
    try: return sum(json.loads(row).get("status")=="UNKNOWN" for row in journal.read_text().splitlines() if row.strip())
    except Exception: return 1


def _supervise_child(child, *, stop_requested, unknown_journal, timeout_seconds=660,
                     graceful_seconds=20, sleep=time.sleep, clock=time.monotonic) -> dict:
    outer_deadline=clock()+timeout_seconds
    work_deadline=outer_deadline-graceful_seconds
    reason=None
    while child.poll() is None and clock()<work_deadline:
        if unknown_journal(): reason="UNKNOWN_STOP"; break
        if stop_requested(): reason="SIGNAL_STOP"; break
        sleep(.2)
    if child.poll() is None and reason is None: reason="OUTER_TIMEOUT"
    if child.poll() is None:
        try: os.killpg(child.pid,signal.SIGINT)
        except ProcessLookupError: pass
    end=min(clock()+graceful_seconds,outer_deadline)
    while (child.poll() is None or _process_group_alive(child.pid)) and clock()<end: sleep(.1)
    exited=child.poll() is not None and not _process_group_alive(child.pid)
    return {"child_exit_code":child.poll(),"child_fully_exited":exited,"stop_reason":reason,
            "unknown_journal_rows":unknown_journal()}


def _resume_recorder(pack: Path, run: Path, duration: int, env: dict, notify: str, run_id: str) -> dict:
    if duration<=0: return {"resumed":False,"reason":"deadline_expired"}
    try:
        if not lock_free() or feed_connections():
            return {"resumed":False,"reason":"prelaunch_lock_or_feed_not_free"}
    except Exception as exc:
        return {"resumed":False,"reason":"prelaunch_ownership_unknown","error_type":type(exc).__name__}
    acceptance=read_json(Path(__file__).resolve().parent/"recording-acceptance.json")
    old_bin=RECORDER_PACK/"r040-rust-feed"
    old_runtime=RECORDER_PACK/"scripts/liq_wsnet/r046_runtime.py"
    if sha(old_bin)!=acceptance["health"]["evidence"]["binary_sha256"] or sha(old_runtime)!=acceptance["health"]["evidence"]["runtime_sha256"]:
        return {"resumed":False,"reason":"accepted_recorder_pack_sha_mismatch"}
    registry=Path(acceptance["health"]["evidence"]["registry_path"])
    out=run/"resumed-recorder-run"
    args=[str(PYTHON),str(old_runtime),"--binary",str(old_bin),"--registry",str(registry),"--out",str(out),"--duration-seconds",str(duration),"--lock-path",str(LOCK)]
    log=(run/"resume-recorder.log").open("ab")
    proc=subprocess.Popen(args,cwd=pack,env=env,stdout=log,stderr=subprocess.STDOUT,start_new_session=True,close_fds=True)
    log.close()
    (run/"resume-runtime.pid").write_text(f"{proc.pid}\n")
    deadline=time.monotonic()+15
    health_doc=run/"resumed-health.json"
    health_log=(run/"resumed-health.stdout").open("ab")
    try:
        while time.monotonic()<deadline:
            if proc.poll() is not None: break
            code=_run([str(PYTHON),"-m","scripts.liq_wsnet.r046_runpack","health","--run-dir",str(out),"--lock",str(LOCK),"--output",str(health_doc),"--watch-seconds","0"],cwd=pack,env=env,stdout=health_log)
            if code==0 and health_doc.is_file():
                h=read_json(health_doc).get("evidence",{})
                conns=feed_connections()
                runtime_pid=h.get("runtime_pid"); sidecars={int(pid) for pid in h.get("sidecar_cmdlines",{})}
                owners=feed_connection_owners(conns)
                runtime_argv=proc_argv(runtime_pid) if isinstance(runtime_pid,int) and _alive(runtime_pid) else []
                dynamic_child_ok=False
                if isinstance(runtime_pid,int) and len(sidecars)==1:
                    child=next(iter(sidecars)); child_argv=proc_argv(child) if _alive(child) else []
                    try:
                        statline=Path(f"/proc/{child}/stat").read_text()
                        parent=int(statline[statline.rfind(")")+2:].split()[1])
                        dynamic_child_ok=(parent==runtime_pid and "--config" in child_argv
                            and str(out) in child_argv[child_argv.index("--config")+1])
                    except (OSError,ValueError,IndexError): pass
                runtime_ok=(str(old_runtime) in runtime_argv and str(out) in runtime_argv
                            and h.get("global_feed_lock_held") is True and dynamic_child_ok)
                if runtime_ok and len(conns)==1 and owners==sidecars:
                    watcher=(run/"resumed-health-watcher.log").open("ab")
                    watch=subprocess.Popen([str(PYTHON),str(Path(__file__).resolve()),"--health-watch","--pack",str(pack),"--health-run-dir",str(out),"--health-output",str(run/"resumed-health-watch.json"),"--health-duration",str(duration),"--lock-path",str(LOCK),"--notify-executable",notify],cwd=pack,env=env,stdout=watch,stderr=subprocess.STDOUT,start_new_session=True,close_fds=True)
                    watcher.close(); (run/"resumed-health-watcher.pid").write_text(f"{watch.pid}\n")
                    _notify(notify,"RECORDER_RESUMED",run_id)
                    return {"resumed":True,"pid":proc.pid,"watcher_pid":watch.pid,"duration_seconds":duration,"run_dir":str(out),"health":h,"feed_connection_n":len(conns)}
            time.sleep(.5)
    finally: health_log.close()
    return {"resumed":False,"pid":proc.pid,"duration_seconds":duration,"run_dir":str(out),"reason":"resume_health_or_unique_feed_gate"}


def recording_health_watch(pack: Path, run_dir: Path, output: Path, lock_path: Path, duration: int,
                           *, interval: float=30.0, sleep=time.sleep, clock=time.monotonic) -> dict:
    """Observe only; keep sampling through transient UNKNOWN states without touching recorder."""
    sys.path.insert(0,str(pack))
    from scripts.liq_wsnet.r046_runpack import health_snapshot
    stop=__import__("threading").Event()
    previous_int=signal.signal(signal.SIGINT,lambda sig,frame:stop.set())
    previous_term=signal.signal(signal.SIGTERM,lambda sig,frame:stop.set())
    deadline=clock()+max(0,duration); samples=[]
    try:
        while not stop.is_set():
            h=health_snapshot(run_dir,lock_path=lock_path)
            sidecars={int(pid) for pid in h.get("evidence",{}).get("sidecar_cmdlines",{})}
            conns=feed_connections(); owners=feed_connection_owners(conns)
            h["feed_connection_n"]=len(conns)
            h["feed_connection_owner_pids"]=sorted(owners)
            h["unique_feed_owner_pass"]=len(conns)==1 and owners==sidecars and len(sidecars)==1
            h["sample_status"]="PASS" if h.get("recording_health")=="HEALTHY" and h.get("recording_active") is True and h.get("evidence",{}).get("global_feed_lock_held") is True and h["unique_feed_owner_pass"] else "UNKNOWN"
            samples.append(h); save(output,{"status":h["sample_status"],"sample_n":len(samples),"latest":h,"samples":samples})
            if clock()>=deadline: break
            sleep(min(interval,max(0,deadline-clock())))
    finally:
        signal.signal(signal.SIGINT,previous_int); signal.signal(signal.SIGTERM,previous_term)
    status=samples[-1]["sample_status"] if samples else "UNKNOWN"
    save(output,{"status":status,"sample_n":len(samples),"latest":samples[-1] if samples else None,
                 "samples":samples,"watch_complete":clock()>=deadline and not stop.is_set(),
                 "watch_stopped_by_signal":stop.is_set()})
    return {"status":status,"sample_n":len(samples),"stopped_by_signal":stop.is_set()}


def reconcile_readonly(pack: Path, run: Path, deadline_epoch: float) -> dict:
    sys.path.insert(0,str(pack))
    from scripts.liq_wsnet.r011_send_prepare import JsonRpcTransport, _strict_hex_int, _validate_receipt
    cfg=read_json(run/"r028-live-config.json"); journal=run/"journal-r046-triggered.jsonl"
    rows=[json.loads(x) for x in journal.read_text().splitlines() if x.strip()]
    route_rows=[r for r in rows if r.get("status")=="ROUTE_RESULT" and r.get("route") in {"rh_official","blockrazor_us"}]
    route_hashes=[str(r.get("result","")).lower() for r in route_rows if isinstance(r.get("result"),str) and r["result"].startswith("0x")]
    duplicate_route_hashes=len(route_hashes)!=len(set(route_hashes))
    hashes={str(r.get("result","")).lower():r for r in route_rows if isinstance(r.get("result"),str) and r["result"].startswith("0x")}
    results_doc=read_json(run/"results-r046-triggered.json") if (run/"results-r046-triggered.json").is_file() else {"results":[]}
    result_rows=results_doc.get("results",[])
    for row in result_rows if isinstance(result_rows,list) else []:
        txh=str(row.get("tx_hash","")).lower()
        if txh: hashes.setdefault(txh,{**row,"result":txh})
    raw_dir=run/"reconciliation-raw"; raw_dir.mkdir(exist_ok=True)
    raw_manifest=[]; counter=0
    def call(route, source, method, params):
        nonlocal counter
        if time.time() >= deadline_epoch:
            raise TimeoutError("readonly reconciliation deadline expired")
        value=transport.call(route,method,params)
        counter+=1; path=raw_dir/f"{counter:03d}-{source}-{method}.json"
        doc={"source":source,"method":method,"params":params,"result":value,
             "source":"configured_independent_rpc"}
        save(path,doc); raw_manifest.append({"path":str(path),"sha256":sha(path),"method":method,"source":source})
        return value
    transport=JsonRpcTransport(timeout=12)
    receipts=[]; unknown=[]; fee_wei=0; seen_nonces=set(); seen_receipts=set()
    if duplicate_route_hashes: unknown.append({"reason":"duplicate_route_result_hash"})
    try:
        for txh,row in sorted(hashes.items(),key=lambda item:(item[1].get("nonce",-1),item[0])):
            nonce=row.get("nonce")
            if len(txh)!=66 or not txh.startswith("0x") or any(c not in "0123456789abcdef" for c in txh[2:]) or type(nonce) is not int or nonce in seen_nonces:
                unknown.append({"tx_hash":txh,"reason":"duplicate_or_invalid_nonce_identity"}); continue
            seen_nonces.add(nonce)
            receipt=call(cfg["canonical_rpc"],"canonical","eth_getTransactionReceipt",[txh])
            tx=call(cfg["canonical_rpc"],"canonical","eth_getTransactionByHash",[txh])
            if not isinstance(receipt,dict) or not isinstance(tx,dict):
                unknown.append({"tx_hash":txh,"reason":"receipt_or_transaction_missing"}); continue
            try:
                _validate_receipt(receipt,txh,cfg["eoa"])
                block_hash=str(receipt["blockHash"]).lower()
                block_number=_strict_hex_int(receipt["blockNumber"],"receipt block number")
                index=_strict_hex_int(receipt["transactionIndex"],"receipt transaction index")
                block=call(cfg["canonical_rpc"],"canonical","eth_getBlockByHash",[block_hash,True])
                number_block=call(cfg["canonical_rpc"],"canonical","eth_getBlockByNumber",[hex(block_number),True])
                txs=block.get("transactions",[]) if isinstance(block,dict) else []
                number_txs=number_block.get("transactions",[]) if isinstance(number_block,dict) else []
                indexed=txs[index] if index<len(txs) else None
                number_indexed=number_txs[index] if index<len(number_txs) else None
                value=_strict_hex_int(tx.get("value","0x0"),"transaction value")
                tx_nonce=_strict_hex_int(tx.get("nonce"),"transaction nonce")
                empty_input=tx.get("input",tx.get("data"))=="0x"
                valid=(str(receipt["transactionHash"]).lower()==txh
                    and str(tx.get("hash","")).lower()==txh
                    and str(tx.get("from","")).lower()==cfg["eoa"].lower()
                    and str(tx.get("to","")).lower()==cfg["eoa"].lower() and value==0 and empty_input
                    and tx_nonce==nonce and _strict_hex_int(receipt["status"],"receipt status")==1
                    and str(tx.get("blockHash","")).lower()==block_hash
                    and _strict_hex_int(tx.get("blockNumber"),"transaction block number")==block_number
                    and _strict_hex_int(tx.get("transactionIndex"),"transaction index")==index
                    and str(block.get("hash","")).lower()==block_hash
                    and _strict_hex_int(block.get("number"),"block number")==block_number
                    and str(number_block.get("hash","")).lower()==block_hash
                    and _strict_hex_int(number_block.get("number"),"number block number")==block_number
                    and isinstance(indexed,dict) and isinstance(number_indexed,dict)
                    and str(indexed.get("hash","")).lower()==txh and str(number_indexed.get("hash","")).lower()==txh
                    and str(indexed.get("blockHash","")).lower()==block_hash
                    and _strict_hex_int(indexed.get("blockNumber"),"indexed block number")==block_number
                    and _strict_hex_int(indexed.get("transactionIndex"),"indexed transaction index")==index
                    and _strict_hex_int(indexed.get("nonce"),"indexed nonce")==nonce
                    and _strict_hex_int(number_indexed.get("nonce"),"number indexed nonce")==nonce
                    and str(indexed.get("from","")).lower()==cfg["eoa"].lower()
                    and str(indexed.get("to","")).lower()==cfg["eoa"].lower()
                    and str(number_indexed.get("blockHash","")).lower()==block_hash
                    and _strict_hex_int(number_indexed.get("blockNumber"),"number indexed block number")==block_number
                    and _strict_hex_int(number_indexed.get("transactionIndex"),"number indexed transaction index")==index
                    and _strict_hex_int(indexed.get("value","0x0"),"indexed value")==0
                    and indexed.get("input",indexed.get("data"))=="0x"
                    and str(number_indexed.get("from","")).lower()==cfg["eoa"].lower()
                    and str(number_indexed.get("to","")).lower()==cfg["eoa"].lower()
                    and _strict_hex_int(number_indexed.get("value","0x0"),"number indexed value")==0
                    and number_indexed.get("input",number_indexed.get("data"))=="0x")
                if not valid:
                    unknown.append({"tx_hash":txh,"nonce":nonce,"reason":"full_receipt_transaction_block_identity_or_zero_input_mismatch"}); continue
                used=_strict_hex_int(receipt["gasUsed"],"gas used")
                l1=_strict_hex_int(receipt["gasUsedForL1"],"gas used for L1")
                price=_strict_hex_int(receipt["effectiveGasPrice"],"effective gas price")
                if used-l1!=21000 or used>int(cfg.get("gas_hard_limit",cfg["gas_limit"])):
                    unknown.append({"tx_hash":txh,"nonce":nonce,"reason":"accepted_r028_l1_gas_or_hard_cap_mismatch"}); continue
                cost=used*price; fee_wei+=cost
                receipts.append({"tx_hash":txh,"nonce":nonce,"receipt_status":1,"block_number":block_number,
                    "block_hash":block_hash,"transaction_index":index,"gas_used":used,"gas_used_for_l1":l1,
                    "effective_gas_price":price,"fee_wei":str(cost),"value_wei":"0","input":"0x",
                    "to":cfg["eoa"],"from":cfg["eoa"]})
                seen_receipts.add(txh)
            except Exception as exc:
                unknown.append({"tx_hash":txh,"nonce":nonce,"reason":"receipt_validation_unknown","error_type":type(exc).__name__})
        before_doc=read_json(run/"preflight/official-readonly-evidence.json")
        before=int(before_doc["official"]["balance"])
        canonical_route=cfg["canonical_rpc"]; official_route=cfg["routes"]["rh_official"]
        canonical_after={
            "chain_id":_strict_hex_int(call(canonical_route,"canonical","eth_chainId",[]),"canonical chain id"),
            "nonce_latest":_strict_hex_int(call(canonical_route,"canonical","eth_getTransactionCount",[cfg["eoa"],"latest"]),"canonical latest"),
            "nonce_pending":_strict_hex_int(call(canonical_route,"canonical","eth_getTransactionCount",[cfg["eoa"],"pending"]),"canonical pending"),
            "balance_wei":_strict_hex_int(call(canonical_route,"canonical","eth_getBalance",[cfg["eoa"],"latest"]),"canonical balance")}
        official_after={
            "chain_id":_strict_hex_int(call(official_route,"official","eth_chainId",[]),"official chain id"),
            "nonce_latest":_strict_hex_int(call(official_route,"official","eth_getTransactionCount",[cfg["eoa"],"latest"]),"official latest"),
            "nonce_pending":_strict_hex_int(call(official_route,"official","eth_getTransactionCount",[cfg["eoa"],"pending"]),"official pending"),
            "balance_wei":_strict_hex_int(call(official_route,"official","eth_getBalance",[cfg["eoa"],"latest"]),"official balance")}
        expected=cfg["starting_nonce"]+len(hashes)
        ordered=sorted(seen_nonces)
        nonce_sequence=(ordered==list(range(cfg["starting_nonce"],cfg["starting_nonce"]+len(ordered))))
        source_equal=official_after==canonical_after and canonical_after["chain_id"]==cfg["chain_id"]
        balance_delta=before-canonical_after["balance_wei"]
        nonce_ok=canonical_after["nonce_latest"]==canonical_after["nonce_pending"]==expected and nonce_sequence
        funding_pass=(not unknown and len(receipts)==len(hashes) and nonce_ok and source_equal and balance_delta==fee_wei)
        raw_input_evidence=[]
        for rel in ("preflight/official-readonly-evidence.json","preflight/canonical-readonly-evidence.json",
                    "preflight/official-eth_chainId.raw.json","preflight/official-eth_getTransactionCount-latest.raw.json",
                    "preflight/official-eth_getTransactionCount-pending.raw.json","preflight/official-eth_getBalance.raw.json",
                    "preflight/canonical-eth_chainId.raw.json","preflight/canonical-eth_getTransactionCount-latest.raw.json",
                    "preflight/canonical-eth_getTransactionCount-pending.raw.json","preflight/canonical-eth_getBalance.raw.json",
                    "preflight/official-eth_gasPrice.raw.json","preflight/official-eth_getBlockByNumber.raw.json"):
            p=run/rel
            if p.is_file(): raw_input_evidence.append({"path":str(p),"sha256":sha(p)})
        raw_manifest_path=run/"reconciliation-raw-manifest.json"
        save(raw_manifest_path,{"responses":raw_manifest,"account_inputs":raw_input_evidence})
        spend_usd_upper=Decimal(fee_wei)/Decimal(10**18)*Decimal(str(cfg["eth_usd_upper_bound"]))
        doc={"status":"PASS" if funding_pass else "UNKNOWN","sender_state":"UNARMED","sent_hash_n":len(hashes),
                 "canonical_receipt_n":len(receipts),"unknown_n":len(unknown),"receipts":receipts,"unknown":unknown,
                 "gas_fee_wei":str(fee_wei),"balance_before_wei":str(before),"balance_after_wei":str(canonical_after["balance_wei"]),
                 "spend_usd_upper":str(spend_usd_upper),
                 "balance_delta_wei":str(balance_delta),"nonce_latest":canonical_after["nonce_latest"],
                 "nonce_pending":canonical_after["nonce_pending"],"expected_nonce":expected,"nonce_sequence":nonce_sequence,
                 "balance_delta_matches_receipt_fee":balance_delta==fee_wei,"official_after":official_after,
                 "canonical_after":canonical_after,"official_canonical_equal":source_equal,
                 "raw_responses":raw_manifest,"account_inputs":raw_input_evidence,
                 "raw_manifest_path":str(raw_manifest_path),"raw_manifest_sha256":sha(raw_manifest_path)}
        save(run/"readonly-canonical-reconciliation.json",doc)
        return doc
    finally:
        for conn in transport.connections.values(): conn.close()

def run_controller(pack: Path, run: Path, notify: str, recorder_deadline: dt.datetime, window: str,
                   carry_source: Path | None=None, carry_source_sha256: str | None=None) -> dict:
    if window not in {"IMMEDIATE", "MARKET"}:
        raise ValueError("campaign window must be IMMEDIATE or MARKET")
    now=dt.datetime.now(dt.timezone.utc)
    if recorder_deadline != RECORDER_DEADLINE:
        raise ValueError("original_recorder_deadline_changed")
    if window=="IMMEDIATE" and now >= RECORDER_DEADLINE:
        raise ValueError("immediate_batch_missed_original_recorder_deadline")
    if window=="MARKET":
        window_start,window_end=CAMPAIGN_WINDOWS[window]
        if not window_start <= now < window_end or now < RECORDER_DEADLINE:
            raise ValueError("market_batch_outside_explicit_utc_window")
    if carry_source is None:
        carry_source=LEDGER_SOURCE
    carry_source=Path(carry_source)
    if carry_source.is_symlink() or not carry_source.is_file():
        raise ValueError("budget carry source must be a regular, non-symlink file")
    carry_real=carry_source.resolve()
    try: carry_parts=carry_real.relative_to(Path("/home/ubuntu/ohio_research")).parts
    except ValueError: carry_parts=()
    if not carry_parts or not carry_parts[0].startswith("r046-"):
        raise ValueError("budget carry source must stay inside an R046 research run directory")
    carry_source_sha=sha(carry_source)
    if carry_source_sha256 is not None and carry_source_sha!=carry_source_sha256:
        raise ValueError("budget carry source SHA does not match explicit operator evidence")
    if window=="IMMEDIATE" and (carry_source.resolve()!=LEDGER_SOURCE.resolve() or carry_source_sha!=LEDGER_SHA):
        raise ValueError("immediate batch must retain the accepted carry-in source unchanged")
    if window=="MARKET" and carry_source.resolve()==LEDGER_SOURCE.resolve():
        raise ValueError("market window requires carry-in extended by the completed immediate journal")
    previous_window_rows=[]
    if window=="MARKET":
        previous_results=carry_source.parent/"results-r046-triggered-immediate.json"
        previous_exit=carry_source.parent/"controller-exit.json"
        previous_journal=carry_source.parent/"journal-r046-triggered.jsonl"
        if previous_results.is_symlink() or not previous_results.is_file() or not previous_exit.is_file():
            raise ValueError("market_requires_preserved_immediate_results_and_exit_evidence")
        previous_doc=read_json(previous_results)
        previous_window_rows=previous_doc.get("results",[])
        previous_status=read_json(previous_exit).get("status")
        if previous_status!="COMPLETE" or campaign_verdict(0,previous_doc,0,pack)["status"]!="PASS":
            raise ValueError("market_requires_complete_immediate_batch_evidence")
        if previous_journal.is_symlink() or not previous_journal.is_file() or not carry_includes_completed_batch(carry_source,previous_journal):
            raise ValueError("market_budget_carry_does_not_include_completed_immediate_journal")
    env={"PATH":"/usr/local/bin:/usr/bin:/bin","PYTHONPATH":str(pack),"PYTHONDONTWRITEBYTECODE":"1"}
    run.mkdir(parents=True,exist_ok=False)
    lock_file=run/"controller.lock"
    lock_fd=os.open(lock_file,os.O_CREAT|os.O_EXCL|os.O_RDWR,0o600)
    fcntl.flock(lock_fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
    (run/"controller.pid").write_text(f"{os.getpid()}\n")
    guard_log=(run/"controller-guard.log").open("ab")
    guard=subprocess.Popen([str(PYTHON),str(Path(__file__).resolve()),"--guard-parent",str(os.getpid()),
                            "--guard-run",str(run),"--notify-executable",notify],cwd=pack,env=env,
                           stdout=guard_log,stderr=subprocess.STDOUT,start_new_session=True,close_fds=True)
    guard_log.close(); (run/"controller-guard.pid").write_text(f"{guard.pid}\n")
    cfg_path=run/"r028-live-config.json"
    cfg=read_json(pack/"r028-live-config.template.json")
    cfg["rust_sidecar_socket"]=str(run/"feed.sock")
    cfg["rust_sidecar_runtime_config"]=str(run/"sidecar-runtime.json")
    cfg["rust_sidecar_log"]=str(run/"sidecar.log")
    cfg["rust_sidecar_binary"]=str(pack/"bin/r040-rust-feed")
    cfg["rust_sidecar_registry"]=str(pack/"registry.json")
    cfg["rust_sidecar_lock_path"]=str(LOCK)
    cfg["target_pool_evidence_path"]=str(pack/"target-pool-evidence.json")
    cfg["target_pool_evidence_sha256"]=sha(pack/"target-pool-evidence.json")
    save(cfg_path,cfg); (run/"budget-ledger.json").write_bytes(carry_source.read_bytes())
    save(run/"budget-carry-source.json",{"path":str(carry_source),"sha256":carry_source_sha,
         "window":window,"carries_completed_immediate":window=="MARKET"})
    (run/"target-pool-evidence.json").write_bytes((pack/"target-pool-evidence.json").read_bytes())
    journal=run/"journal-r046-triggered.jsonl"; journal.touch(mode=0o600)
    pre=run/"preflight"; pre.mkdir()
    gate_deadline=CAMPAIGN_WINDOWS[window][1] if window=="MARKET" else RECORDER_DEADLINE
    helper=[str(PYTHON),str(pack/"scripts/liq_wsnet/r046_refresh_preflight.py"),"--config",str(cfg_path),"--evidence-dir",str(pre),
            "--deadline-utc",gate_deadline.isoformat()]
    refresh_code=_run(helper,cwd=pack,env=env,stdout=pre/"refresh.stdout")
    proof=run/"preflight-proof.json"
    preflight_args=[str(PYTHON),str(pack/"scripts/liq_wsnet/r028_trigger_runner.py"),"--live","--ack-live-risk",
       "--accepted-runner-sha256",RUNNER_SHA,"--config",str(cfg_path),"--preflight-only","--preflight-output",str(proof),
       "--deadline-utc",gate_deadline.isoformat()]
    preflight_code=_run(preflight_args,cwd=pack,env=env,stdout=pre/"runner-preflight.stdout") if refresh_code==0 else 2
    if preflight_code==0:
        # The copy in the run dir is independent and is passed to the accepted validator.
        (run/"preflight-proof.json").write_bytes(proof.read_bytes())
        (run/"preflight"/"preflight-proof.json").write_bytes(proof.read_bytes())
    gates={"manifest":verify_manifest(pack),"refresh_exit_zero":refresh_code==0,"preflight_exit_zero":preflight_code==0}
    try:
        if preflight_code==0:
            gates["evidence"]=validate_evidence(pack,run,carry_source_sha)
            if window=="IMMEDIATE":
                health=_recording_health(pack,run,env)
                runtime_pid,sidecars=_verify_recorder_identity(health)
                connections=feed_connections()
                evidence=health.get("evidence",{})
                feed_pids=set()
                for line in connections:
                    for pid in sidecars:
                        if f"pid={pid}," in line: feed_pids.add(pid)
                gates["recorder"]={"healthy":health.get("recording_health")=="HEALTHY" and health.get("recording_active") is True,
                     "runtime_pid":runtime_pid,"sidecar_pids":sidecars,"feed_connection_n":len(connections),
                     "feed_connections_owned":len(feed_pids)==len(connections)==1,
                     "lock_held":evidence.get("global_feed_lock_held") is True,
                     "lock_owner_pids":evidence.get("lock_owner_candidate_pids"),
                     "watcher_state":{str(pid):_alive(pid) for pid in WATCHER_PIDS}}
            else:
                connections=feed_connections()
                gates["exclusive_slot"]={"checks":{"lock_free":lock_free(),
                     "no_existing_feed_connection":len(connections)==0},"feed_connection_n":len(connections)}
        else:
            gates["evidence"]={"checks":{"evidence":False},"errors":["preflight_not_pass"]}
    except Exception as exc:
        gates["readiness_error"]=type(exc).__name__
    check_values=[]
    for section in gates.values():
        if isinstance(section,dict) and isinstance(section.get("checks"),dict): check_values.extend(section["checks"].values())
        if isinstance(section,dict) and "healthy" in section: check_values.append(section.get("healthy") and section.get("feed_connection_n")==1 and section.get("feed_connections_owned") and section.get("lock_held"))
    ready=bool(check_values) and all(bool(x) for x in check_values) and "readiness_error" not in gates
    gate_doc={"status":"READY" if ready else "BLOCKED","checks":gates,"ready":ready,"pause_attempted":False,
              "generated_utc":dt.datetime.now(dt.timezone.utc).isoformat()}
    save(run/"controller-preflight.json",gate_doc)
    if not preflight_allows_pause(gate_doc):
        _notify(notify,"PREFLIGHT_BLOCKED",run.name)
        save(run/"controller-exit.json",{"status":"BLOCKED","pause_attempted":False,"gates":gates})
        return gate_doc
    runtime_pid=gates["recorder"]["runtime_pid"] if window=="IMMEDIATE" else None
    initial_sidecars=set(gates["recorder"]["sidecar_pids"]) if window=="IMMEDIATE" else set()
    stop=__import__("threading").Event()
    old_int=signal.signal(signal.SIGINT,lambda sig,frame:stop.set())
    old_term=signal.signal(signal.SIGTERM,lambda sig,frame:stop.set())
    pause_start=None
    results=run/f"results-r046-triggered-{window.lower()}.json"
    results.write_text('{"results":[]}\n')
    save(run/"planned-gap.json",{"start_utc":None,"end_utc":None,"pause_elapsed_seconds":None})

    def old_recorder_stopped():
        if window!="IMMEDIATE": return True
        descendants=_descendants(runtime_pid) if _alive(runtime_pid) else set()
        remaining=(initial_sidecars|descendants)
        return not _alive(runtime_pid) and not any(_alive(pid) for pid in remaining) and lock_free() and not feed_connections()

    def wait_old_stopped():
        end=time.monotonic()+20
        while time.monotonic()<end:
            if old_recorder_stopped(): return True
            time.sleep(.1)
        return False

    def mark_pause():
        nonlocal pause_start
        pause_start=dt.datetime.now(dt.timezone.utc)
        save(run/"planned-pause.json",{"planned":True,"runtime_pid":runtime_pid,
             "initial_sidecars":sorted(initial_sidecars),"start_utc":pause_start.isoformat()})
        _notify(notify,"RECORDER_PAUSE_PLANNED",run.name)

    def pause_old_recorder():
        if window!="IMMEDIATE": raise RuntimeError("market_window_must_not_pause_recorder")
        argv=proc_argv(runtime_pid)
        if len(argv)<3 or argv[1]!=str(RECORDER_PACK/"scripts/liq_wsnet/r046_runtime.py") or str(RECORDER_RUN) not in argv:
            raise RuntimeError("owned_recorder_argv_changed_before_pause")
        os.kill(runtime_pid,signal.SIGINT)

    def launch_child():
        seed=random.SystemRandom().randrange(0,2**63)
        save(run/"seed.json",{"seed":seed,"window":window,"generated_utc":dt.datetime.now(dt.timezone.utc).isoformat(),"runner_sha256":RUNNER_SHA})
        run_id="r046-"+window.lower()+"-"+dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        args=[str(PYTHON),str(pack/"scripts/liq_wsnet/r028_trigger_runner.py"),"--live","--ack-live-risk",
          "--accepted-runner-sha256",RUNNER_SHA,"--config",str(cfg_path),"--preflight-proof",str(proof),
          "--budget-ledger",str(run/"budget-ledger.json"),"--target-pool-evidence",str(pack/"target-pool-evidence.json"),
          "--journal",str(journal),"--results-output",str(results),"--task-run-id",run_id,
          "--max-triggers","50","--r046-triggered-probe","--seed",str(seed)]
        args.extend(["--r046-window",window])
        save(run/"live-command.json",{"argv":args,"runner_sha256":RUNNER_SHA,"max_triggers":50,
             "seed":seed,"window":window,"outer_timeout_seconds":660})
        out=(run/"live.stdout").open("ab"); err=(run/"live.stderr").open("ab")
        try:
            child=subprocess.Popen(args,cwd=pack,env={**env,"RUST_FEED_URL":"wss://feed.mainnet.chain.robinhood.com"},
                stdout=out,stderr=err,start_new_session=True,close_fds=True)
        finally: out.close(); err.close()
        save(run/"live-start.json",{"pid":child.pid,"utc":dt.datetime.now(dt.timezone.utc).isoformat(),"runner_sha256":RUNNER_SHA})
        return child

    def supervise(child):
        result=_supervise_child(child,stop_requested=stop.is_set,unknown_journal=lambda:_unknown_journal_rows(journal)>0)
        result["campaign"]=campaign_verdict(result.get("child_exit_code"),read_json(results) if results.is_file() else None,
                                              _unknown_journal_rows(journal),pack,window=window,
                                              previous_window_rows=previous_window_rows)
        save(run/"campaign-verdict.json",result["campaign"])
        return result

    def child_stopped(child):
        return child.poll() is not None and not _process_group_alive(child.pid)

    def stop_child(child):
        try: os.killpg(child.pid,signal.SIGINT)
        except ProcessLookupError: pass
        end=time.monotonic()+20
        while time.monotonic()<end and not child_stopped(child): time.sleep(.1)

    def reconcile(): return reconcile_readonly(pack,run,gate_deadline.timestamp())
    def resume():
        if window!="IMMEDIATE": return {"resumed":False,"reason":"NO_RECORDER_EXPECTED"}
        now=dt.datetime.now(dt.timezone.utc)
        duration=max(0,int((recorder_deadline-now).total_seconds()))
        return _resume_recorder(pack,run,duration,env,notify,run.name)

    try:
        lifecycle=controller_lifecycle(stop_requested=stop.is_set,pause_recorder=pause_old_recorder,
            wait_recorder_stopped=wait_old_stopped,recorder_is_stopped=wait_old_stopped,
            mark_pause=mark_pause,launch_child=launch_child,supervise_child=supervise,
            child_is_stopped=child_stopped,stop_child=stop_child,
            lock_free_now=lock_free,no_feed_connections=lambda:not feed_connections(),
            reconcile=reconcile,resume=resume,pause_required=(window=="IMMEDIATE"))
    finally:
        signal.signal(signal.SIGINT,old_int); signal.signal(signal.SIGTERM,old_term)
    if "campaign" not in lifecycle:
        lifecycle["campaign"]=campaign_verdict(lifecycle.get("child_exit_code"),read_json(results),
                                               _unknown_journal_rows(journal),pack)
    ended=dt.datetime.now(dt.timezone.utc)
    gap={"start_utc":pause_start.isoformat() if pause_start else None,"end_utc":ended.isoformat() if pause_start else None,
         "pause_elapsed_seconds":(ended-pause_start).total_seconds() if pause_start else None}
    save(run/"planned-gap.json",gap)
    save(run/"planned-pause-report.json",{"planned_pause_recorded":pause_start is not None,
         "pause_elapsed_seconds":gap["pause_elapsed_seconds"],"old_watcher_pids_observed":{str(pid):_alive(pid) for pid in WATCHER_PIDS},
         "root_observer_state":"see root-local R046 watcher PID/guard evidence"})
    campaign=lifecycle.get("campaign",{}); reconciliation=lifecycle.get("reconciliation",{})
    overall=overall_verdict(lifecycle)
    exit_doc={"status":overall,"phase":lifecycle.get("phase"),"pause_attempted":lifecycle.get("pause_attempted"),
        "child_started":lifecycle.get("child_started"),"child_exit_code":lifecycle.get("child_exit_code"),
        "campaign":campaign,"reconciliation":reconciliation,"resume":lifecycle.get("resume"),
        "lifecycle":lifecycle,"planned_gap":gap}
    save(run/"controller-exit.json",exit_doc); _notify(notify,"CONTROLLER_"+overall,run.name)
    return exit_doc


def main() -> int:
    parser=argparse.ArgumentParser()
    parser.add_argument("--pack",type=Path)
    parser.add_argument("--run",type=Path)
    parser.add_argument("--notify-executable",required=True)
    parser.add_argument("--recorder-deadline",default=RECORDER_DEADLINE.isoformat())
    parser.add_argument("--window",choices=("IMMEDIATE","MARKET"))
    parser.add_argument("--carry-source",type=Path)
    parser.add_argument("--carry-source-sha256")
    parser.add_argument("--guard-parent",type=int)
    parser.add_argument("--guard-run",type=Path)
    parser.add_argument("--health-watch",action="store_true")
    parser.add_argument("--health-run-dir",type=Path)
    parser.add_argument("--health-output",type=Path)
    parser.add_argument("--health-duration",type=int)
    parser.add_argument("--lock-path",type=Path)
    args=parser.parse_args()
    if not args.notify_executable.startswith("/"): parser.error("notify executable must be absolute")
    if args.health_watch:
        if args.pack is None or args.health_run_dir is None or args.health_output is None or args.health_duration is None or args.lock_path is None:
            parser.error("health-watch requires pack, health run/output, duration, and lock path")
        result=recording_health_watch(args.pack.resolve(),args.health_run_dir,args.health_output,args.lock_path,args.health_duration)
        print(json.dumps(result,sort_keys=True)); return 0 if result["status"]=="PASS" else 2
    if args.guard_parent is not None:
        if args.guard_run is None: parser.error("guard mode requires --guard-run")
        report=controller_guard(args.guard_parent,args.guard_run,args.notify_executable)
        print(json.dumps(report,sort_keys=True)); return 0
    if args.pack is None or args.run is None: parser.error("controller mode requires --pack and --run")
    if args.window is None: parser.error("controller mode requires explicit --window IMMEDIATE|MARKET")
    if args.window=="MARKET" and (args.carry_source is None or not args.carry_source_sha256):
        parser.error("MARKET requires the completed IMMEDIATE cumulative carry source and SHA256")
    if not str(args.run).startswith("/home/ubuntu/ohio_research/r046-trigger-"): parser.error("run path outside authorized staging prefix")
    deadline=dt.datetime.fromisoformat(args.recorder_deadline.replace("Z","+00:00"))
    if deadline!=RECORDER_DEADLINE: parser.error("--recorder-deadline must equal original deadline 2026-10-12T09:06:33.928397Z")
    if args.window=="IMMEDIATE" and dt.datetime.now(dt.timezone.utc)>=deadline:
        parser.error("original recorder deadline has passed; immediate batch cannot pause recorder")
    result=run_controller(args.pack.resolve(),args.run,args.notify_executable,deadline,args.window,
                          args.carry_source,args.carry_source_sha256)
    print(json.dumps(result,sort_keys=True))
    return 0 if result.get("status")=="COMPLETE" else 2

if __name__=="__main__": raise SystemExit(main())
