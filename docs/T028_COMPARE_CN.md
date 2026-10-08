# T028 三臂同 Sequencer 对照

`rh-lprobe-compare` 把 L、R、Rp 三条提交路径放在一个确定性随机交错的 30 笔观察窗口里；三臂各 10 笔，只使用 `SEQUENCER`，每笔使用新 nonce。L 是 `rh_sender` 的双 TLS keep-alive 连接、轮转 socket、HTTP/1.1 请求 framing、独立 FIFO reader 和后台 maintenance；R 是既有 reqwest/TLS 路径；Rp 使用冻结的 1028 字节 calldata，其余交易字段仍是发送者给自己转 0、chain id 4663、无合约调用。

## 配置与默认运行

[config.compare.example.json](../rh_lprobe/config.compare.example.json) 是 30 笔正式配置示例。把配置和 `calldata-baseline.json` 放在同一目录；相对 `baseline_path` 从配置目录解析。`key_file` 只引用文件路径，`expected_address` 必须对应该文件的 EOA；示例地址来自先前的公开 T016 配置，若授权账户不同应改成该账户地址。配置只有一条 SEQUENCER，EIRA 和 BLOCKRAZOR 不参与。

不带 `--live` 时，二进制只读取配置与公开 baseline fixture，不读取 key 或 armed 环境变量，也不建网络客户端。输出含确定性 schedule、30 笔数量、每臂 10 笔、baseline 长度和 SHA256，以及配置给出的上限：每笔 gas 50,000、30 笔 gas 上限 1,500,000；按 50,000,000 wei/gas 和每笔 100,000,000,000 wei 的 L1 reserve 计算，费用上限为 `(50,000×50,000,000 + 100,000,000,000)×30 = 78,000,000,000,000 wei`。`max_total_fee_wei` 另受 3,000,000,000,000,000 wei 编译闸门约束。

只读 `--tls-smoke` 只构造 SEQUENCER 客户端，不读 key；它检查 HTTP 200、合法 JSON-RPC 响应及 `eth_sendRawTransaction("0x")` 的 decode/invalid-params 分类，不发送有效交易。Live 比较还要求 loopback `127.0.0.1:8547` 报告 chain 4663、地址 `eth_getCode` 为 `0x`、pending/latest nonce 一致、余额可覆盖全窗口最坏费用、feed 可用、fee/gas/budget 闸门通过、stop/process guards 清空、`RH_LPROBE_ARMED=1` 和显式 CLI 确认。TLS smoke、Node 预检都在 key 内容读取前完成；实现不读取或设置 `RH_LIVE_ARMED`，也不构造 `LiveKeys` 或 `Permit`。

推荐由 observer 提供同机 `CLOCK_MONOTONIC` 截止值：`--deadline-mono-ns <ready+150s>`。若未提供，程序从自身启动时刻起限制 150 秒。每次签名、发送和证据等待都检查截止；到期写 censored 记录并停止后续签名/发送。意图 manifest 默认写在 output 同目录，文件名为 `<output>.intent.jsonl`，发送前 flush+sync，记录 tx hash、nonce、arm 和 trigger feed sequence；不写交易原文或凭据。

## 时间戳与 JSONL

L 的 `request_start_mono_ns`、`write_start_mono_ns`、`write_complete_mono_ns`、`reader_enqueue_mono_ns`、`send_return_mono_ns`、`reader_dequeue_mono_ns`、`response_mono_ns` 和 `rpc_accept_mono_ns` 是分开的真实单调时钟采样；`send_return` 在写完成并入独立 reader FIFO 后采集，不等待响应。R/Rp 记录 reqwest 请求开始、响应完成和方法返回；HTTP wire-complete 时间未单独测量，保持空值。

`trial_attempt`、`trial_ack` 和 `trial_final` 是同一 trial 的分阶段行，使用 `trial`、`arm`、`nonce`、`tx_hash` 关联。`feed_first_mono_ns/feed_seq` 与 `feed_observed_mono_ns/feed_observed_seq` 表示该 tx hash 首次出现在 Rust feed 的时点；`trigger_feed_mono_ns/trigger_feed_seq/trigger_block` 是发送前采用的最新 feed snapshot，不与 hash 首次观察混用。`receipt_block_hash`、`receipt_index`、实际 fee、socket slot 和 reader 状态按可得情况记录。连接 generation 尚未暴露，因此 `connection_generation` 为 JSON null；不得用 socket slot 伪造 generation。feed ingress 使用容量 64 的有界队列并维护原子 latest snapshot，队列溢出累计在 `observer_feed_drop_count` 和 `observer_feed_drop_seen`。

任何响应都必须匹配本次 JSON-RPC id 和完整 tx hash 才标 `acceptance=true`；错误输出只用固定分类，不输出 provider body。timeout/异常会保留 intent hash，并写带 nonce、hash、stage 与 UNKNOWN/censor reason 的行。程序不重试、不重签、不复用 nonce。拒绝、超时、观察退化都可能是最终结果；结论为负是可接受、甚至预期的结果，不应粉饰成成功。

## Decoder

`rh-lprobe-compare decode --raw-frames <jsonl> --output <jsonl>` 只读取 collector 文件，不读 config、key 或 live 环境。输入每行要求 `{kind:"feed", mono_ns, feed_seq, raw_payload_b64, seq}`。输出每条 feed message 一行：`{kind:"feed", mono_ns, seq:<原始 sequenceNumber>, feed_seq, collector_seq, tx_hashes:[...]}`，调用现有 `rh_fastpath::seq_feed::decode_l2_message_bytes_top` 解出 hash；缺失字段、base64 或 JSON 解码失败会报错，不会补造 hash。

分析时只对实际数值和差值作结论。样本数小或分母接近零的分层必须标 `DEGENERATE` 并排除总判；不能把 RPC accepted 当成链上落块，也不能把 trigger block 当成交易首次 feed hash 到达。

## L 来源与验证范围

`0a743b4f` 在本地 Git 对象库可读取；该 revision 的 `rh_sender/src/connection.rs` 与基线文件 SHA256 均为 `ead604a8b7313105b4137e6df208e6ae6902829667c172126c9bd7fc909fe880`。比较 adapter 沿用同一 `PreWarmedConnection::write_http_request/read_http_response`、两连接池、独立 `mpsc` FIFO reader 和 maintenance loop；新增 `send_compare_raw` 复制了 pinned `send_raw` 的 POST body/Header framing、轮转与 write/enqueue 顺序。适配只在 `lprobe` feature 可见；常规 `send_raw`、生产 Permit/LiveKeys 闸门和默认构建未改弱。loopback TLS 测试覆盖 300ms 延迟响应下写方法先返回、JSON-RPC id/hash 响应关联和请求 bytes 与 pinned legacy framing 的逐字比较。

节点只读预估记录中的 R gas estimate 为 22,572、Rp 为 32,875；沿用现有 20% 向上取整规则后分别是 27,087 和 39,450，30 笔按 arm 分配的实际预估 gas 上界合计 936,240。这个估计值和配置采用的 1,500,000 gas hard upper 是不同口径，输出保留二者，不把预算上限称作实测 gas。

## Offline rehearsal（T028b）

`--rehearse-offline --output <new-path>` 用配置和冻结 fixture 在进程内随机生成临时 key，覆盖配置副本中的预期地址，然后对随机交错的 30 笔逐笔签名、验证并写 durable intent。R/L 使用 selected gas 27,087，Rp 使用 39,450；三者都低于配置的 50,000。输出和相邻 `<stem>.intent.jsonl` 都使用独占新建，intent 每笔 flush+sync，不含 key 或 raw signed bytes。

Live 与 rehearsal 共用 `prepare_compare_trial` 和 `validate_prepared_compare_trial`。R/Rp 的 HTTP adapter 在实际 dispatch 前再次调用同一 selected-gas、raw hash/hex、endpoint、签名及交易形状验证；L 在调用 pinned sender 前调用同一 validator。dispatch counter 只在 live 三条实际 dispatch 调用边界增加，rehearsal 汇报读取该 counter 的值。彩排的 `complete` 由 30 笔 prepared/validated/intents、每臂 10 笔以及 `send_calls == 0` 实际计算；任一 trial 阻塞就退出且不写成功 summary。

Rehearsal 不检查实时 RPC、feed、nonce、余额、TLS、live authorization 或账户资金；它不构造网络 client，也不读取配置中的 key/auth 文件和 armed 环境变量。`send_calls: 0` 只表示当前进程未调用任何交易 dispatch 边界，不能作为网络或链上结果。
