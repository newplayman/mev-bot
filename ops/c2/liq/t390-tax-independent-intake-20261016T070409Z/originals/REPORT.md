# T384 独立质量独审报告：T377历史Swap税数据组件复核

## 1. 审校身份与元数据
- **任务编号**：T384（第一档第1次，质量独审第1轮，非作者独立审计）
- **真实审计器**：agy2 `gemini-3.8-flash` effort high（真实PID：43694，源自 `controller/dispatch.json`）
- **原作者**：codex `gpt-6-luna` effort xhigh（actual PID：91894，原review自查）
- **交付根路径**：`evidence-20261016T064206Z` | **AMD根路径**：`/data2/liq-t384-tax-independent-20261016T064206Z`

## 2. 清单与SHA256哈希冻结重算
- **本地清单重算**：184项文件，哈希 `8b9da51324c5edeb9b6aa56a02d7afc24c0a99ab589d1ac5faf33e870dc2701d`，总字节数 1,393,303，差异项 0。
- **AMD清单重算**：120项文件，哈希 `e7ca576bd79258dd58ef50ed4ec07de5b2b416588cb6d3e6e4ba7d86098eb8ae`，总字节数 919,817，差异项 0。
- **清单范围分工**：本地归档commands执行明细/分析结论/全量原件；AMD专用于物理环境测试及采样，职责互异，绝不混用。

## 3. 请求响应报文与预算真实核算
- **原27组T373输入**：全量27对JSON-RPC id一致，SHA/大小/参数无漂移。
- **新15组在线调用**：包含中断前前置健康3次+第二次前置健康3次+业务调用6次+后置健康3次；累计字节70,859 req + 60,202 resp = 131,061 bytes，预算完全精准闭合；全部HTTP 200，无JSON-RPC错误。
- **原始报文抽检**：对Case 1/2 simulate、trace、canonical header（含父块哈希）逐字节独立比对完全相符。

## 4. 两历史成功案例与排除案例核算
- **固定N-1状态上下文**：执行器 `0xfa63...9abe`，runtime `adc63869382c...`，owner `0xb984...`，仅执行器slot 0/1/2覆盖，token/pool无override，新simulate逐字对齐原调用。
- **Case 1 (N88367970)**：借贷方 `0x9d53...1010` 借还 211,025,053,499,111,183 wei（净额0），中间代币 525,459,917，emitter `0xfa63...` 抛出 ArbExecutedN(2, 211025053499111183, 263253297857423)，10组holder余额差与transfer流水逐币完全平账；simulate gasUsed 450,360，trace gasUsed 450,383（差额 -23）。
- **Case 2 (N88414793)**：借还 449,735,970,480,069,620 wei（净额0），中间代币 1,614,945,379,391,996,562,241，ArbExecutedN profit 955,229,201,089,825，10组holder逐币平账；simulate gasUsed 357,907，trace gasUsed 344,470（差额 +13,437）。
- **Case 3 (N88416710)**：trace包含 `execution reverted` 回滚子调用，严格予以排除。

## 5. 合同测试真实重跑与必要负例验证
- **本地与AMD离线重跑**：13项原合同测试（4项closure + 9项安全）全部PASS；
- **真实业务负例验证（6项）**：贷款缺还款腿、还款少1 wei、余额篡改流水不平、trace包含revert、delegate重复双计防护、实际业务零金额DEGENERATE退化，全部沿实际审计器路径实跑PASS。

## 6. 审查结论与权限范围划分（Scope & Verdict）
- **数据组件（Data Components）**：`PASS`（仅闭环验证上述两历史成功样本所涉及的3个token在特定方向与金额下无损，并非全局零税）。
- **采集器复用（Collector Reusability）**：`PARTIAL`（离线及前置安全约束已验证通过，但生产复用需动态环境确认）。
- **生产放行（Production Eligible）**：`FALSE / STRICTLY UNAUTHORIZED`（136/139 token未测，有效gasPrice/交易费未证标为UNKNOWN，一律无权放行资金）。
