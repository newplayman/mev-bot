#!/bin/bash
# usage: filewatch.sh <dir> <name-pattern> <message>   (polls every 60s until a matching file appears; fail-closed if dir unreadable)
DIR="$1"; PAT="$2"; MSG="$3"
. "$(dirname "$0")/guardlib.sh"
while true; do
  ls "$DIR" >/dev/null 2>&1 || guard_fail "读不了 $DIR（磁盘权限/卸载）"
  hit=$(/usr/bin/find "$DIR" -maxdepth 6 -path '*/node_modules' -prune -o -name "$PAT" -print 2>/dev/null | head -1)
  [ -n "$hit" ] && { "$N" "$MSG
$hit" || guard_fail "通知发送失败：$MSG"; exit 0; }
  sleep 60
done
