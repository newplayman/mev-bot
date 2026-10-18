# 一级（T1M）A 审：sender (b) 改动 —— ACCEPT（代码），测试由一级补跑（2026-10-18T08:35Z）

## 1. 交付与执行器

- 执行器：claude CLI **Opus**（`--effort high --permission-mode acceptEdits`），由**用户本人**在终端派发（一级派发该命令被分类器拦），起 08:03:23Z，`claude_rc=0`，用时约 15 分钟。
- 规格：`wt-liq-t1l-sender-b-20261018T0600Z/SPEC-T1L-SENDER-B.md`（含一级 06:30Z 补的第 11 条＝CHANGE-SPEC-B §8，与 07:55Z 补的两条禁令）。
- **它一个测试都没跑**：`pytest`、`shasum` 在它自己的权限层被拒（`acceptEdits` 只放行编辑，不放行任意命令）。这是一级派发参数选择失误，不计执行器不达标。**全部测试与全部 SHA 核验由一级本轮补做（下列证据均为一级实跑）。**

## 2. 改动集（一级实测，排除 `__pycache__`/`.pytest_cache`/`test-artifacts`）

| 类别 | 文件 |
|---|---|
| 改 | `src/arb_runtime_adapter.py`、`src/r7_batch.py`、`src/record_inputs.py`、`src/tests/offline_cli_entry.py`、`src/tests/synthetic_scope_support.py`、`src/tests/test_t579_complete_cli.py` |
| 增 | `src/sim_assert.py`（300 行）、`src/tests/test_sim_assert.py`、`src/tests/test_t595_scope_removed.py` |
| 删 | `src/tax_scope.py`、`src/tests/test_t595_scope.py` |

范围与规格一致，无越界文件。`grep -rn "tax_scope" candidate-b1/src --include=*.py`（除 `test_t595_scope_removed`）无输出。

## 3. 保留项（一级实测）

- **9 个冻结 pin 与冻结原件 `candidate-final-r3` 逐字节一致**（`cmp` 全 OK）：`src/base/early_smoke.py`、`src/base/native_wei.py`、`src/base/r2_sender.py`、`src/create_entrypoint.py`、`src/frozen_bridge.py`、`src/head_gate.py`、`src/native_ledger_rebuild.py`、`src/base/runtime.bin`、`src/sender_primitive.py`。
- **`record_inputs._qualify_sender_asset_registry` 函数体逐字未变**（与冻结原件 `diff` 空输出）——即 (a) 按代币零税闸未被触碰。
- **11 个资金/次数/窗口常量逐行未变**：`DAY_CAP_WEI` 5e14、`ENVELOPE_CAP_WEI` 2e15、`FLOOR_WEI` 4e14、`ARB_SINGLE_CAP_WEI` 1e14、`PROBE_SINGLE_CAP_WEI` 0、`ROLLBACK_CAP_WEI` 3.9e14、`MIN_PROFIT_RESERVE_WEI` 2e13、`MAX_SUBMIT_STARTED_PER_BATCH` 20、`AUTH_START_UTC`、`AUTH_END_UTC`、`BATCH_STOP_UTC`（后者仍是旧值，属 `SPEC-T1M-PINS.md` 的范围，不是本次任务）。

## 4. 闸逻辑逐条核（一级读代码）

| 规格要求 | 实现 | 判定 |
|---|---|---|
| 请求构造侧 fail-closed（§6） | `check_simulation_request` 在发出前校验：`blockStateCalls` 长度 1、`calls` 长度 1 且与期望 dict 逐字相等、锚点必须等于 `hex(block_number)` 且显式拒 `latest/pending/earliest/safe/finalized`、顶层与块层都不得含 `stateOverrides`/`blockOverrides`，并用 `set(spec)!={...}` / `set(blocks[0])!={'calls'}` 禁止任何多余键 | PASS |
| 锚点断言（修正版） | `parentHash.lower()==expected['block_hash']`（`context()` 存入时已 `.lower()`，两侧同口径，无大小写陷阱）且 `int(number,16)==block_number+1` | PASS |
| §8.1 `returnData` 必须为 `0x` | `if data!='0x': SIM_UNEXPECTED_RETURN_DATA` | PASS |
| §8.1 净利取自事件 | 取 `address==config.contract`（不分大小写）且 `topics[0]==ARB_EXECUTED_TOPIC` 的日志，**恰好一条**；`data` 必须 `0x[0-9a-fA-F]{192}`；`words[0]==len(legs)`、`words[1]==amount_in`、`words[2]>=min_profit`，`words[2]` 作为 `net_profit_wei` 返回 | PASS |
| 事件 topic 口径一致 | `sim_assert.py:19` 与回执核验 `arb_runtime_adapter.py:1739` 用**同一字符串**经 keccak 计算（`ArbExecutedN(uint256,uint256,uint256)`，一级独立重算 `0x29ecd370c31bea9e45d7c195e68872be4fbd1af1cffa443f665ef0c3c1ea4fbb`），模拟与回执不会错位 | PASS |
| §8.2 EIP-1967 实现槽比对 | `prepare()` 对 `proxy_kind=='EIP1967'` 的代币读 `0x360894a1…` 槽，校验格式、**高 12 字节必须为零**（`int(value,16)>>160`）、低 20 字节等于登记的 `implementation`，否则 `SIM_PROXY_IMPLEMENTATION_CHANGED` | PASS |
| §8.3 签前只模拟一次 | 1505、1805 两处只调 `refresh()`（仅重跑 `prepare` 比对）；`readonly_preflight`（1968）与 `send_once`（2067）各调一次 `refresh_and_simulate()` | PASS |
| 签前模拟的位置 | `send_once` 中位于 `estimate_final_shape` → 资金/次数/nonce 闸**之后**、账本预留与签名**之前**；作者注释说明刻意放在预留前，使过期候选失败时不写入会停账本的 aborted 事件 | PASS（判断得当） |
| §8.4 耗时 | 新增 `candidate_to_signed_ns`（1639）。**一级另注**：`r7_batch.py` 本就输出 `timing_mono_ns`（`constructed`/`received`/`bound`/`journal_bound`/`derived`/`pre_sign_returned`），耗时分布无需新字段即可算；该要求本属多余，不影响判定 | PASS |

## 5. 测试（一级实跑，`PYTHONPATH=src`，不建 `conftest.py`/`pytest.ini`）

- 全量：**131 passed / 13 failed**。13 个失败**全部**源自已过期的 `BATCH_STOP_UTC`：错误码分布 `R7_BATCH_CUTOFF_REACHED` 17 次、`R2_AUTH_WINDOW_CLOSED` 3 次，**无一出自 (b) 的逻辑**。
- 新增两个测试文件单跑：**25 passed**（`test_sim_assert.py` 的反例集 + `test_t595_scope_removed.py` 的"`import tax_scope` 必须失败"）。
- 预期：`SPEC-T1M-PINS.md` 把 `BATCH_STOP_UTC` 对齐到 R9.1 之后，这 13 条应转为通过；一级将在 pin 改动后再次全量复跑并记录。

## 6. 作者提出的未决项与一级裁定

1. **时钟窗口**：作者按禁令没有动任何时间源，也没加 per-test 补丁——**正确**。该问题归 pin 改动解决。
2. **自定字段**：代币原件新增 `implementation_runtime_keccak256`；qualification 新增可选 `pool_universe` 引用（`closure()` 里是 `if ... is not None` 的可选分支）。一级**接受**：已生成的资格包无该键，不构成阻塞；若将来加入，`pool_universe` 指向的 universe 文件须一并进终审钉死清单。
3. **`derive_intent` 里那次模拟**：作者按 §4 字面保留。一级裁定：§8.3 的"只模拟一次"约束的是**签前路径**（1505/1805/1968/2067），派生期那一次属候选构造阶段，保留无害，**不要求改**。
4. `SOURCE-MANIFEST-b1.json` 的 sha256 全为 null（作者无权限跑脚本）。一级将在 pin 改动后用 `DELIVERY/scripts/make_source_manifest_b1.py` 一次补齐。

## 7. 判定

**ACCEPT（代码与闸逻辑）。** 前置链上的下一步：① `SPEC-T1M-PINS.md`（两个写死值对齐 R9.1）；② 一级复跑全量测试；③ 补齐 source manifest；④ 非作者独审（按用户 10/15 的 B 档，<50 行 diff 可免，但本次 diff 远大于 50 行，**仍需独审**）；⑤ 实盘 readonly 到签前 + 耗时分布；⑥ 一级终审记录（须晚于用户 07:21Z 贴出 R9.1 的时刻）。

本记录**不**构成资金放行，也不是 R9.1 第 5 条所述的"首轮批量逐 SHA 终审 ACCEPT"记录。

---

# 附录 1 —— 2026-10-18T08:50Z：pin 改动验收 ACCEPT，窗口闸已放行

## A1.1 两处改动（一级实测，非采信自报）

`candidate-b1/src/arb_runtime_adapter.py`：
- `BATCH_STOP_UTC` = `"2026-10-21T19:38:20Z"`（旧 `"2026-10-18T00:00:00Z"`），同行注释标注依据 R9.1（用户 07:21Z 贴出）。
- `R7_USER_AUTH_SHA256` = `"2fe2ce84fffaa4d605e2c6cbcd54980bd0dce88d36d093b76f34f8e280c0ccc7"`（旧 R7 值 `7d241507a03179e2c04b24e5…`），常量名保留，上一行加说明注释。
- 该 SHA 由一级对 `USER-AUTH-R9.1-DRAFT.txt` 独立实算两次（08:20Z、08:40Z）一致；执行器**无法自算**（Bash 全被其权限层拦），一级因此在重派规格中明确把校验责任收归一级，并要求执行器照抄。**第一轮（`claude-pins.log`）执行器拒绝写入未经自己校验的授权 SHA 而停手未改——处理正确，不计不达标**；它同时指出原规格第 1 项用 `git diff` 取证无效（`candidate-b1/` 未被 git 跟踪），该缺陷成立，重派规格已改为由一级实测取证。

## A1.2 一级实测结果

| 项 | 结果 |
|---|---|
| 9 个冻结 pin vs 冻结原件 | **9/9 逐字节一致** |
| 其余 12 个常量（`DAY_CAP_WEI`/`ENVELOPE_CAP_WEI`/`FLOOR_WEI`/`ARB_SINGLE_CAP_WEI`/`PROBE_SINGLE_CAP_WEI`/`ROLLBACK_CAP_WEI`/`MIN_PROFIT_RESERVE_WEI`/`MAX_SUBMIT_STARTED_PER_BATCH`/`AUTH_START_UTC`/`AUTH_END_UTC`/`CHAIN_ID`/`CONFIG_SCHEMA`） | 逐行与冻结原件相同，**一个未动** |
| `_qualify_sender_asset_registry` | 逐字一致 |
| 全量测试（`PYTHONPATH=src`，未建 `conftest.py`/`pytest.ini`） | **143 passed / 1 failed**（改动前为 131/13） |
| `_check_window(now)` | **PASS**（2026-10-18T08:32:42Z），`R7_BATCH_CUTOFF_REACHED` 已解除 |
| `candidate_digest()` | `e4a7f3f9d33dbc176d8ec4ba8cdce9993931c50b91c3b657b7b34b23b2f14657` |
| 只读方法白名单 | 含 `eth_simulateV1` |

## A1.3 唯一剩余失败：日期相关的测试夹具缺陷，与本轮改动无关

`test_t545_two_attempt_serial_sender.py::test_two_closed_serial_sends_share_native_sha_anchor_and_advance_extension_nonce`
`AssertionError: 21000 != 665544837000`

原因：该测试第 232 行用 `synthetic_now = int(time.time())`（真实时钟）推出 `first_utc` 的日期桶，却在第 357/376 行**写死** `rollback_by_day["2026-10-16"]`，并期望 `daily_spent_wei[今天]` 包含 10/16 冒烟那笔费用 `SYNTHETIC_DAY_FEE = 665_544_816_000`。只要"今天"不是 2026-10-16，两个日期桶就对不上。**该测试自 10/17 起必然失败，与 (b) 改动和 pin 改动均无关**（改动前它也在失败名单内，只是先被 `R7_BATCH_CUTOFF_REACHED` 挡住，表现为另一个错误码）。

一级裁定：**不改该测试**（改它属于把断言迁就现实，且非本轮范围），作为已知限制记入本记录，并在非作者独审与终审记录中如实列明。它测的是"两笔串行发送共享账本锚点与 nonce 前移"，其核心断言（nonce 320→321、`cumulative_spent_wei` 增量、原生账本不变）在失败点之前均已通过。

## A1.4 一级为 staging 收敛的两项发现（只读核验）

1. **账本的两条 UNKNOWN 不构成阻塞。** 生产账本 11 行含 `unknown` ×2（seq 4 RunBlocked、seq 7 SmokeBlocked），但每条后面都紧跟一条 `not_submitted` 化解事件；两条化解事件引用的 6 个证据文件在实盘机上**全部存在且 sha256 全部对上**（一级逐个核）。一级在本机跑 `verify_native_ledger` 得到的 `NOT_SUBMITTED_EVIDENCE_SOURCE_MISSING` 是"证据文件只在实盘机上"造成的假阳性，**不是账本问题**；该等式须在实盘机上复核一次（归 readonly 预检步骤）。
2. **`attempt_history` 可用空历史形状**（`{"schema":"t434-arb-attempt-history/v1","history_complete":true,"events":[]}`，已有同形夹具）。但 `attempts["counts"] != native_state.attempts` 这条等式仍须在实盘机上实测，未经实测前不得当作结论。
3. 授权文本文件名含 `DRAFT`（`USER-AUTH-R9.1-DRAFT.txt`）。上机时应以不带 `DRAFT` 的文件名落地；**内容不得改动一个字节**，否则与已钉的 `R7_USER_AUTH_SHA256` 不符。

## A1.5 判定

**pin 改动 ACCEPT。** 代码侧前置至此齐备（(b) + pin）。下一步：非作者独审 → 生产配置与证据包 → 实盘 readonly 到签前（含耗时分布、账本等式复核）→ 一级终审记录（须晚于 07:21Z）。

---

# 附录 2 —— 2026-10-18T09:05Z：非作者独审结论、一级复核与 S2/S3 修补验收

## A2.1 非作者独审

执行：本会话内 sonnet 子代理（只读，非作者），原件归档 `ops/c2/liq/reviews/T1M-SENDER-B-INDEPENDENT-REVIEW-20261018T0855Z/REVIEW.md`（92 行）。判定 **ACCEPT_WITH_FINDINGS，BLOCKER 0，SHOULD-FIX 4，NOTE 9**。它在 scratchpad 副本里做了 12 个接线变异实验与独立集成实验，WT 与冻结基线未被写入。

**一级对四条 SHOULD-FIX 逐条复核，四条全部成立**（下列证据均为一级自行实测，非采信）：

| 编号 | 独审发现 | 一级复核 | 处置 |
|---|---|---|---|
| S2 | 签前模拟变慢 → 失败点落在预留之后 → 写 `aborted` → 永久停轮 | **成立**。`send_once` 顺序为模拟(2068)→预留(2074)→`validate_producer_freshness`(try 内)；`arb_runtime_adapter.py:971` 对 `aborted` 直接 `state["stopped"] = True`；按 R9.1 停轮不自动复位 | **已修（F1）** |
| S3 | 每条候选模拟两次，与原文"签前只模拟一次"不符 | **成立**。`record_inputs.py:184` 确有第二次 `sim_assert.simulate`。一级裁定：CHANGE-SPEC-B §8 开头写明"与上文冲突以本节为准"，故 §8.3 已取代 §4#2；两次模拟亦使 S2 风险翻倍 | **已修（F2）**。本裁定**取代**本记录 §6 第 3 条（原判"保留无害、不要求改"） |
| S4 | 代币原件的代码身份字段口径是作者自定，与提取轨道不一致 | **成立且会致首次 readonly 失败**。`sim_assert.asset_identities()` 要求 `runtime_keccak256` 为标量摘要、`implementation_runtime_keccak256` 为标量（DIRECT 时两者须为 null）；已生成的 9 份原件里 `runtime_keccak256` 是 `{地址:哈希}` 字典且缺后者 → `ASSET_CODE_IDENTITY_INVALID` | **数据侧修正**，规格 `SPEC-T1M-ASSET-PROOF-FIX.md`，六个必检字段不动；代码不改 |
| S1 | 接线无回归保护：12 个变异全部存活（含删除终局模拟、删除 `assert_sender_plan`） | **成立**。`test_t595_scope.py` 删除后无替代，无测试检查 `eth_simulateV1` 的调用位置或次数 | 列为**放行后补项**：独审已用独立集成实验验证接线行为正确（模拟失败时不预占、不建 signer、不提交），且实盘 readonly 会端到端走一遍该路径；一级将在首单之后补一条位置断言测试。**写入终审记录作为已知缺口。** |

## A2.2 F1 / F2 修补（执行器 claude CLI Opus，用户本人派发，`claude_rc=0`）

规格 `SPEC-T1M-FIX-S2-S3.md`。一级实测结果：

- **F1**：`send_once` 现为 模拟(`refresh_and_simulate`) → **新增 `validate_producer_freshness(intent, test_fixture=allow_fixture)`** → 组装预留 → `ledger.append(reservation)`。`try` 块内原有的三处新鲜度检查（2080/2094/2104）**全部保留**，确认是"多加一道"而非挪动。
- **F2**：`record_inputs.py` 中派生期那行 `scope_context["simulation"] = sim_assert.simulate(...)` 已删除，上一行 `sim_assert.prepare(...)` 保留。一级事前已核删除安全：`_current()` 比对时显式剔除 `'simulation'` 键，`verify_simulation()` 只读 `recorded.get('context')`，`sim_context_sha256` 未被任何上游钉死。
- 保留项复核：9 个冻结 pin **9/9 逐字节一致**；`DAY_CAP_WEI`/`ENVELOPE_CAP_WEI`/`FLOOR_WEI`/`ARB_SINGLE_CAP_WEI`/`ROLLBACK_CAP_WEI`/`MIN_PROFIT_RESERVE_WEI`/`MAX_SUBMIT_STARTED_PER_BATCH`/`AUTH_START_UTC`/`AUTH_END_UTC` 逐行未变；`_qualify_sender_asset_registry` 逐字未变。
- 测试：**143 passed / 1 failed**，失败仍只有 A1.3 所述的日期相关夹具 `test_t545`（其断言在第 356 行，独审指出一级先前记作 357 行有误，已更正）。

## A2.3 代码定稿与 digest 变更

`candidate_digest()` = **`03e0fd71b307410a4509a2ba1db641b4d7453071ba745afda4532b407a7f7daa`**（2026-10-18T09:05Z 实算）。先前的 `e4a7f3f9…` 因 F1/F2 修补**作废**。

一级已核 `candidate_digest()` 的源文件清单**只含生产模块、不含任何测试文件**，故 S1 的补测试不会再改变该值 —— **代码至此对 digest 而言已定稿**。

因此：① 先前以 `e4a7f3f9…` 为前提生成的 staging 产出整包作废（已改名 `t1m-live-staging-20261018.STALE-digest-e4a7f3f9` 留证，agy 运行已 TERM）；② 生产配置与 9 份证据必须钉 `03e0fd71…`，且必须消费**修正版**资格包；③ 生成顺序固定为 **代币原件修正 → 生产配置与证据包 → 实盘 readonly**。

## A2.4 判定

**(b) + pins + F1/F2 合并后 ACCEPT。** 非作者独审 ACCEPT_WITH_FINDINGS 已取得。剩余前置：修正版资格包 → 生产配置与 9 份证据 → 上机 → 实盘 readonly 到签前（含耗时分布、账本等式复核）→ 一级终审记录（须晚于用户 2026-10-18T07:21Z 贴出 R9.1 的时刻）。
