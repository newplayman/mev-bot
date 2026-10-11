#!/bin/bash
# usage: filewatch.sh <glob-dir> <name-pattern> <message>   (polls every 60s until a matching file appears in any git worktree dir given)
DIR="$1"; PAT="$2"; MSG="$3"; N="/Volumes/My Passport/Local-Migrations/codex-t2/bin/t2-notify"
while true; do
  hit=$(/usr/bin/find "$DIR" -maxdepth 6 -path '*/node_modules' -prune -o -name "$PAT" -print 2>/dev/null | head -1)
  [ -n "$hit" ] && { "$N" "$MSG
$hit"; exit 0; }
  sleep 60
done
