# 一级交接 T1D（2026-10-14 ~17:10Z，18:20Z 补记 §7）——接 T1C

> **先读 §7（18:20Z 最新）**，再看 §0–§6。

> 交出方：一级会话（Opus 5.5，工作树 `art-handoff-monitoring-c35f0f`）。ART 工作树仍是 `onchain-arbitrage-research-b5afe3`。时间一律 `date -u`。本文只写已核实的状态；之后以 alerts.jsonl / 各线 TASKS / REPORT 为准。

## 0. 接手第一步
1. 对账：`tmux ls`（c2-liq / c2-gen / c2-nevm / t2-c112 / t2-liq）；转发器 `pgrep -fl bin/t2-relay`（89640，截止 10/21 11:20Z）；ART tip。
2. 重挂监控（随会话消失）：
   - patrol：`PATROL_STRICT=1 SKIP_COMMITS=1 WATCH_SESSIONS="c2-liq c2-gen" ~/.local/bin/t2-patrol <wc -l 实测> 60 1800`，每次触发后立刻重挂。注意：消息含"待二级"会被 patrol 跳过。
   - t2-c112 专用监视：本会话脚本在 scratchpad（会随会话消失），逻辑 = 盯 alerts 中 env c112 且含 BLOCKED/NEED-APPROVAL/ESCALATE/上链/tx 哈希/发送/回滚/失败/原文/余额/STOP 的消息 + cgen 中"R9/R10/原文已出"类 + pane 出现 proceed/login 提示 + 可选连续空闲。需重写。
   - fresh_watch：c112-shadow-heartbeat 项因新机 observer 停机已知过期 → 本会话用去掉该项的副本跑；observer 恢复后改回 ART 原版 `GRACE=1500 bash ops/c2/bin/fresh_watch.sh`。
   - cron：health_tick :17/:47（ART `bash ops/c2/bin/health_tick.sh`）；10/15 12:07Z 节点 G1 检查点一次性提醒。
3. 自动模式分类器今天拦过一级：写 PROTOCOL 用户决定节（Instruction Poisoning）、一级改写/拼装真钱授权原文（Real-World Transactions）、读 ~/.secrets 目录（Credential Exploration）。**授权原文只由 c2-gen 起草、一级终审、用户本人在 t2 窗口贴**；一级只做事实核对与审查。

## 1. 用户今日决定（均为用户在一级会话的原话或 AskUserQuestion 选项）
- 12:21Z：RH 要争"同块抢跑"（进 9–20 ms），同时要 ≥2 块未覆盖路线；节点去留改按 **G1**（M4：节点机级 CPU 上 解码→套用本块→找套利→签名 p50 ≤5 ms）定，取代"10/15 12Z 无 A/B 即提议关"。测 1 + M4 出数后问顾问。（已写入 ART PROTOCOL，commit 9ce13387）
- 13:10Z：测 1 第三路用 Alchemy key3 限量跑（已跑完）。
- 15:10Z：**RH 升第一优先、Base 第二**；尽快一笔 RH 正向套利；推 2–4 腿合约；要延迟分层最终数据。（因分类器拦截未写进 PROTOCOL，仅以 c2 消息下达——下一任可请用户放行后补记）
- 15:2xZ（AskUserQuestion）：①同意 LAT-4 官方 feed 终测；②2–4 腿合约"闸门过即报我确认"部署；③Base 常设信封"过审版本免重贴"。
- 16:5xZ（AskUserQuestion）：常设信封 ①崩盘档 P7 **纳入常设**；②回滚**按费用熔断**（连续 10 笔或 UTC 日回滚 gas >$1；UNKNOWN/成交净亏 1 次即停）。
- 用户把付费 dRPC URL（含 key）贴进了聊天与 t2-c112 窗口 → 已提醒冒烟后**轮换 key**，并更新新机 `~/.secrets/drpc_base_free_url`（待做）。

## 2. Base（现第二优先）
- **S1 首笔真钱冒烟完成**：K1 lite（commit f4221222 / probe_lite_money.py sha 7e2a0172…）tx `0xc17fa064d2c74e7f86a8e7ccb779f5dda0c38ccbbcb8eacd8842050b516a2017`，块 52603200，status 0（预期健康早退 0xddeb79ba，N−1 回放核实），gasUsed 77,895，总费 4.762e-7 ETH ≈ **$0.00116**；nonce 1→2，余额 0.019988790 ETH。一级用 mainnet.base.org 只读核实（publicnode 对回执查询 403）。R5 RPC 账 158/300。
- 旧 lite 轮（5bdf3f46）留有悬挂 intent 账（不改，留证）。冒烟走过的坑：harness R4–R10 七轮签前停 → lite；UA 缺失 403；key 文件按字节读失败；t2-c112 核错文件 / 时区误判 / drpc 429——均已修或澄清。
- **常设 LIVE 信封 R2**：`ops/c2/gen/S1-LIVE-STANDING-USER-AUTH-DRAFT-R2-20261014.md`（c2-gen commit ab66cc38），一级终审无异议。**建议用户在前置闸全过后再贴**（贴出起算 168 h）。前置未过：F-R1、F-R2、B.0-2 钱码、G1②③④⑤残余、observer 新鲜。
- observer：新机付费版 gap D/E 两次验收失败（monitor metric 缺 method；head 读取过稀 → head_read_age 57.8 s）。一级裁定今天不再重启，c2-gen 离线出设计稿，lite 收口后再审。U26D 备份 observer 在跑（公共 base.drpc.org，lag ~370）。
- health_tick mac-pids 已改为 relay 89640 / c112-sync 78102（ART commit c1b8a512）。

## 3. RH（现第一优先）
- **自建节点**：同步正常（eth_syncing=false，块时间戳龄 <1 s，时间戳是整秒精度），CPU 闲，内存 used 44/61 G、available 17 G，/data 925G/1.7T（57%）。nitro `forwarding-target=null`（节点不转发交易）。
- **LAT-3S（测 1）终表**（T062）：node-log − relay p50 −0.66 / p90 0.18 / p99 2.4 ms；Alchemy − node-log p50 25.3 / p90 60.4 / p99 170 ms，>1 块 2.46%。官方直连参考 UNKNOWN（官方录制处理滞后 p50 115 ms）。结论：A 线（抢跑）必须用节点；B 线第三方够用。
- **LAT-4**（官方 vs 节点终测）：极简读取器 + WS 适配 + 恢复闭环已离线 PASS；**暂缓**——滚动小时已 4 次官方连接（软上限）。待降到 ≤2 且恢复命令只读核实后交一级审再上生产；允许计划内 2 次 open。
- **M4 / G1**：agy 多轮有效 n=0。17:04Z 起改 codex luna 单一作者（PID 29977），判据收窄：只执行标准用户交易（0x0/0x2），跳过 ArbOS 内部交易（0x6a/0x64），ArbSys 等用桩；正确性 = 追踪池块后 slot0/liquidity/reserves 与节点同块 storage 逐槽一致；计时 = 拿到块交易原文 → 池后态 → 环路 → 测试 key 签名。先 20 块，再 200 块。首检查点 17:22Z，截止 10/15 12Z。签名单段已测 p50 0.37 ms。
- **2–4 腿合约**（基于 r20/tri3-executor fdbe6f95）：三条真实路线历史 fork 借→换→全额还已独核机械接受；golden 75/75；剩保护负例 + 含 L1 费用核验（非作者 agy 至 17:24Z）。过闸 → 一级报用户 → 用户确认后部署 → 先 1 笔预期早退冒烟（复用 RH PROBE-LITE 发送链路，准备清单 `ops/t2/cliq/REPORT-T066.md`）。注：route01 估费代理扣毛差为负（−4.5e12 wei），盈利性另议。
- V2 两腿缺口 + 发送路径诊断（含"RH 有无直连排序器端点"）：agy 两断后改 luna，结果未交。

## 4. 两本账
- 链上 gas：Base K1 $0.00116；RH PROBE-LITE 61 笔 ≈ $0.066（历史）。
- 云 / RPC：节点 ~$16.8/天；实盘机 ~$0.81/天；dRPC 付费今日用量极小（observer 两次试跑合计 < $0.001）。

## 5. 待用户
1. RH 2–4 腿合约过闸后确认部署（一级会报）。
2. Base 常设信封：前置全过后在 t2-c112 贴 R2 原文（一级届时给单行版）。
3. 冒烟后轮换 dRPC 付费 key（已在聊天暴露）；轮换后告知一级更新新机 key 文件。
4. 轮换 AMD 上 tunnel 凭据（T1C 遗留）。

## 6. 下一任按序
1. 盯 2–4 腿合约过闸 → 报用户确认部署 → 部署 + RH 早退冒烟原文（c2-liq 起草，一级终审，用户贴）。
2. 盯 M4 luna 首份 20 块数据（17:22Z 起）；G1 结论 → 10/15 12:07Z 节点检查点；带 LAT-3S + M4 数据咨询顾问（用户已同意）。
3. Base：F-R1/F-R2 + B.0-2 钱码同批（luna）→ 四验 → observer 设计稿审 → 前置全过后请用户贴常设信封。
4. 上下文 ≥60% 即写下一份交接。

## 7. 补记（2026-10-14T18:20Z，本会话关闭前）——下一任以此为准
- **用户 17:4xZ 方向（原话要点）**："先用闪电贷跑高毛利的机会，可以放宽样本观测对象……要足够快，先人一步抢到。这个能跑出来了，再去做去掉闪电贷改用自有资金，算一下 gas 能省多少……无论那种方式，我希望先看到一组可以跑通的流程出来。" 用户要求 **RH 影子管线一出 would-send 立刻告诉用户**。
- **RH 2–4 腿合约代码闸已通过（c2-liq 18:17Z）**：3 条真实历史借还 + golden 75 + 8 早退 + 4 动态边界，非作者抽跑 PASS。经济负样本（route01/02/04 毛利扣我方 60–99 万 gas 后为负 −$0.01~−$0.05）按用户方向不阻部署（链上 minProfit 保底）。**待办**：c2-liq 18:33Z 前补精确 creation/ABI/constructor 部署产物包 → c2-liq 起草部署原文 → 一级终审 → **用户本人在 t2-liq 贴**。用户 15:2xZ 已选"闸门过即报我确认"——一级 18:20Z 已报用户。
- **RH 影子管线 P0**（c2-liq，luna 单作者）：实盘机读节点中继 → 全量池 2–4 腿找环 → 节点 8547 `eth_call`+stateOverride 注入合约字节码精确模拟毛利/gas → 毛利 ≥ gasLimit×3×baseFee + $0.05 记 would-send → 每小时统计。现状：报价核心 + 5 单测 PASS，预检 stateOverride/estimateGas 可用；relay 解析/实时池状态/USD 桥/calldata/gross 提取未接通，**would-send 样本 0（未启动）**；R2 至 18:23Z。高毛利样本（agy high R2）在找真实 Top 参数。
- **gas 上限裁决**：maxFeePerGas 由我方发送时定 = k×当块 baseFee（k≤3）；floor = gasLimit×maxFeePerGas（RH estimateGas 已含 L1）。
- **M4**：luna 单作者，revm 放宽 tx/block gas cap 等校验；两块真实 fixture 因 prestate 缺字段 `UnknownPrestate`，须从家庭节点 prestateTracer 补；截止 10/15 12Z。
- **Base**：常设信封 R2 一级终审无异议（崩盘档纳入、回滚按费用熔断），建议前置全过再贴。18:03Z 已唤醒 c2-gen 推前置：K1 收尾结算、F-R1/F-R2+B.0-2 钱码同批（luna）+ 四验、observer 设计稿（agy）。
- **本会话关闭时已停的后台件**（下一任需重建）：t2-patrol、t2-c112 专用监视（scratchpad 脚本）、fresh_watch 去 c112 副本、cron（health_tick :17/:47、10/15 12:07Z 节点 G1 检查点）。**未动**：c2/t2 tmux 会话、转发器 89640、各线执行器与生产进程、实盘机/节点/U26D 上任何进程。
- 执行器今日"不删除"违规新增：LIQ-LC-BUILDER-DELETE（自报未核）、LIQ-FEE-CAP-DELETE（已按原 SHA 恢复），均非生产数据。
