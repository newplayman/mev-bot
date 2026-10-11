#!/bin/sh
set -eu
while kill -0 "$1" 2>/dev/null; do sleep 60; done
export T2_ART="$2"
"/Volumes/My Passport/Local-Migrations/codex-t2/bin/t2-notify" "[DONE]/[BLOCKED] Sui count-only daily T112 scheduler exited; inspect runtime log and daily evidence; deadline 2026-11-10T07:00Z"
