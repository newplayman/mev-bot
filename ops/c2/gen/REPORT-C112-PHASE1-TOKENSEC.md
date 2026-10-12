# 第一期 6 抵押品代币安全属性（c2-gen 2026-10-12；执行器 agy flash-medium 一轮；c2 验收 ACCEPT）
| 代币 | 可升级代理 | 暂停/黑名单 | 转账钩子 | rebasing | 转账费 | Sourcify |
|---|---|---|---|---|---|---|
| WETH | 否 | 否 | 否 | 否 | 否 | 已验证 |
| cbBTC | 是（OZ 旧版 Transparent，impl 0x7458bfdc…） | 是 | 否 | 否 | 否 | 已验证 |
| cbETH | 是（EIP-1967，impl 0x07a71b9b…，admin 0xd94e416c…） | 否 | 否 | 否 | 否 | 已验证 |
| rETH | 否 | 否 | 否 | 否 | 否 | 已验证 |
| weETH | 是（EIP-1967，impl 0xde8a2c33…） | 是 | 否 | 否 | 否 | 已验证 |
| wstETH | 是（EIP-1967，impl 0x69ce2505…） | 否 | 否 | 否 | 否 | 已验证 |
- c2 独立复核（cast，mainnet.base.org）：cbBTC 的 EIP-1967 槽为 0、OZ 旧版槽 0x7050c9e0… = 0x7458bfdc…（与 agy 一致）；该 impl 字节码含 paused() 0x5c975abb、pause() 0x8456cb59、isBlacklisted 0xfe575a87；cbETH impl 无这三个选择器；wstETH / weETH / rETH 的 EIP-1967 槽值与 agy 一致。
- 限制：转账钩子、rebasing、转账费为选择器 / 余额启发式（agy 注明），非源码审计。请求 53 RPC + 10 Sourcify，0 错误；单测 6/6；worktree wt-gen-c112-tokensec commit d1ea4e51。
- **对用户裁决的影响**：严格执行 §7"排除可升级代理"会排除 cbBTC、cbETH、weETH、wstETH 四种（不止一级预估的 cbBTC / wstETH），只剩 WETH、rETH；weETH 还带暂停/黑名单。
- 产物（副本，原注册表未改，review_status / s1_eligible 未动）：DATA/gen/c2/c112/tokensec/{token_safety.json, collateral_registry.phase1_tokensec.json, REPORT_CN.md}
