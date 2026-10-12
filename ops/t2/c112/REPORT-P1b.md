[DONE] P1b 已按 REVIEW-P1_CN.md 修正测量路径并复验。

- 评审第 1 条：发送前刷新并缓存 chainId、nonce、baseFee、余额和账本累计；信号到来后不再发 chainId/nonce/baseFee/balance 同步 RPC，先签名再调用发送 RPC；收据确认后刷新缓存。newHeads/flashblocks 流更新缓存 baseFee。
- 第 2 条：10 秒间隔后清空积压队列，再开始接收新信号；签名开始时计算 `signal_age_ms`，≥20ms 丢弃并等新信号。
- 第 3 条：FB 目标 index 按 `0,1,…,10` 轮转；不匹配信号不发交易。
- 第 4 条：递归抽取 dict 键和值中的交易 hash，`metadata.receipts` 的 hash 键可映射到首个出现的 flashblock index。测试以目标抓包的 receipts JSON 结构构造样例。指定 `.../gen/c2/c112/d/` 下未找到 `fb_*.bin` 文件，故本轮不能直接读取二进制样本；brotli 解压分支仍待有系统 brotli 库的目标机实测。
- 第 5 条：预飞与运行只连接本次通道 WS；FB 通道不依赖 publicnode newHeads。
- 第 6 条：逐笔记录 `signal_age_ms`、`signal_to_send_ms`、请求发出/返回 ns 与 `send_return_ms`；summary 输出 FB 信号 index 对应的 R 分布。
- 第 7 条：HTTPError 写入 events 的 `status_code`/原因后停止，包括发送端 429/其他 4xx；预飞 HTTPError 也记事件后失败关闭。
- 验收命令：`cd tools/base_liq/probe && python3 -m unittest -v test_probe.py` → 9 tests PASS；`python3 -m py_compile common.py keygen.py preflight.py probe.py test_probe.py` 与 `bash -n run_probe.sh` 均通过。Anvil 本机交易仍为 value=0 自转账，21,000 gas；未连 Base 主网、未 SSH、未生成真实密钥。
