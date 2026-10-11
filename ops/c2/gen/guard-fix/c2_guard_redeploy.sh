#!/bin/bash
# Run on AMD (d3-111-claude) after copying guard_c2.py to /tmp/guard_c2.py.
# Restores the accepted guard (strict eth_syncing=false) + the "--" argv fix,
# keeps the unapproved file as evidence, runs tests, restarts the own guardian.
set -euo pipefail
G=/home/d3/mev-research/gen/node-load-guard
cd "$G"
mv guard.py guard.py.unapproved-20261011T1531Z
cp /tmp/guard_c2.py guard.py
sha256sum guard.py   # expect 4d9b1b6a63b06381537cbe5011080d11b71e994f1d56805d52a309e91297260b
nice -n 10 python3 -m unittest discover -s tests -t . 2>&1 | tail -4
OLD=$(python3 -c 'import json;print(json.load(open("guardian.json"))["pid"])')
ST=$(awk '{print $22}' /proc/$OLD/stat); CW=$(readlink /proc/$OLD/cwd); CM=$(cat /proc/$OLD/comm)
echo "old $OLD start $ST cwd $CW comm $CM"
if [ "$ST" = "11649125" ] && [ "$CW" = "$G" ] && [ "$CM" = "python3" ]; then kill -TERM "$OLD"; fi
sleep 2; test -d /proc/$OLD && echo "old still alive" || echo "old exited"
setsid nohup nice -n 10 python3 guard.py watch --interval 5 > guardian_c2.log 2>&1 < /dev/null &
sleep 4; cat guardian.json; echo; cat heartbeat.json
# Then on Mac: mac_exit_watch.sh d3-111-claude <new pid> <new start> 1000 <state file>
