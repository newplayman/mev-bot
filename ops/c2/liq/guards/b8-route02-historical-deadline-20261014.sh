#!/bin/bash
# Reminder only; no files deleted and no compute/production stopped.
target_utc=1791952320
while [ "$(date -u +%s)" -lt "$target_utc" ]; do sleep 30; done
"/Volumes/My Passport/Local-Migrations/codex-t2/bin/t2-notify" "[DONE] [CHECK] c2-liq B8-3-ROUTE02-HISTORICAL-EXECUTOR-R1 04:32Z截止，核真实code/ABI/原历史calltree/预算与UNKNOWN，不凭退出通过"
