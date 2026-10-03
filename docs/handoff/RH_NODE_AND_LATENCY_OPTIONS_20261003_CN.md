# Robinhood Chain：自建节点 vs 替代方案的延迟/成本调研（2026-10-03，只读调研）

范围：只做公开资料调研与只读分析；未 SSH、未读 secrets、未发 RPC/交易。仅为取证做了公开 HTTP GET（快照索引 JSON、AWS 公共价目表、Nitro 开源源码、Docker Hub 标签、各厂商文档）。
标注约定：**〔官方〕**=Robinhood/Offchain Labs/AWS 一手资料；**〔厂商〕**=厂商自测或营销数字（有利益相关，需自己复测）；**〔推算〕**=我基于已引用数据做的算术/推理；**〔未找到公开资料〕**=查不到，不猜。

---

## 0. 结论先行（给主脑）

1. **官方支持自建，文档齐全**：Robinhood 官方有 [Run a full node](https://docs.robinhood.com/chain/run-a-full-node/)，Nitro 镜像 `offchainlabs/nitro-node:v3.11.2-3599aca`（文档示例；最新通知推荐 v3.11.4，Docker Hub 上 10/02 已有 v3.11.5，GitHub 最新 release 为 v3.12.1），链信息文件 `parent-chain-id = 1`（**父链是 Ethereum，不是 Arbitrum One**，我直接读了 [chain info JSON](https://cdn.robinhood.com/assets/generated_assets/hoodchain_docsite/chain-node-configs/robinhood-chain-info.json) 核实），**必须有 L1 执行 RPC + L1 beacon（读 blob）**。官方 feed：`wss://feed.mainnet.chain.robinhood.com`（best-effort、无 SLA、限速），备用 `wss://delayed-feed.mainnet.chain.robinhood.com`（慢约 500ms，只作兜底）。
2. **官方快照存在且当前很大**：[Arbitrum 快照索引（官方 API）](https://snapshot-explorer.arbitrum.io/api/snapshots) 显示 2026-09-28 的 pruned 快照 **896.5 GB**，full-path 870 GB（9/22），archive-path 1,315 GB；增长约 **7.5–7.7 GB/天**（pruned/full），archive 约 13 GB/天〔推算：对比 9/17→9/28 两期〕。
3. **你列的 c7g.xlarge / c7g.2xlarge / m7g.2xlarge / r7g.xlarge 全部不达官方最低配置**（官方：8+ 核、**64 GB 内存**、**本地 NVMe**、盘 ≈ 2×链大小+20%）。内存≥64GB 且带本地 NVMe 的现实选项是 i4i/i4g/i3en 系列。
4. **月成本**（AWS us-east-2 按需，价目表 2026-09-25）：最低可行 ≈ **$500–550/月**（i4i.2xlarge $501 + L1 提供商 $0–49）；推荐 ≈ **$1,050–1,250/月**（i4i.4xlarge $1,002 + L1 付费档），双节点 HA 翻倍。
5. **搭建时间**：人工 2–4 小时配置；有快照时到“能服务”的时间被**追链速度**主导：官方快照最新一期已 5 天旧（≈430 万块），若按第三方基准的 Nitro 重放速度 26.9 块/s 则 ≈44 小时，若 100–200 块/s 则 6–12 小时〔推算，需首次实测〕。**从创世同步不现实**（≈7,900 万块，27 块/s 约 34 天，且创世距今 >18 天需历史 blob）。
6. **关键提醒（影响是否值得花钱）**：
   - 公共 feed 本身比付费 feed 慢：BlockRazor 在 us-east-2 三个 AZ 实测，官方 feed 比其 Ultra feed 晚 P50 **7.4–30.7 ms**（Standard 对比 3.3–24.8 ms）〔厂商〕；Eira 在 us-east-2 实测 tx 级别其 Pulse 比官方 feed 早 **p50 16.2 ms**〔厂商〕；你们自己的 W2 探针里 “ack→feed” p50 = 21.7–23.1 ms（LATENCY_PROBE_W2）。三个独立口径同量级，说明**官方 feed ≈ 比最快路径晚 15–25 ms**。
   - **自建节点只吃官方 feed 的话，相对 Chainstack 只省“网关+WAN+其处理”的那部分（你测的 p50≈9ms / 尾部≈58ms），仍然落后付费 feed 3–30ms**；想进一步，要 “自建节点 + 付费 feed（BlockRazor Node-required Ultra，$2,000/月）” 或直接买逐笔流（Eira Pulse Pro，$2,000/月）。
   - **Nitro 的 feed 是“一块一条消息”**（[qskateboard/robinhood-feed-bench](https://github.com/qskateboard/robinhood-feed-bench) README 大意：一个 60 笔的块里所有交易在同一瞬间到达消费者），块内靠后的交易天然被“块封存/整块发布”拖慢。逐笔流（Eira Pulse RECEIVED/PROCESSED）可在块封存前给出单笔与执行结果；但 Eira 自己的基准里块级付费 feed（BlockRazor Ultra）中位仅比它慢 0.77 ms（p99 9.2 ms）〔厂商〕，所以**逐笔流相对最快块级 feed 的额外优势在中位数很小，主要出现在大块**（开盘时你们 W2 探针里块内 tx_index p50=9、max=86）；其“RECEIVED”取数点是否早于排序器建块**未找到公开资料**，“能在触发块同块内落单”**没有证据**〔推算〕。
7. **Robinhood Chain 没有 Timeboost**：官方文档明确是严格先到先得（“no transaction can bypass others by paying higher fees”），[Chainstack 的 feed 解码仓库](https://github.com/chainstacklabs/robinhood-chain-sequencer-feed) 观察到 `blockMetadata` 恒为空（Arbitrum One 上该字段携带 Timeboost 位图）。**未找到公开资料**显示 Robinhood 计划启用。但需关注：Nitro v3.12.0 新增 PGA（优先费拍卖）排序、ArbOS 61 带“收小费”能力（Robinhood 文档称链已在 ArbOS 61）——只要 Robinhood 打开 tip collection，排序规则可能从 FCFS 变化，需监控 [Notices](https://docs.robinhood.com/chain/notices-and-upgrades/)。
8. **和你们内部数据对账后的最重要结论**（见 §4）：内部分析显示“看见块 → 计划提交”中位 **309–404 ms**，其中 feed→logs 只占 14 ms（3.5%），**排队 82–220 ms + 远程 eth_call 报价 160–166 ms 才是大头**；对手落在 tb+3、我们 tb+4，约差 1 个块。只改善触发源 5–30 ms **不太可能**改变落块；但**自建节点能把 eth_call/状态读取本地化（去掉 RTT、限速、CU 预算）**，这才是它对 N+1 概率最有潜力的价值。

---

## 1. 自建 Robinhood Chain 节点

### 1.1 官方文档要点（一手）

| 项 | 内容 | 出处 |
|---|---|---|
| 官方运行文档 | 有。Docker 命令、chain info、genesis、feed、快照、故障排查齐全 | [docs.robinhood.com/chain/run-a-full-node](https://docs.robinhood.com/chain/run-a-full-node/) |
| Nitro 版本 | 文档示例 `offchainlabs/nitro-node:v3.11.2-3599aca`；Notices 2026-09-14：推荐升级 `v3.11.4-7d5ac27-stripped`（纯软件，无共识变更）。Docker Hub 10/02 已有 v3.11.5（amd64+arm64）；GitHub 最新 release v3.12.1（2026-09-29） | [Notices](https://docs.robinhood.com/chain/notices-and-upgrades/)、[Docker Hub tags](https://hub.docker.com/r/offchainlabs/nitro-node/tags)、[Nitro releases](https://github.com/OffchainLabs/nitro/releases) |
| ArbOS | 文档称 “Robinhood Chain runs ArbOS 61”；ArbOS 升级时未升级节点会**干净停机**，更新后恢复（需运维值守） | 同上 run-a-full-node |
| Chain info / 创世 | `robinhood-chain-info.json`（chain-id 4663，**parent-chain-id 1，parent-chain-is-arbitrum=false**，无 DAC，InitialArbOSVersion 51，deployed-at L1 区块 24994238）+ `robinhood-genesis.json`（626,691 字节，主网必需）。JSON 里**不含 feed URL** | [chain-info](https://cdn.robinhood.com/assets/generated_assets/hoodchain_docsite/chain-node-configs/robinhood-chain-info.json)、[genesis](https://cdn.robinhood.com/assets/generated_assets/hoodchain_docsite/chain-node-configs/robinhood-genesis.json) |
| L1 / beacon | 需要 L1 执行 RPC + **L1 beacon（读 blob，必需）**；自建 L1 需完全同步；官方警告“初次同步会消耗大量 L1 请求额度” | run-a-full-node |
| Feed | 主：`wss://feed.mainnet.chain.robinhood.com`；延迟备份：`wss://delayed-feed.mainnet.chain.robinhood.com`（约 +500ms，实际 400–600ms，独立加固容量）。官方建议**两条同时配**（`--node.feed.input.url` 写两次，按序号去重，“正常无额外延迟”），或备份用 `--node.feed.input.secondary-url`。公共 feed “best-effort、无 uptime 保证” | Notices、run-a-full-node |
| Feed 压缩 | 2026-09-17 起 feed 仅提供 RFC 7692 逐消息压缩；Nitro 节点/relay 不受影响，自写脚本需适配或接 Nitro relay（relay 输出未压缩 JSON） | [Notices](https://docs.robinhood.com/chain/notices-and-upgrades/)、[Arbitrum feed relay 文档](https://docs.arbitrum.io/run-arbitrum-node/run-feed-relay) |
| 排序器写入端点 | `https://sequencer.mainnet.chain.robinhood.com`（Glassnode 标注其在 AWS us-east-2 Ohio）；公共 RPC `https://rpc.mainnet.chain.robinhood.com` “限速、不建议生产” | [Connecting](https://docs.robinhood.com/chain/connecting)、[Glassnode latency](https://latency.glassnode.com/robinhood) |
| 端口 | HTTP 8547、WS 8548；官方示例只开了 `--http.*`，要用 `eth_subscribe` 需自行加 WS 参数（Nitro 标准 `--ws.*`，我未在官方示例里看到，需自测）〔推算〕 | run-a-full-node |
| 官方推荐的 RPC 提供商 | Alchemy（“recommended infrastructure provider”），另列 Chainstack/QuickNode/Blockdaemon/dRPC/Validation Cloud/GlobalStake | [About](https://docs.robinhood.com/chain/)、[Connecting](https://docs.robinhood.com/chain/connecting) |
| 低延迟/做市专用接入 | **未找到公开资料**。官方只有公共 feed（best-effort）+ 延迟备份 feed，没有公开的私有 feed/托管（co-location）计划 | — |

### 1.2 快照（官方 + 第三方）

官方快照托管在 `https://robinhood-snapshots.offchainlabs.com`（我对 `pruned.tar.part0000` 做了 HEAD：HTTP 200、Cloudflare、`accept-ranges: bytes`，可多连接并行下载）。数据取自 [snapshot-explorer API](https://snapshot-explorer.arbitrum.io/api/snapshots)（2026-10-03 读取）：

| 类型 | 日期 | 大小（tar，GB 十进制） | 状态方案 | Nitro 版本 | 备注 |
|---|---|---|---|---|---|
| Pruned（HashDB）最新 | 2026-09-28 | **896.5** | hash | v3.12.0-rc.3 | 2 个分片 |
| Pruned 上一期 | 2026-09-17 | 812.1 | hash | v3.12.0-rc.2 | |
| Full-path（PathDB）最新 | 2026-09-22 | **869.9** | path | v3.12.0-rc.3 | 9/11 为 787.0 |
| Archive-path 最新 | 2026-09-28 | **1,315.5** | path | v3.12.0-rc.3 | 9/17 为 1,168.7；官方文档称“archive 要从创世同步”但索引里已有 archive-path |

- **增长速度〔推算〕**：pruned 812.1→896.5 GB / 11 天 ≈ 7.7 GB/天（≈230 GB/月）；full-path 787.0→869.9 ≈ 7.5 GB/天；archive-path ≈ 13.3 GB/天。
- **快照节奏**：同类型约每 11 天一期，所以最坏快照年龄≈11 天（≈950 万块）。
- 提醒：快照由 v3.12.0-rc 构建，而官方文档/Notices 写 v3.11.x，用 `--init.url` 前核对 `metadata.json` 的状态方案/版本是否与你的节点参数匹配（Arbitrum 文档：PathDB 快照不能初始化 HashDB 节点，反之亦然，见 [Nitro 快照文档](https://docs.arbitrum.io/run-arbitrum-node/nitro/nitro-database-snapshots)）。
- **第三方**：
  - [PublicNode](https://www.publicnode.com/snapshots)：Robinhood mainnet **Full 513.5 GB（每 24h 更新，区块 78,411,038，v3.11.2）**、Archive 982.9 GB（每 7 天，“Allnodes Bare Metal Only”）。大小与官方 pruned 不一致（口径/格式不同，未核实），但**新鲜度（≤1 天）更好**。
  - [Titan Snapshots](https://titandeployer.com/articles/how-to-run-a-robinhood-chain-node)（文章 2026-07-15）：每日 03:00 UTC，zstd，称“约 68GB 活数据压到 38–40GB”。**与官方 800+GB 差一个数量级，疑为早期数字/口径不同，不采信**。
  - Chainstack 定价计算器对 Robinhood 主网 full 节点标 “~550GB”（[Chainstack 博客](https://chainstack.com/dedicated-node-rpc-pricing-2026/)），亦与当前官方快照不符（时点不同）。**结论：以官方快照索引为准，规划按 ~0.9 TB（pruned）起，archive 1.3 TB 起。**

### 1.3 链数据规模（推算）

- 区块高度 ≈7,886 万、100ms 出块 → 10 块/s、86.4 万块/天；7,886 万/86.4 万 ≈ 91 天，与 2026-07-01 主网上线〔[Chainstack 文档](https://docs.chainstack.com/reference/robinhood-getting-started)：mainnet launched July 1, 2026〕吻合〔推算〕。平均吞吐 ~71 tps（[Chainstack 解码仓库](https://github.com/chainstacklabs/robinhood-chain-sequencer-feed)）→ 约 7 笔/块〔推算〕。
- 盘需求：官方公式 **2×当前链大小 + 20%** = 2×896.5GB×1.2 ≈ **2.15 TB**（今天）。增长 ≈230GB/月，半年后 pruned 快照 ≈2.3TB。
- Arbitrum 通用文档的最低配置（[Prepare to run a node](https://docs.arbitrum.io/run-arbitrum-node/start-here)）：RAM 64GB（推荐 128GB+，DDR5），CPU 8 核第 3 代（推荐 16 核更新代），本地 NVMe；“快照解压需要约 2 倍临时空间”；“此最低配置针对 RPC 请求量有限的节点”。

### 1.4 同步方式与耗时

| 路径 | 步骤 | 耗时估计〔推算，除非注明〕 |
|---|---|---|
| **官方快照 + 追链（推荐）** | `--init.url=<快照>`（多分片需先 `cat part* > file` 或让 Nitro 自动处理 `--init.latest`；PathDB 需 `--init.url`）→ 解压 → 从 L1 批次重放到链头 → feed 接管 | 下载 ~0.9TB：1Gbps 约 2h，3Gbps 约 0.7h（Cloudflare 源站实际吞吐未测）；解压 0.5–1.5h；**追链**取决于重放速度，见下 |
| 追链速度 | 唯一公开基准：[arbitrum-reth 仓库](https://github.com/snakeeeeeeeee/arbitrum-reth) 在 Arbitrum One、16 核 2.2GHz/64GB VPS 上 Nitro v3.11.2 快照后重放 **26.9 块/s**（reth 105.4 块/s）。Robinhood 块更小（≈7 笔/块），实际速度**未找到公开资料** | 5 天旧快照 ≈431 万块：26.9 块/s→**44h**；100 块/s→12h；200 块/s→6h。≤1 天旧快照（PublicNode）≈86.4 万块：26.9→8.9h；100→2.4h |
| 从创世 | 7,886 万块；需**历史 blob**（创世距今 >18 天，beacon 需支持历史 blob，见 [Arbitrum 文档](https://docs.arbitrum.io/run-arbitrum-node/beacon-nodes-historical-blobs)） | 26.9 块/s→**≈34 天**；100 块/s→≈9 天。**不建议** |
| “只跟 feed 的轻量/非验证模式” | ① 标准 Nitro 全节点本身就是**非验证**节点（验证人需白名单+1 WETH 质押，[run-a-full-node](https://docs.robinhood.com/chain/run-a-full-node/)）。② Nitro 源码存在 `--node.dangerous.no-l1-listener`（关闭 L1 监听，帮助文本：“DANGEROUS! … To be used in test nodes only”，见 [node.go](https://github.com/OffchainLabs/nitro/blob/master/arbnode/node.go)），技术上可做到“只跟 feed、不接 L1/beacon”，省 L1 费用 | **官方未将其作为生产方案**，且快照落后时无法靠 feed 补洞（feed 只有近期 backlog；v3.12.1 新增 REST backlog 补洞，仍是近期窗口）→ 须先正常同步到头再考虑；无 L1 交叉校验，信任 relay/feed 来源。**我不推荐用于实盘，先在 testnet 验证**〔推算+未找到生产案例〕 |

### 1.5 成本（AWS us-east-2，按需 Linux，价目表 publicationDate 2026-09-25，730 小时/月）

价格直接取自 [AWS 公共价目表 us-east-2](https://pricing.us-east-1.amazonaws.com/offers/v1.0/aws/AmazonEC2/current/us-east-2/index.json)；月费=小时价×730〔推算〕。

| 实例 | vCPU/内存/本地盘 | $/小时 | $/月 | 是否满足官方最低（64GB+本地NVMe+盘≈2.15TB） |
|---|---|---|---|---|
| c7g.xlarge | 4 / 8GiB / EBS | 0.1445 | 105 | ✗（内存） |
| c7g.2xlarge | 8 / 16GiB / EBS | 0.2890 | 211 | ✗ |
| m7g.2xlarge | 8 / 32GiB / EBS | 0.3264 | 238 | ✗（内存、无本地盘） |
| r7g.xlarge | 4 / 32GiB / EBS | 0.2142 | 156 | ✗ |
| r7g.2xlarge | 8 / 64GiB / EBS | 0.4284 | 313 | 内存✓，**无本地 NVMe**（需 EBS，见下） |
| c7gd.2xlarge | 8 / 16GiB / 475GB NVMe | 0.3629 | 265 | ✗（内存、盘小） |
| i4g.2xlarge（Graviton2） | 8 / 64GiB / 1×1875GB | 0.6178 | **451** | 内存✓ 盘偏紧（<2.15TB） |
| **i4i.2xlarge**（Ice Lake 3.5GHz） | 8 / 64GiB / 1×1875GB | 0.6860 | **501** | 内存✓ 盘偏紧 |
| i7i.2xlarge | 8 / 64GiB / 1×1875GB | 0.7550 | 551 | 同上 |
| i3en.2xlarge（QuickNode 指南实测用的机型） | 8 / 64GiB / 2×2500GB | 0.9040 | 660 | ✓（≈4.6TB RAID0） |
| i4g.4xlarge | 16 / 128GiB / 1×3750GB | 1.2355 | 902 | ✓ |
| **i4i.4xlarge** | 16 / 128GiB / 1×3750GB | 1.3730 | **1,002** | ✓ |

- **EBS gp3**：$0.08/GB-月；超 3000 IOPS 部分 $0.005/IOPS-月；吞吐 $40.96/GiBps-月（≈$0.04/MiBps-月）（同价目表）。2.5TB gp3 + 16,000 IOPS + 1,000 MiB/s ≈ 200+65+35 = **$300/月**〔推算〕；r7g.2xlarge + 该盘 ≈ **$613/月**。**不推荐**：官方明确要“本地 NVMe”，且“联网存储会显著拖慢同步”（run-a-full-node 排错章节；QuickNode 指南同样警告）。
- **1 年期 No-Upfront Standard RI**（同价目表）：i4i.2xlarge $0.445/h≈$325/月；i4g.2xlarge $0.4009/h≈$293；i4g.4xlarge $0.8018/h≈$585；i3en.2xlarge $0.616/h≈$450。
- **盘装满时间〔推算〕**：i4i.2xlarge 的 1,875GB 在“今天 0.9TB + 7.7GB/天”下约 **4 个月**（≈127 天）填满；解压若要“tar + 解开”两份则 1.8TB 已经逼近上限——需用 `curl|tar` 流式解压或临时 EBS 暂存（我未找到官方对该做法的确认，需自测）。i4i.4xlarge 3,750GB 可撑约 1 年。
- Nitro 镜像有 arm64（Docker Hub `v3.11.2-3599aca` 同时列 amd64/arm64；v3.11.5 也有）；但官方强调“强单核性能”，Graviton2(i4g, 2.5GHz) 单核弱于 i4i(3.5GHz)，对延迟敏感路径我倾向 i4i。

**L1 / beacon 提供商（必须有；Nitro 需要历史 blob 时 beacon 要支持）**

[Arbitrum 官方 beacon 提供商表](https://docs.arbitrum.io/run-arbitrum-node/l1-ethereum-beacon-chain-rpc-providers)（“非穷尽、不背书”）里主网 beacon + 历史 blob 都 ✅ 的：Ankr、Chainstack、Conduit、Nirvana Labs、QuickNode、dRPC（Chainbase、NodeReal 无历史 blob，BlastAPI 不可用）。Alchemy 有 Beacon API 文档但不在该表里。Fusaka 之后要求 beacon 订阅全部子网/保留历史 blob（[Fusaka 通知](https://docs.arbitrum.io/notices/fusaka-upgrade-notice)）。

| 提供商 | 免费档 | 付费入门 | 出处/备注 |
|---|---|---|---|
| Chainstack | Developer $0：3M RU/月、25 RPS | Growth $49/月（20M RU，250 RPS）；Pro $199（80M，400 RPS）；Business $499（200M，600 RPS）；Enterprise 起 $990 | [Chainstack Pricing](https://chainstack.com/pricing/)；beacon 历史 blob ✅（Arbitrum 表） |
| QuickNode | 10M credits 试用（竞品博客转述） | $49/月（竞品博客转述） | [Dwellir 对比](https://www.dwellir.com/blog/best-robinhood-chain-rpc-providers)，**未在 QuickNode 官网核实** |
| dRPC | 210M CU/月、100 RPS（竞品博客转述） | $6/百万请求（Robinhood 链口径，搜索摘要；L1 口径未核实） | 同上，未在 dRPC 官网核实（定价页抓取无内容） |
| Alchemy | 30M CU/月（竞品博客转述） | PAYG 约 $0.5/百万 CU（竞品博客写 $0.525） | 未在 Alchemy 官网核实（域名抓取被拦） |
| 自建 L1（Reth/Prysm 等） | — | Chainstack 公式给出“Ethereum full 节点 ~2TB、约 $1,279/月”（其托管口径）；AWS 自建同级需 i4i.4xlarge 档 ≈ $1,000/月起 | [Chainstack 博客](https://chainstack.com/dedicated-node-rpc-pricing-2026/)；**不划算，除非多链复用** |

- **稳态 L1 请求量**：**未找到公开资料**；官方只说“初次同步会消耗大量 L1 请求额度，请监控”。建议首月用付费档（$49–199）完成同步，稳态后观察用量再降档〔推算〕。

**两档配置汇总（月成本，按需；L1 取中位）**

| 档位 | 配置 | 节点 | L1/beacon | 合计/月 | 备注 |
|---|---|---|---|---|---|
| **最低可行** | i4i.2xlarge（8c/64GB/1.9TB NVMe）+ 官方 feed + Docker v3.11.4+ | $501（RI 约 $325） | $0–49 | **≈ $500–550**（RI 后 ≈ $325–375） | 盘 ≈4 个月后要换机/重剪枝；无 HA；与 bot 分机同 AZ |
| **推荐** | i4i.4xlarge（16c/128GB/3.75TB NVMe）+ 官方主 feed + delayed feed 备份 | $1,002 | $49–199（付费 + 历史 blob） | **≈ $1,050–1,200**；双节点 HA ≈ $2,100–2,400 | 加付费 feed（BlockRazor Ultra $2,000）则 ≈ $3,000–3,200 |

### 1.6 搭建时间（推算）

| 场景 | 人工 | 到“追上链头” | 到“可用于实盘” |
|---|---|---|---|
| 有官方快照（推荐） | 2–4 小时（开机、Docker、拉 chain-info/genesis、L1 key、`--init.url`、WS 参数） | 下载+解压 2–5h，追链 6–44h（见 §1.4，取决于重放速度） | **约 0.5–2 天**，另加 1–3 天并行验证（与 Chainstack 对账 logs 一致性/延迟） |
| 用 ≤1 天旧快照（PublicNode） | 同上 | 下载+解压 2–5h，追链 2.4–9h | ≈ 半天–1 天 |
| 无快照（创世） | 同上 | 9–34 天 | 不现实 |
| Chainstack Self-Hosted（$0 授权，自备机器） | 更少：官方称支持 Robinhood 主网/测试网，“一键部署、快照引导、自愈”（[迁移页 FAQ](https://chainstack.com/migrate-robinhood-chain-rpc-to-chainstack/)） | 同快照 | 配置时间可缩短，追链时间不变 |

### 1.7 自建节点在延迟上的具体收益（与证据）

| 环节 | 证据 | 数值 |
|---|---|---|
| 节点执行 feed 消息的典型延迟 | **未找到公开基准**（Robinhood/Arbitrum/第三方均无 “feed 收到 → 日志可订阅” 的公开测量）。Nitro 节点对每个 feed 块消息重新执行后才有日志/回执 | 我的推算：块小（≈7 笔/块）、本机执行，约 1–5 ms〔推算，需实测〕 |
| 现状：Chainstack WS logs 相对官方 feed | 你们实测 | p50≈9 ms，个别≈58 ms |
| 自建节点（吃官方 feed）相对 Chainstack 的收益 | 去掉其网关 + WAN + 抖动，保留 feed 自身延迟 | **p50 约省 4–8 ms，尾部可省数十 ms**〔推算〕 |
| 官方 feed 相对付费 feed 的落后 | BlockRazor 三 AZ（use2-az1/2/3）自测：Node-required Standard 对官方 feed：P50 3.3 / 24.8 / 22.9 ms，P99 20.3 / 66.1 / 55.6 ms；Ultra 对官方：P50 7.4 / 30.7 / 27.1 ms，P99 17.9 / 104.4 / 61.7 ms，最大 459–494 ms〔厂商，窗口 2026-10-02 约 3,000–3,700 块/AZ〕；你们 W2 探针 ack→feed p50 21.7–23.1 ms | 官方 feed 比最快路径晚约 **3–31 ms（P50）**、尾部更长；**AZ 间差异显著（az1 明显更好）** |
| 重要含义 | 自建节点若用官方 feed，仍落后付费 feed 3–31 ms；若叠加付费 feed，则 ≈ “省 Chainstack 的 9ms + 付费 feed 的 3–31ms” | 〔推算，且假设各测量可相加，未必严格成立〕 |

实操提示（免费）：AZ 名字（us-east-2a/b/c）在不同账号映射不同，BlockRazor 报告用的是 **AZ ID（use2-az1/2/3）**；用 `aws ec2 describe-availability-zones` 查你账号里的 zone-id，再在三个 AZ 各跑一次 [BlockRazorinc/robinhood-feed-speed](https://github.com/BlockRazorinc/robinhood-feed-speed) 或 [qskateboard/robinhood-feed-bench](https://github.com/qskateboard/robinhood-feed-bench)，看你的 bot 放在哪个 AZ 收官方 feed 最早。Glassnode 称排序器在 us-east-2（具体 AZ 未公开），可以用 RTT 探测找出同 AZ（同 AZ RTT 通常 <1ms〔AWS 常识，推算〕，你现在的 3ms 可能是跨 AZ）。

---

## 2. 不自建节点的替代

### 2.1 付费版 Chainstack

| 项 | 内容 | 出处 |
|---|---|---|
| Robinhood 支持 | Global Node（共享）、**Dedicated Node**、Self-Hosted；full/archive；主网+测试网；WS `eth_subscribe`：newHeads / logs / newPendingTransactions；`debug_*` 需付费 Global Node | [Chainstack 文档](https://docs.chainstack.com/reference/robinhood-getting-started) |
| 计划与价格 | Developer $0（3M RU，25 RPS）；Growth $49（20M，250 RPS）；Pro $199（80M，400 RPS）；Business $499（200M，600 RPS）；Enterprise 起 $990（400M，不限 RPS）；所有档含 WebSocket | [Pricing](https://chainstack.com/pricing/) |
| Dedicated Node | 需 Pro 及以上；算力“from $0.50/小时”，存储 $0.01/20GB/小时；**Robinhood 主网 full ~550GB 在其计算器里为 $569.40/月**（原文未明说是否已含 $199 Pro 订阅；不含则合计约 **$770/月**，含则 $569）；不限 RPS；Robinhood 的 Dedicated 部署“不能自助，需联系团队”；区域**未找到 Robinhood 专属列表** | [Chainstack 博客](https://chainstack.com/dedicated-node-rpc-pricing-2026/)、[迁移页](https://chainstack.com/migrate-robinhood-chain-rpc-to-chainstack/) |
| Trader Node / Warp / Geyser | Trader Node 文档只列 Solana/Ethereum/BNB Smart Chain；**Chainstack 自己的 FAQ 明确：Warp 与 Yellowstone Geyser 在 Robinhood Chain 上不可用**，替代是 Unlimited Node 加购（$149/月 25 RPS 起 → $3,199/月 500 RPS）与 Dedicated | [Trader Node 文档](https://docs.chainstack.com/docs/trader-node)、[迁移页 FAQ](https://chainstack.com/migrate-robinhood-chain-rpc-to-chainstack/)、[Pricing](https://chainstack.com/pricing/) |
| 是否承诺更低的推送延迟 | **没有**。公开承诺只有 99.99% uptime SLA、“~100 ms 确认目标（Nitro 预确认）”、SOC2/ISO；未找到 WS 推送延迟 SLA/基准。其 compare.chainstack.com 的 Robinhood 选项我打开时只显示 Ethereum 数据 | 同上 + [compare.chainstack.com](https://compare.chainstack.com/) |
| 判断 | 升档主要买 RPS/RU 额度（你们 S5 里 “cu-budget 触顶后停止报价”“eth_call 含 limiter 等待 p50 82ms”正是这类瓶颈），**不买推送延迟**。Dedicated 可去掉共享噪声/限速（尾部 58ms 可能改善，**未找到公开证据**），但它仍是“公共 feed → 他们的节点 → WAN → 你”的路径 | — |

### 2.2 其它支持 Robinhood Chain 的 RPC/WS 提供商

| 提供商 | WS（newHeads/logs） | us-east 区域 | 价格档 | 备注/出处 |
|---|---|---|---|---|
| Alchemy | 有 `wss://robinhood-mainnet.g.alchemy.com/v2/<key>`；Robinhood 官方标为“recommended infrastructure provider”；logs 订阅在页面未逐项列出，需实测 | 多区域（未列 Robinhood 专属） | 竞品博客称免费 30M CU/月，PAYG ≈$0.5/百万 CU（未官网核实） | [Robinhood 文档](https://docs.robinhood.com/chain/)、[Alchemy](https://www.alchemy.com/rpc/robinhood) |
| QuickNode | 有，HTTPS+WSS，`eth_subscribe` 新块/日志；Streams/Webhooks | “17+ 全球区域”，Robinhood 专属列表未给；页面标 21 ms（RPC 延迟，口径不明） | 竞品博客称入门 $49/月；有 Dedicated Clusters | [QuickNode Robinhood](https://www.quicknode.com/chains/robinhood) |
| dRPC | 通用 WS 支持；Robinhood 专页未核实 | 竞品博客称 US/EU/APAC | 免费 210M CU/月；$6/百万请求（搜索摘要） | [Dwellir 对比](https://www.dwellir.com/blog/best-robinhood-chain-rpc-providers)（未官网核实） |
| Dwellir | 有，`newHeads` + `logs`；Free 档不含 `eth_getLogs` | 未列区域 | Developer $49（100 RPS）/Growth $299（500 RPS）/Scale $999（5,000 RPS）；Dedicated ≈$4.2K/月；称 feed 需认证 | [Dwellir 博客](https://www.dwellir.com/blog/robinhood-chain-defi-data) |
| OrbitFlare | 有，所有档含 WS + archive | **美国：Columbus, Ohio（与 AWS us-east-2 同城），页面称区内 <1ms**；EU：Amsterdam | Free $0（10 RPS）/Starter $49/Growth $149/Pro $299/Performance $499（1,000 RPS）；定制独占 | [OrbitFlare](https://orbitflare.com/products/robinhood-chain-rpcs)；页面未提 feed/逐笔流 |
| BlockPI | 主网端点存在（`robinhood.blockpi.network`），WS 未核实 | 未找到 | 未找到 | [BlockPI 文档](https://docs.blockpi.io/basic-tutorials/wallet-set-up/manually-add-network-in-metamask) |
| Blockdaemon / Validation Cloud / GlobalStake | 官方列为生产提供商 | 未找到 | 未找到 | [Connecting](https://docs.robinhood.com/chain/connecting) |
| Ankr / Conduit / Caldera | **未找到公开资料**（Robinhood 专页或支持声明）。Ankr/Conduit 仅作为 L1 beacon 提供商出现 | — | — | — |

共性判断：这些全是“公共 feed → 自家节点 → WS 网关”的通用 RPC，**没有任何一家公开承诺 WS 推送延迟**；差别要靠你用同一台 us-east-2 机器同时订阅多家 `logs` 实测（可复用你们现有 feed/logs 对比脚本）〔推算〕。

### 2.3 专用低延迟 feed / 逐笔流 / 发送服务（Robinhood 生态特有）

| 产品 | 形态 | 价格 | 延迟证据（均为厂商自测） | 要点/风险 |
|---|---|---|---|---|
| **BlockRazor Node-required Sequencer Feed**（Standard） | 替换节点的 `--node.feed.input.url`，Ohio/Tokyo 端点 `wss://us.robinhood-feeder.blockrazor.io/ws/{token}` | **$80/天，$800/月** | us-east-2 三 AZ，对官方 feed 领先 P50 3.3–24.8 ms | 仍需自建节点；供应商文档 | 
| **BlockRazor Node-required Ultra** | 同上 `/ws/ultra/{token}` | **$200/天，$2,000/月** | 官方 feed 落后 Ultra：P50 7.4–30.7 ms、P99 17.9–104.4 ms（2026-10-02，~3,000 块/AZ） | 节点需先停机改 feed URL；单一供应商 |
| **BlockRazor Direct Feed**（Std/Ultra） | 无需节点，直接 WebSocket；**拥塞时可能跳块，只保证最新块** | Std $80/天·$800/月；Ultra $200/天·$2,000/月 | 同上 | 适合狙击/跟单，**不适合需要连续状态的套利**（其文档自述） |
| BlockRazor 发送（Transaction Sending） | `https://us.robinhood.blockrazor.io`（Ohio）等；`eth_sendRawTransaction` | 新用户免费 1 笔/5s；付费 $100/天，$1,000/月（10 笔/s） | 50 对同 nonce 交易对比官方 RPC：Ohio 包含率 60% vs 40%（Frankfurt 70/30，Tokyo/Singapore 65/35）。**样本仅 50 对；对比对象是“官方 RPC”，未对比直连 sequencer 端点** | 对你们（已直连 sequencer，3ms）收益**未知** |
| **Eira Pulse**（gRPC，逐笔） | `pulse.eiranodes.dev:443`，三层承诺：RECEIVED（执行前交易数据）/PROCESSED（执行结果：logs、status、gas，**块封存前**；厂商称 +0.66ms）/CONFIRMED | Pro $2,000/月（Pulse 全阶段 + RPC/WS）；日票 $200/24h；周票 $900；Starter $250/月（仅 RPC/WS）；专用 $8,000/月起 | us-east-2（2026-09-26）：p50 领先官方 feed **16.2 ms**（p10 14.1 / p90 19.1），25,597 笔全部领先；与 BlockRazor Ultra、Node1、Daris 对比：Eira 0 / 0.15 / 0.47 ms（p50/p90/p99），其他 0.5–0.8 ms p50（80.9% 首到）。逐笔流的领先量随块内笔数变化 | 黑盒、单供应商；PROCESSED 是预执行结果，可能与最终块不同〔推算〕；其 “RECEIVED 来源” 未公开 |
| Eira Send | 免费（Telegram 申请 API key） | $0（付费档可免 key） | 厂商称 200 轮 nonce 竞速中对 Node1 胜 89.5% | 同上，单一来源 |
| Node1 / Daris | 仅作为 Eira 基准的对照项出现 | **未找到一手资料**（一条搜索摘要称 Node1 Ohio、$200/天·$900/周·$2,000/月，未核实） | — | — |

基准工具（可自测，建议在你们 us-east-2 机器上复现）：[BlockRazorinc/robinhood-feed-speed](https://github.com/BlockRazorinc/robinhood-feed-speed)、[qskateboard/robinhood-feed-bench](https://github.com/qskateboard/robinhood-feed-bench)（读 Nitro 官方 feed + Eira gRPC + 任意 JSON WS feed，同机打时间戳）。**注意：BlockRazor 与 Eira 各自的基准互相“夺冠”，均为利益相关方数字**。BlockRazor 另有一篇 “Robinhood Chain RPC Benchmark” 博客我无法打开（403），搜索摘要给出的官方 feed 相对延迟 P50 27.3–97.4 ms 与文档版数字不一致，**未核实**。

### 2.4 Arbitrum 生态降延迟的已知手段

| 手段 | 事实与证据 | 对你们的意义 |
|---|---|---|
| **直接解码排序器 feed** | 协议：Nitro 广播 feed，每条消息是一个块的 L2Message（kind 3），含 65 字节 ECDSA `signatureV2`、blockHash、序号（[Chainstack 仓库](https://github.com/chainstacklabs/robinhood-chain-sequencer-feed)）。库：Python 懒解码器（约 4–70 µs/笔，随字段而定）；[groovg Rust 版](https://github.com/groovg/ultrafast-robinhood-sequencer-feed)（中位 socket 读→交付 61 µs，发送者恢复约 273 µs/条，多源按序号去重，两个同端点连接平均晚到 ~30ms）；[nmime/rbh-parser-sdk](https://github.com/nmime/rbh-parser-sdk)（Go，解析 Uniswap v4/V2 swap、launchpad 等）；官方 Go 实现在 Nitro 的 broadcastclient。传输建议：本地跑 Offchain Labs relay（[文档](https://docs.arbitrum.io/run-arbitrum-node/run-feed-relay)）拿未压缩 JSON，并绕开官方按客户端限速（relay 默认不验签） | 解码本身是微秒级，**瓶颈是网络到达时间**；feed 只有交易输入，**没有日志/执行结果**——要得到 swap 事件需自己执行（节点）或买 PROCESSED 流 |
| **Timeboost / express lane** | Robinhood 文档：严格先到先得，无费用优先；feed 中 `blockMetadata` 恒空 → 未启用（[Robinhood 概览](https://docs.robinhood.com/chain/)、Chainstack 仓库）。Timeboost 机制（若启用）：每轮默认 60s 拍卖，对非 express lane 交易加默认 200ms 延迟（[Arbitrum 文档](https://docs.arbitrum.io/launch-arbitrum-chain/chain-config/sequencer/timeboost)；Nitro 源码 `Timeboost.Enable` 默认 false）。启用计划：**未找到公开资料** | 不存在竞价通道；只能拼延迟。若未来启用，成本/规则要重评 |
| **PGA / 小费收取（风险项）** | Nitro v3.12.0（2026-09-22）新增 PGA 排序；ArbOS 61 加入“收取优先费”能力，在 Arbitrum One/Nova 默认**不启用**（[ArbOS 61 页面](https://docs.arbitrum.io/run-arbitrum-node/arbos-releases/arbos61)；[v3.12.0 release](https://github.com/OffchainLabs/nitro/releases/tag/v3.12.0)；sequencer.go 有 `pga.dangerous-force-fifo` 开关）。Robinhood 文档称 ArbOS 61 + FCFS | 目前仍 FCFS；若 Robinhood 打开 tip collection，排序规则改变，需监控 Notices |
| **出块节奏** | Nitro 排序器是**按间隔循环**建块（不是每笔到达就建块），`max-block-speed` 默认 250ms；Robinhood 文档/Chainstack 称 ~100ms（[sequencer.go](https://github.com/OffchainLabs/nitro/blob/master/execution/gethexec/sequencer.go)、[Chainstack 文档](https://docs.chainstack.com/reference/robinhood-getting-started)）。块内顺序=队列到达顺序 | 一个块窗口≈100ms：**要落在 tb+1，需要“看见 tb → 排序器收到我们的交易”总时延 < ≈100ms**〔推算〕 |
| **eth_sendRawTransactionConditional** | 提交时携带条件（knownAccounts、blockNumber/timestamp 窗口），不满足返回 -32003；Arbitrum 文档**未给出延迟数据**（[RPC methods](https://docs.arbitrum.io/build-decentralized-apps/arbitrum-vs-ethereum/rpc-methods)）。Nitro 源码里条件在**建块时**由 `PreTxFilter` 里 `options.Check(...)` 校验，未见额外的提交路径锁/IO（[sequencer.go](https://github.com/OffchainLabs/nitro/blob/master/execution/gethexec/sequencer.go) 约 L799） | 它不加速上链，价值是**避免状态已变后仍上链失败/吃 gas**；是否被 Robinhood 排序器放行**未找到公开资料**，需在测试窗口验证（你们已有 conditional-tests 参数的探针可复用） |
| `eth_sendRawTransactionSync` | Arbitrum 文档列出：阻塞到节点看到回执才返回；Chainstack 也列出 | 与速度无关 |
| 发送路径 | 你们 W2 探针：复用连接发送 RTT p50 73.6–81.7 ms（含等待入块），发送→feed p50 ≈100–105 ms，ack→feed p50 ≈22 ms | “ack 之后 feed 还要 ~22ms 才到”，说明官方 feed 的发布/限速层是可优化的主要段（对应付费 feed） |

---

## 3. 方案对比总表

说明：延迟收益均为**相对你们现状（Chainstack 共享节点 WS logs，相对官方 feed p50≈9ms / 个别≈58ms）**；“可落 N+1 概率”定性（原因见 §4：当前总链路 >300ms，单靠触发源改善不够）。

| # | 方案 | 预计延迟收益（p50） | 对“落 N+1”概率 | 月成本 | 搭建时间 | 主要风险 |
|---|---|---|---|---|---|---|
| 0 | 现状：Chainstack 共享 WS | 基准（logs 比官方 feed 晚 ~9ms，尾部~58ms） | 基准（落 tb+3/tb+4） | 当前订阅 | — | 限速/CU 预算触顶（S5）；尾部抖动 |
| 1 | 升级 Chainstack（Growth $49 → Pro $199 → Business $499 / Unlimited Node $149–3,199） | **推送延迟无承诺、无证据**；主要缓解 RPS/RU 限速 | 间接：去掉 limiter 等待（S5 p50 82ms）可能让报价更快 | $49–499（Unlimited 加购另计） | 分钟级 | 买额度不买延迟；仍走公共 feed |
| 2 | Chainstack Dedicated Node | 推送延迟**未找到证据**；去噪、不限 RPS | 同上，部分缓解 | ≈ $569–770（计算器 $569.40，含不含 Pro $199 原文不明） | 需联系销售，天级 | 区域未公布；仍是公共 feed 经他们节点再 WAN |
| 3 | 换/并行其它 RPC（Alchemy/QuickNode/dRPC/Dwellir/OrbitFlare） | 未知，需实测；OrbitFlare 在 Columbus OH，理论 WAN 最短 | 小 | $0–500 不等（见 §2.2） | 小时级 A/B | 同样吃公共 feed；无推送延迟 SLA |
| 4 | **自建节点 + 官方 feed**（i4i.2xlarge，最低可行） | 相对 Chainstack **省 ~4–8ms**；尾部省数十 ms〔推算〕；并获得**本地 eth_call/状态** | **本地化 eth_call（现 160ms）才是关键**；单靠 feed 改善≈无 | ≈ $500–550（RI 后 ≈ $325–375） | 0.5–2 天（快照）；创世不可行 | 官方 feed best-effort 且比付费 feed 慢 3–31ms；盘 4 个月填满；ArbOS 升级需值守；L1 额度 |
| 5 | **自建节点 + 官方主 feed + delayed 备份**（i4i.4xlarge，推荐） | 同 4 + 稳定性；备份 feed 慢 ~500ms，仅防断流 | 同 4 | ≈ $1,050–1,200（HA ×2 ≈ $2,100–2,400） | 同 4 | 同 4；成本翻倍 |
| 6 | 方案 5 + **BlockRazor Node-required Ultra feed** | 再 **+3–31ms（P50）**、尾部显著收敛（厂商）；合计相对 Chainstack ≈ 12–40ms〔推算，可加性未证〕 | 中（若同时解决报价链路） | ≈ $3,050–3,250（Ultra $2,000；Standard $800 则 ≈ $1,850–2,050） | +0.5–1 天（改 feed URL，需重启节点） | 供应商自测；单点；仍是块级（块 N 封存后才收到，落点最早是 N+1） |
| 7 | **Eira Pulse Pro**（逐笔、含 PROCESSED 日志，无需自建节点） | tx 级 **p50 领先官方 feed 16.2ms**（厂商）；但其基准里 BlockRazor Ultra 中位仅慢 0.77ms，故相对最快块级 feed 的**额外**优势中位数很小，大块（开盘）才可能显著；可在块封存前拿到 logs（厂商称） | 中（与方案 6 相近；“同块落单”无证据，需自测） | $2,000（日票 $200、周票 $900 可先试） | 小时–1 天（gRPC，proto 公开：qskateboard/pulse-proto） | 黑盒/单供应商/厂商自证；预执行结果可能与终态不同；无状态读取，仍需 RPC/节点做报价 |
| 8 | BlockRazor Direct feed（无节点） | 同 6（Ultra）但可能跳块 | 中 | $800 / $2,000 | 小时级 | 跳块；无状态；仅最新块 |
| 9 | 发送侧：BlockRazor 发送 / Eira Send | 自测领先“官方 RPC”（Ohio 60% vs 40%），对“已直连 sequencer 3ms”收益**未知** | 未知 | $0–1,000 | 小时级 | 小样本、对比对象不同；多一跳可能反而更慢 |
| 10 | Timeboost / express lane | **不存在**（FCFS，无 Timeboost） | — | — | — | 若未来启用 PGA/tip，规则变；监控 Notices |
| 11 | 免费：放入收官方 feed 最快的 AZ、与排序器同 AZ、本地 relay、预热 HTTP/2 连接 | 官方 feed 的 AZ 间差异可达 ~20ms（BlockRazor 三 AZ 对比）；同 AZ 可省 ~2–3ms〔推算〕 | 小–中 | $0 | 小时级 | 需自测验证 AZ 映射 |

---

## 4. 与内部数据的对账（决定“花不花钱”的关键）

引用本仓库分析（只读）：
- [WHY_WE_LOSE_20261001_CN.md §0.2](/Users/bendu/work/mev-bot-artifacts/analysis/WHY_WE_LOSE_20261001_CN.md)：S3 “从公共 feed 看到块 → 计划提交”中位 **404 ms** = feed→logs **14 ms（3.5%）** + 解析 0.6 ms + **排队 220 ms（54%）** + **eth_call 报价 159 ms（39%）** + 假设提交 12 ms；LOSE 对手中位落 tb+3，我们估计 tb+4（晚约 1 块≈100ms）；“把提交时间改成检测后 12ms，LOSE 41→0”。
- [LATENCY_PROBE_W2_OPEN](/Users/bendu/work/mev-bot-artifacts/analysis/LATENCY_PROBE_W2_OPEN_20261001_CN.md)：我方 feed→报价完成 p50 471 ms，“瓶颈仍在我们自己的报价链路”。
- [LOCAL_QUOTE_VIABILITY_S5](/Users/bendu/work/mev-bot-artifacts/analysis/LOCAL_QUOTE_VIABILITY_S5_CN.md)：看见→planned_submit 中位 309 ms（队列 81.9 + eth_call 166.3），“cu-budget 触顶后停止报价”，本地模型召回 59%（本地报价替代 eth_call 目前不达标）。

据此〔推算〕：
1. **落 tb+1 的硬条件是总时延 <≈100ms**（块窗口 100ms，块内按到达顺序）。你们现总时延 300–470ms，**触发源再快 5–30ms 不会改变落块**；对手 tb+1~tb+3 的差距主要来自**报价/排队链路**。
2. 自建节点真正的价值：**本地 `eth_call`/状态读取**——去掉远程 RTT、RPS 限速、CU 预算（S5 里 eth_call 166ms 含 limiter 等待 p50 82ms）。本地 `eth_call` 通常是毫秒级〔推算，未实测〕，这是唯一可能把 159–166ms 降到个位数的路径，也避开“本地报价模型”精度/召回不达标（S5：召回 59%）的问题。
3. 其次才是 feed：官方 feed 相对最快路径落后 15–25ms（三个独立口径），是**第二优先**；但它对“落块”的影响只有在总时延已逼近 100ms 边界后才显现。
4. 逐笔流（Eira Pulse）能在块封存前给出单笔交易与预执行日志，理论上对大块（开盘时 tx_index 可到 86）有额外优势；但 Eira 自家基准显示它相对最快块级 feed 的中位优势 <1ms，**不能假定它能让你们在触发块同块内落单**，需要你们自己的 A/B。

建议的低成本验证顺序（仅为建议，不执行）：① 免费：三 AZ 各跑一次 feed 基准；② 按日票试：BlockRazor Standard/Ultra（$80/$200 每天）、Eira 日票（$200）在同一 us-east-2 机器同时打时间戳，直接得到“相对你们现 Chainstack logs”的真实领先量；③ 先在测试网（`feed.testnet…`）或一台主网节点上实测“feed→logs”和本地 `eth_call` 的 p50/p99，再决定是否包年。

---

## 5. 数据质量与未找到清单

- 无法直接打开：blockrazor.io 主站/博客（403）、alchemy.com/pricing 与部分文档（域名校验失败）、QuickNode/dRPC 定价页（无内容）。这些项目已标“竞品博客转述/搜索摘要，未核实”。
- 竞品博客偏差：Dwellir 的对比博客是竞争方；BlockRazor/Eira 的基准均为各自产品背书。
- **未找到公开资料**：(1) feed→节点日志的公开延迟基准；(2) Robinhood 官方做市/套利专用低延迟接入或 co-location；(3) Timeboost 启用计划；(4) Chainstack 对 Robinhood 的 WS 推送延迟承诺与区域清单；(5) Ankr/Conduit/Caldera 的 Robinhood 支持；(6) Node1/Daris 的一手资料；(7) 稳态 L1 请求量；(8) Robinhood 排序器是否放行 `eth_sendRawTransactionConditional` 及其额外延迟；(9) Nitro 在 Robinhood 上的真实重放速度（只有 Arbitrum One 的 26.9 块/s 第三方基准）。
- 所有 AWS 价格为按需 Linux、Shared tenancy、us-east-2，来自价目表 2026-09-25 版；月费按 730 小时折算，**未含**数据传输、EBS 根盘（约 $8/100GB）、监控、Savings Plan 折扣（仅给了 1 年 RI 参考）。

## 6. 主要出处汇总

- Robinhood 官方：[Run a full node](https://docs.robinhood.com/chain/run-a-full-node/)、[Notices & Upgrades](https://docs.robinhood.com/chain/notices-and-upgrades/)、[Connecting](https://docs.robinhood.com/chain/connecting)、[About](https://docs.robinhood.com/chain/)、[chain-info JSON](https://cdn.robinhood.com/assets/generated_assets/hoodchain_docsite/chain-node-configs/robinhood-chain-info.json)
- Arbitrum/Offchain：[快照索引 API](https://snapshot-explorer.arbitrum.io/api/snapshots)、[Prepare to run a node](https://docs.arbitrum.io/run-arbitrum-node/start-here)、[Nitro 快照](https://docs.arbitrum.io/run-arbitrum-node/nitro/nitro-database-snapshots)、[Feed relay](https://docs.arbitrum.io/run-arbitrum-node/run-feed-relay)、[Beacon 提供商表](https://docs.arbitrum.io/run-arbitrum-node/l1-ethereum-beacon-chain-rpc-providers)、[历史 blob](https://docs.arbitrum.io/run-arbitrum-node/beacon-nodes-historical-blobs)、[Fusaka 通知](https://docs.arbitrum.io/notices/fusaka-upgrade-notice)、[Timeboost](https://docs.arbitrum.io/launch-arbitrum-chain/chain-config/sequencer/timeboost)、[RPC methods](https://docs.arbitrum.io/build-decentralized-apps/arbitrum-vs-ethereum/rpc-methods)、[ArbOS 61](https://docs.arbitrum.io/run-arbitrum-node/arbos-releases/arbos61)、[Nitro 源码](https://github.com/OffchainLabs/nitro)（`execution/gethexec/sequencer.go`、`arbnode/node.go`）、[Nitro releases](https://github.com/OffchainLabs/nitro/releases)、[Docker Hub](https://hub.docker.com/r/offchainlabs/nitro-node/tags)
- AWS：[EC2 us-east-2 价目表](https://pricing.us-east-1.amazonaws.com/offers/v1.0/aws/AmazonEC2/current/us-east-2/index.json)
- 第三方节点指南/快照：[QuickNode 全节点指南](https://www.quicknode.com/guides/robinhood/how-to-run-a-robinhood-chain-full-node)、[Titan](https://titandeployer.com/articles/how-to-run-a-robinhood-chain-node)、[PublicNode 快照](https://www.publicnode.com/snapshots)、[arbitrum-reth 基准](https://github.com/snakeeeeeeeee/arbitrum-reth)
- Chainstack：[Robinhood 文档](https://docs.chainstack.com/reference/robinhood-getting-started)、[Pricing](https://chainstack.com/pricing/)、[Dedicated 定价](https://chainstack.com/dedicated-node-rpc-pricing-2026/)、[迁移页](https://chainstack.com/migrate-robinhood-chain-rpc-to-chainstack/)、[Trader Node](https://docs.chainstack.com/docs/trader-node)、[feed 解码仓库](https://github.com/chainstacklabs/robinhood-chain-sequencer-feed)
- BlockRazor：[Robinhood feed 总览](https://docs.blockrazor.io/streams/node-stream/robinhood-chain)、[Node-required](https://docs.blockrazor.io/streams/node-stream/robinhood-chain/sequencer-feed)、[Ultra](https://docs.blockrazor.io/streams/node-stream/robinhood-chain/sequencer-feed-ultra)、[Direct](https://docs.blockrazor.io/streams/node-stream/robinhood-chain/direct-sequencer-feed)、[Direct Ultra](https://docs.blockrazor.io/streams/node-stream/robinhood-chain/direct-sequencer-feed-ultra)、[发送](https://docs.blockrazor.io/transaction-submission/transaction-sending/robinhood-chain)、[基准工具](https://github.com/BlockRazorinc/robinhood-feed-speed)
- Eira：[官网](https://eiranodes.dev/)、[基准](https://eiranodes.dev/docs/benchmarks)、[robinhood-feed-bench](https://github.com/qskateboard/robinhood-feed-bench)
- 解码库：[groovg Rust](https://github.com/groovg/ultrafast-robinhood-sequencer-feed)、[nmime Go](https://github.com/nmime/rbh-parser-sdk)
- 其它 RPC：[Dwellir](https://www.dwellir.com/blog/robinhood-chain-defi-data)、[Dwellir 对比](https://www.dwellir.com/blog/best-robinhood-chain-rpc-providers)、[OrbitFlare](https://orbitflare.com/products/robinhood-chain-rpcs)、[QuickNode](https://www.quicknode.com/chains/robinhood)、[Alchemy](https://www.alchemy.com/rpc/robinhood)、[Glassnode latency](https://latency.glassnode.com/robinhood)
