# G-003：Robinhood 链公开有偿函数与美股开盘价差核验

- 日期：2026-10-09 | 状态：DONE | 判定：**证伪（FALSIFIED）**
- 约束：只读分析（反编译字节码/EVM trace/历史收据）；RPC ≤0.2 rps（Pocket）；无私钥/无发交易/无 WS。
- 数据与归档：`/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g003/`

## 1. 公开有偿函数（Bounty / Poke / Harvest）核验：无调用者奖励
1. **NET/sNET Staking `rebase()`**（`0xb078cc...`，`0xaf14052c`）：任何人可调用（周期 8h）。字节码反汇编（`0xce5-0xf50`）与样本 tx `0x924687e3...`（块 84018568）证实：调用者实际奖励为 **0**（无向 caller 转账操作）。协议增发系进入全局质押池；调用者为套利 bot（在同 tx 中利用指数跳变做 V3/V4 现货套利）。
2. **Distributor `distribute()`**（`0x79e71f...`，`0xe4fc6b6d`）：字节码 `0x605-0x64c` 强校验 `require(msg.sender == staking)`，外部任何人调用直接 revert；caller reward 为 **0**。
3. **TWAP `checkpoint()`**（`0x929631...`，`0xc2c4c5c1`）：任何人可调用（周期 30m）。字节码与样本 tx `0x7312cd22...`（块 84051802）证实：调用者实际奖励为 **0**，调用者自费垫付 48,490 gas。调用者为 keeper 或清算 bot 提前布局 Morpho 离散跳变窗口。
4. **其他协议（Ramses / Steer / MetaMorpho）**：均未发现向任意外部调用者发放可用资产的 harvest/poke bounty。

## 2. 美股开盘与周日重开预言机交易场所检索：未发现公开对手盘
1. **预言机开盘行为（Contemporaneous 120 轮真实记录 `feed_nvda`）**：
   - **周末停牌**：存在 52.1h（09-28）与 54.9h（10-05）长停牌，美东周日夜盘（UTC 周一 00:00）迎来首轮更新（变动 0.08%~0.17%）。
   - **常规开盘**：美东 09:30（UTC 13:30）开盘后 30s（如 10-08T13:30:30）触发首轮更新，单跳变 -0.59%。
2. **交易场所检索（Searched Coverage）**：
   - 覆盖 Uniswap V2/V3/V4、Ramses、Rialto Router（`0xc94135b6...`）与 propAMM 池。
   - **判定**：在上述覆盖范围内**未发现**按预言机定价的公开交易场所（not found within coverage rather than global nonexistent）。propAMM 设有严格调用者白名单；DEX 为独立 AMM 机制，不与预言机强绑定成交。
   - **不可行性**：无公开 Oracle AMM 对手盘，不存在跨场所无滑点锁定开盘价差的确定性套利。

## 3. 裁决与最便宜的下一步测试
- **判定**：**证伪（FALSIFIED）**。RH 上不存在通过调用公共函数直接领取 bounty 的无风险收益通道；亦无公开预言机股票交易场所可供无滑点套利。
- **最便宜下一步测试**：$0 成本。继续复用现有 L1/T8 监控；若需捕获开盘波动，仅需在美东 09:30:00 监控股票代币在 V3/V4 间的跨池延迟（即 SPEC L2 范围），无需关注不存在的预言机场所。
