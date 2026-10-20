> **已被取代**：Base 线最新入口为同目录 `HANDOFF_20261020_BASE_T1B_FINAL_CN.md`（2026-10-20）。本文件保留作历史。

# Base 线交接（T1B，2026-10-19T17:05Z 初稿，17:4xZ 补 B2，date -u）

适用范围：Base 链 Morpho Blue 清算线（接 T1R 终版交接 §三"优先级 2"）。本文件是 Base 线的单一入口，T1R 终版交接中关于 Base 的部分按本文件更新。RH 线不在本文范围（归 T1S 会话「1019-1 MEV机器人套利扩展交接」）。

## 一、结论（一句话）
**Base 重启的前置闸门未通过：30 天净正清算的 96.0% 净额走 Chainlink SVR（经 FastLane Atlas 拍卖私有出价，价格更新与清算同一笔交易），块级管线可抓的机会为 0。SVR 通道公开可参与（官方原文 permissionless，质押约 0.1 ETH），但中标者把出价前利润约 100% 出价给协议，实留中位 0.00%。Base 线收尾，排序标 WATCH_SVR（公开但无利润）；不合并代码、不重启 observer/S0、不建 shadow、不部署 solver。**

## 二、本轮做了什么
| 项 | 结果 | 证据 |
|---|---|---|
| 对账 | T1R tip `90d748b64`；无 Base 常驻进程（实盘机未碰、U26D 无）；方案 (a) 代码已写完但从未上线，散在 3 条未合并线（`998e972ba` S0+SchemeA / `0a3f829c1` observer / `341e1092c` sender） | 本会话 Explore 盘点 |
| 顾问裁决（重启路线 4 问） | 同意"B1 出结果前不合并、不重启"；改 4 处（PRE_BLOCK 只算持续 ≥2 块、加赢家滞后列、SELF_UPDATE 用回执判、未解释 ≥30% 先解释）；TIEBREAK 并入 B1；看门狗现在做 | `ADVISOR_BASE_RESTART_ROUTE_CN.md` |
| B1 归因（只读，U26D，公共端点） | 见第三节 | `B1_ATTRIB_agy/T1_ACCEPTANCE_CN.md`、`t1_recount.txt` |
| B2 SVR 能否参与 / 净留存（只读，U26D） | 能参与：OPEN（官方原文已一级独立核实）；净留存：执行器的 44.95%/85.05% 因出价重复计入被驳回，一级重算实留中位 0.00%、出价/出价前毛利中位 1.0000（60 笔，10 个 solver） | `B2_SVR_agy/T1_ACCEPTANCE_CN.md`、`ADVISOR_BASE_B1_SVR_RULING_CN.md` |
| W1 看门狗（通用件） | PASS（第 2 轮修了 `--pgrep` 自匹配）；198 行，9/9 测试 | 另一工作树 `wt-base-t1b-watchdog-20261019`：`reports/base_t1b_20261019/W1_WATCHDOG_agy/T1_ACCEPTANCE_CN.md` |

## 三、B1 关键数字（1,038 笔全量，28 天，净额 143,229.64 USDC 逐分对平）
- SELF_UPDATE（SVR，同 tx 更新+清算）：564 笔 / 126,960.5（88.6%；平静日 97.4%）；全部发往 `0x583dcfef0d240dc80753f0f0b26513fee27d9b77`，10 个 EOA；聚合器 `typeAndVersion = DualAggregator 1.0.0`。
- SAME_BLOCK_PUSH：244 笔 / 10,715；其中 199 笔推价同样经 `0x583dcfef`（SVR），公开 Chainlink forwarder 仅 45 笔 / **130.9**。
- PRE_BLOCK：14 笔 / 77.1，全部只持续 1 块、赢家滞后 0 → "持续 ≥2 块"子集 **0**。
- IN_BLOCK_UNEXPLAINED：216 笔 / 5,476.9（3.8%），低于 30% 线，机制未逐笔证实。
- 10/08 对照：HF_GT 100 笔对应 240 行，全部 L−1 健康，与 0/98 一致。

## 四、对 T1R 终版交接的更正
1. §三"优先级 2"的四项前置：只做了"死即告警"（W1）；"实装 (a)、放置 U26D、核 dRPC 余量"因闸门未过**不做**——方案 (a) 对 SVR 市场结构性无效（事件出现时机会已被同 tx 拿走）。
2. §三"优先级 3：不要重做"中"Base 的块前可判定假设"改为"**已并入 B1 关闭**"（B1 是 30 天全量 + 机制归因的新工作，继承了 TIEBREAK 的三条方法修正）。
3. "Base 长尾+蓝筹排第 1 / 先修管线再扩注册表"作废：注册表与管线都不是瓶颈，瓶颈是 SVR 私有通道。
4. 本轮在 Base 研究里**第一次确认 SVR**：此前 10/14 SVR/OEV 普查因"0 RPC 预算"全部标 UNKNOWN，现在有链上证据。

## 五、现场状态（17:05Z 核验）
- 常驻进程：无（agy 执行器全部退出；U26D 无 b1 进程）。未建 cron。
- U26D 新建目录：`/home/u00/mev-research/base/t1b_b1_attrib_20261019/`（B1，5.5 MB）与 `/home/u00/mev-research/base/t1b_b2_svr_20261019/`（B2）；只新建、未删除任何文件。U26D 磁盘 88% 已用，注意。
- 工作树 / 分支（17:5xZ 用户同意后已本地提交，**未推送**：`base/t1b-20261019` @ `5c0483efc`，`base/t1b-watchdog-20261019` @ `56e568e9f`）：
  - `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-base-t1b-20261019`（分支 `base/t1b-20261019`，基于 `90d748b64`）：`reports/base_t1b_20261019/`（spec、顾问裁决、B1 全部产物与验收、本交接）。
  - `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-base-t1b-watchdog-20261019`（分支 `base/t1b-watchdog-20261019`）：`tools/watchdog/`（看门狗）+ W1 报告与验收。
- 未碰：实盘机 18.188.1.151、Ohio 节点、官方 feed、任何密钥、任何签名/发送/部署。T1S 留下的 `wt-t1s-base-trigger-20261019`（含被分类器拦截的残缺 spec）未读用、未改动。

## 六、下一步（按优先级）
1. **Base 线已收尾（WATCH_SVR）。** 不再派 Base 研究任务。重开条件（任一）：① SVR 中标者实留中位升到出价前毛利的 ≥10%（如 solver 数明显减少）；② Base 出现不走 SVR 的大额 Morpho 市场（公开推价 + 可清算持续 ≥2 块）；③ Chainlink/Morpho 在 Base 调整 SVR（改分成、撤 SVR）。复查办法：用 `B2_SVR_agy/run_svr_analysis.py` 取最近 2 周 SVR 交易，按"出价 = solver 的 WETH Withdrawal / Atlas bidAmount"口径重算实留（**不要用执行器原脚本的 retention 字段**）。
2. 若将来真要参与 SVR：需新写 Atlas solver 合约、bond 约 0.1 ETH、接 `wss://svr-bid-endpoint.chain.link/ws/solver`——全部是资金路径，须用户本人决定与派发；当前数据下不建议。
3. W1 看门狗可直接复用到 RH Morpho shadow（T1S 线）；用法见 `tools/watchdog/README_CN.md`，选 `--pgrep` 串时避免出现在祖父级启动命令里，优先 `--pid`。
4. 经验（写给后续执行器 spec）：U26D 上长任务一律 `nohup … < /dev/null &` + 短轮询；agy 自带的后台任务会在它退出时连带杀掉远端进程（B1 因此断在 749/1038）。

## 七、需要用户本人决定 / 执行
- 两个分支已本地提交（用户 17:5xZ 同意）；是否推送 / 合入 main 由用户另定。
- 是否认可 Base 线收尾（WATCH_SVR）。
- Base 已部署的清算合约 `0x67d8300Eb619e2199D1b1FF3B90E3bbc19f78DaF`（10/12 部署，LIVE=false）：在 SVR 结论下建议**保持 LIVE 关闭**，无新的 Base 资金事项。（T1R 交接里"部署执行合约 ≈0.154 USD / 首笔授权"属 RH B 方向，归 T1S 线，不是 Base。）
