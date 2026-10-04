# 发送通道 A/B/C 延迟下限探针操作手册 (SEND_PATH_PROBE_RUNBOOK)

本文档面向在 Ohio 实盘机上运行 `tools/live/send_path_probe.py` 的操作人员，用于在**极少量真实交易、零资金风险**的前提下，精准测量 Robinhood 链上三大发送通道（A 官方 / B Eira / C BlockRazor）从"看到块 N feed 到落块 N+k"的延迟下限及块内位置分布。

---

## 1. 核心目标与通道定义

在"看到块 N 的 feed 就立即发送"的条件下，各通道落在 $N+k$ 的 $k$ 分布与块内 $txIndex$ 分布：
- **通道 A（官方 Sequencer）**：`https://sequencer.mainnet.chain.robinhood.com`（直连官方 sequencer，实盘 baseline 通常 $k \ge 2$）
- **通道 B（Eira Send）**：`https://send-use2-az{1,2,3}.eiranodes.dev`（默认 az2，支持 az1/az2/az3；请求头 `X-Api-Key` 鉴权；免费 key 限速 2/s、突发 5/s、2 万/天；支持 429 退避重试与 -32006 归一化）
- **通道 C（BlockRazor）**：`https://us.robinhood.blockrazor.io`（免费注册用户限速 1 笔 / 5 秒；支持 URL 路径追加 token 或自定义 Header 鉴权）

---

## 2. 安全与风控保底机制

探针设计立足于第一性原理，实施最严格的资金安全防护：
1. **必然跳过的守卫设计**：
   - 构造 `executeArbGuarded` 交易，通过 read RPC 调用 Uniswap V3 池的 `slot0()` 实时读取 `sqrtPriceX96`。
   - 将守卫区间 $[lo, hi]$ 设置在当前价格之外的极窄区间（断言当前价格不在区间内）。
   - 链上执行时，ArbExecutorV2 评估守卫失败，立即 `emit ArbSkipped(guardIndex, observed)` 并返回，**完全不触发 Morpho 闪电贷、不进行任何代币兑换、不产生资金转移**。
   - 单笔交易仅消耗约 4.6万-6万 gas（仅相当于一次简单的合约只读检查 + 抛出事件）。
2. **多层模拟准入**：
   - 构造后先在 read RPC（latest 块）上执行 `eth_call` 模拟，必须返回 `"0x"`（即触发 ArbSkipped 正常退出）；若模拟发生 revert 或返回非空，严禁发送！
3. **受限签名器复用**：
   - 签名路径完全复用受限的 `ExecutorSigner`（v2 版本），严禁任何自定义签名，不放宽 EIP-1559、4663 链 ID、白名单与限额约束。
4. **严格顺序 Nonce 锁定**：
   - 内存与链上严格保证只有 1 笔交易在飞（in-flight max 1）；
   - 上一笔发出后必须等待 10s 内获得回执并确认落块后，才递增 nonce 进入下一轮；
   - 任何超时未确认 → **立即停止并退出**，绝不盲目重发，绝不加价覆盖！
5. **非跳过回执停机警报**：
   - 每笔回执逐项解析：若 status != 1，或未包含 `ArbSkipped` 事件，或包含 `ArbExecuted` / 转账事件，立即触发 `NonSkipReceipt` 严重报警并紧急刹车停机！
6. **双重绝对上限与花费熔断**：
   - 单通道笔数上限：默认 20，代码硬编码绝对上限 40（超过直接拒绝）；
   - 全局累计花费上限：默认 $3 \times 10^{14}$ wei（0.0003 ETH），绝对上限 $10^{15}$ wei（0.001 ETH）；达到上限立即停止；
7. **防止与实盘 Engine 冲突**：
   - 启动前自动检查 `pgrep -f tools.live.engine`，若发现 engine 正在运行，主动拒绝启动，彻底消除 nonce 竞争隐患。
8. **紧急制动 Kill-File**：
   - 运行中持续监控 `~/rh/secrets/PROBE_STOP`，文件一旦创建立即停止。

---

## 3. 密钥与 Token 放置准备（Ohio 实盘机）

所有密钥文件必须为普通文件（非软链接），权限必须设为 `0600`，父目录权限必须为 `0700`。
为避免在终端历史记录或命令行参数中泄露明文，**严禁在命令行直接传递密钥**，必须使用带有 `-s`（无回显）的 `read` 命令写入文件：

### 3.1 创建目录并收紧权限
```bash
mkdir -p ~/rh/secrets
chmod 700 ~/rh/secrets
```

### 3.2 写入 Eira API Key (`~/rh/secrets/eira_send.key`)
```bash
touch ~/rh/secrets/eira_send.key
chmod 600 ~/rh/secrets/eira_send.key
echo -n "请输入 Eira API Key: " && read -s EIRA_KEY && echo -n "$EIRA_KEY" > ~/rh/secrets/eira_send.key && unset EIRA_KEY
echo ""
```

### 3.3 写入 BlockRazor Token (`~/rh/secrets/blockrazor_send.token`)
```bash
touch ~/rh/secrets/blockrazor_send.token
chmod 600 ~/rh/secrets/blockrazor_send.token
echo -n "请输入 BlockRazor Token: " && read -s BR_TOKEN && echo -n "$BR_TOKEN" > ~/rh/secrets/blockrazor_send.token && unset BR_TOKEN
echo ""
```

### 3.4 核对私钥与白名单路径
- 签名钱包私钥文件：`~/rh/secrets/live_owner.key`（已有，确保权限 0600）
- 池白名单：`~/rh/config/pool_whitelist.json`（或与实盘一致的池白名单文件）
- ArbExecutorV2 合约地址：从实盘环境变量或启动脚本获取（如 `$EXECUTOR_ADDRESS`）

---

## 4. 实盘操作作业流程

操作遵循标准的三步流程：**Preflight 预检 → Run 发送 → Report 对账**。

### 步骤一：Preflight 预检（不签名、不发真实交易）

运行 preflight 进行网络延迟探测、钱包余额与 nonce 校验、slot0 读取及链上模拟：
```bash
python3 -m tools.live.send_path_probe preflight \
  --executor-address 0x<DEPLOYED_V2_EXECUTOR_ADDRESS> \
  --pool-whitelist ~/rh/config/pool_whitelist.json \
  --eira-key-file ~/rh/secrets/eira_send.key \
  --eira-az az2 \
  --blockrazor-token-file ~/rh/secrets/blockrazor_send.token
```

**预期输出核验要点**：
- `Engine Check`: 无 engine 运行，顺利通过；
- `EOA Address & Balance`: 正常读取钱包地址及余额（建议余额 $\ge 0.005$ ETH）；
- `Simulation`: 显示 `sim_status: OK_SKIPPED`，确认合约在当前链上状态下模拟跳过成功；
- `RTT Measurements`: 输出三大通道 10 次探测的 p50 / p90 毫秒时延。

---

### 步骤二：Run 实盘探针发送

在明确知晓将发送极小额真实跳过交易的情况下，带上确认参数启动：
```bash
RUN_DIR=~/rh/probe_runs/run_$(date +%Y%m%d_%H%M%S)

python3 -m tools.live.send_path_probe run \
  --i-understand-this-sends-real-transactions \
  --key-file ~/rh/secrets/live_owner.key \
  --executor-address 0x<DEPLOYED_V2_EXECUTOR_ADDRESS> \
  --pool-whitelist ~/rh/config/pool_whitelist.json \
  --paths A,B \
  --per-path 20 \
  --max-total-spend-wei 300000000000000 \
  --out-dir "$RUN_DIR" \
  --eira-key-file ~/rh/secrets/eira_send.key \
  --eira-az az2
```
*(如需同时测试 BlockRazor，在 `--paths` 中追加 `C` 并传入 `--blockrazor-token-file`)*

**发送中控制**：
- 若需紧急终止：在另一终端执行 `touch ~/rh/secrets/PROBE_STOP`，探针将在下一次循环前安全退出。

---

### 步骤三：Report 报告生成与核账

运行完成后，自动生成或手动针对指定目录生成对比报告：
```bash
python3 -m tools.live.send_path_probe report "$RUN_DIR" --eth-usd 2500
```

**报告示例**：
```markdown
# Send Path Probe Report

- **Run Directory**: `~/rh/probe_runs/run_20261004_150000`
- **Total Probes**: 40
- **Total Spend**: 51200000000000 wei (0.000051 ETH, $0.1280 USD)

## Path Comparison

| Path | Sent | Receipts | k=1 Ratio | k=0 | k=1 | k=2 | k=3 | k>=4 | RTT p50 (ms) | RTT p90 (ms) | txIdx (min/p50/max) |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **A** | 20 | 20 | 5.0% | 0 | 1 | 18 | 1 | 0 | 12.4 | 18.2 | 8/14/22 |
| **B** | 20 | 20 | 85.0% | 0 | 17 | 3 | 0 | 0 | 8.1 | 11.5 | 1/2/4 |
```

---

## 5. 预期花费与核对审计

### 5.1 预期费用测算
- 单笔 gasUsed：约 46,000 ~ 52,000 gas
- 当前链上 Base Fee：约 0.025 ~ 0.03 gwei
- 单笔花费：约 $1.25 \times 10^{12}$ wei（$\approx 0.00000125$ ETH，折合约 \$0.003 USD）
- 完整一次测试（两通道各 20 笔，共 40 笔）：总花费约 $5 \times 10^{13}$ wei（$\approx 0.00005$ ETH，折合约 **\$0.12 USD**）

### 5.2 审计对账与链上核查
1. **本地账本**：检查 `$RUN_DIR/probe_ledger.jsonl`，每一行包含该笔发送时间戳、HTTP 状态、交易哈希、落块高度、是否跳过等完整日志。
2. **链上状态核对**：
   - 随机抽取 2~3 笔交易的 `tx_hash`，在区块浏览器（Robinhood Explorer）中核对：
   - 确认状态为 `Success`；
   - 确认 Event Logs 中仅有 `ArbSkipped(uint8 guardIndex, uint256 observed)` 事件；
   - 确认无任何 ERC-20 Transfer 事件或 Uniswap Swap 事件；
   - 确认实际扣除的 gasUsed 符合预期（$\sim 4.6\text{w}-5.2\text{w}$）。
