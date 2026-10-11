#!/bin/bash
# usage: dispatch.sh <worktree> <abs spec> <tag> [model]
set -eu
WT="$1"; SPEC="$2"; TAG="$3"; MODEL="${4:-gemini-3.8-flash-medium}"
BASE="/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/c2/liq"
LOGD="/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/logs"; mkdir -p "$LOGD"
LOG="$LOGD/$TAG-$(date -u +%H%M).log"
OUT=$(~/.local/bin/agy-task "$WT" "$SPEC" "$LOG" "$MODEL")
PID=$(echo "$OUT" | sed -n 's/.*pid=\([0-9]*\).*/\1/p')
nohup bash "$BASE/bin/pidwatch.sh" "$PID" "[DONE] $TAG agy($MODEL) PID$PID 已退出，待 c2-liq 验收" 30 > "$LOGD/$TAG-guard.out" 2>&1 &
echo "tag=$TAG pid=$PID guard=$! log=$LOG"
