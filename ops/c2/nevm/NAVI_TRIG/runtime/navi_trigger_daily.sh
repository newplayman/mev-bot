#!/bin/bash
# NAVI daily cashflow trigger scheduler (C-002 ruling). Runs 07:10Z daily for the previous complete UTC day until 2026-11-30.
# Executes the read-only script on U26D (nice 10, 1 concurrent, stops on 429/4xx); notifies c2-nevm on TRIGGERED / GATE_STOP.
NOTIFY="/Volumes/My Passport/Local-Migrations/codex-t2/bin/t2-notify"
LOGDIR="$(cd "$(dirname "$0")" && pwd)"
END=$(date -u -j -f "%Y-%m-%dT%H:%M:%SZ" "2026-11-30T23:59:59Z" +%s)
while [ "$(date -u +%s)" -lt "$END" ]; do
  now=$(date -u +%s); today=$(date -u +%Y-%m-%d)
  next=$(date -u -j -f "%Y-%m-%dT%H:%M:%SZ" "${today}T07:10:00Z" +%s)
  [ "$now" -ge "$next" ] && next=$((next+86400))
  while [ "$(date -u +%s)" -lt "$next" ]; do sleep 300; done
  D=$(date -u -j -v-1d -f "%Y-%m-%d" "$(date -u +%Y-%m-%d)" +%Y-%m-%d)
  out=$(ssh -o ConnectTimeout=15 u26d "cd /home/u00/mev-research/nevm/navi_trig && nice -n 10 python3 -I nk_trigger/navi_daily_trigger.py --date $D --out-dir out" 2>&1 | tail -1)
  rc=$?
  echo "$(date -u +%FT%TZ) $D $out" >> "$LOGDIR/daily.log"
  case "$out" in
    TRIGGERED*) T2_NAME=cnevm "$NOTIFY" "[DONE] NAVI 触发! $out ; 详情 U26D:~/mev-research/nevm/navi_trig/out/$D/TRIGGERED.json,二级将取回并报一级(赢家/出价/延迟分布)";;
    NOT_TRIGGERED*) ;;
    *) T2_NAME=cnevm "$NOTIFY" "[BLOCKED] NAVI 每日触发器 $D 未得结果: $out (见 ops/c2/nevm/NAVI_TRIG/runtime/daily.log)";;
  esac
done
