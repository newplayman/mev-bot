#!/bin/bash
# Tier-1 freshness watchdog: exits (waking tier-1) when the box feed is down >5 min
# or a key Mac-side artifact is stale beyond its threshold. Grace period at start
# lets the c2 lines restart things after the 09:17Z tmux restart.
GRACE_UNTIL=$(( $(date +%s) + ${GRACE:-1200} ))
V="/Volumes/My Passport/Local-Migrations"
declare -a CHECKS=(
  "c108-sync|$V/onchain-research-data/gen/c108/sync_heartbeat.json|300"
  "c112-shadow-heartbeat|$V/onchain-research-data/gen/c2/c112/run_7d/heartbeat.json|1500"
  "lc-b-state|$V/codex-t2/lc-b-20261011/live/state.json|2700"
  "traffic-monitor|$V/codex-t2/tmp/r017_evidence/daemon_snapshots.jsonl|2400"
)
feed_down_since=""
while true; do
  now=$(date +%s)
  # SKIP_FEED=1: feed check off (user deferred recording; set when the box feed is intentionally down)
  if [ -n "$SKIP_FEED" ]; then n=1; else
  n=$(ssh -i ~/.ssh/aws-rh.pem -o IdentitiesOnly=yes -o ConnectTimeout=10 -o BatchMode=yes ubuntu@18.188.1.151 'ps -eo comm= | grep -cx r040-rust-feed' 2>/dev/null); fi
  if [ "${n:-0}" -ge 1 ] 2>/dev/null; then feed_down_since=""; else
    [ -z "$feed_down_since" ] && feed_down_since=$now
    if [ $((now-feed_down_since)) -ge 180 ]; then echo "FEED_DOWN since $(date -u -r $feed_down_since +%H:%M:%SZ) (>3 min)"; exit 0; fi
  fi
  if [ "$now" -ge "$GRACE_UNTIL" ]; then
    for c in "${CHECKS[@]}"; do
      IFS='|' read -r name path max <<<"$c"
      m=$(stat -f %m "$path" 2>/dev/null || echo 0)
      age=$((now-m))
      if [ "$age" -gt "$max" ]; then echo "STALE $name age=${age}s > ${max}s ($path)"; exit 0; fi
    done
  fi
  sleep 60
done
