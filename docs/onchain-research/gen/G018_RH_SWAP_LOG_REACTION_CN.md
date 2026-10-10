# G018 Robinhood Chain Swap 日志与重复 sender 候选

## 结论

阶段2区间 `84461901–84479378` 的 getLogs 覆盖完整。按真实 Swap 日志 `transactionHash` join 原始 feed 后，得到 31,809 笔唯一已执行 tx、37,369 条日志；按 pool+tx 折叠为 36,887 个池内事件。只报告同池重复 sender 的时间邻近候选，因果反应为 UNKNOWN。

## 方法与边界

- 仅用官方只读 HTTP RPC `rpc.mainnet.chain.robinhood.com` 查询，18 段、每段≤1,000 block；18/18 HTTP 200、0 次重试。请求发起间距 1.71–1.97 秒。
- 为保留原响应字节，对全区间再复采一遍；两轮共36次请求，全部HTTP 200、无重试。第二轮与首轮 canonical log key 集合完全一致。
- V2/V3 以事件签名和池地址识别；V4 同时要求 PoolManager `0x8366a39cc670b4001a1121b8f6a443a643e40951` 与 `topics[1]` PoolId。校验 `removed=false`、ABI data 长度、地址、hash、区块及索引字段。
- 从原 gzip 帧独立解码 raw tx，重新计算 keccak txHash、恢复 sender；用 frame SHA256 关联 summary 的 seq 与单调时钟。82,817 笔均有时钟，缺失为0。仅以 txHash join，执行区块取日志 `blockNumber`；不假定 seq=block。
- 输入 manifest 11/11 文件 SHA256 与大小匹配。原 `feed_summary.jsonl` 17,509 行的 `tx_count` 全为0；raw 帧却解出82,817笔 tx，报告以 raw 帧结果为准。31帧为 heartbeat，另有41次 unsupported 子消息 kind，无法归因到 sender。
- 全部相邻基线按真实 `(blockNumber, transactionIndex, logIndex)` 排序、同 tx/pool 去重：34,893 对，其中同 sender 1,563 对。≤20 seq、不同 sender 的窗口共现对为498,520；其中65,782对同帧删失，不计入跨帧 Δt。
- 1,506个 sender 各有≥3笔不同的成功 Swap tx，形成30,749个窗口候选对；这些是重复地址同池邻近候选，不代表因果抢跑或反应。全部498,520个窗口共现对真实同区块比例13.20%；30,749个重复地址候选对的同块比例14.65%；跨帧时间是本机 feed 首次观测差，不是网络或物理反应延迟。
- 缺时钟、负接收时间差、负 seq 顺序均为0；同 tx/同 sender 排除1,191对。unsupported 消息不能映射到 sender，逐 sender 计数为 UNKNOWN。

## 高频重复 sender 示例

延迟桶顺序为 `<50 / 50–250 / 250–1000 / >1000 ms`；1000ms 归入第三档。Δt 统计仅用跨帧、时钟有效的对。

| sender | unique tx / 对数 | Δseq p50/p90 | Δt p50/p90 ms | 同区块率 | 延迟桶 | 同帧删失 |
|---|---:|---:|---:|---:|---:|---:|
| `0xa4c94fe7…f3a6aeb` | 79 / 212 | 2 / 11 | 302.5 / 1354.9 | 21.7% | 0 / 67 / 72 / 27 | 46 |
| `0xfd9578f5…c06c0ed` | 78 / 242 | 2 / 11 | 286.0 / 1269.8 | 23.1% | 1 / 91 / 66 / 28 | 56 |
| `0x7595291b…3613076` | 62 / 222 | 1 / 9 | 212.1 / 1119.0 | 28.8% | 0 / 82 / 56 / 20 | 64 |

## 第一档与设施判断

<50ms是跨帧观测到达差的第一档定义；同帧删失无法排名。仅凭这些共现对，feed/RPC/同机房及我方必要物理反应预算均UNKNOWN；不据此宣称已测出主流竞争bot反应。G015可达净利/基础设施成本/爆发期权未测，保持低成本待命待补证。

## 可复核产物

- 实现与测试：`tools/gen_g018_swap_logs.py`；`tests/test_gen_g018_swap_logs.py`（7项通过）。
- 输入：`/Volumes/My Passport/Local-Migrations/onchain-research-data/20261009/R029-phase2`；raw gzip SHA256 `9a6751c35daf52c064e9cdb5a28110751ccf5403261304108a3f1c939325a343`；summary SHA256 `7b3c907cc81576664d7605b5c5d3721fdacc718042746be6700516e7730dc092`。
- 原始响应 `/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g018/exact_capture/rpc_raw/getlogs_responses.jsonl` SHA256 `171fef97f57bd325c0a31047e7849d8d1bb0d5969489155ad9c3a5a2f0ac8e0f`；逐字节 response body SHA 均复核通过。覆盖账本 `/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g018/exact_capture/coverage_ledger.jsonl` SHA256 `4009bb953543caacda0805f6013d359c0eb19f3c9777564c565c84b1c513c0bf`。
- 首轮与逐字节复采 canonical log key 集合均为37,369条，互相差集均为0。raw tx索引 `/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g018/run/feed_tx_index.jsonl` SHA256 `34e4d5bbceeaba2564ef5dc510b49ae86fb36313598464f1c9eee65c57bf7fbe`；校验 Swap 日志 `/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g018/run/validated_swap_logs.jsonl` SHA256 `8d991427e62ec89e1fe63b843d897b3b60f52f9c0d1bd63482a5031dd33b92b8`。
- 结果 `/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g018/run/analysis_result.json` SHA256 `1fd2c8fa6bca38cd71e541eb731a49506623451980a1805e76c07e7d13819db6`；完整候选对 `/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g018/run/candidate_pairs.jsonl` SHA256 `333d2b42d7c70af564669b006d58f445fa4d996527a1bb858c54f179ef745688`；全部相邻对 `/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g018/run/all_adjacent_pairs.jsonl` SHA256 `2fa5410505fef849510fd394f09b0f933bff0aeb3f0468a4340a3a7923c4b977`。
- 分析复跑：`python3 tools/gen_g018_swap_logs.py --data '/Volumes/My Passport/Local-Migrations/onchain-research-data/20261009/R029-phase2' --out '/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g018/run' --reanalyze-existing`。
