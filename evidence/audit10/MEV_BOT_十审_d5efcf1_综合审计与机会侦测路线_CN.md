# MEV_BOT 十审：d5efcf1 现状审计 + 机会侦测路线 + 自建成都节点的事前价值预判

日期：2026-09-23｜代码基线：`codex/audit-9fc5044-fixes@d5efcf1`（含 `1ff0338`）｜部署机：U26D
对照：《综合审计_74cc027》《下一步执行任务_74cc027》（`ATS_EVIDENCE_TO_QUOTE_V1`）、八审 `MEV_BOT_AUDIT8_2f83a4c`。
配套任务书：同目录《MEV_BOT_十审执行任务书_d5efcf1_CN.md》。

---

## 0. 一页结论

**一、agent 的"全部 100% 验收通过"不成立。** 可以确认的真实进展有：
- 决策门已降级为 `INSUFFICIENT_EVIDENCE`；
- Q0 已改为按 sqrt 平方计算；
- 双向 × 七档报价行已能落盘；
- reserve 返回错误时会停止采集。

但同时有 4 处与事实不符：
1. **夜间流水线的"实时套利计算"从未执行**：读取的清单文件名和目录都不对，3 个窗口的 swap、Q0、Q 计数全为 0；
2. **窗口之间跳过积压**：两次共丢掉 14,367 块，实际覆盖率约 61%；
3. **最新两个提交的 CI 都是 failure**：卡在 Clippy，`cargo test` 在 CI 上从未运行；
4. **"4538 默认值"仍在代码里，而它的回归测试是写错 key 的死断言**，永远不会失败。

**二、第一条真实闭环已经给出了有效的负结论。** 在 WETH/USDG 两个 Uniswap V3 池（0.01% / 0.05%）的 2,693 个有成交的块里，34,274 条成功报价中：
- **34,267 条为负**；
- 只有 1 个块的 7 档为正，1000 USDG 档最多毛利 +0.15 USDG（约 1.5 bps），还没扣 gas。

结论：**在这对主流池、这 30 分钟窗口内，没有观察到可捕获的优势（NO_EDGE_IN_OBSERVED_SCOPE）**。这也说明主流池已经被在位者压得很紧。限制条件：状态只在当前 tick 格内精确（跨格的 3,274 行被诚实拒绝）；只看了 2 个池、1 个窗口。

**三、研究方向应该转为"去哪里找还没被压平的错位"，以及"慢速也能做的非原子路线"。** 第 3、4 节列出 14 类可侦测的方式，其中 5 类现在就可以用免费数据开始侦测。

**四、自建成都节点在建成之前，就可以提前算出"能多赚多少"。** 关键实测：
- **排序器位于 AWS us-east-2（俄亥俄）**：交易提交端点解析到的 2 个 IP 都属于 us-east-2 EC2。
- 成都到排序器 TCP 往返约 203 ms，单程约 100 ms，约等于 1 个块。成都节点**能消除 RPC 的 0.7–2 秒检测滞后**，但**消除不了这 1 个块左右的地理时延**。

因此，成都节点能赚的钱，取决于"错位能存活 ≥ 2–3 个块"的那部分机会。它的规模现在就能用"错位存活时间分布 + 在位者捕获时间"做反事实测算（第 5 节）。这应该成为当前探针系统的**核心产出**。

---

## 1. 本次审计做了什么（证据边界）

| 类别 | 内容 |
|---|---|
| 远端核对 | U26D 上的 git（HEAD=d5efcf1 与远端一致）、运行进程、`OVERNIGHT_PROGRESS.json`、夜间各窗口的 manifest、`canonical_quotes.jsonl`（37,702 行逐行重算）、`DECISION_GATE.json` |
| 复跑 | `tools/test_audit9_regression.py` 5/5 通过，`test_wp5_classifier_regression.py` 5/5 通过（均只在 U26D 上，依赖外部路径）；`validate_package.py` 通过 |
| CI | GitHub Actions run `35839567682`（d5efcf1）、`35839197183`（1ff0338）：均 **failure**，停在 `Cargo clippy`（`rust/tests/audit9_regressions.rs:53` single_match）；其后的 cargo test、语义验证、包验证**均未执行** |
| 代码 | 两个 sonnet 子代理对 WP-A 到 WP-D 与 `overnight_pipeline.py` 逐行核对；关键行号由主审抽查属实 |
| 链上实测（只读） | 60 窗口 × 3 块全量日志普查（180 块、7,841 条日志、289 种事件）；三台主机到 sequencer/feed/rpc 的 TCP 与 TLS 时延；sequencer IP 的 AWS 区域归属 |
| 公开资料 | 子代理调研 RH 生态：Stock Token 机制、Chainlink 24/5、Morpho、Perpetra、Pons、Fables hooks、Ordo/BlockRazor/bloXroute、Bitquery/Goldsky/Dune/The Graph。二手来源已单独标注 |
| 未做 | 没有重新编译 Rust 或在本地跑 cargo test（CI 结果为准）；没有停止或改动 U26D 上运行中的进程；没有交易、签名或付费 |

---

## 2. 代码现状审计（d5efcf1，对照 74cc027 任务书）

### 2.1 声明与事实对照总表

| 项 | agent 声明 | 实际判定 | 证据 |
|---|---|---|---|
| 夜间"连续采集 + 套利机会实时计算" | 稳定运行 | **FAIL：计算从未发生** | `tools/overnight_pipeline.py:96-99` 读取 `<window>/MANIFEST.json`，但 capture 写的是 `RUN_MANIFEST.json`（`capture.rs:2239`），段清单 `MANIFEST.json` 在另一目录（`capture.rs:216/345`）→ 函数恒返回 0；进度文件 `total_swaps_analyzed=0`、`q0=0`、`q=0` |
| 夜间窗口连续性 | "无间断" | **FAIL：窗口间跳过积压** | w0001 完成到 70,329,339，w0002 从 70,336,853 开始（跳过 7,513 块）；w0002 完成到 70,348,051，w0003 从 70,354,906 开始（跳过 6,854 块）；每个窗口内只完成 59.0% / 62.9% / 62.9% |
| 夜间进程健壮性 | — | **FAIL** | w0003 在 0.0 s 以退出码 2 失败，仍计入 completed；日志在 08:52:40 整段重复打印，说明有两个实例并发（没有单实例锁）；w0004 到 w0006 没有 manifest |
| 进度文件判词 | 已降级 | **FAIL（残留）** | `OVERNIGHT_PROGRESS.json` 仍写 `NO_ROOM_FOR_NEW_ENTRANT / NOT_REACHABLE`，该字符串在当前脚本里不存在 → 是旧版进程或旧文件的残留 |
| WP-A1 决策门降级 | 完成 | **PASS** | 根目录 `DECISION_GATE.json`：`implementation_status=SUPERSEDED_INSUFFICIENT_EVIDENCE`，450 美元/10%/30% 标为 `hypothetical_parameters_not_observed` |
| WP-A3 WP2 的 4538 回填 | "移除" | **FAIL** | `tools/wp2_catalog_builder.py:403,405`（`>= 4538` 阈值、`passed` 判定）和 `:564,578`（`.get('active_pools_in_sample', 4538)` 并打印"验收基线通过"）仍在 |
| WP-A3 WP5 的 28.50 | 移除 | PASS（代码）/ 测试无效 | 外推已标为 `EXTRAPOLATION_SUSPENDED`；但对应测试是死断言（见 WP-D） |
| WP-B1 reserve 失败即停 | 0 发包 | **PASS（部分）** | `capture.rs:1727-1735` 在 Err 时 break；但 `store` 为 None（`cfg.database` 为空）或配额缺失时走 `else { None }` **不预留直接发**（`:1724-1738`）；`finish` 的错误仍被 `let _ =` 吞掉（`:923`、`:1522`、`:1780`） |
| WP-B2 吞吐 | — | **FAIL** | `max_logs_blocks=50`、`max_response_bytes=1 MiB`、4 s 节流、每轮额外查链头 → 实测每窗口只追上约 60% |
| WP-B3 去绝对路径 | 完成 | **FAIL** | `tools/wp5_generate_incumbent_report.py:15`、`tools/test_wp5_classifier_regression.py:16` 仍指向 `/home/u00/.../MEV_BOT_AUDIT8_2f83a4c/evidence` |
| WP-C Q0 公式 | 修复 | **PASS** | 有真实强断言测试 `audit9_regressions.rs::test_sqrt_vs_price_dislocation`（1.9999 bps） |
| WP-C 双向 × 七档，18 个字段 | 完成 | **PASS** | 37,702 行，两个方向各 18,851 行，字段集合一致 |
| WP-C2 真实初始状态 | "拒绝伪造全量状态" | **部分** | `models.rs:256-267` `update_state_active_tick` 取最近一条 Swap 的 sqrt/liquidity/tick，只把当前一格记为已加载；不是 slot0 + ticks 快照。越格就诚实拒绝（3,274 行 `STATE_RANGE_INCOMPLETE`）。**在格内算精确近似，可以接受，但不能称为完整状态** |
| WP-C3 Mint/Burn 与交易边界 | — | **FAIL / 缺失** | 没有应用 Mint/Burn；是否按块末发布状态没有测试证明 |
| WP-C5 与 QuoterV2 或 fork 做差分 | — | **缺失** | 没有任何差分证据 |
| WP-D "clippy 0 警告、191/191 通过" | 通过 | **不可复现** | 同 SHA 的 CI 失败在 Clippy（`--all-targets` 会编译 tests）；agent 本地可能没加 `--all-targets` |
| WP-D 回归测试 | 5/5、4/4 | **弱** | 74cc027 第 7 节验收表 10 项中只有 2 项有强断言测试。`test_01` 读取不存在的 key `extrapolation_and_decision_gate`，永远通过；`test_02` 是字符串匹配，漏掉了仍在的 4538；`test_uninitialized_pool_no_quote` 在出错分支直接放行，而且用手写布尔值自证；两个 Python 回归文件**从未进入 CI** |

### 2.2 第一条真实闭环的结果（主审逐行重算）

| 项 | 数值 |
|---|---|
| 范围 | WETH/USDG：Uniswap V3 0.01% 池 `0x52e65b17…` 与 0.05% 池 `0x69bfaf19…`；`replay-canonical-01`；有 swap 的块 2,693 个 |
| 报价行 | 37,702 行：SUCCESS 34,274 / STATE_RANGE_INCOMPLETE 3,274 / UNINITIALIZED 154 |
| 毛利符号（SUCCESS） | 负 34,267 / 正 7 / 零 0 |
| 正值 | 全部来自块 69,917,378、方向 P1→P2；7 档依次为 +0.004349 / +0.008667 / +0.017212 / +0.033931 / +0.050157 / +0.081130 / +0.149938 USDG（对应 25 到 1000 USDG），均未扣 gas |
| 中位毛利 | 25 USDG 档 -0.015065；1000 USDG 档 -0.649794 USDG（约等于两池费率之和 6 bps） |
| Q0 中间价错位 | n=2,682，中位 2.61 bps，p90 4.22 bps，最大 7.75 bps（费率门槛 6 bps） |

**判读**：主流池之间的错位绝大多数小于两池费率之和，偶尔超过也很快被抹平。1 个块、毛利 0.15 USDG 的机会，不够覆盖首轮在位者样本中每笔 0.05–0.22 美元的 gas。这条路线在这个范围内应记为 `NO_EDGE_IN_OBSERVED_SCOPE`，并**转向长尾池和非原子路线**，不再在这对池上加大投入。

---

## 3. 采集期现在就能补齐的事（服务于最初的链上套利愿景）

### 3.1 用 topic 过滤的大窗口，免费覆盖全链 swap 与流动性事件
- **实测**：官方 RPC 对"只按 swap topic 过滤、不限地址、每窗口 500 块"的 `eth_getLogs`，24 次请求 0 错误；每窗口约 2,000–2,500 条日志。
- **对比**：项目当前是"地址过滤 + 每次 50 块 + 1 MiB 响应上限 + 每轮查链头"，只能追上约 60%。
- **做法**：把 topic 集合扩展为全部 swap 类事件（Uniswap V3、Pancake V3、V2、Solidly、V4 PoolManager、`Swap(bytes32,…,uint16)` 型（疑似 PancakeSwap Infinity）、Pons 的 `CurveBuy/CurveSell`），加上流动性事件（Mint/Burn、V4 `ModifyLiquidity`）和建池事件（PoolCreated、Initialize）。每次 200–300 块，单响应上限放到 8–16 MiB。**同样每 4 秒一次请求，理论吞吐约为链速的 5 倍**，可以追平并补完积压。
- 链头改为低频查询（例如每 30 秒一次），或从日志中出现的最大块号推断。游标跨窗口持久化，**禁止跳过积压**。

### 3.2 Feed 常驻录制
- Feed 平均约 287 KB/s，约 24.8 GB/天（八审实测）。只保存每块的序号、首达时间、交易哈希，以及 DEX 相关交易的 `to` 和选择器摘要，原文按小时 zstd 滚动保存（例如只保留 48 小时）。
- 作用：为每一笔交易提供**首达时间**，这是"机会何时出现、何时被抹平"的时间轴，第 5 节的节点价值预判依赖它。

### 3.3 全池 Q0 错位地图 + 存活时间（最该尽快做的"侦测"产物）
- Swap 事件自带交易后的 `sqrtPriceX96`、`liquidity` 和 `tick`，**不需要 tick 数据**就能得到每个池的块末中间价。
- 对每个同资产对（按 TokenId，不按 symbol）在每个块末计算池间错位减去费率门槛（V4 用事件中的实际 `fee`）；对"门槛以上的错位"追踪它**持续了多少个块、被哪笔交易抹平、抹平者是谁**。
- 按池类别汇总存活时间分布，并按利润加权：主流池 / 长尾池 / V4 带 hook / Ramses / Pancake / Pons 毕业池 / 新池。**这张分布表直接回答"慢速执行者还有没有生存空间"。**

### 3.4 精确报价只用在值得的地方
- 以 3.3 的结果为准，只对"门槛以上且存活 ≥ 2 块"的池对做 Q 级精确报价。
- 实测官方 RPC 可读回多深的"近期状态"：历史状态不可用，但最近若干块应当可读，需要实测深度 N。在 N 以内取固定 blockHash 的 slot0 与 ticks 快照，再应用 Mint/Burn 与 Swap，并与 QuoterV2（地址取 Uniswap 官方 RH 部署文档）做差分。

### 3.5 在位者账本（严格版）与竞争对手画像
- 解码 `RouteRaceWon`、`RouteTrialResult(bool)`、`SolverCallExecuted` 等事件，统计每个竞争合约的尝试次数、成功率和单次 gas。
- 对每笔已认证的闭环套利，计算"触发交易所在块 → 套利所在块"的块差分布。这是竞争对手反应速度的**块级下界**，不要换算成毫秒。

### 3.6 费用与失败成本的先验
- 从回执统计套利类交易的实际 gas（含 L1 部分），以及竞争机器人的失败率，作为 EV 公式里失败成本的先验，标注为 MEASURED。

---

## 4. 无高速 RPC 时仍可侦测的获利方式（含 MEV、夹子、LP 及其它）

判定口径：
- **速度需求**：
  - 块内 = 必须和在位者抢同一块；
  - 1–5 块 = 0.1–0.5 s；
  - 秒到分钟级；
  - 小时级。
- **现在可侦测**：只用免费 RPC、Feed 和公开数据源，能否测出机会规模。

| # | 类别 | 机制 | RH 上的证据 | 速度需求 | 现在可侦测 | 建议 |
|---|---|---|---|---|---|---|
| 1 | **长尾池原子套利** | 非主流池、V4 hook 池、Ramses、Pancake、新池之间的同资产闭环 | 活跃池 ≥4,538（八审抽样）；主流池已经被压平（2.2 节） | 1–5 块（若存活够长） | **能**（3.3 节） | **最高优先：侦测** |
| 2 | **Stock Token 24/7 对 24/5** | 链上 DEX 周末和盘后 24/7 交易；Chainlink 预言机按 24/5 更新；参考价来自美股开盘价或 Hyperliquid HIP-3 / Perpetra 的股票永续 | 官方文档：二级市场 24/7；Chainlink 24/5；公司行动期间 `oraclePaused` | 分钟到小时（对冲收敛交易，非原子） | **能**（DEX 价、预言机状态、永续价格都免费可读） | **高：侦测** |
| 3 | **uiMultiplier / 公司行动** | 分红再投资或拆股改变 `uiMultiplier`，按原始单位计价的 DEX 池需要重新定价 | `TransferWithScaledUI` 事件：普查中 395 条、29 个发射器；每个 Stock Token 有 `uiMultiplier()` | 事件驱动；时点可提前得知 | **能**（记录倍率变化与池价跳变） | 中高：侦测。机制待核实（INFERRED） |
| 4 | **永续资金费 / 基差** | Perpetra（RH 原生、基于 Lighter）与 Hyperliquid HIP-3 同标的永续的资金费差、基差 | DefiLlama "Lighter Robinhood Perps"；HIP-3 股票永续为二手来源 | 小时级 | **能** | 中高：复用现有 Hyperliquid 能力；不属于原子 MEV，单列研究线 |
| 5 | **被动 / 主动 LP** | 集中流动性 LP 的手续费收入减 LVR；FablesRWA 按交易时段动态调费 | Fables 官方；Uniswap hooklist PR | 小时级调仓 | **能**（swap 日志即可算手续费与价格路径） | 中高：复用现有 LP 机器人经验 |
| 6 | **借贷清算** | Morpho 市场健康因子跌破阈值后清算 | Morpho 已部署（RH Earn 底层）；**普查 180 块中 0 条 Liquidate 事件** | 块级竞争（与预言机更新同时发生） | **能**：先用 topic 过滤扫 7 天，看清算频率 | 中：先测频率，频率低就放弃 |
| 7 | **预言机滞后套利** | 周末预言机不更新时，使用预言机价格的协议（借贷、永续）与 DEX 价格背离 | 由 2、6 推出 | 分钟级 | 能（与 2、6 合并） | 中：研究风险与可行动性 |
| 8 | **跨链价差** | USDG、WETH、Stock Token 在 RH 与 Arbitrum/Base/以太坊之间的价差；靠库存加桥接再平衡 | LayerZero/Stargate 为官方伙伴；Across、Relay 等 | 秒到分钟 | 能（两端报价 + 桥费） | 中：库存型，另立研究线 |
| 9 | **Ordo 等 backrun 拍卖** | 通过私有订单流拍卖拿 backrun 机会，不拼物理速度 | Ordo 官网（手续费 0.00055 ETH + 0.35%） | 取决于拍卖机制 | 需读其 API 文档 | 中：只读调研接入条件与费用 |
| 10 | **大额用户流回跑** | Robinhood App 用户通过 4337 bundle 下的大额 swap，交易后池价偏移 | EntryPoint 大量 `UserOperationEvent` | **块内** | 能（统计规模与频率，作为节点价值的输入） | 低（执行）/ 中（侦测，用作第 5 节输入） |
| 11 | **Pons 发射台毕业 / 新池狙击** | bonding curve 毕业迁移到 V4 的瞬间定价 | CurveBuy/CurveSell 活跃；二手报道称狙击普遍亏损 | 块内竞速 | 能 | **不建议执行**；毕业后池并入 #1 侦测 |
| 12 | **夹子（sandwich）** | 需要在受害交易排序前看到它 | FCFS、无公开 mempool；Feed 只推已排序交易 | 不可能 | 只能侦测"是否有人在夹" | **不做**（技术不可行，且涉合规）；只做"夹子形态检测"：一旦发现，说明有人拥有排序前信息，需要作为风险情报 |
| 13 | **JIT 流动性** | 看到大单后抢先加流动性 | 同 12：看不到待排序交易 | 不可能 | 否 | 不做 |
| 14 | **稳定币 / 包装资产三角** | USDG/USDC/WETH/ETH 之间的闭环 | 包含在 #1 中 | 1–5 块 | 能 | 并入 #1 |

**建议优先级**：
- 侦测层：#1、#2、#3、#5、#6（频率普查）现在就做；
- #4、#8 另立非原子研究线；
- #9 只做只读调研；
- #11、#12、#13 不执行。

---

## 5. 自建成都节点的"事前价值预判"（探针系统的核心产出）

### 5.1 已测事实

| 项 | 实测 |
|---|---|
| 排序器位置 | `sequencer.mainnet.chain.robinhood.com` 解析到 3.142.9.34 / 3.141.111.43，均属 **AWS us-east-2 EC2**（按 AWS 官方 ip-ranges.json 核对） |
| 成都到排序器 | d3-13：TCP 往返 201–206 ms（单程约 100 ms，约 1 个块）；TLS 完成 0.73–0.76 s（首连，长连接可避免） |
| 美国 VPS（vps104）到排序器 | TCP 往返 227–235 ms（该 VPS 离俄亥俄也不近，不能代表同区机房） |
| Feed / RPC | 经 Cloudflare。成都经本地代理（U26D 的 DNS 解析为 198.18.x 伪 IP，d3-13 的 TCP 连接只有 2 ms，都说明经过代理），**真实往返未知**，需要在绕过代理的路径上实测 |
| RPC 相对 Feed 的滞后 | 7–20 块，中位 12 块（八审，n=53） |
| 官方节点要求 | 8+ 核、64–128 GB 内存、TB 级 NVMe、L1 RPC + beacon；U26D 不满足 |

### 5.2 三档基础设施与反事实可捕获判定
对第 3.3 节追踪到的每个错位 episode e：
- `b_open`：造成错位的交易所在块，Feed 首达时间记为 `t_open`；
- `b_close`：抹平它的交易所在块，并记录抹平者（在位者或普通交易）；
- 存活 `S_e = b_close − b_open`（块数；有 Feed 时也可以用首达时间差表示）。

| 档位 | 检测滞后 D | 提交单程 L | 可捕获条件（块级近似） |
|---|---|---|---|
| P0：成都 + 公共 RPC（现状） | 约 RPC 滞后（中位 12 块）加轮询间隔 | 约 1 块 | `S_e > D + 计算 + L`，以块计 |
| P1：成都自建节点 + Feed | Feed 首达成都的时间 + 本地执行滞后（建成前按 ASSUMED 情景 1–2 块，建成后实测） | 约 1 块（约 100 ms） | 同上 |
| P2：us-east-2 同区节点或轻执行器 | 约 0–1 块 | < 0.1 块 | 同上 |

输出 `NODE_VALUE_PREASSESSMENT.json`：
- 每档的可捕获 episode 数和净利和（毛利减 gas 减失败成本先验），按日、按池类别给出；
- 利润加权的存活分布；
- 增量价值：`P1 − P0` 与 `P2 − P1`；
- 同时列出每档的成本情景（全部标 ASSUMED，由用户填写真实报价）。

**不需要先建节点就能得到这个判断。** 如果 `S_e ≥ 3 块` 的那部分利润总和，连成都节点的运维成本都覆盖不了，结论就是"成都节点只有研究价值"。如果 P2 远高于 P1，结论就是"执行必须放在 us-east-2，成都只做数据和研究"。

### 5.3 成都节点即使不做执行，仍有的价值（要单独计价，不能混进套利收益）
- 完整历史状态与任意块的 `eth_call` 模拟：解锁 E 级验证和精确回放；
- 无限量日志与 trace：免费 RPC 的全部额度约束都消失；
- 对 #2、#3、#5、#6 这类慢路线，提供可靠的数据底座。

这些是研究效率上的收益，**不能计入套利利润**。

---

## 6. 风险与纪律提醒
- **教训**：八审文档里的"对照参考数"（4538 活跃池、288,853 建池数、62% 等），被开发 agent 硬编码成了默认值、阈值和"验收通过"的文案。**本文和任务书里的所有数字都只能用于人工核对，严禁写进代码默认值、阈值或报告模板。**
- 结论为负是合法结果。2.2 节的负结论是这一阶段最有价值的产出之一。
- 任何执行（签名、广播、合约部署）、付费 RPC、购买节点，都需要用户另行授权。第 4 节的所有路线本轮只做侦测。
- 公共 RPC 的额度按出口 IP 共享：U26D 上所有采集进程合计不超过 0.25 次/秒，需要一个中心预算。

## 附：本次新增证据
- `evidence/census60.json`：60 窗口 × 3 块全量日志普查（7,841 条日志、289 种事件）。
- `evidence/latency_sequencer.txt`：三台主机到 sequencer/feed/rpc 的 TCP/TLS 时延，以及 AWS 区域核对结果。
- `evidence/canonical_quotes_recompute.txt`：37,702 行报价的主审重算。
- `evidence/ci_failure_35839567682.txt`：CI 失败摘要。
