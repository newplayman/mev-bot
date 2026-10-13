#!/bin/bash
# Read-only bounded monitor; changes only local notification state.
END=$(date -j -u -f '%Y-%m-%dT%H:%M:%S' "$1" +%s) || exit 1
. "$(dirname "$0")/guardlib.sh"
previous=''; previous_route=''; changed=$(date +%s); warned=0; failures=0
while [ "$(date +%s)" -lt "$END" ]; do
  out=$(ssh -i /Users/bendu/.ssh/aws-rh.pem -o BatchMode=yes -o ConnectTimeout=10 ubuntu@18.188.1.151 'python3 -' <<'PY'
import json
from pathlib import Path
p=Path('/home/ubuntu/ohio_research/probe-lite-state.jsonl')
r=json.loads(p.read_text().splitlines()[-1])
route=r.get('route') or r.get('last_route') or 'UNKNOWN'
route=route if route in ('rh_official','eira_az3','blockrazor_us') else 'UNKNOWN'
print(route,int(r.get('count',0)),int(bool(r.get('pending',True))))
PY
  )
  if [ "$?" -ne 0 ]; then failures=$((failures+1)); [ "$failures" -ge 3 ] && guard_fail 'Lite state 连续三次只读失败'; sleep 30; continue; fi
  failures=0; route=${out%% *}
  if [ "$out" != "$previous" ]; then changed=$(date +%s); warned=0; fi
  if [ -n "$previous_route" ] && [ "$route" != "$previous_route" ]; then "$N" "[CHECK] PROBE-LITE 路由账本变化：$out；待c2验收，非通过结论" || guard_fail '通知失败'; fi
  if [ "$warned" -eq 0 ] && [ "$(($(date +%s)-changed))" -ge 120 ]; then "$N" "[CHECK] PROBE-LITE 账本120s未推进：$out；可能完成或阻断，待c2只读验收" || guard_fail '通知失败'; warned=1; fi
  previous=$out; previous_route=$route
  sleep 30
done
