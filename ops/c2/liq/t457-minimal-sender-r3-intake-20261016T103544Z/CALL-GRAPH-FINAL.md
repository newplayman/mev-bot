# R3 调用图核查（更正版）

本文件为最终行号版，替代候选内初稿 `candidate-r3-20261016T101500Z/src/CALL-GRAPH.md` 中 `arb_runtime_adapter.py:24` 的行号笔误；初稿保留未覆盖。审查范围仅限调用关系与 127.0.0.1 假服务测试。

- `arb_runtime_adapter.py:25` 导入 `arb_candidate as ac`；`:27` 导入 `R2Submitter`、`build_signing_dict`、`official_submit_post`。
- `ArbCoordinator` 定义在 `arb_runtime_adapter.py:1365`，`send_once` 定义在 `:1430`。生产 CLI `main()` 位于 `:1563`，在 `:1593` 调用 `coordinator.send_once(...)`。
- `send_once` 默认提交分支在 `:1511` 构造 `official_submit_post(ac.R2_SENDER, url, body, headers)` callable，`:1512` 把它传给 `R2Submitter`。因此 coordinator 默认路径实际走 `official_submit_post`，该函数不是死码。测试专门不传 `submit_post` override，覆盖这个默认分支。
- `sender_primitive.py:48` 的 `official_submit_post` 校验冻结 URL 和 User-Agent；`:57` 创建单个 `HTTPSConnection`，目标是冻结官方 hostname、443、timeout 8.0 秒，`:58–72` 完成一次请求，无重试循环或备用路由。
- `sender_primitive.py:74` 定义 `R2Submitter`。显式 `post=None` 时，它把 `None` 交给冻结的 `r2_sender.SubmitTransport`；`base/r2_sender.py:80–91` 的 direct branch 使用固定 `OFFICIAL_URL` 和 `urlopen(..., timeout=8)`。独立 loopback 测试 mock 这个冻结 transport 的 `urlopen`，只连接 127.0.0.1 假服务。
- `base/r2_sender.py:10` 固定 `OFFICIAL_URL='https://rpc.mainnet.chain.robinhood.com'` 与 `USER_AGENT='rh-c2-sender-r2/1.0'`；源码没有独立 route-name 字段，`rh_official` 对应这组固定 URL/UA。任何测试只在假服务端执行，没有访问该官方 hostname。
- `arb_runtime_adapter.py:886–925` 的 `LoopbackSubmitAdapter` 是离线专用适配路径，不能代替生产 `ArbCoordinator` 调用图证据。

新增 6 项 R3 测试中分别覆盖 `post=None` direct branch 与 `ArbCoordinator.send_once` 默认 callable branch；两个分支都断言单次请求、固定 host/UA、8 秒 timeout，并通过 loopback server / mock 阻断外连。没有引入新路由、重试、fallback 或 host ledger。
