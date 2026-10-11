# G024AA Conflux eSpace
- 实际完整窗口：2026-10-10 23:32:01 UTC → 2026-10-11 00:32:01 UTC；158782745–158785908（3600s），chainId 1030，snapshot fresh。候选总量 39。
- 单链/全局请求预算：≤1500/≤4500；当前本次请求为 Conflux 138、BitTorrent Chain 40、Dogechain 1（累计均从各 ledger 重建）。
- 标准 V2/V3 Swap 需 runtime keccak topic 与数据 shape 正确且同 tx 至少两条；V4/hook/非标事件 UNKNOWN。
- Conflux 候选 39/receipt 39；20 个确定性块做 full-block 费用抽样，窗口 3,164 块，块覆盖 0.632%（同 to top3 仅样本地址）。
- BitTorrent Chain 候选 0；没有 receipt 样本。旧版流程仍抽取了 20 个 full-block（窗口 1,747 块，1.145%）；这是无候选时不应发生的有界偏差，已在采集器修复，费用与候选指标不据此推断。
- Dogechain 首个 chainId 请求遇 TLS EOF；仅 1 次请求，无身份、窗口或候选结论；错误保留在 ledger/raw/manifest。
- 闭环只经公共 cycle_closure.analyze；真实 closed fixture NOT_TESTED、WETH/native NOT_VALIDATED；净利、route、bot、USD、infra 及未扫费用 UNKNOWN。
- G015 三档证据不足；不得将 observed_token_cycle/gross 解释为真实盈利循环。
- 每链原始窗口与请求累计见各 manifest；raw body 与 SHA ledger、逐笔 JSON/CSV、stdout 在外置 g024aa 数据目录。
