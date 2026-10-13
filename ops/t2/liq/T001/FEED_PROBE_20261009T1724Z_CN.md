# 一级 feed 单连接探针（2026-10-09 17:24Z，用户本轮授权连一次）
- Ohio（3.18.104.246）连 feed.mainnet.chain.robinhood.com:443（Cloudflare 104.20.46.209，CF-RAY a47f13a97d47cf89-CMH）。连前检查：无既有 443 连接、无 feed 进程。全程单连接，无重连。
- 结果：TCP 6 ms、TLS1.3 48 ms 后，握手返回 **HTTP 400**，`x-backend-service: arb-relay`，body 为 "Compression is required: offer permessage-deflate (or Arbitrum-permessage-deflate)."。
  原因是一级探针没有带 deflate 报价（feed_recorder 有带），属于一级失误。
- 推论：请求到达了 origin arb-relay，并收到解释性的 400，**不是 IP 级拒绝**（没有 403，也没有 TCP/TLS 被拒）。这削弱了“IP 被封到 10/15”这一假设；R-009 的“101 后 0.49 s 被重置”更可能出在会话层，比如慢消费者被踢，或 deflate/读取实现有问题，待验证。
- 证据：Ohio `/home/ubuntu/ohio_research/feed-probe-20261009T1725Z/{probe.json,raw.bin,timeline.json}`；探针脚本 `/home/ubuntu/ohio_research/feed_probe_20261009.py`。
- 下一步（需用户另行授权）：用 v2 再连一次。v2 带 deflate 报价，并用 recv(1 MB) 快速读取原始字节、不在线解压，以区分是慢消费者还是服务端策略导致的重置。

## v2（17:29:23Z，用户授权的修正版那一次）：**正常连通**
- 带 deflate 报价后握手返回 101。服务端协商结果：`permessage-deflate; server_no_context_takeover; client_no_context_takeover`，x-backend-service 为 arb-relay，CF-RAY a47f1b6fb975d319-CMH。
- 60.4 s 内收到 1,279,704 B，共 591 条文本消息、30 个 ping。sequenceNumber 从 84333523 到 84334112，**590 条连续、0 缺口**，约 10 条/s。
- 60.69 s 时服务端 EOF，没有 close 帧。原因是探针不回 pong：收到 30 个 ping 一个都没回，属于正常的 ping 超时踢线，不是封禁。连完后 Ohio 上 443 连接为 0，无残留进程。
- 结论：**Ohio IP 未被封**。R-009 的“0.49 s 被重置”出在客户端实现：feed_recorder 只在 server_no_context_takeover 时重置 inflater，读取路径也慢；而服务端要求 client_no_context_takeover，具体哪一环出错待查。
- 证据：Ohio `/home/ubuntu/ohio_research/feed-probe-v2-20261009T1735Z/`；本地副本 raw.bin 已离线解析。
