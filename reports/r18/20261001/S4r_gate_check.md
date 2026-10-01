# 微实盘门槛检查（docs/r18/DISPATCH_R18_CN.md §6，门槛 1-3）

**总裁决：NO-GO**

- quote_scheduler（完整会话）: ['priority']
- 口径说明: priority 模式下同键（pool_cheap, pool_expensive, 触发块）信号只保留 excess_bps 最大的一个去报价，订单的 excess 分布因此系统性高于 fifo；两种模式的 WIN 率与利润不能直接比较或合并，本工具从不跨模式合并统计。

未满足的门槛（缺口）：
- gate 1: FAIL -- 1/2 required qualifying sessions (all orders: 1, ex-hook-risk: 0 qualifying): ['/home/ubuntu/shadow_runs/20261001_S4r']
- gate 2: FAIL -- G2-STRICT: [a] 全部簇比值 6.4718x (>=3.0: True); [b] 去Top5后比值 2.7525x (>=3.0: False); [c] WIN簇数 71/108 (>=30: True); [d] 中位数 WIN $0.0397 vs 2x成本 $0.0519 (达标: False) | 旧口径参考(不作判定): 10.2492x (122 WIN events) | (三组均为 §4 有效样本口径，区别只在 Hook/网格饱和排除；[VALID ONLY]=不做这两项排除) [EX-HOOK-AND-SAT] WIN events: 122; sum WIN predicted net profit $49.2430 vs. gas cost $4.8046 | [EX-HOOK-RISK] WIN events: 122; sum WIN predicted net profit $49.2430 vs. gas cost $4.8046 -- multiple 10.2492x | [VALID ONLY] WIN events: 493; sum WIN predicted net profit $54.9185 vs. gas cost $19.5372 -- multiple 2.8110x | [判定口径: 仅 §4 有效样本, in-scope orders 186] | [参考, 不作判定: 全部 level0 订单(含 tax UNKNOWN), in-scope orders 421] WIN events: 246; sum WIN predicted net profit $75.7393 vs. gas cost $11.0168 -- multiple 6.8749x

## 门槛判定表

| 门槛 | 判定 | 证据 |
|---|---|---|
| 1. >=2 完整会话，有效样本占比>=70%，有效样本>=30 | FAIL | 合格会话数 1/2（阈值：占比>= 70%，样本>=30） |
| 2. G2-STRICT: 30ms 延迟下触发簇全成本利润比 (≥3.0x、去top5≥3.0x、WIN簇≥30、中位数≥2x成本) | FAIL | G2-STRICT: [a] 全部簇比值 6.4718x (>=3.0: True); [b] 去Top5后比值 2.7525x (>=3.0: False); [c] WIN簇数 71/108 (>=30: True); [d] 中位数 WIN $0.0397 vs 2x成本 $0.0519 (达标: False) | 旧口径参考(不作判定): 10.2492x (122 WIN events) | (三组均为 §4 有效样本口径，区别只在 Hook/网格饱和排除；[VALID ONLY]=不做这两项排除) [EX-HOOK-AND-SAT] WIN events: 122; sum WIN predicted net profit $49.2430 vs. gas cost $4.8046 | [EX-HOOK-RISK] WIN events: 122; sum WIN predicted net profit $49.2430 vs. gas cost $4.8046 -- multiple 10.2492x | [VALID ONLY] WIN events: 493; sum WIN predicted net profit $54.9185 vs. gas cost $19.5372 -- multiple 2.8110x | [判定口径: 仅 §4 有效样本, in-scope orders 186] | [参考, 不作判定: 全部 level0 订单(含 tax UNKNOWN), in-scope orders 421] WIN events: 246; sum WIN predicted net profit $75.7393 vs. gas cost $11.0168 -- multiple 6.8749x |
| 3. 12ms->60ms 结论方向不翻转（仅 §4 有效样本；判据仅为 WIN>0 布尔方向） | PASS | [判定口径: 仅 §4 有效样本] pooled event-level WIN count at 12.0ms = 494 (positive: True); at 60.0ms = 490 (positive: True); direction stable: True | [参考, 不作判定: 全部 level0 订单(含 tax UNKNOWN)] WIN at 12.0ms = 619, at 60.0ms = 608; direction stable: True | 判据说明（如实）：门槛 3 的判据只要求 12ms 与 60ms 下「事件级 WIN 数是否 >0」这一布尔值方向一致，不比较 WIN 数量或利润的大小变化；只要两个延迟下各自至少有 1 个 WIN 事件（或都没有），就判 PASS，因此在有任何 WIN 事件的会话上基本必然 PASS，区分力很弱。本次仅把判定人群切到 §4 有效样本，判据本身未改；若要收紧判据（例如比较 WIN 数/利润的相对变化），需另行裁决。 |
| 4. C6 offset 校准（人工确认） | MANUAL | dispatch §6 item 4: C6 的 offset 校准通过 -- not derivable from a shadow session output directory offline; requires the C6 feed-offset calibration evidence to be reviewed separately. |
| 5. Governor/审计/ArbPlan（人工确认） | MANUAL | dispatch §6 item 5: Governor 的 M3 修复完成（R19）；ArbExecutorV1 有第三方审计，或用户书面接受风险；ArbPlan builder 已实现并在 shadow 中跑通 -- these are engineering/process/audit prerequisites, not derivable from session output data; verify separately. |

## 各会话明细

注：fee_status UNVERIFIED（含缺失该字段的历史记录）桶单独计数，从不计入有效样本（dispatch §4 要求 tax_status 与 fee_status 均已知才算有效样本，coordinator review 2026-09-28 修复）。

| 会话目录 | 状态 | 有效样本(level0) | 有效占比(level0) | 有效(排除Hook) | 占比(排除Hook) | tax UNKNOWN 桶 | fee UNVERIFIED 桶 | WIN/LOSE/TIE@30ms(事件) | 触发簇(WIN/总) | RU累计估计 |
|---|---|---|---|---|---|---|---|---|---|---|
| /home/ubuntu/shadow_runs/20261001_S4r | COMPLETE | 743/978 | 75.97% | 186/421 | 44.18% | 235 | 0 | 617/91/30 | 71/108 | 147358 |

## 门槛 2（G2-STRICT，用于判定；2026-10-01 批准改严）明细

- **判定准则检查表（4 项全部满足才判 PASS）：**

| 序号 | 准则要求 | 实测数值 | 单项判定 |
|---|---|---|---|
| a | 全部簇全成本利润比 ≥ 3.0x | 比值 6.4718x（WIN净利 $18.3279 / 全成本 $2.8320） | PASS |
| b | 去除Top5簇后利润比 ≥ 3.0x（去 top5 时分子和分母同时剔除这 5 个簇） | 比值 2.7525x（去Top5利润 $7.4378 / 去Top5成本 $2.7022） | FAIL |
| c | WIN 触发簇数量 ≥ 30 | WIN 簇数 71 / 全部簇 108 | PASS |
| d | WIN 簇净利中位数 ≥ 2 × 中位单簇全成本 | WIN中位数 $0.0397 vs 门槛 $0.0519（单簇成本中位数 $0.0259） | FAIL |

- **成本敏感性分析（全成本 = gas × 乘数 + l1 + tax）：**

| 成本档位 | 乘数设定 | 总全成本 USD | 全部簇利润/成本比 | 去Top5后利润/成本比 | 判定 |
|---|---|---|---|---|---|
| 1x | 1.0x | $2.8320 | 6.4718x | 2.7525x | FAIL |
| 2x | 2.0x | $5.6640 | 3.2359x | 1.3763x | FAIL |
| 5x | 5.0x | $14.1599 | 1.2944x | 0.5505x | FAIL |

- **旧口径（事件口径，仅供参考，不作判定）：**
  - 范围有效订单: 186
  - WIN 事件数: 122
  - WIN 预测净利合计: $49.2430
  - 同期 gas 成本: $4.8046
  - 比值: 10.2492x（历史参考，不作判定）

## 门槛 2 口径对照（判定只用 §4 有效样本；tax UNKNOWN 单的利润未扣税，DISPATCH §C4 要求不计入净正统计）

| 口径 | in-scope 订单 | WIN 事件 | WIN 净利合计 USD | 同期 gas USD | 倍数 | 是否用于判定 |
|---|---|---|---|---|---|---|
| §4 有效样本 | 186 | 122 | 49.243047 | 4.80458 | 10.2492x | 是 |
| 全部 level0 订单（含 tax UNKNOWN，参考） | 421 | 246 | 75.739258 | 11.016759 | 6.8749x | 否（仅参考） |


## 门槛 3 口径对照与判据说明

| 口径 | 12ms WIN 事件 | 60ms WIN 事件 | 方向稳定 | 是否用于判定 |
|---|---|---|---|---|
| §4 有效样本 | 494 | 490 | True | 是 |
| 全部 level0 订单（含 tax UNKNOWN，参考） | 619 | 608 | True | 否（仅参考） |

- 判据说明（如实）：门槛 3 的判据只要求 12ms 与 60ms 下「事件级 WIN 数是否 >0」这一布尔值方向一致，不比较 WIN 数量或利润的大小变化；只要两个延迟下各自至少有 1 个 WIN 事件（或都没有），就判 PASS，因此在有任何 WIN 事件的会话上基本必然 PASS，区分力很弱。本次仅把判定人群切到 §4 有效样本，判据本身未改；若要收紧判据（例如比较 WIN 数/利润的相对变化），需另行裁决。

## 门槛 4/5（始终人工确认，非本工具可离线判定）

- 门槛 4：dispatch §6 item 4: C6 的 offset 校准通过 -- not derivable from a shadow session output directory offline; requires the C6 feed-offset calibration evidence to be reviewed separately.
- 门槛 5：dispatch §6 item 5: Governor 的 M3 修复完成（R19）；ArbExecutorV1 有第三方审计，或用户书面接受风险；ArbPlan builder 已实现并在 shadow 中跑通 -- these are engineering/process/audit prerequisites, not derivable from session output data; verify separately.

## 触发簇口径（R20-QSCHED，会话级参考）

各会话 §4 有效样本 @30ms 的触发簇参考统计（同 target_block + 同一触发池 + 同方向 合并为一簇，簇内 WIN 利润取最小值、gas 取最早成员；仅作会话级对照参考，不参与任何门槛判定）：

| 会话目录 | in-scope 订单 | 触发簇 | WIN 簇 | WIN 净利合计 USD(簇) | gas USD(簇) |
|---|---|---|---|---|---|
| /home/ubuntu/shadow_runs/20261001_S4r | 743 | 655 | 453 | 24.069825 | 17.538837 |

