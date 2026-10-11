#!/bin/bash
# c2-liq: read-only watcher; notify on each NEW row appended to C109 predicted_times.jsonl (Mac synced copy)
P="/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c108/predicted_times.jsonl"
N="/Volumes/My Passport/Local-Migrations/codex-t2/bin/t2-notify"
seen=$( [ -f "$P" ] && wc -l < "$P" | tr -d ' ' || echo 0 )
echo "$(date -u +%H:%M:%SZ) start seen=$seen"
while true; do
  if [ -f "$P" ]; then
    n=$(wc -l < "$P" | tr -d ' ')
    if [ "$n" -lt "$seen" ]; then "$N" "[BLOCKED] c2-liq predwatch：predicted_times.jsonl 行数减少（$seen→$n），文件被截断/替换"; seen=$n; fi
    if [ "$n" -gt "$seen" ]; then
      new=$(sed -n "$((seen+1)),${n}p" "$P" | python3 -c '
import sys,json,time
for l in sys.stdin:
    try: r=json.loads(l)
    except Exception: print("MALFORMED"); continue
    if r.get("status")=="NEW": print(f"{r.get(\"pred_id\")} ts_target={r.get(\"ts_target\")}(in {round(float(r.get(\"ts_target\",0))-time.time())}s) lead_s={r.get(\"lead_s\")} hf={r.get(\"hf_now\")}")')
      seen=$n
      [ -n "$new" ] && "$N" "[DONE] c2-liq predwatch：C109 新预测 NEW
$new"
    fi
  fi
  sleep 2
done
