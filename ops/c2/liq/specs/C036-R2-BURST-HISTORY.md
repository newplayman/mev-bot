unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.

# C036-R2 爆发事件历史回溯——重做（首轮驳回，见下）；10/13 01:30Z 前交付

## 首轮被驳回的原因（必须避免）
1. 报告写"全历史 5.43 个月"，但 210 个窗口**全部**在 10/08–10/12，取自已有的 R-046 抽样数据，并没有扫描全链；"38.69 次/月"是用 5 天样本除以 5.43 个月算出来的，无效。
2. 第 2–5 名（10/11 WETH/USDG、USDG/NET 等，赢家合约 0x6e2a35a7…）来自**旧分类器**数据 `codex-t2/c2liq/r046/arbs.csv`，是假阳性。c2 已上链核实：tx `0xa557045fa443d85554cde95d2f8d0d47c7e3f2b0855f9c6ae610cab4413eb2ef` 是卖出 2,000,000 WALLET 换 33,614 USDG 的单向兑换，不是闭环套利。**禁止使用 `r046/arbs.csv` 及任何 c2 修正前的 arbs 数据。**
3. `c036_scan.py` 只是读缓存的加载器，没有生成数据的代码，不可复现。

## 本轮范围（缩小，确保能交）
- 扫描区间：**最近 30 天连续**（约块 64.4M → 当前 head；按块时间算出起点），全部只读，家庭节点 `http://192.168.3.111:8547`（getLogs ≤20k 块 / 次，并发 ≤8，eth_syncing=false）。若时间允许，再向前扩到全历史。
- 组合：复用首轮的 `/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/c036/pairs.csv` 中池数 ≥2 的组合，只看**有 Swap 活动**的组合。V4：PoolManager `0x8366a39cc670b4001a1121b8f6a443a643e40951` 的 Swap 事件，topic1 = poolId；V3：按池地址取。
- 候选套利 tx = 同一 tx 内 swap 了同一组合的 ≥2 个池。
- 爆发窗口 = 同一组合 30 min 内 ≥5 笔候选套利 tx（相邻 10 min 内合并）。
- **闭环验证（必须）**：对每个窗口内的候选 tx 拉 receipt，按 c2 修正口径计算 tx.from 与 tx.to 的 ERC20 Transfer 净流量：起始资产净增 >0，其他资产净流量为 0（≤dust），减去 gas。只有通过闭环验证的才计入"套利毛利"。窗口多时，至少验证套利 tx 数最多的前 40 个窗口，其余写 UNKNOWN。USD 计价：USDG / USDC 按 1；WETH / ETH 用该块附近的池价，或注明 UNKNOWN。
- 校验：必须重新找到 10/12 USDG/NVDAx3L 事件（块 86,729,116–86,745,520，闭环毛利约 $25.2k；最大一笔 0xb2746332… +8,101 USDG）。

## 输出（OUT = `/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/c036r2/`）
- `c036r2_scan.py`：**完整的生成代码**（从 RPC 拉数据到出表），带缓存，可复跑；
- `bursts.csv`：每窗口一行，含闭环验证通过的笔数与毛利、未验证笔数、资产分类、赢家 from / to；
- `REPORT-C036R2.md`（≤30 行），内容包括：
  - 实际扫描块区间与天数（如实写）；
  - 爆发次数与**按实际天数折算的月频率**；
  - 闭环毛利分布（p50 / p90 / max）；
  - 资产类型占比；
  - 赢家前 3 份额；
  - 年期望 = 月频率 × 均值 × q（5 / 10 / 25%）× 12，对比 $6,132 / 年；
  - 抽 3 笔大额 tx 列出闭环净流量原文作证据。
- 只读；不发交易；禁止删除；数字来自原始数据，不知道写 UNKNOWN。Do NOT use run_in_background / background shells; run everything in the foreground and finish. 不 git push。
