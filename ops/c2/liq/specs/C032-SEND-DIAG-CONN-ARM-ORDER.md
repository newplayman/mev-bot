# C032 发送路径可观测性 + 空闲连接重建 + 激活顺序（一级 16:4xZ；执行器 codex t2-liq）

**只写代码和测试；不运行生产入口、不部署、不连 feed、不签真实交易、不发送。** 背景见 `ops/c2/liq/REPORT-C031-BATCH1-RUN-DIAG.md`。

改动（每一处都要标明是否落在 SHA 钉住的文件里：不可变 runner `r028_trigger_runner.py` 99f9b550…、transport `r011_send_prepare.py`、v2 包与 controller 6c0621dc/200e74e8 系。凡改到钉住的文件，交付时列出文件名和新 sha256，并更新 manifest）：
1. **route_send 失败时可观测**：`r028_trigger_runner.py:902-906` 的 `except Exception` 分支在 journal 的 UNKNOWN 行里追加以下字段：`error_type`（异常类名）、`http_status`（若有）、`response_body_head`（前 512 字节，UTF-8 replace，**不得包含请求体、raw tx 或任何认证头**）、`elapsed_ms`、`connection_reused` / `socket_age_s`（若 transport 有这些元数据）。transport `r011_send_prepare.py:405` 对 HTTP ≥400 时要读取有界响应体（复用 `_read_bounded`），并挂到异常上，供 runner 记录。仍然 fail-closed、不重发。
2. **发送前空闲连接重建**：transport 在 `is_send` 请求前，如果该 endpoint 的已有连接空闲时间（上次成功收发距今）超过阈值（默认 15 s，可配置），先关闭并新建连接，再发送。**不重发同一笔**，发送仍只尝试 1 次。读请求行为不变。
3. **激活顺序**：任选其一并说明理由——(a) controller 先完成 arm / 预签名，再调用 `start_single_feed_and_recorder()` 连 feed；或 (b) arm 的那一刻把触发队列一次性清空，只计数（journal 写 1 行 `PRE_ARM_DRAIN count=N`），不再逐条写 TRIGGER_STALE。时间闸门（armed / 50 ms / seqdiff）保持不变。
4. 测试（正例用真实录制 golden fixture `ops/c2/liq/tests/fixtures-c024-golden-event.json` 或 c024 夹具；反例可以手写）：
   - fake transport 返回 403 带正文 "error code: 1010" → journal 的 UNKNOWN 行带 http_status=403 和正文前缀，且不含 raw tx；
   - 抛 RemoteDisconnected → 有 error_type；
   - 空闲超过阈值 → 发送前确实新建了连接（断言 connection id 变化），发送次数 =1；
   - 激活顺序：feed 事件早于 arm 时，不再产生逐条 STALE（方案 b：只有 1 行 drain 计数），arm 之后的新鲜事件正常触发；
   - 原有 `test_c020_controller.py`、`test_c024b_import_failrate.py`、`test_make_c020_batch1_config.py` 全过（E2E 慢测试可只跑一次，并贴尾行）。
5. diff 尽量小；参数（金额、延迟、批次、预算、闸门阈值）不动。

交付：`ops/t2/liq/REPORT-C032.md`（≤30 行）：改动文件列表，每个文件旧 → 新 sha256（特别标出钉住的文件），pytest 尾行，以及"未运行、未部署、未发送"声明。notify c2-liq `[DONE] C032 …`。之后 c2 验收、一级审，部署和运行另需用户授权。

## 补充（c2 16:5xZ，来自 agy C031 交叉核验）
- 除 r011:405/417 外，`r011_send_prepare.py:451`（`raise GateError(...) from None` 抹去状态码与信息）和 `:466`（RPC error 分支丢弃响应体）也要一并保留 error_type / http_status / 响应体前 512 字节（同样不含请求体和认证头）。
- 第③条可选的实现：arm 时记录 `armed_seq = latest_seen_seq`，之后只消费 `event.seq > armed_seq` 的事件，更早的一次性计数后丢弃。时间闸门（armed / 50 ms）保留，**不要**改成只看 seqdiff：本次 57 个 STALE 的 seqdiff 全为 0，只看序号会把排队约 6 s 的旧事件当成新鲜事件放行。
