# 一级人审：G2 注册表（含 oracle_type，2026-10-12 ~12:00Z）

输入：`DATA/gen/c2/c112/oracle/collateral_registry.oracle_typed.json`（241 个市场，借款币均在 USDC/WETH/EURC/cbBTC 内）。

## 结论：第一期候选 31 个市场，等两项条件满足后才置 `s1_eligible=true`
- 规则：预言机为 `morpho_chainlink_v2`（Morpho 官方工厂创建、feed 是 Chainlink），且抵押品属于 **WETH / cbETH / wstETH / cbBTC / rETH / weETH**。清单：`ops/c2/gen/T1-G2-PHASE1-MARKETS.json`（31 个：wstETH 8、cbETH 7、WETH 6、cbBTC 4、rETH 3、weETH 3）。
- **其余 210 个本期全部排除**：custom 79 个、UNKNOWN 40 个、非 Chainlink feed 34 个，以及 Chainlink 预言机下的长尾抵押品（股票代币、cbXRP/cbDOGE 等包装币、各类收益稳定币、ezETH 等）。理由：退出深度和代币行为都没核过，第一期只求跑通。
- 抵押品代币地址：WETH `0x4200…0006`、cbETH `0x2Ae3…Ec22`、wstETH `0xc1CB…e452`、cbBTC `0xcbB7…33Bf`、rETH `0xB6fe…624c`、weETH `0x04C0…150A`。

## 置为可用前还缺（派 c2-gen）
1. **代币安全属性**（6 个字段目前都是 null）：对上面 6 个抵押品做只读核查并附证据——EIP-1967 / Transparent / Beacon / UUPS 的 implementation 和 admin 槽、字节码里有没有 pause / blacklist / 转账钩子的函数选择器、Sourcify 上是否已验证、是否 rebasing 或收转账费。
2. **按规模的退出深度**：每个市场按 repay \$500（主流）和 \$200 的规模报价，深度须 ≥2× repay（§7 ③）。可以直接复用 G3 的按规模报价。

## 待用户裁决：§7"排除可升级代理"是否对主流发行方代币放宽
- 预计（待第 1 项证据确认）：cbBTC（Coinbase，代理合约，带黑名单 / 暂停）和 wstETH（Lido 跨链桥代币，代理合约）属于可升级代理；严格执行 §7 就会排除这两种主流抵押品。
- 一级建议**放宽**，理由有二：①清算加换币在一笔交易里原子完成，代币行为一旦异常，整笔回滚，最多损失 gas（日 gas \$4、累计净亏 \$10 止损兜底）；②§7 本来就把 USDC / EURC / cbBTC 列为借款兼利润币，它们同样是带黑名单的代理合约，抵押品一侧单独排除并不一致。
- 建议口径：发行方明确（Coinbase / Lido / Circle 等）的代理合约可以放行；收转账费、rebasing、带转账钩子的代币照旧排除。
