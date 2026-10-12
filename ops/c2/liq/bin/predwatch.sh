#!/bin/bash
# c2-liq: read-only watcher; notify on each NEW row appended to C109 predicted_times.jsonl (Mac synced copy)
P="/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c108/predicted_times.jsonl"
. "$(dirname "$0")/guardlib.sh"
D="$(dirname "$P")"
ls "$D" >/dev/null 2>&1 || guard_fail "启动时读不了 $D"
if [ -e "$P" ]; then seen=$(wc -l < "$P" 2>/dev/null | tr -d ' ') || guard_fail "读 predicted_times.jsonl 失败"; [ -n "$seen" ] || guard_fail "读 predicted_times.jsonl 失败"; else seen=0; fi
echo "$(date -u +%H:%M:%SZ) start seen=$seen"
while true; do
  ls "$D" >/dev/null 2>&1 || guard_fail "读不了 $D（磁盘权限/卸载）"
  if [ -e "$P" ]; then
    n=$(wc -l < "$P" 2>/dev/null | tr -d ' '); [ -n "$n" ] || guard_fail "读 predicted_times.jsonl 失败"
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
