# R-G02 初稿抽查：需修正后验收（10:06Z）
1. _wait_sqlite反复锁失败后回退_wait_in_process，破坏跨进程限额；须fail closed或持续有界等待报错，不能宣称共享安全后偷偷降级。SQLite锁事务前读取now且等待锁会令时间戳陈旧；在取得锁后取时间。提供实际多进程竞争测试及锁故障测试。
2. request在无候选时选所有enabled端点，未等待cooldown且绕过archive/getLogs/span筛选；须保持能力筛选并等待最早可用端点，或明确报冷却错误。测试全部冷却及全部不具能力，断言不会提前/不适配端点发请求。
3. 报告Pocket>=20k/官方>=50k与当前live_probe_raw仅5k跨度的证据不对应；实测2.5rps稳定也缺请求时间序列。删除无证据声明，配置用实际已证范围；默认rate是保守预算，不能称实测限额。dRPC报告同时称100上限和错误ranges over10000，须核对真实request/range/error。
4. live_probe_raw缺原始请求/块号/时间戳，一些只有code_len/count。至少保留完整请求+响应、开始结束UTC、实际地址与blockTag，可复现eth_call历史/跨度/链ID；归档能力证据不要只报旧块余额非零。
5. Alchemy支持仍UNKNOWN，不能仅因env存在就自动启用未验证链的端点；配置保持显式opt-in且先chainId验证。异常消息不能含完整secret URL（str(e)可能泄露）；测试secret-url异常红线。
本次为初稿抽查，未结束worker。按标准提交后重派同级修正，必要时参考本文件；不要改共享通知器、生产配置或其他工作树。
