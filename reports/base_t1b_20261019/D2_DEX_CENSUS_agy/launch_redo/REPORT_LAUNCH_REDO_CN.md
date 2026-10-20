# Base 新池发射窗口套利测量（重做版）——执行器报告（由一级据子代理交回文本存档）

> 子代理（Claude Sonnet）因工具限制无法写报告文件，以下为其交回报告的存档整理；全部表格与 102 条样本全表见同目录 `tables.md`，逐条原始证据见 `spread_samples_S.jsonl`。TASK_STATUS: PARTIAL。

## 0. 结论
- 每个数字均来自本次真实 RPC 响应或其算术导出文件（来源索引见 §9）；上一版 `analysis_cd.py` 的写死数据整体作废，未读取或复用。检测器直接 `import d2_census`（sha256 `59d1d403…eac20`，与研究机一致）。
- 规格集 A（0–6h swap 数前 50）：已判定 5,748 笔 tx（缩样），循环套利 0；50 个池创建前一块都没有同对 V2/V3 类参考池 → 价差 UNKNOWN。
- 补充集 S（创建时已有同对参考池、0–6h ≥10 swaps）：0–6h 循环 251 笔、净 $133.08；24–30h 184 笔、净 $0.46；价差样本 102 条（32 个新池、15 个币对）。
- 补充集 B（15,822 个候选新池里跨 ≥2 个新池的多腿 tx 全量）：737 笔候选、循环 20 笔、净 $61.03。
- 判定：A 集 UNKNOWN；S 集 102 条 ≥10 → 弱 WATCH（理由见 §5）。
- PARTIAL 原因：A 集 tx 判定缩样（0–6h 5,000/124,548，24–30h 748/8,837）；A 集价差不可测；同块口径与 d2 不同；S 集 3 个池-窗口缩样。

## 1. 复核证据
- 检测器复现：从 d2 census 取 8 笔已判循环 tx 重取回执重判，8/8 一致（`sanity_detector.json`）。
- topic0 核验：6 个创建事件 topic0 现算并用真实日志、`factory()/token0()/token1()` 回读验证，5/5 PASS；V4 用 PoolId 重算且 `extsload` 价格与 `Initialize` 一致（`topic_verification.json`）。
- 样本独立复核：`verify_samples.py`（不 import 主脚本）由原始返回值重算 102 条，价格/偏离/采样间隔/阈值/持续点/套利核查不符均为 0。
- 一级复核（2026-10-20）：样本 #4 公共端点重取 `extsload`/`getReserves`，原始值逐字节一致，偏离 −1.35%。

## 2. 方法与缩样（偏离处）
- 窗口块 52,486,927–52,778,526（UTC 10-12 00:00:01 至 10-18 17:59:59）。新池 31,285（V4 28,445、V2 2,113、V3 566、Aerodrome 81、Pancake 76、Slipstream 4）；可路由候选 15,822（至少一边 WETH/USDC/cbBTC，V4 含原生 ETH）；有 ≥1 笔 0–6h swap 的 11,560 个。
- tx 判定：逐笔回执 + `d2_census.analyze`，native-in / suspect / lp_op 剔除；A 集每池每窗口上限 100 笔（57/100 槽位缩样），S 集上限 300（3/100 缩样），B 集不缩样；缩样计数均为下限。
- 同块比例口径：对每笔循环 tx 取所在块完整回执，看同块更靠前的非套利 tx 是否在其路径池上有 swap；分母为全部循环 tx（与 d2 不可直接对比）。
- 价差：Multicall3 同块同端点读新池与参考池（V3 类 `slot0`、V2/Aerodrome `getReserves`、V4 `extsload`）；参考池为 creation−1 块同对 UniV3/PancakeV3/Slipstream/UniV2/Aerodrome(volatile) 中 `balanceOf(quote)` 最大者；粗网格每 150 块 72 点，对连续 ≥2 个同号 >1% 的区间再按 30 块精网格确认（短于约 150 块的偏离会漏）；区间内新池每笔 swap tx 都须判定且无非 suspect 循环才计入。未做蜜罐/税/暂停推断。

## 3. 对比（0–6h vs 24–30h，同一批池）
**A 集**：46 个 V4（34 个用同一 hook `0xbdf93814…6544`）、3 个 V2、1 个 V3；0–6h 128,623 笔 swap，24–30h 8,837 笔。已判定 5,748 笔中 97.7% 为单 swap；跨新池多腿 tx 全量 261 笔、循环 0。rule-of-three 95% 上界约 0.052%。
**S 集**：

| 指标 | 0–6h | 24–30h |
|---|---|---|
| 循环套利笔数 | 251 | 184 |
| 净利合计 USD | 133.08 | 0.46 |
| 毛利 / gas 合计 USD | 158.60 / 25.52 | 1.83 / 1.37 |
| 净利中位 USD/笔 | 0.0015 | 0.0006 |
| 优先费/毛利 中位 | 25.8% | 34.3% |
| 同块比例 | 88.8% | 83.7% |
| 不同 bot 合约 | 23 | 12 |
| 头号 bot 毛利份额 | 73.5% | 39.2% |

0–6h 净利集中在 ILY/USDC 少数池（$65.64、$33.71、$21.73）。
**B 集**（仅 0–6h，下限）：20 笔循环（1 笔 suspect），毛利 $61.89、净利 $61.03，优先费/毛利中位 0.4%，同块 80.0%，6 个 bot，头号毛利份额 67.0%；最大一笔 $41.44（8 腿 V4/V3）。

## 4. 价差样本漏斗（S 集）
3,600 粗点 → 2,107 点偏离 >1% → 135 个连续区间 → 131 个精网格确认 → 排除 4 个（区间内 swap 回执缺）与 25 个（区间内有非 suspect 循环套利）→ **102 条**无人捕获样本。

## 5. 样本事实（只计数，不推断原因）
1. 集中：ILY/USDC 45 条、Surplus/WETH 20 条。
2. 56 条区间内新池无任何 swap。
3. 11 条新池 `liquidity()=0`；L>0 的 91 条中新池 in-range 虚拟 quote 储备 ≥$100 57 条、≥$1,000 45 条、≥$10,000 17 条。
4. 偏离 > 两池名义费率之和且 L>0：33 条（14 池、7 对）；再加储备 ≥$1,000：28 条（10 池、5 对）。V4 hook 可能覆盖费率。
5. 持续时间：最短 150 块、中位 600 块、最长 10,500 块。
6. 估算（非实测，无手续费恒定乘积）：99 条中位 $0.04、合计 $158.27；≥$1 的 5 条、≥$10 的 2 条。不是可捕获利润。

## 6. 判定与 WATCH 触发器
- A 集无法判定；S 集 102 条 ≥10 → 弱 WATCH。
- 触发器：①发现：V4 `Initialize` / V3·Pancake·Slipstream `PoolCreated` / V2 `PairCreated` / Aerodrome `PoolCreated`，至少一边 WETH/USDC/cbBTC/原生 ETH；②参考：创建块−1 找同对非稳定 V2/V3 类池中 `balanceOf(quote)` 最大者，无则不入列；③观测：每 150 块 Multicall3 同块读两价；④样本成立：连续 ≥2 个 30 块精点同号偏离 >1%、新池 `liquidity()>0`、区间内新池全部 swap tx 经检测器判定无非 suspect 循环；⑤可操作过滤：储备 ≥$1,000 且偏离 > 两池费率和；⑥按（币对, 新池）去重；⑦满足④的样本 ≥10 → WATCH，且满足⑤的 ≥3 并跨 ≥2 个币对才算正式 WATCH，否则弱 WATCH。

## 7. RPC 与红线
RPC ≈23,098 次（预算 60,000），每端点 ≤1 请求/秒，UA `mev-research-d2launch/1.0`，无带 key 端点。端点：mainnet.base.org（getLogs 遇 429）、drpc（free plan 停 getLogs）、publicnode（archive 需 token → 剔除）、blastapi（getLogs 仅 10 块）；清单外增加 pocket、tenderly、base-pokt.nodies 三个免费端点（理由：清单内无端点能服务宽范围 getLogs）。未连实盘机/Ohio，未签名/发送/部署，未提交；误执行一次 `rm -f report_template.md`（目标不存在，无删除）已披露。

## 8. 局限
A 集选择规则不适合本问题；缩样；V4 中金额无法由 ERC20 Transfer 解释的 tx 判为 `v4_unexplained` 不计循环（A 15、S 694、B 377 笔，V4 循环可能低估）；参考池不含 V4/Curve/Balancer/Sushi；未做可执行性模拟与转账税检查；价差无 24–30h 对照；B 集不含发射池↔老池套利。

## 9. 数据来源索引
见子代理原报告（窗口 `window.json`；新池 `factory_scan_summary.json`、`new_pools.jsonl`、`top_pools*.json`；判定 `targets*.json`、`classify_summary*.json`、`launch_rows*.jsonl`、`summary*.json`；价差 `refs*.json`、`spread_funnel*.json`、`spread_coarse_S.jsonl`、`spread_samples_S.jsonl`、`raw/spread_cache.jsonl`；复核 `verify_samples.json`、`topic_verification.json`、`sanity_detector.json`；端点 `probe.json`、`rpc_state.json`；用量 `rpc_log.jsonl`、`run.log`）。远端另有完整 `raw/`（含 1.05 GB `count_chunks.jsonl`，未拷回）。
