[BLOCKED] T-001 首轮未覆盖30天统计；OP错链

已交付 `docs/base/T001_ENTRY_MATRIX_CN.md`、`docs/base/T001_POOLTOGETHER_ADDRESSES.json` 与本任务独有 RPC 台账 `ops/t2/base/T001_RPC_USAGE.json`。矩阵覆盖章程四类对象 × Base/OP 八格，标明官方入口、观察来源、原子资金闭合机制、30 天样本缺口和普查初判。没有把未知事件量或执行者数写成 0；目前只有“入口/机制层面值得进入”判断，不代表收益结论。

**给 T-003 的可执行交接：** Base PoolTogether V5 当前官方 `TpdaLiquidationPairFactory` 为 `0x8557a9a33b573dc4403708c5a8746a52648374ea`，router 为 `0xa9c937a0d1d22ad79099aea10efa62a270dfc22c`。Alchemy 只读证据返回 chainId `0x2105`、factory 运行时代码 4369 bytes、SHA256 `393cc4d9eb8c9af1be8531e4b9a27367e25ed7e194b892e141e96ef129a0e452`，head `0x31eb15e`。官方 subgraph 给 factory/router 的 `startBlock=14506826`，此数只是 indexing boundary，未确认合约部署区块。地址和事件签名/topic0 已在 JSON manifest 中，足以先启动 Base 普查。

PoolTogether 清算计数应以每个 Pair 的 `SwappedExactAmountOut(address,address,uint256,uint256,uint256,bytes)` 为主源（直接 pair 调用也会发出），router 同名事件提供 pair、sender、receiver、deadline 补充字段；通过 factory 的 `PairCreated` 从部署起点发现 pairs。官方 factory 文档/浏览器 ABI 与官方 subgraph YAML 在 `targetAuctionPeriod` 的 uint64/uint256 类型存在冲突。block 18474762 的 raw factory log 已验证 topic0 为 uint64 版本，详细 topics/data 在 JSON manifest 与外置脱敏 evidence JSON 中；subgraph signature 不匹配该 raw log。老 factory/迁移历史、pair 全集和 Base 近 30 天清算次数/唯一执行者仍未完成。

OP 官方部署表列 factory `0x80F86691632d9863E6bCaa472e5c34574F77c7D1`、router `0x7766b5E6839a1a218Fc861b0810C504490876136`，但安全读取本机配置变量 `RPC_OP_ALCHEMY_HTTP` 后，`eth_chainId` 实际为 `0x2105`（Base），该地址在错误链检查的 code 为 0 bytes，故不能说明 OP 地址失效或协议不活跃。公共 `https://mainnet.base.org` 对只读请求返回 HTTP 403；OP 公共端点诊断未得到可留存响应。OP 活性、事件量、执行者数均标“证据不足”，需用真实 chainId=10 的端点续核。

30 天量/执行者数的覆盖：8 格均未在本任务完成全量事件、订单或市场普查，全部证据不足。T-002 探测文档 `wt-base-T002/docs/base/T002_RPC_CAPABILITY_CN.md` 记录 Alchemy Base `eth_getLogs` 10-block 范围成功、11-block 失败；探测原始记录在 `base-research-data/T-002/T002_CAPABILITY_PROBE.json`。公共端点在本环境无法提供读数，OP 配置变量实测连接 Base。T-001 首轮 3000 次调用预算仅用于初始探测，本轮未据此开展 30 天全量统计。按约 2 秒一个 Base 区块估算，30 天约 1.296M 区块；Alchemy 每次最多 10 blocks，单个过滤器约需 129,600 次日志调用。按 T-002 记录的 60 CU/次估算约 7.78M CU/过滤器，低于文档记录的 30M CU 额度，但按 0.5 RPS 约需 72 小时/过滤器（理论估算，非实测；多地址查询和服务端限制需另核）。这不是永久不可完成的结论；后续可由一级安排更长的扫描窗口/额度，或寻找免费且可核验的索引入口。UniswapX API 入口会受缓存、速率和最低报价门槛影响；Morpho/Euler/Moonwell/Aave 必须按市场或 vault 逐一列全集后才有可解释的分母。已核对官方来源：PoolTogether deployments/reference/subgraph，Morpho addresses/Blue/flash loans，UniswapX deployments/API supported chains，Euler addresses/liquidations，Moonwell contracts，Aave Pool 文档，链接均列在矩阵。

**实际只读 RPC 证据（未打印 URL/key）：**

- 端点变量名只读检查：`RPC_BASE_ALCHEMY_HTTP`、`RPC_OP_ALCHEMY_HTTP` 均有定义（只记录变量名）；权限 `600`。
- Alchemy Base：`eth_getCode` 返回 `code_bytes 4369`；`eth_blockNumber` 返回 `0x31eb147`。后续链 ID/高度/code 快照：`chainId 0x2105`、head `0x31eb15e`、code 4369 bytes。
- 配置的 Alchemy OP：`chainId 0x2105`、head `0x31eb162`、指定地址 code 0 bytes；识别为错误链 RPC。
- 其余 Base 地址抽样（同一 chainId 8453 RPC）：Morpho Blue code 15623 bytes，检查后 head `0x31eb1b7`；Moonwell Comptroller code 1412 bytes，head `0x31eb1ba`；UniswapX V3 DutchOrderReactor `0x000000008a8330B5d1F43A62Bf4C673A49f27ba0` code 17206 bytes，head `0x31eb1bc`。
- 单次 factory `eth_getLogs`（Base block `0x119e70a`–`0x119e713`，共 10 blocks）返回 1 条 PairCreated raw log：topic0 `0x57c71cbc...ed966`，tx `0xbfe2cf67...0dba30`；以此裁定 deployed event 使用 uint64 字段版本。
- `https://mainnet.base.org` 请求返回 HTTP 403。没有调用付费 API 或进行交易。
- 用量计数保存在 `T001_RPC_USAGE.json`；成功可见的 Alchemy 请求 37 次（Base 26、配置 OP 变量 11），公开端点/静默诊断尝试另列；总量远低于初始 3000 调用预算，方法节奏在端点之间至少间隔 2.1 秒。脱敏 RPC 证据 JSON 与可复跑脚本位于外置 `base-research-data/T-001/`；最终复跑输出 Base `chainId=0x2105`、head `0x31eb253`、四个 Base 地址的 code bytes 与 PairCreated sample_count=1；OP 变量仍返回 `chainId=0x2105`、head `0x31eb25c`。

官方来源：

- [PoolTogether Base deployments](https://dev.pooltogether.com/protocol/deployments/base/)、[Optimism deployments](https://dev.pooltogether.com/protocol/deployments/optimism/)、[factory ABI](https://dev.pooltogether.com/protocol/reference/liquidator/tpdaliquidationpairfactory/)、[pair ABI](https://dev.pooltogether.com/protocol/reference/liquidator/tpdaliquidationpair/)、[router ABI](https://dev.pooltogether.com/protocol/reference/liquidator/tpdaliquidationrouter/)、[official Base subgraph config](https://github.com/GenerationSoftware/pt-v5-subgraph/blob/main/subgraph.base.yaml)。
- [Morpho contract addresses](https://docs.morpho.org/developers/contracts/addresses/)、[Blue interface](https://docs.morpho.org/developers/contracts/blue/)、[flash loans](https://docs.morpho.org/learn/concepts/flashloans/)。
- [UniswapX deployments](https://github.com/Uniswap/UniswapX/blob/main/deployments.md)、[UniswapX API supported chains](https://developers.uniswap.org/docs/trading/swapping-api/supported-chains)。
- [Euler addresses](https://docs.euler.finance/developers/contract-addresses/)、[Euler liquidations](https://docs.euler.finance/learn/liquidations/)、[Moonwell addresses](https://docs.moonwell.fi/moonwell/protocol-information/contracts)、[Aave Pool](https://aave.com/docs/aave-v3/smart-contracts/pool)。

**边界与续作：** 地址部署区块/历史 factory 迁移及 30 天实测量尚未在 T-001 独立完成；PairCreated topic 已由 raw log 核实并交接 T-003，30 天全量未在本轮覆盖；T-001 初始 3000 次调用预算是首轮探测预算，不是用户硬限制。后续可由一级安排扩大扫描，或采用免费且可核验的数据入口。OP 仍需更正端点链 ID 并独立核实。没有在节点、资金、钱包、feed、RH/U26D 或共享状态板上执行操作。
