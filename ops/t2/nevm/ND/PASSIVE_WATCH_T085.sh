#!/bin/sh
# Finite watcher for one isolated collector process group. Never restarts it.
set -eu
if [ "$#" -ne 3 ]; then
  echo "usage: ND-WATCH.sh PID DEADLINE_EPOCH DATA_DIR" >&2
  exit 2
fi
WATCH_PID="$1"
DEADLINE_EPOCH="$2"
DATA_DIR="$3"
T2_NOTIFY="/Volumes/My Passport/Local-Migrations/codex-t2/bin/t2-notify"
T2_ART="/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3"
LAST_DAILY=""
TERMINAL_NOTIFIED=0
notify_once() {
  MESSAGE="$1"
  T2_ART="$T2_ART" "$T2_NOTIFY" "$MESSAGE" >/dev/null 2>&1 || true
  if command -v osascript >/dev/null 2>&1; then
    osascript -e "display notification \"$MESSAGE\" with title \"ND passive observer\"" >/dev/null 2>&1 || true
  fi
}
event() {
  EVENT_NAME="$1"
  EVENT_DETAIL="$2"
  printf '{"utc":"%s","event":"%s","detail":"%s","pid":%s}\n' "$(date -u '+%Y-%m-%dT%H:%M:%SZ')" "$EVENT_NAME" "$EVENT_DETAIL" "$WATCH_PID" >> "$DATA_DIR/watcher-events.jsonl"
}
terminate_owned_group() {
  GROUP_ID="$(ps -o pgid= -p "$WATCH_PID" 2>/dev/null | tr -d ' ')"
  if [ -z "$GROUP_ID" ] || [ "$GROUP_ID" != "$WATCH_PID" ]; then
    event "term_skipped_group_not_owned" "observed_pgid=$GROUP_ID"
    return
  fi
  kill -TERM -"$GROUP_ID" 2>/dev/null || true
  event "term_sent" "pgid=$GROUP_ID"
  COUNT=0
  while [ "$COUNT" -lt 10 ] && kill -0 "$WATCH_PID" 2>/dev/null; do sleep 1; COUNT=$((COUNT+1)); done
  if kill -0 "$WATCH_PID" 2>/dev/null; then
    kill -KILL -"$GROUP_ID" 2>/dev/null || true
    event "kill_sent_after_10s" "pgid=$GROUP_ID"
  fi
}
while :; do
  NOW="$(date -u +%s)"
  LATEST=""
  for REPORT in "$DATA_DIR"/daily_*.md; do
    [ -f "$REPORT" ] || continue
    LATEST="$REPORT"
  done
  if [ -n "$LATEST" ] && [ "$LATEST" != "$LAST_DAILY" ]; then
    event "daily_report" "$LATEST"
    notify_once "[DONE] N-D daily report: $LATEST"
    LAST_DAILY="$LATEST"
  fi
  if [ "$NOW" -ge "$DEADLINE_EPOCH" ]; then
    terminate_owned_group
    event "hard_deadline" "deadline_epoch=$DEADLINE_EPOCH"
    if [ "$TERMINAL_NOTIFIED" -eq 0 ]; then notify_once "[DONE] N-D seven-day deadline reached; partial reports: $DATA_DIR"; TERMINAL_NOTIFIED=1; fi
    break
  fi
  if ! kill -0 "$WATCH_PID" 2>/dev/null; then
    if [ "$TERMINAL_NOTIFIED" -eq 0 ]; then
      event "collector_terminal" "$DATA_DIR"
      notify_once "[BLOCKED] N-D collector ended before deadline; evidence: $DATA_DIR"
      TERMINAL_NOTIFIED=1
    fi
    break
  fi
  sleep 60
done
