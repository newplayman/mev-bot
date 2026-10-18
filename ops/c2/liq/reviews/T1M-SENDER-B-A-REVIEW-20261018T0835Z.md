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
