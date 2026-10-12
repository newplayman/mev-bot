[DONE] P7b

## 修正

- 将 c2 提供的 Base 回执日志原样复制到 `tools/base_liq/sender/fixtures/base_morpho_liquidations_20261008_burst.jsonl`，P7 正例改用该 fixture。
- 核对 fixture 共 5 条 `eth_getTransactionReceipt mainnet.base.org` 日志，均标注 `chain_id=8453`；包含 5 个唯一的 transactionHash/logIndex 组合，涉及 3 笔交易。`block_timestamp` 覆盖 1791472497 至 1791472525，跨度 28 秒。
- crash gate 解析回执日志的 `block_timestamp` / `blockTimestamp`，历史回放按链上时间计数；实时 RPC 日志没有时间戳时仍用观测时间。
- 正例断言 5 条真实 Base 日志使 60 秒窗口计数为 5 并锁停 S1。反例只在测试内手写同一条日志四次，断言按 txHash/logIndex 去重后计数为 1、不触发锁停。
- 先前的 `morpho_liquidations_recorded.jsonl`（wsNET、同一交易）不再被任何 P7 正例使用；本轮正例只读取新的 Base 回执 fixture。

## 验证

- `python3 -m unittest test_sender.MorphoCrashGateTests -v`：5/5 PASS。
- sender 单测排除会向本地 Anvil 广播的 `SenderAnvilTests`：28/28 PASS。
- `python3 -m py_compile sender.py crash_gate.py test_sender.py`：PASS。
- 测试期间通知函数均被 mock；真实 `t2-notify` 未由测试调用。
