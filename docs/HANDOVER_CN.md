> R20 最新状态见 docs/r20/R20_STATUS_CN.md

# 运维交接手册（R19）

日期：2026-09-27｜基线：`main@fcef5aa`（PR #65 合并后）
本文档是**唯一入口**：新接手的人应从这里开始，再按需跳转到派发文件、运维手册、审计报告等原始来源。

**如何阅读本文档的来源标注**：每条主机/环境事实后括号标注 `[来源文件, 时间]`。没有标注来源的判断，均可在仓库代码中直接核实（已在正文写明文件路径）。任何这里没有信源、又确实需要的事实，一律写"未知/待确认"，不得凭经验补全。

---

## 1. 目的与范围

- **目标链**：Robinhood Chain（RH，chain_id 4663，Arbitrum Orbit/Nitro 衍生链）与 BSC（币安智能链）两条链。
- **当前形态**：**雷达（radar，机会侦测/统计）+ 影子模式（shadow，模拟报价与模拟收敛判定）**。全仓库**从未签名、从未广播任何交易**——`tools/live/signer.py`、`tools/live/submitter.py` 是尚未实现的抽象接口（见 §7），`DECISION_GATE.json` 的 `not_authorized` 明确列出 signing/broadcasting/deployment/automatic_paid_service/node_purchase 五项均未获授权。
- **不做什么**：不做夹子（sandwich）、不做 JIT 流动性抢跑（技术上不可行，RH 用 FCFS 排序器、无公开 mempool，见 `evidence/audit10/MEV_BOT_十审_d5efcf1_综合审计与机会侦测路线_CN.md` §4 第12/13项）。

---

## 2. 主机与角色

| 主机 | 角色 | 关键事实 | 来源 |
|---|---|---|---|
| **U26D** | RH 链生产采集/面板主机 | 生产检出目录是 `~/Documents/ChatGPT/work/RH_ATOMIC_TURNOVER_SHADOW_v1.1`（**不是** `~/mev-bot`），分支 `codex/audit-9fc5044-fixes` @ `3c0dad2`（落后 `origin/main` 33 个提交，91 个脏文件，v11 记录的历史脏文件数为 65） | `reports/r18/20260927/T0_STATUS.md`（2026-09-27 11:35Z，经 `origin/r18/ops-status` 分支） |
| **U26D（额外）** | R18 干净对照 clone | 另有一份**干净的** `~/mev-bot` clone，@ `61de7e1`（#63 合并后的 main），与生产检出并存，**生产检出未被这份 clone 覆盖或替代** | `reports/r18/20260927/O1_O2_PREP.md`（2026-09-27 12:40Z），第1项 |
| **Ohio（ARM64 VPS）** | RH shadow runner 执行主机 | 旧/兜底：`~/rh/mevbot_v2` @ `3c0dad2`，分支 `r16/shadow-live-reconcile`，工作区干净；R18 新：`~/rh/mevbot_r18` @ `61de7e1`（经 Mac mini 用 git bundle 中转克隆，因 Ohio 无 GitHub 权限） | `reports/r18/20260927/T0_STATUS.md`；`O1_O2_PREP.md` 第7项 |
| **Ohio（脚本）** | 会话化启停脚本 | `~/rh/r18_ops/`：env / preflight / smoke / session / stop / check 六个脚本；用 tmux 托管（非 systemd 常驻） | `reports/r18/20260927/O1_DONE_O2_READY.md`（2026-09-27 14:15Z） |
| **Ohio（字节码）** | 预编译字节码目录 | `~/rh/bytecode`，按 `3c0dad2` 构建；`3c0dad2..1c42c1c` 无 `.sol` 改动，可沿用；sha256 前缀 `c585c5fe` / `3000cd17`，与更早版本一致 | `T0_STATUS.md`；`O1_O2_PREP.md` 第7项 |
| **Mac mini** | 控制主机（本轮 R18 运维的实际执行端） | 通过 SSH 别名 `u26d`（tailscale, 用户 u00）连接 U26D；通过 SSH（aws-rh 密钥，用户 ubuntu）连接 Ohio。**U26D 上没有配置到 Ohio 的 SSH**，两台生产机之间的中转（如 §3.5 的 rsync）需经 Mac mini 转手，或另外给 U26D 配置 Ohio 访问 | `reports/r18/20260927/T0_STATUS.md` |
| **Chengdu（成都）出口** | 研究/延迟测算的第三方观测点 | 已实测：成都到 RH 排序器（AWS us-east-2）TCP 往返约 201–206ms；**成都出口经本地代理**（U26D 侧 DNS 解析出 198.18.x 伪 IP，TCP 连接仅 2ms，表明走代理），真实公网往返**未知** | `evidence/audit10/MEV_BOT_十审_d5efcf1_综合审计与机会侦测路线_CN.md` §5.1（2026-09-23） |
| **"成都出口在大阪（KDDI）"这一说法** | — | **已实测确认，但只是"出口 IP 落地点"，不等于"物理网络路径"**：R15 延迟采集任务对 U26D 做 `curl ifconfig.co` 实测，公网出口 IP 为 `27.89.107.162`，geoip 归属 Osaka, Japan，ASN `AS2516`（KDDI CORPORATION），与"物理上位于成都"（用户提供的上下文）不一致。该文件同一 `limitations` 条目明确说明：这只是当时出口 IP 的观测事实，报告中的 RTT/延迟数字反映的是"当时实际生效的网络路径"（大概率经代理/隧道），**不是**未经修正的、原始的成都到端点直连路径，实际生产路径本身未在该任务范围内核实。不要把"出口 IP 落地大阪"等同于"成都到目标的物理直连路径就是经大阪"——两者是不同的判断，本文档只确认前者。仓库另有一处"大阪"提法（`01_DEVELOPMENT_SPEC_CN.md` §关于成都办公室服务器一节）是早期**未实施的设想**（"大阪 300U 或既有海外 VPS 可作为可选的第二 Feed 观察点"），与这里的实测 IP 归属是两件不同的事，不要混为一谈 | `reports/BSC_LATENCY_CAPTURE_R15.json`（`task_code: R15-BSCLAT`，`generated_at_utc: 2026-09-25T13:06:22Z`）的 `network_measurements.egress_info` 字段（IP/ASN/城市）与 `limitations` 字段第 3 条；另参 `01_DEVELOPMENT_SPEC_CN.md`（未实施设想，与此处实测无关） |

---

## 3. 现在跑什么、跑在哪、怎么起停

### 3.1 U26D 常驻/定时单元（`systemd --user`）

**注意**：下表是 `deploy/systemd/` 里**仓库交付的**单元定义（R18-O1，main 分支），描述的是"main 分支打算怎么部署"，**不等于 U26D 生产检出（旧目录、旧分支）当前实际在跑的单元**——生产检出与 main 分支存在 33 commit、91 文件的落差（见 §2）。生产实际状态以 `reports/r18/20260927/O1_DONE_O2_READY.md` 为准：R18-O1 已完成的只是给 8 个**既有**单元加 `OnFailure` drop-in 并 `daemon-reload`，**没有**切换生产使用的工作目录、没有用仓库里的新单元文件覆盖生产单元、也没有重启任何常驻进程（4 个常驻 PID 前后一致）。

| 单元 | 类型 | 主机 | 用途 | 来源 |
|---|---|---|---|---|
| `ats-capture.service` | 常驻 | U26D（生产实际 cwd：`RH_ATOMIC_TURNOVER_SHADOW_v1.1`） | RH 链采集监督进程，包装 `tools/capture_supervisor.py` | `deploy/systemd/README.md`；生产 cwd 见 `T0_STATUS.json` |
| `ats-panel.service` | 常驻 | U26D（127.0.0.1:8788） | RH 只读面板 | 同上 |
| `pb-collector` | 常驻 | U26D（生产实际 cwd：`RH_NONATOMIC_RADAR`） | 未在仓库 `deploy/systemd/` 中找到对应单元定义；仅在 T0/O1 报告中作为生产现存进程出现 | `T0_STATUS.md`；`O1_DONE_O2_READY.md` |
| `bsc-forward-capture.service`（生产现存，非仓库新 `bsc-capture.service`） | 常驻 | U26D（生产实际 cwd：`ATS_R17BSC_wt`，带 r17 drop-in） | BSC 前向采集；生产上运行的是**旧版**采集器，不是 R18-O1 新写的 `bsc-capture.service` | `T0_STATUS.md`；见 §8 已知问题 |
| `ats-panel-refresh.service`+`.timer`、`rh-radar-hourly.service`+`.timer`、`stock-arb-radar.service`+`.timer`、`bsc-capture-watchdog.timer` | 定时 | U26D | 面板刷新／RH 雷达／股票代币雷达／BSC 看门狗（生产上是旧名 `bsc-capture-watchdog`，非仓库新增的 `bsc-watchdog`） | `T0_STATUS.json`：`units_active` 列表 |
| `ats-notify@.service`（模板） | oneshot | U26D | R18-O1 新增，已实际安装到生产（`~/.config/systemd/user/`），供 8 个既有单元的 `OnFailure=` 调用，写 `~/r14_artifacts/alerts.log` | `O1_DONE_O2_READY.md` |
| `ats-radar.service` | — | 不存在 | dispatch 里"停用 ats-radar"这条在生产上是空操作——该单元在 U26D 生产上本就不存在 | `T0_STATUS.md`："ats-radar.service 不存在" |

仓库 `deploy/systemd/README.md` + `deploy/R18_RUNBOOK_CN.md` 描述的是**目标状态**（新单元名、`%h/mev-bot` 统一路径），**尚未在生产落地**——落地前必须先完成生产检出与 main 的对齐（见 §8 已知问题最后一条），且任何覆盖/迁移都要先 diff、先备份，见 runbook §2.3/§2.4。

### 3.2 Ohio 的 shadow runner（不走 systemd，会话化手动/tmux 启停）

- 命令：`python3 -u -m tools.shadow.runner`，关键参数：`--block-clock feed`、`--quote-block-ref-mode number`、`--quote-mode rpc`、`--bytecode-dir ~/rh/bytecode`（Ohio 是 ARM64，没有 solc）、`--ru-budget-per-hour 80000`、`--max-quote-lag-blocks 3`。
- 启停方式：tmux 托管（`~/rh/r18_ops/` 下的脚本），SIGTERM 优雅停机（**禁止 `kill -9`**，会产生截断的输出文件），见 `deploy/R18_RUNBOOK_CN.md` §3.4。
- 会话窗口：交易日 13:25–20:05 UTC，见 §5。
- 输出目录：`~/shadow_runs/<日期>_S<n>/`，产物包括 `shadow_orders.jsonl`、`run_summary.json`、`block_arrivals.jsonl`、`ru_meter.jsonl`、`feed_offset_check.jsonl`。
- 离线分析工具（零 RPC）：`tools/shadow/sensitivity.py`（提交延迟敏感性重判）、`tools/shadow/daily_report.py`（日报汇总，healthy/degraded 分桶，见 §6）。

### 3.3 关键脚本/工具路径（仓库内）

| 路径 | 作用 |
|---|---|
| `tools/shadow/runner.py` | shadow 主运行器 |
| `tools/shadow/pipeline.py` | 收敛判定、有效样本口径、RU 降级状态机 |
| `tools/shadow/sensitivity.py` | 提交延迟敏感性重判（零 RPC） |
| `tools/shadow/daily_report.py` | 日报生成（healthy/degraded/warmup 三桶） |
| `tools/shadow/feed_offset_smoke.py` | seq_feed↔logs 对齐冒烟（C6） |
| `tools/live/governor.py` + `GOVERNOR_NOTES.md` | 风控 Governor（R19-GOV，见 §7） |
| `tools/live/arbplan.py` | ArbPlan 构建器（R19-PLAN，见 §7） |
| `tools/live/signer.py` / `submitter.py` | 签名/广播接口，**未实现**（见 §7） |
| `contracts/ArbExecutorV1.sol` + `ArbExecutorV1_NOTES.md` | 执行合约与审计记录（内部多轮审查，非第三方审计，见 §7） |
| `deploy/systemd/` + `deploy/R18_RUNBOOK_CN.md` | 目标部署单元与逐条运维手册 |

---

## 4. 数据位置

| 数据 | 路径 | 说明 | 来源 |
|---|---|---|---|
| BSC 原始采集（生产，旧版） | U26D `ATS_R14BSCINT_wt/data/raw`、`ATS_R14BSCINT_wt/data/bsc_forward/segments` | 34 小时内分别新增 4.58GB / 1.91GB，是磁盘增长的最大来源；v11 规定该目录**不可删** | `O1_O2_PREP.md` 34小时增长 top10 表 |
| RH 雷达小时报告 | U26D `RH_ATOMIC_TURNOVER_SHADOW_v1.1/reports/audit8/rh_radar/hourly` | 34 小时新增 1.87GB | 同上 |
| 告警日志 | U26D `~/r14_artifacts/alerts.log` | `ats-notify@.service` 的写入目标，**只写文件，不主动推送**（见 §8） | `O1_DONE_O2_READY.md` |
| Alchemy CU 台账 | U26D `~/.local/state/ats/cu_ledger.jsonl` | 供 §1.4 T0 盘点读取近 24h CU 消耗 | `deploy/R18_RUNBOOK_CN.md` §1.4 |
| Ohio shadow 会话输出 | `~/shadow_runs/<日期>_S<n>/` | 原始 jsonl，**不进仓库** | `deploy/R18_RUNBOOK_CN.md` §3.3/§3.5 |
| 日报摘要（进仓库） | `reports/r18/<日期>/*.md`、`*.json` | 只提交 sensitivity/daily_report 摘要，绝不提交原始 jsonl | `deploy/R18_RUNBOOK_CN.md` §3.5 |
| Ohio 密钥文件（仅记路径） | `~/rh/rh_shadow_secrets.env`、`~/rh/secrets.env`（权限 600） | 内容未读取，仅确认存在与权限 | `T0_STATUS.md` |
| Ohio liquidity 快照 | `~/rh/codex-r17-shadow-a1-20260926/inputs/liquidity_20260926T170707Z.json`（经 `~/rh/inputs/liquidity_current.json` 软链接引用） | **9/26 快照，可能已过时**，刷新被权限分类器拦下，见 §8 | `O1_O2_PREP.md` 第8项；`O1_DONE_O2_READY.md` |
| Ohio registry 文件 | 来源脚本 `codex_a2_schedule.sh` 第16–17行：`~/rh/data/pool_registry_v4keys.json`（9/25） | | `O1_O2_PREP.md` 第8项 |

---

## 5. RPC 提供商与预算

| 提供商 | 用途 | 预算/限制 | 计量口径的已知问题 | 来源 |
|---|---|---|---|---|
| **Chainstack（Ohio，RH 链）** | shadow 的 logs 订阅、报价 eth_call、收盘 tx 查询 | 硬上限 **80,000 RU/小时**（v11 约定：每次 request-or-push 计 1 RU），仅在交易时段运行 | 9/27 预冒烟（R19-RU 落地前）用的是**旧占位权重**（`eth_call=20` 等，抄自 Alchemy 的 CU 表，非 Chainstack 实价）：90 秒实测 `ws_log_push=2889`、`eth_call=883`，按旧占位权重折算约 **52 万 RU/h**，远超预算。**R19-RU 已把这个占位值改掉**：当前 `tools/shadow/ru_meter.py`/`config/chainstack_ru_weights.toml` 的默认权重是"每次请求-推送计 1 RU"（与 v11 口径一致，`eth_call` 现在是 1，不再是 20），所以"旧占位值 20 vs v11 口径 1"这两种口径**已经不是并存的两套代码逻辑，代码现在只用后者**。但即便按现在这个已生效的 v11 口径重新折算同一份 9/27 实测数据，`(2889+883)/90s`，仍约 **15 万 RU/h（周日）**，工作日预估约 36 万 RU/h——**仍远超 8 万上限，尚未与 Chainstack 真实计费对齐**（Chainstack 未公布分方法的精确计费表，80,000 这个上限本身也是运营者自拟的操作假设，不是账单数字）。V4 poolId 服务端过滤在同一次冒烟时测得 `logs_skipped_unknown_pool=1175/2889`（40%）被白白消耗（R19-RU 已上线服务端过滤，缓解了这一项，但**每个过滤器能放多少 topics 尚未从 Chainstack 得到官方数字**，`tools/shadow/ws_feed.py` 注释明确写"Chainstack does not publish a per-filter topics-list length limit"，当前是可配置但未经验证的猜测值） | `docs/r18/DISPATCH_R18_CN.md` §3；`reports/r18/20260927/O1_DONE_O2_READY.md`（预冒烟发现，旧占位权重下测得）；`tools/shadow/ru_meter.py` 模块 docstring + `config/chainstack_ru_weights.toml`（R19-RU，当前权重定义）；`tools/shadow/ws_feed.py` 注释（R19-RU） |
| **Alchemy key1（U26D）** | rh-radar-hourly 每轮 | ≤ 15,000 CU/轮；月度 3000 万 CU 的 **55% 保护线** | — | `docs/r18/DISPATCH_R18_CN.md` §3 |
| **PublicNode（BSC）** | 前向采集 | 每批 **≤ 8 个地址**（`DEFAULT_HTTP_ADDRESS_BATCH=8`，已写为代码默认值）；≥10 个地址的数组必 403 | — | `deploy/systemd/README.md`（bsc-capture.service 一节）；`docs/r18/DISPATCH_R18_CN.md` §3 |
| **公共 RH sequencer feed** | 块时钟、offset 校准 | 免费、不限量 | — | `docs/r18/DISPATCH_R18_CN.md` §3 |

盘后 Ohio 不跑 shadow——RH 机会集中在美股时段（v10 结论），盘后跑只烧 RU、拿不到有效样本。

---

## 6. 每日运行节奏（Ohio shadow）

| 时间（UTC） | 事项 |
|---|---|
| 13:00–13:20 | 会话前冒烟：第一段（13:00–13:10）独立 offset 冒烟（`feed_offset_smoke.py`，通过标准：对齐率 ≥99%）；第二段（13:10–13:20）正式参数下的 10 分钟短会话冒烟（403 占比 <2%、RU/h 折算 ≤80,000、队列 p99 ≤100） |
| 13:25–20:05 | 正式采样会话（S1/S2/S3，每交易日一个），`--max-runtime-seconds 24300`（6小时45分钟），盘中每 60 分钟巡检一次 `ru_meter.jsonl`/`quote_fail_reasons` |
| 20:05 前后 | SIGTERM 优雅收盘，等待 `run_summary.json` 等产物落盘 |
| 20:15 左右 | U26D 拉回数据（经 Mac mini 中转，因 U26D 无法直连 Ohio），跑 `sensitivity.py` + `daily_report.py`，只提交摘要 json/md 到 `reports/r18/<日期>/`，走独立分支 + PR |

来源：`docs/r18/DISPATCH_R18_CN.md` §1；`deploy/R18_RUNBOOK_CN.md` §3。

---

## 7. 有效样本定义（dispatch §4，含后续修订）

一条 shadow 记录同时满足以下四项才计为"有效样本"（`tools/shadow/daily_report.py::is_valid_sample`）：

1. 报价成功（quote 失败的信号根本不会写出 ShadowOrder）；
2. `lag_blocks_at_quote ≤ 2`；
3. `tax_status == KNOWN`（`UNVERIFIED`/`UNKNOWN` 单独分桶，不计入有效样本）；
4. 收敛判定为 `WIN`/`LOSE`/`TIE`，或者 `STILL_OPEN` 且 `reason_code == NO_CLOSE_WITHIN_HORIZON`（`DATA_GAP`、`PENDING_ANCHOR_AT_SHUTDOWN`、`PAIR_NOT_WATCHED` 均**不算**有效）。

**R19-RU 追加的三个分桶规则**（`tools/shadow/daily_report.py`）：

- **warmup 单独摘出、完全排除**：`eth_price_usd`/`base_fee_wei` 尚未就绪时检测到的信号标记 `warmup=true`，其有效样本统计既不进 `level0`，也不进 `degraded`，单列一个桶（`valid_samples_warmup` / `total_orders_warmup`）。
- **RU 降级期单独分桶**：`ru_degrade_level_at_detection > 0` 的记录归入 `degraded` 桶，与 `level0`（未降级）分开统计，**绝不混算**——因为降级期本身会抬高报价门槛（`min_excess_bps` 提到 1.5 倍），信号总体分布已经有偏。日报 headline 只读 `valid_ratio_level0`。
- **税费口径**：`tax_model` 统一记为 `CONSERVATIVE_BOTH_LEGS`（两腿都按保守假设计税），来源 `tools/shadow/pipeline.py` 的 `TAX_MODEL_CONSERVATIVE_BOTH_LEGS` 常量。

---

## 8. 微实盘（10/1 建议门槛，dispatch §6，按 R19 现状更新）

dispatch 原文的 5 条门槛：

1. S1–S3 中至少 2 个完整会话，有效样本占比 ≥70%，每个会话有效样本 ≥30 个事件；
2. 30ms 提交延迟假设下，按事件统计的 WIN 率 >0，且 WIN 事件预测净利合计 > 同期 gas 成本 ×3；
3. 12ms 到 60ms 结论方向不翻转；
4. **C6 offset 校准通过**；
5. **Governor 的 M3 修复完成（R19）；ArbExecutorV1 有第三方审计，或用户书面接受风险；ArbPlan builder 已实现并在 shadow 中跑通**。

**第 5 条按当前代码状态逐项更新**：

| 子项 | 状态 | 依据 |
|---|---|---|
| Governor 生命周期修复（M3） | **已完成**（PR #64，R19-GOV） | `evaluate()`/`reserve()`/`record_outcome()` 三段式生命周期已实现并接入 shadow pipeline，状态持久化到磁盘、预留超时（TTL 120s）、损坏状态文件隔离等均已实现，见 `tools/live/GOVERNOR_NOTES.md` |
| ArbPlan builder | **已完成**（PR #63，R19-PLAN） | `tools/live/arbplan.py` 已实现 `build_arb_plan`/`encode_execute_arb_calldata`，shadow 记录已携带 `arb_executor_v1_calldata` 字段 |
| ArbExecutorV1 第三方审计 | **仍缺失** | `contracts/ArbExecutorV1_NOTES.md` 记录的是仓库内多轮**协调者/审查者复核**（round 1–3，F1/F2/F5 等修复），不是独立第三方审计；`GOVERNOR_NOTES.md` 明确写"micro-live 还需要 `tools/live/signer.py`/`submitter.py` 的实现、审查与单独批准" |
| Signer / Submitter | **仍未实现** | `tools/live/signer.py`/`submitter.py` 目前只是 `abc.ABC` 抽象接口，`NotImplementedError`；`check_no_synthetic.py`/`test_shadow_safety.py` 依赖"没有真实签名路径"这一事实 |
| 批准限额 | **仍未批准** | `GOVERNOR_NOTES.md` "RECOMMENDED MICRO-LIVE STARTING LIMITS" 一节明确标注"PLACEHOLDERS, NOT APPROVED"，所有数字（借款上限、日 gas 上限、日亏损上限、连续失败次数、总止损）均需操作者书面签字，本文件本身不构成批准 |

**结论**：第 5 条门槛目前**未满足**——缺口是"第三方审计 + Signer/Submitter 实现 + 限额书面批准"三项，Governor 与 ArbPlan 两项子任务已完成。

---

## 9. 已知未解决问题

| 问题 | 现状 | 来源 |
|---|---|---|
| BSC 磁盘增长约 3GB/天 | 集中在 `ATS_R14BSCINT_wt`（v11 规定不可删），14 天保留策略压不住增长速度，尚无压缩/冷迁移方案 | `reports/r18/20260927/O1_O2_PREP.md` |
| BSC 原子封段修复未部署到生产采集 | R18-O1 的 gzip 截断修复（fsync + 原子 rename）写在新的 `tools/bsc_forward_capture.py`/`bsc-capture.service` 里，但 U26D 生产实际跑的是旧版 `bsc-forward-capture.service`（cwd `ATS_R17BSC_wt`），生产检出未合并到 main，修复尚未生效于生产数据流 | `reports/r18/20260927/T0_STATUS.md`；`deploy/systemd/README.md` |
| Chainstack 单个过滤器 topics 数量上限未知 | `tools/shadow/ws_feed.py` 的 `build_v4_poolid_filters` 明确注释"Chainstack does not publish a per-filter topics-list length limit"，当前分块大小是可配置猜测值，未经供应商确认 | `tools/shadow/ws_feed.py` |
| liquidity 快照刷新被阻塞 | Ohio 当前用的是 9/26 的快照（`liquidity_20260926T170707Z.json`），从 U26D 取最新文件这一步被执行端权限分类器拦下（Modify Shared Resources），尚未刷新 | `reports/r18/20260927/O1_O2_PREP.md`；`O1_DONE_O2_READY.md` |
| 告警未推送到手机 | `ats-notify@.service` 的 `ATS_NOTIFY_CMD` 未配置，告警只写 `~/r14_artifacts/alerts.log`，不会主动推送；执行端目前靠每天 12:50Z 人工检查该文件 | `reports/r18/20260927/O1_DONE_O2_READY.md` |
| U26D 生产检出与 main 分叉 | 生产检出（`RH_ATOMIC_TURNOVER_SHADOW_v1.1`，分支 `codex/audit-9fc5044-fixes`）落后 main 33 个 commit、91 个脏文件；`~/mev-bot` 不存在于生产路径，仓库交付的 `deploy/systemd/` 目标单元（`%h/mev-bot` 路径约定）尚未在生产落地，任何"生产切到 main"的操作都要先确认哪个目录是"真身"，只做路径对齐、不迁移数据 | `reports/r18/20260927/T0_STATUS.md`；`deploy/R18_RUNBOOK_CN.md` §0 |
| RU 计量口径与 Chainstack 实价未对齐 | 见 §5：R19-RU 已把旧占位权重（`eth_call=20`）改成 v11 口径（1 RU/请求-推送），但按现在生效的这套口径重算 9/27 同一份实测数据仍约 15万–36万 RU/h，仍远超 80,000 RU/h 上限，尚未拿到 Chainstack 真实计费数字做校准 | `reports/r18/20260927/O1_DONE_O2_READY.md`；`tools/shadow/ru_meter.py`；`config/chainstack_ru_weights.toml` |
| Ohio 队列深度峰值 104（启动阶段） | 冒烟测得启动阶段队列深度峰值 104，超过 dispatch p99≤100 的门槛（尚待正式会话确认 p99 是否达标） | `reports/r18/20260927/O1_DONE_O2_READY.md` |

---

## 10. 决策门当前状态（简述，详见 `docs/DECISION_GATE_NOTES_CN.md`）

`DECISION_GATE.json` 的当前判词 `INSUFFICIENT_EVIDENCE`（评估时间 2026-09-23T08:00:00Z，基线 `codex/audit-9fc5044-fixes`）**早于 R14–R19 的全部工作**（R14 起的雷达/影子基础设施、R15 税费/延迟建模、R16 shadow0/propAMM、R17 时钟/403修复、R18 收敛修正/RU节流、R19 Governor/ArbPlan/RU裁剪）。这个判词本身**不因为 R14–R19 完成了功能就自动过期**——它是一份数据/证据判断，只有新的、满足 dispatch §6 门槛的 S1–S3 实盘影子数据才能推翻它。本次交接**不修改** `DECISION_GATE.json` 的任何字段，只在 `docs/DECISION_GATE_NOTES_CN.md` 里说明它与当前代码状态的关系，以及 S1–S3 需要产出什么证据。

---

## 11. 交接检查清单

接手前，请按顺序确认：

- [ ] 已读完本文档全文，理解"从未签名/广播"这条硬边界（§1）。
- [ ] 已确认 U26D、Ohio 当前实际登录方式（SSH 别名/密钥），并且知道 U26D 不能直连 Ohio，需经 Mac mini 中转（§2）。
- [ ] 已核对 U26D 生产检出的当前分支/commit 是否仍是 `codex/audit-9fc5044-fixes @ 3c0dad2`（可能已变化，需重新盘点，见 §9 最后一条）——不要假设 §2 的表格永远准确，任何一次接手都应重新跑一次 T0 式盘点（命令见 `deploy/R18_RUNBOOK_CN.md` §1）。
- [ ] 已确认 `~/r14_artifacts/alerts.log` 的告警是否已经有人在看，或需要立即配置 `ATS_NOTIFY_CMD`（§9）。
- [ ] 已确认当天/近期是否有正在跑的 Ohio shadow 会话（`ps aux | grep shadow`、`tmux ls`），避免误杀或双开。
- [ ] 已阅读 `docs/r18/DISPATCH_R18_CN.md` §5 审计要点与 `contracts/ArbExecutorV1_NOTES.md`，理解 ArbExecutorV1 的已知修复历史（F1/F2/F5）与仍未做第三方审计这一事实（§8）。
- [ ] 已阅读 `docs/DECISION_GATE_NOTES_CN.md`，理解 `DECISION_GATE.json` 现状判词与 S1–S3 证据要求的关系（§10）。
- [ ] 如果要推进微实盘：已确认 §8 表格里"仍缺失"的三项（第三方审计、Signer/Submitter 实现、限额书面批准）当前进展，不得假设它们已经就绪。
- [ ] 磁盘水位：U26D `df -h` 确认可用空间（历史记录：34 小时内曾从 74G 降到 59G，见 `T0_STATUS.json`），必要时先处理 BSC 数据增长（§9）。
- [ ] 任何生产 systemd 变更（覆盖单元、`enable --now`、迁移采集器），一律先 diff、先备份、经用户本人确认，参照 `deploy/R18_RUNBOOK_CN.md` 每一步的"回滚"小节；**编码 agent 不能执行 `systemctl enable/start`**（R13-B 硬边界，见 `deploy/systemd/README.md` 顶部）。

---

## 附：文档地图

| 想知道什么 | 去哪看 |
|---|---|
| R18 原始派发任务与审计要点 | `docs/r18/DISPATCH_R18_CN.md` |
| 逐条可执行的部署/止血命令 | `deploy/R18_RUNBOOK_CN.md` |
| systemd 单元与主机对照 | `deploy/systemd/README.md` |
| 2026-09-27 实际盘点结果 | `origin/r18/ops-status` 分支 `reports/r18/20260927/*.md`（本文档大量引用自此，未合并入 main，需要单独 fetch 该分支查看原文） |
| R14–R19 各 PR 做了什么 | `07_IMPLEMENTATION_STATUS_CN.md` 顶部新增的"R14–R19 状态"一节 |
| 决策门现状与 S1–S3 证据要求 | `docs/DECISION_GATE_NOTES_CN.md` |
| Governor 完整设计 | `tools/live/GOVERNOR_NOTES.md` |
| ArbExecutorV1 审计历史 | `contracts/ArbExecutorV1_NOTES.md` |
| 十审的机会侦测路线与成都节点价值测算 | `evidence/audit10/MEV_BOT_十审_d5efcf1_综合审计与机会侦测路线_CN.md` |
