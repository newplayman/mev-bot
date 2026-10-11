#!/bin/sh
set -eu
while kill -0 "$1" 2>/dev/null; do sleep 30; done
export T2_ART="$2"
"/Volumes/My Passport/Local-Migrations/codex-t2/bin/t2-notify" "[DONE]/[BLOCKED] NE one-time luna high T091 executor exited; inspect $3/ENDED.json and independent worker RESULT/DELIVERY; T2 acceptance required"
