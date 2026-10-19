# SPEC RH_SHADOW_V31：shadow v3 两处运维小修（只读观察器）

你是执行器。直接执行，不要只输出计划、不要等待审阅、不要后台运行。报告用简体中文。

## GOAL
对已验收的只读观察器 `rh_shadow_observer_v3.py` 做两处小修，产出 v3.1 文件，供用户之后重启替换：
1. 主循环 RPC 预算由"进程累计 2,000,000 次"改为"**按 UTC 日重置，每日上限 1,000,000 次**"（本机节点，不计费）。到达日上限时**不退出**：写一行 `alerts.jsonl`（`RPC_DAILY_BUDGET_REACHED`），休眠到下一个 UTC 日零点后继续。单轮上限 2,500 次保持不变。
2. head timing 只写按日轮转的 `head_timing_YYYYMMDD.jsonl`，不再同时写 `head_timing.jsonl`（去掉重复）。为兼容旧读取方，保留读取侧逻辑但不再写旧文件。

## CONTEXT
- 现行文件：本工作树 `reports/rhinc_t1s_20261019/RH_SHADOW_V3_agy/rh_shadow_observer_v3.py`（sha256 `bc1304c7a7a813e67501360ae79b96a59ed937401ee3ff704478c1114d8f1e06`），与 amd-mi50 `/data2/rh_morpho_shadow_v3_20261019/rh_shadow_observer_v3.py` 相同。相关位置：约 108–109 行 `MAX_TOTAL_RPC_CALLS / MAX_CYCLE_RPC_CALLS`；约 177–196 行 RpcClient 计数与抛错；约 88 行 `HEAD_TIMING_FILE`；运行主循环中 `BudgetExceededError` 分支。
- **该进程正在 amd-mi50 上常驻运行（PID 1177145），不得停止、重启、发信号或修改其目录内任何文件。**
- `predict.py` 不得改动（sha `ce75ebcf5cea35465208cfae3c7d106c89af3a025c2cb40b52e45fcb2df40c6e`）。

## TARGET / CWD
- 本地工作树：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-t1s-shadowv3-20261019`。
- 新文件：本地 `reports/rhinc_t1s_20261019/RH_SHADOW_V31_agy/rh_shadow_observer_v31.py` 与 `test_v31.py`。
- 远端只允许新建目录 `/data2/rh_morpho_shadow_v31_staging_20261019/`，把 v3.1 文件与配置副本（从 v3 目录 `cp -a` 复制 predict.py 与三个 json）放进去做测试。

## 测试（全部前台、离线或短时）
1. `test_v31.py`（纯本地无 RPC）：模拟计数跨 UTC 日自动归零；到达日上限写 alert 且不抛退出；单轮上限仍抛 `CycleBudgetExceededError`；head timing 只写日期文件。贴输出。
2. 远端在 staging 目录跑 `python3 rh_shadow_observer_v31.py --rounds 1`，贴日志尾部，确认生成 `head_timing_YYYYMMDD.jsonl` 而无 `head_timing.jsonl`。
3. 贴 `diff -u rh_shadow_observer_v3.py rh_shadow_observer_v31.py` 的统计（改动行数）与关键 hunk。
4. 测完贴 `ps -eo pid,args | grep rh_shadow_observer | grep -v grep`：应只有原常驻 PID 1177145 一个。

## CONSTRAINTS（硬线）
- 只读观察：不读密钥、不签名、不构造或广播交易、不部署。
- 只连 amd-mi50 本机 `127.0.0.1:8547/8548`；禁止连实盘机 18.188.1.151、Ohio 节点、任何官方 feed、任何外部 RPC。
- 只新建不删除：禁止 `rm`/`rm -rf`/`kill`/`pkill`；不得改动 `/data2/rh_morpho_shadow_v3_20261019/` 与 v2 目录。
- 不启动任何后台常驻进程（禁止 setsid/nohup/&/tmux/screen/cron）。
- 不 push。

## DELIVERABLES
- 本地 `reports/rhinc_t1s_20261019/RH_SHADOW_V31_agy/`：`rh_shadow_observer_v31.py`、`test_v31.py`、`REPORT_V31_CN.md`（改动说明 + 四项测试原始输出 + sha256）。
- 本地提交：`git add` 该目录与本 spec，`git commit -m "fix(t1s): shadow v3.1 - daily RPC budget reset, single dated head-timing file"`。

最后一行输出：`TASK_STATUS: DONE` 或 `TASK_STATUS: PARTIAL <原因>`。
