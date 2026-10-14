# 一级交接 T1C（2026-10-14 ~11:15Z）——取代 HANDOFF_20261014_T1B_CN.md

> 交出方：一级会话 `mev-bot-handoff-execution-4ff336`（Opus 5.5）。ART 工作树 `onchain-arbitrage-research-b5afe3`。执行依据仍是 `ADVISOR_DIRECTIVE_20261014_CN.md` 第二部分；用户决定全部在 `ops/c2/PROTOCOL_C2_CN.md` 末三节。时间一律 `date -u`。本文只写到 11:15Z 已核实的状态；之后的以 alerts.jsonl / 各线 TASKS 为准。

## 0. 接手第一步（发现不符先报用户）
1. 对账：`tmux ls`（c2-liq / c2-gen / c2-nevm = codex gpt-6.1-sol；t2-c112 / t2-liq = codex luna）；转发器 `pgrep -fl bin/t2-relay`（92250）；ART tip。
2. 重挂监控（随会话消失）：
   - patrol：`PATROL_STRICT=1 SKIP_COMMITS=1 WATCH_SESSIONS="c2-liq c2-gen" ~/.local/bin/t2-patrol <alerts 当前行数> 60 1800`（c2-nevm 待命，常报 IDLE，故排除）。**每次触发后立刻重挂；起始行用 `wc -l` 实测，别填未来行号。**
   - t2-c112 不在 patrol 覆盖内（env = c112）：用户贴授权后需单独监视到收尾（先等 pane 出现 "esc to inter"，再等 env c112 告警或连续 4 次空闲）。
   - ART 下 `GRACE=1500 bash ops/c2/bin/fresh_watch.sh`；cron :17 / :47 跑 `bash ops/c2/bin/health_tick.sh`。
3. 二级（codex gpt-6.1-sol）常见故障：①"model at capacity"中断 → 发一句"继续执行上一条一级指令"；②执行器交付后**不会自己醒来验收** → 空闲 >30 min 要主动叫醒；③爱把只读任务派给 codex luna → 见 §3 执行器规则。

## 1. 用户今日决定（原话均已入 PROTOCOL）
- B.0-2 / 3 / 5 / 6 同意；P7 维持无名义上限。B.0-1（Base LIVE 信封）、B.0-4（RH 节点规则 + V2 信封）仍待一级出原文。
- RH：(a) 同意改录制程序（一级优先用节点中继 9642，零改动）；(b) 同意 feed 快速重连（首败 30 s 一次、之后 ≥300 s、每小时硬 6 / 软 4、4xx 永久停）——实现第二轮部分通过，**尚未部署**。
- 自建节点内网端点（仅实盘机 172.31.17.139 可达）：HTTP `http://172.31.20.134:8547`、WS `:8548`、feed 中继 `:9642`。用户："可试 V2 双腿实盘或一切需节点的实验"。
- dRPC：用户已升**付费**，预存 \$10（=提供商侧硬顶），**未设提供商日上限 → 本地闸是唯一日上限**：日 ≤1.9M CU 且 ≤\$0.57、月 ≤\$17、50% / 80% 告警、余额 <\$2 停付费轨。key 文件：新机 `~/.secrets/drpc_base_free_url`（0600，整条 URL 含 key，只按路径读，禁打印 / 进 argv）。
- 测距：用户选"顾问写指令、外部 agent 执行、用户开机器"。顾问回复 `ADVISOR_REPLY_20261014_LATENCY_CN.md` §4；输入包已备 `/Volumes/My Passport/Local-Migrations/onchain-research-data/rh-latency-ext-inputs-20261014/`（见其中 `EXTERNAL-HANDOFF-TIER1-20261014.md`）；机器 = us-east-2 t4g.nano，≤4 h。**用户尚未开机。**

## 2. 当前状态（11:15Z）
**Base（第一优先）**
- S1 冒烟：**0 笔上链、\$0**。R4–R8 五轮都在签名前停（预算 52 不足 / work_dir 指 R3 / pinned 块必须相等 + 陈旧信号 / HTTP 间隔 <1 s + 签时滞后 6 块 / 预飞仍用陈旧模板信号）。每轮均为真缺陷、均 fail-closed。**R9 在做**：预飞也自取 signal；一级已裁两题（①冒烟校验复用已批 exact 地址发行方白名单函数 ≤10 行；②82 为签名时刻硬闸，启动需 ≥142、dry-run 后 ≥164 才出原文）。**新硬规矩：出原文前必须在新机真实 stage 用冻结命令只读跑全路径到签名前一步并全 PASS**（R5 账本现 73/300）。目标 12:00Z；出原文 → 一级终审（逐句 diff 上一版、核提交与 sender SHA）→ 生成单行粘贴文件放一级 worktree → 用户在 t2-c112 贴。
- R8 版本冲突已解：唯一 2fcfc956 / sender 5917a293；2250ae1c SUPERSEDED（`ops/c2/gen/S1-SMOKE-R8-FINAL-VERSION-LOCK.json`）。
- observer：**当前停机**（新机最后 4160360 因 keyed 429 1.37% 停）；免费 key 在链头能把 lag 从 76 压回 61，但限流。已授权"付费 key 从链头 −20 重启 + gap C"，付费计费闸代码 luna high 在做（11:25Z 目标）。U26D 备份 observer 在跑，lag ~300。跳过区间均记 gaps（UNOBSERVED_RESYNC_20261014 / STOPPED_20261014 / B / C），未删任何文件。
- S0：页进度修复已上线（3696337 起），报价恢复；候选 0（平静市 + observer 缺）。
- G2 合约独立复核部分接受：LIVE 前必修 F-R1（sender 独立校验 pool = factory 地址）、F-R2（中间币白名单 + 收尾逐资产核），与 B.0-2 参数改动同批，**冒烟收尾后**才派 t2-c112。F-R3 代理升级风险写进 LIVE 信封。
- G1②（10/08 崩盘日回放）R2 部分收口：缺历史输入（state 406 条全 STATE_MISS），不是资格 PASS。G3 四表：部分 / 退出路径在做；预清算 PARTIAL；SVR/OEV 全 UNKNOWN。
- Denim（200 ms 规范块取代 Flashblocks）主网"计划 11 月"，已登记迁移待办。

**RH（第二优先）**
- 归因已更正（研究史 + 顾问）：排序器在 AWS Ohio、长连接 2 ms，用户比过 az1–3；80–100 ms 是出块窗口 + 广播，人人相同。真差距 = "feed 到手 → 到达排序器"：车队 9–20 ms（泊松推断）vs 我方 ~32 ms。"对手 8 ms"已撤回（M1，泊松推断不可复现）；0x62fc ~60% 紧邻触发 = 疑似排序前可见性（我们进不去）。多区域测距不做。RH 可赢路径 = 存活 ≥2 块与车队未覆盖路线（三腿 / 股票代币 / 已建模 hook）。
- 录制：06:51Z 旧长录制因自身 2 GB 上限停（非封禁）；07:23Z 起双录制（官方直连 4015179 + 节点中继 4015257）。旧录制 runtime 持续 ~0.62 vCPU、spilled 91.5 万条 ⇒ 积压很可能是实盘机 t4g.medium 上读取端 CPU 瓶颈（L-B 在核）。今日官方 feed 断连 4 次（各 ~5 min，均无 403）。
- 节点今日实际只用于 9642 中继录制；**配对影子 A/B 仍未跑起来**（LA 修编译后预算测试 / economic_executable UNKNOWN）。V2 NOT_READY。节点规则：10/15 12Z 检查点、10/16 02Z 请顾问、10/16 04Z 裁决（不延期）。
- B.8 三腿：4 条路线；route01 历史 fork 借 → 两 V4（含 C018）→ V3 → 全还款机制已独立复核；route03 毛增 ~0.0000131 ETH（非净）；route04 三腿走通、高利润门限触发回滚；全费用日净 UNKNOWN。目标 10/15 18Z 路线表，10/21 闸门。
- M2 / M4 / L-B / B8 第二轮、L-C 新状态机、V2 L-D 在 10:23Z 派出（18 min 短单，10:41Z 已到期，待 c2-liq 验收）。

**其他**：N-E 终裁收口（年净 UNKNOWN，待命）；待命登记表 23 条（`STANDBY_REGISTER_20261014_CN.md`）；口径修正 `CORRECTIONS_20261014_CN.md`（含 5/40、8 ms 撤回、Ohio 更正）；链机制表 `CHAIN_MECHANISMS_20261014_CN.md`。

## 3. 执行器规则（11:09Z 已向两线重申）
写码 / 测试 / 只读审查 / 诊断 → **agy gemini-3.8-flash-medium**（失败一次升 high）；codex luna high **只**用于签名 / 发送 / nonce / 部署 / 计费闸代码。每单 TASKS 写明执行器与"为何不是 agy"。各线同时 ≥4 个三级在跑，空槽 >10 min 视为事故。三级今日违反"不删除"7 次（V001–V007，均为自建临时 / 报告文件，未见生产数据删除）——spec 首段必带防删、禁宽 ps / cmdline、唯一新目录条款。

## 4. 两本账（截至 11:15Z）
- 链上 gas：RH PROBE-LITE 61 笔 ≈ \$0.066；Base S1 \$0；RH V2 \$0。
- 云 / RPC：RH 节点 ~\$16.8/天；实盘机 ~\$0.81/天；dRPC 付费预存 \$10（今日已用 UNKNOWN，c2-gen 每日 00:05Z 记账）；家庭节点电费 UNKNOWN。

## 5. 待用户
1. R9 原文出来后在 t2-c112 贴（只有新机真实只读全路径 dry-run 全 PASS 才会出）。
2. 轮换 AMD 上那个 tunnel 凭据（V006：执行器宽 ps 看到命令行凭据），改文件 / 环境变量引用。
3. 测距：开 us-east-2 t4g.nano，交外部 agent（顾问 §4 + 输入包）。
4. B.0-1 Base LIVE 信封原文（一级待冒烟实测失败成本后出）；B.0-4 节点规则确认 + V2 信封（V2 就绪后出）。

## 6. 下一任按序
1. 盯 R9：审 dry-run 逐步原始输出与余量 → 终审原文 → 粘贴文件 → 用户贴 → 单独监视 t2-c112 到收尾 → 报笔数 / tx / gasUsed / 费用 / 余额差；用实测早退成本算 minProfit = max(\$0.50, 20×) → 出 B.0-1 LIVE 信封原文（含 F-R3）。
2. observer 付费重启 10 min 验收；之后 30 min / 2 h 趋势；核日 CU 用量与本地闸。
3. RH：催 c2-liq 验收 10:41Z 那批并保持 ≥4 个 agy；**优先让节点配对影子 A/B 跑起来**（节点今日几乎闲置，用户要求让节点"花得值"）；10/15 12Z 检查点。
4. 上下文 ≥60% 即写下一份交接。

## 7. 补记（2026-10-14T11:19Z，本会话关闭前）——下一任以此为准
- **顾问纠偏** `ADVISOR_REPLY_20261014_T1C_CN.md` 已出；用户对冲突两项已决（见 PROTOCOL 末节）：节点按顾问（10/15 12Z 无 A/B 数据即提议提前关）；执行器按"能改变闸门的立即派、上限 4、无下限"。**§3 的"≥4 / 空槽事故"与 §6.3"优先让配对 A/B 跑起来"作废。**
- **S1**：R9 是 harness 最后机会；11:15Z t2-c112 第二次独立预审仍 [BLOCKED]（"当前快照不能证明完整共享签前准备"，sender a34a0fda…），在修。若 R9 / R10 仍在签名前因 harness 失败 → 改 ≤150 行独立冒烟发送器（顾问 §3；c2-gen 已在并行起草、备而不用）。出原文前必须新机真实只读全路径 dry-run 全 PASS；用户要求"R9 出来告诉我"。
- **observer**：11:18Z 仍停机（新机 lag ~2290，HB age 4538 s）；付费 dRPC 版计费闸代码在做，c2-gen 有一级授权（链头 −20 重启 + gap C + 10 min 验收）。U26D 备份在跑。
- **G1②** 改用 Morpho API 重建 10/08 前 20 大清算做逐对比较，不烧付费 CU；dRPC CU 进 health_tick 一级告警。
- health_tick 的 recording 行 last_record_age 读数异常（只认到 relay 文件且字段不对）是已知误报，双录制实际在写（c2-liq 07:34Z 已定位为 glob / 字段问题，未修）。
- **本会话已关闭的后台件**（下一任需重建）：t1-patrol / t2-patrol、t1-delivwatch、fresh_watch、t2-c112 专用监视、cron（health_tick :17/:47、10/15 12:07Z 节点检查点一次性提醒）。c2 / t2 tmux 会话、转发器 92250、各线执行器与生产进程**均未动**。
- **转发器 t2-relay**：原 92250 于 05:09Z 到预设截止自然退出、无人重挂（这正是下午二级"执行器交付后不自醒"的主因）。一级 2026-10-14T11:20Z 重启为 **PID 89640**（nohup 脱离会话），起始行 4680，截止 **2026-10-21T11:20Z**；下一任对账时核 `pgrep -fl bin/t2-relay`，到期前续挂。
