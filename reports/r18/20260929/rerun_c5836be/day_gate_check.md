# 微实盘门槛检查（docs/r18/DISPATCH_R18_CN.md §6，门槛 1-3）

**总裁决：NO-GO**

未满足的门槛（缺口）：
- gate 1: FAIL -- 0/2 required qualifying sessions (all orders: 0, ex-hook-risk: 0 qualifying): []
- gate 2: FAIL -- (三组均为 §4 有效样本口径，区别只在 Hook/网格饱和排除；[VALID ONLY]=不做这两项排除) [EX-HOOK-AND-SAT] WIN events: 108 (rate positive: True); sum WIN predicted net profit $14.7523 vs. gas cost $5.1823 over the same population -- multiple 2.8467x (threshold > 3.0x) | [EX-HOOK-RISK] WIN events: 109; sum WIN predicted net profit $21.6475 vs. gas cost $5.2360 -- multiple 4.1343x | [VALID ONLY] WIN events: 109; sum WIN predicted net profit $21.6475 vs. gas cost $5.2360 -- multiple 4.1343x | [判定口径: 仅 §4 有效样本, in-scope orders 334] | [参考, 不作判定: 全部 level0 订单(含 tax UNKNOWN), in-scope orders 748] WIN events: 262; sum WIN predicted net profit $91.1029 vs. gas cost $12.2738 -- multiple 7.4225x

## 门槛判定表

| 门槛 | 判定 | 证据 |
|---|---|---|
| 1. >=2 完整会话，有效样本占比>=70%，有效样本>=30 | FAIL | 合格会话数 0/2（阈值：占比>= 70%，样本>=30） |
| 2. 30ms 延迟下 WIN 率>0 且 WIN 净利合计 > 3x 同期 gas 成本（仅 §4 有效样本） | FAIL | (三组均为 §4 有效样本口径，区别只在 Hook/网格饱和排除；[VALID ONLY]=不做这两项排除) [EX-HOOK-AND-SAT] WIN events: 108 (rate positive: True); sum WIN predicted net profit $14.7523 vs. gas cost $5.1823 over the same population -- multiple 2.8467x (threshold > 3.0x) | [EX-HOOK-RISK] WIN events: 109; sum WIN predicted net profit $21.6475 vs. gas cost $5.2360 -- multiple 4.1343x | [VALID ONLY] WIN events: 109; sum WIN predicted net profit $21.6475 vs. gas cost $5.2360 -- multiple 4.1343x | [判定口径: 仅 §4 有效样本, in-scope orders 334] | [参考, 不作判定: 全部 level0 订单(含 tax UNKNOWN), in-scope orders 748] WIN events: 262; sum WIN predicted net profit $91.1029 vs. gas cost $12.2738 -- multiple 7.4225x |
| 3. 12ms->60ms 结论方向不翻转（仅 §4 有效样本；判据仅为 WIN>0 布尔方向） | PASS | [判定口径: 仅 §4 有效样本] pooled event-level WIN count at 12.0ms = 109 (positive: True); at 60.0ms = 107 (positive: True); direction stable: True | [参考, 不作判定: 全部 level0 订单(含 tax UNKNOWN)] WIN at 12.0ms = 264, at 60.0ms = 259; direction stable: True | 判据说明（如实）：门槛 3 的判据只要求 12ms 与 60ms 下「事件级 WIN 数是否 >0」这一布尔值方向一致，不比较 WIN 数量或利润的大小变化；只要两个延迟下各自至少有 1 个 WIN 事件（或都没有），就判 PASS，因此在有任何 WIN 事件的会话上基本必然 PASS，区分力很弱。本次仅把判定人群切到 §4 有效样本，判据本身未改；若要收紧判据（例如比较 WIN 数/利润的相对变化），需另行裁决。 |
| 4. C6 offset 校准（人工确认） | MANUAL | dispatch §6 item 4: C6 的 offset 校准通过 -- not derivable from a shadow session output directory offline; requires the C6 feed-offset calibration evidence to be reviewed separately. |
| 5. Governor/审计/ArbPlan（人工确认） | MANUAL | dispatch §6 item 5: Governor 的 M3 修复完成（R19）；ArbExecutorV1 有第三方审计，或用户书面接受风险；ArbPlan builder 已实现并在 shadow 中跑通 -- these are engineering/process/audit prerequisites, not derivable from session output data; verify separately. |

## 各会话明细

注：fee_status UNVERIFIED（含缺失该字段的历史记录）桶单独计数，从不计入有效样本（dispatch §4 要求 tax_status 与 fee_status 均已知才算有效样本，coordinator review 2026-09-28 修复）。

| 会话目录 | 状态 | 有效样本(level0) | 有效占比(level0) | 有效(排除Hook) | 占比(排除Hook) | tax UNKNOWN 桶 | fee UNVERIFIED 桶 | WIN/LOSE/TIE@30ms(事件) | RU累计估计 |
|---|---|---|---|---|---|---|---|---|---|
| /home/u00/r14_artifacts/r18/rerun_c5836be_20260929/clean/S2 | COMPLETE | 5/21 | 23.81% | 5/21 | 23.81% | 16 | 0 | 8/10/1 | 18938 |
| /home/u00/r14_artifacts/r18/rerun_c5836be_20260929/clean/S2b | COMPLETE | 351/749 | 46.86% | 351/749 | 46.86% | 389 | 0 | 255/116/55 | 201710 |

## 门槛 2 口径对照（判定只用 §4 有效样本；tax UNKNOWN 单的利润未扣税，DISPATCH §C4 要求不计入净正统计）

| 口径 | in-scope 订单 | WIN 事件 | WIN 净利合计 USD | 同期 gas USD | 倍数 | 是否用于判定 |
|---|---|---|---|---|---|---|
| §4 有效样本 | 334 | 108 | 14.752313 | 5.182264 | 2.8467x | 是 |
| 全部 level0 订单（含 tax UNKNOWN，参考） | 748 | 262 | 91.102928 | 12.273818 | 7.4225x | 否（仅参考） |

## 门槛 3 口径对照与判据说明

| 口径 | 12ms WIN 事件 | 60ms WIN 事件 | 方向稳定 | 是否用于判定 |
|---|---|---|---|---|
| §4 有效样本 | 109 | 107 | True | 是 |
| 全部 level0 订单（含 tax UNKNOWN，参考） | 264 | 259 | True | 否（仅参考） |

- 判据说明（如实）：门槛 3 的判据只要求 12ms 与 60ms 下「事件级 WIN 数是否 >0」这一布尔值方向一致，不比较 WIN 数量或利润的大小变化；只要两个延迟下各自至少有 1 个 WIN 事件（或都没有），就判 PASS，因此在有任何 WIN 事件的会话上基本必然 PASS，区分力很弱。本次仅把判定人群切到 §4 有效样本，判据本身未改；若要收紧判据（例如比较 WIN 数/利润的相对变化），需另行裁决。

## 门槛 4/5（始终人工确认，非本工具可离线判定）

- 门槛 4：dispatch §6 item 4: C6 的 offset 校准通过 -- not derivable from a shadow session output directory offline; requires the C6 feed-offset calibration evidence to be reviewed separately.
- 门槛 5：dispatch §6 item 5: Governor 的 M3 修复完成（R19）；ArbExecutorV1 有第三方审计，或用户书面接受风险；ArbPlan builder 已实现并在 shadow 中跑通 -- these are engineering/process/audit prerequisites, not derivable from session output data; verify separately.

