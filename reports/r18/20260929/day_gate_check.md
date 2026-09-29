# 微实盘门槛检查（docs/r18/DISPATCH_R18_CN.md §6，门槛 1-3）

**总裁决：NO-GO**

未满足的门槛（缺口）：
- gate 1: FAIL -- 0/2 required qualifying sessions (all orders: 0, ex-hook-risk: 0 qualifying): []

## 门槛判定表

| 门槛 | 判定 | 证据 |
|---|---|---|
| 1. >=2 完整会话，有效样本占比>=70%，有效样本>=30 | FAIL | 合格会话数 0/2（阈值：占比>= 70%，样本>=30） |
| 2. 30ms 延迟下 WIN 率>0 且 WIN 净利合计 > 3x 同期 gas 成本 | PASS | [EX-HOOK-AND-SAT] WIN events: 262 (rate positive: True); sum WIN predicted net profit $91.1029 vs. gas cost $12.2738 over the same population -- multiple 7.4225x (threshold > 3.0x) | [EX-HOOK-RISK] WIN events: 263; sum WIN predicted net profit $97.9981 vs. gas cost $12.3276 -- multiple 7.9495x | [ALL ORDERS] WIN events: 263; sum WIN predicted net profit $97.9981 vs. gas cost $12.3276 -- multiple 7.9495x |
| 3. 12ms->60ms 结论方向不翻转 | PASS | pooled event-level WIN count at 12.0ms = 264 (positive: True); at 60.0ms = 259 (positive: True); direction stable: True |
| 4. C6 offset 校准（人工确认） | MANUAL | dispatch §6 item 4: C6 的 offset 校准通过 -- not derivable from a shadow session output directory offline; requires the C6 feed-offset calibration evidence to be reviewed separately. |
| 5. Governor/审计/ArbPlan（人工确认） | MANUAL | dispatch §6 item 5: Governor 的 M3 修复完成（R19）；ArbExecutorV1 有第三方审计，或用户书面接受风险；ArbPlan builder 已实现并在 shadow 中跑通 -- these are engineering/process/audit prerequisites, not derivable from session output data; verify separately. |

## 各会话明细

注：fee_status UNVERIFIED（含缺失该字段的历史记录）桶单独计数，从不计入有效样本（dispatch §4 要求 tax_status 与 fee_status 均已知才算有效样本，coordinator review 2026-09-28 修复）。

| 会话目录 | 状态 | 有效样本(level0) | 有效占比(level0) | 有效(排除Hook) | 占比(排除Hook) | tax UNKNOWN 桶 | fee UNVERIFIED 桶 | WIN/LOSE/TIE@30ms(事件) | RU累计估计 |
|---|---|---|---|---|---|---|---|---|---|
| /home/u00/r14_artifacts/r18/shadow_runs/20260929_S1 | COMPLETE | 5/23 | 21.74% | 5/23 | 21.74% | 18 | 2 | 8/10/1 | 18938 |
| /home/u00/r14_artifacts/r18/shadow_runs/20260929_S2b | COMPLETE | 360/764 | 47.12% | 360/764 | 47.12% | 404 | 15 | 255/116/55 | 201710 |

## 门槛 4/5（始终人工确认，非本工具可离线判定）

- 门槛 4：dispatch §6 item 4: C6 的 offset 校准通过 -- not derivable from a shadow session output directory offline; requires the C6 feed-offset calibration evidence to be reviewed separately.
- 门槛 5：dispatch §6 item 5: Governor 的 M3 修复完成（R19）；ArbExecutorV1 有第三方审计，或用户书面接受风险；ArbPlan builder 已实现并在 shadow 中跑通 -- these are engineering/process/audit prerequisites, not derivable from session output data; verify separately.

