#!/usr/bin/env bash
set -euo pipefail
PYTHON="${C112_PYTHON:-$HOME/base/c112p/venv/bin/python}"
# --crash-tier-ack <window-id> is accepted by sender.py and forwarded below;
# it is effective only when the persisted P7 pause latch is already set.
exec "$PYTHON" "$(dirname "$0")/sender.py" --config "$HOME/base/c112-s1/config.json" \
  --opportunities "$HOME/base/c112-s1/opportunities.jsonl" "$@"
