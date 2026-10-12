#!/usr/bin/env bash
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
WORK_DIR="${C112P_WORK_DIR:-$HOME/base/c112p}"
KEY_PATH="${C112P_KEY_PATH:-$HOME/base/secrets/probe_key}"
PYTHON="${C112P_PYTHON:-$HOME/base/c112p/venv/bin/python}"
if [[ $# -ne 2 || ( "$1" != "fb" && "$1" != "nh" ) ]]; then
  echo "usage: run_probe.sh fb|nh 20" >&2
  exit 2
fi
CHANNEL="$1"
COUNT="$2"
mkdir -p "$WORK_DIR"
chmod 700 "$WORK_DIR"
ADDRESS="$("$PYTHON" -c 'from eth_account import Account; import pathlib,sys; print(Account.from_key(pathlib.Path(sys.argv[1]).read_text().strip()).address)' "$KEY_PATH")"
"$PYTHON" "$HERE/preflight.py" "$ADDRESS" --channel "$CHANNEL" --work-dir "$WORK_DIR" || exit $?
exec nohup nice -n 10 "$PYTHON" "$HERE/probe.py" --channel "$CHANNEL" --n "$COUNT" \
  --key-path "$KEY_PATH" --work-dir "$WORK_DIR" \
  >>"$WORK_DIR/run_${CHANNEL}.log" 2>&1 </dev/null &
echo $!
