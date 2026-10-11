# G024AM 离线路线身份证据索引

## 范围与来源
- 只读输入：`/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g024ae`；G024AE 为待验交付，不代表已验收。
- 只处理 World Chain；使用 manifest 独立最终窗，不拼接初轮失败与恢复轮；累计请求与最终窗请求分别输出。
- 最终窗限定在 `requests_start_cumulative` 之后，按账本 SHA 校验原始 body；坏 SHA、缺体、重复/不匹配 request 显式列出并从证据入口排除。
- 最终窗 SHA 有效 getLogs 请求 12；从有效标准 V2/V3 Swap 事件重建 384 个唯一候选，抽取最低 hash 50 笔；重复日志不重复计数。
- 每笔 receipt 与 transaction 复制文件逐 hash 深比较其原 RPC `result`；相同重复响应折叠计数，冲突或缺失为 UNKNOWN。
- 修订输出仅写入外置 `gen/g024am/repair-offline/out`，不覆盖原 `out`。

## 证据与复跑
- 候选按 runtime Keccak topic 和严格 V2/V3 Swap shape 识别；receipt 与 getLogs 只比较完整 address/topics/data/transactionHash/blockNumber/logIndex 多重集。
- SHA 有效的最终窗重建结果：50/50 receipt VERIFIED、transaction VERIFIED，标准 Swap 多重集 50/50 MATCH；未验证副本不纳入其样本结论。
- 50 笔含 121 个标准 Swap 事件；Transfer from/to 独立记录，不参与 Swap 对账；重复 RPC response 折叠 receipt 24、transaction 21。
- 没有标准 Swap 字段多重集差异；异常 topic/shape、缺 hash、完整 mismatch、账本问题分别显式计数和保留明细。
- V4、hook/nonstandard 与未识别事件形状为 UNKNOWN；pool/token/native/L1/USD/net/infra、全窗失败与真实性缺项保持 UNKNOWN。
- 7 项端到端测试覆盖复制 receipt data/from/to、transaction value、账本坏 SHA、模拟缺体（rename/还原）、错误 shape、重复 getLogs 与缺 transaction hash。
- 复跑：7 项生产入口测试通过；真实冻结输入 CLI 重建候选 384、样本 50、Swap 121、完整对账 MATCH 50。
- 证据 stdout 与输入/输出 SHA 清单：外置 `gen/g024am/repair-offline/{pytest.stdout,cli.stdout,out/sha256.json}`。

## 判定边界
- emitter 不是已验证 pool；signature 不是 protocol；from 不是 bot；Transfer 观察不是经济闭环。
- 不推断路线闭环或套利身份，不为 G015 强制分档。
