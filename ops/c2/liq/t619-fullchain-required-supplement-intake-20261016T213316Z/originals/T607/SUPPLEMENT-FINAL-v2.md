[DONE] T-607 非作者增量补审

# T607 增量补审


## 补件更正说明

本文件是合并更正后的权威报告。首版 SUPPLEMENT.md 与 review-supplement.json 原样保留；首版报告的venue解释已按T560第1行补充更正。首版三个JSON文件尾部各带有多余的字面量 \n，不能作为标准JSON解析。遵守不覆盖约束，已另存可解析版本：review-supplement-v2.json、review-supplement-addendum-01-v2.json、SESSION-IDENTITY-v2.json。旧文件仍保留供追溯。


本文件是最终合并版。JSON判定请用 review-supplement-v3.json；会话身份用 SESSION-IDENTITY-v2.json；保留工件清单用 MANIFEST-T607-v3.json。

## 综合结论

冻结候选的完整代码结论保持 **REJECT**。T598首稿已有REJECT；本次新增四个生产接口问题均为REJECT，其中生产税scope消费可达性本身为REJECT，不能仅写成“缺外部材料”。生产税事实仍为 **NOT_READY**；source143真实callTracer返回未执行，归因完整性为 **UNKNOWN**。最终T1K A审与FINAL-BINDINGS未签发、仍待一级。

本轮只覆盖T1K补充的四个ID、venue分层与trace可观测性线索，没有重审首稿之外的所有问题，也没有重跑全套。

| ID | 判定 | 核心证据 | 离线反例 |
|---|---|---|---|
| F-PRODUCTION-REACHABILITY | **REJECT** | `tax_scope.py:55-71, 112-128`; `record_inputs.py:166-183`; `arb_runtime_adapter.py:1811-1839` | `load_point` 对未来record B返回 `TAX_SCOPE_POINT_MISSING_OR_AMBIGUOUS` |
| F-REAL-RPC-METADATA | **REJECT** | `tax_scope.py:165, 180-185`; Geth语义原件 | 对无审定字段的合成Geth最小结果，真实 `pointer` 返回 `TAX_SCOPE_RAW_FACT_POINTER_MISSING` |
| F-STATE-ANCHOR | **REJECT** | `tax_scope.py:145-151, 168-174`; 官方语义原件 | 请求父块N而结果块N+1，真实 `verify_execution` 返回状态块元数据不匹配 |
| F-JOURNAL-START | **REJECT** | `r7_batch.py:338-360, 443-456, 486-492` | 首条年龄300000001ns被拒；后续1ns候选在正式循环中不可达 |

## 逐ID

### F-PRODUCTION-REACHABILITY — REJECT

`tax_scope.context` 将未来记录的 `source_record_sha256`、`producer_constructed_mono_ns` 与观察块/最终calldata一起放入精确context（候选源 `tax_scope.py:55-71`）。`load_point` 先按未来source hash找唯一原件，再要求context逐字段相同且 `scope_kind=EXACT_CANDIDATE_POINT`（`tax_scope.py:112-128`）。正式 `derive_intent` 才从真实record/proof构造该context（`record_inputs.py:166-183`）。

随后 `verify_live_input_bindings` 要求配置、四输入、资格文件、scope递归closure都已出现在唯一已审ART的 `host_files` 中（`arb_runtime_adapter.py:1811-1839`；closure在 `tax_scope.py:344-362`）。因此未来record尚未出现时不能预填它的SHA/mono；出现后再加入scope原件又会改变已审host_files闭包。T598的143项合成正例不能改变这个接口闭环。

最小方案仅为提案：ART预审政策、实现和代码hash、解析验真程序，以及由真实证据支持的有限金额/方向/状态域；未来候选只与该域机器比对。动态record SHA、mono、nonce和estimate原件逐次追加并保留hash，不预塞未来逐件值。当前scope只有精确点；若不能用真实证据证明范围且在300ms内取齐所需原件，保持NOT_READY。

### F-REAL-RPC-METADATA — REJECT

`verify_execution` 固定调用 `eth_simulateV1`（`tax_scope.py:165`），而 `tax_scope.py:180-185` 要求11个字段全部由RPC response pointer逐项取值，包括 `evidence_kind`、`production_eligible`、`expires_at_epoch`、`transaction_scope`、`transfers`、`loan` 与 `leg_amounts`。

已提供的官方Geth语义原件说明，simulate返回生成块与调用结果，不带人工审核/资格元数据。离线探针把“最小文档形状”的synthetic结果传给候选真实 `tax_scope.pointer`，请求 `/result/0/evidence_kind` 后得到 `TAX_SCOPE_RAW_FACT_POINTER_MISSING`。这不是真实RPC返回，实际trace schema未观察；但资格、有效期等审定字段不属于原生Geth审定信息，当前“每项都必须指向原RPC response”的合同本身不成立。

最小方案仅为提案：raw pointer只绑定实际返回字段；资格、证据类型与有效期由独立审定适配器按冻结政策派生并带来源hash。逐腿转账/借还/金额等字段等实际trace返回后再按可见事实派生；缺项就保持UNKNOWN/NOT_READY。

### F-STATE-ANCHOR — REJECT

候选要求scope事实的执行块/hash/timestamp等于预期N（`tax_scope.py:145-151`），又要求 `eth_simulateV1` 请求anchor正好是 `hex(N)` 且禁止state/block override（`tax_scope.py:168-174`）。官方Geth语义原件定义第二参数N为parent；模拟执行块建在N之上，不能把请求父块N贴成执行状态N。

纯离线synthetic响应将父块N和生成块N+1分别提供给候选真实 `verify_execution`，得到 `TAX_SCOPE_RAW_FACT_METADATA_MISMATCH:execution_state_block`。未执行source143 trace；真实生成块字段仍UNKNOWN。

最小方案仅为提案：分别记录父块与返回的生成块number/hash/timestamp，并把税事实绑到生成执行context。若合同要求精确状态N，应使用语义确实在N执行的只读取证路径；不把N的parent请求伪标成N执行，也不用override绕过。

### F-JOURNAL-START — REJECT

正式live调用 `iter_complete_jsonl(... follow=True)`（`r7_batch.py:443`），迭代器每次从 `offset=0` 开始读现存行（`r7_batch.py:338-360`）。对eligible记录，freshness检查发生于派生intent之前（`r7_batch.py:451-456`）；超过300000000ns即抛错（`r7_batch.py:291-321`），外层捕获后打印BLOCKED并返回2（`r7_batch.py:486-492`）。follow只在EOF等待追加，不会启动时跳到EOF。

实际候选迭代器与freshness函数的synthetic离线调用得到：首行年龄300000001ns拒绝；第二行单独核可在1ns通过，但正式循环会先被首行异常终止。它是fail-closed安全行为，同时令带陈旧积压的生产循环不可用。

最小方案仅为提案：每次使用O_EXCL新journal；先启动consumer，再启动producer写入本轮首记录；header绑定本轮boot_id、clock_basis、起始offset。保留原producer mono，不重写、不放宽300ms、不悄悄跳过坏候选。若采用显式offset，须绑定文件inode、行边界、前缀hash与本轮身份。

## Venue层次

T560原用户授权第1行（SHA见下方JSON）写明“含V2候选保持现解码器fail-closed，在发送前拒绝并留原因”。不能把这句话直接改写成只约束后续sender层，也不能声称独立ABI函数拒绝V2。

- 通用ABI decoder：arb_candidate.py:248-259 接受venue 2和3。T606事实原件（SHA见JSON）报告真实bytes的venue改为2且poolKey为空仍能decode。
- 正式source route：r7_batch.py:73-96, 117-130 在intent派生前拒绝非V3、hook和未批准池，并核路线闭合。
- sender runtime：arb_runtime_adapter.py:1367-1379 再要求venue=3、批准池、无hook及WETH闭环。
- 因此组合正式发送路径对“发送前拒绝V2”判 ACCEPT；T606报告没有正式可达发送绕过。通用ABI解析器自身接受V2。
- 原文中“现解码器fail-closed”是否要求ac.decode_arb_calldata本身拒V2，记为 UNKNOWN_PENDING_T1K_INTERPRETATION。若T1K确认是独立函数级要求，该组件判 REJECT，交一级明确口径。本审不改原文定义、源码或pins。

## Trace、材料与最小后续

source143 trace只准备未执行：T600包记录ART hash `2294138838e5da0aa92d0b212b116c8746ce7439`、final calldata hash `670c96f49982736b74797aa36bb71f7f9a1781713a9b9c7f0b146a66d2b94fb9`、N=90211074、无override。本补审0 RPC。

T601原件提供T420可观测性线索：`ArbExecutorV3.sol` hash前缀1244a476的 `_runLeg:202/269` 在tokenOut前后读余额，`_handleV3Callback:285` 在付款前读余额。因此不能泛称“trace只有名义日志”。但真实返回不存在，哪些余额read、调用顺序、token/pool身份、两侧delta以及借还/税归因实际可见仍是 **UNKNOWN**。必须等该精确trace返回后核这些字段；缺任何所需字段就保留NOT_READY，不拿合成143 PASS替代。

## 旧首稿、范围与操作边界

T598首稿SHA `15420f...`、review SHA `be1cbe...`、旧完整套件console/rc原件均已重算hash并与记录一致；均未修改。T598首稿本已有完整代码REJECT、生产材料NOT_READY；其余原有finding原样有效。本补审只增加四个接口阻断和venue层次，不宣称覆盖首稿之外其他问题，不签FINAL-BINDINGS。

本轮pytest/全套测试=0；只运行4个标记synthetic的离线候选函数反例，输出与rc保存在OUT。无RPC/SSH/真实key/生产锁账/启停/签名/签发/委派，候选与pins未改。源核验14项SHA全部匹配。会话标识、shell PID及PID限制见 `SESSION-IDENTITY-v2.json`。

## 证据索引

- `review-supplement-v3.json`：最终逐ID机器判定、证据和最小提案
- `SOURCE-CHECKS.json`：冻结、候选、T1K原件与旧T598原件SHA核验
- `source-excerpts.stdout.raw`：真实源码行与SHA原始输出
- `offline-probe.py` / `offline-probe.stdout.raw` / `offline-probe.rc`：四个纯离线反例
- `MANIFEST-T607-v3.json`：本OUT最终保留工件SHA清单
