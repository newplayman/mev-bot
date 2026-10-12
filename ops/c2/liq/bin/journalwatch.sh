#!/bin/bash
# usage: journalwatch.sh <start_line> <until UTC YYYY-mm-ddTHH:MM:SS>
# read-only: poll new box shared R028 journal every 30 s; notify on RUN_START / first SETTLED / UNKNOWN / RECONCILED_NOT_ONCHAIN / BLOCKED-like / run end; summary counts
S="$1"; END=$(date -j -u -f '%Y-%m-%dT%H:%M:%S' "$2" +%s)
. "$(dirname "$0")/guardlib.sh"
seen=$S; fails=0; settled=0
while [ "$(date -u +%s)" -lt "$END" ]; do
  out=$(ssh -i ~/.ssh/aws-rh.pem -o BatchMode=yes -o ConnectTimeout=10 ubuntu@18.188.1.151 "tail -n +$((seen+1)) ~/ohio_research/c006-timed-autofire/timed-journal.jsonl" 2>/dev/null; echo "RC=$?")
  rc=$(echo "$out" | tail -1 | sed -n 's/^RC=//p')
  if [ "$rc" != "0" ]; then fails=$((fails+1)); [ "$fails" -ge 10 ] && guard_fail "连续 10 次读不到新机 journal"; sleep 30; continue; fi
  fails=0
  rows=$(echo "$out" | sed '$d')
  if [ -n "$rows" ]; then
    n=$(echo "$rows" | grep -c .)
    msg=$(echo "$rows" | python3 -c '
import sys,json,collections
c=collections.Counter(); ev=[]
for l in sys.stdin:
    try: d=json.loads(l)
    except Exception: ev.append("MALFORMED"); continue
    st=d.get("status",""); c[st]+=1
    if st in ("RUN_START","UNKNOWN","RECONCILED_NOT_ONCHAIN") or "BLOCK" in st or "ABORT" in st or st.startswith("RUN_END"):
        ev.append(f"{d.get("timestamp_utc","")[11:19]} {st} nonce={d.get("nonce")} {d.get("errorclass","")} {d.get("run_id","")}")
print("; ".join(ev[:6]) + " | counts " + ",".join(f"{k}:{v}" for k,v in c.most_common()))') || guard_fail "journal 解析脚本出错"
    [ -n "$msg" ] || guard_fail "journal 解析结果为空"
    s_new=$(echo "$rows" | grep -c '"status": *"SETTLED"')
    if echo "$msg" | grep -qE "RUN_START|UNKNOWN|RECONCILED|BLOCK|ABORT|RUN_END" || { [ "$settled" -eq 0 ] && [ "$s_new" -gt 0 ]; }; then
      "$N" "[CHECK] c2-liq journalwatch +$n 行：$msg" || guard_fail "通知失败"
    fi
    settled=$((settled+s_new)); seen=$((seen+n))
  fi
  sleep 30
done
