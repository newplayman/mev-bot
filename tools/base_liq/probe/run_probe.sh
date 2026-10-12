#!/usr/bin/env bash
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
WORK_DIR="${C112P_WORK_DIR:-$HOME/base/c112p}"
KEY_PATH="${C112P_KEY_PATH:-$HOME/base/secrets/probe_key}"
PYTHON="${C112P_PYTHON:-$HOME/base/c112p/venv/bin/python}"
CHANNEL=""
COUNT=""
GAS_LIMIT=21000
while (($#)); do
  case "$1" in
    --channel)
      [[ $# -ge 2 ]] || { echo "missing value for --channel" >&2; exit 2; }
      CHANNEL="$2"; shift 2 ;;
    --n)
      [[ $# -ge 2 ]] || { echo "missing value for --n" >&2; exit 2; }
      COUNT="$2"; shift 2 ;;
    --gas-limit)
      [[ $# -ge 2 ]] || { echo "missing value for --gas-limit" >&2; exit 2; }
      GAS_LIMIT="$2"; shift 2 ;;
    fb|nh)
      [[ -z "$CHANNEL" ]] || { echo "channel specified more than once" >&2; exit 2; }
      CHANNEL="$1"; shift ;;
    *)
      if [[ -z "$COUNT" && "$1" =~ ^[0-9]+$ ]]; then
        COUNT="$1"; shift
      else
        echo "usage: run_probe.sh fb|nh 20 [--gas-limit 21000]" >&2
        echo "   or: run_probe.sh --channel fb|nh --n 20 [--gas-limit 21000]" >&2
        exit 2
      fi ;;
  esac
done
if [[ ( "$CHANNEL" != "fb" && "$CHANNEL" != "nh" ) || ! "$COUNT" =~ ^[1-9][0-9]*$ || ! "$GAS_LIMIT" =~ ^[1-9][0-9]*$ ]]; then
  echo "channel, count and gas-limit must be valid positive values" >&2
  exit 2
fi
mkdir -p "$WORK_DIR"
chmod 700 "$WORK_DIR"
ADDRESS="$("$PYTHON" -c 'from eth_account import Account; import pathlib,sys; print(Account.from_key(pathlib.Path(sys.argv[1]).read_text().strip()).address)' "$KEY_PATH")"
"$PYTHON" "$HERE/preflight.py" "$ADDRESS" --channel "$CHANNEL" --work-dir "$WORK_DIR" \
  --gas-limit "$GAS_LIMIT" || exit $?
exec nohup nice -n 10 "$PYTHON" "$HERE/probe.py" --channel "$CHANNEL" --n "$COUNT" \
  --key-path "$KEY_PATH" --work-dir "$WORK_DIR" --gas-limit "$GAS_LIMIT" \
  >>"$WORK_DIR/run_${CHANNEL}.log" 2>&1 </dev/null &
echo $!
