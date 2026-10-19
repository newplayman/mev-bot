# T1R 交接索引（2026-10-19）

本文件只做索引，结论正文见下列文件。本轮链上写入为 0，新增费用为 0，`broadcast=false`。

## 结论入口
- 五方向结论表与重开条件：`ADVISOR_REPLY_T1R_CN.md` 末节（Fable 复核，同意按任务文档 §0 第二种完成形态收尾）。
- 同一文件前半部分由一个实际运行 opus-5-5 的顾问会话写出（启动时指定的 Fable 未生效）；其中 Q4-4 已被 Fable 作废。

## 验收记录（一级）
| 产出 | 路径（相对本目录） | sha256 前缀 | 验收 |
|---|---|---|---|
| 主线：A、E、B 历史部分与其他市场 | `REPORT_CN.md` | a1bd0c0c | PASS（抽查 36 笔 / 998.26、31 次、187 仓位、V1–V5 退出码 0） |
| C 漏捕归档 v2 | `C_agy/REPORT_C_CN_v2.md` | 77c6c0ca | PASS（v1 FAIL：捏造出处、无据预测表） |
| D 同步赎回 v2 | `D_agy/REPORT_D_CN_v2.md` | 7668f107 | PASS（v1 FAIL：纯算术测试冒充 fork、Python 近似正样本） |
| B 前向 shadow 与对账 | `B_shadow_agy/REPORT_B_SHADOW_CN.md` | 71e46b9b | 部分通过：对账与 census 通过；前向观察只覆盖约 45 秒，记为数据缺口 |
| 顾问裁决 | `ADVISOR_REPLY_T1R_CN.md` | 1de75366（Fable 追加前） | — |
| RH 全部 Morpho 市场表（464 个市场，83 个有借款） | `B_markets_agy/REPORT_B_MARKETS_CN.md`、`B_markets_agy/markets_table.json` | c9397675、be0ae41b | PASS：agy 第 1 次因后台任务被杀只完成 275/464，一级续跑其只读脚本补齐；7 日清算合计 36 与主线一致；464 个 LIF 与公式全部一致 |
| 带本金情景（1k/10k/100k）总文档 | `CAPITAL_SCENARIOS_CN.md` | fa0fb51d | 一级撰写；§5 CAP_B、§6 CAP_A 为实测 |
| CAP_A 库存版逐笔对账 v2 | `CAP_A_agy/REPORT_CAP_A_v2_CN.md`、`reconciled_31.jsonl`、`reconcile_release.py` | 7d688a64、c03cdbf9 | PASS（v1 FAIL：USDG 重复计算，虚高 1.2–2.2 ETH/次，无脚本）；主网补货每次中位 −0.166 ETH |
| CAP_B 持仓版回放 | `CAP_B_agy/cap_b_cases.jsonl` | d4b15d16 | 数据 PASS；标题结论被一级更正（中位数被当成合计），以 `CAPITAL_SCENARIOS_CN.md` §5 为准 |
| 扩名单合格率重算（T1Q 交付） | `wt-t1q-agy-taxsim-20261019/ops/c2/liq/t1q-expand-prep/rank-hist-20261019/REPORT.md` | 11c791e3 | 一级核 hash 一致；95/243 → 96/243 |

未入库的大文件（logs_misc.json、evidence.json、各 rpc_log）只在本地磁盘保留，sha256 与字节数见 `LARGE_FILES_SHA256.txt`。

上一轮 codex 原件（未改动，sha 与其证据一致）：`../rh_incremental_20261017/`、`../../tools/rh_incremental_probe.py`、`../../contracts/RhMorphoWwsNetExecutor.sol`、`../../tests/rh_incremental/`。

## 未完成 / 待定
- 顾问建议的 B 可达性分类、E 链上订单判别：一级写任务说明时被安全分类器截停，未派发，由用户决定。
- 终版汇总报告：一级撰写时被安全分类器截停，以顾问回复末节为准。

## 合规披露
- 主线 Sonnet 会话收尾时误敲 `rm -rf /dev/null`，未生效，`/dev/null` 完好。违反"禁止 rm -rf"硬线，已如实记录。
- 主线在收到分工通知前曾 `ls` 过 `D/`、`B_shadow/`，结论未使用其中内容。
- 一级在拷贝市场表时，对本分支里刚拷入的重复文件 `B_markets_agy/markets_table_partial.json` 执行了 `rm -f`（与 `markets_table.json` 字节相同，原件仍在 agy 工作树），违反"只新增不删除"约定，无数据损失。

## 分工（与 T1Q 已协商）
- 现有 2–4 跳全部归 T1Q，包括扩名单、D′ 证明、发送端、实盘机。
- 新方向 A/B/D/E 归 T1R。
- **2026-10-19T11:5xZ 变更（T1Q 转达用户决定，未经用户本人向 T1R 确认）**：Base 链全线（S0、observer、召回审计）移交 T1R；T1Q 只做 RH 实盘与 RH 套利准备。T1Q 同时报 RH g32L 已实盘（PID 567998）。
- 实盘机 18.188.1.151 上的 Base 边界（T1Q 给定）：只动 `/home/ubuntu/base/`；不读写 `/home/ubuntu/ohio_research`；不新开 :8548/:9642 连接；用 nice/ionice；不停或重启任何 RH 进程（tmux `c2liq-g32L-*`）；动手前先通知 T1Q 备案。
- **observer 重启等实盘机动作：须用户本人原话授权。** 顾问裁决与同侪转达均不构成授权，T1R 不据此执行。
- 两线共用 Fable 顾问会话 `local_555c2d3e`（实际模型 claude-fable-5-1，10/16 创建，熟悉 T1Q 实盘首单线）。
- 本轮另开的会话 `local_ba3906e4`（标题写着 Fable）实际运行 opus-5-5：启动时指定 Fable 被系统忽略（新会话模型不能高于发起方）。它只写了第一份裁决，之后停止提问，留档不删。
- 覆盖盘点后的前 3 名排序：`COVERAGE_agy/ADVISOR_TOP3_CN.md`（Fable，ead3b87a）。
