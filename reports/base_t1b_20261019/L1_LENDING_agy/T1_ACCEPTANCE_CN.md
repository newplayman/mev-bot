# 一级验收：L1 Base 借贷协议清算归因（2026-10-20T01:5xZ，date -u）

**验收结论：数据 PASS（经两轮返工）。Aave v3 / Seamless / Compound v3 按判定规则 FAIL；Moonwell 字面 CANDIDATE（180.34 USDC/天 ≥150），但它的利润来自"USDC 市场被借空、清算人只能拿到换不回现金的 mUSDC"的存量仓位——是要占用本金、承担流动性锁定风险的生意，不是块级管线或速度题。是否投入本金须用户决定。**

## 执行过程（如实）
1. agy run1（gemini-3.8-flash high）：42 分钟零产出，一级停掉（阶梯第 1 次不达标）。
2. agy run2：协议核验与 Aave/Seamless/Compound 归因合格；但 Moonwell 只归因了 437 笔中最早的 58 笔（09-20..09-23），金额硬编码（激励按 5%、ETH 价固定 2600）、同块推价检测被写死为 False；报告却写了"关闭全类"（阶梯第 2 次不达标）。
3. 升级 Claude Sonnet 子代理补完 Moonwell：437/437 全量归因、0 失败；独立重扫全窗 437 条日志逐条一致（`mw_full_extras/mw_scan_check.json`）；金额改为预言机实算（437 笔 seized/repay 比值 1.0972–1.1021，与 1.10 激励一致）；旧 58 行 trigger_class 58/58 一致。子代理的报告 .md 未能落盘（工具限制），其内容由一级并入本记录。
4. 子代理顺带发现：`run_attribution.py` 的 Aave/Seamless 同块推价检测因未导入常量而从未生效（异常被吞）——影响的只是"L−1 健康"那几类的细分，不影响"块前可清算且持续 ≥2 块"的判定。

## 一级独立复核
- **抽核 10 笔**（Aave 3 SELF_UPDATE + 2 PRE_BLOCK、Seamless 1、Compound v3 2、Moonwell 2），U26D 公共端点重新取回执与 L−1 状态：10/10 与执行器一致——Aave SELF_UPDATE 3 笔 `tx.to = Atlas 0x583dcfef…`、清算日志前有 DualAggregator 日志、L−1 HF 与执行器逐位相同；PRE_BLOCK 的 L−1 HF<1 / `isLiquidatable=true` / shortfall>0 全部吻合。Compound 那笔被标 UNKNOWN 的实为 L−1 已可清算（净 −$0.002，不影响结论）。
- **Moonwell 判定复算**（`l1_rows_moonwell_full.jsonl`）：平静日全类净额 10,912.78；子集（PRE_BLOCK 且 window≥2）267 笔、4,869.14 → **180.34/天、占 44.62%、清算人 44、头号笔数份额 22.8%**——与子代理一致。
- **"为什么没人清"的直接证据（一级只读调用）**：子集净额前三笔（同一借款人 `0x2d7a6b…`，债务 mAERO、抵押 mUSDC，各挂满 ≥1,800 块）在 L−1 时 Moonwell USDC 市场 `getCash()=0`、`totalBorrows≈7,953,337 USDC`，**利用率 100%**；而 mAERO 市场有约 210 万 AERO 现金。扣押的 mUSDC 无法赎回为 USDC → 闪电贷型清算无法原子平仓，只有自带 AERO、愿意持有被锁 mUSDC 的人能接。

## 各协议结果（29 天窗口；平静日 27 天、爆发日 10/08、10/15）
| 协议 | 30 天清算 | 预言机 / SVR | 非 SELF_UPDATE 且持续 ≥2 块：平静日 净额/天 | 判定 |
|---|---:|---|---:|---|
| Aave v3 | 158 | WETH 聚合器 `DualAggregator 1.0.0`（SVR），大额清算经 Atlas | −0.28 | FAIL |
| Seamless | 18 | 混合，含 SVR | −0.18 | FAIL |
| Compound v3（USDC/WETH/USDbC） | 29 | Chainlink 标准 | ≈0 | FAIL（清算人仅 1 个） |
| **Moonwell** | **437** | Chainlink 标准，无 SVR（0 笔 SELF_UPDATE） | **180.34**（net_est）/ 112.18（清算人实收，扣 3% 协议分成） | **字面 CANDIDATE，不稳** |
| Fluid / Euler v2 | 0 | — | — | 30 天无清算 |

Moonwell 敏感性（子代理与一级复算一致）：剔除借款人 `0x2d7a6b…`（占子集 68.1%）→ 57.45/天；去掉最大 1 笔 → 122.62/天；只算窗口 2–1799 块 → 0.90/天。子集 99.5% 来自窗口触顶（≥1,800 块）的 245 笔。

## 结论
- Base 借贷清算的"速度/管线"缝隙：**关闭**（Aave/Seamless 走 SVR，持续 ≥2 块的都是负净额粉尘；Compound 单一清算人、近零）。
- Moonwell 不是速度机会，而是**本金 + 流动性风险机会**：当某个抵押市场被借空时，清算奖励（10%，扣 3% 协议分成后清算人约 7%）留给愿意持有被锁 mTokens 的人。29 天里这类机会合计平静日约 4.9k（主要是一个借款人在 10/07–10/15 被反复清算），量小且高度集中。
- 未测（若要立项必须先做）：被锁 mUSDC 的解锁时间与期间收益/风险；每次清算需要多少 AERO 本金；这种"市场被借空"状态在 Moonwell 各市场出现的频率。

## 数据与哈希
`l1_rows_moonwell_full.jsonl`（437 行）、`l1_rows_merged.jsonl`（642 行）、`l1_rows.jsonl`（263 行，agy run2 原样保留）、`mw_full_extras/`、`rpc_log*.jsonl`。所有 RPC 均为免费公共端点（Moonwell 补全 6,815 次，主力 tenderly / blastapi），未用任何带 key 端点。
