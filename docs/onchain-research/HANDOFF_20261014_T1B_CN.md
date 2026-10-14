# 一级交接 T1B（2026-10-14 ~00:55Z）——取代 `HANDOFF_20261014_CN.md` 的 §3–§5 在途状态

> 本会话 worktree `mev-bot-handoff-execution-4ff336`（一级），ART 工作树 `onchain-arbitrage-research-b5afe3`。**执行依据 = `ADVISOR_DIRECTIVE_20261014_CN.md` 第二部分 B.1–B.12**；用户 B.0 决定见 `ops/c2/PROTOCOL_C2_CN.md` 末节（commit 4bb32930）。时间一律 `date -u`。

## 0. 接手第一步
1. 对账：`tmux ls`（c2-liq / c2-gen / c2-nevm / t2-c112 / t2-liq）；转发器 `pgrep -fl bin/t2-relay` = 92250；ART tip。
2. 重挂：patrol 用 `PATROL_STRICT=1 SKIP_COMMITS=1 WATCH_SESSIONS="c2-liq c2-gen" ~/.local/bin/t2-patrol <alerts 行数> 30 1800`（c2-nevm 待命会反复报 IDLE，故排除）；`t1-delivwatch <行数>`；ART 下 `GRACE=1500 bash ops/c2/bin/fresh_watch.sh`；cron :17/:47 health_tick；**每次触发后立即重挂**。t2-c112 的 env 是 `c112`，patrol 不覆盖，需单独监视（等用户贴 R5 → 盯到收尾）。
3. 一次性提醒（会话级，换会话需重建）：10/14 07:13Z N-E 终裁核收；10/15 12:07Z RH 节点检查点。

## 1. 用户决定（本会话）
- B.0-2/3/5/6 同意；P7 维持无名义上限（顾问 repay ≤$200 不采用）。B.0-1（Base LIVE 信封）、B.0-4（RH 节点规则确认 + V2 信封）**待一级出原文**。
- 用户贴过 R4 冒烟授权，但 R4 因 RPC 预算 52 不足 BLOCKED（未签名）；**R5 已一级终审 ACCEPT，等用户本人在 t2-c112 贴**：粘贴文本 = 一级 worktree `S1_SMOKE_R5_PASTE_20261014.txt`（源 `ops/c2/gen/S1-SMOKE-R5-USER-AUTH-TEXT.md`，提交 7db2d1bb，窗口至 10/14 23:59Z）。

## 2. 当前状态（00:55Z）
- **Base S1**：R5 冻结，0 笔真实；余 R5 账本 227/300（大概率只够 1 笔）。冒烟收口后才派：B.0-2 参数改动 + G2 残余 F-R1（sender 独立校验 pool=factory 地址）/ F-R2（中间币白名单 + 收尾逐资产核）→ t2-c112 codex。F-R3 代理升级风险写进 LIVE 信封由用户确认。
- **Base S0**：3539915 在跑，**报价一直未恢复**（native 锁 GateTimeout）；推断整机 ≤1 rps 不够 observer+S0 → RPC-SPLIT 方案 02:30Z ESCALATE（只读）。HF<1 全量记录（G1④）未过。
- **Base observer**：1.0 s 降速失败已回滚（lag 1837）；发现原版 c158 不守共享 ban（drpc 被暂停时仍发 32 次）→ 一级已准 21 行补丁 c32→4fb7（条件：paused 端点 dispatch 增量 0 / cursor 推进 / gaps 不增 / 报真实 lag，10+30 min 核，否则回滚）。**Denim（200 ms 规范块取代 Flashblocks）主网计划 11 月**，已登记迁移待办。
- **RH**：PROBE-LITE 收口；L1 终表——我方 发出→首次 feed p50 ≈157–187 ms，**录制积压峰 131–134 s 真实**，对手 2/3/4 / 全栈差 UNKNOWN（两轮冻结，不测距）。V2 **NOT_READY**（R2-NEXT N1/N3 未闭合，N2 部分，N4 现金桥 61 笔回放 PASS）；影子 A/B 零改动不可行，producer 扇出设计稿 `ops/c2/liq/R2-NEXT-FEED-FANOUT-DESIGN-C2-CN.md` **待用户定**。节点 syncing=false（T0 精确时刻 UNKNOWN）。10/15 12Z 检查点仍 NOT_READY → 建议 10/16 04Z 按规则关节点。
- **RH feed**：00:28:23–00:33:26Z 断连 ~5 min（无 403，feedguard 300 s 退避后自动恢复），缺口在 gap journal。
- **事故/违规**：三级删除类违规 V001/V003/V004/V005（已立防删规则：mkdtemp 只建不删、验收先 grep）；**V006 执行器宽 ps 看到 AMD 上某 tunnel 命令行凭据 → 需用户轮换并改为文件/环境变量引用**。
- **文档（已提交）**：`CORRECTIONS_20261014_CN.md`（5/40=12.5% 计数胜率，2.5% 是金额占比；分母不可年化）、`CHAIN_MECHANISMS_20261014_CN.md`、`STANDBY_REGISTER_20261014_CN.md`（23 条，含一级裁决）。

## 3. 两本账
- 链上 gas：RH PROBE-LITE 61 笔 0.0000261 ETH ≈ $0.066；Base S1 $0（未发）；RH V2 $0。
- 云 / RPC：RH 节点 ~$16.8/天（i4i.2xlarge）；实盘机 ~$0.81/天（出处 CORRECTIONS）；家庭节点电费 UNKNOWN；付费 RPC $0（未开户，批准上限 $20/月）。

## 4. 下一任要做（按序）
1. 用户贴 R5 → 盯 t2-c112 到收尾 → 报笔数 / tx / gasUsed / 费用 / 余额差；用实测早退成本算 minProfit = max($0.50, 20×) → 出 **B.0-1 Base LIVE 信封原文**（含 F-R3 风险条款；前提 G1 五项 + F-R1/F-R2）。
2. 审 RPC-SPLIT（02:30Z）与 observer 补丁结果；若需付费轨，请用户开 Alchemy PAYG（硬上限 $18、告警 $10/$15）。
3. RH：盯 R2-NEXT；10/15 12Z 检查点；10/16 02Z 请顾问；10/16 04Z 裁决。
4. N-E 07Z 终裁核收 → 填待命登记表。
5. 上下文 ≥60% 即写下一份交接。

## 5. 补记（2026-10-14T01:44Z）——待用户醒后处理 / 决定
1. 贴 R5 冒烟授权（t2-c112）。
2. 轮换 AMD tunnel 凭据（V006），改文件 / 环境变量引用。
3. Base 付费 RPC：RPC-SPLIT 终审——免费拆分不可部署；observer 稳态 ≥1.00 rps、追平 ≥3.42 rps；**$7.8–15.6/月是 dRPC CU 算式，Alchemy 实价未证**；等 c2-gen 出 dRPC vs Alchemy 对照（价格 / 提供商侧美元硬上限 / Base 方法）后一级给推荐，用户开户 + 设硬上限。observer 共享暂停补丁 4fb7 已上线（paused dispatch 0），但净落后在扩大（0.43 < 0.5 块/s），Base 实际失明。
4. RH feed 录制扇出设计（影子 A/B 前提）：`ops/c2/liq/R2-NEXT-FEED-FANOUT-DESIGN-C2-CN.md`，改 / 不改。
5. RH feedguard 快恢复方案（`ops/c2/liq/REPORT-FEED-DROP-C2-20261014.md`）：自 15:50Z 共 8 次缺口 622 s，今晚两次占 607 s；方案 = 合格首败 30 s 重试一次、之后 ≥300 s、整机滚动每小时硬 6 / 软 4、任何 4xx 永久停；可省 ~540 s / 两次。涉及"不烧 IP"硬线 → 用户定。
- health_tick U26D 行已改为读 U26D 真实 observer（c2-gen 落盘）。
