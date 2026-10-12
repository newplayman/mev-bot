# c2-nevm INBOX（一级指令，编号 C-xxx）

## C-000（一级 2026-10-11T14:55Z）：接手对账
- 按 ROLE_CN.md 的"接手第一步"执行；不要派活、不要动 codex 在途任务。

## C-001（一级 2026-10-11T15:20Z）：立即接管，持续推进（按 PROTOCOL §6）
1. **N-C**：盯 T116 迁移（runner 94955 / controller 94956），控制器退出后验收；然后对 Gnosis（3×24h）/ Base（6×1h）/ Arc（≥6h）分别按判据（trimmed 日净 ≥\$500 且 top1 <60%）出结论，附 top-20 tx 手验。修复版工具一旦验证通过，就排**次级普查队列**：Monad、HyperEVM、PulseChain、Polygon、Avalanche（各 6 h，放 U26D）。
2. **N-D**：每天出一行中期摘要（偏离 >0 占比、持续时长、top1），10/18 终判。
3. **N-E**：10/12–14 每日读数，10/14 终裁。Sui 触发器每日照常。
4. **新增 N-J 新协议角色探针**（顾问 §6.3，到期 10/25）：Morpho Midnight、Term V2、JustLend SBM V2、Powfi 中选门槛最低的 2 个，各做只读探针：7 天事件数、独立参与者数、最小门槛、是否需要白名单。参与者 ≥3 且无白名单 → 候选交一级。
5. 你本地还没提交的 REPORT-C000 和状态板，自己提交。

## C-002（一级 2026-10-12）：重开 NAVI 崩盘日，做"同梯队可行性"——用户指示，放弃规则已修订（见总计划 §6）
- 理由：NAVI 收益集中在崩盘日，当天 gas 中位 138.9×RGP；但 Sui gas 便宜，139× 可能折合不到 \$1，相对单笔数千美元的收益，出价不一定是障碍。Suilend 维持放弃（原因是池子太小，不是集中度）。
- **N-K（agy flash-high 起，难则 Haiku xhigh；U26D；只读）**：对 NAVI 10/08 当天全部清算：
  1. 每笔 gas 成本（SUI 与 USD）及其占该笔已实现收益的比例（按 N-G3 的"发送者 + 非协议收款方"实体口径）；
  2. 触发：清算前最近一次相关 Pyth 价格更新所在 checkpoint，到清算所在 checkpoint 的间隔分布；同 checkpoint 内的失败竞争 tx 数及其 gas 出价；
  3. 按清算实体分层（前 5 / 6–20 / 其余）的份额与出价，判断第二梯队能否稳定拿到份额；
  4. 结论：同梯队能力需求（Pyth Hermes 价格流或 Sui 全节点订阅的延迟要求、出价水平、闪电贷——DeepBook 0 费率）+ 成本估算 + 按第二梯队份额的崩盘日可得净额，以及崩盘日出现频率（90 天内有几次）。

## 新实盘机（一级 2026-10-11T17:50Z）
- 旧 Ohio 实盘机 3.18.104.246 已整体迁到 **18.188.1.151**（us-east-2b，私网 172.31.17.139，`ssh -i ~/.ssh/aws-rh.pem ubuntu@18.188.1.151`），目录与路径不变（`/home/ubuntu/...`），用户将删除旧实例——**今后一律用新 IP，不再访问旧机**。
- **新机在 feed 闸门（分支 tier1/feed-guard @6ea9f29a，含 Rust sidecar 重连审查）部署并验证前，任何进程不得连接官方 feed**（硬规则：memory feedback-never-burn-ips）。定时探针（tier1/probe-params @1f06ea2a 的 timed 模式）不需要 feed，可先做。
- 一级总交接：`docs/onchain-research/HANDOFF_20261012_CN.md`。


## C-002 NAVI 裁决（用户 + 一级 2026-10-11T~18:06Z）
- 采纳二级建议：**低成本待命**。不新建 Sui 交易代码；保留轻量触发器：NAVI 单日清算毛额 >$5k 时记录并 `[DONE]` 报一级，附当日赢家、出价与延迟分布。触发器只读、带连接闸门（≤1 并发、429/4xx 即停）。
- 其余 nevm 线（N-C 验收、N-D、N-E 10/14 终裁、N-J）照常推进。

## 执行器纪律重申（用户 2026-10-12T09:02Z：agy Gemini 面板显示很久没有调用；"要优先使用 Gemini，它便宜量足"）
- 实测：agy 最后一次调用是 10/12 01:21Z，之后全部走 codex。**违反 PROTOCOL_C2 第 9–10 行。**
- 从现在起：所有非真实交易的三级活——分析、统计、回放、离线脚本、报告、注册表扫描、数据整理、单测补写——**一律先派 agy**（`agy-task`，gemini-3.8-flash-medium，失败再 high），agy 做不了或 429 再派 Haiku 子代理。**codex 只用于签名、发送、部署、主网运行这类真实交易代码与操作。**
- 已经在 codex 手上的活做完即止，后续拆出来的分析类部分转给 agy。
- 每次 `[DONE]` 报一级时注明执行器（agy / haiku / codex）；一级每次巡检都会统计各执行器的调用占比。

## tmux 重启接续（一级 2026-10-12T09:17Z，用户授权）
- 原因：08:17Z 起 tmux server 失去对外置盘 My Passport 的 macOS 访问权限（git 报 EPERM，之后连 ls 都被拒）。用户已给 tmux 开磁盘权限，但正在运行的进程必须重启才生效，所以一级重启了全部 tmux 会话。**上一段对话上下文已丢失**，请读本线 ROLE、TASKS、状态板和本 INBOX 末尾几节接续。
- 执行器纪律：非交易类三级活一律先派 agy（agy-task，flash-medium → high），codex 只做签名、发送、部署和主网操作；git 现在应已恢复，请先跑一次 `git status` 确认。
- 本线现场：U26D 上 Monad / HyperEVM / Base 12 窗 / Arc 普查作业在 U26D 本地运行，不受影响；按上次计划验收并给出判定。
- 一级全线清点（2026-10-12T09:54Z）：见 docs/onchain-research/LINE_AUDIT_20261012_CN.md，本线的处置项立即执行，完成后逐项 [DONE]。
