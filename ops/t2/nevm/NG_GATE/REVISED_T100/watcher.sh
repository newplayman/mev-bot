#!/bin/sh
set -eu
while kill -0 "$1" 2>/dev/null; do sleep 30; done
export T2_ART="$2"
"/Volumes/My Passport/Local-Migrations/codex-t2/bin/t2-notify" "[DONE]/[BLOCKED] NG_GATE evidence medium revised T100 executor exited; inspect $3/ENDED.json and worker RESULT/DELIVERY"
