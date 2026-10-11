#!/bin/bash
# Finite SSH watcher. It polls a durable terminal status marker, never kill-0 on a child.
set -euo pipefail
GUARD_PID_EXPECTED=${1:?guard PID required}
RETURN_ROOT=${2:?new external return directory required}
MAX_SECONDS=${3:-72000}
TASK_ROOT=/home/u00/mev-research/nevm/t106_nc
REMOTE_CONTROL="$TASK_ROOT/control"
REMOTE_DATA="$TASK_ROOT/snapshot_final/data"
SOURCE_DATA=/Volumes/My\ Passport/Local-Migrations/onchain-research-data/nevm/nc/20261011T055925Z/campaign_20261011T064927Z
SOURCE_REPO=/Volumes/My\ Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3
NOTIFIER="/Volumes/My Passport/Local-Migrations/codex-t2/bin/t2-notify"
SECONDS=0
terminal=""
notified=0
notify() {
  label=$1; message=$2
  T2_NAME=nevm T2_ART="$SOURCE_REPO" "$NOTIFIER" "[$label] MIGRATE_T106 $message"
  notified=1
}
on_exit() {
  rc=$?
  if (( rc != 0 && notified == 0 )); then
    trap - EXIT
    T2_NAME=nevm T2_ART="$SOURCE_REPO" "$NOTIFIER" "[BLOCKED] MIGRATE_T106 watcher exited rc=$rc before completed return-sync/notification; inspect its log and remote status"
  fi
}
trap on_exit EXIT
while (( SECONDS < MAX_SECONDS )); do
  status=$(ssh -o BatchMode=yes -o ConnectTimeout=8 u26d "test -r '$REMOTE_CONTROL/status.log' && tail -n 1 '$REMOTE_CONTROL/status.log'" 2>/dev/null || true)
  case "$status" in
    STATE=EXIT\ *) terminal="$status"; break ;;
  esac
  sleep 30
done
if [[ -z "$terminal" ]]; then
  notify BLOCKED "finite watcher reached its bounded wait ($MAX_SECONDS s); remote status remains unknown, no process signal sent"
  exit 30
fi
if [[ -e "$RETURN_ROOT" ]]; then echo "BLOCKED return directory already exists: $RETURN_ROOT"; exit 31; fi
mkdir -p "$RETURN_ROOT/data" "$RETURN_ROOT/control"
rsync -a "u26d:$REMOTE_DATA/" "$RETURN_ROOT/data/"
rsync -a "u26d:$REMOTE_CONTROL/" "$RETURN_ROOT/control/"
python3 - "$RETURN_ROOT/data" "$RETURN_ROOT/control/return_sha256.json" <<'PY'
import hashlib,json,os,sys
root,listing_path=sys.argv[1:]; listing=json.load(open(listing_path)); checked=0; valid=True
for row in listing['files']:
 path=os.path.join(root,row['path']); h=hashlib.sha256(); size=0
 with open(path,'rb') as f:
  for block in iter(lambda:f.read(1024*1024),b''): h.update(block); size+=len(block)
 valid = valid and size==row['bytes'] and h.hexdigest()==row['sha256']; checked+=1
valid = valid and checked==len(listing['files'])
result='PASS' if valid else 'FAIL'
print(f"return_sha_verification={result} files={checked} bytes={listing['bytes']}")
if not valid: raise SystemExit(5)
PY
# Preserve every remote result under RETURN_ROOT; add only previously absent paths to raw source.
rsync -a --ignore-existing "$RETURN_ROOT/data/" "$SOURCE_DATA/"
classification=$(python3 - "$RETURN_ROOT/data/manifest.json" "$terminal" <<'PY'
import json,sys
try: m=json.load(open(sys.argv[1])); status=m.get('status','UNKNOWN')
except Exception: status='UNKNOWN'
rc='rc=0' in sys.argv[2]
print('DONE' if rc and status=='COMPLETE' else 'BLOCKED')
print(f'manifest_status={status}')
PY
)
label=$(printf '%s\n' "$classification" | head -n 1)
result=$(printf '%s\n' "$classification" | tail -n 1)
notify "$label" "remote campaign exited; $result; remote raw snapshot preserved at $RETURN_ROOT/data and non-overwriting merge attempted into original external source; inspect control/status.log and manifest"
printf 'terminal=%s\n%s\nreturn_root=%s\n' "$terminal" "$classification" "$RETURN_ROOT"
