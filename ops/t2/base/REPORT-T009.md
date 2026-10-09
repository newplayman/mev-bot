[ESCALATE] T-009 清算cap子项两次正式验收未通过，相关分支偿还额/奖励数字全部撤回。
183仓位/37市场快照与4完整健康抽核保留；两项原始覆盖未因cap错误失效。
第二稿collateral分支down/down及shares分支up/up与官方up/up和down/down相反，min shares还掩盖无效输入。
离线测试虽通过，但镜像错误计算，不能证明清算cap正确；不重派修复或升级模型，等待一级裁决。
PT/RLP可执行净额与日均可得净利未知；以下为交付历史，所有精确双分支表格及其奖励均已撤回。

官方依据：https://github.com/morpho-org/morpho-blue/blob/main/src/Morpho.sol 。两次交付：e611edb596e8af2db9a35379b1d96bf4ce320d1f（简化floor代理不可执行）、3d7743f8e09a4b770031a32be7d575c3263eaf75（方向错误）。二级实际复跑2tests通过0.005秒后逐分支源码验收发现反向取整；这是测试无效，不宣称通过正确性验收。保留原始外盘snapshot_summary为被拒草案，不覆盖raw；未来analyzer函数说明已标REJECTED但算法尚未修复，禁止把其生成cap作研究结论。

## 已撤回计算的交付历史（快照覆盖信息仍有效）

[DONE] T-009
本任务在 Morpho 官方免费 GraphQL API 捕获 Base（chainId 8453）HF<1 的源内结果；最终两页共 183 个唯一仓位、37 个市场，页内 `count` 与实际行数一致。
API 分页采集于 2026-10-09 02:09:30–02:09:35Z，非原子快照；不健康持续时长均记 unknown。链上最多核对 4 个完整市场样本，1 个因参数调用失败未完成且未重试；无证据支持日均净利结论。

## 结论

- API 源返回的 183 行均严格 `healthFactor < 1`，最小 `1.2720460427835535e-17`、最大 `0.9972506557235422`；位置与市场均 `listed=false`。183/183 的 raw collateral 与 borrow 都非零；USD 值缺失分别为 49、13 行。`listed=false` 不等于可行动或不可行动。
- 这是一组分页期间的 indexed-state 结果，不是同一块高度的原子全集。分页 `countTotal=183` 一致、skip=0/100、count=100/83、ID 唯一；动态变化仍可能导致漏项。position state timestamp 为 02:09:31–02:09:36Z；market state block 为 52,361,077–52,361,106、时间 02:05:01–02:05:59Z。
- 当前链头检查在 Base block `52361315`，header number 与 `eth_blockNumber` 一致，header time `2026-10-09T02:12:57Z`。API market state 落后 209–238 blocks / 418–476 秒；position state 时间比该 header 早约 201–206 秒且 API 未给 position block number。chain-check 中每个 `market.lastUpdate <= header.timestamp`，未来时间会判 invalid，不用 `max(0, elapsed)` 吞掉。当前不健康持续时长仍是 **unknown**；两个端点的差不能证明连续不健康。
- 37 个市场中，API 市场级 `badDebt` 有 10 个非零；它是市场聚合值，不归因于任何账户。PT-USR/USDC 为 `$3,391.49`，RLP/USDC 为 `$555,265.999`，USR/USDC 为 `$36,428,108.06`。sAMM 市场 `badDebt=0`，但 `realizedBadDebt≈$98,703.17`。`badDebt`、`realizedBadDebt` 不与单个 HF 仓位混为一谈。

## 有限链上核对与清算分支整数核算

4 个完整候选均固定在 Base block `52361315`。使用已保存的 position/market/oracle/rate raw 调用结果，按 Morpho 整数舍入模拟 collateral-input 与 repaidShares-input 两个 liquidate 分支：borrow `toSharesUp/toAssetsUp`、LIF `wMulUp/wDivDown`、oracle conversion 分别按分支取整；market borrow assets 先按 pinned timestamp accrue；舍入分支参照 Morpho 官方 [Morpho.sol liquidation source](https://github.com/morpho-org/morpho-blue/blob/main/src/Morpho.sol)。表中的“oracle 奖励估算”是 oracle 下 seized collateral value − repaid assets，不是兑换报价或可实现净额。`有效`仅表示已存 raw 足以算出分支，且 shares/collateral 约束可满足；不证明交易成功、资产可赎回或有可用路由。

| 样本 | collateral-input 分支：seized coll raw；repaid shares / assets raw；oracle 奖励 raw | repaidShares-input 分支：最大 shares / repaid assets raw；seized coll raw；oracle 奖励 raw | 分支算术 |
|---|---|---|---|
| PT-USR/USDC | 8,234,358,484,719,378,740；330,317,536,106 / 8,025,884；210,015（约 $0.210015） | 330,317,536,105 / 8,025,883；8,234,357,898,579,120,001；210,016（约 $0.210016） | 两分支有效 |
| RLP/USDC | 14,632,223,119,521,781,043,027；419,440,666,225,635 / 18,046,668,094；791,190,041（约 $791.190041） | 419,440,666,225,634 / 18,046,668,093；14,632,223,119,373,481,882,239；791,190,042（约 $791.190042） | 两分支有效 |
| sAMM-USDC/cUSDO | 2,262,838；9,555 / 4；0 | 9,554 / 3；1,952,971；1（约 $0.000001） | 两分支有效，dust |
| AFAKE/WETH | 25,000,000,000,000,000,000；4,742,999,985,879,567,201,554 / 4,744,055,433,965,268；724,194,566,034,732（约 0.00072419 WETH） | 4,742,999,985,879,567,201,554 / 4,744,055,433,965,268；22,639,972,398,861,582,774；207,985,728,837,726（约 0.00020799 WETH） | 两分支有效 |

T009 原先只用 `floor(collateralValue/LIF)` 得到的 cap 和毛奖励字段已从摘要移除；它漏掉借款 shares 的向上/向下转换。sAMM 的简化近似曾得 repay cap 3、gross 1 raw USDC；精确分支显示 collateral-input repay 4 raw、oracle reward 0，shares-input repay 3 raw、oracle reward 1。对于其余三项，精确分支中 1–2 raw 的偏差也保留在输出，不再当成准确净额。USR/USDC 的 params raw 不存在，`NoEligibleProvider` 在本地池选路阶段失败（meta 无 provider/request/attempt ID），没有可复现的链上 cap；不重试。

所有 oracle reward 仍未扣换币滑点、赎回或锁期、gas、竞争及 token 限制，净收益未知。sAMM chain accrued debt 是 62 raw USDC；position market state borrow 是 61 raw，API position borrow 是 61 raw；该差异仅是字段/时点不同，不互换使用。

T008 sAMM 初次 quote 使用错误 AERO collateral 地址 `0x940181...`；T009 pinned-chain market params 给出的 collateral 是 `0x5fede9d65714907381a76aa9bf949219dd1c5023`，三个旧报价全部排除，不据此判断流动性。T008 对 PT/RLP 的即时赎回/锁期核查仍待交叉证据。USDS/USDC 交集单仓 API 为 collateral `113856068744` raw / `$0.0000001137519200`，borrow `2245` raw / `$0.00224413`，HF `0.0000497011`，LLTV `.98`，oracle type `Unknown`，position/market `listed=false`，市场 badDebt `null`；抵押为 dust，不替换失败 USR 样本做链核。

## T008 离线交叉核验

T008 输入 17 页、3,224 events（3,224 unique）、78 市场；T009 的 37 市场与之精确交集 10 个。交集重点：PT-USR 20 仓、30d/90d 事件 0/2；RLP 8 仓、0/1；sAMM 1 仓、2/2；USDS 1 仓、1/1；AFAKE/WETH 4 仓、267/267；USR/USDC 79 仓、0/3。USDS、sAMM 是当前数据中的近期低地址数交集，但仓位分别只有约 `$0.000000114` 抵押及 4 raw USDC oracle collateral value，均为 dust。PT/RLP/USR 历史 30d 事件为 0 或低频线索，不能外推日收入。

T008 delay 资料仅有一条可报告的 event-specific crossing bracket：market `0x3b3769cf...`（90d 57 events、30d 10、15 liquidators）在该事件观测到 lag 7 healthy、lag 6 unhealthy；当前 T009 快照在该市场 0 仓。它不能代表普遍预警窗口或收益率。

## 请求、完整性与审计

- 使用 `RpcPool.morpho_graphql_query` 免费 API；共 14 个 POST ID（13 success、1 HTTP 400），schema 请求 9/10。分页响应：page 0 request `f77ad70096a74232be1dd19802474c1f`，135,414 bytes，SHA256 `859a9e368e4928e3058141e9890b5c5c865268758dc8403f4dac1966b3cefc07`；page 100 request `07e85389130b4f01aa62906fb98762a0`，113,790 bytes，SHA256 `4957de16a219621733da9ba069b4386097bd0614ea6eaa90dc89c65a8fc08655`。GraphQL error ID `726329cb4b6c4c0db30f0ac89b6bf2f7` 的 body 未由 adapter 保存。
- 首次成功的临时页响应 `0c29259b2c874444a46d9c316a61820c` 因同名重采被覆盖，未能按原 ID 留存；最终两页 raw 与 meta 均保留，结论只依赖最终页对。13 个成功 ID 中 12 个原始 body 归档可用，已记录该缺口，不伪称逐响应完备。
- 匹配共享账本有 25 个唯一 RPC request/attempt，25 begin、25 success：`eth_call` 22、`eth_blockNumber` 2、`eth_getBlockByNumber` 1。另有 1 次 USR params 本地 `NoEligibleProvider` 失败，无 provider/request/attempt ID，未向 provider 发出请求；5 个候选只有 4 个完整核对。总 raw 613,571 bytes，meta 77,391 bytes（含生成摘要）；未达到 150 MB、300 次物理 RPC、200 API 调用预算。没有持续轮询或复观。
- 数据与生成文件位于外置盘 `/Volumes/My Passport/Local-Migrations/base-research-data/T-009/R018/`；核心摘要 `meta/snapshot_summary.json` 与 `meta/market_positions_summary.csv`。GraphQL 查询筛选为 `chainId_in:[8453]`、`healthFactor_lte:1`；最终行全部满足严格 `<1`。API schema 确认了该筛选、position state、market state 与市场级 badDebt 字段。

## 验证

在本工作树运行：

```text
python3 -m py_compile tools/t009_probe.py tools/t009_chain_checks.py tools/t009_analyze_snapshot.py
python3 tools/t009_analyze_snapshot.py
python3 -m unittest tools.test_t009_snapshot -v
```

两个离线测试通过：dust sAMM 的精确双分支整数舍入；header=head、market.lastUpdate 不晚于 header，并用未来 lastUpdate 输入验证拒绝守卫。测试不会访问网络。
