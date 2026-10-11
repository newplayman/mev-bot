#!/bin/bash
PID=$(cat "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/c2/nevm/NJ_MIDNIGHT2/agy.pid")
until ! kill -0 "$PID" 2>/dev/null; do sleep 30; done
T2_NAME=cnevm "/Volumes/My Passport/Local-Migrations/codex-t2/bin/t2-notify" "[DONE] NJ_MIDNIGHT2 agy-medium 已退出,待二级验收"
