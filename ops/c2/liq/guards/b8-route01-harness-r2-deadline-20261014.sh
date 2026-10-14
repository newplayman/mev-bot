#!/bin/bash
# Reminder only; no production/compute stop and no deletion.
target_utc=1791951720
while [ "$(date -u +%s)" -lt "$target_utc" ]; do sleep 30; done
"/Volumes/My Passport/Local-Migrations/codex-t2/bin/t2-notify" "[DONE] [CHECK] c2-liq B8-3-ROUTE01-GUARDED-HARNESS-R2 04:22Z截止，核代码/原golden/SHA/预算与UNKNOWN，不凭退出通过"
