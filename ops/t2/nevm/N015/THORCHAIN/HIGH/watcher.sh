#!/bin/sh
set -eu
while kill -0 "$1" 2>/dev/null; do sleep 30; done
export T2_ART="$2"
"/Volumes/My Passport/Local-Migrations/codex-t2/bin/t2-notify" "[DONE]/[BLOCKED] N015-$3 finite runner exited; inspect $4/ENDED.json and independent worktree delivery; pending T2 acceptance"
