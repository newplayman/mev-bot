# G024BD 优先冻结批次离线重算

本工具只读固定外置 `gen/g024b/{arbitrum,linea,mantle}` 与 `gen/g024b/ledger/rpc_attempt_ledger.jsonl`。
可选旧 `gen/g024/arbitrum` 仅列出对照 locator，不参与本批 coverage。无 HTTP、RPC、feed 或生产操作。

所有输入先经过 G024BC `SourceReader` 缓存门控；预算为 250 个物理文件、90 个配对候选、每链 30 对、每链最多 3 个正例。
账本原始 SHA 必须匹配原响应 body；full block 交易使用 `/result/transactions/N`，receipt 使用 `/result`。
配对独立核对 chain namespace、hash、blockHash、blockNumber、transactionIndex、from、to。
仅账本 `params_summary` 时请求 id 与原请求参数意图均为 UNKNOWN；不以 SHA 或拷贝内容宣称请求已验证。
错误响应、raw error、expected SHA 缺失/不符、attempt id 重启碰撞、重复身份均隔离。

回放同时用 M 分析和 BA `independent_flows` 核验整数 gross in/out/delta。
observable positive 要求至少两个 strict swap、同一 actor/asset gross in/out 且 delta 为正、其他资产 delta 为零。
actor 与 asset 分栏记录；unsupported log、费用错误、完整经济闭合、净值和 FX 均保留 UNKNOWN。
手续费最多记原生 wei；same-to 样本为 SAMPLE_ONLY，完整窗口未知。
既有 BB 两个正例只作回归，不计入本批三链 coverage。

运行：`python3 tools/onchain_research/gen_g024bd_priority_replay.py`

输出写入外置 `gen/g024bd/out/`：准入矩阵、原始配对/回放、coverage/gaps、SHA manifest 与 stdout。
manifest 记录实际输入 SHA、所有输出 SHA（含 stdout）、读数和预算外 NOT_SCANNED locator。

二级最终验收附注：7 tests PASS；83实际读取=83输入SHA；3数据输出父复跑逐字节一致；2 Linea原fullblock/receipt的SHA、block/hash/index/from/to独立核对通过。3候选中1重复身份排除。Arbitrum无原ledger，Mantle无hash交集，均UNKNOWN；本批正闭环未识别不否定路线。request intent、全窗失败费、native/FX、净利/G015证据待齐。子最终实际写g024bd/out，首交保留parent-review1/first-delivery；最终父证据parent-review2。第二轮有界收口，不第三审。
