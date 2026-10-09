[DONE] T-008
结论：离线分层完成，78 个市场里 47 个近 30 天有清算；26 个近 30 天活跃市场的 API 清算者地址数 ≤2，但通常只有 1–3 笔事件，不能据此认定竞争弱。
机会证据：R017 30 笔最终样本有 1 笔相邻健康状态在清算前 6–7 块跨线；该市场共 57 笔/90天、15 个清算者地址，样本不足以推断普遍延迟。
有限验证：三个市场均与 T009 当前不健康仓位重叠且为 ChainlinkOracleV2。PT 按正确 Pendle ABI 验证到期后可将 8.2343584847 PT 预览兑换为同量 SY 与 USR；从 USR 到 USDC、可执行性与净收益仍未知。RLP 未证明 Base 上存在同链即时赎回路线；sAMM 旧错误 collateral quote 全部作废。
待批：无；PT 的 PT→SY→USR 官方适配/只读预览成立，但最终 USDC 变现、真实 SY backing 和净现金流未验证；RLP 的赎回路径未能复核，Base 同链适配未知。当前没有候选证明净利大于 gas 与竞争者 ≤2。

## 分层结果

冻结输入是 R016 官方 Morpho GraphQL Base `marketTransactions`：coverage metadata 为 3,224 条、17 页，页内事件行数合计 3,224，marketId/log key 去重后 3,224、冲突 0。`coverage_summary.json` SHA-256 `58e9960bba61433c9cf83bd3dabdec7580e6b56349a00f8763b1d08b9a78a1db`；`scan_state.json` SHA-256 `c7a8e3e26d93b0c626e58ab645b5effa09e79130c06515670ffc99478779edca`。首轮误报 16 页是分析脚本初始页集选择错误，最终脚本读取全部 17 页后复核通过。

分组表列出每市场 90/30 天交易数、唯一 API 清算者地址数、Top1/Top3 份额、资产地址/名称/符号、LLTV、oracle 字段、R017 延迟样本数及分类。按最近样本最大时间戳往前 30 天划窗：78 市场中 47 个有事件；52 个市场 90 天内仅 1–2 个 API 清算者地址，其中 26 个近 30 天仍有事件。全部市场的逐行矩阵放在外置数据目录，不将稀疏市场小样本当作竞争者普查。

清算者较少且近 30 天事件最多的 5 个市场如下，数量仍很小：

| 抵押品 / 借款资产 | 90 天 / 30 天事件 | API 清算者地址 | 延迟样本 n |
|---|---:|---:|---:|
| WMTX / USDC | 4 / 3 | 2 | 0 |
| WETH / WETH | 3 / 3 | 2 | 0 |
| mwUSDC / USDA | 2 / 2 | 1 | 0 |
| sAMM-USDC/cUSDO / USDC | 2 / 2 | 1 | 0 |
| cbHYPE / USDC | 2 / 2 | 2 | 0 |

52 个候选中 26 个近期有活动；其余 26 个近 30 天为 0。前述 Top5 单市场 30 天最多只有 3 笔。API 清算者地址是执行地址计数，不代表独立受益者，也不证明无其他机器人竞争。

R017 延迟使用最终记录 `delay/meta/run_30_20261009T010150Z.json`，不是早期 checkpoint：30/30 事件样本、53/53 个状态快照成功。最终记录 SHA-256 `2eca5620a924498dabc3a9547cf834c1ab93a25b8991393e14b513639ece4367`；事件头 `event_headers_20261009T011456Z.json` SHA-256 `0785d9d73b846c658a44b962e482eed85072a2675d50a9bbcb87f5f6f3c1c926`。唯一相邻健康状态支持 ≥3 块观察的事件来自 market `0x3b3769cfca57be2eaed03fcc5299c25691b77781a1e124e7a8d520eb9a7eabb5`：90 天 57 笔、30 天 10 笔、15 个清算者地址；一笔 `<$100` 抽样在 N−7 健康、N−6 不健康，故仅报告跨线区间 6–7 块，不推断首次跨线时点或市场普遍延迟。事件 tx `0xdab55f8fa5c07f9448905f1c76a504394ebcd1475efb8dc0b9f25e579373c3cb`，N−7 position request `e9f2ccb3662943b488ca13a88f218140`，N−6 position request `0ec5fa3eab9d4ee58f0f75b29c383392`，N 块 header request `beb9eafa9e4f48d9819263cffe8835cc`。事件 API 当前 USD proxy 约 `$0.000068`，不能作为机会收益证据。其余样本有相邻状态，但没有候选市场层面的 ≥3 块证据。

市场类别只按证据填写。R016 事件字段缺 oracle；对与 T009 当前头寸重叠的市场，从 T009 GraphQL position snapshot 补充 oracle 地址/type 与状态块，其余市场仍标 unknown。PT、RLP、sAMM 类别依据 API token name/symbol 作为线索，并非合约源码验明的解包能力；三个入选 oracle 均为 `ChainlinkOracleV2`，未发现这些候选采用非标 oracle 的证据。

## 最多三市场只读核验

T009 当前快照共有 183 个 `healthFactor < 1` position、分布于 37 市场；与 T008 的 78 个市场交集 10 个。用于有限直接兑换核验的三项为 PT-USR/USDC（20 个当前仓位、90/30 天清算 2/0、清算者 2）、RLP/USDC（8 个仓位、1/0、清算者 1）、sAMM-USDC/cUSDO/USDC（1 个仓位、2/2、清算者 1）。T009 快照 market state 块约 52,361,0xx；当前头寸不健康的持续时间未知。

| 市场 | 已有健康 / 市场证据 | 直接兑换检查（当前状态，单个完整抵押 token） | 结论 |
|---|---|---|---|
| PT-USR-25SEP2025 / USDC，`0x669b68…243ae81` | Oracle `0x6Ade…D9085`，`ChainlinkOracleV2`；T009 chain HF 约 0.058513，API 约 0.058520；20 个当前不健康仓位 | Uniswap V3 factory 对 fee 500/3000/10000 均返回零池；官方 Pendle ABI 已验证 post-expiry 路径，详见补证段。 | 当前 PT 实际余额 8,234,358,484,719,378,740 raw；正确 ABI `expiry()`=1,758,758,400、`isExpired()`=true、YT=`0x61468e…661f`。YT `pyIndexStored` 与 `getPostExpiryData.firstPYIndex` 均为 1e18；SY `getTokensOut()` 仅列 USR `0x35e5…a4b9`，`assetInfo` 为 ERC20 同地址、18 decimals，`exchangeRate`=1e18。SY `previewRedeem(USR, PT-sized SY amount)` raw returns 8,234,358,484,719,378,740；USDC preview revert。官方合约文档规定过期后 PT 可单独通过 YT `redeemPY` 换 SY，再由 SY 兑换支持 token。结果支持 PT→SY→USR 的适配，不表示原子清算已执行，也不支持直接 USDC 可兑；SY 实际 underlying backing 余额未核。 |
| RLP / USDC，`0x1478d7…b0bd5008` | Oracle `0x3B55…6730`，`ChainlinkOracleV2`；T009 chain HF 约 0.028271，API 约 0.028274；8 个当前不健康仓位 | fee 500 与 3000 返回池 `0xf21c…11e` / `0xfc9c…99ff`；1 RLP 的两次 quoter 均以 RPC revert code 3 失败；fee 10000 无池。 | 有池不等于可兑换；未得到成交报价。T009 所抽单仓约 14,632 RLP、债务约 573,053 USDC，市场 API bad debt 约 555,266 USD；不把全仓债务当清算资金或收益。 |
| sAMM-USDC/cUSDO / USDC，`0x5b347b…d3e79d7` | Oracle `0x4e01…f6f9`，`ChainlinkOracleV2`；T009 chain HF 约 0.048387，API 约 0.065341；1 个当前仓位 | 旧探测误用 AERO `0x940181…`；链上 `idToMarketParams` 与 API 均确认真实 collateral 为 `0x5fede9d65714907381a76aa9bf949219dd1c5023`。 | 旧 3 个报价全部作废，不重采 tiny 仓报价。当前仓仅 2,262,838 raw collateral、借款链上计息上取整 62 raw USDC（API state 61）；不据错误输入估算路线或净收益。 |

作为独立离线交叉检查，T009 `chain_checks.json` SHA-256 `938a8bf176fe35469988300b80c1604fc96ed89870fe3923363e5dd19282fb17` 中 sAMM 检查在 Base block `52361315`，position/oracle/state 请求 ID 为 `77d0ea2cf67d4485b1117c6981750457`、`b8ad83939dce477f96ed63afd8b739db`、`eda496ada40a410ebe32c063996ef92a`、`1d5f847065dc41358768522bb45a1c38`、`f07fc9361ba3472ca0a4b30db1e36d93`；T009 原始 position 页 SHA-256：page 000 `859a9e368e4928e3058141e9890b5c5c865268758dc8403f4dac1966b3cefc07`、page 100 `4957de16a219621733da9ba069b4386097bd0614ea6eaa90dc89c65a8fc08655`。API 与链上 HF 有偏差但都 <1；market state 与 head 相差约 150–180 块，不能用快照推断不健康持续时长。

R016 同一 sAMM market 两笔历史事件中，最大 `repaidAssets` 为 870,395 raw USDC（约 $0.870395）；它属于历史清算事件，不是上述当前 position，也不等于当前全市场 debt。当前 position API state 61 raw USDC（chain accrued ceil 62 raw）、历史单笔最大 repaid 870,395 raw、市场其他仓位总债务是不同量，不能互相替代。没有实测执行路径、可复用清算上限、滑点到目标规模、L2+L1 gas 与完整现金流，本报告不估日均可得净利。

T008 兑换探测走 `RpcPool` 公共端点优先、Alchemy 兜底；3 市场、9 个 factory 查询、5 个 quoter 查询，shared ledger 保守 physical begin upper bound 40（任务上限 400），raw 1,404 bytes（上限 100 MB），3 连续全源失败未触发。每个响应后续请求前落盘 `raw/<request_id>.json` 与 `meta/<request_id>.json`；失败 quoter 响应没有成功 request_id，pool canonical ledger 中留有失败 attempt。sAMM quote request IDs：pool `a0bb8cfc37ac49b3974b8431de15b4cd`、`afae028dc9c6493e870d529ddc25cc59`、`59cf9ee0b4e6469ea9e035a79f6c0516`；quote `b8dd0420de204d89a266ee127666b881`、`d40264d476c44c74be4e934840417a72`、`8dcc4b79bc5a49fcae2153096809fcad`。对应元数据和 raw 均在 `base-research-data/T-008/R018/quotes/`。

## 可复核命令与产物

实际离线分析命令：

```text
python3 tools/t008_market_strata.py
events=3224 unique=3224 pages=17 markets=78 active30d=47 delay_events=30 low_competitor_markets=52 low_competitor_active30d=26 delay_ge3_event_samples=1
```

实际直接报价命令输出：

```text
python3 tools/t008_quote_probe.py
markets=3 rpc_begins_upper_bound=40 raw_bytes=1404
PT-USR→USDC: fee 500/3000/10000 均无池
RLP→USDC: fee 500/3000 有池但 quote 失败；fee 10000 无池
sAMM-USDC/cUSDO→USDC: 旧错误 collateral quote 分别 841604 / 836025 / 825244 USDC raw（全部作废）
```

离线测试命令与结果：

```text
python3 -m unittest tools.t008_test_market_strata -v
Ran 2 tests in 0.001s
OK
```

测试名：`test_grouping_window_and_sparse_candidate`、`test_delay_probes_are_not_promoted_to_crossline_claim`。

外置数据：`market_matrix.csv` SHA-256 `b6f42a450ee56ef841de45ad495358b84d8f03f3429504b3ad07f1601d6d4ad4`；`market_matrix.json` SHA-256 `21194891dcf8d323ded6db2b714bcdc3727a98d718c058d1bbecb56d87fedc75`；`manifest.json` SHA-256 `ff0627c7d82324f4fb3265c44e6e72b8f21766b7d2b19c3dd8f1452fe33e8391`；`quotes/summary.json` SHA-256 `e77383d3034761ebe7beb69629b2cde2446b92eb846c81f24c2f4f731d6b32ab`。脚本 SHA-256：`t008_market_strata.py` `da299d51134b6a1022bc0e78f6ce31b26e28642321a76500e2157ce3a0170d1a`；`t008_quote_probe.py` `c6601f75ef6752f531901e2e2b7a31e9008b201d8c766e0477c102e93c52bd06`；测试脚本 `t008_test_market_strata.py` `5b74fc95d906cdc64f3dded10f54c3c18a65b4a7f0360b180655a064addd0b8a`。

修正后校验命令 `python3 -m py_compile tools/t008_market_strata.py tools/t008_quote_probe.py tools/t008_test_market_strata.py` 成功；报价输入验证清单生成输出三个市场 status=verified，且 sAMM 旧地址被 mismatch 排除。

本次工作树为分支 `research/base/t008-market-strata`。提交前 `git status -sb` 实际输出：

```text
## research/base/t008-market-strata
?? ops/t2/base/REPORT-T008.md
?? tools/t008_market_strata.py
?? tools/t008_quote_probe.py
?? tools/t008_test_market_strata.py
```

提交后再核对 clean status 与 commit SHA，并回报一级。


## Pendle 与 RLP 专用接口补证

Pendle 官方 PT 源码定义 `expiry`、`SY`、`YT` 与 `isExpired()`；SY 官方接口定义 `getTokensOut`、`assetInfo`、`exchangeRate` 与 `previewRedeem(tokenOut, amountShares)`。官方文档说明到期后仅需 PT，YT `redeemPY(receiver)` 将 PT 兑换为 SY，之后可由 SY 兑换其支持的 underlying token；PY index 影响 PT→SY 数量，指数非增且负收益可能使赎回价值低于此前估计。源码和文档：[PT 源码](https://github.com/pendle-finance/pendle-core-v2-public/blob/main/contracts/core/YieldContracts/PendlePrincipalToken.sol)、[SY 接口](https://github.com/pendle-finance/pendle-core-v2-public/blob/main/contracts/interfaces/IStandardizedYield.sol)、[官方 Yield Tokenization 文档](https://docs.pendle.finance/pendle-v2-dev/Contracts/YieldTokenization)。

在市场 `0x669b68…243ae81`、T009 position `0x0bD4…4530`、PT raw amount `8234358484719378740` 上，正确 ABI 只读调用确认已过期；PY index 与 post-expiry first index 均为 1e18。SY 的唯一输出 token 是 USR，USDC preview revert；PT 尺寸 preview 对 USR 返回同 amount raw。证据支持过期 PT→SY→USR 的即时合约接口适配，但没有核验 SY 合约当前实际 USR 余额，也没验证 USR→USDC 的交易路径/滑点/gas。调用 raw/meta 外置于 `T-008/R018/pendle/`，逐请求 SHA 在相邻 meta，汇总 SHA-256 `004ef0297a184a45638956b250b427bd64b469d3609fb801e64b9b5d460dc857`。**本轮限制为至多 10 次 RPC 调用，实际发生 12 次（10 成功、2 revert）；重复 PT 尺寸 USR preview 两次返回相同结果，故比上限多 2 次，后续未再调用。** revert 没有 RpcPool 成功 request ID/raw response，错误 meta 已落盘。

RLP 专用赎回接口未获可复核的官方源码证据。先前报告中的 requestBurn、service-role、processBurns/completeBurns 与白名单/异步流程断言撤回：我没有保存源码副本或文件 SHA，且 parent 对报告链接复验为 404。网页工具当时显示 README 摘要（`raw.githubusercontent.com/resolv-im/resolv-contracts-public/main/README.md`，web ref `turn231view0`；`github.com/resolv-im/resolv-contracts-public/blob/main/README.md`，ref `turn232view1`），但没有持久化文件或可复现源码证据，不能据此作事实结论。RLP 仅保留本任务已有的 Base market/API 与直接池报价结果；赎回入口、权限、队列、延迟、Base manager 部署状态全部标 unknown，不引用 Ethereum 部署或桥路径。

## 全阶段 RPC 账本核对

初批 40 次是 Uniswap quote 阶段单独统计，不包含后续 token-selector / Pendle 阶段。按各阶段第一条 T008 meta 的 `started_utc` 到最后一条 meta 的 `saved_utc`，查询 shared ledger 中 Base `begin` 事件；为保守上界，时间窗内所有 Base provider begin 都计入（包括 endpoint fallback、chain/head preflight 与可能的同时段请求）。quotes 窗口 40；adapters 33；Pendle 正确 ABI 补证 56；合计窗口上界 129 次，低于本任务 400 begin 上限。其间 31 个逻辑 eth_call meta 为 quotes 14（12 success/2 error）、adapters 5（1/4）、Pendle 12（10/2）。raw 共 23 个文件、4,786 bytes（quotes 1,404；adapters 256；Pendle 3,126），低于 100 MB。

各窗口 begin provider 计数：`base_public` 37、`base_publicnode` 32、`base_developer_access` 23、`base_tenderly` 17、`alchemy_base` 20；method 计数 `eth_call` 63、`eth_chainId` 47、`eth_blockNumber` 19。每个 physical request/attempt 的 requestId、attemptId、provider、method 与 ledger terminal outcomes 已汇总于外置 `T-008/R018/rpc_accounting.json`，SHA-256 `a359eceb8c845de1ceb4ecb3302db9a1988d85d2e10bb9a2e87e4863be77ee9b`。

## 关键输入纠正与赎回路径检查

首次正式交付未将报价输入 token 与市场参数逐一绑定，故 sAMM 三条 quote 的输入地址错误；保留原始响应但全部排除，不重采。校验清单 `market_input_validation.json` SHA-256 `a67593133cab85fcdc250e38c785f5c5833fbdfd402ce5860b7a31d8741fe2b8` 将三个市场 ID 与 T009 `idToMarketParams` raw request、raw SHA 及 `chain_checks.json` 中 API collateral 字段关联，三者 collateral 均一致。sAMM raw params request `77d0ea2cf67d4485b1117c6981750457` 解码 collateral 为 `0x5fede9d65714907381a76aa9bf949219dd1c5023`；旧 `0x940181a94a35a4569e4529a3cdfb74e38fd98631` 不匹配。报价脚本现要求该校验清单并拒绝 collateral 不匹配输入。

PT 只读 `SY()` request `38cd6fc210414f95b367b18289cc43c5` 成功，raw SHA-256 `ad4374594180b22385b66ef944686416cd90f4347fa3e9e307bcabdf923c152e`，返回 SY 地址 `0x4665d514e82b2f9c78fa2b984e450f33d9efc842`；对 PT token 的 `maturity()` selector 调用返回 RpcCallError，未能证实该 selector。RLP token 的 `asset()` selector 也返回 RpcCallError。二者这些单 selector 探针均不是具体赎回入口验证，不能据此断言即时可兑或不可兑，也未证明锁期/排队或目标资产到 USDC 的原子路径。RLP fee 500/3000 的直接池 quote 仍 revert；PT 直接 fee-tier 池不存在。故适配、即时性、目标仓位可达性、净现金流均为未知，不把到期名称或 symbol 当作赎回证明。原始只读响应与 meta 位于外置 `T-008/R018/adapters/`。
