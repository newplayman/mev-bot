#!/bin/zsh
# Exit (wake tier-1) when the shared codex weekly used_percent reaches THRESH. usage: quota-watch.sh <thresh>
H="/Volumes/My Passport/Local-Migrations/codex-t2/home"
T=${1:-85}
while true; do
  u=$(ls -t "$H"/sessions/2026/1*/*/rollout-*.jsonl 2>/dev/null | head -8 | while read f; do grep -o '"used_percent":[0-9.]*' "$f" | tail -1 | cut -d: -f2; done | sort -n | tail -1)
  if [ -n "$u" ] && [ "${u%.*}" -ge "$T" ]; then echo "CODEX_QUOTA used=${u}% >= ${T}% at $(date -u +%FT%TZ)"; exit 0; fi
  sleep 300
done
