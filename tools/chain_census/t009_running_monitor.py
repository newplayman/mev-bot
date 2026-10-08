#!/usr/bin/env python3
"""Bounded, read-only T009 monitor. Remote execution requires parent SHA acceptance."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shlex
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

MAX_RETURN = 32 * 1024
MAX_LINE = 1024 * 1024
MAX_PERIOD_SECONDS = 40 * 60
MAX_CYCLES = MAX_PERIOD_SECONDS // 60 + 1
EXPECTED_RUN = "/data/census_work/T009_restartwindow_20261008T201530Z/run"
DEFAULT_PIDS = (633219, 633222, 633238, 633239, 633253, 633257)
OWNER_PID = 633219
APPROVED_IDENTITY_SHA256 = "4aee4cbe3c2b8783dc9a187bb2f0b9efd498eac0c8f01aed0d3255332eb65111"
STATE_FILES = (
    "owner_state.json", "gate_readiness.json", "gate_pids.json",
    "gate_final.json", "health.json",
)

# One bounded remote invocation returns the clock interval, guard probes,
# approved process identities, and state-file bytes from the same observation.
NODE_ATOMIC_PREFLIGHT_CODE = r'''import json, os, sys, time, subprocess
MAX=32768
STATE_MAX=4096
run=sys.argv[1]
pids=json.loads(sys.argv[2])
proc_root=sys.argv[3]
out={"nodeclock":{},"p4":None,"root_usage_percent":None,"processes":{},"states":{},"log_tail":None}
out["nodeclock"]["read_start_epoch"]=time.time()
out["nodeclock"]["read_start_monotonic"]=time.monotonic()
try:
 p=subprocess.run(["df","-P","/"],capture_output=True,text=True,timeout=3,check=False)
 out["df"]={"rc":p.returncode,"stdout":p.stdout[:1024]}
 if p.returncode==0:
  cols=p.stdout.splitlines()[-1].split()
  out["root_usage_percent"]=float(cols[4].rstrip("%"))
except Exception as e: out["df"]={"error":type(e).__name__}
try: os.stat("/data/census_work/P4_WINDOW"); out["p4"]=True
except FileNotFoundError: out["p4"]=False
except Exception: out["p4"]=None
try: out["boot_id"]=open(os.path.join(proc_root,"sys/kernel/random/boot_id")).read().strip()
except Exception: out["boot_id"]=None
try: out["boot_time_epoch"]=int([x.split()[1] for x in open(os.path.join(proc_root,"stat")) if x.startswith("btime ")][0])
except Exception: out["boot_time_epoch"]=None
for pid in pids:
 d={"pid":pid,"running":False}
 try:
  proc_pid=os.path.join(proc_root,str(pid))
  raw=open(os.path.join(proc_pid,"stat")).read(); tail=raw[raw.rfind(")")+2:].split()
  d.update({"running":True,"start_ticks":int(tail[19]),"exe":os.readlink(os.path.join(proc_pid,"exe")),"cwd":os.readlink(os.path.join(proc_pid,"cwd")),"full_argv":[x.decode(errors="replace") for x in open(os.path.join(proc_pid,"cmdline"),"rb").read().split(b"\0") if x]})
 except FileNotFoundError: pass
 except Exception as e: d["error"]=type(e).__name__
 out["processes"][str(pid)]=d
for name in ("owner_state.json","gate_readiness.json","gate_pids.json","gate_final.json","health.json"):
 path=os.path.join(run,name)
 try:
  b=open(path,"rb").read(STATE_MAX+1)
  if len(b)>STATE_MAX: out["states"][name]={"status":"OVER_LIMIT"}
  else:
   try: out["states"][name]={"status":"OK","value":json.loads(b)}
   except Exception: out["states"][name]={"status":"PARSE_ERROR"}
 except FileNotFoundError: out["states"][name]={"status":"MISSING"}
 except Exception as e: out["states"][name]={"status":"READ_ERROR","error":type(e).__name__}
try:
 f=open(os.path.join(run,"node_log_flags.log"),"rb"); f.seek(0,2); f.seek(max(0,f.tell()-8192)); b=f.read(8192); f.close()
 out["log_tail"]=b[-8192:].decode(errors="replace")
except FileNotFoundError: out["log_tail"]=None
except Exception: out["log_tail"]="READ_ERROR"
out["nodeclock"]["read_end_monotonic"]=time.monotonic()
out["nodeclock"]["read_end_epoch"]=time.time()
raw=json.dumps(out,separators=(",",":"),ensure_ascii=False).encode()
if len(raw)>MAX: print(json.dumps({"status":"OVER_RETURN_LIMIT","response_bytes":len(raw)})); sys.exit(23)
sys.stdout.buffer.write(raw)
'''


# Sent to the remote host on SSH stdin. The remote command is fixed POSIX shell
# syntax; no Python source, path or other untrusted value is interpolated into it.
NODE_STREAMING_SUMMARIZER_CODE = r'''import json, os, sys, time, math
MAX=32768
MAX_LINE=1048576
run=sys.argv[1]
files={
 "runtime_evidence":os.path.join(run,"collector","runtime_evidence.jsonl"),
 "evaluations":os.path.join(run,"collector","evaluations.jsonl"),
 "api_polls":os.path.join(run,"collector","api_poll_evidence.jsonl"),
 "sampling_gaps":os.path.join(run,"collector","sampling_gaps.jsonl"),
}
stats={k:{"status":"Unknown","size_before":None,"size_after":None,"bytes_scanned":0,
 "lines":0,"parse_errors":0,"partial_lines":0,"read_error":None} for k in files}
runtime={"head_count":0,"footer_count":0,"complete_footers_count":0,"incomplete_footers_count":0,
 "continuity_intact":None,"gap_count":None,"sampling_gaps_count":0,"runtime_sampling_gap_events":0,"gap_samples":[],"consecutive_blocks_count":0,
 "first_canonical_footer":None,"last_canonical_footer":None,"consumer_lag_stats":{"n":0,"min":None,"max":None,"mean":None},
 "block_delay_stats":{"n":0,"min":None,"max":None,"mean":None}}
api={"total_api_polls":0,"http_status_counts":{},"empty_responses_count":0,"nonempty_responses_count":0,
 "unique_orders_count":0,"poll_recv_epoch_first":None,"poll_recv_epoch_last":None,"poll_interval_stats":{"n":0,"mean":None}}
evs={"total_evaluations":0,"eval_unique_orders_count":0,"gross_positive_count":0,"gross_negative_count":0,"gross_unknown_count":0,
 "gas_unmeasured_count":0,"gas_status_unknown_count":0,"net_measured_count":0,"two_hop_count":0,"other_route_count":0,"route_unknown_count":0,
 "evaluation_epoch_first":None,"evaluation_epoch_last":None,"quote_completed_epoch_first":None,"quote_completed_epoch_last":None,"quote_duration_ms_min":None,"quote_duration_ms_max":None,"quote_duration_ms_sum":0.0,"quote_duration_ms_n":0}
orders=set(); eval_orders=set(); lags=[None,None,0.0,0]; delays=[None,None,0.0,0]
gap_count=0; prev_bn=None; continuity=True; consecutive=0; intervals={"n":0,"sum":0.0}
start=time.time(); complete=True
def add_range(acc,x):
 try: x=float(x)
 except (TypeError,ValueError): return False
 if not math.isfinite(x): return False
 acc[0]=x if acc[0] is None else min(acc[0],x); acc[1]=x if acc[1] is None else max(acc[1],x); acc[2]+=x; acc[3]+=1
 return True
def read_jsonl(name,path,consume):
 global complete
 s=stats[name]
 try:
  before_stat=os.stat(path); before=before_stat.st_size; s["size_before"]=before; s["status"]="OK"
 except FileNotFoundError:
  s["status"]="MISSING"; complete=False; return
 except OSError as e:
  s["status"]="READ_ERROR"; s["read_error"]=type(e).__name__; complete=False; return
 remaining=before
 try:
  with open(path,"rb",buffering=0) as f:
   while remaining>0:
    raw=f.readline(min(remaining,MAX_LINE+1));
    if not raw: break
    n=len(raw); remaining-=n; s["bytes_scanned"]+=n
    if n>MAX_LINE:
     s["parse_errors"]+=1; s["status"]="OVERSIZE_LINE"; complete=False; break
    if not raw.endswith(b"\n"):
     s["partial_lines"]+=1; s["status"]="PARTIAL_LINE"; complete=False
    s["lines"]+=1
    try:
     item=json.loads(raw)
     if not isinstance(item,dict): raise ValueError("jsonl row must be object")
    except Exception:
     s["parse_errors"]+=1; s["status"]="PARSE_ERROR"; complete=False; continue
    try: consume(item)
    except Exception as e:
     s["parse_errors"]+=1; s["status"]="PARSE_ERROR"; s["read_error"]=type(e).__name__; complete=False
   if s["partial_lines"] and s["status"]=="PARSE_ERROR": s["status"]="PARTIAL_LINE"
 except OSError as e:
  s["status"]="READ_ERROR"; s["read_error"]=type(e).__name__; complete=False
 try:
  after_stat=os.stat(path); after=after_stat.st_size; s["size_after"]=after
  if (after!=before or after_stat.st_mtime_ns!=before_stat.st_mtime_ns or after_stat.st_ctime_ns!=before_stat.st_ctime_ns or after_stat.st_ino!=before_stat.st_ino): s["status"]="CHANGED_DURING_SCAN"; complete=False
 except OSError as e:
  s["status"]="READ_ERROR"; s["read_error"]=type(e).__name__; complete=False
 if s["bytes_scanned"]!=before and s["status"]=="OK": s["status"]="SHORT_READ"; complete=False

def runtime_row(x):
 global prev_bn,continuity,consecutive,gap_count
 if x.get("type")=="head": runtime["head_count"]+=1
 elif x.get("type")=="sampling_gap":
  runtime["runtime_sampling_gap_events"]+=1
  if len(runtime["gap_samples"])<5: runtime["gap_samples"].append({"reason":x.get("reason"),"block_number":x.get("block_number")})
 elif x.get("type")=="block_footer":
  runtime["footer_count"]+=1
  if x.get("complete") is True and x.get("status")=="COMPLETE":
   runtime["complete_footers_count"]+=1; bn=x.get("block_number")
   if not isinstance(bn,int) or not isinstance(x.get("block_hash"),str) or not x.get("block_hash") or x.get("epoch") is None:
    raise ValueError("canonical footer missing block identity or epoch")
   if not math.isfinite(float(x["epoch"])): raise ValueError("canonical footer epoch is not finite")
   foot={k:x.get(k) for k in ("block_number","block_hash","epoch","block_timestamp","consumer_lag_s")}
   if runtime["first_canonical_footer"] is None:
    runtime["first_canonical_footer"]=foot; consecutive=1
   elif isinstance(bn,int) and isinstance(prev_bn,int):
    if bn==prev_bn+1:
     if continuity: consecutive+=1
    else:
     continuity=False; gap_count+=max(0,bn-prev_bn-1)
     if len(runtime["gap_samples"])<5: runtime["gap_samples"].append({"reason":"canonical_block_number_gap","from":prev_bn,"to":bn,"missing":max(0,bn-prev_bn-1)})
   else: continuity=False
   prev_bn=bn; runtime["last_canonical_footer"]=foot
   add_range(lags,x.get("consumer_lag_s"))
   if x.get("epoch") is not None and x.get("block_timestamp") is not None:
    try: add_range(delays,float(x["epoch"])-float(x["block_timestamp"]))
    except (TypeError,ValueError): pass
  else: runtime["incomplete_footers_count"]+=1
def api_row(p):
 api["total_api_polls"]+=1; m=p.get("metadata") or {}; st=m.get("http_status")
 if st is not None: api["http_status_counts"][str(st)]=api["http_status_counts"].get(str(st),0)+1
 if m.get("order_count")==0: api["empty_responses_count"]+=1
 else: api["nonempty_responses_count"]+=1
 for o in m.get("order_summaries") or []:
  h=o.get("order_hash")
  if h: orders.add(str(h))
 rec=p.get("received_epoch")
 if rec is not None:
  rec=float(rec)
  if not math.isfinite(rec): raise ValueError("received_epoch is not finite")
  if api["poll_recv_epoch_first"] is None: api["poll_recv_epoch_first"]=rec
  if api["poll_recv_epoch_last"] is not None:
   intervals["sum"]+=rec-api["poll_recv_epoch_last"]; intervals["n"]+=1
  api["poll_recv_epoch_last"]=rec
def eval_row(e):
 evs["total_evaluations"]+=1; h=e.get("order_hash")
 if h: eval_orders.add(str(h))
 eval_epoch=e.get("evaluation_node_epoch")
 if eval_epoch is not None:
  eval_epoch=float(eval_epoch)
  if not math.isfinite(eval_epoch): raise ValueError("evaluation_node_epoch is not finite")
  if evs["evaluation_epoch_first"] is None: evs["evaluation_epoch_first"]=eval_epoch
  evs["evaluation_epoch_last"]=eval_epoch
 quote_epoch=e.get("quote_completed_timestamp")
 if quote_epoch is not None:
  quote_epoch=float(quote_epoch)
  if not math.isfinite(quote_epoch): raise ValueError("quote_completed_timestamp is not finite")
  if evs["quote_completed_epoch_first"] is None: evs["quote_completed_epoch_first"]=quote_epoch
  evs["quote_completed_epoch_last"]=quote_epoch
 duration=e.get("quote_calc_duration_ms")
 if duration is not None:
  duration=float(duration)
  if not math.isfinite(duration): raise ValueError("quote duration is not finite")
  evs["quote_duration_ms_min"]=duration if evs["quote_duration_ms_min"] is None else min(evs["quote_duration_ms_min"],duration)
  evs["quote_duration_ms_max"]=duration if evs["quote_duration_ms_max"] is None else max(evs["quote_duration_ms_max"],duration)
  evs["quote_duration_ms_sum"]+=duration; evs["quote_duration_ms_n"]+=1
 if e.get("is_gross_positive") is True: evs["gross_positive_count"]+=1
 elif e.get("is_gross_positive") is False: evs["gross_negative_count"]+=1
 else: evs["gross_unknown_count"]+=1
 if e.get("gas_status")=="GAS_UNMEASURED": evs["gas_unmeasured_count"]+=1
 elif e.get("gas_status") is None: evs["gas_status_unknown_count"]+=1
 if e.get("net_profit_status")!="UNMEASURED_NO_CALLBACK_EXACTCALL" and e.get("net_profit_raw") is not None: evs["net_measured_count"]+=1
 if e.get("route_used")=="TWO_HOP": evs["two_hop_count"]+=1
 elif e.get("route_used") is None: evs["route_unknown_count"]+=1
 else: evs["other_route_count"]+=1
read_jsonl("runtime_evidence",files["runtime_evidence"],runtime_row)
read_jsonl("sampling_gaps",files["sampling_gaps"],lambda x: runtime.__setitem__("sampling_gaps_count",runtime["sampling_gaps_count"]+1))
read_jsonl("api_polls",files["api_polls"],api_row)
read_jsonl("evaluations",files["evaluations"],eval_row)
runtime["gap_count"]=gap_count; runtime["continuity_intact"]=continuity and runtime["complete_footers_count"]>0
runtime["consecutive_blocks_count"]=consecutive
for acc,key in ((lags,"consumer_lag_stats"),(delays,"block_delay_stats")):
 n=acc[3]
 runtime[key]={"n":n,"min":acc[0],"max":acc[1],"mean":(acc[2]/n if n else None)}
api["unique_orders_count"]=len(orders); evs["eval_unique_orders_count"]=len(eval_orders)
evs["quote_duration_ms_mean"]=evs["quote_duration_ms_sum"]/evs["quote_duration_ms_n"] if evs["quote_duration_ms_n"] else None
api["poll_interval_stats"]={"n":intervals["n"],"mean":(intervals["sum"]/intervals["n"] if intervals["n"] else None)}
end=time.time()
out={"scan_started_epoch":start,"scanend_epoch":end,"scan_complete":complete,
 "files":stats,"file_sizes_bytes":{k:v["size_after"] for k,v in stats.items()},
 "partial_lines":{k:v["partial_lines"] for k,v in stats.items()},"runtime":runtime,"api":api,"evaluations":evs}
raw=json.dumps(out,separators=(",",":"),ensure_ascii=False).encode()
if len(raw)>MAX:
 out["serialization_status"]="SUMMARY_TOO_LARGE"; out["scan_complete"]=False; out["runtime"]["gap_samples"]=[]
 raw=json.dumps(out,separators=(",",":"),ensure_ascii=False).encode()
if len(raw)>MAX: raw=b'{"serialization_status":"SUMMARY_TOO_LARGE","scan_complete":false}'
sys.stdout.buffer.write(raw)
'''


def _source_sha() -> str:
    return hashlib.sha256(Path(__file__).read_bytes()).hexdigest()


def helper_sha() -> str:
    payload=NODE_STREAMING_SUMMARIZER_CODE.encode()+b"\0"+NODE_ATOMIC_PREFLIGHT_CODE.encode()
    return hashlib.sha256(payload).hexdigest()


def valid_run_path(value: str) -> bool:
    parts=Path(value).parts
    return (Path(value).is_absolute() and str(Path(value))==value and ".." not in parts
            and len(parts)==5 and parts[:3]==("/", "data", "census_work")
            and re.fullmatch(r"T009_[A-Za-z0-9._-]+",parts[3]) is not None and parts[4]=="run")


class T009RunningMonitor:
    def __init__(self, worktree_root: Path, artifacts_dir: Path,
                 ssh_host: str = "18.191.158.48", ssh_user: str = "ubuntu",
                 ssh_key: Path = Path("/Users/bendu/.ssh/aws-rh.pem"),
                 remote_run_dir: str = EXPECTED_RUN,
                 target_pids: tuple[int, ...] = DEFAULT_PIDS,
                 owner_pid: int = OWNER_PID, target_valid_seconds: float = 11100.0,
                 cycle_seconds: int = 60, max_runtime_seconds: int = MAX_PERIOD_SECONDS,
                 acceptance_file: Path | None = None,
                 runner: Callable[..., Any] = subprocess.run,
                 sleeper: Callable[[float], None] = time.sleep):
        self.worktree_root=Path(worktree_root).resolve(); self.artifacts_dir=Path(artifacts_dir)
        self.ssh_host=ssh_host; self.ssh_user=ssh_user; self.ssh_key=Path(ssh_key)
        self.remote_run_dir=remote_run_dir; self.target_pids=tuple(int(p) for p in target_pids)
        self.owner_pid=int(owner_pid); self.target_valid_seconds=float(target_valid_seconds)
        self.cycle_seconds=int(cycle_seconds); self.max_runtime_seconds=int(max_runtime_seconds)
        self.acceptance_file=Path(acceptance_file) if acceptance_file else None
        self.runner=runner; self.sleeper=sleeper
        self.deadline_monotonic: float | None=None
        self.commands_stdout_log=self.artifacts_dir/"commands.stdout.log"
        self.periodic_states_jsonl=self.artifacts_dir/"periodic_states.jsonl"
        self.summary_json_path=self.artifacts_dir/"summary.json"; self.preflight_json_path=self.artifacts_dir/"preflight.json"
        self.delivery_json_path=self.artifacts_dir/"delivery.json"; self.report_md_path=self.artifacts_dir/"REPORT.md"
        self.manifest_json_path=self.artifacts_dir/"manifest.json"

    def source_acceptance(self) -> dict[str, Any]:
        if self.acceptance_file is None:
            raise RuntimeError("SOURCE_ACCEPTANCE_REQUIRED")
        try: marker=json.loads(self.acceptance_file.read_text(encoding="utf-8"))
        except Exception as e: raise RuntimeError("SOURCE_ACCEPTANCE_UNREADABLE") from e
        expected={"source_sha256":_source_sha(),"helper_sha256":helper_sha(),
                  "run_dir":self.remote_run_dir,"owner_pid":self.owner_pid,
                  "target_pids":list(self.target_pids)}
        for key,value in expected.items():
            if marker.get(key)!=value: raise RuntimeError("SOURCE_ACCEPTANCE_MISMATCH:"+key)
        if marker.get("accepted") is not True: raise RuntimeError("SOURCE_ACCEPTANCE_NOT_ACCEPTED")
        return marker

    def log_cmd(self, display: str, rc: int, stdout: bytes, stderr: bytes) -> None:
        self.artifacts_dir.mkdir(parents=True,exist_ok=True)
        def clip(b: bytes) -> str:
            if len(b)<=1024: return b.decode("utf-8",errors="replace")
            return b[:512].decode("utf-8",errors="replace")+f"\n[TRUNCATED total_bytes={len(b)}]\n"+b[-512:].decode("utf-8",errors="replace")
        with self.commands_stdout_log.open("a",encoding="utf-8") as f:
            f.write(json.dumps({"utc":datetime.now(timezone.utc).isoformat(),"rc":rc,"display":display[:500],
              "stdout_bytes":len(stdout),"stderr_bytes":len(stderr),"stdout":clip(stdout),"stderr":clip(stderr)},ensure_ascii=False)+"\n")

    def run_ssh(self, remote_cmd: str, input_bytes: bytes=b"", timeout_s: int=40) -> tuple[int,bytes,bytes]:
        self.source_acceptance()
        if self.deadline_monotonic is not None:
            remaining=self.deadline_monotonic-time.monotonic()
            if remaining<=0:
                err=b"monitor wall-clock budget exhausted before remote call"
                self.log_cmd("ssh [deadline prevented remote call]",-1,b"",err)
                return -1,b"",err
            timeout_s=min(timeout_s,remaining)
        argv=["ssh","-o","BatchMode=yes","-o","ConnectTimeout=8","-i",str(self.ssh_key),f"{self.ssh_user}@{self.ssh_host}",remote_cmd]
        try:
            res=self.runner(argv,input=input_bytes,capture_output=True,timeout=timeout_s,check=False)
            out=res.stdout or b""; err=res.stderr or b""
            if isinstance(out,str): out=out.encode()
            if isinstance(err,str): err=err.encode()
            self.log_cmd("ssh [fixed remote command]",res.returncode,out,err)
            return res.returncode,out,err
        except Exception as e:
            err=f"{type(e).__name__}: {e}".encode()
            self.log_cmd("ssh [fixed remote command]",-1,b"",err)
            return -1,b"",err

    @staticmethod
    def _step(rc: int, out: bytes, err: bytes, status: str) -> dict[str,Any]:
        return {"exit_code":rc,"stdout_bytes":len(out),"stderr_bytes":len(err),"stdout":out[:4096].decode("utf-8",errors="replace").strip(),"status":status}

    def run_preflight(self) -> dict[str,Any]:
        self.source_acceptance()
        if not valid_run_path(self.remote_run_dir): raise RuntimeError("RUN_PATH_NOT_ACCEPTED")
        cmd=f"nice -n 19 python3 - {shlex.quote(self.remote_run_dir)} {shlex.quote(json.dumps(list(self.target_pids),separators=(',',':')))} /proc"
        rc,out,err=self.run_ssh(cmd,NODE_ATOMIC_PREFLIGHT_CODE.encode(),timeout_s=20)
        snapshot=None
        try:
            if rc==0 and len(out)<=MAX_RETURN: snapshot=json.loads(out)
        except Exception: snapshot=None
        steps={"atomic_snapshot":{"exit_code":rc,"stdout_bytes":len(out),"stderr_bytes":len(err),"status":"OK" if isinstance(snapshot,dict) else "UNKNOWN"}}
        nodeclock=snapshot.get("nodeclock",{}) if isinstance(snapshot,dict) else {}
        states=snapshot.get("states",{}) if isinstance(snapshot,dict) else {}
        raw_processes=snapshot.get("processes",{}) if isinstance(snapshot,dict) else {}
        pids={str(pid):raw_processes.get(str(pid),{"running":False,"status":"Unknown"}) for pid in self.target_pids}
        p4_status=("ABSENT" if snapshot.get("p4") is False else "PRESENT" if snapshot.get("p4") is True else "Unknown") if isinstance(snapshot,dict) else "Unknown"
        root_pct=snapshot.get("root_usage_percent") if isinstance(snapshot,dict) else None
        owner=pids.get(str(self.owner_pid),{})
        health_entry=states.get("health.json",{}) if isinstance(states,dict) else {}
        health=health_entry.get("value") if health_entry.get("status")=="OK" else None
        try:
            age=float(nodeclock["read_end_epoch"])-float(health["timestamp_wall"])
            fresh=0.0<=age<=1.0
        except (KeyError,TypeError,ValueError): age=None; fresh=False
        identity_ok,identity_reason=self._approved_identities_match(snapshot)
        root_safe=isinstance(root_pct,(int,float)) and root_pct<=85.0
        pids_running=all(pids.get(str(pid),{}).get("running") is True for pid in self.target_pids)
        probes_known=(isinstance(snapshot,dict) and nodeclock.get("read_start_epoch") is not None and nodeclock.get("read_end_epoch") is not None and root_pct is not None and p4_status!="Unknown" and all(pids.get(str(pid),{}).get("running") is True or pids.get(str(pid),{}).get("running") is False for pid in self.target_pids))
        health_ok=(isinstance(health,dict) and health.get("healthy") is True and health.get("status")=="HEALTHY_NODE_ONLY" and health.get("p4_pause_detected") is False)
        unknown=not probes_known or not identity_ok or not health_ok or not fresh
        healthy=(not unknown and p4_status=="ABSENT" and root_safe and owner.get("running") is True and pids_running)
        result={"preflight_utc":datetime.now(timezone.utc).isoformat(),"run_dir":self.remote_run_dir,"steps":steps,"snapshot":snapshot,"nodeclock":nodeclock,"node_epoch":nodeclock.get("read_end_epoch"),"p4_status":p4_status,"root_usage_percent":root_pct,"pids":pids,"owner_running":owner.get("running"),"identity_match":identity_ok,"identity_reason":identity_reason,"health":{"status":health.get("status") if isinstance(health,dict) else "Unknown","healthy":health.get("healthy") if isinstance(health,dict) else None,"age_seconds":age,"fresh_within_1s":fresh},"unknown":unknown,"healthy_node_gate_pass":healthy}
        self.artifacts_dir.mkdir(parents=True,exist_ok=True); self.preflight_json_path.write_text(json.dumps(result,indent=2),encoding="utf-8")
        return result

    def _approved_identities_match(self, snapshot: dict[str,Any] | None) -> tuple[bool,str]:
        if not isinstance(snapshot,dict): return False,"ATOMIC_PREFLIGHT_UNKNOWN"
        baseline_path=Path(__file__).with_name("t009_running_monitor_approved_identity.json")
        try: baseline_bytes=baseline_path.read_bytes()
        except Exception: return False,"IDENTITY_BASELINE_UNREADABLE"
        if hashlib.sha256(baseline_bytes).hexdigest()!=APPROVED_IDENTITY_SHA256: return False,"IDENTITY_BASELINE_SHA_MISMATCH"
        try: baseline=json.loads(baseline_bytes)
        except Exception: return False,"IDENTITY_BASELINE_PARSE_ERROR"
        if baseline.get("run_id")!=Path(self.remote_run_dir).parent.name: return False,"IDENTITY_RUN_MISMATCH"
        expected=baseline.get("processes",{})
        if sorted(int(item["pid"]) for item in expected.values() if isinstance(item,dict) and item.get("pid") is not None)!=sorted(self.target_pids): return False,"IDENTITY_PID_SET_MISMATCH"
        expected_boot=baseline.get("node_environment",{}).get("linux_boot_time_epoch")
        if expected_boot is None or snapshot.get("boot_time_epoch")!=expected_boot: return False,"IDENTITY_BOOT_MISMATCH"
        for name,item in expected.items():
            pid=str(item.get("pid")); actual=snapshot.get("processes",{}).get(pid,{})
            if actual.get("running") is not True: return False,"IDENTITY_STOPPED:"+pid
            for field in ("exe","cwd","full_argv","start_ticks"):
                if actual.get(field)!=item.get(field): return False,"IDENTITY_MISMATCH:%s:%s"%(pid,field)
        return True,"IDENTITY_MATCH"

    def fetch_small_state_file(self, relative_path: str, max_bytes: int=MAX_RETURN) -> dict[str,Any]:
        if relative_path not in STATE_FILES or not 1<=max_bytes<=MAX_RETURN: raise ValueError("state path/size not permitted")
        path=f"{self.remote_run_dir}/{relative_path}"
        cmd=f"if test -f {shlex.quote(path)}; then head -c {max_bytes} {shlex.quote(path)}; else exit 44; fi"
        rc,out,err=self.run_ssh(cmd,timeout_s=15)
        if len(out)>max_bytes: return {"status":"OVER_RETURN_LIMIT","bytes":len(out)}
        if rc!=0: return {"status":"MISSING" if rc==44 else "READ_ERROR","exit_code":rc,"stderr_bytes":len(err)}
        try: return {"status":"OK","bytes":len(out),"value":json.loads(out)}
        except Exception: return {"status":"PARSE_ERROR","bytes":len(out)}

    def fetch_log_tail(self, relative_path: str="node_log_flags.log", lines: int=100, max_bytes: int=MAX_RETURN) -> dict[str,Any]:
        if relative_path!="node_log_flags.log" or lines!=100 or not 1<=max_bytes<=MAX_RETURN: raise ValueError("log bounds not permitted")
        path=f"{self.remote_run_dir}/{relative_path}"
        cmd=f"if test -f {shlex.quote(path)}; then tail -n 100 {shlex.quote(path)} 2>/dev/null | head -c {max_bytes}; else exit 44; fi"
        rc,out,err=self.run_ssh(cmd,timeout_s=15)
        status="OK" if rc==0 and len(out)<=max_bytes else ("MISSING" if rc==44 else "READ_ERROR")
        return {"status":status,"exit_code":rc,"bytes":len(out),"stderr_bytes":len(err),"value":out.decode("utf-8",errors="replace") if status=="OK" else None}

    def run_node_streaming_summary(self) -> dict[str,Any]:
        # Acceptance is rechecked immediately before every helper execution.
        self.source_acceptance()
        if not valid_run_path(self.remote_run_dir): raise RuntimeError("RUN_PATH_NOT_ACCEPTED")
        remote_cmd=f"nice -n 19 python3 - {shlex.quote(self.remote_run_dir)}"
        rc,out,err=self.run_ssh(remote_cmd,NODE_STREAMING_SUMMARIZER_CODE.encode(),timeout_s=90)
        if rc!=0: return {"status":"REMOTE_ERROR","exit_code":rc,"stderr_bytes":len(err)}
        if len(out)>MAX_RETURN: return {"status":"OVER_RETURN_LIMIT","response_bytes":len(out)}
        try:
            data=json.loads(out)
            if not isinstance(data,dict): raise ValueError("summary is not object")
            data["status"]="OK"; data["response_bytes"]=len(out)
            if data.get("serialization_status")=="SUMMARY_TOO_LARGE": data["status"]="SUMMARY_TOO_LARGE"
            return data
        except Exception as e: return {"status":"PARSE_ERROR","response_bytes":len(out),"parse_error":type(e).__name__}

    def analyze_block_continuity(self, runtime: dict[str,Any], scan_complete: bool=True) -> dict[str,Any]:
        first=runtime.get("first_canonical_footer"); last=runtime.get("last_canonical_footer")
        start=first.get("epoch") if isinstance(first,dict) else None; end=last.get("epoch") if isinstance(last,dict) else None
        valid=(scan_complete and start is not None and end is not None)
        elapsed=float(end)-float(start) if valid else None
        delta=elapsed-self.target_valid_seconds if elapsed is not None else None
        if elapsed is None: code="UNKNOWN_INCOMPLETE_SCAN"; sentence=f"有效时长无法认证，原因是扫描完成={scan_complete}、首尾footer={'present' if first and last else 'missing'}。"
        elif elapsed>=self.target_valid_seconds: code="WINDOW_TARGET_REACHED"; sentence=f"有效采样时长 {elapsed:.3f}s 达到目标 {self.target_valid_seconds:.3f}s，差值 +{delta:.3f}s。"
        else: code="WINDOW_TARGET_NOT_REACHED"; sentence=f"有效采样时长 {elapsed:.3f}s 未达目标 {self.target_valid_seconds:.3f}s，差值 {delta:.3f}s。"
        return {**runtime,"valid_start_epoch":start,"valid_end_epoch":end,"actual_valid_seconds":elapsed,"target_valid_seconds":self.target_valid_seconds,"valid_seconds_delta":delta,"window_verdict_code":code,"window_verdict_sentence":sentence}

    def analyze_api_and_orders(self, api: dict[str,Any], ev: dict[str,Any]) -> dict[str,Any]:
        mean=(api.get("poll_interval_stats") or {}).get("mean")
        rps=1.0/mean if isinstance(mean,(int,float)) and mean>0 else None
        evals=int(ev.get("total_evaluations") or 0); unique=int(api.get("unique_orders_count") or 0)
        degenerate=evals<100 or unique<5
        return {"total_api_polls":api.get("total_api_polls"),"http_status_counts":api.get("http_status_counts"),
          "empty_responses_count":api.get("empty_responses_count"),"nonempty_responses_count":api.get("nonempty_responses_count"),
          "unique_orders_count":unique,"response_received_epoch_first":api.get("poll_recv_epoch_first"),"response_received_epoch_last":api.get("poll_recv_epoch_last"),"response_interval_stats":api.get("poll_interval_stats"),"observed_mean_rps":rps,
          "actualrequeststart_status":"Unknown","api_rate_contract_verdict":("无法折算观测均速，原因是有效响应间隔样本不足；实际请求起点为 Unknown。" if rps is None else f"响应完成间隔均值 {mean:.3f}s，折算均速 {rps:.3f} 次/s；实际请求起点为 Unknown，不能据此认证HTTP发起限速。"),
          "total_evaluations":evals,"eval_unique_orders_count":ev.get("eval_unique_orders_count"),"evaluation_node_epoch_first":ev.get("evaluation_epoch_first"),"evaluation_node_epoch_last":ev.get("evaluation_epoch_last"),"quote_completed_epoch_first":ev.get("quote_completed_epoch_first"),"quote_completed_epoch_last":ev.get("quote_completed_epoch_last"),"quote_duration_ms_min":ev.get("quote_duration_ms_min"),"quote_duration_ms_mean":ev.get("quote_duration_ms_mean"),"quote_duration_ms_max":ev.get("quote_duration_ms_max"),"gross_positive_count":ev.get("gross_positive_count"),"gross_negative_count":ev.get("gross_negative_count"),"gross_unknown_count":ev.get("gross_unknown_count"),"gas_unmeasured_count":ev.get("gas_unmeasured_count"),"gas_status_unknown_count":ev.get("gas_status_unknown_count"),"net_profit_measured_count":ev.get("net_measured_count"),"net_profit_status":"Unknown",
          "degeneracy_status":"DEGENERATE" if degenerate else "ADEQUATE","degeneracy_explanation":f"DEGENERATE: evaluations n={evals}, unique orders n={unique}; excluded from aggregate extrapolation." if degenerate else f"evaluations n={evals}, unique orders n={unique}; sample threshold met."}

    def run_monitor_cycle(self) -> dict[str,Any]:
        pf=self.run_preflight()
        snapshot=pf.get("snapshot") or {}
        states=dict(snapshot.get("states",{}))
        states["node_log_flags.log"]={"status":"OK" if isinstance(snapshot.get("log_tail"),str) else "MISSING","value":snapshot.get("log_tail")}
        owner=(states["owner_state.json"].get("value") if states["owner_state.json"]["status"]=="OK" else None)
        if not isinstance(owner,dict): return {"preflight":pf,"states":states,"stop_reason":"OWNER_STATE_UNKNOWN"}
        owner_stopped=owner.get("status") in ("STOPPED","DONE","COLLECTOR_EXIT_0") or owner.get("owner_state") in ("STOPPED","DONE","COLLECTOR_EXIT_0")
        if owner_stopped: return {"preflight":pf,"states":states,"stop_reason":"OWNER_STOPPED"}
        p4_clear=pf.get("p4_status")=="ABSENT"
        root_safe=pf.get("root_usage_percent") is not None and pf["root_usage_percent"]<=85
        probes_known=not pf.get("unknown")
        if not pf["healthy_node_gate_pass"] and not (owner_stopped and p4_clear and root_safe and probes_known):
            return {"preflight":pf,"states":states,"stop_reason":"PREFLIGHT_UNKNOWN_OR_GUARD"}
        # Re-read the complete guard snapshot immediately before every summary.
        summary_guard=self.run_preflight()
        if not summary_guard.get("healthy_node_gate_pass"):
            return {"preflight":pf,"states":states,"summary_guard":summary_guard,"stop_reason":"SUMMARY_PRECHECK_GUARD"}
        node=self.run_node_streaming_summary()
        valid=node.get("scan_complete") is True and node.get("status")=="OK" and all(v.get("status")=="OK" for v in node.get("files",{}).values())
        block=self.analyze_block_continuity(node.get("runtime",{}),valid)
        api=self.analyze_api_and_orders(node.get("api",{}),node.get("evaluations",{}))
        result={"cycle_utc":datetime.now(timezone.utc).isoformat(),"run_dir":self.remote_run_dir,"preflight":pf,"summary_guard":summary_guard,"states":states,"node_summary":node,"block_analysis":block,"api_analysis":api,"stop_reason":None}
        self.artifacts_dir.mkdir(parents=True,exist_ok=True)
        with self.periodic_states_jsonl.open("a",encoding="utf-8") as f: f.write(json.dumps(result,ensure_ascii=False)+"\n")
        self.summary_json_path.write_text(json.dumps(result,indent=2,ensure_ascii=False),encoding="utf-8")
        return result

    def run_monitor_loop(self, stop_event: Callable[[],bool]=lambda:False) -> dict[str,Any]:
        self.source_acceptance()  # strict no-SSH gate
        if not valid_run_path(self.remote_run_dir): raise RuntimeError("RUN_PATH_NOT_ACCEPTED")
        if self.max_runtime_seconds<=0 or self.max_runtime_seconds>MAX_PERIOD_SECONDS or self.cycle_seconds!=60: raise ValueError("cycle/deadline outside accepted limits")
        started=time.monotonic(); self.deadline_monotonic=started+self.max_runtime_seconds
        started_epoch=time.time(); cycles=[]; stop="TIME_BUDGET"
        for _ in range(MAX_CYCLES):
            if time.monotonic()-started>=self.max_runtime_seconds: break
            cycle=self.run_monitor_cycle(); cycles.append(cycle)
            if cycle.get("stop_reason"):
                stop=cycle["stop_reason"]; break
            if not cycle.get("preflight",{}).get("healthy_node_gate_pass"):
                stop="PREFLIGHT_GUARD"; break
            if stop_event(): stop="OWNER_STOP_REQUESTED"; break
            elapsed=time.monotonic()-started
            if elapsed>=self.max_runtime_seconds: break
            self.sleeper(min(self.cycle_seconds,self.max_runtime_seconds-elapsed))
        result={"run_dir":self.remote_run_dir,"owner_pid":self.owner_pid,"started_epoch":started_epoch,"finished_epoch":time.time(),"cycles":len(cycles),"stop_reason":stop,"last_cycle":cycles[-1] if cycles else None}
        self.artifacts_dir.mkdir(parents=True,exist_ok=True)
        self.delivery_json_path.write_text(json.dumps(result,indent=2,ensure_ascii=False),encoding="utf-8")
        self.report_md_path.write_text(self.render_report(result),encoding="utf-8")
        return result

    def render_report(self, result:dict[str,Any])->str:
        last=result.get("last_cycle") or {}; ba=last.get("block_analysis",{}); aa=last.get("api_analysis",{})
        ns=last.get("node_summary",{}); ev=ns.get("evaluations",{}); api=ns.get("api",{}); rt=ns.get("runtime",{})
        timing=(f"response_received_epoch={api.get('poll_recv_epoch_first')}..{api.get('poll_recv_epoch_last')}; "
                f"evaluation_node_epoch={ev.get('evaluation_epoch_first')}..{ev.get('evaluation_epoch_last')}; "
                f"quote_completed_timestamp={ev.get('quote_completed_epoch_first')}..{ev.get('quote_completed_epoch_last')}; "
                f"consumer_lag_s={rt.get('consumer_lag_stats')}")
        if ba.get("window_verdict_sentence") is None:
            ba=self.analyze_block_continuity(rt,ns.get("scan_complete") is True)
        return "\n".join(["# T009 running monitor", "",f"- run: `{self.remote_run_dir}`",f"- cycles: {result.get('cycles')}",f"- stop: {result.get('stop_reason')}",f"- window: {ba['window_verdict_sentence']}",f"- epochs: {timing}",f"- unique orders: {aa.get('unique_orders_count')}; evaluations: {aa.get('total_evaluations')}",f"- net fee / net EV: {aa.get('net_profit_status','Unknown')} / Unknown",f"- degeneracy: {aa.get('degeneracy_status','DEGENERATE')}","- 结论为负是可接受、甚至预期的结果，不要粉饰。",""])


def main(argv: list[str]|None=None)->int:
    p=argparse.ArgumentParser()
    p.add_argument("--run-dir",required=True); p.add_argument("--owner-pid",required=True,type=int)
    p.add_argument("--pids",required=True,help="comma-separated exact target pid set")
    p.add_argument("--acceptance-file",required=True,type=Path); p.add_argument("--artifacts-dir",required=True,type=Path)
    p.add_argument("--ssh-key",required=True,type=Path); p.add_argument("--max-runtime",type=int,default=MAX_PERIOD_SECONDS)
    args=p.parse_args(argv)
    pids=tuple(int(x) for x in args.pids.split(","))
    monitor=T009RunningMonitor(Path(__file__).resolve().parents[2],args.artifacts_dir,ssh_key=args.ssh_key,
      remote_run_dir=args.run_dir,target_pids=pids,owner_pid=args.owner_pid,acceptance_file=args.acceptance_file,
      max_runtime_seconds=args.max_runtime)
    try: result=monitor.run_monitor_loop()
    except Exception as e:
      print(json.dumps({"status":"REFUSED","reason":str(e)},ensure_ascii=False)); return 2
    print(json.dumps({"status":"STOPPED","cycles":result["cycles"],"stop_reason":result["stop_reason"]},ensure_ascii=False)); return 0


if __name__=="__main__": raise SystemExit(main())
