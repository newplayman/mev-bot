# NAVI 唯一单日只读审计报告 (NAVI_ONE_DAY)
> **任务截止**：2026-10-14T16:05:40Z | **状态**：离线审计完成，待命 (SHELVE_STANDBY)，绝不日跑续期

### 1. 现有证据链核查结论 (指标仅两项，未证数字严格标 UNKNOWN)
- **HF < 1 → 实际清算延迟分布**：**UNKNOWN**。核查 2026-10-12 证据库 (70 文件/53 笔成功事件)，GraphQL 仅查 `timestamp` 与 `digest`，无任何 Health Factor 历史轨迹与借贷对象字段；字符匹配仅为哈希串误报；因果上轮询存在区间截断 (interval censoring)，无 HF 序列严禁造假 delay=0。
- **失败 PTB 数**：**UNKNOWN**。现有 53 笔交易全部 `effects.status == SUCCESS`；现有管道系自成功 `LiquidationEvent` 倒查，执行失败交易因 MoveAbort 无法发出事件，检出覆盖率为 0；严禁从“无事件”推导失败，未证不得标 0。

### 2. 可测与不可测边界 (Coverage & Censoring)
- **可测范围**：(1) 历史完整日 (2026-10-12, CP 332984963~333357405) 成功清算交易与净 Gas 消耗；(2) 基于已知清算者群体 (Sender Cohort) 定向检索其 MoveCall 命中 NAVI 清算的失败交易。
- **不可测范围**：(1) 历史连续 HF 变化与未清算头寸右截断分布 (缺少链上 Obligation 历史快照，全网重算不可行)；(2) 全市场未知清算者的全量失败 PTB (受 ≤600 请求预算限制，无法全网扫块)。

### 3. 未来最小公开 Probe 与 24h 历史方案 (<= 10 请求 / 600 预算)
- **公开 Probe (≤10 请求)**：在总 600 请求/天预算内，执行 3 笔最小只读验证：P01 测 `events{json}` 字段展开，P02 测 `transactionJson` 之 PTB MoveCall 解析，P03 测清算者地址 `transactions(filter:{sentAddress})` 失败交易检出；遇 429/4xx 立即停机。
- **单日基准方案**：选定 2026-10-12 UTC 完整日，纯只读、≤0.1 rps、payload≤8MiB、U26D nice 10/≤3GiB、Mac RSS<300MB；当前保持纯离线待命，不发起网络。

### 4. 任务边界红线
- 费用、延迟市场与竞品套利收益非本任务范围，严禁开展加价与交易研究，坚决零动资产/零部署。
