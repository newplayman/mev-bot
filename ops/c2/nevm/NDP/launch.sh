#!/bin/bash
A="/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/c2/nevm/NDP"
W="/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-c2nevm-nc-verify"
~/.local/bin/agy-task "$W" "$A/SPEC.md" "$A/agy-medium.log" gemini-3.8-flash-medium > "$A/launch.out" 2>&1
