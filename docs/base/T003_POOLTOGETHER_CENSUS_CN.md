# T-003 PoolTogether V5 清算普查：首轮证据与覆盖边界

**结论：证据不足，未完成历史普查。** 首轮取得 Base 当前 Tpda factory 的 91 个 pair、一个真实 swap 样本、factory 首次有代码区块和 PairCreated ABI topic 核验。未扫描部署至截止区块的连续历史日志；不据单样本推断总体盈利、执行者集中度或长期无人竞拍。

## 可复核部署与事件证据

Base chainId 为 8453，当前官方 TpdaLiquidationPairFactory 为 `0x8557a9a33b573dc4403708c5a8746a52648374ea`。官方资料见 [Base 部署页](https://dev.pooltogether.com/protocol/deployments/base/)、[factory 参考](https://dev.pooltogether.com/protocol/reference/liquidator/tpdaliquidationpairfactory/) 和 [Base subgraph 配置](https://github.com/GenerationSoftware/pt-v5-subgraph/blob/main/subgraph.base.yaml)。官方 subgraph 的 `startBlock=14506826` 是索引起点，不是部署区块。T-003 二分查询 `eth_getCode` 得到当前 factory 首个有代码区块 14506825，前一区块 14506824 无代码，head code 为 4369 bytes。旧版本/迁移 factory 尚未验证，所以此地址不能代表全部历史。

PairCreated ABI 有冲突：官方 factory 文档/浏览器 ABI 的 `targetAuctionPeriod` 为 `uint64`，官方 subgraph YAML 写为 `uint256`。真实 receipt `0xbfe2cf...0dba30`（block 18474762）中观察到 `uint64` topic `0x57c71cbc...ea2ed966`，选定首 10 块窗口没有相关日志；另一个 `uint256` topic `0x22c79405...98ef189` 在该 receipt 未出现。这个 receipt 足以裁定样本事件 ABI，不代表历史扫描已覆盖。

官方 Pair 清算事件为 `SwappedExactAmountOut(address,address,uint256,uint256,uint256,bytes)`，topic `0x6abc2d...b2c3555`；逐笔归因还取 transaction 的 `from`、被调用地址、block、receipt。pair 本体事件的 sender/receiver 是执行合约地址，不等于外部交易发起者。

## 首轮链上样本

官方 `totalPairs()`/`allPairs(uint256)` 枚举得到当前 factory 的 91 个 pair，枚举截止快照 head 为 52343327。针对 pair `0xf5ff76acf3a54fb8ffe75b31a4aff85e25ce48d9` 的 `lastAuctionAt` 定位，在 `[51666919,51666928]` 十块窗口发现一笔 swap：block 51666924，tx `0x401754b59462903c1b2927f10612219a8ff0bbc6e60b2c4032687b63aa5aca2a`。交易 `from=0xe9ae...07b57`，`to=0x7452...6ee42`；pair 事件 sender/receiver 都是后者。输入/输出原始量和 token decimals 在外置样本 JSON 保存。

该 tx receipt 的 `gasUsed=2,693,976`、`effectiveGasPrice=6,500,000 wei`，L2 执行费为 17,510,844,000,000 wei；`l1Fee=4,508,410,930 wei`，同时存在 `l1GasUsed`/`l1GasPrice`。receipt 没有 `operatorFee`，所以 `gas_total_known_wei=null`，完整 gas 成本未知。交易包含 5 个 pair swap 事件，gas 是整笔交易成本，不可重复归给每个 pair 或视为该 pair 独立净利。

同块 DEX 成交兑换/滑点与原生币 USD 价格没有核实，`gross_profit_usd`、`net_profit_usd` 均为 null。pair `lastAuctionAt` 从 1786967005 到成交时间 1790123195，相差 3,156,190 秒；这只表示距上次 auction 的时间，不是已证明的“可盈利持续时间”。

## 覆盖、预算与可行性

durable `rpc_usage_state.json` 记录 225 次调用；T-002 RpcPool 的独立 ledger 记录 9 次，三个 probe ledger 合记 8 次。缺少 seed 来源和逐请求 ID，无法证明这些是否已计入 durable counter，因此精确去重总数未知；已登记计数界为 225–242，不把 225 声称为全来源去重总数。外置 `T003_RPC_USAGE.json` 区分 durable method counts 与 ledger totals，范围见 `coverage_manifest.json`。真实样本不是连续区间覆盖，故覆盖比例未知。基于已观测的当前 factory 代码区块 14506825 至 pair 清单 head 52343327，包含 37,836,503 个区块。按实测单次 `eth_getLogs` 只接受至多 10 块的当前能力，一个事件 filter 需要 3,783,651 个请求，0.5 RPS 约 87.58 天；按官方 Alchemy 文档 Base 每次 `eth_getLogs` 60 CU 假设约 227,019,060 CU。多个事件地址/filter 会继续增加。该计算是容量估算，不声称网络上限永久不变。

Alchemy Base 实测十块成功、十一块失败；T-002 记录更广跨度探测也观察到十块成功、十一块及更大范围失败。公共 Base/OP 端点不可用。配置为 OP 的环境别名曾返回 chainId 8453 而非 OP chainId 10，因此没有用它采 OP；本轮不列 OP 覆盖。官方 free tier 文档列 `eth_getLogs` 60 CU 及 Base range 10：[Alchemy eth_getLogs](https://www.alchemy.com/docs/chains/ethereum/ethereum-api-endpoints/eth-get-logs)。若可用额度充足，30 天 Base 单 filter 粗估 129,600 请求、7.776M CU、0.5 RPS 下约 72 小时，理论上可能落在 30M CU 月档内；须先确认共享账户余额并确认不同 filter 的请求数。

## 可回答与不可回答的问题

可回答的只有当前 factory 在枚举时有 91 个 pair，以及该 pair、该十块窗口内有一条真实 swap 的逐笔事件证据。当前证据不能产出全样本执行者 top-1/3/5 集中度、净利中位数/P90、从盈利窗口到成交的间隔、长期无成交 pair 列表或其原因；样本仅一笔且收益不可定价。任何此类总体数字保持未知，不能用短样本外推，也不把当前价格冒充同块价格。

建议下一阶段先核实所有历史 factory 版本和 OP chainId=10 端点，再取得足够的 `eth_getLogs` 范围/额度，对部署到目标截止区块分段扫 PairCreated、pair swap 与 DEX 事件，逐段保留 checkpoint；join 历史 block/receipt/同块价格后再计算统计。全程保持只读，不涉及签名、部署或资金。

## 可复跑实现

- `tools/t003_pooltogether_census.py`：带 manifest 校验、只读 RPC allowlist、持久调用预算、低频请求、日志续扫、参数化 checkpoint、去重与覆盖记录。
- `tools/t003_pair_inventory.py`、`tools/t003_factory_deploy_block.py`、`tools/t003_validate_factory_log.py`、`tools/t003_live_sample.py`、`tools/t003_receipt_fee_check.py`：只读 inventory、部署区块、事件 topic、样本与 fee 核验。
- `schemas/t003_census_record.schema.json` 与 `tools/test_t003_pooltogether_census.py`：记录 schema 和 mock 故障/续扫测试。
- 原始链上小样本及 checkpoint 位于 `/Volumes/My Passport/Local-Migrations/base-research-data/T-003/`；目录和逐文件字节用量记入独立账本。没有保存 RPC URL 或凭据。
