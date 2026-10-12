#!/bin/bash
# usage: alertat.sh <UTC YYYY-mm-ddTHH:MM:SS> <message>
T=$(date -j -u -f '%Y-%m-%dT%H:%M:%S' "$1" +%s); M="$2"
. "$(dirname "$0")/guardlib.sh"
while [ "$(date +%s)" -lt "$T" ]; do sleep 60; done
"$N" "$M" || guard_fail "到点发送提醒失败：$M"
