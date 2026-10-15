# 一级交接 T1F（2026-10-15 16:20Z 定稿）——接 T1E

> 交出方：一级会话（Opus 5.5，工作树 `art-handoff-573524`，10/15 09:13Z 接 T1E）。ART 工作树仍是 `onchain-arbitrage-research-b5afe3`。时间一律 `date -u`。本文只写已核实状态；之后以 alerts.jsonl / 各线 INBOX 末节 / REPORT 为准。
> **先读 §1（用户决定）、§4（工作模式教训）**，再按 §0 对账重挂。全程中文汇报（用户已两次因英文发火）。

## 0. 接手第一步
1. 对账：`tmux ls`（c2-liq / c2-gen / c2-nevm / t2-c112 / t2-liq）；`pgrep -fl bin/t2-relay`（89640）；ART tip（交接时 0d5abf6bf + 本交接提交）；`wc -l` alerts.jsonl（交接时 6,008 行，新监控从此起）。
2. 重挂监控（脚本均在 ART `ops/c2/bin/`，本会话 cron 随会话消失）：
   - `zsh ops/c2/bin/patrol-wrap.sh <起始行>`（c2-liq/c2-gen 告警，退出即重挂）
   - `zsh ops/c2/bin/t1-watch.sh <起始行> 3600 0`（t2-liq 全量、t2-c112 资金/阻断）
   - `SKIP_FEED=1 GRACE=60 bash ops/c2/bin/fresh_watch_noc112.sh`；`zsh ops/c2/bin/quota-watch.sh 85`
   - cron：health_tick :17/:47（`bash ops/c2/bin/health_tick.sh`）。G1 已判定，原 10/16 12Z G1 截止提醒已取消。
3. 给 c2 发消息用 `zsh ops/c2/bin/c2 send <liq|gen> "<≤600 字单行>"`；长内容写进 `ops/c2/<线>/INBOX.md` 末节再短消息指路。

## 1. 用户本会话决定（原话，UTC）
- 09:39Z："G1 低优先继续补样本到 20 个（含至少 5 个重块），不挤占慢速线，10/16 12Z 按真实测速结果判。"
- ~10:15Z："我的意见是rh暂时不收窄，你按你更严谨的审查看看快线市场有多少容量？评估我们是否有资格可以参与竞争。"
- 多次在 t2-liq 本人贴 T148/T154/T178-179/T192/T197 窄修授权，15:4xZ 本人贴 **RH CREATE 部署同意原文**（consent bd62c8ed 文本）。
- Base observer 付费试跑三次本人批准（8dfa→8f129bf1→d1539e4c→0953b7b7，每次单次、已用尽）。
- 14:4xZ："Base 观察程序走方案 C：平时不逐块核对，只在出现清算候选、签名前由发送端对该块做一次核对…"；15:1xZ 本人批准方案 C 设计与实现范围（T220，非运行授权）；随后本人在 t2-c112 贴 sender 写码授权（T221 原文）。
- ~16:10Z：本人在 t2-liq 贴 **SMOKE 一次性窄修授权**（T211 原文，`ops/c2/liq/RH-SMOKE-NARROW-FIX-USER-AUTH-T211-PASTE-20261015.txt` SHA 817342a6）；本人在 t2-c112 贴 **validator 窄修授权**（T227 原文）。两者均只改码+离线测试。
- 16:1xZ："可以考虑在合适的节点做总结交接"——本交接即为此。

## 2. 本会话关键结论（均一级抽核原件）
- **普查严重虚高**：原 24h 普查 $53.6k → 真套利 $15.1k（计原生 ETH、剔 4337/Morpho）。慢速线我方现合约可达约 **$34/天**（95% $1–97，87% 来自单笔）。报告 `docs/onchain-research/RH_SLOW_CAPTURE_SIM_20261015_CN.md`。
- **快线 K1**（上一块生、下一块被抢）：4 天每日 $519/$754/$441/$1,550（基准日为最高，单实体贡献 44%），常态约 **$440–750/天** 竞品毛利；前 5 实体占 81–85%；**无 Timeboost，出价无效，纯先到先得**；我方合约覆盖约 15%（V4 hook 池占大头，hook 桶四天均值约 $400/天竞品毛利，前二 hook e5e7…e044、fbf4…dddc）；块起点突发扎堆，"对手晚 63 ms"推断已驳回，胜率 UNKNOWN。报告 `RH_FASTLINE_CAPACITY_20261015_CN.md`、`RH_FASTLINE_MULTIDAY_20261015_CN.md`、`ops/c2/liq/REPORT-RH-HOOK-*`。
- 历史探针标定 4/61 有效：发出后 4.0/9.1/9.9/27.6 ms → 块内 idx 7/11/8/10（方向参考）。
- **G1 离线四项满足**：n=46、重块 43、p50 1.55 ms、重块 p95 2.29 ms（E5-2686 v4，冻结 75d2）。原件 `codex-t2/c2liq/t1-m4-batch-20261015T133942Z/`。G2 实时链路需用户授权。
- **RH ArbExecutorV3 已部署**：tx 0xa4e4315c…93c1c，块 89,340,107，合约 **0xfa63e26dcd9524fe7b55ff69b9bf13934f919abe**，code SHA adc63869、owner=探针 EOA、nonce 318→319、实付 70,145,101,650,000 wei（≈$0.17）；一级经 Ohio 节点独立核，c2-liq T209 再核。
- **家庭节点执行层落后约 1.14 万块**（~20 min，共识已跟上，补块≈出块速度，原因 UNKNOWN，未操作节点）：历史研究可用，实时用途改 Ohio 节点。

## 3. 两条线状态（16:06Z）
**RH**
- 早退冒烟（R2 信封允许 1 笔，帽 3e13）：T211 查出四处必阻断（gasplan 钉逐块 calldata SHA、当前头被文件钉死、资格仅 1 角色且 CLI 无 ledger/lock 隔离参数、nonce 319 后需新 bootstrap）。c2-liq 起草的一次性窄修原文（`ops/c2/liq/RH-SMOKE-NARROW-FIX-USER-AUTH-T211-PASTE-20261015.txt`，SHA 817342a6）一级已审，**用户 ~16:10Z 本人贴入 t2-liq**，t2-liq 正在改码（只改码+离线测试）。之后按原文：非作者 high → 两角色资格（一级须按新 SHA 重出 level1，脚本见 §4 末）→ 实盘同 CLI 录制回放（用冒烟自身真实录制，不能拿 CREATE 15 raw）→ key 元数据 → 冒烟同意原文。新 bootstrap：10/16 00Z 后用一级采集器 `codex-t2/c2liq/t1-bootstrap-collector-20261015T115756Z/`（家庭节点执行层须先覆盖 CREATE 块 89,340,107；仍落后则另定来源报用户）。
- EXEC 类影子 would-send：R1 静态填数被拒，R2 high 46626 至 16:20Z。
- 发送机只读预算：CREATE 前余 31，部署实耗待 t2 报告核（REPORT-T042 未列）。
- R2 信封窗口至 2026-10-21T19:38:20Z；bootstrap proof 每个 UTC 日失效。
**Base**
- observer：首次真实运行 406 s（T217，$0.001374），因心跳停；根因逐块 public header 无心跳且公共用量 ≈1,200–1,370/h 与 S0 共享 2400/h 冲突 → 用户选方案 C。gen 已改（05982211，17/17 离线，非作者局部过）；sender 实现 553cb746 被非作者 REJECT（validator 放过 5 类异常）→ c2-gen 起草的 t2-c112 窄修原文 `ops/c2/gen/S1-SCHEME-C-VALIDATOR-FIX-USER-AUTH-DRAFT-T227-CN.md` 一级已审，**用户 ~16:10Z 已贴入 t2-c112**，t2-c112 正在改码。S0→sender 证据桥（S0 当前无 hash 字段）是**新范围** T226，须单独报用户批。月 $10 帽满负荷仅约 19 天，余额约 $9.996（至底线 $2 约 15 天），月底前需用户定充值/调帽。

## 4. 工作模式教训（下一任照此执行）
1. **请用户批准/同意前，必须真机全路径演练到第一个签名/计费调用前**：包括真实免费外读（公共 RPC 用显式 UA）、**将来 live 的同一 CLI 入口**（不是 Mac 直调函数）、录制真实 RPC 回放 + socket 阻断走完资格/bootstrap/签名器边界、key 文件仅 stat 核属性。本会话因漏这些让用户多批了 3 次 Base、多贴了 5 次 RH。
2. 发现问题要**一次合并**成一段用户粘贴原文（含精确命令/路径/SHA），由 c2 起草、一级逐 SHA 核对后交用户；一级不代写资金授权原文。
3. agy 连续两轮假数据/零交付 → 一级直接派 sonnet（本会话慢速仿真、快线评估、多日复核、bootstrap 采集、M4 批量全部如此，质量可用），一级必抽核原件 SHA ≥3 并亲解 receipt。
4. c2 漏唤醒要巡查发现即推（本会话 c2-gen 空等 1.5 h 一次）。
5. 汇报只用中文；大白话 + 数字 + 不确定性；用户贴的东西给代码块原文。
6. 一级出 level1_review 的做法：写只读核验脚本（重算全部绑定 SHA、核独审原件 git 提交/派单/输出 SHA、diff 范围、回放边界字段），脚本自身 PID 与输出文件作 executor 证据，再写 dispatch.json + review.json（reviewer_uuid=一级会话 id，author_uuid=01a13b70…，范围与"不含链上预飞、非用户授权"写清），放 `ops/c2/liq/reviews/T1-*-LEVEL1-*/` 交 c2 提交。最新一版脚本已存 ART `ops/c2/bin/t1_level1_verify.py`（v3，用法 `python3 -I t1_level1_verify.py <ART> <新输出目录>`；改 PKG/PREV/REQ 三个路径常量即可复用），review.json/dispatch.json 生成段见本会话 T197 版原件 `ops/c2/liq/reviews/T1-CREATE-LEVEL1-T197-20261015T145559Z/`。

## 5. 下一任按序
1. 盯 t2-liq SMOKE 窄修交付（用户已贴，t2-liq 16:10Z 起在改）→ 按原文全流程验收 → 10/16 00Z 后新 bootstrap（一级抽核 ≥3 条 raw 重放）→ 一级重出 smoke level1 → 起草冒烟同意原文（含精确两命令）一级逐 SHA 终审 → 用户贴。
2. 验收 EXEC 影子 R2（high 46626，16:17Z 已退出待 c2 验收）：必须真实 RPC/状态，出现非零 would-send 即报用户。
3. Base：t2-c112 T227 交付后 → c2-gen 派一次非作者 high；T226 证据桥方案已出（`ops/c2/gen/S0-SENDER-CANDIDATE-BRIDGE-SCOPE-T226-CN.md`：推荐 gen 真实 carrier 审计 + S0 纯 sidecar，3 个业务文件约 250–410 行，新增 RPC 0，可用率 UNKNOWN）——**待用户批范围**，一级尚未审；月 $10 帽月底前报用户。
4. 节点去留：等冒烟 + 首批真实落点/胜率数据后按"A×可赢份额 + B ≥ 1.5×$16.8/天"报用户；hook 支持（改合约，A 类）同时报用户定。
5. 家庭节点落后：只读跟踪，研究用数据注明滞后。

## 6. 关闭时在途事项（16:20Z 前后，下一任先核）
- t2-liq：SMOKE 窄修改码中（用户授权，只改码+离线测试）；交付消息会进 alerts（env liq）。
- t2-c112：T227 validator 窄修改码中（用户授权，只改码+离线测试）。
- c2-liq：EXEC 影子 R2 = agy high PID 46626，**16:17Z 已退出**，c2-liq 正在验收（必须真实 RPC/状态；出现非零 would-send 即报用户）。其余在等 t2-liq 交付。
- c2-gen：T226 证据桥范围待一级审 + 用户批；其余在等 t2-c112 交付。
- 一级抽核过但未在本会话复核的：无。一级出具的三版 level1 review 原件均已由 c2 提交入 ART git。
- 已知异常：家庭节点执行层落后约 1.14 万块；误写目录 `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004-mev-bot/`（子代理路径笔误生成，内仅一份多日复核报告副本，已复制回 ART 同名文件 SHA cf04c560 一致）——用户确认后已于 10/15 16:20Z 先 dry-run（仅 1 文件，SHA 与 ART 副本一致）再以显式绝对路径删除。
- 预算/额度：RH 发送机只读预算部署后剩余待 t2 报告确认（部署前 31）；Base 付费当月累计约 $0.0036、余额估算约 $9.996；codex 额度监控（阈值 85%）本会话全程未触发。

## 7. 本会话干净关闭记录
- 已停后台监控：fresh_watch_noc112、quota-watch、t1-watch、patrol-wrap（含 t2-patrol 子进程）。
- 已删 cron：health_tick（:17/:47）、过时的 12:07Z G1 一次性提醒（会话忙未触发；G1 已于 ~12:15Z 手动报用户，并在 14:45Z 判定离线四项满足）。
- sonnet 子代理：均已结束，无残留。
- **未动**：c2/t2 tmux 会话、转发器 89640、各线执行器与生产进程、实盘机/节点/U26D/AMD 上任何进程、生产账本与钱包锁。
- 本会话新增/修改文件（一级本人）：本交接、`ops/c2/bin/t1_level1_verify.py`、`docs/onchain-research/RH_SLOW_CAPTURE_SIM_20261015_CN.md`、`RH_FASTLINE_CAPACITY_20261015_CN.md`、`RH_FASTLINE_MULTIDAY_20261015_CN.md`（后三份为一级派出的 sonnet 产出）、各线 INBOX 末节裁决（c2 自行提交）。
