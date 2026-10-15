#!/bin/zsh
# Wrap t2-patrol: after an ALERT, wait 25 s and do one more scan so the raw message and
# its agent-turn-complete summary arrive in a single wake. usage: patrol-wrap.sh <start>
export PATROL_STRICT=1 SKIP_COMMITS=1 WATCH_SESSIONS="c2-liq c2-gen"
F="/Volumes/My Passport/Local-Migrations/codex-t2/logs/alerts.jsonl"
OUT=$(~/.local/bin/t2-patrol "$1" 60 1800)
echo "$OUT" | grep -v '^NEXT_START='
FINAL=$(echo "$OUT" | sed -n 's/.*NEXT_START=[[:space:]]*//p' | tail -1)
if echo "$OUT" | grep -q '^ALERT'; then
  sleep 25
  N2=$(wc -l < "$F" | tr -d ' ')
  ~/.local/bin/t2-patrol "$FINAL" 60 1 | grep '^ALERT'   # one scan of lines after the first wake
  FINAL=$N2
fi
echo "NEXT_START=$FINAL"
