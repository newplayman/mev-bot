#!/bin/bash
# waits for return_nc_final.sh to finish, then verifies file counts/bytes vs U26D and notifies
D="/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/nc/t106_final_20261011T2200Z"
until grep -q '^done' "$D/rc.txt" 2>/dev/null; do sleep 30; done
mrc=$(grep main_rc "$D/rc.txt"); brc=$(grep ba_rc "$D/rc.txt")
rm_cnt=$(ssh u26d 'cd ~/mev-research/nevm/t106_nc/snapshot_final/data && find . -type f | wc -l; du -sb . | cut -f1' | tr '\n' ' ')
rb_cnt=$(ssh u26d 'cd ~/mev-research/nevm/t106_nc/ba_data && find . -type f | wc -l; du -sb . | cut -f1' | tr '\n' ' ')
lm=$(cd "$D/main" && echo $(find . -type f | wc -l) $(find . -type f -exec stat -f %z {} + | awk '{s+=$1}END{print s}'))
lb=$(cd "$D/ba" && echo $(find . -type f | wc -l) $(find . -type f -exec stat -f %z {} + | awk '{s+=$1}END{print s}'))
echo "$mrc $brc remote_main[$rm_cnt] local_main[$lm] remote_ba[$rb_cnt] local_ba[$lb]" > "$D/verify.txt"
T2_NAME=cnevm "/Volumes/My Passport/Local-Migrations/codex-t2/bin/t2-notify" "[DONE] NC 回存同步结束,待二级核对 $D/verify.txt"
