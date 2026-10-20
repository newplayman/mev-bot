# 一级验收：RH shadow v3（2026-10-19T16:0xZ，T1S）

**结论：PASS（附 3 条备注）。可交用户一条命令常驻启动。**

执行：agy gemini-3.8-flash high，run1 因端点 500 中断，run2 完成（`agy_rc=0`，`TASK_STATUS: DONE`，本地提交 `89224083e`，未 push）。

## 一级独立复核（均为一级自己在 amd-mi50 上实跑）
| 项 | 结果 |
|---|---|
| v2 目录未被改动 | 全部文件 mtime ≤ 14:44Z，sha 与 T1R 报告一致 |
| v3 配置与 predict.py | 与 v2 原件逐字节一致（predict.py `ce75ebcf…0c6e`、markets_83 `b43ddd72…`、market_borrowers `123aaa5f…`、initial_borrowers `069cf16b…`） |
| v3 主程序 | `rh_shadow_observer_v3.py` sha `bc1304c7a7a813e67501360ae79b96a59ed937401ee3ff704478c1114d8f1e06` |
| 发送/签名代码 | grep `sendRawTransaction / eth_sendTransaction / private_key / sign_transaction / eth_account / secrets` 零命中 |
| 单元测试 | `python3 test_v3.py`：5 项 OK |
| 第 3 项新口径（ws newHeads，每秒首块） | 1,010 秒内 985 个首块样本，全部 `source=ws`，无重复秒；lag_first：min 219 ms / p10 276 / p50 344 / p90 632 / max 2,190 ms |
| 主机时钟 | `NTPSynchronized=yes`；chrony 不可用 |
| 快车道 | 唯一近线仓位 `0x80b23b59…` HR 1.001649（上午 1.00175），已写首见 |
| 前向窗口抓取回放 | 块 86652474 窗口 gz 143,823 字节 |
| 残留进程 | 无 |
| CLI | `--help` 正常；输出路径按脚本目录（`HERE`）解析，与 cwd 无关 |

## 第 3 项的口径（必须照此引用）
lag_first 是"家庭节点观测链路"的上界：本机时钟偏差 + 排序器到家庭节点的传播 + 排序器切块相位。**不是发送延迟，也不代表 Ohio 发送机。** 中位 344 ms、最小 219 ms 与顾问"发送机必须在 Ohio、家庭路径划掉"一致。v2 的 `clock_offsets.jsonl` 作废（相位伪影）。

## 备注
1. agy 报告"文件 sha 清单"中 markets_83 / initial_borrowers / market_borrowers 三个值写错（实际文件与 v2 一致，以本表为准）。
2. 主循环 RPC 预算 2,000,000 次且**重启后计数归零**；按每轮约 450 次 / 约 200 秒，加快车道与前向扫描，约 6 天会触发 `RPC_BUDGET_EXCEEDED` 自停并写 STOP，届时重启一次即可。后续可改为按日重置（小改动，未派）。
3. head timing 同时写 `head_timing.jsonl` 与 `head_timing_YYYYMMDD.jsonl`（重复），每天约多 12 MB，`/data2` 余 664 GB，不影响。
