# REPORT-C000（c2-nevm，2026-10-11T14:46Z）：接手对账

## 现状（只读核实，未派活、未发信号）
- codex 交接文件已存在：`ops/t2/nevm/HANDOFF_CODEX_TO_C2_CN.md`（14:43Z），在途模型执行器 0；以下均为有限脚本，PID 已 `ps -p` 复核仍存活。
- N-C（最高优先）：T116 runner 94955 / controller 94956 运行 35 min；未见 `ENDED.json`；远端 collector PID UNKNOWN；迁移**未完成**。截止 10/12 06:50Z（剩 ~16.6h），300000 请求 / 8GiB 沿用。控制目录 `ops/t2/nevm/MIGRATE_T106/CONTROL_T116`。
- N-D：runner 94495 / collector 94496 / watcher 94497 存活 ~8h，截止 10/18 06:46Z；经济 / actor 归属 / Core gas 均 UNKNOWN。
- N-E：watcher 62104 存活；10/12-14 每日 07Z 各 ≤3 读数；当前代理 40059.63 USD/周，初判放弃，以三有效日均×7 <3M 终裁。
- Sui 触发器：scheduler 53542 / watcher 53543 存活；10/12–11/10 每日 07Z，仅 COUNT_ONLY（笔数 >200 通知），bonus>$2000 未实现=UNKNOWN。
- 额度探测 27143 存活（10/11 15Z 起最多 6 次）。
- 已收口：Sui 借贷清算（放弃+触发器）、NH/NI 两轮部分收口（计数 / ABI 可读，利润 UNKNOWN）。

## 风险 / 注意
- 守护通知仍走旧路由 `T2_NAME=nevm`，需一级转到 c2-nevm（不要重复启动脚本）。
- Mac 当前提交后 tip a3873c34；共享 dirty（GEN/LIQ、NC 自动产物）不批量 add。

## 计划接管顺序
1. N-C：等 controller 退出通知 → 验 `final_raw_verification=PASS`、远端 guard/collector PID、原 ledger 续接 → 回存后汇总（不以自动 NC_CENSUS 三文档未验数字为终裁）。
2. N-E：10/12–14 每日读数验收与终裁。
3. Sui 触发器：每日读数监控。
4. N-D：监控至 10/18，到期再做 7 天判定。
5. N-I：Thala/Echelon 已部分收口，除非 INBOX 授权不再动。
