#!/bin/zsh
# Tier-1 special watcher (T1D §0 rewrite): exits to wake tier-1 on
#  - c112 (t2-c112) money/blocked events
#  - cgen "R9/R10/原文已出" style
#  - cliq RH would-send (non-zero) or deploy 原文 ready
#  - t2-c112 / t2-liq pane prompts (proceed/login)
#  - optional: t2-c112 idle >= IDLE_MIN (0 = off)
# usage: t1-watch.sh <start_line> [heartbeat_s] [idle_min]
F="/Volumes/My Passport/Local-Migrations/codex-t2/logs/alerts.jsonl"
START=${1:-$(wc -l < "$F")}; HB=${2:-3600}; IDLE_MIN=${3:-0}
END=$(( $(date +%s) + HB )); idle_since=""
while [ $(date +%s) -lt $END ]; do
  OUT=$(tail -n +$((START+1)) "$F" | python3 -c '
import sys,json,re
for l in sys.stdin:
    try: r=json.loads(l)
    except Exception: continue
    m=r.get("msg","") or ""; env=r.get("env_name") or r.get("name")
    hit=None
    if env=="c112" and re.search(r"BLOCKED|NEED-APPROVAL|ESCALATE|上链|0x[0-9a-fA-F]{64}|发送|回滚|失败|原文|余额|STOP", m): hit="C112"
    elif env=="liq": hit="T2LIQ"  # RH standing envelope live: every t2-liq message wakes tier-1
    elif env=="cgen" and re.search(r"R9|R10|原文已出|原文", m): hit="CGEN"
    elif env=="cliq":
        mm=re.sub(r"WOULD[-_ ]?SEND-R\d+","",m,flags=re.I)
        if re.search(r"would[-_ ]?send(_count)?\s*[=:：]?\s*[1-9](?!\d{3})|[1-9]\d*\s*(笔|条|个|次)?\s*would[-_ ]?send|影子.{0,6}命中", mm, re.I): hit="WOULD_SEND"
        elif re.search(r"部署原文|原文已出|原文.{0,8}(就绪|已出|交一级|待终审)", m): hit="DEPLOY_TEXT"
    if hit: print("ALERT", hit, r.get("ts"), env, m[:600].replace("\n"," "))')
  if [ -n "$OUT" ]; then
    if [ -z "$BATCHED" ]; then BATCHED=1; sleep 25; continue; fi  # batch raw + turn-summary pair into one wake
    echo "$OUT"; echo "NEXT_START=$(wc -l < "$F")"; exit 0; fi
  for s in t2-c112 t2-liq; do
    tmux has-session -t $s 2>/dev/null || { echo "SESSION_GONE $s"; echo "NEXT_START=$(wc -l < "$F")"; exit 0; }
    if tmux capture-pane -p -t $s -S -12 | grep -qE "Do you want to proceed|Please run /login|Login expired"; then echo "PROMPT $s"; echo "NEXT_START=$(wc -l < "$F")"; exit 0; fi
  done
  if [ "$IDLE_MIN" -gt 0 ]; then
    now=$(date +%s)
    if tmux capture-pane -p -t t2-c112 -S -8 | grep -qE "esc to inter|Waiting for [0-9]+ background"; then idle_since=""; else
      [ -z "$idle_since" ] && idle_since=$now
      if [ $(( (now-idle_since)/60 )) -ge $IDLE_MIN ]; then echo "IDLE t2-c112 $(( (now-idle_since)/60 ))min"; echo "NEXT_START=$(wc -l < "$F")"; exit 0; fi
    fi
  fi
  sleep 20
done
echo "HEARTBEAT NEXT_START=$(wc -l < "$F")"
