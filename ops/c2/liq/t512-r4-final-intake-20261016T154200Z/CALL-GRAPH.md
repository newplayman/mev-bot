# CALL-GRAPH — T506 最小 sender R4

## 桥绑定与签前顺序

- `src/arb_runtime_adapter.py:28` 显式导入 `bind_sender_record_tightened` 与 `verify_posthoc_records`。`src/frozen_bridge_binding.py:11` 从唯一冻结 `frozen_bridge.py` 导入 `build` 和 `decode_plan`；文件 SHA256 固定为 `d8566d32d31a94cc54f4fda220f65e74266f526b8daf190f24b0a924cc3959b9`。
- `src/frozen_bridge_binding.py:50-164` 的 `bind_posthoc_record` 用同一 `build(record)` 重建原始完整 route，并交叉核原始 journal SHA、selected event SHA/长度和 bridge output SHA/长度、OWNER/TARGET/value=0 与完整 route。原 journal 没有 calldata 长度字段；长度来源是 selected event `would_send.calldata_bytes`，并与 bridge output `bytes` 比较。
- `src/frozen_bridge_binding.py:202-243` 的 `bind_sender_record_tightened` 先完成原始 BOUND；只把 ABI 固定位置的 maxBlock word 改为 `observed_head + 1`，条件为结果不超过原 maxBlock；随后用冻结 decoder 比较完整 plan，只允许 `max_block_number` 变化，并重新算 transformed SHA/长度。原 BOUND hash 仍属于原字节，变体状态为 `ORIGINAL_BOUND_TRANSFORMED_UNSIGNED`。deadline 保持原值。
- `RuntimeIntent.load` 在 `src/arb_runtime_adapter.py:1122` 执行原文/变体绑定；`validate_intent` 在 `:1153-1203` 重算 transformed 字节、原/变体 SHA、N+1、deadline、route 与费用证据。gas 证据仍绑定原 BOUND calldata SHA，因字段差证明只改 maxBlock；最终 signer input 使用 transformed `intent.calldata` (`:1595-1599`)，canonical receipt 的 `tx.input` 仍与该 transformed calldata 比较。
- 实际 `main` 入口的 live 分支在 `src/arb_runtime_adapter.py:1717` 调用 `ArbCoordinator.send_once`；本任务只读源码，没有执行该分支。`send_once` 在 `:1551` 先验证 intent，`:1553` 才进入 wallet-lock 作用域，`:1590` 才创建文件 signer。因此桥/字段审计早于 signer/key 路径。现有 current snapshot、nonce、预算和 stop gate 均保留在锁内。

## 实际提交分支

- `ArbCoordinator.send_once` 的默认 `submit_post=None` 在 `src/arb_runtime_adapter.py:1618` 解析为 `official_submit_post(...)` callback，`:1619-1621` 经 `R2Submitter.submit_once` 提交。该 callback 不是死码；`main` live 入口没有传 `submit_post`。
- 固定 official callback 在 `src/sender_primitive.py:48-71`；URL/UA 由冻结 `src/base/r2_sender.py:10` 固定，timeout 为 8 秒，单次 POST，无 redirect/retry。
- wrapper 的直接 `post=None` transport 是另一分支：`src/sender_primitive.py:81-94` 将 None 传给冻结 SubmitTransport，后者在 `src/base/r2_sender.py:82-93` 走一次 `urlopen(timeout=8)`。它不是 coordinator 默认 callback 分支。
- 两分支覆盖测试分别是 `src/tests/test_bridge_integration.py:213-238`（official callback）和 `:240-264`（direct `post=None`）；均映射到 `127.0.0.1` fake server，只核一条请求、固定 host/UA/timeout。受控全套 runner 的外部 socket 尝试为 0，loopback connect 为 2。无签名器调用。

## 回滚状态图

- `src/arb_runtime_adapter.py:685-706` 将旧字段 `usd_rollback_cap_wei` 明确解释为已经批准的 wei cap，不做 USD/价格换算；缺值拒绝，帽值继续与冻结 `REVERT_DAY_CAP` 取较小值。
- `ArbExtensionLedger.load` 重放每个 settlement：status 0 只加连续次数和该 UTC 日实际 fee；连续数达到 10 或该日回滚 fee 到达批准 wei cap 时停。status 1 且 net profit ≤ 0 停；正净利 success 只清连续数、不清日费；UNKNOWN 保持一次即停。重启从 hash-linked append-only event stream 重放。

生产状态：`NOT_READY`；此文件是源码调用图，不代表执行或放行。
