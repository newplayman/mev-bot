# feed_sequential_shadow

离线 JSONL CLI，用完整 feed 消息中的已签名交易做顺序 EVM 诊断。一次输入必须恰好包含一个 `kind=3` feed message，且 `sequenceNumber == block.number`；多 message WebSocket frame 必须先在上游拆分。解码会检查交易哈希顺序、签名恢复、链 ID，并在 parent-anchor state mirror 的隔离分支上执行每笔交易。任一缺失读取返回精确 anchor 的 prefetch request；补齐后必须从父状态重跑整块。执行异常和镜像完整性错误阻断该块预测。遇到内部 typed transaction `0x6a`（仅从 feed kind=4 内识别）时需要显式 `arbos_system` 输入：wire 为 EIP-2718 `0x6a || RLP([chainId, Data])`，sender/to 按官方 geth 派生为 `0xa4b05`，不是payload字段。feed L2 subtype `0x6a` 与链typed type分域处理，裸 subtype及未知kind拒绝。默认 `fail_closed`；显式 `diagnostic_continue` 只继续普通EVM诊断，结果受未实现ArbOS transition污染。完整ArbOS transition当前BLOCKED。工具不访问网络/RPC、不签名、不发送交易、不接入 engine。

## 输入

stdin 或文件路径传入一行一个 JSON 对象。`schema` 必须为 `feed_sequential_shadow.input.v1`。必需字段：

- `block`: `number`, `parent_hash`；`hash` 可选，若feed阶段尚未知则留空，仅用于后验校准，不参与执行前置；父锚 number/hash/epoch仍严格必需。另需 `timestamp`, ArbOS system step校验所需 `parent_timestamp`, `gas_limit`, `coinbase`, `difficulty`, `parent_epoch`；`base_fee` 对 London 及以后必需，`prevrandao` 对 Merge 及以后必需；Cancun 及以后还需要 `blob_excess_gas` 与 `blob_base_fee_update_fraction`，Osaka 需要 `slot_number`。
- `environment`: 调用方提供的 `chain_id`, `spec_id`, `complete`。不得将正式链 ID 硬编码进输入生成流程。
- `l1_context`: 显式 `complete`, `l1_block_number`, `l1_timestamp`, `base_fee_l1`, `l1_origin`。目前用于证据门，未实现 ArbOS 执行。
- `prefix_complete`, `expected_tx_hashes`: caller 对完整前缀的断言与哈希顺序。空列表或不匹配会令资格门为 false。
- `raw_feed_frame`: 官方 feed JSON，含单一消息及 `l2Msg` base64。
- `parent_snapshot`: `feed_state_mirror` 的 parent-anchor snapshot。缺少账户、代码、slot 或 blockhash 不表示其为零/不存在。
- `arbos_system`（可选）：`{"mode":"fail_closed|diagnostic_continue","steps":[...]}`。每个step要求 `origin`、`parent_hash`、`block_number`、`chain_type:106`、派生身份 `target:0x...0a4b05`、`calldata` 与空 `state_patch`。feed来源要求精确 `feed_ordinal`，并核对 EIP-2718 type-0x6a RLP Data。header来源绑定header与实现摘要但仍不可信。ABI selector为 `0x6bf6a42d`，字段为 `uint256 l1BaseFee, uint64 l1BlockNumber, uint64 l2BlockNumber, uint64 timePassed`；后三字段验证高24字节为零。

输出中的 `qualified` 固定为 false；本批次不具备完整 ArbOS 语义和实际节点状态，标准 EVM 结果只用于诊断。`actual_source` 为 `NONE`。ArbOS step输出包含feed位置/来源、chain type、目标、selector、四个原始ABI words、未应用的状态patch标志和未支持依赖；`source_verified`始终false。未知/缺少system input默认整块fail closed；Arbitrum Nitro family 缺 canonical step 时输出 `ARBOS_MISSING`。`diagnostic_continue`不会把EVM overlay或pool预测冒充包含ArbOS的状态；block status为`DIAGNOSTIC_ARBOS_CONTAMINATED`且final overlay为空。Pool rows 带交易 hash/index、transaction-local `pool_event_ordinal` 与 block 范围 `block_event_ordinal`；失败或未运行时预测状态为空，候选池范围不明会标 `attempt_scope_unknown`。

## 本地诊断样例

`fixtures/diagnostic_success.jsonl` 使用同一既有签名向量的 synthetic parent entries 跑通 21,000 gas EOA self-transfer，sender nonce 从 35,397 到 35,398；这是 synthetic 诊断，非链上重演。`fixtures/diagnostic_prefix.jsonl` 只复用 `feed_rust_decode_bench/data/causal_180_signed.json` 中既有签名交易；header 和空 parent snapshot 是合成值，不能当作实际链证据。它用于验证 CLI 解码后在缺 sender 状态时给出 parent-anchor prefetch。`fixtures/feed_stage_hash_unknown.jsonl` 验证当前 hash 留空仍会执行到 parent-state 读取；`fixtures/arbos_6a_refusal.jsonl` 用于验证 `0x6a` 阻断。CLI stdout 快照保存在 `fixtures/outputs/`。

```sh
CARGO_NET_OFFLINE=true cargo run --offline --manifest-path tools/feed_sequential_shadow/Cargo.toml -- tools/feed_sequential_shadow/fixtures/diagnostic_prefix.jsonl
```

## ArbOS partial transition plan

可在 `arbos_system.transition_binding` 提供 Nitro tag、审核过的 `internal_tx.go` SHA256、ArbOS version 与 parent `old_l1_block_number`。输出 `transition_plan` 派生 Nitro v3.9.6 的旧版 L1/time 校正与 >=40 EIP-2935 intent，另列 logical required_reads、potential_writes 和 blockers。binding是输入source lock，不是节点版本证明；缺版本/父态数据保持 UNKNOWN。plan永远 `applied=false` / `qualified=false`，也不写confirmed mirror；未知storage layout不会猜 slot。完整ArbOS状态转换仍未实现。
