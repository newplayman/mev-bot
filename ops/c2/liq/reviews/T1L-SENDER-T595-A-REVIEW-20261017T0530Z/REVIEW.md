# T1L 一级资金 A 审：T595 最终 sender —— 裁决 REJECT（NOT_READY，不得放行首轮）

- 审查人：一级 T1L（Opus 5），非本代码作者、非其二级派发者
- 时间：2026-10-17T05:30Z（`date -u`）
- 对象：T595 权威冻结源
  - 冻结记录 `ops/c2/liq/t599-t595-final-source-and-t598-dispatch-intake-20261016T203719Z/AUTHORITATIVE-FREEZE.json`
  - candidate `.../wt-liq-t447-minimal-sender-r3-rebase-bridge-20261016T101012Z/evidence-t595-20261016T195445Z/candidate-final-r3`
  - SOURCE-MANIFEST SHA256 `c7f2056751d75aa8f0e10d095217b25d0849da9c4af50f3795491992a9951766`
- 本审只读，未签名、未发送、未改源、未动生产账本。

---

## 0. 裁决

**REJECT。T595 不得用于用户已贴授权原文所规定的首轮批量。**

理由不是签名/提交路径有缺陷 —— 那部分是已冻结且已被 10/16 的早退 smoke 实盘验证过的。
**问题在新增的生产税闸（`src/tax_scope.py`）：它要求的逐候选生产证据包，既不存在，也无法由现有任何组件在它自己规定的时间窗内诚实地生成；而且即使生成出来也不构成证据。**

因此我**不会**出具"首轮批量逐 SHA 终审 ACCEPT"记录。用户授权原文第 5 条的绑定源不成立，t2（或用户本人）自核时必然得到 0 发送。

---

## 1. 审查范围与边界（如实声明）

已逐行读：`src/tax_scope.py`（362 行，全文）。
已核：`AUTHORITATIVE-FREEZE.json` 的 9 个冻结 pin、`SOURCE-DELTA-T595.json` 的 7 个变更项、`FROZEN-AND-SCOPE-BOUNDARIES.json`、`LIMITATIONS-T595.md`、`TAX-SCOPE-CONSUMER-SCHEMA.json`、`tax_scope` 在非测试路径的接线点。
已在实盘机与家庭归档节点实测 `eth_simulateV1` 可用性。
已在实盘配置实测 `universe.json` 与 `observation_allowlist.json` 的资格字段。

**未做**：`arb_runtime_adapter.py`（2205 行）、`r7_batch.py`（505 行）、`arb_candidate.py`（1094 行）的逐行复核。
原因：审查在第 2 节的阻断性发现处停止。资金闸使放行不可能时，继续审其余钱路径没有意义，且会误导人以为"只差几处修补"。**这不是"部分 ACCEPT"，整体裁决就是 REJECT。**

---

## 2. 阻断性发现

### R1 —— 没有任何池/代币具备生产资格（实测）

实盘机 `g31e-20261016T200108Z/config/`：

- `universe.json`：`supported_pools` 299 个，`production_eligible` 统计 = `{False: 299}`。**没有一个 true。**
- `observation_allowlist.json`（schema `rh-observation-allowlist.v1`，task T423，anchor_block 89948057）：138 个代币，121 `ZERO_TAX_OBSERVED` / 16 `TAX_OBSERVED` / 1 UNKNOWN；137 个 `proofscope` = `TRANSFER_SCREEN`；**文件自带字段 `production_eligible_all_false: true`**，逐项 `production_eligible` 全 false。

影子启动脚本的生产闸：`G2_REQUIRE_ELIGIBLE=1` 时"the process refuses to start if none is"。
即：**开生产闸 → 零池加载、进程拒启；关生产闸 → 交易在未证明税资格的代币上进行，直接违反授权原文"仅经审可执行普通池与已证明满足生产税闸的代币"。两条路都走不通。**

作者自己在 `LIMITATIONS-T595.md` 第一行写的就是 `NOT_READY`，并明确"生产tax_gate仍BLOCKED"、"现有所核目录没有找到这些整套生产资格"。

### R2 —— 税闸被钉在 ≤60 秒窗口内，现有组件无法在窗内产出证据包

`tax_scope.py:148-152`（`load_point`）：

```
expected['source_head_ts_s'] < facts['expires_at_epoch'] <= expected['deadline']
int(time.time()) >= facts['expires_at_epoch']  → ANCHOR_OR_EXPIRY_INVALID
```

而 `context()` 里 `source_head_ts_s = plan.deadline - 60`。所以 `expires_at_epoch` 必须落在 **(候选头时间, 候选头时间+60s]**，且消费时刻必须还没到期。

这个窗口内必须现场产出的东西包括：
- 锚定在候选那一个块/块哈希的 `eth_simulateV1` 原始请求/响应对，无 state/block override；
- 逐腿金额链 + 每腿 2 条转账的**实际 before/after 余额差**；
- 闪电贷借还与出借方余额不变的归因；
- 路由上**每个 pool / token_in / token_out 及其代理实现的精确闭包**，每个都要带编译产物、源码闭包、`eth_getStorageAt` + `eth_getBlockByNumber` 归档对，以及一份 `t595-static-contract-resolution/v1` 的 **ACCEPT 复审（author_id ≠ reviewer_id）**；
- 一份 `t595-tax-scope-review/v1` 的逐候选 **ACCEPT 复审（author_id ≠ reviewer_id）**。

**程序里不存在任何能做这件事的生产组件**（`tax_scope.py` 的 docstring 自己就写了 "never collect or mint tax facts"，它只是消费方）。离线补做历史候选也不行 —— 历史候选的 `expires_at_epoch` 早已过期，`int(time.time())>=expires` 必然 fail。

### R3 —— 闸门的"原始 RPC 绑定"无法用真实节点输出满足；能满足它的只有编造的响应文档

`verify_execution`（`tax_scope.py:180-186`）要求 11 个字段逐一满足
`pointer(response, bindings[field]) == facts[field]`，其中 response 是"归档的 `eth_simulateV1` 响应"。

但：
- `facts['execution_state_block']` 必须等于 `expected['block_number']`，是 **int**。真实 `eth_simulateV1` 响应里块号是十六进制字符串 `"0x..."`，**不存在**任何位置是这个 int（唯一能放 int 的地方是 `id` —— 也就是说只有把请求 id 刻意设成块号才能通过）。
- `facts['transfers']` 是"每腿 2 条、带 sender/recipient before/after 余额"的结构化列表。**真实 `eth_simulateV1` 响应根本不返回账户余额**，任何 JSON 指针都指不到这样的结构。
- `exchange()`（`tax_scope.py:52-61`）对"归档响应"只校验 `jsonrpc=="2.0"`、id 对应、无 error、有 result。**它不校验这份文档真的来自节点**：没有节点身份、没有签名、没有复取。

两条合起来的结论：**这个闸只能用一份按 facts 反向拼出来的 JSON-RPC 形状文档来通过。** 而"非作者独审"在代码里只是 `author_id != reviewer_id` 的字符串比较，两个进程 id 即可满足。

所以即使有人把包凑齐了，它证明的也**不是**"这条路线的代币零税、余额归因真实"，而只是"有人造了一份自洽的文档"。
**拿这种闸去放真金白银，比没有闸更危险 —— 它会让人以为已经验证过。**

### R4 —— 已实测 `eth_simulateV1` 本身可用（这条不是阻断，是记录）

- 自有节点 `172.31.20.134:8547`：可用，返回 `status:"0x1"`、`gasUsed`、`logs`。
- 家庭归档节点 `192.168.3.111:8547`：可用。

所以 R2/R3 的问题**不是节点能力不足**，而是闸的证据格式设计要求的东西超出了 `eth_simulateV1` 能返回的范围。方向上可修，但那是重新设计，不是补材料。

---

## 3. 冻结 pin 核对（这部分 PASS）

`AUTHORITATIVE-FREEZE.json` 的 9 个 pin 与 `FROZEN-AND-SCOPE-BOUNDARIES.json` 逐项一致：

| 文件 | SHA256 |
|---|---|
| src/base/early_smoke.py | 9769d9e2… |
| src/base/native_wei.py | 62241a8a… |
| src/base/r2_sender.py | 98ab1262… |
| src/create_entrypoint.py | ca5f26c7… |
| src/frozen_bridge.py | d8566d32… |
| src/head_gate.py | 5d04312f… |
| src/native_ledger_rebuild.py | 8a1a4523… |
| src/runtime.bin | adc63869… |
| src/sender_primitive.py | dda3ceb2… |

`src/runtime.bin` = `adc63869382c378d3d5447e3dd17919e9b4d4e6406a8a23baad47d6ceb96e8d4`，**与用户授权原文中的 runtime SHA256 逐字一致**。
`native_wei.py` = `62241a8a…`，与 10/16 记忆中钉死的值一致。
T595 相对 T579 只改了 7 个文件（`arb_runtime_adapter.py`、`record_inputs.py`、`tests/offline_cli_entry.py`、`tests/test_t579_complete_cli.py`）并新增 3 个（`tax_scope.py`、`tests/synthetic_scope_support.py`、`tests/test_t595_scope.py`）；`arb_candidate.py`、`r7_batch.py` 未动。**冻结边界本身没有被破坏。**

---

## 4. 顺带确认的好消息（不改变裁决）

### 4.1 ① 实时候选通道：达标
影子 run `20261016T210926Z` 的 31 条 would-send 全部带完整 `calldata_hex`，抽 5 条按 hex 解码重算 sha256 与记录内 `calldata_sha256` 全 MATCH。

### 4.2 ③ POSTHOC 14/20：其实已达成
`LIMITATIONS-T595.md` 原话："C3已由T1K DATA_ONLY ACCEPT；…14/20原final在原N eth_call返回0x是已完成的历史可执行性数据项，不再说C3完全未做"。
所以之前记成"fixed20 失败"是误判 —— **14/20 的计数判据已过**，卡住的是它不能当税资格或资金放行依据。我在 `HANDOFF_20261017_T1L_CN.md` §2 里对 ③ 的描述据此更正。

### 4.3 首轮真正需要证明的代币只有 3 个
把 31 条 would-send 的 calldata 与 `universe.json` 对撞（本审自做，脚本与数据在 `ops/c2/liq/t1l-posthoc-pop-20261017T0455Z/`，样本池文件 SHA256 `836391bcec92ec3bf061e6324093f118b6947f396ee05736ebd6ef94bbf92cbe`）：

- 31/31 条路线全部解出：2 腿 8 条、3 腿 14 条、4 腿 9 条；全是 V3。
- 共涉及 **45 个池、17 个代币**。
- `0x0bd7d308f8e1639fab988df18a8011f41eacad73`（RH WETH）出现在 **31/31** 条；`0x5fc5360d0400a0fd4f2af552add042d716f1d168` 在 22 条；`0x2e8c31162b855a2ffa90f6f8634643ad6f111e18` 在 13 条。
- **这 17 个代币在税表里全部是 `ZERO_TAX_OBSERVED`、`exact_tax_bps=0`** —— 差的只是证明等级（TRANSFER_SCREEN 不是生产证明）。
- 覆盖度：证明**前 3 个**代币 → **12/31** 条路线可用；前 4 个 → 14/31；前 5 个 → 16/31。

也就是说，"把首轮做成"所需要的税证明范围其实非常小。
作者在 `LIMITATIONS-T595.md` 里已经定位到其中两个的原始代码证据：WETH `0x0bd7d308…` 代理 runtime 2202B / 实现 `0xc6b81b42…`；`5fc…` 代理 runtime 170B / 实现 `0x68184c44…`。

---

## 5. 一级建议（需要用户本人裁决，我不自行放宽资金闸）

现有税闸要么不可满足（R2），要么满足了也不是证据（R3）。想落第一单，必须换一个**更小但诚实**的判据。建议如下，**但这是改资金闸，按用户常设规则只能由用户本人决定并在 t2-liq 贴出**：

把"生产税闸"从"逐候选 FULL_SWAP_BALANCE_ATTRIBUTION 证据包"改成下面两段，两段都用真实节点输出、都可复核：

- **(a) 代币零税的静态证明（一次性，按代币）**：对首轮白名单内的代币（建议就 `0x0bd7d308` / `0x5fc5360d` / `0x2e8c3116` 三个，覆盖 12/31 条路线），在候选块 `eth_getCode` 取 runtime，解析 `transfer` / `transferFrom` 实现（含 EIP1967 代理解析到实现合约），证明不存在转账扣费/黑白名单/重基分支；产出逐地址证明件 + 一级裁决。代币代码在候选期间不变，用 `eth_getCode` 的 codehash 比对即可确认（`tax_scope.prepare` 现在就在做这件事，这部分留着）。
- **(b) 逐候选的真实模拟断言（在线，按笔）**：签前对该候选做一次 `eth_simulateV1`（锚定观测块、无 override、from=owner、to=本合约、value=0、data=收紧后 calldata），**只采信响应里真实存在的字段**：`status == 0x1`、`returnData` 解出的净利 ≥ 链上 minProfit、`logs` 里 `ArbExecutedN` 的金额自洽。不要求 before/after 余额列表，因为节点不返回它。

这样 (a) 证明"代币不会吃掉我们的利润"，(b) 证明"这条路线在那个块的真实状态下确实能执行且有正净利"，两者都是可独立复算的真实数据。

**工作量**：(a) 三个代币的字节码静态分析 —— 纯只读，正好派 agy（gemini，额度无限），我出裁决。(b) 需要在 sender 里替换 `tax_scope.verify_transaction` 的调用点，是一处有界改动，但属于签名/发送类代码，不能派 Claude 子代理。

---

## 6. 本审结论清单

| 项 | 结论 |
|---|---|
| 冻结 pin 未被破坏 | PASS |
| ① 实时 calldata 通道 | PASS |
| ③ POSTHOC 14/20 计数 | PASS（此前误判为失败） |
| ② sender 生产税闸 | **FAIL（R1/R2/R3）** |
| ④ 首轮终审 ACCEPT 记录 | **不出具** |
| 是否可发首笔真实套利 | **否** |
| 下一步归谁 | 用户本人裁决第 5 节的闸门替换 |

本记录不构成任何放行；`USER-AUTH-FINAL.txt`（SHA `7d241507a03179e2…`）的第 5 条绑定源仍然空缺。
