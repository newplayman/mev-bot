# R018 官方 Feed 修复与 10min 现场单连接验收报告

- 状态：[READY] PASS；分支 liq/r018-feed-fix；执行器 agy gemini-3.8-flash-high。
- 根因：历史 0.49s 重置为客户端发送未掩码 Pong（MASK=0），违反 RFC 6455 5.1 致服务端 RST；已修复为合规掩码帧并移出读循环。
- 离线测试：`PYTHONPATH=. pytest -v tools/test_feed_recorder.py` 16/16 PASS（stdout SHA256: 487fac5b…b067，耗时 0.09s）。
  - 夹具 `fixtures/r018/raw.bin`（SHA256: 047af311…972）回放 621 帧（591 文本 + 30 Ping），新客户端发出 30/30 掩码 Pong，首尾序号 84333523..84334112 连续 590 步 0 缺口。
- 现场单连接执行：Ohio（3.18.104.246）`/home/ubuntu/ohio_research/r018-feed-fix/`，独占锁 `liq-feed.lock`，无 443 冲突。
- 存活时长：连续 600.02s（≥600s 阈值，差值 +0.02s），重连 0 次，无 4xx/429，到期 DURATION_REACHED 正常退出。
- 握手扩展：HTTP 101，协商 `permessage-deflate; server_no_context_takeover; client_no_context_takeover`。
- Ping/Pong：接收 Ping 300 次，发送 Masked Pong 300 次，差值 0（回执率 300/300 = 100.0%）。
- 序号与缺口：首序号 84437341，尾序号 84443206，有效序号 5866，重复 0，缺口 0（gaps=[]，missing=0）。
- 数据与存储：总接收 5880 帧、58,592,082 字节；gzip 原始输出 9.73MB（≤500MB 上限，差值 -490.27MB，占比 1.95%），零 rm。
- 远端原始证据：Ohio `/home/ubuntu/ohio_research/r018-feed-fix/` 下 `metrics.json`（8f73e9ed…dc85）、`recorder.log`（acafc291…41da）、`feed_20261009_20.raw.gz`（20436990…d8dc）。
- 本地改动 SHA256：`tools/feed_recorder.py`（38d55217bc4e8f95085f846b8e2933011d82b0aef83b2f03b0fc399abdee5c27）、`tools/test_feed_recorder.py`（4bb676e7aa96fbe148b6dba32810b12d93830bb24065453111c88c91ce55c4ff）。
