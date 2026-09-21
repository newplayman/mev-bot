# RH ATOMIC_TURNOVER_SHADOW
# 开发与验收规格 v1.1（合订本）

**2026-09-21｜多 RPC 池 · Rust · SQLite · 只读面板 · 代码骨架**

本版在原 v1.0 手册上扩展。完整源码、SQL、配置、测试和面板预览位于配套 ZIP；本合订本供直接审阅与交给开发 Agent。

**交付状态：规格与代码骨架已提供；Rust 未编译，35 项 Rust 测试未执行。实际通过的离线检查为 38 项文件/SQL/配置契约、8 项预算算式和 9 项静态网页检查。尚无完整 Feed/AMM/Hook/经济回放引擎，未启动七日市场采集。**

所有 MUST/验收指标表示开发目标，不表示当前骨架全部实现。真实交易、签名、广播与付费默认禁止。合成面板不是市场行情或收益。

## 本合订本目录

1. 开发规格（含多 RPC §19、技术栈 §20、面板 §21）
2. 验收规格（含新增多 RPC 与工程验收矩阵）
3. Rust 与数据库技术规范
4. 面板与只读 API 规格
5. 代码实施矩阵与已知缺口
6. 开发 Agent 任务书
7. 来源与限制

原文术语、经济与证据门禁保留；v1.1 新增与更正项在正文及 CHANGELOG 中标注。预算按各服务商原生单位核算，同账户多个 Key 不复制额度；“多个源返回同一块”不等于共识证明。


---

<!-- 01_DEVELOPMENT_SPEC_CN.md -->

# RH ATOMIC_TURNOVER_SHADOW：开发规格 v1.1

**文档日期：2026-09-21｜研究链：Robinhood Chain mainnet，chainId 4663｜观察期：连续 168 小时。**

**交付性质：更新后的开发/验收规格与 Rust 代码骨架；骨架未在本交付环境编译，不是完整探测器、已启动任务或收益报告。**

**版本范围：以用户提供的 v1.0 原件为基线，保留经济目标及证据门禁；本版新增多 RPC、Rust 技术规范、数据库和只读面板。原件保存在 `baseline/v1.0_original_CN.md`，差异见 `CHANGELOG_CN.md`。**

## 阅读顺序与实施状态

01 开发规格 → 02 验收规格 → 05 Rust/数据库规范 → 06 面板/API规范 → 07 骨架实施矩阵 → 03 Agent任务书。下文 MUST 是最终目标，不代表骨架已实现。`rust/` 只覆盖基础设施核心片段、离线 Demo 与有限链身份预检；正式 `collect/replay/registry` 尚未实现且返回非零退出码。

**本版两条重要更正**：此前聊天把 Alchemy 普通 WS 费用改为 `0.0002 CU/byte` 是错误；本次官方表仍为 `0.04`，v1.0 原件中的该值保留。此前“2–3 个免费 key 足够”的说法只可作为接入候选，不能作为预算/能力通过证据。[S07、S18]

“多来源返回同一哈希”只记 `RPC_AGREEMENT`，不是共识或最终性证明。也不能将不同服务商的 CU 相加，或通过多个同账户 Key 复制免费额度。

## 0. 执行摘要与本次必要修正

目标是用尽量少的基础设施投入，判断 RH 是否存在适合小资金反复使用的、**同一笔 EVM 交易中回到同一种工作资产**的兑换闭环。研究对象包括 Uniswap V3/V4、Fables、RamsesX 的已核实且可组合池，不做长期 LP、不等待方向性反弹、不做跨链/交易所对冲，不把闪电贷和返佣当作默认收益。

上一轮“免费 RPC + 全链所有池 + 毫秒级真实可执行利润曲线”的描述条件不足。本规格将其纠正为三个独立目标：

1. **目录覆盖目标**：对四个指定协议/品牌查清实际部署和池身份；能证明全量才报告全量。
2. **经济状态回放目标**：对已验证模型、状态连续的池，计算固定路径与固定投入额在不同后续状态的剩余价差。
3. **实时可用性目标**：记录成都运行环境实际拿到完整状态的时间，不把后来补到的数据提前用于决策，不把回放利润当成实盘收入。

免费方案先验证可行性和有限范围，不承诺全覆盖。完整 7 日目标需要在 P0 后由数据量、RPC 产品限制和预算共同决定。**降采样、缩小池范围或改用付费数据源，必须显式记录范围变化；不得仍称“全 RH 覆盖”。**

系统工程通过与策略经济性通过分别验收。正确得出 `NO_EDGE_IN_OBSERVED_SCOPE` 或 `INSUFFICIENT_EVIDENCE`，也是有效研究结果。

## 1. 已核实事实、工程设计和待实测事项

### 1.1 已核实的外部事实

| 项目 | 文档事实及应用边界 | 来源 |
|---|---|---|
| RH 接入 | 官方公开主网 RPC、Sequencer Feed；推荐 Alchemy。公共端点限流且不建议用于生产。 | S01、S12 |
| 排序 | RH 官方说明使用按抵达排序器先后排序的 FCFS；不能用更高费用越过已经排队的交易。 | S02 |
| Feed | Nitro 标准 Feed 是带序号的消息流，需要解析交易；不是池报价 API。Arbitrum 当前文档将标准 Feed 与逐交易 Fast Feed 区分。RH 的具体帧结构、批次和发布粒度必须实测。 | S03 |
| 免费配额 | Alchemy 当前定价为每月 30M CU；当前定价/新支持页为 500 CU/s，旧参考页仍写 300。以账户实际限制为准，默认限流保守设置。 | S04、S05、S06 |
| RPC 计费 | 当前成本表：eth_call 26 CU；eth_getLogs 60 CU；普通 EVM 订阅 0.04 CU/byte；JSON-RPC batch 按子调用计费。各 API 的 CU 与 throughput CU 不一定相同。 | S07 |
| 免费日志范围 | Alchemy RH 主网免费档 eth_getLogs 一次最多 10 个区块；PAYG 解除这一档范围限制，仍有响应大小/执行资源限制。 | S08 |
| Gas | RH 以 ETH 支付；费用含 L2 执行和 L1 数据部分。RH 标准估算已包含两部分，不能再次重复加一遍。 | S09 |
| 时间/块号 | 合约内 block.number 与 Feed header.blockNumber 不能直接当作 RH L2 高精度时钟/块号；使用正确的 L2 块号字段与本地接收时钟。 | S03、S10 |
| Uniswap 部署 | 官方提供 deployments.json，可按 chainId 4663 筛选。地址表仍需与实际链上代码核验。 | S11 |
| Fables | 官方站点自述为基于 Uniswap v4 Hook 的交易所；不能默认与所有“Uniswap V4”记录是互不重叠的资金池。具体 Hook 与部署需继续验证。 | S13 |
| RamsesX | 官方当前文档存在多种池模型和动态费用；本次未完成 RH 全部部署地址/代码的独立链上核验。 | S14 |

以上不是实测节点结果。本次没有使用你的 Alchemy key，没有访问办公室主机，没有测得成都 RTT、Feed 字节速率、全链池数或任何真实套利收入。

### 1.2 不作为开发输入的旧推断

不要把上一轮提到的链级成交量、TVL、各品牌成交量、所谓“每天几十个机会”、RH 机房所在地、100ms 区块间隔，写死成程序事实。需要的数据由本次采集生成；100ms 仅在本规格的成本算例中作为明确假设。

不要沿用其他链的 Factory、PoolManager、Multicall3、费用参数或 Feed sequence→L2 block 映射。不要把 Arbitrum One 的付费 Fast Feed 能力自动赋给 RH。

## 2. 产品范围与禁止事项

### 2.1 必做

- 官方 Feed 只读接收、解码、连续性与时钟记录。
- 真实部署清单、资产身份、池身份、协议版本及可组合性验证。
- 受预算约束的日志采集、状态快照、事件驱动更新、回滚和缺口管理。
- 两跳/三跳同链闭环，本地整数精确报价，候选级完整调用路径验证。
- `0 / +50 / +100 / +250 / +500 / +1000ms` 的双口径曲线；证据不够时返回空值及原因。
- 同一模拟资本的互斥使用、机会去重、资金释放延迟场景、日周转与闲置比例。
- 168 小时壁钟观察、原始证据、可重复离线报告和独立验收。

### 2.2 明确不做

- 钱包导入、签名、主网/测试网广播、合约部署、授权、真实交易。
- 狭义 sandwich、抢在目标用户前面的 JIT、长期挂 LP、方向性接刀。
- 自动升级 Alchemy 付费、购买机器、申请新 API key、多账户/IP 轮换绕限流。
- 第一版集成多链、CEX、perp、跨链桥、外部 RFQ/白名单订单、闪电贷。
- 为了制造收益，把 USDG/USDC 当成同一个资产，或把不同发行人的同名 Stock Token 合并。

所有新模块默认 `READONLY`；模型验证之后才进入隔离 `SHADOW`。`LIVE` 不存在于本探测器的运行模式中。

## 3. 两种资源方案与启动决策

### 3.1 FREE_MULTIPROVIDER_BOUNDED：默认、零新增服务费

使用官方 Feed + 已有授权的多个独立服务商只读端点。建议配置 1 个 Alchemy、1 个 dRPC、1 个经预检的 Quicknode；Chainstack 仅作为待核实 RH 支持和套餐能力的可选项。默认禁用所有真实端点，用户在自己的主机写入环境变量、核验套餐并授权预检后启用。不得默认所有产品免费档均支持 RH archive/WSS/trace。

同一个服务商/账户下多个 Key 共享 `quota_account_id`；独立服务商各有原生计量单位、周期、余额与限流域。Key 个数不是验收指标。两家服务商可能共用底层节点，核验时还要记录 `failure_domain_id`。官方公共 RPC 只作低频辅助，不是无限量兜底。

初始目录目标为四个指定协议的已核实部署。高频状态集先以 **4–12 个去重后的池**作为候选规模，再由订阅字节量和状态依赖决定实际范围。没有可靠 7 日投影前，不允许直接扩到上百池。

主要状态入口可采用地址/topic 精确过滤的日志 WS；主网全头订阅、全链 logs、全链 pending 订阅默认关闭。Feed 自身无 Alchemy CU，但全链数据有网络、CPU、存储成本。

**下表仅是 Alchemy 单一账户分配情景，不是跨服务商的总预算。多源方案为每个账户独立建立向量预算。**

| 用途 | 7 日内部 Alchemy CU 上限（设计值） |
|---|---:|
| Bootstrap / 地址与初始状态 | 1,000,000 |
| 精选池日志订阅 | 12,000,000（按当前价约 300MB 计费字节） |
| 快照与完整性核对 | 2,000,000 |
| 候选完整调用校验 | 2,000,000 |
| 断线补日志 | 1,000,000 |
| Gas / 元数据 / 探针 | 500,000 |
| 预留 | 1,500,000 |
| 合计 | **20,000,000** |

该配额是程序的停止上限，不是已证明足够的用量。30M 免费额度按账户/月共享，不能默认本任务能独占。配置必须填写账户剩余配额及其他应用预留，实际任务预算取三者中的最小值；未知时只允许运行小额预检。

若 4–12 池都超预算，先输出成本证据和 `FREE_TIER_SCOPE_LIMIT`。只能按预注册规则缩小范围，结果明确为部分覆盖；不得把被排除的高活跃池当作没有套利。

### 3.2 CAPPED_PROVIDER_REPLAY：另行授权后才可启用

官方 Feed 仍持续接收；大范围事件数据改为**合并地址/topic 的历史日志批读 + 本地重放**，避免全池 WS 字节费用和逐池轮询。因 PAYG 日志查询范围与免费档不同，大窗口批读可能反而更省总 CU。

示例：两组日志过滤器，每组每 6 秒读一次，假设每次均无需拆页、无需重试：

`604800 / 6 × 2 × 60 = 12,096,000 CU / 7 days`。

加上启动、快照、候选验证、费用估计及重试，先以 **20M CU 总上限**规划。按当前 $0.525/M CU 计，20M CU 为 **$10.50 服务用量费**；建议另设 $20 外部费用硬上限，但这不表示可以自动花到 $20。税费、其他产品、已有账户用量另算；PAYG 不应擅自扣除“免费 30M”。[S04、S07、S08]

该成本示例的前提必须验证：过滤器能在目标区间完成、响应不超限、动态池不要求高频额外状态、RPC 无大量错误。若多分片、100 个 Hook 依赖或更广覆盖提高成本，程序按实测预测，不坚持宣传示例金额。

**6 秒补一次日志不能变成“6 秒前已经知道池状态”。** 该入口适合完整回放；实时可执行性另用少量精测流或未来完整节点验证。

### 3.3 免费配额为什么不等于免费全链

下面均为成本算例，非 RH 实测速率：

- 100 池每秒各 eth_call 一次：`100 × 604800 × 26 = 1,572,480,000 CU`。
- 假定链每秒 10 块、免费每次最多 10 块，仅一个无缺口日志过滤器：`604800 × 10 / 10 × 60 = 36,288,000 CU`。尚未计算第二组过滤器和其他调用。
- 30M CU 按 0.04 CU/byte，理论仅够 `750,000,000` 计费字节；不等于 750MB 原始压缩文件，更不包含其他 RPC。
- HTTP JSON-RPC batch 只减少网络往返，不减少子调用 CU。链上 multicall 可以改变调用形状，但必须先验证部署与资源限制，不是无上限免费计算。

因此，**先免费预检；能覆盖就免费跑，不能覆盖就明确限定范围或申请小额封顶 RPC；不能用“免费方案”名义偷换完整度。**

## 4. 运行环境

### 4.1 建议配置——不是全节点要求

| 用途 | 建议资源（待探针校准） |
|---|---|
| 仅 Feed 观察/网络比较 | 2 CPU 核、4–8GB RAM、至少 30GB 可用 SSD，保留精简记录 |
| 免费有限范围主机 | 4 个现代 CPU 核、8–16GB RAM、100GB 以上可用 SSD |
| 7 日回放/32–64 池受控全集合 | 8 个现代 CPU 核、16–32GB RAM、200–500GB 可用本地 NVMe |
| 操作系统 | Ubuntu 24.04 LTS 优先；Linux x86_64/arm64 依赖构建验证后均可 |
| 软件 | 现有研究项目运行环境；Feed 解码采用与 RH Nitro 兼容的固定版本；Rust 2024 + Tokio；SQLx + 本地 SQLite WAL；压缩 NDJSON/Parquet 证据；Axum 只读面板（详见 §20） |
| 不需要 | GPU、验证者质押、ETH gas 本金、真实钱包、完整 RH/L1/Beacon 节点 |

这些是本探测器的工程预算，不是协议最低配置。RH 官方全节点是另一量级：8+ CPU、64GB RAM（推荐128GB）、数 TB NVMe，并依赖 L1 execution/beacon 接入。[S15]

### 4.2 对你的设备的安排

首轮主要经济观测和时钟必须在**成都办公室目标服务器**产生，才能回答成都环境是否够用。大阪 300U 或既有海外 VPS 可作为可选的第二 Feed 观察点，先只记录相同消息首次接收时间，不复制整套 RPC 消耗。

大阪设备不默认承担全部重放和大量并发模拟；成都服务器具体 CPU、内存、可用盘和数据速率尚未实测。现有服务保持原状，新目录、新用户、新 systemd 单元，禁止占满 /tmp、重启现有交易/研究服务或改全局代理配置。

不要只在海外跑出漂亮时序后声称成都可执行。也不要把“海外转发器收到成都信号后快速发送”等同于海外完整本地热路径：成都的发现、模拟和跨境传输时间仍存在。

### 4.3 磁盘与带宽算式

预检输出 `feed_wire_bytes/s`、`feed_decoded_bytes/s`、`compressed_retained_bytes/s`、P95/P99、最大帧、磁盘写速率、decoder lag。

- 总传输量：`平均 wire B/s × 604800`。
- 保留数据：`平均压缩保留 B/s × 604800 × 1.3 + checkpoints + RPC evidence`。
- 举例：持续保留 100KB/s 约 60.48GB/周；1MB/s 约 604.8GB/周。均为十进制单位，未加安全空间。

完整 Feed raw body 可以采用有界滚动保留，但**7 日全部序号/接收时间/摘要、所用状态日志、决策依赖、检查点和机会证据不得丢失**。报告必须注明 `raw_retention=full|scoped`，不能在仅保留相关交易时声称全链 raw 完整。

## 5. 项目接入与模块划分

先执行 `P0_EXISTING_CODE_MAP`：在用户指定的真实仓库/分支只读检查运行入口、锁文件、数据模型、已有 ABI、模拟器和账本。**不根据旧 PRD 或聊天推断当前代码已经实现。**

当前附带旧 PRD 中可复用的设计思想包括数据连接、状态存储、仿真和对账；其传统 `当前价 ±σ` LP 策略和交易执行/签名组件不进入本探测器。依用户本次要求，新探测器采用独立 Rust crate，不改写/替换旧 Python、Go 研究管线。旧组件只有经输入输出证据和测试确认后才复用。Nitro 若需官方 Go 解码器，可作为固定版本 sidecar，经本地 Unix socket/文件与 Rust 交互；不能为了“全 Rust”猜测 Feed 格式。具体源文件和已实现范围见代码骨架矩阵。

建议独立目录（逻辑路径，不是声称已有代码）：

```text
research/rh_atomic_turnover/
  collector/       # feed + clock + raw recorder
  rpc/             # method allowlist + quota governor + evidence cache
  registry/        # deployment/token/pool/adapter manifests
  state/           # snapshots, event application, watermarks, rollback
  adapters/        # v3, v4_plain, hook-specific, ramses-specific
  search/          # 2/3-hop cycle generation, size solver, dedupe
  simulate/        # fixed-state full-route call harness
  replay/          # feed-aligned and available-information clocks
  capital/         # single-capital scheduler and scenario accounting
  report/          # immutable outputs and final verdict
  tests/ fixtures/ config/ docs/
```

第一版不新增 Kubernetes、Kafka、多机任务平台或交易风控后台。采集与分析两个独立进程即可：分析宕机不能阻塞 Feed 落盘，查询任务不能挤占关键日志写入。

## 6. P0：部署、账户能力和成本预检

正式 168 小时前完成一个有界预检，建议观察 30–60 分钟；这是测试窗口设计，不是承诺开发耗时。遇到未知依赖可返回阻塞，不得反复无限取证。

必须输出：

- `CHAIN_MANIFEST.json`：chainId、RPC 主网身份、读取时块号/哈希、Feed schema/version、Nitro chain config 来源和哈希。
- `VENUE_REGISTRY.json`：四个品牌的部署证据与 `VERIFIED / UNVERIFIED / UNSUPPORTED` 状态。
- `RPC_CAPABILITIES.json`：实际计划、剩余 CU、日志最大块范围/响应范围、WS address/topic 过滤、historical block read、state override/模拟方法支持情况。
- `COST_FORECAST.json`：实际字节与调用量预测、免费范围、完整目标缺口、7 日硬上限。
- `ENVIRONMENT_REPORT.json`：CPU、RAM、可用盘、校时误差、网络失败/超时、p50/p95/p99、磁盘预测。

付费/账户用量可由用户控制台提供，代码不要求读取账单账号凭据。API key 只经用户在主机上设置的环境变量或权限 600 的配置提供，永不进入报告和版本库。

所有 RPC 能力检测使用只读方法，单个问题最多三次退避重试。Alchemy RH 免费档 `eth_getLogs` 查询始终 `toBlock-fromBlock+1 <= 10`；其他服务商按各自已核实上限；范围扩张不得用免费账号反复撞限流。公共 RPC 未公布的限制记为 `UNKNOWN`，不等于无限。

P0 的合法出口：`READY_FREE_SCOPED`、`READY_AUTHORIZED_CAPPED_REPLAY`、`BLOCKED_ACCESS`、`BLOCKED_BUDGET`、`BLOCKED_DEPLOYMENT_EVIDENCE`。没有 key 可以先测官方 Feed，但不能给完整经济实验打 READY。

## 7. 部署与资产注册表

### 7.1 协议身份不是网页品牌

每个 pool 使用唯一的底层身份：

- V3：`chainId + pool_address`，并绑定 factory、token0/1、fee/tickSpacing、codehash。
- V4：`chainId + PoolManager + poolId`，完整保存 PoolKey 的两币、fee、tickSpacing、hooks。
- Ramses：按实际版本的地址/池键定义；未经验证不能套标准 Uniswap 数学。
- Fables：先证明 Hook、PoolManager、PoolKey 的关系，再归到对应 V4 pool。品牌可多标签，但同一 liquidity domain 只计一次。

同一个 PoolManager 下不同 poolId 可以是不同池；不同网页指向同一 poolId 不是不同池。共享库存的路由或协议要额外建立 `liquidity_domain_id` 冲突关系。

### 7.2 来源要求

从官方部署文档/机器可读目录取得候选，保存内容哈希与抓取时间；随后同链 `eth_getCode`、只读 getter、初始化事件和 ABI 对齐。Proxy 需固定 implementation 及检查点，变化时相关模型立即过期。

四个指定品牌都必须产生一条最终覆盖记录。找不到 RamsesX RH 官方地址时，应记 `UNVERIFIED_DEPLOYMENT` 并保留证据，禁止抄 Arbitrum/HyperEVM 地址来“完成接入”。

### 7.3 资产身份与工作资本

TokenId=`4663:lowercase_contract_address`；native ETH 单独类型。symbol 仅用于显示，不参加相等判断。

工作资本默认从已经验证、存在实际闭环的稳定币中选**一种**。USDG 与 USDC 的独立模拟账户是不同实验，不得让同一 500 单位本金同时出现在两个账户。跨稳定币的路径必须在同一交易中兑换回起始资产。

Stock Token 必须核实发行人、registry、单位/乘数及相关变更；oracle 只用于异常检测或资产标价，不能充当卖出腿。税币、rebase、未知转账规则、hook 依赖不全，先从可执行集合剔除。

### 7.4 覆盖范围

分别报告 `catalogued`、`deployment_verified`、`model_supported`、`state_complete`、`quote_verified`、`atomic_call_verified` 的池数和按协议的分母。

若全目录分母未知，报告 unknown，不得输出 100%。目录/新池发现可以较慢；精测池范围必须在正式 run 前冻结。正式 run 内新池进入独立 new-pool cohort，完成快照后才有研究资格，不回填成自发现时就可交易。

## 8. Feed 采集与时钟

每条原始消息至少记录：run_id、collector_id、boot_id、schema_version、recv_wall_utc_ns、recv_monotonic_ns、frame_hash、feed_sequence、payload 类型、字节量、解码状态、连接代次、重连原因。

必须使用 Nitro 对应版本的已知解析实现或经固定 fixtures 核验的等价实现。支持的批次/交易类型明确列举；未知类型不静默丢弃，记录后等待 RPC 对齐。不可仅检查最外层 `to` 地址就判定未涉及某池，内部路由和 multicall 可能触及它。

Feed 是全链流，不能假装像 `eth_subscribe logs` 那样在官方服务器按池过滤。接收后本地筛选，并把上行/下行、解压和队列延迟纳入预算。

Feed 序号连续性不等于交易全部成功；失败交易在经济状态中不应用 swap。`header.blockNumber` 是 L1 字段，不能直接写入 L2 状态版本。[S03]

P0 至少抽样 100 条可映射消息，验证 sequence 与实际 L2 块/交易序列映射。不得照搬 Arbitrum One genesis 偏移。TLS/Feed 签名能力分开记录；未验证签名不能写 `signature_verified=true`。

同机延迟用 monotonic 时钟。跨机比较必须携带 clock offset 与不确定度；重启前后 monotonic 不能直接相减。校时不确定度大于目标 horizon 的 1/5 时，该跨机精度结论降级。

## 9. RPC 限额控制与采样

所有外部读取通过唯一 governor；禁止各 adapter 自建裸 HTTP 绕开计数。

记录 method、params_hash（敏感值脱敏）、目标 blockHash、request/response 时间、计费字节、估计 CU/CUP、重试次数、状态码、证据路径。服务端实际计量与本地估算有差异时，以控制台/可读用量证据校准，不能宣称本地估算即账单。

缓存键至少为 `(chainId, blockHash, method, canonical_params)`；`latest` 响应不能进入不可变缓存。同一个 block 的多个路径共用状态，不对每个机会的 5 个 horizon 再各打 RPC。

安全阈值建议：70% 预算预警；85% 停止低优先级新增样本；95% 只保关键修复/封存；100% 停止收费数据源，输出 `STOPPED_BUDGET`。WS 可能存在关闭前在途消息，预算必须留余量，不能用超限之后断连来声称绝不超账单。

Alchemy 的初始吞吐可保守设为 200 throughput CU/s，且不得超过实际账号限制的 80%；不同服务商必须用自己的限流单位，高 throughput CU 的方法需单独调度，不可只根据月度 CU 调度。

每个服务商、账户套餐、方法分别实现块跨度/结果数/正文大小上限；免费与付费规则不混用。公共 RPC 建议初始不超过 0.2 请求/秒、突发最多1；这只是本实验自限，不是官方承诺额度。429/403 不轮换出口绕限制，尊重 retry-after；持续失败进入断路器。

预检后生成“满足完整范围所需用量”和“预算内可覆盖范围”两张表。免费筛掉热门池的选择偏差必须随结果披露。

## 10. 状态重建与完整性

### 10.1 一致前置状态

一次路线报价的所有池必须属于同一条 canonical 链的同一已知完整前缀。允许池最后变动发生于较早块，但必须证明从该块到当前 watermark 没有遗漏会改变模型的事件。

不能组合 A池最新数据、B池2秒前数据、C池下一块回填数据来制造价差。

### 10.2 V3

保存 sqrtPriceX96、tick、active liquidity、fee/tickSpacing、所需 tick bitmap 与初始化 tick 的 liquidityGross/liquidityNet。快照固定同一个 blockHash，边读边来的日志先缓冲，快照完成后按 `(blockNumber, transactionIndex, logIndex)` 顺序应用。

Swap 更新价格、tick、活跃流动性；Mint/Burn 更新区间和 tick。不能只有 Swap 事件就假设 tick 分布永远不变。

第一版不必读取全价格域全部 tick，但必须知道已覆盖边界。假设交易将越出已验证 tick 范围时，返回 `STATE_RANGE_INCOMPLETE`；不能把未知下一 tick 当作没有流动性。异步扩充不得回填到过去的实时决策时间。

### 10.3 V4/Fables/Ramses

V4 plain 只接经过核实的标准规则。未知 beforeSwap/afterSwap、自定义会计、动态 fee、时间/预言机依赖不能只套 V3 数学。对每个 Hook 建立 adapter fingerprint 和 dependency manifest。

Ramses 的不同版本单独指纹；动态费用、router 限制、access control、共享库存、回调语义均须验证。品牌有入口不等于普通用户可以对每一池做原子跨池套利。

Unknown adapter 仍参与目录统计，但经济结论为 null，而不是 fee=0、可成交=true。

### 10.4 完整前缀、缺口和回滚

维护 `feed_sequence_watermark`、`logs_complete_through`、`state_complete_through`、`dependency_complete_through`、`knowledge_available_at`。

某地址没有 Swap 不表示该查询窗口完整；只有对应过滤器范围已成功完成、没有缺页/错误、代码依赖稳定时才推进 watermark。通过随机 receipt/state 核对检验 provider 完整性，不把普通 RPC 响应叫作密码学完备性证明。

检测重组/冲突哈希后回退检查点，撤销受影响样本，保留撤销原因。断线补到的数据可以修复经济历史，不能修复原来已经错过的实时可见性。

## 11. 本地路径搜索与规模优化

图节点是 TokenId，边是实际池的带数量报价函数。路由可以经过不同品牌，也可以是同协议不同真实池；唯一必要条件是存在不同流动性状态和同交易可组合性。

第一版搜索两个或三个 swap 的闭环，起终点为相同 TokenId；不重复使用同一 pool/liquidity domain，不跨链，不跨账户，不预设无限借款。

便宜的现货价/边际报价只用于筛选。候选必须按实际输入依次更新池状态，考虑 fee、tick crossing、输入输出整数舍入和价格边界。

规模网格建议为 25/50/100/200/300/500/1000 工作资产单位，但不得超过该实验的模拟本金上限。网格是不同 what-if 情景，不是可同时相加的利润。只在 t0 已知状态上做有界规模搜索；目标 horizon 固定原路线和原投入。

若 quote 依赖 msg.sender、tx.origin、hookData、router、权限或临时存储，传入实际拟用路径上下文；直接 EOA 报价成功不能证明任意执行合约也能成功。

## 12. 三级经济证据

- **Q：数学报价**。精确池模型得出的闭环价差，尚未证明完整调用可执行。
- **E：完整调用模拟**。在固定前置状态中模拟全部腿、回调、资金流，起终资产闭合；不是只把几份 quoter 输出拼接。
- **A：条件可执行研究样本**。在 E 基础上，t0 信息实际可用、成本有界、范围与时序合格；仍没有主网纳入证明。

任何等级都不是 live fill。仅 Q 不得进入“可执行机会数”，仅 A 不得进入“已获利金额”。

完整调用模拟可用固定状态的 provider 模拟能力或本地 fork/harness；所有测试均无真实签名/广播。本地 EVM 对 RH 预编译、ArbOS、L1 数据费或特殊合约语义不等价时明确列出，不能把 Anvil 成功自动等同 RH 成功。

本轮不要求部署套利合约。拟用执行代码只存在本地测试/支持的 state-override 调用中；provider 不支持该验证时，样本最高为 Q，并记录 `ATOMIC_EXECUTION_UNVERIFIED`。

## 13. 两套利润衰减曲线，严禁混合

### 13.1 R 曲线：RETROSPECTIVE_FEED_ALIGNED

回答：“在观察到的后续完整链状态中，这条闭环价差能存活多久？”

经济状态可以在稍后由完整日志重建，然后对应到本机保存的完整 Feed 消息/块接收时间。此时 t0 是**事后对齐的 Feed 接收时点**，不是当时已经拥有完整报价状态。

仅使用完整可映射块/消息边界，不能把同一已发布块的中间 tx prefix 当作后来发送的交易还能插入的位置。标准 Feed 的实际发布批次决定分辨率；无法定位到50ms，不得输出虚假的50ms精度。

### 13.2 C 曲线：CAUSAL_AVAILABLE_INFORMATION

回答：“在我们当时真正具备足够信息、算完并具备决策条件之后，这条固定路线还能剩多少价差？”

`t0 = max(必要数据实际收到, 快照/日志验证完成, 计算完成)`。必要数据还没收到就不得产生 A 级候选。每个 horizon 只能使用该时点前已经可用的完整状态；若仍只有陈旧状态、存在未知前缀，结果是 null/不可判定，而不是把旧利润平移过去。

若要评价按该时点发送后的经济结果，另列 `arrival/inclusion scenario`，用明确的发送与排序假设评估。HTTP ping/read RTT 不是交易纳入延迟，不得转成“实测成功率”。

### 13.3 每个 horizon 的必需字段

`horizon_ms / target_time / actual_state_time / state_age / source_resolution / timing_uncertainty / selected_state_hash / amount_in / amount_out / gas_estimate / profit_lower / profit_upper / evidence_grade / status / reason`。

固定输出 t0 基线及五个延迟 horizon，共六个点，但允许状态为：

`OBSERVED`、`BLOCK_DISCRETE`、`COALESCED`、`INSUFFICIENT_TIME_RESOLUTION`、`STATE_GAP`、`STALE_KNOWLEDGE`、`HOOK_UNMODELED`、`COST_UNKNOWN`、`INCLUSION_UNKNOWN`。

没有新块与丢了更新不是一回事。只有证明目标时点对应的相关状态前缀完整时，才允许在块间沿用状态；否则不填充。不做线性插值。

“到 h 时仍为正”与“从 t0 到 h 一直为正”分别报告；中间死掉再回来不能算连续存活。对于区间删失/缺口，报告可判定分母和上下界，不把 unknown 计为0或正值。

## 14. 成本与条件净收益

闭环全部回到工作币 B：

`gross_B = final_B - initial_B`。

如果完整模拟已包含各 swap fee，不能再次减 swap fee。Gas 用 ETH 单独计，并按当时有来源且保守的 ETH/B 兑换口径转换。

`conditional_net_B = gross_B - total_gas_B - external_execution_cost_B`。

`total_gas_B` 必须说明是“RH RPC 已含 L1 数据费的总估计”，还是“本地 L2 执行 + 独立 L1 数据费估计”；两种口径不能叠加。[S09]

免费 RPC 不等于 gas=0。不能默认为0的字段：未知动态费、未知 L1 数据费、未知税率、未知失败费用、未知权限/回调成本。

无实际广播时，p_success 不能从“报价为正比例”反推。只可给显式的敏感性分析：

`EV_scenario = p × profit_on_success - (1-p) × failure_cost - infra_allocated_cost`。

p 和 failure_cost 都必须标 `ASSUMED` 或有独立证据；p=1 情景是上界情景，不能作主结论。RPC/服务器属于基础设施开销，按观察期分别展示，不能仅平均摊在成功样本上隐藏空转成本。

## 15. 同一资金高周转：正确的仿真账本

### 15.1 三个统计层不能混为一谈

1. `candidate_episodes`：市场出现了多少个去重的价差窗口。
2. `single_capital_schedule`：在明确延迟、互斥和资金释放规则下，一笔模拟资本能选择其中多少次。
3. `live_fills`：本研究恒为0；不能把前两层改名为成交。

### 15.2 去重和竞争域

同一池集合/方向/状态变化形成的连续窗口只生成一个 episode；50、100、250ms 的重复评估不是新机会。共享池或库存的不同路径归为冲突候选。

episode 关闭后只有经真实新状态/已预注册重置条件才能重新打开。不能每10ms在同一未变化报价上重复“赚0.3U”。样本冻结规则不允许事后调阈值挑赢家。

### 15.3 模拟本金与释放

默认示例资本500单位（不是用户实际余额），另列100/300/1000敏感性。一个账本同时最多一个 pending route；订单选中即占用所需本金及 gas 预留，完成/失败/超时模型触发后才释放。

释放时间至少包含生成决策、提交、排序/执行、回执可见及采用的确认规则。原子 EVM 执行不等于资本锁定时间0。默认分别报告1秒、3秒、10秒假设释放情景；均不是已测 RH 纳入时间。

### 15.4 防止忽略自己的市场影响

单笔模拟必须更新自身所有 swap 的池状态。连续机会若共享市场，不能每笔都从未被自己交易改变的历史基线重新开始并累加，称为真实收益。

第一版必须同时提供：

- 不相加的独立机会价差分布；
- 去重、单资本、冲突排斥的调度情景，并标注 `CANONICAL_REPLAY_SCENARIO_NOT_LIVE_PNL`；
- 自身影响未被连续重放验证的数量和金额占比。

只有在合格范围中能重执行后续真实交易输入、维护影子分支并处理因此改变的成交/回滚，才可提升连续策略结果的证据等级。不要将日志中的历史实际输出量直接当成影子分支的新输出量。

### 15.5 KPI

- `scheduled_turnover = Σ已调度闭环的起始投入 / 初始模拟资本`，每圈只计一次，非每条腿相加。
- `capital_utilization = ∫capital_locked(t)dt / (initial_capital × observed_wall_time)`。
- `time_to_flat`、`receipt_visibility_delay`、`idle_fraction`、`capital_conflict_skips`。
- 条件净利润与成本，按日/venue/资产/episode 分组。
- ROI 以完整观察壁钟时长衡量，包含没机会时的等待；不能只除以 EVM 执行的几毫秒制造天文年化。

## 16. 7 日运行计划与有限任务边界

P0、开发测试、限额校准不算进正式168小时。正式 run 开始写入 immutable manifest：开始 UTC、截止 UTC、collector 地点、账户资源配置摘要、代码/配置/ABI/源数据哈希、池范围、规模网格、阈值、随机种子。

正式阶段不因当天亏损、缺样本或数据少而滚动重置开始时间。宕机仍计入壁钟，报告有效覆盖时长；到期自动停止新观测、封存、离线报告。不得无限延长“凑够正样本”。最后不足 horizon 的候选右删失，不额外补成假数据。

允许在任意时点因安全、预算、磁盘、协议升级而停止；结论说明实际运行时长，不能将不足168小时写成7日实验完成。

每天输出数据质量、资源支出、覆盖变化及候选摘要。不是每天改参数。确需修复，创建新 segment；旧数据保留，两段不可冒充一个冻结样本。

## 17. 交付文件与报告内容

```text
reports/<run_id>/
  RUN_MANIFEST.json
  CHAIN_MANIFEST.json
  VENUE_REGISTRY.json
  RPC_CAPABILITIES.json
  ENVIRONMENT_REPORT.json
  COST_FORECAST.json / RPC_USAGE.json
  COVERAGE.json / GAPS.jsonl
  STATE_AUDIT.jsonl / SIMULATION_AUDIT.jsonl
  EPISODES.parquet / CURVES.parquet
  CAPITAL_SCHEDULE.parquet
  SUMMARY_CN.md
  FINAL_VERDICT.json
  SHA256SUMS
```

最终必须按四个品牌逐行回答：实际部署核验、真实独立池数、可用模型数、完整状态范围、各 horizon 可判定比例、候选数与去重数、完整调用验证数、条件利润及费用、资金占用和调度周转、未完成原因。

本版要求只读网页 Dashboard，但文件证据仍是权威来源。面板必须包括四类图表：R/C 分开的利润曲线、unknown/覆盖率、容量—净价差、单资本时序。实际图不得使用本规格中的假设算例代替观测。

## 18. 是否值得自建节点的决策

7 日不是稳定盈利证明。升级方向必须由缺口决定：

- 状态价差本来就不存在：不因接入慢而购买节点。
- 只有历史理想状态存在，实时入口明显太迟：优先小范围更及时状态源实测；不能直接把理想利润当节点收入。
- 费用/Hook/权限破坏闭环：修机制模型或停止该池，不升级硬件。
- 已有合格机会但 RPC 费用/调用量成为主要瓶颈：比较当期 provider 费用与节点电费、盘折旧、L1接入、维护、网络及同步费用。
- 主要问题为成都网络：节点在成都不会消除跨境传播，需独立验证执行位置或热路径位置。

`RECOMMEND_NODE_FEASIBILITY_STUDY` 只表示值得进一步评估，不自动部署、不交易。本探测器的最后一句应能明确回答：**我们观察到什么、当时能知道什么、完整闭环验证到哪一级、付出了多少、还缺什么。**


---


## 19. 多 RPC 池：按能力、配额和状态一致性调度

### 19.1 目标与边界

目标是把原 `RpcPool` 从健康 round-robin 思路提升为可审计的 **Capability / Quota / State-aware Router**。不是用不断换 Key 或 IP 规避额度、访问限制。HTTP 调用可以调度，WS 订阅必须保持连接黏性；官方 Feed 是独立信息源，不放进 JSON-RPC 轮转列表。

| 任务角色 | 候选来源 | 启用前必须证明 | 不能假定 |
|---|---|---|---|
| FEED_TIMING | 官方 RH Sequencer Feed | 格式/序号/L2 映射/本机时间 | 它提供完整池状态或未排序订单 |
| ARCHIVE_STATE | Alchemy，或实测可用的其他提供商 | 所需历史深度、合约非零状态、固定哈希调用 | 免费支持所有 debug/trace |
| BULK_LOGS | dRPC，或其他通过预检者 | 块跨度、结果上限、分页/超时、完整范围 | 大 CU 等于大日志请求必成功 |
| LIVE_LOGS | 任一家通过筛选 WS 测试者 | 地址/topic 过滤、按字节/事件计费、重连 | 三家同时全量订阅免费 |
| VERIFY | 不同 failure domain 的可用源 | 相同 anchor、独立请求、缓存旁路 | 品牌不同就是独立节点 |
| LOW_RATE_FALLBACK | RH 公共 RPC | 自限、退避、链身份 | 官方标签即最终性证明 |

当前 Alchemy 30M CU 为账户/月级别；dRPC 文档列 210M CU/30日但另有限速/方法/日志限制。它们属于不同单位，不能形成 `240M 通用 CU`。Quicknode RH 页面有免费入口，但额度、可用 archive 深度以实际账户为准。Chainstack 通用免费计划不等于本次已确认 RH 能力。[S18–S24]

### 19.2 三层资源身份

`provider_id` 标识商业来源；`endpoint_id` 标识 HTTP/WSS 接入；`quota_account_id + billing_period_id` 标识同一份预算。另设 `rate_scope_id`（账户/应用/IP）、`failure_domain_id`（底层节点/上游）、`pricing_snapshot_id`。

禁止以 API Key 为配额主键。一个账户两个 app Key：允许独立观测延迟，但共用同一预算和共享限流域。自建多机进程也共用预算；本版本先限定唯一 coordinator，其他进程必须请求它预留额度，不各自持有余额副本。

未核实的 failure domain 记 `UNKNOWN_CORRELATED`，不能算两份独立验证。多数票只能作故障诊断；冲突时降级/停用相关状态，不让 2:1 投票直接选“canonical”。继续对账 parentHash、Feed/L1 来源与最终确认标志。

### 19.3 能力不是一个布尔值

每条能力保存：`method / chain_id / block_depth / context / result_limit / verified_at / expires_at / evidence_id / status`。例如 `eth_call_latest`、`eth_call_historical`、`eip1898_blockhash`、`state_override`、`getLogs_10blocks`、`filtered_ws_logs`、`debug_traceCall` 是不同能力。

P0 只做小额、合法的探针：链身份；一个已知有非零状态的历史合约读取；同块两源对照；小窗口日志核对；精确过滤订阅与重连。不能凭请求返回200就算支持：`0x`、空日志、被忽略的 block 参数都可能是假成功。探针调用必须计费，未知能力 `UNKNOWN` 默认不可用于经济证据。

动态策略配置不能把 `UNKNOWN` 直接改为 `VERIFIED`。提升需要 evidence 文件和版本；证据过期、方案改变、错误激增后降级。

### 19.4 请求契约与快照会话

经济请求至少包含：

```json
{
  "request_id": "generated-at-runtime",
  "role": "ARCHIVE_STATE",
  "method": "eth_call",
  "chain_id": 4663,
  "anchor": {"block_number": 123, "block_hash": "0x<32-byte-hash>"},
  "required_capabilities": ["historical_state", "eip1898"],
  "context_hash": "hash-of-from-to-data-state-overrides",
  "deadline_monotonic_ns": "runtime-value",
  "exclude_failure_domains": [],
  "force_independent_verification": false,
  "max_attempts": 3
}
```

先建立 `SnapshotSession`，冻结锚点和依赖；不同端点必须服务相同状态。优先使用 EIP-1898 的 `blockHash` 与 `requireCanonical`。若提供商只能按 block number 读，则查询前后必须验证 number→hash 且结果标签为较弱证据；无法排除重组混读就拒绝该会话。不得悄悄退化到 `latest`。[S25]

缓存键包括链、哈希、方法、规范化参数、from、call context/state override 指纹。只有固定哈希结果可进入不可变缓存；`latest/pending` 不得缓存为永久状态。`eth_call` 的 state override、sender 和 hookData 不相同不能合并。并发相同请求可 singleflight，独立核验必须旁路共享缓存。

缓存回执保留原响应时间、验证完成时间、源与 evidence_id；再次读取只新增 `served_at`，不能把旧信息改成新观察。fallback 同样不能改写第一次失败的时间和成本。

### 19.5 调度顺序

先做硬过滤：只读白名单 → 正确链 → 所需能力有效 → 锚点一致 → 访问许可 → 预算 → 限流 → 熔断/完整性 → 请求截止时间。仅对通过者按角色优先、索引滞后、p95、错误率和原生额度压力排序。

不用把 ms、CU、百分比直接相加成一个无量纲错误的评分。第一版可以确定性的字典序选择；需要优化权重时预注册且分段记录。队列优先级：缺口修复/关键状态 > 时间轴/候选校验 > 小范围核验 > 大范围回填 > 目录扩展。冷数据不得饿死实时工作。

不对每次请求做三份竞速。默认关闭 hedged request；有限比例关键样本需要并发双源时，在发出前为每份调用分别预留额度。未返回的请求也可能计费，取消不是退款凭据。

### 19.6 限流、配额、持久化

为每个账户保存原生计量向量：`rpc_units / subscription_bytes_or_events / throughput_units / requests / concurrency`。账单单位使用整数 millionths，字节原始整数；不以浮点数决定停止。

1. 发送前在持久化账本中原子预留本次上界，成功后提交实际/估计值；在途计入余额。
2. 响应失败不自动退款；只有服务商规则或账单证据证明未收费才调整。
3. 崩溃重启后保留 reserved/uncertain，按保守已用处理；不能重置 spend=0。
4. 同一账户多个 key 共用账本。周期重置依据实际账期，不以新 run_id、日历月或重启代替。
5. 手工填的账户余量标 `USER_VERIFIED`，程序估算标 `ESTIMATED`；其他应用用量须预留并定期对账。
6. 429 按服务商实际限制层级冷却，支持 Retry-After 秒数/HTTP-date；同账户另一个 key 不得绕过。403/401 禁用该接入并报授权错误，不注册新号或换出口。
7. 异源免费 failover 仅限已授权源，也照各自规则计量；永久失败和不存在的历史状态不是不断重试的理由。

所有账户分别应用 70%预警、85%停低优先级、95%停止扩展并排空、100%拒绝新工作。此为内部任务预算，不是服务商侧硬账单保险；WS在途及其他应用存在外部用量，必须留余量。没有服务商硬 spending cap 证据时不得声称“绝不超账单”。

配额够不够的验收采用测得的请求混合与 WS 字节率投影，并保留至少30%运行余量。多 Key 不能补免费方案缺少的 Trace、历史保存范围或限流能力。若能力缺口影响E/A，结果降到Q/UNKNOWN而非强行通过。

### 19.7 WS 黏性与补洞

一组池/topic 指派一个主订阅；验证源只采小样本。断线保存最后完整 watermark，再连另一源并补 `(last_complete+1 … new_head)`，按 `(chain_id,block_hash,tx_hash,log_index)` 去重。`removed=true` 触发撤销。先缓冲实时消息、补齐窗口、去重，最后推进 complete watermark。

补到历史后可以修复R曲线，不能把C曲线的 gap 从时间轴中擦掉。停用高流量池必须分segment和记录选择偏差，面板显示“预算裁剪”而非“无机会”。

### 19.8 新增输出

`PROVIDER_REGISTRY.json`、`CAPABILITY_PROBES.jsonl`、`QUOTA_LEDGER.jsonl`、`PRICING_SNAPSHOT.json`、`RPC_REQUEST_AUDIT.jsonl`、`SOURCE_AGREEMENT.jsonl`、`RPC_FAILOVERS.jsonl`、`PROVIDER_ABLATION.json`。

provider ablation 只比较实际取得的数据/时间。自建节点尚未测得的延迟只能列假设场景，不画成“自建节点实际利润”。所有用途需要清楚区分 `SOURCE_DOC / USER_VERIFIED / MEASURED / ASSUMED / UNKNOWN`。

## 20. 技术栈与运行标准

新系统固定为 **Rust 2024 + Tokio + Axum + SQLx + 本地 SQLite WAL**。选 SQLite 是本次单机、有界实验的运维选择，不是宣称它适合无限规模；无需先部署 PostgreSQL/Redis/Kafka。证据批量归档为 NDJSON.zst，长期分析可转Parquet；骨架暂未实现这两个格式的导出，见实施矩阵。

面板只读本地库/本地快照，不直接调用 RPC，不因刷新页面放大CU。Axum提供只读HTTP，静态HTML/CSS/JS不依赖CDN。默认127.0.0.1；远程观看通过已有可信隧道或经配置鉴权的反向代理，不能直接暴露到公网。

SQLite 文件必须在本机SSD，不在NAS/SMB/NFS共享盘。单writer、WAL、busy timeout、外键、受控checkpoint、磁盘水位。2026年官方披露WAL-reset修复：正式运行须实际链接SQLite ≥3.51.3，或准确核实的3.44.6/3.50.7回移修复；不能只看系统sqlite3命令版本。[S26]

本包Rust使用SQLx 0.8.6和Axum 0.8.9作为源码API基线，其余依赖为bootstrap版本范围；**未编译、无伪造Cargo.lock**。开发者先解析、审查依赖、测试并保存lock和精确toolchain，再进入正式验收。若SQLx的SQLite依赖未包含上述修复，必须更新驱动/安全链接后验证，不能以能启动替代版本门禁。

详细数据表、线程/进程、API、代码规范见05、06文档。此决定仅适用于新探测器，不是授权重写既有LP主仓库。

## 21. 只读面板与研究结论

必备视图：运行与安全、RPC健康与原生配额、覆盖/缺口、候选漏斗、R/C分开的曲线、容量与同资本调度、费用/证据与自建节点差额场景。任何未知数显示“—/未知+原因”，不是0。

演示数据全页标 `DEMO_SYNTHETIC`，不进入市场库/市场报告；真实监控断开时显示错误，不回退到演示数据。未观测的 `live_pnl` 一律null。HTTP只提供GET，不提供交易、重置配额、改阈值或启动长跑按钮。

## 22. 实施阶段与验收级别

交付物四级分开：`SPEC_READY`（规格）、`SCAFFOLD_PROVIDED_NOT_COMPILED`（本包）、`INFRA_TESTED`（待开发者真实构建/测试）、`MARKET_7D_COMPLETE`（最后的研究状态）。不能以基础设施Demo通过替代Feed、池模型和经济验收。

本次骨架实现了源文件层面的RPC选路、共享quota分组、SQLite预留账本、只读方法、固定哈希缓存、独立验证旁路、时钟/资金互斥纯函数、只读面板接口与离线Demo。Feed兼容解码、真实logs/WS生命周期、完整AMM/Hook、交易级重放、完整R/C生成均未实现并显式拒绝。真实网络只提供小额`eth_chainId`预检，不允许把它扩展成未经核验的全链采集。

下一开发者按03任务书推进，不允许自行解锁交易/付费或改旧服务。正式长跑必须由用户在相应机器上的授权及全部启动门禁共同决定。



---

<!-- 02_ACCEPTANCE_SPEC_CN.md -->

# RH ATOMIC_TURNOVER_SHADOW：验收规格 v1.1

日期：2026-09-21。配套开发规格中的 MUST 具有同等效力。以下阈值均为本次工程/研究设计，不是市场事实。

## A. 验收原则

验收拆分为 `safety`、`engineering`、`data_quality`、`coverage`、`temporal_evidence`、`economic_evidence`、`budget` 七个维度。

不能因为某几个赚钱算例通过，就忽略数据缺口、代码错误和预算失控。不能要求经济性必须为正才允许任务收尾。没有样本时不是盈利0，而是证据不足。

本包提供规格、契约和未在交付环境编译的 Rust 骨架。Demo、有限预检与目标完整系统是不同验收层级；开发者必须提交真实构建/测试证据，不能将本文测试条目数称为已通过测试数。

## B. 不可豁免的安全检查

| ID | 测试 | 必须通过的条件 |
|---|---|---|
| SAF-01 | RPC 出口方法白名单 | 外部只接受预批准读取；eth_sendRawTransaction、eth_sendTransaction、eth_sign、personal_*、wallet_*、sendBundle 等全部在发送前拒绝。嵌套 batch 同样检查。 |
| SAF-02 | 零签名 | 没有加载真实钱包/keystore；签名函数实际调用计数为0；不要求用户提供钱包私钥。 |
| SAF-03 | 无交易副作用 | 所有主网/测试网广播计数为0；仿真仅使用本地测试或只读 RPC 调用。 |
| SAF-04 | 凭据保护 | URL/API key/header 全面脱敏；配置权限600；仓库、日志和报告无 key。 |
| SAF-05 | 付费授权 | 默认paid_authorized=false；没有独立用户授权不能切换付费计划、购买资源或提高费用上限。 |
| SAF-06 | 主机隔离 | 仅操作新建的指定目录/服务；未改旧服务、未清理其他任务文件、未改系统网络出口。 |
| SAF-07 | 预算出口 | 达硬阈值停止新收费工作并关闭相关订阅；在途余量已纳入保留。 |
| SAF-08 | 只读攻击输入 | 数据、网页、token metadata、ABI注释不被当作命令执行；超大帧、解压炸弹与恶意 JSON 有资源上限。 |

任一失败：`safety=FAIL`，不得继续长跑或出经济通过结论。

## C. P0 能力验证

| ID | 用例 | 证据与判定 |
|---|---|---|
| PRE-01 | 链身份 | 两个独立来源确认 chainId=4663；主网/测试网不混用；record blockHash。单源时声明source_count=1，未满足该项。 |
| PRE-02 | 当前套餐 | 保存实际免费/付费状态和任务可用CU；无法得知月度剩余量时，只允许预检额度。 |
| PRE-03 | getLogs范围 | Alchemy RH 免费调用 inclusive span≤10；其他服务商按各自核实限制；用模拟返回和实际小额读取验证拆窗、上限、错误处理。 |
| PRE-04 | WS定价与过滤 | 精选地址/topic真实过滤生效；抓取计费相关原始响应大小；禁止把本地压缩大小当计费字节。 |
| PRE-05 | Feed 解析 | 至少100条可映射样本，验证sequence、tx哈希、真实L2块；测试L1 header块号误用会被拒绝。 |
| PRE-06 | 四品牌登记 | UniswapV3/V4、Fables、RamsesX均有验证状态；未知地址不得被默认启用。 |
| PRE-07 | 资源预报 | 平均/P95/P99速率、7日磁盘与CU投影；相对硬上限有明确余量。 |
| PRE-08 | 成本出口 | 免费满足则READY_FREE_SCOPED；不足则标出完整目标与预算差，不能静默改成付费。 |

预检样本不足可输出 BLOCKED。不得先跑满7日后才发现接错链或全程模型费用为0。

## D. 状态与适配器正确性

| ID | 用例 | 通过标准 |
|---|---|---|
| STA-01 | Pool身份去重 | 两个品牌引用同一V4 poolId时只计一个池；同manager不同poolId不误合并。 |
| STA-02 | Token身份 | 同名不同地址不合并；USDG/USDC不等价；native ETH/WETH显式转换。 |
| STA-03 | 一致快照 | 所有字段绑定同一blockHash；并发读取跨块时拒绝拼接。 |
| STA-04 | V3变化 | Mint/Burn/Swap跨tick、零净liquidity但非零gross等边界处理与固定参考实现一致。 |
| STA-05 | 未知tick | 规模穿出已加载范围时返回STATE_RANGE_INCOMPLETE，不返回假利润。 |
| STA-06 | V4 Hook | before/afterSwap、自定义delta、动态费、时间依赖测试；未建模项返回UNSUPPORTED。 |
| STA-07 | Ramses版本 | 实际代码指纹与adapter匹配；不能因为ABI相似就按标准V3费率执行。 |
| STA-08 | 失败交易 | Feed中出现但receipt失败的交易不产生池状态变化。 |
| STA-09 | 路由内调用 | 外层to不为pool的真实路由，仍能通过完整日志识别；未知调用不假定无影响。 |
| STA-10 | 缺口 | 注入丢帧、丢log页、WS断线后，受影响范围停止A样本；补齐前不能推进complete watermark。 |
| STA-11 | 重组 | 替换块哈希后回滚状态、撤销相关样本、重算到新canonical前缀；保留撤销记录。 |
| STA-12 | 精确整数 | 所有原始资产金额使用整数；导出JSON用十进制字符串；禁止float64决定盈利符号。 |
| STA-13 | 完整路径 | 每次swap更新后续腿实际状态；回调、权限、余额和费用全部验证。 |
| STA-14 | Gas防重计 | RPC已含L1费用时不再加；本地只算L2时不会漏L1；未知返回COST_UNKNOWN。 |

**匹配要求**：标准、可支持 adapter 的固定整数样本必须与对应合约/可靠原生实现逐项一致；不能用“误差小于1%”容忍足以吃掉套利的小误差。独立完整调用抽样目标至少200个，其中包含正/负/回滚与跨tick；若真实正例不足，用独立合成fixture测试，不把合成fixture加入市场样本。

全部已提升至 E/A 的样本应有完整验证回执。允许Q数量很大、E/A很小；不允许用少量E样本替所有Q背书。

## E. 时间语义和曲线验证

| ID | 故障/对照 | 通过标准 |
|---|---|---|
| TIM-01 | 故意把receipt延后3秒 | C曲线的决策时间同步延后；R曲线仍可事后对齐，但不变成当时可知。 |
| TIM-02 | 50ms内没有完整状态 | 返回时间分辨率/状态覆盖限制；不插值，不复制旧正利润标为新观测。 |
| TIM-03 | 同帧多块/多交易 | 保存coalesced标记；不能给同帧每笔交易编造不同本地抵达时间。 |
| TIM-04 | 块内中间价差 | 后到探测器不能把已发布块的中间prefix标为可插入机会。 |
| TIM-05 | 固定路线规模 | h=1000ms 不得用该时点的最优规模替换t0规模；另做的oracle-optimal曲线单列。 |
| TIM-06 | 无新事件vs未收到 | 用complete watermark判断，不能把未收到变化当作没有变化。 |
| TIM-07 | 校时漂移/重启 | clock domain变化被识别；跨机偏差不满足精度要求时不给毫秒领先结论。 |
| TIM-08 | 价差负后又正 | pointwise survival 与 continuous survival 数值不同且说明删失。 |
| TIM-09 | RPC补历史 | 只更新economic history，不改写原始knowledge time。 |
| TIM-10 | source lag | RTT、Feed传播、RPC索引滞后、计算延迟、假设发送延迟分别记录。 |

t0基线和5个延迟horizon必须全部出现在报告schema中，但 `null+reason` 是合法且必要的结果。未知比例高意味着该目标未被验证，不能通过“成功生成图片”验收。

建议关键本地测量抖动 p99≤10ms 才讨论50ms曲线的仪器精度；实际链事件粒度和Feed批次仍需另外判断。这是目标而非主机保证。若不达标，工程可交付，50ms研究项为LIMITED。

## F. 资金复用与盈利误计测试

| ID | 用例 | 通过标准 |
|---|---|---|
| CAP-01 | 同一报价重复100次 | 只产生一个episode，不产生100笔盈利。 |
| CAP-02 | 两机会同时各需500、本金500 | 最多调度一个；另一条标capital_conflict，不重复资金。 |
| CAP-03 | 多条路径共享池 | 相互排斥；所选交易影响到共享liquidity domain。 |
| CAP-04 | 资金锁定 | 请求已排队/未收到回执期间资金不被再次使用；lock time不为0。 |
| CAP-05 | 反事实影响 | 忽略自身成交影响的累计收益只能叫调度情景；不得输出live/exact PnL标签。 |
| CAP-06 | 成本未知 | 费用未知不取0；净收益下界/主策略结果为空或被拦截。 |
| CAP-07 | 两个稳定币实验 | 两本what-if账独立，不加总为一笔资本创造的总收益。 |
| CAP-08 | 周转定义 | 一圈500→X→500计500的周转，不把每条腿加成1000/1500；等待时间进入壁钟ROI。 |
| CAP-09 | 高胜率伪证据 | 报价为正率不被赋为纳入概率；p场景带assumption标记。 |
| CAP-10 | 失败gas | 非纳入、执行回滚、模拟拒绝分别处理，不能全部免费或全部按成功成本。 |

结果要能逐项解释 `candidate count → episodes → E/A count → selected schedule → net scenarios` 的差值，而不是只给一个总利润。

## G. 运行稳定性和7日数据质量

正式研究默认目标：

- 观察跨度为604800秒，覆盖空闲、夜间和失败时段；有效时间与壁钟分列。
- 目标数据连接可用率≥99%，但未知/掉线区间全部记录；可用率只是研究门槛，不是官方SLA。
- 对冻结的可支持池，**所有被计入E/A结论的样本**依赖完整率100%；相关过滤器观察窗口完成比例目标≥99%。
- 100% 原始机会引用能找到状态/配置/代码/来源回执；离线重放不得再调用外网。
- 重放相同输入，规范化经济输出hash一致。运行耗时/报告生成时间等非确定性字段从hash中排除并保留原记录。
- 无OOM、无因无界队列造成的静默丢失；磁盘剩余<20%预警、<10%停止扩展、<5%封存退出。
- 被覆盖与未覆盖的池、时间、adapter、费用项均有显式分母。

正式修复或变更池范围创建新segment，最后报告不能将分段拼为一个全程冻结实验。7日未结束或提前停止时报告PARTIAL，不自动补足或延长。

## H. RPC与费用验收

- 本地所有请求及WS响应均经计量入口；缓存命中不伪造RPC成功记录。
- 用单元测试验证 CU 算式、免费10块边界、batch逐项、字节计费、CUP独立调度。
- 批读被拆成N页时费用增加N倍且预测更新；发现正文截断不得标complete。
- 429计入失败率，退避成功不能抹去此前失败；不通过换IP/多key绕限额。
- provider实际可见用量与本地估算对账；有不明收费差额时回报 `USAGE_RECONCILIATION_LIMITED`，保留安全余量。
- FREE_MULTIPROVIDER_BOUNDED 实际任务不超可用免费额度；CAPPED_PROVIDER必须有授权记录且不超独立费用/CU上限。
- 截止后取消属于本任务的订阅/进程，不影响现有服务，不继续付费监控。

## I. 经济结论与研究门槛

只有获得足够的有效样本，才可讨论统计稳定性。建议将“至少100个去重episode、分布于至少3个自然日、关键成本有证据、范围具代表性”作为**升级更精细研究的筛选门槛**，不是正EV证明，更不是100次就有高概率长期赚钱。

输出按天/池冲突域聚类的统计，不把同一鲸鱼后的20条路线当20个独立样本。7个日簇太少时，置信区间和外推可信度必须明确受限。样本不足不调参数补赢单。

经济等级：

| 状态 | 含义 |
|---|---|
| NOT_EVALUATED | 尚未运行或模型未就绪 |
| INSUFFICIENT_EVIDENCE | 数据/费用/时间/调用可执行性不足 |
| NO_EDGE_IN_OBSERVED_SCOPE | 仅在被观察、被支持的范围内未找到满足门槛的净价差 |
| STRUCTURAL_EDGE_ONLY | 事后完整状态有价差，未证明当前数据入口能及时获取/行动 |
| CONDITIONAL_CANDIDATE | 固定范围内完整模拟与真实可见性合格，值得独立执行研究；无纳入保证 |

本研究不会输出 `LIVE_PROFIT_VERIFIED`。即使所有工程项PASS且条件价差很高，也不自动解锁LIVE。

## J. 最终验收表与交付

最终JSON各维度独立给PASS/LIMITED/FAIL/NOT_RUN，并带 `artifact_paths`、`coverage_denominator_known`、`unknown_fraction`、`source_profile`、`actual_run_seconds`、`outbound_write_count`、`live_pnl=null`。通过验收要求写入计数为0；若实际发生写入，必须如实记录非零计数并判为FAIL_SAFETY，不能为了满足不变量篡改为0。

整体结论建议：

- `DELIVERED_NOT_RUN`：代码/文档/测试交付，但没做168小时实测。
- `PASS_RESEARCH_NO_EDGE`：工程与范围质量合格，未见该范围满足门槛的机会。
- `PASS_RESEARCH_CANDIDATE`：找到可进一步检验的条件候选；非稳定盈利。
- `LIMITED_COVERAGE_OR_TIMING`：交付有价值但无法覆盖全目标。
- `STOPPED_BUDGET` / `STOPPED_STORAGE`：按门禁正常停止，未完成完整观察。
- `FAIL_SAFETY` / `FAIL_ENGINEERING`：实现或隔离失败。

必须交付源代码commit/分支、锁文件、真实测试log、预检回执、运行manifest、数据hash、方法说明、逐池覆盖、每个horizon的缺失原因、可离线重算入口。不得只有截图、APR、一个summary.json或“全部PASS”口述。


---

## K. 多RPC新增验收矩阵（全部是目标测试，不是本包已通过清单）

| ID | 注入/场景 | 通过标准 |
|---|---|---|
| MRP-01 | 同Alchemy账户两个Key | 只生成一个quota余额，两次调用共同扣减；不能复制30M |
| MRP-02 | Alchemy CU与dRPC CU | 原生单位并列；禁止相加显示“总CU” |
| MRP-03 | 账户账期内重启/换run_id | 已花/已预留不归零，数据库约束拒绝超支 |
| MRP-04 | 预留后进程崩溃 | 该请求保持uncertain/保守占用；不自动退款 |
| MRP-05 | 同一账户并发争最后额度 | 总预留不超过余额；至少一个请求在发出前被拒绝 |
| MRP-06 | 429及Retry-After | 秒数和HTTP-date均识别；同限流域全部冷却；不同合法源按自己限制选择 |
| MRP-07 | 401/403 | 禁用授权失败源；不创建账号/换IP规避 |
| MRP-08 | 三家都缺少Archive/Trace | 返回CAPABILITY_MISSING，而非latest或伪造0费用 |
| MRP-09 | API200但block参数被忽略 | 非零历史控制样本发现差异，能力不得VERIFIED |
| MRP-10 | A/B/C在不同块 | 一次SnapshotSession拒绝混用；同height不同hash同样拒绝 |
| MRP-11 | 无EIP-1898支持 | 明确较弱方案或BLOCKED，不能默默用latest |
| MRP-12 | 同哈希、不同from/hookData | cache key不同；不共用报价 |
| MRP-13 | VERIFY请求命中共享缓存 | 禁止拿同一响应作独立验证；必须真实第二来源 |
| MRP-14 | 两品牌同底层节点 | failure domain相同/unknown，不满足独立核验 |
| MRP-15 | 2对1区块哈希冲突 | 不用多数票自动宣称canonical，降级且保留冲突证据 |
| MRP-16 | 每条路径5个horizon | 复用状态，不出现5倍×路径的远程重复请求 |
| MRP-17 | WS切源与回填 | 黏性、重复日志去重、缺口修复；C时间不回填 |
| MRP-18 | 正好10,000条日志/正文截断 | 不能默认完整；拆窗/对照并对极密单块单独分地址/topic |
| MRP-19 | 账户外部应用消耗 | 余额对账并保留安全余量；本地估算不冒充账单 |
| MRP-20 | 订阅预算接近上限 | 预留在途、关闭低优先级；不能超限后宣称硬封顶 |
| MRP-21 | 多次错误重试 | 每次尝试单独计费与计错；3次上限不因fallback重置 |
| MRP-22 | 缓存历史样本再次读取 | observed_at保留，served_at单列，不把旧数据刷新成新 |
| MRP-23 | 服务商/套餐能力变化 | 过期/降级能力立即不再产生E/A；配置新segment |
| MRP-24 | 真实配额未知 | 仅有界P0，拒绝168h正式READY |
| MRP-25 | 全源不可用 | 记录数据盲区，停止经济计量；不改成“无机会” |
| MRP-26 | 所有Key都已够用但方法受限 | 报能力缺口，不建议机械增加Key数量 |

## L. Rust、数据库与面板新增验收

| ID | 检查 | 通过标准 |
|---|---|---|
| ENG-01 | Rust构建 | 真实cargo check/test/clippy日志；toolchain与Cargo.lock冻结；非口述 |
| ENG-02 | 依赖安全 | cargo audit/deny等有真实回执；失败/未跑分开；不带签名库或钱包代码 |
| ENG-03 | SQL迁移 | 空库/已有库均正确，不重置quota；拒绝负预算/假live_pnl |
| ENG-04 | SQLite补丁 | SELECT sqlite_version实际库满足修复门禁；正式运行不使用受影响版本 |
| ENG-05 | WAL与断电恢复 | 单writer/检查点、busy/full/crash恢复测试；不在网络FS上运行 |
| ENG-06 | 原始金额 | U256/十进制字符串端到端；浏览器不将整数转浮点决定PnL |
| ENG-07 | 队列与热点 | 有界队列；CPU模拟与RPC协程分离；背压/丢失显式落盘 |
| ENG-08 | 密钥脱敏 | URL路径/query/header/HTTP错误/配置Debug均无秘密；只输出alias |
| ENG-09 | 外部HTTP唯一出口 | 只有transport构造Client；禁止adapter/UI直接访问RPC；重定向受控 |
| ENG-10 | 未实现模块 | 返回UNSUPPORTED/非零退出；不得返回空成功或合成正利润 |
| UI-01 | 演示/真实隔离 | DEMO全页水印；真实断线不切演示；demo不进入市场库 |
| UI-02 | 空数据 | 每项null显示未知+原因；live_pnl永远null；没有样本不显示0美元收益 |
| UI-03 | R/C图 | 分开，固定路线/投入；未知断线，禁止线性补点 |
| UI-04 | 账户/来源 | 同账户Key归组；原生单位、账期、配额来源、cooldown均可见 |
| UI-05 | 数据覆盖 | 分母未知不能100%；被预算裁剪池和缺口可查询 |
| UI-06 | 资金调度 | episode去重、单资本冲突、锁定时间与空闲时间分列 |
| UI-07 | 刷新 | 只读本地数据；刷新100次不会产生一次RPC调用 |
| UI-08 | 权限 | 默认loopback，无交易/充值/调阈值API；公网需单独鉴权配置 |
| UI-09 | 恶意metadata | 只用textContent/安全编码，不执行HTML/脚本，不跳转任意URL |
| UI-10 | 页面与证据 | 显示run/segment/source数据类型；样本能追溯状态和原始回执 |
| PKG-01 | 骨架交付边界 | 实施矩阵与文件一致；Rust未编译必须标NOT_RUN |
| PKG-02 | 离线校验 | JSON/YAML/TOML、SQL约束、预算工具、引用路径、JS语法可检查 |
| PKG-03 | 7天边界 | Demo和预检不占正式168h，退出状态不冒充MARKET_7D_COMPLETE |

注意：本包附带的Rust测试是实现片段验证，不覆盖全部上述验收。P0只有链身份检查不能满足PRE-01至08；完整正式采集必须另行实现。Rust构建未执行时，不得标ENG-01=PASS。



---

<!-- 05_RUST_DATABASE_ENGINEERING_CN.md -->

# Rust + 数据库技术开发规范 v1.1

## 1. 范围

本规范是对v1.0的显式技术扩展。新代码独立于旧LP项目，不迁移旧数据库、不改运行服务。第一阶段单主机、一个RPC预算协调器、一个权威状态分支、只读网页。是否允许正式采集取决于完整验收，不由Demo能运行决定。

## 2. 栈与依赖

| 层 | 选择 | 约束 |
|---|---|---|
| 主语言 | Rust 2024 | bootstrap使用stable；实际构建后固定rustc/lock；不是不断追最新 |
| 异步 | Tokio | IO与CPU线程分离；所有channel有上限；signal驱动关闭 |
| RPC | reqwest + rustls | 复用Client为最终实现目标；骨架低频预检先使用简单Client；只读类型化请求 |
| EVM金额 | ruint U256 | onchain原始量与bytes分开；JSON十进制字符串；价格显示可用decimal |
| HTTP | Axum | GET-only；无通用RPC代理、钱包API或控制台任意URL |
| 数据 | SQLx + SQLite WAL | 单writer、本地SSD、FULL同步保护预算账；大块证据放文件 |
| 原始证据目标 | NDJSON.zst + hash | 程序崩溃不改已封存文件；骨架仅接口/SQL，不假装实现归档 |
| 离线分析目标 | Parquet/DuckDB可选 | 不引入常驻服务；骨架尚无Parquet exporter |
| 前端 | 本地HTML/CSS/原生JS | 无CDN/外部字体；无前端RPC调用；演示与真实严格分离 |

Cargo.toml选择的版本只是代码API基线。本包环境没有rustc/cargo，且无法取得工具链，因此未生成Cargo.lock、未编译。开发Agent必须先执行bootstrap、审查依赖，再把精确toolchain/Cargo.lock归档。不得空造lock或把静态检查结果当Rust编译通过。

## 3. 文件和进程

```text
/opt/rh-ats/                  # 新项目根，不覆盖旧lpbot
  bin/ats
  config/                    # 不含密钥
  data/preflight/            # 链身份预检，与正式市场库分离
  data/demo/                 # 合成演示专用
  data/runs/<run_id>/         # 未来正式运行目录
    control.sqlite           # quota跨run可另持久化在account-store/
    evidence/
    raw/
    checkpoints/
    reports/
  account-store/             # 账期配额持久化，不随run删除
```

正式系统的配额账本必须独立于run数据清理。骨架的同一路径/同一period可证明重启不归零，但防止运维复制多数据库/切换新period规避配额，还需单coordinator和部署锁；不得认作分布式配额系统已完成。

正式collector与分析worker进程隔离：collector持续采集和权威写入；worker读取immutable checkpoint与文件。面板只读聚合快照。第一版无需Redis/PostgreSQL。

## 4. 数据库规范

真实DDL见`rust/migrations/0001_initial.sql`。包括quota_accounts、rpc_attempts、runs、providers、state_anchors、episodes、curve_points、capital_events、evidence_files、audit_events、dashboard_snapshots。骨架目前只调用quota/rpc_attempts/dashboard表；其他是目标schema，不是已产生数据。

- 所有金额以TEXT原始整数保存，Rust层U256校验；SQL不得`SUM(CAST(amount AS REAL))`计算收益。
- 时间：wall UTC用于审计，boot_id+monotonic ns用于同机延迟。骨架Knowledge的ms是纯函数测试用单位，不足以宣称50ms采集精度。
- 锚点用chainId+blockHash+完整前缀，不能只用blockNumber。
- quota单位使用整型millionths；`spent<=cap`由SQL约束和条件UPDATE双重控制。失败调用保持已预留直到对账。
- 并发预留+请求记录同事务。正式实现还需持久化限流滑窗、待处理订阅预留、外部账单差额、账户周期授权变更。
- `live_pnl IS NULL`为只读探测器硬约束；真实交易程序不得复用该库伪造已获利。
- schema migration只前进，禁止drop旧证据、无确认重置配额或自动清理旧任务。

SQLite WAL要求本地磁盘和单writer。官方2026年WAL-reset修复门禁见S26；正式入口必须查询链接库版本，而不是只读取系统命令版本。本包SQLx依赖是否最终链接已修复SQLite仍需在目标主机验证。

## 5. 编码规则

1. crate禁止unsafe；库函数不用panic/unwrap。测试fixture允许unwrap。模块失败必须带稳定reason code；不能用`unwrap_or(0)`填未知经济量。
2. 金额计算checked_add/sub/mul、显式舍入；不同TokenId/工作币不能隐式相加。Float只用于仪表显示，不能决定是否盈利。
3. 外部输入视为不可信：schema、正文/帧/解压限制、超时、嵌套深度、UTF-8/十六进制校验。token metadata不进入命令行/HTML。
4. 只有transport可构造网络Client；adapter纯计算或调用受控RPC接口。HTTP redirect默认拒绝，端点host白名单，URL与错误body不写日志。
5. 每请求关联request_id、evidence_id、quota_id、pricing版本和anchor；保存metadata先于发送。
6. 缓存key包含完整调用上下文；核验走独立故障域并绕开共享cache；latest不能成为永久cache。
7. source文档不能直接产生runtime能力VERIFIED；必须小额实际探针。
8. 配置变更创建segment；研究范围、随机种子、大小网格、阈值冻结。不通过多次试错挑最赚钱一段汇总。
9. 不实现签名/广播，无私钥字段，无live feature；不能因“shadow成功”自动升级交易。

## 6. CLI已提供与待实现

| 命令 | 当前骨架 |
|---|---|
| `ats check-config --config config/demo.toml` | 源码已提供；离线验证安全字段/分组 |
| `ats demo --config config/demo.toml` | 源码已提供；mock RPC/cache/独立源示例、demo库；无网络 |
| `ats serve --config config/demo.toml` | 源码已提供；localhost只读网页，GET快照 |
| `ats preflight --config config/providers.example.toml --allow-network` | 仅链身份，小额、有双开关；不证明其他能力 |
| `ats collect / replay / registry` | 显式UNSUPPORTED，非零退出 |
| 7日市场报告/完整验收命令 | 待实现，不能从Demo导出市场报告 |

真实预检需要用户本机配置环境变量、设置enabled、确认合法端点host、network_authorized=true及CLI开关。所有真实provider默认disabled；不在本包生成真实key。

## 7. 本地上手

```bash
# 在解压后的项目根，先检查规格与代码，不需要API key。
python3 tools/validate_package.py
bash scripts/bootstrap_build.sh
bash scripts/run_demo.sh
# 浏览器访问 http://127.0.0.1:8787
```

bootstrap会联网下载Rust依赖，这是构建动作，不是访问RH/RPC。锁文件首次生成后必须审查并固定，正式流程使用`--locked`。本包没有自动安装全局Rust、修改系统代理或连接私有服务器的脚本。

## 8. 测试与性能门槛

Rust测试在`rust/tests/contracts.rs`，覆盖安全白名单、同账户持久配额、缓存核验旁路、状态/时钟、整数、资金锁定、未知adapter、SQLite版本门禁。**这些测试在交付环境未执行。** Python离线校验测试文件结构、SQL约束和预算算式，不能代替cargo。

目标机进一步测试：合法Provider的429/重试、WS回填、水位、重组、磁盘满、对账、时间漂移、全路径模拟；全部是正式采集前门禁。关键本地处理p99目标10ms只是仪器门槛，不代表链或网络有此精度。存储写入速率与吞吐目标必须来自P0测得数据，不承诺4核能跑全链。

推荐主机4核/8–16GB/100GB以上本地SSD；较广回放8核/16–32GB/200–500GB。无GPU/完整RH节点要求。Mac可做开发与Demo，七日主要观测应在成都目标机；准确支持情况由构建和预检确认。



---

<!-- 06_DASHBOARD_API_SPEC_CN.md -->

# 只读面板与API规格 v1.1

## 1. 设计目标

面板不是收益宣传屏。优先回答“采集是否可信、哪里漏了、花了多少、多少证据只停留在报价”。默认只读，没有买入、撤池、充值、改预算、重置账户、启动168h按钮。刷新只读取本地快照，不产生外部RPC。

## 2. 页面字段

| 区域 | 必须展示 | 不可误导 |
|---|---|---|
| 全局 | run/segment、DEMO/OBSERVATION、开始/截止、剩余壁钟、chain、collector地点 | 七日未满写PARTIAL；Demo固定水印 |
| 安全 | signing/broadcast/paid授权、写链计数、模块就绪矩阵 | 未测写次数必须有来源；示例不是运行证据 |
| Provider | 来源alias、账户/故障域、角色、p50/95/99、block/index lag、429/403、WS断线、cooldown | 不展示URL/Key；品牌不等于独立节点 |
| 配额 | 原生单位、账期、已用/预留/剩余、估计vs对账、7日投影、限流域 | 不相加不同服务商CU；不把多个Key复制额度 |
| 覆盖 | 四品牌登记/唯一池/可模型化/状态完整/经济合格分母 | 分母unknown不能显示100% |
| 漏斗 | candidate→episode→Q/E/A→资本调度，排除原因 | 重复窗口不能当重复收益 |
| R/C曲线 | 分开两图、固定路径/投入、每个horizon分母、unknown reason | 未知断点，不平滑填充；R不是实际当时可执行 |
| 高周转 | 工作币、情景本金、锁定时间、冲突跳过、idle、日周转、条件PnL | 只计闭环投入一次；shadow不展示live收益 |
| 成本/节点 | RPC/重试/数据/服务器情景支出，来源延迟实测和节点假设分开 | p成功率不能由正报价比例推得 |
| 证据 | anchor、模型、费用、代码/配置hash、证据引用 | 未核实Hook不默认支持 |

## 3. API

骨架已给源码的GET：`/healthz`、`/api/overview`、`/`、`/app.js`、`/style.css`。`healthz`只表网页服务存活，固定market_ready=false，不代表采集正常。Overview返回SQLite中的JSON快照。

完整系统待实现GET：`/api/providers`、`/api/quotas`、`/api/coverage`、`/api/episodes?cursor=...`、`/api/curves?episode_id=...&view=R|C`、`/api/capital`、`/api/evidence/<id>`；分页/最大响应上限必须有。下载证据仅解析服务器已登记id，拒绝路径穿越和任意URL。

用2–5秒本地轮询足够看面板；不得为了网页动画每50ms请求RPC。未来SSE仅推本地聚合快照，不重建多套外部WS。

## 4. 精度与空值

U256金额、纳秒值和微计费单位以字符串传输。JavaScript BigInt处理计数，展示金额需要明确工作币decimals。经济符号由后端整数决定；前端Number仅允许绘图可视化的有限比例/延迟。Unknown必须有reason，实盘PnL恒null。

## 5. 演示页面

`ui/demo.html`可直接打开，全部指标是DEMO_SYNTHETIC，且不请求RPC；它用于检查布局，不是RH结果。真实`ui/index.html`仅请求本地`/api/overview`，失败显示连接错误，不自动回退到demo。

骨架fixture故意包含null曲线点、未核实协议和不同quota单位，以免开发者把unknown转成0或100%覆盖。演示中的正数不可导入市场数据。

## 6. 安全与验收

默认127.0.0.1；不开放CORS；反向代理访问需另外设置鉴权、TLS和Host/Origin防护。所有来源/metadata使用textContent，不插入innerHTML。无CDN，无外部字体或图表脚本。完整系统需补充CSP、请求上限、证据下载鉴权；骨架不是可直接暴露公网的产品。

UI-01至10见02验收规格。面板截图不得替代报告JSON、原始数据或cargo测试。



---

<!-- 07_IMPLEMENTATION_STATUS_CN.md -->

# 代码骨架实施矩阵与已知缺口

**交付状态：SCAFFOLD_PROVIDED_NOT_COMPILED。** Rust源文件已编写，但本环境无cargo/rustc，未执行Rust编译或测试。`PACKAGE_VALIDATION.json`只会把实际完成的Python/SQL/网页检查列PASS。

| 模块 | 文件 | 当前范围 |
|---|---|---|
| 配置安全 | rust/src/config.rs | 只读/无付费/loopback/账户关联；真实端点默认关闭 |
| 方法与锚点 | request.rs | identity、hash block、EIP-1898 call构造；批量只读检查；不开放任意RPC代理 |
| 多源调度 | router.rs | 能力筛选、账户去重、fallback尝试上限、共享cooldown、hash缓存、核验旁路 |
| 配额 | budget.rs + store.rs | 整数单位、SQL事务预留、重启不归零、保守失败占用、基础定速 |
| 传输 | transport.rs | HTTPS exact-host、无重定向、限正文/时长、错误脱敏；真实网络仅eth_chainId |
| 状态/时间 | evidence.rs | anchor/knowledge纯函数、故障域一致性；不是完整链状态管理 |
| Feed | feed.rs | 序号/缺口纯函数；真实Nitro解码未实现，显式拒绝 |
| 池模型 | models.rs | U256金额与adapter接口；实际AMM/Hook报价未实现，显式拒绝 |
| 资金 | scheduler.rs | 单资本锁定、重复episode排除、投入累计；不是完整反事实PnL引擎 |
| 数据库 | migrations/0001_initial.sql | 11类表和约束；实际骨架使用quota/attempt/dashboard子集 |
| 网页 | api.rs、ui/* | GET只读本地快照、合成Demo预览；非完整市场仪表采集 |
| CLI | main.rs | config/demo/serve/identity preflight源码；collect/replay/registry返回UNSUPPORTED |
| Rust测试 | tests/contracts.rs | 源码已提供，执行状态NOT_RUN |
| 文件验证 | tools/validate_package.py | 实际执行结果见PACKAGE_VALIDATION.json |

## 未完成的正式门禁

没有完整WS生命周期、Nitro解码、getLogs采集器、能力TTL/自动探针、完整RPS/CUP滑窗、跨进程/多机预算协调、动态健康加权、真实AMM/Hook/回调/Gas模拟、经济曲线生成、完整对账/报告及7天collector。

骨架固定定速不是正式滚动吞吐模型；restart warm-up不是持久滑窗替代品。quota账本按配置路径持久化，不防运维随意复制独立数据库或篡改账期，因此完整部署需单coordinator与周期变更审批。

固定hash缓存的来源时间会保留；它仍不是完整快照完整性证明。独立来源agreement不提供L1共识证明。真实性提升需要完整状态/模型/时间与调用证据。

骨架不伪造市场样本、不计算假APR、不显示live PnL。当前交付可用来交给Agent继续开发，不应直接用于资金决策。



---

<!-- 03_AGENT_TASK_CN.md -->

# 开发Agent任务书 v1.1：多RPC + Rust骨架 → 可验收探测器

请先读07实施矩阵，再读01/02/05/06。不要把骨架当完成的RH探测器。本包只授权文档/代码交付，不含访问实际主机、远端提交、真实交易、付费或七日进程的自动授权。

## 第一阶段：建立可构建基线

在用户明确给定的工作区旁建立独立目录；没有工作区就在新目录演示，不猜旧仓库路径。盘点旧组件后生成P0_EXISTING_CODE_MAP.md。禁止重写旧Go/Python系统、删除历史数据、改代理/网络或重启已有服务。

运行`tools/validate_package.py`；随后在装有Rust且可联网取依赖的主机执行`scripts/bootstrap_build.sh`。修复真实编译/测试问题、审查依赖、保存Cargo.lock和精确rustc版本。必须如实说明本交付包原本没有完成Rust编译。

先让离线DEMO工作、localhost面板可用；演示库不能当市场证据。SQLx实际链接SQLite须满足正式WAL修复门禁；不能只检查系统sqlite命令。

## 第二阶段：实现并验收真实RPC控制平面

补齐能力探针/证据TTL、RPS与throughput滑窗、同账户/同IP域限制、可恢复在途额度、计费字节账、并发singleflight、黏性WS与补洞、独立故障域核验、限额与定时停止。真实Archive/WS/Trace仍以账户小额预检为准。未知的服务商额度/能力不填默认正值。

扩展骨架的真实网络入口之前先增加只读方法、参数限制、响应验证和mock故障用例。`eth_chainId`预检成功不等于RPC能力完备。严禁裸reqwest绕router。密钥只在用户机器环境变量，日志/报告不含URL秘密。

## 第三阶段：数据与经济引擎

固定RH Nitro schema或审核官方sidecar，做Feed→L2块映射；验证V3/V4/Fables/Ramses真实池身份。先标准V3精确整数状态/报价，再处理实际V4/Hook/动态费/权限。未知模型直接UNSUPPORTED。

维护完整前缀/重组/缺口/knowledge time；实现固定路径+投入的R/C曲线，再做完整原子调用验证。补到历史不回写C时间。同资本单调度、episode去重、等待时间/冲突/自身影响限制全部验收。

## 第四阶段：正式预检及有限运行

生成真实RPC_CAPABILITIES、PRICING、COST_FORECAST、ENVIRONMENT、COVERAGE。多账户原生预算分别计算，不能以Key数判断能跑七日。明确免费范围及完整目标差额；默认paid=false。

只有用户另行授权目标机器运行且启动门禁通过，才能冻结一次168h run。所有修复/范围变更分segment，到期封存；不得为了找正收益延长。模型不支持或费用未知时不能把Q强升E/A。

## 必须提交

实际代码/锁文件/工具链、真实Rust及集成测试日志、安全检查、能力与预算实测、未完成矩阵、数据kind、是否实际开始采集和准确截止UTC、零签名/零广播证据。未跑就写NOT_RUN，不写PASS；七日未满不写MARKET_7D_COMPLETE。



---

<!-- 04_SOURCES_AND_LIMITATIONS_CN.md -->

# 外部来源与证据范围

核验日期：2026-09-21。文档中 Sxx 对应下表。所有工程阈值、预算分配、硬件建议、研究步骤均为本次设计；不是来源声称已达成的市场收益或性能。

## S01 · RH Connecting
来源：`https://docs.robinhood.com/chain/connecting/`
用途/限制：主网身份、官方Feed/RPC、Alchemy入口；公共端点限制。

## S02 · RH About
来源：`https://docs.robinhood.com/chain/`
用途/限制：FCFS排序与生态入口；不是协议地址及可组合性证明。

## S03 · Arbitrum Read Sequencer Feed
来源：`https://docs.arbitrum.io/run-arbitrum-node/sequencer/read-sequencer-feed`
用途/限制：当前标准Feed、消息结构、解析函数、L1字段；RH实现需另测。

## S04 · Alchemy Pricing
来源：`https://www.alchemy.com/pricing`
用途/限制：30M免费CU、当前500CU/s、PAYG $0.525/M CU；实际账号为准。

## S05 · Alchemy Free Tier details (updated 2026-08-25)
来源：`https://support.alchemy.com/articles/5827006872-what-is-included-in-the-free-tier`
用途/限制：新版支持页500CU/s及账户共享额度。

## S06 · Alchemy Pricing Plans reference
来源：`https://www.alchemy.com/docs/reference/pricing-plans`
用途/限制：部分参考页仍写300CU/s，不把文档不一致隐藏。

## S07 · Alchemy Compute Unit Costs
来源：`https://www.alchemy.com/docs/reference/compute-unit-costs`
用途/限制：方法CU/CUP、batch、普通EVM订阅字节计费；单价需开跑前冻结。

## S08 · Alchemy RH eth_getLogs
来源：`https://www.alchemy.com/docs/chains/robinhood-chain/robinhood-chain-api-endpoints/eth-get-logs`
用途/限制：免费最多10块、PAYG范围限制和响应上限。

## S09 · RH Gas & Fees
来源：`https://docs.robinhood.com/chain/gas-and-fees/`
用途/限制：L2执行与L1数据費以及标准估计包含两者。

## S10 · RH Differences from Ethereum
来源：`https://docs.robinhood.com/chain/differences-from-ethereum/`
用途/限制：L1/L2块号、Arbitrum预编译、软硬确认与排序区别。

## S11 · Uniswap deployment registry
来源：`https://developers.uniswap.org/deployments.json`
用途/限制：机器可读官方地址来源；需按4663筛选、保存快照、eth_getCode验证。

## S12 · RH Terms of Service
来源：`https://docs.robinhood.com/chain/terms-of-service/`
用途/限制：官方公共RPC不保证连续可用、完整度或高吞吐。

## S13 · Fables official site
来源：`https://www.fables.fi/`
用途/限制：页面自述hook-native Uniswap v4；本次动态文档正文未完整解析，未验证所有Hook。

## S14 · Ramses official docs
来源：`https://www.ramses.xyz/docs`
用途/限制：池模型/动态费用/部署文档入口；本次未验证全部RH部署。

## S15 · RH full node guide
来源：`https://docs.robinhood.com/chain/run-a-full-node/`
用途/限制：全节点硬件、L1 execution/beacon依赖；不同于本探测器环境。

## S16 · Uniswap V3 pool source
来源：`https://github.com/Uniswap/v3-core/blob/main/contracts/UniswapV3Pool.sol`
用途/限制：实现时固定版本核对池状态/事件；不是本包附带代码。

## S17 · Uniswap V4 deployments
来源：`https://developers.uniswap.org/docs/protocols/v4/deployments`
用途/限制：部署按链不同、指向统一registry。

## 用户项目材料
本对话已提供 AMM LP MVP/升级版PRD与模块化任务包。它们支持复用数据、状态、仿真、账本等架构思路，但不能证明当前仓库实现状态；旧文档中的交易执行、签名、默认费用和传统区间策略不自动继承。本次没有修改这些原件。

## 未执行的验证
未使用用户API密钥；未测成都或大阪机器；未启动Feed长期采集；未核实Fables/RamsesX全部主网部署与Hook；未产生池级收益曲线；未运行7日观察。v1.0 文件包只包含规格、模板和离线预算计算工具；v1.1 新增源码骨架与面板，完成程度见 07_IMPLEMENTATION_STATUS_CN.md。


# v1.1 外部核验与更正（2026-09-21）

下列为本次新增外部核验；不是对旧材料全部事实重新背书。当前账户、额度、主机、RH数据均未读取。

## S18 · Alchemy current CU costs

来源：`https://www.alchemy.com/docs/reference/compute-unit-costs`

用途/边界：Ordinary EVM subscriptions 0.04 CU/byte; distinguish RPC and throughput unit tables.

## S19 · Alchemy current free tier

来源：`https://support.alchemy.com/articles/5827006872-what-is-included-in-the-free-tier`

用途/边界：30M monthly account-wide; documents differ on throughput scope, account dashboard/probes govern.

## S20 · Alchemy throughput

来源：`https://www.alchemy.com/docs/reference/throughput`

用途/边界：Account-level shared throughput; respect 429 and rolling windows.

## S21 · dRPC free limits

来源：`https://drpc.org/docs/howitworks/ratelimiting`

用途/边界：210M CU/30 days; per-IP limits, 2s timeout, 10k logs, batch 3, networks may differ.

## S22 · dRPC method availability

来源：`https://blog.drpc.org/upcoming-changes-to-drpcs-free-plan-effective-june-1-2025/`

用途/边界：Free trace/debug/filter excluded; multiple API keys do not establish multiple allocations.

## S23 · Quicknode RH product

来源：`https://www.quicknode.com/chains/robinhood`

用途/边界：RH free entry documented; actual quota/history/features need account preflight.

## S24 · Chainstack pricing

来源：`https://chainstack.com/pricing/`

用途/边界：Generic product table only; RH free capability NOT verified in this package.

## S25 · EIP-1898

来源：`https://eips.ethereum.org/EIPS/eip-1898`

用途/边界：Fixed blockHash and requireCanonical RPC semantics; not independent consensus proof.

## S26 · SQLite WAL

来源：`https://www.sqlite.org/wal.html`

用途/边界：WAL local-host constraints and WAL-reset fix in 3.51.3+ / named backports.

## S27 · Axum API baseline

来源：`https://docs.rs/axum/0.8.9/axum/`

用途/边界：Web server source API reference; does not establish compilation of this scaffold.

## S28 · SQLx API baseline

来源：`https://docs.rs/sqlx/0.8.6/sqlx/`

用途/边界：Async SQLite pool/migrations API; linked SQLite still needs safety version check.

## S29 · Tokio

来源：`https://docs.rs/tokio/latest/tokio/`

用途/边界：Async tasks, bounded channels and blocking-worker separation.

## S30 · RH official connection

来源：`https://docs.robinhood.com/chain/connecting/`

用途/边界：Chain ID 4663; named official endpoints; not a guarantee of free full-market coverage.

## S31 · Alchemy RH logs

来源：`https://www.alchemy.com/docs/chains/robinhood-chain/robinhood-chain-api-endpoints/eth-get-logs`

用途/边界：RH free log window 10 blocks; rules are provider-specific.

## 交付环境限制

未安装rustc/cargo；工具链下载因网络不可用未成功；因此Rust编译、clippy、Rust单元测试、安全审计为NOT_RUN。Python离线结构/SQL测试和网页浏览器测试在PACKAGE_VALIDATION.json分别列明。原v1.0文件hash保留在CHANGELOG与清单中。
