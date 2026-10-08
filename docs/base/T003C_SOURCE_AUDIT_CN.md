# T-003c 双来源抽样对账规范

## 当前准备范围

本任务为 T-003b 的独立来源审计。在线请求暂未开始，必须等一级确认 T-005 统一 RpcPool 与 Blockscout 路由通过后才能抓取数据。正式适配器只能调用该客户端并回传 ledger `request_id`；不得在本工具或测试里另建 HTTP/RPC 连接或计数器。T-005 接口若不提供 Blockscout 请求能力，则先由一级裁定接口扩展，不允许绕过台账。

首选抽样过滤器是已知有真实成交的 Pair `0xf5ff76acf3a54fb8ffe75b31a4aff85e25ce48d9`，区块闭区间 `[51666919,51666928]`，比较 Blockscout 与 public RPC 对同一 pair 地址、同一 topic、同一区间返回的全部日志。该窗口已由 T-003 首轮定位到区块 51666924 的 swap，适合验证有数据时的字段一致性。另选 Base 当前 factory `0x8557a9a33b573dc4403708c5a8746a52648374ea`，对 block 18474762 附近的 `PairCreated` 作相同比较，验证 uint64 topic。两来源必须单独保留，不一致不得取并集。

## 规范化与完整性

每条日志的比较字段固定为 `transactionHash`、`logIndex`、`blockHash`、`address`、`topics`、`data`。哈希、地址、topic 和 data 统一小写；`logIndex` 转整数语义的最短十六进制形式；按 `(blockHash, transactionHash, logIndex)` 排序并以 SHA-256 对 compact canonical JSON 计算摘要。缺少 blockHash 时 fail closed，要求来源补证或把该窗口标为不可判定，不得制造值。两份快照必须冻结同一 address/topic/cutoff，且各自 index head 不低于 cutoff。

每个来源的快照必须带来源别名、冻结的 address/topic、请求起止区块、服务端 cutoff/index head、页数、分页完成标记和 T-005 ledger request IDs。两来源 cutoff 必须相等。任一来源分页失败、返回错误 envelope、页数缺失、cutoff 低于 `to_block`、index head 低于 cutoff、过滤器/范围不同或没有 request ID，结果即为不可对账；空 list 只有在明确完整且区间覆盖到 cutoff 时才可解释为零条。分页时记录每页参数/响应摘要与原始响应，避免只保留汇总条数。

状态只有 `MATCH`、`MISMATCH` 或未生成结果（输入不完整时抛出错误）。MISMATCH 输出双方独立条数、hash 和逐条差异，不产出 union。发现差异后按来源分别检查分页、索引延迟、地址/topic 参数、canonical block hash 与返回窗口；必要时等待 cutoff 后重查同一窗口，不能以多数票/并集补成“全量”。

## PoolTogether 官方部署与事件版本

- 官方 Base 部署文档列当前 `TpdaLiquidationPairFactory=0x8557a9a33b573dc4403708c5a8746a52648374ea`，router `0xa9c937a0d1d22ad79099aea10efa62a270dfc22c`；该文档的 Deprecated 清单中包含旧 PrizeVaultFactory、ClaimerFactory/Claimer、VaultBoosterFactory，但没有列出旧 LiquidationPairFactory。
- 官方 factory ABI 文档的 `PairCreated` 类型为 `uint64 targetAuctionPeriod`、`uint192 targetAuctionPrice`、`uint256 smoothingFactor`。首轮链上日志与该类型/topic 相符。
- 官方 Base subgraph YAML 的 factory source `startBlock=14506826` 是索引开始边界，并不能单独证明 factory 部署高度；YAML 的 PairCreated schema 写成 `uint256,uint192,uint256`，与官方 ABI 文档/首轮链上事件冲突。因此 subgraph 只可当独立交叉计数候选，不能作为唯一证据，也不能用其不同 topic 对比链上 uint64 event。
- 当前查到的官方部署资料不能证明历史旧版 factory 不存在。T-003b 应再核对官方 deploy repos、BaseScan/Blockscout 创建者与代码创建记录及 pair creation traces/logs；没有证据时结论写“历史旧 factory 未证实”，不要把当前 91 pairs 推成历史全集。不得把其它 deprecated 工厂地址误认成 liquidation pair factory。

官方来源：

- [PoolTogether Base deployments](https://dev.pooltogether.com/protocol/deployments/base/)
- [PoolTogether factory reference](https://dev.pooltogether.com/protocol/reference/liquidator/tpdaliquidationpairfactory/)
- [PoolTogether pt-v5-subgraph Base configuration](https://github.com/GenerationSoftware/pt-v5-subgraph/blob/main/subgraph.base.yaml)
- [PoolTogether pt-v5-cgda-liquidator source repository](https://github.com/GenerationSoftware/pt-v5-cgda-liquidator)
- [Blockscout Base API docs](https://docs.blockscout.com/devs/apis/rpc)

## 执行后证据位置

原始 API 页面/分页响应、cutoff/head 快照、两边独立 envelopes、comparison JSON 与 request IDs 一律保存在外置 `/Volumes/My Passport/Local-Migrations/base-research-data/T-003c/`。仓库仅保留代码、mock 测试、方法说明和报告。当前目录的 `tools/t003c_source_audit.py` 只负责规范化及比较；在线适配代码要在 T-005 通过并明确接口后补齐。
