# Rust 热路径 Live 模式运行手册

本手册适用于 `rh-engine` 的 `live` feature 生产构建。首次 P4 实盘必须由用户单独批准并人工执行；代码交付与 mock 验证本身不构成实盘授权。

---

## 1. 启动前安全规范与禁令

### 1.1 严禁持久化 `RH_LIVE_ARMED`
- **绝不持久化**：严禁将 `RH_LIVE_ARMED=1` 写入任何持久化环境配置文件（包括 `/etc/environment`、`/etc/profile`、`~/.bashrc`、`~/.zshrc`、`.env` 文件、以及任何 `systemd` unit 文件）。
- **仅单次手动传入**：必须且仅允许在单次交互式命令行调用前缀临时声明（如 `RH_LIVE_ARMED=1 rh-engine run ...`），确保每次启动都是显式的人工授权行为，防止任何守护进程重启或误触发直接进入实盘武装状态。
- **代码校验机制**：在 `runner.rs:572-576` 中，引擎在启动初始化之初首先检查 `RH_LIVE_ARMED=1`。若未设置该变量，进程将立即终止并报错退出（`L2 armed check failed: --mode live requires environment variable RH_LIVE_ARMED=1`）。这意味着未声明武装变量的空跑测试无法走到后续的 Limits JSON 解析及代币税缓存新鲜度检查。

### 1.2 明确严禁 systemd `Restart=always`
- **严禁自动重启**：`rh-engine` 与 `hotpath_bridge.py` 均**严禁**配置 systemd 的 `Restart=always` 或任何无上限自动重启策略（包括 `Restart=on-failure`）。
- **原因与危害**：
  1. 所有故障停机（包括触发 `LIVE_STOP`、网络抖动、nonce 状态不一致、回执超时、超出限额、或资金不足）均属于保护性 **fail-closed**；
  2. 自动重启会导致 Rust 会话累计计数（`--max-orders-session` 与 `--max-worst-gas-wei-session`）**清零重置**，击穿会话级风控底线，可能引发失控发单或重试风暴；
  3. 任何异常停机后，必须由操作员人工核查 journal 及链上状态，确认无隐患后方可手动重新拉起。

### 1.3 启动前核查清单
1. 确认基于最新已审计提交（基线 `fd293730fc662310dbfc8400267ebf80874612f3`），并检查 `git status` 干净。
2. 在 `rh_engine` 目录构建 live 二进制：`cargo build --locked --release --features live`，target 必须在外置盘或节点授权目录。
3. 执行发布预检，核对 `--build-info` 中 `profile=release`、`test_bypasses_compiled=false`、`features` 含 `live`。
4. 密钥文件由操作者预先放置；必须属于当前运行用户且权限严格为 `0600` 或 `0400`。严禁在命令行、日志、配置文件或本手册中出现私钥明文。
5. `--signer-expected-address` 必须与密钥派生地址一致；加载器会强校验属主、权限及派生地址。
6. 确认三处 Executor 地址一致（必须忽略大小写完全一致）：
   - Rust 内置常量：`0x742A5a4734c8Fd002C7d0a4a6C868873cb34718D` (`EXECUTOR_ADDRESS`)
   - Limits 配置文件中的 `executor_address`
   - Bridge 启动参数 `--executor-address`
7. 确认 `LIVE_STOP` 文件不存在（默认 `<state-dir>/LIVE_STOP`）。
8. live 读 RPC 固定为本机 `http://127.0.0.1:8547`，不接受 `--allow-remote-rpc`；WebSocket 默认 `ws://127.0.0.1:8548`。
9. **代币税缓存新鲜度校验（F-1 规则，`tax_guard.rs:49-160`）**：
   - 缓存文件必须为合法 JSON 且包含 `tax_results` 或 `slots` 对象，条目总数不可为 0；
   - 其中的每一条条目均必须显式包含可解析的时间戳字段 `probed_at_utc` 或 `probed_at`（通用 `timestamp` 字段不被接受）；
   - 放行条件为所有条目中最老的时间戳 `oldest_entry_ts >= now - 24h`（86400 秒）；
   - 文件元数据 `file_mtime` 与根对象 `_meta` 仅在过期报错时作为诊断信息打印，**不作为放行依据**；
   - 运行中若缓存过期，watchdog 线程将触发 `gate_tax.halt_with_alert("TAX_CACHE_EXPIRED", 86400)` 停机；
   - **刷新缓存后必须重启引擎**，引擎启动时一次性加载缓存，不支持热重载。
10. **路径安全规则与代码冲突排查（H1 规则，`rh_submit/src/path_safety.rs` & `runner.rs:690-713`）**：
    - 代码中预设了禁止前缀 `DEFAULT_FORBIDDEN_PREFIX = "/home/ubuntu/rh"`；
    - 在进入主循环前，`runner.rs` 会对所有路径参数（`ctl_sock`, `state_dir`, `kill_file`, `pool_whitelist`, `diag_dir`, `watchlist`, `tax_cache`, `pair_persistence`, `key_file`, `limits_file`）逐项执行 `verify_paths_safe` 检查；
    - 若节点的运行环境用户为 `ubuntu`（家目录为 `/home/ubuntu`），则任何以 `~/rh/...` 为前缀展开后的路径（即 `/home/ubuntu/rh/...`）都会被 `verify_paths_safe` 判定为违规并报 `H1 path safety violation`，导致引擎启动失败；
    - **实盘部署应对**：正式密钥、Limits、代币税缓存的实际存放路径不能盲目置于 `/home/ubuntu/rh/` 下，必须由用户在节点上确认合规的独立受控路径（如 `~/hotpath/...` 或 `/data/...` 下并严格设定 0600/0400 权限），不能假定 `~/rh/...` 可直接通过校验。
11. 确认 Python bridge 能通过 UDS 发放有效租约并持续维持 `governor_ok=true` 心跳。

---

## 2. 生产命令格式与完整参数

### 2.1 Python Bridge 生产启动命令
Bridge 生产形态必须包含且仅包含以下参数，显式区分 stage（`canary` 或 `window`），严禁添加其他 governor 策略放宽参数：

```bash
env LIVE_TRADING=1 python3 tools/live/hotpath_bridge.py \
  --stage canary \
  --eth-usd "${ETH_USD_PRICE:?由用户填写启动时参考价}" \
  --ctl-sock /path/to/run/ctl.sock \
  --state-dir /path/to/bridge/state \
  --limits-file /path/to/live_limits.approved.v3.toml \
  --read-rpc-url http://127.0.0.1:8547 \
  --out-dir /path/to/bridge/out \
  --executor-address 0x742A5a4734c8Fd002C7d0a4a6C868873cb34718D \
  --governor-live-trading-config-flag \
  --grant-leases
```

> **重要文件格式区分**：
> - Bridge 接收的 `--limits-file` 是 **Governor 策略 TOML**（如 `live_limits.approved.v3.toml`），控制 daily gas、日内最大回撤、借贷额度上限与熔断基线；
> - Rust 引擎接收的 `--limits-file` 是 **SignerLimits JSON**（见后文），用于 EOA 签名者层级的链上约束校验。两者格式截然不同，不可混用！

---

### 2.2 Engine Live 完整参数说明（衍生自 `rh-engine run --help`）

以下为完整模板参数（含 K3 时序参数与会话级硬约束）。时序示例取 `rh_engine/tests/test_live_armed.rs:338-346` 的 300ms / 600000ms / 500000000ns / 2000000000ns / 10000000000ns，作为待一级确认的候选值，不构成生产参数批准：

| 参数名 | 属性 | 说明与约束 |
|---|---|---|
| `--mode live` | **REQUIRED** | 操作模式，启用实盘发单路径 |
| `--i-understand-this-sends-real-transactions` | **REQUIRED** | 显式实盘免责确认标志 |
| `--ctl-sock <PATH>` | **REQUIRED** | 控制面 UDS 路径，父目录权限必须为 `0700` |
| `--state-dir <DIR>` | **REQUIRED** | 状态目录（用于 presend journal、flock、events、trace） |
| `--key-file <PATH>` | **REQUIRED** | 签名私钥文件路径（权限 `0600` 或 `0400`） |
| `--signer-expected-address <HEX>` | **REQUIRED** | 预期签名者地址，启动强校验派生地址 |
| `--limits-file <PATH>` | **REQUIRED** | 经核准的 **SignerLimits JSON** 路径（严格包含 `executor_address`, `allowed_tokens`, `allowed_pools`, `max_amount_in`, `max_gas_limit`, `max_fee_per_gas`, `max_deadline_horizon_s`, `max_block_horizon`） |
| `--pool-whitelist <PATH>` | **REQUIRED** | 允许套利的流动性池白名单 JSON |
| `--watchlist <PATH>` | **REQUIRED** | 观察池及交易对索引配置 JSON |
| `--tax-cache <PATH>` | **REQUIRED** | 代币税费缓存 JSON（每条条目含 `probed_at_utc` 或 `probed_at`，且在 24 小时内） |
| `--pair-persistence <PATH>` | **REQUIRED** | 交易对持久化统计数据表 JSON |
| `--plan-config <PATH>` | **REQUIRED** | 套利计划严格配置（执行器版本、保护频带、金额上限） |
| `--max-orders-session <N>` | **REQUIRED** | 会话最大发单数（L-fix 取消隐式默认，显式必填且 `> 0`；**canary 阶段设为 `1`**，window 阶段设为 `20` 或 `200`） |
| `--max-worst-gas-wei-session <WEI>` | **REQUIRED** | 会话累计最大 worst-case gas 限制（wei，显式必填且 `> 0`；**canary 阶段设为单笔最坏上限 `200000000000000` 即 2e14 wei / 0.0002 ETH**；window 阶段设为会话总上限如 `2000000000000000` 即 2e15 wei / 0.002 ETH） |
| `--max-head-age-ms <MS>` | **REQUIRED** | K3 参数 1：节点最新区块 head 最大容忍时延（毫秒，硬上限 `≤ 1000`，候选示例 `300`） |
| `--head-stale-halt-ms <MS>` | **REQUIRED** | K3 参数 2：head 持续陈旧触发停机阈值（毫秒，必须 `> max-head-age-ms`，候选示例 `600000`（10min）） |
| `--nonce-ahead-grace-ns <NS>` | **REQUIRED** | K3 参数 3：发单后 nonce ahead 宽限窗口（纳秒，推荐 `500000000` 即 500 ms） |
| `--poller-stale-bound-ns <NS>` | **REQUIRED** | K3 参数 4：nonce poller 快照最大容忍陈旧时间（纳秒，Live 模式强制 `≤ 2000000000` 即 2 s，推荐 `2000000000`） |
| `--poller-continuous-stale-halt-ns <NS>` | **REQUIRED** | K3 参数 5：nonce poller 持续陈旧触发停机阈值（纳秒，推荐 `10000000000` 即 10 s） |
| `--eth-usd-start <USD>` | **REQUIRED** | D7 参数：启动时 ETH/USD 价格（正有限浮点数，与 Bridge 使用的共同估值保持一致） |
| `--min-block-margin <N>` | **REQUIRED** | 预留区块时效冗余（推荐 `15`） |
| `--min-deadline-margin-s <SEC>` | **REQUIRED** | 预留时间时效冗余（推荐 `1.5`） |
| `--rpc-url <URL>` | **REQUIRED** | 本地 Nitro 节点读 RPC（固定 `http://127.0.0.1:8547`） |
| `--node-ws <URL>` | **REQUIRED** | 本地 Nitro 节点 WebSocket（默认 `ws://127.0.0.1:8548`） |
| `--diag-dir <DIR>` | **RECOMMENDED** | 诊断与性能指标目录（默认 `<state-dir>/diag`） |

---

### 2.3 Engine 生产启动示例命令

#### 阶段 A：Canary 阶段（1 单验证，单笔 worst-case gas 限制）

```bash
RH_LIVE_ARMED=1 /path/to/rh-engine run \
  --mode live \
  --i-understand-this-sends-real-transactions \
  --ctl-sock /path/to/run/ctl.sock \
  --state-dir /path/to/engine/state \
  --diag-dir /path/to/engine/diag \
  --key-file /path/to/protected/signer.key \
  --signer-expected-address "${SIGNER_EXPECTED_ADDRESS:?填写已核对的实际 EOA}" \
  --limits-file /path/to/limits.json \
  --pool-whitelist /path/to/whitelist.json \
  --watchlist /path/to/watchlist.json \
  --tax-cache /path/to/tax_cache.json \
  --pair-persistence /path/to/pair_persistence.json \
  --plan-config /path/to/plan_config.json \
  --max-orders-session 1 \
  --max-worst-gas-wei-session 200000000000000 \
  --max-head-age-ms 300 \
  --head-stale-halt-ms 600000 \
  --nonce-ahead-grace-ns 500000000 \
  --poller-stale-bound-ns 2000000000 \
  --poller-continuous-stale-halt-ns 10000000000 \
  --eth-usd-start "${ETH_USD_PRICE:?用户填写当前参考价}" \
  --min-block-margin 15 \
  --min-deadline-margin-s 1.5 \
  --rpc-url http://127.0.0.1:8547 \
  --node-ws ws://127.0.0.1:8548
```

#### 阶段 B：Window 阶段（正式运行窗口，会话累计限制）

```bash
RH_LIVE_ARMED=1 /path/to/rh-engine run \
  --mode live \
  --i-understand-this-sends-real-transactions \
  --ctl-sock /path/to/run/ctl.sock \
  --state-dir /path/to/engine/state \
  --diag-dir /path/to/engine/diag \
  --key-file /path/to/protected/signer.key \
  --signer-expected-address "${SIGNER_EXPECTED_ADDRESS:?填写已核对的实际 EOA}" \
  --limits-file /path/to/limits.json \
  --pool-whitelist /path/to/whitelist.json \
  --watchlist /path/to/watchlist.json \
  --tax-cache /path/to/tax_cache.json \
  --pair-persistence /path/to/pair_persistence.json \
  --plan-config /path/to/plan_config.json \
  --duration-s 21600 \
  --max-orders-session 200 \
  --max-worst-gas-wei-session 2000000000000000 \
  --max-head-age-ms 300 \
  --head-stale-halt-ms 600000 \
  --nonce-ahead-grace-ns 500000000 \
  --poller-stale-bound-ns 2000000000 \
  --poller-continuous-stale-halt-ns 10000000000 \
  --eth-usd-start "${ETH_USD_PRICE:?用户填写当前参考价}" \
  --min-block-margin 15 \
  --min-deadline-margin-s 1.5 \
  --rpc-url http://127.0.0.1:8547 \
  --node-ws ws://127.0.0.1:8548
```

---

## 3. 首单与第一阶观察步骤（First-order Observation）

首次实盘启动（Canary 阶段）后，系统在发出首笔订单时，操作员必须依次按以下 4 步进行第一阶核验：

### 3.1 观察 Gate 事件日志 (`<state-dir>/events.jsonl`)
- 检查是否存在规范的真实状态流转事件（代码对应 `rh_ctl/src/events.rs:654-740`）：
  - `event_type == "order_sent"`：包含 `seq`, `order_id`, `lease_id`, `nonce`, `tx_hash`, `worst_case_wei`, `head_block_at_send` 等字段；
  - `event_type == "order_outcome"`：包含 `seq`, `order_id`, `tx_hash`, `result` (`success` / `revert` / `not_included` / `expired_unknown` / `skipped_onchain`), `gas_spent_wei`, `block`, `receipt_status`；
  - `event_type == "settlement_correction"`（若发生）：修正实际结算 gas；
  - 确认未出现非预期的拒绝事件（`event_type == "refused"`，含拒绝 reason）或异常停机事件（`event_type == "halted"`）。
- 核对订单金额、gasLimit、最大费用是否在 SignerLimits 限额内。

### 3.2 观察预发送日志 (`<state-dir>/presend_intent.bin`)
- 验证日志文件单调推进：当前 seq 递增（意图 Intent、结果 Outcome、确认 ACK 均正确持久化且落盘）。
- 确认没有未确认悬挂订单（unacked outcomes），未完成订单集合处于清空状态。

### 3.3 观察链上交易回执 (Receipts) 与 Nitro 特性
- 通过本地节点接口查询回执：
  ```bash
  curl -s -X POST http://127.0.0.1:8547 \
    -H "Content-Type: application/json" \
    -d '{"jsonrpc":"2.0","method":"eth_getTransactionReceipt","params":["<tx_hash>"],"id":1}'
  ```
- **核心核验项**：
  1. `status == "0x1"`（交易执行成功）；
  2. `to` 地址严格等于 `0x742A5a4734c8Fd002C7d0a4a6C868873cb34718D`；
  3. **L1 Gas 与实际消耗**：检查 `gasUsed` 与 Arbitrum Nitro 特有的 `gasUsedForL1` 字段，确认`gasUsedForL1` 已包含在 `gasUsed` 中，禁止重复加算；总费用按 `gasUsed × effectiveGasPrice` 计算并对照评估 floor；
  4. **合约跳过检查 (`ArbSkipped`)**：解析回执 Logs 中的事件。若目标池流动性或套利利润在链上瞬时未达 `minProfit`，`ArbExecutorV2` 会安全跳过套利操作（触发 `ArbSkipped` 事件而不是整笔 revert），此时仅消耗基础执行 gas；若成功套利则确认代币增量净利润已归集入 Executor 合约。

### 3.4 链上余额与 Nonce 前后对比 (Balance & Nonce Verification)
- **Nonce 对齐验证**：
  查询签名账户的 `eth_getTransactionCount`：
  ```bash
  curl -s -X POST http://127.0.0.1:8547 \
    -H "Content-Type: application/json" \
    -d '{"jsonrpc":"2.0","method":"eth_getTransactionCount","params":["<signer_address>","latest"],"id":1}'
  ```
  确认 `latest == pending`，且比首单发单前严格单调递增 `1`，无未决悬挂交易。
- **余额扣减核算**：
  查询签名账户（Signer）首单前后的原生代币余额：
  ```bash
  curl -s -X POST http://127.0.0.1:8547 \
    -H "Content-Type: application/json" \
    -d '{"jsonrpc":"2.0","method":"eth_getBalance","params":["<signer_address>","latest"],"id":1}'
  ```
  **核验算式**：
  `signer_spent = balance_before - balance_after`
  必须满足：`signer_spent <= worst_case_gas_wei`。

---

## 4. 应急停机与回滚指南 (Rollback & Emergency Stop)

系统设计了 4 道互相独立的停机防线，任一方式均可在数毫秒至秒级内阻断交易写出：

### 4.1 四道紧急切断机制

1. **第一防线：Engine `LIVE_STOP` 杀手开关**
   - 执行命令：`touch <engine-state-dir>/LIVE_STOP`
   - **效果**：Engine 的文件系统监听线程（20 ms 周期）和发单链路立即感知，阻断后续任何订单的 `check_and_reserve`；若该文件在启动时存在，Engine 将直接拒绝拉起。
2. **第二防线：Bridge Governor 杀手开关（limits-file 模式）**
   - 执行命令：`touch <bridge-state-dir>/governor/TRADING_KILL_SWITCH`
   - **效果**：Bridge 立即停止发放新的可用交易租约（leases），并向控制面通知停机。
3. **第三防线：撤销租约 (Revoke Lease)**
   - 通过控制面或 Bridge 发出撤销指令，令当前 lease 立即标记为 `active = false`。
   - **效果**：Gate 在 commit 期对未完成租约直接拒绝（`RefusalReason::NoValidLease`），阻止后续发单。
4. **第四防线：按明确 PID 优雅退出信号 (SIGTERM)**
   - 执行命令：`kill -TERM <ENGINE_PID>`（先等 engine 回执/ACK 收尾，再确认 bridge drain 已完成；必要时对该 bridge 的明确 PID 发 SIGTERM）
   - **绝对禁止 `pkill`**：严禁使用 `pkill -f rh-engine` 或任何按进程名模糊匹配的杀进程命令，防止误伤节点守护进程或其它测试实例！
   - **效果**：Engine 立即拒绝新单，允许在途单的回执轮询在 10 秒超时窗口内安全收尾并落盘 journal，向 Bridge 回应 ACK 后发出 `halted`，最终以规范退出码 `143` 退出。Bridge 默认 SIGTERM 会直接退出；不得在 ledger/ACK 未收尾时同时杀掉 bridge。

### 4.2 回滚与状态恢复步骤
1. 确认已向进程发送停机信号，按明确 PID 检查进程已退出：`ps -p <ENGINE_PID>`。
2. 保持 `<state-dir>/presend_intent.bin` 完好，严禁在故障后手动删除或截断 journal 文件。
3. 检查链上最后一笔交易状态及 nonce。
4. 若需恢复测试或重新启动，必须先移除 `LIVE_STOP` 文件，并重新执行启动前核查清单。


具体部署命令与启动顺序见 `P4_LAUNCH_COMMANDS_CN.md`。engine 必须先建立 socket，再在 30s bridge startup timeout 内启动 bridge；两阶段共用 Governor 状态以保留累计预算。
