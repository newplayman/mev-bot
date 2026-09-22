# RH ATOMIC_TURNOVER_SHADOW：开发规格 v1.2

**文档日期：2026-09-23｜研究链：Robinhood Chain mainnet，chainId 4663｜观察期：连续 168 小时。**

**交付性质：更新后的开发/验收规格与 Rust 代码骨架；骨架未在本交付环境编译，不是完整探测器、已启动任务或收益报告。**

**版本范围：以用户提供的 v1.0 原件为基线，保留经济目标及证据门禁；v1.2 依据八审（AUDIT8_EVIDENCE_PIPELINE）与设计审查修订建议全面升级，引入全链事件驱动目录、在位者套利基线（REALIZED_ARB）、Sequencer Feed 实时主入口与预注册决策门。原件保存在 `baseline/v1.0_original_CN.md`，差异见 `CHANGELOG_CN.md`。**

## 阅读顺序与实施状态

01 开发规格 → 02 验收规格 → 05 Rust/数据库规范 → 06 面板/API规范 → 07 骨架实施矩阵 → 03 Agent任务书。下文 MUST 是最终目标，不代表骨架已实现。`rust/` 只覆盖基础设施核心片段、离线 Demo 与有限链身份预检；正式 `collect/replay/registry` 尚未实现且返回非零退出码。

**本版两条重要更正**：此前聊天把 Alchemy 普通 WS 费用改为 `0.0002 CU/byte` 是错误；本次官方表仍为 `0.04`，v1.0 原件中的该值保留。此前“2–3 个免费 key 足够”的说法只可作为接入候选，不能作为预算/能力通过证据。[S07、S18]

“多来源返回同一哈希”只记 `RPC_AGREEMENT`，不是共识或最终性证明。也不能将不同服务商的 CU 相加，或通过多个同账户 Key 复制免费额度。

## 0. 执行摘要与本次必要修正

目标是用尽量少的基础设施投入，判断 RH 是否存在适合小资金反复使用的、**同一笔 EVM 交易中回到同一种工作资产**的兑换闭环。研究对象包括 Uniswap V3/V4、Fables、RamsesX 的已核实且可组合池，不做长期 LP、不等待方向性反弹、不做跨链/交易所对冲，不把闪电贷和返佣当作默认收益。

上一轮“免费 RPC + 全链所有池 + 毫秒级真实可执行利润曲线”的描述条件不足。本规格将其纠正为五个独立目标（依据八审 D-01、D-03、D-04、D-15）：

1. **全链事件驱动目录与活跃分母目标**：对 Uniswap V4、Uniswap V3、Ramses V3、Pancake V3 等通过创建事件（Initialize / PoolCreated）与 24h 抽样查清全链池身份，提供“已创建池”与“24h 活跃池”双口径分母；Top-N 精测池由预算推算并明确其全链 swap 覆盖占比。
2. **经济状态回放目标**：对已验证模型、状态连续的池，计算固定路径与固定投入额在不同后续状态的剩余价差（Q0 中间价错位指标与 Q 闭环精确网格报价）。
3. **实时可用性目标**：以 Sequencer Feed 为实时主入口，记录运行环境实际拿到完整状态的时间，不把后来补到的数据提前用于决策，不把回放利润当成实盘收入。
4. **在位者已实现套利基线目标（REALIZED_ARB）**：以链上他人已完成的原子套利作为真实市场下界与时延基准，分析执行者分布、日收益与块内领先距离。
5. **执行位置时延目标**：实测候选执行位置（美东 VPS vs 成都主机）到排序器 Feed 与 RPC 的相对时延，判定在 FCFS 规则下的物理可达性。

免费方案先验证可行性和有限范围，不承诺全覆盖。完整 7 日目标需要在 P0 后由数据量、RPC 产品限制和预算共同决定。**降采样、缩小池范围或改用付费数据源，必须显式记录范围变化；不得仍称“全 RH 覆盖”。**

系统工程通过与策略经济性通过分别验收。正确得出 `NO_EDGE_IN_OBSERVED_SCOPE`、`NO_ROOM_FOR_NEW_ENTRANT` 或 `INSUFFICIENT_EVIDENCE`，也是有效研究结果。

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

### 7.0 事件驱动全链目录（依据八审 D-01、D-16）

放弃以模糊网页品牌为锚，改为从创世区块（Block 0）到最新高度（Head）由链上建池事件无缝驱动的全链自动发现与枚举：
1. **Uniswap V4 单例**：PoolManager (`0x8366a39cc670b4001a1121b8f6a443a643e40951`) 的 `Initialize(PoolId indexed id, Currency indexed currency0, Currency indexed currency1, uint24 fee, int24 tickSpacing, IHooks hooks)` 事件（topic0: `0xdd466e674ea557f56295e2d0218a125ea4b4f0f6f3307b95f85e6110838d6438`）。
2. **Uniswap V3 Factory**：`0x1f7d7550b1b028f7571e69a784071f0205fd2efa` 的 `PoolCreated` 事件（topic0: `0x783cca1c04124a23a8e62a1d9809772451f7d1be250a0036b0fb717ec05c4f27`）。
3. **Ramses V3 Factory**：`0xe0c4ceb92d08ca985bb70fe0a22feb121a9854a8` 的 `PoolCreated` 事件（确认为官方部署，非匿名 Alt DEX）。
4. **PancakeSwap V3 Factory**：`0x0bfbcf9f749b5c54114250d0d36585d423809ecf` 的 `PoolCreated` 事件。
5. **反查与未识别合约**：由 swap 事件的来源 factory 进行反查；未核对官方文档的 factory 统一标为 `UNIDENTIFIED`，其池仅记录目录，禁止直接套用数学模型参与经济计算。

### 7.1 协议身份不是网页品牌

每个 pool 使用唯一的底层身份：

- V3：`chainId + pool_address`，并绑定 factory、token0/1、fee/tickSpacing、codehash。
- V4：`chainId + PoolManager + poolId`，完整保存 PoolKey 的两币、fee、tickSpacing、hooks。原生 ETH（`address(0)`）作为独立资产，WETH 兑换作为显式 wrap 腿（计算 gas，依据八审 D-11）。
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

### 7.4 覆盖范围与双口径分母（依据八审 D-01）

分母从单一数量升级为**双口径真实分母**：
1. **已创建池累计分母**（`created_pools_cumulative`）：由建池事件完整枚举得出（V3 ≥288,853，V4 初始枚举 ≥5,013）。
2. **24h 活跃池分母**（`active_pools_24h`）：由 12,000 块以上抽样中实际产生 swap 事件的去重池集合得出（实测 ≥4,538）。
3. **Top-N 精测集覆盖率**：由实测吞吐预算反推精测池数量 N，并如实计算与报告该集合占全链 swap 事件的比例（实测 Top-10 池约占全链 40% 的 swap 份额）。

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

**硬性采样禁令（TIM-11，依据八审 D-06）**：状态沿用以含完整水位的真实前缀为主口径；严格禁止“只在两池同一区块都有成交时才比较”。这种同块双成交采样会系统性漏掉一侧成交、另一侧价格停滞的典型套利错位，造成严重的下偏估计。同块双成交仅可作为对照子集列出，并报告两者差异。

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

## 12. 四级经济证据（依据八审 D-05）

- **Q0：中间价错位指标**。仅为两池/多池即时中间价差（整数/Fraction 计算），不考虑冲击规模、价格穿档与 gas。Q0 仅作为市场价格离散度监控，**绝非套利机会，不得计入候选漏斗、episode 计数或面板机会字段**。
- **Q：数学精确报价**。精确池模型（考虑 tick crossing 与流动性档位）在固定规模网格得出的闭环净价差，尚未证明完整调用可执行。越出已加载 tick 范围时返回 `STATE_RANGE_INCOMPLETE`。
- **E：完整调用模拟**。在固定前置状态中模拟全部腿、回调、资金流，起终资产闭合；不是只把几份 quoter 输出拼接。
- **A：条件可执行研究样本**。在 E 基础上，t0 信息实际可用、成本有界、范围与时序合格；仍没有主网纳入证明。

任何等级都不是 live fill。仅 Q0/Q 不得进入“可执行机会数”，仅 A 不得进入“已获利金额”。

完整调用模拟可用固定状态的 provider 模拟能力或本地 fork/harness；所有测试均无真实签名/广播。本地 EVM 对 RH 预编译、ArbOS、L1 数据费或特殊合约语义不等价时明确列出，不能把 Anvil 成功自动等同 RH 成功。

本轮不要求部署套利合约。拟用执行代码只存在本地测试/支持的 state-override 调用中；provider 不支持该验证时，样本最高为 Q，并记录 `ATOMIC_EXECUTION_UNVERIFIED`。

### 12.1 REALIZED_ARB_BASELINE：在位者已实现套利基线（依据八审 D-03）

链上他人已完成的闭环套利是真实成交、真实利润、真实 gas 的直接下界证据：
1. **分类器准则**：
   - 必须纳入 `tx.value`（原生 ETH 借方），避免将用户买币交易误判为套利；
   - 追踪 WETH Deposit/Withdrawal 及所有 ERC-20 Transfer 净额；
   - `tx.to == 0x4337084d9e255ff0702461cf8895ce9e3b5ff108` 标为 `ERC4337_BUNDLE`；
   - Swap 事件超过 50 个标为 `BATCH_OVER_50_LEGS`；
   - 闭环套利必须满足：受益方在交易内既付出又收回工作资产，且没有任何代币为负。
2. **时延与残余统计**：
   - 统计执行者分布、日次数、毛利/gas/净利分位（n<10 标 DEGENERATE）；
   - 统计与触发交易的块内 index 间隔（同块回跑比例）；
   - 影子机会必须扣除在位者已吃掉部分，产出 `residual_after_incumbent`。

## 13. 两套利润衰减曲线，严禁混合

### 13.1 R 曲线：RETROSPECTIVE_FEED_ALIGNED

回答：“在观察到的后续完整链状态中，这条闭环价差能存活多久？”

经济状态可以在稍后由完整日志重建，然后对应到本机保存的完整 Feed 消息/块接收时间。此时 t0 是**事后对齐的 Feed 接收时点**，不是当时已经拥有完整报价状态。

仅使用完整可映射块/消息边界，不能把同一已发布块的中间 tx prefix 当作后来发送的交易还能插入的位置。标准 Feed 的实际发布批次决定分辨率；无法定位到50ms，不得输出虚假的50ms精度。

### 13.2 C 曲线：CAUSAL_AVAILABLE_INFORMATION

回答：“在我们当时真正具备足够信息、算完并具备决策条件之后，这条固定路线还能剩多少价差？”

`t0 = max(必要数据实际收到, 快照/日志验证完成, 计算完成)`。必要数据还没收到就不得产生 A 级候选。每个 horizon 只能使用该时点前已经可用的完整状态；若仍只有陈旧状态、存在未知前缀，结果是 null/不可判定，而不是把旧利润平移过去。

若要评价按该时点发送后的经济结果，另列 `arrival/inclusion scenario`，用明确的发送与排序假设评估。HTTP ping/read RTT 不是交易纳入延迟，不得转成“实测成功率”。

**在位者对照线（依据八审 D-04）**：C 曲线必须引入在位者反应时间分位（`incumbent_reaction_ms`）作为物理对照线；若影子机会存活中位数小于在位者反应时间，判定为不可争夺。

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

`conditional_net_B = gross_B - total_gas_B - external_execution_cost_B - failed_attempt_cost_B`。

在位者数据表明链上存在大量试探交易（如 `RouteTrialResult` 约 32 万次/天）。期望收益（EV）模型必须增加试探失败成本项：`attempts_per_success × failed_attempt_gas`（依据八审 D-12）。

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

## 16. 研究节奏与门禁计划（依据八审 D-14）

研究节奏分为四个阶段，不再以盲目 168 小时为前置：
1. **P0（1h）**：事件驱动全链目录枚举、双口径分母建档、公共端点限流阈值与历史深度实测、Sequencer Feed 探针。
2. **P1（24h）**：Top-N 精测池 Q0 中间价与 Q 闭环精确报价样本采集，叠加在位者已实现套利（REALIZED_ARB）基线与时延分布。
3. **决策门（Pre-registered Decision Gate）**：依据 `DECISION_GATE.json` 进行硬性经济性与物理可达性判定（见 §18）。
4. **决策分流**：若触发 `NO_ROOM_FOR_NEW_ENTRANT` 或 `NOT_REACHABLE`，直接以科学有效结论结项，不启动 168 小时长跑；仅当两项均不触发时，才输出 `RECOMMEND_NODE_FEASIBILITY_STUDY` 或启动长跑。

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
  DECISION_GATE.json
  SUMMARY_CN.md
  FINAL_VERDICT.json
  SHA256SUMS
```

最终必须按四个品牌逐行回答：实际部署核验、真实独立池数、可用模型数、完整状态范围、各 horizon 可判定比例、候选数与去重数、完整调用验证数、条件利润及费用、资金占用和调度周转、未完成原因。

本版要求只读网页 Dashboard，但文件证据仍是权威来源。面板必须包括四类图表：R/C 分开的利润曲线、unknown/覆盖率、容量—净价差、单资本时序。实际图不得使用本规格中的假设算例代替观测。

## 18. 节点投入回报测算与决策门（依据八审 D-02）

将节点决策前置至 P1 结束后的决策门，以真实数据作为输入，计算：
`net_entrant_daily = realized_daily_net_profit_usd × contestable_share - node_daily_cost_usd`

硬性判定规则（预注册于 `DECISION_GATE.json`）：
- **`NO_ROOM_FOR_NEW_ENTRANT`**：REALIZED_ARB 的日净利合计 × 可争夺份额（ASSUMED，默认取 10% 和 30% 两档）< 节点月成本 / 30（节点月成本约 $300–$800/月，取 $450/月基准，折合 $15/天）。
- **`NOT_REACHABLE`**：残余机会存活中位数 ≤ 我方可达时延对应的块数（如成都到排序器滞后约 4.5 块 / 450ms，而在位者套利同块回跑中位数在 1–4 index，存活 0 块）。
- 两者都不成立时，才输出 **`RECOMMEND_NODE_FEASIBILITY_STUDY`**。

---

## 19. 多 RPC 池：按能力、配额和状态一致性调度

### 19.1 目标与边界

目标是把原 `RpcPool` 从健康 round-robin 思路提升为可审计的 **Capability / Quota / State-aware Router**。不是用不断换 Key 或 IP 规避额度、访问限制。HTTP 调用可以调度，WS 订阅必须保持连接黏性；官方 Feed 是独立信息源，不放进 JSON-RPC 轮转列表。

| 任务角色 | 候选来源 | 启用前必须证明 | 不能假定 |
|---|---|---|---|
| LIVE_TXSTREAM | 官方 RH Sequencer Feed | 实时唯一主入口；带序号连续性与消息解码（依据八审 D-15） | 轮询 RPC 可作为实时入口（实测 RPC 滞后 7–20 块） |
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

**端点能力实测维度（依据八审 D-07、D-08）**：
- `historical_state_depth_blocks`：实测历史状态可读深度（官方公共 RPC 对历史状态返回 `historical state is not available`，仅支持最近块固定哈希读取；公共端点方案下 E 级完整模拟显式降级为 `CAPABILITY_MISSING`）；
- `logs_history_depth_blocks`：历史日志可读深度（官方 RPC 支持从区块 0 到 Head 的全历史日志；PublicNode 仅支持约 50–60 块以内的近期日志，更早区间直接返回 HTTP 403 "Archive requests require a personal token"；因此断线补洞超 1 小时时禁止 failover 到 PublicNode）；
- `rate_limit_429_threshold`：公共端点阶梯测速得到的 429 阈值（官方 RPC 持续阈值约为 0.25 请求/秒，即每 4 秒 1 次）。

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

**唯一证据路径条款（依据八审 D-09）**：凡不经 Rust `transport` 与 `store` 的产物，一律标 `PROTOTYPE_NOT_EVIDENCE`，不得写入 observation 库，也不得出现在面板的真实视图中。`tools/` 脚本中出现 `urlopen/requests` 且写入 `data/observation` 视为违反隔离规则（PKG-04）。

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
