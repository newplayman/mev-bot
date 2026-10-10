# G-024B Unichain 循环套利补测与重放（v2 修订）
> 二级部分接受附注（一级22:12Z常设规则）：27daa419仅接受有界流水诊断、333份raw SHA、7 tests及Berachain两笔真实失败费样例；真实闭合路线、全窗失败覆盖、完整L1/费用规则与净利均UNKNOWN。六链状态证据待齐，不定档；strict=0是未证闭环，不证明市场不存在。以后闭环只调用G024M公共模块。

- 数据源：只读复用不可变原件 `/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g024/unichain/raw`，不覆盖旧 raw。
- 窗口与样本：总 Swap 日志 331 条，候选 27 笔，全量抽样 27 笔（100% receipt 覆盖）。
- 本轮 RPC：0 次，历史初档尝试数 UNKNOWN（因无事前持久化 ledger，无法审计）。
- 严格闭环 vs 单币净动诊断（第一性原理出入流准则）：
  - 严格闭环路由验证数：0 笔（未完成链上逐池真实方向与白名单独立验证，严守不虚构通过）。
  - 单币双向净动诊断候选：1 笔（具备实际支出与回流，且他币净动 ≤ dust；原 7 笔中扣除 6 笔单边入账）。
  - 单边转账/入账（含空投）：6 笔（纠正单边入账误判为闭环）。
  - 多资产未闭合/断裂：14 笔。
  - 无 Transfer/格式未知：6 笔（标 UNKNOWN）。
- from/to 统计：抽样 top1 from 签名者 `0x42e9b378...` 占 5/27 (18.5%)；top1 to 执行合约 `0xd1b797d9...` 占 6/27 (22.2%)，分母为 27 笔。
- 失败交易与费用覆盖：离线重放无全窗块扫描，抽样 27 笔内失败 0 笔；全窗失败费用标记为 UNKNOWN_NO_FAILURE_SCAN，严守不充零。
- 可复核样例 1：`0x80287c8a...`，block 60916787，index 5，gas 370531，effPrice 2250000 wei，l1Fee 3,656,524,681 wei，总费 837,351,274,681 wei ETH。
- 可复核样例 2：`0x098159c3...`，block 60914077，index 5，gas 885088，effPrice 1500000 wei，l1Fee 5,104,325,290 wei，总费 1,332,736,325,290 wei ETH。
- 父反例修复：已集成 airdrop 单边拒闭环、malformed hex 抛 UNKNOWN 边界防护。
- 产物校验：cases.json SHA256 `6ab5a84cca1c753663ee2ae3b793130a5ff6e031934137779b12e67fa5dda9a3`，cases.csv SHA256 `839c399c42f36ee32484ab8fae68dae4e0664d596ab7c10ec6136cab237ce94b`。
- G015 判定：真闭环未证，处理状态统一为“证据待齐不定档”，路线与净利 UNKNOWN，不适用默认 LOW_COST_STANDBY。
