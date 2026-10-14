#!/bin/bash
# Reminder only; never stops production/compute or deletes anything.
task_label="$1"
target_utc="$2"
while [ "$(date -u +%s)" -lt "$target_utc" ]; do sleep 30; done
"/Volumes/My Passport/Local-Migrations/codex-t2/bin/t2-notify" "[DONE] [CHECK] c2-liq $task_label 短单截止，核真实源码/原tests/PID/manifest，不凭退出通过"
