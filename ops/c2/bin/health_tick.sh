#!/bin/bash
# Tier-1 data-health tick (cron :17/:47). Checks data content (freshness of the last
# record, block progress, sentinel endpoints), not just file mtime. One line per item:
#   OK|WARN|INFO <name> <detail>     -- baseline: docs/onchain-research/HEALTH_AUDIT_20261012_CN.md
V="/Volumes/My Passport/Local-Migrations"
now=$(date +%s)
out(){ printf "%-4s %-20s %s\n" "$1" "$2" "$3"; }
mage(){ echo $(( now - $(stat -f %m "$1" 2>/dev/null || echo 0) )); }
echo "health_tick $(date -u +%FT%TZ)"

# ---- live box 18.188.1.151 (one ssh, read-only) ----
ssh -i ~/.ssh/aws-rh.pem -o IdentitiesOnly=yes -o ConnectTimeout=10 -o BatchMode=yes ubuntu@18.188.1.151 'bash -s' <<'EOS' 2>/dev/null || echo "WARN box                 ssh failed"
now=$(date +%s)
out(){ printf "%-4s %-20s %s\n" "$1" "$2" "$3"; }
n=$(ps -eo comm= | grep -cx r040-rust-feed)
f=$(ls -t ~/ohio_research/*/recording*/feed-*.jsonl.gz ~/ohio_research/*/feed-*.jsonl.gz 2>/dev/null | head -1)
if [ -n "$f" ]; then
  ns=$(zcat "$f" 2>/dev/null | tail -1 | python3 -c 'import sys,json
try: print(json.loads(sys.stdin.read())["recv_wall_ns"])
except Exception: print(0)')
  lag=$(( now - ${ns:-0}/1000000000 )); sz=$(stat -c %s "$f")
  st=OK; { [ "$n" -lt 1 ] || [ "$lag" -gt 300 ]; } && st=WARN
  out $st recording "feed_procs=$n last_record_age=${lag}s file=$(basename "$(dirname "$(dirname "$f")")")/$(basename "$f") size=$((sz/1048576))MB"
else out WARN recording "no feed-*.jsonl.gz found, feed_procs=$n"; fi
hb=~/base/c112/run_7d/runtime/heartbeat.json
python3 - "$hb" <<'PY'
import json,sys,time,datetime as d
def head():
    import urllib.request
    try:
        r=urllib.request.urlopen(urllib.request.Request("https://base-rpc.publicnode.com",data=b'{"jsonrpc":"2.0","id":1,"method":"eth_blockNumber","params":[]}',headers={"content-type":"application/json","user-agent":"health-tick"}),timeout=8)
        return int(json.load(r)["result"],16)
    except Exception: return None
try:
    h=json.load(open(sys.argv[1])); age=time.time()-d.datetime.fromisoformat(h["timestamp_utc"]).timestamp()
    hd=head(); lag=(hd-h["last_processed_block"]) if hd else None
    st="OK" if age<600 and lag is not None and lag<150 else "WARN"
    print(f'{st:<4} {"c112-observer":<20} age={age:.0f}s block={h["last_processed_block"]} head_lag={lag} endpoint={h.get("active_endpoint")} b0_trans={h.get("b0_transitions_count")}')
except Exception as e: print(f'WARN {"c112-observer":<20} unreadable {e}')
PY
python3 - <<'PCU'
import json,subprocess
try:
    root='/home/ubuntu/base/c112/observer/'; run='observer-paid-drpc-10usd-20261014T1057Z-root-initfix-73886b60'
    j=json.loads(subprocess.check_output(['/home/ubuntu/base/c112p/venv/bin/python',root+'paid-incoming/root-initfix-20261014T1200Z-73886b60/scripts/cloud_rpc_paid_status.py','--profile',root+'profiles/'+run+'/profile.json','--module-dir',root+'modules/'+run],timeout=10))
    st='WARN' if j.get('disabled_reason') not in (None,'none','') or float(j['estimated_balance_usd'])<2 or float(j['day_usd'])>=0.57 else 'INFO'
    print(f'{st:<4} {"drpc-paid-cu":<20} day_CU={j["day_cu"]}/1900000 day_usd={j["day_usd"]}/0.57 balance_usd={j["estimated_balance_usd"]} disabled={j.get("disabled_reason")}')
except Exception as e: print(f'WARN {"drpc-paid-cu":<20} unreadable {type(e).__name__}')
PCU
s0=~/base/c112/s0; a=$(( now - $(stat -c %Y $s0/candidate_loop_heartbeat.json 2>/dev/null || echo 0) )); c=$(wc -l < $s0/candidates.jsonl 2>/dev/null)
st=OK; [ "$a" -gt 600 ] && st=WARN; [ "${c:-0}" -ge 1 ] && st=WARN
out $st s0 "heartbeat_age=${a}s candidates=${c} pipelines=$(pgrep -fc 's0_pipeline.py|s0_continuous.py')"
sup=$(pgrep -fc 'c006-timed-autofire/supervisor.py'); wat=$(pgrep -fc 'c006-timed-autofire/watcher.py')
out $([ "$sup" -ge 1 ] && [ "$wat" -ge 1 ] && echo OK || echo WARN) c006 "supervisor=$sup watcher=$wat"
snd=$(pgrep -f 's1_sender|c112.*sender' | wc -l); ctl=$(pgrep -f 'c020_controller' | wc -l)
out INFO money-procs "s1_sender=$snd c020_controller=$ctl"
out INFO box-disk "$(df -h / | awk 'NR==2{print $5" used, "$4" free"}')"
EOS

# ---- Mac-side ----
j="$V/onchain-research-data/gen/c108/sync_heartbeat.json"
st=$(python3 -c 'import json,sys;print(json.load(open(sys.argv[1])).get("status"))' "$j" 2>/dev/null); a=$(mage "$j")
out $([ "$st" = ok ] && [ "$a" -le 300 ] && echo OK || echo WARN) c108-sync "status=$st age=${a}s"
python3 - <<'PY'
import json,sys,time,datetime as d,subprocess,shlex
def head():
    import urllib.request
    try:
        r=urllib.request.urlopen(urllib.request.Request("https://base-rpc.publicnode.com",data=b'{"jsonrpc":"2.0","id":1,"method":"eth_blockNumber","params":[]}',headers={"content-type":"application/json","user-agent":"health-tick"}),timeout=8)
        return int(json.load(r)["result"],16)
    except Exception: return None
try:
    collector = "import json,pathlib; p=pathlib.Path('/home/u00/mev-research/gen/c112_base_shadow/run_7d/runtime'); assert pathlib.Path('/proc/599177').exists(), 'U26D observer 599177 exited'; h=json.loads((p/'heartbeat.json').read_text()); c=json.loads((p/'cursor.json').read_text()); g=json.loads((p/'gate.json').read_text()); h['_hb_ts']=h['timestamp_utc']; h.update({'timestamp_utc':c['updated_at_utc'],'last_processed_block':c['last_processed_block'],'total_requests':sum(e.get('total_requests',0) for e in g.get('endpoints',{}).values())}); print(json.dumps(h))"
    h=json.loads(subprocess.check_output(["ssh","-o","BatchMode=yes","-o","ConnectTimeout=10","u26d","python3 -c "+shlex.quote(collector)],timeout=20)); age=time.time()-d.datetime.fromisoformat(h["timestamp_utc"]).timestamp()
    hd=head(); lag=(hd-h["last_processed_block"]) if hd else None
    st="OK" if age<1500 and lag is not None and lag<1000 else "WARN"
    print(f'{st:<4} {"c112-shadow-U26D":<20} age={age:.0f}s block={h["last_processed_block"]} head_lag={lag} hb_age={time.time()-d.datetime.fromisoformat(h["_hb_ts"]).timestamp():.0f}s endpoint={h.get("active_endpoint")} rpc_attempts={h.get("total_requests")}')
except Exception as e: print(f'WARN {"c112-shadow-U26D":<20} unreadable {e}')
PY
python3 - "$V/codex-t2/lc-b-20261011/live/state.json" <<'PY'
import json,sys,time,datetime as d
try:
    s=json.load(open(sys.argv[1])); age=time.time()-d.datetime.fromisoformat(s["last_fetch_utc"].replace("Z","+00:00")).timestamp()
    print(f'{"OK" if age<1500 else "WARN":<4} {"lc-b":<20} last_fetch_age={age:.0f}s assets={len(s.get("assets",{}))} events={len(s.get("events",[]))}')
except Exception as e: print(f'WARN {"lc-b":<20} unreadable {e}')
PY
a=$(mage "$V/codex-t2/tmp/r017_evidence/daemon_snapshots.jsonl"); out $([ "$a" -le 2400 ] && echo OK || echo WARN) traffic-monitor "snapshot_age=${a}s"
a=$(mage ~/.cache/t2-patrol/relay.log); out $([ "$a" -le 900 ] && echo OK || echo WARN) t2-relay "log_age=${a}s"
dead=""; for p in 89640:relay 33043:traffic 80901:lc-b 78102:c112-sync 89327:c108-sync; do
  kill -0 "${p%%:*}" 2>/dev/null || dead="$dead ${p#*:}(${p%%:*})"; done
out $([ -z "$dead" ] && echo OK || echo WARN) mac-pids "${dead:-all alive}"
ag=$(pgrep -f '/\.local/bin/agy|agy-task' | wc -l | tr -d ' ')
busy=""; for s in c2-liq c2-gen c2-nevm t2-liq t2-c112; do
  tmux capture-pane -p -t $s -S -8 2>/dev/null | grep -qE "esc to inter|Working|Waiting for [0-9]+ background" && busy="$busy $s"; done
out INFO executors "agy_procs=$ag busy:${busy:- none}"
