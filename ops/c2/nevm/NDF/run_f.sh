#!/bin/bash
R="/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3"
TS=$(date -u +%Y%m%dT%H%M%SZ)
D="/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/nd/F_$TS"
mkdir -p "$D"; echo "$TS" > "$R/ops/c2/nevm/NDF/F_START_UTC.txt"
cd "$R"
nice -n 10 python3 -u tools/onchain_research/nd_hl_passive_f.py --config ops/c2/nevm/NDF/CONFIG_F.json --data-dir "$D" --hours ${HOURS:-168} --max-errors ${MAXERR:-5} > ops/c2/nevm/NDF/collector_7d.log 2>&1
rc=$?
T2_NAME=cnevm "/Volumes/My Passport/Local-Migrations/codex-t2/bin/t2-notify" "[BLOCKED] ND-F 采集器退出 rc=$rc，见 ops/c2/nevm/NDF/collector_7d.log，待c2-nevm处理"
