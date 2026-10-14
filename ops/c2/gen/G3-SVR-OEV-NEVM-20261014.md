[DONE] G3 SVR/OEV (Base 逐 Market) 离线证据链与机制审计报告

## 一、核心摘要与分母核定（≤40行）
- **任务目标**: 依据一级授权及 B.5 指令，逐市场排查 Base 上 241 个监控市场与 31 个候选市场的预言机架构，核实 Chainlink SVR (Smart Value Recapture)、FastLane Atlas 及其他 OEV 机制覆盖、公开接入条件及残余机会样本。
- **环境与预算守则**: 本单执行 0 RPC / 0 数据 API（无 eth_call/getLogs，不消耗 S0/S1 生产 RPC 预算，不访问 Morpho GraphQL）。完全基于本地已固化注册表与已归档官方文档证据。
- **分母与去重基准**:
  - 全量监控市场总数: **241**（覆盖率 100%，无遗漏行）。
  - 候选市场池: **31**（来自 `T1-G2-PHASE1-MARKETS.json`，独立标注 flag，不预设/不猜当前 30 生产执行白名单）。
  - 唯一 Oracle 地址数: **227** 个。
  - 唯一底层 Feed 地址数: **127** 个（含 50 个 Chainlink 官方 proxy，14 个 Pyth 适配器，41 个未识别自定义适配器等）。
- **SVR/OEV 判定结论**:
  - **全量 241 市场判定均为 `UNKNOWN`**（YES: 0, NO: 0, UNKNOWN: 241）。
  - **严守证据边界**: 遵循规则“普通Chainlink≠无SVR，oracle_type泛类不证明底层feed/拍卖状态。包proxy升级/adapter层不足具体UNKNOWN。只有确证精确实现/配置且覆盖才能NO，不把官方支持链列表没Base当每market否定。实链证据若不在缓存则UNKNOWN，禁0RPC预算外补”。
  - 虽然 88 个市场（含 31 个候选市场）由 Morpho ChainlinkOracleV2 官方工厂创建且底层 feed 为 Chainlink 官方 proxy (包含 `aggregator()` 目标)，但本地离线证据未包含底层 OCR2 字节码是否集成 Atlas SVR 钩子或代理升级确证，在 0 RPC 约束下不进行无凭否定，严格归入 `UNKNOWN`。
  - Custom (79 个) 与 UNKNOWN (40 个) 市场因未走工厂解析或 feed 不可识别，证据链断裂，全数归入 `UNKNOWN`。
- **接入条件与成本核实**:
  - FastLane Atlas / Chainlink SVR 官方机制旨在通过拍卖回传 OEV，但官方在 Base 上**未提供面向普通 MEV 机器人的免费、免许可公开接入端点**。
  - “免费研究 $0 不等于参与成本 $0”：接入需要定制化验证、中继许可、出价质押或专用 Bundler，当前官方缺少公开免费接入数字。
- **残余机会与开发决策**:
  - **真实残余样本数: 0**（无真实 tx/state 时间样本）。
  - **决策**: 严格遵循“**没有真实残余样本不开发、不回填，我方基础设施/收益不套机械份额**”。当前阶段不得引入 SVR/OEV 假设收益，保持观察与待命状态。

---

## 二、基础数据分母与分布汇总表

### 1. 市场与预言机类型分布（分母：241 市场 / 227 唯一 Oracle）
| Oracle 类型 | 市场数 | 占比 | 31候选市场数 | SVR/OEV 判定 | 判定依据与因果证据 |
|---|---|---|---|---|---|
| `morpho_chainlink_v2` | 88 | 36.5% | 31 | **UNKNOWN** | 工厂创建(`0x2dc205...`)且Feed为Chainlink Proxy；但底层OCR2实现合约是否配置Atlas/SVR钩子缺乏链上字节码验证 |
| `custom` | 79 | 32.8% | 0 | **UNKNOWN** | 非Morpho官方V2工厂产物，属于自定义/专属实现，本地缓存未解析内部结构，0 RPC下不可深度调用 |
| `UNKNOWN` | 40 | 16.6% | 0 | **UNKNOWN** | 注册表解析失败或Feed无aggregator()且不可识别，证据链不完整 |
| `morpho_chainlink_v2_nonchainlink_feed` | 34 | 14.1% | 0 | **UNKNOWN** | 工厂产物但包含Pyth/Redstone/Fixed/Stork等非Chainlink适配器，缺乏底层OEV拍卖支持确证 |
| **总计** | **241** | **100.0%** | **31** | **全部 UNKNOWN** | 严谨遵循第一性原理与证据约束，不臆测、不负向外推 |

### 2. 唯一 Feed 类别分布（分母：127 唯一 Feed 地址）
| Feed 类别 | 唯一地址数 | 引用次数 | 典型 Description / 样本 | 拍卖/SVR 状态 |
|---|---|---|---|---|
| `chainlink` | 50 | 166 | `ETH / USD`, `RETH / ETH`, `cbBTC / USD` | UNKNOWN（具有官方 aggregator()，未确证 OCR2 内部 SVR） |
| `unknown_adapter` | 41 | 52 | `WELL / USD`, `BondETH/USDC Oracle Price` | UNKNOWN（无 aggregator，非标准适配器） |
| `pyth` | 14 | 26 | `A port of a chainlink aggregator powered by pyth network feeds` | UNKNOWN（Pyth 适配器，Pyth Express Relay 状态未在 Base 确证） |
| `custom_adapter` | 5 | 5 | `reUSD/USD exchange rate`, `Troy ounces to grams adapter` | UNKNOWN（自定义汇率适配器） |
| `rate_adapter` | 4 | 4 | `PT-USR-24APR2025/USR PtToAssetRate adapter` | UNKNOWN（收益率/汇率换算合约） |
| `fixed_rate` | 4 | 4 | `Constant parity feed` | UNKNOWN（固定 1:1 汇率，理论无 OEV 但缺少链上字节码验证） |
| `stork` | 3 | 3 | `A port of a chainlink aggregator powered by Stork` | UNKNOWN（Stork 预言机适配器） |
| `pendle` | 3 | 3 | `Pendle Chainlink-compatible Oracle` | UNKNOWN（Pendle PT/SY TWAP 适配器） |
| `redstone` | 2 | 4 | `RedStone Price Feed for USD+` | UNKNOWN（RedStone 数据流适配器） |
| `composite` | 1 | 1 | `Moonwell Bounded Composite Oracle` | UNKNOWN（复合复合上限预言机） |

---

## 三、31 候选市场逐市场 SVR/OEV 证据链对照表
> 来源: `T1-G2-PHASE1-MARKETS.json`（SHA256: `ad64c25...`）。31 个候选市场均满足 `oracle_type=morpho_chainlink_v2`，涉及 26 个唯一预言机。

| 序号 | 市场 ID (前缀) | 借款币 | 抵押品 | LLTV | 预言机地址 | Feed 数量与主要类别 | SVR/OEV 状态 | 详细证据与 UNKNOWN 理由 |
|---|---|---|---|---|---|---|---|---|
| 1 | `0x0103cbcd...3fabb6` | EURC | rETH | 0.8600 | `0x4ec7eD23...3a903e` | 3 (chainlink;chainlink;chainlink) | **UNKNOWN** | 工厂验证通过; 具备Chainlink Aggregator Proxy; 底层OCR2是否启用Atlas SVR未确证 |
| 2 | `0x0ca10126...49bf0d` | USDC | cbETH | 0.7700 | `0x97FF9CbD...D18295` | 1 (chainlink) | **UNKNOWN** | 工厂验证通过; 具备Chainlink Aggregator Proxy; 底层OCR2是否启用Atlas SVR未确证 |
| 3 | `0x100a6574...ee535e` | USDC | WETH | 0.3850 | `0xFEa2D58c...93aFE4` | 2 (chainlink;chainlink) | **UNKNOWN** | 工厂验证通过; 具备Chainlink Aggregator Proxy; 底层OCR2是否启用Atlas SVR未确证 |
| 4 | `0x13c42741...5a55ae` | USDC | wstETH | 0.8600 | `0xD7A1abA1...e9289A` | 3 (chainlink;chainlink;chainlink) | **UNKNOWN** | 工厂验证通过; 具备Chainlink Aggregator Proxy; 底层OCR2是否启用Atlas SVR未确证 |
| 5 | `0x1c21c59d...0a2fad` | USDC | cbETH | 0.8600 | `0xb40d93F4...5cCD96` | 3 (chainlink;chainlink;chainlink) | **UNKNOWN** | 工厂验证通过; 具备Chainlink Aggregator Proxy; 底层OCR2是否启用Atlas SVR未确证 |
| 6 | `0x2990655b...e8ef18` | USDC | cbBTC | 0.3850 | `0x663BECd1...9639B9` | 1 (chainlink) | **UNKNOWN** | 工厂验证通过; 具备Chainlink Aggregator Proxy; 底层OCR2是否启用Atlas SVR未确证 |
| 7 | `0x3a4048c6...c801ba` | WETH | wstETH | 0.9450 | `0x4A11590e...77Ca65` | 1 (chainlink) | **UNKNOWN** | 工厂验证通过; 具备Chainlink Aggregator Proxy; 底层OCR2是否启用Atlas SVR未确证 |
| 8 | `0x5dffffc7...84a94c` | WETH | cbBTC | 0.9150 | `0x10b95702...1D320E` | 2 (chainlink;chainlink) | **UNKNOWN** | 工厂验证通过; 具备Chainlink Aggregator Proxy; 底层OCR2是否启用Atlas SVR未确证 |
| 9 | `0x6600aae6...cdca91` | WETH | cbETH | 0.9650 | `0xB03855Ad...21d9E6` | 1 (chainlink) | **UNKNOWN** | 工厂验证通过; 具备Chainlink Aggregator Proxy; 底层OCR2是否启用Atlas SVR未确证 |
| 10 | `0x67ebd84b...5f049e` | EURC | cbBTC | 0.8600 | `0xA857411C...67d799` | 2 (chainlink;chainlink) | **UNKNOWN** | 工厂验证通过; 具备Chainlink Aggregator Proxy; 底层OCR2是否启用Atlas SVR未确证 |
| 11 | `0x68c9aa4a...a20793` | cbBTC | wstETH | 0.9150 | `0x885dA8F1...935aa5` | 3 (chainlink;chainlink;chainlink) | **UNKNOWN** | 工厂验证通过; 具备Chainlink Aggregator Proxy; 底层OCR2是否启用Atlas SVR未确证 |
| 12 | `0x6a331b22...951eb7` | USDC | weETH | 0.7700 | `0xaacbD2Bb...d0FAB0` | 3 (chainlink;chainlink;chainlink) | **UNKNOWN** | 工厂验证通过; 具备Chainlink Aggregator Proxy; 底层OCR2是否启用Atlas SVR未确证 |
| 13 | `0x6aa81f51...a23cc0` | WETH | wstETH | 0.9650 | `0xaE10cbdA...4fa7A4` | 1 (chainlink) | **UNKNOWN** | 工厂验证通过; 具备Chainlink Aggregator Proxy; 底层OCR2是否启用Atlas SVR未确证 |
| 14 | `0x729aca58...91ebfa` | USDC | wstETH | 0.8600 | `0x813137F9...859e5F` | 3 (chainlink;chainlink;chainlink) | **UNKNOWN** | 工厂验证通过; 具备Chainlink Aggregator Proxy; 底层OCR2是否启用Atlas SVR未确证 |
| 15 | `0x754c962f...22fa91` | USDC | cbETH | 0.7700 | `0xEfbEac81...7Ef6B7` | 2 (chainlink;chainlink) | **UNKNOWN** | 工厂验证通过; 具备Chainlink Aggregator Proxy; 底层OCR2是否启用Atlas SVR未确证 |
| 16 | `0x78d11c03...440971` | WETH | weETH | 0.9150 | `0xcE629400...Eef490` | 1 (chainlink) | **UNKNOWN** | 工厂验证通过; 具备Chainlink Aggregator Proxy; 底层OCR2是否启用Atlas SVR未确证 |
| 17 | `0x7fc498dd...64929a` | EURC | cbETH | 0.8600 | `0x8C87DbD7...80fE2F` | 3 (chainlink;chainlink;chainlink) | **UNKNOWN** | 工厂验证通过; 具备Chainlink Aggregator Proxy; 底层OCR2是否启用Atlas SVR未确证 |
| 18 | `0x84662b4f...cdfe8c` | WETH | cbETH | 0.9450 | `0xB03855Ad...21d9E6` | 1 (chainlink) | **UNKNOWN** | 工厂验证通过; 具备Chainlink Aggregator Proxy; 底层OCR2是否启用Atlas SVR未确证 |
| 19 | `0x8793cf30...ba1bda` | USDC | WETH | 0.8600 | `0xFEa2D58c...93aFE4` | 2 (chainlink;chainlink) | **UNKNOWN** | 工厂验证通过; 具备Chainlink Aggregator Proxy; 底层OCR2是否启用Atlas SVR未确证 |
| 20 | `0x9103c3b4...191836` | USDC | cbBTC | 0.8600 | `0x663BECd1...9639B9` | 1 (chainlink) | **UNKNOWN** | 工厂验证通过; 具备Chainlink Aggregator Proxy; 底层OCR2是否启用Atlas SVR未确证 |
| 21 | `0x9b1946de...e47bce` | USDC | WETH | 0.8600 | `0x3342AA69...682927` | 2 (chainlink;chainlink) | **UNKNOWN** | 工厂验证通过; 具备Chainlink Aggregator Proxy; 底层OCR2是否启用Atlas SVR未确证 |
| 22 | `0xa066f389...b7f1f0` | USDC | wstETH | 0.8600 | `0x957e76d8...F2ce5F` | 3 (chainlink;chainlink;chainlink) | **UNKNOWN** | 工厂验证通过; 具备Chainlink Aggregator Proxy; 底层OCR2是否启用Atlas SVR未确证 |
| 23 | `0xa7813c75...3af2f6` | cbBTC | WETH | 0.9150 | `0x05D26184...B393dC` | 2 (chainlink;chainlink) | **UNKNOWN** | 工厂验证通过; 具备Chainlink Aggregator Proxy; 底层OCR2是否启用Atlas SVR未确证 |
| 24 | `0xa9b5142f...2edb0b` | EURC | WETH | 0.8600 | `0xE1bb8E5b...F14B37` | 2 (chainlink;chainlink) | **UNKNOWN** | 工厂验证通过; 具备Chainlink Aggregator Proxy; 底层OCR2是否启用Atlas SVR未确证 |
| 25 | `0xade6749e...03bfdf` | WETH | wstETH | 0.9650 | `0x4A11590e...77Ca65` | 1 (chainlink) | **UNKNOWN** | 工厂验证通过; 具备Chainlink Aggregator Proxy; 底层OCR2是否启用Atlas SVR未确证 |
| 26 | `0xdb0bc9f1...a1b535` | USDC | rETH | 0.8600 | `0x7E1136C0...58b228` | 3 (chainlink;chainlink;chainlink) | **UNKNOWN** | 工厂验证通过; 具备Chainlink Aggregator Proxy; 底层OCR2是否启用Atlas SVR未确证 |
| 27 | `0xdba352d9...15cd0c` | USDC | cbETH | 0.8600 | `0x4756c26E...8F9425` | 3 (chainlink;chainlink;chainlink) | **UNKNOWN** | 工厂验证通过; 具备Chainlink Aggregator Proxy; 底层OCR2是否启用Atlas SVR未确证 |
| 28 | `0xdc69cf2c...41c165` | WETH | rETH | 0.9450 | `0x05f73c99...6098f2` | 1 (chainlink) | **UNKNOWN** | 工厂验证通过; 具备Chainlink Aggregator Proxy; 底层OCR2是否启用Atlas SVR未确证 |
| 29 | `0xf7e40290...719561` | EURC | wstETH | 0.8600 | `0xa54122f0...f454F4` | 3 (chainlink;chainlink;chainlink) | **UNKNOWN** | 工厂验证通过; 具备Chainlink Aggregator Proxy; 底层OCR2是否启用Atlas SVR未确证 |
| 30 | `0xfd0895ba...a0cfea` | WETH | weETH | 0.9450 | `0xcE629400...Eef490` | 1 (chainlink) | **UNKNOWN** | 工厂验证通过; 具备Chainlink Aggregator Proxy; 底层OCR2是否启用Atlas SVR未确证 |
| 31 | `0xfdde1b6d...bb2d69` | USDC | WETH | 0.8600 | `0x0A8C46Ec...7FCF94` | 2 (chainlink;chainlink) | **UNKNOWN** | 工厂验证通过; 具备Chainlink Aggregator Proxy; 底层OCR2是否启用Atlas SVR未确证 |

---

## 四、低成本 / 资金占用 / 可达净收益 UNKNOWN 清单与判定
依据顾问指示与第一性原理，对 SVR/OEV 维度的工程与收益要素进行审定：

| 项目 | 状态 / 数值 | 判定理由与证据源 |
|---|---|---|
| **接入成本** | **UNKNOWN** | 官方 Atlas/SVR 开源 SDK 供免费研究（$0），但 Base 生产级拍卖接入须专用中继/质押，官方未公开固定免费接入数字 |
| **资金占用** | **UNKNOWN** | 参与 OEV 竞拍需抵押保证金或在出价交易中锁定清算本金，未获取真实竞拍合约 ABI 无法测算资金占用天数/利息 |
| **最低出价 / 费率** | **UNKNOWN** | FastLane Atlas 拍卖机制依据目标清算毛利动态竞价，无链上实测交易日志支持前不能套用固定比例 |
| **残余清算机会** | **NONE_VERIFIED** | 缺少拍卖更新后仍处于不健康状态且被外部二次清算的链上真实样本；无样本一律禁止开发与回填 |
| **可达净收益** | **$0 (暂定) / UNKNOWN** | 在未确证存在可穿透拍卖的利润窗口前，机械计算分成属于过度工程化，暂定为不可达 |

---

## 五、官方机制与准入门槛调研（Chainlink SVR / FastLane Atlas）
1. **Chainlink SVR (Smart Value Recapture)**:
   - 旨在捕获预言机价格更新带来的套利/清算收益。
   - Base 上的 Morpho 市场主流采用标准 Push-based `MorphoChainlinkOracleV2`，通过 `latestRoundData()` 读取。
   - 官方支持链列表中未专门公示 Base 上的免许可 SVR 拍卖池，按规范要求不外推否定，列为 `UNKNOWN`。
2. **FastLane Atlas 拍卖协议**:
   - 专为 MEV/OEV 设计的执行抽象层。
   - 接入需集成 Atlas SDK/Bundler，实盘参与须竞价与质押。
   - 目前在 Base 上针对 Morpho 蓝池清算的官方集成未公开固定免费端点。

---

## 六、全量 241 逐市场明细表与文件索引
全量 241 行逐市场完整对照已生成至标准化文件：
- **全量 241 行 Markdown 详表**: [`MARKET_241_SVR_OEV_TABLE.md`](ops/c2/gen/g3-svr-oev-nevm-20261014T0745Z/MARKET_241_SVR_OEV_TABLE.md)
- **全量 241 行 CSV 详表**: [`market_241_svr_oev_census.csv`](ops/c2/gen/g3-svr-oev-nevm-20261014T0745Z/market_241_svr_oev_census.csv)
- **全量结构化 JSON 数据**: [`market_241_svr_oev_census.json`](ops/c2/gen/g3-svr-oev-nevm-20261014T0745Z/market_241_svr_oev_census.json)
- **唯一 Oracle 去重汇总表 (227行)**: [`unique_oracles_summary.csv`](ops/c2/gen/g3-svr-oev-nevm-20261014T0745Z/unique_oracles_summary.csv)
- **唯一 Feed 去重汇总表 (127行)**: [`unique_feeds_summary.csv`](ops/c2/gen/g3-svr-oev-nevm-20261014T0745Z/unique_feeds_summary.csv)
- **完整哈希与元数据**: [`manifest.json`](ops/c2/gen/g3-svr-oev-nevm-20261014T0745Z/manifest.json)

---

## 七、自审计与证据哈希
- **生成时间戳**: 2026-10-14T07:55:00Z (asof: 2026-10-14)
- **输入源 SHA256**:
  - `collateral_registry.oracle_typed.json`: `b690d78c2c0a3386ef6a535453b233a63aacfaa294612a0527639002df134f42`
  - `T1-G2-PHASE1-MARKETS.json`: `ad64c25ea28af2efbec02529de22466c5ef9990533b6e7813fcfff84e7bd1c84`
- **输出文件 SHA256**:
  - `market_241_svr_oev_census.csv`: `c307e41ebcaddac9c9f069ad6d0bf46b220a9b1cd03fb77043abfcbe69823023`
  - `market_241_svr_oev_census.json`: `72498ee8ac04ee10f3eb030d770e2c6f264446b37e2cb2b5916254d3eb8db6c6`
  - `MARKET_241_SVR_OEV_TABLE.md`: `d7f74b75820b784ebb746268ca0fe7bc23279764360509585d523e217aaaa703`
- **环境安全合规**:
  - 链上 RPC 调用数: **0**
  - 数据 API 调用数: **0**
  - 外部 HTTP 消耗数: **0**
  - 进程内存消耗: **< 150 MB**
  - 严守只读，未修改任何既有生产代码/原注册表/白名单/参数
