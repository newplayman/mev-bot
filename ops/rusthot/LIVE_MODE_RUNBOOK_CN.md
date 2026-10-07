# Rust 热路径 Live 模式运行手册

本手册适用于 `rh-engine` 的 `live` feature 生产构建。首次 P4 实盘必须由用户单独批准并人工执行；代码交付与 mock 验证本身不构成实盘授权。

---

## 1. 启动前安全规范与禁令

### 1.1 严禁持久化 `RH_LIVE_ARMED`
- **绝不持久化**：严禁将 `RH_LIVE_ARMED=1` 写入任何持久化环境配置文件（包括 `/etc/environment`、`/etc/profile`、`~/.bashrc`、`~/.zshrc`、`.env` 文件、以及任何 `systemd` unit 文件）。
- **仅单次手动传入**：必须且仅允许在单次交互式命令行调用前缀临时声明（如 `RH_LIVE_ARMED=1 rh-engine run ...`），确保每次启动都是显式的人工授权行为，防止任何守护进程重启或误触发直接进入实盘武装状态。

### 1.2 明确严禁 systemd `Restart=always`
- **严禁自动重启**：`rh-engine` 与 `hotpath_bridge.py` 均**严禁**配置 systemd 的 `Restart=always` 或任何无上限自动重启策略（包括 `Restart=on-failure`）。
- **原因与危害**：
  1. 所有故障停机（包括触发 `LIVE_STOP`、网络抖动、nonce 状态不一致、回执超时、超出限额、或资金不足）均属于保护性 **fail-closed**；
  2. 自动重启会导致 Rust 会话累计计数（`--max-orders-session` 与 `--max-worst-gas-wei-session`）**清零重置**，击穿会话级风控底线，可能引发失控发单或重试风暴；
  3. 任何异常停机后，必须由操作员人工核查 journal 及链上状态，确认无隐患后方可手动重新拉起。

### 1.3 启动前核查清单
1. 确认基于最新已审计提交，并检查 `git status` 干净。
2. 仅在发布模式构建 live 二进制：`cd rh_engine && cargo build --release --features live`。
3. 执行发布预检，核对 `--build-info` 中 `profile=release`、`test_bypasses_compiled=false`、`features` 含 `live`。
4. 密钥文件由操作者预先放置；必须属于当前运行用户且权限严格为 `0600` 或 `0400`。严禁在命令行、日志、配置文件或本手册中出现私钥明文。
5. `--signer-expected-address` 必须与密钥派生地址一致；加载器会强校验属主、权限及派生地址。
6. 确认三处 Executor 地址一致：
   - Rust 内置常量：`0x742A5a4734c8Fd002C7d0a4a6C868873cb34718D`
   - Limits 配置文件中的 `executor_address`
   - Bridge 启动参数 `--executor-address`
   三者必须忽略大小写完全一致。
7. 确认 `LIVE_STOP` 不存在（默认 `<state-dir>/LIVE_STOP`）。
8. live 读 RPC 固定为本机 `http://127.0.0.1:8547`，不接受 `--allow-remote-rpc`；WebSocket 默认 `ws://127.0.0.1:8548`。
9. 确认 tax cache 文件新鲜度（文件元数据或条目更新时间在 24 小时内，无过期条目）。
10. 确认 Python bridge 能通过 UDS 发放有效租约并持续维持 `governor_ok=true` 心跳。

---

## 2. 生产命令格式与完整参数

### 2.1 Python Bridge 生产启动命令
Bridge 生产形态必须包含且仅包含以下参数，严禁添加其他 governor 策略放宽参数：

```bash
env LIVE_TRADING=1 python3 tools/live/hotpath_bridge.py \
  --ctl-sock /path/to/run/ctl.sock \
  --state-dir /path/to/bridge/state \
  --limits-file /path/to/approved.toml \
  --read-rpc-url http://127.0.0.1:8547 \
  --out-dir /path/to/bridge/out \
  --executor-address 0x742A5a4734c8Fd002C7d0a4a6C868873cb34718D \
  --governor-live-trading-config-flag \
  --grant-leases
```

*注意：所有敏感信息仅通过受保护的文件路径或受限环境变量传入，禁止包含字面密钥。*

### 2.2 Engine Live 完整参数说明（衍生自 `rh-engine run --help`）

以下为实盘运行必需提供的全部参数（含并行 L-fix 必填项）：

| 参数名 | 属性 | 说明 |
|---|---|---|
| `--mode live` | **REQUIRED** | 操作模式，启用实盘路径 |
| `--i-understand-this-sends-real-transactions` | **REQUIRED** | 显式实盘免责确认标志 |
| `--ctl-sock <PATH>` | **REQUIRED** | 控制面 UDS 路径，父目录权限必须为 `0700` |
| `--state-dir <DIR>` | **REQUIRED** | 状态目录（用于 presend journal、flock、events、trace） |
| `--key-file <PATH>` | **REQUIRED** | 签名私钥文件路径（权限 `0600` 或 `0400`） |
| `--signer-expected-address <HEX>` | **REQUIRED** | 预期签名者地址，启动强校验派生地址 |
| `--limits-file <PATH>` | **REQUIRED** | 经核准的 SignerLimits JSON 路径 |
| `--pool-whitelist <PATH>` | **REQUIRED** | 允许套利的流动性池白名单 JSON |
| `--watchlist <PATH>` | **REQUIRED** | 观察池及交易对索引配置 JSON |
| `--tax-cache <PATH>` | **REQUIRED** | 代币税费缓存 JSON（要求 24 小时内新鲜度） |
| `--pair-persistence <PATH>` | **REQUIRED** | 交易对持久化统计数据表 JSON |
| `--plan-config <PATH>` | **REQUIRED** | 套利计划严格配置（执行器版本、保护频带、金额上限） |
| `--max-orders-session <N>` | **REQUIRED** | 会话最大发单数（L-fix 取消隐式默认，显式必填，首次推荐 `20`） |
| `--max-worst-gas-wei-session <WEI>` | **REQUIRED** | 会话累计最大 worst-case gas 限制（wei，显式必填） |
| `--min-block-margin <N>` | **REQUIRED** | 预留区块时效冗余（推荐 `15`） |
| `--min-deadline-margin-s <SEC>` | **REQUIRED** | 预留时间时效冗余（推荐 `1.5`） |
| `--rpc-url <URL>` | **REQUIRED** | 本地 Nitro 节点读 RPC（固定 `http://127.0.0.1:8547`） |
| `--node-ws <URL>` | **REQUIRED** | 本地 Nitro 节点 WebSocket（默认 `ws://127.0.0.1:8548`） |
| `--diag-dir <DIR>` | **RECOMMENDED** | 诊断与性能指标目录（默认 `<state-dir>/diag`） |

### 2.3 Engine 生产启动示例命令

```bash
RH_LIVE_ARMED=1 /path/to/rh-engine run \
  --mode live \
  --i-understand-this-sends-real-transactions \
  --ctl-sock /path/to/run/ctl.sock \
  --state-dir /path/to/engine/state \
  --diag-dir /path/to/engine/diag \
  --key-file /path/to/protected/signer.key \
  --signer-expected-address 0x6370ef2f4db3611d657b90667de398a2cc2a370c \
  --limits-file /path/to/limits.json \
  --pool-whitelist /path/to/whitelist.json \
  --watchlist /path/to/watchlist.json \
  --tax-cache /path/to/tax_cache.json \
  --pair-persistence /path/to/pair_persistence.json \
  --plan-config /path/to/plan_config.json \
  --max-orders-session 20 \
  --max-worst-gas-wei-session 1000000000000000000 \
  --min-block-margin 15 \
  --min-deadline-margin-s 1.5 \
  --rpc-url http://127.0.0.1:8547 \
  --node-ws ws://127.0.0.1:8548
```

---

## 3. 首单与第一阶观察步骤（First-order Observation）

首次实盘启动后，系统在发出首笔订单时，操作员必须依次按以下 4 步进行第一阶核验：

### 3.1 观察 Gate 事件日志 (`<state-dir>/events.jsonl`)
- 检查是否存在规范的状态流转序列：
  `OrderReserved` -> `OrderCommitted` -> `OrderSent` -> `OrderOutcome` -> `OrderOutcomeAcked`。
- 核对订单金额、gasLimit、最大费用是否在 SignerLimits 限额内。
- 确认未出现意外的拒绝事件（`Refusal`）或停机报警（`Halted`）。

### 3.2 观察预发送日志 (`<state-dir>/presend_intent.bin`)
- 验证日志文件单调推进：当前 seq 递增（意图、结果、ACK 均正确持久化且落盘）。
- 确认没有未确认悬挂订单（unacked outcomes），未完成订单集合处于清空状态。

### 3.3 观察链上交易回执 (Receipts)
- 通过本地节点接口查询回执：
  `curl -s -X POST http://127.0.0.1:8547 -H "Content-Type: application/json" -d '{"jsonrpc":"2.0","method":"eth_getTransactionReceipt","params":["<tx_hash>"],"id":1}'`
- 核实回执字段：
  1. `status == "0x1"`（交易成功执行，无 revert）；
  2. `to` 地址严格等于 `0x742A5a4734c8Fd002C7d0a4a6C868873cb34718D`；
  3. 实际消耗的 `gasUsed` 处于合理范围（≤ 计划评估值）；
  4. 解析回执中的事件日志，确认代币增量净利润已归集入 Executor 合约。

### 3.4 链上余额前后对比 (Balance Before / After)
- 查询签名账户（Signer）与执行器（Executor）首单前后的原生代币余额：
  `curl -s -X POST http://127.0.0.1:8547 -H "Content-Type: application/json" -d '{"jsonrpc":"2.0","method":"eth_getBalance","params":["<address>","latest"],"id":1}'`
- **核验算式**：
  `signer_spent = balance_before - balance_after`
  必须满足：`signer_spent <= worst_case_gas_wei`。
- 对比套利目标代币（WETH / 稳定币）的余额增长，确保净利润为正且覆盖 gas 成本。

---

## 4. 应急停机与回滚指南 (Rollback & Emergency Stop)

系统设计了 4 道互相独立的停机防线，任一方式均可在数毫秒至秒级内阻断交易写出：

### 4.1 四道紧急切断机制

1. **第一防线：Engine `LIVE_STOP` 杀手开关**
   - 执行命令：`touch <engine-state-dir>/LIVE_STOP`
   - **效果**：Engine 的文件系统监听线程（20 ms 周期）和发单链路立即感知，阻断后续任何订单的 `check_and_reserve`；若该文件在启动时存在，Engine 将直接拒绝拉起。
2. **第二防线：Bridge 状态目录杀手开关**
   - 执行命令：`touch <bridge-state-dir>/LIVE_STOP`（或 Bridge 指定的 kill switch 路径）
   - **效果**：Bridge 立即停止发放新的可用交易租约（leases），并向控制面通知停机。
3. **第三防线：撤销租约 (Revoke Lease)**
   - 通过控制面或 Bridge 发出撤销指令，令当前 lease 立即标记为 `active = false`。
   - **效果**：Gate 在 commit 期对未完成租约直接拒绝（`RefusalReason::NoValidLease`），阻止后续发单。
4. **第四防线：优雅退出信号 (SIGTERM)**
   - 执行命令：`kill -TERM <engine_pid>`
   - **效果**：Engine 立即拒绝新单，允许在途单的回执轮询在 10 秒超时窗口内安全收尾并落盘 journal，向 Bridge 回应 ACK 后发出 `halted`，最终以规范退出码 `143` 退出。

### 4.2 回滚与状态恢复步骤
1. 确认已向进程发送停机信号，检查进程已退出：`ps aux | grep rh-engine`。
2. 保持 `<state-dir>/presend_intent.bin` 完好，严禁在故障后手动删除或截断 journal 文件。
3. 检查链上最后一笔交易状态及 nonce。
4. 若需恢复测试或重新启动，必须先移除 `LIVE_STOP` 文件，并重新执行启动前核查清单。
