#!/bin/bash
# usage: alertat.sh <UTC YYYY-mm-ddTHH:MM:SS> <message>
T=$(date -j -u -f '%Y-%m-%dT%H:%M:%S' "$1" +%s); M="$2"
N="/Volumes/My Passport/Local-Migrations/codex-t2/bin/t2-notify"
while [ "$(date +%s)" -lt "$T" ]; do sleep 60; done
"$N" "$M"
