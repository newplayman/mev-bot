#!/bin/bash
# usage: inboxgrep.sh <file> <fixed-string> <message> [deadline UTC YYYY-mm-ddTHH:MM:SS]
# polls 60s; notifies once when the count of <fixed-string> in <file> exceeds the count at start
F="$1"; S="$2"; M="$3"
. "$(dirname "$0")/guardlib.sh"
ls "$(dirname "$F")" >/dev/null 2>&1 || guard_fail "读不了 $(dirname "$F")"
D=${4:+$(date -j -u -f '%Y-%m-%dT%H:%M:%S' "$4" +%s)}
B=$(grep -cF -- "$S" "$F" 2>/dev/null || echo 0)
while true; do
  ls "$(dirname "$F")" >/dev/null 2>&1 || guard_fail "读不了 $(dirname "$F")（磁盘权限/卸载）"
  C=$(grep -cF -- "$S" "$F" 2>/dev/null || echo 0)
  [ "$C" -gt "$B" ] && { "$N" "$M" || guard_fail "通知发送失败"; exit 0; }
  [ -n "$D" ] && [ "$(date +%s)" -ge "$D" ] && exit 0
  sleep 60
done
