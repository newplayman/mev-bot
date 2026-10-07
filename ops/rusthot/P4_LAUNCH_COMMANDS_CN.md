# P4 实盘启动与执行命令手册

> **重要声明与前置约束**：
> 1. 本文档为待核验的启动模板，面向首次 P4 实盘操作员；节点构建、正式输入路径和启动前硬门尚未完成，不可据本文直接放行。
> 2. **一级/用户待办声明**：`/data/census_work/P4_WINDOW` 标志文件的创建、研究侧 RPC 停用确认、以及真实钱包私钥/账户余额核实属于**一级主脑/用户待办事项**，本文档绝不声称已完成。
> 3. **未武装校验局限性**：在 `runner.rs:566-649` 代码执行链中，引擎在最外层首先断言环境变量 `RH_LIVE_ARMED=1`（`runner.rs:572`）。在不注入该变量的前提下，进程在第 572 行即终止退出，根本不会执行后续的 Limits JSON 解析（`runner.rs:595`）与代币税缓存新鲜度校验（`runner.rs:644`）。因此，**不武装空跑实测客观上无法证明 Rust 引擎已接受代币税缓存**，此为代码既有架构局限，禁止绕过或虚构测试结论。
> 4. **路径安全（H1）与 `~/rh` 占位冲突警告**：
>    - 根据 `rh_submit/src/path_safety.rs:10` 与 `runner.rs:690-713`，Rust 引擎硬编码了禁止路径前缀 `DEFAULT_FORBIDDEN_PREFIX = "/home/ubuntu/rh"`；
>    - 若节点运行环境用户为 `ubuntu`（家目录为 `/home/ubuntu`），任何以 `~/rh/...` 为前缀展开后的路径（即 `/home/ubuntu/rh/...`）都会被 `verify_paths_safe` 直接拦截报错（`H1 path safety violation`）；
>    - 文档中依照 INBOX 保留 `~/rh/...` 作为配置占位，**用户必须在节点实机确认实际合规路径**（如放置于 `/home/ubuntu/hotpath/...` 或 `/data/...` 等不受限安全目录，并确保权限为 `0600`/`0400`），绝不能将未验证的路径当成现成可用。

---

## 1. 运行环境与核心组件路径定义

根据节点既有部署规划，各核心组件的标准基准路径如下：

```bash
# 二进制与代码基准
ENGINE_BIN="$HOME/hotpath/p4_fd293730/bin/rh-engine"
BRIDGE_SCRIPT="$HOME/hotpath/bridge_355bf05/src/tools/live/hotpath_bridge.py"
BRIDGE_VENV="$HOME/hotpath/bridge_355bf05/venv"

# 本地 RPC 与 WebSocket 端点（固定本地 loopback）
RPC_URL="http://127.0.0.1:8547"
NODE_WS="ws://127.0.0.1:8548"

# 执行器合约地址（三处一致性校验：代码常量 / Limits / Bridge 参数）
EXECUTOR_ADDRESS="0x742A5a4734c8Fd002C7d0a4a6C868873cb34718D"

# 共同 ETH/USD 参考价格（启动前由操作员统一确定并保持一致）
# 【用户确认项】：请在启动前查询当前实时价格并填入，例如 2450.0
: "${ETH_USD_PRICE:?用户须填写当前参考价，与 bridge 和 engine 保持一致}"
```

### 1.1 需用户确认的敏感与配置占位路径

以下路径来自任务交接材料占位，具体真实文件路径及有效性必须由**用户/操作员确认**：

| 配置项 | 占位路径（待用户确认） | 说明与格式要求 |
|---|---|---|
| 签名私钥文件 | `~/rh/secrets/signer.key` | **权限严格 0600 或 0400**，属主为当前运行用户；严禁泄漏明文 |
| 签名者期望地址 | `$SIGNER_EXPECTED_ADDRESS`（用户填写真实 EOA；旧示例地址不是实际账户） | 必须与私钥派生地址完全匹配（以 EOA 实际地址为准） |
| Rust 引擎 Limits | `~/rh/secrets/rh_signer_limits.json` | **必须为 SignerLimits JSON 格式**（包含 `executor_address`, `allowed_tokens`, `allowed_pools`, `max_amount_in`, `max_gas_limit`, `max_fee_per_gas`, `max_deadline_horizon_s`, `max_block_horizon`） |
| Bridge Governor Limits | `~/rh/secrets/live_limits.approved.v3.toml` | **必须为 Governor 策略 TOML 格式**（控制 daily gas、日内最大回撤、借贷额度上限与熔断基线） |
| 代币税费缓存 | `~/rh/inputs/rh_tax_probe_cache.engine.json` | 必须为合法 JSON；每条条目含 `probed_at_utc` 或 `probed_at`，且在 24 小时内新鲜 |
| 观察列表 Watchlist | `~/hotpath/p4_fd293730/inputs/watchlist.json` | 观察池及交易对索引配置 JSON |
| 池白名单 Whitelist | `~/hotpath/p4_fd293730/inputs/pool_whitelist.json` | 允许套利的流动性池白名单 JSON |
| 交易对持久化数据 | `~/hotpath/p4_fd293730/inputs/pair_persistence.json` | 交易对持久化统计数据表 JSON |
| 套利计划严格配置 | `~/hotpath/p4_fd293730/inputs/plan_config.json` | 执行器版本、保护频带、金额上限严格 JSON |

> **再次提醒**：若当前运行用户为 `ubuntu`，请将上述 `~/rh/...` 占位文件移至不受 `DEFAULT_FORBIDDEN_PREFIX = "/home/ubuntu/rh"` 拦截的安全隔离路径（例如 `$HOME/hotpath/p4_fd293730/inputs/`），否则启动将被安全拒绝。二级不搬运或读取密钥。


### 1.2 用户填入实际合规路径后才能执行

下面全部变量由用户填写。`~/rh/...` 只保留为交接占位，不能直接传给 engine；SignerLimits JSON 与 Governor TOML 分别核准。未实测存在的输入文件不能当作已部署。私钥明文不进入 shell 或日志。

```bash
: "${SIGNER_EXPECTED_ADDRESS:?填写已核对的实际 EOA}"
: "${SIGNER_KEY_FILE:?填写 H1 允许的受保护密钥文件路径}"
: "${SIGNER_LIMITS_JSON:?填写已批准的 SignerLimits JSON 路径}"
: "${GOVERNOR_LIMITS_TOML:?填写已批准的 Governor TOML 路径}"
: "${TAX_CACHE_JSON:?填写已验证且新鲜的税缓存副本路径}"
: "${WATCHLIST_JSON:?填写观察列表路径}"
: "${POOL_WHITELIST_JSON:?填写池白名单路径}"
: "${PAIR_PERSISTENCE_JSON:?填写持久性数据路径}"
: "${PLAN_CONFIG_JSON:?填写已批准的严格计划配置路径}"
```

K3 示例值来自 `rh_engine/tests/test_live_armed.rs:338-346`：300ms / 600000ms / 500000000ns / 2000000000ns / 10000000000ns，需一级确认后作为生产参数使用。max head age 上限 1000ms；halt 阈值必须大于 head age；poller snapshot bound 上限 2e9ns。

Engine 先启动并建立 ctl socket，在其 bridge 启动超时内启动 bridge。所有片段在同一个人工操作 shell 中按顺序运行，以保留变量与 `$!` 捕获的真实 PID；不要分别贴到没有变量定义的终端。

Canary 和 window 共用 `$HOME/hotpath/p4_fd293730/bridge-state` 下的 Governor/ledger 状态，保留日 gas、止损和未决订单计数，不能靠新建 Governor 状态清零限额。阶段切换前必须确认 canary 回执、ACK 和 nonce 完整，异常时保持现场并停下。

---

## 2. 阶段一：Canary 验证流程（--max-orders-session 1）

Canary 阶段目标：严格限制**仅发送 1 笔订单**，单笔 worst-case gas 设为 `200000000000000` wei（2e14 wei / 0.0002 ETH），验证完整全链路与风控闭环。

### 2.1 准备 Canary 运行目录

```bash
STAGE="canary"
STAGE_DIR="$HOME/hotpath/p4_fd293730/run/$STAGE"

mkdir -p "$STAGE_DIR/ctl" "$STAGE_DIR/state" "$STAGE_DIR/diag" "$HOME/hotpath/p4_fd293730/bridge-state" "$STAGE_DIR/bridge_out"
chmod 700 "$STAGE_DIR/ctl" "$STAGE_DIR/state"

CTL_SOCK="$STAGE_DIR/ctl/ctl.sock"
ENGINE_STATE="$STAGE_DIR/state"
ENGINE_DIAG="$STAGE_DIR/diag"
BRIDGE_STATE="$HOME/hotpath/p4_fd293730/bridge-state"
BRIDGE_OUT="$STAGE_DIR/bridge_out"

# 只核对；存在停止标志即停下，禁止自动删除或绕过
test ! -e "$ENGINE_STATE/LIVE_STOP" || { echo "engine LIVE_STOP 在位，停止"; exit 1; }
test ! -e "$BRIDGE_STATE/governor/TRADING_KILL_SWITCH" || { echo "Governor kill switch 在位，停止"; exit 1; }
```

### 2.2 启动 Rust Engine（Canary 阶段）

先启动 Engine，它将等待 Bridge 完成握手：

```bash
# 先启动 Rust Engine (Canary)
RH_LIVE_ARMED=1 "$ENGINE_BIN" run \
  --mode live \
  --i-understand-this-sends-real-transactions \
  --ctl-sock "$CTL_SOCK" \
  --state-dir "$ENGINE_STATE" \
  --diag-dir "$ENGINE_DIAG" \
  --key-file "$SIGNER_KEY_FILE" \
  --signer-expected-address "$SIGNER_EXPECTED_ADDRESS" \
  --limits-file "$SIGNER_LIMITS_JSON" \
  --pool-whitelist "$POOL_WHITELIST_JSON" \
  --watchlist "$WATCHLIST_JSON" \
  --tax-cache "$TAX_CACHE_JSON" \
  --pair-persistence "$PAIR_PERSISTENCE_JSON" \
  --plan-config "$PLAN_CONFIG_JSON" \
  --max-orders-session 1 \
  --max-worst-gas-wei-session 200000000000000 \
  --max-head-age-ms 300 \
  --head-stale-halt-ms 600000 \
  --nonce-ahead-grace-ns 500000000 \
  --poller-stale-bound-ns 2000000000 \
  --poller-continuous-stale-halt-ns 10000000000 \
  --eth-usd-start "$ETH_USD_PRICE" \
  --min-block-margin 15 \
  --min-deadline-margin-s 1.5 \
  --rpc-url "$RPC_URL" \
  --node-ws "$NODE_WS" > "$STAGE_DIR/engine.log" 2>&1 &

ENGINE_PID=$!
echo "Engine started with PID: $ENGINE_PID"
# 有界等待 socket；进程退出或未就绪时停止，不自动重启
for attempt in {1..100}; do
  test -S "$CTL_SOCK" && break
  kill -0 "$ENGINE_PID" 2>/dev/null || { echo "engine 已退出，查看 engine.log"; exit 1; }
  sleep 0.1
done
test -S "$CTL_SOCK" || { echo "ctl socket 未就绪，停止"; exit 1; }

```

### 2.3 启动 Bridge（Canary 阶段）

确认 engine 已创建 ctl socket 后，使用专用 venv 启动 Bridge 进程：

```bash
# engine 已建立 ctl socket，启动 Python Bridge (Canary)
cd "$HOME/hotpath/bridge_355bf05"

env LIVE_TRADING=1 "$BRIDGE_VENV/bin/python3" "$BRIDGE_SCRIPT" \
  --stage canary \
  --eth-usd "$ETH_USD_PRICE" \
  --ctl-sock "$CTL_SOCK" \
  --state-dir "$BRIDGE_STATE" \
  --limits-file "$GOVERNOR_LIMITS_TOML" \
  --read-rpc-url "$RPC_URL" \
  --out-dir "$BRIDGE_OUT" \
  --executor-address "$EXECUTOR_ADDRESS" \
  --governor-live-trading-config-flag \
  --grant-leases > "$STAGE_DIR/bridge.log" 2>&1 &

BRIDGE_PID=$!
echo "Bridge started with PID: $BRIDGE_PID"
```


---

## 3. 首单核心核验规范（First-order Verification）

首单发出后，由于 `--max-orders-session 1` 限制，引擎在处理完第 1 笔订单后将自动触发会话上限保护停止发单。操作员必须按序核实以下关键指标：

### 3.1 检查 Gate 事件日志 (`$ENGINE_STATE/events.jsonl`)
检查日志中包含完整的生命周期事件：
```bash
tail -n 20 "$ENGINE_STATE/events.jsonl"
```
- 确认包含 `event_type == "order_sent"`，核对 `order_id`、`nonce`、`tx_hash` 与 `worst_case_wei`；
- 确认随后包含 `event_type == "order_outcome"`，核对 `result`（`success` / `skipped_onchain` / `revert`）以及 `gas_spent_wei`；
- 确认未产生意外的 `event_type == "refused"` 或 `event_type == "halted"`。

### 3.2 检查预发送日志 (`$ENGINE_STATE/presend_intent.bin`)
- 确认日志正常推进，不存在任何未确认悬挂订单（unacked outcomes）。

### 3.3 检查链上交易回执 (Transaction Receipt)
提取事件日志中的 `tx_hash`，执行 RPC 查询：
```bash
TX_HASH="<从 events.jsonl 提取的实际 tx_hash>"
curl -s -X POST "$RPC_URL" \
  -H "Content-Type: application/json" \
  -d "{\"jsonrpc\":\"2.0\",\"method\":\"eth_getTransactionReceipt\",\"params\":[\"$TX_HASH\"],\"id\":1}" | jq .
```
- **核心核验项**：
  1. `status == "0x1"`（交易上链成功）；
  2. `to == "0x742a5a4734c8fd002c7d0a4a6c868873cb34718d"`（严格指向 ArbExecutorV2）；
  3. **含 L1 gas 实际开销**：费用 = `gasUsed × effectiveGasPrice`；Nitro 的 `gasUsedForL1` 已包含于 `gasUsed`，仅作分量审计，禁止重复相加；与估算 floor、journal 和余额差额对账；
  4. **合约执行模式（ArbSkipped 观察）**：
     - 若回执 Logs 中包含执行器事件且代币利润增加，为完全套利成交；
     - 若回执 Logs 中触发 `ArbSkipped`，按事件的实际 reason 区分跳过原因，执行器跳过套利操作（仍会消耗 gas，金额按真实回执计算），此为预期防御行为，不属于故障。

### 3.4 检查 Nonce 与 EOA 余额
```bash
# 查询 Nonce
curl -s -X POST "$RPC_URL" \
  -H "Content-Type: application/json" \
  -d "{\"jsonrpc\":\"2.0\",\"method\":\"eth_getTransactionCount\",\"params\":[\"$SIGNER_EXPECTED_ADDRESS\",\"latest\"],\"id\":1}" | jq .

# 查询 Signer 余额
curl -s -X POST "$RPC_URL" \
  -H "Content-Type: application/json" \
  -d "{\"jsonrpc\":\"2.0\",\"method\":\"eth_getBalance\",\"params\":[\"$SIGNER_EXPECTED_ADDRESS\",\"latest\"],\"id\":1}" | jq .
```
- 同样调用 `eth_getTransactionCount` 并把 tag 改为 `pending`，确认 `latest nonce == pending nonce`，且恰好递增 1；
- 确认余额差额 `balance_before - balance_after <= worst_case_gas_wei`。

### 3.5 清理与终止 Canary 进程
首单回执与 ACK 全部落盘、nonce latest=pending 后关闭 Canary 阶段进程。正常切换保留共同 Governor 状态，先停 engine 并让 bridge 完成收尾：
```bash
# 触发保护并优雅停机
touch "$ENGINE_STATE/LIVE_STOP"
kill -TERM "$ENGINE_PID"
wait "$ENGINE_PID" || echo "engine 已退出；核对日志与 journal 结果"
# Bridge 接收 engine halted 后 drain；先等其自然收尾，不能抢在 ACK/ledger 前杀死
wait "$BRIDGE_PID" || echo "bridge 已退出；核对 drain/ledger 结果"
```

---

## 4. 阶段二：Window 阶段运行流程

Canary 首单验证完全通过、且一级操作员确认状态正常后，进入正式实盘窗口（Window 阶段）。

### 4.1 准备 Window 运行目录

```bash
STAGE="window"
STAGE_DIR="$HOME/hotpath/p4_fd293730/run/$STAGE"

mkdir -p "$STAGE_DIR/ctl" "$STAGE_DIR/state" "$STAGE_DIR/diag" "$HOME/hotpath/p4_fd293730/bridge-state" "$STAGE_DIR/bridge_out"
chmod 700 "$STAGE_DIR/ctl" "$STAGE_DIR/state"

CTL_SOCK="$STAGE_DIR/ctl/ctl.sock"
ENGINE_STATE="$STAGE_DIR/state"
ENGINE_DIAG="$STAGE_DIR/diag"
BRIDGE_STATE="$HOME/hotpath/p4_fd293730/bridge-state"
BRIDGE_OUT="$STAGE_DIR/bridge_out"

# 只核对；存在停止标志即停下，禁止自动删除或绕过
test ! -e "$ENGINE_STATE/LIVE_STOP" || { echo "engine LIVE_STOP 在位，停止"; exit 1; }
test ! -e "$BRIDGE_STATE/governor/TRADING_KILL_SWITCH" || { echo "Governor kill switch 在位，停止"; exit 1; }
```

### 4.2 启动 Rust Engine（Window 阶段）

Window 阶段参数：`--max-orders-session 200`，`--max-worst-gas-wei-session 2000000000000000`（2e15 wei / 0.002 ETH，运行合同候选总额，实际日剩余额度须扣除 canary 消耗）：

```bash
# 启动 Rust Engine (Window 阶段)
RH_LIVE_ARMED=1 "$ENGINE_BIN" run \
  --mode live \
  --i-understand-this-sends-real-transactions \
  --ctl-sock "$CTL_SOCK" \
  --state-dir "$ENGINE_STATE" \
  --diag-dir "$ENGINE_DIAG" \
  --key-file "$SIGNER_KEY_FILE" \
  --signer-expected-address "$SIGNER_EXPECTED_ADDRESS" \
  --limits-file "$SIGNER_LIMITS_JSON" \
  --pool-whitelist "$POOL_WHITELIST_JSON" \
  --watchlist "$WATCHLIST_JSON" \
  --tax-cache "$TAX_CACHE_JSON" \
  --pair-persistence "$PAIR_PERSISTENCE_JSON" \
  --plan-config "$PLAN_CONFIG_JSON" \
  --duration-s 21600 \
  --max-orders-session 200 \
  --max-worst-gas-wei-session 2000000000000000 \
  --max-head-age-ms 300 \
  --head-stale-halt-ms 600000 \
  --nonce-ahead-grace-ns 500000000 \
  --poller-stale-bound-ns 2000000000 \
  --poller-continuous-stale-halt-ns 10000000000 \
  --eth-usd-start "$ETH_USD_PRICE" \
  --min-block-margin 15 \
  --min-deadline-margin-s 1.5 \
  --rpc-url "$RPC_URL" \
  --node-ws "$NODE_WS" > "$STAGE_DIR/engine.log" 2>&1 &

ENGINE_PID=$!
echo "Window Engine started with PID: $ENGINE_PID"
# 有界等待 socket；进程退出或未就绪时停止，不自动重启
for attempt in {1..100}; do
  test -S "$CTL_SOCK" && break
  kill -0 "$ENGINE_PID" 2>/dev/null || { echo "engine 已退出，查看 engine.log"; exit 1; }
  sleep 0.1
done
test -S "$CTL_SOCK" || { echo "ctl socket 未就绪，停止"; exit 1; }

```

### 4.3 启动 Bridge（Window 阶段）

```bash
# 启动 Python Bridge (Window 阶段)
cd "$HOME/hotpath/bridge_355bf05"

env LIVE_TRADING=1 "$BRIDGE_VENV/bin/python3" "$BRIDGE_SCRIPT" \
  --stage window \
  --eth-usd "$ETH_USD_PRICE" \
  --ctl-sock "$CTL_SOCK" \
  --state-dir "$BRIDGE_STATE" \
  --limits-file "$GOVERNOR_LIMITS_TOML" \
  --read-rpc-url "$RPC_URL" \
  --out-dir "$BRIDGE_OUT" \
  --executor-address "$EXECUTOR_ADDRESS" \
  --governor-live-trading-config-flag \
  --grant-leases > "$STAGE_DIR/bridge.log" 2>&1 &

BRIDGE_PID=$!
echo "Window Bridge started with PID: $BRIDGE_PID"
```


---

## 5. 紧急停机操作规范（Emergency Stop）

若监控发现异常（包括但不限于：连续失败超过阈值、余额下降异常、出现未知 revert、链上 nonce 异常），必须立即按以下步骤执行紧急切断：

### 5.1 放置杀手开关与信号终止

```bash
# 1. engine LIVE_STOP 与 bridge Governor TRADING_KILL_SWITCH；保留现场且不自动清除
touch "$ENGINE_STATE/LIVE_STOP"
touch "$BRIDGE_STATE/governor/TRADING_KILL_SWITCH"

# 2. 按明确 PID 发送 SIGTERM（等待收尾并落盘，严禁 pkill）
kill -TERM "$ENGINE_PID"
# 保留 bridge 接收 halted 并完成 drain；这里只等待 engine
wait "$ENGINE_PID" || echo "核对 engine 收尾退出码和 journal"

# 3. 检查进程退出状态
ps -p "$ENGINE_PID,$BRIDGE_PID"
```

Bridge 的 SIGTERM 默认直接结束进程。只有核对 ledger、回执、ACK 完整且 bridge drain 完成后，若它仍未退出，才在同一 shell 对已捕获的明确 PID 执行 `kill -TERM "$BRIDGE_PID"`，禁止提前切断收尾。

> **禁令复申**：严禁执行 `pkill -f rh-engine` 或任何按进程名模糊匹配的命令，防止误杀节点同步守护进程或同一主机上的其它测试环境。


实盘前硬门：一级/用户核对 P4_WINDOW 与停载、live 发布预检、实际余额/nonce、正式配置和新鲜度；用户在场先做 STOP/SIGTERM 空跑，再人工启动 canary。任何结果未知均停下，不把未知记成 0。全程不配置自动重启，文档命令仅由用户另行批准后执行。

Bridge limits-file 模式的实际 kill switch 来自 `tools/live/limits.py:243`：`<bridge-state-dir>/governor/TRADING_KILL_SWITCH`，不是 `<bridge-state-dir>/LIVE_STOP`。正常 canary→window 切换不创建共同 Governor kill switch；紧急停机后必须由用户核对现场并另行批准恢复。
