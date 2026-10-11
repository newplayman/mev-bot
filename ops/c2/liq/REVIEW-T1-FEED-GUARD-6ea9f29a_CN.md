# 一级审查：tier1/feed-guard @6ea9f29a（2026-10-11T~18:00Z）

结论：**ACCEPT（带部署条件）**。可以部署到新实盘机 18.188.1.151；首次连 feed 仍须一级在场按 §4 执行。

## 1. Rust sidecar `r040-rust-feed` 是否自行重连（交接 §3 缺口）——已关闭
- `rust_liq_feed/src/main.rs`：`FrameInput::Feed(ws::WebSocket::connect(...))` 全文件只有一处，进程启动时调用一次；读循环里 `Close` / IO 错误一律 `return Err(...)` → 进程退出。**进程内部没有任何重连、重试或 sleep 循环**。
- `ws.rs::connect`：DNS 解析出多个地址时依次尝试 TCP（5 s 超时），第一个成功就停；握手不是 101 时返回 `"HTTP upgrade rejected with status {code}"`，能被 `feed_conn_guard._HTTP_4XX_STRICT`（`status 403`）匹配。
- 现网 pinned 二进制的源码 ae23cb93 与 6ea9f29a 之间，`ws.rs` / `main.rs` 的差异不涉及 connect / loop / retry / sleep（`git diff ae23cb93 6ea9f29a` 已过滤核对）。
- 推论：重连只可能来自拉起 sidecar 的 Python 父进程，而这些拉起点都已经接入闸门（见 §2）。

## 2. Python 拉起点
| 位置 | 接入 | 备注 |
|---|---|---|
| `r046_runtime._spawn_segment` | 每个分段 Popen 前先 `acquire`，失败路径和 `_close_segment` 都会 `release` | 4xx 或挑战页 → `record_ban`；`RecorderStop`（本地预算 / 校验）不重连；backoff 按 `retry_after` 等待，rate_cap / banned 直接退出 |
| `r040_sidecar_provider` | 非 mock 模式 Popen 前 `acquire`；退出时 `_scan_log_for_ban` | 队列满时丢最新一条并计数，不再断开连接 |
| `R046-trigger-controller.py`（ops 下）| 不直接连 feed；它拉起的是 `r046_runtime.py`，由后者负责闸门 | **部署时 pack 必须换成带闸门的 r046_runtime + feed_conn_guard + feed_spill_queue，并同步更新 SHA 钉** |
| `R041-START-EVIDENCE/supervise-live.py` | 未接 | 一次性旧证据（"must not retry"），**禁止在新机运行** |
| `tools/shadow/ws_feed.py`、`rhlat_capture_model.py`、`probe_endpoints.py`、`r011_send_prepare.py` | 未接 | 连的是 RPC、BSC 或探测端点，不是 RH 官方 feed；新机不运行 |

## 3. 复跑
`tests/test_feed_conn_guard.py` + r040 / r046_recorder / r028 / feed_recorder / seq_feed 共 **161 passed / 2 skipped / 0 failed**（Mac，python3，5.3 s；conftest 把 ledger 隔离到 tmp）。

## 4. 部署条件（c2-liq 执行，一级验收）
1. 新机只部署代码，**不连 feed**：pack 用 6ea9f29a 的上述 3 个文件重建，trigger-controller 的 SHA 钉同步更新；在新机用 python3.14 venv 跑同一组测试，贴输出。
2. 所有 feed 相关进程以同一用户 `ubuntu` 运行，不设置 `FEED_CONN_LEDGER`（统一用 `/home/ubuntu/.feed_conn_ledger.json`）；部署后执行 `python3 -m scripts.liq_wsnet.feed_conn_guard status`，确认 banned=null。
3. 规格里写明最坏连接数：每小时最多 6 次尝试，同时最多 1 个连接，出现 4xx 后 0 次。
4. 首次连接：一级在场，单连接只读录制，人工观察 10 min 稳定后才开长录制；只要出现 4xx 或挑战页就永久停止并通知一级，**不得再探测**。
5. `FEED_FROZEN.json` 由一级在首次连接前移除或改写，c2 / t2 不得自行解冻。

## 5. 非阻断跟进（以后再改）
- lease 记录的是 Python 父进程 PID；如果父进程被 SIGKILL 而 Rust 子进程还活着，ledger 会把这个名额当成已释放，理论上可能出现第 2 个连接。建议在 lease 中同时记录子进程 PID，或拉起时加 `PR_SET_PDEATHSIG`，让父进程死后子进程也退出。
- 现在的闸门是代码级的，需要调用方主动接入；临时脚本（websocat / curl）可以绕过。新机上禁止临时手工连 feed。
