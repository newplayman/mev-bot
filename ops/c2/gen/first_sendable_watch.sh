#!/usr/bin/env bash
# Poll new box every 60 s; ESCALATE once when S0 writes its first sign-only record (tier-1 15:00Z).
N="/Volumes/My Passport/Local-Migrations/codex-t2/bin/t2-notify"
last_role_state=""
while true; do
  r=$(ssh -o ConnectTimeout=10 -i ~/.ssh/aws-rh.pem ubuntu@18.188.1.151 'cd ~/base/c112/s0; n=$( [ -f continuous_signed.jsonl ] && wc -l < continuous_signed.jsonl || echo 0); p=$(pgrep -fc "[p]ython.*[/]s0_pipeline[.]py([[:space:]]|$)"); c=$(pgrep -fc "[p]ython.*[/]s0_continuous[.]py([[:space:]]|$)"); echo "$n $p $c"; if [ "$n" -gt 0 ]; then ~/base/c112p/venv/bin/python - <<"P"
import json
s=json.loads(open("continuous_signed.jsonl").readline())
c=[json.loads(l) for l in open("candidates.jsonl") if l.strip()]
m=[x for x in c if x.get("market_id","").lower()==str(s.get("market_id","")).lower() and x.get("borrower","").lower()==str(s.get("borrower","")).lower()] or c[-1:]
x=m[-1] if m else {}
print("market",x.get("market_id"),"borrower",x.get("borrower"),"repay_usd",x.get("repay_usd"),"est_profit_usd",x.get("est_profit_usd"),"| signed",json.dumps({k:s.get(k) for k in ("event_id","tx_hash","signal_block","candidate_frame_index","priority_fee_wei","broadcast")}))
P
fi' 2>/dev/null)
  set -- $r
  role_state="${2:-UNKNOWN}:${3:-UNKNOWN}"
  printf '%s S0_ROLE pipeline=%s/1 continuous=%s/1\n' "$(date -u +%FT%TZ)" "${2:-UNKNOWN}" "${3:-UNKNOWN}"
  if [ "$role_state" != "1:1" ]; then
    if [ "$role_state" != "$last_role_state" ]; then T2_NAME=cgen "$N" "[BLOCKED] 新机 S0 角色缺失 pipeline=${2:-UNKNOWN}/1 continuous=${3:-UNKNOWN}/1；observer不在此计数，LIVE关，不自动重启"; fi
    last_role_state="$role_state"; sleep 60; continue
  fi
  if [ -n "$last_role_state" ] && [ "$last_role_state" != "1:1" ]; then T2_NAME=cgen "$N" "[DONE] 新机 S0 角色恢复 pipeline=1/1 continuous=1/1；仅存活，不代表LIVE资格"; fi
  last_role_state="$role_state"
  if [ "${1:-0}" -gt 0 ]; then T2_NAME=cgen "$N" "[ESCALATE] S0 首条本可发送 $(date -u +%FT%TZ)：$(echo "$r" | tail -n 1 | cut -c1-420)"; exit 0; fi
  sleep 60
done
