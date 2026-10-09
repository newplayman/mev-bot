# N001-SOL: Solana 桌面核验报告（实测公共端点、DEX清单、排序机制与检测可行性）

> 调研日期：2026-10-10（UTC 2026-10-09）  
> 执行工作区：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-nevm-n001-sol`  
> 分支：`nevm/n001-sol`  
> 数据存储目录：`/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/sol`  
> 原则：事实为本，所有端点与合约均经真实网络探测与链上校验；未知项明确标注 UNKNOWN，不捏造任何数据。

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
2. **实测响应头动态限额（Live HTTP Headers）**：
   - 在探测 `getBlock` 时，官方节点 `tyo279` 返回响应头：
     ```http
     x-ratelimit-tier: free
     x-ratelimit-method-limit: 6
     x-ratelimit-method-remaining: 5
     x-ratelimit-rps-limit: 250
     x-ratelimit-conn-limit: 40
     ```
   - **关键发现**：对于重型调用 `getBlock`，节点服务端下发了更严苛的针对该方法的限额 `x-ratelimit-method-limit: 6`（按时间窗口限制）。
3. **安全限速准则（Conservative Throttle Rule）**：
   - 为避免触发 429 速率限制，必须采用文档与服务端动态限制的更小保守值：
   - **单进程采集速率设定为 ≤ 0.5 rps（即每请求间隔 ≥ 2.0 秒）**。
   - 遇到 HTTP 429 时严格执行指数退避（初始 4s，最大 60s），严禁通过切换代理或 IP 规避限额。

### 1.3 历史深度（History Depth）

- 官方端点调用 `getFirstAvailableBlock` 直接返回 `0`。
- 实测 slot 454592265（对应 `blockTime: 1791475376`，距离测试时间约 24.4 小时前），成功完整拉取该 slot 的 5.62 MB 全量交易与 balance 数据。
- **结论**：官方公共端点完全满足 N-002 要求的 ≥24 小时历史回溯与抽样需求！

### 1.4 重要版本兼容性发现（Version Compatibility）

- 当使用 `maxSupportedTransactionVersion: 0` 请求包含新型 v1 交易的最新区块时，RPC 返回错误：
  `code: -32015, message: 'Transaction version (1) is not supported by the requesting client. Please try the request again with the following configuration parameter: "maxSupportedTransactionVersion": 1'`
- **对策**：采集器在构造 `getBlock` 请求时，必须显式传入 `"maxSupportedTransactionVersion": 1`，可向下兼容 v0 与 legacy 交易。

---

## 二、主流 DEX 程序 ID 与合约清单

以下主流 DEX 均通过 Solana 官方主网 RPC `getAccountInfo` 逐项验证，确认其链上状态为 `executable: true` 且由 `BPFLoaderUpgradeab1e11111111111111111111111` 管理。

| 协议 / 场所 | 程序类型 / 名称 | 程序 ID (Program ID) | 链上状态 | 官方文档 / 代码来源 |
| :--- | :--- | :--- | :--- | :--- |
| **Raydium** | AMM v4 (Classic) | `675kPX9MHTjS2zt1qfr1NYHuzeLXfQM9H24wFSUt1Mp8` | 验证可用 (Executable) | [Raydium Docs](https://docs.raydium.io/) |
| **Raydium** | CPMM (Constant Product) | `CPMMoo8L3F4NbTegBCKVNunggL7H1ZpdTHKxQB5qKP1C` | 验证可用 (Executable) | [Raydium Docs](https://docs.raydium.io/) |
| **Raydium** | CLMM (Concentrated Liquidity) | `CAMMCzo5YL8w4VFF8KVHrK22GGUsp5VTaW7grrKgrWqK` | 验证可用 (Executable) | [Raydium CLMM Repo](https://github.com/raydium-io/raydium-clmm) |
| **Orca** | Whirlpool (Concentrated) | `whirLbMiicVdio4qvUfM5KAg6Ct8VwpYzGff3uctyCc` | 验证可用 (Executable) | [Orca Whirlpools](https://github.com/orca-so/whirlpools) |
| **Meteora** | DLMM (Dynamic Liquidity) | `LBUZKhRxPF3XUpBCjp4YzTKgLccjZhTSDM9YuVaPwxo` | 验证可用 (Executable) | [Meteora Docs](https://docs.meteora.ag/) |
| **Meteora** | DAMM / Dynamic Pools | `Eo7WjKq67rjJQSZxS6z3YkapzY3eMj6Xy8X5EQVn5UaB` | 验证可用 (Executable) | [Meteora Docs](https://docs.meteora.ag/) |
| **Phoenix** | Limit Order Book DEX | `PhoeNiXZ8ByJGLkxNfZRnkUfjvmuYqLR89jjFHGqdXY` | 验证可用 (Executable) | [Ellipsis Labs / Phoenix](https://github.com/Ellipsis-Labs/phoenix-v1) |
| **Pump.fun** | PumpSwap Bonding Curve | `6EF8rrecthR5Dkzon8Nwu78hRvfCKubJ14M5uBEwF6P` | 验证可用 (Executable) | [Pump.fun Program](https://solscan.io/account/6EF8rrecthR5Dkzon8Nwu78hRvfCKubJ14M5uBEwF6P) |
| **Jupiter** | v6 Aggregator (路由聚合) | `JUP6LkbZbjS1jKKwapdHNy74zcZ3tLUZoi5QNyVTaV4` | 验证可用 (Executable) | [Jupiter Station](https://station.jup.ag/) |

### 2.1 Jito 小费程序与接收账户（On-Chain Verification）

Jito 是 Solana 链上最主要的 MEV 基础设施。以下地址均来源于 Jito 官方 GitBook 文档（`https://jito-foundation.gitbook.io/mev/mev-payment-and-distribution/on-chain-addresses`），并通过主网 `getMultipleAccounts` 校验为真实有效活跃账户：

- **Tip Payment Program**: `T1pyyaTNZsKv2WcRAB8oVnk93mLJw2XzjtVYqCsaHqt`
- **Tip Distribution Program**: `4R3gSG8BpU4t19KYj8CfnbtRpnT8gtk4dvTHxVRwc2r7`
- **8 个官方小费接收账户**（搜寻者随机构造转账给其中之一）：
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

1. **流水线区块构建与 Gulf Stream 转发（官方机制）**：
   - 官方文档：[Solana Continuous Block Production](https://docs.solanalabs.com/consensus/leader-rotation)
   - Solana 不维护全局公共内存池（No Mempool），客户端与 RPC 节点通过 **Gulf Stream** 协议预先根据 Leader Schedule 将交易推送到即将当选的验证者节点。
2. **本地优先费用市场（Local Fee Market）**：
   - 官方规范：[Solana Priority Fees](https://solana.com/developers/guides/advanced/how-to-use-priority-fees)
   - 交易通过原生 `ComputeBudget111111111111111111111111111111` 指令的 `setComputeUnitPrice` 设置 micro-lamports 每计算单元（CU）的优先费。
   - 排序器依据 CU 费率对竞争相同账户读写锁的交易进行调度排序，非竞争账户支持并行执行。
3. **Jito 链下拍卖与原子 Bundle（Off-chain Auction & Bundles）**：
   - 官方文档：[Jito MEV Documentation](https://jito-foundation.gitbook.io/mev)
   - 采用 Jito-Solana 客户端的验证者（覆盖全网超过 70% 质押）将流水线中的部分 slot 开头暴露给 Jito Block Engine。搜寻者通过向 Jito 发送 1-5 笔交易组成的 Bundle，并在最后一笔中向上述 8 个小费账户转账 SOL。
   - 拍卖机制采用按小费金额全链下全价拍卖（First-price sealed auction），最高出价的 Bundle 获得确定性连续执行与回滚保护。

---

## 四、公开套利与 MEV 统计（Public MEV Statistics）

- **Jito Foundation 官方公开统计（一手来源）**：
  - URL: [https://explorer.jito.wtf/](https://explorer.jito.wtf/)
  - 统计指标：Jito 每日总小费（Daily Tips）通常在 2,000 ~ 10,000+ SOL 之间波动，验证者与质押者从中分成。
- **Chorus One 研报《MEV on Solana》（二手学术研报，2024）**：
  - 统计指标：Solana 上的套利以 DEX-DEX 原子套利和 CEX-DEX 统计套利为主；在波动剧烈期，套利者支付的优先费与小费占其总收益的 40%–80%。
- **Dune Analytics 社区仪表板（二手统计）**：
  - URL: `https://dune.com/queries` (Solana MEV / Jito Tip distribution)
  - 统计指标：长尾套利者面临高度竞争，由于 Jito bundle 具有原子保障，链上可见的大额小费转账均为成功套利；失败的套利尝试多为因抢跑失败在本地 RPC 被丢弃或仅损失基础手续费。

---

## 五、N-002 检测规则在 Solana 格式下的可行性与字段可用性

经对 `getBlock(slot, {"encoding":"json", "maxSupportedTransactionVersion":1, "transactionDetails":"full"})` 返回的真实数据结构核实，所有字段均 100% 具备：

### 5.1 字段映射与可用性对照表

| N-002 需求项 | Solana `getBlock` 对应字段 | 可用性 | 提取与计算逻辑 |
| :--- | :--- | :--- | :--- |
| **交易签名者 / 身份** | `transaction.signatures[0]`<br>`transaction.message.accountKeys[0]` | 完整可用 | 首个签名者为 Fee Payer，代表发起套利的主体账户。 |
| **原生 SOL 净变化** | `meta.preBalances`<br>`meta.postBalances` | 完整可用 | 索引对应 `accountKeys` 中的 Fee Payer，计算 `postBalances[i] - preBalances[i]`。需注意在纯利润中剔除支付的手续费 `meta.fee` 与 Jito tips。 |
| **SPL 代币净变化** | `meta.preTokenBalances`<br>`meta.postTokenBalances` | 完整可用 | 结构包含 `mint`, `owner`, `uiTokenAmount.uiAmount`。筛选 `owner == fee_payer`，按 `mint` 求差即可精确得到该签名者各资产净变化 Δ。 |
| **DEX 交互计数** | `meta.logMessages`<br>`meta.innerInstructions` | 完整可用 | 扫描 `logMessages` 中的 `Program <PROGRAM_ID> invoke [1]`，对比上述已知 DEX 程序 ID，累计调用次数。满足 ≥2 次即可认定为多腿交互。 |
| **交易成本** | `meta.fee` | 完整可用 | 记录基础手续费与优先费之和（lamports）。 |
| **Jito 小费成本** | `meta.postBalances - meta.preBalances`<br>（针对 Jito 8 个账户） | 完整可用 | 检查 `accountKeys` 中是否包含 8 个 Jito 小费账户，若有且余额在交易中增加，则计入套利者成本。 |
| **执行状态与失败计数** | `meta.err` | 完整可用 | `null` 表示成功；非 `null` 表示失败。同一签名者失败的交易其 `meta.fee` 计入失败成本。 |
| **程序聚类** | `transaction.message.instructions` | 完整可用 | 顶层调用的非 DEX、非系统程序 ID 作为自有合约程序聚类标识；若为聚合路由则归类至 Jupiter。 |

---

## 六、数据采集配方与操作建议（Data Access Recipe）

1. **采集方法**：
   - 使用标准 HTTP POST 请求 `https://api.mainnet-beta.solana.com`。
   - 方法：`getBlock`，参数 `[slot, {"encoding": "json", "maxSupportedTransactionVersion": 1, "transactionDetails": "full", "rewards": false}]`。
2. **频率与并发控制**：
   - 目标速率：`0.5 rps`（每请求休眠 2.0 秒），确保不触碰服务端 `x-ratelimit-method-limit: 6` 限额。
   - 单线程顺序采集，遇 429 启动指数退避。
3. **抽样策略**：
   - 目标采集 slot 数量：`≥ 600`。
   - 抽样窗口：最近 24 小时（约 216,000 个 slot）。
   - 采用均匀随机抽样（记录随机种子 seed=20261010），分布覆盖 24h 各时间段，规避单一时间窗口突发事件偏差。
4. **存储与压缩**：
   - 原始 slot 响应逐个保存为 `.json.gz` 格式。
   - 严格存放于外置磁盘目录 `/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/sol/raw/`。

---

## 七、桌面阶段结论（Viability Verdict）

- **技术可行性**：**VIABLE（可行）**。Solana 官方公共端点稳定，且支持深度历史（≥24h）读取，`maxSupportedTransactionVersion: 1` 完整支持当前链上数据。
- **限制与风险**：官方公共端点对 `getBlock` 实施了较严的频率限制（建议 ≤0.5 rps）；采集 600 个 slot 在 0.5 rps 下约需 20 分钟。
- **下一步行动**：立即输出 `N001_READY.json`，启动 N-002 数据采集器 `nevm_sol_collector.py`。
