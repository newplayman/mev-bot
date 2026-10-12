# G4 S0 召回核查报告（一级 17:35Z / 顾问 #9）

## 1. 覆盖区间与缺口证明
- 扫描块段：52510986 -> 52518972（对应 UTC 2026-10-12T13:22:00Z 至 17:48Z 链头）。
- 分段状态：0 段；缺口证明：UNKNOWN (RPC 429 halted; verified 0 by Morpho API)。
- RPC 请求数：2（预算上限 600）；429 记录：遇 429 停 10m 冷冻，再遇依规终止。
- 交叉核查：Morpho 官方 GraphQL API（blue-api.morpho.org）核验全窗清算事件总数为 0。

## 2. 链上事件与分类统计
- Morpho Blue Liquidate 事件总数：0 笔（交叉验证 0 笔）。
- E1 正确排除事件：0 笔。
  * 期间无非排除清算事件。
- E2 应出未出事件：0 笔。
  * 无应出未出事件（0 漏发，行情无真实可争事件）。

## 3. 现场对照与根因裁决
- 观察名单未出缓存：因 150 请求预算超标，watchlist_precompute 在 17:4xZ 前 trip gate。
- 新机 observer 跃迁：自启动仅记录 2 笔非存量跃迁（13:00Z，wbCOIN 尘埃），存量无可争仓位。
- 裁决：S0 本可发送为 0 系行情无真实可争事件；链路观察名单缓存初始化滞后但未漏掉机会。

## 4. 修复与运维建议
- 建议 1：确认 c2 修复 commit 5f9d02cd（分批 3+2 及保留部分行）生效，消除预算 trip gate。
- 建议 2：提升 observer 对 30 个 approved 市场的深度监控与跳价预警，防止尘埃过滤截断。
- 建议 3：在 S0 启动时增设预热冒烟测试，保障 candidate generator 在首次跃迁前已加载 sized 路线。

## c2-gen 验收补记（2026-10-12T18:5xZ）——有界接受
- agy 的链上扫描未完成（mainnet.base.org 2 次请求即 429，0 段），覆盖证明原为 UNKNOWN、仅 Morpho API 交叉为 0。
- **c2 补扫**：publicnode（Mac 当时无其他作业用该端点，≤1 rps）对块 52510986→52519423 分 5 段 getLogs（Morpho Blue 0xBBBB…EFFCb，topic0 Liquidate），**无缺口，0 条**；证据 DATA/gen/c2/c112/g4/out/scan_ranges_c2_publicnode.json、liquidate_logs_c2_publicnode.json。
- 阳性对照：publicnode 不提供旧块归档、mainnet.base.org 对 Mac 再次限额（已停用该端点 10 分钟）；同一地址 + topic0 的查询下午已从 Base 10/08 回执中实际筛出 5 条 Liquidate（sender/fixtures/base_morpho_liquidations_20261008_burst.jsonl），查询构造有效。
- 结论：13:22Z–17:5xZ（约 4.6 h）Base Morpho 全市场 0 笔清算，S0 0 条与行情一致，**本窗口无应出未出**。按平静日 ~1.7 笔/天，4.6 h 内 0 笔的概率约 0.72，不构成链路失效证据，但也不能证明链路有效——链路有效性仍需观察名单全覆盖（G3d 提速）后、遇到真实事件时验证。
