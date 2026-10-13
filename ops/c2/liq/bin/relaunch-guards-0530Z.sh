#!/bin/bash
# c2-liq 05:3xZ: replace guards with setsid-detached copies (codex c2 takeover)
cd "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3" || exit 1
B=ops/c2/liq/bin; R=ops/c2/liq/runtime
mkdir -p $R
kill 47173 47191 59032 73582 26076 2>/dev/null; sleep 1
echo "journalwatch $($B/detach.sh $R/journalwatch.log bash $B/journalwatch.sh 174 2026-10-13T14:00:00)"
echo "c020feedwatch $($B/detach.sh $R/feedwatch.log bash $B/c020feedwatch.sh 2026-10-13T14:00:00)"
echo "predwatch $($B/detach.sh $R/predwatch.log bash $B/predwatch.sh)"
echo "pidwatch-c036r2 $($B/detach.sh $R/pidwatch-c036r2.log bash $B/pidwatch.sh 676342 '[DONE] c2-liq C036-R2 扫描器 676342 已退出（或 ssh 失败），待二级验收' 120 d3-111-claude)"
echo "alertat-LB $($B/detach.sh $R/alertat-lb.log bash $B/alertat.sh 2026-10-18T23:00:00 '[DONE] [CHECK] c2-liq L-B 周日监控提醒：10/18 周日 23:30–01:00Z 低成本观测（LB-STANDBY_CN.md）')"
