unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.

# C011 feed 闸门 mock-server 沙盒测试（顾问条件②③，离线，严禁连真实 feed）

GOAL：在本机用 mock WebSocket server 验证 feed 闸门（tier1/feed-guard @6ea9f29a：`scripts/liq_wsnet/feed_conn_guard.py`、`r046_runtime.py`、`r040_sidecar_provider.py`、Rust sidecar `rust_liq_feed/`）在各种服务端异常下的行为，并给 Rust 握手加上 User-Agent。交付 `ops/c2/liq/REPORT-C011-FEEDGUARD-MOCK.md`（≤25 行）。

CONTEXT
- 工作树（当前目录）：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-c2liq-fgmock`（分支 c2liq/feedguard-mock，基于 6ea9f29a）。一级审查：ART 分支 `ops/c2/liq/REVIEW-T1-FEED-GUARD-6ea9f29a_CN.md`（§1 Rust 无内部重连；§2 拉起点；§4 部署条件；§5 跟进项）。
- Rust 握手在 `rust_liq_feed/src/ws.rs` 约 215 行（只有 GET / Host / Upgrade / Connection 等头，**没有 User-Agent**）。
- feed URL 来自环境变量（config `rust_feed_url_env`）；mock 只能监听 127.0.0.1。

要做
1. 条件③：ws.rs 握手加 `User-Agent` 头（可配置，默认一个正常客户端字符串，例如 `rh-feed/1.0`；写明默认值，最终字符串由一级定），加单测断言握手报文含该头。
2. mock server（Python，127.0.0.1 随机端口），场景：(a) 握手成功后立即断开；(b) 101 后立刻 TCP reset；(c) HTTP 429（带 / 不带 Retry-After）；(d) HTTP 403；(e) Cloudflare 挑战页（200/403 + HTML "Just a moment" / "cf-chl"）；(f) 正常推送若干帧后服务端关闭；(g) kill switch（按闸门现有机制，例如 STOP 文件 / 信号）在运行中触发。
3. 用真实闸门代码路径（Python 父进程 + 编译出的 Rust sidecar，指向 mock URL；ledger 用临时目录，`FEED_CONN_LEDGER` 指向 tmp，绝不触碰 `/home/ubuntu/.feed_conn_ledger.json`），断言：
   - 重连间隔 ≥ 闸门规定（≥30 s 起指数退避，封顶 10 min；一级要求"≤1 次 / 5 min"——若现规格 30 s 起步与之冲突，如实报告两者差异，并给出把最小间隔提到 300 s 的最小改动与测试，不擅自改闸门默认值以外的逻辑）；
   - 每小时硬上限（≤6 次尝试）；同时 ≤1 个连接；
   - 任何 4xx 或挑战页 → `record_ban`，之后 0 次连接（永久停，直至人工清除）；
   - kill switch 生效后无新连接；
   - Rust 子进程无内部重连（每进程 1 次连接）。
   为了不真等几十分钟，允许通过可注入时钟 / 配置缩短时间，但断言要按真实参数换算并在报告中说明。
4. 跑 tests/test_feed_conn_guard.py 等原有测试回归。

纪律：**严禁连接任何真实 RH feed / websocket / 外网 feed 端点**（mock 仅 127.0.0.1）；不发交易；不碰密钥；禁止删除。Mac 上 cargo 构建用 `CARGO_BUILD_JOBS=2`。do NOT use run_in_background / background shells（mock server 可在测试进程内用线程启动，测试结束即关）; run everything in the foreground and finish. 不要 git push；`git add <具体路径>`，message 以 `liq: C011 feedguard mock` 开头。
DELIVERABLES：UA 改动 + mock 测试套件（`tests/test_feed_guard_mock.py` 或同等）+ 报告（场景 × 断言结果表、实测连接次数 / 间隔、与"≤1 次 / 5 min"的差异、cargo 与 pytest 输出）。
