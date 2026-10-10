# G-024B Arbitrum 循环套利补测与重放（v2 修订）
> 二级部分接受附注（一级22:12Z常设规则）：27daa419仅接受有界流水诊断、333份raw SHA、7 tests及Berachain两笔真实失败费样例；真实闭合路线、全窗失败覆盖、完整L1/费用规则与净利均UNKNOWN。六链状态证据待齐，不定档；strict=0是未证闭环，不证明市场不存在。以后闭环只调用G024M公共模块。

- 数据源：只读复用不可变原件 `/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g024/arbitrum/raw`，不覆盖旧 raw。
- 窗口与样本：总 Swap 日志 8,337 条，候选 575 笔，固定 salt 抽样 300 笔（100% receipt 覆盖）。
- 本轮 RPC：0 次，历史初档尝试数 UNKNOWN（因无事前持久化 ledger，无法审计）。
- 严格闭环 vs 单币净动诊断（第一性原理出入流准则）：
  - 严格闭环路由验证数：0 笔（未完成链上逐池真实方向与白名单独立验证，严守不虚构通过）。
  - 单币双向净动诊断候选：68 笔（具备实际支出与回流，且他币净动 ≤ dust；原 107 笔中扣除 39 笔单边入账）。
  - 单边转账/入账（含空投）：39 笔（纠正单边入账误判为闭环）。
  - 多资产未闭合/断裂：189 笔。
  - 格式未知/解析异常：4 笔（标 UNKNOWN）。
- from/to 统计：抽样 top1 from 签名者 `0x555687ef...` 占 28/300 (9.3%)；top1 to 执行合约 `0xe6b82c6e...` 占 52/300 (17.3%)，分母为 300 笔。
- 失败交易与费用覆盖：离线重放无全窗块扫描，抽样 300 笔内失败 0 笔；全窗失败费用标记为 UNKNOWN_NO_FAILURE_SCAN，严守不充零。
- 可复核样例 1：`0xb60e9b33...`，block 513619439，index 1，gas 408448，effPrice 35015999 wei，l1Fee 缺失(UNKNOWN)，execFee 14,302,214,759,552 wei ETH。
- 可复核样例 2：`0x1c9a0cb6...`，block 513615353，index 1，gas 228230，effPrice 30052000 wei，l1Fee 缺失(UNKNOWN)，execFee 6,858,767,960,000 wei ETH。
- 父反例修复：已集成 airdrop 单边拒闭环、malformed hex 抛 UNKNOWN 边界防护。
- 产物校验：cases.json SHA256 `3d87b88456335ffb2dd69f4d973ba731aa8c6d96150d56f59f16d585d876a836`，cases.csv SHA256 `24854fef7020c3b7dee0e0a422fd944b938158ea50223cf8023d4ae612877c94`。
- G015 判定：真闭环未证，处理状态统一为“证据待齐不定档”，净利与路线 UNKNOWN，撤销默认 LOW_COST_STANDBY。
