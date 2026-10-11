#!/bin/bash
# NC final return-sync from U26D (main snapshot_final/data + ba_data); no deletes on either side
D="/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/nc/t106_final_20261011T2200Z"
set -u
rsync -a --partial -e ssh u26d:/home/u00/mev-research/nevm/t106_nc/snapshot_final/data/ "$D/main/" > "$D/rsync_main.log" 2>&1; echo main_rc=$? > "$D/rc.txt"
rsync -a --partial -e ssh u26d:/home/u00/mev-research/nevm/t106_nc/ba_data/ "$D/ba/" > "$D/rsync_ba.log" 2>&1; echo ba_rc=$? >> "$D/rc.txt"
rsync -a -e ssh u26d:/home/u00/mev-research/nevm/t106_nc/ba.log "$D/ba.log" >> "$D/rc.txt" 2>&1
echo done >> "$D/rc.txt"
