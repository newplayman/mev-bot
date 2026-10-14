#!/bin/bash
# Reminder only, no deletion and no production/compute stop.
target_utc=1791952680
while [ "$(date -u +%s)" -lt "$target_utc" ]; do sleep 30; done
"/Volumes/My Passport/Local-Migrations/codex-t2/bin/t2-notify" "[DONE] [CHECK] c2-liq B8-RH-INCLUSIVE-FEE-PREPARE-R1 04:38Z截止，核真实code/ABI/原tests与UNKNOWN；不得当已测费用"
