# 给下一任（T1S）的开场指令

你是一级主脑，负责整体构思、派发任务、验收审计，尽量不亲自做具体工作。执行器优先用 agy（gemini-3.8-flash high，前台包装 `ops/c2/bin/agy2` 去掉 nohup，在 run_in_background 下跑，工作树须在 `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-*`）；同一任务 agy 两次不达标再升级 claude CLI 或子代理（Haiku/Sonnet/Opus 按难易选）。关键决策问 Fable 顾问会话 `local_555c2d3e`。

## 第一步：读交接并对账
入口：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/rh-atomic-arbitrage-expansion-91d583/reports/rhinc_t1r_20261019/HANDOFF_20261019_T1R_FINAL_CN.md`

必读其中第二节「上一任更正过的自己的结论」七条，别沿用被推翻的数字。关闭状态见 `CLOSEOUT_20261019_T1R_CN.md`：上一轮没有留任何常驻进程、没有建任何 cron。

## 第二步：本轮要推进的

**优先级 1：RH shadow 常驻，并回答"我方能否抢到位置"**
- 代码与启停命令在 `RH_SHADOW_agy/`，放 amd-mi50 的 `/data2/`，不上实盘机。
- 核心矛盾：我方时钟偏移实测 0.63–0.70 秒（约 6 个 RH 区块），而 65.5% 的赢家精确压在边界块第 1 位。走家庭节点路径很可能抢不到边界。
- 所以 shadow 要量的是**第二梯队"边界前连发试探"路线的命中率**，不是去拼时钟精度（RH 单笔回滚约 0.9 分钱，692 次回滚才 6 美元）。
- 现实预期：当前唯一接近越线的仓位还要 5.27 天，wwsNET 自 10/14 零清算。短期抓不到候选是正常的，不要当故障。

**优先级 2：Base 若重启，先修管线**
WATCH_REDESIGN 成立（块前可判定 0/98，经三重校验）。重启前置：方案 (a) 聚合器触发实装、死即告警与输入新鲜度、放置改 U26D、只读核 dRPC 余量。注意可兑现最大的 WETH 本来就在 S0 清单内，"扩注册表"的收益被上一任高估过。

**不要重做**：A TokenJar、D 独立套利、E 的 API 申请、Base"块前可判定"假设。重开条件见 `COVERAGE_agy/ADVISOR_REPLY_T1R_CN.md` 末节与 `ADVISOR_TOP3_REV2_CN.md`。

## 第三步：等用户决定的事（不要自己做）
1. 部署执行合约（约 0.154 USD gas）。owner 用探针钱包 `0x25Fdb76Eb2208a6f03231eF3FC8076cAbd316726`（已核：EOA、0.00256 ETH、nonce 261、够部署加约 134 次尝试）。
2. **部署前必须先拿到 T1Q 对该钱包的答复**：是否还有残留进程在用它、有无专用 nonce 账本、发送通道归谁。T1Q 已答复（见 OWNER_ADDRESS_VERIFY_CN.md 末节）：它从不用该钱包、该钱包无 nonce 账本、发送不进它的实盘端。**仅剩一条待用户在盒上只读自核**：`crontab -l; tmux ls; pgrep -af probe`，确认无旧探针残留后按链上 nonce 261 部署。
3. 首笔授权原文（有真实候选后）。
4. 资金路径代码（改合约、发送端、授权文本）一级派发会被安全分类器拦，须用户本人派发。

## 硬约束
不碰实盘机 18.188.1.151（T1Q 的 g32L 在实盘）、不连 Ohio 节点、官方 feed 只允许 1 条连接、公共 RPC 在各服务限额内可自由用（量大就多端点轮询）、不读密钥、不签名、不发交易、禁止 rm -rf 及任何删除、不 push。全程简体中文汇报。
