[DONE] CLOSEOUT — 2026-10-09T03:13Z，执行 R-020，Base/OP 研究线停止。
未验证到可达正净利机会；未进入影子或实盘。T-010 已交付，不开新任务、不补采。

| 对象 | 收尾判定与关键证据 |
|---|---|
| PoolTogether Base | 按 R-013/R-015 停止；已有 341,000 块约 8 天样本支持饱和判定，非全历史普查。 |
| PoolTogether OP | 近期证伪；近期余量代理约 0.000005 WETH，前十异币 pair 中 7 个可估、21 样本低于 0.0001 WETH 门槛；其余未知。 |
| Morpho Base 通用小额 | 按 R-018 停止；官方 API 90 天 3,224 事件/1,841 交易/78 市场；30 个小额延迟样本中 19 个前一块健康，中位块末上界 1 块，未达 2 块门槛。 |
| Morpho OP | 规模与可用清算样本不足，停止追采；不能据此断言链上无市场。 |
| Morpho Base PT/RLP | 源内 8 个候选。代表 PT 合约模拟取 8.2343584847 PT、偿还 8.025886 USDC；单档退出报价 0.655145 USDC，未扣 gas 已 −7.370741 USDC。RLP 模拟取 14,632.2231195、偿还 18,046.668096 USDC，兑现与净利未知。 |
| UniswapX Base | 证据不足、采样停止；428 次轮询响应、5 个终态订单，成交金额不能替代填单者净利。 |

数据保留于 `/Volumes/My Passport/Local-Migrations/base-research-data/`：`T-004/R016/official_90d/`、`T-004/R017/`、`T-008/R018/`、`T-009/R018/`、`T-010/R019/`。专项证据见仓库 `ops/t2/base/REPORT-R015.md`、`REPORT-R017.md`、`REPORT-R019.md`、`REPORT-T006.md`、`REPORT-T010.md`；公共池与模拟工具为 `research/base/rpc_pool.py`、`research/base/scan_morpho_graphql_r016.py`、`tools/t010_{pt_rlp_sim,pt_exit_probe,rlp_liquidate}.py`。

未决事项按未知封存：PT 未做完整原子退出、其他路线及 gas；RLP 同链即时兑现、费用与日均净利；R017 批次报价缺失使 79/80 净利未知。旧手算 cap/奖励已撤回。T010 实际请求 96/150（含 16 个错误目标），0 pending、Alchemy 0；不采用旧冻结字段排除错误请求后的 80 次口径。

收尾核验：12 条已验收 `research/base/*` 分支均为主线祖先，`git for-each-ref … --no-merged HEAD` 无输出；补齐历史合并 `5f8d95f9`、`70a5003c`，保留主线验收更正。03:13Z 按本线采集脚本名检查 `ps`，残留进程 0；未操作其他研究线进程。仅既存未跟踪 `ops/t2/base/MSGLOG.md`、`SESSION_ID` 保留原状。全部采集与研究停止。
