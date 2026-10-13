#!/bin/bash
set -eu
WT="$1"; SPEC="$2"; OUT="$3"
mkdir -p "$OUT"
set +e
env CODEX_HOME="$T2_ROOT/home" TMPDIR="$T2_ROOT/tmp" codex exec -C "$WT" -c model=gpt-6-luna -c model_reasoning_effort=high -c approval_policy=never -c sandbox_mode=danger-full-access - < "$SPEC"
RC=$?
printf '%s\n' "$RC" > "$OUT/exit-code.txt"
exit "$RC"
