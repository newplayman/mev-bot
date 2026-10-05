# R18 派发任务包：双链数据积累（有限 RPC 预算下的有效样本最大化）

制定：主脑（审计基线 mev-bot main@5b25785）｜日期：2026-09-27
执行分工：代码 → gemini-work / agy-cpa；审查/验收 → Sonnet 子代理；主脑只做派发与验收。
**R18 实际执行变更**：主脑本轮运行在云端容器，接触不到 U26D、Ohio，也调不到 gemini-work / agy-cpa。为赶 9/28 窗口，C1–C6 与 O1 的仓库内代码部分改由云端 Sonnet 子代理实现并提交 PR，每个 PR 经 Sonnet 审查通过后合入。T0、O1 的主机操作、O2 部署仍需在 U26D 上执行：在 U26D 上用 Remote Control 会话或 agy-cpa，按本文件与 `deploy/R18_RUNBOOK_CN.md` 执行。
与 v11 的关系：本包以 v11 §1.3/§4.1 的 Chainstack 预算（8 万 RU/小时，14 天余量）为硬上限。若与 v11 §5（A1+）冲突，**先执行 T0 对齐**，由主脑裁决。

---

## 0. 核心判断（为什么要先修再跑）

- 9/28–9/30 的 shadow 验证窗口是 10/1 微实盘的唯一依据，但现有 shadow 的 WIN 判定和净利估算都有**系统性偏乐观**的缺陷（见 §5 审计要点）。不修就跑，三天数据会高估胜率，导致错误的上线决策。
- 同时，RU 大量浪费在无效请求上：
  - 每次块号跳跃都触发一次 getLogs 回填；
  - 积压后用旧块报价，必然 403。
  - 修掉这两处，同样的预算能换来更多有效样本。
- **原则：宁可少一个样本，也不要一个不可复判的样本。**每条 shadow 记录必须带齐离线复判所需的全部原始输入，事后调整延迟假设时不再花 RPC。

## 1. 时间线（UTC）

| 截止 | 事项 |
|---|---|
| 9/28 10:00 | T0 盘点完成；C1–C4 PR 合入；O1 运维止血完成 |
| 9/28 12:30 | Ohio 部署 R18 版本，跑 20 分钟冒烟，主脑验收 |
| 9/28 13:30–20:00 | 第 1 个交易时段正式采样（S1） |
| 9/29、9/30 同时段 | S2、S3；每日 21:00 前出日报，主脑验收 |
| 10/1 00:00 | 主脑按 §6 门槛给出微实盘 GO/NO-GO 建议，由用户决定 |

C1–C4 若在 9/28 12:30 前未全部通过验收：S1 仍然照跑，**以采集原始记录为主**（C5 的记录字段必须到位），判定结果在离线修正后再出。

---

## 2. 任务卡

### T0【执行方：agy-cpa｜U26D + Ohio｜只读】盘点与对齐

1. 两台机器分别执行 `systemctl --user list-units --all 'ats*' 'rh*' 'stock*' 'bsc*' 'shadow*'` 和 `systemctl --user list-timers`，并导出 24h 内 `journalctl -p warning` 的摘要。
2. 记录以下现状：
   - 磁盘：`df -h`，以及 `du -sh ~/r14_artifacts/*`；
   - Chainstack 近 24h RU 用量：控制台读数，或按 ws_feed 计数器估算；
   - Alchemy：`~/.local/state/ats/cu_ledger.jsonl` 近 24h 汇总。
3. 摘出 v11 §5 的任务清单原文，逐条标注与本包的对应关系：重复 / 冲突 / 本包未覆盖。
4. 确认 Ohio 当前运行的 shadow 进程：commit、命令行参数、启动时间，以及最近一次输出目录。

**交付**：`~/r14_artifacts/r18/T0_STATUS.json` 和一段简短的 md。不改动任何东西。

---

### C1【执行方：gemini-work｜代码 PR】收敛判定正确性

对应审计 H1、H4。

- **首次收敛锁定**：`ClosingWatch` 在首次满足 `gap <= hurdle` 时，锁定 `closing_block`、tx_hash、log_index，之后不再改写。如果当时还缺少块时间锚点，就进入 `PENDING_ANCHOR` 状态；在 `on_new_head` / `_note_block` 到来时，用锁定的 closing_block 重新判定。
- **滞后记录**：每张单记录 `lag_blocks_at_signal = feed_head - log.block_number`，以及 `lag_blocks_at_quote`。
- **超时清理改用 log 时钟**：`_sweep_still_open` 改为以 log 时钟（处理到的最大 log 块号）为准，不再使用 feed 头块。STILL_OPEN 的理由需区分三类：
  - `NO_CLOSE_WITHIN_HORIZON`
  - `PENDING_ANCHOR_AT_SHUTDOWN`
  - `PAIR_NOT_WATCHED`
- **测试**：
  - 用 scratch 复现场景固化为单元测试：块 100 已收敛，预计块 101 提交，必须判 LOSE。
  - 另需覆盖：滞后 0/2/50/700 块的判定，以及 sweep 时钟的选择。

**验收**：新测试全绿；`pytest tools/test_shadow_*.py` 无回归；`check_no_synthetic.py` PASS。

---

### C2【执行方：gemini-work｜代码 PR】时间戳与积压

对应审计 H2、H3、H4。

- **到达时间**：`BlockLocalTimeTable` 使用帧的到达时间 `received_ns`（统一换算为 UTC 纳秒），不再使用处理时的 `time.time()`。seq_feed 帧与 logs 帧分别记录到达时间。
- **报价异步化**：报价从事件循环中移出，改为有界队列加线程池，队列上限可配置。
- **出队丢弃**：出队时，如果 `feed_head - signal.block > --max-quote-lag-blocks`（默认 3），**不报价**，计入 `signals_dropped_stale`。这样可省下 RU，也避免必然的 403。被丢弃的信号仍写入 `signals.jsonl`，供离线统计漏报。
- **报价块号口径**：number 模式下，报价使用 `signal.block`，不使用 latest，避免看到未来状态。已超过 Chainstack 可查深度的信号，按上一条规则丢弃。

**验收**：
- 在回放模式（replay）下，人为注入 200ms 报价阻塞，块时间误差应小于 5ms。
- 新增统计项 `quote_queue_depth_p50/p99` 和 `signals_dropped_stale`。

---

### C3【执行方：gemini-work｜代码 PR】RU 节流与计量

对应审计 H3，以及预算约束。

- **只在断线时回填**：删除"logs 块号不连续就同步 getLogs 回填"的逻辑，只在 WS 断线重连时回填。getLogs 失败时，不得把该缺口标记为已回填。
- **状态单调保护**：`amm_state` 增加 `(block, logIndex)` 单调保护，不允许旧 log 覆盖新状态。
- **异常可见**：`ws_feed.py:319` 捕获的异常必须写日志，计数，并记录类型。
- **RU 计量**：按方法分别计数，包括 ws logs 推送、eth_call、getLogs、getTransactionByHash 等。每 60 秒向 `ru_meter.jsonl` 追加一行，写入 RU 估算和累计值。
- **每小时 RU 预算器**：新增 `--ru-budget-per-hour`，默认 80000，使用令牌桶。超预算时按优先级降级：
  1. 先关闭 closing tx sender 查询；
  2. 再把报价阈值从 `min_excess_bps` 提高到 1.5 倍；
  3. logs 订阅永远保留。

  降级动作必须写日志，并计入统计。

**验收**：
- 用 Ohio 冒烟 20 分钟对比 R17。每小时 RU 估算应下降，且目标 ≤ 8 万。
- `quote_fail_reasons` 中 403 占比 < 2%。

---

### C4【执行方：agy-cpa｜代码 PR】净利口径

对应审计 M1。

- **转账税**：从 `rh_tax_probe_cache`（R15-TAXCACHE）读取，热路径不在线探测。缓存未命中时，记录 `tax_status=UNKNOWN`；这类单仍然落盘，但**不计入**净正统计。
- **V2 手续费**：按 `config/v2_fee_table.toml` 取值；`verified=false` 的条目标记为 `fee_status=UNVERIFIED`。
- **gas / base fee / ETH 价格**：
  - gas 单位改用最近 N 次成功执行的中位数（来源为 EXECCHK_R15 的实测值），同时保留字段 `gas_source`。
  - base fee 和 ETH 价格每 60 秒刷新一次，来源为 feed 或低频调用，并写入每条记录。
  - 每条记录带上 L1 数据费估算，或明确标注 `l1_fee_modeled=false`。

**验收**：有新增单元测试；用回放跑 overnight-w0001，对比新旧净利分布，并说明差异来源。

---

### C5【执行方：gemini-work｜代码 PR + 离线工具】可复判记录与敏感性工具

这是数据质量的核心。

- **记录字段**：每条 shadow 记录必须包含：
  - 信号 log 的块号、logIndex、到达时间（logs 和 feed 两个口径）；
  - 报价所用块号、报价开始和结束时间；
  - `lag_blocks`；
  - 两池报价前的原始状态（sqrtPrice、tick、liquidity 或 reserves）；
  - 报价原始返回；
  - 税费和手续费状态；
  - 收敛块及其到达时间、收敛 tx；
  - 我方预计提交时间。
- **离线工具** `tools/shadow/sensitivity.py`：零 RPC。
  - 输入：一个会话目录。
  - 输出：提交延迟 12/30/60/100/250ms 下的 WIN/LOSE/TIE，**同时给出按单统计和按事件统计**。
  - 按 `lag_blocks`（0 / 1–2 / >2）、税费状态、池类型分桶。
  - 事件定义复用 `aggregate_closing_verdicts_by_event`。
- **日报生成器** `tools/shadow/daily_report.py`：
  - 汇总：样本数、有效样本数（lag ≤ 2、税费已知、报价成功）、RU 用量、STILL_OPEN 各理由占比、敏感性表。
  - 输出 JSON 和 md。

**验收**：用一次冒烟运行的目录跑通，产出的报告字段齐全。

---

### C6【执行方：gemini-work｜代码 PR｜S1 前可选，S2 前必须】seq_feed 校准

对应审计 M4。

- 解码 feed 的 l2Msg，得到交易哈希；与 logs 中的 txHash 和 blockNumber 对齐，逐块验证 `SEQUENCE_TO_BLOCK_OFFSET`。结果写入 `feed_offset_check.jsonl`；出现不一致时报警。
- 修复 `connect_attempt` 不清零的问题，并给 parse_errors 分类记录帧类型。

**验收**：Ohio 冒烟 10 分钟，对齐成功率 ≥ 99%，offset 恒为 0；否则上报主脑。

---

### O1【执行方：agy-cpa｜U26D 运维｜改前先出 diff 给主脑】止血

1. **停用空转服务**：`systemctl --user disable --now ats-radar.service`。它每 60s 写一份空报告，没有采集任何数据。
2. **统一单元路径**：6 个单元的 `WorkingDirectory` / `ExecStart` 统一改为 `%h/mev-bot`，另加 `EnvironmentFile=%h/.config/ats/runtime.env`。改之前先确认 `~/mev-bot` 是 main@最新；**若 U26D 实际运行目录不同，以实际目录为准，只做对齐，不迁移数据**。
3. **失败告警与超时**：所有单元加 `OnFailure=ats-notify@%n.service`（通知方式沿用 U26D 现有渠道；没有渠道时先写 `~/r14_artifacts/alerts.log`）。oneshot 类单元加 `TimeoutStartSec=50min`。
4. **BSC 采集托管**：新增 `bsc-capture.service`，设 `Restart=always`，并正确处理 SIGTERM 封段。新增 `bsc-watchdog.timer`，每 5 分钟运行一次，异常时触发 OnFailure。
5. **数据保留**：BSC 原始段保留 14 天，超期的压缩后移入冷目录。同时修复 gzip 截断（5/24 个段被截断），封段必须原子完成：先写临时文件，fsync，再 rename。
6. **PublicNode 批量上限**：把"每批最多 8 个地址"写成代码默认值。
7. **端口冲突**：处理 8788 端口冲突（bsc-radar 与 ats-panel）。

**验收**：`systemctl --user --failed` 为空；人为 kill 一次 BSC 采集后，1 分钟内自动恢复且无截断段；告警能收到。

---

### O2【执行方：agy-cpa｜Ohio 部署】R18 上线与会话采样

1. 部署 R18 版本，使用 `--bytecode-dir`，因为 ARM64 上没有 solc。关键参数：
   - `--block-clock feed`
   - `--quote-block-ref-mode number`
   - `--quote-mode rpc`（local 模式的 V3 tick 解析尚未修复，本轮不启用）
   - `--ru-budget-per-hour 80000`
   - `--max-quote-lag-blocks 3`
2. **会话化运行**：每个交易日 13:25–20:05 UTC 跑一个会话，盘后停止，以节省 RU。输出目录格式为 `~/shadow_runs/<日期>_S<n>/`。停止时必须优雅退出（SIGTERM），把挂起的 watch 落盘。
3. **每日收尾**：会话结束后，在 U26D 拉回数据，跑 `daily_report.py`；报告摘要（不含原始数据）提交到 mev-bot 的 `reports/r18/`。
4. **盘中巡检**：每 60 分钟看一次 `ru_meter.jsonl` 和 `quote_fail_reasons`。出现以下任一情况，立即降级或暂停，并通知主脑：
   - 403 占比 > 5%；
   - RU 超出预算 20%；
   - 队列 p99 > 100。

---

### Q1【执行方：Sonnet 子代理｜审查】PR 验收

对每个 C* PR 执行：
- 对照本卡的验收条目逐条核对；
- 实际跑测试；
- 针对修改文件做对抗性审查，重点看"是否引入偏乐观偏差"和"是否增加 RU"。

输出 PASS/FAIL 和问题清单。主脑只看审查结论和证据，决定是否合并。

---

## 3. RPC 预算分配（硬约束）

| 来源 | 用途 | 上限 |
|---|---|---|
| Chainstack（Ohio） | shadow 的 logs 订阅、报价 eth_call、收敛 tx 查询 | 8 万 RU/小时，只在交易时段运行 |
| 公共 RH sequencer feed | 块时钟、offset 校准 | 免费，不限 |
| Alchemy key1（U26D） | rh-radar-hourly 每轮 ≤ 15k CU；研究任务需登记 cu_ledger | 月度 30M 的 55% 保护线 |
| PublicNode（BSC） | 前向采集 | 每批 ≤ 8 个地址，按现有节流 |

盘后时段 Ohio 不跑 shadow。RH 机会集中在美股时段（v10 结论），盘后跑 shadow 只烧 RU，得不到有效样本。

## 4. 有效样本定义

同时满足以下四项，才计为"有效样本"：
- 报价成功；
- `lag_blocks_at_quote ≤ 2`；
- `tax_status` 与 `fee_status` 均已知（UNVERIFIED 单独分桶）；
- 收敛判定为 WIN、LOSE 或 TIE，或者 STILL_OPEN 的理由为 `NO_CLOSE_WITHIN_HORIZON`。

日报的首要指标是**有效样本数**和**有效样本占比**，不看总单数。

## 5. 审计要点（派发时附给执行方）

以下各项的详细说明见审计报告。行号以 main@5b25785 为准。

- **H1**：`pipeline.py:597-611`，延后判定会改写收敛块，可把 LOSE 判成 WIN（已复现）。
- **H2**：`pipeline.py:472-480`，块时间用的是 `time.time()`，没有用 `received_ns`；报价是同步 HTTP，会阻塞事件循环。
- **H3**：`ws_feed.py:84-88,313-318`，块号跳跃就回填，浪费 RU 并造成积压；`amm_state.py:229` 缺少单调保护；`ws_feed.py:319` 的异常被静默吞掉。
- **H4**：`pipeline.py:617-627`，sweep 使用 feed 头块，导致 backlog 下的单被批量判为 STILL_OPEN。
- **M1**：`pipeline.py:853`，没有传入 `tax_cost_usd`；V2 手续费硬编码 30bps；gas、base fee、ETH 价格整轮不变。
- **M2**：local 模式下 V3 的 tick 从未解析（`amm_state.py:212-217`）；local+verify 比对的是不同规模。本轮不修，只禁用。
- **M3**：Governor 的 `record_outcome` 无人调用，统计没有决策意义；上实盘前必须修（R19）。
- **M4**：seq_feed 的 offset 证据只到秒级，±1 块无法分辨，由 C6 校准。

## 6. 10/1 微实盘建议门槛（主脑验收用，最终由用户决定）

以下条件**全部**满足，才建议 GO：
1. S1–S3 中至少 2 个完整会话，有效样本占比 ≥ 70%，每个会话有效样本 ≥ 30 个事件。
2. **门槛 2：触发簇全成本门槛（G2-STRICT，2026-10-01 用户批准改严）**
   - **改严背景与理由**：S3 的独立核查（见 `CONCLUSIONS_20261001_CN.md` 第一节及 `HANDOFF_20260929_ADDENDUM_CN.md` 末尾）发现，原口径（事件口径未去重）计算出 9.29x，但其中 84% 利润来自 2 个触发块；按触发簇去重并取簇内最大单后仅 1.36x。原口径无法防御“少数大事件扭曲”和“大量几分钱、无人竞争单撑起门槛”的问题。因此必须将门槛 2 全面改严为触发簇全成本口径。
   - **样本与单位**：
     - 样本仅取 §4 有效样本（`is_valid_sample`），且必须为单一 `quote_scheduler` 模式（若混合则判定为 `UNKNOWN`）；
     - 单位为**触发簇**（同 `target_block`、同触发池、同方向；无法识别时退回事件键）。每簇仅取 `est_net` 最大的那一单作为代表，按其在 30ms 延迟下的重判结果认定 WIN/LOSE/TIE。
   - **成本口径**：
     - 单簇全成本 = `gas_cost_usd × --g2-cost-multiplier`（默认 1.0）+ `l1_fee_usd` + `tax_cost_usd`。
     - 报告同时输出成本乘数为 2x 与 5x 的敏感性分析。
   - **判定准则（必须同时满足以下 4 项才判定为 PASS，否则 FAIL；数据不足判 INSUFFICIENT/UNKNOWN）**：
     1. **全簇比值**：$\Sigma\text{ WIN 簇代表 est\_net} / \Sigma\text{ 全部簇代表全成本} \ge 3.0$；
     2. **去 Top5 稳健性**：去 top5 时分子和分母同时剔除这 5 个簇（去掉对分子 WIN 净利贡献最大的 5 个簇后，比值仍 $\ge 3.0$）；
     3. **样本量要求**：WIN 簇数 $\ge 30$；
     4. **中位数保护**：WIN 簇代表 est_net 的中位数 $\ge 2 \times \text{中位单簇全成本}$（防止大量微小几分钱单撑起门槛）。
   - **历史参考（旧定义，仅保留作为参考，不作判定）**：
     - *原定义：在 30ms 提交延迟假设下，按事件统计的 WIN 率 > 0，并且 WIN 事件的预测净利合计 > 同期 gas 成本 × 3。*
3. 从 12ms 到 60ms，结论方向不翻转。
4. C6 的 offset 校准通过。
5. Governor 的 M3 修复完成（R19）；ArbExecutorV1 有第三方审计，或用户书面接受风险；ArbPlan builder 已实现并在 shadow 中跑通。

不满足时，默认建议延后，并给出具体缺口。
