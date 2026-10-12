#!/bin/bash
# wrap t2-notify: the relay only forwards tagged messages; add [DONE] when no [DONE]/[BLOCKED]/[ESCALATE] tag present
T="/Volumes/My Passport/Local-Migrations/codex-t2/bin/t2-notify"
M="$1"
case "$M" in *"[DONE]"*|*"[BLOCKED]"*|*"[ESCALATE]"*) ;; *) M="[DONE] $M" ;; esac
exec "$T" "$M"
