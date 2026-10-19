# Base S0 召回审计的前置发现：我方侧记录在窗口内基本为空（2026-10-19）

性质：只读核实。数据来自 T1Q 的只读导出 `exports-t1q/base-s0-recall-20261019/base-s0-observer-20261019T1115Z.tar.gz`（sha256 `7e0d91c1481d4c90dfbc232894b697e31ce985697aa9de2dd7425b3770993f76`，一级复算一致，16 个文件）。一级未连实盘机，未动任何进程。

## 1. 结论

顾问把 Base Morpho S0/S1 排为非主线里"离实盘最近"的一条，前提是"S0 影子已连跑 3 天、观察器 10/16 起稳跑"。**这个前提不成立**，因此按原计划的召回审计做不出来：审计需要逐笔对照我方记录，而窗口内我方侧几乎没有记录。

## 2. 实测读数（导出文件逐项）

| 文件 | 行数 | 最后一条记录 |
|---|---|---|
| `run_7d/out/positions_liq.jsonl` | 3,188 | 2026-10-16T06:52:52Z |
| `run_7d/out/morpho_events.jsonl` | 26,479 | 2026-10-16T08:01:39Z |
| `run_7d/out/liquidations.jsonl` | **2** | 块 52563362 |
| `s0/candidates.jsonl` | **0** | 从未产出过任何候选 |
| `s0/loop_stats.jsonl` | 221 | 2026-10-18T08:19:43Z |
| `s0/candidate_loop_heartbeat.json` | — | 2026-10-19T11:13:27Z，`line_no` 3188 = `total_lines` 3188 |

- 观察器自 2026-10-16T08:01Z 起停止写入（T1Q 确认盒上已无该进程）。
- S0 候选循环仍报 `status: running`（心跳 10/19 11:13Z），但它读的输入文件自 10/16 起不再增长，`positions_offset.json` 停在 10/18T08:19Z。即进程活着，在空转。
- `s0/s0.log` 末行：`{"broadcast": false, "errors": 139713, "frames": 1518852, "positions": 171, "signed": 0, "status": "stopped_connection_budget", "reason": "six connections in one hour"}`。S0 的数据侧按连接预算自停，这是守护规则按设计生效，不是新故障。
- `s0/s0_candidate_loop.alerts.jsonl` 共 553 条，10/18 多次触发限流闸：`hourly request cap 2400 reached`、`request cap 120 reached for this round`。
- **`signed: 0`、`candidates.jsonl` 0 行**：S0 至今没有产出过一条"本可发送"记录。这与 10/12 顾问第 9 次交流记录的"S0 仍为 0"一致，已持续一周。

## 3. 方案 (a)（聚合器 AnswerUpdated 触发）

T1Q 核查 S0 运行代码 `tools/base_liq`：没有任何 AnswerUpdated / aggregator 引用 → **未部署**。此前标记的 UNKNOWN 由此确定为"未部署"。

## 4. 对排序的影响

- Base 线的真实状态不是"离实盘最近"，而是"数据管线断了，且从未产出候选"。链上真实清算的采集（`BASE_RECALL/`）仍有意义，可作为基准；但"召回率"在当前窗口只能得出接近 0，而这反映的是我方监控中断，不是机会不存在，也不构成策略否证。
- 要让 Base 线重新具备可评估性，前置条件是修复数据管线（观察器重启或改为拉取式补齐），并把方案 (a) 的缺口补上。**在实盘机上重启观察器会新开一个外部连接，需用户单独授权；T1R 与 T1Q 都未执行。**

## 5. 不变的部分

- 未连实盘机，未启停任何进程，未读密钥，未发交易。
- 导出包解到隔离目录读取，原包与 sha256 保留。
