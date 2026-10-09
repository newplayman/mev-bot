#!/usr/bin/env bash
# R017: wsNET 链上流量与清算流 30min 巡检启动脚本
# 硬截止时间: 2026-10-16T23:59:59Z, RPS均值 <= 0.1
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../../../.." && pwd)"
cd "$REPO_ROOT"

RPC_URL="${RPC_URL:-https://rpc.mainnet.chain.robinhood.com}"
ACCOUNTS_FILE="/Volumes/My Passport/Local-Migrations/onchain-research-data/20261009/T5/raw/positions_rh.json"
LOCK_FILE="/Volumes/My Passport/Local-Migrations/codex-t2/tmp/liq_r017_daemon.lock"
STATE_FILE="/Volumes/My Passport/Local-Migrations/codex-t2/tmp/liq_r017_state.json"
OUTPUT_FILE="/Volumes/My Passport/Local-Migrations/codex-t2/tmp/r017_evidence/daemon_snapshots.jsonl"
NOTIFY_BIN="/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-t2tools/bin/t2-notify"
UNTIL_UTC="2026-10-16T23:59:59Z"
INTERVAL=1800
RPS=0.1

echo "[R017 Daemon Launch] Starting bounded watch daemon..."
echo "[Config] RPC=$RPC_URL, interval=${INTERVAL}s, rps=$RPS, until=$UNTIL_UTC"

exec python3 -m bot.liq_wsnet.traffic_monitor \
  --onchain \
  --watch \
  --interval "$INTERVAL" \
  --until "$UNTIL_UTC" \
  --rpc-url "$RPC_URL" \
  --rpc-rps "$RPS" \
  --accounts-file "$ACCOUNTS_FILE" \
  --lock-file "$LOCK_FILE" \
  --state-file "$STATE_FILE" \
  --output "$OUTPUT_FILE" \
  --notify-bin "$NOTIFY_BIN"
