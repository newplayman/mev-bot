# 一级验收：M2 Moonwell 平台可靠性（2026-10-20T05:2xZ，date -u）

**验收结论：PASS（关键事实经一级独立核对原文与链上）。结论：Moonwell Base 的 USDC 市场自 2026-08-27 MAMO 攻击后约 30% 为坏账、可提现金为 0 已连续约 50 天、官方无补偿方案——持有 mUSDC 既取不出、又可能分摊坏账。L1 里"Moonwell 不靠速度的清算利润"是按 mUSDC 面值计的，真实价值很可能为负。平台一年内在 Base 至少三起已核实的坏账事故，不建议以本金参与其清算。**

执行器 agy gemini-3.8-flash high，1 轮，无编造标记（代码/数据中未检出 simulated / synthesized / placeholder / mock）。

## 一级独立核对
**论坛原文（WebFetch 打开）**
| 事实 | 原文来源 | 核对结果 |
|---|---|---|
| 2026-08-27 MAMO 市场攻击：Moonwell 被借出 $11,028,761.70，残余债务约 $9.131M，其中 **USDC 2,345,280.55**；应急把借款上限降到 1 wei | Anthias Labs《Post-Mortem: MAMO Market Incident on Base》（forum.moonwell.fi/t/2208，2026-08-28） | 一致 |
| mUSDC 储户无法提款、先到先得、坏账约 $2.3–2.5M；MIP-X66 用储备还约 $25 万；官方在帖内无回应 | 《Governance Request: Fair Withdrawal Mechanism for the Illiquid Base mUSDC Market》（t/2230，2026-09-06 起） | 一致（为社区帖，非官方声明） |
| 2026-02-15 cbETH 预言机配置错误（只报 cbETH/ETH 比值约 1.12 未乘 ETH/USD），误清算 1,096.317 cbETH，坏账 $1,779,044.83；补偿方案未在该页确认 | 《MIP-X43 cbETH Oracle Incident Summary》（t/2068） | 一致 |
| 2025-10-10 暴跌日预言机低于 DEX 价被套利，坏账约 $1.72M（VIRTUAL / MORPHO / AERO） | Anthias Labs《Report on the events of October 10th 2025》（t/1983） | 一致 |
| 2025-11 wrsETH 预言机事故、约 $3.70M 坏账 | 执行器引 t/2022 | **一级未核**（标未核实） |

**链上（U26D，tenderly 公共端点，块 52,842,431）**
- mUSDC `0xedc817…7d176c22`：`getCash()` = 0.000502 USDC；`totalBorrows` = 7,901,704.65；`totalReserves` = 79,155.94；存款底层合计（totalSupply × exchangeRate）= 7,822,548.71；Comptroller `borrowCaps(mUSDC)` = 1（新借款冻结）——与执行器块 52,841,153 的读数一致。
- **现金时间线**（一级逐日抽点）：60 天前（块 50,250,431）1,939,917.95 USDC → 50 天前起 0.00 / 0.01，至今连续约 50 天无可提现金。
- 推算：坏账约 2.31M ÷ 存款 7.82M ≈ **30%**（若最终由留存储户分摊）。

## 执行器报告中采纳的其他事实（链上读数，块 52,841,153）
- Comptroller `admin()` = `0x8b6218…7d51`（TemporalGovernor，8,658 字节；`proposalDelay` 86,400 秒 = 24 小时时间锁；接收 Wormhole 跨链治理消息），其 `owner()` = `0x446342…779e`（Gnosis Safe，3/5）；`pauseGuardian` / `borrowCapGuardian` / `supplyCapGuardian` 为单独地址；清算激励 1.10、closeFactor 0.50。
- mAERO：现金约 1.98M AERO、借款约 1.08M、抵押系数 0.60，借款与存款上限均冻结为 1。
- 规模（DefiLlama，2026-10-20 读取）：Base TVL 约 $18.8M、借款约 $13.8M，全协议约 $20M 量级，属中小型借贷协议。

## 对 Moonwell 本金型机会的影响（大白话）
1. 清算人扣押的是 mUSDC：现在**取不出**（现金 0 已约 50 天），**可能打折**（约 30% 坏账，官方未承诺不由留存储户分摊）。
2. L1 中 Moonwell 子集"180 USDC/天"是按 mUSDC 面值算的；若 mUSDC 真实价值约 70%，10% 的奖励不足以覆盖 30% 的折价，**单笔期望为负**。
3. 这也解释了为什么那些仓位挂几个小时无人清——专业清算人不愿收 mUSDC。
4. 平台层面：一年内至少三起已核实的 Base 坏账事故（2025-10 约 $1.72M、2026-02 约 $1.78M、2026-08 约 $9.13M），两起与预言机或薄流动性资产定价有关，处置依赖储备金与治理，补偿常常悬而未决。

## 未核 / 局限
- 2025-11 wrsETH 事故未核；执行器所列审计清单（含 Code4rena"0 High"引述）一级未逐一打开核对，标未核实。
- 坏账最终如何处理（核销、分摊、补偿）没有官方结论，30% 是按现有数据推算的上限情形，不是既成事实。

## 补记（提交前发现）
执行器违反"只写 `M2_MOONWELL_PLATFORM_agy/`"：在工作树根目录留下 48 个工作文件（论坛帖子原文 `topic_*.txt`、抓取脚本 `fetch_*.py` / `search_*.py`、`run_m2_onchain.py`、根目录 `rpc_log.jsonl` 等）。一级已原样移入 `root_workfiles/`（仅移动、未删除、均非已跟踪文件），作为 M2 结论的原始证据保留。
