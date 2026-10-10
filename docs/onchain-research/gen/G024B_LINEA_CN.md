# G-024B Linea 循环套利只读普查（v2 修订）
> 二级部分接受附注（一级22:12Z常设规则）：27daa419仅接受有界流水诊断、333份raw SHA、7 tests及Berachain两笔真实失败费样例；真实闭合路线、全窗失败覆盖、完整L1/费用规则与净利均UNKNOWN。六链状态证据待齐，不定档；strict=0是未证闭环，不证明市场不存在。以后闭环只调用G024M公共模块。

- 真实块映射冻结窗口：区块 32286977–32287237，时间戳 1791664991–1791668589（跨度 3598 秒，约 1.00 小时）。
- 官方确认：chainId=59144（RPC 强校验通过，不符立即中断），native fee 单位为 ETH。公开免费端点 `https://rpc.linea.build`。
- RPC 账簿：累计恢复 280 次基数，本链现累计记账 49 次，HTTP 200，无 429。历史初档无 ledger 标 UNKNOWN。
- 候选提取：总 Swap 日志 43 条，>=2 Swap 候选 tx 共 10 笔，抽样 10 笔（100% receipt 覆盖）。
- 严格闭环 vs 单币净动诊断（第一性原理出入流准则）：
  - 严格闭环路由验证数：0 笔（未完成链上逐池真实方向与白名单独立验证，严守不虚构通过）。
  - 单币双向净动诊断候选：0 笔（必须同时具备流入与流出，且他币净动 ≤ dust）。
  - 单边转账/入账（含空投）：7 笔（原口径误将单边 100 单位入账判为闭环，现纠正排除）。
  - 多资产未闭合/断裂：3 笔。
- from/to 统计：抽样 top1 from 签名者 `0x0a8577eb...` 占 1/10 (10%)；top1 to 执行合约 `0x6131b5fa...` 占 2/10 (20%)，分母为 10 笔。
- 失败交易与费用有界扫描：
  - 目标 to 合约在冻结窗口扫描 30/261 块（缺口 231 块，覆盖度 PARTIAL，原始证据见 `raw/failure_scan_evidence.json`）。
  - 观察 target to 交易 2 笔，失败 0 笔；抽样失败费 0，全窗失败费用声明为 UNKNOWN_DUE_TO_PARTIAL_WINDOW，严禁充零。
- 可复核样例 1：`0x01535565...`，block 32286997，index 2，gas 589781，effPrice 46640397 wei，totalFee 27,507,619,983,057 wei，单边入账。
- 可复核样例 2：`0xacc046b2...`，block 32287003，index 0，gas 446580，effPrice 74855402 wei，totalFee 33,428,925,425,160 wei，多资产未闭合。
- 父反例修复：已集成 airdrop 单边拒闭环、malformed hex 抛 UNKNOWN 边界防护。
- 产物校验：cases.json SHA256 `67162241b0be934fcbc11e5c98eb06a2eabc5817c27abeb6b7bfb64e687ee275`，cases.csv SHA256 `06284a32f46f18325ebbcb5faad541fe3758cae22c3dfa955a3e520d06589fba`。
- G015 判定：真闭环未证实，处理状态统一为“证据待齐不定档”，路线与净利 UNKNOWN，撤销默认 LOW_COST_STANDBY。
