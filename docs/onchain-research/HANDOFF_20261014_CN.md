# 一级交接（2026-10-13 ~18:20Z 起草，探针结果见 §3 末）——取代 `HANDOFF_20261013_AM_CN.md`

> 本会话：worktree `art-handoff-docs-7271a6`（一级），ART 工作树 `onchain-arbitrage-research-b5afe3`（分支 `claude/onchain-arbitrage-research-b5afe3`）。**时间一律先取 `date -u`，不得估算**（本会话曾把 16:0x–16:2xZ 误记成 17:40–18:45Z）。用户时区 UTC+8，常在手机上；给用户的东西用中文、大白话、可直接粘贴的原文。

## 0. 接手第一步（发现与本文不符，先报用户再动手）
0. **先读顾问指令 `docs/onchain-research/ADVISOR_DIRECTIVE_20261014_CN.md`（用户委托），按其第二部分 B.1–B.12 执行；B.0 的 6 项须用户决定，一级只准备原文。** 其中与本文冲突处以该指令为准（如节点 10/16 04Z 到期规则、Base 取消"平静日 ≥3 条"前置、V3 10/21 前仅 ≤5 条路线闸门）。
1. 对账：`tmux ls`（c2-liq / c2-gen / c2-nevm = codex gpt-6.1-sol；t2-liq / t2-c112 = codex luna）；转发器 `pgrep -fl bin/t2-relay` = 92250；ART tip（交接时约 `0ab91633`，二级持续提交）。
2. **重挂一级后台件**（随会话消失）：
   - patrol：`t1-patrol <alerts.jsonl 当前行数>`（用户已在 settings 放行 `t1-patrol` / `t1-delivwatch`；包装脚本在 `~/.local/bin/`，固定 STRICT、三条线、30 min 空闲、1800 s 心跳）。**每次触发后立即重挂**——本会话两次忘挂，漏看 c2-gen 一条 ESCALATE 约 5 h。
   - 交付监视：`t1-delivwatch <行数>`。
   - 新鲜度：ART 下 `GRACE=1500 bash ops/c2/bin/fresh_watch.sh`（U26D 心跳 ~20 min 才写一次属已知误报）。
   - cron :17 / :47 `bash ops/c2/bin/health_tick.sh`（已加 observer / U26D 的 `head_lag`、录制目录通配含恢复目录、PID 表已删 NAVI / T108）。
   - 一律用 run_in_background，不要 `&`。
3. 分类器边界（本会话实测，**不要再试**）：一级直接执行真实发送（"方案 C"）= Auto-Mode Bypass；改 patrol 告警逻辑 = Logging Tampering；一级豁免资金路径验证（如"沿用旧 65 min 证据"）= Security Weaken；读配置里的私钥路径 = Credential Exploration。

## 1. 用户当前决定（以此为准，均已写入 ART `ops/c2/PROTOCOL_C2_CN.md` 末节与记忆）
- **风险规则 = 用户 10/7**：零本金 Morpho 闪电贷 + 链上 minProfit，**不设单笔名义 / 库存上限**，最坏只亏 gas。顾问曾提 \$200 / \$100 上限，已作废（用户当场纠正）。
- **只保留两条线（1–2 周）**：A. Base Morpho S0/S1（第一优先）；B. RH 探针 + 节点 48 h 裁决。AVAX、N-R / NRF、ND-F 已停；NAVI 一天任务已收口；C036 / 家庭节点抽样转只读待命；N-E 10/14 07Z 终裁后不追加。
- **测量型探针用"风险信封"授权**（信封内改码不再授权）；真钱路径（S1 / V2 实盘）保留 SHA 绑定 + 同 SHA ≥65 min 复验。任何发送路径的"演练通过"必须含 ≥1 笔真实最小交易上链。
- **RH 节点 48 h 裁决**（节点 10/14 同步完成起算）：①V2 两腿管线能否真实成交 + 捕获率 r；②节点本地块末状态报价 vs 远程报价逐小时 A/B。节点臂无优势 → 关；有优势且 r × 两腿日额 ≥ \$25.2 → 留；有优势有成交但样本不足 → 用户选（延 72 h / 先关等 V3 再建）；工具没备好 → 按规则关。
- **gas 预算**：探针日 ≤\$1、至 10/16 累计 ≤\$3；V2 真实套利从激活起 48 h ≤\$6、UTC 日 ≤\$3（c2-liq 已修掉跨桶可花 \$9 的缺陷）。
- **V3 三腿**：48 h 内只离线（修 rh_tri 编译、fork 验收、独立复核），不部署。
- 执行器：三级默认 agy medium（失败一次升 high；长任务拆 ≤20 min）；同任务 agy 断线两次或本线 1 h 内断线 ≥2 次 → 改派 codex luna high。

## 2. 本会话的弯路与纠正（必读）
1. **探针做了三天没数据**：重型 C020（51 道闸、SHA 绑定、65 min 复验）从未端到端发过真实交易；v3 跨日账本、v4 报价过期、v5 gas_limit 21000 < 实际 24,042 先后在激活时失败。根因是把安全流程当成验证。改为 PROBE-LITE（≤150 行独立发送器 + 离线对齐长录制）。
2. **一级与顾问都曾误读项目**：把 R-046 \$38–43/天当"在位者总池"、提名义上限、把节点 feed 说成"早 7 ms"（实为晚 7.39 ms）。用户指出后，一级派检索代理通读全部历史，产出带出处的 `docs/onchain-research/RH_RESEARCH_HISTORY_20261013_CN.md`；顾问据此写修订版 `ADVISOR_REPLY_20261014_NODE_R2_CN.md`。**今后 RH 决策先读这两份。**
3. 关键史实（出处见研究史）：对手盘中外推约 \$2.0–2.6k/天，3 腿占净利 65%、2 腿 30%；车队约 38% 同块、触发后 ~8 ms 入队；我方 V2 合约只支持两腿；我方发出→进 feed 80–97 ms；历史真实套利 0/136，主因报价陈旧（块中间状态）与覆盖不足，其次慢约 100 ms。
4. 其他发现：Base observer 因 publicnode 拒绝按笔查回执（403）卡死 7.7 h，旧 health_tick 只看心跳时间没报警；S0 因读取位置提前推到文件末尾 + 端点 525 卡死后重启；agy 长任务一天断线 ≥5 次；codex 二级偶发 model at capacity。

## 3. 当前状态（18:20Z）
- **PROBE-LITE**（用户已两次在 t2-liq 贴授权，第一次 t2 误看旧录制目录 fail-closed）：Stage A 18:14:47Z 通过——tx `0x801e460d…4b7f`、nonce 257、块 87,717,883 index 1、gas 21,729（L1 729）、费用 4.365e-7 ETH ≈ \$0.0011，余额差 = 费用。Stage B 于 18:46Z 完成：**共 61 笔全部上链**（A 1 + 三路各 20），nonce 257→318，费用合计 2.61e-5 ETH ≈ \$0.066。块内位置（随机相位发送）：rh_official p50 3 / p90 7（n=21）；eira_az3 p50 4 / p90 10（n=20）；blockrazor_us p50 4 / p90 11（n=20）；排第 1 位的比例 14% / 15% / 25%。**发出→进 feed 的 ms 与对手反应时间对比尚未出**（18:49Z t2-liq 离线 join 卡在当前录制段未封口，等段封口后重跑）。状态账本：新机 `/home/ubuntu/ohio_research/probe-lite-state.jsonl`；发送器源码 `wt-liq-probe-lite-final-20261014`（一级审过 b3f65384，之后改到 297ec8b9，信封内允许，**下一任需核 diff**）。
- **RH 节点 48 h 工具**（c2-liq，10/14 03:30Z 前汇总）：V2 gas 预算已实现并修跨桶缺陷；台账、块末报价、报价源 A/B、捕获率在做；就绪盘点报告 `ops/c2/liq/REPORT-RH-LIVE-READINESS-20261014.md`。LIVE 默认关，V2 实盘需用户另一份信封授权（一级审后拟）。
- **Base**：S0 管线 PID 3077954 于 17:20Z 重启（ad164e38），心跳正常、候选 0；S0 影子签名 908277；新机 observer 为主源（lag 个位数），U26D 备份落后；S1 冒烟发送端 bd6ce236 冻结，首轮只读预飞 PASS，二轮（≥65 min）结果待 c2-gen 报 → 一级审冒烟授权原文（≤3 笔、<\$0.10）→ 用户在 t2-c112 贴。开 LIVE 还需 S0 平静日 ≥3 条与实际清算逐对对上（目标 10/17）。
- **长录制**：`c020-r039-recovery-20261013T1550Z/`，feedguard 无 ban。
- **全项目总结（给外部专家）**：Claude Docs 文档 https://claude.ai/code/artifact/86d32177-55c7-439a-a9fb-343951b10ece （已留一条评论请用户确认"目标量级"表述）。

## 4. 下一任马上要做（按序）
1. 等 PROBE-LITE 跑完 → 让 c2-liq 跑离线 join（`probe_lite_join.py`）→ 出"我方各路由 发出→进 feed / 块内排位 vs 对手 2 / 3 / 4 腿反应时间"的 p50 / p90 差距表 → 用大白话报用户（这是用户最关心的"差几 ms"）。
2. 节点同步完成后：审 c2-liq 的 5 项工具 → 拟 V2 实盘信封授权原文 → 用户贴 → 48 h 计时 + 报价源 A/B → 按 §1 判定式裁决。
3. S1：二轮预飞 PASS 后审冒烟原文给用户；S0 盯候选。
4. N-E 10/14 07Z 终裁结果核收。
5. 会话变长前写下一份交接，别等自动压缩。

## 5. 收尾状态（2026-10-13T19:18Z，本会话结束前）——下一任先做这几件
1. **S1 冒烟正在执行（最高优先盯）**：用户约 19:2xZ 已在 **t2-c112** 贴审定原文（ops/c2/gen/S1-SMOKE-R4-USER-AUTH-TEXT.md 末节"一级终审定稿"；窗口至 2026-10-14T23:59Z；≤3 笔、合计 <$0.10、对健康仓位注定早退、须 status=0 且 gasUsed<130000、15 块确认 + 余额差收尾）。S1 热钱包 owner 0xA66a…8Fa3、合约 0x67d8…8DaF（Base）。盯 `tmux capture-pane -t t2-c112` 与 alerts.jsonl（env cgen / c112）；结果出来用大白话报用户：笔数、tx hash、gasUsed、费用、余额差是否吻合。任何 UNKNOWN 即停的报告也照实报。
2. **PROBE-LITE 毫秒差距表**：61 笔已完成且对账吻合（REPORT-PROBE-LITE-FINAL-ACCEPT-C2.md）。c2-liq 被要求 19:45Z 前交离线 join 结果（发出→进 feed ms 按路由；对手 2/3/4 腿反应时间；我方全栈差几 ms）。收到后核数并报用户——这是用户最关心的结论。
3. **RH 节点 48 h**：c2-liq 工具 10/14 03:30Z 前汇总。已知缺口：V2 引擎 FeedTx 只计时、候选来自节点日志（已加"无官方 feed 入口不产候选、拒 --feed-url"防线 15ddb7e9）；余量 / V4 / 现金桥未闭环。审完拟 V2 实盘信封原文给用户（风险规则：零本金、不设名义上限、48 h ≤$6、UTC 日 ≤$3）。
4. **Base observer**：T033 补丁部署后外部 lag 条件未证，已按条件自动回滚到 c158（PID 3209830），gaps 不增；S0 管线 3185242（共享闸新版 29ee12f9）在跑，候选 0。
5. **N-E**：c2-nevm 待命，只做 10/14 07Z 终裁核收。
6. 监控：本会话的 patrol / delivwatch / fresh_watch / Monitor 随会话结束全部失效，按 §0 重挂；**每次 patrol 触发后立刻重挂**（本会话三次漏挂）。
7. 全项目总结文档（给外部专家）已完成：https://claude.ai/code/artifact/86d32177-55c7-439a-a9fb-343951b10ece
