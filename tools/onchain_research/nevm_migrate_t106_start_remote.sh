#!/bin/bash
# Dry-run by default; --execute is only for the reviewed second-level controller.
set -euo pipefail
MODE=${1:---dry-run}
OTHER_NEVM_BYTES=${2:-}
ROOT=/home/u00/mev-research/nevm/t106_nc
GUARD="$ROOT/code/tools/onchain_research/nevm_migrate_t106_remote_guard.sh"
CONTROL="$ROOT/control"
if [[ "$MODE" != --dry-run && "$MODE" != --execute ]]; then echo "usage: $0 [--dry-run|--execute]"; exit 2; fi
if [[ "$(hostname)" != U26D || ! -x "$GUARD" ]]; then echo "BLOCKED host or guard mismatch"; exit 10; fi
if [[ -e "$CONTROL/guard.pid" || -e "$CONTROL/status.log" || -e "$CONTROL/guard.out" || -e "$CONTROL/return_sha256.json" ]]; then echo "BLOCKED existing control state; refusing to overwrite"; exit 11; fi
printf 'host=%s root=%s guard=%s mode=%s\n' "$(hostname)" "$ROOT" "$GUARD" "$MODE"
echo "launch=bounded guard; nice 10; vmem 3GiB; task RSS<=3GiB; nevm research RSS<=6GiB; sample interval 10s; absolute deadline=2026-10-12T06:50:21.650437Z; shared requests<=300000; data budget<=8GiB"
if [[ "$MODE" == --dry-run ]]; then exit 0; fi
if [[ ! "$OTHER_NEVM_BYTES" =~ ^[0-9]+$ ]]; then echo "BLOCKED reviewed other-nevm data bytes required"; exit 9; fi
mkdir -p "$CONTROL"
nohup /bin/bash "$GUARD" "$OTHER_NEVM_BYTES" > "$CONTROL/guard.out" 2>&1 < /dev/null &
pid=$!
printf 'guard_pid=%s\n' "$pid"
for _ in $(seq 1 30); do
  [[ -s "$CONTROL/guard.pid" ]] && [[ -s "$CONTROL/status.log" ]] && break
  sleep 1
done
if [[ ! -s "$CONTROL/guard.pid" || ! -s "$CONTROL/status.log" ]]; then echo "BLOCKED guard did not publish startup evidence within 30s; inspect guard.out"; exit 12; fi
printf 'started_guard_pid=%s\n' "$(cat "$CONTROL/guard.pid")"
printf 'collector_pid=%s\n' "$(cat "$CONTROL/collector.pid")"
tail -n 2 "$CONTROL/status.log"
