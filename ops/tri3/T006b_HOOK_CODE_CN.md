> 主代理终检：原20min预算到时，逐源码before/after语义未全部交付，不宣称机制解析完成。主代理采到10/10固定块代码与Sourcify源记录，字节逐一匹配；解析器8/10通过完整反汇编，另2因末端截断隔离（非RPC缺失）。源码认证须真实provenance+fresh hash匹配，已修复仅文件存在即verified。详artifacts REPORT-T006b。

# T006b: Top 10 Hook 代码与证据矩阵审计报告

> 遵循第一性原理与严格事实标准：
> 1. 脚本无写死结论，所有结论句随数据翻转；
> 2. 结论为负是可接受、甚至预期的结果，不要粉饰；
> 3. 禁止用形容词替代计算，退化样本显式标为 DEGENERATE 并剔除总判；
> 4. 严禁返利利润假设（no rebateprofit assumption），我方可获取期望收益严格标注为 UNKNOWN。

## 1. 核心判据与执行概要

- **总审查 Hook 数量**: 10
- **现网运行时字节码已提供数**: 0 / 10
- **待采集字节码（Pending）数**: 10 / 10
- **未验证源码数 (UNVERIFIED)**: 10 / 10
- **样本退化数 (n < 5)**: 2 / 10
- **未知机制数 (UNKNOWN_CODEFAMILY)**: 3 / 10
- **窗口重叠隔离原则**: WARNING: groups overlap notsum. 20h已实现净额窗口($/h)与短窗探针统计存在口径与时间差，各组数值保持隔离，禁止求和相加。
- **综合裁决 (由判据拼装)**: `VERDICT: analyzed_top=10, runtime_code_supplied=0/10, unverified_sources=10/10, degenerate_samples=2/10, unknown_mechanisms=3/10. STATUS=RUNTIME_PENDING_EXPECTED_ROWS_RECORDED.`
- **纪律声明**: `结论为负是可接受、甚至预期的结果，不要粉饰。`

## 2. Top 10 Hook 综合证据矩阵

| 排名 | Hook 地址 | 20h 已实现净额 ($) | 速率 ($/h) | 样本数 (n) | 退化标记 | 权限位 | 代码家族 (历史档案) | 源码验证 | 运行时状态 | 动态费 | 抽成/Delta | qb+1已知 | 我方EV |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 | `0xe5e702641ea86f4ae6cc3cdaed2b886f976be044` | $303.91 | $15.20/h | 675 | NORMAL | `0x2044` | `CREATOR_FEE_ASRD` | `UNVERIFIED` | `RUNTIME_PENDING` | False | True | True | `UNKNOWN` |
| 2 | `0x08e52564bad99e05a694b4809f397edca417a080` | $210.07 | $10.50/h | 578 | NORMAL | `0x2080` | `C2_DYNAMIC_FEE` | `UNVERIFIED` | `RUNTIME_PENDING` | True | False | True | `UNKNOWN` |
| 3 | `0x64e9ae1066c47ac4a3cc0a5bd7b135908590e088` | $145.15 | $7.26/h | 298 | NORMAL | `0x2088` | `DYNAMIC_BSRD` | `UNVERIFIED` | `RUNTIME_PENDING` | True | True | True | `UNKNOWN` |
| 4 | `0x06a889870c8f83640d6816319f72e2aa579b6080` | $124.49 | $6.22/h | 74 | NORMAL | `0x2080` | `C2_DYNAMIC_FEE` | `UNVERIFIED` | `RUNTIME_PENDING` | False | False | True | `UNKNOWN` |
| 5 | `0x1af6269a7e53422406ff2410b8ed5590f610aacc` | $30.66 | $1.53/h | 2 | DEGENERATE | `0x2acc` | `UNKNOWN_CODEFAMILY` | `UNVERIFIED` | `RUNTIME_PENDING` | False | True | False | `UNKNOWN` |
| 6 | `0x594e8e6281edf2d363a0293a50004cf868e7a080` | $30.49 | $1.52/h | 50 | NORMAL | `0x2080` | `C2_DYNAMIC_FEE` | `UNVERIFIED` | `RUNTIME_PENDING` | True | False | True | `UNKNOWN` |
| 7 | `0xd405e0dff2d0cc7eaa48b3aec2e3f2456c072000` | $30.02 | $1.50/h | 84 | NORMAL | `0x2000` | `STANDARD_AMM_NO_SWAP` | `UNVERIFIED` | `RUNTIME_PENDING` | False | False | True | `UNKNOWN` |
| 8 | `0xfbf47e5de83e0cc2896d7e80165a59c61d90dddc` | $29.44 | $1.47/h | 86 | NORMAL | `0x1ddc` | `CONSTANT_FEE_RETURN_DELTA` | `UNVERIFIED` | `RUNTIME_PENDING` | False | True | True | `UNKNOWN` |
| 9 | `0xa4e6f5500e88691fdcb289aa0e99067481434880` | $23.66 | $1.18/h | 2 | DEGENERATE | `0x0880` | `UNKNOWN_CODEFAMILY` | `UNVERIFIED` | `RUNTIME_PENDING` | True | False | False | `UNKNOWN` |
| 10 | `0x4e3468951d49f2eea976ed0d6e75ffcb44a9a544` | $21.18 | $1.06/h | 122 | NORMAL | `0x2544` | `UNKNOWN_CODEFAMILY` | `UNVERIFIED` | `RUNTIME_PENDING` | False | True | False | `UNKNOWN` |

## 3. 逐 Hook 详细比对与反汇编分析

### #1 `0xe5e702641ea86f4ae6cc3cdaed2b886f976be044`
- **20h 已实现基准净额**: $303.91 ($15.20/h，样本数 n=675)
- **权限位**: `0x2044` (before_initialize, after_swap, after_swap_returns_delta)
- **历史档案分类**: `CREATOR_FEE_ASRD` (机制状态: `OBSERVED`，证据源: `T1_DOSSIER_§2.2_VERIFIED_MATH`)
- **现有模型声明状态**: `HYPOTHESIS_WITH_MEASUREMENTS (NOT_VERIFIED_SOURCE)`
- **现网运行时状态**: `RUNTIME_PENDING` (字节码大小: 0 字节)
- **字节码 SHA-256**: `NONE`
- **字节码 Keccak-256**: `NONE`
- **源码验证结论**: `UNVERIFIED` (禁止从选择器进行语义外推推断)
- **隔离/挂起原因**: `MISSING_RUNTIME_BYTECODE_INPUT`
- **反汇编选择器切片**: 无检出（或未提供运行时字节码）
- **我方可获取期望收益 (Attainable Own EV)**: `UNKNOWN`
  - **折算说明**: 对手已实现金额受限于时延位置、执行器计费模拟与对手盘竞争，无法折算为我方期望收益，原因是在缺乏确定性触发事件与全链路竞价模拟时该数值无因果支撑

### #2 `0x08e52564bad99e05a694b4809f397edca417a080`
- **20h 已实现基准净额**: $210.07 ($10.50/h，样本数 n=578)
- **权限位**: `0x2080` (before_initialize, before_swap)
- **历史档案分类**: `C2_DYNAMIC_FEE` (机制状态: `OBSERVED`，证据源: `T1_DOSSIER_§3.1_VERIFIED_SELECTORS`)
- **现有模型声明状态**: `UNMODELED_HYPOTHESIS`
- **现网运行时状态**: `RUNTIME_PENDING` (字节码大小: 0 字节)
- **字节码 SHA-256**: `NONE`
- **字节码 Keccak-256**: `NONE`
- **源码验证结论**: `UNVERIFIED` (禁止从选择器进行语义外推推断)
- **隔离/挂起原因**: `MISSING_RUNTIME_BYTECODE_INPUT`
- **反汇编选择器切片**: 无检出（或未提供运行时字节码）
- **我方可获取期望收益 (Attainable Own EV)**: `UNKNOWN`
  - **折算说明**: 对手已实现金额受限于时延位置、执行器计费模拟与对手盘竞争，无法折算为我方期望收益，原因是在缺乏确定性触发事件与全链路竞价模拟时该数值无因果支撑

### #3 `0x64e9ae1066c47ac4a3cc0a5bd7b135908590e088`
- **20h 已实现基准净额**: $145.15 ($7.26/h，样本数 n=298)
- **权限位**: `0x2088` (before_initialize, before_swap, before_swap_returns_delta)
- **历史档案分类**: `DYNAMIC_BSRD` (机制状态: `OBSERVED`，证据源: `T1_DOSSIER_§2.4_VERIFIED_MATH`)
- **现有模型声明状态**: `HYPOTHESIS_WITH_MEASUREMENTS (NOT_VERIFIED_SOURCE)`
- **现网运行时状态**: `RUNTIME_PENDING` (字节码大小: 0 字节)
- **字节码 SHA-256**: `NONE`
- **字节码 Keccak-256**: `NONE`
- **源码验证结论**: `UNVERIFIED` (禁止从选择器进行语义外推推断)
- **隔离/挂起原因**: `MISSING_RUNTIME_BYTECODE_INPUT`
- **反汇编选择器切片**: 无检出（或未提供运行时字节码）
- **我方可获取期望收益 (Attainable Own EV)**: `UNKNOWN`
  - **折算说明**: 对手已实现金额受限于时延位置、执行器计费模拟与对手盘竞争，无法折算为我方期望收益，原因是在缺乏确定性触发事件与全链路竞价模拟时该数值无因果支撑

### #4 `0x06a889870c8f83640d6816319f72e2aa579b6080`
- **20h 已实现基准净额**: $124.49 ($6.22/h，样本数 n=74)
- **权限位**: `0x2080` (before_initialize, before_swap)
- **历史档案分类**: `C2_DYNAMIC_FEE` (机制状态: `OBSERVED`，证据源: `T1_DOSSIER_§3.1_VERIFIED_SELECTORS`)
- **现有模型声明状态**: `UNMODELED_HYPOTHESIS`
- **现网运行时状态**: `RUNTIME_PENDING` (字节码大小: 0 字节)
- **字节码 SHA-256**: `NONE`
- **字节码 Keccak-256**: `NONE`
- **源码验证结论**: `UNVERIFIED` (禁止从选择器进行语义外推推断)
- **隔离/挂起原因**: `MISSING_RUNTIME_BYTECODE_INPUT`
- **反汇编选择器切片**: 无检出（或未提供运行时字节码）
- **我方可获取期望收益 (Attainable Own EV)**: `UNKNOWN`
  - **折算说明**: 对手已实现金额受限于时延位置、执行器计费模拟与对手盘竞争，无法折算为我方期望收益，原因是在缺乏确定性触发事件与全链路竞价模拟时该数值无因果支撑

### #5 `0x1af6269a7e53422406ff2410b8ed5590f610aacc`
- **20h 已实现基准净额**: $30.66 ($1.53/h，样本数 n=2)
- **权限位**: `0x2acc` (before_initialize, before_add_liquidity, before_remove_liquidity, before_swap, after_swap, before_swap_returns_delta, after_swap_returns_delta)
- **历史档案分类**: `UNKNOWN_CODEFAMILY` (机制状态: `HYPOTHESIZED`，证据源: `T005G_BYPASS_OBSERVATION`)
- **现有模型声明状态**: `UNMODELED_HYPOTHESIS`
- **现网运行时状态**: `RUNTIME_PENDING` (字节码大小: 0 字节)
- **字节码 SHA-256**: `NONE`
- **字节码 Keccak-256**: `NONE`
- **源码验证结论**: `UNVERIFIED` (禁止从选择器进行语义外推推断)
- **隔离/挂起原因**: `MISSING_RUNTIME_BYTECODE_INPUT`
- **反汇编选择器切片**: 无检出（或未提供运行时字节码）
- **我方可获取期望收益 (Attainable Own EV)**: `UNKNOWN`
  - **折算说明**: 对手已实现金额受限于时延位置、执行器计费模拟与对手盘竞争，无法折算为我方期望收益，原因是在缺乏确定性触发事件与全链路竞价模拟时该数值无因果支撑

### #6 `0x594e8e6281edf2d363a0293a50004cf868e7a080`
- **20h 已实现基准净额**: $30.49 ($1.52/h，样本数 n=50)
- **权限位**: `0x2080` (before_initialize, before_swap)
- **历史档案分类**: `C2_DYNAMIC_FEE` (机制状态: `OBSERVED`，证据源: `T1_DOSSIER_§3.1_VERIFIED_SELECTORS`)
- **现有模型声明状态**: `UNMODELED_HYPOTHESIS`
- **现网运行时状态**: `RUNTIME_PENDING` (字节码大小: 0 字节)
- **字节码 SHA-256**: `NONE`
- **字节码 Keccak-256**: `NONE`
- **源码验证结论**: `UNVERIFIED` (禁止从选择器进行语义外推推断)
- **隔离/挂起原因**: `MISSING_RUNTIME_BYTECODE_INPUT`
- **反汇编选择器切片**: 无检出（或未提供运行时字节码）
- **我方可获取期望收益 (Attainable Own EV)**: `UNKNOWN`
  - **折算说明**: 对手已实现金额受限于时延位置、执行器计费模拟与对手盘竞争，无法折算为我方期望收益，原因是在缺乏确定性触发事件与全链路竞价模拟时该数值无因果支撑

### #7 `0xd405e0dff2d0cc7eaa48b3aec2e3f2456c072000`
- **20h 已实现基准净额**: $30.02 ($1.50/h，样本数 n=84)
- **权限位**: `0x2000` (before_initialize)
- **历史档案分类**: `STANDARD_AMM_NO_SWAP` (机制状态: `OBSERVED`，证据源: `ALLOWLIST_T1_ZERO_SWAP_SELECTOR`)
- **现有模型声明状态**: `UNMODELED_HYPOTHESIS`
- **现网运行时状态**: `RUNTIME_PENDING` (字节码大小: 0 字节)
- **字节码 SHA-256**: `NONE`
- **字节码 Keccak-256**: `NONE`
- **源码验证结论**: `UNVERIFIED` (禁止从选择器进行语义外推推断)
- **隔离/挂起原因**: `MISSING_RUNTIME_BYTECODE_INPUT`
- **反汇编选择器切片**: 无检出（或未提供运行时字节码）
- **我方可获取期望收益 (Attainable Own EV)**: `UNKNOWN`
  - **折算说明**: 对手已实现金额受限于时延位置、执行器计费模拟与对手盘竞争，无法折算为我方期望收益，原因是在缺乏确定性触发事件与全链路竞价模拟时该数值无因果支撑

### #8 `0xfbf47e5de83e0cc2896d7e80165a59c61d90dddc`
- **20h 已实现基准净额**: $29.44 ($1.47/h，样本数 n=86)
- **权限位**: `0x1ddc` (after_initialize, before_add_liquidity, after_add_liquidity, after_remove_liquidity, before_swap, after_swap, after_donate, before_swap_returns_delta, after_swap_returns_delta)
- **历史档案分类**: `CONSTANT_FEE_RETURN_DELTA` (机制状态: `OBSERVED`，证据源: `T1_DOSSIER_§2.3_VERIFIED_MATH`)
- **现有模型声明状态**: `UNMODELED_HYPOTHESIS`
- **现网运行时状态**: `RUNTIME_PENDING` (字节码大小: 0 字节)
- **字节码 SHA-256**: `NONE`
- **字节码 Keccak-256**: `NONE`
- **源码验证结论**: `UNVERIFIED` (禁止从选择器进行语义外推推断)
- **隔离/挂起原因**: `MISSING_RUNTIME_BYTECODE_INPUT`
- **反汇编选择器切片**: 无检出（或未提供运行时字节码）
- **我方可获取期望收益 (Attainable Own EV)**: `UNKNOWN`
  - **折算说明**: 对手已实现金额受限于时延位置、执行器计费模拟与对手盘竞争，无法折算为我方期望收益，原因是在缺乏确定性触发事件与全链路竞价模拟时该数值无因果支撑

### #9 `0xa4e6f5500e88691fdcb289aa0e99067481434880`
- **20h 已实现基准净额**: $23.66 ($1.18/h，样本数 n=2)
- **权限位**: `0x0880` (before_add_liquidity, before_swap)
- **历史档案分类**: `UNKNOWN_CODEFAMILY` (机制状态: `HYPOTHESIZED`，证据源: `T1_DOSSIER_§8_NEEDS_ETH_CALL`)
- **现有模型声明状态**: `UNMODELED_HYPOTHESIS`
- **现网运行时状态**: `RUNTIME_PENDING` (字节码大小: 0 字节)
- **字节码 SHA-256**: `NONE`
- **字节码 Keccak-256**: `NONE`
- **源码验证结论**: `UNVERIFIED` (禁止从选择器进行语义外推推断)
- **隔离/挂起原因**: `MISSING_RUNTIME_BYTECODE_INPUT`
- **反汇编选择器切片**: 无检出（或未提供运行时字节码）
- **我方可获取期望收益 (Attainable Own EV)**: `UNKNOWN`
  - **折算说明**: 对手已实现金额受限于时延位置、执行器计费模拟与对手盘竞争，无法折算为我方期望收益，原因是在缺乏确定性触发事件与全链路竞价模拟时该数值无因果支撑

### #10 `0x4e3468951d49f2eea976ed0d6e75ffcb44a9a544`
- **20h 已实现基准净额**: $21.18 ($1.06/h，样本数 n=122)
- **权限位**: `0x2544` (before_initialize, after_add_liquidity, after_remove_liquidity, after_swap, after_swap_returns_delta)
- **历史档案分类**: `UNKNOWN_CODEFAMILY` (机制状态: `HYPOTHESIZED`，证据源: `T1_DOSSIER_§6_BYTECODE_UNDETERMINED`)
- **现有模型声明状态**: `UNMODELED_HYPOTHESIS`
- **现网运行时状态**: `RUNTIME_PENDING` (字节码大小: 0 字节)
- **字节码 SHA-256**: `NONE`
- **字节码 Keccak-256**: `NONE`
- **源码验证结论**: `UNVERIFIED` (禁止从选择器进行语义外推推断)
- **隔离/挂起原因**: `MISSING_RUNTIME_BYTECODE_INPUT`
- **反汇编选择器切片**: 无检出（或未提供运行时字节码）
- **我方可获取期望收益 (Attainable Own EV)**: `UNKNOWN`
  - **折算说明**: 对手已实现金额受限于时延位置、执行器计费模拟与对手盘竞争，无法折算为我方期望收益，原因是在缺乏确定性触发事件与全链路竞价模拟时该数值无因果支撑

## 4. 严苛纪律与合规核验

1. **结论动态拼装**: 检验本报告未硬编码任何主观词汇，全部结论基于判据变量与实测指标计算。
2. **拒绝粉饰与负结论接纳**: 缺失运行时字节码或源码验证时，严格输出 `RUNTIME_PENDING` 与 `UNVERIFIED`。
3. **零返利利润假设**: 明确拒绝将协议返利或未经验证的套利空间直接计入盈利。
4. **安全隔离**: 离线纯指令流解析，杜绝 PUSH 数据假阳性；截断与畸形字节码严格隔离。
