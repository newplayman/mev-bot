#!/bin/bash
# usage: pidwatch.sh <pid> <message> [interval_s] [ssh_host]
P="$1"; M="$2"; I="${3:-30}"; H="${4:-}"
N="/Volumes/My Passport/Local-Migrations/codex-t2/bin/t2-notify"
if [ -n "$H" ]; then
  while ssh -o BatchMode=yes -o ConnectTimeout=15 "$H" "kill -0 $P" 2>/dev/null; do sleep "$I"; done
else
  while kill -0 "$P" 2>/dev/null; do sleep "$I"; done
fi
"$N" "$M"
