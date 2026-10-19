# 续跑说明（run2）
上一次执行因模型端点 500 错误中断。已存在：远端 /data2/rh_morpho_shadow_v3_20261019/ 里有 initial_borrowers.json、market_borrowers.json、markets_83.json、predict.py 四个文件；本地交付目录里有同样四个文件。**在原目录里继续，不要删除或重建目录**，从"要做的改动"第 1 项开始写 rh_shadow_observer_v3.py（以 v2 的 rh_shadow_observer.py 为底本复制后修改）。先核对远端 predict.py 的 sha256 仍为 ce75ebcf5cea35465208cfae3c7d106c89af3a025c2cb40b52e45fcb2df40c6e。

# SPEC RH_SHADOW_V3：RH Morpho shadow 第 3 版（修第 3 项指标 + 前向清算窗口落盘 + 近线快车道）

你是执行器。直接执行，不要只输出计划、不要等待审阅、不要后台运行。全部报告用简体中文。

## GOAL
基于已验收的 shadow v2，做出可由用户**一条命令**启动常驻的 v3：
1. 替换错误的"第 3 项 对时能力"指标；
2. 前向捕获每一笔新清算事件的边界窗口原始数据（供离线竞争者普查复用）；
3. 对接近越线的仓位加快车道复查。

## CONTEXT（自包含）
- v2 代码与配置（只读参考，不得修改）：amd-mi50 `/data2/rh_morpho_shadow_v2_20261019/`，主程序 `rh_shadow_observer.py`（sha256 `151482a2…eb70`），预测引擎 `predict.py`（sha256 `ce75ebcf5cea35465208cfae3c7d106c89af3a025c2cb40b52e45fcb2df40c6e`，**v3 必须原样复用、不得改动**），`markets_83.json`、`market_borrowers.json`、`initial_borrowers.json`。本地副本在本工作树 `reports/rhinc_t1r_20261019/RH_SHADOW_agy/`。
- **v2 第 3 项的错误（一级已核）**：`rh_shadow_observer.py` 约 458–465 行，每轮（约 194 秒）只在轮询开头取一次 `time.time()` 减 head 块 `block.timestamp`。RH 时间戳是**整秒**、约 10 块共享一秒，所以任一块"到达−时间戳"天然在 [0,1) 秒均匀分布，再叠加 0.42 秒轮询间隔。实测仅 3 个样本 0.6343/0.6965/0.7587，严格等差 +0.0622（=194.06 秒周期对 1 秒取模），**不是延迟测量**。
- 正确口径：只看"**每秒首块**"（该块 timestamp > 前一块 timestamp）。`lag_first = 本机收到该块的时刻 − 该块 timestamp`。它是"本机时钟偏差 + 排序器到家庭节点的传播 + 排序器切块相位"的**上界**，**不是发送延迟**，也不代表发送路径。
- 节点：amd-mi50 本机 Nitro，HTTP `http://127.0.0.1:8547`，WebSocket `ws://127.0.0.1:8548`（已在监听）。主机 NTP 已同步（`timedatectl` 显示 synchronized: yes）。
- Morpho：`0x9D53d5E3bd5E8d4Cbfa6DB1ca238AEA02E651010`；Liquidate 事件 `Liquidate(bytes32 indexed id,address indexed caller,address indexed borrower,uint256,uint256,uint256,uint256,uint256)`，topic0 自己算。

## TARGET / CWD
- 远端新目录：`/data2/rh_morpho_shadow_v3_20261019/`（把 v2 的代码与配置**复制**过来再改；不得改 v2 目录里任何文件）。
- 本地工作树：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-t1s-shadowv3-20261019`；本地交付目录（新建）`reports/rhinc_t1s_20261019/RH_SHADOW_V3_agy/`。

## 要做的改动
1. **HeadTimingTracker（替换第 3 项）**：独立线程，优先 `eth_subscribe newHeads` 走 `ws://127.0.0.1:8548`（Python 无 websocket 库时：先查 `python3 -c "import websockets"` / `import websocket`；都没有则用单独的 HTTP 客户端每 25 ms 轮询 `eth_blockNumber`，新块再取 header）。收到时刻用 `time.time_ns()`，在收到消息的第一时间取。
   - 写 `head_timing.jsonl`：只写"每秒首块"行 `{block, ts, arrival_ns, lag_first_ms, source: ws|poll}`；另每 100 块抽 1 行普通块（标 `kind: sample_any`），文件按 UTC 日期轮转（`head_timing_YYYYMMDD.jsonl`）。
   - 滚动 1 小时统计 `n, min, p10, p50, p90, max`，写入 checkpoint 与每轮日志。
   - 每小时调用一次只读 `timedatectl show -p NTPSynchronized -p TimeUSec`，若有 `chronyc tracking` 也记录，写 `clock_sync_host.jsonl`。
   - 保留 v2 的 `clock_offsets.jsonl` 但在报告与日志中标注 `DEPRECATED_NOT_LATENCY`，不得再作为结论引用。
   - 该线程自己的请求计数与上限（每天 ≤ 4,000,000 次，本机节点），不计入主循环的 2,000,000 预算；ws 断线指数退避重连，上限 60 秒；连续失败写 `alerts.jsonl`。
2. **ForwardLiquidationCapture**：每 30 秒用 `eth_getLogs`（address=Morpho，topic0=Liquidate，**全部市场**，单次 ≤2,000 块）扫新块。每个新事件：
   - 记 `forward_events.jsonl`：`{tx, log_index, block_N, ts_N, market_id, caller, borrower, repaidAssets, seizedAssets, tx_from, tx_to, tx_index}`；
   - 待 head ≥ N+15 后，抓窗口 `[N−30, N+10]` 每块 `debug_traceBlockByNumber(callTracer)` + `eth_getBlockByNumber(full)` + 回执，压缩存 `forward_windows/<N>_<tx前10位>.json.gz`；
   - 与 `predictions.jsonl` 按 borrower 匹配，记该仓位是否被我方预测过、首次预测时刻与 T\*、`lead_seconds`（"我们是否提前看见"）。
3. **FastLane**：非粉尘、`HR < 1.005` 的仓位每 10 秒复查一次（复用 v2 的健康度计算与 predict.py），仅在 HR 跨 1.0000、T\* 改变或首见时写 `fastlane.jsonl`。
4. 其余全部沿用 v2：粉尘四重门禁、去重、第 4/5 项指标、输出停滞看门狗、节点落后退避、连续 RPC 失败熔断、SIGTERM 原子写 STOP、检查点续跑、启动校验 predict.py sha256。v3 另把自身 sha256 写进启动日志。
5. 新增运行模式：`--head-timing-only --duration <秒>`（只跑 HeadTimingTracker，到时退出并打印统计），`--rounds N`（前台跑 N 轮后退出），`--daemon`（常驻；**你不得用这个模式启动**）。

## 测试（全部前台）
1. 离线单元测试 `test_v3.py`（纯本地，无 RPC）：用合成 header 序列验证"每秒首块"判定、lag 计算、滚动分位数、日期轮转、ForwardLiquidationCapture 对合成日志的去重与 N+15 等待逻辑。贴 `python3 test_v3.py` 输出。
2. 远端实测 A：`python3 rh_shadow_observer_v3.py --head-timing-only --duration 600`（10 分钟，期望 ≥550 个每秒首块样本），贴统计与 source。
3. 远端实测 B：`python3 rh_shadow_observer_v3.py --rounds 2`，贴日志尾部、checkpoint 关键字段、粉尘/去重行为与 v2 一致的证据。
4. ForwardLiquidationCapture 回放测试：对历史已知事件块 `86652474`（tx `0x50d05609626bb9c2fa7d2d0e19e8618e156a25f4503599ea0d347b16ea398b08`）用 `--capture-test-block 86652474` 跑一次窗口抓取，贴生成的 gz 文件大小、块数与该事件 tx 的 tx_index（应为 1）。
5. 测完确认无残留进程：贴 `ps -eo pid,args | grep rh_shadow_observer | grep -v grep` 的输出（应为空）。

## CONSTRAINTS（硬线）
- 只读：不读密钥、不签名、不构造或广播交易、不部署；第 4 项 calldata 仍"只构造不发送、构造后立即丢弃"。
- 只连 amd-mi50 本机 `127.0.0.1:8547/8548`。**禁止**连实盘机 18.188.1.151、Ohio 节点、任何官方 feed、任何外部 RPC。
- `nice -n 10`，内存 ≤2 GB，主循环单并发与 ≥0.42 秒间隔保持不变。
- 只新建、不删除：**禁止 `rm`/`rm -rf`**；不得修改 `/data2/rh_morpho_shadow_v2_20261019/`、`/data2/rh_compete_20261019/` 及 T1R 的任何文件。
- **不启动任何后台常驻进程**（禁止 setsid/nohup/&/tmux/screen/cron/systemd）。常驻由用户本人启动。
- 不 push。缺数据记 `UNKNOWN`，不填 0。

## DELIVERABLES
- 远端 `/data2/rh_morpho_shadow_v3_20261019/`：`rh_shadow_observer_v3.py`、原样 `predict.py`、配置文件、`test_v3.py`、测试输出。
- 本地 `reports/rhinc_t1s_20261019/RH_SHADOW_V3_agy/`：代码副本、`REPORT_RH_SHADOW_V3_CN.md`（改动说明、四项测试原始输出、第 3 项新口径的解释与局限、文件 sha256）、`LAUNCH_CN.md`（给用户的**一条**启动命令、状态查看命令、停止命令，命令里写绝对路径，用 `setsid nohup nice -n 10 python3 ... --daemon >> daemon_stdout.log 2>&1 < /dev/null &` 形式，但**你自己不要执行**）。
- 本工作树本地提交：`git add` 交付目录与本 spec，`git commit -m "feat(t1s): RH shadow v3 - first-of-second head timing, forward liquidation window capture, fast lane"`。

最后一行输出：`TASK_STATUS: DONE` 或 `TASK_STATUS: PARTIAL <原因>`。
