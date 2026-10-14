#!/bin/bash
# Only a reminder; never stops compute or production, never deletes files.
target_utc=1791950400
while [ "$(date -u +%s)" -lt "$target_utc" ]; do sleep 30; done
"/Volumes/My Passport/Local-Migrations/codex-t2/bin/t2-notify" "[DONE] [CHECK] c2-liq B8-3-ROUTE01-EVM-BACKEND 04:00Z短单截止，核实际code/历史call/原logs与预算，不凭退出通过"
