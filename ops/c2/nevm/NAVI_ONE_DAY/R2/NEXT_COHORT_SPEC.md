# NAVI 单日清算者 Cohort 采集候选方案 (NEXT_COHORT_SPEC.md)

> **任务标识**: NAVI_ONE_DAY_COHORT_PLAN  
> **时间约束**: 截止 2026-10-14T16:05:40Z (不顺延)  
> **预算硬限**: 严格继承全局 600 请求上限 (当前 Probe 已用 9 calls，剩余 591 calls 额度)  
> **运行状态**: STANDBY (待命中，严禁随意自启长期 collector，严禁扩线为多日/月跑)

---

### 1. 探针结论与指标可行性定调
1. **指标一: HF < 1 至实际清算延迟**:
   - **定调: PUBLIC_FIELD_UNAVAILABLE / UNKNOWN (不可测)**。
   - **铁证依据**: PRB_01/02/03 实测确证，Sui GraphQL 主网公开端点之 `LiquidationEvent`（json payload）仅包含发生时点之抵押品与债务金额，无任何 Health Factor 字段；且主网公开端点无法提供借贷头寸历史时序快照。严禁捏造 delay = 0。
2. **指标二: 失败 PTB 数 (Failed Liquidation PTBs)**:
   - **定调: KNOWN_COHORT_ONLY (全网总量 UNKNOWN，仅已知清算者可局部测算)**。
   - **铁证依据**: PRB_05 验证 `sentAddress` 过滤功能可用。全网几十万 Checkpoint 在 591 次请求预算下无法全量遍历，仅支持对 2026-10-12 观测到的 Top 5 已知清算者（如 `0xa635...`, `0x55ba...` 等）进行交易分页检索。

---

### 2. 单日已知清算者 Cohort 采集预算规划 (若获准激活)
- **目标清算者地址集 (Top 5 Senders)**:
  1. `0xa63573498f634fcbd98193e8982c45c2e1780fb30734a0b32799c00c81885045` (预算: 50 calls)
  2. `0x55bae7819ef07ff81dbcb4a40d62c2f62cb9845391a6c4b281f6d338f31d04ea` (预算: 50 calls)
  3. `0xbc6a8e57a4236daf13791ef35216e7384daaaf65499d6f0d867d9be1a010fa58` (预算: 30 calls)
  4. `0xcb4a951aba0b52a2af66440a9f731e04a5684ec9062565de533cc0f407ffaf7b` (预算: 30 calls)
  5. 备用清算者 (预算: 40 calls)
- **单日事件完整导出 (50 events/page)**:
  - 预计消耗: 3 ~ 5 calls（覆核整日 53 笔事件完整 payload）
- **总预估消耗**: 205 calls (远低于剩余 591 calls 额度，保持余量以防未知断点)。

---

### 3. 门禁与判定标准
1. **失败判定**: 必须满足 `effects.status == "FAILED"` 或 `"FAILURE"`（含 MoveAbort），且 PTB `commands` 实际调用 `0x1e4a13a0494d5facdbe8473e74127b838c2d446ecec0ce262e2eddafa77259cb` 清算模块。缺失或 API error 判定为 `UNKNOWN`，严禁将 `status != SUCCESS` 混同。
2. **坏账本防护**: 继承 `probe.py` 之 fail-closed 原子预留机制与 0.1 rps / nice 10 / 3GiB 硬限。
3. **收口决策**: 本方案仅为候补规约。当前处于待命状态，由父级根据 Probe 报告最终决定是否派发执行。
