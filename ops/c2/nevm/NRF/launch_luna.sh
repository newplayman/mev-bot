#!/bin/bash
set -eu
export CODEX_HOME="/Volumes/My Passport/Local-Migrations/codex-t2/home"
export TMPDIR="/Volumes/My Passport/Local-Migrations/codex-t2/tmp"
exec /opt/homebrew/bin/codex exec -C "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-c2nevm-nrf-20261013" -c model=gpt-6-luna -c model_reasoning_effort=high -c approval_policy=never -c sandbox_mode=danger-full-access - < "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/c2/nevm/NRF/SPEC.md"
