#!/bin/bash
# Read-only C020 watch on new box every 60s until $1 (default 10/13 02:00Z): notify on first feed start, on >1 feed process (single-connection breach), on new FEED_FROZEN, and when feed processes vanish.
. "$(dirname "$0")/guardlib.sh"
END=$(date -j -u -f %Y-%m-%dT%H:%M:%S "${1:-2026-10-13T02:00:00}" +%s)
started=0; multi=0; frozen=0; fails=0
while [ "$(date -u +%s)" -lt "$END" ]; do
  o=$(ssh -i ~/.ssh/aws-rh.pem -o ConnectTimeout=8 -o BatchMode=yes ubuntu@18.188.1.151 'echo "N=$(pgrep -xc r040-rust-feed)"; pgrep -x r040-rust-feed | tr "\n" " "; echo; ls ~/rh/secrets ~/ohio_research 2>/dev/null | grep -x "FEED_FROZEN.*" | grep -v unfrozen' 2>/dev/null)
  n=$(echo "$o" | sed -n 's/^N=//p' | head -1)
  if [ -z "$n" ]; then fails=$((fails+1)); [ "$fails" -ge 10 ] && guard_fail "连续 10 次 ssh 新机失败"; sleep 60; continue; fi; fails=0
  if [ "$n" -ge 1 ] && [ $started -eq 0 ]; then "$N" "[c2-liq 自检] C020 feed 已启动：$o"; started=1; fi
  if [ "$n" -ge 2 ] && [ $multi -eq 0 ]; then "$N" "[c2-liq 自检][警报] C020 新机 feed 进程 $n 个（单连接违规）：$o"; multi=1; fi
  if echo "$o" | grep -q "^FEED_FROZEN" && [ $frozen -eq 0 ]; then "$N" "[c2-liq 自检][警报] 新机出现 FEED_FROZEN：$o"; frozen=1; fi
  if [ "$n" -eq 0 ] && [ $started -eq 1 ]; then "$N" "[c2-liq 自检] C020 feed 进程已全部退出（$(date -u +%H:%MZ)）"; started=0; fi
  sleep 60
done
