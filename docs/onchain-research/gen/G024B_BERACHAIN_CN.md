# G-024B Berachain 循环套利只读普查（v2 修订）
> 二级部分接受附注（一级22:12Z常设规则）：27daa419仅接受有界流水诊断、333份raw SHA、7 tests及Berachain两笔真实失败费样例；真实闭合路线、全窗失败覆盖、完整L1/费用规则与净利均UNKNOWN。六链状态证据待齐，不定档；strict=0是未证闭环，不证明市场不存在。以后闭环只调用G024M公共模块。

- 真实块映射冻结窗口：区块 27325166–27326966，时间戳 1791665048–1791668648（跨度 3600 秒，1.00 小时）。
- 官方确认：chainId=80094（RPC 强校验通过，不符立即中断），native fee 单位为 BERA（严禁当 ETH）。免费端点 `https://rpc.berachain.com`。
- RPC 账簿：累计恢复 280 次基数，本链现累计记账 268 次，HTTP 200，无 429。历史初档无 ledger 标 UNKNOWN。
- 候选提取：总 Swap 日志 859 条，>=2 Swap 候选 tx 共 248 笔，抽样 248 笔（100% receipt 覆盖）。
- 严格闭环 vs 单币净动诊断（第一性原理出入流准则）：
  - 严格闭环路由验证数：0 笔（未完成链上逐池真实方向与白名单独立验证，严守不虚构通过）。
  - 单币双向净动诊断候选：96 笔（具备实际支出与回流，且他币净动 ≤ dust；原 110 笔中扣除 14 笔单边入账）。
  - 单边转账/入账（含空投）：14 笔（纠正单边入账误判为闭环）。
  - 多资产未闭合/断裂：138 笔。
- from/to 统计：抽样 top1 from 签名者 `0x6e71f326...` 占 39/248 (15.7%)；top1 to 执行合约 `0x789b14c4...` 占 86/248 (34.7%)，分母为 248 笔。
- 失败交易与费用有界扫描：
  - 目标 to 合约在冻结窗口扫描 5/1801 块（缺口 1796 块，覆盖度 PARTIAL，原始证据见 `raw/failure_scan_evidence.json`）。
  - 观察 target to 交易 7 笔，真实捕获失败交易 2 笔（`status == 0`：`0x607139...` gas 34333, `0xe6d7bb...` gas 310731）；抽样失败执行费合计 345,407,333,467,633 wei BERA；全窗失败费用声明为 UNKNOWN_DUE_TO_PARTIAL_WINDOW，严禁充零。
- 可复核样例 1：`0xeb208e2e...`，block 27325233，index 2，gas 676915，effPrice 1000000000 wei，totalFee 676,915,000,000,000 wei BERA，多资产未闭合。
- 可复核样例 2：`0xaff94a02...`，block 27326238，index 1，gas 333753，effPrice 1000000000 wei，totalFee 333,753,000,000,000 wei BERA，多资产未闭合。
- 父反例修复：已集成 airdrop 单边拒闭环、malformed hex 抛 UNKNOWN 边界防护。
- 产物校验：cases.json SHA256 `ca7fe6595585910fb3ef3b37d8c5f303cbb0cb4e0e9a6c5c3f3cc921a6ba2c53`，cases.csv SHA256 `47ff4f617ed53b39c9d59ccdbf9c506cf2196ae4604c5f549692153d89aae9af`。
- G015 判定：真闭环未证，处理状态统一为“证据待齐不定档”，路线与净利 UNKNOWN，撤销默认 LOW_COST_STANDBY。
