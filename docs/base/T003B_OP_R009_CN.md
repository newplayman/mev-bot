[DONE] R-009 OP PoolTogether 地址日志小样本：PRO 分页可用；仅完成一个高活跃 WETH/WETH pair，整体机会净收益仍未证实。
证据：pair `0xe288c8a0cebaca52e68b1414b03fe0625af0698c` 取得 801 条 Swap 日志（block 149140506–157940999），最后游标为空；3 笔 `tx.from` 指向同一 EOA。
限制：两笔 receipt 核验失败，无法确认 WETH 转账、L2/L1 费用或净 ETH 收益；日志 amountOut−amountIn 不是 PnL。
下一步：如继续，只补可审计的 receipt/内部 native 流证据，再扩到其他 pair；本报告未做 74 pair 全量普查。

## 来源与方法

OP 主网官方部署页列出 PoolTogether TpdaLiquidationPairFactory 地址 `0x80F86691632d9863E6bCaa472e5c34574F77c7D1`；官方 factory reference 描述 pair 创建与查询接口。读取均为只读，经 `RpcPool` 的 Blockscout PRO 地址日志接口及 OP 公共 RPC 完成，没有调用 Base PRO、Alchemy 或交易接口。

- [PoolTogether Optimism deployments](https://dev.pooltogether.com/protocol/deployments/optimism/)
- [TpdaLiquidationPairFactory reference](https://dev.pooltogether.com/protocol/reference/liquidator/tpdaliquidationpairfactory/)
- [TpdaLiquidationPair reference](https://dev.pooltogether.com/protocol/reference/liquidator/tpdaliquidationpair/)

数据时间：外置原始记录 UTC 2026-10-08 19:12–19:18；链 ID 10。所有页面响应和分页游标均保存于 `/Volumes/My Passport/Local-Migrations/base-research-data/T-003b/OP-r009/`，分页汇总为 `pair_weth_weth_pagination_checkpoint.json`。页面逐个保存请求/尝试 ID、时间、响应哈希和游标；日志正文没有拷入仓库。

## 覆盖结果

- factory 地址首页面返回 50 条 `PairCreated` 记录，游标仍在 block 120450343 / index 50。它只是第一页，不代表 74 个 pair 的完整枚举。
- 两个近期新建 pair（`0x27e481e9f56a2f30b34eb14f2864ec8f3ad8cb10`、`0x8c078451d631d00d0aebc6b5fa0de7de1d762624`）各取一页，均为 0 条日志。这只说明所查 pair 当前未返回事件，不说明其他 pair 无活动。
- 优先检查的同币 WETH/WETH pair `0xe288c8a0cebaca52e68b1414b03fe0625af0698c`，topic 为 `0x6abc2d6699315cdd965afdaa01e9bfd32b512397f6ed431a17b64af87b2c3555`。首页面 50 条，后续 16 页全部成功，总计 801 条、801 个不同交易，block 范围 149140506–157940999，最终 `next_page_params=null`。这是该 pair 在返回历史中的完整分页结果，不是全 factory 覆盖。
- 801 条事件记录的 sender/receiver indexed topic 各有 9 个不同地址。该 topic 身份不等于交易发送者：首三笔交易经 OP 公共 RPC 查询后，`tx.from` 均为 `0x97cefd7176c68d2156e2382bf3cc195e1fed5c1b`，`to` 均为 `0xe3d7b0ce028d502a8af00637244296d29fec7821`。这三笔样本不能外推到全部 801 笔。
- 外置检查点统计 801 条事件的 `amountOut > amountIn`，事件差额总和 `725333827937268973` raw units；它只是池事件字段之间的差，不是交易账户净收益、净 ETH 或可实现套利收益，不能用作盈利结论。

## 请求与收据证据

首批地址日志页 request IDs：factory `1a30678373254afbabb6af629a85ef70`；近期 pair 页面 `31b7d91c97464a6392053d480c25dfe8`、`33d926f1f6564b76948b6b61a5f61f77`；WETH/WETH 首页 `9bab4d0e7d604bd9b9da06421fb1c78a`。续页的 16 个 request IDs、attempt IDs、响应 hash 和 cursor 均在外置 checkpoint 中。首笔页面 credits_remaining 为 99,840，最后续页为 99,360；接口没有提供可确认的单请求 credits-used 字段。

三笔 `eth_getTransactionByHash` 公共 RPC 请求 IDs：`34506eb79dea4ac39895665825d58691`、`9942ec55a6024be08a3697c6b2c87611`、`3b9595ddedd64326bb8e6fc0972e1e83`；三笔均返回交易元数据。

随后两笔 `eth_getTransactionReceipt` 查询失败（外置结果记录为 `RpcCallError`）；一次 OP 公共节点查询样本对应的 request IDs 为 `ec1852126b5244619ab583f2c8e52b58`、`c4773eeef7d94c8da238b0e3837f51d9`。失败结果没有 receipt body，所以无法核验 WETH `Transfer`、receipt gas/费用或 L1 data fee。对 `rpc_pool.py` 路由检查确认 `eth_getTransactionReceipt` 不属于 `HISTORICAL_STATE_METHODS`，不受历史 archive 深度守卫；canonical ledger 明确记录这两次请求已发往 `op_publicnode`，均以 `HTTPError_403` 结束（begin/error 成对记录），不是本地守卫拒绝。池内端点当时 chain ID 校验已在此前交易查询成功。首次调用脚本命令来源未能从仓库或外置结果确认。没有继续重试、切到 Alchemy 或扩展 receipt 请求。

## 结论与缺口

已证明 OP Blockscout PRO 地址日志分页可用于小规模历史读取，且一个 WETH/WETH 活跃 pair 有 801 个已分页事件及 3 笔交易发送者样本。尚无证据证明任何事件造成实际净利润；没有 receipt/费用/最终资产流核验，也没有全量 pair、完整参与者或执行者画像。继续价值最高的是修复/确认 OP 公共 RPC 的只读 receipt 可用性并补同一批最多两笔交易的 receipt 与 WETH/ETH 费用闭环；若仍不可用，就把盈利结论保持为未知，不用事件差额代替。


## R-007 receipt addendum

在后续R-007获准的只读检查中，OP公共RPC对两次receipt请求的HTTP 403由Blockscout PRO补证了其中第一笔：`0xde00ae7d54892e97e29f03216257b41977a43cfee19377e815aacde7007993fa`。外置响应目录 `/Volumes/My Passport/Local-Migrations/base-research-data/T-003b/OP-r007-receipt/` 包含transaction、logs、token-transfers和internal-transactions四份完整响应与各自请求元数据。四次PRO请求ID为 `72bb578b82f54a279c5209c47dff91c5`、`37470eaa6a6a4333bfa9b0c9e723f222`、`379d09e25b184ea3bb7843e468046bd6`、`2b06be1a11b74a6d9dc13842eec23e9f`。

该笔成功交易的sender收到851780831273 wei WETH，Blockscout记录执行gas费21032254945 wei及L1 data fee 90287797127 wei，总费111320052072 wei。若按WETH可1:1赎回ETH计值，fee-adjusted结果为740460779201 wei ETH-equivalent；它不是native ETH收款，且仅代表这一笔。详情、转账闭环、空internal-transactions页、credit剩余以及client ledger ID见 `ops/t2/base/REPORT-T003b-OP.md` 本线R-007小节。


## R-008 OP factory 与活跃 WETH/OP 增量

由原factory地址日志页的下一cursor补24条后，factory address logs累计74条PairCreated、74个唯一pair地址；每条topic0符合PairCreated签名，data中的`targetAuctionPeriod`按官方ABI为`uint64`解码有效，最终cursor为空。factory分页汇总、完整地址列表和request metadata见外置 `T-003b/OP-r008-history/factory_paircreated_coverage.json`。

从其中抽取WETH/OP两个pair `0x7819d285f096ec6f9598463efbd8297615ead0a3`、`0xbb15bce7e4a076d2606838dcee60de84f06b0611`，各只取一页，分别有50条SwappedExactAmountOut日志；两页均有next cursor，所以只能证明抽样窗口内近期活跃。对第一个pair的最新事件只核验一笔交易：`0x1edb0d055efc4ce2beafd83262de81c95573c4fa47112c6d7424edada19bdb49`。transaction status为ok，tx.from收到7,229,896,199 wei WETH；actual total fee为1,878,818,235 wei，其中执行fee 321,945,780 wei、L1 fee 1,556,872,455 wei。按1:1 WETH/ETH计值差额是5,351,077,964 wei ETH-equivalent，但不是native ETH收款或已证明全项净利。

Blockscout internal-transactions首页返回50项且均`value=0`，但还有cursor。唯一一次继续页请求遇到canonical-ledger记录的`HTTPError_500`，未重试，故native内部流仍不完整、净ETH保持unknown。本轮7 PRO地址日志/交易查询请求ID、原文路径、cursor、失败记录及两项安全分页测试均见 `ops/t2/base/REPORT-T003b-OP.md` 的R-008节。
