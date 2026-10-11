#!/bin/bash
# U26D task-owned bounded guard. Start only from the reviewed second-level controller.
set -euo pipefail
ROOT=/home/u00/mev-research/nevm/t106_nc
DATA="$ROOT/snapshot_final/data"
CODE="$ROOT/code"
CONTROL="$ROOT/control"
OTHER_NEVM_BYTES=${1:?reviewed bytes outside task-owned directory required}
if [[ ! "$OTHER_NEVM_BYTES" =~ ^[0-9]+$ ]]; then echo "BLOCKED reviewed other-nevm byte baseline is not numeric"; exit 19; fi
DEADLINE_UTC=2026-10-12T06:50:21.650437Z
MAX_REQ=300000
MAX_BYTES=8589934592
mkdir -p "$CONTROL"
if [[ "$(hostname)" != U26D ]]; then echo "BLOCKED host=$(hostname)"; exit 20; fi
if [[ ! -f "$DATA/manifest.json" || ! -f "$DATA/request_ledger.json" ]]; then echo "BLOCKED mapped manifest/ledger missing"; exit 21; fi
python3 - "$DATA/manifest.json" "$DATA/request_ledger.json" <<'PY'
import json,sys
m=json.load(open(sys.argv[1])); l=json.load(open(sys.argv[2])); n=l.get('requests_used')
if not isinstance(n,int) or n<0 or n>=300000: raise SystemExit('BLOCKED invalid/exhausted durable ledger')
if int(m.get('requests_used',n))>n: raise SystemExit('BLOCKED manifest count exceeds ledger')
print(f"ledger_requests_used={n} requests_remaining={300000-n}")
PY
read -r USED REMAINING_REQ < <(python3 - "$DATA/request_ledger.json" <<'PY'
import json,sys
n=int(json.load(open(sys.argv[1]))['requests_used']); print(n,300000-n)
PY
)
NOW_EPOCH=$(date -u +%s)
DEADLINE_EPOCH=$(python3 - "$DEADLINE_UTC" <<'PY'
import datetime,sys
d=datetime.datetime.fromisoformat(sys.argv[1].replace('Z','+00:00')); print(int(d.timestamp()))
PY
)
REMAINING_SEC=$((DEADLINE_EPOCH-NOW_EPOCH))
if (( REMAINING_SEC <= 0 || REMAINING_SEC > 86400 )); then echo "BLOCKED deadline_remaining_seconds=$REMAINING_SEC"; exit 22; fi
HOURS=$(python3 - "$REMAINING_SEC" <<'PY'
import sys
print(f"{int(sys.argv[1])/3600:.8f}")
PY
)
USED_BYTES=$(du -sb "$DATA" | awk '{print $1}')
BYTES_LEFT=$((MAX_BYTES-USED_BYTES))
if (( BYTES_LEFT <= 0 )); then echo "BLOCKED data_budget_exhausted bytes_used=$USED_BYTES"; exit 23; fi
MEM_KB=$(awk '/MemAvailable:/ {print $2}' /proc/meminfo)
FREE_KB=$(df -Pk "$ROOT" | awk 'NR==2 {print $4}')
if (( MEM_KB < 2097152 || FREE_KB < 2097152 )); then echo "BLOCKED memavailable_kb=$MEM_KB disk_free_kb=$FREE_KB"; exit 24; fi
if (( USED_BYTES > 10737418240 )); then echo "BLOCKED nevm_task_data_bytes=$USED_BYTES cap=10737418240"; exit 25; fi
if (( OTHER_NEVM_BYTES < 0 || OTHER_NEVM_BYTES + USED_BYTES > 10737418240 )); then echo "BLOCKED reviewed_other_nevm_bytes=$OTHER_NEVM_BYTES task_root_bytes=$USED_BYTES cap=10737418240"; exit 25; fi
GUARD_PID="$CONTROL/guard.pid"
COLLECTOR_PID="$CONTROL/collector.pid"
STATUS="$CONTROL/status.log"
if [[ -e "$GUARD_PID" || -e "$COLLECTOR_PID" || -e "$STATUS" ]]; then echo "BLOCKED control files already exist; no overwrite"; exit 26; fi
set -C
echo "$$" > "$GUARD_PID"
set +C
printf 'STATE=STARTING utc=%s memavailable_kb=%s disk_free_kb=%s data_bytes=%s ledger_used=%s requests_remaining=%s deadline_remaining_seconds=%s\n' "$(date -u +%FT%TZ)" "$MEM_KB" "$FREE_KB" "$USED_BYTES" "$USED" "$REMAINING_REQ" "$REMAINING_SEC" >> "$STATUS"

stop_reason=""
collector=""
finish() {
  rc=$?
  printf 'STATE=EXIT utc=%s rc=%s reason=%s\n' "$(date -u +%FT%TZ)" "$rc" "${stop_reason:-collector_exit}" >> "$STATUS"
}
trap finish EXIT
resource_stop() {
  stop_reason="$1"
  printf 'STATE=STOP_REQUESTED utc=%s reason=%s\n' "$(date -u +%FT%TZ)" "$stop_reason" >> "$STATUS"
  if [[ -n "$collector" ]] && kill -0 "$collector" 2>/dev/null; then kill -TERM "$collector"; fi
}
trap 'resource_stop operator_signal' TERM INT

ulimit -v 3145728
nice -n 10 /usr/bin/python3 -u "$CODE/tools/onchain_research/nc_launch.py" \
  --plan "$CODE/ops/t2/nevm/NC/CAMPAIGN_PLAN_T086_T106.json" \
  --data-dir "$DATA" --max-hours "$HOURS" --max-requests "$MAX_REQ" --max-bytes "$MAX_BYTES" &
collector=$!
set -C
echo "$collector" > "$COLLECTOR_PID"
set +C
printf 'STATE=RUNNING utc=%s collector_pid=%s max_hours=%s max_requests=%s max_bytes=%s nice=10 vmem_limit_kb=3145728\n' "$(date -u +%FT%TZ)" "$collector" "$HOURS" "$MAX_REQ" "$MAX_BYTES" >> "$STATUS"
while [[ -r "/proc/$collector/stat" ]] && [[ "$(awk '{print $3}' "/proc/$collector/stat")" != Z ]]; do
  sleep 10
  [[ -r "/proc/$collector/status" ]] || break
  MEM_KB=$(awk '/MemAvailable:/ {print $2}' /proc/meminfo)
  DISK_FREE_KB=$(df -Pk "$ROOT" | awk 'NR==2 {print $4}')
  TASK_TREE_BYTES=$(du -sb "$ROOT" | awk '{print $1}')
  read -r TASK_RSS_KB RESEARCH_RSS_KB < <(python3 - "$collector" /home/u00/mev-research/nevm/ <<'PY'
import glob,os,sys
collector=int(sys.argv[1]); researchroot=sys.argv[2]; rows={}; total=0
for f in glob.glob('/proc/[0-9]*/status'):
 try:
  pid=int(f.split('/')[2]); body=open(f).read(); ppid=int(next(x.split()[1] for x in body.splitlines() if x.startswith('PPid:'))); rss=int(next(x.split()[1] for x in body.splitlines() if x.startswith('VmRSS:'))); rows[pid]=(ppid,rss)
 except (OSError,StopIteration,ValueError): pass
desc={collector}; changed=True
while changed:
 changed=False
 for pid,(ppid,_) in rows.items():
  if ppid in desc and pid not in desc: desc.add(pid); changed=True
task=sum(rows[p][1] for p in desc if p in rows)
for f in glob.glob('/proc/[0-9]*/cmdline'):
 try:
  cmd=open(f,'rb').read().replace(b'\0',b' ').decode(errors='replace')
  pid=f.split('/')[2]
  try: cwd=os.readlink(f'/proc/{pid}/cwd')
  except OSError: cwd=''
  if researchroot in cmd or cwd.startswith(researchroot):
   total+=int(open(f'/proc/{pid}/status').read().split('VmRSS:')[1].split()[0])
 except (OSError,IndexError,ValueError): pass
print(task,total)
PY
)
  if (( TASK_RSS_KB > 3145728 || RESEARCH_RSS_KB > 6291456 || MEM_KB < 2097152 || DISK_FREE_KB < 2097152 || OTHER_NEVM_BYTES + TASK_TREE_BYTES > 10737418240 )); then
    resource_stop "resource_limit task_rss_kb=$TASK_RSS_KB research_rss_kb=$RESEARCH_RSS_KB memavailable_kb=$MEM_KB disk_free_kb=$DISK_FREE_KB reviewed_other_nevm_bytes=$OTHER_NEVM_BYTES task_root_bytes=$TASK_TREE_BYTES"
    break
  fi
done
set +e
wait "$collector"
RC=$?
set -e
python3 - "$DATA" "$CONTROL/return_sha256.json" <<'PY'
import hashlib,json,os,sys
root,out=sys.argv[1:]; rows=[]; total=0
for base,dirs,files in os.walk(root):
 dirs.sort()
 for name in sorted(files):
  path=os.path.join(base,name); rel=os.path.relpath(path,root); h=hashlib.sha256(); size=0
  with open(path,'rb') as f:
   for block in iter(lambda:f.read(1024*1024),b''): h.update(block); size+=len(block)
  rows.append({'path':rel,'bytes':size,'sha256':h.hexdigest()}); total+=size
with open(out,'x') as f: json.dump({'files':rows,'bytes':total},f,indent=2); f.write('\n')
print(f'return_sha_files={len(rows)} bytes={total}')
PY
printf 'STATE=COLLECTOR_EXIT utc=%s rc=%s task_rss_kb=%s research_rss_kb=%s memavailable_kb=%s\n' "$(date -u +%FT%TZ)" "$RC" "${TASK_RSS_KB:-UNKNOWN}" "${RESEARCH_RSS_KB:-UNKNOWN}" "${MEM_KB:-UNKNOWN}" >> "$STATUS"
exit "$RC"
