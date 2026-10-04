# 发送通道 A/B/C 延迟下限探针操作手册 (SEND_PATH_PROBE_RUNBOOK, fix1)

本文档面向在 Ohio 实盘机上运行 `tools/live/send_path_probe.py` 的操作人员。探针用**极少量真实交易**测量 Robinhood 链三条发送通道（A 官方 sequencer / B Eira Send / C BlockRazor）在"看到块 N 的 feed 就立即发送"条件下的落块偏移 `k = L - N` 与块内位置分布。**最坏损失仅为 gas**（见第 2 节），不是零成本，请按第 6 节预算执行。

> 文中所有示例数值均标"示意"，**不是实测数据**。凡标注"核实"的路径/参数，上机前必须与现网 `engine_common_v2.sh` / `engine_window_v2.sh` 核对一次。

---

## 1. 通道定义（以端点实测 ENDPOINT_NOTES 为准）

| 通道 | 端点 | 鉴权 | 备注 |
| :--- | :--- | :--- | :--- |
| A 官方 | `https://sequencer.mainnet.chain.robinhood.com` | 无 | 与 live_submitter 同样的 `eth_sendRawTransaction` 语义 |
| B Eira Send | `https://send.eiranodes.dev` 与 `https://send-use2-az{1,2,3}.eiranodes.dev`（共 4 个入口，默认 az2：`--eira-az az2`） | 请求头 `X-Api-Key: <key>` | 免费档 2/s；429/-32005 退避重试一次（该笔标 `retried_429` 并从 k 统计剔除）；-32006 视为"已通过另一入口提交" |
| C BlockRazor | 默认 `https://us.robinhood.blockrazor.io`（Ohio RTT ~6.5 ms）；可选全局 `https://robinhood.blockrazor.io`（`--blockrazor-url`） | **只**用请求头 `Authorization: Bearer <token>`（token 文件只存 token 本体，探针自动拼 `Bearer `） | 免费档 1 笔 / 5 s；只接受发送类方法（`eth_chainId` 会 400）；**对任何载荷（含无效的 `0xdeadbeef`）都返回 200 + 一个"hash"，即 fire-and-forget**——探针**从不**把 200/hash 当作已被接受，一律以回执为准，无回执超时即判失败并整体停止 |

凭证**只**经请求头传递，永不进入 URL、日志、账本、异常或报告；URL 白名单拒绝任何 path/query/userinfo/非 443 端口。

---

## 2. 安全机制（为什么最坏只损失 gas）

1. **必然跳过的守卫**：每笔都是 `executeArbGuarded`，守卫为 V3 `sqrtPriceX96 ∈ [1, 10]`。V3 池的 sqrtPriceX96 恒 ≥ MIN_SQRT_RATIO(4295128740)，该区间**任何已初始化 V3 池都不可能满足**，与价格如何波动无关；链上只会走 `ArbSkipped` 跳过路径（无闪电贷、无兑换、无资金转移，单笔约 4.6–6 万 gas）。amountIn 固定 1000 wei、minProfit=1、gas_limit=150000、maxFee=2×eth_gasPrice（下限 0.1 gwei，且受签名器 1 gwei 上限约束）。
2. **双条件模拟准入 (F1)**：每笔在发送前用 `eth_call`（**`from` = 钱包地址**，因 `executeArbGuarded` 为 onlyOwner）做两次模拟，**缺一不发**：
   (a) 带守卫的 `executeArbGuarded` 成功返回 `0x`（跳过路径可达、已授权、未暂停）；
   (b) 同一 plan 的**无守卫** `sim_calldata` 必须 **revert**（HTTP 200 + JSON-RPC error）。证明即便守卫被意外穿透，交易也会因 minProfit 整笔回滚，不可能真正套利。传输失败（HTTP≠200/超时）**不算** revert，同样拒发。
3. **复用受限签名器**：只经 `ExecutorSigner`（v2）签名，不新增签名路径、不放宽任何校验；签名器的池/代币白名单与单币种 amountIn 上限取自 `--limits-file`（**与引擎同一份限额文件**，真正生效）。
4. **限额文件强约束 (F9)**：必须是 `approved_by_user=true` 的文件（无"允许未审批"开关）；探针拒绝启动的条件包括：amountIn 超过限额文件的 WETH/USDG 单笔上限、`--max-total-spend-wei` 超过 `max_gas_wei_per_day`、worst-case 单笔 gas（150000×maxFee）超过 `max_gas_wei_per_trade`、余额低于 `--min-balance-wei`（默认 2e15）或限额文件的 `min_eoa_balance_wei`。
5. **严格顺序 nonce**：启动时 `pending nonce == latest nonce`（否则说明有在途交易，拒绝）；nonce/余额/区块号/gasPrice 任何一次读取失败即**中止**（绝不回落为 0 或常量）；同一时刻最多 1 笔在途，拿到合法回执后才 nonce+1；回执 10 s 超时 → 立即停止并报告，**绝不重发、绝不加价替换**。
6. **非跳过回执即停**：status≠1、缺 `ArbSkipped`、出现 `ArbExecuted` 均立即停机并以退出码 3 + 醒目 `CRITICAL` 告警；该笔 gas 成本**照样入账**。
7. **双重绝对上限**：`--per-path` 默认 20、绝对上限 40；`--max-total-spend-wei` 默认 3e14、绝对上限 1e15；累计花费 ≥ 上限立即停止。
8. **引擎互斥（fail-closed，F6/F10）**：用 `ps -eo pid,ppid,args` 解析 argv，仅当 `-m` 与 `tools.live.engine` **相邻**（或 `-mtools.live.engine` / `tools/live/engine.py` 脚本）才算引擎进程；**没有任何命令行子串豁免**（含 "agy" 的引擎同样会被检出）；只排除探针自身 pid 及其父进程链；`ps` 缺失/超时/非 0 退出/空输出一律**拒绝**。检查分三处：启动时同步检查；**每次布防（`_arm_next_tx`）同步做一次完整检查**；**发送前最后一刻只读后台缓存**——后台线程每 150 ms 重跑一次检查（`ps` 解析，fail-closed），发送前要求缓存新鲜度 ≤250 ms 且状态为"无引擎"，否则拒发并停机（`EngineGuardStale`，退出码 3）：缓存过期、后台线程死亡、`ps` 失败/超时（状态置为"不可发"）都会拒发；一旦看到引擎进程即锁存（本次运行内不会再放行）。这样 `ps` 不在触发路径上。
9. **kill file**（`--kill-file /home/ubuntu/rh/secrets/PROBE_STOP`，存在或不可读即停，fail-closed）：启动时、每个 feed 事件循环顶、**每笔发送前最后一刻（同步 stat，不走缓存）**、回执轮询的每一轮、通道限速等待的每个 250 ms 切片都会检查。
10. **读 RPC 预算 (F14)**：公共读 RPC 默认 ≤4 rps（`--read-rps`）、总量上限 5000 次（`--read-call-budget`），429 指数退避（1 s、2 s），超预算即停。
11. **异常即停**：任何异常终止整个运行，不吞异常；`main` 只输出一行脱敏文本（已登记的密钥/token 内容、`Bearer ...`、`X-Api-Key: ...`、URL userinfo 均被替换为 `[REDACTED]`），不打印带局部变量的 traceback。退出码：0 正常，2 拒绝启动（未发任何交易），3 运行中止（含非跳过回执/超时/广播失败/超支），4 其它意外错误。

---

## 3. 测量设计（时间基准，F4/F5）

- **真实 feed 触发**：默认 `--feed-mode feed`，复用 `tools.shadow.seq_feed.SeqFeedClient` 订阅官方 feed `wss://feed.mainnet.chain.robinhood.com`（RFC7692 压缩；仅允许该主机，`--feed-url` 其它值被拒）。feed 线程死亡或 30 s 无事件 → 停机。
- **预构造 + 预模拟 + 预签名**：在等待触发块的空闲期就把"下一 nonce"的交易构造、双条件模拟、签好；feed 块到达时关键路径上**只有**"引擎缓存读取 + kill 文件 stat → 发送"。
  - 排队积压的旧 feed 事件在每次布防后被**丢弃**（`drain`），触发必须是布防之后新到的块。
  - 若距预模拟已超过 M 个块（`--max-stale-blocks`，默认 20）则**不发**，先重建重模拟，并跳过这个触发块。
  - 每笔至少间隔 2 个块；A→B→C 轮转。
- **限速等待在布防之前（F5）**：B（2/s）、C（1 笔/5 s）的限速窗口在**布防阶段**等满（可被 kill file 打断），触发后绝不 sleep。发送路径内无任何等待（429 退避那一笔除外，已标记并从 k 统计剔除）。
- **账本记录**：每笔记录 N、feed 到达（单调钟 + UTC）、`trigger→send_start`（`trigger_to_send_ms`，其中**包含**发送前的引擎缓存读取 + kill stat 耗时，单独记在 `pre_send_check_ms`，现在应接近 0；报告 `[ ]` 内为其 p50）、发送 RTT、发送→回执可见（受 4 rps 读预算限制，分辨率约 250 ms）、落块号 L、txIndex、gasUsed、effectiveGasPrice、成本、通道返回 hash 与本地 hash 是否一致。
- `--feed-mode poll` 仅作后备：用 `eth_blockNumber` 轮询发现新块，k 系统性偏大、有 0~250 ms+RTT 的发现误差。运行时 stderr 与报告都会**醒目标注"时间基准=轮询"**，**不可**与车队 k=1 直接比较。
- 每次运行在 `--out-dir` 写 `run_meta.json`（含 feed_mode）；`report` 据此标注时间基准。`--out-dir` 内已有 `probe_ledger.jsonl` 则拒绝（不会往旧账本追加）。

---

## 4. 密钥与 Token 放置（Ohio 实盘机）

所有密钥文件必须为普通文件（非软链接）、权限 `0600`、**非空**；签名私钥文件还要求属主为当前用户、父目录 `0700`（签名器规则）。所选通道的 token/key 文件**缺失、为空或权限不是 0600，启动即拒绝**（在任何网络访问与发送之前）；未选通道的文件不检查。token 只能是不含空白的可打印 ASCII。

为避免明文出现在命令行/历史记录，用 `read -s` 写入：

```bash
mkdir -p /home/ubuntu/rh/secrets && chmod 700 /home/ubuntu/rh/secrets

# Eira API Key（用户已写入则跳过）
touch /home/ubuntu/rh/secrets/eira_send.key && chmod 600 /home/ubuntu/rh/secrets/eira_send.key
read -s -p "Eira API Key: " EIRA_KEY && echo -n "$EIRA_KEY" > /home/ubuntu/rh/secrets/eira_send.key && unset EIRA_KEY; echo

# BlockRazor Token（只存 token 本体，不含 "Bearer "；用户已写入则跳过）
touch /home/ubuntu/rh/secrets/blockrazor_send.token && chmod 600 /home/ubuntu/rh/secrets/blockrazor_send.token
read -s -p "BlockRazor Token: " BR_TOKEN && echo -n "$BR_TOKEN" > /home/ubuntu/rh/secrets/blockrazor_send.token && unset BR_TOKEN; echo
```

签名私钥：与引擎 `--key-file` **同一个文件** `/home/ubuntu/rh/secrets/live_key`（探针只用它派生钱包地址并交给受限签名器；不会打印）。

现网参数（上机前**核实**）：
- 执行器地址：`0x742a5a4734c8fd002c7d0a4a6c868873cb34718d`（取自 `engine_window_v2.sh` 的 `$V2`）
- 限额文件：`/home/ubuntu/rh/secrets/live_limits.approved.v2.toml`（若文件含 `[stages]`，必须加 `--limits-stage <与引擎相同的 stage>`）
- 池白名单：与引擎同一份，Ohio 现网为 `/home/ubuntu/rh/live_cfg/pools_whitelist.20261004b.json`（上机前核实仍是当前版本）；探针池默认取白名单中**第一个 V3 池**（逐项用 `slot0()` 探测，跳过 V2 pair 与 V4 pool id），白名单里找不到 V3 池则**拒绝启动**；也可用 `--pool <addr>` 指定（须在白名单内且 `slot0()` 可读）
- kill file：`/home/ubuntu/rh/secrets/PROBE_STOP`

---

## 5. 操作流程：停引擎 → preflight → run → report → 对账 → 恢复引擎

探针与引擎使用同一钱包，**不能同时运行**（nonce 冲突）。先按你们的运维流程停掉 live engine，然后：

### 步骤一：preflight（不签名、不发真实交易）

```bash
cd /path/to/mev-bot   # 示意：仓库根目录
WHITELIST=/home/ubuntu/rh/live_cfg/pools_whitelist.20261004b.json   # 与引擎同一份；上机前核实

python3 -m tools.live.send_path_probe preflight \
  --key-file /home/ubuntu/rh/secrets/live_key \
  --executor-address 0x742a5a4734c8fd002c7d0a4a6c868873cb34718d \
  --pool-whitelist "$WHITELIST" \
  --limits-file /home/ubuntu/rh/secrets/live_limits.approved.v2.toml \
  --kill-file /home/ubuntu/rh/secrets/PROBE_STOP \
  --paths A,B,C \
  --eira-key-file /home/ubuntu/rh/secrets/eira_send.key --eira-az az2 \
  --blockrazor-token-file /home/ubuntu/rh/secrets/blockrazor_send.token
```

核验输出：
- `Engine Check: PASS`（否则退出码 2：先停引擎）；
- `Balance` ≥ 0.002 ETH；`Pending Nonce == Latest Nonce`；
- `Simulation: OK_SKIPPED (dual-condition confirmed)`；
- `Channel checks`（**只列 `--paths` 所选通道**）：A/B 为 10 次 `eth_chainId` 的 p50/p90；C 为**一次**鉴权检查——向 BlockRazor 发送一个**不可解码的载荷** `0xdeadbeef` 的 `eth_sendRawTransaction`，仅用于验证 token：HTTP 200 = 鉴权通过，401 = 失败（返回的 hash 一律忽略，该载荷无法解码、不会上链；BlockRazor 对其也返回 200，故这**只证明鉴权，不证明可达发送质量**）。

### 步骤二：run（真实发送）

建议先小样本：`A,B` 各 10 笔；C 因 1 笔/5 s 限速，**单独**跑 5 笔。总花费上限远小于默认：

```bash
RUN_DIR=/home/ubuntu/rh/probe_runs/ab_$(date +%Y%m%d_%H%M%S)   # 示意

python3 -m tools.live.send_path_probe run \
  --i-understand-this-sends-real-transactions \
  --key-file /home/ubuntu/rh/secrets/live_key \
  --executor-address 0x742a5a4734c8fd002c7d0a4a6c868873cb34718d \
  --pool-whitelist "$WHITELIST" \
  --limits-file /home/ubuntu/rh/secrets/live_limits.approved.v2.toml \
  --kill-file /home/ubuntu/rh/secrets/PROBE_STOP \
  --paths A,B --per-path 10 \
  --max-total-spend-wei 100000000000000 \
  --feed-mode feed \
  --eira-key-file /home/ubuntu/rh/secrets/eira_send.key --eira-az az2 \
  --out-dir "$RUN_DIR"

# C 单独（1 笔/5 s 限速；限速等待发生在布防阶段，不污染 trigger→send）
RUN_DIR_C=/home/ubuntu/rh/probe_runs/c_$(date +%Y%m%d_%H%M%S)
python3 -m tools.live.send_path_probe run \
  --i-understand-this-sends-real-transactions \
  --key-file /home/ubuntu/rh/secrets/live_key \
  --executor-address 0x742a5a4734c8fd002c7d0a4a6c868873cb34718d \
  --pool-whitelist "$WHITELIST" \
  --limits-file /home/ubuntu/rh/secrets/live_limits.approved.v2.toml \
  --kill-file /home/ubuntu/rh/secrets/PROBE_STOP \
  --paths C --per-path 5 \
  --max-total-spend-wei 100000000000000 \
  --blockrazor-token-file /home/ubuntu/rh/secrets/blockrazor_send.token \
  --out-dir "$RUN_DIR_C"
```

紧急终止：另开终端 `touch /home/ubuntu/rh/secrets/PROBE_STOP`，探针会在下一个检查点（含发送前最后一刻）停止；已发出的在途交易仍可能落块。**重新跑之前先移走或删除该文件（由你手工决定）。**

### 步骤三：report

```bash
python3 -m tools.live.send_path_probe report "$RUN_DIR" --eth-usd 2500   # 2500 为示意价格
```

报告含：每通道 k 分布（k=0/1/2/3/≥4）与 k=1 比例、txIndex 的 min/p50/p90/max 与直方图、`trigger→send`（含其中引擎+kill 检查耗时 p50）、发送 RTT p50/p90、发送→回执可见 p50/p90、失败原因计数、总花费（含非跳过回执那一笔）。时间基准来自 `run_meta.json`。

**报告表头示例（示意，非实测）**：

```markdown
| Path | Sent | Valid (k) | k=1 Ratio | k=0 | k=1 | k=2 | k=3 | k>=4 | Trig->Send p50/p90 (ms) [of which engine+kill checks p50] | RTT p50/p90 (ms) | Send->Receipt p50/p90 (ms) | txIdx (min/p50/p90/max) |
| **A** | 10 | 10 | 10.0% | 0 | 1 | 8 | 1 | 0 | 40/55 [35] | 12/20 | 480/760 | 8/14/20/22 |
```

### 步骤四：对账与恢复引擎（F15）

探针**无论正常结束还是被停**，在重新启动 live engine 之前**必须**先确认没有在途交易：已发出的探针交易在停机后仍可能在其 deadline（feed 时刻 +60 s）/ maxBlockNumber（+60 块）内落块。

1. 等待至少 60 秒（超过 deadline 视界）。
2. 核对 `pending nonce == latest nonce`：最简单的办法是**再跑一次 preflight**（命令同步骤一）——它会读取并打印 `Pending Nonce` / `Latest Nonce`，不一致则退出码 2 并提示"In-flight transactions detected"。（也可用 `eth_getTransactionCount` 的 `pending`/`latest` 自行核对；不要在命令行内联读取私钥。）
3. 两者相等后再启动 live engine；不相等就继续等待，**不要**启动引擎。
4. 如曾 `touch PROBE_STOP`，按你们的运维流程处理该文件后再续跑探针。
5. 用账本 `probe_ledger.jsonl` 与链上回执逐笔对账：每个 `tx_hash` 都应有 `status=1` + `ArbSkipped`；`cost_wei` 之和应等于 `report` 的总花费。

---

## 6. 预期花费（示意，非实测）

单笔 gasUsed 约 4.6–6 万；Robinhood 链 effectiveGasPrice 以 ~0.03 gwei 量级估算时单笔约 1.5e12 wei。示意：A、B 各 10 笔 + C 5 笔 ≈ 25 笔 ≈ 4e13 wei。`--max-total-spend-wei 1e14` 是远高于预期的熔断线（默认 3e14，绝对上限 1e15）。余额要求 ≥ 0.002 ETH。

## 7. 已知限制 / 注意事项

- 只检查 `tools.live.engine` 进程；`live_runner` 或其它使用同一钱包的进程需由操作人员自行确认已停止。
- 探针池 = 白名单中第一个 V3 池（或 `--pool`）；白名单里没有 V3 池则探针**拒绝启动**（安全失败）。
- 单笔读 RPC 预算使"发送→回执可见"的分辨率约 250 ms；k 以回执的块号为准，不受影响。
- BlockRazor 的 200/hash 不代表被接受；以回执为准，无回执即停（顺序 nonce 规则不变）。
