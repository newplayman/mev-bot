# T551 sender 接缝契约

## 输入与绑定顺序

输入是 producer 已落盘的原始 `SHADOW_WOULD_SEND` JSON record。先对原始 record 做完整 `BOUND`，再从 `would_send` 中提取 [sender-seam-schema-t551.json](sender-seam-schema-t551.json) 的封闭九字段投影。此投影不替代 legacy record，也不接受 transaction-shaped 扩展对象。

1. 解析公开 `calldata_hex`，要求小写规范偶数 hex、完整长度不超过 8192 bytes；检查解码字节数等于 `calldata_bytes`，并检查 SHA-256 等于原始 `calldata_sha256`。
2. 用冻结 ABI decoder 从同一字节解出 token quote、amount、minProfit、deadline、max block 和每条 leg 的 venue、pool、pool key、方向、token 与 minOut；由冻结 encoder 重新编码，必须逐字节等于原 bytes。
3. 将解码计划与原始 journal/quote 计划逐项核对。T544 source_line 130/131 两条离线 replay golden 已绑定原 journal，原 bytes 分别为 900/1252 bytes，SHA-256 分别为 `98caa9b444571654e290272534ae6e60afa3f07831916a1378d813321c998f2b` 与 `168a9747c0f6863f66f3ba97576792bc14e344dd146b5edd6dae8a739fdc0b44`。生产 record 接缝仍须对其自己的原始记录完成同样的逐项 BOUND；离线样例不能代替当前 freshness 证据。
4. 生产 freshness 只能使用最终 bytes 构造处捕获的 `calldata_constructed_mono_ns`，并要求 `clock_basis=linux:CLOCK_MONOTONIC`、`producer_boot_id` 等于接收端当前 boot。构造点调用 Linux `clock_gettime(CLOCK_MONOTONIC)`；boot ID 沿用 producer 已有 `stage_a::current_boot_id()`。不得以 writer、读取文件或 mtime 的时刻刷新时间。`LAB_REPLAY` 样例一律不具备 sender eligibility。
5. R4 的 `N_obs+1` 收紧由 R4 执行；producer TTL 与 freshness 策略没有改动。签名前仍须对完整原始 record 做 exact `BOUND`。任何字段、bytes、hash、boot、clock basis 不符即拒绝。

## 离线示例

[ T551-writer-offline-records.jsonl ](samples/T551-writer-offline-records.jsonl) 是同一冻结构造/有界 writer 对 T544 source_line 130/131 两条历史公开 bytes 样本输出的完整 unsigned record，包含完整 calldata hex、原 hash/bytes、max block、deadline、`min_profit_wei`、解码后的 per-leg `pool_key_hex`/`min_out_wei`，以及明确标注为 `LAB_REPLAY` 的测试 clock/boot。逐字节 re-encode 与原 hash/bytes 的检查在 `rh_preexec/src/g2_contract.rs` 的 T551 golden 测试中执行。

这些 LAB 时间戳证明序列化字段与拒绝规则，不表示生产时钟新鲜度；不得将它们送入签名或发送路径。

## 需要 C2 对接确认的列

当前交付给出 producer 原始 record 的九字段公开投影和 per-leg decoder projection。C2 接 sender 前需确认：

- 原始 sender 入口读取的是哪个完整 record 路径与 `would_send` 字段；不能只解析九字段而跳过原始 journal 计划的绑定。
- R4 接收端 monotonic 取值与 boot ID 的实际字段名；确认它与 Linux `CLOCK_MONOTONIC` 同机同 boot 可比。若不能证明同一 clock basis，则按不新鲜拒绝。
- R4 对 `N_obs+1` 的现有实施点和对原始 record 的 exact BOUND 结果落点。

本任务没有修改 R4、bridge、签名、nonce、意图或 ledger 路径，也没有生成 signature、r/s/v、signed RLP、key 或环境对象日志。


T551 writer offline records: [samples/T551-writer-offline-records.jsonl](samples/T551-writer-offline-records.jsonl).
