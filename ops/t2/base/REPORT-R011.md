[BLOCKED] R-011 单pair+topic的500块首阶probe未成功；官方子图代码有目标事件映射，但线上部署与覆盖未证。
探测head=52352162（2026-10-08 21:07:52Z读头）；按2秒/block估算30天边界为2026-09-08 21:07:52Z、区块[51056163,52352162]，非精确链上时间边界。
结果：base_public 429、base_publicnode 403、base_developer_access 503；base_tenderly在chainId health阶段URLError，未发logs。15个pool begin含health/失败，ID见下。
复用旧连续覆盖[52003938,52344937]的341,000块/411 logs/373 tx；估算30天内尚缺955,000块，91地址过滤未测，未将缺口当空历史。
下一步：不重试失败span；请求用户申请免费The Graph API key仅用于探查官方Base子图是否已部署及交叉计数，不把其当主来源。T006原sampler另行继续按原bound。

## 本次阶梯探测

单pair为已有31-event高频同币pair `0xf472bbd523fd0ee07f1350748be2a2cdec3e4f0f`，topic0为官方 `SwappedExactAmountOut`：`0x6abc2d6699315cdd965afdaa01e9bfd32b512397f6ed431a17b64af87b2c3555`。冻结head `52352162`由 `base_publicnode` 读得（request `bdf26dba4fd94804aae63d89620dc0e4` / attempt `f30e3cca288a46e383799dd328e72308`）；为使窄probe有已知日志目标，各span均以既有事件块 `52335760` 为上界。单pair 500-block范围为 `[52335261,52335760]`。只尝试每端点第一阶500；未取得成功响应便按阶段门停止该端点阶梯，未探1000/2000/5000。此前已证的某些1000-block窗口属于旧run和不同过滤条件，不作为本轮精确pair过滤的probe成功。

| 公共端点 | 500块单pair+topic结果 | request / attempt |
|---|---|---|
| `base_public` | HTTP 429；按RpcPool进入共享冷却 | `bf511d618b5046e986572baa9b10576a` / `68cb9eeb14bc45b88c631d636d57a001` |
| `base_publicnode` | HTTP 403；按RpcPool进入共享冷却 | `ea35187e79694ff98e93b033bd7cb38a` / `35c14630907a4c4aaf8442023a20eb94` |
| `base_developer_access` | HTTP 503 | `65afd83b1cc746e0bcce423495de48d0` / `f7bc7738c4d44b25b547c0af901431b2` |
| `base_tenderly` | `eth_chainId` health URLError；未发eth_getLogs | `95b6bbff368847bcbbdf4ba82f8ab15a` / `9d1236c1849644ca8a5a8657cc0878a0` |

此次按RpcPool ledger统计15个begin，含chainId、head/health、3个实际eth_getLogs及失败；没有Alchemy请求、91地址OR请求或较大span日志请求。各尝试的外置响应/失败元数据位于 `/Volumes/My Passport/Local-Migrations/base-research-data/T-003b/recent30d-r011/span-probes/`，合并索引完整路径为 `/Volumes/My Passport/Local-Migrations/base-research-data/T-003b/recent30d-r011/span_probe_index.json`，引用统一台账 `/Volumes/My Passport/Local-Migrations/base-research-data/shared/base_rpc_requests_20261008T1820.jsonl`。接口过滤能力测量失败不代表历史日志为空，也不据此推断span上限。

## 30天覆盖估算与门控

head读取时刻为 `2026-10-08T21:07:52Z`。以2秒/block估算30天为1,296,000块，区间 `[51056163,52352162]`；起点UTC约 `2026-09-08T21:07:52Z`，但未读取head区块timestamp，因此这是墙钟估算，不是精确UTC链上边界。既有连续范围 `[52003938,52344937]` 共341,000块、411 logs、373 tx可原样复用；目标区间内未覆盖部分约955,000块（较老侧947,775块、head侧7,225块）。若单pair+topic阶梯和同跨度91地址过滤均成功，按1000块估约955个logs窗，约31.8分钟/单端点0.5 RPS，尚有健康检查预算；但当前两道门均未通过，未启动补采、没有后台PID。500块持续则会超2000请求预算，不按该跨度开扫。

完整页与probe索引仅记录失败证据，没有生成新的历史coverage。旧341,000块样本的断点、数据质量与竞争者画像仍见 `REPORT-T003b.md`；T006 sampler PID由独立任务维持，本报告没有修改或停止它。

## 官方 PoolTogether 子图适用性与待批

官方 GenerationSoftware `pt-v5-subgraph` 仓库的 `subgraph.base.yaml` 声明 `network: base`，当前 TpdaLiquidationPairFactory `0x8557a9a33b573dc4403708c5a8746a52648374ea` 与 TpdaLiquidationRouter `0xa9c937a0d1d22ad79099aea10efa62a270dfc22c`，两者 `startBlock: 14506826`；factory映射 `PairCreated`，router映射 `SwappedExactAmountOut`。官方 schema 定义 `LiquidationPair`（含pair/source/tokenIn/tokenOut/targetAuctionPeriod等）和 `Liquidation`（pair/sender/receiver/amountIn/amountOut/timestamp/txHash/gasUsed）；router handler把成交事件投影为Liquidation实体。这说明仓库代码设计上覆盖当前factory/router事件，但不证明Graph Network上存在可查询的已发布部署、已索引到当前head，或实际包含本任务全部91 pairs及更老factory。`startBlock`也只是该manifest索引起点，不能作为部署/覆盖证明。以上边界基于官方仓库源码：[Base manifest](https://github.com/GenerationSoftware/pt-v5-subgraph/blob/main/subgraph.base.yaml)、[factory handler](https://github.com/GenerationSoftware/pt-v5-subgraph/blob/main/src/mappings/tpdaLiquidationPairFactory.ts)、[router handler](https://github.com/GenerationSoftware/pt-v5-subgraph/blob/main/src/mappings/tpdaLiquidationRouter.ts)、[schema](https://github.com/GenerationSoftware/pt-v5-subgraph/blob/main/schema.graphql)。

The Graph官方文档说明Graph Network查询URL需要API key，Subgraph Studio Free Plan为每月100,000 queries；创建key需要Studio账户。官方入口为 [Subgraph Studio](https://thegraph.com/studio/)，用法/额度见[查询入门](https://thegraph.com/docs/en/subgraphs/querying/introduction/)与[API key管理](https://thegraph.com/docs/en/subgraphs/providers/subgraph-studio/managing-api-keys/)。若用户批准，建议只将key存入环境变量 `THEGRAPH_API_KEY`，用途限制为发现/确认官方PoolTogether Base deployment、查询Meta索引头及抽样Liquidation/Pair计数，与公共RPC历史日志交叉核对；不依赖它声称完整、不以它替代链上执行者或gas证据。本轮未创建账户、未生成key、未请求Graph API，也未证明免费额度/索引实体能回答净利润、历史旧factory或source余额。
