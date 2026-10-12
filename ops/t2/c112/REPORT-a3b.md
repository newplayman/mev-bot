[DONE] (a)3 transmit 块内位置脚本与离线单测已交付，待 c2 在 U26D 运行

## 交付
- `tools/base_liq/research/a3_transmit_positions.py`：缺省 52340933–52346290 窗口，以 Chainlink `NewTransmission` topic 查询日志；对含日志区块拉完整区块与 receipts，统计 tx index/总交易数、transmit 前累计 gas 分位、整块 gas fill。sub-block 历史边界不可还原时明确用交易位置代理。
- `RpcGate` 串行、请求间隔至少 1 秒，所有 urllib JSON-RPC 请求带 `User-Agent: c112p-probe/1.0`；4xx/429、HTTP 错误和 RPC error 均停止且不重试。结果按区块逐批 JSONL 追加。
- `tools/base_liq/research/run_a3.sh` 缺省使用公共 `https://mainnet.base.org`，可由 c2 设 `C112_A3_RPC` 改用批准的公共 HTTPS RPC。

## 本机验证
- 离线单测 7/7 PASS；a3 覆盖位置/gas/fill 计算、UA、429 fail-stop 和 1 rps 节流。
- Python 编译与三个 runner 的 bash 语法检查 PASS。
- 本线未联网、未 SSH。窗口实数抓取由 c2 在 U26D 执行；实际 transmit 行数、端点兼容性以及是否支持 `eth_getBlockReceipts` 尚未验证。
