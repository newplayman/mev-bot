# G024AU 公共 M 输入语料

`tools/onchain_research/gen_g024au_m_corpus.py` 离线生成未来公共 M 输入语料，不替代 AB/AG/AE 原任务结果或 M finalaccept。

默认只读 `gen/g024ab`、`gen/g024ag`、`gen/g024ae` 与 cycle_closure 原始定位 manifest；`--repair-offline` 使用独立 `repair-offline` 输出目录，`--out` 保留原输出路径。

扫描最多 1800 个原始 `.body`，最多 12 个样本、失败例最多 3 个。预算外明确为 NOT_SCANNED；manifest 与 SHA 清单记录输入、输出；生成器版本见父验收报告。

在 source root + ledger 文件命名空间内配对 request ID；支持 `dispatched/complete` 与 `pre/post`，重复 dispatch/post、method/chain 冲突排除。error、timeout、recovered 独立计入账本状态。chain 只用账本显式字段或原 ledger 文件身份，不推断 chain ID。

仅以已扫描且 SHA 匹配的原 body `/result` 配对 tx/receipt；跨 source/ledger/chain 不拼接。相同原 result 深比后合并 locator，冲突排除；无已扫描副本时标记 `NOT_USED`。结果字段保留原值。

`request_binding=MATCH` 仅来自 dispatch 冻结请求 ID/method/params 与 response ID、result hash 的对应；原响应体内的 method/params 不能自证。缺冻结字段为 UNKNOWN，独立记录 result SHA 与副本深比事实。

Swap 使用运行时 Keccak 标准 V2/V3 topic、完整事件身份及 receipt 一致性校验；同一 log identity 只计一次，同 identity 不同 payload 排除。Sync 不计 Swap，身份/形状不完整的候选为 UNKNOWN 并排除。

三级原输出：523 raw / 100 pair；父修正 raw/chain 目录匹配后，775 个 raw 全部在 1800 预算内扫描，1562 ledger 行，150 个候选 pair，12 个 multi-Swap 候选；失败例与 ordinary 样本 NOT_TESTED。父反例 `parent-review1/evidence.json` 保留。

字段定位样例：tx `0x001e09656a4d8c856508e75b3af900dce25ad8a3eda9664888a7b78d035bb0fc`：`g024ab/pulsechain/raw/pulsechain-000018-bbbd1ddcc217.body#/result/hash`；receipt：`pulsechain-000017-8e99b934b94d.body#/result/logs/0/topics/0`。tx SHA `bbbd1ddc…9c17bb0`，receipt SHA `8e99b934…a2439b00`。

第二例 tx `0x015b4c3d61508254d1ffab9a28de5eb760f80d886a20f350ad40f8c10a822608`：`pulsechain-000020-49f0d9953ee6.body#/result/hash`；receipt：`pulsechain-000019-8417c6c2a558.body#/result/logs/0/topics/0`。tx SHA `49f0d995…d84b7b8a8`，receipt SHA `8417c6c2…20af4b9`。

`diagnostics.json` 原样调用未修改的 `cycle_closure.analyze(tx, receipt)`；只作诊断。真实资产闭环与 native/internal/L1/FX/经济净利均 UNKNOWN，不声称 bot、G015 或收益结论。

运行：`python3 tools/onchain_research/gen_g024au_m_corpus.py --repair-offline`；测试：`pytest -q tests/test_gen_g024au_m_corpus.py`。

父小修 raw/chain 目录匹配、请求 method 与账本一致性、同日志位置不同 emitter 冲突；主线 12tests。父最终输出位于外置 `gen/g024au/parent-review2/main-replay/`，原 `repair-offline-final/` 保留。
