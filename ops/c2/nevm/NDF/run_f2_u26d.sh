#!/bin/bash
# runs on u26d. usage: HOURS=153 MAXERR=75 ./run_f2_u26d.sh
cd /home/u00/mev-research/nevm/ndf
TS=$(date -u +%Y%m%dT%H%M%SZ); D=/home/u00/mev-research/nevm/ndf/F2_$TS
mkdir -p "$D"; echo "$TS" > F2_START_UTC.txt
ulimit -v 3145728
nice -n 10 python3 -u nd_hl_passive_f.py --config CONFIG_F2.json --data-dir "$D" --hours ${HOURS:-153} --max-errors ${MAXERR:-75} > collector_f2.log 2>&1
echo "rc=$?" >> collector_f2.log
