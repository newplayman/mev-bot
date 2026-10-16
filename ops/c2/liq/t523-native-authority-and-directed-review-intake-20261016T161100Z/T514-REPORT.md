# T514 R4 非作者定向独审报告 (Component Audit Report)

## 1. 审查概要与身份声明

- **任务编号**：T514（对应 T512 R4 非作者定向独审同一层级真实重试，agy2 gemini-3.8-flash effort high 档位）
- **实际分派 PID**：`65662`（来自 controller dispatch.json）
- **派单 Spec SHA256**：`8b12e478ef861bd22ed50518d83cbcd14516e5b720f4490531e126e04353af32`
- **审查员身份**：独立新审者（非作者，作者 UUID：`01a14430-dcf5-75a1-83bc-ce2dc26a0623`）
- **审查权限范围**：仅对本次变换与熔断代码、证明材料及测试用例执行定向组件审查；不修改任何候选代码，不修改授权文件，不越权给予生产资金放行授权。最终资金 A 审与代码修改交由一级另行执行。
- **被审候选**：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t447-minimal-sender-r3-rebase-bridge-20261016T101012Z/evidence-t506-20261016T152311Z/candidate-r4-tighten-revert-t506-20261016T152311Z-v4`
  - `SOURCE-MANIFEST.json` SHA256：`c1f1c8a51efea75cc78cd9585a1868e041e850f56a6827b44a09ff933f964d89` (38 文件)
  - `MANIFEST-T506.json` SHA256：`9bc76f5818c79e9cf50bb24c8136154d07dc0b3c56016a361522ef0b542e56be` (227 文件)
  - 候选完整文件数：44 文件（与基准一致，0 篡改）
- **对比基线 T500**：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t447-minimal-sender-r3-rebase-bridge-20261016T101012Z/evidence-t500-20261016T145619Z/candidate-r3-native62241-20261016T145619Z`
  - `SOURCE-MANIFEST.json` SHA256：`0e042112788e1c828e215f01bdd33bf06f03f89b5398cbe413311f05fa97e7f7`
- **差异文件**：`FILE-DIFF-vs-T500.patch` SHA256：`42159c778102b51a6b0c15eab2f93491a8dc6c937e245bbe5e539d3106ac7f71`

---

## 2. 专项技术审查事实

### 2.1 交付 Diff 静态安全性与底层原语未动核验 (ACCEPT)
1. **静态清理与删除操作核验**：
   - 对 `FILE-DIFF-vs-T500.patch` 及候选代码进行了严格的危险操作扫描（`rm`, `unlink`, `rmtree`, `os.remove`, `os.replace`, `TemporaryDirectory`, `TempDir` 等）。
   - **结果**：0 文件删除、0 自动清理、0 覆盖重建。
   - **误报准确分类**：
     - `datetime.strptime(...).replace(tzinfo=timezone.utc)`：属于 Python 标准库内存时区设定，非文件系统替换。
     - `pending.remove(rid)`：属于内存中 `set` 集合元素移除，维护在途请求状态。
     - `text.removeprefix("0x")`：属于字符串前缀去除。
2. **底层冻结原语 SHA 强核验**：
   - 逐个比对 candidate 与 baseline T500 的底层冻结源码 SHA256：
     - `src/frozen_bridge.py`：`d8566d32d31a94cc54f4fda220f65e74266f526b8daf190f24b0a924cc3959b9`（一致）
     - `src/native_wei.py`：`62241a8a81a6f5ad4d9ad55473caaae991368981bc5a9fffeec72b0741619f59`（一致）
     - `src/r2_sender.py`：`98ab1262c08f1e363bbda8ab5f3761249cd1fdcec1135ae9c552933787dc2262`（一致）
     - `src/sender_primitive.py`：`dda3ceb2a24bbe6e69841a20abe6655a038662c2846bca6f415b3ad7cf4a203e`（一致）
     - `src/native_ledger_rebuild.py`：`8a1a4523e659c9c18034ad26fdf7a2f7ecdf98212a2a7f9eec399a0e566c20d8`（一致）
     - `src/create_entrypoint.py`：`ca5f26c78639c86e603e8eb96f96230869978d2717f684cf5c5e032a6f167a4b`（一致）
   - **结论**：所有受控底层资产未受任何改动，SHA 证明完全吻合。

### 2.2 T1J15:17 变换机制与防绕过分析 (ACCEPT)
1. **原始 BOUND 证明**：
   - 变换入口 `bind_sender_record_tightened` 内部第一步无条件调用 `bind_posthoc_record(item)`。
   - 必须通过权威 journal SHA、selected event `would_send.calldata_bytes` 长度校验，并调用冻结 `frozen_bridge.py` 重建全路由验证 `bound_status == "BOUND"`。
   - 任何声称 BOUND 但字段不符或使用 `cd0` 的输入均在重建阶段抛错，无法进入后续逻辑。
2. **原位收紧逻辑**：
   - 收紧位置精确限定在 `MAX_BLOCK_WORD_OFFSET = 4 + 32 * 6 = 196`（第 7 个 32 字节 word，即 `maxBlock`）。
   - 收紧目标值为 `tightened_max = observed_head + 1`；若 `tightened_max > original_max_block` 则报错拒绝（不得放大）；同块重派幂等；`deadline` 只能不变或更紧。
   - 变换后调用 `frozen_decode_plan` 进行逐字段深度比对：除了 `max_block_number` 变为 `observed_head + 1` 外，其余字段（4 字节 selector、amount、minProfit、deadline、route 每一跳的 pool/tokens/min_out/fees 等）若发生任何变化，立即触发 `BRIDGE_TRANSFORM_CHANGED_PROTECTED_FIELD`。
3. **真实样本核验**：
   - **89990566**：原 raw 链长度 1572 字节，原 maxBlock 89990574，SHA256 `a91f03e03c7952c9c47293c9b66433863366acaffa5623b0379c72c8d1ace5b5`；收紧后 maxBlock 变为 89990567，原 raw 链全部对齐。
   - **89991226**：原 raw 链长度 932 字节，原 maxBlock 89991234，SHA256 `f8032e38f599d8b9a55e4d0f50e7514d9bdb4d58376a3721370d632510533269`；收紧后 maxBlock 变为 89991227，原 raw 链全部对齐。
4. **签前 Snapshot 与 prepared_block 关系（逐行事实限制分析）**：
   - `arb_runtime_adapter.py` 第 48-49 行：`MAX_PRE_SIGN_AGE_NS = 300_000_000`（300ms），`MAX_PRE_SIGN_BLOCK_GAP = 1`。
   - 第 1240-1242 行：`gap = block_num - intent.prepared_block`。若 `gap < 0` 或 `gap > 1`，立即抛出 `SIGNING_BLOCK_GAP_EXCEEDED`。说明意图的准备块与当前 RPC latest 块高差距必须为 0 或 1，过去块无法作为有效意图传入。
   - 第 1243-1245 行：调用 RPC 查询 `eth_getBlockByNumber([hex(intent.prepared_block), False])`，校验其 hash 与 `intent.prepared_block_hash` 严格一致，防止虚构历史块。
   - 第 1264-1268 行：在预检快照结束时再次查询 RPC latest 头，若块高、哈希或 baseFee 漂移，抛出 `SIGNING_HEAD_CHANGED_DURING_PREFLIGHT`。
   - 第 1587-1589 行与第 1607-1609 行：在签名紧前与广播紧前分别二次检查预检年龄，超过 300ms 立即熔断放弃。
   - **结论**：代码中的块差距最大 1 块、权威哈希比对、前后快照防漂移与 300ms 窗口，足以严格防止过去旧观察头被当作当前头重放。
5. **GAS 证据与收据绑定区分**：
   - 第 1195 行：`gas.get("calldata_sha256") != intent.bridge_original_sha256`。GAS 证据绑定至原始 BOUND 未变换哈希，符合仿真基于原字节的事实。
   - 第 1433 行：在 `verify_receipt` 中强校验 `str(tx.get("input", "")).lower() != intent.calldata.lower()`，广播与上链交易必须与变换后签名字节 `transformed_calldata` 100% 绑定。两类 SHA 分离明确，无混用漏洞。

### 2.3 T1J15:18 回滚结算与熔断规则 (ACCEPT)
1. **status 0 计数与熔断**：
   - 结算事件为 status 0（reverted: true）时，累加实际 `actual_fee_wei` 到 `rollback_by_day[day]`，递增 `consecutive_reverts`。
   - 连续 9 次 revert 允许继续，达到第 10 次时置 `stopped = True`。
   - 当单日回滚费 `day_total > 0 and day_total >= rollback_cap_wei` 时置 `stopped = True`。
2. **status 1 净利润与 UNKNOWN 规则**：
   - status 1 但 `net_profit_wei <= 0` 时，一次即停；
   - 提交未知 `UNKNOWN` 事件一次即停；
   - 成功结算（status 1 且 `net_profit_wei > 0`）重置 `consecutive_reverts = 0`，但**不清空当天已消耗的 `rollback_by_day` 回滚日费**。
3. **跨日与重启保持**：
   - 跨 UTC 日后，`consecutive_reverts` 计数器不重置；
   - 重启时通过只追加扩展账本重放恢复所有累计费用与停机状态。
4. **`usd_rollback_cap_wei` 字段语义**：
   - `approved_rollback_cap_wei` 明确将该字段作为已审批的 wei cap 使用，不引入任何价格换算；
   - 若为 `None` 或负值直接抛出 `USD_APPROVED_ROLLBACK_CAP_REQUIRED` 拒绝。该规则需待用户批量授权确认。

---

## 3. 重大审计发现：T510 真实生产账本 Schema 兼容性 (FINDING)

- **发现编号**：`FINDING-T514-SCHEMA-INCOMPATIBILITY`
- **严重级别**：HIGH (严重影响下游生产账本导入与回滚策略兼容性)
- **事实经过**：
  根据权威纠偏指示，本审查对 T510 真实生产账本（例如 `production-ledger-snapshot-9lines.jsonl`、`production-ledger-eight-lines.raw.jsonl` 等）进行了只读字段结构扫描：
  - 真实原生生产账本的结算事件名为 `settle`（而非 `settled`）；
  - 真实原生生产账本事件字段包含：`actual_fee_wei`, `effective_gas_price_wei`, `gas_used`, `nonce_after`, `receipt_block_hash`, `receipt_block_number`, `reservation_id`, `reverted: true`, `schema`, `seq`, `settled_utc`, `tx_hash`；
  - **真实生产账本中完全不存在 `net_loss` 字段，也完全不存在 `net_profit_wei` 字段，且无 `status` 字段**。
- **机制冲突与影响**：
  在候选代码 `arb_runtime_adapter.py` 第 871-875 行中：
  ```python
  reverted = event.get("reverted")
  net_profit = event.get("net_profit_wei")
  status = event.get("status", 0 if reverted is True else 1)
  if (type(reverted) is not bool or type(net_profit) is not int
          or type(status) is not int or status not in (0, 1) or (status == 0) != reverted):
      raise GateFailure("ARB_EXTENSION_SETTLEMENT_POLICY_FIELDS_INVALID")
  ```
  如果将缺少 `net_profit_wei` 的生产账本或历史账本行喂入 `ArbExtensionLedger.load()`，解析器将无条件抛出 `ARB_EXTENSION_SETTLEMENT_POLICY_FIELDS_INVALID`；同时若事件名为原生的 `settle`，会抛出 `ARB_EXTENSION_EVENT_UNKNOWN`。
- **独立测试反例确证**：
  在独立测试夹具 `test_r4_audit_counterexamples_v2.py` 中：
  - `test_a1_real_t510_production_row_missing_net_profit_raises_gate_failure`：构造了缺失 `net_profit_wei` 的结算行，确定性触发 `ARB_EXTENSION_SETTLEMENT_POLICY_FIELDS_INVALID`；
  - `test_a3_raw_native_production_settle_event_raises_unknown_in_extension`：提供原生 `settle` 行，确定性触发 `ARB_EXTENSION_EVENT_UNKNOWN`。
- **合规处理**：
  本审查严格恪守独审原则，**绝不擅自修改候选源码以求测试通过**。本项事实作为正式 Finding 记录在案，提交一级团队进行代码修复与账本 Schema 升级适配。

---

## 4. 独立测试执行记录

所有测试均在全新创建的独立沙箱内运行，配置全局 Socket 拦截器（0 外部外连，仅允许 127.0.0.1 闭环桩），原始候选目录保持只读未改。

### 4.1 全回归 48 项测试
- **测试用例**：
  - `test_bridge_integration.py` (12 项)
  - `test_runtime_bridge_adapter.py` (4 项)
  - `test_t500_native_rebase.py` (16 项)
  - `test_t506_r4_policy_and_tightening.py` (16 项)
- **运行结果**：48 tests passed (exit code: 0)
- **外部 Socket 尝试**：0
- **本地 Loopback 操作**：2
- **产出证据**：确定性重现生成 `bridge-tightening-unsigned-proof.json`，SHA256 为 `0344b2eebff7e1bebee79f4fd1703ab0b18e179b4cf48642c91efbcc42be32e8`，与上游记录 100% 吻合。

### 4.2 独立最小反例审查测试夹具 (10 项)
- **测试夹具**：`audit-fixtures/test_r4_audit_counterexamples_v2.py`
- **运行结果**：10 tests passed (exit code: 0)
- **覆盖边界**：
  - Group A：T510 真账本缺少 `net_profit_wei` 导致的 `ARB_EXTENSION_SETTLEMENT_POLICY_FIELDS_INVALID` 及事件名不兼容性确证；
  - Group B：`observed_head` 倒退拒绝、放大拒绝、篡改 4 字节 selector 拒绝、GAS 证据绑错 transformed SHA 拒绝；
  - Group C：跨 UTC 日连续 9+1 次 revert 熔断停机、成功结算清零连续次数但保留单日已耗回滚费、`approved_rollback_cap_wei` 缺失拒绝。

---

## 5. 审查结论与下游 Conditions

- **定向独审结论**：`ACCEPT`（组件级别代码、变换数学原位收紧与回滚策略逻辑通过；附带 T510 账本兼容性 Finding）。
- **下游放行前置条件 (Downstream Conditions)**：
  1. `6h_continuous_run`：6 小时连续运行证明；
  2. `posthoc_ratio_ge_70`：POSTHOC 比例 ≥ 70% 证明；
  3. `proof320_real_intake`：真实 proof320 生产账本接入；
  4. `level1_fund_audit_a`：一级完整资金 A 审放行与代码修复；
  5. `production_readonly_recheck`：实盘只读重核；
  6. `user_batch_authorization`：新用户批次授权确认（包含对 `usd_rollback_cap_wei` 作为已批 wei cap 规则的确认）。
