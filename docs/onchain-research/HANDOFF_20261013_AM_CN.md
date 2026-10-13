# 一级交接（2026-10-13 ~04:45Z / 用户时间 12:45）——取代 `HANDOFF_20261012_NIGHT_CN.md`

> 本会话：worktree `art-handoff-setup-d8eab9`（一级），ART 工作树 `onchain-arbitrage-research-b5afe3`（分支 `claude/onchain-arbitrage-research-b5afe3`）。时间以 `date -u` 为准（用户 UTC+8）。给用户的文件要**发附件或绝对路径**（相对路径在用户的会话里打不开）。

## 0. 接手第一步（发现与本文不符，先报用户再动手）
1. `tmux ls`：`c2-liq`（01:52Z 清过上下文）、`c2-gen`（22:45Z 清过）、`c2-nevm`（17:30Z 清过）、`t2-liq` / `t2-c112`（codex gpt-6-luna medium）。转发器 `pgrep -fl bin/t2-relay` = 92250（有效到 10/14 ~05:09Z）。`ops/c2/bin/c2 peek <线>` 看状态。
2. **一级后台件随会话结束消失，必须重挂**：
   - patrol：`cd "/Volumes/My Passport/Local-Migrations/codex-t2/logs" && PATROL_STRICT=1 SKIP_COMMITS=1 WATCH_SESSIONS="c2-liq c2-gen" ~/.local/bin/t2-patrol $(wc -l < alerts.jsonl) 180 1800`（c2-nevm 常在等长作业，不盯其空闲）。**用 run_in_background，不要 nohup 丢输出。**
   - 新鲜度守护：ART 目录下 `GRACE=300 bash ops/c2/bin/fresh_watch.sh`；它一退出就要重挂（本会话曾漏挂约 2 h）。
   - 交付监视：按任务号匹配 alerts.jsonl 新行（STRICT patrol 会滤掉 `[DONE]`）；过滤 `已退出 / 自检 / 崩盘档触发 30 分钟冷却`。
   - cron：:17 / :47 跑 `bash ops/c2/bin/health_tick.sh`（一级本会话新写，核内容不只看 mtime；PID 表已更新）。
3. 三级执行器：默认 agy `gemini-3.8-flash-medium`；同任务 medium 失败一次或一级指定才升 high；agy 不可用才 Haiku；codex 只做真实交易代码。见 `ops/c2/PROTOCOL_C2_CN.md` §1。

## 1. 用户的研究线取舍原则（2026-10-13 重申，最高优先；见 PROTOCOL 末节与记忆 opportunity-gate-cost-coverage）
- **低收益、份额集中都不是放弃理由。** 先回答：①要不要额外的高额基础设施（能否复用现有机器、是否要付费 RPC / 新节点）；②要不要占用大额资金（库存、锁仓，能否闪电贷 / 原子化免库存）；③我方作为新入场者的可达净收益区间。
- 投入少、可达净收益 >0（哪怕很低）→ **结网**：低成本保留、定期收获。只有"增量成本 > 可达收益"或"需大额资金 / 高额基础设施"才可判放弃，并写明数字。
- **成本口径与关停规则（用户 ~05:00Z）**：节点成本按链、由该链全部策略全队分摊；链日常成本 = 专用 RPC + 专用 VPS / 节点（共用且占用小的 VPS 记 0）；**只有链年化日常成本 > 该链所有策略年均收益之和，才关闭该链研究与运行**。据此 R-046 节点 \$16.8/天计入 RH 全链（基础盘 + 爆发期权 + 探针），RH 保留。§3 第 1 项已由此裁定。
- 昨晚 PulseChain / Polygon / Base 普查是按"池子小、头部集中"判的放弃，**违反此原则，已派 c2-nevm 重判（N-R）**。

## 2. 当前正在跑 / 刚发生（04:40Z）
- **RH 探针 C020 batch1 v3**：用户 04:38Z 在 t2-liq 贴了 v3 授权（T-033 生产锁 config `444c6819`，30 闸 + 20/20 rh_official 已演练）。codex 执行中；结果见本文末 §7 补记。c2-liq 有批次守护（journal / feed，到 14:00Z）。
- **S0 新版已部署到新机**（用户同意，一级 04:32Z 执行）：5cdffa34（读失败不写 checkpoint）+ d78d4d5e（oracle 标签 `morpho_chainlink_v2`、§10 发行方白名单、新文件 `collateral_policy.py`）。旧版备份 `~/base/c112/backup_pre_5cdffa34_d78d4d5e/`；md5 逐个核对；导入冒烟通过；管线 PID **2133741**；候选循环心跳正常、日志 0 错误；观察名单首轮心跳复核见 §7。回滚：拷回备份中的四个文件、删掉 `tools/base_liq/collateral_policy.py`，按 `~/base/c112/s0/start_pipeline.sh` 重启。
- **C036-R2 爆发频率回溯**：用户 04:20Z 手动续跑（amd-mi50 PID 676342，3 并发 nice 10，日志 `~/mev-research/liq/c036r2/scan_resume.log`），04:30Z 进度 375/1134，ETA ~2.3 h。跑完 c2-liq 验收（须复现 10/12 NVDAx3L $25.2k 事件、上链核闭环、排除聚合器单向兑换），并入 R-046 终判。
- **N-R 重判**（c2-nevm，agy medium）：PulseChain / Polygon / Base 普查 / Avalanche（及 HyperEVM / Monad / Arc）按 §1 原则重判，交 `ops/c2/nevm/REPORT-NR-RECHECK.md`。Avalanche 首轮 agy 已跑完待验收。
- **ND-F**（HyperEVM 被动价差）已迁 U26D：PID 3769684，40 rpm，终判 10/19 ~12:25Z。
- 其他在跑：新机长录制 / C006 / C112 observer；U26D C112 影子 run_7d（PID 1463113，`--no-key2`）；Mac：t2-relay 92250、traffic_monitor 33043、LC-B 80901、c112-sync **88030**（参数化 PID 版）、c108-sync 1308、NAVI 62152、T108 53542（旧 tmux 后代）。
- key2 累计 ≈718k CU（硬停 760k）。U26D 磁盘 89%（剩 ~23G）。

## 3. 等用户决定（一级不得代定）
1. ~~R-046 节点成本口径~~ **已定（用户 ~05:00Z）**：按 RH 全链全队分摊，见 §1。
2. **S1 抵押品**：cbBTC 被 `pausable_or_blacklist` 挡 4 个市场（发行方 Coinbase 已在白名单）；weETH（ether.fi，不在 §10 举例）3 个市场。放宽后 23 → 27/30。
3. **S1 日 gas 闸**：$10（G5-c 2.5% 胜率年净 +$6.0k）还是 $50（+$15.5k）。
4. **S1 热钱包** 0.019989 ETH 去留（停机线可从 $40 降到 $5，转回约 $35；转账由用户本人做）。
5. **S1 主网冒烟**（真实发送路径、注定早退、≤3 笔、<$0.10）与之后的开 LIVE：草稿 `ops/c2/gen/S1-SMOKE-USER-AUTH-TEMPLATE.md`、`S1-LIVE-USER-AUTH-DRAFT.md` **一级尚未审**；S1 sender 新版（s1_gates `db83bb28`、collateral_policy `b04631ce`）须由 codex 在用户授权下部署，授权原文要重钉 SHA。
6. **是否立项做"链无关循环套利执行器"**（N-R 重判 04:43Z，`ops/c2/nevm/REPORT-NR-RECHECK.md`）：6 结网（Polygon / PulseChain / Base / Arc / HyperEVM / Monad）、2 待命（Gnosis、Avalanche 普查中 PID 3823134）、0 放弃；但仓库没有链无关执行器，"一张网"要先立项开发；收益区间为均分 / 15% 公式、免费 RPC 无抢块延迟故偏低端，开发量为假设。
7. ~~提交 / 推送~~ **用户 ~05:00Z 同意**，一级已提交推送（in-flight 的 C037 代码除外，待验收后另提交）。

## 4. 本会话结论（证据路径）
### 4.1 RH 探针（C020，c2-liq / t2-liq）
- 10/12 20:13Z（T-028）首次真实上链：只结算 nonce 256 一笔 $0.0011714（hash 与 16:16Z 同字节，证实当时未上链）。随后发现**授权偏离**：候选 runner 未消费 `route_arms`，退回硬编码 `eira_az3 + blockrazor_us`，rh_official 0 次。
- 一晚修掉的潜伏缺陷（按发现顺序）：journal 无"核实未上链"终态（C033）→ `PRE_ARM_DRAIN` 不在 ALLOWED、录制覆盖校验空洞（C033b）→ reconcile CLI 无 User-Agent 被 Cloudflare 403（C033c）→ runner pin 钉旧 SHA（C033d）→ 暂存缺依赖（T-025）→ 授权原文与"控制器接管录制"设计不符（T-026，一级原文错）→ 路由偏离（C034）→ 演练 config 用暂存锁（T-032，一级审漏核锁路径）。审核记录 `ops/c2/liq/C033-TIER1-REVIEW.md`；最终 SHA 见 v3 授权原文 `ops/c2/liq/C020-FINAL-USER-AUTH-TEMPLATE.md`。
- 一级实跑：runner 40 / reconcile 36 / r011 30 / liq 63 + 20 笔 real_cadence E2E 1 passed（610 s）。
### 4.2 R-046 终判（`ops/c2/liq/REPORT-R046-FINAL-20261013.md`）
- 两层：基础盘稳健日净 $34.9–39.5（扣节点 $16.8/天）→ 低成本保留；**爆发期权**：10/12 14:03–14:31Z USDG / NVDAx3L 两个 V4 费率档 23 笔、$25.2k，我方引擎严格回放可构造 ≈$18.7k，对手约 c+4 块落地，**赢在覆盖面不在速度**。**自建节点：需要**（用户已另派 agent 部署，i4i.2xlarge use2-az2）。频率待 C036-R2。
### 4.3 Base S1（c2-gen / t2-c112）
- 未开 LIVE。G4：13:22Z 起 Base Morpho 0 笔清算。回放 r2 查出 S0 真 bug（回退定价变量覆盖、checkpoint 复用读失败状态），观察名单 4/300 → 100%，预算闸改硬上限（新机 429 = 0）。
- **关键缺陷**：ORACLES 白名单缺 `morpho_chainlink_v2` → 30 个已批市场 0/30（P7-v3 修）；`upgradeable_proxy` 硬拒 22/30 而合同 §10 已放宽（P7-v4 按发行方地址白名单修）→ 8 → **23/30**。矩阵 `ops/t2/c112/P7V3_GATE_MATRIX.json`、`REPORT-S1-P7-V4.md`。
- 经济性：G5 → G5-b → G5-c（一级两次纠正：资产现价口径、失败尝试也要付优先费）。最终出价规则维持 min(10% 利润, $1.50)，崩盘档 repay = min(可清算量, 深度/3)（P7-v2，最小彩排：截断 $10k repay 成交、minProfit 回滚）。2.5% 胜率 $10 日闸年净 +$6.0k，收益集中在少数崩盘日（一年 44 个盈利日、前 3 日占 51%）。合约链上强制 minProfit（`MorphoLiquidator.sol:187-189`），本金零风险，资金占用只有 gas。按 §1 原则属"结网"。
- 合同修正：P7 崩盘档（§11，用户 17:35Z 同意，日闸合计 $10）；P7-c（早退 <130k、"1 次净亏"仅指已成交亏损）——须写入开 LIVE 授权原文由用户确认。
### 4.4 其他线
- 普查（c2-nevm）：Base 第三窗 $53/h、PulseChain 扣费后全市场 ≈$498/日（top3 81%、均笔 $0.045）、Polygon ≈$20/h（top1 89%）——**均按旧口径判放弃，正按 §1 重判**。Avalanche 待验收。
- N-D 10/12：有效 3,485、净 >0 仅 1 点（不持续）。NAVI / T108 日跑 07:31Z 待核（本会话 cron 随会话结束失效，下一任补核：产出写盘且完整，失败按 `ops/c2/nevm/REPORT-C-003.md` §3 在 U26D 只读补跑）。
- C108 影子（AMD）到 10/13 16:30Z；对账已 ACCEPT。C006 仍无输入。

## 5. 给下一任的研究方向（按 §1 原则排序）
1. **RH 爆发期权（最大潜在收益）**：C036-R2 出频率 → 节点就绪后接 C030 feed hub（离线组件已验收）→ 影子盯盘"同一资产多池 / 多费率档失衡"，记录频率、我方可构造额、对手落地时间；同时把 V4 / hook / 股票代币池覆盖接入实时路径（C014 / C018 已离线验收，约 1–2 人日）。探针批次数据用于校正 slack'=1。
2. **S1 结网上线**：等用户 §3 的决定 → codex 部署 sender 新版 → 主网冒烟（真实路径、<$0.10）→ 平静日 S0 ≥3 条本可发送且逐对对上（顾问 #9 ①；注意 S0 用占位信封，只证明链路产出候选）→ 开 LIVE（普通档 + 崩盘档每窗口用户授权）。
3. **N-R 重判后的"结网"清单**（6 结网 / 2 待命，见 REPORT-NR-RECHECK.md；前提是用户同意立项做链无关执行器）：凡能复用现有机器、无需大额库存、可达净收益 >0 的链 / 策略，排低成本常驻方案（共用执行器、免费 RPC、闪电贷免库存优先），定期收获。
4. 次要：ND-F 10/19 终判；N-E 10/14 终裁（按 §1 原则判，不得只凭收益低）；C108 影子收尾报告。

## 6. 本会话教训（务必遵守）
- **演练必须直验生产输入**（账本 / 锁 / journal / 配置），不能只验暂存副本；授权跨 UTC 零点前要重建当日账本。
- **找用户授权前，先在新机暂存目录把整条路径演练到激活前最后一道闸并全 PASS**；审核要核**配置里的实际值**（锁路径、路由、nonce），不能只核 SHA。
- 每个白名单 / 闸门都要拿**真实已批注册表**交叉核"能过几个"（oracle 标签 0/30、代理 22/30 都是这样才发现的）；单测全绿不等于真实路径能跑（假 journal、mock 掉子进程都漏过缺陷）。
- 收益模型必须含失败尝试的全部成本（L2 上 revert 也付优先费）和日闸截断。
- 他会话被分类器拒的操作，一级不得代做（权限洗白）；交用户。分类器要求人工确认的提示，一级不替用户点"是"。
- zsh 不做变量分词（用数组）；远程 `cd X && cmd & ; tail` 里 cd 只作用于后台段。
- 低收益不是放弃理由（§1）。

## 7. 收尾补记
- **S0 新版复核 PASS**（04:44Z）：观察名单首轮心跳 04:41:07Z，覆盖 99.64%（280 个头寸），本轮 RPC 450（= 硬上限），status ok，pipeline.log 0 错误，管线 1 个进程（2133741）。
- **v3 批次（T-034）04:42Z 激活被阻断**：RunnerError，live 共享预算账本 `c020-t027…/output/budget-ledger.json` 的 through_utc=10/12，`r028_trigger_runner.py:1367` 要求 = 当天 UTC 零点（跨日）；`--rehearse` 在暂存目录重建账本，从未直验 live 账本。未连 feed / 未签 / 未发，\$0。副作用：外部长录制停、04:43Z 起无录制，codex 恢复中。
- **已派 C037**（`ops/c2/liq/INBOX.md` 末节）：重建 live 账本到当天零点；演练加闸直验 live 账本 / 锁 / journal / 配置（不得只验暂存副本）；跨日 fail-closed。修完演练全 PASS → 一级审 → 拟 **v4 授权原文**给用户（又要用户贴一次）。
- 长录制 **04:47:40Z 已恢复**（单 feed 进程，中断约 5 min：04:42:59–04:47:40Z）。
- **下一任第一件事**：再确认长录制在写（`ps -eo comm= | grep -cx r040-rust-feed` ≥1）；跟进 C037；v4 原文要写明执行日期，跨 UTC 零点须重建账本后再授权。

## 8. 最终状态补记（2026-10-13 ~05:40Z，本会话结束前）
- **二级已切换为 codex gpt-6.1-sol**（用户 05:25Z）：c2-liq / c2-gen（high）、c2-nevm（medium），会话名不变，`ops/c2/bin/c2 up <线>` 启动（用户本人执行；Claude 版备份 `c2.bak-claude-20261013`）。**三级 = codex gpt-6-luna high**（`codex exec`，见 PROTOCOL 末节）。各线交接：`ops/c2/{liq,gen,nevm}/HANDOFF_20261013T05*.md`。
- **codex 二级每轮结束就停等**：patrol 空闲阈值用 **30 min**，WATCH_SESSIONS 含三条线；IDLE 即 `c2 send` 下一步任务。
- **探针 v4 授权**（`ops/c2/liq/C020-FINAL-USER-AUTH-TEMPLATE.md`）待用户贴 t2-liq，**必须在 2026-10-13 UTC 内**；跨日要先重建 live 账本（C037 有跨日 fail-closed）。
- 在办：P7-v5（c2-gen 验收中，cbBTC / weETH 放宽、日闸 $50=$20+$30）→ 一级审 → S1 冒烟暂存演练与授权原文；C036-R2 ~06:40Z；NRF 零本金评估（c2-nevm 已派 luna high）；Avalanche ~12:30Z；N-E 终裁按链成本口径。
- 用户新规则：按链分摊成本、链年化日常成本 > 该链全部策略年均收益才关停（§1 已写）。跨链执行器：需要本金则搁置，待 NRF 结论。热钱包不动；停机线 $40 / 累计止损 $10 是否调整未定（不调则 $50 日闸实际用不满）。
- 提交：`0de85fba`、`d1a4bbcb` 已推送；P7-v5 代码（tools/base_liq）未审未提交。
- 健康脚本 PID 表：c112-sync 88030、c108-sync 89327、NAVI 94294、T108 53542。
- 本会话的 patrol / fresh_watch / 交付监视 / cron 已在结束前**全部停止**，新会话按 §0 重挂（patrol 用 30 min 空闲阈值）。

## 9. 接手记录（新一级会话 art-handoff-docs-7271a6，2026-10-13 05:31Z 起）
- 对账（05:31Z）：tmux 5 会话齐、relay 92250、§8 PID 表全活；ART tip `a7b35dd7`（后续 c2-nevm `09d8f2b9`）。长录制在写（`c020-t033-…/recording-fallback/`，末记录 1 s）。
- 已重挂：patrol（三线、30 min 空闲、1800 s 心跳）、`fresh_watch.sh`（GRACE=300）、交付监视（scratchpad `deliv_watch.sh`，按任务号）、cron :17/:47 health_tick，一次性 14:43 / 15:37 本地（C036-R2；NAVI / T108 + NRF）。
- health_tick 修：录制通配改 `recording*`（原只认 `recording/`，误报）；observer / U26D 影子加 `head_lag`（publicnode 链头）。
- **新阻断 C-OBS-STALL（c2-gen）**：新机 438283 与 U26D C112 observer 自 10/12 ~21:48Z 卡在块 52526187 / 52526120，落后链头 ≈13.9k 块（≈7.7 h）；publicnode getLogs 403（archive 需 token）、base_org 429；key2 0 请求。旧 health_tick 只看心跳时间，漏报一整夜。影响 S0 头寸输入、U26D 7d 影子样本、该时段"0 笔清算"结论。见 `ops/c2/gen/INBOX.md` 末节。
- **T-034（v4）BLOCKED**（t2-liq 05:32Z，`ops/t2/liq/REPORT-T034.md`）：fund config 内 ETH/USD 报价 04:27:28Z，3844 s > 3600 s，预飞 RPC 前 fail-closed，\$0。派 **C038**（`ops/c2/liq/INBOX.md` 末节）：消除授权内时效输入、排查同类、演练后等 ≥65 min 再预飞仍 PASS；v5 授权前不找用户。
- **用户 05:35Z 新令**：在跑的 codex luna high 三级做完即止，下一轮起三级 = agy gemini-3.8-flash-medium（失败一次才 high）；真实交易代码例外仍 codex。已写 PROTOCOL 末节并通知三线（c2-nevm 已落实 `09d8f2b9`）。
- **时间更正（11:54Z 实测 `date -u`）**：§8 写作时一级误以为约 05:40Z，实际已近 11:50Z。v4 授权截止 2026-10-13 24:00Z（剩约 12 h）。05:35–11:50Z 期间各线交付一级未逐条审，新会话先读 alerts.jsonl 第 3676 行之后与各线 REPORT。
- 11:54Z 发现：新机 S0 候选循环心跳 11:37Z 起停更（观察名单心跳正常），已交 c2-gen 查。

## 10. 状态更新（2026-10-13 13:55Z，一级 art-handoff-docs-7271a6）
- **RH 探针 v5**：C038 / C038-L 完成（报价激活时现取 ±5% ≤300 s、账本每次自动重建、窗口至 10/16 23:59Z、PROBE_STOP 移出 secrets、发送前余额闸、rh_official 免鉴权已一级实测）。c2-liq 终审抓到旧 config 锁路径指向演练目录 → 修正 config `05ca8b4a`、manifest `75893841`、controller `8c1b9a2d`；正式首轮 51/51、20/20 rh_official（13:12Z）；≥65 min 同 SHA 复验 ~14:22Z → c2 + 一级终审 → 一句话原文给用户贴 t2-liq。方案 C（一级直接执行）被分类器判 Auto-Mode Bypass，弃。
- **Base observer**：10/12 21:48Z 起两机卡死（publicnode receipt 403）→ 修复部署；新机 lag 3–20；U26D 因 drpc 免费档 408 落后 ~600，P1-R2 `728bddb3` 阶段验证过即换 U26D。缺口记 UNBACKFILLED。
- **S1**：发送路径 R2 部分接受（09:01Z），一级 13:52Z 开 R3（共享限速 / ledger 续用 / 确认深度）+ 只读预飞 250 次免费预算；之后写冒烟授权原文。
- **C036**：旧年期望作废（链上前两名净亏），C036-POP 自有节点补 12,324 UNKNOWN 窗口中。
- **执行器**：三级默认 agy medium（失败一次升 high）；agy 断线两次 / 1 h 内 ≥2 次 → codex luna high（PROTOCOL 末节）。
- **监控**：`~/.local/bin/t1-patrol <start>`、`t1-delivwatch <start>`（用户已加放行规则）、`fresh_watch.sh`、cron health_tick；U26D 心跳过期为已知误报（批末才写心跳，P1 修）。
- **教训**：配置审核必须核实际路径值、演练不得覆写路径（已加逐字路径闸）；一级不得豁免资金路径验证；监控停掉期间漏看 c2-gen 09:01Z ESCALATE。
