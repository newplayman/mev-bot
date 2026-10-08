#!/usr/bin/env python3
"""Bounded read-only freezer for the exact stopped T009 run."""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import shlex
import subprocess
import time
from pathlib import Path
from typing import Any

MAX_RETURN = 32768
MANIFEST_PATH = Path(__file__).with_name("t009_stopped_freeze_manifest.json")
MANIFEST_SHA256 = "37bb451a41610d0d89389d6fb1f082918772fe748370fe2c9238cfe222d6ee30"

NODE_STOPPED_FREEZE_CODE = r'''import collections, hashlib, json, os, re, sys, time, subprocess
MAX=32768
LINE_MAX=1048576
STATE_MAX=65536
manifest_raw=__import__("base64").b64decode(sys.argv[1])
manifest_sha=hashlib.sha256(manifest_raw).hexdigest()
manifest=json.loads(manifest_raw)
root=sys.argv[2]
def path(p): return os.path.join(root,p.lstrip("/")) if root!="/" else p
def argv_has_pair(argv,key,value):
 try: return isinstance(argv,list) and argv[argv.index(key)+1]==value
 except Exception: return False
def meta(p):
 s=os.stat(p,follow_symlinks=False)
 if not __import__("stat").S_ISREG(s.st_mode): raise ValueError("NOT_REGULAR_FILE")
 return {"size":s.st_size,"mtime_ns":s.st_mtime_ns,"ctime_ns":s.st_ctime_ns,"inode":s.st_ino,"device":s.st_dev}
def digest(p):
 h=hashlib.sha256(); n=0
 with open(p,"rb",buffering=0) as f:
  while True:
   b=f.read(262144)
   if not b: break
   h.update(b); n+=len(b)
 return h.hexdigest(),n
def stable_file(p, parser=None):
 r={"path":p,"status":"UNKNOWN","metadata_before":None,"metadata_after":None,"sha256_before":None,"sha256_after":None,"bytes":None,"parsed":None}
 try:
  r["metadata_before"]=meta(p); r["sha256_before"],r["bytes_before"]=digest(p)
  if parser is not None: r["parsed"],r["parse_facts"]=parser(p)
  r["sha256_after"],n=digest(p); r["bytes"]=n; r["metadata_after"]=meta(p)
  stable=(r["metadata_before"]==r["metadata_after"] and r["sha256_before"]==r["sha256_after"] and r["bytes_before"]==n==r["metadata_before"]["size"])
  r["status"]="STABLE" if stable else "CHANGED_DURING_READ"
 except FileNotFoundError: r["status"]="MISSING"
 except Exception as e: r["status"]="READ_ERROR:"+type(e).__name__
 return r

runtime={"rows":0,"heads":0,"footers":0,"complete_footers":0,"incomplete_footers":0,"first_complete_footer":None,"last_complete_footer":None,"complete_prefix_count":0,"gap_count":0,"canonical_gap_reasons":{},"runtime_sampling_gap_reasons":{},"sampling_gap_file_reasons":{},"consumer_lag_n":0,"consumer_lag_sum":0.0,"consumer_lag_min":None,"consumer_lag_max":None,"consumer_lag_missing_or_invalid":0,"consumer_lag_gt_2_count":0,"partial_lines":0,"parse_errors":0}
api={"rows":0,"http_status_counts":{},"unique_order_hashes":set(),"hash_set_overflow":False}
evals={"rows":0,"quote_field_missing":0,"quote_field_null":0,"quote_field_present":0,"quote_duration_missing":0,"quote_duration_null":0,"quote_duration_present":0,"evaluation_epoch_missing":0,"evaluation_epoch_null":0,"evaluation_epoch_present":0,"quote_missing_examples":[]}
witness={"rows":0,"unique_order_hashes":set(),"unique_body_hashes":set(),"hash_set_overflow":False,"body_set_overflow":False,"body_files_missing":0,"body_files_unstable":0,"body_files_verified":0}
body_manifest_entries=[]
MAX_SET=100000
MAX_REASON_TYPES=100
prev_bn=None; prefix_open=True; next_prefix_bn=None
def add_reason(target,key):
 key=str(key)[:80]
 if key not in target and len(target)>=MAX_REASON_TYPES: key="OTHER_REASON_TYPES"
 target[key]=target.get(key,0)+1
def add_hash(s,h):
 if not isinstance(h,str) or not re.fullmatch(r"0x[0-9a-fA-F]{64}",h): return
 if len(s)<MAX_SET: s.add(h.lower())
 else:
  if s is api["unique_order_hashes"]: api["hash_set_overflow"]=True
  elif s is witness["unique_order_hashes"]: witness["hash_set_overflow"]=True
def parse_jsonl(kind):
 def parser(p):
  global prev_bn, prefix_open
  facts={"lines":0,"parse_errors":0,"partial_lines":0}; line_count=0
  with open(p,"rb",buffering=0) as f:
   while True:
    raw=f.readline(LINE_MAX+1)
    if not raw: break
    line_count+=1; facts["lines"]+=1
    if len(raw)>LINE_MAX:
     facts["parse_errors"]+=1
     if not raw.endswith(b"\n"):
      while True:
       tail=f.readline(65536)
       if not tail or tail.endswith(b"\n"): break
     continue
    if not raw.endswith(b"\n"): facts["partial_lines"]+=1
    try:
     row=json.loads(raw)
     if not isinstance(row,dict): raise ValueError("ROW_NOT_OBJECT")
    except Exception: facts["parse_errors"]+=1; continue
    if kind=="runtime":
     runtime["rows"]+=1
     typ=row.get("type")
     if typ=="head": runtime["heads"]+=1
     if typ=="sampling_gap":
      reason=row.get("reason")
      key=str(reason)[:80] if reason is not None else "MISSING_REASON"
      add_reason(runtime["runtime_sampling_gap_reasons"],key)
     if typ=="block_footer":
      runtime["footers"]+=1
      if row.get("complete") is True and row.get("status")=="COMPLETE":
       bn=row.get("block_number"); epoch=row.get("epoch"); bh=row.get("block_hash")
       if not isinstance(bn,int) or not isinstance(epoch,(int,float)) or not isinstance(bh,str) or not bh:
        facts["parse_errors"]+=1; continue
       foot={k:row.get(k) for k in ("block_number","block_hash","epoch","block_timestamp","consumer_lag_s")}
       runtime["complete_footers"]+=1
       try:
        lag=float(row["consumer_lag_s"])
        if not __import__("math").isfinite(lag): raise ValueError("NONFINITE_LAG")
        runtime["consumer_lag_n"]+=1; runtime["consumer_lag_sum"]+=lag
        runtime["consumer_lag_min"]=lag if runtime["consumer_lag_min"] is None else min(runtime["consumer_lag_min"],lag)
        runtime["consumer_lag_max"]=lag if runtime["consumer_lag_max"] is None else max(runtime["consumer_lag_max"],lag)
        if lag>2.0: runtime["consumer_lag_gt_2_count"]+=1
       except Exception: runtime["consumer_lag_missing_or_invalid"]+=1
       if runtime["first_complete_footer"] is None:
        runtime["first_complete_footer"]=foot; runtime["complete_prefix_count"]=1
       elif prev_bn is not None and bn!=prev_bn+1:
        missing=max(0,bn-prev_bn-1); runtime["gap_count"]+=missing
        key="canonical_block_number_gap"
        add_reason(runtime["canonical_gap_reasons"],key)
        prefix_open=False
       elif prefix_open:
        runtime["complete_prefix_count"]+=1
       runtime["last_complete_footer"]=foot; prev_bn=bn
      else: runtime["incomplete_footers"]+=1
    elif kind=="api":
     api["rows"]+=1; m=row.get("metadata") or {}; st=m.get("http_status")
     if st is not None: api["http_status_counts"][str(st)]=api["http_status_counts"].get(str(st),0)+1
     for order in m.get("order_summaries") or []:
      if isinstance(order,dict): add_hash(api["unique_order_hashes"],order.get("order_hash"))
    elif kind=="eval":
     evals["rows"]+=1
     for field,prefix in (("quote_completed_timestamp","quote_field"),("quote_calc_duration_ms","quote_duration"),("evaluation_node_epoch","evaluation_epoch")):
      if field not in row: evals[prefix+"_missing"]+=1
      elif row[field] is None: evals[prefix+"_null"]+=1
      else: evals[prefix+"_present"]+=1
     if row.get("quote_completed_timestamp") is None and len(evals["quote_missing_examples"])<5:
      evals["quote_missing_examples"].append({"quote_completed_timestamp_state":"MISSING" if "quote_completed_timestamp" not in row else "NULL"})
    elif kind=="witness":
     witness["rows"]+=1
     for order in row.get("orders") or []:
      if isinstance(order,dict): add_hash(witness["unique_order_hashes"],order.get("order_hash"))
     body_hash=row.get("body_sha256")
     if isinstance(body_hash,str) and re.fullmatch(r"[0-9a-f]{64}",body_hash):
      if len(witness["unique_body_hashes"])<MAX_SET: witness["unique_body_hashes"].add(body_hash)
      else: witness["body_set_overflow"]=True
    elif kind=="gaps":
     key=str(row.get("reason"))[:80] if row.get("reason") is not None else "MISSING_REASON"
     add_reason(runtime["sampling_gap_file_reasons"],key)
  facts["lines_read"]=line_count
  if facts["partial_lines"]: facts["status"]="PARTIAL_LINE"
  elif facts["parse_errors"]: facts["status"]="PARSE_ERROR"
  else: facts["status"]="OK"
  if kind=="runtime": runtime["partial_lines"]=facts["partial_lines"]; runtime["parse_errors"]+=facts["parse_errors"]
  return None,facts
 return parser

def verify_witness_bodies():
 directory=path(manifest["frozen_paths"]["witness_bodies_dir"])
 if len(witness["unique_body_hashes"])>20000:
  witness["body_files_unstable"]+=1; return
 for expected in sorted(witness["unique_body_hashes"]):
  rec=stable_file(os.path.join(directory,expected+".json"))
  if rec["status"]=="MISSING": witness["body_files_missing"]+=1
  elif rec["status"]!="STABLE" or rec["sha256_after"]!=expected: witness["body_files_unstable"]+=1
  else:
   witness["body_files_verified"]+=1
   body_manifest_entries.append(expected+":"+str(rec["bytes"])+":"+rec["sha256_after"])

def parse_state(p):
 if os.path.getsize(p)>STATE_MAX: raise ValueError("STATE_OVER_LIMIT")
 with open(p,"rb") as f: data=json.load(f)
 if not isinstance(data,dict): raise ValueError("STATE_NOT_OBJECT")
 return data,{"status":"PARSED_OBJECT"}

out={"manifest_sha256":manifest_sha,"manifest_expected_sha256":"37bb451a41610d0d89389d6fb1f082918772fe748370fe2c9238cfe222d6ee30","source_manifest":manifest["source_evidence"],"run_identity":{"run_id":manifest["run_id"],"run_dir":manifest["run_dir"],"owner_pid":manifest["owner_pid"],"target_pids":manifest["target_pids"]},"clock":{"read_start_epoch":time.time()},"root_usage_percent":None,"p4_status":"UNKNOWN","pid_status":{},"source_files":{},"state_files":{},"raw_files":{},"runtime":runtime,"api":api,"evaluations":evals,"witness":witness,"freeze_status":"UNKNOWN","freeze_reasons":[]}
if manifest_sha!=out["manifest_expected_sha256"]:
 out["freeze_reasons"].append("MANIFEST_SHA_MISMATCH")
else:
 try:
  p=subprocess.run(["df","-P","/"],capture_output=True,text=True,timeout=3,check=False)
  if p.returncode==0: out["root_usage_percent"]=float(p.stdout.splitlines()[-1].split()[4].rstrip("%"))
 except Exception: pass
 try: os.stat(path("/data/census_work/P4_WINDOW")); out["p4_status"]="PRESENT"
 except FileNotFoundError: out["p4_status"]="ABSENT"
 except Exception: out["p4_status"]="UNKNOWN"
 for pid in manifest["target_pids"]+[manifest["source_evidence"]["witness_pid"]]:
  try: os.stat(path("/proc/%d/stat"%pid)); out["pid_status"][str(pid)]="PRESENT"
  except FileNotFoundError: out["pid_status"][str(pid)]="ABSENT"
  except Exception: out["pid_status"][str(pid)]="UNKNOWN"
 if out["root_usage_percent"] is None or out["root_usage_percent"]>85.0: out["freeze_reasons"].append("ROOT_GUARD_UNKNOWN_OR_OVER_85")
 if out["p4_status"]=="UNKNOWN": out["freeze_reasons"].append("P4_STATUS_UNKNOWN")
 if any(v!="ABSENT" for v in out["pid_status"].values()): out["freeze_reasons"].append("APPROVED_PID_SET_NOT_CONFIRMED_STOPPED")
 if not out["freeze_reasons"]:
  src=manifest["source_evidence"]
  for name,key,expected in (("collector","collector_path","collector_sha256"),("owner","owner_path","owner_sha256"),("gate_supervisor","gate_supervisor_path","gate_supervisor_sha256"),("witness_source","witness_source_path","witness_source_sha256")):
   rec=stable_file(path(src[key])); out["source_files"][name]=rec
   if rec["status"]!="STABLE" or rec["sha256_after"]!=src[expected]: out["freeze_reasons"].append("SOURCE_HASH_OR_STABILITY:"+name)
  rootfiles=manifest["frozen_paths"]
  for name in ("owner_state","gate_final","gate_readiness","health","witness_state"):
   rec=stable_file(path(rootfiles[name]),parse_state)
   out["state_files"][name]={k:v for k,v in rec.items() if k!="parsed"}
   out["state_files"][name]["value"]=rec.get("parsed")
   if rec["status"]!="STABLE" or rec.get("parsed") is None: out["freeze_reasons"].append("STATE_MISSING_OR_UNSTABLE:"+name)
  owner=out["state_files"].get("owner_state",{}).get("value") or {}
  gate=out["state_files"].get("gate_final",{}).get("value") or {}
  ws=out["state_files"].get("witness_state",{}).get("value") or {}
  if owner.get("status")!="STOPPED" or owner.get("exit_reason")!="COLLECTOR_EXIT_0" or owner.get("owner_pid")!=manifest["owner_pid"]: out["freeze_reasons"].append("OWNER_TERMINAL_STATE_MISMATCH")
  collector_argv=owner.get("collector_argv") or []
  if owner.get("collector_pid")!=manifest["collector_pid"] or manifest["source_evidence"]["collector_path"] not in collector_argv or not argv_has_pair(collector_argv,"--out-dir",manifest["run_dir"]+"/collector") or not argv_has_pair(collector_argv,"--health-file",manifest["run_dir"]+"/health.json"): out["freeze_reasons"].append("OWNER_COLLECTOR_IDENTITY_MISMATCH")
  gate_argv=owner.get("gate_argv") or []
  if owner.get("gate_pid")!=manifest["gate_pid"] or manifest["source_evidence"]["gate_supervisor_path"] not in gate_argv or not argv_has_pair(gate_argv,"--work-dir",manifest["run_dir"]): out["freeze_reasons"].append("OWNER_GATE_IDENTITY_MISMATCH")
  finish=owner.get("owner_finished_epoch")
  if not isinstance(finish,(int,float)): out["freeze_reasons"].append("OWNER_FINISHED_EPOCH_MISSING")
  elif abs(float(finish)-float(manifest["terminal_owner"]["finished_epoch"]))>0.000001: out["freeze_reasons"].append("OWNER_FINISHED_EPOCH_MISMATCH")
  gate_finish=gate.get("finished_epoch")
  if gate.get("supervisor_pid")!=manifest["gate_pid"] or gate.get("reason")!=manifest["terminal_gate"]["reason"] or not isinstance(gate_finish,(int,float)) or abs(float(gate_finish)-float(manifest["terminal_gate"]["finished_epoch"]))>0.001: out["freeze_reasons"].append("GATE_FINAL_MISMATCH")
  if isinstance(gate_finish,(int,float)) and isinstance(finish,(int,float)) and gate_finish>finish: out["freeze_reasons"].append("GATE_FINISH_AFTER_OWNER")
  if ws.get("status")!="STOPPED" or ws.get("last_reason")!=manifest["source_evidence"]["witness_stop_reason"]: out["freeze_reasons"].append("WITNESS_TERMINAL_STATE_MISMATCH")
  if out["p4_status"]!="ABSENT": out["freeze_reasons"].append("P4_PRESENT_OR_UNKNOWN")
  for name,kind in (("runtime_evidence","runtime"),("evaluations","eval"),("api_poll_evidence","api"),("sampling_gaps","gaps"),("capture_index","witness")):
   rec=stable_file(path(rootfiles[name]),parse_jsonl(kind))
   out["raw_files"][name]={k:v for k,v in rec.items() if k not in ("parsed",)}
   if rec["status"]!="STABLE": out["freeze_reasons"].append("RAW_FILE_MISSING_OR_UNSTABLE:"+name)
   if rec.get("parse_facts",{}).get("status")!="OK": out["freeze_reasons"].append("RAW_FILE_PARSE_INCOMPLETE:"+name)
  verify_witness_bodies()
  witness["unique_order_count"]=len(witness["unique_order_hashes"])
  witness["body_hash_count"]=len(witness["unique_body_hashes"])
  witness["body_manifest_sha256"]=hashlib.sha256("\n".join(body_manifest_entries).encode()).hexdigest() if body_manifest_entries else None
  common=api["unique_order_hashes"] & witness["unique_order_hashes"]
  witness["common_order_hash_count"]=len(common)
  witness["witness_only_order_count"]=len(witness["unique_order_hashes"]-common)
  api["collector_only_order_count"]=len(api["unique_order_hashes"]-common)
  witness["unique_order_hashes"]=None; witness["unique_body_hashes"]=None
  if witness["body_files_missing"] or witness["body_files_unstable"]: out["freeze_reasons"].append("WITNESS_BODY_REFERENCE_INCOMPLETE")
  if witness["hash_set_overflow"] or witness["body_set_overflow"]: out["freeze_reasons"].append("WITNESS_UNIQUE_SET_OVERFLOW")
  if witness["rows"]!=manifest["source_evidence"]["witness_capture_count"] or ws.get("capture_count")!=witness["rows"]: out["freeze_reasons"].append("WITNESS_CAPTURE_COUNT_MISMATCH")
  if witness["unique_order_count"]!=manifest["source_evidence"]["witness_unique_orders"] or ws.get("unique_orders_observed")!=witness["unique_order_count"]: out["freeze_reasons"].append("WITNESS_UNIQUE_COUNT_MISMATCH")
  if api["hash_set_overflow"]: out["freeze_reasons"].append("API_UNIQUE_SET_OVERFLOW")
  footer=runtime.get("last_complete_footer"); finish=owner.get("owner_finished_epoch")
  if not isinstance(footer,dict): out["freeze_reasons"].append("LAST_COMPLETE_FOOTER_MISSING")
  elif not isinstance(finish,(int,float)) or finish<float(footer["epoch"]): out["freeze_reasons"].append("OWNER_FINISH_BEFORE_LAST_FOOTER")
  if api["hash_set_overflow"]: out["freeze_reasons"].append("API_UNIQUE_SET_OVERFLOW")
  if not out["freeze_reasons"]: out["freeze_status"]="FROZEN"
out["clock"]["read_end_epoch"]=time.time()
if isinstance(api["unique_order_hashes"],set): api["unique_order_count"]=len(api["unique_order_hashes"]); api["unique_order_hashes"]=None
if isinstance(witness["unique_order_hashes"],set): witness["unique_order_count"]=len(witness["unique_order_hashes"])
if isinstance(witness["unique_body_hashes"],set): witness["body_hash_count"]=len(witness["unique_body_hashes"])
witness["unique_order_hashes"]=None; witness["unique_body_hashes"]=None
evals["quote_status_counts"]={"missing":evals.pop("quote_field_missing"),"null":evals.pop("quote_field_null"),"present":evals.pop("quote_field_present")}
evals["duration_status_counts"]={"missing":evals.pop("quote_duration_missing"),"null":evals.pop("quote_duration_null"),"present":evals.pop("quote_duration_present")}
evals["evaluation_epoch_status_counts"]={"missing":evals.pop("evaluation_epoch_missing"),"null":evals.pop("evaluation_epoch_null"),"present":evals.pop("evaluation_epoch_present")}
api["http_status_counts"]={k:api["http_status_counts"][k] for k in sorted(api["http_status_counts"])}
out["source_compile_evidence"]="MISSING_NOT_RUN_READONLY_FREEZE"
out["execution_record_created"]=False
out["execution_record_status"]="UNKNOWN_NO_SOURCE_EXECUTION_RECORD"
out["parent_source_acceptance_status"]="ACCEPTANCE_ENFORCED_BY_LOCAL_WRAPPER"
for field in ("canonical_gap_reasons","runtime_sampling_gap_reasons","sampling_gap_file_reasons"):
 runtime[field]={k:runtime[field][k] for k in sorted(runtime[field])[:20]}
runtime["consumer_lag_mean"]=runtime["consumer_lag_sum"]/runtime["consumer_lag_n"] if runtime["consumer_lag_n"] else None
for name in ("runtime_evidence","evaluations","api_poll_evidence","sampling_gaps"):
 if name in out["raw_files"]: pass
raw=json.dumps(out,separators=(",",":"),ensure_ascii=False,sort_keys=True).encode()
if len(raw)>MAX:
 out["freeze_status"]="UNKNOWN"; out["freeze_reasons"].append("SUMMARY_OVER_32KB")
 for key in ("source_files","state_files","raw_files"): out[key]={k:{"status":v.get("status"),"bytes":v.get("bytes"),"sha256_before":v.get("sha256_before"),"sha256_after":v.get("sha256_after")} for k,v in out[key].items()}
 raw=json.dumps(out,separators=(",",":"),ensure_ascii=False,sort_keys=True).encode()
if len(raw)>MAX: raw=b'{"freeze_status":"UNKNOWN","freeze_reasons":["SUMMARY_OVER_32KB"]}'
sys.stdout.buffer.write(raw)
'''


def _file_sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def source_sha256() -> str:
    return _file_sha(Path(__file__))


def manifest_bytes() -> bytes:
    raw = MANIFEST_PATH.read_bytes()
    if hashlib.sha256(raw).hexdigest() != MANIFEST_SHA256:
        raise RuntimeError("MANIFEST_SHA_MISMATCH")
    return raw


def helper_sha256() -> str:
    return hashlib.sha256(NODE_STOPPED_FREEZE_CODE.encode()).hexdigest()


class T009StoppedFreeze:
    def __init__(self, acceptance_file: Path, artifacts_dir: Path, ssh_key: Path,
                 runner: Any = subprocess.run):
        self.acceptance_file = Path(acceptance_file)
        self.artifacts_dir = Path(artifacts_dir)
        self.runner = runner
        self.ssh_key = Path(ssh_key)
        self.summary_path = self.artifacts_dir / "stopped_freeze_summary.json"

    def source_acceptance(self) -> dict[str, Any]:
        try: marker = json.loads(self.acceptance_file.read_text(encoding="utf-8"))
        except Exception as exc: raise RuntimeError("SOURCE_ACCEPTANCE_UNREADABLE") from exc
        expected = {"source_sha256": source_sha256(), "helper_sha256": helper_sha256(),
        "manifest_sha256": MANIFEST_SHA256,
                    "run_dir": "/data/census_work/T009_restartwindow_20261008T201530Z/run",
                    "owner_pid": 633219,
                    "target_pids": [633219, 633222, 633238, 633239, 633253, 633257],
                    "collector_sha256": "094c058f4b1d6049e84c486bbd38c8693fa10e19abf19db8ee58f841423802ca",
                    "owner_sha256": "5daa744335a17a6381e77b9fc44873cb5c6ea02820e6344ce2778992fd3ccbe0",
                    "run_package_bundle_sha256": "00c32d625d8355f1e2301654656927f459f358b75f96e86489c8161836e55b8d",
                    "gate_supervisor_sha256": "ec1e79a1f7200c0e08a30dc6507fc135a4ab0e6f497d8c79a6cf1a0e532d96ac",
                    "witness_bundle_sha256": "92e6861ecb1655beefd823e58be8b46262aad1912862f3676a2a1fbc8dcd2a25",
                    "witness_source_sha256": "15c140e92b1d54b09868829b0059983821eacf640de2825b050a53beeb128664",
                    "witness_pid": 651346}
        for key, value in expected.items():
            if marker.get(key) != value: raise RuntimeError("SOURCE_ACCEPTANCE_MISMATCH:" + key)
        if marker.get("accepted") is not True: raise RuntimeError("SOURCE_ACCEPTANCE_NOT_ACCEPTED")
        return marker

    def run_remote_freeze_summary(self) -> dict[str, Any]:
        self.source_acceptance()
        payload = base64.b64encode(manifest_bytes()).decode("ascii")
        self.source_acceptance()
        remote_cmd = "nice -n 19 python3 - " + shlex.quote(payload) + " /"
        argv = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", "-i", str(self.ssh_key), "ubuntu@18.191.158.48", remote_cmd]
        result = self.runner(argv, input=NODE_STOPPED_FREEZE_CODE.encode(), capture_output=True,
                             timeout=300, check=False)
        output = result.stdout or b""
        if isinstance(output, str): output = output.encode()
        if len(output) > MAX_RETURN: return {"freeze_status": "UNKNOWN", "freeze_reasons": ["OVER_RETURN_LIMIT"], "response_bytes": len(output)}
        if result.returncode != 0: return {"freeze_status": "UNKNOWN", "freeze_reasons": ["REMOTE_HELPER_FAILED"], "exit_code": result.returncode, "stderr_bytes": len(result.stderr or b"")}
        try: data = json.loads(output)
        except Exception: return {"freeze_status": "UNKNOWN", "freeze_reasons": ["HELPER_OUTPUT_PARSE_ERROR"], "response_bytes": len(output)}
        data["response_bytes"] = len(output)
        marker_raw = self.acceptance_file.read_bytes()
        data["parent_source_acceptance"] = {"status": "ACCEPTED", "marker_sha256": hashlib.sha256(marker_raw).hexdigest()}
        data["source_compile_evidence"] = "MISSING_NOT_RUN_READONLY_FREEZE"
        data["execution_record_created"] = False
        data["execution_record_status"] = "UNKNOWN_NO_SOURCE_EXECUTION_RECORD"
        self.artifacts_dir.mkdir(parents=True, exist_ok=True)
        self.summary_path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        return data


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--acceptance-file", required=True, type=Path)
    parser.add_argument("--artifacts-dir", required=True, type=Path)
    parser.add_argument("--ssh-key", required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        result = T009StoppedFreeze(args.acceptance_file, args.artifacts_dir, args.ssh_key).run_remote_freeze_summary()
    except Exception as exc:
        print(json.dumps({"freeze_status": "UNKNOWN", "reason": str(exc)}, ensure_ascii=False))
        return 2
    print(json.dumps({"freeze_status": result.get("freeze_status"), "reasons": result.get("freeze_reasons"), "response_bytes": result.get("response_bytes")}, ensure_ascii=False))
    return 0 if result.get("freeze_status") == "FROZEN" else 1


if __name__ == "__main__": raise SystemExit(main())
