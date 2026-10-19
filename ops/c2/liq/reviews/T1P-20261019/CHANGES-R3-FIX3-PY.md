# CHANGES-R3-FIX3-PY：上线前小修轮 FIX3（Python）——等回执期间的 RPC 传输错误与超时同口径重试

日期：2026-10-19（二级执行器）。依据：`../T1O-RULINGS.md` 第 17 行（Python FIX2 未决 2：等回执期间 RPC 传输错误改为与超时同口径，最多重试 3 次，与 Rust R10 瞬时语义一致）；上一轮说明 `CHANGES-R2-FIX2-PY.md` "未决 2"。

## 范围与约束

- 只改了 `python/` 下 2 个非 b2 文件：`g2_reconcile.py`、`tests/test_g2_reconcile.py`。`python/b2/` 一个字节没动；没碰 `worktree/`；没写 W3 之外任何目录。
- 没连任何网络端点，没读任何钥文件，没发任何交易。所有新测试用进程内假链；"真 HTTP 状态码/套接字复位"那条测试把 `http.client.HTTPConnection` 整个换成假类，没有打开任何 socket。每个相关测试都断言 `eth_sendRawTransaction` 不出现。
- 没放宽任何资金闸、nonce 闸、停止哨兵、CLOSEOUT 语义：重试用尽后的结局与原来的超时耗尽完全相同（CLOSEOUT_UNKNOWN 立即发 stop，Rust 写 `unknown`+`stop`，预留不释放，账本 halt）。

## 先弄清的现状

- 等回执在 `g2_reconcile.py` 的 `wait_receipt()`，它调 b2 `rt.wait_canonical_receipt`（b2 本身一次最多读 60 次、15 s 回执期限、60 s 总期限）。
- 原"超时"口径（Z12）：b2 抛三种 GateFailure 之一——`RECEIPT_NULL_BOUNDED_UNKNOWN_NO_RETRY`、`CANONICAL_15_CONFIRMATIONS_UNKNOWN_NO_RETRY`、`RECEIPT_READ_BUDGET_EXHAUSTED`——就整个重等一遍，最多再等 3 次（共 4 次等待，`RECEIPT_WAIT_RETRIES=3`），重试之间不额外 sleep（等待本身就耗时）；用尽后重新抛出最后一次失败，`closeout_attempt` 捕获后返回 unknown。计数器 `receipt_attempts` 写进 `closeout` 日志行。其余任何失败（改链、RPC 错、内容不符）立即抛出。
- 原"传输错误"：b2 的 `JsonRpcReadOnlyAdapter.call` 把传输层的**任何**异常（连接拒绝/复位、DNS、套接字超时、`_single_http_post` 对非 200 抛的 `RPC_HTTP_STATUS_UNKNOWN_NO_RETRY`、响应超长）统一包成 `RPC_TRANSPORT_UNKNOWN_NO_RETRY`（`error_type` 记原异常类名）。该码不在 Z12 的三种超时里，所以第一次出现就直接 CLOSEOUT_UNKNOWN。
- 内容错在 b2 里是另一些码：`RPC_ID_OR_ERROR_INVALID`（JSON-RPC 返回了 error 对象/ID 不符/无 result）、`RPC_JSON_INVALID`（200 但不是 JSON）、`RPC_RESPONSE_SIZE_OR_TYPE_INVALID`、`RECEIPT_REORG_OR_NONCANONICAL` 等；以及 `verify_receipt` 里所有"回执/交易内容不符"。

## 改动（`g2_reconcile.py`）

| 位置 | 改动 |
|---|---|
| 模块文档串 `:20-26` | 新增 FIX3 条目，说明口径 |
| `:71-77` | 新常量 `RECEIPT_WAIT_TRANSPORT = {RPC_TRANSPORT_UNKNOWN_NO_RETRY, RPC_HTTP_STATUS_UNKNOWN_NO_RETRY}`（传输类）与 `RECEIPT_TRANSPORT_RETRY_S = 2.0`（传输错误后重等前的停顿；对应 Rust X1"同一笔两次读间隔 ≥2 s"，也与 Y4 的 2 s 一致）。注释写明 `RPC_JSON_INVALID`/`RPC_ID_OR_ERROR_INVALID`/`RPC_RESPONSE_SIZE_OR_TYPE_INVALID` 是内容错，故意不在集合里 |
| `wait_receipt` `:371-396` | 同一个 `for attempt in range(retries + 1)` 循环、**同一个计数器**：捕获 GateFailure 后，码属于"超时三种"或"传输类"就重等，否则立即抛；已到上限（`attempt == retries`）时无论哪类都重新抛出最后一次失败。传输类重等前 `sleeper(transport_retry_s)`，超时类仍无停顿（保持原行为）。新增可选形参 `transport_retry_s`、`transport_out`（收集被重试的传输错误码） |
| `closeout_attempt` `:398-475` | 新形参 `receipt_transport_retry_s`；收集 `receipt_transport`；返回字典（settled 与 unknown 两种）新增键 `receipt_transport_retries`（被重试的传输错误次数）。其余逻辑一字未动 |
| `Reconciler` `:513-540, :709` | 新构造形参/属性 `receipt_transport_retry_s`，透传给 `closeout_attempt` |
| `closeout` 日志行 `:715` | 多记一个字段 `receipt_transport_retries` |

口径总结：一次 closeout 里，等回执最多 4 次等待（1 次 + 3 次重试），**超时与传输错误共用这一个上限**，任意混合；第 4 次等待再失败就抛出该次的失败码（传输错误耗尽 → `RPC_TRANSPORT_UNKNOWN_NO_RETRY`，超时耗尽 → `RECEIPT_NULL_...`），随后与原来完全相同地走 CLOSEOUT_UNKNOWN。传输错误可发生在等待的任何阶段（读回执、`eth_getTransactionByHash`、`eth_getBlockByNumber`、`eth_blockNumber`），重试都是把整个等待从头再来。

## 单测（`tests/test_g2_reconcile.py`，全部新增在 Z12 测试之后，`:892-1148`）

辅助：`_plan_receipt_reads`（`:892`，按"第 i 次等待"编排：`timeout` / `transport` / `http5xx` / `ok`，并记录实际发起的等待数、是否有第 5 次等待）、`_closeout_row`（`:925`）。

| 测试 | 证明 |
|---|---|
| `test_fix3_two_transport_errors_then_third_wait_settles_normally`（`:928`） | 传输错误（连接复位、HTTP 状态类各一次）2 次后第 3 次成功 → 正常 settled：只发 settle、无 stop；settle 事件与无故障对照世界逐字相同；停顿恰为 `[2.0, 2.0]`；Rust 落账后 b2 严格重放通过 |
| `test_fix3_three_transport_errors_then_4th_wait_settles`（`:946`） | 上限是 3 次**重试**（共 4 次等待），第 4 次仍可成功，`receipt_attempts=4`、`receipt_transport_retries=3` |
| `test_fix3_transport_errors_exhausted_same_outcome_as_timeout_exhaustion`（`:957`） | 4 次等待全是传输错误 → 与超时耗尽同一结局：同样的决策/消息，仅发 1 条 `CLOSEOUT_UNKNOWN` stop（内容与超时对照世界逐字段相同，除 sequence），`receipt_attempts` 同为 4，码 `RPC_TRANSPORT_UNKNOWN_NO_RETRY`；最后一次失败后不再停顿；Rust 落账后账本 `unknown`+`stop`、预留仍在 pending、halt，与超时世界一致 |
| `test_fix3_transport_and_timeout_share_one_cap_of_three_retries`（`:986`） | 混合共用上限，5 个子用例：超时×3+传输 → 第 4 次即终、不额外送传输重试；传输×3+超时 → 终于超时码；交替耗尽；交替第 4 次成功；2 超时+1 传输+成功。每个子用例断言等待总数、"从不发起第 5 次等待"、停顿次数 |
| `test_fix3_transport_error_in_confirmation_phase_restarts_the_wait`（`:1013`） | 在确认阶段（`eth_getTransactionByHash` / `eth_getBlockByNumber` / `eth_blockNumber` 各一次）出传输错误，也重等并最终 settled |
| `test_fix3_real_http_status_and_socket_errors_are_retried_through_the_b2_adapter`（`:1034`） | 不 mock b2 的错误路径：真 `JsonRpcReadOnlyAdapter` + 真 `_single_http_post` 跑在假 `http.client` 连接上；HTTP 503、套接字复位、HTTP 502 各一次后成功 → settled，`receipt_transport_retries=3` |
| `test_fix3_content_errors_are_not_retried`（`:1074`） | 内容错仍立即走原逻辑：JSON-RPC error 对象、200+非 JSON、确认阶段的 error 对象、回执 `transactionHash` 不符——都是 `receipt_attempts=1`、`receipt_transport_retries=0`、无停顿、立即 CLOSEOUT_UNKNOWN stop，码分别为 `RPC_ID_OR_ERROR_INVALID` / `RPC_JSON_INVALID` / `RPC_ID_OR_ERROR_INVALID` / `RECEIPT_HASH_BINDING_INVALID` |
| `test_fix3_wait_receipt_classification_table`（`:1105`） | 分类表：3 个超时码 + 2 个传输码被重试（只有传输码触发 2.0 s 停顿）；9 个内容类码调用 1 次即抛、不停顿 |
| `test_fix3_wait_receipt_cap_is_shared_and_configurable`（`:1128`） | 直接对 `wait_receipt` 的混合序列验证共用上限、重新抛出的是最后一次失败的码；`retries=0` 时首个传输错误即终局（b2 原口径）；停顿可配 |

反向验证：把 `RECEIPT_WAIT_TRANSPORT` 临时置空（等于改前分类），8 个行为测试失败，只有"内容错不重试"那条照常通过（行为未变）——说明新测试确实锁住了新行为。

## 全量测试

命令：`cd python && /usr/bin/env python3 -m pytest -q tests`（本轮没有另行指定解释器）。

- **本轮改后：97 passed，0 failed，2 skipped**（2.0 s）。
- 本轮改前、在 W3 内实测的基线是 **88 passed，0 failed，2 skipped**；比上一轮文档里的 "89 passed, 1 skipped" 多 1 个 skip，原因是 W3 里没有 `staging-r2/`（`test_staging_b2_registry_is_55_and_matches_the_delivered_file` 因"b2 staging package or staging-r2/code-registry.json not present"而 skip），与本轮改动无关。
- 两个 skip：`test_g2_reconcile.py` 的 Rust 往返夹具 `ext-ledger-roundtrip.jsonl`（Rust 半边未产出）、`test_r2_tools.py` 的 staging 登记表比对（本机无 staging 包）。
- 新增 9 个测试：88 + 9 = 97，吻合。

## b2 拷贝清单自核

- `cd python/b2 && shasum -a 256 -c ../B2-COPY-MANIFEST.sha256`：**36 OK / 0 FAILED**（36/36）。
- `r2_digest.verify_b2_copy()` 返回 36。
- `b2/` 下没有 `__pycache__` / `.pyc`。
- 对 `../BASE-FIX2-MANIFEST.sha256`（321 项）全量重算：只有 3 项与起点不同——`python/g2_reconcile.py`、`python/tests/test_g2_reconcile.py`、`python/.pytest_cache/v/cache/nodeids`（跑 pytest 的缓存产物）；没有新增文件。

## 改动文件 sha256（第一版交付时；已被文末 §裁定后补丁 的新 sha 取代）

| 文件 | 改前 | 改后 |
|---|---|---|
| `g2_reconcile.py` | `4d355588c8232464e5adae0dee0d76466216b307d382ad9eb703393a9aef3d67` | `5ba2d7451f5cb8d0af1085130605e886f9e3bf41c33bc66f1dc99fad833b0b10` |
| `tests/test_g2_reconcile.py` | `b4acfa8521901882756db2ce77e5646767a7e5fd12d8cb87e4bf3e12238af1bf` | `84c6db91ed2f335aa34185577c69372a3da258aefd5c0d43e242195d2bcc21a7` |

**候选摘要会变**：`g2_reconcile.py` 在 `r2_digest.R2_PYTHON_FILES` 里，所以 level-1 终审记录和 Rust `python_files` 必须按新 sha 重做。`g2_common.py`、`g2_lease_issuer.py`、`make_code_registry.py`、`r2_digest.py` 未变（sha 同上一轮 `04bc0117…ade28`、`055a82f2…53ecd`、`b4d9e0e7…15334`、`1a549dfa…24cd7`）。我没有重新生成 `code-registry.json`（W3 里也没有 staging-r2；本轮没改任何会影响它的输入）。

## 未决 / 请一级裁定

1. **（已由一级裁定采纳，见文末 §裁定后补丁）收到回执之后的两次读（`eth_getTransactionCount` / `eth_getBalance`，`closeout_attempt` 里的 closeout nonce/余额核对）本轮没动**：裁定原文是"等回执期间"，我严格按此范围改。这两次读若遇传输错误，仍立即 CLOSEOUT_UNKNOWN。若要把它们也纳入同一上限，是同一个辅助函数的几行改动，但属于范围扩大，等你裁定。
2. **"HTTP 200 但响应体不是 JSON"（`RPC_JSON_INVALID`）我归为内容错、不重试。** 依据是 b2 把它与 `*_TRANSPORT_*` 分成两个码；HTTP 5xx（非 200）则属传输类。若你想把"网关返回 200 的垃圾页"也算瞬时，把该码加进 `RECEIPT_WAIT_TRANSPORT` 即可（同时改 `test_fix3_content_errors_are_not_retried` 与分类表测试）。
3. **"最多重试 3 次"我按 Z12 同口径理解为 1 次 + 3 次重试 = 4 次等待。** 交付要求里写的"连续 3 次传输错误 → 与超时耗尽同一结局"，在本口径下对应 **4 次**连续传输错误（3 次传输错误后第 4 次成功仍正常结算，有测试锁住）。若你的本意是总共只等 3 次，需要改的是共用常量 `RECEIPT_WAIT_RETRIES`（会连带改变超时口径与 `test_receipt_timeout_after_4_waits_*`），请明示。
4. 因 b2 适配器会把传输层里的**任何**异常（含 `validate_read_url` 抛的"URL 不是批准字面量"）都包成 `RPC_TRANSPORT_UNKNOWN_NO_RETRY`，一个配置错误的 URL 现在会多停顿 3×2 s 才判 UNKNOWN。生产里 `main()` 启动时已 `require_node_rpc_url`，所以不可达，仅记录。
5. 最坏时延：传输错误重试每次多 2 s，上限多 6 s；整个 closeout 仍由 4 次 b2 等待（每次 ≤60 s）界定，`tick` 同步阻塞的特性与之前一致。
6. `closeout` 日志行（`g2-reconcile-log/v1`）多了字段 `receipt_transport_retries`；只有人读/巡检用，没有严格键集的解析方。

---

# 裁定后补丁（一级复核 ACCEPT 后的追加裁定）

一级裁定：(1) 采纳扩大——`closeout_attempt` 收到回执后的 `eth_getTransactionCount` / `eth_getBalance` 遇传输类码同样重试，单独计数、上限同为 3 次重试、间隔 2 s，用尽按原逻辑 UNKNOWN，内容错不重试，日志/结果字典加 `post_receipt_transport_retries`；(2) `RPC_JSON_INVALID` 维持内容错（上文未决 2，无改动）；(3) 1+3=4 次等待口径确认（上文未决 3，无改动）；(4) 配置错误 URL 多停顿，仅记录（上文未决 4，无改动）。约束同前：只改 `python/` 非 b2 文件，没连网，没读钥，没发交易。

## 改动（仍只有 `g2_reconcile.py`、`tests/test_g2_reconcile.py`）

| 位置 | 改动 |
|---|---|
| 模块文档串 `:26-30` | 新增 FIX3b 条目 |
| `:82` | 新常量 `POST_RECEIPT_TRANSPORT_RETRIES = 3` |
| 新函数 `call_with_transport_retry` `:402-417` | 单次只读 RPC 调用：抛出的码属于 `RECEIPT_WAIT_TRANSPORT`，且共享预算列表 `retried_out` 里不足 `retries` 项时，记入列表、`sleeper(retry_s)`（默认 2.0 s）后重调；预算用尽则重新抛出该传输错误；任何其他码（JSON-RPC error 对象、非 JSON、`CLOSEOUT_*_INVALID` 等）立即抛出，不重试 |
| `closeout_attempt` `:421-507` | 新形参 `post_receipt_retries`（默认 3）；`eth_getTransactionCount` 与 `eth_getBalance` 两次读都经 `call_with_transport_retry`，**共用同一个预算列表** `post_receipt_transport`（两次读合计最多 3 次重试，不是各 3 次；这是我对"单独计数、上限 3"的保守理解——如要各 3 次，只需给两次读各传一个新列表）；间隔复用 `receipt_transport_retry_s`（2.0 s）。预算与等回执的上限（`receipt_attempts`）**互相独立**：等回执最多 3 次重试，之后的两次读另有 3 次。结果字典（settled 与 unknown 两种）与 `closeout` 日志行新增 `post_receipt_transport_retries` |
| `Reconciler` `:545-574, :744, :751` | 新构造形参/属性 `post_receipt_retries`，透传；`closeout` 日志行多记 `post_receipt_transport_retries` |

用尽后的结局与原 UNKNOWN 完全一致：`closeout_attempt` 的 `except Exception` 照旧返回 `{"kind": "unknown", "code": "RPC_TRANSPORT_UNKNOWN_NO_RETRY", ...}`，立即发一条 CLOSEOUT_UNKNOWN stop，Rust 写 `unknown`+`stop`，预留不释放，账本 halt。最后一次失败后不再停顿。没有放宽任何闸；重试读的仍是 `latest` 的 nonce / 余额，与之前"等多久读多久"的语义一致，后续的 `nonce_after == nonce + 1` 与 `balance_before - balance_after == actual_fee` 核对一字未动。

## 新增单测（`tests/test_g2_reconcile.py`，`:1152-1319`，6 个）

辅助：`_fail_reads`（`:1152`，让指定方法的前 N 次调用抛传输错误：套接字复位或 b2 的 HTTP 状态 GateFailure）。

| 测试 | 证明 |
|---|---|
| `test_fix3b_post_receipt_read_transport_errors_twice_then_settles`（`:1170`） | nonce 读或余额读（× 复位/HTTP 状态两种）2 次传输错误后第 3 次成功 → settled；只发 settle、停顿恰为 `[2.0, 2.0]`、`post_receipt_transport_retries=2`、`receipt_attempts=1`；settle 事件与无故障对照逐字相同；Rust 落账后 b2 严格重放通过 |
| `test_fix3b_post_receipt_budget_is_three_retries_shared_by_nonce_and_balance`（`:1192`） | 共用预算：nonce 1 次 + 余额 2 次 = 3 次重试仍 settled；nonce 2 次 + 余额 2 次 = 4 次失败 → UNKNOWN（`post_receipt_transport_retries=3`） |
| `test_fix3b_post_receipt_transport_errors_exhausted_same_outcome_as_before`（`:1211`） | 每次都失败（nonce 读、余额读各一遍）→ 共 4 次调用后 UNKNOWN，码 `RPC_TRANSPORT_UNKNOWN_NO_RETRY`；仅发 1 条 CLOSEOUT_UNKNOWN stop，内容与改前的 UNKNOWN（回执永不出现的对照世界）逐字段相同；账本 `unknown`+`stop`、预留仍在 pending、halt；停顿 `[2.0]*3` |
| `test_fix3b_post_receipt_content_errors_are_not_retried`（`:1237`） | nonce 读与余额读各 3 种内容错——JSON-RPC error 对象、200+非 JSON、节点答了非数字（`CLOSEOUT_NONCE_INVALID` / `CLOSEOUT_BALANCE_INVALID`）——都是 0 次重试、无停顿、立即 CLOSEOUT_UNKNOWN stop |
| `test_fix3b_post_receipt_budget_is_separate_from_the_receipt_wait_cap`（`:1271`） | 两个预算独立：等回执用满 3 次重试（`receipt_attempts=4`）后，读 nonce/余额仍有各自的 3 次重试，最终 settled，停顿 `[2.0]*6` |
| `test_fix3b_call_with_transport_retry_classification_and_cap`（`:1282`） | 辅助函数分类表：2 个传输码重试，3 个超时码 + 5 个内容类码立即抛；共享预算跨两次调用生效；`retries=0` 时首个传输错误即终局 |

反向验证：把 `call_with_transport_retry` 临时换成直接 `rpc.call`（等于改前行为），5 个行为测试失败，只有"内容错不重试"那条照常通过。

## 全量测试与自核

- `cd python && /usr/bin/env python3 -m pytest -q tests`：**103 passed，0 failed，2 skipped**（2.1 s）。构成：W3 改前 88 + FIX3 第一版 9 + 本补丁 6 = 103；两个 skip 同前（Rust 往返夹具未产出；本机无 staging 包）。
- b2：`cd python/b2 && shasum -a 256 -c ../B2-COPY-MANIFEST.sha256` 为 **36 OK / 0 FAILED**；`r2_digest.verify_b2_copy()` 返回 36；`b2/` 下无 `__pycache__` / `.pyc`。
- 对 `../BASE-FIX2-MANIFEST.sha256` 全量重算：与起点不同的只有 `python/g2_reconcile.py`、`python/tests/test_g2_reconcile.py`、`python/.pytest_cache/v/cache/nodeids`（pytest 缓存产物）；唯一的新文件是本说明 `python/CHANGES-R3-FIX3-PY.md`。`worktree/` 未动。

## 当前改动文件 sha256（以此为准）

| 文件 | 起点 | FIX3 第一版 | 裁定后补丁（当前） |
|---|---|---|---|
| `g2_reconcile.py` | `4d355588c8232464e5adae0dee0d76466216b307d382ad9eb703393a9aef3d67` | `5ba2d7451f5cb8d0af1085130605e886f9e3bf41c33bc66f1dc99fad833b0b10` | `a7d5ef90ca49ebbc1f7055b8d7a3e41415596d1d3f2ceb583c522fda7bba2481` |
| `tests/test_g2_reconcile.py` | `b4acfa8521901882756db2ce77e5646767a7e5fd12d8cb87e4bf3e12238af1bf` | `84c6db91ed2f335aa34185577c69372a3da258aefd5c0d43e242195d2bcc21a7` | `c00c01af396541eae333420881363a63fb0965352bbdea92b771cb8295a18330` |

`g2_reconcile.py` 仍在 `r2_digest.R2_PYTHON_FILES` 里，候选摘要、level-1 终审记录与 Rust `python_files` 须按上表"当前"sha 重做。本说明自身的 sha256 见交付报告（文档不含自身哈希）。

## 仍待你知悉
- 最坏时延再加：后读两次的传输错误重试最多多 6 s（共用 3 次 × 2 s），与等回执的最多 6 s 合计，传输错误造成的额外停顿最多 12 s；整个 closeout 仍由 4 次 b2 等待（每次 ≤60 s）加这些停顿界定，`tick` 同步阻塞特性不变。
- 共用预算的理解：我把"单独计数、上限 3"读成"后读两次合计 3 次，与等回执的 3 次互相独立"。若你要的是两次读各自 3 次，请明示，改动只有 `closeout_attempt` 里给两次读各传一个新列表。
