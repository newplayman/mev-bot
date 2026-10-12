#!/bin/bash
# usage: inboxgrep.sh <file> <fixed-string> <message> [deadline UTC YYYY-mm-ddTHH:MM:SS]
# polls 60s; notifies once when the count of <fixed-string> in <file> exceeds the count at start
F="$1"; S="$2"; M="$3"; N="/Volumes/My Passport/Local-Migrations/codex-t2/bin/t2-notify"
D=${4:+$(date -j -u -f '%Y-%m-%dT%H:%M:%S' "$4" +%s)}
B=$(grep -cF -- "$S" "$F" 2>/dev/null || echo 0)
while true; do
  C=$(grep -cF -- "$S" "$F" 2>/dev/null || echo 0)
  [ "$C" -gt "$B" ] && { "$N" "$M"; exit 0; }
  [ -n "$D" ] && [ "$(date +%s)" -ge "$D" ] && exit 0
  sleep 60
done
