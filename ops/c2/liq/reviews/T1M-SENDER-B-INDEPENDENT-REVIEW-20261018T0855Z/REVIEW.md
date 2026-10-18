# 非作者独立评审：sender (b) `sim_assert` 改动（candidate-b1）

评审对象 `WT=…/wt-liq-t1l-sender-b-20261018T0600Z/candidate-b1/src`，评审时 sha256 前缀：`sim_assert.py 34da2a6e…`、`arb_runtime_adapter.py 58682cdc…`、`record_inputs.py ef7ab652…`、`r7_batch.py 5218c7c3…`。评审期间源码无漂移（与 DELIVERY/SOURCE-MANIFEST-b1.json 35 项逐项一致）。
所有测试/变异/实验都在 scratchpad 的副本里跑（WT 与冻结基线未被写入）。

## 1. 判定

**ACCEPT_WITH_FINDINGS**（0 BLOCKER，4 SHOULD-FIX，若干 NOTE）。
理由：9 个冻结 pin 逐字节未变、资金/次数/窗口常量只有被授权的两处变动、`sim_assert` 的闸我找不到能绕过的输入、最终签前模拟的接线经我独立集成实验证实正确（失败即不预占、不建 signer、不提交）；但这条接线**没有任何回归测试保护**，且有一个慢模拟会让整批永久 STOP 的竞态、一处与授权原文措辞的差异、一处跨轨道字段口径需对齐，应在一级 A 审与终审绑定前处理。

## 2. 九项逐项

| # | 项 | 结果 | 证据 |
|---|---|---|---|
| 1 | 三个生产文件逐处 diff | **PASS（有 3 处超出字面规格，均已披露/无资金影响，见 N1、S3、N6）** | adapter 全部 hunk 对得上 §4 的 #4–#11 + §8.3/8.4 + PINS 两常量 + READ_METHODS；record_inputs 对得上 #1–#3、#9/#10；r7_batch 只有 §8.4 两行（:454、:483）。`diff -rq` 显示全树只有声明的 6 改 / 3 增 / 2 删 |
| 2 | §2 保留项 | **PASS** | 9 个 pin `shasum` 与基线逐字节相同（early_smoke 9769d9e2、native_wei 62241a8a、r2_sender 98ab1262、create_entrypoint ca5f26c7、frozen_bridge d8566d32、head_gate 5d04312f、native_ledger_rebuild 8a1a4523、runtime.bin adc63869、sender_primitive dda3ceb2）；`_qualify_sender_asset_registry` 用 AST 取函数全文对比 = IDENT；`arb_candidate.py`/`frozen_bridge_binding.py`/`initcode.bin` 也未变 |
| 3 | 资金/次数/窗口常量 | **PASS** | 对两文件所有模块级常量做 AST 比对，仅 3 项不同：`BATCH_STOP_UTC`→`2026-10-21T19:38:20Z`（adapter:41）、`R7_USER_AUTH_SHA256`→`2fe2ce84…ccc7`（:43，我对 `USER-AUTH-R9.1-DRAFT.txt` 实算 shasum 也是该值）、`READ_METHODS`+2（:76）。`MIN_PROFIT_RESERVE_WEI=2e13`、`DAY_CAP_WEI=5e14`、`ROLLBACK_CAP_WEI=39e13`、`MAX_SUBMIT_STARTED_PER_BATCH=20`、`ENVELOPE/FLOOR/ARB_SINGLE` 均未变（arb_candidate.py:45-52 且该文件逐字节同基线） |
| 4 | `sim_assert` 闸是否 fail-closed | **PASS（无绕过；有 3 条弱点见 N2/N3/S3）** | 见 §3.1：对 `simulate` 喂了 50 余种畸形输入，无一种在跳过断言的情况下返回成功 |
| 5 | 三个搬运函数逐字节 | **PASS** | `context`/`assert_sender_plan`/`from_intent` 与 `tax_scope.py` 原文全文 IDENTICAL（sim_assert.py:34-50、52-73、76-84）。唯一差异在它们依赖的 `fail()`(:23-24) 与 `addr()`(:26-27) 把错误码前缀 `TAX_SCOPE_` 换成 `SIM_` ——错误码改名，逻辑不变 |
| 6 | 调用点 | **PASS（位置合规；见 S2 的时序隐患）** | 见 §3.2 |
| 7 | `closure()` | **PASS** | 见 §3.3，未发现会漏钉的运行期输入 |
| 8 | 测试质量 | **有发现（S1）** | 24 个用例（非 25）；SIM_* 单测是真反例；但接线/保留函数几乎无保护 |
| 9 | t545 已知失败 | **解释成立，但失败行是 :356 不是 :357** | 见 §3.4 |

测试实跑（副本，`PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src python3 -m pytest src/tests -q -p no:cacheprovider`）：**143 passed，1 failed**（仅 t545）。基线同样跑：34 failed（其中 test_t595_scope.py 占大多数，另有 t579 多条与 t545；t545 的原因是旧 `BATCH_STOP_UTC` 触发 `R7_BATCH_CUTOFF_REACHED`）。

## 3. 关键证据

### 3.1 `simulate()` 绕过路径排查（sim_assert.py:193-223）
逐个输入的落点（均 `rpc` 已发出 1 次请求，除注明）：
- `status='0x01'/'0X1'/int 1` → :207 `EXECUTION_REVERTED`（误标但闭合）。`returnData='0X'/None/缺失` → :209 `UNEXPECTED_RETURN_DATA`。
- `logs` 为 dict/None/缺失 → :211 `ARB_EVENT_NOT_UNIQUE`。`topics[0]` 大写 → :214 `NOT_UNIQUE`（count=0）。事件地址仅大小写不同 → 视为同一地址（:212 两侧 `.lower()`，正确）；换成别的地址 → 不计入。
- `data` 192 字节全零：`expected['legs']` 非空时 :218 `EVENT_AMOUNTS_INCONSISTENT`；`data` 95/97 字节 → :216 同码。
- `block_number=0` 且返回 number=1 → 通过（合法）；`block_number=True` → :181 `REQUEST_ANCHOR_INVALID`（`type() is int` 排除 bool），未发请求。
- `expected` 缺 `min_profit_wei/amount_in_wei/legs/block_hash` → 裸 `KeyError`（请求已发出但不返回成功）；`block_number/tightened_final_calldata` 缺 → 请求未发出；`min_profit_wei=None` → 裸 `TypeError`。
- **会"通过"但不可达**的输入：`min_profit_wei` 为 `'0'`/`'-1'`/`' 5 '` 且事件第 3 字为 0（:219 不设自身下限）；`legs=[]` 且事件第 1 字为 0。生产路径里 `expected` 只来自本地 `context()`，且 `validate_intent` 要求 2–4 腿（adapter:1369）、`plan.min_profit >= required_profit`（:2045）先行拦截，故无实际绕过。
- `config.test_only_fixture` 只影响 `refresh_and_simulate`（sim_assert.py:244-246）：`inputs_path is None` 且为 fixture 时返回 `None` 不模拟；非 fixture 则 `INPUTS_REQUIRED`。fixture 配置在实盘被 adapter:2002-2003、r7_batch:423-428 拒绝，且生产 `validate_intent` 要求 `inputs_path`（adapter:1397-1398）。不扩大既有语义。
- 事件只比 `topics[0]`（:213），回执核验是 `topics == [topic]`（adapter:1743）。多带 topic 的同签名事件不可能存在（topic0 即签名哈希），仅口径不一致，见 N2。

请求侧：`check_simulation_request`(:174-191) 在发送前对 overrides、锚点（拒 latest/pending/earliest/safe/finalized/非 hex(N)）、块数/调用数/键集合、calldata 逐项自检，先于 `rpc.call`（:195-196）。

### 3.2 调用点（行号为新版）
- `sim_assert.refresh`（仅 prepare 比对，无模拟）：`read_snapshot` adapter:1505-1507；`estimate_final_shape` :1806-1807（之后紧跟 `verify_simulation` :1808）。
- `refresh_and_simulate`（prepare + 恰好一次 `eth_simulateV1`）：`readonly_preflight` :1968-1969；`send_once` :2065-2068。二者互斥，每条候选签前**恰好一次**最终模拟。位置：在 `estimate_final_shape`（readonly :1951 / live :2043）与预算闸之后，在预占 :2074、signer :2078、`build_signing_dict` :2083、`verify_estimated_signing_shape` :2089、签名 :2092 之前；在 `WalletLock` 内。
- 另有 `derive_intent` 里的一次（record_inputs.py:183-184，规格 §4#2 要求），所以**每条候选总共 2 次 `eth_simulateV1`**，见 S3。
- 我用 t579 的 `FullDerivedSender` 夹具做集成实验（副本内，仅替换假链的模拟回答）：终局模拟返回 status 0x0 / 事件第 3 字为 0 / 无事件 → 分别 `SIM_EXECUTION_REVERTED` / `SIM_NET_PROFIT_BELOW_MIN` / `SIM_ARB_EVENT_NOT_UNIQUE`，`signers_created=0`、`submissions=0`、扩展账本只有 `import`（未预占）。对照组正常：`import,reserve,signed,submit_started,submitted,settled`，`eth_simulateV1` 在 RPC 序列里位于最后一次 prepare 之后、回执之前。

### 3.3 `closure()`（sim_assert.py:274-300）
运行期读取的外部文件只有：输入清单/四输入/qualification（adapter:1827-1834 已钉）、每个代币行的 `source_files`（`asset_identities` :91-94）、`pool_universe`（:117-119）。`closure` 钉了后两者并递归 `{path,sha256}`，base 与 `ri.source_files` 同为 `qualification_path.parent`。缺 `pool_universe`/`source_files` 时 closure 静默跳过，但 `prepare`/`_qualify_sender_asset_registry` 会先行 fail-closed，到不了签名。`sim_assert.py` 已进 `candidate_digest`（adapter:189）。未发现漏钉。注意终审 `host_files` 必须包含 universe 文件（作者已披露）。

### 3.4 项 9
t545 :232 用真实时钟 `synthetic_now`；:356 断言 `daily_spent_wei[今日] == SYNTHETIC_DAY_FEE + 21000`，而 `SYNTHETIC_DAY_FEE` 是夹具原生账本在 **2026-10-16** 的当日费用，只在"今天恰为 10-16"时成立。我在副本里把 `time.time/time_ns` 回拨 2 天（仅诊断，未入库）→ 该用例 `1 passed`；基线副本同一用例因旧 `BATCH_STOP_UTC` 在 :347 就以 `R7_BATCH_CUTOFF_REACHED` 失败。:357 的 `rollback_by_day["2026-10-16"]` 本身不依赖今日，不是触发点。结论：时钟脆弱的老测试，非本次改动引入，也不是模拟接线问题（该用例走 fixture 跳过分支，见 §3.1）。

## 4. 发现清单

### BLOCKER
无。

### SHOULD-FIX
**S1 接线与保留函数零回归保护。** 我对副本做了 12 个接线变异，**全部存活**（整套测试相对基线无新增失败；t545 另在回拨时钟的诊断下对 W1/W4/W9 也照过）：删掉 `send_once` 终局 `refresh_and_simulate`（adapter:2067-2068）；删 `readonly_preflight` 的那次（:1968-1969）；删 `derive_intent` 的 `simulate`（record_inputs.py:184）；`refresh_and_simulate` 改成不模拟只返回 None；删 `estimate_final_shape` 的 `refresh`（:1807）/`read_snapshot` 的 `refresh`（:1507）；删 `verify_simulation` 调用（:1862）；删 `closure` 并入（:1845）；**删 `qualify_route` 里的 `assert_sender_plan`（record_inputs.py:161）**；删 context 等值检查（:162-163）；把 `sim_assert.py` 从 `candidate_digest` 去掉（adapter:189）；放开非 fixture 的 `inputs_path is None`。原因：`test_t595_scope.py` 被删后，`test_changed_actual_plan_cannot_reuse_unmodified_context`（唯一覆盖 `ACTUAL_PLAN_CONTEXT_MISMATCH` 的用例）无替代；全套测试里没有任何断言数过 `eth_simulateV1` 请求或检查其相对签名的位置；t579 的假链对任何请求都回"成功"（synthetic_scope_support.py:15-27，净利取 `plan.min_profit+1`，自证型）。建议补：①集成负例（终局模拟失败 ⇒ 无预占/无 signer/无提交，即我 §3.2 的实验）；②断言一次 live/readonly 过程中最终 `eth_simulateV1` 恰 1 次且位于 `eth_estimateGas` 之后；③恢复 `assert_sender_plan` 反例（改腿/改 calldata/改 owner 各一）；④`words[2]==min_profit` 边界（变异 `<`→`<=` 也存活）。

**S2 慢模拟 ⇒ 预占后才发现过期 ⇒ `aborted` ⇒ 账本永久 stopped。** 旧版 `tax_scope.refresh` 在 `estimate_final_shape` 内、其收尾的新鲜度闸（adapter:1815）**之前**；新版最重的两步（`_current` 的 ~10 次串行 RPC + 模拟）落在 :2068，而该处之后到 :2077 才有新鲜度检查，中间隔着预占 :2074。实验：终局模拟人为睡 0.40 s → `PRODUCER_RECORD_STALE_OR_FUTURE`，账本事件 `import,reserve,aborted`，`state['stopped']=True`（adapter:973 对 aborted 置 stopped）；没建 signer、没花钱，但整批在原文"STOP 即结束"语义下终止。作者注释（:2065-2066）想避免的正是 aborted，但只覆盖了"模拟本身失败"，没覆盖"模拟耗时使候选过期"。最小修法：`refresh_and_simulate` 之后、预占之前加一行 `validate_producer_freshness(intent, test_fixture=allow_fixture)`（失败即无预占、不 STOP）。

**S3 与授权原文"签前只模拟一次"措辞不一致。** 原文（USER-AUTH-R9.1 第 22 行 (b)）："签前只模拟一次（最终交易形状确定之后、签名之前）"。实现每条候选 2 次：derive 时（record_inputs.py:184，形状未定）+ 终局（:1969/:2068）。规格 §4#2 要求前者，§8.3 只合并了三个 `refresh` 点，作者在 MANIFEST §6.6 也提出了该疑问。无资金风险，但是（i）多一次串行 RPC 在候选→签名的关键路径上；（ii）derive 时模拟失败会让 `r7_batch` 整进程 `BLOCKED` 退出（r7_batch:488-494，既有的"首个 GateFailure 即停"行为叠加新的高频失败类）。需一级裁决：删 derive 那次（`refresh` 本就忽略 `simulation` 键，sim_assert.py:232），或在终审记录里明文认可 2 次。

**S4 代币原件/池 universe 的字段口径是作者自定，尚未与"(a) 原件"轨道对齐。** 规格只说"原件里登记的 runtime_keccak256 / 实现地址"。实现要求每个 `rh-asset-tax-proof/v1` 原件含 `runtime_keccak256`、`proxy_kind∈{DIRECT,EIP1967,EIP1167}`、`implementation`、`implementation_runtime_keccak256`，且 **qualification 里所有代币行**都必须齐（sim_assert.py:87-112，不止路线上的）；池 code_hash 经 qualification 新增键 `pool_universe`（:117）取自 universe。我用真实 `t1l-posthoc-pop-20261017T0455Z/universe.json` 跑 `pool_code_hashes`：299 个池解析成功，裁决表里 2 个抽查池的 code_hash 与登记值一致，即 universe 侧口径可用；代币原件侧此刻仓库里没有真实样本可验。若 agy 产出的原件字段名/proxy_kind 取值不同（如 OZ legacy/EIP-1822 槽型代理），首次 readonly 即 `SIM_ASSET_CODE_IDENTITY_INVALID`（闭合但卡死）。建议把该 schema 写进提取规格并给一份金样例。

### NOTE
- N1 `qualify_route` 保留了 `scope_context['context']==expected_context` 一行（record_inputs.py:162-163），规格只说"删除 validate 调用"。它等价于被删 `validate` 的首行，纯本地比对，fail-closed，作者已披露（MANIFEST §6.8）。同函数错误码因改名变为 `SIM_SENDER_CONTEXT_REQUIRED_OR_CHANGED`。
- N2 事件只比 topic0（sim_assert.py:213）而回执核验要求 `topics==[topic]`（adapter:1743），两处口径不一；`status=='0x1'` 但带 `error` 键也会通过（真节点不会出现）。
- N3 `simulate()` 自身不校验 `expected` 的形状/下限：缺字段抛裸 `KeyError/TypeError` 而非 `GateFailure`，r7_batch 只捕获 `GateFailure/BatchFailure/OSError`（:488、:495），会是回溯退出（仍未签名）。生产里 `expected` 只来自 `context()`，不可达。
- N4 `verify_simulation`（sim_assert.py:250-272）比对的是用同参重建的 `build_signing_dict`，并未拿 adapter:2083 实际传给 `sign_transaction` 的那个 `transaction`，规格 §3.4 的"适配器即将签的那份"字面未满足；基线 `verify_transaction` 也是同参重建，属继承。
- N5 交付证据不全：`DELIVERY/pytest.stdout` 内容为 "NOT RUN"，MANIFEST 写"测试未运行"；`pytest.stdout` 比最终源码早（16:18 对 16:30）。本评审的 143/1 是首次可信实跑。用例数 24，非 25。
- N6 规格 §8.2 称 `eth_getStorageAt` "T595 已含"，事实是基线 `READ_METHODS`（adapter:73-77 基线版）没有；新增是必需且只读，无问题。
- N7 每次 `send_once` 里 prepare 跑 3 轮（read_snapshot/estimate/终局）+ derive 1 轮，我夹具里每轮 9 次 `eth_getCode` + 1 次 `eth_getStorageAt` 全串行；§8.4 的耗时必须在实盘机量。`_current` 每次还重读/重解析全部输入文件。
- N8 授权原文称"55 个钉死地址每笔签前比对"，实现按规格 §3.1 只比路线闭包（5–11 个）。我认为合理（路线外地址无关），但请一级确认字面读法。
- N9 变异存活仅 2 个：`<`→`<=` 边界（S1 已列）、移除 'latest' 字面清单（被 `anchor!=hex(N)` 兜住，等价变异）。其余 17 个 sim_assert 内部变异全部被 test_sim_assert.py 杀死。

## 5. 测试质量逐项（test_sim_assert.py，24 例）
真反例（构造违规输入→断言错误码，且变异可杀）：REVERTED、UNEXPECTED_RETURN_DATA、NET_PROFIT_BELOW_MIN、NOT_UNIQUE×2（含别地址/错 topic）、AMOUNTS_INCONSISTENT（腿数/±1/长度）、ANCHOR_MISMATCH（父哈希/N/N+2）、RESULT_AND_CALL_SHAPE、CODEHASH_MISMATCH（代币/实现/池）、PROXY_IMPLEMENTATION_CHANGED、unregistered_pool、request×4（override 顶层+块层、latest/pending/N+1/int、多块/多调用，均断言 `rpc.calls==[]`）、ROUTE_TAX_PROOF_MISSING、ROUTE_POOL_QUALIFICATION_MISMATCH（少/多一个池）、FINAL_SHAPE（含 owner/to/calldata/空 sim_context/非法 nonce·gas·fee）。
偏弱：`test_SIM_CURRENT_SCOPE_CHANGED` 对 `load_inputs/from_intent/qualify_route/decode_arb_calldata` 全 mock，只证明比较逻辑；`test_verify_simulation_positive`、`test_read_whitelist…`、`test_closure…`（期望值取自自己的夹具）近似自证；请求构造反例通过 `mock.patch(build_simulation_request)` 注入，测的是校验器而非真实构造器（正向用例已逐字比对真实请求，可接受）。
对既有 3 个测试文件的改动：`offline_cli_entry.py` 仅 import 改名；`test_t579_complete_cli.py` 仅给假链加 `eth_simulateV1/eth_getStorageAt` 分支；`synthetic_scope_support.py` 整体重写为新夹具。**未发现把断言改松**（无任何 assert 行被改动）；但 `test_t595_scope.py`（34 例）被整体换成"import 必败"1 例，S1 已述覆盖损失。

## 6. 我没能验证的事
1. 真实 `eth_simulateV1` 在自有节点/家庭节点上的返回形状（`number=N+1`、`parentHash`、`logs` 大小写、`traceTransfers` 对 logs 的影响）——全程离线，仅依赖规格 §3.2 的 2026-10-18 修订描述。
2. 真实代币原件（`rh-asset-tax-proof/v1`）是否带 S4 所需字段——仓库里没有真实样本，只有夹具。
3. 实盘机正式 CLI readonly 到签名前（规格 §6.4）、§8.4 的 `candidate_to_signed_ns` 中位/p90、与 ~114 ms 块间隔的对比。
4. `USER-AUTH-R9.1-DRAFT.txt` 是否与用户 07:21Z 实际贴出的原文逐字节一致（我只证明该文件的 sha256 = 代码常量；"DRAFT"文件名与实贴关系无法在只读环境核）。
5. 一级所称"终审 `host_files` 记录"内容、config/evidence 侧是否已按新 `stop_at_utc` 与新授权 SHA 重生成（生产配置不在本评审范围）。
6. 只读工作树未直接运行 pytest（避免写 `test-artifacts`）；用同构副本（符号链接 `references/` 等）代替，结果应与 WT 内一致，但我未在 WT 内复核。
7. 多进程/真实网络下 `r7_batch` live 追随模式（`follow=True`）的行为、真实 RPC 时延分布。
8. 日期相关：除 t545 外是否还有仅在特定日期通过的测试——本次实跑只覆盖 2026-10-18。
