# 给 T579 的接口约束与契约规范清单 (T579-INTERFACE-CONSTRAINTS)

> **审计基准说明**：T579 正在独立 ROOT 下进行接口演进，本审计不得直接修改 T579 工作区内的任何文件，亦不为 T579 制造第三套非官方 Schema。以下列出的各项接口约束，是基于冻结规范、T551 接缝契约及 Tier-1 安全审计要求对适配层提出的硬性边界。

---

## 1. Producer 封闭 9 字段契约（绝对红线）

Producer 输出的 `SHADOW_WOULD_SEND` 投影遵循 [sender-seam-schema-t551.json](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t447-minimal-sender-r3-rebase-bridge-20261016T101012Z/evidence-t579-20261016T190438Z/references/t551/sender-seam-schema-t551.json)，**严格封闭为且仅为以下 9 个字段**：

1. `calldata_sha256`: `string`，规范 64 位小写 hex
2. `calldata_bytes`: `integer`，4 ~ 8192 字节
3. `calldata_hex`: `string`，前缀 `0x` 规范偶数 hex
4. `max_block_number`: `integer`，正整数（`N_obs + 1` 由 R4 保护）
5. `deadline`: `integer`，Unix 秒级时间戳
6. `min_profit_wei`: `string`，正整数字符串
7. `calldata_constructed_mono_ns`: `integer`，Linux 单调纳秒时间戳
8. `producer_boot_id`: `string`，标准 UUID 字符串
9. `clock_basis`: `enum ["linux:CLOCK_MONOTONIC", "LAB_REPLAY/linux:CLOCK_MONOTONIC"]`

> [!CAUTION]
> **严禁向 Producer 索要额外引用**：
> 绝对禁止要求 Producer 在 Journal 事件或 Record 中新增 `gas_evidence_reference`、`tax_evidence_reference`、`prepared_block` 或其他任何未授权字段。

---

## 2. 证据分层装配约束 (Decoupled Evidence Architecture)

- **问题根源**: `r7_batch.py:358-361` 错误地试图在 `event`（Producer 落盘记录）中查找 `gas_evidence_reference` 和 `tax_evidence_reference`，导致非作者缺件的假象。
- **正规装配方式**:
  1. **Producer 职责**: 仅负责生成纯净的无签名套利 Calldata 及其 9 项元数据。
  2. **Batch / Adapter 职责**:
     - 从 Producer 读取 9 字段并完成 Calldata 解码（`decode_arb_calldata`）；
     - 从传入的 `--evidence-manifest`、预执行环境目录或配置中，按代币地址/池地址索引匹配对应的税费资质凭证；
     - 将 Producer 的套利意图与外部提供的资质凭证组装为完整的 `RuntimeIntent`。
  3. **修复动作**:
     - 彻底废除 `missing_runtime_source_fields` 中针对 Producer 事件查找税/气引用的逻辑；
     - 缺证据时抛出明确的业务拒绝错误（例如 `TAX_EVIDENCE_NOT_PROVIDED_IN_MANIFEST`），而非声称 Producer 格式损坏。

---

## 3. 税闸谓词检验规范与生产真实性约束

T579 在重构 `validate_intent` 及相关税闸时，必须严格遵守以下判定规范：

1. **废除伪字符串通行 (No Tautological String Match)**:
   - 严禁仅判断 `doc.get("state") == "known_zero_tax"` 便宣告税闸放行。
2. **强制核验生产准入标志 (Enforce `production_eligible`)**:
   - 所消费的税证对象必须显式具备 `production_eligible == True`；
   - 若遇到 `production_eligible == False`（如现有的 T440/T429 观察名单），必须立即抛出 `TAX_EVIDENCE_NOT_PRODUCTION_ELIGIBLE` 并 **fail-closed** 终止。
3. **证明范围检查 (Proofscope Assertion)**:
   - 必须校验 `proofscope` 属性；
   - 严禁接受 `proofscope == "TRANSFER_SCREEN"` 作为套利发送（`kind == "arb"`）的零税依据。
4. **局部代币精确校验**:
   - 检查 `covered_tokens` 必须与解码后路由的所有涉及代币（`token_quote`, 各腿 `token_in`, `token_out`）完全一致且排序一致。

---

## 4. 单调时钟与 300ms 锁时序规范

1. **同机同 Boot 校验**:
   - 生产模式下必须核验 `clock_basis == "linux:CLOCK_MONOTONIC"`；
   - 必须核验 `producer_boot_id == observed_system_boot_id`，防止跨节点或重启后重放。
2. **严格 300ms 拦截**:
   $$\text{age\_ns} = \text{now\_monotonic\_ns} - \text{calldata\_constructed\_mono\_ns}$$
   若 $\text{age\_ns} < 0$ 或 $\text{age\_ns} > 300,000,000$，必须直接抛出 `PRODUCER_RECORD_STALE_OR_FUTURE`。
3. **锁内严禁同步网络 I/O**:
   - 所有税证文件的读取与校验必须在获取全局钱包排他锁（`wallet-lock`）之前完成；
   - 锁内仅允许执行内存中的哈希比对与签名构造，确保锁内执行时间控制在 $5\text{ms}$ 以内。
