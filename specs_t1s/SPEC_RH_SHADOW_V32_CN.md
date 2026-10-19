# SPEC RH_SHADOW_V32：shadow 在自有节点上"量大管饱"提速（只读观察器）

你是执行器。直接执行，不要只输出计划、不要等待审阅、不要后台运行。报告用简体中文。

## GOAL
观察器只连用户自有的家庭 RH 节点（amd-mi50 本机，不计费）。去掉照搬公共 RPC 的保守限速，让数据尽快尽多：
1. **删除全部 RPC 预算上限**（进程累计 / 按日 / 单轮），计数器只保留作统计写入 checkpoint 与日志。
2. **主循环提速**：取消 `MIN_RPC_INTERVAL = 0.42` 的单并发限速；仓位审计改为线程池并发（默认 8 路，命令行 `--concurrency` 可调）并尽量用 JSON-RPC 批量请求（单批 ≤ 50）。目标：一轮 178 个仓位 **≤ 15 秒**（现为约 190 秒）。轮间休眠由 5 秒改为 1 秒。
3. **快车道**：HR < 1.005 的仓位由每 10 秒改为**每 2 秒**复查。
4. **唯一保留的护栏**：节点 head 落后 wall clock > 50 块（约 5 秒）时，并发降到 1 并休眠 5 秒再查；恢复后自动回到设定并发。写 `alerts.jsonl` 一行。

## CONTEXT
- 底本：本工作树 `reports/rhinc_t1s_20261019/RH_SHADOW_V31_agy/rh_shadow_observer_v31.py`（v3.1，已含 head timing 单文件修正）。若该文件不存在或其报告非 DONE，改以 `reports/rhinc_t1s_20261019/RH_SHADOW_V3_agy/rh_shadow_observer_v3.py` 为底本，并顺带完成 v3.1 的 head timing 单文件修正。
- 其余逻辑（粉尘门禁、去重、第 4/5 项指标、HeadTimingTracker ws、ForwardLiquidationCapture、看门狗、SIGTERM 写 STOP、检查点续跑、predict.py sha 校验）全部保持不变。
- `predict.py` 不得改动（sha `ce75ebcf5cea35465208cfae3c7d106c89af3a025c2cb40b52e45fcb2df40c6e`）。
- **v3 正在 amd-mi50 常驻运行（PID 1177145），不得停止、重启、发信号或修改其目录内任何文件。**

## TARGET / CWD
- 本地工作树：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-t1s-shadowv3-20261019`。
- 新文件：本地 `reports/rhinc_t1s_20261019/RH_SHADOW_V32_agy/rh_shadow_observer_v32.py`、`test_v32.py`。
- 远端只允许新建 `/data2/rh_morpho_shadow_v32_staging_20261019/`（从 v3 目录 `cp -a` 复制 predict.py 与三个 json 配置）做测试。

## 测试（全部前台）
1. `test_v32.py`（纯本地）：无预算上限时不抛预算错误；节点落后时降并发并写 alert、恢复后回升；快车道间隔 2 秒；head timing 只写日期文件。贴输出。
2. 远端 staging 跑 `python3 rh_shadow_observer_v32.py --rounds 3`：贴每轮耗时（目标 ≤ 15 秒）、每轮 RPC 次数、审计仓位数（应与 v3 一致约 178）、粉尘过滤数（应约 14），以及运行期间节点 head 落后的最大值。
3. 贴 `diff -u` 相对底本的改动统计与关键 hunk。
4. 测完贴 `ps -eo pid,args | grep rh_shadow_observer | grep -v grep`：应只有原常驻 PID 1177145。

## CONSTRAINTS（硬线）
- 只读观察：不读密钥、不签名、不构造或广播交易、不部署。
- 只连 amd-mi50 本机 `127.0.0.1:8547/8548`；禁止连实盘机 18.188.1.151、Ohio 节点、任何官方 feed、任何外部 RPC。
- 只新建不删除：禁止 `rm`/`rm -rf`/`kill`/`pkill`；不得改动 v2、v3 目录。
- 不启动任何后台常驻进程（禁止 setsid/nohup/&/tmux/screen/cron）。
- 不 push。

## DELIVERABLES
- 本地 `reports/rhinc_t1s_20261019/RH_SHADOW_V32_agy/`：`rh_shadow_observer_v32.py`、`test_v32.py`、`REPORT_V32_CN.md`（改动说明、四项测试原始输出、sha256）。
- 本地提交：`git add` 该目录与本 spec，`git commit -m "perf(t1s): shadow v3.2 - no RPC budget on own node, concurrent audits, 2s fast lane, node-lag backoff"`。

最后一行输出：`TASK_STATUS: DONE` 或 `TASK_STATUS: PARTIAL <原因>`。
