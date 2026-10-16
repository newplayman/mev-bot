# T607补审更正 01：venue原文口径

本更正仅替代 `SUPPLEMENT.md` 的“Venue层次”解释段及 `review-supplement.json#/venue_layers` 中关于原文口径的断言。其他四个ID、trace状态和综合REJECT不变。

T560原用户授权 `USER-AUTH-FINAL.txt` SHA256 `7d241507a03179e2c04b24e50d4cd44c11e5725b3f1fed1f7c5ba8ce03994b8e` 第1行写明：“含V2候选保持现解码器fail-closed，在发送前拒绝并留原因”。这句话点名“现解码器”，不能断言原文只约束正式sender入口。

分层事实：

- 通用ABI函数 `arb_candidate.py:248-259` 接受venue 2与3。T606原件（SHA见JSON）报告真实bytes中venue改2、poolKey为空仍成功decode。
- `r7_batch._source_route` 在intent派生前拒绝非V3，来源 `r7_batch.py:73-96, 117-130`。
- `arb_runtime_adapter` 再拒绝 `venue != 3`、不批准池和hook，来源 `arb_runtime_adapter.py:1367-1379`。
- 因而组合正式发送路径满足“发送前拒绝V2”的入口策略，T606报告没有正式可达发送绕过；独立decoder组件本身不拒V2。

逐项结论：正式组合路径对V2发送拒绝为 **ACCEPT**；独立decoder实际行为是 **ACCEPTS_V2**；独立decoder是否违反原文取决于T1K对“现解码器fail-closed”的对象解释。若指 `ac.decode_arb_calldata` 本身，则该组件为 **REJECT**。该口径状态记为 **UNKNOWN_PENDING_T1K_INTERPRETATION**，由一级裁决；本补审不更改原文定义、不改源码/pins。

原始用户授权第1行及SHA的离线捕获在 `venue-original.stdout.raw`（RC=0）。
