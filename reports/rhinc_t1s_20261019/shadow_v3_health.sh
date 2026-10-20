#!/bin/sh
# Read-only health check for RH shadow v3 (runs shadow_v3_health.py on amd-mi50).
# Never starts, stops or edits the observer.
exec ssh -o BatchMode=yes -o ConnectTimeout=10 d3-111-claude 'python3 /data2/t1s_accept_20261019/shadow_v3_health.py'
