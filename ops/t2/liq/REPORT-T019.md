[BLOCKED] C032 修复版批次重跑：未释放 nonce、未启动批次

- 收到用户本轮明确运行指令；本轮没有执行链上 nonce 操作、部署、feed 连接、签名或发送。
- 当前 C032 报告记录为候选代码/测试已写但 pytest 未运行；stage manifest 的 deployment 仍为 not deployed。没有本轮修复版的独立 E2E 验收或新鲜预飞证据。
- 因此无法证明已修复的连接重建路径在实际 ProductionBackend 发送链路上通过验证，也无法安全确认 nonce 256 的当前链上占用、目标账户状态与本批资金/停止条件。
- 继续条件：候选代码完成授权范围内的离线回归与 root 独立 E2E；再依据本轮有效授权和最新闸门证据进行部署及预飞。nonce 以发送端点最新只读状态为准，不做人工释放或猜测性递增。
- 证据：`ops/c2/liq/REPORT-C032.md`、`ops/c2/liq/c020-stage-manifest.json`（C032 pytest=NOT RUN；deployment=not deployed）。
