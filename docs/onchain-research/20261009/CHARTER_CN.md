# 链上机会重审 · 研究总纲（2026-10-09 起）

分支 `claude/onchain-arbitrage-research-b5afe3`。主脑 = 本会话（只做构思、派发、验收）；执行 = sonnet/haiku 子代理。

## 0. 起点证据（不重复研究）
- RH：对手 22.6h 已实现净额 $2,450（≈$2.6k/天），多腿占 70%、Hooked V4 占 49%，可比两腿仅 ≈$21/h；我方第二轮 0 成交；热路径 feed→评估 P50 29 ms；官方 feed 封禁至 ~10/15 14:33Z，节点已停（`mev-bot-artifacts/HANDOFF_20261009_CN.md`、`ops/census/P5_OPPORTUNITY_MAP_CN.md`）。
- Base/OP：PoolTogether 饱和/近期证伪；Morpho 通用小额清算 ≤1 块被抢；PT 退出为负；UniswapX 证据不足（`wt-base-line/docs/base/CLOSEOUT_20261009_CN.md`）。
- 共同教训：凡是"公开数据 + 标准机制"的机会，赢家由延迟与覆盖面决定，在位者已在场。

## 1. 主脑判断：小资金操作者的可用优势只有四种
1. **时间**：比机器人更早到达新场地（新链、新协议、新池型）。
2. **覆盖面**：支持别人没适配的机制（RH 的钱集中在多腿/hook/非标池，正说明覆盖面值钱）。
3. **别人回避的场地**：资本锁定、跨域运维、非 EVM 工具链、冷门机制。
4. **有人付费**：协议/链基金会为清算、keeper、做市付费或补贴。
纯拼延迟对抗在位者是最差的优势，本轮不再以此为主线。

## 2. 选题硬条件
- 资金：原子执行 / 闪电贷 / 资金分钟级回笼；需锁仓到结算的单列标注。
- 失败成本：失败只损失极小 gas 或零成本（未成交）。
- 新增固定开支：≤ $50/月，直到有正现金流证据。

## 3. 第一波任务（只读、$0、本机 Mac）
| ID | 题目 | 执行 | 产出 |
|---|---|---|---|
| T1 | Polymarket 结构性套利（merge/split/negRisk convert）只读扫描 | sonnet·medium | `T1_POLYMARKET_STRUCT_ARB_CN.md` |
| T2a | EVM 长尾链候选清单（DEX 量、栈、排序规则、免费 RPC、上线日期） | haiku·medium | `T2A_CHAIN_CANDIDATES_CN.md` + json |
| T2b | 通用 EVM 在位者已实现套利普查工具 + 3 链验证 | sonnet·medium | `T2B_EVM_ARB_CENSUS_CN.md` + 工具 |
| T4a | 协议付费、低资金任务目录（清算/keeper/NAV 溢价/补贴计划） | sonnet·low | `T4A_PROTOCOL_PAID_CN.md` |
| T4b | 非 EVM 原子套利场地 + 新链上线雷达 | haiku·medium | `T4B_NONEVM_LAUNCH_RADAR_CN.md` |

第二波（视第一波结果）：T2b 工具跑全部候选链 + 新链"上线窗口"回溯（链龄 1/4/12 周时的对手收益与人数）；RH 用已备份数据做"我方覆盖面 × 实测延迟"离线可捕获额估算，决定解封后是否重启节点。

## 4. 共同纪律
- 只读：不签名、不发交易、不部署、不碰私钥/钱包、不下单、不开付费计划。
- 解封前（~2026-10-15 14:33Z）任何 IP 都不连 RH 官方 feed。本波不登录任何远程机器。
- RPC：公开免费端点轮询优先，单端点 ≤3 rps，429/5xx 指数退避，不做 IP/代理规避；用户 key 在 `~/.config/mev-research/base_rpc.env`，只经文件/环境变量读取，绝不打印、记录或提交；Alchemy 只作兜底并逐次记录原因。
- 防编造：每个数字须有来源（URL 或 文件+查询）；不知道写 UNKNOWN；标明样本窗口；毛利/净利分开；短样本不外推月收入。
- 位置：代码 `tools/onchain_research/`；报告 `docs/onchain-research/20261009/`；原始数据 `/Volumes/My Passport/Local-Migrations/onchain-research-data/20261009/<task>/`（每任务 ≤5 GB）。

## 5. 判定闸门（进入影子/小额实盘前必须同时满足）
1. 在位者已实现净额（或可执行结构性价差）在 ≥24h 窗口内可观测且 > 我方月固定成本的 3 倍。
2. 竞争结构：头部 1 家占比 < 60%，或捕获延迟 ≥ 2 块/≥ 1 s（我方可达）。
3. 我方能说清"为什么我们能拿到"——四种优势之一，且有数据支撑。
4. 单笔最坏损失有界（原子回滚或 FOK 未成交）。
