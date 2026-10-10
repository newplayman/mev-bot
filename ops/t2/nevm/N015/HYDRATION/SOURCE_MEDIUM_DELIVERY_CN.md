# N015 Hydration 普查交付说明

## 1. 任务范围与执行概况
- **任务编号**：N015-HYDRATION
- **工作区路径**：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-nevm-n015-hydration`
- **独立分支**：`nevm/n015-hydration`
- **目标网络**：Polkadot Hydration (Parachain 2034)
- **冻结窗口**：UTC 2026-10-10T20:29:06Z 至 2026-10-10T21:29:06Z（区块高度 15642064 至 15643571，共计 1,508 块，耗时 3600 秒）。
- **覆盖模式**：100% 全量扫描（1,508 块无遗漏穷举审计，非概率抽样）。

## 2. 交付产物与路径清单
- **普查脚本**：`tools/onchain_research/n015_hydration_census.py`
- **中文普查报告**（<=40 行）：`docs/onchain-research/nevm/N015_HYDRATION_CN.md`
- **结构化结果**：`ops/t2/nevm/N015/HYDRATION/RESULT.json`
- **N003 拟新增行**：`ops/t2/nevm/N015/HYDRATION/PROPOSED_ROW.json`
- **交付说明文档**：`ops/t2/nevm/N015/HYDRATION/DELIVERY_CN.md`
- **数据缓存落盘**（只读落盘在指定目录，总容量 < 100MB，远低于 2GB 限制）：
  - 路径：`/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/n015/HYDRATION/20261010T212613Z/`
  - `non_empty_blocks.json` (SHA256: `d9567751c68b2ed5fbee04c6a29e06c440c07dbff9d14698e1dadb7f8495e77f`)
  - `decoded_blocks.json` (SHA256: `bfe1fd436e6e5c5bf2b8f6043ead0a4c2055811c22a5319af83a85e45b58ae27`)
  - `three_raw_samples.json` (SHA256: `36ee4f5b7ec64cf51a625bc7b78b03058725a893bd5b26ce564be6f7806adefa`)

## 3. 核心普查数据与判据
- **全窗口 Extrinsics 总量**：3,058 笔（含 inherent 区块头与校验数据）。
- **用户/签名者 Extrinsics**：28 笔（10 个独立签名者）。
- **真实 DEX Swap 交互**：18 笔（涵盖 Omnipool、Stableswap、Aave 借贷抵押 3 跳至 4 跳组合路由）。
- **严格循环套利证明**：**0 笔**（所有 18 笔交互均为单向兑换或资金调度，无签名者单笔或跨笔同资产闭环收回；依据规则总体上界标为 UNKNOWN）。
- **失败与小费竞争**：
  - 失败交易：1 笔（3.57% 失败率），损失费用 11.771886 HDX（0.090116 USD）；
  - 小费竞价：在区块 15643533 观测到两名 Bot 同块竞价，Tip 占总费用 60.4%（全窗口 Tip 24.504840 HDX / 0.187589 USD）；
  - 失败原因：`router.TradingLimitReached`（滑点超限被抢跑淘汰）。
- **DefiLlama 90 天 DEX 量代理**：
  - 中位：1,676,688 USD/天
  - 峰值：7,303,169 USD/天（峰值/中位 = 4.3557）
  - P90：3,967,916.70 USD/天（P90/中位 = 2.3665）
- **覆盖比与退化报告**：由于已证原子套利净收益为 0，覆盖比分母退化，明确报告为 `UNKNOWN (DEGENERATE)`。

## 4. 三笔候选/排除例浏览器与数据复核
1. **成功 4 跳带高 Tip 交易**：
   - 区块/序号：`15643533-2`
   - 签名者：`13b6hRRYPHTxFzs9prvL2YGHQepvd4YhdDb9Tc7khySp3hMN`
   - 调用：`router.sell`（USDC -> aUSDC -> 2-Pool-HUSDC -> Omnipool -> aDOT -> DOT）
   - Tip / 总费用：12.689613 HDX / 13.299607 HDX
   - 链接：[Subscan Extrinsic 15643533-2](https://hydration.subscan.io/extrinsic/15643533-2)
2. **同块竞争失败 4 跳交易（排除非闭环/抢跑例）**：
   - 区块/序号：`15643533-3`
   - 签名者：`1xqGHvwZrNY6Ybkmv9EJFb1vbr9cKUABKakpC38Fqfbotwr`
   - 调用：`router.sell`（USDT -> aUSDT -> 2-Pool-HUSDC -> Omnipool -> aDOT -> DOT）
   - 结果：`router.TradingLimitReached` 失败，损失 11.165226 HDX Tip 与 11.771886 HDX 手续费
   - 链接：[Subscan Extrinsic 15643533-3](https://hydration.subscan.io/extrinsic/15643533-3)
3. **成功 3 跳交易**：
   - 区块/序号：`15643535-2`
   - 签名者：`13b6hRRYPHTxFzs9prvL2YGHQepvd4YhdDb9Tc7khySp3hMN`
   - 调用：`router.sell`（Asset 1000624 -> Omnipool -> 222 -> Stableswap 111 -> 1002 -> Aave -> USDT）
   - Tip / 总费用：0.050000 HDX / 0.640654 HDX
   - 链接：[Subscan Extrinsic 15643535-2](https://hydration.subscan.io/extrinsic/15643535-2)

## 5. 建议与后续
- **分类建议**：**低成本待命（建议交一级裁决）**。
- **依据**：Hydration Substrate 原生多跳路由成熟、无许可 RPC 稳定可用，但当前 1 小时窗口原子套利证据为 0。符合低成本免投入观察特征。
