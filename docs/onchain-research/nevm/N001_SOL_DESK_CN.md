# N001-SOL: Solana 桌面核验报告（实测公共端点、DEX清单、排序机制与检测可行性）

> 调研日期：2026-10-10（UTC 2026-10-09）  
> 执行工作区：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-nevm-n001-sol`  
> 分支：`nevm/n001-sol`  
> 数据存储目录：`/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/sol`  
> 原则：事实为本，恪守第一性原理；所有官方声明追溯到真实来源；未经验证项如实标注 UNKNOWN，严禁过度工程化与捏造数据。

---

## 一、官方与公共端点实测记录（Public RPC Endpoints）

本项严格遵守零付费、不注册密钥原则，测试了官方文档及公开维护的 Solana 主网公共端点。所有原始请求与响应均已保存为 gzip 格式，并生成校验清单 `probes/manifest.json`。

### 1.1 端点实测汇总表

| 端点 URL | 归属 / 文档来源 | 测试方法 | HTTP 状态 | 实时延迟 | UTC 时间戳 | 响应体积 | 原始 SHA256 / 证据路径 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `https://api.mainnet-beta.solana.com` | Solana Labs / Foundation 官方主网公共集群 | `getHealth` | 200 | 814.02 ms | 2026-10-09T16:23:51Z | 39 B | `a94b1df49cd1f0179f5e1110f80d13b97bb84f3ae1310ff67829d68db89df390`<br>`probes/official_getHealth.json.gz` |
| `https://solana-rpc.publicnode.com` | Allnodes / PublicNode 免费公共节点 | `getHealth` | 200 | 814.15 ms | 2026-10-09T16:23:52Z | 39 B | `a94b1df49cd1f0179f5e1110f80d13b97bb84f3ae1310ff67829d68db89df390`<br>`probes/publicnode_getHealth.json.gz` |
| `https://rpc.ankr.com/solana` | Ankr 公共入口（需 API Key） | `getHealth` | 403 Forbidden | 1297.20 ms | 2026-10-09T16:23:53Z | 103 B | `23dbe12a569c545229f312fca5070ffb6eb271f70e93cd38392197456e777b76`<br>`probes/ankr_getHealth.json.gz` |
| `https://api.mainnet-beta.solana.com` | 官方端点最新区块探测 | `getBlock` (Slot 454924265, v1) | 200 | 2094.65 ms | 2026-10-09T16:23:59Z | 3,959,496 B (~3.96 MB) | `16192dee726d6f6e7ad3e612cffe6b054517d0c1d0d52144017426ed86c1645b`<br>`probes/official_getBlock_recent_slot_454924265.json.gz` |
| `https://api.mainnet-beta.solana.com` | 官方端点 v0 兼容性错误验证 | `getBlock` (Slot 454924265, v0) | 200 (RPC Err -32015) | 1111.92 ms | 2026-10-09T16:24:02Z | 239 B | `54bd6392bccf8e0984e11b59d2ec7749e865a13797af136fd42aa421e47359d8`<br>`probes/official_getBlock_recent_v0_slot_454924265.json.gz` |
| `https://api.mainnet-beta.solana.com` | 官方端点历史 24h 区块探测 | `getBlock` (Slot 454592265, v1) | 200 | 2231.04 ms | 2026-10-09T16:24:07Z | 5,624,587 B (~5.62 MB) | `bc9574be155ed1ed36606f831847c0369e336716646306117db01e49bdb22a96`<br>`probes/official_getBlock_24h_slot_454592265.json.gz` |

### 1.2 官方限额文档与实测响应头限额分析

1. **官方文档写明限额（Documented Limits）**：
   - 来源：Solana 官方开发者文档 `clusters.md`（已保存至 `sources/solana_official_clusters.md`，SHA256: `62b44f45c4c248908b106206e677c7bc78da90a1169ad2b092262e6c91be2bee`）。
   - 每 IP 每 10 秒最大请求数：100 次（即总并发 10 rps）。
   - 单一 RPC 方法每 IP 每 10 秒最大请求数：40 次（即单接口 4 rps）。
   - 每 IP 最大并发连接数：40。
   - 每 30 秒最大传输数据量：100 MB。
2. **实测响应头动态限额与不确定性分析（Live HTTP Headers）**：
   - 在探测 `getBlock` 时，官方节点 `tyo279` 返回响应头：
     ```http
     x-ratelimit-tier: free
     x-ratelimit-method-limit: 6
     x-ratelimit-method-remaining: 4
     x-ratelimit-rps-limit: 250
     x-ratelimit-conn-limit: 40
     ```
   - **关键风险与保守修正**：服务端针对 `getBlock` 下发了 `x-ratelimit-method-limit: 6`，但**响应头并未给出该限制的时间窗口周期**（UNKNOWN）。若按保守假设为 10 秒窗口（即 6 次 / 10 秒），则理论最大速率为 0.6 rps，按半额安全控制原则应为 0.3 rps。因此，原先声称的 0.5 rps（2.0s 间隔）存在边缘触发 429 风险，不能保证绝对安全。
   - **安全限速准则**：为确保采集任务长期稳定，设定保守请求间隔为 **≥ 4.0 秒（≤ 0.25 rps）**，并在遇到 429 时严格执行指数退避（初始 4s，最大 60s），严禁任何代理或 IP 逃逸。

### 1.3 历史深度（History Depth）

- 官方端点调用 `getFirstAvailableBlock` 直接返回 `0`。
- 实测 slot 454592265（对应 `blockTime: 1791475281`，距离测试时间约 24.4 小时前），成功完整拉取该 slot 的 5.62 MB 全量交易与 balance 数据。
- **结论**：官方公共端点完全满足 N-002 要求的 ≥24 小时历史回溯与抽样需求。

### 1.4 版本兼容性实测错误与 N-004 一级裁决（Version Compatibility & N-004 Directive）

- **INBOX 示例值与历史偏离**：INBOX N-002 初版提及参数 `maxSupportedTransactionVersion: 0`。
- **真实链上错误证据**：当在实测中对包含 v1 交易的区块（如 slot 454924265）传入 0 时，服务端返回 HTTP 200 但包含 JSON-RPC 错误码 `-32015`：
  ```json
  {
    "jsonrpc": "2.0",
    "error": {
      "code": -32015,
      "message": "Transaction version (1) is not supported by the requesting client. Please try the request again with the following configuration parameter: \"maxSupportedTransactionVersion\": 1"
    },
    "id": 1
  }
  ```
  - 凭据文件：`probes/official_getBlock_recent_v0_slot_454924265.json.gz`（SHA256: `54bd6392bccf8e0984e11b59d2ec7749e865a13797af136fd42aa421e47359d8`）。
  - **重要定位**：前期 v0 探测仅作为客户端兼容性诊断凭据（Diagnostic Probes），**绝不混入**后续统计抽样数据集。
- **N-004 一级裁决（正式替代旧示例 0）**：
  1. `maxSupportedTransactionVersion` 是客户端声明“本客户端能解析的最高版本”，而非抽样过滤条件。原 INBOX 传 `:0` 属一级初版示例值写错，以 N-004 裁决为准。
  2. **唯一权威数据集**：一律使用 RPC 接受的最高版本（当前为 1）请求，作为全量分析的唯一数据集。**严禁另做严格 v0 数据集**（因为含 v1 交易的块用 v0 请求会整块失败报错，人为剔除这些块会造成灾难性的抽样系统偏差）。
  3. **单笔交易版本分类**：每笔交易解析出真实的 `version` 字段（明确区分 `legacy`、`0`、`1`、`UNKNOWN`），严禁将所有交易假定为 1。
  4. 冻结的 600 slot 抽样计划保持不变，已用 v0 失败的 slot 一律用 v1 重取，归入同一随机抽样集，抽样率按实际成功的 slot 数量计算。
- **离线版本丰富机制（N-004 Helper）**：
  已部署离线只读工具 `tools/onchain_research/nevm_sol_versions.py`，从已保存的 raw gzip 块中逐笔提取真实版本与会计字段，去重 signature，输出至专属子目录 `enriched_v1/`，严格遵循存储上限并生成真实的直方图分布报告。

---

## 二、主流 DEX 程序 ID 与来源核验（DEX Program ID Verification）

本项逐一核实官方来源与仓库代码。先前报告过度声明“均通过 RPC 校验为 executable”，特此纠正：前期探测阶段仅针对区块 RPC 吞吐与历史深度进行了探针测试，未逐一执行 `getAccountInfo`。以下 ID 来源均核实自官方文档与代码仓库：

| 协议 / 场所 | 程序类型 / 名称 | 程序 ID (Program ID) | 链上状态 | 官方文档 / 代码来源 |
| :--- | :--- | :--- | :--- | :--- |
| **Raydium** | AMM v4 (Classic) | `675kPX9MHTjS2zt1qfr1NYHuzeLXfQM9H24wFSUt1Mp8` | 官方代码收录（本批未单独探针） | [Raydium Docs](https://docs.raydium.io/) |
| **Raydium** | CPMM (Constant Product) | `CPMMoo8L3F4NbTegBCKVNunggL7H1ZpdTHKxQB5qKP1C` | 官方代码收录（本批未单独探针） | [Raydium Docs](https://docs.raydium.io/) |
| **Raydium** | CLMM (Concentrated Liquidity) | `CAMMCzo5YL8w4VFF8KVHrK22GGUsp5VTaW7grrKgrWqK` | 官方代码收录（本批未单独探针） | [Raydium CLMM Repo](https://github.com/raydium-io/raydium-clmm) |
| **Orca** | Whirlpool (Concentrated) | `whirLbMiicVdio4qvUfM5KAg6Ct8VwpYzGff3uctyCc` | 官方代码收录（本批未单独探针） | [Orca Whirlpools](https://github.com/orca-so/whirlpools) |
| **Meteora** | DLMM (Dynamic Liquidity) | `LBUZKhRxPF3XUpBCjp4YzTKgLccjZhTSDM9YuVaPwxo` | 官方代码收录（本批未单独探针） | [Meteora Docs](https://docs.meteora.ag/) |
| **Meteora** | Dynamic AMM (DAMM) | `Eo7WjKq67rjJQSZxS6z3YkapzY3eMj6Xy8X5EQVn5UaB` | 官方仓库收录（本批未单独探针） | [Meteora DAMM SDK](https://github.com/MeteoraAg/dynamic-amm-sdk) / [Meteora Docs](https://docs.meteora.ag/dynamic-pools/dynamic-pool-overview) |
| **Phoenix** | Limit Order Book DEX | `PhoeNiXZ8ByJGLkxNfZRnkUfjvmuYqLR89jjFHGqdXY` | 官方仓库收录（字符串完整未截断，本批未单独探针） | [Ellipsis Labs / Phoenix-v1](https://github.com/Ellipsis-Labs/phoenix-v1) |
| **Pump.fun** | Bonding Curve Program | `6EF8rrecthR5Dkzon8Nwu78hRvfCKubJ14M5uBEwF6P` | 官方资料收录（本批未单独探针） | [Solscan Pump.fun](https://solscan.io/account/6EF8rrecthR5Dkzon8Nwu78hRvfCKubJ14M5uBEwF6P) |
| **PumpSwap** | AMM Official Program | `pAMMBay6oceH9fJKBRHGP5D4bD4sWpmSwMn52FMfXEA` | 官方公开文档收录（本批未单独探针） | [Pump-fun Official Docs](https://github.com/pump-fun/pump-public-docs/blob/main/docs/PUMP_SWAP_README.md) |
| **Jupiter** | v6 Aggregator (路由聚合) | `JUP6LkbZbjS1jKKwapdHNy74zcZ3tLUZoi5QNyVTaV4` | 官方文档收录（本批未单独探针） | [Jupiter Station](https://station.jup.ag/) |

> **关键澄清**：原初稿将 `6EF8rrecthR5Dkzon8Nwu78hRvfCKubJ14M5uBEwF6P` 误写为 PumpSwap，实为 Pump.fun 核心 Bonding Curve 程序；PumpSwap AMM 的官方 ID 为 `pAMMBay6oceH9fJKBRHGP5D4bD4sWpmSwMn52FMfXEA`。

### 2.1 Jito 小费接收账户（Jito Tip Accounts）

来源于 Jito 官方 GitBook 文档（`sources/jito_onchain_addresses.md`）：
1. `96gYZGLnJYVFmbjzopPSU6QiEV5fGqZNyN9nmNhvrZU5`
2. `HFqU5x63VTqvQss8hp11i4wVV8bD44PvwucfZ2bU7gRe`
3. `Cw8CFyM9FkoMi7K7Crf6HNQqf4uEMzpKw6QNghXLvLkY`
4. `ADaUMid9yfUytqMBgopwjb2DTLSokTSzL1zt6iGPaS49`
5. `DfXygSm4jCyNCybVYYK6DwvWqjKee8pbDmJGcLWNDXjh`
6. `ADuUkR4vqLUMWXxW9gh6D6L8pMSawimctcNZ5pGwDcEt`
7. `DttWaMuVvTiduZRnguLF7jNxTgiMBZ1hyAumKUiL2KRL`
8. `3AVi9Tg9Uo68tJfuvoKvqKNWKkC5wPdSSdeBnizKZ6jT`

---

## 三、排序机制及官方来源（Ordering Mechanics）

1. **流水线区块构建与 Gulf Stream 转发**：
   - 官方文档：[Solana Continuous Block Production](https://docs.solanalabs.com/consensus/leader-rotation)
   - Solana 不维护全局公共内存池（No Mempool），客户端与 RPC 节点通过 **Gulf Stream** 协议预先根据 Leader Schedule 将交易推送到即将当选的验证者节点。
2. **本地优先费用市场（Local Fee Market）**：
   - 官方规范：[Solana Priority Fees](https://solana.com/developers/guides/advanced/how-to-use-priority-fees)
   - 交易通过原生 `ComputeBudget111111111111111111111111111111` 指令设置优先费。
3. **Jito 链下拍卖与原子 Bundle**：
   - 官方文档：[Jito MEV Documentation](https://jito-foundation.gitbook.io/mev)
   - 采用 Jito-Solana 客户端的验证者暴露 slot 开头给 Jito Block Engine，支持 1-5 笔交易的 Bundle，最后一笔转账小费至上述 8 个小费账户。

---

## 四、会计核算原则与归因陷阱（Accounting Principles & Attribution Caveats）

根据只读审查 `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-nevm-n002-accounting/docs/onchain-research/nevm/N001_SOL_ACCOUNTING_AUDIT_CN.md`，执行器在机械提取与分析中必须严格遵守以下财务准则：

1. **严禁重复扣除手续费与小费（Do Not Subtract Twice）**：
   - 在 Solana 区块数据中，Fee Payer 的账户余额变动 `postBalances[0] - preBalances[0]` **已经原生内嵌扣除了 `meta.fee` 与其支付的 Jito tip**。
   - 严禁在计算净收益时再次从该差额中减去 `meta.fee` 或 `jito_tip`！
   - `meta.fee` 和 `jito_tip` 仅作为成本构成项进行独立登记与核对，不得重复抵减。
2. **SPL 代币差额必须采用整数 Base Units（No Floating uiAmount）**：
   - 浮点数 `uiAmount` 存在精度丢失风险。提取器必须使用原生整数字符串 `uiTokenAmount.amount` 与 `decimals` 进行聚合运算。
   - 聚合键必须严格绑定 `(owner, mint)`。
3. **套利认定的重要 Caveats（边界限制）**：
   - **负代币腿交易**：若发起者的代币账户出现净减少（如卖出 1,170,092 代币换取 SOL），属于代币资产消耗/单向抛售，**严禁认定为严格原子套利（Strict Atomic Arbitrage）**。
   - **空代币变化与完整性**：仅凭 Fee Payer 在 tokenBalances 中差额为 0，不能在没有核实全部涉及账户所有权、ATA 创建/关闭及租金转移（Rent Transfers）、以及内层 DEX 指令执行闭环的情况下，盲目断言为纯 SOL 循环套利。
   - **新代币买入**：出现单向买入新代币且 SOL 减少的交易，属于代币购置行为，不能算作套利验收证据。

---

## 五、N-002 采集配方与精确 24h 窗口锁定（Corrective Recipe）

1. **精确 24h 窗口锁定**：
   - 不采用粗略固定的 slot 速度估算，而是通过二分搜索（Binary Search）结合真实的 `getBlock` 的 `blockTime`，在处理 skipped-slot 异常后，精准定位目标 24 小时起点 slot。
   - 冻结采样计划（Sampling Plan）：将起点、终点、随机种子及抽取的 slot 列表持久化为 `sampling_plan.json`，确保断点续跑时严密重现。
2. **采集速率与预算控制**：
   - 保守请求间隔：**≥ 4.0 秒（≤ 0.25 rps）**。
   - 时间预算：总采集耗时严格限制在 ≤ 4h（截止时间 2026-10-09 20:29:31Z）。
   - 存储预算：原始 chain 数据 ≤ 2GB，extracted 行数据 ≤ 20GB，且定期输出 Partial Checkpoint。
3. **后台独立运行保障**：
   - 运行在独立专属的 tmux session `nevm-sol-collector` 中，避免父进程退出导致采集中断。

---

## 六、N-004 交易版本分布统计与阶段性纠正交付（N-004 Version Histogram & Corrected Partial Progress）

依据 N-004 修正指令，针对初版交付中未过滤未入计划 candidate 文件（混入 26 个旧 smoke slot）的缺陷进行了严格纠正：

> [!IMPORTANT]
> **历史统计作废说明**：初版交付所输出的 117 slot / 152,878 笔交易统计（位于 `enriched_v1`）因未过滤非计划候选文件已**彻底作废（SUPERSEDED）**。该目录原样保留仅作为只读证据。纠正后工具 `tools/onchain_research/nevm_sol_versions.py` 强制要求校验 `sampling_plan.json` 固化计划，仅包含计划内且实际 `blockTime` 符合边界的已闭合原始区块。

- **阶段状态**：`PARTIAL (Collection in progress)`（PID 1981 在独立 tmux 会话中持续按 ≥4.0s 间隔稳定拉取，不抢占、不重启、不发起任何额外 RPC）。
- **当前抽样覆盖**：已完整解析 169 / 600 个有效计划内 slot（覆盖率 28.17%），自动剔除 26 个未入计划的历史原始文件。
- **去重交易总数**：218,482 笔（写入记录数：218,482 笔，严格零漂移）。
- **候选多 DEX 交互数**：17,442 笔。
- **时间戳 (UTC)**：`2026-10-09T16:59:25Z`。

### 6.1 阶段性纠正版本分布直方图（Corrected Partial Histogram）

| 交易版本分类 | 笔数 | 占比 (%) | 说明 |
| :--- | :--- | :--- | :--- |
| `legacy` | 135,713 | 62.1163% | 经典 Solana 交易格式（显式 legacy 标识） |
| `0` (v0) | 39,306 | 17.9905% | Version 0 交易（支持 Address Lookup Tables） |
| `1` (v1) | 43,463 | 19.8932% | Version 1 交易（支持高级特性及交易配置） |
| `UNKNOWN` | 0 | 0.0% | 缺失/None/bool/无效版本（诚实呈现，不强转 legacy） |
| **总计** | **218,482** | **100.0%** | **唯一权威数据集**（maxSupportedTransactionVersion=1） |

> **关键证据验证**：离线重构证实，真实主网区块中 v1 交易占比约 19.89%。若仅请求 `:0`，包含此近 20% 交易的区块将被服务端彻底整块拒绝（报错 -32015），从而产生严重的样本抽样偏差。N-004 确立的“最高版本 1 唯一数据集 + 记录单笔交易 version 字段”裁决完全符合链上客观事实。数据处理遵循严格的预算熔断与零漂移约束，保留原有 `enriched_v1` 作为证据，纠正后产物独立保存在 `enriched_v1_corrected_20261009_165914` 目录中。

