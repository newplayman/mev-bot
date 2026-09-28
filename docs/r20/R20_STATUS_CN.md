# R20 轮次状态与交接文档（R20 STATUS & HANDOFF）

日期：2026-09-28｜基线：`main@c698a75`（PR #75 合并后）｜分支：`r20/status-update`  
编写准则：平实语言、结论先行、事实为本、严格防造假（无信源或不可核实者一律标注为“未证实”）。

---

## 1. 一句话结论

R20 轮次已完成 RH 链 S1 采样上线前的 10 项核心代码与文档交付（PR #66~#75 合入，最新基线 `main@c698a75`，CI 全绿），扫清了离线门槛判定、快照巡检、主力 V2 工厂费率确权、无 solc 测试、BSC 分析器流式分块内存控制（PR #73）以及 RH Radar 离线汇总与 Shadow V4 Hook 风险隔离（PR #75）等全部工程阻碍；RH Radar 真实数据去重排查揭示原始 1,068 笔 / 11,185.26 USDG 报价估算中，去重独立机会为 836 笔 / 8,060.37 USDG（中位数 1.37 USDG），其中约 69%（5,525.32 USDG）被保守标记为 `HOOK_RISK`（挂载自定义 Hook 的 V4 池，因交易真实性尚未核验而审慎排除；9/28 字节码探测显示“Hook 阻断外部套利”假说不成立，倾向证伪，详见 §8.2），剔除风险标记后 Headline 净正机会为 580 笔 / 2,535.05 USDG（中位数 1.02 USDG）；RH 链按主脑裁决及 9/28 现场指令（同步目标 `main >= c698a75`，收尾启用 `--pool-registry` 并以 ex-HOOK_RISK/HOOK_UNKNOWN 群体决策门槛 2）推进 S1 采样；BSC 侧基于 4 日 70.14h 在位者重构数据产出微实盘准入门槛提案，且 U26D 每日自动压缩 cron 已于 2026-09-28 获用户批准并安装生效（每日 CST 03:17 / 19:17Z）；微实盘门槛整体当前仍处于“待测 / 未满足”状态（门槛 1–4 待 S1–S3 采样与冒烟验证，门槛 5 因缺乏第三方审计、未实现签名广播、未批准资金限额而处于未满足/MANUAL 阻塞状态）。

---

## 2. 本轮合入清单

R20 轮次在 `main` 分支共合入 10 个 PR（PR #66 至 PR #75，最新 HEAD 为 `c698a75`）。主运维跟踪 PR #62（`[WIP] R18 Ops Session Orchestration`）保持 **OPEN** 状态，绝不合并。

| PR 编号 | 合入 Commit | 一句话内容 | 对样本有效性的影响 | 对 RPC 的影响 | 对数据安全的影响 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **PR #66** | `167ba55` | 统一运维交接手册（`docs/HANDOVER_CN.md`）及决策门/状态文档更新 | 无直接计算影响；统一了有效样本口径的文档说明。 | 0 RPC（纯文档）。 | 强调“从未签名/从未广播”铁律与主机权限边界，保障操作安全。 |
| **PR #67** | `d827447` | 离线多会话微实盘门槛检查器（`tools/shadow/gate_check.py`），修复 `daily_report.py::is_valid_sample` 漏检 `fee_status` 缺陷 | **主动收紧判据**：有效样本现强制校验 `fee_status == VERIFIED` 且 `tax_status == KNOWN`，历史无此字段或未经验证的订单不计入有效样本，避免误判；剔除降级与 warmup 样本。 | 0 RPC（纯离线本地计算）。 | 纯只读数据分析，无写操作与侵入风险。 |
| **PR #68** | `ad08f6f` | ArbPlan calldata 只读验证工具（`tools/live/verify_arbplan_calldata.py`），通过 state override 注入字节码验证 shadow 规划的套利执行调用 | 提供独立的 calldata 解码与回执分类（`OK_PROFIT` / `REVERT_*` / `RPC_ERROR`），确保套利计划可独立核验，避免将编码 bug 与机会关闭混淆。 | 受硬上限保护（默认 20，硬顶 50），仅发只读 `eth_call`；支持 `--dry-run` 零 RPC。 | 仅在内存或测试 RPC 模拟执行，无私钥、无签名、无真实链上广播。 |
| **PR #69** | `45c0ddd` | 无 solc 测试基线诚实跳过机制（`@requires_solc` 标记跳过 63 个用例而非报错），修复 pathlib stat 猴子补丁泄漏引发的 pytest crash | 确保本地无 solc 机器运行测试时不产生误报，保障业务逻辑评估基线客观真实。 | 0 RPC（纯本地测试）。 | 纯测试套件调整，不改动任何生产业务逻辑。 |
| **PR #70** | `ea3129b` | Shadow runner 每 300 秒追加周期性状态快照（`stats_snapshots.jsonl`），新增只读差分巡检工具 `snapshot_delta.py` | 解决此前仅在进程退出时写 summary 的痛点，使每小时巡检能精确获取 `MISSING_ETH_PRICE` 增量与价格源异常，保障样本有效性监控。 | 纯内存序列化追加写入，0 额外 RPC 调用。 | 崩溃安全设计（单次追加 flush，异常只计计数不阻断主 pipeline），优雅停机前写最终快照。 |
| **PR #71** | `b0f8ae0` | RH 链 V2 工厂费率链上核验工具（`tools/v2_fee_verify.py`），核验并确权主力工厂 `0x8bceaa40...`（557 个池）`verified = true` | **重大关键突破**：此前 5 个 V2 工厂均为 unverified，导致 PR #67 将所有涉及 V2 的套利单一律判为无效；合入后主力工厂（覆盖绝大部分 V2 交易量）确认为 30bps，解锁该工厂订单计入有效样本。其余 4 个工厂仍保持 `verified = false`。 | 消耗 58/60 请求预算（硬顶 60），只发只读查询（`eth_blockNumber`, `eth_getTransactionByHash`, `eth_call`）。 | 零交易签名，零链上状态修改。 |
| **PR #72** | `b9efa2e` | BSC 有效样本定义与微实盘门槛提案文档（`docs/r20/BSC_GATE_PROPOSAL_CN.md`） | 确立 BSC 链有效样本 5 项条件与微实盘准入 5 项门槛，规范化未来 BSC 统计口径。 | 0 RPC（纯文档）。 | 明确第一阶段（零成本）与第二阶段（需用户批准）边界，严守未授权底线。 |
| **PR #73** | `8cbc65f` | BSC 分析器（`bsc_forward_analyze.py` / `bsc_realized_arb.py`）流式分块处理（`--chunk-size`）、`--max-rss-mb` 内存守卫及评审修复 | 跨分块保留池状态、跨块价差周期与未完结交易，验证与非分块执行数值完全一致（`diff=0`）；修复 `summary_statement` 将 `sample_status` 与 `coverage_status` 混写的 bug；显式记录 `--pool-meta` 路径与池数。 | 0 RPC（纯离线本地流式计算）。 | 内存超限时干净中止并标记 `partial_results=True` 与 `DEGENERATE`，防止残缺样本混入分析结论。 |
| **PR #74** | `114ce71` | 新增 R20 轮次状态与交接文档（`docs/r20/R20_STATUS_CN.md`）并在 `docs/HANDOVER_CN.md` 增加指向入口 | 固化 R20 阶段性基线、有效样本口径与交接步骤说明。 | 0 RPC（纯文档）。 | 纯文档交付，遵循防造假门禁要求。 |
| **PR #75** | `c698a75` | 新增 RH Radar 离线去重汇总工具（`tools/rh_radar_rollup.py`），并在 `daily_report.py` 与 `gate_check.py` 中实现 `--pool-registry` V4 Hook 风险隔离 | **重大口径纠偏**：识别并隔离挂载自定义 Hook（`hooks != 0x0`）的 V4 池与持续钝化报价；传入 `--pool-registry` 时，门槛 2（Gate 2）PASS 严格在剔除 `HOOK_RISK` / `HOOK_UNKNOWN` 的保守群体（ex-hook）上判定，同时保留全量订单统计对照。 | 0 RPC（纯离线本地汇总与门槛检查）。 | 显式报告损坏或缺失文件（严禁静默忽略），未传 `--pool-registry` 时保持 100% 字节级兼容。 |

---

## 3. RH 链现状与 9/28–9/30 S1–S3 安排

### 3.1 现状与代码基线
- **仓库 HEAD**：`main@c698a75`（PR #75 合入后）。
- **Ohio VPS 同步目标**：按 9/28 现场会话指令，Ohio VPS 同步目标为 `main >= c698a75`（须包含 PR #64~#75，特别是 PR #75 的 `--pool-registry` Hook 风险隔离支持），在部署时通过 Mac mini 用 `git bundle` 中转同步并校验。
- **结构性缺口修复**：
  - **V2 工厂费率确权（PR #71）**：裁决 #5 原先指出的“5 个 V2 工厂均为 `verified = false` 导致 V2 订单全无效”之缺口已攻克——主力工厂 `0x8bceaa40b9acdfaedf85adf4ff01f5ad6517937f`（557 个池）已通过链上 router `getAmountsOut()` 严格匹配 30bps 验证，置为 `verified = true`；其余 4 个工厂（共 26 个池）因候选路由 revert 维持 `verified = false`。
  - **V4 自定义 Hook 风险隔离（PR #75）**：针对 RH Radar 实测暴露的自定义 Hook 池持续未平价差（约占去重利润 69%），`daily_report.py` 与 `gate_check.py` 已支持 `--pool-registry` 隔离 `HOOK_RISK` 与 `HOOK_UNKNOWN` 订单——这是**真实性未核验前的保守排除**，防止其虚增门槛 2 的 WIN 净利，并不代表已证实为 Hook 门控伪机会（9/28 字节码探测倾向证伪该假说，详见 §8.2）。

### 3.2 裁决 #3 / #4 / #5 核心要点与 9/28 现场会话指令
1. **代码同步与部署（裁决 #3 / #5 + 9/28 现场指令）**：
   - 9/28 12:50Z 起，用 git bundle 同步最新 main（要求 `main >= c698a75`）至 Ohio VPS；
   - 部署后在报告中明确写明 Ohio 的 HEAD commit，并确认 `git log` 中包含 PR #64~#75。
2. **冒烟判定与启动（裁决 #3 / #4）**：
   - 13:00–13:20Z 启动冒烟：
     - 第一段（13:00–13:10Z）运行 `tools/shadow/feed_offset_smoke.py`，要求 seq_feed ↔ logs 对齐率 ≥ 99%；
     - 第二段（13:10–13:20Z）正式参数短跑，检查 `run_summary.json`；
   - **`eth_price_never_set` 铁律**：冒烟产物若出现 `eth_price_never_set`，直接判冒烟失败（进入 FALLBACK 档）；
   - **自动化判定已就绪**：执行端已部署 `~/rh/r18_ops/r18_verdict.py`，冒烟结束自动输出 `smoke_verdict.json`，核算 403 占比、p99 延迟、RU/h 消耗及 `MISSING_ETH_PRICE` 占比，自动判定三档（FULL: 24000s / SHORT: 7200s / FALLBACK: 3600s）；
   - 13:23Z 执行端判定并拉起正式采样会话，传参 `runtime_s` 自动停机。
3. **盘中每小时巡检（裁决 #4 / #5）**：
   - 每小时运行：
     ```bash
     python3 -m tools.shadow.snapshot_delta --run-dir <runner_out_dir> --window-seconds 3600 --anomaly-threshold 50
     ```
   - 退出码为 2 表示快照缺失，立即告警；
   - 输出中若 `price_source_anomaly=true`，在巡检报告中标注“价格源异常”；
   - 输出中若 `counter_reset_detected=true`，在报告中注明。
4. **收尾与日报验收（裁决 #5 + 9/28 现场指令）**：
   - 20:15Z 收尾时，运行 `daily_report.py` 与 `gate_check.py` **必须传入 `--pool-registry` 参数**（使用与 runner 完全相同的池注册表文件，并校验记录 `sha256` 哈希值）：
     ```bash
     sha256sum <runner_pool_registry.json>
     python3 tools/shadow/daily_report.py --input-dir <当天会话目录> --pool-registry <runner_pool_registry.json>
     python3 tools/shadow/gate_check.py --session-dir <当天会话目录> --pool-registry <runner_pool_registry.json>
     ```
   - **门槛 2（Gate 2）双口径汇报与决策**：报告中必须同时汇报全量订单（all orders）与剔除 `HOOK_RISK` / `HOOK_UNKNOWN` 后的群体（ex-HOOK_RISK/HOOK_UNKNOWN）的门槛 2 指标，且**最终准入决策严格基于 ex-hook 群体（ex-HOOK_RISK/HOOK_UNKNOWN）执行**；
   - 若主机有 solc，编译 `ArbExecutorV1.sol` 生成 runtime bytecode，运行 `python3 tools/live/verify_arbplan_calldata.py --session-dir <dir> --runtime-bytecode <hex> --max-calls 20 --dry-run`（dry-run 零 RPC），放入报告；若无 solc 则注明“跳过：无 solc”。
5. **9/29 与 9/30（S2、S3）**：
   - 同样节奏，每天 12:50Z 部署检查，13:00 冒烟，13:25–20:05 正式采样，收尾使用 `--pool-registry` 出具双口径门槛比对分析。

---

## 4. BSC 现状与提案要点

### 4.1 在位者重构数据基线（4 日 70.14h）
基于 U26D 最新产出的 4 日无 RPC（Zero-RPC）链上重构报告（`BSC_REALIZED_ARB_v2meta_day_*.json`，工件存档位于 `/Users/bendu/work/mev-bot-artifacts/bsc_analysis/2026-09-27/`，U26D: `/home/u00/r20_artifacts/bsc_analysis/2026-09-27/`）：
- **覆盖跨度**：2026-09-24 至 2026-09-27，连续覆盖时长合计 **70.1425 小时**（9/24 包含 8,241 秒间隙，实际覆盖 4.14h；其余三日分别为 24.00h、24.00h、18.00h）；
- **套利笔数**：闭环套利共识别 **36,000 笔**（在位者链上已发生机会的客观下界）；
- **毛利分层**：
  - STRICT 分层：**29,310 笔**，未扣 Gas 毛利合计 **4,120.69 USD**；
  - LOOSE 分层：**5,770 笔**，未扣 Gas 毛利合计 **422.89 USD**；
- **数字定性（What numbers ARE / ARE NOT）**：
  - **是**在位者已打包闭环交易的客观记录，是未扣除链上 Gas 的毛头寸差额（Gross Before Gas），属于全网真实机会的局部下界（4 天因 `POOL_METADATA_MISSING` 造成 3,659,357 笔路径中断，占 incomplete 的 70.31%）；
  - **绝不是**我方可执行利润，**绝不是**扣除 Gas 与转账税后的净利润（按单笔 0.05~0.22 USD Gas 成本测算，大量微额毛利将被 Gas 抹平转亏）；
- **历史对照与退化警告**：
  - 沿用 3,158 池旧元数据的旧版报告严重低估 6–8x+，已作废仅作对照；
  - `BSC_FORWARD_ANALYSIS_day_20260924.json` 与 `reports/BSC_REALIZED_ARB_V2.json` 均处于 `DEGENERATE` 退化状态，严禁混入决策。

### 4.2 BSC 关键缺口（Gaps）
1. **无在线 Shadow 模拟系统**：仅有事后重构，缺乏实时 WebSocket 报价与后续区块收敛判定管道；
2. **无真实 Gas 与净利核算**：仅有 Swap 日志，无 Receipt 与 Transfer 日志，毛利虚高；
3. **同块抢跑捕获能力为 0**：在位者 50.14% 净利来自 Class I/II 同块套利，而我方现行 PublicNode 公开节点订阅无法感知块前 Pending Tx；
4. **网络出口与机房未决**：U26D 实测出口 IP 落地日本大阪 KDDI（AS2516），为代理/隧道生效路径，公网反应延迟高达 1,811.86ms；私有中继（48Club）连通性未证实。

### 4.3 提案核心要点（`docs/r20/BSC_GATE_PROPOSAL_CN.md`）
- **BSC 有效样本 5 条件**：模拟报价成功、滞后 `lag_blocks_at_quote <= 2`、费税状态确权（`fee_status == VERIFIED` 且 `tax_status == KNOWN`）、明确收敛裁决（WIN/LOSE/TIE 或合法 STILL_OPEN）、已扣除链上真实 Gas 成本；
- **微实盘准入 5 门槛**：连续 3 会话中至少 2 会话（有效样本占比 ≥70% 且独立有效事件 ≥50）、基准延迟下 WIN 率 > 0 且净利 > 3x Gas 安全垫、20~200ms 延迟阶梯方向不翻转、时钟区块对齐率 ≥99%、风控与执行授权闭环；
- **海外机房（Tokyo/SG Colocation）决策规则**：若策略包含 Class I/II 同块竞争，机房共置与私有中继为必须前置；若策略仅捕获 Class III 跨块存活（存活中位 11 秒，占在位者净利 46.08%），可先在本地验证 Shadow 收益是否达标，达标则机房共置非强制；
- **分阶段路线**：明确划分第一阶段（零成本就绪项）与第二阶段（需用户批准项）。

### 4.4 运维与分析事实（来源：主脑记录，2026-09-27 与 2026-09-28）
- **U26D BSC 数据无损 gzip 压缩**：已手动执行一次，处理 `data/raw` 下 **18,436 个文件**，原始体积 **5,973,283,822 字节**（约 5.97GB）压缩至 **833,491,899 字节**（约 0.83GB），压缩比约 7.16:1，**0 FAIL**；U26D 可用磁盘空间从 **56G 恢复至 60G**。执行脚本位于 `/home/u00/r20_ops/compress_bsc_raw.sh`；
- **自动定时任务状态（2026-09-28 更新）**：每日自动 cron **已于 2026-09-28 获用户批准并正式安装**：
  ```cron
  17 3 * * * /home/u00/r20_ops/compress_bsc_raw.sh >> /home/u00/r20_ops/logs/cron.log 2>&1
  ```
  执行时间为 U26D 本地时间每日 03:17 CST（即 UTC 时间 **19:17Z**），此前“cron 待批准/尚未安装”状态已解除；
- **分析器重跑与流式优化**：BSC 分析器已在 4 个日期（覆盖 70.1425h）完成重跑，分析产出归档于 `/Users/bendu/work/mev-bot-artifacts/bsc_analysis/2026-09-27/`；PR #73 进一步实现了流式分块（`--chunk-size`）与 `--max-rss-mb` 内存上限守卫；
- **执行器环境**：执行端使用 `agy-cpa` 通过 wrapper 脚本 `~/.local/bin/agy-task` 调度任务（运行在工作区 `~/work/wt-*`）；`gemini-worker` MCP 工具无法直接访问本机 Mac 的代码仓库路径。

---

## 5. 微实盘门槛（dispatch §6）逐条当前状态

对照 `docs/r18/DISPATCH_R18_CN.md` §6 所规定的 10/1 微实盘建议门槛，逐条梳理当前达标状态与依据：

| 门槛条目 | 门槛具体要求 | 当前状态 | 判定依据与说明 |
| :--- | :--- | :--- | :--- |
| **门槛 1** | S1–S3 中至少 2 个完整会话，有效样本占比 ≥ 70%，每个会话有效样本 ≥ 30 个事件。 | **待测** | S1 采样将于 9/28 13:25Z 启动，S2/S3 分别于 9/29、9/30 启动。目前尚无生产采样数据。PR #67（`gate_check.py`）已就绪，PR #71 已核验主力 V2 工厂使得有效样本不再被结构性判为无效。 |
| **门槛 2** | 在 **30ms** 提交延迟假设下，按事件统计的 WIN 率 > 0，并且 WIN 事件的预测净利合计 > 同期 gas 成本 × 3。 | **待测** | 依赖 S1–S3 生产 shadow 记录与 `tools/shadow/sensitivity.py` / `gate_check.py` 的计算输出；PR #75 已合入 `--pool-registry` 支持，收尾评估时将基于与 runner 相同且经 sha256 校验的注册表同时计算全量与排除 `HOOK_RISK` / `HOOK_UNKNOWN` 的对照指标，最终门槛 2 决策严格以排除 Hook 风险后的保守群体（ex-hook）为准；目前数据尚未生成。 |
| **门槛 3** | 从 12ms 到 60ms，结论方向不翻转。 | **待测** | 依赖 S1–S3 多延迟重判计算；目前数据尚未生成。 |
| **门槛 4** | C6 的 offset 校准通过（对齐率 ≥ 99%）。 | **待测** | `tools/shadow/feed_offset_smoke.py` 已就绪，定于 9/28 13:00–13:10Z 在 Ohio 会话前第一段冒烟中执行实测。 |
| **门槛 5** | 1. Governor 的 M3 修复完成；<br>2. ArbExecutorV1 有第三方审计，或用户书面接受风险；<br>3. ArbPlan builder 已实现并在 shadow 中跑通。 | **FAIL / 未满足（MANUAL 阻塞）** | 逐项拆解如下：<br>1. **Governor M3 修复**：**PASS**（PR #64 已合入，生命周期三段式及持久化已跑通）；<br>2. **ArbPlan builder**：**PASS**（PR #63 已合入，PR #68 进一步提供了针对执行合约的只读验证工具）；<br>3. **ArbExecutorV1 第三方审计**：**FAIL / 缺失**（`contracts/ArbExecutorV1_NOTES.md` 仅为内部多轮审查，无第三方审计报告，用户亦未书面接受风险）；<br>4. **Signer / Submitter**：**FAIL / 未实现**（仍为抽象接口，无真实签名实现）；<br>5. **限额批准与授权**：**FAIL / 未授权**（`DECISION_GATE.json` 仍为 `INSUFFICIENT_EVIDENCE`，未获真实资金签名与广播授权）。 |

**综合判定**：微实盘 5 项门槛目前**不满足准入条件**。前 4 项待 S1–S3 采样与冒烟检验，第 5 项存在硬性安全与授权缺口，在用户书面确认接受合约风险、实现签名模块并批准限额前，绝对不建议上线实盘。

---

## 6. 待办与风险

### 6.1 待办事项分类清单

#### A. 零成本可做项（无需资金、不改动生产配置、立即推进）
1. **RH 链 S1 部署与冒烟守护**：9/28 12:50Z 制作 bundle 并推送到 Ohio（同步目标 `main >= c698a75`），运行 13:00 冒烟并检查 `smoke_verdict.json`，判定 tier 后于 13:23Z 启动正式会话；
2. **RH 盘中小时巡检与异常监控**：会话期间每小时执行 `snapshot_delta.py`，检查 `MISSING_ETH_PRICE` 增量与价格源状态；
3. **RH 盘后收尾分析与 Hook 风险隔离评估**：20:15Z 执行 `gate_check.py` 与 `daily_report.py`（必须传入 `--pool-registry`，校验 `sha256` 一致），评估门槛 1~3 并以 ex-HOOK_RISK/HOOK_UNKNOWN 保守群体决策门槛 2，执行 ArbPlan dry-run 验证，形成 S1 日报 PR；
4. **BSC 分析器流式分块内存优化**：**【已完成】**（PR #73 `8cbc65f` 已合入，流式分块 `--chunk-size` 与 `--max-rss-mb` 守卫生效，合成基准 RSS 降至 50MB 级）；
5. **RH Radar 离线汇总与 V4 Hook 风险隔离**：**【已完成】**（PR #75 `c698a75` 已合入，真实数据汇总工件已归档至 `/Users/bendu/work/mev-bot-artifacts/radar_rollup/20260928/`，Shadow 门禁支持 `--pool-registry` 隔离）；
6. **BSC 池元数据主干规范化合流**：将增量池元数据合并入 `data/bsc_pool_meta.json`，消除 70.31% 的 `POOL_METADATA_MISSING` 路径丢失；
7. **BSC 历史数据 Gas 回填测试**：在 Alchemy 150k CU 安全限额（占月度安全线 0.91%）内运行 `tools/bsc_strict_gas_backfill.py`，测算真实扣 Gas 净利；
8. **BSC 影子模式架构原型设计**：基于 `tools/shadow` 设计 BSC 实时报价与 ClosingWatch 原型。

#### B. 需用户批准项（涉及资金支出、生产环境变更或权限放开）
1. **U26D 每日自动压缩 cron 安装**：**【已于 2026-09-28 获批安装】**（crontab 已配置 `17 3 * * * /home/u00/r20_ops/compress_bsc_raw.sh >> /home/u00/r20_ops/logs/cron.log 2>&1`，U26D 本地时间 CST 即 19:17Z，转入例行运维监控）；
2. **U26D 生产检出对齐与采集服务迁移【需用户批准】**：生产检出落后 main 33 个 commit、91 个脏文件，且 BSC 前向采集仍跑旧版服务；需按照 `deploy/R18_RUNBOOK_CN.md` 逐项 diff 备份并完成服务平滑切换；
3. **海外低延迟 VPS（东京/新加坡）租赁【需用户批准】**：若 BSC 策略决定进军 Class I/II 同块套利，需批准月度云服务器开支；
4. **BSC 私有交易中继与专线 RPC 接入【需用户批准】**：接入 48Club/BlockRazor 等私有 Bundle 网络，需确认商务或质押条件；
5. **微实盘实盘授权与限额书面签署【需用户批准】**：出具 ArbExecutorV1 风险接受确认书（或委托第三方审计），实现 Signer/Submitter，确立 Governor 借款与止损限额，正式修改 `DECISION_GATE.json`。

### 6.2 风险提示与应对
- **价格源异常风险**：若启动阶段 120s 内未获取 ETH 价格（`eth_price_never_set`）或巡检中整点新增缺失价格次数 > 50，表示价格源失效，必须立即降级或中止会话；
- **RU 预算击穿风险**：虽然已切换为 v11 计价口径（1 RU/次），但工作日交易活跃可能推高请求量。若小时消耗超过 80,000 RU 触发自动降级，必须关注降级分桶（`degraded` 样本单独统计，不污染 headline 有效样本）；
- **V4 自定义 Hook 真实性未核验风险**：实测表明约 69%（68.55%）去重后利润来自挂载自定义 Hook（`hooks != 0x0`）的 V4 池，具有价差长期不敛散特征。9/28 字节码探测（详见 §8.2）显示两枚 Hook 合约均无 `SLOAD`、也未发现调用方地址白名单逻辑，“Hook 阻断外部套利”假说**倾向证伪**（约 60–65% 置信度）；持续 145 bps 价差更可能源于池子极薄（历史成交仅约 15–17 笔）导致的 gas/滑点摩擦，及/或 `BEFORE_SWAP_RETURNS_DELTA` 费用未被 radar 报价正确建模——目前尚无定论。收尾评估仍必须严格使用 `--pool-registry` 并以排除 Hook 风险后的保守群体判定 Gate 2，这是**审慎排除（真实性未核验）**，不是已证实的伪机会，防止被账面虚高利润误导；
- **U26D 磁盘日常维护**：每日压缩 cron 已于 2026-09-28 获批安装生效（每日 CST 03:17 运行），日常只需例行检查 `/home/u00/r20_ops/logs/cron.log` 与 `df -h` 确认磁盘水位保持健康（≥60G）；
- **生产分叉失控风险**：U26D 生产目录（`RH_ATOMIC_TURNOVER_SHADOW_v1.1`）绝不可随意执行暴力覆盖或未经 diff 的 `git reset`，必须严格遵循只读与备份原则。

---

## 7. 下一任接手步骤

下一任运维 / 主脑接手后，请按以下时间顺序精确执行：

```
[9/28 12:50Z] 部署检查与代码中转 -> [13:00Z] 冒烟与 C6 校准 -> [13:23Z] 判定并开跑 S1
       -> [13:25-20:05Z] 每小时巡检 -> [20:15Z] 收尾与门槛检查 -> [21:00Z] 提交 S1 日报 PR
```

### 第一步：S1 部署中转（9/28 12:50Z）
1. 在控制端 Mac mini 确认 `wt-status` 或当前工作目录处于最新 main（要求 `main >= c698a75`）：
   ```bash
   git fetch origin main
   git log -1 origin/main
   ```
2. 打包 git bundle 并经 Mac mini scp 中转至 Ohio VPS `~/rh/mevbot_r18`：
   ```bash
   git bundle create /tmp/mevbot_main.bundle origin/main
   scp -i ~/.ssh/aws-rh /tmp/mevbot_main.bundle ubuntu@<ohio-ip>:~/rh/
   ssh -i ~/.ssh/aws-rh ubuntu@<ohio-ip> "cd ~/rh/mevbot_r18 && git fetch ~/rh/mevbot_main.bundle origin/main:main && git checkout main"
   ```
3. 确认 Ohio 端 HEAD 包含 PR #64~#75 提交。

### 第二步：冒烟与判定（13:00–13:23Z）
1. 在 Ohio 端启动冒烟脚本：
   ```bash
   ~/rh/r18_ops/r18_smoke.sh
   ```
2. 查看生成的 `~/rh/r18_ops/smoke_verdict.json`：
   - 确认 C6 offset 对齐率 ≥ 99%；
   - 确认无 `eth_price_never_set`；
   - 查看建议的 `tier`（FULL: 24000s / SHORT: 7200s / FALLBACK: 3600s）；
3. 13:23Z 启动正式会话：
   ```bash
   ~/rh/r18_ops/r18_session.sh S1 <runtime_s>
   ```

### 第三步：盘中每小时巡检（13:25–20:05Z）
每个整点在 Ohio 端或通过中转运行：
```bash
python3 -m tools.shadow.snapshot_delta --run-dir ~/shadow_runs/$(date +%Y%m%d)_S1/ --window-seconds 3600 --anomaly-threshold 50
```
检查输出：若退出码为 2 或 `price_source_anomaly=true`，立即在运行日志中记录告警。

### 第四步：收尾与门槛评估（20:15Z）
1. 确认 runner 收到 SIGTERM 优雅停机并写完 `run_summary.json`；
2. 拉回数据至分析环境，记录并核验 runner 所使用的池注册表文件哈希值：
   ```bash
   sha256sum <runner_pool_registry.json>
   ```
3. 运行门槛离线检查与日报生成，**必须传入 `--pool-registry` 参数**（确保与 runner 使用同一份池注册表文件）：
   ```bash
   python3 tools/shadow/daily_report.py --input-dir <当天会话目录> --pool-registry <runner_pool_registry.json>
   python3 tools/shadow/gate_check.py --session-dir <当天会话目录> --pool-registry <runner_pool_registry.json>
   ```
   输出 `gate_check.md`，比对门槛 1–3 达标情况。**门槛 2 必须同时报告全量订单（all orders）与剔除 `HOOK_RISK` / `HOOK_UNKNOWN` 后的群体（ex-HOOK_RISK/HOOK_UNKNOWN），最终准入决策严格基于 ex-hook 保守群体**；
4. 若主机有 solc，编译 `solc --via-ir --optimize --bin-runtime contracts/ArbExecutorV1.sol` 得到 runtime bytecode，执行 ArbPlan calldata 只读 dry-run 验证（`--runtime-bytecode` 为必填参数，缺省会直接报 `error: the following arguments are required: --runtime-bytecode`，已实测确认）：
   ```bash
   python3 tools/live/verify_arbplan_calldata.py --session-dir <dir> --runtime-bytecode <hex文件路径> --max-calls 20 --dry-run
   ```
   若无 solc 则在报告中注明"跳过：无 solc"，不执行本步；
5. 将日报摘要与分析文件归档至 `reports/r18/20260928/`，创建独立 PR 提请验收。

### 第五步：日常与 BSC 维护
1. 检查 U26D 磁盘可用空间（`ssh u26d "df -h"`）与每日压缩定时任务日志：
   ```bash
   ssh u26d "tail -n 20 /home/u00/r20_ops/logs/cron.log"
   ```
2. 提请用户批准生产配置变更：U26D 生产检出对齐与服务平滑迁移。

---

## 8. R20 追加（9/28）

本节记录 2026-09-28 本文档初始草拟后新增发生并核验的事实，所有事实均有严格信源佐证，恪守防造假准则：

### 8.1 PR #73 与 PR #75 合入（main HEAD 推进至 `c698a75`）
- **信源**：`gh pr view 73 --repo newplayman/mev-bot`（合并 commit `8cbc65f`）、`gh pr view 75 --repo newplayman/mev-bot`（合并 commit `c698a75`）。
- **PR #73（BSC 分析器流式分块与内存边界优化 + 评审修复）**：
  - `tools/bsc_forward_analyze.py`：实现按段流式分块处理（`--chunk-size`，默认 5 段），分块内按区块顺序评估并即时清理单块日志缓冲；跨分块完整保留 `active_pool_states` 与 `active_episodes`，在合成多段夹具（含跨分块价差周期）上验证与非分块执行数值完全等价（`diff=0`）；修复 `summary_statement` 中 `is_sample_degenerate=True` 且 `coverage_ratio=1.0000 >= target=0.9500` 时误报 `coverage_ratio=1.0000 < target=0.9500` 的缺陷，解耦并独立渲染 `sample_status` 与 `coverage_status`；新增 `--max-rss-mb` 内存上限守卫（分块间通过 `resource.getrusage` 检查），超限时干净中止并标记 `partial_results=True`、`partial_results_marker=True` 与 `overall_status=DEGENERATE`；记录 `--pool-meta` 路径与池数（`bsc_pool_meta_v2.json` 8,860 池对比 3,158 池带来 6–8 倍 `closed_loop_count` 差异）。
  - `tools/bsc_realized_arb.py`：Pass 0（`_read_headers_and_price_samples`）仅提取 header 记录与价格样本，不缓存原始日志字典；按分块刷出完结记录与计数器聚合，控制 `events_sample` 长度（上限 200），仅跨分块保留未结 `carryover_logs_by_tx`；支持跨分块残留拆分交易回滚（`cross_chunk_split_tx_hashes`）；新增 `--max-rss-mb` 守卫与 `--pool-meta` 明确日志。
  - **实测性能**：15 段合成基准（30,000 条日志）峰值 RSS 降至 48.45 MB（`bsc_realized_arb.py`）与 57.36 MB（`bsc_forward_analyze.py`），`candidate_count=1500`（`chunk_size=3` 与 `chunk_size=15` 间 `diff=0`）；单测 269 通过、5 跳过。
- **PR #75（RH Radar 离线汇总工具与 Shadow V4 Hook 风险隔离）**：
  - 新增 `tools/rh_radar_rollup.py`：对 `ats-rh-radar-hourly/1.2` 小时报告按有向池对 `(pool_a, pool_b)` 连续报告（`gap <= 1`）折叠去重，单笔机会价值取 `max(net_profit_usdg)`；支持识别标记 `STALE_PERSISTENT`（连续 $\ge 3$ 份报告 $|\Delta \text{peak\_excess\_bps}| < 1.0\text{ bps}$）、`HOOK_RISK`（任意一腿为 Uniswap V4 且注册表 `hooks != 0x0`）及 `UNKNOWN_HOOKS`（涉及 V4 池但无注册表或缺少 hooks 字段）；支持输出 Headline（无风险标记纯净机会）、风险分桶、逐日汇总、Top 20 机会与 Top 10 池对集中度（支持 JSON 与中文 Markdown 报表）；显式列出损坏或缺失文件（实测排查出 1 份损坏文件 `rh_radar_hourly_20260924T190533Z.json` missing episode_details.quoted），严禁静默吞掉。
  - 改造 `tools/shadow/daily_report.py` 与 `tools/shadow/gate_check.py`：新增可选 `--pool-registry FILE` 命令行参数；依据 `shadow_order.py` 真实字段（`pool_cheap`, `pool_expensive`, `venue_cheap`, `venue_expensive`）标记 `HOOK_RISK` 与 `HOOK_UNKNOWN`（并修复 warmup 订单 hook 标签泄漏至 ex-hook 汇总的边界问题）；门槛 2（Gate 2）PASS 判定严格基于剔除 Hook 风险的保守群体执行，同时完整保留全量订单对照统计；未指定参数时保持 100% 字节级一致。

### 8.2 RH Radar 真实数据去重汇总排查（2026-09-24 至 2026-09-28）
- **信源与工件存档**：
  - 本地工件存档路径：`/Users/bendu/work/mev-bot-artifacts/radar_rollup/20260928/`
  - U26D 工件存档路径：`/home/u00/r20_artifacts/rev75/`
  - 汇总输入源目录：U26D `/home/u00/Documents/ChatGPT/work/RH_ATOMIC_TURNOVER_SHADOW_v1.1/reports/audit8/rh_radar/hourly`（有效报告 82 份，损坏文件 1 份）及注册表 `data/pool_registry_v4keys.json`；
  - 汇总产物：`rollup_tmp/rh_radar_rollup.json` 与 `rollup_tmp/rh_radar_rollup.md`（经校验两文件数值完全吻合）。
- **核准核心数据明细**：
  - **原始净正报价（Raw Net-Positive Quotes）**：**1,068 笔**（总报价 7,991 笔），累计毛估算净利润 **11,185.26 USDG**（精确值 `11185.259354`）；
  - **全量去重独立机会（De-duplicated Total）**：**836 笔**，去重后净利润合计 **8,060.37 USDG**（精确值 `8060.374759`），中位数 **1.37 USDG**（精确值 `1.3696`，均值 `9.6416`，最大值 `308.349192`）；
  - **Headline（无任何风险标记的纯净机会）**：**580 笔**，净利润合计 **2,535.05 USDG**（精确值 `2535.05368`，占去重总利润 31.45%、占原始毛利 22.66%），中位数 **1.02 USDG**（精确值 `1.0193`，均值 `4.3708`）；
  - **HOOK_RISK 分桶（任一腿挂载自定义 Hook，hooks != 0x0）**：**256 笔**，净利润合计 **5,525.32 USDG**（精确值 `5525.321079`，中位数 `2.6088`，占去重总利润的 **68.55%**，即约 **69%**；其中纯 `HOOK_RISK` 独占 255 笔 / 5,381.14 USDG，`HOOK_RISK + STALE_PERSISTENT` 复合 1 笔 / 144.19 USDG）；
  - **STALE_PERSISTENT 分桶（连续 $\ge 3$ 份报告价差波动 $< 1.0\text{ bps}$）**：**1 笔**，净利润 **144.19 USDG**（精确值 `144.18504`，该笔机会同时带有 `HOOK_RISK` 标记，连续跨越 5 份报告，价差恒定为 145.0 bps）；
  - **UNKNOWN_HOOKS 分桶**：**0 笔** / **0.00 USDG**。
- **事实定性与风险揭示**：
  1. **报价时刻理论估算，非可执行/已验证利润**：Radar 报告所展示的利润均为报价时刻的瞬时理论估算（quote-time estimates），**未经过** Shadow 在线沙盒执行验证，更**不是**链上已成交验证的可提取净利；
  2. **约 69% 去重利润被标记 HOOK_RISK（真实性未核验，9/28 字节码探测后倾向证伪“Hook 门控”假说）**：去重后高达 68.55%（约 69%）的净利润集中于挂载了自定义 Hook（`hooks != 0x0`）的 Uniswap V4 池（Top 10 池对占去重总利 37.35%，其中第 1 名双 V4 带 Hook 池对 `0x794a63c9f604...` ↔ `0xc3a4e9ee0713...` 单对贡献 720.81 USDG，占比 8.94%）。实测发现：同一代币挂载自定义 Hook 的两个活跃 V4 池之间，长达 **14+ 小时**保持恒定 **145.01 bps** 价差完全未收敛，在充分竞争的 DEX 环境中极不正常。文档初稿曾将此定性为“疑似 Hook 门控伪机会（suspected hook-gated pseudo-opportunity，中等置信度）”，但该假说**尚未经字节码核实即下结论，需要修正**：

     - **9/28 字节码探测新证据**（只读 RPC，5 次调用，工件归档于 U26D `/home/u00/r20_artifacts/hook_probe/`）：两个 Hook 合约 `0x529dac33...` 与 `0xb39d2b9e...` 字节码**完全一致**（`sha256sum` 均为 `3880f8cf4dead1ecb8a31dfb70d97a5611539c22c92eb96554c6bb98ee178ed2`，4,503 字节，已用 `diff` 复核），**零 `SLOAD` 指令、未发现调用方地址白名单门控逻辑**；`getHookPermissions()` 权限位 `0x48a` 对应 `AFTER_ADD_LIQUIDITY`、`BEFORE_SWAP`、`BEFORE_SWAP_RETURNS_DELTA`、`AFTER_ADD_LIQUIDITY_RETURNS_DELTA`；代币合约 `0x5fc5360d...` 为 EIP-1967 可升级代理（实现地址 `0x68184c449e1a8f34fa18d289737129fd27b66f8f`，经存储槽直读核验），实现层为标准 ERC20 + AccessControl + UUPS 组合，未匹配到常见税费/黑名单选择器（**注意：仅做了选择器级扫描，未做函数级反编译，不能排除税费/黑名单逻辑隐藏在未识别选择器中**）。
     - **修正结论**：“Hook 阻断外部套利”假说**不成立（倾向证伪，约 60–65% 置信度）**；持续 145 bps 价差更可能反映**池子极薄**（两池注册时历史成交各约 15–17 笔，gas + 滑点即可解释长期未收敛）以及/或 `BEFORE_SWAP_RETURNS_DELTA` 费用可能未被 radar 报价正确建模——**两种成因均未定论**。
     - **HOOK_RISK 排除的定性调整**：`--pool-registry` 对 `HOOK_RISK`/`HOOK_UNKNOWN` 的隔离应继续保留，但其定性为**保守分类（真实性未核验）**，而非“已证实为伪机会”的证据；门槛 2 决策仍以排除该群体的保守口径为准，属于风控上的审慎选择，不代表该群体利润已被证伪。

### 8.3 Ops：U26D 每日压缩定时任务已批准安装
- **状态变更**：U26D 每日自动无损压缩 cron 已于 **2026-09-28 获得用户正式批准并完成安装**；
- **配置详情**：
  ```cron
  17 3 * * * /home/u00/r20_ops/compress_bsc_raw.sh >> /home/u00/r20_ops/logs/cron.log 2>&1
  ```
- **时区口径**：执行时间为 U26D 本地时间 CST 每日 03:17（对应 UTC 时间 **19:17Z**），日志持续追加至 `/home/u00/r20_ops/logs/cron.log`；已彻底替换原文档中“cron 待批准/尚未安装”的所有描述。

### 8.4 9/28 现场会话（S1）最新执行指令
- **代码同步目标**：Ohio VPS 同步目标锁定为 `main >= c698a75`（确保完整包含 PR #73 的内存分块优化与 PR #75 的 `--pool-registry` Hook 风险隔离支持）；
- **收尾评估强制传参**：会话结束（20:15Z）运行 `daily_report.py` 与 `gate_check.py` 时，**必须显式传入 `--pool-registry` 参数**，且该注册表文件必须与 Shadow runner 所用文件保持一致（收尾时记录并校验文件的 `sha256` 哈希值）；
- **门槛 2（Gate 2）双口径与决策群体**：
  - 报告中必须完整呈现**全量订单（all orders）**与**排除 Hook 风险订单（ex-HOOK_RISK/HOOK_UNKNOWN）**的双口径对比数据；
  - **微实盘门槛 2 达标与否的决策，严格限定在排除 Hook 风险后的保守群体（ex-hook population）上判定**。
