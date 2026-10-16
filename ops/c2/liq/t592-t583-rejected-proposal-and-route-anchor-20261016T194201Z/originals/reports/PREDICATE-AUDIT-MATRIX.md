# T583 税闸实际谓词与调用链审计对照表 (PREDICATE-AUDIT-MATRIX)

## 1. 审计基准与冻结来源指纹

- **本次审查工作区 (ROOT)**: `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t583-tax-predicate-phase0-20261016T191551Z/evidence-t583-20261016T191551Z`
- **T566 候选根源**: `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t447-minimal-sender-r3-rebase-bridge-20261016T101012Z/evidence-t566-20261016T183151Z/`
- **T566 冻结清单 SHA256**: `c8ba30c1ddbb0da222fe799215267aae5a46ec2075a4a6d88306c20246711a6c` (`SOURCE-MANIFEST-T566-final.json`)
- **T545 基线根源**: `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t447-minimal-sender-r3-rebase-bridge-20261016T101012Z/evidence-t545-20261016T170942Z/candidate-r4-two-attempt-native-anchor-t545-20261016T170942Z/src/`
- **R7 用户授权原件**: `ops/c2/liq/t560-batch-auth-r7-paste-final-20261016T181008Z/USER-AUTH-FINAL.txt`，SHA256 `7d241507a03179e2c04b24e50d4cd44c11e5725b3f1fed1f7c5ba8ce03994b8e`
- **T1K-T558-A 阻断记录**: `evidence-t566-20261016T183151Z/references/t558/T1K-T558-A-BLOCKERS.md`，SHA256 `5c067ac8ae73da537430ec7132a5e3e1312f90d2026d68021cf68dc5891b4086`

---

## 2. 核心文件与代码行逐项梳理

### 2.1 `arb_candidate.py` (T566: lines 320-340 vs T545: lines 317-337)
- **T566 源码 SHA256**: `8d58ec817502833bcdf1a6121792c0f090824f97d45215c6d08d1b7fe62d6625`
- **T545 基线 SHA256**: `131575e8283003be42609d98b6840ec110c2de8ede3883478c1cd75918f2d130`
- **调用入口**: 在 `verify_arb_candidate(intent, ...)` 中，解析 calldata 之后执行税闸。
- **实际可执行代码 (逐行分析)**:
  - `320: if intent.tax_state != "known_zero_tax" or not intent.tax_evidence_path or not intent.tax_evidence_sha256:`
    - 谓词: 仅检查内存字符串 `intent.tax_state` 是否等于 `"known_zero_tax"`，以及证据路径/哈希字符串非空。
    - 失败抛出: `GateFailure("TAX_NOT_PROVEN_ZERO")`
  - `323: tax_raw = _read_out_evidence(intent.tax_evidence_path, intent.tax_evidence_sha256, "TAX")`
    - 谓词: `_read_out_evidence` 检查路径不能为软链接、必须位于 `OUT` 目录下、文件存在且其 SHA256 等于入参 `intent.tax_evidence_sha256`。
    - 失败抛出: `TAX_EVIDENCE_REFERENCE_INVALID` / `TAX_EVIDENCE_SYMLINK_REJECTED` / `TAX_EVIDENCE_OUTSIDE_OUT`
  - `326: tax_evidence = json.loads(tax_raw)`
    - 谓词: 必须是有效 JSON 文本。
    - 失败抛出: `GateFailure("GAS_OR_TAX_EVIDENCE_JSON_INVALID")`
  - `337: expected_tokens = sorted({plan.token_quote, *[leg.token_in for leg in plan.legs], *[leg.token_out for leg in plan.legs]})`
    - 提取: 从解码后的 `plan` 提取所有涉及到代币地址并排序。
  - `338-340: if (intent.tax_state != "known_zero_tax" or tax_evidence.get("state") != "known_zero_tax" or tax_evidence.get("covered_tokens") != expected_tokens):`
    - 谓词: 仅检查 JSON 内 `state == "known_zero_tax"` 且 `covered_tokens == expected_tokens`。
    - 失败抛出: `GateFailure("TAX_NOT_PROVEN_ZERO_FOR_DECODED_ROUTE", tokens=expected_tokens)`
- **审查状态**: 仅实现“外部 JSON 文件字段比对”，尚未通过完整 A 审；未实现任何链上代码行为或代币状态防篡改谓词。

---

### 2.2 `arb_runtime_adapter.py` (T566: lines 1287, 1321-1330 vs T545: lines 1184, 1199-1208)
- **T566 源码 SHA256**: `b24b7cb7a6fcc5c61fee8cef4224ce526f1f3502b3e2ab4142e14d2cc28d40b6`
- **T545 基线 SHA256**: `0de4e060397b561a312079141021c953614efaa9a897c8b4b1d416bd50f1d0b7`
- **调用入口**: `validate_intent(intent, config, ...)`
- **实际可执行代码 (逐行分析)**:
  - `1287: if intent.kind != "arb" or intent.tax_state != "known_zero_tax" or intent.gas_includes_l1 is not True:`
    - 谓词: 检查意图类型为 `"arb"`、`tax_state == "known_zero_tax"`、`gas_includes_l1 == True`。
    - 失败抛出: `GateFailure("INTENT_KIND_TAX_OR_L1_GATE_FAILED")`
  - `1321: tax_path, tax_raw = read_regular(intent.tax_evidence_path, expected_sha256=intent.tax_evidence_sha256)`
    - 谓词: 读取常规文件并校验 SHA256。
  - `1323: tax = _json_bytes(tax_raw, "TAX_EVIDENCE_INVALID")`
    - 谓词: 解析 JSON。
  - `1326: expected_tokens = sorted({plan.token_quote, *[leg.token_in for leg in plan.legs], *[leg.token_out for leg in plan.legs]})`
  - `1330: or tax.get("state") != "known_zero_tax" or tax.get("covered_tokens") != expected_tokens:`
    - 谓词: 与 `arb_candidate.py` 完全相同，只核对 `tax["state"]` 和 `tax["covered_tokens"]`。
    - 失败抛出: `GateFailure("INTENT_GAS_OR_TAX_SOURCE_BINDING_INVALID")`
- **审查状态**: 仅实现“读取证据文件匹配代币列表”；尚未通过完整 A 审。

---

### 2.3 `r7_batch.py` (T566: line 360)
- **T566 源码 SHA256**: `e66ef348e9fe8cc886705ecc27552f2f66a05f69aada411e2d2a1ce28c7d298e`
- **代码位置**: `missing_runtime_source_fields(record, event)`:
  - `360: if not isinstance(event.get("tax_evidence_reference"), dict):`
  - `361:     missing.append("tax_evidence_reference.path+sha256 (source-bound zero-tax route evidence)")`
- **审计判决**: **代码缺陷 (自造引用)**。
  - T551 producer 原始 record 接缝仅有严格封闭的 9 个公开字段（见 `sender-seam-schema-t551.json`），根本不包含也不应该包含 `tax_evidence_reference` 或 `gas_evidence_reference`。
  - 此处要求 producer journal event 提供该引用属于自造需求，非用户缺件，必须在适配层/批处理启动前由环境或外部证据清单注入，不能作为要求下游 producer 扩充字段的借口。

---

## 3. 谓词检查项逐项核验矩阵 (代码现状 vs 生产真实要求)

| 检查维度 | 候选代码是否有实际检查 | 所在代码行 | 检查方式 / 实际布尔 | 审定来源要求与安全性评级 |
| :--- | :---: | :--- | :--- | :--- |
| **实际布尔 (State)** | **有** | `arb_candidate.py:320,338`<br>`arb_runtime_adapter.py:1287,1330` | `tax_state == "known_zero_tax"`<br>`doc["state"] == "known_zero_tax"` | **弱伪谓词**：仅判断内存字符串是否相等，易被任意合成 JSON 绕过 |
| **文件 SHA (File SHA)** | **有** | `arb_candidate.py:323`<br>`arb_runtime_adapter.py:1321` | `sha256(raw) == intent.tax_evidence_sha256` | **文件完整性**：仅证明文件内容未被篡改，不证明内容真实有效 |
| **Covered Tokens** | **有** | `arb_candidate.py:339`<br>`arb_runtime_adapter.py:1330` | `doc["covered_tokens"] == expected_tokens` | **代币名单匹配**：仅核对代币地址集合相等，无代币属性与行为验证 |
| **Chain ID** | **无** | 无 | 未检查代币所在链 ID | **严重缺失**：无法防止跨链或错链代币重放 |
| **Block Number** | **无** | 无 | 未检查测试区块与候选执行区块 | **严重缺失**：无法防止历史或未来区块税率变化 |
| **Pool Address** | **无** | 无 | 未检查具体兑换池合约地址 | **严重缺失**：同代币在不同池可能有不同路由逻辑或税率 |
| **Codehash** | **无** | 无 | 未比对代币合约代码哈希 | **严重缺失**：无法识别代理合约升级或字节码替换 |
| **Implementation** | **无** | 无 | 未检查代理背后的实现合约地址 | **严重缺失**：代理升级后逻辑可完全变更 |
| **Amount (金额)** | **无** | 无 | 未检查单笔兑换金额是否在测试范围内 | **严重缺失**：某些代币设大额税或分段累进税，名义测试额无法代表实际额 |
| **Direction (方向)** | **无** | 无 | 未检查 buy / sell / transfer 方向 | **严重缺失**：绝大多数税代币仅对卖出或买入单向收税 |
| **Origin (调用者)** | **无** | 无 | 未检查 tx.origin / msg.sender | **严重缺失**：白名单/排除地址免税，真实 EOA / EXEC 会被收税 |
| **Production Eligible** | **无** | 无 | 未检查 `production_eligible == True` | **致命缺失**：直接读取测试/观察名单，将全 false 观察名单视为有效 |
| **Proofscope** | **无** | 无 | 未区分 `TRANSFER_SCREEN` 与 `SWAP` | **致命缺失**：转账测试无损不代表 pool.swap 真实无损 |
| **审定来源 (Audit)** | **无** | 无 | 未核验审计签名 / 评审任务 / 来源哈希 | **致命缺失**：未实连任何独审签批原件 |

---

## 4. 关键审计结论

1. **已审与未审界限**:
   - T545 与 T566 中实现的税闸谓词仅仅是 **“本地 JSON 文件解析与代币地址集合比对”**。
   - 整个候选代码链路中，**完全没有连接链上只读状态、代码哈希或受审定保护的生产税库**。
   - 该部分代码虽然通过了离线单元测试，但其判别逻辑在生产安全上是**空转 (Tautological Bypass)**，尚未通过真正的 Tier-1 A 审。
2. **不可用假谓词冒充生产授权**:
   - 绝不能因为代码能够读取两个合成 JSON 字符串返回 `True`，就向一级或用户宣称“生产税闸已通过验证”。
   - 现存的所有观察名单（如 T440/T429 `c6e5d317`）均明确标记 `production_eligible: false`，若直接在代码中当成 production zero-tax 属于伪造资质。
