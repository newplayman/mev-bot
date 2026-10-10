# G-024B Ink 循环套利补测与重放（v2 修订）
> 二级部分接受附注（一级22:12Z常设规则）：27daa419仅接受有界流水诊断、333份raw SHA、7 tests及Berachain两笔真实失败费样例；真实闭合路线、全窗失败覆盖、完整L1/费用规则与净利均UNKNOWN。六链状态证据待齐，不定档；strict=0是未证闭环，不证明市场不存在。以后闭环只调用G024M公共模块。

- 数据源：只读复用不可变原件 `/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g024/ink/raw`，不覆盖旧 raw。
- 窗口与样本：总 Swap 日志 2,768 条，候选 303 笔，固定 salt 抽样 300 笔（100% receipt 覆盖）。
- 本轮 RPC：0 次，历史初档尝试数 UNKNOWN（因无事前持久化 ledger，无法审计）。
- 严格闭环 vs 单币净动诊断（第一性原理出入流准则）：
  - 严格闭环路由验证数：0 笔（未完成链上逐池真实方向与白名单独立验证，严守不虚构通过）。
  - 单币双向净动诊断候选：50 笔（具备实际支出与回流，且他币净动 ≤ dust；原 99 笔中扣除 38 笔单边入账及异常格式）。
  - 单边转账/入账（含空投）：38 笔（纠正单边入账误判为闭环）。
  - 多资产未闭合/断裂：179 笔。
  - 格式未知/解析异常：33 笔（标 UNKNOWN）。
- from/to 统计：抽样 top1 from 签名者 `0x2cc26829...` 占 79/300 (26.3%)；top1 to 执行合约 `0x23cfa64f...` 占 79/300 (26.3%)，分母为 300 笔。
- 失败交易与费用覆盖：离线重放无全窗块扫描，抽样 300 笔内失败 0 笔；全窗失败费用标记为 UNKNOWN_NO_FAILURE_SCAN，严守不充零。
- 可复核样例 1：`0xd96bfe84...`，block 58164132，index 9，gas 348196，effPrice 10830619 wei，l1Fee 1,892,258,755 wei，总费 3,773,070,472,079 wei ETH。
- 可复核样例 2：`0x45becb74...`，block 58165513，index 4，gas 604500，effPrice 101376 wei，l1Fee 1,609,363,856 wei，总费 62,891,155,856 wei ETH。
- 父反例修复：已集成 airdrop 单边拒闭环、malformed hex 抛 UNKNOWN 边界防护。
- 产物校验：cases.json SHA256 `e8e555e0aeb045edb5ef1ababf37c5d9f10cade473afcaf2fc9bb664287fd76d`，cases.csv SHA256 `cc390641d6c8607c38f16d078454f0c6e5c95027e3e487963da4be8c79551dd9`。
- G015 判定：真闭环未证，处理状态统一为“证据待齐不定档”，路线与净利 UNKNOWN，撤销默认 LOW_COST_STANDBY。
