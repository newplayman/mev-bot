# (b) 逐候选 `eth_simulateV1` 真实断言 —— sender 改动点规格

> 一级 T1L，2026-10-17T05:50Z。配合同目录 `REVIEW.md`（A 审 REJECT 裁决）阅读。
> 本文只规定"改哪里、改成什么、什么绝对不动"。它不是授权文字，也不放行任何发送。
> 基线 = T595 权威冻结源 `.../evidence-t595-20261016T195445Z/candidate-final-r3`，SOURCE-MANIFEST SHA256 `c7f2056751d75aa8f0e10d095217b25d0849da9c4af50f3795491992a9951766`。

---

## 0. 一个重要发现：(a) 不需要改代码

审 `record_inputs.py:129-154` 时发现，**程序里早就有一个按代币的零税闸，而且已经在生产路径上**：

```
_qualify_sender_asset_registry(inputs, plan, config)
```

它要求 `inputs['qualification']['tokens']` 里每个代币行 `state == "PROVEN_ZERO_TAX"`，且其引用的每份原件满足：

| 字段 | 必须等于 |
|---|---|
| `schema` | `rh-asset-tax-proof/v1` |
| `chain_id` | 4663 |
| `token` | 该代币地址（小写） |
| `state` | `PROVEN_ZERO_TAX` |
| `origin` | `primary`（非 fixture 模式） |
| `evidence_kind` | `asset_tax_gate` |

并且：路线上每条腿的 `token_in` / `token_out` 都必须在 admitted 集合里（否则 `ROUTE_TAX_PROOF_MISSING`）；`qualification['approved_v3_pools']` 必须与 `config.approved_v3_pools` **完全相等**，且每条腿的池都在其中（否则 `ROUTE_POOL_QUALIFICATION_MISMATCH`）。

**所以 (a) 是"补原件"，不是"改代码"。** 这个闸的消费端已经写好且是 fail-closed 的。缺的只是三份 `rh-asset-tax-proof/v1` 原件 + 一份收窄到首轮路线的 `approved_v3_pools`。

改动范围因此只剩 (b)。

---

## 1. 要删掉的东西（且仅此）

全部集中在 `src/tax_scope.py` 里那条 `FULL_SWAP_BALANCE_ATTRIBUTION` 文档链：

| 删 | 位置 | 为什么 |
|---|---|---|
| `load_point` | tax_scope.py:110-155 | `expires_at_epoch ∈ (head_ts, head_ts+60]` 把整包钉死在 60 秒窗口，无组件可产；历史候选必然过期 |
| `verify_execution` | :170-230 | 要求 facts 的**类型化**值（int 块号、逐转账 before/after 余额）能被 JSON 指针在 RPC 响应里指到 —— 真实 `eth_simulateV1` 响应不含这些，只有编造的文档能过 |
| `contract_nodes` 的复审/编译链部分 | :253-330 | 两份 author≠reviewer 的 ACCEPT 复审 + 编译产物 + 源码闭包，必须每候选每块现做，不可行 |
| `exchange()` | :52-61 | 只校验 JSON-RPC 形状，不绑定节点身份、不复取 —— "归档 RPC"可以是任何自洽文档 |
| `verify_transaction` | :332-347 | 把签名字段与**文档里的** `transaction_scope` 比对，等于拿待证之物证明自己 |
| `closure` | :350-362 | 随上述文档链一起退场，由 §3 的新 `closure` 取代 |
| `KIND` / `EIP1967_IMPLEMENTATION` / `subject` / `pointer` / `blob` / `document` | 散落 | 仅服务于上述文档链 |

## 2. 必须原样保留的东西（不在改动范围内，任何改动视为越界）

- **9 个冻结 pin 全部不动**：`early_smoke.py` `9769d9e2…`、`native_wei.py` `62241a8a…`、`r2_sender.py` `98ab1262…`、`create_entrypoint.py` `ca5f26c7…`、`frozen_bridge.py` `d8566d32…`、`head_gate.py` `5d04312f…`、`native_ledger_rebuild.py` `8a1a4523…`、`runtime.bin` `adc63869…`、`sender_primitive.py` `dda3ceb2…`。
- `tax_scope.py` 里**三个要留下并原样搬到新模块的函数**：
  - `context()` —— 由收紧后 calldata 重算 expected context（纯本地重算）
  - `assert_sender_plan()` —— 原始/收紧 calldata 逐字 BOUND、`max_block_number` 只准收紧为 `N_obs+1`、其余逐腿逐字段相同、逐 SHA 比对
  - `from_intent()` —— 经 `bind_sender_record_tightened` 得到 proof 后生成 context
  这三者只做重算与比对，不依赖任何外部"证据文档"，是整条链里唯一真正有效的部分。
- `_qualify_sender_asset_registry`（§0）**逻辑不动**。
- 其余资金闸全部不动：`require_native_nonce_match`、`budget_ceiling`、`_final_sign_gate`、300 ms 签前时效、`validate_producer_freshness`、`WalletLock`、`R2FileSigner`、`verify_native_ledger`、扩展账本状态机、四条熔断、回执 ≥15 canonical 确认与逐字段身份核、`rh_official` 单路由单次提交、signer 必须在所有闸之后构造。

## 3. 新模块 `src/sim_assert.py`

命名固定为 `sim_assert.py`，与 `tax_scope.py` 同目录，并加入 `arb_runtime_adapter.py:188` 的源码闭包清单。

### 3.1 `prepare(inputs, expected, config, rpc) -> dict`

1. 路线闭包 = `{leg.pool, leg.token_in, leg.token_out for leg in expected['legs']}`，再并上各代币 `rh-asset-tax-proof/v1` 原件里声明的 EIP1967 实现地址。
2. 对闭包里每个地址：`eth_getCode(address, hex(expected['block_number']))`，算 `keccak256`，与原件里登记的 `runtime_keccak256` 比对（代币取自资产原件，池取自 `universe.json` 的 `code_hash`）。任一不符 → `SIM_CURRENT_CODEHASH_MISMATCH`。
3. 返回 `{'context': expected, 'contracts': {addr: {'runtime_keccak256':…, 'implementation': … or None}}}`。

**这一步是从 `tax_scope.prepare` 原样继承的有效部分**（它本来就在做真实 `eth_getCode` 比对），只是去掉了对那条文档链的依赖。

### 3.2 `simulate(rpc, config, expected) -> dict`

**恰好一次** JSON-RPC 调用：

```
method: eth_simulateV1
params: [
  {"blockStateCalls": [
      {"calls": [{"from": <config.owner>, "to": <config.contract>,
                  "value": "0x0", "data": <expected['tightened_final_calldata']>}]}
   ],
   "traceTransfers": true,
   "validation": false},
  hex(expected['block_number'])
]
```

构造时硬性约束（由本模块自己保证，不是校验别人给的请求）：`blockStateCalls` 长度 1；`calls` 长度 1；**不得出现** `stateOverrides` 或 `blockOverrides`（顶层与块层都不得出现）；锚点是 `hex(expected['block_number'])`，**不得用 `"latest"`、`"pending"` 或 N+1**。

只采信响应里真实存在的字段：

| 断言 | 不满足时的 GateFailure |
|---|---|
| `result` 是长度 1 的数组 | `SIM_RESULT_SHAPE_INVALID` |
| `result[0].parentHash == expected['block_hash']` 且 `int(result[0].number,16) == expected['block_number'] + 1`（实测：`eth_simulateV1` 在锚点之上模拟新块，`number` 为锚点+1、`parentHash` 为锚点哈希；2026-10-18 修正） | `SIM_ANCHOR_MISMATCH` |
| `result[0].calls` 长度 1 | `SIM_CALL_SHAPE_INVALID` |
| `calls[0].status == "0x1"` | `SIM_EXECUTION_REVERTED`（附 `returnData` 前 4 字节以便判错） |
| `calls[0].returnData` 按已审 ABI 解出的净利 `>= int(expected['min_profit_wei'])` | `SIM_NET_PROFIT_BELOW_MIN` |
| `calls[0].logs` 中由 `config.contract` 发出、topic0 == `keccak("ArbExecutedN(uint256,uint256,uint256)")` 的日志**恰好一条** | `SIM_ARB_EVENT_NOT_UNIQUE` |
| 该事件解出的 `amount_out >= amount_in + min_profit`，且 `amount_in == int(expected['amount_in_wei'])` | `SIM_EVENT_AMOUNTS_INCONSISTENT` |

返回 `{'status': 1, 'net_profit_wei': str(...), 'event': {...}, 'anchor_block': expected['block_number'], 'anchor_hash': result[0]['parentHash'], 'response_sha256': sha256(canonical_json(response))}`。

**明确不做的事**：不要求逐转账 before/after 余额（节点不返回）；不要求闪电贷出借方余额不变（同理）；不接收任何"归档的 RPC 原件"，这一步的输入只能是本进程刚发出的请求与刚收到的响应。

### 3.3 `refresh(rpc, config, intent)`

在原先调用 `tax_scope.refresh` 的三个位置调用。重跑 §3.1 + §3.2，要求 `prepare` 结果与 `intent.sim_context` **逐字段相同**（否则 `SIM_CURRENT_SCOPE_CHANGED`），并要求本次 `simulate` 仍然通过（净利可以不同于首次，但必须仍 `>= min_profit`；status 必须仍为 1）。

新鲜度**不再靠文档里的过期时间戳**，而是靠：这次模拟就是在签前这一刻、对当前观测头所在块发出的，外加既有的 300 ms 签前时效闸与 head/nonce/费用闸。

### 3.4 `verify_simulation(config, intent, *, nonce, gas_limit, fee)`

本地重算签名字段并与适配器即将签的那份比对：

```
{'from': config.owner, 'to': config.contract, 'value': '0x0', 'data': intent.calldata,
 'nonce': hex(nonce), 'chainId': hex(config.chain_id), 'type': '0x2',
 'gas': hex(gas_limit), 'maxFeePerGas': hex(fee), 'maxPriorityFeePerGas': '0x0'}
```

**比对对象必须是本地构造值，不得从任何文档读取。** 不符 → `SIM_FINAL_TRANSACTION_SHAPE_MISMATCH`。
（这是对原 `verify_transaction` 的修正：原版拿文档里的 `transaction_scope` 当真值。）

### 3.5 `closure(inputs) -> dict[str, str]`

返回 `inputs['qualification']['tokens']` 每行引用的 `rh-asset-tax-proof/v1` 原件及其递归 `{path, sha256}` 引用的 SHA 闭包。用于 `arb_runtime_adapter.py:1835-1836` 的终审输入闭包钉死。

---

## 4. 逐处改动点（行号以 T595 冻结源为准）

| # | 文件:行 | 现状 | 改成 |
|---|---|---|---|
| 1 | `record_inputs.py:156-163` `qualify_route` | `tax_scope.assert_sender_plan(...)` + `tax_scope.validate(...)` | 保留 `assert_sender_plan`（移到 `sim_assert`）；**删除** `validate` 调用 |
| 2 | `record_inputs.py:181-182` `derive_intent` | `scope_context = tax_scope.prepare(inputs, expected_context, config, rpc)` | `scope_context = sim_assert.prepare(...)`，紧随其后加一次 `sim_assert.simulate(rpc, config, expected_context)`，其返回并入 `scope_context['simulation']` |
| 3 | `record_inputs.py:158` | `import tax_scope` | `import sim_assert` |
| 4 | `arb_runtime_adapter.py:1393-1395` | `tax_scope.from_intent(intent, config)` | 同名函数改从 `sim_assert` 导入，逻辑不变 |
| 5 | `arb_runtime_adapter.py:1505-1506` | `tax_scope.refresh(rpc, config, intent)` | `sim_assert.refresh(rpc, config, intent)` |
| 6 | `arb_runtime_adapter.py:1797-1800` | `tax_scope.refresh` + `tax_scope.verify_transaction` | `sim_assert.refresh` + `sim_assert.verify_simulation` |
| 7 | `arb_runtime_adapter.py:1835-1836` | `required.update(tax_scope.closure(inputs))` | `required.update(sim_assert.closure(inputs))` |
| 8 | `arb_runtime_adapter.py:1847-1853` `verify_estimated_signing_shape` | `tax_scope.verify_transaction(...)` | `sim_assert.verify_simulation(...)` |
| 9 | `arb_runtime_adapter.py:1965` | `"tax_scope_context_sha256"` | `"sim_context_sha256"`（证据字段改名，值仍为 `sha256(canonical_json(intent.sim_context))`） |
| 10 | `arb_runtime_adapter.py:1286` | `tax_scope_context: dict \| None = None` | `sim_context: dict \| None = None`（`RuntimeIntent` 字段改名，全部引用点同步） |
| 11 | `arb_runtime_adapter.py:188` | 源码闭包清单含 `tax_scope.py` | 改为 `sim_assert.py` |
| 12 | `src/tax_scope.py` | 整文件 | 删除（其 `context`/`assert_sender_plan`/`from_intent` 原样搬入 `sim_assert.py`） |

RPC 方法白名单需新增 `eth_simulateV1`（只读）。实测自有节点 `172.31.20.134:8547` 与家庭归档节点 `192.168.3.111:8547` 均支持。

---

## 5. 新增 RPC 带来的读次数

每笔候选新增：`prepare` 的 `eth_getCode` × 闭包地址数（2–4 腿 → 典型 5–11 个地址），`simulate` 的 `eth_simulateV1` × 1，`refresh` 的三个调用点各重复一遍。全部打自有节点，全部只读。按首轮 20 笔上限估算总增量读请求 < 1000 次，对自有节点无压力。

---

## 6. 验收判据（作者交付后必须满足，缺一不可）

1. 12 处改动逐处 diff，**不得出现**第 2 节任何保留项的改动；9 个冻结 pin 的 SHA 交付前后逐项不变。
2. 离线单测覆盖：`SIM_EXECUTION_REVERTED`（status 0x0）、`SIM_NET_PROFIT_BELOW_MIN`、`SIM_ARB_EVENT_NOT_UNIQUE`（0 条与 2 条两个反例）、`SIM_EVENT_AMOUNTS_INCONSISTENT`、`SIM_ANCHOR_MISMATCH`（返回别的块）、`SIM_CURRENT_CODEHASH_MISMATCH`、`SIM_CURRENT_SCOPE_CHANGED`、`SIM_FINAL_TRANSACTION_SHAPE_MISMATCH`、`ROUTE_TAX_PROOF_MISSING`（缺一个代币原件）、`ROUTE_POOL_QUALIFICATION_MISMATCH`。每条都要有实际 stdout。
3. 反例必须证明**请求构造侧**也 fail-closed：若 `simulate` 构造出的请求带了 `stateOverrides`/`blockOverrides`，或锚点用了 `"latest"`，必须在发出前自拒。
4. 实盘机按正式 CLI 跑一次完整 readonly 到签名前：rc=0、status `READY_FOR_REVIEW`、`key_read`/`sign`/`send`/`signer_factory_called` 全 false、key 仅 stat。
5. 非作者独审 ACCEPT，原件提交 ART。
6. 一级（我）再做一次 A 审，范围是 12 处改动 + `sim_assert.py` 全文 + 第 2 节保留项未被破坏的证明。

---

## 7. 这套改动不能声称的东西（避免重犯 R3 的错）

- `eth_simulateV1` 在块 N 末态成功，**不等于**我们的交易在块 N+1 会成功 —— 状态会被别人改。它只排除"报价本身是假的"，不排除竞争失败。这是本轮的已知风险，由 `min_profit` 地板与 status0 熔断承担。
- 不含 `traceTransfers` 的逐转账余额归因，**所以它不证明代币零税**。零税由 (a) 的按代币静态证明承担，两者分工明确，不可互相顶替。
- 它不替代回执核验：落地后仍必须按既有流程核 ≥15 canonical 确认、`ArbExecutedN` 逐字段身份、fee ≤ 预留、余额差严格等于实费。


---

## 8. 修订（2026-10-18T06:40Z，采纳 Fable 挑刺 `FABLE-CHALLENGE-FIRST-ROUND-20261018/CHALLENGE.md` B2/S2/S3/N3；与上文冲突处以本节为准）

**8.1 净利来源改为事件（B2）。** `executeArbN` 没有返回值，成功时 `returnData` 为 `0x`。§3.2 中"`returnData` 解出的净利 ≥ minProfit"一条作废，改为：
- `calls[0].returnData` 必须为 `"0x"`（非空即 `SIM_UNEXPECTED_RETURN_DATA`）；
- 在 `calls[0].logs` 中取 `address == config.contract` 且 `topics[0] == keccak("ArbExecutedN(uint256,uint256,uint256)")` 的日志，**恰好一条**（否则 `SIM_ARB_EVENT_NOT_UNIQUE`）；事件三个参数均非 indexed，全部在 `data`（正则 `0x[0-9a-fA-F]{192}`，与回执核 `arb_runtime_adapter.py` ~1738–1743 同口径）；
- `words[0] == len(expected['legs'])`、`words[1] == int(expected['amount_in_wei'])`、`words[2] >= int(expected['min_profit_wei'])`，任一不符 `SIM_EVENT_AMOUNTS_INCONSISTENT`；`words[2]` 即净利，写入返回值 `net_profit_wei`。
- §6 第 2 条反例清单中 `SIM_NET_PROFIT_BELOW_MIN` 改为"事件第 3 字 < minProfit"的用例，并新增 `SIM_UNEXPECTED_RETURN_DATA` 反例。

**8.2 `prepare` 补实现槽核对（S2）。** 对每个 `proxy_kind == EIP1967` 的代币，除 `eth_getCode` 外再 `eth_getStorageAt(proxy, 0x360894a13ba1a3210667c828492db98dca3e2076cc3735a920a3ca505d382bbc, hex(block_number))`，低 20 字节必须等于资产原件登记的 `implementation`，否则 `SIM_PROXY_IMPLEMENTATION_CHANGED`。EIP-1167 目标在字节码内，`getCode` 比对已覆盖。RPC 只读白名单因此还需含 `eth_getStorageAt`（T595 已含）。

**8.3 refresh 合并（S3）。** §3.3 三个调用点的重复 `simulate` 合并为**签前最后一次**（`estimate_final_shape` 之后、签名之前）；前两个调用点只做 `prepare` 比对（代码哈希/实现槽不变）。目的：把"候选→签名完成"链路压到一个块时间以内。

**8.4 耗时必须量出来（S3）。** 实盘 readonly 全路径（§6 第 4 条）必须记录并报出每笔"候选块观测 → 签名完成"的耗时（ns），与 RH 出块间隔（~114 ms）对比，给出中位/p90。若中位 > 80 ms，`max_block_number` 是否允许收紧为 `N_obs+2` 由用户决定，本规格不自行放宽。

**8.5 引擎侧 minProfit 口径（B1，非本规格范围，记录依赖）。** 本规格不改 sender 的签前地板 `required_min_profit`（1.3×gas × min(prepared_max_fee, 3×baseFee) + 2e13）。候选能否过地板取决于影子引擎写进 calldata 的 `minProfit`；24h 数据 39/39 为 `fee + 10% gross`，0/39 过地板。修法在影子包（`--safety-margin-bps` / `--min-profit-wei` 或源码），见裁决与新授权原文；sender 侧**不得**为此放宽。
