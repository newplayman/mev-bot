#!/bin/bash
# usage: noncewatch.sh <eoa> <base_nonce> <target_count>
EOA="$1"; BASE="$2"; TGT="$3"; 
. "$(dirname "$0")/guardlib.sh"
get() { ssh -o BatchMode=yes -o ConnectTimeout=15 d3-111-claude "curl -s -X POST -H 'Content-Type: application/json' --data '{\"jsonrpc\":\"2.0\",\"id\":1,\"method\":\"eth_getTransactionCount\",\"params\":[\"$EOA\",\"latest\"]}' http://127.0.0.1:8547" | sed -n 's/.*"result":"\(0x[0-9a-fA-F]*\)".*/\1/p'; }
last=$BASE; still=0; fails=0
while true; do
  h=$(get); if [ -z "$h" ]; then fails=$((fails+1)); [ "$fails" -ge 10 ] && guard_fail "连续 10 次读不到 nonce（家庭节点 ssh/RPC）"; sleep 60; continue; fi; fails=0
  n=$((h)); echo "$(date -u +%H:%M:%SZ) nonce=$n"
  if [ "$n" -ge $((BASE+TGT)) ]; then "$N" "[DONE] c2-liq 探针 nonce=$n 已达 $((BASE+TGT))，开始取链上排位"; exit 0; fi
  if [ "$n" -gt "$BASE" ] && [ "$n" -eq "$last" ]; then still=$((still+1)); else still=0; fi
  if [ "$n" -gt "$BASE" ] && [ "$still" -ge 5 ]; then "$N" "[DONE] c2-liq 探针 nonce=$n 已 5 分钟不变（发出 $((n-BASE)) 笔），开始取链上排位"; exit 0; fi
  last=$n; sleep 60
done
