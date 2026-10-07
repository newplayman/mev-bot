# P4 用户执行单

在节点同一 **bash 人工终端**按步骤执行；任一步输出不符，执行末尾停机段并停下，不自动重启。正式输入在 `/home/ubuntu/rhlive/inputs/`。完整参数函数已部署为该目录下 `P4_USER_COMMANDS.sh`；本单只供用户执行，准备验收不代表实盘放行。

用户/一级先完成 `/data/census_work/P4_WINDOW`、研究 RPC 停载、余额及 latest/pending nonce 基线对账。

**0．放置密钥、核准参数**

```bash
source /home/ubuntu/rhlive/inputs/P4_USER_COMMANDS.sh
# 用户从自己保管的来源放置密钥到 $KEY_FILE；不要粘贴密钥内容进终端/日志
chmod 600 "$KEY_FILE"
stat -c '%a %u %n' "$KEY_FILE" "$SECRETS_DIR"
grep -E '^approved_by_user|max_borrow_usd|stop_loss' "$INPUTS_DIR/live_limits.v3.toml"
export ETH_USD_PRICE=2577.5
```
预期密钥 600、目录 700、属主为当前用户。TOML 当前 `approved_by_user=true` 但仍标 DRAFT，用户须最终确认全部数值；cap 按 2577.5 推导，如换参考价须先重组并重新验收 cap。输出不符不继续。

**1．武装但保留 STOP 的空跑**

```bash
mkdir -p /home/ubuntu/rhlive/run/canary/state
touch /home/ubuntu/rhlive/run/canary/state/LIVE_STOP
STOP_OK=0; STOP_CHECK_ONLY=1
if run_engine canary rh_signer_limits.canary.json 1 200000000000000 0; then STOP_RC=0; else STOP_RC=$?; fi
unset STOP_CHECK_ONLY
if test "$STOP_RC" -eq 1 && grep -F 'LIVE_STOP kill file exists' /home/ubuntu/rhlive/run/canary/engine.log; then
  STOP_OK=1
else
  echo '空跑未按预期拒绝；停止'
fi
```
预期 exit=1、明确 LIVE_STOP 拒绝。该点已检查武装、SignerLimits JSON、会话参数；**尚未读取密钥内容/核对派生地址**（runner 的 key loader 在 STOP 后），`stat` 也只证明权限。密钥校验将在首次正式启动发生；不能把本步称为密钥验证。

**2．用户解除本次 STOP，启动 Canary（1 单）**

```bash
if test "${STOP_OK:-0}" -eq 1 && test ! -e "$BRIDGE_SHARED_STATE/governor/TRADING_KILL_SWITCH"; then
  rm /home/ubuntu/rhlive/run/canary/state/LIVE_STOP &&
  run_engine canary rh_signer_limits.canary.json 1 200000000000000 0 && run_bridge canary
else
  echo 'STOP 预检未通过或 Governor 已熔断；停止并升级'
fi
```
预期 engine PID/socket 就绪，再出现 bridge PID 与握手；任何失败不启动下一组件。保留两 PID；不解除已有 Governor 熔断。

**3．观察首单，满足全部条件再继续**

```bash
tail -n 30 /home/ubuntu/rhlive/run/canary/state/events.jsonl
TX_HASH='<填入 order_sent 的实际 tx_hash>'
curl -s "$RPC_URL" -H 'Content-Type: application/json' -d "{\"jsonrpc\":\"2.0\",\"method\":\"eth_getTransactionReceipt\",\"params\":[\"$TX_HASH\"],\"id\":1}" | jq .result
for tag in latest pending; do
  curl -s "$RPC_URL" -H 'Content-Type: application/json' -d "{\"jsonrpc\":\"2.0\",\"method\":\"eth_getTransactionCount\",\"params\":[\"$SIGNER_EXPECTED_ADDRESS\",\"$tag\"],\"id\":1}" | jq .result
done
```
预期 `order_sent`→`order_outcome`，order_id/nonce/tx_hash 一致，回执 status=0x1、to 为执行器；latest=pending=启动基线+1。确认 outcome 已 ACK、journal 无未决、共享 ledger 已落盘且费用相符；真实费用=`gasUsed*effectiveGasPrice`，`gasUsedForL1` 已含在 gasUsed，不能重复加。`skipped_onchain` 按实际原因核对。任何缺项/不一致都停机，不转 window。

**4．Canary 收尾后启动 Window（总量上限 200 / 6 小时）**

```bash
touch "$ACTIVE_STATE/LIVE_STOP"
kill -TERM "$ENGINE_PID"
wait "$ENGINE_PID"; echo "engine exit=$?"
wait "$BRIDGE_PID"; echo "bridge exit=$?"
# 用户确认两 PID 已退出、ACK/账本无未决后才执行下行
run_engine window rh_signer_limits.window.json 200 2000000000000000 21600 && run_bridge window
```
预期 window 新 PID/socket/握手；沿用同一 bridge-state/Governor 日账本，canary 已计 1 单，因此共享总量上限 200 的 window 剩余最多 199 单。engine 会话单独上限 200、gas 2e15；Governor 日 gas 仍为共享 2e15。异常停机不重启。

**停机（任一阶段）**

```bash
touch "${ACTIVE_STATE:?确认当前阶段}/LIVE_STOP" "$BRIDGE_SHARED_STATE/governor/TRADING_KILL_SWITCH"
kill -TERM "$ENGINE_PID"
wait "$ENGINE_PID"; echo "engine exit=$?"
wait "$BRIDGE_PID"; echo "bridge exit=$?"
ps -p "$ENGINE_PID,$BRIDGE_PID"
```
engine 先收尾，bridge 默认 drain 超时 120s；断连可能 exit=1，仍须核对 ACK/ledger。若 bridge 仍存活，确认无未决且落盘后，用户按记录 PID 执行 `kill -TERM "$BRIDGE_PID"`。任何 expired_unknown/未 ACK 保留现场升级。税缓存最早条目于 **2026-10-08 03:45:16Z** 到期，刷新后重启 engine。
