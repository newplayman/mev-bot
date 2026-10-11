#!/bin/bash
# sleeps until 2026-10-31T00:30Z then asks c2-nevm to run the post-maturity Midnight readout
T=$(date -u -j -f "%Y-%m-%dT%H:%M:%SZ" "2026-10-31T00:30:00Z" +%s)
while [ "$(date -u +%s)" -lt "$T" ]; do sleep 600; done
T2_NAME=cnevm "/Volumes/My Passport/Local-Migrations/codex-t2/bin/t2-notify" "[DONE] Midnight 10/30 大到期已过24h: 请二级派 agy 读 Base+ETH Liquidate 事件(数量/微尘占比/sender/净收益),对照 REPORT-NJ_MIDNIGHT2 待命触发,到期 11/06"
