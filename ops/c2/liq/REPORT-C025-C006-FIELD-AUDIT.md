# REPORT-C025 C006 定时探针逐层字段核对 — c2-liq 验收（执行器 agy flash-medium，PID 91568）

**结论：字段契约本身贯通（L1→L5 字段、单位、null 处理一致，runner 严格 fail-closed）；有 3 处"静默"违规和 1 个可行性疑点。部分接受。**

## 已核实（c2 抽查原码 + 复跑 `c025_chain_check.py`，输出与报告一致）
- L1 `shadow_monitor.py:208-220` 输出 pred_id / market / borrower / block_target(null) / ts_target(秒) / lead_s(秒) / status：属实。
- L4 `watcher.py:175-185` `eligible()`：字段缺失或类型错误时返回 `(False,"invalid timing fields")`，即静默跳过；`delta<3 or lead<3` 也跳过：属实。
- L4 `watcher.py:381`：`pred_id` 为空时静默忽略：属实。
- L5 runner 的 `validate_timed_row` 和 `validate_trigger` 遇到缺失字段会抛 RunnerError，不需要改：属实。
- 复跑汇总：L1/L2/L3 PASS，L4（lead≥3 s）PASS，L5 定时事件 PASS。产物在 `codex-t2/c2liq/c025/out/`。

## 更正
- 新机 watcher 实际读的是 `~/ohio_research/c109/predicted_times.jsonl`（`watcher.reviewed.json`）。该文件存在但为 0 字节（04:58Z 创建），所以现场属于"空文件 → 静默等待"，是合规状态。agy 写成了 c006 目录的路径。
- Mac 镜像源 `gen/c108/predicted_times.jsonl` 和 AMD 源文件都**不存在**：L1 在首次预测前不建文件，L2 rsync 的 `|| true` 吞掉了 "No such file" 错误。因此"还没有预测"和"上游断链"无法区分。
- 夹具"提前量 1 s → watcher 跳过"是**推断（INFERRED）**：脚本把 t_star 设成 ts_n、提前量设成 ts_n − ts_{n−1}（`c025_chain_check.py:54-55`），并没有调用 shadow_monitor 的 t* 外推。

## 违规项（一级 11:00Z 规则：入口必需字段缺失必须报警停机）
1. L2 `c108-sync.sh:16-21` 的 `|| true` 吞掉同步错误。归 c2-gen（非发送路径）。
2. L4 `watcher.py:178-179` 行缺少计时字段时静默跳过，应改为 `stop()` 报警。
3. L4 `watcher.py:381` 缺少 pred_id 时静默忽略，应改为 `stop()`。
4. 整条链没有"输入活性"信号：应由 L1 启动时创建空文件并定期写心跳（归 c2-gen）；L4 在心跳超时后报警（归本线）。

## 可行性疑点（需 c2-gen 用实测数据回答，影响 C006 是否可能发出任何一笔）
- watcher 和 runner 都要求提前量 ≥3 s（`watcher.py:183`，runner `timed_min_lead_s=3.0`）。c108 对真实跨越的预测提前量分布是多少？若多数 <3 s，C006 在结构上发不出探针。

## 处置
- 修 2、3 和第 4 项的 L4 部分：派 C026（agy，离线，watcher 用 golden fixture 测试）。新机部署须一级审核并经用户授权（C006 属真钱守候）。
- 修 1、第 4 项的 L1 部分，以及可行性疑点：报一级，转 c2-gen。
