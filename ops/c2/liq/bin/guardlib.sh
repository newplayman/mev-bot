#!/bin/bash
# c2-liq guard helpers: fail-closed. Source after setting nothing; provides N and guard_fail.
N="/Volumes/My Passport/Local-Migrations/codex-t2/bin/t2-notify"
GUARD_NAME="$(basename "$0")"
[ -r "$N" ] || { echo "$(date -u +%FT%TZ) $GUARD_NAME: t2-notify unreadable (disk permission?) - exiting" >&2; exit 2; }
guard_fail() {  # $1 = reason ; notify once and exit non-zero, never loop on errors
  "$N" "[BLOCKED] c2-liq 守护 $GUARD_NAME：$1 → 已退出（fail-closed），需 c2 重起" 2>/dev/null || echo "$(date -u +%FT%TZ) $GUARD_NAME: $1 (notify also failed)" >&2
  exit 3
}
