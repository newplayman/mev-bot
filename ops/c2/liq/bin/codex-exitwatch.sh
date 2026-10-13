#!/bin/bash
set -eu
. "$(dirname "$0")/guardlib.sh"
P="$1"; OUT="$2"; TAG="$3"
while kill -0 "$P" 2>/dev/null; do sleep 30; done
RC=$(cat "$OUT/exit-code.txt") || guard_fail "$TAG 缺少执行器退出码，待二级核查"
if [ "$RC" = 0 ]; then
  "$N" "[DONE] c2-liq $TAG luna high PID $P 已退出，待二级验收；报告 $OUT" || guard_fail "通知失败"
else
  "$N" "[BLOCKED] c2-liq $TAG luna high PID $P 退出码 $RC，待二级核查；日志 $OUT/worker.log" || guard_fail "通知失败"
fi
