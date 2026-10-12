unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.

# C036 RH 链全历史"同资产多池 / 多费率档"爆发窗口回溯（只读；10/13 01:30Z 前交付）

GOAL：10/12 盘中出现过一次爆发事件：约 30 min 内，USDG / NVDAx3L（`0xf51fb54de60f6e16252e852a5ed0e60b8307606a`）的两个 Uniswap V4 费率档池（pool id `0x044011363351aeb1b983654246584dff42bea604bc8141bc20e358cec45699c5` / `0x59de14b62a322e317e753fa23a23b72db0b8c4b593649e69ebcef09c456e2718`）之间出现 23 笔套利，合计 $25.2k，单笔最大 +8,101 USDG（tx `0xb274633269cc663b8a472823e8d96d80fa5fcee3908917df900da7c9460edf59`，块 86,736,545）。问题：**从 RH 链有数据以来，这类事件多久发生一次、每次多大、是什么资产、谁赢**。

数据源：家庭节点 archive RPC（Mac 直连 `http://192.168.3.111:8547`，或在 amd-mi50 `ssh d3-111-claude` 上用 `http://127.0.0.1:8547`）。getLogs 每次 ≤20k 块，并发 ≤8；amd-mi50 上 `nice -n 10`、单作业 ≤4 GB；新鲜度闸门 eth_syncing=false。免费只读，不碰 feed，不碰 Alchemy / key2。

## 步骤（按序；时间不够时，先交完成的部分并写 UNKNOWN）
1. **多池组合清单**：
   - V4 PoolManager `0x8366a39cc670b4001a1121b8f6a443a643e40951` 的 `Initialize` 事件（全历史）→ (currency0, currency1, fee, tickSpacing, hooks, poolId)；
   - V3 各工厂的 `PoolCreated`（工厂地址参考 `wt-c2liq-coverage/tools/r046_coverage.py`、`wt-c2liq-midtier/tools/c014_midtier_r2_prepare.py` 里的类型表，只读这两个文件的相关片段）。
   - 按无序代币对分组，保留池数 ≥2 的组合，记录各池类型、费率、hook。
2. **价差时间线**：对这些组合只抓各池的 Swap 事件（V4 Swap 用 topic1 = poolId 过滤；V3 用池地址过滤），取每次 swap 后的 sqrtPriceX96 → 价格。逐块维护各池最新价格，计算组合内两两价差 |ln(p_i / p_j)|，再减去两池费率之和，得到"超额价差"。
3. **爆发窗口定义**：同一组合的超额价差 ≥ 20 bps 持续 ≥ 5 min（按块时间），**或者**同一组合在 30 min 内出现 ≥5 笔"同一 tx 同时 swap 该组合两个池"的交易（即套利）。相邻 10 min 内的窗口合并。
   - 每个窗口记录：开始 / 结束 UTC、时长、峰值超额价差、窗口内套利 tx 数、主要赢家地址（from / to）。
4. **可构造毛利**：对每个窗口，用已有管线同口径算毛利——amd-mi50 `~/mev-research/liq/r046-weekday-c2/tools/r046_window_collect.py` 加 `r046_full_stream_runner.py`（用法见 `ops/c2/liq/specs/C017-1012-RERUN.md` 第 1 步），得到窗口内对手套利 profit_usd 合计。窗口太多时，按峰值超额价差排序，取前 30 个跑，其余只给套利笔数和 UNKNOWN。
   - 校验：必须重新找到 10/12 那次事件（块 86,729,116–86,745,520 附近，约 $25.2k）。找不到就说明定义或扫描有问题，先修再交。
5. **资产分类**：每个代币读 symbol / decimals，分类为股票代币（含 x / 杠杆变体）、杠杆代币、稳定币、其他。

## 输出（OUT = `/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/c036/`）
- `pairs.csv`（多池组合）、`bursts.csv`（每个窗口一行，字段同上）、`c036_scan.py`（可复跑，带缓存）、`REPORT-C036.md`（≤35 行），内容包括：
  - 扫描覆盖的块区间与天数；
  - 爆发次数与**月频率**；
  - 毛利分布（p50 / p90 / max）；
  - 资产类型占比；
  - 赢家集中度（前 3 地址的份额）；
  - **年期望**：月频率 × 每次可构造毛利 × 捕获率 q（分别按 q = 5% / 10% / 25%）× 12，对比节点成本 $16.8/天（约 $6,132/年）。
- 只读；不发交易；禁止删除；数字来自原始数据，不知道写 UNKNOWN。Do NOT use run_in_background / background shells; run everything in the foreground and finish. 不 git push。
